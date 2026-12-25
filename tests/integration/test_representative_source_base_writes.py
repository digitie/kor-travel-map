"""462(ADR-133): 다중 원천 Feature의 base field는 대표 원천만 쓴다 — 실제 owned PG.

synthetic source(provider SDK 증거가 아니다). 한 Feature에 primary 원천 둘을 붙이고 provider patch
procedure를 원천마다 부른다.

- 비대표 원천의 관측은 base·effective를 바꾸지 않고 원천별 보조 관측
  (``feature.feature_secondary_source_fields``)에 남는다 — ``visitor_info`` 포함.
- 원천 하나인 Feature는 종전과 같다(보조 관측 없음).
- 대표가 바뀌면(연결 삭제·철회 #1575·병합) 그 Feature가 재투영 대기열에 들고, P를 쥔 writer가
  ``drain_base_reprojection``으로 새 대표의 관측을 다시 투영하며 밀려난 원천의 값은 보조 관측으로
  옮긴다. 철회가 풀리면 되돌아간다.
- 적재 fan-out: claim Feature에 쓴 관측이 그 원천이 primary로 붙은 다른 Feature에도 간다(대표면
  base, 아니면 보조 관측).
- (리뷰 M1) drain은 항목마다 실패를 격리한다 — 지워진 parent를 가리키는 관측·registry에서 퇴역한
  path가 그 항목만 대기열에 남기고(``attempts``·``last_error``) writer transaction은 계속된다.
  비대표 관측도 registry 검증을 먼저 통과해야 보조 관측에 남는다.
- (리뷰 M2) 대표 규칙은 dataset이 비활성인 primary를 뒤로 미룬다(461 master 보호와 같다). notice
  종료 시각은 살아 있는 대표 명의로 base에 닿고, 닿지 못하면 보고한다.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from kortravelmap.core.ids import make_payload_hash, make_source_record_key
from kortravelmap.infra import feature_repo
from kortravelmap.infra.consistency import CONSISTENCY_CASES
from kortravelmap.infra.merge_repo import apply_feature_merge
from tests.integration._owned_pg import (
    scalar_container as scalar_container,
)
from tests.integration._owned_pg import (
    scalar_engines as scalar_engines,
)
from tests.integration.test_provider_base_update_first import _gate, _patch, _seed

pytestmark = pytest.mark.integration

_VA = {"source": "museum", "attribution": "문화체육관광부", "usage_hours": "09:00~18:00"}
_VB = {"source": "tourapi", "attribution": "한국관광공사", "usage_hours": "10:00~17:00"}
_A_VALUES = {
    "core.name": "국립중앙박물관",
    "place.phones": ["02-0000-0001"],
    "place.facility_info": {"note": "A", "visitor_info": _VA},
}
_B_VALUES = {
    "core.name": "국립중앙박물관(관광공사)",
    "place.phones": ["02-0000-0002"],
    "place.facility_info": {"note": "B", "visitor_info": _VB},
}
_A_COORD = {"core.coord": "POINT(126.98 37.52)"}
_B_COORD = {"core.coord": "POINT(126.99 37.53)"}


async def _add_source(
    engine: AsyncEngine, seed: dict[str, Any], *, offset: str
) -> dict[str, Any]:
    """``seed``의 Feature에 원천 하나를 더 붙인다 — 연결 시각은 첫 연결 + ``offset``."""

    identity = uuid4().hex
    raw = {"fixture": identity, "kind": seed["kind"]}
    payload_hash = make_payload_hash(raw)
    record = make_source_record_key(
        provider="map462-synthetic",
        dataset_key=identity,
        source_entity_type=str(seed["kind"]),
        source_entity_id=identity,
        raw_payload_hash=payload_hash,
    )
    entity = feature_repo._make_source_entity_key(
        provider="map462-synthetic",
        dataset_key=identity,
        source_entity_type=str(seed["kind"]),
        source_entity_id=identity,
    )
    async with AsyncSession(engine) as session, session.begin():
        await _gate(session)
        dataset = await session.scalar(
            text("""INSERT INTO provider_sync.provider_datasets
            (provider,dataset_key,display_name,source_kind)
            VALUES('map462-synthetic',:identity,'462 synthetic','manual')
            RETURNING provider_dataset_id"""),
            {"identity": identity},
        )
        params = {
            "feature": seed["feature"],
            "dataset": dataset,
            "entity": entity,
            "record": record,
            "hash": payload_hash,
            "kind": seed["kind"],
            "raw": json.dumps(raw),
            "identity": identity,
        }
        for statement in (
            """INSERT INTO provider_sync.source_entities
                (source_entity_key,provider_dataset_id,source_entity_type,source_entity_id,
                 first_seen_at,last_seen_at)
                VALUES(:entity,:dataset,:kind,:identity,now(),now())""",
            """INSERT INTO provider_sync.source_records
                (source_record_key,source_entity_key,raw_data,raw_payload_hash,fetched_at)
                VALUES(:record,:entity,CAST(:raw AS jsonb),:hash,now())""",
            """INSERT INTO provider_sync.source_entity_heads
                (source_entity_key,current_source_record_key,observed_at)
                VALUES(:entity,:record,now())""",
        ):
            await session.execute(text(statement), params)
        await _link(session, params, seed["feature"], offset=offset, first_entity=seed["entity"])
    return params


async def _link(
    session: AsyncSession,
    source: dict[str, Any],
    feature_id: str,
    *,
    offset: str,
    first_entity: str,
) -> None:
    await session.execute(
        text("""INSERT INTO provider_sync.source_links
        (feature_id,source_entity_key,source_role,match_method,confidence,created_at)
        SELECT CAST(:feature AS uuid),:entity,'primary','fixture',100,
               first.created_at + CAST(CAST(:offset AS text) AS interval)
        FROM provider_sync.source_links AS first
        WHERE first.feature_id = CAST(:feature AS uuid) AND first.source_entity_key = :first"""),
        {
            "feature": feature_id,
            "entity": source["entity"],
            "offset": offset,
            "first": first_entity,
        },
    )


def _for(source: dict[str, Any], feature_id: str) -> dict[str, Any]:
    """다른 Feature에 대한 같은 원천의 patch 인자."""
    return {**source, "feature": feature_id}


async def _patch_in_tx(
    engine: AsyncEngine, source: dict[str, Any], values: dict[str, Any], geometry: dict[str, Any]
) -> Any:
    async with AsyncSession(engine) as session, session.begin():
        await _gate(session)
        return await _patch(session, source, values, geometry)


async def _state(engine: AsyncEngine, feature_id: str) -> dict[str, Any]:
    async with AsyncSession(engine) as session:
        row = (
            await session.execute(
                text("""
            SELECT f.name, f.row_revision, x_extension.st_astext(f.coord) AS coord,
                   p.phones, p.facility_info, ps.source_entity_key AS representative,
                   (SELECT array_agg(DISTINCT b.source_entity_key)
                      FROM feature.feature_base_field_values b
                     WHERE b.feature_id = f.feature_id) AS base_owners
            FROM feature.features f
            JOIN feature.feature_places p USING (feature_id)
            JOIN feature.feature_primary_sources ps USING (feature_id)
            WHERE f.feature_id = CAST(:feature AS uuid)"""),
                {"feature": feature_id},
            )
        ).mappings().one()
        secondary = {
            str(r["source_entity_key"]): dict(r)
            for r in (
                await session.execute(
                    text("""
                SELECT source_entity_key, field_values, geometry_wkt, source_record_key
                FROM feature.feature_secondary_source_fields
                WHERE feature_id = CAST(:feature AS uuid)"""),
                    {"feature": feature_id},
                )
            ).mappings()
        }
    return {**dict(row), "secondary": secondary}


async def _two_source_feature(engine: AsyncEngine) -> tuple[dict[str, Any], dict[str, Any]]:
    """A(먼저 붙음 = 대표)가 base를 쓴 Feature에 B(나중)를 붙인다."""
    a = await _seed(engine, "place")
    await _patch_in_tx(engine, a, _A_VALUES, _A_COORD)
    b = await _add_source(engine, a, offset="1 day")
    return a, b


async def test_single_source_feature_writes_base_without_secondary(scalar_engines) -> None:  # type: ignore[no-untyped-def]
    admin, runtime = scalar_engines
    a = await _seed(admin, "place")
    out = await _patch_in_tx(runtime, a, _A_VALUES, _A_COORD)
    assert out["o_applied_field_count"] == 4
    state = await _state(admin, a["feature"])
    assert state["name"] == "국립중앙박물관"
    assert state["facility_info"]["visitor_info"] == _VA
    assert state["base_owners"] == [a["entity"]]
    assert state["secondary"] == {}
    assert out["o_row_revision"] == state["row_revision"]


async def test_non_representative_observation_keeps_base_and_is_kept(scalar_engines) -> None:  # type: ignore[no-untyped-def]
    admin, runtime = scalar_engines
    a, b = await _two_source_feature(admin)
    before = await _state(admin, a["feature"])
    assert before["representative"] == a["entity"]

    out = await _patch_in_tx(runtime, b, _B_VALUES, _B_COORD)
    # 비대표: base·effective·revision 그대로, 적용 field 0.
    assert out["o_applied_field_count"] == 0
    assert out["o_row_revision"] == before["row_revision"]
    after = await _state(admin, a["feature"])
    for key in ("name", "coord", "phones", "facility_info", "row_revision", "base_owners"):
        assert after[key] == before[key], key
    # B의 관측(visitor_info 포함)은 원천별 보조 관측으로 남는다.
    kept = after["secondary"][b["entity"]]
    assert kept["field_values"]["core.name"] == "국립중앙박물관(관광공사)"
    assert kept["field_values"]["place.facility_info"]["visitor_info"] == _VB
    assert kept["geometry_wkt"] == _B_COORD
    assert kept["source_record_key"] == b["record"]
    # 일부 field만 다시 오면 field 단위로 병합한다(base ledger와 같은 의미).
    await _patch_in_tx(runtime, b, {"core.name": "관광공사 새 이름"}, {})
    merged = (await _state(admin, a["feature"]))["secondary"][b["entity"]]
    assert merged["field_values"]["core.name"] == "관광공사 새 이름"
    assert merged["field_values"]["place.facility_info"]["visitor_info"] == _VB
    # 대표의 갱신은 종전대로 base를 쓴다.
    await _patch_in_tx(runtime, a, {"core.name": "국립중앙박물관 본관"}, {})
    assert (await _state(admin, a["feature"]))["name"] == "국립중앙박물관 본관"


async def test_unlinking_the_representative_reprojects_at_commit(scalar_engines) -> None:  # type: ignore[no-untyped-def]
    admin, runtime = scalar_engines
    a, b = await _two_source_feature(admin)
    await _patch_in_tx(runtime, b, _B_VALUES, _B_COORD)
    async with AsyncSession(admin) as session, session.begin():
        await _gate(session)
        await session.execute(
            text(
                "DELETE FROM provider_sync.source_links "
                "WHERE feature_id = CAST(:feature AS uuid) AND source_entity_key = :entity"
            ),
            a,
        )
        # 대표만 바뀌고 base는 아직 그대로다 — 대기열에 들었다.
        assert (
            await session.scalar(
                text("SELECT name FROM feature.features WHERE feature_id = CAST(:feature AS uuid)"),
                a,
            )
        ) == "국립중앙박물관"
        assert await session.scalar(
            text(
                "SELECT count(*) FROM feature.feature_base_reprojection_queue "
                "WHERE feature_id = CAST(:feature AS uuid)"
            ),
            a,
        ) == 1
        drained = await feature_repo.drain_base_reprojection(session)
        assert (drained.reprojected, drained.skipped, drained.failed) == (1, 0, 0)
    state = await _state(admin, a["feature"])
    assert state["representative"] == b["entity"]
    assert state["name"] == "국립중앙박물관(관광공사)"
    assert state["coord"] == "POINT(126.99 37.53)"
    assert state["facility_info"]["visitor_info"] == _VB
    assert state["base_owners"] == [b["entity"]]
    # 대표가 된 원천의 보조 관측은 소비됐고, 연결이 끊긴 A의 것은 FK로 지워졌다.
    assert state["secondary"] == {}


async def test_withdrawal_moves_base_to_the_live_source_and_back(scalar_engines) -> None:  # type: ignore[no-untyped-def]
    admin, runtime = scalar_engines
    a, b = await _two_source_feature(admin)
    await _patch_in_tx(runtime, b, _B_VALUES, _B_COORD)

    async with AsyncSession(admin) as session, session.begin():
        await session.execute(
            text(
                "UPDATE provider_sync.source_entities SET withdrawn_at = clock_timestamp(), "
                "withdrawal_reason = 'provider_withdrawn' WHERE source_entity_key = :entity"
            ),
            a,
        )
        await feature_repo.drain_base_reprojection(session)
    withdrawn = await _state(admin, a["feature"])
    # #1575: 철회된 원천은 대표에서 물러나고 base는 아직 주장하는 원천 값이 된다.
    assert withdrawn["representative"] == b["entity"]
    assert withdrawn["name"] == "국립중앙박물관(관광공사)"
    assert withdrawn["facility_info"]["visitor_info"] == _VB
    assert withdrawn["base_owners"] == [b["entity"]]
    # 밀려난 A의 값(방문 안내 포함)은 잃지 않는다.
    assert set(withdrawn["secondary"]) == {a["entity"]}
    kept_a = withdrawn["secondary"][a["entity"]]
    assert kept_a["field_values"]["core.name"] == "국립중앙박물관"
    assert kept_a["field_values"]["place.facility_info"]["visitor_info"] == _VA
    assert kept_a["geometry_wkt"] == _A_COORD

    # 철회 중에도 B의 갱신은 base를 쓴다(대표).
    await _patch_in_tx(runtime, b, {"core.name": "관광공사 갱신"}, {})
    assert (await _state(admin, a["feature"]))["name"] == "관광공사 갱신"

    async with AsyncSession(admin) as session, session.begin():
        await session.execute(
            text(
                "UPDATE provider_sync.source_entities SET withdrawn_at = NULL, "
                "withdrawal_reason = NULL WHERE source_entity_key = :entity"
            ),
            a,
        )
        await feature_repo.drain_base_reprojection(session)
    restored = await _state(admin, a["feature"])
    assert restored["representative"] == a["entity"]
    assert restored["name"] == "국립중앙박물관"
    assert restored["coord"] == "POINT(126.98 37.52)"
    assert restored["facility_info"]["visitor_info"] == _VA
    assert restored["base_owners"] == [a["entity"]]
    assert set(restored["secondary"]) == {b["entity"]}
    assert restored["secondary"][b["entity"]]["field_values"]["core.name"] == "관광공사 갱신"


async def test_fan_out_reaches_the_master_through_the_loser_claim(scalar_engines) -> None:  # type: ignore[no-untyped-def]
    """병합된 원천 B의 claim은 loser L에 남는다 — L에 쓴 관측이 master M에도 간다."""
    admin, runtime = scalar_engines
    m = await _seed(admin, "place")
    await _patch_in_tx(runtime, m, _A_VALUES, _A_COORD)
    loser = await _seed(admin, "place")  # B = loser의 원천(claim은 loser)
    await _patch_in_tx(runtime, loser, _B_VALUES, _B_COORD)
    async with AsyncSession(admin) as session, session.begin():
        await _gate(session)
        await _link(session, loser, m["feature"], offset="1 day", first_entity=m["entity"])

    async def load_b(values: dict[str, Any]) -> None:
        async with AsyncSession(runtime) as session, session.begin():
            await _gate(session)
            membership = feature_repo._ProviderSourceMembership(
                source_entity_key=loser["entity"], source_record_key=loser["record"]
            )
            revision = await session.scalar(
                text(
                    "SELECT row_revision FROM feature.features "
                    "WHERE feature_id = CAST(:feature AS uuid)"
                ),
                loser,
            )
            await feature_repo._apply_provider_field_values(
                session,
                feature_id=loser["feature"],
                provider_dataset_id=loser["dataset"],
                source_membership=membership,
                expected_row_revision=int(revision),
                values=json.dumps(values, ensure_ascii=False),
                geometry_wkt="{}",
            )
            await feature_repo._fan_out_provider_field_values(
                session,
                claim_feature_id=loser["feature"],
                feature_kind="place",
                provider_dataset_id=loser["dataset"],
                source_membership=membership,
                values=json.dumps(values, ensure_ascii=False),
                geometry_wkt="{}",
            )

    await load_b({"core.name": "관광공사 갱신"})
    master = await _state(admin, m["feature"])
    # M에서 B는 대표가 아니다 — base는 A 그대로, B는 보조 관측.
    assert master["representative"] == m["entity"]
    assert master["name"] == "국립중앙박물관"
    assert master["secondary"][loser["entity"]]["field_values"]["core.name"] == "관광공사 갱신"
    assert (await _state(admin, loser["feature"]))["name"] == "관광공사 갱신"

    # B가 M의 대표라면(더 먼저 붙은 연결) fan-out이 M의 base를 쓴다.
    async with AsyncSession(admin) as session, session.begin():
        await session.execute(
            text(
                "UPDATE provider_sync.source_links SET created_at = created_at - interval '2 days' "
                "WHERE feature_id = CAST(:feature AS uuid) AND source_entity_key = :entity"
            ),
            {"feature": m["feature"], "entity": loser["entity"]},
        )
        await feature_repo.drain_base_reprojection(session)
    # 대표가 B로 바뀌어 B의 관측(보조 관측)으로 다시 투영됐다.
    reprojected = await _state(admin, m["feature"])
    assert reprojected["representative"] == loser["entity"]
    assert reprojected["name"] == "관광공사 갱신"
    assert set(reprojected["secondary"]) == {m["entity"]}
    await load_b({"core.name": "관광공사 두 번째 갱신"})
    assert (await _state(admin, m["feature"]))["name"] == "관광공사 두 번째 갱신"


async def test_merge_with_an_older_loser_source_reprojects_from_the_loser(scalar_engines) -> None:  # type: ignore[no-untyped-def]
    """ADR-125: loser 연결이 더 오래되면 병합 뒤 대표가 loser 원천이 된다 — base도 따라간다."""
    admin, runtime = scalar_engines
    master = await _seed(admin, "place")
    await _patch_in_tx(runtime, master, _A_VALUES, _A_COORD)
    loser = await _seed(admin, "place")
    await _patch_in_tx(runtime, loser, _B_VALUES, _B_COORD)
    async with AsyncSession(admin) as session, session.begin():
        await session.execute(
            text(
                "UPDATE provider_sync.source_links "
                "SET created_at = created_at - interval '30 days' "
                "WHERE feature_id = CAST(:feature AS uuid)"
            ),
            loser,
        )
    async with AsyncSession(runtime) as session, session.begin():
        await apply_feature_merge(
            session, master_id=master["feature"], loser_id=loser["feature"], reason="462 test"
        )
    merged = await _state(admin, master["feature"])
    assert merged["representative"] == loser["entity"]
    assert merged["name"] == "국립중앙박물관(관광공사)"
    assert merged["facility_info"]["visitor_info"] == _VB
    assert merged["base_owners"] == [loser["entity"]]
    # 밀려난 master 원천의 값은 보조 관측으로 남는다.
    assert merged["secondary"][master["entity"]]["field_values"]["place.facility_info"][
        "visitor_info"
    ] == _VA


async def _unlink(session: AsyncSession, source: dict[str, Any]) -> None:
    await session.execute(
        text(
            "DELETE FROM provider_sync.source_links "
            "WHERE feature_id = CAST(:feature AS uuid) AND source_entity_key = :entity"
        ),
        source,
    )


async def _queue_row(session: AsyncSession, feature_id: str) -> dict[str, Any] | None:
    row = (
        await session.execute(
            text(
                "SELECT attempts, last_error, last_failed_at IS NOT NULL AS failed_at "
                "FROM feature.feature_base_reprojection_queue "
                "WHERE feature_id = CAST(:feature AS uuid)"
            ),
            {"feature": feature_id},
        )
    ).mappings().one_or_none()
    return None if row is None else dict(row)


async def test_f11_and_backlog_see_a_base_left_by_the_old_representative(scalar_engines) -> None:  # type: ignore[no-untyped-def]
    """대표가 바뀐 뒤 재투영 전까지만 F11과 대기열에 잡힌다."""
    admin, runtime = scalar_engines
    a, b = await _two_source_feature(admin)
    await _patch_in_tx(runtime, b, _B_VALUES, _B_COORD)
    sql = next(case.sql for case in CONSISTENCY_CASES if case.code == "F11")

    async def _found(session: AsyncSession) -> bool:
        rows = await session.execute(text(sql))
        return a["feature"] in {str(row.id) for row in rows}

    async with AsyncSession(runtime) as session:
        assert not await _found(session)
        before = await feature_repo.read_base_reprojection_backlog(session)
    async with AsyncSession(admin) as session, session.begin():
        await _gate(session)
        await session.execute(
            text(
                "UPDATE provider_sync.source_entities "
                "SET withdrawn_at = now(), withdrawal_reason = 'provider_snapshot_absent' "
                "WHERE source_entity_key = :entity"
            ),
            a,
        )
    async with AsyncSession(runtime) as session:
        assert await _found(session)
        waiting = await feature_repo.read_base_reprojection_backlog(session)
        assert (waiting.queued, waiting.held) == (before.queued + 1, before.held)
    async with AsyncSession(admin) as session, session.begin():
        await _gate(session)
        await feature_repo.drain_base_reprojection(session)
    async with AsyncSession(runtime) as session:
        assert not await _found(session)


async def test_drain_isolates_a_poisoned_item_and_keeps_the_writer(scalar_engines) -> None:  # type: ignore[no-untyped-def]
    """없는 parent를 가리키는 관측(FK 위반) — 그 항목만 대기열에 남고 writer는 계속된다."""
    admin, runtime = scalar_engines
    poisoned_a, poisoned_b = await _two_source_feature(admin)
    healthy_a, healthy_b = await _two_source_feature(admin)
    # B의 관측이 이제는 없는 parent를 가리킨다(병합·purge로 사라진 부모의 모양).
    await _patch_in_tx(
        runtime, poisoned_b, {**_B_VALUES, "core.parent_feature_id": str(uuid4())}, _B_COORD
    )
    await _patch_in_tx(runtime, healthy_b, _B_VALUES, _B_COORD)

    async with AsyncSession(admin) as session, session.begin():
        await _gate(session)
        await _unlink(session, poisoned_a)
        await _unlink(session, healthy_a)
        drained = await feature_repo.drain_base_reprojection(session)
        assert (drained.reprojected, drained.skipped, drained.failed) == (1, 0, 1)
        held = await _queue_row(session, poisoned_a["feature"])
        assert held is not None
        assert held["attempts"] == 1
        assert held["failed_at"]
        assert str(held["last_error"]).startswith("23503 ")
        assert await _queue_row(session, healthy_a["feature"]) is None
        # writer transaction은 살아 있다 — 이어지는 쓰기와 commit이 된다.
        await session.execute(text("SELECT 1"))
    poisoned = await _state(admin, poisoned_a["feature"])
    # 실패한 항목의 변경은 되돌려졌다 — base는 옛 대표 A의 값 그대로, 대표만 B.
    assert poisoned["representative"] == poisoned_b["entity"]
    assert poisoned["name"] == "국립중앙박물관"
    healthy = await _state(admin, healthy_a["feature"])
    assert healthy["name"] == "국립중앙박물관(관광공사)"
    assert healthy["base_owners"] == [healthy_b["entity"]]

    # 같은 항목은 다음 drain이 다시 시도하고(5회 미만), 실패가 쌓인다.
    async with AsyncSession(admin) as session, session.begin():
        drained = await feature_repo.drain_base_reprojection(session)
        assert (drained.reprojected, drained.failed) == (0, 1)
        held = await _queue_row(session, poisoned_a["feature"])
        assert held is not None
        assert held["attempts"] == 2
        # 같은 모듈 DB를 쓰는 다음 시험이 이 항목을 세지 않게 치운다(운영에서는 원인을 고친다).
        await session.execute(
            text(
                "DELETE FROM feature.feature_base_reprojection_queue "
                "WHERE feature_id = CAST(:feature AS uuid)"
            ),
            poisoned_a,
        )


async def test_drain_holds_an_item_whose_path_was_retired_then_retries(scalar_engines) -> None:  # type: ignore[no-untyped-def]
    """registry에서 퇴역한 path를 담은 관측 — 실패로 남고, 고쳐지면 다음 drain이 재투영한다."""
    admin, runtime = scalar_engines
    a, b = await _two_source_feature(admin)
    await _patch_in_tx(runtime, b, _B_VALUES, _B_COORD)
    async with AsyncSession(admin) as session, session.begin():
        await _gate(session)
        await session.execute(
            text(
                "UPDATE ops.feature_override_field_paths SET provider_writable = false "
                "WHERE field_path = 'place.phones'"
            )
        )
        await _unlink(session, a)
        drained = await feature_repo.drain_base_reprojection(session)
        assert (drained.reprojected, drained.failed) == (0, 1)
        held = await _queue_row(session, a["feature"])
        assert held is not None
        assert "provider cannot write field path place.phones" in str(held["last_error"])
        # registry가 돌아오면(같은 transaction) 다음 drain이 다시 시도해 재투영한다.
        await session.execute(
            text(
                "UPDATE ops.feature_override_field_paths SET provider_writable = true "
                "WHERE field_path = 'place.phones'"
            )
        )
        drained = await feature_repo.drain_base_reprojection(session)
        assert (drained.reprojected, drained.failed) == (1, 0)
        assert await _queue_row(session, a["feature"]) is None
    state = await _state(admin, a["feature"])
    assert state["name"] == "국립중앙박물관(관광공사)"
    assert state["phones"] == ["02-0000-0002"]


async def test_non_representative_observation_is_validated_first(scalar_engines) -> None:  # type: ignore[no-untyped-def]
    """registry에 없는 path는 비대표 관측이라도 거부한다 — 보조 관측에 조용히 쌓이지 않는다."""
    admin, runtime = scalar_engines
    a, b = await _two_source_feature(admin)
    with pytest.raises(DBAPIError, match="ck_feature_provider_field_path|provider cannot write"):
        await _patch_in_tx(runtime, b, {**_B_VALUES, "core.not_a_registered_path": "x"}, {})
    with pytest.raises(DBAPIError, match="ck_feature_provider_field_path|provider cannot write"):
        await _patch_in_tx(runtime, b, {"core.name": "B"}, {"core.coord": ""})
    assert (await _state(admin, a["feature"]))["secondary"] == {}


async def _set_dataset_active(engine: AsyncEngine, source: dict[str, Any], active: bool) -> None:
    async with AsyncSession(engine) as session, session.begin():
        await _gate(session)
        await session.execute(
            text(
                "UPDATE provider_sync.provider_datasets SET is_active = :active "
                "WHERE provider_dataset_id = :dataset"
            ),
            {"active": active, "dataset": source["dataset"]},
        )
        await feature_repo.drain_base_reprojection(session)


async def test_inactive_representative_dataset_yields_to_a_live_source(scalar_engines) -> None:  # type: ignore[no-untyped-def]
    """리뷰 M2: 대표 dataset이 비활성이면 살아 있는 원천이 대표다 — 다시 켜면 돌아온다."""
    admin, runtime = scalar_engines
    a, b = await _two_source_feature(admin)
    await _patch_in_tx(runtime, b, _B_VALUES, _B_COORD)

    await _set_dataset_active(admin, a, False)
    inactive = await _state(admin, a["feature"])
    assert inactive["representative"] == b["entity"]
    assert inactive["name"] == "국립중앙박물관(관광공사)"
    assert inactive["base_owners"] == [b["entity"]]
    assert inactive["secondary"][a["entity"]]["field_values"]["core.name"] == "국립중앙박물관"

    await _set_dataset_active(admin, a, True)
    restored = await _state(admin, a["feature"])
    assert restored["representative"] == a["entity"]
    assert restored["name"] == "국립중앙박물관"
    assert restored["base_owners"] == [a["entity"]]


async def _notice_end(engine: AsyncEngine, feature_id: str) -> Any:
    async with AsyncSession(engine) as session:
        return (
            await session.execute(
                text(
                    "SELECT n.valid_end_time, b.source_entity_key "
                    "FROM feature.feature_notices n "
                    "LEFT JOIN feature.feature_base_field_values b "
                    "  ON b.feature_id = n.feature_id AND b.field_path = 'notice.valid_end_time' "
                    "WHERE n.feature_id = CAST(:feature AS uuid)"
                ),
                {"feature": feature_id},
            )
        ).mappings().one()


async def _write_end(
    engine: AsyncEngine, seed: dict[str, Any], scope: dict[str, Any], when: Any
) -> bool:
    async with AsyncSession(engine) as session, session.begin():
        await _gate(session)
        revision = await session.scalar(
            text(
                "SELECT row_revision FROM feature.features "
                "WHERE feature_id = CAST(:feature AS uuid)"
            ),
            seed,
        )
        return await feature_repo._write_notice_end_time(
            session,
            feature_id=seed["feature"],
            provider_dataset_id=scope["dataset"],
            expected_row_revision=int(revision),
            end_time=when,
        )


async def test_notice_end_time_reaches_base_through_the_live_representative(scalar_engines) -> None:  # type: ignore[no-untyped-def]
    """리뷰 M2: 종료 시각은 살아 있는 대표 명의로 base에 닿고, 닿지 못하면 False(보고)다."""
    from datetime import UTC, datetime

    admin, runtime = scalar_engines
    a = await _seed(admin, "notice")
    b = await _add_source(admin, a, offset="1 day")
    await _set_dataset_active(admin, a, False)

    first = datetime(2026, 12, 1, tzinfo=UTC)
    # scope는 비활성 A의 dataset이지만 대표(B)의 명의로 쓴다.
    assert await _write_end(runtime, a, a, first) is True
    ended = await _notice_end(admin, a["feature"])
    assert ended["valid_end_time"] == first
    assert ended["source_entity_key"] == b["entity"]

    # 살아 있는 primary가 없으면(B도 철회) 대표는 가장 먼저 붙은 A(비활성)다 — scope 명의 B는
    # 대표가 아니라 보조 관측으로 간다. 오류로 끝내지 않고 False로 보고한다.
    async with AsyncSession(admin) as session, session.begin():
        await session.execute(
            text(
                "UPDATE provider_sync.source_entities SET withdrawn_at = clock_timestamp(), "
                "withdrawal_reason = 'provider_withdrawn' WHERE source_entity_key = :entity"
            ),
            b,
        )
        await feature_repo.drain_base_reprojection(session)
    assert (await _state_notice_representative(admin, a["feature"])) == a["entity"]
    second = datetime(2026, 12, 2, tzinfo=UTC)
    assert await _write_end(runtime, a, b, second) is False
    assert (await _notice_end(admin, a["feature"]))["valid_end_time"] == first


async def _state_notice_representative(engine: AsyncEngine, feature_id: str) -> Any:
    async with AsyncSession(engine) as session:
        return await session.scalar(
            text(
                "SELECT source_entity_key FROM feature.feature_primary_sources "
                "WHERE feature_id = CAST(:feature AS uuid)"
            ),
            {"feature": feature_id},
        )


async def test_f11_reads_the_base_table_by_feature_only(scalar_engines) -> None:  # type: ignore[no-untyped-def]
    """base는 가장 큰 표 가운데 하나다. 전체 훑기나 색인 전체 읽기 없이 Feature마다 PK로 읽는다."""
    _admin, runtime = scalar_engines
    sql = next(case.sql for case in CONSISTENCY_CASES if case.code == "F11")
    # 작은 시험 표에서는 이 울타리가 없어도 같은 계획이 나온다. 큰 표에서만 갈리므로 글자로 지킨다.
    assert "OFFSET 0" in sql
    async with AsyncSession(runtime) as session:
        await session.execute(text("SET LOCAL enable_seqscan = off"))
        await session.execute(text("SET LOCAL enable_bitmapscan = off"))
        plan = (await session.execute(text("EXPLAIN (FORMAT JSON) " + sql))).scalar_one()

    def _nodes(node: dict[str, Any]) -> list[dict[str, Any]]:
        return [node, *(child for part in node.get("Plans", []) for child in _nodes(part))]

    base = [
        node
        for node in _nodes(plan[0]["Plan"])
        if node.get("Relation Name") == "feature_base_field_values"
    ]
    assert len(base) == 1
    assert "feature_id = multi_primary.feature_id" in base[0]["Index Cond"]
