"""#741/#785/T-VN-15 targeted production live lane의 정적 복구 계약."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_RUNNER = _ROOT / "scripts" / "run-admin-feature-live-acceptance.sh"
_CLONE_RUNNER = _ROOT / "scripts" / "run-admin-feature-clone-live-acceptance.sh"
_FIXTURE = _ROOT / "scripts" / "admin_feature_live_fixture.py"
_STATE = _ROOT / "scripts" / "admin_feature_live_state.py"
_CLONE_STATE = _ROOT / "scripts" / "admin_feature_clone_live_state.py"
_SUPERVISOR = _ROOT / "scripts" / "admin_feature_live_supervisor.py"
_RUNTIME_PREFLIGHT = _ROOT / "scripts" / "lib" / "c7_prod_runtime.py"
_LIVE_CONFIG = (
    _ROOT
    / "packages"
    / "kor-travel-map-admin"
    / "frontend"
    / "playwright.live.config.ts"
)
_SPEC = (
    _ROOT
    / "packages"
    / "kor-travel-map-admin"
    / "frontend"
    / "e2e"
    / "live"
    / "admin-feature-acceptance-write.live.spec.ts"
)
_C7_RUNNER = _ROOT / "scripts" / "run-c7-prod-live-e2e.sh"

_ORIGIN_EXECUTION = {
    "api_image_id": "sha256:" + "1" * 64,
    "playwright_image_id": "sha256:" + "4" * 64,
    "source_commit": "5" * 40,
}
_RECOVERY_EXECUTION = {
    "api_image_id": "sha256:" + "6" * 64,
    "playwright_image_id": "sha256:" + "9" * 64,
    "source_commit": "a" * 40,
}
#: ADR-102 이전(v3) 실행 identity. attestation digest 셋을 실었다.
_LEGACY_V3_EXECUTION = {
    **_ORIGIN_EXECUTION,
    "pinned_runtime_manifest_sha256": "2" * 64,
    "rebuild_journal_sha256": "b" * 64,
    "host_attestation_sha256": "3" * 64,
}


def _load_script_module(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        name,
        path,
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_STATE_MODULE = _load_script_module("admin_feature_live_state", _STATE)
_CLONE_STATE_MODULE = _load_script_module(
    "admin_feature_clone_live_state", _CLONE_STATE
)
_FIXTURE_MODULE = _load_script_module("admin_feature_live_fixture", _FIXTURE)
_SUPERVISOR_MODULE = _load_script_module(
    "admin_feature_live_supervisor",
    _SUPERVISOR,
)


class _FixturePreflightResult:
    def __init__(self, row: dict[str, object] | None = None, scalar: object = None) -> None:
        self._row = row
        self._scalar = scalar

    def mappings(self) -> _FixturePreflightResult:
        return self

    def one(self) -> dict[str, object]:
        assert self._row is not None
        return self._row

    def scalar_one(self) -> object:
        return self._scalar

    def scalar_one_or_none(self) -> object:
        # 빈 `alembic_version`에서 `NoResultFound` 대신 계약 메시지가 나오도록
        # 프로덕션 코드가 이 형태를 쓴다.
        return self._scalar


class _FixturePreflightConnection:
    """preflight의 **statement 순서까지** 관측하는 stub.

    `public.alembic_version`은 baseline이 소유자와 `ktm_feature_runtime`에만
    SELECT를 준다. LOGIN role은 `rolinherit=false`라 membership 권한을 자동으로
    갖지 않으므로 그 읽기는 `SET ROLE` **뒤**에 와야 한다 — 이 stub이 순서를
    기록해 그 계약을 고정한다.
    """

    def __init__(
        self,
        row: dict[str, object],
        effective_role: str,
        revision: str = "300",
        denied: tuple[str, ...] = (),
    ) -> None:
        self.row = row
        self.effective_role = effective_role
        self.revision = revision
        #: `SET ROLE`이 조용히 실패하는 role — 권한이 없는 상황을 흉내낸다.
        self.denied = frozenset(denied)
        #: 실제 세션처럼 현재 role을 **추적한다**. 고정값을 돌려주면 두 번째
        #: role 가정을 증명하는 코드가 무엇을 하든 통과해 버린다.
        self.current_role = str(row.get("current_user", ""))
        self.statements: list[str] = []
        self.committed = False

    async def execute(self, statement: object) -> _FixturePreflightResult:
        sql = str(statement)
        self.statements.append(sql)
        if "current_database()" in sql:
            assert "alembic_version" not in sql, (
                "role escalation 전 확인 쿼리가 privileged relation을 읽는다"
            )
            return _FixturePreflightResult(row=self.row)
        if sql == "SELECT current_user":
            return _FixturePreflightResult(scalar=self.current_role)
        if "public.alembic_version" in sql:
            assert self.current_role == self.effective_role, (
                "alembic_version을 schema owner가 아닌 role로 읽고 있다 — "
                "baseline은 그 SELECT를 소유자와 `ktm_feature_runtime`에만 준다"
            )
            return _FixturePreflightResult(scalar=self.revision)
        assert sql.startswith("SET ROLE "), sql
        target = sql.removeprefix("SET ROLE ")
        if target not in self.denied:
            self.current_role = target
        return _FixturePreflightResult()

    async def commit(self) -> None:
        self.committed = True


def _fixture_target_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("E2E_ADMIN_FEATURE_FIXTURE_CONFIRM_DATABASE", "kor_travel_map")
    monkeypatch.setenv(
        "E2E_ADMIN_FEATURE_FIXTURE_CONFIRM_LOGIN_ROLE",
        "ktm_fixture_writer",
    )
    monkeypatch.setenv(
        "E2E_ADMIN_FEATURE_FIXTURE_CONFIRM_ALEMBIC_REVISION",
        "300",
    )


def test_fixture_target_preflight_rejects_mismatch_before_role_or_mutation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fixture_target_env(monkeypatch)
    expected = {
        "database_name": "kor_travel_map",
        "session_user": "ktm_fixture_writer",
        "current_user": "ktm_fixture_writer",
    }
    # 이 셋은 권한 없이 읽히므로 role escalation **전에** 거절한다.
    cases = (
        ("database_name", "wrong_database", "database confirmation"),
        ("session_user", "wrong_login", "login-role confirmation"),
        ("current_user", "wrong_effective", "initial effective-role"),
    )
    for field, value, message in cases:
        observed = {**expected, field: value}
        connection = _FixturePreflightConnection(
            observed,
            "ktm_feature_schema_owner",
        )
        with pytest.raises(RuntimeError, match=message):
            asyncio.run(_FIXTURE_MODULE._prepare_fixture_connection(connection))  # noqa: SLF001
        assert all("SET ROLE" not in statement for statement in connection.statements)
        assert connection.committed is False

    # revision은 privileged read라 escalation 뒤에 본다. 그래도 **모든 mutation
    # 앞**이어야 하므로 commit 없이 거절하는지 함께 고정한다.
    connection = _FixturePreflightConnection(
        dict(expected),
        "ktm_feature_schema_owner",
        revision="wrong_revision",
    )
    with pytest.raises(RuntimeError, match="Alembic revision confirmation"):
        asyncio.run(_FIXTURE_MODULE._prepare_fixture_connection(connection))  # noqa: SLF001
    assert "SET ROLE ktm_feature_schema_owner" in connection.statements
    assert connection.committed is False

    # 두 번째 role 가정도 preflight가 증명한다. 권한이 없으면 이름 붙은 실패로,
    # 그리고 여전히 commit 없이 멈춰야 한다 — `_seed` 한복판에서 알게 되면
    # 배포 스택 사이클을 한 번 태운 뒤다.
    connection = _FixturePreflightConnection(
        dict(expected),
        "ktm_feature_schema_owner",
        denied=("ktm_manual_feature_procedure_owner",),
    )
    with pytest.raises(RuntimeError, match="procedure-executor role assumption"):
        asyncio.run(_FIXTURE_MODULE._prepare_fixture_connection(connection))  # noqa: SLF001
    assert "SET ROLE ktm_manual_feature_procedure_owner" in connection.statements
    assert connection.committed is False


def test_fixture_target_preflight_confirms_schema_owner_before_action(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fixture_target_env(monkeypatch)
    connection = _FixturePreflightConnection(
        {
            "database_name": "kor_travel_map",
            "session_user": "ktm_fixture_writer",
            "current_user": "ktm_fixture_writer",
        },
        "ktm_feature_schema_owner",
    )

    asyncio.run(_FIXTURE_MODULE._prepare_fixture_connection(connection))  # noqa: SLF001

    assert "current_database()" in connection.statements[0]
    # privileged relation은 escalation 전 쿼리에 들어 있으면 안 된다.
    assert "public.alembic_version" not in connection.statements[0]
    assert connection.statements[1:] == [
        "SET ROLE ktm_feature_schema_owner",
        "SELECT current_user",
        "SELECT version_num FROM public.alembic_version",
        # `_seed`가 provider Feature를 만들 때 쓰는 두 번째 role을 여기서 증명하고
        # 되돌린다 — 아직 아무것도 쓰지 않은 시점이라 값이 싸다.
        "SET ROLE ktm_manual_feature_procedure_owner",
        "SELECT current_user",
        "SET ROLE ktm_feature_schema_owner",
    ]
    assert connection.current_role == "ktm_feature_schema_owner"
    assert connection.committed is True


def test_clone_recovery_purge_uses_name_keyed_api_owned_identity() -> None:
    """T-VN-36 API-owned 소유권 키는 이름이고, id는 서버 규칙에서 파생한다."""

    run_id = "clone-20260729000000-abcdef123456"
    fixture_name = _FIXTURE_MODULE._admin_fixture_name(run_id)  # noqa: SLF001
    reason_prefix = _FIXTURE_MODULE._admin_reason_prefix(run_id)  # noqa: SLF001

    # live spec의 FIXTURE_NAME/REASON과 같은 문자열이어야 감사가 같은 행을 본다.
    spec = _SPEC.read_text()
    assert "const FIXTURE_NAME = `E2E TVN36 state fixture ${RUN_ID}`;" in spec
    assert "const REASON = `tvn36-live-${RUN_ID}`;" in spec
    assert fixture_name == f"E2E TVN36 state fixture {run_id}"
    assert reason_prefix == f"tvn36-live-{run_id}"

    # 309 뒤 서버는 manual Feature에 legacy id를 만들지 않는다 — 정본 키는 발급된
    # UUIDv7 하나뿐이다. 그래서 대조의 대상이 "재현된 f_*"에서 "canonical UUIDv7"로
    # 옮겨졌고, helper도 그렇게 바뀌어야 한다.
    assert not hasattr(_FIXTURE_MODULE, "_admin_fixture_feature_id"), (
        "legacy id를 재현하는 helper가 되살아났다 — 309 뒤 그 규칙은 없다"
    )
    assert (
        _FIXTURE_MODULE._canonical_uuid7(  # noqa: SLF001
            "01a07367-27ce-71af-89e5-d28c5b537109"
        )
        == "01a07367-27ce-71af-89e5-d28c5b537109"
    )
    # v7이 아니면 거부한다 — 서버 불변식과 같은 축이다.
    assert _FIXTURE_MODULE._canonical_uuid7(  # noqa: SLF001
        "0198d9f1-7a31-5e52-8ea8-cb2548d3a891"
    ) is None
    assert _FIXTURE_MODULE._canonical_uuid7("f_global_p_deadbeef") is None  # noqa: SLF001
    runner = _CLONE_RUNNER.read_text()
    # clone 러너는 더 이상 place id를 재계산하지 않는다 — 서버 발급 uuid를 밖에서
    # 만들 수 없으므로 api-audit 증거에서 읽는다(같은 파일의 `owned_feature_uuids_sql`이
    # 이미 그렇게 한다).
    assert 'f"E2E TVN36 state fixture {run_id}:127.500000,36.500000",' not in runner
    assert "owned_feature_ids_from_audit" in runner
    assert "e2e_live_acceptance::{run_id}::{role}" not in runner

    # provider fixture의 소유 핸들도 **재현**이다. 309 뒤 ``feature_id``는 uuid이고,
    # 이 seed는 core 프로시저를 직접 부르므로 alias가 생기지 않는다(ADR-098 결정 6).
    # 즉 legacy 주소는 어떤 열의 값도 아니므로 재계산 helper 자체가 없어야 한다 —
    # 남아 있으면 "질의는 uuid 축, 값은 legacy 축"이 다시 자란다.
    assert not hasattr(_FIXTURE_MODULE, "_provider_fixture_feature_id"), (
        "legacy 주소를 재계산하는 helper가 되살아났다 — 소유 핸들은 재현한다"
    )
    fixture_source = _FIXTURE.read_text(encoding="utf-8")
    assert "_owned_feature_ids" in fixture_source
    # 재현의 축은 run마다 따로 만드는 provider dataset이고, primary link가 그
    # dataset의 entity에서 Feature로 이어진다.
    assert "_OWNED_FEATURE_ID_SQL" in fixture_source
    assert "link.source_role = 'primary'" in fixture_source
    assert "dataset.dataset_key = :dataset_key" in fixture_source
    # 후보 uuid는 만들어 낸 쪽이 들고 있어야 한다(비파생 랜덤 v7).
    assert "feature_id = candidate_feature_uuid()" in fixture_source
    # 309가 create payload에서 `feature_uuid` 슬롯을 지웠다. 정본 키가 하나이므로
    # 두 번 실을 자리가 없고, 프로시저의 `ck_feature_create_payload`가 모르는 키를
    # 거부한다 — 같은 값으로 맞추는 것으로도 통과하지 못한다(실측).
    assert '"feature_uuid": ' not in fixture_source

    # 완료 감사가 요구하는 전이 사슬은 spec이 실제로 실행하는 3단계다.
    assert _FIXTURE_MODULE._expected_transition_chain(run_id) == (  # noqa: SLF001
        ("initial", "admin_feature_create"),
        ("admin", f"{reason_prefix}:suppress"),
        ("admin", f"{reason_prefix}:retire"),
    )


def test_clone_checkpoint_schema_digest_uses_restore_stable_catalog() -> None:
    """restore가 정규화하는 CHECK 표현·dropped-column ordinal을 오판하지 않는다."""
    source = (
        _ROOT / "scripts" / "run-admin-feature-clone-live-acceptance.sh"
    ).read_text(encoding="utf-8")

    assert "constraint_row.conkey::text" not in source
    assert "constraint_row.confkey::text" not in source
    assert "key_attribute.attname" in source
    assert "referenced_attribute.attname" in source
    assert "array_position(constraint_row.conkey, key_attribute.attnum)" in source
    assert "constraint_row.confrelid::regclass::text" in source
    assert "constraint_row.convalidated" in source
    assert "pg_get_constraintdef(constraint_row.oid, true)" not in source
    assert "row_number() OVER (" in source
    assert "PARTITION BY attribute.attrelid ORDER BY attribute.attnum" in source
    assert "attribute.attnum::text || attribute.attname" not in source
    assert "attnum gap은 pg_dump/pg_restore가 정규화한다" in source


def test_live_fixture_counts_only_direct_feature_id_references() -> None:
    """composite subtype/alias fence는 fixture feature_id만으로 억지로 계수하지 않는다."""
    source = _FIXTURE.read_text(encoding="utf-8")

    assert "AND cardinality(constraint_row.conkey) = 1" in source
    assert "AND cardinality(constraint_row.confkey) = 1" in source
    assert "composite FK는 이 fixture가 가진 feature_id만으로 reference를 셀 수" in source


def _execution_args(path: Path, identity: dict[str, str]) -> SimpleNamespace:
    return SimpleNamespace(
        api_image_id=identity["api_image_id"],
        path=path,
        playwright_image_id=identity["playwright_image_id"],
        source_commit=identity["source_commit"],
    )


def test_blocked_v4_records_execution_identity() -> None:
    payload = _STATE_MODULE._blocked_payload(  # noqa: SLF001
        "live-20260726010101-abcdef123456",
        0,
        "browser-running",
        "blocked",
        _ORIGIN_EXECUTION,
    )

    assert set(payload) == {
        "execution",
        "owned_feature_ids",
        "phase",
        "recorded_at",
        "recovery_attempt",
        "run_id",
        "status",
        "version",
    }
    assert payload["version"] == 4
    assert payload["execution"] == _ORIGIN_EXECUTION
    # ADR-102 결정 6: attestation digest는 실행 identity에서 빠졌다.
    assert set(payload["execution"]) == {"api_image_id", "playwright_image_id", "source_commit"}


def test_legacy_blocked_v3_with_attestation_identity_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """ADR-102 이전 러너가 남긴 BLOCKED(v3, digest 셋 포함)는 새 계약으로 받지 않는다.

    v3를 억지로 받아 주면 "그 run이 무엇을 근거로 돌았는가"가 두 계약에 걸쳐 섞인다.
    어차피 복구는 같은 source commit에서만 되므로(`recovery execution identity changed`)
    리비전을 넘는 BLOCKED는 운영자 판정의 몫이다.
    """

    payload = _STATE_MODULE._blocked_payload(  # noqa: SLF001
        "live-20260726010101-abcdef123456",
        0,
        "browser-running",
        "blocked",
        _ORIGIN_EXECUTION,
    )
    payload["version"] = 3
    payload["execution"] = dict(_LEGACY_V3_EXECUTION)
    monkeypatch.setattr(_STATE_MODULE, "_read_root_json", lambda _path: payload)

    with pytest.raises(ValueError, match="invalid BLOCKED state"):
        _STATE_MODULE._validated_blocked(tmp_path / "BLOCKED.json")  # noqa: SLF001

    # 같은 digest를 v4에 끼워 넣어도 exact 집합이 거부한다.
    payload["version"] = 4
    with pytest.raises(ValueError, match="invalid BLOCKED state"):
        _STATE_MODULE._validated_blocked(tmp_path / "BLOCKED.json")  # noqa: SLF001


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("phase", "invalid phase"),
        ("recorded_at", "not-a-timestamp"),
        ("status", "complete"),
    ],
)
def test_blocked_v4_rejects_malformed_control_fields(
    field: str,
    value: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    payload = _STATE_MODULE._blocked_payload(  # noqa: SLF001
        "live-20260726010101-abcdef123456",
        0,
        "browser-running",
        "blocked",
        _ORIGIN_EXECUTION,
    )
    payload[field] = value
    monkeypatch.setattr(_STATE_MODULE, "_read_root_json", lambda _path: payload)

    with pytest.raises(ValueError, match="invalid BLOCKED state"):
        _STATE_MODULE._validated_blocked(tmp_path / "BLOCKED.json")  # noqa: SLF001


def test_legacy_blocked_v2_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    payload = _STATE_MODULE._blocked_payload(  # noqa: SLF001
        "live-20260726010101-abcdef123456",
        0,
        "browser-running",
        "blocked",
        _ORIGIN_EXECUTION,
    )
    payload["version"] = 2
    payload.pop("execution")
    monkeypatch.setattr(_STATE_MODULE, "_read_root_json", lambda _path: payload)

    with pytest.raises(ValueError, match="invalid BLOCKED state"):
        _STATE_MODULE._validated_blocked(tmp_path / "BLOCKED.json")  # noqa: SLF001


def test_write_blocked_rejects_execution_identity_drift(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    blocked_path = tmp_path / "BLOCKED.json"
    blocked_path.touch()
    blocked = _STATE_MODULE._blocked_payload(  # noqa: SLF001
        "live-20260726010101-abcdef123456",
        2,
        "recovery-running",
        "blocked",
        _ORIGIN_EXECUTION,
    )
    monkeypatch.setattr(_STATE_MODULE, "_validated_blocked", lambda _path: blocked)
    args = _execution_args(blocked_path, _RECOVERY_EXECUTION)
    args.phase = "recovery-failed"
    args.recovery_attempt = 2
    args.run_id = blocked["run_id"]
    args.status = "blocked"

    with pytest.raises(ValueError, match="blocked identity changed"):
        _STATE_MODULE._write_blocked(args)  # noqa: SLF001


def test_bash_pending_term_observes_disarmed_signal_guard() -> None:
    subprocess.run(
        [
            "bash",
            "-c",
            "set -euo pipefail; RUN_ID=owned; blocked=present; "
            "finish_signal() { [[ -z \"$RUN_ID\" ]] || blocked=recreated; }; "
            "trap finish_signal TERM; RUN_ID=\"\"; "
            "bash -c 'kill -TERM \"$PPID\"'; [[ \"$blocked\" == present ]]",
        ],
        check=True,
    )


def test_recovery_requires_and_preserves_exact_execution_identity(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    blocked = _STATE_MODULE._blocked_payload(  # noqa: SLF001
        "live-20260726010101-abcdef123456",
        2,
        "test-failed-restored",
        "blocked",
        _ORIGIN_EXECUTION,
    )
    written: dict[str, object] = {}
    monkeypatch.setattr(
        _STATE_MODULE,
        "_validated_blocked",
        lambda _path: blocked,
    )
    monkeypatch.setattr(
        _STATE_MODULE,
        "_atomic_write",
        lambda path, payload: written.update(path=path, payload=payload),
    )

    _STATE_MODULE._begin_recovery(  # noqa: SLF001
        _execution_args(tmp_path / "BLOCKED.json", _ORIGIN_EXECUTION)
    )

    assert written["path"] == tmp_path / "BLOCKED.json"
    recovered = written["payload"]
    assert isinstance(recovered, dict)
    assert recovered["execution"] == _ORIGIN_EXECUTION
    assert recovered["recovery_attempt"] == 3
    assert recovered["phase"] == "recovery_claimed"


def test_recovery_rejects_execution_identity_drift(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    blocked = _STATE_MODULE._blocked_payload(  # noqa: SLF001
        "live-20260726010101-abcdef123456",
        2,
        "test-failed-restored",
        "blocked",
        _ORIGIN_EXECUTION,
    )
    monkeypatch.setattr(_STATE_MODULE, "_validated_blocked", lambda _path: blocked)

    with pytest.raises(ValueError, match="recovery execution identity changed"):
        _STATE_MODULE._begin_recovery(  # noqa: SLF001
            _execution_args(tmp_path / "BLOCKED.json", _RECOVERY_EXECUTION)
        )


def test_result_v4_durably_preserves_execution_identity(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    run_id = "live-20260726010101-abcdef123456"
    blocked_path = tmp_path / "BLOCKED.json"
    blocked = _STATE_MODULE._blocked_payload(  # noqa: SLF001
        run_id,
        3,
        "recovery-running",
        "blocked",
        _ORIGIN_EXECUTION,
    )
    written: dict[str, object] = {}
    monkeypatch.setattr(
        _STATE_MODULE,
        "_validated_blocked",
        lambda path: blocked if path == blocked_path else pytest.fail("wrong BLOCKED path"),
    )
    monkeypatch.setattr(
        _STATE_MODULE,
        "_atomic_write",
        lambda path, payload: written.update(path=path, payload=payload),
    )
    args = _execution_args(blocked_path, _ORIGIN_EXECUTION)
    args.blocked_path = blocked_path
    args.path = tmp_path / "result.json"
    args.phase = "recovered"
    args.recovery_attempt = 3
    args.run_id = run_id
    args.status = "complete"

    _STATE_MODULE._write_result(args)  # noqa: SLF001

    assert written["path"] == tmp_path / "result.json"
    result = written["payload"]
    assert isinstance(result, dict)
    # ADR-102 결정 6: `rebuild_journal_sha256`·`pinned_runtime_manifest_sha256`·
    # `host_attestation_sha256`는 증거 계약에서 빠졌다. 실행 identity는 digest 하나로 남는다.
    assert set(result) == {
        "execution_identity_sha256",
        "owned_feature_id_sha256",
        "phase",
        "recorded_at",
        "recovery_attempt",
        "run_id_sha256",
        "status",
        "version",
    }
    assert result["version"] == 4
    assert result["execution_identity_sha256"] == (
        _STATE_MODULE._execution_identity_sha256(_ORIGIN_EXECUTION)  # noqa: SLF001
    )


def test_result_rejects_execution_identity_mismatch(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    run_id = "live-20260726010101-abcdef123456"
    blocked_path = tmp_path / "BLOCKED.json"
    blocked = _STATE_MODULE._blocked_payload(  # noqa: SLF001
        run_id,
        3,
        "recovery-running",
        "blocked",
        _ORIGIN_EXECUTION,
    )
    monkeypatch.setattr(_STATE_MODULE, "_validated_blocked", lambda _path: blocked)
    args = _execution_args(blocked_path, _RECOVERY_EXECUTION)
    args.blocked_path = blocked_path
    args.path = tmp_path / "result.json"
    args.phase = "recovered"
    args.recovery_attempt = 3
    args.run_id = run_id
    args.status = "complete"

    with pytest.raises(ValueError, match="result does not match BLOCKED state"):
        _STATE_MODULE._write_result(args)  # noqa: SLF001


def test_runner_disarms_signal_guard_before_blocked_clear() -> None:
    runner = _RUNNER.read_text()
    recover = runner[runner.index("recover_run() {") : runner.index("run_new() {")]
    run_new = runner[runner.index("run_new() {") :]
    for body in (recover, run_new):
        assert body.index("  RUN_ID=\"\"") < body.index(
            "  state_helper clear-blocked --path \"$BLOCKED_FILE\""
        )
    assert '    --blocked-path "$BLOCKED_FILE" \\' in runner
    assert runner.count('"${EXECUTION_IDENTITY_ARGS[@]}"') == 3
    assert _STATE.read_text().count("_add_execution_identity_arguments(") == 4


def test_targeted_lane_is_not_part_of_strict_c7_runner() -> None:
    assert "admin-feature-acceptance-write" not in _C7_RUNNER.read_text()


def test_runner_runs_runtime_preflight_from_its_own_checkout_before_state() -> None:
    """ADR-102 결정 6: preflight는 같은 체크아웃의 모듈이고 state를 만들기 전에 돈다."""

    runner = _RUNNER.read_text()
    preflight = runner.index('python3 -I -B "$RUNTIME_PREFLIGHT" runtime "$PWD"')
    api_lookup = runner.index('API_IMAGE_ID="$(docker inspect')
    initialize = runner.rindex("\ninitialize_state\n")
    assert preflight < api_lookup < initialize
    assert 'readonly RUNTIME_PREFLIGHT="$SCRIPT_DIR/lib/c7_prod_runtime.py"' in runner
    assert _RUNTIME_PREFLIGHT.is_file()
    assert "E2E_C7_COMPATIBLE_PAIR_MANIFEST" not in runner
    assert "E2E_C7_EXPECTED_GIT_COMMIT" in runner
    # 진단 문구가 퇴역 포맷을 가리키면 실패한 사람이 없는 파일을 찾는다.
    assert "v4/v5/v7" not in runner
    assert "v6/v8" not in runner


#: ADR-102 결정 6이 걷어낸 체인의 흔적. D2 lane이 이것을 다시 요구하면 Manager 내부
#: 파일 모양이 바뀔 때마다 lane이 함께 깨지던 결합이 되살아난다.
_RETIRED_CHAIN_MARKERS = (
    "E2E_C7_PINNED_RUNTIME_MANIFEST",
    "E2E_C7_REBUILD_JOURNAL",
    "rebuild_journal_sha256",
    "pinned_runtime_manifest_sha256",
    "host_attestation_sha256",
    "source-manifest.json",
    "validate-source",
    "validate-c7-module",
    "c7_prod_attestation",
    "safe_root_file",
    "/etc/kor-travel-map",
    "/usr/local/lib/kor-travel-map",
)


def test_d2_lane_no_longer_requires_the_retired_attestation_chain() -> None:
    for path in (_RUNNER, _STATE, _SUPERVISOR, _FIXTURE):
        source = path.read_text(encoding="utf-8")
        for marker in _RETIRED_CHAIN_MARKERS:
            assert marker not in source, f"{path.name}이 퇴역한 체인을 다시 요구한다: {marker}"
    assert _STATE.read_text(encoding="utf-8").count("_add_execution_identity_arguments(") == 4


def _bash_function(source: str, name: str) -> str:
    """러너 소스에서 함수 정의 하나를 **그대로** 떼어 낸다(본문은 열 0의 `}`로 끝난다)."""

    start = source.index(f"\n{name}() {{\n") + 1
    return source[start : source.index("\n}\n", start) + 3]


_D2_ENV = {
    "E2E_BASE_URL": "https://map.example.test",
    "NEXT_PUBLIC_KOR_TRAVEL_MAP_API": "https://api.example.test",
    "E2E_DAGSTER_URL": "https://dagster.example.test/graphql",
    "E2E_ADMIN_PASSWORD": "redacted",
    "E2E_ADMIN_FEATURE_FIXTURE_PG_DSN": "postgresql://fixture@127.0.0.1:55432/kor_travel_map",
    "E2E_ADMIN_FEATURE_FIXTURE_CONFIRM_DATABASE": "kor_travel_map",
    "E2E_ADMIN_FEATURE_FIXTURE_CONFIRM_LOGIN_ROLE": "ktm_fixture_writer",
    "E2E_ADMIN_FEATURE_FIXTURE_CONFIRM_ALEMBIC_REVISION": "400",
    "E2E_C7_EXPECTED_GIT_COMMIT": "5" * 40,
    "E2E_C7_PLAYWRIGHT_IMAGE": "sha256:" + "4" * 64,
    "E2E_C7_EXPECTED_UI_ORIGIN_SHA256": "1" * 64,
    "E2E_C7_EXPECTED_API_WS_ORIGIN_SHA256": "2" * 64,
    "E2E_C7_EXPECTED_DAGSTER_ORIGIN_SHA256": "3" * 64,
    "E2E_C7_DAGSTER_WEB_SERVICE": "map-web",
    "E2E_C7_DAGSTER_DAEMON_SERVICE": "map-daemon",
    "E2E_C7_UI_SERVICE": "map-ui",
    "E2E_C7_MAP_API_SERVICE": "map-api",
    "E2E_C7_PINVI_API_SERVICE": "pinvi-api",
    "E2E_C7_PINVI_WEB_SERVICE": "pinvi-web",
    "E2E_C7_PINVI_DAGSTER_SERVICE": "pinvi-dagster",
    "E2E_LIVE_ALLOW_PROD": "1",
    "E2E_ADMIN_FEATURE_ACCEPTANCE_WRITE": "1",
}


def _run_d2_env_validation(env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """러너의 env 계약 함수를 **소스 그대로** 떼어 실행한다(root·docker 없이)."""

    runner = _RUNNER.read_text(encoding="utf-8")
    functions = "".join(
        _bash_function(runner, name)
        for name in (
            "die",
            "require_env",
            "validate_service_env",
            "validate_sha256_env",
            "validate_fixture_target_env",
            "validate_env",
        )
    )
    return subprocess.run(
        ["/bin/bash", "-c", f"set -euo pipefail\n{functions}validate_env\necho ENV_OK\n"],
        capture_output=True,
        env={"PATH": "/usr/bin:/bin", **env},
        text=True,
        timeout=10,
        check=False,
    )


def test_d2_env_contract_accepts_env_without_manifest_or_journal() -> None:
    """`.d2-live.env`에서 두 키를 지워도 D2 러너가 env 단계에서 죽지 않는다."""

    assert "E2E_C7_PINNED_RUNTIME_MANIFEST" not in _D2_ENV
    assert "E2E_C7_REBUILD_JOURNAL" not in _D2_ENV
    accepted = _run_d2_env_validation(_D2_ENV)
    assert accepted.returncode == 0, accepted.stderr
    assert accepted.stdout == "ENV_OK\n"


@pytest.mark.parametrize(
    "name",
    [
        "E2E_C7_EXPECTED_GIT_COMMIT",
        "E2E_C7_PLAYWRIGHT_IMAGE",
        "E2E_ADMIN_FEATURE_FIXTURE_CONFIRM_ALEMBIC_REVISION",
        "E2E_C7_PINVI_DAGSTER_SERVICE",
    ],
)
def test_d2_env_contract_still_rejects_each_kept_requirement(name: str) -> None:
    """위 양성 결과가 '무엇이든 통과'가 아님을 같은 하네스로 보인다."""

    env = {key: value for key, value in _D2_ENV.items() if key != name}
    rejected = _run_d2_env_validation(env)
    assert rejected.returncode == 1
    assert f"required env is missing: {name}" in rejected.stderr
    assert "ENV_OK" not in rejected.stdout


_API_CONTAINER = "c" * 64
_FIXTURE_SECRET = "fx-Secret.value"
_API_SECRET = "api-Secret.value"
_API_DSN = f"postgresql+asyncpg://ktm_feature_service:{_API_SECRET}@127.0.0.1:55432/kor_travel_map"


def _run_fixture_target_check(
    tmp_path: Path, fixture_dsn: str, api_env: list[str]
) -> subprocess.CompletedProcess[str]:
    """러너의 fixture 대상 확인을 **소스 그대로** 떼어 가짜 `docker inspect`로 실행한다."""

    runner = _RUNNER.read_text(encoding="utf-8")
    functions = "".join(
        _bash_function(runner, name) for name in ("die", "validate_fixture_target")
    )
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    inspect = tmp_path / "inspect.json"
    inspect.write_text(json.dumps([{"Config": {"Env": api_env}}]), encoding="utf-8")
    docker = fake_bin / "docker"
    docker.write_text(
        f'#!/bin/sh\n[ "$1 $2 $3" = "inspect -- {_API_CONTAINER}" ] || exit 97\n'
        f'cat "{inspect}"\n'
    )
    docker.chmod(0o755)
    python3 = shutil.which("python3")
    assert python3 is not None
    (fake_bin / "python3").symlink_to(python3)
    return subprocess.run(
        [
            "/bin/bash",
            "-c",
            f"set -euo pipefail\n{functions}validate_fixture_target\necho TARGET_OK\n",
        ],
        capture_output=True,
        env={
            "PATH": f"{fake_bin}:/usr/bin:/bin",
            "API_CONTAINER_ID": _API_CONTAINER,
            "E2E_ADMIN_FEATURE_FIXTURE_PG_DSN": fixture_dsn,
        },
        text=True,
        timeout=30,
        check=False,
    )


def test_fixture_target_check_accepts_the_api_database_under_another_login(
    tmp_path: Path,
) -> None:
    """사용자·비밀번호·scheme은 달라도 된다 — 같은 host·port·DB면 통과한다."""

    accepted = _run_fixture_target_check(
        tmp_path,
        f"postgresql://ktm_fixture_writer:{_FIXTURE_SECRET}@127.0.0.1:55432/kor_travel_map",
        ["PATH=/usr/bin", f"KOR_TRAVEL_MAP_PG_DSN={_API_DSN}"],
    )
    assert accepted.returncode == 0, accepted.stderr
    assert accepted.stdout == "TARGET_OK\n"
    assert accepted.stderr == ""


_FIXTURE_AT = f"postgresql://ktm_feature_service:{_FIXTURE_SECRET}@"
_API_ENV = [f"KOR_TRAVEL_MAP_PG_DSN={_API_DSN}"]


@pytest.mark.parametrize(
    ("fixture_dsn", "api_env"),
    [
        # DB를 옮기거나 되돌린 뒤 repin 없이 돈 러너: 같은 DB 이름, 다른 instance.
        (_FIXTURE_AT + "127.0.0.1:55433/kor_travel_map", _API_ENV),
        (_FIXTURE_AT + "127.0.0.2:55432/kor_travel_map", _API_ENV),
        (_FIXTURE_AT + "127.0.0.1:55432/kor_travel_map_old", _API_ENV),
        (_FIXTURE_AT + "127.0.0.1:55432/kor_travel_map?host=/run/other", _API_ENV),
        # 판정할 수 없으면 거부한다.
        (_FIXTURE_AT + "127.0.0.1:55432/kor_travel_map", ["PATH=/usr/bin"]),
        (
            _FIXTURE_AT + "127.0.0.1:55432/",
            [f"KOR_TRAVEL_MAP_PG_DSN=postgresql://u:{_API_SECRET}@127.0.0.1:55432/"],
        ),
        (_FIXTURE_AT + "127.0.0.1:port/kor_travel_map", _API_ENV),
    ],
    ids=["port", "host", "database", "query-host", "api-dsn-missing", "no-database", "bad-port"],
)
def test_fixture_target_check_refuses_another_database_without_printing_secrets(
    tmp_path: Path, fixture_dsn: str, api_env: list[str]
) -> None:
    refused = _run_fixture_target_check(tmp_path, fixture_dsn, api_env)
    assert refused.returncode == 1
    assert "fixture DSN does not target the Map API runtime database" in refused.stderr
    assert "TARGET_OK" not in refused.stdout
    for secret in (_FIXTURE_SECRET, _API_SECRET):
        assert secret not in refused.stdout
        assert secret not in refused.stderr


def test_runtime_validation_checks_the_fixture_target_before_any_state() -> None:
    """대상 확인은 API 컨테이너를 찾은 직후, lock·state를 만들기 전에 돈다."""

    runner = _RUNNER.read_text(encoding="utf-8")
    runtime = _bash_function(runner, "validate_runtime")
    assert runtime.index('API_CONTAINER_ID="$(') < runtime.index("  validate_fixture_target\n")
    main = runner[runner.index('[[ "$MODE" == "run" || "$MODE" == "recover" ]]') :]
    assert main.index("validate_runtime\n") < main.index("initialize_state\n")


def test_d2_runner_starts_from_a_plain_checkout(tmp_path: Path) -> None:
    """평범한 체크아웃(비-root 소유, 0644/0755)에서 시작해도 소스 검사로 죽지 않는다.

    종전 러너는 첫 줄에서 자기 파일과 helper 셋·`source-manifest.json`이 root 소유
    0555/0444인지 보고, 아니면 `root snapshot file metadata is unsafe`로 죽었다. 이제
    그 검사는 없고, 비-root로 돌리면 다음 관문(root 실행 요구)까지 간다. docker는
    `compose version`에만 답하는 대역이다 — 실제 Docker에는 닿지 않는다.
    """

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    docker = fake_bin / "docker"
    docker.write_text('#!/bin/sh\n[ "$1 $2" = "compose version" ] && exit 0\nexit 97\n')
    docker.chmod(0o755)
    for command in ("flock", "python3", "setsid", "dirname"):
        resolved = shutil.which(command)
        assert resolved is not None, command
        (fake_bin / command).symlink_to(resolved)

    result = subprocess.run(
        ["/bin/bash", str(_RUNNER), "run"],
        capture_output=True,
        cwd=tmp_path,
        env={"PATH": str(fake_bin)},
        text=True,
        timeout=10,
        check=False,
    )

    # 다음 관문은 실행 uid에 따라 다르다 — 전제를 환경의 우연에 맡기지 않는다.
    next_gate = (
        "required env is missing: E2E_BASE_URL"
        if os.geteuid() == 0
        else "fixed production state requires root execution"
    )
    assert result.returncode == 1
    assert "root snapshot file metadata is unsafe" not in result.stderr
    assert next_gate in result.stderr, result.stderr


def test_cursor_secret_is_attested_and_fail_closed_on_exact_api_image() -> None:
    runner = _RUNNER.read_text()
    supervisor = _SUPERVISOR.read_text()
    runtime = _RUNTIME_PREFLIGHT.read_text()
    assert 'role != "map_api"' in runtime
    assert 'cursor secret escaped API runtime' in runtime
    assert 'environment.get("KOR_TRAVEL_MAP_API_PROFILE") != "production"' in runtime
    assert 'environment.get("KOR_TRAVEL_MAP_API_FEATURES_ROUTES_ENABLED") != "true"' in runtime
    assert "len(cursor) < 32" in runtime
    assert "character.isspace()" in runtime
    assert "cursor in protected" in runtime
    assert 'API_IMAGE_ID="$(docker inspect' in runner
    assert 'run_supervisor probe probe-cursor-missing' in runner
    assert '"--network",\n            "none"' in supervisor
    assert '"--read-only"' in supervisor
    assert 'KOR_TRAVEL_MAP_API_PROFILE=production' in supervisor
    assert 'KOR_TRAVEL_MAP_API_FEATURES_ROUTES_ENABLED=true' in supervisor
    assert 'KOR_TRAVEL_MAP_API_OPS_ROUTES_ENABLED=false' in supervisor
    assert "KOR_TRAVEL_MAP_API_CURSOR_SIGNING_SECRET=" not in supervisor
    assert "API cursor fail-closed probe mismatch" in supervisor
    assert '"phase": "entrypoint-pre-migration"' in _STATE.read_text()


def test_sigkill_safe_supervisor_owns_docker_lifecycle_and_barrier() -> None:
    runner = _RUNNER.read_text()
    supervisor = _SUPERVISOR.read_text()
    state = _STATE.read_text()
    assert 'exec {BARRIER_FD}>"$BARRIER_FILE"' in runner
    assert 'flock "$BARRIER_FD"' in runner
    assert 'setsid python3 -I -B "$SUPERVISOR"' in runner
    assert 'fcntl.flock(self.args.barrier_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)' in supervisor
    assert supervisor.index('self.active("intent", "active")') < supervisor.index(
        'return self.helper()'
    )
    assert supervisor.index('self.active("create-pending", "active")') < supervisor.index(
        "completed = _run(command, capture=True, env=process_environment)"
    )
    assert supervisor.index('self.active("created", "active")') < supervisor.index(
        '["docker", "start", "--", self.container_id]'
    )
    for field in (
        "supervisor_pid",
        "supervisor_pgid",
        "supervisor_sid",
        "supervisor_start_ticks",
    ):
        assert field in state
    assert "ACTIVE operation lacks a dead supervisor terminal outcome" in runner
    assert 'payload.get("phase") != "terminal"' in state
    assert "terminal supervisor is still alive" in state
    assert "non-terminal active operation cannot be cleared" in state
    assert "tombstone" not in (runner + supervisor + state).lower()


def test_helper_is_standalone_labeled_and_recovery_leaves_zero_container_residue() -> None:
    runner = _RUNNER.read_text()
    supervisor = _SUPERVISOR.read_text()
    fixture = _FIXTURE.read_text()
    assert "docker compose exec" not in (runner + supervisor)
    assert '"--volumes-from"' in supervisor
    assert 'f"{self.args.api_container}:ro"' in supervisor
    assert "--env-file" not in supervisor
    assert 'f".{self.args.operation}.env"' not in supervisor
    assert "runtime_environment = _unique_environment(environment)" in supervisor
    assert "process_environment.update(runtime_environment)" in supervisor
    assert 'os.environ.get("E2E_ADMIN_FEATURE_FIXTURE_PG_DSN", "")' in supervisor
    assert 'process_environment["KOR_TRAVEL_MAP_PG_DSN"] = fixture_dsn' in supervisor
    assert 'for value in ("--env", name)' in supervisor
    assert "process_environment=process_environment" in supervisor
    assert '"host" if host_networked else ordered_networks[0]' in supervisor
    assert '"docker", "network", "connect"' in supervisor
    assert "io.kortravelmap.admin-feature-acceptance.run-key" in supervisor
    assert "io.kortravelmap.admin-feature-acceptance.operation" in supervisor
    assert "deterministic container name is occupied" in supervisor
    assert 'docker container rm --force -- "$container_id"' in runner
    assert "owned Docker container residue remains" in runner
    assert "deterministic Docker container name residue remains" in runner
    assert "recovery mode cannot seed fixtures" in runner
    assert "require_env E2E_ADMIN_FEATURE_FIXTURE_PG_DSN" in runner
    assert '_FIXTURE_SCHEMA_OWNER: Final[str] = "ktm_feature_schema_owner"' in fixture
    assert "SET ROLE {_FIXTURE_SCHEMA_OWNER}" in fixture
    assert "SET LOCAL ROLE {_FIXTURE_PROCEDURE_EXECUTOR}" in fixture
    assert "SET LOCAL ROLE {_FIXTURE_SCHEMA_OWNER}" in fixture
    assert "E2E_ADMIN_FEATURE_FIXTURE_CONFIRM_DATABASE" in runner
    assert "E2E_ADMIN_FEATURE_FIXTURE_CONFIRM_DATABASE" in supervisor
    assert "CALL feature.create_feature_with_initial_state" in fixture
    assert "INSERT INTO feature.features" not in fixture


def test_helper_clones_host_network_mode_without_post_create_attachment() -> None:
    supervisor = _SUPERVISOR.read_text()
    # n150 production compose는 API runtime을 network_mode=host로 돌린다. docker는
    # `network connect host`를 거부하므로 helper는 host network로 직접 create해야
    # 하고(loopback DB 도달성이 API runtime과 일치), post-create attachment를
    # 시도해서는 안 된다. host mode에서 Networks가 {"host"} 외 조합이면 fail-closed.
    assert 'network_mode = record.get("HostConfig", {}).get("NetworkMode")' in supervisor
    assert 'host_networked = network_mode == "host"' in supervisor
    assert 'set(networks) != {"host"}' in supervisor
    # 비-host runtime은 첫 network로 직접 create한다: none+connect는 docker가
    # none(private) 모드 컨테이너에 network connect를 거부해 죽은 경로였다.
    assert 'ordered_networks = [] if host_networked else sorted(networks)' in supervisor
    assert '"host" if host_networked else ordered_networks[0]' in supervisor
    # connect 루프는 host 가드 아래 "나머지" network에만 — 인접 substring으로
    # nesting 자체를 고정한다(순서 비교만으로는 dedent mutation을 못 잡는다).
    assert (
        "if not host_networked:\n            for network in ordered_networks[1:]:"
        in supervisor
    )
    # cursor probe는 API network mode와 무관하게 항상 networkless로 남는다.
    probe_body = supervisor[supervisor.index("def probe(") :]
    assert '"--network",\n            "none"' in probe_body


def test_helper_environment_parser_preserves_values_without_disk_copy() -> None:
    assert _SUPERVISOR_MODULE._unique_environment(  # noqa: SLF001
        ["A=one", "B=two=three", "EMPTY="]
    ) == {"A": "one", "B": "two=three", "EMPTY": ""}


@pytest.mark.parametrize(
    "items",
    [
        object(),
        ["NO_SEPARATOR"],
        ["1INVALID=value"],
        ["DUPLICATE=first", "DUPLICATE=second"],
        ["NUL=value\0tail"],
    ],
)
def test_helper_environment_parser_rejects_ambiguous_shapes(items: object) -> None:
    with pytest.raises(RuntimeError, match="environment shape"):
        _SUPERVISOR_MODULE._unique_environment(items)  # noqa: SLF001


def test_direct_cleanup_locks_owned_parents_before_fk_audit_and_delete() -> None:
    fixture = _FIXTURE.read_text()
    cleanup = fixture[
        fixture.index("async def _cleanup(") : fixture.index(
            "class _ApiOwnedInspection("
        )
    ]
    inspection = fixture[
        fixture.index("async def _inspect_api_owned(") : fixture.index(
            "async def _purge_api_owned("
        )
    ]
    purge = fixture[
        fixture.index("async def _purge_api_owned(") : fixture.index(
            "def _expected_transition_chain("
        )
    ]
    owned_values = fixture[
        fixture.index("async def _assert_owned_values(") : fixture.index(
            "async def _assert_owned_state("
        )
    ]
    assert fixture.count('lock_clause = " FOR UPDATE" if lock else ""') == 2
    # value table은 price 하나다(weather 값 표는 ADR-105/402로 사라졌다).
    assert owned_values.count("+ lock_clause") == 1
    assert "_assert_owned_values(session, run_id, feature_ids, present, lock=lock)" in fixture
    lock = cleanup.index("lock=True")
    foreign_key_audit = cleanup.index("DELETE FROM feature.features")
    assert lock < foreign_key_audit
    assert "Parent FOR UPDATE" in cleanup
    assert "pg_catalog.pg_constraint" in fixture
    assert "foreign_key_constraints_checked" in fixture
    assert "foreign_key_references" in fixture
    assert "owned fixture ID의 소유권 fingerprint가 다릅니다" in fixture
    assert "owned price value fingerprint가 다릅니다" in fixture
    assert '"feature.current_price_summary.feature_id"] = 1' in fixture
    # ADR-105: Map은 weather 기능을 전부 걷어냈다. fixture가 weather 값·summary
    # 테이블(402가 지운다)을 다시 seed/감사하면 D2가 배포 스택에서 죽는다.
    assert "feature_weather_values" not in fixture
    assert "current_weather_summary" not in fixture
    assert "weather_repo" not in fixture
    assert '_FIXTURE_KINDS: Final[tuple[str]] = ("price",)' in fixture
    # T-VN-39/ADR-098 결정 6: alias 발급은 provider 경로 전용이다. seed는 core
    # 프로시저를, api-audit lane은 admin 수동 생성을 감사하는데 **둘 다 alias를
    # 만들지 않는다.** 종전의 두 핀은 `trg_features_legacy_alias`가 있던 시절의
    # 기대였다. 기대를 지우고 끝내면 다시 들어와도 모르므로, 새 규칙을 결박한다.
    assert '"feature.feature_aliases.feature_id"' not in fixture
    assert '"feature.feature_aliases.feature_id"' not in inspection
    assert "alias 발급을 provider 경로로 한정" in fixture
    assert cleanup.count("DELETE FROM feature.features") == 1
    # 306이 raw DELETE를 봉인했다(`manual Feature delete needs an authorised purge
    # command`). purge는 감사되는 명령을 열고 그 경로로만 지운다 — raw DELETE가
    # 되살아나면 lane이 마지막 걸음에서 다시 죽는다.
    assert purge.count("DELETE FROM feature.features") == 0
    assert "purge_manual_feature(" in purge
    assert "PURGE_OPERATION" in purge
    assert "INSERT INTO ops.domain_commands" in purge
    # 0104가 review/whole-row-freeze 모델을 지웠다. purge는 Feature 한 번 삭제로
    # CASCADE 자식(alias/subtype/field override)을 함께 지우고, append-only 전이
    # 감사는 남았음을 확인만 한다.
    assert "DELETE FROM ops.feature_change_requests" not in fixture
    assert "FROM feature.feature_versions" not in fixture
    assert "FROM feature.feature_state_transitions" in fixture
    assert "FROM ops.feature_overrides" in fixture
    assert "FROM ops.domain_commands AS command" in fixture
    assert "API-owned 전이 사슬이 예상과 다릅니다" in inspection
    assert "API-owned field override 소유권이 다릅니다" in inspection
    assert "API-owned domain command receipt 소유권이 다릅니다" in inspection
    assert "append-only 상태 전이 감사가 purge로 훼손되었습니다" in purge
    assert "inspection.field_overrides" in purge
    assert 'result["feature_uuids"] = list(api_owned_feature_uuids)' in fixture
    assert "async def _owned_summary_run_ids(" in fixture
    assert "owned price current-summary receipt가 정확하지 않습니다" in fixture
    assert 'result["summary_run_ids"] = list(summary_run_ids)' in fixture


def test_provider_fixture_owns_exact_primary_source_lineage() -> None:
    """provider procedure 뒤 primary link와 source-head cleanup을 함께 검증한다."""

    fixture = _FIXTURE.read_text()
    seed = fixture[
        fixture.index("async def _seed(") : fixture.index(
            "async def _cleanup("
        )
    ]
    cleanup = fixture[
        fixture.index("async def _cleanup(") : fixture.index(
            "class _ApiOwnedInspection("
        )
    ]

    assert "from kortravelmap.dto import SourceLink, SourceRecord, SourceRole" in fixture
    assert "await feature_repo.upsert_source_link(" in seed
    assert "source_role=SourceRole.PRIMARY" in seed
    assert 'match_method="natural_key"' in seed
    assert "confidence=100" in seed
    assert "async def _assert_owned_source_links(" in fixture
    assert "source_entity_type" in fixture
    assert "head.current_source_record_key AS source_record_key" in fixture
    assert "owned fixture primary source lineage가 다릅니다" in fixture
    assert '"provider_sync.source_links.feature_id"] = len(present)' in fixture
    assert "owned fixture source link cleanup이 완결되지 않아 dataset 삭제를 중단합니다" in fixture
    assert "source_links_remaining" in cleanup


def test_browser_lane_uses_direct_typed_state_commands_and_bff() -> None:
    spec = _SPEC.read_text()
    assert '"/v1/admin/features"' in spec
    assert '`${adminFeaturePath(featureId)}/state`' in spec
    assert 'action: "patch"' in spec
    assert 'action: "retire"' in spec
    assert 'reason_code:' in spec
    assert 'headers: { "If-Match": patchTag }' in spec
    assert 'headers: { "If-Match": retireTag }' in spec
    assert 'state/transitions?page_size=20' in spec
    assert "await cleanupOwnedFeatures(page)" in spec
    assert "response redacted" in spec
    assert "result.text" not in spec
    assert "annotations.push" not in spec


def test_browser_lane_is_a_browser_bff_contract() -> None:
    spec = _SPEC.read_text()
    assert 'createHash("sha256")' in spec
    assert 'fetch(`/api/proxy${path}`' in spec
    assert 'credentials: "same-origin"' in spec
    assert '"Idempotency-Key"' in spec
    assert '?key=' not in spec
    assert 'searchParams.set("key"' not in spec
    assert "X-API-Key" not in spec


def test_browser_lane_covers_public_to_suppressed_to_retired_state_flow() -> None:
    spec = _SPEC.read_text()
    assert 'publication_state: "published"' in spec
    assert 'publication_state: "suppressed"' in spec
    assert 'lifecycle_state: "retired"' in spec
    assert 'publicFeaturePath(featureId)' in spec
    assert 'getByTestId("feature-detail-view")' in spec


def test_clone_content_digest_excludes_only_exact_run_bound_receipts() -> None:
    """admin command와 immutable summary receipt는 exact 실행 소유권으로만 제외한다."""
    runner = _CLONE_RUNNER.read_text(encoding="utf-8")

    assert "'domain_commands', 'domain_command_results'" in runner
    assert "command.actor = ''ui-auth''" in runner
    assert "result.response_body #>> ''{data,item,request_id}''" in runner
    assert "result.response_body::text LIKE %L" in runner
    assert "'%e2e_live_acceptance::${run_id}::%'" in runner
    assert "owned_feature_ids_sql()" in runner
    assert "ARRAY[${owned_feature_ids}]::text[]" in runner
    assert "\\$fmt\\$ WHERE NOT (row_value.feature_id" in runner
    assert "owned_summary_run_ids_sql()" in runner
    assert '"summary_run_ids"' in runner
    assert "row_value.summary_run_id <> ALL (ARRAY[${owned_summary_run_ids}]::bigint[])" in runner
    assert "current_summary_runs_summary_run_id_seq" in runner
    assert "provider_datasets_provider_dataset_id_seq" in runner
    assert "legacy-v2 legacy-v1 legacy-v0" in runner


def test_clone_seed_receipt_evidence_requires_exactly_one_positive_id(
    tmp_path: Path,
) -> None:
    # seed는 price fixture 한 건이다(weather fixture는 ADR-105로 빠졌다) — receipt도 한 건.
    evidence_path = tmp_path / "direct-seed.json"
    payload = {
        "action": "seed",
        "counts": {"features": 1, "price_values": 1},
        "foreign_key_constraints_checked": 18,
        "foreign_key_references": 3,
        "summary_run_ids": [101],
        "version": 1,
    }
    evidence_path.write_text(json.dumps(payload), encoding="utf-8")
    assert _CLONE_STATE_MODULE._fixture_counts(  # noqa: SLF001
        evidence_path,
        "seed",
        {"features": 1, "price_values": 1},
        expected_foreign_key_references=3,
    ) == payload

    for invalid in ([101, 102], [0], []):
        payload["summary_run_ids"] = invalid
        evidence_path.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(RuntimeError, match="current-summary receipt"):
            _CLONE_STATE_MODULE._fixture_counts(  # noqa: SLF001
                evidence_path,
                "seed",
                {"features": 1, "price_values": 1},
                expected_foreign_key_references=3,
            )


def test_evidence_validator_requires_exact_schema_phase_counts_and_fsync() -> None:
    runner = _RUNNER.read_text()
    state = _STATE.read_text()
    assert "evidence exact file set mismatch" in state
    assert "redacted report mismatch" in state
    assert "redacted report exact file set mismatch" in state
    assert "set(os.listdir(path)) != _REPORT_NAMES" in state
    assert '"c7-results.xml"' in state
    assert '"c7-summary.html"' in state
    assert "_validated_report_rows(" in state
    assert "redacted report test identity mismatch" in state
    assert "os.O_NONBLOCK" in state
    assert "direct evidence mismatch" in state
    assert "lifecycle exact file set mismatch" in state
    assert "lifecycle event count mismatch" in state
    assert "lifecycle phase payload mismatch" in state
    assert "validation evidence mismatch" in state
    assert '"counts": {"passed": 2}' in state
    assert '"reports_passed": 2 if args.mode == "normal" else 1' in state
    assert "_validate_root_tree(runtime)" in state
    assert "_fsync_tree(runtime)" in state
    run_new = runner[runner.index("run_new() {") :]
    assert run_new.index("  validate_evidence normal") < run_new.index("  write_result passed")
    assert run_new.index("  write_result passed") < run_new.index(
        '  state_helper clear-blocked --path "$BLOCKED_FILE"'
    )


@pytest.mark.parametrize(
    "rows",
    [
        '<testcase classname="c7-redacted" name="unexpected.spec.ts#1" '
        'time="0.001"></testcase>',
        '<testcase classname="c7-redacted" name="auth.setup.ts#1" '
        'time="0.001"><failure/></testcase>',
    ],
)
def test_redacted_report_rows_reject_unknown_or_failure_content(rows: str) -> None:
    with pytest.raises(ValueError, match="redacted report"):
        _STATE_MODULE._validated_report_rows(  # noqa: SLF001
            f"<suite>{rows}</suite>\n",
            prefix="<suite>",
            sequence_group=2,
            spec_group=1,
            suffix="</suite>\n",
            row_pattern=_STATE_MODULE._XML_CASE_RE,  # noqa: SLF001
        )


def test_c7_raw_playwright_output_is_outside_evidence_bind() -> None:
    config = _LIVE_CONFIG.read_text()
    assert (
        'path.join(\n  "/tmp",\n  `kor-travel-map-c7-test-results-${process.pid}`'
        in config
    )
    assert "const redactedEvidence = shouldAssertC7OriginGuard() || isolatedEvidence" in config
    assert "outputDir: redactedEvidence" in config
    assert "? c7RawOutputDir" in config
    assert ': path.join(artifactRoot, "test-results")' in config


@pytest.mark.parametrize("directory_fails", [False, True])
def test_state_durability_requires_both_syncs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, directory_fails: bool
) -> None:
    """교체 뒤 디렉터리 동기화가 실패하면 새 본문과 실패가 함께 관찰된다."""
    import stat

    state = _load_script_module("admin_feature_live_state", _STATE)
    target = tmp_path / "state.json"
    target.write_bytes(b'{"run":1}\n')
    synced: list[bool] = []
    owners: list[tuple[int, int]] = []

    def sync(fd: int) -> None:
        directory = stat.S_ISDIR(os.fstat(fd).st_mode)
        synced.append(directory)
        if directory == directory_fails:
            raise OSError("state sync failed")

    with monkeypatch.context() as patch:
        patch.setattr(os, "fchown", lambda fd, uid, gid: owners.append((uid, gid)))
        patch.setattr(os, "chown", lambda path, uid, gid: owners.append((uid, gid)))
        patch.setattr(os, "fsync", sync)
        with pytest.raises(OSError, match="state sync failed"):
            state._atomic_write(target, {"run": 2})

    assert synced == ([False, True] if directory_fails else [False])
    assert owners == [(0, 0)] * len(synced)
    assert target.read_bytes() == (b'{"run":2}\n' if directory_fails else b'{"run":1}\n')
    if directory_fails:
        assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert list(tmp_path.iterdir()) == [target]
