"""``test_geocoding`` — kor-travel-geo REST API v2 연동 (kortravelmap.geocoding).

kor-travel-geo를 import하지 않고:
- 순수 변환 함수(``reverse_response_to_address``/``geocode_response_to_coordinate``)는
  REST v2 응답 shape(``CandidateV2``/``AddressV2``/``RegionV2``/``PointV2``)를 만족하는
  fake dataclass로 검증.
- ``KorTravelGeoRestClient`` + 콜러블 팩토리는 ``httpx.MockTransport``로 실 HTTP 경로
  (``POST /v2/*`` JSON body + 응답 파싱 + 변환)를 서버 없이 검증.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from kortravelmap.core.exceptions import GeoRequestError
from kortravelmap.dto import Address, Coordinate
from kortravelmap.geocoding import (
    ADDRESS_CODE_MIN_CONFIDENCE,
    ADDRESS_PIN_MIN_CONFIDENCE,
    GeoCallStats,
    KorTravelGeoRestClient,
    cached_address_resolver,
    cached_reverse_geocoder,
    geocode_response_to_address,
    geocode_response_to_coordinate,
    kor_travel_geo_address_geocoder,
    kor_travel_geo_address_resolver,
    kor_travel_geo_reverse_geocoder,
    resolve_regions_within_radius,
    resolve_sigungu_by_radius,
    reverse_response_to_address,
)

pytestmark = pytest.mark.unit


def _geo_client(http: httpx.AsyncClient, **kwargs: Any) -> KorTravelGeoRestClient:
    """mock transport 테스트용 client — 실 geo를 때리지 않으므로 결선 검증을 opt-out한다."""
    return KorTravelGeoRestClient(http, require_auth=False, **kwargs)

# -- kor-travel-geo REST v2 응답 fake (structural Protocol 만족) -------------------


@dataclass(frozen=True)
class _Point:
    lon: float
    lat: float


@dataclass(frozen=True)
class _AddrV2:
    full: str = ""
    road_address: str | None = None
    parcel_address: str | None = None
    postal_code: str | None = None
    legal_dong_code: str | None = None
    admin_dong_code: str | None = None
    road_name: str | None = None
    road_name_code: str | None = None


@dataclass(frozen=True)
class _RegionV2:
    sig_cd: str | None = None
    bjd_cd: str | None = None
    sido: str | None = None
    sigungu: str | None = None
    eup_myeon_dong: str | None = None
    legal_dong: str | None = None
    admin_dong: str | None = None


@dataclass(frozen=True)
class _CandV2:
    confidence: float = 0.0
    match_kind: str = ""
    address: _AddrV2 | None = None
    point: _Point | None = None
    distance_m: float | None = None
    region: _RegionV2 | None = None


@dataclass(frozen=True)
class _RevResp:
    status: str = "OK"
    candidates: tuple[_CandV2, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class _GeoResp:
    status: str = "OK"
    candidates: tuple[_CandV2, ...] = field(default_factory=tuple)


_FULL_ADDR_ROAD = _AddrV2(
    full="서울특별시 영등포구 여의공원로 120",
    road_address="서울특별시 영등포구 여의공원로 120",
    postal_code="07237",
    legal_dong_code="1156010100",
    admin_dong_code="1156051000",
    road_name="여의공원로",
    road_name_code="115603122001",
)
_FULL_ADDR_PARCEL = _AddrV2(
    full="서울특별시 영등포구 여의도동 8",
    parcel_address="서울특별시 영등포구 여의도동 8",
    postal_code="07237",
    legal_dong_code="1156010100",
    admin_dong_code="1156051000",
)
_FULL_REGION = _RegionV2(
    sig_cd="11560",
    bjd_cd="1156010100",
    sido="서울특별시",
    sigungu="영등포구",
    eup_myeon_dong="여의도동",
    legal_dong="여의도동",
    admin_dong="여의동",
)


# -- reverse_response_to_address ----------------------------------------------


def test_reverse_full_mapping() -> None:
    resp = _RevResp(
        candidates=(
            _CandV2(
                confidence=0.66,
                match_kind="road",
                address=_FULL_ADDR_ROAD,
                point=_Point(126.978, 37.567),
                distance_m=5.0,
                region=_FULL_REGION,
            ),
            _CandV2(
                confidence=0.66,
                match_kind="parcel",
                address=_FULL_ADDR_PARCEL,
                point=_Point(126.978, 37.567),
                distance_m=6.0,
                region=_FULL_REGION,
            ),
        ),
    )
    addr = reverse_response_to_address(resp)
    assert addr is not None
    assert addr.bjd_code == "1156010100"
    assert addr.sigungu_code == "11560"
    assert addr.sido_code == "11"
    assert addr.admin_dong_code == "1156051000"
    assert addr.road == "서울특별시 영등포구 여의공원로 120"
    assert addr.legal == "서울특별시 영등포구 여의도동 8"
    assert addr.admin == "여의동"
    assert addr.zipcode == "07237"
    assert addr.sido_name == "서울특별시"
    assert addr.sigungu_name == "영등포구"
    assert addr.road_name_code == "115603122001"


def test_reverse_derives_codes_from_bjd() -> None:
    resp = _RevResp(
        candidates=(
            _CandV2(
                match_kind="parcel",
                address=_AddrV2(full="x", legal_dong_code="4117310200"),
            ),
        ),
    )
    addr = reverse_response_to_address(resp)
    assert addr is not None
    assert addr.bjd_code == "4117310200"
    assert addr.sigungu_code == "41173"
    assert addr.sido_code == "41"


def test_reverse_bjd_falls_back_to_region() -> None:
    # address.legal_dong_code가 없으면 region.bjd_cd로 채움.
    resp = _RevResp(
        candidates=(
            _CandV2(
                match_kind="parcel",
                address=_AddrV2(full="x"),
                region=_RegionV2(bjd_cd="1156010100"),
            ),
        ),
    )
    addr = reverse_response_to_address(resp)
    assert addr is not None
    assert addr.bjd_code == "1156010100"


def test_reverse_sig_cd_fallback_when_bjd_missing() -> None:
    """kor-travel-geo v2 ``RegionV2.sig_cd``를 bjd 없는 응답에서도 보존한다."""
    resp = _RevResp(
        candidates=(
            _CandV2(
                match_kind="region",
                address=_AddrV2(full="서울특별시 영등포구"),
                region=_RegionV2(
                    sig_cd="11560",
                    sido="서울특별시",
                    sigungu="영등포구",
                    eup_myeon_dong="여의도동",
                ),
            ),
        ),
    )
    addr = reverse_response_to_address(resp)
    assert addr is not None
    assert addr.bjd_code is None
    assert addr.sigungu_code == "11560"
    assert addr.sido_code == "11"
    assert addr.admin == "여의도동"
    assert addr.sido_name == "서울특별시"
    assert addr.sigungu_name == "영등포구"


def test_reverse_road_falls_back_to_full() -> None:
    # road match candidate가 없으면 대표 candidate의 road_address(없으면 full)로 road 채움.
    resp = _RevResp(
        candidates=(
            _CandV2(
                match_kind="parcel",
                address=_AddrV2(
                    full="서울특별시 영등포구 여의도동 8",
                    parcel_address="서울특별시 영등포구 여의도동 8",
                ),
                distance_m=3.0,
            ),
        ),
    )
    addr = reverse_response_to_address(resp)
    assert addr is not None
    assert addr.legal == "서울특별시 영등포구 여의도동 8"
    assert addr.road == "서울특별시 영등포구 여의도동 8"  # full fallback


def test_reverse_picks_closest_as_primary() -> None:
    resp = _RevResp(
        candidates=(
            _CandV2(
                match_kind="parcel",
                address=_AddrV2(full="가까움", legal_dong_code="1111010100"),
                distance_m=3.0,
            ),
            _CandV2(
                match_kind="parcel",
                address=_AddrV2(full="멈", legal_dong_code="1156010100"),
                distance_m=50.0,
            ),
        ),
    )
    addr = reverse_response_to_address(resp)
    assert addr is not None
    assert addr.bjd_code == "1111010100"  # 최근접 항목이 대표


def test_reverse_road_parcel_text_split() -> None:
    # road candidate → road, parcel candidate → legal 로 분리 채움.
    resp = _RevResp(
        candidates=(
            _CandV2(
                match_kind="road",
                address=_AddrV2(
                    full="서울특별시 영등포구 여의공원로 120",
                    road_address="서울특별시 영등포구 여의공원로 120",
                    legal_dong_code="1156010100",
                ),
                distance_m=5.0,
            ),
            _CandV2(
                match_kind="parcel",
                address=_AddrV2(
                    full="서울특별시 영등포구 여의도동 8",
                    parcel_address="서울특별시 영등포구 여의도동 8",
                    legal_dong_code="1156010100",
                ),
                distance_m=6.0,
            ),
        ),
    )
    addr = reverse_response_to_address(resp)
    assert addr is not None
    assert addr.road == "서울특별시 영등포구 여의공원로 120"
    assert addr.legal == "서울특별시 영등포구 여의도동 8"


def test_reverse_max_distance_filters_out() -> None:
    resp = _RevResp(
        candidates=(
            _CandV2(
                match_kind="parcel",
                address=_FULL_ADDR_PARCEL,
                distance_m=500.0,
            ),
        ),
    )
    assert reverse_response_to_address(resp, max_distance_m=100.0) is None


def test_reverse_non_ok_status_is_none() -> None:
    resp = _RevResp(
        status="NOT_FOUND",
        candidates=(_CandV2(match_kind="parcel", address=_AddrV2(full="x")),),
    )
    assert reverse_response_to_address(resp) is None


def test_reverse_empty_candidates_is_none() -> None:
    assert reverse_response_to_address(_RevResp()) is None


def test_reverse_invalid_codes_dropped_not_raised() -> None:
    resp = _RevResp(
        candidates=(
            _CandV2(
                match_kind="parcel",
                address=_AddrV2(
                    full="x",
                    legal_dong_code="짧음",
                    admin_dong_code="999",
                    postal_code="123",
                ),
            ),
        ),
    )
    addr = reverse_response_to_address(resp)
    assert addr is not None
    assert addr.bjd_code is None
    assert addr.sigungu_code is None
    assert addr.sido_code is None
    assert addr.zipcode is None  # 5자리 아님 → drop
    assert addr.admin_dong_code is None  # 10자리 아님 → drop


def test_reverse_bjd_value_error_is_caught() -> None:
    """``normalize_bjd_code``는 비-10자리 입력에 ValueError raise — 이 raise가
    ``reverse_response_to_address``까지 새지 않도록 보장(graceful drop)."""
    resp = _RevResp(
        candidates=(
            _CandV2(
                match_kind="parcel",
                # 숫자지만 비-10자리 — normalize_bjd_code가 ValueError raise.
                address=_AddrV2(full="x", legal_dong_code="1234"),
            ),
        ),
    )
    addr = reverse_response_to_address(resp)
    assert addr is not None
    assert addr.bjd_code is None
    assert addr.sigungu_code is None
    assert addr.sido_code is None


def test_reverse_zipcode_five_digit_filter() -> None:
    resp = _RevResp(
        candidates=(
            _CandV2(
                match_kind="parcel",
                address=_AddrV2(full="x", postal_code="04520"),
                distance_m=1.0,
            ),
        ),
    )
    addr = reverse_response_to_address(resp)
    assert addr is not None
    assert addr.zipcode == "04520"


@pytest.mark.parametrize("bad_status", ["NOT_FOUND", "ERROR"])
def test_reverse_handles_all_non_ok(bad_status: str) -> None:
    resp = _RevResp(
        status=bad_status,
        candidates=(_CandV2(match_kind="parcel", address=_AddrV2(full="x")),),
    )
    assert reverse_response_to_address(resp) is None


# -- geocode_response_to_coordinate -------------------------------------------


def test_geocode_point_to_coordinate() -> None:
    resp = _GeoResp(
        candidates=(
            _CandV2(
                confidence=0.9,
                match_kind="road",
                point=_Point(lon=127.05, lat=37.55),
            ),
        ),
    )
    coord = geocode_response_to_coordinate(resp)
    assert coord is not None
    assert coord.lon == Decimal("127.05")
    assert coord.lat == Decimal("37.55")


def test_geocode_response_to_address_uses_structured_legal_dong_code() -> None:
    resp = _GeoResp(
        candidates=(
            _CandV2(
                confidence=0.92,
                match_kind="road",
                address=_FULL_ADDR_ROAD,
                region=_FULL_REGION,
            ),
        )
    )

    address = geocode_response_to_address(resp, min_confidence=0.8)

    assert address is not None
    assert address.road == "서울특별시 영등포구 여의공원로 120"
    assert address.bjd_code == "1156010100"
    assert address.sigungu_code == "11560"
    assert address.sido_code == "11"


def test_geocode_response_to_address_filters_low_confidence() -> None:
    resp = _GeoResp(
        candidates=(
            _CandV2(
                confidence=0.3,
                match_kind="road",
                address=_FULL_ADDR_ROAD,
                region=_FULL_REGION,
            ),
        )
    )

    assert geocode_response_to_address(resp, min_confidence=0.8) is None


def test_geocode_picks_max_confidence() -> None:
    resp = _GeoResp(
        candidates=(
            _CandV2(confidence=0.4, match_kind="road", point=_Point(1.0, 1.0)),
            _CandV2(confidence=0.95, match_kind="road", point=_Point(127.0, 37.0)),
        ),
    )
    coord = geocode_response_to_coordinate(resp)
    assert coord is not None
    assert coord.lon == Decimal("127.0")
    assert coord.lat == Decimal("37.0")


def test_geocode_min_confidence_filters_out() -> None:
    resp = _GeoResp(
        candidates=(
            _CandV2(confidence=0.4, match_kind="road", point=_Point(127.0, 37.0)),
        ),
    )
    assert geocode_response_to_coordinate(resp, min_confidence=0.8) is None


def test_geocode_non_ok_is_none() -> None:
    resp = _GeoResp(
        status="ERROR",
        candidates=(_CandV2(confidence=0.9, point=_Point(1.0, 2.0)),),
    )
    assert geocode_response_to_coordinate(resp) is None


def test_geocode_no_candidates_is_none() -> None:
    assert geocode_response_to_coordinate(_GeoResp(status="OK")) is None


def test_geocode_no_point_is_none() -> None:
    resp = _GeoResp(candidates=(_CandV2(confidence=0.9, match_kind="road"),))
    assert geocode_response_to_coordinate(resp) is None


# -- KorTravelGeoRestClient + 콜러블 팩토리 (httpx.MockTransport) -----------------


def _mock_client(handler: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url="http://kor-travel-geo.test",
        transport=httpx.MockTransport(handler),  # type: ignore[arg-type]
    )


def _body(request: httpx.Request) -> dict[str, Any]:
    parsed: dict[str, Any] = json.loads(request.content.decode())
    return parsed


def test_rest_reverse_geocoder_hits_endpoint() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(_body(request))
        assert request.method == "POST"
        assert request.url.path == "/v2/reverse"
        return httpx.Response(
            200,
            json={
                "status": "OK",
                "candidates": [
                    {
                        "confidence": 0.66,
                        "match_kind": "parcel",
                        "address": {
                            "full": "서울특별시 영등포구 여의도동 8",
                            "parcel_address": "서울특별시 영등포구 여의도동 8",
                            "postal_code": "07237",
                            "legal_dong_code": "1156010100",
                        },
                        "point": {"lon": 126.924, "lat": 37.526},
                        "distance_m": 5.0,
                        "region": {"sig_cd": "11560", "bjd_cd": "1156010100"},
                    }
                ],
            },
        )

    async def _run() -> None:
        async with _mock_client(handler) as http:
            reverse = kor_travel_geo_reverse_geocoder(
                _geo_client(http), radius_m=100
            )
            addr = await reverse(
                Coordinate(lon=Decimal("126.924"), lat=Decimal("37.526"))
            )
            assert addr is not None
            assert addr.bjd_code == "1156010100"
            assert addr.sigungu_code == "11560"
            assert addr.zipcode == "07237"

    asyncio.run(_run())
    body = seen[0]
    assert body["lon"] == 126.924
    assert body["lat"] == 37.526
    assert body["radius_m"] == 100
    assert body["include_region"] is True
    assert body["include_zipcode"] is True


def test_rest_reverse_geocoder_accepts_lon_lat_point_aliases() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v2/reverse"
        return httpx.Response(
            200,
            json={
                "status": "OK",
                "candidates": [
                    {
                        "confidence": 0.9,
                        "match_kind": "parcel",
                        "address": {
                            "full": "서울특별시 중구 세종대로 110",
                            "parcel_address": "서울특별시 중구 태평로1가 31",
                            "legal_dong_code": "1114010300",
                        },
                        "point": {"lon": 126.9777, "lat": 37.5662},
                        "region": {"sig_cd": "11140", "bjd_cd": "1114010300"},
                    }
                ],
            },
        )

    async def _run() -> None:
        async with _mock_client(handler) as http:
            reverse = kor_travel_geo_reverse_geocoder(_geo_client(http))
            addr = await reverse(
                Coordinate(lon=Decimal("126.9777"), lat=Decimal("37.5662"))
            )
            assert addr is not None
            assert addr.bjd_code == "1114010300"

    asyncio.run(_run())


def test_rest_address_geocoder_hits_endpoint() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(_body(request))
        assert request.method == "POST"
        assert request.url.path == "/v2/geocode"
        return httpx.Response(
            200,
            json={
                "status": "OK",
                "candidates": [
                    {
                        "confidence": 0.9,
                        "match_kind": "road",
                        "point": {"lon": 127.1, "lat": 37.4},
                    }
                ],
            },
        )

    async def _run() -> None:
        async with _mock_client(handler) as http:
            geocode = kor_travel_geo_address_geocoder(_geo_client(http))
            coord = await geocode(
                Address(
                    road="서울특별시 영등포구 여의공원로 120", bjd_code="1156010100"
                )
            )
            assert coord is not None
            assert coord.lon == Decimal("127.1")
            assert coord.lat == Decimal("37.4")

    asyncio.run(_run())
    body = seen[0]
    assert body["road_address"] == "서울특별시 영등포구 여의공원로 120"
    assert "jibun_address" not in body
    assert body["fallback"] == "none"


def test_rest_address_geocoder_accepts_lon_lat_point_aliases() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v2/geocode"

        return httpx.Response(
            200,
            json={
                "status": "OK",
                "candidates": [
                    {
                        "confidence": 0.9,
                        "match_kind": "road",
                        "point": {"lon": 127.1, "lat": 37.4},
                    }
                ],
            },
        )

    async def _run() -> None:
        async with _mock_client(handler) as http:
            geocode = kor_travel_geo_address_geocoder(_geo_client(http))
            coord = await geocode(Address(road="서울특별시 영등포구 여의공원로 120"))
            assert coord == Coordinate(lon=Decimal("127.1"), lat=Decimal("37.4"))

    asyncio.run(_run())


def test_rest_address_geocoder_accepts_legacy_xy_point() -> None:
    """pre-ADR-062 ``point.x/y`` 응답도 REST 파서 fallback으로 계속 읽는다."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": "OK",
                "candidates": [
                    {
                        "confidence": 0.9,
                        "match_kind": "road",
                        "point": {"x": 127.1, "y": 37.4},
                    }
                ],
            },
        )

    async def _run() -> None:
        async with _mock_client(handler) as http:
            geocode = kor_travel_geo_address_geocoder(_geo_client(http))
            coord = await geocode(Address(road="서울특별시 영등포구 여의공원로 120"))
            assert coord is not None
            assert coord.lon == Decimal("127.1")
            assert coord.lat == Decimal("37.4")

    asyncio.run(_run())


