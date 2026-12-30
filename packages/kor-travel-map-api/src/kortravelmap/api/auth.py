"""``kortravelmap.api.auth`` — 앱 레벨 service-token / 파괴적 작업 게이트.

ADR-045 D-1 defense-in-depth (ADR-005 amendment): 운영 인증의 **1차 책임은 infra
계층**(reverse proxy / Cloudflare Tunnel SSO + IP allowlist)이고, 본 모듈은 그 위에
얇은 앱 레벨 방어를 더한다(네트워크를 무조건 신뢰하지 않기 위함).

- 서버끼리 쓰는 키는 공용 ``kortravelcommon.service_tokens``가 확인한다. 키마다 지금 키와 다음 키를
  함께 받고, 권한은 키에 붙는다(:func:`~kortravelmap.api.settings.inbound_service_keys`). 메서드와
  경로 결박, 응답 코드는 이 모듈이 정한다.
- ``require_service_token`` — ``settings.service_token`` 설정 시 외부 surface에서
  ``X-Kor-Travel-Map-Service-Token`` 헤더를 검증. 미설정이면 통과(intranet/dev 하위호환).
- ``require_ops_operator`` — canonical datasets/pipeline과 ops 관측 read에 trusted
  frontend BFF, read-only principal 또는 exact import-job cancel principal만 허용.
- ``require_admin_destructive_enabled`` — 파괴적 ``/admin`` 작업 kill-switch(관리자 역할 필요).
- 관리자 역할(``viewer`` ⊂ ``operator`` ⊂ ``admin``) — BFF가 넘긴 ``X-Kor-Travel-Map-Roles``를
  ``require_admin_frontend``·``require_ops_operator``가 route 등급
  (:mod:`kortravelmap.api.admin_roles`)과 대조한다.

``APIKeyHeader``를 ``Security``로 의존하므로 OpenAPI ``securitySchemes``에 자동
선언되고, 적용된 엔드포인트에 ``security`` 요구가 기록된다(계약 문서화).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Final, Protocol

from fastapi import Depends, Header, HTTPException, Request, Security, status
from fastapi.security import APIKeyHeader
from kortravelcommon.auth import constant_time_equal, peer_in_networks
from kortravelcommon.callers import Caller
from kortravelcommon.external_keys.runtime import ApiKeyRejected, PublicApiKeys
from kortravelcommon.service_tokens import (
    ServiceKey,
    ServiceTokenRejected,
    ServiceTokenUsage,
    match_service_token,
)
from kortravelcommon.web.callers import note_caller
from kortravelcommon.web.external_keys import public_api_key_rejection
from kortravelcommon.web.metrics_auth import MIN_METRICS_TOKEN_LENGTH, matches_metrics_bearer
from pydantic import BaseModel

from kortravelmap.api.admin_roles import (
    ADMIN,
    ADMIN_ROLES_HEADER,
    ALL_ROLES,
    require_route_role,
    required_route_role,
    resolve_request_roles,
)
from kortravelmap.api.public_keys import EXTERNAL_READ
from kortravelmap.api.response import ProblemDetail
from kortravelmap.api.settings import (
    CacheTargetServiceScope,
    cache_target_service_keys,
    inbound_service_keys,
)

if TYPE_CHECKING:
    from kortravelmap.api.settings import ApiSettings

__all__ = [
    "ADMIN_ACTOR_HEADER",
    "ADMIN_FEATURE_CREATE_TOKEN_HEADER",
    "ADMIN_PROXY_SECRET_HEADER",
    "CACHE_TARGET_CONSUMER_HEADER",
    "METRICS_AUTHORIZATION_SCHEME",
    "OPS_ACTOR",
    "OPS_FIXTURE_ACTOR",
    "OPS_SCOPE_HEADER",
    "OPS_TOKEN_HEADER",
    "OPS_AUTH_ERROR_RESPONSES",
    "LEGACY_PUBLIC_API_KEY_HEADER",
    "PUBLIC_API_KEY_HEADER",
    "SERVICE_TOKEN_HEADER",
    "AdminManualFeatureCreateContext",
    "AdminProxyContext",
    "CacheTargetServicePrincipalContext",
    "CurationSnapshotServicePrincipalContext",
    "FeatureRequestServiceContext",
    "FeatureReferenceReconciliationServiceContext",
    "OpsOperatorContext",
    "OpsFixtureContext",
    "require_cache_target_service_principal",
    "require_cache_target_service_scope",
    "require_curation_cutover_service_principal",
    "require_curation_snapshot_service_principal",
    "require_pinvi_enrichment_service_principal",
    "require_pinvi_ai_research_service_principal",
    "require_pinvi_admin_features_read_service_principal",
    "require_feature_request_service_principal",
    "require_feature_reference_reconciliation_ack_service_principal",
    "require_feature_reference_reconciliation_read_service_principal",
    "require_admin_manual_feature_create",
    "require_admin_frontend",
    "require_metrics_token",
    "require_ops_operator",
    "require_ops_scope",
    "build_request_id_trust",
    "OPS_ADMIN_SCOPES",
    "require_ops_fixture_principal",
    "require_service_token",
    "require_public_api_key",
    "require_admin_destructive_enabled",
    "require_admin_role",
    "resolve_admin_proxy_context",
    "service_token_matches",
]

ADMIN_ACTOR_HEADER = "X-Kor-Travel-Map-Actor"
ADMIN_FEATURE_CREATE_TOKEN_HEADER = "X-Kor-Travel-Map-Admin-Feature-Create-Token"
ADMIN_PROXY_SECRET_HEADER = "X-Kor-Travel-Map-Admin-Proxy-Secret"
CACHE_TARGET_CONSUMER_HEADER = "X-Kor-Travel-Map-Cache-Target-Consumer"
METRICS_AUTHORIZATION_SCHEME = "Bearer"
OPS_ACTOR = "service:pinvi"
OPS_FIXTURE_ACTOR = "service:docker-manager"
OPS_SCOPE_HEADER = "X-Kor-Travel-Map-Ops-Scope"
OPS_TOKEN_HEADER = "X-Kor-Travel-Map-Ops-Token"
PUBLIC_API_KEY_HEADER = EXTERNAL_READ.header
LEGACY_PUBLIC_API_KEY_HEADER = "X-Kor-Travel-Map-Api-Key"
SERVICE_TOKEN_HEADER = "X-Kor-Travel-Map-Service-Token"

OPS_AUTH_ERROR_RESPONSES: dict[int | str, dict[str, object]] = {
    401: {
        "model": ProblemDetail,
        "description": f"{OPS_TOKEN_HEADER} 누락",
    },
    403: {
        "model": ProblemDetail,
        "description": ("token 불일치 또는 token에 결박되지 않은 scope/method/exact path 요청"),
    },
    422: {
        "model": ProblemDetail,
        "description": f"{OPS_SCOPE_HEADER} 누락 또는 알 수 없는 scope",
    },
}

_OPS_CANCEL_PATH_PATTERN = re.compile(
    r"\A/v1/ops/pipeline/executions/import_job/"
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}/cancel\Z"
)
#: ``ops:logs`` token이 닿는 exact 경로(설계 §10.1) — 로그·타임라인·호출 한 건. 다른 ops 경로는
#: 이 token으로 읽지 못한다(endpoint scope 검사보다 앞의 경로 결박).
_OPS_LOGS_PATH_PATTERN = re.compile(
    r"\A/v1/ops/(?:logs|system-logs|timeline/[^/]+|calls/(?!outbound\Z|inbound\Z)[^/]+)\Z"
)
#: 관리자 세션(BFF)의 읽기 scope. 동작 권한은 세션 역할(``OpsOperatorContext.roles``)로 따로 본다.
OPS_ADMIN_SCOPES: frozenset[str] = frozenset({"ops:read", "ops:logs", "ops:metrics"})
_OPS_FIXTURE_PATH_PATTERN = re.compile(
    r"\A/v1/ops/contract-fixtures/c6c-cancel-probe/"
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
    r"(?:/finalize)?\Z"
)

# auto_error=False — 토큰 미설정(opt-out) 환경에서 헤더가 없어도 통과시키기 위해
# 강제 401을 끄고, 실제 검증은 dependency 함수가 한다(설정 유무에 따라 분기).
_service_token_scheme = APIKeyHeader(
    name=SERVICE_TOKEN_HEADER,
    scheme_name="ServiceToken",
    auto_error=False,
    description="외부 서비스 호출 토큰 (ADR-045 D-1).",
)

_admin_proxy_secret_scheme = APIKeyHeader(
    name=ADMIN_PROXY_SECRET_HEADER,
    scheme_name="AdminBFF",
    auto_error=False,
    description=(
        "trusted admin frontend BFF가 주입하는 server-only secret. 허용된 peer CIDR과 "
        f"{ADMIN_ACTOR_HEADER} actor header도 함께 검증한다."
    ),
)

_admin_feature_create_token_scheme = APIKeyHeader(
    name=ADMIN_FEATURE_CREATE_TOKEN_HEADER,
    scheme_name="AdminFeatureCreateBFF",
    auto_error=False,
    description=(
        "trusted admin frontend BFF가 수동 Feature 생성 요청에만 주입하는 "
        "server-only 전용 token. AdminBFF와 함께 검증한다."
    ),
)

_ops_token_scheme = APIKeyHeader(
    name=OPS_TOKEN_HEADER,
    scheme_name="OpsToken",
    auto_error=False,
    description=(
        "ops server-to-server read/cancel token. scope 문자열만으로는 "
        "권한을 얻지 못하며, token 종류와 method/exact path도 일치해야 한다."
    ),
)


@dataclass(frozen=True, slots=True)
class AdminProxyContext:
    """Next.js admin frontend proxy가 주입한 운영자 컨텍스트와 실효 역할(위계를 펼친 집합)."""

    actor: str
    roles: frozenset[str] = ALL_ROLES


@dataclass(frozen=True, slots=True)
class AdminManualFeatureCreateContext:
    """수동 Feature 생성 전용 transport principal 컨텍스트."""

    principal_id: str
    actor: str
    scopes: frozenset[str]


@dataclass(frozen=True, slots=True)
class OpsOperatorContext:
    """ops route가 신뢰한 audit actor 컨텍스트와 운영 scope 집합(공용 운영 콘솔 §10.1).

    관리자 세션(BFF)은 읽기 scope 전체와 세션 역할(``roles``)을, 서비스 token은 token에 결박된
    scope 하나와 빈 역할을 갖는다. 동작 권한은 ``roles``로 다시 본다(``ops_actions`` — 서비스
    actor는 역할과 무관하게 동작을 하지 못한다).
    """

    actor: str
    scopes: frozenset[str] = frozenset()
    roles: frozenset[str] = ALL_ROLES
    actor_name: str | None = None


@dataclass(frozen=True, slots=True)
class OpsFixtureContext:
    """Docker Manager만 받는 C6c fixture service principal."""

    actor: str


@dataclass(frozen=True, slots=True)
class CacheTargetServicePrincipalContext:
    """ADR-081 cache-target service principal binding."""

    principal_id: str
    consumer_id: str
    scopes: frozenset[CacheTargetServiceScope]
    external_systems: frozenset[str]


@dataclass(frozen=True, slots=True)
class CurationSnapshotServicePrincipalContext:
    """PinVi canonical curation snapshot 전용 service principal."""

    principal_id: str
    scopes: frozenset[str]


@dataclass(frozen=True, slots=True)
class FeatureRequestServiceContext:
    """M04 queue submit에만 쓰는 범용 service principal."""

    actor: str
    principal_id: str


@dataclass(frozen=True, slots=True)
class FeatureReferenceReconciliationServiceContext:
    """M05 reconciliation delivery의 server-owned service principal."""

    actor: str
    principal_id: str


class _Caller(Protocol):
    @property
    def actor(self) -> str: ...

    @property
    def roles(self) -> frozenset[str]: ...


def record_owner(caller: _Caller) -> str | None:
    """동작 기록을 볼 범위. 관리자는 모든 계정의 것(``None``), 나머지는 자기 것만."""
    return None if ADMIN in caller.roles else caller.actor


def shown_actor(caller: _Caller, actor: str | None) -> str | None:
    """상태나 요청 기록에 붙은 계정 이름. 관리자가 아니면 다른 계정의 이름은 뺀다."""
    return actor if record_owner(caller) in (None, actor) else None


#: 이름이 꼭 문자열이어야 하는 응답에서 다른 계정을 부르는 말.
OTHER_ACCOUNT: Final = "다른 계정"
_REQUESTER_FIELDS: Final = frozenset({"operator", "requested_by"})


def hide_requesters[Data](data: Data, caller: _Caller) -> Data:
    """작업 응답에 든 요청 계정의 이름을 관리자가 아니면 가린다. 자기 이름은 남긴다.

    목록의 요약과 상세가 같은 값을 갖도록 모든 자리를 한 번에 바꾼다(PinVi가 둘을 견준다).
    """
    if record_owner(caller) is None:
        return data
    stack: list[object] = [data]
    while stack:
        item = stack.pop()
        if isinstance(item, list):
            stack.extend(item)
        elif isinstance(item, BaseModel | dict):
            values = item if isinstance(item, dict) else item.__dict__
            for name in _REQUESTER_FIELDS & values.keys():
                if isinstance(values[name], str) and values[name] != caller.actor:
                    values[name] = OTHER_ACCOUNT
            if isinstance(item, BaseModel):  # dict는 작업 payload라 맨 위 항목만 본다.
                stack.extend(values.values())
    return data


def _note_actor(request: Request, actor: str) -> None:
    """요청 로그(common ``RequestLogMiddleware``)의 ``actor`` 열 — 불투명 사용자 id(이메일 아님)."""
    state = getattr(request, "state", None)
    if state is not None:
        state.actor = actor


def _settings(request: Request) -> ApiSettings:
    return request.app.state.settings  # type: ignore[no-any-return]


def _keys_for(settings: ApiSettings, *scopes: str) -> tuple[ServiceKey, ...]:
    return tuple(key for key in inbound_service_keys(settings) if key.name in scopes)


def _match(
    request: Request, keys: Iterable[ServiceKey], header: str, *, scope: str | None = None
) -> Caller:
    """같은 이름의 헤더를 모두 넘긴다. 둘 이상이면 값이 맞아도 통과하지 못한다."""
    return match_service_token(keys, request.headers.getlist(header), scope=scope)


def _usage(request: Request) -> ServiceTokenUsage | None:
    return getattr(request.app.state, "service_token_usage", None)


def _accept(request: Request, caller: Caller) -> None:
    """통과한 키의 이름을 요청 기록에 남기고 지금 키와 다음 키 가운데 무엇이 쓰였는지 센다."""
    note_caller(request, caller)
    if (usage := _usage(request)) is not None:
        usage.accepted(caller)


def _reject(request: Request, rejected: ServiceTokenRejected) -> None:
    if (usage := _usage(request)) is not None:
        usage.rejected(rejected.reason)


def _route_path(request: Request) -> str | None:
    """요청에 맞은 route의 전체 경로 template(``/v1/admin/public-api-keys/{id}/revoke`` 형식).

    FastAPI 0.136+의 lazy include는 ``scope["route"].path``에 include prefix(``/v1`` 등)가 빠진
    상대 template을 둔다. template의 segment 수만큼 실제 경로 뒤를 template으로 바꾸고 앞쪽은 실제
    경로의 prefix를 그대로 붙인다(prefix에는 path parameter가 없다). ``:path`` 변환자는 segment
    수를 알 수 없어 template만 돌려준다 — 그런 route는 역할 override를 두지 않는다.
    """
    scope = getattr(request, "scope", None) or {}
    template = getattr(scope.get("route"), "path", None)
    if not isinstance(template, str):
        return None
    concrete = scope.get("path")
    if not isinstance(concrete, str) or ":path}" in template:
        return template
    # Starlette는 ``root_path``(reverse proxy prefix)를 ``scope["path"]`` 앞에 둔다.
    # 그 prefix는 앱 경로가 아니다.
    root_path = scope.get("root_path")
    if isinstance(root_path, str) and root_path and concrete.startswith(root_path):
        concrete = concrete[len(root_path):]
    tail = [part for part in template.split("/") if part]
    parts = [part for part in concrete.split("/") if part]
    if len(parts) <= len(tail):
        return template
    return "/" + "/".join(parts[: len(parts) - len(tail)] + tail)


def _authorize_admin_roles(request: Request, settings: ApiSettings) -> frozenset[str]:
    """BFF 요청의 역할을 읽고 route 등급과 대조한다. 결과는 ``request.state.admin_roles``에 둔다."""

    roles = resolve_request_roles(request, settings)
    method = getattr(request, "method", None) or "GET"
    require_route_role(roles, required_route_role(method, _route_path(request)))
    state = getattr(request, "state", None)
    if state is not None:
        state.admin_roles = roles
    return roles


def _peer_is_trusted(request: Request, settings: ApiSettings) -> bool:
    peer_host = request.client.host if request.client is not None else None
    return peer_in_networks(peer_host, settings.admin_trusted_proxy_cidrs)


def _admin_proxy_secret_matches(
    request: Request,
    settings: ApiSettings,
    provided: str | None = None,
) -> bool:
    expected = settings.admin_proxy_secret
    if expected is None:
        return True
    actual = (provided or request.headers.get(ADMIN_PROXY_SECRET_HEADER) or "").strip()
    return bool(actual) and constant_time_equal(actual, expected.get_secret_value())


def _reject_failed_admin_proxy(request: Request) -> None:
    """관리자 proxy 헤더를 보냈는데 인증하지 못한 요청은 다른 인증으로 넘기지 않고 거절한다.

    관리자 헤더와 자기 키를 함께 보내는 서버도 여기서 막힌다. PinVi는 관리자 proxy 비밀을 설정하면
    둘 다 보내므로, 비밀이나 접속 주소가 맞지 않으면 서비스 키로 통과하지 않는다.
    """

    headers = (ADMIN_PROXY_SECRET_HEADER, ADMIN_ACTOR_HEADER, ADMIN_ROLES_HEADER)
    if any(name in request.headers for name in headers):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="admin frontend proxy 인증 헤더가 유효하지 않습니다.",
        )


def resolve_admin_proxy_context(
    request: Request,
    settings: ApiSettings,
    proxy_secret: str | None = None,
    *,
    authorize_roles: bool = False,
) -> AdminProxyContext | None:
    """신뢰할 수 있는 admin frontend proxy 요청이면 actor를 반환한다.

    ``authorize_roles=True``(ops route 인증)면 세션 역할을 읽어 route 등급과 대조하고, 거부는
    ``HTTPException(403)``이다. 기본값(``False``)은 BFF 신원만 본다 — request-id 신뢰 판정(가장
    바깥 middleware, route가 아직 없다)·public key 우회·service principal 판별처럼 역할과 무관한
    호출부가 쓰며, 그때 ``roles``는 빈 집합이다.

    ``admin_proxy_secret``이 설정되지 않은 개발/테스트 환경에서는 기존 localhost
    직접 호출을 유지한다. 운영/로컬 실사용은 gitignored ``.env``에 secret을 넣어
    Next.js 프론트 프록시만 FastAPI admin API를 호출하게 한다. ADR-066(T-VN-01):
    이 local-dev fallback은 non-production profile 전용이다 — production은 settings
    검증이 secret을 필수화하므로 secret 없는 production 상태는 방어적으로 거부한다.
    """

    if settings.admin_proxy_secret is None:
        if settings.is_production:
            return None
        actor = "local-dev"
    else:
        if not _peer_is_trusted(request, settings):
            return None
        if not _admin_proxy_secret_matches(request, settings, proxy_secret):
            return None
        actor = (request.headers.get(ADMIN_ACTOR_HEADER) or "").strip()
        if not actor:
            return None
    if not authorize_roles:
        return AdminProxyContext(actor=actor, roles=frozenset())
    # 역할이 모자라 거절해도 요청 기록에 누구인지 남긴다.
    _note_actor(request, actor)
    # BFF 인증을 통과한 뒤의 역할 거부는 403이다(서비스 token 경로로 넘기지 않는다).
    return AdminProxyContext(actor=actor, roles=_authorize_admin_roles(request, settings))


def require_admin_frontend(
    request: Request,
    proxy_secret: Annotated[
        str | None,
        Security(_admin_proxy_secret_scheme),
    ] = None,
) -> AdminProxyContext:
    """admin API가 Next.js frontend proxy를 통해 들어왔는지 검증한다."""

    settings = _settings(request)
    if settings.admin_proxy_secret is None:
        # ADR-066(T-VN-01): secret 없는 local-dev pass-through는 non-production
        # 전용. production settings는 기동 시점에 secret을 필수화하므로 이 분기는
        # 검증 우회로 만든 비정상 상태에서만 도달한다 — fail-closed로 닫는다.
        if settings.is_production:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "production profile에서는 admin proxy secret 없이 admin API를 "
                    "사용할 수 없습니다."
                ),
            )
        return AdminProxyContext(
            actor="local-dev", roles=_authorize_admin_roles(request, settings)
        )
    if not _peer_is_trusted(request, settings):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="허용된 admin frontend proxy에서 온 요청만 사용할 수 있습니다.",
        )
    if not _admin_proxy_secret_matches(request, settings, proxy_secret):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="admin frontend proxy 인증 헤더가 유효하지 않습니다.",
        )
    actor = (request.headers.get(ADMIN_ACTOR_HEADER) or "").strip()
    if not actor:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"{ADMIN_ACTOR_HEADER} 헤더가 필요합니다.",
        )
    _note_actor(request, actor)
    return AdminProxyContext(actor=actor, roles=_authorize_admin_roles(request, settings))


def _assert_manual_feature_create_authorized(
    settings: ApiSettings, token: str | None
) -> None:
    """manual Feature 생성 kill-switch와 전용 token을 검증한다(단일 정본)."""

    if not settings.admin_manual_feature_create_enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "MANUAL_FEATURE_CREATE_NOT_READY",
                "message": "수동 Feature 생성 기능이 아직 준비되지 않았습니다.",
                "details": {},
            },
        )

    expected_digest = settings.admin_feature_create_token_sha256
    supplied_digest = _token_digest(token) if token else None
    if (
        expected_digest is None
        or supplied_digest is None
        or not constant_time_equal(supplied_digest, expected_digest)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "ADMIN_FEATURE_CREATE_SCOPE_REQUIRED",
                "message": "수동 Feature 생성 권한이 없습니다.",
                "details": {"required_scope": "admin:feature:create"},
            },
        )


def assert_manual_feature_create_for_import(request: Request) -> None:
    """CSV import가 manual Feature 행을 실었을 때의 조건부 가드(적대 리뷰 F2).

    단건 route와 같은 kill-switch·전용 token 계약을 적용한다 — import 경로가
    이 둘을 우회해 Feature를 만들 수 없게 한다. manual 행이 없는 CSV는 이 가드를
    타지 않는다(기존 계약 불변).
    """

    settings = _settings(request)
    token = request.headers.get(ADMIN_FEATURE_CREATE_TOKEN_HEADER)
    _assert_manual_feature_create_authorized(settings, token)


def require_admin_manual_feature_create(
    request: Request,
    admin_context: Annotated[
        AdminProxyContext,
        Depends(require_admin_frontend),
    ],
    token: Annotated[
        str | None,
        Security(_admin_feature_create_token_scheme),
    ] = None,
) -> AdminManualFeatureCreateContext:
    """기존 AdminBFF와 생성 전용 token을 모두 검증한다."""

    settings = _settings(request)
    _assert_manual_feature_create_authorized(settings, token)

    return AdminManualFeatureCreateContext(
        principal_id="admin-ui-bff.manual-feature-create.v1",
        actor=admin_context.actor,
        scopes=frozenset({"admin:feature:create"}),
    )


def _ops_auth_error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={"code": code, "message": message, "details": {}},
    )


_OPS_SCOPE_MISMATCH = "token에 결박된 scope, method와 exact path가 일치하지 않습니다."


def _ops_principal_is_enabled(settings: ApiSettings) -> bool:
    return (
        settings.ops_read_token is not None
        or settings.ops_cancel_token is not None
        or settings.ops_fixture_token is not None
        or settings.ops_logs_token is not None
    )


def _is_ops_logs_path(request: Request) -> bool:
    return (
        request.method == "GET"
        and _OPS_LOGS_PATH_PATTERN.fullmatch(request.scope.get("path", "")) is not None
    )


def _is_exact_import_job_cancel(request: Request) -> bool:
    return (
        request.method == "POST"
        and _OPS_CANCEL_PATH_PATTERN.fullmatch(request.scope.get("path", "")) is not None
    )


def _is_exact_c6c_fixture_path(request: Request) -> bool:
    path = request.scope.get("path", "")
    if _OPS_FIXTURE_PATH_PATTERN.fullmatch(path) is None:
        return False
    base_path = path.removesuffix("/finalize")
    return (request.method in {"GET", "PUT"} and path == base_path) or (
        request.method == "POST" and path.endswith("/finalize")
    )


def require_ops_operator(
    request: Request,
    admin_proxy_secret: Annotated[
        str | None,
        Security(_admin_proxy_secret_scheme),
    ] = None,
    _token: Annotated[str | None, Security(_ops_token_scheme)] = None,
    scope: Annotated[
        str | None,
        Header(
            alias=OPS_SCOPE_HEADER,
            description=(
                "service principal을 사용할 때 GET은 `ops:read`(로그·타임라인·호출 한 건은 "
                "`ops:logs`), exact import-job cancel POST는 `ops:cancel`이 필수다. 권한은 "
                "scope 문자열이 아니라 "
                "각각의 secret과 method/exact path 결박으로 판정한다. trusted admin "
                "frontend BFF 인증에는 이 헤더가 필요하지 않다."
            ),
        ),
    ] = None,
) -> OpsOperatorContext:
    """ops route의 BFF 또는 read/exact-cancel principal을 검증한다."""

    settings = _settings(request)
    # admin secret이 없는 개발 환경은 ops principal도 완전히 꺼졌을 때만
    # local-dev 호환을 유지한다. principal을 켠 순간 headerless BFF 우회는 닫힌다.
    if settings.admin_proxy_secret is not None or not _ops_principal_is_enabled(settings):
        frontend = resolve_admin_proxy_context(
            request,
            settings,
            admin_proxy_secret,
            authorize_roles=True,
        )
        if frontend is not None:
            return OpsOperatorContext(
                actor=frontend.actor, scopes=OPS_ADMIN_SCOPES, roles=frontend.roles,
                # 인증된 Map BFF는 세션에서 다시 읽은 account.username을 actor로 보낸다.
                # 비밀 설정이 없는 개발 경로의 local-dev는 계정 이름이 아니다.
                actor_name=frontend.actor if settings.admin_proxy_secret is not None else None,
            )
        _reject_failed_admin_proxy(request)

    caller = _match_ops_key(request, ("ops:read", "ops:cancel", "ops:logs"), scope)
    bound = {
        "ops:read": request.method == "GET",
        "ops:cancel": _is_exact_import_job_cancel(request),
        "ops:logs": _is_ops_logs_path(request),
    }
    if not bound[caller.name]:
        raise _ops_auth_error(
            status.HTTP_403_FORBIDDEN, "OPS_SCOPE_FORBIDDEN", _OPS_SCOPE_MISMATCH
        )
    _accept(request, caller)
    return OpsOperatorContext(actor=caller.actor, scopes=caller.scopes, roles=frozenset())


def _match_ops_key(request: Request, scopes: tuple[str, ...], scope: str | None) -> Caller:
    """키가 맞는지 먼저 보고, 그다음 요청이 적은 권한이 그 키의 권한인지 본다."""

    keys = _keys_for(_settings(request), *scopes)
    try:
        _match(request, keys, OPS_TOKEN_HEADER)
        if scope is None or scope.strip() == "":
            raise _ops_auth_error(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "OPS_SCOPE_REQUIRED",
                f"{OPS_SCOPE_HEADER} 헤더가 필요합니다.",
            )
        if scope not in scopes:
            raise _ops_auth_error(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "OPS_SCOPE_INVALID",
                f"{OPS_SCOPE_HEADER} 헤더가 유효하지 않습니다.",
            )
        return _match(request, keys, OPS_TOKEN_HEADER, scope=scope)
    except ServiceTokenRejected as rejected:
        _reject(request, rejected)
        if not any(request.headers.getlist(OPS_TOKEN_HEADER)):
            raise _ops_auth_error(
                status.HTTP_401_UNAUTHORIZED,
                "OPS_TOKEN_REQUIRED",
                f"{OPS_TOKEN_HEADER} 헤더가 필요합니다.",
            ) from None
        if rejected.reason == "scope":
            raise _ops_auth_error(
                status.HTTP_403_FORBIDDEN, "OPS_SCOPE_FORBIDDEN", _OPS_SCOPE_MISMATCH
            ) from None
        raise _ops_auth_error(
            status.HTTP_403_FORBIDDEN,
            "OPS_TOKEN_INVALID",
            f"{OPS_TOKEN_HEADER} 헤더가 유효하지 않습니다.",
        ) from None


def require_ops_scope(required: str) -> Callable[..., OpsOperatorContext]:
    """endpoint가 요구하는 운영 scope(설계 §10.1)를 ``require_ops_operator`` 결과에서 확인한다.

    router 의존성의 ``require_ops_operator``가 principal을 인증한 뒤(FastAPI는 같은 의존성을 요청당
    한 번 푼다) 그 scope 집합에 ``required``가 없으면 403 ``OPS_SCOPE_FORBIDDEN``이다.
    """

    def dependency(
        context: Annotated[OpsOperatorContext, Depends(require_ops_operator)],
    ) -> OpsOperatorContext:
        if required not in context.scopes:
            raise _ops_auth_error(
                status.HTTP_403_FORBIDDEN,
                "OPS_SCOPE_FORBIDDEN",
                f"이 경로에는 `{required}` scope가 필요합니다.",
            )
        return context

    dependency.__name__ = f"require_ops_scope_{required.replace(':', '_')}"
    return dependency


_OPS_TOKEN_SCOPES: frozenset[str] = frozenset({"ops:read", "ops:cancel", "ops:fixture", "ops:logs"})
#: 요청 ID를 믿는 근거로 쓰지 않는 자격 증명(설계 §9.1). 브라우저에 공개되는 VWorld 키·metrics·서명
#: 키는 호출자 신원이 아니다.
_UNTRUSTED_CREDENTIAL_SCOPES: frozenset[str] = frozenset(
    {
        "admin:bff",
        "vworld",
        "metrics",
        "cursor:sign",
        "ops:live-ticket",
        "ops:cursor",
        "ops:cursor-previous",
        "ops:request-log-client",
    }
)


def build_request_id_trust(settings: ApiSettings) -> Callable[[Request], bool]:
    """수신 ``X-Request-ID``를 믿을 요청인지 판정하는 함수(설계 §9.1 타임라인 오염 방지).

    믿는 peer는 셋이다 — admin BFF(허용 CIDR + proxy secret + actor,
    ``resolve_admin_proxy_context``와 같은 판정), ops service token(read/cancel/fixture/logs),
    서비스 token(``X-Kor-Travel-Map-Service-Token``: 공용 service token·cache-target·PinVi
    scoped digest). 브라우저 직접 요청은 서버가 발급한다. 키 목록은 앱 조립 때 한 번
    만든다(settings는 불변).
    """

    keys = inbound_service_keys(settings)
    ops_keys = tuple(key for key in keys if key.name in _OPS_TOKEN_SCOPES)
    service_keys = (
        *cache_target_service_keys(settings),
        *(
            key
            for key in keys
            if key.name not in _UNTRUSTED_CREDENTIAL_SCOPES and not key.name.startswith("ops:")
        ),
    )

    def trusted(request: Request) -> bool:
        if settings.admin_proxy_secret is not None:
            if resolve_admin_proxy_context(request, settings) is not None:
                return True
        elif not settings.is_production and not _ops_principal_is_enabled(settings):
            # 비밀 없는 local-dev(BFF secret 없음)는 종전처럼 수신 값을 쓴다.
            return True
        for accepted, header in (
            (ops_keys, OPS_TOKEN_HEADER),
            (service_keys, SERVICE_TOKEN_HEADER),
        ):
            with suppress(ServiceTokenRejected):
                _match(request, accepted, header)
                return True
        return False

    return trusted


def require_ops_fixture_principal(
    request: Request,
    _token: Annotated[str | None, Security(_ops_token_scheme)] = None,
    scope: Annotated[
        str | None,
        Header(
            alias=OPS_SCOPE_HEADER,
            description=(
                "C6c contract fixture service principal은 exact fixture route에서 "
                "`ops:fixture`가 필수다. scope 문자열만으로는 권한이 되지 않는다."
            ),
        ),
    ] = None,
) -> OpsFixtureContext:
    """Docker Manager fixture token의 scope/method/exact-path 결박을 검증한다."""

    caller = _match_ops_key(request, ("ops:fixture",), scope)
    if not _is_exact_c6c_fixture_path(request):
        raise _ops_auth_error(
            status.HTTP_403_FORBIDDEN, "OPS_SCOPE_FORBIDDEN", _OPS_SCOPE_MISMATCH
        )
    _accept(request, caller)
    return OpsFixtureContext(actor=caller.actor)


def service_token_matches(request: Request) -> bool:
    """설정된 service token(지금 키나 다음 키)과 요청 헤더가 일치하는지 반환."""

    try:
        caller = _match(request, _keys_for(_settings(request), "service"), SERVICE_TOKEN_HEADER)
    except ServiceTokenRejected:
        return False
    _accept(request, caller)
    return True


async def require_service_token(
    request: Request,
    _token: Annotated[str | None, Security(_service_token_scheme)] = None,
) -> None:
    """``service_token`` 설정 시 ``X-Kor-Travel-Map-Service-Token``을 검증한다.

    미설정(None)이면 강제하지 않는다(intranet/dev 기본, ADR-005 하위호환). 운영에서
    토큰을 주입하면 외부 surface는 일치 헤더 없이는 401.
    """
    if not _keys_for(_settings(request), "service"):
        return
    if not service_token_matches(request):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"유효한 {SERVICE_TOKEN_HEADER} 헤더가 필요합니다.",
        )


def _cache_target_auth_error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={"code": code, "message": message, "details": {}},
    )


def _token_digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


async def require_cache_target_service_principal(
    request: Request,
    _token: Annotated[str | None, Security(_service_token_scheme)] = None,
    asserted_consumer_id: Annotated[
        str | None,
        Header(
            alias=CACHE_TARGET_CONSUMER_HEADER,
            description=(
                "선택 확인용 consumer ID. 권한은 이 헤더가 아니라 서버 측 "
                "cache-target principal registry에서 결정되며, 값이 있으면 결박된 "
                "consumer_id와 exact match해야 한다."
            ),
        ),
    ] = None,
) -> CacheTargetServicePrincipalContext:
    """cache-target 전용 ServiceToken principal을 서버 측 registry로 해석한다."""

    settings = _settings(request)
    try:
        caller = _match(request, cache_target_service_keys(settings), SERVICE_TOKEN_HEADER)
    except ServiceTokenRejected as rejected:
        _reject(request, rejected)
        if not any(request.headers.getlist(SERVICE_TOKEN_HEADER)):
            raise _cache_target_auth_error(
                status.HTTP_401_UNAUTHORIZED,
                "CACHE_TARGET_SERVICE_TOKEN_REQUIRED",
                f"{SERVICE_TOKEN_HEADER} 헤더가 필요합니다.",
            ) from None
        raise _cache_target_auth_error(
            status.HTTP_401_UNAUTHORIZED,
            "CACHE_TARGET_SERVICE_TOKEN_INVALID",
            f"{SERVICE_TOKEN_HEADER} 헤더가 유효하지 않습니다.",
        ) from None
    principal = next(
        entry
        for entry in settings.cache_target_service_principals
        if entry.principal_id == caller.name
    )
    if asserted_consumer_id is not None and asserted_consumer_id != principal.consumer_id:
        raise _cache_target_auth_error(
            status.HTTP_403_FORBIDDEN,
            "CACHE_TARGET_CONSUMER_FORBIDDEN",
            f"{CACHE_TARGET_CONSUMER_HEADER}가 token principal과 일치하지 않습니다.",
        )
    _accept(request, caller)
    return CacheTargetServicePrincipalContext(
        principal_id=principal.principal_id,
        consumer_id=principal.consumer_id,
        scopes=frozenset(principal.scopes),
        external_systems=frozenset(principal.external_systems),
    )


def _known_other_principal(request: Request, settings: ApiSettings) -> bool:
    """ServiceToken 없이 왔지만 다른 자리의 유효한 자격 증명이 있는가(401이 아니라 403)."""

    if (
        settings.admin_proxy_secret is not None
        and resolve_admin_proxy_context(request, settings) is not None
    ):
        return True
    ops_keys = _keys_for(settings, "ops:read", "ops:cancel", "ops:fixture")
    with suppress(ServiceTokenRejected):
        _match(request, ops_keys, OPS_TOKEN_HEADER)
        return True
    keys = _public_api_keys(request)
    if keys is not None and any(
        keys.recognizes((request.headers.get(header) or "").strip())
        for header in (PUBLIC_API_KEY_HEADER, LEGACY_PUBLIC_API_KEY_HEADER)
    ):
        return True
    scheme, _, credential = (request.headers.get("Authorization") or "").partition(" ")
    return (
        settings.metrics_token is not None
        and scheme.casefold() == "bearer"
        and constant_time_equal(
            credential.strip().encode("utf-8"),
            settings.metrics_token.get_secret_value().encode("utf-8"),
        )
    )


def _require_scoped_service_principal(
    request: Request, *, scope: str, error_prefix: str
) -> CurationSnapshotServicePrincipalContext:
    """scope가 고정된 service token을 정확한 one-scope principal로 해석한다.

    다른 권한의 키도 모두 함께 비교한다. 유효하지만 권한이 다른 키는 403이고 모르는 키는 401이다.
    """

    settings = _settings(request)
    keys = (*inbound_service_keys(settings), *cache_target_service_keys(settings))
    try:
        caller = _match(request, keys, SERVICE_TOKEN_HEADER, scope=scope)
    except ServiceTokenRejected as rejected:
        _reject(request, rejected)
        if not any(request.headers.getlist(SERVICE_TOKEN_HEADER)):
            if _known_other_principal(request, settings):
                raise _cache_target_auth_error(
                    status.HTTP_403_FORBIDDEN,
                    f"{error_prefix}_SERVICE_SCOPE_FORBIDDEN",
                    f"요청 principal은 {scope} 인증 경계가 아닙니다.",
                ) from None
            raise _cache_target_auth_error(
                status.HTTP_401_UNAUTHORIZED,
                f"{error_prefix}_SERVICE_TOKEN_REQUIRED",
                f"{SERVICE_TOKEN_HEADER} 헤더가 필요합니다.",
            ) from None
        if rejected.reason == "scope":
            raise _cache_target_auth_error(
                status.HTTP_403_FORBIDDEN,
                f"{error_prefix}_SERVICE_SCOPE_FORBIDDEN",
                f"ServiceToken principal에 {scope} scope가 없습니다.",
            ) from None
        raise _cache_target_auth_error(
            status.HTTP_401_UNAUTHORIZED,
            f"{error_prefix}_SERVICE_TOKEN_INVALID",
            f"{SERVICE_TOKEN_HEADER} 헤더가 유효하지 않습니다.",
        ) from None
    _accept(request, caller)
    return CurationSnapshotServicePrincipalContext(principal_id=caller.actor, scopes=caller.scopes)


async def require_pinvi_enrichment_service_principal(
    request: Request,
    _token: Annotated[str | None, Security(_service_token_scheme)] = None,
) -> CurationSnapshotServicePrincipalContext:
    """PinVi의 공개 장소 보강 쓰기만 허용하는 독립 principal을 확인한다."""

    return _require_scoped_service_principal(
        request, scope="pinvi:enrichment:write", error_prefix="PINVI_ENRICHMENT"
    )


async def require_pinvi_ai_research_service_principal(
    request: Request,
    _token: Annotated[str | None, Security(_service_token_scheme)] = None,
) -> CurationSnapshotServicePrincipalContext:
    """PinVi의 장소 조사 요청만 허용하는 독립 principal을 확인한다."""

    return _require_scoped_service_principal(
        request, scope="pinvi:ai-research:submit", error_prefix="PINVI_AI_RESEARCH"
    )


async def require_pinvi_admin_features_read_service_principal(
    request: Request,
    _token: Annotated[str | None, Security(_service_token_scheme)] = None,
) -> CurationSnapshotServicePrincipalContext:
    """PinVi의 두 admin Feature GET만 허용하는 독립 principal을 확인한다."""

    return _require_scoped_service_principal(
        request, scope="pinvi:admin-features:read", error_prefix="PINVI_ADMIN_FEATURES_READ"
    )


async def require_curation_snapshot_service_principal(
    request: Request,
    _token: Annotated[str | None, Security(_service_token_scheme)] = None,
) -> CurationSnapshotServicePrincipalContext:
    """PinVi snapshot token digest를 exact principal/scope로 fail-closed 해석한다."""

    return _require_scoped_service_principal(
        request, scope="pinvi:curation-snapshot:read", error_prefix="CURATION_SNAPSHOT"
    )


async def require_curation_cutover_service_principal(
    request: Request,
    _token: Annotated[str | None, Security(_service_token_scheme)] = None,
) -> CurationSnapshotServicePrincipalContext:
    """T-VN-40C mapping export의 maintenance-only PinVi principal을 확인한다."""

    return _require_scoped_service_principal(
        request, scope="pinvi:curation-cutover:read", error_prefix="CURATION_CUTOVER"
    )


async def require_feature_request_service_principal(
    request: Request,
    _token: Annotated[str | None, Security(_service_token_scheme)] = None,
) -> FeatureRequestServiceContext:
    """M04 request-submit token을 generic service token과 분리해 검증한다."""

    if _settings(request).feature_request_token_sha256 is None:
        raise _cache_target_auth_error(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "FEATURE_REQUEST_QUEUE_UNAVAILABLE",
            "Feature 요청 큐가 아직 활성화되지 않았습니다.",
        )
    context = _require_scoped_service_principal(
        request, scope="feature-request:submit", error_prefix="FEATURE_REQUEST"
    )
    return FeatureRequestServiceContext(
        actor=context.principal_id, principal_id=context.principal_id
    )


def _require_feature_reference_reconciliation_service_principal(
    request: Request, *, scope: str
) -> FeatureReferenceReconciliationServiceContext:
    """M05 read/ack token을 동일한 server-owned consumer principal로 해석한다."""

    # read와 ACK digest는 늘 함께 설정된다(``_validate_reconciliation_tokens_paired``).
    if _settings(request).feature_reference_reconciliation_read_token_sha256 is None:
        raise _cache_target_auth_error(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "FEATURE_REFERENCE_RECONCILIATION_UNAVAILABLE",
            "Feature 참조 reconciliation 전달 경계가 아직 활성화되지 않았습니다.",
        )
    context = _require_scoped_service_principal(
        request, scope=scope, error_prefix="FEATURE_REFERENCE_RECONCILIATION"
    )
    return FeatureReferenceReconciliationServiceContext(
        actor=context.principal_id, principal_id=context.principal_id
    )


async def require_feature_reference_reconciliation_read_service_principal(
    request: Request,
    _token: Annotated[str | None, Security(_service_token_scheme)] = None,
) -> FeatureReferenceReconciliationServiceContext:
    """M05 event lease/read scope를 exact token digest로 검증한다."""

    return _require_feature_reference_reconciliation_service_principal(
        request, scope="feature-reference-reconciliation:read"
    )


async def require_feature_reference_reconciliation_ack_service_principal(
    request: Request,
    _token: Annotated[str | None, Security(_service_token_scheme)] = None,
) -> FeatureReferenceReconciliationServiceContext:
    """M05 event ACK scope를 exact token digest로 검증한다."""

    return _require_feature_reference_reconciliation_service_principal(
        request, scope="feature-reference-reconciliation:ack"
    )


def require_cache_target_service_scope(
    context: CacheTargetServicePrincipalContext,
    *,
    scope: CacheTargetServiceScope,
    external_system: str | None = None,
) -> None:
    """route별 scope와 external_system allowlist를 fail-closed로 확인한다."""

    if scope not in context.scopes:
        raise _cache_target_auth_error(
            status.HTTP_403_FORBIDDEN,
            "CACHE_TARGET_SCOPE_FORBIDDEN",
            f"cache target service principal에 {scope} scope가 없습니다.",
        )
    if external_system is not None and external_system not in context.external_systems:
        raise _cache_target_auth_error(
            status.HTTP_403_FORBIDDEN,
            "CACHE_TARGET_EXTERNAL_SYSTEM_FORBIDDEN",
            "cache target service principal이 이 external_system에 결박되지 않았습니다.",
        )


def _public_api_keys(request: Request) -> PublicApiKeys | None:
    """lifespan이 띄운 공개 키 저장소. DB 없이 뜬 앱에는 없다."""

    return getattr(request.app.state, "public_api_keys", None)


def _public_key_error(rejected: ApiKeyRejected) -> HTTPException:
    """공용 응답(상태, 코드, ``Retry-After``)을 Map의 오류 본문 모양으로."""

    # 기존 두 401은 문자열 detail로 전달해야 Map 오류 처리기가 UNAUTHORIZED로 응답한다.
    if rejected.reason == "missing":
        return HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"{PUBLIC_API_KEY_HEADER} 헤더 또는 브라우저용 공개 API 키가 필요합니다.",
        )
    if rejected.reason == "invalid":
        return HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Map 공개 API 키가 유효하지 않습니다.",
        )

    problem = public_api_key_rejection(rejected)
    return HTTPException(
        status_code=problem.status_code,
        detail={
            "code": getattr(problem, "code", None),
            "message": problem.detail,
            "details": {},
        },
        headers=problem.headers,
    )


async def require_public_api_key(request: Request) -> None:
    """명시한 공개 읽기만 인증한다. 내부 인증을 외부 키로 대체하지 않는다."""

    settings = _settings(request)
    external = EXTERNAL_READ.presented(request)
    if external:
        internal_headers = (
            ADMIN_PROXY_SECRET_HEADER,
            ADMIN_ACTOR_HEADER,
            ADMIN_ROLES_HEADER,
            ADMIN_FEATURE_CREATE_TOKEN_HEADER,
            SERVICE_TOKEN_HEADER,
            OPS_TOKEN_HEADER,
            "Authorization",
        )
        if any(header in request.headers for header in internal_headers):
            raise HTTPException(
                status_code=403, detail="내부 인증과 외부 키를 함께 보낼 수 없습니다."
            )
    else:
        if not settings.public_api_key_required:
            return
        if settings.admin_proxy_secret is not None:
            if resolve_admin_proxy_context(request, settings) is not None:
                return
            _reject_failed_admin_proxy(request)
        if service_token_matches(request):
            return
    keys = _public_api_keys(request)
    try:
        if keys is None:
            raise ApiKeyRejected("unavailable", retry_after=5)
        # Origin은 경로가 없는 단일 출처다. Referer만 경로를 포함할 수 있다.
        # 경로나 역슬래시를 잘라 낸 뒤 허용 사이트로 오인하지 않도록 원형을 확인한다.
        origin = request.headers.get("origin")
        if origin is not None:
            if origin != "null" and not re.fullmatch(r"https?://[^/?#\\,@\s]+", origin, re.I):
                raise keys.reject("site")
        elif re.search(r"[\\\s#]", request.headers.get("referer", "")):
            raise keys.reject("site")
        EXTERNAL_READ.check(request, keys)
    except ApiKeyRejected as rejected:
        raise _public_key_error(rejected) from None


def require_metrics_token(request: Request) -> None:
    """``metrics_token`` 설정 시 Prometheus scrape identity를 검증한다.

    ADR-066 결정 4(T-VN-02) — ``/metrics``는 scrape identity/management 경계로
    제한한다. Prometheus scrape config가 네이티브로 지원하는
    ``Authorization: Bearer <token>``을 상수시간 비교로 검증한다. 미설정(None)
    이면 non-production 하위호환으로 열어 두며(로컬 scrape 유지), production
    profile은 settings 검증이 metrics endpoint 활성 시 token을 필수화하므로
    token 없는 production 상태는 방어적으로 403으로 닫는다.
    """

    settings = _settings(request)
    expected = settings.metrics_token
    if expected is None:
        if settings.is_production:
            # T-VN-01 admin gate와 같은 방어 분기 — production settings는 기동
            # 시점에 token을 필수화하므로 검증 우회 상태에서만 도달한다.
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "production profile에서는 metrics token 없이 /metrics를 사용할 수 없습니다."
                ),
            )
        return
    # 운영 최소 길이와 RFC 6750 형식은 설정이 검증한다. 개발용 짧은 토큰도 정확히 비교한다.
    minimum = MIN_METRICS_TOKEN_LENGTH if settings.is_production else 1
    if not matches_metrics_bearer(request, expected.get_secret_value(), min_length=minimum):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=(
                f"유효한 Authorization: {METRICS_AUTHORIZATION_SCHEME} metrics token이 필요합니다."
            ),
        )


def require_admin_role(request: Request) -> None:
    """관리자 역할이 아니면 403으로 거절한다.

    역할은 router 의존성(``require_admin_frontend``)이 먼저 ``request.state.admin_roles``에 둔다.
    """
    settings = _settings(request)
    roles = getattr(getattr(request, "state", None), "admin_roles", None)
    if roles is not None:
        require_route_role(roles, ADMIN)
    elif settings.is_production:
        # 역할을 판정하지 않은 경로(BFF 의존성 누락 등)에서 파괴적 작업을 열지 않는다.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="관리자 역할을 확인할 수 없어 파괴적 작업을 거부합니다.",
        )


def require_admin_destructive_enabled(request: Request) -> None:
    """관리자 역할이 아니거나 ``admin_destructive_enabled=False``면 403으로 차단한다."""
    require_admin_role(request)
    if not _settings(request).admin_destructive_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=("파괴적 admin 작업이 비활성화되어 있습니다 (admin_destructive_enabled=False)."),
        )
