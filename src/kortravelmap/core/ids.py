"""Feature는 Common 계약을 사용한다. 원천·품질·가격 키와 적재 해시는 Map 전용이다."""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Final

from kortravelcommon.feature import (
    FEATURE_ID_HASH_LENGTH,
    FEATURE_UUID_NAMESPACE,
    feature_uuid_from_legacy,
    make_feature_id,
    make_feature_uuid,
)

__all__ = [
    "make_feature_id",
    "make_feature_uuid",
    "make_source_record_key",
    "make_integrity_finding_key",
    "make_payload_hash",
    "make_price_value_key",
    "feature_uuid_from_legacy",
    "FEATURE_ID_HASH_LENGTH",
    "FEATURE_UUID_NAMESPACE",
    "SOURCE_RECORD_KEY_HASH_LENGTH",
    "INTEGRITY_FINDING_KEY_HASH_LENGTH",
    "PAYLOAD_HASH_DEFAULT_LENGTH",
    "PRICE_VALUE_KEY_HASH_LENGTH",
]


def _validate_component(name: str, value: str) -> None:
    """단일 구성요소 검증. 빈 값 또는 ``|`` 포함은 ID 충돌 위험."""
    if not value:
        raise ValueError(f"{name!r}은 비어 있을 수 없음 (ADR-009).")
    if "|" in str(value):
        raise ValueError(
            f"{name!r}에 '|' 문자가 포함됨 — 구분자 충돌로 결정성 깨짐 (ADR-009). value={value!r}"
        )


SOURCE_RECORD_KEY_HASH_LENGTH: Final[int] = 20
"""``source_record_key``의 SHA1 hex digest prefix 길이 (20 hex chars = 80 bits).
``feature_id``(16)보다 길게 잡는 이유: source_record는 raw payload 단위로
훨씬 다양 (한 feature당 여러 source).
"""

INTEGRITY_FINDING_KEY_HASH_LENGTH: Final[int] = 64
"""주소 검증 finding key의 SHA256 hex 길이.

원천 entity id를 그대로 B-tree expression index에 싣지 않고 전체 digest를 사용한다.
입력 길이와 무관하게 ``av2_`` prefix를 포함한 key가 항상 68 bytes로 고정된다.
"""


def make_source_record_key(
    *,
    provider: str,
    dataset_key: str,
    source_entity_type: str,
    source_entity_id: str,
    raw_payload_hash: str,
) -> str:
    """``source_records`` PK인 ``source_record_key``를 결정적으로 계산.

    ``docs/architecture/data-model.md §11`` 명세: ``sr_{sha1(input)[:20]}``.

    Parameters
    ----------
    provider
        canonical provider name (예: ``"python-visitkorea-api"``).
    dataset_key
        provider 내 dataset 식별자 (예: ``"festival"``).
    source_entity_type
        provider 내 entity type (예: ``"festival_record"``).
    source_entity_id
        provider 원천 entity id (예: ``"E001234"``).
    raw_payload_hash
        ``make_payload_hash``의 결과. 같은 entity_id라도 payload 변경 시 새
        source_record (이력 보존).

    Returns
    -------
    str
        ``sr_{sha1(input)[:20]}``.

    Raises
    ------
    ValueError
        구성요소 중 빈 문자열 또는 ``|`` 구분자 포함.

    Examples
    --------
    >>> make_source_record_key(
    ...     provider="python-visitkorea-api",
    ...     dataset_key="festival",
    ...     source_entity_type="festival_record",
    ...     source_entity_id="E001234",
    ...     raw_payload_hash="abc123def456",
    ... )  # doctest: +SKIP
    'sr_<20 hex chars>'

    Notes
    -----
    같은 입력 → 같은 key. 다른 PR (예: source_repo)에서 upsert 시 idempotent.
    """
    _validate_component("provider", provider)
    _validate_component("dataset_key", dataset_key)
    _validate_component("source_entity_type", source_entity_type)
    _validate_component("source_entity_id", source_entity_id)
    _validate_component("raw_payload_hash", raw_payload_hash)

    raw = f"{provider}|{dataset_key}|{source_entity_type}|{source_entity_id}|{raw_payload_hash}"
    digest = hashlib.sha1(raw.encode("utf-8"), usedforsecurity=False).hexdigest()
    return f"sr_{digest[:SOURCE_RECORD_KEY_HASH_LENGTH]}"


