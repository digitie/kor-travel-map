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
| 7. 화면 | `ScheduleBoard`(selectedKey `?schedule=`)·`WorkItemList`/`WorkItemDetail`·`DatasetFreshness`/`DatasetDetail`/`PolicyEditor`·`ActionHistory`+resolve·`createOpsActionStateStore({ storage: sessionStorage })`. 옛 `schedule-panel`·`request-dialog`·`execution-timeline`·`execution-detail-panel`·`datasets-client` 등 삭제 | MOIS 선행 sync 화면 경고가 없다(서버 재검사로 막는다). live e2e `ops-c7-update-request-write`·`ops-c7-read-auth`는 옛 화면 selector라 다시 써야 한다 |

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

## 공용화 2단계 — common 1.8.1(py)·ui 1.6.1 정식 고정과 mocked e2e 범위 회복 (2026-12-18)

정식 고정: Python `kor-travel-common @ …@ca529b50`(태그 `py-v1.8.1`), npm `@kor-travel/ui`·`tokens` 1.6.1(GitHub Release asset,
integrity는 common 카탈로그 `16147592`와 일치), 공용 workflow·`common-ref`는 카탈로그 동기화 커밋 `16147592`(#264).
`@kor-travel/toast`는 Map이 import하지 않아 vendor하지 않는다.

| 항목 | 채택 |
|---|---|
| roles fail-closed(AC-17, consumers §12) | `useMapAdminRoles()` = `useAdminIdentity` + 공용 `useAdminRoles`(봉투를 벗긴 2xx 본문만, 요청 실패·로딩은 `pending`). rail 계정은 확인 전 비워 두고(옛 `[ADMIN_ROLE]` 표시 제거) 형식 오류·요청 실패는 "권한 확인 불가", 형식 오류면 본문 위 `AdminRolesNotice`(다시 시도). 설정 화면 쓰기 권한은 `hasAdminRole(roles, "admin")` — `roles` 없는 응답에서 던지던 줄. 서버 `AdminIdentityRecord.roles`는 이미 필수 필드다 |
| 메뉴 그룹 이름(consumers §11) | `opsMenuGroups({ extensionsLabel: "지도 데이터" })` — 그룹 id `ops-extensions` 그대로 |
| 백업 목록(consumers §13) | standalone 백업 목록 `DataTable` → 공용 `BackupHistoryTable`(`columns` 백업 ID·생성·상태·크기, `stateLabels`는 Map `statusLabel`·tone 옮김, `onRowClick`·`isRowActive` 상세, `getRowLabel`=백업 ID, 정수 B·KB·MB `formatSize`, `sortable`). 백업 ID는 줄이지 않는다. 빈 목록 두 번째 줄 안내는 한 줄 `emptyText`로 합쳤다 |
| 요청 생성 버튼 | `RequestCreateAction`을 상단 바에서 본문으로 옮겼다 — 상단 바는 레이아웃 셸이 그려 `MapControlSession`(권한·동작 저장소) context에 닿지 않아 버튼이 늘 그려지지 않았다 |

### mocked e2e 범위 회복

2단계에서 옛 화면 spec 124건(`ops-pipeline.spec.ts` 75·`ops-datasets.spec.ts` 49)을 지워 mocked suite가 327→212건이 됐었다.
같은 이름의 두 파일을 공용 화면 기준으로 다시 써서 **101건**(pipeline 63·datasets 38)을 되돌렸다(suite 315건). 공통 mock은
`e2e/ops-common-mock.ts`. 공용 부품 내부 규칙(확인 대화 tier·사유 5자·멱등 키 수명·결과 5종 문구·초안 rebase)은 common UI 시험이
정본이고, Map spec은 배선(경로·query·URL·선택·권한 필터)과 Map 고유 화면(상태 스트립·큐 sensor 게이트·전역 이벤트 필터)을 본다.

다시 쓴 동작(옛 시험 → 새 시험 묶음; 새 실행 배지의 기준 행·순서 비교는 Map `countNewerWorkItems`라 새 시험 2건이 본다 —
첫 쪽을 떠날 때의 맨 위 행 기준, 새 작업 0건이면 안내 없음): 상태 스트립·빈 버킷 0·큐 sensor 중지/unknown/missing/Dagster 불가 fail-closed·RUNNING에서만 생성,
Dagster degrade 중 목록 유지, 필터 query·URL 복원·Back/Forward·잘못된 값 딥링크, dataset tuple 칩·scope prerequisite·자연키 폐기,
cursor 다음 쪽·새 작업 수·필터 변경 시 cursor 폐기, 행 클릭 상세(구성원·연결·이벤트)·실패 원인·닫기 초점·history 복원·A→B 격리,
취소 진행 중 차단·재시도 불가 표시, 지금 실행 변경 없음·응답 유실 같은 키·결과 미상 확인, 스케줄 선택 URL·딥링크·즉시 실행 사유·
cron 변경/해제·502 같은 키·거부 뒤 새 키·접수 뒤 반영 대기·결과 미상 운영자 확정, 요청 생성 범위 전환·미리보기 무효화·재오픈
초기화·우선순위 정수/범위·명세 장애 fail-closed·서버 막힘·활성 요청 재사용, 전역 이벤트 tuple 딥링크·scope 원자 제거·focus 유지·
Back/Forward·programmatic history. 데이터셋은 그리드·검색·상태·이슈 필터·진행/최근 작업 링크·원천 degrade·빈 목록·조회 실패,
상세 범위·cursor JSON·최근 작업/이벤트·이슈 링크·닫기·카탈로그 전용 행·옛 tuple 딥링크+정책 탭·잘못된 딥링크 3종 fail-closed,
정책 저장 revision·정수 검증·revision 충돌 rebase·편집 불가·권한 없음, fixture 미리보기·권한 없음, 지금 갱신·응답 유실 같은 키·
막힘·변경 없음·반영 대기·dry-run 계획·서버 비활성 사유 3종.

사라진 기능이라 다시 쓰지 않은 시험(근거):

| 옛 시험 | 근거 |
|---|---|
| 스케줄 409 active command ID claim 복구, 응답 유실 claim lease, schedule signature 재스캔, 409 active ID 없음, cron terminal audit 실패 복구 UI, cron PATCH 409 claim, terminal audit 실패 claim 잠금, claim 해제 응답 유실·503·422 (10) | Map 전용 schedule command claim 화면 모델이 없어졌다. 공용 동작 원장(`POST /v1/ops/actions` + 멱등 키, 결과 미상 → 결과 확인·운영자 확정 `/resolve`)이 대신하고 그 규칙은 common `ops-action-*` 시험이 본다. 서버 claim fencing은 API 시험 범위 |
| 스케줄 명령 진행 중 다른 명령 함께 차단 | 화면 단 교차 잠금이 없다 — 동작마다 상태 key가 따로고, 같은 대상 동시 변경은 서버가 막는다(`TARGET_UNRESOLVED`·`IDEMPOTENCY_IN_PROGRESS`) |
| 같은 render terminal double click 첫 결과 보존, 502 뒤 다른 cron 성공이 이전 오류 제거, terminal 감사 성공 뒤 사유 비움, 요청 dialog 이전 pending 응답 덮어쓰기·생성 pending 중 닫기/중복 POST (5) | 공용 `ActionButton`·`ConfirmAction` 내부 규칙(pending 잠금·동작별 상태·닫을 때 입력 초기화) — common 시험 |
| 요청 dialog 열린 뒤 catalog 장애 재확인·사라진 membership·MOIS 초기 precheck 뒤 장애·MOIS precheck 조회 실패·MOIS TTL·MOIS scope 경고 (6) | 화면 precheck 조회(`/pipeline/prechecks/mois-source-sync`)를 부르지 않는다 — 서버가 제출 때 다시 판정해 `blocked`/`rejected` 이유 코드(`SOURCE_NOT_READY` 등)로 돌려준다(새 시험 "제출 시점의 막힘", "서버가 막은 요청 생성") |
| UTC 날짜 딥링크 datetime-local 표시 (1) | 생성 시각 필터가 ISO 문자열 입력으로 바뀌었다. 잘못된·입력 중 날짜는 ISO 모양일 때만 조회에 싣고 history를 쌓지 않는다(새 시험) |
| 타임라인 provider dataset ID 입력 직후 scope focus·blur (1) | 실행 타임라인의 dataset 자유 입력칸이 없어지고 딥링크 조건 칩이 됐다. 같은 입력이 남은 전역 이벤트 탭은 새 시험이 본다 |
| 상세 원 행이 필터로 사라지면 닫기 초점을 첫 표시 행으로 (1) | 대응 코드(`pipeline-client.tsx` 첫 행 fallback)는 남아 있지만 공용 목록에서 "필터 변경 + 상세 유지" 경로를 결정적으로 만들기 어렵다 — 원래 행 초점 복귀는 새 시험이 본다(남은 공백) |
| 비활성 동작 버튼 hover tooltip (1, 사유 접근성 설명은 다시 씀) | 공용 동작 버튼은 tooltip 대신 보이는 사유 + `aria-describedby`다 |
| 12건 cursor DOM total-order (1) | 순서는 서버 cursor 순서를 공용 `VirtualTable`이 그대로 그린다. Map은 cursor 전달만 본다 |
| 데이터셋 상태 요약 page-global 오염 문자열 (1) | Map projection 요약 코드가 없어졌다 — 요약은 공용 `DatasetFreshness`가 행에서 센다 |
| 정책 작성 중 refetch draft 보존, exact scope 전환 중 draft 보존, CAS 409 뒤 reload가 stale 오류 지움 (3) | 공용 `PolicyEditor` 초안 규칙(rebase·reload) — common 시험. 충돌→rebase 한 경로는 새 시험이 본다 |
| BIGINT max revision 소진, concurrent create loser source_kind 강제 (2) | 서버 판정(`REVISION_EXHAUSTED` 등 이유 코드) — API 시험 범위 |
| 진입 전 active 작업 terminal 전이 polling, 상태 폴링 오류 명시 (2) | 화면 인라인 상태 추적·polling이 없어졌다 — 행 `active_work_item` 링크와 live 무효화로 본다 |
| scope capability active external 첫 실행, grid에만 남은 external scope, scope history page limit, 삭제된 external scope, dataset-wide 기본 state 행, 잔존 scope 실행 안 함 (6) | scope별 실행 가능 판정이 서버 `allowed_actions`(dataset_key 단위)로 옮겨졌다 — 화면은 이유만 그린다(새 시험 "서버가 막은 갱신") |
| (datasets) browser Back으로 drawer 닫기 초점 복귀, 비딥링크 Escape 닫기, 선택 행이 필터로 사라진 뒤 닫기 초점 (3) | datasets 상세는 drawer가 아니라 옆 패널이고 선택은 `router.replace`라 Back·Escape 닫기가 없다(pipeline은 `push`라 Back으로 닫히고 새 시험이 본다) |
| 표준데이터 공개 파일(ADR-132) 행·상세 라벨 (1) | 라벨은 서버 `label`·`dimensions`가 준다 — Map 라벨 표가 없어졌다 |

## 공용 UI 1.10.0과 Python 1.12.0 (2026-12-23)

| 바꾼 곳 | 공용으로 옮긴 것 | Map에 남은 것 |
|---|---|---|
| 로그인 | 로그인·로그아웃 경로, 세션 쿠키, 시도 제한, 로그인 검사(`src/proxy.ts`) | 환경 변수 이름, 감사 기록 전송 |
| 외부 서비스 키 | 표 선언, 암호화 저장, 교체 명령, 설정 화면 | 키 목록과 쓰는 프로세스, 변경 기록 표 |
| 외부에 발급한 키와 서버 키 | 저장, 확인, 한도, 사용량, `ExternalKeysScreen` | 권한 이름, 헤더 이름, 오류 코드, 경로 등급 |
| 수집 일정 | `OpsCollectionsScreen`, 겹침 계산, 저장과 반영 | 수집 목록(`dagster_collections.py`), Dagster 연결 |

- `ScheduleBoard`(스케줄·센서)에서는 켜기, 끄기, 바로 실행만 한다. 주기는 **수집 일정** 화면에서만 바꾼다.
- `schedule.reset` 동작과 cron을 바꾸던 옛 `PATCH` 경로를 없앴다. 꺼 둔 일정이 코드 기본값으로 켜지는 길을 두지 않는다.
- 옛 화면만 보던 live e2e `ops-c7-schedule-write`를 지웠다.

## 공용 UI 1.11.1과 Python 1.13.1 (2026-12-24)

- 대상별 동작 이력의 계정 조건은 공용 `ActionStore.list_for_target`이 건다. Map의 자체 조회는 지웠다.
- 실시간 채널의 `action` 주제는 계속 선언하지 않는다. 구독하는 화면이 없고, 운영자에게 다른 계정의 동작을 보내지 않는다.
- 감지기로 도는 수집(`SensorCollection`)은 쓰지 않는다. Map의 감지기는 원천을 정한 간격으로 받지 않는다.

## 공용 UI 1.12.1과 Python 1.14.1 (2026-12-25)

- 메뉴, 로그인, 첫 비밀번호 화면이 같은 메뉴 색을 쓴다. 이름과 색은 `src/lib/admin-brand.ts` 한 곳에 둔다.
- 첫 메뉴는 공용 `adminHomeItem()`으로 만들고 메뉴, 화면 제목, 문서 제목을 모두 "홈"으로 한다.
- 표준 메뉴 항목은 공용 아이콘을 쓴다. `components/admin-shell.tsx`에는 Map 전용 항목의 아이콘만 둔다.
  표준 화면을 앱 전용 항목으로 바꾸면 아이콘을 정하지 않은 것이 타입 오류로 드러난다.

## 공용 UI 1.13.0과 Python 1.15.0 (2026-12-25)

- 동작 이력의 한 줄은 공용 `action_record_model`로 만든다. 처리할 시간이 지난 동작은 "처리 중"이 아니라 결과를 모르는 동작으로 보인다.
- Map의 `actor`는 해시가 아니라 계정 이름이다. 그래서 `actor_name`을 따로 저장하지 않는다.
- Dagster 실행 상태 `SUSPENDED`는 받아 온 상태를 가를 때만 끝나지 않은 실행으로 센다. 조회 조건에 넣으면 이 값을 모르는 옛 host가 조회 전체를 거절한다.
- API가 뜰 때 `console.warm()`을 뒤에서 한 번 부른다. 끝나기를 기다리지 않고, 실패하면 화면을 열 때 다시 읽는다.

## 공용 UI 1.14.0과 Python 1.16.0 (2026-12-25)

- 수집 목록과 주기 창은 겹침 계산을 기다리지 않고 먼저 답한다. 서버와 화면이 짝이므로 함께 올리고 함께 되돌린다.
- 요청 번호는 응답 본문의 `request_id`를 먼저 쓰고, 없으면 `X-Request-ID` 헤더를 쓴다.
- 짧은 정책 검사는 `ci.yml`의 `policy` job 하나가 공용 커밋 하나로 돌린다. 무엇을 볼지는 `kor-travel-common.policy.toml`에 적는다.
- 배포한 migration의 해시는 `alembic/deployed.sha256`에 있다. 배포한 뒤에만 줄을 더하고, 이미 있는 줄은 고치지 않는다.
- 탭 제목은 공용 `AdminShell`이 정하는 "영역 - 페이지"다. 화면의 metadata도 같은 글을 준다. 장소 상세, 수집 부하, 수집 설명은 탭에서 구분되게
  `adminSubpageDocumentTitle`이 정한 제목을 metadata와 셸에 함께 준다.
- 요청 번호 복사 단추(`ErrorText`, `RequestIdNote`)와 `useSingleRun`은 이번에 쓰지 않았다. 화면마다 있는 같은 일의 코드를 옮길 때 채택한다.
- 마커 색 번호(`P-01`~`P-16`)의 색, 글자색, 이름은 공용 `MARKER_PALETTE`를 쓴다. PinVi와 같은 색이다. 저장된 번호와 API는 바뀌지 않는다. 번호를 색으로 바꾸는
  일은 `src/lib/marker-color.ts` 한 곳에서 하고, `map-marker-react`는 받은 색으로 그리기만 한다.

## 공용 UI 1.15.1과 Python 1.17.0 (2026-12-26)

- 공용 부품에 넘긴 오류 문구의 요청 번호는 글에 붙지 않고, "요청 번호 복사" 단추가 있는 줄에 따로 나온다. 앱이 직접 그리는 오류(장소 만들기, 캐시 전달, 후보, 지도 상세, 백업 목록 등)는 전처럼 글 끝에 붙는다.
- 수집 화면의 API는 명세에 503과 409(미리 보기)를 적는다. 서버의 답은 전과 같고, 명세만 실제에 맞췄다. PinVi의 명세 사본도 이 판에 맞춘다.
- 상세의 "닫기" 글자(`labeledClose`)와 신선도 표의 열 순서(`dimensionsAfterState`)는 이번에 켜지 않았다.
