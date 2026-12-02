"""휴게소 정체 한 번의 변화 뒤 큐레이션 항목을 새 휴게소로 옮긴다 (ADR-136).

소유자 결정(2026-12-02, T-REST-AREA-IDENTITY): "큐레이션 목록을 새 ID로 바꾼다". transport#324 뒤
PG 휴게소 적재가 옛 휴게소(``이름::::``)를 퇴역시키고 새 휴게소(``이름::노선::방향``)를 만든다. 옛
휴게소를 가리키던 큐레이션 항목을 모호하지 않은 옛→새 짝(``docs/etl/rest-area-fuel-link.md`` §5 UUID
짝 조회와 같은 질의)으로 새 휴게소에 옮긴다.

**쓰기는 관리자 PATCH와 같은 길이다** — 항목마다 domain command 장부
(``admin.curation-item.patch``, ``begin_domain_command``/``complete_domain_command``)를 잡고
``feature.patch_curation_item_command``(SECURITY DEFINER, SERIALIZABLE, 행 revision CAS, link
decision 감사)를 부른다. 바꾸는 칸은 ``feature_id`` 하나이고 순서·상태·관계·메타데이터는 그대로다.

- **dry-run이 기본이다.** 먼저 수를 낸다: 옛 휴게소를 가리키는 항목(``found``), 옮길 수 있는
  항목(``remappable``), 모호한 짝의 항목(``ambiguous`` — 건너뛰고 목록을 낸다), 이미 새 휴게소에
  있는 항목(``already_new``), 짝이 없는 퇴역 휴게소의 항목(``unpaired``).
- **멱등이다.** 옮긴 항목은 다음 계획에서 ``already_new``로 센다. 같은 항목·짝의 명령은 결정적
  idempotency key(uuid5)라 다시 부르면 장부 재생이다.

실행(API 컨테이너, API와 같은 ``KOR_TRAVEL_MAP_PG_DSN``)::

    python -m kortravelmap.api.rest_area_identity_remap            # dry-run
    python -m kortravelmap.api.rest_area_identity_remap --apply    # 적용
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from kortravelmap.infra import curation_repo
from kortravelmap.infra.db import make_async_engine
from kortravelmap.infra.sqlstate import sqlstate_of
from kortravelmap.settings import KorTravelMapSettings
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from kortravelmap.api.domain_command_registry import COMMAND_REGISTRY
from kortravelmap.api.domain_command_service import (
    DomainCommandReplay,
    begin_domain_command,
    complete_domain_command,
)

__all__ = [
    "DEFAULT_ACTOR",
    "OPERATION",
    "RemapMove",
    "RemapPlan",
    "RemapResult",
    "apply_rest_area_curation_remap",
    "main",
    "plan_rest_area_curation_remap",
]

OPERATION: Final[str] = "admin.curation-item.patch"
DEFAULT_ACTOR: Final[str] = "ops:rest-area-identity-remap"
_KEY_NAMESPACE: Final[uuid.UUID] = uuid.uuid5(
    uuid.NAMESPACE_URL, "kor-travel-map:adr-136:rest-area-curation-remap"
)
_SERIALIZATION_ATTEMPTS: Final[int] = 3
REST_AREA_CATEGORY: Final[str] = "06040101"

#: 설계 §5 "UUID 짝 조회"와 같은 질의(옛 ``이름::::`` ↔ 같은 이름의 채운 키).
_PAIRS_CTE: Final[str] = """
WITH dataset AS (
  SELECT provider_dataset_id FROM provider_sync.provider_datasets
   WHERE provider = 'kor-travel-transport' AND dataset_key = 'transport_rest_areas'
), pairs AS (
  SELECT old.feature_id AS old_uuid, new.feature_id AS new_uuid,
         old.natural_key AS old_key, new.natural_key AS new_key
    FROM provider_sync.provider_feature_identities AS old
    JOIN provider_sync.provider_feature_identities AS new
      ON new.provider_dataset_id = old.provider_dataset_id
     AND new.feature_kind = old.feature_kind
     AND new.natural_key <> old.natural_key
     AND regexp_replace(new.natural_key, '::[^:]*::[^:]*$', '')
       = regexp_replace(old.natural_key, '::[^:]*::[^:]*$', '')
   WHERE old.provider_dataset_id = (SELECT provider_dataset_id FROM dataset)
     AND old.feature_kind = 'place'
     AND old.natural_key LIKE '%::::'
     AND new.natural_key NOT LIKE '%::::'
), counted AS (
  SELECT old_uuid, old_key, count(*) AS n,
         min(new_uuid::text)::uuid AS new_uuid, min(new_key) AS new_key
    FROM pairs GROUP BY old_uuid, old_key
)
"""

_PLAN_SQL: Final[str] = (
    _PAIRS_CTE
    + """
