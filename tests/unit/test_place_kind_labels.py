"""수집 코드가 내는 장소 종류에 관리 화면의 한글 이름표가 있는지 본다."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from kortravelmap.providers import (
    datagokr_file_data,
    khoa,
    kor_travel_concierge,
    mcst,
    mois,
    standard_data,
    tourapi_gocamping,
    travel_content,
    visitkorea_attractions,
)

pytestmark = pytest.mark.unit

_LIB = Path(__file__).resolve().parents[2] / "packages/kor-travel-map-admin/frontend/src/lib"


def _labels() -> dict[str, str]:
    collected = (_LIB / "place-kind-label.ts").read_text(encoding="utf-8")
    chosen = (_LIB / "feature-form-options.ts").read_text(encoding="utf-8")
    options = chosen.split("PLACE_KIND_OPTIONS = [", 1)[1].split("] as const", 1)[0]
    return {
        **dict(re.findall(r'^  ([a-z_]+): "([^"]+)",$', collected, re.MULTILINE)),
        **dict(re.findall(r'value: "([a-z_]+)", label: "([^"]+)"', options)),
    }


def _collected_kinds() -> set[str]:
    return {
        *mois.PROMOTED_PLACE_KIND_BY_SLUG.values(),
        *(kind for kinds in mois._LICENSE_SUBTYPE_PLACE_KINDS.values() for kind in kinds.values()),
        mois.resolve_license_place_kind("unmapped"),
        *(spec.place_kind for spec in mcst.MCST_FILE_DATASETS.values()),
        *(spec.place_kind for spec in datagokr_file_data.DATAGOKR_FILEDATA_DATASETS.values()),
        *(value for name, value in vars(standard_data).items() if name.endswith("_PLACE_KIND")),
        *(kind for _, kind, _, _ in travel_content.PLACES.values()),
        *visitkorea_attractions._PLACE_KIND_BY_CONTENT_TYPE.values(),
        visitkorea_attractions.ATTRACTION_PLACE_KIND,
        tourapi_gocamping.GOCAMPING_PLACE_KIND,
        khoa.BEACH_PLACE_KIND,
        kor_travel_concierge._PLACE_KIND,
    }


def test_every_collected_place_kind_has_a_korean_label() -> None:
    labels = _labels()
    missing = sorted(
        kind for kind in _collected_kinds() if not re.search("[가-힣]", labels.get(kind, ""))
    )
    assert not missing, missing
