# ADR-083: 비파생 UUIDv7 정본 generator와 응답 feature_id 값 전환

- 상태: accepted
- 날짜: 2026-08-05
- 결정자: human, AI agent
- 관계: ADR-068, ADR-098
- 설계 문서: [비파생 UUIDv7 generator와 응답 feature_id 값 전환 — 설계 문서](../architecture/nonderived-uuid-generator-and-value-cutover.md) —
  세부 스펙·구현 기록의 정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다.

## 맥락

ADR-068이 UUID 정본 identity로 옮기는 골격(경계에서의 alias 해석, backfill, "PinVi 선전환 → checksum 일치 → 응답 전환"
순서)을 세웠고, 기존 행은 legacy id에서 결정적으로 파생한 UUID로 backfill된 채 dual read/write 상태였다. 값 전환
직전에 남은 결정이 셋이었다 — 신규 행의 UUID를 계속 파생할 것인가, 파생 등식을 강제하던 DB 제약과 소비자(PinVi) 검증
계약을 어떻게 고칠 것인가, 응답의 식별자 값을 UUID로 바꿀 때 어느 자리가 치환이고 어느 자리가 요청 표기의 echo인가.

파생 generator를 유지하면 legacy id와 UUID가 영구히 결합되어 legacy의 물리 제거가 성립하지 않고, alias 표가 "다시
계산할 수 있는 캐시"로 오독된다. 비파생으로 가면 행별 파생 등식에 걸려 있던 DB 제약·PinVi 계약·alias map 검증을 함께
고쳐야 한다.

## 결정

- **신규 Feature의 정본 UUID는 legacy id에서 파생하지 않는 UUIDv7이다.** 생성기는 app 쪽 하나가 정본이고 DB 쪽에는 같은
  레이아웃의 안전망만 둔다 — 둘을 다른 규칙으로 두지 않는다. v7의 시간 정렬성은 내부 인덱스 지역성을 위한 것이지 API
  계약이 아니다(식별자는 opaque 문자열). 이미 backfill된 세대의 파생 UUID는 값을 바꾸지 않고 영구 보존한다.
- **파생 등식은 계약이 아니다.** 파생을 강제하던 DB 제약을 내리고, 소비자의 alias map 검증에서도 행별 파생 등식을
  뺀다 — 검증은 정해진 모양·닫힌 alias 종류·checksum 대조로 하고, 두 저장소가 같은 기준 vector를 회귀 기준으로 쓴다.
- **응답의 identity는 UUID 정본이고, 소비자가 요청에 실어 보낸 키는 요청 표기 그대로 돌려준다.** 응답 `feature_id`의
  값 전환은 read 표면 전체를 한 번의 릴리스로 한다. 요청 표기를 되돌려 주는 자리(echo)는 치환하지 않는다. 값 전환
  뒤에는 클라이언트가 응답의 UUID를 되돌려 보내므로, Feature를 가리키는 입력은 모두 경계에서 해석한다.

## 검토한 대안과 트레이드오프

- **파생 generator 유지** — legacy id와 UUID가 영구히 결합되어 legacy 제거의 전제가 서지 않는다. 버렸다. 대가로 파생
  등식에 걸려 있던 DB 제약, PinVi 검증 계약, alias map 검증을 함께 고쳤다.
- **파생 제약을 내린 자리를 trigger 같은 절차로 메우기** — 복제 role로 우회하는 창구가 남는다. 당시 선언적 제약으로
  메웠다.
- 치환과 echo의 경계: 소비자가 런타임에 echo 등식을 강제하고 있어 echo 자리는 바꾸지 않는다. "응답 identity는 UUID
  정본, 상호작용 키는 요청 표기"라는 규칙 하나로 갈랐다.

## 결과

- 좋아지는 것: identity와 파생 규칙이 분리되어 legacy 물리 제거의 전제가 생기고, alias 표가 유일한 해석 경로라는
  ADR-068의 원칙이 실질이 된다.
- 감수하는 것: 값 전환은 PinVi 짝 변경을 먼저 배포한 뒤 Map을 올리는 순서를 지켜야 했고, PinVi는 값 전환 뒤 계약
  snapshot을 다시 추출해 고정한다.
- 되돌리려면: 되돌리는 절차는 기록되지 않았다. 파생 generator로 돌아가는 안은 뒤의 ADR-098이 기각했다.
