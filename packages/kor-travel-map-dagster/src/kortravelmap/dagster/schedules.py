"""Provider Feature 적재 Dagster schedule 정의."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from kortravelcommon.dagster import RecoveryPolicy
from kortravelcommon.dagster_jobs import JobFactory
from kortravelmap.providers.datagokr_file_data import DATAGOKR_FILEDATA_DATASETS

from dagster import (
    MAX_RUNTIME_SECONDS_TAG,
    AssetsDefinition,
)

from .assets import (
    feature_event_krheritage_events,
    feature_event_visitkorea_festivals,
    feature_place_datagokr_file_data,
    feature_place_datagokr_river_museums,
    feature_place_datagokr_visiting_breweries,
    feature_place_khoa_beaches,
    feature_place_knps_points,
    feature_place_kor_travel_concierge_youtube,
    feature_place_krheritage_items,
    feature_place_mois_licenses,
    feature_place_standard_city_parks,
    feature_place_standard_museums,
    feature_place_standard_parking_lots,
    feature_place_standard_rural_experience_villages,
    feature_place_standard_special_streets,
    feature_place_standard_tourist_attractions,
    feature_place_standard_traditional_markets,
    feature_place_tourapi_gocamping,
    feature_place_visitkorea_tourist_attractions,
    feature_route_tourapi_durunubi_courses,
)
from .feature_operation_tracking import (
    EXECUTION_SCOPES_TAG,
    DeclaredExecutionScope,
    encode_execution_scopes,
)
from .heritage_extended import feature_place_krheritage_extended_heritages
from .mcst_features import feature_place_mcst_culture
from .run_priority import run_priority_tags
from .schedule_factory import KST_TIMEZONE, map_schedule
from .tourism_places import (
    feature_event_mcst_culture_events,
    feature_place_mois_public_restrooms,
    feature_place_standard_hot_springs,
    feature_place_standard_local_heritages,
    feature_place_standard_tourist_information_centers,
)

if TYPE_CHECKING:
    from dagster._core.definitions.unresolved_asset_job_definition import (
        UnresolvedAssetJobDefinition,
    )


@dataclass(frozen=True)
class FeatureLoadScheduleSpec:
    """Feature load asset 1개에 대응하는 provider schedule spec."""

    asset: AssetsDefinition
    job_name: str
    schedule_name: str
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


def _datagokr_file_data_schedule_specs() -> tuple[FeatureLoadScheduleSpec, ...]:
    return tuple(
        FeatureLoadScheduleSpec(
            asset=feature_place_datagokr_file_data,
            job_name=f"feature_place_{dataset_key}_job",
            schedule_name=f"feature_place_{dataset_key}_monthly_schedule",
            description=(
                f"data.go.kr curated fileData {dataset.label} place Feature 월 1회 적재."
            ),
            run_config=_datagokr_file_data_run_config(dataset_key),
        )
        for dataset_key, dataset in DATAGOKR_FILEDATA_DATASETS.items()
    )


FEATURE_LOAD_SCHEDULE_SPECS: Final[tuple[FeatureLoadScheduleSpec, ...]] = (
    FeatureLoadScheduleSpec(
        asset=feature_place_krheritage_items,
        job_name="feature_place_krheritage_items_job",
        schedule_name="feature_place_krheritage_items_monthly_schedule",
        description="국가유산 item place/area Feature 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_krheritage_extended_heritages,
        job_name="feature_place_krheritage_extended_heritages_job",
        schedule_name="feature_place_krheritage_extended_heritages_monthly_schedule",
        description="민속·등록·시도 지정 국가유산 월 1회 적재. 종목마다 저장하고 이어받는다.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_event_krheritage_events,
        job_name="feature_event_krheritage_events_job",
        schedule_name="feature_event_krheritage_events_monthly_schedule",
        description="국가유산 행사 event Feature 주 1회(수) 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_mois_licenses,
        job_name="feature_place_mois_licenses_job",
        schedule_name="feature_place_mois_licenses_monthly_schedule",
        description=(
            "MOIS 인허가 place Feature 월 1회 재개형 적재 시작(ADR-108). run 하나는 시간 "
            "상한까지만 가고, 나머지는 feature_place_mois_licenses_continuation_sensor가 잇는다."
        ),
        # 이어 달리기 run이 도는 중에 월간 tick이 오면 겹쳐 띄우지 않는다(공용 합치기 —
        # ``schedule_factory``) — 재개형이라 겹쳐도 틀리지는 않지만 GEO_HEAVY pool 뒤에 같은
        # 일을 하나 더 줄 세울 뿐이다.
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_knps_points,
        job_name="feature_place_knps_points_job",
        # 이름은 국립공원 자료를 여럿 싣던 때의 것이다. Dagster에 저장된 상태와 바꾼 주기가
        # 이름에 묶여 있어, 바꾸면 켜 둔 수집이 조용히 멈춘다.
        schedule_name="feature_place_knps_points_cultural_resources_monthly_schedule",
        description="국립공원 문화자원 place Feature 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_datagokr_river_museums,
        job_name="feature_place_datagokr_river_museums_job",
        schedule_name="feature_place_datagokr_river_museums_monthly_schedule",
        description="강문화관 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_datagokr_visiting_breweries,
        job_name="feature_place_datagokr_visiting_breweries_job",
        schedule_name="feature_place_datagokr_visiting_breweries_monthly_schedule",
        description="찾아가는 양조장 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_route_tourapi_durunubi_courses,
        job_name="feature_route_tourapi_durunubi_courses_job",
        schedule_name="feature_route_tourapi_durunubi_courses_monthly_schedule",
        # GPX 175파일(파일당 60초 상한, 동시 2)이 길게 늘어져도 pool을 반나절 쥐지 않게 run 상한
        # 1시간(ADR-130).
        hard_runtime_seconds=3_600,
        description="두루누비 걷기·자전거 코스 route Feature 월 1회 적재(ADR-130).",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_standard_museums,
        job_name="feature_place_standard_museums_job",
        schedule_name="feature_place_standard_museums_monthly_schedule",
        description="전국박물관미술관표준데이터 place Feature 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_standard_tourist_attractions,
        job_name="feature_place_standard_tourist_attractions_job",
        schedule_name="feature_place_standard_tourist_attractions_monthly_schedule",
        description="전국관광지표준데이터 place Feature 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_standard_parking_lots,
        job_name="feature_place_standard_parking_lots_job",
        schedule_name="feature_place_standard_parking_lots_monthly_schedule",
        description="전국주차장표준데이터 place Feature 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_standard_special_streets,
        job_name="feature_place_standard_special_streets_job",
        schedule_name="feature_place_standard_special_streets_monthly_schedule",
        description="전국지역특화거리표준데이터 place anchor Feature 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_standard_traditional_markets,
        job_name="feature_place_standard_traditional_markets_job",
        schedule_name="feature_place_standard_traditional_markets_monthly_schedule",
        description="전국전통시장표준데이터 place Feature 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_standard_city_parks,
        job_name="feature_place_standard_city_parks_job",
        schedule_name="feature_place_standard_city_parks_monthly_schedule",
        description="전국도시공원정보표준데이터 공원 place Feature 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_standard_rural_experience_villages,
        job_name="feature_place_standard_rural_experience_villages_job",
        schedule_name="feature_place_standard_rural_experience_villages_monthly_schedule",
        description="전국농어촌체험휴양마을표준데이터 체험마을 place Feature 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_visitkorea_tourist_attractions,
        job_name="feature_place_visitkorea_tourist_attractions_job",
        schedule_name="feature_place_visitkorea_tourist_attractions_daily_schedule",
        # 목록은 매일 바뀌고(수정·신규), 상세는 `detailCommon2` run 예산 850건과
        # 상세 op(소개·이미지·무장애)별 하루 900건씩 채운다(#1459·ADR-126,
        # KST 날짜 장부로 건별 예약).
        description="TourAPI 관광지·문화시설·레포츠(12·14·28) place Feature 매일 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_tourapi_gocamping,
        job_name="feature_place_tourapi_gocamping_job",
        schedule_name="feature_place_tourapi_gocamping_weekly_schedule",
        description="TourAPI 고캠핑 캠핑장 place Feature 주 1회 적재(ADR-130).",
    ),
    *_datagokr_file_data_schedule_specs(),
    FeatureLoadScheduleSpec(
        asset=feature_place_khoa_beaches,
        job_name="feature_place_khoa_beaches_job",
        schedule_name="feature_place_khoa_beaches_monthly_schedule",
        description="해양수산부 해수욕장정보 place Feature 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_kor_travel_concierge_youtube,
        job_name="feature_place_kor_travel_concierge_youtube_job",
        schedule_name="feature_place_kor_travel_concierge_youtube_monthly_schedule",
        description="kor-travel-concierge YouTube 장소 후보 place Feature 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_event_visitkorea_festivals,
        job_name="feature_event_visitkorea_festivals_job",
        schedule_name="feature_event_visitkorea_festivals_daily_schedule",
        # 유일한 축제 원천(2026-11-10). 축제는 시기에 민감해 매일 받는다. 같은 ``detailCommon2``
        # 한도는 run 예산(관광지 850 + 축제 50)과 하루 900 장부가 지킨다 — 실행 순서와는 무관하다.
        description="TourAPI 축제·공연·행사(15) event Feature 매일 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_standard_tourist_information_centers,
        job_name="feature_place_standard_tourist_information_centers_job",
        schedule_name="feature_place_standard_tourist_information_centers_monthly_schedule",
        description="전국관광안내소표준데이터 place Feature 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_standard_hot_springs,
        job_name="feature_place_standard_hot_springs_job",
        schedule_name="feature_place_standard_hot_springs_monthly_schedule",
        description="전국온천표준데이터 place Feature 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_standard_local_heritages,
        job_name="feature_place_standard_local_heritages_job",
        schedule_name="feature_place_standard_local_heritages_monthly_schedule",
        description="전국향토문화유적표준데이터 place Feature 월 1회 적재.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_place_mois_public_restrooms,
        job_name="feature_place_mois_public_restrooms_job",
        schedule_name="feature_place_mois_public_restrooms_monthly_schedule",
        description="공중화장실정보 place Feature 월 1회 적재. 시간이 모자라면 다음 실행이 잇는다.",
    ),
    FeatureLoadScheduleSpec(
        asset=feature_event_mcst_culture_events,
        job_name="feature_event_mcst_culture_events_job",
        schedule_name="feature_event_mcst_culture_events_weekly_schedule",
        description="한눈에보는문화정보 공연·전시 event Feature 주 1회 적재(활용신청 뒤 켠다).",
    ),
    # MCST 파일데이터 (T-220 재배선, #395) — 저빈도 시설 데이터, 월 1회.
    FeatureLoadScheduleSpec(
        asset=feature_place_mcst_culture,
        job_name="feature_place_mcst_culture_job",
        schedule_name="feature_place_mcst_culture_monthly_schedule",
        description="MCST 파일데이터 CSV 등록 dataset place Feature 월 1회 적재(slug별 분리 적재).",
    ),
)
"""현재 구현된 Feature provider asset의 기본 schedule 사양(job 1개당 1개)."""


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

FEATURE_LOAD_SCHEDULES: Final = [
    map_schedule(
        name=spec.schedule_name,
        job=_FEATURE_LOAD_JOBS_BY_NAME[spec.job_name],
        run_config=_resolved_run_config(spec),
        tags=_feature_load_schedule_tags(spec),
        description=spec.description,
    )
    for spec in FEATURE_LOAD_SCHEDULE_SPECS
    if spec.schedule_name not in DISABLED_FEATURE_LOAD_SCHEDULES
]
"""Provider별 KST cron schedule 목록.

``DISABLED_FEATURE_LOAD_SCHEDULES``에 있는 이름은 여기 만들어지지 않는다 — 대응 job은
``FEATURE_LOAD_JOBS``에 그대로 남아 수동 실행이 가능하다.
"""