def test_rest_address_geocoder_uses_parcel_when_no_road() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(_body(request))
        return httpx.Response(
            200,
            json={
                "status": "OK",
                "candidates": [
                    {
                        "confidence": 0.9,
                        "match_kind": "parcel",
                        "point": {"lon": 127.0, "lat": 37.0},
                    }
                ],
            },
        )

    async def _run() -> None:
        async with _mock_client(handler) as http:
            geocode = kor_travel_geo_address_geocoder(_geo_client(http))
            coord = await geocode(Address(legal="서울특별시 영등포구 여의도동 8"))
            assert coord is not None

    asyncio.run(_run())
    body = seen[0]
    assert body["jibun_address"] == "서울특별시 영등포구 여의도동 8"
    assert "road_address" not in body


def test_address_geocoder_returns_none_without_query() -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("주소가 없으면 HTTP 호출하지 않아야 함")

    async def _run() -> None:
        async with _mock_client(handler) as http:
            geocode = kor_travel_geo_address_geocoder(_geo_client(http))
            assert await geocode(Address()) is None

    asyncio.run(_run())


def test_rest_geocoder_returns_none_on_not_found() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "NOT_FOUND", "candidates": []})

    async def _run() -> None:
        async with _mock_client(handler) as http:
            client = _geo_client(http)
            reverse = kor_travel_geo_reverse_geocoder(client)
            geocode = kor_travel_geo_address_geocoder(client)
            rev = await reverse(
                Coordinate(lon=Decimal("127"), lat=Decimal("37"))
            )
            geo = await geocode(Address(road="아무 도로 1"))
            assert rev is None
            assert geo is None

    asyncio.run(_run())


