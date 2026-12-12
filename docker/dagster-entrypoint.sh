#!/bin/sh
set -eu

api_only_name="$(
  /usr/local/bin/python -I -c '
import os

manual_create_names = {
    "KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN",
    "KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256",
    "KOR_TRAVEL_MAP_API_ADMIN_MANUAL_FEATURE_CREATE_ENABLED",
}
print(
    next(
        (
            name
            for name in os.environ
            if name in manual_create_names
            or name.startswith(
                ("KOR_TRAVEL_MAP_API_OPS_", "KOR_TRAVEL_MAP_OPS_")
            )
        ),
        "",
    ),
    end="",
)
'
)"
if [ -n "$api_only_name" ]; then
  case "$api_only_name" in
    KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN | \
      KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256 | \
      KOR_TRAVEL_MAP_API_ADMIN_MANUAL_FEATURE_CREATE_ENABLED)
      echo "manual Feature create credential key must not enter Dagster process: $api_only_name" >&2
      ;;
    *)
      echo "API-only ops principal key must not enter Dagster process: $api_only_name" >&2
      ;;
  esac
  exit 1
fi

application_privileged_name="$(
  /usr/local/bin/python -I -c '
import os

# ADR-100: 세 비밀번호 이름이 KOR_TRAVEL_MAP_SERVICE_PASSWORD 하나로 합쳐졌고,
# 두 DSN 이름은 이 집합에서 **지웠다**. 이름만 바꾸면 KOR_TRAVEL_MAP_PG_DSN이 금지
# 목록에 들어가는데 아래 production 분기가 그 이름을 요구하므로 Dagster가 매 기동마다
# 죽는다. 애플리케이션 DSN을 이 one-shot에서 차단하는 일은 storage_input_preflight의
# KOR_TRAVEL_MAP_PG_DSN 검사가 계속 맡는다.
exact_names = {
    "KOR_TRAVEL_MAP_ALEMBIC_USE_SCHEMA_OWNER_ROLE",
    "KOR_TRAVEL_MAP_BOOTSTRAP_PG_DSN",
    "KOR_TRAVEL_MAP_SERVICE_PASSWORD",
    "KOR_TRAVEL_MAP_POSTGRES_DB",
    "KOR_TRAVEL_MAP_POSTGRES_PASSWORD",
    "KOR_TRAVEL_MAP_POSTGRES_USER",
}
print(
    next(
        (
            name
            for name in os.environ
            if name in exact_names
            or name.startswith("KOR_TRAVEL_MAP_DB_ROLE_BOOTSTRAP_")
        ),
        "",
    ),
    end="",
)
'
)"
if [ -n "$application_privileged_name" ]; then
  echo "application migration/bootstrap credential key must not enter Dagster process: $application_privileged_name" >&2
  exit 1
fi

if [ "${KOR_TRAVEL_MAP_DAGSTER_PROFILE+x}" = "x" ]; then
  dagster_profile="$KOR_TRAVEL_MAP_DAGSTER_PROFILE"
else
  dagster_profile="production"
fi
case "$dagster_profile" in
  production | local-dev) ;;
  *)
    echo "KOR_TRAVEL_MAP_DAGSTER_PROFILE must be exactly production or local-dev" >&2
    exit 1
    ;;
esac
if [ "$dagster_profile" = "production" ] \
  && { [ "${PYTHONPATH+x}" = "x" ] \
    || [ "${PYTHONHOME+x}" = "x" ] \
    || [ "${PYTHONUSERBASE+x}" = "x" ]; }; then
  echo "production Dagster forbids PYTHONPATH, PYTHONHOME, and PYTHONUSERBASE overrides" >&2
  exit 1
fi
if [ "$dagster_profile" = "production" ] \
  && [ "${PYTHONNOUSERSITE:-}" != "1" ]; then
  echo "production Dagster requires PYTHONNOUSERSITE=1" >&2
  exit 1
fi
if [ "$dagster_profile" = "production" ] \
  && [ "${PATH:-}" != "/usr/local/bin:/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin" ]; then
  echo "production Dagster requires the sealed runtime PATH" >&2
  exit 1
fi
if [ "$dagster_profile" = "production" ] \
  && [ "${DAGSTER_HOME:-}" != "/opt/dagster/dagster_home" ]; then
  echo "production Dagster requires the sealed DAGSTER_HOME" >&2
  exit 1
fi

