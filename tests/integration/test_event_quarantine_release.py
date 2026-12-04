"""행사 필수 정보 격리의 자동 해제(T-EVENT-QUARANTINE-RELEASE).

원천이 나중에 기간·장소를 채우면 ``provider_event_required_details_v1``로 들어간 격리만 풀고,
관리자 격리·다른 사유 격리·다른 주체의 판단이 얹힌 행은 그대로 둔다. 다시 비면 다시 격리한다.
설계: ``docs/architecture/provider-contract.md`` §7.1.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text

from kortravelmap.infra import admin_feature_repo, feature_identity, feature_repo
from kortravelmap.infra.feature_repo import (
    EVENT_REQUIRED_DETAILS_REASON,
    EVENT_REQUIRED_DETAILS_RELEASE_REASON,
)
from kortravelmap.providers.krheritage import heritage_events_to_bundles
from tests.integration._tourapi_festival import festival_bundles, festival_item
from tests.integration.conftest import as_api_runtime, as_dagster_runtime
from tests.unit.test_providers_krheritage import _Event

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from kortravelmap.dto import FeatureBundle

pytestmark = pytest.mark.integration
_FETCHED = datetime(2026, 11, 4, tzinfo=UTC)


async def _kha(*, complete: bool, tel: str | None = None, day: int = 0) -> FeatureBundle:
    """KHA 행사. 자연키가 장소를 포함하므로(프로그램 키) 같은 entity의 결손은 기간으로 만든다."""
    raw: dict[str, Any] = {"subDesc": "종묘", "sDate": "", "eDate": ""}
    if complete:
        raw.update(sDate="2026-05-01", eDate="2026-05-03")
    if tel:
        raw["telName"] = tel
    event = _Event(
        sn="QUARANTINE-RELEASE", title="격리 해제 회귀 행사", place="종묘", tel_name=tel,
        starts_on=date(2026, 5, 1) if complete else None,
        ends_on=date(2026, 5, 3) if complete else None, raw=raw,
    )
    [bundle] = await heritage_events_to_bundles(
        [event], fetched_at=_FETCHED + timedelta(days=day),
    )
    return bundle


async def _festival(*, complete: bool, tel: str | None = None, day: int = 0) -> FeatureBundle:
    """TourAPI 축제. 자연키가 ``content_id``라 개최지(장소)를 채워도 같은 entity다."""
    item = festival_item(
        "QUARANTINE-RELEASE-1", "격리 해제 회귀 축제",
        addr1="서울특별시 영등포구 여의공원로 120" if complete else None,
        addr2="여의도공원" if complete else None,
        tel=tel or "02-2670-3114",
    )
    [bundle] = await festival_bundles([item], fetched_at=_FETCHED + timedelta(days=day))
    return bundle


#: (bundle 생성기, 결손일 때 비는 필드)
_SOURCES = {
    "kha": (_kha, ["starts_on", "ends_on"]),
    "festival": (_festival, ["venue_name"]),
}


async def _load(session: AsyncSession, bundle: FeatureBundle) -> Any:
    async with as_dagster_runtime(session):
        return await feature_repo.load_bundle(session, bundle)


async def _feature_id(session: AsyncSession, bundle: FeatureBundle) -> str:
    identity = await feature_identity.resolve_feature_identity(session, bundle.feature.feature_id)
    assert identity is not None
    return identity.feature_id


async def _state(session: AsyncSession, feature_id: str) -> dict[str, Any]:
    row = (await session.execute(text("""
        SELECT quality_state, publication_state, lifecycle_state, row_revision
        FROM feature.features WHERE feature_id = CAST(:id AS uuid)
    """), {"id": feature_id})).mappings().one()
    return dict(row)


async def _transitions(session: AsyncSession, feature_id: str) -> list[dict[str, Any]]:
    rows = (await session.execute(text("""
        SELECT transition_id, transition_kind, reason_code, principal, causation_ref,
               from_quality_state, to_quality_state, provider_evidence
        FROM feature.feature_state_transitions
        WHERE feature_id = CAST(:id AS uuid) ORDER BY transition_id
    """), {"id": feature_id})).mappings().all()
    return [dict(row) for row in rows]


async def _revision(session: AsyncSession, feature_id: str) -> int:
    return int((await _state(session, feature_id))["row_revision"])


@pytest.mark.parametrize("source", sorted(_SOURCES))
async def test_quarantine_is_released_when_source_fills_details_and_returns_when_emptied(
    migrated_session: AsyncSession, source: str,
) -> None:
    make, missing = _SOURCES[source]
    blank = await make(complete=False)
    await _load(migrated_session, blank)
    feature_id = await _feature_id(migrated_session, blank)
    assert (await _state(migrated_session, feature_id))["quality_state"] == "quarantined"
    [created] = await _transitions(migrated_session, feature_id)
    # 첫 생성 격리도 같은 사유로 남아야 해제가 알아본다(종전 `provider_initial`).
    assert created["reason_code"] == EVENT_REQUIRED_DETAILS_REASON
    assert created["from_quality_state"] is None
    assert json.loads(created["causation_ref"]) == {"missing_fields": missing}

    publication = (await _state(migrated_session, feature_id))["publication_state"]
    filled = await make(complete=True, day=1)
    result = await _load(migrated_session, filled)
    assert result.features_updated == 1
    state = await _state(migrated_session, feature_id)
    assert state["quality_state"] == "valid"
    assert state["publication_state"] == publication
    release = (await _transitions(migrated_session, feature_id))[-1]
    assert release["reason_code"] == EVENT_REQUIRED_DETAILS_RELEASE_REASON
    assert release["transition_kind"] == "provider_sync"
    # who=system: 사람 아닌 provider 적재 principal이며 근거 원본 receipt가 남는다.
    assert release["principal"].startswith("provider:")
    assert release["provider_evidence"]["authoritative_receipt"]
    assert (release["from_quality_state"], release["to_quality_state"]) == (
        "quarantined", "valid",
    )
    assert json.loads(release["causation_ref"]) == {
        "became_present": missing,
        "quarantine_reason_code": EVENT_REQUIRED_DETAILS_REASON,
        "quarantine_transition_id": created["transition_id"],
        "released_reason": EVENT_REQUIRED_DETAILS_REASON,
    }

    # 같은 원본 재적재는 아무 것도 바꾸지 않는다.
    count = len(await _transitions(migrated_session, feature_id))
    again = await _load(migrated_session, filled)
    assert again.features_updated == 0
    assert len(await _transitions(migrated_session, feature_id)) == count

    # 대칭: 원천이 다시 비우면 같은 사유로 다시 격리하고, 다시 채우면 다시 푼다.
    emptied = await make(complete=False, tel="02-765-0195", day=2)
    await _load(migrated_session, emptied)
    assert (await _state(migrated_session, feature_id))["quality_state"] == "quarantined"
    requarantine = (await _transitions(migrated_session, feature_id))[-1]
    assert requarantine["reason_code"] == EVENT_REQUIRED_DETAILS_REASON
    assert json.loads(requarantine["causation_ref"]) == {"missing_fields": missing}
    refilled = await make(complete=True, tel="02-765-0195", day=3)
    await _load(migrated_session, refilled)
    assert (await _state(migrated_session, feature_id))["quality_state"] == "valid"
    rerelease = (await _transitions(migrated_session, feature_id))[-1]
    assert rerelease["reason_code"] == EVENT_REQUIRED_DETAILS_RELEASE_REASON
    assert json.loads(rerelease["causation_ref"])["quarantine_transition_id"] == (
        requarantine["transition_id"]
    )


@pytest.mark.parametrize("source", sorted(_SOURCES))
async def test_admin_quarantine_is_not_released_by_the_source(
    migrated_session: AsyncSession, source: str,
) -> None:
    make, _missing = _SOURCES[source]
    full = await make(complete=True)
    await _load(migrated_session, full)
    feature_id = await _feature_id(migrated_session, full)
    async with as_api_runtime(migrated_session):
        await admin_feature_repo.transition_admin_feature_state(
            migrated_session, feature_id, quality_state="quarantined",
            expected_row_revision=await _revision(migrated_session, feature_id),
            reason_code="operator_quality", operator="admin:quarantine-release-test",
            action="patch",
        )
    before = await _transitions(migrated_session, feature_id)
    await _load(migrated_session, await make(complete=True, tel="02-3210-4800", day=1))
    assert (await _state(migrated_session, feature_id))["quality_state"] == "quarantined"
    assert await _transitions(migrated_session, feature_id) == before


async def _provider_quarantine(
    session: AsyncSession, feature_id: str, reason_code: str,
) -> None:
    """현재 원본 증거로 provider_sync 격리를 직접 만든다(다른 규칙·옛 격리 자리)."""
    evidence = (await session.execute(text("""
        SELECT entity.provider_dataset_id, link.source_entity_key,
               head.current_source_record_key
        FROM provider_sync.source_links AS link
        JOIN provider_sync.source_entities AS entity USING (source_entity_key)
        JOIN provider_sync.source_entity_heads AS head USING (source_entity_key)
        WHERE link.feature_id = CAST(:id AS uuid) AND link.source_role = 'primary'
    """), {"id": feature_id})).mappings().one()
    state = await _state(session, feature_id)
    async with as_dagster_runtime(session):
        await session.execute(text(feature_repo._TRANSITION_FEATURE_STATE_SQL), {
            "feature_id": feature_id,
            "lifecycle_state": state["lifecycle_state"],
            "publication_state": state["publication_state"],
            "quality_state": "quarantined",
            "expected_row_revision": state["row_revision"],
            "state_context": feature_repo._provider_state_context(
                provider_dataset_id=int(evidence["provider_dataset_id"]),
                reason_code=reason_code,
                source_membership=feature_repo._ProviderSourceMembership(
                    source_entity_key=evidence["source_entity_key"],
                    source_record_key=evidence["current_source_record_key"],
                ),
            ),
        })


async def test_other_provider_reason_quarantine_is_kept(
    migrated_session: AsyncSession,
) -> None:
    full = await _festival(complete=True)
    await _load(migrated_session, full)
    feature_id = await _feature_id(migrated_session, full)
    await _provider_quarantine(migrated_session, feature_id, "provider_other_quality_rule_v1")
    before = await _transitions(migrated_session, feature_id)
    await _load(migrated_session, await _festival(complete=True, tel="02-2124-8800", day=1))
    assert (await _state(migrated_session, feature_id))["quality_state"] == "quarantined"
    assert await _transitions(migrated_session, feature_id) == before


@pytest.mark.parametrize("source", sorted(_SOURCES))
async def test_legacy_provider_initial_quarantine_is_released(
    migrated_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, source: str,
) -> None:
    """이 변경 전 생성 격리(`provider_initial`)도 같은 결손 사유다 — 2026-12-04 결정 "풀 것"."""
    make, _missing = _SOURCES[source]

    def legacy_context(feature, initial_state, *, provider_dataset_id, source_membership):
        return feature_repo._provider_state_context(
            provider_dataset_id=provider_dataset_id, reason_code="provider_initial",
            source_membership=source_membership,
        )

    blank = await make(complete=False)
    with monkeypatch.context() as patch:
        patch.setattr(feature_repo, "_provider_initial_state_context", legacy_context)
        await _load(migrated_session, blank)
    feature_id = await _feature_id(migrated_session, blank)
    [created] = await _transitions(migrated_session, feature_id)
    assert (created["reason_code"], created["to_quality_state"]) == (
        "provider_initial", "quarantined",
    )
    await _load(migrated_session, await make(complete=True, day=1))
    assert (await _state(migrated_session, feature_id))["quality_state"] == "valid"
    release = (await _transitions(migrated_session, feature_id))[-1]
    assert release["reason_code"] == EVENT_REQUIRED_DETAILS_RELEASE_REASON
    assert json.loads(release["causation_ref"]) == {
        "became_present": None,
        "quarantine_reason_code": "provider_initial",
        "quarantine_transition_id": created["transition_id"],
        "released_reason": EVENT_REQUIRED_DETAILS_REASON,
    }


async def test_row_with_operator_decision_after_this_reason_stays_quarantined(
    migrated_session: AsyncSession,
) -> None:
    """이 사유로 격리된 뒤 관리자가 상태를 판단했다(다른 사유가 얹힘) → 채워져도 격리 유지."""
    blank = await _festival(complete=False)
    await _load(migrated_session, blank)
    feature_id = await _feature_id(migrated_session, blank)
    publication = (await _state(migrated_session, feature_id))["publication_state"]
    assert publication != "suppressed"
    async with as_api_runtime(migrated_session):
        await admin_feature_repo.transition_admin_feature_state(
            migrated_session, feature_id, publication_state="suppressed",
            expected_row_revision=await _revision(migrated_session, feature_id),
            reason_code="operator_hold", operator="admin:quarantine-release-test",
            action="patch",
        )
    before = await _transitions(migrated_session, feature_id)
    await _load(migrated_session, await _festival(complete=True, day=1))
    state = await _state(migrated_session, feature_id)
    assert (state["quality_state"], state["publication_state"]) == ("quarantined", "suppressed")
    assert await _transitions(migrated_session, feature_id) == before
    # 관리자가 남은 판단을 거두면(품질 valid) 그 뒤로는 정상 대칭 규칙을 따른다.
    async with as_api_runtime(migrated_session):
        await admin_feature_repo.transition_admin_feature_state(
            migrated_session, feature_id, quality_state="valid",
            publication_state=publication,
            expected_row_revision=await _revision(migrated_session, feature_id),
            reason_code="operator_release", operator="admin:quarantine-release-test",
            action="patch",
        )
    await _load(migrated_session, await _festival(complete=False, tel="02-3700-3900", day=2))
    assert (await _state(migrated_session, feature_id))["quality_state"] == "quarantined"
    last = (await _transitions(migrated_session, feature_id))[-1]
    assert last["reason_code"] == EVENT_REQUIRED_DETAILS_REASON


async def test_legacy_v1_quarantine_without_missing_fields_records_unknown(
    migrated_session: AsyncSession,
) -> None:
    """옛 재투영 격리는 결손 필드를 남기지 않았다 — 해제 audit는 채워진 필드를 지어내지 않는다."""
    full = await _festival(complete=True)
    await _load(migrated_session, full)
    feature_id = await _feature_id(migrated_session, full)
    await _provider_quarantine(
        migrated_session, feature_id, EVENT_REQUIRED_DETAILS_REASON,
    )
    await _load(migrated_session, await _festival(complete=True, tel="02-2124-8800", day=1))
    assert (await _state(migrated_session, feature_id))["quality_state"] == "valid"
    release = (await _transitions(migrated_session, feature_id))[-1]
    assert release["reason_code"] == EVENT_REQUIRED_DETAILS_RELEASE_REASON
    assert json.loads(release["causation_ref"])["became_present"] is None


async def _kha_session(
    *, place: str, day: int = 0, sn: str = "SUPERSEDE-1", gugun: str = "종로구",
) -> FeatureBundle:
    """같은 회차(seqNo·기간)의 KHA 행 — 장소만 다르면 자연키(프로그램 키)가 달라 다른 entity다."""
    raw = {"seqNo": sn, "subTitle": "장소 보완 회귀 행사", "sDate": "20260501",
           "eDate": "20260503", "subDesc": place, "sido": "서울특별시", "gugun": gugun,
           "groupName": "회귀 향교"}
    event = _Event(sn=sn, title="장소 보완 회귀 행사", place=place,
                   starts_on=date(2026, 5, 1), ends_on=date(2026, 5, 3), raw=raw)
    [bundle] = await heritage_events_to_bundles(
        [event], fetched_at=_FETCHED + timedelta(days=day),
    )
    return bundle


async def _retire_superseded(session: AsyncSession, *present: FeatureBundle) -> int:
    async with as_dagster_runtime(session):
        return await feature_repo.retire_placeless_events_superseded_by_venue(
            session, provider="python-krheritage-api", dataset_key="krheritage_event_list",
            source_entity_type=present[0].source_record.source_entity_type if present
            else "heritage_event",
            snapshot_source_entity_ids={b.source_record.source_entity_id for b in present},
        )


async def _lifecycle(session: AsyncSession, feature_id: str) -> tuple[str, str, str]:
    state = await _state(session, feature_id)
    return state["lifecycle_state"], state["publication_state"], state["quality_state"]


@pytest.mark.parametrize("legacy_reason", [False, True])
async def test_placeless_kha_event_is_retired_when_a_venue_successor_exists(
    migrated_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, legacy_reason: bool,
) -> None:
    old = await _kha_session(place="")
    if legacy_reason:
        def legacy_context(feature, initial_state, *, provider_dataset_id, source_membership):
            return feature_repo._provider_state_context(
                provider_dataset_id=provider_dataset_id, reason_code="provider_initial",
                source_membership=source_membership,
            )

        with monkeypatch.context() as patch:
            patch.setattr(feature_repo, "_provider_initial_state_context", legacy_context)
            await _load(migrated_session, old)
    else:
        await _load(migrated_session, old)
    old_id = await _feature_id(migrated_session, old)
    new = await _kha_session(place="종묘", day=1)
    assert new.source_record.source_entity_id != old.source_record.source_entity_id
    await _load(migrated_session, new)
    new_id = await _feature_id(migrated_session, new)
    assert new_id != old_id
    assert await _lifecycle(migrated_session, new_id) == ("active", "published", "valid")

    assert await _retire_superseded(migrated_session, new) == 1
    assert await _lifecycle(migrated_session, old_id) == ("retired", "suppressed", "quarantined")
    retire = (await _transitions(migrated_session, old_id))[-1]
    assert retire["reason_code"] == feature_repo.EVENT_SUPERSEDED_BY_VENUE_REASON
    assert retire["transition_kind"] == "provider_sync"
    assert retire["provider_evidence"]["authoritative_receipt"]
    assert json.loads(retire["causation_ref"]) == {
        "matched_occurrence_key": "sn:SUPERSEDE-1::20260501::20260503",
        "successor_feature_id": new_id,
    }
    # 두 번째 실행은 할 일이 없다.
    assert await _retire_superseded(migrated_session, new) == 0


@pytest.mark.parametrize("case", ["no_successor", "old_still_in_snapshot", "operator_touched"])
async def test_placeless_kha_event_stays_quarantined_without_a_clean_successor(
    migrated_session: AsyncSession, case: str,
) -> None:
    old = await _kha_session(place="")
    await _load(migrated_session, old)
    old_id = await _feature_id(migrated_session, old)
    present = [old]
    if case != "no_successor":
        new = await _kha_session(place="종묘", day=1)
        await _load(migrated_session, new)
        present = [old, new] if case == "old_still_in_snapshot" else [new]
    if case == "operator_touched":
        async with as_api_runtime(migrated_session):
            await admin_feature_repo.transition_admin_feature_state(
                migrated_session, old_id, publication_state="suppressed",
                expected_row_revision=await _revision(migrated_session, old_id),
                reason_code="operator_hold", operator="admin:quarantine-release-test",
                action="patch",
            )
    before = await _transitions(migrated_session, old_id)
    assert await _retire_superseded(migrated_session, *present) == 0
    assert (await _lifecycle(migrated_session, old_id))[0] == "active"
    assert (await _lifecycle(migrated_session, old_id))[2] == "quarantined"
    assert await _transitions(migrated_session, old_id) == before


@pytest.mark.parametrize("same_region", [True, False])
async def test_title_key_needs_the_same_region_and_group(
    migrated_session: AsyncSession, same_region: bool,
) -> None:
    """seqNo가 달라 행사명 키만 남을 때 — 다른 지역의 같은 이름·기간 행사는 후계가 아니다."""
    old = await _kha_session(place="", sn="TITLE-OLD")
    await _load(migrated_session, old)
    old_id = await _feature_id(migrated_session, old)
    new = await _kha_session(
        place="향교 명륜당", sn="TITLE-NEW", day=1,
        gugun="종로구" if same_region else "중구",
    )
    await _load(migrated_session, new)
    new_id = await _feature_id(migrated_session, new)
    retired = await _retire_superseded(migrated_session, new)
    if not same_region:
        assert retired == 0
        assert (await _lifecycle(migrated_session, old_id))[0] == "active"
        return
    assert retired == 1
    assert json.loads((await _transitions(migrated_session, old_id))[-1]["causation_ref"]) == {
        "matched_occurrence_key": "title:장소 보완 회귀 행사::서울특별시::종로구::회귀 향교"
        "::20260501::20260503",
        "successor_feature_id": new_id,
    }
