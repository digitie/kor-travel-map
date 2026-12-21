# 휴게소 ↔ 휴게소 유가 연결과 휴게소 정체 (ADR-136)

> [ADR-138](../adr/138-map-retires-transport.md) 이후 교통 연동·적재는 과거 기록이다. 일반 장소 및 참조 ID는 유지한다.

상태: 정체 축 accepted(2026-12-02 소유자 결정), 연결·관측 설계 proposed(Claude). 결정의 축은 [ADR-136](../adr/136-rest-area-identity-and-fuel-link.md)이고 이 문서는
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

- **정체 = transport 휴게소 키**(소유자 결정 2026-12-02): `name::route_name::direction`(각 strip→lower,
  kor-travel-transport `rest_area_identity`). 변환부(PG `rest_areas_to_bundles`·Valkey `rest_area_state`)는 transport
  export `natural_key`가 같은지 검사하고 다르면 계약 위반으로 실패한다. 별도의 transport 키 필드는 두지 않는다.
- 이름 정규화(공백·"휴게소" 제거)는 하지 않는다 — transport 키가 하지 않으므로 하면 두 키가 갈라진다. "덕평"과
  "덕평휴게소"는 다른 정체다(원천이 표기를 바꾸면 노선·방향 변화와 같은 한 번의 변화가 된다).
- **겹침은 격리한다.** 한 snapshot에서 같은 키의 행이 둘 이상이면 어느 쪽이 맞는지 모르므로 **모두** 빼고 나머지를
  적재한다(`split_rest_area_key_collisions`). Valkey 휴게소 job은 run metadata `identity_quarantined`·
  `identity_quarantined_keys`를 남기고 재시도 없는 실패로 경보한다(값은 교체됨). PG 휴게소 place 적재는 같은 함수로 빼고
  WARNING 로그를 남긴다. 노선이 다른 같은 이름은 다른 키라 격리하지 않는다.