# -- KorTravelGeoRestClient 세부 동작 (wire-level 회귀) ---------------------------
#
# base_path/JSON body/예외 전파 등 client 내부 동작은 통합 e2e만으로는 회귀
# 검출이 어렵다 — httpx.MockTransport로 wire-level 동작을 고정한다.


def test_rest_client_base_path_trailing_slash_stripped() -> None:
    """base_path="/v2/" (끝 슬래시) → 내부에서 정규화 후 "/v2/...". 슬래시 중복 없음."""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={"status": "OK", "candidates": []})

    async def _run() -> None:
        async with _mock_client(handler) as http:
            client = _geo_client(http, base_path="/v2/")
            await client.reverse(127.0, 37.0)
            await client.geocode("서울특별시 중구 세종대로 110")

    asyncio.run(_run())
    assert seen == ["/v2/reverse", "/v2/geocode"]


def test_rest_client_custom_base_path() -> None:
    """base_path를 "/api/v2"로 — 운영 reverse proxy 경로 prefix 시나리오."""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={"status": "OK", "candidates": []})

    async def _run() -> None:
        async with _mock_client(handler) as http:
            client = _geo_client(http, base_path="/api/v2")
            await client.reverse(127.0, 37.0)

    asyncio.run(_run())
    assert seen == ["/api/v2/reverse"]


def test_rest_client_uses_public_api_header_without_query_or_admin_roles() -> None:
    seen: list[tuple[str, str, str, bool, bool, bool]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            (
                request.url.path,
                request.url.query.decode(),
                request.headers["X-KTG-API-Key"],
                "X-KTG-Actor" in request.headers,
                "X-KTG-Roles" in request.headers,
                "X-KTG-Admin-Proxy-Secret" in request.headers,
            )
        )
        if request.url.path.endswith("/regions/within-radius"):
            return httpx.Response(
                200,
                json={
                    "center": {"lon": 126.978, "lat": 37.5665},
                    "radius_km": 3.0,
                    "sigungu": [],
                    "emd": [],
                },
            )
        return httpx.Response(200, json={"status": "OK", "candidates": []})

    async def _run() -> None:
        async with _mock_client(handler) as http:
            client = KorTravelGeoRestClient(
                http,
                api_key=SecretStr(" geo-public-key "),
            )
            await client.reverse(127.0, 37.0)
            await client.geocode("서울특별시 중구 세종대로 110")
            await client.regions_within_radius(lon=126.978, lat=37.5665)

    asyncio.run(_run())
    assert seen == [
        (
            "/v2/reverse",
            "",
            "geo-public-key",
            False,
            False,
            False,
        ),
        (
            "/v2/geocode",
            "",
            "geo-public-key",
            False,
            False,
            False,
        ),
        (
            "/v2/regions/within-radius",
            "",
            "geo-public-key",
            False,
            False,
            False,
        ),
    ]


def test_rest_client_reverse_radius_m_none_omits_key() -> None:
    """radius_m=None (기본) → JSON body에서 키 자체 누락 — upstream 기본값 따름."""
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(_body(request))
        return httpx.Response(200, json={"status": "OK", "candidates": []})

    async def _run() -> None:
        async with _mock_client(handler) as http:
            client = _geo_client(http)
            await client.reverse(127.0, 37.0)  # radius_m 미지정.

    asyncio.run(_run())
    assert "radius_m" not in seen[0]


def test_rest_client_reverse_include_flags_default_true() -> None:
    """include_region/include_zipcode 기본 True가 JSON body bool로 직렬화."""
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(_body(request))
        return httpx.Response(200, json={"status": "OK", "candidates": []})

    async def _run() -> None:
        async with _mock_client(handler) as http:
            client = _geo_client(http)
            await client.reverse(127.0, 37.0)

    asyncio.run(_run())
    body = seen[0]
    assert body["include_region"] is True
    assert body["include_zipcode"] is True


def test_rest_client_reverse_include_flags_false() -> None:
    """include_region/include_zipcode=False가 JSON body에 그대로 반영."""
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(_body(request))
        return httpx.Response(200, json={"status": "OK", "candidates": []})

    async def _run() -> None:
        async with _mock_client(handler) as http:
            client = _geo_client(http)
            await client.reverse(
                127.0, 37.0, include_region=False, include_zipcode=False
            )

    asyncio.run(_run())
    body = seen[0]
    assert body["include_region"] is False
    assert body["include_zipcode"] is False


@pytest.mark.parametrize(
    ("type_", "key"),
    [("road", "road_address"), ("parcel", "jibun_address")],
)
def test_rest_client_geocode_type_selects_body_key(type_: str, key: str) -> None:
    """type_="road" → road_address, type_="parcel" → jibun_address 필드로 보냄."""
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(_body(request))
        return httpx.Response(
            200,
            json={
                "status": "OK",
                "candidates": [{"confidence": 1.0, "point": {"lon": 1, "lat": 1}}],
            },
        )

    async def _run() -> None:
        async with _mock_client(handler) as http:
            client = _geo_client(http)
            await client.geocode("addr", type_=type_)  # type: ignore[arg-type]

    asyncio.run(_run())
    assert seen[0][key] == "addr"


@pytest.mark.parametrize("fallback", ["none", "api"])
def test_rest_client_geocode_fallback_passes_through(fallback: str) -> None:
    """fallback 인자가 JSON body `fallback`로 그대로 전달."""
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(_body(request))
        return httpx.Response(
            200,
            json={
                "status": "OK",
                "candidates": [{"confidence": 1.0, "point": {"lon": 1, "lat": 1}}],
            },
        )

    async def _run() -> None:
        async with _mock_client(handler) as http:
            client = _geo_client(http)
            await client.geocode("addr", fallback=fallback)  # type: ignore[arg-type]

    asyncio.run(_run())
    assert seen[0]["fallback"] == fallback


def test_rest_client_reverse_raises_on_http_500() -> None:
    """upstream 500 → GeoRequestError 전파 (비밀 제거된 raise_for_status)."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"detail": "upstream broken"})

    async def _run() -> None:
        async with _mock_client(handler) as http:
            client = _geo_client(http)
            with pytest.raises(GeoRequestError):
                await client.reverse(127.0, 37.0)

    asyncio.run(_run())


def test_rest_client_geocode_raises_on_http_502() -> None:
    """upstream 502 (bad gateway) → 전파."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502)

    async def _run() -> None:
        async with _mock_client(handler) as http:
            client = _geo_client(http)
            with pytest.raises(GeoRequestError):
                await client.geocode("addr")

    asyncio.run(_run())


def test_rest_client_regions_within_radius_hits_endpoint() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(_body(request))
        assert request.method == "POST"
        assert request.url.path == "/v2/regions/within-radius"
        return httpx.Response(
            200,
            json={
                "center": {"lon": 126.978, "lat": 37.5665},
                "radius_km": 3.0,
                "sigungu": [
                    {"code": "11110", "name": "종로구", "relation": "contains"},
                    {"code": "11140", "name": "중구", "relation": "overlaps"},
                ],
                "emd": [
                    {"code": "11110119", "name": "세종로", "relation": "contains"}
                ],
            },
        )

    async def _run() -> None:
        async with _mock_client(handler) as http:
            client = _geo_client(http)
            response = await client.regions_within_radius(
                lon=126.978,
                lat=37.5665,
                radius_km=3.0,
                levels=("sigungu", "emd"),
            )
            assert response.center.lon == 126.978
            assert response.center.lat == 37.5665
            assert response.radius_km == 3.0
            assert [item.code for item in response.sigungu] == ["11110", "11140"]
            assert response.sigungu[0].relation == "contains"
            assert response.sigungu[1].relation == "overlaps"
            assert response.emd[0].code == "11110119"
            assert response.sido == ()

    asyncio.run(_run())
    assert seen == [
        {
            "lon": 126.978,
            "lat": 37.5665,
            "radius_km": 3.0,
            "levels": ["sigungu", "emd"],
        }
    ]


