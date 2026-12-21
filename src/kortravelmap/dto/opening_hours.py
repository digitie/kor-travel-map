"""기존 Map 경로 호환. 구현과 분류 규칙은 Common 1.10.0에서 관리한다."""

from kortravelcommon.feature.dto.opening_hours import (
    FeatureOpeningHours,
    OpeningHours,
    OpeningPeriod,
    OpeningTime,
    SpecialOpeningDay,
    StoredHours,
    opening_status,
)

__all__ = [
    "FeatureOpeningHours",
    "OpeningHours",
    "OpeningPeriod",
    "OpeningTime",
    "SpecialOpeningDay",
    "StoredHours",
    "opening_status",
]