- 표시 방향(`facility_info.direction`)은 이름 괄호의 행선지("강릉방향")가 원천 방향 필드("하행")보다 앞선다.
- **PG place → 휴게소 상태로 가는 키**(`transport_ref`, `kind="rest_area"`, ADR-135 패턴): PG 휴게소 place는
  `facility_info.transport_ref`에 `natural_key`(transport 키 = Map 키), `state_feature_id`(Valkey 휴게소 상태 id —
  `GET /v1/service/transport/rest-areas/{id}`), `std_rest_code`(0615, ADR-127 연결이 있으면)를 싣고, 공개 상세
  `GET /v1/features/{id}`가 최상위 `transport_ref`로 낸다. PinVi가 지오+이름 검색(`/transport/rest-areas/by-place`)
  없이 휴게소 유가·먹거리 상세로 간다(PinVi #849 발견). 상태 id는 `krex.rest_area_state_feature_id` 하나가 만든다
  (Valkey 상태와 같은 함수). 주유소 연결 코드(`station_codes`)는 싣지 않는다 — 매일 바뀌는 상태 값이라 주 1회 PG
  적재에 두면 낡는다(상태 상세가 정본).
- **PG id와 상태 id를 하나로 합치지 않는다.** PG `feature_id`는 서버가 발급한 UUID이고 `f_*`는 역지오코딩 bjd가 든
  alias다(ADR-068·ADR-098). Valkey 상태 id는 `bjd_code=None`으로 행정 블록과 무관하게 결정적이다(ADR-114 D1). 합치려면
  Valkey job이 PG UUID를 읽어야 하는데 상태 job은 PG를 읽지 않는다(ADR-114 — 상태 표면이 PG 장애에 묶이지 않게). 대신
  위 `transport_ref`가 한 방향(PG → 상태) 연결을 결정적으로 준다. 상태 → PG 방향은 필요해지면 상태 값에 PG UUID가 아니라
  자연키로 공개 검색을 한다.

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
- PG: 휴게소 place의 정체는 §3·§5. 옛 이름 키 locator(`build_rest_area_place_locator`·
  `rest_area_place_locator_from_rows`, #547)는 운영 호출자가 없어 걷어 냈다(§1 — PG 유가 Feature는 퇴역).

## 5. 한 번의 정체 변화 (`이름::::` → `이름::노선::방향`)

transport#324(krex#22 pin)가 배포되면 transport export의 휴게소 215행 키가 모두 한 번 바뀐다. transport는 새 키 행을
넣는다. **옛 `강릉(강릉)::::` 행은 바로 빠지지 않는다** — transport export는 마지막 성공 집합이 아니라 3일 창
(`service_exports.py` `_current_set`, `CURRENT_SET_WINDOW` = 3일) 안에 본 행을 내므로 약 3일 동안 한 휴게소가 옛 키와
새 키로 두 번 나온다. Map은 같은 키를 쓰므로 Map 쪽 정체도 한 번 바뀐다.

**겹침 처리**: PG·Valkey 적재 모두 같은 snapshot에 `이름::::` 행과 이름 칸이 같은 채운 키 행이 함께 있으면 옛 행을
뺀다(`krex.drop_superseded_legacy_rest_areas` — PG는 0615 연결 **전**, `fetch_transport_rest_areas_linked`). 그래서
겹친 3일 동안에도 같은 이름 둘이 0615 코드를 다투지 않아 먹거리·유가 연결이 그대로이고, 옛 Feature가 퇴역한다. 뺀 수는
Valkey 휴게소 job run metadata `legacy_rows_superseded`와 PG 적재 로그에 남는다.

### 무엇이 휴게소 id를 가리키는가 (2026-12-02 조사)

| 참조 | 무엇으로 가리키나 | 변화 뒤 |
|---|---|---|
| PG `feature.features`·`provider_sync.provider_feature_identities` | `(dataset, place, natural_key)` → UUID(ADR-098) | 새 키는 새 UUID로 새 Feature를 만든다. 옛 Feature는 snapshot 부재로 `retired`(사유 `provider_snapshot_absent`) — 휴게소 적재가 `retire_absent_from_snapshot`(`source_entity_type=rest_area`, 철도역·항구와 같음)으로 돌기 때문이다. 급감 가드는 없다(이 데이터셋에 걸려 있지 않다) — 한 번의 키 변화 적재가 거부되지 않는다. 겹침 3일 동안도 옛 행은 빼고 적재하므로 첫 적재에서 퇴역한다. |
| PG `feature.feature_aliases`(`f_*`) | legacy 주소 → UUID | 옛 `f_*`는 옛(퇴역) UUID를 계속 가리킨다. 새 `f_*`는 새 UUID다. |
| PG `facility_info.ex_link`·`highway_name`·`direction` | Feature 안 값 | 새 Feature에 새로 쓰인다(0615 연결은 이름 기반이라 결과가 같다). |
| Valkey `transport.rest_areas`·`transport.rest_area_food` | 상태 id = `make_feature_id(…, natural_key)` | id가 바뀐다. 휴게소 세대는 **옛 id를 lookup 별칭**으로 들고(`rest_area_state_item`), 상세 `GET /v1/service/transport/rest-areas/{id}`는 옛 id로도 지금 휴게소를 준다. 먹거리 세대는 같은 job 규칙으로 새 id에 다시 쓰인다(05:07 먹거리 job 전 20분 남짓은 새 휴게소 id의 먹거리가 비어 보인다). |
| Valkey `transport.rest_area_fuel_prices` | 0615 표준 코드 lookup | 휴게소 키와 무관 — 연결은 그대로다. |
| 공개 상세 `transport_ref`(`kind=rest_area`) | `natural_key`·`state_feature_id` | 새 Feature는 새 키·새 상태 id를 낸다. 옛(퇴역) Feature의 값은 옛 상태 id이고, 그 id는 Valkey 별칭으로 계속 풀린다. |
| PinVi 여행 POI | Map Feature UUID(batch 5-state `found|retired|suppressed|missing|unchanged`, PinVi `docs/api/trips.md`) | 옛 UUID는 `retired`로 해석되고 POI "깨짐" 수에 든다 — 사용자에게 종료·삭제된 장소로 보인다. |
| 큐레이션 membership | Feature UUID | 옛(퇴역) Feature를 가리킨 채 남는다. |
| Map 병합·redirect 장치 | — | **없다.** `feature_aliases`는 legacy `f_*` → UUID 등록부이고, `provider_feature_identities`·`feature_aliases`는 런타임 역할이 SELECT만 가진다(쓰기는 provider 생성 절차의 INSERT뿐, UPDATE·DELETE 없음). 중복 검토 병합(ADR-097)은 수동·provider 중복을 위한 것이지 정체 이전이 아니다. |

### Map이 하는 것

- **Valkey 별칭**: 휴게소 상태 항목마다 `이름::::`에서 나온 옛 id를 lookup 키로 단다(`rest_area_legacy_feature_id`).
  상세 API는 id가 없으면 별칭으로 찾는다. 옛 id가 둘 이상의 휴게소를 가리키면(같은 이름이 두 노선에) 별칭을 달지 않는다.
  run metadata `identity_legacy_aliases`(단 별칭 수)·`identity_legacy_alias_ambiguous`(달지 않은 휴게소 수)가 남는다.
- **PG 짝 보고**: 휴게소 place 적재가 적재 **전에** 옛 키 → 새 키 짝(`plan_rest_area_identity_renames` — 사라진
  `이름::::`과 이름 칸이 같은 새 키가 하나씩일 때만, 둘 이상이면 모호)을 WARNING으로 남긴다. 이 적재는 새 Feature
  215건(역지오코딩 포함)과 퇴역 215건을 만든다.
- **배포 전 참조 수**(읽기 전용) — 소유자가 재매핑·수용 여부를 정하는 근거다:

  ```sql
  -- 휴게소 place(06040101)를 가리키는 큐레이션 항목과 legacy f_* 주소
  SELECT
    (SELECT count(*) FROM feature.curation_items AS item
       JOIN feature.features AS f ON f.feature_id = item.feature_id
      WHERE f.category = '06040101' AND f.lifecycle_state = 'active') AS curation_items,
    (SELECT count(*) FROM feature.feature_aliases AS alias
       JOIN feature.features AS f ON f.feature_id = alias.feature_id
      WHERE f.category = '06040101' AND f.lifecycle_state = 'active'
        AND alias.alias_kind = 'legacy_feature_id') AS legacy_aliases,
    (SELECT count(*) FROM feature.features
      WHERE category = '06040101' AND lifecycle_state = 'active') AS rest_area_places;
  ```

  기대: `rest_area_places = 215`. PinVi POI 수는 PinVi DB에서 같은 UUID로 센다.
- **UUID 짝 조회**(적재 뒤, 읽기 전용) — 모호하지 않은 짝만 낸다. PinVi POI 재매핑에 쓴다:

  ```sql
  WITH dataset AS (
    SELECT provider_dataset_id FROM provider_sync.provider_datasets
     WHERE provider = 'kor-travel-transport' AND dataset_key = 'transport_rest_areas'
  ), pairs AS (
    SELECT old.feature_id AS old_uuid, new.feature_id AS new_uuid,
           old.natural_key AS old_key, new.natural_key AS new_key
      FROM provider_sync.provider_feature_identities AS old
      JOIN provider_sync.provider_feature_identities AS new
        ON new.provider_dataset_id = old.provider_dataset_id
       AND new.feature_kind = old.feature_kind
       AND new.natural_key <> old.natural_key
       -- 이름 칸 = 뒤의 두 칸(노선·방향)을 뗀 앞부분(이름에 '::'가 있어도 맞는다)
       AND regexp_replace(new.natural_key, '::[^:]*::[^:]*$', '')
         = regexp_replace(old.natural_key, '::[^:]*::[^:]*$', '')
     WHERE old.provider_dataset_id = (SELECT provider_dataset_id FROM dataset)
       AND old.feature_kind = 'place'
       AND old.natural_key LIKE '%::::'
       AND new.natural_key NOT LIKE '%::::'
  )
  -- 1) 모호하지 않은 짝(옛 키 하나에 새 키 하나)
  SELECT old_uuid, min(new_uuid::text)::uuid AS new_uuid, old_key, min(new_key) AS new_key
    FROM pairs GROUP BY old_uuid, old_key HAVING count(*) = 1;
  -- 2) 모호한 옛 키(같은 이름의 새 키가 둘 이상) — 같은 CTE로
  --    SELECT old_key, array_agg(new_key) FROM pairs GROUP BY old_key HAVING count(*) > 1;
  ```

  `tests/integration/test_dagster_feature_etl.py::test_rest_area_key_change_retires_the_old_feature`가 같은 질의를 돌려
  짝·모호 수를 확인한다(질의를 바꾸면 그 사본도 바꾼다). 기대 수: 1)은 PG 적재 로그의 짝 수(운영 215), 2)는 로그의
  모호 수(운영 0). 둘의 합이 옛 휴게소 수와 다르면 재매핑을
  멈추고 사람이 본다.
