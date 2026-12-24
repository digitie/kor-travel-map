"""Backup artifact helper tests."""

from __future__ import annotations

import json
import os

import pytest

from kortravelmap.infra.backup import (
    BackupArtifactError,
    backup_artifact,
    backup_artifact_path,
    list_backup_artifacts,
    validate_backup_id,
)

needs_permission_checks = pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root는 권한 없는 폴더도 읽는다"
)


def _write_artifact(root, backup_id: str, *, created_at: str) -> None:
    backup_dir = root / backup_id
    (backup_dir / "postgres").mkdir(parents=True)
    (backup_dir / "rustfs").mkdir()
    (backup_dir / "meta").mkdir()
    (backup_dir / "postgres" / "kor_travel_map.dump").write_bytes(b"app")
    (backup_dir / "postgres" / "kor_travel_map_dagster.dump").write_bytes(b"dagster")
    (backup_dir / "rustfs" / "rustfs-data.tar.gz").write_bytes(b"rustfs")
    (backup_dir / "meta" / "manifest.json").write_text(
        json.dumps(
            {
                "backup_id": backup_id,
                "created_at_utc": created_at,
                "mode": "docker-compose-cold-backup",
                "components": {
                    "postgres_app": "postgres/kor_travel_map.dump",
                    "postgres_dagster": "postgres/kor_travel_map_dagster.dump",
                    "rustfs": "rustfs/rustfs-data.tar.gz",
                },
                "databases": {"app": "kor_travel_map", "dagster": "kor_travel_map_dagster"},
                "object_storage": {"feature_bucket": "kor-travel-map"},
            }
        ),
        encoding="utf-8",
    )
    (backup_dir / "meta" / "SHA256SUMS").write_text(
        "a  postgres/kor_travel_map.dump\nb  postgres/kor_travel_map_dagster.dump\n",
        encoding="utf-8",
    )


def test_list_backup_artifacts_reads_manifest_and_sorts_newest_first(tmp_path) -> None:
    _write_artifact(tmp_path, "backup-old", created_at="2026-06-06T01:00:00Z")
    _write_artifact(tmp_path, "backup-new", created_at="2026-06-06T02:00:00Z")

    artifacts = list_backup_artifacts(tmp_path)

    assert [item.backup_id for item in artifacts] == ["backup-new", "backup-old"]
    assert artifacts[0].manifest_status == "ok"
    assert artifacts[0].components["postgres_app"] == "postgres/kor_travel_map.dump"
    assert artifacts[0].checksum_count == 2
    assert artifacts[0].byte_size > 0


@needs_permission_checks
@pytest.mark.parametrize("locked", ["parent", "root", "artifact", "meta"])
def test_list_backup_artifacts_unreadable_directory_is_an_error(tmp_path, locked: str) -> None:
    """권한이 없는 폴더를 "없음"으로 읽으면 등록된 백업이 모두 사라진 것으로 기록된다."""
    root = tmp_path / "mount" / "backups"
    _write_artifact(root, "backup-1", created_at="2026-06-06T01:00:00Z")
    target = {
        "parent": root.parent,
        "root": root,
        "artifact": root / "backup-1",
        "meta": root / "backup-1" / "meta",
    }[locked]
    target.chmod(0)
    try:
        with pytest.raises(PermissionError):
            list_backup_artifacts(root)
    finally:
        target.chmod(0o700)


def test_list_backup_artifacts_missing_root_is_empty(tmp_path) -> None:
    assert list_backup_artifacts(tmp_path / "absent") == ()


def test_backup_artifact_missing_manifest_is_visible(tmp_path) -> None:
    (tmp_path / "manual").mkdir()

    artifact = backup_artifact(tmp_path, "manual")

    assert artifact.manifest_status == "missing"
    assert artifact.components == {}


def test_backup_id_validation_rejects_path_traversal(tmp_path) -> None:
    with pytest.raises(BackupArtifactError):
        validate_backup_id("../prod")
    with pytest.raises(BackupArtifactError):
        backup_artifact_path(tmp_path, "../prod")


# --- 공용 엔진 v1 artifact 이력(Manager 백업, 읽기 전용) ----------------------------------


def _write_engine_artifact(
    root,
    role: str,
    backup_id: str,
    *,
    dump: bytes = b"PGDMP-test",
    extra: dict[str, bytes] | None = None,
    retention: str = "default",
) -> None:
    import hashlib

    directory = root / role / backup_id
    directory.mkdir(parents=True)
    (directory / "db.dump").write_bytes(dump)
    for name, data in (extra or {}).items():
        (directory / name).write_bytes(data)
    manifest = {
        "kind": "kor-travel-db-backup",
        "schema_version": 2,
        "files": [
            {"path": "db.dump", "size_bytes": len(dump), "sha256": hashlib.sha256(dump).hexdigest()}
        ],
        "backup_id": backup_id,
        "role": role,
        "created_at": f"{backup_id[:4]}-{backup_id[4:6]}-{backup_id[6:8]}T"
        f"{backup_id[9:11]}:{backup_id[11:13]}:{backup_id[13:15]}Z",
        "duration_ms": 10,
        "database": {
            "name": "kor_travel_map" if role == "map_app" else "kor_travel_map_dagster",
            "oid": 16384,
            "owner": "kor_travel_map",
            "server_version": "18.1",
            "server_version_num": 180001,
            "postgis_version": "3.6.1",
            "size_bytes": 1000,
            "encoding": "UTF8",
            "locale_provider": "libc",
            "collate": "C.UTF-8",
            "ctype": "C.UTF-8",
            "locale": None,
            "icu_rules": None,
            "tablespace": "pg_default",
        },
        "source": {"instance": "shared-postgres", "system_identifier": "7412"},
        "schema_revision": "476_ops_failure_signatures",
        "dump": {
            "format": "custom",
            "compression": "zstd:3",
            "path": "db.dump",
            "jobs": 1,
            "file_count": 1,
            "table_count": 1,
            "size_bytes": len(dump),
            "sha256": hashlib.sha256(dump).hexdigest(),
            "toc_sha256": "0" * 64,
            "toc_entries": 1,
            "owners": ["kor_travel_map"],
            "pg_dump_major": 18,
            "pg_restore_major": 18,
            "no_owner": False,
        },
        "retention": retention,
        "labels": {},
    }
    manifest_bytes = json.dumps(manifest).encode()
    (directory / "manifest.json").write_bytes(manifest_bytes)
    sums = {
        name.name: hashlib.sha256(name.read_bytes()).hexdigest()
        for name in sorted(directory.iterdir())
    }
    (directory / "SHA256SUMS").write_text(
        "".join(f"{digest}  {name}\n" for name, digest in sums.items()),
        encoding="utf-8",
    )


