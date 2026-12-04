## 2026-12-04 — T-READ-07 둘째 스냅샷: `idx_features_updated_keyset` 삭제(alembic 469), HOT은 구조적으로 불가(브랜치 `perf/t-read-07-second-snapshot`)

- 둘째 스냅샷을 n150 prod에서 읽기 전용으로 찍었다(2026-12-03 23:45Z, Map API 컨테이너 DSN, READ ONLY + ROLLBACK, preflight·
  gate-slot 통과). 창 15.0일. 공용 PG가 11-24 04:40Z에 재기동했지만 counter 감소 0·재기동 전 `last_idx_scan` 보존으로 창이
  이어졌다고 판정. 첫 스냅샷 원본(`~/tread07-snapB-20261118T2302Z.json`)과 함께 `docs/reports/2026-12-04-read07-second-snapshot/`에 넣었다.
- `features` 색인 18개 모두 창 안 탐색 > 0. `idx_features_updated_keyset`(79 MiB)은 10회가 모두 11-19 01:41Z 이전 — 14.9일 0회이고
  같은 키의 비부분 `idx_features_admin_updated_keyset`이 같은 순서를 걷는다 → alembic 469가 모양 확인 뒤 지운다(lock_timeout 5초,
  forward-only, 한 transaction이라 CONCURRENTLY 없음 — 447 선례). prewarm 목록·ORM·head 오라클·EXPLAIN 시험(tvn34·t212d) 갱신.
- HOT 0 / 310,375: 모든 UPDATE 경로가 `updated_at = clock_timestamp()`를 쓰고 `updated_at`이 남는 admin 색인에 있다 → fillfactor 90은
  효과가 없어 넣지 않았다. `idx_features_lower_name_keyset`(31회)은 겹치지만 기준(0회) 밖이라 남기고 다음 창에서 본다.
- `scripts/index_usage_snapshot.py`(계획 ① — 그동안 없었다)를 넣었다. 보고서 `docs/reports/2026-12-04-read07-second-snapshot.md`.
- 리뷰 2인(정확성 REQUEST_CHANGES minor·운영 APPROVE+문서 must-fix) 반영: lock_timeout 1 → 5초(deadlock_timeout 1초의
  autovacuum 취소가 먼저 돌게), 보고서 §6을 실제 회전 경로(rot5x → chain-guard-pv → chain17 → Manager one-shot schema, 실패 시
  468 유지·옛 컨테이너 복귀)로, "공개 93%" 주장을 prod 실측으로 교체 — 전체 86.7%, `updated_at` 최신 51·500행 100%,
  관리자 목록 첫 page 469 뒤 모사 5.1~5.3 ms(지금 5.0~5.2). 처음 모사(`col || ''`)는 추정 왜곡으로 Sort 계획이 나와 버렸다.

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

## 2026-11-30 — #1591 적대 리뷰 2인 반영 — 진입 규칙을 행에, F1 면제를 정확히, DB 시각 경계

- 판정 "조건부 머지"·"보류". 같은 브랜치에 반영, 머지·최종 rebase(463~467 뒤 `down_revision`·receipt CHECK)는 부모 지시 대기.
- D2/M2/D9 규칙 기억: 재채점이 `decision_reason`(제안 기록)으로 규칙을 짐작해 반경을 다시 재지 않았고 `include_auto_merge`를
  무시했다. 468에 `match_rule`·`max_distance_m`·`include_auto_merge`를 두고(`core.dedup.DedupAdmissionRule`, CHECK로 조합 고정)
  upsert가 올린 scope의 규칙을 쓴다. 재채점은 같은 `match`·반경(haversine 다시 잼)·밴드로 `_score_candidate`를 부른다 — 반경 밖
  같은 이름 행은 `below_threshold`. 468 backfill은 선형 겹침만(`decision_reason` 접두로 확정), 나머지는 NULL — 규칙 기록 없는 행은
  가장 너그러운 규칙도 못 넘으면 `below_threshold`, 넘으면 `NULL`(적격이라 단정하지 않는다). prod 읽기 전용 재분류: 너그러운 통과
  7,445·미달 13·Feature 비활성 1,537·선형 겹침 120.
- D3: `previous_total_score`·`score_changed_at`(점수가 바뀔 때만), op metadata `regressions`에 10점 이상 하락 행 전부(상한 없음).
  F7은 하루 차분 지표라고 문서에 못박았다.
- D10: 선형 겹침 행은 upsert·재채점 모두 `eligibility` NULL, 자격은 좌표 없이 — F4도 행 규칙을 따른다. F4 술어를 CASE로 감쌌더니
  T-212d EXPLAIN 게이트가 `idx_dedup_status_score` 순서 스캔을 잃어 AND 사슬(`match_rule = 'route_overlap' OR 두 좌표`)로 바꿨다.
- D4~D6 F1: 보강 큐는 `status <> 'accepted'`만, 가격은 `price_response` entity만, MCST 테마 붙임(ADR-121) apply 판정이 link를
  약속하지 않은 entity(ambiguous·unresolved·판정 없음)만 — 단 그 dataset 마지막 판정 뒤 관측된 entity는 면제하지 않는다.
  "F1이 켜지면 진짜 누수" 문구를 "위 계보가 아닌 link 누수, 새 계보는 정의를 함께 고친다"로 고쳤다.
- D7: 재채점 경계를 refresh op가 시작할 때 읽은 DB `now()`로(여유 5분 상수 제거), `refresh_started_at` 없거나 `batch_size <= 0`이면
  재시도 없이 실패. D8: 468 `lock_timeout` 5 s(462와 같은 근거), refresh 창 회피 배포.
- M1/D12: CHANGELOG·PR 본문의 "PinVi 재vendor 불필요"는 틀렸다 — admin exact 재vendor와 `_CONSUMED_ENDPOINTS`의 ops dedup-reviews
  parameter에 `eligibility`가 필요하다. 계약 지문 재고정.
- UI: 행의 채점 시각은 상세에만, 라벨 "후보 규칙 미달"·"dedup 대상 아님"·"미판정", 필터 라벨 "채점 판정"과 aria-label 일치
  (WCAG 2.5.3), 미판정(`unjudged`) 필터, 상세 진입 규칙·직전 점수. 모의 e2e 21건 통과.
- **live e2e(실 API, 모의 아님)** 새 spec `e2e/live/dedup-reviews-eligibility.live.spec.ts`(읽기 전용·데이터 무관): 이 브랜치 API를
  마이그레이션한 PostGIS(testcontainers)에 판정마다 행을 심어 uvicorn으로 띄우고, 빌드한 admin UI(next start, 메모리 6 GB)를 그
  API에 붙여 Playwright live config로 실행 — setup + 1건 통과. 첫 실행은 실행기의 API URL 배선 누락으로 실패(spec 결함 아님).
- D11 시험(실 PostGIS): 규칙별 재채점(반경·이름·밴드·NULL 규칙·좌표 NULL·선형 겹침), 읽기·쓰기 사이 재채점된 행 건너뜀, upsert
  규칙 이력, F1 accepted·가격 비응답·dataset 재활성·테마 붙임 셋, F4·F7 자격 축(공개·유효·좌표·primary) 넷, 선형 겹침 F4, 관리자
  채점 판정 필터(미판정 포함). 후속 등록 `T-F1-PRICE-ENTITY-INDEX`.

## 2026-11-30 — 정합성 F1·F7 오탐과 dedup 큐의 낡은 baseline(alembic 468 임시)

- 조사(11-23~30 prod 보고): F1 343(ERROR)은 전부 오탐이었다 — 340건은 비활성 dataset `visitkorea_festival_events`의 축제
  보강 후보(alembic 449가 ignored로 닫고 이력으로 둠, link는 accept 때만 생김), 3건은 `price_response`(가격 값 행이 계보,
  `price_repo`는 source link를 쓰지 않음). F1이 ERROR로 늘 켜져 `full_load_batch_consistency_gate`가 항상 막혔다. F7 34·F4
  9,115는 lifecycle을 거르지 않아 비활성 Feature를 가리키는 pending 1,537행이 섞였고, refresh upsert가 **다시 내보낸** 쌍만
  갱신해 범주가 바뀐 북카페 쌍이 99.9점 baseline으로 남았다.
- F1: 활성 dataset의 entity 중 `source_links`·`feature_price_values.source_entity_key`·`enrichment_review_queue`(상태 무관)
  어디에도 닿지 않는 것만 센다. 근거는 data-model "feature 정합성 리포트 단계적 도입" 2026-11-30 개정.
- F4·F7: 두 Feature가 모두 dedup 대상인 쌍만. 술어는 #1577 쓰기 직전 재확인과 **한** 함수
  (`dedup_refresh_repo.dedup_eligible_feature_sql`)로 묶었다 — F4·F7·재채점·재확인이 같은 SQL 조각을 쓰고 단위 시험이 고정한다.
  F4 metadata에 `pending_all_count`·`below_threshold_count`.
- 다시 내보내지 않은 pending 행은 **닫지 않는다**(설계 판단 — 관리자 검토 기록 보존, 일시적 데이터 변화로 닫혔다 다시
  열리는 flap 방지). 새 op `rescore_stale_dedup_reviews`(refresh 뒤)가 `scored_at`이 refresh 시작 5분 전보다 이른 pending
  행을 현재 데이터로 다시 매긴다 — `core.dedup.reassess_queued_pair`(후보 생성과 같은 식·판정, 이름 규칙은 그 규칙으로 올라온
  행만, 선형 겹침은 판정 안 함), 500행 묶음마다 읽기 → 연결 없이 채점 → 쓰기, 쓰기는 아직 pending이고 더 새 점수가 없는
  행만. upsert도 `scored_at`·`eligibility='eligible'`을 쓴다. 적격이면 `decision_reason`을 지금 제안으로(auto_merge → manual_review),
  아니면 그대로.
- migration: 표에 jsonb 열이 없어 `ops.dedup_review_queue`에 `scored_at timestamptz`·`eligibility text`(+CHECK)를 더했다.
  번호 **468은 임시**(2차 체인 463~467 뒤) — 지금은 `down_revision = 462`, 그 체인이 머지되면 rebase해 down_revision과
  receipt head CHECK를 고친다. 상수 없는 ADD COLUMN·CHECK 한 번 훑기(약 1만 행), `lock_timeout` 1 s. backfill 없음(NULL =
  기록 전 점수, 첫 refresh가 채운다).
- 관리자: 목록·상세 API에 `scored_at`·`eligibility`, 목록 `eligibility` 반복 필터(admin OpenAPI만 — user·service 불변, admin
  types 재생성). UI 점수 칸 적격성 배지·채점 시각, 필터 "적격성", 상세 점수 줄.
- prod 읽기 전용 실측(새 SQL을 API 컨테이너에서): F1 0(0.2 s), F4 판정 대상 7,578/전체 9,115, F7 31(종전 규칙 32), 재채점
  분류 예상 적격 7,438(이름 규칙 115 포함)·Feature 비활성 1,537·문턱 미달 20·선형 겹침 120. 묶음 읽기 약 0.34 s(19묶음).
- 시험(실 PostGIS): F1 셋 제외·진짜 고아 유지, F4 비활성 쌍 제외·metadata, F7 은퇴 쌍 제외, refresh → 재채점(다시 내보낸 행
  불변·판정된 행 불변·경계 뒤 행 불변·2행 묶음·재실행 0), 읽기와 쓰기 사이 판정된 행 건너뜀, EXPLAIN(적격성 필터 인덱스),
  head-schema 재생성. runbook `dedup-review-rescore.md`(기존 32건: 북카페 쌍 대부분 병합, `다시서점`·`더샵갤러리` 거절).
- 관리자 e2e(소유자 지시 — CI job 없음): `e2e/dedup-reviews-actions.spec.ts`에 적격성 배지(문턱 미달·Feature 비활성 표시,
  적격·미판정은 배지 없음)·필터(`eligibility` param, 한글 옵션)·상세 채점 시각/현재 적격성 3건을 더하고, WSL 컨테이너
  (node 26.13.1 + Playwright 1.65, 메모리 6 GB, 빌드한 next start + 일회용 자격)에서 파일 단위로 실제 실행했다. 첫 실행에서
  필터 시험이 "전체로 돌아가면 같은 query key 캐시를 다시 쓴다"를 놓쳐 실패 → 단언을 첫 요청·화면 기준으로 고쳤다.
- 후속: `T-DEDUP-RESCORE-DEPLOY`(배포 뒤 기대값 확인), `T-DEDUP-F7-BACKLOG`(32건 관리자 판정).

## 2026-11-30 — 두루누비(#1586) 적대 리뷰 2건 반영