- **Map이 하지 못하는 것**: PG Feature UUID를 옛 것으로 잇기(재결박). 그러려면 `provider_feature_identities`의 키를
  바꾸는 권한 있는 절차(migration + SECURITY DEFINER 함수)가 필요하다 — 후속 과제 `T-REST-AREA-IDENTITY-REBIND`로
  남긴다. 그 절차가 있으면 같은 짝으로 옛 UUID를 새 키에 다시 묶어 PinVi·큐레이션 참조가 끊기지 않는다. 소유자가 UUID
  연속을 원하면 transport#324 배포 전에 그 과제를 먼저 머지한다.

### 배포 순서

0. **PinVi 관대한 파서를 먼저 배포한다.** PinVi는 휴게소 `fuel_prices`를 **단일 객체**로 읽는다(pydantic
   `apps/api/app/schemas/transport.py`, zod `packages/schemas/src/transport.ts`, 모바일 `TransportLayers.tsx`, 웹
   `TransportDetailDialog.tsx`). Map이 목록을 내면 옛 PinVi는 휴게소마다 검증에 실패해 그 행을 건너뛰고 레이어가 0건
   `ok`가 된다.
1. **0615 export를 본다.** 휴게소 job이 이제 그것에 기댄다: `GET <transport>/v1/service/exports/rest-area-food?limit=1`이
   200이고 `collection.last_success_at`이 하루 안인지.
