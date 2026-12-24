"""Backup artifact helpers.

두 형식을 읽기만 한다.

* **standalone cold backup**: ``scripts/docker-backup.sh``가 만드는
  ``data/backups/<backup_id>/`` (앱·Dagster DB 덤프 + RustFS tar + 증거 JSONL을 한
  artifact로 묶은 저장소 고유 형식). 개발·standalone 스택 전용이다.
* **공용 엔진 v1**: Manager가 ``kortravelcommon.db_backup``(manifest v1)으로 만드는
  ``<root>/<role>/<backup_id>/{db.dump, manifest.json, SHA256SUMS}``. Map은 DB가 둘이라
  역할도 둘(``map_app``·``map_dagster``)이다(common ``docs/architecture/backup-restore.md``
  §9). Map은 이 artifact를 만들거나 지우거나 복원하지 않는다 — 이력과 quick 검증만 본다.

Docker 명령 실행은 admin package 경계에 남는다.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from kortravelcommon import db_backup as _engine

from kortravelmap.core.iso_datetime import parse_iso_datetime
from kortravelmap.infra.path_probe import is_dir, is_file

__all__ = [
    "MAP_DB_BACKUP_ROLES",
    "BackupArtifact",
    "BackupArtifactError",
    "DbBackupDetail",
    "DbBackupFile",
    "DbBackupNotFoundError",
    "DbBackupRootError",
    "backup_artifact",
    "backup_artifact_path",
    "db_backup_detail",
    "list_backup_artifacts",
    "list_db_backups",
    "validate_backup_id",
    "validate_db_backup_ref",
]

_BACKUP_ID_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9._-]+$")


class BackupArtifactError(ValueError):
    """Backup artifact path or manifest is invalid."""


@dataclass(frozen=True, slots=True)
class BackupArtifact:
    """Filesystem summary for one backup artifact directory."""

    backup_id: str
    path: Path
    manifest_status: str
    created_at_utc: datetime | None
    mode: str | None
    components: dict[str, str]
    databases: dict[str, str]
    object_storage: dict[str, Any]
    byte_size: int
    checksum_count: int


def validate_backup_id(backup_id: str) -> str:
    """Validate and return a path-safe backup id."""
    if not _BACKUP_ID_RE.fullmatch(backup_id):
        raise BackupArtifactError(
            "backup_id는 영문/숫자/점/밑줄/하이픈만 사용할 수 있습니다."
        )
    return backup_id


def backup_artifact_path(root: Path, backup_id: str) -> Path:
    """Return the normalized artifact path below ``root``."""
    safe_id = validate_backup_id(backup_id)
    root_path = root.expanduser().resolve()
    path = (root_path / safe_id).resolve()
    if path.parent != root_path:
        raise BackupArtifactError("backup artifact 경로가 backup root 밖입니다.")
    return path


def _directory_size(path: Path) -> int:
    total = 0
    for item in path.rglob("*"):
        if is_file(item):
            total += item.stat().st_size
    return total


def _checksum_count(path: Path) -> int:
    checksums = path / "meta" / "SHA256SUMS"
    if not is_file(checksums):
        return 0
    return sum(1 for line in checksums.read_text(encoding="utf-8").splitlines() if line)


def _parse_created_at(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    normalized = value.replace("Z", "+00:00")
    try:
        parsed = parse_iso_datetime(normalized)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _load_manifest(path: Path) -> tuple[str, dict[str, Any]]:
    manifest_path = path / "meta" / "manifest.json"
    if not is_file(manifest_path):
        return "missing", {}
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return "invalid", {}
    if not isinstance(raw, dict):
        return "invalid", {}
    return "ok", raw


def backup_artifact(root: Path, backup_id: str) -> BackupArtifact:
    """Return one backup artifact summary."""
    path = backup_artifact_path(root, backup_id)
    if not is_dir(path):
        raise BackupArtifactError(f"backup artifact가 없습니다: {backup_id}")
    manifest_status, manifest = _load_manifest(path)
    components = manifest.get("components")
    databases = manifest.get("databases")
    object_storage = manifest.get("object_storage")
    return BackupArtifact(
        backup_id=backup_id,
        path=path,
        manifest_status=manifest_status,
        created_at_utc=_parse_created_at(manifest.get("created_at_utc")),
        mode=manifest.get("mode") if isinstance(manifest.get("mode"), str) else None,
        components=dict(components) if isinstance(components, dict) else {},
        databases=dict(databases) if isinstance(databases, dict) else {},
        object_storage=(
            dict(object_storage) if isinstance(object_storage, dict) else {}
        ),
        byte_size=_directory_size(path),
        checksum_count=_checksum_count(path),
    )


def list_backup_artifacts(root: Path) -> tuple[BackupArtifact, ...]:
    """List backup artifact directories below ``root`` sorted newest first.

    root가 없으면 빈 목록이고, 확인하거나 읽을 수 없으면 ``OSError``다. 빈 목록으로 돌려주면 파일
    registry가 등록된 백업을 모두 ``missing``으로 바꾼다.
    """
    root_path = root.expanduser()
    if not is_dir(root_path):
        return ()
    artifacts: list[BackupArtifact] = []
    for item in root_path.iterdir():
        if not _BACKUP_ID_RE.fullmatch(item.name) or not is_dir(item):
            continue
        try:
            artifacts.append(backup_artifact(root_path, item.name))
        except BackupArtifactError:
            continue
    return tuple(
        sorted(
            artifacts,
            key=lambda artifact: (
                artifact.created_at_utc or datetime.min.replace(tzinfo=UTC),
                artifact.backup_id,
            ),
            reverse=True,
        )
    )


# --- 공용 엔진 v1 artifact 이력(Manager 백업, 읽기 전용) ------------------------------------

MAP_DB_BACKUP_ROLES: Final[tuple[str, ...]] = ("map_app", "map_dagster")
"""Map의 백업 역할. 앱 DB와 Dagster DB가 각각 한 역할이다(설계 §9)."""

_DB_BACKUP_ID_RE: Final[re.Pattern[str]] = re.compile(
    r"^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}$"
)
_ENGINE_FILES: Final[frozenset[str]] = frozenset(
    {_engine.DUMP_NAME, _engine.MANIFEST_NAME, _engine.SUMS_NAME}
)


class DbBackupNotFoundError(BackupArtifactError):
    """요청한 v1 artifact가 없다."""


class DbBackupRootError(BackupArtifactError):
    """v1 백업 root를 읽을 수 없다(mount 누락·권한)."""


@dataclass(frozen=True, slots=True)
class DbBackupFile:
    """artifact 안의 파일. 엔진 파일 외는 RustFS·증거 JSONL 같은 앱 부가 파일이다."""

    name: str
    size_bytes: int
    engine: bool


@dataclass(frozen=True, slots=True)
class DbBackupDetail:
    """v1 artifact 한 개의 상세. ``record``는 엔진 ``BackupRecord.to_json()`` 그대로다."""

    record: dict[str, Any]
    manifest: dict[str, Any] | None
    files: tuple[DbBackupFile, ...]
    verify: dict[str, Any] | None


def validate_db_backup_ref(role: str, backup_id: str) -> tuple[str, str]:
    """Map 역할과 엔진 ``backup_id`` 형식을 검증한다(경로 이탈 차단)."""
    if role not in MAP_DB_BACKUP_ROLES:
        raise BackupArtifactError(
            f"role은 {', '.join(MAP_DB_BACKUP_ROLES)} 중 하나여야 합니다."
        )
    if not _DB_BACKUP_ID_RE.fullmatch(backup_id):
        raise BackupArtifactError(
            "backup_id는 YYYYMMDDTHHMMSSZ-<8 hex> 형식이어야 합니다."
        )
    return role, backup_id


def _root_error(exc: OSError | _engine.BackupError) -> DbBackupRootError:
    return DbBackupRootError(f"DB 백업 root를 읽을 수 없습니다: {type(exc).__name__}")


def list_db_backups(root: Path) -> tuple[_engine.BackupRecord, ...]:
    """Map 두 역할의 v1 artifact 이력, 최신순. 깨진 artifact는 ``unreadable``로 남긴다.

    목록은 manifest만 읽는다(덤프 sha256 재계산 없음). root가 없으면 빈 목록이다.
    """
    records: list[_engine.BackupRecord] = []
    try:
        for role in MAP_DB_BACKUP_ROLES:
            records.extend(_engine.list_backups(root, role))
    except (OSError, _engine.BackupError) as exc:
        raise _root_error(exc) from exc
    records.sort(key=lambda record: (record.backup_id, record.role), reverse=True)
    return tuple(records)


def _artifact_files(path: Path) -> tuple[DbBackupFile, ...]:
    files: list[DbBackupFile] = []
    for item in sorted(path.iterdir()):
        if item.is_symlink() or not is_file(item):
            continue
        files.append(
            DbBackupFile(
                name=item.name,
                size_bytes=item.stat().st_size,
                engine=item.name in _ENGINE_FILES,
            )
        )
    return tuple(files)


def db_backup_detail(
    root: Path,
    role: str,
    backup_id: str,
    *,
    verify: bool = False,
) -> DbBackupDetail:
    """v1 artifact 한 개. ``verify=True``면 엔진 ``quick`` 검증(전체 sha256)을 붙인다.

    신뢰 검사(``TrustPolicy``)는 복원 실행자(Manager)의 blocking 검사라 여기서 하지
    않는다 — 다른 uid로 읽는 앱에서 ``trusted``는 ``null``이다(설계 §4.1).
    """
    role, backup_id = validate_db_backup_ref(role, backup_id)
    path = root / role / backup_id
    manifest: _engine.Manifest | None
    try:
        if path.is_symlink() or not is_dir(path):
            raise DbBackupNotFoundError(f"DB 백업이 없습니다: {role}/{backup_id}")
        try:
            manifest = _engine.load_manifest(root, role, backup_id)
            record = _engine.BackupRecord(role, backup_id, "available", manifest)
        except _engine.BackupError as exc:
            manifest = None
            record = _engine.BackupRecord(
                role, backup_id, "unreadable", reason=exc.code
            )
        files = _artifact_files(path)
    except OSError as exc:
        raise _root_error(exc) from exc
    verify_result = (
        _engine.verify_backup(None, root, role, backup_id, level="quick").to_json()
        if verify
        else None
    )
    return DbBackupDetail(
        record=record.to_json(),
        manifest=manifest.to_json() if manifest is not None else None,
        files=files,
        verify=verify_result,
    )
