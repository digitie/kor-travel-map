"""관광사진 갤러리 사진 ↔ 공개 place 매칭(ADR-130 결정 5·6, 규칙 ``gallery-title-region-v1``).

한국관광공사 관광사진(``PhotoGalleryService1``) 응답에는 TourAPI 장소 ``contentid``와 잇는 필드가
없다(``galContentId``는 갤러리 자체 id). 그래서 **제목·촬영장소 텍스트**로만 잇고, 오매칭을 막으려고
조건 하나라도 어긋나거나 모호하면 담지 않는다(fail-closed).

이 모듈은 순수 함수다 — 이름 접기 키(공백·대소문자·NFC·끝 괄호)는 DB가 검색과 같은 SQL로 계산해
넘기고(``infra.place_gallery_repo``), 여기서는 지역·모호성·인물 판정만 한다.

규칙(전부 만족할 때만 붙인다)

0. 후보 place의 분류가 관광지 계열(:data:`GALLERY_CANDIDATE_CATEGORY_PREFIXES` — Tier 1
   ``01`` 관광과 ``0303`` 자연휴양림)이다. 음식점(``02``)·숙박 업소(휴양림 밖 ``03``)·생활편의
   등은 후보가 아니다 —
   MOIS 인허가 음식점·숙박업소가 관광지와 같은 이름을 흔히 쓰고("OO계곡"·"OO해변"), 그런 업소에
   관광사진을 붙이면 장소 안내가 틀린다(DB가 후보를 고를 때 거른다).
1. 제목 접기 키 = place 이름 접기 키(정확히 같음 — DB가 고른 후보가 이미 그렇다).
2. 촬영장소에 시도가 있다(없으면 담지 않는다). 그 시도 = place 주소 시도. 촬영장소에 시군구가
   있으면 그것도 같다("수원시"는 "수원시 팔달구"와 맞는다).
3. 지역이 맞는 후보가 하나이거나, 여럿이면 모두 서로 :data:`GALLERY_SAME_PLACE_RADIUS_M` 안이다
   (원천별로 따로 실린 같은 장소). 그보다 멀면 모호다.
4. 키워드에 인물 낱말(:data:`GALLERY_PERSON_KEYWORDS`)이 없다 — 이용 제한(인격권)상 인물이 주제인
   사진은 장소 안내에 쓰지 않는다.

place 하나에 붙이는 사진은 :func:`image_identity_key`로 같은 사진을 한 번만 센다(같은 사진이 TourAPI
CMS의 ``cms/resource``·``cms2/website`` 두 경로로 실린다).
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final, Literal
from urllib.parse import urlsplit

from kortravelmap.core.address import normalize_korean_text
from kortravelmap.core.curation_address import parse_address_hint

__all__ = [
    "GALLERY_CANDIDATE_CATEGORY_PREFIXES",
    "GALLERY_MATCH_RULE",
    "GALLERY_MAX_IMAGES_PER_FEATURE",
    "GALLERY_PERSON_KEYWORDS",
    "GALLERY_SAME_PLACE_RADIUS_M",
    "GalleryCandidate",
    "GalleryImageMatch",
    "GalleryMatchResult",
    "GalleryPhoto",
    "GallerySkipReason",
    "gallery_candidate_category_patterns",
    "image_identity_key",
    "match_gallery_photos",
]

GALLERY_MATCH_RULE: Final = "gallery-title-region-v1"
"""매칭 규칙 판 — 규칙이 바뀌면 올린다(저장 행의 ``match_rule``). 규칙 0(분류)은 첫 배포 전에 v1에
더했다(배포된 v1 행이 없다)."""

GALLERY_CANDIDATE_CATEGORY_PREFIXES: Final[tuple[str, ...]] = ("01", "0303")
"""후보로 보는 place 분류 코드 앞자리(규칙 0) — Tier 1 ``01`` 관광 전체와 ``0303`` 자연휴양림.

