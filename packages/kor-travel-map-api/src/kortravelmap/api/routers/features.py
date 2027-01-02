"""``kortravelmap.api.routers.features`` — feature 조회 API (``/features``).

적재된 feature를 운영자/frontend 지도가 조회한다 (ADR-035 운영 범위). 쿼리는
``kortravelmap.infra.feature_repo``의 raw SQL(ADR-004) — 본 라우터는 HTTP 표면 +
DTO 매핑만, SQL 미보유.

엔드포인트:
- ``GET /features`` — bbox 안 feature 경량 표현 list (지도 뷰포트 로드).
- ``GET /features/in-bounds`` — user용 bbox envelope 응답.
- ``GET /features/search`` — user용 이름/bbox 검색.
- ``GET /features/{feature_id}`` — feature 단건 상세.
- ``POST /features/batch`` — N+1 방지 batch 상세(service read, ServiceToken).

목록·in-bounds·검색·주변 조회는 ``attribute``(장소 속성 코드, AND, 최대 5개) 반복 필터를
받고 행마다 공개 ``attribute_codes``를 싣는다. 상세는 ``attributes``(코드·라벨·묶음)를 싣고
ETag에 공개 속성 코드 digest를 더한다(ADR-121 §7). service batch(``FeatureTripCard``)는
바꾸지 않는다.

ADR 참조
--------
- ADR-004 — 쿼리는 raw SQL (``feature_repo``)
- ADR-005 + ADR-035 — public API key/service token + 네트워크 경계 보호.
  본 라우터는 ``/features`` prefix.
- ADR-012 — bbox/좌표는 4326, GIST 인덱스 사용 (술어에 ST_Transform 없음)
"""

from __future__ import annotations

import functools
import hashlib
import json
import logging
from collections.abc import Sequence
from datetime import datetime
from time import perf_counter
from typing import Annotated, Any, Final, Literal, assert_never

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from kortravelmap.category import public_feature_display_name
from kortravelmap.core import kst_now
from kortravelmap.core.exceptions import (
    FeatureSearchCursorError,
    FeatureSearchCursorInvalidError,
    FeatureSearchCursorQueryMismatchError,
    FeatureSearchCursorTamperedError,
    FeatureSearchCursorVersionUnsupportedError,
)
from kortravelmap.core.sync_scope import MAX_EXTERNAL_SYSTEM_NAME_LENGTH
from kortravelmap.dto import (
    TRANSPORT_REF_KEY,
    VISITOR_INFO_KEY,
    PlaceTransportRef,
    PlaceVisitorInfo,
    PlaceVisitorSupplement,
    ProviderVisitorSupplement,
    opening_status,
)
from kortravelmap.dto.area import AreaKind
from kortravelmap.dto.visitor_info import PlaceImage
from kortravelmap.infra import (
    curation_repo,
    feature_identity,
    feature_repo,
    observation_repo,
    place_attribute_repo,
    place_gallery_repo,
    place_supplement_repo,
    price_repo,
    route_summary_repo,
    secondary_visitor_repo,
    wikipedia_repo,
)
from kortravelmap.infra.feature_repo import CONTAINING_AREAS_MAX_LIMIT
from kortravelmap.infra.poi_cache_target_repo import (
    PoiCacheTarget,
    get_poi_cache_target_by_key,
)
from kortravelmap.infra.public_read_budget import apply_public_read_budget
from kortravelmap.infra.sqlstate import sqlstate_of
from kortravelmap.providers.tourapi_photo_gallery import gallery_place_image, with_gallery_images
from kortravelmap.providers.visitkorea import festival_visitor_info
from kortravelmap.settings import KorTravelMapSettings
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
    WithJsonSchema,
    model_validator,
)
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.api.auth import require_admin_frontend, require_service_token
from kortravelmap.api.db import (
    PUBLIC_READ_BUDGET_STATE,
    get_public_read_session,
    get_public_read_snapshot_session,
    get_read_snapshot_session,
)
from kortravelmap.api.feature_match_params import (
    ExcludeQuery,
    MatchQuery,
    resolve_feature_match,
)
from kortravelmap.api.feature_ref import resolve_feature_ref_or_error
from kortravelmap.api.http_revision import parse_revision_digest_header, revision_digest_etag
from kortravelmap.api.identity_projection import response_feature_id, uuid_substituted_row
from kortravelmap.api.place_attribute_params import AttributeQuery, resolve_attribute_filter
from kortravelmap.api.place_supplement_views import (
    PlaceBoundariesResponse,
    PlaceSupplementGroup,
    boundary_data,
    hidden_supplement_datasets,
    supplement_groups,
)
from kortravelmap.api.response import (
    ClusterUnit,
    FeatureMatchMeta,
    Meta,
    ProblemDetail,
    make_meta,
)
from kortravelmap.api.routers.curations import (
    PublicCurationItemView,
    curation_item_response_feature_id,
)
from kortravelmap.api.settings import ApiSettings

__all__ = [
    "router",
    "FeatureSummary",
    "FeaturesInBboxResponse",
    "FeaturesInBoundsResponse",
    "FeatureAttributeView",
    "FeatureDetailResponse",
    "FeatureDetailEnvelopeResponse",
    "FeatureBatchRequest",
    "FeatureBatchResponse",
    "FeatureSearchResponse",
    "FeatureSearchProblem",
    "FeatureSourcesResponse",
    "FeaturesNearbyByTargetResponse",
]

# T-VN-05 (ADR-073 / D-9-1 · F-3): 공개 read에서 제거하는 provider raw 경계.
# ``detail.payload``는 kind-discriminated typed DTO의 자유형 provider passthrough라
# (예: MOIS PlaceDetail.payload의 mng_no/status_code/detail_status_*/opn_authority_code
# /epsg5174) 공개 표면에 노출하지 않는다. DB 컬럼·ETL은 건드리지 않고 **공개 read
# projection에서만** 벗겨낸다. raw observation lineage(raw_data/raw_payload_hash/
# source_record_key)는 operator 표면으로 이동한다.
_PUBLIC_DETAIL_STRIPPED_KEYS: frozenset[str] = frozenset({"payload"})

_LOGGER = logging.getLogger(__name__)

#: 공개 ``visitor_info_supplements`` 상한(위키백과 + 보조 provider 원천 합계).
_VISITOR_INFO_SUPPLEMENTS_MAX: Final[int] = 10


router = APIRouter(prefix="/features", tags=["features"])
NearbySort = Literal["distance", "name", "last_updated_at"]


def _search_cursor_signing_key(request: Request) -> bytes:
    settings = getattr(request.app.state, "settings", None)
    if not isinstance(settings, ApiSettings):
        raise RuntimeError("ApiSettings is not configured on the application")
    return settings.cursor_signing_key


def _search_cursor_http_error(exc: FeatureSearchCursorError) -> HTTPException:
    if isinstance(exc, FeatureSearchCursorVersionUnsupportedError):
        code = "FEATURE_SEARCH_CURSOR_VERSION_UNSUPPORTED"
        message = "지원하지 않는 feature search cursor version입니다."
    elif isinstance(exc, FeatureSearchCursorTamperedError):
        code = "FEATURE_SEARCH_CURSOR_TAMPERED"
        message = "Feature search cursor 무결성 검증에 실패했습니다."
    elif isinstance(exc, FeatureSearchCursorQueryMismatchError):
        code = "CURSOR_QUERY_MISMATCH"
        message = "Feature search cursor가 현재 검색 조건과 일치하지 않습니다."
    elif isinstance(exc, FeatureSearchCursorInvalidError):
        code = "FEATURE_SEARCH_CURSOR_INVALID"
        message = "Feature search cursor 형식이 올바르지 않습니다."
    else:
        code = "FEATURE_SEARCH_CURSOR_INVALID"
        message = "Feature search cursor를 사용할 수 없습니다."
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail={"code": code, "message": message, "details": {}},
    )


# ── 응답 schema ────────────────────────────────────────────────────────


