"""n150 Valkey 읽기 전용 감사(``scripts/n150/valkey-state-audit.lua``)가 고아를 정확히 센다.

ADR-114 D2·D3, ``T-STATE-VALKEY-GEN-LEAK``. 고아 = ``current``도 ``previous``도 아닌 세대의 키인데
만료가 없는 것. 2026-12-04 운영에 ``transport.fuel_stations`` 16키(8세대 × ``items``·``ids``)가
있었다. 감사는 ``EVAL_RO``로만 돈다 — 쓰기 명령이 섞이면 서버가 거부한다(아래 마지막 시험).

같은 판정을 Manager plane watchdog ``map_valkey_state``가 상수로 들고 있다.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import SecretStr
from redis.exceptions import ResponseError

from kortravelmap.infra.valkey_state import (
    ShrinkGuard,
    StateItem,
    ValkeyStateStore,
    make_valkey_client,
    state_key,
)
from kortravelmap.settings import KorTravelMapSettings
from tests.integration._valkey import valkey_container

pytestmark = pytest.mark.integration

AUDIT_LUA = (
    Path(__file__).resolve().parents[2] / "scripts" / "n150" / "valkey-state-audit.lua"
).read_text(encoding="utf-8")
LENIENT = ShrinkGuard(min_ratio=0.01, baseline_min=1_000_000)
NOW = datetime(2026, 12, 4, 0, 0, tzinfo=UTC)
FUEL = "transport.fuel_stations"
AREAS = "transport.rest_areas"


@pytest.fixture(scope="module")
def valkey_url() -> Iterator[str]:
    with valkey_container() as url:
        yield url


@pytest.fixture
async def store(valkey_url: str) -> AsyncIterator[ValkeyStateStore]:
    settings = KorTravelMapSettings.model_construct(
        valkey_url=SecretStr(valkey_url),
        valkey_connect_timeout_seconds=2.0,
        valkey_socket_timeout_seconds=5.0,
    )
    active = ValkeyStateStore(make_valkey_client(settings), retire_grace_seconds=60)
    await active.client.flushdb()
    try:
        yield active
    finally:
        await active.client.aclose()


async def _swap(store: ValkeyStateStore, dataset: str, at: datetime) -> str:
    result = await store.swap(
        dataset,
        [StateItem(id=f"f_{i}", value="{}", coord=(127.0, 37.5)) for i in range(3)],
        guard=LENIENT,
        source_collected_at=at,
        loaded_at=at,
    )
    return result.meta.generation


async def _audit(store: ValkeyStateStore) -> dict[str, tuple[int, int]]:
    raw = await store.client.eval_ro(AUDIT_LUA, 0)
    flat = [part.decode() if isinstance(part, bytes) else int(part) for part in raw]
    return {
        str(flat[i]): (int(flat[i + 1]), int(flat[i + 2])) for i in range(0, len(flat), 3)
    }


async def test_audit_counts_only_untimed_keys_of_non_current_non_previous_generations(
    store: ValkeyStateStore,
) -> None:
    client = store.client
    await _swap(store, FUEL, NOW)
    previous = await _swap(store, FUEL, NOW + timedelta(hours=1))  # 첫 세대는 grace TTL
    await _swap(store, FUEL, NOW + timedelta(hours=2))  # previous = 둘째 세대
    await _swap(store, AREAS, NOW)
    # previous 세대 키에 만료가 없어도(정상은 grace TTL) 고아로 세지 않는다.
    await client.persist(state_key(FUEL, previous, "items"))
    # 운영과 같은 모양의 고아: items·ids, 만료 없음.
    for gen in ("20261025T191824Z-7f542676", "20261107T121828Z-3133a3c1"):
        await client.hset(state_key(FUEL, gen, "items"), mapping={"f_0": "{}"})
        await client.zadd(state_key(FUEL, gen, "ids"), {"f_0": 0})
    # 만료가 있는 비-current 세대 키(쓰는 중)는 고아가 아니다.
    building = state_key(FUEL, "20261204T050000Z-0badc0de", "items")
    await client.hset(building, mapping={"f": "{}"})
    await client.expire(building, 600)
    # 세대 모양이 아닌 키·상태 네임스페이스 밖 키는 보지 않는다.
    await client.hset(state_key(FUEL, "not-a-generation", "items"), mapping={"x": "{}"})
    await client.set("other:app:key", "1")

    report = await _audit(store)
    fuel_prefix = state_key(FUEL, "x").rsplit(":", 1)[0]
    areas_prefix = state_key(AREAS, "x").rsplit(":", 1)[0]
    assert report[fuel_prefix][1] == 4
    assert report[areas_prefix][1] == 0
    assert set(report) == {fuel_prefix, areas_prefix}


async def test_audit_is_read_only(store: ValkeyStateStore) -> None:
    """감사는 ``EVAL_RO``로 돈다 — 같은 스크립트에 쓰기가 섞이면 서버가 거부한다."""
    await _swap(store, FUEL, NOW)
    before = sorted([key async for key in store.client.scan_iter(match="*")])
    assert await _audit(store)
    after = sorted([key async for key in store.client.scan_iter(match="*")])
    assert before == after
    with pytest.raises(ResponseError):
        await store.client.eval_ro(
            AUDIT_LUA.replace("local out = {}", "redis.call('SET', 'x', '1')\nlocal out = {}"), 0
        )