빠지는 것: ``02`` 음식, 휴양림 밖 ``03`` 숙박(호텔·모텔·펜션·게스트하우스·리조트·캠핑장·
대피소 — 인허가 업소가 대부분이다), ``04`` 온천·사우나(TourAPI ``EX050100``이 사우나 업소를
함께 싣는다), ``05``~``07``."""

GALLERY_SAME_PLACE_RADIUS_M: Final = 300.0
"""같은 이름·지역 후보가 여럿일 때 "같은 장소"로 보는 최대 거리(모든 쌍)."""

GALLERY_MAX_IMAGES_PER_FEATURE: Final = 5
"""place 하나에 붙이는 갤러리 사진 상한(촬영월 최신순)."""

GALLERY_PERSON_KEYWORDS: Final[frozenset[str]] = frozenset(
    {"인물", "사람", "모델", "남성", "여성", "어린이", "아이", "가족", "연인", "커플"}
)
"""키워드에 이 낱말이 있으면 담지 않는다(이용 제한: 명예훼손·인격권 침해 금지)."""

GallerySkipReason = Literal[
    "person", "no_title", "no_region", "no_candidate", "region_mismatch", "ambiguous"
]


@dataclass(frozen=True, slots=True)
class GalleryPhoto:
    """갤러리 사진 1건(``galleryList1`` 행 — 제목별 대표 사진)."""

    content_id: str
    title: str
    image_url: str
    photographer: str | None
    photography_month: str | None
    photography_location: str | None
    keywords: tuple[str, ...]
    modified_at: datetime | None
    raw: Mapping[str, Any] = field(repr=False)


@dataclass(frozen=True, slots=True)
class GalleryCandidate:
    """제목 접기 키가 같은 공개 place 1곳(DB가 고른 후보)."""

    feature_id: str
    name: str
    address: Mapping[str, Any] | None
    lon: float | None
    lat: float | None


@dataclass(frozen=True, slots=True)
class GalleryImageMatch:
    """저장할 행 1개(place 1곳 × 사진 1장)."""

    feature_id: str
    photo: GalleryPhoto
    position: int
    evidence: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class GalleryMatchResult:
    matches: tuple[GalleryImageMatch, ...]
    skipped: Mapping[str, int]
    matched_photos: int

    @property
    def matched_features(self) -> int:
        return len({match.feature_id for match in self.matches})


def _region(value: str | None) -> tuple[str | None, str | None]:
    hint = parse_address_hint(value)
    if hint is None:
        return None, None
    return hint.sido, hint.sigungu


def _feature_region(address: Mapping[str, Any] | None) -> tuple[str | None, str | None]:
    """place 주소의 (시도, 시군구). 필드끼리 시도가 어긋나면 (None, None) — 판정하지 않는다."""
    if not address:
        return None, None
    sidos: set[str] = set()
    sigungus: set[str] = set()
    for key in ("road", "legal", "admin"):
        sido, sigungu = _region(address.get(key) if isinstance(address.get(key), str) else None)
        if sido:
            sidos.add(sido)
        if sigungu:
            sigungus.add(sigungu)
    sido_name = address.get("sido_name")
    sigungu_name = address.get("sigungu_name")
    if isinstance(sido_name, str):
        structured = f"{sido_name} {sigungu_name}" if isinstance(sigungu_name, str) else sido_name
        name_sido, name_sigungu = _region(structured)
        if name_sido:
            sidos.add(name_sido)
        if name_sigungu:
            sigungus.add(name_sigungu)
    if len(sidos) != 1:
        return None, None
    return next(iter(sidos)), (next(iter(sigungus)) if len(sigungus) == 1 else None)


def _sigungu_compatible(expected: str, actual: str | None) -> bool:
    if actual is None:
        return False
    return expected == actual or actual.startswith(expected + " ") or expected.startswith(
        actual + " "
    )


def _distance_m(a: GalleryCandidate, b: GalleryCandidate) -> float | None:
    if a.lon is None or a.lat is None or b.lon is None or b.lat is None:
        return None
    lat1, lat2 = math.radians(a.lat), math.radians(b.lat)
    dlat = lat2 - lat1
    dlon = math.radians(b.lon - a.lon)
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * 6_371_008.8 * math.asin(min(1.0, math.sqrt(h)))


def _spread_m(candidates: Sequence[GalleryCandidate]) -> float | None:
    """후보 모든 쌍의 최대 거리(좌표 없는 후보가 있으면 None — 판정 불가)."""
    worst = 0.0
    for index, left in enumerate(candidates):
        for right in candidates[index + 1 :]:
            distance = _distance_m(left, right)
            if distance is None:
                return None
            worst = max(worst, distance)
    return worst


def gallery_candidate_category_patterns() -> list[str]:
    """SQL ``LIKE ANY`` 패턴(분류 코드는 숫자뿐이라 escape가 필요 없다)."""
    for prefix in GALLERY_CANDIDATE_CATEGORY_PREFIXES:
        if not prefix.isdigit():
            raise ValueError(f"분류 앞자리는 숫자여야 한다: {prefix!r}")
    return [f"{prefix}%" for prefix in GALLERY_CANDIDATE_CATEGORY_PREFIXES]


#: TourAPI 이미지 CMS 호스트 — 같은 사진이 경로만 달리 실린다.
_TOURAPI_IMAGE_HOSTS: Final[frozenset[str]] = frozenset({"tong.visitkorea.or.kr"})
#: ``/cms/resource/<끝 두 자리>/<id>_image<n>_<m>.<ext>``(TourAPI 장소 이미지·썸네일)와
#: ``/cms2/website/<끝 두 자리>/<id>.<ext>``(관광사진 갤러리)는 같은 CMS id를 쓴다.
_TOURAPI_IMAGE_PATH: Final = re.compile(
    r"^/cms2?/(?:resource|website)/\d+/(?P<id>\d+)(?:_image\d+_\d+)?\.[A-Za-z0-9]+$"
)


def image_identity_key(url: str) -> str:
    """같은 사진을 가리키는 URL을 하나로 접는 키(가능한 범위만).

    - TourAPI CMS(``tong.visitkorea.or.kr``)의 ``cms/resource``·``cms2/website`` 경로는 파일 이름의
      CMS id로 접는다(원본 ``_image2_1``·썸네일 ``_image3_1``도 같은 사진이다).
    - 그 밖은 scheme(http/https)·호스트 대소문자만 무시하고 경로·query를 그대로 쓴다 — 내용 해시는
      이미지를 받아야 하므로 하지 않는다(원본 URL 참조만, ADR-130 결정 8).
    """
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower()
    if host in _TOURAPI_IMAGE_HOSTS:
        matched = _TOURAPI_IMAGE_PATH.fullmatch(parts.path)
        if matched is not None:
            return f"{host}#cms:{matched.group('id')}"
    query = f"?{parts.query}" if parts.query else ""
    return f"{host}{parts.path}{query}"


def _has_person_keyword(photo: GalleryPhoto) -> bool:
    return any(
        (normalize_korean_text(keyword) or "") in GALLERY_PERSON_KEYWORDS
        for keyword in photo.keywords
    )


def _sort_key(photo: GalleryPhoto) -> tuple[str, str]:
    # 촬영월 최신순, 같으면 갤러리 id 순(결정적).
    return (photo.photography_month or "000000", photo.content_id)


def match_gallery_photos(
    photos: Sequence[GalleryPhoto],
    title_keys: Sequence[str | None],
    candidates: Mapping[int, Sequence[GalleryCandidate]],
) -> GalleryMatchResult:
    """사진마다 붙일 place를 고른다 → place마다 최대 :data:`GALLERY_MAX_IMAGES_PER_FEATURE`장.

    ``title_keys[i]``·``candidates[i]``는 ``photos[i]``의 제목 접기 키와 그 키가 같은 공개 place
    후보다(DB 계산). 결과는 입력 순서와 무관하게 결정적이다.
    """
    if len(title_keys) != len(photos):
        raise ValueError("title_keys는 photos와 길이가 같아야 한다")
    skipped: Counter[str] = Counter()
    per_feature: dict[str, list[tuple[GalleryPhoto, dict[str, Any]]]] = {}
    matched_photos = 0
    for index, photo in enumerate(photos):
        if _has_person_keyword(photo):
            skipped["person"] += 1
            continue
        title_key = title_keys[index]
        if not title_key:
            skipped["no_title"] += 1
            continue
        sido, sigungu = _region(photo.photography_location)
        if sido is None:
            skipped["no_region"] += 1
            continue
        found = list(candidates.get(index, ()))
        if not found:
            skipped["no_candidate"] += 1
            continue
        in_region = []
        for candidate in found:
            feature_sido, feature_sigungu = _feature_region(candidate.address)
            if feature_sido != sido:
                continue
            if sigungu is not None and not _sigungu_compatible(sigungu, feature_sigungu):
                continue
            in_region.append(candidate)
        if not in_region:
            skipped["region_mismatch"] += 1
            continue
        in_region.sort(key=lambda candidate: candidate.feature_id)
        spread = _spread_m(in_region)
        if len(in_region) > 1 and (spread is None or spread > GALLERY_SAME_PLACE_RADIUS_M):
            skipped["ambiguous"] += 1
            continue
        matched_photos += 1
        evidence = {
            "rule": GALLERY_MATCH_RULE,
            "title_key": title_key,
            "location_sido": sido,
            "location_sigungu": sigungu,
            "candidates_by_name": len(found),
            "candidates_in_region": len(in_region),
            "candidate_spread_m": None if spread is None else round(spread, 1),
            "matched_feature_ids": [candidate.feature_id for candidate in in_region],
            "raw": dict(photo.raw),
        }
        for candidate in in_region:
            per_feature.setdefault(candidate.feature_id, []).append((photo, evidence))
    matches: list[GalleryImageMatch] = []
    for feature_id in sorted(per_feature):
        rows = sorted(per_feature[feature_id], key=lambda pair: _sort_key(pair[0]), reverse=True)
        seen_images: set[str] = set()
        position = 0
        for photo, evidence in rows:
            identity = image_identity_key(photo.image_url)
            if identity in seen_images:
                continue
            seen_images.add(identity)
            matches.append(
                GalleryImageMatch(
                    feature_id=feature_id, photo=photo, position=position, evidence=evidence
                )
            )
            position += 1
            if position >= GALLERY_MAX_IMAGES_PER_FEATURE:
                break
    return GalleryMatchResult(
        matches=tuple(matches), skipped=dict(skipped), matched_photos=matched_photos
    )