class _PublicDisplayName(BaseModel):
    """공개 feature read의 ``name``을 표시 이름으로 바꾸는 mixin.

    주차장 Feature는 공공 주차장 데이터셋이 관광지 이름만 싣는 일이 많다("도산서원").
    (공개 큐레이션 응답의 ``feature_name``은 이 규칙을 쓰지 않아 저장 이름 그대로다.)
    ``public_feature_display_name``이 그때 "도산서원 주차장"으로 보이게 한다. 저장 값·
    ETag(``row_revision``)는 그대로다 — 응답 직렬화 직전의 표시 규칙일 뿐이고 JSON
    schema(OpenAPI)도 바뀌지 않는다(검색 SQL의 포함·일치 비교는 같은 규칙의 SQL 짝을 쓴다).
    """

    @model_validator(mode="before")
    @classmethod
    def _apply_public_display_name(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        name = data.get("name")
        category = data.get("category")
        if not isinstance(name, str):
            return data
        display = public_feature_display_name(
            name, category if isinstance(category, str) else None
        )
        return data if display == name else {**data, "name": display}


class PricePointOut(BaseModel):
    """canonical dataset/price_domain/product series의 가격 관측 1건."""

    model_config = ConfigDict(extra="forbid")

    provider_dataset_id: int
    dataset_key: str
    dataset_display_name: str
    provider: str
    price_domain: str
    product_key: str
    product_name: str | None = None
    source_product_key: str | None = None
    source_product_name: str | None = None
    value_number: float
    unit: str
    observed_at: datetime
    known_at: datetime


class RouteEndpointOut(BaseModel):
    """route 출발·도착 지점(ADR-128)."""

    model_config = ConfigDict(extra="forbid")

    lon: float = Field(description="경도 (WGS84).")
    lat: float = Field(description="위도 (WGS84).")
    name: str | None = Field(
        default=None, description="원천이 준 지점 이름(예: KNPS 코스명 `A ~ B`의 A). 없으면 null."
    )


class RouteSummaryOut(BaseModel):
    """``kind=route`` 공개 요약(ADR-128). route가 아니면 응답에 ``route=null``."""

    model_config = ConfigDict(extra="forbid")

    geometry_source: str | None = None
    route_idx: str | None = None
    route_name: str | None = None
    mountain_name: str | None = None
    dataset_id: str | None = None
    route_type: str = Field(
        description=(
            "`hiking_course`(원천 구간을 이은 등산 코스) · `walking_course`·`cycling_course`"
            "(두루누비 걷기·자전거 코스, ADR-130) · `hiking_trail` · `trekking` 등."
        )
    )
    length_m: float | None = Field(
        default=None,
        description=(
            "route 길이(m). 등산 코스는 그린 선 전체의 WGS84 측지 길이"
            "(`shape=network`이면 갈래 포함)."
        ),
    )
    duration_minutes: int | None = Field(
        default=None,
        description=(
            "예상 소요시간(분). 출처는 `duration_basis`. `shape=network`이면 모든 갈래를 "
            "한 번씩 걷는 합이다."
        ),
    )
    duration_basis: Literal["source", "estimated"] | None = Field(
        default=None,
        description=(
            "`source`=원천 소요시간(산림청 상행시간·KNPS 가는시간 합, 두루누비 총 소요시간), "
            "`estimated`=원천에 없어 거리로 추정(18분/km). 화면에는 추정임을 표시할 것."
        ),
    )
    difficulty: Literal["easy", "moderate", "hard"] | None = Field(
        default=None,
        description="원천 등급을 옮긴 값. 원천에 등급이 없거나 척도가 불명이면 null.",
    )
    shape: Literal["path", "loop", "network"] | None = Field(
        default=None,
        description=(
            "코스 모양. `path`=한 줄, `loop`=원점 회귀, `network`=샛길·끊김이 남은 망"
            "(geometry 첫 선이 출발→도착 본선). 진행 방향이 정의된 코스(등산 코스, 두루누비 "
            "코스 중 선이 한 줄인 것)에만 있다."
        ),
    )
    start: RouteEndpointOut | None = Field(
        default=None,
        description=(
            "출발점. 등산 코스·두루누비 코스는 feature `lon`/`lat`과 같다 — 일정에 넣을 때 이 "
            "좌표를 쓴다. 진행 방향이 정의되지 않은 route(두루누비 GPX가 끊긴 코스 포함)는 null."
        ),
    )
    end: RouteEndpointOut | None = Field(
        default=None,
        description="도착점(본선의 끝). `loop`이면 출발점과 같다. 방향 미정 route는 null.",
    )


class FeatureSummary(_PublicDisplayName):
    """지도/목록용 경량 feature 표현 (bbox 조회 결과 1건)."""

    model_config = ConfigDict(extra="forbid")

    feature_id: str = Field(
        description=(
            "feature 참조 (opaque string). T-VN-32C 값 전환 이후 UUID 정본 "
            "문자열을 담는다 — 형식(legacy f_*/UUID)에 의존하지 말 것."
        ),
    )
    feature_uuid: str | None = Field(
        default=None,
        description=(
            "UUID 정본 identity 명시 필드 (ADR-068). T-VN-32C 이후 "
            "feature_id와 같은 값이다."
        ),
    )
    kind: str
    name: str
    category: str
    lon: float | None = Field(description="경도 (WGS84). coord 없으면 null.")
    lat: float | None = Field(description="위도 (WGS84).")
    marker_icon: str | None = None
    marker_color: str | None = None
    geometry: dict[str, Any] | None = Field(
        default=None,
        description="include_geometry=true일 때 route/area용 GeoJSON geometry.",
    )
    area_square_meters: float | None = Field(
        default=None,
        description="include_geometry=true이고 kind=area일 때 면적(m²).",
    )
    price_summary: list[PricePointOut] | None = Field(
        default=None,
        description="kind=price일 때 provider/domain/product series별 최신 가격 요약.",
    )
    attribute_codes: list[str] = Field(
        default_factory=list,
        description=(
            "공개 장소 속성 코드(ADR-121, 코드 오름차순). source link에서 유도한다. "
            "라벨은 `GET /v1/place-attributes` catalog를 쓴다."
        ),
    )
    route: RouteSummaryOut | None = Field(
        default=None,
        description="kind=route일 때 거리·소요시간·난이도·출발/도착 요약(ADR-128).",
    )


class FeaturesInBboxData(BaseModel):
    """``GET /features`` data payload."""

    model_config = ConfigDict(extra="forbid")

    items: list[FeatureSummary]


class FeaturesInBboxResponse(BaseModel):
    """``GET /features`` 응답 — bbox 안 feature 목록."""

    model_config = ConfigDict(extra="forbid")

    data: FeaturesInBboxData
    meta: Meta


class FeatureObservationView(BaseModel):
    """한 제공기관 entity의 현재 또는 과거 payload 관측값."""

    model_config = ConfigDict(extra="forbid")

    feature_id: str
    source_entity_key: str
    provider: str
    dataset_key: str
    source_entity_type: str
    source_entity_id: str
    first_seen_at: datetime
    entity_last_seen_at: datetime
    source_record_key: str
    raw_data: dict[str, Any]
    raw_payload_hash: str
    fetched_at: datetime
    imported_at: datetime
    observed_at: datetime
    expires_at: datetime | None
    source_role: str
    match_method: str
    confidence: int
    linked_at: datetime
    is_current: bool


class FeatureAttributeView(BaseModel):
    """Feature가 가진 공개 장소 속성 1건(ADR-121)."""

    model_config = ConfigDict(extra="forbid")

    code: str
    label: str
    group: str


class FeatureDetailResponse(_PublicDisplayName):
    """feature 단건 상세 data payload."""

    model_config = ConfigDict(extra="forbid")

    feature_id: str = Field(
        description=(
            "feature 참조 (opaque string). T-VN-32C 값 전환 이후 UUID 정본 "
            "문자열을 담는다 — 형식(legacy f_*/UUID)에 의존하지 말 것."
        ),
    )
    feature_uuid: str | None = Field(
        default=None,
        description=(
            "UUID 정본 identity 명시 필드 (ADR-068). T-VN-32C 이후 "
            "feature_id와 같은 값이다."
        ),
    )
    kind: str
    name: str
    category: str
    lon: float | None = None
    lat: float | None = None
    area_square_meters: float | None = Field(
        default=None,
        description="kind=area이고 geometry가 있으면 면적(m²).",
    )
    area_kind: str | None = Field(
        default=None,
        description=(
            "kind=area일 때 `detail.area_kind`의 사본 — 값은 `AreaKind`(national_park·"
            "protected_area·hazard_zone…). 다른 kind는 null."
        ),
    )
    route_type: str | None = Field(
        default=None,
        description="kind=route일 때 `detail.route_type`의 사본(hiking_trail…). 다른 kind는 null.",
    )
    address: dict[str, Any]
    detail: dict[str, Any]
    visitor_info: PlaceVisitorInfo | None = Field(
        default=None,
        description=(
            "방문 안내(ADR-126) — place와 TourAPI 축제(event, 소개·대표 이미지) — "
            "이용시간·휴무·주차·요금·소개·이미지(공공누리 유형별)·"
            "무장애·반려동물 동반 여부 한 줄(``pet_note``). 원천 문장 그대로다. "
            "이미지의 ``license.derivatives_allowed``가 "
            "false면(공공누리 3·4유형) 크롭·필터·재인코딩 없이 원본 비율로 표시한다. "
            "``truncated_fields``에 든 칸은 원문이 상한에서 잘렸다(\"더 보기\"는 원천으로). "
            "``freshness``는 TourAPI 상세 묶음별 받은 날·낡음이다. "
            "운영자 override가 이 값을 덮거나 굳히지 않는다(원천 소유). "
            "``unverified_images``는 공공누리 유형 미확인 이미지(국가유산, 내부 테스트 단계 한정 — "
            "운영 설정으로 끄면 비어 나온다)다. "
            "``detail.facility_info``에는 다시 싣지 않는다(이 필드가 정본)."
        ),
    )
    visitor_info_supplements: list[PlaceVisitorSupplement] = Field(
        default_factory=list,
        max_length=_VISITOR_INFO_SUPPLEMENTS_MAX,
        description=(
            "원천 방문 안내(``visitor_info``)를 덮지 않는 보조 안내 목록(ADR-131·ADR-133) — "
            "``source`` 판별 union이다. ``wikipedia``: 한국어 위키백과 문서 도입부 평문 "
            "발췌(내부 테스트 단계 — 식별자·정확 이름 일치 판정만 싣는다), 라이선스 "
            "``license``(CC BY-SA 4.0 — 공공누리 아님). ``provider``: 대표가 아닌 provider "
            "원천의 방문 안내(ADR-133 결정 3) — 한 place에 원천이 여럿일 때 대표가 아닌 "
            "원천(지금도 primary로 붙어 있고 철회되지 않은 활성 dataset)의 안내 원문이다. "
            "출처는 ``visitor_info.source``·``visitor_info.attribution``(그대로 표시), 이미지 "
            "이용 조건은 이미지마다 ``license``(공공누리)다. 순서는 위키백과 항목 먼저, 그 "
            "뒤 provider 항목(원천 dataset 순). 표시 규칙: 출처 "
            "문구(``attribution`` — 변경 표시 포함)·**보여 준 판** 링크(``revision_url``)·"
            "라이선스 링크(``license.url``)를 함께 보이고, 본문을 고쳐 쓰거나 "
            "``visitor_info.description``과 한 문단으로 합치지 않는다. 원천 소개문이 있으면 "
            "그것이 소개이고 이 안내는 별도 칸이다. 모르는 ``source``·``license.kind``의 "
            "항목은 그 항목만 표시하지 않는다(목록 전체를 버리지 않는다). 위키백과 kill "
            "switch가 꺼지면 위키백과 항목이 빠진다."
        ),
    )
    transport_ref: PlaceTransportRef | None = Field(
        default=None,
        description=(
            "기존 교통 장소의 원천 식별자(ADR-135·136). 과거 상태 id는 장소 feature_id와 "
            "다르며 Map에서 상태를 조회할 수 없다. 저장된 키가 없으면 null이다. "
            "모르는 kind는 무시한다. detail.facility_info에는 중복해서 싣지 않는다."
        ),
    )
    urls: dict[str, Any]
    legal_dong_code: str | None = None
    sido_code: str | None = None
    sigungu_code: str | None = None
    marker_icon: str | None = None
    marker_color: str | None = None
    row_revision: int = Field(
        ge=1,
        description=(
            "server-owned feature revision. 공개 장소 속성이 없으면 ETag과 같은 값이다"
            "(있으면 ETag에 속성 digest가 붙는다)."
        ),
    )
    updated_at: datetime
    curations: list[PublicCurationItemView] = Field(
        default_factory=list,
        description="이 Feature가 속한 공개 큐레이션 membership 전부.",
    )
    attributes: list[FeatureAttributeView] = Field(
        default_factory=list,
        description="이 Feature의 공개 장소 속성(ADR-121, catalog sort_order 순).",
    )
    route: RouteSummaryOut | None = Field(
        default=None,
        description="kind=route일 때 거리·소요시간·난이도·출발/도착 요약(ADR-128).",
    )
    supplements: list[PlaceSupplementGroup] = Field(
        default_factory=list,
        description=(
            "다른 기관의 자료에서 이 장소에 붙은 것(place만). 자료마다 출처(``source_name``)와 "
            "안내(``notice``)를 함께 보인다. ``is_forecast``가 true면 예측이라고 밝힌다. "
            "국가유산 경계의 도형은 ``/features/{feature_id}/boundaries``로 따로 받는다."
        ),
    )
    # T-VN-05: raw observation lineage는 공개 detail에서 제거하고 operator 표면
    # (``GET /features/{id}/sources``·observation history)으로 이동했다.


class FeatureSourcesData(BaseModel):
    """``GET /features/{feature_id}/sources`` data payload (operator, raw lineage)."""

    model_config = ConfigDict(extra="forbid")

    feature_id: str
    observations: list[FeatureObservationView]


class FeatureSourcesResponse(BaseModel):
    """``GET /features/{feature_id}/sources`` 응답 (operator 전용 raw lineage)."""

    model_config = ConfigDict(extra="forbid")

    data: FeatureSourcesData
    meta: Meta


class FeatureObservationHistoryData(BaseModel):
    """provider entity별 immutable payload history data."""

    model_config = ConfigDict(extra="forbid")

    items: list[FeatureObservationView]


class FeatureObservationHistoryResponse(BaseModel):
    """관측 payload history cursor 응답."""

    model_config = ConfigDict(extra="forbid")

    data: FeatureObservationHistoryData
    meta: Meta


InBoundsMode = Literal["items", "clusters"]

# cluster drill-down 순서 (ADR-073 D-9-2). 각 rollup 단위에서 한 단계 더 확대(zoom-in)
# 할 때 소비자가 다음에 요청할 단위. ``eupmyeondong``의 다음은 개별 feature(items)이므로
# ``None``이다. cluster_key(행정코드) + 이 단위로 결정적(deterministic) drill-down이 된다.
_CLUSTER_DRILL_DOWN: dict[ClusterUnit, ClusterUnit | None] = {
    "sido": "sigungu",
    "sigungu": "eupmyeondong",
    "eupmyeondong": None,
}


class ClusterSummary(BaseModel):
    """행정구역 rollup 클러스터 1건 (T-213c)."""

    model_config = ConfigDict(extra="forbid")

    cluster_key: str
    singleton: FeatureSummary | None = Field(
        default=None, description="한 건짜리 집계의 직접 선택용 마커. 여러 건이면 null."
    )
    feature_count: int
    lon: float
    lat: float


class InBoundsCoverage(BaseModel):
    """in-bounds 응답 완결성 기술자 (F-8 silent truncation 해소, ADR-073 D-9-2).

    ``returned``는 이 응답에 실린 항목 수(items 또는 clusters), ``limit``은 이 조회에
    적용된 ``max_items`` 상한이다. ``returned == limit`` 이고 상위 ``truncated`` 가
    참이면 경계 안에 더 많은 후보가 있으니 소비자는 zoom-in(cluster drill-down)하거나
    더 좁은 bbox로 다시 조회해야 한다.
    """

    model_config = ConfigDict(extra="forbid")

    returned: int
    limit: int


class PublicFeatureListData(BaseModel):
    """public feature 목록 data payload (ADR-073 D-9-2 지도 완결성 계약).

    ``mode``가 ``items``면 개별 feature(``items``), ``clusters``면 행정구역
    rollup(``clusters``)을 채운다(T-213c). ``truncated``는 결과가 ``max_items``
    상한에서 잘렸는지를 **명시**한다(F-8: silent truncation 해소). cluster 모드는
    결정적 ``cluster_key``(행정코드)를 노출한다. payload 해석용
    ``cluster_unit``/``drill_down_unit``은 envelope 불변식에 따라 ``meta.cluster``에
    일원화한다.
    """

    model_config = ConfigDict(extra="forbid")

    mode: InBoundsMode
    items: list[FeatureSummary] = []
    clusters: list[ClusterSummary] = []
    truncated: bool = Field(
        description="결과가 max_items 상한에서 잘렸으면 true(더 많은 후보 존재).",
    )
    coverage: InBoundsCoverage


class FeaturesInBoundsResponse(BaseModel):
    """``GET /features/in-bounds`` 응답."""

    model_config = ConfigDict(extra="forbid")

    data: PublicFeatureListData
    meta: Meta


class FeatureDetailEnvelopeResponse(BaseModel):
    """``GET /features/{feature_id}`` public envelope 응답."""

    model_config = ConfigDict(extra="forbid")

    data: FeatureDetailResponse
    meta: Meta


class PriceCardData(BaseModel):
    """``GET /features/{feature_id}/price`` data payload."""

    model_config = ConfigDict(extra="forbid")

    feature_id: str
    current: list[PricePointOut] = Field(
        description="provider/price_domain/product series별 최신 관측 1건."
    )
    history: list[PricePointOut] = Field(
        description="series를 합쳐 observed_at 내림차순으로 자른 최근 관측."
    )
    latest_at: datetime | None = None
    is_stale: bool


class FeaturePriceResponse(BaseModel):
    """``GET /features/{feature_id}/price`` 응답."""

    model_config = ConfigDict(extra="forbid")

    data: PriceCardData
    meta: Meta


class PriceSnapshotData(PriceCardData):
    """명시된 business time에서 immutable price facts를 재현한 card."""

    observed_at: datetime
    known_at: datetime


class FeaturePriceSnapshotResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: PriceSnapshotData
    meta: Meta


_POSTGRES_BIGINT_MAX = 9_223_372_036_854_775_807
_PostgresBigintRevision = Annotated[
    int,
    Field(ge=1, le=_POSTGRES_BIGINT_MAX),
    WithJsonSchema(
        {
            "type": "integer",
            "format": "int64",
            "minimum": 1,
        }
    ),
]


class FeatureBatchRequestItem(BaseModel):
    """feature batch 요청 1건."""

    model_config = ConfigDict(extra="forbid")

    feature_id: str = Field(min_length=1)
    known_row_revision: _PostgresBigintRevision | None = Field(
        default=None,
        description=(
            "소비자가 보유한 trip_card의 PostgreSQL bigint row_revision"
            "(최대 9223372036854775807). 일치하면 unchanged."
        ),
    )


class FeatureBatchRequest(BaseModel):
    """5-state feature batch 조회 요청 (service read)."""

    model_config = ConfigDict(extra="forbid")

    items: list[FeatureBatchRequestItem] = Field(min_length=1, max_length=200)
    projection: Literal["trip_card"] = Field(
        default="trip_card",
        description="서버 정의 고정 projection. raw/detail projection은 선택할 수 없다.",
    )

    @model_validator(mode="after")
    def feature_ids_must_be_unique(self) -> FeatureBatchRequest:
        feature_ids = [item.feature_id for item in self.items]
        if len(feature_ids) != len(set(feature_ids)):
            raise ValueError("items의 feature_id는 중복될 수 없습니다.")
        return self


class FeatureTripCard(_PublicDisplayName):
    """여행 일정 POI 표시에 필요한 공개-안전 고정 projection."""

    model_config = ConfigDict(extra="forbid")

    feature_id: str
    kind: str
    name: str
    category: str
    lon: float | None
    lat: float | None
    address: dict[str, Any]
    marker_icon: str | None
    marker_color: str | None
    route: RouteSummaryOut | None = Field(
        default=None,
        description=(
            "kind=route일 때 거리·소요시간·난이도·출발/도착 요약(ADR-128). 일정 항목 표시용 — "
            "row_revision이 바뀌면 함께 바뀐다."
        ),
    )


_FeatureUuidField = Field(
    default=None,
    description="UUID 정본 identity 병행 노출 (ADR-068, T-VN-32B additive).",
)


class FeatureBatchFoundItem(BaseModel):
    """공개 feature의 최신 trip_card."""

    model_config = ConfigDict(extra="forbid")

    state: Literal["found"]
    feature_id: str
    feature_uuid: str | None = _FeatureUuidField
    row_revision: _PostgresBigintRevision
    trip_card: FeatureTripCard


class FeatureBatchRetiredItem(BaseModel):
    """lifecycle tombstone이 확인된 feature."""

    model_config = ConfigDict(extra="forbid")

    state: Literal["retired"]
    feature_id: str
    feature_uuid: str | None = _FeatureUuidField
    row_revision: _PostgresBigintRevision


class FeatureBatchSuppressedItem(BaseModel):
    """존재하지만 현재 공개 projection에 없는 feature."""

    model_config = ConfigDict(extra="forbid")

    state: Literal["suppressed"]
    feature_id: str
    feature_uuid: str | None = _FeatureUuidField
    row_revision: _PostgresBigintRevision


class FeatureBatchMissingItem(BaseModel):
    """저장소에 존재하지 않는 feature."""

    model_config = ConfigDict(extra="forbid")

    state: Literal["missing"]
    feature_id: str


class FeatureBatchUnchangedItem(BaseModel):
    """소비자 revision과 동일한 공개 feature."""

    model_config = ConfigDict(extra="forbid")

    state: Literal["unchanged"]
    feature_id: str
    feature_uuid: str | None = _FeatureUuidField
    row_revision: _PostgresBigintRevision


FeatureBatchItem = Annotated[
    FeatureBatchFoundItem
    | FeatureBatchRetiredItem
    | FeatureBatchSuppressedItem
    | FeatureBatchMissingItem
    | FeatureBatchUnchangedItem,
    Field(discriminator="state"),
]


class FeatureBatchData(BaseModel):
    """feature batch 5-state data payload."""

    model_config = ConfigDict(extra="forbid")

    items: list[FeatureBatchItem]


class FeatureBatchResponse(BaseModel):
    """``POST /features/batch`` 응답."""

    model_config = ConfigDict(extra="forbid")

    data: FeatureBatchData
    meta: Meta


class FeatureSearchData(BaseModel):
    """사용자 feature 검색 data payload."""

    model_config = ConfigDict(extra="forbid")

    items: list[FeatureSummary]


class FeatureSearchResponse(BaseModel):
    """``GET /features/search`` 응답."""

    model_config = ConfigDict(extra="forbid")

    data: FeatureSearchData
    meta: Meta


FeatureSearchErrorCode = Literal[
    "VALIDATION_ERROR",
    "FEATURE_SEARCH_CURSOR_INVALID",
    "FEATURE_SEARCH_CURSOR_VERSION_UNSUPPORTED",
    "FEATURE_SEARCH_CURSOR_TAMPERED",
    "CURSOR_QUERY_MISMATCH",
]


class FeatureSearchProblem(ProblemDetail):
    """Feature search request/cursor typed RFC7807 422."""

    code: FeatureSearchErrorCode


class AreaContainedFeaturesData(BaseModel):
    """``GET /features/{feature_id}/contained-features`` data payload."""

    model_config = ConfigDict(extra="forbid")

    area_feature_id: str
    area_square_meters: float | None = None
    items: list[FeatureSummary]


class AreaContainedFeaturesResponse(BaseModel):
    """area feature 안에 포함된 point feature 목록 응답."""

    model_config = ConfigDict(extra="forbid")

    data: AreaContainedFeaturesData
    meta: Meta


class ContainingAreaSummary(_PublicDisplayName):
    """점(또는 feature 대표점)을 덮는 공개 area 1건."""

    model_config = ConfigDict(extra="forbid")

    feature_id: str = Field(description="area feature 참조 (UUID 정본 문자열).")
    feature_uuid: str | None = None
    name: str
    category: str
    area_kind: str = Field(
        description=(
            "area 종류(`AreaKind`). `national_park`(국립공원)·`protected_area`(보호지역)·"
            "`hazard_zone`(위험지역 — 소비자는 경고 표시) 등. **열린 집합** — 모르는 값은 일반 "
            "area로 다룬다."
        ),
    )
    boundary_source: str | None = None
    area_square_meters: float = Field(ge=0, description="측지 면적(m²).")
    marker_icon: str | None = None
    marker_color: str | None = None


class ContainingAreasData(BaseModel):
    """``GET /features/containing-areas``·``/features/{feature_id}/containing-areas`` data."""

    model_config = ConfigDict(extra="forbid")

    lon: float | None = Field(
        description=(
            "조회한 점의 경도(WGS84). feature 기준 조회에서 대표 좌표가 없으면 null"
            "(items는 빈 목록)."
        ),
    )
    lat: float | None = Field(description="조회한 점의 위도(WGS84). lon과 함께 null.")
    feature_id: str | None = Field(
        default=None,
        description="feature 기준 조회일 때 그 feature(UUID 정본). 점 조회면 null.",
    )
    items: list[ContainingAreaSummary] = Field(
        description="점을 덮는 area — 작은 면(가장 구체적인 구역) 먼저. 경계 위 점도 포함.",
    )


class ContainingAreasResponse(BaseModel):
    """점을 덮는 공개 area 목록 응답 (``contained-features``의 역방향)."""

    model_config = ConfigDict(extra="forbid")

    data: ContainingAreasData
    meta: Meta


class RailStationPlace(BaseModel):
    """transport 역 키 하나에 대응하는 공개 역 장소."""

    model_config = ConfigDict(extra="forbid")

    identity_key: str = Field(
        description="요청한 transport 역 키(`transport_ref.lines[].identity_key`)"
    )
    feature_id: str
    name: str
    lon: float | None
    lat: float | None


class RailStationPlacesData(BaseModel):
    """``GET /features/rail-stations`` data."""

    model_config = ConfigDict(extra="forbid")

    items: list[RailStationPlace] = Field(
        description=(
            "공개 장소를 찾은 키만 담는다. 없는 키는 빠진다. "
            "같은 역의 여러 노선 키는 같은 feature_id다."
        )
    )


class RailStationPlacesResponse(BaseModel):
    """``GET /features/rail-stations`` 응답."""

    model_config = ConfigDict(extra="forbid")

    data: RailStationPlacesData
    meta: Meta


class NearbyTargetSummary(BaseModel):
    """주변 조회 기준 public target summary."""

    model_config = ConfigDict(extra="forbid")

    external_system: str
    target_key: str
    lon: float
    lat: float


class NearbyFeatureSummary(_PublicDisplayName):
    """POI/cache target 주변 public feature summary."""

    model_config = ConfigDict(extra="forbid")

    feature_id: str
    feature_uuid: str | None = Field(
        default=None,
        description="UUID 정본 identity 병행 노출 (ADR-068, T-VN-32B additive).",
    )
    kind: str
    name: str
    category: str
    lon: float
    lat: float
    distance_m: float
    attribute_codes: list[str] = Field(
        default_factory=list,
        description=(
            "공개 장소 속성 코드(ADR-121, 코드 오름차순). source link에서 유도한다. "
            "라벨은 `GET /v1/place-attributes` catalog를 쓴다."
        ),
    )
    route: RouteSummaryOut | None = Field(
        default=None,
        description="kind=route일 때 거리·소요시간·난이도·출발/도착 요약(ADR-128).",
    )


class FeaturesNearbyByTargetData(BaseModel):
    """``GET /features/nearby/by-target`` data payload."""

    model_config = ConfigDict(extra="forbid")

    target: NearbyTargetSummary
    items: list[NearbyFeatureSummary]


class FeaturesNearbyByTargetResponse(BaseModel):
    """``GET /features/nearby/by-target`` 응답."""

    model_config = ConfigDict(extra="forbid")

    data: FeaturesNearbyByTargetData
    meta: Meta


class NearbyOriginSummary(BaseModel):
    """좌표 기준 주변 조회 origin summary (입력 echo, T-213b)."""

    model_config = ConfigDict(extra="forbid")

    lon: float
    lat: float
    radius_m: float


class FeaturesNearbyData(BaseModel):
    """``GET /features/nearby`` data payload."""

    model_config = ConfigDict(extra="forbid")

    origin: NearbyOriginSummary
    items: list[NearbyFeatureSummary]


class FeaturesNearbyResponse(BaseModel):
    """``GET /features/nearby`` 응답 (좌표 중심 반경)."""

    model_config = ConfigDict(extra="forbid")

    data: FeaturesNearbyData
    meta: Meta


def _nearby_target(target: PoiCacheTarget) -> NearbyTargetSummary:
    return NearbyTargetSummary(
        external_system=target.external_system,
        target_key=target.target_key,
        lon=target.lon,
        lat=target.lat,
    )


def _resolve_cluster_unit(cluster_unit: ClusterUnit | None, zoom: int | None) -> ClusterUnit | None:
    """명시 ``cluster_unit``이 우선. 없으면 ``zoom``으로 유도(T-213c).

    zoom ≤7=sido / ≤10=sigungu / ≤13=eupmyeondong / ≥14=개별 feature(None).
    """
    if cluster_unit is not None:
        return cluster_unit
    if zoom is None:
        return None
    if zoom <= 7:
        return "sido"
    if zoom <= 10:
        return "sigungu"
    if zoom <= 13:
        return "eupmyeondong"
    return None


def _public_detail(detail: dict[str, Any]) -> dict[str, Any]:
    """공개 detail projection — provider raw passthrough(``payload``)를 벗겨낸다.

    T-VN-05: kind-discriminated typed DTO의 공개-안전 필드만 남기고, 자유형
    provider raw subset(MOIS ``payload`` 등)은 공개 표면에서 제외한다. DB 컬럼과
    ETL이 쓰는 값은 그대로 두고 **읽기 projection에서만** 제거한다.
    """
    return {key: value for key, value in detail.items() if key not in _PUBLIC_DETAIL_STRIPPED_KEYS}


def _route_out(summary: route_summary_repo.PublicRouteSummary) -> RouteSummaryOut:
    basis = summary.duration_basis
    shape = summary.shape
    difficulty = summary.difficulty
    return RouteSummaryOut(
        geometry_source=summary.geometry_source,
        route_idx=summary.route_idx,
        route_name=summary.route_name,
        mountain_name=summary.mountain_name,
        dataset_id=summary.dataset_id,
        route_type=summary.route_type,
        length_m=summary.length_m,
        duration_minutes=summary.duration_minutes,
        duration_basis=basis if basis in ("source", "estimated") else None,
        difficulty=difficulty if difficulty in ("easy", "moderate", "hard") else None,
        shape=shape if shape in ("path", "loop", "network") else None,
        start=(
            RouteEndpointOut(lon=summary.start[0], lat=summary.start[1], name=summary.start_name)
            if summary.start is not None
            else None
        ),
        end=(
            RouteEndpointOut(lon=summary.end[0], lat=summary.end[1], name=summary.end_name)
            if summary.end is not None
            else None
        ),
    )


async def _attach_route_summaries[
    RouteCarrier: (FeatureSummary, NearbyFeatureSummary, FeatureDetailResponse)
](
    session: AsyncSession, items: list[RouteCarrier]
) -> list[RouteCarrier]:
    """``kind=route`` 항목에 공개 route 요약을 붙인다 — 페이지당 조회 1회(ADR-128)."""
    route_ids = [item.feature_id for item in items if item.kind == "route"]
    if not route_ids:
        return items
    summaries = await route_summary_repo.list_public_route_summaries(session, route_ids)
    return [
        item.model_copy(update={"route": _route_out(summaries[item.feature_id])})
        if item.feature_id in summaries
        else item
        for item in items
    ]


def _with_trip_card_route(
    item: FeatureBatchItem, summary: route_summary_repo.PublicRouteSummary | None
) -> FeatureBatchItem:
    """found item의 trip_card에 route 요약을 싣는다(ADR-128). 다른 상태는 그대로."""
    if summary is None or not isinstance(item, FeatureBatchFoundItem):
        return item
    return item.model_copy(
        update={"trip_card": item.trip_card.model_copy(update={"route": _route_out(summary)})}
    )


#: event 읽기 투영(축제 visitor_info) 판. 투영 규칙이 바뀌면 올린다 — ETag가 바뀐다.
#: v2(2026-11-29): 소개문 상한 초과를 ``truncated_fields``로 표시한다.
#: v3(2026-11-29): 대표 이미지를 공공누리 제0·2·4유형 코드로도 읽는다(종전 1·3 이름만).
_EVENT_VISITOR_INFO_PROJECTION: Final = "event-visitor-info-v3"


def _event_projection_digest(digest: str | None) -> str:
    """속성 digest(없으면 빈 값)에 event 투영 판을 섞은 16자 hex."""
    return hashlib.sha256(
        f"{digest or ''}|{_EVENT_VISITOR_INFO_PROJECTION}".encode()
    ).hexdigest()[:16]


#: 유형 미확인 이미지를 공개에서 감춘 읽기 투영 판 — 설정을 끄면 저장값(row_revision)은 그대로인데
#: 본문이 바뀌므로 ETag에 섞는다(배포 전 캐시 304가 감춘 본문을 가리지 않게).
_UNVERIFIED_IMAGES_OFF_PROJECTION: Final = "unverified-images-off-v1"


@functools.cache
def _unverified_images_allowed() -> bool:
    """``KOR_TRAVEL_MAP_ALLOW_UNVERIFIED_HERITAGE_IMAGES``(ADR-126 개정 2026-11-29).

    컨테이너 env는 기동 뒤 바뀌지 않으므로 프로세스에 한 번 읽는다. 끄면 다음 적재를 기다리지 않고
    공개 상세에서 바로 ``unverified_images``가 빠진다(저장값은 다음 국가유산 적재가 지운다).
    """
    return KorTravelMapSettings().allow_unverified_heritage_images


def _unverified_images_off_digest(digest: str | None) -> str:
    """속성 digest(없으면 빈 값)에 '유형 미확인 이미지 감춤' 투영 판을 섞은 16자 hex."""
    return hashlib.sha256(
        f"{digest or ''}|{_UNVERIFIED_IMAGES_OFF_PROJECTION}".encode()
    ).hexdigest()[:16]


def _public_visitor_info(info: PlaceVisitorInfo) -> PlaceVisitorInfo | None:
    """공개 투영 — 설정이 꺼져 있으면 유형 미확인 이미지를 뺀다(빼고 남는 것이 없으면 None).

    공개 ``GET /v1/features/{id}``만 이 투영을 거친다. 관리자·service-admin 상세(``admin_features``
    ``_detail_response``·``service_admin_features_detail``)는 인증된 운영자 화면이라 저장값
    (``detail.facility_info.visitor_info``)을 그대로 보인다 — 끈 뒤 저장값이 실제로 지워졌는지
    확인하는 자리이기도 하다(ADR-126 개정의 예외). Map은 이미지 호스트를 제한하지 않는다 —
    표시 호스트 허용은 소비자(PinVi) 몫이다.
    """
    if not info.unverified_images or _unverified_images_allowed():
        return info
    stripped = info.model_copy(
        update={
            "unverified_images": [],
            # 감춘 목록의 잘림 표시도 함께 뺀다(없는 칸을 "잘렸다"고 말하지 않게).
            "truncated_fields": [
                name for name in info.truncated_fields if name != "unverified_images"
            ],
        }
    )
    return None if stripped.is_empty() else stripped


#: 관광사진 갤러리 이미지를 공개에서 뺀 읽기 투영 판(ADR-130 결정 8 읽기 kill switch) — 저장 표는
#: 그대로인데 본문이 바뀌므로 place ETag에 섞는다(국가유산 유형 미확인 이미지 감춤과 같은 패턴).
_GALLERY_OFF_PROJECTION: Final = "gallery-images-off-v1"


@functools.cache
def _gallery_images_public() -> bool:
    """``KOR_TRAVEL_MAP_TOURAPI_PHOTO_GALLERY_PUBLIC_ENABLED``(ADR-130 결정 8).

    컨테이너 env는 기동 뒤 바뀌지 않으므로 프로세스에 한 번 읽는다. 끄면 공개 상세가 갤러리 표를
    읽지 않고(저장값은 그대로, dagster kill switch와 별개) 바로 원천 이미지만 낸다.
    """
    return KorTravelMapSettings().tourapi_photo_gallery_public_enabled


def _gallery_off_digest(digest: str | None) -> str:
    """속성·투영 digest(없으면 빈 값)에 '관광사진 감춤' 투영 판을 섞은 16자 hex."""
    return hashlib.sha256(f"{digest or ''}|{_GALLERY_OFF_PROJECTION}".encode()).hexdigest()[:16]


def _gallery_digest(digest: str | None, gallery_digest: str | None) -> str | None:
    """속성·투영 digest에 관광사진 digest를 섞은 16자 hex(갤러리가 없으면 입력 그대로)."""
    if gallery_digest is None:
        return digest
    return hashlib.sha256(f"{digest or ''}|gallery:{gallery_digest}".encode()).hexdigest()[:16]


def _visitor_info_with_gallery(
    info: PlaceVisitorInfo | None, gallery: Sequence[place_gallery_repo.PlaceGalleryImage]
) -> PlaceVisitorInfo | None:
    """원천 방문 안내 이미지 뒤에 관광사진 이미지를 잇는다(ADR-130 결정 8).

    저장 행이 모델에 맞지 않으면(쓰기 경로가 정본이라 없어야 한다) 그 행만 빼고 경고한다 — 공개
    응답을 500으로 깨지 않는다.
    """
    images: list[PlaceImage] = []
    for item in gallery:
        try:
            images.append(
                gallery_place_image(
                    image_url=item.image_url, title=item.title, photographer=item.photographer
                )
            )
        except ValidationError:
            _LOGGER.warning(
                "관광사진 저장 행이 모델에 맞지 않아 뺀다: gallery_content_id=%s",
                item.gallery_content_id,
            )
    return with_gallery_images(info, images)


def _wikipedia_enabled(request: Request) -> bool:
    """ADR-131 kill switch. lifespan이 읽어 둔 값, 없으면(시험 등) 설정을 직접 읽는다."""
    enabled = getattr(request.app.state, "wikipedia_enabled", None)
    if isinstance(enabled, bool):
        return enabled
    return KorTravelMapSettings().wikipedia_enabled


def _supplement_digest(digest: str | None, supplement_digest: str) -> str:
    """속성 digest(없으면 빈 값)에 보조 안내 판 digest를 섞은 16자 hex."""
    return hashlib.sha256(f"{digest or ''}|{supplement_digest}".encode()).hexdigest()[:16]


def _visitor_info_supplements(
    wikipedia: wikipedia_repo.WikipediaSupplementRead | None,
    secondary: secondary_visitor_repo.SecondaryVisitorInfoRead | None,
) -> list[PlaceVisitorSupplement]:
    """공개 보조 안내 목록 — 위키백과 항목 먼저, 그 뒤 보조 provider 원천(dataset key 순).

    provider 항목도 대표 안내와 같은 공개 투영(유형 미확인 이미지 감춤)을 거치고, 거친 뒤 빈 항목은
    뺀다. 합쳐서 상한(10)에서 자른다.
    """
    items: list[PlaceVisitorSupplement] = []
    if wikipedia is not None:
        items.append(wikipedia.supplement)
    if secondary is not None:
        for entry in secondary.items:
            projected = _public_visitor_info(entry.visitor_info)
            if projected is None or projected.is_empty():
                continue
            items.append(ProviderVisitorSupplement(source="provider", visitor_info=projected))
    return items[:_VISITOR_INFO_SUPPLEMENTS_MAX]


def _split_visitor_info(
    kind: str, detail: dict[str, Any], raw_payload: object = None
) -> tuple[dict[str, Any], PlaceVisitorInfo | None]:
    """place detail에서 방문 안내를 떼어 typed로 돌려준다(ADR-126, 공개 정본은 typed 필드 하나).

    저장값은 ``PlaceDetail`` 검증을 거쳐 들어왔으므로 맞지 않는 모양은 없어야 한다. 그래도 맞지
    않으면 공개 응답을 500으로 깨지 않고 방문 안내만 비우고 경고를 남긴다(쓰기 경로가 정본이다).
    TourAPI 축제(event)는 공개에서 벗기는 ``payload``의 소개·대표 이미지를 typed로 낸다.
    """
    if kind == "event":
        payload = raw_payload if isinstance(raw_payload, dict) else {}
        return detail, festival_visitor_info(payload)
    facility = detail.get("facility_info")
    if kind != "place" or not isinstance(facility, dict) or VISITOR_INFO_KEY not in facility:
        return detail, None
    rest = {key: value for key, value in facility.items() if key != VISITOR_INFO_KEY}
    info: PlaceVisitorInfo | None
    try:
        info = _public_visitor_info(PlaceVisitorInfo.model_validate(facility[VISITOR_INFO_KEY]))
    except ValidationError as exc:
        _LOGGER.warning(
            "공개 상세 visitor_info가 모델에 맞지 않아 비운다: feature_id=%s errors=%d",
            detail.get("feature_id"),
            exc.error_count(),
        )
        info = None
    return {**detail, "facility_info": rest}, info


_TRANSPORT_REF_ADAPTER: Final[TypeAdapter[PlaceTransportRef]] = TypeAdapter(PlaceTransportRef)


def _split_transport_ref(
    kind: str, detail: dict[str, Any]
) -> tuple[dict[str, Any], PlaceTransportRef | None]:
    """place detail에서 transport 조회 키를 떼어 typed로 돌려준다(공개 정본은 typed 필드 하나).

    저장값은 ``PlaceDetail`` 검증을 거쳐 들어왔으므로 맞지 않는 모양은 없어야 한다. 그래도 맞지
    않으면 공개 응답을 500으로 깨지 않고 키만 비우고 경고를 남긴다(``visitor_info``와 같은 규칙).
    """
    facility = detail.get("facility_info")
    if kind != "place" or not isinstance(facility, dict) or TRANSPORT_REF_KEY not in facility:
        return detail, None
    rest = {key: value for key, value in facility.items() if key != TRANSPORT_REF_KEY}
    ref: PlaceTransportRef | None
    try:
        ref = _TRANSPORT_REF_ADAPTER.validate_python(facility[TRANSPORT_REF_KEY])
    except ValidationError as exc:
        _LOGGER.warning(
            "공개 상세 transport_ref가 모델에 맞지 않아 비운다: feature_id=%s errors=%d",
            detail.get("feature_id"),
            exc.error_count(),
        )
        ref = None
    return {**detail, "facility_info": rest}, ref


def _detail_from_row(row: dict[str, Any]) -> FeatureDetailResponse:
    # T-VN-32C PR-2 — 응답 feature_id 값은 UUID 정본. 내부 키는 호출부가 치환
    # 전 row의 legacy 값을 쓴다.
    detail, visitor_info = _split_visitor_info(
        row["kind"], _public_detail(row["detail"]), row["detail"].get("payload")
    )
    detail, transport_ref = _split_transport_ref(row["kind"], detail)
    return FeatureDetailResponse(
        feature_id=response_feature_id(row),
        feature_uuid=row.get("feature_uuid"),
        kind=row["kind"],
        name=row["name"],
        category=row["category"],
        lon=row["lon"],
        lat=row["lat"],
        area_square_meters=row.get("area_square_meters"),
        area_kind=(row["detail"] or {}).get("area_kind") if row["kind"] == "area" else None,
        route_type=(row["detail"] or {}).get("route_type") if row["kind"] == "route" else None,
        address=row["address"],
        detail=detail,
        visitor_info=visitor_info,
        transport_ref=transport_ref,
        urls=row["urls"],
        legal_dong_code=row["legal_dong_code"],
        sido_code=row["sido_code"],
        sigungu_code=row["sigungu_code"],
        marker_icon=row["marker_icon"],
        marker_color=row["marker_color"],
        row_revision=row["row_revision"],
        updated_at=row["updated_at"],
    )


def _wellformed_refs(refs: Sequence[str]) -> list[str]:
    """형식 계약을 통과하는 참조만 남긴다 — batch per-item 격리용 (리뷰 M1).

    형식 위반(공백 패딩/길이 초과) 참조는 해석 대상에서 빠져 원문 그대로
    조회에 흘러가고, 종전과 동일하게 해당 item만 missing/no_data가 된다.
    """
    valid: list[str] = []
    for ref in refs:
        try:
            feature_identity.validate_feature_ref(ref)
        except feature_identity.FeatureIdentityRefError:
            continue
        valid.append(ref)
    return valid


def _batch_item_from_row(
    row: feature_repo.FeatureBatchItemRow,
    *,
    echo_feature_id: str | None = None,
) -> FeatureBatchItem:
    # T-VN-32C — batch item feature_id는 **요청 표기 echo**다. 조회는 경계
    # 해석된 legacy 키로 하되, 응답 키는 소비자(PinVi)가 보낸 문자열을
    # 그대로 되돌린다(identity_projection 모듈 docstring의 echo 예외).
    feature_id = echo_feature_id if echo_feature_id is not None else row.feature_id
    if row.state == "missing":
        return FeatureBatchMissingItem(state="missing", feature_id=feature_id)
    if row.row_revision is None:
        raise RuntimeError(f"{row.state} batch item has no row_revision")
    if row.state == "found":
        if row.trip_card is None:
            raise RuntimeError("found batch item has no trip_card")
        # trip_card.feature_id도 item echo와 정렬한다 — PinVi가
        # `trip_card.feature_id == item.feature_id` 등식을 런타임 강제하므로
        # (kor_travel_map.py _decode_feature_trip_card) legacy 잔존 시 UUID
        # 참조 요청이 계약 오류로 파손된다 (적대 리뷰 F1).
        trip_card = dict(row.trip_card)
        trip_card["feature_id"] = feature_id
        return FeatureBatchFoundItem(
            state="found",
            feature_id=feature_id,
            feature_uuid=row.feature_uuid,
            row_revision=row.row_revision,
            trip_card=FeatureTripCard.model_validate(trip_card),
        )
    if row.state == "retired":
        return FeatureBatchRetiredItem(
            state="retired",
            feature_id=feature_id,
            feature_uuid=row.feature_uuid,
            row_revision=row.row_revision,
        )
    if row.state == "suppressed":
        return FeatureBatchSuppressedItem(
            state="suppressed",
            feature_id=feature_id,
            feature_uuid=row.feature_uuid,
            row_revision=row.row_revision,
        )
    if row.state == "unchanged":
        return FeatureBatchUnchangedItem(
            state="unchanged",
            feature_id=feature_id,
            feature_uuid=row.feature_uuid,
            row_revision=row.row_revision,
        )
    assert_never(row.state)


async def _public_feature_row(
    session: AsyncSession,
    feature_id: str,
) -> dict[str, Any] | None:
    """공개 feature row 1건 — ADR-067 단일 공개 projection + notice 계보 조건.

    공개 여부 술어는 ``feature.public_features`` VIEW(alembic 0059) 한 곳에만
    있고 본 라우터는 재구현하지 않는다(F-1 재발 방지). notice는 추가로
    active/latest 계보 조건(``public_active_notice_feature_identities`` —
    T-VN-32B dual: legacy id·UUID 정본 쌍 반환)을 통과해야 한다. 비공개면
    ``None``.
    """
    row = await feature_repo.get_public_feature_row(session, feature_id)
    if row is None:
        return None
    if row.get("kind") != "notice":
        return row
    visible_identities = await feature_repo.public_active_notice_feature_identities(
        session,
        [str(row["feature_id"])],
    )
    if str(row["feature_id"]) not in visible_identities:
        return None
    return row


async def _public_feature_row_or_404(
    session: AsyncSession,
    feature_id: str,
    *,
    display_ref: str | None = None,
) -> dict[str, Any]:
    """공개 row 조회 또는 404. ``display_ref``는 404 메시지에 노출할 원본 참조.

    T-VN-32B 경계 해석 뒤 내부 전달은 정본 키(``feature_id``)로 하되, 오류
    메시지는 소비자가 보낸 참조 문자열을 그대로 되돌려준다.
    """
    row = await _public_feature_row(session, feature_id)
    if row is None:
        shown = display_ref if display_ref is not None else feature_id
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"feature 없음: {shown!r}",
        )
    return row