runtime_preflight() {
  # ADR-102: 런타임은 metadata DB 신원을 다시 증명하지 않는다. storage one-shot
  # (`ktm-dagster-storage migrate`)이 매 배포 멱등하게 head까지 올리고, 그 결과는
  # Manager가 metadata DB를 직접 읽어 확인한다. Manager가 전환기 동안 마운트하는
  # storage permit 디렉터리는 여기서도 one-shot에서도 읽지 않는다.
  if [ "$dagster_profile" = "production" ]; then
    # production runtime은 application DSN 하나를 요구하고, 미설정·빈 값 모두 실제
    # Dagster 기동 **앞**에서 거부한다.
    #
    # ADR-100: 예전에는 verifier가 보는 named DSN(`..._DAGSTER_RUNTIME_PG_DSN`)과
    # Dagster resource가 읽는 `KOR_TRAVEL_MAP_PG_DSN`이 **다른 두 이름**이었기 때문에
    # 둘이 문자열까지 같은지 확인하는 split-brain 검사가 필요했다. 이름이 하나가 된
    # 지금 그 검사는 변수를 자기 자신과 비교하는 항진명제라서 지웠다.
    dagster_runtime_dsn="${KOR_TRAVEL_MAP_PG_DSN:?KOR_TRAVEL_MAP_PG_DSN is required in production}"
    export KOR_TRAVEL_MAP_PG_DSN="$dagster_runtime_dsn"

    # ADR-100: 걷어낼 두 번째 DSN 이름이 없다 — `KOR_TRAVEL_MAP_PG_DSN`은 Dagster
    # resource가 읽어야 하므로 남는다.
  fi
  /usr/local/bin/python -I -m kortravelmap.dagster.runtime_preflight
}

storage_input_preflight() {
  # ADR-100: 애플리케이션 DSN을 이 metadata one-shot에서 차단하는 일은 아래
  # `KOR_TRAVEL_MAP_PG_DSN` 검사 하나로 충분하다 — 예전의 per-role 이름은 그 값의
  # 두 번째 통로였고, 통로가 하나가 된 지금 이 검사가 여전히 그것을 잡는다.
  if [ "${KOR_TRAVEL_MAP_PG_DSN+x}" = "x" ]; then
    echo "Dagster metadata migration forbids application runtime inputs" >&2
    exit 1
  fi
}

