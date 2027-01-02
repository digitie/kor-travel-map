"""Dagster consistency/dedup refresh 운영 job."""

import math
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from decimal import Decimal
from time import monotonic
from typing import TYPE_CHECKING, Any, Final, cast

from kortravelcommon.collection_load import delete_old_loads
from kortravelcommon.ops.purge import purge_older_than
from kortravelmap.category import PlaceCategoryCode
from kortravelmap.client import (
    DEDUP_RESCORE_BATCH_SIZE,
    dedup_regression_metadata,
    dedup_regressions_from_metadata,
)
from kortravelmap.core.dedup import DEDUP_MATCH_MODES
from kortravelmap.dto import Coordinate
from kortravelmap.infra.consistency import DEDUP_PENDING_WARN_THRESHOLD
from kortravelmap.infra.dedup_refresh_repo import (
    DEDUP_REFRESH_DEFAULT_LIMIT,
    DedupRefreshScope,
)
from kortravelmap.infra.models import collection_load_table_pair

from dagster import (
    MAX_RUNTIME_SECONDS_TAG,
    Array,
    Backoff,
    Bool,
    Failure,
    Field,
    Int,
    Jitter,
    OpExecutionContext,
    Permissive,
    RetryPolicy,
    job,
    op,
)

from .run_priority import run_priority_tags, step_priority_tags
from .schedule_factory import KST_TIMEZONE, map_schedule

if TYPE_CHECKING:
    from kortravelmap.client import AsyncKorTravelMapClient, DedupRefreshResult
    from kortravelmap.geocoding import ReverseGeocoder
    from kortravelmap.infra.consistency import ConsistencyReport

_PERMISSIVE_CONFIG = cast(Any, Permissive)

__all__ = [
    "CACHE_TARGET_SNAPSHOT_GC_JOB_TAGS",
    "CACHE_TARGET_SNAPSHOT_GC_SCHEDULES",
    "CONSISTENCY_DEDUP_REFRESH_JOB_TAGS",
    "CONSISTENCY_DEDUP_REFRESH_SCHEDULES",
    "DEFAULT_DEDUP_SCOPE_PAIRS",
    "DEFAULT_DEDUP_SIBLING_SCOPES",
    "MAINTENANCE_RETRY_POLICY",
    "MAINTENANCE_JOBS",
    "MAINTENANCE_SCHEDULES",
    "FINDING_PURGE_DEFAULT_RETENTION",
    "NOTICE_PURGE_DEFAULT_RETENTION",
    "cache_target_snapshot_gc_job",
    "check_admin_feature_codes_op",
    "check_base_reprojection_queue_op",
    "check_dedup_refresh_outcome_op",
    "consistency_dedup_refresh_job",
    "drain_expired_cache_target_snapshots_op",
    "purge_expired_notices_op",
    "purge_ops_console_records_op",
    "purge_ops_event_ledger_op",
    "purge_resolved_integrity_findings_op",
    "refresh_dedup_candidates_op",
    "rescore_stale_dedup_reviews_op",
    "run_consistency_check_op",
]

CONSISTENCY_DEDUP_REFRESH_JOB_TAGS: Final[dict[str, str]] = {
    "kor_travel_map.job_scope": "maintenance",
    "kor_travel_map.job_kind": "consistency_dedup_refresh",
    "kor_travel_map.timezone": KST_TIMEZONE,
}
"""consistency/dedup refresh Dagster job 공통 tag."""

CACHE_TARGET_SNAPSHOT_GC_JOB_TAGS: Final[dict[str, str]] = {
    "kor_travel_map.job_scope": "maintenance",
    "kor_travel_map.job_kind": "cache_target_snapshot_gc",
    "kor_travel_map.timezone": KST_TIMEZONE,
}
"""cache-target snapshot background GC job 공통 tag."""

MAINTENANCE_RETRY_POLICY: Final[RetryPolicy] = RetryPolicy(
    max_retries=3,
    delay=60,
    backoff=Backoff.EXPONENTIAL,
    jitter=Jitter.PLUS_MINUS,  # Dagster PLUS_MINUS = ±delay(60초), 2026-11-23 감사 P2
)
"""consistency/dedup maintenance op 공통 retry policy."""

_DEDUP_REFRESH_CONFIG_SCHEMA: Final[dict[str, object]] = {
    "pairs": Field(
        Array(_PERMISSIVE_CONFIG()),
        default_value=[],
        description=(
            "cross-provider dedup scope pair 목록. 각 항목은 "
            "{left:{provider,dataset_key?}, right:{provider,dataset_key?}, max_distance_m?, "
            "match?: score|same_name|score_or_same_name|score_or_proximity|route_overlap, "
            "buffer_m?, min_overlap_ratio?}."
        ),
    ),
    "sibling_scopes": Field(
        Array(_PERMISSIVE_CONFIG()),
        default_value=[],
        description="within-dataset sibling dedup scope 목록.",
    ),
    "include_auto_merge": Field(
        Bool,
        default_value=True,
        description="auto_merge 후보까지 큐에 포함할지 여부.",
    ),
    "limit": Field(
        Int,
        default_value=DEDUP_REFRESH_DEFAULT_LIMIT,
        description="scope별 feature 조회 기본 상한.",
    ),
}

_DEDUP_RESCORE_CONFIG_SCHEMA: Final[dict[str, object]] = {
    "batch_size": Field(
        Int,
        default_value=DEDUP_RESCORE_BATCH_SIZE,
        description="재채점 한 묶음(읽기·쓰기 transaction 하나)의 pending 행 수.",
    ),
}

_CONSISTENCY_CONFIG_SCHEMA: Final[dict[str, object]] = {
    "persist": Field(
        Bool,
        default_value=True,
        description="ops.feature_consistency_reports에 리포트를 저장할지 여부.",
    ),
    "sample_limit": Field(
        Int,
        default_value=20,
        description="case별 sample id 상한.",
    ),
    "dedup_pending_threshold": Field(
        Int,
        default_value=DEDUP_PENDING_WARN_THRESHOLD,
        description="F4 pending dedup backlog WARN 임계값.",
    ),
}

_CACHE_TARGET_SNAPSHOT_GC_CONFIG_SCHEMA: Final[dict[str, object]] = {
    "max_batches": Field(
        Int,
        default_value=2_000,
        description="실행당 최대 batch 수(기본 item 처리 용량 2,000,000건).",
    ),
    "max_seconds": Field(
        Int,
        default_value=3_300,
        description="hourly schedule 다음 실행 전 drain 종료 시간 예산(초).",
    ),
    "item_limit": Field(
        Int,
        default_value=1_000,
        description="system별 transaction에서 삭제할 snapshot item 상한.",
    ),
    "header_limit": Field(
        Int,
        default_value=100,
        description="system별 transaction에서 삭제할 빈 snapshot header 상한.",
    ),
    "batch_statement_timeout_ms": Field(
        Int,
        default_value=30_000,
        description="각 GC/observation transaction의 PostgreSQL statement timeout(ms).",
    ),
    "referenced_item_ceiling": Field(
        Int,
        default_value=16_800_000,
        description="영구 참조 snapshot item 보존량 alert ceiling.",
    ),
    "referenced_header_ceiling": Field(
        Int,
        default_value=168,
        description="영구 참조 snapshot header 보존량 alert ceiling.",
    ),
    "referenced_item_growth_ceiling_per_hour": Field(
        Int,
        default_value=100_000,
        description="직전 적격 baseline 대비 referenced item 시간당 증가 alert ceiling.",
    ),
    "referenced_header_growth_ceiling_per_hour": Field(
        Int,
        default_value=1,
        description="직전 적격 baseline 대비 referenced header 시간당 증가 alert ceiling.",
    ),
    "referenced_growth_min_interval_seconds": Field(
        Int,
        default_value=300,
        description="증가율 alert를 평가할 두 관측 사이 최소 간격(초).",
    ),
    "observation_retention_days": Field(
        Int,
        default_value=90,
        description="run별 referenced count 관측 이력 보존 일수.",
    ),
    "snapshot_table_byte_ceiling": Field(
        Int,
        default_value=2_000_000_000,
        description="snapshot 두 relation의 table/TOAST bytes alert ceiling.",
    ),
    "snapshot_index_byte_ceiling": Field(
        Int,
        default_value=1_000_000_000,
        description="snapshot 두 relation의 index bytes alert ceiling.",
    ),
    "snapshot_dead_tuple_ceiling": Field(
        Int,
        default_value=100_000,
        description="snapshot 두 relation의 pg_stat dead tuple alert ceiling.",
    ),
    "snapshot_vacuum_lag_ceiling_seconds": Field(
        Int,
        default_value=7_200,
        description="snapshot relation 중 가장 오래된 최근 vacuum age alert ceiling(초).",
    ),
}


def _category_codes(*prefixes: str) -> list[str]:
    """``PlaceCategoryCode`` 중 접두사가 맞는 코드(dedup scope ``categories``는 정확 일치다)."""
    return sorted(code.value for code in PlaceCategoryCode if code.value.startswith(prefixes))


_TOURAPI_ATTRACTIONS: Final[Mapping[str, object]] = {
    "provider": "python-visitkorea-api",
    "dataset_key": "visitkorea_tourist_attractions",
}
#: TourAPI 관광지 dedup은 **범주로 묶어** 비교한다(#1459). 비교가 O(left×right) 순수 Python이라
#: 1만 9천 건 전체를 큰 provider와 곱하면 n150에서 refresh 한 번이 수십 분이 된다. 같은 실세계
#: 관광지는 범주도 같은 묶음에 들어간다(이름 0.45 + 거리 0.35 + 범주 0.20 — 범주가 다르면
#: 0.80이 상한이라 어차피 자동 병합되지 않는다).
_TOURAPI_HERITAGE: Final = _category_codes("0107")
_TOURAPI_NATURE: Final = _category_codes("0102")
#: MCST 파일데이터 중 관광지와 겹칠 수 있는 범주(관광·문화시설·국가유산·자연명소·테마파크).
#: 음식점·숙박 슬러그는 뺀다.
_TOURAPI_MCST_OVERLAP: Final = sorted(
    {PlaceCategoryCode.TOURISM.value, *_category_codes("0101", "0104", "0105", "0107")}
)
_TOURAPI_BEACH: Final = [PlaceCategoryCode.TOURISM_NATURE_BEACH.value]
#: MOIS 관광 슬러그 중 TourAPI 관광지와 겹칠 수 있는 범주(관광사업체·박물관·전통사찰·유람선·
#: 관광궤도·유원시설). 체육시설(01080400)은 MOIS 쪽 수가 너무 많아 뺀다. 골프장·캠핑장은
#: 레포츠(28) 전용 쌍이 따로 본다.
_TOURAPI_MOIS_OVERLAP: Final = sorted(
    {
        PlaceCategoryCode.TOURISM.value,
        *_category_codes("0101", "0104"),
        PlaceCategoryCode.TOURISM_HERITAGE_TEMPLE.value,
        PlaceCategoryCode.TOURISM_ACTIVITY_RAIL_CABLE.value,
        PlaceCategoryCode.TOURISM_ACTIVITY_CRUISE.value,
    }
)
_TOURAPI_CAMPGROUND: Final = _category_codes("0306")
_TOURAPI_GOLF: Final = [PlaceCategoryCode.TOURISM_ACTIVITY_GOLF.value]
#: 관광지 표준데이터와 견줄 TourAPI 범주 — 숙박(03)·레포츠 액티비티(0108)는 그 표준데이터에 없다.
_TOURAPI_STANDARD_ATTRACTION_OVERLAP: Final = sorted(
    code.value
    for code in PlaceCategoryCode
    if code.value.startswith(("01", "04")) and not code.value.startswith("0108")
)
_TOURAPI_SCOPE_LIMIT: Final = 40000
"""TourAPI 쌍의 양쪽 scope 상한 — 기본 5,000이면 최근 갱신분만 비교된다(국가유산·MOIS 관광도
5,000을 넘을 수 있다). 비교 비용은 ``core.dedup``의 상한 가지치기(범주가 다르면 28 m 밖은
이름을 보지 않는다)와 이름 정규화 캐시가 묶는다."""