def _curation_item_view(row: curation_repo.CurationItem) -> PublicCurationItemView:
    # T-VN-32C PR-2 — curations.py 공개 표면과 같은 뷰 모델: feature 참조를
    # UUID 정본으로 통일해 상세/목록 혼합 포맷을 막는다 (원자 릴리스 게이트).
    view = PublicCurationItemView.model_validate(row, from_attributes=True)
    return view.model_copy(update={"feature_id": curation_item_response_feature_id(row)})


def _observation_view(
    row: observation_repo.FeatureObservation,
) -> FeatureObservationView:
    return FeatureObservationView.model_validate(row, from_attributes=True)


def _price_point_out(point: price_repo.PricePoint) -> PricePointOut:
    return PricePointOut(
        provider_dataset_id=point.provider_dataset_id,
        dataset_key=point.dataset_key,
        dataset_display_name=point.dataset_display_name,
        provider=point.provider,
        price_domain=point.price_domain,
        product_key=point.product_key,
        product_name=point.product_name,
        source_product_key=point.source_product_key,
        source_product_name=point.source_product_name,
        value_number=float(point.value_number),
        unit=point.unit,
        observed_at=point.observed_at,
        known_at=point.known_at,
    )


# ── 라우터 ───────────────────────────────────────────────────────────


