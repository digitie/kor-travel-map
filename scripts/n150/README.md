# scripts/n150 — n150 재핀 사이클 호스트 스크립트

ADR-102 결정 6에 따라 n150 `/root`에만 있던 재핀 사이클 스크립트를 저장소에서 버전
관리한다. 저장소가 정본이고, 호스트 사본은 그것을 복사한 것이다.

| 파일 | 역할 |
| --- | --- |
| `chain17.sh` | 전체 사이클: pair 계약 preflight → 회전 → Manager rebuild → `chain16.sh`. PinVi는 생략하면 핀 원장의 현재 pinvi를 그대로 다시 핀하고, 원장과 다른 PinVi를 올릴 때는(같은 Map이든 새 Map이든) `PINVI_OVERRIDE=<sha40>` |
| `chain16.sh` | 후반부: C7 executor 이미지 → `repin.sh` → M01 ACL preflight → D1 → lane 정리 → D2 |
| `repin.sh` | 핀 원장 대조, executor 이미지 라벨 확인, `/root/.d2-live.env`의 비밀 아닌 두 키 갱신, Dagster service 키를 Manager 토폴로지에서 유도, D2 fixture DSN 유도, D2 fixture Alembic head 키를 API 이미지에서 유도 |
| `run-d2.sh` | D2 러너를 D1과 같은 체크아웃(`/home/digitie/ktm-c7-$MAP`)에서 실행 (chain16의 systemd unit) |
| `adjudicate.sh` | rebuild가 가로지른 v4 BLOCKED lane을 잔여물 0 실측 뒤 `clear-blocked`로 정리 (chain16 lane 정리 단계) |
| `dagster-freeze.py` | Map Dagster location의 RUNNING schedule·sensor 전체를 스냅샷 뒤 멈추고 run 0까지 기다린다(`freeze`), 스냅샷대로 되돌린다(`unfreeze`), `status`. 옛 `~/freeze.py`·`~/freeze1122d.py`를 대신한다 — 아래 §Dagster freeze |
| `valkey-state-audit.sh` (+`.lua`) | Map Valkey 상태 저장소 읽기 전용 감사 — 메모리 비율과 데이터셋별 만료 없는 고아 세대 키 수. 아래 §Valkey 상태 감사 |

## DB에 닿는 법 — instance를 적지 않는다

스크립트에는 Map DB instance의 이름·port·superuser가 없다(ADR-103 — prod Map DB는 전용
instance에서 공용 instance로 옮긴다). DB 접근은 **실행 중인 Map API 컨테이너**에서 유도한다.
그 컨테이너는 세 스크립트(`repin.sh`, `chain16.sh` M01 preflight, `adjudicate.sh`)가 D2 러너와
같은 방법으로 찾는다: `docker compose --project-directory /opt/kor-travel-docker-manager ps
--no-trunc -q "$E2E_C7_MAP_API_SERVICE"`, 정확히 하나. 러너가 도는 compose project(`run-d2.sh`의
cwd)로 좁히므로 같은 service 라벨을 단 다른 stack(격리 live 등)의 컨테이너를 집지 않는다.
조회의 stderr는 버린다(셸 `2>/dev/null`, python `capture_output=True`). compose는 `ps`에서도
project `.env`를 해석하며 `$`가 든 값의 꼬리를 "variable is not set" 경고로 찍는데, n150에서는 그
꼬리가 비밀의 조각이었다 — chain16이 repin 출력을 운영 로그로 옮긴다.
`tests/unit/test_n150_scripts_have_no_instance_literals.py`가 이름이 아니라 효과를 지킨다 —
PostgreSQL client 호출, PostgreSQL 서버 이미지, DSN 문자열, libpq 연결 키워드(`host=`·`port=`·
`PGHOST`…)가 없고, `docker exec`(`docker container exec`·`docker compose … exec` 포함)는 같은
스크립트가 API 조회 결과로만 대입한 변수에만 한다. compose 호출이 stderr를 흘리면 빨갛다.

- `adjudicate.sh`의 잔여물 다섯 줄은 그 컨테이너 **안에서** `docker exec -i <api> python -I -B -`로
  센다. 프로그램은 컨테이너 자신의 `KOR_TRAVEL_MAP_PG_DSN`(`+asyncpg`를 떼고)으로 붙어
  `READ ONLY` transaction에서 `SET LOCAL ROLE ktm_feature_schema_owner` 뒤 세고 `ROLLBACK`한다.
  `run_id`는 bind parameter다. 비밀은 호스트 argv를 건너지 않고, 도구는 아무것도 쓰지 못한다
  (통합 테스트가 같은 wrapper에 INSERT를 넣어 거부되는지 본다). 다섯째 줄은 fixture의 provider
  dataset(`admin-live-{run_id}-{kind}`)이다 — source 계보·refresh policy가 모두 그 아래에 달린다.