_TOURAPI_GOCAMPING: Final[Mapping[str, object]] = {
    "provider": "python-visitkorea-api",
    "dataset_key": "tourapi_gocamping",
}


def _gocamping_pair(right: Mapping[str, object]) -> Mapping[str, object]:
    """고캠핑(ADR-130 결정 12) ↔ 같은 캠핑장 범주(0306)를 싣는 원천.

    고캠핑은 전부 0306이라 왼쪽은 dataset만으로 좁힌다(3천여 건). 범주는 0306 단위로 비교한다
    (``core.scoring.DEDUP_CATEGORY_FAMILIES`` — 고캠핑 ``03060000``과 MOIS ``03060100``이
    같은 범주다). 같은 범주 쌍은 이름만 같아도 거리와 무관하게 0.65가 되어 전국 동명 캠핑장이 쌍이
    되므로 반경(:data:`_PLACE_RADIUS_M`)으로 끊는다.
    """
    return {
        "left": {**_TOURAPI_GOCAMPING, "limit": _TOURAPI_SCOPE_LIMIT},
        "right": {**right, "limit": _TOURAPI_SCOPE_LIMIT},
        "max_distance_m": _PLACE_RADIUS_M,
    }


def _tourapi_pair(
    left_categories: Sequence[str] | None, right: Mapping[str, object]
) -> Mapping[str, object]:
    left: dict[str, object] = {**_TOURAPI_ATTRACTIONS, "limit": _TOURAPI_SCOPE_LIMIT}
    if left_categories is not None:
        left["categories"] = list(left_categories)
    return {"left": left, "right": {**right, "limit": _TOURAPI_SCOPE_LIMIT}}


_PAIR_MATCH_MODES: Final[frozenset[str]] = DEDUP_MATCH_MODES | {"route_overlap"}
_POINT_PAIR_KEYS: Final[frozenset[str]] = frozenset({"left", "right", "match", "max_distance_m"})
_ROUTE_PAIR_KEYS: Final[frozenset[str]] = frozenset(
    {"left", "right", "match", "buffer_m", "min_overlap_ratio"}
)

_PLACE_RADIUS_M: Final = 300
"""점 원천 겹침 쌍의 기본 반경. 같은 시설을 서로 다른 지오코딩으로 찍은 거리(2026-11-10 prod
실측: 캠핑장 100 m→300 m에서 후보 122→136, 1 km에서 151 — 1 km 쪽은 다른 시설이 섞인다)."""
_SCOPE_LIMIT: Final = 50_000
"""원천 겹침 쌍의 scope 상한 — 반경 blocking 쌍은 오른쪽을 왼쪽 반경 안만 읽으므로 이것은
왼쪽 전체·오른쪽 반경 안 전체를 덮는 안전 상한이다."""

_VISITING_BREWERIES: Final[Mapping[str, object]] = {
    "provider": "python-datagokr-api",
    "dataset_key": "datagokr_visiting_breweries",
}

def _standard_overlap(
    left: str, provider: str, right: str, match: str = "score_or_same_name"
) -> Mapping[str, object]:
    """표준데이터 한 자료 ↔ 이미 있는 관광 원천. 반경 300 m에서 검토 후보로 올린다."""
    return {
        "left": {"provider": "data.go.kr-standard", "dataset_key": left, "limit": _SCOPE_LIMIT},
        "right": {"provider": provider, "dataset_key": right, "limit": _SCOPE_LIMIT},
        "max_distance_m": _PLACE_RADIUS_M,
        "match": match,
    }


#: 2026-11-10 원천 겹침 조사(#1468 C)에서 규칙이 없던 쌍. 모두 **검토 큐에 올릴 뿐**이고
#: 병합은 관리자가 한다. master 자동 선정은 원천 우선순위(``core.scoring.SOURCE_PRIORITY``·
#: ``DATASET_SOURCE_PRIORITY``)가 정한다.
#: 괄호 안 수는 2026-11-10 prod 기준 예상 후보 수다.
#:
#: MCST가 낀 쌍(캠핑장 MOIS↔MCST, 세계음식↔MOIS, 박물관 표준데이터↔MCST)은 여기 두지
#: 않는다 — ADR-121이 MCST 테마 목록을 기존 Feature의 속성으로 붙이는 attach 엔진으로
#: 처리한다(#1468 A). 예외는 촬영지(media_famous_places) ↔ 국가유산 쌍과, 테마 목록이 아닌
#: 공연·전시 일정 ↔ TourAPI 행사 쌍이다 — 아래 주석.
_SOURCE_OVERLAP_PAIRS: Final[tuple[Mapping[str, object], ...]] = (
    # MCST 촬영지 ↔ 국가유산 지정 유산(T-DEDUP-MEDIA-HERITAGE). 촬영지는 속성이 아니라
    # 장소다(ADR-121 D3) — 붙일 곳을 못 찾은 행은 MCST 장소 Feature로 남는다. 붙임 반경
    # (150 m)은 서원·사찰 같은 넓은 유산 경내에서 모자라고(prod 2026-12-04: "도산서원" ↔
    # "안동 도산서원" 316 m, "영주소수서원" ↔ "영주 소수서원" 32 m), 이 쌍을 보는 dedup
    # scope도 없었다. 범주가 달라(01000000 ↔ 0107) 점수 상한이 0.80이고 28 m 밖이면 0.65에
    # 못 미치므로 이름이 같을 때 올린다 — 이름 키는 자기 지역명 접두를 뗀 이름까지 본다
    # (``core.dedup.place_name_keys``). 점수 규칙은 붙이지 않는다 — 좌표 없는 국가유산은 주소
    # 지오코딩으로 같은 점에 모여 "불국사" ↔ "불국사 다보탑" 같은 부속 유산이 범주 0으로도 0.65를
    # 넘는다(리뷰). 검토 큐에 올릴 뿐이고 master는 국가유산청(45 > 20)이다.
    {
        "left": {
            "provider": "python-mcst-api",
            "dataset_key": "mcst_media_famous_places_csv",
            "limit": _SCOPE_LIMIT,
        },
        "right": {
            "provider": "python-krheritage-api",
            "dataset_key": "krheritage_heritage_features",
            "limit": _SCOPE_LIMIT,
        },
        "max_distance_m": 1000,
        "match": "same_name",
    },
    {
        "left": {
            "provider": "python-mcst-api",
            "dataset_key": "mcst_media_famous_places_csv",
            "limit": _SCOPE_LIMIT,
        },
        "right": {
            "provider": "python-krheritage-api",
            "dataset_key": "krheritage_extended_heritages",
            "limit": _SCOPE_LIMIT,
        },
        "max_distance_m": 1000,
        "match": "same_name",
    },
    # TourAPI 축제(유일한 축제 원천, 449) ↔ 국가유산 행사(#1473). 2026-11-10 실측: 같은 기간·
    # 51~325 m의 "OO 국가유산야행" ↔ "OO 국가유산 야행" 4쌍(정선·함안·담양). 행사장 표기가 달라
    # 회차 비교가 unknown이라 자동 병합 없이 검토 큐에 오른다. master는 국가유산청(45 > 30).
    {
        "left": {
            "provider": "python-visitkorea-api",
            "dataset_key": "visitkorea_festivals",
            "kinds": ["event"],
            "limit": _SCOPE_LIMIT,
        },
        "right": {
            "provider": "python-krheritage-api",
            "dataset_key": "krheritage_event_list",
            "kinds": ["event"],
            "limit": _SCOPE_LIMIT,
        },
        "max_distance_m": 1000,
        "match": "score_or_same_name",
    },
    # 도시공원 표준데이터(ADR-132, 적재 6천 — 어린이·소·묘지공원 제외) ↔ TourAPI 관광지
    # 공원(01050200, "VE03 도시공원" 등). 큰 공원(호수공원·근린공원)이 양쪽에 있다. 오른쪽이
    # 커서 반경으로 끊고, 이름이 같은데 지오코딩 차이로 점수가 모자란 쌍도 올린다.
    # 병합하면 남는 Feature(master)는 원천 우선순위(표준데이터 35 > TourAPI 30)로 고르지만,
    # base field를 쓰는 **대표 원천**은 ADR-133의 "가장 먼저 붙은 살아 있는 primary"다 —
    # TourAPI 공원이 먼저 적재돼 있으므로 TourAPI가 대표가 되고, 표준데이터의 이름·좌표·
    # ``facility_info``(``park_se``·면적·시설)는 보조 관측(``feature_secondary_source_fields``)
    # 으로 간다. 왼쪽이 도시공원이다 — TourAPI가 왼쪽인 쌍은 ``_tourapi_pair``(범주 묶음·
    # 상한 40,000) 규약이다.
    {
        "left": {
            "provider": "data.go.kr-standard",
            "dataset_key": "datagokr_city_parks",
            "limit": _SCOPE_LIMIT,
        },
        "right": {
            "provider": "python-visitkorea-api",
            "dataset_key": "visitkorea_tourist_attractions",
            "categories": [PlaceCategoryCode.TOURISM_NATURE_PARK.value],
            "limit": _SCOPE_LIMIT,
        },
        "max_distance_m": _PLACE_RADIUS_M,
        "match": "score_or_same_name",
    },
    # 관광지 표준데이터(지정 관광지, 수변공원·호수공원 등) ↔ 도시공원 표준데이터(ADR-132). 같은
    # provider의 다른 dataset이라 우선순위가 같다 — master는 좌표 → updated_at 순으로 정한다.
    {
        "left": {
            "provider": "data.go.kr-standard",
            "dataset_key": "datagokr_tourist_attractions",
            "limit": _SCOPE_LIMIT,
        },
        "right": {
            "provider": "data.go.kr-standard",
            "dataset_key": "datagokr_city_parks",
            "limit": _SCOPE_LIMIT,
        },
        "max_distance_m": _PLACE_RADIUS_M,
        "match": "score_or_same_name",
    },
    # 농어촌체험휴양마을 표준데이터(ADR-132, 1,261) ↔ TourAPI 관광지 — TourAPI는 같은 체험마을을
    # 체험 관광지로 싣는다(범주가 서로 달라 점수 상한 0.80). 반경 300 m 안에서 점수 또는 같은 이름.
    # 병합 master는 원천 우선순위(35 > 30)지만 base field는 ADR-133 대표(먼저 붙은 TourAPI)가 쓰고,
    # 체험마을 표준데이터 값은 보조 관측으로 간다(도시공원 쌍과 같다).
    {
        "left": {
            "provider": "data.go.kr-standard",
            "dataset_key": "datagokr_rural_experience_villages",
            "limit": _SCOPE_LIMIT,
        },
        "right": {
            "provider": "python-visitkorea-api",
            "dataset_key": "visitkorea_tourist_attractions",
            "limit": _SCOPE_LIMIT,
        },
        "max_distance_m": _PLACE_RADIUS_M,
        "match": "score_or_same_name",
    },
    # 체험마을 ↔ 관광지 표준데이터 — 관광지로 지정된 체험마을이 양쪽에 있을 수 있다.
    {
        "left": {
            "provider": "data.go.kr-standard",
            "dataset_key": "datagokr_rural_experience_villages",
            "limit": _SCOPE_LIMIT,
        },
        "right": {
            "provider": "data.go.kr-standard",
            "dataset_key": "datagokr_tourist_attractions",
            "limit": _SCOPE_LIMIT,
        },
        "max_distance_m": _PLACE_RADIUS_M,
        "match": "score_or_same_name",
    },
    # 찾아가는 양조장(64) ↔ TourAPI 관광지. TourAPI도 양조장을 관광지로 싣는다. 2026-12-22 prod
    # 읽기 전용 비교: 좌표를 얻은 56곳 중 점수로 17쌍(0~104 m), 근접 규칙으로 3쌍이 더 오른다.
    # 셋은 이름이 다른 같은 곳("시나브로 와이너리(불휘농장)" ↔ "불휘농장" 39 m)이나 같은 운영자의
    # 시설("신평양조장" ↔ "양조문화원" 0 m)이다. master는 먼저 있던 TourAPI 장소다(dataset 보정).
    {
        "left": {**_VISITING_BREWERIES, "limit": _SCOPE_LIMIT},
        "right": {**_TOURAPI_ATTRACTIONS, "limit": _SCOPE_LIMIT},
        "max_distance_m": _PLACE_RADIUS_M,
        "match": "score_or_proximity",
    },
    # 찾아가는 양조장 ↔ 체험마을 표준데이터. 양조장이 체험마을로도 등록된다("밝은세상영농조합" ↔
    # "밝은세상마을" 같은 주소, 9 m).
    {
        "left": {**_VISITING_BREWERIES, "limit": _SCOPE_LIMIT},
        "right": {
            "provider": "data.go.kr-standard",
            "dataset_key": "datagokr_rural_experience_villages",
            "limit": _SCOPE_LIMIT,
        },
        "max_distance_m": _PLACE_RADIUS_M,
        "match": "score_or_same_name",
    },
    # 향토문화유산 ↔ 국가유산·TourAPI·지정 관광지. 나라와 시도가 지정한 것은 받을 때 빼지만,
    # 이름만 다르게 적힌 같은 곳이 남는다.
    _standard_overlap(
        "datagokr_local_heritages", "python-krheritage-api", "krheritage_heritage_features"
    ),
    _standard_overlap(
        "datagokr_local_heritages", "python-krheritage-api", "krheritage_extended_heritages"
    ),
    _standard_overlap(
        "datagokr_local_heritages", "python-visitkorea-api", "visitkorea_tourist_attractions"
    ),
    _standard_overlap(
        "datagokr_local_heritages", "data.go.kr-standard", "datagokr_tourist_attractions"
    ),
    # 온천은 온천지구 이름이라 같은 자리의 숙박·목욕장과 이름이 같을 때만 본다.
    _standard_overlap(
        "datagokr_hot_springs",
        "python-visitkorea-api",
        "visitkorea_tourist_attractions",
        "same_name",
    ),
    _standard_overlap(
        "datagokr_hot_springs", "data.go.kr-standard", "datagokr_tourist_attractions", "same_name"
    ),
    # 관광안내소는 관광지 안에 있는 별개 시설이다. 이름까지 같을 때만 같은 곳일 수 있다.
    _standard_overlap(
        "datagokr_tourist_information_centers",
        "python-visitkorea-api",
        "visitkorea_tourist_attractions",
        "same_name",
    ),
    # 공연·전시 일정 ↔ TourAPI 축제·공연·행사.
    {
        "left": {
            "provider": "python-mcst-api",
            "dataset_key": "mcst_culture_events",
            "kinds": ["event"],
            "limit": _SCOPE_LIMIT,
        },
        "right": {
            "provider": "python-visitkorea-api",
            "dataset_key": "visitkorea_festivals",
            "kinds": ["event"],
            "limit": _SCOPE_LIMIT,
        },
        "max_distance_m": 1000,
        "match": "score_or_same_name",
    },
)


