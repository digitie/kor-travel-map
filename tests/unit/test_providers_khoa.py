"""``test_providers_khoa`` — 해양수산부 해수욕장정보 → FeatureBundle (T-RV-55c)."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from kortravelmap.dto import Address, Coordinate, FeatureBundle, FeatureKind, SourceRole
from kortravelmap.providers.khoa import (
    BEACH_CATEGORY,
    BEACH_MARKER_COLOR,
    DATASET_KEY_BEACHES,
)
from kortravelmap.providers.khoa import (
    beaches_to_bundles as _beaches_async,
)

KST = timezone(timedelta(hours=9))


def beaches_to_bundles(items: Iterable[Any], **kwargs: Any) -> list[FeatureBundle]:
    return asyncio.run(_beaches_async(items, **kwargs))


@dataclass(frozen=True)
class _Beach:
    name: str
    sido_name: str
    gugun_name: str | None
    latitude: float | None
    longitude: float | None
    beach_kind: str | None
    image_url: str | None
    beach_width_m: float | None = None
    beach_length_m: float | None = None
    link_url: str | None = None
    link_name: str | None = None
    emergency_contact: str | None = None
    raw: Any = field(default_factory=dict)


_B1 = _Beach(
    name="해운대해수욕장",
    sido_name="부산광역시",
    gugun_name="해운대구",
    latitude=35.1587,
    longitude=129.1604,
    beach_kind="해수욕장",
    image_url="https://example.com/haeundae.jpg",
)


def _now() -> datetime:
    return datetime(2026, 6, 8, 12, 0, 0, tzinfo=KST)


@pytest.mark.unit
def test_beach_feature_fields_and_derived_key() -> None:
    bundle = beaches_to_bundles([_B1], fetched_at=_now())[0]
    feature = bundle.feature
    assert feature.kind == FeatureKind.PLACE
    assert feature.name == "해운대해수욕장"
    assert feature.category == BEACH_CATEGORY  # 01050100 (DA-D-07)
    assert feature.marker_color == BEACH_MARKER_COLOR
    assert feature.coord is not None
    detail = feature.detail
    assert detail is not None
    assert detail.place_kind == "beach"  # type: ignore[union-attr]
    assert detail.facility_info["beach_kind"] == "해수욕장"  # type: ignore[union-attr]
    # 안정키 없음 → name::sido::gugun 파생.
    assert bundle.source_record.source_entity_id == "해운대해수욕장::부산광역시::해운대구"
    assert bundle.source_record.dataset_key == DATASET_KEY_BEACHES
    # 도로명 주소가 없어 admin은 sido+gugun.
    assert bundle.feature.address.admin == "부산광역시 해운대구"


@pytest.mark.unit
def test_beach_source_link_primary_and_provider() -> None:
    bundle = beaches_to_bundles([_B1], fetched_at=_now())[0]
    assert bundle.source_record.provider == "python-khoa-api"
    assert bundle.source_record.source_entity_type == "beach"
    assert bundle.source_link.source_role == SourceRole.PRIMARY
    assert bundle.source_link.confidence == 100


@pytest.mark.unit
def test_beach_recategorize_changes_feature_id() -> None:
    """DA-D-07 KHOA 해수욕장 category ``01020300``→``01050100`` 변경은 feature_id를
    re-key한다(``category``가 ``make_feature_id`` 해시 입력). 따라서 재import 후
    구 ``01020300`` feature는 alembic 0027 cleanup으로 정리해야 중복이 없다(issue
    #452/#445 회귀 가드)."""
    from kortravelmap.core.ids import make_feature_id

    def _beach_id(category: str) -> str:
        return make_feature_id(
            bjd_code="2635010300",
            kind="place",
            category=category,
            source_type="khoa_beach",
            source_natural_key="해운대해수욕장::부산광역시::해운대구",
        )

    assert BEACH_CATEGORY == "01050100"
    assert _beach_id("01020300") != _beach_id(BEACH_CATEGORY), (
        "category가 feature_id 해시 입력이 아니면 re-key 가정이 깨진다"
    )


@pytest.mark.unit
def test_beach_reverse_geocoder_fills_bjd() -> None:
    async def _rg(coord: Coordinate) -> Address | None:
        return Address(bjd_code="2635010300", sigungu_code="26350", sido_code="26")

    bundle = beaches_to_bundles([_B1], fetched_at=_now(), reverse_geocoder=_rg)[0]
    assert bundle.feature.address.bjd_code == "2635010300"
    assert bundle.feature.feature_id.startswith("f_2635010300_p_")


# -- ADR-129: 해양수산부 원천의 방문 안내·표시 이름 ------------------------------------------

#: 2026-11-29 prod 진단 호출(강원, 93건)의 행 모양 — 정점명에 "해수욕장"이 없고, 관련 사이트가
#: "없음"인 행·폭/길이·특징이 빈 행이 섞여 있다(fixture, 실호출 아님).
_GYEONGPO = _Beach(
    name="경포",
    sido_name="강원",
    gugun_name="강릉시",
    latitude=37.8055,
    longitude=128.9077,
    beach_kind="모래",
    image_url=None,
    beach_width_m=60.0,
    beach_length_m=1800.0,
    link_url="http://www.gn.go.kr/tour/",
    link_name="솔향강릉",
    emergency_contact="강릉시보건소(033-660-7500)",
)
_SPARSE = _Beach(
    name="강문",
    sido_name="강원",
    gugun_name="강릉시",
    latitude=37.7966,
    longitude=128.9190,
    beach_kind=None,
    image_url=None,
    link_url="없음",
    link_name="솔향강릉",
)


@pytest.mark.unit
def test_beach_visitor_info_carries_mof_fields_verbatim() -> None:
    bundle = beaches_to_bundles([_GYEONGPO], fetched_at=_now())[0]
    detail = bundle.feature.detail
    info = detail.facility_info["visitor_info"]  # type: ignore[union-attr]
    assert info["source"] == "mof_beach"
    assert info["attribution"] == "해양수산부"
    assert info["beach"] == {
        "characteristics": "모래",
        "width_m": 60.0,
        "length_m": 1800.0,
        "related_site_name": "솔향강릉",
        "related_site_url": "http://www.gn.go.kr/tour/",
        "emergency_contact": "강릉시보건소(033-660-7500)",
    }
    # 비상연락처는 대표 전화가 아니다 — phones·urls.homepage로 올리지 않는다.
    assert detail.phones == []  # type: ignore[union-attr]
    assert bundle.feature.urls.homepage is None
    raw = bundle.source_record.raw_data
    assert raw["beach_width_m"] == 60.0
    assert raw["emergency_contact"] == "강릉시보건소(033-660-7500)"


@pytest.mark.unit
def test_beach_display_name_adds_suffix_but_natural_key_keeps_source_name() -> None:
    bundle = beaches_to_bundles([_GYEONGPO], fetched_at=_now())[0]
    assert bundle.feature.name == "경포해수욕장"
    assert bundle.feature.provider_natural_key == "경포::강원::강릉시"
    assert bundle.source_record.raw_data["name"] == "경포"
    # 표시 이름만 바뀌므로 feature_id는 종전 이름 규칙과 같다(re-key 없음).
    from kortravelmap.core.ids import make_feature_id

    assert bundle.feature.feature_id == make_feature_id(
        bjd_code=None,
        kind="place",
        category=BEACH_CATEGORY,
        source_type=f"python-khoa-api:{DATASET_KEY_BEACHES}",
        source_natural_key="경포::강원::강릉시",
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("경포", "경포해수욕장"),
        ("해운대해수욕장", "해운대해수욕장"),
        ("통합테스트 해수욕장", "통합테스트 해수욕장"),
        ("망상해변", "망상해변"),
        ("송정비치", "송정비치"),
        ("Haeundae Beach", "Haeundae Beach"),
        ("해변가", "해변가해수욕장"),
        ("해변공원", "해변공원해수욕장"),
        ("송정(구덕포)", "송정해수욕장(구덕포)"),
        ("망상해변(동해)", "망상해변(동해)"),
        ("T32C 전환검증 해수욕장 1", "T32C 전환검증 해수욕장 1"),
    ],
)
def test_beach_display_name(source: str, expected: str) -> None:
    from kortravelmap.providers.khoa import beach_display_name

    assert beach_display_name(source) == expected


