"""실효 영업시간의 JSONB 경계와 영업일 표시를 함께 확인한다."""

import json
from datetime import UTC, datetime

import pytest
from kortravelcommon import opening_hours as common

from kortravelmap.dto import FeatureOpeningHours, OpeningHours, opening_status
from kortravelmap.infra.admin_feature_repo import _override_payload_for_change
from kortravelmap.infra.feature_subtype import SubtypeDetailError, subtype_params

pytestmark = pytest.mark.unit
_SAT_01 = datetime(2026, 12, 18, 16, tzinfo=UTC)


@pytest.mark.parametrize(("kind", "key"), [("place", "business_hours"), ("event", "opening_hours")])
@pytest.mark.parametrize(
    ("end", "text"), [("0200", "휴무"), ("0559", "휴무"), ("0600", "00:00~06:00")]
)
def test_legacy_schedule_and_override(kind: str, key: str, end: str, text: str) -> None:
    assert FeatureOpeningHours is common.FeatureOpeningHours
    hours = {
        "timezone": "Asia/Seoul",
        "open_now": False,
        "periods": [{"open": {"day": 5, "time": "2000"}, "close": {"day": 6, "time": end}}],
        "weekday_text": ["기존 원문"],
        "special_days": [],
    }
    detail = {key: hours}
    params = subtype_params(feature_id="a", kind=kind, detail=detail)
    assert params
    assert json.loads(params[key]) == hours
    values, _ = _override_payload_for_change(
        feature_id="a",
        feature_uuid="a",
        kind=kind,
        payload={"detail": detail},
        include_required_create_fields=False,
    )
    assert values[f"{kind}.{key}"] == hours
    assert opening_status(detail, _SAT_01) == "open"
    schedule = common.decode_hours(hours)
    assert common.weekly_rows(schedule)[5]["text"] == text
    assert common.today_summary(schedule, _SAT_01)["text"] == text
    assert opening_status(detail, _SAT_01.replace(hour=21)) == "closed"
    if end == "0200":
        assert opening_status(detail, _SAT_01.replace(hour=17)) == "closed"


def test_partial_and_exception_round_trip() -> None:
    hours = OpeningHours(
        source_text="금요일만 확인",
        partial=True,
        periods=[
            common.OpeningPeriod(
                open=common.OpeningTime(day=5, time="2000"),
                close=common.OpeningTime(day=6, time="0200"),
            )
        ],
    )
    params = subtype_params(feature_id="a", kind="event", detail={"opening_hours": hours})
    assert params
    stored = json.loads(params["opening_hours"])
    assert stored == common.encode_hours(hours)
    detail = {"opening_hours": stored}
    assert opening_status(detail, _SAT_01) == "open"
    assert opening_status(detail, _SAT_01.replace(hour=17)) == "unknown"
    stored["special_days"] = [{"date": "2026-12-19", "is_closed": True}]
    assert opening_status(detail, _SAT_01) == "closed"


def test_legacy_conflict_is_readable_but_not_a_valid_write() -> None:
    old = {"periods": [{"open": {"day": 5, "time": "2000"}, "close": {"day": 5, "time": "0200"}}]}
    raw = json.dumps(old)
    assert opening_status({"business_hours": old}, _SAT_01) == "unknown"
    assert json.dumps(old) == raw
    assert opening_status({"business_hours": None}, _SAT_01) == "unknown"
    with pytest.raises(SubtypeDetailError):
        subtype_params(feature_id="a", kind="place", detail={"business_hours": old})
