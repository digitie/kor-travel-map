"""``kortravelmap.providers.mcst`` — 문체부 파일데이터(CSV) → place FeatureBundle.

(T-220 재배선, #395 + T-223b) ``python-mcst-api``가 KCISA OpenAPI에서 **CSV 파일
다운로드 주경로**로 재편됨(provider #6/#7/#9/#11, ``@c011f6e``)에 따라 ``FileDataClient``
(**keyless**)의 ``iter_csv(slug)``가 주는 CSV dict row를 place ``FeatureBundle``로
정규화한다. provider client/카탈로그는 별도 라이브러리가 제공(ADR-006 — 본 모듈은
변환 순수 함수).

적재 13 dataset은 컬럼 방언 4종으로 묶인다(2026-06-12 live 전수 CSV 실측):

- ``kcisa_common`` — TITLE(또는 PLACENAME)/ADDRESS/TEL/URL/COORDINATES/
  CATEGORY1-3 대문자 컬럼 8종. ``leisure_classes_csv``는 좌표 컬럼이 없어 주소
  단서만, ``media_famous_places_csv``는 ``PLACENAME`` + ``MEDIATITLE`` 보조.
- ``cntc_resrce`` — CNTC_RESRCE_ID/TITLE/ADDRESS/CONTACT_POINT/COORDINATES 2종
  (독립서점/북카페).
- ``split_coord`` — FCLTY_NM/FCLTY_ROAD_NM_ADDR/FCLTY_LA/FCLTY_LO/TEL_NO 2종
  (아동서점/중고서점).
- ``korean_address`` — 지역/이름/사업자/소재지 한국어 컬럼·좌표 없음 1종
  (골프장 현황, ``지역``+``소재지`` 합성 주소 단서).

**제외 3 dataset** (``MCST_EXCLUDED_FILE_DATASETS``에 사유 보존):
``tourism_attractions_csv``(서지형 42컬럼 — POI 아닌 기사/자료 레코드 혼재) /
``recommended_travel_destinations_csv``(정책브리핑 기사형 — POI 아님) /
``public_libraries``(도서관 통계 — 시설 디렉토리 아님; 구 ODCloud 디렉토리
경로는 provider 재편으로 소멸 — 도서관 디렉토리 재적재는 후속 과제).

category는 전부 **기존 코드**(T-220a 결정 재사용 + 신규 3종도 기존 코드로 흡수
— 아동서점/중고서점은 서점류와 동일 계열, 골프장은 ``01080100``), marker는 문화
계열 1색 ``P-12``.

안정 식별자가 없어 자연키는 ``name::address``(정규화 후, ADR-009 ``::``).
``COORDINATES``는 실측 2형식("N37.5, E126.9" N/E 접두 lat-lon 순 / "35.8 , 128.6"
평문 lat-lon 순 — 공백 변형 포함)을 파싱하고 한국 bbox(lon 124~132, lat 33~43)로
검증한다(순서 뒤집힘 감지 포함). 파싱 실패/범위 밖은 좌표 없음으로 처리해 주소
단서 경로를 탄다. 좌표가 있으면 reverse로 bjd를 보강하고(ADR-046), 이름이
없거나 좌표·주소가 모두 없는 row는 식별 불가라 건너뛴다.

ADR 참조: ADR-006 / ADR-009 / ADR-012 / ADR-019 / ADR-024 / ADR-044 / ADR-046
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Final, Literal

from pydantic import ValidationError

from kortravelmap.category import (
    PlaceCategoryCode,
    mapbox_maki_icon_or_none,
)
from kortravelmap.core.address import (
    extract_sido_code,
    extract_sigungu_code,
    normalize_korean_text,
)
from kortravelmap.core.ids import (
    make_feature_id,
    make_payload_hash,
    make_source_record_key,
)
from kortravelmap.core.providers import normalize_provider_name
from kortravelmap.dto import (
    Address,
    Coordinate,
    Feature,
    FeatureBundle,
    FeatureKind,
    PlaceDetail,
    SourceLink,
    SourceRecord,
    SourceRole,
)
from kortravelmap.dto.provider_field_presence import ProviderFieldPresence
from kortravelmap.geocoding import ReverseGeocoder, cached_reverse_geocoder

__all__ = [
    "MCST_PROVIDER_NAME",
    "MCST_MARKER_COLOR",
    "MCST_FILE_DATASETS",
    "MCST_EXCLUDED_FILE_DATASETS",
    "McstDatasetSpec",
    "McstDialect",
    "McstSlugAttempt",
    "McstSlugFailure",
    "MCST_PET_BUSINESS_CATEGORIES",
    "file_rows_to_bundles",
    "is_mcst_pet_business_row",
    "parse_kcisa_coordinates",
]

MCST_PROVIDER_NAME: Final[str] = "python-mcst-api"
"""canonical provider name (ADR-024)."""

MCST_MARKER_COLOR: Final[str] = "P-12"
"""문화 계열 단일 marker color (T-220a 결정 유지)."""

_DEFAULT_MCST_ICON: Final[str] = "marker"

McstDialect = Literal["kcisa_common", "cntc_resrce", "split_coord", "korean_address"]
"""파일데이터 CSV 컬럼 방언 종류 (모듈 docstring 참조)."""


@dataclass(frozen=True, slots=True)
class McstDatasetSpec:
    """MCST 파일데이터 dataset 1종의 변환 메타 (slug 메타표 항목)."""

    slug: str
    """python-mcst-api 카탈로그 slug (``FileDataClient.iter_csv`` 인자)."""

    dataset_key: str
    """provider_sync dataset_key — ``mcst_<slug>``."""

    category: str
    """기본 분류이자 legacy ID seed. 혼합 시설 표시 분류는 행에서 별도로 해석한다."""

    place_kind: str
    """``PlaceDetail.place_kind`` — dataset 세부 구분."""

    entity_type: str
    """``SourceRecord.source_entity_type``."""

    label: str
    """한글 라벨 (문서/로그용)."""

    dialect: McstDialect
    """CSV 컬럼 방언 — 변환 함수의 컬럼 추출 분기."""

    attribute_code: str | None = None
    """이 목록의 link가 내는 장소 속성 코드(ADR-121). ``None``이면 속성 없음."""

    master_category_prefixes: tuple[str, ...] | None = None
    """붙임 tier 1 master의 분류 호환 접두(ADR-121 §3). ``None``이면 제한 없음."""

    excluded_master_category_prefixes: tuple[str, ...] = ()
    """붙임 tier 1 master가 될 수 없는 분류 접두 — 이름이 같아도 다른 장소인 업종."""

    attribute_list: bool = False
    """속성 목록(반려동물 동반·무장애·가족)이면 참 — 전환 계획의 생존자 우선순위가 낮다."""


def _spec(
    slug: str,
    category: PlaceCategoryCode,
    place_kind: str,
    label: str,
    dialect: McstDialect,
    *,
    entity_type: str = "culture_place",
    attribute_code: str | None = None,
    master_category_prefixes: tuple[str, ...] | None = None,
    excluded_master_category_prefixes: tuple[str, ...] = (),
    attribute_list: bool = False,
) -> McstDatasetSpec:
    return McstDatasetSpec(
        slug=slug,
        dataset_key=f"mcst_{slug}",
        category=category.value,
        place_kind=place_kind,
        entity_type=entity_type,
        label=label,
        dialect=dialect,
        attribute_code=attribute_code,
        master_category_prefixes=master_category_prefixes,
        excluded_master_category_prefixes=excluded_master_category_prefixes,
        attribute_list=attribute_list,
    )


MCST_FILE_DATASETS: Final[dict[str, McstDatasetSpec]] = {
    spec.slug: spec
    for spec in (
        # ── KCISA 공통 방언 A (8종) ───────────────────────────────────────
        _spec(
            "world_restaurants_csv",
            PlaceCategoryCode.FOOD_RESTAURANT,
            "world_restaurant",
            "세계음식 음식점",
            "kcisa_common",
            attribute_code="world_cuisine",
            master_category_prefixes=("02",),
        ),
        _spec(
            "pet_friendly_culture_facilities_csv",
            PlaceCategoryCode.TOURISM_CULTURAL_FACILITY,
            "pet_friendly_culture_facility",
            "반려동물 동반 가능 문화시설",
            "kcisa_common",
            attribute_code="pet_friendly",
            attribute_list=True,
        ),
        _spec(
            "barrier_free_places_csv",
            PlaceCategoryCode.TOURISM_CULTURAL_FACILITY,
            "barrier_free_place",
            "무장애 관광지",
            "kcisa_common",
            attribute_code="barrier_free",
            # 관광·문화·체육 시설 목록이다 — 시설 안 매점·카페의 영업 허가에 붙이지 않는다.
            excluded_master_category_prefixes=("02",),
            attribute_list=True,
        ),
        _spec(
            "leisure_activity_facilities_csv",
            PlaceCategoryCode.TOURISM_ACTIVITY_LEISURE_SPORTS,
            "leisure_activity_facility",
            "레저활동 시설",
            "kcisa_common",
            master_category_prefixes=("0108",),
        ),
        _spec(
            "family_infant_culture_facilities_csv",
            PlaceCategoryCode.TOURISM_CULTURAL_FACILITY,
            "family_culture_facility",
            "가족/영유아 동반 문화시설",
            "kcisa_common",
            attribute_code="family_friendly",
            # 문화시설 목록이다 — 같은 건물의 음식점·카페 영업 허가에 붙이지 않는다.
            excluded_master_category_prefixes=("02",),
            attribute_list=True,
        ),
        _spec(
            "leisure_camping_facilities_csv",
            PlaceCategoryCode.LODGING_CAMPGROUND,
            "leisure_camping_facility",
            "레저 캠핑 시설",
            "kcisa_common",
            master_category_prefixes=("0306",),
        ),
        # 좌표 컬럼 없음(실측) — 주소 단서 경로.
        _spec(
            "leisure_classes_csv",
            PlaceCategoryCode.TOURISM_ACTIVITY,
            "leisure_class",
            "레저 클래스/강습",
            "kcisa_common",
            master_category_prefixes=("0108",),
        ),
        # TITLE 대신 PLACENAME, MEDIATITLE 보조(실측).
        _spec(
            "media_famous_places_csv",
            PlaceCategoryCode.TOURISM,
            "media_famous_place",
            "미디어콘텐츠 영상 촬영지",
            "kcisa_common",
        ),
        # ── CNTC_RESRCE 방언 (2종) ────────────────────────────────────────
        _spec(
            "independent_bookstores_csv",
            PlaceCategoryCode.TOURISM_CULTURAL_FACILITY,
            "independent_bookstore",
            "독립서점",
            "cntc_resrce",
            attribute_code="bookstore_independent",
            master_category_prefixes=("0104", "0202"),
        ),
        _spec(
            "cafe_bookstores_csv",
            PlaceCategoryCode.TOURISM_CULTURAL_FACILITY,
            "cafe_bookstore",
            "북카페",
            "cntc_resrce",
            attribute_code="bookstore_cafe",
            master_category_prefixes=("0104", "0202"),
        ),
        # 아동서점은 2026-08-15 재등록(fileDataNo 282 -> 484)에서 컬럼이 전면
        # 교체됐다. 실측 795행: TITLE/LOCAL_ID/STATE/COORDINATES/TYPE/
        # CONTACT_POINT/ADDRESS/... 로, `split_coord`가 찾던 FCLTY_* 계열이
        # 하나도 없다. 그 컬럼들은 `cntc_resrce` 방언과 정확히 겹치므로 새
        # 방언을 만들지 않고 그쪽으로 옮긴다.
        _spec(
            "children_bookstores_csv",
            PlaceCategoryCode.TOURISM_CULTURAL_FACILITY,
            "children_bookstore",
            "아동서점",
            "cntc_resrce",
            attribute_code="bookstore_children",
            master_category_prefixes=("0104",),
        ),
        # ── 분리좌표 방언 — 중고서점 ────────────────────────────────────
        _spec(
            "used_bookstores_csv",
            PlaceCategoryCode.TOURISM_CULTURAL_FACILITY,
            "used_bookstore",
            "중고서점",
            "split_coord",
            attribute_code="bookstore_used",
            master_category_prefixes=("0104",),
        ),
        # ── 한국어 주소-only (1종) — 좌표 없음, 지역+소재지 합성 주소 ─────
        _spec(
            "golf_courses_status",
            PlaceCategoryCode.TOURISM_ACTIVITY_GOLF,
            "golf_course",
            "전국 골프장 현황",
            "korean_address",
            entity_type="sports_facility",
            master_category_prefixes=("010801",),
        ),
    )
}
"""파일데이터 적재 13 dataset slug 메타표 (#395 + T-223b — 실측 헤더 기준)."""

MCST_EXCLUDED_FILE_DATASETS: Final[dict[str, str]] = {
    "tourism_attractions_csv": (
        "서지형 42컬럼(PUBLISHER/COLLECTIONDB/UCI 등) — POI가 아닌 기사/자료 "
        "레코드 혼재(실측 64,194행). place Feature로 부적합."
    ),
    "recommended_travel_destinations_csv": (
        "대한민국 정책브리핑 기사형(DESCRIPTION이 본문 HTML) — POI 아님."
    ),
    "public_libraries": (
        "도서관 통계(장서수/대출자수/자료구입비) — 시설 디렉토리 아님. "
        "구 ODCloud 디렉토리 경로(mcst_public_libraries/mcst_small_libraries)는 "
        "provider 재편으로 소멸 — 도서관 디렉토리 재적재는 후속 과제."
    ),
}
"""적재 제외 3 dataset과 사유 (#395 — 문서 `docs/etl/mcst-feature-etl.md` §3)."""


MCST_PET_BUSINESS_CATEGORIES: Final[frozenset[str]] = frozenset(
    {"동물약국", "반려동물용품", "동물병원", "미용", "위탁관리"}
)
"""반려동물 목록에서 **적재하지 않는** ``CATEGORY2`` 값(ADR-121 D2, 2026-11-10 소유자 결정).

이 행들은 "반려동물 동반 가능 장소"가 아니라 반려 업종 장소 자체다(2026-11-10 운영 실측
20,396행). 장소로도 속성으로도 적재하지 않는다. 이미 만들어진 운영 Feature는 MCST가 부재
퇴역을 하지 않으므로 남아 있고, ADR-121 전환 계획의 ``retire``가 내린다."""

_PET_SLUG: Final[str] = "pet_friendly_culture_facilities_csv"


def is_mcst_pet_business_row(slug: str, row: Mapping[str, Any]) -> bool:
    """반려동물 목록의 반려 업종 행인가(ADR-121 D2)."""

    if slug != _PET_SLUG:
        return False
    value = _row_text(row, ("CATEGORY2",))
    return value is not None and re.sub(r"\s+", "", value) in MCST_PET_BUSINESS_CATEGORIES


# ── slug 수집 실패 표식 ──────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class McstSlugAttempt:
    """이 run이 그 slug의 수집을 **시도했다**는 표식.

    asset은 종전에 ``MCST_FILE_DATASETS`` **전체**를 돌며 적재했다. 그런데
    feature-update worker 경로는 fetcher를 **slug 하나로 좁혀서**
    호출한다(``_mcst_resources``). 그 상태로 13개를 다 돌면 나머지 12개가
    **시도한 적도 없는데** 빈 authoritative 적재와 sync-success를 받는다 —
    수집하지 않은 dataset이 신선한 것으로 보이게 된다.

    그래서 fetcher가 slug마다 이 표식을 먼저 흘리고, asset은 **그 집합만**
    돈다. 전량 경로에서는 13개가 모두 시도되므로 종전 동작 그대로이고,
    상류가 정말 0건인 dataset은 여전히 빈 스냅샷으로 봉인된다 — 그 둘을
    가르는 것이 이 표식의 전부다."""

    slug: str


@dataclass(frozen=True, slots=True)
class McstSlugFailure:
    """한 slug의 **수집**이 실패했다는 표식.

    이 provider는 slug 13개를 한 stream으로 흘리고 asset이 slug별로 나눠
    적재한다. 그런데 stream을 리스트로 걷는 쪽(`_record_list`)이 예외를 그대로
    통과시키므로, **한 slug에서 예외가 나면 13개 전부가 0건이 된다** — 앞서
    수집해 둔 slug의 행까지 함께 버려진다(2026-09-18 prod: 아동서점 원천 이동
    하나로 13개 dataset 전멸).

    그래서 수집 실패를 **예외 대신 이 값으로** 흘린다. 조용한 skip이 아니다 —
    asset이 이 표식을 받은 slug는 적재를 **건너뛰고** run 전체는 **실패로
    끝낸다**.

    건너뛰는 이유는 **은퇴가 아니라 위장이다.** 이 provider의 적재는
    ``retire_absent_from_snapshot``을 넘기지 않으므로 빈 목록이 기존 feature를
    지우지는 않는다(코드로 확인함). 대신 빈 목록을 적재하면 그 dataset의
    **sync cursor가 전진해 수집 실패가 신선한 성공으로 보이고**, curation seal이
    관측한 적 없는 집합을 권위로 봉인한다.

    ``retryable``은 **같은 run 안에서 나아질 수 있는 종류인가**를 말한다. 원천
    이동이나 스키마 변경은 재시도해도 같은 자리에서 또 죽지만, 연결 끊김·타임아웃은
    다음 시도에서 지나갈 수 있다. 이 구분이 없으면 asset이 전자의 이유로 붙인
    ``allow_retries=False``를 **일시적 네트워크 실패에도 그대로 적용한다**(적대 리뷰
    지적). 판정은 fetcher가 예외를 보고 한다 — 표식을 만드는 자리가 유일하게
    예외 타입을 아는 자리다.
    """

    slug: str
    reason: str
    retryable: bool = False


# ── COORDINATES 파서 ─────────────────────────────────────────────────────

#: 축 라벨이 한글인 형식(`위도:37.39, 경도:126.64`)도 받는다 — 2026-08-15
#: 재등록된 아동서점 795행이 전부 이 형식이다(실측). 라벨을 그냥 벗겨
#: 평문 경로로 흘리지 않는다 — 라벨이 있는데 순서 추정에 맡기면 결박이
#: 약해지므로, N/E 축으로 정규화해 기존 축 경로를 그대로 타게 한다.
_KOREAN_AXIS_LABELS: Final[dict[str, str]] = {"위도": "N", "경도": "E"}

_COORD_TOKEN_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:(?P<label>위도|경도)\s*[:：]\s*|(?P<axis>[NSEW])\s*)?"
    r"(?P<value>[+-]?\d+(?:\.\d+)?)$",
    re.IGNORECASE,
)

