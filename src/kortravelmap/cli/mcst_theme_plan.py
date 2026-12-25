"""``ktmctl mcst-theme-plan`` — 기존 MCST Feature 전환 dry-run 계획(ADR-121 §8.1, 읽기 전용).

운영 MCST active Feature 전부를 붙임 규칙 ``theme-attach-v2``로 판정해
``retire``/``attach``/``collapse``/``keep``/``ambiguous`` 개수를 dataset별로 낸다. DB에는 아무것도
쓰지 않는다 — ``SET TRANSACTION READ ONLY`` 안에서 읽고 끝난다.

PinVi 참조 수는 다른 DB라 여기서 세지 않는다. ``--ids-out``이 퇴역 예정 Feature
(``retire``·``attach``·``collapse``)를 ``feature_id<TAB>action<TAB>target`` 한 줄씩
쓰고, 운영자가 그 목록으로 PinVi DB를 읽기 전용으로 센다.

``--exclude <dataset>:<action>``(반복)은 그 쌍을 전환하지 않는다 — 정밀도 게이트(§5.4)를 못 넘은
목록·action을 계획에서 빼는 정식 경로다(계획 파일을 손으로 고치지 않는다). 제외된 행은 실행
계획의 ``excluded_items``에 원래 action 그대로 기록되고(``plan_sha256``에 포함), ``--ids-out``·
``retiring_feature_count``에서 빠진다. 실행기는 같은 ``--exclude``를 다시 받아 대조한다.

수동/provider 중복 판정 사건이 원천 연결을 증거로 붙잡은 Feature는 병합할 수 없다. 계획기가
미리 찾아 계획에서 빼고 보고서 ``held_by_dedup_case``에 싣는다. 사건은 ``ktm_feature_service``
로그인만 읽을 수 있어, 다른 로그인이면 이 값이 ``null``(확인 안 함)이고 실행기가
그 행을 ``conflict``로 건너뛴다.
"""

from __future__ import annotations

import hashlib
import random
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.core.theme_attach import (
    THEME_ATTACH_RULE_VERSION,
    PlanEntry,
    PlanFeature,
    plan_existing_features,
)
from kortravelmap.infra.feature_reference_reconciliation_repo import (
    list_manual_provider_dedup_cases,
)
from kortravelmap.infra.mcst_theme_transition_repo import (
    TransitionExclusion,
    TransitionPlan,
    TransitionPlanItem,
    build_transition_plan,
    check_plan_exclusions,
    execute_transition_batch,
    list_transition_pairs,
)
from kortravelmap.infra.mcst_theme_transition_undo_repo import (
    list_transition_batches,
    undo_transition_batch,
)
from kortravelmap.infra.theme_attach_repo import PlanDatasetConfig, fetch_mcst_plan_features
from kortravelmap.providers.mcst import MCST_FILE_DATASETS, MCST_PET_BUSINESS_CATEGORIES

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

    from kortravelmap.infra.feature_reference_reconciliation_repo import ManualProviderDedupCase

__all__ = [
    "mcst_plan_dataset_configs",
    "parse_excluded_feature_ids",
    "parse_exclusions",
    "plan_report",
    "run_mcst_theme_plan",
    "run_mcst_theme_transition",
    "run_mcst_theme_transition_pairs",
    "run_mcst_theme_transition_undo",
]

_RETIRING_ACTIONS = frozenset({"retire", "attach", "collapse"})
TRANSITION_LOGIN = "ktm_feature_service"
"""전환 실행 DSN의 로그인 — 사건 writer(448)가 이 session_user만 받는다."""
_CASE_PAGE_SIZE = 100


def mcst_plan_dataset_configs() -> dict[str, PlanDatasetConfig]:
    """provider 메타표 → 계획기 설정."""

    return {
        spec.dataset_key: PlanDatasetConfig(
            master_category_prefixes=spec.master_category_prefixes,
            excluded_master_category_prefixes=spec.excluded_master_category_prefixes,
            attribute_list=spec.attribute_list,
            pet_business=(
                MCST_PET_BUSINESS_CATEGORIES
                if spec.slug == "pet_friendly_culture_facilities_csv"
                else frozenset()
            ),
        )
        for spec in MCST_FILE_DATASETS.values()
    }


def parse_excluded_feature_ids(content: str) -> frozenset[str]:
    """``--exclude-feature-ids`` 파일 → canonical UUID. 한 줄에 하나, ``#`` 뒤는 주석이다."""

    found: list[str] = []
    for number, line in enumerate(content.splitlines(), start=1):
        value = line.partition("#")[0].strip()
        if not value:
            continue
        try:
            found.append(str(UUID(value)))
        except ValueError:
            raise ValueError(f"제외할 장소 파일의 {number}번째 줄이 UUID가 아니다") from None
    if not found:
        raise ValueError("제외할 장소 파일에 UUID가 없다")
    return frozenset(found)