@pytest.mark.unit
def test_sparse_row_drops_placeholder_link_and_keeps_old_hash_shape() -> None:
    bundle = beaches_to_bundles([_SPARSE], fetched_at=_now())[0]
    facility = bundle.feature.detail.facility_info  # type: ignore[union-attr]
    # 링크가 "없음"이면 사이트 이름도 연결이 아니다 → 담을 안내가 없어 키째 없다.
    assert "visitor_info" not in facility
    raw = bundle.source_record.raw_data
    assert raw["link_url"] == "없음"  # 원문은 raw에 그대로
    for key in ("beach_width_m", "beach_length_m", "emergency_contact"):
        assert key not in raw  # 값 없는 새 키는 raw에 넣지 않는다


@pytest.mark.unit
def test_every_row_rehashes_once_so_display_name_reaches_stored_features() -> None:
    """새 필드가 모두 빈 행도 hash가 바뀌어야 한다 — 아니면 저장된 "경포"가 영원히 "경포"다.

    ADR-129 전 변환기가 만든 raw(=저장된 원본)와 지금 raw를 견준다. 변환 판
    (``map_projection``)이 들어가 hash가 달라지므로 적재가 그 행을 다시 쓰고, 다시 쓴 Feature
    이름은 접미사가 붙은 이름이다.
    """
    from dataclasses import replace

    from kortravelmap.core.ids import make_payload_hash
    from kortravelmap.providers.khoa import BEACH_PROJECTION_VERSION

    bare = replace(_SPARSE, link_url=None, link_name=None)  # 새 필드 전부 없음
    bundle = beaches_to_bundles([bare], fetched_at=_now())[0]
    stored_before_adr129 = {
        "name": "강문",
        "sido_name": "강원",
        "gugun_name": "강릉시",
        "beach_kind": None,
        "image_url": None,
        "latitude": "37.7966",
        "longitude": "128.919",
    }
    raw = bundle.source_record.raw_data
    assert raw == {**stored_before_adr129, "map_projection": BEACH_PROJECTION_VERSION}
    assert bundle.source_record.raw_payload_hash != make_payload_hash(stored_before_adr129)
    assert bundle.feature.name == "강문해수욕장"
    assert "visitor_info" not in bundle.feature.detail.facility_info  # type: ignore[union-attr]


