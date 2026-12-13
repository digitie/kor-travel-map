"""서울 책방 fetcher — ``python-seoulgokr-api`` public client를 그대로 쓴다.

2026-09-18 prod: 서울 책방의 원천인 data.go.kr odcloud 자동변환 API가
**404 `등록되지 않은 서비스 입니다`**로 사라져 원천을 서울 열린데이터광장
OA-21062(``TbSlibBookstoreInfo``)로 옮겼다. 그 호출·파싱을 Map 안의 직접 HTTP에서
라이브러리로 옮겼다(소유자 결정). 여기서 세는 것은 Map 경계의 계약이다.

- 원천 행을 **그대로** 흘린다 — feature 신원(``STORE_SEQ_NO`` 자연키)이 바뀌지 않는다.
- 라이브러리 오류(HTTP·200 안의 오류 코드·XML 인증 실패·열 누락 drift·총계 불일치)는
  삼키지 않고 run 실패로 올라간다. 결정적 오류는 Map 경계가 다시 부르지 않는다.
- 빈 스냅샷은 실패다(권위 스냅샷 봉인 규칙).
- 인증키는 경로에 실린다 — 예외 메시지·원인 연쇄에 남지 않는다.

라이브러리 자체의 순회·파싱 규칙은 provider 저장소 테스트가 진다. 여기는 **실제
client**를 ``httpx.MockTransport``로 돌려 Map이 그것을 올바로 쓰는지만 본다.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from kortravelmap.settings import KorTravelMapSettings
from pydantic import SecretStr

from kortravelmap.dagster import provider_fetchers
from kortravelmap.dagster.provider_fetchers import (
    _SEOUL_BOOKSTORE_DECLARED_ROWS,
    _SEOUL_BOOKSTORE_MAX_ITEMS,
    _SEOUL_OPEN_DATA_PAGE_SIZE,
    ProviderCredentialMissing,
    SeoulBookstoreSnapshotEmpty,
    fetch_datagokr_file_data_records,
    fetch_seoul_open_data_bookstores,
)
from kortravelmap.dagster.quota_exhaustion import quota_exhaustion_cause
from kortravelmap.dagster.upstream_requests import (
    counting_upstream_requests,
    observed_upstream_requests,
)
from kortravelmap.dagster.upstream_transient import is_transient_upstream_failure

seoulgokr = pytest.importorskip("seoulgokr")

_SERVICE = "TbSlibBookstoreInfo"

#: 2026-09-19 라이브 OA-21062 응답 1행 — ``tests/unit/test_providers_datagokr_file_data.py``와
#: 같은 실측 행이다. 손으로 다듬지 않는다(``2283.0``·꼬리 공백·빈 ``HMPG_URL``까지 원천 모양).
_LIVE_ROW: dict[str, Any] = {
    "STORE_SEQ_NO": 2283.0,
    "STORE_NAME": "1984",
    "GU_CODE": "313",
    "CODE_VALUE": "마포구",
    "ADRES": "마포구 동교로 194 혜원빌딩",
    "TEL_NO": "02-325-1984",
    "HMPG_URL": "",
    "STORE_TYPE": "0002",
    "STORE_TYPE_NAME": "새책방      ",
    "XCNTS": "37.5573847248586",
    "YDNTS": "126.922886096614",
    "SNS": "https://www.instagram.com/1984store",
}


def _row(seq: int) -> dict[str, Any]:
    return {**_LIVE_ROW, "STORE_SEQ_NO": float(seq)}


def _ok(rows: list[dict[str, Any]] | dict[str, Any], total: int) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            _SERVICE: {
                "list_total_count": total,
                "RESULT": {"CODE": "INFO-000", "MESSAGE": "정상 처리되었습니다"},
                "row": rows,
            }
        },
    )


def _no_data() -> httpx.Response:
    """범위를 넘기면 서비스 봉투 없이 ``RESULT``만 온다(실측)."""

    return httpx.Response(
        200, json={"RESULT": {"CODE": "INFO-200", "MESSAGE": "해당하는 데이터가 없습니다."}}
    )


def _install(
    monkeypatch: pytest.MonkeyPatch,
    responses: list[httpx.Response] | Callable[[httpx.Request], httpx.Response],
) -> list[httpx.Request]:
    """fetcher가 만드는 ``httpx.AsyncClient``에 MockTransport를 끼운다.

    fetcher가 넘긴 kwargs(timeout·request hook)는 그대로 둔다 — 요청 계수 hook이
    실제로 걸리는지까지 같이 센다.
    """

    seen: list[httpx.Request] = []
    queue = list(responses) if isinstance(responses, list) else None
    real = httpx.AsyncClient

    def _handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if queue is not None:
            return queue.pop(0)
        assert callable(responses)
        return responses(request)

    def _factory(**kwargs: Any) -> httpx.AsyncClient:
        return real(transport=httpx.MockTransport(_handler), **kwargs)

    monkeypatch.setattr(provider_fetchers.httpx, "AsyncClient", _factory)
    return seen


@pytest.fixture
def map_sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Map 호출 경계의 backoff만 즉시 끝낸다(라이브러리 안의 짧은 backoff는 실제로 잔다)."""

    recorded: list[float] = []

    async def _instant(delay: float) -> None:
        recorded.append(delay)

    monkeypatch.setattr(
        provider_fetchers.upstream_retry, "asyncio", SimpleNamespace(sleep=_instant)
    )
    return recorded


