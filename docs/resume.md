## 2026-12-18 — 공용화 2단계 채택(PR #1685, common py 1.8.1·ui 1.6.1 정식 고정)

- 운영 화면 parity·관리 세션/BFF·AC-17 roles fail-closed·백업 표·지도 표시 불가 채택. 이 PR의 새 migration 없음(480은 main).
- 다음: live e2e `ops-c7-schedule-write`·`ops-c7-update-request-write`·`ops-c7-read-auth`를 새 화면으로 다시 쓴 뒤 옛 쓰기 route 삭제.

## 2026-12-13 — 공용 운영 콘솔 P1(T-OPS-CONSOLE)

- 백엔드는 #1649 원장, #1651 Dagster 브리지, #1650 텔레메트리, #1654 provider 호출 기록 순으로 확인한다.
- 관리 UI는 공용 UI 0.2.12의 로그·호출 탐색기와 요청 타임라인을 쓴다. 원장 재설정 시 첫 쪽을 다시 읽고 구독을 이어 간다.
- 운영 회전 전에 Manager에서 Map 브리지 활성화 및 로그 자격 전달을 확인하고 PinVi의 Map OpenAPI digest를 맞춘다.

## 2026-12-05 — F1 MCST 면제 경계를 apply 워터마크로(T-F1-APPLY-WATERMARK, PR #1637 draft — 머지 금지)

- alembic `473_theme_attach_watermark`(backfill = 판정 최신 `decided_at`). 다음: 리뷰 2인 → 머지 직전 head 재확인(재번호).
## 2026-12-05 — MCST job 실패 운영 로그·알림(T-MCST-FAILURE-ALERT, PR #1638 draft — 머지 금지)

- (퇴역) `mcst_job_failure_sensor`·`record_dagster_run_failure`는 운영 콘솔 브리지 실패 서명·경보로 대체됐다(PR #1651, alembic 476).
## 2026-12-04 — 해수욕장 이름 갈리는 쌍 근접 규칙(브랜치 `feat/beach-dedup-proximity`, PR #1626 draft — 머지 금지)

- `T-BEACH-MERGE-OWNERSHIP` 넷째 항목: dedup 진입 규칙 `score_or_proximity`(근접 600 m 상수·상호 최근접, 점수는 전수 비교),
  alembic `472_dedup_proximity_rule`(#1617의 471 뒤로 재번호). journal 같은 날. 다음: CI green → 소유자 머지 → **PinVi admin
  exact 재vendor**(`match_rule` enum 추가, 회전보다 먼저) → 배포 뒤 acceptance 넷째 항목 수 기록.
## 2026-12-04 — schedule 기본 상태 코드 정본화·회전 reset(T-DAGSTER-FREEZE-ROTATION-RESET, 브랜치 `feat/schedule-default-running`, PR #1631 — 리뷰 2인 승인·반영 뒤 머지)

- prod에서 켠 schedule 48개를 `schedule_defaults.RUNNING_BY_DEFAULT_SCHEDULES`로 기본 RUNNING. `dagster-freeze.py` unfreeze는
  코드 기본 RUNNING → `reset`, 기본 STOPPED인 예외만 `start` + `override` 줄. journal 같은 날.
- 리뷰 반영: dev gate `KOR_TRAVEL_MAP_DAGSTER_DEFAULT_SCHEDULES=stopped`(run-admin-stack 기본), 기본값 내림 drift는
  start 대신 reset, rollback·승격 규칙(`scripts/n150/README.md` §코드 기본값이 정본).
- 다음: 배포 뒤 n150 `dagster-freeze.py status`로 override가 continuation sensor뿐인지 확인 → 소유자가 회전 스크립트를
  이 도구로 전환. MOIS continuation sensor 유지 여부는 소유자 결정.

## 2026-12-04 — 해수욕장 병합 대표·목록 소속(T-BEACH-MERGE-OWNERSHIP, alembic 471, PR #1617 draft — 머지·배포 금지)

- 소유자 결정: 해수욕장 범주(`01050100`)는 해양수산부가 늘 대표(범주별 대표 원천 우선순위 — 일반 장치, ADR-133 결정 1 개정·
  설계 문서 결정 8), 공개 해수욕장 목록 소속 = 해양수산부 원천 연결. 보조 방문 안내 공개(`T-SECONDARY-VISITOR-INFO`)와 이름이
  갈리는 해수욕장 쌍 검토 큐 규칙은 별도 PR(#1627·#1626, 부재 은퇴 #1625). migration 번호 조정안: #1616 469, #1621 470,
  #1617 471, #1626 472(앞 PR 착지 뒤 재번호). 배포·해제 순서: #1625 + khoa 수동 1회 → #1627 → #1617 → #1626 → PinVi
  재vendor + `T-WIKIPEDIA` ⑤ → `beach-merge-hold.md` "해제"(PinVi가 provider 보조 안내를 그리기 전에는 보류 유지).
## 2026-12-04 — writer-drain restore 정확 복원(브랜치 `fix/writer-drain-restore-exact` — 머지 금지, 리뷰 2인 대기)

- alembic 470·contract v2. journal 같은 날. 다음: CI green → 리뷰 2인 → 소유자 판단으로 머지 → API 이미지 회전.

## 2026-12-04 — Map Valkey 상태 저장소 감시(브랜치 `feat/valkey-state-audit`, PR #1629 — 리뷰 2인 승인·반영 뒤 머지)

- n150 읽기 전용 감사 `scripts/n150/valkey-state-audit.sh`(메모리 비율·고아 세대 키) + Manager plane watchdog `map_valkey_state`
  (별도 Manager PR). journal 같은 날. 리뷰 반영: 데이터셋 0개는 주의(1), 응답 모양 검증 뒤 산술(아니면 2). 다음: Manager 배포 뒤 경보 확인.
## 2026-12-04 — kor-travel-common ui 0.2.9·tokens 0.1.10 채택(브랜치 `feat/common-ui-0.2.9`, PR #1628 — 머지 보류)

- common-ref b1367d7, vendor ui 0.2.9·tokens 0.1.10, 앱 variant 전환 눌림 제거(파일 칩·정렬 방향 outline 고정, 데이터셋 토글은
  `aria-expanded`만), "다음/첫 로그 페이지" 문구 통일. journal 같은 날. 다음: CI green → 머지 순서 보류 해제 뒤 머지 → 다음
  Map/PinVi rotation(PinVi #861 짝).
## 2026-12-04 — 보조 원천 방문 안내 공개(`T-SECONDARY-VISITOR-INFO`, PR #1627 — 머지 금지)

- 공개 상세 `visitor_info_supplements`에 `source=provider` 항목(대표가 아니고 대표와 같은 dataset도 아닌, 지금도 primary인,
  철회 안 된 활성 원천의 `visitor_info`)을 싣는다. migration 없음. OpenAPI는 설명 문자열만(user·admin), types 2곳·계약 지문
  갱신. journal 같은 날.
- **PinVi는 지금 provider 항목을 건너뛴다**("Map이 아직 채우지 않는다"는 주석은 PinVi 쪽에 있다) — 이 PR로 PinVi 화면은
  바뀌지 않는다. 배포 확인은 Map API로 한다(`curl …/v1/features/{id}`의 `visitor_info_supplements[].source == "provider"`).
  PinVi가 그리는 것은 PinVi 재vendor + T-WIKIPEDIA ⑤ 단계다.
- 묶음 배포 순서: #1625 + khoa 수동 run → #1627(이 PR) → #1617 → #1626 → PinVi 재vendor + T-WIKIPEDIA ⑤(PinVi가 provider
  항목을 그림) → 해수욕장 병합 보류 해제.
## 2026-12-04 — 해양수산부 해수욕장 부재 은퇴(PR #1625 draft — 머지·배포 금지)

- 원천에서 빠진 2곳이 옛 이름으로 활성이던 결함 수정(snapshot 부재 은퇴 + 완전성·하한·부재 비율·시도 묶음 가드). migration
  없음. 배포 뒤 khoa job 수동 1회(KST 05:45~07:00 밖, #1626 전) — 두 곳만 은퇴, 275 → 273. 순서: #1625 + 수동 run → #1627 →
  #1617 → #1626 → PinVi 재vendor + T-WIKIPEDIA ⑤ → 병합 보류 해제. 확인 `T-KHOA-BEACH-RETIRE`.
## 2026-12-04 — Valkey 옛 세대 누수 수정(PR #1618 초안 — 머지 금지)

- 세대 쓰기 Lua 원자화(current면 쓰지 않음) + 잠금 직후 고아 정리. journal 같은 날. 다음: CI → 소유자 판단으로 머지 → 다음
  rotation → 감사 스크립트(#1629)로 `transport.fuel_stations` 고아 16 → 0 확인(acceptance §T-STATE-VALKEY-GEN-LEAK 셋째 조문).
## 2026-12-04 — KNPS 탐방로 구간 id 뭉개짐(브랜치 `fix/knps-trail-segment-id` — 머지 금지)

- 원인·수정은 journal 같은 날. 다음: python-knps-api PR#24 squash 머지 → Map 핀을 머지 커밋으로 → CI green → 소유자 판단으로
  머지 → 회전 뒤 `feature_geometry_knps_records_job`(knps_trails) 1회(acceptance `T-KNPS-TRAIL-GEOM`).
## 2026-12-04 — T-READ-07 둘째 스냅샷 + alembic 469(브랜치 `perf/t-read-07-second-snapshot`, draft PR — 머지 금지)

- 판정: `idx_features_updated_keyset`만 지운다(14.9일 탐색 0, 같은 키 비부분 색인이 대체). fillfactor·HOT은 `updated_at` 색인 때문에
  손대지 않는다. 보고서 `docs/reports/2026-12-04-read07-second-snapshot.md`, journal 같은 날.
- 다음: CI green → 소유자 판단으로 머지 → 표준 회전(rot5x → chain17 → Manager one-shot, 보고서 §6) → D1/D2·tier-1(관리자 목록 `sort=updated_at` 지연 포함) → 469 회전 뒤 14일 이상 지나
  셋째 스냅샷(`lower_name_keyset` 판정, 둘째가 그 창의 시작).

## 2026-12-04 — 행사 필수 정보 격리 자동 해제(PR #1613 — 머지 보류, 재리뷰 대기)

- 이 사유 격리(옛 `provider_initial` 생성 격리 포함)만 원천 보완 시 해제, 다른 사유·관리자·운영자 전이 얹힌 행 유지, 재결손 시
  재격리. 장소 없는 옛 KHA 행사는 같은 회차 키의 후계가 있으면 은퇴. 설계 provider-contract §7.1.
  prod 기준 격리 KHA 4건·후계 0 — 예상 최대 4건 해제·후계 은퇴 0.
  다음: 재리뷰 → 코디네이터 지시로 main 동기화·머지 → 배포 직전 §7.1 쿼리 0)·1)·2)·2b), 다음 KHA·축제 적재 뒤 3) 기록.

## 2026-12-04 — MCST 붙임 빈 snapshot 손실 가드(브랜치 `fix/theme-attach-empty-snapshot`, PR #1620 — 머지 금지, 리뷰 2인 반영)

- apply의 빈·판정 급감 snapshot 거부(override = dataset 단위 run tag `kor_travel_map.allow_theme_attach_loss`)와
  F1 면제 경계 시계 맞춤. journal 같은 날. 다음: CI green → 소유자 판단으로 머지(그때 `T-F1-THEME-EMPTY-SNAPSHOT`을 닫는다) → n150 배포(효력은 R4 8단계 apply부터).
## 2026-12-04 — T-LOAD-LOCK-WAIT 3안: fence 대기 끝나면 쓰기만 다시 연다(브랜치 `fix/load-lock-wait-queue`, draft PR — 머지 금지)

- 무장 대기 55P03이면 받아 둔 입력으로 쓰기 transaction만 다시 연다(총 예산 기본 1시간). 설계 `snapshot-load-spool-then-write.md`
  개정 2026-12-04, journal 같은 날. 다음: CI green → 적대 리뷰 2인 → 소유자 머지 → 배포 뒤 acceptance 3안 (5)·닫기 집계.
## 2026-12-04 — MOIS 이어 달리기 geo 불가 정지 자동 재개(PR #1615 draft — 머지 금지)

- 운영 사슬이 12-02 geo 504로 멈춰 있다(sensor RUNNING·SKIP). 수동 재실행(run_config `source_max_age_hours: 192`)은 소유자 판단 — 재개형이라 끊긴 자리부터
  잇는다. 다음: CI green → 리뷰 2인 → 머지 → 배포 → `runbooks/mois-lodging-first.md` §3(MCST 검토 큐 68건 MOIS master 병합)·§4(봉인까지).
## 2026-12-04 — 촬영지 ↔ 국가유산 dedup 규칙(브랜치 `feat/dedup-media-heritage` — 머지 금지)

- `T-DEDUP-MEDIA-HERITAGE` 구현: scope 쌍 + 지역명 접두 이름 키(큐에만, 점수 불변). journal 같은 날. 다음: CI green →
  소유자 판단으로 머지 → 배포 → 다음 `consistency_dedup_refresh` 뒤 두 쌍이 `pending`인지 확인(acceptance).

## 2026-12-04 — 공개 키 0행은 의도된 상태로 문서화(브랜치 `docs/public-keys-service-token-only`)

- 소유자 결정: prod 공개 read는 당분간 service token뿐, 공개 키는 외부 소비자가 생길 때 발급. 0행 ⇒ 공개 키 401은 ADR-060 fail-closed.
- integration-map §3에 현황·발급 방법(admin proxy `POST /v1/admin/public-api-keys` → Manager root `.env`)을 적고, DB 이전(ADR-103
  설계 문서)·재생성(feature-db-initialization §16, C7 rebuild)·복원(backup-restore) 체크리스트에 active 키 세기를 더했다. journal 같은 날.
- 다음: 없음(외부 소비자가 생기면 발급).

## 2026-12-04 — ADR-114 정리: accepted(범위는 ADR-135로 축소)·T-STATE 원장 재작성(PR #1614, docs-only)

- ADR-114 accepted(기본 화면 값의 Valkey 상태), 설계 문서 "ADR-135 이후 범위", `T-STATE-01`·`02` 닫음, `T-STATE-03` 재작성, 새 task
  다섯. 위의 옛 "브랜치 …" 대기 문구(10-23~10-25)는 기록이다 — 그 브랜치는 전부 squash 머지됐다. journal 같은 날.
- 다음: `T-STATE-VALKEY-GEN-LEAK`(정확성, 먼저 — 별도 코드 PR) → PinVi 쪽 프록시 fallback 원인·trip view 직결 → 퇴역 PR → 주유소
  B-1/B-2 소유자 결정.

## 2026-12-04 — ADR-134 선택자 PR-1 닫음(`T-MATCH-SELECTORS-PR1`)

- #1593·PinVi #833·#834 배포(map `36bfd323`), 배포 확인 3종 참, 게이트 (a) 1.23배는 소유자 수락. journal 같은 날.
- 발견: prod `ops.public_api_keys` 0행(2026-09-29 DB 이전 뒤 재발급 없음) — 공개 키 요청은 모두 401. 소유자 결정: 의도된 상태(위 절).
- 다음: `T-MATCH-SELECTORS-REST`(서명 keyset cursor 설계 선행).

## 2026-12-04 — "배포 뒤 확인" 일괄 점검(prod 읽기 전용, docs PR #1623)

- 닫음: `T-KRFOREST-FILE-DEPLOY`·`T-REPSRC-VERIFY`·`T-DEDUP-REFRESH-DEPLOY`·`T-DEDUP-RESCORE-DEPLOY`·`T-READ-03`·`T-READ-04`, 서울 책방
  606건 신원 불변, 서울역 `transport_ref` 저장 확인. alembic head prod = main = 468. journal 같은 날.
- 다음: `T-MOF-BEACH-129` 원천에서 빠진 해수욕장 2건 은퇴 경로 결정(소유자) → `T-STD-PARK-VILLAGE-DEPLOY` `앞섬마을` 시험 행 오탐
  확인·schedule 결정 → 다음 월요일(2026-12-07 04:40 KST) 항구 run 뒤 `transport_ref` 항구 채움 확인 → 조용한 창 probe로
  `T-READ-09`·`10`·`13` → `T-HIKE-WITHDRAWAL-VERIFY` 전 값 없이 닫을지 소유자 결정.

## 2026-12-04 — T-ADR117-RETIRE 마감(브랜치 `docs/t-adr117-retire-close`, #1609 위)

- prod head 468에서 퇴역 표·index·함수 부재와 적재 초록을 읽기 전용으로 확인해 마감했다. 다음: #1609 → CI → 소유자 머지.

## 2026-12-04 — T-PG18-CI 마감(브랜치 `docs/t-pg18-ci-close`)

- main CI의 pg18 lane이 head 468에서 초록이라 acceptance 마지막 칸을 닫았다. journal 같은 날. 다음: CI → 소유자 머지.

## 2026-12-03 — 국가유산 상세 격리 후속(브랜치 `fix/krheritage-detail-followups` — 머지 금지)

