# ADR-093: 수동 Feature의 origin과 exact identity claim을 분리한다

- 상태: accepted (2026-12-01 소유자 확정)
- 날짜: 2026-08-19
- 결정자: Codex(초안), human(2026-12-01 accepted)
- 관계: ADR-066, ADR-068, ADR-074, ADR-075, ADR-083, ADR-086, ADR-090, ADR-092, ADR-097, ADR-098
- 설계 문서: [수동 Feature의 origin과 exact identity claim — 설계 문서](../architecture/manual-feature-origin-and-identity.md) —
  세부 스펙·구현 기록의 정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다. 기존 설계 문서:
  [T-VN-M00 수동 Feature 생성 2차 설계](../reports/t-vn-m00-manual-feature-create-design-2026-08-19.md)

## 맥락

provider가 발행하지 않는 장소를 관리자 화면과 API로 만들어야 한다 — 큐레이션 대상은 있는데 provider place Feature가 없는
경우다. 종전의 관리자 생성 endpoint는 caller가 준 Feature ID·멱등 키·초기 상태를 받았고, caller 키 또는 이름·좌표로 legacy
ID를 만들었다.

관리자 UI BFF와 PinVi는 같은 endpoint와 같은 종류의 관리자 proxy 자격을 쓰고, actor header도 둘 다 보낼 수 있다. 이
경계에서 route 이름이나 actor 문자열로 origin을 정하면 PinVi가 만든 것까지 관리자 수동 생성으로 영구히 잘못 분류된다.

HTTP 재전송 키는 전송 멱등성이고 "같은 실체인가"는 데이터 불변식이다. 둘을 한 키로 쓰면 caller가 새 키를 보낼 때마다
중복 방지가 무력해진다. 반대로 이름·좌표를 정본 ID에 다시 넣으면 UUID 전환(ADR-068·083)이 되돌아간다.

## 결정

- **수동 Feature의 정본 identity는 서버가 발급한 UUIDv7이고, "같은 실체"의 exact 중복은 별도 claim이 막는다.** 이름·분류·
  주소·좌표·origin·멱등 키는 UUID의 재료가 아니다. 생성 시점의 exact 중복은 claim relation의 unique 제약이 동시 생성의 단일
  승자를 정하고, HTTP 멱등 ledger는 응답 유실 재생만 맡는다. claim은 이름·좌표를 고친 뒤에도 남는 append-only 생성 증거다 —
  purge도 claim을 지우지 않고, purge 기록과 유일성 예약 해제라는 단조 전이 하나만 허용한다.
- **생성 origin은 서버가 검증한 값만 별도 relation에 기록한다.** origin은 같은 command의 claim에 결박되고, 요청 body·actor
  문자열·사유 문구로 고르지 않는다. 허용 값은 그 queue·writer와 인증 경계를 실제로 배포한 것만 더하며, 과거의 공유
  경계에서 만들어진 행에는 origin을 추정해 넣지 않는다.
- **관리자 수동 생성은 관리자 UI BFF만 가진 생성 전용 2차 자격을 요구한다.** 기존 관리자 proxy 자격만으로는 생성할 수 없고
  이 자격은 PinVi에 배포하지 않는다. PinVi의 직접 생성은 닫는다 — PinVi가 낸 새 장소는 별도 인증 경계를 둔 요청 queue로
  들어오고, 그 queue가 배포되기 전에는 실패로 닫힌다.

## 검토한 대안과 트레이드오프

별도 대안 절은 없고, 원문의 컨텍스트와 근거가 다음 비교를 적는다.

- **재전송 멱등 키 하나로 "같은 실체"까지 판정** — caller가 새 키를 보낼 때마다 중복 방지가 무력해진다. 기각.
- **이름·좌표를 정본 ID의 재료로** — UUID 전환이 되돌아간다. claim으로 분리하면 이름·좌표 보정이 identity를 바꾸지 않으면서
  같은 실체의 동시 생성을 DB 제약으로 막는다. 기각.
- **route 이름·actor 문자열로 origin을 정하거나, 아직 구분할 수 없는 origin 값을 미리 열어 두기** — 서버가 실제로 구분할 수
  없는 값을 넣으면 "구분되고 있다"는 거짓 정본이 된다. 별도 2차 자격과 DB 실행 역할을 함께 닫아야 route 고정이 인증되지
  않은 배선 가정에 머물지 않는다. 기각.
- **procedure 검증만으로 불변식 유지** — privileged write와 복원 오류가 남는다. claim·origin·command 사이의 FK와 append-only
  trigger로 선언적으로 막는다.

## 결과

- 좋아지는 것: 정본 UUID, 중복 예약, 전송 멱등의 책임이 분리된다. exact 경합의 패자는 transaction 중단 없이 기존 정본 UUID를
  받는다. PinVi와 일반 관리자 proxy는 관리자 수동 생성 origin을 만들어 낼 수 없다. origin과 claim의 command 인과가 FK로
  고정되고 purge 뒤에도 증거가 남는다.
- 감수하는 것: 같은 장소라도 이름 표기나 좌표가 exact 규칙 밖으로 다르면 자동으로 막지 않는다 — 유사 후보 검토가 따로
  필요하다(ADR-097). 기존 생성 body와 응답 계약이 깨져 관리자 UI·OpenAPI·PinVi 직접 호출을 함께 정리해야 한다. 역할 세분화,
  backup manifest, ACL 재조정으로 migration 범위가 넓어진다.
- 되돌리려면: forward-only다. claim·origin이 0행이어도 downgrade하지 않으며, 물러서려면 생성 route를 닫고 후속 forward
  migration으로 고친다.
