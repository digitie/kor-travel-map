#!/usr/bin/env python3
"""배포된 세대가 **run을 완주시키는지** 실측한다 (T-VN-DAGSTER-STORAGE 조문 3) — Map 고정 인자.

배포 사후점검은 컨테이너가 healthy인지와 정본/실물 image가 같은지를 본다. 그 둘이
초록이어도 run은 한 번도 끝나지 않을 수 있다 — 2026-09-11에 정확히 그랬다(`dagster.yaml`이
로컬 쓰기 두 축을 선언하지 않아 Dagster가 봉인된 `DAGSTER_HOME` 아래에 쓰려 했다).
**healthy와 "실행 가능"은 다른 사실이다.** 이 게이트가 그 둘을 가른다.

게이트 본체(다섯 축 A~E의 판정·관측·exit code)는 ``kortravelcommon.dagster_run_completion``이
소유한다(2026-12-17 공용화 — 원식이 이 스크립트였다). 이 파일은 Map의 고정 실행 인자만 갖는다 —
code location·repository·탐침 job·gate tag·env 이름. 공용 모듈을 직접 불러도 같다::

    docker exec -i "$C" python -I -m kortravelcommon.dagster_run_completion \\
        --location kortravelmap.dagster.definitions --repository __repository__ \\
        --probe-job map_run_heartbeat --gate-tag kor_travel_map.gate_kind \\
        --dsn-env KOR_TRAVEL_MAP_DAGSTER_PG_URL --port-env KOR_TRAVEL_MAP_DAGSTER_PORT --json

실행 위치는 ``dagster``(webserver) 컨테이너다 — metadata DSN과 GraphQL endpoint가 거기 있다.
``scripts/``는 이미지에 없으므로 stdin으로 밀어 넣는다::

    C=$(docker ps --filter label=com.docker.compose.service=dagster \\
                  --format '{{.Names}}' | head -1)
    docker exec -i "$C" python3 - --json < scripts/dagster_run_completion_gate.py

뒤에 붙인 인자(``--json``·``--timeout-seconds`` 등)는 고정 인자 뒤에 그대로 넘긴다.

원식과 달라진 점(공용 이관):

- daemon heartbeat 유예는 env가 아니라 ``--heartbeat-tolerance-seconds`` 인자다. 원식이 읽던
  ``DAGSTER_DAEMON_HEARTBEAT_TOLERANCE``가 이 컨테이너에 있으면 이 파일이 그 값을 인자로 옮긴다.
- population에 ``epoch_utc``가 없다.
- run 하한에서 빼는 게이트 run이 tag **key**(``kor_travel_map.gate_kind``, 값 무관)와 탐침 job
  이름 기준이다 — UI에서 수동으로 띄운 탐침도 하한을 채우지 않는다.
- 관측 중 DB·응답 형태 오류도 exit 3(관측 불가)이다.

exit code
    0  전부 통과
    1  판정 실패 — 다섯 축 중 하나가 red
    2  env/config 부재 — 판정 불가
    3  관측 불가 — GraphQL 도달 실패, code location 로딩 실패, 탐침 job 부재
"""

from __future__ import annotations

import os
import sys

from kortravelcommon.dagster_run_completion import main as _gate_main

#: Map의 code location. ``docker/workspace.yaml``의 ``location_name``이 정본이다
#: (``tests/unit/test_dagster_code_location_is_one_name.py``가 결박).
_CODE_LOCATION = "kortravelmap.dagster.definitions"
_REPOSITORY_NAME = "__repository__"
#: 탐침. **일을 하지 않는 전용 job**이다(``kortravelmap.dagster.run_heartbeat``). 성질은
#: ``tests/lint/test_run_completion_gate_measures_what_it_claims.py``가 이 값에서 출발해
#: Definitions의 job을 풀어 결박한다 — 이름이 아니라 요구 resource·config·op 모듈 import·
#: 실제 in-process 완주로.
_PROBE_JOB = "map_run_heartbeat"
#: 이 게이트가 만든 run임을 표시하는 tag key. 잔여물 판독과 run 하한 제외에 쓴다.
_GATE_TAG = "kor_travel_map.gate_kind"
_DSN_ENV = "KOR_TRAVEL_MAP_DAGSTER_PG_URL"
_PORT_ENV = "KOR_TRAVEL_MAP_DAGSTER_PORT"
_HEARTBEAT_TOLERANCE_ENV = "DAGSTER_DAEMON_HEARTBEAT_TOLERANCE"

#: 공용 게이트에 넘기는 Map 고정 인자.
GATE_ARGS = (
    "--location",
    _CODE_LOCATION,
    "--repository",
    _REPOSITORY_NAME,
    "--probe-job",
    _PROBE_JOB,
    "--gate-tag",
    _GATE_TAG,
    "--dsn-env",
    _DSN_ENV,
    "--port-env",
    _PORT_ENV,
)


def gate_argv(extra: list[str], environ: dict[str, str]) -> list[str]:
    """고정 인자 + (있으면) env의 heartbeat 유예 + 호출자 인자."""

    tolerance = environ.get(_HEARTBEAT_TOLERANCE_ENV, "").strip()
    valid = tolerance.isdecimal() and int(tolerance) > 0
    from_env = ["--heartbeat-tolerance-seconds", tolerance] if valid else []
    return [*GATE_ARGS, *from_env, *extra]


def main() -> int:
    return _gate_main(gate_argv(sys.argv[1:], dict(os.environ)))


if __name__ == "__main__":
    raise SystemExit(main())
