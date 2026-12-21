"""The public Map modules expose the exact Common types, not ORM subclasses."""

import json
from importlib import import_module
from pathlib import Path

import pytest

from kortravelmap.core import ids
from kortravelmap.infra import feature_identity


@pytest.mark.unit
def test_common_exports() -> None:
    from kortravelcommon import feature
    from kortravelcommon.feature import alias_map

    from kortravelmap.core import feature_alias_map

    assert feature_identity.validate_feature_ref is feature.validate_feature_ref
    assert feature_identity.FeatureIdentityRefError is feature.FeatureIdentityRefError
    assert ids.make_feature_id is feature.make_feature_id
    assert ids.make_feature_uuid is feature.make_feature_uuid
    assert feature_alias_map.FeatureAliasMapRowV1 is alias_map.FeatureAliasMapRowV1
    for name in (
        "category",
        "dto.address",
        "dto.area",
        "dto.coordinate",
        "dto.event",
        "dto.feature",
        "dto.notice",
        "dto.opening_hours",
        "dto.place",
        "dto.route",
        "dto.transport_ref",
        "dto.urls",
        "dto.visitor_info",
        "dto._time",
        "dto._enums",
    ):
        shared = import_module("kortravelcommon.feature." + name)
        local = import_module("kortravelmap." + name)
        for key in shared.__all__:
            assert getattr(local, key) is getattr(shared, key), (name, key)


@pytest.mark.unit
def test_ui_feature_kind_contract() -> None:
    from kortravelcommon.feature.dto._enums import FeatureKind

    snapshot = Path(__file__).with_name("common_feature_kinds.json")
    assert json.loads(snapshot.read_text(encoding="utf-8")) == {
        name: kind.value for name, kind in FeatureKind.__members__.items()
    }
