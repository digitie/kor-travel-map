"""Map의 정기 수집 목록: 일정 이름, 기본 주기, 수집 설명, 화면에서 바꿀 수 있는 범위의 정본.

Dagster 정의(``map_schedule``)와 관리 API가 같은 목록을 읽는다. API에는 Dagster가 없어 여기에 둔다.
형식과 검사는 kor-travel-common ``collection_spec``에 있고 CI가 빠진 일정과 빈 칸을 막는다::

    python -m kortravelcommon.collection_spec kortravelmap.core.dagster_collections:CATALOG

기본 주기는 2026-12-23에 정한 값이다. 근거는 kor-travel-common의
``docs/reports/2026-12-23-collection-schedule.md``에 있다. 호출 한도의 숫자는 적지 않는다.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Final

from kortravelcommon.collection_spec import (
    INTERNAL,
    NOT_REQUIRED,
    TO_CONFIRM,
    CollectionCatalog,
    CollectionSpec,
    EditRule,
    Marker,
    Quota,
    Recommendation,
)

__all__ = ["CATALOG", "DEFAULT_SCHEDULE_CRONS"]

_PORTAL: Final = "https://www.data.go.kr/data/"
_NO_LIMIT_TERMS: Final = "이용허락범위 제한 없음"
_TOUR: Final = "한국관광공사"

#: 키 없이 받는 공개 파일과 기관 화면. 한도가 있는 호출을 쓰지 않아 호출 수가 0이다.
_OPEN: Final = Quota(daily_limit=NOT_REQUIRED)
#: 키마다 하루 한도가 있다. 한도를 아직 앱 설정에 두지 않아 지금보다 자주 돌릴 수 없다.
_KEYED: Final = Quota(daily_limit=TO_CONFIRM)

_ANY: Final = frozenset({"interval", "time", "switch"})
_DAY: Final = timedelta(days=1)


def _edit(shortest: int, longest: int, quota: Quota) -> EditRule:
    """간격(일), 시각, 켜고 끄기를 모두 바꿀 수 있는 수집."""
    return EditRule(
        editable=_ANY,
        min_interval=shortest * _DAY,
        max_interval=longest * _DAY,
        calls_per_run=0 if quota is _OPEN else None,
    )


def _collection(
    schedule: str,
    label: str,
    cron: str,
    reason: str,
    *,
    provides: str,
    source: str,
    docs: str | Marker,
    kind: str = "place",
    update: str | Marker = TO_CONFIRM,
    terms: str | Marker = TO_CONFIRM,
    quota: Quota = _OPEN,
    apply: str | Marker | None = None,
    days: tuple[int, int] = (7, 93),
    locked: str | None = None,
) -> CollectionSpec:
    if apply is None:
        apply = NOT_REQUIRED if quota is _OPEN else docs
    return CollectionSpec(
        schedule=schedule,
        label=label,
        kind=kind,
        provides=provides,
        source=source,
        source_update=update,
        terms=terms,
        quota=quota,
        apply_url=apply,
        docs_url=docs,
        recommended=Recommendation(cron=cron, reason=reason),
        edit=EditRule(locked_reason=locked) if locked else _edit(*days, quota),
    )


def _internal(
    schedule: str, label: str, cron: str, reason: str, *, provides: str
) -> CollectionSpec:
    return CollectionSpec(
        schedule=schedule,
        label=label,
        kind=INTERNAL,
        provides=provides,
        recommended=Recommendation(cron=cron, reason=reason),
        edit=EditRule(locked_reason="운영 작업"),
    )


_SPECS: Final = (
    _collection(
        "feature_event_visitkorea_festivals_daily_schedule",
        "축제·공연·행사",
        "35 4 * * *",
        "행사는 시기가 지나면 쓸모가 없어 매일 받는다.",
        kind="event",
        provides="축제와 공연, 행사의 이름, 기간, 장소",
        source=_TOUR,
        update="실시간",
        terms=_NO_LIMIT_TERMS,
        quota=_KEYED,
        docs=_PORTAL + "15101578/openapi.do",
        days=(1, 7),
    ),
    _collection(
        "feature_event_krheritage_events_monthly_schedule",
        "국가유산 행사",
        "5 4 * * 3",
        "한 달에 한 번이면 새 행사가 한 달까지 늦는다. 한 번에 몇 분이면 끝난다.",
        kind="event",
        provides="국가유산 행사의 이름, 기간, 장소",
        source="국가유산청",
        docs=TO_CONFIRM,
        days=(1, 31),
    ),
    _collection(
        "feature_place_visitkorea_tourist_attractions_daily_schedule",
        "관광지·문화시설·레포츠",
        "45 4 * * *",
        "목록이 매일 바뀌고 상세 정보는 하루 몫만큼 나눠 채운다.",
        provides="관광지, 문화시설, 레포츠 시설의 위치와 방문 안내",
        source=_TOUR,
        update="실시간",
        terms=_NO_LIMIT_TERMS,
        quota=_KEYED,
        docs=_PORTAL + "15101578/openapi.do",
        days=(1, 7),
    ),
    _collection(
        "feature_place_krheritage_items_monthly_schedule",
        "국가유산",
        "25 2 7 * *",
        "오래 걸려 월초의 다른 수집과 떨어뜨린다.",
        provides="국가유산의 위치, 구역, 설명",
        source="국가유산청",
        docs=TO_CONFIRM,
        days=(28, 93),
    ),
    _collection(
        "feature_place_mois_licenses_monthly_schedule",
        "인허가 업소",
        "20 10 18 * *",
        "여러 번 이어서 받아 월초의 다른 수집을 막지 않는 날에 시작한다.",
        provides="음식점과 숙박업소 등 인허가를 받은 업소의 위치와 영업 상태",
        source="행정안전부",
        update="수시",
        terms=_NO_LIMIT_TERMS,
        docs=_PORTAL + "15045016/fileData.do",
        locked="여러 번 이어서 받는 일정",
    ),
    _collection(
        "mois_localdata_source_sync_weekly_schedule",
        "인허가 원본 받기",
        "10 22 * * 0",
        "월요일 새벽 수집과 월초 묶음을 피한다.",
        kind="reference",
        provides="인허가 업소 원본 파일",
        source="행정안전부",
        update="수시",
        terms=_NO_LIMIT_TERMS,
        docs=_PORTAL + "15045016/fileData.do",
        locked="인허가 업소 수집이 쓰는 원본",
    ),
    _collection(
        "feature_place_mcst_culture_monthly_schedule",
        "문화시설 파일",
        "25 2 8 * *",
        "매일 04:35와 04:45에 도는 수집을 막지 않는 시각에 시작한다.",
        provides="독립서점, 카페 서점, 중고서점, 아동서점, 골프장 등의 위치",
        source="문화체육관광부",
        update="자료마다 다름",
        docs=_PORTAL + "15138901/openapi.do",
        days=(28, 93),
    ),
    _collection(
        "feature_place_standard_museums_monthly_schedule",
        "박물관·미술관",
        "10 3 4 * *",
        "전국 자료가 매월 초에 합쳐진다.",
        provides="박물관과 미술관의 위치, 관람 시간, 관람료",
        source="전국 지방자치단체",
        update="연간",
        docs=_PORTAL + "15017323/standard.do",
    ),
    _collection(
        "feature_place_standard_tourist_attractions_monthly_schedule",
        "지정 관광지",
        "25 3 4 * *",
        "전국 자료가 매월 초에 합쳐진다. 박물관 수집 뒤에 시작한다.",
        provides="지방자치단체가 지정한 관광지의 위치와 시설",
        source="전국 지방자치단체",
        update="연간",
        docs=_PORTAL + "15021141/standard.do",
    ),
    _collection(
        "feature_place_standard_traditional_markets_monthly_schedule",
        "전통시장",
        "10 3 5 * *",
        "전국 자료가 매월 초에 합쳐진다.",
        provides="전통시장의 위치, 장날, 편의시설",
        source="전국 지방자치단체",
        update="연간",
        docs=_PORTAL + "15012894/standard.do",
    ),
    _collection(
        "feature_place_standard_parking_lots_monthly_schedule",
        "공영주차장",
        "10 3 6 * *",
        "전국 표준데이터 가운데 가장 오래 걸려 다른 날에 받는다.",
        provides="주차장의 위치, 운영 시간, 요금",
        source="전국 지방자치단체",
        update="반기",
        docs=_PORTAL + "15012896/standard.do",
    ),
    _collection(
        "feature_place_standard_special_streets_monthly_schedule",
        "지역특화거리",
        "10 3 9 * *",
        "주차장 수집 뒤에서 기다리지 않는 날에 받는다.",
        provides="음식거리와 특화거리의 위치와 설명",
        source="전국 지방자치단체",
        update="연간",
        docs=_PORTAL + "15017322/standard.do",
    ),
    _collection(
        "feature_place_standard_city_parks_monthly_schedule",
        "도시공원",
        "10 3 14 * *",
        "전국 자료가 매월 초에 합쳐진다. 05:45부터 07:00까지를 피한다.",
        provides="도시공원의 위치와 시설",
        source="전국 지방자치단체",
        update="연간",
        terms=_NO_LIMIT_TERMS,
        docs=_PORTAL + "15012890/standard.do",
    ),
    _collection(
        "feature_place_standard_rural_experience_villages_monthly_schedule",
        "농촌체험마을",
        "30 3 14 * *",
        "반기 갱신을 한 달 안에 받는다. 05:45부터 07:00까지를 피한다.",
        provides="농어촌 체험휴양마을의 위치와 체험 내용",
        source="전국 지방자치단체",
        update="반기",
        terms=_NO_LIMIT_TERMS,
        docs=_PORTAL + "15013113/standard.do",
    ),
    _collection(
        "feature_place_datagokr_seoul_bookstores_monthly_schedule",
        "서울 책방",
        "20 3 9 * *",
        "주차장 수집 뒤에서 기다리지 않는 날에 받는다.",
        provides="서울 책방의 위치와 운영 시간",
        source="서울도서관",
        update="반기",
        terms=_NO_LIMIT_TERMS,
        quota=_KEYED,
        docs="https://data.seoul.go.kr/dataList/OA-21062/S/1/datasetView.do",
    ),
    _collection(
        "feature_place_datagokr_river_museums_monthly_schedule",
        "강문화관",
        "15 3 12 * *",
        "금방 끝나고 혼자 도는 날이다.",
        provides="강문화관의 위치와 이용 안내",
        source="한국수자원공사",
        update="수시",
        terms=_NO_LIMIT_TERMS,
        docs=_PORTAL + "15006197/fileData.do",
    ),
    _collection(
        "feature_place_datagokr_visiting_breweries_monthly_schedule",
        "찾아가는 양조장",
        "15 3 13 * *",
        "비어 있는 날이다.",
        provides="찾아가는 양조장의 위치와 체험 안내",
        source="한국농수산식품유통공사",
        update="연간",
        terms=_NO_LIMIT_TERMS,
        docs=_PORTAL + "15048756/fileData.do",
    ),
    _collection(
        "feature_place_khoa_beaches_monthly_schedule",
        "해수욕장",
        "30 3 9 * *",
        "주차장 수집 뒤에서 기다리지 않는 날에 받는다.",
        provides="해수욕장의 위치, 길이, 이용 안내",
        source="해양수산부",
        update="실시간",
        terms=_NO_LIMIT_TERMS,
        quota=_KEYED,
        docs=_PORTAL + "15058519/openapi.do",
    ),
    _collection(
        "feature_place_knps_points_cultural_resources_monthly_schedule",
        "국립공원 문화자원",
        "49 3 3 * *",
        "3분 안에 끝나고 겹치는 수집이 적다.",
        provides="국립공원 안 문화자원의 위치",
        source="국립공원공단",
        update="수시",
        terms=_NO_LIMIT_TERMS,
        docs=_PORTAL + "15003443/fileData.do",
    ),
    _collection(
        "feature_place_kor_travel_concierge_youtube_monthly_schedule",
        "영상에서 찾은 장소",
        "40 3 3 * *",
        "5분이면 끝나고 겹치는 수집이 적다.",
        provides="여행 영상에서 찾은 장소",
        source="kor-travel-concierge",
        update="수시",
        docs="https://github.com/digitie/kor-travel-concierge",
    ),
    _collection(
        "feature_place_tourapi_gocamping_weekly_schedule",
        "캠핑장",
        "15 5 * * 1",
        "목록이 천천히 바뀐다. 월요일 새벽에 비는 시간이다.",
        provides="캠핑장의 위치와 시설",
        source=_TOUR,
        update="실시간",
        terms=_NO_LIMIT_TERMS,
        quota=_KEYED,
        docs=_PORTAL + "15101933/openapi.do",
        days=(1, 31),
    ),
    _collection(
        "feature_route_tourapi_durunubi_courses_monthly_schedule",
        "두루누비 걷기·자전거 길",
        "10 3 19 * *",
        "원천이 드물게 바뀐다. 매일 04:20부터 07:00까지 도는 작업과 월초 묶음을 피한다.",
        provides="걷기길과 자전거길의 경로와 안내",
        source=_TOUR,
        update="실시간",
        terms=_NO_LIMIT_TERMS,
        quota=_KEYED,
        docs=_PORTAL + "15101974/openapi.do",
    ),
    _collection(
        "tourapi_photo_gallery_images_weekly_schedule",
        "관광사진",
        "10 3 * * 2",
        "05:45부터 07:00까지를 피한다.",
        provides="장소에 붙일 관광사진",
        source=_TOUR,
        update="실시간",
        terms="공공누리 제1유형(출처 표시)",
        quota=_KEYED,
        docs=_PORTAL + "15101914/openapi.do",
        days=(1, 31),
    ),
    _collection(
        "place_wikipedia_supplements_monthly_schedule",
        "위키백과 안내",
        "10 3 20 * *",
        "주차장 수집과 겹치지 않는 날이다.",
        provides="장소에 붙일 위키백과 요약",
        source="위키백과",
        update="수시",
        terms="CC BY-SA(출처 표시, 같은 조건으로 공유)",
        docs="https://www.mediawiki.org/wiki/API:Main_page",
        days=(28, 93),
    ),
    _internal(
        "consistency_dedup_refresh_daily_schedule",
        "중복 후보와 정합성 점검",
        "45 5 * * *",
        "새벽 수집이 끝난 뒤에 점검한다.",
        provides="중복 후보와 정합성 보고서를 갱신하고 보존 기간이 지난 기록을 지운다.",
    ),
    _internal(
        "manual_provider_dedup_detection_daily_schedule",
        "직접 만든 장소의 중복 확인",
        "20 4 * * *",
        "매일 새벽 수집을 시작하기 전에 확인한다.",
        provides="직접 만든 장소와 수집한 장소의 중복 후보를 찾는다.",
    ),
    _internal(
        "cache_target_snapshot_gc_hourly_schedule",
        "캐시 기록 정리",
        "15 * * * *",
        "매시 조금씩 지워 쌓이지 않게 한다.",
        provides="기한이 지난 캐시 기록과 운영 이벤트를 지운다.",
    ),
    _internal(
        "managed_file_scan_six_hourly_schedule",
        "파일 목록 확인",
        "0 */6 * * *",
        "하루 네 번이면 바뀐 파일을 찾기에 충분하다.",
        provides="저장한 파일이 목록과 맞는지 확인한다.",
    ),
)

DEFAULT_SCHEDULE_CRONS: Final[dict[str, str]] = {
    spec.schedule: str(spec.recommended.cron) for spec in _SPECS
}
"""일정 이름과 코드의 기본 cron. 추천한 주기를 그대로 기본값으로 쓴다."""

CATALOG: Final = CollectionCatalog(
    specs=_SPECS,
    schedules=DEFAULT_SCHEDULE_CRONS,
    to_confirm=frozenset(
        (schedule, name)
        for name, schedules in {
            "docs_url": (
                "feature_event_krheritage_events_monthly_schedule",
                "feature_place_krheritage_items_monthly_schedule",
            ),
            "source_update": (
                "feature_event_krheritage_events_monthly_schedule",
                "feature_place_krheritage_items_monthly_schedule",
            ),
            "terms": (
                "feature_event_krheritage_events_monthly_schedule",
                "feature_place_kor_travel_concierge_youtube_monthly_schedule",
                "feature_place_krheritage_items_monthly_schedule",
                "feature_place_mcst_culture_monthly_schedule",
                "feature_place_standard_museums_monthly_schedule",
                "feature_place_standard_parking_lots_monthly_schedule",
                "feature_place_standard_special_streets_monthly_schedule",
                "feature_place_standard_tourist_attractions_monthly_schedule",
                "feature_place_standard_traditional_markets_monthly_schedule",
            ),
            "quota": (
                "feature_event_visitkorea_festivals_daily_schedule",
                "feature_place_datagokr_seoul_bookstores_monthly_schedule",
                "feature_place_khoa_beaches_monthly_schedule",
                "feature_place_tourapi_gocamping_weekly_schedule",
                "feature_place_visitkorea_tourist_attractions_daily_schedule",
                "feature_route_tourapi_durunubi_courses_monthly_schedule",
                "tourapi_photo_gallery_images_weekly_schedule",
            ),
        }.items()
        for schedule in schedules
    ),
)
"""수집 화면과 CI가 읽는 묶음."""
