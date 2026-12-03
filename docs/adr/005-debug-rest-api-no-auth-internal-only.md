# ADR-005: 디버그 REST API는 인증 없음, 내부망 전용

- 상태: superseded by ADR-066
- 날짜: 2026-05-24
- 결정자: 사용자
- 관계: ADR-020, ADR-066
- 설계 문서: [디버그 REST API 인증 — 설계 문서](../archive/adr-005-debug-rest-api-no-auth-internal-only.md) — 세부 스펙·구현
  기록의 정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다.

## 맥락

라이브러리는 디버그 UI 백엔드로 자체 REST 라우터를 노출하려 했다. 외부 경계는 OpenAPI이고, 외부 소비자는 이 API를
HTTP로 부를 뿐 라이브러리에 의존하지 않는다. kor-travel-geo가 디버그 UI를 내부망 전용으로 두는 같은 패턴을 쓰고 있었다.

## 결정

- **디버그·관리 API 코드에는 인증 로직을 넣지 않는다.** 내부망 사용을 전제로 하고, 밖에 노출할 때의 인증·네트워크 보호는
  앱 코드 밖의 infra 계층(reverse proxy SSO, IP allowlist)이 맡는다.

## 검토한 대안과 트레이드오프

대안 비교 기록 없음. 감수한 것: 운영자가 잘못 외부에 노출하면 데이터가 샐 수 있다 — 기본 바인드를 루프백으로 두어
대응했다.

## 결과

- 당시 좋아진 것: 라이브러리 코드가 단순해지고 디버그 UI 개발이 빨라졌다.
- 대체: ADR-066이 production의 debug·operator·service 인증을 route policy matrix와 fail-closed 기동으로 바꿨다. 별도 API
  패키지 위치는 ADR-020을 따른다.
