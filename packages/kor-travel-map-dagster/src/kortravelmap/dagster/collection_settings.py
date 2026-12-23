"""관리 화면에서 바꾼 수집 주기와 갱신 정책을 일정에 싣고, 실행의 부하를 잰다.

일정의 이름, 설명, 기본 주기는 :mod:`kortravelmap.core.dagster_collections`가 갖는다. 읽고 싣는
규칙은 :mod:`kortravelcommon.dagster_schedule_settings`에 있다. 저장한 주기를 읽지 못하면 화면에서
바꿀 수 있는 일정만 그 회차를 건너뛰고, 정리와 점검은 그대로 돈다.
"""

from __future__ import annotations

from functools import lru_cache
from typing import TYPE_CHECKING, Final

from kortravelcommon.collection_spec import INTERNAL
from kortravelcommon.dagster_schedule_settings import load_schedule_settings
from kortravelcommon.schedule_settings import ScheduleSetting, read_settings
from kortravelmap.core.dagster_collections import CATALOG
from kortravelmap.core.feature_operation import schedule_policy_disabled
from kortravelmap.infra.db import make_sync_engine, require_pg_dsn
from kortravelmap.infra.models import dagster_schedule_settings
from kortravelmap.infra.provider_refresh_policy_repo import read_operation_refresh_states
from kortravelmap.settings import KorTravelMapSettings

if TYPE_CHECKING:
    from sqlalchemy import Engine

__all__ = ["SCHEDULE_SETTINGS", "SCHEDULE_TARGETS", "collection_engine"]

SCHEDULE_TARGETS: Final[dict[str, tuple[str, str | None]]] = {}
"""일정 이름 → (job 이름, 실행 범위 tag). ``map_schedule``이 채우고 정책 검사가 읽는다."""

_OUTSIDE_POLICY: Final = frozenset(
    spec.schedule for spec in CATALOG.specs if spec.kind == INTERNAL
)


@lru_cache(maxsize=1)
def collection_engine() -> Engine:
    """주기, 정책, 부하 기록만 읽고 쓰는 연결. 문장 하나는 5초를 넘지 않는다."""
    return make_sync_engine(require_pg_dsn(KorTravelMapSettings()), statement_seconds=5)


def _read_saved() -> dict[str, ScheduleSetting]:
    with collection_engine().connect() as connection:
        return read_settings(connection, dagster_schedule_settings)


def _policy_block(schedule: str) -> str | None:
    """갱신 정책이 이 일정의 자료를 모두 껐으면 그 이유."""
    if schedule in _OUTSIDE_POLICY:
        return None
    job_name, scopes = SCHEDULE_TARGETS[schedule]
    with collection_engine().connect() as connection:
        states = read_operation_refresh_states(connection)
    if schedule_policy_disabled(states, job_name=job_name, execution_scopes_tag=scopes):
        return "이 자료의 갱신 정책이 꺼져 있습니다."
    return None


SCHEDULE_SETTINGS: Final = load_schedule_settings(
    _read_saved, CATALOG.specs, collection_block=_policy_block
)
"""코드 위치를 읽을 때 한 번 읽은 저장 값. 다시 읽으면 새 프로세스가 새로 읽는다."""
