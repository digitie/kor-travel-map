"""Pinvi 보강 요청부터 실제 API 계정의 저장과 소비자별 재조회까지 검증한다."""

import asyncio
import hashlib
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import httpx
import pytest
from kortravelmap.api import db as api_db
from kortravelmap.api.app import create_app
from kortravelmap.api.auth import (
    ADMIN_ACTOR_HEADER,
    ADMIN_PROXY_SECRET_HEADER,
    SERVICE_TOKEN_HEADER,
)
from kortravelmap.api.http_revision import revision_etag
from kortravelmap.api.settings import ApiSettings
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from kortravelmap.infra import feature_identity, feature_repo
from kortravelmap.providers.mcst import file_rows_to_bundles
from tests.integration._db_cleanup import truncate_committed_test_rows
from tests.integration._feature_ids import feature_uuid
from tests.integration._owned_pg import scalar_container as scalar_container
from tests.integration._owned_pg import scalar_engines as scalar_engines
from tests.integration.test_public_features_view import _ins_feature

pytestmark = [pytest.mark.integration, pytest.mark.e2e]

_PLACE = feature_uuid("pinvi-e2e-place")
_OTHER = feature_uuid("pinvi-e2e-other")
_NAME = "보강검증장소"
_BASE = "06020000"
_NEW = "01040103"
_WRITE, _NEXT, _READ = (str(uuid4()) for _ in range(3))
_PROXY = str(uuid4())
_SERVICE = f"/v1/service/admin-features/{_PLACE}"
_PUBLIC = f"/v1/features/{_PLACE}"
_BOUNDS = {"min_lon": 126.97, "min_lat": 37.56, "max_lon": 126.99, "max_lat": 37.58}


def _client(api_runtime_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch) -> httpx.AsyncClient:
    # 요청마다 앱이 독립 세션을 열고 커밋한다.
    monkeypatch.setattr(api_db, "_get_engine", lambda: api_runtime_engine)
    for key, token in (
        ("ENRICHMENT_TOKEN_SHA256", _WRITE),
        ("ENRICHMENT_TOKEN_SHA256_NEXT", _NEXT),
        ("ADMIN_FEATURES_READ_TOKEN_SHA256", _READ),
    ):
        monkeypatch.setenv(
            "KOR_TRAVEL_MAP_API_PINVI_" + key, hashlib.sha256(token.encode()).hexdigest()
        )
    monkeypatch.setenv("KOR_TRAVEL_MAP_API_ADMIN_PROXY_SECRET", _PROXY)
    app = create_app(ApiSettings(public_api_key_required=False, vworld_api_key=None))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test")


@pytest.fixture
async def api(
    migrated_engine: AsyncEngine, api_runtime_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[httpx.AsyncClient]:
    async with AsyncSession(migrated_engine) as session, session.begin():
        await _ins_feature(session, feature_id=_PLACE, name=_NAME, category=_BASE)
    try:
        async with _client(api_runtime_engine, monkeypatch) as client:
            yield client
    finally:
        async with AsyncSession(migrated_engine) as session, session.begin():
            await truncate_committed_test_rows(session, "TRUNCATE feature.features CASCADE")


async def _put(
    api: httpx.AsyncClient,
    revision: int,
    data: dict[str, Any] | None,
    *,
    category: str | None = _NEW,
    fid: str = _PLACE,
    token: str = _WRITE,
    status: int = 200,
    received: int | None = None,
) -> None:
    response = await api.put(
        f"/v1/service/features/{fid}/pinvi-enrichment",
        headers={SERVICE_TOKEN_HEADER: token},
        json={"revision": revision, "category_code": category, "data": data},
    )
    assert response.status_code == status, response.text
    if status == 200:
        assert response.json() == {"data": {"feature_id": fid, "revision": received or revision}}


async def _get(api: httpx.AsyncClient, path: str = _PUBLIC, **params: Any) -> dict[str, Any]:
    response = await api.get(path, params=params)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert isinstance(data, dict)
    return data


async def _stored(engine: AsyncEngine, fid: str = _PLACE) -> tuple[Any, ...] | None:
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT revision, category_code, data FROM feature.pinvi_enrichments "
                    "WHERE feature_id=:fid"
                ),
                {"fid": fid},
            )
        ).one_or_none()
    return tuple(row) if row is not None else None


