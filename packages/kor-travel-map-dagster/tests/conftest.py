"""dagster 패키지 테스트 공통 설정."""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from kortravelcommon.provider_keys import ProviderKeys
from kortravelmap.infra import provider_credentials

# ADR-090 이후 ``KorTravelMapSettings.pg_dsn``에는 기본값이 없다 — 운영 process는
# 전용 runtime login DSN을 주입받아야 하고, 없으면 fail-closed다. 그 규칙은 옳지만
# 이 패키지의 테스트는 **DB에 붙지 않으면서** engine/DSN 경로를 지나므로 placeholder가
# 필요하다. 없으면 dependency 해석 단계에서 RuntimeError가 나 401/404 같은 단언이
# 500으로 바뀐다(실측: 이 주입 없이 api 41건·dagster 6건 실패).
#
# 도달 불가 주소를 쓴다 — 실수로라도 실 DB에 붙지 않는다. ``setdefault``라 명시적으로
# DSN을 준 실행(통합 테스트 등)은 그대로 우선한다. DSN **부재** 자체를 검증하는
# 테스트는 루트 ``tests/``에 있고, 함께 돌려도 되도록 이 변수를 스스로 지운다.
os.environ.setdefault(
    "KOR_TRAVEL_MAP_PG_DSN",
    "postgresql+asyncpg://placeholder:placeholder@127.0.0.1:1/placeholder",
)


@pytest.fixture(autouse=True)
def empty_credential_store(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """관리 화면에서 저장한 키가 없는 DB. 키를 고르는 코드는 그대로 지나 환경 변수의 값을 쓴다.

    위 placeholder 주소에는 붙을 수 없어 DB에서 행을 읽는 함수만 바꾼다. 저장한 키가 있거나 읽지
    못하는 경우는 그 시험이 이 함수를 다시 바꾼다.
    """
    monkeypatch.setattr(ProviderKeys, "_read", lambda _keys: {})
    provider_credentials.reset_provider_keys()
    yield
    provider_credentials.reset_provider_keys()


@pytest.fixture(autouse=True)
def every_refresh_policy_is_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """일정 평가가 DB의 갱신 정책을 읽지 않게 한다. 정책 검사는 전용 시험이 본다."""
    from kortravelmap.dagster.collection_settings import SCHEDULE_SETTINGS

    monkeypatch.setattr(SCHEDULE_SETTINGS, "collection_block", None)