2. **Map**(Dagster·API 이미지 함께). 이 판은 `이름::::`과 `이름::노선::방향` 키를 모두 받는다(키는 transport 것을 그대로
   검사한다). `transport_state_rest_areas` → `transport_state_rest_area_fuel_prices` 수동 1회씩 — 이 둘만 Valkey `v2`로
   새로 차고, 그 전까지 이 둘만 503이다(다른 데이터셋은 `v1` 그대로). `/v1/service/transport/status`에서 유가
   `freshness.join.status == "ok"`.
3. **배포 전 참조 수**를 위 SQL로 세어 T-REST-AREA-IDENTITY에 적고 소유자 결정(재매핑·수용·세기만)을 받는다. 그 뒤
   **transport#324**(krex#22 pin) 배포.
4. 상태 job: `transport_state_rest_areas` → `transport_state_rest_area_food` → `transport_state_rest_area_fuel_prices`
   수동 1회씩, 그리고 PG `feature_place_transport_rest_areas_job` 1회(주간 schedule을 기다리지 않는다).
4a. **큐레이션 항목 옮기기**(소유자 결정 2026-12-02 "큐레이션 목록을 새 ID로 바꾼다", PinVi POI 재매핑보다 먼저).
   API 컨테이너에서(같은 `KOR_TRAVEL_MAP_PG_DSN`):

   ```sh
   python -m kortravelmap.api.rest_area_identity_remap            # dry-run: 수만 낸다
   python -m kortravelmap.api.rest_area_identity_remap --apply    # 적용 — 출력의 after로 다시 센다
   ```

   `kortravelmap.api.rest_area_identity_remap`은 관리자 PATCH와 같은 길(domain command 장부
   `admin.curation-item.patch` + `feature.patch_curation_item_command`)로 항목마다 `feature_id`만 바꾼다(순서·상태·
   관계·메타데이터 그대로, link decision 감사가 남는다). dry-run 수: `found`(옛 휴게소를 가리키는 활성 항목),
   `remappable`, `ambiguous`(모호한 짝 — 건너뛰고 목록을 낸다), `unpaired`(짝이 없는 퇴역 휴게소의 항목), `already_new`.
   멱등이다 — 다시 돌리면 `remappable 0`이고 옛 계획을 다시 적용해도 장부 재생(`replayed`)이다. 확인(읽기 전용):

   ```sql
   SELECT count(*) FROM feature.curation_items AS item
     JOIN feature.features AS f ON f.feature_id = item.feature_id
    WHERE item.archived_at IS NULL AND f.category = '06040101' AND f.lifecycle_state = 'retired';
   ```

   기대: dry-run의 `ambiguous + unpaired`와 같다(운영 기대 0). 다르면 멈추고 사람이 본다.
   `tests/integration/test_dagster_feature_etl.py::test_rest_area_key_change_remaps_curation_items`가 옮기기·dry-run·
   멱등을 실제 절차로 확인한다. legacy `f_*` 주소(`feature_aliases`)는 옮기지 않는다 — 등록부는 INSERT 전용이고 옛
   주소는 "그 주소가 가리켰던 Feature"의 기록이다(옛 주소로 오면 퇴역 Feature가 나온다).
