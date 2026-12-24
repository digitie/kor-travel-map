"""공용 운영 실시간 채널 — ``WS /v1/ops/live``·``/v1/ops/live/events``·``/v1/ops/capabilities``.

kor-travel-common ``ops.live``(설계 ``docs/architecture/ops-console.md`` §5, ADR-022)를 그대로 쓴다.
Map이 정하는 것은 다음뿐이다.

- **topic**: Map 원장 topic ``x.map.*``(alembic 475가 생산 지점을 둔다)와 허용 filter.
- **인증**: ticket은 Next BFF(관리자 세션 보유)가 common TS 발급기로 발급한다
  (``issue_tickets=False``). API는 공유 비밀 ``KT_OPS_LIVE_TICKET_SECRET``으로
  검증하고, ``Origin`` 허용 목록
  ``KT_OPS_LIVE_ALLOWED_ORIGINS`` 밖의 연결은 accept 전에 HTTP 403으로
  거절한다.
- **polling 대체·capabilities**: 일반 ops REST 인증(``require_ops_operator``)을 scope 집합으로
  바꾼다 —
  관리자 BFF는 ``ops:read``·``ops:logs``·``ops:metrics``, ``ops:read`` 서비스 토큰은 ``ops:read``만.

연결별 DB polling(종전 구현)은 없다. 프로세스당 tailer 하나가 구독자가 있을 때만 원장을 읽는다.
"""

from __future__ import annotations

import logging
import secrets
import time
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Annotated, Final, cast

from fastapi import APIRouter, Depends, Request, Response
from kortravelcommon.ops.capabilities import build_ops_capabilities
from kortravelcommon.ops.events import read_live_position
from kortravelcommon.ops.live import (
    DEFAULT_TOPICS,
    LiveHub,
    LiveLimits,
    Principal,
    TopicSpec,
    app_topic,
    build_live_router,
)
from kortravelcommon.ops.models import OpsCapabilities, OpsEnvelope, OpsMeta
from kortravelcommon.ops.resource_reader import ResourceReader
from kortravelcommon.ops.resource_router import build_resource_router

from kortravelmap.api.auth import OPS_ACTOR, OpsOperatorContext, require_ops_operator
from kortravelmap.api.dagster_graphql import DagsterUrlConfigurationError, dagster_urls
from kortravelmap.api.ops_actions import ACTION_SPECS
from kortravelmap.api.response import request_id as response_request_id
from kortravelmap.api.routers.ops_actions import action_principal
from kortravelmap.api.settings import ops_live_ticket_secret_is_usable

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

    from kortravelmap.api.settings import ApiSettings

__all__ = [
    "LEDGER_SCHEMA",
    "MAP_LIVE_AUDIENCE",
    "MAP_LIVE_TOPICS",
    "build_ops_live_hub",
    "build_ops_live_router",
    "build_ops_resource_reader",
    "ops_live_principal",
]

_LOG = logging.getLogger(__name__)

#: 원장이 있는 스키마(alembic 475).
LEDGER_SCHEMA: Final[str] = "ops"
#: ticket ``aud``(설계 §5.2 ``<app>-ops-live``). BFF 발급기와 같은 값이어야 한다.
MAP_LIVE_AUDIENCE: Final[str] = "map-ops-live"

#: 서비스 토큰은 감사·로그를 제외한 일반 읽기만 허용한다.
_SERVICE_READ_SCOPES: Final[frozenset[str]] = frozenset({"ops:read"})

#: Map 원장 topic — 생산 지점은 alembic 475(trigger)와 POI target 처리기(``poi_cache_target``).
#: filter 키는 이벤트 ``data``의 키다(common ``_matches``가 ``str(data[k]) == v``로 거른다).
MAP_LIVE_TOPICS: Final[tuple[TopicSpec, ...]] = (
    app_topic(
        "map",
        "import_job",
        durable=True,
        filter_keys=("job_id", "job_kind", "status", "dagster_run_id", "root_id", "request_id"),
    ),
    app_topic("map", "import_job_event", durable=True, filter_keys=("job_id",)),
    app_topic(
        "map",
        "feature_update_request",
        durable=True,
        filter_keys=("request_id", "job_id"),
    ),
    app_topic(
        "map",
        "offline_upload",
        durable=True,
        filter_keys=("upload_id", "provider_dataset_id", "status"),
    ),
    app_topic("map", "poi_cache_target", durable=True, filter_keys=("target_id",)),
    app_topic("map", "provider_sync", durable=True),
    app_topic("map", "dataset_projection", durable=True),
    app_topic("map", "dagster_schedules", durable=True),
)

