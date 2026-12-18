# 관리자 UI와 지도 공용 구현 채택 — 설계 문서

> 이 문서는 **ADR-123**의 세부 설계다. 결정과 상태는 [ADR-123](../adr/123-common-admin-ui.md)이 정본이고, 아래의 번호 붙은 결정(`결정 N`·`§N`)도 ADR-123과 같은 효력을 가진다. 근거·대안의 전문과 세부 스펙·구현 기록은 이 문서가 정본이다.
> 아래 본문은 ADR에 있던 원문을 그대로 옮긴 것이며(2026-12-01), `결정 N`·`§N` 번호와 절 제목은 ADR 시절 그대로다 — 코드·문서의 `ADR-123 결정 N`·`ADR-123 §N` 인용은 이 문서의 같은 번호를 가리킨다.
> 본문의 상태 줄은 옮긴 날 기준 기록이다.
> 원 제목: 관리자 UI와 지도 공용 구현 채택

- 상태: accepted(사용자 확정 방향, 2026-11-11). 산출물은 통합 검증 후보이며 배포 승인과 구분한다.
- 범위: Map frontend. DB·인증 세션·REST·transport 정책 변경 없음.

## 결정

운영 표는 common VirtualTable 한 구현을 쓴다. TanStack 9의 기능 제네릭은 common에서 숨기며
기존 DataTable public props와 ColumnDef/Row/Cell 타입 사용을 보존한다.
기본 렌더링은 semantic table이며 정렬 aria-sort, 행 선택, 가상 스크롤을 제공한다.
Geo의 plain renderCell은 열 정의 배열이 바뀌어도 SSE 셀의 수명을 보존한다.

버튼·체크박스·dialog·popover·tooltip·tabs·field 등 shadcn Radix primitive는 common을 쓴다.
앱의 추가 variant/disabledReason/도메인 행위는 얇은 로컬 조합에 둔다.
Base UI와 범용 floating 위치 계산은 제거한다. Pretendard와 Radix token bridge를 가져오되
로컬 semantic theme를 뒤에서 적용한다.

지도 생성·해제·VWorld URL/style은 GitHub 최신 web/core public API에 위임한다.
모든 앱은 부모가 제공한 동일 tgz와 SHA512 원장을 사용한다. 도메인 마커·클러스터·geometry와
long press 정책은 Map에 둔다. 최종 upstream 수정 commit과 pack freeze는 부모가 확정한다.

로그인은 common LoginForm의 RHF+Zod 검증 및 인스턴스별 Zustand를 사용한다.
원격 상태는 Query, UI 상태는 Zustand라는 기존 경계를 유지한다.
복잡한 feature/provider 편집 폼은 별도 단위로 이관하며 기존 검증을 삭제하지 않는다.

## 검증과 배포 경계

ESLint 10, React Doctor full/warning gate, AST 소스/원장 guard를 CI에서 강제한다.
TypeScript는 현재 peer 호환 때문에 5.9.3, Node 타입은 runtime 22에 맞춘 22.20.5 exact다.
검증·독립 리뷰 2개·CI·PR merge·부모 go 뒤에만 UI 새 이미지를 배포한다.
구체 절차와 잔여 gate는 [통합 기록](../reports/common-unification-20261111.md)에 둔다.

## 공용화 1단계 점검 (2026-12-17) — 남은 Map 고유 구현과 공용 공백

공용(Python 1.6.0 `04c7ea3` · UI 1.4.0)이 **이미** 주는 것으로 Map 중복을 걷는 1단계에서, 걷을 수 없어 남긴 것과
그 이유(공용에 없는 능력)를 적는다. 다음 공용 단계는 아래 공백을 공용에 넣은 뒤 Map을 옮긴다. 공용 화면이 능력을
다 덮기 전에는 Map 화면·route를 지우지 않는다.

이미 공용인 것: `/ops/pipeline` schedules 탭 위 `ScheduleBoard`, 실행 상세의 `RunDetail`(`components/map-dagster-controls.tsx`,
`/v1/ops/dagster/schedules`·`/run-details/{id}`), 알림 `notificationProps`+sonner, ops 화면 약 25곳의 `@kor-travel/ui/ops`.
1단계에서 옮긴 것: Dagster schedule 생성(`schedule_factory`), 쓰지 않던 `@kor-travel/toast` 제거.

