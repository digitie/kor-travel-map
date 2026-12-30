# tasks.md — 활성 작업

이 문서는 완료되지 않은 작업만 의존 순서대로 한 줄씩 나열한다. lane, 병렬 담당자,
계층형 하위 작업은 사용하지 않는다. 완료 이력은
[`docs/tasks-done.md`](tasks-done.md), 현재 실행 증적과 다음 한 작업은
[`docs/resume.md`](resume.md)가 정본이다. **각 항목의 해제 조건(acceptance
criteria)은 [`docs/tasks-acceptance.md`](tasks-acceptance.md)가 소유한다** —
2026-08-27 평면화(`6d671ef1`)가 열린 항목의 판정 근거까지 지웠고, 그 직후
`T-VN-FINAL-REBUILD`가 조건이 사라진 상태로 완료 처리된 사고가 있었다.

**entry는 [`docs/tasks-rule.md`](tasks-rule.md) §5 형식을 지킨다 — 제목 한 줄 +
1~3문장.** 실측 서사·정정 이력·해제 조건 본문은 여기 적지 않는다(그것들의 자리는
acceptance·journal이다). 2026-09-07 정리 직전 6개 항목이 최대 703자까지 부풀어
acceptance 본문을 중복하고 있었고, 그 중복본 안에 **낡은 식별자**가 살아 있었다
(`T-VN-M05-ACTIVATION`이 두 pinset 전의 값을 현재형으로 적고 있었다).
`tests/lint/test_task_ledger_conventions.py`가 길이를 강제한다.

**외부 저장소 항목**은 규약 §6에 따라 여기 세지 않고 "외부 추적"으로만 둔다.
읽기 성능 계획의 PinVi·Manager·weather·transport 작업(`T-READ-PIN-*`·`T-READ-MGR-*`·`T-READ-WEA-*`·`T-READ-TRN-*`, 22개)은
[계획](reports/2026-11-17-read-performance-plan.md) §8이 정본이다. 그 밖에는 셋이다 — Manager compose의 `KOR_TRAVEL_MAP_KMA_*` env 제거(ADR-104/105 뒤 Map이 읽지
않는 키다. 2026-10-13 Manager 저장소에서 진행 중이며 정본은 그 저장소의 PR이다), Manager compose의
`KOR_TRAVEL_MAP_VISITKOREA_DETAIL_PET_DAILY_BUDGET` 배선 제거(`.env.example`·`docker-compose.yml` dagster code-server —
ADR-126 개정 2026-11-30 뒤 Map이 읽지 않는 키, 설정 `extra="ignore"`라 무해)와
`GM-17`(Manager production compose required-set 완화). 소유자 지시로
**열린 항목 중 가장 마지막**이고, 착수 전 오너와 범위 재확인이 조건이다. 정본은
`kor-travel-docker-manager` 저장소의 `docs/general-mgmt-audit.md`와 `docs/tasks.md`다.

**보류 항목**은 규약 §6에 따라 잔여로 계산하지 않는다. 현재 넷이다 —
`T-VN-41C`·`T-VN-H43`·`T-UI-MAPWORKSPACE`·`T-READ-06`. 각각 사유와 재개 조건을 아래 줄에 적는다. (`T-101`은 2026-11-19
소유자가 제외를 풀었다 — 아래 줄.)

**읽기 성능 계획(2026-11-17)** — `T-READ-06`~`10`·`13`(목록 끝). 정본은
[읽기 성능 계획](reports/2026-11-17-read-performance-plan.md) §8(단계 순), 해제 조건은 acceptance의 같은 ID 절이다.
`T-READ-01`(기준선 [보고서](reports/2026-11-19-read-baseline.md))·`02`·`05`(채택 안 함)는 2026-11-19 `tasks-done.md`로
옮겼다. 기준선으로 `T-READ-06`을 채택했으나 구현이 40% 기준에 못 미쳐 보류했다(브랜치 보존). 새 발견 `T-READ-09`와
`T-READ-13`은 2026-12-25 `tasks-done.md`로 옮겼고 `T-READ-10`은 장소·행사만 묶는 조회가 남았다. `T-READ-07`은 둘째 스냅샷(2026-12-03)으로 판정했고 alembic 469 PR이 운영 회전을 기다린다. `T-READ-12`는
2026-11-23, `T-READ-03`·`04`는 2026-12-04 `tasks-done.md`로 옮겼다.