DEFAULT_DEDUP_SCOPE_PAIRS: Final[tuple[Mapping[str, object], ...]] = (
    # KNPS 문화시설/사찰(cultural_resources) ↔ 국가유산(krheritage) — 동일 사찰·문화재가
    # 양 provider에 중복 적재될 수 있다(ADR-034 6단계 메모). 실제 중복만 threshold(0.65)
    # 이상으로 큐에 적재되므로 비중복은 노이즈가 되지 않는다.
    {
        "left": {"provider": "python-knps-api"},
        "right": {"provider": "python-krheritage-api"},
    },
    # 박물관/미술관(data.go.kr-standard) ↔ MOIS museums_and_art_galleries(ADR-034 9단계).
    # MOIS museums_and_art_galleries는 category 01040000(문화시설)으로 적재되므로 그 한
    # 카테고리로 좁힌다. standard 박물관/미술관은 01040000/01040100/01040200 모두 가능.
    {
        "left": {
            "provider": "data.go.kr-standard",
            "dataset_key": "datagokr_museums",
        },
        "right": {
            "provider": "python-mois-api",
            "categories": ["01040000"],
        },
    },
    # 관광지(data.go.kr-standard) ↔ MOIS 관광사업체(tourism_businesses, 01000000)
    # — 동일 관광지가 양쪽에 적재될 수 있다(ADR-034 보조).
    {
        "left": {
            "provider": "data.go.kr-standard",
            "dataset_key": "datagokr_tourist_attractions",
        },
        "right": {
            "provider": "python-mois-api",
            "categories": ["01000000"],
        },
    },
    # 전통시장(data.go.kr-standard, 05070000) ↔ MOIS 대규모점포(large_scale_retail_stores).
    # MOIS는 업태 '시장'인 대규모점포도 백화점(05050000) 기본값으로, 대형마트는 05030000으로
    # 적재한다. 범주가 다르므로 점수 상한은 0.80(이름 0.45 + 거리 0.35) — 자동 병합 없이
    # manual_review로만 큐에 오른다(#1459).
    {
        "left": {
            "provider": "data.go.kr-standard",
            "dataset_key": "datagokr_traditional_markets",
        },
        "right": {
            "provider": "python-mois-api",
            "categories": ["05050000", "05030000"],
        },
    },
    # 전통시장 ↔ 관광지 표준데이터 — 관광지로 지정된 시장(예: 관광시장)이 양쪽에 있을 수 있다.
    {
        "left": {
            "provider": "data.go.kr-standard",
            "dataset_key": "datagokr_traditional_markets",
        },
        "right": {
            "provider": "data.go.kr-standard",
            "dataset_key": "datagokr_tourist_attractions",
        },
    },
    # TourAPI 관광지(python-visitkorea-api, #1459) ↔ 기존 관광 원천. 자동 병합은 공용
    # 임계값(0.85) 이상 — 이름·거리·범주가 모두 강할 때만이고, 나머지는 manual_review다.
    _tourapi_pair(_TOURAPI_HERITAGE, {"provider": "python-krheritage-api"}),
    _tourapi_pair(_TOURAPI_NATURE, {"provider": "python-knps-api"}),
    # 해수욕장(ADR-129 결정 4 후속, T-BEACH-MERGE-OWNERSHIP): 해양수산부와 TourAPI가 같은 해수욕장을
    # 다른 이름으로 싣는다("경포해수욕장" ↔ "경포해변" — 이름 점수로 문턱 밑). 점수 규칙은 종전처럼
    # 전수 비교(탐색 반경 없음 — 긴 해변은 대표점이 0.5~1.8 km 갈린다)이고, 그에 더해 같은 범주·근접
    # 반경(``core.dedup.PROXIMITY_RADIUS_M`` 600 m) 안의 상호 최근접이고 다른 후보가 없는 짝을
    # 이름과 무관하게 검토 큐에 올린다(``score_or_proximity`` — 점수를 바꾸지 않고 자동 병합
    # 밴드로 올리지 않는다).
    {
        **_tourapi_pair(_TOURAPI_BEACH, {"provider": "python-khoa-api"}),
        "match": "score_or_proximity",
    },
    _tourapi_pair(
        _TOURAPI_STANDARD_ATTRACTION_OVERLAP,
        {"provider": "data.go.kr-standard", "dataset_key": "datagokr_tourist_attractions"},
    ),
    # 박물관·전시관은 문화시설(14)의 0104로 오고, 관광지(12)에서는 건물·기념물 등으로도 온다.
    # 그래서 왼쪽을 0104로만 좁히지 않고 관광·문화·자연명소·국가유산 묶음으로 둔다(범주가 다르면
    # 자동 병합은 없고 28 m 안만 검토). 자연경관·숙박·온천·레포츠 행은 비교하지 않는다.
    _tourapi_pair(
        _TOURAPI_MCST_OVERLAP,
        {"provider": "data.go.kr-standard", "dataset_key": "datagokr_museums"},
    ),
    _tourapi_pair(
        _TOURAPI_MCST_OVERLAP,
        {"provider": "python-mcst-api", "categories": _TOURAPI_MCST_OVERLAP},
    ),
    _tourapi_pair(
        _TOURAPI_MOIS_OVERLAP,
        {"provider": "python-mois-api", "categories": _TOURAPI_MOIS_OVERLAP},
    ),
    # 레포츠(28)의 골프장·캠핑장 ↔ 같은 범주를 적재하는 MOIS·MCST.
    # 체육시설(01080400)은 MOIS 쪽 수가 너무 많아(같은 범주 쌍은 가지치기되지 않는다) 보지 않는다.
    _tourapi_pair(_TOURAPI_GOLF, {"provider": "python-mois-api", "categories": _TOURAPI_GOLF}),
    _tourapi_pair(_TOURAPI_GOLF, {"provider": "python-mcst-api", "categories": _TOURAPI_GOLF}),
    # 캠핑장은 0306 단위로 같은 범주라(core.scoring.DEDUP_CATEGORY_FAMILIES) 이름만 같아도 0.65가
    # 된다 — 반경으로 끊는다(고캠핑 쌍과 같다, 2026-11-30 리뷰).
    {
        **_tourapi_pair(
            _TOURAPI_CAMPGROUND,
            {"provider": "python-mois-api", "categories": _TOURAPI_CAMPGROUND},
        ),
        "max_distance_m": _PLACE_RADIUS_M,
    },
    {
        **_tourapi_pair(
            _TOURAPI_CAMPGROUND,
            {"provider": "python-mcst-api", "categories": _TOURAPI_CAMPGROUND},
        ),
        "max_distance_m": _PLACE_RADIUS_M,
    },
    # 고캠핑 캠핑장(ADR-130 결정 12) ↔ 야영장업 인허가(MOIS)·MCST 레저 캠핑·TourAPI
    # 레포츠 캠핑장. master는 원천 우선순위대로(MOIS 50 > TourAPI 30 > MCST 20) — 고캠핑은
    # provider 기본(30)이라 야영장업 인허가 원장이 이긴다. 범주는 0306 단위, 반경 300 m로 끊는다.
    _gocamping_pair({"provider": "python-mois-api", "categories": _TOURAPI_CAMPGROUND}),
    _gocamping_pair({"provider": "python-mcst-api", "categories": _TOURAPI_CAMPGROUND}),
    _gocamping_pair({**_TOURAPI_ATTRACTIONS, "categories": _TOURAPI_CAMPGROUND}),
    # 문체부 파일데이터(MCST)가 관광 일반(01000000)으로 싣는 호텔·리조트 ↔ MOIS 숙박 인허가
    # (2026-11-09 감사: "JW 메리어트 호텔 서울"·"켄싱턴호텔 설악"이 MCST 01000000으로 따로 있다).
    # 이 pair는 **검토 큐에 올릴 뿐이다** — 병합은 관리자가 한다. 숙박 분류가 남도록 master는
    # MOIS 쪽이다. 자동 선정이 좌표 → 원천 → updated_at 순이라(#1468) MOIS(50)가 MCST(20)를
    # 이긴다. 다르게 하려면 ``PATCH /v1/admin/features/dedup-reviews/{id}``의 ``master_feature_id``.
    {
        "left": {"provider": "python-mcst-api", "categories": ["01000000"]},
        "right": {
            "provider": "python-mois-api",
            "categories": ["03010000", "03010100", "03020100", "03020200"],
        },
    },
    *_SOURCE_OVERLAP_PAIRS,
)
"""op_config가 비었을 때 적용하는 기본 cross-provider dedup scope pair.

신규 MOIS-sibling provider(standard_data 박물관/미술관 등)는 해당 feature-load PR에서
``{left: {provider: <new>}, right: {provider: python-mois-api, categories: [...]}}`` pair를
본 tuple에 추가한다(ADR-034 9단계).
"""

_SAME_DATASET_RADIUS_M: Final = 50
"""같은 dataset 안 중복 — 이름이 같고 이 거리 안이면 검토 큐(ADR-132 리뷰 반영)."""

