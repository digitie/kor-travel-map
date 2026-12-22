# ADR-136 — 휴게소 정체는 transport와 같은 `name::route::direction`이고, 휴게소 유가는 한국도로공사 표준 코드로 잇는다

> [ADR-138](../adr/138-map-retires-transport.md) 이후 결정 2~4의 적재·연결·배포 순서는 과거 기록이다. 결정 1의 정체 규칙은 저장된 휴게소에 그대로 쓰인다.

- 상태: accepted (2026-12-02 소유자 결정 — 정체 축)
- 날짜: 2026-12-02
- 결정자: 소유자(정체 축), Claude(연결·관측 설계)
- 관계: ADR-009·ADR-098(provider Feature identity — `provider_feature_identities`), ADR-068(UUID 정본·`f_*` alias),
  ADR-106(transport 원천), ADR-114(Valkey 상태 — PG 휴게소 유가 Feature는 결정 7·migration 419로 이미 퇴역),
  ADR-127(휴게소 ↔ 한국도로공사 코드 연결). 영향 받는 소비자: PinVi(휴게소 `fuel_prices`, 휴게소 Feature를 가리키는
  여행 POI).
- 설계 문서: [rest-area-fuel-link.md](../etl/rest-area-fuel-link.md) — 정체와 한 번의 정체 변화. 연결 규칙과 실측은 2026-12-22에 kor-travel-transport
  [휴게소 연결 규칙](https://github.com/digitie/kor-travel-transport/blob/main/docs/architecture/rest-area-links.md)로 옮겼다

## 맥락

- 휴게소 기준정보(data.go.kr 표준데이터)에는 안정 식별자가 없다. kor-travel-transport는 휴게소 정체를
  `name::route::direction`(각 strip→lower, `rest_area_identity`)으로 두고 export의 `natural_key`로 낸다.
- data.go.kr 필드명 변경으로 노선·방향이 비어 들어와 2026-12-02 운영 키는 모두 `강릉(강릉)::::` 꼴이다. 파서
  수정(python-krex-api#22 → transport#324)이 배포되면 키가 한 번 `강릉(강릉)::영동선::하행` 꼴로 바뀐다.
- 휴게소 ↔ 휴게소 유가 연결은 같은 3칸 키의 정확 일치였고, 유가 원천(한국도로공사 EX)의 이름·방향 표기가 달라 운영에서
  0건이었다. 유가 export의 `service_area_code2`는 Map이 ADR-127로 이미 받는 0615 휴게소코드정보의 표준 코드와 같다.

## 결정

1. **Map 휴게소 자연키는 transport 휴게소 키와 글자 그대로 같다** — `name::route_name::direction`(각 strip→lower).
   변환부는 transport export의 `natural_key`가 Map 규칙과 같기를 검사하고, 다르면 계약 위반으로 실패한다(별도의
   transport 키 필드를 두지 않는다). 한 snapshot에서 같은 키가 둘이면 그 행들만 격리하고 나머지를 적재하며 경보한다.
2. **원천이 노선·방향을 채우는 한 번의 정체 변화를 받아들인다.** 그 변화가 조용히 깨뜨리지 않도록 Valkey 휴게소 상태는
   옛 id를 lookup 별칭으로 들고, PG 적재는 옛 키 → 새 키 짝을 적재 전에 보고한다(PG Feature 정체를 옮기는 장치는 지금
   Map에 없다 — 설계 문서 §5).
3. **휴게소 ↔ 유가 연결의 키는 한국도로공사 0615 표준 코드다.** 휴게소 적재가 0615로 휴게소마다 주유소 표준 코드를
   정해 휴게소 값에 싣고, 유가는 같은 코드로 찾는다. 이름은 0615 안에서 노선 코드와 함께 후보를 고르는 데만 쓰고,
   모호하면 붙이지 않고 검토로 돌린다. 한 휴게소에 주유소가 여럿일 수 있어(양방향) 서비스 응답은 목록이다. 연결
   비율은 적재가 재서 세대에 남기고 하한 미만이면 경보한다.
4. 배포 순서: PinVi 관대한 파서 → Map → transport#324 → 상태 job → 확인.

## 검토한 대안과 트레이드오프

- **이름 하나(`name::::`)를 정체로 고정** — 정체가 원천 필드 품질에 흔들리지 않고 지금 id가 영구히 유지되지만 Map
  키와 transport 키가 갈라진다. **2026-12-02 소유자가 기각했다**(Map·transport 키가 같아야 한다).
- **정체 이름 정규화**("덕평"·"덕평휴게소"를 한 정체로) — transport 키가 정규화하지 않으므로 키가 갈라진다. 두지 않는다.
- **0615 표준 코드를 정체로 쓴다** — 가장 안정된 코드지만 이름 연결(ADR-127)로 얻는 값이고 transport 키와도 다르다.
  연결 키로만 쓴다.
- **유가 쪽에서 휴게소 자연키로 이름을 맞춘다(옛 방식 보강)** — 유가 job이 매시간 휴게소·0615를 함께 받아야 하고,
  단일 값 lookup으로는 양방향 휴게소의 주유소 둘을 표현하지 못한다.
- 트레이드오프: 원천이 노선·방향을 채우는 날 휴게소 Feature가 한 번 다시 만들어진다(PG 새 UUID, 옛 Feature 퇴역 —
  옛 UUID를 가리키던 소비자 참조는 `retired`로 보인다). 노선·방향 표기가 바뀔 때마다 같은 일이 생긴다.

## 결과

- Map과 transport의 휴게소 키가 늘 같다 — 한 키로 두 서비스를 오간다.
- 파서 수정 배포 때 휴게소 Feature가 한 번 다시 만들어진다. Valkey 상세는 옛 id로도 찾고, PG는 짝을 보고하며 옛
  Feature는 퇴역한다(설계 문서 §5 — PG 정체를 옮기는 재결박 절차는 후속 과제).
- 서비스 휴게소 `fuel_prices`가 목록이 된다 — PinVi가 두 모양을 모두 받는 파서를 먼저 배포한다.
- 연결 비율이 응답의 `join.status`(`ok`·`degraded`·`unavailable`)와 run 실패로 보인다. 옛 PG 이름 키 locator(#547)는
  걷어 냈다.
