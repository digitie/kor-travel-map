"""이미 있는 장소에 붙이는 보조 자료 — 원천별 변환.

제공처를 부르고 파일을 읽는 일은 ``python-*-api``가 한다. 여기서는 그 결과를
:class:`~kortravelmap.core.place_supplement.SupplementItem`으로 바꾸기만 한다(순수 함수).

- ``payload``에는 공개해도 되는 값만 담는다. 소유자·대표자·담당자 이름은 담지 않는다. 대백과의
  집필자 이름만 담는다 — 원천이 항목마다 공개하는 저작자 표시이고 출처와 함께 밝혀야 한다.
- 이름·출처·이용 조건·붙이는 근거는 ``core.place_supplement_catalog``에 있다.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping
from datetime import date, datetime
from typing import Any, Final

from kortravelmap.core.address import normalize_korean_text, normalize_phone_number
from kortravelmap.core.curation_address import parse_address_hint
from kortravelmap.core.ids import make_payload_hash
from kortravelmap.core.place_supplement import (
    SupplementItem,
    heritage_key,
    is_heritage_link,
    regions_in_text,
)
from kortravelmap.core.venue_match import split_venue_names

__all__ = [
    "BARRIER_FREE_FIELDS",
    "barrier_free_hotel_items",
    "barrier_free_items",
    "barrier_free_payload",
    "century_store_items",
    "city_tour_items",
    "concentration_items",
    "encyclopedia_items",
    "good_price_store_items",
    "heritage_boundary_items",
    "palace_building_items",
    "spot100_items",
]

def _text(value: Any) -> str:
    return normalize_korean_text(str(value)) or "" if value is not None else ""


def _compact(values: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in values.items() if value not in (None, "", [], {})}


def _http_url(value: Any) -> str | None:
    text = str(value or "").strip()
    return text if re.match(r"https?://[^\s]+$", text) else None


def _date(value: Any) -> date | None:
    digits = re.sub(r"\D", "", str(value or ""))[:8]
    try:
        return datetime.strptime(digits, "%Y%m%d").date() if len(digits) == 8 else None
    except ValueError:
        return None


def _region(address: str) -> tuple[str | None, str | None]:
    hint = parse_address_hint(address)
    return (None, None) if hint is None else (hint.sido, hint.sigungu)


def _unique(items: Iterable[SupplementItem]) -> list[SupplementItem]:
    """같은 키가 다시 나오면 내용이 같을 때만 하나로 본다."""
    found: dict[str, SupplementItem] = {}
    for item in items:
        previous = found.setdefault(item.source_key, item)
        if previous.payload != item.payload:
            raise ValueError(f"보조 자료 키가 겹친다: {item.source_key}")
    return list(found.values())


# ── 국가유산 ──────────────────────────────────────────────────────────────


_BOUNDARY_SKIP_MAX_RATIO: Final = 0.01
"""읽지 못해 건너뛰는 경계 행의 상한. 넘으면 파일 모양이 바뀐 것이다."""


def heritage_boundary_items(
    features: Iterable[Any],
) -> tuple[list[SupplementItem], dict[str, int]]:
    """경계 파일 → (유산·구역마다 한 건, 건너뛴 까닭별 행 수).

    같은 구역의 여러 행은 도형을 모은다.
    """
    skipped: Counter[str] = Counter()
    total = 0
    groups: dict[tuple[str, str], tuple[Mapping[str, Any], list[Any]]] = {}
    for feature in features:
        properties = feature.properties
        code, layer = _text(properties.get("유산코드")), _text(properties.get("layer"))
        total += 1
        if heritage_key(code) is None or not layer:
            skipped["유산코드나 구역을 못 읽음"] += 1
            continue
        geometry = feature.geometry
        if geometry is None or geometry.type != "MultiPolygon" or not geometry.coordinates:
            skipped["도형 없음"] += 1
            continue
        groups.setdefault((code, layer), (properties, []))[1].extend(geometry.coordinates)
    if sum(skipped.values()) > total * _BOUNDARY_SKIP_MAX_RATIO:
        raise ValueError(f"국가유산 경계 {total}행 가운데 읽지 못한 행이 많다: {dict(skipped)}")
    items = [
        SupplementItem(
            source_key=f"{code}:{layer}",
            title=_text(properties.get("국가유산명")) or code,
            payload=_compact(
                {
                    "zone": layer,
                    "is_buffer": layer.endswith("보호구역"),
                    "heritage_kind": _text(properties.get("종목명")),
                    "area_m2": _text(properties.get("면적")),
                }
            ),
            source_id=code,
            geometry={"type": "MultiPolygon", "coordinates": polygons},
        )
        for (code, layer), (properties, polygons) in groups.items()
    ]
    return items, dict(skipped)


_PALACE_REGIONS: Final = {
    "경복궁": "종로구",
    "창덕궁": "종로구",
    "창경궁": "종로구",
    "덕수궁": "중구",
    "종묘": "종로구",
}


def palace_building_items(buildings: Iterable[Any]) -> list[SupplementItem]:
    """궁궐·종묘의 전각 해설 → 그 궁궐 장소에 붙일 항목."""
    items = []
    for row in buildings:
        palace = _text(row.palace_name)
        if palace not in _PALACE_REGIONS:
            raise ValueError(f"모르는 궁궐 이름: {palace!r}")
        items.append(
            SupplementItem(
                source_key=f"{row.palace_number}:{row.serial_number}:{row.detail_code}",
                title=_text(row.name),
                payload=_compact(
                    {
                        "palace": palace,
                        "explanation": (row.explanation or "").strip(),
                        "image_url": _http_url(row.image_url),
                    }
                ),
                names=(palace,),
                sido="서울특별시",
                sigungu=_PALACE_REGIONS[palace],
            )
        )
    return _unique(items)


# ── 공공 파일 ─────────────────────────────────────────────────────────────


def _store_key(name: str, address: str) -> str:
    return make_payload_hash([name, address])


def good_price_store_items(
    rows: Iterable[Mapping[str, Any]], *, reference_date: date | None = None
) -> list[SupplementItem]:
    """착한가격업소. 0원이나 한 자리로 적힌 가격은 잘못 적은 것이라 메뉴 이름만 남긴다."""
    found: dict[str, SupplementItem] = {}
    for row in rows:
        name, address = _text(row["업소명"]), _text(row["주소"])
        if not name or not address:
            continue
        menus = []
        for index in range(1, 5):
            menu = _text(row.get(f"메뉴{index}"))
            price = re.sub(r"\D", "", str(row.get(f"가격{index}") or ""))
            if menu and price:
                amount = int(price)
                menus.append({"name": menu} | ({"price_krw": amount} if amount >= 10 else {}))
        key = _store_key(name, address)
        # 한 업소가 메뉴를 나눠 두 줄로 올라오면 첫 줄만 쓴다.
        found.setdefault(
            key,
            SupplementItem(
                source_key=key,
                title=name,
                payload=_compact({"business_type": _text(row.get("업종")), "menus": menus}),
                names=(name,),
                addresses=(address,),
                sido=_text(row.get("시도")),
                sigungu=_text(row.get("시군")),
                reference_date=reference_date,
            ),
        )
    return list(found.values())


def century_store_items(
    rows: Iterable[Mapping[str, Any]], *, reference_date: date | None = None
) -> list[SupplementItem]:
    found: dict[str, SupplementItem] = {}
    for row in rows:
        name, address = _text(row["업체명"]), _text(row["업체주소"])
        if not name or not address:
            continue
        sido, sigungu = _region(address)
        key = _store_key(name, address)
        found.setdefault(
            key,
            SupplementItem(
                source_key=key,
                title=name,
                payload=_compact({"phone": normalize_phone_number(row.get("연락처"))}),
                names=(name,),
                addresses=(address,),
                sido=sido,
                sigungu=sigungu,
                reference_date=reference_date,
            ),
        )
    return list(found.values())


def barrier_free_hotel_items(rows: Iterable[Mapping[str, Any]]) -> list[SupplementItem]:
    found: dict[str, SupplementItem] = {}
    for row in rows:
        name, address = _text(row["숙박명"]), _text(row["주소"])
        if not name or not address:
            continue
        sido, sigungu = _region(address)
        key = _store_key(name, address)
        found.setdefault(
            key,
            SupplementItem(
                source_key=key,
                title=name,
                payload=_compact(
                    {
                        "phone": normalize_phone_number(row.get("전화번호")),
                        "accessibility": str(row.get("무장애정보") or "").strip(),
                    }
                ),
                names=(name,),
                addresses=(address,),
                sido=sido,
                sigungu=sigungu,
                reference_date=_date(row.get("수정일")),
            ),
        )
    return list(found.values())


_CITY_TOUR_STOPPED: Final = re.compile(
    r"(?:현재|잠정|임시|일시|무기한)?(?:운영|운행)?(?:중단|중지|폐지|종료|미운영|미운행)(?:중|됨)?"
)
"""칸 전체가 이 말뿐일 때만 멈춘 코스다. "5인 미만 미운영", "7~8월 운영중단"은 운행 조건이다."""


def _is_city_tour_stopped(*values: str) -> bool:
    return any(_CITY_TOUR_STOPPED.fullmatch(re.sub(r"[\s().]", "", value)) for value in values)


def city_tour_items(rows: Iterable[Mapping[str, Any]]) -> list[SupplementItem]:
    """시티투어 코스 → 처음 타는 곳에 붙일 항목. 운행을 멈춘 코스는 공개하지 않는다."""
    found: dict[str, SupplementItem] = {}
    for row in rows:
        course, boarding = _text(row["CITY_TOUR_COURSE"]), _text(row["BRDNG_PLACE_NM"])
        if not course:
            continue
        places = split_venue_names(boarding.partition("+")[0])
        operation = _text(row.get("OPER_HHMM"))
        stopped = _is_city_tour_stopped(operation, _text(row.get("OPER_INFO")))
        key = make_payload_hash(
            [_text(row.get("INSTT_CODE")), course, boarding, _text(row.get("COURSE_INFO"))]
        )
        found.setdefault(
            key,
            SupplementItem(
                source_key=key,
                title=course,
                payload=_compact(
                    {
                        "boarding_place": boarding,
                        "course": _text(row.get("COURSE_INFO")),
                        "operation_days": operation,
                        "operation_info": _text(row.get("OPER_INFO")),
                        "starts_at": _text(row.get("OPER_OPEN_HHMM")),
                        "ends_at": _text(row.get("OPER_CLOSE_HHMM")),
                        "charge": _text(row.get("USE_CHARGE")),
                        "charge_note": _text(row.get("USE_CHARGE_ADI_INFO")),
                        "institution": _text(row.get("INSTITUTION_NM")),
                        "phone": normalize_phone_number(row.get("PHONE_NUMBER")),
                    }
                ),
                names=tuple(places[:1]),
                sido=_text(row.get("CTPRVN_NM")),
                sigungu=_text(row.get("SIGNGU_NM")),
                reference_date=_date(row.get("REFERENCE_DATE")),
                source_url=_http_url(row.get("HOMEPAGE_URL")),
                is_ready=not stopped,
            ),
        )
    return list(found.values())


# ── 한국관광공사 ──────────────────────────────────────────────────────────

BARRIER_FREE_FIELDS: Final[Mapping[str, str]] = {
    "parking": "장애인 주차",
    "publicTransport": "대중교통",
    "route": "접근로",
    "wheelchair": "휠체어 대여",
    "exit": "출입구",
    "elevator": "승강기",
    "restroom": "장애인 화장실",
    "auditorium": "관람석",
    "room": "객실",
    "innerMovement": "내부 이동",
    "handicapEtc": "지체장애 기타",
    "audioGuide": "음성 안내",
    "bigPrint": "큰 글자 안내",
    "braillePromotion": "점자 안내",
    "blindHandicapEtc": "시각장애 기타",
    "hearingHandicapEtc": "청각장애 기타",
    "stroller": "유모차 대여",
    "lactationRoom": "수유실",
    "babySpareChair": "유아용 의자",
    "infantsFamilyEtc": "영유아 기타",
}
"""상세 응답의 시설 항목. ``1``이면 있고 ``0``이면 없다. 빈 값은 모름이다."""

_SHAREABLE_IMAGE_TYPES: Final = frozenset({"Type1", "Type3"})


def barrier_free_payload(
    row: Mapping[str, Any],
    detail: Mapping[str, Any],
    images: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    """한 곳의 상세와 사진 → 공개할 내용.

    시설 칸이 ``0``·``1``이 아니면 응답이 바뀐 것이라 실패한다.
    """
    facilities = []
    for field, label in BARRIER_FREE_FIELDS.items():
        value = _text(detail.get(field))
        if not value:
            continue
        if value not in {"0", "1"}:
            raise ValueError(f"무장애 상세의 {field} 값이 0이나 1이 아니다: {value[:20]!r}")
        notes = {
            name.removeprefix(field): _text(text)
            for name, text in detail.items()
            if name.startswith(field) and name != field and _text(text)
        }
        facilities.append(
            _compact({"code": field, "label": label, "details": notes})
            | {"available": value == "1"}
        )
    return _compact(
        {
            "facilities": facilities,
            "images": [
                _compact({"url": url, "name": _text(image.get("imgname"))})
                for image in images
                if image.get("cpyrhtDivCd") in _SHAREABLE_IMAGE_TYPES
                and (url := _http_url(image.get("originimgurl")))
            ],
        }
    ) | {"source_modified": _text(row.get("modifiedtime"))}


def barrier_free_items(
    rows: Iterable[Mapping[str, Any]],
    received: Mapping[str, Mapping[str, Any]],
    previous: Mapping[str, Mapping[str, Any]],
) -> list[SupplementItem]:
    """무장애 목록 + 이번에 받은 내용 → 항목. 상세를 아직 못 받은 곳은 공개하지 않는다.

    ``previous``는 지난번에 저장한 공개 내용이다. 이번에 상세를 받지 않았거나
    받지 못한 곳은 그대로 이어 쓴다.
    """
    items = []
    for row in rows:
        content_id = _text(row.get("contentid"))
        title = _text(row.get("title"))
        if not content_id or not title:
            continue
        payload = received.get(content_id, previous.get(content_id, {}))
        items.append(
            SupplementItem(
                source_key=content_id,
                title=title,
                payload=payload,
                source_id=content_id,
                reference_date=_date(payload.get("source_modified")),
                is_ready=bool(payload.get("facilities")),
            )
        )
    return _unique(items)


def concentration_items(rows: Iterable[Mapping[str, Any]]) -> list[SupplementItem]:
    """집중률 행(장소×날짜) → 장소마다 한 건. 첫 예측일을 기준일로 둔다.

    한 시군구에 이름이 같은 관광지가 둘이면 같은 날이 두 번 온다. 원천에 둘을 가를 값이 없어 예측을
    비우고 ``is_shared_name``으로 남긴다.
    """
    groups: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    for row in rows:
        code, name = _text(row.get("signguCd")), _text(row.get("tAtsNm"))
        if not code or not name:
            raise ValueError("집중률 행에 시군구나 장소 이름이 없다")
        groups.setdefault((code, name), []).append(row)
    items = []
    for (code, name), members in groups.items():
        forecast: dict[date, float] = {}
        for row in members:
            day, rate = _date(row.get("baseYmd")), _text(row.get("cnctrRate"))
            if day is not None and re.fullmatch(r"\d+(?:\.\d+)?", rate):
                forecast[day] = float(rate)
        if not forecast:
            continue
        is_shared = len({_text(row.get("baseYmd")) for row in members}) < len(members)
        items.append(
            SupplementItem(
                source_key=f"{code}:{name}",
                title=name,
                payload={}
                if is_shared
                else {
                    "forecast": [
                        {"date": day.isoformat(), "rate": forecast[day]} for day in sorted(forecast)
                    ]
                },
                is_shared_name=is_shared,
                names=(name,),
                sido=_text(members[0].get("areaNm")),
                sigungu=_text(members[0].get("signguNm")),
                reference_date=min(forecast),
            )
        )
    return items


def spot100_items(places: Iterable[Any]) -> list[SupplementItem]:
    """명소발굴 100×100 → 이름·주제·좌표·선정 사실만. 사진과 설명 글은 담지 않는다."""
    return _unique(
        SupplementItem(
            source_key=str(place.place_id),
            title=_text(place.name),
            payload=_compact(
                {
                    "selected": True,
                    "region": _text(place.region),
                    "topics": [_text(topic) for topic in place.topics],
                    "longitude": place.longitude,
                    "latitude": place.latitude,
                    "coordinate_source": str(place.coordinate_source),
                }
            ),
            source_id=_text(place.content_id) or None,
            lon=place.longitude,
            lat=place.latitude,
        )
        for place in places
    )


# ── 한국민족문화대백과사전 ────────────────────────────────────────────────

_PLACE_TYPES: Final = re.compile(
    r"^(?:유적(?:/|$)|지명/(?:자연지명|시설|행정지명·마을|군락·서식지·철새도래지)$)"
)


_VANISHED: Final = re.compile(
    r"있었던|없어진|사라진|폐사|(?:절|집|궁궐|궁|성|건물|사찰|관아|서원|향교|가마|생가)\s?터"
)
"""정의에 이런 말이 있으면 지금은 없는 곳이다."""


def _headword_names(words: Iterable[str], sigungu: str | None) -> tuple[str, ...]:
    """표제어와 별칭. ``경주 불국사``처럼 지역을 앞에 붙인 말은 그 지역이 같을 때만 떼어 본다."""
    names: list[str] = []
    for word in map(_text, words):
        if not word:
            continue
        names.append(word)
        head, _, rest = word.partition(" ")
        if rest and sigungu is not None and head == sigungu:
            names.append(rest)
    return tuple(dict.fromkeys(names))


def encyclopedia_items(articles: Iterable[Any]) -> list[SupplementItem]:
    """대백과 목록 → 장소에 붙일 수 있는 항목의 정의·요약·출처.

    본문과 사진은 담지 않는다. 국가유산 연계번호가 있으면 그 번호로, 없으면 장소 유형이고 정의에서
    지역을 읽은 항목만 이름과 지역으로 붙인다.
    """
    items = []
    for article in articles:
        attributes = article.article_attributes
        linked = next(
            (
                number
                for attribute in attributes
                if attribute.attr_name == "연계번호"
                and is_heritage_link(number := _text(attribute.attr_value))
            ),
            None,
        )
        is_place = bool(_PLACE_TYPES.match(_text(article.primary_type)))
        if linked is None and not is_place:
            continue
        sido, sigungu = regions_in_text(article.definition)
        headword = _text(article.headword)
        url = _http_url(article.url)
        if not headword or url is None:
            continue
        items.append(
            SupplementItem(
                source_key=str(article.eid),
                title=headword,
                payload=_compact(
                    {
                        "definition": _text(article.definition),
                        "summary": _text(article.summary),
                        "field": _text(article.field),
                        "type": _text(article.primary_type),
                        "era": _text(article.era),
                        "writer": _text(article.writer_info),
                        "citation": f"{headword}, 『한국민족문화대백과사전』",
                    }
                ),
                names=_headword_names((headword,), sigungu) if is_place else (),
                aliases=(
                    _headword_names((alias.word for alias in article.article_aliases), sigungu)
                    if is_place
                    else ()
                ),
                is_vanished=bool(_VANISHED.search(_text(article.definition))),
                source_id=linked,
                sido=sido,
                sigungu=sigungu,
                reference_date=_date(article.last_modified_time),
                source_url=url,
            )
        )
    return _unique(items)