SELECT item.collection_id::text AS collection_id,
       item.curation_item_id::text AS curation_item_id,
       item.feature_id::text AS feature_id,
       counted.n AS pair_count,
       counted.new_uuid::text AS new_feature_id,
       counted.old_key AS old_key,
       counted.new_key AS new_key,
       feature.lifecycle_state AS lifecycle_state
  FROM feature.curation_items AS item
  JOIN feature.features AS feature ON feature.feature_id = item.feature_id
  LEFT JOIN counted ON counted.old_uuid = item.feature_id
 WHERE item.archived_at IS NULL
   AND feature.category = :category
   AND (counted.old_uuid IS NOT NULL OR feature.lifecycle_state = 'retired')
 ORDER BY item.collection_id, item.sort_order, item.curation_item_id
"""
)

_ALREADY_NEW_SQL: Final[str] = (
    _PAIRS_CTE
    + """
SELECT count(*) FROM feature.curation_items AS item
 WHERE item.archived_at IS NULL
   AND item.feature_id IN (SELECT new_uuid FROM counted WHERE n = 1)
"""
)


@dataclass(frozen=True, slots=True)
class RemapMove:
    collection_id: str
    curation_item_id: str
    old_feature_id: str
    new_feature_id: str
    old_key: str
    new_key: str


@dataclass(frozen=True, slots=True)
class RemapPlan:
    """옮길 항목과 건너뛸 항목. 쓰지 않는다."""

    moves: list[RemapMove]
    ambiguous: list[dict[str, str]]
    unpaired: list[dict[str, str]]
    already_new: int

    def counts(self) -> dict[str, int]:
        return {
            "found": len(self.moves) + len(self.ambiguous) + len(self.unpaired),
            "remappable": len(self.moves),
            "ambiguous": len(self.ambiguous),
            "unpaired": len(self.unpaired),
            "already_new": self.already_new,
        }


@dataclass(slots=True)
class RemapResult:
    moved: int = 0
    replayed: int = 0
    skipped: list[dict[str, str]] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        return {"moved": self.moved, "replayed": self.replayed, "skipped": len(self.skipped)}


async def plan_rest_area_curation_remap(session: AsyncSession) -> RemapPlan:
    """옛 휴게소를 가리키는 활성 큐레이션 항목을 짝과 맞춰 분류한다(읽기 전용)."""
    rows = (
        await session.execute(text(_PLAN_SQL), {"category": REST_AREA_CATEGORY})
    ).mappings().all()
    moves: list[RemapMove] = []
    ambiguous: list[dict[str, str]] = []
    unpaired: list[dict[str, str]] = []
    for row in rows:
        reference = {
            "collection_id": str(row["collection_id"]),
            "curation_item_id": str(row["curation_item_id"]),
            "feature_id": str(row["feature_id"]),
        }
        if row["pair_count"] is None:
            unpaired.append(reference)
        elif int(row["pair_count"]) != 1:
            ambiguous.append({**reference, "old_key": str(row["old_key"])})
        else:
            moves.append(
                RemapMove(
                    collection_id=reference["collection_id"],
                    curation_item_id=reference["curation_item_id"],
                    old_feature_id=reference["feature_id"],
                    new_feature_id=str(row["new_feature_id"]),
                    old_key=str(row["old_key"]),
                    new_key=str(row["new_key"]),
                )
            )
    already_new = int((await session.execute(text(_ALREADY_NEW_SQL))).scalar_one())
    return RemapPlan(moves=moves, ambiguous=ambiguous, unpaired=unpaired, already_new=already_new)


def _fingerprint_version() -> int:
    for policy in COMMAND_REGISTRY.values():
        if policy.operation == OPERATION:
            return int(policy.fingerprint_version)
    raise LookupError(f"{OPERATION} 정책이 command registry에 없다")


def _idempotency_key(move: RemapMove) -> uuid.UUID:
    return uuid.uuid5(
        _KEY_NAMESPACE,
        f"{move.curation_item_id}:{move.old_feature_id}:{move.new_feature_id}",
    )


async def _apply_one(
    session: AsyncSession, move: RemapMove, *, actor: str, fingerprint_version: int
) -> str:
    """한 항목을 한 SERIALIZABLE transaction에서 옮긴다. 결과: moved·already·changed."""
    await session.execute(text("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE"))
    current = (
        await session.execute(
            text(
                "SELECT feature_id::text AS feature_id, row_revision, archived_at "
                "FROM feature.curation_items "
                "WHERE collection_id = CAST(:collection_id AS uuid) "
                "AND curation_item_id = CAST(:curation_item_id AS uuid)"
            ),
            {"collection_id": move.collection_id, "curation_item_id": move.curation_item_id},
        )
    ).mappings().one_or_none()
    if current is None or current["archived_at"] is not None:
        return "changed"
    if current["feature_id"] == move.new_feature_id:
        return "already"
    if current["feature_id"] != move.old_feature_id:
        return "changed"
    command = await begin_domain_command(
        session,
        actor=actor,
        operation=OPERATION,
        idempotency_key=_idempotency_key(move),
        payload={
            "collection_id": move.collection_id,
            "curation_item_id": move.curation_item_id,
            "feature_id": move.new_feature_id,
            "reason": "ADR-136 rest-area identity remap",
        },
        fingerprint_version=fingerprint_version,
    )
    await curation_repo.patch_curation_item_command(
        session,
        collection_id=move.collection_id,
        curation_item_id=move.curation_item_id,
        updates={"feature_id": move.new_feature_id},
        expected_revision=int(current["row_revision"]),
        command_id=command.command_id,
        principal=actor,
    )
    await complete_domain_command(
        session,
        command=command,
        response={
            "curation_item_id": move.curation_item_id,
            "previous_feature_id": move.old_feature_id,
            "feature_id": move.new_feature_id,
        },
    )
    return "moved"


async def apply_rest_area_curation_remap(
    session_factory: Callable[[], AsyncSession],
    plan: RemapPlan,
    *,
    actor: str = DEFAULT_ACTOR,
) -> RemapResult:
    """계획의 ``moves``만 옮긴다(모호·짝 없음은 건너뛴다). 항목마다 transaction 하나."""
    version = _fingerprint_version()
    result = RemapResult()
    for move in plan.moves:
        for attempt in range(_SERIALIZATION_ATTEMPTS):
            try:
                async with session_factory() as session, session.begin():
                    outcome = await _apply_one(
                        session, move, actor=actor, fingerprint_version=version
                    )
            except DomainCommandReplay:
                result.replayed += 1
                break
            except DBAPIError as exc:
                if sqlstate_of(exc) == "40001" and attempt + 1 < _SERIALIZATION_ATTEMPTS:
                    continue
                result.skipped.append(
                    {"curation_item_id": move.curation_item_id, "reason": f"db:{sqlstate_of(exc)}"}
                )
                break
            if outcome == "moved":
                result.moved += 1
            elif outcome == "already":
                result.replayed += 1
            else:
                result.skipped.append(
                    {"curation_item_id": move.curation_item_id, "reason": "item changed"}
                )
            break
    return result


async def _run(argv: Sequence[str]) -> dict[str, Any]:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--apply", action="store_true", help="계획을 적용한다(없으면 dry-run).")
    parser.add_argument("--actor", default=DEFAULT_ACTOR, help="domain command actor.")
    args = parser.parse_args(list(argv))
    settings = KorTravelMapSettings()
    if settings.pg_dsn is None:
        raise SystemExit("KOR_TRAVEL_MAP_PG_DSN이 필요하다")
    engine = make_async_engine(settings.pg_dsn, pool_size=1)
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as session:
            plan = await plan_rest_area_curation_remap(session)
        report: dict[str, Any] = {
            "mode": "apply" if args.apply else "dry-run",
            "plan": plan.counts(),
            "ambiguous": plan.ambiguous,
            "unpaired": plan.unpaired,
        }
        if args.apply:
            result = await apply_rest_area_curation_remap(factory, plan, actor=args.actor)
            report["result"] = result.counts()
            report["skipped"] = result.skipped
            async with factory() as session:
                report["after"] = (await plan_rest_area_curation_remap(session)).counts()
        return report
    finally:
        await engine.dispose()


def main(argv: Sequence[str] | None = None) -> int:
    report = asyncio.run(_run(sys.argv[1:] if argv is None else argv))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
