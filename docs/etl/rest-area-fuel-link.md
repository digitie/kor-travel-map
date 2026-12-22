# 휴게소 정체 (ADR-136)

> 저장된 휴게소 장소를 읽는 데 필요한 정체 규칙만 남겼다(2026-12-22). 적재, Valkey 상태, 연결 비율 관측은
> [ADR-138](../adr/138-map-retires-transport.md)로 끝났다(원문은 git 이력).

결정의 축은 [ADR-136](../adr/136-rest-area-identity-and-fuel-link.md)이다. 절 번호는 원문 그대로다. §1·§4·§6·§7은 지웠다.

## 2. 연결 규칙

휴게소를 한국도로공사 코드와 주유소에 잇는 규칙, 근거, 실측은 kor-travel-transport의 [휴게소 연결 규칙](https://github.com/digitie/kor-travel-transport/blob/main/docs/architecture/rest-area-links.md)이
정본이다. Map에는 구현이 없다. Map이 지킬 것은 하나다. 저장된 연결값(`facility_info.ex_link`, `transport_ref.std_rest_code`)은 적재가 끝난 때의 값이므로 다시
계산하거나 고치지 않는다. 최신 연결은 소비자가 `transport_ref`의 키로 transport에 묻는다.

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