def _dataset_aliases() -> dict[str, str]:
    """``mcst_barrier_free_places_csv``·``barrier_free_places_csv``·``barrier_free_places`` →
    dataset_key. 계획에는 언제나 dataset_key가 기록된다."""

    aliases: dict[str, str] = {}
    for spec in MCST_FILE_DATASETS.values():
        for alias in (spec.dataset_key, spec.slug, spec.slug.removesuffix("_csv")):
            aliases[alias] = spec.dataset_key
    return aliases


def parse_exclusions(values: list[str] | None) -> tuple[TransitionExclusion, ...]:
    """``--exclude <dataset>:<action>`` 값들 → 정렬된 ``(dataset_key, action)``.

    dataset은 dataset_key 또는 slug(``_csv`` 생략 가능), action은 ``attach``·``collapse``·
    ``retire``다. 모르는 dataset·action, 같은 쌍의 반복은 ``ValueError``.
    """

    aliases = _dataset_aliases()
    seen: list[TransitionExclusion] = []
    for raw in values or ():
        dataset, sep, action = raw.strip().rpartition(":")
        if not sep or not dataset or not action:
            raise ValueError(f"--exclude는 <dataset>:<action> 모양이어야 한다: {raw!r}")
        if action not in _RETIRING_ACTIONS:
            raise ValueError(
                f"--exclude action은 {sorted(_RETIRING_ACTIONS)} 중 하나다: {raw!r}"
            )
        dataset_key = aliases.get(dataset)
        if dataset_key is None:
            raise ValueError(f"--exclude의 dataset을 모른다: {dataset!r}")
        pair = (dataset_key, action)
        if pair in seen:
            raise ValueError(f"--exclude가 같은 쌍을 두 번 말한다: {dataset_key}:{action}")
        seen.append(pair)
    return tuple(sorted(seen))


def _target_view(by_id: dict[str, PlanFeature], entry: PlanEntry) -> dict[str, Any]:
    """표본 행에 **실제 대상**의 이름·거리를 싣는다 — 물려받은 attach·collapse 생존자는
    근거(evidence)의 후보와 다를 수 있어, 대상 id로 후보를 다시 찾는다."""

    target = entry.target_feature_id
    if target is None:
        return {"target_name": None, "target_distance_m": None}
    for candidate in by_id[entry.feature_id].candidates:
        if candidate.feature_id == target:
            return {
                "target_name": candidate.name,
                "target_distance_m": round(candidate.distance_m, 1),
            }
    survivor = by_id.get(target)
    return {"target_name": survivor.name if survivor else None, "target_distance_m": None}


async def _dedup_case_provider_ids(session: AsyncSession) -> frozenset[str] | None:
    """중복 판정 사건(대기·종결 모두)이 원천 연결을 붙잡은 provider Feature. 못 읽으면 ``None``."""

    if await session.scalar(text("SELECT session_user::text")) != TRANSITION_LOGIN:
        return None
    held: set[str] = set()
    after: ManualProviderDedupCase | None = None
    while True:
        page = await list_manual_provider_dedup_cases(
            session,
            status=None,
            after_created_at=after.created_at if after else None,
            after_case_id=after.case_id if after else None,
            limit=_CASE_PAGE_SIZE,
        )
        held.update(str(case.provider_feature["feature_id"]) for case in page)
        if len(page) < _CASE_PAGE_SIZE:
            return frozenset(held)
        after = page[-1]


def _is_held(entry: PlanEntry, held: frozenset[str]) -> bool:
    # retire는 연결을 옮기지 않으므로 사건과 부딪치지 않는다.
    return entry.action in ("attach", "collapse") and entry.feature_id in held


