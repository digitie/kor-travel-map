## 2026-12-05 — T-F1-APPLY-WATERMARK: F1 MCST 면제 경계를 dataset별 apply 워터마크로(PR #1637)

- `provider_sync.theme_attach_watermarks`(alembic 473), apply가 같은 transaction에서 dataset entity 최대 `last_seen_at`으로
  갱신, F1이 그것을 읽는다 — 판정을 지워도 경계가 남는다. 설계·시험은 PR 본문. 확인: WSL 통합 18 passed(head-schema 포함).
## 2026-12-05 — T-MCST-FAILURE-ALERT: MCST job 실패를 운영 로그·알림으로(PR #1638)

- run failure sensor가 실패 dataset·손실 가드 거부·runbook 조치를 `ops.system_log` error 한 행(`/ops/logs`)과 알림 sink로
  보낸다. 설계·시험은 PR 본문. 확인: WSL dagster·통합 77 passed, `mypy --strict -p kortravelmap.dagster`.
## 2026-12-04 — 해수욕장 근접 dedup 규칙(#1626)

- `score_or_proximity`(600 m·상호 최근접), alembic 472(main 471 뒤 재번호). 근거·수치는 `etl/mof-beach-visitor-info.md` 결정 4 후속.
## 2026-12-04 — schedule 기본 상태를 코드 정본으로: prod에서 켠 48개 기본 RUNNING, 회전은 reset(T-DAGSTER-FREEZE-ROTATION-RESET)

- 근거(n150 읽기 전용, Dagster GraphQL·preflight PASS): Map location instigator 68개 — RUNNING 61(전부 `canReset` true,
  저장 행), 코드 기본 STOPPED인데 RUNNING인 schedule 48개 + MOIS continuation sensor 1개, STOPPED 7개(도시공원·
  농촌체험마을·고캠핑·두루누비·위키백과·사진 갤러리 schedule + geo release sensor). 회전 스크립트의 옛 freeze 도구는
  `start`로 되살려 저장 행을 다시 만들고, `reset`으로 바꾸면 48개가 꺼진다.
- 분류: 48개 모두 should-run. feature 적재 31개(운영자 활성, 그중 6개는 2026-11-24 소유자 결정 — 감사 2026-11-23 §1.1
  "정상"; 전통시장은 첫 tick 12-05 전), Valkey 상태 13개(ADR-114 D7/W8 "운영 enable 전까지 STOPPED"의 enable 완료),
  maintenance 4개(cache-target GC·file scan·M05 dedup 탐지·MOIS source sync — 각 정의의 "운영 enable 전까지 STOPPED"
  완료). should-stop 0. unclear 0(schedule 기준) — 소유자 확인 몫은 MOIS continuation sensor(기본 STOPPED, 캠페인
  동안만 켜는 것인데 지금 RUNNING이고 마지막 run 12-02 FAILURE).
- 코드: `schedule_defaults.RUNNING_BY_DEFAULT_SCHEDULES`(48 + consistency/dedup refresh = 49) 한 곳에서 기본값을 정하고
  모든 `ScheduleDefinition`이 `default_schedule_status(name)`을 부른다. 11-24의 "코드 기본 STOPPED 유지" 결정
  (`test_prod_enabled_schedules_are_built_but_start_stopped`)을 뒤집었다 — 그 결정은 회전이 `reset`을 쓰지 않는다는
  전제였다. 대가: standalone·격리 live에서 daemon을 띄우면 이 schedule들이 돈다(그 환경은 stop).
- `scripts/n150/dagster-freeze.py` unfreeze: **지금(회전 뒤) 코드 기본값이 RUNNING이면 `reset`**, 코드 기본 STOPPED인데
  스냅샷이 RUNNING이면 `start` + `override` 줄. `status`도 `override`(지금 != 코드 기본값) 목록을 낸다. 회전 스크립트
  호출 예는 `scripts/n150/README.md` §코드 기본값이 정본. 호스트 회전 스크립트 전환은 이 PR 배포 뒤(소유자).
- 시험: `test_schedule_defaults.py`(이름 실재·모든 schedule 기본값=목록·대기 6개 STOPPED), freeze 단위 시험에 기본값
  전환 뒤 회전(48개 reset·campaign sensor만 start·override 한 줄)과 status drift 집계.
- 리뷰 2인 승인 뒤 비차단 지적 반영: (1) 비운영 스택 gate `KOR_TRAVEL_MAP_DAGSTER_DEFAULT_SCHEDULES=stopped`
  (그 밖의 값은 로드 실패) — `run-admin-stack.sh`가 기본으로 둬 새 dev daemon이 49개로 공유 키 할당량을 태우지
  않는다, prod에는 두지 않는다. (2) unfreeze: 스냅샷 RUNNING이 저장 행 없이 코드 기본값 덕이었는데 회전이 기본값을
  STOPPED로 내렸으면 start 대신 reset(코드 결정 존중). (3) README: rollback 경고(이전 image면 48개·PinVi 상태 13개
  STOPPED → `start` 또는 스냅샷 회전), 회전 스크립트 전환 시점 경고 정정, 승격은 "배포 먼저, 승격은 다음 배포".

## 2026-12-04 — 해수욕장 병합 대표·공개 목록 소속(T-BEACH-MERGE-OWNERSHIP, PR #1617)

- 소유자 결정 1·2. alembic 471(main 470 뒤 재번호): 범주 × dataset 대표 우선순위 표 + 규칙 정렬 `살아 있음 → 우선순위 → 먼저 붙음`.
  해양수산부 행은 `scope='dataset'`(Feature 범주 무관 — 리뷰: 범주는 대표가 쓰는 값이라 TourAPI가 먼저 쓴 범주에 막혔다).
  공개 해수욕장 소속 = 해양수산부 원천 연결(철회 안 됨·dataset 활성) — 병합 전·후 1건.
- prod 읽기 전용: 공개 275 = 새 소속 275, 다중 primary 해수욕장 1건(대표 이미 해양수산부), 큐 pending 194·merged 1.
- 배포·해제 순서: #1625 + khoa 수동 1회 → #1627 → #1617 → #1626 → PinVi 재vendor + `T-WIKIPEDIA` ⑤ → 보류 해제(runbook).
## 2026-12-04 — writer-drain restore 정확 복원(T-WRITER-DRAIN-RESTORE, #1621)

- 코드 기본값으로 돌던 것은 `reset*`, 명시 RUNNING은 `start*`(검증은 실행 여부만). cursor는 되감지 않는다(관측 기록만).
  drain 중 코드 기본값 변경은 별도 코드로 멈춤. 설계 `cache-target-writer-drain.md` §2.1.

## 2026-12-04 — Map Valkey 상태 저장소 감시: 읽기 전용 감사 스크립트(브랜치 `feat/valkey-state-audit`)

- 소유자 지시(T-STATE-VALKEY-GEN-LEAK 후속): 세대 저장소에 (a) 만료 없는 고아 세대 키 수, (c) 메모리 비율 감시. Map 쪽은
  `scripts/n150/valkey-state-audit.sh`(+`.lua`) — `INFO memory`와 `EVAL_RO` 하나(SCAN·GET·TTL), 컨테이너는 Manager compose
  project에서 유도, 비밀은 컨테이너 env. 종료 코드 0/1(주의)/2(측정 실패). 상시 감시·Telegram은 Manager plane watchdog
  규칙 `map_valkey_state`(같은 Lua, Manager #679)가 한다. exporter·Prometheus 규칙은 두지 않았다 — 판정 둘에 상시 수집이
  필요 없고 Manager watchdog이 이미 호스트 점검·경보를 한다.
- (b) run metadata 경보는 두지 않는다: #1618 정확성 리뷰 반영으로 current 세대 만료 복구(PERSIST) 분기가 사라졌고(쓰기 Lua가
  current에는 쓰지 않는다) 고아 정리는 잠금 직후 최선이라 실패가 남기는 것은 (a)가 센다.
- 첫 실측(2026-12-04 n150, 읽기 전용 사본 실행): 88 MB / 1 GB(0.082), `transport.fuel_stations` 고아 16, 나머지 12개 데이터셋 0.
- 시험: `tests/integration/test_valkey_state_audit.py`(실제 Valkey — current·previous·만료 있는 키 제외, 세대 모양만, 읽기 전용
  강제), n150 스크립트 lint(`test_n150_scripts_have_no_instance_literals.py`가 새 스크립트도 본다).
## 2026-12-04 — kor-travel-common ui 0.2.9·tokens 0.1.10 채택(브랜치 `feat/common-ui-0.2.9`)

- common #106 catalog(main merge b1367d7)의 main pack(R=6aacddb, artifact 15787600427 ZIP digest·SHA256SUMS·SRI 대조 일치)을
  vendor하고 consumer guard·common-ref를 b1367d7로 올렸다. toast는 Map이 쓰지 않아 받지 않는다. lock은 두 tgz의
  version·resolved·integrity와 ui peer(tokens 0.1.10)만 바뀐다.
- 0.2.9는 `Button` outline·ghost의 `aria-pressed` 눌림 표시(테두리·tint 배경·2px inset 굵기 단서·hover·forced-colors)와 지도
  칩 해제 coarse 44px다. CHANGELOG 이관 항목대로 앱이 덧댄 variant 전환을 지웠다(리뷰 P2 — 처음엔 "variant 전환은 괜찮다"고
  두었으나 공용 `DagsterLogControls` 옆에 눌림 모양이 셋이 됐다): 파일 상태 칩(`files-client`, secondary↔outline → outline 고정,
  켜짐 수 span은 버튼 눌림 글자색을 따른다), 정렬 방향 asc/desc(`admin-features-client`, default↔outline → outline 고정).
  데이터셋 상세 토글(`datasets-client`)은 disclosure라 `aria-pressed`를 빼고 `aria-expanded`만 둔 ghost 고정이다(펼침 표시는
  ghost의 `aria-expanded:bg-muted` — 두 속성 배경이 겹치지 않는다). 원시 `<button>` 행(지오코딩 후보·중복 후보)은 공용
  Button이 아니라 그대로다.
- Common 문구 통일: `ops/pipeline/events-panel.tsx`의 "다음/첫 이벤트 페이지" → "다음/첫 로그 페이지"(빈 상태 안내 포함).
  Common `DagsterLogControls`의 `onNextPage`는 `loading`·`disabled`(P1-5 포커스 보존, cursor 없음)를 받지 않아 쓰지 않았다.
## 2026-12-04 — 보조 원천 방문 안내 공개(ADR-133 결정 3, #1627)

- 대표·대표 dataset이 아닌 살아 있는 primary 원천의 `visitor_info`를 provider 항목으로. 세부는 PR·설계 결정 3.
## 2026-12-04 — tasks-acceptance 닫힌 절 10개 아카이브(브랜치 `docs/acceptance-archive-split`)

- 원장이 224,839 bytes로 220 KiB 상한 직전이라 acceptance를 더하는 PR이 모두 막혔다. 닫힌 절 10개(T-VN-H34·T-MAP-02·T-FE-MOCK-FLAKE·T-VN-41F1D-D2·T-READ-01~05·T-VN-39-PROVIDER-PAGINATION)를 `scripts/archive_task_ledger_section.py`로 옮겨 178,285 bytes(체크박스 244건 다중집합 보존 검산 통과).
- 도구가 거절한 원인을 live에서 먼저 고쳤다: T-FE-MOCK-FLAKE의 열린 fence를 절 안에서 닫고 Lane B의 짝 fence 삭제, T-101 인용 제목 fence를 `## T-101` 아래로 이동(파싱 결과 불변), 상대 링크 13개를 repo-root(`/docs/...`) 형식으로 재작성.
## 2026-12-04 — 해양수산부 해수욕장 부재 은퇴 + 가드(브랜치 `fix/khoa-beach-absence-retire`, PR #1625)

- T-MOF-BEACH-129 확인에서 나온 결함: prod 읽기 전용(2026-12-04) — `khoa_beaches` entity 275(전부 철회 안 됨) 중 마지막
  run(12-03)이 관측한 것은 273. `구름포::충남::태안군`·`송지호오토캠핑장::강원::고성군`은 10-22 뒤 원천에 없는데 단독
  primary Feature가 활성(이름 접미사 없음, `visitor_info.beach` 없음) — khoa 적재가 스트리밍 적재라 부재 은퇴가 없었다.
- 고친 것: snapshot 전량을 한 transaction으로 `retire_absent_from_snapshot` 적재. 가드 — fetcher가 시도마다 raw `totalCount`
  대조(`KhoaBeachSnapshotIncomplete`), 0행·변환 0건, 하한 200곳, ADR-132 부재 가드 재사용(묶음 = 시도, 한 곳뿐인 시도 포함,
  부재 비율 10%, 이미 철회된 원천은 직전 활성에서 뺌, env `KOR_TRAVEL_MAP_KHOA_BEACH_RETIRE_MAX_ABSENT_RATIO`로 한 run만 올림 —
  기본보다 높으면 run마다 경고). 은퇴는 기존 경로 — 병합 해수욕장은 Feature가 남고 해양수산부 원천만 철회(ADR-133).