@pytest.mark.unit
def test_placeholder_text_is_not_shown() -> None:
    from dataclasses import replace

    row = replace(_GYEONGPO, emergency_contact="없음", beach_kind="없음")
    bundle = beaches_to_bundles([row], fetched_at=_now())[0]
    facility = bundle.feature.detail.facility_info  # type: ignore[union-attr]
    beach = facility["visitor_info"]["beach"]
    assert "emergency_contact" not in beach
    assert "characteristics" not in beach
    assert "beach_kind" not in facility
    assert bundle.source_record.raw_data["emergency_contact"] == "없음"  # 원문은 raw에


@pytest.mark.unit
def test_nonpositive_size_is_unknown_not_zero() -> None:
    from dataclasses import replace

    row = replace(_GYEONGPO, beach_width_m=0.0, beach_length_m=-1.0)
    detail = beaches_to_bundles([row], fetched_at=_now())[0].feature.detail
    info = detail.facility_info["visitor_info"]  # type: ignore[union-attr]
    assert "width_m" not in info["beach"]
    assert "length_m" not in info["beach"]


@pytest.mark.unit
@pytest.mark.parametrize("sido_name", ["강원", "강원특별자치도", "부산", "인천"])
def test_display_suffix_does_not_depend_on_sido(sido_name: str) -> None:
    """강원도 "해수욕장" 접미(리뷰 낮음, ADR-129 결정 4 근거 절).

    원천 ``sido_name``은 약칭("강원")이고 "해변"/"해수욕장" 구분을 주지 않는다. 강원 현지 표기는
    섞여 있다(2026-11-30 prod: 강원 해양수산부 86건 중 최근접 TourAPI 이름 "…해변" 64·"…해수욕장"
    20) — 일괄 개명 고시를 찾지 못해 시도로 규칙을 가르지 않고 원천 서비스명·법정 지정 명칭
    ("해수욕장")을 붙인다. 원천 이름이 이미 "해변"으로 끝나면 그대로다.
    """
    from dataclasses import replace

    row = replace(_GYEONGPO, sido_name=sido_name)
    assert beaches_to_bundles([row], fetched_at=_now())[0].feature.name == "경포해수욕장"
    ended = replace(_GYEONGPO, name="망상해변", sido_name=sido_name)
    assert beaches_to_bundles([ended], fetched_at=_now())[0].feature.name == "망상해변"


