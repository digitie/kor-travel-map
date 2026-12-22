# 휴게소 정체와 휴게소 ↔ 휴게소 유가 연결 규칙 (ADR-136)

> 2026-12-22에 줄였다. 적재, Valkey 상태, 연결 비율 관측은 [ADR-138](../adr/138-map-retires-transport.md)로 끝나 지웠다(원문은 git 이력).
> 남은 것은 저장된 휴게소 장소를 읽는 데 필요한 정체 규칙과, kor-travel-transport가 이어받은 연결 규칙의 근거다.

결정의 축은 [ADR-136](../adr/136-rest-area-identity-and-fuel-link.md)이다. 절 번호는 원문 그대로다. §1·§4·§6·§7은 지웠다.

## 2. 연결 규칙

지금의 구현은 kor-travel-transport `backend/app/transport_rest_links.py`다. Map에는 구현이 없다. 아래는 그 코드가 근거로 인용하는 규칙과
2026-12-02 운영 실측이다. transport 문서에는 이 근거와 실측이 없어 여기 남긴다.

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

## 3. 정체

- **정체는 transport 휴게소 키다**(소유자 결정 2026-12-02). `name::route_name::direction`이고 각 칸은 strip 뒤 소문자다. transport export의
  `natural_key`와 글자 그대로 같다.
- 이름을 정규화하지 않는다. "덕평"과 "덕평휴게소"는 다른 정체다.
- 화면의 방향(`facility_info.direction`)은 이름 괄호의 행선지("강릉방향")가 원천의 상행·하행보다 앞선다.
- **`transport_ref`**(`kind="rest_area"`)는 공개 상세 `GET /v1/features/{id}`의 최상위 필드다. `natural_key`(transport 키), `state_feature_id`,
  `std_rest_code`(0615, 연결이 있을 때)를 담는다. 소비자는 이 키로 transport를 직접 부른다. `state_feature_id`는 옛 Map 상태의 id이며
  저장된 값만 내고 새로 계산하지 않는다.
- PG `feature_id`(UUID)와 상태 id는 다른 이름공간이다. 서로 바꿔 쓰지 않는다.

## 5. 한 번의 정체 변화 (`이름::::` → `이름::노선::방향`)

data.go.kr 필드 이름이 바뀌어 노선과 방향이 빈 채로 들어온 적이 있다. 파서를 고친 뒤 휴게소 키가 한 번 바뀌었다. Map은 새 키로 새 Feature를
만들고 옛 Feature를 퇴역시켰다. 옛 UUID를 새 키에 다시 묶는 장치는 만들지 않았다.

**운영 확인(2026-12-22, 읽기 전용)**: 새 키의 활성 휴게소 215곳, 옛 키(`::::`)의 퇴역 휴게소 215곳이다. 휴게소 분류의 Feature를 가리키는 활성
큐레이션 항목은 0건이다. 적재가 끝났으므로 이 변화는 Map에서 다시 일어나지 않는다.

옛 UUID를 새 UUID에 잇는 짝은 아래 읽기 전용 질의로 구한다. PinVi에 옛 UUID가 남아 있을 때 쓴다.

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
