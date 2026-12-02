# 휴게소 ↔ 휴게소 유가 연결과 휴게소 정체 (ADR-136)

상태: proposed (2026-12-02, Claude). 결정의 축은 [ADR-136](../adr/136-rest-area-identity-is-the-name.md)이고 이 문서는
규칙·실측·배포·관측의 세부다. 관련: [rest-area-food-etl.md](rest-area-food-etl.md)(ADR-127, 0615 연결),
[weather-transport-valkey-state.md](../architecture/weather-transport-valkey-state.md)(ADR-114, Valkey 상태).

## 1. 문제 (2026-12-02 운영 실측)

- transport `/v1/service/exports/rest-areas` 215행 모두 `route_name`·`direction`·`has_gas_station`이 null이고 자연키가
  `강릉(강릉)::::` 꼴이다. 원인은 data.go.kr 필드명 변경(python-krex-api#22가 파서를 고친다 — `roadRouteNm`·
  `roadRouteDrc`(상행/하행)·`oltYn`).
- `/v1/service/exports/rest-area-fuel-prices` 226행: `service_area_name`이 `서울만남(부산)주유소`, `direction`이 행선지
  (`부산`), 좌표 없음. `service_area_code2`가 0615 표준 코드다.
- Map의 연결은 `name::route_name::direction` 정확 일치였다(`krex._fuel_price_match_key`). 이름의 "주유소"·방향 표기가
  달라 파서가 고쳐져도 0건이다. 운영에서 휴게소에 붙은 유가는 0건이었다.

## 2. 연결 규칙 (`providers.rest_area_food.link_rest_area_fuel`)

연결 키는 한국도로공사 0615 표준 코드(6자리)다 — 유가 `service_area_code2` = 0615 주유소 행 `std_rest_code`
(운영 226/226, 이름도 226/226 같다). 유가의 `service_area_code`(B 코드)는 0615의 B 코드와 9행이 어긋나 쓰지 않는다
(예: 유가 `B00218` 매송(목포) ↔ 0615 `B00222`).

1. 휴게소 노선 코드 = ADR-127 연결(`link_rest_areas`)이 고른 0615 휴게소 행의 `route_code`.
2. **정확**: 0615 주유소 행 중 `name_key`(공백·"휴게소/주유소/충전소"·"방향" 제거, 괄호 = 행선지)의 이름이 같고, 휴게소
   이름에 행선지가 있으면 행선지도 같은 행. 노선 코드가 같은 행은 모두 붙인다(`name_route_code`, 1.0) — 양방향
   휴게소("덕평"·"행담도")의 방향별 주유소, 같은 방향의 주유소·충전소. 노선 코드를 모르면 이름 전체가 같은 행이
   하나일 때만 붙인다(`name_only`, 0.9). 노선 코드가 다른 행은 붙이지 않는다(`route_conflict`), 노선 코드 없이
   후보가 여럿이면 붙이지 않는다(`ambiguous`).
3. **앞부분**: 정확 후보가 없고 노선 코드를 알 때, 이름이 휴게소 이름을 앞에 품는 같은 노선 주유소
   (`name_prefix_route_code`, 0.9 — "마장" ↔ "마장복합(상)", "옥천만남" ↔ "옥천만남의광장"). 정확 단계에서 다른
   휴게소가 가져간 코드는 뺀다.
4. 한 코드를 휴게소 둘 이상이 가지면 어느 쪽에도 붙이지 않는다(`shared_station`).

**방향 표기는 비교하지 않는다.** 행선지(이름 괄호)가 두 원천 공통의 방향 표기다. 실측: 0615 상하행은 같은 휴게소의
휴게소 행과 주유소 행이 다른 곳이 있고(구리(일산)·밀양영남루(울산)), 유가 `direction`은 226행 중 89행이 이름 괄호와
다르다("부여백제(서천)주유소"가 "공주"). data.go.kr `roadRouteNm`·`roadRouteDrc`도 연결에 쓰지 않는다 — 비었다
채워지는 필드에 연결이 흔들리지 않게 한다(파서 수정 전·후 결과가 같다).