| Map 구현 | 공용 대응 | 공용에 없는 능력 |
|---|---|---|
| `ops/pipeline` `schedule-panel.tsx` | `ScheduleBoard` + `OpsActionHandlers`(`POST /actions`) | cron override 편집·해제, schedule run-now(`job.launch`·`schedule.reset`은 라벨만), 사유(5자 이상) 필수 명령, audit 상태·command id 표시, claim 결과 미상 해소, frozen 명령 replay, URL 강조. 지금은 같은 탭에 목록이 둘이다 |
| `request-dialog.tsx` | 없음 | 갱신 요청 생성 폼(scope 6종: provider_dataset·center_radius·feature_ids·sigungu_by_radius·bbox·cache_target_keys), catalog dataset·sync_scope·operation 선택, MOIS precheck, 우선순위, dry-run preview |
| `execution-detail-panel.tsx` | `RunDetail`(그 아래 Dagster run만) | Map execution(import job·update request) 단위 요약·사유 있는 취소·member/run별 실패·run-now·claim 해소·level 필터 event log |
| `execution-timeline.tsx` | `OpsCursorPager`·`OpsFilterBar`(부품만) | execution root 목록(kind·status·load_batch 필터, cursor stack, 과거 페이지에서 "새 N건", deep link chip) |
| `app/ops/datasets/datasets-client.tsx` | `DatasetFreshness`(`OpsDatasetItem[]`, `dataset.refresh`) | provider×dataset×sync_scope×operation 격자, integrity issue·다음 Dagster tick 열, 상세 drawer(이력·정책·preview), revision/replay 보호 정책 편집(`PUT /refresh-policy`), 요청 생성 뒤 live 추적 |
| API `dagster_schedule_service.py`·`ops_pipeline.py`(17 route)·`dagster_graphql.py` | `ops.action_handler` router, `ops.models` 읽기 모델(router 없음), `ops.dagster_bridge`(event loop, router 없음) | 공용 읽기 router 없음. Map `ops_dagster_reads.py`는 계약 두 개만 내고 run 상세는 계약 경로 `runs/{id}`가 아니라 `/run-details/{id}`다 |
| `components/ui/button.tsx` | `@kor-travel/ui/button`(`loading`·`disabledReason` title) | `focusableWhenDisabled`(aria-disabled+tooltip·`aria-describedby`), 라벨만 흐려 포커스 링 대비 유지, 모바일 icon 44px, 비활성 사유 hover |
| `components/ui/badge-variants.ts` | `@kor-travel/ui/badge` `tone` | `info` tone, 불투명 `*-tint`(공용 `tone=error`는 alpha — design.md M4), `h-6 rounded-control text-2xs` 칩 규격 |
| Dagster schedule(`schedule_factory.map_schedule`) | `dagster_schedules.schedule_factory` | schedule 단위 기본 상태, 합치기 끄기·합치기 키(job 대신 tag/run_config — KNPS 공유 job), skip 사유에 막은 run id·상태 |

## 공용화 2단계 — 화면 동등성(parity) 이관 (2026-12-18)