DEFAULT_DEDUP_SIBLING_SCOPES: Final[tuple[Mapping[str, object], ...]] = (
    # 도시공원 표준데이터 안 중복(ADR-132) — 같은 공원을 두 기관이 서로 다른 관리번호로
    # 싣거나(자연키가 갈린다) 한 기관이 번호만 바꿔 다시 실은 행. 2026-11-30 실측: 적재 대상
    # 6,009행 중 이름이 같고 50 m 안인데 키가 다른 쌍 49(부산 기장군 "중앙공원"
    # ``26710-00015``·``-00017`` 0 m 등). 자동 병합은 없다.
    {
        "provider": "data.go.kr-standard",
        "dataset_key": "datagokr_city_parks",
        "limit": _SCOPE_LIMIT,
        "max_distance_m": _SAME_DATASET_RADIUS_M,
        "match": "same_name",
    },
    # 체험마을 표준데이터 안 중복 — 2026-11-30 실측 0쌍. 두 기관(농어촌공사·어촌어항공단)이
    # 같은 마을을 따로 실을 때를 대비한다.
    {
        "provider": "data.go.kr-standard",
        "dataset_key": "datagokr_rural_experience_villages",
        "limit": _SCOPE_LIMIT,
        "max_distance_m": _SAME_DATASET_RADIUS_M,
        "match": "same_name",
    },
)
"""op_config가 비었을 때 적용하는 기본 within-dataset sibling dedup scope.

scope mapping에 ``max_distance_m``·``match``를 두면 격자 blocking·같은 이름 규칙으로 돈다(쌍 규칙과
같은 키·같은 검증). 둘 다 없으면 종전 전수 비교(score)다."""


@op(
    name="refresh_dedup_candidates",
    required_resource_keys={"kor_travel_map_client"},
    config_schema=_DEDUP_REFRESH_CONFIG_SCHEMA,
    retry_policy=MAINTENANCE_RETRY_POLICY,
)
async def refresh_dedup_candidates_op(
    context: OpExecutionContext,
) -> dict[str, object]:
    """DB 기준 provider/dataset scope의 dedup 후보 큐를 갱신한다.

    ``pairs``/``sibling_scopes`` op_config가 둘 다 비어 있으면 ``DEFAULT_DEDUP_SCOPE_PAIRS``
    /``DEFAULT_DEDUP_SIBLING_SCOPES``를 적용한다 — 운영자가 Dagster run config를 매번 넘기지
    않아도 기본 cross-provider dedup이 돈다(신규 데이터소스는 기본 pair에 합류).
    """
    client = cast("AsyncKorTravelMapClient", _resource_object(context, "kor_travel_map_client"))
    config = cast(Mapping[str, object], context.op_config)
    include_auto_merge = bool(config.get("include_auto_merge", True))
    default_limit = _int_config(config.get("limit"), default=DEDUP_REFRESH_DEFAULT_LIMIT)
    # 이 시도가 큐에 쓰기 시작한 시각 — 뒤 op(`rescore_stale_dedup_reviews`)가 "이번에 다시 내보내지
    # 않은 pending 행"을 이 시각 전 점수로 고른다(2026-11-30). `scored_at`이 DB `now()`이므로 경계도
    # DB 시계로 잡는다 — 앱 시계는 DB와 어긋날 수 있다(리뷰 D7).
    refresh_started_at = await client.current_database_time()

    pairs = _mapping_list(config.get("pairs"))
    sibling_scopes = _mapping_list(config.get("sibling_scopes"))
    if not pairs and not sibling_scopes:
        pairs = list(DEFAULT_DEDUP_SCOPE_PAIRS)
        sibling_scopes = list(DEFAULT_DEDUP_SIBLING_SCOPES)

    # 쌍 규칙(#1468)은 실행 전에 전부 검증한다 — 잘못된 config는 재시도해도 같으므로 한 쌍도
    # 돌리지 않고 재시도 없이 멈춘다.
    try:
        rules = [_pair_rule(pair) for pair in pairs]
        sibling_rules = [_sibling_rule(scope) for scope in sibling_scopes]
    except (TypeError, ValueError) as exc:
        raise Failure(
            description=f"dedup refresh pair 규칙 config가 잘못됐습니다: {exc}",
            allow_retries=False,
        ) from exc

    # 마지막 시도에서는 실패한 scope를 기록하고 나머지 scope를 계속 돈 뒤 정상 반환한다 —
    # 한 쌍의 결정적 실패가 나머지 쌍과 뒤의 검색 인지도 op까지 막지 않게 한다(정합성 보고는
    # 이미 독립 branch로 먼저 돈다). run 실패 신호는 `check_dedup_refresh_outcome`이 낸다.
    # 그 전 시도는 첫 오류에서 그대로 올려 retry policy가 다시 돌린다(큐 upsert는 멱등이라
    # 처음부터 다시 돌아도 같다).
    final_attempt = _is_final_attempt(context)
    failures: list[dict[str, object]] = []

    pair_results: list[DedupRefreshResult] = []
    for pair, (match, options) in zip(pairs, rules, strict=True):
        left = _scope_from_config(pair.get("left"), default_limit=default_limit)
        right = _scope_from_config(pair.get("right"), default_limit=default_limit)
        try:
            if match == "route_overlap":
                pair_results.append(
                    await client.refresh_route_overlap_dedup_candidates(left, right, **options)
                )
                continue
            # 기존 쌍은 예전과 같은 호출이다 — 반경·판정 방식은 쌍이 적었을 때만 넘긴다.
            pair_results.append(
                await client.refresh_dedup_candidates_for_scope_pair(
                    left, right, include_auto_merge=include_auto_merge, **options
                )
            )
        except Exception as exc:
            if not final_attempt:
                raise
            failures.append(_scope_failure("pair", left, right, exc))
            context.log.error("dedup refresh pair 실패(마지막 시도, 계속): %s", failures[-1])

    sibling_results: list[DedupRefreshResult] = []
    for scope_config, (_match, sibling_options) in zip(
        sibling_scopes, sibling_rules, strict=True
    ):
        scope = _scope_from_config(scope_config, default_limit=default_limit)
        try:
            sibling_results.append(
                await client.refresh_sibling_dedup_candidates(
                    scope, include_auto_merge=include_auto_merge, **sibling_options
                )
            )
        except Exception as exc:
            if not final_attempt:
                raise
            failures.append(_scope_failure("sibling", scope, None, exc))
            context.log.error("dedup refresh sibling 실패(마지막 시도, 계속): %s", failures[-1])

    metadata = _dedup_metadata(
        pair_results=pair_results,
        sibling_results=sibling_results,
    )
    metadata["failed_scope_count"] = len(failures)
    metadata["failures"] = failures
    metadata["refresh_started_at"] = refresh_started_at.isoformat()
    context.add_output_metadata(metadata)
    return metadata


@op(
    name="rescore_stale_dedup_reviews",
    required_resource_keys={"kor_travel_map_client"},
    config_schema=_DEDUP_RESCORE_CONFIG_SCHEMA,
    retry_policy=MAINTENANCE_RETRY_POLICY,
)
async def rescore_stale_dedup_reviews_op(
    context: OpExecutionContext,
    dedup_refresh: dict[str, object],
) -> dict[str, object]:
    """refresh가 다시 내보내지 않은 pending 큐 행을 그 행의 진입 규칙으로 다시 매긴다(2026-11-30).

    닫지 않는다 — 점수·``eligibility``(후보 규칙 미달 구분)·``scored_at``만 갱신한다. 관리자 검토
    기록을 지우지 않고, 일시적 데이터 변화로 닫혔다 다시 열리는 flap이 없다. 경계는 refresh op가
    시작할 때 읽은 DB 시각이다. 묶음마다 commit하므로 재시도는 남은 행부터 이어 간다.
    """
    started = dedup_refresh.get("refresh_started_at")
    if not isinstance(started, str):
        raise Failure(
            description="dedup refresh 출력에 refresh_started_at이 없습니다",
            allow_retries=False,
        )
    config = cast(Mapping[str, object], context.op_config)
    batch_size = _int_config(config.get("batch_size"), default=DEDUP_RESCORE_BATCH_SIZE)
    if batch_size <= 0:
        # 잘못된 config는 재시도해도 같다.
        raise Failure(
            description=f"재채점 batch_size는 1 이상이어야 합니다: {batch_size}",
            allow_retries=False,
        )
    client = cast("AsyncKorTravelMapClient", _resource_object(context, "kor_travel_map_client"))
    # 경계는 refresh가 시작할 때 읽은 DB 시각이다 — 이번 refresh가 쓴 행의 `scored_at`(쓰기
    # transaction의 DB `now()`)은 언제나 그보다 늦다.
    result = await client.rescore_stale_dedup_reviews(
        scored_before=datetime.fromisoformat(started),
        batch_size=batch_size,
    )
    metadata = result.as_metadata()
    # 하락 보고는 이 run의 두 쓰기 경로를 한곳에 모은다 — refresh upsert(다시 내보낸 쌍)와 재채점
    # (#1591 N1). 앞 op가 이미 상위 N건으로 잘랐어도 합친 상위 N건은 정확하다.
    upsert_count = dedup_refresh.get("regression_count")
    upsert_total = upsert_count if isinstance(upsert_count, int) else 0
    metadata.update(
        dedup_regression_metadata(
            [*dedup_regressions_from_metadata(dedup_refresh), *result.regressions],
            count=upsert_total + len(result.regressions),
        )
    )
    metadata["regression_count_by_path"] = {
        "upsert": upsert_total,
        "rescore": len(result.regressions),
    }
    context.add_output_metadata(metadata)
    return metadata


def _is_final_attempt(context: OpExecutionContext) -> bool:
    """이 시도 뒤에 retry policy가 더 돌려 주지 않는가(``retry_number``는 0부터)."""
    return context.retry_number >= MAINTENANCE_RETRY_POLICY.max_retries


def _scope_failure(
    mode: str,
    left: DedupRefreshScope,
    right: DedupRefreshScope | None,
    exc: Exception,
) -> dict[str, object]:
    return {
        "mode": mode,
        "left_scope": left.as_metadata(),
        "right_scope": right.as_metadata() if right is not None else None,
        "error_type": type(exc).__name__,
        "error": str(exc)[:500],
    }


@op(
    name="check_dedup_refresh_outcome",
    # 판정만 한다 — 재시도해도 결과가 같다.
)
def check_dedup_refresh_outcome_op(
    context: OpExecutionContext,
    dedup_refresh: dict[str, object],
) -> None:
    """마지막 시도에서 실패한 dedup scope가 있으면 run을 실패로 끝낸다.

    ``refresh_dedup_candidates``는 마지막 시도의 scope 실패를 삼키고 정상 반환한다(뒤 op가
    돌게). 실패를 숨기지 않도록 이 op가 같은 run을 FAILURE로 만든다.
    """
    failures = dedup_refresh.get("failures") or []
    if not isinstance(failures, list) or not failures:
        return
    context.log.error("dedup refresh 실패 scope %d개", len(failures))
    raise Failure(
        description=f"dedup refresh 실패 scope {len(failures)}개(재시도 소진)",
        metadata={"failures": failures},
        allow_retries=False,
    )


CONSISTENCY_CHECK_STEP_PRIORITY: Final[int] = 10
"""``run_consistency_check`` step 우선순위(run 안 step 순서, 클수록 먼저).

이 job은 ``max_concurrent=1``이라 준비된 step이 한 번에 하나씩 돈다. 정합성 보고는 dedup refresh
입력에 기대지 않으므로(2026-11-29) 맨 먼저 돌려, refresh가 재시도를 다 쓰며 길어져도 run 시간
상한(3시간) 안에 보고가 쌓이게 한다."""


@op(
    name="run_consistency_check",
    required_resource_keys={"kor_travel_map_client"},
    config_schema=_CONSISTENCY_CONFIG_SCHEMA,
    retry_policy=MAINTENANCE_RETRY_POLICY,
    tags=step_priority_tags(CONSISTENCY_CHECK_STEP_PRIORITY),
)
async def run_consistency_check_op(
    context: OpExecutionContext,
) -> dict[str, object]:
    """F1~F11 consistency report를 실행한다 — dedup refresh 성패와 **독립**이다.

    2026-11-24~28: 이 op가 ``refresh_dedup_candidates`` 출력에 의존해, refresh가 재시도를 다
    쓰자 의존성 실패로 건너뛰어져 ``ops.feature_consistency_reports``가 5일 비었다. 이제 같은
    run의 첫 step으로 돈다. 그래서 F4(dedup pending backlog)는 **이번 refresh 전** 큐 상태다.
    """
    client = cast("AsyncKorTravelMapClient", _resource_object(context, "kor_travel_map_client"))
    config = cast(Mapping[str, object], context.op_config)
    report = await client.run_consistency_report(
        persist=bool(config.get("persist", True)),
        sample_limit=_int_config(config.get("sample_limit"), default=20),
        dedup_pending_threshold=_int_config(
            config.get("dedup_pending_threshold"),
            default=DEDUP_PENDING_WARN_THRESHOLD,
        ),
    )
    metadata = _consistency_metadata(report)
    context.add_output_metadata(metadata)
    return metadata