def test_rest_client_regions_within_radius_default_levels() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(_body(request))
        return httpx.Response(
            200,
            json={
                "center": {"lon": 126.978, "lat": 37.5665},
                "radius_km": 3.0,
            },
        )

    async def _run() -> None:
        async with _mock_client(handler) as http:
            await _geo_client(http).regions_within_radius(
                lon=126.978,
                lat=37.5665,
            )

    asyncio.run(_run())
    assert seen[0]["levels"] == ["sigungu", "emd"]


def test_rest_client_regions_within_radius_center_xy_fallback_and_malformed_items() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "center": {"x": 126.978, "y": 37.5665},
                "radius_km": "3.0",
                "sigungu": [
                    {"code": "11110", "name": "종로구", "relation": "contains"},
                    {"code": "", "name": "무효", "relation": "contains"},
                    {"code": "11140", "name": "중구", "relation": "intersects"},
                    "not-object",
                ],
            },
        )

    async def _run() -> None:
        async with _mock_client(handler) as http:
            response = await _geo_client(http).regions_within_radius(
                lon=126.978,
                lat=37.5665,
                radius_km=3.0,
                levels=("sigungu",),
            )
            assert response.center.lon == 126.978
            assert response.center.lat == 37.5665
            assert [item.code for item in response.sigungu] == ["11110"]

    asyncio.run(_run())


@pytest.mark.parametrize(
    "payload",
    [
        {"radius_km": 3.0, "sigungu": []},
        {"center": {"lon": "bad", "lat": 37.5}, "radius_km": 3.0},
        {"center": {"lon": 126.9, "lat": 37.5}, "radius_km": 0},
    ],
)
def test_rest_client_regions_within_radius_invalid_response_raises(
    payload: dict[str, Any],
) -> None:
    from kortravelmap.core.exceptions import GeoRequestError

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    async def _run() -> None:
        async with _mock_client(handler) as http:
            with pytest.raises(GeoRequestError, match="응답 계약 오류") as caught:
                await _geo_client(http).regions_within_radius(
                    lon=126.978,
                    lat=37.5665,
                )
            # 계약 오류는 다시 보내도 같다 — geo 불가가 아니다.
            assert not caught.value.upstream_unavailable

    asyncio.run(_run())


def test_rest_client_regions_within_radius_raises_on_http_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"detail": "maintenance"})

    async def _run() -> None:
        async with _mock_client(handler) as http:
            with pytest.raises(GeoRequestError):
                await _geo_client(http).regions_within_radius(
                    lon=126.978,
                    lat=37.5665,
                )

    asyncio.run(_run())


def test_resolve_sigungu_by_radius_requests_sigungu_only() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(_body(request))
        return httpx.Response(
            200,
            json={
                "center": {"lon": 126.978, "lat": 37.5665},
                "radius_km": 3.0,
                "sigungu": [
                    {"code": "11110", "name": "종로구", "relation": "contains"},
                    {"code": "11140", "name": "중구", "relation": "overlaps"},
                ],
            },
        )

    async def _run() -> None:
        async with _mock_client(handler) as http:
            codes = await resolve_sigungu_by_radius(
                _geo_client(http),
                lon=126.978,
                lat=37.5665,
                radius_km=3.0,
            )
            assert codes == ("11110", "11140")

    asyncio.run(_run())
    assert seen[0]["levels"] == ["sigungu"]


def test_resolve_regions_within_radius_passthrough() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(_body(request))
        return httpx.Response(
            200,
            json={
                "center": {"lon": 126.978, "lat": 37.5665},
                "radius_km": 5.0,
                "sido": [
                    {"code": "11", "name": "서울특별시", "relation": "contains"}
                ],
            },
        )

    async def _run() -> None:
        async with _mock_client(handler) as http:
            response = await resolve_regions_within_radius(
                _geo_client(http),
                lon=126.978,
                lat=37.5665,
                radius_km=5.0,
                levels=("sido",),
            )
            assert response.sido[0].code == "11"

    asyncio.run(_run())
    assert seen[0]["levels"] == ["sido"]


def test_kor_travel_geo_reverse_geocoder_max_distance_filters() -> None:
    """팩토리 인자 `max_distance_m`가 변환 함수에 그대로 전달돼 멀리 있는 결과 drop."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": "OK",
                "candidates": [
                    {
                        "confidence": 0.66,
                        "match_kind": "parcel",
                        "address": {
                            "full": "멀리 떨어진 좌표",
                            "legal_dong_code": "1156010100",
                        },
                        "distance_m": 800.0,
                    }
                ],
            },
        )

    async def _run() -> None:
        async with _mock_client(handler) as http:
            client = _geo_client(http)
            # 100m 안쪽만 받아들임 — 800m 결과는 drop.
            reverse = kor_travel_geo_reverse_geocoder(client, max_distance_m=100.0)
            dropped = await reverse(
                Coordinate(lon=Decimal("127"), lat=Decimal("37"))
            )
            assert dropped is None
            # 1000m로 완화 — 받아들임.
            reverse_relaxed = kor_travel_geo_reverse_geocoder(
                client, max_distance_m=1000.0
            )
            addr = await reverse_relaxed(
                Coordinate(lon=Decimal("127"), lat=Decimal("37"))
            )
            assert addr is not None
            assert addr.bjd_code == "1156010100"

    asyncio.run(_run())


def test_kor_travel_geo_reverse_geocoder_region_fallback_when_reverse_not_found() -> None:
    seen: list[tuple[str, dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = _body(request)
        seen.append((request.url.path, body))
        if request.url.path == "/v2/reverse":
            return httpx.Response(200, json={"status": "NOT_FOUND", "candidates": []})
        return httpx.Response(
            200,
            json={
                "center": {"lon": 126.4407, "lat": 37.4602},
                "radius_km": 0.1,
                "sido": [
                    {"code": "28", "name": "인천광역시", "relation": "contains"}
                ],
                "sigungu": [
                    {"code": "28110", "name": "중구", "relation": "contains"}
                ],
                "emd": [
                    {"code": "28110147", "name": "운서동", "relation": "contains"}
                ],
            },
        )

    async def _run() -> None:
        async with _mock_client(handler) as http:
            client = _geo_client(http)
            reverse = kor_travel_geo_reverse_geocoder(
                client,
                region_fallback_radius_km=0.1,
            )
            addr = await reverse(
                Coordinate(lon=Decimal("126.4407"), lat=Decimal("37.4602"))
            )
            assert addr is not None
            assert addr.bjd_code == "2811014700"
            assert addr.sigungu_code == "28110"
            assert addr.sido_code == "28"
            assert addr.legal == "인천광역시 중구 운서동"

    asyncio.run(_run())
    assert seen == [
        (
            "/v2/reverse",
            {
                "lon": 126.4407,
                "lat": 37.4602,
                "include_region": True,
                "include_zipcode": True,
            },
        ),
        (
            "/v2/regions/within-radius",
            {
                "lon": 126.4407,
                "lat": 37.4602,
                "radius_km": 0.1,
                "levels": ["sido", "sigungu", "emd"],
            },
        ),
    ]


def test_kor_travel_geo_reverse_geocoder_region_fallback_when_bjd_missing() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path == "/v2/reverse":
            return httpx.Response(
                200,
                json={
                    "status": "OK",
                    "candidates": [
                        {
                            "confidence": 0.7,
                            "match_kind": "parcel",
                            "address": {"full": "공항"},
                            "region": {"sig_cd": "48240"},
                        }
                    ],
                },
            )
        return httpx.Response(
            200,
            json={
                "center": {"lon": 128.071747, "lat": 35.088591},
                "radius_km": 0.1,
                "sido": [{"code": "48", "name": "경상남도", "relation": "contains"}],
                "sigungu": [
                    {"code": "48240", "name": "사천시", "relation": "contains"}
                ],
                "emd": [
                    {"code": "48240250", "name": "사천읍", "relation": "contains"}
                ],
            },
        )

    async def _run() -> None:
        async with _mock_client(handler) as http:
            reverse = kor_travel_geo_reverse_geocoder(
                _geo_client(http),
                region_fallback_radius_km=0.1,
            )
            addr = await reverse(
                Coordinate(lon=Decimal("128.071747"), lat=Decimal("35.088591"))
            )
            assert addr is not None
            assert addr.bjd_code == "4824025000"
            assert addr.sigungu_code == "48240"
            assert addr.legal == "경상남도 사천시 사천읍"

    asyncio.run(_run())
    assert seen == ["/v2/reverse", "/v2/regions/within-radius"]


def test_kor_travel_geo_address_geocoder_min_confidence_via_wrapper() -> None:
    """팩토리 인자 `min_confidence`가 변환 함수에 그대로 전달 — 신뢰도 낮은 결과 drop."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": "OK",
                "candidates": [
                    {
                        "confidence": 0.3,
                        "match_kind": "road",
                        "point": {"lon": 127.0, "lat": 37.0},
                    }
                ],
            },
        )

    async def _run() -> None:
        async with _mock_client(handler) as http:
            client = _geo_client(http)
            strict = kor_travel_geo_address_geocoder(client, min_confidence=0.8)
            assert await strict(Address(road="아무 도로 1")) is None
            relaxed = kor_travel_geo_address_geocoder(client, min_confidence=0.1)
            coord = await relaxed(Address(road="아무 도로 1"))
            assert coord is not None
            assert coord.lon == Decimal("127.0")

    asyncio.run(_run())


