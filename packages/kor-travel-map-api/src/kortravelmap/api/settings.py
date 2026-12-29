"""``kortravelmap.api.settings`` — REST/admin API runtime 설정."""

from __future__ import annotations

import hashlib
import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Annotated, Any, Literal

from kortravelcommon.origins import normalize_origin
from kortravelcommon.service_tokens import NEXT_SUFFIX, ServiceKey, Slot
from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

__all__ = [
    "ApiSettings",
    "CacheTargetServicePrincipalSetting",
    "CacheTargetServiceScope",
    "CurationSnapshotServiceScope",
    "OpsTimelinePeer",
    "InboundCredential",
    "inbound_credential_problems",
    "ops_telemetry_setting_problems",
    "cache_target_service_keys",
    "inbound_service_keys",
]


_BEARER_B64TOKEN_PATTERN = re.compile(r"[A-Za-z0-9\-._~+/]+=*")
_CACHE_TARGET_IDENTIFIER_PATTERN = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
_CACHE_TARGET_EXTERNAL_SYSTEM_PATTERN = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.:-]{0,111}\Z")
_LOWER_SHA256_HEX_PATTERN = re.compile(r"\A[0-9a-f]{64}\Z")
_LOCAL_DEV_CURSOR_SIGNING_KEY = secrets.token_bytes(32)
_CURSOR_SIGNING_SECRET_NAME = "KOR_TRAVEL_MAP_API_CURSOR_SIGNING_SECRET"
_ADMIN_FEATURE_CREATE_TOKEN_SHA256_NAME = "KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256"
_OPS_CURSOR_SECRET_NAME = "KOR_TRAVEL_MAP_API_OPS_CURSOR_SECRET"
_OPS_CURSOR_PREVIOUS_SECRET_NAME = "KOR_TRAVEL_MAP_API_OPS_CURSOR_PREVIOUS_SECRET"
_OPS_REQUEST_LOG_CLIENT_SECRET_NAME = "KOR_TRAVEL_MAP_API_OPS_REQUEST_LOG_CLIENT_SECRET"
_OPS_CURSOR_KID_PATTERN = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.-]{0,31}\Z")
_OPS_TIMELINE_APP_PATTERN = re.compile(r"\A[a-z][a-z0-9-]{0,31}\Z")
_HTTP_HEADER_NAME_PATTERN = re.compile(r"\A[A-Za-z0-9-]{1,64}\Z")

#: 서로 달라야 하는 inbound 자격 증명의 **단일 목록**이다. 원문 항목은 (오류 이름, 설정 필드,
#: env, scope), digest 항목은 (오류 이름, 설정 필드, scope)다. distinctness 검증과
#: ``auth``의 "다른 scope의 유효 토큰"(403) 판정이 모두 이 목록만 쓴다. 검증기마다
#: 비교 대상을 따로 적던 때는 수동 생성 digest가 feature-request·reconciliation digest와
#: 같아도 통과했다. 새 자격 증명은 여기 한 줄을 더하는 것으로 두 판정에 함께 들어간다.
#: 순서가 오류 문구의 방향을 정한다. 뒤 항목이 앞 항목과 같으면
#: "뒤 must be distinct from 앞"이다. cache-target principal digest는 cursor 뒤,
#: scoped digest 앞에 principal마다 하나씩 끼워 넣는다(``_inbound_credential_inventory``).
#: ``public API key``는 VWorld 키다. 브라우저에 공개되는 값이라 어떤 비밀과도 같으면 안 된다.
_INBOUND_RAW_CREDENTIALS: tuple[tuple[str, str, str, str], ...] = (
    ("admin proxy secret", "admin_proxy_secret", "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET", "admin:bff"),
    ("service token", "service_token", "KOR_TRAVEL_MAP_API_SERVICE_TOKEN", "service"),
    ("ops read token", "ops_read_token", "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN", "ops:read"),
    ("ops cancel token", "ops_cancel_token", "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN", "ops:cancel"),
    ("ops logs token", "ops_logs_token", "KOR_TRAVEL_MAP_API_OPS_LOGS_TOKEN", "ops:logs"),
    (
        "ops fixture token",
        "ops_fixture_token",
        "KOR_TRAVEL_MAP_API_OPS_FIXTURE_TOKEN",
        "ops:fixture",
    ),
    ("metrics token", "metrics_token", "KOR_TRAVEL_MAP_API_METRICS_TOKEN", "metrics"),
    ("public API key", "vworld_api_key", "KOR_TRAVEL_MAP_API_VWORLD_API_KEY", "vworld"),
    ("cursor signing secret", "cursor_signing_secret", _CURSOR_SIGNING_SECRET_NAME, "cursor:sign"),
    (
        "ops live ticket secret",
        "ops_live_ticket_secret",
        "KT_OPS_LIVE_TICKET_SECRET",
        "ops:live-ticket",
    ),
    ("ops cursor secret", "ops_cursor_secret", _OPS_CURSOR_SECRET_NAME, "ops:cursor"),
    (
        "ops previous cursor secret",
        "ops_cursor_previous_secret",
        _OPS_CURSOR_PREVIOUS_SECRET_NAME,
        "ops:cursor-previous",
    ),
    (
        "ops request log client secret",
        "ops_request_log_client_secret",
        _OPS_REQUEST_LOG_CLIENT_SECRET_NAME,
        "ops:request-log-client",
    ),
    # 공용 운영 Telegram bot token(outbound). ``public API key``처럼 다른 비밀과 같으면 안 되고,
    # 요청에 실려 오면 403으로 거른다(유출된 bot token을 inbound 자격 증명으로 쓰지 못하게).
    (
        "ops alert telegram bot token",
        "ops_alert_telegram_bot_token",
        "KT_OPS_TELEGRAM_BOT_TOKEN",
        "ops:alert-telegram",
    ),
)
_INBOUND_DIGEST_CREDENTIALS: tuple[tuple[str, str, str], ...] = (
    (
        "PinVi enrichment token digest",
        "pinvi_enrichment_token_sha256",
        "pinvi:enrichment:write",
    ),
    (
        "PinVi AI research token digest",
        "pinvi_ai_research_token_sha256",
        "pinvi:ai-research:submit",
    ),
    (
        "PinVi admin features read token digest",
        "pinvi_admin_features_read_token_sha256",
        "pinvi:admin-features:read",
    ),
    (
        "PinVi curation snapshot token digest",
        "pinvi_curation_snapshot_token_sha256",
        "pinvi:curation-snapshot:read",
    ),
    (
        "PinVi curation cutover mapping token digest",
        "pinvi_curation_cutover_mapping_token_sha256",
        "pinvi:curation-cutover:read",
    ),
    ("feature request token digest", "feature_request_token_sha256", "feature-request:submit"),
    (
        "feature reference reconciliation read token digest",
        "feature_reference_reconciliation_read_token_sha256",
        "feature-reference-reconciliation:read",
    ),
    (
        "feature reference reconciliation ack token digest",
        "feature_reference_reconciliation_ack_token_sha256",
        "feature-reference-reconciliation:ack",
    ),
    (
        "admin feature create token digest",
        "admin_feature_create_token_sha256",
        "admin:feature:create",
    ),
)

#: 부르는 쪽과 따로 배포하면서 바꿀 수 있는 키의 설정 필드. 필드마다 다음 키(이름 뒤에 ``_next``)를
#: 하나 더 받고, 지금 키와 다음 키의 권한은 같다. 관리 화면의 비밀, 지표 토큰, 서명 키는 해당 없다.
_ROTATING_TOKENS: tuple[str, ...] = (
    "service_token",
    "ops_read_token",
    "ops_cancel_token",
    "ops_logs_token",
    "ops_fixture_token",
)
_ROTATING_DIGESTS: tuple[str, ...] = (
    "pinvi_enrichment_token_sha256",
    "pinvi_ai_research_token_sha256",
    "pinvi_admin_features_read_token_sha256",
    "pinvi_curation_snapshot_token_sha256",
    "pinvi_curation_cutover_mapping_token_sha256",
    "feature_request_token_sha256",
    "feature_reference_reconciliation_read_token_sha256",
    "feature_reference_reconciliation_ack_token_sha256",
)
_NEXT_FIELD = NEXT_SUFFIX.lower()
_CACHE_TARGET_KEY_PREFIX = "cache-target:"
#: 요청 기록과 감사 기록에 남길 이름. 여기 없는 키는 권한 이름을 그대로 쓴다.
_SERVICE_ACTORS: dict[str, str] = {
    "ops:read": "service:pinvi",
    "ops:cancel": "service:pinvi",
    "ops:logs": "service:pinvi",
    "ops:fixture": "service:docker-manager",
    "pinvi:enrichment:write": "service:pinvi:enrichment:write",
    "pinvi:ai-research:submit": "service:pinvi:ai-research:submit",
    "pinvi:admin-features:read": "service:pinvi:admin-features:read",
    "pinvi:curation-snapshot:read": "service:pinvi",
    "pinvi:curation-cutover:read": "service:pinvi:curation-cutover",
    "feature-request:submit": "service:feature-request",
    "feature-reference-reconciliation:read": "service:feature-reference-reconciliation",
    "feature-reference-reconciliation:ack": "service:feature-reference-reconciliation",
}


def _next_key(field_name: str) -> Any:
    """교체 중에 함께 받는 다음 키의 설정 필드."""

    env = f"KOR_TRAVEL_MAP_API_{field_name.upper()}"
    return Field(
        default=None,
        validation_alias=AliasChoices(f"{env}{NEXT_SUFFIX}", f"{field_name}{_NEXT_FIELD}"),
        description=f"``{env}``의 다음 키. 키를 바꾸는 동안에만 둔다.",
    )


CacheTargetServiceScope = Literal[
    "cache-target:command",
    "cache-target:read",
    "cache-target:claim",
    "cache-target:ack",
    "cache-target:nack",
    "cache-target:snapshot",
    "cache-target:restore-fence",
    "cache-target:recovery",
    "cache-target:recovery-replay",
]
CacheTargetServiceRole = Literal["command", "consumer", "restore", "recovery"]
CurationSnapshotServiceScope = Literal["pinvi:curation-snapshot:read"]