def _settings(key: str | None = "seoul-key") -> KorTravelMapSettings:
    return KorTravelMapSettings(
        seoul_open_data_api_key=None if key is None else SecretStr(key)
    )


async def _collect(settings: KorTravelMapSettings) -> list[Any]:
    return [row async for row in fetch_seoul_open_data_bookstores(settings)]


async def test_live_rows_flow_through_unchanged_and_every_request_is_counted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """원천 행이 **바이트 그대로** 나가야 자연키가 같다(``2283.0`` → dialect가 ``"2283"``).

    페이지는 받은 행 수로 전진하고 선언 총계에서 멈춘다.
    """

    def unexpected_call_logger(**_kwargs: Any) -> None:
        pytest.fail("서울 열린데이터의 URL은 호출 기록 transport로 넘기지 않는다")

    monkeypatch.setattr(provider_fetchers, "outbound_async_client", unexpected_call_logger)
    total = _SEOUL_OPEN_DATA_PAGE_SIZE + 1
    seen = _install(
        monkeypatch,
        [
            _ok([_row(seq) for seq in range(1, _SEOUL_OPEN_DATA_PAGE_SIZE + 1)], total),
            _ok([_LIVE_ROW], total),
        ],
    )

    with counting_upstream_requests():
        rows = await _collect(_settings())
        counted = observed_upstream_requests()

    assert len(rows) == total
    assert rows[-1] == _LIVE_ROW
    assert isinstance(rows[-1]["STORE_SEQ_NO"], float)
    assert rows[-1]["STORE_TYPE_NAME"] == "새책방      "
    assert [request.url.path for request in seen] == [
        f"/seoul-key/json/{_SERVICE}/1/{_SEOUL_OPEN_DATA_PAGE_SIZE}/",
        f"/seoul-key/json/{_SERVICE}/{_SEOUL_OPEN_DATA_PAGE_SIZE + 1}/"
        f"{_SEOUL_OPEN_DATA_PAGE_SIZE * 2}/",
    ]
    assert seen[0].url.host == "openapi.seoul.go.kr"
    assert seen[0].url.port == 8088
    assert counted == 2


async def test_a_single_row_object_is_not_read_as_zero_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """행이 하나일 때 이 포털은 list가 아니라 object 하나를 준다."""

    _install(monkeypatch, [_ok(dict(_LIVE_ROW), 1)])

    assert await _collect(_settings()) == [_LIVE_ROW]


async def test_a_first_page_with_no_rows_is_a_failure_not_an_empty_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """**빈 스냅샷은 실패다.** 이 행들은 ``authoritative_snapshot_complete=True``로 봉인된다."""

    _install(monkeypatch, [_ok([], 0)])

    with pytest.raises(SeoulBookstoreSnapshotEmpty, match="0건"):
        await _collect(_settings())


async def test_a_first_request_saying_no_data_is_also_a_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """첫 요청이 ``INFO-200``이면 전량이 사라졌거나 서비스명이 바뀐 것이다."""

    _install(monkeypatch, [_no_data()])

    with pytest.raises(SeoulBookstoreSnapshotEmpty):
        await _collect(_settings())


async def test_no_data_before_the_declared_total_fails_the_run(
    monkeypatch: pytest.MonkeyPatch, map_sleeps: list[float]
) -> None:
    """총계에 닿기 전의 ``INFO-200``은 정상 종료가 아니라 **불완전 스냅샷**이다.

    종전 Map fetcher는 이것을 정상 종료로 읽어 잘린 스냅샷을 권위로 봉인할 수 있었다.
    결정적 실패라 Map 경계가 다시 부르지 않는다.
    """

    seen = _install(monkeypatch, [_ok([_row(1)], 5), _no_data()])

    with pytest.raises(seoulgokr.SeoulBookstoreSnapshotError):
        await _collect(_settings())
    assert len(seen) == 2
    assert map_sleeps == []