def test_kor_travel_geo_address_geocoder_fallback_passed() -> None:
    """팩토리 인자 `fallback="api"`가 client.geocode JSON body `fallback`로 전달."""
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(_body(request))
        return httpx.Response(
            200,
            json={
                "status": "OK",
                "candidates": [{"confidence": 1.0, "point": {"lon": 1, "lat": 1}}],
            },
        )

    async def _run() -> None:
        async with _mock_client(handler) as http:
            client = _geo_client(http)
            geocode = kor_travel_geo_address_geocoder(client, fallback="api")
            await geocode(Address(road="아무 도로 1"))

    asyncio.run(_run())
    assert seen[0]["fallback"] == "api"


def test_kor_travel_geo_address_resolver_falls_back_to_parcel() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = _body(request)
        seen.append(body)
        if "road_address" in body:
            return httpx.Response(200, json={"status": "OK", "candidates": []})
        return httpx.Response(
            200,
            json={
                "status": "OK",
                "candidates": [
                    {
                        "confidence": 0.95,
                        "match_kind": "parcel",
                        "address": {
                            "full": "서울특별시 영등포구 여의도동 8",
                            "parcel_address": "서울특별시 영등포구 여의도동 8",
                            "legal_dong_code": "1156010100",
                        },
                        "region": {
                            "sig_cd": "11560",
                            "bjd_cd": "1156010100",
                            "sido": "서울특별시",
                            "sigungu": "영등포구",
                        },
                    }
                ],
            },
        )

    async def _run() -> None:
        async with _mock_client(handler) as http:
            client = _geo_client(http)
            resolver = kor_travel_geo_address_resolver(client, fallback="api")
            resolved = await resolver(
                Address(
                    road="서울특별시 영등포구 여의공원로 120",
                    legal="서울특별시 영등포구 여의도동 8",
                )
            )
            assert resolved is not None
            assert resolved.bjd_code == "1156010100"

    asyncio.run(_run())
    assert "road_address" in seen[0]
    assert "jibun_address" in seen[1]


def test_cached_address_resolver_keeps_rows_with_a_lot_address_apart() -> None:
    """지번 없는 행의 None이, 도로명이 같고 지번이 있는 다음 행에 나가지 않는다."""

    async def _resolver(address: Address) -> Address | None:
        return Address(bjd_code="1156010100") if address.legal else None

    cached = cached_address_resolver(_resolver)

    async def _run() -> tuple[Address | None, Address | None, Address | None]:
        return (
            await cached(Address(road="여의공원로 120")),
            await cached(Address(road="여의공원로 120", legal="여의도동 2")),
            await cached(Address(admin="여의동")),
        )

    first, second, admin_only = asyncio.run(_run())
    assert first is None
    assert second is not None
    assert second.bjd_code == "1156010100"
    assert admin_only is None


def test_cached_address_resolver_dedupes_by_display_address() -> None:
    calls = 0

    async def _resolver(address: Address) -> Address | None:
        nonlocal calls
        calls += 1
        return Address(road=address.road, bjd_code="1156010100")

    cached = cached_address_resolver(_resolver)

    async def _run() -> None:
        a1 = await cached(Address(road="서울특별시 영등포구 여의공원로 120"))
        a2 = await cached(Address(road="서울특별시 영등포구 여의공원로 120"))
        assert a1 is not None
        assert a1 is a2

    asyncio.run(_run())
    assert calls == 1


# -- cached_reverse_geocoder --------------------------------------------------


def test_cached_reverse_geocoder_dedupes_by_coord() -> None:
    calls: list[tuple[Decimal, Decimal]] = []

    async def _rg(coord: Coordinate) -> Address | None:
        calls.append((coord.lon, coord.lat))
        return Address(bjd_code="1156010100")

    cached = cached_reverse_geocoder(_rg)

    async def _run() -> None:
        c1 = Coordinate(lon=Decimal("127.0000001"), lat=Decimal("37.5000001"))
        c2 = Coordinate(lon=Decimal("127.0000002"), lat=Decimal("37.5000002"))
        c3 = Coordinate(lon=Decimal("128.0"), lat=Decimal("38.0"))
        a1 = await cached(c1)
        a2 = await cached(c2)
        a3 = await cached(c3)
        assert a1 is not None
        assert a1.bjd_code == "1156010100"
        assert a2 is a1  # 같은 양자화 키 → 캐시 재사용 (동일 객체)
        assert a3 is not None

    asyncio.run(_run())
    assert len(calls) == 2  # c1/c2 묶임, c3 별도


def test_cached_reverse_geocoder_caches_none() -> None:
    calls = 0

    async def _rg(coord: Coordinate) -> Address | None:
        nonlocal calls
        calls += 1
        return None

    cached = cached_reverse_geocoder(_rg)

    async def _run() -> None:
        c = Coordinate(lon=Decimal("127.0"), lat=Decimal("37.5"))
        first = await cached(c)
        second = await cached(c)  # None도 캐싱 — 재시도 안 함
        assert first is None
        assert second is None

    asyncio.run(_run())
    assert calls == 1


def test_geo_rest_client_requires_public_api_key_at_construction() -> None:
    """결선 검증은 **생성 시점**에 일어난다 (T-VN-H21).

    호출 지점마다 guard를 손으로 붙이는 방식은 한 곳만 빠뜨려도 조용히 무력화된다.
    기본값을 require로 두면 새 live 생성 지점이 자동으로 보호된다.
    """
    from kortravelmap.core.exceptions import GeoAuthNotConfiguredError
    from kortravelmap.geocoding import KorTravelGeoRestClient

    http = httpx.AsyncClient(base_url="http://127.0.0.1:12501")
    try:
        for missing in (None, SecretStr(""), SecretStr("   ")):
            with pytest.raises(
                GeoAuthNotConfiguredError,
                match="KOR_TRAVEL_MAP_KOR_TRAVEL_GEO_API_KEY",
            ):
                KorTravelGeoRestClient(http, api_key=missing)
        with pytest.raises(GeoAuthNotConfiguredError, match="128자 이하"):
            KorTravelGeoRestClient(http, api_key=SecretStr("x" * 129))
    finally:
        asyncio.run(http.aclose())


def test_geo_auth_error_is_not_a_value_error() -> None:
    """422/409로 오분류되지 않도록 ``ValueError`` 계열과 분리한다 (T-VN-H21).

    boundary들이 ``except ValueError`` → 422/409를 이미 갖고 있어서, 결선 누락이
    ``ValueError``면 "네 입력이 틀렸다"로 보고된다 — 없애려던 오진을 재생산하게 된다.
    """
    from kortravelmap.core.exceptions import (
        GeoAuthNotConfiguredError,
        KorTravelMapError,
        ValidationError,
    )

    assert issubclass(GeoAuthNotConfiguredError, KorTravelMapError)
    assert not issubclass(GeoAuthNotConfiguredError, ValueError)
    assert not issubclass(GeoAuthNotConfiguredError, ValidationError)


def test_geo_rest_client_opt_out_allows_authless_construction() -> None:
    """mock transport 테스트는 명시적으로만 결선 검증을 건너뛴다."""
    from kortravelmap.geocoding import KorTravelGeoRestClient

    http = httpx.AsyncClient(base_url="http://127.0.0.1:12501")
    try:
        # 헬퍼가 아니라 opt-out 인자 자체를 직접 검증한다.
        client = KorTravelGeoRestClient(http, require_auth=False)
        assert client._public_api_headers() is None
    finally:
        asyncio.run(http.aclose())


@pytest.mark.parametrize("status_code", [400, 401, 500])
def test_geo_http_error_never_exposes_public_api_key(
    status_code: int,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """URL, typed 오류, traceback frame, httpx INFO log 어디에도 secret이 없다."""
    from kortravelmap.core.exceptions import GeoRequestError
    from kortravelmap.geocoding import KorTravelGeoRestClient

    secret = "SUPER-SECRET-GEO-PUBLIC-0123456789"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.query == b""
        assert request.headers["X-KTG-API-Key"] == secret
        assert "X-KTG-Actor" not in request.headers
        assert "X-KTG-Roles" not in request.headers
        assert "X-KTG-Admin-Proxy-Secret" not in request.headers
        return httpx.Response(status_code, json={"status": "ERROR"})

    async def scenario() -> None:
        async with _mock_client(handler) as http:
            client = KorTravelGeoRestClient(
                http,
                api_key=SecretStr(secret),
            )
            with pytest.raises(GeoRequestError) as excinfo:
                await client.reverse(127.0276, 37.4979)
            frames: list[str] = []
            traceback = excinfo.value.__traceback__
            while traceback is not None:
                filename = traceback.tb_frame.f_code.co_filename
                if "/src/kortravelmap/" in filename:
                    frames.append(repr(traceback.tb_frame.f_locals))
                traceback = traceback.tb_next
            rendered = (
                f"{excinfo.value}{excinfo.value!r}"
                f"{vars(client)!r}{''.join(frames)}"
            )
            assert secret not in rendered
            assert "key=" not in rendered
            assert str(status_code) in rendered
            assert excinfo.value.__cause__ is None
            assert excinfo.value.__context__ is None

    caplog.set_level("INFO", logger="httpx")
    asyncio.run(scenario())
    assert secret not in caplog.text
    assert "?key=" not in caplog.text


@pytest.mark.parametrize(
    ("status_code", "error"),
    [
        (400, {"code": "E0100", "field": "key"}),
        (401, {"code": "E0401"}),
    ],
)
def test_geo_key_rejection_identifies_public_key_misconfiguration(
    status_code: int,
    error: dict[str, str],
) -> None:
    """geo의 key 오류는 Map public key 결선 실패를 뜻한다."""
    from kortravelmap.core.exceptions import GeoAuthNotConfiguredError
    from kortravelmap.geocoding import KorTravelGeoRestClient

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status_code,
            json={
                "status": "ERROR",
                "error": error,
            },
        )

    async def scenario() -> None:
        async with _mock_client(handler) as http:
            client = KorTravelGeoRestClient(
                http,
                api_key=SecretStr("map-key-not-accepted-by-geo"),
            )
            with pytest.raises(
                GeoAuthNotConfiguredError,
                match="KOR_TRAVEL_MAP_KOR_TRAVEL_GEO_API_KEY",
            ) as excinfo:
                await client.reverse(127.0276, 37.4979)
            assert excinfo.value.__cause__ is None
            assert excinfo.value.__context__ is None

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("content", "content_type"),
    [
        (b"not-json", "application/json"),
        (b"[]", "application/json"),
        (b'{"status":"OK","candidates":[null]}', "application/json"),
    ],
)
def test_geo_success_with_malformed_payload_is_provider_error(
    content: bytes,
    content_type: str,
) -> None:
    """2xx라도 JSON/schema가 깨졌으면 호출자 4xx가 아닌 provider 502 경계다."""
    from kortravelmap.core.exceptions import GeoRequestError
    from kortravelmap.geocoding import KorTravelGeoRestClient

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=content,
            headers={"content-type": content_type},
        )

    async def scenario() -> None:
        async with _mock_client(handler) as http:
            client = KorTravelGeoRestClient(
                http,
                api_key=SecretStr("configured-public-key"),
            )
            with pytest.raises(GeoRequestError, match="응답 계약 오류") as excinfo:
                await client.reverse(127.0276, 37.4979)
            assert excinfo.value.__cause__ is None
            assert excinfo.value.__context__ is None

    asyncio.run(scenario())