#: 라벨과 값 사이 공백을 먼저 없앤다 — 토큰 분리가 공백 기준이라
#: `위도: 37.39`가 토큰 네 개로 쪼개지는 것을 막는다.
_KOREAN_AXIS_SPACING_RE: Final[re.Pattern[str]] = re.compile(
    r"(위도|경도)\s*[:：]\s*"
)
_KOREA_LON_MIN: Final[float] = 124.0
_KOREA_LON_MAX: Final[float] = 132.0
_KOREA_LAT_MIN: Final[float] = 33.0
_KOREA_LAT_MAX: Final[float] = 43.0


def _in_korea_bbox(lon: float, lat: float) -> bool:
    return _KOREA_LON_MIN <= lon <= _KOREA_LON_MAX and _KOREA_LAT_MIN <= lat <= _KOREA_LAT_MAX


def _validated_lonlat(lon: float, lat: float) -> tuple[float, float] | None:
    """한국 bbox 검증 — 순서 뒤집힘이면 swap, 둘 다 아니면 None."""
    if _in_korea_bbox(lon, lat):
        return (lon, lat)
    if _in_korea_bbox(lat, lon):
        return (lat, lon)
    return None


def parse_kcisa_coordinates(text: str | None) -> tuple[float, float] | None:
    """KCISA ``COORDINATES`` 텍스트 → ``(lon, lat)`` (실측 3형식 + 공백 변형).

    - ``"N37.545904, E126.92094"`` — N/E 접두, lat-lon 순.
    - ``"35.86561079 , 128.6083915"`` / ``"37.54497283 126.9676467"`` — 평문
      lat-lon 순 (구분자 콤마/공백 변형).
    - ``"위도:37.39860599, 경도:126.6432039"`` — 한글 축 라벨. 2026-08-15
      재등록된 아동서점 795행이 전부 이 형식이다(실측).

    결과는 한국 bbox(lon 124~132, lat 33~43)로 검증하고 평문 순서 뒤집힘은
    bbox로 감지해 교정한다. 파싱 실패/범위 밖이면 ``None``(좌표 없음 처리 —
    주소 단서 경로).
    """
    if text is None:
        return None
    normalized = _KOREAN_AXIS_SPACING_RE.sub(r"\1:", text.strip())
    tokens = [token for token in re.split(r"[,\s]+", normalized) if token]
    if len(tokens) != 2:
        return None
    parsed: list[tuple[str | None, float]] = []
    for token in tokens:
        match = _COORD_TOKEN_RE.match(token)
        if match is None:
            return None
        label = match.group("label")
        raw_axis = match.group("axis")
        if label is not None:
            axis: str | None = _KOREAN_AXIS_LABELS[label]
        else:
            axis = raw_axis.upper() if raw_axis else None
        value = float(match.group("value"))
        if axis == "S":
            axis, value = "N", -value
        elif axis == "W":
            axis, value = "E", -value
        parsed.append((axis, value))
    axes = [axis for axis, _value in parsed]
    if axes[0] is not None and axes[1] is not None:
        if set(axes) != {"N", "E"}:
            return None
        by_axis = dict(parsed)
        lat, lon = by_axis["N"], by_axis["E"]
        return (lon, lat) if _in_korea_bbox(lon, lat) else None
    # 평문(접두 없음/부분) — 실측 순서는 lat, lon.
    lat, lon = parsed[0][1], parsed[1][1]
    return _validated_lonlat(lon, lat)


