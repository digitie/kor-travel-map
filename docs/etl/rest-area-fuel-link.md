# 휴게소 ↔ 휴게소 유가 연결과 휴게소 정체 (ADR-136)

상태: proposed (2026-12-02, Claude). 결정의 축은 [ADR-136](../adr/136-rest-area-identity-is-the-name.md)이고 이 문서는
규칙·실측·배포·되돌리기·관측의 세부다. 관련: [rest-area-food-etl.md](rest-area-food-etl.md)(ADR-127, 0615 연결),
[weather-transport-valkey-state.md](../architecture/weather-transport-valkey-state.md)(ADR-114, Valkey 상태).

## 1. 문제 (2026-12-02 운영 실측)

- transport `/v1/service/exports/rest-areas` 215행 모두 `route_name`·`direction`·`has_gas_station`이 null이고 자연키가
  `강릉(강릉)::::` 꼴이다. 원인은 data.go.kr 필드명 변경(python-krex-api#22가 파서를 고친다 — `roadRouteNm`·
  `roadRouteDrc`(상행/하행)·`oltYn`). data.go.kr 원천 215행에는 이름 겹침·이름+노선+방향 겹침이 모두 0이다.
- `/v1/service/exports/rest-area-fuel-prices` 226행: `service_area_name`이 `서울만남(부산)주유소`, `direction`이 행선지
  (`부산`), 좌표 없음. `service_area_code2`가 0615 표준 코드다.
- Map의 연결은 `name::route_name::direction` 정확 일치였다(`krex._fuel_price_match_key`). 이름의 "주유소"·방향 표기가
  달라 파서가 고쳐져도 0건이다. 운영에서 휴게소에 붙은 유가는 0건이었다.
- **휴게소 유가가 보이는 곳은 서비스 응답 하나다.** PG 휴게소 유가 price Feature(kind=price)는 ADR-114 결정 7로
  migration `419_retire_pg_transport_values`가 퇴역(soft-delete)시켰고(2026-10-24 운영 기준) 그 적재도 닫혔다. 이 변경은
  그것을 되살리지 않는다. 휴게소 유가의 유일한 표면은 Valkey 상태를 읽는 `GET /v1/service/transport/rest-areas`의
  `fuel_prices`다.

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
3. **앞부분**: 정확 후보가 없고 노선 코드를 알 때, 이름이 휴게소 이름으로 **시작하는** 같은 노선 주유소
   (`name_prefix_route_code`, 0.9 — "마장" → "마장복합(상)", "옥천만남" → "옥천만남의광장"). 반대 방향(주유소 이름이
   휴게소 이름의 앞부분)은 받지 않고, 이름이 0615의 **어느 휴게소 행과도 같은** 주유소는 Map에 그 휴게소가 없어도
   뺀다 — 리뷰어 모의(옥천(부산)·옥천(서울) 휴게소를 빼면 옛 양방향 규칙이 "옥천만남"에 "옥천(…)" 주유소를 붙였다)를
   막는다. 정확 단계에서 다른 휴게소가 가져간 코드도 뺀다.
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
- 잘못 붙은 행 0(방향이 엇갈린 연결 0 — 독립 정확성 리뷰가 같은 수치를 재현했다).
- 시험: `tests/unit/test_rest_area_fuel_link.py`(실제 행 고정 입력
  `tests/unit/golden/kor-travel-transport/rest-area-fuel-link-20261202.json` — 휴게소 16 · 0615 50 · 유가 21, 옥천
  모의 포함).

## 3. 정체 (ADR-136)

- **정체 = 정규화한 이름.** `krex.rest_area_identity_name`은 연결과 같은 `name_key` 정규화로 `이름(행선지)`를 만든다
  (공백·가운뎃점, 끝 "휴게소", 행선지 끝 "방향"을 걷고 소문자). 저장 형식은 `이름::::`(옛 3칸 키의 노선·방향 칸을 비운
  꼴).