def test_geo_transport_error_drops_original_request_and_secret() -> None:
    secret = "SUPER-SECRET-GEO-PUBLIC-TRANSPORT"

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connect failed", request=request)

    async def scenario() -> None:
        async with _mock_client(handler) as http:
            client = KorTravelGeoRestClient(
                http,
                api_key=SecretStr(secret),
            )
            with pytest.raises(GeoRequestError) as excinfo:
                await client.reverse(127.0276, 37.4979)
            rendered = f"{excinfo.value}{excinfo.value!r}"
            assert secret not in rendered
            assert excinfo.value.__cause__ is None
            assert excinfo.value.__context__ is None

    asyncio.run(scenario())


def test_geo_parse_error_traceback_locals_drop_raw_provider_payload() -> None:
    upstream_secret = "UPSTREAM-SECRET-IN-MALFORMED-PAYLOAD"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": "OK",
                "candidates": [{"confidence": upstream_secret}],
            },
        )

    async def scenario() -> None:
        async with _mock_client(handler) as http:
            client = KorTravelGeoRestClient(
                http,
                api_key=SecretStr("configured-public-key"),
            )
            with pytest.raises(GeoRequestError) as excinfo:
                await client.reverse(127.0276, 37.4979)
            frame_locals: list[str] = []
            traceback = excinfo.value.__traceback__
            while traceback is not None:
                if "/src/kortravelmap/" in traceback.tb_frame.f_code.co_filename:
                    frame_locals.append(repr(traceback.tb_frame.f_locals))
                traceback = traceback.tb_next
            rendered = f"{excinfo.value!r}{''.join(frame_locals)}"
            assert upstream_secret not in rendered
            assert excinfo.value.__cause__ is None
            assert excinfo.value.__context__ is None

    asyncio.run(scenario())


@pytest.mark.parametrize("failure_kind", ["transport", "status", "payload"])
def test_geo_errors_never_render_base_url_userinfo_or_path(
    failure_kind: str,
) -> None:
    """직접 주입된 httpx client도 origin의 민감 경로를 오류에 반사하지 않는다."""
    secret_user = "alice"
    secret_password = "base-password"
    secret_path = "private-token"
    base_url = (
        f"http://{secret_user}:{secret_password}@geo.test/{secret_path}"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if failure_kind == "transport":
            raise httpx.ConnectError("connect failed", request=request)
        if failure_kind == "status":
            return httpx.Response(502, json={"status": "ERROR"})
        return httpx.Response(200, content=b"not-json")

    async def scenario() -> None:
        async with httpx.AsyncClient(
            base_url=base_url,
            transport=httpx.MockTransport(handler),
        ) as http:
            client = KorTravelGeoRestClient(
                http,
                api_key=SecretStr("configured-public-key"),
            )
            with pytest.raises(GeoRequestError) as excinfo:
                await client.reverse(127.0276, 37.4979)
            rendered = f"{excinfo.value}{excinfo.value!r}"
            assert secret_user not in rendered
            assert secret_password not in rendered
            assert secret_path not in rendered
            assert "geo.test" not in rendered

    asyncio.run(scenario())


# -- 일시 장애 재시도 (2026-10-23 MCST 504) ---------------------------------------


@pytest.fixture
def _no_geo_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    import kortravelmap.geocoding as geocoding_module

    monkeypatch.setattr(geocoding_module, "_GEO_TRANSIENT_BACKOFF_SECONDS", 0.0)
    monkeypatch.setattr(geocoding_module, "_GEO_CONNECT_BACKOFF_SECONDS", 0.0)


_OK_REGIONS: dict[str, Any] = {
    "center": {"lon": 126.978, "lat": 37.5665},
    "radius_km": 0.1,
    "sido": [],
    "sigungu": [],
    "emd": [],
}


@pytest.mark.usefixtures("_no_geo_backoff")
def test_rest_client_retries_gateway_timeout_then_succeeds() -> None:
    """504 한 번이 10만 행 변환을 끝내지 않는다 — 다시 보내 받은 답을 쓴다."""
    statuses = [504, 200]
    seen: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        status = statuses[len(seen)]
        seen.append(status)
        return httpx.Response(status, json=_OK_REGIONS if status == 200 else {"detail": "x"})

    async def _run() -> None:
        async with _mock_client(handler) as http:
            await _geo_client(http, transient_attempts=3).regions_within_radius(
                    lon=126.978, lat=37.5665
                )

    asyncio.run(_run())
    assert seen == [504, 200]


@pytest.mark.usefixtures("_no_geo_backoff")
def test_rest_client_gives_up_after_bounded_attempts() -> None:
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(503, json={"detail": "maintenance"})

    async def _run() -> None:
        async with _mock_client(handler) as http:
            with pytest.raises(GeoRequestError) as caught:
                await _geo_client(http, transient_attempts=3).regions_within_radius(
                    lon=126.978, lat=37.5665
                )
            # 5xx는 "geo가 지금 답하지 못했다" — 재개형 적재(MOIS)가 geo 정지로 다룬다.
            assert caught.value.upstream_unavailable

    asyncio.run(_run())
    assert len(calls) == 3


@pytest.mark.parametrize(
    ("status", "unavailable"), [(429, True), (408, True), (422, False), (404, False)]
)
def test_rest_client_status_classifies_upstream_unavailable(
    status: int, unavailable: bool
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"detail": "x"})

    async def _run() -> None:
        async with _mock_client(handler) as http:
            with pytest.raises(GeoRequestError) as caught:
                await _geo_client(http).regions_within_radius(lon=126.978, lat=37.5665)
            assert caught.value.upstream_unavailable is unavailable

    asyncio.run(_run())


def test_rest_client_setup_transport_error_is_not_upstream_unavailable() -> None:
    """URL·프로토콜 같은 설정 결함은 geo 정지로 이어 달려도 같은 실패다."""

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.UnsupportedProtocol("bad scheme")

    async def _run() -> None:
        async with _mock_client(handler) as http:
            with pytest.raises(GeoRequestError) as caught:
                await _geo_client(http).regions_within_radius(lon=126.978, lat=37.5665)
            assert not caught.value.upstream_unavailable

    asyncio.run(_run())


