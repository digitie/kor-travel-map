"""장소 보조 자료 목록 — 이름, 출처, 이용 조건, 붙이는 근거.

- 예측은 예측이라고, 기준일과 함께 보인다(``is_forecast``·``notice``).
- 이용 조건이 분명하지 않은 자료는 ``enabled_setting``으로 꺼 둔다.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from kortravelmap.core.place_supplement import MatchProof

__all__ = ["HERITAGE_IDENTITY", "SUPPLEMENT_DATASETS", "TOURAPI_IDENTITY", "SupplementDataset"]

HERITAGE_IDENTITY: Final = (
    "python-krheritage-api",
    ("krheritage_heritage_features", "krheritage_extended_heritages"),
)
TOURAPI_IDENTITY: Final = ("python-visitkorea-api", ("visitkorea_tourist_attractions",))
_TOURISM: Final = ("01", "0303")
_OPEN_LICENSE: Final = "이용허락범위 제한 없음"


@dataclass(frozen=True, slots=True)
class SupplementDataset:
    """보조 자료 하나의 이름·출처·이용 조건·붙이는 근거."""

    key: str
    label: str
    provider: str
    source_name: str
    source_page: str
    license: str
    proofs: tuple[MatchProof, ...]
    identity: tuple[str, tuple[str, ...]] | None = None
    """원천 번호로 붙일 때 찾는 장소의 (제공기관, 자료들)."""
    categories: tuple[str, ...] = ()
    """이름으로 붙일 때 보는 장소 분류 앞자리. 비어 있으면 모두 본다."""
    notice: str | None = None
    is_forecast: bool = False
    credential: str | None = None
    """필요한 키의 설정 이름."""
    enabled_setting: str | None = None
    """꺼져 있으면 공개하지 않고, 수집하면 저장한 행을 지우는 설정."""


_DATASETS: Final = (
    SupplementDataset(
        key="krheritage_boundaries",
        label="국가유산 지정·보호구역",
        provider="python-krheritage-api",
        source_name="국가유산청",
        source_page="https://www.data.go.kr/data/15148507/fileData.do",
        license=_OPEN_LICENSE,
        proofs=("source_id",),
        identity=HERITAGE_IDENTITY,
        notice=(
            "참고용 경계다. 법적 효력이 있는 경계는 국가유산청에서 확인한다. "
            "원천이 기준일을 밝히지 않아 받은 날만 안다."
        ),
    ),
    SupplementDataset(
        key="krheritage_palace_buildings",
        label="궁궐·종묘 전각 해설",
        provider="python-krheritage-api",
        source_name="국가유산청",
        source_page="https://www.data.go.kr/data/15028101/openapi.do",
        license="공공누리 제0유형(자유이용)",
        proofs=("region",),
        categories=_TOURISM,
        notice="원천이 기준일을 밝히지 않아 받은 날만 안다.",
    ),
    SupplementDataset(
        key="datagokr_good_price_stores",
        label="착한가격업소",
        provider="python-datagokr-api",
        source_name="행정안전부",
        source_page="https://www.data.go.kr/data/3045247/fileData.do",
        license=_OPEN_LICENSE,
        proofs=("address",),
        notice="분기마다 나오는 목록의 가격이다. 지금 가격은 다를 수 있다.",
    ),
    SupplementDataset(
        key="datagokr_century_stores",
        label="백년가게",
        provider="python-datagokr-api",
        source_name="소상공인시장진흥공단",
        source_page="https://www.data.go.kr/data/15132695/fileData.do",
        license=_OPEN_LICENSE,
        proofs=("address",),
    ),
    SupplementDataset(
        key="datagokr_barrier_free_hotels",
        label="모두의 호텔(무장애 숙소)",
        provider="python-datagokr-api",
        source_name="한국관광공사",
        source_page="https://www.data.go.kr/data/15176168/fileData.do",
        license=_OPEN_LICENSE,
        proofs=("address",),
        categories=("03",),
        notice="시설은 바뀔 수 있다. 가기 전에 숙소에 확인한다.",
    ),
    SupplementDataset(
        key="datagokr_city_tours",
        label="시티투어 타는 곳",
        provider="python-datagokr-api",
        source_name="지방자치단체",
        source_page="https://www.data.go.kr/data/15025456/standard.do",
        license="공공데이터포털 표준데이터(제공기관마다 이용 조건 확인)",
        proofs=("region",),
        categories=("01", "05", "06"),
        notice=(
            "운행일과 요금은 바뀔 수 있다. 기준일이 몇 해 지난 코스도 있다. 타기 전에 운영 기관에 "
            "확인한다."
        ),
    ),
    SupplementDataset(
        key="visitkorea_barrier_free",
        label="무장애 관광 정보",
        provider="python-visitkorea-api",
        source_name="한국관광공사",
        source_page="https://www.data.go.kr/data/15101578/openapi.do",
        license=_OPEN_LICENSE,
        proofs=("source_id",),
        identity=TOURAPI_IDENTITY,
        notice="시설은 바뀔 수 있다. 가기 전에 그곳에 확인한다.",
        credential="data_go_kr_service_key",
    ),
    SupplementDataset(
        key="visitkorea_concentration",
        label="관광지 집중률 예측",
        provider="python-visitkorea-api",
        source_name="한국관광공사",
        source_page="https://www.data.go.kr/data/15128555/openapi.do",
        license=_OPEN_LICENSE,
        proofs=("region",),
        categories=_TOURISM,
        notice=(
            "앞으로 30일을 내다본 예측값이다. 실제 방문자 수가 아니다. 그 장소의 날짜끼리만 견주는 "
            "값이라 다른 장소와 견줄 수 없다."
        ),
        is_forecast=True,
        credential="data_go_kr_service_key",
    ),
    SupplementDataset(
        key="enckc_articles",
        label="한국민족문화대백과사전",
        provider="python-enckc-api",
        source_name="한국학중앙연구원",
        source_page="https://encykorea.aks.ac.kr/Guide/ContentUse",
        license="항목 원고 자유이용(출처 표시)",
        proofs=("source_id", "region"),
        identity=HERITAGE_IDENTITY,
        categories=_TOURISM,
        credential="enckc_api_key",
    ),
    SupplementDataset(
        key="visitkorea_spot100",
        label="대한민국 명소발굴 100×100",
        provider="python-visitkorea-api",
        source_name="한국관광공사",
        source_page="https://www.spot100x100.kr",
        license="이용 조건 확인 중",
        proofs=("source_id",),
        identity=TOURAPI_IDENTITY,
        enabled_setting="spot100_enabled",
    ),
)
SUPPLEMENT_DATASETS: Final[Mapping[str, SupplementDataset]] = {d.key: d for d in _DATASETS}