#: common 기본 topic(``DEFAULT_TOPICS``)에서 ``action``만 뺀다. 그 이벤트에는 작업한 계정이
#: 들어 있는데 채널은 계정으로 거르지 않고, 구독하는 화면도 없다.
#: ``log.tail``(scope ``ops:logs``, filter ``source``·``min_level``)은 ``ops.ops_log`` 저장과
#: 같은 transaction에서 원장에 난다(PR3 — API의 ``OpsLogHandler``와 ``infra.ops_log_repo.record_ops_log``). Dagster 브리지 topic은 PR2가
#: 생산한다.
#: 아직 생산하지 않는 topic도 선언해 둔다 —
#: 구독은 받되 이벤트가 오지 않는다. 선언하지 않으면 공용 화면이 ``UNKNOWN_TOPIC``으로 깨진다.
_ALL_TOPICS: Final[tuple[TopicSpec, ...]] = (
    *(spec for spec in DEFAULT_TOPICS if spec.name != "action"),
    *MAP_LIVE_TOPICS,
)


class _LazyEngine:
    """요청 시점에 API engine을 꺼내는 얇은 대리자.

    ``create_app``은 DSN 없이도 불린다(OpenAPI export·단위 시험). hub는 앱 조립 때 만들지만 engine은
    첫 연결·첫 조회 때 ``kortravelmap.api.db``의 lazy singleton에서 가져온다.
    """

    def connect(self) -> AbstractAsyncContextManager[AsyncConnection]:
        from kortravelmap.api.db import _get_engine

        return _get_engine().connect()

    def begin(self) -> AbstractAsyncContextManager[AsyncConnection]:
        from kortravelmap.api.db import _get_engine

        return _get_engine().begin()


def _ticket_keys(settings: ApiSettings) -> bytes:
    secret = settings.ops_live_ticket_secret
    raw = secret.get_secret_value() if secret is not None else None
    if raw is None or not ops_live_ticket_secret_is_usable(raw):
        # 비밀이 없거나(settings 검증을 우회한 객체 포함) 쓸 수 없는 형태: 아무도 서명할 수 없는
        # 프로세스 난수 키 — 모든 ticket이 4401로 거절된다. 관리자 비밀(admin proxy)을 대신
        # 쓰지 않는다.
        return secrets.token_bytes(32)
    return raw.encode("utf-8")


def build_ops_live_hub(settings: ApiSettings) -> LiveHub:
    """프로세스당 하나. 앱 수명 끝에 ``shutdown()``을 부른다."""
    origins = frozenset(settings.ops_live_allowed_origins)
    if settings.is_production:
        # 비거나 https가 아니면 운영 브라우저 WS는 전부 403이다 — 다른 기능은 그대로라 기동은
        # 막지 않고 크게 알린다.
        if not origins:
            _LOG.warning("KT_OPS_LIVE_ALLOWED_ORIGINS is empty: every ops live WebSocket rejected")
        elif any(not origin.startswith("https://") for origin in origins):
            _LOG.warning(
                "KT_OPS_LIVE_ALLOWED_ORIGINS has non-https origins in production: %s",
                sorted(origin for origin in origins if not origin.startswith("https://")),
            )
        if settings.ops_live_ticket_secret is None:
            _LOG.warning("KT_OPS_LIVE_TICKET_SECRET is not set: every ops live ticket is rejected")
    limits = LiveLimits(ticket_settle_seconds=settings.ops_live_accept_close_settle_seconds)
    return LiveHub(
        cast("AsyncEngine", _LazyEngine()),
        LEDGER_SCHEMA,
        audience=MAP_LIVE_AUDIENCE,
        ticket_keys=_ticket_keys(settings),
        allowed_origins=origins,
        topics=_ALL_TOPICS,
        limits=limits,
    )


