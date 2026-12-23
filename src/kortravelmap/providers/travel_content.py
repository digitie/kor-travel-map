"""공공 관광 파일(강문화관·찾아가는 양조장)의 원천별 식별과 Feature 변환."""

import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any

from kortravelmap.core.ids import make_payload_hash
from kortravelmap.core.venue_match import current_sido_name
from kortravelmap.dto import FeatureBundle
from kortravelmap.providers.standard_data import (
    MUSEUM_CATEGORY,
    TOURIST_ATTRACTION_CATEGORY,
    _homepage_urls,
    _standard_place_to_bundle,
)
from kortravelmap.providers.visitkorea_attractions import _split_address

# dataset → provider, place_kind, category, fallback marker
PLACES = {
    "datagokr_river_museums": ("python-datagokr-api", "river_museum", MUSEUM_CATEGORY, "museum"),
    "datagokr_visiting_breweries": (
        "python-datagokr-api",
        "visiting_brewery",
        TOURIST_ATTRACTION_CATEGORY,
        "beer",
    ),
}


_ATTACHED_BUILDING_NO = re.compile(r"(?<=[가-힣0-9][로길])(?=\d+(?:-\d+)?(?:[\s,(]|$))")
"""도로명과 건물번호가 붙은 자리(``것대로5``). ``약목2길``·``매죽헌로1665번길``의 번호는 도로명이라
가르지 않는다."""


def _brewery_address(text: str) -> tuple[str | None, str | None]:
    """양조장 원문 주소를 지오코더가 찾는 모양의 (도로명, 지번)으로 바꾼다.

    한 칸에 도로명과 지번이 섞여 오고, 지오코더는 옛 시도 이름(전남)과 건물번호를 붙여 쓴 도로명을
    찾지 못한다. 좌표가 없으면 중복 탐지에서도 빠진다.
    """
    sido, _, rest = text.partition(" ")
    # ``광주시``로 시작하면 경기도 광주시일 수 있다. 전남광주통합특별시로 바꾸지 않고 그대로 묻는다.
    name = sido if sido == "광주시" else current_sido_name(sido)
    return _split_address(_ATTACHED_BUILDING_NO.sub(" ", f"{name} {rest}"))


def village_sources(
    records: Sequence[Any], rural: Iterable[Mapping[str, str]], best: Iterable[Mapping[str, str]]
) -> list[Any]:
    """양쪽에서 유일한 시도·시군구·마을명만 사용하고 개인 이름은 읽지 않는다."""
    keys = [
        tuple(
            str(getattr(r, k, None) or "").strip()
            for k in ("ctprvn_nm", "signgu_nm", "exprn_vilage_nm")
        )
        for r in records
    ]
    counts = Counter(keys)
    extra: dict[tuple[str, ...], dict[str, Any]] = {}
    for rows, cols in (
        (rural, ("시도명", "시군구명", "체험마을명")),
        (best, ("시도", "시군", "마을명")),
    ):
        index: dict[tuple[str, ...], list[Mapping[str, str]]] = {}
        for row in rows:
            key = tuple(row[c].strip() for c in cols)
            if all(key) and counts[key] == 1:
                index.setdefault(key, []).append(row)
        for key, matches in index.items():
            if len(matches) != 1:
                continue
            fields = extra.setdefault(key, {})
            if cols[0] == "시도":
                fields.update(
                    is_eutteum=True, eutteum_year=matches[0]["심사연도"], eutteum_source="15117119"
                )
            else:
                fields.update(
                    program=matches[0]["체험프로그램명"],
                    program_type=matches[0]["체험프로그램구분"],
                    program_source="15132811",
                )
    return [
        r.model_copy(update={"raw": {**r.raw, "village_sources": extra[k]}}) if k in extra else r
        for r, k in zip(records, keys, strict=True)
    ]


async def place_bundles(
    dataset: str,
    records: Iterable[Any],
    *,
    fetched_at: datetime,
    reverse_geocoder: Any = None,
    address_geocoder: Any = None,
) -> list[FeatureBundle]:
    provider, kind, category, icon = PLACES[dataset]
    result = []
    seen = set()
    for obj in records:
        tel = legal = url = None
        raw = dict(obj.raw)
        road = raw["주소"].strip()
        info: dict[str, Any]
        if dataset == "datagokr_river_museums":
            name = raw["문화관명"].strip()
            tel = raw["전화번호"]
            info = dict(
                dataset_id="15006197",
                hours=raw["운영시간"],
                facilities=raw["주요시설"],
                section=raw["구간명"],
            )
        else:
            name = raw["상호명"].strip()
            url = raw["홈페이지"]
            info = dict(
                dataset_id="15048756",
                beverage=raw["주종"],
                walk_in=raw["양조장상시방문가능여부"],
                reservation=raw["양조장예약방문가능여부"],
                validity=raw["양조장선정유효기간년도"],
            )
        if not road:
            raise ValueError("missing address")
        key = make_payload_hash([name, road])
        if dataset == "datagokr_visiting_breweries":
            # 식별 키는 원문 주소로 만든 그대로다.
            road, legal = _brewery_address(road)
        if not name or key in seen:
            raise ValueError(f"{dataset}: missing identity or duplicate")
        seen.add(key)
        result.append(
            await _standard_place_to_bundle(
                provider_name=provider,
                name=name,
                natural_key=key,
                dataset_key=dataset,
                entity_type=kind,
                category=category,
                place_kind=kind,
                road_text=road,
                legal_text=legal,
                latitude=None,
                longitude=None,
                phone_raw=tel,
                facility_info=info,
                raw_data=raw,
                default_icon=icon,
                marker_color="P-06",
                fetched_at=fetched_at,
                reverse_geocoder=reverse_geocoder,
                address_geocoder=address_geocoder,
                address_resolver=None,
                urls=_homepage_urls(url),
            )
        )
    return result