async def _batch(api: httpx.AsyncClient, *items: dict[str, Any]) -> list[dict[str, Any]]:
    response = await api.post("/v1/features/batch", json={"items": items})
    assert response.status_code == 200, response.text
    rows = response.json()["data"]["items"]
    assert isinstance(rows, list)
    return rows


async def test_normalized_evidence_reaches_public_detail(
    api: httpx.AsyncClient, migrated_engine: AsyncEngine
) -> None:
    url = "https://example.org/reserve?day=2"
    source = {"id": "page", "title": "예약 안내", "url": url}
    booking = {"target": "체험", "status": "required", "source_ids": ["page"], "url": url}
    await _put(
        api,
        1,
        {
            "sources": [
                {**source, "url": "https://EXAMPLE.org:443/reserve?utm_source=a&day=2#old"}
            ],
            "reservations": [{**booking, "url": url + "&gclid=ad"}],
            "checked_at": "2026-12-29T00:00:00Z",
        },
    )
    clean = {
        "sources": [source],
        "reservations": [booking],
        "checked_at": "2026-12-29T00:00:00+00:00",
    }
    assert await _stored(migrated_engine) == (1, _NEW, clean)
    public = await _get(api)
    assert public["category"] == _NEW
    assert public["detail"]["source_category_code"] == _BASE
    assert public["detail"]["pinvi_enrichment"] == clean


async def test_read_scope_cannot_withdraw_and_writer_cannot_read_service_detail(
    api: httpx.AsyncClient, migrated_engine: AsyncEngine
) -> None:
    await _put(api, 3, {"confidence": 4})
    await _put(api, 4, None, category=None, token=_READ, status=403)
    denied = await api.get(_SERVICE, headers={SERVICE_TOKEN_HEADER: _WRITE})
    assert denied.status_code == 403
    assert await _stored(migrated_engine) == (3, _NEW, {"confidence": 4})
    allowed = await api.get(_SERVICE, headers={SERVICE_TOKEN_HEADER: _READ})
    assert allowed.status_code == 200, allowed.text
    feature = allowed.json()["data"]["feature"]
    assert feature["category"] == _NEW
    assert feature["detail"]["pinvi_enrichment"] == {"confidence": 4}


async def test_broken_booking_reference_can_be_corrected_at_same_revision(
    api: httpx.AsyncClient, migrated_engine: AsyncEngine
) -> None:
    await _put(api, 1, {"confidence": 2})
    sources = [
        {"id": key, "title": "전시", "url": f"https://example.org/{key}"}
        for key in ("show", "book")
    ]
    show = {
        "id": "ex",
        "title": "기획전",
        "description": "겨울",
        "permanent": False,
        "source_ids": ["show"],
        "booking_url": sources[1]["url"],
    }
    await _put(api, 2, {"sources": sources, "exhibitions": [show]}, category=None, status=422)
    assert await _stored(migrated_engine) == (1, _NEW, {"confidence": 2})
    corrected = {"sources": sources, "exhibitions": [{**show, "source_ids": ["show", "book"]}]}
    await _put(api, 2, corrected, category=None)
    public = await _get(api)
    assert public["category"] == _BASE
    assert public["detail"]["pinvi_enrichment"] == corrected


async def test_partial_hours_require_a_boolean_and_survive_the_public_round_trip(
    api: httpx.AsyncClient, migrated_engine: AsyncEngine
) -> None:
    source = {"id": "store", "title": "금요일 영업", "url": "https://example.org/hours"}
    hours = {
        "timezone": "Asia/Seoul",
        "periods": [{"open": {"day": 5, "time": "2000"}, "close": {"day": 6, "time": "0200"}}],
    }

    def card(schedule: dict[str, Any]) -> dict[str, Any]:
        return {"sources": [source], "visit": {"source_ids": ["store"], "opening_hours": schedule}}

    partial = card({**hours, "partial": True})
    await _put(api, 1, partial)
    assert (await _get(api))["detail"]["pinvi_enrichment"] == partial
    for invalid in (hours, {**hours, "partial": "false"}):
        await _put(api, 2, card(invalid), category=None, status=422)
        assert await _stored(migrated_engine) == (1, _NEW, partial)
        public = await _get(api)
        assert public["category"] == _NEW
        assert public["detail"]["pinvi_enrichment"] == partial

    complete = card({**hours, "partial": False})
    await _put(api, 2, complete, category=None)
    assert await _stored(migrated_engine) == (2, None, complete)
    public = await _get(api)
    assert public["category"] == _BASE
    assert public["detail"]["pinvi_enrichment"] == complete