BASE_REPROJECTION_MAX_AGE_SECONDS: Final[int] = 2 * 24 * 60 * 60
"""재투영 대기열에서 가장 오래된 행의 나이 상한. 매일 도는 적재가 비우므로 이틀이면 늦은 것이다."""


@op(
    name="check_base_reprojection_queue",
    required_resource_keys={"kor_travel_map_client"},
    config_schema={
        "max_age_seconds": Field(
            Int,
            default_value=BASE_REPROJECTION_MAX_AGE_SECONDS,
            description="가장 오래된 대기 행의 나이 상한(초).",
        ),
    },
    retry_policy=MAINTENANCE_RETRY_POLICY,
)
async def check_base_reprojection_queue_op(context: OpExecutionContext) -> dict[str, object]:
    """대표 원천이 바뀐 Feature의 재투영이 밀리거나 보류됐는지 본다(ADR-133)."""
    client = cast("AsyncKorTravelMapClient", _resource_object(context, "kor_travel_map_client"))
    backlog = await client.read_base_reprojection_backlog()
    max_age_seconds = _int_config(
        context.op_config.get("max_age_seconds"), default=BASE_REPROJECTION_MAX_AGE_SECONDS
    )
    reasons = [
        name
        for name, over in (
            ("oldest_age", backlog.oldest_age_seconds > max_age_seconds),
            ("held", backlog.held > 0),
        )
        if over
    ]
    metadata: dict[str, object] = {
        "queued": backlog.queued,
        "held": backlog.held,
        "oldest_age_seconds": backlog.oldest_age_seconds,
        "alert": bool(reasons),
        "alert_reasons": reasons,
    }
    if reasons:
        context.log.warning("base 재투영 대기열 alert: %s", metadata)
    context.add_output_metadata(metadata)
    return metadata


ADMIN_CODE_CHECK_DAYS: Final[int] = 7
ADMIN_CODE_CHECK_LIMIT: Final[int] = 500


@op(
    name="check_admin_feature_codes",
    required_resource_keys={"kor_travel_map_client", "reverse_geocoder"},
    retry_policy=MAINTENANCE_RETRY_POLICY,
)
async def check_admin_feature_codes_op(context: OpExecutionContext) -> dict[str, object]:
    """관리자가 넣은 좌표와 법정동코드가 어긋난 Feature를 점검 목록에 올린다.

    최근 7일 안에 고친 Feature와 이미 목록에 오른 Feature만 본다. geo가 답하지 못한 행은 다음 날
    다시 본다.
    """
    client = cast("AsyncKorTravelMapClient", _resource_object(context, "kor_travel_map_client"))
    reverse_geocoder = cast("ReverseGeocoder | None", _resource_object(context, "reverse_geocoder"))
    checks = await client.list_admin_feature_code_checks(
        days=ADMIN_CODE_CHECK_DAYS, limit=ADMIN_CODE_CHECK_LIMIT
    )
    unanswered = opened = 0
    for check in checks:
        address = (
            await reverse_geocoder(
                Coordinate(lon=Decimal(str(check.lon)), lat=Decimal(str(check.lat)))
            )
            if reverse_geocoder is not None
            else None
        )
        if address is None or address.bjd_code is None:
            unanswered += 1
            continue
        opened += await client.record_admin_feature_code_check(
            check, geo_legal_dong_code=address.bjd_code
        )
    metadata: dict[str, object] = {
        "checked": len(checks),
        "unanswered": unanswered,
        "opened": opened,
    }
    context.add_output_metadata(metadata)
    return metadata


@op(
    name="refresh_search_prominence",
    required_resource_keys={"kor_travel_map_client"},
    retry_policy=MAINTENANCE_RETRY_POLICY,
)
async def refresh_search_prominence_op(
    context: OpExecutionContext,
    dedup_refresh: dict[str, object],
) -> dict[str, object]:
    """dedup 후보 갱신 뒤 검색 인지도(``feature.feature_search_prominence``)를 다시 계산한다.

    검색 순위의 마지막 자리(유사도보다 앞)다(2026-11-11 P6). 바뀐 행만 쓴다. dedup 갱신 결과는
    순서만 잇는다(같은 job 안에서 그 뒤에 돈다).
    """
    del dedup_refresh
    client = cast("AsyncKorTravelMapClient", _resource_object(context, "kor_travel_map_client"))
    result = await client.refresh_search_prominence()
    metadata: dict[str, object] = {
        "computed": result.computed,
        "changed": result.changed,
        "deleted": result.deleted,
    }
    context.add_output_metadata(metadata)
    return metadata


NOTICE_PURGE_DEFAULT_RETENTION: Final[str] = "1 year"
"""만료 notice 보존 기간 — 종료일(없으면 발표일) + 본 기간 경과 시 soft-delete(§9)."""


FINDING_PURGE_DEFAULT_RETENTION: Final[str] = "90 days"
"""resolved finding 보존 기간 (T-VN-H32).

``NOTICE_PURGE_DEFAULT_RETENTION``(1년)보다 짧다 — finding은 notice와 달리 **운영 신호**라
분기 회고에 필요한 만큼만 둔다. ``acknowledged``는 어떤 경우에도 지우지 않는다.
"""


@op(
    name="purge_resolved_integrity_findings",
    required_resource_keys={"kor_travel_map_client"},
    config_schema={
        "retention": Field(
            str,
            default_value=FINDING_PURGE_DEFAULT_RETENTION,
            description="PostgreSQL interval 문자열 (예: '90 days').",
        ),
    },
    retry_policy=MAINTENANCE_RETRY_POLICY,
)
async def purge_resolved_integrity_findings_op(
    context: OpExecutionContext,
) -> dict[str, object]:
    """보존 기간이 지난 ``resolved`` finding을 삭제한다 (T-VN-H32R).

    immutable authoritative generation sweep이 만든 ``resolved`` 이력을 90일 보존한다.
    ``open``·``acknowledged``는 대상이 아니다.
    """
    client = cast("AsyncKorTravelMapClient", _resource_object(context, "kor_travel_map_client"))
    retention = str(context.op_config.get("retention", FINDING_PURGE_DEFAULT_RETENTION))
    purged = await client.purge_resolved_integrity_findings(retention=retention)
    metadata: dict[str, object] = {"purged": purged, "retention": retention}
    context.add_output_metadata(metadata)
    return metadata


@op(
    name="purge_expired_notices",
    required_resource_keys={"kor_travel_map_client"},
    config_schema={
        "retention": Field(
            str,
            default_value=NOTICE_PURGE_DEFAULT_RETENTION,
            description="PostgreSQL interval 문자열 (예: '1 year').",
        ),
    },
    retry_policy=MAINTENANCE_RETRY_POLICY,
)
async def purge_expired_notices_op(context: OpExecutionContext) -> dict[str, object]:
    """보존 기간이 지난 notice feature를 soft-delete한다 (#632, §9 보관 정책)."""
    client = cast("AsyncKorTravelMapClient", _resource_object(context, "kor_travel_map_client"))
    retention = str(context.op_config.get("retention", NOTICE_PURGE_DEFAULT_RETENTION))
    purged = await client.purge_expired_notices(retention=retention)
    metadata: dict[str, object] = {"purged": purged, "retention": retention}
    context.add_output_metadata(metadata)
    return metadata


#: 운영 저장 레코드 보존(공용 운영 콘솔 §11) — (표, 시각 열, 보존). 원장 ``ops_event``는 이 경로가
#: 아니라 seq 기준 삭제만 쓴다(common ``events.purge_ledger``).
OPS_RECORD_RETENTION: Final[tuple[tuple[str, str, timedelta], ...]] = (
    ("ops.ops_log", "at", timedelta(days=14)),
    ("ops.ops_request_log", "at", timedelta(days=7)),
    ("ops.ops_call_log", "started_at", timedelta(days=30)),
    ("ops.ops_action", "created_at", timedelta(days=400)),
    ("ops.public_api_keys_usage", "day", timedelta(days=90)),
)
#: 표 하나의 삭제 예산(초). 넘기면 남은 행은 다음 날 run이 지운다.
OPS_RECORD_PURGE_BUDGET_SECONDS: Final[float] = 300.0


async def _purge_ops_records(engine: Any) -> dict[str, object]:
    """표마다 common ``purge_older_than``(5,000행 배치·짧은 transaction). 표 하나의 실패가 나머지를
    막지 않고, 실패한 표는 오류 종류만 남긴다."""
    purged: dict[str, int] = {}
    errors: dict[str, str] = {}
    for table, column, keep in OPS_RECORD_RETENTION:
        try:
            purged[table] = await purge_older_than(
                engine, table, column, keep, budget_seconds=OPS_RECORD_PURGE_BUDGET_SECONDS
            )
        except Exception as exc:  # noqa: BLE001 - 다른 표 삭제는 계속한다
            errors[table] = type(exc).__name__
    loads = collection_load_table_pair[0].fullname
    try:
        purged[loads] = 0
        while deleted := await _delete_old_loads(engine):
            purged[loads] += deleted
    except Exception as exc:  # noqa: BLE001 - 위와 같다
        errors[loads] = type(exc).__name__
    return {"purged": purged, "errors": errors}


async def _delete_old_loads(engine: Any) -> int:
    async with engine.begin() as connection:
        deleted: int = await connection.run_sync(delete_old_loads, collection_load_table_pair)
    return deleted


@op(
    name="purge_ops_records",
    required_resource_keys={"kor_travel_map_client"},
    retry_policy=MAINTENANCE_RETRY_POLICY,
)
async def purge_ops_records_op(context: OpExecutionContext) -> dict[str, object]:
    """보존 기간이 지난 운영 로그·요청·호출·동작 감사 행을 지운다(공용 운영 콘솔 §11).

    ``ops_log`` 14일·``ops_request_log`` 7일·``ops_call_log`` 30일·``ops_action`` 400일·공개 키
    사용량 90일. 수집 부하 기록은 common이 정한 기간과 개수만 남긴다. 정비 역할
    (``ktm_feature_service``)의 DELETE다. 어느 표든 실패하면 다른 표를 다 지운 뒤 op를 실패시킨다.
    """
    client = cast("AsyncKorTravelMapClient", _resource_object(context, "kor_travel_map_client"))
    result = await client.purge_ops_records(_purge_ops_records)
    purged = dict(cast("Mapping[str, int]", result.get("purged", {})))
    errors = dict(cast("Mapping[str, str]", result.get("errors", {})))
    metadata: dict[str, object] = {
        "purged": purged,
        "errors": errors,
        "retention_days": {table: keep.days for table, _column, keep in OPS_RECORD_RETENTION},
    }
    context.add_output_metadata(metadata)
    if errors:
        raise RuntimeError(f"ops record purge failed for: {sorted(errors)}")
    return metadata


#: 운영 콘솔 Dagster 브리지 산출 표 보존(설계 §11, alembic 476) — (표, 시각 열, 보존 일).
#: 원장 ``ops_event``는 여기 없다 — seq 기준 삭제(common ``purge_ledger``)만 쓴다.
OPS_CONSOLE_RETENTION: Final[tuple[tuple[str, str, int], ...]] = (
    ("ops.ops_run_summary", "recorded_at", 90),
    ("ops.ops_failure_occurrence", "at", 90),
    ("ops.ops_alert_delivery", "created_at", 90),
    ("ops.ops_failure_signature", "last_seen_at", 180),
)
_OPS_CONSOLE_PURGE_BUDGET_SECONDS: Final[float] = 120.0


