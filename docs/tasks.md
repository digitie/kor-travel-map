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
옮겼다. 기준선으로 `T-READ-06`을 채택했으나 구현이 40% 기준에 못 미쳐 보류했다(브랜치 보존). 새 발견 `T-READ-09`·`10`은
운영 반영됐고 조용한 창 probe 재측정을 기다린다(`T-READ-13`도), `T-READ-07`은 둘째 스냅샷(2026-12-03)으로 판정했고 alembic 469 PR이 운영 회전을 기다린다. `T-READ-12`는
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

- [ ] T-LOAD-LOCK-WAIT — **동시 provider 적재가 `feature-curation-write`를 30초만 기다리고 55P03으로 죽는다**

  1안(대기 상한)은 #1348, 2안(스트리밍 snapshot은 다 받은 뒤 짧게 쓴다, ADR-113)은 #1350으로 머지됐다. 3안(대기가 끝나면 받아
  둔 입력으로 쓰기만 다시 연다, 총 예산 1시간 — 등산로 33분 보유 대응)은 브랜치 `fix/load-lock-wait-queue`. 해제 조건은 acceptance
  §T-LOAD-LOCK-WAIT. 큐 경로 executor transaction의 받는 동안 `idle in transaction`은 남는다(ADR-113 결정 4).

- [ ] T-DAGSTER-CLIENT-LOGGERS — **Manager `dagster.yaml` `managed_python_loggers`에 `kortravelmap.client`·`kortravelmap.infra` 추가**

  Map client·infra의 Python 로그(fence 다시 열기·잠금 대기 실패 등)가 Dagster event log에 닿지 않는다. 다시 열기 사건은
  #1611이 `context.log`로도 싣지만 그 밖의 client 로그는 컨테이너 stdout뿐이다. Manager 저장소 변경. 해제 조건은 acceptance.

- [ ] T-HERITAGE-ENRICH — **국가유산 Feature 보강: 누락 기록·설명·운영 정보·도로명 주소**

  안동 하회마을(국가민속문화유산) 기록이 없다. 국가유산 Feature에 설명·운영시간·요금·이미지·전화가 비어 있고 영월 고씨굴은
  도로명 주소가 없다(2026-11 PinVi live e2e, 봉화·영주·안동). provider 응답에 있는 값부터 매핑한다. 해제 조건은 acceptance.

- [ ] T-DEDUP-MEDIA-HERITAGE — **dedup 규칙 검토: 미디어 명소 vs 국가유산 중복**

  `media_famous_place`(MCST)와 국가유산이 같은 장소로 두 번 나온다 — 도산서원(약 300 m), 소수서원. 거리·이름(지역명 접두
  "안동 도산서원")·분류 기준으로 dedup 후보에 오르는지 확인하고 규칙을 고친다. 해제 조건은 acceptance.