def ops_live_principal(
    context: Annotated[OpsOperatorContext, Depends(require_ops_operator)],
) -> Principal:
    """일반 ops REST 인증 결과를 운영 scope 집합으로 바꾼다(설계 §10.1, 앱 역할 정책).

    scope 집합은 ``require_ops_operator``가 정한다 — 관리자 세션은 ``OPS_ADMIN_SCOPES``, 서비스
    token은 그 token에 결박된 scope 하나(``ops:read``)다.
    """
    if context.actor == OPS_ACTOR:
        return Principal(sub=context.actor, scopes=context.scopes & _SERVICE_READ_SCOPES)
    return Principal(sub=context.actor, scopes=context.scopes)



# Manager의 N150 호스트 네트워크 대상만 관측한다.
_RESOURCE_TARGETS = (
    ("n150", "kor-travel-map-api-latest"),
    ("n150", "kor-travel-map-ui-latest"),
    ("n150", "kor-travel-map-dagster-code-server-latest"),
    ("n150", "kor-travel-shared-postgres"),
    ("n150", "kor-travel-dagster-webserver"),
    ("n150", "kor-travel-dagster-daemon"),
)


def build_ops_resource_reader(hub: LiveHub, settings: ApiSettings) -> ResourceReader:
    """서버와 컨테이너의 부하를 읽는다. 프로세스마다 하나만 만든다."""
    try:
        dagster = dagster_urls(settings).graphql_url.removesuffix("/graphql")
    except DagsterUrlConfigurationError:
        dagster = ""
    return ResourceReader(
        lambda: hub.engine,
        prometheus_url=settings.ops_prometheus_url.strip(),
        dagster_url=dagster,
        container_targets=_RESOURCE_TARGETS,
        shared_network_targets=_RESOURCE_TARGETS,
        psi_unsupported_hosts=("odroid",),
    )


def build_ops_live_router(hub: LiveHub, resources: ResourceReader) -> APIRouter:
    """``{ops}`` 접두(``/v1/ops``) 아래에 붙인다."""
    router = build_live_router(hub, authenticate=ops_live_principal, issue_tickets=False)

    router.include_router(
        build_resource_router(
            resources,
            authenticate=ops_live_principal,
            request_id=response_request_id,
        )
    )

    @router.get(
        "/capabilities",
        response_model=OpsEnvelope[OpsCapabilities],
        tags=["ops-live"],
        summary="운영 콘솔 capabilities(구독 가능한 topic과 현재 live_cursor)",
    )
    async def ops_capabilities(
        request: Request,
        response: Response,
        principal: Annotated[Principal, Depends(ops_live_principal)],
        context: Annotated[OpsOperatorContext, Depends(require_ops_operator)],
    ) -> OpsEnvelope[OpsCapabilities]:
        """공용 계약 ``GET {ops}/capabilities``(설계 §13.1-3).

        ``meta.live_cursor``·``meta.ledger_id``는 같은 DB snapshot에서 읽는다. 무효화로만
        쓰는 화면은 이 cursor로 구독을 연 **뒤** 스냅샷 query를 다시 읽는다 — cursor가
        스냅샷보다 앞서므로 그
        사이 변화는 이벤트로 온다(설계 §5.6 "cursor를 먼저 읽는다").
        """
        started = time.monotonic()
        async with hub.engine.connect() as raw:
            conn = await raw.execution_options(isolation_level="REPEATABLE READ")
            async with conn.begin():
                cursor, ledger_id = await read_live_position(conn, LEDGER_SCHEMA)
        response.headers["Cache-Control"] = "no-store"
        access = action_principal(
            request,
            # 세션 역할로 보이는 동작을 좁힌다(조회자는 동작 없음, 운영자는 tier 3 제외).
            OpsOperatorContext(actor=principal.sub, scopes=principal.scopes, roles=context.roles),
        ).access
        return OpsEnvelope[OpsCapabilities](
            data=build_ops_capabilities(
                access,
                capabilities=(
                    "live", "dagster", "failures", "resources",
                    "overview", "datasets", "calls", "logs", "work_items",
                ),
                topics=sorted(hub.topics.values(), key=lambda spec: spec.name),
                actions=sorted(ACTION_SPECS),
                # WS 티켓 설정과 무관하게 같은 라우터에 HTTP polling이 등록된다.
                live_enabled=True,
            ),
            meta=OpsMeta(
                request_id=response_request_id(request),
                duration_ms=int((time.monotonic() - started) * 1000),
                generated_at=datetime.now(UTC),
                live_cursor=cursor,
                ledger_id=ledger_id,
            ),
        )

    return router

