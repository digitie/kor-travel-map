"""``kortravelmap.core.wikipedia_match`` — 위키백과 판정 규칙 판·판정 방법 강도·근거 상한(ADR-131).

판정 기록(``infra.wikipedia_repo``)과 판정 규칙(``providers.wikipedia``)이 함께 쓰는 값이라 의존
방향(``core → infra → providers``)의 아래쪽인 여기에 둔다. 규칙 본문은 ``providers.wikipedia``다.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from typing import Any, Final, Literal

__all__ = [
    "EVIDENCE_MAX_BYTES",
    "MATCH_METHOD_STRENGTH",
    "PUBLIC_MATCH_METHODS",
    "WIKIPEDIA_MATCH_RULE_VERSION",
    "MatchMethod",
    "bound_evidence",
    "resolve_qid_conflict",
]

WIKIPEDIA_MATCH_RULE_VERSION: Final = "wikipedia-match-v2"
"""매칭 규칙 판. 규칙을 바꾸면 올린다 — 다른 판의 판정은 재판정 대상이고 공개 읽기에서 빠진다."""

MatchMethod = Literal["identifier", "exact_name"]
"""``matched`` 판정의 방법 — 식별자(국가유산 P14061) 일치 또는 정규화 이름 정확 일치."""

MATCH_METHOD_STRENGTH: Final[Mapping[str, int]] = {"identifier": 2, "exact_name": 1}
"""QID 충돌 때의 판정 강도 — 식별자 일치가 정확 이름 일치를 이긴다. 같으면 둘 다 모호하다."""

PUBLIC_MATCH_METHODS: Final[tuple[MatchMethod, ...]] = ("identifier", "exact_name")
"""공개 읽기가 내는 판정 방법(내부 테스트 단계 — 식별자·정확 일치만, ADR-131 §4)."""

EVIDENCE_MAX_BYTES: Final = 32_000
"""``evidence`` jsonb 상한(UTF-8 바이트). DB CHECK(65,536)보다 작게 잘라 저장이 막히지 않게 한다."""


def resolve_qid_conflict(
    new_method: str, contender_methods: Iterable[str]
) -> Literal["take", "conflict", "yield"]:
    """같은 QID를 노리는 다른 장소들(``contender_methods`` — 판정 방법)과 겨룬다(한 문서 = 한 장소).

    - 새 판정이 모두보다 강하면 ``take`` — 가져가고, 맞붙던 행은 ``ambiguous(qid_taken)``.
    - 가장 강한 상대와 같으면 ``conflict`` — 새 것과 그 수준의 ``matched`` 행 모두 ``ambiguous``
      (``qid_conflict``). 두 장소가 한 문서에 똑같이 그럴듯하면 그것 자체가 모호함이다.
    - 더 약하면 ``yield`` — 새 것만 ``ambiguous(qid_taken)``.

    강도는 :data:`MATCH_METHOD_STRENGTH`(식별자 > 정확 일치). 모르는 방법은 가장 약하다(0).
    """
    strongest = max((MATCH_METHOD_STRENGTH.get(m, 0) for m in contender_methods), default=None)
    if strongest is None:
        return "take"
    mine = MATCH_METHOD_STRENGTH.get(new_method, 0)
    if mine > strongest:
        return "take"
    if mine == strongest:
        return "conflict"
    return "yield"


def bound_evidence(
    evidence: Mapping[str, Any], max_bytes: int = EVIDENCE_MAX_BYTES
) -> dict[str, Any]:
    """``evidence``가 상한을 넘으면 뒤쪽 후보부터 덜어 낸다(``candidates_truncated`` 표시)."""
    bounded = dict(evidence)
    candidates = list(bounded.get("candidates") or [])

    def size() -> int:
        return len(json.dumps(bounded, ensure_ascii=False, sort_keys=True).encode())

    while size() > max_bytes and candidates:
        candidates.pop()
        bounded["candidates"] = candidates
        bounded["candidates_truncated"] = True
    if size() > max_bytes:
        raise ValueError("위키백과 판정 근거가 상한을 넘는다(후보를 모두 덜어도)")
    return bounded