- **정규화를 고른 까닭**(소유자 리뷰 "표기 변형" 항목 — 감지만 하는 안과 비교): 운영 215곳은 이 정규화로 바뀌는
  이름이 **0개**라 지금 feature id가 그대로다. 그리고 "덕평"·"덕평휴게소"처럼 원천 표기만 달라진 경우 정체가
  이어진다 — 감지만 하면 표기가 바뀌는 날 Feature가 갈리고 두 정체가 같은 주유소를 다퉈(`shared_station`) 둘 다
  유가를 잃는다. 정규화는 매칭과 같은 함수라 규칙이 둘이 되지 않는다.
- **겹침은 격리한다.** 한 snapshot에서 정체가 겹치는 행(같은 이름이 두 노선에, 또는 한 snapshot에 표기 변형 둘)은
  어느 쪽이 맞는지 모르므로 **모두** 빼고 나머지를 적재한다(`split_rest_area_key_collisions`). Valkey 휴게소 job은
  run metadata `identity_quarantined`·`identity_quarantined_keys`를 남기고 재시도 없는 실패로 경보한다(값은 교체됨).
  PG 휴게소 place 적재는 같은 함수로 빼고 WARNING 로그를 남긴다.
- transport `natural_key`(transport 규칙 `name::route::direction`)는 transport 조회 키다. Map은 같기를 요구하지 않고
  다르면 PG raw `transport_natural_key`에 남긴다.
- 표시 방향(`facility_info.direction`)은 이름 괄호의 행선지("강릉방향")가 원천 방향 필드("하행")보다 앞선다.

## 4. 저장과 읽기

- 휴게소 상태 job(`transport_state_rest_areas`)이 `rest-areas`와 `rest-area-food`(0615) export를 함께 받아
  `RestAreaState.fuel_link`(`method`·`confidence`·`station_codes`·`candidates`)를 싣는다. 먹거리 export가 503·404면
  run이 실패한다(PG 휴게소 적재 `fetch_transport_rest_areas_linked`와 같은 판단 — 연결 없이 교체해 유가가 사라졌다
  돌아오지 않게).
- 휴게소 유가 상태의 lookup 키는 0615 표준 코드다(`rest_area_fuel_price_lookup_keys`). 서비스 API는 휴게소의
  `station_codes`로 찾아 `fuel_prices`(**목록**)에 싣는다. 이름 맞춤은 읽기 경로에 없다.
- **값 스키마 버전은 데이터셋마다다**(`infra.valkey_state.STATE_SCHEMA_VERSIONS`). 값 모양이 바뀐
  `transport.rest_areas`(`fuel_link` 추가)와 `transport.rest_area_fuel_prices`(`match_key` → `std_rest_code`·
  `route_code`)만 `ktm:state:v2`이고, weather·주유소·먹거리·돌발·공항은 `v1` 그대로다 — 배포가 그것들을 비우지
  않는다. `retire_other_versions`는 자기 데이터셋의 옛 버전만 거둔다.