@op(
    name="purge_ops_console_records",
    required_resource_keys={"kor_travel_map_client"},
    retry_policy=MAINTENANCE_RETRY_POLICY,
)
async def purge_ops_console_records_op(context: OpExecutionContext) -> dict[str, object]:
    """보존 기간이 지난 run 요약·실패 발생·경보 전달(90일)과 실패 서명(마지막 발생 뒤 180일)을
    지운다.

    common ``purge_older_than``이 5,000행씩 짧은 transaction으로 나눠 지운다(긴 잠금 없음). 표가
    아직 없는 DB(476 전)는 건너뛴다.
    """
    from datetime import timedelta

    from kortravelcommon.ops.purge import purge_older_than
    from sqlalchemy import text

    client = cast("AsyncKorTravelMapClient", _resource_object(context, "kor_travel_map_client"))
    engine = client.engine
    purged: dict[str, int] = {}
    for table, column, days in OPS_CONSOLE_RETENTION:
        async with engine.connect() as conn:
            exists = (
                await conn.execute(text("SELECT to_regclass(:t) IS NOT NULL"), {"t": table})
            ).scalar_one()
        if not exists:
            continue
        purged[table] = await purge_older_than(
            engine,
            table,
            column,
            timedelta(days=days),
            budget_seconds=_OPS_CONSOLE_PURGE_BUDGET_SECONDS,
        )
    metadata: dict[str, object] = {"purged": purged}
    context.add_output_metadata(metadata)
    return metadata


OPS_EVENT_LEDGER_RETENTION_HOURS: Final[int] = 24
"""운영 이벤트 원장(alembic 475) 보존 — WS 재개 창(common ops console 설계 §11)."""


async def _purge_ops_event_ledger(*, hours: int, budget_seconds: int) -> tuple[int, int]:
    """정비 LOGIN(``KOR_TRAVEL_MAP_PG_DSN``) 전용 engine으로 common ``purge_ledger``를 부른다."""
    from datetime import timedelta

    from kortravelcommon.ops.events import purge_ledger
    from kortravelmap.infra.db import make_async_engine, require_pg_dsn
    from kortravelmap.settings import KorTravelMapSettings

    engine = make_async_engine(
        require_pg_dsn(KorTravelMapSettings()), pool_size=1, max_overflow=0
    )
    try:
        return await purge_ledger(
            engine, "ops", keep=timedelta(hours=hours), budget_seconds=float(budget_seconds)
        )
    finally:
        await engine.dispose()


@op(
    name="purge_ops_event_ledger",
    config_schema={
        "retention_hours": Field(
            Int,
            default_value=OPS_EVENT_LEDGER_RETENTION_HOURS,
            description="원장 보존 시간(시). common 삭제 함수가 1시간 미만을 1시간으로 올린다.",
        ),
        "budget_seconds": Field(
            Int,
            default_value=600,
            description="한 실행의 삭제 시간 예산(초). 남은 행은 다음 실행이 지운다.",
        ),
    },
    retry_policy=MAINTENANCE_RETRY_POLICY,
)
async def purge_ops_event_ledger_op(context: OpExecutionContext) -> dict[str, object]:
    """운영 이벤트 원장을 seq 기준으로 지운다(common ``purge_ledger``).

    watermark(``purged_through``)를 먼저 올려 commit한 **뒤** 5,000행 단위로 지운다 — 그 사이
    재전송은 불필요한 reset을 받을 뿐 빈 구간을 조용히 받지 않는다. 삭제 함수 EXECUTE는 정비 역할
    (``ktm_feature_service`` LOGIN, alembic 475)만 갖는다. 저장 표(``ops_log`` 등)의 시간 기준
    보존은 ``purge_ops_records``(일 1회 consistency job, PR3)가 한다.
    """
    config = cast(Mapping[str, object], context.op_config)
    hours = _bounded_int_config(
        config.get("retention_hours"),
        name="retention_hours",
        default=OPS_EVENT_LEDGER_RETENTION_HOURS,
        minimum=1,
        maximum=24 * 30,
    )
    budget = _bounded_int_config(
        config.get("budget_seconds"), name="budget_seconds", default=600, minimum=1
    )
    purged_through, deleted = await _purge_ops_event_ledger(hours=hours, budget_seconds=budget)
    metadata: dict[str, object] = {
        "purged_through": purged_through,
        "deleted": deleted,
        "retention_hours": hours,
    }
    context.add_output_metadata(metadata)
    return metadata


@op(
    name="drain_expired_cache_target_snapshots",
    required_resource_keys={"kor_travel_map_client"},
    config_schema=_CACHE_TARGET_SNAPSHOT_GC_CONFIG_SCHEMA,
    retry_policy=MAINTENANCE_RETRY_POLICY,
)
async def drain_expired_cache_target_snapshots_op(
    context: OpExecutionContext,
) -> dict[str, object]:
    """만료·미참조 cache-target snapshot을 독립 batch transaction으로 정리한다."""
    client = cast("AsyncKorTravelMapClient", _resource_object(context, "kor_travel_map_client"))
    config = cast(Mapping[str, object], context.op_config)
    max_batches = _bounded_int_config(
        config.get("max_batches"), name="max_batches", default=2_000, minimum=1
    )
    max_seconds = _bounded_int_config(
        config.get("max_seconds"), name="max_seconds", default=2_700, minimum=1
    )
    item_limit = _bounded_int_config(
        config.get("item_limit"),
        name="item_limit",
        default=1_000,
        minimum=1,
        maximum=10_000,
    )
    header_limit = _bounded_int_config(
        config.get("header_limit"),
        name="header_limit",
        default=100,
        minimum=1,
        maximum=1_000,
    )
    statement_timeout_ms = _bounded_int_config(
        config.get("batch_statement_timeout_ms"),
        name="batch_statement_timeout_ms",
        default=30_000,
        minimum=1,
        maximum=300_000,
    )
    item_ceiling = _bounded_int_config(
        config.get("referenced_item_ceiling"),
        name="referenced_item_ceiling",
        default=16_800_000,
        minimum=0,
    )
    header_ceiling = _bounded_int_config(
        config.get("referenced_header_ceiling"),
        name="referenced_header_ceiling",
        default=168,
        minimum=0,
    )
    item_growth_ceiling = _bounded_int_config(
        config.get("referenced_item_growth_ceiling_per_hour"),
        name="referenced_item_growth_ceiling_per_hour",
        default=100_000,
        minimum=0,
    )
    header_growth_ceiling = _bounded_int_config(
        config.get("referenced_header_growth_ceiling_per_hour"),
        name="referenced_header_growth_ceiling_per_hour",
        default=1,
        minimum=0,
    )
    growth_min_interval_seconds = _bounded_int_config(
        config.get("referenced_growth_min_interval_seconds"),
        name="referenced_growth_min_interval_seconds",
        default=300,
        minimum=1,
        maximum=86_400,
    )
    observation_retention_days = _bounded_int_config(
        config.get("observation_retention_days"),
        name="observation_retention_days",
        default=90,
        minimum=1,
        maximum=3_650,
    )
    snapshot_table_byte_ceiling = _bounded_int_config(
        config.get("snapshot_table_byte_ceiling"),
        name="snapshot_table_byte_ceiling",
        default=2_000_000_000,
        minimum=0,
    )
    snapshot_index_byte_ceiling = _bounded_int_config(
        config.get("snapshot_index_byte_ceiling"),
        name="snapshot_index_byte_ceiling",
        default=1_000_000_000,
        minimum=0,
    )
    snapshot_dead_tuple_ceiling = _bounded_int_config(
        config.get("snapshot_dead_tuple_ceiling"),
        name="snapshot_dead_tuple_ceiling",
        default=100_000,
        minimum=0,
    )
    snapshot_vacuum_lag_ceiling_seconds = _bounded_int_config(
        config.get("snapshot_vacuum_lag_ceiling_seconds"),
        name="snapshot_vacuum_lag_ceiling_seconds",
        default=7_200,
        minimum=0,
    )
    started_at = monotonic()
    result = await client.drain_expired_cache_target_snapshots(
        max_batches=max_batches,
        max_seconds=max_seconds,
        item_limit=item_limit,
        header_limit=header_limit,
        batch_statement_timeout_ms=statement_timeout_ms,
        observation_run_id=context.run_id,
        observation_retention_days=observation_retention_days,
        observation_growth_min_interval_seconds=growth_min_interval_seconds,
    )
    elapsed_seconds = max(monotonic() - started_at, 0.001)
    backlog_observed = result.remaining_items is not None
    metadata: dict[str, object] = {
        "acquired": result.acquired,
        "skipped": result.skipped,
        "batches": result.batches,
        "deleted_items": result.deleted_items,
        "deleted_headers": result.deleted_headers,
        "compacted_materials": result.compacted_materials,
        "remaining_items": (
            result.remaining_items
            if result.remaining_items is not None
            else "not_observed"
        ),
        "remaining_headers": (
            result.remaining_headers
            if result.remaining_headers is not None
            else "not_observed"
        ),
        "total_items": result.total_items if result.total_items is not None else "not_observed",
        "total_headers": (
            result.total_headers if result.total_headers is not None else "not_observed"
        ),
        "unexpired_unreferenced_items": (
            result.unexpired_unreferenced_items
            if result.unexpired_unreferenced_items is not None
            else "not_observed"
        ),
        "unexpired_unreferenced_headers": (
            result.unexpired_unreferenced_headers
            if result.unexpired_unreferenced_headers is not None
            else "not_observed"
        ),
        "referenced_items": (
            result.referenced_items
            if result.referenced_items is not None
            else "not_observed"
        ),
        "referenced_headers": (
            result.referenced_headers
            if result.referenced_headers is not None
            else "not_observed"
        ),
        "backlog_observed": backlog_observed,
        "backlog_alert": bool(
            backlog_observed
            and ((result.remaining_items or 0) > 0 or (result.remaining_headers or 0) > 0)
        ),
        "capacity_item_ceiling": max_batches * item_limit,
        "elapsed_seconds": elapsed_seconds,
        "deleted_items_per_hour": result.deleted_items / elapsed_seconds * 3_600,
    }
    metadata.update(
        _cache_target_referenced_alert_metadata(
            result,
            item_ceiling=item_ceiling,
            header_ceiling=header_ceiling,
            item_growth_ceiling_per_hour=item_growth_ceiling,
            header_growth_ceiling_per_hour=header_growth_ceiling,
            growth_min_interval_seconds=growth_min_interval_seconds,
            observation_retention_days=observation_retention_days,
        )
    )
    metadata.update(
        _cache_target_snapshot_storage_alert_metadata(
            result,
            table_byte_ceiling=snapshot_table_byte_ceiling,
            index_byte_ceiling=snapshot_index_byte_ceiling,
            dead_tuple_ceiling=snapshot_dead_tuple_ceiling,
            vacuum_lag_ceiling_seconds=snapshot_vacuum_lag_ceiling_seconds,
        )
    )
    if metadata["referenced_alert"]:
        context.log.warning(
            "cache-target referenced snapshot 보존 alert: %s",
            metadata["referenced_alert_reasons"],
        )
    if metadata["referenced_observation_issue"]:
        context.log.warning(
            "cache-target referenced snapshot 관측 품질 경고: %s",
            metadata["referenced_observation_issue_reasons"],
        )
    if metadata["snapshot_storage_alert"]:
        context.log.warning(
            "cache-target snapshot relation/vacuum alert: %s",
            metadata["snapshot_storage_alert_reasons"],
        )
    if metadata["snapshot_storage_observation_issue"]:
        context.log.warning(
            "cache-target snapshot storage 관측 품질 경고: %s",
            metadata["snapshot_storage_observation_issue_reasons"],
        )
    context.add_output_metadata(metadata)
    return metadata


