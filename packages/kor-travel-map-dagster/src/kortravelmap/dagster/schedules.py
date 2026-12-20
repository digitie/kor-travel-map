"""Provider Feature 적재 Dagster schedule 정의."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Final

from kortravelcommon.dagster import RecoveryPolicy
from kortravelcommon.dagster_jobs import JobFactory
from kortravelmap.core.sync_scope import DATASET_WIDE_SYNC_SCOPE
from kortravelmap.providers.datagokr_file_data import DATAGOKR_FILEDATA_DATASETS
from kortravelmap.providers.knps import (
    KNPS_LOADABLE_GEOMETRY_DATASET_KEYS,
    KNPS_PLACE_DATASETS,
)
from kortravelmap.providers.knps import PROVIDER_NAME as KNPS_PROVIDER_NAME
from kortravelmap.settings import KorTravelMapSettings

from dagster import (
    MAX_RUNTIME_SECONDS_TAG,
    AssetsDefinition,
)

from .assets import (
    feature_event_krheritage_events,
    feature_event_visitkorea_festivals,
    feature_geometry_knps_records,
    feature_notice_krforest_landslide_forecast_issues,
    feature_place_datagokr_file_data,
    feature_place_datagokr_river_museums,
    feature_place_datagokr_visiting_breweries,
    feature_place_khoa_beaches,
    feature_place_knps_geosites,
    feature_place_knps_points,
    feature_place_kor_travel_concierge_youtube,
    feature_place_krforest_arboretums,
    feature_place_krforest_recreation_forests,
    feature_place_krforest_welfare,
    feature_place_krheritage_items,
    feature_place_krmount_points,
    feature_place_mois_licenses,
    feature_place_standard_city_parks,
    feature_place_standard_museums,
    feature_place_standard_parking_lots,
    feature_place_standard_rural_experience_villages,
    feature_place_standard_special_streets,
    feature_place_standard_tourist_attractions,
    feature_place_standard_traditional_markets,
    feature_place_tourapi_gocamping,
    feature_place_transport_airports,
    feature_place_transport_ferry_ports,
    feature_place_transport_fuel_stations,
    feature_place_transport_rail_stations,
    feature_place_transport_rest_areas,
    feature_place_transport_shelters,
    feature_place_visitkorea_tourist_attractions,
    feature_route_krforest_dulle_trails,
    feature_route_krforest_mountain_trails,
    feature_route_krmount_courses,
    feature_route_tourapi_durunubi_courses,
)
from .feature_operation_tracking import (
    EXECUTION_SCOPES_TAG,
    DeclaredExecutionScope,
    encode_execution_scopes,
)
from .mcst_features import feature_place_mcst_culture
from .run_priority import run_priority_tags
from .schedule_factory import KST_TIMEZONE, map_schedule

if TYPE_CHECKING:
    from dagster._core.definitions.unresolved_asset_job_definition import (
        UnresolvedAssetJobDefinition,
    )

_FRESHNESS_RUN_MAX_RUNTIME_SECONDS: Final[int] = 7_200
"""고아 run 회수가 중요한 notice/OpiNet job의 개별 실행 상한."""


@dataclass(frozen=True)
class FeatureLoadScheduleSpec:
    """Feature load asset 1개에 대응하는 provider schedule spec."""

    asset: AssetsDefinition
    job_name: str
    schedule_name: str
    cron_schedule: str
    description: str
    run_config: Mapping[str, Any] | None = None
    max_runtime_seconds: int | None = None
    hard_runtime_seconds: int | None = None
    """pool 안 적재 run의 Dagster run 상한(``dagster/max_runtime``)만 줄인다.

    :attr:`max_runtime_seconds`는 "지연되면 안 되는 freshness 민감 job" 분류이기도 해서(그런 job은
    ``GEO_HEAVY_POOL``에서 빠진다 — ``tests/lint/test_geo_heavy_assets_declare_the_pool.py``)
    pool에 남는 적재의 짧은 상한은 이 칸으로 준다(두루누비 GPX — ADR-130 결정 14).
    """
    execution_scopes: tuple[DeclaredExecutionScope, ...] = ()
    """이 job의 run이 실행하는 scope 선언 (비면 operation의 실행 가능 scope 전체).

    operation의 실행 가능 scope가 여러 개인데 run이 그 일부만 실행하면 반드시
    선언해야 한다. 선언이 없으면 guard가 실행하지도 않을 member까지 running으로
    만들고, terminal reconcile이 그 미완료 member 때문에 operation을
    ``tracking_invariant`` 실패로 떨어뜨린다.
    """


_DATAGOKR_FILEDATA_MONTHLY_CRONS: Final[tuple[str, ...]] = (
    "52 4 4 * *",
    "53 4 4 * *",
    "54 4 4 * *",
    "56 4 4 * *",
)
"""curated fileData 4개 dataset을 매월 4일 새벽에 순차 적재한다."""


def _datagokr_file_data_run_config(dataset_key: str) -> dict[str, Any]:
    return {
        "resources": {
            "datagokr_file_data_dataset_key": {
                "config": {"dataset_key": dataset_key},
            },
            "datagokr_file_data_records": {
                "config": {"dataset_key": dataset_key},
            },
        }
    }


@dataclass(frozen=True)
class KnpsScheduleBinding:
    """KNPS schedule 1개가 적재할 dataset — run_config와 실행 manifest의 공통 출처."""

    dataset_key: str
    run_config: dict[str, Any]
    execution_scopes: tuple[DeclaredExecutionScope, ...]


def knps_schedule_binding(
    *,
    setting_name: str,
    dataset_key_resource: str,
    records_resource: str,
) -> KnpsScheduleBinding:
    """운영자 설정에서 KNPS schedule dataset을 읽어 run_config와 선언을 함께 만든다.

    ``KOR_TRAVEL_MAP_KNPS_POINT_DATASET_KEY`` / ``..._GEOMETRY_DATASET_KEY``는
    schedule이 run_config를 갖기 전부터 있던 운영자 노브다. 그 값은
    ``definitions._settings_value_resource``(``knps_*_dataset_key``)와
    ``resources._build_knps_record_resource``(``knps_*_records``)의
    ``configured or getattr(settings, setting_name)`` fallback에서 읽힌다. schedule이
    run_config로 dataset을 상수에 못 박으면 두 resource 모두 ``configured`` 쪽을
    타서 그 fallback이 영영 선택되지 않는다 — 노브가 조용히 죽는다.

    그래서 dataset key를 상수로 두지 않고 여기서 **한 번** 읽어 run_config와 실행
    manifest 선언을 같은 값에서 만든다. 노브를 눌러도 선언과 실행이 갈라질 수 없고,
    ``schedules``의 사본과 ``settings`` 기본값이 따로 놀 여지도 없다.

    읽는 시점은 module import(= Dagster code location 로드)다. job/schedule 정의와
    그 tag가 그때 고정되므로 dataset key도 같은 시점이어야 한다 — cron override를
    import 시점에 읽는 ``schedule_overrides.cron_for_schedule``과 같은 계약이다.
    """
    return knps_dataset_binding(
        dataset_key=str(getattr(KorTravelMapSettings(), setting_name)),
        dataset_key_resource=dataset_key_resource,
        records_resource=records_resource,
    )


def knps_dataset_binding(
    *,
    dataset_key: str,
    dataset_key_resource: str,
    records_resource: str,
) -> KnpsScheduleBinding:
    """KNPS dataset 1개의 run_config와 실행 manifest 선언을 한 값에서 만든다."""
    return KnpsScheduleBinding(
        dataset_key=dataset_key,
        run_config={
            "resources": {
                dataset_key_resource: {"config": {"dataset_key": dataset_key}},
                records_resource: {"config": {"dataset_key": dataset_key}},
            }
        },
        execution_scopes=(
            DeclaredExecutionScope(
                provider=KNPS_PROVIDER_NAME,
                dataset_key=dataset_key,
                sync_scope=DATASET_WIDE_SYNC_SCOPE,
            ),
        ),
    )


_KNPS_POINT_SCHEDULE: Final[KnpsScheduleBinding] = knps_schedule_binding(
    setting_name="knps_point_dataset_key",
    dataset_key_resource="knps_point_dataset_key",
    records_resource="knps_point_records",
)
_KNPS_GEOMETRY_SCHEDULE: Final[KnpsScheduleBinding] = knps_schedule_binding(
    setting_name="knps_geometry_dataset_key",
    dataset_key_resource="knps_geometry_dataset_key",
    records_resource="knps_geometry_records",
)


def _datagokr_file_data_schedule_specs() -> tuple[FeatureLoadScheduleSpec, ...]:
    return tuple(
        FeatureLoadScheduleSpec(
            asset=feature_place_datagokr_file_data,
            job_name=f"feature_place_{dataset_key}_job",
            schedule_name=f"feature_place_{dataset_key}_monthly_schedule",
            cron_schedule=cron_schedule,
            description=(
                f"data.go.kr curated fileData {dataset.label} place Feature 월 1회 적재."
            ),
            run_config=_datagokr_file_data_run_config(dataset_key),
        )
        for cron_schedule, (dataset_key, dataset) in zip(
            _DATAGOKR_FILEDATA_MONTHLY_CRONS,
            DATAGOKR_FILEDATA_DATASETS.items(),
            strict=True,
        )
    )


FEATURE_LOAD_SCHEDULE_SPECS: Final[tuple[FeatureLoadScheduleSpec, ...]] = (
    # 아래 둘(과 공항)은 kor-travel-transport export를 읽는다(ADR-106). 상류 쿼터는 transport가
    # 지고, Map은 transport 수집 주기 뒤에 맞춘다. 유가·돌발 PG 적재는 ADR-114 결정 7(1단계,
    # migration 419)로 퇴역했다 — 그 현재 상태는 Valkey(`transport_state`)가 든다.
    FeatureLoadScheduleSpec(
        asset=feature_place_transport_fuel_stations,
        job_name="feature_place_transport_fuel_stations_job",
        schedule_name="feature_place_transport_fuel_stations_weekly_schedule",
        # 이름의 ``weekly``는 역사다 — 이름을 바꾸면 prod의 RUNNING instigator가 로드할 수 없는
        # 행으로 남는다(docs/runbooks/docker-app.md "날씨 제거 배포의 전제").
        # 주기는 아래 cron이 정본이다.
        # 매일 00:35 KST — 02:15~06:15 월·주간 적재 띠와 05:45~07:00 창을 피한다. 원천 payload에서
        # 가격·판촉 키를 빼(providers.opinet.OPINET_STATION_VOLATILE_RAW_KEYS) 바뀐 주유소만 쓰고
        # 역지오코딩하므로 몇 분이다. 배포 뒤 첫 적재만 payload 모양이 바뀌어 전량(약 75분)이다.
        cron_schedule="35 0 * * *",
        description="주유소 place Feature 매일 적재(transport export, 바뀐 주유소만 쓴다).",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_transport_rest_areas,
        job_name="feature_place_transport_rest_areas_job",
        schedule_name="feature_place_transport_rest_areas_weekly_schedule",
        cron_schedule="20 4 * * 1",
        description="고속도로 휴게소 place Feature 주 1회 적재(transport export).",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_transport_rail_stations,
        job_name="feature_place_transport_rail_stations_job",
        schedule_name="feature_place_transport_rail_stations_weekly_schedule",
        cron_schedule="30 4 * * 1",
        description="도시·광역철도 역 place 주 1회 적재(transport 기준정보, ADR-120).",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_transport_ferry_ports,
        job_name="feature_place_transport_ferry_ports_job",
        schedule_name="feature_place_transport_ferry_ports_weekly_schedule",
        cron_schedule="40 4 * * 1",
        description="여객선 항구 place Feature 주 1회 적재(transport 기준정보 export, ADR-120).",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_krheritage_items,
        job_name="feature_place_krheritage_items_job",
        schedule_name="feature_place_krheritage_items_monthly_schedule",
        cron_schedule="15 2 2 * *",
        description="국가유산 item place/area Feature 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_event_krheritage_events,
        job_name="feature_event_krheritage_events_job",
        schedule_name="feature_event_krheritage_events_monthly_schedule",
        cron_schedule="25 3 2 * *",
        description="국가유산 행사 event Feature 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_mois_licenses,
        job_name="feature_place_mois_licenses_job",
        schedule_name="feature_place_mois_licenses_monthly_schedule",
        cron_schedule="35 4 2 * *",
        description=(
            "MOIS 인허가 place Feature 월 1회 재개형 적재 시작(ADR-108). run 하나는 시간 "
            "상한까지만 가고, 나머지는 feature_place_mois_licenses_continuation_sensor가 잇는다."
        ),
        # 이어 달리기 run이 도는 중에 월간 tick이 오면 겹쳐 띄우지 않는다(공용 합치기 —
        # ``schedule_factory``) — 재개형이라 겹쳐도 틀리지는 않지만 GEO_HEAVY pool 뒤에 같은
        # 일을 하나 더 줄 세울 뿐이다.
    ),
    # KNPS: ``0089_tvn33_expand_seed``가 이 두 operation에 각각 dataset 5개를
    # 결박하지만 asset은 run 1회에 ``knps_*_dataset_key`` resource가 가리키는 1개만
    # 적재한다. 그래서 실행 manifest와 run_config를 한 값에서 함께 만들어 선언과
    # 실행이 갈라질 수 없게 한다. 이 spec은 운영자 노브가 고른 dataset을 돌리고,
    # 나머지 dataset은 :data:`KNPS_DATASET_SCHEDULE_SPECS`가 하나씩 돌린다(#1450).
    FeatureLoadScheduleSpec(
        asset=feature_place_knps_points,
        job_name="feature_place_knps_points_job",
        schedule_name="feature_place_knps_points_monthly_schedule",
        cron_schedule="45 3 3 * *",
        description="국립공원 point/place Feature 월 1회 적재.",
        run_config=_KNPS_POINT_SCHEDULE.run_config,
        execution_scopes=_KNPS_POINT_SCHEDULE.execution_scopes,
    ),
    FeatureLoadScheduleSpec(
        asset=feature_geometry_knps_records,
        job_name="feature_geometry_knps_records_job",
        schedule_name="feature_geometry_knps_records_monthly_schedule",
        cron_schedule="15 4 3 * *",
        description="국립공원 route/area geometry Feature 월 1회 적재.",
        run_config=_KNPS_GEOMETRY_SCHEDULE.run_config,
        execution_scopes=_KNPS_GEOMETRY_SCHEDULE.execution_scopes,
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_krforest_recreation_forests,
        job_name="feature_place_krforest_recreation_forests_job",
        schedule_name="feature_place_krforest_recreation_forests_monthly_schedule",
        cron_schedule="5 4 4 * *",
        description="전국 자연휴양림 place Feature 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_krforest_arboretums,
        job_name="feature_place_krforest_arboretums_job",
        schedule_name="feature_place_krforest_arboretums_monthly_schedule",
        cron_schedule="15 4 4 * *",
        description="휴양림 수목원 place Feature 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_krforest_welfare,
        job_name="feature_place_krforest_welfare_job",
        schedule_name="feature_place_krforest_welfare_monthly_schedule",
        cron_schedule="15 3 10 * *",
        description="산림복지진흥원 소속기관 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_knps_geosites,
        job_name="feature_place_knps_geosites_job",
        schedule_name="feature_place_knps_geosites_monthly_schedule",
        cron_schedule="15 3 11 * *",
        description="국가지질공원 지질명소 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_datagokr_river_museums,
        job_name="feature_place_datagokr_river_museums_job",
        schedule_name="feature_place_datagokr_river_museums_monthly_schedule",
        cron_schedule="15 3 12 * *",
        description="강문화관 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_datagokr_visiting_breweries,
        job_name="feature_place_datagokr_visiting_breweries_job",
        schedule_name="feature_place_datagokr_visiting_breweries_monthly_schedule",
        cron_schedule="15 3 13 * *",
        description="찾아가는 양조장 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_transport_shelters,
        job_name="feature_place_transport_shelters_job",
        schedule_name="feature_place_transport_shelters_monthly_schedule",
        cron_schedule="15 3 14 * *",
        description="졸음쉼터 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_krmount_points,
        job_name="feature_place_krmount_points_job",
        schedule_name="feature_place_krmount_points_monthly_schedule",
        cron_schedule="15 3 15 * *",
        description="숲길 POI 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_route_krmount_courses,
        job_name="feature_route_krmount_courses_job",
        schedule_name="feature_route_krmount_courses_monthly_schedule",
        cron_schedule="15 3 16 * *",
        description="숲길 GPX 코스 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_route_krforest_mountain_trails,
        job_name="feature_route_krforest_mountain_trails_job",
        schedule_name="feature_route_krforest_mountain_trails_monthly_schedule",
        cron_schedule="25 4 4 * *",
        description="산림청 등산로 route Feature 월 1회 적재(C05A).",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_route_krforest_dulle_trails,
        job_name="feature_route_krforest_dulle_trails_job",
        schedule_name="feature_route_krforest_dulle_trails_monthly_schedule",
        cron_schedule="35 4 4 * *",
        description="산림청 둘레길 route Feature 월 1회 적재(C05A).",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_route_tourapi_durunubi_courses,
        job_name="feature_route_tourapi_durunubi_courses_job",
        schedule_name="feature_route_tourapi_durunubi_courses_monthly_schedule",
        # 코스 175건·길 목록 2호출 + GPX 175파일(ADR-130). 원천 갱신이 드물어 월 1회. 04:45는
        # 관광지 매일 적재와 같은 분이라 05:35로 비킨다(2026-11-30 리뷰). GPX 175파일(파일당
        # 60초 상한, 동시 2)이 길게 늘어져도 pool을 반나절 쥐지 않게 run 상한 1시간.
        cron_schedule="35 5 6 * *",
        hard_runtime_seconds=3_600,
        description="두루누비 걷기·자전거 코스 route Feature 월 1회 적재(ADR-130).",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_notice_krforest_landslide_forecast_issues,
        job_name="feature_notice_krforest_landslide_forecast_issues_job",
        schedule_name="feature_notice_krforest_landslide_forecast_issues_six_daily_schedule",
        cron_schedule="20 1,5,9,13,17,21 * * *",
        description="산림청 산사태 예보발령·해제 notice 하루 6회 적재(C05D).",
        max_runtime_seconds=_FRESHNESS_RUN_MAX_RUNTIME_SECONDS,
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_standard_museums,
        job_name="feature_place_standard_museums_job",
        schedule_name="feature_place_standard_museums_monthly_schedule",
        cron_schedule="25 4 4 * *",
        description="전국박물관미술관표준데이터 place Feature 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_standard_tourist_attractions,
        job_name="feature_place_standard_tourist_attractions_job",
        schedule_name="feature_place_standard_tourist_attractions_monthly_schedule",
        cron_schedule="35 4 4 * *",
        description="전국관광지표준데이터 place Feature 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_standard_parking_lots,
        job_name="feature_place_standard_parking_lots_job",
        schedule_name="feature_place_standard_parking_lots_monthly_schedule",
        cron_schedule="45 4 4 * *",
        description="전국주차장표준데이터 place Feature 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_standard_special_streets,
        job_name="feature_place_standard_special_streets_job",
        schedule_name="feature_place_standard_special_streets_monthly_schedule",
        cron_schedule="50 4 4 * *",
        description="전국지역특화거리표준데이터 place anchor Feature 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_standard_traditional_markets,
        job_name="feature_place_standard_traditional_markets_job",
        schedule_name="feature_place_standard_traditional_markets_monthly_schedule",
        # 원천은 연간 갱신이지만 기관별 등록분이 매월 초 전국 단위로 병합된다.
        cron_schedule="40 5 5 * *",
        description="전국전통시장표준데이터 place Feature 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_standard_city_parks,
        job_name="feature_place_standard_city_parks_job",
        schedule_name="feature_place_standard_city_parks_monthly_schedule",
        # 원천 갱신주기는 연간이지만 기관별 등록분이 매월 초 전국 단위로 병합된다(ADR-132).
        cron_schedule="50 5 5 * *",
        description="전국도시공원정보표준데이터 공원 place Feature 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_standard_rural_experience_villages,
        job_name="feature_place_standard_rural_experience_villages_job",
        schedule_name="feature_place_standard_rural_experience_villages_monthly_schedule",
        # 원천 갱신주기는 반기지만 포털이 매월 초 병합한다 — 월 1회면 반기 갱신을 한 달 안에 받는다.
        cron_schedule="55 5 5 * *",
        description="전국농어촌체험휴양마을표준데이터 체험마을 place Feature 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_visitkorea_tourist_attractions,
        job_name="feature_place_visitkorea_tourist_attractions_job",
        schedule_name="feature_place_visitkorea_tourist_attractions_daily_schedule",
        # 목록은 매일 바뀌고(수정·신규), 상세는 `detailCommon2` run 예산 850건과
        # 상세 op(소개·이미지·무장애)별 하루 900건씩 채운다(#1459·ADR-126,
        # KST 날짜 장부로 건별 예약).
        cron_schedule="45 4 * * *",
        description="TourAPI 관광지·문화시설·레포츠(12·14·28) place Feature 매일 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_tourapi_gocamping,
        job_name="feature_place_tourapi_gocamping_job",
        schedule_name="feature_place_tourapi_gocamping_weekly_schedule",
        # 캠핑장 목록은 천천히 바뀐다 — 주 1회(월 05:15 KST). 목록 4호출(ADR-130 결정 10).
        cron_schedule="15 5 * * 1",
        description="TourAPI 고캠핑 캠핑장 place Feature 주 1회 적재(ADR-130).",
    ),
    *_datagokr_file_data_schedule_specs(),
    FeatureLoadScheduleSpec(
        asset=feature_place_khoa_beaches,
        job_name="feature_place_khoa_beaches_job",
        schedule_name="feature_place_khoa_beaches_monthly_schedule",
        cron_schedule="55 4 4 * *",
        description="해양수산부 해수욕장정보 place Feature 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_transport_airports,
        job_name="feature_place_transport_airports_job",
        schedule_name="feature_place_transport_airports_monthly_schedule",
        cron_schedule="5 5 4 * *",
        description="공항 place Feature 월 1회 적재(transport export).",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_kor_travel_concierge_youtube,
        job_name="feature_place_kor_travel_concierge_youtube_job",
        schedule_name="feature_place_kor_travel_concierge_youtube_monthly_schedule",
        cron_schedule="40 3 3 * *",
        description="kor-travel-concierge YouTube 장소 후보 place Feature 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_event_visitkorea_festivals,
        job_name="feature_event_visitkorea_festivals_job",
        schedule_name="feature_event_visitkorea_festivals_daily_schedule",
        # 유일한 축제 원천(2026-11-10). 축제는 시기에 민감해 매일 받는다. 같은 ``detailCommon2``
        # 한도는 run 예산(관광지 850 + 축제 50)과 하루 900 장부가 지킨다 — 실행 순서와는 무관하다.
        cron_schedule="35 4 * * *",
        description="TourAPI 축제·공연·행사(15) event Feature 매일 적재.",
    ),
    # MCST 파일데이터 (T-220 재배선, #395) — 저빈도 시설 데이터, 월 1회.
    FeatureLoadScheduleSpec(
        asset=feature_place_mcst_culture,
        job_name="feature_place_mcst_culture_job",
        schedule_name="feature_place_mcst_culture_monthly_schedule",
        cron_schedule="30 4 3 * *",
        description="MCST 파일데이터 CSV 등록 dataset place Feature 월 1회 적재(slug별 분리 적재).",
    ),
)
"""현재 구현된 Feature provider asset의 기본 schedule 사양(job 1개당 1개)."""


@dataclass(frozen=True)
class _KnpsScheduleFamily:
    """KNPS operation 1개 — dataset 여럿이 결박된 job과 그 dataset registry."""

    job_name: str
    dataset_keys: frozenset[str]
    default: KnpsScheduleBinding
    dataset_key_resource: str
    records_resource: str


_KNPS_SCHEDULE_FAMILIES: Final[tuple[_KnpsScheduleFamily, ...]] = (
    _KnpsScheduleFamily(
        job_name="feature_place_knps_points_job",
        dataset_keys=frozenset(KNPS_PLACE_DATASETS),
        default=_KNPS_POINT_SCHEDULE,
        dataset_key_resource="knps_point_dataset_key",
        records_resource="knps_point_records",
    ),
    _KnpsScheduleFamily(
        job_name="feature_geometry_knps_records_job",
        dataset_keys=KNPS_LOADABLE_GEOMETRY_DATASET_KEYS,
        default=_KNPS_GEOMETRY_SCHEDULE,
        dataset_key_resource="knps_geometry_dataset_key",
        records_resource="knps_geometry_records",
    ),
)

_KNPS_DATASET_SCHEDULE_STEP_MINUTES: Final[int] = 2
"""같은 KNPS job의 dataset schedule 사이 간격(분). GEO_HEAVY pool에서 차례로 돈다."""


def _shift_cron_minute(cron_schedule: str, minutes: int) -> str:
    """``M H dom mon dow`` cron의 분만 민다. 시를 넘기면 거부한다(조용히 겹치지 않게)."""
    minute, *rest = cron_schedule.split()
    shifted = int(minute) + minutes
    if shifted > 59:
        raise ValueError(f"cron 분 {minute}+{minutes}가 시를 넘는다: {cron_schedule!r}")
    return " ".join((str(shifted), *rest))


def _knps_dataset_schedule_specs() -> tuple[FeatureLoadScheduleSpec, ...]:
    """KNPS operation에 결박된 dataset 중 기본 spec이 돌리지 않는 것마다 schedule 1개.

    기대 집합은 provider registry에서 유도한다 — 운영자 노브가 고른 dataset은 기본
    spec이 이미 돌리므로 빠진다. 같은 job을 쓰고 run_config·실행 manifest만 다르다.

    이름은 dataset key에서 나오므로 노브를 바꾸면 schedule 이름 집합이 바뀐다(Dagster
    RUNNING 상태·DB cron override는 이름에 묶인다). cron은 기본 spec의 **코드 기본값**에서
    민다 — 기본 spec의 override는 형제를 옮기지 않으며 각자 이름으로 override한다.
    """
    base = {spec.job_name: spec for spec in FEATURE_LOAD_SCHEDULE_SPECS}
    specs: list[FeatureLoadScheduleSpec] = []
    for family in _KNPS_SCHEDULE_FAMILIES:
        spec = base[family.job_name]
        prefix = family.job_name.removesuffix("_job")
        others = sorted(family.dataset_keys - {family.default.dataset_key})
        for index, dataset_key in enumerate(others, start=1):
            binding = knps_dataset_binding(
                dataset_key=dataset_key,
                dataset_key_resource=family.dataset_key_resource,
                records_resource=family.records_resource,
            )
            specs.append(
                replace(
                    spec,
                    schedule_name=(
                        f"{prefix}_{dataset_key.removeprefix('knps_')}_monthly_schedule"
                    ),
                    cron_schedule=_shift_cron_minute(
                        spec.cron_schedule, index * _KNPS_DATASET_SCHEDULE_STEP_MINUTES
                    ),
                    description=f"{spec.description} dataset {dataset_key}.",
                    run_config=binding.run_config,
                    execution_scopes=binding.execution_scopes,
                )
            )
    return tuple(specs)


KNPS_DATASET_SCHEDULE_SPECS: Final[tuple[FeatureLoadScheduleSpec, ...]] = (
    _knps_dataset_schedule_specs()
)
"""KNPS dataset별 추가 schedule 사양. job은 :data:`FEATURE_LOAD_SCHEDULE_SPECS`의 것을 쓴다.

