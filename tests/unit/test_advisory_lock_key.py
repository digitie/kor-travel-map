"""``test_advisory_lock_key`` — advisory lock 키 해싱 (순수, ADR-011).

``advisory_lock_key``는 문자열 → signed int64 결정적 해시. PostgreSQL advisory
lock 인자(bigint) 범위를 벗어나지 않고, 같은 입력은 항상 같은 정수여야 한다.
"""

from __future__ import annotations

import hashlib

import pytest

from kortravelmap.infra.advisory_lock import advisory_lock_key

_INT64_MIN = -(2**63)
_INT64_MAX = 2**63 - 1


def test_deterministic() -> None:
    assert advisory_lock_key("import:python-mois-api:bulk") == advisory_lock_key(
        "import:python-mois-api:bulk"
    )


def test_within_signed_int64_range() -> None:
    for key in (
        "a",
        "import:python-mois-api:mois_license_features_bulk",
        "dedup-merge:f_1111010100_p_deadbeef",
        "alembic-upgrade",
        "x" * 500,
    ):
        value = advisory_lock_key(key)
        assert _INT64_MIN <= value <= _INT64_MAX
        assert isinstance(value, int)


def test_distinct_keys_differ() -> None:
    keys = {
        advisory_lock_key(k)
        for k in (
            "import:python-mois-api:bulk",
            "import:python-mois-api:history",
            "import:python-knps-api:bulk",
            "dedup-merge:abc",
            "alembic-upgrade",
        )
    }
    # 충돌 없이 5개 모두 distinct.
    assert len(keys) == 5


def _legacy_map_advisory_lock_key(key: str) -> int:
    """공용화 전 Map ``infra/advisory_lock.py``의 식 그대로(2026-12-17 이전)."""
    digest = hashlib.blake2b(key.encode("utf-8"), digest_size=8).digest()
    unsigned = int.from_bytes(digest, "big")
    return (unsigned % 2**64) - 2**63


@pytest.mark.parametrize(
    "key",
    [
        "a",
        "import:python-mois-api:mois_license_features_bulk",
        "dedup-merge:f_1111010100_p_deadbeef",
        "alembic-upgrade",
        "kortravelmap:pipeline-lineage:mutation",
        "maintenance:backup-restore",
        "projection:current-price-summary",
        "cache-target-snapshot-gc",
        "provider-run:kor-travel-transport:highway",
        "feature-update-idempotency:관리자:키",
        "x" * 500,
    ],
)
def test_common_key_is_byte_identical_to_legacy_map_formula(key: str) -> None:
    """공용 ``kortravelcommon.pg_advisory`` 키 = 옛 Map 키.

    배포 중 옛·새 프로세스가 섞여도 서로를 막는다.
    """
    assert advisory_lock_key(key) == _legacy_map_advisory_lock_key(key)


def test_pinned_literal_values() -> None:
    """식이 바뀌면 운영 lock 키가 갈라진다 — migration이 박아 둔 정수로 고정한다."""
    # alembic 424·434·435가 SQL 안에 박아 둔 L 키와 같아야 한다.
    assert advisory_lock_key("kortravelmap:pipeline-lineage:mutation") == 6832465333779826081


def test_empty_key_is_rejected() -> None:
    """공용 helper는 빈 키를 거부한다(옛 Map은 받았지만 쓰는 곳이 없었다)."""
    with pytest.raises(ValueError, match="비어 있지 않은"):
        advisory_lock_key("")
