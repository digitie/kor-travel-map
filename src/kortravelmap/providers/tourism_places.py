"""관광안내소·온천·향토문화유산·공중화장실 파일 → place ``FeatureBundle``.

원천 행은 라이브러리가 준 열 이름 그대로의 ``Mapping``이다. 행마다 읽는 법(``read``)만 다르고
고르기(:func:`select_tourism_place_rows`)와 조립은 같다.

- 소유자·대표자 이름은 읽지도 저장하지도 않는다. 향토문화유산의 ``OWNER_NM``과 관리기관(개인 이름이
  섞여 있다), 민간 화장실의 관리기관·전화는 원본 사본에서도 뺀다.
- 향토문화유산은 찾아갈 수 있는 것만 싣는다. 무형유산과 옮길 수 있는 유물은 빼고, 나라와 시도가
  지정한 것은 국가유산청 자료가 이미 싣고 있어 뺀다. 남은 겹침은 중복 검토가 본다.
- 공중화장실은 원천에 좌표가 없어 주소로 찾는다. 못 찾은 곳은 좌표 없이 두어 지도에 나오지 않는다.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Container, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Final

from kortravelmap.category import PlaceCategoryCode
from kortravelmap.core.curation_address import parse_address_hint
from kortravelmap.core.ids import make_payload_hash
from kortravelmap.core.place_supplement import WIDE_SITE_RADIUS_M, region_of
from kortravelmap.core.theme_attach import haversine_m, normalize_place_name
from kortravelmap.dto import FeatureBundle
from kortravelmap.geocoding import AddressGeocoder, AddressResolver, ReverseGeocoder
from kortravelmap.providers.standard_data import (
    SHARED_COORDINATE_MIN_ROWS,
    SHARED_COORDINATE_PRECISION_DIGITS,
    STANDARD_DATA_PROVIDER_NAME,
    StandardRowSelection,
    _coordinate_or_none,
    _homepage_urls,
    _standard_place_to_bundle,
    standard_test_row_reason,
)

__all__ = [
    "TOURISM_PLACE_DATASETS",
    "DesignatedHeritages",
    "TourismPlaceDataset",
    "TourismPlaceRow",
    "select_tourism_place_rows",
    "tourism_places_to_bundles",
]

_SPACES: Final = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class TourismPlaceRow:
    """원천 한 행에서 읽은 장소."""

    name: str
    road: str | None
    legal: str | None
    info: Mapping[str, Any]
    raw: Mapping[str, Any]
    natural_key: str | None = None
    longitude: float | None = None
    latitude: float | None = None
    phone: str | None = None
    homepage: str | None = None
    coord_precision_digits: int | None = None


@dataclass(frozen=True, slots=True)
class TourismPlaceDataset:
    """자료 하나의 식별과 표시."""

    dataset_key: str
    provider: str
    place_kind: str
    category: str
    icon: str
    color: str
    label: str
    read: Callable[[Mapping[str, Any]], TourismPlaceRow | str] = field(repr=False)
    """한 행을 읽는다. 싣지 않을 행이면 그 까닭을 돌려준다."""
    institution_field: str = "INSTT_CODE"
    """제공기관 열. 한 기관의 행이 통째로 빠진 파일이면 은퇴하지 않고 멈춘다."""
    has_coordinates: bool = True


def _text(value: object) -> str | None:
    text = _SPACES.sub(" ", str(value or "")).strip()
    return text or None


def _number(value: object) -> float | None:
    try:
        number = Decimal(str(value or "").strip())
    except InvalidOperation:
        return None
    return float(number) if number.is_finite() else None


def _count(row: Mapping[str, Any], *names: str) -> int:
    return sum(int(text) for name in names if (text := str(row.get(name) or "").strip()).isdigit())


def _phone(value: object) -> str | None:
    """대표 전화만 남긴다. 휴대전화와 자리만 채운 번호는 버린다."""
    digits = re.sub(r"\D", "", str(value or ""))
    if digits.startswith("01") or not digits.strip("0"):
        return None
    return _text(value)


def _without_mobile(row: Mapping[str, Any], *names: str) -> Mapping[str, Any]:
    """저장할 원문에서 휴대전화 번호를 지운다."""
    return {
        key: "" if key in names and _phone(value) is None else value for key, value in row.items()
    }


def _info(**values: Any) -> dict[str, Any]:
    return {key: value for key, value in values.items() if value not in (None, "", [], {})}


def _hours(row: Mapping[str, Any], season: str) -> str | None:
    opens = _text(row.get(f"{season}_OPER_OPEN_HHMM"))
    closes = _text(row.get(f"{season}_OPER_CLOSE_HHMM"))
    return f"{opens}~{closes}" if opens and closes else None


_GENERIC_CENTER: Final = re.compile(r"(?:종합)?관광(?:종합)?안내(?:소|센터)")


def _information_center(row: Mapping[str, Any]) -> TourismPlaceRow | str:
    name = _text(row.get("TRSMIC_NM"))
    if name is None:
        return "이름 없음"
    if _GENERIC_CENTER.fullmatch(name.replace(" ", "")):
        # 이름이 "관광안내소"뿐이면 지도에서 어디 것인지 알 수 없다.
        name = f"{_text(row.get('SIGNGU_NM')) or ''} {name}".strip()
    languages = [
        label
        for column, label in (
            ("ENG_GUIDANCE_YN", "영어"),
            ("JP_GUIDANCE_YN", "일본어"),
            ("CH_GUIDANCE_YN", "중국어"),
        )
        if str(row.get(column) or "").strip().upper() == "Y"
    ]
    other = _text(row.get("GUIDANCE_FGGG"))
    return TourismPlaceRow(
        name=name,
        road=_text(row.get("RDNMADR")),
        legal=_text(row.get("LNMADR")),
        longitude=_number(row.get("LONGITUDE")),
        latitude=_number(row.get("LATITUDE")),
        phone=_phone(row.get("GUIDANCE_PHONE_NUMBER")),
        homepage=_text(row.get("HOMEPAGE_URL")),
        info=_info(
            dataset_id="15013112",
            location=_text(row.get("TRSMIC_LC")),
            introduction=_text(row.get("TRSMIC_INTRCN")),
            services=_text(row.get("ADI_SVC_INFO")),
            languages=[*languages, *([other] if other else [])],
            closed_days=_text(row.get("RSTDE")),
            summer_hours=_hours(row, "SUMMER"),
            winter_hours=_hours(row, "WINTER"),
            operator=_text(row.get("OPER_INSTITUTION_NM")),
            provided_by=_text(row.get("INSTT_NM")),
            reference_date=_text(row.get("REFERENCE_DATE")),
        ),
        raw=_without_mobile(row, "GUIDANCE_PHONE_NUMBER"),
    )


_HOT_SPRING_ZONE: Final = re.compile(r"(?:보호|온천)?(?:구역|지구)|해제")


def _hot_spring(row: Mapping[str, Any]) -> TourismPlaceRow | str:
    name = _text(row.get("HTSP_NM"))
    if name is None:
        return "이름 없음"
    if _HOT_SPRING_ZONE.search(name):
        # 온천법의 보호지구·보호구역은 땅의 범위다. 찾아가는 시설이 아니다.
        return "시설이 아니라 보호지구·보호구역"
    return TourismPlaceRow(
        name=name,
        road=_text(row.get("LCTN_ROAD_NM_ADDR")),
        legal=_text(row.get("LCTN_LOTNO_ADDR")),
        longitude=_number(row.get("LOT")),
        latitude=_number(row.get("LAT")),
        phone=_phone(row.get("MNG_INST_TELNO")),
        info=_info(
            dataset_id="15155686",
            water_quality=_text(row.get("HTSP_QLTY")),
            ingredients=_text(row.get("HTSP_IGRD_NM")),
            temperature_celsius=_text(row.get("HTSP_TP")),
            designated_year=_text(row.get("DSGN_YR")),
            provided_by=_text(row.get("INSTT_NM")),
            reference_date=_text(row.get("DATA_CRTR_YMD")),
        ),
        raw=_without_mobile(row, "MNG_INST_TELNO"),
    )


_INTANGIBLE: Final = re.compile(r"무형|음악|무용|농악|공연|공예기술|의례의식")
_MOVABLE: Final = re.compile(
    r"동산|고문서|문서|서적|전적|기록|회화|불화|탱화|초상화|영정|목판|서각|병장기|공예|생활|"
    r"도자|토기|복식|의복|현판|서예|활자본|분재기|일기|서화|화첩|언해|서첩|유품"
)
# 종류가 "유물"이어도 태봉·불두처럼 자리에 있는 것이 있어 이름으로 가른다.
# "석탑 및 유물 일괄"은 남긴다.
_MOVABLE_NAME: Final = re.compile(
    r"(?:일기|화첩|서첩|분재기|유품|(?<!및)(?<!및\s)유물(?:\s?일괄)?)$"
)
_DESIGNATED: Final = re.compile(
    r"국보|보물|사적(?!지)|명승|천연기념물|^국가|국가(?:지정|등록|민속|무형)|도지정|시도(?:유형|기념|민속)|"
    r"등록문화|문화재자료|문화유산자료|지방(?:유형문화재|기념물)|"
    r"(?:도|광역시|서울시|특별시)(?:지정)?(?:유형|기념물|민속)"
)
_HERITAGE_PRIVATE: Final = ("OWNER_NM", "INSTITUTION_NM", "PHONE_NUMBER", "PIC_INFO")


def _local_heritage(row: Mapping[str, Any]) -> TourismPlaceRow | str:
    name = _text(row.get("RELICS_NM"))
    if name is None:
        return "이름 없음"
    kind = _text(row.get("RELICS_KND")) or ""
    section = _text(row.get("RELICS_SE")) or ""
    designation = _text(row.get("APPN_NO"))
    if _INTANGIBLE.search(f"{kind} {section}"):
        return "무형유산"
    if _MOVABLE.search(section) or _MOVABLE_NAME.search(name):
        return "옮길 수 있는 유물"
    for value in (designation, section):
        compact = (value or "").replace(" ", "")
        if "향토" not in compact and _DESIGNATED.search(compact):
            return "나라나 시도가 지정"
    return TourismPlaceRow(
        name=name,
        road=_text(row.get("RDNMADR")),
        legal=_text(row.get("LNMADR")),
        longitude=_number(row.get("LONGITUDE")),
        latitude=_number(row.get("LATITUDE")),
        info=_info(
            dataset_id="15021147",
            heritage_kind=kind,
            heritage_section=section,
            designation=designation,
            designated_on=_text(row.get("APPN_DATE")),
            period=_text(row.get("MAKE_PD")),
            scale=_text(row.get("SCALE")),
            introduction=_text(row.get("RELICS_INTRCN")),
            provided_by=_text(row.get("INSTT_NM")),
            reference_date=_text(row.get("REFERENCE_DATE")),
        ),
        raw={key: value for key, value in row.items() if key not in _HERITAGE_PRIVATE},
    )


class DesignatedHeritages:
    """나라나 시도가 지정한 국가유산의 목록. 향토문화유산 파일에 섞인 지정 유산을 가려낸다.

    국가유산청 목록의 것은 국가유산 자료가 이미 싣는다. 지정이 풀린 유산은 넣지 않는다 — 그 뒤에
    향토유산이 되었을 수 있다.
    """

    def __init__(self, summaries: Iterable[Any]) -> None:
        self._links: set[str] = set()
        self._names: dict[str, dict[_Region, list[_Point | None]]] = {}
        self._numbers: dict[tuple[int, _Region], list[str]] = {}
        self.size = 0
        for item in summaries:
            region = _region(_text(item.region), _text(item.sigungu))
            name = _text(item.name_ko) or ""
            self.size += 1
            if link := (getattr(item, "model_extra", None) or {}).get("ccbaCpno"):
                self._links.add(str(link))
            if region is None or not name:
                continue
            point = _point(getattr(item, "longitude", None), getattr(item, "latitude", None))
            bare = name.partition(" ")[2]
            for each in filter(None, (name, bare)):
                places = self._names.setdefault(normalize_place_name(each).core, {})
                places.setdefault(region, []).append(point)
            number = int((item.key.ccba_asno or "0")[:6])
            self._numbers.setdefault((number, region), []).extend(
                filter(None, (_letters(name), _letters(bare)))
            )

    def __contains__(self, row: object) -> bool:
        """포털 연계번호가 목록에 있거나, 시도와 시군구가 같고 이름이나 지정번호가 맞는 행인가.

        여러 시군구에 있는 이름(영모재·추원재)은 한 시군구에서도 겹친다. 그런 이름은 둘 다 좌표가
        있으면 거리도 본다. 하나뿐인 이름은 좌표가 어긋나도 같은 곳이다 — 박물관에 옮긴 유물이나
        산성처럼 기관마다 점이 멀다.
        """
        if not isinstance(row, Mapping):
            return False
        link = re.search(r"ccbaCpno=(\d{13})", str(row.get("PIC_INFO") or ""))
        if link is not None and link[1] in self._links:
            return True
        name = _text(row.get("RELICS_NM")) or ""
        letters = _letters(name)
        here = _point(row.get("LONGITUDE"), row.get("LATITUDE"))
        places = self._names.get(normalize_place_name(name).core, {})
        number = re.search(r"\d+", str(row.get("APPN_NO") or ""))
        for column in ("RDNMADR", "LNMADR", "INSTT_NM"):
            hint = parse_address_hint(_text(row.get(column)) or "")
            region = _region(hint.sido, hint.sigungu) if hint is not None else None
            if region is None:
                continue
            if any(len(places) == 1 or _is_near(here, there) for there in places.get(region, ())):
                return True
            # 번호가 같으면 "은행나무"와 "영월 하송리 은행나무"처럼 한쪽이 다른
            # 쪽을 담기만 해도 같다.
            if number is not None and len(letters) >= 3:
                for other in self._numbers.get((int(number[0]), region), ()):
                    if letters in other or (len(other) >= 3 and other in letters):
                        return True
        return False


_Region = tuple[str, str | None]
_Point = tuple[float, float]


def _region(sido: str | None, sigungu: str | None) -> _Region | None:
    """(시도 계열, 시군구). 고성군·중구처럼 여러 시도에 있는 시군구가 있어 함께 본다."""
    family, root = region_of(sido, sigungu)
    if family is None or (root is None and family != "세종"):
        return None
    return family, root


def _point(longitude: Any, latitude: Any) -> _Point | None:
    """좌표. 비었거나 국내가 아니면 없는 것으로 본다(목록은 모르는 좌표를 0으로 적는다)."""
    lon, lat = _number(longitude), _number(latitude)
    if lon is None or lat is None or _coordinate_or_none(lon, lat) is None:
        return None
    return lon, lat


def _is_near(one: _Point | None, other: _Point | None) -> bool:
    return one is None or other is None or haversine_m(*one, *other) <= WIDE_SITE_RADIUS_M


def _letters(name: str) -> str:
    return re.sub(r"[^가-힣A-Za-z0-9]", "", name)


_RESTROOM_PRIVATE: Final = ("관리기관명", "전화번호")
_RESTROOM_CLOSED_NAME: Final = re.compile(r"폐쇄|철거|공사\s?중(?![가-힣])")
_RESTROOM_CLOSED_NOW: Final = re.compile(
    r"임시\s?(?:폐쇄|휴관|중단)|(?:이용|사용|운영)\s?(?:중단|중지)|폐쇄\s?중|공사\s?(?:중|로)"
)
_RESTROOM_SEASON: Final = re.compile(r"절기|겨울|여름|주말|휴일|요일|야간|\d\s?월")
_RESTROOM_CLOSED: Final = re.compile(r"미개방|폐쇄|미운영|폐지|철거")
_RESTROOM_SCHEDULE: Final = re.compile(
    r"\d|절기|겨울|여름|주말|평일|휴일|휴무|공휴|국경일|요일|야간|"
    r"심야|명절|휴관|휴원|외|단,|단 "
)
"""열고 닫는 때를 적은 글. "동절기 폐쇄", "주말 미개방"은 닫은 곳이 아니다."""


def _is_closed_restroom(name: str, opening: str | None, hours: str | None) -> bool:
    if opening == "미개방" or _RESTROOM_CLOSED_NAME.search(name):
        return True
    if hours is None:
        return False
    if _RESTROOM_CLOSED_NOW.search(hours) and not _RESTROOM_SEASON.search(hours):
        return True
    return bool(_RESTROOM_CLOSED.search(hours)) and not _RESTROOM_SCHEDULE.search(hours)


_RESTROOM_VOLATILE: Final = ("데이터갱신구분", "데이터갱신시점", "최종수정시점")


def _public_restroom(row: Mapping[str, Any]) -> TourismPlaceRow | str:
    name, key = _text(row.get("화장실명")), _text(row.get("관리번호"))
    if name is None or key is None:
        return "이름이나 관리번호 없음"
    kind, opening = _text(row.get("구분명")), _text(row.get("개방시간"))
    hours = _text(row.get("개방시간상세"))
    if kind == "이동화장실":
        return "이동화장실"
    if _is_closed_restroom(name, opening, hours):
        return "열지 않음"
    private = not (_text(row.get("화장실소유구분명")) or "").startswith("공공기관")
    hidden = (*_RESTROOM_VOLATILE, *(_RESTROOM_PRIVATE if private else ()))
    accessible = ("남성용-장애인용대변기수", "남성용-장애인용소변기수", "여성용-장애인용대변기수")
    counts = {
        "male_toilets": _count(row, "남성용-대변기수", "남성용-소변기수"),
        "female_toilets": _count(row, "여성용-대변기수"),
        "accessible_toilets": _count(row, *accessible),
        "child_toilets": _count(
            row, "남성용-어린이용대변기수", "남성용-어린이용소변기수", "여성용-어린이용대변기수"
        ),
    }
    return TourismPlaceRow(
        name=name if "화장실" in name else f"{name} 화장실",
        natural_key=key,
        road=_text(row.get("소재지도로명주소")),
        legal=_text(row.get("소재지지번주소")),
        phone=None if private else _phone(row.get("전화번호")),
        info=_info(
            dataset_id="15155058",
            restroom_kind=kind,
            opening=opening,
            hours=hours,
            # 모두 0이면 변기가 없는 것이 아니라 적지 않은 것이다.
            **(counts if any(counts.values()) else {}),
            diaper_table=row.get("기저귀교환대유무") == "Y",
            diaper_table_location=_text(row.get("기저귀교환대장소")),
            emergency_bell=row.get("비상벨설치여부") == "Y",
            entrance_cctv=row.get("화장실입구CCTV설치유무") == "Y",
            reference_date=_text(row.get("데이터기준일자")),
        ),
        raw={name: value for name, value in row.items() if name not in hidden},
    )


_DATASETS: Final = (
    TourismPlaceDataset(
        dataset_key="datagokr_tourist_information_centers",
        provider=STANDARD_DATA_PROVIDER_NAME,
        place_kind="tourist_information_center",
        category=PlaceCategoryCode.TOURISM_INFORMATION_CENTER_PUBLIC.value,
        icon="information",
        color="P-02",
        label="전국관광안내소표준데이터",
        read=_information_center,
    ),
    TourismPlaceDataset(
        dataset_key="datagokr_hot_springs",
        provider=STANDARD_DATA_PROVIDER_NAME,
        place_kind="hot_spring",
        category=PlaceCategoryCode.HOT_SPRING_SPA_HOT_SPRING_FACILITY.value,
        icon="hot-spring",
        color="P-04",
        label="전국온천표준데이터",
        read=_hot_spring,
    ),
    TourismPlaceDataset(
        dataset_key="datagokr_local_heritages",
        provider=STANDARD_DATA_PROVIDER_NAME,
        place_kind="local_heritage",
        category=PlaceCategoryCode.TOURISM_HERITAGE_HISTORIC_SITE.value,
        icon="monument",
        color="P-10",
        label="전국향토문화유적표준데이터",
        read=_local_heritage,
    ),
    TourismPlaceDataset(
        dataset_key="mois_public_restrooms",
        provider="python-mois-api",
        place_kind="public_restroom",
        category=PlaceCategoryCode.CONVENIENCE_TOILET.value,
        icon="toilet",
        color="P-09",
        label="공중화장실정보",
        read=_public_restroom,
        institution_field="개방자치단체코드",
        has_coordinates=False,
    ),
)
TOURISM_PLACE_DATASETS: Final[Mapping[str, TourismPlaceDataset]] = {
    dataset.dataset_key: dataset for dataset in _DATASETS
}


def select_tourism_place_rows(
    dataset_key: str,
    rows: Iterable[Mapping[str, Any]],
    *,
    designated: Container[object] = (),
) -> StandardRowSelection[TourismPlaceRow]:
    """실을 행과 자연키. 거른 수는 까닭마다 센다. ``designated``에 든 행은 싣지 않는다.

    관리번호가 없는 자료의 자연키는 이름과 주소다. 같은 키가 두 번 나오면 앞의 행만 싣는다.
    """
    dataset = TOURISM_PLACE_DATASETS[dataset_key]
    chosen: dict[str, TourismPlaceRow] = {}
    excluded: Counter[str] = Counter()
    test_names: list[str] = []
    unlocatable = duplicates = missing = 0
    for source in rows:
        row = dataset.read(source)
        if isinstance(row, str):
            excluded[row] += 1
            continue
        if source in designated:
            excluded["국가유산청 목록에 있는 지정 유산"] += 1
            continue
        # 회사 이름이 붙은 주유소 화장실은 진짜 장소다. 시험으로 넣은 행만 거른다.
        if standard_test_row_reason(row.name) == "test_marker":
            test_names.append(row.name)
            continue
        located = _coordinate_or_none(row.longitude, row.latitude) is not None
        if not located and row.road is None and row.legal is None:
            unlocatable += 1
            continue
        key = row.natural_key or make_payload_hash([row.name, row.road, row.legal])
        if key in chosen:
            duplicates += 1
            continue
        if not located:
            # 좌표를 주소로 찾는다. 건물 입구가 아니라 주소의 대표점이라 그렇다고 밝힌다.
            row = replace(row, info={**row.info, "location_source": "address"})
        chosen[key] = row
        missing += not located
    addresses: dict[tuple[float | None, float | None], set[str]] = {}
    for row in chosen.values():
        addresses.setdefault((row.longitude, row.latitude), set()).add(row.road or row.legal or "")
    for key, row in chosen.items():
        # 주소가 다른 여러 곳이 한 점을 나눠 쓰면 마을 대표점이다. 정밀도로 드러낸다.
        if (
            row.longitude is not None
            and len(addresses[(row.longitude, row.latitude)]) >= SHARED_COORDINATE_MIN_ROWS
        ):
            chosen[key] = replace(row, coord_precision_digits=SHARED_COORDINATE_PRECISION_DIGITS)
    return StandardRowSelection(
        rows=tuple((row, key) for key, row in chosen.items()),
        excluded_kinds=excluded,
        test_rows=len(test_names),
        test_row_names=tuple(test_names),
        unlocatable=unlocatable,
        duplicates=duplicates,
        # 좌표가 원래 없는 자료는 좌표 결측을 원천 형식 변화로 보지 않는다.
        missing_coordinates=missing if dataset.has_coordinates else 0,
    )


async def tourism_places_to_bundles(
    dataset_key: str,
    rows: Iterable[tuple[TourismPlaceRow, str]],
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None = None,
    address_resolver: AddressResolver | None = None,
    address_geocoder: AddressGeocoder | None = None,
) -> list[FeatureBundle]:
    """:func:`select_tourism_place_rows`가 고른 행을 place Feature로 바꾼다."""
    dataset = TOURISM_PLACE_DATASETS[dataset_key]
    return [
        await _standard_place_to_bundle(
            provider_name=dataset.provider,
            name=row.name,
            natural_key=key,
            dataset_key=dataset_key,
            entity_type=dataset.place_kind,
            category=dataset.category,
            place_kind=dataset.place_kind,
            road_text=row.road,
            legal_text=row.legal,
            latitude=row.latitude,
            longitude=row.longitude,
            phone_raw=row.phone,
            facility_info=dict(row.info),
            raw_data=dict(row.raw),
            default_icon=dataset.icon,
            marker_color=dataset.color,
            fetched_at=fetched_at,
            reverse_geocoder=reverse_geocoder,
            address_resolver=address_resolver,
            address_geocoder=address_geocoder,
            coord_precision_digits=row.coord_precision_digits,
            urls=_homepage_urls(row.homepage),
        )
        for row, key in rows
    ]
