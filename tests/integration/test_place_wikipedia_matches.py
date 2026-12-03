"""위키백과 보조 안내 판정·요약 표(ADR-131, migration 462) 통합 테스트 — 실제 PostGIS.

- 대상: 관광 소개 원천이 primary인 공개 place만(MOIS 단독 제외), 국가유산 자연키·원천
  소개문·차단 QID.
- 기록: 같은 (QID, 제목)이면 요약 유지, 바뀌면 비움. matched 강등은 같은 입력에서 두 번 관측해야
  한다(입력 지문이 바뀌면 바로). 한 문서 = 한 장소 — 식별자 > 정확 일치, 같은 수준이면 둘 다 모호,
  놓으면 재판정 요청.
- 차단 목록: 판정 기록이 그 QID로 matched를 쓰지 못하고, 공개 읽기에서 바로 사라진다.
- 신선도: 요약 set/touch/clear(삭제·넘겨주기)·빈 도입부 두 번 관측·판정이 바뀐 행은 건드리지 않음.
- 공개 읽기 필터: 규칙 판·대상 범위·판정 때 이름·차단.
- CHECK: 요약 링크 호스트·jsonb 크기. 정리: prune/purge(차단 목록은 남는다).

DB는 세션 내내 공유되므로 이름·QID는 이 파일 고유("…위키검", ``Q9…``)로 짓는다. 모든 시험은
``migrated_session``(끝나면 rollback) 안에서 돈다.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import NAMESPACE_URL, UUID, uuid5

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from kortravelmap.core.wikipedia_match import WIKIPEDIA_MATCH_RULE_VERSION
from kortravelmap.dto import KST
from kortravelmap.infra.wikipedia_repo import (
    WikipediaFreshnessUpdate,
    WikipediaMatchWrite,
    apply_wikipedia_freshness,
    list_wikipedia_matched_articles,
    list_wikipedia_scope_places,
    prune_wikipedia_matches,
    purge_wikipedia_matches,
    read_wikipedia_supplement,
    record_wikipedia_match,
)
from kortravelmap.providers.wikipedia import build_wikipedia_supplement
from tests.integration._subtype_seed import seed_feature_subtype

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration

TOUR = ("python-visitkorea-api", "visitkorea_tourist_attractions")
HERITAGE = ("python-krheritage-api", "krheritage_heritage_features")
MOIS = ("python-mois-api", "mois_license_features_bulk")
_FETCHED = datetime(2026, 11, 29, 18, 0, tzinfo=KST)
_REVISED = datetime(2026, 11, 20, 9, 0, tzinfo=KST)
_FINGERPRINT = "f" * 32


def feature_uuid(label: str) -> str:
    raw = bytearray(uuid5(NAMESPACE_URL, f"wikipedia-matches:{label}").bytes)
    raw[6] = (raw[6] & 0x0F) | 0x70
    raw[8] = (raw[8] & 0x3F) | 0x80
    return str(UUID(bytes=bytes(raw)))


async def _dataset_id(session: AsyncSession, provider: str, dataset_key: str) -> int:
    return int(
        (
            await session.execute(
                text(
                    """
                    INSERT INTO provider_sync.provider_datasets (
                        provider, dataset_key, display_name, source_kind, is_active, capabilities
                    )
                    SELECT :provider, :dataset_key, :provider, 'system', true,
                           jsonb_build_object('schema_version', 1,
                                              'produces', '[]'::jsonb,
                                              'extensions', '{}'::jsonb)
                    ON CONFLICT (provider, dataset_key) DO UPDATE
                        SET display_name = EXCLUDED.display_name
                    RETURNING provider_dataset_id
                    """
                ),
                {"provider": provider, "dataset_key": dataset_key},
            )
        ).scalar_one()
    )


async def seed_place(
    session: AsyncSession,
    label: str,
    *,
    name: str,
    source: tuple[str, str] = TOUR,
    entity_id: str | None = None,
    description: str | None = None,
    lon: float = 126.9753,
    lat: float = 37.5600,
) -> str:
    """공개 place 하나 + primary 원천 연결.

    대표 원천 trigger가 ``feature_primary_sources``를 채운다.
    """
    feature_id = feature_uuid(label)
    await session.execute(
        text(
            """
            INSERT INTO feature.features (
                feature_id, kind, name, category, coord, address, sido_code, sigungu_code,
                lifecycle_state, publication_state, quality_state
            )
            VALUES (
                CAST(:feature_id AS uuid), 'place', :name, '01000000',
                x_extension.ST_SetSRID(x_extension.ST_MakePoint(:lon, :lat), 4326),
                CAST(:address AS jsonb), '11', '11140', 'active', 'published', 'valid'
            )
            """
        ),
        {
            "feature_id": feature_id,
            "name": name,
            "lon": lon,
            "lat": lat,
            "address": json.dumps({"road": "서울특별시 중구 세종대로 40"}, ensure_ascii=False),
        },
    )
    await seed_feature_subtype(session, feature_id=feature_id, kind="place")
    if description is not None:
        await session.execute(
            text(
                "UPDATE feature.feature_places SET facility_info = CAST(:info AS jsonb) "
                "WHERE feature_id = CAST(:feature_id AS uuid)"
            ),
            {
                "feature_id": feature_id,
                "info": json.dumps(
                    {
                        "visitor_info": {
                            "source": "tourapi",
                            "attribution": "한국관광공사",
                            "description": description,
                        }
                    },
                    ensure_ascii=False,
                ),
            },
        )
    entity_key = f"wikipedia-{label}"
    provider, dataset_key = source
    await session.execute(
        text(
            """
            INSERT INTO provider_sync.source_entities (
                source_entity_key, provider_dataset_id, source_entity_type,
                source_entity_id, first_seen_at, last_seen_at
            )
            VALUES (:key, :dataset_id, 'place', :entity_id, now(), now())
            """
        ),
        {
            "key": entity_key,
            "dataset_id": await _dataset_id(session, provider, dataset_key),
            "entity_id": entity_id or entity_key,
        },
    )
    await session.execute(
        text(
            """
            INSERT INTO provider_sync.source_links (
                feature_id, source_entity_key, source_role, match_method, confidence
            )
            VALUES (CAST(:feature_id AS uuid), :key, 'primary', 'exact', 100)
            """
        ),
        {"feature_id": feature_id, "key": entity_key},
    )
    await session.flush()
    return feature_id


def match_write(
    feature_id: str,
    *,
    place_name: str,
    qid: str | None,
    title: str | None = "숭례문위키검",
    method: str | None = "exact_name",
    state: str = "matched",
    reason: str | None = None,
    fingerprint: str = _FINGERPRINT,
    rule_version: str = WIKIPEDIA_MATCH_RULE_VERSION,
) -> WikipediaMatchWrite:
    matched = state == "matched"
    return WikipediaMatchWrite(
        feature_id=feature_id,
        state=state,  # type: ignore[arg-type]
        reason=reason or (method if matched and method else "no_candidate"),
        wikidata_qid=qid if matched else None,
        article_title=title if matched else None,
        place_name=place_name,
        place_fingerprint=fingerprint,
        rule_version=rule_version,
        evidence={"rule": rule_version, "candidates": []},
        match_method=method if matched else None,  # type: ignore[arg-type]
    )


def summary_update(
    feature_id: str, *, qid: str, title: str = "숭례문위키검", revision: int = 42513622
) -> WikipediaFreshnessUpdate:
    supplement = build_wikipedia_supplement(
        title=title,
        qid=qid,
        revision_id=revision,
        revision_timestamp=_REVISED,
        source_url="https://ko.wikipedia.org/wiki/x",
        extract="숭례문은 서울의 남쪽 대문이다.",
        retrieved_at=_FETCHED,
    )
    assert supplement is not None
    return WikipediaFreshnessUpdate(
        feature_id=feature_id,
        wikidata_qid=qid,
        article_title=title,
        action="set",
        summary=supplement,
    )


async def match_row(session: AsyncSession, feature_id: str) -> dict[str, Any] | None:
    row = (
        (
            await session.execute(
                text(
                    "SELECT state, reason, match_method, wikidata_qid, article_title, "
                    "revision_id, summary IS NOT NULL AS has_summary, demotion_observed_at, "
                    "empty_intro_observed_at, recheck_requested, evidence "
                    "FROM feature.place_wikipedia_matches WHERE feature_id = CAST(:id AS uuid)"
                ),
                {"id": feature_id},
            )
        )
        .mappings()
        .first()
    )
    return None if row is None else dict(row)


async def _matched_with_summary(
    session: AsyncSession, label: str, *, name: str, qid: str, source: tuple[str, str] = TOUR
) -> str:
    feature_id = await seed_place(session, label, name=name, source=source)
    assert await record_wikipedia_match(
        session, match_write(feature_id, place_name=name, qid=qid)
    ) == "recorded"
    assert await apply_wikipedia_freshness(session, summary_update(feature_id, qid=qid))
    return feature_id


async def test_scope_reads_tourism_places_heritage_key_description_and_blocks(
    migrated_session: AsyncSession,
) -> None:
    tour = await seed_place(migrated_session, "tour", name="숭례문위키검")
    described = await seed_place(
        migrated_session, "described", name="덕수궁위키검", description="소개"
    )
    heritage = await seed_place(
        migrated_session, "heritage", name="서울 숭례문위키검", source=HERITAGE,
        entity_id="11-00010000-11",
    )
    mois = await seed_place(migrated_session, "mois", name="식당위키검", source=MOIS)
    await migrated_session.execute(
        text(
            "INSERT INTO feature.place_wikipedia_blocks (feature_id, wikidata_qid, reason, "
            "blocked_by) VALUES (CAST(:id AS uuid), 'Q99001', '형제 문서', 'ops'), "
            "(CAST(:id AS uuid), 'Q99002', '동명 문서', 'ops')"
        ),
        {"id": tour},
    )

    places = {
        place.feature_id: place
        for place in await list_wikipedia_scope_places(migrated_session)
    }

    assert tour in places
    assert mois not in places  # MOIS 단독은 대상이 아니다
    assert places[tour].has_description is False
    assert places[described].has_description is True
    assert places[heritage].heritage_key == "11-00010000-11"
    assert places[tour].address_text == "서울특별시 중구 세종대로 40"
    assert places[tour].lon is not None
    assert places[tour].state is None
    assert places[tour].blocked_qids == frozenset({"Q99001", "Q99002"})
    assert places[described].blocked_qids == frozenset()


async def test_same_article_keeps_summary_and_changed_article_clears_it(
    migrated_session: AsyncSession,
) -> None:
    name = "숭례문위키검"
    feature_id = await _matched_with_summary(migrated_session, "summary", name=name, qid="Q91001")
    read = await read_wikipedia_supplement(migrated_session, feature_id)
    assert read is not None
    assert read.supplement.revision_id == 42513622
    assert read.supplement.license.kind == "cc_by_sa_4_0"
    digest = read.digest

    # 같은 (QID, 제목) → 요약 유지.
    await record_wikipedia_match(
        migrated_session, match_write(feature_id, place_name=name, qid="Q91001")
    )
    kept = await read_wikipedia_supplement(migrated_session, feature_id)
    assert kept is not None
    assert kept.digest == digest

    # 다른 입력으로 다른 QID → 요약을 남기지 않는다(입력이 바뀌어 두 번 관측 규칙도 아님).
    await record_wikipedia_match(
        migrated_session,
        match_write(feature_id, place_name=name, qid="Q91002", fingerprint="e" * 32),
    )
    assert await read_wikipedia_supplement(migrated_session, feature_id) is None
    row = await match_row(migrated_session, feature_id)
    assert row is not None
    assert row["wikidata_qid"] == "Q91002"
    assert row["has_summary"] is False


async def test_demotion_needs_two_consecutive_observations(
    migrated_session: AsyncSession,
) -> None:
    """High: 같은 입력에서 matched → unmatched는 두 번 연속 관측돼야 한다(일시 흔들림 보호)."""
    name = "숭례문위키검"
    feature_id = await _matched_with_summary(migrated_session, "demote", name=name, qid="Q91101")
    unmatched = match_write(feature_id, place_name=name, qid=None, state="unmatched")

    assert await record_wikipedia_match(migrated_session, unmatched) == "demotion_pending"
    row = await match_row(migrated_session, feature_id)
    assert row is not None
    assert row["state"] == "matched"
    assert row["has_summary"] is True
    assert row["demotion_observed_at"] is not None
    assert row["evidence"]["pending_demotion"]["state"] == "unmatched"
    assert await read_wikipedia_supplement(migrated_session, feature_id) is not None

    # 그사이 matched가 다시 관측되면 첫 관측은 지워진다(연속이 아니다).
    await record_wikipedia_match(
        migrated_session, match_write(feature_id, place_name=name, qid="Q91101")
    )
    row = await match_row(migrated_session, feature_id)
    assert row is not None
    assert row["demotion_observed_at"] is None
    assert row["has_summary"] is True

    assert await record_wikipedia_match(migrated_session, unmatched) == "demotion_pending"
    assert await record_wikipedia_match(migrated_session, unmatched) == "recorded"
    row = await match_row(migrated_session, feature_id)
    assert row is not None
    assert row["state"] == "unmatched"
    assert row["has_summary"] is False
    assert row["wikidata_qid"] is None
    assert await read_wikipedia_supplement(migrated_session, feature_id) is None


async def test_changed_input_demotes_at_once(migrated_session: AsyncSession) -> None:
    """이름·좌표 지문이 바뀐 장소는 옛 판정이 남의 것일 수 있다 — 기다리지 않는다."""
    name = "숭례문위키검"
    feature_id = await _matched_with_summary(migrated_session, "renamed", name=name, qid="Q91201")

    outcome = await record_wikipedia_match(
        migrated_session,
        match_write(feature_id, place_name=name, qid=None, state="unmatched", fingerprint="a" * 32),
    )

    assert outcome == "recorded"
    row = await match_row(migrated_session, feature_id)
    assert row is not None
    assert row["state"] == "unmatched"
    assert row["has_summary"] is False


async def test_qid_conflict_is_decided_by_strength_not_by_who_came_first(
    migrated_session: AsyncSession,
) -> None:
    """M-2: 정확 일치끼리는 둘 다 모호, 식별자 일치는 가져가고, 약한 쪽은 물러난다.

    종전(v1)에는 기존 보유자가 무조건 이겼다 — 먼저 적재된 쪽이 이기는 것은 정확성 근거가 아니다.
    """
    qid = "Q91301"
    first = await _matched_with_summary(migrated_session, "conflict-a", name="향교위키검", qid=qid)
    second = await seed_place(migrated_session, "conflict-b", name="향교위키검")
    identifier = await seed_place(
        migrated_session, "conflict-id", name="경주향교위키검", source=HERITAGE,
        entity_id="11-00990000-11",
    )
    late = await seed_place(migrated_session, "conflict-late", name="향교위키검")

    # 같은 수준(정확 일치)끼리 → 둘 다 ambiguous(qid_conflict). 노린 QID는 남긴다.
    assert await record_wikipedia_match(
        migrated_session, match_write(second, place_name="향교위키검", qid=qid)
    ) == "qid_conflict"
    for feature_id in (first, second):
        row = await match_row(migrated_session, feature_id)
        assert row is not None
        assert (row["state"], row["reason"]) == ("ambiguous", "qid_conflict")
        assert row["wikidata_qid"] == qid
        assert row["has_summary"] is False
    assert await read_wikipedia_supplement(migrated_session, first) is None

    # 식별자 일치가 오면 가져간다 — 맞붙던 둘은 qid_taken.
    assert await record_wikipedia_match(
        migrated_session,
        match_write(identifier, place_name="경주향교위키검", qid=qid, method="identifier"),
    ) == "took_qid"
    row = await match_row(migrated_session, identifier)
    assert row is not None
    assert (row["state"], row["match_method"]) == ("matched", "identifier")
    for feature_id in (first, second):
        row = await match_row(migrated_session, feature_id)
        assert row is not None
        assert (row["state"], row["reason"]) == ("ambiguous", "qid_taken")

    # 더 약한 새 판정은 물러난다.
    assert await record_wikipedia_match(
        migrated_session, match_write(late, place_name="향교위키검", qid=qid)
    ) == "qid_taken"

    # 식별자 보유자가 QID를 놓으면(입력이 바뀌어 미매칭) 맞붙던 장소들에 재판정을 요청한다.
    await record_wikipedia_match(
        migrated_session,
        match_write(
            identifier, place_name="경주향교위키검", qid=None, state="unmatched",
            fingerprint="b" * 32,
        ),
    )
    for feature_id in (first, second, late):
        row = await match_row(migrated_session, feature_id)
        assert row is not None
        assert row["recheck_requested"] is True


async def test_block_list_hides_at_once_and_forbids_rematch(
    migrated_session: AsyncSession,
) -> None:
    """M-3: 관리자 차단은 공개 읽기에서 바로 사라지고, 기록도 그 QID로 matched를 쓰지 못한다."""
    name = "숭례문위키검"
    feature_id = await _matched_with_summary(migrated_session, "blocked", name=name, qid="Q91401")
    assert await read_wikipedia_supplement(migrated_session, feature_id) is not None

    await migrated_session.execute(
        text(
            "INSERT INTO feature.place_wikipedia_blocks (feature_id, wikidata_qid, reason, "
            "blocked_by) VALUES (CAST(:id AS uuid), 'Q91401', '형제 문서 오매칭', 'ops')"
        ),
        {"id": feature_id},
    )
    assert await read_wikipedia_supplement(migrated_session, feature_id) is None

    # 차단된 QID는 두 번 관측을 기다리지 않고, 다시 matched로 쓰이지도 않는다.
    outcome = await record_wikipedia_match(
        migrated_session, match_write(feature_id, place_name=name, qid="Q91401")
    )
    assert outcome == "blocked"
    row = await match_row(migrated_session, feature_id)
    assert row is not None
    assert (row["state"], row["reason"]) == ("unmatched", "blocked")
    assert row["has_summary"] is False


async def test_freshness_updates_and_two_step_empty_intro(
    migrated_session: AsyncSession,
) -> None:
    name = "숭례문위키검"
    qid = "Q91501"
    feature_id = await _matched_with_summary(migrated_session, "fresh", name=name, qid=qid)
    articles = {
        article.feature_id: article
        for article in await list_wikipedia_matched_articles(migrated_session)
    }
    assert articles[feature_id].revision_id == 42513622

    def update(action: str, **kwargs: Any) -> WikipediaFreshnessUpdate:
        return WikipediaFreshnessUpdate(
            feature_id=feature_id,
            wikidata_qid=qid,
            article_title="숭례문위키검",
            action=action,  # type: ignore[arg-type]
            **kwargs,
        )

    assert await apply_wikipedia_freshness(migrated_session, update("touch"))
    # 빈 도입부 — 첫 관측은 요약을 지키고, 두 번째에 지운다.
    assert await apply_wikipedia_freshness(migrated_session, update("empty_intro"))
    row = await match_row(migrated_session, feature_id)
    assert row is not None
    assert row["has_summary"] is True
    assert row["empty_intro_observed_at"] is not None
    assert await apply_wikipedia_freshness(migrated_session, update("empty_intro"))
    row = await match_row(migrated_session, feature_id)
    assert row is not None
    assert row["has_summary"] is False
    # 새 판이 다시 실리면 빈 도입부 관측은 지워진다.
    assert await apply_wikipedia_freshness(
        migrated_session, summary_update(feature_id, qid=qid, revision=42513700)
    )
    row = await match_row(migrated_session, feature_id)
    assert row is not None
    assert row["revision_id"] == 42513700
    assert row["empty_intro_observed_at"] is None
    # 삭제 → 요약 제거 + 재판정 요청.
    assert await apply_wikipedia_freshness(migrated_session, update("clear", reason="missing"))
    row = await match_row(migrated_session, feature_id)
    assert row is not None
    assert row["state"] == "matched"
    assert row["has_summary"] is False
    assert row["recheck_requested"] is True
    assert row["evidence"]["article_gone"]["reason"] == "missing"
    # 그사이 판정이 다른 QID로 바뀌었으면 건드리지 않는다.
    stale = WikipediaFreshnessUpdate(
        feature_id=feature_id, wikidata_qid="Q1", article_title="x", action="touch"
    )
    assert await apply_wikipedia_freshness(migrated_session, stale) is False


async def test_public_read_filters_rule_scope_name_and_method(
    migrated_session: AsyncSession,
) -> None:
    """M-4: 지금 규칙 판·대상 범위·판정 때 이름이 맞는 행만 공개한다."""
    # 옛 규칙 판의 matched는 공개하지 않는다.
    old_rule = await seed_place(migrated_session, "old-rule", name="흥인지문위키검")
    await record_wikipedia_match(
        migrated_session,
        match_write(
            old_rule, place_name="흥인지문위키검", qid="Q91601", rule_version="wikipedia-match-v1"
        ),
    )
    await apply_wikipedia_freshness(migrated_session, summary_update(old_rule, qid="Q91601"))
    assert await read_wikipedia_supplement(migrated_session, old_rule) is None

    # 판정 뒤 장소 이름이 바뀌었으면(판정 때 이름 ≠ 지금 이름) 다시 판정할 때까지 감춘다.
    renamed = await seed_place(migrated_session, "renamed-read", name="돈의문위키검")
    await record_wikipedia_match(
        migrated_session, match_write(renamed, place_name="옛 돈의문위키검", qid="Q91602")
    )
    await apply_wikipedia_freshness(migrated_session, summary_update(renamed, qid="Q91602"))
    assert await read_wikipedia_supplement(migrated_session, renamed) is None

    # 대상 범위 밖(MOIS primary)이면 행이 남아 있어도 공개하지 않는다.
    out_of_scope = await seed_place(migrated_session, "mois-read", name="식당위키검", source=MOIS)
    await record_wikipedia_match(
        migrated_session, match_write(out_of_scope, place_name="식당위키검", qid="Q91603")
    )
    await apply_wikipedia_freshness(migrated_session, summary_update(out_of_scope, qid="Q91603"))
    assert await read_wikipedia_supplement(migrated_session, out_of_scope) is None

    # 맞는 행은 공개한다(대조군).
    ok = await _matched_with_summary(migrated_session, "read-ok", name="광희문위키검", qid="Q91604")
    assert await read_wikipedia_supplement(migrated_session, ok) is not None


async def test_checks_reject_foreign_host_and_oversized_jsonb(
    migrated_session: AsyncSession,
) -> None:
    name = "숭례문위키검"
    feature_id = await _matched_with_summary(migrated_session, "checks", name=name, qid="Q91701")
    for statement in (
        "UPDATE feature.place_wikipedia_matches SET summary = jsonb_set(summary, "
        "'{source_url}', '\"https://en.wikipedia.org/wiki/x\"') "
        "WHERE feature_id = CAST(:id AS uuid)",
        "UPDATE feature.place_wikipedia_matches SET evidence = jsonb_build_object('pad', "
        "repeat('가', 30000)) WHERE feature_id = CAST(:id AS uuid)",
        "UPDATE feature.place_wikipedia_matches SET summary = summary || jsonb_build_object("
        "'pad', repeat('가', 30000)) WHERE feature_id = CAST(:id AS uuid)",
    ):
        savepoint = await migrated_session.begin_nested()
        with pytest.raises(IntegrityError):
            await migrated_session.execute(text(statement), {"id": feature_id})
        await savepoint.rollback()


async def test_prune_and_purge_keep_the_block_list(migrated_session: AsyncSession) -> None:
    kept = await seed_place(migrated_session, "kept", name="숭례문위키검")
    gone = await seed_place(migrated_session, "gone", name="식당위키검", source=MOIS)
    await record_wikipedia_match(
        migrated_session, match_write(kept, place_name="숭례문위키검", qid="Q91801")
    )
    await record_wikipedia_match(
        migrated_session, match_write(gone, place_name="식당위키검", qid="Q91802")
    )
    await migrated_session.execute(
        text(
            "INSERT INTO feature.place_wikipedia_blocks (feature_id, wikidata_qid, reason, "
            "blocked_by) VALUES (CAST(:id AS uuid), 'Q91803', '시험', 'ops')"
        ),
        {"id": kept},
    )

    assert await prune_wikipedia_matches(migrated_session) >= 1
    assert await match_row(migrated_session, gone) is None
    assert await match_row(migrated_session, kept) is not None

    assert await purge_wikipedia_matches(migrated_session) >= 1
    assert await match_row(migrated_session, kept) is None
    blocks = (
        await migrated_session.execute(
            text(
                "SELECT count(*) FROM feature.place_wikipedia_blocks "
                "WHERE feature_id = CAST(:id AS uuid)"
            ),
            {"id": kept},
        )
    ).scalar_one()
    assert blocks == 1
