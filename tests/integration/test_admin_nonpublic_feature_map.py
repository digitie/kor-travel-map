"""#741 — admin 비공개 Feature 공간 조회 회귀(weather anchor 검사는 ADR-105로 제거)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import httpx
import pytest
from kortravelmap.api.app import create_app
from kortravelmap.api.db import get_read_snapshot_session, get_session
from kortravelmap.api.settings import ApiSettings
from sqlalchemy import text

from kortravelmap.core.ids import make_payload_hash, make_source_record_key
from kortravelmap.dto import SourceRecord
from kortravelmap.dto._enums import PriceDomain
from kortravelmap.dto.price import PriceValue
from kortravelmap.infra import (
    admin_feature_repo,
    feature_repo,
    price_repo,
)
from tests.integration._feature_ids import feature_uuid
from tests.integration._subtype_seed import seed_feature_subtype
from tests.integration.conftest import as_api_runtime

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration

_KST = timezone(timedelta(hours=9))
_NOW = datetime(2026, 7, 19, 21, 0, tzinfo=_KST)
_TEST_LON = 126.987654
_TEST_LAT = 37.576543
_BBOX = {
    "min_lon": _TEST_LON - 0.00001,
    "min_lat": _TEST_LAT - 0.00001,
    "max_lon": _TEST_LON + 0.00001,
    "max_lat": _TEST_LAT + 0.00001,
}


async def _dataset_id(
    session: AsyncSession, *, provider: str, dataset_key: str
) -> int:
    value = await session.scalar(
        text(
            """
            SELECT provider_dataset_id
            FROM provider_sync.provider_datasets
            WHERE provider = :provider AND dataset_key = :dataset_key
            """
        ),
        {"provider": provider, "dataset_key": dataset_key},
    )
    assert value is not None
    return int(value)


def _response_record(
    *,
    provider: str,
    dataset_key: str,
    source_entity_type: str,
    raw_data: dict[str, object],
    fetched_at: datetime = _NOW,
) -> SourceRecord:
    payload_hash = make_payload_hash(raw_data)
    source_entity_id = f"test:{payload_hash[:20]}"
    return SourceRecord(
        provider=provider,
        dataset_key=dataset_key,
        source_entity_type=source_entity_type,
        source_entity_id=source_entity_id,
        raw_payload_hash=payload_hash,
        raw_data=raw_data,
        fetched_at=fetched_at,
        source_record_key=make_source_record_key(
            provider=provider,
            dataset_key=dataset_key,
            source_entity_type=source_entity_type,
            source_entity_id=source_entity_id,
            raw_payload_hash=payload_hash,
        ),
    )


async def _insert_feature(
    session: AsyncSession,
    *,
    label: str,
    lifecycle_state: str = "active",
    publication_state: str = "published",
    quality_state: str = "valid",
    kind: str = "place",
    lon: float | None = _TEST_LON,
    lat: float | None = _TEST_LAT,
    geom_wkt: str | None = None,
) -> str:
    """seed를 3축 tuple로 직접 받고, 심은 **정본 키(uuid)**를 돌려준다.

    0097이 ``status``/``deleted_at``/``user_deleted_at``을 물리 삭제해 legacy 어휘를
    받아 번역하는 seed는 더 이상 성립하지 않는다 — legacy ``hidden``은 3축에서
    ``(active, suppressed, valid)``라는 tuple 자체이지, 따로 저장되는 별도 값이 아니다.
    이 테스트가 지키려는 명제("비공개 feature는 admin 표면에 보이고 공개 표면에는
    없다")는 축 tuple로 그대로 쓸 수 있으므로 번역 계층을 두지 않는다.

    T-VN-39 재키 뒤 ``feature.features.feature_id``는 uuid이고 ``name``은 text다.
    종전에는 한 바인드가 두 자리에 함께 들어가 ``inconsistent types deduced for
    parameter $1``(42P08)이 됐다. 여기서는 **바인드를 나눈다** — 식별자는 라벨에서
    결정적으로 유도한 uuid(:func:`feature_uuid`)로 uuid 자리에 가고, 사람이 읽는
    라벨은 ``name``으로 남는다. 재키 전 ``name``이 곧 라벨이었으므로 표시 계약도
    그대로다.
    """

    feature_id = feature_uuid(label)
    await session.execute(
        text(
            """
            INSERT INTO feature.features (
                feature_id, kind, name, category, coord,
                lifecycle_state, publication_state, quality_state,
                sido_code, sigungu_code, legal_dong_code, updated_at
            ) VALUES (
                CAST(:feature_id AS uuid), :kind, :name,
                '06020000',
                CASE WHEN CAST(:lon AS double precision) IS NULL THEN NULL
                     ELSE x_extension.ST_SetSRID(
                         x_extension.ST_MakePoint(
                             CAST(:lon AS double precision),
                             CAST(:lat AS double precision)
                         ), 4326
                     ) END,
                :lifecycle_state, :publication_state, :quality_state,
                '11', '11110', '1111010100', :updated_at
            )
            """
        ),
        {
            "feature_id": feature_id,
            "name": label,
            "kind": kind,
            "lon": lon,
            "lat": lat,
            "lifecycle_state": lifecycle_state,
            "publication_state": publication_state,
            "quality_state": quality_state,
            "updated_at": _NOW,
        },
    )
    # T-VN-35(ADR-086): kind별 값·geometry의 정본은 subtype이다.
    await seed_feature_subtype(
        session,
        feature_id=feature_id,
        kind=kind,
        geom_wkt=geom_wkt,
        detail={"area_kind": "area"} if kind == "area" else None,
    )
    return feature_id


async def _current_dataset_id(
    session: AsyncSession, *, provider: str, dataset_key: str
) -> int:
    """현재 summary를 검증할 dataset에 freshness policy도 함께 부여한다."""

    dataset_id = await _dataset_id(session, provider=provider, dataset_key=dataset_key)
    await session.execute(
        text(
            """
            INSERT INTO ops.provider_refresh_policies (
                provider_dataset_id, source_kind, stale_after_minutes
            ) VALUES (:provider_dataset_id, 'system', 60)
            ON CONFLICT (provider_dataset_id) DO UPDATE
            SET enabled = true, stale_after_minutes = EXCLUDED.stale_after_minutes
            """
        ),
        {"provider_dataset_id": dataset_id},
    )
    return dataset_id


async def test_admin_bbox_and_cluster_include_nonpublic_statuses(
    migrated_session: AsyncSession,
) -> None:
    # 0095 backfill이 legacy status에서 만들어낼 수 있는 서로 다른 축 tuple 전부다.
    # draft/hidden/broken은 lifecycle을 잃지 않고 publication·quality로만 비공개가 되고,
    # inactive·deleted·user_deleted는 retire 사유(운영자 deactivate / tombstone /
    # user delete)와 무관하게 (retired, suppressed) 하나로 합쳐진다. 그래서 legacy가
    # admin 지도에서 inactive는 보이고 deleted는 감추던 3분할은 3축에 상(像)이 없다 —
    # 이제 admin 표면에서 "사라짐"은 hard purge(행 부재)뿐이다(ADR-090).
    seeded = {
        "admin-map-draft": ("active", "draft", "valid"),
        "admin-map-published": ("active", "published", "valid"),
        "admin-map-suppressed": ("active", "suppressed", "valid"),
        "admin-map-quarantined": ("active", "published", "quarantined"),
        "admin-map-retired": ("retired", "suppressed", "valid"),
    }
    ids: dict[str, str] = {}
    for label, (lifecycle, publication, quality) in seeded.items():
        ids[label] = await _insert_feature(
            migrated_session,
            label=label,
            lifecycle_state=lifecycle,
            publication_state=publication,
            quality_state=quality,
        )
    await migrated_session.flush()

    # card target은 공개 여부가 아니라 admin detail target의 실재(admin-any)를 묻는다.
    # `_ADMIN_FEATURE_DETAIL_SQL`이 축 술어 없이 feature_id로만 조회하고 retired도
    # reactivate 심사 대상이므로, 카드가 없어야 하는 것은 행이 없는 feature뿐이다.
    for feature_id in ids.values():
        assert await admin_feature_repo.admin_feature_card_target_exists(
            migrated_session, feature_id
        )
    # "행이 없다"를 증명하는 값도 정본 축이어야 한다 — 재키 뒤 이 reader의 조회 키는
    # ``CAST(:feature_id AS uuid)``라, 라벨을 그대로 넣으면 관측이 아니라 22P02다.
    assert not await admin_feature_repo.admin_feature_card_target_exists(
        migrated_session, feature_uuid("admin-map-missing")
    )

    admin_rows = await admin_feature_repo.admin_features_in_bbox(
        migrated_session,
        **_BBOX,
    )
    # asyncpg는 uuid 컬럼을 ``uuid.UUID``로 돌려준다 — 비교 축을 text로 맞춘다.
    admin_ids = {str(row["feature_id"]) for row in admin_rows}
    # admin bbox는 공개 projection을 쓰지 않는다 — 축 filter를 주지 않으면 seed한 다섯
    # tuple이 모두 나온다. retired 제외를 여기 박으면 `lifecycle_state=retired` 필터가
    # 항상 빈 결과가 되어 admin in-bounds API의 축 filter 자체가 죽는다.
    assert admin_ids == set(ids.values())

    # lifecycle을 'active'로 좁히면 같은 suppressed 안에서 retired가 떨어진다 —
    # 두 축이 독립임을 이 한 쌍이 증명한다.
    suppressed_rows = await admin_feature_repo.admin_features_in_bbox(
        migrated_session,
        **_BBOX,
        lifecycle_states=["active"],
        publication_states=["suppressed"],
    )
    assert [str(row["feature_id"]) for row in suppressed_rows] == [
        ids["admin-map-suppressed"]
    ]

    suppressed_cluster = await admin_feature_repo.cluster_admin_features_in_bbox(
        migrated_session,
        **_BBOX,
        cluster_unit="sido",
        lifecycle_states=["active"],
        publication_states=["suppressed"],
    )
    marker = suppressed_cluster[0].pop("singleton")
    assert marker["feature_uuid"] == ids["admin-map-suppressed"]
    assert marker["name"] == "admin-map-suppressed"
    assert suppressed_cluster == [
        {
            "cluster_key": "11",
            "feature_count": 1,
            "lon": pytest.approx(_TEST_LON),
            "lat": pytest.approx(_TEST_LAT),
        }
    ]

    # 공개 표면의 정본은 `feature.public_features`이고 그 유일한 tuple은
    # (active, published, valid)다. quarantined는 published여도 공개되지 않는다.
    public_rows = await feature_repo.features_in_bbox(
        migrated_session,
        **_BBOX,
        price_stale_hide_days=None,
    )
    assert {str(row["feature_id"]) for row in public_rows} == {
        ids["admin-map-published"]
    }


async def test_admin_singleton_http_roundtrip(
    migrated_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """관리자 인증·필터를 통과한 단건만 집계 한 번으로 상세 선택할 수 있다."""
    expected = await _insert_feature(
        migrated_session, label="admin-singleton", publication_state="suppressed"
    )
    await _insert_feature(migrated_session, label="admin-neighbour")
    await migrated_session.flush()

    proxy = "test-only-admin-cluster-proxy-0000000000"
    app = create_app(
        ApiSettings(
            _env_file=None,
            admin_routes_enabled=True,
            admin_proxy_secret=proxy,
            ops_telemetry_enabled=False,
            prometheus_metrics_enabled=False,
        )
    )
    app.dependency_overrides[get_session] = lambda: migrated_session
    app.dependency_overrides[get_read_snapshot_session] = lambda: migrated_session
    execute = AsyncMock(wraps=migrated_session.execute)
    monkeypatch.setattr(migrated_session, "execute", execute)
    path = "/v1/admin/features/in-bounds"
    params: dict[str, str | int | float] = {**_BBOX, "zoom": 12, "kind": "place"}
    async with (
        migrated_session.begin_nested(),
        as_api_runtime(migrated_session),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://map.test"
        ) as client,
    ):
        execute.reset_mock()
        denied = await client.get(path, params=params)
        assert denied.status_code == 403
        execute.assert_not_awaited()
        client.headers.update(
            {
                "X-Kor-Travel-Map-Admin-Proxy-Secret": proxy,
                "X-Kor-Travel-Map-Actor": "admin:cluster-test",
            }
        )
        grouped = await client.get(path, params=params)
        assert grouped.status_code == 200
        (cluster,) = grouped.json()["data"]["clusters"]
        assert cluster["feature_count"] == 2
        assert cluster["singleton"] is None
        assert expected not in grouped.text

        params.update(publication_state="suppressed", category="06020000")
        execute.reset_mock()
        response = await client.get(path, params=params)
        assert response.status_code == 200
        execute.assert_awaited_once()
        data = response.json()["data"]
        assert data["mode"] == "clusters"
        assert data["items"] == []
        assert not data["truncated"]
        assert data["coverage"]["returned"] == 1
        (cluster,) = data["clusters"]
        assert cluster["feature_count"] == 1
        marker = cluster["singleton"]
        assert marker["feature_id"] == expected
        assert marker["name"] == "admin-singleton"
        assert marker["lon"] == cluster["lon"]
        assert marker["lat"] == cluster["lat"]

        items = await client.get(path, params={**params, "zoom": 14})
        assert items.status_code == 200
        (item,) = items.json()["data"]["items"]
        assert marker == {
            key: item[key]
            for key in (
                "feature_id",
                "name",
                "kind",
                "category",
                "lon",
                "lat",
                "marker_icon",
                "marker_color",
            )
        }
        detail = await client.get(f"/v1/admin/features/{marker['feature_id']}")
        assert detail.status_code == 200
        assert detail.json()["data"]["feature"]["feature_id"] == expected

        empty = await client.get(path, params={**params, "provider": "nonexistent"})
        assert empty.status_code == 200
        assert empty.json()["data"]["clusters"] == []


async def test_admin_bbox_geometry_membership_is_serialization_only(
    migrated_session: AsyncSession,
) -> None:
    hidden_route_id = await _insert_feature(
        migrated_session,
        label="admin-map-hidden-route",
        kind="route",
        publication_state="suppressed",
        lon=None,
        lat=None,
        geom_wkt=(
            f"LINESTRING({_TEST_LON - 0.001} {_TEST_LAT}, "
            f"{_TEST_LON + 0.001} {_TEST_LAT})"
        ),
    )
    # coord는 bbox 안이고 geom MBR도 bbox와 겹치지만 실제 선은 bbox 바깥이다.
    # route/area가 coord arm으로 우회하거나 MBR만 검사하면 잘못 포함된다.
    await _insert_feature(
        migrated_session,
        label="admin-map-hidden-false-positive",
        kind="route",
        publication_state="suppressed",
        lon=_TEST_LON,
        lat=_TEST_LAT,
        geom_wkt=(
            f"LINESTRING({_TEST_LON - 0.001} {_BBOX['min_lat'] - 0.001}, "
            f"{_TEST_LON + 0.001} {_BBOX['min_lat'] - 0.001}, "
            f"{_TEST_LON + 0.001} {_TEST_LAT + 0.001})"
        ),
    )
    await migrated_session.flush()

    light = await admin_feature_repo.admin_features_in_bbox(
        migrated_session,
        **_BBOX,
        lifecycle_states=["active"],
        publication_states=["suppressed"],
        include_geometry=False,
    )
    geometry = await admin_feature_repo.admin_features_in_bbox(
        migrated_session,
        **_BBOX,
        lifecycle_states=["active"],
        publication_states=["suppressed"],
        include_geometry=True,
    )

    assert [str(row["feature_id"]) for row in light] == [hidden_route_id]
    assert [str(row["feature_id"]) for row in geometry] == [hidden_route_id]
    assert light[0]["geometry"] is None
    # T-VN-35: subtype 컬럼 타입이 MultiLineString이라 단일 선분도 Multi로 승격된다.
    assert geometry[0]["geometry"]["type"] in {"LineString", "MultiLineString"}
    assert _BBOX["min_lon"] <= light[0]["lon"] <= _BBOX["max_lon"]
    assert _BBOX["min_lat"] <= light[0]["lat"] <= _BBOX["max_lat"]

    clusters = await admin_feature_repo.cluster_admin_features_in_bbox(
        migrated_session,
        **_BBOX,
        cluster_unit="sido",
        lifecycle_states=["active"],
        publication_states=["suppressed"],
    )
    assert len(clusters) == 1
    assert clusters[0]["feature_count"] == 1
    marker = clusters[0]["singleton"]
    assert marker["feature_uuid"] == hidden_route_id
    assert marker["kind"] == "route"
    assert marker["lon"] == pytest.approx(light[0]["lon"])
    assert marker["lat"] == pytest.approx(light[0]["lat"])
    assert "geometry" not in marker


async def test_admin_area_singleton_uses_clipped_point(migrated_session: AsyncSession) -> None:
    area_id = await _insert_feature(
        migrated_session,
        label="admin-single-area",
        kind="area",
        lon=None,
        lat=None,
        geom_wkt="POLYGON((126 37,127 37,127 38,126 38,126 37))",
    )
    async with migrated_session.begin_nested(), as_api_runtime(migrated_session):
        (cluster,) = await admin_feature_repo.cluster_admin_features_in_bbox(
            migrated_session,
            min_lon=_BBOX["min_lon"],
            min_lat=_BBOX["min_lat"],
            max_lon=_BBOX["max_lon"],
            max_lat=_BBOX["max_lat"],
            cluster_unit="sigungu",
            kinds=["area"],
        )
    marker = cluster["singleton"]
    assert marker["feature_uuid"] == area_id
    assert marker["kind"] == "area"
    assert _BBOX["min_lon"] <= marker["lon"] <= _BBOX["max_lon"]
    assert _BBOX["min_lat"] <= marker["lat"] <= _BBOX["max_lat"]
    assert "geometry" not in marker


async def test_admin_price_card_and_map_summary_include_nonpublic_feature(
    migrated_session: AsyncSession,
) -> None:
    current = datetime.now(UTC)
    feature_id = await _insert_feature(
        migrated_session,
        label="admin-hidden-price",
        publication_state="suppressed",
        kind="price",
    )
    opinet_value = PriceValue(
        feature_id=feature_id,
        provider="kor-travel-transport",
        price_domain=PriceDomain.OPINET_GAS_STATION,
        product_key="gasoline",
        product_name="휘발유",
        source_product_key="B027",
        source_product_name="휘발유",
        observed_at=current,
        value_number=Decimal("1789"),
        unit="KRW/L",
        normalization_version="test-v1",
        payload={},
        collected_at=current,
        source_record_key=None,
    )
    krex_value = PriceValue(
        feature_id=feature_id,
        provider="kor-travel-transport",
        price_domain=PriceDomain.REST_AREA_FUEL,
        product_key="gasoline",
        product_name="휘발유",
        source_product_key="B027",
        source_product_name="휘발유",
        observed_at=current,
        value_number=Decimal("1799"),
        unit="KRW/L",
        normalization_version="test-v1",
        payload={},
        collected_at=current,
        source_record_key=None,
    )
    await price_repo.load_price_values(
        migrated_session,
        [opinet_value],
        provider_dataset_id=await _current_dataset_id(
            migrated_session,
            provider="kor-travel-transport",
            dataset_key="transport_fuel_prices",
        ),
        source_record=_response_record(
            provider="kor-travel-transport",
            dataset_key="transport_fuel_prices",
            source_entity_type="price_response",
            raw_data={"feature_id": feature_id, "value": "1789"},
            fetched_at=current,
        ),
    )
    await price_repo.load_price_values(
        migrated_session,
        [krex_value],
        provider_dataset_id=await _current_dataset_id(
            migrated_session,
            provider="kor-travel-transport",
            dataset_key="transport_rest_area_fuel_prices",
        ),
        source_record=_response_record(
            provider="kor-travel-transport",
            dataset_key="transport_rest_area_fuel_prices",
            source_entity_type="price_response",
            raw_data={"feature_id": feature_id, "value": "1799"},
            fetched_at=current,
        ),
    )
    await migrated_session.flush()

    card = await price_repo.build_price_card(
        migrated_session,
        feature_id=feature_id,
    )
    map_rows = await admin_feature_repo.admin_features_in_bbox(
        migrated_session,
        **_BBOX,
        lifecycle_states=["active"],
        publication_states=["suppressed"],
        kinds=["price"],
    )

    expected = {
        ("kor-travel-transport", "rest_area_fuel", "gasoline", Decimal("1799")),
        (
            "kor-travel-transport",
            "opinet_gas_station",
            "gasoline",
            Decimal("1789"),
        ),
    }
    assert {
        (point.provider, point.price_domain, point.product_key, point.value_number)
        for point in card.current
    } == expected
    assert {
        (
            point["provider"],
            point["price_domain"],
            point["product_key"],
            point["value_number"],
        )
        for point in map_rows[0]["price_summary"]
    } == expected
