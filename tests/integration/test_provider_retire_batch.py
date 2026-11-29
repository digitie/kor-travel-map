"""provider 은퇴의 집합 단위 경로와 병합 master 보호 — 실 PostGIS (T-HIKE-COURSE-FOLLOWUP a·b).

(a) ``_retire_provider_candidates``는 묶음마다 상태+proof를 한 문장으로 읽고 같은
``feature.transition_feature_state`` procedure를 ``executemany``로 보낸다. 행 단위 경로(예전)와
**같은 불변식**을 지키는지 — 전이 기록 한 행·같은 provenance·``row_revision`` +1·publication 억제 —
를 같은 transaction의 행 단위 결과와 열 단위로 대조해 고정한다. 묶음 경합(40001/40P01)이면 그
묶음만 행 단위로 물러나는지도 본다.

(b) 은퇴 SQL은 **아직 Feature를 주장하는(철회되지 않은)** 다른 primary가 남은 병합 master를
내리지 않는다. 철회는 entity에 영속되므로(461 ``withdrawn_at``) 철회가 시차를 두고 와도 —
재인허가 병합(같은 dataset)·다른 dataset 순차 철회·chunk 분할 — master가 결국 내려가고, 원천에
다시 나타나면 철회가 풀린다.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from kortravelmap.dto import kst_now
from kortravelmap.infra import feature_repo
from kortravelmap.infra.feature_repo import (
    ProviderFeatureState,
    load_bundles,
    reobserve_unchanged_source_entities,
    retire_features_absent_from_snapshot,
    retire_features_by_source_entity_ids,
)
from kortravelmap.infra.merge_repo import apply_feature_merge
from kortravelmap.providers.mois import (
    DATASET_KEY_HISTORY,
    license_record_payload_hash,
    license_records_to_bundles,
    license_source_entity_id,
)
from tests.integration.test_mois_resumable_load_repo import (
    _KW,
    _feature_of,
    _lifecycle,
    _load,
    _Record,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration

_TRANSITION_COLUMNS = (
    "from_lifecycle_state",
    "from_publication_state",
    "from_quality_state",
    "to_lifecycle_state",
    "to_publication_state",
    "to_quality_state",
    "transition_kind",
    "reason_code",
    "principal",
    "causation_ref",
    "provider_dataset_id",
    "invoker_role",
    "state_procedure_definer",
    "audit_writer_definer",
)


def _records(tag: str, count: int) -> list[_Record]:
    return [_Record(service_slug="bakeries", mng_no=f"batch-{tag}-{i}") for i in range(count)]


async def _state(session: AsyncSession, feature_id: str) -> dict[str, Any]:
    row = (
        await session.execute(
            text(
                "SELECT lifecycle_state, publication_state, quality_state, row_revision "
                "FROM feature.features WHERE feature_id = CAST(:id AS uuid)"
            ),
            {"id": feature_id},
        )
    ).mappings().one()
    return dict(row)


async def _transitions(session: AsyncSession, feature_id: str) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            text(
                "SELECT * FROM feature.feature_state_transitions "
                "WHERE feature_id = CAST(:id AS uuid) ORDER BY transition_id"
            ),
            {"id": feature_id},
        )
    ).mappings().all()
    return [dict(row) for row in rows]


async def _current_proof(session: AsyncSession, feature_id: str) -> tuple[str, str]:
    row = (
        await session.execute(
            text(
                """
                SELECT entity.source_entity_key, head.current_source_record_key
                FROM provider_sync.source_links AS link
                JOIN provider_sync.source_entities AS entity
                  ON entity.source_entity_key = link.source_entity_key
                JOIN provider_sync.source_entity_heads AS head
                  ON head.source_entity_key = entity.source_entity_key
                WHERE link.feature_id = CAST(:id AS uuid) AND link.source_role = 'primary'
                """
            ),
            {"id": feature_id},
        )
    ).one()
    return str(row[0]), str(row[1])


async def _retire_one_row_by_row(session: AsyncSession, feature_id: str) -> bool:
    """예전 경로 — 행마다 상태·proof를 읽고 savepoint 안에서 procedure를 한 번 부른다."""
    dataset_id = int(
        (
            await session.execute(
                text(
                    "SELECT entity.provider_dataset_id FROM provider_sync.source_links AS link "
                    "JOIN provider_sync.source_entities AS entity "
                    "  ON entity.source_entity_key = link.source_entity_key "
                    "WHERE link.feature_id = CAST(:id AS uuid) AND link.source_role = 'primary'"
                ),
                {"id": feature_id},
            )
        ).scalar_one()
    )
    return await feature_repo._transition_provider_lifecycle_if_needed(
        session,
        feature_id=feature_id,
        desired_state=ProviderFeatureState(
            lifecycle_state="retired", publication_state="suppressed", quality_state="valid"
        ),
        provider_dataset_id=dataset_id,
        source_membership=None,
    )


async def test_batched_retirement_keeps_the_row_by_row_audit_contract(
    migrated_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 묶음 경계를 여러 번 지나게 한다(5건 / 묶음 2).
    monkeypatch.setattr(feature_repo, "_PROVIDER_RETIRE_BATCH_SIZE", 2)
    records = _records("contract", 7)
    await _load(migrated_session, records)
    entity_ids = [license_source_entity_id(record) for record in records]
    feature_ids = [await _feature_of(migrated_session, entity_id) for entity_id in entity_ids]

    # 대조군: 예전 행 단위 경로로 하나를 은퇴시킨다. 또 하나는 이미 은퇴한 후보(no-op)로 둔다.
    reference_id = feature_ids[0]
    assert await _retire_one_row_by_row(migrated_session, reference_id) is True
    already_retired = feature_ids[1]
    assert await _retire_one_row_by_row(migrated_session, already_retired) is True
    kept = feature_ids[6]

    before = {feature_id: await _state(migrated_session, feature_id) for feature_id in feature_ids}
    history = {
        feature_id: len(await _transitions(migrated_session, feature_id))
        for feature_id in feature_ids
    }

    retired = await retire_features_by_source_entity_ids(
        migrated_session, source_entity_ids=set(entity_ids[1:6]), **_KW
    )

    assert retired == 4  # [1]은 이미 retired, [6]은 대상 밖
    reference = (await _transitions(migrated_session, reference_id))[-1]
    for feature_id in feature_ids[2:6]:
        after = await _state(migrated_session, feature_id)
        assert after["lifecycle_state"] == "retired"
        assert after["publication_state"] == "suppressed"
        assert after["quality_state"] == before[feature_id]["quality_state"]
        assert after["row_revision"] == before[feature_id]["row_revision"] + 1
        transitions = await _transitions(migrated_session, feature_id)
        assert len(transitions) == history[feature_id] + 1, "전이 기록은 정확히 한 행"
        written = transitions[-1]
        assert written["row_revision"] == after["row_revision"]
        # 행 단위 경로가 쓴 기록과 열 단위로 같다(provenance·principal·definer 포함).
        assert {column: written[column] for column in _TRANSITION_COLUMNS} == {
            column: reference[column] for column in _TRANSITION_COLUMNS
        }
        assert (written["source_entity_key"], written["source_record_key"]) == (
            await _current_proof(migrated_session, feature_id)
        )
        assert written["provider_evidence"]["authoritative_receipt"]
    assert reference["reason_code"] == "provider_retire"
    assert reference["transition_kind"] == "provider_sync"
    # 이미 retired인 후보와 대상 밖 Feature는 손대지 않는다.
    for untouched in (already_retired, kept):
        assert await _state(migrated_session, untouched) == before[untouched]
        assert len(await _transitions(migrated_session, untouched)) == history[untouched]

    # 재실행은 no-op이다.
    assert (
        await retire_features_by_source_entity_ids(
            migrated_session, source_entity_ids=set(entity_ids[1:6]), **_KW
        )
        == 0
    )


class _Serialization(Exception):
    def __init__(self, sqlstate: str) -> None:
        super().__init__(sqlstate)
        self.sqlstate = sqlstate


async def test_contended_batch_falls_back_to_row_by_row(
    migrated_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """묶음이 40001로 실패하면 그 묶음 savepoint만 되감고 행 단위(재읽기+재시도)로 끝낸다."""
    monkeypatch.setattr(feature_repo, "_PROVIDER_RETIRE_BATCH_SIZE", 2)
    records = _records("contended", 3)
    await _load(migrated_session, records)
    entity_ids = {license_source_entity_id(record) for record in records}
    feature_ids = [await _feature_of(migrated_session, entity_id) for entity_id in entity_ids]
    real = feature_repo._execute_provider_retire_batch
    calls: list[int] = []

    async def first_batch_contends(session: AsyncSession, params: Any) -> None:
        calls.append(len(params))
        await real(session, params)  # 묶음 안에서 실제로 쓴 뒤 실패 — savepoint가 되감아야 한다.
        if len(calls) == 1:
            raise DBAPIError("CALL feature.transition_feature_state", {}, _Serialization("40001"))

    monkeypatch.setattr(feature_repo, "_execute_provider_retire_batch", first_batch_contends)

    retired = await retire_features_by_source_entity_ids(
        migrated_session, source_entity_ids=entity_ids, **_KW
    )

    assert retired == 3
    assert calls == [2, 1]
    for feature_id in feature_ids:
        assert await _lifecycle(migrated_session, feature_id) == "retired"
        # 되감긴 묶음 쓰기가 남지 않았다 — 은퇴 전이는 한 번뿐이다.
        retire_rows = [
            row
            for row in await _transitions(migrated_session, feature_id)
            if row["to_lifecycle_state"] == "retired"
        ]
        assert len(retire_rows) == 1


async def test_non_retryable_batch_error_propagates(
    migrated_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    records = _records("fatal", 2)
    await _load(migrated_session, records)

    async def broken(_session: AsyncSession, _params: Any) -> None:
        raise DBAPIError("CALL", {}, _Serialization("23514"))

    monkeypatch.setattr(feature_repo, "_execute_provider_retire_batch", broken)

    with pytest.raises(DBAPIError):
        await retire_features_by_source_entity_ids(
            migrated_session,
            source_entity_ids={license_source_entity_id(record) for record in records},
            **_KW,
        )


async def test_tombstone_does_not_retire_a_merged_master_with_another_primary(
    migrated_session: AsyncSession,
) -> None:
    """구간·인허가가 병합 master의 primary 하나일 뿐이면 그 철회로 master를 내리지 않는다(b)."""
    records = _records("merged", 2)
    await _load(migrated_session, records)
    master_entity = license_source_entity_id(records[0])
    loser_entity = license_source_entity_id(records[1])
    master = await _feature_of(migrated_session, master_entity)
    loser = await _feature_of(migrated_session, loser_entity)
    await apply_feature_merge(migrated_session, master_id=master, loser_id=loser)
    assert await _feature_of(migrated_session, loser_entity) == master

    assert (
        await retire_features_by_source_entity_ids(
            migrated_session, source_entity_ids={loser_entity}, **_KW
        )
        == 0
    )
    assert await _lifecycle(migrated_session, master) == "active"

    # 대상이 master의 primary를 모두 덮으면 내린다.
    assert (
        await retire_features_by_source_entity_ids(
            migrated_session, source_entity_ids={loser_entity, master_entity}, **_KW
        )
        == 1
    )
    assert await _lifecycle(migrated_session, master) == "retired"


async def _withdrawal(session: AsyncSession, entity_id: str) -> tuple[Any, Any]:
    row = (
        await session.execute(
            text(
                "SELECT withdrawn_at, withdrawal_reason FROM provider_sync.source_entities "
                "WHERE source_entity_id = :id"
            ),
            {"id": entity_id},
        )
    ).one()
    return row[0], row[1]


async def _merged_master(
    session: AsyncSession, tag: str
) -> tuple[str, str, str, list[_Record]]:
    """같은 dataset 두 인허가(옛 A·새 B)를 병합한 master — 재인허가 사례."""
    records = _records(tag, 2)
    await _load(session, records)
    old_entity = license_source_entity_id(records[0])
    new_entity = license_source_entity_id(records[1])
    master = await _feature_of(session, new_entity)
    await apply_feature_merge(
        session, master_id=master, loser_id=await _feature_of(session, old_entity)
    )
    assert await _feature_of(session, old_entity) == master
    return master, old_entity, new_entity, records


async def test_sequential_closures_eventually_retire_a_merged_master(
    migrated_session: AsyncSession, caplog: pytest.LogCaptureFixture
) -> None:
    """시나리오 1: 옛 인허가 A 폐업(남김, 근거 로그) → 나중 B 폐업 → master 은퇴.

    철회가 영속되지 않던 때는 A의 연결이 B 폐업 때도 master를 지켜 영영 남았다.
    """
    master, old_entity, new_entity, _ = await _merged_master(migrated_session, "seq")

    with caplog.at_level(logging.INFO, logger=feature_repo.__name__):
        assert (
            await retire_features_by_source_entity_ids(
                migrated_session, source_entity_ids={old_entity}, **_KW
            )
            == 0
        )
    assert await _lifecycle(migrated_session, master) == "active"
    withdrawn_at, reason = await _withdrawal(migrated_session, old_entity)
    assert withdrawn_at is not None
    assert reason == "provider_tombstone"
    assert any(master in record.getMessage() for record in caplog.records), "남김 근거 로그"

    assert (
        await retire_features_by_source_entity_ids(
            migrated_session, source_entity_ids={new_entity}, **_KW
        )
        == 1
    )
    assert await _lifecycle(migrated_session, master) == "retired"


async def test_chunked_withdrawal_in_one_run_retires_co_primaries(
    migrated_session: AsyncSession,
) -> None:
    """MOIS bulk가 chunk마다 철회를 부르면 같은 run의 두 co-primary가 서로 지키던 것.

    #1575 이전부터 있던 결함이다 — 이제 앞 chunk의 철회가 영속돼 뒤 chunk에서 master가 내려간다.
    """
    master, old_entity, new_entity, _ = await _merged_master(migrated_session, "chunk")

    first = await retire_features_by_source_entity_ids(
        migrated_session, source_entity_ids={old_entity}, **_KW
    )
    second = await retire_features_by_source_entity_ids(
        migrated_session, source_entity_ids={new_entity}, **_KW
    )

    assert (first, second) == (0, 1)
    assert await _lifecycle(migrated_session, master) == "retired"


async def test_reappearance_clears_the_withdrawal(migrated_session: AsyncSession) -> None:
    """철회된 원천이 다시 적재되면 철회가 풀려 다시 master를 지킨다."""
    master, old_entity, new_entity, records = await _merged_master(migrated_session, "back")
    await retire_features_by_source_entity_ids(
        migrated_session, source_entity_ids={old_entity}, **_KW
    )
    assert (await _withdrawal(migrated_session, old_entity))[0] is not None

    await _load(migrated_session, [records[0]])  # A가 원천에 다시 나타났다

    assert await _withdrawal(migrated_session, old_entity) == (None, None)
    assert (
        await retire_features_by_source_entity_ids(
            migrated_session, source_entity_ids={new_entity}, **_KW
        )
        == 0
    )
    assert await _lifecycle(migrated_session, master) == "active"


async def test_cross_dataset_withdrawals_in_sequence_retire_the_master(
    migrated_session: AsyncSession,
) -> None:
    """시나리오 2: 다른 dataset 두 primary — 한쪽 tombstone(남김) 뒤 다른 쪽 snapshot 부재로 은퇴.

    철회가 영속되지 않던 때는 bulk 부재 경로와 history 철회 경로가 서로를 지켜 어느 경로도 master를
    내리지 못했다.
    """
    bulk = _records("cross-bulk", 2)
    await _load(migrated_session, bulk)
    history = [_Record(service_slug="bakeries", mng_no="batch-cross-history-0")]
    await load_bundles(
        migrated_session,
        await license_records_to_bundles(
            history, fetched_at=kst_now(), dataset_key=DATASET_KEY_HISTORY
        ),
    )
    bulk_entity = license_source_entity_id(bulk[0])
    history_entity = license_source_entity_id(history[0])
    master = await _feature_of(migrated_session, bulk_entity)
    await apply_feature_merge(
        migrated_session,
        master_id=master,
        loser_id=await _feature_of(migrated_session, history_entity),
    )
    history_kw = {**_KW, "dataset_key": DATASET_KEY_HISTORY}

    assert (
        await retire_features_by_source_entity_ids(
            migrated_session, source_entity_ids={history_entity}, **history_kw
        )
        == 0
    )
    assert await _lifecycle(migrated_session, master) == "active"

    # bulk snapshot에서 A가 빠졌다(다른 bulk 행은 남음).
    retired = await retire_features_absent_from_snapshot(
        migrated_session,
        snapshot_source_entity_ids={license_source_entity_id(bulk[1])},
        **_KW,
    )
    assert retired >= 1
    assert await _lifecycle(migrated_session, master) == "retired"
    assert (await _withdrawal(migrated_session, bulk_entity))[1] == "provider_snapshot_absent"


async def test_batch_falls_back_when_an_earlier_call_moves_a_later_revision(
    migrated_session: AsyncSession,
) -> None:
    """같은 묶음 안에서 앞 행의 CALL이 뒤 행의 ``row_revision``을 바꾸면 실제 40001 → 행 단위.

    시험 전용 trigger(이 transaction과 함께 사라진다)가 앞 Feature 은퇴 때 뒤 Feature를 한 번
    갱신한다.
    """
    records = _records("revmove", 2)
    await _load(migrated_session, records)
    first = await _feature_of(migrated_session, license_source_entity_id(records[0]))
    second = await _feature_of(migrated_session, license_source_entity_id(records[1]))
    await migrated_session.execute(
        text(
            f"""
            CREATE FUNCTION pg_temp.bump_second() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                UPDATE feature.features SET updated_at = clock_timestamp()
                 WHERE feature_id = '{second}'::uuid;
                RETURN NULL;
            END $$
            """
        )
    )
    await migrated_session.execute(
        text(
            f"""
            CREATE TRIGGER zz_test_bump_second AFTER UPDATE OF lifecycle_state
            ON feature.features FOR EACH ROW
            WHEN (NEW.feature_id = '{first}'::uuid AND NEW.lifecycle_state = 'retired')
            EXECUTE FUNCTION pg_temp.bump_second()
            """
        )
    )
    dataset_id = int(
        (
            await migrated_session.execute(
                text(
                    "SELECT provider_dataset_id FROM provider_sync.provider_datasets "
                    "WHERE provider = :provider AND dataset_key = :dataset_key"
                ),
                {"provider": _KW["provider"], "dataset_key": _KW["dataset_key"]},
            )
        ).scalar_one()
    )
    calls: list[int] = []
    row_by_row: list[str] = []
    real = feature_repo._execute_provider_retire_batch
    real_row = feature_repo._transition_provider_lifecycle_if_needed

    async def spy(session: AsyncSession, params: Any) -> None:
        calls.append(len(params))
        await real(session, params)

    async def row_spy(session: AsyncSession, **kwargs: Any) -> bool:
        row_by_row.append(str(kwargs["feature_id"]))
        return await real_row(session, **kwargs)

    feature_repo_patch = pytest.MonkeyPatch()
    feature_repo_patch.setattr(feature_repo, "_execute_provider_retire_batch", spy)
    feature_repo_patch.setattr(feature_repo, "_transition_provider_lifecycle_if_needed", row_spy)
    try:
        retired = await feature_repo._retire_provider_candidates(
            migrated_session,
            [
                {"feature_id": first, "provider_dataset_id": dataset_id},
                {"feature_id": second, "provider_dataset_id": dataset_id},
            ],
            reason_code="provider_tombstone",
        )
    finally:
        feature_repo_patch.undo()

    assert calls == [2]  # 묶음 한 번 시도
    assert row_by_row == [first, second]  # 실제 40001로 묶음이 되감겨 행 단위로 끝냈다
    assert retired == 2
    for feature_id in (first, second):
        assert await _lifecycle(migrated_session, feature_id) == "retired"
        retire_rows = [
            row
            for row in await _transitions(migrated_session, feature_id)
            if row["to_lifecycle_state"] == "retired"
        ]
        assert len(retire_rows) == 1


async def _kept_master_with_withdrawn_old(
    session: AsyncSession, tag: str
) -> tuple[str, str, str, list[_Record]]:
    """옛 인허가 A가 폐업 철회됐지만 새 B가 지켜 남은 병합 master."""
    master, old_entity, new_entity, records = await _merged_master(session, tag)
    assert (
        await retire_features_by_source_entity_ids(
            session, source_entity_ids={old_entity}, **_KW
        )
        == 0
    )
    assert (await _withdrawal(session, old_entity))[0] is not None
    return master, old_entity, new_entity, records


async def test_reobservation_clears_only_a_newer_observation(
    migrated_session: AsyncSession,
) -> None:
    """재관측(MOIS 미변경 경로)도 철회를 푼다 — 단 철회보다 늦은 관측일 때만(재리뷰 D3)."""
    _, old_entity, _, records = await _kept_master_with_withdrawn_old(migrated_session, "reobs")
    withdrawn_at, _reason = await _withdrawal(migrated_session, old_entity)
    hashes = {old_entity: license_record_payload_hash(records[0])}

    await reobserve_unchanged_source_entities(
        migrated_session,
        payload_hashes=hashes,
        observed_at=withdrawn_at - timedelta(hours=1),
        **_KW,
    )
    assert (await _withdrawal(migrated_session, old_entity))[0] == withdrawn_at

    await reobserve_unchanged_source_entities(
        migrated_session,
        payload_hashes=hashes,
        observed_at=withdrawn_at + timedelta(hours=1),
        **_KW,
    )
    assert await _withdrawal(migrated_session, old_entity) == (None, None)


async def test_replayed_or_stale_observation_does_not_clear(
    migrated_session: AsyncSession,
) -> None:
    """source replay는 head의 옛 관측 시각을 되돌려 쓴다 — 그 적재는 철회를 풀지 않는다(D1·D3)."""
    _, old_entity, _, records = await _kept_master_with_withdrawn_old(migrated_session, "replay")
    withdrawn_at, reason = await _withdrawal(migrated_session, old_entity)
    [bundle] = await license_records_to_bundles(
        [records[0]], fetched_at=kst_now(), dataset_key=_KW["dataset_key"]
    )
    stale = bundle.model_copy(
        update={
            "source_record": bundle.source_record.model_copy(
                update={"imported_at": withdrawn_at - timedelta(days=1)}
            )
        }
    )

    await load_bundles(migrated_session, [stale])

    assert await _withdrawal(migrated_session, old_entity) == (withdrawn_at, reason)


async def test_snapshot_presence_clears_an_absence_withdrawal_without_loading(
    migrated_session: AsyncSession,
) -> None:
    """적재되지 않은 snapshot 행(주소 drop retained 등)도 부재 철회가 풀린다(재리뷰 D2).

    B가 부재로 철회된 뒤, 다음 snapshot에 B는 있지만(적재 못 함 → keys로만 옴) A가 빠지면 B가
    아직 master를 주장한다 — 예전에는 snapshot 키의 다른 primary가 지켰던 경우다.
    """
    master, old_entity, new_entity, _ = await _merged_master(migrated_session, "retained")
    await retire_features_absent_from_snapshot(
        migrated_session, snapshot_source_entity_ids={old_entity}, **_KW
    )
    assert (await _withdrawal(migrated_session, new_entity))[1] == "provider_snapshot_absent"
    assert await _lifecycle(migrated_session, master) == "active"

    await retire_features_absent_from_snapshot(
        migrated_session, snapshot_source_entity_ids={new_entity}, **_KW
    )

    assert await _withdrawal(migrated_session, new_entity) == (None, None)
    assert await _lifecycle(migrated_session, master) == "active"


async def test_inactive_dataset_primary_does_not_keep_the_master(
    migrated_session: AsyncSession,
) -> None:
    """비활성 dataset entity는 철회를 기록할 수 없다 — 보호 판정에서 세지 않는다(재리뷰 R1)."""
    bulk = _records("inactive-bulk", 1)
    await _load(migrated_session, bulk)
    history = [_Record(service_slug="bakeries", mng_no=f"batch-inactive-history-{uuid4().hex}")]
    await load_bundles(
        migrated_session,
        await license_records_to_bundles(
            history, fetched_at=kst_now(), dataset_key=DATASET_KEY_HISTORY
        ),
    )
    bulk_entity = license_source_entity_id(bulk[0])
    master = await _feature_of(migrated_session, bulk_entity)
    await apply_feature_merge(
        migrated_session,
        master_id=master,
        loser_id=await _feature_of(migrated_session, license_source_entity_id(history[0])),
    )
    await migrated_session.execute(
        text(
            "UPDATE provider_sync.provider_datasets SET is_active = false "
            "WHERE provider = :provider AND dataset_key = :dataset_key"
        ),
        {"provider": _KW["provider"], "dataset_key": DATASET_KEY_HISTORY},
    )

    assert (
        await retire_features_by_source_entity_ids(
            migrated_session, source_entity_ids={bulk_entity}, **_KW
        )
        == 1
    )
    assert await _lifecycle(migrated_session, master) == "retired"