@job(
    name="consistency_dedup_refresh",
    # 매일. 2026-11-23 실측 성공 p95 3,234초·최대 3,389초 → 3시간(다음 발화 한참 전).
    # schedule tag는 상수만 싣는다 — 우선순위는 job 정의 tag에만(RunRequest가 같은
    # key를 덮지 않게, Manager docs/dagster-tenant-fairness.md §3).
    tags={
        **CONSISTENCY_DEDUP_REFRESH_JOB_TAGS,
        MAX_RUNTIME_SECONDS_TAG: "10800",
        **run_priority_tags("consistency_dedup_refresh"),
    },
    description=(
        "F1~F11 consistency report를 먼저 저장하고(dedup과 독립), DB 기준 dedup 후보 큐를 갱신한 "
        "뒤 다시 내보내지 않은 pending 후보를 현재 데이터로 재채점하고, 검색 인지도를 다시 "
        "계산하며, 보존 기간이 지난 notice·정합성 결과·운영 저장 레코드·"
        "운영 콘솔 브리지 산출을 정리한다."
    ),
)
def consistency_dedup_refresh_job() -> None:
    """운영자가 Dagster UI/API에서 실행하는 consistency/dedup refresh job."""
    # 정합성 보고는 dedup 결과와 독립 branch다 — step 우선순위로 맨 먼저 돈다(2026-11-29).
    run_consistency_check_op()
    check_base_reprojection_queue_op()
    check_admin_feature_codes_op()
    dedup_refresh = refresh_dedup_candidates_op()
    # 다시 내보내지 않은 pending 행 재채점 — refresh 시작 시각이 경계다(2026-11-30).
    rescore_stale_dedup_reviews_op(dedup_refresh)
    refresh_search_prominence_op(dedup_refresh)
    check_dedup_refresh_outcome_op(dedup_refresh)
    purge_expired_notices_op()
    purge_resolved_integrity_findings_op()
    purge_ops_records_op()
    purge_ops_console_records_op()


@job(
    name="cache_target_snapshot_gc",
    # 매시. 실측 성공 p99 98초·최대 172초. backlog가 쌓이면 op가 스스로 max_seconds(기본 2,700초,
    # 종전 3,300초)까지 비우고 관측 질의를 더 한다 → 발화 간격과 같은 1시간 안에 여유를 남긴다.
    # schedule tag는 상수만 싣는다 — 우선순위는 job 정의 tag에만(RunRequest가 같은
    # key를 덮지 않게, Manager docs/dagster-tenant-fairness.md §3).
    tags={
        **CACHE_TARGET_SNAPSHOT_GC_JOB_TAGS,
        MAX_RUNTIME_SECONDS_TAG: "3600",
        **run_priority_tags("cache_target_snapshot_gc"),
    },
    description=(
        "만료·미참조 cache-target snapshot item/header를 system round-robin batch로 "
        "정리하고 정확한 잔여 backlog와 referenced 보존 추세 alert를 기록한다. 운영 이벤트 "
        "원장(24시간 보존)도 seq 기준으로 지운다."
    ),
)
def cache_target_snapshot_gc_job() -> None:
    """hourly maintenance — cache-target snapshot GC와 운영 이벤트 원장 보존 삭제."""
    drain_expired_cache_target_snapshots_op()
    purge_ops_event_ledger_op()


CONSISTENCY_DEDUP_REFRESH_SCHEDULES: Final = [
    map_schedule(
        name="consistency_dedup_refresh_daily_schedule",
        job=consistency_dedup_refresh_job,
        # #1468: 기본 RUNNING. 이 job은 provider 적재가 아니라 큐(`feature_update_request_queue_
        # sensor`)가 대신 돌려 주지 않는다 — 이 시계가 꺼져 있으면 dedup 후보는 아무도 갱신하지
        # 않는다(2026-11 prod: 큐 367건이 11-06 이후 그대로). 기본값은 저장된 인스턴스 상태가
        # 없을 때만 적용되므로, UI에서 한 번 멈춘 적이 있으면 배포 뒤 reset해야 한다.
        # 기본 상태의 정본은 ``schedule_defaults.RUNNING_BY_DEFAULT_SCHEDULES``다.
        tags=CONSISTENCY_DEDUP_REFRESH_JOB_TAGS,
        description=(
            "dedup 후보 큐·consistency report 갱신과 notice/finding 보존 정리를 "
            "일 1회 실행한다."
        ),
    )
]
"""consistency/dedup maintenance schedule 목록. 기본 RUNNING(#1468)."""

CACHE_TARGET_SNAPSHOT_GC_SCHEDULES: Final = [
    map_schedule(
        name="cache_target_snapshot_gc_hourly_schedule",
        job=cache_target_snapshot_gc_job,
        tags=CACHE_TARGET_SNAPSHOT_GC_JOB_TAGS,
        description=(
            "만료 cache-target snapshot backlog를 매시 15분에 최대 200만 item 용량으로 "
            "정리하고 referenced 보존 추세를 경보한다."
        ),
    )
]
"""cache-target snapshot GC hourly schedule. 기본 RUNNING(``schedule_defaults``)."""

MAINTENANCE_JOBS: Final = [
    consistency_dedup_refresh_job,
    cache_target_snapshot_gc_job,
]
MAINTENANCE_SCHEDULES: Final = [
    *CONSISTENCY_DEDUP_REFRESH_SCHEDULES,
    *CACHE_TARGET_SNAPSHOT_GC_SCHEDULES,
]


def _resource_object(context: OpExecutionContext, name: str) -> object:
    resources = cast(Any, context.resources)
    if not hasattr(resources, name):
        raise AttributeError(f"Dagster resource 없음: {name}")
    return getattr(resources, name)


def _mapping_list(value: object) -> list[Mapping[str, object]]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise TypeError("dedup refresh config list가 아님")
    result: list[Mapping[str, object]] = []
    for item in value:
        if not isinstance(item, Mapping):
            raise TypeError("dedup refresh config item은 mapping이어야 함")
        result.append(cast(Mapping[str, object], item))
    return result


def _pair_rule(pair: Mapping[str, object]) -> tuple[str, dict[str, Any]]:
    """쌍 config → ``(match, client 키워드 인자)``(#1468).

    ``route_overlap``은 ``buffer_m``·``min_overlap_ratio``가 필수다. 점 쌍은 적힌 것만
    넘긴다(``max_distance_m``, ``score``가 아닌 ``match``).
    """
    match = pair.get("match", "score")
    if not isinstance(match, str) or match not in _PAIR_MATCH_MODES:
        raise ValueError(f"pair.match 값이 아님: {match!r}")
    allowed = _ROUTE_PAIR_KEYS if match == "route_overlap" else _POINT_PAIR_KEYS
    unknown = sorted(set(pair) - allowed)
    if unknown:
        # 다른 방식의 옵션(오타 포함)을 조용히 버리지 않는다.
        raise ValueError(f"pair.match={match!r}에 쓰지 않는 키: {unknown}")
    if match == "route_overlap":
        ratio = _positive_float(pair.get("min_overlap_ratio"), "min_overlap_ratio")
        if ratio > 1:
            raise ValueError("pair.min_overlap_ratio는 1 이하여야 함")
        return match, {
            "buffer_m": _positive_float(pair.get("buffer_m"), "buffer_m"),
            "min_overlap_ratio": ratio,
        }
    options: dict[str, Any] = {}
    if pair.get("max_distance_m") is not None:
        options["max_distance_m"] = _positive_float(pair.get("max_distance_m"), "max_distance_m")
    if match != "score":
        # 근접 규칙의 반경은 core 상수(PROXIMITY_RADIUS_M)라 탐색 반경은 선택이다.
        if "max_distance_m" not in options and match != "score_or_proximity":
            raise ValueError(f"pair.match={match!r}에는 max_distance_m이 필요함")
        options["match"] = match
    return match, options


def _sibling_rule(scope: Mapping[str, object]) -> tuple[str, dict[str, Any]]:
    """sibling scope config → ``(match, client 키워드 인자)``.

    scope 자체 키(provider·dataset_key·…)와 함께 ``max_distance_m``·``match``만 읽는다 —
    쌍 규칙과 같은 검증(``score``가 아니면 거리 필수)을 쓴다. ``route_overlap``은 sibling에
    없다.
    """
    rule = {key: scope[key] for key in ("match", "max_distance_m") if key in scope}
    match, options = _pair_rule(rule)
    if match in ("route_overlap", "score_or_proximity"):
        raise ValueError(f"sibling scope에는 {match}을 쓸 수 없음")
    return match, options