_CACHE_TARGET_SERVICE_SCOPES: frozenset[str] = frozenset(
    {
        "cache-target:command",
        "cache-target:read",
        "cache-target:claim",
        "cache-target:ack",
        "cache-target:nack",
        "cache-target:snapshot",
        "cache-target:restore-fence",
        "cache-target:recovery",
        "cache-target:recovery-replay",
    }
)
_CACHE_TARGET_SERVICE_ROLE_SCOPES: dict[
    CacheTargetServiceRole,
    frozenset[CacheTargetServiceScope],
] = {
    "command": frozenset({"cache-target:command"}),
    "consumer": frozenset(
        {
            "cache-target:read",
            "cache-target:claim",
            "cache-target:ack",
            "cache-target:nack",
            "cache-target:snapshot",
        }
    ),
    "restore": frozenset({"cache-target:restore-fence"}),
    "recovery": frozenset({"cache-target:recovery", "cache-target:recovery-replay"}),
}
_CACHE_TARGET_SERVICE_SCOPES_ROLE: dict[
    frozenset[CacheTargetServiceScope],
    CacheTargetServiceRole,
] = {scopes: role for role, scopes in _CACHE_TARGET_SERVICE_ROLE_SCOPES.items()}


class CacheTargetServicePrincipalSetting(BaseModel):
    """Cache-target service token digest에 결박된 서버 측 principal."""

    model_config = ConfigDict(extra="forbid")

    principal_id: str = Field(
        min_length=1,
        max_length=128,
        description="감사와 idempotency actor에 쓰는 서버 측 principal ID.",
    )
    consumer_id: str = Field(
        min_length=1,
        max_length=128,
        description="claim/ACK/NACK에 결박되는 consumer ID.",
    )
    token_sha256: str = Field(
        min_length=64,
        max_length=64,
        description=(
            "원문 service token의 lowercase SHA-256 hex. 원문 token은 설정에 저장하지 않는다."
        ),
    )
    next_token_sha256: str | None = Field(
        default=None,
        description="다음 키의 SHA-256. 키를 바꾸는 동안에만 둔다.",
    )
    scopes: list[CacheTargetServiceScope] = Field(
        min_length=1,
        description="이 principal이 사용할 수 있는 cache-target scope 목록.",
    )
    external_systems: list[str] = Field(
        min_length=1,
        description="이 principal에 결박된 external_system allowlist.",
    )

    @field_validator("principal_id", "consumer_id")
    @classmethod
    def _validate_identifier(cls, value: str) -> str:
        if _CACHE_TARGET_IDENTIFIER_PATTERN.fullmatch(value) is None:
            raise ValueError(
                "cache target service principal identifiers must use "
                "letters, digits, '.', ':', '_' or '-'"
            )
        return value

    @field_validator("token_sha256", "next_token_sha256")
    @classmethod
    def _validate_token_sha256(cls, value: str | None) -> str | None:
        if value is not None and _LOWER_SHA256_HEX_PATTERN.fullmatch(value) is None:
            raise ValueError("cache target service token digest must be lowercase SHA-256 hex")
        return value

    @field_validator("scopes")
    @classmethod
    def _validate_scopes(
        cls,
        value: list[CacheTargetServiceScope],
    ) -> list[CacheTargetServiceScope]:
        if len(value) != len(set(value)):
            raise ValueError("cache target service scopes must be unique")
        unknown = set(value) - _CACHE_TARGET_SERVICE_SCOPES
        if unknown:
            raise ValueError("cache target service scopes contain an unknown scope")
        if frozenset(value) not in _CACHE_TARGET_SERVICE_SCOPES_ROLE:
            raise ValueError("cache target service scopes must match one exact role profile")
        return value

    @field_validator("external_systems")
    @classmethod
    def _validate_external_systems(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("cache target external_system allowlist must be unique")
        for item in value:
            if _CACHE_TARGET_EXTERNAL_SYSTEM_PATTERN.fullmatch(item) is None:
                raise ValueError(
                    "cache target external_system allowlist values must use "
                    "letters, digits, '.', ':', '_' or '-' and be at most 112 chars"
                )
        if value != sorted(value):
            raise ValueError(
                "cache target external_system allowlist must use canonical sorted order"
            )
        return value


class OpsTimelinePeer(BaseModel):
    """요청 타임라인 병합 대상 앱 하나(설정 고정 목록 — 임의 URL을 받지 않는다, 설계 §9.3·§10)."""

    model_config = ConfigDict(extra="forbid")

    app: str = Field(description="앱 이름(타임라인 항목 ``app``·``meta.sources[].name``).")
    targets: list[str] = Field(
        min_length=1,
        description="이 앱으로 가는 Map 아웃바운드 호출의 ``ops_call_log.target`` 이름들.",
    )
    ops_base_url: str = Field(
        description="그 앱의 ``{ops}`` 접두 절대 URL(예: ``http://geo:12501/v1/ops``).",
    )
    token_header: str = Field(description="서비스 토큰을 싣는 HTTP header 이름.")
    token: SecretStr = Field(description="그 앱이 ``ops:logs``로 받는 서비스 토큰.")
    token_prefix: str = Field(
        default="",
        max_length=16,
        description="token 앞에 붙일 접두(예: ``Bearer ``). 기본 없음.",
    )
    extra_headers: dict[str, str] = Field(
        default_factory=dict,
        description="비밀이 아닌 고정 header(예: scope header). 값에 비밀을 넣지 않는다.",
    )

    @field_validator("app")
    @classmethod
    def _validate_app(cls, value: str) -> str:
        if _OPS_TIMELINE_APP_PATTERN.fullmatch(value) is None:
            raise ValueError("ops timeline peer app must match ^[a-z][a-z0-9-]{0,31}$")
        return value

    @field_validator("ops_base_url")
    @classmethod
    def _validate_base_url(cls, value: str) -> str:
        from urllib.parse import urlsplit

        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("ops timeline peer ops_base_url must be an absolute http(s) URL")
        if parts.query or parts.fragment or parts.username or parts.password:
            raise ValueError("ops timeline peer ops_base_url must not carry query/userinfo")
        return value.rstrip("/")

    @field_validator("token_header")
    @classmethod
    def _validate_token_header(cls, value: str) -> str:
        if _HTTP_HEADER_NAME_PATTERN.fullmatch(value) is None:
            raise ValueError("ops timeline peer token_header must be an HTTP header name")
        return value

    @field_validator("extra_headers")
    @classmethod
    def _validate_extra_headers(cls, value: dict[str, str]) -> dict[str, str]:
        for name, header_value in value.items():
            if _HTTP_HEADER_NAME_PATTERN.fullmatch(name) is None or "\n" in header_value:
                raise ValueError("ops timeline peer extra_headers must be plain HTTP headers")
        return value


def _deployable_secret_shape(raw: str) -> bool:
    """production 배포 가능한 secret 형태 — 앞뒤 공백 없는 32자 이상.

    ``docker/api-entrypoint.sh``의 admin proxy secret 검사와 같은 기준이다.
    내부 공백 금지는 ops token 전용 규칙이라 여기서는 강제하지 않는다.
    """

    return raw == raw.strip() and len(raw) >= 32


#: 자리표시 비밀로 흔한 낱말 — admin BFF(`src/lib/ops-live-ticket.ts`)와 같은 목록이다.
_OPS_LIVE_SECRET_PLACEHOLDERS = (
    "changeme",
    "change_me",
    "change-me",
    "placeholder",
    "example",
    "dummy",
)


def ops_live_ticket_secret_is_usable(raw: str) -> bool:
    """운영 WS ticket 비밀의 형태 — 32바이트 이상, 앞뒤 공백 없음, 자리표시·반복 문자가 아니다.

    admin BFF 발급기와 같은 규칙이다(둘 중 하나만 받아들이면 ticket이 모두 4401이 된다).
    """
    if raw != raw.strip() or len(raw.encode("utf-8")) < 32:
        return False
    lowered = raw.lower()
    if any(word in lowered for word in _OPS_LIVE_SECRET_PLACEHOLDERS):
        return False
    return len(set(raw)) >= 8


def _optional_secret_text(value: object, *, setting_name: str) -> str | None:
    """Pydantic 검증 전후의 optional secret을 같은 규칙으로 안전하게 읽는다."""

    if value is None:
        return None
    if isinstance(value, SecretStr):
        return value.get_secret_value()
    if isinstance(value, str):
        return value
    raise ValueError(f"{setting_name} must be a string when set")


def _validated_cursor_signing_secret(value: object) -> str | None:
    """Cursor signing secret의 단일 형태 정본.

    정상 field validation뿐 아니라 ``model_copy``/``model_construct`` 우회 객체와
    ``create_app`` runtime guard도 이 helper를 호출한다.
    """

    raw = _optional_secret_text(value, setting_name=_CURSOR_SIGNING_SECRET_NAME)
    if raw in (None, ""):
        return None
    if len(raw) < 32 or any(character.isspace() for character in raw):
        raise ValueError(
            f"{_CURSOR_SIGNING_SECRET_NAME} must be at least 32 characters "
            "and contain no whitespace"
        )
    return raw


@dataclass(frozen=True, slots=True)
class InboundCredential:
    """설정된 inbound 자격 증명 하나. 원문은 담지 않고 SHA-256 digest만 든다."""

    name: str
    sha256: str
    scope: str
    slot: Slot = "current"


def _inbound_credential_inventory(
    settings: object,
) -> tuple[list[InboundCredential], list[str]]:
    """``_INBOUND_*`` 목록을 현재 값으로 펼친다. 형태 문제는 민감값 없이 따로 돌려준다.

    ``model_copy``/``model_construct`` 우회 객체도 읽으므로 속성은 ``getattr``로만 본다.
    compose의 ``${X:-}``가 넣는 빈 문자열은 미설정이다(빈 값 둘을 같은 자격 증명으로
    오판하면 기동이 막힌다). 바꿀 수 있는 키는 다음 키도 바로 뒤에 넣는다.
    """

    credentials: list[InboundCredential] = []
    problems: list[str] = []

    def add(name: str, current: object, following: object, scope: str) -> None:
        if isinstance(current, str) and current:
            credentials.append(InboundCredential(name, current, scope))
        if isinstance(following, str) and following:
            if not current:
                problems.append(f"next {name} needs a current one")
            credentials.append(InboundCredential(f"next {name}", following, scope, "next"))

    for name, field_name, env_name, scope in _INBOUND_RAW_CREDENTIALS:
        found: list[str | None] = [None, None]
        fields = [(field_name, env_name)]
        if field_name in _ROTATING_TOKENS:
            fields.append((field_name + _NEXT_FIELD, env_name + NEXT_SUFFIX))
        for index, (field, env) in enumerate(fields):
            try:
                raw = _optional_secret_text(getattr(settings, field, None), setting_name=env)
            except ValueError as exc:
                problems.append(str(exc))
                continue
            if raw:
                found[index] = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        add(name, found[0], found[1], scope)
    for principal in getattr(settings, "cache_target_service_principals", None) or ():
        read = principal.get if isinstance(principal, Mapping) else partial(_attribute, principal)
        principal_id = read("principal_id")
        add(
            f"cache target principal {principal_id} token digest",
            read("token_sha256"),
            read("next_token_sha256"),
            f"{_CACHE_TARGET_KEY_PREFIX}{principal_id}",
        )
    for name, field_name, scope in _INBOUND_DIGEST_CREDENTIALS:
        following = (
            getattr(settings, field_name + _NEXT_FIELD, None)
            if field_name in _ROTATING_DIGESTS
            else None
        )
        add(name, getattr(settings, field_name, None), following, scope)
    return credentials, problems


def _attribute(target: object, name: str) -> object:
    return getattr(target, name, None)


def inbound_service_keys(settings: object) -> tuple[ServiceKey, ...]:
    """설정된 inbound 자격 증명을 공용 확인 함수가 받는 키로. 이름은 권한과 같다.

    cache-target principal은 이름을 따로 쓰므로 ``cache_target_service_keys``에 있다. 형태가 틀린
    값은 빠진다(기동 검증이 이미 거부한다).
    """

    digests: dict[str, dict[Slot, str]] = {}
    for item in _inbound_credential_inventory(settings)[0]:
        if not item.scope.startswith(_CACHE_TARGET_KEY_PREFIX):
            digests.setdefault(item.scope, {})[item.slot] = item.sha256
    return tuple(
        ServiceKey(
            scope,
            current_sha256=found.get("current"),
            next_sha256=found.get("next"),
            scopes=[scope],
            actor=_SERVICE_ACTORS.get(scope),
        )
        for scope, found in digests.items()
    )


def cache_target_service_keys(settings: ApiSettings) -> tuple[ServiceKey, ...]:
    """cache-target principal마다 키 하나. 이름이 ``principal_id``라 소비자 결박을 다시 찾는다."""

    return tuple(
        ServiceKey(
            principal.principal_id,
            current_sha256=principal.token_sha256,
            next_sha256=principal.next_token_sha256,
            scopes=principal.scopes,
            actor="service:cache-target",
        )
        for principal in settings.cache_target_service_principals
    )


def inbound_credential_problems(settings: object) -> list[str]:
    """설정된 inbound 자격 증명이 모두 서로 다른지 본다. 이름만 보고하고 값은 내지 않는다.

    지금 키와 다음 키가 같은 것은 문제가 아니다. 교체를 끝내고 다음 키를 비우지 않은 상태다.
    """

    credentials, problems = _inbound_credential_inventory(settings)
    first_by_digest: dict[str, InboundCredential] = {}
    for credential in credentials:
        earlier = first_by_digest.setdefault(credential.sha256, credential)
        if earlier is not credential and earlier.scope != credential.scope:
            problems.append(f"{credential.name} must be distinct from {earlier.name}")
    return problems


def _unusable_token_problems(settings: object) -> list[str]:
    """운영에서 받지 않을 서비스 키(짧은 값, 예시 값)를 env 이름과 사유로만 알린다."""

    problems: list[str] = []
    for field_name in _ROTATING_TOKENS:
        env = f"KOR_TRAVEL_MAP_API_{field_name.upper()}"
        key = ServiceKey(
            field_name,
            getattr(settings, field_name, None),
            getattr(settings, field_name + _NEXT_FIELD, None),
        )
        problems += [
            f"{env}{NEXT_SUFFIX if slot == 'next' else ''} is not usable: {reason}"
            for slot, reason in key.problems
        ]
    return problems


def ops_telemetry_setting_problems(settings: object) -> list[str]:
    """운영 cursor·요청 로그 client 키와 kid의 형태 문제(값은 내지 않는다). profile과 무관하다."""

    problems: list[str] = []
    for field_name, env_name in (
        ("ops_cursor_secret", _OPS_CURSOR_SECRET_NAME),
        ("ops_cursor_previous_secret", _OPS_CURSOR_PREVIOUS_SECRET_NAME),
        ("ops_request_log_client_secret", _OPS_REQUEST_LOG_CLIENT_SECRET_NAME),
    ):
        try:
            raw = _optional_secret_text(getattr(settings, field_name, None), setting_name=env_name)
        except ValueError as exc:
            problems.append(str(exc))
            continue
        if raw is not None and (len(raw) < 32 or any(ch.isspace() for ch in raw)):
            problems.append(f"{env_name} must be at least 32 characters without whitespace")
    kid = getattr(settings, "ops_cursor_kid", None)
    previous_kid = getattr(settings, "ops_cursor_previous_kid", None)
    for value, env_name in (
        (kid, "KOR_TRAVEL_MAP_API_OPS_CURSOR_KID"),
        (previous_kid, "KOR_TRAVEL_MAP_API_OPS_CURSOR_PREVIOUS_KID"),
    ):
        if value is not None and (
            not isinstance(value, str) or _OPS_CURSOR_KID_PATTERN.fullmatch(value) is None
        ):
            problems.append(f"{env_name} must match ^[A-Za-z0-9][A-Za-z0-9_.-]{{0,31}}$")
    previous_secret = getattr(settings, "ops_cursor_previous_secret", None)
    if (previous_secret is None) != (previous_kid is None):
        problems.append(
            "KOR_TRAVEL_MAP_API_OPS_CURSOR_PREVIOUS_SECRET and "
            "KOR_TRAVEL_MAP_API_OPS_CURSOR_PREVIOUS_KID must be configured together"
        )
    elif previous_kid is not None and previous_kid == kid:
        problems.append(
            "KOR_TRAVEL_MAP_API_OPS_CURSOR_PREVIOUS_KID must differ from "
            "KOR_TRAVEL_MAP_API_OPS_CURSOR_KID"
        )
    return problems


def _admin_feature_create_credential_problems(
    settings: object,
    *,
    require_digest: bool,
) -> list[str]:
    """수동 Feature 생성 digest의 형태와 BFF secret 전제를 민감값 없이 반환한다.

    다른 자격 증명과의 전용성은 ``inbound_credential_problems``의 단일 목록이 본다.
    """

    problems: list[str] = []
    if bool(getattr(settings, "admin_manual_feature_create_enabled", False)):
        try:
            admin_proxy_secret = _optional_secret_text(
                getattr(settings, "admin_proxy_secret", None),
                setting_name="KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET",
            )
        except ValueError as exc:
            problems.append(str(exc))
        else:
            if admin_proxy_secret is None or not _deployable_secret_shape(admin_proxy_secret):
                problems.append(
                    "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET must be set to at least 32 "
                    "characters without surrounding whitespace while manual Feature "
                    "create is enabled"
                )

    digest = getattr(settings, "admin_feature_create_token_sha256", None)
    if digest in (None, ""):
        if require_digest:
            problems.append(f"{_ADMIN_FEATURE_CREATE_TOKEN_SHA256_NAME} must be configured")
        return problems
    if not isinstance(digest, str) or _LOWER_SHA256_HEX_PATTERN.fullmatch(digest) is None:
        problems.append(f"{_ADMIN_FEATURE_CREATE_TOKEN_SHA256_NAME} must be lowercase SHA-256 hex")
    return problems


class ApiSettings(BaseSettings):
    """디버그/관리 API 백엔드 설정 (`KOR_TRAVEL_MAP_API_*` env prefix).

    public read는 API key/service token, admin mutation은 trusted frontend proxy
    actor/secret을 사용한다. 네트워크 계층 SSO/IP allowlist도 함께 적용한다.
    `host`는 ``127.0.0.1`` 기본이다.
    """

    model_config = SettingsConfigDict(
        env_prefix="KOR_TRAVEL_MAP_API_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
        populate_by_name=True,
    )

    host: str = Field(
        default="127.0.0.1",
        description=(
            "FastAPI bind host. 기본 localhost — 운영 시 Cloudflare Tunnel/"
            "SSO 게이트웨이 뒤 (ADR-035)."
        ),
    )
    port: int = Field(
        default=12701,
        description=("FastAPI bind port. 기본 12701 (kor-travel-docker-manager map API 포트)."),
    )
    log_level: str = Field(
        default="info",
        description="uvicorn log level — debug/info/warning/error.",
    )
    profile: str = Field(
        default="local-dev",
        pattern="^(production|local-dev)$",
        description=(
            "실행 profile (ADR-066 D-1, T-VN-01/T-VN-02). ``production``은 "
            "fail-closed로 기동을 검증한다 — admin proxy secret(앞뒤 공백 없는 "
            "32자 이상) 필수, ops surface 활성 시 read/cancel token 필수, features "
            "surface 활성 시 ``public_api_key_required=True``와 service token(앞뒤 "
            "공백 없는 32자 이상) 필수, metrics endpoint 활성 시 metrics token "
            "필수, ``/debug`` 라우터 비활성 필수. secret 미설정 "
            "local-dev fallback은 ``local-dev``에서만 동작한다. Docker "
            "image/compose 기본값은 production이고 코드 기본값은 local-dev다"
            "(비-Docker 로컬 하위호환). env ``KOR_TRAVEL_MAP_API_PROFILE``."
        ),
    )
    debug_routes_enabled: bool = Field(
        default=True,
        description=(
            "``/debug/...`` 라우터 활성 여부. 2026-09-03 현재 이 flag가 가리는 "
            "라우터는 없다 — 마지막 하나였던 MOIS raw detail은 제거됐다. flag와 "
            "production 거부는 남긴다: 표면이 다시 생길 때 운영이 거부해야 한다. "
            "다만 **실제 경계는 flag가 아니라 표면**이므로 production은 마운트된 "
            "``/v1/debug`` 경로 자체를 기동에서 거부한다"
            "(``app._assert_no_production_debug_surface``). "
            "``/admin/...`` 운영 라우터는 별도 flag (Sprint 4+)."
        ),
    )
    features_routes_enabled: bool = Field(
        default=True,
        description=(
            "``/features/...`` 조회 라우터 활성 여부. feature 적재 후 지도/목록 "
            "조회용 (ADR-035). DB(``KOR_TRAVEL_MAP_PG_DSN``) 연결 필요 — DB 없는 "
            "환경에서는 False로 내려 import/기동만 검증."
        ),
    )
    admin_routes_enabled: bool | None = Field(
        default=None,
        description=(
            "``/admin/...`` 운영 라우터 활성 여부. None이면 "
            "``features_routes_enabled`` 값을 따른다. DB 없는 부팅 검증에서는 "
            "features/admin을 함께 False로 내려 write surface를 닫는다."
        ),
    )
    admin_manual_feature_create_enabled: bool = Field(
        default=False,
        description=(
            "``POST /v1/admin/features`` 수동 Feature 생성 route의 배포 kill-switch. "
            "False면 기존 AdminBFF 인증 뒤 ``503 MANUAL_FEATURE_CREATE_NOT_READY``로 "
            "닫는다. env ``KOR_TRAVEL_MAP_API_ADMIN_MANUAL_FEATURE_CREATE_ENABLED``."
        ),
    )
    ops_routes_enabled: bool | None = Field(
        default=None,
        description=(
            "``/ops/...`` 운영 라우터 활성 여부. None이면 "
            "``features_routes_enabled`` 값을 따른다. DB 없는 부팅 검증에서는 "
            "관측·pipeline·dataset API를 함께 닫는다."
        ),
    )
    slow_request_log_ms: int = Field(
        default=1000,
        ge=0,
        description=(
            "요청 시간이 이 값(ms) 이상이면 route template·status·시간·DB 문장 수·DB 시간·"
            "pool 대기·request id를 WARNING 한 줄로 남긴다(T-READ-02). 지표 flag와 무관하다. "
            "0이면 끈다. env ``KOR_TRAVEL_MAP_API_SLOW_REQUEST_LOG_MS``."
        ),
    )
    public_read_budget_ms: int = Field(
        default=4500,
        ge=0,
        description=(
            "공개 읽기 요청 마감(ms, T-READ-03). 요청 도착에서 세고, 남은 시간을 SQL 문장 상한으로 "
            "넘긴다. 넘으면 503 ``READ_TIMEOUT``. PinVi의 읽기 timeout(5초)보다 짧아야 한다. "
            "0이면 끈다. env ``KOR_TRAVEL_MAP_API_PUBLIC_READ_BUDGET_MS``."
        ),
    )
    public_read_slow_budget_ms: int = Field(
        default=14000,
        ge=0,
        description=(
            "``GET /v1/public/festivals/monthly`` 전용 마감(ms). PinVi가 이 route만 15초 기다린다. "
            "0이면 끈다. env ``KOR_TRAVEL_MAP_API_PUBLIC_READ_SLOW_BUDGET_MS``."
        ),
    )
    public_read_pool_wait_ms: int = Field(
        default=2000,
        ge=0,
        description=(
            "공개 읽기의 pool 체크아웃 대기 상한(ms). 넘으면 503 ``POOL_BUSY``. 엔진의 "
            "``pool_timeout``(admin·ops·쓰기)은 바꾸지 않는다. 0이면 요청 마감만 쓴다. "
            "env ``KOR_TRAVEL_MAP_API_PUBLIC_READ_POOL_WAIT_MS``."
        ),
    )
    prometheus_metrics_enabled: bool = Field(
        default=True,
        description=(
            "True면 Prometheus pull scrape용 metrics endpoint와 HTTP request "
            "duration/count/in-flight/response-size 및 DB query duration/count "
            "계측을 활성화한다. 기본 path는 /metrics."
        ),
    )
    prometheus_metrics_path: str = Field(
        default="/metrics",
        pattern=r"^/[A-Za-z0-9/_\-.]*$",
        description=(
            "Prometheus exposition endpoint path. 목표 배포에서 "
            "kor-travel-docker-manager의 Prometheus가 API 포트(기본 12701)의 이 "
            "path를 pull scrape한다(현재 docker-manager prometheus.yml에는 12701 "
            "job이 아직 없어 배포 시 인증과 함께 추가한다 — T-VN-02)."
        ),
    )
    metrics_token: SecretStr | None = Field(
        default=None,
        description=(
            "Prometheus scrape identity token (ADR-066 결정 4, T-VN-02). 설정되면 "
            "metrics endpoint는 ``Authorization: Bearer <token>``이 이 값과 "
            "일치(상수시간 비교)해야 한다. 미설정(None)이면 강제하지 않음"
            "(로컬 scrape 하위호환) — 단 production profile은 metrics endpoint "
            "활성 시 앞뒤 공백 없는 32자 이상 값을 필수화한다. admin proxy "
            "secret·service token·ops token들과 서로 달라야 한다. scrape 측은 "
            "Prometheus scrape_config의 ``authorization``(type Bearer)로 주입한다. "
            "env ``KOR_TRAVEL_MAP_API_METRICS_TOKEN``."
        ),
    )
    cors_allow_origins: list[str] = Field(
        default=[
            "http://localhost:12705",
            "http://127.0.0.1:12705",
        ],
        description=(
            "CORS 허용 origin 목록. frontend(Next.js dev/start, 12705)가 브라우저에서 "
            "backend(12701)로 cross-origin fetch하므로 필요. 내부 debug 도구라 "
            "기본은 localhost frontend만 (ADR-005 — 네트워크 계층이 외부 차단). "
            "env override는 JSON 배열."
        ),
    )
    service_token: SecretStr | None = Field(
        default=None,
        description=(
            "외부 서비스 토큰(ADR-045 D-1 defense-in-depth, ADR-005 amendment). 설정되면 "
            "외부 surface(``/features`` · ``/curated-*`` · ``/categories`` · "
            "``/providers``)는 ``X-Kor-Travel-Map-Service-Token`` 헤더가 이 값과 일치(상수시간 "
            "비교)해야 한다. **미설정(None)이면 강제하지 않음**(intranet/dev 기본, 하위호환 — "
            "운영 인증의 1차 책임은 여전히 infra 계층의 reverse proxy/Cloudflare). "
            "단 production profile은 features surface 활성 시 이 token을 앞뒤 공백 "
            "없는 32자 이상으로 필수화한다(ADR-066 T-VN-01). "
            "``/health`` · ``/readyz`` · ``/version`` · ``/admin`` · ``/ops``는 면제(상태 확인/"
            "operator는 proxy SSO). env ``KOR_TRAVEL_MAP_API_SERVICE_TOKEN``."
        ),
    )
    service_token_next: SecretStr | None = _next_key("service_token")
    cache_target_service_principals: list[CacheTargetServicePrincipalSetting] = Field(
        default_factory=list,
        description=(
            "ADR-081 cache-target service principal registry. 각 entry는 원문 "
            "X-Kor-Travel-Map-Service-Token의 SHA-256 digest를 서버 측 "
            "principal_id/consumer_id/scope/external_system allowlist에 결박한다. "
            "기존 service_token 값만으로는 cache-target 권한을 얻지 못한다. env는 "
            "JSON 배열 ``KOR_TRAVEL_MAP_API_CACHE_TARGET_SERVICE_PRINCIPALS``."
        ),
    )
    ai_research_worker_enabled: bool = False
    pinvi_enrichment_token_sha256: str | None = Field(
        default=None,
        min_length=64,
        max_length=64,
        description="PinVi 공개 장소 보강 쓰기 전용 ServiceToken의 소문자 SHA-256 digest.",
    )
    pinvi_ai_research_token_sha256: str | None = Field(
        default=None,
        min_length=64,
        max_length=64,
        description="PinVi 장소 조사 요청 전용 ServiceToken의 소문자 SHA-256 digest.",
    )
    pinvi_admin_features_read_token_sha256: str | None = Field(
        default=None,
        min_length=64,
        max_length=64,
        description=(
            "PinVi admin Feature 목록/단건 GET 전용 ServiceToken의 lowercase SHA-256 "
            "digest. scope pinvi:admin-features:read이며 admin write 권한은 없다. env "
            "KOR_TRAVEL_MAP_API_PINVI_ADMIN_FEATURES_READ_TOKEN_SHA256."
        ),
    )
    pinvi_curation_snapshot_token_sha256: str | None = Field(
        default=None,
        min_length=64,
        max_length=64,
        description=(
            "PinVi canonical curation snapshot 전용 ServiceToken의 lowercase SHA-256 "
            "digest. generic service/cache-target/admin token은 이 권한을 얻지 못한다. "
            "env ``KOR_TRAVEL_MAP_API_PINVI_CURATION_SNAPSHOT_TOKEN_SHA256``."
        ),
    )
    pinvi_curation_cutover_mapping_token_sha256: str | None = Field(
        default=None,
        min_length=64,
        max_length=64,
        description=(
            "T-VN-40C maintenance window에서만 쓰는 PinVi legacy identity mapping "
            "export 전용 ServiceToken의 lowercase SHA-256 digest. canonical snapshot "
            "read token과 공유하면 안 된다. env "
            "``KOR_TRAVEL_MAP_API_PINVI_CURATION_CUTOVER_MAPPING_TOKEN_SHA256``."
        ),
    )
    feature_request_token_sha256: str | None = Field(
        default=None,
        min_length=64,
        max_length=64,
        description=(
            "Feature 요청 큐 등록 전용 ServiceToken의 lowercase SHA-256 digest. "
            "generic service/cache-target/admin token은 이 쓰기 권한을 얻지 못한다. env "
            "``KOR_TRAVEL_MAP_API_FEATURE_REQUEST_TOKEN_SHA256``."
        ),
    )
    feature_reference_reconciliation_read_token_sha256: str | None = Field(
        default=None,
        min_length=64,
        max_length=64,
        description=(
            "M05 Feature 참조 reconciliation event read/lease 전용 ServiceToken의 "
            "lowercase SHA-256 digest. ack token 및 다른 service token과 공유하지 "
            "않는다. env "
            "``KOR_TRAVEL_MAP_API_FEATURE_REFERENCE_RECONCILIATION_READ_TOKEN_SHA256``."
        ),
    )
    feature_reference_reconciliation_ack_token_sha256: str | None = Field(
        default=None,
        min_length=64,
        max_length=64,
        description=(
            "M05 Feature 참조 reconciliation event ACK 전용 ServiceToken의 lowercase "
            "SHA-256 digest. read token 및 다른 service token과 공유하지 않는다. env "
            "``KOR_TRAVEL_MAP_API_FEATURE_REFERENCE_RECONCILIATION_ACK_TOKEN_SHA256``."
        ),
    )
    pinvi_enrichment_token_sha256_next: str | None = _next_key("pinvi_enrichment_token_sha256")
    pinvi_ai_research_token_sha256_next: str | None = _next_key("pinvi_ai_research_token_sha256")
    pinvi_admin_features_read_token_sha256_next: str | None = _next_key(
        "pinvi_admin_features_read_token_sha256"
    )
    pinvi_curation_snapshot_token_sha256_next: str | None = _next_key(
        "pinvi_curation_snapshot_token_sha256"
    )
    pinvi_curation_cutover_mapping_token_sha256_next: str | None = _next_key(
        "pinvi_curation_cutover_mapping_token_sha256"
    )
    feature_request_token_sha256_next: str | None = _next_key("feature_request_token_sha256")
    feature_reference_reconciliation_read_token_sha256_next: str | None = _next_key(
        "feature_reference_reconciliation_read_token_sha256"
    )
    feature_reference_reconciliation_ack_token_sha256_next: str | None = _next_key(
        "feature_reference_reconciliation_ack_token_sha256"
    )
    cursor_signing_secret: SecretStr | None = Field(
        default=None,
        description=(
            "``/v1/features/search`` stateless cursor HMAC-SHA256 전용 server-only "
            "secret. public API key/service token/admin·ops·metrics secret과 공유하지 "
            "않는다. production에서 features surface 활성 시 공백 없는 32자 이상 "
            "값이 필수다. local-dev 미설정 시 process-local 난수 key를 사용한다."
        ),
    )
    admin_proxy_secret: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET",
            "KOR_TRAVEL_MAP_API_ADMIN_PROXY_SECRET",
        ),
        description=(
            "Next.js admin frontend proxy가 FastAPI admin API 호출 시 넣는 server-only "
            "secret. 설정되면 ``/v1/admin/*`` 요청은 허용된 peer CIDR + "
            "``X-Kor-Travel-Map-Admin-Proxy-Secret`` + "
            "``X-Kor-Travel-Map-Actor``가 모두 맞아야 통과한다. 미설정이면 기존 "
            "로컬/테스트 하위호환으로 admin gate를 강제하지 않는다. API와 frontend가 "
            "공유하는 env 정본은 ``KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET``이다."
        ),
    )
    admin_feature_create_token_sha256: str | None = Field(
        default=None,
        min_length=64,
        max_length=64,
        description=(
            "admin UI BFF의 수동 Feature 생성 전용 raw token을 SHA-256으로 해시한 "
            "lowercase hex digest. API에는 raw token을 저장하지 않는다. env "
            "``KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256``."
        ),
    )
    ops_read_token: SecretStr | None = Field(
        default=None,
        validation_alias="KOR_TRAVEL_MAP_API_OPS_READ_TOKEN",
        description=(
            "PinVi server가 canonical ``/v1/ops/datasets*``·"
            "``/v1/ops/pipeline*``와 잔여 ops 관측 GET을 호출할 때만 사용하는 API-only "
            "token. ``X-Kor-Travel-Map-Ops-Token``으로 전달하며 admin frontend "
            "BFF secret이나 public service token과 공유하지 않는다."
        ),
    )
    ops_cancel_token: SecretStr | None = Field(
        default=None,
        validation_alias="KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN",
        description=(
            "PinVi server가 canonical import-job cancel endpoint 한 곳을 호출할 "
            "때만 사용하는 API-only token. read token과 달라야 하며 schedule, "
            "policy, update-request 등 다른 mutation 권한을 부여하지 않는다."
        ),
    )
    ops_fixture_token: SecretStr | None = Field(
        default=None,
        validation_alias="KOR_TRAVEL_MAP_API_OPS_FIXTURE_TOKEN",
        description=(
            "Docker Manager가 C6c cancel-probe fixture lifecycle endpoint만 호출할 "
            "때 쓰는 API-only token. PinVi의 read/cancel token, admin BFF secret, "
            "public service token과 모두 달라야 한다."
        ),
    )
    ops_logs_token: SecretStr | None = Field(
        default=None,
        validation_alias="KOR_TRAVEL_MAP_API_OPS_LOGS_TOKEN",
        description=(
            "서버 간 ``ops:logs`` scope 전용 API-only token(공용 운영 콘솔 §10.1). "
            "``X-Kor-Travel-Map-Ops-Token`` + ``X-Kor-Travel-Map-Ops-Scope: ops:logs``로 "
            "``GET /v1/ops/logs``·``/v1/ops/system-logs``·"
            "``/v1/ops/timeline/{request_id}``·``/v1/ops/calls/{call_id}``"
            "만 읽는다(PinVi 운영 화면·다른 앱의 타임라인 병합). read/cancel/fixture token과 "
            "독립이고 서로 달라야 한다. 미설정이면 이 principal이 없다."
        ),
    )
    ops_read_token_next: SecretStr | None = _next_key("ops_read_token")
    ops_cancel_token_next: SecretStr | None = _next_key("ops_cancel_token")
    ops_fixture_token_next: SecretStr | None = _next_key("ops_fixture_token")
    ops_logs_token_next: SecretStr | None = _next_key("ops_logs_token")
    ops_principal_required: bool = Field(
        default=False,
        description=(
            "True면 API startup에 read/cancel/fixture token set을 필수로 요구한다. "
            "로컬은 False로 principal을 끌 수 있고 n150 production은 True를 주입한다."
        ),
    )
    legacy_ops_actor: str | None = Field(
        default=None,
        validation_alias="KOR_TRAVEL_MAP_API_OPS_ACTOR",
        exclude=True,
        repr=False,
        description="제거된 configurable ops actor 감지용 startup guard.",
    )
    admin_trusted_proxy_cidrs: list[str] = Field(
        default=["127.0.0.1/32", "::1/128"],
        description=(
            "admin frontend proxy로 신뢰할 FastAPI peer CIDR 목록. 현재 PC 단일 운용은 "
            "localhost만 허용한다. Docker/리버스 프록시 배포 시 프록시 CIDR을 명시한다."
        ),
    )

    @model_validator(mode="before")
    @classmethod
    def _validate_ops_principal_provenance(cls, data: object) -> object:
        """missing/empty provenance를 보존해 부분 설정을 disabled로 접지 않는다."""

        if not isinstance(data, Mapping):
            return data

        missing = object()

        def _input_value(field_name: str, env_name: str) -> object:
            if field_name in data:
                return data[field_name]
            if env_name in data:
                return data[env_name]
            return missing

        read = _input_value(
            "ops_read_token",
            "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN",
        )
        cancel = _input_value(
            "ops_cancel_token",
            "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN",
        )
        fixture = _input_value(
            "ops_fixture_token",
            "KOR_TRAVEL_MAP_API_OPS_FIXTURE_TOKEN",
        )
        tokens = (read, cancel, fixture)
        if any(token is missing for token in tokens) and any(
            token is not missing for token in tokens
        ):
            # docker/api-entrypoint.sh와 동일 문구 (issue #742 lockstep).
            raise ValueError(
                "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN, "
                "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN, and "
                "KOR_TRAVEL_MAP_API_OPS_FIXTURE_TOKEN must be configured together"
            )
        if read is missing:
            return data

        def _input_kind(value: object) -> str:
            raw = value.get_secret_value() if isinstance(value, SecretStr) else value
            if raw is None:
                return "none"
            if raw == "":
                return "empty"
            return "value"

        read_kind = _input_kind(read)
        cancel_kind = _input_kind(cancel)
        fixture_kind = _input_kind(fixture)
        if len({read_kind, cancel_kind, fixture_kind}) != 1:
            raise ValueError(
                "ops read, cancel, and fixture tokens must all be empty or all be non-empty"
            )
        return data

    @field_validator(
        "ops_read_token",
        "ops_read_token_next",
        "ops_cancel_token",
        "ops_cancel_token_next",
        "ops_fixture_token",
        "ops_fixture_token_next",
        "ops_logs_token",
        "ops_logs_token_next",
        mode="before",
    )
    @classmethod
    def _validate_ops_token_shape(cls, value: object) -> object:
        """빈 optional 값은 끄고, 활성 secret은 공백 없는 32자 이상으로 제한한다."""

        if value is None:
            return value
        raw = value.get_secret_value() if isinstance(value, SecretStr) else value
        if not isinstance(raw, str):
            return value
        if raw == "":
            return None
        if any(character.isspace() for character in raw) or len(raw) < 32:
            raise ValueError(
                "ops token must be non-empty, at least 32 characters, and contain no whitespace"
            )
        return value

    @field_validator(
        "ops_live_ticket_secret",
        "ops_alert_telegram_bot_token",
        "ops_alert_telegram_chat_id",
        "ops_app_name",
        mode="before",
    )
    @classmethod
    def _blank_ops_console_env_is_unset(cls, value: object, info: ValidationInfo) -> object:
        """Manager ``ops_console`` 블록의 ``${KT_OPS_…:-}``가 넣는 빈 값은 미설정이다.

        비밀이 없는 배포는 경보가 꺼지고(``disabled``) 실시간 채널이 ticket을 모두 거절할 뿐,
        기동은 막지 않는다. 앱 이름은 기본값.
        """
        raw = value.get_secret_value() if isinstance(value, SecretStr) else value
        if isinstance(raw, str) and raw.strip() == "":
            return "map" if info.field_name == "ops_app_name" else None
        return value

    @field_validator("dagster_internal_graphql_url", mode="before")
    @classmethod
    def _blank_internal_graphql_url_is_unset(cls, value: object) -> object:
        """compose의 ``${X:-}``가 넣는 빈 값은 미설정이다 — 공개 URL을 그대로 호출한다."""

        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("metrics_token", mode="before")
    @classmethod
    def _normalize_metrics_token(cls, value: object) -> object:
        """빈 문자열을 opt-out으로 정규화하고 RFC 6750 token 형태를 강제한다.

        배포 가능한 형태(앞뒤 공백 없는 32자 이상)는 service token과 같은
        기준으로 production matrix(``assert_production_ready``)가 검사한다 —
        root ``.env.example``의 CHANGE_ME placeholder가 local-dev full-stack
        검증을 막지 않게 한다(T-VN-01 service token 패턴). HTTP Bearer credential은
        RFC 6750 ``b64token`` ASCII 범위로 제한해 Starlette의 latin-1 header decode와
        환경변수 UTF-8 인코딩 사이에 서로 다른 표현이 생기지 않게 한다.
        """

        if value is None:
            return value
        raw = value.get_secret_value() if isinstance(value, SecretStr) else value
        if isinstance(raw, str):
            if raw == "":
                return None
            if _BEARER_B64TOKEN_PATTERN.fullmatch(raw) is None:
                raise ValueError(
                    "KOR_TRAVEL_MAP_API_METRICS_TOKEN must use the RFC 6750 "
                    "b64token ASCII character set"
                )
        return value

    @field_validator("cursor_signing_secret", mode="before")
    @classmethod
    def _validate_cursor_signing_secret(cls, value: object) -> object:
        """활성 signing secret은 공백 없는 32자 이상으로 제한한다."""

        raw = _validated_cursor_signing_secret(value)
        if raw is None:
            return None
        return value

    @field_validator("admin_feature_create_token_sha256", mode="before")
    @classmethod
    def _validate_admin_feature_create_token_sha256(cls, value: object) -> object:
        """빈 문자열은 unset으로 접고 lowercase SHA-256 hex만 허용한다."""

        if value is None:
            return value
        if isinstance(value, str):
            if value == "":
                return None
            if _LOWER_SHA256_HEX_PATTERN.fullmatch(value) is None:
                raise ValueError(
                    f"{_ADMIN_FEATURE_CREATE_TOKEN_SHA256_NAME} must be lowercase SHA-256 hex"
                )
        return value

    @model_validator(mode="after")
    def _validate_ops_principal_set(self) -> ApiSettings:
        """C6c principal은 read/cancel/fixture secret set으로만 활성화한다."""

        read = self.ops_read_token
        cancel = self.ops_cancel_token
        fixture = self.ops_fixture_token
        if self.legacy_ops_actor is not None:
            raise ValueError("KOR_TRAVEL_MAP_API_OPS_ACTOR was removed; the audit actor is fixed")
        if len({read is None, cancel is None, fixture is None}) != 1:
            raise ValueError(
                "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN, "
                "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN, and "
                "KOR_TRAVEL_MAP_API_OPS_FIXTURE_TOKEN must be configured together"
            )
        if self.ops_principal_required and (read is None or cancel is None or fixture is None):
            raise ValueError(
                "ops principal is required but read/cancel/fixture tokens are not configured"
            )
        return self

    @model_validator(mode="after")
    def _validate_cache_target_service_principal_registry(self) -> ApiSettings:
        """cache-target principal registry는 설정 시점에 fail-fast 검증한다.

        token digest의 전용성(principal끼리, 다른 자격 증명과)은 단일 목록 검증
        ``_validate_inbound_credentials_distinct``가 본다.
        """

        if not self.cache_target_service_principals:
            return self
        principal_ids: set[str] = set()
        roles_by_binding: dict[
            tuple[str, tuple[str, ...]],
            set[CacheTargetServiceRole],
        ] = {}
        consumer_binding_owners: dict[str, tuple[str, ...]] = {}
        external_system_owners: dict[str, tuple[str, tuple[str, ...]]] = {}
        for principal in self.cache_target_service_principals:
            if principal.principal_id in principal_ids:
                raise ValueError("cache target service principal_id values must be unique")
            role = _CACHE_TARGET_SERVICE_SCOPES_ROLE[frozenset(principal.scopes)]
            external_systems = tuple(principal.external_systems)
            existing_consumer_binding = consumer_binding_owners.setdefault(
                principal.consumer_id,
                external_systems,
            )
            if existing_consumer_binding != external_systems:
                raise ValueError(
                    "cache target consumer_id must own exactly one canonical binding: "
                    f"{principal.consumer_id}"
                )
            binding = (principal.consumer_id, external_systems)
            for external_system in principal.external_systems:
                existing_binding = external_system_owners.setdefault(
                    external_system,
                    binding,
                )
                if existing_binding != binding:
                    raise ValueError(
                        "cache target external_system must have exactly one binding owner: "
                        f"{external_system}"
                    )
            binding_roles = roles_by_binding.setdefault(binding, set())
            if role in binding_roles:
                raise ValueError(
                    f"cache target service binding role must have exactly one principal: {role}"
                )
            principal_ids.add(principal.principal_id)
            binding_roles.add(role)
        for binding, roles in roles_by_binding.items():
            missing_roles = set(_CACHE_TARGET_SERVICE_ROLE_SCOPES) - roles
            if missing_roles:
                consumer_id, external_systems = binding
                raise ValueError(
                    "cache target service binding is missing exact roles for "
                    f"consumer_id={consumer_id}, external_systems={list(external_systems)}: "
                    + ", ".join(sorted(missing_roles))
                )
        return self

    @field_validator(
        *_ROTATING_DIGESTS,
        *(name + _NEXT_FIELD for name in _ROTATING_DIGESTS),
        mode="before",
    )
    @classmethod
    def _validate_scoped_service_token_sha256(cls, value: object) -> object:
        """scoped token의 빈 문자열을 unset(None)으로 정규화한다.

        docker-manager compose는 이 두 env를 ``${NAME:-}``로 항상 주입한다 — PinVi
        raw pair가 비어 있는(T-VN-40 receipt pending, legacy compatible-pair) 배포에서는
        빈 문자열이 들어온다. ``mode="after"`` + ``min_length=64``였을 때 그 빈 문자열이
        ``string_too_short``로 API 기동 자체를 막았다(2026-08-18 prod 0223 rollout에서
        재시작 루프). metrics_token/ops token과 같은 규칙으로 ""는 opt-out이다.
        """

        if value is None:
            return value
        if isinstance(value, str):
            if value == "":
                return None
            if _LOWER_SHA256_HEX_PATTERN.fullmatch(value) is None:
                raise ValueError("Scoped service token digest must be lowercase SHA-256 hex")
        return value

    @model_validator(mode="after")
    def _validate_reconciliation_tokens_paired(self) -> ApiSettings:
        if (self.feature_reference_reconciliation_read_token_sha256 is None) != (
            self.feature_reference_reconciliation_ack_token_sha256 is None
        ):
            raise ValueError(
                "Feature reference reconciliation read and ACK token digests must be "
                "configured together"
            )
        return self

    @model_validator(mode="after")
    def _validate_admin_feature_create_credential(self) -> ApiSettings:
        problems = _admin_feature_create_credential_problems(
            self,
            require_digest=self.admin_manual_feature_create_enabled,
        )
        if problems:
            raise ValueError("; ".join(problems))
        return self

    @model_validator(mode="after")
    def _validate_inbound_credentials_distinct(self) -> ApiSettings:
        """모든 inbound 자격 증명은 서로 다르다. 비교 목록은 ``_INBOUND_*`` 하나뿐이다."""

        problems = inbound_credential_problems(self)
        if problems:
            raise ValueError("; ".join(problems))
        return self

    @property
    def cursor_signing_key(self) -> bytes:
        """설정된 cursor HMAC key 또는 local-dev process-local fallback."""

        raw_cursor_secret = _validated_cursor_signing_secret(self.cursor_signing_secret)
        if raw_cursor_secret is None:
            return _LOCAL_DEV_CURSOR_SIGNING_KEY
        return raw_cursor_secret.encode("utf-8")

    public_api_key_required: bool = Field(
        default=False,
        description=(
            "True면 public REST surface(`/v1/features`, `/v1/public`, `/v1/categories`, "
            "`/v1/providers`, `/v1/curated-*`)에 DB 등록 Map 전용 API key header "
            "검증을 적용한다. trusted admin frontend proxy 또는 service-token 요청은 우회한다."
        ),
    )
    vworld_api_key: SecretStr | None = Field(
        default=None,
        description=(
            "VWorld 지도 key. Map 공개 API 인증과는 다른 provider 자격증명이며, "
            "ops.public_api_keys가 비어 있어도 fallback으로 인정하지 않는다."
        ),
    )
    admin_destructive_enabled: bool = Field(
        default=False,
        validation_alias="KOR_TRAVEL_MAP_API_DESTRUCTIVE_ENABLED",
        description=(
            "파괴적 ``/admin`` 작업(feature deactivate/POI cache target/backup/offline "
            "delete) 허용 여부 kill-switch(defense-in-depth). False면 해당 엔드포인트는 "
            "403. T-VN-H02로 기본값을 ``False``(fail-closed)로 내렸다 — 파괴적 작업이 "
            "필요한 배포(Docker compose·n150 prod)는 env "
            "``KOR_TRAVEL_MAP_API_DESTRUCTIVE_ENABLED=true``를 설정해야 한다. 읽기/관측 "
            "전용 배포는 기본값 그대로 둔다."
        ),
    )
    dagster_url: str = Field(
        default="http://127.0.0.1:12702",
        description=(
            "Dagster webserver base URL. admin UI embed와 backend GraphQL 조회에 "
            "사용한다. Docker API 컨테이너에서는 보통 ``http://dagster:12702``."
        ),
    )
    dagster_graphql_url: str | None = Field(
        default=None,
        description=(
            "Dagster GraphQL의 **공개** endpoint — API 응답의 ``graphql_url``로 보고하고 "
            "링크에 쓴다(C7이 이 값의 sha256을 대조한다). 미설정이면 "
            "``{dagster_url}/graphql``로 계산한다. ``dagster_internal_graphql_url``이 "
            "없으면 backend가 이 URL을 그대로 호출한다(단일 URL 배포와 호환)."
        ),
    )
    dagster_internal_graphql_url: str | None = Field(
        default=None,
        description=(
            "backend가 서버 쪽에서 **호출하는** Dagster GraphQL endpoint. 미설정(빈 값 포함)"
            "이면 ``dagster_graphql_url``을 그대로 호출한다. 공유 Dagster plane(Manager "
            "ADR-54)에서는 loopback webserver(``http://127.0.0.1:11002/graphql``)를 "
            "가리키고, 공개 URL(Basic Auth gateway)은 보고에만 쓴다. 호출하는 이 URL만 "
            "``dagster_allowed_hosts``를 통과해야 한다."
        ),
    )
    dagster_allowed_hosts: list[str] = Field(
        default=["127.0.0.1", "localhost", "::1", "dagster"],
        description=(
            "Backend가 Dagster GraphQL을 호출할 수 있는 host allowlist. "
            "SSRF 방지를 위해 ``dagster_url``과 **호출하는** GraphQL URL"
            "(``dagster_internal_graphql_url``, 없으면 ``dagster_graphql_url``)의 scheme은 "
            "http/https, host는 이 목록 안의 값이어야 한다. 보고만 하는 공개 URL은 호출하지 "
            "않으므로 모양만 검사한다. Docker 기본 host는 ``dagster``이고 로컬 기본은 "
            "``127.0.0.1``."
        ),
    )
    dagster_request_timeout_seconds: float = Field(
        default=3.0,
        ge=0.2,
        le=30.0,
        description="Dagster GraphQL 조회 timeout seconds.",
    )
    dagster_termination_poll_interval_seconds: float = Field(
        default=0.25,
        ge=0.05,
        le=5.0,
        description="Dagster run 종료 재확인 poll 간격(초).",
    )
    dagster_termination_timeout_seconds: float = Field(
        default=30.0,
        ge=1.0,
        le=300.0,
        description="SAFE_TERMINATE 뒤 terminal 상태를 기다리는 전체 제한 시간(초).",
    )
    mois_source_sync_ttl_hours: int = Field(
        default=24,
        ge=0,
        validation_alias="KOR_TRAVEL_MAP_MOIS_SOURCE_SYNC_TTL_HOURS",
        description=(
            "MOIS 적재 요청 전 mois_localdata_source_sync 최근 SUCCESS run을 "
            "유효하게 보는 최대 경과 시간. Dagster/source 정본과 같은 "
            "KOR_TRAVEL_MAP_MOIS_SOURCE_SYNC_TTL_HOURS를 읽는다. 0이면 "
            "MOIS 적재 요청을 차단한다."
        ),
    )
    pipeline_cancellation_retry_after_seconds: int = Field(
        default=3,
        ge=1,
        le=300,
        description="pipeline cancellation 409/502/503 Retry-After 초.",
    )
    pipeline_cancellation_root_retry_limit: int = Field(
        default=3,
        ge=1,
        le=10,
        description="preliminary resolve와 lease 사이 canonical root 변경 재시도 횟수.",
    )
    pipeline_cancellation_lease_reload_attempts: int = Field(
        default=3,
        ge=1,
        le=20,
        description="lease 경합 때 winner의 durable attempt를 bounded reload하는 횟수.",
    )
    pipeline_cancellation_lease_reload_interval_seconds: float = Field(
        default=0.05,
        ge=0.0,
        le=1.0,
        description="lease loser의 DB-only current attempt 재조회 간격(초).",
    )
    ops_telemetry_enabled: bool = Field(
        default=True,
        description=(
            "공용 운영 콘솔 텔레메트리(§9) — 요청 로그 미들웨어(``ops.ops_request_log``)·"
            "system 로그 handler(``ops.ops_log`` + ``log.tail``)·아웃바운드 호출 로그"
            "(``ops.ops_call_log``). "
            "기록은 손실 허용 큐라 업무 요청을 막지 않는다. 요청 ID 미들웨어는 이 값과 무관하게 "
            "언제나 켠다. env ``KOR_TRAVEL_MAP_API_OPS_TELEMETRY_ENABLED``."
        ),
    )
    ops_log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = Field(
        default="WARNING",
        description=(
            "``ops.ops_log``에 저장(과 ``log.tail`` 발행)할 최소 수준(설계 §6.2 기본 WARNING). "
            "낮추면 부피는 앱 책임이다."
        ),
    )
    ops_request_log_sample_rate: float = Field(
        default=0.1,
        ge=0.0,
        le=1.0,
        description=(
            "``ops.ops_request_log`` 표본 비율 — 오류(≥400)·느린 요청·쓰기는 전부, 나머지 "
            "읽기(GET·HEAD·OPTIONS)만 이 비율(설계 §9.2, 기본 10%)."
        ),
    )
    ops_request_log_slow_ms: int = Field(
        default=1000,
        ge=1,
        description="이 시간(ms) 이상인 요청은 표본과 무관하게 ``ops.ops_request_log``에 남긴다.",
    )
    ops_request_log_client_secret: SecretStr | None = Field(
        default=None,
        description=(
            "요청 로그 ``client`` 열(IP의 HMAC, 설계 §10 — IP 해시가 아니다) 키. 32자 이상. "
            "미설정이면 ``cursor_signing_secret``에서 용도 분리 파생한 키, 그것도 없으면 "
            "프로세스 난수 키."
        ),
    )
    ops_cursor_secret: SecretStr | None = Field(
        default=None,
        description=(
            "운영 목록 cursor(S3, common ``ops.cursor``) HMAC 서명 키 — 현재 ``kid``"
            "(``ops_cursor_kid``)로 서명한다. 공백 없는 32자 이상, 다른 inbound 자격 증명과 "
            "달라야 한다. 미설정이면 ``cursor_signing_secret``에서 용도 분리(HMAC label) 파생한 "
            "키(kid ``derived-1``)를 쓴다 — 별도 env 없이도 프로세스·재기동 사이 cursor가 "
            "유효하다. 둘 다 없으면(local-dev) 프로세스 난수 키."
        ),
    )
    ops_cursor_kid: str = Field(
        default="k1",
        description="``ops_cursor_secret``의 key id(cursor payload ``kid``). 교체 때 바꾼다.",
    )
    ops_cursor_previous_secret: SecretStr | None = Field(
        default=None,
        description=(
            "키 교체 중 **검증만** 하는 옛 cursor 키(한 주기 유지 뒤 지운다). "
            "``ops_cursor_previous_kid``와 짝이다."
        ),
    )
    ops_cursor_previous_kid: str | None = Field(
        default=None,
        description="``ops_cursor_previous_secret``의 key id. 현재 ``kid``와 달라야 한다.",
    )
    ops_timeline_peers: list[OpsTimelinePeer] = Field(
        default_factory=list,
        description=(
            "요청 타임라인 병합(설계 §9.3)이 부를 수 있는 다른 kor-travel 앱의 고정 목록. "
            "``ops.ops_call_log``에 그 앱의 ``targets``로 간 호출이 있으면 "
            "``GET {ops_base_url}/timeline/{request_id}?local_only=true``를 부른다(깊이 1, "
            "앱당 2초·전체 4초). 임의 URL은 받지 않는다(SSRF). env "
            "``KOR_TRAVEL_MAP_API_OPS_TIMELINE_PEERS``(JSON 배열)."
        ),
    )
    ops_prometheus_url: str = Field(
        default="",
        validation_alias=AliasChoices("KT_OPS_PROMETHEUS_URL", "ops_prometheus_url"),
        exclude=True,
        repr=False,
    )
    ops_live_ticket_secret: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("KT_OPS_LIVE_TICKET_SECRET", "ops_live_ticket_secret"),
        description=(
            "``WS /v1/ops/live`` 1회용 ticket(``kt1.``, kor-travel-common ``ops.ticket``) HMAC "
            "검증 키. admin BFF(발급)와 API(검증)가 **같은 값**을 공유한다 — env 정본은 Manager가 "
            "앱마다 두 컨테이너에 주입하는 ``KT_OPS_LIVE_TICKET_SECRET``. 앞뒤 공백 없는 32자 "
            "이상, 다른 inbound 자격 증명과 달라야 한다. 미설정이면 프로세스 난수 키를 써서 "
            "모든 ticket이 4401로 거절된다(fail-closed)."
        ),
    )
    ops_live_allowed_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://127.0.0.1:12705", "http://localhost:12705"],
        validation_alias=AliasChoices("KT_OPS_LIVE_ALLOWED_ORIGINS", "ops_live_allowed_origins"),
        description=(
            "``WS /v1/ops/live``가 받는 브라우저 ``Origin``(admin UI origin) 허용 목록. 밖의 "
            "연결은 accept 전에 HTTP 403으로 거절한다(CSWSH 방지, 설계 §5.2). env 정본은 "
            "Manager가 registry ``ops_console``에서 파생해 다섯 앱 API에 주입하는 "
            "``KT_OPS_LIVE_ALLOWED_ORIGINS``(공백·쉼표로 여럿, 끝 ``/``는 무시). 값이 비어 "
            "있으면 모든 WS를 거절한다(fail-closed). "
            "env가 없을 때만 개발 기본값(loopback admin UI)을 쓴다."
        ),
    )
    ops_bridge_enabled: bool = Field(
        default=False,
        description=(
            "운영 콘솔 Dagster 브리지(API lifespan task, ``kortravelmap.api.ops_bridge``)를 "
            "띄울지. 켜면 프로세스마다 브리지가 떠 전용 NullPool DB 연결의 advisory 잠금으로 "
            "leader 하나를 뽑고, leader만 Dagster run·step·schedule·sensor 변화를 원장 "
            "이벤트로 바꾸며 run 요약·실패 서명·경보를 남긴다. 운영(n150) 배포는 ``true``. "
            "기본 ``false``(시험·OpenAPI export·DB 없는 실행). env "
            "``KOR_TRAVEL_MAP_API_OPS_BRIDGE_ENABLED``."
        ),
    )
    ops_bridge_active_interval_seconds: float = Field(
        default=2.0,
        ge=0.5,
        le=60.0,
        description="브리지 주기 — 진행 중 run이 있을 때(초, 설계 §6.1 기본 2초).",
    )
    ops_bridge_idle_interval_seconds: float = Field(
        default=5.0,
        ge=1.0,
        le=300.0,
        description="브리지 주기 — 진행 중 run이 없을 때(초, 설계 §6.1 기본 5초).",
    )
    ops_bridge_catalog_interval_seconds: float = Field(
        default=60.0,
        ge=10.0,
        le=3600.0,
        description=(
            "schedule·sensor·location 상태·``dependency.health``·경보 sweeper 주기(초, 기본 60)."
        ),
    )
    ops_alert_telegram_bot_token: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("KT_OPS_TELEGRAM_BOT_TOKEN"),
        description=(
            "실패 서명 경보를 보내는 **공용 운영 Telegram bot** token(설계 §8, 소유자 결정 "
            "Q4 — 다섯 앱이 같은 bot·같은 운영 그룹을 쓰고 값은 각 앱 배포가 보관한다). chat "
            "id와 둘 다 있어야 경보가 켜진다. 없으면 전달 기록은 ``disabled``로 남고 보내지 않는다."
        ),
    )
    ops_alert_telegram_chat_id: str | None = Field(
        default=None,
        validation_alias=AliasChoices("KT_OPS_TELEGRAM_CHAT_ID"),
        pattern=r"^-[0-9]{1,20}$",
        description=(
            "경보를 받는 운영 **그룹** chat id(음수). bot 자신의 id(양수)를 넣으면 Telegram이 "
            "403을 준다 — 그래서 음수만 받는다."
        ),
    )
    ops_app_name: str = Field(
        default="map",
        validation_alias=AliasChoices("KT_OPS_APP"),
        pattern=r"^[a-z][a-z0-9_-]{0,31}$",
        description=(
            "공용 운영 env(Manager ``ops_console`` 블록이 주입) — 경보 첫 줄 ``[<app>]``의 앱 "
            "이름. env ``KT_OPS_APP``, 기본 ``map``."
        ),
    )
    ops_launchable_jobs: list[str] = Field(
        default_factory=list,
        description=(
            "운영 동작 ``job.launch``(target kind ``job``)로 기본 설정 실행을 허용하는 Map job "
            "이름 목록. 비어 있으면 job 직접 실행은 모두 ``blocked``(``JOB_NOT_LAUNCHABLE``)다 — "
            "schedule을 target으로 한 1회 실행은 이 목록과 무관하다. env "
            "``KOR_TRAVEL_MAP_API_OPS_LAUNCHABLE_JOBS``(JSON 배열)."
        ),
    )

    @field_validator("ops_live_allowed_origins", mode="before")
    @classmethod
    def _split_ops_live_origins(cls, value: object) -> object:
        if isinstance(value, str):
            value = [part for part in value.replace(",", " ").split() if part]
        if isinstance(value, list | tuple):
            # 기존 HTTP 설정과 정확 일치를 유지한다. 대소문자·기본 포트를 바꾸면
            # 허용하지 않았던 브라우저 Origin까지 일치할 수 있어 검증만 공통화한다.
            origins = (str(item).strip().rstrip("/") for item in value)
            return [origin for origin in origins if normalize_origin(origin, http="allow")]
        return value

    ops_live_accept_close_settle_seconds: float = Field(
        default=0.25,
        ge=0.0,
        le=5.0,
        description=(
            "ops live WebSocket 인증/lease 거절(4401·4408 등)에서 accept(101) 이후 "
            "close frame 전송까지의 settle 대기(초). ASGI에는 transport drain "
            "acknowledgement가 없어 accept와 close가 한 write로 coalesce되면 브라우저 "
            "WebSocket API가 정확한 close code를 관측하지 못하고 1006으로 뭉갠다. "
            "프로덕션 리버스 프록시 엣지를 경유하면 이 창이 충분히 커야 브라우저가 "
            "4401/4408을 받는다(#810 후속 — 10ms는 엣지 delivery에 부족했다). 기본 "
            "0.25s, 0이면 settle 없이 즉시 닫는다(loopback 전용). env "
            "``KOR_TRAVEL_MAP_API_OPS_LIVE_ACCEPT_CLOSE_SETTLE_SECONDS``."
        ),
    )
    dagster_repository_name: str = Field(
        default="__repository__",
        min_length=1,
        description=(
            "Dagster GraphQL repositoryName. launch selector이자 조회 범위다 — "
            "repository·schedule·run 조회를 전부 이 repository로 좁힌다."
        ),
    )
    dagster_repository_location_name: str = Field(
        default="kortravelmap.dagster.definitions",
        min_length=1,
        description=(
            "Dagster GraphQL repositoryLocationName(``docker/workspace.yaml``의 "
            "``location_name``이 정본). webserver 하나가 여러 프로젝트를 싣는 공유 "
            "Dagster plane에서도 Map 것만 보도록 repository·schedule·run 조회를 전부 "
            "이 code location으로 좁힌다."
        ),
    )
    backup_root: Path = Field(
        default=Path("data/backups"),
        description="Standalone backup artifact root directory.",
    )
    backup_project_root: Path = Field(
        default=Path("."),
        description="Host project root used as cwd for backup command execution.",
    )
    backup_script_path: Path = Field(
        default=Path("scripts/docker-backup.sh"),
        description="Backup script path. Relative paths are resolved from backup_project_root.",
    )
    backup_command_enabled: bool = Field(
        default=False,
        description=(
            "True면 /admin/backups command execution을 허용한다. 기본 False는 plan-only 모드."
        ),
    )
    backup_command_timeout_seconds: float = Field(
        default=1800.0,
        ge=1.0,
        le=21600.0,
        description="Backup command execution timeout seconds.",
    )
    db_backup_root: Path | None = Field(
        default=None,
        description=(
            "Manager가 공용 엔진(``kortravelcommon.db_backup`` manifest v1)으로 만드는 "
            "DB 백업 root(``<root>/<role>/<backup_id>/``). 읽기 전용 mount를 가리킨다. "
            "None이면 ``GET /admin/backups/history``가 빈 이력과 ``configured=false``를 "
            "돌려준다. Map은 이 root에 쓰지 않는다."
        ),
    )
    db_backup_expected_interval_hours: float | None = Field(
        default=None,
        gt=0.0,
        le=24.0 * 31,
        description=(
            "Map 역할(``map_app``·``map_dagster``)의 기대 백업 간격(시간). 값이 있으면 "
            "admin 이력 표가 최신 백업이 1.25배를 넘을 때 신선도 경고를 낸다. 주기 정본은 "
            "Manager cron이므로 그 값과 맞춰 둔다."
        ),
    )

    @property
    def is_production(self) -> bool:
        """production profile 여부 (ADR-066 fail-closed 검증 대상)."""

        return self.profile == "production"

    @property
    def resolved_admin_routes_enabled(self) -> bool:
        """``None``이면 features flag를 따르는 admin 라우터 활성 최종값."""

        if self.admin_routes_enabled is None:
            return self.features_routes_enabled
        return self.admin_routes_enabled

    @property
    def resolved_ops_routes_enabled(self) -> bool:
        """``None``이면 features flag를 따르는 ops 라우터 활성 최종값."""

        if self.ops_routes_enabled is None:
            return self.features_routes_enabled
        return self.ops_routes_enabled

    def assert_production_ready(self) -> None:
        """ADR-066 D-1의 production 불변식을 검증한다.

        secret 미설정 fallback(admin actor ``local-dev`` 통과, keyless public read,
        ``/debug`` mount)은 non-production profile에서만 허용한다. Docker 밖
        배포도 같은 검증을 받도록 entrypoint(shell)가 아닌 settings에서 검사하며,
        admin/service secret 기준은 ``docker/api-entrypoint.sh``의 admin secret과
        동일하다(앞뒤 공백 없는 32자 이상). cursor secret 형태와 모든 inbound 자격 증명의
        전용성은 profile과 무관하게 재검증해 Pydantic validator 우회도 fail-closed한다.
        """

        problems: list[str] = []

        cursor_secret_raw: str | None = None
        try:
            cursor_secret_raw = _validated_cursor_signing_secret(self.cursor_signing_secret)
        except ValueError as exc:
            problems.append(str(exc))

        problems.extend(
            _admin_feature_create_credential_problems(
                self,
                require_digest=(self.is_production or self.admin_manual_feature_create_enabled),
            )
        )
        # 우회 객체(model_copy/model_construct)도 같은 단일 목록으로 전용성을 다시 본다.
        # 형태 문제는 cursor 검사와 같은 문구가 나올 수 있어 순서를 지키며 한 번만 남긴다.
        problems.extend(inbound_credential_problems(self))
        problems.extend(ops_telemetry_setting_problems(self))
        # ops live ticket 비밀은 없으면 WS가 전부 4401로 닫힌다(fail-closed) — production
        # 필수로 두지 않는다. 설정했다면 common 검증기가 요구하는 형태(32바이트 이상)여야
        # 한다 — 짧은 키는 연결마다 검증기 ValueError(→ 1013)가 되어 원인이 숨는다.
        try:
            live_secret = _optional_secret_text(
                self.ops_live_ticket_secret,
                setting_name="KT_OPS_LIVE_TICKET_SECRET",
            )
        except ValueError as exc:
            problems.append(str(exc))
        else:
            if live_secret is not None and not ops_live_ticket_secret_is_usable(live_secret):
                problems.append(
                    "KT_OPS_LIVE_TICKET_SECRET must be at least 32 bytes without surrounding "
                    "whitespace and must not be a placeholder when set"
                )
        problems = list(dict.fromkeys(problems))

        if not self.is_production:
            if problems:
                raise ValueError("runtime settings are invalid: " + "; ".join(problems))
            return

        admin_secret: str | None = None
        try:
            admin_secret = _optional_secret_text(
                self.admin_proxy_secret,
                setting_name="KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET",
            )
        except ValueError as exc:
            problems.append(str(exc))
        if admin_secret is None or not _deployable_secret_shape(admin_secret):
            problems.append(
                "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET must be set to at least 32 "
                "characters without surrounding whitespace"
            )

        if self.resolved_ops_routes_enabled and (
            self.ops_read_token is None
            or self.ops_cancel_token is None
            or self.ops_fixture_token is None
        ):
            problems.append(
                "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN, "
                "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN, and "
                "KOR_TRAVEL_MAP_API_OPS_FIXTURE_TOKEN must be configured while "
                "the ops surface is enabled"
            )

        if self.features_routes_enabled and not self.public_api_key_required:
            problems.append(
                "KOR_TRAVEL_MAP_API_PUBLIC_API_KEY_REQUIRED must be true while "
                "the public features surface is enabled"
            )

        if self.features_routes_enabled and cursor_secret_raw is None:
            problems.append(
                "KOR_TRAVEL_MAP_API_CURSOR_SIGNING_SECRET must be set to at least 32 "
                "characters without whitespace "
                "while the public features surface is enabled"
            )

        if self.debug_routes_enabled:
            problems.append(
                "KOR_TRAVEL_MAP_API_DEBUG_ROUTES_ENABLED must be false because "
                "/debug routes have no authentication"
            )

        # ADR-066 결정 4 (T-VN-02) — `/metrics`는 scrape identity 경계로만
        # 노출한다. service token과 같은 배포 가능 형태 기준을 적용한다.
        metrics_token_raw: str | None = None
        try:
            metrics_token_raw = _optional_secret_text(
                self.metrics_token,
                setting_name="KOR_TRAVEL_MAP_API_METRICS_TOKEN",
            )
        except ValueError as exc:
            problems.append(str(exc))
        if self.prometheus_metrics_enabled:
            if metrics_token_raw is None or not _deployable_secret_shape(metrics_token_raw):
                problems.append(
                    "KOR_TRAVEL_MAP_API_METRICS_TOKEN must be set to at least 32 "
                    "characters without surrounding whitespace while the "
                    "Prometheus metrics endpoint is enabled"
                )
        elif metrics_token_raw is not None and not _deployable_secret_shape(metrics_token_raw):
            problems.append(
                "KOR_TRAVEL_MAP_API_METRICS_TOKEN must be at least 32 characters "
                "without surrounding whitespace when set"
            )

        service_token_raw: str | None = None
        try:
            service_token_raw = _optional_secret_text(
                self.service_token,
                setting_name="KOR_TRAVEL_MAP_API_SERVICE_TOKEN",
            )
        except ValueError as exc:
            problems.append(str(exc))
        if self.features_routes_enabled:
            # D-1-2의 service secret: `/v1/features/batch` 같은 service surface가
            # public key로만 조용히 격하되지 않도록 features surface에서는 필수다.
            if service_token_raw is None or not _deployable_secret_shape(service_token_raw):
                problems.append(
                    "KOR_TRAVEL_MAP_API_SERVICE_TOKEN must be set to at least 32 "
                    "characters without surrounding whitespace while the public "
                    "features surface is enabled"
                )
        elif service_token_raw is not None and not _deployable_secret_shape(service_token_raw):
            problems.append(
                "KOR_TRAVEL_MAP_API_SERVICE_TOKEN must be at least 32 characters "
                "without surrounding whitespace when set"
            )

        problems += _unusable_token_problems(self)

        if problems:
            raise ValueError(
                "production profile is fail-closed (ADR-066): "
                + "; ".join(dict.fromkeys(problems))
            )

    @model_validator(mode="after")
    def _validate_production_fail_closed(self) -> ApiSettings:
        """정상 settings 생성 시 production 불변식을 적용한다."""

        self.assert_production_ready()
        return self