@router.get(
    "",
    response_model=FeaturesInBboxResponse,
    summary="bbox 안 feature 목록 (지도 뷰포트)",
    description=(
        "주어진 경계 상자(WGS84) 안의 feature 경량 표현 list. ``coord``의 GIST "
        "인덱스를 사용하는 공간 조회 (ADR-012). ``kind`` 반복 파라미터로 종류 "
        "필터 (예: ``?kind=place&kind=event``). 공개 feature만 반환한다 "
        "(ADR-067 ``public_features`` projection — 비공개/삭제 feature 제외)."
    ),
)
async def list_features_in_bbox(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_public_read_session)],
    min_lon: Annotated[float, Query(description="bbox 최소 경도 (WGS84).")],
    min_lat: Annotated[float, Query(description="bbox 최소 위도.")],
    max_lon: Annotated[float, Query(description="bbox 최대 경도.")],
    max_lat: Annotated[float, Query(description="bbox 최대 위도.")],
    kind: Annotated[
        list[str] | None,
        Query(description="feature kind 필터 (반복 가능). 미지정 시 전체."),
    ] = None,
    category: Annotated[
        list[str] | None,
        Query(description="category code 필터 (반복 가능). 미지정 시 전체."),
    ] = None,
    provider: Annotated[
        list[str] | None,
        Query(
            description=(
                "primary provider(소스) 필터 (반복 가능). 미지정 시 전체. "
                "source_role='primary' 기준."
            ),
        ),
    ] = None,
    page_size: Annotated[int, Query(ge=1, le=500, description="페이지 크기.")] = 100,
    cursor: Annotated[str | None, Query()] = None,
    include_geometry: Annotated[
        bool,
        Query(description="route/area 지도 표시용 GeoJSON geometry 포함 여부."),
    ] = False,
    attribute: AttributeQuery = None,
) -> FeaturesInBboxResponse:
    started_at = perf_counter()
    if min_lon > max_lon or min_lat > max_lat:
        # 422 (Unprocessable) — starlette 버전별 상수명 변경 회피 위해 정수 리터럴.
        raise HTTPException(
            status_code=422,
            detail="bbox min 좌표가 max보다 큽니다 (min_lon≤max_lon, min_lat≤max_lat).",
        )
    attributes = await resolve_attribute_filter(session, attribute, public=True)
    try:
        rows = await feature_repo.features_in_bbox(
            session,
            min_lon=min_lon,
            min_lat=min_lat,
            max_lon=max_lon,
            max_lat=max_lat,
            kinds=kind,
            categories=category,
            providers=provider,
            limit=page_size + 1,
            cursor=cursor,
            include_geometry=include_geometry,
            # 지도에서는 오래된 가격도 숨기지 않고 observed_at과 함께 내려 UI가
            # KST 날짜 기준으로 명확히 "과거" 표시한다. 값 은폐는 갱신 장애를
            # 다시 보이지 않게 만들므로 price card의 current 지평선과 분리한다.
            price_stale_hide_days=None,
            attributes=attributes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    page_rows = rows[:page_size]
    # cursor는 keyset 술어와 **같은 축**이어야 한다. T-VN-39 재키 뒤 그 축은 uuid이고
    # (`CAST(:cursor_feature_id AS uuid)`), 드라이버는 그 컬럼을 `uuid.UUID` 객체로
    #준다 — 커서는 JSON이므로 경계에서 문자열로 고정한다.
    next_cursor = (
        feature_repo.encode_bbox_cursor(str(page_rows[-1]["feature_id"]))
        if len(rows) > page_size and page_rows
        else None
    )
    items = [FeatureSummary(**uuid_substituted_row(row)) for row in page_rows]
    items = await _attach_route_summaries(session, items)
    return FeaturesInBboxResponse(
        data=FeaturesInBboxData(items=items),
        meta=make_meta(
            request,
            started_at=started_at,
            page_size=page_size,
            next_cursor=next_cursor,
        ),
    )


@router.get(
    "/in-bounds",
    response_model=FeaturesInBoundsResponse,
    summary="bbox 안 feature 목록 (public envelope)",
    responses={
        422: {
            "model": ProblemDetail,
            "description": (
                "요청 값 오류 — bbox, 장소 속성, 선택자(`match`·`exclude` 문법·kind·분류 코드·"
                "개수·길이 상한, 옛 `kind`·`category`와 혼용). `code`는 `VALIDATION_ERROR`이고 "
                "`details`에 사유별 키가 실린다: `invalid_selectors`·`unknown_kinds`·"
                "`unknown_categories`(값 목록), 개수 상한 `parameter`(`match`|`exclude`)·"
                "`max_items`·`received`, 길이 상한(25자, 원문은 되돌리지 않는다) `parameter`·"
                "`max_length`, 혼용 `conflicting_parameters`."
            ),
        }
    },
)
async def list_public_features_in_bounds(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_public_read_session)],
    min_lon: Annotated[float, Query(description="bbox 최소 경도 (WGS84).")],
    min_lat: Annotated[float, Query(description="bbox 최소 위도.")],
    max_lon: Annotated[float, Query(description="bbox 최대 경도.")],
    max_lat: Annotated[float, Query(description="bbox 최대 위도.")],
    kind: Annotated[
        list[str] | None,
        Query(
            description=(
                "feature kind 반복 필터(옛 계열 — `match`로 대체 중, ADR-134). `category`와 "
                "AND로 묶인다. `match`·`exclude`와 섞으면 422."
            ),
        ),
    ] = None,
    category: Annotated[
        list[str] | None,
        Query(
            description=(
                "category code 반복 필터(옛 계열 — 정확 일치, `match`의 `<kind>:<코드>`로 대체 "
                "중, ADR-134). `match`·`exclude`와 섞으면 422."
            ),
        ),
    ] = None,
    match: MatchQuery = None,
    exclude: ExcludeQuery = None,
    provider: Annotated[
        list[str] | None,
        Query(
            description=(
                "primary provider(소스) 반복 필터. 개별 feature 응답과 클러스터 "
                "rollup 응답 모두에 적용된다(미지정 시 술어 단락 — bbox 인덱스 조회 "
                "무영향)."
            ),
        ),
    ] = None,
    zoom: Annotated[int | None, Query(ge=0, le=24)] = None,
    cluster_unit: Annotated[
        ClusterUnit | None,
        Query(description="행정구역 rollup 단위. 미지정 시 zoom으로 유도."),
    ] = None,
    max_items: Annotated[int, Query(ge=1, le=2000)] = 1000,
    include_geometry: Annotated[
        bool,
        Query(
            description=(
                "route/area 지도 표시용 GeoJSON geometry 포함 여부. 개별 feature "
                "응답(non-clustered)에만 적용되며, cluster_unit이 해석되면(zoom으로 "
                "유도 포함) 클러스터 응답에는 무시된다."
            )
        ),
    ] = False,
    attribute: AttributeQuery = None,
) -> FeaturesInBoundsResponse:
    started_at = perf_counter()
    if min_lon > max_lon or min_lat > max_lat:
        raise HTTPException(
            status_code=422,
            detail="bbox min 좌표가 max보다 큽니다 (min_lon≤max_lon, min_lat≤max_lat).",
        )
    # 선택자는 DB를 읽지 않고 검증한다(카탈로그는 코드 상수). item·cluster 두 모드가 같은
    # 술어 조각을 쓰고(ADR-134), 적용한 선택자를 두 모드 모두 ``meta.feature_match``로 되돌린다.
    feature_match = resolve_feature_match(
        match, exclude, legacy_kind=kind, legacy_category=category
    )
    feature_match_echo = (
        FeatureMatchMeta(**feature_match.echo()) if feature_match is not None else None
    )
    # 장소 속성 필터는 item·cluster 두 모드에 같이 걸린다(공간 후보 universe가 같다).
    attributes = await resolve_attribute_filter(session, attribute, public=True)
    resolved_unit = _resolve_cluster_unit(cluster_unit, zoom)
    if resolved_unit is not None:
        # max_items+1을 요청해 상한 초과 여부(truncated)를 명시적으로 판정한다
        # (F-8: silent truncation 해소). 초과분은 결정적 ORDER BY(feature_count
        # DESC, cluster_key)로 잘라 상위 max_items개만 남긴다.
        clusters_raw = await feature_repo.cluster_features_in_bbox(
            session,
            min_lon=min_lon,
            min_lat=min_lat,
            max_lon=max_lon,
            max_lat=max_lat,
            cluster_unit=resolved_unit,
            kinds=kind,
            categories=category,
            providers=provider,
            limit=max_items + 1,
            attributes=attributes,
            feature_match=feature_match,
        )
        truncated = len(clusters_raw) > max_items
        clusters = [ClusterSummary(**c) for c in clusters_raw[:max_items]]
        return FeaturesInBoundsResponse(
            data=PublicFeatureListData(
                mode="clusters",
                items=[],
                clusters=clusters,
                truncated=truncated,
                coverage=InBoundsCoverage(returned=len(clusters), limit=max_items),
            ),
            meta=make_meta(
                request,
                started_at=started_at,
                cluster_unit=resolved_unit,
                cluster_drill_down_unit=_CLUSTER_DRILL_DOWN[resolved_unit],
                feature_match=feature_match_echo,
            ),
        )
    # items 모드도 max_items+1로 truncated를 판정한다. include_geometry는
    # membership을 바꾸지 않고 geometry 직렬화만 제어한다(F-8 / ADR-073 D-9-3).
    rows = await feature_repo.features_in_bbox(
        session,
        min_lon=min_lon,
        min_lat=min_lat,
        max_lon=max_lon,
        max_lat=max_lat,
        kinds=kind,
        categories=category,
        providers=provider,
        limit=max_items + 1,
        include_geometry=include_geometry,
        price_stale_hide_days=None,
        attributes=attributes,
        feature_match=feature_match,
    )
    truncated = len(rows) > max_items
    items = [FeatureSummary(**uuid_substituted_row(row)) for row in rows[:max_items]]
    items = await _attach_route_summaries(session, items)
    return FeaturesInBoundsResponse(
        data=PublicFeatureListData(
            mode="items",
            items=items,
            truncated=truncated,
            coverage=InBoundsCoverage(returned=len(items), limit=max_items),
        ),
        meta=make_meta(request, started_at=started_at, feature_match=feature_match_echo),
    )