async def test_a_missing_column_is_drift_and_fails_the_run_without_retry(
    monkeypatch: pytest.MonkeyPatch, map_sleeps: list[float]
) -> None:
    """열 누락은 ``None``으로 채워 적재하지 않고 run을 실패시킨다.

    큐·asset 두 경로가 모두 지나는 ``fetch_datagokr_file_data_records``에서 센다.
    """

    broken = dict(_LIVE_ROW)
    del broken["ADRES"]
    seen = _install(monkeypatch, [_ok([_row(1), broken], 2)])

    with pytest.raises(seoulgokr.SeoulBookstoreSchemaError) as excinfo:
        [
            row
            async for row in fetch_datagokr_file_data_records(
                _settings(), dataset_key="datagokr_seoul_bookstores"
            )
        ]

    assert excinfo.value.missing_fields == ("ADRES",)
    assert not is_transient_upstream_failure(excinfo.value)
    assert len(seen) == 1
    assert map_sleeps == []


async def test_an_error_code_in_a_200_body_is_not_treated_as_empty(
    monkeypatch: pytest.MonkeyPatch, map_sleeps: list[float]
) -> None:
    """HTTP 200 + 오류 코드를 빈 결과로 삼키면 **거짓 전량 적재**가 된다."""

    seen = _install(
        monkeypatch, [httpx.Response(200, json={"RESULT": {"CODE": "ERROR-310", "MESSAGE": "x"}})]
    )

    with pytest.raises(seoulgokr.SeoulUpstreamError, match="ERROR-310"):
        await _collect(_settings())
    assert len(seen) == 1
    assert map_sleeps == []


async def test_an_xml_auth_failure_for_a_json_request_fails_without_the_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """인증 실패는 ``json``을 요청해도 XML로 온다(실측) — 파싱 실패가 아니라 오류 코드다."""

    _install(
        monkeypatch,
        [
            httpx.Response(
                200,
                headers={"content-type": "text/xml;charset=utf-8"},
                content=b"<RESULT><CODE>INFO-100</CODE></RESULT>",
            )
        ],
    )

    with pytest.raises(seoulgokr.SeoulUpstreamError) as excinfo:
        await _collect(_settings())

    assert excinfo.value.code == "INFO-100"
    assert "seoul-key" not in str(excinfo.value)
    assert "seoul-key" not in repr(excinfo.value.request)
    assert excinfo.value.__cause__ is None


async def test_an_http_error_never_carries_the_key_that_sits_in_the_path(
    monkeypatch: pytest.MonkeyPatch, map_sleeps: list[float]
) -> None:
    """HTTP 오류 메시지·원인 연쇄에 **인증키가 들어가면 안 된다.**

    그 메시지는 Dagster step-failure 이벤트와 compute log에 영속 기록되고, 큐 경로는
    ``raise ... from exc``로 체인까지 보존한다. 404는 결정적이라 어느 층도 다시 부르지 않는다.
    """

    seen = _install(monkeypatch, lambda _request: httpx.Response(404))

    with pytest.raises(seoulgokr.SeoulHttpError) as excinfo:
        await _collect(_settings())

    assert len(seen) == 1
    assert map_sleeps == []
    message = str(excinfo.value)
    assert "404" in message
    assert "seoul-key" not in message
    assert "seoul-key" not in repr(excinfo.value.request)
    assert excinfo.value.__cause__ is None


async def test_a_transient_5xx_is_retried_and_each_attempt_is_counted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """5xx는 라이브러리가 그 페이지를 다시 부른다. 요청 hook이 재시도까지 센다."""

    seen = _install(monkeypatch, [httpx.Response(503), _ok([_LIVE_ROW], 1)])

    with counting_upstream_requests():
        rows = await _collect(_settings())
        counted = observed_upstream_requests()

    assert rows == [_LIVE_ROW]
    assert len(seen) == 2
    assert counted == 2