async def test_private_fields_and_uncited_reservation_never_replace_published_card(
    api: httpx.AsyncClient, migrated_engine: AsyncEngine
) -> None:
    old = {"confidence": 3}
    await _put(api, 8, old)
    assert (await _get(api))["detail"]["pinvi_enrichment"] == old
    sources = [
        {"id": key, "title": key, "url": f"https://example.org/{key}"}
        for key in ("store", "booking")
    ]
    reservation = {
        "source_ids": ["booking"], "status": "required", "target": "단체", "url": sources[1]["url"]
    }
    clean = {"sources": sources, "reservations": [reservation]}
    # 전체 출처에 예약 주소가 있어도 해당 항목이 직접 인용해야 한다.
    for invalid in (
        {**clean, "reservations": [{**reservation, "source_ids": ["store"]}]},
        {**clean, "reservations": [{**reservation, "notes": "비공개 요청 사항"}]},
        {
            **clean,
            "menus": [
                {
                    "id": "tea",
                    "name": "차",
                    "featured": True,
                    "source_ids": ["store"],
                    "photo_ids": ["private-photo"],
                }
            ],
        },
    ):
        await _put(api, 9, invalid, category=None, status=422)
        assert await _stored(migrated_engine) == (8, _NEW, old)
        assert (await _get(api))["detail"]["pinvi_enrichment"] == old

    await _put(api, 9, clean, category=None)
    await _put(api, 8, old, received=9)
    assert await _stored(migrated_engine) == (9, None, clean)
    assert (await _get(api))["detail"]["pinvi_enrichment"] == clean


async def test_token_rotation_keeps_first_payload_and_cached_card(api: httpx.AsyncClient) -> None:
    await _put(api, 8, {"confidence": 3}, token=_NEXT)
    published = await _get(api)
    await _put(api, 8, {"confidence": 5}, category=None)
    await _put(api, 7, None, category=None, received=8)
    replayed = await _get(api)
    assert replayed["category"] == _NEW
    assert replayed["detail"]["pinvi_enrichment"] == {"confidence": 3}
    (card,) = await _batch(
        api, {"feature_id": _PLACE, "known_row_revision": published["row_revision"]}
    )
    assert card["state"] == "unchanged"
    assert "trip_card" not in card


async def test_first_withdrawal_blocks_delayed_publication_then_allows_newer_card(
    api: httpx.AsyncClient, migrated_engine: AsyncEngine
) -> None:
    # 송신 순서가 뒤집혀 첫 수신이 철회인 경우에도 판을 기억한다.
    await _put(api, 10, None, category=None)
    await _put(api, 9, {"confidence": 1}, received=10)
    assert await _stored(migrated_engine) == (10, None, None)
    hidden = await _get(api)
    assert "pinvi_enrichment" not in hidden["detail"]
    await _put(api, 11, {"confidence": 5})
    (card,) = await _batch(
        api, {"feature_id": _PLACE, "known_row_revision": hidden["row_revision"]}
    )
    assert card["state"] == "found"
    assert card["trip_card"]["category"] == _NEW
    assert card["row_revision"] == (await _get(api))["row_revision"]


async def test_public_event_is_readable_but_never_an_enrichment_target(
    api: httpx.AsyncClient, migrated_engine: AsyncEngine
) -> None:
    async with AsyncSession(migrated_engine) as session, session.begin():
        await _ins_feature(
            session, feature_id=_OTHER, name="시험 축제", kind="event", category="02010000"
        )
    event = f"/v1/features/{_OTHER}"
    before = await _get(api, event)
    assert before["kind"] == "event"
    await _put(api, 1, {"confidence": 4}, fid=_OTHER, status=404)
    await _put(api, 2, None, category=None, fid=_OTHER, status=404)
    assert await _stored(migrated_engine, _OTHER) is None
    assert (await _get(api, event))["row_revision"] == before["row_revision"]
    await _put(api, 1, {"confidence": 4})
    assert (await _get(api))["category"] == _NEW


