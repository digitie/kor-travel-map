"""방문 안내(``PlaceVisitorInfo``) 원문 정리 — provider 공용 순수 함수(ADR-126).

원문은 **가공하지 않는다**. ``<br>``은 줄바꿈으로, 나머지 태그는 걷고, HTML entity를 풀고,
줄마다 공백을 하나로 접는다. 그 밖의 재작성·요약은 하지 않는다.

여기서는 **자르지 않는다.** 상한을 넘는 원문은 :class:`~kortravelmap.dto.PlaceVisitorInfo`가 잘라
``truncated_fields``에 남긴다 — 자르는 곳이 한 군데라야 잘린 사실이 사라지지 않는다(2026-11-29).
"""

from __future__ import annotations

import re
from html import unescape
from typing import Final

from kortravelmap.dto.visitor_info import DESCRIPTION_MAX, SHORT_TEXT_MAX

__all__ = ["DESCRIPTION_MAX", "SHORT_TEXT_MAX", "clean_text", "http_url"]

_TAG_RE: Final = re.compile(r"<[^>]+>")
_BR_RE: Final = re.compile(r"<br\s*/?>", re.IGNORECASE)
_HTTP_URL_RE: Final = re.compile(r"^https?://\S+$")
_PLACEHOLDERS: Final = frozenset({"-", "--", "null", "none", "n/a"})
"""값이 아닌 자리표시. "없음"은 넣지 않는다 — 휴무 "없음"(연중무휴)·주차 "없음"처럼 뜻이 있다."""


def clean_text(value: object) -> str | None:
    """원문 → 정리한 원문(없거나 자리표시만 있으면 ``None``). 길이는 그대로 둔다."""
    if value is None:
        return None
    text = str(value)
    if not text.strip():
        return None
    text = _TAG_RE.sub("", _BR_RE.sub("\n", text))
    lines = [" ".join(unescape(line).split()) for line in text.splitlines()]
    joined = "\n".join(line for line in lines if line)
    if not joined or joined.casefold() in _PLACEHOLDERS:
        return None
    return joined


def http_url(value: object) -> str | None:
    """공백 없는 http(s) URL만 통과시킨다(그 밖은 ``None``)."""
    text = str(value or "").strip()
    if len(text) < 8 or len(text) > 2048 or not _HTTP_URL_RE.match(text):
        return None
    return text
