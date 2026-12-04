"""만료 없는 고아 세대가 생기지 않고, 이미 남은 고아는 다음 교체가 거둔다.

ADR-114 D3, ``T-STATE-VALKEY-GEN-LEAK``. 2026-12-04 운영 실측(읽기 전용 SCAN·TTL·MEMORY
USAGE): ``transport.fuel_stations``에 ``current``가 아닌 세대 8개가 ``items``·``ids`` 두
키씩(``meta``·``geo`` 없음) **만료 없이**(TTL -1) 남아 있었다(약 7 MB, 2026-10-25~11-07 —
n150 디스크 대기로 Valkey 쓰기가 timeout나던 시기). 세대 쓰기 pipeline은 ``HSET items`` →
``ZADD ids`` → ``GEOADD geo`` → … → ``EXPIRE``(build TTL) 순서였고 ``transaction=False``라
연결이 중간에 끊기면 **앞 명령만 실행되고 TTL은 걸리지 않았다.** 그 키는 build TTL 안전망
밖이고, 실패 뒤 정리(``UNLINK``)는 최선이라 같은 장애 속에서 실패하거나 늦게 도착한 쓰기보다
먼저 돌았다.

검사 두 가지:

1. **끊긴 연결의 재현** — 실제 교체가 보낸 바이트를 기록하고, 명령 경계마다 그 앞까지만
   실제 Valkey에 다시 보낸 뒤 연결을 끊는다. 어느 경계에서 끊겨도 ``current``가 아닌 세대
   키는 TTL을 가져야 한다. 세대 쓰기를 ``transaction=False``로 되돌리면 빨갛다.
2. **이미 남은 고아** — 운영과 같은 모양의 고아를 만들고 다음 교체가 grace TTL을 거는지,
   ``current``·다른 데이터셋·만료가 이미 있는 키는 건드리지 않는지 본다.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import pytest
from pydantic import SecretStr

from kortravelmap.infra.valkey_state import (
    GenerationSweep,
    ShrinkGuard,
    StateItem,
    StateStoreError,
    StateStoreOutOfMemory,
    ValkeyStateStore,
    make_valkey_client,
    state_key,
)
from kortravelmap.settings import KorTravelMapSettings
from tests.integration._valkey import valkey_container

pytestmark = pytest.mark.integration

LENIENT = ShrinkGuard(min_ratio=0.01, baseline_min=1_000_000)
NOW = datetime(2026, 12, 4, 0, 0, tzinfo=UTC)
GRACE = 60
DATASET = "transport.fuel_stations"
OTHER = "transport.rest_areas"


@pytest.fixture(scope="module")
def valkey_url() -> Iterator[str]:
    with valkey_container() as url:
        yield url


def _store_for(url: str) -> ValkeyStateStore:
    settings = KorTravelMapSettings.model_construct(
        valkey_url=SecretStr(url),
        valkey_connect_timeout_seconds=2.0,
        valkey_socket_timeout_seconds=5.0,
    )
    return ValkeyStateStore(
        make_valkey_client(settings),
        build_ttl_seconds=600,
        retire_grace_seconds=GRACE,
        write_batch=2,
    )


@pytest.fixture
async def store(valkey_url: str) -> AsyncIterator[ValkeyStateStore]:
    active = _store_for(valkey_url)
    await active.client.flushdb()
    try:
        yield active
    finally:
        await active.client.aclose()


def _items(count: int, *, lookup: bool = False) -> list[StateItem]:
    return [
        StateItem(
            id=f"f_{i:04d}",
            value=f'{{"n": {i}}}',
            coord=(127.0 + i * 0.001, 37.5),
            lookup_keys=(f"k{i}",) if lookup else (),
        )
        for i in range(count)
    ]


async def _swap(
    store: ValkeyStateStore,
    dataset: str,
    count: int,
    at: datetime,
    *,
    members: bool = False,
) -> str:
    result = await store.swap(
        dataset,
        _items(count, lookup=True),
        guard=LENIENT,
        source_collected_at=at - timedelta(minutes=5),
        loaded_at=at,
        # 예보 멤버십 장부(ADR-122)도 같은 트랜잭션 규칙을 따르는지 본다.
        members=(
            {(f"loc{i}", "kma"): at - timedelta(minutes=i) for i in range(3)} if members else None
        ),
    )
    return result.meta.generation


async def _swap_and_sweep(
    store: ValkeyStateStore, dataset: str, count: int, at: datetime
) -> tuple[str, GenerationSweep]:
    """적재 job과 같은 순서 — 교체 뒤 세대 만료 정리."""
    generation = await _swap(store, dataset, count, at)
    return generation, await store.sweep_generation_ttls(dataset)


async def _untimed_generation_keys(store: ValkeyStateStore) -> list[str]:
    """``current``가 가리키지 않는데 만료가 없는 세대 키 — 고아."""
    client = store.client
    currents: set[str] = set()
    leaked: list[str] = []
    async for raw in client.scan_iter(match="ktm:state:*:current", count=500):
        value = await client.get(raw)
        if value:
            currents.add(value.decode())
    async for raw in client.scan_iter(match="ktm:state:*", count=500):
        key = raw.decode()
        parts = key.split(":")
        # ktm:state:v{N}:{ds}:{gen}:{name}
        if len(parts) != 6:
            continue
        if parts[4] in currents:
            continue
        if await client.ttl(key) == -1:
            leaked.append(key)
    return sorted(leaked)


# -- 1. 끊긴 연결 재현 ----------------------------------------------------------


class _Recorder:
    """client → server 바이트를 연결별로 기록하며 그대로 넘기는 TCP 중계."""

    def __init__(self, host: str, port: int) -> None:
        self._host = host
        self._port = port
        self.streams: list[bytearray] = []
        self._server: asyncio.Server | None = None

    async def start(self) -> int:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        return int(self._server.sockets[0].getsockname()[1])

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        stream = bytearray()
        self.streams.append(stream)
        up_reader, up_writer = await asyncio.open_connection(self._host, self._port)

        async def pump(src: asyncio.StreamReader, dst: asyncio.StreamWriter, record: bool) -> None:
            try:
                while data := await src.read(65536):
                    if record:
                        stream.extend(data)
                    dst.write(data)
                    await dst.drain()
            except (ConnectionError, asyncio.CancelledError):
                pass
            finally:
                dst.close()

        await asyncio.gather(
            pump(reader, up_writer, True), pump(up_reader, writer, False), return_exceptions=True
        )


def _line_end(buf: bytes, pos: int) -> int:
    end = buf.index(b"\r\n", pos)
    return end + 2


def _command_ends(stream: bytes) -> list[int]:
    """RESP 요청 스트림(``*N`` + ``$len`` bulk)의 명령 끝 위치들."""
    ends: list[int] = []
    pos = 0
    while pos < len(stream):
        assert stream[pos : pos + 1] == b"*", stream[pos : pos + 20]
        header_end = _line_end(stream, pos)
        count = int(stream[pos + 1 : header_end - 2])
        pos = header_end
        for _ in range(count):
            assert stream[pos : pos + 1] == b"$"
            length_end = _line_end(stream, pos)
            length = int(stream[pos + 1 : length_end - 2])
            pos = length_end + length + 2
        ends.append(pos)
    return ends


async def _read_reply(reader: asyncio.StreamReader) -> None:
    """RESP2/RESP3 응답 하나를 끝까지 읽는다(내용은 버린다)."""
    line = await reader.readuntil(b"\r\n")
    kind, body = line[:1], line[1:-2]
    if kind in (b"$", b"!", b"="):
        length = int(body)
        if length >= 0:
            await reader.readexactly(length + 2)
    elif kind in (b"*", b"~", b">"):
        for _ in range(max(int(body), 0)):
            await _read_reply(reader)
    elif kind in (b"%", b"|"):
        for _ in range(int(body) * 2):
            await _read_reply(reader)


async def _replay_prefix(host: str, port: int, payload: bytes, commands: int) -> None:
    """앞 ``commands``개 명령만 보내고, 그 응답을 다 받은 뒤 연결을 끊는다(남은 명령은 잃는다)."""
    reader, writer = await asyncio.open_connection(host, port)
    try:
        writer.write(payload)
        await writer.drain()
        for _ in range(commands):
            await asyncio.wait_for(_read_reply(reader), timeout=10)
    finally:
        writer.close()
        await writer.wait_closed()


async def test_cut_connection_never_leaves_untimed_generation_keys(valkey_url: str) -> None:
    parsed = urlsplit(valkey_url)
    host, port = parsed.hostname or "127.0.0.1", int(parsed.port or 6379)
    recorder = _Recorder(host, port)
    proxy_port = await recorder.start()
    proxied_url = valkey_url.replace(f"{host}:{port}", f"127.0.0.1:{proxy_port}")
    try:
        cleaner = _store_for(valkey_url)
        await cleaner.client.flushdb()
        recording = _store_for(proxied_url)
        try:
            # 첫 적재(job 순서): 세대 묶음 셋(write_batch=2) + 멤버십 둘 + meta + 교체,
            # 그 뒤 만료 정리.
            await _swap(recording, DATASET, 5, NOW, members=True)
            await recording.sweep_generation_ttls(DATASET)
        finally:
            await recording.client.aclose()
    finally:
        await recorder.stop()
    streams = [bytes(s) for s in recorder.streams if s]
    assert len(streams) == 1, "교체는 연결 하나로 돌아야 재현이 정확하다"
    stream = streams[0]
    ends = _command_ends(stream)
    assert len(ends) > 10

    try:
        violations: dict[int, list[str]] = {}
        for index, end in enumerate(ends[:-1]):
            await cleaner.client.flushdb()
            await _replay_prefix(host, port, stream[:end], index + 1)
            leaked = await _untimed_generation_keys(cleaner)
            if leaked:
                violations[index + 1] = leaked
        assert not violations, (
            "연결이 명령 경계에서 끊기면 만료 없는 세대 키가 남는다(build TTL 밖의 고아): "
            f"{violations}"
        )
        # 끝까지 보내면 교체가 반영된다(재현이 실제 교체를 재연한다는 확인).
        await cleaner.client.flushdb()
        await _replay_prefix(host, port, stream, len(ends))
        assert await cleaner.current_generation(DATASET) is not None
        assert await _untimed_generation_keys(cleaner) == []
    finally:
        await cleaner.client.aclose()


# -- 2. 이미 남은 고아 ------------------------------------------------------------


async def test_next_swap_retires_existing_orphan_generations(store: ValkeyStateStore) -> None:
    client = store.client
    first = await _swap(store, DATASET, 4, NOW)
    other_current = await _swap(store, OTHER, 3, NOW)

    # 운영과 같은 모양: items·ids 두 키, meta·geo 없음, 만료 없음.
    orphans = ["20261025T191824Z-7f542676", "20261107T121828Z-3133a3c1"]
    for gen in orphans:
        await client.hset(state_key(DATASET, gen, "items"), mapping={"f_0001": "{}"})
        await client.zadd(state_key(DATASET, gen, "ids"), {"f_0001": 0})
    # 다른 데이터셋의 고아 — 그 데이터셋의 정리가 거둔다.
    foreign = state_key(OTHER, "20261102T111919Z-af3434ca", "items")
    await client.hset(foreign, mapping={"r": "{}"})
    # 이미 만료가 있는 세대 키(쓰는 중·물러난 세대) — TTL을 바꾸지 않는다.
    building = state_key(DATASET, "20261204T000500Z-0badc0de", "items")
    await client.hset(building, mapping={"f": "{}"})
    await client.expire(building, 5_000)
    # 세대 모양이 아닌 키는 건드리지 않는다.
    stray = state_key(DATASET, "not-a-generation", "items")
    await client.hset(stray, mapping={"x": "{}"})

    assert len(await _untimed_generation_keys(store)) == 6  # 고아 4 + foreign + stray

    second, sweep = await _swap_and_sweep(store, DATASET, 4, NOW + timedelta(hours=1))
    assert sweep == GenerationSweep(retired_orphans=4, persisted_current=0)

    for gen in orphans:
        for name in ("items", "ids"):
            ttl = await client.ttl(state_key(DATASET, gen, name))
            assert 0 < ttl <= GRACE, (gen, name, ttl)
    # 새 current는 만료가 없고, 물러난 직전 세대는 grace 안이다.
    for name in ("meta", "items", "ids", "geo", "lookup"):
        assert await client.ttl(state_key(DATASET, second, name)) == -1
        assert 0 < await client.ttl(state_key(DATASET, first, name)) <= GRACE
    # 다른 데이터셋·만료 있는 키·세대 모양 아닌 키는 그대로다.
    assert await client.ttl(foreign) == -1
    for name in ("meta", "items", "ids"):
        assert await client.ttl(state_key(OTHER, other_current, name)) == -1
    assert 600 < await client.ttl(building) <= 5_000
    assert await client.ttl(stray) == -1

    # 다른 데이터셋도 자기 교체 뒤에 거둔다.
    _, other_sweep = await _swap_and_sweep(store, OTHER, 3, NOW + timedelta(hours=1))
    assert other_sweep.retired_orphans == 1
    assert 0 < await client.ttl(foreign) <= GRACE


async def test_sweep_persists_a_current_generation_that_regained_a_ttl(
    store: ValkeyStateStore,
) -> None:
    """timeout난 쓰기의 늦은 ``EXEC``가 교체 뒤 build TTL을 다시 건 current 세대를 되살린다."""
    client = store.client
    current = await _swap(store, DATASET, 3, NOW)
    for name in ("items", "ids"):
        await client.expire(state_key(DATASET, current, name), 7_200)
    sweep = await store.sweep_generation_ttls(DATASET)
    assert sweep == GenerationSweep(retired_orphans=0, persisted_current=2)
    for name in ("meta", "items", "ids", "geo", "lookup"):
        assert await client.ttl(state_key(DATASET, current, name)) == -1
    # 고칠 것이 없으면 아무것도 바꾸지 않는다.
    assert await store.sweep_generation_ttls(DATASET) == GenerationSweep(0, 0)
    assert await _untimed_generation_keys(store) == []


async def test_sweep_does_not_expire_a_generation_that_became_current_mid_sweep(
    store: ValkeyStateStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SCAN과 키별 EVAL 사이에 포인터가 바뀌어도 새 ``current`` 세대를 만료시키지 않는다.

    정리가 본 ``current``는 키마다 Lua 안에서 다시 읽는다 — 파이썬에서 한 번 읽어 비교했다면 그 사이
    교체된 세대가 "고아"로 보여 grace TTL을 받았을 것이다.
    """
    client = store.client
    await _swap(store, DATASET, 2, NOW)
    late = "20261204T010000Z-1a7e1a7e"
    late_key = state_key(DATASET, late, "items")
    await client.hset(late_key, mapping={"f_0000": "{}"})
    original = client.eval
    flipped = False

    async def _eval(script: str, numkeys: int, *args: object) -> object:
        nonlocal flipped
        if not flipped and args[1] == late_key:
            # 다른 적재가 정리 도중 교체를 끝냈다(실제로는 잠금이 막지만 정리는 그것에
            # 기대지 않는다).
            await client.set(state_key(DATASET, "current"), late)
            flipped = True
        return await original(script, numkeys, *args)

    monkeypatch.setattr(client, "eval", _eval)
    sweep = await store.sweep_generation_ttls(DATASET)
    assert flipped
    assert await client.ttl(late_key) == -1
    assert sweep.persisted_current == 0