#: 변환 판 → 고정 입력(아래 ``_PROJECTION_PROBES``)의 변환 결과 지문(리뷰 낮음 — "판 번호를 강제").
#: 판(``BEACH_PROJECTION_VERSION``)은 ``raw_data["map_projection"]``에 실려 모든 행의 payload hash를
#: 바꾼다 — 원천 값이 같아도 변환 결과가 바뀌면 판을 올려야 저장된 Feature가 다시 쓰인다
#: (판을 잊으면 새 필드가 빈 행은 영원히 옛 변환이다). 변환이 바뀌면 이 시험이 실패한다: 판을
#: 올리고 **새 줄을 더한다**(옛 줄은 지우거나 고치지 않는다 — 판마다 지문이 다른 것도 시험한다).
_PROJECTION_FINGERPRINTS: dict[str, str] = {
    "mof-beach-v1": "c23f016065ffca834f6fb4db462c0d76768166a74c5e5acf5630812715b2c58d",
}
_PROJECTION_PROBES = (
    _GYEONGPO,
    _SPARSE,
    _Beach(
        name="송정(구덕포)",
        sido_name="부산",
        gugun_name="해운대구",
        latitude=None,
        longitude=None,
        beach_kind="없음",
        image_url="http://example.test/a.jpg",
        beach_width_m=0.0,
        beach_length_m=1200.5,
        link_url="www.example.test",
        link_name="없음",
        emergency_contact="미상",
    ),
    _Beach(
        name="망상해변",
        sido_name="강원",
        gugun_name=None,
        latitude=37.59,
        longitude=129.09,
        beach_kind="  모래  ",
        image_url=None,
        beach_width_m=150_000.0,
        beach_length_m=None,
        link_url="https://www.dh.go.kr/tour/",
        link_name="  동해시 관광  ",
        emergency_contact="동해시보건소(033-530-2000)",
    ),
)


def _projection_fingerprint() -> str:
    """고정 입력의 변환 결과(Feature 전체 — 시각 필드·None 제외, raw는 판을 뺀 원문)의 hash."""
    import hashlib
    import json

    out = []
    for bundle in beaches_to_bundles(
        _PROJECTION_PROBES, fetched_at=datetime(2026, 11, 30, tzinfo=KST)
    ):
        raw = {k: v for k, v in bundle.source_record.raw_data.items() if k != "map_projection"}
        feature = bundle.feature.model_dump(
            mode="json", exclude_none=True, exclude={"created_at", "updated_at"}
        )
        out.append({"feature": feature, "raw": raw})
    encoded = json.dumps(out, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@pytest.mark.unit
def test_projection_version_is_bumped_when_the_conversion_changes() -> None:
    from kortravelmap.providers.khoa import BEACH_PROJECTION_VERSION

    versions = list(_PROJECTION_FINGERPRINTS)
    assert versions[-1] == BEACH_PROJECTION_VERSION, "현재 판은 지문 표의 마지막 줄이다"
    assert len(set(_PROJECTION_FINGERPRINTS.values())) == len(versions), (
        "판을 올렸는데 변환 결과가 같다 — 판을 올릴 이유가 없거나 지문을 갱신하지 않았다"
    )
    observed = _projection_fingerprint()
    assert observed == _PROJECTION_FINGERPRINTS[BEACH_PROJECTION_VERSION], (
        "해양수산부 해수욕장 변환 결과가 바뀌었다. BEACH_PROJECTION_VERSION을 올리고"
        "(예: mof-beach-v2) "
        f"이 표에 새 줄 {{'<새 판>': '{observed}'}}을 더하라 — 판을 올리지 않으면 이미 저장된 행은 "
        "payload hash가 같아 다시 쓰이지 않는다(ADR-129 결정 3)."
    )
