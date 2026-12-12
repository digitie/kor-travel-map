"""실패 서명 분류·경보 상태 기계·전달 backoff·경보 본문·Telegram 전달기(DB 없음)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from kortravelcommon.ops.dagster_bridge import BridgeRun

from kortravelmap.api.ops_bridge import MAP_LEDGER, parse_catalog
from kortravelmap.api.ops_dagster import FailureObservation, RunObservation
from kortravelmap.api.ops_failures import (
    SignatureState,
    TelegramAlerter,
    alert_message,
    classify_run_failure,
    decide_alert,
    delivery_backoff,
    sample_message,
    trigger_of,
)

pytestmark = pytest.mark.unit

NOW = datetime(2026, 12, 12, 10, 0, tzinfo=UTC)
LOCATION = "kortravelmap.dagster.definitions"


def _run(status: str = "FAILURE") -> BridgeRun:
    return BridgeRun("5f0c1a2b-0000-4000-8000-000000000001", LOCATION, "feature_sync",
                     status, 1.0, 0.0, 1.0)


def _observation(**kwargs: object) -> RunObservation:
    observation = RunObservation(run_id="r", complete=True, from_start=True)
    for key, value in kwargs.items():
        setattr(observation, key, value)
    return observation


_ERROR = {
    "className": "DagsterExecutionStepExecutionError",
    "message": "wrapped",
    "stack": [],
    "cause": {"className": "httpx.HTTPStatusError", "cause": None},
}


def test_ledger_config_matches_migration_475() -> None:
    """브리지 leader 잠금 키·역할은 475 원장 설정과 같아야 한다(다른 값이면 잠금이 갈린다)."""
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[3] / "alembic/versions/475_ops_event_ledger.py"
    spec = importlib.util.spec_from_file_location("_rev475", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert MAP_LEDGER.namespace_key == module.LEDGER_NAMESPACE_KEY
    assert MAP_LEDGER.runtime_roles == module.LEDGER_RUNTIME_ROLES
    assert MAP_LEDGER.maintenance_roles == module.LEDGER_MAINTENANCE_ROLES
    assert (MAP_LEDGER.ledger_key, MAP_LEDGER.bridge_key) == (1, 2)


@pytest.mark.parametrize(
    ("tags", "expected"),
    [
        ({"dagster/schedule_name": "hourly"}, ("schedule", "hourly")),
        ({"dagster/sensor_name": "s"}, ("sensor", "s")),
        ({"kortravel/action_id": "a"}, ("action", "a")),
        ({"dagster/backfill": "b"}, ("backfill", "b")),
        ({"dagster/parent_run_id": "p"}, ("reexecution", "p")),
        ({"kortravel/operator-source-run": "o"}, ("reexecution", "o")),
        ({}, ("manual", None)),
    ],
)
def test_trigger_of(tags: dict[str, str], expected: tuple[str, str | None]) -> None:
    assert trigger_of(tags) == expected


def test_v1_signature_uses_step_failure_and_app_frame() -> None:
    error = {
        **_ERROR,
        "stack": [],
        "cause": {
            "className": "httpx.HTTPStatusError",
            "message": "Client error '429' for url 'https://x/y?serviceKey=SECRET'",
            "stack": ['  File "/app/kortravelmap/providers/kma.py", line 3, in fetch\n'],
            "cause": None,
        },
    }
    from kortravelmap.api.ops_dagster import _combined_error

    observation = _observation(
        tags={"dagster/failure_reason": "STEP_FAILURE"},
        step_failure=FailureObservation("fetch[3]", _combined_error(error), "Execution failed"),
    )
    decision = classify_run_failure(_run(), observation)
    assert decision.kind == "v1"
    assert decision.signature.startswith("v1:")
    assert decision.components["step_key_normalized"] == "fetch"
    assert decision.components["root_error_class"] == "httpx.HTTPStatusError"
    assert decision.components["app_frame"] == "kortravelmap.providers.kma:fetch"
    assert decision.components["job_key"] == f"{LOCATION}:feature_sync"
    # 같은 원인·다른 run id·다른 숫자 message는 같은 서명이다.
    other = classify_run_failure(_run(), observation)
    assert other.signature == decision.signature
    assert decision.sample_message is not None
    assert "SECRET" not in decision.sample_message


def test_infra_canceled_and_max_runtime_signatures() -> None:
    infra = classify_run_failure(
        _run(), _observation(tags={"dagster/failure_reason": "RUN_WORKER_RESTART"})
    )
    assert (infra.signature, infra.kind) == ("infra:RUN_WORKER_RESTART", "infra")
    manual = classify_run_failure(_run("CANCELED"), _observation())
    assert manual.signature == f"CANCELED:manual:{LOCATION}:feature_sync"
    assert manual.kind == "canceled_manual"
    timeout = classify_run_failure(_run(), _observation(max_runtime_exceeded=True))
    assert timeout.signature == f"CANCELED:max_runtime:{LOCATION}:feature_sync"
    assert timeout.kind == "canceled_max_runtime"
    unknown = classify_run_failure(_run(), None)
    assert unknown.kind == "v1"
    assert unknown.components["failure_reason"] == "UNKNOWN"


def test_sample_message_is_one_redacted_line() -> None:
    assert sample_message(None) is None
    assert sample_message("\n\n") is None
    text = sample_message("first Bearer abc.def.ghi line\nsecond")
    assert text is not None
    assert "abc.def.ghi" not in text
    assert "second" not in text
    long = sample_message("x" * 1000)
    assert long is not None
    assert len(long) == 300


def _state(state: str, *, alerted_ago: timedelta | None = None,
           mute_in: timedelta | None = None) -> SignatureState:
    return SignatureState(
        state,  # type: ignore[arg-type]
        NOW + mute_in if mute_in is not None else None,
        NOW - alerted_ago if alerted_ago is not None else None,
    )


@pytest.mark.parametrize(
    ("prev", "kind", "expected"),
    [
        (None, "v1", ("open", True, "new")),
        (_state("open", alerted_ago=timedelta(minutes=5)), "v1",
         ("open", False, "open_recurrence")),
        (_state("open", alerted_ago=timedelta(days=3)), "v1", ("open", False, "open_recurrence")),
        (_state("acked", alerted_ago=timedelta(days=3)), "v1", ("acked", False, "acked")),
        (_state("resolved", alerted_ago=timedelta(hours=2)), "v1",
         ("open", True, "recurrence_after_resolved")),
        (_state("resolved", alerted_ago=timedelta(minutes=30)), "v1",
         ("open", False, "recurrence_after_resolved")),
        (_state("muted", alerted_ago=timedelta(days=1), mute_in=timedelta(hours=1)), "v1",
         ("muted", False, "muted")),
        (_state("muted", alerted_ago=timedelta(days=1), mute_in=-timedelta(minutes=1)), "v1",
         ("open", True, "mute_expired")),
        (_state("open", alerted_ago=timedelta(hours=25)), "infra",
         ("open", True, "infra_reminder")),
        (_state("open", alerted_ago=timedelta(hours=2)), "infra",
         ("open", False, "open_recurrence")),
        (None, "canceled_manual", ("open", False, "manual_cancel")),
        (_state("acked"), "canceled_manual", ("acked", False, "manual_cancel")),
    ],
)
def test_alert_state_machine(
    prev: SignatureState | None, kind: str, expected: tuple[str, bool, str]
) -> None:
    decision = decide_alert(prev, kind=kind, now=NOW)  # type: ignore[arg-type]
    assert (decision.state, decision.alert, decision.reason) == expected
    if decision.state != "muted":
        assert decision.mute_until is None


def test_delivery_backoff_doubles_to_one_hour() -> None:
    assert [delivery_backoff(n).total_seconds() // 60 for n in range(1, 7)] == [
        5, 10, 20, 40, 60, 60,
    ]


def test_alert_message_first_line_and_redaction() -> None:
    message = alert_message(
        {
            "signature": "v1:9c2e51d0a4b7",
            "kind": "v1",
            "job_key": f"{LOCATION}:feature_sync",
            "components": json.dumps(
                {"failure_reason": "STEP_FAILURE", "step_key_normalized": "fetch",
                 "root_error_class": "httpx.HTTPStatusError"}
            ),
            "sample_message": "url https://h/p?serviceKey=abcdef0123",
            "count_total": 3,
            "run_id": "r1",
        }
    )
    lines = message.splitlines()
    assert lines[0] == "[map] feature_sync v1:9c2e51d0a4b7"
    assert "abcdef0123" not in message
    assert "누적 3회" in message
    infra = alert_message({"signature": "infra:START_TIMEOUT", "kind": "infra",
                           "job_key": "l:j", "components": {}, "count_total": 1})
    assert infra.splitlines()[0] == "[map] j infra:START_TIMEOUT [infra]"


async def test_telegram_alerter_success_failure_and_disabled() -> None:
    seen: list[tuple[str, dict[str, object]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, json.loads(request.content)))
        if "fail" in request.url.path:
            return httpx.Response(403, json={"ok": False})
        return httpx.Response(200, json={"ok": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        ok = TelegramAlerter(client, bot_token="123:tok", chat_id="-5132489958")
        assert ok.enabled
        assert await ok.send("[map] j sig") is None
        bad = TelegramAlerter(client, bot_token="fail", chat_id="-1")
        assert await bad.send("x") == "HTTP_403"
        off = TelegramAlerter(client, bot_token=None, chat_id="-1")
        assert not off.enabled
        assert await off.send("x") == "DISABLED"
    assert seen[0][0] == "/bot123:tok/sendMessage"
    assert seen[0][1]["chat_id"] == "-5132489958"
    assert seen[0][1]["text"] == "[map] j sig"


def test_parse_catalog_scopes_locations_and_flags_override() -> None:
    snapshot = parse_catalog(
        {
            "repositoryOrError": {
                "__typename": "Repository",
                "schedules": [
                    {"name": "s1", "pipelineName": "j", "defaultStatus": "STOPPED",
                     "scheduleState": {"status": "RUNNING",
                                       "ticks": [{"status": "SUCCESS", "timestamp": 1.0,
                                                  "runIds": ["r1"], "error": None}]},
                     "futureTicks": {"results": [{"timestamp": 2.0}]}},
                ],
                "sensors": [{"name": "x", "defaultStatus": "RUNNING",
                             "sensorState": {"status": "RUNNING", "ticks": []}}],
            },
            "workspaceOrError": {
                "locationEntries": [
                    {"name": LOCATION, "loadStatus": "LOADED",
                     "locationOrLoadError": {"__typename": "PythonError",
                                             "className": "ImportError"}},
                    {"name": "kor_travel_geo", "loadStatus": "LOADED"},
                ]
            },
        },
        location=LOCATION,
        repository="__repository__",
    )
    schedule = snapshot.schedules["s1"]
    assert schedule["flags"] == {"override": True, "overdue": False}
    # 조작 상태 범위(common dev10 ``OpsScheduleItem.repository``·``code_location``).
    assert (schedule["kind"], schedule["code_location"], schedule["repository"]) == (
        "schedule", LOCATION, "__repository__",
    )
    assert schedule["job_key"] == f"{LOCATION}:j"
    sensor = snapshot.sensors["x"]
    assert (sensor["kind"], sensor["code_location"], sensor["repository"]) == (
        "sensor", LOCATION, "__repository__",
    )
    assert sensor["job_key"] is None
    assert schedule["last_tick"]["run_id"] == "r1"
    assert schedule["next_tick_at"] is not None
    assert snapshot.sensors["x"]["flags"]["override"] is False
    assert list(snapshot.locations) == [LOCATION]
    assert snapshot.locations[LOCATION]["error_code"] == "ImportError"


def test_shared_ops_env_names_and_blank_values(monkeypatch: pytest.MonkeyPatch) -> None:
    """공용 env(``KT_OPS_*``, Manager ``ops_console``)를 읽고 빈 값은 미설정(경보 꺼짐)이다."""
    from pydantic import ValidationError

    from kortravelmap.api.settings import ApiSettings

    monkeypatch.setenv("KT_OPS_TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setenv("KT_OPS_TELEGRAM_CHAT_ID", "")
    monkeypatch.setenv("KT_OPS_APP", "")
    blank = ApiSettings()
    assert blank.ops_alert_telegram_bot_token is None
    assert blank.ops_alert_telegram_chat_id is None
    assert blank.ops_app_name == "map"
    monkeypatch.setenv("KT_OPS_TELEGRAM_BOT_TOKEN", "123456:telegram-bot-token-for-tests-xyz")
    monkeypatch.setenv("KT_OPS_TELEGRAM_CHAT_ID", "-5132489958")
    monkeypatch.setenv("KT_OPS_APP", "map")
    set_ = ApiSettings()
    assert set_.ops_alert_telegram_chat_id == "-5132489958"
    assert set_.ops_alert_telegram_bot_token is not None
    monkeypatch.setenv("KT_OPS_TELEGRAM_CHAT_ID", "8965294880")  # bot 자신의 id(양수)
    with pytest.raises(ValidationError):
        ApiSettings()


def test_alert_message_uses_configured_app_name() -> None:
    message = alert_message(
        {"signature": "v1:abc", "kind": "v1", "job_key": "l:j", "components": {},
         "count_total": 1},
        app="map",
    )
    assert message.splitlines()[0] == "[map] j v1:abc"


@pytest.mark.parametrize(
    ("prev", "kind", "expected"),
    [
        (None, "v1", ("resolved", False)),
        (_state("resolved", alerted_ago=timedelta(days=2)), "v1", ("resolved", False)),
        (_state("open", alerted_ago=timedelta(days=2)), "canceled_max_runtime", ("open", False)),
        # infra·manual 취소는 job 성공으로 해소되지 않는다 — superseded가 규칙을 바꾸지 않는다.
        (None, "infra", ("open", True)),
    ],
)
def test_failure_superseded_by_later_success_never_reopens(
    prev: SignatureState | None, kind: str, expected: tuple[str, bool]
) -> None:
    decision = decide_alert(prev, kind=kind, now=NOW, superseded=True)  # type: ignore[arg-type]
    assert (decision.state, decision.alert) == expected