def _positive_float(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        raise TypeError(f"pair.{name}는 숫자여야 함")
    number = float(value)
    if not number > 0 or math.isinf(number):
        raise ValueError(f"pair.{name}는 0보다 큰 유한한 수여야 함")
    return number


def _scope_from_config(
    value: object,
    *,
    default_limit: int,
) -> DedupRefreshScope:
    if not isinstance(value, Mapping):
        raise TypeError("dedup refresh scope는 mapping이어야 함")
    provider = value.get("provider")
    if not isinstance(provider, str) or not provider:
        raise ValueError("dedup refresh scope.provider는 필수")
    dataset_key_value = value.get("dataset_key")
    if dataset_key_value is not None and not isinstance(dataset_key_value, str):
        raise TypeError("dedup refresh scope.dataset_key는 문자열이어야 함")
    limit_value = value.get("limit", default_limit)
    return DedupRefreshScope(
        provider=provider,
        dataset_key=dataset_key_value,
        kinds=_string_tuple(value.get("kinds")),
        categories=_string_tuple(value.get("categories")),
        limit=_int_config(limit_value, default=default_limit),
        cursor_updated_at=_datetime_config(value.get("cursor_updated_at")),
        cursor_feature_id=_optional_string(value.get("cursor_feature_id")),
    )


def _string_tuple(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    if not isinstance(value, Sequence):
        raise TypeError("dedup refresh scope filter는 문자열 목록이어야 함")
    return tuple(str(item) for item in value if str(item))


def _int_config(value: object, *, default: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        raise TypeError("정수 config에 boolean은 사용할 수 없음")
    if isinstance(value, int | str):
        return int(value)
    raise TypeError("정수 config 값이어야 함")


def _bounded_int_config(
    value: object,
    *,
    name: str,
    default: int,
    minimum: int,
    maximum: int | None = None,
) -> int:
    try:
        result = _int_config(value, default=default)
    except (TypeError, ValueError) as exc:
        raise Failure(
            description=f"{name} config가 정수가 아닙니다.",
            allow_retries=False,
        ) from exc
    if result < minimum or (maximum is not None and result > maximum):
        suffix = f"{maximum} 이하" if maximum is not None else ""
        conjunction = " " if suffix else ""
        raise Failure(
            description=(
                f"{name} config는 {minimum} 이상{conjunction}{suffix}이어야 합니다."
            ),
            allow_retries=False,
        )
    return result


def _cache_target_snapshot_storage_alert_metadata(
    result: Any,
    *,
    table_byte_ceiling: int,
    index_byte_ceiling: int,
    dead_tuple_ceiling: int,
    vacuum_lag_ceiling_seconds: int,
) -> dict[str, object]:
    not_observed = "not_observed"
    table_bytes = result.snapshot_table_bytes
    index_bytes = result.snapshot_index_bytes
    dead_tuples = result.snapshot_dead_tuples
    vacuum_lag = result.snapshot_vacuum_lag_seconds
    available = table_bytes is not None and index_bytes is not None and dead_tuples is not None
    total_relation_bytes: int | str = not_observed
    if available:
        assert table_bytes is not None
        assert index_bytes is not None
        assert dead_tuples is not None
        total_relation_bytes = table_bytes + index_bytes
    table_alert = bool(available and table_bytes is not None and table_bytes > table_byte_ceiling)
    index_alert = bool(available and index_bytes is not None and index_bytes > index_byte_ceiling)
    dead_tuple_alert = bool(
        available and dead_tuples is not None and dead_tuples > dead_tuple_ceiling
    )
    vacuum_lag_alert = bool(
        available
        and vacuum_lag is not None
        and vacuum_lag > vacuum_lag_ceiling_seconds
    )
    reasons = [
        reason
        for reason, active in (
            ("snapshot_table_bytes", table_alert),
            ("snapshot_index_bytes", index_alert),
            ("snapshot_dead_tuples", dead_tuple_alert),
            ("snapshot_vacuum_lag", vacuum_lag_alert),
        )
        if active
    ]
    observation_issue_reasons: list[str] = []
    if result.skipped:
        observation_issue_reasons.append("gc_overlap_skipped")
    elif not available:
        observation_issue_reasons.append("snapshot_storage_observation_unavailable")
    elif vacuum_lag is None:
        observation_issue_reasons.append("snapshot_vacuum_not_observed")
    return {
        "snapshot_storage_observed": available,
        "snapshot_table_bytes": table_bytes if table_bytes is not None else not_observed,
        "snapshot_index_bytes": index_bytes if index_bytes is not None else not_observed,
        "snapshot_total_relation_bytes": total_relation_bytes,
        "snapshot_dead_tuples": dead_tuples if dead_tuples is not None else not_observed,
        "snapshot_vacuum_lag_seconds": (
            vacuum_lag if vacuum_lag is not None else not_observed
        ),
        "snapshot_table_byte_ceiling": table_byte_ceiling,
        "snapshot_index_byte_ceiling": index_byte_ceiling,
        "snapshot_dead_tuple_ceiling": dead_tuple_ceiling,
        "snapshot_vacuum_lag_ceiling_seconds": vacuum_lag_ceiling_seconds,
        "snapshot_table_byte_alert": table_alert,
        "snapshot_index_byte_alert": index_alert,
        "snapshot_dead_tuple_alert": dead_tuple_alert,
        "snapshot_vacuum_lag_alert": vacuum_lag_alert,
        "snapshot_storage_alert": bool(reasons),
        "snapshot_storage_alert_reasons": reasons,
        "snapshot_storage_observation_issue": bool(observation_issue_reasons),
        "snapshot_storage_observation_issue_reasons": observation_issue_reasons,
        "snapshot_storage_requires_attention": bool(reasons or observation_issue_reasons),
    }


def _cache_target_referenced_alert_metadata(
    result: Any,
    *,
    item_ceiling: int,
    header_ceiling: int,
    item_growth_ceiling_per_hour: int,
    header_growth_ceiling_per_hour: int,
    growth_min_interval_seconds: int,
    observation_retention_days: int,
) -> dict[str, object]:
    not_observed = "not_observed"
    current_items = result.observation_referenced_items
    current_headers = result.observation_referenced_headers
    observed_at = result.observed_at
    baseline_observed_at = result.growth_baseline_observed_at
    baseline_items = result.growth_baseline_referenced_items
    baseline_headers = result.growth_baseline_referenced_headers
    previous_observed_at = result.previous_observed_at
    previous_items = result.previous_referenced_items
    previous_headers = result.previous_referenced_headers
    observation_available = (
        current_items is not None
        and current_headers is not None
        and observed_at is not None
        and result.observation_run_id is not None
    )
    growth_elapsed_seconds: float | None = None
    growth_item_delta: int | None = None
    growth_header_delta: int | None = None
    if (
        observation_available
        and baseline_observed_at is not None
        and baseline_items is not None
        and baseline_headers is not None
    ):
        growth_elapsed_seconds = (
            observed_at - baseline_observed_at
        ).total_seconds()
        growth_item_delta = current_items - baseline_items
        growth_header_delta = current_headers - baseline_headers
    previous_elapsed_seconds: float | None = None
    item_delta: int | None = None
    header_delta: int | None = None
    if (
        observation_available
        and previous_observed_at is not None
        and previous_items is not None
        and previous_headers is not None
    ):
        previous_elapsed_seconds = (
            observed_at - previous_observed_at
        ).total_seconds()
        item_delta = current_items - previous_items
        header_delta = current_headers - previous_headers
    persisted_min_interval = (
        result.observation_growth_min_interval_seconds
        if result.observation_growth_min_interval_seconds is not None
        else growth_min_interval_seconds
    )
    growth_observed = bool(
        growth_elapsed_seconds is not None
        and result.observation_growth_baseline_eligible is True
        and (
            previous_elapsed_seconds is None
            or previous_elapsed_seconds > 0
        )
        and growth_elapsed_seconds >= persisted_min_interval
        and growth_elapsed_seconds > 0
    )
    item_growth_per_hour = (
        growth_item_delta / growth_elapsed_seconds * 3_600
        if growth_observed
        and growth_item_delta is not None
        and growth_elapsed_seconds is not None
        else None
    )
    header_growth_per_hour = (
        growth_header_delta / growth_elapsed_seconds * 3_600
        if growth_observed
        and growth_header_delta is not None
        and growth_elapsed_seconds is not None
        else None
    )
    item_ceiling_alert = bool(
        observation_available and current_items > item_ceiling
    )
    header_ceiling_alert = bool(
        observation_available and current_headers > header_ceiling
    )
    item_growth_alert = bool(
        item_growth_per_hour is not None
        and item_growth_per_hour > item_growth_ceiling_per_hour
    )
    header_growth_alert = bool(
        header_growth_per_hour is not None
        and header_growth_per_hour > header_growth_ceiling_per_hour
    )
    item_inventory_loss_alert = bool(item_delta is not None and item_delta < 0)
    header_inventory_loss_alert = bool(
        header_delta is not None and header_delta < 0
    )
    non_forward_clock = bool(
        (
            previous_elapsed_seconds is not None
            and previous_elapsed_seconds <= 0
        )
        or (
            growth_elapsed_seconds is not None
            and growth_elapsed_seconds <= 0
        )
    )
    if result.skipped:
        observation_status = "overlap_skipped"
        observation_issue_reasons = ["gc_overlap_skipped"]
    elif not observation_available:
        observation_status = "unavailable"
        observation_issue_reasons = ["referenced_observation_unavailable"]
    elif non_forward_clock:
        observation_status = "non_forward_database_clock"
        observation_issue_reasons = ["non_forward_database_clock"]
    else:
        observation_status = "observed"
        observation_issue_reasons = []
    if not observation_available:
        growth_unobserved_reason = "referenced_observation_unavailable"
    elif baseline_observed_at is None:
        growth_unobserved_reason = "first_observation"
    elif non_forward_clock:
        growth_unobserved_reason = "non_forward_database_clock"
    elif not growth_observed:
        growth_unobserved_reason = "minimum_interval_not_reached"
    else:
        growth_unobserved_reason = "observed"
    reasons = [
        reason
        for reason, active in (
            ("referenced_item_ceiling", item_ceiling_alert),
            ("referenced_header_ceiling", header_ceiling_alert),
            ("referenced_item_growth", item_growth_alert),
            ("referenced_header_growth", header_growth_alert),
            ("referenced_item_inventory_loss", item_inventory_loss_alert),
            ("referenced_header_inventory_loss", header_inventory_loss_alert),
        )
        if active
    ]
    return {
        "referenced_observation_available": observation_available,
        "referenced_observation_status": observation_status,
        "referenced_observation_issue": bool(observation_issue_reasons),
        "referenced_observation_issue_reasons": observation_issue_reasons,
        "referenced_observation_run_id": (
            result.observation_run_id if observation_available else not_observed
        ),
        "referenced_observed_at": (
            observed_at.isoformat() if observation_available else not_observed
        ),
        "referenced_observation_items": (
            current_items if observation_available else not_observed
        ),
        "referenced_observation_headers": (
            current_headers if observation_available else not_observed
        ),
        "previous_referenced_observation_run_id": (
            result.previous_observation_run_id
            if result.previous_observation_run_id is not None
            else not_observed
        ),
        "previous_referenced_observed_at": (
            previous_observed_at.isoformat()
            if previous_observed_at is not None
            else not_observed
        ),
        "previous_referenced_items": (
            previous_items if previous_items is not None else not_observed
        ),
        "previous_referenced_headers": (
            previous_headers if previous_headers is not None else not_observed
        ),
        "growth_baseline_observation_run_id": (
            result.growth_baseline_observation_run_id
            if result.growth_baseline_observation_run_id is not None
            else not_observed
        ),
        "growth_baseline_observed_at": (
            baseline_observed_at.isoformat()
            if baseline_observed_at is not None
            else not_observed
        ),
        "growth_baseline_referenced_items": (
            baseline_items if baseline_items is not None else not_observed
        ),
        "growth_baseline_referenced_headers": (
            baseline_headers if baseline_headers is not None else not_observed
        ),
        "referenced_observation_growth_baseline_eligible": (
            result.observation_growth_baseline_eligible
            if observation_available
            else not_observed
        ),
        "referenced_observation_elapsed_seconds": (
            previous_elapsed_seconds
            if previous_elapsed_seconds is not None
            else not_observed
        ),
        "referenced_items_delta": item_delta if item_delta is not None else not_observed,
        "referenced_headers_delta": (
            header_delta if header_delta is not None else not_observed
        ),
        "referenced_growth_baseline_elapsed_seconds": (
            growth_elapsed_seconds
            if growth_elapsed_seconds is not None
            else not_observed
        ),
        "referenced_items_growth_baseline_delta": (
            growth_item_delta
            if growth_item_delta is not None
            else not_observed
        ),
        "referenced_headers_growth_baseline_delta": (
            growth_header_delta
            if growth_header_delta is not None
            else not_observed
        ),
        "referenced_growth_rate_observed": growth_observed,
        "referenced_growth_unobserved_reason": growth_unobserved_reason,
        "referenced_items_growth_per_hour": (
            item_growth_per_hour
            if item_growth_per_hour is not None
            else not_observed
        ),
        "referenced_headers_growth_per_hour": (
            header_growth_per_hour
            if header_growth_per_hour is not None
            else not_observed
        ),
        "referenced_item_ceiling": item_ceiling,
        "referenced_header_ceiling": header_ceiling,
        "referenced_item_growth_ceiling_per_hour": item_growth_ceiling_per_hour,
        "referenced_header_growth_ceiling_per_hour": (
            header_growth_ceiling_per_hour
        ),
        "referenced_growth_min_interval_seconds": persisted_min_interval,
        "referenced_observation_retention_days": observation_retention_days,
        "referenced_item_ceiling_alert": item_ceiling_alert,
        "referenced_header_ceiling_alert": header_ceiling_alert,
        "referenced_retention_ceiling_alert": (
            item_ceiling_alert or header_ceiling_alert
        ),
        "referenced_item_growth_alert": item_growth_alert,
        "referenced_header_growth_alert": header_growth_alert,
        "referenced_growth_alert": item_growth_alert or header_growth_alert,
        "referenced_item_inventory_loss_alert": item_inventory_loss_alert,
        "referenced_header_inventory_loss_alert": header_inventory_loss_alert,
        "referenced_inventory_loss_alert": (
            item_inventory_loss_alert or header_inventory_loss_alert
        ),
        "referenced_alert": bool(reasons),
        "referenced_alert_reasons": reasons,
        "referenced_requires_attention": bool(reasons or observation_issue_reasons),
    }


def _datetime_config(value: object) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        return datetime.fromisoformat(value)
    raise TypeError("datetime config 값은 ISO 문자열이어야 함")


def _optional_string(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError("문자열 config 값이어야 함")
    return value


def _dedup_metadata(
    *,
    pair_results: list[DedupRefreshResult],
    sibling_results: list[DedupRefreshResult],
) -> dict[str, object]:
    results = [*pair_results, *sibling_results]
    return {
        "pair_scope_count": len(pair_results),
        "sibling_scope_count": len(sibling_results),
        "feature_left_total": sum(result.left_count for result in results),
        "feature_right_total": sum(result.right_count for result in results),
        "candidates_total": sum(len(result.candidates) for result in results),
        "queue_inserted": sum(result.queue.inserted for result in results),
        "queue_updated": sum(result.queue.updated for result in results),
        "queue_skipped": sum(result.queue.skipped for result in results),
        "stale_dropped": sum(result.stale_dropped for result in results),
        # 다시 내보낸 쌍의 점수 하락(#1591 N1) — 재채점 op가 자기 하락과 합쳐 다시 보고한다.
        **dedup_regression_metadata(
            [item for result in results for item in result.queue.regressions]
        ),
        "results": [result.as_metadata() for result in results],
    }


def _consistency_metadata(report: ConsistencyReport) -> dict[str, object]:
    # dedup 큐 수치는 `refresh_dedup_candidates` step metadata가 소유한다 — 보고는 그 step보다
    # 먼저 돌기 때문이다(2026-11-29).
    return {
        "batch_id": report.batch_id,
        "severity_max": report.severity_max,
        "total_violations": int(report.summary.get("total_violations", 0)),
        "cases_evaluated": int(report.summary.get("cases_evaluated", 0)),
        "case_counts": dict(report.summary.get("by_code", {})),
    }
