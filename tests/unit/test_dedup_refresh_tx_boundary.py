"""dedup refresh는 비교(순수 Python) 동안 transaction을 잡지 않는다(2026-11-29).

n150 공용 Postgres는 ``idle_in_transaction_session_timeout=10min``이다. 읽기·비교·쓰기를 한
transaction에 묶으면 비교가 10분을 넘는 순간 서버가 연결을 끊고, 다음 문장(정본 키 해석의
대량 uuid ``ANY`` 조회)이 ``ConnectionDoesNotExistError``로 죽었다(2026-11-24~28 5일 연속
``consistency_dedup_refresh`` 실패). 이 파일은 사건 순서로 그 경계를 결박한다 — 비교는 읽기
transaction이 끝난 뒤, 쓰기 transaction이 열리기 전에 돈다. 쓰기 직전 비활성화된 Feature가
든 후보는 버린다.
"""

from __future__ import annotations

from types import SimpleNamespace, TracebackType
from typing import Any

import pytest

from kortravelmap.client import AsyncKorTravelMapClient
from kortravelmap.core.dedup import DedupAdmissionRule, DedupCandidate
from kortravelmap.infra.dedup_refresh_repo import DedupRefreshScope
from kortravelmap.infra.dedup_repo import DedupQueueResult


class _Recorder:
    def __init__(self) -> None:
        self.events: list[str] = []
        self.open_tx = 0
        # 쓰기에 넘긴 진입 규칙(2026-11-30 — 재채점이 같은 규칙을 다시 적용한다).
        self.rules: list[DedupAdmissionRule] = []


def _client(recorder: _Recorder) -> AsyncKorTravelMapClient:
    class _Tx:
        async def __aenter__(self) -> None:
            recorder.open_tx += 1
            recorder.events.append("begin")

        async def __aexit__(
            self,
            exc_type: type[BaseException] | None,
            exc: BaseException | None,
            tb: TracebackType | None,
        ) -> None:
            recorder.open_tx -= 1
            recorder.events.append("commit" if exc is None else "rollback")

    class _Session:
        async def __aenter__(self) -> _Session:
            return self

        async def __aexit__(self, *_exc: object) -> None:
            return None

        def begin(self) -> _Tx:
            return _Tx()

    instance = AsyncKorTravelMapClient(object())  # type: ignore[arg-type]
    instance._session_factory = _Session  # type: ignore[assignment]  # noqa: SLF001
    return instance


def _candidate(a: str, b: str) -> DedupCandidate:
    return DedupCandidate(
        feature_id_a=a,
        feature_id_b=b,
        name_a="불국사",
        name_b="불국사",
        score=0.9,
        decision="manual_review",
        name_score=1.0,
        spatial_score=1.0,
        category_score=1.0,
    )


def _patch(
    monkeypatch: pytest.MonkeyPatch,
    recorder: _Recorder,
    *,
    candidates: list[DedupCandidate],
    eligible: set[str],
) -> list[list[DedupCandidate]]:
    enqueued: list[list[DedupCandidate]] = []

    async def _fake_list(session: Any, scope: DedupRefreshScope, **kwargs: Any) -> list[Any]:
        assert recorder.open_tx == 1
        recorder.events.append(f"read:{scope.provider}")
        return [SimpleNamespace(feature_id=scope.provider)]

    def _fake_compare(*args: Any, **kwargs: Any) -> list[DedupCandidate]:
        # 비교 동안 열린 transaction이 없어야 한다 — 이것이 이 수정의 핵심이다.
        assert recorder.open_tx == 0
        recorder.events.append("compare")
        return list(candidates)

    async def _fake_eligible(session: Any, feature_ids: list[str]) -> set[str]:
        assert recorder.open_tx == 1
        recorder.events.append("eligible")
        return {ref for ref in feature_ids if ref in eligible}

    async def _fake_enqueue(
        session: Any, kept: list[DedupCandidate], *, rule: DedupAdmissionRule
    ) -> DedupQueueResult:
        assert recorder.open_tx == 1
        recorder.events.append(f"enqueue:{len(kept)}")
        enqueued.append(list(kept))
        recorder.rules.append(rule)
        return DedupQueueResult(candidates_total=len(kept), inserted=len(kept))

    monkeypatch.setattr("kortravelmap.client.list_dedup_refresh_features", _fake_list)
    monkeypatch.setattr("kortravelmap.client.find_dedup_candidates", _fake_compare)
    monkeypatch.setattr("kortravelmap.client.find_sibling_candidates", _fake_compare)
    monkeypatch.setattr("kortravelmap.client.list_dedup_eligible_feature_ids", _fake_eligible)
    monkeypatch.setattr("kortravelmap.client.enqueue_dedup_candidates", _fake_enqueue)
    return enqueued