### 실측 (운영 export 2026-12-02 전체: 휴게소 215 · 0615 586 · 유가 226)

| 경우 | 휴게소에 유가가 붙음 | 붙은 유가 행 | 방법 |
|---|---|---|---|
| 지금(노선·방향 null) | 214/215 | 222/226 | name_route_code 212 · name_prefix_route_code 2 · no_match 1 |
| 파서 수정 뒤(노선·방향을 0615로 흉내) | 214/215 | 222/226 | 같음(연결 결과 동일, Map 키 변화 0 — transport 키는 215 모두 바뀜) |
| 0615 휴게소 연결이 없을 때(노선 코드 모름) | 202/215 | 202/226 | name_only 202 · ambiguous 10 · no_match 3 |

- 남는 유가 4행은 휴게소가 없는 수도권제1순환선 단독 주유소(성남(구리)·구리남양주(판교)·서하남(판교)·의왕청계(일산)),
  남는 휴게소 1곳은 주유소가 없는 순천(순천)이다. 둘 이상이 붙는 휴게소 11곳은 모두 양방향 휴게소다(방향마다 하나).
- 잘못 붙은 행 0(자동 연결의 이름 앞 두 글자 대조 + 수작업 확인).
- 시험: `tests/unit/test_rest_area_fuel_link.py`(실제 행 고정 입력
  `tests/unit/golden/kor-travel-transport/rest-area-fuel-link-20261202.json`).

## 3. 저장과 읽기

- 휴게소 상태 job(`transport_state_rest_areas`)이 `rest-areas`와 `rest-area-food`(0615) export를 함께 받아
  `RestAreaState.fuel_link`(`method`·`confidence`·`station_codes`·`candidates`)를 싣는다. 먹거리 export가 503·404면
  run이 실패한다(PG 휴게소 적재 `fetch_transport_rest_areas_linked`와 같은 판단 — 연결 없이 교체해 유가가
  사라졌다 돌아오지 않게).
- 휴게소 유가 상태의 lookup 키는 0615 표준 코드다(`rest_area_fuel_price_lookup_keys`). 서비스 API는 휴게소의
  `station_codes`로 찾아 `fuel_prices`(목록)에 싣는다. 이름 맞춤은 읽기 경로에 없다.
- 값 모양이 바뀌어(`RestAreaState.fuel_link` 추가, `RestAreaFuelPriceState.match_key` → `std_rest_code`·`route_code`)
  Valkey 상태 키를 `ktm:state:v2`로 올렸다(ADR-114 D2).
