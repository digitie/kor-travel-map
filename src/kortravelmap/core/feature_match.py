"""지도 조회 선택자 ``match``/``exclude`` 값 객체와 파서 (ADR-134).

선택자는 ``<kind>`` 또는 ``<kind>:<8자리 카탈로그 코드>``다. 코드는 그 하위 분류 전체를 뜻하고
코드 체계(``AABBCCDD``)의 접두로 판정한다(:func:`kortravelmap.category.category_subtree_prefix`).
``match``끼리는 OR, ``exclude``가 우선한다. 정규화는 **중복 제거와 코드포인트 순 정렬뿐**이고
선택자 원문을 바꾸지 않는다 — 정규화된 목록이 곧 응답 echo(``meta.feature_match``)다.

이 모듈은 문법·의미 검증만 한다. HTTP 422 변환은 API 경계(``kortravelmap.api``)가, SQL 바인드
변환은 ``kortravelmap.infra.feature_repo.feature_match_binds``가 맡는다. 설계 정본은
``docs/architecture/feature-match-selectors.md``.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from kortravelmap.category import category_subtree_prefix
from kortravelmap.dto import FeatureKind

__all__ = [
    "MAX_FEATURE_MATCH_SELECTORS",
    "MAX_FEATURE_MATCH_SELECTOR_LENGTH",
    "FeatureMatch",
    "FeatureMatchError",
    "FeatureSelector",
    "parse_feature_match",
]

#: ``match``·``exclude`` 각각의 상한(중복 제거 뒤).
MAX_FEATURE_MATCH_SELECTORS: Final[int] = 16
#: 선택자 원문 길이 상한 — 가장 긴 문법(kind 16자 + ``:`` + 코드 8자리). 이보다 긴 값은 문법을 보기
#: 전에 거절해 원문을 ``details``에 되돌려 주지 않는다(``place_attribute_params``와 같은 방식).
MAX_FEATURE_MATCH_SELECTOR_LENGTH: Final[int] = 25

# 값을 다듬지 않는다(앞뒤 공백도 문법 오류). ``\d``는 유니코드 숫자까지 받으므로 ``[0-9]``를 쓴다.
_SELECTOR_RE: Final[re.Pattern[str]] = re.compile(r"([a-z]{1,16})(?::([0-9]{8}))?")
_KNOWN_KINDS: Final[frozenset[str]] = frozenset(kind.value for kind in FeatureKind)


class FeatureMatchError(ValueError):
    """선택자 검증 실패. ``details``는 422 problem 본문의 ``details``가 된다."""

    def __init__(self, message: str, *, details: dict[str, object]) -> None:
        super().__init__(message)
        self.message = message
        self.details = details


@dataclass(frozen=True, slots=True)
class FeatureSelector:
    """검증을 마친 선택자 하나.

    ``prefix``는 코드가 있을 때 그 하위 분류 접두, kind 전체 선택자면 ``None``이다.
    """

    raw: str
    kind: str
    category: str | None
    prefix: str | None


@dataclass(frozen=True, slots=True)
class FeatureMatch:
    """정규화된 선택자 집합(각 목록은 원문 기준 중복 없음·코드포인트 순)."""

    match: tuple[FeatureSelector, ...]
    exclude: tuple[FeatureSelector, ...]

    @property
    def effective_kinds(self) -> frozenset[str] | None:
        """``match``가 가리키는 kind 집합. ``match``가 없으면 ``None``(kind 제한 없음).

        ``exclude``는 넓히지도 좁히지도 않는다 — cluster SQL 갈래 판정(§3.5)이 쓴다.
        """
        if not self.match:
            return None
        return frozenset(selector.kind for selector in self.match)

    def echo(self) -> dict[str, list[str]]:
        """응답 ``meta.feature_match`` 값 — 정규화된 원문 목록."""
        return {
            "match": [selector.raw for selector in self.match],
            "exclude": [selector.raw for selector in self.exclude],
        }


def _normalized(values: Sequence[str] | None) -> list[str]:
    return sorted(set(values)) if values else []


def _parse_one(raw: str) -> tuple[str, str | None] | None:
    matched = _SELECTOR_RE.fullmatch(raw)
    if matched is None:
        return None
    return matched.group(1), matched.group(2)


def parse_feature_match(
    match: Sequence[str] | None,
    exclude: Sequence[str] | None,
) -> FeatureMatch | None:
    """``match``·``exclude`` 원문을 검증·정규화한다. 둘 다 없으면 ``None``.

    검사 순서: 개수(중복 제거 뒤, 각 16) → 길이(25자) → 문법 → kind → 카탈로그 코드. 개수·길이
    실패는 어느 파라미터인지(``parameter``)와 상한만, 그 뒤 단계는 그 단계의 값 전부를
    ``details``에 싣고 :class:`FeatureMatchError`를 낸다. 카탈로그에 있는 코드는
    활성·비활성을 모두 받는다. 깊이 0(``00000000``)과 카탈로그 밖 코드(``99000000`` 포함)는
    ``unknown_categories``다.
    """
    if match is None and exclude is None:
        return None
    match_raw = _normalized(match)
    exclude_raw = _normalized(exclude)
    for parameter, values in (("match", match_raw), ("exclude", exclude_raw)):
        if len(values) > MAX_FEATURE_MATCH_SELECTORS:
            raise FeatureMatchError(
                f"{parameter}는 최대 {MAX_FEATURE_MATCH_SELECTORS}개까지 지정할 수 "
                "있습니다(중복 제거 뒤).",
                details={
                    "parameter": parameter,
                    "max_items": MAX_FEATURE_MATCH_SELECTORS,
                    "received": len(values),
                },
            )
    for parameter, values in (("match", match_raw), ("exclude", exclude_raw)):
        if any(len(value) > MAX_FEATURE_MATCH_SELECTOR_LENGTH for value in values):
            raise FeatureMatchError(
                f"{parameter} 선택자가 너무 깁니다.",
                details={"parameter": parameter, "max_length": MAX_FEATURE_MATCH_SELECTOR_LENGTH},
            )
    every = sorted(set(match_raw) | set(exclude_raw))
    parsed: dict[str, tuple[str, str | None]] = {}
    invalid: list[str] = []
    for raw in every:
        result = _parse_one(raw)
        if result is None:
            invalid.append(raw)
        else:
            parsed[raw] = result
    if invalid:
        raise FeatureMatchError(
            "선택자 문법은 <kind> 또는 <kind>:<8자리 분류 코드>입니다.",
            details={"invalid_selectors": invalid},
        )
    unknown_kinds = sorted({kind for kind, _ in parsed.values() if kind not in _KNOWN_KINDS})
    if unknown_kinds:
        raise FeatureMatchError(
            "알 수 없는 feature kind입니다.",
            details={"unknown_kinds": unknown_kinds},
        )
    prefixes: dict[str, str] = {}
    unknown_categories: set[str] = set()
    for _, category in parsed.values():
        if category is None or category in prefixes:
            continue
        try:
            prefixes[category] = category_subtree_prefix(category)
        except ValueError:
            unknown_categories.add(category)
    if unknown_categories:
        raise FeatureMatchError(
            "알 수 없는 분류 코드입니다(카탈로그에 없거나 하위 분류가 정의되지 않은 코드).",
            details={"unknown_categories": sorted(unknown_categories)},
        )

    def build(values: list[str]) -> tuple[FeatureSelector, ...]:
        selectors: list[FeatureSelector] = []
        for raw in values:
            kind, category = parsed[raw]
            selectors.append(
                FeatureSelector(
                    raw=raw,
                    kind=kind,
                    category=category,
                    prefix=prefixes[category] if category is not None else None,
                )
            )
        return tuple(selectors)

    return FeatureMatch(match=build(match_raw), exclude=build(exclude_raw))