- D2 러너는 lock을 잡기 전에 fixture DSN이 API 컨테이너의 DSN과 같은 DB(host·port·DB)를
  가리키는지 대조한다. 아래 repin 유도는 매 주기의 관례이고, 이 대조가 그 불변식을 소비자에서 지킨다.
- `repin.sh` 3단계는 `/root/.d2-live.env`의 `E2E_ADMIN_FEATURE_FIXTURE_PG_DSN` 한 줄을 그
  컨테이너의 `KOR_TRAVEL_MAP_PG_DSN`으로 바꾼다(2026-09-28 실측으로 두 값은 사용자·host:port·DB·
  비밀번호가 같다). helper가 `docker inspect`를 직접 불러 값을 메모리에서만 다루고 출력하지 않는다.
  쓰기 전에 사용자 = `E2E_ADMIN_FEATURE_FIXTURE_CONFIRM_LOGIN_ROLE`, 경로 =
  `/$E2E_ADMIN_FEATURE_FIXTURE_CONFIRM_DATABASE`, scheme ∈ {`postgresql`, `postgresql+asyncpg`}
  (D2 러너 `validate_env`와 같다)이고 따옴표 없이 source할 수 있는 문자만 있는지 본다. 파일은 같은
  디렉터리의 0600 임시 파일에 쓰고, 소비자와 같은 `set -a; .`로 그 임시 파일을 읽은 **값**이
  API DSN과 같을 때만 rename한다(`:~`처럼 문자 검사는 지나도 tilde 확장으로 바뀌는 값을 막는다).
  rename 뒤에는 그 키가 정확히 한 줄로 바뀌었는지 센다.
  DB가 어느 instance로 옮겨 가든 다음 주기의 repin이 그 값을 따라간다.
- `repin.sh` 5단계는 `E2E_ADMIN_FEATURE_FIXTURE_CONFIRM_ALEMBIC_REVISION` 한 줄을 같은 API 컨테이너의
  `docker exec "$API" /usr/local/bin/ktm-application-schema head`(이미지가 설치된 migration graph만 읽어
  attest하는 head, DB·env 없음)로 바꾼다. 종전에는 migration이 늘 때마다 손으로 고쳤고, #1319(head
  `406_feature_write_gate`) 배포 뒤 옛 `404_…`가 남아 D2 fixture가 `Alembic revision confirmation
  mismatch`로 멈췄다(2026-10-14). **이 키를 손으로 고치는 것은 지원하지 않는다** — 매 repin이 다시 쓴다.
  출력 JSON의 schema·revision 문법(따옴표 없이 source해도 보존)과 줄이 정확히 하나인지 보고, 4단계와
  같은 0600 임시 파일 + source 값 대조 + rename으로 쓴다.
  4단계는 그 전에 API 이미지의 `org.opencontainers.image.revision` 라벨이 `MAP`과 같은지 본다 — 옛 컨테이너의
  DSN·head를 새 사이클에 쓰지 않는다.
- `chain16.sh`의 M01 ACL preflight는 여전히 `KOR_TRAVEL_MAP_PG_DSN`을 fixture DSN으로 덮는다.
  repin 뒤에는 같은 값이라 결과가 같다 — preflight가 D2가 쓸 바로 그 DSN을 본다는 것을 남긴다.

## Dagster service 키 — Manager 토폴로지에서 유도한다

`repin.sh` 3단계는 `E2E_C7_DAGSTER_WEB_SERVICE`·`E2E_C7_DAGSTER_DAEMON_SERVICE`(Map)와
`E2E_C7_PINVI_DAGSTER_SERVICE`를 손으로 적은 값이 아니라 Manager가 설치한 모델
(`ktdctl targets list --json`)에서 읽는다. 프로젝트 target은 이름이 아니라 그 API service를 자기
`runtime_services`로 가진 target이고, 그 `dagster.control_plane`에 따라

- `shared`(공유 Dagster plane, Manager ADR-54): 이름에 `dagster`가 든 runtime service가 정확히
  하나(code-server)여야 하고, 그 값을 쓴다. Map은 web·daemon 두 키가 같은 code-server를 가리킨다 —
  러너(`read_cap`)는 두 키로 Map 설정을 읽는다.
- `own`: 적힌 값이 그 target의 Dagster runtime service이고 서로 다른지 확인만 한다.

Map의 plane은 `E2E_C7_MAP_DAGSTER_CONTROL_PLANE`(`own`|`shared`, 없으면 덧붙인다)로도 적는다.
preflight(`c7_prod_runtime`)는 이 값이 `shared`일 때만 web·daemon 두 role의 service 공유를 허용하고,
없거나 `own`이면 서로 달라야 한다. 유도한 이름은 `^[a-z0-9][a-z0-9._-]*$`여야 쓰고(파일은 따옴표 없이
source된다), 토폴로지 JSON은 stdin으로 받는다.