- 상세 실패 장소를 항상 `retained_source_entity_ids`로 넘겨 부재 은퇴를 켜도 은퇴되지 않게, 원천 전체 장애는 누적 실패 50건
  초과에서 fetch를 멈추고 상한과 같은 분류로 실패(연속 실패 문턱은 리뷰로 뺐다). journal 같은 날. 다음: CI green → 소유자
  판단으로 머지 → 다음 n150 rotation(#1607과 같은 회차).

## 2026-12-03 — provider 핀 7종 drift guard 상향 + MOIS 업종 격리(브랜치 `chore/provider-pins-drift-guards` — 머지 금지, 리뷰 2인 대기)

- khoa·visitkorea·knps·krforest·krheritage·mois·mcst 핀을 main 머지 커밋으로, MOIS Phase A 업종 격리(provider 오류만, 실패 업종이 있으면
  성공분 반영 뒤 재시도 없이 op 실패), 형식 변경 step 재시도 차단, CI에 provider 4종 추가. journal 같은 날. 다음: CI green → 리뷰 2인 → 소유자 판단으로 머지 → 다음 n150 rotation(#1604와 같은 회차).

## 2026-12-02 — 휴양림 원천을 표준데이터 공개 파일로(브랜치 `feat/krforest-recreation-file`, PR #1606 — 머지·배포 금지)

- krforest Open API 403으로 실패하던 휴양림 적재를 python-datagokr-api 공개 파일(15013111)로 옮기고, 리뷰 결정대로 자연키
  정본화(시도 지금 이름·운영 상태 분리)·도청 재등록 거름·같은 키 기준일 최신·부재 은퇴를 넣었다. 키 변경 9개. datagokr 핀은
  PR#28 squash merge `36df161`(main) — journal 같은 날, 설계 `forest-feature-etl.md` §2.1. main(#1605)을 병합했다(아카이브
  `journal-2026-11e.md`는 main 것).
- 다음: (#1604가 먼저 머지되면 main 다시 병합) → CI green → 소유자 판단으로 머지 → `T-KRFOREST-FILE-DEPLOY`.

## 2026-12-02 — ADR-136 휴게소 유가 연결·휴게소 정체(transport 키)·연결 비율 관측(PR #1604 열림·미머지)

- 구현·시험·OpenAPI service·admin·admin types·계약 지문 완료(user 불변). 리뷰 2건 + 소유자 정체 결정(`name::route::direction`,
  transport와 같은 키) 반영. journal 같은 날. 열린 항목 `T-REST-AREA-IDENTITY`.
- 다음: 리뷰 재확인 → 머지 → PinVi 관대한 파서 배포 → 0615 export 확인 → Map 배포(설계 §5) → transport#324 → 상태 job·PG
  휴게소 적재 → 별칭 215·짝 215 확인 → UUID 짝을 PinVi에. UUID 연속을 원하면 `T-REST-AREA-IDENTITY-REBIND` 먼저.

## 2026-12-02 — 서울 책방 원천 호출을 `seoulgokr` 라이브러리로(브랜치 `refactor/seoul-bookstore-via-lib`, PR 열림)

- provider PR(python-seoulgokr-api #2)은 머지됐고 Map은 main 머지 커밋 `dbfa7e6`으로 핀했다. Map PR #1605는 열려 있다
  (머지·배포 안 함). journal 같은 날.
- 다음: Map CI green → 머지 → 배포 뒤 `feature_place_datagokr_seoul_bookstores_job` 1회로 606건 안팎·신원 불변을 확인한다.

## 2026-12-02 — 위키백과 Wikipedia-API 범위 재검토 + 형식 변경 감지(브랜치 `refactor/wikipedia-via-lib`, PR 리뷰 대기)

- 라이브러리가 못 하는 두 호출(Wikidata `wbgetentities`·`prop=info|revisions`)만 직접 — 설계 `docs/etl/wikipedia-visitor-supplement-etl.md`
  §6a. 형식 변경(`WikimediaSchemaDriftError`)은 엔드포인트별 범위(판정·extracts는 신선도 계속, `info|revisions`는 신선도 정지)
  뒤 run `Failure`(runbook §1). PR #1603, 적대 리뷰 2인 반영 완료. 배포·머지 전. 다음: CI green → 소유자 판단으로 머지.

## 2026-12-02 — 공개 상세 `transport_ref`(transport 조회 키, ADR-135 §3, PR #1602 열림)

- 구현·단위·통합 시험·OpenAPI user·admin·types 2곳·계약 지문 완료. 적대 리뷰 2인(APPROVE_WITH_CHANGES) 반영 커밋을 PR에
  올렸다(상한·빈 칸·ICAO 관용, 설계 문서 rollout·한계·주유소 판단, 후속 `T-TRANSPORT-REF-OWNED`). journal 같은 날.
- 다음: CI green → 머지 → PinVi user·admin exact 재vendor(회전보다 먼저) → 배포 → 다음 월요일 역·항구 schedule(또는
  `feature_place_transport_{rail_stations,ferry_ports,airports}_job` 수동 1회 — GEO_HEAVY pool 대기)·4일 공항 schedule 뒤
  `GET /v1/features/<서울역 id>`의 `transport_ref.lines` 확인. PinVi 소비 PR은 별도.

## 2026-12-01 — ADR 범위 재정리: ADR 목록 92 → 56(브랜치 `docs/adr-scope`, 리드 검토 대기)

- 소유자 지시대로 ADR에는 중요한 설계 결정만 남겼다. 세부 76건은 원문 통째로 설계 문서(`docs/architecture/` 55 ·
  `docs/etl/` 14 · `docs/archive/` 7)로 옮겼고 **번호·절 제목은 그대로**라 `ADR-NNN 결정 N`·`§N` 인용은 그 문서를 가리킨다.
  `docs/adr/README.md` = 규약 + ADR 목록 56 + 번호 색인 77. 다음 후보 ADR-135(ADR-134는 `feat/feature-match-selectors`가 예약).
  통합 때 ADR-037 KEEP·ADR-101 RELOCATE, 2차 리뷰로 판정 조정 9건·새 ADR 사실 바로잡기. journal 같은 날.
  ADR-093·117·118·113·120은 2026-12-01 소유자가 accepted로 확정했다. 남은 소유자 결정 대기 상태 줄 없음.
- 다음: 리드 검토 → PR → `gh pr merge --merge`(squash 금지 — rename 이력). 머지 전까지 새 ADR PR은 미루고, ADR-134 PR은
  머지 뒤 README "ADR 목록"에 행을 더하는 새 규약으로 맞춘다.

## 2026-11-30 — 정합성 F1·F7 오탐 수정·dedup 큐 재채점(alembic 468)

- F1은 link 없이 닿는 계보(비활성 dataset·가격 응답·accept 전 보강 큐·MCST 테마 붙임 미약속)를 정확히 뺀다(prod 343 → 0).
  F4·F7은 두 Feature가 모두 dedup 대상인 쌍만. refresh가 다시 내보내지 않은 pending 행은 닫지 않고 새 op
  `rescore_stale_dedup_reviews`가 행에 남긴 진입 규칙으로 매일 다시 매긴다(관리자 UI 채점 판정 배지·필터). journal 같은 날 2건.
- 리뷰 2차 Low(최고점 `peak_total_score`, `auto_merge_band_excluded`, 회귀 상위 100건, live e2e skip) 반영 — journal 2026-12-01.
- 2026-12-01 2차 체인(463~467) 머지 뒤 main 위로 rebase — `down_revision = 467_tourapi_durunubi_dataset`, receipt head CHECK에
  468까지. 다음: CI green → 머지. PinVi admin exact 재vendor(`eligibility`) 같은 회전. 배포 뒤 `T-DEDUP-RESCORE-DEPLOY`(첫 보고 F1 0·F4 약 7,580·F7 약 31, 다음 보고 F7 0~수 건) →
  `T-DEDUP-F7-BACKLOG`(runbook `dedup-review-rescore.md` §4 — 북카페 병합, `다시서점`·`더샵갤러리` 거절).

## 2026-11-30 — 표준데이터 도시공원·체험마을(ADR-132, #1588 — 리뷰 반영, migration 464)

- 상태: provider `python-datagokr-api` `52d108a`(PR#26 머지) + Map PR(migration `464_park_village_datasets`, 분류
  `01080600`). 공원은 어린이·소·묘지 제외(6,009행), 두 dataset 부재 은퇴 + 은퇴 가드·좌표 결측 가드. env: kill switch 둘
  + `KOR_TRAVEL_MAP_STANDARD_RETIRE_MAX_ABSENT_RATIO`(Manager 배선은 끌·올릴 때만 필요).
- 다음: 머지 → 배포(464는 Manager migration one-shot) → `feature_place_standard_city_parks_job`·
  `feature_place_standard_rural_experience_villages_job` 수동 1회 → `T-STD-PARK-VILLAGE-DEPLOY` 확인(행 수 6,009·1,260,
  `retire_guard_*`, 대표점 수, dedup 큐) → schedule 켤지 소유자 결정. 후속 `T-STD-TYPED-DETAIL`.

## 2026-11-30 — 해양수산부 해수욕장 안내(ADR-129, PR #1583 — #1589 ADR-133 머지 뒤, 리뷰 2인 반영)

- 원천은 이미 연결돼 있었다(`khoa_beaches`, 월간). 버리던 폭·총연장(미터)·특징·관련 사이트·비상연락처를 `visitor_info.beach`
  (`source=mof_beach`, 출처 해양수산부)로 싣고 공개 해수욕장 view를 채운다. 표시 이름 "경포"→"경포해수욕장"(feature_id 불변,
  강원 포함 시도 무관). 리뷰 반영: 대표가 해양수산부면 공개 view가 원문 대체 조회를 하지 않는다("없음"·0 재노출 차단),
  변환 판 지문 시험, 병합 설명을 ADR-133 기준으로 정정, 해수욕장 쌍 병합 보류 지침(`docs/runbooks/beach-merge-hold.md`).
- 배포 순서: #1589(ADR-133, 462 — main `36abbc10`에 머지됨) 배포 → 이 PR 머지 → PinVi user·admin exact 재vendor PR 머지
  (**회전보다 먼저**) → 회전 → `T-MOF-BEACH-129` 확인 → "지금 실행"
  `feature_place_khoa_beaches_job`(275건 전부 한 번 다시 씀, 병합 1건은 대표 값으로 되돌아 목록 복귀). 후속
  `T-BEACH-MERGE-OWNERSHIP`(그 전에는 해수욕장 쌍 병합 금지).

## 2026-11-30 — 위키백과 보조 안내(ADR-131, 내부 테스트 단계, #1587 미머지 — 적대 리뷰 반영)

- 공개 상세 additive `visitor_info_supplements`(`source` 판별 union — 위키백과 도입부 발췌 CC BY-SA 4.0·provider 원천
  자리). migration 임시 `463_place_wikipedia_matches`(462 위) — **#1588(463) 머지 뒤 464로 재번호**(revision·
  `down_revision`·receipt CHECK·graph·forward-only 목록·head-schema·문서 번호). user·admin·full OpenAPI 지문이 바뀐다(PinVi
  pair 재vendor 대상, 기능상 필수 아님 — PinVi #823이 dict로 관용 파싱).
- 배포 뒤: Manager 배선(Map api·code-server `KOR_TRAVEL_MAP_WIKIPEDIA_ENABLED`, PinVi api `PINVI_WIKIPEDIA_ENABLED`) →
  Dagster `place_wikipedia_supplements` 수동 실행(소량) → 표본 감사(`docs/runbooks/wikipedia-supplements.md` §2) → 오매칭은
  차단 SQL(§3) → 감사가 끝나면 처리량 기본값 재결정·schedule 켜기.

## 2026-11-29 — 두루누비 걷기·자전거 코스 route(ADR-130, migration `467_tourapi_durunubi_dataset`)

- `feature_route_tourapi_durunubi_courses_job`(월 1회 schedule STOPPED). 다음: #1584(465) → #1585(466) → 이 PR(467) 순서로
  머지 → 회전 → job 수동 1회(코스 약 175, 장부 `durunubi` 2건) → schedule 켜기.
- 리뷰 반영(2026-11-30): 목록에 있지만 못 만든 코스(GPX 실패·거리 모순) 유지(`retained_source_entity_ids`), 원문 `totalCount`
  필수·급감 가드, GPX 파일 60초·run 1시간 상한, cron 05:35, 소요시간 분/km 가드, provider 핀 `4074e2b`(PR#25 머지 커밋).

## 2026-11-29 — TourAPI 고캠핑 캠핑장 place(ADR-130, migration `466_tourapi_gocamping_dataset`)

- dataset `tourapi_gocamping` 주 1회(월 05:15, schedule STOPPED로 생김). 이미지 없음(이용 조건 미확인). 장부 `gocamping`,
  kill switch `KOR_TRAVEL_MAP_TOURAPI_GOCAMPING_ENABLED`. 다음: #1584(465) 머지 뒤 이 PR(466) 머지·배포 → 회전
  → `feature_place_tourapi_gocamping_job` 수동 1회(4호출, 약 3천 곳) → 로그 "원천 N행 → 운영·휴장 M곳" 확인 →
  schedule 켜기(ADR-133 배포 뒤) → dedup refresh 뒤 MOIS 야영장업 쌍 검토 큐 확인. `visitor_info.source="gocamping"`은 PinVi
  재vendor 대상.
- 리뷰 반영(2026-11-30): dedup 범주 0306 단위 비교(`core.scoring.DEDUP_CATEGORY_FAMILIES`)·캠핑장 쌍 반경 300 m, 휴장 유지
  (`facility_info.manage_status`·`rest_days` "현재 휴장"), 재시도로 안 낫는 실패 `allow_retries=False`, 부재 은퇴 급감 가드.

## 2026-11-30 — TourAPI 반려동물 op 제거(ADR-126 개정, 소유자 결정)

- `KorPetTourService2`(목록·`detailPetTour2`) 경로·설정 `…_DETAIL_PET_DAILY_BUDGET`·공개 `pet_policy`/`PetPolicy` 제거(파괴적,
  `pet_note` 유지). 옛 저장값은 읽을 때 버리고 다음 관광지 적재가 지운다. migration 없음, OpenAPI·types·지문 재고정.
- 다음: Map 머지 → PinVi 짝 PR #825(배지·소비 필드 핀 제거 — M05 pair 계약은 그대로) 머지 → user·admin exact 재vendor PR을
  **회전보다 먼저** 머지(런타임은 순서 무관이지만 #1590 이후 Map과 재vendor 전 PinVi 조합은 rotation-preflight 실패). 후속
  `T-PET-SHIM-REMOVE`(prod 0건 확인 뒤 읽기 shim 제거), Manager PET env 배선 정리(외부 추적).

## 2026-11-29 — 다중 원천 Feature base = 대표 원천만(ADR-133, alembic 462)

- base는 대표 원천만 쓰고 다른 원천 관측은 `feature.feature_secondary_source_fields`(방문 안내 포함). 규칙에 철회·dataset
  비활성 반영, 대표 교체 시 재투영(대기열 → P writer가 비움, 항목마다 실패 격리·5회 보류), 병합 원천 관측 fan-out.
  2026-11-30 `770cef68` 위로 rebase 뒤 적대 리뷰 2인 반영(journal 같은 날).
- 다음: 머지 → 배포는 **Manager migration one-shot + full writer drain**(462 자동 적용 아님 — ADR-133 배포 절) → 로그
  `NOTICE … 남긴 섞인 Feature 1` 확인 → `T-REPSRC-VERIFY`("확인" 첫 질의는 #1583 해수욕장 적재 전 1, 뒤 0) → accepted.
  `T-SECONDARY-VISITOR-INFO`(#1587 뒤). 이 PR이 2차 배포(#1583~#1588)의 선행이라 462를 쥔다 — 재번호 순서는 #1583(migration
  없음) → #1588 463 → #1587 464 → #1584·#1585·#1586 465·466·467(receipt head CHECK에 앞선 head 전부, journal 225,280 B 확인).

## 2026-11-29 — 국가유산 이미지: 유형 미확인 목록(ADR-126 개정, 내부 테스트 단계)

- `visitor_info.unverified_images`(공공누리 유형 미확인, `imageNuri` 원값)를 설정 `KOR_TRAVEL_MAP_ALLOW_UNVERIFIED_HERITAGE_IMAGES`
  (기본 true)로만 담고 낸다. provider PR#13(0.1.2) `search.images()` 핀. migration 없음, OpenAPI·types·지문 재고정.
- 다음: provider PR#13 머지 → Map 머지·배포 → `feature_place_krheritage_items_job` 재적재(약 4,291건 재기록) → PinVi 재vendor·
  표시 PR. 정식 공개 전 국가유산청 회신이 없으면 env false(api·dagster 둘 다 — Manager compose 배선 필요).

## 2026-11-29 — TourAPI detailImage2 전량 실패 수정·상세 장부 건별 예약(PR 리뷰 대기)

- prod 관광지 run 201d7f7f에서 `detailImage2` 900건이 전부 실패했다 — provider가 v2에서 제거된 `subImageYN`을 보내
  게이트웨이가 평면 `resultCode=10 INVALID_REQUEST_PARAMETER_ERROR(subImageYN)`로 거절. provider PR(python-visitkorea-api
  #24)이 파라미터를 빼고 평면 오류를 분류하며, Map은 핀을 그 커밋으로 올리고 상세 장부를 호출 직전 건별 예약으로 바꿨다(멈춘
  op의 미사용 예산이 그날 남는다). 다음: provider PR 머지 → 머지 SHA로 Map 핀 재고정 → 배포 뒤 관광지 run 로그
  `TourAPI 상세 images: 요청 N · 수신 M`(M > 0) 확인. `detailPetTour2` 403은 별건 — 2026-11-30 소유자 결정으로 반려동물
  서비스를 쓰지 않는다(op 제거, 위 항목).

## 2026-11-29 — TourAPI 부가 서비스(ADR-130) 1/3: 관광사진 → 장소 이미지 보강(PR 머지 대기)

- `feature.place_gallery_images` + 공개 상세 `visitor_info.images` 뒤 투영. 고캠핑·두루누비는 별도 PR(같은 공용 기반 위).
  migration은 최종 `465_place_gallery_images`(#1589 462·#1587 463·#1588 464 뒤, 고캠핑 466·두루누비 467이 잇는다).
- 적대 리뷰 2건 반영(2026-11-30): 후보 관광 분류 제한(음식·숙박 업소 제외), 원문 `totalCount` 필수·급감 가드(20%),
  읽기 kill switch `KOR_TRAVEL_MAP_TOURAPI_PHOTO_GALLERY_PUBLIC_ENABLED`(api, Manager 배선 대상), CMS 경로 중복 접기,
  장부 소진·403·kill switch는 `allow_retries=False`.
- **배포 뒤**: `tourapi_photo_gallery_images_job` 수동 1회 → metadata(`matched_*`·`skipped_*`)·표본 확인
  (`docs/etl/tourapi-photo-gallery-etl.md`) → 이상 없으면 주간 schedule 켬. user·admin OpenAPI digest 변경 → PinVi
  user+admin 재vendor 대상(enum `tourapi_photo_gallery`).

## 2026-11-29 — 등산 코스 은퇴 경로 후속(T-HIKE-COURSE-FOLLOWUP)

- 은퇴 집합 단위화·철회 영속(alembic 461)과 병합 master 보호·빈 원천 가드·사라진 안 덮인 구간 은퇴·KNPS seal 시험. 다음:
  머지·배포(461) 뒤 `T-HIKE-SOURCE-SHRINK`·`T-HIKE-EMPTY-RUNBOOK`. journal 같은 날.

## 2026-11-29 — TourAPI 공공누리 제0유형·축제 제2·4·0유형 이미지 담기(PinVi ADR-080 짝)

- `tourapi_kogl_type()`을 관광지·축제가 함께 쓴다. 축제는 재적재 없이, 관광지 제0유형은 다음 관광지 run부터. 표시 판단은
  PinVi(제0유형 표시, 제2·4는 비상업 동안 env로 표시). OpenAPI·migration 없음.
- 축제 ETag 투영 판 `event-visitor-info-v3`(배포 뒤 축제 상세 ETag가 한 번 바뀐다 — 304 옛 응답 방지). TourAPI가 `Type0`을
  실제로 내는지는 미확인(내면 제0유형으로 담는다).

## 2026-11-29 — 방문 안내(ADR-126) 후속 3건(잘림 표시·override 원천 소유·신선도)

- 공개 `visitor_info`에 additive `truncated_fields`·`freshness`. override가 `visitor_info`를 덮거나 굳히지 않는다(migration
  `460_visitor_info_provider_owned`, operator 입력은 422). 서비스 목록에서 빠진 무장애·반려동물 값은 버린다.
- **배포 순서(선행 조건)**: user·admin·full OpenAPI digest가 바뀐다(admin·full `ecefd069…`, user `7dba026e…`). Map 머지 →
  PinVi 재vendor PR(user·admin 스냅샷 + 핀 + `scripts/generate_m05_pair_contract.py --write`, 대상 user+admin pair) 머지 →
  회전(squash 커밋). alembic 460은 회전 때 자동 적용. 그 뒤 `T-VISITOR-INFO-FOLLOWUP` 확인, PinVi "더 보기"·신선도 표시.
- 기존 행의 `freshness`·`truncated_fields`는 원천 변경·상세 재수신 전까지 비어 있다(payload hash = raw_data뿐).

## 2026-11-28 — 등산 코스 적재·구간 은퇴 한 transaction(#1573, 완료 seal 불일치 수정)

- 코스 run이 구간 은퇴가 있으면 child 완료 seal에서 실패하던 것을 고쳤다(은퇴를 적재 transaction 안, seal 전으로). drop된
  코스의 구간은 은퇴하지 않는다. 다음: 머지·이미지 회전 뒤 `T-HIKE-COURSE` 재적재 — 첫 run은 다른 적재가 빈 시간에(fence
  약 33분, ADR-128 개정 절). 후속 `T-HIKE-COURSE-FOLLOWUP`.

## 2026-11-28 — Common 수집 파이프라인 UI 적용

수집 파이프라인의 여섯 메뉴가 Common의 메뉴 정의를 사용한다. Dagster 실행 상세에서 공용 오류 로그 필터를 사용할 수 있다.

## 2026-11-27 — 소유자 결정 4건(문서만)

- writer-drain restore의 `start*` 결함(2026-11-25 열린 결정)은 고치지 않고 `T-WRITER-DRAIN-RESTORE` 백로그로. 공용 PG role
  연결 상한 overcommit은 유지·관찰, `EXPORT_SOURCE_INCONSISTENT` 재시도는 현행 유지. main 필수 check에 pytest 3.11~3.13·
  integration(pg18)·fixture replay가 걸렸다(docs PR 포함). journal·acceptance 다음 경계 분리. 상세는 journal 같은 날.

## 2026-11-27 — place 방문 안내(ADR-126) PR 2/2: TourAPI 상세 op 점진 백필

- 관광지 run이 소개·이미지·반려동물·무장애를 op별 하루 예산(기본 900, env로 상향)으로 받아 `raw_data`에 잇는다. 우선순위
  큐레이션+인지도 → 낡음 → 관광타입. migration 없음.
- `detailCommon2` 예산 관광지 850·축제 50·하루 900, op 넷 하루 900 — 전부 env(빈 값=기본)로 덮고 KST 날짜 장부로 run을 넘어 지킨다.
  무장애·반려동물은 서비스 목록 contentid만(각 서비스 `KorWithService2`·`KorPetTourService2` 활용신청 필요 — 없으면 그 op은
  매 run 경고 후 0건; 반려동물은 2026-11-30 소유자 결정으로 제거). 큐 runner 경로는 장부가 없어 상세를 받지 않는다. 축제
  소개·이미지도 `visitor_info`.
- 다음: 배포 뒤 관광지 run 로그의 op별 "요청·수신·예산 밖"으로 채움 속도 실측(개발계정 op당 ≈21일), 무장애 서비스
  활용신청 여부 확인(없으면 그 op은 첫 호출에서 멈춘다 — 로그 "중단(auth)"; 반려동물 서비스는 2026-11-30 소유자 결정으로
  쓰지 않는다 — 확인 불필요), 운영계정 증설 뒤 env 상향.

## 2026-11-27 — place 방문 안내(ADR-126) PR 1/2: typed 모델·국가유산 설명문·박물관·휴양림 필드·공개 API

- `PlaceVisitorInfo`(typed)를 `facility_info.visitor_info`에 두고 공개 상세에 `visitor_info`로 낸다. 국가유산은 설명문만
  (이미지 `imageNuri` 미확인 → 담지 않음), 박물관·휴양림은 버리던 필드 회수. migration 없음, OpenAPI·types 재생성.
- 문서: resume.md가 220 KiB를 넘어 2026-09-26~29 완전한 절 넷을 `archive/resume-2026-09f.md`로 원문 그대로 옮겼다(§8, `adr/` 상대 링크 하나만 `../adr/`로 재기준화).
- 다음: PR 2/2(TourAPI 소개·이미지·반려동물·무장애 op별 점진 백필). 배포 뒤 국가유산·박물관·휴양림은 다음 정기 run이 전량
  갱신. PinVi 표시는 별도 PR. 국가유산 `imageNuri` 코드표 확인 → `python-krheritage-api` typed `images()` → 이미지 담기.

## 2026-11-27 — 등산 코스(ADR-128)

- 구간→코스 route, 공개 `route` 요약. 다음: `T-HIKE-COURSE`.

## 2026-11-27 — 국립공원 경계 재원천화(3 km 버퍼 → 한국보호지역 국립공원 행)·면 수리

- 15017313은 공원경계 3 km 버퍼였다. 국립공원 23곳을 한국보호지역 `National Park` 22행 + 승격 팔공산에서 싣고(공식 면적
  ±5.2%, 경주 9 part), 해상 국립공원은 면 위 후보점으로 역지오, 면은 `make_valid`. knps-api 핀 `59fb5b0`(PR#22). OpenAPI·migration 없음.
- 다음(소유자 배포): Dagster code server 이미지 회전 → `knps_protected_areas` 적재(admin "지금 실행" 또는 provider_dataset 큐
  요청) → 확인(active `national_park` 23·면적비 0.9~1.1·invalid 0) → `knps_park_boundaries`를 provider_dataset 큐 요청으로
  (버퍼 21건 은퇴). 그 뒤 PinVi 표시(플래그)를 연다.
- 공개 `GET /v1/features/{id}/containing-areas`·`/containing-areas?lon&lat`(GiST, 작은 면 먼저)·상세 `area_kind`/`route_type`.

## 2026-11-27 — 휴게소 먹거리(ADR-127, 배포 대기)

- transport `rest-area-food` export를 받아 휴게소 KREX 코드 연결(215/215)·메뉴 요약을 Valkey `transport.rest_area_food`에,
  주유소 짝(242곳 중 자동 204, 일대일)을 주유소 상세에. PG 휴게소 `facility_info.ex_link`·노선·방향 채움. OpenAPI 갱신, migration 없음.
- 다음: transport 배포(odroid, Codex)·먹거리 수집 1회 → Map 회전 → `transport_state_rest_area_food_schedule` RUNNING·1회 실행,
  `feature_place_transport_rest_areas` 1회 실행 → PinVi 재vendor·배포. 확인: 휴게소 상세 `food`, 고속도로 주유소 상세
  `rest_area_food`, `/v1/ops/rest-area-food/review` 검토 38곳 안팎. 주의: 먹거리 export가 멈추면 주간 휴게소 place
  적재도 실패한다(ADR-127 결정 4). 후속: 관리자 화면 검토 표, 연결 실패 사유를 검토 목록에.

## 2026-11-27 — 대표 원천 쓰기 시점 유지(ADR-125, alembic 459, T-READ-13)

- 관리자 `sort=provider`·dataset 필터·nearby·dedup 검토가 trigger로 유지되는 `feature.feature_primary_sources`를 읽는다. 규칙은
  "가장 먼저 붙은 primary 연결"(종전 관측 시각 규칙은 817건의 대표가 적재마다 바뀌었다). 합성 prod 규모: provider 정렬 7.6 s →
  4 ms, 드문 dataset + 이름 28.8 s → 2 ms. F10 정합성 검사. OpenAPI 변경 없음.
- 다음: 다음 회전에 싣는다 — Manager one-shot migration, **writer drain 뒤**(migration이 `features`·`source_links` 쓰기를
  3~6 s 막는다, 5 s 안에 잠금을 못 잡으면 통째로 되돌아간다). 회전 뒤 F10 0건, 관리자 provider 정렬·드문 dataset + 이름 정렬 실측을 journal에.

## 2026-11-27 — 관리자 feature 목록 정렬 지연 수정(키 단계 → 페이지 → 꾸밈 단계)

- `sort=kind|provider|issue_count`가 43만 행마다 표시용 LATERAL을 돌아 유휴 12.7~18.6 s(부하 중 39 s)였다. 표시 값을 페이지 행에만
  붙이고 `provider` 키는 집합 선택, 목록 문장은 custom plan 강제·JIT 끔 → prod 읽기 전용 0.13·2.1·0.55 s. name cursor 대소문자
  결함도 고침.
  OpenAPI·migration 없음.
- 다음: 다음 API 이미지 회전에 싣는다. 회전 뒤 n150 API 로그의 `slow_request route=/v1/admin/features`가 사라졌는지,
  관리자 화면에서 종류·원천·이슈 정렬이 몇 초 안에 뜨는지 확인. 후속 후보: 대표 원천을 쓰기 경로에서 유지(provider 정렬 hash
  ~127 MB 제거), 드문 `provider_dataset_id` 필터 + 이름 정렬 ~3 s.

## 2026-11-25 — 읽기 전용 live 스펙 drift 정비

- 운영 최종 e2e 실패(전부 테스트 drift)를 고쳤다: feature id를 실행 시점 표본으로(`_live-feature-sample.ts`), 화면
  이름을 nav 정본으로(`_admin-nav.ts`), 정렬 컬럼을 select option으로, consistency 드릴다운을 `provider_dataset_id`로,
  maplibre shared 0바이트(6.17.0 원본)·겹친 클러스터 클릭을 반영. 앱 코드 변경 없음.
- 다음: 다른 live 스펙(`admin-scenario-catalog`의 `{feature_id}` smoke 등)도 고정 `FEATURE_IDS` 대신 표본을 쓰게 옮길지 검토.

## 2026-11-25 — writer-drain sensor GraphQL을 Dagster 1.13 스키마에 맞춤

- `stopSensor(jobOriginId, jobSelectorId)`·`StopSensorMutationResult`/`Sensor`로 고침(옛 문서는 1.13 webserver가 거부).
  writer-drain GraphQL 문서 전부를 설치된 dagster-graphql(핀 버전 단언) 스키마로 검증·판정 표와 selection 결박. OpenAPI·migration 없음.
- 다음: 다음 API 이미지 회전에 싣는다. 열린 결정: restore가 코드 기본 RUNNING instigator를 `start*`로 되살려 저장 RUNNING 행을
  남기는 결함(`reset*` 분기에는 스냅샷 `defaultStatus`·`canReset` + migration + receipt 계약 변경 필요 — journal 2026-11-25).

## 2026-11-24 — 관리자 프런트 ui 0.2.6 채택(VirtualTable 선택 칸 44px)

- ui 0.2.6·tokens 0.1.7 vendor(#1547 `f5fdeba`), guard `309b881`. md 미만 행 선택 칸 폭이 44px로 체크박스 터치 영역과
  일치(dedup-reviews), 데스크톱 불변. 390px·1440px 칸 기하 e2e를 `dedup-reviews-actions.spec.ts`에 고정. OpenAPI·마이그레이션 없음.
- 다음: 다음 Map 회전에서 admin frontend 재빌드·배포 뒤 prod 390px dedup-reviews 선택 칸 실화면 확인.

## 2026-11-24 — 상태 적재 job 상류 신호 통일·weather export 줄 세우기(감사 §4 #9, 배포 대기)

- transport·weather 상태 job: 상류 미준비·거부는 건너뜀(세대 유지, step 재시도 없음), run 결과는 서비스 세대 나이가 경고 임계
  `stale_alert_after`(소유자 결정 "나이 기준 혼합", 읽기 `max_age`보다 낮다)를 넘었는지로. transport #1549(503 code·HTTP 재시도·
  주유소 건너뛰기) 합침. 상태 op `RetryPolicy` 제거. weather 원천 읽기는 Valkey 공용 자리로 한 번에 하나, 발화 시각 분리(W5 :05·단기 :50·
  중기 :50). current 상한 600초(weather 수정 전 임시, 뒤에 480으로). Map job 7개 run 상한, jitter. OpenAPI·migration 없음.
- 다음: n150 Map dagster 회전 뒤 확인(PR 본문 "회전 뒤 확인"). 남은 것: weather export 페이지 처리 수정(weather 쪽) 뒤 current
  상한 480 복귀·page size 검토, 큐 lock busy 15초 재발행(큐 재시도 작업), schedule override가 이 job들의 cron을 덮는지 확인.

## 2026-11-24 — 공용 run 큐 우선순위 `dagster/priority`(감사 §2.6 #9·§4 #13)

- Map job 전부가 `dagster/priority`를 단다(표 `run_priority.JOB_RUN_PRIORITIES`, 공용 규칙 10/5/0). 실시간 둘(고속도로
  돌발·weather 현재)이 10, 매시~하루 미만 상태 적재와 산사태 notice가 5, 나머지 0. API·OpenAPI·DB 변경 없음.
- 다음: n150 회전(dagster code-server 이미지) 뒤 새 run의 run tag에 `dagster/priority`가 있는지(예:
  `transport_state_highway_incidents` run = `10`) 확인. 큐 worker(대화형 요청)의 값은 소유자 결정 대기(지금 0).

## 2026-11-24 — Map Dagster freeze 도구 리뷰 후속(#1541)

- freeze가 기본으로 Valkey 상태 schedule(`weather_state_*`·`transport_state_*`)을 멈추지 않고 그 run을 기다리지 않는다
  (`after:` 줄 `state_runs`). code-server 회전·공용 PG 재생성은 `--include-state`(상태 run까지 비운다). 따라잡기는 사유 없는
  SKIPPED tick만 센다. `--resume` `note:`, 이번 호출의 스냅샷일 때만 `rollback:`. unfreeze는 location 재로드를
  `--location-wait`까지 기다리고 실패하면 `retry:`. 창 안 회전은 회전 전용 파일 + `--include-state`(runbook §2.2·README).
- 다음: n150 `~/dagster-freeze.py`를 이 판으로 다시 설치하고 호스트 회전 스크립트를 README 규칙(freeze `--include-state`,
  freeze·unfreeze 종료 코드, 0이 아니면 알림)으로 고친다(부모·호스트 전용). 이미 #1541 판으로 얼린 창이면 이 판의
  `unfreeze`가 상태 schedule까지 되살린다.

## 2026-11-24 — 큐 요청 재발행 후속(#1544 리뷰, PR #1551)

- failure sensor의 claim 뒤 재발행도 provider 단계 상한 2회(누적 `retry_count` 기준, 종결 메시지에 상한·누적 함께),
  executor 밖 종결(재발행 소진·TerminalizationFailed·RUN_FAILED)의 relay `failed`를 import job event와 분리하고 cache
  target `last_failed_at`을 찍음, failure sensor의 DB 반영 전부(상태 전이 포함)를 ADR-112 run-status 20초 마감 안에,
  executor가 이미 `failed`로 닫은 generation의 run을 성공으로 끝내지 않음. OpenAPI·migration 없음.
- 다음: 회전에 싣는다. 456은 `ops.feature_update_requests`에 ACCESS EXCLUSIVE를 `lock_timeout` 1초로 잡는다. provider
  갱신 단계의 큐 요청은 phase transaction 내내 그 표의 행을 `FOR UPDATE`로 쥐므로(긴 갱신은 수십 분), 그런 요청이
  돌면 456이 55P03으로 실패한다. 순서:
  1. `python3 ~/dagster-freeze.py freeze --snapshot <회전 전용 절대 경로>` — 큐 sensor를 멈추고 Map run 0까지
     기다린다. 점검한 뒤 sensor(15초 주기)가 새 요청을 claim해 끼어드는 틈을 닫는다. 운영 창(R4 등) 안의 회전이면
     창 스냅샷과 다른 파일을 쓴다(R4 runbook §2.2). 호스트 회전 스크립트가 아직 옛 `freeze.py stop`만 부르면 이미
     돌던 큐 run이 끝났는지는 2로만 안다.
  2. `SELECT count(*) FROM pg_locks WHERE relation = 'ops.feature_update_requests'::regclass`가 0인지 본다. `running`
     import job 수는 지표로 쓰지 않는다 — run이 죽었는데 failure sensor가 닫지 못한 행은 lock 없이도 `running`이다.
  3. 회전. 55P03이 나면 새 API 컨테이너가 기동하지 못한다 — entrypoint가 `alembic upgrade head`를 2초 간격 30회
     다시 한 뒤 exit 1로 끝나고(재시작 정책이 있으면 같은 시도를 되풀이한다), runtime은 head가 정확히 맞아야
     뜬다. 데이터는 바뀌지 않는다(migration 전체가 한 transaction이다). lock을 쥔 요청이 끝나거나 취소되면
     API 컨테이너를 다시 올리고, 기다릴 수 없으면 옛 이미지로 되돌린다(DB head는 회전 전 그대로다).
  4. `python3 ~/dagster-freeze.py unfreeze --snapshot <1과 같은 파일>`.

  cache target `poi_cache_targets` 갱신은 alembic 458(#1548) 전까지 live topic 행을 기다릴 수 있다 — 후처리 시도
  마감(ADR-112 규칙으로 `lock_timeout` 4초)이 그 대기를 끊는다.

## 2026-11-24 — live topic revision commit 직전 증가(alembic 458)·10-22 큐 상황 재현

- 긴 큐 적재가 topic 원본(주소 finding·override finding·sync state)을 써도 `ops_live_topic_revisions` 행을 commit 직전까지만
  쥔다. PinVi POI target PUT/DELETE·다른 요청 resolve가 막히지 않는다. 10-22 재현 12/12 done. OpenAPI 변경 없음.
- 다음: n150 회전(api 이미지 `alembic upgrade head` 457·458, R4 뒤) 뒤 `SELECT count(*) FROM ops.ops_live_topic_pending`이
  정확히 0인지(미commit 표식은 다른 연결에 보이지 않는다 — 0보다 크면 누수), 관리자 live 화면 갱신과 POI target PUT의 `dataset_projection_revision`이 도는지 확인.

## 2026-11-24 — Map Dagster 전체 freeze 도구·미기동 schedule 6개 활성 반영

- `scripts/n150/dagster-freeze.py` `status|freeze [--resume]|unfreeze --snapshot <절대 경로>`(Map location 전체, run 0·run-status
  tick 대기, 스냅샷대로 복원).
  R4 runbook 2·9단계가 이것을 쓴다. 미기동 6개 schedule은 소유자 결정으로 prod에서 켬(코드 기본 STOPPED 유지).
- 다음: n150 호스트에 설치(`~/dagster-freeze.py`), 호스트 회전 스크립트의 `freeze.py stop|start`를
  `dagster-freeze.py freeze|unfreeze --snapshot`으로 교체하거나 R4 8단계 회전에서 freeze를 뺀다(부모, R4 runbook §2.2). 주유소 place schedule은 transport 유가 수정 배포 뒤
  첫 run 결과 확인.

## 2026-11-24 — import job event clock slot화(alembic 457)

- 긴 적재 transaction이 event를 쓴 채 머물러도 다른 요청·job의 event 기록이 기다리지 않는다(`SKIP LOCKED` slot,
  reader는 slot 합). 10-22 큐 요청 lock timeout의 원인 제거. OpenAPI 변경 없음, migration 457(표 교체·값 이관).
- 다음: n150 회전(api 이미지가 `alembic upgrade head` 457) 때 event를 쓴 채 도는 긴 적재가 없을 때 올린다(있으면 1초
  lock timeout으로 실패 — 데이터 변화 없음, 적재 뒤 재시도). 회전 뒤 `SELECT count(*), sum(revision) FROM
  ops.import_job_event_clock_slots`가 1행 이상·합이 옛 revision(425) 이상인지, 관리자 실행 화면 live 갱신이 도는지 확인.
  회전 직전 `SELECT count(*) FROM pg_locks WHERE relation = 'ops.import_job_event_clock'::regclass AND mode = 'RowExclusiveLock'`가 0이어야 한다.

## 2026-11-24 — 큐 요청 일시 실패 재발행·상한·실패 원인 기록(감사 §4 #15, alembic 456)

- 일시 DB 실패(lock timeout·serialization·deadlock·연결)와 시작 전 실패는 backoff(60초 × 2^n, jitter) 재발행, 5회 뒤 `failed`.
  모든 종결이 분류·원인·실패 단계·Dagster run id를 import job event에 남기고, 관리자 실행 상세가 그것을 보여 준다.
  operation root `dagster_run_terminal`에 실패 step·오류를 더했다. migration 456(열 둘), OpenAPI 변경 없음.
- 다음: n150 회전(api·dagster-code-server·ui 이미지, `alembic upgrade head` 456) 뒤 실패한 큐 요청의 이벤트·`error_message`와
  `retry_count`를 확인. `import_job_event_clock` 단일 행 경합은 alembic 457(event clock slot)이 없앤다.

## 2026-11-24 — 다건 호출 provider 호출 단위 재시도·쿼터 결과 코드 분류(감사 §4 #15)

- 국가유산·산림청·TourAPI·서울 책방·표준 공개 파일·concierge·MCST·MOIS LOCALDATA·KHOA가 페이지·달·상세·slug·업종
  단위로 일시 오류(5xx·timeout·연결)만 한 번 더 부른다(jitter, `Retry-After` 존중, run 예산 공유). datagokr·krheritage·
  mois의 결과 코드 22를 일일 쿼터로 분류. OpenAPI·migration 없음.
- 다음: n150 회전(dagster code-server 이미지) 뒤 Dagster 로그의 `upstream retry …` 경고 빈도와 step 재시도 감소 확인.

## 2026-11-23 — R4 전환 계획 제외 옵션(`--exclude <dataset>:<action>`)

- `mcst-theme-plan`·`mcst-theme-transition`에 반복 `--exclude`. 제외 행은 계획 `excluded_items`에 기록(효과 `keep`),
  `plan_sha256`에 포함, 실행기는 같은 제외를 다시 받아야 돈다. 옛 형식 계획 파일은 거부. OpenAPI·migration·PinVi 재vendor 없음.
- 다음: 회전에 싣고 R4 창에서 `--exclude barrier_free_places:collapse --exclude world_restaurants:collapse`로 계획을
  새로 뽑는다(runbook §2.1). 회전 여부는 coordinator 결정.

## 2026-11-23 — 관리자 프런트 ui 0.2.5 채택(입력·선택 focus 덧대기 제거)

- ui 0.2.5·tokens 0.1.6 vendor, guard `ade7b3eb`. 공통 입력·선택 컨트롤이 FS-7.8 단일 outline이 되어 Badge·dry-run
  체크박스의 중복 덧대기를 지웠다. OpenAPI·마이그레이션 변경 없음.
- 다음: PinVi 0.2.5 채택과 한 pair 회전으로 배포, 입력·선택 Tab 포커스·체크박스 44px 실화면 확인.

## 2026-11-23 — 파이프라인 필터 e2e 간헐 실패 근본 수정(배포 대기)

- 화면이 Next의 transition 지연 `searchParams`를 읽어 빠른 필터 입력의 sync scope를 잃었다. `useOwnedSearchParams`로 화면이
  쓴 query를 직접 소유한다. n150 stress 80/80(main 2~5회/20~40 실패). frontend 코드 변경.
- 다음: 통합 회전에서 admin frontend 재빌드·배포.

## 2026-11-23 — 읽기 성능 원장 정리(T-READ-12 완료·06 보류·07 스냅샷)

- `T-READ-12` 완료(t1122a, Map `7a44cf94`, zoom 7 p50/p95 185/642 → 158/191 ms). `T-READ-06`은 기준 미달 보류·브랜치
  `feat/t-read-06-search-keys` 보존. `T-READ-07` 첫 스냅샷은 2026-11-18에 찍혀 있었다. journal 2026-10-24~28 절을 10j로 분리.
- 다음: 2026-12-03 무렵 `T-READ-07` 둘째 스냅샷, 운영 회전 뒤 `T-READ-09`·`10` harness 재측정. `T-READ-06` 기준 조정은 소유자 결정.

## 2026-11-22 — 관리자 nav 라벨 = 페이지 제목·페이지 경계 버튼 비활성 사유

- 네 화면의 nav 라벨을 페이지 제목에 맞춰 SSR 첫 제목과 hydration 뒤 제목을 같게 했다(nav 21개 단위 시험으로 고정).
  모든 pager 경계 버튼은 포커스 가능한 aria-disabled + 사유. OpenAPI·migration 없음.
- 다음: 회전 뒤 prod에서 네 화면 제목 불변·타임라인 경계 사유·390px drawer 포커스 확인.

## 2026-11-22 — 관리자 셸 루트 레이아웃 이전(drawer 이동 뒤 본문 포커스)

- 페이지마다 그리던 공통 셸을 루트 레이아웃의 `AdminShellFrame` 하나로 옮겨 이동 사이 재마운트를 없앴다(공통 릴리스 불필요).
  OpenAPI 변경 없음.
- 다음: 통합 회전에서 frontend 재빌드·배포 뒤 prod 390px drawer 이동 포커스를 다시 확인.

## 2026-11-21 — 관리자 프런트 소수정(drawer e2e flake·모바일 44px·파이프라인 비활성 사유)

- drawer 폭 측정을 애니메이션 종료 뒤로, 모바일 아이콘 버튼 44px(데스크톱 불변), 파이프라인 비활성 버튼은 포커스 가능한
  aria-disabled + tooltip/aria-describedby로 사유 노출(`Button focusableWhenDisabled`, opt-in). OpenAPI 변경 없음.
- 다음: 통합 회전에서 frontend 재빌드·배포 뒤 모바일 실화면 확인. 다른 화면의 사유 있는 비활성 버튼도 필요하면 같은 opt-in으로.

## 2026-11-21 — T-READ-12 저배율 집계 generic plan 전환 수정(배포 대기)

- zoom 7 sido 집계가 연결의 prepared statement 6번째 실행부터 generic plan(GiST 직렬, 685–902 ms)으로 넘어가던 것을 집계
  문장 동안만 `plan_cache_mode=force_custom_plan`으로 막았다(custom 147–191 ms). probe에 case별 warm-up 추가.
- 다음: 운영 회전 뒤 warm-up 포함 probe로 zoom 7 서버 p50을 다시 재 T-READ-12를 닫는다.

## 2026-11-21 — 관리자 프런트 ui 0.2.4 채택(Map 탭 focus override 제거)

- ui 0.2.4·tokens 0.1.5 vendor, guard `c3f8e6a1`. 공통 TabsTrigger가 FS-7.8 단일 outline이 되어 Map 덧대기를 지웠다.
  OpenAPI 변경 없음.
- 다음: 통합 회전에서 frontend 이미지 재빌드·배포 뒤 탭 Tab 포커스 실화면 확인.

## 2026-11-21 — T-READ-11 검색 MCST 판정 hashed SubPlan 회귀 수정(배포 대기)

- "부산 맛집" p50 382 → 575 ms 회귀의 원인은 autoanalyze 뒤 `dedup_ordered`의 `EXISTS`가 hashed SubPlan(MCST primary
  88,526행 해시, ~176 ms)으로 뒤집힌 것. 상관 스칼라 부분질의 `(SELECT true … LIMIT 1) IS NOT NULL`로 바꿨다(읽기 전용
  실측 585 → 383 ms, 같은 51행; 서울 맛집 144 → 157 ms). OpenAPI·migration 없음.
- 다음: 소유자의 다음 Map 회전에 싣고 harness로 "부산 맛집" p50을 다시 잰다(T-READ-06 목표 229.5 ms는 그와 별개).

## 2026-11-19 — 관리자 프런트 공통 AdminShell(ui 0.2.3) 채택

- ui 0.2.3·tokens 0.1.4 vendor, guard `d644632e`. 셸을 공통 `AdminShell`로(모바일 좌측 drawer, 한 줄 "영역 - 페이지" 상단
  바, 설명은 상단 바에 작게), 버튼 상시 `outline-solid` 제거(FS-7.8). OpenAPI 변경 없음.
- 다음: 통합 회전에서 frontend 이미지 재빌드·배포 뒤 PC·모바일 실화면 확인(브라우저 캐시의 옛 접힘 값은 그대로 읽힌다).

## 2026-11-19 — T-READ-10 후속(alembic 455) 구현, T-101 재개, 운영 반영 대기

- 소유자가 T-101(사전 집계) 제외를 풀었다(2026-11-19). 좁은 집계 표 `feature.feature_cluster_points` + 동기 trigger +
  병렬 집계로 n150 합성 전국 sido 전 kind 711 → 255 ms(종전 1,297), point-only 254 → 107 ms. exact-viewport 그대로, OpenAPI
  변경 없음. migration 455는 세 표 쓰기를 backfill 동안 막는다(prod 10~20 s 추정) — 적재 정지 뒤 배포.
- 다음: 소유자 묶음 회전 → harness(`--skip-seed`, `jit=off`)로 acceptance(전 kind < 300 ms, point-only ≤ 150 ms)와 T-101을
  닫는다. `T-READ-06` migration과 head가 겹치면 나중에 머지되는 쪽이 `down_revision`을 다시 잇는다.

## 2026-11-19 — T-READ-09 100 km nearby 구현(PR, 운영 회전 대기)

- 원인: 반경 안 전 행(100 km에서 20만)에 primary source LATERAL을 돌고 나서 51행을 잘랐다(LATERAL 201,401회 ≈ 5초).
  page 행에만 LATERAL을 붙이고 거리순을 GiST KNN(`<->`, 후보 `FETCH FIRST … WITH TIES`)으로 바꿨다. prod 읽기 전용 EXPLAIN
  p50 5,200 ms → 4.5 ms. 결과는 종전 SQL과 같다(통합 oracle 시험 + prod 대조). OpenAPI 변화 없음.
- 다음: 소유자의 Map 회전에 싣고, 회전 뒤 harness "100km nearby"를 다시 재 acceptance 첫·셋째 항목을 닫는다.
- 남는 느린 경로(마감 안): 100 km **이름순**은 반경 안 전 행 정렬이라 p50 ≈ 1.2초(종전 ≈ 9초).

## 2026-11-19 — T-READ-10 구현(alembic 454), 운영 반영 대기

- 전국 저배율 집계: route geometry 대표점·범위 STORED 생성 컬럼(alembic `454_route_cluster_markers`, route 표 다시 쓰기
  — prod 232 MB 30~60 s `ACCESS EXCLUSIVE` 추정, route 적재 정지 뒤 배포)과 집계 HashAggregate. n150 합성 42만 행에서
  전국 sido 전 kind 1,214 → 705 ms, point-only 397 → 250 ms. 결과는 종전 SQL과 같다(통합 시험). OpenAPI 변경 없음.
- 다음: 소유자 묶음 회전에 실은 뒤 harness(`--skip-seed`, `jit=off`)로 acceptance(전 kind ≤ 800 ms, point-only ≤ 300 ms)를
  닫는다. `T-READ-06`도 migration을 더하므로 나중에 머지되는 쪽이 `down_revision`을 다시 잇는다.

## 2026-11-19 — 읽기 기준선(T-READ-01) 완료, 다음은 T-READ-06·09·10

- 운영 t1118e에서 조용한 창·적재 중 기준선을 쟀다([보고서](reports/2026-11-19-read-baseline.md)). `T-READ-01`·`02`·`05`(채택 안
  함)를 닫았다. 판정은 두 창에서 같았다.
- 진행 중(소유자 승인, 다른 에이전트 병렬): `T-READ-06`(이름 정규화 37%·56% → 사전 계산 키, 부산 맛집 p50 382.5 ms가
  229.5 ms 이하로), `T-READ-09`(100 km nearby p50 5.2초 > 마감 4.5초), `T-READ-10`(전국 sido 전 kind 집계 p50 1.23초).
- 남은 것: `T-READ-07` 첫 색인 스냅샷(14일 뒤 둘째), `T-READ-08` ③(적재 24시간 뒤 all-visible).

## 2026-11-18 — 운영 회전 t1118e(Map `8e90e56e` + PinVi `0a1d90c7`)

- 운영(n150)은 t1118e다. 그 전 t1118a(Map `7dc2af78` + PinVi `c21d9c5e`)가 `T-READ-08`(alembic 453)·`T-READ-02`·Node 26
  frontend(#1511)를, t1118e가 `T-READ-03`(#1515)·`T-READ-04`(#1516 / PinVi #784)·PinVi #785를 냈다. t1118d는 후보 빌드
  (pinvi-web BuildKit) 실패로 운영 불변. 두 회전 모두 D1 40/40·D2 11/11, live e2e는 재실행 뒤 green — 상세는 journal.
- 다음: `T-READ-02` 운영 로그의 `slow_request` 줄 확인(acceptance 마지막 항목), 측정 창(소유자) 뒤 `T-READ-01` 실행 →
  `T-READ-05`·`06`·`07` 판정과 `T-READ-08` ③.
- 관찰 중: `weather_state_forecast_short`가 2026-11-17부터 3시간마다 실패(weather export 503
  `EXPORT_TEMPORARILY_UNAVAILABLE`, weather 쪽·Codex 담당). Map은 실패 시 쓰지 않는다.

## 2026-11-18 — 공통 guard ref `0dec954`(Common T-417)

- guard 호출 SHA·`common-ref` = `0dec9543c8c8730ce7b05837f2fbe6c31d4ede65`, 도구 규칙 입력(`toolchain-manifests`·`node-dockerfiles`)을 채웠다. frontend 이미지는 이제 내장 `node` 사용자로 돈다 — 다음 배포에서 frontend 이미지가 다시 빌드된다.
- 남은 Map 몫(Common 계획): `T-480b`·`T-418`·`T-415`. `T-419`는 이미 새 guard라 해당 없음(공통 릴리스는 일반 재vendor로 받는다).

## 2026-11-18 — 읽기 성능 Map 작업 상태

- 운영 반영(2026-11-18): `T-READ-08`(#1509, alembic 453)·`T-READ-02`(#1510)·`T-READ-01` 도구(#1512)는 회전 t1118a,
  `T-READ-03`(#1515)·`T-READ-04`(#1516, PinVi #784와 한 pair)는 회전 t1118e. 위 절과 journal 참조.
- 측정 창(소유자가 잡는다) 뒤: `T-READ-01` 실행 → `T-READ-05`·`06`·`07` 판정, `T-READ-08` ③(적재 24시간 뒤 all-visible).

## 2026-11-18 — T-READ-02 느린 요청 로그·pool 지표 머지

- 다음 Map 회전(spec 불변)에 실린다. 배포 뒤 `docker logs`에서 `slow_request` 줄을 확인해 journal에 배포 generation과
  함께 적으면 acceptance `T-READ-02`가 닫힌다. 운영 `/metrics` 켜기는 Manager `T-READ-MGR-03`.

## 2026-11-18 — T-READ-08 autovacuum 문턱(alembic 453) 머지

- 다음 Map 회전에 453이 실린다(spec 불변). 배포 직후 `feature.features` autovacuum이 한 번 돈다(I/O 증가, 읽기·쓰기 차단
  없음). 남은 해제 조건은 측정 창의 적재 24시간 뒤 all-visible·`Heap Fetches`다(acceptance `T-READ-08` ③).

## 2026-11-17 — 정확 Node 26.13.1 핀(ADR-124)

- Common T-416이 소유자 결정으로 채택됐다(Node 26.13.1 최신 LTS, npm 12.0.1). 이 PR이 `.nvmrc`·정확 `engines`·CI·frontend/live e2e 이미지의 Node를 맞춘다. 로컬은 `nvm install && nvm use`.
- guard 호출은 `55a921b` 그대로. 다음 Map 몫은 Common `T-029`(공통 축 26.13.1) 뒤의 `T-417`, 그 전에 Common `T-025` 릴리스 날이면 `T-419`.

## 2026-11-17 — Common 공통화 재조사 계획의 Map 포인터(문서 전용)

- 소유자 요청으로 kor-travel-common이 다섯 저장소를 다시 조사해 계획을 냈다(Common `docs/plan/commonization-plan-2026-11-17.md`, 적대 리뷰 2회 반영). Map 조사 기준은 `f1788da9`.
- Map 몫은 여섯이다: Common `T-480b`(API compose healthcheck를 `kortravelcommon.http_health` exec 형식으로, 선행 없음),
  `T-418`(`components/ui/*` 순수 재수출 shim 제거, 선행 없음), `T-416`(정확 Node/npm 핀 채택 여부 결정 — 소유자에게 질의됐고 답 대기),
  `T-417`(guard 호출 SHA·도구 규칙 이관, `T-416`이 채택일 때), `T-419`(Common `T-025`의 ui·tokens patch 릴리스 당일 재vendor — 그날 옛 guard에 남아 있을 때만),
  `T-415`(선택형 패키지 `@kor-travel/admin-kit` 채택, Common `T-221` 뒤. `T-416` 결정을 기다리지 않는다. 옛 guard면 `T-419` 뒤).
- `docs/tasks.md`에 `T-COMMON-PLAN-20261117` 한 줄, `docs/tasks-acceptance.md`에 같은 이름의 절을 뒀다. 수용 기준 본문은 Common이 소유한다.
- 코드 변경 없음. 진행 중인 작업과 다음 한 작업은 바뀌지 않는다.

## 2026-11-17 — 읽기 성능 계획

- [계획](reports/2026-11-17-read-performance-plan.md) 적대 리뷰 2회 반영. 구현은 아직 없다. 작업 30개, 계획 §8이 단계 순이다.
- 다음(0단계, 병렬): `T-READ-01`(기준선 — 소유자가 승인한 조용한 창, `jit=off`), `T-READ-02`(느린 요청 로그·지표),
  `T-READ-08`(autovacuum). PinVi 쪽 0단계(`T-READ-PIN-06` 호출 기록 집계·`05` 요청당 비용·`04`·`01`)가 가장 싸고
  답을 많이 준다.
- 순서 제약: `T-READ-03`은 `T-READ-02` 머지와 PinVi `T-READ-PIN-04` 운영 반영 뒤. `T-READ-04`는 PinVi 재vendor와 한
  pair 회전. `T-READ-05`~`07`은 `T-READ-01` 보고서 뒤.
- 소유자 확인이 필요한 것: odroid NVMe 남은 공간 1.9 GB(`T-READ-MGR-05`, 전달됨), 조용한 창과 공용 PG 재생성 창,
  `T-READ-06`의 묵은 순위 키 허용 여부.

## 2026-11-17 — 관리자 프런트 공통 후보12 채택

ui 0.2.1·tokens 0.1.2·vworld-map-web 1.0.4 vendor(PR agent/common-candidate-12, guard ref는 `55a921b` 유지). 다음: 배포 뒤 관리자 지도 바탕 타일 Firefox 확인. 소유자 결정 대기 — 공통 정확 Node/npm 규칙(`.nvmrc`·`engines.node` 22.23.1) 채택 여부(채택해야 guard ref를 올릴 수 있다).

## 2026-11-17 — 공개 월별 축제 bbox 필터(PinVi 추천 여행 주변 축제)

- `GET /v1/public/festivals/monthly`에 선택 bbox(`min_lon`/`min_lat`/`max_lon`/`max_lat`, 4값 함께·일부만이면 422).
  목록과 `months` count 모두 `coord && ST_MakeEnvelope(…, 4326)`(GiST, 변환 없음 — ADR-012)로 좁히고 시도·시군구와 AND.
  map-markers와 같은 술어 조각(`_PUBLIC_FESTIVAL_BBOX_WHERE_SQL`)을 공유한다. 페이징은 기존 keyset cursor 그대로.
- 동기: PinVi `/notice-plans/{id}/highlights`가 시도 첫 50건만 읽어 바쁜 달에 근처 축제를 놓쳤다. user·full OpenAPI
  additive 변경(service 불변) — PinVi user 재vendor. 배포는 PinVi와 함께(PinVi는 옛 Map에서도 응답 좌표로 다시 거른다).

## 2026-11-16 — SRCH-002 원인은 PinVi 화면 편향

- Map 순위 정상(prod 실측). 다음: PinVi `/search`가 bias bbox를 Map `/features/search`에 넘기고 `region_biased_items` 재정렬을 걷는다(PinVi 작업). Map은 회귀 검사만 더했다.

## 2026-11-12 — 접기 대표 수정(alembic 452)

- 회전에 묶는다. 452는 별칭 1행 + receipt CHECK(lock_timeout 1 s). R4 뒤에도 같은 규칙(무리가 줄 뿐).

## 2026-11-11 — 예보 page size(#1493)

- 회전 뒤 단기 첫 전량이 끝까지 가는지(pages ≈ 8, run 시간) 본다. 410(snapshot 15분 만료) 뒤 한 번 재시작이 나면 weather에 cursor 페이지 sliding TTL을 요청. 초단기 run 시간이 1,800초에 가까워지면 weather 경합 조사.

## 2026-11-12 — 검색 3단계 main 병합과 C11 검증 보존

- 검토된720과 upstream5742b45의 이력을 merge로 보존했다. incoming 코드·검사16개는 main 원문 그대로다.
- frontend/root package·lock·vendor·C11 Scope2 payload는720과 동일하여 D286/286·unit440·Doctor0 증거를 재사용한다.
- backend 검색·SQL·migration·archive 단위104PASS. Dagster 대상은 로컬 redis 의존성 누락으로 수집불가 원시를 보존했고 새 정확 HEAD CI로 확인한다. 실제 DB/Dagster 작업은 실행하지 않았다.

## 2026-11-12 — C11 D의 정렬 버튼 회귀 검사 보강

- C11 새 이미지 D에서 정렬1건이 원 실행/재시도 모두 옛 로컬 bg-brand 클래스 단언으로 실패했다.
  원286검사·실패/trace/report를 taskroot validation/c11-map-weather-20261112/에 보존한다.
- 공통 Button은 bg-primary를 쓰고 Map의 primary는 기존 brand 토큰에 연결된다.
  해당 검사만 aria-pressed·공통 variant·실제 brand 배경색과 비선택 대비를 함께 확인하도록 보강한다.
  정렬 GET/cursor 단언·286 inventory·retry/timeout·앱 runtime·lock/vendor는 유지한다.
- 부모 batch1 frozen6b 이후 테스트1파일/이 기록만 별도 delta다. 수정 후 전체 D를 새 source로 재검증한다.
  첫 D285PASS/1FAIL을 최종 성공으로 집계하지 않는다. Weather 새 build/20+5도 같은 슬롯2에서 이어 실행한다.

## 2026-11-12 — main 검색 2단계 병합과 C11 runtime 기준 보존

- origin/main cb38c33b40d3b041a0b6df3fb50f340d1c98839a의 검색 순위2단계 변경을 merge한다.
  기존925/e4/f55/C11 f569 commit은 재작성하지 않는다. 문서 충돌2개는 incoming 새 절과 기존 이력/보관 인덱스를 함께 보존했다.
- 비문서9개는 incoming 원문과 동일하고 frontend 전체·root package/lock/vendor는 f56976ec9adf7482e66299195aea0cd381eca667와 같다.
  유입 category/feature repository/속성 SQL 및 archive 링크 단위123PASS. DB/수집기 lifecycle·실제 migration은 실행하지 않았다.
- C11의 전체440·Doctor0·lint/type·local/external canonical guard·npm peer0을 n150 f569 source로 확인했고,
  새 production 이미지의 정식D286 strict/전체runner cleanup과 Weather20+5는 같은 슬롯2에서 진행 중이다.
  이 merge에서 UI를 바꾸지 않았으므로 frontend 전체를 다시 설치/빌드하지 않는다. 원 리뷰/CI delta는 별도 재확인한다.

## 2026-11-12 — 검색 순위 3단계(alembic 451)

- 회전에 묶는다. 451은 빈 표만 만든다(receipt CHECK lock_timeout 1 s). **채우기**: 회전 뒤 Dagster `consistency_dedup_refresh` job을 한 번 수동 실행(아니면 매일 05:45 KST 스케줄). 계산은 읽기 전용 집계 약 5 s(prod 2026-11-12) + 첫 실행 약 34만 행 INSERT(이 표만, Feature 표는 ACCESS SHARE 읽기). 채우기 전에는 모든 행이 인지도 1이라 순위가 2단계와 같다.

## 2026-11-12 — 검색 순위 2단계

- 회전에 묶는다. migration·OpenAPI 없음. R4(MCST 중복 퇴역) 전후 모두 같은 규칙으로 맞다 — 퇴역하면 접힐 무리가 줄 뿐이다.

## 2026-11-12 — C11 정본과 FocusScope fix2 채택

integration-11-review 단일pack의 원장7개·vendor7개를 동일 bytes로 동기화한다.
공통 producer a35481349d6747b4f13b958ae64d9c0bbd0b5413,
FocusScope source1752a539c8d5ae57961a0fa2702d2573d48fefe7의
1.3.1+kortravel.fix.2를 runtime file 직접 의존성과 root override로 연결한다.
Lightning CSS fix.4는 dev 필수이며 지도9a bytes를 유지한다. RN은 vendor/원장에만 두고 웹에 설치하지 않는다.
중앙 workflow 실행 코드는55a921b55d248106cbe320e7f5305f3d3cdb60fe를 유지한다.
C10 checkpoint·원925/e4·원 A/B와 전후 실패 로그를 보존한다.
n150 슬롯2에서 기존 cache를 재사용해 명시 file 설치/실제 UI94+tokens25+Scope15 bytes,
외부 C11 canonical guard 및 최종 frontend gate를 검증 중이다.
검증 완료·독립2리뷰·CI·merge·부모 go 전까지 배포하지 않는다. DB/API/RustFS/Dagster lifecycle 변경 없음.

## 2026-11-12 — A 검토의 공통 Button variant/size 전달 수정

- 원A의 A-CONS-P2-02를 같은 SSR 대조로 재현했다. ghost/link/outline·icon-xs metadata가
  default로 남고 ghost/link에 primary 채움이 남았다. Common 직접 호출은 정상이다.
- variant/size를 공통 primitive로 전달하고 로컬 전체 CVA 색상/크기 recipe는 공통 정본에 위임했다.
  Map에는 focus outline·disabled 설명 도달성 정책만 남겼다. loading root/라벨/포커스·접근성 이름과
  활성화 차단은 유지한다. Link용 buttonVariants도 같은 공통 크기를 사용한다.
- 새 회귀8개는 수정 전6FAIL/2PASS, 수정 후8PASS. 기존adapter21개를 포함해29PASS,
  세 파일 타입·scoped lint PASS, 실제 Map source 전체 Doctor325files 진단0이다.
  기존 Geo 도구/동일 c9 Common Button 원문을 읽기 재사용한 경량 fixture임을 구분한다.
- b102의 GitHub Python3.11/3.12/3.13 unit+lint 단계는 모두 PASS를 확인했다.
  전체 API/Dagster job 완료 및 중앙 정책 PASS와 혼동하지 않는다.
- C10은 metadata/hash checkpoint만 유지한다. disabled fieldset Scope fix2의 C11과 부모 n150 슬롯 전까지
  Map/Weather heavy 설치/build/browser는 보류한다. C11에서 실제 Map 기존432+새8 전체·Doctor/build/
  D286 strict+cleanup을 확인하며, 현재29개를 전체440개 성공으로 집계하지 않는다.
- taskroot validation/map-A-button-closure-20261112/에 before/after SSR·8개·21개·type/lint/Doctor를 보존한다.
  원A/B raw와925/e4/b102 이력은 그대로 두고 원 reviewer closure용 별도 delta를 제공한다.

## 2026-11-12 — B 검토의 CI 계약·문서 크기 실패 수정

- e4 CI와 같은7개 실패를 원 단언 그대로 재현했다. 원시 job 로그와 before7FAIL을
  taskroot validation/map-B-closure-20261112/에 보존한다. 원925/e4·B원문은 수정하지 않는다.
- verify-all-gates에 공통 의존성 명령을 실제 mirror하고 기본 npm/고정 npm의 workspace script를
  같은 감사 규칙으로 읽는다. 명령 삭제·workspace 바꿔치기 변이도 검출한다. 면제는 추가하지 않았다.
- root override 계약은 정본의 CSS와 추후 C10 FocusScope만 명시적으로 direct file/override/모든 lock copy와
  대조한다. 미등록 override·stock 중첩 copy·SRI/선언 drift는 거부한다. package/lock/vendor는 아직 불변이다.
- Playwright runner 계약은 frontend 선언 버전과 immutable64자리 digest를 대조한다.
  Geo 안내 문장은 제품 literal을 유지하며 파서가 포매터 줄바꿈을 읽고 식/문구 drift는 검출한다.
- 관련7개 모듈90PASS(정상/변이 대조군 포함). 전체 backend unit은 기존 WSL venv의
  common/redis/pyshp/timeout plugin 누락으로 collection10오류다. 원시 로그를 보존하고 정확 HEAD CI에서 재검증한다.
- 오래된 완전한 절을 journal-2026-10g/resume-2026-09e에 원문 그대로 보관하고 인덱스/링크를 남겼다.
  옮긴 절을 되넣어 기존 문서가 byte-exact로 재구성됨을 확인했다. 한도225280은 바꾸지 않았다.
- C10은 다음 별도 후보 채택 단계다. n150 heavy 슬롯은 부모 배정 대기이며
  공통·UI runtime·lock/vendor 재포장·운영 API/DB/Dagster lifecycle은 수행하지 않았다.

## 과거 기록 아카이브

| 파일 | 기간 | 엔트리 수 | 크기 |
| --- | --- | --- | --- |
| [resume-2026-10a.md](archive/resume-2026-10a.md) | 2026-10-01 ~ 2026-10-16 | 34건 | 40785 bytes |
| [resume-2026-09f.md](archive/resume-2026-09f.md) | 2026-09-26 ~ 2026-09-29 | 4건 | 7388 bytes |
| [resume-2026-09e.md](archive/resume-2026-09e.md) | 2026-09-19 ~ 2026-09-28 | 22건 | 47243 bytes |
| [resume-2026-09d.md](archive/resume-2026-09d.md) | 2026-09-19 | 1 | 5867B |
| [resume-2026-09c.md](archive/resume-2026-09c.md) | 2026-09-15 ~ 2026-09-16 | 6 | 9544B |
| [resume-2026-09b.md](archive/resume-2026-09b.md) | 2026-09-08 ~ 2026-09-14 | 4 | 14899B |
| [resume-2026-09a.md](archive/resume-2026-09a.md) | 2026-09-05 ~ 2026-09-08 | 4 | 15316B |

## 2026-11-12 — origin/main 병합·925c 리뷰 기준 보존

- 기존 리뷰 commit925c48c74는 재작성하지 않고 origin/main41de16d을 merge한다.
  충돌한 CHANGELOG/journal/resume3개는 양쪽 기록을 모두 남겼다.
- main의 검색 지역 별칭·낱말 덮기 SQL/cursor v6·alembic450과 관련 테스트12개 제품/검사 파일은
  incoming 원문과 일치한다. frontend 전체·root package/lock·vendor는925c와 동일하다.
- 검색/SQL/forward-only 마이그레이션/속성 SQL 단위4개 파일171개 통과,
  유입 Python 파일 ruff와 application migration graph --check 통과.
  DB/API/Dagster lifecycle이나 실제 migration은 실행하지 않았다.
- 부모 workflow는925c에서 이미 커밋·push했다. 원A/B는925c immutable 기준으로 계속하고
  이번 merge-only delta는 별도 재검토한다. common49와 후속 C10/FocusScope 산출물 정책은
  부모/Harvey 소유이며 이번 병합에서 common/산출물은 수정하지 않는다.
- 남은 gate는 정확 merge HEAD CI·delta recheck·최종 release freeze·main merge/부모 go다.
  Map UI-only 배포는 공식 Manager pin/receipt 승격 경로 확정 후에만 진행한다.
  증거는 taskroot validation/map-merge-20261112/에 보존한다.

## 2026-11-12 — c9 정식 D 전체 runner·cleanup exit0 확정

- exact e3ea216c128c3e7ef5346b17db6d4ec3fd5272a0의 새 production 이미지로
  정식 D286/286·flake0·skip0·strict inventory 일치를 확인했다.
- 전체 runner passed/exit0/issues[]이며 독립 exact 조회도 소유 container/network/image 잔존0이다.
  과거 후보6 cleanup exit2와 c8 unit431/1 원시 로그는 그대로 보존했다.
- c9 전체 unit432, reporter/cleanup37, lint/type, Doctor324files 진단0, guard/canonical,
  npm tree/NextSharp/CSS 공개 API 모두 통과했다. 전체 unit은 worker2로 실행했다.
- 사용5개 artifact·원장·lock은 최신 integration-9-review와 일치한다.
  UI/tokens installed checker byte 일치도 확인했다. 후속 commit은 문서만 갱신한다.
- 원시 증거와 프로세스·정리 증거는 taskroot validation/map,
  최종 인계는 AGENT-HANDOFF-codex-map-weather.md다.
  부모 중앙 workflow는 보존·제외하고 독립2리뷰/CI/merge/부모 go 뒤 UI 배포한다.

## 2026-11-12 — c9 정책 검사기와 동일 runtime 산출물 동기화

- integration-9-review의 사용5개 vendor/원장/lock SHA512를 대조했다.
  UI·tokens의 이전 c8과 다른 archive member는 check-dependencies.mjs 하나씩뿐이다.
  runtime·CSS bytes와 core/web/Lightning CSS fix.4는 그대로다.
- explicit npm12 lock-only 설치로 같은 파일명 UI/tokens의 integrity를 갱신했다.
  실제 설치·guard·Doctor·fresh286 D와 cleanup exit0는 n150 전용 cached checkout에서 확인한다.
- c8 단위검사431통과/1실패 원시 로그를 보존했다. 수동중복판정의 실패 안내 대기를 재검증하며
  실패/skip 허용이나 타임아웃 완화 없이 원인을 확인한다. 부모 중앙 workflow는 제외·보존한다.

## 2026-11-12 — c8 동일 산출물 채택과 정식 D 정리 gate 재검증

- 공통670a753의 integration-8-review UI/tokens와 동일 core/web, Lightning CSS fix.4를
  원장 SHA512 대조 후 채택했다. root/frontend 직접 dev 의존성과 root $lightningcss override를 연결했다.
- 같은 파일명의 이전 UI/tokens integrity가 npm 기본 lock-only에 남아 명시 package install로 갱신했다.
  WSL Map node_modules는 만들지 않고 실제 설치/검증은 n150 기존 전용 checkout을 재사용한다.
- Docker 지연 삭제는 최대5분의 제한된 부재 재조회로 확인한다. 소유 label/ID 검사는 유지하고
  성공한 빈 조회만 인정한다. CLI close 뒤 stdout을 판정하며 남은 예산을 각 조회 timeout에 전달한다.
- 정식 D 전체286개와 모든 gate는 후속 결과를 원시 로그와 함께 기록한다. 부모 workflow는 제외·보존한다.

## 2026-11-11 — Map 정식D 브라우저286통과·Docker 후행 정리 인계

- exact9d187a61d에서 D 브라우저286/286·flake0·manifest일치, Playwright child exit0.
  runner는 n150 Docker removing 지연으로 cleanup_container_remaining exit2였다.
  후행 exact 조회에서 소유 container/network/image 잔존0과 worker/runner 종료를 확인했다.
- unit427·reporter32·lint/type/build33routes·Doctor322files0·최신 localcanonical 통과.
  원시exit2는 보존하고 인프라 gate 재확인은 부모 CI에 인계한다.
- 부모소유 workflow는 커밋에서 제외·보존. 최종pack/foundation CI/독립2리뷰/merge/부모go 뒤 배포한다.
  [검증·실제배포계획](reports/common-unification-20261111.md), taskroot의 전용handoff/리뷰패킷 참조.

## 2026-11-11 — Map 두 번째 checkpoint285/286와 마지막 fixture 정렬

- 지도/탭 포커스/History/초안 복원은 통과했다. 남은1개는 orphan run의 summary fixture누락이다.
- summary/list/detail에 같은 실패 run을 넣고 공통 상세 버튼 이름으로 검사한다.
  e2e 타입/lint/spec로딩 통과. 앱runtime source변경은없다.
- 부모소유 common-frontend-policy.yml은제외·보존, localcanonical은최신외부policy와원장으로통과.

## 2026-11-11 — 후보6 브라우저 회귀와 fixture 보완

- 첫 checkpoint230통과/56실패를 보존했다. 지도 public mapStyle 복구는 브라우저에서 확인됐다.
- 지도/URL 탭을 Enter·Space 확정으로 지정하고 중복 History 기록을 막았다.
  Alert data-variant와 Radix data-state 검사, canonical transport/Dagster 조회 fixture를 보완했다.
- unit427/427·lint/type/Doctor0/guard 재통과. exact 후속 checkpoint 결과를 별도로 기록한다.

## 2026-11-11 — common 후보6와 키 없는 지도 public mapStyle 복구

- common `a14301c` / upstream `9a7a348`의 동일 tgz·원장을 설치했다. core는 1.0.1로
  갱신하고 1.0.0 활성 참조·vendor를 제거했다. 라이선스/NOTICE/src 동봉 원본 bytes를 보존했다.
- Map wrapper는 빈 키·공백·CHANGE_ME에 모듈 상수 style을 전달하고 실제 키는 upstream 기본 style을 쓴다.
  자체 지도 생성자·가짜 키·비공개 소스 import는 추가하지 않았다.
- 자동완성 기존 2건과 형태 회귀 6건을 포함한 unit427/427, lint/type/build33routes/Doctor0/
  AST·원장 guard/npm tree/NextSharp 통과. n150 exact checkpoint와 최종 freeze/review/CI는 후속 gate다.
- [후보6 검증 기록](reports/common-unification-20261111.md), [산출물 출처](third-party-common.md).

## 2026-11-11 — 관리자 common Radix/VirtualTable·지도 public API 통합 후보

- 모든 admin 표를 common VirtualTable로 연결하고 Radix primitive/검색 Popover를 채택했다.
  최신 exact 의존성, Zod/RHF/Zustand/Pretendard 실제 사용과 CI AST/무결성·Doctor gate를 적용했다.
- candidate5 lint/type/build/guard/Doctor 진단 0. unit 419/421 통과, common LoginForm 자동완성
  2건은 부모 수정 요청. 최종 freeze·n150 격리 e2e·독립 리뷰·CI/merge/부모 go 전 배포하지 않는다.
- [구현·검증·배포 계획](reports/common-unification-20261111.md), [ADR-123](adr/123-common-admin-ui.md).

## 2026-11-12 — 검색 순위 1단계(alembic 450)

- 회전에 묶는다(직접 회전 금지). 450은 별칭 한 행 INSERT와 receipt CHECK 교체뿐(lock_timeout 1 s). OpenAPI 변경 없음, PinVi 재vendor 불필요. 2·3단계(실효 그룹·중복 접기, 검색 인지도 451)가 뒤따른다.

## 2026-11-11 — ADR-122 개정(멤버십 digest·clock epoch)

- weather #907b7c26 배포 다음 회전에 묶는다. 배포 뒤 첫 예보 run은 meta에 member_count가 없어 전량(no_cursor). 이후 op metadata `membership_verified`(1/0/빈값)·`resync_reason`(membership_mismatch·clock_epoch_changed 빈도)를 본다. 0이 오래 이어지면 weather에 시간 필터로 뺀 행 노출을 다시 요청.

## 2026-11-10 — ADR-122 weather 예보 증분

- 회전에 묶는다. 배포 뒤 예보 job 첫 run은 cursor가 없어 전량(resync_reason=no_cursor), 다음부터 sync_mode=delta. op metadata의 resync_reason·delta_rows·expired_groups와 run 시간을 본다. 되돌리기는 env FULL_RESYNC_HOURS=0. weather DB 복원·provider 설정 변경 뒤에는 예보 job 넷을 run config `full_resync: true`로 한 번씩.
- weather 요청: since 응답의 멤버십 digest(제거 신호)·null point·중복 (위치, provider) 질문(ADR-122 끝 절).

## 2026-11-11 — 영문 괄호 이름 검색·KNPS 대피소 이름 표식(6차 회전)

- 회전에 묶는다(직접 회전 금지). migration·OpenAPI 없음. 검색 변경은 배포 즉시 효과 — MOIS 별칭 backfill 불필요.
- 배포 뒤 `knps_shelters` provider_dataset만 preview→실행 1회(runbook `docs/runbooks/knps-shelters-reimport.md`): `現노고단대피소` 1건만 해시가 바뀌어 `노고단대피소`로 갱신, 나머지 21건 불변.

## 2026-11-10 — 축제 원천 TourAPI 단독(alembic 449)

- 회전에 묶는다(직접 회전 금지). 449가 표준데이터 축제 1,296건을 퇴역시키므로 배포 직후 `visitkorea_festivals` preview → `feature_event_visitkorea_festivals_job` 1회(약 880건 생성, 상세 ≤300) → `/v1/public/festivals/monthly` 확인 → daily schedule 켜기. Manager env 변경 없음.

## 2026-11-10 — #1475 admin 검색 trigram(447)

- 회전에 묶는다(직접 회전 금지). 447은 SHARE 잠금으로 인덱스 6개 빌드(prod 추정 50~75 s, 쓰기만 대기) — 배포 동안 Feature 적재 큐를 멈춘다. OpenAPI 바이트 동일, PinVi 재vendor 불필요.

## 2026-11-11 — #1468 A R4 전환 실행기(alembic 448)

- 운영 창 순서·되돌림 정본은 `docs/runbooks/mcst-theme-transition-r4.md`. 회전(448, attach `off`) → 동결(적재·dedup·관리자 쓰기, 국가유산 큐 미실행) → pg_dump → 새 계획·정밀도 표본 승인 → 표본 리허설 → `--execute --confirm-plan-sha256` → `apply` 회전 → 해제·MCST 적재 1회 → 촬영지 rule PATCH.
- 새 계획·표본은 회전 뒤에 다시 뽑는다(규칙 변경: 부속 시설·번호 동/호·한쪽 지점 30m·물려받은 attach 자기 규칙 재확인·비공개 생존자 금지). 11-11 이전 표본은 무효.
- 이미지 롤백은 DB 복원과 함께(448이 사건 표 FK를 출처별로 나눈다). PinVi M05 소비자는 sign-off까지 꺼 둔다.

## 2026-11-10 — #1468 A MCST 테마 속성(ADR-121) R1·R3

- 회전에 묶는다(alembic 446 — catalog `feature.place_attributes`·`feature.dataset_place_attributes`·판정 `provider_sync.theme_attach_decisions`). 붙임 모드 `KOR_TRAVEL_MAP_MCST_THEME_ATTACH_MODE` 기본 `off` — 배포만으로는 적재가 바뀌지 않는다. 반려 업종 행(약 20,396) 미적재만 즉시 적용(기존 Feature는 그대로).
- 순서: Map PR 머지 → PinVi 재vendor PR(user·admin 핀, M05 pair contract) 머지 → 회전.
- 다음(R4, 소유자 확인 뒤): 전환 executor(+M05 사건 출처 일반화) → 운영 창(적재·dedup 동결) → 계획 실행 → `apply` 켬 → 촬영지 rule `c09e1efd…` place_kind PATCH. R2 dry-run 수치는 설계 §8.1.1.
- resume 220KiB 상한: 2026-09-19 (3) 절(5,767B)을 `archive/resume-2026-09d.md`로 원문 그대로 옮겼다.

## 2026-11-10 — 운영 검색 점검 수정(#1476~#1478)

- 배포 뒤 transport rail-stations 적재를 한 번 더 돌린다(분류 06030200→06030300, feature_id는 그대로). 그다음 dedup refresh를 돌려 영상 후보 쌍을 큐에 올린다. 여수엑스포역은 transport#179가 해결되면 들어온다.

## 2026-11-10 — #1468 D 국가유산 행사 회차 묶음·장소 좌표

- 배포 뒤 `feature_event_krheritage_events_job` 1회(preview 먼저). 회차별 옛 Feature 5,286건은 그 run이 retired로 내리고 행사 약 1,316건이 선다. 좌표는 약 23.6%(같은 시군구 동명 장소 Feature). migration·OpenAPI 없음.

## 2026-11-10 — #1468 B·C dedup 쌍 규칙

- 회전에 묶는다(직접 회전 금지). 배포 뒤 Dagster에서 `consistency_dedup_refresh_daily_schedule` 상태 확인 — 멈춘 기록이 있으면 start. 첫 실행 뒤 쌍별 큐 수를 예상치와 비교. 기존 367건은 dry-run(병합 77·거절 272·불확실 18), 적용은 소유자 승인 뒤.

## 2026-11-10 — #1459 TourAPI 14·28

- 관광지 job 하나가 12·14·28을 함께 적재한다(19,030건). 배포 뒤 산막이옛길·태권도원·국립세종도서관 검색을 T-TOURAPI-LOAD에서 함께 확인한다.

## 2026-11-10 — #1459 검색 별칭·override

- 배포(444) 뒤 별칭은 즉시 효과. MCST 재적재 뒤 runbooks/1459-category-overrides.md의 3건을 admin API로 적용한다.

## 2026-11-09 — KNPS 대피소 공식 원본 핀 상향

- python-knps-api PR19(`3b89895`) 핀. 현재 공식 배포본 22건(중청·장터목·세석 포함)이 Map place 22건이 된다. 배포 뒤 knps_shelters provider_dataset만 preview→실행(runbook `docs/runbooks/knps-shelters-reimport.md`). 성공 뒤 대피소 schedule만 켠다.
- 주의: KNPS point loader는 snapshot에서 빠진 행을 retire하지 않는다(`retire_absent_from_snapshot` 미사용). 운영에는 2013 ID 행이 없어서(2026-11-09 identity 0·03080100 feature 0) 이번엔 무관하다. 원천 파일명·순번이 바뀌면 source_id가 바뀌어 옛 행이 남는다.

## 2026-11-09 — MOIS 숙박 우선 적재

- 머지·배포 뒤: 숙박 업종만 수동 적재 → 예시 호텔 검색 확인 → MCST 중복은 검토 큐에서 MOIS master로 병합 → 이어 달리기 sensor 켜기. alembic 442(별칭만).

## 2026-11-09 — #1459 TourAPI 관광지

- 다음: 회전에 Map SHA를 묶는다(alembic 441) → 관광지 job 1회(preview 먼저) → #1459 목록 검색 확인 → daily schedule 켜기 → #1459 댓글. 판정은 acceptance `T-TOURAPI-LOAD`.

## 2026-11-09 — 전통시장·특화거리 공개 파일

- 다음: 배포 회전에 이 Map SHA를 묶는다 → 두 dataset `POST /v1/ops/pipeline/requests`(preview 먼저) → 건수(1,393·274)·#1459 시장 검색 → 두 schedule 켜기. 판정 acceptance `T-MARKET-LOAD`.

## 2026-11-09 — #1459 지역 검색·좌표 fallback

- 배포 뒤 축제·주차장·국가유산 재적재로 좌표를 채우고 MCST 테마 4종은 재적재로 #1447 분류를 반영한다. 마이그레이션·OpenAPI 변경 없음.
- 남은 일: T-TRIP-DATA-GAPS(TourAPI place 원천·검색 별칭 migration·concierge 분류 upstream).

## 2026-11-09 — #1459 전통시장 표준데이터

- 다음: 배포 회전에 Map 머지 SHA를 묶는다 → 운영 키로 15012894 Open API 활용신청(현재 403) → `POST /v1/ops/pipeline/requests`(preview 먼저) → 건수·#1459 시장 검색 확인 → schedule 켜기. 판정은 acceptance `T-MARKET-LOAD`.

## 2026-11-09 — #1459 transport 장소 검색(ADR-120)

- 배포(438) 뒤 휴게소 job 1회로 이름 215건 갱신. 역·항구는 transport가 `TRANSPORT_MAP_CURRENT_ENABLED`·수집을 켠 뒤(Codex) job 1회 → schedule start. OpenAPI 불변.

## 2026-11-07 — Valkey 상태 쓰기 재시도

- 다음 회전에 묶는다(소유자). writer socket timeout 10 s는 Manager env(code-server만), API는 2 s 유지.

## 2026-11-07 — 통합 테스트 PG 비내구·tmpfs

- 테스트 cluster는 전부 `make_nondurable`을 거친다(새 fixture도). tmpfs가 모자라면 `KTM_TEST_PG_TMPFS_SIZE`.

## 2026-11-07 — #1455 저배율 cluster 집계

- in-bounds cluster SQL 재작성(마이그레이션·OpenAPI 변경 없음). 배포 뒤 PinVi zoom 6~8 응답을 다시 잰다. worker 증설은 하지 않는다 — 느린 요청이 작은 요청을 막지 않음을 실측했고, worker마다 DB 풀(최대 15)·process-local 공개 키 캐시가 생긴다.

## 2026-11-07 — KNPS 미적재 확대: 대피소 원천 소비

- 최신1452/1453의 스케줄·보호지역 정책을 보존한다. 공급자PR18의 중첩 SHP Point·CRS/인코딩·전역ID·geometry-only 지문과 손상 입력 경계를 보완하고 소비자draft1454에서 실제 병합 핀으로 연결한다.
- WSL 합성 public client→Map 변환, 격리PG→실제 Map/Pinvi API/Chromium 검증을 진행한다. 공식 원천·운영 적재·최종 UI는 docs/runbooks/knps-shelters-reimport.md의 Claude Code 인계를 따른다.

## 2026-11-06 — #1450 Option A 보호지역 allowlist

- 보호지역 지정 allowlist·역지오 실패 행 drop, 위험지역·선형시설 미적재(schedule 6개로 줄어듦). 배포 뒤 보호지역 재적재.
- 다음: knps-api#17(대피소 원천) 해소 뒤 핀 상향.

## 2026-11-06 — #1450 KNPS dataset별 schedule

- KNPS operation에 결박된 dataset마다 월간 schedule(registry 유도, 2분 간격)과 admin "지금 실행"의 dataset 결박을 넣었다. 새 schedule은 STOPPED로 생기므로 배포 후 운영에서 켠다.
- 다음: T-KNPS-DATA-GAPS 소유자 결정.

## 2026-11-05 — #668 패키지 head·검증 fixture와 문서 크기 보완

- 437 누락의 실제 graph 회귀1실패를 확인하고 정본 생성기로 패키지 graph를 갱신했다. head 검사는 유지하며 관련18개가 통과했다.
- 기존 curated command의v1 테스트 fixture3개는 새 버전 인자를 명시적으로1로 검증하도록 맞췄다.
- resume의220KiB 상한 초과를 해소하기 위해2026-09-15~16의6개 원문 절을 archive/resume-2026-09c.md로 분리했다. 상대 링크만 재기준화하고 역치환 후 원문 바이트 일치를 확인했다. 기존 제목/링크와 상단 인덱스를 보존했다.

## 2026-11-05 — #668 명령 조정 첫 구현·실패 우선 검증

- draft1451을 먼저 만들고 새 API 부재1실패, 기존PATCH 지문의 생략/명시NULL 충돌1실패를 확인했다.
- 동일actor/op/key 잠금에서 부재 claim+terminal409를 커밋하고 늦은 원래 요청을 막는다. 처리중 claim은 pending, 검증한 terminal은 completed로 반환한다. expected_actor는 인증 context와 비교만 하며 권한 선택에 쓰지 않는다.
- PATCH에만presence 보존 지문v2를 적용한다.437은기존v1을수정하지않고1/2를허용한다. 원래PATCH와조정 모두버전검사를먼저해과거v1을자동확정하지않는다. 다른명령v1은유지한다.
- API관련단위29·실제HTTP/auth/PostgreSQL 핵심1개·mypy247파일을통과했다. 초기라우팅정책미등록과바뀐helper테스트signature2건은보완했다. 아직경합/권한/과거지문/실패확장·OpenAPI·두최종리뷰·전체CI·머지는남아있다.
- 운영접근/배포/시험은없고최종prod는Claude Code담당이다.

## 2026-11-05 — Pinvi #668 명령 조정 계약 착수

- Pinvi#667/PR681(cb3b2f6)을 두 최종 리뷰·CI15성공·WSL 실제UI/RustFS 검증 후 병합했다. 다음은#668이며 최신Map mainad75031에서 시작한다.
- 단순 부재 조회는 늦은 옛 명령을 막지 못하므로 actor/operation/key 잠금 아래 영구 중단 결과와 기존 terminal/pending을 구분한다. Pinvi는 해제 후 새 승인 attempt 키를 써야 한다.
- 설계·검증 계획은 docs/execplan/pinvi-668-feature-command-reconciliation.md. draft먼저/자주push, WSL·두 독립 리뷰·CI 후 소유자Map부터 머지한다. 운영 접근·배포·시험은 없고 최종prod는Claude Code 담당이다.

## 2026-11-04 — #1444 묶음 리뷰 보완(Claude Code)
- #1445~#1448 리뷰 보완: 행사 회차 비교 완화·KHA fallback 종료일 정정 적재·MOIS 업태 해시 범위·MCST 미도달 dataset 재시도 표기·OpenAPI 장부.
- 배포 전 확인: admin OpenAPI digest 변경 → PinVi 재vendor 먼저. MCST 약 2.9만 건 미분류 전환·행사 85건 격리는 재적재 때 일어난다.
- 다음: PinVi 재vendor 후 회전. 행사 격리 자동 해제는 T-EVENT-QUARANTINE-RELEASE에서 소유자 결정.

## 2026-11-04 — #1448 최종 리뷰 보완·검증
- 후속 finalize 실패와 이미 관측한 fetch/load 실패를 병합하고 원문 예외의 Dagster 직렬화를 차단했다. 두 순서 회귀·직전 구현 음성 대조 통과.
- 전체 WSL PG 1,624개 통과·기존 조건부 skip14, targeted114 및 계약/표면43 통과. 실제 UI는 dataset 이력까지 5흐름을 최신 source로 재검증했다.
- additive admin OpenAPI의 baseline/pending receipt SHA를 동기화했다. 운영 receipt 상태는 pending을 유지한다.
- 최종 두 리뷰·CI를 확인하고 Map #1448을 머지한 뒤 Pinvi #635로 진행한다. 운영 검증은 Claude Code 담당이다.

## 2026-11-04 — #1448 MCST 실제 결과 추적
- SDK #20 merge00a78df 핀과 dataset별 즉시 완료·재시도 보존·선택 전 적재 경계를 구현했다.
- 실제 PG 12 done/1 failed·root FAILURE/92%·완료 시각/causal seal 보존, 좁힌 선택/비선택 비활성 2건 및 관련 PG54/API198 통과.
- WSL 실제 Map 운영 UI 4흐름과 공식 golf 기본 factory 조회 통과. 안전한 증거는 docs/reviews/map-mcst-import-outcomes-wsl-live.json.
- 두 예비 리뷰 지적은 반영했다. 최종 head 전체 CI·두 독립 최종 리뷰 후 머지한다. 운영 접근·배포 없음.
- #643/#1444를 다시 읽었다. 남은 Pinvi635/636/637/638/641/653은 다음 묶음에서 진행한다.

## 2026-11-04 — MCST 승인 복구·데이터셋별 적재 완료 보존 착수 (#1441/#1442)

- 최신 Pinvi #643 본문/댓글과 Map #1444를 다시 읽었다. 남은 Map #1441/#1442를 같은 소비자 PR로 처리한다.
- 공급자 python-mcst-api #20을 00a78df로 병합했다. 두 최종 전문 적대적 리뷰·전체 CI·WSL 오프라인 113개/14 subtest 및 공식 공개 골프장 키 없는 live가 통과했다. 실제 SDK가 541행·14열을 읽었고 원문 CSV는 커밋하지 않았다.
- Map은 공급자 핀을 실제 병합 커밋으로 올리고 기존 요청 계측 세션과 승인 경로의 호환성을 확인한다.
- 각 데이터셋 load가 커밋되면 기존 frozen membership과 인과적 seal로 즉시 완료한다. 늦은 다른 fetch/load 실패로 완료 결과를 되돌리지 않고 재시도는 이미 완료된 membership을 다시 적재하지 않는다.
- 전체 run 실패 사실은 보존하고 실제 성공/실패와 원인·진척을 데이터셋별로 표시한다. 다른 provider의 완료 정책이나 보호된 baseline을 바꾸지 않는다.
- 초안 PR을 먼저 만들고 실패 우선·실제 PG runtime·운영 화면의 로컬 UI·두 독립 전문 적대적 리뷰와 최종 CI 뒤 병합한다. 운영 접속·배포·검증은 하지 않는다.

## 2026-11-04 — 실제 분류 UI 검증·성능 하네스 파라미터 보완

- Map 5fcb015 → Pinvi 5048156 → Chromium 실제 UI 13항목을 통과했다. 공개 CSV의 실제 열·분류 tuple을 재현한 fixture로 호텔·카페·펜션·박물관, TYPE이 빈 촬영지의 미분류, 공백이 다른 국가유산 우선 순위와 행사 상세를 확인했다. 이름·주소·좌표는 테스트 값이며 원문 CSV를 저장소에 넣지 않았다.
- 배경 타일만 고정했고 제품 HTTP mock·dependency override는 없다. 모든 소유 서버·테스트 DB 컨테이너를 종료했다.
- 두 독립 전문 리뷰어가 제품 5fcb015에서 잔여 P0/P1/P2 없음으로 판정했다.
- 전체 단위 검사에서 성능 하네스의 새 alias_compact bind 누락 1개를 발견했다(나머지 3,642 통과·조건부 6 skip). 하네스 3곳을 보완하고 관련 17개·Ruff·main mypy 174파일을 통과했다. 전체 단위·PG·최종 CI를 이어간다.

## 2026-11-04 — 실제 MCST 분류 형식·공백 별칭 보완

- 공개 공식 CSV 5종을 다시 확인했다. 촬영지 원천은 CATEGORY가 없고 TYPE도 비어 있어 물리 업종을 확정할 수 없었다. 혼합 시설에서 불명·충돌은 미분류로 표시하고, 알려진 캠핑 전용 원천은 캠핑 분류를 유지한다. 이름·브랜드로 추정하지 않는다.
- 실제 반려동반여행/펜션·박물관·미술관·문예회관, 반려동물식당카페/카페·식당, 공원·전시/기념관 등 구조화된 값을 반영한다. 촬영 매체 FORMAT을 업종으로 사용하지 않는다. 기존 식별자·원문·색상은 유지한다.
- 별칭의 공백 차이로 국가유산이 테마 원천보다 뒤에 나오는 두 경우를 재현했다. 기존 GIN 후보에서 원래 이름 정규화 일치로 순위를 계산하며 목록·총계·페이지 이동을 함께 검증한다. 순위 의미 변경으로 cursor v3를 사용한다.
- 새 실제 형식 회귀는 수정 전 11개 단언 실패, 공백 별칭은 2개 실패였다. 수정 후 관련 단위 123개·PG 33개를 통과했다. 별도 PG에 비일치 1만 행을 넣은 실제 SQL의 기본 실행계획에서 GIN 사용·features 전체 스캔 없음, 실행 6.855ms를 확인했다(운영 성능 수치가 아니다).
- 이전 15b75fe/222e521 리뷰·전체 테스트로 이번 추가 변경을 승인하지 않는다. 새 독립 전문 적대적 리뷰 두 명·WSL 전체 관련 검사·실제 UI·최종 CI를 진행한다.
- Pinvi #643 최신 본문에 추가된 #663 상세 카드 지연도 후속 범위에 포함했다. 운영 접속·배포·검증은 하지 않는다.

## 2026-11-04 — Feature 품질 최종 WSL 검증

- 제품 15b75fe의 독립 전문 적대적 리뷰 A/B 모두 잔여 P0/P1/P2 없음이다.
- 최종 WSL 전체 PG 통합 1,617개 통과·조건부 14개 skip(743.78초), 전체 unit/lint 3,631개 통과·조건부 6개 skip, 관련 API 48개를 통과했다. API 카테고리 회귀의 이전 145개 고정값을 146개로 맞추고 행사 path·star 아이콘을 명시적으로 검증했다. 이 보완에는 제품 코드 변경이 없다.
- 실제 Map 15b75fe → Pinvi 80593b4 → Chromium UI 11항목을 통과했다. 별도 테스트 DB·정상 앱 lifespan·실제 HTTP를 사용했고 배경 raster 타일만 고정했다. 제품 API mock·dependency override는 없다. 행사 기간·장소 모달, 업종 라벨 5종, 격리 행 공개 제외를 확인하고 소유 fixture 서버·컨테이너를 종료했다.
- 관련 안전 결과는 소비자 PR #662의 `docs/reviews/pinvi-1439-event-local-live.json`에 보존한다. 최종 테스트/문서 커밋의 exact HEAD 리뷰와 CI 후 Map → Pinvi 순서로 병합한다. 운영 접속·배포·검증은 하지 않았다.

## 2026-11-04 — 적대적 리뷰의 회차 비교/관리자 보정 충돌 수정

- 두 최종 리뷰어가 KHA fallback guard의 effective 값 비교를 지적했다. 동일 원문이 관리자 보정 때문에 거부되거나, 반대로 보정값과 같은 다른 원천 회차가 통과할 수 있었다.
- 해당 source entity 소유의 provider base로 회차를 비교한다. 품질 격리는 기존대로 override가 반영된 표시값을 사용한다.
- b19d08b의 실제 guard 본문을 실행한 음성 대조에서 관리자 장소 보완 뒤 동일 원문·연락처만 변경한 원문 재수집, 관리자 종료일 보정이 다른 회차를 가리는 경우 등 3개 실패·정상 대조 1개를 확인했다. 수정 후 재투영·ACL·회차 실제 runtime PG 18개를 통과했다.
- 기존 전체 PG는 리뷰 보완을 위해 434개 통과·5개 조건부 skip 시점에 중단했다. 최종 소스로 전체 PG 및 두 exact HEAD 리뷰·CI를 다시 진행한다.

## 2026-11-04 — #1438/#1439 현재 원본 재투영·품질 전이 검증

- 현재 primary 원본의 명시적 7개 dataset만 분류·marker base를 재투영한다. 소유 원천이 다른 base·override·주소·상세·팔레트·퇴역 상태를 보존하고 두 번째 실행은 무변경이다.
- 실제 Dagster 역할의 base 조회 권한 누락을 재현했다. protected table의 DML 금지는 유지하고 필요한 5열 SELECT만 허용한다. 436 catalog marker 이전의 봉인 baseline은 그대로 두며 열 권한 drift를 reconcile에서 제거한다. 열 제한은 행 제한이 아니며 내부 공통 runtime에 적용된다.
- KHA fallback 동일 키의 다른 기간 유입을 실제 PG에서 재현·거부하고 rollback 뒤 기존 원문/head/base/표시 보존을 확인했다. 기존 행사 격리는 override가 반영된 표시 정보를 사용하고 자동 해제하지 않는다.
- 전체 unit/lint 3,631개·조건부 skip 6개, main 174개 파일 mypy, import-linter 4계약, CI 범위 Ruff 및 OpenAPI all-profile drift 검사를 통과했다. 분류/ACL/검색 PG 28개, 확장 재투영/ACL 거부·반복 reconcile PG 15개를 통과했다. 새 repair·merge guard를 끈 음성 대조는 5개 단언 실패·오류 0개였다.
- 별칭 전국 검색은 현행 migration 436 seed와 source 순위가 WSL 실제 PG에서 기대 순서를 만족했다. 운영 결과와의 차이는 최종 Claude Code 검증 시 alias seed·원천 분류·배포 revision을 확인해야 한다. 운영 접근·배포는 수행하지 않았다.
- 초안 #1447에서 두 독립 전문 적대적 최종 리뷰와 전체 PG/CI를 이어간다. Pinvi 정본 행사 필드 투영은 별도 소비자 PR에서 연결한다.

## 2026-11-04 — #1438 구조화된 시설 분류 회귀

- MCST 혼합 시설 4종·캠핑 CSV의 CATEGORY1/2/3로 업종을 결정하며, 불명·충돌은 기존 fallback을 유지한다. 이름·브랜드로 업종을 추정하지 않는다.
- MOIS는 기존 승격 업종의 명시적 업태만 세분화하고 세 분류 근거를 새 원본에 보존한다. legacy ID seed·자연키·팔레트는 유지하며, payload hash 사전 계산과 실제 변환을 일치시킨다.
- 수정 전 MCST 9개·MOIS 11개 단언 실패를 재현했다. 원본 동일 head의 기존 행 재투영, 행사 정합성, 검색 실제 PG 검증은 같은 초안 #1447에서 이어간다.
- 운영 접근·배포는 하지 않는다. 완료 표시는 두 독립 적대적 리뷰·WSL 및 CI 후에만 갱신한다.

## 2026-11-03 — PinVi #643 관리자 조회 연계 (#648/#651)

## 2026-11-04 — Pinvi #643 날씨 품질 묶음

- 초안 #1446에서 Map #1440의 가까운 빈 요약 후보가 다음 위치의 과거 실값을 가리는 경로를 보완한다. 표본·출처·실제 값이 모두 있어야 선택되며 0/false는 유효하다. 선택된 위치의 전체 구간·부분 상태·출처·신선도·전날 비교를 보존한다.
- 실제 Valkey의 수정 전 3개 단언 실패·수정 후 전체 9개 통과를 확인했다. 두 독립 적대적 리뷰와 WSL 전체 관련 검사·CI를 완료한 뒤 병합한다.
- Pinvi #642의 카드 stale 전파·배지는 소비자 PR로 이어간다. 운영 설정과 보관 데이터는 이 작업에서 조회·변경하지 않는다. 최종 운영 검증은 사용자 지시에 따라 Claude Code 담당이다.

**작업**: 한국어 관리자 Feature 검색에 이름·주소·ID만 검색하는 명시적 범위를 추가하고,
중복 검토 목록을 기존 ops read principal로 조회할 명시적 읽기 경계를 제공한다.
기존 operator 쓰기 권한을 public/service token으로 확장하지 않는다.
**검증**: 기존 희소 질의는 원천 48건을 한 번 읽었다. 제한 범위는 비일치 후보의 원천 접근 0과 현재 원천·기본 전체 검색·페이지 이동을 WSL PG18로 검증한다. 2026-11-04 WSL 관련 API·권한·PG18 회귀 154개와 main/API mypy, CI 범위 ruff, import-linter 4계약을 통과했다. 전체 unit/lint 3,587개 통과(조건부 6개 건너뜀). 리뷰의 OpenAPI token+scope AND 조건 누락을 보완하고 관련 계약·인증 53개를 통과했다. 독립 리뷰어 두 명의 최종 소스 검토에 차단 사항이 없다. 생성 frontend 타입 누락을 CI에서 발견해 재생성하고 drift 검사를 통과했다. 전체 API 1,596개·coverage 77.90%(기준 70%)를 통과했다.
전체 통합 CI는 1,589개 통과·14개 건너뜀·신규 테스트 1개 실패였다. 선행 잠금 테스트가 커밋한 주소 행과의
간섭을 WSL에서 같은 순서로 재현했다. 테스트별 고유 이름·주소로 격리한 뒤 관련 11개를 통과했다.
리뷰의 음성 대조가 행별 이름으로 인한 동률 cursor 검증 약화를 찾아, 페이지 테스트 세 행은 같은 전용 이름을 유지한다.
API 구현·스펙은 보존하며 전체 통합 검증·최종 CI를 다시 진행한다.
운영 배포·테스트는 사용자 지시대로 Claude Code가 최종 담당한다.
**이전**: PinVi PR #659(d6e0ddc)로 관리자 제안 큐 세 항목을 머지했다.
**다음**: Map 읽기 변경 머지 후 PinVi 소비자 경로·오류 표시를 연결하고 남은 데이터·지도·날씨·알림을 진행한다.

## 2026-11-03 — weather_state 503 페이지 재시도(PR #1437)

weather 503은 실패한 페이지만 `Retry-After`를 지켜 다시 묻는다(ADR-114 W3). **다음 한 작업**: 머지 → 다음 후속 회전
(PinVi #615와 함께). 경합 code를 내는 weather 배포 뒤 재시도 대상에서 `EXPORT_NOT_READY`를 뺀다.

## 2026-11-02 — feature 검색 순위·별칭·주차장 표시 이름(alembic 436)

브랜치 `feat/search-relevance-aliases`. `/v1/features/search` 순위(별칭·포함·bbox 가중·분류 그룹·이름 일치), 별칭 표
436, 공개 read 주차장 표시 이름. OpenAPI 불변(PinVi 재vendor 불필요). **다음 한 작업**: CI 초록·적대 리뷰 2회 → 머지 →
다음 pair 회전(PinVi #615와 함께)에 배포 — 436은 새 표·seed 4행·receipt CHECK뿐이라 적재 정지 불필요.

## 2026-11-02 — weather_state 단기 하한·W5 상한(운영 실측)

prod `weather_state_forecast_short`가 "53건 < 하한 1000"으로 교체를 거부했다. 단기 한 회차(격자 300)는 완결돼도 약
340~375곳(실측 273곳)이라 하한을 250곳·65%로, 중기는 target 21곳이라 300→14곳으로(ADR-114 표). W5 상한 900→2,700초.
**다음 한 작업**: CI → 머지 → 소유자 pair 회전(Manager #576 timeout env와 함께).

## 2026-10-28 — ADR-117 퇴역 PR 진행 중

PR #1432(브랜치 `feat/adr117-retire-sh-snapshot`, base main — #1426·#1431 머지 뒤 재기준). alembic 435가 SH 스냅샷·
스칼라 정책·scope 경로(411~433)를 지운다. **다음 한 작업**: CI(PG18 한 lane) 초록 → 소유자 머지 → live301 격리 스택
통합 → prod 배포(419 runbook처럼 적재 schedule 정지·in-flight 0 확인, API·code-server pair 동시 교체).

## 2026-10-28 — T-PG18-CI: CI·compose를 PG18 공용 digest 한 lane으로(ADR-118, #1431)

공용 PG 16→18 뒤 CI 통합 suite를 `postgis/postgis:18-3.6@sha256:4a43e3c3…` 한 lane으로 바꿨다(옛 PG16 alpine·glibc 삭제).
PG18이 드러낸 가정 — `400` fresh guard(`attstattarget` NULL·소유자 MAINTAIN·contype `'n'`), catalog 해시의 `'n'` 행,
RESTRICT 23001, parent420 ACL digest — 을 major 무관하게 고쳤고 head 오라클을 pg_dump 18로 재생성했다. migration은 없다.
n150 CI-parity 4세션 초록(통합 1988 PASS/23 skip). 남은 것: GitHub CI·머지, prod PROJ 7→9 drift 검사(acceptance).

## 2026-10-28 — #1426의 main 병합 뒤 resume 크기 경계 복구

ebb92ca9의 새 Python CI는 문서 크기 한 항목에서 실패했다(resume 227100B > 225280B).
§8에 따라 9월8일 M05 완료 이력 한 절 5075B를 원문 그대로 기존 9월 archive로 옮겼다.
기존 archive 세 절과 나머지 live 본문은 보존하고 원래 위치의 원문 링크·상단 탐색표를 남긴다.
제품·시험·상한·현재 미완 판정과 snapshot profiles OFF는 그대로다. 새 exact-head CI와 UI는 별도다.

## 2026-10-28 — #1426의 main 충돌·기존 통합 회귀 호환 교정

기준 head `28a97e6d`의 양 PostGIS CI는 각각 6개가 실패했다. main `fddc1659`의
배포·공개 UI 수용 기록과 PR의 WI-5~11 기록을 모두 보존해 두 문서 충돌을 해결했다.
434의 장부 L-only·epoch=0 단건 진입을 따르도록 기존 시험 네 파일을 교정했다.
승인 요청 행의 실제 잠금 timeout·rollback·동일 key 복구, K→L 대기 task 취소와
pool1 재사용, 현재 schema head의 ACL, 같은 TX의 확정 prefix 선점을 검증한다.
장부 뒤 확정으로 승격하는 역순은 계속 23514이며 실패 TX의 변경은 rollback된다.
제품 코드·SQL·마이그레이션·운영 flag는 바꾸지 않았다.

로컬 alpine 고정 digest에서 기존 실패 6개가 77.93초에 통과했다. CI 범위 Ruff,
main mypy 198파일, import-linter 4계약도 통과했다. 넓은 `ruff check .`의 기존
비제품 문서 스크립트·journal 검사 스크립트 7건은 별도 실패로 보존했다.
새 후보 전체 CI·독립 최종 리뷰·UI·434 운영 배포는 아직 미완이며 전체
T-CWRITE-01~09 미완·snapshot profiles OFF와 ADR-117 선행 조건을 유지한다.

## 2026-10-28 — 현재 배포·원51복구·공개 UI13 수용

Map001487에 검증6611이 포함돼 별도 구버전 재배포는 하지 않았다.
PG18 유지보수 뒤 원 RUNNING51을 복구했고 원 STOP13·외부3을 포함한67상태가 같다.
공개 UI13·정리는45.225초에 통과했다.
[운영 정산](reports/2026-10-27-bound-snapshot-stale-replan.md#현재-배포-포함원51복구공개-ui13-수용)에
실패 이력을 보존했다. 전체 writer9개 미완/OFF·CPU/RSS 미측정을 유지한다.

## 2026-10-27 — typed stale 복구 코드의 최종 CI·후보UI·정상 머지

정확6611 CI10과 양 PostGIS(glibc1953PASS/23skip·alpine1947PASS/29skip), 원 writer
pair2·후보 실제UI14 및 두 독립 검토 뒤 #1424를 mainc3adc0c로 정상 머지했다.
새17개는 전체 suite/skip 전집으로 포함을 확인했으며 개별 PASS event 계측은 아니다.
[최종 정산](reports/2026-10-27-bound-snapshot-stale-replan.md#정확6611의-최종-ci실제-ui정상-머지-수용)에
원 실패·source6611/API와 f29 UI build 구분·쿠키 삭제/401/정리를 남겼다. archive 원문
9819B 뒤 footer로 EOF P3를 닫는다. 운영433/공개UI는 후속이며 전체9미완/OFF를 유지한다.

## 2026-10-27 — Codex PR 통합 리뷰의 비잠금 항목(WI-5~11)

최근 1주 Codex PR 46건(#1358~#1419) 통합 리뷰를 하나의 PR로 정리하는 작업 중 잠금 순서와
무관한 항목이다. 브랜치 `feat/map-codex-review-misc`에서 만들어 통합 PR 브랜치에 합친다.

- **WI-5** shadow hook이 순서가 뒤바뀐 bundle의 record key를 recorder에 넘겨 23514로 적재
  transaction 전체를 rollback시켰다. 저장 head가 그 record일 때만 capture한다. 운영은 shadow
  scope 미설정이라 휴면이었다(n150 Dagster env 읽기 확인).
- **WI-6** 관리 파일의 오프라인 업로드 링크가 없는 상세 경로(404)를 가리켰다.
  `/admin/offline-uploads`로 고치고 `_build_links`의 모든 href가 `page.tsx`에 대응하는지 본다.
- **WI-7** inbound 자격 증명 목록 하나로 기동 distinctness와 `/v1/service/*`의 403 판정을 묶었다.
  수동 생성 digest가 feature-request·reconciliation digest와 같아도 통과했고, 그 토큰은 403이
  아니라 401로 떨어졌다. 운영 API env(읽기만)는 설정된 8종 사이 충돌 0건이다.
- **WI-8** K 없는 정상 반환에서 정리만 실패하면 503 대신 연결을 폐기하고 commit된 결과를
  돌려준다. ownership reload는 일반 session을 쓴다.
- **WI-9** 기준선 측정 harness를 필수 CI에서 뺐다. 공용 container 안의 전용 DB에서 DML 비중첩·cold/warm
  hash·개수만 본다. reader snapshot pool 경합 시험의 대기를 5초로 올렸다.
- **WI-10** 지도 cluster·geometry label·clickable marker를 Tab·Enter/Space로 고를 수 있다.
  `audit:dev`의 `|| true`를 뺐다(redocly 1.34.22로 dev 전체 audit 0건).
- **WI-11** SH 설계 문서 3건 superseded, 418·424 정오표, integration-map §3 admin-features 행,
  runtime_privileges docstring(ADR-100). T-CWRITE-04 링크는 main이 먼저 고쳤다.

검증은 n150의 CI와 같은 네 pytest 세션·lint·frontend·Playwright에서 했다(결과는 PR 본문).

## 2026-10-27 — alpine 관찰자 cold-array codec 경계 최소 교정

원alpine2FAIL/1945PASS/29skip을 보존했다. 기존관찰자300ms timeout stack은
SELECT 본문전 asyncpg int4[] introspection이어서 SQL exact-holder membership을 bool로
반환하도록2줄만 바꾼다. PID/start/login/Lock/ungranted·300ms/0.8초/1초를 유지한다.
[원실패·실측대기](reports/2026-10-27-bound-snapshot-stale-replan.md#alpine-관찰자-cold-codec-실패의-최소-교정)를
명시하고 source두리뷰뒤 원pair2만실측한다. runtime·운영0/전체9미완/OFF를 유지한다.

## 2026-10-27 — 실제 제품16·후보UI14 뒤 head oracle 빈줄1개 교정

f29 local16과 후보UI14는 통과했으나 전체glibc CI는1952PASS/23skip 뒤 head-schema
정본 비교1개에서 실패했다. complete live dump diff의 초과빈줄1개만 교정하며 함수/
runtime/API/UI/migration은 바꾸지 않는다.
[원 실패·승계 한계](reports/2026-10-27-bound-snapshot-stale-replan.md#f29-전체-glibc-ci의-oracle-형식-실패)를
보존하고 새exacthead CI와 두리뷰가 끝나기 전 머지하지 않는다. 전체9미완/OFF/운영0이다.

## 2026-10-27 — typed reset 실제 제품16 통과, CI 계약 교정 중

source6cce26ef의 단일 owned16은16PASS18.90초/정확 CID·volume1·label0 정리PASS다.
양 caller 저장원본 재계획·후처리/seal·원 replay 불변과 새권한·경합 경계를 확인했다.
source2591/SDK53전후/import63/Common19네지점도 검산했다.
[실제 수용·CI 구분](reports/2026-10-27-bound-snapshot-stale-replan.md#교정-source6c의-실제-제품16-수용과-ci-경계)을
남겼으며 CI 문서크기/ACL선언 두 실패를 보존하고 교정 중이다. 전체9미완/OFF/운영0이다.

## 2026-10-27 — 첫 제품 PG14PASS/2FAIL 보존과 canonical head 교정

owned16 첫 실행은14PASS/2FAIL22.46초였고 정확 CID·volume1·전체 label0 정리는
통과했다. prokind 자료형과 application graph432 누락을 좁게 교정한다. startup 엄격검사는
유지하며 head 불일치 후 inventory skip을 별도 손상으로 확대하지 않는다.
[원 실패와 미실행 post gate](reports/2026-10-27-bound-snapshot-stale-replan.md#첫-제품-owned16-실패와-canonical-head-교정)를
보존하고 기존 source/head 계약을 확장했다. 순수 계약145개25.70초·graph check·Ruff는 통과했고 제품 전체 수용·CI는 미완/운영 변경0이다.

## 2026-10-27 — typed reset scope 권한을3열로 제한하고 통합17개 수집

제품 PG 전 발견한 CommandOwner scope 읽기 누락을 SELECT(key/epoch/owner)
세 열만 추가해 고쳤다. lease/UPDATE/runtime 직접 권한과 frozen430은 그대로다.
replay는 실제 apply 진입 추가0과 row/receipt 불변으로 표현하고 SQL문장 계측으로
과장하지 않는다. [범위](reports/2026-10-27-bound-snapshot-stale-replan.md#실행-전-발견한-scope-열-권한과-관측-범위-정정)를
반영해 순수142개14.45초·통합수집17개10.38초가 통과했다. source 두리뷰/소유PG/
최종CI·최신main합성은 남아 있고 운영·profile 활성화0/전체9개미완을 유지한다.

## 2026-10-27 — typed bound reset 통합 source16개와 순수142개

양 provider atomic stale MAX3·migration 더 긴 timeout cap 순수142개가14.08초에
통과했고, [통합 source](reports/2026-10-27-bound-snapshot-stale-replan.md#제품-통합-실행-전-checkpoint)16개를
10.54초에 수집했다. 실제 canonical 두asset/원bytes·seal·replay, holder/foreign
epoch·취소·lease, 별도 작성 ACL/startup을 포함한다. 새 제품 PG0이며 최종 두리뷰·
single-owned 실행·CI는 남아 있다. 실제caller 이전 freshquota를 보존하고 운영/
profile 활성화는 하지 않는다. 기존 실패·상한·전체9개 미완은 유지한다.

## 2026-10-27 — 새 typed reset의 순수 경계138개 통과

현재executor READY reset의 migration owner/ACL·client 원 plan/CAS·ACK 불명과
Airport/Rest의 계획오류/atomic rollback 분리 회귀138개가16.80초에 통과했다.
잘못된 ledger 경로의 초기 수집0 로그도 보존했다. [통합 후속](reports/2026-10-27-bound-snapshot-stale-replan.md#첫-제품-순수-회귀)의
actual PG/현재·옛 owner/cancel/live apply·실제 수집/replay 수용은 아직 남았다.
새 제품 PG/운영 변경0, 전체 CWRITE9개 미완·profile OFF를 유지한다.

## 2026-10-27 — 실제 stale→rollback→live READY reset 거부 재현과 첫 제품 경계

정확ea2fbcc5 owned PG1개가25.52초에 통과했다. 정확40001→aborted TX→
유효READY/원 artifact 보존→기존 typed55P03을 관찰했고 두 선행실패·정리를 보존한다.
[제품 후속](reports/2026-10-27-bound-snapshot-stale-replan.md#실제-재현-수용과-첫-제품-구현)은
433의 현재executor typed reset과 원 apply plan을 받는 client/두 실제catch 결선이다.
계획오류/ACK불명/외부binding은 기존안전경계를 유지하며 새 제품 PG·두리뷰·CI는
아직 미완이다. profilesOFF/MAX3·상한·전체9개미완/운영변경0을 유지한다.

## 2026-10-27 — bound 재현의 strict Geo 입력 연결만 정정

두 번째 owned 시도는 setup432 뒤 observation 준비에서1FAIL/45.29초였다.
reader의 frozenset과 Stats set 연결을 놓친 시험 오류로, 아직 실제 stale/reset 미관찰이다.
원 log/XML/result·정확 정리를 보존하고 기존 donor의 실제 builtinset 연결만 복원했다.
실제 준비 source의 strict encode/decode 왕복은 순수0.0182초에 통과했다.
[기록](reports/2026-10-27-bound-snapshot-stale-replan.md#두-번째-시도의-strict-입력-실패와-순수-준비-확인)처럼
두 리뷰 뒤 격리 재현1회가 남았다. 제품·validator·상한·운영 변경0, 전체9개 미완이다.

## 2026-10-27 — bound snapshot 첫 재현은 baseline setup timeout으로 미도달

정확 d13312a9의 최초 owned 시험은 baseline400 적용 중40초 marker가 만료되어
1ERROR/41.53초였고, 제품 지점은 아직 미관찰이다. 원 log/XML/result와
정확 CID·volume1·label0 cleanup PASS를 보존했다. [기록](reports/2026-10-27-bound-snapshot-stale-replan.md#최초-owned-재현-시도의-setup-실패)처럼
기존 donor module50초만 맞추고 나머지 실행/SQL/자원 상한은 유지한다.
제품 변경·운영 호출0, 두 리뷰 후 격리 재시도1회가 남아 있다.

## 2026-10-27 — bound snapshot stale 뒤 live lease 재계획 경계 조사

Airport 실제 atomic apply의 정확 stale→전체 rollback→기존 typed reset55P03을
관찰할 [재현 source와 작은 설계](reports/2026-10-27-bound-snapshot-stale-replan.md)를
작성했다. 아직 실제 PG/운영 호출0이며 제품 수정 전이다. source 두 리뷰 뒤 격리 PG로
재현하고, 동일 executor의 exact binding만 정리하는 typed 경계를 검토한다.
MAX3·저장 artifact·취소/fence·후처리/seal·상한/OFF와 T-CWRITE9개 미완을 유지한다.

## 2026-10-27 — Common 최신 제품 공식 pair 배포·공개 UI13 수용

검증 Map `0d60cd0b`/PinVi `9ebb588a`를 공식 Manager pair로1회 배포했다.
새 committed transaction·실제6image·보호5·DBidentity/schema·기존 c6c45행을 검산했고,
정확한 이번 smoke 이력1개만 추가됐음을 확인했다. 원 RUNNING51개 복구 뒤 전체67상태가
baseline과 같으며 자기 supervisor/process 정리를 끝냈다. Weather·Transport 이미지 변경은0이다.

공개 HTTPS UI는 최초56.39초 전체FAIL(Map7PASS/PinVi3뒤adminTimeout)을 보존한다.
제품/예산 변경 없이 관측 필드만 추가한 두 번째 실행은49.27초에 Map7+PinVi6을 통과했다.
최초 원인은 불명이며 제품 수정·재발 방지·성능 개선으로 확대하지 않는다.
상위 T-CWRITE-01–09/일반 coordinator·전 writer 전환·운영 CPU/RSS 저감은 여전히 미완이다.
[실제 배포·복원·두 UI 결과](reports/2026-10-27-common-aa232-pair-deploy-public-ui.md).

## 2026-10-27 — 동시 쓰기 제한 시험 두 PR의 최종 CI·정상 병합

부모 #1421의 정확 head `e23c277d`와 후속 #1422의 `a32674a1`은 각각 CI10개를
통과했고, 검증 tree 그대로 main `0d60cd0b`·`c62a9868`로 순서대로 정상 병합됐다.
후속의 양 PostGIS 전체 integration은 glibc1936 PASS/23 skip·alpine1930 PASS/29 skip이며,
전체 skip 사유에 새 shared Feature/부모 worker pair 시험은 없다. quiet 로그의 개별
성공 node 출력을 가정하지 않고 정확 수집·전체 실행·skip 사유를 함께 확인했다.

원 owned PG의 부모2PASS27.88초·후속2PASS24.80초와 정확 정리·모든 선행 실패는 보존한다.
이번 정산은 문서뿐이다. 일반 coordinator·전 writer 전환·운영 활성화와 CPU/RSS 개선,
상위 T-CWRITE-01–09는 미완이며 공식 배포·공개 UI 수용은 아직 별도다.
[부모 근거](reports/2026-10-27-provider-snapshot-os-worker-pair.md#최종-합성본의-ci정상-병합-수용),
[후속 근거](reports/2026-10-27-shared-feature-artifact-replan.md#최종-ci와-정상-main-병합).

## 2026-10-27 — snapshot OS worker pair 최종 CI·정상 병합 수용

PR #1421의 Common 합성 head `e23c277d`는 두 독립 리뷰와 CI10개를 통과했고,
동일 tree의 main `0d60cd0b`로 정상 병합됐다. 양 PostGIS 전체 integration은 glibc1934개·
alpine1928개 PASS이며 기존 skip 사유에 신규 worker pair는 없다. CommonAA 설치와
실제 import/fixture closure를 확인했고 중복 local PG는 실행하지 않았다.

원6307의 제한 owned PG2 PASS·정확 정리와 선행 fixture/SDK/marker/ledger 실패는 보존한다.
이번 정산은 문서뿐이며 상위 T-CWRITE-01–09·운영 CPU/RSS 실측·상위 Common 제품의
공식 배포/공개 UI 수용은 별도다. 후속 #1422의 머지 완료로 확대하지 않는다.
[최종 근거](reports/2026-10-27-provider-snapshot-os-worker-pair.md#최종-합성본의-ci정상-병합-수용).

## 2026-10-27 — 공유 Feature의 동일 artifact 재계획 실제 PG 수용

정확 source `e35f5dc3`은 두 독립 리뷰 뒤 같은 상한의 owned PG2case를24.80초에 통과했다.
양 capture/leader의 실제 participant-scope 대기·정확40001·전체TX aborted·unbound READY
public cancel·동일 bytes 새 attempt/key/manifest·winner/base/lineage·완료 replay source DML0을
확인했다. source2582/import59/SDK53·격리 CommonAA19의 전후 검산, 정확CID/volume1/label0
회수도 PASS다. 첫 관찰bind2FAIL와 순수실패2회는 아래/원장에 보존한다.

생산/운영 변경0이며 최종 CI·병합은 대기한다. 일반 coordinator·전 writer 전환과 운영
CPU/RSS 개선, 상위 T-CWRITE-01–09는 미완이다.
[제한 수용과 원본 증거](reports/2026-10-27-shared-feature-artifact-replan.md#실제-pg-수용).

## 2026-10-27 — 공유 Feature 첫 실제 PG의 xid8 관찰 bind 정정

CommonAA 정상 합성 `f691a8e1`의 첫 owned PG2case는 정확 scope 대기·선택된40001·READY
불변 뒤 관찰용 xid8 bind에 문자열을 넘겨2FAIL(28.02초)이었다. 정수 xid를 그대로
전달하는 시험1줄만 수정한다. 원결과와 정확CID/volume1/전체label0 정리PASS를 보존하며,
aborted 상태 확인·동일 artifact 재계획/완료 replay의 실제PASS는 아직0이다.
두 좁은 리뷰 뒤 같은 상한으로 재시험한다. 생산/운영 변경0·상위 T-CWRITE-01–09 미완이다.
[실패와 정정 원장](reports/2026-10-27-shared-feature-artifact-replan.md#첫-실제-pg-실패와-관찰용-bind-정정).

## 2026-10-27 — 공유 Feature의 동일 artifact 재계획 시험 착수

PR #1421 문서 head `3e962183` 위에 시험 전용 후속을 쌓는다. 정렬 participant-scope
대기→선택된 stale40001→전체 TX rollback→unbound READY public cancel→동일 bundle의
새 attempt/key·현재 manifest 재계획과 양방향 winner/lineage·완료 replay DML0을 검사한다.
순수 회귀21PASS(같은 bytes의 hashseed1/2 복원 포함)·통합2case fixture 미정의0을 확인했다.
초안 순수실패2회의 원인·정정은 원장에 보존한다. 두 독립 리뷰와 부모 최신 main 합성,
owned PG·최종 CI는 아직 대기다.
생산 코드/SQL/API·OFF 설정과 운영은 변경하지 않는다. T-CWRITE-01–09 및 일반
coordinator/운영 CPU·RSS 개선은 미완이다.
[범위와 검증 원장](reports/2026-10-27-shared-feature-artifact-replan.md).

## 2026-10-27 — snapshot OS worker pair의 제한 실제 PG 수용

정확 시험 source `6307ec63`은 두 독립 리뷰와 Airport/Rest 양방향 owned PG2개를
27.88초에 통과했다. spawn2·각 pool1·실 source overlap·정확 topic blocker·두 commit ACK,
후처리의 원 connection/PID/XID·marker NULL 회수·원 receipt·별도seal을 확인했다.
source2580·선택 import56·SDK53 전후 동일과 정확 CID/volume 회수·cleanup도 통과했다.

원 fixture 누락 P1, SDK import 실패(PG0), marker 기대값 오류의 실제2실패는 원장에 보존한다.
CI가 발견한 ledger300자 위반은 task 본문을 원장 link로 단축해 고친다. 시험 source와 생산
코드/SQL/schema·운영 OFF 설정 및 기존 예산은 바꾸지 않으며 최종 CI·머지는 아직 대기다.
T-CWRITE-01–09와 운영 CPU/RSS 개선 수용은 미완료 상태를 유지한다.
[범위와 원장](reports/2026-10-27-provider-snapshot-os-worker-pair.md).

## 2026-10-27 — Codex PR 통합 리뷰의 비잠금 항목(WI-5~11)

최근 1주 Codex PR 46건(#1358~#1419) 통합 리뷰를 하나의 PR로 정리하는 작업 중 잠금 순서와
무관한 항목이다. 브랜치 `feat/map-codex-review-misc`에서 만들어 통합 PR 브랜치에 합친다.

- **WI-5** shadow hook이 순서가 뒤바뀐 bundle의 record key를 recorder에 넘겨 23514로 적재
  transaction 전체를 rollback시켰다. 저장 head가 그 record일 때만 capture한다. 운영은 shadow
  scope 미설정이라 휴면이었다(n150 Dagster env 읽기 확인).
- **WI-6** 관리 파일의 오프라인 업로드 링크가 없는 상세 경로(404)를 가리켰다.
  `/admin/offline-uploads`로 고치고 `_build_links`의 모든 href가 `page.tsx`에 대응하는지 본다.
- **WI-7** inbound 자격 증명 목록 하나로 기동 distinctness와 `/v1/service/*`의 403 판정을 묶었다.
  수동 생성 digest가 feature-request·reconciliation digest와 같아도 통과했고, 그 토큰은 403이
  아니라 401로 떨어졌다. 운영 API env(읽기만)는 설정된 8종 사이 충돌 0건이다.
- **WI-8** K 없는 정상 반환에서 정리만 실패하면 503 대신 연결을 폐기하고 commit된 결과를
  돌려준다. ownership reload는 일반 session을 쓴다.
- **WI-9** 기준선 측정 harness를 필수 CI에서 뺐다. 공용 pg_container에서 DML 비중첩·cold/warm
  hash·개수만 본다. reader snapshot pool 경합 시험의 대기를 5초로 올렸다.
- **WI-10** 지도 cluster·geometry label·clickable marker를 Tab·Enter/Space로 고를 수 있다.
  `audit:dev`의 `|| true`를 뺐다(redocly 1.34.22로 dev 전체 audit 0건).
- **WI-11** SH 설계 문서 3건 superseded, 418·424 정오표, integration-map §3 admin-features 행,
  runtime_privileges docstring(ADR-100), T-CWRITE-04 링크.

검증은 n150의 CI와 같은 네 pytest 세션·lint·frontend·Playwright에서 했다(결과는 PR 본문).

## 2026-10-27 — Codex PR 리뷰 정리: tracking 장부는 L만, 단건 writer는 regime 진입(434)

Codex PR #1358~#1419 리뷰를 정리한 잠금 핵심을 `feat/map-codex-review-core`에 구현했다(PR은
gate 뒤에 연다, 미머지). 434는 432 정본 루틴 20개의 본문 SHA·소유자·시그니처를 고정하고
검토한 바늘만 바꾼다. 하나라도 다르면 아무것도 바꾸지 않고 실패한다.

- WI-1: tracking 장부 쓰기는 L만, 큐레이션 확정(seal·root 완결·권위 finish·SUCCESS 완결 취소
  전이)만 P EX→L. 430 write-prefix guard도 같은 분류로 좁혔다.
- DC-1: 단건·관리 writer(SQL 10개+Python 관리 경로)는 regime 진입 — epoch=0이면 P 없음,
  epoch>0이면 P EX. 계획의 "epoch>0 공유"는 strict guard가 manifest 없는 SH를 거부해 배타로
  바꿨다. 전화 override·curation import와 provider 증거를 먼저 잡는 M05·재활성화는 P EX를
  유지한다(적대 리뷰가 다중 bundle 적재·병합과의 순환을 찾았다).
- WI-2 무장 대기 0→1초 결함, WI-3 418 GRANT 재부여+ACL 오라클, WI-4 lock-order lint의 P·L·leaf
  규칙과 Python helper 분석.

운영 읽기 전용 확인: flag 3종 OFF, shadow scope 미설정, epoch 0, active policy·write attempt 0,
남은 로그 창과 DB 원장에서 LOCK_TIMEOUT 503·55P03 0건 — 결함은 잠재 상태였다.
[ADR-115 §11](architecture/scoped-concurrent-feature-writes.md#11-구현-상태2026-10-27-alembic-434-기준).

다음 한 작업: n150 gate(lint·unit·api·dagster·integration) 통과 → PR 개설과 misc 브랜치 병합 →
CI green → 두 독립 적대 리뷰와 수정. 머지·배포는 weather export 작업 완료 뒤 lead가 한다.

## 2026-10-27 — kor-travel-common 최신(`aa232ad5`) 반영: 브랜치 `chore/common-latest-map`

- Common 핀 `e746e4b8` → `aa232ad5`(#47 병합, 뒤의 #48은 문서만; Python은 #44 daemon 갱신 주기 opt-in뿐 — Map 미사용,
  켜지 않음)·관리자 UI `@kor-travel/ui` dev.7 → dev.9(정규 pack 재현 SHA256 `b738d882…`, dev.6·dev.7 tgz 삭제).
  dev.8 지도 작업면은 opt-in이라 Feature 지도 변화 없음, dev.9 로그인은 hydration 전 비활성. migration·API·OpenAPI
  변화 없음(PinVi 재vendor 불필요). 배포 영향: Map API·Dagster 이미지(common wheel)·admin UI 이미지. 이 작업은 배포하지
  않는다.

## 2026-10-26 — Rest432 제한 단위의 최종 CI·배포·공개 UI 수용

PR #1418의 최종 제품 `65202158`은 CI 10개 모두 성공했고, 같은 tree의 main
`d7fd7d18`로 병합됐다. 같은 상한의 coverage owned PG는 합성215 전체 반영·후처리·별도seal과
byte quota 11건 뒤 12번째53000·전체TX rollback을 통과했다. 같은 source의 새 빌드/실제
API·Next 후보 UI14개도 통과했다. 기존 CI/fixture/UI 실패와 당시 미도달 기록은 아래에 보존한다.

공식 배포는 committed, 실제 schema432/PinVi0102·7healthy다. 배포 후 공개 UI는 Map7개와
PinVi6개 모두 PASS(55.972초)이며 실제 로그인·쿠키·지도/목록/상세·재조회·로그아웃 뒤
보호401·세션잔류없음과 정확 browser/profile 정리를 확인했다. 이는 격리 후보 cancellation14와
별도 시험이다. 기존 RUNNING 37개만 복원하고 STOPPED 14개와 새 profile OFF를 유지했으며
설치 env의 bytes·mode도 보존했다. 새 수집 활성화나 운영 business DML 시험은 하지 않았다.

이번 수용은 Rest 제한 profile의 구현·정확성/복구 시험·최종 CI·공식 설치와 공개 UI 범위다.
상위 **T-CWRITE-01–09는 모두 미완료**이며 운영 부하 CPU/RSS·215 backend CPU/RSS,
실 upstream215 수집·공유 Feature의 양성 동시 쓰기·전 writer 전환/확대·실 OS worker 사망과
물리 wire 단절은 별도다. 작은 두 profile의 backend ticks/RSS 표본은 운영 효과가 아니다.
[최종 증거와 한계](reports/2026-10-26-rest-snapshot-atomic-implementation.md#최종-제품652의-ci병합공식-배포-수용).

## 2026-10-26 — byte quota 최종 CI 실패와 문자열 선검사 비용 보강

`5d6f982b`의 최종 CI는9개 성공·glibc PostGIS1개 실패다. 후자는 byte quota 반복 등록이
전체30초에 걸렸으며 reader3초 실패가 아니다. Alpine과 실제215는 통과했지만 머지하지 않는다.

공통 codec 선검사는 exact 문자열/None/bool의 불필요한 모델 탐색과 ASCII escape·인용문
문자별 Python 순회를 줄인다. UTF8·depth·node·문자열 비용 및 canonical 검증을 유지하며
한도·SQL·quota fixture는 바꾸지 않는다. 새 경계28개를 포함한 관련207개 순수시험은 통과했다.
초안의 escape 메모리 회귀는 두 독립 리뷰로 수정했고, 같은 상한 실제PG·새 최종CI는 아직 대기한다.
운영 CPU/RSS 개선을 주장하지 않는다.
[근거](reports/2026-10-26-rest-snapshot-atomic-implementation.md).

## 2026-10-26 — Rest 중복 검증 제거의 PG·후보 UI 수용

두 독립 리뷰를 거친 `8fa17bf4`가 같은 상한의 coverage 실제 PG 두 건을 통과했다.
합성215개는 원자적 구간19.733초·후처리·별도seal을 확인했고, byte quota는11건 등록 뒤
12번째53000·정확 constraint·전체rollback을 확인했다. reader3초·lock1초·전체30초와
8MiB/16행은 유지했다. 각 pytest case100.369/119.625초는 전체 runner·원자적 구간과 다르다.

동일 source의 새 UI 빌드와 실제 API/Next UI14개도50.038초에 통과했다. 로그인·취소·
재조회·실제WS·로그아웃200 뒤보호401·재연결없음 및 세션 미해제 가능성false를 확인했다.
선택module을 fixture 전에 검증했고 source2576/SDK53/UI351·정확 자원 정리를 확인했다.
서버CPU/RSS·CI와 환경동등·운영432 완료로 확대하지 않으며 최종 CI·머지/배포는 남는다.
원6ceb CI 실패와 COMMIT 결과 불명 경계는 앞선 원장에 보존한다.
[원장](reports/2026-10-26-rest-snapshot-atomic-implementation.md).

## 2026-10-26 — Rest 최종 두 PostGIS 시간초과 보강 중

6ceb의 최종CI는8성공·PostGIS2실패다. 실제215와 byte quota 반복 등록이 전체30초에
걸렸고 원 실패·COMMIT 불명 경계를 보존한다. 전체/SQL/lock 상한을 유지하면서 같은
호출 안의 중복 codec/의미 대조 준비만 줄이는 후속 수정이 관련 순수160개를 통과했다.
두 독립 리뷰·실제PG·최종CI·머지/운영배포는 아직 남는다.
[원장](reports/2026-10-26-rest-snapshot-atomic-implementation.md).

## 2026-10-26 — Rest reader 제품 PG 통과와 로그아웃 이동 경합 보강

개입 코드 없는 `81164788`의 coverage 실제215 시험이 통과했다. reader2.333초·
atomic24.251초, 전체 항목·후처리·seal 및 정확 정리를 확인했다. 두 독립 리뷰와
원장 검산을 마쳤으며 운영 CPU/RSS 개선 실측을 뜻하지 않는다.
[근거](reports/2026-10-26-rest-reader-local-jit.md).

관리자 로그아웃 POST와 늦게 도착한401의 중복 이동은15초 monotonic lease로 조정한다.
실패·만료·비정상 시계에서는 재시도할 수 있고 기존401/키 폐기/다른 탭 알림은 유지한다.
두 독립 리뷰, 관련75개 및 전체 frontend49파일410개가 통과했다. 원 실제 UI의
로그아웃 이동 실패와 세션 해제 미확정 표시는 보존하며 원인이 단독 확정된 것은 아니다.
선행 `d8a08b9e` CI10개는 성공했고 최종 source CI·새 빌드/실제UI·머지/배포는 남는다.

## 2026-10-26 — Rest reader 조회에 한정한 JIT 비활성화 초안

coverage를 켠 실제215 owned 시험에서 기존 reader가3초에 취소됐다. 같은 한도에서
JIT OFF 개입 시험은 reader2.274초·atomic23.841초/전체215·후처리·seal을 통과했다.
단일 개입 결과이며 서버CPU/RSS·JIT 컴파일 시간이나 원인의 확정은 아니다.

제품 초안은 잠금 뒤 reader 조회에만 transaction-local JIT OFF를 적용하고 성공 뒤
원 jit/statement/lock 설정을 복원한다. 오류·취소는 원 예외를 전파하고 caller 전체
rollback으로 설정을 회수한다. 더 짧은 제한과 기존3초/1초·전체30초는 유지한다.
관련18개 단위/Ruff/mypy1은 통과했으며 두 독립 제품 리뷰·제품 실제PG·최종CI는 남는다.
[근거와 범위](reports/2026-10-26-rest-reader-local-jit.md).

## 2026-10-26 — Rest432 최종 CI 실패와 최소 수정

`7fc5bff1`의 최종 CI는 10개 검사 중 8개 성공·2개 실패다. 세 Python 검사는 모두
통과했지만 두 PostGIS 검사에서 같은 세 문제가 발생했다. 실제 asset의 deprecated
`context.run_id` 경고 1개, 실제215 원자적 처리와 byte quota 반복 등록의 전체 30초
시간초과 2개다. 원 실패를 보존하고 CI green·머지·운영432 배포로 처리하지 않는다.

Rest는 기존 정본 helper로 native run ID를 고정해 후속 관측에 전달하도록 수정했다.
직접 호출의 기존 fallback과 OFF 상태의 영속 복구 순서를 유지한다. 두 독립 리뷰와
관련 순수76개는 통과했으며 실제 asset의 수정 후 PG 시험은 별도로 남는다.
중복 codec 검증 제거와 coverage를 켠 실제215·quota 시험을 이어서 검증한다.
CI는 coverage7.17.0·Python3.13.16이며 이전 로컬 시험은 환경이 달라 비용을 동일하게
비교할 수 없다. [원 실패·후속 검증](reports/2026-10-26-rest-snapshot-atomic-implementation.md).

## 2026-10-26 — Rest432 추가 물리 경합·후보 UI 수용과 CI 잔여 정정

`511da0a0`에서 새 물리 경합 3개와 양 profile 계측 2개, fresh build 기반 후보 UI
14개 판정이 통과했다. 원 실패·cleanup 및 계측 범위는 보존하며 운영432 배포 완료를
뜻하지 않는다. 운영431과 별개로 최종 CI·머지/배포 수용은 계속 대기한다.

세 Python CI lane은 같은 static lint 1FAIL(각 4425PASS/7SKIP)을 보였다. 새 seal-race의
비실행 listener marker를 실제 procedure 호출로 오인한 경계여서 marker의 `CALL `만
제거했다. 실제 SQL의 9인자·핵심 단언·검사기·allowlist는 그대로이며 수정 후 최종 CI는
아직 대기한다. [수용 범위](reports/2026-10-26-rest-snapshot-atomic-implementation.md).

## 2026-10-26 — Rest432 설계 누락 경합·계측 시험 보강

실제215·quota/GC5·복구3·두writer2 PASS와 별도로 설계 S5를 대조해 동일member등록,
이전read/다른worker seal, 적용중GC의 새물리node3개와 양profile 자원계측을 추가했다.
두독립리뷰의 JSON부분공개·정리회수 오류를 수정했고 기존검증/제품가드/한도는 보존했다.
아직 이추가시험의 실제PG/계측 수용전이며 최종CI/UI·머지/배포도 미완이다.
[범위와 실측](reports/2026-10-26-rest-snapshot-atomic-implementation.md).

## 2026-10-26 — Rest432 quota/GC·복구 재검증 통과

`b18470d5`의 새 quota/GC5개와 별도 복구3개가 모두PASS다. 정확 constraint·초과TXrollback·
실행중보존/종결후quota반환, ownbackend종료/18표rollback/pool1재사용·lateGeo거부·같은
Dagsterrun SDK0재개를 확인했다. 원FAIL은 보존하며 실제 OSworker종료/물리wire유실이나
S5전체pair 수용으로 확대하지 않는다. source/SDK·정확자원정리 확인, 최종CI/UI·머지/배포는
미완이며 OFF는 유지한다. [원장](reports/2026-10-26-rest-snapshot-atomic-implementation.md).

## 2026-10-26 — Rest432 실제215·두 writer 검증

`7651cc39`의 owned215 전체 후검사·후처리·별도seal이1PASS(70.59초), 별도 Airport/Rest
물리 두writer의 실제 blocker/양쪽commit·receipt 검증이2PASS다. source/SDK 및 정확 자원
정리도 확인했다. SQL CPU 동시 실행·운영 처리량/서버RSS 측정으로 확대하지 않는다.
quota/GC4FAIL1PASS와 recovery1PASS2FAIL의 fixture 오류는 원 실패를 보존하고 최소 수정 후
재검증한다. 최종 CI·후보UI·머지/배포는 미완이며 runtime 기본OFF를 유지한다.
[실측과 범위](reports/2026-10-26-rest-snapshot-atomic-implementation.md).

## 2026-10-26 — 431 reader 배포·공개 UI·원 일정 복원 완료

1415의 CI/후보 UI를 거친 main과 문서까지 고정해 Map `df877690`·PinVi `9ebb588a`를
공식 Manager `0889d3b4`로 배포했다. 1872.74초/committed, 실제 head431/Pin0102·7healthy다.
공개 UI 한 번50.277초의 Map7/PinVi6 모두PASS·각login/logout1·보호401·정확browser/profile
정리와 새session잔류없음을 확인했다. 기존37 RUNNING만복원하고 새활성화0·PinViWeatherOFF,
복원 뒤 fresh431/7healthy도 확인했다. 예전3FAIL/미확인session 경계는 지우지 않았다.
Map 백업복원은 verified이나 catalog권한차이 비차단경고를 별도보존한다.
다음 #1418의432실제원자성/215전체/물리2writer·CI/live는 아직미완이다.
[진행 원장](reports/2026-10-26-rest-snapshot-atomic-implementation.md).

## 2026-10-26 — Rest432 선택 A 구현 첫 checkpoint

431 main `df877690` 위에서 저장·원 결과·필수 후처리를 한 RC connection/TX로 묶는
내부 coordinator와 Airport 연결을 구현했다. 기존 공개 own-TX 서명은 유지하고 seal은
별도 정본 경로다. 기존 단위34PASS/Ruff/strict mypy5source 통과이며 실제 PG 수용은 아니다.
Rest SQL·HTTP·관측/runner와 실제 두 writer 시험을 담당별 병행 중이다. runtime 기본OFF,
전체통합·적대2리뷰·실제PG/CI/live·운영은 미완이다.
[구현 원장](reports/2026-10-26-rest-snapshot-atomic-implementation.md).

## 2026-10-26 · Rest431 최종 CI와 main 반영 정산

- PR #1415의 정확 source e1b203bb는 5 workflow/10 check를 모두 통과했다. CI의 실제
  merge checkout과 source의 tree가 같았고, 일반 merge adc0a8d7의 tree도 같았다.
  최종 CI 원장 4bf0fcc1와 merge 원장 e8a5d2d0으로 확인하며 원65 CI6FAIL은 아래에 보존한다.
- 최종 후보 원14PASS47.526초와 제품의 두 독립 리뷰·215 reader·공식 golden·직접 SQL 음성의
  각 source 범위를 유지한다. 첫 후보 a1f39 FAIL/철회 미확정 True는 원인 미확정 그대로이며,
  운영 공개 원3FAIL과도 별개다. 새 성공으로 어느 과거 실패도 철회하지 않는다.
- Rest431은 main에 반영됐지만 운영은 기존 Map430/PinVi0102다. 이 문서 결합은 제품·배포·
  수집 활성화를 바꾸지 않는다. 후속432의 단일 current-export window·unchanged SH/retire0,
  선택A 한TX와 공유 topic의 물리 두writer/직렬화 실측은 열린 과제로 유지한다.
- 아래 이전 체크포인트와 실제 main의 journal/resume 전체 원문을 함께 보존한다.

## 2026-10-26 · Rest431 최종 제품과 격리 후보 추가 인수

- e1b203bb의 supplied_fields 집합 순서만 정규화하는 제품4줄을 W/T가 독립 검토했다.
  T의 seed41 회귀1PASS2.25초에서 동일 입력 수용·실제 name 변조 거부를 확인했다.
  원65 CI6FAIL·seed41 수정 전 실패와 기존3fa reader/golden 실측은 그대로 보존한다.
- 별도 e1b r5 reader는 XML1PASS52.627초/215 whole EOF·적격/257 whole 거부다.
  215 client wall6.309399초·CPU2.168916초·JSON4,133,119B는 codec/두 reader/평가를 포함하며
  backend CPU/RSS·실제 upstream EOF 수용으로 확대하지 않는다.
- 운영 공개 원3FAIL과 **다른 격리 후보 첫 실행 a1f39의 1FAIL**을 구분한다. 첫 후보는
  logout200 뒤 Error/보호401 미관측·possible_unrevoked=True를 영구 보존한다.
  새 진단 r4의 원14PASS47.526초·보호401/5초 WS·DBattempt1·정확 정리(fb2c115c/e5562b78)는
  그 원 Error 원인 확정이나 과거 미확정 철회가 아니다.
- 정확 e1b 전체 CI 최종 수용·1415 main 반영은 작성 시점 미완이다. 1417은 그 뒤 문서만
  재결합한다. 새 제품/PG/운영/활성화 변경 없이 [원문·범위](reports/2026-10-25-rest-area-evidence-reader.md)를 정산한다.

## 2026-10-26 · Map/PinVi 배포·공개 읽기·일정 복원 정산

- Map #1414·#1411의5f3506a와 PinVi #602의8f1b998f를 공식2단계로 배포했다. 첫418 commit 뒤
  정식1키 CAS·최종 rotate/rebuild를 마쳤고 Map430·PinVi0102·7 healthy를 새 readback했다.
- 새 Map·PinVi 백업과 공식 격리 복원 리허설은 verified였다. Map의 비차단
  REHEARSAL_CATALOG_DRIFT 경고는 보존하며 catalog 소유권·ACL 전체 일치를 주장하지 않는다.
- Map29f1 CI5 workflow/10 check·격리 Map14·별도 PinVi 후보6 인수와 구분하여,
  최종 공개 TLS 읽기 R7의 Map7+PinVi6을 통과했다. 성공 실행의 양쪽 로그인·로그아웃은 각1회,
  보호401·실제 목록/상세·지도·같은 source lineage와 정확 브라우저 정리를 확인했다.
- 원 공개3 FAIL과 R4의 테스트 세션 철회 미확정은 영구 보존한다. R7의 새 두 세션 정리 성공은
  그 원 실패를 덮지 않는다. Map의 live immutable 정적 응답 RAM 재사용 예외와 실제 네트워크
  계수는 [읽기 인수 보고서](reports/2026-10-25-pinvi-admin-feature-read-scope.md)에 구분했다.
- 원 instigator47/RUNNING38에서 최종51/RUNNING37·STOPPED14를 확인했다. 새 항목은 모두OFF,
  퇴역한 highway incidents ten-minute schedule은 재생성하지 않았다. 읽기 자격 분리·WeatherOFF도 유지했다.
- 현재 pair의 배포·공개 읽기/auth·원 일정 복원만 종결한다. 물리 두writer·전체수집 최적화·
  Rest 후속 영속 연결·전체1commit·W/T 운영 활성화는 별도 미완이다.
  [후보·CI 범위](reports/2026-10-25-snapshot-recovery-final-candidate-ui.md).

## 2026-10-26 — Rest432 단일 export 영속 재관측 설계 초안

431최종65e source를 보존하고 별도WT에서 spec/task 두 문서만 준비했다. 단일current-export-window
strictEOF≤256·DBmembership/Geo/policy/non-scalar 동일의 unchanged SH/retire0로 한정하며
latestbatch·absence-retire·EXbootstrap 권위는 없다. 430재사용 여섯경계와 apply/result TX 대
후처리TX gap·quota미정·SDK0복구·물리두writer 과제를 명시했다. 제품/PG/HTTP/Chrome/운영0,
1415머지 전 문서만 선행머지하지 않는다.
[설계·열린 결정](reports/2026-10-26-rest-snapshot-registration-spec.md) ·
[작업·실제시험](reports/2026-10-26-rest-snapshot-registration-tasks.md).

## 2026-10-26 — Rest431 CI의 unordered presence 비교 결함 수정

65e Python3.13CI6FAIL/4355PASS/7SKIP 원본을 보존했다. hashseed41에서 typedfrozenset은같지만
JSON배열순서만deepcopy로뒤집히는같은6FAIL을재현했다. 공유native 의미비교의 supplied_fields만
정렬하고 다른list/raw/hash/codec/SQL/권한0변경을유지한다. 새seed41동일입력양성+실name변조음성
회귀 수정전1FAIL→기존Rest/native81PASS·Airport/Rest/codec307PASS11.46초/Ruff/mypy통과다.
제품delta2리뷰·정확새CI/최종APIcandidateUI미완, 기존215/직접SQL/golden은별도carry범위다.
추가PG/Chrome/운영0. [원인·범위](reports/2026-10-25-rest-area-evidence-reader.md).

## 2026-10-26 — Rest431 관리 직접SQL 음성 실제 수용

source07867의 새 owned1개가15.448초 PASS/skip0이다. 정본EX guard 아래 RW savepoint에서
policy subset·후보 중복·검증hash·Geo/base·큰datum5분기의 전체empty/EOFFalse와 정확reason,
매rollback 원JSON 전체동일을 확인했다. 별도PK23505/정확constraint·PythonRR전후양성도 통과했다.
이 경로를 PythonRR 음성이나51모든datum/4MiB합계 부정 전수검증으로 표현하지 않는다.
raw8/Git2543SDK53/import17·head431 및 새읽기 exactCID/UUID/global0/volume1부재로 PG0이다.
제품/골든3fa/59ada 불변·기존215별도PASS, 독립사실검산/최종CI/431candidateUI와 운영EOF·
durable/collector·활성화는 별도 남는다. 운영/Chrome0.
[실제 경계·원장](reports/2026-10-25-rest-area-evidence-reader.md).

## 2026-10-26 — Rest431 실제215 fit와 최종 공식 golden

A1/A2 원timeout을 보존하고 A3 source3fa59cc의 owned lab1개가 통과했다. 실제215는
complete/EOF/item215/assessment 적격, 실제257은 empty/EOFFalse 전체거부다.215합산client
wall6.480초/CPU2.209초는codec+두read+decode/assessment이며 원각3초/lock1초를 유지했다.
같은64 진단은public.515초/CPU.51초, 최종fresh300→431공식oracle1은38.387초PASS였다.
실제dump59ada12d를golden으로복사하고 함수3+ACL3/receiptCHECK1외0변경whole역대조했다.
각phase정확정리PG0·Git2542SDK53/import15·15·9확인. sourceW/T delta수용과원FAIL을분리하며
전체lint373PASS/기존6SKIP35.12초로 원golden2FAIL을 닫았다. 최종golden/docs리뷰·정확CI·
운영EOF/collector/등록활성화는미완이다. 운영/Chrome0.
[실측·한계](reports/2026-10-25-rest-area-evidence-reader.md).

## 2026-10-26 — Rest431 원64 비용 계량과 A1 source

원 lab은1/15 complete 뒤64 원3초 timeout으로 실패해215/257 미도달이며 별도 보존했다.
catalog/startup/ORM2와 공식 oracle1은 통과했다.64 진단은 private inventory2.537초/CPU2.53초,
public57014 3.007초/CPU3.00초, 두 bulk EXPLAIN2.594/18.579ms로 관측했다. RSS는 지점값이다.
A1은 inventory의 refs/seen만 typed3배열+최종 firstordinal JSON으로 바꾸고 원13블록의
검사·과금·NULL·첫 참조 순서를 whole 역대조했다. 관련242PASS10.07초, 변경 후 PG/개선율은
미검증이다. WSL CPU2/1536MiB·전체150/parent160/cleanup15 유지, 독립 적대2인 머지 전
검토와 동일64/215 재계량·최종 실제 golden이 남았다. 등록/collector/운영0.
[실측·한계](reports/2026-10-25-rest-area-evidence-reader.md).

## 2026-10-26 — Rest431 통합 source와 실제 lab 준비

merged main5f3506a 위 설계1412·codec1413·명시 reader/preparation 및 direct assessment P2를
합성했다. 기존 더티4파일 원본은 별도 WT에 보존했고 관련 순수242PASS9.94초를 확인했다.
T FULL의 P2 HOLD는 Root/T closure와 구분해 기록하며 최신 합성의 두 source 리뷰·
실제215 fit/권한/공식431 golden·시간/메모리 측정은 미완이다. PG/등록/collector/운영0.
[현재 범위와 계량 계획](reports/2026-10-25-rest-area-evidence-reader.md).

## 2026-10-25 — 430 복구 후보 실제 UI와 CI 비교 기준 정정

## 2026-10-25 — Rest431 reader 미호출 source

새 migration/SD3·decoder 및 최소 typed ACL/startup signature를 준비했다.
정적144/52 PASS, 기존427/430·golden 불변. SQL 두 리뷰/실제 lab·215 fit·준비/평가/수집 연결은 미완이다.

명시 Rest Geo domain/정확 입력형과 순수106PASS를 확인했다. SQL·reader·215 fit·운영은 미완이다. [source 범위](reports/2026-10-25-rest-area-evidence-reader.md).

## 2026-10-25 — 휴게소431 명시 profile 설계·계량 경계

synthetic215의 기존 codec36행/typed47행 거부와 후보 wire733,671B를 구분했다.
PG reader 비용·운영 fit는 미측정이며 Airport 상한/제품/SQL/운영 변경0이다.
Rest 전용 유한 profile과 RR chunk 비교·주간 GC/quota·작은 구현 단위는
[후속안](reports/2026-10-25-rest-area-snapshot-profile.md)에 기록했다.
다음은 설계 두 리뷰 뒤 owned PG 비용 lab 구현이며 동시 worker 수용은 미완이다.

## 2026-10-25 — 430 복구 후보 실제 UI와 CI 비교 기준 정정

정본215 tuple의 Geo 유무 lossless roundtrip과 전행 byte/node/token 거부를 구현했다.
Airport 기존 wrapper/상한을 보존하며 codec·관측·후처리 순수231 PASS/skip0,
Ruff/mypy/import 검사를 확인했다. SQL/등록/collector/운영 변경0이고 두 리뷰·CI/PG는 미완이다.
[범위·실측](reports/2026-10-25-rest-area-snapshot-artifact.md). 다음은 독립 source 검토와 J reader lab 결합이다.

## 2026-10-25 — 휴게소431 명시 profile 설계·계량 경계

synthetic215의 기존 codec36행/typed47행 거부와 후보 wire733,671B를 구분했다.
PG reader 비용·운영 fit는 미측정이며 Airport 상한/제품/SQL/운영 변경0이다.
Rest 전용 유한 profile과 RR chunk 비교·주간 GC/quota·작은 구현 단위는
[후속안](reports/2026-10-25-rest-area-snapshot-profile.md)에 기록했다.
다음은 설계 두 리뷰 뒤 owned PG 비용 lab 구현이며 동시 worker 수용은 미완이다.

## 2026-10-26 · expired reset applying holder의 정본 fixture 회귀

- CI 두 lane의 guard 미설치 원1 FAIL을 보존하고 해당 한 case만 기존 strict_engines로
  준비했다. 고정 c265f90c의 owned PG430 한 case가15.044초에 통과했으며 원 단언·상한·
  제품은 유지했다. source2523/SDK53·실제 import37과 정확 정리를 확인했다.
  실행기 donor 요약3/34는 원보존 후 XML1/import37 별도 원장으로 정산했다.
  전체 최종 CI·배포는 별도다. [범위](reports/2026-10-26-expired-plan-reset-guard-fixture.md).

## 2026-10-25 · 전용 읽기 동결 소비 계약 정렬

- 원3Python CI 각3FAIL/3826PASS를 보존하고 새 GET2의 baseline/동결 pending 대상 hash를
  정렬했다. 원 receipt pending·과거 후보 증거·제품/스펙은 유지하며 계약18 PASS다.
  [범위](reports/2026-10-25-pinvi-admin-feature-read-scope.md).

## 2026-10-25 · Feature read/create 중복 자격 정정

- 8555 독립 리뷰의 digest 중복 P2와 수정 전6 FAIL/1 PASS를 보존하고 정본 수동 생성
  자격 검사에 read digest 비교1개를 추가했다. 기존 런타임 검사도 공유하며 관련227 PASS다.
  OpenAPI·기존 admin body는 유지한다. 새 두 리뷰·CI·운영은 미완이다.
  [원 실패와 범위](reports/2026-10-25-pinvi-admin-feature-read-scope.md).

## 2026-10-25 · PinVi admin Feature 전용 읽기

- 별도 digest/scope로 두 service GET에 기존 admin 목록·단건 함수와 DTO를 공유한다.
  기존 BFF/write 권한은 유지하며 운영 provision·배포는 미완이다.
  [계약·검증 범위](reports/2026-10-25-pinvi-admin-feature-read-scope.md).

## 2026-10-25 — 430 복구 후보 실제 UI와 CI 비교 기준 정정

## 2026-10-25 — 430 전체 PG gate 첫 원인 수정 준비

7f40 glibc118FAIL/30ERROR 원문 보존. unchanged foreign winner의 불필요 INSERT와
정확 관리자 cleanup/RC·bounded/reset fixture를 수정 준비했다.25unit PASS/63collect,
새SQL 두 리뷰·실제 paired/전체 PG 재수용은 미완이며 운영 배포는 보류다.

최종1093 API/schema430·동등351입력의7839 production UI로 실제 로그인/취소·replay/DB1attempt/WS17frame/logout 14판정 PASS와 소유 자원 정리를 확인했다. 1093 CI의 과거429 역비교1FAIL을 고정 fixture로 바로잡고 전체 unit4180 PASS/6SKIP을 확인했다. 제품·SQL·권한 변경0, 원 실패 보존이다. 최종 CI·운영 배포·실제 두 dataset 동시 쓰기와 Common 후속은 미완이다. [실제 증거와 범위](reports/2026-10-25-snapshot-recovery-final-candidate-ui.md).

## 2026-10-25 — 공항 snapshot 원자적 후처리 구현 중

원 발견사항·sync cursor·stale 정리를 한 fenced RC transaction과 receipt로 연결하고, 종결된 임시 입력의 7일/최대16개 정리를 추가했다. 합성430의 실제 설치/startup/ORM/후처리 rollback·replay/null 경계15 PASS와 정리를 확인했다. 분리 시험의 GC16·세대/커서3·물리 DB 연결 사망/pool1 복구1·scheduled caller2와 공식oracle 생성을 확인했다. 최종덤프·두 리뷰·CI·복구 live UI·운영은 미완이다. [범위와 검증](reports/2026-10-25-airport-snapshot-durable-postprocess.md).

## 2026-10-25 · cancellation 원 backend cleanup 후보

- 원 backend 종료 요청1회/advisory0과 SQLAlchemy54/55 순수49·dc70 actual5 PASS를 확인했다. 7839 실제 후보 API·Next·브라우저는 화면취소/replay/DB/WS/logout14판정 PASS·정확 정리했다. 원 CI·build/live FAIL은 보존하며 exact CI/운영은 별도다. [근거](reports/2026-10-25-pipeline-cancellation-disconnect-cleanup.md).

## 2026-10-25 API task 취소·pool 경계 시험 소스

실제 K 보유→P 대기 중 task 취소와 pool1 새 요청/replay를 독립 시험으로 준비한다.
제품/SQL 변경·실제 PG0이며 [범위](reports/2026-10-25-pipeline-cancellation-task-pool.md)의
소스 두 리뷰와 고정 실행기 승인 전 실행하지 않는다.

## 2026-10-25 비활성 strict SH guard429 owned 검증

- 46666 CI 원결과를 보존하고 검토된428 cac89의 ORM metadata/반사식 수정과 원 fresh300 검사1 PASS를 상속한다. 429 SQL·공식dump·role trace는 유지하며 새 합성 CI는 별도다.
- ac441 CI의 마지막 role 추출 실패를 보존하고 실제 receipt/마지막 SET ROLE tuple 배선을 정렬했다. 양28/26 execute trace는 같고 lint 전체+전용 unit381 PASS/기존6 SKIP이다. 새 CI는 미완이다.
- 별도 source의 실제30/새11과 공식oracle1 PASS·정리를 확인했다. 원25 PASS/5 FAIL은 보존하며 단일41 실행으로 세지 않는다.
- 검토된 root428c98·최신 main/공항427 부모와 실제429 dump를 상속한다. 제품 SQL·공유 fixture는 유지한다. 최종 두 검토/정확 CI·성능·취소/pool·전체 closure·RC/복구/SH 운영은 미완이다. [범위·근거](reports/2026-10-25-strict-sh-data-guard-foundation.md).

## 2026-10-25 — 427 metadata 수정의 428 상속

세 인덱스의 ORM 선언을 실제 PG 반사 표현식에 맞춘 부모를 상속했다. fresh300 원 metadata 검사 1 PASS/17.172초를 확인했으며, 원 실패는 보존한다. 428의 SQL·oracle은 그대로이고 합성 CI·취소 복구·실제 동시 수집은 미완이다.

### 2026-10-25 공항 인덱스 PG 반사 표현식 보완

- 4bd 실제 autogen 1 FAIL/정확 정리를 보존하고 metadata CASE를 PG canonical 반사와 맞췄다. 기존 comparator 순수 회귀3 FAIL→equal·migration 포함8 PASS, 새 실제 검사는 미실행이다. [보고서](reports/2026-10-25-transport-airport-evidence-reader.md).

### 2026-10-25 공항 reader ORM 인덱스 metadata 보완

- 70cb 양 PG CI의 autogen 단일 실패/원 로그를 보존하고 canonical metadata에 기존 인덱스3만 등록했다. 생성 SQL 전체 대조와 migration 회귀8 PASS, 실제 autogen/새 exact CI는 미실행이다. [보고서](reports/2026-10-25-transport-airport-evidence-reader.md).

## 2026-10-25 — capture 권한 인벤토리 CI 정정

c98 CI의 signature literal 검사 실패1개를 보존하고, 존재 검사를 pg_catalog 이름 조회·GRANT를 카탈로그 서명 치환으로 정렬한다. 역할/SQL/oracle은 유지하며 새 정확 CI는 미완이다. [근거](reports/2026-10-25-bounded-curation-capture.md).

## 2026-10-25 — 제한된 현재집합 capture(428, 구현 중)

실제 PG16.14에서 통합37 PASS/15.798초, fresh bootstrap 공식 oracle1 PASS/22.897초를 확인했다. 덤프를 갱신했으며 기존 실패와 시험 수정 기록을 보존한다. 검토된 최신 공항427·main을 상속했으며 최종 CI, SH/RC/복구 연결과 운영 배포는 미완이다. [범위·예산·검증](reports/2026-10-25-bounded-curation-capture.md).

### 2026-10-25 공항427 준비 경계 소스

정본 converter/loader 기반 공항1→15·R1/R2/Geo 시험1개와 비활성 준비 함수를 추가했다.
순수12 PASS 뒤 첫 실제1FAIL을 보존했다. N1 단언 후 EX plan을 SH entry로 호출한
시험1곳을 EX entry로 정정하고 b3b synthetic15 실제1 PASS·공식oracle1을 확인했다.
R2/R3 비이름 의미 P2 반례2FAIL→순수157 PASS로 보강하고 두 source/binding 리뷰 뒤
c63 재검증1 PASS15.246s·complete15와 정리를 확인했다. 운영15fit·collector·SH·EXPLAIN/
peak·최종CI는 미완이며 현재PG0다.

## 2026-10-25 공항427 key/index 보강

- 논리CASE index3·caller 서버상한·area EXISTS, provenance P2 정정. 순수143 PASS.
- 실제 설치/oracle/EXPLAIN·Geo/native 준비·수집/SH는 미완, 두 source gate 전 PG0.

## 2026-10-25 공항427 SQL/decoder source

- 426 부모 보존, STABLE3함수·51가변열·RR decoder 배선. 순수108 PASS/mypy4.
- 실제 PG/oracle·provider 준비/native 연결·15 fit·collector/SH/운영은 미완.

## 2026-10-25 — 공항 reader Geo 계약(427, 부분)

- 원천 hash32/Geo digest64 혼동을 정정하고 원실패를 보존했다. 순수 Geo28개 경계이며 SD/DB·수집은 미완이다. [범위](reports/2026-10-25-transport-airport-evidence-reader.md).

## 2026-10-25 — 가격 추이 본문 읽기 Low 3건(#1365 리뷰 후속)

- gzip 끝 뒤 bytes(두 번째 member 포함)를 `upstream_contract`로 거부하고, `aiter_raw`에서 나지 않는 `httpx.DecodingError` catch를 지웠다. 503 problem 본문을 읽다 끊기면(timeout·연결 끊김) 상태 코드대로 `upstream_unavailable`이다(200 본문은 기존대로 `upstream_timeout`/`upstream_unavailable`). 테스트 `_as_wire` 주의 문구 추가.

## 2026-10-25 — 현행 기록 크기 경계 재분리

journal의 10월1~12일28절을 [10c](archive/journal-2026-10c.md)로 보존하고 상대 링크만 재기준화했다. 본문 누락 없이 220 KiB 경계를 확보했다.

## 2026-10-25 — 공개 provider patch P-first(426)

실제25·공식 oracle1 PASS와 정리를 확인했다. 원실패를 보존한다. [근거·미완](reports/2026-10-25-provider-patch-protocol-entry.md). CI·운영·실제 SH는 미완이다.

## 2026-10-25 — Provider base UPDATE-first 후보(425, 미수용)

- 실제15·oracle1·EX18·제한 A/B를 정산했다. 원 실패를 보존하며 최종 CI·운영은 미완이다. [범위·한계](reports/2026-10-25-provider-base-update-first.md).

## 2026-10-25 — tracking P→L prefix(424, 부분)

- 기존 SER/capture/kernel/SH OFF를 보존했다. 직접25·정본oracle1·기존 client4와 별도 ASGI1(503→새요청200→재요청200)·fresh triple7을 검증했다. 공유 cutover DB의 통합11 원실패(9 PASS/2 FAIL)는 보존·합산하지 않는다. 정확 CI 양 PostGIS lane의28 FAIL/1 ERROR를 보존·분석 중이며 운영·whole snapshot은 미완이다. [범위·근거](reports/2026-10-25-tracking-protocol-prefix.md).

## 2026-10-25 — Place projection 예산 검사 추출

- Heritage 사전 검사를 core로 이동하고 기존 wrapper·9DTO·본문을 보존했다. 순수 회귀114 PASS이며 DB/수집 연결은 없다. [범위·미완](reports/2026-10-25-place-projection-budget-extraction.md).

## 2026-10-25 — 첫 동시 수집 후보 설계(미구현)

- 공항15·휴게소215를 읽기 전용으로 확인하고 기존 fetch/Geo 차이를 반영한 [구현 순서](reports/2026-10-25-transport-small-native-pair-design.md)를 정리했다. 전체 크기·적격성·실제 두 worker·복구·운영은 미완, T-CWRITE-04/06/07 체크는 유지한다.

## 2026-10-25 — EX context 단일 조회(423)

- 기존 검증·권한을 보존하고 실제9 PASS, 별도 공식 oracle1 PASS/ACL보존, schema423 API startup1 PASS/고정GET3을 확인했다. 초기 감사 실패는 보존한다. 함수A/B6회는 뚜렷한 전체 CPU 개선을 입증하지 못했다. 최종 정확CI·collector/운영은 미완이다. [근거·한계](reports/2026-10-25-exclusive-context-single-select.md).

## 2026-10-25 — scalar batch 내부 실행 단계 분리

- 기존 begin/manifest 검증/항목 적용/finish를 구체 private 함수로 나누고 실행 AST·SQL·공개 계약·전체30초·완료 조기반환을 보존했다. 두 소스 리뷰와 기존 실제 PG20 PASS/23.57초·정확 정리를 확인했다.
- main1395/1397 문서를 통합했다. 초기 CI의 부모 tasks04 길이 실패를 보존하며 새 정확 CI는 별도다. collector/coordinator·운영 변경0. [범위와 증명](reports/2026-10-25-scoped-provider-batch-phases.md).

## 2026-10-25 — 전체 snapshot 동시 쓰기·복구 설계(미구현)

전체 입력·capture·동일 run 복구의 남은 문턱을 [설계](reports/2026-10-25-full-snapshot-coordination-design.md)에 정리했다. 작은 비용과 [schema422 API startup](reports/2026-10-25-schema422-api-startup-observation.md)은 별도 관측했으며, 실제 SH collector·운영 동시 쓰기·후속 전파는 미완이다.

## 2026-10-25 — Heritage bounded evidence reader 입력 계약(부분)

- 422 source 두 리뷰 뒤 SDK/권한/입력/snapshot20 PASS(15.11초)와 별도 새raw부정3 PASS(14.29초), 공식 fresh oracle1 PASS(14.68초)를 확인했다. 초기 실패는 보존하며 단일최종23 실행으로 세지 않는다. 추가 의미부정·메모리/비용·schema API startup/SH 운영은 미완이다. [근거·범위](reports/2026-10-25-heritage-bounded-evidence-reader.md).

## 2026-10-25 — SH 운영 후보 크기 실측

- 국가유산/세계음식점 current head와 active primary place가 각각4,279/9,494로 기존 SH 한도를 넘음을 읽기 전용으로 확인했다. 작은 조회·시험을 운영 전체 동시성으로 세지 않는다. [실측·후속 범위](reports/2026-10-25-sh-operating-scope-measurement.md).
- 문서만 변경하며 정책·상한·운영 활성화0, T-CWRITE-04는 미완이다.

## 2026-10-25 — Geo stamp SQL writer 권한 경계(421)

- 일반 runtime raw stamp 쓰기를 회수하고 EX/SH 전용 SD와 SI 진입 검증·기존 active full-context/정렬 잠금을 유지했다. 실제 SH collector 배선/운영 활성화는0이다.
- 장수 backend 비용 회귀와 실패 원본을 보존하고 UPSERT 한 문장만 계획하는 후보를 검증 중이다. 집중115·lint373/기존6skip·문서4 통과, 최종 비용·정확 CI/UI는 별도 수용이며 [구현·제한](reports/2026-10-25-stamp-writer-boundary.md)에 정산한다.

## 2026-10-25 — 실제 SH 수집 연결의 설계 초안(A4)

- Heritage 이름 변경과 MCST 동일 key 반복 입력의 최소 범위를 나누고 현재 normalizer/Geo stamp·dataset retire0·full capture/후속 receipt를 필수 조건으로 정리했다.
- 실제 두 dataset DML 중첩·worker 복구/Geo pool은 별도 수용이며 구현/정책/운영 변경0, 전체 T 체크는 미완이다. [설계와 필수 반례](reports/2026-10-25-sh-collector-integration-design.md).

## 2026-10-25 — main 419 보존과 EX 적재 연결 420 재검증

- 머지 직전 main에 들어온 PG transport 퇴역419를 보존하고 미머지 EX 적재 연결만420으로 재배치했다. DDL sidecar 본문과 main 비중복33파일·journal/resume 원문 suffix를 보존했다.
- 새 합집합 집중199 PASS/155.27초·lint373 PASS/기존6skip·CI 대상 Ruff/mypy5/import4 통과. 원419 세대의 CI/UI를 새420 결과로 세지 않으며, 새 정확CI·두리뷰·fresh UI는 별도다. [근거와 경계](reports/2026-10-24-exclusive-provider-full-refresh.md#main-419-병합-뒤-420-재검증).

## 2026-10-24 — 제한 primary place의 명시 EX 전체 적재(A3 checkpoint)

- 최종 converter 입력에서 bounded plan을 만드는 opt-in client/EX 경로를 추가했다. 기존 applying EX manifest·비활성 base/Geo와 활성 winner를 같은 TX로 닫고 기본 선택은 OFF다.
- 최종 집중190건(140+중복 없는 converter50)·oracle/metadata2·lint377/기존6skip·mypy5/import4 통과. 실제 SDK/asset tracking은 격리 시험이며 실제 worker/운영 수집은 아니다. 최종 두리뷰·정확CI·fresh UI는 별도다. [범위와 남은 gate](reports/2026-10-24-exclusive-provider-full-refresh.md).

## 2026-10-24 — ADR-114 결정 7 퇴역 1단계(T-STATE-03): 브랜치 `feat/adr114-retire-pg-transport`

- PG transport **유가·돌발** 적재(asset·job·schedule 셋, 큐 runner spec·handler binding·preview fixture)를 지우고 migration
  `419_retire_pg_transport_values`가 그 operation을 끄고 Feature 약 1.4만 건을 `system` 퇴역한다(soft-delete,
  데이터는 남김). 장소(주유소·휴게소·공항)는 PinVi 일반 검색·근처와 C7 공항 job이 기대므로 ②단계로 미뤘다. API 표면 변화
  없음. 배포 영향: Map API·Dagster code location(같은 pair) + migration 419.
- 적대 리뷰 2회 반영(2026-10-24): 409→417 한 트랜잭션 거부(410~416 잠금을 퇴역 내내 쥐지 않게 — 배포는 A head 416 → B 411), 대상
  member 표 둘 `SHARE` 잠금으로 검사·끄기·도중 INSERT 경주 차단(재리뷰: 행 단위는 BEFORE 가드 뒤라 못 막는다)·operation 먼저 끔, timeout 명시, link 역할 무관 seal 검사, 대상 dataset 셋 고정·옛
  provider 잔여 fail closed, 상태 문맥 GUC 정리.
- **다음 한 작업: CI green → 머지 판단 → A: head 416 pair 배포 → B: 세 dataset 갱신 정책 `enabled=false` 필수·schedule 확인·진행 중
  job 0·큐 sensor 정지 → 417 pair 배포 → 전이 수·in-bounds 확인(ADR-114 "①의 운영 runbook"). 그 뒤 ②의 해제 조건(PinVi in-bounds 기본 kind·장소 검색 대체, C7
  안전 대상 이동)을 PinVi·C7 쪽에 건다.**

## 2026-10-24 — 한 sealed attempt의 scalar 원자 batch(A2)

- 같은 dataset의 기존 primary place 여러 개를 한 TX/finish1회로 적용하는 별도 entry를 추가했다. snapshot seal·실제 collector 배선·same-dataset 병렬 수용은 아니다.
- 최종146 PASS(새PG20/unit10+부모116)·lint377(기존6skip)/Ruff/mypy2/import4 통과, 두 코드리뷰·정확CI·실UI는 미완이다. 총1MiB/manifest8192·협력적30s/입력독점소유 계약과 한계는 [A2 보고서](reports/2026-10-24-native-scalar-batch.md)에 있다. 기본OFF/seed0/운영0.

## 2026-10-24 — 국가유산 native 적격성 선행 계약(A1, #1390)

- 안정 composite ID의 본체 이름 presence와 저장 typed projection 재정규화·지원 외 불변 진단을 추가했다. eligible은 DB 적용 승인이 아니며 collector/Geo/whole-TX seal·정책은 바꾸지 않는다.
- 격리된 고정SDK public 모델·Map fetcher service fixture 포함98 PASS, native 예산 후속075 합집합116 PASS(실PG 포함), mypy3/import4/Ruff 통과. 정확CI·독립2리뷰는 진행 중이며 PG/실UI/운영 수용으로 세지 않는다. [범위와 실패](reports/2026-10-24-heritage-native-eligibility.md).
- 기존 EX 진입은 별도 #1389이며 부모 합성 시 양쪽 기록을 보존한다. 기본OFF/seed0/운영0, 내구 artifact/full bundle/실제 collector 배선은 후속이다.

## 2026-10-24 — 제한 scalar의 같은 의미 EX 실행 진입

- SH와 같은 source/head→후보→winner→receipt를 기존 protocol EX·curation 전역 fence 아래 수행하는 별도 내부 entry를 추가했다. legacy loader fallback·collector 배선·정책 활성화는 아니다.
- 실제PG/기존native/artifact16 PASS(28.51초): SH/EX 결과 동등·정확 gate 대기·실패/취소 rollback·55P03 복구·완료 replay0DML·mode 대체 거부. 적대리뷰 P2의 legacy장기hint를 소비해 짧은상한을 유지했다. 최종두리뷰·정확CI·최신UI는 후속이다. [범위와 증거](reports/2026-10-24-scalar-exclusive-semantic-entry.md).
- 선행 #1386·#1387은 각각 두리뷰·정확CI5개·실UI5/18(별도HTTP2) 뒤 main에 머지됐다. 기본OFF/seed0/운영0, 전체수집전환·후속전파는 미완이다.

## 2026-10-24 — 생성 SQL의 protocol-first 진입과 승인 복구(418)

- core/provider/manual/요청승인4개를 첫EX로 보강하고 내부owner2개에 함수EXEC만 추가한다. 승인55P03은 기존503/RetryAfter5로 전달한다.
- 실제PG/ASGI·기존M01/M04·unit/graph/docs 집중51 PASS, 별도 이전mapper500→수정503/동일key복구를 확인했다. [범위·실패·검증](reports/2026-10-24-creation-protocol-entry.md).
- 제품J/W·경계시험root/W 검토PASS. 정확CI·최신418 실UI·전체수집전환/후속전파는 미완이다. 기본OFF/seed0/운영0.

## 2026-10-24 — protocol EX 재진입 비용 개선(417)

- 이미 보유한 EX는 xact 소유를 재확보한 뒤 반복 설정 조회를 생략한다. session/xact·savepoint·NULL/SH 승격·timeout 계약은 유지한다.
- 실제PG7+unit4=11·oracle/metadata4·graph18·lint373 PASS(기존6skip). 합성1000회 wall 중앙값584.55→24.95ms이며 운영 CPU 개선율은 아니다.
- 선행 #1379·#1383은 각각 최신CI/실UI16·18 통과 뒤 main에 머지됐다. #1385는 실UI18+별도HTTP2 PASS/정확CI 대기, #1386은 두리뷰 PASS/CI·수집UI 대기다.
- 이번417의 독립2코드리뷰 PASS. 정확CI·실UI와 생성SQL·전체수집전환·후속전파는 미완이다. 기본OFF/seed0/운영0. [범위·실측](reports/2026-10-24-protocol-ex-reentry.md).

## 2026-10-24 — 큐레이션 import의 protocol-first 진입

- 실제 whole M03 import와 direct manual의 역순40P01을 재현하고 normal-head 첫 advisory 전 protocol EX만 추가했다. h35/다른2caller·DDL·권한은 유지한다.
- 최종PG9+기존curation/merge48·관련unit76·lint377 PASS(기존6skip). 두 리뷰·정확CI는 대기이며 기본OFF/seed0/운영0이다. [범위·실패·증거](reports/2026-10-24-curation-import-protocol-entry.md).
- tasks-rule §8에 따라 가장 오래된09-30 한 절3480B를09h로 원문 보존해 분리했다. 옛DB 전체 replay·전체 writer 활성화는 미완이다.

## 2026-10-24 — field override 진입 보강(416)

- SQL author/revoke·patch/create를 조기EX로 맞추고 manualcreate55P03을 기존503/RetryAfter5로 반환한다.
- 실제 PG/ASGI29+순수5=34·unit110·oracle/metadata2·lint373 PASS(기존6skip). native Python helper·수집배선은 제외다.
- 두 코드리뷰 PASS, 정확CI·실UI는 대기다. 기본OFF·seed0·운영0. [실패·범위·검증](reports/2026-10-24-field-override-protocol-entry.md).

## 2026-10-24 — 파일 레지스트리의 백업 링크 복구

- 실제 통합 UI에서 파일 상세의 백업 링크가 없는 상세 route를 prefetch해404를 냈다. 백업 목록 페이지로 연결하고 중첩·공백 파일 경로의 회귀를 추가했다. DB·DTO·프론트·수집/잠금 변경0이다.
- 수정 전 회귀1 FAIL을 보존했고 수정 뒤 router9 PASS·Ruff·strict mypy1·문서 redaction PASS다. 독립2리뷰·정확 CI·최종 실제 UI는 후속 수용이며 기존16case별 PASS를 전체 성공으로 세지 않는다. [원인·범위](reports/2026-10-24-backup-file-link.md).

## 2026-10-24 — state/lifecycle SQL first-entry 폐포(415)

- admin/reactivate/core/lifecycle author·revoke5개를 함께 protocol-first로 보강하며 원래 서명·본문·owner/ACL을 보존한다. Python 업무·field override·identity·정책 seed/운영 변경0이다.
- 실제 PG36+unit5 총41 PASS(16.63초), valid nested state·M05 non-kept·기존 provider retire·SH 거부/rollback·active-policy 거부·닫힌 ACL을 확인했다. 초기 seed 준비 실패는 별도 보존했다.
- 공식 oracle 기록1skip과 별도 비교/metadata2 PASS·전체 lint373 PASS/기존6skip을 구분했다. 독립2리뷰·정확 CI/UI는 미완이며 전체 동시 쓰기 완료가 아니다. [범위·실패·증거](reports/2026-10-24-state-lifecycle-protocol-entry.md).

## 2026-10-24 — 통합 전체 CI의 시험 격리 보완(#1379)

- b460의 두 실제 PG lane는 같은5건 실패였다. 4건의 새 읽기 세션 fixture 누락과 metrics의 앞선 committed행 미고려를 제품 변경 없이 고쳤다. 0/2 sibling 제어군으로기존실패를 재현하고 old/new snapshot·writer commit 단언을 보존했다.
- test-only c5b635363의 실제 PG/ASGI48 PASS(120.45초), 제품/DDL0diff·Ruff/redaction PASS다. 원본 glibc1425/12skip/5FAIL·alpine1419/18skip/5FAIL 및 수정전 제어군 로그를 보존했다. 새 정확 전체 CI·실제 UI·머지는 미완, 기본OFF/seed0/운영0 유지. [원인·수정·제약](reports/2026-10-24-scoped-concurrent-write-integration.md).

## 2026-10-24 — ADR115 구현 합집합 수용(#1379)

- 10개 검토된 구현 부모를 제품 고정점 `ebb62ccb8`로 합쳤다. 유일한 제품 합성은 승인 native 전체에 승인 phone 첫 gate2줄뿐이며 나머지 제품은 승인 부모 blob과 동일하다. 공통 문서의 양쪽 전체 항목도 보존했다.
- 최종 집중175 PASS·공식 oracle/metadata2 PASS·lint373 PASS/기존skip6·Ruff/strict mypy/import4계약 PASS, 독립 교차 리뷰2 PASS. 실제 SIGKILL 복구(#1378)와 M05 old40P01 재현·414 보강(#1381)을 예외 rollback과 구분했다. task 안내 길이 실패는 원인을 고쳐 재검증하고 원본을 보존했다.
- main 정확 CI·최신 실제 HTTP/UI·머지/운영 수용은 미완이다. 기본 OFF·seed0·운영0, 전체 T/collector·Geo/지역/identity·Weather/Transport 전파 및 취소된 export 운영 활성화 재개 없음. [통합 증거·제약](reports/2026-10-24-scoped-concurrent-write-integration.md).

## 2026-10-24 — M05 중복 후보·판정의 protocol-first 보강(414)

- 실제 기존 M05 CALL과 scoped begin의 Feature/head 역순에서 40P01을 재현했다. 414는 후보 기록·판정 public v2/private inner의 첫 BEGIN에 EX만 추가하고 본문·서명·ACL은 보존한다. 기존 내부 owner EXEC만 정본에 더하며 새 공개 권한·정책 활성화는 없다.
- 수정 후 실제 PG8개·순수4개 총12 passed/14.23초, 전체 lint373 passed·기존 skip6, 공식 실제 oracle 재비교+metadata2 passed다. 초기 관측 PID/진단 시간 실패는 분리 보존했다. [재현·상한·범위](reports/2026-10-24-manual-dedup-protocol-entry.md).
- 기본 OFF/정책 seed0/운영 활성화0이며 컨트롤러를 둔 소규모 정확성 시험이다. 전체 writer 전환·Geo·대량/운영 ARM 성능·Weather/Transport 전파·최종 두 리뷰/정확 CI/UI 수용은 미완이다.

## 2026-10-24 — ADR115 제한 native scalar 비용 실측(#1376)

- schema412의 로컬 amd64·2CPU/1536MiB 격리 환경에서 고정 2dataset·2record를 직렬/병렬2 각각 fresh clone 3회로 측정했다. 중앙값 elapsed는 **273.81→158.42ms**였지만 **PG CPU는 +4.2%**여서 CPU 감소를 입증하지 못했다. 전체 수집·운영 ARM·대량/공유 Feature 성능으로 일반화하지 않는다.
- 별도 정확성 probe에서 두 실제 source DML의 미커밋 중첩 79.23ms를 확인했다. 이 강제 barrier는 성능 6회에서 제외했고, 결과/lineage/완료 receipt hash는 모두 같았다. 자체 container의 정확 생성 ID 정리를 확인했으며 운영·provider 호출은 0건이다.
- 실측 source는 `4c9916d0b90406a0613ca8b41434260b6ec85696`의 `tracked_clean=true`이고, 현재 runner SHA256 `64cd3944e648a2be957aee01aec78a3bb845f8585b80770b740e44122d154fc9`와 같다. 원시 JSON SHA256 `f3f33144390854288657d47209dada2c5c5f6092dd4b7fc1b1dad61d2dbd236f`와 로그는 별도 로컬 감사 보관소에 동일 bytes로 보존했다.
- 두 독립 source 리뷰를 통과했으나 정확 CI·전체 T-CWRITE 수용은 별도다. 최신 부모 대비 제품 소스 변경 0, 기본 OFF·정책 seed0·운영0을 유지한다. 후속 413 수용·전체 SQL writer 전환·일반 수집 배선·API p95·Weather/Transport 전파는 이 측정의 완료 범위가 아니다. [수치·실패·제약](reports/2026-10-24-scoped-native-scalar-measurement.md).

## 2026-10-24 — ADR115 구현과 전체 수용 범위 구분

- #1371~#1377의 커널·reader·제한 winner/native·비용·직접 SQL 보강과 증거를 [수용 현황](reports/2026-10-24-scoped-concurrent-write-acceptance-status.md)에 정리했다. 정확 CI가 진행 중이거나 feature base에서 아직 발행되지 않은 PR은 green/머지 완료로 세지 않는다.
- 제한 병렬2의 elapsed 개선과 PG CPU 약4.2% 증가를 분리했다. 예외 rollback을 실제 worker 사망으로 세지 않으며 SIGKILL 검증은 별도다. 모든 T-CWRITE 전체 수용·운영 활성화·Weather/Transport 전파는 미완, 취소된 export 운영 활성화/Map 연동 검증도 재개하지 않는다.

## 2026-10-24 — ADR115 SQL 직접 진입 413 실제 검증

- 기존 SQL 7개의 첫 protocol EX 진입을 원문 signature·본문 SHA-256, 원래 owner/ACL과 함께 검증했다. 공유→배타 승격 거부·실제 두 세션 차단 PID·옛 전역 fence 선점 방지를 포함한 단위/PG/전체 lint **407 PASS/6 기존 skip**, 공식 head oracle·metadata **2 PASS**다.
- receipt 정적 검사에서 드러난 동적 문자열 문제를 명시 전체 head 목록으로 정리했다. 초기 실패도 기록했다. 두 독립 리뷰·정확 CI 수용 전이며 기본 OFF/seed0/운영0, 전체 writer·Geo·지역 전환과 Weather/Transport 전파는 미완이다. [증거와 범위](reports/2026-10-24-legacy-sql-protocol-entry.md).

## 2026-10-24 — ADR115 기존 SQL 직접 호출의 잠금 순서 보강 착수

- Python fence만으로 커버되지 않는 기존 SQL 7개에 첫 protocol EX 진입을 추가한다. 기존 body/owner/search_path/ACL을 유지하고 scalar OFF·seed0·운영0을 지킨다. 전체 writer 전환이 아니다.
- 실제 전체 bootstrap+기존 fence5 PASS(13.85초), 정적 역할 검사7 PASS/1 기존skip. SQL 직접 CALL/경합·head oracle·독립2리뷰/CI 수용은 진행 중이다. [범위·초기 실패·남은 검증](reports/2026-10-24-legacy-sql-protocol-entry.md).

## 2026-10-24 — ADR115 제한 native scalar 실제 DML 중첩

- 기존 primary 장소의 이름·전화만 다루는 명시 helper를 별도 추가했다. claim artifact 검증→protocol/epoch/manifest→source/head→후보/winner→finish를 같은 TX에 묶는다. 자동 수집·지역 분할·운영 활성화는 없다.
- 실제 PG에서 독립 dataset의 두 source DML 동시 미커밋 구간, 실패 rollback/같은 artifact 복구, 완료 receipt의 무 DML 재호출, 오래된 artifact 보존을 확인했다. first_seen 불변식 충돌을 수정한 뒤 native3+기존lineage1 모두 PASS(26.39초).
- 412 선행 수용·최종 두 리뷰/CI/HTTP/UI·대량/전체 writer 전환과 Weather/Transport 전파는 미완이다. [범위·실패·검증](reports/2026-10-24-scoped-native-scalar-refresh.md).

## 2026-10-24 — ADR115 제한 scalar winner·정합성 검증(#1373)

- 412는 기존 Feature/primary source의 name·phones만 명시 정책으로 투영한다. R1 값/R2 검증 head, override/revoke, 실제 순서 반전·old RR·Geo 증거 보호를 확인했다. 기본 OFF/정책 seed0/운영 활성화0이며 mixed legacy writer preflight 전 production cutover는 금지한다.
- 실제16 PG/18 unit 통과, role tuple 정산 뒤 lint369 passed·기존 skip6, 공식 head oracle 재생성 후 비교+metadata2 passed. 초기 revision 길이·ACL inventory·generated 열·fieldset 축소 실패는 수정 후 재검증했다.
- OFF 10k×7표를 411/412 fresh clone 각3회 측정해 scalar trigger0/원래 validator 동일/deferred context 동일을 확인했다. 로컬 관리자 synthetic이며 운영 ARM/실제 collector 성능 개선율이 아니다. [원본 수치·제약·실패 기록](reports/2026-10-24-provider-field-scalar-projection.md).
- 413 기존 SQL 직접 진입점의 protocol-first 보강, 전체 membership/Geo/일반 수집 전환, 두 독립 최종 리뷰·정확 CI·HTTP/UI 수용과 Weather/Transport 전파는 미완이다. 기존 API/UI 동작을 새 native 수집에 자동 연결하지 않았다.

## 2026-10-24 — ADR115 운영·관리 다중 reader 후속

- 초안 #1374는 관리·운영 GET 13개의 DB 읽기 phase를 RR로 고정한다. 외부 Dagster HTTP는 첫 DB 조회 전에 끝내며 외부 상태까지 같은 snapshot이라고 약속하지 않는다.
- reconciliation snapshot의 기존 FOR SHARE는 유지하고 이 1개 경로만 RR/read-write로 분리했다. 나머지 12개는 read-only다. 실제 readonly 제어군의 25006 오류를 재현하고, row lock 경합·응답 종료 뒤 writer 재개·pool의 기본 RC 복귀까지 검증했다.
- 최종 소스 708672f06 실제 PG/ASGI 10 passed, cache 단위 178 passed, 앞선 8 router 단위 510 passed다. 부모 #1372 기반이므로 main 재기준 뒤 CI가 필요하며 두 독립 리뷰·실제 HTTP/UI·운영 적용은 미완이다. [검증과 미완](reports/2026-10-24-api-ops-reader-snapshot-followup.md).

## 2026-10-24 — ADR115 순수 다중 조회의 snapshot 고정

- 초안 #1372는 29개 순수 다중 SELECT를 최초 데이터 조회 전 read-only REPEATABLE READ로 고정한다. 쓰기·lease·외부 HTTP와 별도 요청 페이지의 원자성을 확대하지 않는다.
- cold API key 인증 세션을 hash 조회 직후 반환해 pool size=1 재진입 timeout을 없앴다. 실제 PG/ASGI 13 passed(기존 RC 혼합 반증·RR 일관성·pool 복원·cold 인증 포함), 관련 API 198 passed다. 전체 API 1,344 passed/1 failed는 새 dependency의 테스트 override 누락을 수정한 뒤 auth 93 passed로 재검증했다.
- 소스 b8f6e677a는 독립 리뷰 2인 PASS다. 정확한 최종 문서 포함 후보의 CI·별도 실제 HTTP/UI 검증은 남아 있다. 기존 writer 잠금·운영 정책·배포 변경은 없다. [전체 reader 분류와 경계](reports/2026-10-24-api-reader-snapshot-inventory.md).

## 2026-10-24 — ADR115 범위 커널·기존 writer fence 통합

- #1371에 411 scope/epoch/owner/manifest·membership 재검증과 기존 protocol→전역 fence 순서를 연결했다. runtime 직접 테이블 쓰기는 닫고 기존 writer 배타 경로·기본 OFF를 유지한다.
- 실제 PG 커널·전체 bootstrap·metadata 56 passed/1 오라클 기록 skip, 후속 오라클 비교 포함 40 passed/1 기존 skip. 별도 legacy fence 15 passed. 초기 role/trigger 실패는 수정 후 재실행했다.
- 제한 scalar·reader는 별도 초안 #1373/#1372다. 전체 provider DML 병행·정책 seed·운영 활성화·Weather/Transport 전파는 아직 미완이다. [검증과 한계](reports/2026-10-24-scoped-concurrent-writes-implementation.md).

## 2026-10-24 — ADR115 실제 동시 쓰기 구현 착수

- 기준선 #1370은 정확 `2a53dce7c`의 CI 5개·실제 glibc/alpine·독립 리뷰 2인을 통과해 머지했다. 두 lane의 원본과 checkout/runner/fixture/ACL/12phase를 대조했다. 직렬 synthetic 기준선이며 운영 절감이나 동시 쓰기 완료가 아니다.
- 다음은 후보 완전성/winner·scope/epoch/manifest·순수 reader snapshot을 분리 구현한 뒤 실제 독립 DML 중첩과 공유 Feature·복구를 검증한다. 기존 전역 fence·기본 OFF·정책 seed0·운영0을 유지한다.
- Weather·Transport 전파는 Map의 해당 개선 수용 이후다. [순서·검증·남은 범위](reports/2026-10-24-scoped-concurrent-writes-implementation.md). T-CWRITE-01~09 전체 acceptance는 미완이다.

## 2026-10-24 — ADR-114 2단계(T-STATE-02): 브랜치 `feat/adr114-valkey-weather`

- weather W1·W2·W3·W5 export를 위치 단위 Valkey 세대로 싣는 Dagster job 7개(기본 STOPPED)와 `/v1/service/weather/*` 5
  route를 더했다(2026-10-24 정확성·운영 리뷰 반영 — 부분별 nearest·배치·partial 재계산·ETag 304 등, ADR-114 W 절). migration 없음. admin·service OpenAPI 변경(**PinVi 재vendor 필요**). 배포 영향: Map API·Dagster code
  location. weather live(odroid `3a0ae398`)에는 아직 W1~W5가 없다.
- **다음 한 작업: 소유자 적대 리뷰 → PR CI green → 머지 판단 → weather W1~W5 배포·export 활성화 → Manager가 Map
  code-server에 `KOR_TRAVEL_MAP_KOR_TRAVEL_WEATHER_{BASE_URL,SERVICE_TOKEN}` 추가 → PinVi 재vendor → Map 배포 → 하한
  대조 후 schedule enable(acceptance §T-STATE-02).**

## 2026-10-24 — 공용 지도 작업면 채택 후보

Feature 지도의 종류 필터에 아이콘을 결합하고 필터·보기 탭·건수/실제 좌표·줌·상세 오버레이를 공통 컴포넌트로 소비한다. Map의 기본 종류·소스·상태 필터와 조회 동작은 보존한다.

후속 UI에서 설명은 제목의 정보 버튼, 상태 필터는 `추가 필터`로 접고 select를 176×30px로 통일했다. 지도 높이를 유지하면서 375px 지도 시작을 651.75→439.25px로 앞당겼다. 다른 화면의 기본 여백·도움말·모바일 메뉴는 유지한다.

main `0b2dc53d0`을 추가 통합하고 두 작업 기록을 양쪽 보존했다. 독립 리뷰의 상세 키보드 포커스 이탈을 수정했다: 진입 포커스·예약 프레임 취소·Escape/닫기 후 마커/지도 탭 복원, point/가격 DOM 마커 Enter·Space 활성화. WSL 타입·frontend 49파일 400건·전체 ESLint PASS. n150 Playwright 1.64.1 지도 E2E 6건(375/1440px 키보드 2건 포함) PASS, 기존 실측·GeoJSON 검증의 레이아웃/worker 계약도 유지한다. Python/API/계약은 최신 main 그대로이며 lock 변화는 없다. [정산](reports/2026-10-24-shared-map-ui.md). 다음은 통합 담당자의 CI·두 독립 재리뷰이며 자체 운영 빌드·배포는 하지 않는다.

## 2026-10-24 — 가격 추이 프록시 transport T4 정렬(T-STATE-01-T4): 브랜치 `feat/transport-fuel-price-history-t4`

- `/v1/service/transport/fuel-stations/{feature_id}/price-history`가 transport T4 실제 계약을 읽는다(질의 변환·불투명
  cursor·cursor 요청의 transport 409 → HTTP 409 `TRANSPORT_PRICE_HISTORY_CURSOR_EXPIRED`·이유 enum 4개 추가·유한 가격·
  요청 대비 행 검증·본문 상한·행별 시각 nullable). migration·설정 변화 없음. service·admin OpenAPI 변경(**PinVi service·admin
  재vendor 필요 — ADR-114 D6 체크리스트**). 배포 영향: Map API. 적대 리뷰 2회 반영 완료.
- **다음 한 작업: CI green → 소유자 머지 판단 → PinVi 재vendor PR → Manager compose PR(`kor-travel-map-api`에 transport
  주소·토큰·`KOR_TRAVEL_MAP_TRANSPORT_PRICE_HISTORY_ENABLED`) → pair 회전 → 배포 뒤 실제 주유소로 `available`·두 페이지 확인.**

## 2026-10-24 — ADR115 T-CWRITE-01: 격리 쓰기 기준선 runner

- 고정 synthetic fixture와 전용 PostGIS container/template clone으로 native load_bundles→seal/commit의 cold/warm 3회 runner를 구현했다. CPU/RSS/WAL·실제 DML 구간/잠금 샘플·CI artifact를 남기며 전체 T01/동시 쓰기 완료로 세지 않는다.
- 첫 실제 PG에서 post-upgrade runtime ACL 조정 누락을 확인해 정본 routine/setup pool 폐기·fresh worker 최소권한 preflight/login 검증을 보완했다. GRANT 추가/owner 측정 우회 없이 두 lane을 재수용한다.
- 기존 global fence/FeatureRepo/winner/API는 변경하지 않는다. 외부 DSN·운영 접속·새 로컬 DB/container0. [범위·미완](reports/2026-10-24-scoped-write-baseline.md).

## 2026-10-24 — ADR115 shadow 실제 수집 연결: 명시 scope·MCST 이름

- revision+provider/dataset allowlist가 모두 있을 때만 기존 native TX 안에서 shadow를 기록한다. 실제 MCST 이름만 supplied로 선언하며 Geo/파생값/DTO null은 추측하지 않는다.
- 기본OFF/정책seed0/운영0. 기존 Feature ID/effective/전역 잠금 의미를 유지한다. [연결·실패·미완 gate](reports/2026-10-24-provider-field-shadow-hook.md).
- 실제client PG/기존MCST·대기 집중검증을 진행하며 CI/두 리뷰/HTTPUI는 별도 수용한다. 전체 membership/winner/Geo/scope 분할은 미완이다.

## 2026-10-24 — ADR115 T-CWRITE-02: 불변 정책과 shadow 후보 기반

- 완결 fieldset을 원자 등록하는 불변 정책 header와 source별 typed shadow recorder/ACL을410에 추가한다. 등록은 global-first이며 RR에서 새 revision이 보이지 않으면 실패한다.
- 실제 native 수집 hook/settings는 별도 후속으로 분리했다. 공개 winner/effective/전역 잠금 범위는 유지하며 기본OFF/운영0이다. [범위·교착/RR·미완 gate](reports/2026-10-24-provider-field-shadow.md).
- 정책/전체 membership·Geo·winner 활성·scope/epoch/manifest와 최종 CI/두 리뷰·HTTP/UI 수용은 미완이다. 첫 기반 단위를 전체 동시 쓰기 완료로 세지 않는다.

## 2026-10-24 — ADR115 선행: 같은 transaction fence 재진입 SQL 절감

- 실제 root session/connection transaction·오류 stamp가 유효한 동안만 전역 fence를 재사용한다. savepoint 획득은 캐시하지 않는다. 전역 충돌 범위·병합 의미는 유지한다.
- 기존 집중27/새 실제PG10 PASS, 변경 Ruff/strict mypy PASS. [범위·실패 규약·검증 한계](reports/2026-10-24-curation-fence-reentry.md).
- T-CWRITE-01 전체 기준선 및02~09는 미완이다. 다음은 두 독립 리뷰·CI·실제 HTTP/UI 수용 후 후보/winner와 scope gate의 작은 코드 단위를 이어간다. 운영 미배포.

## 2026-10-24 — 수집 PR #1358의 Next 보안 CI 선행 복구

- Next/직접env/ESLint 플러그인16.4.1, 배포 audit 취약점0. 기존 OpenAPI admin 타입 산출물
  drift를 공식 generator로 정합화했다. 수집/화면/API 구현/DB 제품 소스는 변경하지 않았다.
- admin395/marker4·타입/lint·Sharp실변환·production build PASS.
- 다음: 두 독립 리뷰 → 정확 CI 통과 후 CI 복구 PR을 먼저 머지하고
  #1358이 최신 main을 통합해 CI를 재실행한다. 운영 미배포.
- [범위와 검증 기록](reports/2026-10-24-next-security-gate.md).

## 2026-10-24 — 멈춤 진단 오탐 정정: 브랜치 `fix/stall-watchdog-progress`

- MCST 첫 적재 성공(#1357). watchdog 진척 신호에 geo·상류 요청·DB 문장 표시를 더하고 경고를 run당 한 번으로. migration·
  OpenAPI·설정 변화 없음. 배포 영향: Map Dagster code location.
- **다음 한 작업: PR CI green → 머지·배포(등산로 run이 끝난 뒤) → 등산로 결과 journal.**

## 2026-10-24 — 여섯 프로젝트 npm 보안·버전 정합

- 현재 상태: npm 보안·공통 버전 소스 정합 및 WSL 검증 완료. [버전과 예외](npm-security-alignment-2026-10-24.md). 최종 CI·UI·머지 상태의 정본은 [PR](https://github.com/digitie/kor-travel-map/pull/1368)이다.
- 다음 한 작업: 운영 반영을 요청받으면 Manager 정본과 현재 배포 런북에 따라 릴리스를 적용한다. 소스 머지와 운영 배포는 구분한다.

## 2026-10-23 — MCST 6시간 상한·멈춤(T-GEOLOAD-01): 브랜치 `fix/mcst-geo-stall`

- 비-MOIS 역지오코딩 적재 선조회 동시성(env `KOR_TRAVEL_MAP_REVERSE_GEOCODE_CONCURRENCY`, 기본 2), 적재 geo client 일시
  장애 재시도, 적재 step 멈춤 진단. migration·OpenAPI 변화 없음(PinVi 재vendor 불필요). 배포 영향: Map Dagster code location.
- **다음 한 작업: PR CI green → 머지·배포 → MCST 재실행(약 3시간 예상) → 성공 시 등산로(seal 천장은 #1256으로 해소).**

## 2026-10-23 — geo 부하 줄이기 0단계(ADR-116, T-GEOLOAD-00): 브랜치 `feat/skip-geocode-unchanged`

- 비-MOIS 역지오코딩 asset(MCST 포함, MOIS·concierge 제외)이 공통 helper로 변환을 두 번 돌려, payload·좌표가 그대로이고
  스탬프가 `called`·현재 geo 토큰인 행은 geo를 부르지 않고 저장 주소 열을 답으로 쓴다. 결과 bundle은 전량 지오코딩과
  같다(사후 확인). migration·OpenAPI·설정 변화 없음(PinVi 재vendor 불필요). 배포 영향: Map Dagster code location 재배포.
- prod 읽기 전용 실측의 기대: 주차장 reverse 약 17.6k/run → 1~2k, MCST 세계음식점 9.5k → 수백(나머지 MCST 12개·등산로는
  첫 성공 적재 뒤부터).
- **다음 한 작업: PR CI green → 소유자 머지·배포 판단 → 배포 뒤 첫 정기 run의 `저장값 재사용 skipped=… geocoded=…`
  요약 로그를 journal에 남기고 ADR-116 accepted.**

## 2026-10-23 — ADR-114 1단계(T-STATE-01): 브랜치 `feat/adr114-valkey-transport`

- transport 주유소·휴게소·휴게소 유가·돌발·공항의 현재 상태를 Valkey 세대 단위로 교체하는 Dagster job 5개(기본 STOPPED)와
  `/v1/service/transport/*` 10 route를 더했다. migration 없음. admin·service OpenAPI 변경(**PinVi admin 재vendor 필요**).
- **다음 한 작업: PR CI green → 소유자 머지 판단 → Manager Valkey PR 배포·API env(Valkey URL, transport 주소·토큰) →
  PinVi 재vendor → Map 배포 → schedule enable·첫 교체 확인(acceptance §T-STATE-01).**

## 2026-10-23 — Map 실제 동시 쓰기 설계(ADR-115, 문서만)

- 최신 main `cdd2614007a86e8627949cd1176c61eb14c0ce3e`의 전역 3종 gate, source/Feature
  병합·base/effective·seal·Geo token 경계를 대조하고 proposed 설계와 T-CWRITE-01~09를 작성했다.
- 코드·migration·운영 설정 변경/CI 실행 없음. 사용자 요청으로 독립 적대 리뷰 2인 후 doc-only PR을 CI 검토 없이 머지한다.
- **다음 한 작업: 문서 리뷰 지적 반영·머지. Map 구현은 현재 Weather·Transport 작업 완료 뒤
  T-CWRITE-01부터 시작하며, 기존 다른 열린 작업의 상태를 이 설계로 완료 처리하지 않는다.**

## 2026-10-22 — T-LOAD-LOCK-WAIT 2안(ADR-113): 브랜치 `fix/short-curation-lock-hold`

- 스트리밍 snapshot 적재(8개 asset·큐 경로)는 stream을 다 받은 뒤 쓰기 transaction을 연다 — fence 보유가 fetch·지오코딩
  시간(2.5시간+)에서 쓰기 시간(주차장 첫 적재 약 10분·재적재 약 2~3분 추정)으로 준다. migration·OpenAPI·설정 변화 없음
  (PinVi 재vendor 불필요). 배포 영향: Map Dagster code location 재배포.
- **다음 한 작업: PR CI green → 소유자 머지·배포 판단 → 배포 뒤 8개 asset 쓰기 시간 로그를 journal에 남기고 ADR-113 accepted.**

## 2026-10-22 — T-LOAD-LOCK-WAIT 1안: 브랜치 `fix/load-curation-lock-wait`

- provider 적재의 첫 `feature-curation-write` 획득만 900초까지 기다린다(env `KOR_TRAVEL_MAP_FEATURE_LOAD_CURATION_LOCK_WAIT_SECONDS`).
  migration·OpenAPI 변화 없음(PinVi 재vendor 불필요). 배포 영향: Map Dagster code location 재배포.
- 한계: 스트리밍 snapshot 적재는 fence를 1시간 넘게 쥔다(실측) — 그 뒤의 적재는 15분 뒤 실패한다. 근본은 2안.
- **다음 한 작업: PR CI green → 소유자 머지·배포 판단 → 2안(fetch·지오코딩을 쓰기 transaction 밖으로) 설계.**

## 2026-10-22 — prod 첫 적재 실패 2건: 브랜치 `fix/highway-evidence-krheritage-address`

- 고속도로 돌발 10분 경로에 `AdminEvidence`를 실어 미시도 reverse가 drop이 아니라 warning이 되게 했고, 국가유산 행사는
  `sido`/`gugun` 주소 fallback과 `seqNo::시작일::종료일` 자연키를 넣었다. migration·OpenAPI 변화 없음.
- python-krheritage-api 핀을 `e1b346f7`(provider #12, 0.1.1)로 올렸다. 자연키는 provider `occurrence_key`와 글자 그대로 같다.
- **다음 한 작업: PR CI green → 소유자 머지 판단 →
  Map Dagster code location 재배포 후 두 job 첫 적재 확인.**

## 2026-10-21 — T-RECONCILE-RETRY 하위 단계 2(ADR-112 결정 1~7): 브랜치 `feat/reconcile-retry-alert-close`

- ADR-112 accepted. 결정 1~7 구현·적대 리뷰 2회 반영·변이 검사 완료, 원장은 `tasks-done.md`로 이관했다. migration 없음,
  OpenAPI 변화 없음(PinVi 재vendor 불필요). common 핀 `e746e4b8`.
- **다음 한 작업: PR CI green → 소유자 머지 판단 → Map Dagster code location·API 재배포(daemon은 소유자가 켤 때까지
  멈춘 채).** 되돌릴 때는 cursor 선택 키를 먼저 뺀다(ADR-112 결정 7).

## 2026-10-20 — T-RECONCILE-RETRY 하위 단계 1(ADR-112 결정 0-1): 브랜치 `feat/finalize-out-of-sensor`

- SUCCESS root 완결을 sensor tick 밖 `feature_operation_completion` sweep job으로 옮겼다. migration·API·OpenAPI 변화 없음.
- 배포 영향: Map Dagster code location 재배포만 필요하다. 새 job·pool이 생긴다. n150 공용 Dagster daemon은 소유자가
  멈춰 둔 상태라 다시 켜기 전까지 효과가 없다. 켜면 밀린 SUCCESS root를 sweep 하나가 차례로 완결한다. daemon·sensor를
  임의로 켜지 않는다.
- **다음 한 작업: 이 PR CI green → 소유자 머지 판단 → 소유자가 ADR-112 O2~O5를 승인하면 같은 항목에서 결정 1~7 구현.**

## 2026-10-20 — weather 잔재 정리 2건: 브랜치 `chore/wx-notice-close-vnext-freeze` (PR #1343)

- T-WX-NOTICE-CLOSE(`close_notice_features` 삭제)·T-WX-VNEXT-FREEZE(동결 계약은 rev 300 기록) 완료. 다음 한 작업은 아래 ADR-112 항목 그대로다.

## 2026-10-20 — T-RECONCILE-RETRY 설계안 ADR-112: 브랜치 `docs/t-reconcile-retry`

- reconcile sensor의 재시도·멈춤 알림·root 닫기 설계를 ADR-112(proposed)로 냈다. doc-only이고 코드 변경은 없다.
  항목은 열려 있다.
- **다음 한 작업: 소유자가 ADR-112 열린 결정 O1~O5를 승인한다(O1 전에 prod root 완결 소요를 읽기 전용으로 잰다) →
  같은 항목에서 구현하고 적대 리뷰를 받는다.** n150 공용 Dagster daemon은 소유자가 일부러 멈춰 둔 상태다. sensor를 켜지 않는다.

## 2026-10-19 — MapLibre production asset 복구 (PR #1340)

- 원인: production frontend 이미지가 Next standalone와 static만 담고 `public/maplibre` worker/shared 모듈을 빠뜨려, 확대 뷰의 feature marker가 그려지지 않았다.
- 수정 `7d100e3db`: runtime에 `public`을 복사하고 live UI 검사에 worker/shared HTTP 응답 확인을 추가했다. Docker production build·이미지 내부 asset 확인·E2E TypeScript 검사는 통과했다. PR CI와 운영 배포 후 live UI 검증은 진행 중이다.
- **다음 한 작업: PR CI green 확인 → Manager가 관리하는 Map 전환으로 candidate 반영 → 인증된 read-only live UI E2E → PR #1340 머지.**

## 2026-10-19 MOIS 장애 격리 수용

PR1340: 실제 SYN DROP/native retry 기본값으로 FAILURE308.365초(<1440), 복구500행·재수집HTTP0 PASS. REST/prefetch/loader173검사와 namespace4검사 PASS. 운영 전체job/실DB 검증은 아니며 daemonOFF 유지. [범위와 한계](reports/2026-10-19-mois-network-drill.md).

## 2026-10-19 — MOIS 연결 실패 조기 전파

- 500행 typed 오류 선조회 지연을 재현하고 실행중 task 취소·회수를 보강했다. 관련89회귀 PASS이며 실제 네트워크/native retry 수용은 준비 중이다. [근거](reports/2026-10-19-mois-network-drill.md).

## 2026-10-19 — T-MAP-02 현재 설치 세대 수용

- T-MAP-02 — timeout 구현523d98cc가 포함된 e937b38d의 API/CS 설치3파일 hash와
  현재 image/CID/StartedAt을 확인했다. 과거 첫 generation UUID는 미회수이며
  현재 설치세대 묶음으로 수용한다. 불필요 재배포·운영 변경0.
  Map API/CS·PinVi API 실제 기존 키 reverse3/3 PASS, PinVi CS 직접 역할은 제외.
  [범위와 증거](reports/2026-10-19-installed-timeout-acceptance.md).
  전원단절 drill·자동 실행·운영 변경토큰 전량 수용은 별도다.

## 2026-10-18 — Geo 기준점 실제 UI 수용

- 실제 관리자 UI 8/8 PASS: 최초 baseline plan 1/상세 items 0, 동일 토큰 감지에서 같은 기준점 유지.
- 실행 중 세 이미지의 revision label e937b38d와 DB head 409를 관찰했다.
- daemon OFF·현재 run/물리 worker 0·컨테이너 lifecycle 유지. 실제 변경 토큰 replay/resume·자동 실행은 미검증.
- [검증 기록](reports/2026-10-18-geo-baseline-live.md). 문서만 변경하며 사용자 지시로 CI를 생략한다.

## 2026-10-17 — T-MAP-02 timeout 문서 정합: 브랜치 docs/track2-http-timeout-contract-20261017

**다음 한 작업: 문서 독립 리뷰·CI 후 머지 → coordinator가 T-MAP-02 첫 prod 배포 generation 근거 확인.**

- connect 기본 4 s·geo/transport read 기본 10/30 s와 재시도/전체 deadline의 차이를 현행 소스에 맞췄다.
- 구현 523d98cc는 main e937b38d에 포함됐다. 제품·운영 상태는 변경하지 않았으며 배포 완료로 닫지 않았다.

## 2026-10-17 — 통합 planner flake 결정화(T-TEST-PLANNER-INDEX): 브랜치 `fix/t-test-planner-index`

**다음 한 작업: CI 초록 → 리뷰 → 머지.**

- 바뀐 것: `tests/integration/test_tvn34_public_projection_spine.py` 한 파일(REINDEX·비공개 행 seed·plan 전문), acceptance 구현
  메모. 원인과 재현은 journal 2026-10-17.

## 2026-10-16 — geo 릴리스 구현 반영 문서(T-GR-07, doc-only): 브랜치 `docs/t-gr-07-geo-release-docs`

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-16 — admin UI geo 릴리스 화면(T-GR-06): 브랜치 `feat/t-gr-06-geo-releases-ui`

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-16 — records resource replay 모드(T-GR-08): 브랜치 `feat/t-gr-08-replay-mode`

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-16 — geo 릴리스 센서(T-GR-05): 브랜치 `feat/t-gr-05-geo-release-sensor`

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-16 — geo 릴리스 계획 표·계획 함수·admin API(T-GR-04): 브랜치 `feat/t-gr-04-geo-release-plan`

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-16 — 적재 경로의 geo 재해석(T-GR-03): 브랜치 `feat/t-gr-03-stale-stamps`

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-16 — `docker-buildx.sh` `$!` 경주 수정: 브랜치 `fix/buildx-archive-pid-race`

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-16 — run-scoped geo 현재 토큰 resource·`geo_applied` 배선(T-GR-02): 브랜치 `feat/t-gr-02-geo-dataset-resource`

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-15 — 지오코딩 스탬프 표·geo 데이터셋 토큰(T-GR-01): 브랜치 `feat/t-gr-01-geocode-stamps`

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-15 — geo·transport connect timeout 분리(T-MAP-02): 브랜치 `feat/t-map-02-connect-timeout`

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-15 — ADR-110 사실 갱신(odroid 이전 실행됨) + T-GR-00-LEDGER 종결 이관: 브랜치 `docs/adr-110-odroid-facts`

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-15 — journal·tasks-done 다음 경계 분리(T-GR-00-LEDGER) + T-GR-00·T-MAP-01 종결 이관: 브랜치 `docs/t-gr-00-ledger`

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-13 — 공용 PG lock table 고갈(53200) 근본 수정(ADR-111): 브랜치 `fix/bulk-curation-locks` (PR #1319, draft)

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-13 — admin e2e 로드 실패 수정(ESM 전용 `@kor-travel/ui`): 브랜치 `fix/e2e-esm-kor-travel-ui`

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-13 — chain17 B 단계 pair 회전 수정: 브랜치 `fix/chain17-rotate-when-pinvi-changes`

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-13 — geo·transport 호스트 odroid 이전(ADR-110 proposed, Track 2): 브랜치 `docs/adr-110-geo-transport-on-odroid`

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-13 — geo 릴리스 재지오코딩 설계(ADR-109 proposed): 브랜치 `docs/adr-109-geo-release-regeocode`

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-13 — 고속도로 돌발 job pool 고갈 수정: 브랜치 `fix/highway-incidents-pool`

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-13 — weather 잔재 정리: 브랜치 `chore/weather-remnant-cleanup`

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-12 — MOIS 재개형 chunk commit 적재(ADR-108): 브랜치 `feat/mois-chunked-resumable-load`

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-07 — entrypoint 봉인에서 `api grpc` 제거: 브랜치 `chore/entrypoint-drop-api-grpc`

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-06 — Map·PinVi 공통 Dagster 구현·재구축·live·머지 완료

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-06 — Map·PinVi 공통 Dagster 실제 재구축·live 수용 완료

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-05 — Map·PinVi 공통 Dagster 보강 (진행 중)

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-05 — standalone compose code-server `code-server start`: 브랜치 `chore/standalone-compose-code-server-start`

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-05 — 인계: 공용 Dagster 완주 이후 (Codex 등 다음 에이전트는 여기부터)

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-04 — D2 restored api-audit: 브랜치 `fix/d2-fixture-restored-audit`

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-04 — transport 소비 후속(Low 다섯): 브랜치 `fix/transport-consumer-lows`

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-02 — Dagster entrypoint가 `code-server start`를 받는다: 브랜치 `fix/dagster-entrypoint-code-server`

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-02 — 주유소·휴게소·돌발·공항 원천 이관(ADR-106): 브랜치 `feat/transport-api-sources`

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-01 — Map에서 날씨 feature·기상특보 notice 기능 삭제(ADR-105): 브랜치 `feat/remove-map-kma-dagster`

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-01 — Map Dagster의 KMA 적재 경로 제거(ADR-104): 브랜치 `feat/remove-map-kma-dagster`

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-01 — Map 공유 Dagster plane cutover 완료, flip 전 drain 문서 정정: 브랜치 `docs/shared-plane-drain`

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-10-01 — Map shared-plane 차단 항목: 브랜치 `feat/dagster-shared-map-prep`

[완전한 원문](archive/resume-2026-10a.md)은 크기 상한에 따라 분리했다.

## 2026-09-29 — 공유 Dagster plane Map 준비(stage 0 + 3.1): 브랜치 `feat/dagster-shared-stage0`

[완전한 원문](archive/resume-2026-09f.md)은 크기 상한에 따라 분리했다.

## 2026-09-29 — Map DB 공용 PostgreSQL 이전 완료

[완전한 원문](archive/resume-2026-09f.md)은 크기 상한에 따라 분리했다.

## 2026-09-28 — MP(Map DB 공용 이전의 Map 쪽 준비): 브랜치 `fix/shared-instance-readiness`

[완전한 원문](archive/resume-2026-09f.md)은 크기 상한에 따라 분리했다.

## 2026-09-28 (저녁) — transport 개명 완료, 공용 PG 재시작 원인, Map DB 공용 이전 착수

[완전한 원문](archive/resume-2026-09e.md)은 크기 상한에 따라 분리했다.

## 2026-09-28 — M05 격리 e2e 통과(p9), PinVi app-dagster 수정, 안 쓰는 전용 PostgreSQL 퇴역

[완전한 원문](archive/resume-2026-09e.md)은 크기 상한에 따라 분리했다.

## 2026-09-27 — rustfs-init의 minio/mc 대체, 새 pair 사이클 t62b GREEN, M05는 n150 과부하로 BLOCKED

[완전한 원문](archive/resume-2026-09e.md)은 크기 상한에 따라 분리했다.

## 2026-09-27 — Manager ADR-51 결정 5(C6c 보호 참조 파생 규칙) 완료

[완전한 원문](archive/resume-2026-09e.md)은 크기 상한에 따라 분리했다.

## 2026-09-27 — Manager ADR-51 잃는 보장 G(실패 출력 스크럽) 완료

[완전한 원문](archive/resume-2026-09e.md)은 크기 상한에 따라 분리했다.

## 2026-09-27 — Manager ADR-51 잃는 보장 E(소스 봉인 제거) 완료

[완전한 원문](archive/resume-2026-09e.md)은 크기 상한에 따라 분리했다.

## 2026-09-27 — Manager ADR-51 잃는 보장 D(설치기 단순화) 완료

[완전한 원문](archive/resume-2026-09e.md)은 크기 상한에 따라 분리했다.

## 2026-09-27 — 봉인·신뢰 릴리스 단순화(Manager ADR-51 / Map ADR-102) 완료

[완전한 원문](archive/resume-2026-09e.md)은 크기 상한에 따라 분리했다.

## 2026-09-27 — Manager ADR-51 C(락 통합) 완료: 파일 락은 G 하나

[완전한 원문](archive/resume-2026-09e.md)은 크기 상한에 따라 분리했다.

## 2026-09-26 (자정 무렵) — Manager B3: v8 journal이 코드에서 사라졌다

[완전한 원문](archive/resume-2026-09e.md)은 크기 상한에 따라 분리했다.

## 2026-09-26 (늦은 밤) — 단순화된 체인으로 첫 새 pair가 D1·D2까지 섰다

[완전한 원문](archive/resume-2026-09e.md)은 크기 상한에 따라 분리했다.

## 2026-09-26 (밤) — Manager B2(마이그레이션 전진) 설치, 같은 pair 수렴 확인

[완전한 원문](archive/resume-2026-09e.md)은 크기 상한에 따라 분리했다.

## 2026-09-26 (저녁) — ADR-069 배포 완료(t57d): D1·D2 GREEN

[완전한 원문](archive/resume-2026-09e.md)은 크기 상한에 따라 분리했다.

## 2026-09-26 (오후) — t57a는 디스크 포화에 걸렸다 → 타임아웃 수정 후 재시도, 배포 모델은 마이그레이션 전진으로

[완전한 원문](archive/resume-2026-09f.md)은 크기 상한에 따라 분리했다.

## 2026-09-26 — ADR-069 재구축이 code-server를 한 번도 띄운 적이 없었다 → Manager 수정 후 재시도

[완전한 원문](archive/resume-2026-09e.md)은 크기 상한에 따라 분리했다.

## 2026-09-25 — ADR-069 code-server: PinVi 활성화 완료, Map은 merge+재설치 끝·재구축 진행 중

[완전한 원문](archive/resume-2026-09e.md)은 크기 상한에 따라 분리했다.

## 2026-09-24 — prod 전 사이클 GREEN. ADR-100/101 + PinVi 단일 role, 실사용으로 처음 섰다

[완전한 원문](archive/resume-2026-09e.md)은 크기 상한에 따라 분리했다.

## 2026-09-23 — ADR-100/101 머지됨, prod는 Manager의 **남은 ADR-101 구간**에 막혀 있다

[완전한 원문](archive/resume-2026-09e.md)은 크기 상한에 따라 분리했다.

## 2026-09-20 (2) — PR #1257 머지 완료, prod 배포가 pinned-rebuild journal에 고착 (outage 진행 중)

[완전한 원문](archive/resume-2026-09e.md)은 크기 상한에 따라 분리했다.

## 2026-09-20 — ADR-099 2단계: route geometry가 전용 PostGIS relation으로 갔다

[완전한 원문](archive/resume-2026-09e.md)은 크기 상한에 따라 분리했다.

## 2026-09-19 (4) — 등산로가 한 번도 성공한 적 없는 이유를 찾았다. 봉인에 크기 천장이 있다

[완전한 원문](archive/resume-2026-09e.md)은 크기 상한에 따라 분리했다.

## 2026-09-19 (3) — 산사태 0행의 이유를 확정했다. 다음은 대량 역지오코딩이다

[완전한 원문](archive/resume-2026-09d.md)은 읽기 크기 상한에 따라 분리했다.

## 2026-09-19 (2) — 재배포·재실행 완료. 그리고 상한 수정이 가린 것을 드러냈다

[완전한 원문](archive/resume-2026-09e.md)은 크기 상한에 따라 분리했다.

## 2026-09-19 — 원천을 고쳤다. 다음은 재배포와 재실행이다

[완전한 원문](archive/resume-2026-09e.md)은 크기 상한에 따라 분리했다.

## 2026-09-16 (4) — 백업 알림은 보류, 대신 진행 중이던 사고를 고쳤다

[완전한 원문](archive/resume-2026-09c.md)은 읽기 크기 상한에 따라 분리했다.

## 2026-09-16 (3) — M02·LEDGER-ARCHIVE 완주. 활성 항목이 H49 계열 셋만 남았다

[완전한 원문](archive/resume-2026-09c.md)은 읽기 크기 상한에 따라 분리했다.

## 2026-09-16 (2) — seal ACL 닫힘, 그리고 prod는 배포마다 새로 태어난다

[완전한 원문](archive/resume-2026-09c.md)은 읽기 크기 상한에 따라 분리했다.

## 2026-09-16 — 일일 예산은 만들지 않는다 (분자를 재서 나온 결론)

[완전한 원문](archive/resume-2026-09c.md)은 읽기 크기 상한에 따라 분리했다.

## 2026-09-15 — t44a 배포 완료, async 이관이 prod에서 돈다

[완전한 원문](archive/resume-2026-09c.md)은 읽기 크기 상한에 따라 분리했다.

## 2026-09-15 — provider 13개 async-only 이관 (브랜치 `feat/provider-async-tps-migration`)

[완전한 원문](archive/resume-2026-09c.md)은 읽기 크기 상한에 따라 분리했다.

## 2026-09-14 — 분모가 없는 provider를 분모 없이 막았다 (krex TPS 5)

[완전한 원문](archive/resume-2026-09b.md)은 읽기 크기 상한에 따라 분리했다.

## 2026-09-11 — T-VN-39 재키가 착지했다 (#1197, `e8c66c47`)

[완전한 원문](archive/resume-2026-09b.md)은 읽기 크기 상한에 따라 분리했다.

## 2026-09-08 (3) — 원장이 밀려 있던 둘을 정리하고 계약 하나를 개정했다

[완전한 원문](archive/resume-2026-09b.md)은 읽기 크기 상한에 따라 분리했다.

## 2026-09-08 (2) — purge를 열고, TRUNCATE fence와 소비 기록을 닫았다

[완전한 원문](archive/resume-2026-09b.md)은 읽기 크기 상한에 따라 분리했다.

## 2026-09-08 — T-VN-M05 완주. 열린 항목은 여섯이고 소유자 판정은 셋이다

[완전한 원문](archive/resume-2026-09a.md#2026-09-08--t-vn-m05-완주-열린-항목은-여섯이고-소유자-판정은-셋이다)은 읽기 크기 상한에 따라 분리했다.

## 2026-09-05 ~ 2026-09-06 이력

[완전한 세 section 원문](archive/resume-2026-09a.md)은 읽기 크기 상한에 따라 분리했다.

### Rest432 후속: 실제 원자성 및 공식 스키마

- 실제 원자성11개 PASS: 오류·취소 전체 rollback/동일 plan 복구/성공 commit 응답경계 SDK0.
  초기quota3행·사용량0/guard33 단언과 정확 시험 DB·볼륨 정리를 확인했다. Rest215·두 writer는 미완이다.
- 정본 package graph 누락1F28P를 공식 generator로 수정하고29P, 두 명 검토 후 반영했다.
- 별도 fresh 공식 schema432 생성·재비교1P27.459초, dump a55cf046. 예상2추가/5변경만이며
  역치환은 기존431 전체 bytes exact다. startup ACL/metadata 및 최종 CI/live·배포는 진행 중이다.
