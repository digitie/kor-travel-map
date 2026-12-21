"""원천 목록이 직전보다 크게 줄면 교체·은퇴를 멈춘다(ADR-130 결정 3 — 급감 가드).

``totalCount``가 있고 페이지마다 같아도 원천 쪽 장애로 목록 자체가 잘려 올 수 있다(선언 수까지 함께
줄어든다). 그 목록을 "완전한 snapshot"으로 받으면 빠진 행이 한 번에 지워지거나 은퇴한다. 그래서
교체·은퇴 직전에 **직전 집합 대비 남는 비율**을 본다.

- 기준이 작으면(:attr:`SnapshotShrinkGuard.baseline_min` 미만) 보지 않는다 — 작은 집합의 자연 변동을
  막지 않는다.
- 원천이 진짜로 줄었으면 운영자가 그 run 한 번만 가드를 끈다(Dagster run tag — 호출자가 정한다).

이 모듈은 순수 판정과 예외만 둔다 — 세는 자리(표 교체·부재 은퇴)는 infra/client가 같은 transaction
안에서 센다.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final

from kortravelcommon.snapshot_shrink import check_snapshot_shrink

__all__ = [
    "DEFAULT_SNAPSHOT_SHRINK_GUARD",
    "SnapshotShrinkGuard",
    "SnapshotShrinkRefused",
]


class SnapshotShrinkRefused(RuntimeError):
    """새 집합이 직전보다 가드 비율 넘게 줄어 교체·은퇴를 하지 않았다(transaction은 되감긴다)."""

    def __init__(self, message: str, *, previous: int, current: int) -> None:
        super().__init__(message)
        self.previous = previous
        self.current = current


@dataclass(frozen=True, slots=True)
class SnapshotShrinkGuard:
    """급감 거부 기준."""

    max_drop_ratio: float = 0.2
    """직전 대비 이 비율 **넘게** 줄면 거부한다(0.2 = 20% 넘게 사라짐)."""
    baseline_min: int = 20
    """직전 집합이 이 수 이상일 때만 본다."""

    def __post_init__(self) -> None:
        if not 0.0 < self.max_drop_ratio < 1.0:
            raise ValueError("max_drop_ratio는 (0, 1) 범위여야 한다.")
        if self.baseline_min < 1:
            raise ValueError("baseline_min은 1 이상이어야 한다.")

    def refusal(self, *, previous: int, current: int) -> str | None:
        """거부 사유(받아들이면 ``None``).

        ``previous``는 직전 집합, ``current``는 이번에 남는 수다.
        """
        if previous < 0 or current < 0:
            raise ValueError("개수는 음수일 수 없다.")
        if previous < self.baseline_min or current >= previous:
            return None
        # 기본 비율에서 2**50 이하의 0.8*n은 정수 경계(간격 0.2)를 넘지 않는다.
        # 5의 배수는 정확한 정수로 반올림된다. 그 밖에는 기존 float 하한을 보존한다.
        if (
            type(previous) is int
            and type(current) is int
            and type(self.baseline_min) is int
            and self.baseline_min >= 1
            and type(self.max_drop_ratio) is float
            and self.max_drop_ratio == 0.2
            and previous <= 2**50
        ):
            result = check_snapshot_shrink(
                previous,
                current,
                min_previous=self.baseline_min,
                max_drop_ratio=self.max_drop_ratio,
            )
            if not result.below_floor:
                return None
            floor = result.floor
        else:
            floor = math.ceil(previous * (1.0 - self.max_drop_ratio))
            if current >= floor:
                return None
        return (
            f"직전 {previous}건 중 {previous - current}건이 빠진다 — 남는 {current}건이 "
            f"하한 {floor}건({1.0 - self.max_drop_ratio:.0%}) 미만이다. 원천 목록이 잘렸는지 "
            "확인하고, 원천이 진짜로 줄었으면 그 run 한 번만 가드를 끈다."
        )

    def check(self, *, previous: int, current: int) -> None:
        """거부 사유가 있으면 :class:`SnapshotShrinkRefused`."""
        reason = self.refusal(previous=previous, current=current)
        if reason is not None:
            raise SnapshotShrinkRefused(reason, previous=previous, current=current)


DEFAULT_SNAPSHOT_SHRINK_GUARD: Final = SnapshotShrinkGuard()
"""부가 서비스 snapshot 기본 가드 — 20% 넘게 줄면 거부, 직전 20건 미만이면 보지 않는다."""