PinVi가 공유 plane으로 옮기며 `pinvi-dagster`가 사라져(같은 image의 `pinvi-dagster-code-server`)
preflight가 없는 service에서 멈춘 것이 계기다. Map flip 때도 Manager 모델이 바뀌면 다음 repin이
따라간다. **이 키들을 손으로 고치는 것은 지원하지 않는다** — 매 repin이 다시 쓴다.

### Map flip 때 손으로 바꿀 것 (공개 Dagster URL)

공개 URL과 그 sha256은 caller가 **선언하는** attestation이라 유도하지 않는다. Map이 공유 plane으로
옮기는 창에서 `/root/.d2-live.env`를 다음처럼 바꾼다(`<dagster-host>`는 공용 Dagster gateway의 공개 host.
API의 공개 `KOR_TRAVEL_MAP_API_DAGSTER_GRAPHQL_URL`
과 같은 값이어야 C7의 대조가 맞는다).

```
E2E_DAGSTER_URL=https://<dagster-host>/graphql
E2E_C7_EXPECTED_DAGSTER_ORIGIN_SHA256=ac0c1ae66267459f12d740e06ca3aa3a1e964daf91fac3df01fb93b193ba6dfd
E2E_DAGSTER_BASIC_AUTH_FILE=/root/.d2-dagster-basic-auth
```

C7 기준 5(`ops-c7-update-request-write`, 2026-10-02 복원)는 Dagster GraphQL에 **읽기 전용**
POST를 보낸다 — queue worker job 정의와 queue sensor 상태, request 하나가 낳은 worker run의
identity·terminal status만 읽고 mutation은 없다. 공유 plane의 공개 gateway는 Basic Auth 뒤이므로
`E2E_DAGSTER_BASIC_AUTH_FILE`이 다시 필요하다. 파일은 root 소유, `0600`(group·other 권한 없음),
symlink 아님, 내용은 `user:password` 한 줄이다. 러너는 env 단계에서 모양을 검사하고, executor에는
read-only bind(`/run/secrets/c7-dagster-basic-auth`)로만 건넨다 — env·로그·evidence에 값이 없다.
C7 Dagster client는 그 파일이 있을 때만 `Authorization: Basic`을 보낸다(Origin·Sec-Fetch-Site 없는
POST — gateway가 받는 모양). 인증 없는 Map 전용 공개 URL이면 키를 두지 않는다.

같은 spec이 요구하는 키 둘도 `/root/.d2-live.env`에 손으로 둔다(repin은 쓰지 않는다):

```
E2E_C7_UPDATE_REQUEST_WRITE=1
E2E_C7_UPDATE_REQUEST_OPERATION=feature_place_transport_airports_job
```

첫째는 실제 prod 쓰기에 대한 명시 opt-in이고(번들 공항 place feature의 idempotent upsert,
upstream 호출 0), 둘째는 러너의 allowlist와 정확히 같아야 한다.

## 설치

운영자가 root로 `/root`에 복사한다. 스크립트는 서로를 `/root/<이름>`으로 부른다.

```sh
# 저장소 체크아웃에서 (예: /home/digitie/ktm-c7-src, 원하는 main 리비전)
sudo install -o root -g root -m 0700 scripts/n150/chain17.sh scripts/n150/chain16.sh \
  scripts/n150/repin.sh scripts/n150/run-d2.sh scripts/n150/adjudicate.sh /root/
```

호스트 사본을 손으로 고치지 않는다. 고칠 것이 있으면 저장소에서 고치고 다시 복사한다.

## 무엇이 Manager 쪽인가

- `chain17.sh`는 회전과 rebuild를 **Manager의 sanctioned launcher**로 한다 —
  `/opt/kor-travel-docker-manager/scripts/rotate-pinned-pair`와 `run-pinned-rebuild-once`.
  Map 스크립트가 Manager 상태를 직접 쓰지 않는다.
- pair 계약 preflight(M05 `m05_isolated_e2e.py --rotation-preflight`)는 회전 전의
  **hard gate**다. 거부되면 아무것도 바꾸지 않고 멈춘다.
- 핀 원장은 `ktdctl pin show`로만 읽는다. Manager의 내부 파일(v6 pinned runtime
  manifest, v8 rebuild journal, 앞으로의 `deploy-status.json`)은 읽지 않는다.
- `chain17.sh` B 단계의 "이미 회전됨 — 건너뛴다"는 원장 map·pinvi **둘 다** 인자와 같을 때뿐이다
  (같은 pair 회전은 registry가 거부한다). **같은 Map·새 PinVi**(`PINVI_OVERRIDE`)는 회전한다 — registry가
  허용하고, map만 보고 건너뛰면 옛 PinVi로 재구축·스모크가 돈다(2026-10-13 t1013e). 회전 뒤 검증도 pair다.
  원장을 못 읽어 빈 값이면 "다른 pair"로 보지 않고 회전 시도 없이 그 사유로 멈춘다.
  `tests/lint/test_chain17_rotates_when_only_pinvi_changes.py`가 가짜 `ktdctl`·`rotate-pinned-pair` 위에서
  B 단계 본문을 실행해 효과를 고정한다.