def make_integrity_finding_key(
    *,
    provider: str,
    dataset_key: str,
    source_entity_type: str,
    source_entity_id: str,
    violation_type: str,
) -> str:
    """주소 검증 finding의 원천 정체성과 규칙을 고정 길이 key로 계산한다.

    동일 provider dataset 안에서도 서로 다른 entity type이 같은 id를 재사용할 수 있으므로
    ``source_entity_type``을 생략하지 않는다. ``source_record_key``는 payload hash에 따라
    바뀌므로 입력으로 쓰지 않는다.
    """
    components = {
        "provider": provider,
        "dataset_key": dataset_key,
        "source_entity_type": source_entity_type,
        "source_entity_id": source_entity_id,
        "violation_type": violation_type,
    }
    for name, value in components.items():
        _validate_component(name, value)
    raw = "|".join(components.values())
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return f"av2_{digest}"


PAYLOAD_HASH_DEFAULT_LENGTH: Final[int] = 32
"""``make_payload_hash``의 default prefix 길이 (32 hex chars = 128 bits).
충돌 확률은 2^128에서 1로 영구 안전. 길이는 호출자가 줄여서 사용 가능
(예: 16 chars로 줄여도 64 bits — feature_id와 동등)."""


def make_payload_hash(data: Any, *, length: int = PAYLOAD_HASH_DEFAULT_LENGTH) -> str:
    """canonical JSON 직렬화 결과의 SHA256 hex digest prefix.

    같은 raw payload (provider 응답)는 항상 같은 hash → ``source_records``의
    중복 적재 차단 + payload 변경 시 새 row (이력 보존).

    Parameters
    ----------
    data
        JSON 직렬화 가능한 객체 (``dict`` / ``list`` / ``str`` / ``int`` 등).
        ``datetime``/``date``/``Decimal``은 canonical JSON 값으로 정규화한다.
        Pydantic 모델 등은 호출자가 ``.model_dump()``로 변환해 전달.
    length
        반환 hex digest의 prefix 길이. 기본 32 (128 bits). 1~64 hex chars.

    Returns
    -------
    str
        SHA256 hex digest의 앞 ``length`` 문자.

    Raises
    ------
    ValueError
        ``length``가 1 미만 또는 64 초과.
    TypeError
        ``data``가 canonical JSON 값으로 정규화 불가.

    Examples
    --------
    >>> make_payload_hash({"a": 1, "b": 2}) == make_payload_hash({"b": 2, "a": 1})
    True
    >>> len(make_payload_hash({"a": 1}))
    32
    >>> len(make_payload_hash({"a": 1}, length=16))
    16

    Notes
    -----
    **Canonical 직렬화 규칙** (``json.dumps`` 옵션):

    - ``sort_keys=True`` — 키 순서 무관, 같은 dict는 같은 hash.
    - ``separators=(",", ":")`` — 공백 제거 (whitespace로 hash 깨짐 방지).
    - ``ensure_ascii=False`` — 한글 보존 (UTF-8 인코딩).
    - ``datetime``/``date``는 ISO 8601 문자열, ``Decimal``은 ``str()``로 변환.
    - ``set``/``bytes``/임의 객체는 거부한다. Pydantic 모델은 호출자가 사전에
      ``.model_dump(mode='json')``로 변환한다.

    이 규칙은 ``docs/architecture/data-model.md §11``과 일치. 변경 시 기존 source_records의
    hash 전부 재계산 필요 → **변경 금지** (영구 약속).
    """
    if not 1 <= length <= 64:
        raise ValueError(f"length는 1~64 범위여야 함 (SHA256 hexdigest 길이), got {length}.")
    normalized = _normalize_payload_value(data)
    canonical = json.dumps(
        normalized,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return digest[:length]


def _normalize_payload_value(value: Any) -> Any:
    """Hash 입력을 JSONB에 보존 가능한 canonical JSON 값으로 제한한다."""
    if value is None or isinstance(value, str | int | float | bool):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        normalized: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError(
                    f"payload dict key는 str이어야 함 (got {type(key).__name__}: {key!r})."
                )
            normalized[key] = _normalize_payload_value(item)
        return normalized
    if isinstance(value, list | tuple):
        return [_normalize_payload_value(item) for item in value]
    raise TypeError(
        "payload 값은 JSON primitive/list/dict 또는 datetime/date/Decimal만 "
        f"허용됨 (got {type(value).__name__}: {value!r})."
    )


# ── make_price_value_key (PR#42) ──────────────────────────────────────────


PRICE_VALUE_KEY_HASH_LENGTH: Final[int] = 20
"""SHA1 hex digest의 prefix 길이 (20 hex chars = 80 bits) — source_record_key와 동등."""


def make_price_value_key(
    *,
    feature_id: str,
    provider_dataset_id: int,
    price_domain: str,
    product_key: str,
    observed_at: datetime,
    source_record_key: str,
) -> str:
    """``PriceValue.price_value_key`` PK를 결정적으로 계산.

    immutable fact의 logical identity 전체를 입력으로 받는다. 시간 필드는
    ``observed_at`` 하나이며, correction은 새 ``source_record_key``로 append한다.

    Parameters
    ----------
    feature_id
        ``place`` kind ``Feature``의 ID (`make_feature_id` 결과).
    provider_dataset_id
        exact operation membership이 넘긴 canonical provider dataset 대리 키.
    price_domain
        ``PriceDomain.value`` 또는 동등 문자열 (예: ``"opinet_gas_station"``).
    product_key
        표준 product code (예: ``"gasoline"``).
    observed_at
        관측 시각 (aware datetime, KST). ISO 8601 직렬화 + tz 포함 hash.
    source_record_key
        이 fact를 만든 immutable provider response revision key.

    Returns
    -------
    str
        ``pv_{sha1[:20]}``.

    Raises
    ------
    ValueError
        구성요소 중 빈 문자열 또는 ``|`` 구분자 포함.

    Examples
    --------
    >>> from datetime import datetime, timezone, timedelta
    >>> KST = timezone(timedelta(hours=9))
    >>> key = make_price_value_key(
    ...     feature_id="f_1156010100_p_abc",
    ...     provider_dataset_id=42,
    ...     price_domain="opinet_gas_station",
    ...     product_key="gasoline",
    ...     observed_at=datetime(2026, 5, 28, 3, 0, tzinfo=KST),
    ...     source_record_key="sr_0123456789abcdef",
    ... )
    >>> key.startswith("pv_")
    True
    >>> len(key)
    23

    Notes
    -----
    같은 입력 → 같은 key (append idempotent). datetime은 ISO 8601 직렬화 +
    tz 포함 → 호출자는 aware datetime을 KST로 정규화해서 넘긴다 (ADR-019).
    """
    _validate_component("feature_id", feature_id)
    if provider_dataset_id <= 0:
        raise ValueError("provider_dataset_id must be positive")
    _validate_component("price_domain", price_domain)
    _validate_component("product_key", product_key)
    _validate_component("source_record_key", source_record_key)

    raw = (
        f"{feature_id}|{provider_dataset_id}|{price_domain}|{product_key}|"
        f"{observed_at.isoformat()}|{source_record_key}"
    )
    digest = hashlib.sha1(raw.encode("utf-8"), usedforsecurity=False).hexdigest()
    return f"pv_{digest[:PRICE_VALUE_KEY_HASH_LENGTH]}"