- PG: 휴게소 place의 정체·feature id는 그대로다. transport 키가 Map 키와 다르면 raw `transport_natural_key`에
  남는다. 옛 이름 키 locator(`build_rest_area_place_locator`·`rest_area_place_locator_from_rows`, #547)는 운영 호출자가
  없어(PG 유가 적재는 ADR-114로 퇴역) 걷어 냈다.
- 표시 방향(`facility_info.direction`)은 이름 괄호의 행선지("강릉방향")가 원천 방향 필드("하행")보다 앞선다.

## 4. 정체 변화의 결과와 배포 순서

transport는 자기 정체를 `name::route::direction`(`rest_area_identity`)으로 유지한다. pin 갱신(transport#324) 배포
뒤 transport는 새 키 행을 넣고, 옛 `강릉(강릉)::::` 행은 마지막 성공 집합에서 빠진다.

| 순서 | 결과 |
|---|---|
| transport 먼저(옛 Map) | 옛 Map이 같은 필드로 키를 계산해 215곳 모두 `…::영동선::하행`이 된다 — PG 215건 퇴역·신규(+역지오코딩), Valkey 휴게소·먹거리 id 전부 교체, 저장된 참조 단절. **금지.** |
| **Map 먼저(이 PR)** | Map 키는 이름만 쓰므로 transport 재배포 전·후 모두 `강릉(강릉)::::`. transport 키가 바뀌면 PG raw에 `transport_natural_key`가 생겨 payload가 한 번 다시 쓰인다(정체 불변). |
| 동시 | Map이 먼저 뜨는 한 Map 먼저와 같다. 보장하기 어려우니 Map 먼저로 정한다. |

Map 배포 절차(Valkey `v2`): (1) Dagster·API 이미지를 함께 올린다. (2) 상태 job을 모두 한 번 수동 실행한다 —
transport 6개(`transport_state_*`)와 weather 상태 job. 새 버전 세대가 생기기 전까지 그 데이터셋은 API에서
`TRANSPORT_STATE_NOT_LOADED`(503)다. (3) 휴게소 job → 휴게소 유가 job 순으로 돌려 유가 job이 첫 연결 비율을 잰다.
(4) `GET /v1/service/transport/status`에서 `transport.rest_area_fuel_prices.freshness.join.status=ok`를 확인한다.
그 뒤 transport 배포를 요청한다.

transport 전환 중 한 export에 같은 이름의 옛·새 행이 함께 나오면 Map 휴게소 job은 "자연키 충돌"로 실패한다(세대
유지, 조용히 합치지 않는다). transport export는 마지막 성공 집합만 내므로 정상 경로에서는 생기지 않는다.

## 5. 관측 (소유자 승인 2026-12-02)

- 휴게소 유가 job(`transport_state_rest_area_fuel_prices`)이 교체할 때와 바뀌지 않아 건너뛸 때 모두 지금 휴게소 세대의
  연결로 유가 행이 얼마나 붙는지 센다(`rest_area_fuel_join_counts`): 분모 유가 행 수, `matched`(어느 휴게소의
  `station_codes`에 있음), `ambiguous`(검토 후보에만 있음), `unmatched`(나머지, 단독 주유소 포함).
- 세대 meta(`join_total`·`join_matched`·`join_ambiguous`·`join_min_rate`·`join_measured_at`, 건너뛸 때는
  `touch_join`으로 그 세대 meta만 고친다)와 run metadata(`join_*`)에 남긴다.
- 경보: 비율이 settings `transport_state_rest_area_fuel_join_min_rate`(env
  `KOR_TRAVEL_MAP_TRANSPORT_STATE_REST_AREA_FUEL_JOIN_MIN_RATE`, 기본 0.5, 실측 0.98)보다 낮거나 0건이면 값은 교체한
  채 재시도 없는 실패로 끝난다(`raise_if_join_below`, 빨간 run이 Map 경보 — `raise_if_stale`과 같은 길).
- 서비스 응답: `fuel_price_freshness.join`과 `GET /v1/service/transport/status`의 `datasets[].freshness.join`이
  `status`를 낸다 — `ok`(하한 이상), `degraded`(`below_min_rate`), `unavailable`(`no_matches`·`not_measured`).
  값이 신선해도(`stale=false`) 붙는 행이 없으면 `ok`가 아니다. 판정 하한은 세대에 적힌 값이다(API 설정 없음).
- 검토 목록 `GET /v1/ops/rest-area-food/review`: `fuel_linked_count`, `fuel_link_reviews`(후보가 남은 휴게소),
  `fuel_price_count`, `unlinked_fuel_prices`(어느 휴게소에도 붙지 않은 유가 행).

## 6. 열린 질문

- data.go.kr 상하행(`roadRouteDrc`)과 0615 상하행의 기준이 같은지 표본 1건(강릉(강릉) 하행 = 0615 down)뿐이다. 파서
  수정 뒤 표본이 쌓이면 노선 코드를 모르는 휴게소의 모호 후보(위 표 10곳)를 방향으로 가를 수 있는지 다시 본다.
- 휴게소 상세의 transport 조회 키(ADR-135 `transport_ref`)를 휴게소에도 낼지 — 낸다면 transport 키
  (`transport_natural_key`)를 typed로 노출한다.
