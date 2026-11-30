# admin UI 화면별 점검 체크리스트 (T-218f)

`kor-travel-map-admin` frontend(Next.js, 포트 12705)의 active route를 **운영 회귀·
a11y·e2e 커버 관점에서 점검**하기 위한 체크리스트다. T-218(admin UI 상세 점검 + a11y/e2e 완비)의
점검 항목을 화면 단위로 고정하고, 현재 e2e 커버 상태를 매핑한다.

> 정본 계획: `docs/reports/t-218-admin-ui-hardening-plan-2026-06-10.md`.
> 2026-06-11 시나리오/연계/realtime 재점검:
> `docs/reports/admin-ui-scenario-linkage-recheck-2026-06-11.md`.
> e2e 실행: **서버=WSL(`npm run dev` :12705), Playwright=n150 Linux 우선**(`docs/dev-environment.md`,
> `playwright.config.ts` 머리말). admin/ops 스펙은 route-mock 기반이라 backend 없이도
> 돌고, n150에서 실행할 수 없을 때만 Windows 호스트 브라우저를 fallback으로 쓴다.
> 검증 게이트(프론트 PR): `gen:types:check`(drift 0) · `type-check` · `lint` ·
> env 명시 `build` · n150 Linux 우선 Playwright e2e.

## 1. 점검 항목 정의

각 화면을 아래 공통 축으로 점검한다(해당 없으면 `—`).

- **목록/필터**: 필터 조합·검색(`q`) 입력이 쿼리에 반영되는가.
- **정렬**: sort/order 파라미터가 동작하는가(목록 화면).
- **cursor**: keyset cursor 첫·다음·소진(`meta.page.next_cursor=null`) 처리가 맞는가.
- **빈 상태**: 0건일 때 안내 문구가 뜨는가.
- **에러 상태**: 5xx/`problem+json`에서 `role=alert`(assertive) 배너가 뜨는가(T-218e).
- **kill-switch**: 위험 액션이 서버 `admin_destructive_enabled`/`command_enabled`에 따라
  plan-only 또는 거부로 안전하게 동작하는가(create/backup/run-now/load 등). restore/swap은
  current UI action이 아니며 retire URI는 `410`이다.
- **a11y**: 폼 입력이 `<label htmlFor>`로 연결되고(필요 시 `aria-invalid`/`aria-describedby`),
  성공 결과는 `role=status`(polite)로 안내되는가(T-218b/e).
- **e2e**: Playwright 스펙 커버 여부(파일).

## 2. 화면별 매트릭스

| route | 목록/필터 | 정렬 | cursor | 빈 상태 | 에러 | kill-switch | a11y(폼) | e2e |
|---|---|---|---|---|---|---|---|---|
| `/` (홈 대시보드) | 메트릭/최근 pipeline | — | — | ✓ | ✓ | — | — | `home.spec` |
| `/features` (지도) | kind 필터 | — | — | ✓ | ✓ | — | — | `features.spec` |
| `/features/[featureId]` (상세) | — | — | — | — | ✓ | — | — | e2e 없음 |
| `/admin/features` | q/kind/status/has_issue | ✓ sort/order | ✓ | ✓ | ✓ | deactivate | 필터 라벨 | `admin-ops` |
| `/admin/features/new` (생성 폼) | — | — | — | — | ✓ | create | ✓ FormField+검증(필수/좌표/JSON) | e2e 없음 |
| `/admin/features/change-requests` | status/action/q | — | — | ✓ | ✓ | review_mode·approve/reject | ✓ `<label htmlFor>`(기존) | `admin-ops`(+음성 JSON, T-218d) |
| `/admin/features/curated` | collection status/visibility/theme | — | ✓ | ✓ | ✓ | collection·item command·CSV import·quarantine reclassify | 필터 라벨 | `curated-features`·`curated-features-mutations`·`curation-quarantine` |
| `/admin/issues` | q/status/severity/type/provider/dataset/bbox | — | ✓ | ✓ | ✓ | manual_override | ✓ manual-override FormField(T-218b-3) | `admin-ops`(+검증/포커스) |
| `/admin/features/dedup-reviews` | status/kind/provider/dataset/category/점수/채점 판정(2026-11-30 — 후보 규칙 미달·자동 병합 점수대·dedup 대상 아님 배지, 미판정 필터) | — | ✓ | ✓ | ✓ | accept/reject/ignore/merge | — | `admin-ops`(smoke)·`dedup-reviews-actions`·live `dedup-reviews-eligibility` |
| `/admin/features/enrichment-reviews` | status/kind | — | ✓ | ✓ | ✓ | accept/reject/ignore | — | `admin-ops`(cursor) |
| `/admin/poi-cache-targets` | external_system | — | ✓ | ✓ | ✓ | upsert/delete | ✓ FormField+검증(T-218b-1) | `admin-ops`(+검증/포커스) |
| `/admin/offline-uploads` | status/provider/dataset | — | ✓ | ✓ | ✓ | upload→validate→load(Dagster) | ✓ FormField(T-218b-2) | `admin-ops`(mutation flow) |
| `/admin/backups` | command_enabled 배지 | — | — | ✓ | ✓ | backup create | label(기존) | `admin-ops`(T-218c, 렌더+액션) |
| `/ops/pipeline` | kind/status/provider/dataset | — | ✓ | ✓ | ✓ | cancel/run-now/schedule | 필터·조작 라벨 | `ops-pipeline.spec` |
| `/ops/datasets` | provider/dataset/status | — | —(bounded grid) | ✓ | ✓ | refresh policy/fixture preview | 필터·조작 라벨 | `ops-datasets.spec` |
| `/admin/ops/geo-releases` (geo 릴리스, T-GR-06) | 계획 목록 행 선택 | — | —(최근 20) | ✓ | ✓ | 지금 감지·건너뛰기·다시 계획(확인) | — | `geo-releases.spec`(mock: skip·detect 1회·게이지·no_token·replan·375px) · `live/geo-releases.live.spec`(격리 스택) |
| `/ops/consistency` | status | — | — | ✓ | ✓ | — | — | `admin-ops`(smoke) |
| `/ops/logs` | system/api tab + level/source/method/path/min_status | — | ✓ | ✓ | ✓ | — | 필터 라벨 | `admin-ops`(tab/filter) |