if [ "$dagster_profile" = "production" ]; then
  # production은 fixed image executable과 한 가지 argv 형상만 허용한다. bare PATH
  # lookup과 shell command override는 다른 executable을 실행할 수 있으므로
  # Manager launch attestation 이전에도 image 안에서 fail-close한다.
  case "${1:-}" in
    /usr/local/bin/dagster-webserver)
      # ADR-069 짝: webserver는 code location을 더 이상 직접 import하지 않는다
      # (`-m`) — `dagster-code-server`가 유일한 code location 로더가 되고,
      # webserver는 workspace.yaml의 grpc_server로만 그것을 가리킨다(weather/geo/
      # transport와 같은 형태). argv 개수는 그대로 7개다.
      if [ "$#" -ne 7 ] \
        || [ "${2:-}" != "-w" ] \
        || [ "${3:-}" != "/opt/dagster/dagster_home/workspace.yaml" ] \
        || [ "${4:-}" != "-h" ] \
        || [ "${5:-}" != "0.0.0.0" ] \
        || [ "${6:-}" != "-p" ]; then
        echo "production Dagster webserver argv does not match the sealed launch contract" >&2
        exit 1
      fi
      case "${7:-}" in
        "" | *[!0-9]*)
          echo "production Dagster webserver port must be numeric" >&2
          exit 1
          ;;
      esac
      if [ "$7" -lt 1 ] || [ "$7" -gt 65535 ]; then
        echo "production Dagster webserver port is outside 1..65535" >&2
        exit 1
      fi
      runtime_preflight
      ;;
    /usr/local/bin/dagster-daemon)
      # ADR-069 짝 — daemon도 더 이상 code location을 직접 import하지 않는다.
      # code location이 로드 가능한지의 신호는 이제 daemon 자신이 아니라
      # dagster-code-server 컨테이너다.
      if [ "$#" -ne 4 ] \
        || [ "${2:-}" != "run" ] \
        || [ "${3:-}" != "-w" ] \
        || [ "${4:-}" != "/opt/dagster/dagster_home/workspace.yaml" ]; then
        echo "production Dagster daemon argv does not match the sealed launch contract" >&2
        exit 1
      fi
      runtime_preflight
      ;;
    /usr/local/bin/dagster)
      # ADR-069 짝 — 실제 code location이 도는 유일한 프로세스. `DefaultRunLauncher`의
      # run worker는 이 프로세스의 자식으로 뜬다. gRPC에는 인증이 없으므로 `-h`는
      # loopback으로 고정한다(weather와 같은 이유 — Manager launch attestation
      # 이전에도 image 안에서 fail-close).
      #
      # 하위 명령은 정확히 `code-server start`다. proxy가 자식 gRPC(UDS socket)를 띄우고
      # location reload(`ReloadCode`) 때 자식을 새로 띄워 definitions를 다시 import한다 —
      # schedule override처럼 import 때 읽는 값이 reload로 반영되는 유일한 모양이다.
      # 최상위 `api grpc`는 reload를 "not currently supported" 경고만 남기고 무시해서
      # (2026-10-01 n150 C7), Manager compose(#1295)와 standalone compose(#1304)가 모두
      # `code-server start`로 옮긴 뒤 봉인에서 뺐다(2026-10-07). proxy의 자식 gRPC는 이
      # 프로세스가 직접 띄우므로 이 봉인을 다시 지나지 않는다.
      if [ "$#" -ne 9 ] \
        || [ "${2:-}" != "code-server" ] \
        || [ "${3:-}" != "start" ] \
        || [ "${4:-}" != "-h" ] \
        || [ "${5:-}" != "127.0.0.1" ] \
        || [ "${6:-}" != "-p" ] \
        || [ "${8:-}" != "-m" ] \
        || [ "${9:-}" != "kortravelmap.dagster.definitions" ]; then
        echo "production Dagster code server argv does not match the sealed launch contract" >&2
        exit 1
      fi
      case "${7:-}" in
        "" | *[!0-9]*)
          echo "production Dagster code server port must be numeric" >&2
          exit 1
          ;;
      esac
      if [ "$7" -lt 1 ] || [ "$7" -gt 65535 ]; then
        echo "production Dagster code server port is outside 1..65535" >&2
        exit 1
      fi
      runtime_preflight
      ;;
    /usr/local/bin/python)
      # H1(2026-12-12) — 위 code-server를 kortravelcommon heartbeat 래퍼 안에서 띄우는 모양.
      # Docker healthcheck이 점검마다 Python+grpc를 새로 띄우던 inline probe(점검 1회 자식 CPU
      # 81.5 ms, 부하 때 timeout)를 code server 프로세스 안 스레드로 옮긴다 — 판정(proxy Check →
      # 자식 ListRepositories, 장기 실패 때 PID 1 종료, 고아 run 정리)은
      # `kortravelcommon.dagster_heartbeat:code_server_probe`가 하고, 성공했을 때만
      # /tmp/kt-heartbeat를 갱신한다. healthcheck은 그 파일의 신선도만 `find`로 본다.
      # `--` 뒤 `dagster code-server start …`는 **같은 프로세스**에서 console script entry
      # point로 실행된다(경로의 basename으로 찾는다 — PATH lookup이 아니다). 꼬리는 위 9-argv
      # 봉인과 같은 모양이다(대상도 절대 경로 `/usr/local/bin/dagster`).
      if [ "$#" -ne 18 ] \
        || [ "${2:-}" != "-m" ] \
        || [ "${3:-}" != "kortravelcommon.heartbeat" ] \
        || [ "${4:-}" != "run" ] \
        || [ "${5:-}" != "--file" ] \
        || [ "${6:-}" != "/tmp/kt-heartbeat" ] \
        || [ "${7:-}" != "--probe" ] \
        || [ "${8:-}" != "kortravelcommon.dagster_heartbeat:code_server_probe" ] \
        || [ "${9:-}" != "--" ] \
        || [ "${10:-}" != "/usr/local/bin/dagster" ] \
        || [ "${11:-}" != "code-server" ] \
        || [ "${12:-}" != "start" ] \
        || [ "${13:-}" != "-h" ] \
        || [ "${14:-}" != "127.0.0.1" ] \
        || [ "${15:-}" != "-p" ] \
        || [ "${17:-}" != "-m" ] \
        || [ "${18:-}" != "kortravelmap.dagster.definitions" ]; then
        echo "production Dagster heartbeat code server argv does not match the sealed launch contract" >&2
        exit 1
      fi
      case "${16:-}" in
        "" | *[!0-9]*)
          echo "production Dagster code server port must be numeric" >&2
          exit 1
          ;;
      esac
      if [ "${16}" -lt 1 ] || [ "${16}" -gt 65535 ]; then
        echo "production Dagster code server port is outside 1..65535" >&2
        exit 1
      fi
      # 앞 컨테이너 실행이 남긴 heartbeat 파일을 preflight(수 초) 전에 지운다. 남겨 두면 새 writer가
      # 표지를 쓰기 전 첫 healthcheck이 낡은 파일과 같은 PID(init: true 아래 매번 같은 값)를 보고
      # 새 프로세스를 SIGKILL하는 재시작 고리가 된다(H1 리뷰 P1). common py 0.1.0.dev7의 check도
      # PID 1보다 오래된 파일로는 죽이지 않지만, 이 줄은 그와 무관하게 고리를 끊는다.
      rm -f -- /tmp/kt-heartbeat
      runtime_preflight
      # 아래 공통 exec(`python -I "$@"`)는 $1을 실행할 스크립트로 받는다 — 인터프리터 자신은 뺀다.
      shift
      ;;
    /usr/local/bin/ktm-dagster-storage)
      if [ "$#" -ne 2 ] || [ "${2:-}" != "migrate" ]; then
        echo "production Dagster storage argv does not match the sealed launch contract" >&2
        exit 1
      fi
      storage_input_preflight
      ;;
    *)
      echo "production Dagster requires a sealed absolute runtime command" >&2
      exit 1
      ;;
  esac
