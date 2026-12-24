# Common Dagster 적용과 장애 복구

Map은 공통 Python `RecoveryPolicy`와 `bounded_request`, 공통 UI 로그인·메뉴·Dagster 대시보드를 사용한다. 공통 [구현 가이드](https://github.com/digitie/kor-travel-common/blob/aa232ad5f255233184de80eceaab2e9b6ccb00c9/docs/runbooks/dagster-adoption.md)가 Python 계약의 정본이다. 앱의 DB·인증·쓰기 정합성은 Map이 소유한다.

- GraphQL 조회는 plain 응답 4 MiB와 전체 10초 상한을 갖고 압축 응답을 읽기 전에 거부한다. 요청별 HTTP client를 종료 시 폐기하므로 실패·취소된 연결을 다른 요청에 재사용하지 않는다. client 정리는 별도의 50 ms 예산이다.
- 최근 30개와 별도의 활성 실행 최대 1,000개를 조회한다. 두 조회 모두 `DagsterUrls.runs_filter()`가 Map code location 태그를 주입한다. 활성 상한 도달·잘못된 응답은 정상 0건으로 바꾸지 않고 오류 상태로 표시한다. 같은 run의 terminal 상태가 활성 샘플보다 우선한다.
- UI는 마지막 정상 스냅샷을 유지하면서 현재 갱신 실패를 표시한다. 알려진 `dagster/max_runtime`에만 정체 의심 기준을 적용한다. 비밀·tick의 오류 원문은 공통 패널로 넘기지 않는다.
- asset executor의 step 동시성은 1이며 Dagster DB engine은 연결 1개·추가 연결 0개다. SQL 실행 10분·lock 대기 30초 상한을 둔다. 따라서 연결을 쥔 채(session-level advisory lock 등) 같은 client로 새 session을 열면 30초 뒤 `QueuePool limit of size 1 overflow 0`으로 죽는다. lock 본문은 lock 연결에 묶은 session으로 순차 실행한다(`provider_run_lock`, `make_connection_session_factory` — 2026-10-12 prod run `bfd18ef5`). 운영 shared daemon의 전역 정책은 Manager 소유이며 이 저장소가 임의로 변경하지 않는다.
- snapshot 8종은 원천 레코드와 변환 bundle을 100개씩 소비한다. 기존 `load_feature_bundle_batches`의 단일 transaction·최종 봉인·curation reconciliation을 유지한다. 실패하면 봉인과 sync 성공을 남기지 않는다. 특수 가격·삭제·중복 합성 계약은 기존 처리 경로를 유지한다.

## 실패와 중단 복구

쓰기 job은 `dagster/max_runtime`(기본 6시간, 기존 job별 상한 우선)을 갖고 자동 run 복제 재시도는 0이다. 이미 생성한 operation/snapshot identity를 새 run으로 복제하지 않는다. 운영 run monitoring이 시간 초과·worker 장애를 terminal 상태로 바꾼 뒤, 기존 canonical update request의 세대·lease·idempotency와 schedule command recovery 절차로 재시도한다. 저장소 조회 실패 시 새로운 쓰기를 발사하지 않는 fail-closed 동작을 유지한다.

파이프라인 화면에서 오류 run과 canonical 요청 상태를 함께 확인한다. 결과 불명 schedule command는 운영자가 원격 결과를 확인하고 기존 claim 해제 경로로 복구한다. 새 UUID를 임의로 만들거나 journal·DB 상태를 직접 덮어쓰지 않는다. 배포 재구축은 [인계 절차](../handoff/2026-10-05-shared-dagster-handoff.md)의 사전 점검·paired rotation·guarded rebuild·D1/D2 검증을 따른다.

## 고정 의존성과 검증 경계

Python API `[http]`와 Dagster `[dagster]`는 Common `aa232ad5f255233184de80eceaab2e9b6ccb00c9`에 고정한다. UI dev.9와 tokens 산출물은 [출처 기록](../third-party-common.md)의 동일 bytes를 사용한다. 메모리 개선은 유한 배치·응답·연결·동시성 구조에 대한 계약이다. 전체 운영 RSS 감소 수치는 실제 측정 전에는 주장하지 않는다. 후보 리뷰·재구축·live 결과는 [검증 기록](../reviews/common-dagster-2026-10-05/README.md)에 별도로 기록한다.

## code-server 자식의 경량 건강 점검

standalone Compose는 `python -I -m kortravelcommon.dagster_health <port>`로 proxy SERVING과 실제 자식의 정상 repository 응답을 함께 확인한다. 전체 Dagster import 없이 설치된 생성 protobuf를 사용하고 RPC 각각 4초·수신 4MiB·health timeout 15초 상한을 둔다. 빈 응답·load error·잘못된 metadata는 실패다. 표준 module/file/package profile과 정상 default repository `__repository__`를 지원하며 stateful/custom metadata는 명시적인 확장 전까지 실패로 판정한다. 지원 profile은 위 고정 Common 가이드 §10이 정본이다. 이 CLI는 건강 판정만 수행하며 프로세스를 종료하거나 재시작하지 않는다. 재시작·orphan run 회수·공유 daemon 정책은 배포 소유자의 절차를 따른다.

## 최신 tick 요약의 저장소 작업 상한

`ticks(limit: 3, statuses: [STARTED, SKIPPED, SUCCESS, FAILURE])`로 Dagster 1.13.24의 전체 이력 batch rank 조회를 피한다. 네 상태를 모두 선택하여 실패 tick을 숨기지 않고 instigation별 최신 최대 3건을 표시한다. 운영 Map의 sensor tick storage statement timeout을 재현하고 같은 query의 정상 응답을 확인했다. Dagster upgrade 때 schema enum과 resolver 경로를 재검증하며 HTTP deadline·응답 cap은 계속 적용한다. 실제 재구축과 브라우저 검증은 해당 [검증 기록](../reviews/common-dagster-2026-10-05/README.md)을 따른다.

## 공용 daemon의 workspace 갱신 주기

Common #44의 `KOR_TRAVEL_DAGSTER_WORKSPACE_RELOAD_SECONDS`(`60`|`180`)는 `kor-travel-dagster-daemon run`(`kortravelcommon.daemon_pool`)에만 적용된다(위 가이드 §20). Map code-server·API는 이 모듈을 쓰지 않고, standalone Compose의 `dagster-daemon`은 일반 `dagster-daemon run -w`라 대상이 아니다. 운영 공용 daemon의 env는 Manager가 소유하므로 이 저장소는 값을 넣지 않는다(미설정이면 SDK 원 동작). `180`을 켜면 Map code location 교체의 자동 반영이 최대 약 120초 늦어질 수 있다. 배포 직후 즉시 반영이 필요하면 기존처럼 location reload를 한다.

## 갱신 정책이 꺼진 자료

정책이 꺼지면 갱신 요청과 주변 장소 갱신이 건너뛰어지고, 관리 화면에서 일정을 시작하거나 "지금 실행"할 수 없으며, geo
릴리스 계획에서 빠진다. 장소는 그대로 남는다.

**Dagster에서 시작한 실행도 시작에서 멈춘다.** 직접 실행, 재실행, backfill, 켜진 채 저장된 일정은 모두 적재 전에
정책을 본다. 꺼져 있으면 run이 "갱신 정책이 꺼져 건너뜀" 기록을 남기고 재시도 없이 CANCELED로 끝난다. 실패가 아니므로
경보를 보내지 않는다. 여러 자료를 한꺼번에 싣는 asset은 모두 꺼졌을 때만 멈춘다. asset을 여럿 고르거나 하나도 고르지
않은(전체) 실행은 그중 한 asset만 막혀도 전체가 멈춘다. 기록에 나온 자료를 빼고 다시 실행한다.

**다시 수집하려면** 관리 화면의 데이터셋 정책에서 자료를 켠 뒤 일정을 시작한다.

## 숲·산 자료 종료(487)

숲·산 자료는 kor-travel-forest가 싣는다([ADR-139](../adr/139-map-retires-forest-data.md)). 국립공원 문화자원은 계속 Map이 싣는다.

적용 순서는 다음과 같다.

1. 서버의 `dagster-freeze.py`를 배포할 판으로 바꾼다. 옛 판으로 찍은 스냅샷에는 cron이 없어, cron이 바뀐 일정이 되살릴 때 한꺼번에 돈다.
2. 저장된 수집 주기를 본다. **저장된 주기는 코드의 새 기본값을 이긴다.** 아래에 행이 있으면 계속 쓸지, 지우고 새 기본값을 쓸지 정한다.

   ```sql
   SELECT schedule_name, cron_schedule FROM ops.dagster_schedule_overrides ORDER BY schedule_name;
   ```

3. 코드에서 없어지는 숲·산 일정 15개가 모두 멈춰 있는지 보고, 켜진 것은 멈춘다. **모두 멈춘 것을 확인한 뒤에 `freeze`한다.** 산사태 예보(`feature_notice_krforest_landslide_forecast_issues_six_daily_schedule`)는 코드 기본값이 켜짐이다. 켜 둔 채 `freeze`하면 교체 뒤 `unfreeze`가 사라진 일정으로 보고 실패한다. `--accept-missing`은 이름을 가리지 않으므로 쓰지 않는다.
4. 숲·산 장소와 원천 기록을 지운다. 일정을 멈추기 전에 지우면 다음 수집이 다시 채운다.
5. 남은 숲·산 자료와 끝나지 않은 숲·산 작업이 없는지 본다. 하나라도 있으면 487이 멈추고 486까지 되돌아간다. 두 조회 모두 행이
   없어야 한다. 앱을 멈춘 뒤에도 한 번 더 본다. 487이 보는 조건은 이것 말고도 있으니, 막히면 오류 문구를 본다.

   ```sql
   SELECT dataset.dataset_key, count(entity.*) AS source_rows
     FROM provider_sync.provider_datasets AS dataset
     LEFT JOIN provider_sync.source_entities AS entity USING (provider_dataset_id)
    WHERE dataset.provider IN ('python-krforest-api', 'python-krmount-api', 'python-knps-api')
      AND dataset.dataset_key <> 'knps_cultural_resources'
    GROUP BY 1 HAVING count(entity.*) > 0;
   ```

   ```sql
   SELECT dataset.dataset_key, job.status, count(*)
     FROM ops.import_jobs AS job
     JOIN (SELECT job_id, provider_dataset_id FROM ops.import_job_datasets
           UNION
           SELECT request.job_id, member.provider_dataset_id
             FROM ops.feature_update_request_datasets AS member
             JOIN ops.feature_update_requests AS request USING (request_id)) AS member USING (job_id)
     JOIN provider_sync.provider_datasets AS dataset USING (provider_dataset_id)
    WHERE job.status IN ('queued', 'running')
      AND dataset.provider IN ('python-krforest-api', 'python-krmount-api', 'python-knps-api')
      AND dataset.dataset_key <> 'knps_cultural_resources'
    GROUP BY 1, 2;
   ```

6. `freeze`하고 앱을 멈춘 뒤 도는 run과 대기 중인 run이 0인지 확인한다.
7. **앱을 재구축하기 전에 별도 컨테이너로 DB를 먼저 옮긴다**([provider-credentials.md](provider-credentials.md) §DB 이전을 먼저 하기).
   486부터 489까지 한 번에 적용된다.
8. API와 Dagster를 같은 버전으로 올린다.

되돌릴 때는 앱을 멈추고 485로 내린 뒤 이전 이미지를 띄운다([provider-credentials.md](provider-credentials.md) §이전 이미지로 되돌리기). 갱신 정책은 꺼진 채로 만들어지므로 숲·산 수집은 시작되지 않는다.
Dagster 1.13.35는 코드에서 사라진 일정의 저장된 상태를 지운다. 스케줄러가 그 일정을 마지막으로 살핀 때부터 12시간이 지나면 지우므로, 오래전에 멈춘 일정의 상태는 교체 직후 없어진다. 상태가 없어진 뒤에 되돌리면 산사태 예보 일정만 켜진 채 돌아오니 바로 멈춘다. 나머지 14개는 멈춘 채 돌아온다.
**되돌린 뒤 이 일정들은 `reset`하지 않는다.** 지운 장소는 되살아나지 않는다.
