"""등산 코스 적재가 구간 route를 은퇴시킨 run도 child 완료 seal까지 통과한다(ADR-128 개정).

#1569는 코스 적재(seal 기대값을 그 transaction에서 잡음)와 구간 은퇴를 두 transaction으로 돌려,
은퇴가 1건이라도 있으면 완료 seal이 ``provider load input changed before child completion``
(``ck_tvn40_provider_snapshot_load_input``)으로 실패했다
(prod krforest 57,033건·knps 609건 은퇴 run). 여기서는 실제 asset → client → 실제 tracked
finish(별도 SERIALIZABLE seal)를 탄다. worker 실행은 아니다.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from kortravelmap.dagster.assets import (
    run_feature_geometry_knps_records,
    run_feature_route_krforest_mountain_trails,
)
from kortravelmap.dagster.feature_operation_tracking import (
    EXECUTION_SCOPES_TAG,
    _guard_from_context_async,
    run_tracked_feature_asset,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

import kortravelmap.client as client_module
from kortravelmap.providers.feature_operation_registry import resolve_feature_operation_handler
from kortravelmap.providers.knps import (
    KNPS_TRAIL_COURSE_ENTITY_TYPE,
    KNPS_TRAIL_SEGMENT_ENTITY_TYPE,
    knps_geometry_records_to_bundles,
)
from kortravelmap.providers.knps import PROVIDER_NAME as KNPS_PROVIDER_NAME
from kortravelmap.providers.krforest import (
    MOUNTAIN_TRAIL_COURSE_ENTITY_TYPE,
    MOUNTAIN_TRAIL_SEGMENT_ENTITY_TYPE,
    mountain_trails_to_bundles,
)
from tests.integration._owned_pg import (
    scalar_container as scalar_container,
)
from tests.integration._owned_pg import (
    scalar_engines as scalar_engines,
)
from tests.integration._refresh_policy import refresh_policies_enabled
from tests.integration.test_canonical_provider_operations import (
    _resource_init_context,
    _tracking_context,
)
from tests.integration.test_heritage_collector_tracking import _Geo, _tree
from tests.integration.test_heritage_collector_tracking import (
    collector_client as collector_client,
)
from tests.integration.test_hiking_course_load import _Trail, _trail

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("trail_policies_enabled")]


@pytest.fixture
async def trail_policies_enabled(scalar_engines) -> AsyncIterator[None]:
    """485가 끈 등산로 정책을 켠다."""
    admin, _runtime = scalar_engines
    async with refresh_policies_enabled(admin, ["krforest_mountain_trails", "knps_trails"]):
        yield


_AT = datetime(2026, 11, 28, 9, tzinfo=ZoneInfo("Asia/Seoul"))
_OPERATION = "feature_route_krforest_mountain_trails_job"
_KNPS_OPERATION = "feature_geometry_knps_records_job"


async def _readonly(engine, sql, params=None):
    async with AsyncSession(engine) as session, session.begin():
        await session.execute(text("SET TRANSACTION READ ONLY"))
        return (await session.execute(text(sql), params or {})).mappings().all()


def _segments(mountain_code: str) -> list[_Trail]:
    """한 산의 구간 3개 → 코스 2개(서쪽구간 2구간 + 동쪽구간 1구간)."""
    trails = [
        _trail(1, [(127.000, 37.5), (127.010, 37.5)], segment_name="서쪽구간"),
        _trail(2, [(127.020, 37.5), (127.010, 37.5)], segment_name="서쪽구간"),
        _trail(3, [(127.100, 37.5), (127.140, 37.5)], segment_name="동쪽구간", length_km=3.53),
    ]
    return [
        _Trail(
            name=trail.name,
            source_id=f"{trail.source_id}:{mountain_code}",
            source_file=trail.source_file,
            layer_name=trail.layer_name,
            geometry_type=trail.geometry_type,
            geometry=trail.geometry,
            bbox=trail.bbox,
            raw={**trail.raw, "MNTN_CODE": mountain_code},
        )
        for trail in trails
    ]


async def _active_by_entity_type(engine, provider_dataset_id: int) -> dict[str, int]:
    rows = await _readonly(
        engine,
        """
        SELECT entity.source_entity_type, count(*) FILTER (
                 WHERE feature.lifecycle_state = 'active') AS active
        FROM provider_sync.source_entities entity
        JOIN provider_sync.source_links link ON link.source_entity_key = entity.source_entity_key
        JOIN feature.features feature ON feature.feature_id = link.feature_id
        WHERE entity.provider_dataset_id = :dataset AND link.source_role = 'primary'
        GROUP BY entity.source_entity_type
        """,
        {"dataset": provider_dataset_id},
    )
    return {row["source_entity_type"]: int(row["active"]) for row in rows}


async def test_course_run_that_retires_segments_seals_the_final_state(
    collector_client, monkeypatch
):
    """구간 3건 은퇴 run이 tracked finish·seal까지 성공하고 seal 값은 은퇴 뒤 상태다."""
    admin, runtime, client = collector_client
    run_id = str(uuid4())
    mountain_code = str(900_000_000 + int(uuid4().hex[:6], 16) % 99_999_999)
    records = _segments(mountain_code)
    geo = _Geo()

    # 1) #1569 이전 상태: 구간이 구간 그대로 route Feature로 실려 있다.
    await client.load_feature_bundles(
        await mountain_trails_to_bundles(records, fetched_at=_AT, reverse_geocoder=geo)
    )

    init = _resource_init_context(
        client,
        run_id=run_id,
        tags={"kor_travel_map.operation_key": _OPERATION, "kor_travel_map.trigger_kind": "manual"},
    )
    init.run.job_name = resolve_feature_operation_handler(_OPERATION).job_name
    guard = await _guard_from_context_async(init)
    assert len(guard.memberships) == 1
    await guard.ensure()
    member = guard.memberships[0]
    assert await _active_by_entity_type(admin, member.provider_dataset_id) == {
        MOUNTAIN_TRAIL_SEGMENT_ENTITY_TYPE: 3
    }
    child_id = (await _tree(admin, run_id))[1]["job_id"]

    snapshot_transactions: list[int] = []
    capture = client_module.capture_provider_curation_input
    retire = client_module.retire_features_by_source_entity_ids

    async def capture_probe(session, **kwargs):
        snapshot_transactions.append(
            int(await session.scalar(text("SELECT txid_current()")))
        )
        return await capture(session, **kwargs)

    retire_transactions: list[int] = []

    async def retire_probe(session, **kwargs):
        retire_transactions.append(int(await session.scalar(text("SELECT txid_current()"))))
        return await retire(session, **kwargs)

    monkeypatch.setattr(client_module, "capture_provider_curation_input", capture_probe)
    monkeypatch.setattr(client_module, "retire_features_by_source_entity_ids", retire_probe)

    context = _tracking_context(guard, retry_number=0)
    context.log = logging.getLogger(__name__)
    context.add_output_metadata = lambda _value: None
    context.resources.reverse_geocoder = geo
    context.resources.kor_travel_geo_dataset = geo
    context.resources.fetched_at = _AT
    context.resources.strict_address = "strict"
    context.resources.krforest_mountain_trails = records

    result = await run_tracked_feature_asset(context, run_feature_route_krforest_mountain_trails)

    # 코스 적재·구간 은퇴·seal 캡처가 한 transaction이다 — seal은 한 번만, 은퇴와 같은 txid.
    assert len(snapshot_transactions) == 1
    assert retire_transactions == snapshot_transactions
    assert result.load.bundles_total == 2
    assert result.load.superseded_retired == 3
    assert await _active_by_entity_type(admin, member.provider_dataset_id) == {
        MOUNTAIN_TRAIL_COURSE_ENTITY_TYPE: 2,
        MOUNTAIN_TRAIL_SEGMENT_ENTITY_TYPE: 0,
    }

    # child가 done이고 receipt는 run이 넘긴 seal 값(은퇴 뒤 상태)과 같다.
    tree = await _tree(admin, run_id)
    assert tree[1]["status"] == "done"
    receipt = await _readonly(
        admin,
        "SELECT input_member_count, source_input_set_hash "
        "FROM ops.curation_provider_snapshot_receipts WHERE source_job_id=CAST(:child AS uuid)",
        {"child": child_id},
    )
    assert len(receipt) == 1
    assert receipt[0]["input_member_count"] == result.load.curation_input_member_count
    assert receipt[0]["source_input_set_hash"] == result.load.curation_input_set_hash

    sync_rows = await _readonly(
        admin,
        """
        SELECT cursor FROM provider_sync.provider_sync_state
        WHERE provider_dataset_id=:dataset AND sync_scope=:scope AND operation_key=:operation
        """,
        {
            "dataset": member.provider_dataset_id,
            "scope": member.sync_scope,
            "operation": _OPERATION,
        },
    )
    assert len(sync_rows) == 1
    assert sync_rows[0]["cursor"]["segment_routes_retired"] == 3
    assert sync_rows[0]["cursor"]["course_segments_covered"] == 3
    assert runtime.pool.checkedout() == 0


async def _child_receipt(admin, child_id: str) -> list[Any]:
    return await _readonly(
        admin,
        "SELECT input_member_count, source_input_set_hash "
        "FROM ops.curation_provider_snapshot_receipts WHERE source_job_id=CAST(:child AS uuid)",
        {"child": child_id},
    )


async def _active_entity_ids(engine, provider_dataset_id: int, entity_type: str) -> set[str]:
    rows = await _readonly(
        engine,
        """
        SELECT entity.source_entity_id
        FROM provider_sync.source_entities entity
        JOIN provider_sync.source_links link ON link.source_entity_key = entity.source_entity_key
        JOIN feature.features feature ON feature.feature_id = link.feature_id
        WHERE entity.provider_dataset_id = :dataset AND link.source_role = 'primary'
          AND entity.source_entity_type = :type AND feature.lifecycle_state = 'active'
        """,
        {"dataset": provider_dataset_id, "type": entity_type},
    )
    return {str(row["source_entity_id"]) for row in rows}


def _with_raw(trail: _Trail, *, source_id: str, drop: str | None = None, **raw: Any) -> _Trail:
    merged = {key: value for key, value in trail.raw.items() if key != drop} | raw
    return _Trail(
        name=trail.name,
        source_id=source_id,
        source_file=trail.source_file,
        layer_name=trail.layer_name,
        geometry_type=trail.geometry_type,
        geometry=trail.geometry,
        bbox=trail.bbox,
        raw=merged,
    )


async def test_course_run_retires_uncovered_segments_gone_from_the_source(collector_client):
    """코스에 묶이지 않은 구간: 원천에 남으면 그대로, 원천에서 사라지면 은퇴(FOLLOWUP d).

    산 코드가 없어 코스가 되지 못한 구간(orphan)은 원천에 있는 한 남는다. 예전 run에 있었지만 이번
    원천에 없는 구간(gone)은 어느 코스도 대신하지 않아 예전에는 영영 공개로 남았다.
    """
    admin, runtime, client = collector_client
    run_id = str(uuid4())
    mountain_code = str(900_000_000 + int(uuid4().hex[:6], 16) % 99_999_999)
    records = _segments(mountain_code)
    orphan = _with_raw(
        _trail(4, [(127.300, 37.5), (127.310, 37.5)], segment_name="외딴구간"),
        source_id=f"orphan:{mountain_code}",
        drop="MNTN_CODE",
    )
    gone = _with_raw(
        _trail(5, [(127.400, 37.5), (127.410, 37.5)], segment_name="사라진구간"),
        source_id=f"gone:{mountain_code}",
        MNTN_CODE=mountain_code,
    )
    geo = _Geo()
    await client.load_feature_bundles(
        await mountain_trails_to_bundles(
            [*records, orphan, gone], fetched_at=_AT, reverse_geocoder=geo
        )
    )

    init = _resource_init_context(
        client,
        run_id=run_id,
        tags={"kor_travel_map.operation_key": _OPERATION, "kor_travel_map.trigger_kind": "manual"},
    )
    init.run.job_name = resolve_feature_operation_handler(_OPERATION).job_name
    guard = await _guard_from_context_async(init)
    await guard.ensure()
    member = guard.memberships[0]
    assert {orphan.source_id, gone.source_id} <= await _active_entity_ids(
        admin, member.provider_dataset_id, MOUNTAIN_TRAIL_SEGMENT_ENTITY_TYPE
    )
    child_id = (await _tree(admin, run_id))[1]["job_id"]

    context = _tracking_context(guard, retry_number=0)
    context.log = logging.getLogger(__name__)
    context.add_output_metadata = lambda _value: None
    context.resources.reverse_geocoder = geo
    context.resources.kor_travel_geo_dataset = geo
    context.resources.fetched_at = _AT
    context.resources.strict_address = "strict"
    context.resources.krforest_mountain_trails = [*records, orphan]  # gone은 원천에서 빠졌다

    result = await run_tracked_feature_asset(context, run_feature_route_krforest_mountain_trails)

    assert result.load.superseded_retired == 4  # 코스가 덮은 3 + 원천에서 사라진 1
    active = await _active_entity_ids(
        admin, member.provider_dataset_id, MOUNTAIN_TRAIL_SEGMENT_ENTITY_TYPE
    )
    assert orphan.source_id in active
    assert gone.source_id not in active
    assert not {record.source_id for record in records} & active
    tree = await _tree(admin, run_id)
    assert tree[1]["status"] == "done"
    [receipt] = await _child_receipt(admin, child_id)
    assert receipt["source_input_set_hash"] == result.load.curation_input_set_hash
    assert runtime.pool.checkedout() == 0


@dataclass(frozen=True)
class _KnpsRecord:
    source_id: str
    name: str | None
    geom_wkt: str
    raw: dict[str, Any]


def _knps_segment(
    office: str, serial: int, start: str, end: str, lons: tuple[float, float], *, course: str
) -> _KnpsRecord:
    return _KnpsRecord(
        source_id=f"knps-it:{office}:{serial}",
        name=course,
        geom_wkt=f"LINESTRING ({lons[0]} 37.6, {lons[1]} 37.6)",
        raw={
            "공원사무소코드": office,
            "탐방코스(한글)": course,
            "일련번호": str(serial),
            "시작점_ID": start,
            "종점_ID": end,
            "지리정보시스템 상 거리(m)": "880",
            "가는시간(분)": "30",
            "오는시간(분)": "25",
            "난이도": "1.5",
            "탐방로 통제여부": "0",
            "상세구간": "",
        },
    )


async def test_knps_course_run_that_retires_segments_seals_the_final_state(
    collector_client, monkeypatch
):
    """KNPS 경로(``knps_trails``)도 구간 은퇴>0 run이 tracked finish·seal까지 통과한다(e).

    krforest와 같은 ``superseded`` 배선이지만 asset 분기·entity type(``knps_facility``)·address
    실패 모드가 다르다 — prod에서 knps 609건 은퇴 run도 같은 seal 불일치로 실패했다.
    """
    admin, runtime, client = collector_client
    run_id = str(uuid4())
    office = f"it{uuid4().hex[:8]}"
    records = [
        _knps_segment(office, 1, "1", "2", (127.000, 127.010), course="정문 ~ 정상"),
        _knps_segment(office, 2, "2", "3", (127.010, 127.020), course="정문 ~ 정상"),
        _knps_segment(office, 3, "7", "8", (127.100, 127.110), course="계곡 ~ 폭포"),
    ]
    gone = _knps_segment(office, 4, "8", "9", (127.200, 127.210), course="옛길 ~ 고개")
    geo = _Geo()
    await client.load_feature_bundles(
        await knps_geometry_records_to_bundles(
            [*records, gone], dataset_key="knps_trails", fetched_at=_AT, reverse_geocoder=geo
        )
    )

    init = _resource_init_context(
        client,
        run_id=run_id,
        tags={
            "kor_travel_map.operation_key": _KNPS_OPERATION,
            "kor_travel_map.trigger_kind": "manual",
            EXECUTION_SCOPES_TAG: json.dumps(
                [
                    {
                        "provider": KNPS_PROVIDER_NAME,
                        "dataset_key": "knps_trails",
                        "sync_scope": "dataset_wide",
                    }
                ]
            ),
        },
    )
    init.run.job_name = resolve_feature_operation_handler(_KNPS_OPERATION).job_name
    guard = await _guard_from_context_async(init)
    assert len(guard.memberships) == 1
    await guard.ensure()
    member = guard.memberships[0]
    every_segment = {record.source_id for record in [*records, gone]}
    assert every_segment <= await _active_entity_ids(
        admin, member.provider_dataset_id, KNPS_TRAIL_SEGMENT_ENTITY_TYPE
    )
    child_id = (await _tree(admin, run_id))[1]["job_id"]

    snapshot_transactions: list[int] = []
    capture = client_module.capture_provider_curation_input

    async def capture_probe(session, **kwargs):
        snapshot_transactions.append(int(await session.scalar(text("SELECT txid_current()"))))
        return await capture(session, **kwargs)

    monkeypatch.setattr(client_module, "capture_provider_curation_input", capture_probe)

    context = _tracking_context(guard, retry_number=0)
    context.log = logging.getLogger(__name__)
    context.add_output_metadata = lambda _value: None
    context.resources.reverse_geocoder = geo
    context.resources.kor_travel_geo_dataset = geo
    context.resources.fetched_at = _AT
    context.resources.strict_address = "strict"
    context.resources.knps_geometry_records = records  # gone은 원천에서 빠졌다
    context.resources.knps_geometry_dataset_key = "knps_trails"

    result = await run_tracked_feature_asset(context, run_feature_geometry_knps_records)

    assert len(snapshot_transactions) == 1
    assert result.load.bundles_total == 2
    assert result.load.superseded_retired == 4  # 코스가 덮은 3 + 원천에서 사라진 1
    assert not every_segment & await _active_entity_ids(
        admin, member.provider_dataset_id, KNPS_TRAIL_SEGMENT_ENTITY_TYPE
    )
    assert {
        f"course::{office}::정문 ~ 정상",
        f"course::{office}::계곡 ~ 폭포",
    } <= await _active_entity_ids(admin, member.provider_dataset_id, KNPS_TRAIL_COURSE_ENTITY_TYPE)

    tree = await _tree(admin, run_id)
    assert tree[1]["status"] == "done"
    [receipt] = await _child_receipt(admin, child_id)
    assert receipt["input_member_count"] == result.load.curation_input_member_count
    assert receipt["source_input_set_hash"] == result.load.curation_input_set_hash
    sync_rows = await _readonly(
        admin,
        """
        SELECT cursor FROM provider_sync.provider_sync_state
        WHERE provider_dataset_id=:dataset AND sync_scope=:scope AND operation_key=:operation
        """,
        {
            "dataset": member.provider_dataset_id,
            "scope": member.sync_scope,
            "operation": _KNPS_OPERATION,
        },
    )
    assert len(sync_rows) == 1
    assert sync_rows[0]["cursor"]["segment_routes_retired"] == 4
    assert sync_rows[0]["cursor"]["course_segments_covered"] == 3
    assert runtime.pool.checkedout() == 0


async def test_mois_chunked_loader_retires_co_primaries_across_chunks(collector_client):
    """MOIS 재개형 적재기(chunk마다 한 transaction)가 두 chunk에서 co-primary를 차례로 철회한다.

    앞 chunk의 철회가 commit돼 영속되므로 뒤 chunk에서 master가 내려간다(#1575 이전부터의 결함,
    재리뷰). commit이 필요해 이 모듈의 전용 DB에서 돈다(공용 DB에 남기면 MOIS 시험의 행 수가
    깨진다).
    """
    from kortravelmap.dto import kst_now
    from kortravelmap.providers.mois import license_source_entity_id
    from tests.integration.test_mois_resumable_load_repo import _KW, _lifecycle
    from tests.integration.test_provider_retire_batch import _merged_master

    admin, runtime, client = collector_client
    async with AsyncSession(admin) as session, session.begin():
        master, old_entity, new_entity, records = await _merged_master(
            session, f"chunks-{uuid4().hex[:8]}"
        )
    assert {license_source_entity_id(record) for record in records} == {old_entity, new_entity}
    kw = {
        "provider": _KW["provider"],
        "dataset_key": _KW["dataset_key"],
        "source_entity_type": _KW["source_entity_type"],
        "reobserved_payload_hashes": {},
        "observed_at": kst_now(),
    }

    first = await client.load_feature_bundles_reobserving(
        [], withdrawn_source_entity_ids=[old_entity], **kw
    )
    second = await client.load_feature_bundles_reobserving(
        [], withdrawn_source_entity_ids=[new_entity], **kw
    )

    assert (first.withdrawn_retired, second.withdrawn_retired) == (0, 1)
    async with AsyncSession(admin) as session:
        assert await _lifecycle(session, master) == "retired"
    assert runtime.pool.checkedout() == 0