- 배포 뒤 khoa job 수동 1회(KST 05:45~07:00 밖, #1626 전) — 두 곳만 은퇴, 공개 275 → 273. 확인은 acceptance
  `T-KHOA-BEACH-RETIRE`, 세부는 `docs/etl/khoa-beach-info-etl.md` §7.1.
## 2026-12-04 — Valkey 옛 세대 누수 원인·수정(T-STATE-VALKEY-GEN-LEAK, 브랜치 `fix/valkey-gen-leak`)

- 운영 실측(읽기 전용 SCAN·TYPE·TTL·MEMORY USAGE): `transport.fuel_stations`에 current가 아닌 세대 8개가 `items`(≈796 KB)·
  `ids`(≈50 KB) 두 키씩, `meta`·`geo` 없이 **TTL -1**로 남아 있었다(16키·약 6.6 MiB, 10-25~11-07 — 디스크 대기 timeout 시기,
  11-07 Manager #583 뒤 새것 없음). weather 0. grace TTL 경로(교체 스크립트)는 정상 — 고아는 교체된 적 없는 세대다.
- 원인: 세대 묶음 쓰기가 pipeline(`transaction=False`) `HSET items → ZADD ids → GEOADD → … → EXPIRE` 순서였다. 연결이 끊기면
  서버는 다 받은 앞 명령만 실행하고 TTL을 잃는다. 실패 뒤 UNLINK 정리는 최선이라 같은 장애 속에서 실패하거나 늦은 쓰기보다
  먼저 돌았다. 재현 시험(실제 교체 바이트를 명령 경계마다 잘라 재생)이 종전 코드로 운영과 같은 `items`+`ids` 고아를 만든다.
- 수정: 세대 쓰기를 Lua 한 번으로(쓰기+build TTL 원자, **그 세대가 이미 current면 아무것도 안 함** — 늦게 도착한 앞선 시도가
  서비스 세대에 build TTL을 다시 걸어 2시간 뒤 meta가 사라지던 반대 방향도 막는다). 고아는 적재 잠금 직후(교체 전, 교체 없는
  run 포함) grace TTL로 거둔다(키마다 포인터 확인과 만료를 Lua 한 번, 상한 30초, 최선). 남은 16키는 배포 뒤 주유소 job의 첫
  run이 거둔다 — 운영자 작업 없음. 데이터셋 퇴역 순서(job·schedule 먼저, 그 뒤 일회 정리)를 설계 문서 D3 7에 적었다.
- 리뷰 2인(정확성 APPROVE_WITH_CHANGES·운영 REQUEST_CHANGES → 반영) + 정확성 재리뷰 Medium(늦은 쓰기) 반영. 시험: Valkey 통합
  4파일 93·dagster 180·mypy·ruff, 변이 검사(current 확인·잠금 정리를 빼면 빨강).
## 2026-12-04 — KNPS 탐방로 결함 8구간: 원천 관리번호 뭉개짐(#1619)

- 원인: 원천 `국립공원관리번호`가 4자리 공원사무소(1001~2101)에서 유효숫자 두 자리로 뭉개져 1,277구간이 12개 값으로 겹쳤고
  한 선으로 이어졌다(prod 8구간).
- 수정: python-knps-api PR#24(squash `7fc183a`) — 모든 구간 id를 `seg:<사무소>:<분류>:<일련>`로. 625 → 1,890구간, 지그재그
  12 → 0. 코스 186 → 476. 배포 확인은 acceptance.
## 2026-12-04 — T-READ-07 둘째 스냅샷 → alembic 469(`perf/t-read-07-second-snapshot`)

- 15일 창에서 `idx_features_updated_keyset`만 14.9일 탐색 0 → 삭제(같은 키 비부분 색인이 대체, prod 모사 5 ms). HOT 0은
  `updated_at` 색인 탓이라 fillfactor 미도입. 자세히 `docs/reports/2026-12-04-read07-second-snapshot.md`.

## 2026-12-04 — 행사 필수 정보 격리 자동 해제(브랜치 `fix/event-quarantine-release`, PR #1613)

- 소유자 결정(자동 해제) 구현 — 규칙·audit·확인 SQL은 provider-contract §7.1. 재투영(`_repair_current_provider_projection`)이
  품질을 양방향으로 맞춘다: 결손이면 `provider_event_required_details_v1` 격리(`causation_ref`에 `missing_fields`), 다 채워지면
  격리 진입 전이가 같은 dataset·이 사유의 provider_sync이고 그 뒤 provider 아닌 전이가 없을 때만 해제
  (`provider_event_required_details_released_v1`, `became_present`·원 격리 전이 id). 관리자·다른 사유·운영자 전이가 얹힌 행은 유지,
  재결손 시 재격리. 첫 생성 격리도 이 사유로(종전 `provider_initial`), 축제(`visitkorea_festivals`)도 같은 규칙. migration 없음.
- 85건 = KHA 장소 없음 82·종료일 없음 1·축제 2. KHA 자연키(프로그램 키)에 장소가 있어 장소가 채워지면 새 Feature가 생기고
  옛 행은 격리로 남는다(KHA는 부재 은퇴 없음) — 해제 가능 최대 3건.
- 소유자 결정 2건 반영(같은 날): (1) 옛 `provider_initial` 생성 격리(같은 dataset·직전 상태 없음)도 같은 사유로 해제 —
  해제 audit에 `quarantine_reason_code`로 구분. (2) 장소 없는 옛 KHA 행사는 현재 원본 회차 행의 `seqNo::sDate::eDate` 또는
  `subTitle::sDate::eDate`가 같은 장소 있는 active KHA 후계가 있으면 KHA 적재 transaction 안에서 은퇴
  (`provider_event_superseded_by_venue_v1`, `successor_feature_id`·맞춘 키, 품질 그대로), 후계가 없거나 운영자 전이가 있거나
  이번 snapshot에 다시 오면 격리 유지. 배포 직전 규칙별 대상 수는 §7.1 쿼리 1)·2b). 통합 시험 14건.
- 재리뷰 반영: 행사명 키에 시도·시군구·주관 단체를 더했다(행사명+기간만으로 다른 지역 행사가 겹치는 키 prod 106개).
  빈 snapshot이면 은퇴하지 않고, 주소 검증으로 빠진 행도 snapshot entity로 넘긴다(flap 방지). 기준선 정정: prod 격리 KHA
  4건(모두 생성 시 `provider_initial`·장소 없음)·후계 0 — 다음 적재 효과는 채워지면 최대 4건 해제, 후계 은퇴 0.
- 적대 리뷰 2인(정확성 APPROVE·운영/설계 REQUEST_CHANGES) 반영: 옛 격리 해제 때 채움 필드를 지어내지 않고 null, 확인 SQL을
  watermark(PK 범위)·생성/재격리 분리·축제 신규 격리 사전 수로. 확인: WSL 통합 424 + 신규 8, ruff·mypy --strict·lint-imports.
  로컬 Docker `docker0` bridge가 사라져 testcontainers가 실패 — `ip link add docker0 type bridge`로 복구.

## 2026-12-04 — T-F1-THEME-EMPTY-SNAPSHOT 손실 가드·F1 경계 시계(PR #1620)

- 설계·시험·변이 근거는 PR 본문. 리뷰 2인(정확성 조건부 승인·운영 승인) 반영: override를 dataset 단위 tag
  `kor_travel_map.allow_theme_attach_loss`로(ADR-130 tag와 분리), `decided_at = COALESCE(최대 last_seen_at, now())`,
  비율 0.5 → 0.2, override 사유를 run metadata에, runbook R4 §5(빈 dataset은 override 말고 먼저 비활성화), 정확한
  경계·실제 하한 시험. 후속 등록만: `T-F1-APPLY-WATERMARK`·`T-MCST-FAILURE-ALERT`.
## 2026-12-04 — T-LOAD-LOCK-WAIT 3안: fence 대기가 끝나면 쓰기만 다시 연다(#1611)

- 등산로 33분 보유 뒤 900초 대기가 55P03 → retry가 받기부터 다시 하던 것. 무장 대기의 55P03만 표식을 남기고 받아 둔
  입력으로 쓰기 transaction을 다시 연다(총 예산 기본 3,600초). 근거·대안 비교는 설계 개정 2026-12-04, 검사는 PR 본문.
- 리뷰 반영(정확성·운영 APPROVE): 다시 열기 바닥 30초(엔진 상한 — 그보다 짧은 대기는 예산을 넘긴다), 다시 연 횟수 INFO,
  FIFO 공정성 상실·호출 단위 예산 문서화, run 경계(`feature_load_run_scope`)로 예산을 run 상한 − 600초 안으로 깎고 사건을
  `context.log`로도 싣는다. prod 사실: 55P03 실패 19건은 모두 10-22, #1348 뒤 0건. 첫 ADR-128 대량 은퇴 run 전에 배포한다.
  후속 `T-DAGSTER-CLIENT-LOGGERS`(Manager logger).
## 2026-12-04 — MOIS 이어 달리기: geo 불가 정지 자동 재개 + 업종 우선순위 설정(PR #1615)

- 읽기 전용: 구현 본체는 #1466(11-09) 머지, 숙박만 적재는 11-10~11 끝(lodgings 31,457). 12-01 전체 사슬 4 run 뒤 12-02 run
  `15de3f57`이 정지오코딩 504(step 재시도도 504)로 FAILURE → sensor 이틀째 SKIP. 별칭 8개는 MOIS 숙박 하나씩. MCST↔MOIS 숙박 검토 큐 68·병합 0.
- 고침: `GeoRequestError.upstream_unavailable`(시간 초과·망 오류·5xx·408·429). geo 불가면 chunk 미commit, `outcome=geo_unavailable`
  + 재시도 없는 Failure(표식·degraded tag 없음). sensor는 30분 뒤 잇고, 같은 자리(`records_seen`)에서 연속 6회면 멈춘다.
  시작 때 outcome `running`으로 덮는다. 설정 `mois_load_priority_slugs`(숙박 흡수 순서를 뒤집으면 거부).
- 리뷰 2인 반영: 전진을 변환 행 수로 재면 매 run 다시 변환되는 drop 행이 상한을 무력화 → 멈춘 자리로. runbook `mois-lodging-first.md`.
## 2026-12-04 — 촬영지 ↔ 국가유산 dedup 규칙(PR #1612)

- prod: 도산서원 ↔ 안동 도산서원(316 m·0.40)·영주소수서원 ↔ 영주 소수서원(32 m·0.635)이 큐 밖 — scope 쌍 없음·범주 0·지역명 접두.
- 촬영지 ↔ 국가유산 쌍(1 km, `same_name`) + 자기 주소 시도·시군구 접두를 뗀 이름 키(큐에만, 점수 불변). 근거 data-model §9.2.
  추정 새 쌍 50. 재채점 불필요.

## 2026-12-04 — prod 공개 키 0행은 의도된 상태: service token 전용으로 문서화

- 소유자 결정(2026-12-04): prod `ops.public_api_keys`가 빈 것은 의도다. 공개 read는 지금 service token뿐이고(PinVi service token,
  admin UI trusted proxy, Map 공개 키 env를 가진 prod 컨테이너 없음), 공개 키는 외부 소비자가 생길 때 발급한다. 빈 표 ⇒
  `X-Kor-Travel-Map-Api-Key` 401은 ADR-060 fail-closed 그대로다.
- 근거(읽기 전용, 같은 날): 2026-09-29 공용 instance 이전(ADR-103) 뒤 행이 생긴 적이 없다 — `n_tup_ins`·`n_tup_del` 0,
  `relfilenode = oid`. 2026-08-05 H42 때와 같은 모양(새 DB에 키가 따라오지 않음).
- 문서: `integration-map.md` §3에 현황·발급 방법(admin proxy로 감사 남기고 원문은 Manager root `.env`)·401 의미. 체크리스트에
  "active 공개 키 세기, 소비자가 있으면 재발급"을 더함 — DB 이전(`architecture/map-db-on-shared-postgres-instance.md`),
  재생성(`architecture/feature-db-initialization.md` §16, `runbooks/c7-prod-live-e2e.md` rebuild), 복원(`backup-restore.md`).
  코드·OpenAPI 변경 없음.

## 2026-12-04 — KNPS 대피소 적재 상태 확인: 원천 형식 오류는 이미 해소(브랜치 `docs/knps-shelters-closeout`)

- prod 읽기 전용: `knps_shelters` source entity 22 live, feature 22 active·published·valid(`03080100`·`shelter`), 월간 schedule
  RUNNING, 2026-12-03 tick done(drift guard 핀 `7bf5a3f` 포함 이미지). 코드 결함 없음 — tasks 제목이 낡았다. 남은 것은 PinVi UI 확인.

## 2026-12-04 — ADR-114 accepted(범위는 ADR-135로 축소)·T-STATE 원장 재작성(브랜치 `docs/adr114-accepted-scope`)

- 소유자 승인(결정 메모 1~2단계, 옵션 B): ADR-135는 ADR-114를 뒤엎지 않고 깊은 상세의 중계만 떼어 냈다. ADR-114 상태를
  accepted로 올리고 범위를 **PinVi 기본 화면 값**으로 좁혔다. 결정 5 "PinVi는 Map REST로만"에 대체 표시. 설계 문서에 "ADR-135 이후
  범위" 절(남는 데이터셋·퇴역 목록·route/job 판정)과 주유소 place 열린 결정(B-1/B-2)을 적었다. 새 ADR은 만들지 않았다.