async def test_pair_refresh_compares_outside_any_transaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder = _Recorder()
    enqueued = _patch(
        monkeypatch,
        recorder,
        candidates=[_candidate("a1", "b1"), _candidate("a2", "b2")],
        eligible={"a1", "b1", "a2", "b2"},
    )

    result = await _client(recorder).refresh_dedup_candidates_for_scope_pair(
        DedupRefreshScope(provider="left"), DedupRefreshScope(provider="right")
    )

    assert recorder.events == [
        "begin", "read:left", "read:right", "commit",
        "compare",
        "begin", "eligible", "enqueue:2", "commit",
    ]
    assert result.queue.inserted == 2
    assert result.stale_dropped == 0
    assert [c.feature_id_a for c in enqueued[0]] == ["a1", "a2"]
    # 기본 쌍(점수·반경 없음·자동 병합 포함)의 규칙이 쓰기로 간다.
    assert recorder.rules == [DedupAdmissionRule()]


async def test_pair_refresh_hands_its_scope_rule_to_the_queue_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """반경·판정 방식·자동 병합 밴드는 큐 행에 남아 재채점이 그대로 다시 적용한다(리뷰 D2)."""
    recorder = _Recorder()
    _patch(
        monkeypatch,
        recorder,
        candidates=[_candidate("a1", "b1")],
        eligible={"a1", "b1"},
    )

    await _client(recorder).refresh_dedup_candidates_for_scope_pair(
        DedupRefreshScope(provider="left"),
        DedupRefreshScope(provider="right"),
        include_auto_merge=False,
        max_distance_m=300.0,
        match="score_or_same_name",
    )

    assert recorder.rules == [
        DedupAdmissionRule(
            match="score_or_same_name", max_distance_m=300.0, include_auto_merge=False
        )
    ]


async def test_pair_refresh_drops_candidates_whose_feature_went_away(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 비교하는 사이 b2가 비활성·삭제됐다 — 그 쌍만 버리고 나머지는 큐에 올린다.
    recorder = _Recorder()
    enqueued = _patch(
        monkeypatch,
        recorder,
        candidates=[_candidate("a1", "b1"), _candidate("a2", "b2")],
        eligible={"a1", "b1", "a2"},
    )

    result = await _client(recorder).refresh_dedup_candidates_for_scope_pair(
        DedupRefreshScope(provider="left"), DedupRefreshScope(provider="right")
    )

    assert [(c.feature_id_a, c.feature_id_b) for c in enqueued[0]] == [("a1", "b1")]
    assert result.stale_dropped == 1
    assert len(result.candidates) == 2
    assert result.as_metadata()["stale_dropped"] == 1


async def test_pair_refresh_without_candidates_opens_no_write_transaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder = _Recorder()
    enqueued = _patch(monkeypatch, recorder, candidates=[], eligible=set())

    result = await _client(recorder).refresh_dedup_candidates_for_scope_pair(
        DedupRefreshScope(provider="left"), DedupRefreshScope(provider="right")
    )

    assert recorder.events == ["begin", "read:left", "read:right", "commit", "compare"]
    assert enqueued == []
    assert result.queue == DedupQueueResult()


async def test_sibling_refresh_compares_outside_any_transaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder = _Recorder()
    _patch(
        monkeypatch,
        recorder,
        candidates=[_candidate("s1", "s2")],
        eligible={"s1", "s2"},
    )

    result = await _client(recorder).refresh_sibling_dedup_candidates(
        DedupRefreshScope(provider="mois")
    )

    assert recorder.events == [
        "begin", "read:mois", "commit",
        "compare",
        "begin", "eligible", "enqueue:1", "commit",
    ]
    assert result.queue.inserted == 1