def test_list_db_backups_reads_both_map_roles_newest_first(tmp_path) -> None:
    from kortravelmap.infra.backup import list_db_backups

    _write_engine_artifact(tmp_path, "map_app", "20261217T030000Z-1a2b3c4d")
    _write_engine_artifact(
        tmp_path, "map_dagster", "20261218T030000Z-2a2b3c4d", retention="pinned"
    )
    _write_engine_artifact(tmp_path, "pinvi_app", "20261219T030000Z-3a2b3c4d")
    broken = tmp_path / "map_app" / "20261216T030000Z-4a2b3c4d"
    broken.mkdir()
    (broken / "manifest.json").write_text("{}", encoding="utf-8")

    records = [record.to_json() for record in list_db_backups(tmp_path)]

    # 다른 앱 역할(pinvi_app)은 보이지 않는다.
    assert [(r["role"], r["backup_id"]) for r in records] == [
        ("map_dagster", "20261218T030000Z-2a2b3c4d"),
        ("map_app", "20261217T030000Z-1a2b3c4d"),
        ("map_app", "20261216T030000Z-4a2b3c4d"),
    ]
    assert records[0]["pinned"] is True
    assert records[1]["state"] == "available"
    assert records[1]["schema_revision"] == "476_ops_failure_signatures"
    # 깨진 artifact는 목록을 실패시키지 않고 unreadable로 남는다.
    assert records[2]["state"] == "unreadable"
    assert records[2]["reason"] == "MANIFEST_UNSUPPORTED"


def test_list_db_backups_missing_root_is_empty(tmp_path) -> None:
    from kortravelmap.infra.backup import list_db_backups

    assert list_db_backups(tmp_path / "absent") == ()


@needs_permission_checks
@pytest.mark.parametrize("locked", ["parent", "root", "role"])
def test_list_db_backups_unreadable_directory_is_an_error(tmp_path, locked: str) -> None:
    from kortravelmap.infra.backup import DbBackupRootError, list_db_backups

    root = tmp_path / "mount" / "backups"
    (root / "map_app").mkdir(parents=True)
    target = {"parent": root.parent, "root": root, "role": root / "map_app"}[locked]
    target.chmod(0)
    try:
        with pytest.raises(DbBackupRootError):
            list_db_backups(root)
    finally:
        target.chmod(0o700)


def test_db_backup_detail_quick_verify_and_extra_files(tmp_path) -> None:
    from kortravelmap.infra.backup import db_backup_detail

    backup_id = "20261217T030000Z-1a2b3c4d"
    _write_engine_artifact(
        tmp_path, "map_app", backup_id, extra={"rustfs.tar": b"objects"}
    )

    detail = db_backup_detail(tmp_path, "map_app", backup_id, verify=True)

    assert detail.record["state"] == "available"
    assert detail.manifest is not None
    assert detail.manifest["role"] == "map_app"
    assert {(f.name, f.engine) for f in detail.files} == {
        ("SHA256SUMS", True),
        ("db.dump", True),
        ("manifest.json", True),
        ("rustfs.tar", False),
    }
    assert detail.verify == {
        "ok": True,
        "level": "quick",
        "trusted": None,
        "findings": [],
    }

    (tmp_path / "map_app" / backup_id / "db.dump").write_bytes(b"PGDMP-tampered")
    tampered = db_backup_detail(tmp_path, "map_app", backup_id, verify=True)
    assert tampered.verify is not None
    assert tampered.verify["ok"] is False
    assert {f["code"] for f in tampered.verify["findings"]} == {"CHECKSUM_MISMATCH"}


def test_db_backup_detail_rejects_foreign_role_and_bad_id(tmp_path) -> None:
    from kortravelmap.infra.backup import DbBackupNotFoundError, db_backup_detail

    with pytest.raises(BackupArtifactError):
        db_backup_detail(tmp_path, "pinvi_app", "20261217T030000Z-1a2b3c4d")
    with pytest.raises(BackupArtifactError):
        db_backup_detail(tmp_path, "map_app", "../prod")
    with pytest.raises(DbBackupNotFoundError):
        db_backup_detail(tmp_path, "map_app", "20261217T030000Z-1a2b3c4d")
