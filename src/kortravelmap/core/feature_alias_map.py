"""기존 Map 경로 호환. 구현과 분류 규칙은 Common 1.10.0에서 관리한다."""

from kortravelcommon.feature.alias_map import (
    FEATURE_ALIAS_KINDS,
    FEATURE_ALIAS_MAP_VERSION,
    MAX_FEATURE_ALIAS_LENGTH,
    FeatureAliasMapRowV1,
    feature_alias_leaf_digest,
    feature_alias_map_merkle_root,
    validate_canonical_feature_uuid,
    validate_feature_alias,
    validate_feature_alias_kind,
)

__all__ = [
    "FEATURE_ALIAS_KINDS",
    "FEATURE_ALIAS_MAP_VERSION",
    "FeatureAliasMapRowV1",
    "MAX_FEATURE_ALIAS_LENGTH",
    "feature_alias_leaf_digest",
    "feature_alias_map_merkle_root",
    "validate_canonical_feature_uuid",
    "validate_feature_alias",
    "validate_feature_alias_kind",
]
