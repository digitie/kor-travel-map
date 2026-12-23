from datetime import UTC, datetime

import pytest
from datagokr import PublicRuralExperienceVillage

from kortravelmap.providers.travel_content import place_bundles, village_sources

NOW = datetime(2026, 12, 20, tzinfo=UTC)
pytestmark = pytest.mark.unit


def test_unique_villages_only() -> None:
    base = PublicRuralExperienceVillage.model_validate(
        dict(ctprvnNm="충남", signguNm="공주", exprnVilageNm="밤마을")
    )
    best = {"시도": "충남", "시군": "공주", "마을명": " 밤마을 ", "심사연도": "2024"}
    rural = {
        "시도명": "충남",
        "시군구명": "공주",
        "체험마을명": "밤마을",
        "체험프로그램명": "밤",
        "체험프로그램구분": "농사",
        "대표자성명": "비공개",
    }
    [joined] = village_sources([base], [rural], [best])
    assert joined.raw["village_sources"]["is_eutteum"]
    assert joined.raw["village_sources"]["program"] == "밤"
    assert "비공개" not in str(joined.raw)
    assert village_sources([base], [], [best, best]) == [base]
    assert village_sources([base, base], [], [best]) == [base, base]


async def test_brewery_address_is_asked_by_kind_and_current_province() -> None:
    from types import SimpleNamespace

    from kortravelmap.dto import Address

    asked: list[tuple[str | None, str | None]] = []

    async def locate(address: Address) -> None:
        asked.append((address.road, address.legal))

    addresses = [
        "전남 해남군 화산면 해창길 1",
        "경기 파주시 적성면 객현리 67-1",
        "전북특별자치도 무주군 안성면 장무로 1375-7",
        "경기도 오산시  시장길 63",
        "충북 청주시 청원구 사천로 18길 5-2",
        # 건물번호를 붙여 쓴 주소는 띄우고, 도로명에 든 번호는 가르지 않는다.
        "충청북도 청주시 상당구 것대로5",
        "충북 영동군 영동읍 유전장척길143",
        "전남 나주시 화동로432번길25",
        "충남 논산시 양촌면 매죽헌로1665번길 14-9",
        "경북 상주시 은척면 봉중2길16-4(은척면)",
        "서울 종로구 종로1가 1",
        # 경기도 광주시일 수 있어 시도 이름을 바꾸지 않는다.
        "광주시 초월읍 경충대로 1",
        "광주 북구 설죽로 1",
    ]
    rows = [
        SimpleNamespace(
            raw={
                "상호명": "양조장",
                "주소": address,
                "홈페이지": "",
                "주종": "탁주",
                "양조장상시방문가능여부": "Y",
                "양조장예약방문가능여부": "N",
                "양조장선정유효기간년도": "2026",
            }
        )
        for address in addresses
    ]
    bundles = await place_bundles(
        "datagokr_visiting_breweries", rows, fetched_at=NOW, address_geocoder=locate
    )
    assert asked == [
        ("전남광주통합특별시 해남군 화산면 해창길 1", None),
        (None, "경기도 파주시 적성면 객현리 67-1"),
        ("전북특별자치도 무주군 안성면 장무로 1375-7", None),
        ("경기도 오산시 시장길 63", None),
        ("충청북도 청주시 청원구 사천로 18길 5-2", None),
        ("충청북도 청주시 상당구 것대로 5", None),
        ("충청북도 영동군 영동읍 유전장척길 143", None),
        ("전남광주통합특별시 나주시 화동로432번길 25", None),
        ("충청남도 논산시 양촌면 매죽헌로1665번길 14-9", None),
        ("경상북도 상주시 은척면 봉중2길 16-4(은척면)", None),
        (None, "서울특별시 종로구 종로1가 1"),
        ("광주시 초월읍 경충대로 1", None),
        ("전남광주통합특별시 북구 설죽로 1", None),
    ]
    assert [(b.feature.address.road, b.feature.address.legal) for b in bundles] == asked
    # 식별 키는 원문 주소로 만든다 — 표기 규칙을 고쳐도 다른 장소가 되지 않는다.
    from kortravelmap.core.ids import make_payload_hash

    assert [b.source_record.source_entity_id for b in bundles] == [
        make_payload_hash(["양조장", address]) for address in addresses
    ]