**reconcile sensor 재시도(ADR-111 후속)** — `T-RECONCILE-RETRY`는 ADR-112(accepted) 결정 0-1(#1345)과 1~7 구현으로
2026-10-21 `tasks-done.md`로 이관했다.

**geo 릴리스 재지오코딩 묶음(ADR-109 accepted, 2026-10-16 구현)** — 전부 닫혔다(`T-GR-00`·`T-GR-00-LEDGER`는 2026-10-15, `T-GR-01`~`08`은 2026-10-16~17
`tasks-done.md`로 이관). 접두사 `T-GR-`는 그대로 쓴다(ADR-109 열린 결정 7 결론 — `tasks-rule.md` §3 묶음 prefix). 운영은 runbook `geo-release-regeocode.md`.
설계 정본은 ADR-109 + `docs/etl/address-geocoding.md`, PR 묶음은 acceptance §T-GR-00.

**geo·transport 호스트 odroid 이전 묶음([종전 ADR-110](architecture/geo-transport-odroid-host-move.md) proposed, 2026-10-13, Track 2)** — 2026-10-19 T-MAP-02 현재 설치 수용은 tasks-done으로 이관했다. 아래 계획은 이력이다. `T-MAP-02`(`T-MAP-01`은 2026-10-15 이관) — 목록 위치일 뿐
의존이 아니다. 접두사 `T-MAP-`는 **임시**다(ADR-110 열린 결정 5). 호스트 플립 자체는
외부 저장소(Manager ADR-58·geo ADR-070·transport ADR-014 — 셋 다 proposed로 머지)의 일이라 여기 세지 않는다 — 실제 이전은
2026-10-14~15 일어났다(ADR-110 사실 갱신 절). 의존:
T-MAP-02는 설계 §13의 MGR → (TRN/WEA/GEO) → MAP 사슬과 달리 코드
의존이 없다고 보고 병렬 착수를 **제안**한다(ADR-110 열린 결정 6, 소유자 확인) — 선행은 **T-GR-00-LEDGER**(journal
분리 — 2026-10-15 이관), `geocoding.py`를 T-GR-01과 공유하므로 늦은 PR이 리베이스, 배포는 원래 **transport 플립(설계
§11.2 4a) 전**이었으나 플립이 먼저 일어나 이제 **가능한 한 빨리**다(acceptance §T-MAP-02 2026-10-15 소유자 결정 — 머지 뒤 첫 prod 배포).

- [ ] **prod Map/PinVi outage — pinned-rebuild journal이 pinset `3705983b`에서 영구 고착** — **보류**(소유자 지시 2026-09-20, weather/concierge/geo/pinvi/map DB 통합을 먼저 진행)

  회전·rebuild는 돌았으나 compose-up 단계 반복 실패로 prod의 map-api/ui/dagster·
  pinvi-api/web/dagster가 전부 내려가 있다(DB는 안전, `312_route_geometry_sidecar`로
  정확히 재생성됨). 원인·해제 조건은 `docs/resume.md` 2026-09-20 (2) 항목 참조 —
  요약: PinVi에 실제 커밋 하나 → 새 pinset → `chain17.sh` 재실행.

**weather·transport 메모리 상태(종료)** — ADR-137·138이 Map의 중계와 적재를 끝냈다. 대상이 없어진 할 일 8개는 2026-12-22에 `tasks-done.md`로 옮겼다. 남은 것은 아래
하나다. 남길 결정은 [ADR-114](adr/114-weather-transport-state-in-memory-db.md)에 있다.

- [ ] T-STATE-03 — **PG transport feature 퇴역: ③ 물리 삭제만 남음**

  ① 유가·돌발 퇴역은 419로 운영 적용 완료. ② **하지 않음**(2026-12-05 소유자 — 주유소도 PG place로 남는다, 적재 churn은
  payload 정규화 PR #1635). ③ 물리 삭제(퇴역 price 자식 11,820·legacy alias 등)는 관찰 1주·소유자 확인.

**geo 부하 줄이기(소유자 결정 2026-10-23)** — 0단계는 비-MOIS 적재의 저장값 재사용이다(종전 ADR-116).

- [ ] T-GEOLOAD-00 — **비-MOIS 적재: payload·좌표·geo 토큰이 그대로인 행은 역지오코딩 생략**

  공통 helper가 변환을 두 번 돌려 그런 행은 저장 주소 열을 답으로 쓴다. 설계는 [종전 ADR-116](etl/stored-geo-reuse-for-unchanged-rows.md), 해제 조건은 acceptance의 같은 ID다.

**동시 쓰기 설계(ADR-115)** — T-CWRITE-01~09는 ADR-117(SH 스냅샷·스칼라 정책 경로 퇴역)로 대체해 2026-10-28
`tasks-done.md`로 이관했다. 동시 쓰기를 다시 추진하려면 실제 경합을 먼저 측정해 새 ADR로 시작한다.

- [ ] T-VN-41C — **cache-target consumer enable** — **보류**(소유자 지시 2026-09-07)

  relay·reconciliation 구현은 끝나 있고 남은 것은 런타임 결선과 enable인데, 현
  lifecycle에서 enable과 pinned rebuild가 **상호배타**다. 실 production 전환
  시점까지 미룬다.

- [ ] T-VN-H43 — **Map DB 백업 주기화·외부 사본** — **보류**(소유자 지시 2026-08-06)

  기준선 dump·sha256·rollback은 완료됐다. 남은 정기화·2차 외부 사본은 현 환경에서
  수행하지 않는다(n150은 실 production이 아니며 손상 시 재적재가 정책).
  off-box 자동화의 현 소유자는 `T-VN-H49-OFFBOX`다.

- [ ] T-VN-SEED-RECEIPT-HEADAWARE — **seed 영수증이 마이그레이션의 registry 정정을 막는다**

  `ops.feature_override_field_paths`가 rev 300 seed 영수증으로 봉인돼 있어
  312가 `route.geom`의 `target_relation`을 새 relation으로 못 옮긴다(옮기면 fresh
  300 배포가 영수증 불일치로 멎는다). catalog 쪽은 `_sealed_destination_catalog`가
  이미 head-aware로 풀었고 seed 쪽에는 그 처리가 없다.

- [ ] T-VN-H49-BACKUP-STALENESS — **백업이 멈춰도 아무도 몰랐다**

  `scheduled_backup`이 425건 연속 실패하는 동안 5일간 경보가 없었다(2026-09-16 발견,
  webserver 재기동으로 복구). 진짜 결함은 멈춘 것이 아니라 **멈춘 줄 몰랐다**는
  것이다. 해제 조건은 acceptance §T-VN-H49-BACKUP-STALENESS.

- [ ] T-VN-H49 — **Geo application DB backup/retention 운영 증거 + hard purge 정책**

  `scheduled_backup`·retention janitor의 수렴을 보인다. 수납했던 manual Feature hard
  purge 정책은 2026-09-08 소유자 판정으로 열려 migration 306이 구현했다. **geo 예약
  성공 누적은 2026-09-11 실측으로 닫혔다**(09-07~09-10 연속 4건, 08-24·08-25는 GC가
  실제로 지웠다). 남은 것은 off-box 사본 결선(`T-VN-H49-OFFBOX`)뿐이다.

- [ ] T-VN-H49-OFFBOX — **off-box 복제 자동화 결선과 backup 문서 현행화**

  코드가 아니라 운영 결선이 남았다 — 목적지 호스트·계정·ssh 키가 소유자/운영자
  몫이고, 그 뒤 env와 crontab 한 줄이다. `/opt`의 `.env`에 `KTDM_BACKUP_ROOT`가
  없어 logrotate가 설치되지 않은 것도 이 축에서 함께 닫는다.

- [ ] T-UI-MAPWORKSPACE — **dev.8 MapWorkspace 채택** — **보류**(선택 기능, 지도 영역·e2e 재설계 필요)

  dev.8 지도 작업면은 opt-in 선택 기능이다. 채택하려면 고정 70dvh 지도 영역과 698px e2e 기준을 다시 설계해야 해서 보류한다.

- [ ] T-101 — **cluster rollup 사전 집계** — 2026-11-19 재개(소유자), `T-READ-10` 후속이 다룬다

  2026-09-07 제외 사유(SLO 미정, exact-viewport 계약 vs region-total 택일)는 풀렸다 — 목표 p50 < 300 ms가 정해졌고
  exact-viewport를 유지하는 좁은 집계 표(alembic 455)로 구현했다. 운영 반영 뒤 `T-READ-10`과 함께 닫는다.

- [ ] T-WX-SOURCEROLE — **`SourceRole.WEATHER_CONTEXT` 퇴역 migration(선택)**

  ADR-105 뒤 생산자가 없다. enum 값과 `source_links` CHECK를 함께 좁히는 migration이
  필요하다. 남은 행이 0인지 먼저 확인한다.

- [ ] T-WX-DTO — **`WeatherValue` DTO·weather enum 삭제 여부 결정**

  ADR-105가 정의 유지로 남겼고 API 재도입 방지 검사가 그 정의에 기댄다. 지우려면 그
  검사를 kind/provider 정체성만으로 다시 써야 한다.

- [ ] T-DAGSTER-CLIENT-LOGGERS — **Manager `dagster.yaml` `managed_python_loggers`에 `kortravelmap.client`·`kortravelmap.infra` 추가**

  Map client·infra의 Python 로그(fence 다시 열기·잠금 대기 실패 등)가 Dagster event log에 닿지 않는다. 다시 열기 사건은
  #1611이 `context.log`로도 싣지만 그 밖의 client 로그는 컨테이너 stdout뿐이다. Manager 저장소 변경. 해제 조건은 acceptance.

- [ ] T-HERITAGE-ENRICH — **국가유산 Feature 보강: 누락 기록·설명·운영 정보·도로명 주소**

  안동 하회마을(국가민속문화유산) 기록이 없다. 국가유산 Feature에 설명·운영시간·요금·이미지·전화가 비어 있고 영월 고씨굴은
  도로명 주소가 없다(2026-11 PinVi live e2e, 봉화·영주·안동). provider 응답에 있는 값부터 매핑한다. 해제 조건은 acceptance. 설명과 사진은 이미 싣는다. 나머지는 하회마을의 원천 응답을 먼저 확인해야 한다.

- [ ] T-DEDUP-MEDIA-HERITAGE — **dedup 규칙 검토: 미디어 명소 vs 국가유산 중복**

  `media_famous_place`(MCST)와 국가유산이 같은 장소로 두 번 나온다 — 도산서원(약 300 m), 소수서원. 거리·이름(지역명 접두
  "안동 도산서원")·분류 기준으로 dedup 후보에 오르는지 확인하고 규칙을 고친다. 해제 조건은 acceptance.

- [ ] T-EVENT-QUARANTINE-RELEASE — **원천 보완 뒤 행사 품질 격리 자동 해제(결정: 자동 해제, 구현 PR #1613)**

  `provider_event_required_details_v1`(옛 `provider_initial` 생성 격리 포함) 격리만 원천이 채우면 풀고, 장소 없는 옛 KHA는 후계가 있으면 은퇴(provider-contract §7.1). 남은 것: 배포 뒤 수 확인. 해제 조건은 acceptance.

- [ ] T-CURATION-PUBLIC-REVISION — **공개 명단의 버전을 공개 내용의 변화와 묶는다**

  장소만 바뀌면 내용 해시는 바뀌는데 버전은 그대로라 PinVi가 갱신을 거절한다(잘못된 내용을 저장하지는 않는다). 먼저 정할 것 세 가지와 해제 조건은 acceptance.

- [ ] T-FUEL-REF-MISSING — **`transport_ref`가 없는 주유소 56곳을 채우거나 퇴역시킨다**

  키가 없어 PinVi가 가격 카드를 열 수 없다. 오피넷 ID는 Map에 저장돼 있어 채울 수 있지만, 대부분 원천에서 더는 보이지 않는다. 해제 조건은 acceptance.

- [ ] T-TRANSPORT-PLACES — **저장된 휴게소·공항의 검색 순위 확인만 남음**

  첫 적재는 끝났고, 새 교통 시설은 ADR-138 뒤 Map에 싣지 않는다. 남은 것은 운영 공개 검색 두 가지다. 해제 조건은 acceptance.

- [ ] T-TRIP-DATA-GAPS — **#1459 여행 시나리오 공백 잔여: 관광지 원천·검색 별칭·concierge 분류**

  검색 별칭은 migration 490까지로 끝났다. TourAPI place 원천과 concierge 해수욕장 제안 원인이 남았다. 해제 조건은 acceptance.

- [ ] T-TOURAPI-LOAD — **TourAPI 관광지·문화시설·레포츠 운영 적재·schedule 켜기(#1459)**

  코드는 migration 441과 함께 들어간다. 첫 적재(11-10 수동)·daily schedule 활성(2026-11-24)은 됐다. #1459 검색 확인이 남았다. 해제 조건은 acceptance.

- [ ] T-MARKET-LOAD — **전통시장·특화거리 표준데이터 운영 적재·schedule 켜기(#1459)**

  원천은 포털 공개 파일(서비스키 불필요)로 바뀌었다. 두 dataset 첫 적재(11-10 수동)·schedule 활성(2026-11-24)은 됐다. 검색 확인이 남았다. 해제 조건은 acceptance.

- [ ] T-MOIS-AUTHORITY-KEY — **인허가 34개 업종에서 덮여 빠진 장소를 되살린다**

  2027-01-04 적재 전에 486을 배포하고 원본을 다시 받는다. 업종별 원본 행 수가 파일과 같고, 이미 있던 장소의 번호가
  그대로이며, 빠졌던 장소가 적재되면 끝난다. 절차는 `runbooks/mois-authority-identity.md`에 있다.

- [ ] T-MOIS-LODGING-FIRST — **MOIS 숙박을 먼저 적재하고 통칭으로 찾는다**

  42종 중 12종만 적재됐다(2026-11-09). 구현은 #1466으로 머지, 숙박 적재는 11-10~11에 끝났다. 남은 것: #1615(geo 일시 장애
  뒤 이어 달리기 자동 재개·우선 업종 설정), MCST 검토 큐 MOIS master 병합, 전체 사슬 봉인. 해제 조건은 acceptance.

- [ ] T-COMMON-PLAN-20261117 — **Common 공통화 재조사 계획의 Map 소유 task 추적** (문서 포인터)

  kor-travel-common `docs/plan/commonization-plan-2026-11-17.md`의 Map 몫은 Common `T-480b`·`T-418`(공용 UI를 직접 쓰도록 수정, 검증 중)·`T-416`(정확 Node/npm 핀 — 2026-11-17 채택, Node 26.13.1, ADR-124)·`T-417`(2026-11-18 완료 — guard ref `0dec954`)·`T-419`·`T-415`다.
  범위와 수용 기준은 Common 상세 task가 소유한다. 해제 조건은 acceptance.

- [ ] T-READ-06 — **검색 순위 비교 키 사전 계산** — **보류**(기준 미달 보류, 브랜치 보존 — 2026-11-23)

  구현 브랜치 `feat/t-read-06-search-keys`(`8ecb449e`, 미머지)는 순서 동등을 보였지만 좁은 지역 검색의 감소가 40% 기준에
  못 미쳤다. 재개 조건: 소유자가 기준을 조정하거나 남은 비용(후보 팔·중복 접기)을 줄일 방법이 생길 때.

- [ ] T-READ-07 — **`features` 색인 정리와 HOT 갱신 회복(측정 뒤)** — 2026-12-04 판정·469 PR, 운영 회전 대기

  15일 두 스냅샷으로 `idx_features_updated_keyset`(14.9일 탐색 0, 같은 키 비부분 색인이 대체)만 지운다(alembic 469). HOT은
  `updated_at`이 남는 admin 색인에 있어 불가 — fillfactor 90은 넣지 않는다. [보고서](reports/2026-12-04-read07-second-snapshot.md).
  남은 것: 회전 뒤 D2·tier-1, 셋째 스냅샷.

- [ ] T-READ-08 — **`features` autovacuum 문턱을 표에 맞춘다(0단계)**

  autovacuum이 한 번도 돌지 않아 all-visible이 58%다. 먼저 재고, 표 단위 autovacuum 설정을 migration으로 넣어
  적재 24시간 뒤 all-visible 95% 이상을 확인한다.

- [ ] T-READ-10 — **전국 저배율 집계(sido, 전 kind) 단축**

  전체 종류의 전국 시도 묶음은 목표를 채웠다. 장소·행사만 묶는 조회는 아직 못 채웠다. 모든 행을 세므로 장소가 늘면 함께 늘어난다. 해제 조건은 acceptance.

- [ ] T-UNUSED-SEARCH-KEYS — **쓰지 않는 Kakao·NAVER·Google Places 키 설정 정리**

  설정 항목만 있고 읽는 코드가 없다. 쓸 계획이 없으면 설정, compose, 예시 파일에서 함께 뺀다.

- [ ] T-VISITOR-INFO-FOLLOWUP — **방문 안내(ADR-126) 후속 3건 배포 확인 — 잘림 표시·override 원천 소유·신선도**

  서비스 목록 완전성 확인까지 구현했다. 남은 것은 배포 뒤 공개 상세의 `truncated_fields`를 보는 일이다. 해제 조건은 acceptance.

- [ ] T-PET-SHIM-REMOVE — **TourAPI 반려동물 op 제거(ADR-126 개정 2026-11-30)의 읽기 shim 제거**

  prod 읽기 전용으로 관광지 `raw_data`의 `pet` 상세 묶음과 `visitor_info.pet_policy`가 0건임을 확인한 뒤
  `PlaceVisitorInfo`의 `_without_retired_pet`과 그 시험을 지운다. 해제 조건은 acceptance.

- [ ] T-SECONDARY-VISITOR-INFO — **보조 원천의 방문 안내를 공개 `visitor_info_supplements`에 싣기(ADR-133 결정 3)**

  #1587(위키백과 보조 안내) 계약이 머지된 뒤 비대표 primary 원천의 `visitor_info`를 같은 목록에 더한다. 조건은 acceptance.

- [ ] T-REPSRC-ADMIN-PROVENANCE — **관리자 API에 field별 base 출처(대표 원천·보조 관측) 노출(ADR-133)**

  ADR-133 리뷰 후속(등록만). 지금은 runbook `representative-source-base.md`의 SQL로만 본다. 조건은 acceptance. 미루는 까닭: 관리자 API와 화면을 함께 바꿔야 한다.

- [ ] T-REPSRC-FANOUT-BATCH — **ADR-133 fan-out 왕복을 chunk 단위로 묶기**

  ADR-133 리뷰 후속(등록만). 지금은 바뀐 행마다 색인 조회 한 번 + 대상마다 procedure 한 번이다. 조건은 acceptance. 미루는 까닭: 지금은 얻는 것이 적다.

- [ ] T-MOF-BEACH-129 — **해양수산부 해수욕장 안내(ADR-129) 배포 확인**

  2026-12-04 점검: 첫 run 273건 재기록·병합 1건 대표·base 해양수산부·채움률 확인. **문제**: 원천에서 빠진 2건(`구름포`·
  `송지호오토캠핑장`, 마지막 관측 10-22)이 active로 남아 이름에 접미사가 없다 — 은퇴 경로 결정 필요. 해제 조건은 acceptance.

- [ ] T-KHOA-BEACH-RETIRE — **해양수산부 해수욕장 원천에서 빠진 곳 부재 은퇴(PR #1625) 배포 뒤 확인**

  원천에서 빠진 2곳(구름포·송지호오토캠핑장)이 옛 이름으로 활성이었다. 첫 run에서 두 곳 철회·은퇴, 활성 273. 조건은 acceptance.

- [ ] T-BEACH-MERGE-OWNERSHIP — **해수욕장 병합의 대표·공개 목록 소속 결정**

  소유자 결정(2026-12-04): 해수욕장 범주는 해양수산부가 대표(alembic 471 범주 우선순위), 목록 소속 = 해양수산부 원천 연결,
  밀린 원천 안내는 `visitor_info_supplements`, 이름이 갈리는 쌍은 범주·반경 규칙으로 검토 큐. 구현 PR #1617 외 2건. **471 배포
  전에는 해수욕장 쌍을 병합하지 않는다**(`docs/runbooks/beach-merge-hold.md` — 해제 절차 포함). 조건은 acceptance.

- [ ] T-STD-PARK-VILLAGE-DEPLOY — **표준데이터 도시공원·체험마을(ADR-132, migration 464) 배포 뒤 첫 적재 확인**

  2026-12-04 점검: 첫 run(11-30) 공원 5,766·마을 1,259 적재. 시험 행 필터가 `앞섬마을`도 걸러 오탐 확인 필요, 공유 좌표
  61(예상 142)·sibling 43(예상 49). 남은 것: 둘째 run 가드 값, schedule 소유자 결정. 조건은 acceptance.

- [ ] T-STD-TYPED-DETAIL — **도시공원·체험마을 `facility_info` 평면 키를 typed 모델로 옮기기(ADR-132 결정 6)**

  보조 방문 안내 공개 계약(`T-SECONDARY-VISITOR-INFO`)이 정해진 뒤 공원구분·면적·시설·체험 프로그램 원문을 typed로 옮긴다.
  조건은 acceptance.

- [ ] T-DAGSTER-FREEZE-ROTATION-RESET — **rotation freeze 스크립트가 `start*`로 되살려 코드 기본 STOPPED schedule 48개가 명시 RUNNING이다**

  n150 `~/freeze1122d.py`·`~/freeze_all.py`는 restore를 `start*`로 해 저장 RUNNING 행을 만든다(Map RUNNING 61개 전부
  `canReset`=true, #1621 운영 리뷰). rotation을 `scripts/n150/dagster-freeze.py`(`reset*`)로 바꾸고 그 48개를 감사한다. 해제 조건은 acceptance.

- [ ] T-CONSISTENCY-DEDUP-STATUS — **정합성 보고 행에 dedup refresh 상태 남기기**

  보고가 dedup보다 먼저 도는 지금 `ops.feature_consistency_reports` 행만 보는 사람은 refresh 부분 실패를 못 본다. 직전 refresh
  결과를 저장할 자리(새 표 또는 기존 행 갱신)가 필요해 스키마 변경을 따로 설계한다. 해제 조건은 acceptance. 미루는 까닭: 지금은 얻는 것이 적다.

- [ ] T-DEDUP-F7-BACKLOG — **2026-11-30 F7 32건을 관리자 UI에서 판정(북카페 병합·다시서점·더샵갤러리 거절)**

  재채점은 행을 닫지 않는다 — 판정은 관리자 몫이다. 목록과 지침은 runbook `dedup-review-rescore.md` §4, 해제 조건은 acceptance.

- [ ] T-F1-PRICE-ENTITY-INDEX — **F1 가격 응답 면제용 `feature.feature_price_values.source_entity_key` 인덱스**

  F1의 가격 계보 면제가 `feature_price_values`를 `source_entity_key`로 찾는데 그 열에 인덱스가 없다(2026-11-30 prod F1 전체
  약 0.2초라 지금은 등록만 — #1591 리뷰 후속). 가격 표가 커져 정합성 보고가 느려지면 집는다. 해제 조건은 acceptance. 미루는 까닭: 가격 자료가 더 늘지 않아 지금은 얻는 것이 적다.

- [ ] T-MATCH-SELECTORS-REST — **선택자를 `/features` 목록·search·nearby로 넓히고 옛 `kind`·`category`를 없앤다(Map PR-3·5·7)**

  서명 keyset cursor 설계가 선행이다. 단계·종료 조건(적중 14일 연속 0건)은 설계 문서 §8, 해제 조건은 acceptance. 미루는 까닭: 명세가 바뀌어 PinVi와 관리자 화면을 함께 고쳐야 한다.

- [ ] T-H1-HEALTH-CURL — **HTTP healthcheck을 curl exec로, Dagster code-server는 heartbeat 파일로(H1)**

  점검마다 Python/Node를 띄우던 probe를 curl exec(API·UI)로 바꾸고 30초 미만 주기를 없앤다(1단계). 2단계는
  kor-travel-common heartbeat 모듈 pin과 standalone code-server heartbeat 전환이다. 해제 조건은 acceptance.

- [ ] T-MDB-WAL — **provider 적재 쓰기 증폭 축소(alembic 474) 배포 뒤 WAL·HOT 재측정**

  474(바뀌는 열을 색인에서 빼고 fillfactor, 같은 값 재기록 생략)와 같은 원본 재관측 한 문장 처리가 배포된 뒤 n150 읽기
  전용으로 하루 WAL·HOT 비율·적재 시간을 배포 전(performance.md §5.4)과 비교한다. 해제 조건은 acceptance.

- [ ] T-OPS-CONSOLE — **공용 운영 콘솔(common ops console) 채택 — P1 진행 중(common P0 먼저)**

  common `ops-console.md`(ADR-022·023)의 앱 채택 체크리스트 15항과 Map 고유 항목(458 topic bump·ADR-065 receipt 재설계 퇴역,
  `/v1/ops/live` 교체, 브리지)을 끝낸다. 요약은 `integration-map.md` 공용 운영 콘솔 절, 해제 조건은 acceptance.

- [ ] T-SEARCH-CATEGORY-INTENT — **분류 낱말 검색(카페·주차장·오토캠핑장)의 분류 의도 순위 배포 뒤 PinVi live E2E 확인**

  검색어 전체가 분류 낱말이면 그 업종이 이름에 낱말을 품은 다른 업종보다 앞이다(cursor v10, `architecture/rest-api.md` §1.6.2).
  배포 뒤 PinVi SRCH-020·022·NEAR-030이 통과하는지 보고 PinVi의 `test.fail` 표식을 걷는다. 해제 조건은 acceptance.

- [ ] T-SEARCH-LOTTE-ALIAS — **"롯데호텔" 1위가 MOIS 공연장 인허가 `롯데호텔`(01040301) — 별칭 `롯데호텔` → `호텔롯데` 추가(Codex 인계)**

  2026-12-01 MOIS 공연장 적재로 사업장명 `(주)롯데호텔`인 공연장 행이 이름 일치 1위가 됐다(PinVi E2E SRCH-019). 452와 같은
  별칭 migration으로 숙박 `호텔롯데`(03010100, 같은 자리)를 앞에 둔다. 인계 내용은 handoff PR 본문, 해제 조건은 acceptance.

- [ ] T-OPS-CONSOLE-MAINT-LOGIN — **원장·운영 저장 표 정비 권한을 별도 LOGIN으로**

  ADR-100 단일 LOGIN이라 475의 정비 역할(`ktm_feature_service`)이 API와 같다 — 보존 삭제 함수·완료 `ops_action` 삭제를
  API도 할 수 있다. Manager와 정비 LOGIN을 나누고 `LEDGER_MAINTENANCE_ROLES`·보존 job DSN을 옮긴다.

- [ ] T-N3-MAP — **reconcile insertion page 하한 술어 배포 뒤 재측정**

  배포 뒤 n150 `dagster_shared` delta 창(1시간 이상)에서 Map reconcile page 문장(`runs JOIN run_tags … runs.id > (…) ORDER BY
  runs.id LIMIT`)의 call당 `shared_blks_hit+read`가 두 자리(배포 전 84,173)이고 sensor tick이 실패 없이 watermark를 옮기는지 본다.
  근거·규칙은 `architecture/performance.md` §8.2a.

- [ ] T-MA-ADMIN-SLOW — **관리자 지도의 시도 묶음 조회를 빠르게 한다**

  이름순 목록은 목표를 채웠고 관리자 시도 묶음은 못 채웠다. 관리자 묶음도 공개 지도처럼 좁은 집계 표 `feature_cluster_points`를 읽게 바꾸는 것이 다음 할 일이다.

- [ ] T-GEO-OLD-SIDO — **geo가 옛 시도 이름(강원도·전라북도)을 못 찾는 문제**

  새 이름으로 바꾸면 찾는 주소를 옛 이름으로는 찾지 못한다. 2026-12-22 운영에서 이 때문에 빠졌을 수 있는 것은 궁능·유산 행사 37건과 국가유산 1곳이다. 해제 조건은 acceptance.

- [ ] T-TEST-PARALLEL-LEFTOVERS — **통합 시험을 병렬로 돌리면 16건이 실패하는 문제**

  두 시험 파일이 자료를 남겨, 같은 DB를 쓰는 뒤 시험의 개수 비교가 어긋난다. 순서대로 돌리면(CI) 통과한다. 해제 조건은 acceptance.

- [ ] T-MAP-FIRST-LOAD-STATS — **경로·구역을 처음 한꺼번에 넣은 직후 전국 지도 목록이 느린 문제**

  통계가 낡은 동안 전국 목록이 10초를 넘길 수 있다. 전부터 있던 약점이다. 처음 적재 뒤 `ANALYZE`를 돌리는 방법부터 본다. 해제 조건은 acceptance. 미루는 까닭: 숲·산 자료가 더 늘지 않아 지금은 얻는 것이 적다.

- [ ] T-GEO-PARCEL-EUPMYEON — **geo의 지번 조회가 읍면을 비교하지 않는 문제**

  같은 시군구에 이름이 같은 리가 둘이면 다른 읍면의 좌표를 돌려줄 수 있다. geo에서 고친다. 해제 조건은 acceptance.

- [ ] T-GEO-GUESSED-CODES — **애매한 주소 답으로 저장된 행정코드를 세고 고칠지 정한다**

  2026-12-23 전의 적재는 geo가 하나로 정하지 못한 답의 행정코드도 저장했다. 원본이 그대로인 행에는 틀린 코드가 남는다. 해제 조건은 acceptance.

- [ ] T-PARKING-IDENTITY — **공영주차장 대조를 배포하고 첫 적재 결과를 확인한다**

  번호가 겹쳐 빠졌던 곳이 첫 적재에서 생긴다. 순서는 `runbooks/parking-identity.md`에 있다. 해제 조건은 acceptance.

- [ ] T-PARKING-ABSENT — **공개 파일에서 사라진 공영주차장을 어떻게 할지 정한다**

  이 적재는 사라진 장소를 숨기지 않아 옛 내용으로 남는다. 해제 조건은 acceptance.

- [ ] T-ADMIN-UNKNOWN-QUERY — **관리 목록 API가 모르는 조회 조건에 422를 준다**

  지금은 선언하지 않은 조건을 무시하고 거르지 않은 목록을 준다. 해제 조건은 acceptance.

- [ ] T-TRIGGER-LOOKUP-PLANS — **넣을 때마다 도는 확인 조회가 표 통계와 상관없이 기본 키로 읽게 한다**

  원천 표의 트리거 함수가 두 표를 한 문장으로 합쳐 읽는다. 통계가 "0행"인 표에 큰 묶음을 넣으면 기본 키가 아닌 색인을 처음부터 끝까지 훑는다. 행이 있는 표에서는 나타나지 않는다. migration 491로 고쳤고 배포가 남았다. 해제 조건은 acceptance.

- [ ] T-THEME-GENERATION-ONCE — **적재를 완결할 때 테마 후보를 한 번만 계산한다**

  `materialize_theme_candidate_generation`이 데이터셋 전체의 후보를 같은 문장 묶음 안에서 네 번 계산한다. 테마 규칙이 있는 데이터셋이 커질수록 완결이 `statement_timeout`에 가까워진다. 한 번 계산한 결과를 나눠 쓰게 고친다. 규칙이 없는 데이터셋(지방행정 인허가 등)은 이 계산을 하지 않는다. migration 491로 고쳤고 배포가 남았다. 해제 조건은 acceptance.

- [ ] T-NEARBY-NAME-SORT — **넓은 반경의 주변 조회를 이름순으로 보거나 드문 값으로 거를 때 첫 호출을 빠르게 한다**

  이름은 `features`에만 있어 반경 안의 장소를 모두 읽어야 정렬할 수 있다. 좁은 표(`feature_cluster_points`)에 이름을 더하는 설계를 다음 DB 변경과 함께 검토한다. 그때까지는 마감에 조회를 끊고 범위를 줄이라고 안내한다. 해제 조건은 acceptance.

- [ ] T-PLACE-ATTRIBUTE-FILTER — **장소 속성 필터의 조회 방식 개선**

  구현했다. 배포 뒤 운영에서 필터를 켠 조회와 끈 조회를 한 번 재면 닫는다(`docs/deploy.md`의 마이그레이션 490 절).

- [ ] T-STD-PARK-REP-NO-COORD — **같은 공원 묶음에서 좌표가 있는 행을 대표로 먼저 고른다**

  좌표 없는 행의 기준일이 더 늦으면 그 행이 대표가 되어 식별 키가 그 행의 주소로 바뀐다. 전부터 있던 동작이다. 해제 조건은 acceptance.

- [ ] T-REPSRC-QUEUE-NOTIFY — **재투영 대기열 경고를 운영 콘솔 알림으로 이을지 정한다**

  지금은 정비 작업의 경고 기록과 metadata에만 남는다. 해제 조건은 acceptance.

- [ ] T-DEDUP-REVIEW-MOBILE — **좁은 화면의 중복 검토에서 작업 단추를 바로 보이게 한다**

  390px에서는 상태와 작업 단추가 표의 오른쪽 끝에 있어 옆으로 밀어야 보인다. 해제 조건은 acceptance.

- [ ] T-UPLOAD-VALIDATION-KOREAN — **업로드 검증 결과에 남은 영어를 한국어로 바꾼다**

  오프라인 업로드 화면의 검증 결과에 "issues"와 "preview"가 남아 있다. 해제 조건은 acceptance.

- [ ] T-CONSISTENCY-STATUS-ALL — **정합성 이슈의 상태 "전체"가 모든 상태를 보인다**

  화면은 "전체"에서 `status`를 빼고 보내는데 API의 기본값이 `open`이라 열린 이슈만 온다. 명세를 바꿔야 할 수 있어 따로 다룬다. 해제 조건은 acceptance.

- [ ] T-VERSION-COMMIT — **배포한 API의 `/version`이 이미지 커밋을 보인다**

  코드가 이미지에 없는 이름을 읽어 늘 비어 있었다. 고쳤고, 배포한 뒤 한 번 확인하면 닫는다. 해제 조건은 acceptance.

- [ ] T-LEAVE-GUARD-DOUBLE-BACK — **저장 중에 뒤로 가기를 두 번 해도 확인 창이 남지 않게 한다**

  확인 창이 떠 있는 동안 저장이 끝나고 뒤로 가기를 한 번 더 하면, 화면은 이동하고 창만 남을 수 있다. 자료를 잃지는 않는다. 해제 조건은 acceptance.

**숲·산 이전(2026-12-22 소유자)** — 옮겨 간 weather·transport 문서 정리(`T-DOCS-MOVED`)는 `tasks-done.md`로 옮겼다. 전체 순서는 kor-travel-forest의 이전 계획이 정본이다.

- [ ] T-FOREST-RETIRE — **숲·산 항목과 그 문서를 Map에서 지운다**

  코드, 일정, 등록, 시험은 #1728에서 지웠다(ADR-139, 487). 남은 것은 운영 자료 삭제와 배포 확인이다. 해제 조건은 acceptance.

- [ ] T-AREA-NOTICE-LEFTOVER — **쓰는 원천이 없어진 면·공지 코드를 정리한다**

  `containing-areas` API, 공지 snapshot 적재, 실행 manifest 장치, 지도 응답 `mountain_name`이 남았다. 해제 조건은 acceptance.