else
  case "${1:-}" in
    /usr/local/bin/ktm-dagster-storage)
      if [ "${2:-}" = "migrate" ]; then
        storage_input_preflight
      fi
      ;;
    dagster-webserver | /usr/local/bin/dagster-webserver)
      runtime_preflight
      ;;
    dagster-daemon | /usr/local/bin/dagster-daemon)
      if [ "${2:-}" = "run" ]; then
        runtime_preflight
      fi
      ;;
    dagster | /usr/local/bin/dagster)
      if [ "${2:-}" = "code-server" ] && [ "${3:-}" = "start" ]; then
        runtime_preflight
      fi
      ;;
    python | /usr/local/bin/python)
      # H1 heartbeat 래퍼 안의 code-server(production 봉인의 같은 모양을 느슨하게).
      if [ "${2:-}" = "-m" ] && [ "${3:-}" = "kortravelcommon.heartbeat" ] \
        && [ "${4:-}" = "run" ]; then
        rm -f -- /tmp/kt-heartbeat  # 아래 production 분기와 같은 이유(앞 실행이 남긴 파일).
        runtime_preflight
      fi
      ;;
    sh | /bin/sh)
      if [ "${2:-}" = "-c" ]; then
        case "${3:-}" in
          dagster-webserver\ * | exec\ dagster-webserver\ *)
            runtime_preflight
            ;;
          dagster-daemon\ run\ * | exec\ dagster-daemon\ run\ *)
            runtime_preflight
            ;;
        esac
      fi
      ;;
  esac
fi

if [ "$dagster_profile" = "production" ]; then
  # Console-script shebang은 writable HOME의 user-site/sitecustomize를 읽을 수 있다.
  # 검증한 fixed script 자체를 isolated interpreter로 실행해 candidate 밖 Python
  # import 경로를 runtime/daemon/storage process에서도 끊는다.
  #
  # `-I`는 이 프로세스에만 걸린다. 이 프로세스가 띄우는 Python — `code-server start`의
  # 자식 gRPC와 run worker(`sys.executable -m dagster ...`) — 에는 걸리지 않는다(run
  # worker는 최상위 `api grpc`를 쓰던 때부터 그랬다). `-I`가 막던 것 중 user site(`-s`)는 위에서 요구한
  # `PYTHONNOUSERSITE=1`이, `-E`가 무시하던 `PYTHONPATH`·`PYTHONHOME`·`PYTHONUSERBASE`는
  # 위의 거부가 env로 자식까지 막는다. `PYTHONSAFEPATH=1`은 **인터프리터가** `-m` 때 cwd를
  # `sys.path` 앞에 넣는 것(`-P`)만 자식까지 막는다. dagster 자신도 code location을 싣기 전에
  # working directory(`-d`, 없으면 cwd)를 `sys.path`에 넣는다(`code_server.py`·
  # `code_pointer.py`) — 그것은 이 변수로 막히지 않는다. 그 경로 `/app`은 root 소유 0555이고
  # 비어 있어 거기서 import될 것이 없다; 막는 것은 그 디렉터리의 권한이다.
  export PYTHONSAFEPATH=1
  exec /usr/local/bin/python -I "$@"
fi
exec "$@"