common 통합판(`b260b923`, parity PR #249 구현 포함 — 2026-12-18 1.8.0 후보 `7a6c193`로 재고정)의 `docs/architecture/ops-console-parity.md` §4 Map 체크리스트를 옮겼다.

| 항목 | 지금 | 남은 공백 |
|---|---|---|
| 1. migration | `480_ops_action_resolution` — common `store_patch_sql` 출력을 `_480_common_store_patch.sql`로 얼려 적용(운영자 확정 열·`ops_action_target_idx`·감사 보호 함수·runtime 열 권한). ACL 조정기 열 목록도 같이 | 없음. 배포 전 `alembic upgrade head` 필수 |
| 2. 읽기 | common `build_ops_read_router`에 Map reader: `GET /v1/ops/dagster/runs/{id}`(옛 `/run-details/{id}` 삭제)·`/dagster/schedules`(cron override 필드·`schedule.set_cron`/`clear_cron`)·`/work-items*`·`/freshness/datasets*` | 데이터셋 신선도는 `{ops}/datasets`가 아니라 `{ops}/freshness/datasets` — 옛 그리드 `GET /v1/ops/datasets`를 PinVi가 읽는다. PinVi 이관 뒤 합친다 |
| 3. 쓰기 | Map `OpsActionService`를 넓혔다(공용 router로 갈아타지 않음 — tier·역할·claim fencing·recover 의미 보존): `schedule.set_cron`·`clear_cron`, `request.create`(scope 6종 `OpsActionParam` 명세·catalog `when`·dry-run·MOIS 서버 재검사 `SOURCE_NOT_READY`)·`request.cancel`·`request.dispatch`, `dataset.refresh`(+dry-run)·`dataset.policy_update`·`x.map.dataset_preview`(tier 0, dry-run만). `GET /v1/ops/actions?target_kind=&target_id=`·`POST /v1/ops/actions/{id}/resolve` | 스케줄 run-now는 공용 `target`(job) 재정의가 아니라 schedule 대상 `job.launch`로 남는다(schedule 실행 설정 보존). schedule claim 표(`dagster_schedule_active_claims`·`claim_resolutions`)는 도메인 fencing으로 남고, resolve가 같은 판정으로 claim도 푼다 |
| 4~5. 작업 단위 | `import_job`·`update_request`를 `OpsWorkItem`으로 투영. 생성 동작 명세는 `GET /v1/ops/pipeline/request-actions`(Map 보조) | 이벤트 `min_level`은 Map 원장이 수준 **일치** 필터라 그 수준만 보인다. 전역 이벤트 탭(`/pipeline/events`)은 공용 계약이 없어 Map 화면으로 남는다 |
| 6. 데이터셋 | 행 `dimensions`·`issues`·`next_run_at`·`active_work_item`·비활성 이유 10종, 상세 `scopes`·`recent_work_items`·`recent_events`·`policy_document` | `quota`·`completeness`·관측 주기 p50은 Map에 원천이 없어 null |
| 7. 화면 | `ScheduleBoard`(selectedKey `?schedule=`)·`WorkItemList`/`WorkItemDetail`·`DatasetFreshness`/`DatasetDetail`/`PolicyEditor`·`ActionHistory`+resolve·`createOpsActionStateStore({ storage: sessionStorage })`. 옛 `schedule-panel`·`request-dialog`·`execution-timeline`·`execution-detail-panel`·`datasets-client` 등 삭제 | MOIS 선행 sync 화면 경고가 없다(서버 재검사로 막는다). live e2e `ops-c7-schedule-write`·`ops-c7-update-request-write`·`ops-c7-read-auth`는 옛 화면 selector라 다시 써야 한다 |

옛 쓰기 route(`PATCH`/`commands`/`claims/{id}/resolve` 스케줄, `POST /pipeline/requests`·`preview`·`run-now`,
`POST .../update_request/{id}/cancel`, `GET /pipeline/schedules`, `GET /pipeline/prechecks/mois-source-sync`,
`PUT /datasets/refresh-policy`, `POST /datasets/{id}/preview`)는 관리자 화면이 더 부르지 않지만 서버에는 남겼다 —
위 live e2e를 새 화면으로 옮긴 뒤 지운다. PinVi가 읽는 `GET /pipeline/overview`·`/executions*`·
`POST .../import_job/{id}/cancel`·`GET /v1/ops/datasets`·`/datasets/{id}`는 PinVi 이관 전까지 계약으로 남는다.

## 공용화 2단계 — common 1.8.0(py)·ui 1.6.0 재고정 (2026-12-18)

| 항목 | 채택 | 남김·미룸 |
|---|---|---|
| 지도 표시 불가(#255) | `vworld-map-web`·`core` 1.1.0(릴리스 asset) + `VWorldMapView`의 `loadTimeoutMs`(15초)·`loadingSkeleton=<MapStatusOverlay state="loading" onRetry>`·`errorFallback=mapStatusFallback`. 감싼 영역 `role=region`·`tabIndex=-1` | 키 없는 배경을 쓰므로 `missing-api-key`는 오지 않는다. 원본 오류 기록(`createMapStatusFallback({ onFailure })`)은 하지 않는다(키가 URL 경로에 있다). 타일 401/403(`isVWorldTileError`)은 기존 `onError` 그대로 |
| 고아 run 단일 닫기(#253) | Map은 `kortravelcommon.dagster_heartbeat:code_server_probe`의 reaper를 쓰므로 1.8.0으로 올리면 `close_orphan_run`이 적용된다 | Map은 `native_incarnation_recovery_sensor`를 쓰지 않는다 |
| 가림(#229·#253) | Python·UI를 같은 판(1.8.0·1.6.0)으로 함께 올렸다 — 따옴표 값은 `"[REDACTED]"` | — |
| ops store downgrade(#254) | 해당 없음 — Map 480은 forward-only(`tests/unit/test_migration_forward_only.py`)라 `store_patch_downgrade_sql`을 걸지 않는다 | — |
| 카탈로그 asset 설명·job trigger(#252) | 해당 없음 — Map은 공용 `{ops}/dagster/catalog`·`/dagster/jobs/{key}` reader를 아직 내지 않는다(화면은 `DagsterOperations` 요약) | 카탈로그·job reader를 낼 때 `description`을 가린 뒤 300자로 자른다(parity §5 "Dagster GraphQL 읽기 몸체" 단계) |
| 백업 엔진 directory format·manifest v2 | — | common 1.8.0 범위 밖(별도 PR) |