async def test_suppression_hides_card_and_blocks_replay_after_withdrawal(
    api: httpx.AsyncClient, migrated_engine: AsyncEngine
) -> None:
    await _put(api, 5, {"confidence": 3})
    change = text("UPDATE feature.features SET publication_state=:state WHERE feature_id=:fid")
    async with migrated_engine.begin() as conn:
        await conn.execute(change, {"state": "suppressed", "fid": _PLACE})
    assert (await api.get(_PUBLIC)).status_code == 404
    missing = feature_uuid("pinvi-e2e-missing")
    absent, hidden = await _batch(api, {"feature_id": missing}, {"feature_id": _PLACE})
    assert absent == {"feature_id": missing, "state": "missing"}
    assert hidden["feature_id"] == _PLACE
    assert hidden["state"] == "suppressed"
    assert "trip_card" not in hidden
    await _put(api, 9, {"confidence": 4}, category=None, status=404)
    await _put(api, 7, None, category=None)
    async with migrated_engine.begin() as conn:
        await conn.execute(change, {"state": "published", "fid": _PLACE})
    await _put(api, 6, {"confidence": 2}, received=7)
    (restored,) = await _batch(api, {"feature_id": _PLACE})
    assert restored["trip_card"]["category"] == _BASE
    assert "pinvi_enrichment" not in (await _get(api))["detail"]


