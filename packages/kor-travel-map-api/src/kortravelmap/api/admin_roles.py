"""``kortravelmap.api.admin_roles`` — 관리자 기준 역할과 admin route 등급(공용 ADR-024).

역할은 공용 ``kortravelcommon.admin_roles``의 기준 역할 ``viewer`` ⊂ ``operator`` ⊂ ``admin``을
그대로 쓴다(Map 고유 역할은 없다).

- ``viewer``(조회자): 조회.
- ``operator``(운영자): 수집 실행·재시도·취소, Feature·큐레이션·업로드 같은 운영 쓰기.
- ``admin``(관리자): 삭제, 공개 API 키 발급·폐기, 외부 키 저장, 로그인 기록 열람, 파괴적 작업
  (``require_admin_destructive_enabled``가 거는 경로, ops 동작 tier 3).

역할은 admin frontend BFF(Next.js 서버)가 로그인한 계정의 권한(관리자 또는 운영자)을 요청마다
읽어 ``X-Kor-Travel-Map-Roles`` 헤더로 넘긴다(ADR-140). API는 BFF 인증
(허용 CIDR + proxy secret + actor)을 통과한 요청에서만 이 헤더를 읽는다. 브라우저가 보낸 같은
헤더는 BFF 허용 목록에서 버려진다.

등급은 route policy registry(``route_policy.ROUTE_POLICIES``)의 ``operator`` 정책 route 안에서
나눈다. 기본은 HTTP method — 읽기(GET·HEAD·OPTIONS)는 ``viewer``, ``DELETE``는 ``admin``,
그 밖은 ``operator``다. 본문을 보고 삭제인지 정해지는 route(Feature 종료, 병합, 수동본 폐기)는
route가 ``require_admin_role``이나 ``require_admin_destructive_enabled``로 관리자를 요구한다.
다른 등급이 필요한 route만 ``ADMIN_ROLE_OVERRIDES``에 두며, ``assert_route_policy_wiring``이
그 항목이 실제 ``operator`` route·method를 가리키는지 검사한다(stale 항목은 CI 실패).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Final, Literal, cast

from fastapi import HTTPException, status
from kortravelcommon.admin_roles import (
    ADMIN,
    BASELINE_ROLES,
    OPERATOR,
    VIEWER,
    expand_roles,
    has_role,
    parse_roles_header,
    roles_header_name,
)

if TYPE_CHECKING:
    from fastapi import Request

    from kortravelmap.api.settings import ApiSettings

__all__ = [
    "ADMIN",
    "AdminRole",
    "ADMIN_ROLES_HEADER",
    "ADMIN_ROLE_OVERRIDES",
    "ALL_ROLES",
    "OPERATOR",
    "VIEWER",
    "ordered_roles",
    "require_route_role",
    "required_route_role",
    "resolve_request_roles",
]

#: 기준 역할 이름(응답 DTO용).
AdminRole = Literal["viewer", "operator", "admin"]

#: BFF가 넘기는 역할 헤더(OpenAPI M8.1 ``X-<AppId>-Roles``).
ADMIN_ROLES_HEADER: Final[str] = roles_header_name("Kor-Travel-Map")
#: 세 기준 역할 전부(단일 관리자 호환 값).
ALL_ROLES: Final[frozenset[str]] = frozenset(BASELINE_ROLES)

_READ_METHODS: Final[frozenset[str]] = frozenset({"GET", "HEAD", "OPTIONS"})
#: 헤더 길이 상한 — 세 역할 이름을 모두 담고도 남는다.
_MAX_HEADER_LENGTH: Final[int] = 128

#: method 기본 등급과 다른 route. 키는 ``(METHOD, FastAPI route.path)``다.
ADMIN_ROLE_OVERRIDES: Final[Mapping[tuple[str, str], str]] = {
    # 공개 API 키 발급·바꾸기·폐기는 관리자 전용 쓰기다.
    ("POST", "/v1/admin/api-checks/{check_id}"): ADMIN,
    ("POST", "/v1/admin/public-api-keys"): ADMIN,
    ("PATCH", "/v1/admin/public-api-keys/{public_api_key_id}"): ADMIN,
    ("POST", "/v1/admin/public-api-keys/{public_api_key_id}/revoke"): ADMIN,
    # 외부 서비스 API 키의 저장과 삭제.
    ("PATCH", "/v1/admin/settings"): ADMIN,
    # 외부 서비스가 받아 갈 변경 알림을 등록한다.
    ("POST", "/v1/admin/feature-reference-reconciliation-subscriptions"): ADMIN,
    # DELETE가 아니지만 지우거나 덮어쓴다. route의 파괴적 작업 검사와 같은 등급이다.
    ("POST", "/v1/admin/files/{file_id}/purge"): ADMIN,
    ("POST", "/v1/admin/restore/{backup_id}"): ADMIN,
    ("POST", "/v1/admin/restore/{backup_id}/swap"): ADMIN,
    ("POST", "/v1/admin/cache-target-event-dead-letters/{event_id}/replays"): ADMIN,
    ("POST", "/v1/admin/cache-target-reconciliations"): ADMIN,
    # 옛 확정 경로는 누가 보낸 명령인지 가리지 않는다. 운영자는 자기 동작을 새 경로로 확정한다
    # (``POST /v1/ops/actions/{action_id}/resolve``).
    ("POST", "/v1/ops/pipeline/schedules/{schedule_name}/claims/{command_id}/resolve"): ADMIN,
    # 로그인 기록은 사용자명·IP·user agent를 담는다.
    ("GET", "/v1/admin/auth-events"): ADMIN,
    # 로그인·로그아웃 기록은 계정을 확인하기 전에도 남긴다. BFF가 늘 가장 낮은 역할로 보낸다.
    ("POST", "/v1/admin/auth-events"): VIEWER,
}


def required_route_role(method: str, route_path: str | None) -> str:
    """route·method가 요구하는 최소 기준 역할."""

    upper = method.upper()
    if route_path is not None:
        override = ADMIN_ROLE_OVERRIDES.get((upper, route_path))
        if override is not None:
            return override
    if upper in _READ_METHODS:
        return VIEWER
    return ADMIN if upper == "DELETE" else OPERATOR


def _forbidden(code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={"code": code, "message": message, "details": {}},
    )


def resolve_request_roles(request: Request, settings: ApiSettings) -> frozenset[str]:
    """BFF 인증을 통과한 요청의 실효 역할(위계를 펼친 집합).

    production은 헤더가 없거나 비었거나 형식이 틀리면 403이다(fail-closed, AC-15). 개발 환경은
    헤더가 **없을 때만** 기존 단일 관리자처럼 세 역할 전부다. 형식이 틀린 헤더는 개발에서도
    403이다.
    """

    raw = request.headers.get(ADMIN_ROLES_HEADER)
    if raw is None:
        if settings.is_production:
            raise _forbidden(
                "ADMIN_ROLES_REQUIRED", f"{ADMIN_ROLES_HEADER} 헤더가 필요합니다."
            )
        return ALL_ROLES
    if len(raw) > _MAX_HEADER_LENGTH:
        raise _forbidden("ADMIN_ROLES_INVALID", "관리자 역할을 확인할 수 없습니다.")
    try:
        granted = parse_roles_header(raw, allowed=BASELINE_ROLES)
    except ValueError:
        raise _forbidden(
            "ADMIN_ROLES_INVALID", "관리자 역할을 확인할 수 없습니다."
        ) from None
    if not granted:
        raise _forbidden("ADMIN_ROLES_INVALID", "관리자 역할을 확인할 수 없습니다.")
    return expand_roles(granted)


def require_route_role(roles: frozenset[str], required: str) -> None:
    """``roles``가 ``required``를 충족하지 않으면 403 ``ADMIN_ROLE_FORBIDDEN``이다."""

    if not has_role(roles, required):
        raise _forbidden(
            "ADMIN_ROLE_FORBIDDEN",
            "이 작업을 할 권한이 없습니다.",
        )


def ordered_roles(roles: frozenset[str]) -> list[AdminRole]:
    """낮은 권한부터 정렬한 기준 역할 목록(``/v1/admin/me`` 응답용)."""

    return [cast("AdminRole", role) for role in BASELINE_ROLES if role in roles]