@router.get(
    "/search",
    response_model=FeatureSearchResponse,
    summary="feature 검색 (이름 trgm + bbox)",
    responses={
        422: {
            "model": FeatureSearchProblem,
            "description": "검색 범위 또는 typed cursor 오류",
        }
    },
)
async def search_public_features(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_public_read_snapshot_session)],
    q: Annotated[str | None, Query(description="name pg_trgm 검색어.")] = None,
    kind: Annotated[list[str] | None, Query(description="feature kind 반복 필터.")] = None,
    category: Annotated[
        list[str] | None,
        Query(description="category code 반복 필터."),
    ] = None,
    min_lon: Annotated[float | None, Query(description="bbox 최소 경도 (WGS84).")] = None,
    min_lat: Annotated[float | None, Query(description="bbox 최소 위도.")] = None,
    max_lon: Annotated[float | None, Query(description="bbox 최대 경도.")] = None,
    max_lat: Annotated[float | None, Query(description="bbox 최대 위도.")] = None,
    page_size: Annotated[int, Query(ge=1, le=200, description="페이지 크기.")] = 50,
    cursor: Annotated[str | None, Query()] = None,
    include_total: Annotated[bool, Query()] = False,
    attribute: AttributeQuery = None,
) -> FeatureSearchResponse:
    started_at = perf_counter()
    bbox_parts = (min_lon, min_lat, max_lon, max_lat)
    none_count = sum(1 for p in bbox_parts if p is None)
    if none_count not in (0, 4):
        raise HTTPException(
            status_code=422,
            detail="bbox는 min_lon/min_lat/max_lon/max_lat 4개를 모두 지정해야 합니다.",
        )
    bbox: tuple[float, float, float, float] | None = None
    if min_lon is not None and min_lat is not None and max_lon is not None and max_lat is not None:
        bbox = (min_lon, min_lat, max_lon, max_lat)
    attributes = await resolve_attribute_filter(session, attribute, public=True)
    try:
        page = await feature_repo.search_features(
            session,
            q=q,
            bbox=bbox,
            kinds=kind,
            categories=category,
            page_size=page_size,
            cursor=cursor,
            include_total=include_total,
            cursor_signing_key=_search_cursor_signing_key(request),
            attributes=attributes,
        )
    except FeatureSearchCursorError as exc:
        raise _search_cursor_http_error(exc) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    items = [
        FeatureSummary(
            feature_id=response_feature_id(item),
            feature_uuid=item.feature_uuid,
            kind=item.kind,
            name=item.name,
            category=item.category,
            lon=item.lon,
            lat=item.lat,
            marker_icon=item.marker_icon,
            marker_color=item.marker_color,
            attribute_codes=list(item.attribute_codes),
        )
        for item in page.items
    ]
    items = await _attach_route_summaries(session, items)
    return FeatureSearchResponse(
        data=FeatureSearchData(
            items=items,
        ),
        meta=make_meta(
            request,
            started_at=started_at,
            page_size=page_size,
            next_cursor=page.next_cursor,
            total=page.total_count,
        ),
    )