async def test_a_network_failure_is_retried_at_the_map_boundary(
    monkeypatch: pytest.MonkeyPatch, map_sleeps: list[float]
) -> None:
    """라이브러리는 연결 실패를 ``status_code=0``으로 던진다 — Map 경계가 일시 오류로 본다.

    lib 안의 시도는 경계 호출당 **최대 2회**(1 + ``PROVIDER_CLIENT_INNER_RETRIES``)다.
    """

    attempts = 0

    def _respond(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts <= 2:  # 첫 경계 호출의 lib 시도 2회를 모두 소진한다
            raise httpx.ConnectError("refused", request=request)
        return _ok([_LIVE_ROW], 1)

    _install(monkeypatch, _respond)

    assert await _collect(_settings()) == [_LIVE_ROW]
    assert attempts == 3
    assert len(map_sleeps) == 1


async def test_retry_layers_do_not_multiply_past_two_attempts_per_boundary_call(
    monkeypatch: pytest.MonkeyPatch, map_sleeps: list[float]
) -> None:
    """lib 재시도(1) x Map 경계(2회) = 4시도. lib 기본값(2)을 쓰면 6시도로 불어난다."""

    attempts = 0

    def _respond(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise httpx.ConnectError("refused", request=request)

    _install(monkeypatch, _respond)

    with pytest.raises(seoulgokr.SeoulHttpError):
        await _collect(_settings())

    boundary_calls = len(map_sleeps) + 1
    assert boundary_calls == 2
    assert attempts == 4
    assert attempts <= 2 * boundary_calls


async def test_a_daily_quota_error_is_terminal_and_not_retried(
    monkeypatch: pytest.MonkeyPatch, map_sleeps: list[float]
) -> None:
    """``ERROR-337``(일일 한도)은 lib이 ``failure_kind="quota"``를 붙인다.

    Map의 쿼터 판정이 그것을 찾아야 Dagster step 재시도(60·120·240초)까지 꺼진다.
    """

    seen = _install(
        monkeypatch,
        [httpx.Response(200, json={"RESULT": {"CODE": "ERROR-337", "MESSAGE": "x"}})],
    )

    with pytest.raises(seoulgokr.SeoulUpstreamError) as excinfo:
        await _collect(_settings())

    assert excinfo.value.failure_kind == "quota"
    assert quota_exhaustion_cause(excinfo.value) is excinfo.value
    assert not is_transient_upstream_failure(excinfo.value)
    assert len(seen) == 1
    assert map_sleeps == []


async def test_a_declared_total_over_the_ceiling_fails_loudly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """총계를 신뢰할 수 없을 때도 무한히 돌지 않는다 — 조용한 절단 대신 시끄러운 실패다."""

    _install(monkeypatch, [_ok([_LIVE_ROW], _SEOUL_BOOKSTORE_MAX_ITEMS + 1)])

    with pytest.raises(seoulgokr.SeoulBookstoreSnapshotError, match="상한"):
        await _collect(_settings())


async def test_the_missing_key_says_which_portal_it_belongs_to() -> None:
    """data.go.kr 키로는 이 포털이 열리지 않는다 — 오류가 그것을 말해야 한다."""

    with pytest.raises(ProviderCredentialMissing) as excinfo:
        await _collect(_settings(None))

    message = str(excinfo.value)
    assert "SEOUL_OPEN_DATA_API_KEY" in message
    assert "DATA_GO_KR_SERVICE_KEY" in message


async def test_a_data_go_kr_key_in_the_env_is_never_sent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """라이브러리 ``from_env``는 data.go.kr 키 별칭까지 읽는다 — Map은 그 길을 쓰지 않는다."""

    monkeypatch.setenv("DATA_GO_KR_SERVICE_KEY", "datagokr-key")
    seen = _install(monkeypatch, [_ok([_LIVE_ROW], 1)])

    await _collect(_settings())

    assert "datagokr-key" not in str(seen[0].url)
    assert "/seoul-key/" in seen[0].url.path


async def test_the_file_data_fetcher_routes_the_seoul_dataset_to_the_new_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """**분기가 fetcher 안에 있어야 한다** — Dagster resource와 feature-update worker 둘 다."""

    seen = _install(monkeypatch, [_ok([_row(1), _row(2)], 2)])

    received = [
        row
        async for row in fetch_datagokr_file_data_records(
            _settings(), dataset_key="datagokr_seoul_bookstores"
        )
    ]

    assert len(received) == 2
    assert _SERVICE in seen[0].url.path


def test_the_seoul_item_ceiling_has_headroom_over_the_observed_rows() -> None:
    """상한은 실측의 배수여야 한다 — 실측에 붙여 두면 원천이 조금만 자라도 잘린다."""

    assert math.ceil(_SEOUL_BOOKSTORE_DECLARED_ROWS / _SEOUL_OPEN_DATA_PAGE_SIZE) * 2 <= (
        _SEOUL_BOOKSTORE_MAX_ITEMS // _SEOUL_OPEN_DATA_PAGE_SIZE
    )
    assert _SEOUL_BOOKSTORE_MAX_ITEMS >= _SEOUL_BOOKSTORE_DECLARED_ROWS * 10
    # 상한은 여전히 **천장**이어야 한다.
    assert _SEOUL_BOOKSTORE_MAX_ITEMS <= 1_000_000
    # 실측 상수를 낮춰 위 검사를 통과시키는 길을 막는다.
    assert _SEOUL_BOOKSTORE_DECLARED_ROWS >= 606
