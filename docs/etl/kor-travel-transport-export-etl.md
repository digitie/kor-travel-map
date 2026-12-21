# kor-travel-transport export 적재 — 설계 문서

> [ADR-138](../adr/138-map-retires-transport.md) 이후 교통 연동·적재는 과거 기록이다. 일반 장소 및 참조 ID는 유지한다.

> 이 문서는 **ADR-106**의 세부 설계다. 결정과 상태는 [ADR-106](../adr/106-transport-data-comes-from-kor-travel-transport.md)이 정본이고, 아래의 번호 붙은 결정(`결정 N`·`§N`)도 ADR-106과 같은 효력을 가진다. 근거·대안의 전문과 세부 스펙·구현 기록은 이 문서가 정본이다.
> 아래 본문은 ADR에 있던 원문을 그대로 옮긴 것이며(2026-12-01), `결정 N`·`§N` 번호와 절 제목은 ADR 시절 그대로다 — 코드·문서의 `ADR-106 결정 N`·`ADR-106 §N` 인용은 이 문서의 같은 번호를 가리킨다.
> 본문의 상태 줄은 옮긴 날 기준 기록이다.
> 원 제목: 주유소·유가·휴게소·고속도로 돌발·공항은 kor-travel-transport export에서 받는다

- 상태: accepted (2026-10-02, 소유자 결정)
- 개정: 2026-11-24 — transport 503 problem `code`·HTTP 층 재시도·바뀌지 않은 집합 건너뛰기·요청 계측
  (아래 "개정 2026-11-24" 절)
- 관련: ADR-006(공개 provider client 직접 사용 — wrapper 금지), ADR-053(kor-travel-concierge pull),
  ADR-088(operation 카탈로그 정본), ADR-098(provider identity = `(dataset, kind, natural_key)`),
  ADR-102(migration 전진 배포), kor-travel-transport ADR-013(내부 서비스 export)

### 소유자 결정(원문 요지)

- "Map에서 transport로 얻을 수 있는 것은 transport API로 바꾼다. 필요하면 transport API를 고친다."
- OpiNet은 transport의 브라우저 수집본을 Map 원천으로 쓴다. transport의 유가 stale은 먼저 고친다.
- 공항도 transport로 옮기고 transport가 KPO·ICAO·소재지를 함께 낸다.
- 새 provider 정체성 `kor-travel-transport`(source_kind `internal`, 자연키 그대로)와 identity 재지정 보험.
- prod Map DB는 비어 있다(예상된 상태). shadow 기간 없이 바로 전환하고 rollback 경로에 투자하지 않는다.
- 옛 OpiNet/KREX 적재·의존·env·Manager 키는 같은 PR에서 지운다.

### 결정

1. **원천.** 아래 여섯 dataset은 provider 라이브러리(`python-opinet-api`·`python-krex-api`·
   `python-krairport-api`)가 아니라 transport `GET /v1/service/exports/*`에서 받는다.

   | dataset_key | kind | transport export | 자연키 |
   |---|---|---|---|
   | `transport_fuel_stations` | place | `fuel-stations` | 오피넷 uni_id |
   | `transport_fuel_prices` | price | `fuel-stations`(유종별 최신 가격) | 오피넷 uni_id |
   | `transport_rest_areas` | place | `rest-areas` | `name::route_name::direction` |
   | `transport_rest_area_fuel_prices` | price | `rest-area-fuel-prices` | 휴게소 코드 |
   | `transport_highway_incidents` | notice | `highway-incidents/active` | 사건 단서(기존 규칙) |
   | `transport_airports` | place | `airports` | IATA 코드 |