- PG: 휴게소 place의 정체·feature id는 그대로다. 옛 이름 키 locator(`build_rest_area_place_locator`·
  `rest_area_place_locator_from_rows`, #547)는 운영 호출자가 없어 걷어 냈다(§1 — PG 유가 Feature는 퇴역).

## 5. 배포 순서

transport는 자기 정체를 `name::route::direction`(`rest_area_identity`)으로 유지한다. pin 갱신(transport#324) 배포
뒤 transport는 새 키 행을 넣고, 옛 `강릉(강릉)::::` 행은 마지막 성공 집합에서 빠진다.

| 순서 | 결과 |
|---|---|
| transport가 Map보다 먼저 | 옛 Map이 같은 필드로 키를 계산해 215곳 모두 `…::영동선::하행`이 된다 — PG 215건 퇴역·신규(+역지오코딩), Valkey 휴게소·먹거리 id 전부 교체, 저장된 참조 단절. **금지.** |
| **Map이 먼저(이 PR)** | Map 키는 이름만 쓰므로 transport 재배포 전·후 모두 `강릉(강릉)::::`. transport 키가 바뀌면 PG raw에 `transport_natural_key`가 생겨 payload가 한 번 다시 쓰인다(정체 불변). |

배포 단계:

0. **PinVi 관대한 파서를 먼저 배포한다.** PinVi는 휴게소 `fuel_prices`를 **단일 객체**로 읽는다(pydantic
   `apps/api/app/schemas/transport.py`, zod `packages/schemas/src/transport.ts`, 모바일 `TransportLayers.tsx`, 웹
   `TransportDetailDialog.tsx`). Map이 목록을 내면 옛 PinVi는 휴게소마다 검증에 실패해 그 행을 건너뛰고 레이어가 0건
   `ok`가 된다. 객체·목록을 모두 받는 PinVi(별도 PR)가 운영에 나간 뒤에만 1로 간다.
1. **0615 export를 먼저 본다.** 휴게소 job이 이제 그것에 기댄다:
   `GET <transport>/v1/service/exports/rest-area-food?limit=1`이 200이고 `collection.last_success_at`이 최근(하루 안)인지
   확인한다. 503·404면 transport 먹거리 수집부터 고친다(그동안 휴게소 job은 빨갛고 옛 세대를 지킨다).
2. Dagster·API 이미지를 함께 올린다.
3. `transport_state_rest_areas`를 수동 1회 → `transport_state_rest_area_fuel_prices`를 수동 1회. 두 데이터셋만 `v2`로
   새로 차고, 그전까지 그 둘은 API에서 503 `TRANSPORT_STATE_NOT_LOADED`다(다른 데이터셋은 그대로 `v1`). 순서를
   바꾸면 유가 job은 휴게소 세대가 없어 `join.status=unavailable`(`not_measured`)로 끝나고 경보하지 않는다 — 휴게소
   job 뒤 다음 유가 tick이 잰다.
4. `GET /v1/service/transport/status`에서 `transport.rest_area_fuel_prices`의 `freshness.join.status == "ok"`를 확인한다.
5. 그 뒤 transport#324 배포를 요청한다.

transport 전환 중 한 export에 같은 정체의 옛·새 행이 함께 나오면 그 행들만 격리되고 run이 빨갛다(§3). transport
export는 마지막 성공 집합만 내므로 정상 경로에서는 생기지 않는다.

### 되돌리기

- **이미지를 이전 판으로 되돌린 경우**: 옛 코드는 `transport.rest_areas`·`transport.rest_area_fuel_prices`를 `v1`에서
  읽는데, 새 코드가 `v2`로 한 번이라도 교체했으면 그 둘의 `v1` 키는 grace(15분) 뒤 만료됐다. 옛 코드로
  `transport_state_rest_areas`와 `transport_state_rest_area_fuel_prices`를 수동 1회씩 돌려 `v1`을 다시 채운다(그때까지
  두 데이터셋은 503). 다른 데이터셋은 `v1`을 계속 썼으니 할 일이 없다.
- **남은 `v2` 키 정리**: 옛 코드는 자기보다 **새** 버전을 건드리지 않고(롤링·롤백 보호), `current`와 교체된 세대 키는
  만료가 없어 `noeviction` 아래 영구히 남는다. 옛 코드로 두 job이 성공한 뒤 수동으로 지운다:

  ```sh
  valkey-cli -a "$VALKEY_PASSWORD" --scan --pattern 'ktm:state:v2:transport.rest_area*' \
    | xargs -r -n 200 valkey-cli -a "$VALKEY_PASSWORD" UNLINK
  ```

  (다시 이 판으로 올릴 때는 지우지 않아도 된다 — 새 코드가 `v2`를 새로 교체하고 `v1`을 거둔다.)

## 6. 관측 (소유자 승인 2026-12-02)

- 휴게소 유가 job(`transport_state_rest_area_fuel_prices`)이 교체할 때와 바뀌지 않아 건너뛸 때 모두 지금 휴게소 세대의
  연결로 유가 행이 얼마나 붙는지 센다(`rest_area_fuel_join_counts`): 분모 유가 행 수, `matched`(어느 휴게소의
  `station_codes`에 있음), `ambiguous`(검토 후보에만 있음), `unmatched`(나머지, 단독 주유소 포함). 잰 휴게소 세대를
  `basis_generation`으로 함께 남긴다.
- 세대 meta(`join_*`, 건너뛸 때는 `touch_join`으로 그 세대 meta만 고친다)와 run metadata(`join_*`)에 남긴다.
- **휴게소 세대가 없으면 재지 않는다**(`join_measured=false`, API `unavailable`/`not_measured`) — 경보하지 않는다.
- **경보**: 비율이 settings `transport_state_rest_area_fuel_join_min_rate`(env
  `KOR_TRAVEL_MAP_TRANSPORT_STATE_REST_AREA_FUEL_JOIN_MIN_RATE`, 기본 0.5, 실측 0.98)보다 낮거나 0건이면, **그 휴게소
  세대로 처음 본 때만** 값은 교체한 채 재시도 없는 실패로 끝난다(`join_alert_due`·`raise_if_join_below`). 같은
  휴게소 세대로 다시 잰 하한 미만은 `join_alert_suppressed=true`로 초록이다 — 0615 코드 재번호처럼 다음날 휴게소
  재연결까지 계속되는 원인이 매시 빨갛지 않게 한다. 그동안 응답 `join.status`는 `degraded`(`below_min_rate`)·
  `unavailable`(`no_matches`)로 남는다. 휴게소 정체 격리(§3)도 같은 길이다.
- **경보가 가는 곳(정직하게)**: Map에는 Telegram 같은 외부 푸시 경보가 없다. 빨간 run은 Dagster UI에 보이고, 새
  `transport_state_failure_sensor`(모든 `transport_state_*` job 감시, 기본 RUNNING)가 실패 원인을 ERROR 로그로 남기고
  feature update 실패와 같은 알림 sink(resource `feature_update_failure_notifier`)로 보낸다. 그 sink는 **기본
  `None`**이라 배선하기 전까지 외부로 나가는 알림은 없다(Manager 쪽 run 감시가 있다면 그것이 본다).
- 서비스 응답: `fuel_price_freshness.join`과 `GET /v1/service/transport/status`의 `datasets[].freshness.join`이
  `status`를 낸다 — `ok`(하한 이상), `degraded`(`below_min_rate`), `unavailable`(`no_matches`·`not_measured`). 값이
  신선해도(`stale=false`) 붙는 행이 없으면 `ok`가 아니다. 판정 하한은 세대에 적힌 값이다(API 설정 불필요).
- 검토 목록 `GET /v1/ops/rest-area-food/review`: `fuel_linked_count`, `fuel_link_reviews`(후보가 남은 휴게소),
  `fuel_price_count`, `unlinked_fuel_prices`(어느 휴게소에도 붙지 않은 유가 행), `fuel_price_error`(유가 세대를 읽지
  못하면 이유 — 그때 유가 목록만 비고 나머지 검토는 그대로).

## 7. 열린 질문

- data.go.kr 상하행(`roadRouteDrc`)과 0615 상하행의 기준이 같은지 표본 1건(강릉(강릉) 하행 = 0615 down)뿐이다. 파서
  수정 뒤 표본이 쌓이면 노선 코드를 모르는 휴게소의 모호 후보(위 표 10곳)를 방향으로 가를 수 있는지 다시 본다.
- 휴게소 상세의 transport 조회 키(ADR-135 `transport_ref`)를 휴게소에도 낼지 — 낸다면 transport 키
  (`transport_natural_key`)를 typed로 노출한다.
- 알림 sink(`feature_update_failure_notifier`)를 운영에서 무엇으로 배선할지(소유자 결정).
