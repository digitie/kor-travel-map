"""Python 3.14가 ``24:00:00``을 다음 날 0시로 받아도 외부 값은 계속 거부하는지 본다."""

from __future__ import annotations

from datetime import datetime

import pytest

from kortravelmap.core.iso_datetime import parse_iso_datetime
from kortravelmap.curation_provenance import CurationProvenanceError, _aware_datetime
from kortravelmap.infra.backup import _parse_created_at
from kortravelmap.providers import visitkorea_attractions, wikipedia

pytestmark = pytest.mark.unit

_HOUR_24 = "2026-01-01T24:00:00+00:00"


@pytest.mark.parametrize(
    "value",
    [
        _HOUR_24,
        "2026-01-01 24:00",
        "2026-01-01T24",
        "20260101T240000Z",
        "2026-W01-4T24:00:00",
        "2026W014T24:00:00",
        # 구분자는 아무 글자나 된다.
        "2026-01-01-24:00:00+00:00",
        "2026-01-01\n24:00",
    ],
)
def test_hour_24_is_refused(value: str) -> None:
    with pytest.raises(ValueError, match="hour must be in"):
        parse_iso_datetime(value)


@pytest.mark.parametrize(
    "value",
    ["2026-01-24T00:24:24.242424+09:00", "20240124T002400Z", "2026-W24-1T00:24", "2026-12-24"],
)
def test_other_values_read_like_fromisoformat(value: str) -> None:
    assert parse_iso_datetime(value) == datetime.fromisoformat(value)


def test_external_readers_refuse_hour_24() -> None:
    with pytest.raises(CurationProvenanceError):
        _aware_datetime(_HOUR_24, path="x")
    assert _parse_created_at(_HOUR_24) is None
    assert wikipedia._parse_timestamp(_HOUR_24) is None
    assert visitkorea_attractions._aware(_HOUR_24) is None