2. **provider 정체성**은 `kor-travel-transport`(`source_kind=internal`)다. migration `404`가 새 dataset·
   operation·scope를 넣고, 옛 dataset의 `provider_feature_identities`를 같은 `(kind, natural_key)`로 새
   dataset에 옮기고(보험 — prod는 0행), 옛 적재 operation을 끄고 옛 dataset을 비활성화한다. 옛 돌발
   dataset에 source entity가 있으면 중단한다 — 돌발 계보는 dataset 범위 활성 집합으로 닫히므로 identity만
   옮기면 옛 계보가 영구 active로 남는다. 계보 함수 `provider_sync.notice_lineage_key`의 돌발 분기도 새
   dataset으로 옮긴다(`feature_repo._notice_lineage_sql`과 글자 단위 동일).
3. **ADR-006과의 관계.** ADR-006은 *공개* provider client를 감싸는 wrapper를 금지한다. transport는 같은
   플랫폼의 내부 서비스이고, Map은 kor-travel-concierge(ADR-053)와 같은 방식으로 읽는다: HTTP는 Dagster
   fetcher(`provider_fetchers.fetch_transport_*`)가 하고, `providers/kor_travel_transport.py`는 받은 JSON을
   **엄격히** 검사해 변환 함수가 받는 입력 shape(dataclass)로 바꾸는 계약 모듈이다. 정규화 변환은 원천 데이터
   영역별 모듈(`providers/opinet.py`·`krex.py`·`krairport.py`)에 그대로 둔다 — 모듈 이름은 데이터 영역이고
   provider 정체성은 `kor-travel-transport`다.
4. **계약 관계 — pin 없음.** Map은 transport export의 소비자일 뿐이다. transport export는 Map을 위해 있으므로
   Map에 필드·모양이 필요하면 transport API를 직접 바꾼다(같은 PR 쌍, 버전·호환 층 없음, 옛 모양 shim 없음).
   Map은 transport OpenAPI를 vendoring하거나 revision/SHA로 핀하지 않는다(2026-10-03 소유자 결정 — repin
   절차는 과하다). 대신 `providers/kor_travel_transport.py`가 응답을 엄격히 검사해(필수 필드·타입·페이지·
   `collection` 상태) 어긋나면 `failure_kind`(`transport_contract` 등)와 함께 run을 실패시킨다. 파서·변환
   테스트는 Map 소유 대표 응답 `tests/unit/golden/kor-travel-transport/*.json`을 쓴다. transport 쪽 drift 방지는
   transport CI의 `export_openapi.py --check`다.
5. **인증.** `X-Kor-Travel-Transport-Service-Token`(Map `KOR_TRAVEL_MAP_KOR_TRAVEL_TRANSPORT_SERVICE_TOKEN` =
   transport `TRANSPORT_SERVICE_EXPORT_TOKEN`). transport는 토큰과 **접속 주소**(peer, 기본 loopback —
   `SERVICE_EXPORT_ALLOWED_CLIENTS_CSV`)가 모두 맞아야 응답하고 아니면 404다. Map code-server는 host
   network에서 `http://127.0.0.1:14001`로 부른다. 404는 설정 누락(`ProviderCredentialMissing`, 요청 전)과
   가른다 — `TransportExportHidden`(`failure_kind=transport_hidden`: token·접속 주소·버전 중 하나).