@router.get(
    "/nearby",
    response_model=FeaturesNearbyResponse,
    summary="좌표 중심 반경 주변 feature 목록",
    responses={422: {"description": "cursor/sort/radius/좌표 오류"}},
)
async def list_features_nearby(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_public_read_session)],
    lon: Annotated[float, Query(ge=-180, le=180, description="중심 경도(4326).")],
    lat: Annotated[float, Query(ge=-90, le=90, description="중심 위도(4326).")],
    radius_m: Annotated[
        float,
        Query(gt=0, le=100000, description="반경(m). 최대 100km."),
    ],
    kind: Annotated[list[str] | None, Query(description="feature kind 반복 필터.")] = None,
    category: Annotated[
        list[str] | None,
        Query(description="category code 반복 필터."),
    ] = None,
    provider: Annotated[
        list[str] | None,
        Query(description="primary provider 반복 필터."),
    ] = None,
    page_size: Annotated[int, Query(ge=1, le=500)] = 100,
    cursor: Annotated[str | None, Query()] = None,
    sort: Annotated[NearbySort, Query()] = "distance",
    attribute: AttributeQuery = None,
) -> FeaturesNearbyResponse:
    started_at = perf_counter()
    attributes = await resolve_attribute_filter(session, attribute, public=True)
    try:
        page = await feature_repo.features_nearby(
            session,
            lon=lon,
            lat=lat,
            radius_m=radius_m,
            kinds=kind,
            categories=category,
            providers=provider,
            sort=sort,
            limit=page_size,
            cursor=cursor,
            attributes=attributes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    items = [
        NearbyFeatureSummary(
            feature_id=response_feature_id(item),
            feature_uuid=item.feature_uuid,
            kind=item.kind,
            name=item.name,
            category=item.category,
            lon=item.lon,
            lat=item.lat,
            distance_m=item.distance_m,
            attribute_codes=list(item.attribute_codes),
        )
        for item in page.items
    ]
    items = await _attach_route_summaries(session, items)
    return FeaturesNearbyResponse(
        data=FeaturesNearbyData(
            origin=NearbyOriginSummary(lon=lon, lat=lat, radius_m=radius_m),
            items=items,
        ),
        meta=make_meta(
            request,
            started_at=started_at,
            page_size=page_size,
            next_cursor=page.next_cursor,
        ),
    )


_AreaKindQuery = Annotated[
    list[AreaKind] | None,
    Query(description="area 종류 반복 필터(`area_kind`). 미지정 시 전체."),
]
_ContainingLimitQuery = Annotated[
    int, Query(ge=1, le=CONTAINING_AREAS_MAX_LIMIT, description="최대 건수.")
]


def _containing_area_items(rows: Sequence[dict[str, Any]]) -> list[ContainingAreaSummary]:
    return [ContainingAreaSummary(**uuid_substituted_row(row)) for row in rows]


@router.get(
    "/rail-stations",
    response_model=RailStationPlacesResponse,
    summary="transport 역 키로 공개 역 장소 찾기",
    responses={422: {"description": "키가 없거나 20개를 넘거나 400자를 넘음"}},
)
async def list_rail_stations_by_identity_key(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_public_read_session)],
    identity_key: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=400)]],
        Query(min_length=1, max_length=20, description="transport 역 키 반복(1~20개)."),
    ],
) -> RailStationPlacesResponse:
    started_at = perf_counter()
    if any("\x00" in key for key in identity_key):
        raise HTTPException(status_code=422, detail="잘못된 역 키입니다.")
    rows = await feature_repo.rail_stations_by_identity_key(session, identity_keys=identity_key)
    return RailStationPlacesResponse(
        data=RailStationPlacesData(
            items=[
                RailStationPlace(
                    identity_key=row["identity_key"],
                    feature_id=response_feature_id(row),
                    name=row["name"],
                    lon=row["lon"],
                    lat=row["lat"],
                )
                for row in rows
            ]
        ),
        meta=make_meta(request, started_at=started_at),
    )


