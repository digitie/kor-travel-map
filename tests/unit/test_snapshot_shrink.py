"""급감 가드(ADR-130 결정 3) — 직전 집합 대비 20% 넘게 줄면 교체·은퇴를 멈춘다."""

from __future__ import annotations

import pytest

from kortravelmap.core.snapshot_shrink import (
    DEFAULT_SNAPSHOT_SHRINK_GUARD,
    SnapshotShrinkGuard,
    SnapshotShrinkRefused,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("previous", "current"),
    [
        (0, 0),  # 첫 적재
        (19, 0),  # 기준 미만은 보지 않는다(작은 집합의 자연 변동)
        (100, 80),  # 정확히 20% 감소는 받는다
        (100, 100),
        (100, 150),  # 늘어난 것은 언제나 받는다
        (3133, 2507),
    ],
)
def test_accepts_within_the_ratio(previous: int, current: int) -> None:
    assert DEFAULT_SNAPSHOT_SHRINK_GUARD.refusal(previous=previous, current=current) is None
    DEFAULT_SNAPSHOT_SHRINK_GUARD.check(previous=previous, current=current)


@pytest.mark.parametrize(("previous", "current"), [(100, 79), (175, 100), (20, 0), (6115, 1000)])
def test_refuses_a_sharp_drop(previous: int, current: int) -> None:
    reason = DEFAULT_SNAPSHOT_SHRINK_GUARD.refusal(previous=previous, current=current)
    assert reason is not None
    assert f"직전 {previous}건" in reason
    with pytest.raises(SnapshotShrinkRefused) as raised:
        DEFAULT_SNAPSHOT_SHRINK_GUARD.check(previous=previous, current=current)
    assert (raised.value.previous, raised.value.current) == (previous, current)


def test_guard_rejects_nonsense_configuration_and_counts() -> None:
    with pytest.raises(ValueError, match="max_drop_ratio"):
        SnapshotShrinkGuard(max_drop_ratio=0.0)
    with pytest.raises(ValueError, match="max_drop_ratio"):
        SnapshotShrinkGuard(max_drop_ratio=1.0)
    with pytest.raises(ValueError, match="baseline_min"):
        SnapshotShrinkGuard(baseline_min=0)
    with pytest.raises(ValueError, match="음수"):
        DEFAULT_SNAPSHOT_SHRINK_GUARD.refusal(previous=-1, current=0)