6. **신선도 계약 — 두 겹, 모든 dataset.** transport는 근거 수집의 이력이 없거나 실패했거나 stale이면 503을
   낸다(transport ADR-013: 주유소 **27.5시간**(transport #277 — 8시간 tick에서 연속 두 번 실패까지 200 +
   `collection.last_attempt_failed=true`, 세 번째 연속 실패부터 503), 휴게소 3일, 휴게소 유가 12시간, 돌발 30분). Map
   상태 job의 주유소 경고 임계 18시간은 이보다 짧다 — export가 아직 200을 내는 동안(원천 나이 18~27.5시간)에도 Map은
   빨간 run으로 먼저 알린다(그 구간의 run은 교체하거나 `skipped=unchanged`로 같은 세대를 두고, 판정은 원천 나이로 한다). Map은 그것만 믿지 않는다:
   - 매 페이지 `collection`(`last_success_at`·`failed`·`stale`)을 엄격히 읽고 하나라도 어긋나면
     `TransportExportNotCurrent`(`transport_not_current`)로 실패한다. code 없는 503도 같은 예외다(code 503은 아래 2026-11-24 개정 절).
   - 완전 snapshot export(주유소·휴게소·휴게소 유가)가 끝까지 0건이면 `TransportExportEmpty`
     (`transport_empty`)로 실패한다 — 0건을 전량 삭제로 읽지 않는다. 휴게소 수집이 꺼진 transport
     (`REST_AREA_COLLECTION_ENABLED=false`)는 이력이 없어 503이므로 삭제로 번지지 않는다.
   - 돌발 집합은 Map도 `collected_at` 나이(30분, 시계 역행 30분)를 잰다(`require_fresh_incident_set`).
     빈 목록은 그 검사를 통과한 뒤에만 "지금 돌발 없음"이다.
   - fetcher는 전부 모은 뒤 적재하므로(`_record_list`) 뒤 페이지의 실패도 적재·reconcile 전에 run을 멈춘다.
     실패한 run은 아무것도 적재·삭제·종료하지 않는다. Map 쪽 reconcile(#632)·watermark·DB lock은 그대로다.
   - 전송 오류·502/504만 유한 재시도(경계당 2회 — 2026-11-24 개정으로 408·429·500과 503 경합 code로
     넓혔다)하고, 페이지 수 상한과 이미 본 cursor
     집합으로 cursor 순환을 잡는다. 재시도 예산은 **run 하나에 하나**다(2026-10-04 정정 — 처음 구현은
     fetcher 호출마다 새 예산이었다): asset step과 큐 run이 `upstream_retry.sharing_run_retry_budget`을 연다.
   - 분류(2026-10-04, code 503은 2026-11-24 개정 절이 대체): code 없는 503·`collection` 어긋남은 `retryable=True`인 step 실패다(HTTP 층에서는 바로 다시
     부르지 않고 `RetryPolicy`가 step을 다시 돈다). 공항 0건은 `transport_empty`, JSON이 아닌 본문은
     `transport_malformed_upstream`이다. 나머지(`transport_hidden`·`transport_empty`·`transport_contract`·
     `transport_malformed_upstream`)는 `retryable=False`이고 asset 경계가 `Failure(allow_retries=False)`로 바꿔
     step 재시도를 끈다(`quota_exhaustion.raise_terminal_if_transport_unrecoverable`). 큐 경로는 원인과 무관하게
     실패한 request로 끝난다 — 503도 다시 큐에 넣지 않는다(결정, 다음 schedule/request가 다시 돈다).
   - 가격 feature 주소(2026-10-04): transport export에는 지역 코드가 없고 가격 job은 역지오코딩하지 않으므로,
     주유소·휴게소 가격 feature는 place locator(`list_primary_place_locator`)가 실어 오는 place의
     bjd·행정동·시도·시군구 코드를 이어받는다(옛 OpiNet 경로가 주유소 주소를 그대로 쓰던 것과 같다).
6a. **유가 관측 시각.** transport 주유소 가격 행에는 셋이 있다: `provider_updated_at`(오피넷 `*_DT` — 그 유종
   가격을 **바꾼** 시각), `observed_at`(transport 원본 행 키 — `provider_updated_at`이 있으면 그것, 없으면 그 행의
   수집 시각), `collected_at`(transport가 이 값을 현재가로 **마지막으로 확인한** 수집 시각). Map
   `PriceValue.observed_at`은 `collected_at`이다. Map의 현재가 지평선(`KOR_TRAVEL_MAP_PRICE_STALE_HIDE_DAYS`,
   기본 4일)은 "이 값이 아직 현재가라는 근거가 있는가"를 묻는데, 가격을 유지 중인 주유소의 `*_DT`는 며칠~몇 주
   묵으므로 그것을 쓰면 멀쩡한 현재가가 지평선 밖으로 사라진다. 오피넷 갱신시각은 PriceValue payload
   `provider_updated_at`으로 보존한다(normalization `opinet-v1.1`). 휴게소 유가도 같은 뜻(transport 수집 시각)이다.
   관리 UI의 "과거 날짜" 표식은 provider가 아니라 가격 도메인 `opinet_gas_station`으로 고른다 — 이제 휴게소
   유가도 같은 provider에서 온다.
6b. **역지오코딩은 place job만.** 주유소 유가 job(일 1회)은 주유소 place를 다시 만들지 않는다. 가격 feature의
   부모는 이미 적재된 place의 locator(`list_primary_place_locator`)로 찾고 좌표는 transport가 넘긴 WGS84를 쓴다.
   place가 없는 새 주유소는 부모 없이 적재되고 다음 실행에 붙는다. 역지오코딩하는 place job(주 1회)은
   geo-heavy pool 아래서 돈다.
7. **지운 것.** OpiNet 호출 예산·scope 모드·KST 일일 coalescing·POI cache target scope, krex 돌발 이중 snapshot
   안정성 검사(transport가 수집 단위로 일관성을 진다), krex rate gate(장치는 남기고 선언 0), krex·opinet 쿼터
   예외 선언, 세 provider 핀과 env(`KOR_TRAVEL_MAP_OPINET_*`, `KOR_TRAVEL_MAP_KREX_*`).

### 결과

- (+) 같은 상류(OpiNet·data.go.kr·EX)를 한 번만 부른다. Map 주유소가 시군 회전 일부에서 전국(약 1.2만 곳)으로
  넓어진다. OpiNet 무료키 300회/일 관리가 Map에서 사라진다.
- (−) Map의 이 여섯 dataset이 transport 가용성에 묶인다. transport가 멈추면 적재가 실패한다(오래된 값을 새
  값처럼 적재하지 않는다).
- (−) OpiNet 원천이 브라우저 수집(`opinet.experimental`)이라 공식 API보다 원천 변화에 약하다(소유자 수용).
- (−) C7 운영 게이트가 쓰던 "upstream 0" 안전 operation(공항)이 이제 transport 내부 export를 한 번 부른다.
  외부 provider 호출은 여전히 0이다 — 게이트 계약을 그 뜻으로 고쳐 적었다. 기준 5가 GREEN이려면 transport가
  떠 있고 token이 맞아야 한다(`docs/runbooks/c7-prod-live-e2e.md`).
- (−) migration 404는 옛 dataset의 operation을 종류 불문(`refresh`·`feature_load`·`preview`)으로 끈다(402와 같다).

### 배포 순서

transport(0022 → 0023, `TRANSPORT_SERVICE_EXPORT_TOKEN`·`REST_AREA_COLLECTION_ENABLED=true`, 휴게소 수집 1회 성공
확인) → Map 머지 → Map pinned pair(migration 404)와 Manager compose(token, 옛
OpiNet/KREX 키 제거)를 **같은 rotation**에서 → C7. Manager만 먼저 반영하면 옛 Map job이 키 없이 실패하고, Map만
먼저 올리면 token 없이 실패한다(어느 쪽도 데이터를 지우지 않는다).

### 개정 2026-11-24 — transport 503 code·HTTP 층 재시도·바뀌지 않은 집합 건너뛰기·요청 계측

근거: transport가 본 Map 호출 감사(2026-11-24 — MC-01·MC-03·MC-04·MC-10·G1-F7·G2-07·G3-03)와 Map 수집 실패
감사(`docs/reports/2026-11-23-collection-failure-audit.md` §1.3·§3). 같은 503이 다음 정기 수집까지 풀리지
않는 stale과 곧 풀리는 snapshot 경합을 함께 뜻해서, Map은 둘 다 30·90초(상태 job)·60·180·420초(feature 적재) 뒤 step 재시도로
처음 페이지부터 다시 읽었다(Dagster 지수 backoff는 `((2**n) - 1) × delay`다). transport는 503 problem+json에
가산 member `code`(UPPER_SNAKE)와 header `Retry-After`(초)를 싣는다. **`code`가 없으면 지금과 같은 뜻이다.**

1. **503 code 분류**(`providers.kor_travel_transport`, fetcher `_transport_unavailable`). **분류는 code로만
   한다.** `Retry-After`는 transport가 dataset·상태마다 계산하는 **힌트**다(예: 주유소 stale은 진행 중인 회복
   수집의 예정 종료 시각으로, 이력 없음은 source 주기로 — 값과 범위는 transport가 조정할 수 있다). Map은 그 값의
   범위를 가정하지 않고 실패 metadata `transport_retry_after_seconds`에 그대로 싣는다. 대기에 쓰는 것은 경합 code뿐이다.

   | code | Map 예외(`failure_kind`) | HTTP 층 | step 재시도 | run |
   |------|--------------------------|---------|-------------|-----|
   | `EXPORT_SOURCE_NOT_CURRENT`·`EXPORT_NO_HISTORY`·`EXPORT_INCIDENTS_NOT_CURRENT`·`EXPORT_EMPTY_SET` | `TransportSourceNotCurrent`(code별 `transport_source_not_current` 등), 예외는 `retryable=True` | 다시 묻지 않는다 | feature 적재: 있다 / 상태 job: 없다(나이 기준 혼합) | 아래 혼합 |
   | `EXPORT_BUSY`·`EXPORT_PREPARE_TIMEOUT`·`TRANSIENT_DB` | `TransportExportBusy`(`transport_busy` 등) | 첫 요청 포함 4번(다시 묻기 3번), 대기 `max(5·10·20초 ±20%, Retry-After)`, run 재시도 예산 공유 | 다 쓰면 feature 적재: 있다 / 상태 job: 없다(혼합) | 아래 혼합 |
   | 위 경합 code인데 `Retry-After` > 60초(HTTP 층 한 번 대기 상한 `_TRANSPORT_RETRY_AFTER_CAP_SECONDS`) | `TransportExportBusy`, `retry_after_exceeds_cap=True`, `retryable=True` | 기다리지 않는다(경고 log) | 위와 같다 — 상태 job은 `outcome=upstream_busy_over_cap` | 아래 혼합 |
   | `EXPORT_DISABLED`·`EXPORT_TOO_LARGE` | `TransportExportDisabled`(`transport_export_disabled`)·`TransportExportTooLarge`(`transport_export_too_large`), `retryable=False` | 다시 묻지 않는다 | 없다 — 설정·데이터가 바뀌기 전에는 결정적으로 같다 | **실패** |
   | `EXPORT_SOURCE_INCONSISTENT` | `TransportSourceInconsistent`(`transport_source_inconsistent`), `retryable=True` | 다시 묻지 않는다 | feature 적재: 있다 / 상태 job: 없다(다음 tick, 혼합) | 아래 혼합 |
   | 없음·모르는 code(공통 표준이 모든 5xx에 붙일 `SERVICE_UNAVAILABLE` 등, T4 전용 `EXPORT_QUERY_TIMEOUT`)·모양이 틀린 code | `TransportExportNotCurrent`(`transport_not_current`), `retryable=True` | 다시 묻지 않는다 | 있다 | 종전 |

   - **나이 기준 혼합(소유자 결정 2026-11-24, Valkey 상태 job)**: 근거 수집 미현재 code 503과, HTTP 층에서 풀리지
     않은 경합 503(재시도 소진·대기 상한 초과)이면 **서비스 세대의 원천 나이**(`served_source_collected_at` →
     지금, 원천 시각이 없는 공항은 적재·재확인 시각)를 데이터셋별 경고 기준과 견준다. 기준 안이면 **초록**
     (`skipped=upstream_not_ready`, 세대 유지, step 재시도 없음), 넘었거나 서비스 세대가 없으면 **빨강**(재시도 없는
     `Failure`). 둘 다 metadata에 `outcome`(`upstream_source_not_current`·`upstream_busy_exhausted`·
     `upstream_busy_over_cap`)·`upstream_state=not_ready`·`transport_problem_code`·`transport_retry_after_seconds`(없으면
     key 없음)·`served_generation`·`served_source_collected_at`·`served_age_seconds`·`stale_alert_after_seconds`·
     `stale_alert`(=빨강)과 요청 계측을 싣는다(이름은 #1542 `upstream_signal`과 같다). 기준(settings, 각각 읽기 stale
     기준 `max_age`보다 작다 — 데이터가 stale로 보이기 전에 빨강이 먼저 난다): 주유소 18시간(유가 수집 주기 두 번 + 소요),
     휴게소 유가 9시간, 고속도로 돌발 20분(5분 수집 한두 번의 실패는 초록), 휴게소·공항 2일. env
     `KOR_TRAVEL_MAP_TRANSPORT_STATE_<DATASET>_ALERT_AFTER_SECONDS`. 운영 근거로 조정한다.
     같은 규칙이 code 없는 503·`collection` stale·무응답·HTTP 층 재시도를 다 쓴 5xx·429·`EXPORT_SOURCE_INCONSISTENT`
     (`outcome=upstream_not_ready`)와 0건·교체 거부(`skipped=refused`), 바뀌지 않은 집합(`skipped=unchanged`)에도 걸린다 —
     정본은 `kortravelmap.dagster.upstream_signal`과 ADR-114 "2026-11-24 개정" 절(#1542가 #1549를 합쳤다).
   - **feature 적재 asset(주·월 1회 PG)은 혼합을 쓰지 않는다** — 운 나쁜 tick 하나가 한 주를 잃지 않게 step 재시도
     (60·180·420초)를 쓰고, 다 쓰면 실패한다(운영자는 transport 수집이 회복된 뒤 다시 실행한다).
   - **대기 상한 규칙은 값으로 정해지는 유일한 분기다.** transport `EXPORT_PREPARE_TIMEOUT`의 기본 `Retry-After`는 지금
     상한과 같은 60초라 기다린다(같으면 기다린다). transport가 그 값을 60초 위로 올리면 준비 시간 초과 503은 기다림
     없이 `upstream_busy_over_cap`(상태 job)·step 재시도(feature 적재)로 간다 — 그 값을 바꾸는 transport 변경은 Map
     상한을 같이 올려야 한다.
   - 상태 job의 HTTP 층 재시도 시간(실패한 시도 + 대기)은 run 상한 × 0.25 안이다(`RETRY_TIME_SHARE` — 돌발 480초 →
     120초) — 그 상한을 넘길 대기는 하지 않는다.
   - `EXPORT_DISABLED`는 code 없는 옛 transport에서는 종전 503(step 재시도 뒤 실패)이었다. code가 붙으면 재시도
     없이 바로 실패한다. `EXPORT_SOURCE_INCONSISTENT`의 transport 권장 처리는 "다음 tick, 반복되면 경보"다. Valkey
     상태 job(매시·10분 tick)은 그대로 따른다(상류 미준비 → 나이 기준 혼합). feature 적재 asset(주·월 1회)에게 "다음
     tick"은 한 주라 step 재시도(60·180·420초)를 둔다 — producer는 같은 run 안의 재시도로는 대개 풀리지 않는다고 보지만,
     마지막 시도가 `Retry-After` 300초 뒤에 오는 run 안 기회를 의도적으로 둔다.
     `EXPORT_SOURCE_NOT_CURRENT`와 같은 규칙이다(step 재시도 여부는 job 경계가 정한다).
   - `EXPORT_QUERY_TIMEOUT`(11번째 code)은 T4 가격 이력 전용이다. Dagster fetcher(T1~T3)는 받지 않으며(오면 모르는
     code와 같다), Map API T4 프록시는 일시 장애 `upstream_unavailable`로 내린다.
   - `Retry-After` 힌트의 현재 값(transport `docs/map-service-exports-handoff.md`): `EXPORT_SOURCE_NOT_CURRENT`는 수집
     상태로 계산해 60~3600초(진행 중 수집은 시작 + 예상 수행 시간, 예정이 없거나 지났으면 1800초),
     `EXPORT_NO_HISTORY`는 5분 주기 집합 300초·그 밖 3600초, 경합 10~60초. **Map은 이 범위를 가정하지 않는다** —
     transport가 바꿀 수 있는 힌트다. 대기에 쓰는 것은 경합 code뿐이다.
   - 실패 metadata 정본: 상태 job은 `transport_state.load_transport_state`(건너뜀 metadata·`outcome`)와
     `upstream_signal.raise_if_stale`, feature 적재 asset은
     `quota_exhaustion.raise_terminal_if_transport_unrecoverable`(`transport_problem_code`·
     `transport_retry_after_seconds`·요청 계측). 그 밖의 실패는 요청 계측을 경고 log 한 줄로 남긴다.
2. **HTTP 층 재시도 범위**(MC-03). 전송 오류·408·429·500·502·504를 같은 요청으로 첫 요청 포함 2번까지(15초 기준 지수, 429는
   `Retry-After`를 하한으로, 60초를 넘으면 다시 묻지 않고 step 재시도에 맡긴다). 400·422는
   `transport_request_rejected`(`retryable=False`). **500은 #277 전 transport 호환용**이다(그때는 일시 DB 오류가
   500이었다) — #277이 n150에 배포되고 한 회전 동안 실패 metadata에 500이 없으면 뺀다. 다시 보내는 것은 언제나 **같은 요청(같은 cursor)**이다 — 순회를
   이어 가는 step 재시도는 두지 않는다. 다시 받은 페이지도 transport가 그 요청 시점에 따로 판정한 200이어야 하고,
   그 사이 근거 수집이 현재가 아니게 됐으면 code 503으로 run 전체가 실패한다(transport ADR-013 결정 3).
3. **바뀌지 않은 집합은 다시 받지 않는다**(MC-04·G1-F7(a)·G3-03, Valkey 상태 job 주유소·휴게소 유가만).
   첫 페이지의 `collection.last_success_at`이 서비스 세대의 `source_collected_at`과 같고 그 세대를 적재한 지
   6시간이 안 됐으면 나머지 페이지와 교체를 건너뛴다(`skipped=unchanged`, run 성공). 판단은 첫 페이지 하나로만
   한다. 6시간마다 한 번은 전량을 받는다 — T1 `admin` 주소는 주소 job으로 `last_success_at` 없이 바뀐다. 주기는
   마지막 전량 순회의 **시작** 시각(`full_synced_at`)부터 잰다(교체 시각이면 매시 tick에서 7시간마다가 된다). 그
   시각이 미래면(시계 역행) 전량을 받는다. Map 변환을 고친 뒤에는 run config `force_full_walk: true`로 한 번
   전량을 받는다(상태 키 schema 버전을 올리는 변경은 세대가 없어져 저절로 전량이다).
   PG feature 적재(주 1회)는 대상이 아니다.
4. **page size**(MC-10). 현재 집합 export(`KOR_TRAVEL_MAP_KOR_TRAVEL_TRANSPORT_PAGE_SIZE`)는 이미 transport
   상한 1000까지 받는다 — 기본 500은 운영 실측 전이라 그대로 둔다. 기준정보 snapshot(철도역·항구)은 별도
   `KOR_TRAVEL_MAP_KOR_TRAVEL_TRANSPORT_REFERENCE_PAGE_SIZE`(기본 2000, 상한 5000 — transport T3 상한)다.
5. **요청 계측**(G2-07·MC-08). 요청마다 걸린 시간·상태와 transport `Server-Timing`의 `app`·`sql`을 모아 상태 op
   metadata와 feature 적재 asset metadata에 `transport_http_*`(요청 수·합·최대·첫 요청·상태 분포·재시도 수·대기
   합)·`transport_server_*`(Server-Timing을 실은 응답 수·app 합·최대·sql 합)로 싣는다
   (`dagster.transport_http_metrics`). 큐 경로(`FeatureUpdateAssetRunner`)는 아직 이 경계를 열지 않는다.
