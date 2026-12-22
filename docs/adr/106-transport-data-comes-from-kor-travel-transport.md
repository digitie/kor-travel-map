# ADR-106: 주유소·유가·휴게소·고속도로 돌발·공항은 kor-travel-transport export에서 받는다

> [ADR-138](../adr/138-map-retires-transport.md) 이후 교통 연동·적재는 과거 기록이다. 일반 장소 및 참조 ID는 유지한다.

- 상태: accepted
- 날짜: 2026-10-02
- 결정자: 소유자
- 관계: ADR-088, ADR-098, ADR-102, ADR-114, kor-travel-transport ADR-013
- 설계 문서: 없음. `docs/etl/kor-travel-transport-export-etl.md`는 2026-12-22에 지웠다(원문은 git 이력). 남길 결정은 아래 "계속 지킬 세부
  결정"에 옮겼고 번호는 그 문서의 것이다. export 계약의 정본은 kor-travel-transport `docs/architecture/service-exports.md`다.

## 맥락

Map은 주유소·유가(OpiNet), 휴게소·휴게소 유가·고속도로 돌발(한국도로공사), 공항(KRAirport)을 provider 라이브러리로 직접
받았다. 같은 플랫폼의 kor-travel-transport가 같은 상류를 수집하고, Map을 위한 내부 서비스 export를 낸다(transport ADR-013).
두 서비스가 같은 상류를 따로 부르면서, OpiNet 무료키의 호출 예산·scope·일일 합치기 같은 관리가 Map에도 있었다. 소유자는
Map이 transport에서 얻을 수 있는 것은 transport API로 바꾸고, 필요하면 transport API를 고치라고 결정했다.

## 결정

- **이 데이터의 수집은 kor-travel-transport가 맡고, Map은 그 상류 provider를 직접 부르지 않는다.** 여섯 dataset을 transport의
  내부 서비스 export에서 받고, provider 정체성은 transport 서비스(내부 원천)로 바꾸되 자연키는 그대로다. 받은 값을 어디에
  두는지는 뒤 ADR이 바꿨다 — 현재 값은 메모리 DB 상태(ADR-114), 장소는 PG place([종전 ADR-120](../etl/transport-reference-places-etl.md))다.
- **transport export 계약은 핀하지 않고 런타임 검증으로 지킨다.** export는 Map을 위해 있으므로 Map에 필드·모양이 필요하면
  transport API를 직접 바꾼다(같은 PR 쌍, 버전·호환 층·옛 모양 shim 없음). Map은 transport OpenAPI를 vendoring하거나
  revision으로 핀하지 않는다. 응답은 엄격히 검사하는 계약 모듈이 변환 입력으로 바꾸고, 어긋나면 run을 실패시킨다 — 내부
  서비스를 읽는 이 모듈은 공개 provider client를 감싸는 wrapper가 아니다. transport 쪽 drift는 transport CI가 막는다.

## 검토한 대안과 트레이드오프

- **provider 라이브러리로 계속 직접 받는다(종전)** — 같은 상류를 두 서비스가 따로 부르고, OpiNet 한도 관리가 Map에 남는다.
  버렸다.
- **transport OpenAPI를 vendoring하거나 revision으로 핀한다** — repin 절차가 과하다는 소유자 결정으로 버렸다. 대신 응답을
  엄격히 검사하고, Map이 소유한 대표 응답으로 파서·변환을 시험한다.
- 감수한 것 — 이 dataset들은 transport 가용성에 묶인다. OpiNet 원천이 transport의 브라우저 수집이라 공식 API보다 원천 변화에
  약하다(소유자 수용). prod Map DB가 비어 있어 shadow 기간 없이 바로 전환했고 rollback 경로에 투자하지 않았다.

## 결과

- 좋아지는 것: 같은 상류를 한 번만 부른다. Map 주유소가 시군 회전 일부에서 전국으로 넓어지고, OpiNet 무료키 한도 관리가
  Map에서 사라진다.
- 감수하는 것: transport가 멈추면 적재가 실패한다 — 오래된 값을 새 값처럼 적재하지 않고, 실패한 run은 아무것도 적재·삭제하지
  않는다. 운영 게이트가 "외부 호출 0"으로 쓰던 operation(공항)이 이제 transport 내부 export를 한 번 부른다.
- 되돌리려면: rollback 경로는 두지 않았다. 옛 provider 적재·의존·env와 Manager의 키를 같은 변경에서 지웠으므로, 다시
  들이려면 Map과 Manager를 함께 바꿔야 한다.

## 계속 지킬 세부 결정

설계 문서를 지우면서 옮겼다(2026-12-22). 적재는 ADR-138로 끝났지만 이미 저장된 행을 읽으려면 필요한 내용이다.

- **결정 1·2 — 정체성.** 저장된 교통 장소의 provider는 `kor-travel-transport`(`source_kind=internal`)이고 자연키는 옛 provider와 같다.
  dataset별 자연키는 [transport-reference-places-etl.md](../etl/transport-reference-places-etl.md)의 "저장된 교통 장소의 식별자"에 있다.
  migration `404`가 옛 dataset의 identity를 새 dataset으로 옮기고 옛 dataset을 껐다. 옛 dataset 행은 이력으로 남는다.
- **결정 6a — 유가의 관측 시각.** `PriceValue.observed_at`은 transport가 그 값을 현재가로 **마지막으로 확인한** 시각이다. 오피넷이 가격을
  바꾼 시각은 payload `provider_updated_at`에 있다. 과거 가격 조회의 날짜 표시는 앞의 것을 쓴다. 화면의 "과거 날짜" 표식은 provider가
  아니라 가격 도메인 `opinet_gas_station`으로 고른다.
- **결정 6b — 가격 feature의 주소.** 가격 feature는 역지오코딩하지 않고 부모 장소의 행정구역 코드를 이어받았다(코드가 `ADR-106 M5`로
  인용한다).
