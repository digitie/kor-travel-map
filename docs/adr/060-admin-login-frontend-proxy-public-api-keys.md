# ADR-060 — Admin 로그인, frontend proxy, public API key

- 상태: accepted
- 날짜: 2026-06-23
- 결정자: 기록 없음
- 관계: ADR-005, ADR-066
- 설계 문서: [Admin 로그인·frontend proxy·public API key — 설계 문서](../architecture/admin-login-proxy-public-api-keys.md) —
  세부 스펙·구현 기록의 정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다.

## 맥락

종전 결정(ADR-005)은 admin UI와 debug REST를 내부망 전제로 두고 코드 수준 인증을 두지 않았다. 그런데 admin UI가 운영
기능과 외부에 내주는 API key 발급까지 맡게 되면서, 브라우저가 backend를 직접 호출하는 구조로는 세션·감사 기록·API key
관리 요구를 채우기 어려워졌다. 같은 문제를 kor-travel-geo가 먼저 풀었다 — admin UI 로그인, HttpOnly 세션 쿠키, frontend의
API proxy, backend의 trusted-proxy 확인, public API key. Map도 같은 UX와 보안 경계를 따른다.

## 결정

- **admin UI는 로그인 세션과 same-origin frontend proxy 뒤에 둔다.** 단일 관리자 계정으로 로그인하고, 세션은 frontend
  server가 서명한 HttpOnly 쿠키다. 브라우저는 backend를 직접 부르지 않는다 — 모든 REST 호출이 frontend proxy(BFF)를
  지나고, proxy가 세션을 검증한 뒤 운영자 신원과 공유 secret을 backend에 넘기며, backend의 admin 경로가 그것을 확인한다.
  production에서 이 경계는 secret 없이 통과할 수 없고, 감사 actor는 검증된 proxy principal에서만 나온다(ADR-066).
- **공개 REST 표면은 Map이 발급한 public API key로 인증한다.** DB에는 key의 hash와 힌트만 두고 원문은 발급 응답에서 한
  번만 보여 준다. key는 header로만 받고 URL query로는 받지 않는다. 신뢰하는 admin proxy와 service token 요청은 key 검증을
  거치지 않는다.
- **credential은 경계를 넘어 대신 쓰이지 않는다.** Map의 public key, kor-travel-geo가 Map에 발급한 consumer key, VWorld
  provider key는 서로 대체하지 않고, 필요한 key가 없으면 fail-close한다. 브라우저는 geo를 직접 부르지 않고 same-origin
  BFF를 거치며, Map backend는 geo에 header로만 key를 보낸다.

## 검토한 대안과 트레이드오프

대안 비교 기록 없음. 기록된 것은 셋이다.

- 브라우저가 backend를 직접 호출하는 종전 구조는 세션·감사 기록·API key 관리 요구를 채우기 어렵다고 보았다.
- URL query로 key를 받는 호환 경로는 남기지 않았다 — access log·browser history·Referer에 credential이 남는 길을 없앤다.
- 로그인·로그아웃 감사 기록은 best-effort다 — 기록에 실패해도 로그인 응답을 깨지 않는다.

## 결과

- 좋아지는 것: 로그인하기 전에는 admin UI의 모든 화면과 API 경로가 로그인으로 간다. backend와 나누는 secret이 브라우저에
  드러나지 않고, DB에 API key 원문이 남지 않는다.
- 감수하는 것: 활성 Map key나 geo consumer key가 없으면 요청이 거부된다. production이 아닌 로컬·테스트 설정에서만 proxy
  secret 없이 admin gate를 건너뛸 수 있다.
- 되돌리려면: 기록 없음.
