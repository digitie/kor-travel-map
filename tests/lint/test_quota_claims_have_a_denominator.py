"""쿼터에 대한 **수량 주장**이 근거 없이 돌아오지 못하게 한다.

2026-09-13까지 이 저장소는 upstream 쿼터에 대해 세 가지 틀린 말을 하고 있었다.

1. 관리자 UI가 모든 schedule에 "provider rate limit의 약 90% 이하를 목표로 한
   기본값"이라고 답했다. **그 90%는 계산된 적이 없다.** 분모(오퍼레이션당 일일
   트래픽)를 저장소가 갖고 있지 않았고 분자(주기당 요청 수)도 지표로 나오지
   않았다. 32개 중 31개가 같은 문자열을 받았으니 그것은 schedule에 대한 진술이
   아니라 상수였다.
2. ``kma_weather_max_grids_per_run``의 설명이 "초과분은 다음 run으로"라고 적었다.
   코드는 이월하지 않는다 — ``KmaWeatherGridLimitExceeded``로 **run 전체를
   거부한다**. 운영자가 대상을 늘리면 "나눠서 처리"가 아니라 "수집 정지"다.
   (2026-10-01 — 그 설정과 KMA 격자 asset은 ADR-104로 Map에서 제거됐다. 그래서
   그 항목을 지키던 검사도 함께 지웠다.)
3. ``settings.log_api_calls``가 "provider 호출 횟수를 ``ops.api_call_log``에 기록"
   한다고 적었다. 읽는 코드가 **없었고**, 그 표는 Map API로 들어오는 요청을 담는다.

셋 다 **읽는 사람이 검증할 수 없는 형태**로 틀렸다는 공통점이 있다. 그래서 여기서
잡는 것은 문구가 아니라 그 형태다.

**문자열 슬라이싱으로 판정하지 않는다.** 첫 판에서 그렇게 했다가 적대 리뷰에
잡혔다 — 마지막 삼중따옴표 뒤만 남기는 방식이라, 함수 안에 삼중따옴표가 하나 더 생기는 순간
검사 구간이 본문 밖으로 밀려나 아무것도 보지 못했고, 그 상태로 초록이었다. 지금은
AST로 **Field의 description**을 읽고, 화면의 설명은 수집 목록의 값을 그대로 읽는다.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from kortravelmap.core.dagster_collections import CATALOG

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[2]
_SETTINGS = _ROOT / "src" / "kortravelmap" / "settings.py"

#: 운영자에게 돌려주는 문자열에서 "N%" 모양을 찾는다.
_PERCENT_CLAIM = re.compile(r"\d+\s*%")


def test_the_collection_screen_makes_no_ratio_claim() -> None:
    """수집 화면의 설명은 분자도 분모도 없이 비율을 말하지 않는다."""

    texts = [
        piece
        for spec in CATALOG.specs
        for piece in (spec.label, spec.provides, spec.recommended.reason, spec.edit.locked_reason)
        if isinstance(piece, str)
    ]
    assert len(texts) > 60
    assert [piece for piece in texts if _PERCENT_CLAIM.search(piece)] == []


def test_the_api_call_log_is_not_advertised_as_an_upstream_counter() -> None:
    """`ops.api_call_log`는 upstream 요청 수를 세지 않는다 — 그렇게 적지 마라.

    쿼터 산수의 분자를 찾는 사람이 이 이름을 보고 멈춘다. 실제로 그 표를 채우는
    미들웨어는 **Map API로 들어오는 요청**의 method/path/status를 넣는다.
    """

    settings = _SETTINGS.read_text(encoding="utf-8")
    assert "log_api_calls: bool" not in settings, (
        "아무도 읽지 않는 `log_api_calls`가 돌아왔다. 되살리려면 실제로 읽는 코드와 "
        "함께 되살려라."
    )

    external = (_ROOT / "docs" / "external-apis.md").read_text(encoding="utf-8")
    offenders = [
        line
        for line in external.splitlines()
        if "api_call_log" in line and "provider" in line and "아니라" not in line
    ]
    assert offenders == [], (
        f"문서가 `ops.api_call_log`를 provider 호출 계수기로 소개한다: {offenders}"
    )