- 브랜치 `feat/adr114-valkey-{transport,weather}`·`feat/adr114-retire-pg-transport`·`feat/transport-fuel-price-history-t4`는 모두
  squash 머지된 잔재(#1355·#1367·#1382·#1365)다 — 원격 삭제는 소유자 확인 대기.
- 원장: `T-STATE-01`·`02` 닫음(tasks-done, acceptance 원문 아카이브 — price-history 활성·T4 운영 켜기 조문은 "ADR-135로 대체 —
  수행 안 함"). `T-STATE-03` 재작성(① 419 완료, ②는 주유소 하나, ③ 유지). 새 task: `T-STATE-VALKEY-GEN-LEAK`·
  `T-STATE-PRICE-HISTORY-RETIRE`·`T-STATE-WEATHER-DAILY-RETIRE`·`T-STATE-WEATHER-READ-TOKEN`·(선택) `T-STATE-AIRPORTS-SINGLE`.
- 운영 실측(2026-12-04, 읽기 전용) 반영: PinVi `PINVI_KOR_TRAVEL_MAP_WEATHER_ENABLED=true`(30일 `locations/batch` 43,262건), Map API
  `KOR_TRAVEL_MAP_TRANSPORT_PRICE_HISTORY_ENABLED=true`이고 PinVi가 transport 토큰이 있는데도 프록시를 11-05~12-01에 39건 불렀다 —
  프록시 소비자 0은 증명되지 않아 퇴역 task의 첫 조문을 "원인 특정"으로 두었다. 주유소: PinVi → Map 검색 30일 17,682건 중 주유소형
  0건, PG 열람 2건, PinVi 참조 3곳, Map 편집 자산 0, PG 적재 주 1회 약 75분 전량 재기록 → **B-1 권고, 소유자 결정 대기**.
- 크기 상한(§8): acceptance는 `T-STATE-01`·`02`와 닫힌 `T-CWRITE-02`·`03` 절을 도구(`archive_task_ledger_section.py`, 검산 통과)로
  아카이브했다(journal 분리는 main #1623이 먼저 했다).

## 2026-12-04 — ADR-134 선택자 PR-1 배포 확인 3종과 게이트 판정(`T-MATCH-SELECTORS-PR1` 닫음)

- 배포 쌍 map `36bfd323`·pinvi `ab67456f`에 #1593·PinVi #833·#834. 읽기 전용 GET(소유자 승인, service token):
  `match=bogus` → 422 `unknown_kinds ["bogus"]`, `match=place:06020000&exclude=…` → 200·0건, echo는 선택자 응답에만 있다.
- 게이트 (a) 1.23배는 소유자 수락(설계 §5).
- prod `ops.public_api_keys` 0행(09-29 이전 뒤 미발급), 공개 키 401.

## 2026-12-04 — "배포 뒤 확인" 일괄 점검(prod 읽기 전용, generation `36bfd323`)

- 방법: `sudo -n bash ~/preflight.sh chain`(FAIL 1 = pin verify — 읽기에는 무관), io-guard 통과 때만 Map API 컨테이너 DSN으로
  READ ONLY transaction SELECT, Dagster 이벤트 로그는 webserver 컨테이너의 `DagsterInstance` 읽기. 쓰기·job 실행·EXPLAIN ANALYZE 없음.
  운영 Map = `36bfd323`(#1608, API·code-server 2026-12-03 11:34Z 기동), alembic head `468_dedup_review_rescore` = main head.
- 닫음(근거는 acceptance 각 절·아카이브): `T-KRFOREST-FILE-DEPLOY`(run `69853324` 도청 15·같은 키 4·설명된 부재 23·부재 1, 은퇴 24,
  새 키 9 전화·방문 안내·운영 상태), `T-REPSRC-VERIFY`(섞인 base 0·보조 관측 819·대기열 0·F10 0·`secondary_observed` 125),
  `T-DEDUP-REFRESH-DEPLOY`(`54b1c83b` 실패 scope 0·44분·idle-in-transaction 0줄), `T-DEDUP-RESCORE-DEPLOY`(첫 보고 F1 0·F4 7,578/9,116·
  F7 33, 재채점 1,751건, 다음 보고 F7 0, 미채점 pending 0, PinVi `ab67456f` admin sha 일치), `T-READ-03`·`04`(남은 칸이 #1515·#1516
  머지 시험으로 이미 고정 — 칸만 안 채워져 있었다).
- 서울 책방(resume 2026-12-02): schedule run `2bcccea8`(12-03 20:45Z) 606건, 삽입·갱신·새 record 0 — 신원 불변. 끝.
- 서울역 `transport_ref`(#1602): 저장값 `facility_info.transport_ref.lines`(KRIC 일반·공항철도·1호선 …), 철도역 1,236·공항 15 전부 채움,
  항구 137은 0(#1602 뒤 항구 run 없음 — 다음 월요일 schedule). 공개 HTTP는 `ops.public_api_keys` 0행이라 못 불렀다(service token은
  소유자 승인 사항).
- 문제: `T-MOF-BEACH-129` — 해양수산부 원천에서 2026-10-22 뒤 빠진 `구름포::충남::태안군`·`송지호오토캠핑장::강원::고성군`이 active로
  남아 이름에 접미사·`visitor_info.beach`가 없다(khoa dataset에 부재 은퇴가 없다). 나머지 조건(첫 run 273건 재기록, 병합 1건 대표·base
  해양수산부, 강원 폭·길이 83/89·비상연락처 86/89, 비상연락처가 phones에 0)은 충족. 은퇴 경로를 정해야 닫는다.
- 미완: `T-STD-PARK-VILLAGE-DEPLOY`(체험마을 시험 행 필터가 `미디어코어시스템즈`와 함께 `앞섬마을`도 걸렀다 — 오탐 확인 필요, 공유 좌표
  61·sibling 43은 예상 142·49와 다름, 둘째 run·schedule 결정 대기), `T-HIKE-WITHDRAWAL-VERIFY`(모순 0, 전 값 미기록 — 소유자 결정),
  `T-VISITOR-INFO-FOLLOWUP`(460 루틴·op 요약·freshness 6,668·override 0 확인, `truncated_fields`·가드 코드 남음),
  `T-READ-09`·`10`·`13`(운영 반영 확인, 조용한 창 probe 재측정 대기).
- 곁 발견: TourAPI 관광지 schedule run `99d1d614`(2026-12-03 20:32Z)이 `VisitKoreaAttractionSnapshotIncomplete`(contentTypeId 12 선언
  12,625 중 고유 12,624)로 3회 재시도 뒤 실패 — 부분 snapshot 은퇴를 막는 가드가 의도대로 섰다. 다음 run에서 재현되면 원천 쪽을 본다.
- journal 크기: 2026-11-24 네 절을 `archive/journal-2026-11f.md`로, main 병합 뒤(약 225,277 bytes) 2026-11-24~27 열두 절을
  `archive/journal-2026-11g.md`로 더 분리해 약 173 KB로 낮췄다(본문 바이트 보존, 제목·stub만 남김, 표에 행 추가).

## 2026-12-04 — T-ADR117-RETIRE 마감: prod에 퇴역 객체 없음·적재 초록

- 구현(435)은 #1432(2026-10-28)로 머지됐고 CI·리뷰 2인·§4 시험·ADR-115 머리말·CHANGELOG도 거기 있다. 남은 두 칸을 닫았다.
- prod 읽기 전용(08:5x KST, Map 핀 `36bfd323`, API 컨테이너 자신의 DSN, SELECT만): PG 18.6·head 468, 435 `_TABLES` 10·
  `_INDEXES` 3·`ops.lock_single_feature_writer_protocol` 모두 부재(`lock_scoped_feature_write_protocol`은 보존 루틴),
  api·code-server에 `*_SNAPSHOT_ENABLED` env 없음, 10-28 뒤 `provider_feature_load_run` done 333건(마지막 12-03 22:49Z).
- 재적용 축: 부재는 435가 체인에 있어 새 DB에서도 다시 성립한다. 적재 건수는 이 배포 generation 실측이다.

## 2026-12-04 — T-PG18-CI 마감: PG18 lane이 436~468 뒤에도 초록

- #1431(2026-10-28) 뒤 더해진 migration 436~468이 PG16 가정을 새로 들였는지 확인했다. main `8d34cce`의 CI run
  47134600782에서 `pytest integration (PostGIS, pg18)`(빈 DB → `alembic upgrade head` 468)이 초록이고 직전 main run 5개도
  초록이다. 고칠 것이 없어 acceptance 남은 한 칸을 닫고 `tasks-done.md`로 옮겼다. prod는 PG 18.6·head 468(읽기 전용 확인).

## 2026-12-03 — 국가유산 상세 격리 후속 2건: 부재 은퇴 함정 봉쇄 + 원천 전체 장애 조기 중단(브랜치 `fix/krheritage-detail-followups`)

- #1607 검증의 후속. (1) 부재 은퇴 함정: 국가유산 적재는 `retire_geometryless_areas`만 써서 상세 실패 장소가 남지만, 누가
  `retire_absent_from_snapshot`을 켜면 그 장소들이 일시 실패 한 번에 은퇴된다. 이제 asset이 실패 표식의 `source_entity_id`
  (`kdcd-asno-ctcd`, provider `natural_key`와 같은 형식)를 **항상** `retained_source_entity_ids`로 넘긴다. 시험은 client 호출의
  은퇴 방식만 부재 은퇴로 바꿔(monkeypatch) **실제 client의 부재 판정**으로 상세 실패 장소가 은퇴되지 않음을 본다.
- (2) 조기 중단: khs.go.kr가 통째로 내려가면 fetcher가 ~4,000건(건마다 호출 단위 재시도)을 다 부른 뒤에야 asset 상한에서
  실패했다. 이제 누적 실패 > 50(절대 상한)에서 `KrHeritageDetailOutage`를 던지고 asset이 상한과 같은 분류의 `Failure`로 바꾼다.
- 리뷰 2인(정확성·운영) REQUEST_CHANGES 반영: 첫 판의 **연속 25건** 중단을 뺐다 — 실패는 몰려 난다(몇 초짜리 HTTP 200 점검·WAF
  page, 짧은 망 장애). 연속 문턱은 상한(50) 안이라 종전에 성공하던 월 1회 run을 재시도 없이 실패시키거나, 일시 장애면 step
  재시도 3회가 전량(~4,000건)을 다시 받게 한다. 전체 장애에서 아끼는 호출은 ~26건뿐(누적 규칙이 51번째에서 잡는다). 부재 은퇴
  스위치 상수도 뺐다 — 켜려면 급감 가드·`max_items` 절단 시 실패·drop entity 유지·geometryless 은퇴 상실 처리가 먼저라 상수 하나로
  "안전"해 보이면 안 된다(코드 주석에 전제 조건). 조기 중단 metadata의 상한 키는 `krheritage_detail_abort_threshold`로 분리.
- 확인: WSL venv에서 대상 시험만(격리 14·provider_fetchers·fetcher 계측 lint), ruff, `mypy --strict -p kortravelmap.dagster` 통과.

## 2026-12-03 — provider 핀 7종 drift guard 상향 + MOIS Phase A 업종 격리(브랜치 `chore/provider-pins-drift-guards`)

- 모든 python-*-api가 형식 변경 감지를 들였다(필드→별칭 표, `verified`, 모든 행 부재일 때만 실패, 미검증은 경고, 기본
  `raise`, `retryable=False`). Map 핀 9개 중 뒤처진 7개(khoa·visitkorea·knps·krforest·krheritage·mois·mcst)를 각 저장소
  기본 브랜치 머지 커밋으로 올렸다 — pyproject·ci.yml·표면 manifest(재생성)·provider-contract·CHANGELOG. `check_provider_pins_merged.py` 통과.
- CHANGELOG 대조: Map이 쓰는 public 시그니처 변화 없음(생성자에 `schema_drift` 추가뿐). Map 호출 지점 수정 없음.
- 결정: `warn`을 넘기지 않는다 — `warn`은 실측 필드만 바꾸고, 그것이 사라진 적재를 성공으로 내보내면 은퇴 snapshot이 깨진다.
  미검증 경로는 lib이 이미 경고만 낸다. 위험 잔여: krheritage 상세(1행 응답). 자세히 provider-contract §12.
- 열린 문제였던 MOIS `_sync_all_slugs` 비격리를 고쳤다: 업종 실패를 잡아 기록하고 계속, 절반 이상 실패하면 그 자리에서 멈춤.
- 리뷰 2인 REQUEST_CHANGES 반영: 격리는 `mois.MoisError` 계열·일시 오류만(환경 오류는 첫 업종에서 올림), 업종 실패가 있으면
  op은 성공분 반영 뒤 `Failure(allow_retries=False)` + run tag `…failed_slugs`(precheck `disabled_reason`에 표시), Phase B 직전
  `ensure_mois_source_db_fresh`는 하나만 실패해도 실패. feature 적재 경계에 `raise_terminal_if_provider_schema_drift`(형식 변경은
  step 재시도 없음). CI dagster 단계가 khoa·krforest·krheritage·mois도 설치. 잔여 위험(코드 없음): krheritage 상세 1행 응답,
  khoa 13필드 부산 표본 하나 — provider-contract §12.
- 소유자 결정으로 krheritage 상세 격리도 넣었다. 첫 판(목록 행으로 싣기)은 검증에서 결함이 나왔다 — `feature_id`에 법정동이
  들어가 원천 좌표 없는 장소(운영 ~1,338)는 상세 소재지 없이 법정동이 달라지고 id가 바뀐다(다음 정상 run이 되돌림). 고친 판:
  실패한 장소는 이번 run에서 싣지 않는다(적재가 부재 은퇴를 하지 않아 기존 Feature·값 유지), 빠진 수 > min(50, 2%)면 적재 전
  실패 — 일시 장애 과반이면 재시도 유지, 형식 변경·파싱 과반이면 재시도 없음. 상세 모델 `ValidationError`도 격리.
  KNPS `.prj` 확인: 대피소 425B·보호지역 143B·공원경계 435B — 빈 파일 없음.

## 2026-12-02 — 휴양림을 표준데이터 공개 파일로: krforest Open API 403(브랜치 `feat/krforest-recreation-file`)

- 소유자 결정: `feature_place_krforest_recreation_forests`는 krforest Open API `tn_pubr_public_rcrfrst_api`(Map 운영 키·
  라이브러리 키 모두 403 — 적재가 매번 실패) 대신 전국휴양림표준데이터 15013111 **포털 공개 파일**(서비스키 없음)을 쓴다.
  다운로드는 python-datagokr-api PR#28(`recreation_forest`, `PublicRecreationForest`, 실측 컬럼표 검증 — 식별 키 휴양림명·시도명,
  `INSTT_*`·관리기관명·면적은 형식 변경 검사 제외)이 맡는다 — `columList.json?pk=15013111` → `standard.json`(JSON, 테이블
  `tn_pubr_public_rcrfrst_svc`), 2026-12-02 실측 186행. krforest의 "휴양림 파일 결합"은 국립 휴양림 예약·홍보 파일이라 다른 dataset이다.
- 리뷰 2인 결정 반영(#28·#1606): 자연키 `휴양림명::시도명`을 정본화 — 시도는 지금 공식 이름(`core.venue_match.current_sido_name`,
  판정은 `sido_family` 하나), 운영 상태 `(휴장)`·`(임시 미운영)`은 이름에서 떼어 `facility_info.operating_status`. 경상남도 도청(6480000)
  재등록 행은 시군 행이 50 m 안·같은 시설 이름이면 뺀다(괄호 안 이름·포함 일치까지 — 괄호만 떼는 규칙은 15쌍 중 4쌍을 놓친다),
  같은 키는 기준일 최신(도청 맨 뒤·같으면 원문 정렬 JSON). 방화동 두 시설은 시설이 달라 둘 다 둔다. 입장료 없음 표기는 화면 `무료`.
- 부재 은퇴를 켰다(종전엔 없었다). 가드(10%)는 키 규칙 변경·의도한 거름이 만든 부재를 세지 않는다(`explains_absent`). prod(읽기
  전용) 183개 대비 첫 run: 이어지는 키 159, 새 키 8, 은퇴 24 = 키 변경 9 + 도청 14 + 이름이 바뀐 `두루웰자연휴양림::강원도` 1.
  값 변화: 전화·방문 안내가 처음 채워지고, 이어지는 키 중 `거제자연휴양림`만 구분 국유림→공유림(기준일 최신 행). 설계
  `docs/etl/forest-feature-etl.md` §2.1(키 표), 후속 `T-KRFOREST-FILE-DEPLOY`. codegraph 색인은 SQLite I/O 오류로 grep으로 봤다.

## 2026-12-02 — ADR-136 휴게소 유가 연결(0615 표준 코드)·휴게소 정체(transport 키)·관측(#1604)

- 원인: 휴게소↔유가가 `name::route::direction` 정확 일치라 운영 0건. 유가 `service_area_code2` = 0615 표준 코드(226/226).
- 연결 `link_rest_area_fuel`: 휴게소 214/215·유가 222/226, 파서 전·후 동일. `fuel_prices` 목록(PinVi 파서 선배포).
- 정체(소유자): transport와 같은 `name::route::direction`, 다르면 계약 위반, 같은 키는 격리. 파서 배포 때 한 번 바뀐다 —
  Valkey는 옛 id 별칭, PG는 재생성(재결박 장치 없음 — 짝 보고·UUID 짝 조회, 후속 REBIND). Valkey 버전은 데이터셋별.
- 관측: 유가 job `join_*`·하한 0.5·세대마다 첫 하한 미만만 빨강·failure sensor. 설계 `docs/etl/rest-area-fuel-link.md`.
- 재리뷰: PG 휴게소 적재에 부재 은퇴 추가(옛 키 퇴역), transport 3일 창 겹침에서 옛 `이름::::` 행 제거(연결 유지).
- 소유자 결정(재매핑): 큐레이션 항목을 새 휴게소로 옮기는 `kortravelmap.api.rest_area_identity_remap`(관리자 PATCH와
  같은 장부·절차, dry-run·멱등). legacy `f_*`는 옮기지 않는다(INSERT 전용 등록부).

## 2026-12-02 — 서울 책방 원천 호출을 `seoulgokr` 라이브러리로(소유자 결정, PR 열림)

- 소유자: 서울 열린데이터광장 호출은 python-seoulgokr-api를 쓴다. 라이브러리에 OA-21062(`TbSlibBookstoreInfo`)를 더했고
  (provider PR#2: `iter_bookstore_pages`, 열 누락 `SeoulBookstoreSchemaError`, 총계 대조 `SeoulBookstoreSnapshotError`),
  Map은 직접 HTTP·`RESULT.CODE`·`list_total_count`·행 정규화 코드를 지웠다. Map이 남긴 것은 빈 스냅샷 거절과 호출 경계 재시도다.
- 원천 행(`SeoulBookstore.raw`)을 종전 dialect로 넘겨 feature 신원 불변. 요청 수는 httpx request hook이 센다(라이브러리 재시도 포함).
- 행동 차이: 총계 전의 `INFO-200`·빈 페이지는 이제 실패(종전은 정상 종료로 봉인 가능), 열 누락은 run 실패, 연결 실패는 라이브러리 3회
  뒤 Map 경계 1회 더. 배포 이름이 `seoulgokr`라 핀도 그 이름이다 — 핀 정규식 둘을 넓혔다. 핀은 PR#2 main 머지 커밋 `dbfa7e6`.
- 리뷰 2인 반영: lib 내부 재시도 1(경계당 4시도), `ERROR-337` `failure_kind="quota"`, 계수 게이트 `"request"` hook만,
  핀 머지 여부 lint(`check_provider_pins_merged.py`), 못 읽는 `git+` 의존 lint, `defusedxml` 핀. 운영 606행 전수: 12열·정수·수 좌표.
- main(#1603) 병합 뒤 journal이 225,280 bytes를 넘어 §8에 따라 2026-11-22~23 절 6개를 `archive/journal-2026-11e.md`로
  원문 그대로 옮겼다(상대 링크만 재기준화 — 역변환이 원 구간과 바이트 일치함을 확인).

## 2026-12-02 — 위키백과: Wikipedia-API 범위 재검토 + 원천 형식 변경 감지(브랜치 `refactor/wikipedia-via-lib`)

- 소유자 지시 "위키백과 접근은 Wikipedia-API로". 확인 결과 `geosearch`·`extracts`는 이미 `AsyncWikipedia`다(#1587). 남은 직접 호출
  둘은 유지 — 라이브러리 0.16.0은 엔드포인트가 `{lang}.wikipedia.org`로 고정(Wikidata 불가), `prop=revisions` 없음, 모든 질의에
  `redirects=1`(넘겨주기 판정 불가). 호출별 표·근거는 설계 문서 §6a.
- 라이브러리 `geosearch`는 없는 `dist`를 0m로 읽는다(500m 반경 통과). 응답 hook이 라이브러리보다 먼저, 파서(`wbgetentities`·
  `info|revisions`)가 "필드 → 원천 키" 표로 검사하고 `WikimediaSchemaDriftError` → run `Failure`(건너뛰지 않음, 저장값 유지).
  요청 제목 누락·kowiki sitelink 없음·claim 구조 다름도 이제 실패(예전엔 조용히 "Wikidata 없음"). 정상 응답의 값 의미 변화 없음.
- 적대 리뷰 2인 반영(#1603): drift 범위를 엔드포인트별로 — 판정·extracts drift는 신선도(삭제·넘겨주기 정리)를 막지 않고 끝에서
  `Failure`, `info|revisions`만 신선도를 멈춘다. extracts가 넘겨주기를 따라가면 싣지 않음. hook을 client별로 나눠 라이브러리 요청
  모양이 바뀌면 fail-closed. 공개 식별자(제목·QID·feature_id)를 metadata에. 실응답 fixture 3개. 시험: unit 64·dagster 34.

## 2026-12-02 — 공개 상세 `transport_ref`: 공항·철도역·항구의 kor-travel-transport 조회 키(PR #1602, 리뷰 반영)

- ADR-135 §3(Map은 원천 조인 키를 공개 상세에 낸다): transport 기준정보 place의 상세(항공편·주차·역 시간표·운항 시간표)는
  PinVi 서버가 transport service export를 직접 부른다. PinVi는 장소를 `GET /v1/features/{id}`(`clients/kor_travel_map.py`
  `get_feature`)로 받는데 그 상세에 transport 키가 없었다(공항은 `icao_code`뿐, 역의 노선별 key·code는 operator 전용 raw에만).
- 공개 상세 최상위 `transport_ref`(`kind` 판별 union, `dto/transport_ref.py`): 공항 `iata_code`·`icao_code`, 역
  `anchor_identity_key` + `lines[]{identity_key(transport 형식 `|` 유지), source, operator_name, line_name, station_number,
  KRIC operator/line/station_code}`(좌표 있는 행만), 항구 `port_key`(`{source}:{port_id}`)·`source`·`port_id`. 저장은
  `facility_info["transport_ref"]`(PlaceDetail typed 검증, visitor_info 방식), 공개 상세는 떼어 최상위로(facility_info에서 뺌).
- 기존 행: 변환기가 같은 값을 raw에도 실어 payload hash가 바뀐다 → 다음 정기 적재(역·항구 주 1회, 공항 월 1회)가 한 번 다시
  쓴다. migration·backfill 없음. 통합 시험이 "키 없는 옛 행 → 다음 적재가 재기록 → 같은 payload 재적재는 불변"을 고정.
- 리뷰 2인(둘 다 APPROVE_WITH_CHANGES) 반영: 문자열 상한을 transport 열에 맞춤(400 — 역번호 String(80)·항구 ID String(120)·코드
  Text), 선택 칸 `""` → None, 노선 상한 256, 형식이 틀린 ICAO는 None(IATA는 엄격). 설계 문서에 job 이름·GEO_HEAVY 대기·확인 방법,
  `fuel_station` kind를 두지 않는 이유, 운영자 override로 위조 키가 공개될 수 있는 한계와 후속 `T-TRANSPORT-REF-OWNED`.
  rebase 때 journal 충돌 잔재(diff3 표식)도 걷었다.
- 계약: OpenAPI user·full-admin 재생성(service 불변), types 2곳(openapi-typescript 7.13.0), user-client 별칭·단언,
  openapi-diff·consumer-rollout 지문·frozen bytes. 설계 `docs/etl/transport-reference-places-etl.md` §transport 조회 키,
  `docs/etl/krairport-feature-etl.md` §4. ADR 아님(ADR-135 §3의 기능 단위 설계).

## 2026-12-02 — ADR-135 보강: 기본 화면 값은 겹쳐도 Map Valkey에 둔다(소유자)

- 소유자: 사용자가 열지 않아도 늘 보이는 기본 화면(지도 마커·가격 라벨, 카드·팝업의 간단한 날씨, 날짜 옆 날씨, 주유소 현재가)의 값은
  원천과 중복이어도 Map Valkey에 남긴다. 직결은 열어 보는 깊은 상세만. weather는 자체 Valkey를 두고 상세 export를 낸다.
- 운영 Map Valkey 실측(2026-12-02): 67.6MB/1GB(peak 115MB) — weather 38.8MB(daily_summaries 18.3·short 10.5·current 5.9),
  transport 29.8MB(fuel_stations 28.3 중 옛 세대 8개 약 7MB가 정리되지 않고 남음).

## 2026-12-02 — ADR-135: transport·weather 원천 상세는 PinVi가 원천에서 직접 읽는다(소유자 정책)

- 소유자 정책: transport·weather가 원천인 장소 상세 정보는 Map을 거치지 않고 PinVi 서버가 원천 service export에서 직접 얻는다.
  Map은 장소 카탈로그·지도 표면(ADR-114 Valkey 레이어 그대로)과 원천 조인 키(오피넷 ID·IATA·transport 역/항구 키)를 낸다.
- ADR-114 상태 줄에 부분 대체를 적고 README 목록·integration-map을 고쳤다. PinVi ADR-086이 소비자 쪽 결정이다.
- 진행 중: transport #322(주유소 가격 분포 export), Map `feat/transport-place-key-public`(조인 키), PinVi 주유소 상세 직결.
  옛 Map 중계 브랜치 `feat/fuel-price-distribution-proxy`는 쓰지 않는다.

## 2026-12-01 — ADR-113·120 상태 확정: proposed → accepted(소유자 결정)

- ADR-120(transport 기준정보 place): 해제 조건 "첫 적재 실측"이 충족됐다 — 운영 원천 철도역 1,236·항구 137·휴게소 215·공항 15행,
  장소 기차역 553·지하철역 688·여객선터미널 137, 서울역·부산역·강릉역 기차역 분류, 주간 schedule 11-15·22·29 연속 성공(읽기 전용 실측).
- ADR-113(스트리밍 적재 spool): 문서 조건 "머지 때 accepted"는 #1350으로 충족됐는데 상태 줄을 놓쳤다. 상위 `T-LOAD-LOCK-WAIT`는
  배포 뒤 잠금 대기 실패 집계(11-10 주차장 FAILURE 원인 포함)를 남기고 닫는다 — 이번에 닫지 않는다.
- 설계 문서 머리의 옛 상태 줄은 기록이라 두고 "상태 갱신" 줄을 더했다. README 목록 행·resume 대기 줄도 고쳤다.

## 2026-12-01 — ADR-093·117·118 상태 확정: proposed → accepted(소유자 결정)

- 소유자가 "accepted로" 확정했다. 세 ADR의 상태 줄과 `docs/adr/README.md` ADR 목록 행을 accepted로 바꿨다.
- 따라 고친 곳: ADR-007 상태 줄(DB major는 ADR-118이 대체), `docs/resume.md` 소유자 결정 대기 줄, `docs/tasks.md` T-PG18-CI 설명.
  설계 문서(`docs/architecture/`)의 상태 줄은 머리 안내대로 옮긴 날 기준 기록이라 그대로 둔다. 과거 보고서·원장 기록도 그대로.

## 2026-12-01 — ADR-134 Map PR-1 적대 리뷰 2인 반영(A: APPROVE_WITH_CHANGES, B: REQUEST_CHANGES)

- 원장 상한: `docs/tasks-acceptance.md`가 225,868 B로 상한(225,280 B)을 넘어 CI가 빨갰다. 닫힌 `T-VN-D2-RESIDUE` 절을
  `archive_task_ledger_section.py --apply`로 옮겼다(→ 223,095 B). `T-MAP-02`는 본문 상대 링크 때문에 도구가 거절했다.
- SQL(리뷰 A): (kind, 접두) 연결 검사는 통계가 없어 단일 kind 분류 선택자의 추정을 ~200배 낮췄고 items 경로가 candidates
  CTE를 행마다 다시 훑었다. 짝 검사를 `cat_pair_keys`·`excl_pair_keys`로 떼어 짝 집합이 kind × 접두 곱과 다를 때만
  채운다(리뷰 제안 "kind·접두가 둘 이상일 때"보다 넓게 생략하되 의미는 같다 — 바인드 모형 단위 시험이 모든 kind ×
  카탈로그 코드에서 본다). kind 전체 제외는 `excl_whole_kinds`(`kind <> ALL`)로 — 접두 배열의 `''`를 없앴다. 바인드 여덟.
  통합 시험: 분류 선택자 5종 행 추정이 실제의 10배 안, 대조군(짝 검사 강제)은 10배 넘게 낮다. tier-1 perf gate에 선택자
  hot query 4건.
- 계약(리뷰 B): `meta.feature_match`가 모든 응답에 `null`로 실려 "응답 값 불변" 주장과 어긋났다 — `exclude_if`로 값이
  없으면 키를 생략한다(다른 None meta는 그대로). 25자 상한(원문 미반환), 개수 상한 `details.parameter`, 422 설명 키,
  clusters match echo·main 모양 시험. OpenAPI 3종·types 2곳·지문을 origin/main 판 위에 다시 적용했다. user-client
  `FeatureMatchMeta` 별칭·`_MetaHasFeatureMatch`.
- 정정: 앞 절의 "별도 문서 PR이 손보는 중"은 틀렸다 — ADR 범위 문서 작업은 브랜치 `docs/adr-scope*`에 있고 아직 PR이
  아니다. README 규약 문구(188행)는 그 작업이 통째로 다시 쓰므로 이 PR에서 건드리지 않는다.
- 측정 스크립트(스크래치)에 generic plan 절(`force_generic_plan` + `PREPARE`/`EXPLAIN (ANALYZE, BUFFERS) EXECUTE`)을 더했다.
- 로컬: WSL docker의 기본 bridge `docker0`가 메모리 압박 사건 뒤 사라져 testcontainers가 못 떴다 — daemon 재시작 없이
  `docker0`(172.17.0.1/16)를 다시 만들어 복구했다.

## 2026-12-01 — ADR-134 in-bounds 선택자 `match`·`exclude` Map PR-1 구현(브랜치 `feat/feature-match-selectors`, 미푸시)

- 설계 노트(적대 리뷰 2인 두 차례 승인)를 그대로 구현했다. 정본은 새 설계 문서
  [`architecture/feature-match-selectors.md`](architecture/feature-match-selectors.md)와 한 쪽 ADR-134.
- 술어 조각 `_feature_match_filter_sql`을 `_bbox_attribute_filter_sql`에 넣어 items 두 변형·cluster 네 갈래가 한 조각을 쓴다.
  갈래별 바인드 가드·컬럼 먼저 접두 검사·NULL-safe exclude. `feature_match_binds()`(일곱 키, 기본 전부 NULL)를 직접 바인드
  호출자 여섯 곳(설계 노트가 찾은 대로 — R3이 적은 넷 + `test_in_bounds_completeness`·`test_public_features_view`)에 펼쳤다.
  cluster 갈래 판정은 실효 kind(옛 kind, 없으면 match kind)로.
- 시험: unit(파서·카탈로그 순회 접두·builder 불변식 6·바인드 이름=helper 키·갈래 판정), API(422 details·두 모드 echo·혼용
  422·옛 동작), integration(의미표 13행에서 items 두 변형 = Python 참조 구현 = 읍면동 cluster membership, ST_Intersects 호출
  수로 point 전용 갈래, **선택자 없는 요청의 EXPLAIN 전체 = 조각을 뺀 SQL** — items 두 변형·cluster 두 판 × 옛 kind×4/없음).
  `test_cluster_rollup_equivalence`·`test_in_bounds_completeness`를 선택자 판으로 넓혔다.
- 로컬 CI 동등(python:3.13 컨테이너): ruff·mypy --strict(main·api)·lint-imports 통과, 관련 unit·API·integration 묶음 통과,
  OpenAPI `--check` 통과. types 두 곳은 잠금 파일 판 openapi-typescript가 main 산출물을 바이트 그대로 재현함을 먼저 확인하고
  재생성했다. 계약 지문(openapi-diff·consumer-rollout) 재고정.
- 측정 게이트(설계 §5)는 아직이다 — n150 읽기 전용 psql 스크립트를 PR 본문에 첨부할 예정(빈 DB에서 실행 검증만 함:
  (0) 계획이 main과 동일). 소비자 쪽(PinVi PR-2a 재vendor·PR-2b 칩)은 PinVi 저장소 일이다.
- 해석으로 정한 것: 카탈로그 코드 번호 변경·삭제 절차(설계 §3의 3단계)는 설계 노트가 "설계 문서에 적는다"고만 해
  consumer-rollout 관례로 채웠다. `docs/adr/README.md`의 "새 ADR 작성 규약" 문구(옛 6절 형식)는 ADR 범위 문서 작업(브랜치
  `docs/adr-scope*`, 아직 PR 아님 — 아래 리뷰 반영 절에서 정정)이 규약 전체를 다시 쓰는
  중이라 이 PR에서 고치지 않았다.

## 2026-12-01 — ADR 범위 재정리: ADR에는 중요한 설계 결정만 남긴다(ADR 목록 92 → 56)

- 소유자 지시(2026-12-01): ADR에는 시스템 전반에 영향을 주고 되돌리기 어려운 아키텍처 결정만 기록하고, 세부 구현은
  설계 문서·API 명세·runbook·PR로 보낸다 — "adr 자체를 중요한 설계 결정만 남겨". 적대 리뷰 2번을 거친 규칙서 v2(축 규칙 →
  세 질문 → 거울 ADR, 선례 표)로 ADR 92건을 하나씩 판정했다. 묶음 10개(시범 125~133 + m1~m9)가 따로 작업했고 이 브랜치에
  차례로 cherry-pick했다 — 묶음마다 "원문 이동"(R100만) 커밋과 "결정만 남긴 ADR·안내" 커밋이 있다.
- 결과(2차 리뷰 반영 뒤): KEEP 16 · SLIM 38 · SLIM-SUPERSEDED 2 · RELOCATE 36. ADR 목록 92 → 56건, `docs/adr/`의 ADR 파일
  합계 1,001,466 → 176,820 B(README 32,122 → 33,904 B). 번호 색인 41 → 77(종전 이관 41 + 이번 36). ADR-001~133이 목록 ∪
  색인에 정확히 한 번씩 있다.
- 세부가 간 곳(76건): `docs/architecture/` 55 · `docs/etl/` 14 · `docs/archive/` 7(대체된 005·062·072·076·078·079·094). 원문은
  요약·다듬기 없이 통째로 옮겼다(바뀐 것은 제목 줄·머리 안내·재기준화한 링크뿐). SLIM은 ADR을 맥락/결정/검토한 대안과
  트레이드오프/결과 네 절로 새로 쓰고 "설계 문서" 줄로 원문을 가리킨다. **번호와 절 제목은 그대로다** — 코드·문서의
  `ADR-NNN 결정 N`·`§N` 인용은 설계 문서의 같은 번호를, 목록에 없는 번호는 README 번호 색인이 가리키는 문서를 뜻한다.
- 통합 때 소유자 판정 둘: **ADR-037 → KEEP**(소유자 예시의 "상태 관리 아키텍처" — 묶음이 옮긴 파일을 이동만 커밋으로
  되돌리고 base 원문과 바이트 같게 복원). **ADR-101 → RELOCATE**(봉인 제거 결정은 ADR-102가 제목·결정으로 싣고, 남는
  것은 migration graph를 baseline 하나로 접은 작업 방식 — slim ADR을 지우고 옮긴 문서를 relocate-live(현행 정본
  ADR-102와 그 설계 문서)로, ADR-102 관계 줄에서 101을 뺐다). 그리고 ADR-115에 원문 §6의 읽기 일관성 규칙(여러 SELECT로
  된 API 응답은 한 DB image를 본다)을 넷째 결정으로 더했다 — 모든 라우터를 묶는 구조 불변식인데 다른 ADR에 없다.
- README를 새로 썼다: 규약(ADR에 쓰는 것과 쓰지 않는 것 — 축 규칙·세 질문, 세부의 자리, 번호 인용, 옮긴 결정의 효력,
  새 ADR 틀) + ADR 목록 + 번호 색인. 다음 후보 = ADR-135(ADR-134는 진행 중인 PR이 예약). 상태 칸은 각 ADR의 상태 줄에서
  손으로 맞췄다(생성 도구가 "머지되면 accepted" 같은 구절을 accepted로 읽었다). 이 재정리 전 색인은
  `git show e80639d59:docs/adr/README.md`.
- 참조 정리: 옮겨져 없어진 경로·anchor를 가리키던 링크를 재기준화했다(ADR-115 §11 anchor 셋, 096·076·079·089·101·108·
  116·130·131 — archive·resume·tasks-done은 링크만). 새 ADR 관계 줄에서 목록을 떠난 번호를 뺐다(10건). relocate-live
  안내가 "현행 정본"으로 가리키는 문서(mois-license §13, tourapi 세 ETL, khoa-beach, standard-data, rest-api·
  integration-map의 ADR-119 절, dev-environment §10.9)의 머리말을 맞췄고, 옮긴 번호를 "ADR에 있다"고 적은 문장
  (CLAUDE.md·integration-map·tasks·tasks-acceptance·wikipedia runbook의 "ADR을 개정한다" 등)을 고쳤다. 낡은 인용
  ADR-022 → ADR-054, 이 작업 전부터 틀린 C6c fixture 번호 ADR-086 → ADR-084.
- 지침: AGENTS.md 지시 우선순위(번호 색인에 accepted로 적힌 옮긴 결정도 같은 구속력 — 충돌하면 멈추고 묻는다)와 체크리스트,
  agent-guide.md §3·§7(짝 문서), SKILL.md §5, data-model.md §12·category.md·provider-contract·external-apis 등의 "변경은
  ADR 동반"을 "아키텍처 결정이면 ADR, 그 밖은 설계 문서"로. SKILL.md §4 28번은 묶음 보고서의 "개발 규칙 후보" 가운데
  모든 PR이 지킬 17개를 옮긴 문서로 링크한다(규칙 문장은 복제하지 않음). static zero gate `_TOMBSTONE_PROSE`에 옮긴
  063·083·092 원문의 다섯 쌍을 등록했다.
- 2차 적대 리뷰(판정·내용 REQUEST_CHANGES, 무결성 APPROVE_WITH_CHANGES — 원문 92건 보존) 반영: 판정 조정 SLIM 020·075·107·
  123, SLIM-SUPERSEDED 005·072, RELOCATE 094·120·128(128의 철회 영속 결정은 ADR-133으로), 070은 상태 줄만 "부분 대체
  ADR-086". 새 ADR의 사실 오류·누락을 원문에 맞춰 고쳤다 — 115(117 뒤 살아 있는 불변식으로 다시 쓰고 읽기 일관성의 예외·
  단서), 126(460이 루틴 둘을 고쳤다, 관광사진 예외)·133, 074(공용 command 저장소 결정 복원), 092·125·114·048·111·121, 압축된
  글머리표(063·081·088·097·114). 효력 문구를 PinVi와 같은 뜻으로(README 규약·AGENTS.md·SLIM 안내 첫 줄 38건), SKILL §4
  #13·#14와 #28 포인터, dev-environment §10.9 Node·npm 자리 목록. 117·118 상태(proposed → accepted)는 소유자 결정이라 두었다.
- 검증: `verify_map.py`(합본 매니페스트 92행)의 남은 오류 10건은 이번에 옮겨진 대상을 가리키도록 고친 링크 9건(archive
  076·079·094, 설계 문서 098·102·111 — 도구는 옛 대상과 같은 파일이기를 요구한다)과 KEEP ADR-070의 상태 줄 변경 1건이다. `linkcheck.py --anchors`는
  base 18줄 외 0(Windows·WSL). doc lint(python:3.13 컨테이너 `pytest tests/lint tests/unit/test_docs_archive_links.py`)와
  `check_task_ledger_deletions.py` 통과.
- 남은 것: 리드 검토 → PR → `gh pr merge --merge`(squash하면 rename 이력이 사라진다). 이 PR이 머지될 때까지 새 ADR PR은
  미룬다. 묶음 보고서의 "원문에서 발견한 낡은 내용"(ADR-113·117·120 상태 줄, SKILL §4 #13·#14 등)은 고치지 않았다.

## 2026-12-01 — live e2e 정합성 드릴다운: 최신 severity WARN을 "경고"로 기대

- 2차 배포 뒤 첫 `consistency_dedup_refresh`(#1591)로 F1이 343 → 0이 되어 최신 consistency report가 처음으로 `WARN`이 됐다.
  n150 읽기 전용 live 실행에서 `ops-consistency-drilldown-roundtrip.live.spec.ts`의 "Latest severity" 단언이 `WARN` 글자를 찾다가
  실패했다(3 passed·1 failed·1 did not run). 화면은 `consistency-client.tsx`의 `severityStatus()`가 `WARN`을 `warning`으로 접어
  (M28: enum raw 렌더 금지) `statusLabel("warning")`="경고"를 그린다 — spec의 라벨 표만 그 접기를 따라가지 못했다(지금까지 최신이
  늘 `ERROR`라 드러나지 않음). 라벨 표에 `warn`·`warning` → "경고"를 더했다. 화면·API는 그대로.
- 같은 실행의 나머지: `dedup-reviews-eligibility` 5 passed·1 skipped(자동 병합 점수대 행 없음 — 설계대로 경고 skip),
  `reviews` 171 passed, `features-detail` 259 passed.


## 2026-12-01 — #1591 리뷰 2차 Low 정리 — 최고점, 자동 병합 점수대, 회귀 상한, live e2e skip

- 판정 둘 다 "머지 가능(최종 rebase 후)". 머지 전 Low를 같은 브랜치에 반영. rebase(463~467 뒤)는 부모 지시 대기 — main에
  #1587(463)이 들어와 PR이 CONFLICTING이라 CI는 돌지 않고, 로컬 CI 동등 실행만 했다.
- N1: `previous_total_score`·`score_changed_at`(0.01 변화에도 덮임)을 `peak_total_score`·`peak_scored_at`(pending 동안 최고점,
  upsert·재채점이 `GREATEST`로만 올림, CHECK 최고점 ≥ 지금 점수)로 바꿨다. 하락 문턱으로만 덮는 안은 여러 날의 작은 하락
  누적을 놓쳐 버렸다. 468은 pending 행의 최고점을 그때 점수로 채우고 시각은 NULL. refresh upsert 경로 하락도 보고한다 —
  upsert 문장의 `prior` CTE(같은 snapshot의 갱신 전 점수)로 `DedupQueueResult.regressions`를 만들고, 재채점 op가 두 경로를
  `path`로 합친다. 문턱은 `core.dedup.DEDUP_SCORE_REGRESSION_POINTS` 하나(F7과 공유).
- 회귀 상한: op metadata `regressions`는 하락 폭 상위 100건, `regression_count`(·`_by_path`)는 전체. 이미 잘린 refresh 목록과
  합쳐도 상위 100건은 정확하다(각 부분 상위 100의 합집합 안).
- N3: `include_auto_merge=false` 규칙 행이 85점 이상이 되면 `below_threshold`("대개 거절")가 아니라
  `auto_merge_band_excluded`(UI "자동 병합 점수대", 강한 중복 — 상세 비교 뒤 대개 병합). 밴드만 넣으면 `auto_merge` 후보일
  때만이고 반경 밖이면 여전히 미달. 468 CHECK·모델·API enum·types·UI 필터·runbook 갱신.
- live e2e: 판정마다 test 하나, 그 판정 행이 없으면 경고 annotation + skip(빈 목록으로 통과하지 않는다). seed SQL·정리는 spec
  머리 주석. 실 API 스택으로 두 번 실행 — 다섯 판정 모두 심으면 6 passed(setup 포함), 하나를 빼면 5 passed·1 skipped(경고 출력).
- N2(빈 snapshot이 MCST 판정을 지워 F1 면제가 사라짐)는 `T-F1-THEME-EMPTY-SNAPSHOT`으로 등록만.
- 2차 체인(#1583·#1588·#1587·#1584~#1586, 463~467) 머지 뒤 main `04880d72` 위로 rebase(세 커밋을 하나로 합쳐 한 번에).
  `down_revision = 467_tourapi_durunubi_dataset`, receipt head CHECK = 467의 목록 그대로 + 468. 생성물은 생성기로 다시 만들었다 —
  migration graph(`generate_application_migration_graph.py --write`), head-schema(`KTM_WRITE_HEAD_SCHEMA=1`), OpenAPI 3종(admin만
  달라짐), admin·user-client types(변화 없음), 계약 지문(main 판에 이 PR의 revision·admin schema_changes 3건·blocking_reason
  문장만 더함 — 앞선 PR 문장 보존). forward-only 목록에 468. 코드 충돌은 sibling refresh 하나(main이 반경·match를 더함 →
  진입 규칙도 그 반경·match로).
- journal이 rebase 뒤 226,844 B로 §8 상한 225,280 B를 넘어 2026-11-19~21 완전한 절 11개를
  [journal-2026-11d.md](archive/journal-2026-11d.md)(25,019 B)로 옮겼다. 상대 링크만 `../`로 재기준화했고 역변환 본문이 원래
  구간 24,777 B와 바이트 일치함을 확인했다. live에는 제목 stub을 남기고 인덱스 표에 행을 더했다(226,844 → 204,369 B).

## 2026-11-29 — 다중 원천 Feature의 base는 대표 원천만 쓴다(ADR-133, alembic 462)

- 결함(리뷰 확인): `apply_provider_feature_field_patch`가 base ledger를 field마다 마지막 쓰기 승리로 갱신했다 — 대표 원천
  (ADR-125)·master 여부를 보지 않았다. 460은 override↔원천 `visitor_info`만 정했다.
- prod 읽기 전용 실측(n150, 2026-11-29): 다중 primary Feature 817(박물관 표준 341·국가유산 283·표준 관광지 141·MOIS 51·
  해수욕장 1), 비대표 primary 연결 819. **비대표 claim이 그 Feature를 가리키는 것 1개**(해수욕장 대표 Feature에 TourAPI
  관광지 claim — base 전부가 TourAPI 값, 결함이 실제로 일어난 1건). 818개는 claim이 병합 loser(728 retired·suppressed,
  loser에 연결이 다시 생겨 관측이 loser에만 쌓임) 또는 연결 없는 claim(90) — 병합된 원천의 갱신은 master에 닿지 않았다.
  claim은 INSERT 전용이라 병합이 연결만 옮긴다.
- 설계(ADR-133): ① procedure gate — 대표가 따로 있으면 base·effective 대신 원천별 보조 관측
  `feature.feature_secondary_source_fields`에 병합(`o_applied_field_count = 0`, revision 불변). 대표 경로는 먼저 밀려나는
  원천의 base 값을 보조 관측으로 옮긴다. ② 규칙에 철회(461)를 더함 — 철회되지 않은 primary 먼저, `withdrawn_at` 유무 변화는
  행 trigger. ③ 대표 교체 시 행 trigger가 재투영 대기열에 넣고 P를 쥔 writer(적재·재관측·은퇴·병합)가 끝에서 비움(보조 관측 →
  없으면 그 원천이 base를 쓴 다른 같은 kind Feature; record가 head·dataset 활성일 때만). 처음엔 deferred constraint
  trigger로 commit 직전에 했으나 전역 잠금 순서 lint가 "행 잠금 뒤 P"를 잡았다 — P 없는 경로면 실제 교착 순서라 대기열로
  바꿨다. ④ Python fan-out — claim Feature에 쓴 관측을 그 원천이 primary로
  붙은 다른 Feature에도 보낸다(병합 master가 관측을 받음). ⑤ 462 배포 정리(비대표 보조 관측 채우기·철회 대표 재계산·섞인
  base 재투영). 보조 방문 안내 공개는 #1587 `visitor_info_supplements` 머지 뒤 후속 `T-SECONDARY-VISITOR-INFO`.
- migration 462(`apply_provider_feature_field_patch` 461 head 본문 SHA 고정 바늘 둘·timeout min(prior,cap)·새 함수 PUBLIC
  실행권 회수·state owner 권한 부여·trigger 5초 잠금). 426 본문 고정 시험 둘은 `_rev462.py`로 바늘을 얹는다.
- 시험(실제 PG): 원천 하나 불변·비대표 관측이 base를 바꾸지 않고 보조 관측(visitor_info 포함, field 병합)·대표 연결 삭제 →
  commit 재투영·철회 → 살아 있는 원천으로, 해제 → 되돌림(#1575)·fan-out(loser claim → master, 대표면 base)·병합(더 오래된
  loser 원천 → base가 loser 값, master 값은 보조)·migration 461→462 섞인 master 정리.
- 전체 integration(로컬 1,920건)에서 notice 재조정 4건이 깨졌다 — 공유 notice Feature의 `valid_end_time`을 그 scope 원천
  명의로 써서 비대표면 보조 관측으로 빠졌다. 종료 시각은 모든 계보로 계산한 Feature 수준 결과라 대표 원천 명의로 쓴다.
- 남은 것: 대표의 dataset이 비활성이면 base가 굳는다(규칙에 dataset 활성 미반영). 비대표 원천의 좌표 보강
  (`coord_backfill`)은 보조 관측만 갱신한다.
- rebase(2026-11-30, `770cef68` 위 — #1577·#1581·#1582·#1590): 충돌은 문서뿐(ADR-126 개정 절 순서·CHANGELOG·journal·
  resume·tasks). 코드·462 본문은 그대로 — main head가 461이라 번호·`down_revision` 불변, 계약 지문(OpenAPI·openapi-diff·
  consumer-rollout) 변화 없음. ADR-133 본문의 "ADR-129(#1587)"는 열린 PR 번호가 정해진 뒤의 ADR-131(위키백과)·
  ADR-130(관광사진 #1584)으로 바로잡았다. 지운 `pet_policy`가 옛 비대표 관측(payload 그대로)에 남아도 공개 경로가 없고,
  후속 공개 때 `PlaceVisitorInfo`로 읽으면 #1590 읽기 shim이 버린다.
- 같은 rebase에서 journal이 226,845 B로 §8 상한 225,280 B를 넘어(main 222,706 B + 이 절) 2026-11-11~18의 완전한 절
  26개(live 맨 아래 연속 구간 31,282 B)를 [journal-2026-11b.md](archive/journal-2026-11b.md)(31,542 B)로 원문 그대로
  옮겼다. 상대 링크 3개만 `../`로 재기준화했고, 역변환한 본문이 원래 구간과 바이트 일치함을 확인했다. live에는 제목
  stub을 남기고 인덱스 표에 행을 더했다(226,845 → 200,000 B, 이 줄 제외).

## 2026-11-29 — resume 2026-10-01~16 완료 절 34개 아카이브 분리(220 KiB 상한 여유 회복)

- `docs/resume.md`가 221,974 B로 상한(225,280 B, `docs/tasks-rule.md` §8)까지 약 3.3 KB만 남아, 2026-10-01~16의 완전한 절
  34개를 [resume-2026-10a.md](archive/resume-2026-10a.md)(40,785 B)로 원문 그대로 옮겼다. 상대 링크 7개만 `../`로
  재기준화했고, 역변환한 본문이 원래 구간 40,515 B와 바이트 일치함을 확인했다. live에는 제목 stub을 남기고 인덱스 표에
  행을 더했다. 221,974 → 188,307 B(여유 약 37 KB). 2026-10-17 이후 절과 상단 현행 절은 그대로다.
- 코드·OpenAPI·migration 변경 없음.

## 2026-11-27 — 소유자 결정 4건 기록·journal/acceptance 다음 경계 분리

- writer-drain restore(#1558 뒤 남은 결함, 2026-11-25 절): restore가 pause 때 멈춘 sensor를 Dagster 1.13 `startSensor`로
  다시 켤 뿐 sensor마다 이전 상태·cursor를 복원(코드 기본 RUNNING이면 `reset*`)하지 않는다. 소유자 결정: 지금은 고치지 않고
  백로그에만 둔다 — `T-WRITER-DRAIN-RESTORE`(tasks.md, 해제 조건은 acceptance 같은 ID).
- 공용 PG role 연결 상한 overcommit: role별 연결 상한의 합이 instance 용량을 넘는다(Dagster 공용 role 60, 비-superuser
  용량 97). 소유자 결정: 그대로 두고 관찰한다.
- `EXPORT_SOURCE_INCONSISTENT` 재시도: 현재 동작(2026-11-24 절 — 상태 job 다음 tick, 반복되면 경보)을 유지한다.
- Map `main` ruleset 필수 check(2026-11-27 설정): `pytest (Python 3.11)`·`(3.12)`·`(3.13)`·`pytest integration (PostGIS,
  pg18)`·`pytest fixture replay`. 문서만 바꾼 PR도 이 check가 통과해야 머지된다.
- journal이 224,568 B로 §8 상한 225,280 B에 닿아 2026-11-02~12의 완전한 절 59개를
  [journal-2026-11a.md](archive/journal-2026-11a.md)(43,713 B)로 원문 그대로 옮겼다. 상대 링크 5개만 `../`로 재기준화했고,
  역변환한 본문이 원래 구간 43,448 B와 바이트 일치함을 확인했다. live에는 제목 stub을 남기고 인덱스 표에 행을 더했다.
- `tasks-acceptance.md`도 225,258 B라 새 절이 들어가지 않았다. 닫힌 절 `T-VN-39-D2-FIXTURE`·`T-GR-00`을
  `scripts/archive_task_ledger_section.py --apply`로 옮겼다(체크박스 222건 다중집합 보존 검산 통과, 225,258 → 219,794 B).
  같은 도구는 `T-MAP-02`(상대 링크)·`T-FE-MOCK-FLAKE`(fence 경계)를 거절했다.
- 코드·OpenAPI·migration 변경 없음.

## 2026-11-27 — 대표 원천을 쓰기 시점에 유지(ADR-125, alembic 459, T-READ-13)

[완전한 원문](archive/journal-2026-11g.md)은 크기 상한에 따라 분리했다.

## 2026-11-27 — 관리자 feature 목록 정렬 지연(kind·provider·issue_count 12~39 s)

[완전한 원문](archive/journal-2026-11g.md)은 크기 상한에 따라 분리했다.

## 2026-11-25 — Map 읽기 전용 live 스펙 drift 정비(운영 최종 e2e 후속)

[완전한 원문](archive/journal-2026-11g.md)은 크기 상한에 따라 분리했다.

## 2026-11-25 — writer-drain sensor GraphQL을 Dagster 1.13 스키마에 맞춤

[완전한 원문](archive/journal-2026-11g.md)은 크기 상한에 따라 분리했다.

## 2026-11-24 — transport export 계약 정렬(#1542 후속): `EXPORT_SOURCE_INCONSISTENT` 상태 job 다음 tick, 주유소 27.5시간

[완전한 원문](archive/journal-2026-11g.md)은 크기 상한에 따라 분리했다.

## 2026-11-24 — 관리자 프런트 ui 0.2.6(VirtualTable 선택 칸 44px) 채택과 dedup 선택 칸 e2e

[완전한 원문](archive/journal-2026-11g.md)은 크기 상한에 따라 분리했다.

## 2026-11-24 — 상태 적재 job: 상류 미준비는 건너뜀·나이로 판정, weather export 읽기 줄 세우기 (감사 §4 #9)

[완전한 원문](archive/journal-2026-11g.md)은 크기 상한에 따라 분리했다.

## 2026-11-24 — 공용 run 큐 우선순위 `dagster/priority`(수집 실패 감사 §2.6 #9·§4 #13)

[완전한 원문](archive/journal-2026-11g.md)은 크기 상한에 따라 분리했다.

## 2026-11-24 — Map Dagster freeze 도구 리뷰 후속 2차(#1552 리뷰)

[완전한 원문](archive/journal-2026-11g.md)은 크기 상한에 따라 분리했다.

## 2026-11-24 — Map Dagster freeze 도구 리뷰 후속(#1541)

[완전한 원문](archive/journal-2026-11g.md)은 크기 상한에 따라 분리했다.

## 2026-11-24 — 큐 요청 재발행 후속: 상한·종결 후처리·실패 run 표시(#1544 리뷰, PR #1551)

[완전한 원문](archive/journal-2026-11g.md)은 크기 상한에 따라 분리했다.

## 2026-11-24 — live topic revision을 commit 직전에 올림·10-22 큐 상황 전체 재현(alembic 458)

[완전한 원문](archive/journal-2026-11g.md)은 크기 상한에 따라 분리했다.

## 2026-11-24 — Map Dagster 전체 freeze 도구·미기동 schedule 6개 활성 반영(수집 실패 감사 §4 #10·#11)

[완전한 원문](archive/journal-2026-11f.md)은 크기 상한에 따라 분리했다.

## 2026-11-24 — import job event clock을 slot으로 나눔(감사 §1.2·#1544 남은 구조 문제, alembic 457)

[완전한 원문](archive/journal-2026-11f.md)은 크기 상한에 따라 분리했다.

## 2026-11-24 — 큐 요청 일시 실패 재발행·상한과 실패 원인 기록(감사 §4 #15·§1.3 P1, alembic 456)

[완전한 원문](archive/journal-2026-11f.md)은 크기 상한에 따라 분리했다.

## 2026-11-24 — 다건 호출 provider 호출 단위 재시도·쿼터 결과 코드 분류(감사 §4 #15·§1.3 P0/P1)

[완전한 원문](archive/journal-2026-11f.md)은 크기 상한에 따라 분리했다.

## 2026-11-23 — R4 전환 계획 제외 옵션: 정밀도 미달 쌍을 계획 파일을 고치지 않고 뺀다

[완전한 원문](archive/journal-2026-11e.md)은 크기 상한에 따라 분리했다.

## 2026-11-23 — 관리자 프런트 ui 0.2.5(입력·선택 컨트롤 focus 정본화)와 Map 덧대기 제거

[완전한 원문](archive/journal-2026-11e.md)은 크기 상한에 따라 분리했다.

## 2026-11-23 — 파이프라인 필터 e2e 간헐 실패: 화면이 router의 늦은 `searchParams`를 읽었다

[완전한 원문](archive/journal-2026-11e.md)은 크기 상한에 따라 분리했다.

## 2026-11-23 — 읽기 성능 원장 정리: T-READ-12 완료·T-READ-06 보류·T-READ-07 스냅샷 정정

[완전한 원문](archive/journal-2026-11e.md)은 크기 상한에 따라 분리했다.

## 2026-11-22 — 관리자 nav 라벨 = 페이지 제목(SSR 제목 깜빡임)·페이지 경계 버튼 비활성 사유

[완전한 원문](archive/journal-2026-11e.md)은 크기 상한에 따라 분리했다.

## 2026-11-22 — 관리자 셸을 루트 레이아웃으로: drawer 이동 뒤 포커스가 BODY로 떨어지던 결함

[완전한 원문](archive/journal-2026-11e.md)은 크기 상한에 따라 분리했다.

## 2026-11-21 — 관리자 프런트 소수정 셋: drawer e2e flake·모바일 44px 터치 표적·파이프라인 비활성 사유

[완전한 원문](archive/journal-2026-11d.md)은 크기 상한에 따라 분리했다.

## 2026-11-21 — T-READ-12 저배율 집계가 연결 6번째 실행부터 generic plan으로 뒤집힘

[완전한 원문](archive/journal-2026-11d.md)은 크기 상한에 따라 분리했다.

## 2026-11-21 — 관리자 프런트 ui 0.2.4(TabsTrigger focus 정본화)와 Map 탭 override 제거

[완전한 원문](archive/journal-2026-11d.md)은 크기 상한에 따라 분리했다.

## 2026-11-21 — T-READ-11 검색 접기 대표 판정이 hashed SubPlan으로 뒤집힌 회귀("부산 맛집" 382→575 ms)

[완전한 원문](archive/journal-2026-11d.md)은 크기 상한에 따라 분리했다.

## 2026-11-21 — CI 통합 job 35% 정체(6시간 취소)의 원인: nearby 동등성 시험의 통계 공백 + 강제 계획 실행

[완전한 원문](archive/journal-2026-11d.md)은 크기 상한에 따라 분리했다.

## 2026-11-21 — C7 prod GREEN(t1121b, Map `24ffd5a2`) — 네 spec 전부 통과

[완전한 원문](archive/journal-2026-11d.md)은 크기 상한에 따라 분리했다.

## 2026-11-21 — C7 t1121a: logout 관측점을 `close()` 호출 기록으로(#1525 방식은 page 평가가 막힘)

[완전한 원문](archive/journal-2026-11d.md)은 크기 상한에 따라 분리했다.

## 2026-11-21 — C7 t1120c: read-auth 6/7, 마지막 logout 시험은 spec의 순서 가정이 낡음

[완전한 원문](archive/journal-2026-11d.md)은 크기 상한에 따라 분리했다.

## 2026-11-20 — C7 `ops-c7-read-auth` 첫 시험 5초 실패: 파이프라인 화면의 "새로고침" 둘

[완전한 원문](archive/journal-2026-11d.md)은 크기 상한에 따라 분리했다.

## 2026-11-19 — 관리자 프런트 공통 AdminShell(ui 0.2.3) 채택과 버튼 테두리(FS-7.8)

[완전한 원문](archive/journal-2026-11d.md)은 크기 상한에 따라 분리했다.

## 2026-11-19 — T-READ-10 후속: 좁은 집계 표(alembic 455), T-101 재개

[완전한 원문](archive/journal-2026-11d.md)은 크기 상한에 따라 분리했다.

## 2026-11-19 — T-READ-09 100 km nearby: LATERAL을 page 뒤로, 거리순은 KNN

[완전한 원문](archive/journal-2026-11c.md)은 크기 상한에 따라 분리했다.

## 2026-11-19 — T-READ-10 저배율 집계 단축(alembic 454 + HashAggregate)

[완전한 원문](archive/journal-2026-11c.md)은 크기 상한에 따라 분리했다.

## 2026-11-19 — T-READ-01 읽기 기준선(조용한 창·적재 중)과 판정

[완전한 원문](archive/journal-2026-11c.md)은 크기 상한에 따라 분리했다.

## 2026-11-18 — 운영 회전 t1118a·t1118e(T-READ-02·03·04·08 운영 반영)

[완전한 원문](archive/journal-2026-11c.md)은 크기 상한에 따라 분리했다.

## 2026-11-18 — T-READ-04: 교통 묶음 근처 조회(`near-batch`) — PinVi 재vendor와 함께 머지

[완전한 원문](archive/journal-2026-11c.md)은 크기 상한에 따라 분리했다.

## 2026-11-18 — T-READ-03: 공개 읽기 요청 마감(머지, 다음 Map 회전에 실린다)

[완전한 원문](archive/journal-2026-11c.md)은 크기 상한에 따라 분리했다.

## 2026-11-18 — 공통 guard 호출을 T-029 커밋으로(Common T-417)

[완전한 원문](archive/journal-2026-11b.md)은 크기 상한에 따라 분리했다.

## 2026-11-18 — dev 포함 npm audit 게이트 한시 완화(GHSA-fc5q-39xc-vjpf)

[완전한 원문](archive/journal-2026-11b.md)은 크기 상한에 따라 분리했다.

## 2026-11-18 — 읽기 성능 Map 작업: 소유자 결정 적용 결과(문서 전용)

[완전한 원문](archive/journal-2026-11b.md)은 크기 상한에 따라 분리했다.

## 2026-11-18 — T-READ-01: 읽기 기준선 도구(실행은 측정 창에서)

[완전한 원문](archive/journal-2026-11b.md)은 크기 상한에 따라 분리했다.

## 2026-11-18 — T-READ-02: 요청 도착 시각·느린 요청 로그·pool 대기 지표

[완전한 원문](archive/journal-2026-11b.md)은 크기 상한에 따라 분리했다.

## 2026-11-18 — T-READ-08: `feature.features` autovacuum 문턱(alembic 453)

[완전한 원문](archive/journal-2026-11b.md)은 크기 상한에 따라 분리했다.

## 2026-11-18 — 읽기 성능 계획: 소유자 결정 기록(문서 전용)

[완전한 원문](archive/journal-2026-11b.md)은 크기 상한에 따라 분리했다.

## 2026-11-17 — 정확 Node 26.13.1 핀(ADR-124, Common T-416 채택)

[완전한 원문](archive/journal-2026-11b.md)은 크기 상한에 따라 분리했다.

## 2026-11-17 — Common 공통화 재조사 계획의 Map 포인터(문서 전용)

[완전한 원문](archive/journal-2026-11b.md)은 크기 상한에 따라 분리했다.

## 2026-11-17 — 읽기 성능 계획(Map·weather·transport)

[완전한 원문](archive/journal-2026-11b.md)은 크기 상한에 따라 분리했다.

## 2026-11-17 — 관리자 프런트 공통 후보12 채택(ui 0.2.1·tokens 0.1.2·vworld-map-web 1.0.4)

[완전한 원문](archive/journal-2026-11b.md)은 크기 상한에 따라 분리했다.

## 2026-11-17 — 공개 월별 축제 bbox 필터(PinVi 추천 여행 주변 축제)

[완전한 원문](archive/journal-2026-11b.md)은 크기 상한에 따라 분리했다.

## 2026-11-16 — 북카페 재적재가 기존 행을 바꾸지 못한 원인: 재투영 scope 누락

[완전한 원문](archive/journal-2026-11b.md)은 크기 상한에 따라 분리했다.

## 2026-11-16 — MCST 북카페를 카페로 표시

[완전한 원문](archive/journal-2026-11b.md)은 크기 상한에 따라 분리했다.

## 2026-11-16 — SRCH-002 "안동장" 첫 행은 Map 순위가 아니다

[완전한 원문](archive/journal-2026-11b.md)은 크기 상한에 따라 분리했다.

## 2026-11-12 — 접기 대표 회귀(#1495 후속)

[완전한 원문](archive/journal-2026-11b.md)은 크기 상한에 따라 분리했다.

## 2026-11-12 — D2 fixture가 Feature 쓰기 gate를 긴 대기로 먼저 잡는다

[완전한 원문](archive/journal-2026-11b.md)은 크기 상한에 따라 분리했다.

## 2026-11-11 — 예보 단기 전량 ReadTimeout 원인·page size

[완전한 원문](archive/journal-2026-11b.md)은 크기 상한에 따라 분리했다.

## 2026-11-12 — 검색 3단계 main 병합과 C11 검증 보존

[완전한 원문](archive/journal-2026-11b.md)은 크기 상한에 따라 분리했다.

## 2026-11-12 — C11 D의 정렬 버튼 회귀 검사 보강

[완전한 원문](archive/journal-2026-11b.md)은 크기 상한에 따라 분리했다.

## 2026-11-12 — main 검색 2단계 병합과 C11 runtime 기준 보존

[완전한 원문](archive/journal-2026-11b.md)은 크기 상한에 따라 분리했다.

## 2026-11-12 — 검색 순위 3단계(검색 인지도, alembic 451)

[완전한 원문](archive/journal-2026-11b.md)은 크기 상한에 따라 분리했다.

## 2026-11-12 — 검색 순위 2단계(실효 그룹·중복 접기)

[완전한 원문](archive/journal-2026-11b.md)은 크기 상한에 따라 분리했다.

## 2026-11-12 — C11 정본과 FocusScope fix2 채택

[완전한 원문](archive/journal-2026-11b.md)은 크기 상한에 따라 분리했다.

## 2026-11-12 — A 검토의 공통 Button variant/size 전달 수정

[완전한 원문](archive/journal-2026-11b.md)은 크기 상한에 따라 분리했다.

## 2026-11-12 — B 검토의 CI 계약·문서 크기 실패 수정

[완전한 원문](archive/journal-2026-11b.md)은 크기 상한에 따라 분리했다.

## 과거 기록 아카이브

> 현행 작업 창(2026-10-01~) 이전 기록은 아래로 분리했다. 검색은
> `rg <패턴> docs/archive/` 로 한다. 새 엔트리는 항상 이 파일 상단에 추가한다.

| 파일 | 기간 | 엔트리 | 크기 |
| --- | --- | --- | --- |
| [journal-2026-11h.md](archive/journal-2026-11h.md) | 2026-11-27 ~ 2026-11-30 | 32건 | 84968 bytes |
| [journal-2026-11g.md](archive/journal-2026-11g.md) | 2026-11-24 ~ 2026-11-27 | 12건 | 43475 bytes |
| [journal-2026-11f.md](archive/journal-2026-11f.md) | 2026-11-24 | 4건 | 15422 bytes |
| [journal-2026-11e.md](archive/journal-2026-11e.md) | 2026-11-22 ~ 2026-11-23 | 6건 | 12319 bytes |
| [journal-2026-11d.md](archive/journal-2026-11d.md) | 2026-11-19 ~ 2026-11-21 | 11건 | 25019 bytes |
| [journal-2026-11c.md](archive/journal-2026-11c.md) | 2026-11-18 ~ 2026-11-19 | 6건 | 16482 bytes |
| [journal-2026-11b.md](archive/journal-2026-11b.md) | 2026-11-11 ~ 2026-11-18 | 26건 | 31542 bytes |
| [journal-2026-11a.md](archive/journal-2026-11a.md) | 2026-11-02 ~ 2026-11-12 | 59건 | 43713 bytes |
| [journal-2026-10k.md](archive/journal-2026-10k.md) | 2026-10-14 ~ 2026-10-24 | 70건 | 22613 bytes |
| [journal-2026-10j.md](archive/journal-2026-10j.md) | 2026-10-24 ~ 2026-10-28 | 91건 | 66211 bytes |
| [journal-2026-10i.md](archive/journal-2026-10i.md) | 2026-10-24 | 23건 | 24611 bytes |
| [journal-2026-10h.md](archive/journal-2026-10h.md) | 2026-10-22 ~ 2026-10-24 | 15건 | 27854 bytes |
| [journal-2026-10g.md](archive/journal-2026-10g.md) | 2026-10-14 ~ 2026-10-22 | 19건 | 47365 bytes |
| [`journal-2026-10f.md`](archive/journal-2026-10f.md) | 2026-10-13 | 3건 | 23787 bytes |
| [`journal-2026-10e.md`](archive/journal-2026-10e.md) | 2026-10-13 | 2건 | 21540 bytes |
| [`journal-2026-10d.md`](archive/journal-2026-10d.md) | 2026-10-13 | 2건 | 7200 bytes |
| [`journal-2026-10c.md`](archive/journal-2026-10c.md) | 2026-10-01 ~ 2026-10-12 | 28건 | 53974 bytes |
| [`journal-2026-10b.md`](archive/journal-2026-10b.md) | 2026-10-01 | 1건 | 6 KB |
| [`journal-2026-10a.md`](archive/journal-2026-10a.md) | 2026-10-01 | 1건 | 6 KB |
| [`journal-2026-09h.md`](archive/journal-2026-09h.md) | 2026-09-30 | 1건 | 4 KB |
| [`journal-2026-09g.md`](archive/journal-2026-09g.md) | 2026-09-28 ~ 2026-09-29 | 6건 | 22 KB |
| [`journal-2026-09f.md`](archive/journal-2026-09f.md) | 2026-09-26 ~ 2026-09-27 | 14건 | 31 KB |
| [`journal-2026-09e.md`](archive/journal-2026-09e.md) | 2026-09-20 ~ 2026-09-25 | 8건 | 27 KB |
| [`journal-2026-09d.md`](archive/journal-2026-09d.md) | 2026-09-16 ~ 2026-09-19 | 7건 | 22 KB |
| [`journal-2026-09c.md`](archive/journal-2026-09c.md) | 2026-09-14 ~ 2026-09-15 | 8건 | 22 KB |
| [`journal-2026-09b.md`](archive/journal-2026-09b.md) | 2026-09-11 ~ 2026-09-13 | 5건 | 26 KB |
| [`journal-2026-09a.md`](archive/journal-2026-09a.md) | 2026-09-01 ~ 2026-09-10 | 23건 | 84 KB |
| [`journal-2026-08d.md`](archive/journal-2026-08d.md) | 2026-08-29 ~ 2026-08-31 | 14건 | 25 KB |
| [`journal-2026-08c.md`](archive/journal-2026-08c.md) | 2026-08-28 ~ 2026-08-28 | 21건 | 20 KB |
| [`journal-2026-08a.md`](archive/journal-2026-08a.md) | 2026-08-14 ~ 2026-08-27 | 124건 | 200 KB |
| [`journal-2026-08b.md`](archive/journal-2026-08b.md) | 2026-08-01 ~ 2026-08-14 | 89건 | 166 KB |
| [`journal-2026-07c.md`](archive/journal-2026-07c.md) | 2026-07-26 ~ 2026-07-31 | 60건 | 167 KB |
| [`journal-2026-07a.md`](archive/journal-2026-07a.md) | 2026-07-13 ~ 2026-07-24 | 115건  | 219 KB |
| [`journal-2026-07b.md`](archive/journal-2026-07b.md) | 2026-07-01 ~ 2026-07-12 | 28건   | 45 KB  |
| [`journal-2026-06a.md`](archive/journal-2026-06a.md) | 2026-06-10 ~ 2026-06-30 | 172건  | 219 KB |
| [`journal-2026-06b.md`](archive/journal-2026-06b.md) | 2026-06-02 ~ 2026-06-10 | 179건  | 220 KB |
| [`journal-2026-06c.md`](archive/journal-2026-06c.md) | 2026-06-01 ~ 2026-06-02 | 36건   | 53 KB  |
| [`journal-2026-05a.md`](archive/journal-2026-05a.md) | 2026-05-24 ~ 2026-05-31 | 90건   | 218 KB |
| [`journal-2026-05b.md`](archive/journal-2026-05b.md) | 2026-05-24 ~ 2026-05-24 | 3건    | 7 KB   |

### Rest432 후속: 실제 원자성 및 공식 스키마

- 실제 원자성11개 PASS: 오류·취소 전체 rollback/동일 plan 복구/성공 commit 응답경계 SDK0.
  초기quota3행·사용량0/guard33 단언과 정확 시험 DB·볼륨 정리를 확인했다. Rest215·두 writer는 미완이다.
- 정본 package graph 누락1F28P를 공식 generator로 수정하고29P, 두 명 검토 후 반영했다.
- 별도 fresh 공식 schema432 생성·재비교1P27.459초, dump a55cf046. 예상2추가/5변경만이며
  역치환은 기존431 전체 bytes exact다. startup ACL/metadata 및 최종 CI/live·배포는 진행 중이다.

### 2026-11-04 — #1448 중간 구현
- #643/#1444 최신 본문·댓글을 다시 읽었다. 추가 변경 없음. WSL 검증·머지만 수행한다.
- python-mcst-api PR #20 merge SHA로 consumer pin을 갱신했다.
- MCST 적재 직후 dataset별 causal seal을 완료하고, 재시도에서 done member는 재적재하지 않는다.
- fetch/load 실패를 dataset별로 모으고 성공 member에는 실패 attempt를 쓰지 않는다.
- WSL MCST 단위 22건·변경 source mypy 통과. 실제 PG·UI·두 독립 리뷰·최종 CI는 진행 중이다.

### 2026-11-04 — #1448 선택 경계·실제 PG/UI 보완
- 두 독립 예비 적대 리뷰의 범위 밖 적재(P1), 비선택·비활성 필수 resolve, 일시 DB/SDK 네트워크 재시도, SDK 코드명, UI 원인 누락을 수정했다.
- frozen ID만 표시 key로 연결하고 변환·적재 전에 선택 집합을 적용한다. 완료·중복·외부 callback 거부와 완료 command 실패를 구분한다.
- MCST root 상세에 하위 작업 이벤트를 시간순 cursor로 합쳐 실패 원인·작업 이동을 제공한다. cursor는 child 포함 여부에도 묶이며 기존 다른 조회는 유지한다.
- dataset 이벤트에도 기존 payload를 전달하는 additive admin API 필드를 추가했다. 진단 UI는 허용한 code/phase/reason/retryable만 렌더링한다.
- 실제 PG wrapper 12/13 및 좁힌 manifest·비선택 비활성 회귀 2건, 관련 lifecycle/ops PG 54건, 관련 API 198건, targeted Dagster 112건을 통과했다.
- 실제 공식 keyless golf CSV를 Map 기본 factory로 1행 제한 조회(14열·필수7열)했다. MockTransport SDK 승인·CAPTCHA·메타·네트워크·ZIP 모호성·HTML 오류를 별도로 검증했다.
- 실제 WSL PG/API/Next/Chromium에서 관리자 로그인·12/1 요약·원인·하위 작업 응답 후 이동 4흐름 통과. root/child 스크린샷을 직접 검사했다. 원본 API 응답 대체 없음.
- WSL 폐쇄 포트가 reject 대신 drop되는 경우를 허용하도록 fail-closed 테스트의 psycopg OperationalError 하위 ConnectionTimeout 표기를 보완했다. 제품 연결 정책은 그대로다.
- 전체 API 1,600건·main unit/lint 3,643건·frontend 418건, frontend type/lint를 통과했다. 이후 최종 head의 전체 CI·두 독립 재리뷰를 진행한다.

### 2026-11-04 — #1448 최종 타입 경계 보완
- CI strict API mypy에서 조건부 kwargs의 bool dict 추론 오류를 확인했다. 같은 조건을 명시적 bool 인자로 전달하도록 보완했다.
- API 72개·Dagster 38개 파일 strict mypy 및 pipeline API 162개를 다시 통과했다. 최종 CI는 새 head에서 확인한다.

### 2026-11-04 — #1448 최종 적대 리뷰 보완
- 앞선 영구 수집 실패와 후속 완료 기록의 일시 실패를 함께 보존한다. 아직 loop에 도달하지 않은 fetch 실패도 집계하며 영구 실패가 하나라도 있으면 전체 재시도는 닫힌다.
- 원문 예외 연쇄를 억제하고 실제 Dagster 오류 직렬화에서 sentinel 미노출을 확인했다. dataset 순서 두 경우 모두 양성 통과, 직전 구현은 새 단언 2건 모두 실패했다.
- SDK 승인·quota 경계·MCST 회귀·schedule fail-closed 114건 통과. 실제 PostgreSQL 전체 1,624건 통과·기존 조건부 skip14. 실제 wrapper/narrow 2건과 관련 lifecycle/ops54건 포함.
- 최신 source로 실제 WSL PG/API/Next/Chromium 5흐름을 재검증했다. root/child 작업 이동은 실제 child 응답과 event job ID까지 대조했고 dataset 이력에서도 같은 원인을 확인했다. API 응답 대체 없음. 스크린샷 직접 검사 및 소유 스택 종료.
- additive admin payload 변경에 맞춰 OpenAPI baseline과 기존 pending consumer receipt의 SHA만 재핀했다. pending 상태·배포 차단 사유는 보존하며 운영 검증을 완료로 바꾸지 않았다.
- provider 원본은 immutable pin SHA를 읽어 표면 manifest --check를 통과했다. 기존 형제 checkout은 읽기만 했고 수정하지 않았다. 계약·표면 검사 43건 통과.
- 최종 head의 두 독립 재리뷰와 CI 후에만 머지한다. 운영 접근·배포·테스트 없음.

## 2026-11-12 — origin/main 병합·925c 리뷰 기준 보존

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-12 — c9 정식 D 전체 runner·cleanup exit0 확정

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-12 — c9 정책 검사기와 동일 runtime 산출물 동기화

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-12 — c8 동일 산출물 채택과 정식 D 정리 gate 재검증

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-11 — Map 정식D 브라우저286통과·Docker 후행 정리 인계

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-11 — Map 전체 브라우저 통과와 checkpoint gate 정렬

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-11 — Map 두 번째 checkpoint285/286와 마지막 fixture 정렬

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-11 — 후보6 브라우저 회귀와 fixture 보완

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-11 — common 후보6와 키 없는 지도 public mapStyle 복구

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-11 — 관리자 common Radix/VirtualTable·지도 public API 통합 후보

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-12 — 검색 순위 1단계(alembic 450)

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-11 — ADR-122 개정: weather 멤버십 digest·clock epoch

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-10 — ADR-122 weather 예보 증분 적재

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-10 — 박물관·관광지도 공개 파일

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-11 — 영문 괄호 이름 검색·대피소 現 표식

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-11 — 촬영지 미분류 회귀(dataset 48)

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-10 — 축제 원천 TourAPI 단독(449)

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-10 — 주차장 키 403 → 공개 파일

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-10 — #1475 admin 부분 검색 3~12 s

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-11 — #1468 A R4 전환 실행기

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-10 — #1468 A R1·R3 구현·R2 운영 dry-run

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-10 — 운영 검색 점검(#1476~#1478)

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-10 — 휴양림 ↔ MOIS 숙박은 휴양림 master

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-10 — #1468 D 국가유산 행사 회차 묶음

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-10 — #1468 B·C dedup 재가동·원천 겹침 쌍

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-10 — #1459 TourAPI 문화시설(14)·레포츠(28)

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-10 — ADR-121 accepted (소유자 결정)

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-10 — #1459 여행지 검색 별칭(444)·분류 override 준비

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-10 — #1468 A MCST 테마 목록 속성화 설계(ADR-121)

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-09 — KNPS 대피소 공식 원본 확인과 핀 상향

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-09 — MOIS 숙박 우선 적재·상호 정규화

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-09 — #1459 TourAPI 관광지 적재 경로

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-09 — 전통시장·특화거리 공개 파일 원천(키 없음)

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-09 — #1459 지역 검색·좌표 결측 fallback

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-09 — #1459 전통시장 표준데이터 적재 경로

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-09 — #1459 휴게소·철도역·여객선 항구·공항 검색(ADR-120)

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-07 — Valkey 상태 쓰기 일시 실패 재시도

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-07 — 통합 테스트 PG 비내구·tmpfs

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-07 — #1455 저배율 in-bounds cluster 집계

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-07 — KNPS 대피소 미적재 후속

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-06 — #1450 Option A: KNPS 보호지역 지정 allowlist

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-06 — #1450 KNPS dataset별 schedule·운영 1회 적재

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-05 — #668 명령 조정 첫 구현·실패 우선 검증

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-05 — Pinvi #668 명령 조정 계약 착수

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-04 — #1444 묶음(#1445~#1448) 리뷰 보완

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-04 — MCST 승인 복구·데이터셋별 적재 완료 보존 착수 (#1441/#1442)

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-04 — 실제 분류 UI 검증·성능 하네스 파라미터 보완

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-04 — 실제 MCST 분류 형식·공백 별칭 보완

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-04 — Feature 품질 최종 WSL 검증

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-04 — 적대적 리뷰의 회차 비교/관리자 보정 충돌 수정

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-04 — #1438/#1439 현재 원본 재투영·품질 전이 검증

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-04 — #1439 행사 분류·격리·회차 병합 경계

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-04 — #1438 구조화된 시설 분류 회귀

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-03 — PinVi #643 관리자 조회 연계 (#648/#651)

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-04 — #1438·#1439·#1443 Feature 분류·행사·검색 순위 묶음 착수

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-04 — Pinvi #643 과거 날씨 요약·오래된 정보 표시 묶음 착수

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-03 — weather_state 503 페이지 재시도

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-02 — feature 검색 순위·별칭(alembic 436)·주차장 표시 이름

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-11-02 — weather_state 하한·W5 상한 실측 조정

[완전한 원문](archive/journal-2026-11a.md)은 크기 상한에 따라 분리했다.

## 2026-10-28 — run-status sensor tick 실패로 cursor 엿새 정지(#1434)

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-28 — ADR-117: SH 스냅샷·스칼라 정책 경로 퇴역(alembic 435)

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-28 — T-PG18-CI: prod coord_5179 PROJ 7→9 drift 검사 clean

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-28 — T-PG18-CI: CI·compose를 PG18 공용 digest 한 lane으로(ADR-118, #1431)

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-28 — #1426의 main 병합 뒤 resume 크기 경계 복구

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-28 — #1426의 main 충돌·기존 통합 회귀 호환 교정

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-28 — 현재 배포·원51복구·공개 UI13 수용

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-27 — typed stale 복구 코드의 최종 CI·후보UI·정상 머지

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-27 — Codex PR 통합 리뷰의 비잠금 항목(WI-5~11)

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-27 — alpine 관찰자 cold-array codec 경계 최소 교정

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-27 — 실제 제품16·후보UI14 뒤 head oracle 빈줄1개 교정

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-27 — typed reset 실제 제품16 통과, CI 계약 교정 중

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-27 — 첫 제품 PG14PASS/2FAIL 보존과 canonical head 교정

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-27 — typed reset scope 권한을3열로 제한하고 통합17개 수집

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-27 — typed bound reset 통합 source16개와 순수142개

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-27 — 새 typed reset의 순수 경계138개 통과

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-27 — 실제 stale→rollback→live READY reset 거부 재현과 첫 제품 경계

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-27 — bound 재현의 strict Geo 입력 연결만 정정

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-27 — bound snapshot 첫 재현은 baseline setup timeout으로 미도달

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-27 — bound snapshot stale 뒤 live lease 재계획 경계 조사

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-27 — Common 최신 제품 공식 pair 배포·공개 UI13 수용

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-27 — 동시 쓰기 제한 시험 두 PR의 최종 CI·정상 병합

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-27 — snapshot OS worker pair 최종 CI·정상 병합 수용

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-27 — 공유 Feature의 동일 artifact 재계획 실제 PG 수용

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-27 — 공유 Feature 첫 실제 PG의 xid8 관찰 bind 정정

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-27 — 공유 Feature의 동일 artifact 재계획 시험 착수

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-27 — snapshot OS worker pair의 제한 실제 PG 수용

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-27 — Codex PR 통합 리뷰의 비잠금 항목(WI-5~11)

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-27 — Codex PR 리뷰 정리: tracking 장부는 L만, 단건 writer는 regime 진입(434)

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-27 — kor-travel-common 최신(`aa232ad5`) 반영: 브랜치 `chore/common-latest-map`

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-26 — Rest432 제한 단위의 최종 CI·배포·공개 UI 수용

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-26 — byte quota 최종 CI 실패와 문자열 선검사 비용 보강

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-26 — Rest 중복 검증 제거의 PG·후보 UI 수용

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-26 — Rest 최종 두 PostGIS 시간초과 보강 중

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-26 — Rest reader 제품 PG 통과와 로그아웃 이동 경합 보강

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-26 — Rest reader 조회에 한정한 JIT 비활성화 초안

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-26 — Rest432 최종 CI 실패와 최소 수정

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-26 — Rest432 추가 물리 경합·후보 UI 수용과 CI 잔여 정정

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-26 — Rest432 설계 누락 경합·계측 시험 보강

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-26 — Rest432 quota/GC·복구 재검증 통과

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-26 — Rest432 실제215·두 writer 검증

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-26 — 431 reader 배포·공개 UI·원 일정 복원 완료

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-26 — Rest432 선택 A 구현 첫 checkpoint

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-26 · Rest431 최종 CI와 main 반영 정산

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-26 · Rest431 최종 제품과 격리 후보 추가 인수

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-26 · Map/PinVi 배포·공개 읽기·일정 복원 정산

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-26 — Rest432 단일 export 영속 재관측 설계 초안

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-26 — Rest431 CI의 unordered presence 비교 결함 수정

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-26 — Rest431 관리 직접SQL 음성 실제 수용

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-26 — Rest431 실제215 fit와 최종 공식 golden

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-26 — Rest431 원64 비용 계량과 A1 source

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-26 — Rest431 통합 source와 실제 lab 준비

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 — 430 복구 후보 실제 UI와 CI 비교 기준 정정

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 — Rest431 reader 미호출 source

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 — 휴게소431 명시 profile 설계·계량 경계

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 — 430 복구 후보 실제 UI와 CI 비교 기준 정정

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 — 휴게소431 명시 profile 설계·계량 경계

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-26 · expired reset applying holder의 정본 fixture 회귀

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 · 전용 읽기 동결 소비 계약 정렬

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 · Feature read/create 중복 자격 정정

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 · PinVi admin Feature 전용 읽기

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 snapshot 잔여 fixture 실제 확인

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 — PostGIS 추적 fixture 정리

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 — 430 복구 후보 실제 UI와 CI 비교 기준 정정

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 — 430 전체 PG gate 첫 원인 수정 준비

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 — 공항 snapshot 원자적 후처리 구현 중

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 · cancellation 원 backend cleanup 후보

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 API task 취소·pool 경계 시험 소스

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 비활성 strict SH guard429 owned 검증

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 — 인덱스 metadata 반사 표현식과 실제 검사 정산

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 — capture 권한 인벤토리 CI 정정

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 — 제한된 현재집합 capture(428, 구현 중)

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 공항427 key/index 보강

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 공항427 SQL/decoder source

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 — 공항 reader Geo 계약(427, 부분)

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 — 가격 추이 본문 읽기 Low 3건(#1365 리뷰 후속)

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 — 현행 기록 크기 경계 재분리

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 — 공개 provider patch P-first(426)

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 — Provider base UPDATE-first 후보(425, 미수용)

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 — tracking P→L prefix(424, 부분)

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 — Place projection 예산 검사 추출

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 — 첫 동시 수집 후보 설계(미구현)

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 — EX context 단일 조회(423)

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 — scalar batch 내부 실행 단계 분리

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 — 전체 snapshot 동시 쓰기·복구 설계(미구현)

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 — Heritage bounded evidence reader 입력 계약(부분)

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 — SH 운영 후보 크기 실측

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 — Geo stamp SQL writer 권한 경계(421)

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 — 실제 SH 수집 연결의 설계 초안(A4)

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-25 — main 419 보존과 EX 적재 연결 420 재검증

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

## 2026-10-24 — 제한 primary place의 명시 EX 전체 적재(A3 checkpoint)

[완전한 원문](archive/journal-2026-10j.md)은 크기 상한에 따라 분리했다.

[과거 기록 아카이브로](#과거-기록-아카이브)