# ── 컬럼 추출 helper ─────────────────────────────────────────────────────

_PLACEHOLDER_TEXTS: Final[frozenset[str]] = frozenset({"정보없음", "-"})
"""실측 CSV의 placeholder 값 — tel/url 등 보조 필드에서 None 처리."""


def _row_text(row: Mapping[str, Any], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = row.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return None


def _row_float(row: Mapping[str, Any], keys: tuple[str, ...]) -> float | None:
    text = _row_text(row, keys)
    if text is None:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _aux_text(row: Mapping[str, Any], keys: tuple[str, ...]) -> str | None:
    """보조 필드(tel/url 등) — placeholder 값은 None."""
    text = _row_text(row, keys)
    if text is None or text in _PLACEHOLDER_TEXTS:
        return None
    return text


def _joined_categories(row: Mapping[str, Any], keys: tuple[str, ...]) -> str | None:
    parts = [part for part in (_row_text(row, (key,)) for key in keys) if part]
    return " > ".join(parts) if parts else None


@dataclass(frozen=True, slots=True)
class _ExtractedRow:
    """방언별 추출 결과 — bundle 빌드 공통 입력."""

    name: str | None
    raw_address: str | None
    lonlat: tuple[float, float] | None
    facility_info: dict[str, Any]


def _extract_kcisa_common(row: Mapping[str, Any]) -> _ExtractedRow:
    """공통 방언 A — media는 PLACENAME/MEDIATITLE, leisure_classes는 좌표 없음."""
    return _ExtractedRow(
        name=_row_text(row, ("TITLE", "PLACENAME")),
        raw_address=_row_text(row, ("ADDRESS",)),
        lonlat=parse_kcisa_coordinates(_row_text(row, ("COORDINATES",))),
        facility_info={
            "source_category": _joined_categories(row, ("CATEGORY1", "CATEGORY2", "CATEGORY3")),
            "tel": _aux_text(row, ("TEL",)),
            "url": _aux_text(row, ("URL",)),
            "media_title": _row_text(row, ("MEDIATITLE",)),
            "operating_time": _row_text(row, ("OPERATINGTIME",)),
        },
    )


def _extract_cntc_resrce(row: Mapping[str, Any]) -> _ExtractedRow:
    return _ExtractedRow(
        name=_row_text(row, ("TITLE",)),
        raw_address=_row_text(row, ("ADDRESS",)),
        lonlat=parse_kcisa_coordinates(_row_text(row, ("COORDINATES",))),
        facility_info={
            # `TYPE`은 아동서점 재등록본(484)의 분류 컬럼이다(예: `아동서점-아동서적`).
            # 기존 슬러그에는 `SUBJECT_KEYWORD`가 있으므로 동작이 바뀌지 않는다.
            "source_category": _row_text(row, ("SUBJECT_KEYWORD", "TYPE")),
            "tel": _aux_text(row, ("CONTACT_POINT",)),
            # 안정 id처럼 보이나 명세 보증이 없어 자연키로는 쓰지 않고 보존만.
            "cntc_resrce_id": _row_text(row, ("CNTC_RESRCE_ID", "LOCAL_ID")),
        },
    )


def _extract_split_coord(row: Mapping[str, Any]) -> _ExtractedRow:
    lat = _row_float(row, ("FCLTY_LA",))
    lon = _row_float(row, ("FCLTY_LO",))
    lonlat = _validated_lonlat(lon, lat) if lon is not None and lat is not None else None
    return _ExtractedRow(
        name=_row_text(row, ("FCLTY_NM",)),
        raw_address=_row_text(row, ("FCLTY_ROAD_NM_ADDR",)),
        lonlat=lonlat,
        facility_info={
            "source_category": _joined_categories(row, ("LCLAS_NM", "MLSFC_NM")),
            "tel": _aux_text(row, ("TEL_NO",)),
        },
    )


def _extract_korean_address(row: Mapping[str, Any]) -> _ExtractedRow:
    """골프장 현황 — 좌표 없음, ``지역``+``소재지`` 합성 주소 단서."""
    region = _row_text(row, ("지역",))
    location = _row_text(row, ("소재지",))
    if location is None:
        raw_address = region
    elif region is None or location.startswith(region):
        raw_address = location
    else:
        raw_address = f"{region} {location}"
    return _ExtractedRow(
        name=_row_text(row, ("이름",)),
        raw_address=raw_address,
        lonlat=None,
        facility_info={
            "source_category": _row_text(row, ("구분",)),
            "operator": _row_text(row, ("사업자",)),
            "hole_count": _row_text(row, ("홀",)),
        },
    )


_DIALECT_EXTRACTORS: Final[dict[McstDialect, Callable[[Mapping[str, Any]], _ExtractedRow]]] = {
    "kcisa_common": _extract_kcisa_common,
    "cntc_resrce": _extract_cntc_resrce,
    "split_coord": _extract_split_coord,
    "korean_address": _extract_korean_address,
}


# ── bundle 빌드 ──────────────────────────────────────────────────────────


def _coord_or_none(lonlat: tuple[float, float] | None) -> Coordinate | None:
    """좌표 쌍 → ``Coordinate``. 검증 실패면 좌표 미상(None) 격리.

    MCST CSV live에는 한국 경계 밖 좌표가 실존한다(T-212e 실측 —
    `lat=42.6406462, lon=131.679` row가 `Coordinate` 검증 ValueError로 dataset
    전체를 차단). #400(standard_data)과 동일 격리 패턴 — 좌표만 버리고 row는
    주소 단서로 적재(원본 raw_data 보존).
    """

    if lonlat is None:
        return None
    lon, lat = lonlat
    try:
        return Coordinate(lon=Decimal(str(lon)), lat=Decimal(str(lat)))
    except ValidationError:
        return None


async def _resolve_address(
    coord: Coordinate | None,
    *,
    fallback_admin: str | None,
    reverse_geocoder: ReverseGeocoder | None,
) -> Address:
    """좌표가 있으면 reverse로 bjd 보강, 없으면 provider 텍스트만 보존."""
    geo: Address | None = None
    if coord is not None and reverse_geocoder is not None:
        geo = await reverse_geocoder(coord)
    bjd_code = geo.bjd_code if geo is not None else None
    return Address(
        admin=(geo.admin if geo is not None else None) or fallback_admin,
        bjd_code=bjd_code,
        admin_dong_code=geo.admin_dong_code if geo is not None else None,
        sigungu_code=(
            (geo.sigungu_code if geo is not None else None) or extract_sigungu_code(bjd_code)
        ),
        sido_code=((geo.sido_code if geo is not None else None) or extract_sido_code(bjd_code)),
        zipcode=geo.zipcode if geo is not None else None,
        sido_name=geo.sido_name if geo is not None else None,
        sigungu_name=geo.sigungu_name if geo is not None else None,
    )


# 혼합 시설 CSV의 구조화된 분류에만 적용한다. 사업장명으로 업종을 추정하지 않는다.
_MCST_CATEGORY_LABELS: Final[Mapping[str, PlaceCategoryCode]] = {
    "식당": PlaceCategoryCode.FOOD_RESTAURANT,
    "펜션": PlaceCategoryCode.LODGING_PENSION,
    "박물관": PlaceCategoryCode.TOURISM_CULTURAL_FACILITY_MUSEUM,
    "미술관": PlaceCategoryCode.TOURISM_CULTURAL_FACILITY_ART_MUSEUM,
    "문예회관": PlaceCategoryCode.TOURISM_CULTURAL_FACILITY_CULTURE_CENTER,
    "관광지": PlaceCategoryCode.TOURISM,
    "여행지": PlaceCategoryCode.TOURISM,
    "명승지": PlaceCategoryCode.TOURISM,
    "공원": PlaceCategoryCode.TOURISM_NATURE_PARK,
    "대형레저시설": PlaceCategoryCode.TOURISM_ACTIVITY_LEISURE_SPORTS,
    "대형체육시설": PlaceCategoryCode.TOURISM_ACTIVITY_LEISURE_SPORTS,
    "전시/기념관": PlaceCategoryCode.TOURISM_CULTURAL_FACILITY,
    "영화/연극/공연": PlaceCategoryCode.TOURISM_CULTURAL_FACILITY,
    "캠핑": PlaceCategoryCode.LODGING_CAMPGROUND,
    "호텔": PlaceCategoryCode.LODGING_HOTEL,
    "관광호텔": PlaceCategoryCode.LODGING_HOTEL_TOURIST,
    "비즈니스호텔": PlaceCategoryCode.LODGING_HOTEL_BUSINESS,
    "한옥호텔": PlaceCategoryCode.LODGING_HOTEL_HANOK,
    "캠핑장": PlaceCategoryCode.LODGING_CAMPGROUND,
    "야영장": PlaceCategoryCode.LODGING_CAMPGROUND,
    "일반야영장": PlaceCategoryCode.LODGING_CAMPGROUND,
    "오토캠핑장": PlaceCategoryCode.LODGING_CAMPGROUND_AUTO,
    "자동차야영장": PlaceCategoryCode.LODGING_CAMPGROUND_AUTO,
    "카페": PlaceCategoryCode.FOOD_CAFE,
    "커피전문점": PlaceCategoryCode.FOOD_CAFE_COFFEE,
    "마트": PlaceCategoryCode.CONVENIENCE_MART,
    "대형마트": PlaceCategoryCode.CONVENIENCE_MART,
    "병원": PlaceCategoryCode.MEDICAL_HOSPITAL,
    "종합병원": PlaceCategoryCode.MEDICAL_HOSPITAL_GENERAL,
    "의원": PlaceCategoryCode.MEDICAL_HOSPITAL_CLINIC,
    "치과": PlaceCategoryCode.MEDICAL_HOSPITAL_DENTAL,
    "주차장": PlaceCategoryCode.TRANSPORT_PARKING,
    "민속마을": PlaceCategoryCode.TOURISM_HERITAGE_HANOK_FOLK_VILLAGE,
    "전통마을": PlaceCategoryCode.TOURISM_HERITAGE_HANOK_FOLK_VILLAGE,
    "한옥마을": PlaceCategoryCode.TOURISM_HERITAGE_HANOK_FOLK_VILLAGE,
}
_MCST_CATEGORY_ROOTS: Final[Mapping[str, PlaceCategoryCode]] = {
    "숙박": PlaceCategoryCode.LODGING,
    "숙박시설": PlaceCategoryCode.LODGING,
    "음식점": PlaceCategoryCode.FOOD_RESTAURANT,
    "음식점/유흥시설": PlaceCategoryCode.FOOD,
    "쇼핑": PlaceCategoryCode.CONVENIENCE,
    "의료": PlaceCategoryCode.MEDICAL,
    "의료시설": PlaceCategoryCode.MEDICAL,
    "교통": PlaceCategoryCode.TRANSPORT,
    "교통시설": PlaceCategoryCode.TRANSPORT,
}


_FIXED_FEATURE_CATEGORIES: Final[dict[str, str]] = {
    # 북카페는 카페다(소유자 결정 2026-11-16). 목록 분류(spec.category)는 feature_id seed라
    # 그대로 두고 표시 분류만 바꾼다 — 재적재가 같은 행을 같은 ID로 갱신한다.
    "cafe_bookstores_csv": PlaceCategoryCode.FOOD_CAFE.value,
}


def _structured_category(row: Mapping[str, Any], spec: McstDatasetSpec) -> str:
    """물리 업종이 없는 테마 원천을 관광/문화시설로 단정하지 않는다."""
    fixed = _FIXED_FEATURE_CATEGORIES.get(spec.slug)
    if fixed is not None:
        return fixed
    if spec.slug not in {
        "pet_friendly_culture_facilities_csv",
        "barrier_free_places_csv",
        "family_infant_culture_facilities_csv",
        "media_famous_places_csv",
        "leisure_camping_facilities_csv",
    }:
        return spec.category
    # 캠핑·촬영지 목록은 목록 자체가 업종을 말한다(촬영지 = 관광 Tier 1). 촬영지의 공식 CSV는 TYPE이
    # 전부 비어 있어서 미분류로 내리면 목록 전체가 관광 필터·검색 그룹에서 빠진다(2026-11-10 운영
    # 회귀, 8,799/8,803). 업종을 이름으로 만들어 넣지는 않는다 — Tier 1에서 멈춘다.
    fallback = (
        spec.category
        if spec.slug in {"leisure_camping_facilities_csv", "media_famous_places_csv"}
        else PlaceCategoryCode.UNCLASSIFIED.value
    )
    labels = [
        re.sub(r"\s+", "", _row_text(row, (key,)) or "")
        for key in ("CATEGORY1", "CATEGORY2", "CATEGORY3")
    ]
    if not any(labels) and spec.slug == "media_famous_places_csv":
        # FORMAT은 drama/movie 등 촬영 매체이며 물리 업종이 아니다.
        labels = [re.sub(r"\s+", "", _row_text(row, ("TYPE",)) or "")]
    codes = [_MCST_CATEGORY_LABELS[label] for label in labels if label in _MCST_CATEGORY_LABELS]
    root = _MCST_CATEGORY_ROOTS.get(labels[0])
    domains = {code.value[:2] for code in codes}
    if root is not None:
        domains.add(root.value[:2])
    if len(domains) > 1:
        return fallback
    if codes:
        # 같은 대분류여도 호텔/야영장처럼 서로 다른 업종 tuple은 확정하지 않는다.
        for parent, child in zip(codes, codes[1:], strict=False):
            if not child.value.startswith(parent.value.rstrip("0")):
                return fallback
        return codes[-1].value
    if root is not None and root.value[:2] != spec.category[:2]:
        return root.value
    return fallback


_MCST_NAME_PRESENCE: Final[ProviderFieldPresence] = ProviderFieldPresence(
    normalizer_revision="mcst-name-v1", supplied_fields=frozenset({"core.name"})
)


def _build_bundle(
    *,
    spec: McstDatasetSpec,
    name: str,
    coord: Coordinate | None,
    address: Address,
    raw_address: str | None,
    facility_info: dict[str, Any],
    raw_data: dict[str, Any],
    fetched_at: datetime,
) -> FeatureBundle:
    category = _structured_category(raw_data, spec)
    natural_key = "::".join([name, raw_address or ""])
    payload_hash = make_payload_hash(raw_data)
    source_record_key = make_source_record_key(
        provider=MCST_PROVIDER_NAME,
        dataset_key=spec.dataset_key,
        source_entity_type=spec.entity_type,
        source_entity_id=natural_key,
        raw_payload_hash=payload_hash,
    )
    feature_id = make_feature_id(
        bjd_code=address.bjd_code,
        kind=FeatureKind.PLACE.value,
        category=spec.category,
        source_type=f"{MCST_PROVIDER_NAME}:{spec.dataset_key}",
        source_natural_key=natural_key,
    )
    feature = Feature(
        feature_id=feature_id,
        provider_natural_key=natural_key,
        kind=FeatureKind.PLACE,
        name=name,
        coord=coord,
        address=address,
        category=category,
        marker_icon=mapbox_maki_icon_or_none(category) or _DEFAULT_MCST_ICON,
        marker_color=MCST_MARKER_COLOR,
        detail=PlaceDetail(
            feature_id=feature_id,
            place_kind=spec.place_kind,
            facility_info={k: v for k, v in facility_info.items() if v is not None},
        ),
    )
    source_record = SourceRecord(
        provider=normalize_provider_name(MCST_PROVIDER_NAME),
        dataset_key=spec.dataset_key,
        source_entity_type=spec.entity_type,
        source_entity_id=natural_key,
        raw_payload_hash=payload_hash,
        raw_data=raw_data,
        fetched_at=fetched_at,
        source_record_key=source_record_key,
    )
    source_link = SourceLink(
        feature_id=feature_id,
        source_record_key=source_record_key,
        source_role=SourceRole.PRIMARY,
        match_method="natural_key",
        confidence=100,
    )
    return FeatureBundle(
        feature=feature,
        source_record=source_record,
        source_link=source_link,
        # 검증된 원천 이름만 선언한다. 파생 marker/Geo/DTO 기본 None을 supplied로 추정하지 않는다.
        provider_field_presence=_MCST_NAME_PRESENCE,
    )


async def file_rows_to_bundles(
    rows: Iterable[Mapping[str, Any]],
    *,
    slug: str,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None = None,
) -> list[FeatureBundle]:
    """MCST 파일데이터 CSV rows → place ``FeatureBundle`` (slug 메타표 기반).

    ``slug``는 ``MCST_FILE_DATASETS`` 키여야 한다(아니면 ``KeyError`` — 호출
    오타가 조용히 빈 dataset이 되지 않게). 컬럼 추출은 spec의 방언으로 분기하고,
    이름이 없거나 좌표·주소가 모두 없는 row는 식별/위치 단서가 없어 건너뛴다.
    반려동물 목록의 반려 업종 행(:data:`MCST_PET_BUSINESS_CATEGORIES`)도 건너뛴다(ADR-121 D2).
    """
    spec = MCST_FILE_DATASETS[slug]
    extractor = _DIALECT_EXTRACTORS[spec.dialect]
    geocoder = cached_reverse_geocoder(reverse_geocoder) if reverse_geocoder is not None else None
    bundles: list[FeatureBundle] = []
    for row in rows:
        if is_mcst_pet_business_row(slug, row):
            continue
        extracted = extractor(row)
        name = normalize_korean_text(extracted.name)
        raw_address = normalize_korean_text(extracted.raw_address)
        coord = _coord_or_none(extracted.lonlat)
        if name is None or (coord is None and raw_address is None):
            continue
        address = await _resolve_address(
            coord,
            fallback_admin=raw_address,
            reverse_geocoder=geocoder,
        )
        raw_data = {str(key): value for key, value in row.items()}
        bundles.append(
            _build_bundle(
                spec=spec,
                name=name,
                coord=coord,
                address=address,
                raw_address=raw_address,
                facility_info=extracted.facility_info,
                raw_data=raw_data,
                fetched_at=fetched_at,
            )
        )
    return bundles
