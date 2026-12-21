"""기존 Map 경로 호환. 구현과 분류 규칙은 Common 1.10.0에서 관리한다."""

from kortravelcommon.feature.dto._time import (
    KST,
    check_aware_datetime,
    kst_now,
)

__all__ = ["KST", "check_aware_datetime", "kst_now"]
