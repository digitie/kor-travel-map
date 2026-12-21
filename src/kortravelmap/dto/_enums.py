"""기존 Map 경로 호환. 구현과 분류 규칙은 Common 1.10.0에서 관리한다."""

from kortravelcommon.feature.dto._enums import (
    FeatureKind,
    FeatureLifecycleState,
    FeaturePublicationState,
    FeatureQualityState,
    ForecastStyle,
    PriceDomain,
    SourceRole,
    TimelineBucket,
    WeatherDomain,
)

__all__ = [
    "FeatureKind",
    "FeatureLifecycleState",
    "FeaturePublicationState",
    "FeatureQualityState",
    "ForecastStyle",
    "PriceDomain",
    "SourceRole",
    "TimelineBucket",
    "WeatherDomain",
]