job 정의(와 그 tag·기본 config)는 기본 spec의 것이다 — admin "지금 실행"이 이 schedule의
dataset을 돌리려면 schedule tag의 실행 manifest를 읽어 run_config를 만든다
(``kortravelmap.api.dagster_schedule_service``).
"""


def _resolved_run_config(spec: FeatureLoadScheduleSpec) -> dict[str, object]:
    """Dagster definition config만 사용한다; runtime identity registry는 없다."""
    return dict(spec.run_config or {})


def _execution_scope_tags(spec: FeatureLoadScheduleSpec) -> dict[str, str]:
    """실행 manifest 선언 tag. job 정의와 schedule 양쪽에 같은 값으로 실린다.

    job 정의에도 싣는 이유: schedule을 거치지 않는 수동 launch(admin UI의 "지금
    실행")는 schedule tag를 받지 않는다. 이 저장소가 그때 쏘는 GraphQL mutation은
    ``launchRun``이다(``kortravelmap.api.dagster_schedule_service``의
    ``KorTravelMapLaunchRun``). 그 경로의 run tag는 ``dagster_graphql``
    ``create_valid_pipeline_run``의
    ``merge_dicts(remote_job.tags, execution_metadata.tags)``라서 **job 정의
    tag만** 물려받는다(pinned dagster_graphql 소스 실측). 선언이 정의 tag에 없으면
    그 수동 run만 manifest가 operation 전체로 넓어져 schedule run과 다른 selection을
    DB에 쓴다.
    """
    if not spec.execution_scopes:
        return {}
    return {EXECUTION_SCOPES_TAG: encode_execution_scopes(spec.execution_scopes)}


def _run_cap_seconds(spec: FeatureLoadScheduleSpec) -> int | None:
    """run 상한 — freshness 상한이 우선, 없으면 pool 안 적재의 짧은 상한."""
    return spec.max_runtime_seconds or spec.hard_runtime_seconds


def _feature_load_job(spec: FeatureLoadScheduleSpec) -> UnresolvedAssetJobDefinition:
    policy = RecoveryPolicy(max_runtime_seconds=_run_cap_seconds(spec) or 21_600)
    job: UnresolvedAssetJobDefinition = JobFactory("map", policy).asset_job(
        spec.job_name,
        selection=[spec.asset],
        description=spec.description,
        tags={
            "kor_travel_map.operation_key": spec.job_name,
            **_execution_scope_tags(spec),
            **run_priority_tags(spec.job_name),
        },
        config=_resolved_run_config(spec),
    )
    return job


def _feature_load_schedule_tags(
    spec: FeatureLoadScheduleSpec,
) -> dict[str, str]:
    tags = {
        "kor_travel_map.operation_key": spec.job_name,
        "kor_travel_map.trigger_kind": "schedule",
        "kor_travel_map.timezone": KST_TIMEZONE,
    }
    tags.update(_execution_scope_tags(spec))
    cap = _run_cap_seconds(spec)
    if cap is not None:
        tags[MAX_RUNTIME_SECONDS_TAG] = str(cap)
    return tags


FEATURE_LOAD_JOBS: Final = [_feature_load_job(spec) for spec in FEATURE_LOAD_SCHEDULE_SPECS]
"""정기 Feature 적재 schedule이 실행하는 asset job 목록."""


#: 자동 적재를 **끈** provider. 이름을 여기 두는 것 자체가 결정의 기록이다.
#:
#: `default_status=STOPPED`만으로는 "기본값이 중지"가 아니다 — Dagster UI에서 한 번
#: 켜면 그 상태가 인스턴스에 저장되어 배포를 넘어 살아남고, 코드에는 그 사실이 남지
#: 않는다. 여기 있는 이름은 schedule 자체가 만들어지지 않으므로 켤 대상이 없다.
#:
#: **job은 그대로 둔다.** 백필이나 일회성 재적재는 여전히 필요하고, 그것은 사람이
#: 의도해서 한 번 돌리는 일이다. 끄는 것은 시계이지 능력이 아니다.
#:
#: 2026-09-09 — KMA(기상청)·AirKorea 자동 적재 중지(사용자 지시).
#:
#: 2026-10-01 — KMA는 이 목록에서 **뺐다.** 끈 것이 아니라 Map의 Dagster 정의에서
#: 걷어냈다(ADR-104, 소유자 결정): KMA는 kor-travel-weather가 소유하고 Map은 KMA
#: data.go.kr 오퍼레이션을 부르지 않는다. 이 목록은 "시계만 끈" provider의
#: 기록이고 KMA는 시계도 능력도 없으므로 여기 남을 이름이 아니다.
#:
#: 2026-10-01 — AirKorea도 같은 이유로 **뺐다.** Map은 weather kind feature를 어떤
#: 원천에서도 적재하지 않는다(ADR-105, 소유자 결정 — weather는 kor-travel-weather가
#: 소유한다). AirKorea job·asset·schedule이 정의에서 사라졌으므로 끌 시계가 없다.
#:
#: 2026-09-18 — data.go.kr 활용신청이 되지 않은 넷과, 오픈API가 아예 없는 하나를
#: 중지(사용자 지시). prod에서 32개 provider job을 한 번에 돌려 실패 원인을
#: 전수로 확정한 결과다.
#:
#: - 안산 세계맛집 · 경기 무슬림 친화 음식점 · 제주 향토음식점: odcloud **401**
#:   `{"code":-4,"msg":"등록되지 않은 인증키 입니다."}`. 활용신청은 키가 아니라
#:   **데이터셋 단위**라 그 셋만 미신청 상태다.
#: - 지역특화거리 표준데이터: 표준 오픈API **403** `SERVICE_KEY_IS_NOT_REGISTERED_ERROR`.
#:   같은 원인(미신청)이 게이트웨이에 따라 401/403으로 다르게 나온다(무자격
#:   프로브로 실측).
#: - 서울 책방: odcloud **404** `{"code":-3,"msg":"등록되지 않은 서비스 입니다."}` —
#:   날조한 데이터셋 번호와 **같은 응답**이고 swagger 네임스페이스도 404다.
#:   포털에 오픈API 탭 자체가 없다. **활용신청으로 되살릴 수 없다.**
#:
#: 2026-09-19 — 서울 책방을 이 목록에서 **뺐다.** 원천을 서울 열린데이터광장
#: OA-21062(`TbSlibBookstoreInfo`)로 옮기고 라이브로 606건을 확인했다. 되살린
#: 것은 시계이고, 되살아난 근거는 원천 교체다 — 활용신청이 아니다.
#:
#: 남은 셋(2026-11-09 기준)은 오너가 포털에서 활용신청을 마치면 이 목록에서 이름을 빼는 것으로
#: 되살아난다.
#:
#: 2026-11-09 — 지역특화거리를 이 목록에서 **뺐다.** 원천을 Open API에서 포털 **공개
#: 파일**(15017322, 서비스키 불필요 — provider ``special_street.iter_file_pages``)로
#: 옮기고 274행을 실측했다. 서울 책방과 같이 되살린 근거는 원천 교체다. schedule은
#: 여전히 STOPPED로 생기고 첫 적재 확인 뒤 켠다.
#:
#: 2026-11-24 — 한 번도 켜지 않았던 schedule 6개를 prod에서 켰다(소유자 결정, 수집 실패 감사
#: 2026-11-23 §4 #11): TourAPI 관광지(daily), 표준 지역특화거리·전통시장, 국가유산 item,
#: concierge YouTube, transport 주유소. 이 목록에 넣을 보류 사유가 없었다 — 앞의 넷은
#: 11-10 수동 적재가 성공했고 켜기만 남은 작업(T-TOURAPI-LOAD·T-MARKET-LOAD)이었다.
#: 그때는 코드 기본 상태를 STOPPED로 두고 운영자가 켠 instigator 행을 정본으로 삼았다.
#:
#: 2026-12-04 — **코드가 정본이다.** prod에서 켠 schedule은 ``schedule_defaults.RUNNING_BY_DEFAULT_
#: SCHEDULES``에 이름을 두어 기본 RUNNING으로 만든다. 목록 밖(새 schedule·첫 적재 확인 전)은 기본
#: STOPPED다. 저장된 instigator 행은 drift이고 n150 회전은 ``reset``으로 코드 기본값에 수렴한다.
DISABLED_FEATURE_LOAD_SCHEDULES: Final[frozenset[str]] = frozenset(
    {
        "feature_place_datagokr_ansan_world_restaurants_monthly_schedule",
        "feature_place_datagokr_gyeonggi_muslim_friendly_restaurants_monthly_schedule",
        "feature_place_datagokr_jeju_local_restaurants_monthly_schedule",
    }
)

DISABLED_FEATURE_LOAD_OPERATION_KEYS: Final[frozenset[str]] = frozenset(
    spec.job_name
    for spec in FEATURE_LOAD_SCHEDULE_SPECS
    if spec.schedule_name in DISABLED_FEATURE_LOAD_SCHEDULES
)
"""자동 적재를 끈 provider의 **operation key**.

``DISABLED_FEATURE_LOAD_SCHEDULES``는 이름이 말하듯 **시계만** 끈다. 그런데
``feature_update_request_queue_sensor``는 schedule과 별개로 기본 RUNNING이다(2026-09-14 당시
prod는 cron이 아니라 이 queue로 돌았다. 2026-11 현재는 운영자가 켠 schedule 49개도 함께 돈다). 그
큐 runner (:class:`~.feature_update_runner.FeatureUpdateAssetRunner`)에는 여기 있는 operation의
spec이 그대로 있고, 실행 전 정책 게이트는 ``provider_refresh_policies``
row가 없으면 ``allow_targeted``로 **fail-open**한다(baseline seed에 row가 0건이다).

즉 "2026-09-09 KMA·AirKorea 자동 적재 중지(사용자 지시)"가 **살아 있는 경로에서는
지켜지지 않고 있었다**(2026-09-14 발견). PinVi cache target refresh 하나가 반경 안
KMA weather feature를 잡으면 격자 순회가 그대로 나갔다. (KMA·AirKorea는 2026-10-01
정의에서 걷어냈다 — ADR-104/105. 이 기제는 남은 data.go.kr 미신청 넷을 위해 유지한다.)

**끄는 것은 시계이지 능력이 아니다** — 그 원칙은 유지한다. 사람이 Dagster UI에서
job을 직접 돌리는 백필은 여전히 된다(그 경로는 이 runner를 지나지 않는다). 여기서
막는 것은 **자동으로 도는 것**뿐이고, 큐는 자동이다.
"""

_FEATURE_LOAD_JOBS_BY_NAME: Final = {job.name: job for job in FEATURE_LOAD_JOBS}
_BASE_SCHEDULE_NAME_BY_JOB: Final = {
    spec.job_name: spec.schedule_name for spec in FEATURE_LOAD_SCHEDULE_SPECS
}

_SCHEDULED_FEATURE_LOAD_SPECS: Final[tuple[FeatureLoadScheduleSpec, ...]] = tuple(
    spec
    for spec in (*FEATURE_LOAD_SCHEDULE_SPECS, *KNPS_DATASET_SCHEDULE_SPECS)
    if spec.schedule_name not in DISABLED_FEATURE_LOAD_SCHEDULES
    # KNPS dataset schedule은 기본 spec을 끄면 함께 꺼진다 — 시계 절반만 남지 않게.
    and _BASE_SCHEDULE_NAME_BY_JOB[spec.job_name] not in DISABLED_FEATURE_LOAD_SCHEDULES
)

_JOB_SCHEDULE_COUNTS: Final = Counter(spec.job_name for spec in _SCHEDULED_FEATURE_LOAD_SPECS)

SHARED_JOB_FEATURE_LOAD_SCHEDULES: Final[frozenset[str]] = frozenset(
    spec.schedule_name
    for spec in _SCHEDULED_FEATURE_LOAD_SPECS
    if _JOB_SCHEDULE_COUNTS[spec.job_name] > 1
)
"""run_config만 바꿔 같은 job을 함께 쓰는 schedule — 공용 합치기(job 이름 단위)에서 뺀다.

KNPS dataset schedule이 그렇다(같은 job, 2분 간격). job 단위로 합치면 앞 dataset run이
대기·실행 중일 때 뒤 dataset tick이 합쳐져 그 달 적재가 빠진다(``schedule_factory`` docstring).
"""

FEATURE_LOAD_SCHEDULES: Final = [
    map_schedule(
        name=spec.schedule_name,
        job=_FEATURE_LOAD_JOBS_BY_NAME[spec.job_name],
        default_cron=spec.cron_schedule,
        coalesce=spec.schedule_name not in SHARED_JOB_FEATURE_LOAD_SCHEDULES,
        run_config=_resolved_run_config(spec),
        tags=_feature_load_schedule_tags(spec),
        description=spec.description,
    )
    for spec in _SCHEDULED_FEATURE_LOAD_SPECS
]
"""Provider별 KST cron schedule 목록.

``DISABLED_FEATURE_LOAD_SCHEDULES``에 있는 이름은 여기 만들어지지 않는다 — 대응 job은
``FEATURE_LOAD_JOBS``에 그대로 남아 수동 실행이 가능하다.
"""