## ADR-102로 사라진 것

D1·D2는 핀된 SHA의 평범한 `git archive` 체크아웃에서 돌고, 그 기능 단언이 게이트다.
다음은 더 만들지도 읽지도 않는다.

- `gen_attest.py`와 host attestation(`/etc/kor-travel-map/c7-prod-live-e2e-attestation.json`)
- `/etc/kor-travel-map/c7-pinned-runtime-{generation-v6,rebuild-v8}-*.json` 사본
- root 소유 러너 스냅샷 `/usr/local/lib/kor-travel-map/{c7-runner,admin-feature-live-acceptance}/<sha>/`
  (`source-manifest.json` 포함)
- `.d2-live.env`의 `E2E_C7_PINNED_RUNTIME_MANIFEST`·`E2E_C7_REBUILD_JOURNAL` (`repin.sh`가 지운다)

호스트에 남은 위 파일은 운영자가 정리한다. 러너는 그것이 있든 없든 보지 않는다.

## BLOCKED 정리

`adjudicate.sh`는 D1·D2와 같은 체크아웃의 상태 helper로 **v4** BLOCKED만 정리한다. 옛 v3
BLOCKED가 남아 있으면 이유와 함께 멈춘다 — runbook `admin-feature-live-acceptance.md` §6대로
그것을 만든 커밋의 도구로 정리한다. chain16은 판정 뒤에도 BLOCKED가 남으면 D2 전에 멈춘다.

## Dagster freeze

`dagster-freeze.py`는 운영 창(회전·R4·공용 PG 재생성) 동안 Map의 자동 writer를 멈추는 도구다. 표준
라이브러리만 쓰고 host `python3`로 돈다. 대상은 **Map code location 하나**(`kortravelmap.dagster.definitions`)이고
PinVi·concierge location은 읽지도 바꾸지도 않는다. run 조회도 Map repository tag로 좁힌다. Map PG에 쓰지 않는
[ADR-137](../../docs/adr/137-map-retires-weather-relay.md) 전환 시 기존 날씨 일정은 별도로 먼저 정지하고 실행을 비운다.
Valkey 상태 적재 schedule(`transport_state_*`, ADR-114)은 기본으로 멈추지 않고 그 run도 기다리지
않는다 — 멈추면 창 동안과 창 뒤 다음 cron까지(하루 한 번 도는 것은 최대 약 24시간) PinVi가 보는 교통 상태가
낡는다(Dagster는 놓친 tick을 따라잡지 않는다). 접두어가 그 job만 가리키고 그 job에 Map PG 쓰기 길(resource·operation
tag·settings DSN)이 없다는 것은 `packages/kor-travel-map-dagster/tests/test_freeze_skips_state_jobs.py`가 정의와
소스로 대조한다. 읽기는 하나 있다 — Map run은 모두 run 프로세스가 정의를 import할 때
`ops.dagster_schedule_overrides`를 읽고 운영 compose가 그것을 필수로 두어, Map PG에 닿지 못하면 상태 run도
시작하지 못한다.

그래서 기본 `FREEZE_OK`는 "Map location 정지"가 아니라 "Map PG writer 정지"다. 상태 run은 계속 뜨고 돈다(마지막
`after:` 줄의 `state_runs=N(기다리지 않음)`). `--include-state`는 그 schedule도 멈추고 그 run도 기다린다 — 아래 두
경우에 쓴다.

- **code-server를 다시 띄우는 회전**: n150은 `DefaultRunLauncher`라 run worker가 code-server의 자식이다
  (`docker/dagster-entrypoint.sh`). 회전이 돌던 상태 run을 끊으면 그 run의 Valkey 적재 잠금이 TTL(run 상한 + 660초 —
  `forecast_short` 약 71분, `daily_summaries` 약 56분)까지 남아 그동안 뒤 run이 "잠금 — 건너뜀"으로 성공 처리되고
  상태가 낡는다. 상태 schedule은 시간당 십수 번 돌아 회전 시점에 run이 떠 있기 쉽다. 상태 run 상한이 길어
  (`forecast_short` 3,600초) 대기가 길어질 수 있다 — `--wait-timeout`을 본다.
- **공용 PG 재생성 창**: PG가 없는 동안 상태 run은 시작하지 못하고(위 import 읽기) 실패한다.