@router.get(
    "/containing-areas",
    response_model=ContainingAreasResponse,
    summary="좌표를 덮는 공개 area 목록 (국립공원·보호지역 등)",
    responses={422: {"description": "좌표·area_kind·page_size 오류"}},
)
async def list_areas_containing_point(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_public_read_session)],
    lon: Annotated[float, Query(ge=124.0, le=132.0, description="경도(WGS84).")],
    lat: Annotated[float, Query(ge=33.0, le=39.5, description="위도(WGS84).")],
    area_kind: _AreaKindQuery = None,
    page_size: _ContainingLimitQuery = 20,
) -> ContainingAreasResponse:
    started_at = perf_counter()
    rows = await feature_repo.areas_containing_point(
        session, lon=lon, lat=lat, area_kinds=area_kind, limit=page_size
    )
    return ContainingAreasResponse(
        data=ContainingAreasData(lon=lon, lat=lat, items=_containing_area_items(rows)),
        meta=make_meta(request, started_at=started_at, page_size=page_size),
    )


@router.get(
    "/nearby/by-target",
    response_model=FeaturesNearbyByTargetResponse,
    summary="외부 POI/cache target key 기준 주변 feature 목록",
    responses={
        404: {"description": "target 없음"},
        422: {"description": "cursor/sort/radius 오류"},
    },
)
async def list_features_nearby_by_target(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_public_read_snapshot_session)],
    external_system: Annotated[
        str,
        Query(
            min_length=1,
            max_length=MAX_EXTERNAL_SYSTEM_NAME_LENGTH,
            description="외부 시스템 이름. 예: external-app",
        ),
    ],
    target_key: Annotated[str, Query(description="외부 POI 고유 key.")],
    radius_km: Annotated[
        float | None,
        Query(gt=0, le=100, description="미지정 시 target 기본 radius 사용."),
    ] = None,
    kind: Annotated[list[str] | None, Query(description="feature kind 반복 필터.")] = None,
    category: Annotated[
        list[str] | None,
        Query(description="category code 반복 필터."),
    ] = None,
    provider: Annotated[
        list[str] | None,
        Query(description="primary provider 반복 필터."),
    ] = None,
    page_size: Annotated[int, Query(ge=1, le=500)] = 100,
    cursor: Annotated[str | None, Query()] = None,
    sort: Annotated[NearbySort, Query()] = "distance",
    attribute: AttributeQuery = None,
) -> FeaturesNearbyByTargetResponse:
    started_at = perf_counter()
    target = await get_poi_cache_target_by_key(
        session,
        external_system=external_system,
        target_key=target_key,
    )
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"POI/cache target 없음: {external_system!r}/{target_key!r}",
        )
    attributes = await resolve_attribute_filter(session, attribute, public=True)
    try:
        page = await feature_repo.features_nearby_poi_cache_target(
            session,
            target_id=target.target_id,
            radius_km=radius_km,
            kinds=kind,
            categories=category,
            providers=provider,
            sort=sort,
            limit=page_size,
            cursor=cursor,
            attributes=attributes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    items = [
        NearbyFeatureSummary(
            feature_id=response_feature_id(item),
            feature_uuid=item.feature_uuid,
            kind=item.kind,
            name=item.name,
            category=item.category,
            lon=item.lon,
            lat=item.lat,
            distance_m=item.distance_m,
            attribute_codes=list(item.attribute_codes),
        )
        for item in page.items
    ]
    items = await _attach_route_summaries(session, items)
    return FeaturesNearbyByTargetResponse(
        data=FeaturesNearbyByTargetData(
            target=_nearby_target(target),
            items=items,
        ),
        meta=make_meta(
            request,
            started_at=started_at,
            page_size=page_size,
            next_cursor=page.next_cursor,
        ),
    )


@router.get(
    "/{feature_id}",
    response_model=FeatureDetailEnvelopeResponse,
    summary="feature 단건 상세",
    description=(
        "feature 참조는 legacy `f_*` id와 UUID 정본(canonical hyphenated) "
        "양쪽을 수용한다 (ADR-068 경계 alias 해석, T-VN-32B dual). 응답의 "
        "`feature_id` 값은 UUID 정본이다 (T-VN-32C 값 전환). `feature_uuid`는 "
        "같은 값의 명시 필드로 병행 노출된다. feature_id는 opaque string이며 "
        "형식(legacy/UUID)에 의존하지 말 것."
    ),
    responses={
        404: {"description": "feature 참조 해석 불가 또는 비공개"},
        304: {"description": "If-None-Match ETag 일치 (본문 없음)"},
        422: {
            "description": (
                "feature 참조 형식 오류(빈 문자열/공백 패딩/길이 초과) 또는 "
                "If-None-Match가 canonical strong ETag가 아님"
            )
        },
        200: {
            "headers": {
                "ETag": {
                    "description": (
                        "현재 feature strong entity tag — row_revision에 공개 장소 속성 "
                        "코드 집합 digest를 더한다(속성이 있을 때만 '<revision>-<digest>')."
                    ),
                    "schema": {"type": "string"},
                }
            }
        },
    },
)
async def get_feature(
    request: Request,
    response: Response,
    feature_id: str,
    session: Annotated[AsyncSession, Depends(get_public_read_snapshot_session)],
) -> FeatureDetailEnvelopeResponse | Response:
    started_at = perf_counter()
    # T-VN-32B 경계 alias 해석 — legacy/UUID 참조를 정본 키 쌍으로 해석하고,
    # 이후 내부 조회·조인은 해석된 키로만 한다 (ADR-068 결정 3).
    identity = await resolve_feature_ref_or_error(session, feature_id)
    canonical_id = identity.feature_id
    row = await _public_feature_row_or_404(
        session, canonical_id, display_ref=feature_id
    )
    revision = int(row["row_revision"])
    expected = parse_revision_digest_header(request, "If-None-Match")
    # 장소 속성은 link에서 유도돼 row_revision 없이 바뀐다 — ETag에 공개 코드 digest를 더한다.
    attributes = await place_attribute_repo.list_feature_place_attributes(
        session, canonical_id, public_only=True
    )
    digest = place_attribute_repo.place_attribute_digest(attributes)
    if (row["detail"] or {}).get("place_kind") == "youtube_place_candidate":
        videos = await feature_repo.public_place_videos(session, canonical_id)
        if videos:
            # 다른 후보의 영상 변경도 대표 상세의 캐시를 무효화한다.
            digest = _supplement_digest(digest, json.dumps(videos, sort_keys=True))
            row = {**row, "detail": {**row["detail"], "videos": videos}}
    if row["kind"] == "event":
        # 축제 visitor_info는 저장값이 아니라 읽기 투영이라 row_revision 없이 생겼다 — 투영 판을
        # ETag에 섞어 배포 전 캐시(304)가 새 본문을 가리지 않게 한다(ADR-126).
        digest = _event_projection_digest(digest)
    elif row["kind"] == "place" and not _unverified_images_allowed():
        # 유형 미확인 이미지 감춤도 저장값이 아니라 읽기 투영이다(ADR-126 개정 2026-11-29).
        digest = _unverified_images_off_digest(digest)
    # 위키백과 보조 안내는 Feature 밖 표에서 row_revision 없이 바뀐다 — 그 판을 ETag에
    # 섞는다(ADR-131).
    wikipedia = (
        await wikipedia_repo.read_wikipedia_supplement(session, canonical_id)
        if row["kind"] == "place" and _wikipedia_enabled(request)
        else None
    )
    if wikipedia is not None:
        digest = _supplement_digest(digest, wikipedia.digest)
    # 보조 원천 방문 안내(ADR-133 결정 3)는 Feature 밖 표(보조 관측)에서 row_revision 없이 바뀐다 —
    # 읽은 행이 있을 때만 그 판을 섞는다(없으면 ETag가 종전과 같다).
    secondary = (
        await secondary_visitor_repo.read_secondary_visitor_info(session, canonical_id)
        if row["kind"] == "place"
        else None
    )
    if secondary is not None and secondary.digest is not None:
        digest = _supplement_digest(digest, secondary.digest)
    gallery: list[place_gallery_repo.PlaceGalleryImage] = []
    if row["kind"] == "place":
        if _gallery_images_public():
            # 관광사진 이미지는 Feature 밖 표에서 row_revision 없이 바뀐다 — 있을 때만 digest를
            # 섞는다(없으면 ETag가 종전과 같다, ADR-130 결정 8).
            gallery = await place_gallery_repo.list_place_gallery_images(session, canonical_id)
            digest = _gallery_digest(digest, place_gallery_repo.place_gallery_digest(gallery))
        else:
            # 읽기 kill switch — 표를 읽지 않고, 감춘 본문을 투영 판으로 ETag에 남긴다.
            digest = _gallery_off_digest(digest)
    supplements: list[place_supplement_repo.PlaceSupplement] = []
    if row["kind"] == "place":
        # 보조 자료도 Feature 밖 표에서 바뀐다 — 붙은 자료가 있을 때만 ETag에 섞는다.
        supplements = await place_supplement_repo.list_place_supplements(
            session, canonical_id, today=kst_now().date(), hidden=hidden_supplement_datasets()
        )
        supplement_digest = place_supplement_repo.place_supplement_digest(supplements)
        if supplement_digest is not None:
            digest = _supplement_digest(digest, "place-supplements:" + supplement_digest)
    # 실효 열에는 운영자 재정의가 이미 반영돼 있다. 조회 순간의 상태는 원본과 분리하고
    # 같은 행의 영업 종료 직후에도 이전 304가 반환되지 않게 한다.
    hours_key = {"place": "business_hours", "event": "opening_hours"}.get(row["kind"])
    cache_headers: dict[str, str] = {}
    if hours_key and row["detail"].get(hours_key) is not None:
        current = opening_status(row["detail"], kst_now())
        row = {**row, "detail": {**row["detail"], "opening_status": current}}
        digest = _supplement_digest(digest, "opening-status:" + current)
        cache_headers["Cache-Control"] = "no-cache"
    etag = revision_digest_etag(revision, digest)
    if expected == etag:
        return Response(
            status_code=status.HTTP_304_NOT_MODIFIED, headers={"ETag": etag, **cache_headers}
        )
    response.headers.update(cache_headers)
    curations = await curation_repo.list_curation_items_by_feature_ids(
        session, feature_ids=[canonical_id], public_only=True
    )
    base_detail = _detail_from_row(row)
    detail = base_detail.model_copy(
        update={
            "visitor_info": _visitor_info_with_gallery(base_detail.visitor_info, gallery),
            "feature_uuid": identity.feature_uuid,
            "curations": [
                _curation_item_view(item) for item in curations.get(canonical_id, ())
            ],
            "attributes": [
                FeatureAttributeView(code=item.code, label=item.label, group=item.group)
                for item in attributes
            ],
            "visitor_info_supplements": _visitor_info_supplements(wikipedia, secondary),
            "supplements": supplement_groups(supplements),
        }
    )
    (detail,) = await _attach_route_summaries(session, [detail])
    response.headers["ETag"] = etag
    return FeatureDetailEnvelopeResponse(
        data=detail,
        meta=make_meta(request, started_at=started_at),
    )


@router.get(
    "/{feature_id}/sources",
    response_model=FeatureSourcesResponse,
    summary="feature 제공기관 raw 관측 lineage (operator)",
    dependencies=[Depends(require_admin_frontend)],
    responses={404: {"description": "feature 없음"}},
)
async def get_feature_sources(
    request: Request,
    feature_id: str,
    session: Annotated[AsyncSession, Depends(get_read_snapshot_session)],
) -> FeatureSourcesResponse:
    """operator 전용 — feature에 연결된 모든 제공기관 entity의 현재 raw 관측값.

    T-VN-05: raw lineage(raw_data/raw_payload_hash/source_record_key)는 공개 detail에서
    제거하고 이 operator 표면으로 이동했다. 비공개/종료 feature도 감사 대상이다 —
    경계 해석(T-VN-32B) 성공이 raw row 존재를 함의하므로 별도 존재 확인이 없다.
    """
    started_at = perf_counter()
    identity = await resolve_feature_ref_or_error(session, feature_id)
    canonical_id = identity.feature_id
    observations = await observation_repo.get_current_observations(session, canonical_id)
    return FeatureSourcesResponse(
        data=FeatureSourcesData(
            feature_id=canonical_id,
            observations=[_observation_view(item) for item in observations],
        ),
        meta=make_meta(request, started_at=started_at),
    )


@router.get(
    "/{feature_id}/observations/{source_entity_key}/history",
    response_model=FeatureObservationHistoryResponse,
    summary="feature 제공기관 payload 관측 이력 (operator)",
    dependencies=[Depends(require_admin_frontend)],
    responses={
        404: {"description": "feature 또는 observation 없음"},
        422: {"description": "cursor 또는 page_size 오류"},
    },
)
async def get_feature_observation_history(
    request: Request,
    feature_id: str,
    source_entity_key: str,
    session: Annotated[AsyncSession, Depends(get_read_snapshot_session)],
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query()] = None,
) -> FeatureObservationHistoryResponse:
    started_at = perf_counter()
    identity = await resolve_feature_ref_or_error(session, feature_id)
    try:
        page = await observation_repo.get_observation_history(
            session,
            feature_id=identity.feature_id,
            source_entity_key=source_entity_key,
            cursor=cursor,
            limit=page_size,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not page.items and cursor is None:
        raise HTTPException(status_code=404, detail="feature observation 없음")
    return FeatureObservationHistoryResponse(
        data=FeatureObservationHistoryData(items=[_observation_view(item) for item in page.items]),
        meta=make_meta(
            request,
            started_at=started_at,
            page_size=page_size,
            next_cursor=page.next_cursor,
        ),
    )


@router.get(
    "/{feature_id}/contained-features",
    response_model=AreaContainedFeaturesResponse,
    summary="area feature 안에 포함된 point feature 목록",
    responses={
        404: {"description": "feature_id 없음"},
        422: {"description": "area feature가 아님"},
    },
)
async def get_area_contained_features(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_public_read_snapshot_session)],
    feature_id: str,
    kind: Annotated[
        list[str] | None,
        Query(description="포함 feature kind 필터 (반복 가능). 미지정 시 전체."),
    ] = None,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
) -> AreaContainedFeaturesResponse:
    started_at = perf_counter()
    identity = await resolve_feature_ref_or_error(session, feature_id)
    canonical_id = identity.feature_id
    area_row = await _public_feature_row_or_404(
        session, canonical_id, display_ref=feature_id
    )
    if area_row["kind"] != "area":
        raise HTTPException(
            status_code=422,
            detail=f"area feature가 아닙니다: {feature_id!r}",
        )
    rows = await feature_repo.features_contained_in_area(
        session,
        feature_id=canonical_id,
        kinds=kind,
        limit=page_size,
    )
    return AreaContainedFeaturesResponse(
        data=AreaContainedFeaturesData(
            area_feature_id=identity.feature_uuid,
            area_square_meters=area_row.get("area_square_meters"),
            items=await _attach_route_summaries(
                session, [FeatureSummary(**uuid_substituted_row(row)) for row in rows]
            ),
        ),
        meta=make_meta(request, started_at=started_at, page_size=page_size),
    )