- [High] GPX 일시 실패·선/원천 거리 모순으로 bundle을 못 만든 코스가 snapshot에서 빠져 은퇴하던 결함: fetcher가 실패 코스도
  선 없이(`gpx_failed`) 내고, asset이 "원천 목록 − 적재"를 `retained_source_entity_ids`로 넘긴다(main의 주소 검증 drop과 같은
  장치, #1584 공용 배선). 반대 동작을 고정하던 `test_gpx_failures_within_ten_percent_drop_only_those_courses`를 고쳤다.
- [Medium] 목록 원문 `totalCount` 필수(provider는 없으면 받은 행 수로 채운다)·부재 은퇴 급감 가드(직전 대비 20%).
- [Med-Low] GPX 파일마다 `asyncio.wait_for` 60초, job run 상한 1시간 — `FeatureLoadScheduleSpec.hard_runtime_seconds`(새 칸).
  `max_runtime_seconds`는 "freshness 민감 = pool 밖" 분류이기도 해서(`test_geo_heavy_assets_declare_the_pool`) pool 안 적재의
  짧은 상한을 따로 둔다.
- [Low] cron `45 4 6 * *`(관광지 매일 적재와 같은 분) → `35 5 6 * *`. `crsTotlRqrmHour` 분/km 가드(걷기 5~60·자전거 1~20, 밖이면
  싣지 않고 `payload.source_duration_rejected`). kill switch·장부 소진·403·쿼터·급감은 `allow_retries=False`.
- provider 핀 `ec5df89`(PR#25 브랜치 head — main 핀 `372b507`의 PR#24 `detailImage2` 수정을 되돌리는 회귀) → `4074e2b`(PR#25 머지
  커밋, PR#24 포함). pyproject·ci.yml·provider 표면 manifest·provider-contract.
- migration은 #1585 뒤 임시 465였고, 2026-12-01 #1588 머지(`cfa32dfc`) 뒤 최종 `467_tourapi_durunubi_dataset`
  (`down_revision = 466_tourapi_gocamping_dataset`, receipt head CHECK에 460~467 모두)으로 재체인. head-schema·graph·
  forward-only·OpenAPI·types·계약 지문은 다시 생성. 합산 기대값: provider handler 32 → 33, fetcher 계수 43 → 44.
  재체인으로 admin frontend는 재생성 types 말고 바뀐 것이 없어 아래 e2e 결과를 그대로 쓴다.
- admin e2e(live, 소유자 지시 2026-11-30): 세 PR의 admin frontend 변경은 재생성 `src/api/types.ts`뿐이다(소스 변경 없음).
  WSL 격리 스택(PostGIS 2g·당시 임시 head 465 + 고캠핑·두루누비 fixture·관광사진 시드, API local-dev, UI 이미지 1.5g)에서 Playwright
  v1.64.1 컨테이너(3g, worker 1)로 파일별 실행: 새 `tourapi-extra-services.live.spec.ts` 7/7(데이터셋 그리드 두 행, 고캠핑·두루누비
  fixture 미리보기, 두루누비 Route 패널 `walking_course`·`cycling_course`, 휴장 캠핑장 active·`manage_status`, 공개 상세 관광사진
  제1유형·같은 이름 음식점 제외), `features-detail.live` 49 passed·210 skipped(표본 kind 없음), `features-list.live` 323 passed·
  8 failed(페이지 넘김 — 시드 8건뿐이라 '다음'이 비활성, prod 1.09M 전제의 데이터 부족).

## 2026-11-30 — TourAPI 고캠핑(#1585) 적대 리뷰 2건 반영

- [Medium] dedup 범주 하위코드 어긋남: 고캠핑은 업종이 섞이면 `03060000`, MOIS 야영장업·KNPS 야영장은 `03060100` — 정확
  일치 비교라 같은 캠핑장의 범주 성분이 0이었다(상한 0.80). `core.scoring.DEDUP_CATEGORY_FAMILIES=("0306",)`를
  `category_similarity` 한 곳에서 접어 큐 적재·F7 점수 회귀 감시·수동 dedup이 같은 식을 본다(F7은 점수 하락만 세므로 기존
  행에 거짓 경보 없음). 같은 범주라 이름만 같아도 0.65가 되어 고캠핑·TourAPI 레포츠 캠핑장 쌍에 `max_distance_m=300`.
- [Medium-Low] 휴장 은퇴: 운영·휴장을 싣고 `facility_info.manage_status`(원문)·`rest_days` 맨 앞 "현재 휴장"으로 남긴다. 폐업·
  빈 값·모르는 값만 부재 은퇴. 근거(ADR-130 결정 10 개정): 휴장은 원천이 기간과 함께 주는 일시 상태 — 은퇴하면 계절 휴장
  캠핑장이 해마다 사라졌다 나타나며 검색·큐레이션·dedup 검토가 끊기고 휴장 안내를 낼 자리가 없다.
- [Low] kill switch·장부 소진·403·쿼터·급감은 `Failure(allow_retries=False)`(#1584 공용 헬퍼), 부재 은퇴 급감 가드 적용.
- 실 DB 시험(`test_tourapi_gocamping_load`): 운영 → 휴장(+업종 변경으로 분류 03060100 → 03060000) → 운영이 같은 Feature·
  active, 폐업 → 은퇴 → 복귀가 같은 Feature, 0306 dedup 쌍(범주 성분 1.0)·반경 밖 동명 제외.
- migration은 #1584 뒤 임시 464였고, 2026-12-01 #1588 머지(`cfa32dfc`) 뒤 최종 `466_tourapi_gocamping_dataset`
  (`down_revision = 465_place_gallery_images`, receipt head CHECK에 460~466 모두)으로 재체인. head-schema·graph·
  forward-only·OpenAPI·types·계약 지문은 다시 생성. 합산 기대값: provider handler 31 → 32, fetcher 계수 42 → 43, 반경
  dedup 쌍 8 → 15(#1588 표준데이터 쌍 넷 + 캠핑장 0306 쌍 일곱).
- 문서 크기: 재체인 뒤 이 파일이 226,503 bytes로 220 KiB(225,280) 상한을 넘었다(CI
  `test_every_docs_markdown_stays_within_readable_limit`). tasks-rule §8대로 가장 오래된 완전한 절 6개(2026-11-18~19
  T-READ-01·03·04·09·10, 운영 회전 t1118a·t1118e, 16,229 bytes)를 `archive/journal-2026-11c.md`로 원문 그대로 옮기고
  자리에 안내 절을 남겼다. 바이트 보존은 상대 링크 재기준(`reports/…` → `../reports/…`)을 되돌린 본문이 옮기기 전과
  같은지로 검산했다.

## 2026-11-30 — TourAPI 부가 서비스 1/3(관광사진·공용 기반) 적대 리뷰 2건 반영(#1584)

- rebase: #1590(반려동물 op 제거) 뒤로 — `settings.py` 예산 validator 목록에 pet 없음 확인, 생성물(OpenAPI·types·지문)은
  손 병합 없이 재생성. migration 번호는 머지 순서(#1589 → #1588 → #1587 → 이 PR)로 앞 PR 머지 뒤 정한다 — 본문·문서는
  revision을 이름(`place_gallery_images`)으로 부르고, receipt head CHECK는 직전 집합 + `revision`으로 만든다.
- [High] 매칭 후보 분류 제한: 후보 CTE가 분류 `01`(관광)·`0303`(자연휴양림)만 본다 — 같은 이름 MOIS 음식점·숙박업소가
  300 m 안 "같은 장소"로 관광사진을 받던 결함. 실 DB 시험(계곡 + 바로 옆 음식점·모텔·펜션 → 계곡에만, 음식점 제목은
  후보 없음, 휴양림은 붙음).
- [Medium] 잘린 목록: 원문 `totalCount` 필수(`tourapi_declared_total_count` — provider는 없으면 받은 행 수로 채운다).
  급감 가드 `core.snapshot_shrink`(직전 20건 이상에서 20% 넘게 줄면 거부): 관광사진은 표 교체 직전 지금 행 수 대비, 고캠핑·
  두루누비가 쓸 부재 은퇴 가드는 `load_authoritative_feature_snapshot(absent_retire_guard=…)`(같은 transaction 되감기).
  override는 run tag `kor_travel_map.allow_snapshot_shrink=true`.
- [Medium] 읽기 kill switch: api env `KOR_TRAVEL_MAP_TOURAPI_PHOTO_GALLERY_PUBLIC_ENABLED`(기본 true) — 끄면 공개 상세가 표를
  읽지 않고 갤러리를 빼며 place ETag에 `gallery-images-off-v1` 판(국가유산 유형 미확인 이미지와 같은 패턴). Manager 배선은
  별도.
- [Low-Med] 후보 CTE를 분류·이름 접기 키로 거른 뒤 구체화(공개 place 전부 구체화 → 디스크 spill 방지).
- [Low] 같은 사진 접기: TourAPI CMS `cms/resource/<nn>/<id>_imageN_M.*`·`cms2/website/<nn>/<id>.*`를 CMS id로 접는다
  (place 안 갤러리끼리·원천 이미지와 갤러리 사이). 그 밖은 scheme·호스트 대소문자만 무시.
- [Low] 재시도로 낫지 않는 실패(kill switch·장부 소진·403/인증·쿼터·급감)는 `Failure(allow_retries=False)` —
  `tourapi_extra_service_failure` 공용(고캠핑·두루누비 PR도 쓴다).
- 공용 배선: `_load`·`load_feature_bundles_for_dagster`에 `retained_source_entity_ids`(원천에 있었지만 이번에 bundle로 만들지
  못한 entity — 부재 은퇴 제외)·`absent_retire_guard`.
- 최종 재번호(2026-12-01, #1588 머지 `cfa32dfc` 뒤): `465_place_gallery_images`(`down_revision =
  464_park_village_datasets`), receipt head CHECK에 460~465 모두. head-schema·graph·forward-only·OpenAPI·types·계약
  지문은 main 위에서 다시 생성(손 병합 없음). #1587·#1588 머지로 fetcher 계수 기대값 41 → 42.

## 2026-11-30 — 표준데이터 도시공원·체험마을(ADR-132, #1588) 적대 리뷰 2인 반영·464 재번호

- 첫 판(2026-11-29): 공개 파일 길에 도시공원·체험마을 dataset을 더하고 관광지 지정 속성을 싣는 PR. provider
  `python-datagokr-api` PR#26(머지 `52d108a`, PR head `c62a335`과 트리 동일 — 핀 넷 갱신). 체육시설 15096288은 공개
  파일이 없어 넣지 않음.
- 소유자 결정(2026-11-30): 어린이공원·소공원·묘지공원 제외. 실데이터(포털 2026-11-30, 18,376행) 공원구분 16값 중
  제외 셋 12,367행, 적재 6,009행(근린 4,019·기타 632+`기타(…)` 4·문화 482·수변 395·체육 263·역사 200·도시농업 8·
  복합 3·가로 3). 표는 ADR-132 결정 2.
- [높음] 체험마을 은퇴 급감 가드 없음 → 공용 가드(`standard_snapshot_guards`): DB 직전 활성 원본과 비교해 부재 10%
  초과 또는 직전 활성 5개 이상 기관(기관코드, 없으면 `INSTT_NM`)의 통째 부재면 은퇴·적재 없이 `Failure(allow_retries=
  False)`. 기관 이름이 바뀌어도 entity가 남으면 빠진 것이 아니다. 상한 env `KOR_TRAVEL_MAP_STANDARD_RETIRE_MAX_ABSENT_RATIO`.
- [중상] 도시공원: 은퇴 추가(fetcher가 전량을 들고 있고 TourAPI 1.9만도 은퇴 — batch 적재를 전량 `_load`로). 자연키는
  후보를 실데이터로 쟀다: 관리번호 단독 오병합 75키, 기관코드+번호 오병합 11·분열 234쌍, 이름 줄기 오병합 1 →
  `관리번호::공원명` 유지(오병합 0·분열 2), 이름은 NFKC 한글·영숫자만으로 표기 차이를 지운다. 같은 키 500 m 초과는
  `::지번`으로 가른다(전체 6키, 적재 대상 0).
- [중간] 체험마을 키가 다른 행 존재에 따라 바뀜 → 고정 목록(중구·동구·서구·남구·북구·강서구·고성군)이면 늘
  `::시도 계열`(`sido_family`, 시도 개편에 불변), 세종 `없음` → `::세종`.
- [중간] 같은 좌표 공유: 키 3개 이상이 나누는 좌표는 대표점(공원 40곳·142행, 기장 정관·평택 청북 등 지번이 다른 공원
  다섯이 한 점) → 주소 정지오코딩, 못 바꾸면 `coord_precision_digits=3`. 2행(236쌍)은 같은 공원 중복이 많아 제외.
- [중간] ADR-133 문구: "master는 표준데이터(35 > 30)" → 병합 master는 우선순위로 고르지만 base는 먼저 붙은 TourAPI가
  대표로 쓰고 `park_se` 등은 보조 관측(maintenance·ADR).
- [낮음~중간] 같은 dataset 중복(이름 같고 50 m) sibling scope(공원 49쌍) — sibling refresh에 격자 blocking·match. 0 값
  (면적·수용·주차)은 "모름". 체험마을 홈페이지는 `http_url` → `urls.homepage`(평면 키 제거), 나머지 평면 키의 typed
  이전은 `T-STD-TYPED-DETAIL`(보조 관측 공개 계약 뒤). 이용허락범위 "제한 없음"·공공누리 표시 없음(포털 화면 확인).
  시험 행은 규칙(법인 표기·업종 접미사·`테스트` 문구)으로 거르고 수를 metadata에(실측 "미디어코어시스템즈" 1행).
  대표자명은 fetcher가 모델 필드·원문 raw에서 지운다(`without_representative_name`).
- [운영] 좌표 결측 가드(정지오코딩 수요 max(50, 5%)). 새 env는 은퇴 가드 상한 하나(kill switch 둘은 첫 판) — Manager
  배선은 별도.
- 머지 순서(#1589 ADR-133 462 → #1587 위키백과 463)에 따라 migration `462_park_village_datasets` →
  **`464_park_village_datasets`**(`down_revision = 463_place_wikipedia_matches`, receipt CHECK에 462·463·464 모두),
  head-schema·graph·forward-only 재생성. #1587 머지로 fetcher 계수 기대값 39 → 41.
- 시험: unit(공원 필터·키·분리·대표점·0 값·시험 행·마을 키·홈페이지·대표자명), dagster(가드·필터 metadata·fetcher 차단),
  실제 DB(`tests/integration/test_standard_parks_villages_load.py` — 마을 기관 통째 부재·부재 비율 거부 후 무변화, 작은
  부재만 은퇴, 공원 필터·재분류 은퇴, 키 안정, 시험 행·대표자명 DB 부재).
- admin e2e(CI job 없음 — WSL 컨테이너에서 빌드한 frontend에 Playwright 1.65 파일 단위): `ops-datasets`에 464 시드 두
  dataset(도시공원·농어촌체험휴양마을) 그리드 행·상세 라벨 시나리오를 더했다. ops-datasets 49·ops-pipeline 76 통과.
- 2차 리뷰 2인 "머지 가능". 잔여 Low 4건(철회 entity 재부재, 기관 부재 검사 해제 조건, 먼 거리 분할 키 index 의존, 시군구
  개칭 re-key)은 `T-STD-REVIEW-LOWS`로 등록만. 그중 실패 문구는 바로 고쳤다 — 기관 부재로 멈출 때 "비율 상한을 올려도
  풀리지 않고 `…_RETIRE_MAX_ABSENT_RATIO=1.0`일 때만 꺼진다"를 말한다(dagster 단위 시험). #1583 머지 뒤 main 위 리베이스.

## 2026-11-30 — 해양수산부 해수욕장 안내(ADR-129, #1583): 버리던 필드를 typed로, 리뷰 2인 반영

- 원천은 이미 붙어 있었다(`khoa_beaches`, 월간, prod 275건). 폭·총연장(포털 명세 단위 m)·특징·관련 사이트·비상연락처를
  `visitor_info.beach`(`mof_beach`)로 싣고 표시 이름에 "해수욕장"(시도 무관 — 강원 최근접 TourAPI 이름 해변 64·해수욕장 20,
  일괄 개명 고시 없음). 변환 판 `map_projection`으로 275건 재기록, 판은 지문 시험이 강제한다.
- 리뷰: 공개 view가 대표 원천 원문 대체 조회로 "없음"·0.0을 되살렸다 → 대표가 해양수산부면 원문을 읽지 않는다(실제 변환기
  저장값으로 router 시험). 병합 설명 정정 — 병합 1건의 대표는 해양수산부(ADR-133 먼저 붙은 연결), base가 TourAPI 값인 것은
  ADR-133 전 마지막 쓰기 결과이고 "TourAPI 30 > khoa 25"는 남길 행 선정뿐이다(11-29 판의 원인 서술 대체). 해수욕장 쌍 병합
  보류 runbook, PinVi user·admin 재vendor는 회전보다 먼저.
- #1590 위 리베이스: `PetPolicy` 루프 제거·`beach` 루프 유지, OpenAPI·types·지문은 main 위 재생성(maxItems 16 → 17).
- DB 시험 `test_mof_beach_representative_source.py`(비대표 → 보조 관측만, 대표 → loser claim fan-out으로 master 이름) —
  #1589(ADR-133) 머지 뒤 main 위로 다시 리베이스해 실제 PG에서 돈다.
- admin e2e(CI job 없음 — WSL 컨테이너에서 빌드한 frontend에 Playwright 1.65 파일 단위 실행): `feature-detail`에 해양수산부
  해수욕장 상세(일반 패널 + raw `detail`의 `visitor_info.beach`, 재생성 스키마 바인딩) 시나리오를 더했다. feature-detail 6·
  feature-detail-sections 7·features-new 5·dedup-reviews-actions 17·ops-datasets 48 통과.

## 2026-11-30 — 위키백과 보조 안내(ADR-131) 적대 리뷰 2인 반영·#1589 위 rebase (#1587)

- 배경: 2026-11-29 첫 구현(소유자 요청 "장소 상세 정보 원천에 위키백과를 추가", "PyPI Wikipedia-API를 쓰고 새
  `python-wikimedia-api` 저장소는 만들지 않는다")에 적대 리뷰 2건. 소유자 결정 2026-11-30: 내부 테스트 단계는 소량 수동
  실행만, schedule STOPPED, 표본 감사 뒤에 켠다. #1590·#1589(ADR-133, 462) 위로 rebase — migration은 임시로
  `463_place_wikipedia_matches`(`down_revision=462_representative_base_writes`). #1588(463)이 먼저 머지되면 464로 재번호.
- High — 오류 본문: 라이브러리 `geosearch`가 HTTP 200 `error` 본문을 "후보 0건"으로 읽어 matched·요약을 지웠다. httpx
  `event_hooks`로 `/w/api.php`의 `error` 본문을 예외로 바꾸고(라이브러리·직접 호출 모두), `maxlag`·`ratelimited`·429는
  `Retry-After`를 자르지 않고 지킨다(옛 60초 자르기 제거, 15분 넘으면 run 중단 — Robot policy). 재시도는 한곳
  (`_WikimediaUpstream`, 라이브러리 `max_retries=0`), 연속 실패 5번이면 run 중단, 실패한 장소는 저장값 유지. matched 강등은
  같은 입력에서 두 번 연속 관측해야 하고(`demotion_observed_at`), 빈 도입부도 두 번 관측해야 지운다. 삭제는 확정 관측이라
  바로 지운다.
- High — M-1 형제 문서: Jaro-Winkler 0.95가 '44호분'↔'45호분'·'동삼층석탑'↔'서삼층석탑'을 붙였다. 규칙 v2는 **정규화 후
  정확 일치**(제목·label·alias) 또는 식별자 일치만 채택한다 — 형제를 가르는 낱말은 열린 집합이라 거부 목록은 늘 늦다.
  괄호 꼬리 숫자·한정어가 다르면 정확 일치여도 거부(`고분 (44호분)`↔`고분 (45호분)`). 형제 차이 라벨은 감사 근거로 남긴다.
- High — M-2 QID 충돌: 기존 보유자가 무조건 이기던 규칙을 판정 강도(식별자 > 정확)로, 같으면 둘 다
  `ambiguous(qid_conflict)`. 충돌 행은 노린 QID를 남기고, 놓으면 상대에 재판정 요청.
- Medium — M-3 차단 표 `place_wikipedia_blocks`(판정·기록·공개 읽기 셋이 지킴, 넣기는 runbook SQL). M-4 공개 읽기에 규칙
  판·대상 범위 join·판정 때 이름 = 지금 이름·차단 필터, 입력 지문이 바뀐 장소를 최우선 재판정. M-5 매 run matched 전부를
  50개씩 `prop=info|revisions`로 확인, 48시간(24~72) 안 된 판은 받지 않음, 삭제·묵은 넘겨주기는 요약 제거·재판정 요청, 받는
  사이 판이 바뀌면 옛 요약 유지. M-6 `visitor_info_supplements` 항목을 `source` 판별 union으로
  (`WikipediaVisitorSupplement`·`ProviderVisitorSupplement` — ADR-133 결정 3). M-7 출처 문구에 변경 표시. M-8 공개는
  식별자·정확 일치만, 판정 방법은 공개 필드로 내지 않음(ADR-131 §2 근거).
- 운영: constraints에 `httpx==0.28.1`·`tenacity==9.1.4`·`click==8.5.0`, pool `kor_travel_map.wikipedia`, 호출 간격 하한 0.2,
  UA 설정값(이메일 거부), `_client`는 `finally`에서 닫음, Wikidata `Retry-After` 상한 제거, 내부 테스트 기본값(예산 1,000·
  미매칭 재판정 180일·matched 재판정 없음), jsonb 크기 CHECK(64 KiB), `source_url` 호스트 CHECK. 공유 규칙 값은
  `core/wikipedia_match.py`로(infra → providers 역방향 import 회피).
- 시험: unit 매칭 48건(형제 이름·괄호 형제·별칭 정확 일치·차단·강도·판 상태 파싱·신선도 분류·호스트), Dagster 24건(오류
  본문·maxlag 정확 대기·429 120초·15분 초과 중단·연속 실패 중단과 두 client 닫기·신선도 분기·50개 묶음·느린 응답 5초·
  우선순위·pool), api 6건(판별 union·provider 항목), 실제 DB 12건(두 번 관측·입력 변경 즉시·QID 충돌 강도·차단·신선도·읽기
  필터·CHECK·prune/purge, run 전체 2건 — 오류 본문 무삭제·두 번 관측 강등, 삭제·넘겨주기·판 경쟁·새 판).
- 검증: python:3.13-slim(ruff 0.17.6·mypy --strict 3패키지·lint-imports·pytest), PostGIS 18 testcontainers, head-schema 재생성,
  OpenAPI·admin/user-client types·계약 지문 재생성.

## 2026-11-29 — 위키백과 보조 안내(ADR-131, 내부 테스트 단계) 첫 구현

- 설계 중 공개 API 소량 호출(인증 없음, 일반 UA, 총 13건): Wikidata 속성 검색 4·P14061 정의 1·`wbgetclaims` 1·
  `haswbstatement` 검색 1(0건), WDQS SPARQL 1(60초 timeout — 타일 질의 방식을 버린 근거), 숭례문 geosearch·
  wbgetentities·info·extracts 각 1(→ Dagster 시험 fixture). 확인 사실: P14061은 항목에 거의 쓰이지 않고(숭례문 Q465345·
  예시 Q482423 값 없음), TourAPI contentid용 Wikidata 속성은 없다 — 식별자 검색 호출은 두지 않았다.

## 2026-11-30 — ADR-133(#1589) 적대 리뷰 2인 반영 — drain poison pill·비활성 대표·배포 잠금·섞인 1건

- 판정 "조건부 머지 가능"·"고친 뒤 머지". 머지 전 필수 7건 + Low 2건을 같은 브랜치에 반영, 후속 4건은 등록만.
- M1/D2 poison pill: drain이 항목 하나의 예외로 writer transaction 전체를 되돌려 이후 모든 적재·병합이 같은 항목에서
  실패할 수 있었다. 항목마다 `BEGIN … EXCEPTION WHEN OTHERS` 서브트랜잭션, 실패는 대기 행에 `attempts`·`last_error`
  (SQLSTATE+메시지)·`last_failed_at`(CHECK로 셋이 함께), 5회면 보류·하루 뒤 재시도. 취소(statement timeout)는 잡지 않는다.
  재투영은 P(재진입) → Feature 행 `FOR UPDATE` → revision 읽기. procedure OUT이 `o_reprojected·o_skipped·o_failed`로 늘었다.
  queue trigger는 `DO NOTHING` 그대로 — 잠긴 행을 갱신하려 기다리면 trigger를 부른 쓰기와 drain이 서로 기다린다.
  provider patch gate 앞에 registry 검증(쓰기 루프와 같은 조건·오류)을 넣어 비대표의 잘못된 payload가 보조 관측에 쌓이지
  않게 했다. 실제 PG 시험: 없는 parent를 가리키는 관측(23503)·registry에서 퇴역한 path(23514)가 그 항목만 남기고 같은 drain의
  다른 항목은 재투영·writer commit 정상, 고친 뒤 재시도 성공, 비대표 관측의 미등록 path 거부.
- M2 비활성 대표: 규칙 정렬을 `(withdrawn_at IS NOT NULL OR NOT is_active)`로(461 master 보호와 같은 판정),
  `provider_datasets` `AFTER UPDATE OF is_active` trigger 추가. notice 종료 시각은 `_write_notice_end_time`으로 분리해 보조
  관측으로 가면 WARNING + `NoticeReconcileResult.end_time_unapplied`(오류로 끝내면 scope의 모든 notice 적재가 매번 되돌아가
  poison이 된다 — 보고를 택했다). 시험: 비활성 → 살아 있는 원천이 대표·재투영, 재활성 → 복귀; 종료 시각이 살아 있는 대표
  명의로 base에 닿음; 살아 있는 primary가 없을 때 False 보고.
- D1/L1 배포 문서·잠금: docstring의 "뜨거운 표 잠금 없음"은 틀렸다(FK가 `source_links` SHARE ROW EXCLUSIVE, view 교체가
  ACCESS EXCLUSIVE, P advisory, trigger 단계 SHARE ROW EXCLUSIVE). 실제 순서로 다시 썼고, P를 migration 맨 앞에서 잡고, 459와
  같은 "잠금 뒤 따라잡기"(정리 셋 재실행)를 넣었다. `lock_timeout` 1 s → 5 s: SHARE ROW EXCLUSIVE는 autovacuum의 SHARE UPDATE
  EXCLUSIVE와 충돌하고, 일반 autovacuum은 기다리는 쪽의 교착 검사(`deadlock_timeout` 1 s) 때 취소되는데 1 s 상한은 그 검사와
  같은 시각이라 취소 대신 실패할 수 있다. ADR-133에 "배포" 절(Manager one-shot·full writer drain·anti-wraparound 확인·기대
  NOTICE). resume·acceptance의 "462 자동 적용"을 정정했다.
- D3/L3 섞인 1건: 판정식에 `source_links` join(ADR "확인" 첫 질의와 같게)·다중 primary 한정. 정리는 섞인 Feature를 대기열에
  넣고 같은 drain으로(실패 격리). prod 1건(해수욕장)은 대표 원천의 base 행을 TourAPI가 전부 덮었고 다른 Feature에도 없어
  donor가 없다 — record 원문에서 field를 다시 만드는 것은 Python 변환이라 SQL로 불가. `NOTICE`로 수를 남기고 CHANGELOG·
  acceptance의 "다시 투영한다/0건"을 "배포 직후 1, #1583 적재 뒤 0"으로 고쳤다. 같은 위상의 migration 시험 추가(462 뒤 base
  그대로·B는 보조 관측, A의 다음 patch가 base를 A로·B 보존).
- D6: runtime drain EXECUTE를 migration에서 직접 GRANT(457·458과 같은 이유 — 조정기 전 42501).
- D4 관측: `FeatureLoadResult`·Dagster metadata에 `secondary_observed`(보조 관측으로 간 쓰기 — `features_updated`에서 뺌)·
  `base_reprojected`·`base_reprojection_skipped`·`base_reprojection_failed`. drain 호출부 5곳은 caller 이름으로 로그(실패면
  WARNING). runbook `docs/runbooks/representative-source-base.md`("왜 이 field가 안 바뀌나").
- 계약 문구: CHANGELOG "공개 API·OpenAPI 변경 없음" → "스키마 불변, 응답 값 변경 있음"(대표 값·철회/비활성 교체·병합 때
  master 값 변화). PinVi 재vendor 불필요.
- L2: 비대표로 보조 관측에 간 행(stale 분기 포함)은 지오코딩 스탬프·override geo finding을 남기지 않는다. L4/D5: 철회·dataset
  trigger, 정리의 대표 재계산·섞인 base 판정을 primary 2개 이상 Feature로 좁혔다(채우기는 이미 그랬다).
- 후속 등록: `T-REPSRC-F11`·`T-REPSRC-QUEUE-AGE`·`T-REPSRC-ADMIN-PROVENANCE`·`T-REPSRC-FANOUT-BATCH`. 2차 PR rebase 순서는
  PR 본문 끝(#1583 → #1588 463 → #1587 464 → #1584·#1585·#1586 465~467).

## 2026-11-30 — TourAPI 반려동물 op 제거(ADR-126 개정, 소유자 결정)

- 소유자 결정: TourAPI 반려동물 동반여행(`KorPetTourService2` 목록 `areaBasedList2`·상세 `detailPetTour2`)을 쓰지 않는다
  (활용신청 안 함). prod 관광지 run이 매번 목록 403 `SERVICE_KEY_IS_NOT_REGISTERED_ERROR`로 "이번 run은 pet를 받지 않는다"였다.
- 설계: 예산 0이 아니라 경로째 제거 — op Literal·`TOURAPI_DETAIL_OPS`·`TOURAPI_PET_FIELDS`·`_tourapi_pet`·fetcher 분기·
  목록 호출(`_MEMBER_SERVICE_BY_OP`)·설정 `visitkorea_detail_pet_daily_budget`. 공개 계약은 "필드 유지(항상 비어 있음,
  deprecated)" 대신 **제거**를 택했다: 값이 다시 생길 경로를 소유자가 닫았고 서비스 전 단계라 파괴적 변경이 허용되며
  (단일 정본·단순성), prod 저장값이 없고, PinVi 런타임은 키 부재를 `None`으로 읽어 **런타임은** 배포 순서와 무관하게
  깨지지 않는다(회전 순서는 아래 PinVi 줄).
  `pet_note`(소개정보 한 줄)는 다른 op이라 남는다. 근거·비교는 ADR-126 개정 2026-11-30.
- 옛 저장값: `raw_data` 상세 묶음은 아는 op만 잇고 싣는다(다음 관광지 적재에서 hash가 바뀌어 다시 쓰인다 — 원천 소유).
  저장 `visitor_info`의 `pet_policy`·`freshness` `pet`·잘림 `pet_policy`는 모델이 읽을 때 버린다(`extra="forbid"`라 남기면
  공개 상세의 방문 안내 전체가 `null`). migration 없음.
- 계약: OpenAPI user·admin 재생성(service 불변), admin·user-client types, user-client alias `PetPolicy` 제거, openapi-diff
  (schema·enum 변경 줄)·consumer-rollout pending 지문 재고정. Manager compose에 `KOR_TRAVEL_MAP_VISITKOREA_DETAIL_PET_DAILY_BUDGET`
  배선이 남아 있다(`.env.example`·`docker-compose.yml` dagster code-server) — 무시되지만 Manager 쪽 정리 대상.
- PinVi 짝 PR #825: `VisitGuide.pet_policy`·반려동물 배지·소비 필드 핀(`_CONSUMED_FIELD_CONTRACTS`) 제거(M05 pair 계약은
  그대로, `pet_note` 표 줄 유지). 회전 순서: Map 머지 → PinVi user·admin exact 재vendor PR 머지(다른 Map PR들과 한 회차) →
  회전. #1590 이후 Map과 재vendor 전 PinVi 조합은 rotation-preflight에서 실패한다.
- 리뷰 후속(같은 PR): openapi-diff에 `truncated_fields` maxItems 17 → 16을 적고 지문 재고정. 읽기 shim
  `_without_retired_pet`은 유지하고 제거를 `T-PET-SHIM-REMOVE`로 등록(prod `source_records.raw_data->'tourapi_detail_ops' ?
  'pet'`·`visitor_info ? 'pet_policy'` 0건 확인 뒤). Manager PET env 정리는 외부 추적.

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

## 2026-11-29 — 국가유산 장소 이미지: 공공누리 유형 미확인 목록(ADR-126 개정, 내부 테스트 단계)

- 소유자 결정(원문 "테스트용이니 이미지까지 담아"): `imageNuri` 코드표가 확인되지 않았지만 내부 테스트 단계 한정으로
  국가유산 이미지를 담는다. 정식 공개 전 국가유산청 질의(코드표·원본 URL 직접 표시 허용) 회신으로 재검토, 그 전 공개 시
  `KOR_TRAVEL_MAP_ALLOW_UNVERIFIED_HERITAGE_IMAGES=false`.
- 설계: 확인된 `images`(`ContentLicense` 필수)와 **섞지 않고** 새 목록 `PlaceVisitorInfo.unverified_images`
  (`UnverifiedPlaceImage` — url·caption·attribution·`source_license_code`=`imageNuri` 원값, 변경·상업 허용은 상수 false).
  `kogl_type=None` 같은 상태를 `images`에 넣으면 그 목록의 "유형 확인" 불변식이 깨지고 새 상태를 모르는 소비자가 그대로
  그린다. 별도 필드는 모르는 소비자가 무시한다(fail-closed가 구조로 남는다) — 공개 계약도 additive.
- 원천: provider `python-krheritage-api` PR#13(0.1.2) typed `search.images()` — live 응답은 이미지 전부를 `<item>` 하나에
  `sn`/`imageNuri`/`imageUrl`/`ccimDesc` 반복으로 담아 provider가 문서 순서로 행을 복원한다. fixture 녹화에 keyless 공개
  endpoint를 1회 실호출했다(숭례문 28장; 코드 `A/F`·`B/F`·`C/F`·`D/F`; 호스트 `www.khs.go.kr`, `http` URL — https 200·
  http→https 302). 핀 `e1b346f` → `1dd6702`, provider 표면 manifest·provider-contract §12 갱신.
- 적재: 설정이 켜져 있으면 `fetch_krheritage_items`가 상세마다 `search.images`를 1콜 더 부르고(계수·재시도 경계 동일;
  재시도까지 실패하면 경고 후 그 장소만 이미지 없이 — 테스트용 이미지가 국가유산 적재 전체를 막지 않게), 변환은 대표
  이미지(`imageUrl`) 먼저 + 응답 문서 순서(중복 URL 한 번, 30장 상한)로 담는다. `file_sources` 업로드 경로는 타지 않는다
  (원본 URL 참조만, 호스트 제한은 소비자 몫). 켜진 적재는 `raw_data["images"]`에 받은 목록을 빈 목록까지 남기고(provider
  기본값이 빈 tuple이라 "받음/안 받음"을 설정에 묶었다 — 대표 이미지만 있는 장소도 켤 때 hash가 바뀐다), 끈 적재는 키가
  없다(옛 payload hash). 이름 상한은 모델(`_CutsLongText`, `truncated_fields`의 `unverified_images`)이 자른다(#1580 규칙).
  라이브러리 변환 기본값은 끔(`include_unverified_images=False`), 적재 asset이 설정을 넘긴다.
- 반영 시점: 국가유산 적재는 월 1회(`15 2 2 * *`) — 켜기·끄기의 저장값 반영은 `feature_place_krheritage_items_job` 수동 run.
  관리자·service-admin 상세는 저장값을 그대로 보인다(감춤은 공개 상세만, ADR 예외).
- 끄기: api가 공개 상세에서 즉시 빈 목록을 내고(읽기 투영, place ETag에 `unverified-images-off-v1` 판), 다음 국가유산
  적재가 저장값에서도 지운다. api·dagster 둘 다 같은 env를 받아야 한다 — Manager compose 배선은 끌 때 필요(기본 true라 켜는
  데는 불필요).
- 계약: OpenAPI user·admin 재생성(service 불변), admin·user-client types, user-client alias `UnverifiedPlaceImage`,
  openapi-diff·consumer-rollout pending 지문 재고정. 배포 순서는 `docs/integration-map.md`대로 Map 머지 → PinVi user·admin
  재vendor → pair 회전(다른 Map PR들과 한 회차).
- 규모: 켜진 뒤 첫 국가유산 적재(`feature_place_krheritage_items_job`)는 이미지가 있는 장소 전부의 payload hash가 바뀐다
  (장소 약 4,291건 재기록 + run당 이미지 API 약 4,300콜 — provider 기본 5 rps면 약 15분 추가).
- 시험: unit `test_place_visitor_info`(순서·대표 이미지·잘못된 URL·30장·스위치·raw), api `test_feature_visitor_info`
  (켜짐 공개·끔 즉시 감춤·ETag digest·기본값), dagster fetcher(기본 이미지 부착·끔 미호출·계수 1+2N), 기존 상세 계수·재시도·
  수집 추적 시험은 이미지를 끄고 그대로.

## 2026-11-29 — dedup refresh가 비교 동안 transaction을 쥐지 않게·정합성 보고가 dedup 실패에 끊기지 않게

- 증상: `consistency_dedup_refresh`가 11-24~28 5일 연속 FAILURE(`refresh_dedup_candidates` 4시도 모두 약 34분째
  `ConnectionDoesNotExistError`). 같은 5일 `ops.feature_consistency_reports`가 한 행도 안 쌓였다(마지막 11-23, F10 도입
  #1563 뒤 보고 0건).
- 원인 1: 쌍·sibling refresh가 읽기 → 순수 Python 비교(O(left×right)) → 큐 upsert를 **한 transaction**에 묶었다. 공용
  Postgres가 11-24 04:40Z 재기동하며 `idle_in_transaction_session_timeout=10min`(command line)이 걸렸고, 10분 넘는 비교
  동안 서버가 연결을 끊어 다음 문장(정본 키 해석 uuid `ANY` 조회)이 죽었다. schedule은 RUNNING, tick 정상.
- 원인 2: `run_consistency_check`(·`refresh_search_prominence`)가 `refresh_dedup_candidates` 출력에 의존해, 그 op가 재시도를
  다 쓰면 의존성 실패로 건너뛰어졌다.
- 수정: client가 읽기 transaction → (연결 없이) 비교 → 쓰기 transaction으로 나눈다. 쓰기 직전 활성·공개·유효가 아닌
  Feature가 든 후보는 버린다(`stale_dropped`, `list_dedup_eligible_feature_ids` — 읽기 SQL의 Feature 자격 조건과 같고 scope
  조건은 다시 보지 않는다). `run_consistency_check`는 dedup 출력 의존을 끊고 step 우선순위로 run의 첫 step이 된다(F4는 이번
  refresh 전 큐 상태). refresh op는 마지막 시도에서 scope 실패를 기록하고 나머지 scope를 계속 돈 뒤 정상 반환하고, 새
  `check_dedup_refresh_outcome` op가 run을 FAILURE로 만든다. 선형 겹침 쌍은 계산이 SQL 안이라 그대로 둔다.
- 적대 리뷰 반영: 결정적 실패 때 refresh 4시도가 약 2시간 반이라 보고를 그 뒤에 두면 3시간 상한에 잘릴 수 있어 독립 첫
  branch로 옮겼다. 보고 행에 dedup 상태를 남기는 일은 스키마 변경이라 `T-CONSISTENCY-DEDUP-STATUS`, 배포 확인은
  `T-DEDUP-REFRESH-DEPLOY`.
- 시험: 단위(사건 순서 — 비교 시 열린 transaction 0, stale 후보 제외, 후보 없으면 쓰기 transaction 없음), dagster 단위(그래프
  구조 — 보고 op 입력 0·첫 실행, 마지막 시도 계속·판정 op 실패, 앞 시도는 재raise), integration(비교 중 pool 대여 0·쓰기 직전
  숨긴 Feature 후보 버림).

## 2026-11-29 — TourAPI detailImage2 전량 실패(subImageYN)·상세 장부 건별 예약

- 증상(prod, 배포 07af97d9, 관광지 run 201d7f7f): `detailImage2`가 전부 `TourApiParseError('TourAPI response did not contain
  response.header')`(예: contentid=126508) → "연속 20회 실패 — 받은 0건까지만 쓴다", 로그 `images: 요청 900 · 수신 0 · 예산 900/900`.
  같은 run의 `detailIntro2`(898/900)·`detailWithTour2`(900/900)는 정상, `detailPetTour2` 403은 서비스키 미등록(별건).
- 원인(실측): n150 Map dagster code-server 컨테이너에서 provider 151ef90과 같은 파라미터로 1회 진단 호출 → HTTP 200,
  `{"responseTime":…,"resultCode":"10","resultMsg":"INVALID_REQUEST_PARAMETER_ERROR(subImageYN)"}`. provider `detail_images()`가
  TourAPI 4.0 v2에서 제거된 `subImageYN`을 기본으로 보냈고, v2 게이트웨이는 파라미터 오류를 `response.header` 봉투가 아닌
  최상위 평면 봉투로 돌려주는데 provider가 그 모양을 parse 오류로 뭉갰다.
- 수정(provider, python-visitkorea-api #24): `sub_image_yn` 인자 제거(`imageYN`만), v2 `detailImage2` operation schema에서
  `sub_image_yn` 제거, 평면 봉투를 결과 코드 표로 분류(10/11 request, 20/30 auth, 22 rate_limit, 01/02/04/05/99 server, 03 빈 페이지).
  Map: 핀 `151ef90` → `2e485ef`(provider PR 브랜치 커밋 — 머지 방식이 SHA를 바꾸면 머지 SHA로 재고정), surface manifest 재생성.
- 예산 낭비: `_tourapi_detail_ops`·`_attach_attraction_details`가 계획 전체를 run 시작 때 `reserve(op, len(plan))`로 한꺼번에
  예약해, 20건 만에 멈춘 images가 그날 900을 다 태웠다. fetcher에 `before_call` 훅을 두고 원천 호출 직전마다 장부에 한 건씩
  예약한다 — 호출했으나 실패한 건(쿼터 소모)은 남고, 멈춘 뒤 부르지 않은 몫은 예약되지 않아 같은 날 다음 run이 쓴다.
- 시험: provider — 실측 평면 봉투 fixture, 코드별 분류, 평면 03·평면 성공, `subImageYN` 미송신, schema. Map — fetcher
  `before_call`이 실제 송신 수만 셈(한도 응답 2건·연속 실패 20건), 멈춘 op의 미사용 예산이 장부에 남지 않고 다음 run이 씀,
  `detailCommon2` 경로도 건별.
- 적대 리뷰 2인 반영: 훅(장부 쓰기) 실패는 그 op을 멈추고 받은 데까지 돌려준다(fail-closed, 받은 상세는 버리지 않음).
  provider 실제 예외(평면 10→request, 30→auth, 22→rate_limit)를 Map 정지 로직에 통과시키는 시험. provider 후속 커밋
  `372b507`(웰니스 `detailImage` 포함 명시 표, hub 선거부, 정수 결과 코드, 33→auth)로 핀 재고정.
- 분류 변경의 부수 효과(의도): provider가 01·02·05와 평면 04·99를 `server`로 분류하므로 Map 목록 호출에서 이들이
  일시 오류(`TRANSIENT_FAILURE_KINDS`)로 run 안 재시도된다. 평면 22는 `rate_limit`이라 상세 op을 즉시 멈춘다.
- 고친 호출 실측: n150 code-server에서 `subImageYN` 없이 contentid=126508 1회 — `resultCode=0000`, item 10건, provider
  파싱 10건. 배포 확인: 2026-11-29 KST 장부 images=900은 이미 소진돼 당일 run은 `images: 요청 0`이 정상, 2026-11-30 04:45
  run부터 `수신 M > 0`.

## 2026-11-29 — 두루누비 걷기·자전거 코스 route(ADR-130 결정 13·14)

- 원천: TourAPI `Durunubi` `courseList`(175)·`routeList` + 코스별 GPX. n150 진단 1회(응답 모양만): 필드는 매뉴얼 v4.1과 같고
  소요시간은 `crsTotlRqrmHour`(분)다 — `python-visitkorea-api` typed 모델은 `crsTotlRti`를 읽어 늘 None이었다(라이브러리
  PR #25에서 수정, GPX `fetch_durunubi_gpx` 추가). GPX는 `www.durunubi.kr`의 GPX 1.1 `trk/trkseg/trkpt`+`ele`.
- 설계: ADR-128 코스 모델 재사용. route_type `walking_course`(기존 상수, 쓰던 원천 없음)·`cycling_course`(신설). 선 = GPX 점
  순서 그대로(조립 없음), 출발점 = 첫 점. 공개 출발/도착은 route_type이 아니라 `payload.course_direction='source_gpx'`로
  정한다(선이 한 줄일 때만) — 같은 `walking_course`가 다른 원천에서 방향 없이 올 수 있어서. 소요시간이 없으면 추정하지
  않는다(18분/km는 자전거에 틀린다). 선 길이가 원천 거리와 모순되면 ADR-128 결정 6 가드로 뺀다.
- 하루 장부: 목록 2호출만 예약(GPX는 data.go.kr가 아니라 세지 않음). 큐 runner는 장부가 없어 목록당 3쪽 상한으로만 묶인다.
- migration `467_tourapi_durunubi_dataset`(카탈로그 행만, 2026-12-01 최종 번호) — 고캠핑(466) 뒤. ADR-130 세 PR은
  번호 충돌을 피하려고 관광사진 → 고캠핑 → 두루누비 한 체인으로 쌓았다(번호는 머지 순서로 정한다).
- 공개 표면: `RouteSummaryOut` 설명만 바뀐다(필드·enum 변화 없음). 코스 소개문은 route payload라 공개되지 않는다(후속).

## 2026-11-29 — TourAPI 고캠핑 캠핑장 place dataset(ADR-130 결정 10~12)

- 원천: `GoCamping/basedList` 전량(3,133 = 1,000행 4호출, 2026-11-29 n150 실호출 1회로 모양 확인 — 값은 모두 문자열,
  필드명은 매뉴얼 v4.1과 같다). `python-visitkorea-api` hub의 원문 행을 그대로 쓴다(핀 변경 없음).
- 설계: dataset `tourapi_gocamping`(migration — 첫 판 460 뒤 463, 2026-12-01 최종
  `466_tourapi_gocamping_dataset`). 운영 중(`manageSttus=운영`)만 싣고, 분류는 `induty`로 0306 안에서 고른다. `visitor_info`
  `source="gocamping"`(소개·운영기간·휴장·부대시설·사이트 수·예약·문의·애완동물·오시는 길), **이미지 없음**(응답·포털에
  이용 조건이 없다 — fail-closed). dedup 쌍 4개(MOIS·MCST·KNPS·TourAPI 캠핑장).
- 장부: Dagster run은 asset이 직접 받으며 호출 직전마다 `gocamping` 장부에 1건 예약(소진이면 부르지 않고 실패). 큐 runner는
  장부가 없어 resource로 받고 페이지 상한 8만 묶는다(ADR-130 결정 1). kill switch `KOR_TRAVEL_MAP_TOURAPI_GOCAMPING_ENABLED`.
- 완전성: `totalCount` 없음·순회 중 변화·빈 목록·고유 수 부족이면 `TourApiGoCampingSnapshotIncomplete`(적재·은퇴 없음).
- 공개 계약: `VisitorInfoSource`에 `gocamping`(additive enum) — user·admin OpenAPI·두 types 재생성, 지문 재고정.
- 시험: unit `test_providers_tourapi_gocamping`(분류 10, 운영 필터, visitor_info, 이미지 없음, 중복·좌표·역지오),
  dagster `test_tourapi_gocamping`(페이지·훅 순서·장부 소진·불완전 4종·kill switch·큐 runner 경로).

## 2026-11-29 — TourAPI 부가 서비스(ADR-130) 1/3: 관광사진 → 장소 이미지 보강

- 배경: 소유자가 TourAPI 부가 서비스 셋(관광사진·고캠핑·두루누비)을 같은 data.go.kr 키에 활용신청했다. n150 Map
  code-server 안에서 서비스별 1회 진단 호출(키·URL 미출력): 셋 다 `resultCode 0000`, 관광사진 `galleryList1` 6,115·고캠핑
  `basedList` 3,133·두루누비 `courseList` 175. 값은 전부 문자열, 필드는 매뉴얼(관광사진 v4.2)과 같다. 두루누비 소요시간은
  `crsTotlRqrmHour`라 provider typed 모델(`crsTotlRti`)이 틀렸다(두루누비 PR에서 라이브러리 수정).
- 라이선스: 포털 본문이 관광사진을 "공공누리 1유형"이라 밝힌다(응답에는 이미지별 필드 없음). 고캠핑·두루누비는 메타데이터
  "이용허락범위 제한 없음"뿐이고 이미지 이용 조건이 없다 → 고캠핑 이미지는 fail-closed.
- 연결 필드 없음: `galContentId`는 갤러리 자체 id, `galContentTypeId`는 늘 17 — TourAPI 장소 contentid와 잇는 필드가 없다.
  그래서 제목 접기 키(검색과 같은 SQL) + 촬영장소 시도·시군구 + 모호성(후보 여럿이면 모두 300 m 안일 때만) + 인물 낱말
  제외로 매칭하고 근거 원문을 `match_evidence`에 남긴다(`gallery-title-region-v1`).
- 저장: Feature 밖 파생 표 `feature.place_gallery_images`(migration 465 — 최종 번호, `feature_search_prominence`와 같은 모양 — FK 없음,
  런타임 권한은 조정기). 원천 소유 `visitor_info`(ADR-126 개정 2)를 건드리지 않고 공개 상세가 `visitor_info.images` 뒤에
  잇는다. 원천 안내가 없으면 `source="tourapi_photo_gallery"` 안내를 만든다(OpenAPI enum 1값 추가). 갤러리가 있는 place만
  ETag에 갤러리 digest.
- 공용 기반(고캠핑·두루누비 PR이 같이 쓴다): ADR-130, 서비스별 kill switch(`KOR_TRAVEL_MAP_TOURAPI_*_ENABLED`)·하루 상한
  (`*_DAILY_BUDGET`, 기본 900), `tourapi_list_call_guard`(원천 호출 직전마다 ADR-126 장부에 1건 예약, #1581 건별 예약과 같은
  셈). 장부가 없는 큐 runner 실행은 막지 않고 fetcher run 페이지 상한으로 묶는다(목록 몇 쪽뿐이라 — ADR-130 결정 1).
- migration 번호: 처음 462(#1575의 461 뒤)였고, 2026-12-01 최종 465(#1589 462·#1587 463·#1588 464 뒤)로 재체인.
- 시험: unit(매칭 경계 — 지역·시군구·모호·좌표 없음·인물·상한·순서 무관, 행 파싱·출처·투영), API(투영·ETag·비-place
  미조회·깨진 저장 행), dagster(장부 실물 instance 왕복·소진 시 미호출·불완전·run 상한·kill switch·0건), integration
  (접기 키·지역·비공개 제외·전량 교체·근거 원문), alembic head-schema·migration graph 재생성.

## 2026-11-29 — 등산 코스 은퇴 경로 후속 5건(T-HIKE-COURSE-FOLLOWUP)

- 재리뷰 반영(2인): 철회 해제는 철회보다 늦은 관측만(source replay·옛 snapshot은 풀지 않음, D1·D3), 부재 철회는 다음
  snapshot 키(적재 못 한 retained 포함)에 있으면 해제(D2), 보호 판정은 활성 dataset만(R1), 남김 근거 로그는 이번 호출의
  entity key만 PK 조회(dataset 전체 스캔 제거). 461 잠금 서술(한 transaction이라 ACCESS EXCLUSIVE 유지)·롤백 불가
  (runtime preflight head 일치)·MOIS chunk 분할 의미 변화 정정. 배포 확인은 `T-HIKE-WITHDRAWAL-VERIFY`.

- (a) provider 은퇴를 집합 단위로: 묶음(1,000)마다 상태+proof 한 문장, 같은 `transition_feature_state`를 `executemany`,
  savepoint 하나. procedure·trigger 그대로라 전이 기록·provenance·`row_revision`이 행 단위와 같다(통합 시험이 같은
  transaction의 행 단위 결과와 열 단위 대조). 묶음 40001/40P01이면 그 묶음만 행 단위로 물러난다. 로컬 pg18 컨테이너 MOIS 3,000건 은퇴: 행 단위 52.3 s → 집합 5.1 s(약 10배, 같은 transaction·같은
  DB). prod 57k 약 13분이면 1분대 추정 — 재적재 run 로그로 확인한다.
- (b) 병합 master 보호: 은퇴 SQL은 **아직 주장하는(철회되지 않은)** 다른 primary가 남은 Feature를 내리지 않는다.
  철회를 entity에 영속(alembic 461 `source_entities.withdrawn_at`·`withdrawal_reason`, 모든 철회 경로가 기록, 다시 적재·
  재관측되면 해제)해 철회가 시차를 두고 와도(재인허가 병합·다른 dataset 순차·chunk 분할) master가 결국 내려간다. 남긴
  Feature는 지키는 entity와 함께 로그. 의미가 바뀐 경로: by-ids 은퇴를 쓰는 MOIS CLI Step C·concierge reject/tombstone·
  krheritage legacy·등산 구간 대체·여러 scope가 공유하는 notice Feature(예전엔 다른 primary가 있어도 내렸다). prod MOIS
  bulk 폐업(`license_record_is_promotable`→`_split_withdrawn`)은 원래 sole-source 판정이라 의미가 같다(적대 리뷰 정정).
- (c) 원천 0행이면 적재 전 `Failure`(커버리지 가드가 0에서 지나쳤다). 급감 가드는 두지 않음(ADR-128 개정 절).
- (d) 코스에 안 묶인 구간도 원천에서 사라지면 같은 transaction에서 부재 은퇴(`present_source_entity_ids`).
- (e) KNPS `knps_trails` 은퇴>0 run의 tracked finish·seal 통합 시험.
- ADR-128 개정(2026-11-29), alembic 461. 롤백 주의: (d)로 은퇴한 구간·(b)로 남긴 master는 코드 롤백으로 되돌아가지
  않는다 — 원천 재적재(provider reingest)나 관리자 `PATCH /state`로 복구. 적대 리뷰 2인: (b) 시차 철회 결함(중간) 반영,
  같은 묶음 앞 행이 뒤 행 revision을 바꾸는 fallback 실제 DB 시험 추가. 후속 `T-HIKE-SOURCE-SHRINK`·`T-HIKE-EMPTY-RUNBOOK`.

## 2026-11-29 — TourAPI 공공누리 제0유형 매핑 + 축제 이미지 제2·4·0유형(PinVi ADR-080 짝)

- 배경: PinVi 소유자 결정(2026-11-29 "상용서비스 예정없고, 0유형 허용") — PinVi가 제0·2·4유형 이미지를 표시한다(PinVi
  ADR-080, 상용화하면 2·4를 env로 다시 숨김). 표시 판단은 PinVi 몫이고 Map은 유형을 정확히 담기만 한다.
- 확인: `dto/visitor_info.py` `ContentLicense`·`kogl_license`는 0~4 모두 허용(변경·상업 허용 값은 유형에서 결정).
  관광지(`visitkorea_attractions._tourapi_images`)는 `Type1~4`를 담았지만 `Type0`(2026-01-28 공공누리 개편 신설)을 버렸고,
  축제(`visitkorea.festival_visitor_info`)는 저장 `license`를 이름(1·3)으로만 읽어 원천 코드 그대로 저장된 `Type2`·`Type4`·
  `Type0` 이미지를 버렸다.
- 수정: `tourapi_kogl_type()`(`Type0`~`Type4`, 그 밖은 fail-closed)을 관광지·축제가 함께 쓴다. 축제는 이름 → 코드 순으로
  읽는다(읽기 투영이라 재적재 없이 반영). 관광지 제0유형은 `visitor_info`가 적재 때 만들어지므로 다음 관광지 run부터.
  저장 모양·OpenAPI·migration 변경 없음. python-visitkorea-api `copyright_display_info`는 아직 Type1~4만 안다(Type0은
  "unknown"으로 보존) — Map은 그 표시 helper를 쓰지 않아 영향 없다.
- 시험: unit `test_tourapi_detail_ops`(Type0·2·4 담고 Type5 버림, 허용 값), `test_providers_visitkorea`(축제 이름·코드 5유형,
  모르는 값 버림).
- 축제 ETag 판: 축제 `visitor_info`는 읽기 투영이라 이미지 0·2·4가 더해지면 같은 `row_revision`에서 응답이 바뀐다 —
  `_EVENT_VISITOR_INFO_PROJECTION`을 `event-visitor-info-v3`으로 올렸다(#1580 v2 위). 판 문자열과 digest를 고정하는
  `test_event_projection_version_is_pinned`를 더했다(`_event_etag` helper는 같은 상수로 기대값을 계산해 판 미변경을 못 잡는다).
- Type0 근거 한계: **TourAPI가 실제로 `Type0`을 내는지는 확인하지 못했다**(python-visitkorea-api `display.py`도 Type1~4만
  안다). 매핑은 fail-closed라 무해해 유지한다 — 원천이 `Type0`을 내면 제0유형으로 담고 PinVi가 표시한다.
- 대소문자: Map은 원천 코드를 대소문자 그대로(`Type2`만) 읽고 `type2`는 버린다. PinVi 옛 평면 키 경로는 소문자로 접어
  읽는다(`type2`도 2) — Map이 싣는 값은 늘 `TypeN`이라 실제 차이는 없다.

## 2026-11-29 — 방문 안내(ADR-126) 후속 3건: 잘림 표시·override 원천 소유·신선도

- 잘림: provider 다섯 곳이 상한(8,000/2,000자)에서 몰래 잘랐다(`clean_text(limit=)`·국가유산·축제 슬라이스). 이제
  `clean_text`·provider는 자르지 않고 `PlaceVisitorInfo` wrap validator가 자르며 `truncated_fields`(칸 이름, 중첩은 묶음 이름)를
  남긴다. 중첩 모델은 비공개 표시(`was_truncated`)로 부모에 알린다. pydantic은 `__init__` 경로에서 wrap validator가 다른
  인스턴스를 돌려주는 것을 막으므로(경고 뒤 무시) 부모가 중첩 dict를 먼저 모델로 만들어 표시를 읽는다. 축제 투영 판 v2.
- override 고착: `place.facility_info` override 단위가 열 전체라 관리자 detail 수정(subtype 열 전부를 override로 남김) 한
  번에 방문 안내가 영원히 굳었다(ADR-126 결과에 적힌 성질). migration `460`이 두 루틴의 `facility_info` 대입 한 곳씩을
  바꿨다(459 본문 SHA 고정, 바늘 하나) — provider patch는 override가 있어도 `visitor_info`만 원천 값, override 작성은 운영자
  값의 `visitor_info`를 버리고 현재 값 유지. Python 경계는 operator 입력의 `visitor_info`를 422로 거부. 426 본문을 고정하던
  integration 시험 둘은 460 바늘을 얹어 비교(`tests/integration/_rev460.py`), author 본문 SHA 재고정.
- 신선도: 새로 받은 op에 `fetched_on`(KST)을 남기고 `freshness`(받은 날·받을 때 목록 수정 시각·지금과 다름)를 낸다. 나이
  만료는 두지 않는다(수정 시각이 같으면 원천과 같다). 서비스 목록에서 빠진 관광지의 무장애·반려동물 저장값은 버린다(목록을
  온전히 받은 run만, 빈 목록이면 버리지 않음).
- 계약: additive `truncated_fields`·`freshness`·`VisitorInfoFreshness` — user·admin OpenAPI·admin/user-client types 재생성,
  openapi-diff·consumer-rollout(T-VN-40 pending) 지문 재고정. head-schema·migration graph 재생성.
- 시험: unit(모델 자르기·표시·왕복·빈 판정, provider 잘림·신선도·목록 이탈, operator 거부), API(축제 잘림·저장 표시 노출),
  dagster(`fetched_on`), integration `test_visitor_info_provider_owned.py`(override 뒤 원천 갱신·삭제·DB 우회 입력·철회).
- 배포 뒤 확인은 `T-VISITOR-INFO-FOLLOWUP`.
- 적대 리뷰 2인 반영: (D1) 422가 PATCH에만 있어 `POST …/field-overrides`는 200이었고 `ops.feature_overrides.override_value`에
  운영자 `visitor_info`가 남았다 → 검사를 `author_admin_feature_field_overrides`(세 경로 공통)로 올리고, 460 author 분기도
  루프 전에 `p_values`의 그 키를 떼어 원장에 남지 않게(이중 방어). 공개 라우트 둘의 422 integration 시험. (문서) payload
  hash는 raw_data뿐이라 기존 행은 원천 변경·상세 재수신 전까지 `freshness`·`truncated_fields`가 비어 있다 — ADR·acceptance·
  공개 설명 정정. (배포 순서) Map 머지 → PinVi user+admin(pair) 재vendor → 회전. (잔여) 서비스 목록 완전성 빈틈은
  acceptance 항목. 460 timeout은 435·458 관례(min(기존, 상한), 끝에 복원)로.

## 2026-11-29 — TourAPI 상세 하루 장부가 실제 Dagster instance에서 동작하지 않던 회귀(ADR-126)

- 증상(prod, #1565 배포 뒤): 관광지·축제 상세를 한 건도 받지 않았다 — "호출 장부(instance KV)가 없어 받지 않는다",
  관광지 요청 0·예산 밖 16,371, 상세 op 넷도 요청 0. 배포 전에는 `detailCommon2`를 하루 600건씩 받았다. `kvs` 표에 장부 키 0개.
- 원인: `_DetailCallLedger.of`가 `run_storage.kvs_get`/`kvs_set`을 duck-typing으로 찾았다. Dagster 1.13.24에는 그 이름이 없고
  `DaemonCursorStorage.get_cursor_values`/`set_cursor_values`뿐이다(python:3.13 컨테이너 `inspect`로 확인). 그래서 늘
  "장부 없음" → fail-closed. 시험은 실물에 없는 `kvs_get`을 가진 가짜 KV를 써서 못 잡았다.
- 수정: 실물 `DagsterInstance`일 때만 `instance.daemon_cursor_storage`로 장부를 쓴다(타입이 붙어 이름이 바뀌면 mypy가 잡고,
  런타임에는 조용히 0건이 아니라 run 실패). 큐 runner의 직접 context(instance 없음)만 "장부 없음"이다.
- 원자성: `set_cursor_values`는 Postgres `ON CONFLICT DO UPDATE` upsert(덮어쓰기)라 예약은 read-modify-write다. 장부를 쓰는
  두 asset이 같은 `GEO_HEAVY_POOL`(limit 1·run 단위)이라 겹치지 않는다 — Map DB 원자 장부(migration·client 표면)는 pool이 이미
  배제한 경합을 위한 것이라 들이지 않았다. pool 공유는 시험으로 고정, pool 밖 caller가 생기면 옮긴다(ADR-126 개정 줄).
- 시험: 세 시험 파일의 가짜 KV를 실제 ephemeral instance로, 장부 왕복을 in-memory·sqlite instance로, duck-typed instance 무시,
  두 asset의 pool 공유. 같은 duck-typing 패턴(`mois_chunked_load`의 `get_run_record_by_id`·`get_runs`·`add_run_tags` 등)은
  1.13.24에 실존함을 확인 — 고칠 곳 없음.
- 적대 리뷰 2인: 머지 막는 결함 없음. 권장 반영 — `_attach_attraction_details`는 예산 0(step 재시도 등)이면 장부를 읽지 않고,
  ADR-126 개정에 같은 run 동시 materialize 경합·장부 행 무정리를 적었다.
- 배포 후 확인: (1) 다음 관광지 run 로그 `TourAPI 관광지 상세: 재사용 … · 요청 N · … · 예산 B`(N > 0, B ≤ 850)와
  `TourAPI 상세 {intro,images,pet,accessibility}: 요청 N · … · 예산 x/900`, 축제 run `TourAPI 축제 상세: … 요청 N`(≤ 50).
  "Dagster instance가 없는 실행이라 호출 장부가 없다"는 schedule run에 나오면 안 된다. (2) Dagster storage DB에서
  `SELECT key, value FROM kvs WHERE key LIKE 'kor_travel_map/tourapi_detail_calls/%' ORDER BY key;` — 오늘 KST 날짜 행이
  `common`·op마다 생기고 값이 그날 요청 합과 같다(같은 날 재실행은 남은 몫만 더한다). (3) 예약 RMW의 전제인 pool 상한:
  `SELECT concurrency_key, "limit", using_default_limit FROM concurrency_limits WHERE concurrency_key =
  'kor_travel_map.kor_travel_geo';`가 `limit = 1`(보통 `using_default_limit = true`, `default_limit: 1`)인지 확인한다.

## 2026-11-29 — resume 2026-10-01~16 완료 절 34개 아카이브 분리(220 KiB 상한 여유 회복)

- `docs/resume.md`가 221,974 B로 상한(225,280 B, `docs/tasks-rule.md` §8)까지 약 3.3 KB만 남아, 2026-10-01~16의 완전한 절
  34개를 [resume-2026-10a.md](archive/resume-2026-10a.md)(40,785 B)로 원문 그대로 옮겼다. 상대 링크 7개만 `../`로
  재기준화했고, 역변환한 본문이 원래 구간 40,515 B와 바이트 일치함을 확인했다. live에는 제목 stub을 남기고 인덱스 표에
  행을 더했다. 221,974 → 188,307 B(여유 약 37 KB). 2026-10-17 이후 절과 상단 현행 절은 그대로다.
- 코드·OpenAPI·migration 변경 없음.

## 2026-11-29 — tasks-acceptance 닫힌 절 10개 아카이브 분리(220 KiB 상한 여유 회복)

- `docs/tasks-acceptance.md`가 221,853 B로 상한(225,280 B, `docs/tasks-rule.md` §8)까지 약 3.4 KB만 남아, 닫힌 절 10개
  (`T-VN-KREX-TPS-FANOUT`·`T-VN-39-ECHO`·`T-VN-M05-EXECUTION-IDENTITY-V6`·`T-VN-M05-MAP-HEALTH-TRANSPORT`·
  `T-VN-M05-ROLE-CATALOG-RESET`·`T-GR-07`·`T-GR-08`·`T-TEST-PLANNER-INDEX`·`T-RECONCILE-RETRY`·`T-READ-12`)를
  `scripts/archive_task_ledger_section.py --apply`로 `docs/archive/`에 옮겼다. 매 이동 체크박스 다중집합 보존 검산 통과,
  221,853 → 203,303 B(여유 약 21.5 KB).
- 도구가 상대 링크로 거절한 닫힌 절(`T-VN-41F1D-D2`·`T-VN-H34`·`T-MAP-02`·`T-READ-01`·`T-READ-02`)과 fence 경계로 STOP인
  절은 두었다. journal(196,673 B)은 여유 28 KB라 분리하지 않았다.

## 2026-11-28 — 등산 코스 적재와 구간 은퇴를 한 transaction으로(완료 seal 불일치 수정)

- 증상: ADR-128(#1569) 뒤 `feature_route_krforest_mountain_trails_job`·`feature_geometry_knps_records`(knps_trails)가 구간
  은퇴가 있는 첫 run마다 child 완료에서 `provider load input changed before child completion`으로 실패(prod krforest
  57,033건·knps 609건 은퇴 run, 은퇴 0건인 재시도만 통과).
- 원인: 코스 적재 transaction 끝에서 잡은 seal 기대값(은퇴 전)을 run 결과로 넘기고, 구간 은퇴는 별도 transaction으로
  commit했다. 완료 seal은 입력 집합 해시(lifecycle·publication 포함)를 다시 계산하므로 어긋난다.
- 수정: `load_authoritative_feature_snapshot(superseded=SupersededSourceEntities(...))` — 코스 적재·코스 부재 은퇴·구간 은퇴·
  seal 캡처가 한 transaction. 은퇴 수는 `FeatureLoadResult.superseded_retired`. 은퇴 실패 시 코스도 rollback돼 중간 상태가
  없다. ADR-128 개정 절. sync 성공 기록 순서(완료 seal 전)는 다른 적재와 같은 기존 계약이라 그대로 둔다(PR 본문에 근거).
- 시험: integration(실제 asset→client→tracked finish·seal, 구간 3건 은퇴 → child done·receipt=결과 seal) — 수정 전
  assets.py로 돌리면 prod와 같은 CheckViolation으로 실패함을 확인. dagster 단위(snapshot 1회·superseded 전달·실패 시 sync 없음).
- 적대 리뷰 2인 반영: drop으로 싣지 못한 코스의 구간이 고아 은퇴되던 것을 막았다(`SupersededSourceEntities`를 코스→구간
  쌍으로, 적재 경로가 drop된 코스를 뺀다). ADR-128에 대량 은퇴 run의 fence 보유(약 33분)·운영 지침, 후속 5건은
  `T-HIKE-COURSE-FOLLOWUP`.

## 2026-11-28 — kor-travel-common 최신 채택(py 0.1.0.dev3·ui 0.2.8·tokens 0.1.9)

- Python 핀 f1faf56(dev2) → aefdc86(tag `py-v0.1.0.dev3`, common registry canonical ref와 같은 SHA). 추가분은
  `kortravelcommon.dagster_ops`(공용 Dagster 실행 상태·제어 계약)뿐이라 Map 코드 변경 없음.
- admin UI: common #98 catalog(73761c5)의 main pack(e131a1e, artifact SHA256 대조 일치)을 vendor하고 guard·common-ref를
  73761c5로 올렸다. 0.2.8은 수집 파이프라인 export 추가(additive), toast는 Map이 쓰지 않아 받지 않는다.

## 2026-11-28 — geo 연결 수립 즉시 거부(ConnectError)도 일시 장애로 다시 보낸다

- prod 등산로 적재(`feature_route_krforest_mountain_trails_job`)가 시도 1(96분, geo 호출 14,637건)·시도 2(3시간 8분,
  34,690건)를 각각 `ConnectError` **단 1건**으로 잃었다. 시도 3은 6시간 상한 안에 끝날 수 없어 취소했다. geo readyz는
  정상(pool 사용률 0)이었다.
- 기존 적재 재시도(`transient_attempts=3`)는 "연결 실패 = 호스트 다운 → 매 시도가 connect 상한만 기다린다"는 이유로
  `ConnectError`를 뺐다. 그러나 상한을 다 쓴 수립은 httpx에서 `ConnectTimeout`(별개 클래스)이고, `ConnectError`는 상한 안에
  실패로 끝난 수립(거부·경로 없음·DNS·TLS)이다. 이제 `ConnectError`는 **10 s·20 s** 뒤 다시 보내고(geo 재기동 하나를 넘기는
  30 s 창 — 2 s·4 s로는 재기동을 못 넘긴다), `ConnectTimeout`·`PoolTimeout`은 여전히 한 번에 끝낸다. 기본(API·admin,
  `transient_attempts=1`)은 그대로다. ADR-116 재시도 절에 개정 줄을 더했다(소유자 승인 범위 확대 — 보고).
- 원인이 미규명이다(예외 클래스명만 남았다). 그래서 다시 보낸 시도를 `GeoCallStats.retries`(`endpoint:원인`, 원인 =
  클래스명+errno 또는 상태 코드)로 세어 run 로그 요약·`geo_retries_total` metadata에 싣고, transport 실패 메시지에도
  errno를 붙였다(URL·키 없음). 재시도로 성공한 일시 장애가 더는 흔적 없이 사라지지 않는다.
- 적대 리뷰 2인(재시도 의미·httpx 계층 / 운영 부하·충분성): 결함 없음. 지적(주석 과장·ADR/settings 문구 drift·재시도
  가시성·6 s 창 부족)을 모두 반영했다.
- 시험: ConnectError 3회·ConnectTimeout/PoolTimeout 1회, 원인별 재시도 계수·errno·backoff 길이.

## 2026-11-28 — Common 수집 파이프라인 UI 적용

수집 파이프라인의 여섯 메뉴가 Common의 메뉴 정의를 사용한다. Dagster 실행 상세에서 공용 오류 로그 필터를 사용할 수 있다.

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

## 2026-11-27 — TourAPI 상세 op 점진 백필: 소개·이미지·반려동물·무장애 (ADR-126, PR 2/2)

- 원천: TourAPI `detailIntro2`(유형마다 접미사가 다른 이용시간·휴무·주차·주차요금·요금·할인·예약·문의·반려동물 한 줄),
  `detailImage2`(추가 이미지 + `cpyrhtDivCd`), `detailPetTour2`, 무장애 `KorWithService2/detailWithTour2`. 전부
  `python-visitkorea-api` 핀 `151ef90`에 있다(ADR-006 — wrapper 없음, hub `call("with", "detailWithTour2")`).
- op마다 하루 예산이 설정값이다(기본 900, env `KOR_TRAVEL_MAP_VISITKOREA_DETAIL_{INTRO,IMAGE,PET,ACCESSIBILITY}_DAILY_BUDGET`).
  받은 값은 `raw_data["tourapi_detail_ops"][op] = {modified_time, data}`(원천 키 중 쓰는 것만)로 남아 다음 run·replay가
  잇는다. 상세 없는 행의 raw_data는 이 기능 전과 같다(payload hash 불변).
- 우선순위: 새 읽기 `read_detail_priority_scores`(큐레이션 포함 +10, 검색 인지도 0~9) → 낡은 것 → 관광타입 12→14→28 →
  contentid. prod 읽기 전용(2026-11-27): TourAPI 18,894건 모두 인지도 ≥1, 큐레이션 포함 0건, 질의 1.5 s(Dagster 역할로
  읽기 가능). PinVi 여행 일정의 장소별 신호는 Map에 없다. 점수를 못 읽으면 경고 후 계속.
- 낡은 op 값은 다시 받을 때까지 보인다(그 op은 우선 다시 받는다). 한 op의 한도·인증 정지가 다른 op을 막지 않는다.
  replay·step 재시도는 받지 않는다. 기존 `detailCommon2`(overview) 경로는 건드리지 않았다(다른 에이전트가 채움률 11%
  원인 조사 중).
- 적대 리뷰 반영·조정(2026-11-27): 하루 상한을 **KST 날짜별 장부**(Dagster instance KV, 호출 전 예약 — 큐 runner·재실행·
  실패 run도 센다)로 지킨다. 무장애·반려동물은 그 서비스 `areaBasedList2` 목록에 든 contentid만 묻는다(목록 실패면 그 op만
  이번 run 쉼). current 원본은 한 번만 읽고 못 읽으면 멈춘다(fail-closed). op 첫 실패를 로그. TourAPI `overview`·대표 이미지도
  `visitor_info.description`·`images[0]`에 싣는다(평면 키는 기존 소비자용으로 유지) — 다음 run에 관광지 feature 대부분이
  한 번 갱신된다. `주차요금`은 `parking_fee`로 분리.
- overview 채움 조사(별건, PinVi #809) 요청 반영: `detailCommon2` run 예산 관광지 600→**850**·축제 300→**50**(축제는 새·수정
  하루 4~6건), 하루 상한 900 — 셋 다 env로 덮을 수 있다(`KOR_TRAVEL_MAP_VISITKOREA_DETAIL_COMMON_{DAILY,ATTRACTION,FESTIVAL}_BUDGET`,
  빈 값 = 코드 기본값). `detailCommon2`도 같은 날짜 장부를 쓴다. env는 Manager compose code-server에 배선(Manager PR).
- 축제: 공개 상세가 벗기는 `payload`의 소개·대표 이미지를 `visitor_info`로 typed 투영(읽기만, 저장 불변). 투영은
  `row_revision`을 바꾸지 않으므로 event ETag에 투영 판(`event-visitor-info-v1`)을 섞는다(배포 전 304 캐시 방지).
- 적대 리뷰 2차: 큐 runner의 직접 context(instance 없음)는 장부가 없어 상세를 받지 않는다(fail-closed). 반려동물 상세도
  목록과 같은 `KorPetTourService2`에서 받는다(활용신청·쿼터·contentid 일치). 서비스 목록은 제목순(`arrange=A`). 축제 소개는
  정리본 그대로(재정리 시 꺾쇠 소실). 휴양림 raw 새 키도 값이 있을 때만. 공개 `visitor_info` 설명에 축제 포함 → OpenAPI·
  types·계약 지문 재고정.
- 시험: unit `test_tourapi_detail_ops.py`(plan·merge·변환), dagster `test_visitkorea_detail_ops.py`(op별 필드·한도 독립·
  우선순위·replay/재시도 0·설정 예산), integration `test_place_visitor_info.py`(jsonb 왕복·current 원본 읽기·점수).

## 2026-11-27 — place 방문 안내 typed 모델 + 국가유산 설명문·박물관·휴양림 필드 + 공개 API typed (ADR-126, PR 1/2)

- 근거: 상세 콘텐츠 소스 조사(2026-11-27, 소유자 "권장안 대로" — 3·4·5순위). PinVi 상세에 이용시간·휴무·주차·요금·
  이미지·무장애·반려동물이 없었다. 국가유산 `SearchKindOpenapiDt` `content`는 Map이 이미 건마다 부르면서 버렸고, 박물관·
  휴양림 표준데이터의 관람시간·요금·소개·입장료·주요시설도 변환기가 버렸다.
- 설계: `dto.PlaceVisitorInfo`(typed, `extra="forbid"`)를 `facility_info["visitor_info"]`에 두고 `PlaceDetail` validator가
  검증·정규화한다 — DB 컬럼·protocol 함수·migration 불변. 원문 그대로(태그·공백만 정리). 이미지는 이미지마다
  `ContentLicense`(공공누리 0~4, 3·4는 `derivatives_allowed=false`), 유형 모르는 이미지는 담지 않는다.
- 국가유산: 설명문만 담는다(출처 "국가유산청, www.khs.go.kr"). 이미지 API `imageNuri`(`B/F`·`D/F`, 2026-11-27 실호출)의
  공공누리 대응을 국가유산청 문서로 확인하지 못해 이미지는 담지 않는다(fail-closed) — provider에도 typed `images()`가 없다.
- 박물관: 평일·공휴일 관람시간(`HH:MM` 한 줄 원문 — 요일 구간 `business_hours`로 바꾸지 않는다)·휴관·관람료(성인·청소년·
  어린이 숫자)·소개·교통·시설. 휴양림: 입장료·주요시설·수용인원·숙박 여부. 원천 필드는 `raw_data`에 이름 그대로(replay).
- 공개 API: `GET /v1/features/{id}`에 `visitor_info: PlaceVisitorInfo | null`, 같은 값은 `detail.facility_info`에서 뺀다.
  OpenAPI 재생성 + admin frontend·user-client types 재생성. TourAPI 상세 op 백필은 PR 2/2.
- 시험: `tests/unit/test_place_visitor_info.py`(DTO·국가유산), 박물관·휴양림 변환, API `test_feature_visitor_info.py`.
- 적대 리뷰 2인(데이터·라이선스 / API 계약) 1차 반영: 박물관 raw의 새 키는 값이 있을 때만(옛 원본 replay hash 유지 —
  아니면 다음 월간 fetch까지 `ReplayPayloadDrift`), "없음"은 자리표시로 지우지 않음(연중무휴·주차 없음), 국가유산 설명문은
  provider 정리본 그대로(재정리하면 `<삼국유사>` 꺾쇠 소실), 금액 칸 전부 0 + 요금 원문이면 숫자 버림, `00:00~00:00`·`24:xx`
  시각 거름, `ContentLicense.kogl_type` 필수(이미지 전용), `pet_allowed`→`pet_note`, `parking_fee` 분리, 관리자 ETL fixture
  dataclass에 새 필드, user-client alias export, openapi-diff baseline·T-VN-40 pending receipt 지문 재고정(pending 유지),
  공통 정리 함수는 `core/visitor_text.py`로.

## 2026-11-27 — 등산로 구간을 코스로 묶는다(ADR-128)

- 근거(prod 읽기 전용): route 57,690건 = 산림청 등산로 57,047 + KNPS 617 + 둘레길 26, 거리·소요시간·난이도·시종점 이름 0%.
  한 행은 구간이다(산림청 중앙 233 m). 그런데 원천 raw에는 산림청 `PMNTN_LT`(km, geometry와 비율 1.000)·`PMNTN_UPPL`/`GODN`
  (분)·`PMNTN_DFFL`(쉬움/중간/어려움)·`MNTN_CODE`·`PMNTN_NM`, KNPS `코스ID`·`탐방코스(한글)`·`시작점_ID`/`종점_ID`·거리·
  가는/오는시간·난이도(척도 문서 없음)가 있었다 — 변환이 버렸다.
- 구현: `core.route_course`(10 m snap → union/linemerge → 50 m 미만 지선 제거 → path/loop/network, 본선 우선·정점 순서 =
  진행 방향), `providers._route_course`(코스 bundle, `coord`=출발점), `mountain_trail_courses_to_bundles`(산·노선명 연결 성분,
  출발 = 산 구간망 중심에서 가장 먼 말단), `knps_trail_courses_to_bundles`(공원사무소·코스명, 출발 = 노드 그래프 시작),
  Dagster 두 자산이 코스를 싣고 구간을 은퇴. 공개 목록·상세에 `route` 요약(`length_m`·`duration_minutes`·`duration_basis`·
  `difficulty`·`shape`·`start`/`end`). 구간 route 변환도 원천 거리·상행·난이도를 싣는다.
- 함께 고친 결함: field ledger가 `Decimal`을 JSON 문자열로 써 numeric field(`route.total_distance_meters`·
  `area.area_square_meters`)가 처음 non-null이 되는 순간 `base JSON value does not match registry type`으로 적재가 죽었다.
- 발견: KNPS 8구간 geometry가 원천 거리의 수십~수백 배(공원 전체를 훑는 단일 선) → 가드로 코스 선에서 뺐다
  (`T-KNPS-TRAIL-GEOM`). 둘레길 DBF는 원천에서 이중 인코딩·바이트 유실이라 이름 복구 불가.
- 실측(prod 원천 전량 → provider 함수): 산림청 14,252코스(p50 1.0 km, ≥1 km 50%), KNPS 186코스(p50 3.3 km). migration 없음,
  OpenAPI(user·admin) 추가만.
- 다음: `T-HIKE-COURSE`(운영 재적재), PinVi 일정 추가 PR.

## 2026-11-27 — 공개 containing-areas API(이 장소는 어느 국립공원·보호지역 안인가)

- `GET /v1/features/{feature_id}/containing-areas`·`GET /v1/features/containing-areas?lon&lat` — `contained-features`의
  역방향. `feature.feature_areas` 부분 GiST(`public_ready`) + `&&` + `ST_Covers`(4326, `ST_Transform` 없음), 작은 면 먼저,
  `area_kind` 반복 필터, `page_size` 1~50, area 자신 제외, 공개 membership은 `public_features` 조인. 공개 상세에 `area_kind`·
  `route_type` 사본 필드.
- OpenAPI user·full 재생성(service 불변), admin·user-client 타입 재생성, openapi-diff baseline·consumer-rollout pending receipt 갱신.
- 시험: 통합(중첩 정렬·종류 필터·자기 제외·경계 점·바깥 점·은퇴 면 제외·EXPLAIN GiST 사용/변환 없음), 라우터(대표점 전달·
  좌표 없음 422·범위/종류/상한 422·상세 typed 필드). 데이터 정확성은 앞 PR(국립공원 경계 재원천화)의 재적재가 전제다 —
  재적재 전 prod에선 버퍼 면(공식의 2~4.8배)을 그대로 답한다.

## 2026-11-27 — 국립공원 경계 재원천화(3 km 버퍼 → 한국보호지역 국립공원 행)·면 수리

- 근거: prod 읽기 전용 감사 — `national_park` 21건이 공식 면적의 2~4.8배(북한산 240.9 km² vs 76.9, 경주 659.6 vs 136.6·한
  덩어리, 지리산 978.3 vs 483.0), 23곳 중 한려해상·태안해안 없음, `protected_area` 401건 중 14건 `Ring Self-intersection`.
- 원인(원천): 15017313 ZIP 레이어가 `공원경계버퍼/BSI_NPK_BBNDR`이고 `.shp.xml` 처리 이력이 `Buffer … "3 Kilometers" FULL
  ROUND`다. 파싱(투영·ring·hole)은 정확했다 — 원본 면적이 저장 면적과 같다. 누락 2곳은 centroid가 바다라 역지오가 법정동을
  못 줘 strict 검증에서 빠졌다(prod geo 실측).
- 수정: knps-api PR#22(핀 `59fb5b0`) — 한국보호지역 SHP `.cpg` UTF-8, source_id `WDPA_PID`, 이름 `ORIG_NAME`, 공원경계가 버퍼임을
  카탈로그에 명시. Map — `knps_park_boundaries`에 `unloaded_reason`(돌리면 빈 snapshot으로 버퍼 면 은퇴), 국립공원은
  `knps_protected_areas`의 `DESIG_ENG='National Park'` 22행 + 2023-12-31 승격 팔공산(2016 스냅샷의 도립공원 행,
  `KNPS_NATIONAL_PARK_PROMOTIONS`)을 `national_park`/`01020101`로 싣는다. 국립공원 행만 역지오 후보점(centroid →
  representative_point → part별 → 바깥 ring 꼭짓점, `core.geometry.area_anchor_points`)을 차례로 묻고 첫 법정동 점을 대표점으로
  쓴다(일반 보호지역은 centroid 1회 — 해상 보호구역이 빈 답 가드를 넘지 않게). 면은 `normalize_geometry`에서 `make_valid` 후
  면 조각만 남긴다(`repair_area_geometry`, valid 입력은 그대로). KNPS area dataset 적재는 snapshot 부재 은퇴를 켠다.
- 검증: 실제 포털 파일 두 개 → 일회용 PostGIS(alembic head) 재적재 — 국립공원 23곳 공식 면적 대비 0.948~1.036(오대산 최소·한려해상
  최대), 경주 9 part, 버퍼 23건 retired, active 면 invalid 0, 팔공산은 보호지역에서 빠짐. prod geo로 해상 3곳 후보점 실측(태안 첫
  ring 꼭짓점, 다도해 ring 꼭짓점, 한려해상 representative_point). 보호지역 source_id가 행 hash → WDPA id로 바뀌므로 재적재 시
  옛 보호지역 feature는 snapshot 부재로 은퇴하고 새 id로 다시 선다(설계 우선 — 서비스 전).
- 적대 리뷰 2인 반영: `make_valid(method="structure")`(기본 linework는 겹친 곳을 구멍으로 만든다 — shapely 하한 2.1),
  국립공원 후보점 순회를 변환 밖 `knps_national_park_anchors`로(변환 안에서 돌면 ADR-116 재사용 pass 0이 행 좌표 밖을 물어
  dataset 재사용이 꺼졌다), 싣는 area dataset의 bundle 0건은 은퇴 전 실패, drop 행은 snapshot 부재 은퇴에서 제외
  (`retained_source_entity_ids` — etl 공통, drop→은퇴→재활성 flap 방지). 통합 시험: 버퍼 적재→보호지역→버퍼 빈 snapshot 은퇴→0건 거부.
  drop 행 제외는 의도적으로 etl 공통이다 — TourAPI 관광지·축제 등 drop+retire dataset도 이제 drop 행을 은퇴시키지 않는다(계속
  drop되는 행은 옛 버전이 active로 남는다 — 그 수는 각 asset의 미해석 상한이 묶는다). 잔여: 0건 가드만 있고 직전 active 대비
  감소율 하한은 없다(1건만 남는 붕괴는 못 막음), 국립공원 후보점 사전 조회는 재사용 없이 run마다 23곳을 live로 묻는다(소량).
- 재적재 순서(배포 뒤 소유자): `knps_protected_areas` 먼저(admin "지금 실행" 또는 provider_dataset 큐 요청) → 확인 게이트
  (active national_park 23·invalid 0·drop 목록에 국립공원 없음) → `knps_park_boundaries`는 **provider_dataset 큐 요청**으로
  (schedule이 없어졌고 tag 없는 launchpad run은 commit 뒤 membership 기록에서 red가 된다). OpenAPI·migration 없음.

## 2026-11-27 — 휴게소 먹거리(한국도로공사 메뉴) — 휴게소·고속도로 주유소 상세 (ADR-127)

- 소유자 승인 계획(조사 보고서 2순위, LLM 없음): transport가 KREX 0615(휴게소 코드·상하행)·0502(메뉴)를 하루 한 번 수집해
  `rest-area-food` export로 낸다(transport 2026-11-27, python-krex-api #21). Map은 그것을 받아
  - 휴게소 ↔ KREX 표준 코드를 정규화 이름으로 잇는다(`providers.rest_area_food`). **운영 215곳 모두 연결**(정확 213 + 0615·0502
    코드가 갈린 함양 상하행 2곳 합침), 메뉴가 붙는 곳 213곳. 좌표는 쓰지 않는다(0124 좌표가 290 km 어긋난 행).
  - 메뉴를 결정적으로 요약해(대표·프리미엄·추천, 가격 최저·중앙·최고, 여름·겨울 메뉴, 기준일) 새 Valkey 데이터셋
    `transport.rest_area_food`에 싣고(`transport_state_rest_area_food`, 매일 05:07, 코드 기본 STOPPED),
    `/v1/service/transport/rest-areas/{id}`(`food`)·`/fuel-stations/{id}`(`rest_area_food`)가 준다.
  - 오피넷 주유소 ↔ 휴게소 짝은 적재 job이 주유소 export까지 받아 전체를 한 번에 정하고 일대일로 다듬는다(lookup 키).
    **운영 242곳 중 자동 204곳(84.3%)**, 검토 38곳은 `GET /v1/ops/rest-area-food/review`(operator)에만. 적대 리뷰가 찾은 1차
    규칙의 오짝 6건((상)/(하) 기준 차이 2, 휴게소 지명이 든 근처 일반 주유소 4)은 모두 검토로 내려갔다.
  - PG 휴게소 place는 `facility_info.ex_link`(코드·노선·상하행·근거)와 비어 있던 `highway_name`·`direction`을 채운다.
    PG 적재는 먹거리 export가 없으면 실패한다(출렁임 방지).
- `RestAreaState` 모양은 그대로(키 스키마 버전 유지). OpenAPI(admin·service) 갱신, migration 없음.

## 2026-11-27 — 대표 원천을 쓰기 시점에 유지(ADR-125, alembic 459, T-READ-13)

- 근거(prod 읽기 전용, jit off, #1561 코드를 리터럴로 렌더링): `sort=provider` 첫 페이지 2.7 s(냉 6.5 s, hash 127 MB·정렬
  50 MB), `+provider_dataset_id`(MOIS) 2.0~2.4 s, `sort=name` + 드문 dataset(knps_shelters 22건) **19~44 s**(`lower(name)`
  색인을 걸으며 행마다 대표 원천 LATERAL), 흔한 dataset 9 ms. primary가 둘 이상인 Feature 817건(전부 서로 다른 provider)의
  대표가 "가장 최근 관측" 규칙이라 적재 주기에 따라 바뀌었다(729건이 가장 자주 적재되는 TourAPI).
- 결정(ADR-125): 대표 = 가장 먼저 붙은 primary 연결(`created_at`, `source_entity_key COLLATE "C"`). 규칙 view
  `feature.feature_primary_source_rule` 하나, 사본 `feature.feature_primary_sources`(Feature당 한 행)를 `source_links` 문장
  trigger 셋(transition table, 규칙 열이 바뀐 primary만)·`features` 행 trigger·TRUNCATE trigger가 같은 transaction에서
  맞춘다(`ENABLE ALWAYS`·`SECURITY DEFINER`). 재계산은 사본 행을 `feature_id` 순으로 잠근 뒤 새 문장에서 계산 — 같은 Feature를
  두 transaction이 바꿔도 write skew 없음. 열이 아니라 표인 이유: `row_revision` ETag·`features` 행 잠금·HOT. prod에서
  730건의 대표 provider가 바뀐다(primary 하나인 99.8%는 그대로).
- 읽기: 관리자 목록(키 단계는 사본 색인 keyset·dataset 색인, 꾸밈은 정본 `provider_datasets`), nearby(page 표시·`providers`),
  dedup 검토 둘. 공용 조각 `infra/primary_source.py`. 정합성 검사 F10(ERROR) 추가. OpenAPI 바이트 변화 없음.
- migration 459(한 transaction): 표·view·함수·색인 → trigger 없이 5만 행 조각 backfill(쓰기 안 막음) → trigger(`SHARE ROW
  EXCLUSIVE`, `lock_timeout` 5 s) → 같은 조각으로 따라잡기 → ANALYZE. prod 조각 하나의 규칙 계산 0.29 s(전체를 한 번에 하면
  worker마다 정렬 83 MB 디스크). 쓰기 대기 창 추정 3~6 s. 배포는 Manager one-shot, writer drain 선행.
- 적대 리뷰 2인: ① RR·SERIALIZABLE writer가 lock-only xmax를 지나 옛 snapshot으로 덮는 구멍(재현) → refresh가
  언제나 새 행 버전을 쓴다(+회귀 시험). ② 행 단위 upsert 비용 +2.5 ms/행 → refresh 보통 경로 두 문장으로 +1.1 ms/행.
  ③ 따라잡기가 규칙을 두 번 계산 → 한 번. ④ trigger 생성 잠금 순서가 writer와 반대(교착) → `LOCK TABLE features,
  source_links` 먼저. ⑤ 공개 view `source_raw_data`의 셋째 규칙 사본 → 유지 표로. ANALYZE·receipt는 창 밖으로,
  fillfactor 90.
- 합성 prod 규모(44.2만, 실제 dataset 분포, 로컬 PG18, 통합 시험과 같은 상자): provider asc 7.6 s → 3.9 ms, desc 2.5 ms, 22만
  번째 cursor 5.6 s → 3.0 ms, 드문 dataset + 이름 28.8 s → 2.1 ms, provider + MOIS 3.6 s → 298 ms, name·kind 회귀 없음. F10
  3.2 s·0건. 쓰기(운영 모양 — 연결 하나에 한 문장 upsert): 새 primary +1.1 ms/행, 같은 값 재적재 차이 없음.
- 시험: `tests/integration/test_feature_primary_sources_sync.py`(쓰기 종류별 사본=규칙, data-modifying CTE, replica 역할·런타임
  login, view 술어 push-down, 따라잡기 SQL 복구, 두 transaction 경쟁 2순서), `test_admin_feature_list_sort.py` 규칙·계획 갱신,
  unit SQL 모양·F10 순서. head 오라클·migration graph·runtime 권한 표 갱신.

## 2026-11-27 — 관리자 feature 목록 정렬 지연(kind·provider·issue_count 12~39 s)

- 근거: 2026-11-25 live e2e에서 `GET /v1/admin/features?sort=issue_count`가 "Failed to fetch". API `slow_request`는
  `db_statements=1`·`db_ms`≈전체(18~39 s, PSI io 60~75%). n150 읽기 전용 `EXPLAIN (ANALYZE, BUFFERS)`(유휴): `kind` 18.6 s·
  `provider` 13.2 s·`issue_count` 12.7 s, 버퍼 900만 hit — 부하는 증폭일 뿐 원인은 질의 모양이었다(`name`·`updated_at`은 ms).
- 원인: 표시용 LATERAL(대표 원천 다섯 표 + 이슈 jsonb 집계)이 `base` 안에 있어 정렬 키가 인덱스를 못 타면 필터 통과 feature
  전부(43만)마다 두 LATERAL을 돈 뒤 top-N을 골랐다.
- 수정(`admin_feature_repo._admin_features_sql`): 키 단계(`base`: 필터+`sort_key`) → `page`(keyset·LIMIT) → 꾸밈 단계(LATERAL은
  페이지 행에만). 키 단계에는 쓰는 것만: `issue_count` 정렬·`has_issue`면 건수 LATERAL, `provider_dataset_id`면 대표 원천
  LATERAL, `provider` 정렬이면 대표 원천을 `DISTINCT ON` 집합 선택(같은 FROM·순서 조각 — 마지막 키가 PK라 같은 행). 목록 문장
  동안만 `plan_cache_mode=force_custom_plan`·`jit=off`(T-READ-12 방식) — 같은 연결 6번째부터 generic plan이 `provider`를
  10~13 s로 되돌렸고, `kind` 0.6 s 중 0.5 s가 JIT 컴파일이었다.
- 함께 고친 결함: cursor가 응답의 원문 이름을 싣고 keyset은 `lower(name)`과 비교했다(en_US `'gs25' < 'GS25'`) — prod 실측 같은
  이름 4건이 asc 1건, desc는 같은 행 무한 반복. 이제 cursor는 SQL `sort_key` 값.
- 실측(prod 읽기 전용, 같은 연결 8회): `kind` 0.13 s·`issue_count` 0.55 s·`provider` 2.1 s, `issue_count`+`has_issue`+`kinds`
  29.3→2.7 s. 옛/새 결과 prod 15 조합 3쪽까지 값 동일, 적대 리뷰의 차등 시험 4,320 조합 일치. 잔여(후속 후보): `provider` 정렬은
  hash 노드 ~127 MB를 쓴다 — 대표 원천을 쓰기 경로에서 유지하면 인덱스 keyset이 된다. 드문 `provider_dataset_id` + 이름 정렬 ~3 s,
  `has_issue`의 EXISTS화·`issue_count`의 GROUP BY join화도 후보(종전보다 느린 조합은 없음).
- 시험: `tests/integration/test_admin_feature_list_sort.py`(정렬×방향 page 1·2·3 합=전체, 정렬 순서, 대표 원천 일치, 꾸밈
  LATERAL이 페이지 행만), unit SQL 모양·cursor·plan mode. `test_t212d`의 이름 정렬 gate는 최상위가 아니라 `page`의
  `Limit` 아래에 `Sort`가 없는지 본다. `test_candidate_arms_use_admin_trigram_indexes`는 앞 시험의 rollback
  행으로 autoanalyze가 돈 뒤 다른 B-tree 훑기를 골라 깨졌다 — plain index scan도 끄고 본다. journal 2026-10-14~24 70절을
  `archive/journal-2026-10k.md`로 분리(바이트 단위 재구성 검산, 링크만 재기준화). OpenAPI·migration 없음.

## 2026-11-25 — Map 읽기 전용 live 스펙 drift 정비(운영 최종 e2e 후속)

- 근거: 2026-11-25 n150 운영 최종 e2e(읽기 전용 live 스펙, chain16 D1 방식 — root env에서 D1 6개 키만, 쓰기 스펙 제외,
  workers=1). 코드 회귀는 없고 실패는 전부 테스트 drift였다.
- `features-detail` 31건 404: `_fixtures.ts` `FEATURE_IDS`가 재생성 전 스냅샷. 새 `e2e/live/_live-feature-sample.ts`가 실행
  시점에 `GET /v1/admin/features`(kind별 active·published·valid, 이름순 25건, round-robin)로 표본을 뽑고, 스펙은 slot
  번호(`sample #07`)로 돈다(실제 id는 annotation). 재생성과 무관하다. 상세 상단 바의 옛 `Admin` 링크 → `Feature 목록`
  (상단 바 동작 영역으로 scope — 사이드바에도 같은 이름이 있다).
- 화면 이름 drift(`uploads-backups-poi` 34건·`reviews` 29건): 새 `e2e/live/_admin-nav.ts`가 h1·사이드바 링크를 nav
  정본(`src/lib/admin-nav.ts`)에서 읽는다(`Offline uploads`→`오프라인 업로드`, `POI cache targets`→`POI 캐시 대상`,
  nav `Issues`→`이슈`). issues 필터는 `이슈 검색`·`이슈 심각도 필터`. 리뷰 큐 pager는 keyset CursorPager(첫 페이지·
  다음 페이지만, `마지막 페이지` 없음)라 pager nav 두 벌·버튼 접미 일치로 보고, `다음` 활성은 첫 목록 응답의
  `next_cursor`와 같은지로 본다(데이터 무관). 보강 상세는 `detail` 버튼이 아니라 행 클릭으로 열린다. offline-uploads
  필터는 `provider dataset ID filter`(정수) 한 칸 — 입력이 목록 GET `provider_dataset_id`로 나가는지 본다.
- `features-input-roundtrip`: 정렬 `status` 옵션이 사라져 60초 타임아웃 — 정렬 컬럼을 select의 option에서 런타임에 읽는다.
- `ops-consistency-drilldown-roundtrip`: `provider=`는 #966 이후 router가 받지 않아 조용히 무시됐다 —
  `provider_dataset_id` 드릴다운으로 바꾸고 `provider_dataset_id=0`이 422인지도 본다.
- `features-map`: maplibre-gl 6.17.0 npm tarball은 `dist/maplibre-gl-shared.mjs`를 원래 0바이트로 싣고 worker는 단일
  번들이다(tarball 실측). worker는 비어 있지 않아야 하고, shared는 worker가 참조할 때만 비어 있지 않아야 한다. 클러스터
  클릭은 겹친 클러스터가 포인터를 가로채 타임아웃 — 중심점이 가려지지 않은 클러스터를 고르고, 모두 가려지면 Enter로 활성화.
- 적대 리뷰 2인 반영: 화면 h1은 레이아웃이 pathname으로 그려 오류 경계에서도 남으므로 `expectAdminPageLoaded`가 페이지
  자신의 `admin-shell-content`까지 본다. 정렬 옵션 집합은 OpenAPI `AdminFeatureSort` 전체와 같아야 한다. feature 표본은
  kind별 순차 조회·빈 kind 자리는 다른 kind로 채운다. `isVisible` 분기 race는 `.or()` 대기로, 없는 dataset id는 빈 결과.
- 시험: live 스펙만 바뀌었다(앱 코드·OpenAPI·migration 없음). n150 `~/gate-slot.sh` 읽기 전용 재실행(PR 댓글): 최종
  커밋에서 바뀐 6개 스펙 전부 통과(5·13·114·118·171·259), 첫 커밋 run에서 나머지 7개 스펙도 통과. 첫 run의
  `sort=issue_count` "Failed to fetch"는 n150 PSI io 60~75% 중 admin 목록 정렬 18~39초였던 부하성 지연이다(부하 낮은
  run 2는 통과) — 목록 캡처가 이제 같은 요청의 실패를 메시지에 싣는다.

## 2026-11-25 — writer-drain sensor GraphQL을 Dagster 1.13 스키마에 맞춤

- 근거: n150 webserver(Dagster 1.13.24) introspection(읽기 전용) — `stopSensor(id, jobOriginId, jobSelectorId)` →
  `StopSensorMutationResultOrError`(성공 `StopSensorMutationResult.instigationState`), `startSensor` → `SensorOrError`
  (성공 `Sensor.sensorState`). `SensorState` 타입·`sensorOriginId`/`sensorSelectorId` 인자는 없다. 그래서
  `writer_drain_service.py`의 stop/start sensor 문서는 webserver의 검증 단계에서 거부돼(1.13 webserver는 HTTP 400 →
  `post_graphql`의 `raise_for_status` → `DAGSTER_UNAVAILABLE`로 보인다) drain이 sensor를 멈추지도 되살리지도 못했다
  (2026-11-24 freeze 작업 때 기록만 해 둔 것). schedule·run 문서는 맞았다(`stopRunningSchedule(id, scheduleOriginId,
  scheduleSelectorId)`·`ScheduleStateResult`; InstigationState.id는 `<origin>::<selector>` CompoundID이고 1.13 구현은 `id`를
  우선 쓴다 — n150 Map location 61개 instigator 전부 이 모양).
- 고침: sensor 두 문서와 성공 판정(타입·상태 key)을 (kind, start)별 표 하나로. 문서 모양은 #1541 `dagster-freeze.py`가
  n150에서 성공한 것과 같다.
- 시험: `test_writer_drain_graphql_schema.py` — 모듈 소스의 GraphQL operation 문자열 전부(AST로 수집, 인라인 포함)가
  목록 8개와 같고 설치된 `dagster-graphql` 스키마로 `graphql.validate` 통과, 설치 버전 = `constraints-dagster.txt` 핀
  (n150과 같은 1.13.24), 성공 `__typename`이 결과 union 멤버·상태 key가 `InstigationState`, 문서 selection이 판정 표와
  같은지(alias 없음·성공 fragment 안 `<state key> { status }`). `importorskip`을 쓰지 않아 dagster-graphql이 빠지면 실패한다.
  고치기 전 코드에서 sensor 두 문서가 실패함을 확인. `test_writer_drain_command.py`에 네 mutation의 1.13 응답 모양·변수,
  옛 `SensorState`·오류·STOPPED/RUNNING 불일치·null `instigationState` 거부.
- 적대 리뷰 2인(프로토콜 정확성·시험 가드) 조건부 승인. 프로토콜 리뷰가 임시 Dagster instance에서 이 문서들을 실제
  실행해 확인했다(기본 RUNNING sensor stop, 이미 RUNNING start 멱등, 엉터리 originId여도 `id` 우선).
- **남은 결함(이 PR 밖, 소유자 결정 필요)**: restore가 `was_running` 항목을 무조건 `startSensor`/`startSchedule`로 되살린다.
  저장 상태가 없던 코드 기본 RUNNING(`DECLARED_IN_CODE`)은 pause 때 STOPPED 행이 생기고 restore 뒤 저장된 RUNNING 행이 남아,
  나중에 코드 기본값을 STOPPED로 바꿔도 계속 돈다(freeze 도구는 이 경우 `reset*`을 쓴다). 고치려면 조회·스냅샷·digest에
  `defaultStatus`·`canReset`을 넣어야 해 migration과 receipt 계약(`ktm-cache-target-writer-drain/v1`) 변경이 따른다.
  그 밖에 검증 실패(HTTP 400)가 `DAGSTER_UNAVAILABLE`로 분류되는 것도 후속 후보.
- 다음: API 이미지 회전에 싣는다(writer-drain은 one-shot API image command — Manager 코드에는 아직 호출부가 없다). 운영
  mutation은 실행하지 않았다.

## 2026-11-24 — transport export 계약 정렬(#1542 후속): `EXPORT_SOURCE_INCONSISTENT` 상태 job 다음 tick, 주유소 27.5시간

- 근거: transport `docs/map-service-exports-handoff.md`(transport #277 `67eac73`, ADR-013).
- `EXPORT_SOURCE_INCONSISTENT`: producer 권장("다음 tick, 반복되면 경보")을 Valkey 상태 job에 적용한다 — `upstream_signal`이
  이 class를 명시적으로 미준비로 본다(건너뜀 + 나이 판정). 처음엔 예외를 `retryable=False`로 바꿔 feature 적재도 다음
  tick으로 했으나 적대 리뷰(Medium)를 받아 되돌렸다: 주·월 feature 적재에게 다음 tick은 한 주이고, step 재시도의 마지막
  시도(420초)가 `Retry-After` 300초 뒤에 오는 run 안 기회를 둔다(producer는 대개 풀리지 않는다고 본다) —
  `EXPORT_SOURCE_NOT_CURRENT`와 같은 규칙(job 경계가 정한다). 남은 항목 리뷰에서 README 표 위치·모르는 값 규칙 범위·run tag
  문장·이 문구를 고쳤고, `touch_checked` 실패는 run 색을 정하지 않게(best-effort) 했다.
- `EXPORT_QUERY_TIMEOUT`(11번째 code, T4 전용): Map API T4 프록시가 `upstream_unavailable`로 내리는 것을 시험으로 고정.
  Dagster fetcher(T1~T3)는 받지 않는다(오면 모르는 code).
- `Retry-After`는 힌트: 현재 값(SOURCE_NOT_CURRENT 60~3600초·NO_HISTORY 300/3600초)을 예로만 적고 Map은 범위를 가정하지
  않는다(fetcher docstring·ADR-106).
- ADR-106: 주유소 export stale 24시간 → 27.5시간(8시간 tick 두 번 연속 실패까지 200), Map 경고 임계 18시간과의 관계(export가
  200을 내는 18~27.5시간 구간에도 Map은 원천 나이로 빨간 run). 상태 job 실패 metadata 정본 참조를 `upstream_signal`로 정정.
- transport 세션이 남긴 항목: 바뀌지 않은 집합 건너뛰기(`skipped=unchanged`)에서 `touch_checked`로 확인 시각을 세대 meta에
  남긴다(metadata `checked`; 판정 나이는 원천 시각 기준이라 그대로). 모르는 값 규칙 통일 — 원천 응답·서비스 세대에서 읽는
  값은 key를 언제나 싣고 모르면 `""`·`-1`(`transport_problem_code`·`transport_retry_after_seconds`·
  `transport_retry_after_cap_seconds` 포함), 재지 않은 계측(`transport_http_*`·`transport_server_*`·`upstream_requests_min`)만
  key를 뺀다. dagster README에 상태 job metadata 키 표. run tag 두 개(`skipped=unchanged` 포함)는 #1542에 이미 들어갔다.
- 시험: `test_upstream_signal.py`(inconsistent는 retryable과 상관없이 미준비), `test_transport_state_jobs.py`(unchanged
  `touch_checked`, 모르는 값 ""·-1), API
  `test_service_transport_router.py`(T4 `EXPORT_QUERY_TIMEOUT`). OpenAPI·migration 없음.

## 2026-11-24 — 관리자 프런트 ui 0.2.6(VirtualTable 선택 칸 44px) 채택과 dedup 선택 칸 e2e

- #1547(`f5fdeba`): `@kor-travel/ui` 0.2.5→0.2.6·tokens 0.1.6→0.1.7(common #83 `05d7f91`, main docs run 45141922011
  artifact 14803131043; 세 tgz `sha256sum -c` OK, SRI가 catalog #84 `309b881`과 같음)을 vendor하고 guard·`common-ref`를 `309b881`로 올렸다.
  toast 0.1.6은 Map이 쓰지 않아 받지 않았다. lock은 두 tgz의 version·resolved·integrity와 ui peer(tokens 0.1.7)만 바뀌었다.
  다른 PR이 진행 중이라 그 PR은 vendor·package·guard만 바꿨고, 이 절과 아래 e2e는 뒤따라 넣었다.
- 0.2.6에서 Map 화면에 닿는 것: VirtualTable 선택 칸이 md 미만에서 폭 44px·최소 높이 44px(`h-11`)가 되어 체크박스 터치
  영역(0.2.5의 `max-md:after:-inset-[15px]`)과 칸 폭이 일치한다. Map `DataTable`은 공통 `VirtualTable` 재수출이라
  `/admin/features/dedup-reviews` 행 선택 칸이 그대로 바뀐다(데스크톱 24px 불변). Dialog 제목 `pr-7`은 닫기 버튼을 그릴
  때만인데 Map `DialogContent` wrapper는 `showCloseButton=false`라 변화 없음, AccordionContent `overflow-clip`은 Map이
  Accordion을 쓰지 않아 무관.
- 시험: `dedup-reviews-actions.spec.ts`에 `row select cell touch target @390px/@1440px`를 더했다. 390px은 칸 폭 44px·높이
  44px 이상, 체크박스 중심에서 상하좌우 21px 지점의 `elementFromPoint`가 모두 체크박스, 칸 오른쪽 밖 1px(옆 칸)은 아님, 왼쪽
  21px 지점을 실제로 누르면 행 상세 대화상자가 아니라 "1개 선택됨". 1440px은 칸 폭 24px. #1547 때 n150 사본에서만 돌린
  일회성 probe를 바탕으로, 옆 칸 누수 판정과 실제 클릭을 더해 정식 시험으로 만들었다. n150 `~/gate-slot.sh` mocked 실행 결과는 PR 댓글.
- OpenAPI·마이그레이션 변경 없음. 배포하지 않았다(부모 통합 회전).

## 2026-11-24 — 상태 적재 job: 상류 미준비는 건너뜀·나이로 판정, weather export 읽기 줄 세우기 (감사 §4 #9)

- 근거: 감사 보고서 §1.3 P1·P2·§3 + n150 Dagster(읽기 전용) 재측정. Map 실패 run 389건 중 상한 초과 124건(`weather_state_current`
  97 — 79건이 W5 :41과 겹친 :40 회차). 재시도 원인 `TransportExportNotCurrent` 220·`_WeatherUnavailable` 119·
  `DagsterExecutionInterruptedError` 100(전부 weather 상태 job — retry policy가 있으면 run 상한 취소도 재시도로 넘어간다)·
  ReadTimeout 39·ConnectError 22. 부모 단독 측정: current 전량 23페이지 p50 20.5초/페이지·합 460초 + 경합 503 7회 = 706초,
  Map grouping 0.4초. weather 조사: 페이지마다 전체 scope 상태·승인 선택 재검증(SQL 82문장), 23페이지는 weather
  `MAX_PAGE_SCOPES=128`, "경합" 503은 statement_timeout 5초 초과, :41 W5 동시 읽기가 current 페이지 간격을 2~3배로.
- 새 모듈 `kortravelmap.dagster.upstream_signal`(ADR-114 "2026-11-24 개정"): 상류 미준비(provider 예외 `retryable=True`·무응답
  전송 오류·HTTP 429/5xx)는 `skipped=upstream_not_ready`(세대 유지, step 재시도 없음), weather 200+stale은 교체, 교체 거부·
  transport 0건은 `skipped=refused`. 모든 결과에 `upstream_state`·서비스 세대·`served_age_seconds`·`stale_alert`를 싣고 run tag
  둘을 언제나 쓴다. **run 결과는 서비스 세대 나이가 데이터셋 `max_age`(REST stale 기준)를 넘었는지로 정한다** — 넘으면 재시도 없는
  실패. 상태 op에서 `RetryPolicy`를 뺐다(Valkey 연결 실패만 op가 `RetryRequested`).
- weather: Valkey 공용 자리 `weather.export_read`(동시성 1, `ValkeyStateStore.shared_lease`)로 원천 읽기를 줄 세우고, 발화를
  벌렸다(W5 :41→:05, 단기 :30→:50, 중기 :40→:50). 503 페이지 재시도는 같은 cursor로 7회·대기 합 180초(±20%), 다음
  페이지를 상한 안에 못 끝내면 스스로 멈춘다(`weather_export_too_slow`). `weather_state_current` 상한 480→600초는 weather 수정
  전 임시책(뒤에 되돌림). page size·ETag는 손대지 않았다(weather 쪽 수정 뒤 별도).
- P2: tag 없던 Map job 7개에 `dagster/max_runtime`(cache_target_snapshot_gc 3600, managed_file_scan 3600,
  manual_provider_dedup_detection 3600, consistency_dedup_refresh 10800, full_load_batch_consistency_gate 10800,
  mois_localdata_source_sync 21600, offline_upload_load 21600 — 앞 둘은 표본 부족으로 전역과 같게 명시). 지수 backoff RetryPolicy
  둘(feature 적재·maintenance)에 `Jitter.PLUS_MINUS`(±delay). "lock busy가 SUCCESS로 끝나고 15초 뒤 새 run"은 큐 requeue에
  not-before가 필요해 큐 재시도 작업과 겹치므로 이 PR에서 뺐다.
- 적대 리뷰 2인(Dagster 의미·운영 안전) 반영: 미준비도 나이 기준으로 빨갛게(설정 오류가 영영 초록이 되지 않게), httpx 분류 축소
  (scheme 없는 주소는 실패), 계약 위반이 재시도 가능한 원인보다 우선, tag 항상 기록, 기준 = 읽기 `max_age`, 고정 간격 단발 재시도엔
  jitter 제외, GC 상한 3600.
- transport #265(`30aed17`, ADR-013 2026-11-24 개정) 반영: 전국 활성 돌발 0건은 transport가 성공으로 게시하지 않고 export가
  503 — Map은 상류 미준비로 건너뛴다. `transport.highway_incidents` guard의 "기준 미만이면 0건 허용"을 없애고 절대 하한 1건을
  방어선으로 남겼다(옛 transport·계약 위반의 200 + 0건은 거부 → 나이 규칙).
- **소유자 결정(2026-11-24) "나이 기준 혼합"과 #1549 합침**: run 결과 기준을 읽기 `max_age`에서 job spec 경고 임계
  (transport settings — 주유소 18시간·휴게소 유가 9시간·돌발 20분·휴게소·공항 2일, 원천 수집 시각 기준; weather spec 2시간~2일,
  Map 적재 시각 기준 — weather `source_collected_at`이 지역 관측망 등 가장 늦은 원천에 끌려가서다. 표는 ADR-114 개정 절)로
  바꿨다. transport 세션 PR #1549(transport export 503 code 분류·HTTP 층 재시도·바뀌지 않은 주유소 집합 건너뛰기·요청 계측)를 이
  PR로 가져와 같은 자리(`transport_state.py` fetch 실패 처리)를 하나의 의미로 맞췄다 — `TransportSourceNotCurrent` 4종·
  `TransportExportBusy`(대기 상한 초과 포함)·`EXPORT_SOURCE_INCONSISTENT`·code 없는 503은 상태 job에서 상류 미준비(건너뜀)로,
  `EXPORT_DISABLED`·`EXPORT_TOO_LARGE`는 재시도 없는 실패로. 그 PR의 `outcome=skipped_upstream_not_current` 실패 경로는 걷었다.
  feature 적재 asset 쪽 분류는 #1549 그대로다.
- 시험: `test_upstream_signal.py`(새), `test_transport_state_jobs.py`·`test_weather_state_jobs.py`·`test_weather_forecast_delta_jobs.py`·
  `test_definitions.py`(모든 job run 상한, 비-feature schedule 다음 tick 전 회수), integration `test_valkey_{transport,weather}_state.py`
  (거부·나이, 공용 자리 동시성·갱신·대기). OpenAPI·migration 없음. 관리자 화면 변화 없음(e2e 대상 아님).

## 2026-11-24 — 공용 run 큐 우선순위 `dagster/priority`(수집 실패 감사 §2.6 #9·§4 #13)

- 배경: 감사 §2.6 #9 — 공용 Dagster 큐에 `dagster/priority`가 없어 10분 고속도로 돌발·30분 weather 현재 상태가
  매월 적재·GC와 같은 FIFO 줄에 섰다. 소유자 결정(2026-11-24)으로 두 plane 공통 규칙이 생겼다(정본: Manager
  `docs/dagster-tenant-fairness.md`): 10 = 1시간 미만 정기 수집·상태 적재, 5 = 1시간 이상·하루 미만 정기 수집,
  0 = 하루 이상·정리·유지보수·검증·수동. 참고 구현은 transport `JOB_PRIORITIES`.
- 구현: `kortravelmap.dagster.run_priority.JOB_RUN_PRIORITIES` 한 표(job 51개 전부 명시)와 `run_priority_tags()`.
  각 모듈의 job 정의 tag(또는 job 공통 tag 상수)에 펼쳐 넣었다 — Dagster가 schedule·sensor `RunRequest`·GraphQL
  `launchRun` tag를 job 정의 tag 위에 덮어 run tag를 만들므로 모든 실행 경로에 실린다. 표에 없는 job은 code
  location 로드에서 `KeyError`. 탐침(`map_run_heartbeat`)은 상대 import 금지(탐침 lint) 때문에 값을 직접 적는다.
  schedule tag로도 쓰이는 공통 상수(maintenance·file scan·dedup·MOIS 원천)에는 넣지 않고 job 정의에서만 펼친다 —
  공용 규칙이 "RunRequest가 같은 key를 덮어쓰지 않게"다.
- 분류(코드 cron 기준): 10 — `transport_state_highway_incidents`(10분)·`weather_state_current`(:25·:40). 5 —
  transport 유가 둘(매시), weather 초단기·일 요약(매시)·단기·외부(3시간)·중기(하루 4회), 산사태 notice(하루 6회).
  0 — 매일 이상 feature 적재 28개·MOIS 원천 동기화, 매일 상태 적재(휴게소·공항·weather 위치), 매시 GC·6시간 file scan(정리),
  큐 worker·offline upload·batch gate·dedup·completion·탐침. 큐 worker(PinVi cache target·관리자 갱신)는 규칙 표에
  없는 대화형 요청이라 0으로 두고 소유자 결정을 기다린다.
- 시험 `packages/kor-travel-map-dagster/tests/test_run_priority.py`: 정의된 job 집합 = 표, 모든 job 정의 tag =
  표 값 ∈ {0,5,10}, 수집 job의 표 값 = 코드 cron 평균 간격에서 따로 유도한 규칙 값, 비수집 job = 0, 모든 schedule
  tick(coalescing 포함)·큐·MOIS 이어 달리기 요청을 daemon의 run tag 합성(`{**job.run_tags, **request.tags}`,
  Dagster 1.13.24 소스 확인)에 넣은 값 확인, 모든 schedule·sensor 요청(큐·MOIS 이어 달리기 실제 판정 함수·completion)에
  key가 없는지, key를 손으로 적는 모듈이 표·탐침 둘뿐인지(정적). 표·job tag·요청 tag·cron을 일부러 틀린 변이 9종이 모두 빨강(리뷰어 재실행).
- 적대 리뷰 2인(분류·실행 경로 / 시험·tag 상호작용·문서): rebase 충돌 표식이 문서 3곳에 남은 것, geo 릴리스 sensor의
  `RunRequest` 덮어쓰기가 Manager 정본 §3("RunRequest가 같은 key를 덮어쓰지 않게")과 어긋남(덮어쓰기 제거 — 산사태
  재지오코딩 run 1건은 5), schedule tag 상수에 key가 실림, MOIS 원천 동기화가 수집 분류 대조에서 빠짐(cron 상수로 뽑아
  넣음), MOIS·completion 요청 시험이 실제 생성 경로를 안 거침, 수동 실행 의미 문서화, CHANGELOG 효과 과장을 고쳤다.
  completion sweep(산사태 root도 완결)과 탐침을 0으로 둔 판단은 표에 주석으로 남겼다.

## 2026-11-24 — Map Dagster freeze 도구 리뷰 후속 2차(#1552 리뷰)

- 근거 확인: 최신 `origin/main`(1dde1da37)과 열린 #1542·#1548·#1549·#1550·#1551은 `scripts/n150/dagster-freeze.py`를
  건드리지 않는다. 지적 8건 모두 코드로 사실을 확인했다(1·8은 같은 결함).
- rollback 안내(P3 둘): `cmd_freeze`가 webserver 조회를 스냅샷 파일 검사보다 먼저 해, 이미 있는 남의 파일(창 스냅샷)로
  부른 호출이 webserver HTTP 500에 2로 끝나며 그 파일의 unfreeze를 권했다(정상이면 3). 파일 검사(있음·`--resume` 없음
  거부, `--resume`인데 없음 거부, 나이 검사)를 webserver 앞으로 옮기고, `main`도 "호출 전에 없던 파일이거나
  `--resume`"일 때만 `rollback:`을 찍는다. 수정 전 스크립트에 새 시험을 돌려 2(`gave up … HTTP 500`)로 재현했다.
- 상태 run과 회전(P3 둘): `DefaultRunLauncher`의 run worker는 code-server의 자식이라 회전이 돌던 상태 run을 끊고, 끊긴
  run의 Valkey 적재 잠금(`set(nx, ex=ttl)`)은 TTL(상한 + 660초)까지 남는다. #1541 판은 상태 run도 비운 뒤 회전했으니
  회귀다. `freeze --include-state`(상태 schedule도 멈추고 그 run도 기다린다 = #1541 판 동작)를 더해 호스트 회전과 공용
  PG 재생성에 쓰게 했다. 창 안 회전도 회전 전용 파일 + `--include-state`면 상태 schedule만 멈추고 되살려 창과 겹치지
  않는다(시험). 기본 freeze의 마지막 `after:` 줄에 `state_runs=N(기다리지 않음)`을 따로 찍는다.
- 회전 끝 unfreeze(P2): 회전 직후 webserver는 location을 다시 싣기 전까지 `repositoryOrError`에
  `RepositoryNotFoundError`(HTTP 200)를 낸다(dagster_graphql `fetch_repository`, `has_code_location` 거짓). 전송 층은 5xx만
  다시 시도해 unfreeze가 곧바로 2로 끝나고 Map이 얼어 있는 채 남았다. `LocationNotLoaded`로 갈라 unfreeze가
  `--location-wait`(기본 300초)까지 기다리고, 1·2로 끝나 읽히는 스냅샷이 남으면 `retry:` 줄을 찍는다. README에 unfreeze
  종료 코드 규칙(2 다시 돌림·1 확인 뒤 `--accept-missing`·3 나이, 0이 아니면 알린다)을 더했다.
- 문구(P3 둘): "상태 job은 Map PG를 읽지도 쓰지도 않는다"는 틀렸다 — run 프로세스(gRPC 서버가 `spawn`으로 띄운다)가
  정의를 import할 때 `cron_for_schedule`이 `ops.dagster_schedule_overrides`를 읽고, compose가 그것을 필수로 둔다.
  "쓰지 않는다 + import 읽기 하나"로 도구·README·runbook·시험 docstring을 고쳤다. 패키지 시험은 schedule tag와 상태
  모듈 소스(`pg_dsn`·`AsyncKorTravelMapClient` 없음)까지 보고, docstring은 무엇을 보고 무엇을 못 보는지 적는다.
- 가짜 webserver(P3): tick 조회가 질의에 있는 필드만 싣는다. 질의에서 `skipReason`을 지운 돌연변이가 이제
  `test_a_skipped_tick_with_a_reason…`에서 죽는다(전에는 살아남았다).
- 시험: `tests/unit/test_n150_dagster_freeze.py` 55건(+9), `test_freeze_skips_state_jobs.py` 3건 — WSL venv(dagster
  1.13.24). n150 접속·실제 freeze는 하지 않았다.

## 2026-11-24 — Map Dagster freeze 도구 리뷰 후속(#1541)

- 따라잡기 판정(P2): Dagster 1.13 run-status sensor 감싸개(`run_status_sensor_definition.py`)는 사건 하나에 사용자
  함수가 값을 돌려주면 그것을 내고 tick을 끝낸다. `feature_update_request_failure_sensor`는 실패 사건마다
  `SkipReason(message)`를 돌려주므로 그 tick은 SKIPPED(사유 있음)이고 사건 하나를 처리했다. 처리할 사건이 없던 tick은
  감싸개가 아무것도 내지 않아 daemon이 사유 없이 SKIPPED로 남긴다(`_daemon/sensor.py`). 도구는 tick의 `skipReason`을
  함께 읽고 사유 없는 SKIPPED만 센다. feature_operation_* sensor는 `SkipReason`을 내지 않는다(reaction → SUCCESS).
  가짜 webserver 시험으로 먼저 재현했다(사유 있는 SKIPPED 두 번에 FREEZE_OK).
- Valkey 상태 schedule(P2·P3): `weather_state`·`transport_state` 모듈의 job은 `kor_travel_map_client`를 요구하지 않고
  operation tag가 없어(run-status sensor가 panel-only로 지나간다) Map PG에 쓰지 않는다(HTTP export·Valkey만, 정의
  import의 schedule override 읽기는 있다 — 2차 정정).
  freeze가 이 12개를 멈추면 창 동안, 그리고 Dagster가 놓친 tick을 따라잡지 않아 하루 한 번 도는 3개(locations·
  rest_areas·airports)는 unfreeze 뒤 최대 약 24시간 낡았다. 보충 실행(unfreeze가 launchRun) 대신 대상에서 뺐다 — 창 안
  낡음도 없애고 mutation을 늘리지 않는다. 접두어(`STATE_JOB_PREFIXES`)로 schedule을 launcher·이어 하기 거부·FREEZE_OK
  판정에서 빼고, run 대기에서 그 job run을 세지 않는다. 스냅샷은 전부 적어 이전 판 스냅샷도 그대로 되살린다.
  `packages/kor-travel-map-dagster/tests/test_freeze_skips_state_jobs.py`가 접두어 = 상태 job·schedule, 그 job의 PG 경로
  없음을 정의로 대조한다(루트 시험은 경고를 오류로 바꿔 Definitions 로드의 BetaWarning을 억제해야 해서 패키지 시험에 둠).
  열린 #1542(상태 job 상류 신호)도 PG 경로를 더하지 않는다(diff 확인).
- 창 안 회전 안내(P2): 안내대로 회전 전용 파일로 새 도구를 부르면 FREEZE_OK 상태에서 freeze가 "이미 얼어 있다"(3),
  unfreeze가 스냅샷 없음(2)으로 늘 실패했다. 회전 스크립트는 저장소에 없고(호스트 전용), 창 안에서는 창 freeze가 이미
  덮으므로 중첩 freeze가 필요 없다. 그 거부는 얼어 있는 상태를 스냅샷하는 사고를 막는 의도된 안전 장치라 도구가 아니라
  안내를 고쳤다 — "회전의 freeze·unfreeze 단계를 뺀다". 거부 메시지도 그렇게 알린다.
- P3: 자동 회전 스크립트의 종료 코드 규칙(0 회전·3 아무것도 안 바뀜·1/2 스냅샷 있으면 unfreeze로 접기)을 README에
  적고, freeze가 1·2로 끝나면 `rollback:` 두 줄을 찍는다. `--resume`은 스냅샷 RUNNING인 launcher가 다시 켜진 것을
  거부하지 않으므로(prod에서는 Map schedule 대부분이 스냅샷 RUNNING) runbook의 "거부(3)로 알린다"를 고치고 `note:`로
  이름을 남긴다.
- 시험: `tests/unit/test_n150_dagster_freeze.py` 46건(+8), `test_freeze_skips_state_jobs.py` 2건 — 로컬 WSL venv(dagster
  1.13.24). n150 접속·실제 freeze는 하지 않았다.

## 2026-11-24 — 큐 요청 재발행 후속: 상한·종결 후처리·실패 run 표시(#1544 리뷰, PR #1551)

- 배경: #1544(큐 요청 일시 실패 재발행, alembic 456)를 머지 뒤 두 관점으로 리뷰했다. 지적마다 최신 main(#1546 event
  clock slot 포함)에서 코드로 다시 확인했다.
- 실패 run이 SUCCESS로 보이던 것: executor가 결정적 실패를 `failed`로 닫은 뒤 scope/request lock 정리 중 연결이
  끊기면 op는 일시 DB 실패를 받고 재발행을 시도한다. 상태가 이미 종결돼 재발행은 0행이고, op는 `state_changed`로 성공을
  돌려 Dagster run이 SUCCESS, failure sensor 알림이 없었다. 이제 재발행이 0행이면 request를 다시 읽어 이 generation이
  `failed`면 그 오류로 run을 실패시킨다(metadata에 `failure_class`를 싣지 않아 sensor는 닫힌 request를 건드리지 않고
  알림만 보낸다). generation 전진·queued·done이면 종전처럼 성공.
- failure sensor의 재발행 상한: op가 재발행을 기록하지 못하고 죽으면 sensor가 대신 재발행하는데 실패 단계를 몰라 기본
  5회를 썼다(op는 provider 갱신 단계에서 2회). `run_failure_detail`이 op Failure metadata의 `stage`도 꺼내고, sensor가
  op와 같은 `_max_retries_for_stage`로 고른 상한을 `fail_update_request(max_retries=…)`에 넘긴다.
- 종결 후처리: executor 밖 종결(재발행 소진·TerminalizationFailed·RUN_FAILED)의 후처리를 relay `failed` →
  cache target `last_failed_at` → import job event 세 단계로 나눴다. 단계마다 자기 transaction이라 import job event
  쪽 실패(trigger 거부 등)가 relay를 되감지 않는다. `last_failed_at`은 executor 종결과 같이 활성 target(삭제·갱신 끔·
  refresh 끔 제외)에만 찍는다 — 계획이 없으므로 scope key로 고른다(`mark_poi_cache_target_keys_refresh_failed`).
  `poi_cache_targets` 갱신은 alembic 458 전에는 `dataset_projection` live topic 행을 기다릴 수 있어 상태 전이 transaction에
  넣지 않았다.
- 시간 상한: #1546 뒤 event clock은 `SKIP LOCKED` slot이라 리뷰가 짚은 "event clock 30초 × 2" 대기는 더 없다. 다만
  relay stream lock helper가 그 transaction의 `lock_timeout`을 0(무제한)으로 되돌려 relay 뒤 문장의 대기는 묶여 있지
  않았고, 이번에 더한 target 갱신은 live topic 행을 기다릴 수 있다. 최종 형태는 아래 2차 리뷰 항목이다 — 저장소 공용
  `transaction_deadline`·`apply_transaction_limits`(ADR-112)로 묶는다.
- 2차 리뷰(같은 PR, 이 세션의 두 관점 리뷰). 지적 9건 중 아래를 고쳤다.
  - failure sensor 마감: 첫 판은 후처리에만 별도 상수(문장 5초·전체 20초)를 걸었고, 상태 전이는 Dagster 엔진 기본값
    (`lock_timeout` 30초, 재발행 SQL은 `FOR UPDATE OF request, job`으로 행 둘)으로 돌았다. ADR-112는 run-status sensor
    반영을 20초 예산·transaction마다 `lock_timeout` min(5초, 남은 − 4초)로 정했다. 이제 sensor가
    `transaction_deadline(+20초)`과 `asyncio.timeout(+23초)`으로 `fail_update_request` 전체를 감싸고, client는 상태 전이
    transaction마다 `apply_transaction_limits`를 부른다(마감이 없는 op 경로는 그대로).
  - 후처리 상한: 전체 마감은 `transaction_deadline`(호출자 마감이 더 이르면 그쪽), 시도마다 8초 마감에서 ADR-112 규칙
    (문장 5초·lock 4초)을 건다. 문장마다 `statement_timeout`이 새로 걸려 relay처럼 문장이 여럿인 시도는 마감을 넘길 수
    있었다 — 시도를 그 마감에서 `asyncio.timeout`으로 끊는다.
  - 누적 상한: `retry_count`는 launch 실패 재발행도 센다. provider 단계 상한(2회)을 단계별로 따로 셀지 정했다 — 누적에
    건다(따로 세면 열·migration이 필요하고, 이미 재발행을 거듭한 요청을 provider 단계에서 더 미루지 않는 편이 상류
    쿼터에 안전하다). 대신 종결 메시지가 상한만 적어 실제 누적과 어긋났다(`재발행 2회 소진`인데 누적 4회) —
    `재발행 상한 N회 소진(누적 M회): …`로 바꿨다. mocked e2e(`ops-pipeline.spec.ts`)의 provider 단계 + `max_retries: 5`
    조합도 나올 수 없는 값이라 2회로 맞췄다.
  - relay 시험이 빈 성공이었다: 시험 요청에 relay member가 없어 relay 단계가 아무것도 쓰지 않았다. member를 캡처한
    요청(stream·source head·`capture_cache_target_refresh_members_by_keys`)으로 outbox `failed` 행을 단언한다.
  - 456 회전 안내: 점검(`running` 수) 뒤 sensor가 새 요청을 claim하는 틈, 고아 `running` 행, 실패 시 API 미기동이
    빠져 있었다 — freeze → `pg_locks` 확인 → 회전(실패 시 재기동·원복) → unfreeze 순서로 다시 적었다.
  - 주석 정정: 상한 소진·TerminalizationFailed 종결의 COMMIT 응답만 잃은 경우 op가 맞추는 것은 run 상태뿐이고 relay
    `failed`·`last_failed_at`·종결 event는 쓰이지 않는다. 다시 내는 것은 relay 종결 여부를 보는 reconciler 몫이다(남은
    위험). executor 자신이 종결한 경우와 구분하지 않고 다시 내면 `error_code`가 다른 `failed` relay가 하나 더 생긴다.
  - 사실이 아니어서 고치지 않은 것: "failure sensor 평가 한 번이 실패 run 최대 5건을 처리해 5 × 50초"는 이 sensor에
    해당하지 않는다. Dagster run-status sensor는 sensor 함수가 `None`이 아닌 값을 돌려주면 그 run에서 tick을 끝내고
    (`run_status_sensor_definition.py`의 `if sensor_return is not None: … return`), 이 sensor는 언제나 `SkipReason`을
    돌려준다. 평가 한 번은 run 하나다 — 그 불변식을 시험으로 고정했다. 다만 "60초 안" 문구는 위 마감으로 바꿨다.
- 시험: dagster 단위(`failed` generation이면 run 실패·다른 generation이면 성공, sensor 상한 2회·launch 실패 5회,
  stage 추출, sensor가 20초 이하 마감을 건 채 반영, 걸린 반영을 끊고 알림은 보냄, 평가 한 번에 run 하나 —
  `SkipReason` 대신 `None`을 돌려주는 변이에서 빨강 확인). 통합(PostGIS) — claim 뒤 transient_db 2회 재발행 뒤 "재발행
  상한 2회 소진(누적 2회)", launch 실패 3회 뒤 provider 단계 첫 실패에서 "재발행 상한 2회 소진(누적 3회)", 세 종결
  경로의 `last_failed_at`(활성만), member를 캡처한 요청에서 import job event가 실패해도 outbox `failed` 행이 남음(relay
  단계를 빼는 변이에서 빨강), source head를 쥔 동안 relay 시도가 서버 쪽(`statement_timeout`)·client 쪽
  (`asyncio.timeout`) 마감에서 끊기고 다음 단계는 같은 session으로 이어짐, 마감을 건 상태 전이가 request 행 lock을
  2초에 55P03으로 포기함, target 행을 쥔 동안 후처리가 상한 안에서 끝남(상한·마감을 빼는 변이에서 각각 빨강 확인).
  기존 `test_client_orchestration`·`test_feature_update_repo`·`test_feature_update_executor` 70건 통과.
- 반영하지 않은 것: migration 456 lock 실패는 코드 결함이 아니라 회전 절차라 `resume.md` 다음 단계에 순서를 적었다.
  COMMIT 응답 유실 뒤 후처리를 다시 내는 reconciler는 만들지 않았다(위).

## 2026-11-24 — live topic revision을 commit 직전에 올림·10-22 큐 상황 전체 재현(alembic 458)

- 재현(`tests/integration/test_queue_concurrency_1022.py`, 모듈 전용 DB): 긴 큐 적재(KNPS 탐방로 실제 asset — runner 맨
  앞에서 topic 원본 셋을 쓰고 역지오코딩에서 transaction을 연 채 멈춤) 동안 큐 요청 12건(KNPS point 5·geometry 4,
  국가유산 item·행사, 축제 cache target)을 실제 asset·Dagster LOGIN·`lock_timeout` 3초로 실행기 경로에 태운다.
  456: 12건 모두 `INSERT INTO ops.import_job_events` `LockNotAvailableError`(prod 10-22 서명). 457·458 뒤: 12건 모두
  `done`, 긴 transaction을 기다린 backend 0. 남는 대기는 다른 요청끼리의 `feature-curation-write` fence(설계).
- 첫 판은 "live topic 행은 경합 없음"으로 결론냈다가 적대 리뷰가 뒤집었다: 쓰기 중간 `record_override_geo_stale`
  (`data_integrity_violations` INSERT)과 꼬리의 주소 finding이 `dataset_projection` 행을 commit까지 쥔다. finding 1건 적재를
  꼬리에서 멈추면 cache target resolve 문장이 lock timeout(리뷰 실측). fixture가 finding 0건·geo token 없음이라 놓쳤다.
- 458: 원본 statement trigger는 `ops.ops_live_topic_pending(txid, topic)` 표식만 남기고(`ON CONFLICT DO NOTHING`, 행 수
  무관), `DEFERRABLE INITIALLY DEFERRED` constraint trigger가 commit 직전에 topic 이름 순서로 `revision + 1`을 적용한다.
  ADR-065 receipt는 `SET CONSTRAINTS … IMMEDIATE`로 표식을 먼저 적용하고 읽는다(인과 그대로). slot+SUM은 receipt 인과를
  깨므로 쓰지 않았다 — 후보 비교·남는 것은 `data-model.md` §9.13. 값은 statement당이 아니라 topic을 바꾼 commit당 1.
- 시험: 위 재현 2건(변환 단계 hold·주소 finding 있는 쓰기 끝 hold), `test_ops_live_topic_revisions`의 late commit 3건을
  "기다리지 않고 commit마다 1"로 고침, unit receipt 순서, 구조 계약(`test_alembic_upgrade`). head-schema 재생성.
- 재리뷰 반영: 표식의 첫 deferred 발화가 표식을 한 번 줄 맨 뒤로 다시 넣는다(`ready`) — 쓰기 중간에 생긴 표식이 뒤따르는
  completeness 검사(쓰기 행 수만큼) 내내 topic 행을 쥐던 것(리뷰 실측 3초 검사). 시험 추가: deferred 순서(재넣기 제거 변이에서
  빨강), 실제 `get_dataset_projection_revision` receipt 인과, transaction당 topic +1·표식 누수 0. 표식 표 권한은 SELECT·INSERT·DELETE.
- 남은 것: 큰 첫 적재의 쓰기 단계가 fence 900초 상한을 넘을 수 있다(ADR-113 재검토 조건, 별도).

## 2026-11-24 — Map Dagster 전체 freeze 도구·미기동 schedule 6개 활성 반영(수집 실패 감사 §4 #10·#11)

- #10: n150 `~/freeze.py`는 산사태 schedule과 update-request 큐 sensor 둘만 멈춰, PG에 쓰는 나머지 Map
  instigator 약 42개(MOIS·consistency·GC·file scan·feature 적재 schedule)가 운영 창 안에서 그대로 돌았다.
  `scripts/n150/dagster-freeze.py`(표준 라이브러리, host `python3`)로 저장소 정본을 만들었다. `freeze`는 Map
  location의 모든 schedule·sensor 상태·코드 기본값·저장 여부(`canReset`)를 스냅샷(절대 경로, 0600, fsync 뒤 rename)한
  뒤 launcher(schedule·non-run-status sensor)를 멈추고 Map run(repository tag로 좁힘) 0을 기다린다. 그다음
  run-status sensor마다 run 0 뒤 SKIPPED tick(처리할 사건 없음)을 서로 다른 두 시각에 보는지 보고 run을 다시 센다 —
  `feature_operation_success_sensor`는 completion job run을 **낸다**(적대 리뷰 H1). 그 뒤 run-status sensor를 멈추고,
  그 사이 run이 생기면 되살린 채 1로 끝난다. launcher 정지 실패·대기 초과도 run-status sensor를 켜 둔 채 1.
  기존 스냅샷은 `--resume`(24시간 안)일 때만 이어 쓰고, 스냅샷이 RUNNING으로 적지 않은 것이 지금 RUNNING이거나,
  새 스냅샷인데 RUNNING launcher가 0이면(이미 얼어 있음 — 다른 경로로 재실행) 거부한다(3, 리뷰 H2). `unfreeze`는
  스냅샷의 RUNNING만 되살리되(run-status sensor 먼저) 저장 상태가 없던 기본 RUNNING은 `reset`으로(저장된 행이
  코드 기본값을 덮지 않게, 리뷰 M2), STOPPED(MOIS continuation 등)는 그대로, 스냅샷 없거나 비었거나 count가 다르면
  거부, `missing`은 `--accept-missing`으로만 마치고, 성공하면 스냅샷을 `.restored-<UTC>`로 옮긴다. 주소·인증은
  env에서 읽고 출력하지 않는다(잘못된 URL도 원문 없이 2, Basic Auth는 https·loopback에만, redirect 안 따라감).
  PinVi·concierge location은 읽지도 바꾸지도 않는다. mutation 인자·반환형은 n150 Dagster 1.13.24 introspection으로
  확인했다(`stopSensor(jobOriginId, jobSelectorId)`). 같은 introspection으로 보면 `writer_drain_service.py`의
  `stopSensor(id, sensorOriginId, sensorSelectorId)`·`... on SensorState`는 이 버전 스키마와 맞지 않는다(범위 밖, 기록만).
- #11: 미기동 6개(TourAPI 관광지 daily·표준 지역특화거리·전통시장·국가유산 item·concierge YouTube·transport
  주유소)는 `DISABLED_FEATURE_LOAD_SCHEDULES`에 넣을 문서화된 보류 사유가 없었다(관광지·시장·특화거리는
  T-TOURAPI-LOAD·T-MARKET-LOAD의 "켜기"만 남은 상태, 국가유산 item·YouTube는 기록 없음, 주유소 place는 ADR-114의
  "열린 결정"이지 중지 결정이 아님). 소유자 결정으로 부모가 2026-11-24 prod에서 6개를 켰다. 코드 기본 상태는
  저장소 관례대로 STOPPED 그대로 두고 `schedules.py` 주석·`test_prod_enabled_schedules_are_built_but_start_stopped`로
  기록했다. cron은 바꾸지 않았다(prod가 지금 그 값으로 돈다).
- 시험: `tests/unit/test_n150_dagster_freeze.py` 38건(가짜 webserver에 n150 Map location 실제 구성 61개 + PinVi
  location, 6개 RUNNING 포함 스냅샷·복원). n150 읽기 전용 `status`·`freeze --dry-run`·스냅샷 없는 `unfreeze` 거부
  확인(instigator 61·RUNNING 59, 6개 모두 RUNNING, run-status sensor 8개의 tick 조회), 상대 경로 거부. 실제 freeze/unfreeze는
  돌리지 않았다. 적대 리뷰 2인(상태 기계·운영/보안) 지적을 반영했다.

## 2026-11-24 — import job event clock을 slot으로 나눔(감사 §1.2·#1544 남은 구조 문제, alembic 457)

- 근거(n150 Map DB 읽기 전용 조회): 10-22 큐 요청 12건 중 8건이 `LockNotAvailableError` + `INSERT INTO
  ops.import_job_events`로 끝났다. 8건 모두 04:55~05:04Z claim 직후 약 30초(Dagster 엔진 `lock_timeout`)에 실패했고,
  04:47:51~06:04:08Z 76분 동안 refresh transaction을 연 앞 요청(04:47:52Z `job.heartbeat` event를 쓰고 같은 transaction에서
  적재)과 정확히 겹친다. 전역 singleton `ops.import_job_event_clock`의 row lock이 commit까지 남은 탓이다. 공용 PG에
  `pg_stat_statements`는 없고(`log_lock_waits=on`), 컨테이너 로그는 11-23 재시작 이후뿐이라 그 창의 lock wait 로그는 없다.
- 457: `ops.import_job_event_clock_slots`(identity slot). event statement trigger가 다른 transaction이 잡지 않은 가장 작은
  slot을 `FOR UPDATE SKIP LOCKED`로 골라 +1, 모두 잡혀 있으면 새 slot. reader(`/v1/ops/live` `event_clock_revision`)는
  `SUM(revision)` — 의미·값이 종전과 같다(commit된 event statement 수, 옛 값은 slot 1로 이관). guard는 trigger 밖
  INSERT/UPDATE/DELETE/TRUNCATE 거부. migration은 옛 표를 ACCESS EXCLUSIVE로 잡아(1초) 진행 중인 event transaction이
  없을 때만 값을 옮긴다. 후보 비교(sequence·별도 transaction·지연 잡기·job별 행)는 `data-model.md` §9.1.1 event clock.
- 시험: integration `test_import_job_event_clock_slots.py` — 긴 event transaction 중 다른 job event가 `lock_timeout` 2초
  아래서 기다리지 않음(main 456에서는 55P03), late commit·rollback·UPDATE statement 감지, slot 수 상한, guard,
  `ktm_curation_command_owner`의 새 slot, 456→457 이관(진행 중 writer면 lock timeout으로 거부).
- 적대 리뷰 2인 반영: ① migration이 `ktm_feature_runtime`에 새 표 권한을 직접 준다(별도 process인 ACL 조정 전
  창에서 runtime event 기록이 42501로 전부 실패하던 것 — 실측). ② transaction이 처음 고른 slot을 transaction-local
  설정에 기억해 다시 쓴다(긴 transaction이 더 낮은 slot을 계속 쥐어 동시 3개에 slot 5개가 되던 것). ③ guard 시험은
  23514만 받고 TRUNCATE는 소유자로, slot 시험에 `lock_timeout`(회귀 시 10분 hang 대신 2초 실패).
- 남은 것: `ops.ops_live_topic_revisions`(provider_sync·dataset_projection·dagster_schedules)도 같은 singleton 꼴이지만
  432 snapshot 잠금 순서와 ADR-065 causal receipt에 묶여 있어 이번에 바꾸지 않았다. 큐 경로에서는 cache target 요청의
  `poi_cache_targets` 갱신이 그 행을 잡는다.

## 2026-11-24 — 큐 요청 일시 실패 재발행·상한과 실패 원인 기록(감사 §4 #15·§1.3 P1, alembic 456)

- 배경(`docs/reports/2026-11-23-collection-failure-audit.md`): ① 큐 요청은 일시 DB 오류에도 한 번에 `failed`로
  닫혔다(10-22 한꺼번에 넣은 13건이 `import_job_events` INSERT lock timeout으로 실패 — 전역 단일 행
  `import_job_event_clock`을 긴 적재 transaction이 commit까지 쥔다). ② worker run이 claim 전에 실패하면(launch 실패 —
  n150 fd 고갈) failure sensor가 generation만 +1해 15초 뒤 곧바로 새 run을 냈고 상한·backoff가 없었다. ③ 실패 원인이
  Map DB에 남지 않았다 — request는 `ProviderDatasetRefreshFailure: provider refresh asset execution failed` 한 줄(원인은
  `__cause__`에만), operation root는 `{"kind":"dagster_run_terminal","status":"FAILURE"}` 한 줄.
- alembic 456: `ops.feature_update_requests.retry_count`(≥0)·`next_dispatch_at`. 큐 peek은 `next_dispatch_at <= now()`인
  것만 집는다. 재발행 SQL은 claim 전 `queued`(+run 없음) 또는 그 run의 `running`을 같은 문장에서 queued·generation+1·
  retry_count+1·`next_dispatch_at = now() + min(30분, 60초 × 2^n) × [0.5, 1.0)`로 돌린다. 상한(`FEATURE_UPDATE_MAX_RETRIES`=5,
  약 31분)을 넘으면 같은 상태 술어에서 `failed`로 닫는다(claim 전 `queued`도 — 종전 `finish_update_request`는 running만
  닫아 launch 실패 request가 영원히 재발행됐다). `advance_update_request_generation_after_pre_start_failure`는 지웠다.
- executor: 실패를 `infra/failure_summary.py`로 요약한다 — SQLSTATE(55P03·40001·40P01·08xxx·57P0x·53300)·
  `connection_invalidated`·asyncpg 연결 예외로 **일시 DB 실패**를 가르고(명시적 `__cause__`·`orig`만 따른다,
  `__context__`는 정리 중의 다른 실패일 수 있어 따르지 않는다), 메시지는 SQL 본문·bind parameter·serviceKey·token·DSN
  비밀번호·Bearer를 걷고 300자로 자른다. 일시 DB 실패면 request를 **종결하지 않고** `FeatureUpdateTransientFailure`(분류·
  실패 단계)를 올린다 — 실패한 phase는 이미 되감겼고, 같은 연결로 terminal 쓰기를 하면 끊긴 연결에선 그것도 실패하고
  lock 경합이면 같은 lock을 다시 기다린다. 결정적 실패는 종전대로 닫되 `error_message`가 가장 안쪽 원인을 덧붙이고
  (`… ← 원인 Type: msg`, 머리는 종전 `Type: msg` 그대로), **모든** 실패가 terminal import job event
  (`FEATURE_UPDATE_EXECUTION_FAILED` 또는 provider의 좁은 code)에 분류·원인 연쇄·실패 단계·Dagster run id를 남긴다.
- Dagster 큐 op: `FeatureUpdateTransientFailure`와 claim 전 일시 DB 실패를 **새 연결로** `reschedule_update_request_after_failure`
  에 넘긴다 — 재발행이면 run SUCCESS + output metadata(`retry_scheduled`·다음 발행 시각), 상한이면 `failed`로 닫고 run
  FAILURE. failure sensor: `RUN_FAILURE` 이벤트의 `first_step_failure_event`에서 실패 step·오류 타입·메시지·가장 안쪽 원인을
  storage를 다시 읽지 않고 꺼내(`dagster/run_failure_detail.py`) 메시지와 payload에 싣는다. claim 전 실패는 backoff 재발행
  (상한), claim 뒤 실패(run이 도중에 죽음)는 재발행하지 않고 `FEATURE_UPDATE_RUN_FAILED`로 닫으며 PinVi relay에도
  `failed`를 낸다(종전에는 relay event가 없었다). 재발행 뒤의 PinVi "running" 재통지는 같은 payload라 replay로 접힌다.
- operation root(`dagster_run_terminal`): FAILURE 상태 sensor 반영 때 `failure_reason`·`failed_step`·`error_type`·`error`·
  `cause`를 더한다(reconcile·completion 경로는 이벤트가 없어 종전 모양). member attempt event(`feature_operation.attempt`)의
  `error`에도 분류·메시지·원인·step·run id를 싣는다(종전 code·type뿐).
- 관리자 화면: 실행 상세 이벤트 목록이 위 code 넷의 payload에서 승인된 필드만(분류·DB 실패 종류·실패 단계·실패 step·
  재발행 n/5·다음 발행·Dagster run) 보여 준다(`components/feature-update-failure-detail.tsx`). API·OpenAPI 변경 없음.
- 남은 구조 문제(이번에 고치지 않음): `import_job_event_clock` 단일 행을 긴 적재 transaction이 쥐는 것 — 재발행은 경합을
  분 단위로 기다려 줄 뿐 원인을 없애지 않는다.
- 시험: unit `tests/unit/test_failure_summary.py`, Dagster `test_run_failure_detail.py`·`test_sensors.py`(재발행·상한·결정적·
  원인 메시지), integration `test_feature_update_transient_retry.py`(backoff·peek 숨김·상한·owner·executor 미종결·terminal
  event·sensor 경로 상한), `test_feature_update_repo.py` 재발행 API로 이관, mocked e2e `ops-pipeline.spec.ts`
  "큐 요청 실패 원인·재발행 일정". head-schema.sql·migration graph·forward-only 목록 갱신.

## 2026-11-24 — 다건 호출 provider 호출 단위 재시도·쿼터 결과 코드 분류(감사 §4 #15·§1.3 P0/P1)

- 배경: `upstream_retry.py`의 설명과 달리 적용처는 KHOA 하나뿐이었다. 국가유산(행사 14달·본체 상세 ~4,000건)·
  산림청 페이지·TourAPI 축제/관광지 페이지·서울 책방·표준데이터 공개 파일·concierge export·MCST slug·MOIS LOCALDATA
  업종은 5xx·timeout 한 번에 asset(또는 op) 전체가 실패했고 step 재시도가 처음부터 다시 돌았다
  (`docs/reports/2026-11-23-collection-failure-audit.md` §1.3 P0).
- 새 판정 `dagster/upstream_transient.py`: HTTP 상태가 있으면 408·425·429·500·502·503·504만 일시 오류(2xx·3xx
  상태는 무시 — visitkorea·krforest가 결과 코드 오류에 200을 싣는다), 없으면 lib 분류(`retryable`,
  `failure_kind` network·server·timeout), 그다음 전송 계층 예외, 분류 속성 없는 lib의 일시 오류 타입 선언
  (datagokr `TransportError`·mois `MoisServerError`·mcst `McstNetworkError`), 마지막으로 명시적 `__cause__`.
  쿼터 소진은 언제나 거절. `Retry-After`(header 초·HTTP-date, `retry_after` 속성)를 읽는다.
- `upstream_retry`: `jitter`(equal jitter, 기본 꺼짐 — 상태 job 시험 결정성 유지), `retry_after`(대기 하한, 120초를
  넘으면 예산을 쓰지 않고 원 예외). 예산은 fetcher(dataset)마다 settings 비례 예산(`provider_upstream_retry_budget_*`,
  hard cap 32)이다 — run 공유 예산을 넓히던 첫 판은 적대 리뷰가 "settings 0으로 끄는 스위치가 먹지 않고 같은 run의
  transport·weather 상한까지 올린다"로 잡아 KHOA가 쓰던 방식으로 되돌렸다.
- 호출 지점 정책 `provider_fetchers.provider_call_with_retry`(ADR-006 — client를 감싸지 않고 public 메서드 하나를
  넘긴다): 시도 2회, 15초 기준 backoff + jitter. 적용: 국가유산 행사 달·목록 페이지·상세, 산림청 페이지(휴양림·
  산사태), TourAPI 축제·관광지 페이지, 서울 책방 페이지(키가 경로라 label에 넣지 않음, `SeoulOpenDataError.
  status_code` 추가), 표준데이터 공개 파일(재시도 단위 = 파일 하나, 행 중복 없음), concierge export 페이지,
  MCST slug(CSV를 다 받은 뒤 내보낸다 — 재시도 때 앞 행 중복 없음), MOIS LOCALDATA 업종(업종마다 한 번 commit,
  실패 시도는 session close가 버리고 upsert는 멱등), KHOA(같은 helper로 수렴). 시도마다 `note_upstream_request`
  (페이지네이터가 첫 시도를 세는 자리는 `count_retries=True`로 재시도만 더 센다). MCST slug 실패의 `retryable`도 같은
  판정을 쓴다. 결정적인 httpx 전송 오류(`UnsupportedProtocol`·`LocalProtocolError`)는 재시도하지 않고, datagokr
  `FILE_METADATA_CHANGED`(받는 중 파일이 바뀜)는 파일 단위로 다시 받는다.
- 쿼터(§1.3 P1): datagokr·krheritage `ApiErrorResponse.code`, mois `MoisError.result_code`가 `22` 또는
  메시지 `LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS`면 일일 쿼터(`quota_exhaustion.RESULT_CODE_QUOTA_ATTRIBUTES`,
  모듈 한정). 핀 SHA 소스로 신호가 이미 예외에 있음을 확인해 provider 수정은 필요 없었다.
- 남김: datagokr fileData(odcloud) `iter_pages`는 provider 안 순회라 호출 단위로 못 끊는다(해당 dataset은 활용신청
  미완으로 꺼져 있다). 단건 호출(knps·산림청 SHP)은 step 재시도로 충분해 두었다.
- 시험: `packages/kor-travel-map-dagster/tests/test_provider_call_retry.py`(분류 표·Retry-After·jitter·예산 공유·
  fetcher 9곳·실물 datagokr/krheritage/mois 예외 계약). OpenAPI·migration 없음.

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
