"""``kortravelmap.infra.advisory_lock`` — PostgreSQL advisory lock helper (ADR-011).

정본은 ``kortravelcommon.pg_advisory``다(공용화 2단계, 2026-12-17). 이 모듈은 Map 안의
import 경로·이름(호출부·시험 결박)을 지키는 얇은 재수출과 ``connection_advisory_lock``
위임만 둔다.

키
--
``advisory_lock_key("import:python-mois-api:bulk")`` — 문자열을 BLAKE2b 8바이트로 signed
int64에 둔다. 옛 Map 구현과 **같은 값**이다(``tests/unit/test_advisory_lock_key.py``가 옛
식과 대조한다) — 배포 중 옛·새 프로세스가 섞여도 서로를 막는다. 빈 문자열은 이제
``ValueError``다(Map은 빈 키를 쓰지 않는다).

잠금 종류와 고르는 법
--------------------
- session-level(``advisory_lock``·``try_advisory_lock``): commit/rollback으로 풀리지 않는다.
  ``AsyncConnection``이나 ``AsyncSession(bind=AsyncConnection)``만 받는다 — engine에 묶인
  session은 ``TypeError``다(commit이 연결을 pool로 돌려보내 lock이 새는 길을 막는다). 획득·
  본문이 실패·취소되면 해제를 시도하지 않고 **연결을 버린다**(server가 lock을 푼다).
  호출자의 열린 transaction 안에서 잠깐 쥐었다 놓을 때(본문이 그 transaction을 끝내지
  않는다)는 ``await session.connection()``을 넘긴다. 본문 실패가 그 연결을 버리므로, 실패
  뒤에도 같은 연결로 기록을 이어 써야 하는 경로에는 쓰지 않는다.
- transaction-level(``xact_advisory_lock``·``try_xact_advisory_lock``): 현재 transaction이
  끝날 때 풀린다. 실패해도 연결을 버리지 않으므로, 실패를 같은 transaction·연결에 기록하는
  경로(HTTP domain command, feature update executor phase, MOIS·오프라인 업로드 job)는
  이것을 쓴다.
- ``connection_advisory_lock(conn, key)``: checkout한 ``AsyncConnection`` 하나에 기다리는
  session lock을 걸고 획득 autobegin을 곧바로 commit한다 — 본문이 같은 연결을 단계별
  transaction으로 쓰는 경우(:func:`kortravelmap.infra.db.make_connection_session_factory`).

ADR 참조
--------
- ADR-002 — async-only
- ADR-011 — 작업 큐 advisory lock + SKIP LOCKED 직렬화
- ADR-039 — CLI mutex (advisory lock 기반)
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from kortravelcommon.pg_advisory import (
    acquire_session_advisory_lock,
    advisory_lock,
    advisory_lock_key,
    discard_connection,
    discard_connection_on_failure,
    release_session_advisory_lock,
    try_advisory_lock,
    try_xact_advisory_lock,
    xact_advisory_lock,
)

if TYPE_CHECKING:
    from contextlib import AbstractAsyncContextManager

    from sqlalchemy.ext.asyncio import AsyncConnection

__all__ = [
    "acquire_session_advisory_lock",
    "advisory_lock",
    "advisory_lock_key",
    "connection_advisory_lock",
    "discard_connection",
    "discard_connection_on_failure",
    "release_session_advisory_lock",
    "try_advisory_lock",
    "try_xact_advisory_lock",
    "xact_advisory_lock",
]


def connection_advisory_lock(
    connection: AsyncConnection, key: str | int
) -> AbstractAsyncContextManager[None]:
    """checkout한 ``AsyncConnection`` 하나에 blocking session lock을 건다.

    ``kortravelcommon.pg_advisory.advisory_lock(..., commit_after_acquire=True)`` 위임이다.
    획득 SELECT의 autobegin은 곧바로 commit해 connection을 transaction 밖에 둔다.
    획득·본문이 실패·취소되면 unlock을 시도하지 않고 connection을 버리고, 본문이 성공하면
    남은 transaction을 되감고 unlock한다(실패하면 버리고 올린다).
    """
    return advisory_lock(connection, key, commit_after_acquire=True)