| 명령 | 하는 일 |
| --- | --- |
| `status [--snapshot F]` | 읽기 전용 — instigator 상태(Valkey 상태 schedule 표시), 코드 기본값과 다른 상태(`override` 줄 = drift), 끝나지 않은 Map run(상태 run 포함), 스냅샷과의 차이 |
| `freeze --snapshot F [--resume] [--dry-run] [--include-state]` | 스냅샷(0600, fsync 뒤 rename) → launcher(schedule·non-run-status sensor, `--include-state`가 없으면 Valkey 상태 schedule 제외) 정지 → Map run 0(`--include-state`가 없으면 상태 적재 run 제외) 대기 → run-status sensor가 따라잡았는지(사유 없는 SKIPPED tick을 서로 다른 두 시각에) 확인하고 run 재확인 → run-status sensor 정지 → `FREEZE_OK` |
| `unfreeze --snapshot F [--dry-run] [--accept-missing] [--location-wait S]` | 스냅샷이 RUNNING으로 적은 것만 되살린다(run-status sensor 먼저). **지금(회전 뒤) 코드 기본값이 RUNNING이면 `reset`**(저장 행 삭제 → 코드 기본값), 코드 기본값이 STOPPED인데 스냅샷이 RUNNING으로 적은 것만 `start`하고 `override` 줄로 알린다(아래 §코드 기본값이 정본). STOPPED였던 것(MOIS continuation 등)은 그대로. location이 다시 로드되기 전(`RepositoryNotFoundError`)이면 `--location-wait`초(기본 300)까지 기다린다. 스냅샷 없음·48시간(`--max-age-hours`)보다 오래됨은 거부 → `UNFREEZE_OK`, 스냅샷은 `F.restored-<UTC>`로 옮긴다 |

- `F`는 절대 경로만 받고, 재부팅에 살아남는 곳(운영 계정 홈)에 둔다 — `/tmp`에서 사라지면 부분 freeze 뒤의 새 스냅샷이
  이미 멈춘 것을 STOPPED로 적어 영구히 꺼 둘 수 있다. 파일이 이미 있으면 `--resume`일 때만(24시간 안, `--max-age-hours`) 이어 한다.
  이 파일 검사는 webserver에 묻기 전에 한다 — `--resume` 없이 이미 있는 파일을 주면 webserver 상태와 상관없이 3이다.
  스냅샷이 RUNNING으로 적지 않은 instigator가 지금 RUNNING이면 거부한다(그것을 멈추면 되살리지 못한다). 스냅샷이
  RUNNING으로 적은 것이 다시 켜졌으면 거부하지 않고 `note:` 줄에 이름을 남기며 다시 멈춘다 — 창 안에서 누가 켰는지는
  `status`로 본다(기본 freeze의 `FREEZE_OK` 뒤 RUNNING은 Valkey 상태 schedule뿐이어야 하고, `--include-state`면 없어야
  한다).
  새로 쓸 때 RUNNING launcher가 하나도 없으면 "이미 얼어 있다"로 거부한다.
- run-status sensor는 맨 마지막에 멈춘다. 먼저 멈추면 끝난 run의 operation 상태가 DB에 반영되지 않는다.
  `feature_operation_success_sensor`는 completion job run을 **내므로** 그 run도 기다린다. 따라잡음은 **사유 없는**
  SKIPPED tick이다 — `feature_update_request_failure_sensor`는 실패 사건 하나를 처리할 때마다 `SkipReason`을 돌려주어
  그 tick도 SKIPPED지만 사유가 있다(Dagster run-status sensor는 사건에 값을 돌려주면 그것을 내고 tick을 끝낸다).
  launcher 정지 실패·대기 초과(`--wait-timeout`, 기본 3600초)·따라잡지 못한 sensor는 run-status sensor를 켜 둔 채
  1로 끝난다.
- 종료 코드: 0 성공·dry-run, 1 불완전(실패·대기 초과·`missing`), 2 입력·연결 오류(location 미로드 포함), 3 스냅샷
  안전 검사 거부.
- 환경 변수: `KTM_DAGSTER_FREEZE_GRAPHQL_URL`(기본 n150 공용 webserver loopback),
  `KTM_DAGSTER_FREEZE_BASIC_AUTH_FILE`(공개 gateway를 쓸 때만, `user:password` 한 줄 — https 또는 loopback 주소일
  때만 보내고 redirect는 따라가지 않는다), `KTM_DAGSTER_FREEZE_LOCATION`·`KTM_DAGSTER_FREEZE_REPOSITORY`.
  주소·인증은 출력하지 않는다.
- 도구는 run을 끊지 않는다(cache-target writer drain은 grace 뒤 `SAFE_TERMINATE`하는 다른 도구다 —
  `docs/architecture/cache-target-writer-drain.md`). 다만 `--include-state` 없는 freeze 뒤의 code-server 회전은 돌던
  상태 run을 끊는다(위). 관리자 화면의 "지금 실행"·offline upload·schedule 켜기와 이미 요청된 backfill은 막지 못한다.