def test_rest_client_client_error_is_not_upstream_unavailable() -> None:
    """4xx는 다시 보내도 같다 — geo 정지로 이어 달리면 같은 실패를 되풀이한다."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"detail": "bad request"})

    async def _run() -> None:
        async with _mock_client(handler) as http:
            with pytest.raises(GeoRequestError) as caught:
                await _geo_client(http, transient_attempts=3).regions_within_radius(
                    lon=126.978, lat=37.5665
                )
            assert not caught.value.upstream_unavailable

    asyncio.run(_run())


@pytest.mark.usefixtures("_no_geo_backoff")
@pytest.mark.parametrize(
    ("raised", "expected_calls"),
    [
        (httpx.ReadTimeout("slow"), 3),
        (httpx.ReadError("reset"), 3),
        (httpx.WriteError("broken pipe"), 3),
        (httpx.RemoteProtocolError("closed"), 3),
        # 즉시 거부된 연결 수립 — 2026-11-28 등산로 적재가 3만여 호출 중 1건으로 시도를 잃었다.
        (httpx.ConnectError("refused"), 3),
        (httpx.ConnectTimeout("no answer"), 1),
        (httpx.PoolTimeout("pool"), 1),
    ],
)
def test_rest_client_retries_transient_transport_errors_but_not_connect_timeout(
    raised: Exception, expected_calls: int
) -> None:
    """응답 없는 연결 수립(호스트 다운)은 다시 보내도 connect 상한만 기다린다 — 한 번에 끝낸다."""
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        raise raised

    async def _run() -> None:
        async with _mock_client(handler) as http:
            with pytest.raises(GeoRequestError) as caught:
                await _geo_client(http, transient_attempts=3).regions_within_radius(
                    lon=126.978, lat=37.5665
                )
            assert caught.value.upstream_unavailable, "transport 실패는 모두 geo 불가다"

    asyncio.run(_run())
    assert len(calls) == expected_calls


def test_rest_client_records_retries_by_cause_and_waits_longer_for_connect_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """재시도 끝에 성공한 장애도 원인(errno 포함)별로 남고, 연결 수립 오류는 더 길게 기다린다."""
    import kortravelmap.geocoding as geocoding_module

    sleeps: list[float] = []

    async def _fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", _fake_sleep)
    refused = ConnectionRefusedError(111, "Connection refused")
    script: list[Exception | int] = [
        httpx.ConnectError("refused"),
        504,
        200,
    ]
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        step = script[len(calls)]
        calls.append(1)
        if isinstance(step, Exception):
            raise step from refused
        return httpx.Response(step, json=_OK_REGIONS if step == 200 else {"detail": "x"})

    stats = GeoCallStats()

    async def _run() -> None:
        async with _mock_client(handler) as http:
            client = _geo_client(http, transient_attempts=3, stats=stats)
            await client.regions_within_radius(lon=126.978, lat=37.5665)

    asyncio.run(_run())
    assert len(calls) == 3
    assert stats.total_calls == 1
    assert stats.retries == {
        "regions_within_radius:ConnectError(errno=111)": 1,
        "regions_within_radius:504": 1,
    }
    assert sleeps == [
        geocoding_module._GEO_CONNECT_BACKOFF_SECONDS * 1,
        geocoding_module._GEO_TRANSIENT_BACKOFF_SECONDS * 2,
    ]
    assert "재시도 regions_within_radius:504=1" in stats.summary()
    assert stats.as_metadata()["geo_retries_total"] == 2


def test_rest_client_does_not_retry_client_errors() -> None:
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(500, json={"detail": "upstream broken"})

    async def _run() -> None:
        async with _mock_client(handler) as http:
            with pytest.raises(GeoRequestError):
                await _geo_client(http, transient_attempts=3).regions_within_radius(
                    lon=126.978, lat=37.5665
                )

    asyncio.run(_run())
    assert len(calls) == 1


@pytest.mark.usefixtures("_no_geo_backoff")
def test_rest_client_counts_a_retried_request_once() -> None:
    """재시도를 시도마다 세면 빈 답 run 가드의 분모가 부푼다 — 논리 요청당 한 번만 센다."""
    statuses = [504, 504, 200]
    seen: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        status = statuses[len(seen)]
        seen.append(status)
        return httpx.Response(status, json=_OK_REGIONS if status == 200 else {"detail": "x"})

    stats = GeoCallStats()

    async def _run() -> None:
        async with _mock_client(handler) as http:
            client = _geo_client(http, transient_attempts=3, stats=stats)
            await client.regions_within_radius(lon=126.978, lat=37.5665)

    asyncio.run(_run())
    assert seen == [504, 504, 200]
    assert stats.total_calls == 1


def test_rest_client_default_does_not_retry() -> None:
    """API 기동 검증·admin route는 프록시 상한 안에서 끝나야 한다 — 기본은 재시도 없음."""
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(504, json={"detail": "x"})

    async def _run() -> None:
        async with _mock_client(handler) as http:
            with pytest.raises(GeoRequestError):
                await _geo_client(http).regions_within_radius(lon=126.978, lat=37.5665)

    asyncio.run(_run())
    assert len(calls) == 1


# ─── 하나로 정하지 못한 지번 답은 쓰지 않는다 ─────────────────────────────────


def _geocode_payload(
    *confidences: float, ambiguous: bool | None = None, bjd_code: str = "4377034021"
) -> dict[str, Any]:
    """geo ``/v2/geocode`` 응답. ``ambiguous``가 None이면 그 필드가 없는 옛 응답이다."""
    payload: dict[str, Any] = {
        "status": "OK",
        "candidates": [
            {
                "confidence": confidence,
                "match_kind": "parcel",
                "point": {"lon": 127.4954, "lat": 37.0011},
                "address": {"full": "충청북도 음성군 삼성면", "legal_dong_code": bjd_code},
                "region": {"sig_cd": bjd_code[:5], "bjd_cd": bjd_code},
            }
            for confidence in confidences
        ],
    }
    if ambiguous is not None:
        payload["ambiguous"] = ambiguous
    return payload


@pytest.mark.parametrize(
    ("payload", "kept"),
    [
        # geo가 모호하다고 답한 지번. 옛 geo처럼 필드가 없어도 신뢰도로 걸러진다.
        (_geocode_payload(0.5, ambiguous=True), False),
        (_geocode_payload(0.5, 0.5, ambiguous=True), False),
        (_geocode_payload(0.5), False),
        (_geocode_payload(0.59, ambiguous=False), False),
        # 비슷한 이름의 다른 길. geo는 이름이 닮은 정도를 신뢰도로 준다(0.42부터).
        # 여의공원로/여의공원길 0.50, 디지털로34길/디지털로33길 0.455.
        (_geocode_payload(0.50, ambiguous=False), False),
        (_geocode_payload(0.455, ambiguous=False), False),
        # 신뢰도가 높아도 모호하다고 밝힌 답은 버린다.
        (_geocode_payload(1.0, 0.7, ambiguous=True), False),
        # 경계, 외부 답 둘, 이름이 바뀐 읍·면, 정확 일치.
        (_geocode_payload(0.6, ambiguous=False), True),
        (_geocode_payload(0.65, ambiguous=False), True),
        (_geocode_payload(0.7, ambiguous=False), True),
        (_geocode_payload(1.0), True),
    ],
)
def test_default_floor_drops_undecided_geocode_answers(
    payload: dict[str, Any], kept: bool
) -> None:
    async def _run() -> tuple[Address | None, Coordinate | None]:
        async with _mock_client(lambda _request: httpx.Response(200, json=payload)) as http:
            client = _geo_client(http)
            address = Address(road="충청북도 충주시 삼성면 용대리 6-1")
            return (
                await kor_travel_geo_address_resolver(client, fallback="api")(address),
                await kor_travel_geo_address_geocoder(client, fallback="api")(address),
            )

    resolved, coord = asyncio.run(_run())
    assert (resolved is not None) is kept
    assert (coord is not None) is kept
    if resolved is not None:
        assert resolved.bjd_code == "4377034021"


def test_address_resolver_tries_the_lot_address_after_an_undecided_road_answer() -> None:
    """도로명 답이 모호하면 버리고 지번으로 다시 묻는다."""

    def handler(request: httpx.Request) -> httpx.Response:
        if "road_address" in _body(request):
            return httpx.Response(200, json=_geocode_payload(0.5, ambiguous=True))
        return httpx.Response(200, json=_geocode_payload(1.0, bjd_code="4313031021"))

    async def _run() -> Address | None:
        async with _mock_client(handler) as http:
            resolver = kor_travel_geo_address_resolver(_geo_client(http), fallback="api")
            return await resolver(Address(road="충주시 삼성면 1", legal="충주시 앙성면 용대리 1"))

    resolved = asyncio.run(_run())
    assert resolved is not None
    assert resolved.bjd_code == "4313031021"


def test_pin_floor_stays_above_the_code_floor() -> None:
    assert ADDRESS_CODE_MIN_CONFIDENCE == 0.6
    assert ADDRESS_PIN_MIN_CONFIDENCE == 0.9


def _region_payload(*candidates: tuple[float, str | None]) -> dict[str, Any]:
    """번지 없이 행정구역 이름만 물었을 때의 geo 답. ``ambiguous``는 언제나 false다."""
    return {
        "status": "OK",
        "ambiguous": False,
        "candidates": [
            {
                "confidence": confidence,
                "match_kind": "region",
                "point": {"lon": 127.0 + index / 10, "lat": 37.0},
                "address": {"full": f"후보 {index}", "legal_dong_code": code},
                "region": {"bjd_cd": code},
            }
            for index, (confidence, code) in enumerate(candidates)
        ],
    }


@pytest.mark.parametrize(
    ("query", "payload", "code"),
    [
        # 같은 이름의 리가 전국에 여럿이면 geo는 모두 0.98로 준다.
        ("용대리", _region_payload((0.98, "4377034021"), (0.98, "4313031021")), None),
        (
            "신흥리",
            _region_payload((0.98, "3611025021"), (0.98, "4313025021"), (0.98, "4377025021")),
            None,
        ),
        # 최고 신뢰도가 하나뿐이거나, 같은 법정동의 후보가 여럿이면 정해진 것이다.
        ("용대리", _region_payload((0.98, "4377034021"), (0.9, "4313031021")), "4377034021"),
        ("용대리", _region_payload((0.98, "4377034021"), (0.98, "4377034021")), "4377034021"),
        # 코드가 없거나 형식이 틀린 후보는 세지 않는다.
        (
            "용대리",
            _region_payload((0.98, "4377034021"), (0.98, None), (0.98, "43")),
            "4377034021",
        ),
    ],
)
def test_tied_best_candidates_with_different_codes_are_dropped(
    query: str, payload: dict[str, Any], code: str | None
) -> None:
    async def _run() -> tuple[Address | None, Coordinate | None]:
        async with _mock_client(lambda _request: httpx.Response(200, json=payload)) as http:
            client = _geo_client(http)
            address = Address(road=query)
            return (
                await kor_travel_geo_address_resolver(client, fallback="api")(address),
                await kor_travel_geo_address_geocoder(client, fallback="api")(address),
            )

    resolved, coord = asyncio.run(_run())
    assert (resolved.bjd_code if resolved is not None else None) == code
    assert (coord is not None) is (code is not None)


@pytest.mark.parametrize(
    ("codes", "sigungu_code", "lon"),
    [
        # 중앙동: 행정동 이름이라 8자리 코드로 온다. 시군구가 다르면 버린다.
        ([("41115550", "41115"), ("26110510", "26110")], None, None),
        # 시군구코드가 없으면 8자리 코드의 앞 다섯 자리로 비교한다.
        ([("41115550", None), ("26110510", None)], None, None),
        # 중앙로: 길 이름만 물어 법정동코드가 없다.
        ([(None, "41115"), (None, "26110")], None, None),
        # 같은 시군구면 정해진 것이다.
        ([(None, "41115"), (None, "41115")], "41115", 127.0),
        # 코드 없는 후보가 먼저 와도 코드 있는 후보를 고른다.
        ([(None, None), ("4377034021", "43770")], "43770", 127.1),
        ([(None, None), (None, "41115")], "41115", 127.1),
        # 비교할 것이 하나도 없으면 전처럼 첫 후보다.
        ([(None, None), (None, None)], None, 127.0),
    ],
)
def test_tied_candidates_without_a_dong_code_are_compared_by_sigungu(
    codes: list[tuple[str | None, str | None]], sigungu_code: str | None, lon: float | None
) -> None:
    response = _GeoResp(
        candidates=tuple(
            _CandV2(
                confidence=0.98,
                match_kind="region",
                address=replace(_FULL_ADDR_ROAD, legal_dong_code=dong),
                region=replace(_FULL_REGION, bjd_cd=dong, sig_cd=sigungu),
                point=_Point(lon=127.0 + index / 10, lat=37.0),
            )
            for index, (dong, sigungu) in enumerate(codes)
        )
    )
    address = geocode_response_to_address(response)
    coord = geocode_response_to_coordinate(response)
    assert (address.sigungu_code if address is not None else None) == sigungu_code
    assert (address is None) is (lon is None)
    assert (float(coord.lon) if coord is not None else None) == lon


def test_response_converters_use_the_code_floor_by_default() -> None:
    """변환 함수를 바로 부르는 곳(관리자 이슈)도 하한을 받는다."""
    low, enough = (
        _GeoResp(
            candidates=(
                _CandV2(
                    confidence=confidence,
                    match_kind="road",
                    address=_FULL_ADDR_ROAD,
                    region=_FULL_REGION,
                    point=_Point(lon=127.0, lat=37.5),
                ),
            )
        )
        for confidence in (0.59, 0.6)
    )
    assert geocode_response_to_address(low) is None
    assert geocode_response_to_coordinate(low) is None
    assert geocode_response_to_address(enough) is not None
    assert geocode_response_to_coordinate(enough) is not None


# ─── 동시 조회 제한(429)과 Retry-After ────────────────────────────────────────


def _run_statuses(
    monkeypatch: pytest.MonkeyPatch, script: list[tuple[int, dict[str, str]]], *, attempts: int
) -> tuple[int, list[float], bool]:
    """정한 응답을 차례로 주고 (보낸 횟수, 기다린 초, 성공 여부)를 돌려준다."""
    sleeps: list[float] = []

    async def _sleep(seconds: float) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", _sleep)
    calls: list[int] = []
    errors: list[GeoRequestError] = []

    def handler(request: httpx.Request) -> httpx.Response:
        status, headers = script[len(calls)]
        calls.append(status)
        body = _OK_REGIONS if status == 200 else {"code": "E0200"}
        return httpx.Response(status, headers=headers, json=body)

    async def _run() -> None:
        async with _mock_client(handler) as http:
            client = _geo_client(http, transient_attempts=attempts)
            try:
                await client.regions_within_radius(lon=126.978, lat=37.5665)
            except GeoRequestError as exc:
                errors.append(exc)

    asyncio.run(_run())
    assert all(error.upstream_unavailable for error in errors)
    return len(calls), sleeps, not errors


@pytest.mark.parametrize(
    ("status", "headers", "waited"),
    [
        (429, {"Retry-After": "7"}, 7.0),
        (503, {"Retry-After": "7"}, 7.0),
        # 상한과 같으면 기다린다.
        (429, {"Retry-After": "30"}, 30.0),
        # 우리 대기보다 짧거나, 없거나, 읽을 수 없으면 우리 대기를 쓴다.
        (429, {"Retry-After": "0"}, None),
        (429, {}, None),
        (429, {"Retry-After": "soon"}, None),
    ],
)
def test_rest_client_waits_for_retry_after(
    monkeypatch: pytest.MonkeyPatch, status: int, headers: dict[str, str], waited: float | None
) -> None:
    import kortravelmap.geocoding as geocoding_module

    calls, sleeps, succeeded = _run_statuses(
        monkeypatch, [(status, headers), (200, {})], attempts=3
    )
    assert (calls, succeeded) == (2, True)
    assert sleeps == [
        geocoding_module._GEO_TRANSIENT_BACKOFF_SECONDS if waited is None else waited
    ]


def test_rest_client_does_not_wait_longer_than_the_retry_after_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _run_statuses(monkeypatch, [(429, {"Retry-After": "31"})], attempts=3) == (1, [], False)


def test_rest_client_without_retries_reports_the_limit_at_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _run_statuses(monkeypatch, [(429, {"Retry-After": "1"})], attempts=1) == (1, [], False)


@pytest.mark.parametrize("failure", ["status", "transport"])
def test_rest_client_stops_retrying_when_the_retry_budget_is_spent(
    monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    """행마다 늦게 성공해도 한 실행이 재시도에 쓰는 시간의 합은 상한을 넘지 않는다."""
    import kortravelmap.geocoding as geocoding_module

    clock = [0.0]
    sent = [0]

    async def _sleep(seconds: float) -> None:
        clock[0] += seconds

    monkeypatch.setattr(asyncio, "sleep", _sleep)
    monkeypatch.setattr(geocoding_module.time, "monotonic", lambda: clock[0])

    def handler(request: httpx.Request) -> httpx.Response:
        # 홀수 번째는 5초를 쓰고 실패하고, 다시 보내면 바로 성공한다.
        sent[0] += 1
        if sent[0] % 2 == 0:
            return httpx.Response(200, json=_OK_REGIONS)
        clock[0] += 5.0
        if failure == "transport":
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(429, json={"code": "E0429"})

    async def _run() -> None:
        async with _mock_client(handler) as http:
            # 재시도 한 번이 7초(실패한 시도 5초 + 대기 2초)라 두 번까지 들어간다.
            client = _geo_client(http, transient_attempts=3, retry_budget_seconds=14.0)
            for _ in range(2):
                await client.regions_within_radius(lon=126.978, lat=37.5665)
            with pytest.raises(GeoRequestError) as failed:
                await client.regions_within_radius(lon=126.978, lat=37.5665)
            assert failed.value.upstream_unavailable

    asyncio.run(_run())
    assert sent[0] == 5
    assert clock[0] == 19.0


# ─── 행정코드를 정하지 못한 이유 ──────────────────────────────────────────────


@pytest.mark.parametrize(
    ("payload", "reason"),
    [
        (_geocode_payload(0.5, ambiguous=True), "ambiguous"),
        (_region_payload((0.98, "4377034021"), (0.98, "4313031021")), "ambiguous"),
        (_geocode_payload(0.455, ambiguous=False), "low_confidence"),
        ({"status": "NOT_FOUND", "ambiguous": False, "candidates": []}, "not_found"),
        # 후보는 있지만 행정코드가 없다.
        (_region_payload((0.98, None)), "not_found"),
        (_geocode_payload(1.0), None),
    ],
)
def test_stats_count_why_an_address_was_not_settled(
    payload: dict[str, Any], reason: str | None
) -> None:
    stats = GeoCallStats()

    async def _run() -> None:
        async with _mock_client(lambda _request: httpx.Response(200, json=payload)) as http:
            resolver = kor_travel_geo_address_resolver(
                _geo_client(http, stats=stats), fallback="api"
            )
            # 도로명과 지번으로 두 번 물어도 주소 하나로 센다.
            await resolver(Address(road="충주시 용대1길 1", legal="충주시 용대리 6-1"))

    asyncio.run(_run())
    expected = {"ambiguous": 0, "low_confidence": 0, "not_found": 0}
    if reason is not None:
        expected[reason] = 1
    assert stats.discard_counts() == expected
    metadata = stats.as_metadata()
    assert {name: metadata[f"geo_discarded_{name}"] for name in expected} == expected
    assert (
        f"정하지 못한 주소 모호함={expected['ambiguous']}"
        f" 신뢰도 미달={expected['low_confidence']} 없음={expected['not_found']} 시도 다름=0"
    ) in stats.summary()


def test_stats_prefer_the_ambiguous_reason_over_not_found() -> None:
    """도로명은 없고 지번은 모호하면, 사람이 고칠 수 있는 쪽을 적는다."""
    stats = GeoCallStats()

    def handler(request: httpx.Request) -> httpx.Response:
        if "road_address" in _body(request):
            return httpx.Response(200, json={"status": "NOT_FOUND", "candidates": []})
        return httpx.Response(200, json=_geocode_payload(0.5, ambiguous=True))

    async def _run() -> None:
        async with _mock_client(handler) as http:
            resolver = kor_travel_geo_address_resolver(_geo_client(http, stats=stats))
            await resolver(Address(road="충주시 용대1길 1", legal="충주시 용대리 6-1"))

    asyncio.run(_run())
    assert stats.discard_counts() == {"ambiguous": 1, "low_confidence": 0, "not_found": 0}


def test_stats_leave_out_discards_when_no_address_was_asked() -> None:
    stats = GeoCallStats()
    stats.record("reverse", failed=False)
    assert "정하지 못한 주소" not in stats.summary()
    assert not [key for key in stats.as_metadata() if key.startswith("geo_discarded_")]