async def test_override_release_reveals_latest_category_without_resending(
    scalar_engines: tuple[AsyncEngine, AsyncEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    # 해제 명령은 복원할 원천 값이 필요하다. 원천과 관리자 명령 이력은 전용 DB에 격리한다.
    _, runtime = scalar_engines
    (bundle,) = await file_rows_to_bundles(
        [
            {
                "TITLE": _NAME,
                "CATEGORY1": "숙박시설",
                "CATEGORY2": "호텔",
                "CATEGORY3": "관광호텔",
                "ADDRESS": "서울특별시 종로구 세종대로 1",
                "COORDINATES": "N37.5665, E126.9784",
            }
        ],
        slug="pet_friendly_culture_facilities_csv",
        fetched_at=datetime(2026, 12, 1, tzinfo=UTC),
    )
    async with AsyncSession(runtime) as session, session.begin():
        await feature_repo.load_bundle(session, bundle)
        identity = await feature_identity.resolve_feature_identity(
            session, bundle.feature.feature_id
        )
        assert identity is not None
        fid = identity.feature_id

    detail = f"/v1/features/{fid}"
    overrides = f"/v1/admin/features/{fid}/field-overrides"
    headers = {ADMIN_PROXY_SECRET_HEADER: _PROXY, ADMIN_ACTOR_HEADER: "admin:pinvi-test"}
    async with _client(runtime, monkeypatch) as api:
        original = await _get(api, detail)
        assert original["category"] not in (_BASE, _NEW)
        authored = await api.post(
            overrides,
            headers={
                **headers,
                "Idempotency-Key": str(uuid4()),
                "If-Match": revision_etag(original["row_revision"]),
            },
            json={"reason_code": "category_pin", "values": {"core.category": _BASE}},
        )
        assert authored.status_code == 200, authored.text
        await _put(api, 1, {"confidence": 2}, category=None, fid=fid)
        await _put(api, 2, {"confidence": 5}, fid=fid)
        pinned = await _get(api, detail)
        assert pinned["category"] == _BASE
        assert pinned["detail"]["pinvi_enrichment"] == {"confidence": 5}
        assert not (await _get(api, "/v1/features/search", q=_NAME, category=_NEW))["items"]

        # 관리자 ETag와 공개 캐시 판은 다르다. 보강을 재전송하지 않고 고정만 해제한다.
        revoked = await api.post(
            overrides + "/revoke",
            headers={
                **headers,
                "Idempotency-Key": str(uuid4()),
                "If-Match": authored.headers["etag"],
            },
            json={"reason_code": "category_release", "field_paths": ["core.category"]},
        )
        assert revoked.status_code == 200, revoked.text
        found = await _get(api, "/v1/features/search", q=_NAME, category=_NEW)
        assert [row["feature_id"] for row in found["items"]] == [fid]
        released = await _get(api, detail)
        assert released["category"] == _NEW
        assert released["detail"]["source_category_code"] == original["category"]
        (card,) = await _batch(
            api, {"feature_id": fid, "known_row_revision": pinned["row_revision"]}
        )
        assert card["state"] == "found"
        assert card["trip_card"]["category"] == _NEW
        assert card["row_revision"] == released["row_revision"] > pinned["row_revision"]


async def test_category_reset_only_moves_one_nearby_point(
    api: httpx.AsyncClient, migrated_engine: AsyncEngine
) -> None:
    async with AsyncSession(migrated_engine) as session, session.begin():
        await _ins_feature(session, feature_id=_OTHER, name="이웃 장소", lon=126.980)
    await _put(api, 4, {"confidence": 4})
    await _put(api, 4, {"confidence": 2}, fid=_OTHER)

    async def nearby(category: str) -> list[str]:
        page = await _get(
            api, "/v1/features/nearby", lon=126.978, lat=37.5665, radius_m=500, category=category
        )
        return [row["feature_id"] for row in page["items"]]

    assert await nearby(_NEW) == [_PLACE, _OTHER]
    await _put(api, 5, {"confidence": 5}, category=None)
    assert await nearby(_NEW) == [_OTHER]
    assert await nearby(_BASE) == [_PLACE]
    assert (await _get(api))["detail"]["pinvi_enrichment"] == {"confidence": 5}


async def test_withdrawal_rebuilds_cluster_singleton_and_exclusion(
    api: httpx.AsyncClient, migrated_engine: AsyncEngine
) -> None:
    async with AsyncSession(migrated_engine) as session, session.begin():
        await _ins_feature(session, feature_id=_OTHER, name="원래 분류 장소", category=_NEW)
    await _put(api, 2, {})
    path = "/v1/features/in-bounds"
    selector = "place:01040000"
    group = await _get(api, path, **_BOUNDS, match=selector, cluster_unit="sido")
    (both,) = group["clusters"]
    assert both["feature_count"] == 2
    assert both["singleton"] is None
    await _put(api, 3, None, category=None)
    after = await _get(api, path, **_BOUNDS, match=selector, cluster_unit="sido")
    (single,) = after["clusters"]
    assert single["feature_count"] == 1
    assert single["singleton"]["feature_id"] == _OTHER
    excluded = await _get(api, path, **_BOUNDS, exclude=selector, zoom=18)
    assert [row["feature_id"] for row in excluded["items"]] == [_PLACE]


async def test_concurrent_same_revision_never_mixes_two_publications(
    api: httpx.AsyncClient, migrated_engine: AsyncEngine
) -> None:
    # 어느 요청이 먼저 커밋해도 분류와 내용은 한 송신본에서 함께 와야 한다.
    first = {"confidence": 1}
    second = {"confidence": 5}
    # 두 API 연결이 모두 같은 테이블에 쓰려고 대기할 때만 잠금을 푼다.
    # 실패해도 잠금을 먼저 풀고 요청 종료까지 기다린 뒤 fixture가 표를 비운다.
    async with asyncio.TaskGroup() as requests, migrated_engine.begin() as blocker:
        await blocker.execute(text("LOCK TABLE feature.pinvi_enrichments IN SHARE MODE"))
        requests.create_task(_put(api, 3, first))
        requests.create_task(_put(api, 3, second, category=None, token=_NEXT))
        waiting = text("""
            SELECT count(DISTINCT pid) FROM pg_locks
            WHERE relation = 'feature.pinvi_enrichments'::regclass
              AND mode = 'RowExclusiveLock' AND NOT granted
              AND pg_backend_pid() = ANY(pg_blocking_pids(pid))
        """)
        async with asyncio.timeout(10):
            while True:
                if await blocker.scalar(waiting) == 2:
                    break
                await asyncio.sleep(0.02)
    saved = await _stored(migrated_engine)
    assert saved is not None
    assert saved in ((3, _NEW, first), (3, None, second))
    public = await _get(api)
    assert public["category"] == (saved[1] or _BASE)
    assert public["detail"]["pinvi_enrichment"] == saved[2]