5. 확인: (a) 유가 `join.status == "ok"`, (b) 휴게소 job run metadata `identity_legacy_aliases == 215`·
   `identity_legacy_alias_ambiguous == 0`·`identity_quarantined == 0`, 겹침 3일 동안은 `legacy_rows_superseded == 215`,
   (c) 옛 상태 id 하나로 `GET /v1/service/transport/rest-areas/{옛 id}`가 200, (d) PG 적재 로그의 짝 215·모호 0, 적재 결과의
   퇴역 215, 위 UUID 짝 조회 1) 215행·2) 0행, 4a의 큐레이션 옮기기 뒤 퇴역 휴게소에 남은 활성 항목 = 모호·짝 없음 수 —
   UUID 짝을 PinVi POI 재매핑에 넘긴다.

transport 전환 중 한 export에 같은 키의 행이 둘 나오면 그 행들만 격리되고 run이 빨갛다(§3).

### 되돌리기

- **Map 이미지를 이전 판으로 되돌린 경우**: 옛 코드는 `transport.rest_areas`·`transport.rest_area_fuel_prices`를 `v1`에서
  읽는데, 새 코드가 `v2`로 한 번이라도 교체했으면 그 둘의 `v1` 키는 grace(15분) 뒤 만료됐다. 옛 코드로
  `transport_state_rest_areas`와 `transport_state_rest_area_fuel_prices`를 수동 1회씩 돌려 `v1`을 다시 채운다(그때까지
  두 데이터셋은 503). 다른 데이터셋은 `v1`을 계속 썼으니 할 일이 없다. (transport#324 뒤라면 옛 코드도 같은 키 규칙이라
  키 검사는 통과한다.)
- **남은 `v2` 키 정리**: 옛 코드는 자기보다 **새** 버전을 건드리지 않고(롤링·롤백 보호), `current`와 교체된 세대 키는
  만료가 없어 `noeviction` 아래 영구히 남는다. 옛 코드로 두 job이 성공한 뒤 수동으로 지운다:

  ```sh
  valkey-cli -a "$VALKEY_PASSWORD" --scan --pattern 'ktm:state:v2:transport.rest_area*' \
    | xargs -r -n 200 valkey-cli -a "$VALKEY_PASSWORD" UNLINK
  ```

  (다시 이 판으로 올릴 때는 지우지 않아도 된다 — 새 코드가 `v2`를 새로 교체하고 `v1`을 거둔다.)
- PG의 한 번의 정체 변화는 되돌릴 수 없다(퇴역한 옛 Feature를 되살리는 것은 사람의 결정이다).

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
  `failed_transport_state_run_sensor`(모든 `transport_state_*` job 감시, 기본 RUNNING)가 실패 원인을 ERROR 로그로 남기고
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