- 설치: 옛 `~/freeze.py`처럼 운영 계정 홈에 둔다(webserver가 loopback이라 root가 필요 없다).
  `install -m 0755 scripts/n150/dagster-freeze.py ~/dagster-freeze.py`. 옛 `~/freeze.py stop|start`를 부르는
  호스트 회전 스크립트는 `dagster-freeze.py freeze --include-state --snapshot <회전 전용 절대 경로>`와 같은 파일의
  `unfreeze`로 바꾼다 — 옛 도구는 두 instigator만 멈추고, `--include-state`가 없으면 회전이 돌던 상태 run을 끊는다.
  새 freeze는 실패하면 launcher를 멈춘 채(run-status sensor는 켠 채) 끝나도록(이어 하기 전제) 설계돼 있으므로
  스크립트는 종료 코드로 갈라야 한다. freeze 쪽:
  - `0`: 회전하고, 끝에 같은 파일로 `unfreeze`한다.
  - `3`(거부): 아무것도 바꾸지 않았다(스냅샷 파일이 이미 있거나 location이 이미 얼어 있다). 회전하지 않고 멈추며
    `unfreeze`를 부르지 않는다 — 남의 스냅샷(운영 창)을 되살릴 수 있다. 앞선 회전의 `unfreeze`가 실패해 남긴 파일도
    여기에 걸린다(아래).
  - `1`·`2`: 회전하지 않고 멈춘다. **호출 전에 없던** 회전 전용 파일이 생겼으면 일부를 멈춘 채다 —
    `unfreeze --snapshot <같은 파일>`로 되돌리거나(부분 freeze도 스냅샷대로 되살린다) 원인을 본 뒤 `freeze --resume`.
    도구도 이번 호출이 파일을 썼거나 `--resume`으로 이어 받았을 때만 `rollback:` 두 줄로 같은 것을 찍는다. 파일이
    없으면 아무것도 바꾸지 않았다. 호출 전에 있던 파일은 `--resume` 없이는 늘 3이므로 1·2에 남의 파일이 걸리지 않는다.

  회전 끝 `unfreeze` 쪽(회전 직후가 가장 실패하기 쉽다). 0이 아니면 Map location이 (일부) 얼어 있으므로 스크립트는
  **조용히 끝내지 않고 알린다** — 도구도 1·2에 `retry:` 줄을 찍는다.
  - `0`: 끝.
  - `2`: 대개 location이 아직 다시 로드되지 않았다(`RepositoryNotFoundError`, HTTP 200이라 전송 재시도에 걸리지
    않는다). 도구가 `--location-wait`초(기본 300)까지 기다린 뒤에도 그렇다 — location 로드를 확인하고 같은
    `unfreeze`를 다시 돌린다.
  - `1`: 회전이 instigator 이름을 지웠거나 바꿨다(`missing`) 또는 되살리기 실패·불일치. 나머지는 되살렸지만 스냅샷이
    남는다. 사람이 확인한 뒤 `--accept-missing`으로 마치거나 원인을 고쳐 다시 돌린다.
  - `3`: 스냅샷이 48시간보다 오래됐다 — 사람이 확인한 뒤 `--max-age-hours`를 늘린다.
  - 스냅샷이 남은 동안 다음 회전의 freeze는 그 파일로 거부(3)한다. 그대로 두면 Map launcher·run-status sensor가
    멈춘 채 남고, 48시간이 지나면 `unfreeze`도 `--max-age-hours` 없이는 거부한다.