async def test_sweep_on_a_dataset_name_with_glob_characters_stays_in_its_own_keys(
    store: ValkeyStateStore,
) -> None:
    """SCAN ``MATCH``는 glob이다 — 이름의 특수 문자가 다른 데이터셋의 키까지 잡지 않는다."""
    client = store.client
    victim = await _swap(store, "transport.fuel_stationsX", 2, NOW)
    await _swap(store, "transport.fuel_stations?", 2, NOW)
    sweep = await store.sweep_generation_ttls("transport.fuel_stations?")
    assert sweep == GenerationSweep(0, 0)
    for name in ("meta", "items", "ids"):
        assert await client.ttl(state_key("transport.fuel_stationsX", victim, name)) == -1


# -- 3. EXEC 때 넘친 OOM ----------------------------------------------------------


async def test_oom_at_exec_is_classified_as_out_of_memory() -> None:
    """쌓는 동안은 괜찮다가 ``EXEC`` 때 넘치면 Valkey는 ``EXECABORT … OOM``을 낸다.

    redis-py는 그때 맨 ``ExecAbortError``를 올린다 — 재시도로 풀리지 않는 OOM으로 분류해야 한다.
    """
    from redis.exceptions import ExecAbortError

    from kortravelmap.infra import valkey_state

    with pytest.raises(StateStoreOutOfMemory):
        async with valkey_state._unavailable_on_error("세대 쓰기"):
            raise ExecAbortError(
                "Transaction discarded because of: OOM command not allowed when used memory > "
                "'maxmemory'."
            )
    with pytest.raises(StateStoreError) as excinfo:
        async with valkey_state._unavailable_on_error("세대 쓰기"):
            raise ExecAbortError("Transaction discarded because of previous errors.")
    assert not isinstance(excinfo.value, StateStoreOutOfMemory)