@router.get(
    "/{feature_id}/containing-areas",
    response_model=ContainingAreasResponse,
    summary="feature 대표점을 덮는 공개 area 목록 (이 장소는 어느 국립공원·보호지역 안인가)",
    responses={
        404: {"description": "공개 feature 없음"},
        422: {"description": "area_kind·page_size 오류"},
    },
)
async def get_feature_containing_areas(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_public_read_snapshot_session)],
    feature_id: str,
    area_kind: _AreaKindQuery = None,
    page_size: _ContainingLimitQuery = 20,
) -> ContainingAreasResponse:
    """feature의 대표점(``coord``) **한 점**을 덮는 area. area feature 자신은 뺀다.

    점 feature(place·event…)용이다. route·area의 대표점은 기하 무게중심(국립공원은 면 위 anchor)이라
    선·면 전체의 포함 관계가 아니다 — 공원을 두르는 둘레길의 무게중심은 공원 안에 떨어질 수 있다.
    대표 좌표가 없는 feature는 200 + 빈 ``items``(``lon``/``lat`` null)다 — 입력 오류가 아니다.
    """
    started_at = perf_counter()
    identity = await resolve_feature_ref_or_error(session, feature_id)
    canonical_id = identity.feature_id
    row = await _public_feature_row_or_404(session, canonical_id, display_ref=feature_id)
    lon, lat = row.get("lon"), row.get("lat")
    if lon is None or lat is None:
        return ContainingAreasResponse(
            data=ContainingAreasData(
                lon=None, lat=None, feature_id=identity.feature_uuid, items=[]
            ),
            meta=make_meta(request, started_at=started_at, page_size=page_size),
        )
    rows = await feature_repo.areas_containing_point(
        session,
        lon=float(lon),
        lat=float(lat),
        area_kinds=area_kind,
        exclude_feature_id=canonical_id,
        limit=page_size,
    )
    return ContainingAreasResponse(
        data=ContainingAreasData(
            lon=float(lon),
            lat=float(lat),
            feature_id=identity.feature_uuid,
            items=_containing_area_items(rows),
        ),
        meta=make_meta(request, started_at=started_at, page_size=page_size),
    )


@router.get(
    "/{feature_id}/boundaries",
    response_model=PlaceBoundariesResponse,
    summary="장소에 붙은 국가유산 지정·보호구역 경계",
    responses={404: {"description": "공개 feature 없음"}},
)
async def get_feature_boundaries(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_public_read_snapshot_session)],
    feature_id: str,
) -> PlaceBoundariesResponse:
    """참고용 경계다. 붙은 경계가 없으면 200과 빈 ``items``를 낸다. 점이 많은 경계는 단순화한다."""
    started_at = perf_counter()
    identity = await resolve_feature_ref_or_error(session, feature_id)
    await _public_feature_row_or_404(session, identity.feature_id, display_ref=feature_id)
    rows, is_truncated = await place_supplement_repo.list_place_boundaries(
        session, identity.feature_id
    )
    return PlaceBoundariesResponse(
        data=boundary_data(identity.feature_uuid, rows, is_truncated=is_truncated),
        meta=make_meta(request, started_at=started_at),
    )


@router.get(
    "/{feature_id}/price",
    response_model=FeaturePriceResponse,
    summary="feature price card (provider/domain/product series별 최신 가격 + 최근 이력)",
    responses={404: {"description": "공개 feature 없음"}},
)
async def get_feature_price(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_public_read_snapshot_session)],
    feature_id: str,
    history_limit: Annotated[
        int,
        Query(ge=1, le=500, description="최근 price history 반환 개수."),
    ] = 100,
) -> FeaturePriceResponse:
    started_at = perf_counter()
    identity = await resolve_feature_ref_or_error(session, feature_id)
    canonical_id = identity.feature_id
    # parent feature 공개 검사 (ADR-067) — 비공개/미존재 feature의 price payload
    # 노출 금지. detail 단건과 동일한 404 계약.
    await _public_feature_row_or_404(session, canonical_id, display_ref=feature_id)
    card = await price_repo.build_price_card(
        session,
        feature_id=canonical_id,
        history_limit=history_limit,
    )
    return FeaturePriceResponse(
        data=PriceCardData(
            # T-VN-32C PR-2 — 단건 card 응답의 feature_id는 UUID 정본 값.
            feature_id=identity.feature_uuid,
            current=[_price_point_out(point) for point in card.current],
            history=[_price_point_out(point) for point in card.history],
            latest_at=card.latest_at,
            is_stale=card.is_stale,
        ),
        meta=make_meta(request, started_at=started_at),
    )


@router.get(
    "/{feature_id}/price/snapshot",
    response_model=FeaturePriceSnapshotResponse,
    summary="명시된 observed/knowledge time의 price snapshot",
    responses={404: {"description": "공개 feature 없음"}},
)
async def get_feature_price_snapshot(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_public_read_snapshot_session)],
    feature_id: str,
    observed_at: Annotated[AwareDatetime, Query(description="재현할 price 관측 cutoff.")],
    known_at: Annotated[AwareDatetime, Query(description="그 시점에 알려진 response cutoff.")],
    history_limit: Annotated[
        int,
        Query(ge=1, le=500, description="snapshot history 반환 개수."),
    ] = 100,
) -> FeaturePriceSnapshotResponse:
    started_at = perf_counter()
    identity = await resolve_feature_ref_or_error(session, feature_id)
    canonical_id = identity.feature_id
    await _public_feature_row_or_404(session, canonical_id, display_ref=feature_id)
    try:
        card = await price_repo.build_price_snapshot(
            session,
            feature_id=canonical_id,
            observed_at=observed_at,
            known_at=known_at,
            history_limit=history_limit,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    return FeaturePriceSnapshotResponse(
        data=PriceSnapshotData(
            feature_id=identity.feature_uuid,
            observed_at=observed_at,
            known_at=known_at,
            current=[_price_point_out(point) for point in card.current],
            history=[_price_point_out(point) for point in card.history],
            latest_at=card.latest_at,
            is_stale=card.is_stale,
        ),
        meta=make_meta(request, started_at=started_at),
    )


@router.post(
    "/batch",
    response_model=FeatureBatchResponse,
    summary="feature 5-state trip_card batch 조회 (service read)",
    dependencies=[Depends(require_service_token)],
    responses={
        422: {"description": "서로 다른 item 1~200개 필요"},
        503: {
            "model": ProblemDetail,
            "description": "FEATURE_BATCH_UNAVAILABLE — feature 저장소 연결/조회 실패",
        },
    },
)
async def get_features_batch(
    request: Request,
    body: FeatureBatchRequest,
    session: Annotated[AsyncSession, Depends(get_public_read_snapshot_session)],
) -> FeatureBatchResponse:
    started_at = perf_counter()
    # T-VN-32C PR-2 — 값 전환 후 소비자(PinVi)가 UUID 참조를 보낸다. 경계
    # 해석으로 정본 키 조회를 보장하되, 응답 item feature_id는 요청 표기 echo를
    # 유지한다.
    #
    # T-VN-39 (ADR-098 결정 6) — **uuid로 못 읽는 참조는 원문이 아니라 ``None``으로
    # 내려보낸다.** 재키 뒤 조회 축은 uuid 하나뿐이라 원문 문자열은
    # ``unnest(CAST(:feature_ids AS uuid[]), ...)``에서 22P02로 죽고, 그러면
    # per-item 격리가 아니라 **요청 전체**가 503이 된다. alias 발급이
    # provider/backfill 두 경로로 좁혀진 뒤로는 alias가 아예 없는
    # manual·큐레이션 Feature를 가리키던 옛 f_* 참조가 실제로 여기 도달하므로,
    # 위 주석이 약속하던 "미해석 참조 = 정당한 missing"을 지금 참으로 만든다:
    # NULL 원소는 unnest가 그대로 한 행으로 만들고 ``feature.features`` LEFT
    # JOIN이 무매칭이라 그 item만 ``missing``이 되며, ``WITH ORDINALITY``(SQL은
    # ``ORDER BY requested.ordinality``) 덕에 요청 순서 zip echo 매핑은 바뀌지
    # 않는다. 해석 miss라도 canonical uuid 표기는 헬퍼가 그대로 통과시켜 종전과
    # 같은 missing이 되고, 형식 위반 참조는 해석에서 빠진 뒤 uuid로도 못 읽혀
    # 같은 통로로 missing이 된다(리뷰 M1).
    refs = [item.feature_id for item in body.items]
    resolved = await feature_identity.resolve_feature_identities_bulk(
        session, _wellformed_refs(refs)
    )
    try:
        # 공개 읽기 마감(T-READ-03): 참조 해석이 쓴 시간을 빼고 본 질의 상한을 다시 건다.
        await apply_public_read_budget(session)
        rows = await feature_repo.get_service_feature_batch_items(
            session,
            tuple(
                (
                    feature_identity.resolved_uuid_or_none(item.feature_id, resolved),
                    item.known_row_revision,
                )
                for item in body.items
            ),
        )
        # 두 번째 문장도 공개 읽기 마감 안에 둔다(T-READ-03 — 남은 시간으로 다시 건다).
        await apply_public_read_budget(session)
        route_summaries = await route_summary_repo.list_public_route_summaries(
            session,
            [
                str(row.feature_uuid or row.feature_id)
                for row in rows
                if row.state == "found"
                and row.trip_card is not None
                and row.trip_card.get("kind") == "route"
            ],
        )
    except SQLAlchemyError as exc:
        # 공개 읽기 마감(T-READ-03)의 문장 취소(57014)는 앱의 ``READ_TIMEOUT``으로 보낸다 —
        # PinVi는 그 code를 다시 보내지 않는다. 다른 저장소 오류는 종전대로 503이다.
        if sqlstate_of(exc) == "57014" and hasattr(request.state, PUBLIC_READ_BUDGET_STATE):
            raise
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "FEATURE_BATCH_UNAVAILABLE",
                "message": "feature batch 저장소를 사용할 수 없습니다.",
                "details": {},
            },
        ) from exc
    return FeatureBatchResponse(
        data=FeatureBatchData(
            items=[
                _with_trip_card_route(
                    _batch_item_from_row(row, echo_feature_id=ref),
                    route_summaries.get(str(row.feature_uuid or row.feature_id)),
                )
                for row, ref in zip(rows, refs, strict=True)
            ]
        ),
        meta=make_meta(request, started_at=started_at),
    )