- [ ] T-EVENT-QUARANTINE-RELEASE — **원천 보완 뒤 행사 품질 격리 자동 해제(결정: 자동 해제, 구현 PR #1613)**

  `provider_event_required_details_v1`(옛 `provider_initial` 생성 격리 포함) 격리만 원천이 채우면 풀고, 장소 없는 옛 KHA는 후계가 있으면 은퇴(provider-contract §7.1). 남은 것: 배포 뒤 수 확인. 해제 조건은 acceptance.

- [ ] T-CURATION-PUBLIC-REVISION — **공개 명단의 버전을 공개 내용의 변화와 묶는다**

  연결된 Feature만 바뀌면(지오코딩 갱신 등) 내용 해시는 바뀌는데 버전은 그대로라 PinVi가 갱신을 거절한다. 두 여행 명단은 항목 행의 변경까지만 반영한다. 방향과 해제 조건은 acceptance.

- [ ] T-CURATION-EXTERNAL-ID-DUP — **`external_item_id`를 바꾼 양조장이 두 번 공개되지 않게 한다**

  관리자 API로 항목의 `external_item_id`를 바꾸면 다음 수집이 같은 양조장을 새 항목으로 넣어 둘 다 공개된다. 바뀐 항목은 원천에서 빠져도 숨지 않는다. 해제 조건은 acceptance.

- [ ] T-FUEL-REF-MISSING — **`transport_ref`가 없는 주유소 56곳을 채우거나 퇴역시킨다**

  키가 없어 PinVi가 가격 카드를 열 수 없다. 오피넷 ID는 Map에 저장돼 있어 채울 수 있지만, 대부분 원천에서 더는 보이지 않는다. 해제 조건은 acceptance.

- [ ] T-TRANSPORT-PLACES — **저장된 휴게소·공항의 검색 순위 확인만 남음**

  첫 적재는 끝났고, 새 교통 시설은 ADR-138 뒤 Map에 싣지 않는다. 남은 것은 운영 공개 검색 두 가지다. 해제 조건은 acceptance.

- [ ] T-TRANSPORT-REF-OWNED — **`facility_info.transport_ref`를 원천 소유로(운영자 override·수동 생성이 위조 키를 공개하지 못하게)**

  지금은 운영자 `place.facility_info` override나 수동 Feature가 임의 `transport_ref`를 실어 공개 상세에 낼 수 있고, override는 원천 갱신을 굳힌다. `visitor_info`(migration 460)처럼 다룬다. 해제 조건은 acceptance.

- [ ] T-KNPS-DATA-GAPS — **KNPS 대피소 최종 UI 확인만 남음**(원천 형식 오류는 해소)

  원천 형식 오류(python-knps-api#17)는 PR18·19로 해소, prod 22건 적재·월간 schedule 정상(2026-12-04 확인). PinVi UI 확인만 남았다.
  해제 조건은 acceptance.

- [ ] T-TRIP-DATA-GAPS — **#1459 여행 시나리오 공백 잔여: 관광지 원천·검색 별칭·concierge 분류**

  지역 검색·좌표 fallback은 2026-11-09에 넣었다. TourAPI place 원천 부재·이름이 다른 명소의 별칭·concierge 해수욕장 제안 원인이 남았다. 해제 조건은 acceptance.

- [ ] T-TOURAPI-LOAD — **TourAPI 관광지·문화시설·레포츠 운영 적재·schedule 켜기(#1459)**

  코드는 migration 441과 함께 들어간다. 첫 적재(11-10 수동)·daily schedule 활성(2026-11-24)은 됐다. #1459 검색 확인이 남았다. 해제 조건은 acceptance.

- [ ] T-MARKET-LOAD — **전통시장·특화거리 표준데이터 운영 적재·schedule 켜기(#1459)**

  원천은 포털 공개 파일(서비스키 불필요)로 바뀌었다. 두 dataset 첫 적재(11-10 수동)·schedule 활성(2026-11-24)은 됐다. 검색 확인이 남았다. 해제 조건은 acceptance.

- [ ] T-MOIS-AUTHORITY-KEY — **인허가 34개 업종에서 덮여 빠진 장소를 되살린다**

  2027-01-04 적재 전에 486을 배포하고 원본을 다시 받는다. 업종별 원본 행 수가 파일과 같고, 이미 있던 장소의 번호가
  그대로이며, 빠졌던 장소가 적재되면 끝난다. 절차는 `runbooks/mois-authority-identity.md`에 있다.

- [ ] T-GEO-FORWARD-RETRY — **주소로 좌표를 찾지 못한 장소를 geo 자료가 바뀌면 다시 묻는다**

  원천 좌표가 없는 행은 주소로 한 번 묻고, 찾지 못하거나 답의 시도가 달라 버리면 점 없이 적재한다. 내용이 같으면 다음
  적재가 건너뛰어 geo 자료가 좋아져도 다시 묻지 않는다. 지금은 지오코딩 스탬프가 역지오코딩한 행만 구분하므로 "주소로
  물었지만 버림"을 따로 남겨야 한다. 버린 수는 run 결과의 `geo_sido_conflicts`와 `mois_forward_geocode_misses`로 본다.

- [ ] T-MOIS-LODGING-FIRST — **MOIS 숙박을 먼저 적재하고 통칭으로 찾는다**

  42종 중 12종만 적재됐다(2026-11-09). 구현은 #1466으로 머지, 숙박 적재는 11-10~11에 끝났다. 남은 것: #1615(geo 일시 장애
  뒤 이어 달리기 자동 재개·우선 업종 설정), MCST 검토 큐 MOIS master 병합, 전체 사슬 봉인. 해제 조건은 acceptance.

- [ ] T-COMMON-PLAN-20261117 — **Common 공통화 재조사 계획의 Map 소유 task 추적** (문서 포인터)

  kor-travel-common `docs/plan/commonization-plan-2026-11-17.md`의 Map 몫은 Common `T-480b`·`T-418`·`T-416`(정확 Node/npm 핀 — 2026-11-17 채택, Node 26.13.1, ADR-124)·`T-417`(2026-11-18 완료 — guard ref `0dec954`)·`T-419`·`T-415`다.
  범위와 수용 기준은 Common 상세 task가 소유한다. 해제 조건은 acceptance.

- [ ] T-READ-06 — **검색 순위 비교 키 사전 계산** — **보류**(기준 미달 보류, 브랜치 보존 — 2026-11-23)

  구현 브랜치 `feat/t-read-06-search-keys`(`8ecb449e`, 미머지)는 순서 동등을 보였지만 부산 맛집 p50 감소가 약 25%로 40%
  기준에 못 미쳤다. 재개 조건: 소유자가 기준을 조정하거나 남은 비용(후보 팔·중복 접기)을 줄일 방법이 생길 때.

- [ ] T-READ-07 — **`features` 색인 정리와 HOT 갱신 회복(측정 뒤)** — 2026-12-04 판정·469 PR, 운영 회전 대기

  15일 두 스냅샷으로 `idx_features_updated_keyset`(14.9일 탐색 0, 같은 키 비부분 색인이 대체)만 지운다(alembic 469). HOT은
  `updated_at`이 남는 admin 색인에 있어 불가 — fillfactor 90은 넣지 않는다. [보고서](reports/2026-12-04-read07-second-snapshot.md).
  남은 것: 회전 뒤 D2·tier-1, 셋째 스냅샷.

- [ ] T-READ-08 — **`features` autovacuum 문턱을 표에 맞춘다(0단계)**

  autovacuum이 한 번도 돌지 않아 all-visible이 58%다. 먼저 재고, 표 단위 autovacuum 설정을 migration으로 넣어
  적재 24시간 뒤 all-visible 95% 이상을 확인한다.

- [ ] T-READ-09 — **100 km 근처 조회를 공개 읽기 마감 안으로** — 운영 반영됨, 조용한 창 재측정 대기

  기준선 p50 5,200 ms([기준선](reports/2026-11-19-read-baseline.md) §6.1). primary source를 page 행에만, 거리순 GiST KNN.
  2026-12-04 점검: 남은 것은 소유자 승인 조용한 창의 harness·probe 재측정뿐이다. 해제 조건은 acceptance.

- [ ] T-READ-10 — **전국 저배율 집계(sido, 전 kind) 단축** — 454·455 운영 반영됨, 조용한 창 재측정 대기

  기준선 p50 1,231 ms([기준선](reports/2026-11-19-read-baseline.md) §6.2). 454·455로 n150 합성 1,297 → 255 ms.
  2026-12-04 점검: prod head 468이라 둘 다 적용됐다 — 소유자 승인 조용한 창 harness 재측정으로 해제(acceptance).

- [ ] T-READ-13 — **관리자 대표 원천을 쓰기 시점에 유지(ADR-125, alembic 459)** — 운영 반영됨, 지연 측정 대기

  `sort=provider` 2.7 s·드문 dataset 이름 정렬 19~44 s를 trigger 유지 사본의 색인 keyset으로 바꿨다. 2026-12-04 점검: F10
  0건(11-30~12-03 보고). 남은 것은 관리자 목록 세 경우 100 ms 미만 측정(조용한 창). 해제 조건은 acceptance.
- [ ] T-HIKE-COURSE — **등산 코스(ADR-128) 운영 재적재와 PinVi 일정 추가 확인**

  Map 이미지 회전 뒤 산림청 등산로·KNPS 탐방로 job을 한 번씩 돌려 구간 57,664건을 코스 약 14,438건으로 바꾼다.
  해제 조건은 acceptance.

- [ ] T-HIKE-WITHDRAWAL-VERIFY — **철회 영속(alembic 461) 배포 뒤 확인**

  2026-12-04 점검: 모순(B) 0, 철회 분포(A)·`source_entities` 통계(C)는 배포 뒤 값만 있다(전 값 미기록). KNPS 탐방로 run 없음.
  전 값 없이 닫을지 소유자 결정, 아니면 다음 KNPS 탐방로 run 뒤 재확인. 조건은 acceptance.

- [ ] T-HIKE-SOURCE-SHRINK — **등산 원천 행 수 급감 가드(직전 성공 run 대비 하한)**

  중첩 zip이 깨지면 krforest `spatial.py`가 그 파일을 조용히 건너뛰어 원천이 일부만 온다. 50% 커버리지 가드는 이를 못
  잡는다. 직전 성공 run의 `course_segments_source` 대비 하한과 해제 경로를 둔다. 조건은 acceptance.

- [ ] T-HIKE-EMPTY-RUNBOOK — **등산 코스 run "원천 구간 0행" Failure 운영자 조치 runbook 한 줄**

  #1575 (c) 가드가 run을 멈췄을 때 무엇을 확인·재시도하는지 runbook에 적는다. 조건은 acceptance.

- [ ] T-HIKE-SOURCES — **산림청 코스·숲길 원천(거리·소요시간·난이도 보유) 추가 적재 검토**

  `3034022`·`3034163`·`15113562`·`15110618`·100대명산(`15112801`·`15098177`)은 카탈로그에만 있고 적재하지 않는다.
  둘레길 이름은 원천 DBF 이중 인코딩으로 복구 불가 — 숲길 API(`15002725`)로 대체할지 함께 본다.

- [ ] T-UNUSED-SEARCH-KEYS — **쓰지 않는 Kakao·NAVER·Google Places 키 설정 정리**

  설정 항목만 있고 읽는 코드가 없다. 쓸 계획이 없으면 설정, compose, 예시 파일에서 함께 뺀다.

- [ ] T-SEOUL-BOOKS-KEY — **서울 책방 수집이 공공데이터포털 키에 막히지 않게 한다**

  서울 열린데이터광장 키만 쓰는데도 공용 resource가 공공데이터포털 키를 먼저 확인한다.

- [ ] T-KNPS-TRAIL-GEOM — **KNPS 탐방로 geometry 결함 8구간 원인 규명**

  원인 판정(2026-12-04): 원천 관리번호가 4자리 공원사무소에서 유효숫자 두 자리로 뭉개져 1,277구간이 12개 선으로
  이어졌다. python-knps-api PR#24 머지 → Map 핀 → 배포 → knps_trails 재적재가 남았다. 해제 조건은 acceptance.

- [ ] T-VISITOR-INFO-FOLLOWUP — **방문 안내(ADR-126) 후속 3건 배포 확인 — 잘림 표시·override 원천 소유·신선도**

  2026-12-04 점검: 460 루틴·op 요약 로그·freshness 6,668행·override 0건은 확인. 남은 것: 공개 상세 `truncated_fields`
  확인(공개 키 없음 — service token 경로는 소유자 승인)과 서비스 목록 완전성 가드(코드). 해제 조건은 acceptance.

- [ ] T-PET-SHIM-REMOVE — **TourAPI 반려동물 op 제거(ADR-126 개정 2026-11-30)의 읽기 shim 제거**

  prod 읽기 전용으로 관광지 `raw_data`의 `pet` 상세 묶음과 `visitor_info.pet_policy`가 0건임을 확인한 뒤
  `PlaceVisitorInfo`의 `_without_retired_pet`과 그 시험을 지운다. 해제 조건은 acceptance.

- [ ] T-SECONDARY-VISITOR-INFO — **보조 원천의 방문 안내를 공개 `visitor_info_supplements`에 싣기(ADR-133 결정 3)**

  #1587(위키백과 보조 안내) 계약이 머지된 뒤 비대표 primary 원천의 `visitor_info`를 같은 목록에 더한다. 조건은 acceptance.

- [ ] T-REPSRC-F11 — **정합성 검사 F11: base에 대표가 아닌 연결 원천 값(ADR-133 "확인" 첫 질의)**

  ADR-133 리뷰 후속(등록만). 정합성 job에 넣어 0이 아닌 날을 보고한다. 조건은 acceptance.

- [ ] T-REPSRC-QUEUE-AGE — **재투영 대기열 나이·보류 행 감시(ADR-133)**

  ADR-133 리뷰 후속(등록만). 오래 남은 행·`attempts` 5 이상 보류 행을 경보로 낸다. 조건은 acceptance.

- [ ] T-REPSRC-ADMIN-PROVENANCE — **관리자 API에 field별 base 출처(대표 원천·보조 관측) 노출(ADR-133)**

  ADR-133 리뷰 후속(등록만). 지금은 runbook `representative-source-base.md`의 SQL로만 본다. 조건은 acceptance.

- [ ] T-REPSRC-FANOUT-BATCH — **ADR-133 fan-out 왕복을 chunk 단위로 묶기**

  ADR-133 리뷰 후속(등록만). 지금은 바뀐 행마다 색인 조회 한 번 + 대상마다 procedure 한 번이다. 조건은 acceptance.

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

- [ ] T-STD-REVIEW-LOWS — **표준데이터 공개 파일(ADR-132) 리뷰 잔여 Low 4건**

  철회 entity 재부재 판정, 기관 부재 검사 해제 조건, 먼 거리 분할 키의 index 의존, 시군구 개칭 re-key. 리뷰 판정은 머지
  가능 — 후속으로만 등록한다. 조건은 acceptance.

- [ ] T-WRITER-DRAIN-RESTORE — **writer-drain restore가 멈춘 sensor를 원래 상태로 되돌리지 않고 다시 start한다**

  `writer_drain_service.py` `_restore_instigations`는 pause 전 RUNNING 항목을 `startSensor`/`startSchedule`로 켤 뿐 이전
  상태(코드 기본 RUNNING이면 `reset*`)·cursor를 복원하지 않는다. 수정 PR #1621(alembic 470·contract v2, 머지 대기). 해제 조건은 acceptance.

- [ ] T-DAGSTER-FREEZE-ROTATION-RESET — **rotation freeze 스크립트가 `start*`로 되살려 코드 기본 STOPPED schedule 48개가 명시 RUNNING이다**

  n150 `~/freeze1122d.py`·`~/freeze_all.py`는 restore를 `start*`로 해 저장 RUNNING 행을 만든다(Map RUNNING 61개 전부
  `canReset`=true, #1621 운영 리뷰). rotation을 `scripts/n150/dagster-freeze.py`(`reset*`)로 바꾸고 그 48개를 감사한다. 해제 조건은 acceptance.

- [ ] T-CONSISTENCY-DEDUP-STATUS — **정합성 보고 행에 dedup refresh 상태 남기기**

  보고가 dedup보다 먼저 도는 지금 `ops.feature_consistency_reports` 행만 보는 사람은 refresh 부분 실패를 못 본다. 직전 refresh
  결과를 저장할 자리(새 표 또는 기존 행 갱신)가 필요해 스키마 변경을 따로 설계한다. 해제 조건은 acceptance.

- [ ] T-DEDUP-F7-BACKLOG — **2026-11-30 F7 32건을 관리자 UI에서 판정(북카페 병합·다시서점·더샵갤러리 거절)**

  재채점은 행을 닫지 않는다 — 판정은 관리자 몫이다. 목록과 지침은 runbook `dedup-review-rescore.md` §4, 해제 조건은 acceptance.

- [ ] T-F1-THEME-EMPTY-SNAPSHOT — **MCST 테마 붙임 apply가 빈 snapshot을 받으면 판정이 전부 지워져 F1 면제가 사라진다**

  enrichment link가 20개 미만인 dataset은 빈 snapshot이 `_loses_too_much`를 통과해 판정을 다 지우고, 옛
  ambiguous·unresolved·부재 entity가 F1 ERROR로 돌아와 batch 게이트를 막는다(#1591 리뷰 N2, 등록만). 해제 조건은 acceptance.

- [ ] T-F1-APPLY-WATERMARK — **F1 MCST 면제 경계를 판정 행이 아닌 dataset별 apply 워터마크로**

  지금 경계는 그 dataset 판정 행의 최신 `decided_at`이라 판정이 지워지면 경계도 사라진다(손실 가드로 막을 뿐이다).
  dataset별 `last_applied_at`을 따로 저장하고 F1이 그것을 읽게 한다(#1620 리뷰 근본 수정). 해제 조건은 acceptance.

- [ ] T-MCST-FAILURE-ALERT — **`feature_place_mcst_culture_job` 실패를 알린다**

  2026-11-02 실패가 8일 동안 아무도 몰랐다. failure sensor 또는 `ops.system_log` 기록으로 dataset 실패(손실 가드 거부
  포함)가 운영자에게 보이게 한다(#1620 리뷰 후속). 해제 조건은 acceptance.

- [ ] T-F1-PRICE-ENTITY-INDEX — **F1 가격 응답 면제용 `feature.feature_price_values.source_entity_key` 인덱스**

  F1의 가격 계보 면제가 `feature_price_values`를 `source_entity_key`로 찾는데 그 열에 인덱스가 없다(2026-11-30 prod F1 전체
  약 0.2초라 지금은 등록만 — #1591 리뷰 후속). 가격 표가 커져 정합성 보고가 느려지면 집는다. 해제 조건은 acceptance.

- [ ] T-MATCH-SELECTORS-REST — **선택자를 `/features` 목록·search·nearby로 넓히고 옛 `kind`·`category`를 없앤다(Map PR-3·5·7)**

  서명 keyset cursor 설계가 선행이다. 단계·종료 조건(적중 14일 연속 0건)은 설계 문서 §8, 해제 조건은 acceptance.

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

- [ ] T-MA-ADMIN-SLOW — **관리자 지도 종류별 조회 배포 후 실측과 목록 검색 개선**

  지도에서 요청하지 않은 종류의 공간 연산을 생략한다. 목록의 2만 행 선조회는 로컬 실측에서 느려져 제외했다.
  배포 뒤 시도 집계와 이름 정렬 목록의 운영 지연을 다시 측정한다. 후보 ILIKE 비용은 별도로 추적한다.

- [ ] T-GEO-OLD-SIDO — **geo가 옛 시도 이름(강원도·전라북도)을 못 찾는 문제**

  새 이름으로 바꾸면 찾는 주소를 옛 이름으로는 찾지 못한다. 2026-12-22 운영에서 이 때문에 빠졌을 수 있는 것은 궁능·유산 행사 37건과 국가유산 1곳이다. 해제 조건은 acceptance.

- [ ] T-TEST-PARALLEL-LEFTOVERS — **통합 시험을 병렬로 돌리면 16건이 실패하는 문제**

  두 시험 파일이 자료를 남겨, 같은 DB를 쓰는 뒤 시험의 개수 비교가 어긋난다. 순서대로 돌리면(CI) 통과한다. 해제 조건은 acceptance.

- [ ] T-MAP-FIRST-LOAD-STATS — **경로·구역을 처음 한꺼번에 넣은 직후 전국 지도 목록이 느린 문제**

  통계가 낡은 동안 전국 목록이 10초를 넘길 수 있다. 전부터 있던 약점이다. 처음 적재 뒤 `ANALYZE`를 돌리는 방법부터 본다. 해제 조건은 acceptance.

- [ ] T-GEO-PARCEL-EUPMYEON — **geo의 지번 조회가 읍면을 비교하지 않는 문제**

  같은 시군구에 이름이 같은 리가 둘이면 다른 읍면의 좌표를 돌려줄 수 있다. geo에서 고친다. 해제 조건은 acceptance.

- [ ] T-GEO-GUESSED-CODES — **애매한 주소 답으로 저장된 행정코드를 세고 고칠지 정한다**

  2026-12-23 전의 적재는 geo가 하나로 정하지 못한 답의 행정코드도 저장했다. 원본이 그대로인 행에는 틀린 코드가 남는다. 해제 조건은 acceptance.

- [ ] T-ADMIN-FEATURE-CODE-CHECK — **관리자가 넣은 행정코드와 좌표가 서로 맞는지 서버에서 확인한다**

  지금은 화면만 막고 서버는 코드의 자릿수만 본다. 코드끼리 안 맞으면 422로 거절하고, 좌표와 안 맞으면 등록 뒤 점검 목록에 올린다. 해제 조건은 acceptance.

**숲·산 이전(2026-12-22 소유자)** — 옮겨 간 weather·transport 문서 정리(`T-DOCS-MOVED`)는 `tasks-done.md`로 옮겼다. 전체 순서는 kor-travel-forest의 이전 계획이 정본이다.

- [ ] T-FOREST-SOURCE — **숲·산 직접 수집을 forest 내보내기로 바꾼다**

  계획: kor-travel-forest `docs/plans/forest-data-migration.md`(병합 전, [forest PR #2](https://github.com/digitie/kor-travel-forest/pull/2)에만 있다). 선행: forest가 n150에서 내보내기를 제공한다. `feature_id`와 내용이 같은지 전부 비교한 뒤 forest 내보내기로 바꾼다. 겹치는 자료 12개의 수집은 2026-12-23에 먼저 멈췄다(`runbooks/common-dagster.md`).

- [ ] T-FOREST-RETIRE — **숲·산 항목과 그 문서를 Map에서 지운다**

  선행: PinVi가 forest를 직접 읽고 저장된 여행 장소의 id 연결이 끝난다. 수집, 데이터, 화면과 함께 forest로 옮긴 문서도 지운다.