범례: ✓=확인/적용, `—`=해당 없음. e2e 열의 `admin-ops`는 `e2e/admin-ops.spec.ts`,
`e2e 없음`=페이지 단위 e2e 미커버(갭 매트릭스 `docs/reports/e2e-scenario-coverage-2026-06-16.md`).

### geo 릴리스 화면 메모(T-GR-06)

- **MOIS 항목은 "수동 실행 후 skip 필요"**로 보인다. API의 `launch_blocked_reason`은 값이 하나(`replay_not_launchable_before_t_gr_08`)라
  replay 미지원 항목과 MOIS(센서가 자동으로 내지 않음, `SENSOR_MANUAL_OPERATION_KEYS`)를 구분하지 않는다 — OpenAPI enum을
  바꾸지 않으려는 것(PinVi 재vendor 회피)이고, 화면이 operation key로 구분한다. 운영자는 MOIS job을 수동 실행하고, 끝나면 그
  항목을 건너뛴다(그 전에는 계획이 `running`이다).
- replay로 다시 지오코딩한 뒤에도 그 dataset의 stale 주소 finding은 다음 fetch run까지 열려 있다(replay는 sync 성공·stale-close를
  하지 않는다) — `/admin/issues`에 남아 있어도 정상이다.

## 3. T-218 적용 결과 요약

- **a11y(G-1) 갭 해소**: bare `aria-label`(visible 라벨 부재) 4개 폼 — `poi-cache-targets`,
  `feature-update-requests`, `offline-uploads`, `issues` manual-override — 전부 `FormField`/
  `FormSelect`/`FormTextArea`로 전환(`<label htmlFor>` + `aria-describedby` + `aria-invalid` +
  첫 에러 포커스). `change-requests`는 이미 a11y 완비라 비대상.
- **e2e 커버(T-218 범위)**: T-218 시점의 admin/ops route(`/admin/backups` 포함 — 직전 미커버를
  T-218c로 채움)는 e2e 커버. 폼 음성 경로(JSON·필수·좌표) e2e 4폼(T-218d). **단, 그 이후
  추가된 4개 페이지** — `/admin/features/curated`, `/admin/features/new`(생성 폼),
  동적 상세 `/features/[featureId]` — **는 아직 페이지 단위 e2e
  미커버**다(위 §2 표의
  `e2e 없음` 행). 전체 갭 매트릭스는 `docs/reports/e2e-scenario-coverage-2026-06-16.md` 참조.
  해당 스펙 추가는 backlog.
- **안내(T-218e)**: `Alert`가 variant별 live-region — 에러=`role=alert`(assertive),
  성공/정보=`role=status`(polite).
- **모달 focus trap 비해당**: 본 admin UI는 오버레이 모달/드로어가 없는 **인라인 사이드
  패널** 구조라 modal focus trap은 적용 대상이 아니다. 폼 제출 시 첫 에러 필드 포커스
  이동은 적용됨(T-218b).

## 4. 신규 화면/폼 추가 시 점검 절차

1. 폼 입력은 `ui/form-field.tsx`의 `FormField`/`FormSelect`/`FormTextArea`를 쓴다(bare
   `aria-label` Input 금지). 제출 검증은 `lib/form-validation.ts`의 `validateForm` +
   `firstErrorField`로 첫 에러 포커스.
2. 성공/정보 결과는 기본 `Alert`(=`role=status` polite), 에러는 `Alert variant="destructive"`
   (=`role=alert` assertive)로 표시.
3. 목록은 `meta.page.next_cursor` keyset cursor를 소비(`data.next_cursor` 사용 금지 —
   ADR-048).
4. e2e: `e2e/admin-ops.spec.ts`에 route-mock(생성 OpenAPI `components["schemas"]` 바인딩)
   + 렌더/필터/액션/음성 경로 단언을 추가하고, 본 표에 행을 채운다.
5. 위 §1 게이트 전수 통과 후 PR.
