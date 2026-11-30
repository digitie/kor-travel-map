"""TourAPI 부가 서비스(관광사진·고캠핑·두루누비) 공용 장부 훅·kill switch(ADR-130).

장부는 ADR-126 상세 op과 같은 Dagster instance KV다 — 가짜 KV가 아니라 실제 ephemeral instance로
왕복한다(2026-11-29 prod 회귀 교훈: 없는 API 이름을 duck-typing으로 찾던 장부가 늘 "없음"이었다).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from dagster import DagsterInstance, Failure, build_asset_context
from kortravelmap.core.snapshot_shrink import DEFAULT_SNAPSHOT_SHRINK_GUARD, SnapshotShrinkRefused
from kortravelmap.settings import KorTravelMapSettings

from kortravelmap.dagster import assets


def test_guard_reserves_one_call_per_invocation_on_a_real_instance() -> None:
    instance = DagsterInstance.ephemeral()
    context = build_asset_context(instance=instance)
    guard = assets.tourapi_list_call_guard(context, "gocamping", daily=3)
    assert guard is not None
    guard()
    guard()
    ledger = assets._DetailCallLedger.of(build_asset_context(instance=instance))
    assert ledger is not None
    assert ledger.used("gocamping") == 2
    # 서비스마다 따로 센다 — 같은 날 다른 서비스·상세 op 장부와 섞이지 않는다.
    assert ledger.used("photo_gallery") == 0
    assert ledger.used("intro") == 0


def test_guard_refuses_without_reserving_when_the_day_is_spent() -> None:
    instance = DagsterInstance.ephemeral()
    guard = assets.tourapi_list_call_guard(
        build_asset_context(instance=instance), "durunubi", daily=1
    )
    assert guard is not None
    guard()
    with pytest.raises(assets.TourApiDailyBudgetExhausted):
        guard()
    ledger = assets._DetailCallLedger.of(build_asset_context(instance=instance))
    assert ledger is not None
    assert ledger.used("durunubi") == 1  # 부르지 않은 호출은 예약하지 않는다


def test_guard_is_none_without_a_dagster_instance() -> None:
    # 큐 runner의 직접 context — 장부가 없다. 호출자는 fetcher 페이지 상한으로만 묶인다.
    context = SimpleNamespace(instance=None)
    assert assets.tourapi_list_call_guard(context, "photo_gallery", daily=900) is None  # type: ignore[arg-type]


def test_daily_budget_defaults_and_env_override() -> None:
    settings = KorTravelMapSettings(tourapi_gocamping_daily_budget=120)
    assert assets.tourapi_extra_service_daily_budget(settings, "gocamping") == 120
    assert (
        assets.tourapi_extra_service_daily_budget(settings, "photo_gallery")
        == assets.TOURAPI_EXTRA_SERVICE_DEFAULT_DAILY_BUDGET
        == 900
    )


def test_blank_budget_env_means_code_default(monkeypatch: pytest.MonkeyPatch) -> None:
    # compose가 ``${VAR:-}``로 빈 값을 넘긴다.
    monkeypatch.setenv("KOR_TRAVEL_MAP_TOURAPI_DURUNUBI_DAILY_BUDGET", "")
    settings = KorTravelMapSettings()
    assert assets.tourapi_extra_service_daily_budget(settings, "durunubi") == 900


@pytest.mark.parametrize("service", ["photo_gallery", "gocamping", "durunubi"])
def test_kill_switch_defaults_on_and_stops_before_calling(
    monkeypatch: pytest.MonkeyPatch, service: assets.TourApiExtraService
) -> None:
    assets.require_tourapi_extra_service_enabled(KorTravelMapSettings(), service)
    monkeypatch.setenv(f"KOR_TRAVEL_MAP_TOURAPI_{service.upper()}_ENABLED", "false")
    with pytest.raises(Failure, match="ENABLED=false") as raised:
        assets.require_tourapi_extra_service_enabled(KorTravelMapSettings(), service)
    assert raised.value.allow_retries is False  # 설정은 run 안에서 바뀌지 않는다


class _AuthError(Exception):
    failure_kind = "auth"


class _Forbidden(Exception):
    status_code = 403


class _Throttled(Exception):
    failure_kind = "rate_limit"
    status_code = 429  # 초·분 단위 throttle — 재시도로 풀린다


@pytest.mark.parametrize(
    ("exc", "reason"),
    [
        (assets.TourApiDailyBudgetExhausted("spent"), "daily_budget_exhausted"),
        (SnapshotShrinkRefused("drop", previous=100, current=10), "snapshot_shrink"),
        (_AuthError("SERVICE_KEY_IS_NOT_REGISTERED_ERROR"), "auth"),
        (_Forbidden("403"), "auth"),
    ],
)
def test_terminal_failures_disable_step_retries(exc: Exception, reason: str) -> None:
    failure = assets.tourapi_extra_service_failure("gocamping", exc, action="목록 실패")
    assert failure.allow_retries is False
    assert failure.metadata["terminal_reason"].value == reason
    assert failure.metadata["tourapi_service"].value == "gocamping"


def test_wrapped_auth_cause_is_found_through_the_chain() -> None:
    try:
        try:
            raise _AuthError("auth")
        except _AuthError as inner:
            raise RuntimeError("fetch failed") from inner
    except RuntimeError as outer:
        failure = assets.tourapi_extra_service_failure("durunubi", outer, action="목록 실패")
    assert failure.allow_retries is False


@pytest.mark.parametrize("exc", [RuntimeError("incomplete"), _Throttled("429")])
def test_transient_failures_keep_step_retries(exc: Exception) -> None:
    failure = assets.tourapi_extra_service_failure("photo_gallery", exc, action="목록 실패")
    assert failure.allow_retries is True
    assert "terminal_reason" not in failure.metadata


def test_snapshot_guard_is_default_unless_the_run_tag_overrides() -> None:
    plain = build_asset_context()
    assert assets.tourapi_extra_snapshot_guard(plain) is DEFAULT_SNAPSHOT_SHRINK_GUARD
    tagged = SimpleNamespace(
        run=SimpleNamespace(tags={assets.SNAPSHOT_SHRINK_OVERRIDE_TAG: "true"}),
        log=plain.log,
    )
    assert assets.tourapi_extra_snapshot_guard(tagged) is None  # type: ignore[arg-type]
    other = SimpleNamespace(
        run=SimpleNamespace(tags={assets.SNAPSHOT_SHRINK_OVERRIDE_TAG: "yes"}), log=plain.log
    )
    assert assets.tourapi_extra_snapshot_guard(other) is DEFAULT_SNAPSHOT_SHRINK_GUARD  # type: ignore[arg-type]