def plan_report(
    features: list[PlanFeature],
    entries: list[PlanEntry],
    *,
    samples: int,
    seed: int = 1121,
    exclusions: tuple[TransitionExclusion, ...] = (),
    held: frozenset[str] | None = frozenset(),
    excluded_feature_ids: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """계획 결과를 보고서(JSON 직렬화 가능)로 만든다.

    ``by_dataset``·``totals``·``samples``는 **판정** 그대로다(제외와 무관 — 표본 감사가 제외 전후로
    같은 숫자를 본다). 제외는 ``exclusions``(쌍마다 행 수)로 따로 싣고,
    ``retiring_feature_count``는 제외와 붙잡힌 행을 뺀 **실제 퇴역 예정** 수다.
    ``held_by_dedup_case``는 제외 뒤에도 남았을 행 가운데 사건이 붙잡은 것이다.
    ``excluded_features``는 장소를 지정해 뺀 행과 그 판정이다.
    """

    by_id = {feature.feature_id: feature for feature in features}
    excluded = frozenset(exclusions)
    counts: dict[str, Counter[str]] = defaultdict(Counter)
    totals: Counter[str] = Counter()
    grouped: dict[tuple[str, str], list[PlanEntry]] = defaultdict(list)
    for entry in entries:
        counts[entry.dataset_key][entry.action] += 1
        totals[entry.action] += 1
        grouped[(entry.dataset_key, entry.action)].append(entry)
    rng = random.Random(seed)  # noqa: S311  # 표본 추출 — 보안 용도 아님
    sample_rows: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(dict)
    for (dataset_key, action), items in sorted(grouped.items()):
        if action not in ("attach", "collapse", "ambiguous"):
            continue
        picked = rng.sample(items, min(samples, len(items)))
        sample_rows[dataset_key][action] = [
            {
                "feature_id": entry.feature_id,
                "name": by_id[entry.feature_id].name,
                "target_feature_id": entry.target_feature_id,
                **_target_view(by_id, entry),
                "evidence": dict(entry.evidence),
            }
            for entry in picked
        ]
    return {
        "rule_version": THEME_ATTACH_RULE_VERSION,
        "features_total": len(entries),
        "totals": dict(sorted(totals.items())),
        "by_dataset": {key: dict(sorted(value.items())) for key, value in sorted(counts.items())},
        "samples": dict(sample_rows),
        "exclusions": [
            {
                "dataset_key": dataset_key,
                "action": action,
                "feature_count": counts.get(dataset_key, Counter())[action],
            }
            for dataset_key, action in exclusions
        ],
        "held_by_dedup_case": None
        if held is None
        else [
            {
                "feature_id": entry.feature_id,
                "dataset_key": entry.dataset_key,
                "action": entry.action,
                "name": by_id[entry.feature_id].name,
                "target_feature_id": entry.target_feature_id,
                **_target_view(by_id, entry),
            }
            for entry in sorted(entries, key=lambda entry: entry.feature_id)
            if _is_held(entry, held) and (entry.dataset_key, entry.action) not in excluded
        ],
        "retiring_feature_count": sum(
            1
            for entry in entries
            if entry.action in _RETIRING_ACTIONS
            and (entry.dataset_key, entry.action) not in excluded
            and not _is_held(entry, held or frozenset())
            and entry.feature_id not in excluded_feature_ids
        ),
        "excluded_features": [
            {
                "feature_id": entry.feature_id,
                "dataset_key": entry.dataset_key,
                "action": entry.action,
            }
            for entry in sorted(entries, key=lambda entry: entry.feature_id)
            if entry.feature_id in excluded_feature_ids
        ],
    }


async def run_mcst_theme_plan(
    engine: AsyncEngine,
    *,
    samples: int,
    exclusions: tuple[TransitionExclusion, ...] = (),
    excluded_feature_ids: frozenset[str] = frozenset(),
) -> tuple[dict[str, Any], list[PlanEntry], TransitionPlan]:
    """읽기 전용 transaction에서 계획을 만든다. ``(보고서, 퇴역 예정 계획 행, 실행 계획)``.

    ``exclusions``(:func:`parse_exclusions`)는 DB를 읽은 뒤 메모리에서만 적용한다 — 읽기 전용
    transaction은 그대로다. 퇴역 예정 계획 행(``--ids-out``)에서도 빠진다.
    ``excluded_feature_ids``(사람이 표본에서 뺀 장소)는 전환 목록에 아예 넣지 않는다.
    MCST 장소가 아닌 id가 섞이거나, 뺀 장소로 합쳐지는 장소가 남으면 ``ValueError``다.
    """

    async with AsyncSession(engine) as session, session.begin():
        await session.execute(text("SET TRANSACTION READ ONLY"))
        features = await fetch_mcst_plan_features(
            session, datasets=mcst_plan_dataset_configs()
        )
        held = await _dedup_case_provider_ids(session)
    unknown = excluded_feature_ids - {feature.feature_id for feature in features}
    if unknown:
        raise ValueError(f"제외할 장소 가운데 활성 MCST 장소가 아닌 것: {sorted(unknown)}")
    entries = plan_existing_features(features)
    excluded = frozenset(exclusions)
    movable = [
        entry
        for entry in entries
        if not _is_held(entry, held or frozenset())
        and entry.feature_id not in excluded_feature_ids
    ]
    retiring = sorted(
        (
            entry
            for entry in movable
            if entry.action in _RETIRING_ACTIONS
            and (entry.dataset_key, entry.action) not in excluded
        ),
        key=lambda entry: entry.feature_id,
    )
    into_excluded = sorted(
        entry.feature_id
        for entry in retiring
        if entry.target_feature_id in excluded_feature_ids
    )
    if into_excluded:
        raise ValueError(f"제외한 장소로 합쳐지는 장소가 있다. 함께 제외한다: {into_excluded}")
    transition = build_transition_plan(
        movable,
        revisions={feature.feature_id: feature.row_revision for feature in features},
        rule_version=THEME_ATTACH_RULE_VERSION,
        exclusions=exclusions,
    )
    report = plan_report(
        features,
        entries,
        samples=samples,
        exclusions=transition.exclusions,
        held=held,
        excluded_feature_ids=excluded_feature_ids,
    )
    report["plan_sha256"] = transition.plan_sha256
    return report, retiring, transition


async def _require_transition_login(engine: AsyncEngine) -> None:
    async with AsyncSession(engine) as probe:
        login = await probe.scalar(text("SELECT session_user::text"))
    if login != TRANSITION_LOGIN:
        # 사건 writer가 이 로그인만 받는다 — 다른 로그인이면 모든 Feature가 실패한다.
        raise ValueError(f"DSN 로그인이 {TRANSITION_LOGIN}가 아니다: {login!r}")


async def run_mcst_theme_transition(
    engine: AsyncEngine,
    *,
    plan: TransitionPlan,
    batch_size: int,
    execute: bool,
    max_batches: int | None = None,
    sample_per_action: int | None = None,
    exclusions: tuple[TransitionExclusion, ...] = (),
) -> dict[str, Any]:
    """계획을 batch로 실행한다. ``execute``가 아니면 batch마다 되감는 **리허설**이다.

    batch 하나가 transaction 하나다. 실행 중 Feature 하나라도 ``error``면 그 batch를 통째로
    되감고 멈춘다 — 앞 batch는 남고, 다시 돌리면 이미 commit된 batch는 건너뛴다
    (``(plan_sha256, batch_size, batch_index)``). DSN 로그인은 ``ktm_feature_service``여야 한다.

    ``exclusions``(실행자가 다시 말한 ``--exclude``)는 계획에 기록된 제외와 정확히 같아야 한다 —
    다르면 DB에 닿기 전에 ``ValueError``. 제외된 행(``plan.excluded_items``)은 돌리지 않는다.
    """

    if batch_size <= 0:
        raise ValueError("batch_size must be positive")
    check_plan_exclusions(plan, exclusions)
    await _require_transition_login(engine)
    totals: Counter[str] = Counter()
    batches_done = 0
    batches_skipped = 0
    errors: list[dict[str, Any]] = []
    items = plan.items
    if sample_per_action is not None:
        if execute:
            raise ValueError("표본 리허설은 실행(--execute)과 함께 쓸 수 없다")
        # 리허설 전용: action마다 앞 N개만. 되감으므로 batch 번호가 실행과 달라도 남는 것이 없다.
        seen: Counter[str] = Counter()
        picked: list[TransitionPlanItem] = []
        for item in items:
            if seen[item.action] < sample_per_action:
                seen[item.action] += 1
                picked.append(item)
        items = tuple(picked)
    for batch_index, start in enumerate(range(0, len(items), batch_size)):
        if max_batches is not None and batch_index >= max_batches:
            break
        chunk = items[start : start + batch_size]
        async with AsyncSession(engine) as session:
            transaction = await session.begin()
            try:
                result = await execute_transition_batch(
                    session,
                    plan=plan,
                    batch_size=batch_size,
                    batch_index=batch_index,
                    items=chunk,
                )
            except BaseException:
                await transaction.rollback()
                raise
            failed = [outcome for outcome in result.outcomes if outcome.status == "error"]
            if execute and not failed:
                await transaction.commit()
            else:
                # 실행 중 실패가 하나라도 있으면 그 batch를 통째로 되감고 멈춘다 — 전부 실패한
                # batch가 commit돼 재실행을 막는 일을 없앤다(R4 적대 리뷰).
                await transaction.rollback()
        if result.skipped_batch:
            batches_skipped += 1
            continue
        if execute and failed:
            errors.extend(asdict(outcome) for outcome in failed)
            return {
                "mode": "execute",
                "aborted_at_batch": batch_index,
                "plan_sha256": plan.plan_sha256,
                "exclusions": [":".join(pair) for pair in plan.exclusions],
                "excluded_items": len(plan.excluded_items),
                "items": len(items),
                "batch_size": batch_size,
                "batches_run": batches_done,
                "batches_already_committed": batches_skipped,
                "counts": dict(sorted(totals.items())),
                "errors": errors[:200],
            }
        batches_done += 1
        totals.update(result.counts())
        errors.extend(
            asdict(outcome) for outcome in result.outcomes if outcome.status == "error"
        )
    skipped_items = sum(
        count
        for key, count in totals.items()
        if key.rsplit(":", 1)[1].startswith("stale_") or key.endswith(":conflict")
    )
    return {
        "mode": "execute" if execute else "rehearsal",
        # 건너뛴 Feature는 같은 (sha, 크기)로는 다시 시도되지 않는다 — 새 계획을 뽑아야 한다.
        "skipped_items": skipped_items,
        "plan_sha256": plan.plan_sha256,
        "exclusions": [":".join(pair) for pair in plan.exclusions],
        "excluded_items": len(plan.excluded_items),
        "items": len(items),
        "batch_size": batch_size,
        "batches_run": batches_done,
        "batches_already_committed": batches_skipped,
        "counts": dict(sorted(totals.items())),
        "errors": errors[:200],
    }


async def run_mcst_theme_transition_undo(
    engine: AsyncEngine,
    *,
    plan_sha256: str,
    execute: bool,
    last_batches: int | None = None,
    feature_ids: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """실행한 전환을 나중 batch부터 되돌린다.

    ``execute``면 batch 하나가 transaction 하나다. ``error``가 하나라도 나면 그 batch를 되감고
    멈춘다 — 앞서 되돌린 batch는 남고, 다시 돌리면 이어서 한다. 리허설은 뒤 batch를 되돌린 상태를
    앞 batch가 봐야 하므로 전부를 한 transaction에서 돌리고 끝에 되감는다(그동안 쓰기 잠금을 쥔다).
    """

    if last_batches is not None and last_batches <= 0:
        raise ValueError("last_batches must be positive")
    await _require_transition_login(engine)
    totals: Counter[str] = Counter()
    skipped: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    batches_run = 0
    async with AsyncSession(engine) as session:
        batch_ids = await list_transition_batches(session, plan_sha256=plan_sha256)
        await session.rollback()
        if not batch_ids:
            raise ValueError("이 계획으로 실행한 batch가 없다")
        for batch_id in batch_ids[:last_batches]:
            result = await undo_transition_batch(
                session, batch_id=batch_id, feature_ids=feature_ids
            )
            failed = [asdict(item) for item in result.outcomes if item.status == "error"]
            errors.extend(failed)
            if execute and failed:
                await session.rollback()
                break
            if execute:
                await session.commit()
            batches_run += 1
            totals.update(result.counts())
            skipped.extend(
                asdict(item)
                for item in result.outcomes
                if item.status in {"changed", "later_item", "conflict"}
            )
        await session.rollback()
    if feature_ids is not None and not errors and sum(totals.values()) != len(set(feature_ids)):
        raise ValueError("장부에 없는 Feature가 있다(있는 것은 처리했다)")
    return {
        "mode": "execute" if execute else "rehearsal",
        "plan_sha256": plan_sha256,
        "batches_found": len(batch_ids),
        "batches_run": batches_run,
        "counts": dict(sorted(totals.items())),
        "skipped_items": len(skipped),
        "skipped": skipped[:200],
        "errors": errors[:200],
    }


PAIRS_FORMAT: Final = "kor-travel-map.feature-merge-pairs.v1"


async def run_mcst_theme_transition_pairs(
    engine: AsyncEngine, *, plan_sha256: str
) -> dict[str, Any]:
    """합친 장소의 옛·새 UUID 짝. PinVi가 저장된 참조를 옮길 때 읽는다(읽기 전용)."""

    async with AsyncSession(engine) as session, session.begin():
        await session.execute(text("SET TRANSACTION READ ONLY"))
        pairs = await list_transition_pairs(session, plan_sha256=plan_sha256)
    material = "".join(f"{old}\t{new}\n" for old, new in pairs)
    return {
        "format": PAIRS_FORMAT,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "plan_sha256": plan_sha256,
        "pair_count": len(pairs),
        "pairs_sha256": hashlib.sha256(material.encode("utf-8")).hexdigest(),
        "pairs": [{"old_feature_uuid": old, "new_feature_uuid": new} for old, new in pairs],
    }