- 운영 창(R4 등) **안의** 회전도 같은 규칙(회전 전용 파일 + `--include-state`)으로 부른다. 창 freeze가 이미 멈춘
  것은 회전 스냅샷에 STOPPED로 적히고, 회전 freeze는 상태 schedule만 멈추고 그 run을 기다린다. 회전 끝 `unfreeze`는
  상태 schedule만 되살리고 창은 얼어 있는 채 남는다. `--include-state` 없이 부르면 얼어 있는 location은 새 스냅샷을
  거부(3)한다 — 얼어 있는 상태를 스냅샷하면 그 파일의 `unfreeze`가 아무것도 되살리지 못하므로 의도된 거부다. 그때는
  회전의 freeze·unfreeze 단계를 빼고 회전할 수 있지만 돌던 상태 run이 끊긴다. `--include-state`로도 3이면 창 freeze가
  상태 schedule까지 멈춘 것이다(#1541 판) — 끊길 상태 run이 없으니 회전의 freeze·unfreeze 단계를 빼고 회전한다. 창
  스냅샷 파일을 회전에 넘기면 회전 끝의 `unfreeze`가 창 도중에 전부 되살린다 — 넘기지 않는다.
### 코드 기본값이 정본 — 회전은 `reset`으로 되돌린다 (2026-12-04)

- Map schedule의 기본 상태는 `packages/kor-travel-map-dagster/src/kortravelmap/dagster/schedule_defaults.py`의
  `RUNNING_BY_DEFAULT_SCHEDULES` 한 곳이 정한다. prod에서 의도해서 돌리는 schedule 48개(2026-12-04 읽기 전용 감사로
  확인)와 consistency/dedup refresh가 기본 RUNNING이고, 나머지(첫 적재 확인 전인 도시공원·농촌체험마을·고캠핑·
  두루누비·위키백과·사진 갤러리, 새 schedule)는 기본 STOPPED다. sensor 기본값은 각 정의가 갖는다.
- **저장된 instigator 행은 drift다.** Dagster의 `start`/`stop`은 코드 기본값을 덮는 행을 남기고 배포를 넘어 살아남는다.
  계속 돌려야 하는 것은 그 행이 아니라 `RUNNING_BY_DEFAULT_SCHEDULES`에 이름을 넣어(PR) 정한다. 일부러 둔 예외
  (예: MOIS 캠페인 동안 켠 `feature_place_mois_licenses_continuation_sensor`)만 행으로 남긴다. `status`의 `override`
  줄이 그 목록이다 — 예외가 아니면 코드로 옮기거나 `reset`한다.
- **회전 freeze의 되돌리기는 `reset`이다.** `unfreeze`는 지금 코드 기본값이 RUNNING인 것을 `reset`하고(저장 행이 남지
  않는다), 코드 기본값이 STOPPED인데 스냅샷이 RUNNING으로 적은 것만 `start`한다(예외 보존, `override` 줄). 기본값은
  스냅샷이 아니라 **회전 뒤 지금 정의**에서 읽는다 — 회전이 기본값을 바꾼 정의를 실었으면 그 값으로 수렴한다.
  예외 하나: 스냅샷 때 저장 행 없이(코드 기본값 덕에) RUNNING이던 것을 회전이 기본 STOPPED로 내렸으면 되살리지 않고
  `reset`한다 — 코드가 내린 결정이고, `start`하면 저장된 RUNNING 행이 새 기본값을 영구히 덮는다. 저장 행이 있던
  RUNNING(운영자가 `start`한 것)은 그대로 `start` + `override`.
- 호스트 회전 스크립트(`/root/rot*.sh` 등)는 옛 `~/freeze1122d.py stop|start`·`~/freeze_all.py`(복원이 `start`라
  저장된 RUNNING 행을 다시 만든다) 대신 이 도구를 부른다. 바꾸는 시점은 이 변경의 배포 전후 어느 쪽이어도 된다 —
  새 `unfreeze`는 **지금 코드 기본값이 RUNNING일 때만** `reset`하고 아니면 `start`하므로, 배포 전(기본 STOPPED
  정의)에 쓰면 48개를 `start`로 되살리고(저장된 RUNNING 행 + `override` 줄) 배포 뒤 첫 회전의 `unfreeze`가 그것을
  `reset`으로 거둔다. 48개를 끄는 것은 배포 전에 **손으로** `reset`(Dagster UI·GraphQL)하는 경우뿐이다 — 하지 않는다.
- **#1631 당시 되돌리기 기록(ADR-137 전환에는 적용하지 않는다).** 이 변경 배포 뒤 첫 새 `unfreeze`가 48개의 저장 행을 지운다(코드 기본값으로 돈다).
  그 뒤 Map code-server를 이 변경 이전(#1631 이전) image로 되돌리면 48개가 **모두 STOPPED**가 된다 — PinVi가 읽는
  Valkey 날씨·교통 상태 schedule 13개(`weather_state_*`·`transport_state_*`)를 포함한다. 되돌리기 전에 둘 중 하나를
  한다: (a) 되돌린 뒤 48개를 `start`한다(저장된 RUNNING 행 — 다음 정방향 배포 뒤 회전이 `reset`으로 거둔다), 또는
  (b) 되돌리기 자체를 `freeze --include-state --snapshot F` → 회전(옛 image) → 옛 정의 아래 `unfreeze --snapshot F`로
  한다(옛 기본값이 STOPPED라 새 `unfreeze`가 스냅샷의 RUNNING을 `start`한다). 되돌린 뒤 `status`로 13개 상태
  schedule이 RUNNING인지 먼저 본다.
- **기본값을 RUNNING으로 올리는 규칙: 배포 먼저, 승격은 다음 배포.** 저장 행이 없는 schedule을
  `RUNNING_BY_DEFAULT_SCHEDULES`에 넣는 PR은 그 schedule의 정의(job·asset·키)를 처음 싣는 배포와 **같은 배포에 섞지
  않는다.** 저장 행이 없으면 기본 RUNNING 정의는 code-server가 다시 로드되는 순간 바로 돈다 — 회전 중 writer drain·
  freeze가 걸려 있는 동안에도 daemon이 tick을 낸다(freeze가 멈춘 저장 행이 없고, 스냅샷에 RUNNING으로 없으니
  `unfreeze`도 손대지 않는다). 순서: (1) 기본 STOPPED로 배포 → (2) 첫 적재를 손으로 확인하고 `start`한다(저장된 RUNNING
  행 — `override` 줄) → (3) 다음 배포에서 목록에 넣는다. 그 회전의 freeze가 (2)의 행을 STOPPED로 멈춰 창 동안 붙잡고,
  `unfreeze`가 (지금 기본 RUNNING이므로) `reset`해 저장 행 없이 코드 기본값으로 수렴한다.
- **비운영 스택 gate**: `KOR_TRAVEL_MAP_DAGSTER_DEFAULT_SCHEDULES=stopped`이면 모든 schedule의 코드 기본값이 STOPPED다
  (`code`·빈 값 = 목록대로, 그 밖의 값은 로드 실패). `scripts/run-admin-stack.sh`는 이것을 기본 `stopped`로 둔다 — 새 dev
  인스턴스(저장 행 없음)의 daemon이 49개를 바로 돌려 공유 data.go.kr·TourAPI 키 할당량을 태우지 않게. dev에서 prod처럼
  돌리려면 root env에 `KOR_TRAVEL_MAP_DAGSTER_DEFAULT_SCHEDULES=code`. **prod code-server(Manager compose)에는 두지
  않는다** — 두면 회전 `unfreeze`가 48개를 `start`(override)로만 되살린다. 저장소 `docker-compose*.yml` standalone 스택은
  넘기지 않으므로(목록대로 돈다) 키를 공유하는 standalone·격리 live 환경은 그 env에 직접 `stopped`를 둔다.

  ```bash
  SNAP="$HOME/dagster-freeze-rot${N}.json"           # 회전 전용 절대 경로, 홈(재부팅에 살아남는 곳)
  python3 ~/dagster-freeze.py freeze --include-state --snapshot "$SNAP"
  rc=$?
  if [ "$rc" -ne 0 ]; then echo "freeze rc=$rc — 회전하지 않는다(위 종료 코드 규칙)"; exit "$rc"; fi
  # ... 회전(code-server 재생성 등) ...
  python3 ~/dagster-freeze.py unfreeze --snapshot "$SNAP" || echo "UNFREEZE rc=$? — Map location이 (일부) 얼어 있다" >&2
  python3 ~/dagster-freeze.py status | grep -E '^overrides|^  override '   # 남은 drift 확인
  ```

- `tests/unit/test_n150_dagster_freeze.py`가 가짜 GraphQL webserver(n150 Map location의 실제 구성 61개 + PinVi
  location) 위에서 효과를 고정한다.

## Valkey 상태 감사

`sudo -n bash scripts/n150/valkey-state-audit.sh` — ADR-114 상태 저장소(Map Valkey)를 **읽기만** 한다(`INFO memory`와
`EVAL_RO` 하나 — 스크립트 안은 `SCAN`·`GET`·`TTL`뿐, `KEYS`·쓰기 없음). Valkey 컨테이너는 Map API와 같은 방법으로
Manager compose project에서 찾는다(root `.env`를 읽으므로 root로 돈다). 비밀번호는 컨테이너 env를 valkey-cli가 스스로
읽어 호스트 argv를 건너지 않는다.

- 출력: `memory used=… max=… ratio=… policy=…`, 데이터셋마다 `dataset ktm:state:v{N}:{ds} keys=… orphans=…`.
- **고아** = `current`도 `previous`도 아닌 세대의 키인데 만료가 없는 것. 정상 경로에서는 생기지 않는다(설계 문서
  [weather-transport-valkey-state.md](../../docs/architecture/weather-transport-valkey-state.md) D3 4·6). 그 데이터셋의 다음
  적재 run이 잠금을 잡으며 grace TTL로 거둔다 — 적재가 멈췄거나 퇴역한 데이터셋은 D3 7의 일회 정리가 필요하다.
- 종료 코드: 0 정상, 1 주의(고아 > 0, 상태 데이터셋 0개, 또는 메모리 비율 ≥ `VALKEY_MEMORY_WARN_RATIO`, 기본 0.5),
  2 측정 실패(오류 응답, 줄 수가 3의 배수가 아니거나 숫자 자리에 숫자가 아닌 응답 — 산술 전에 거른다).
- 상시 감시는 Manager plane watchdog 규칙 `map_valkey_state`(Manager #679)가 같은 판정(같은 Lua)으로 한다 — 판정을 바꾸면 둘 다 바꾼다.
  `tests/integration/test_valkey_state_audit.py`가 Lua를 실제 Valkey에 돌려 판정과 읽기 전용을 지킨다.
- 2026-12-04 첫 실측(PR 머지 전 사본): 메모리 88 MB / 1 GB(0.082), `transport.fuel_stations` 고아 16(8세대 × `items`·`ids`),
  나머지 12개 데이터셋 0.
