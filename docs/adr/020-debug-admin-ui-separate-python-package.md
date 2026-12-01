# ADR-020: 디버그/admin UI는 별도 Python 패키지 (`kor-travel-map-admin`)

- 상태: accepted(부분 대체 ADR-055·066)
- 날짜: 2026-05-24
- 결정자: 사용자
- 관계: ADR-005, ADR-045, ADR-055, ADR-066
- 설계 문서: [API 서버·관리 UI 별도 패키지 — 설계 문서](../architecture/api-server-separate-python-package.md) — 세부
  스펙·구현 기록의 정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다.

## 맥락

디버그 REST API를 메인 라이브러리 안에 옵션 라우터로 두면 라이브러리가 FastAPI·Uvicorn 의존을 짊어지고, 함수
라이브러리와 HTTP 서버의 책임 경계가 흐려지며, UI를 따로 배포·실행하기 어렵다. 외부 소비자는 자기 API 계층을 가질 수
있어 라이브러리에서 FastAPI를 가져올 이유가 없다. kor-travel-geo는 UI를 별도 패키지로 운영하고 있었다.

## 결정

- **HTTP 서버와 관리 UI는 메인 라이브러리와 별개 패키지로 둔다.** 메인 라이브러리에는 FastAPI·Uvicorn 의존과 API 하위
  패키지를 두지 않고, 서버 패키지가 메인 라이브러리를 의존한다. 그 패키지를 REST backend와 admin frontend로 나누는 구성은
  ADR-055가, 인증 경계는 ADR-066이 정한다.

## 검토한 대안과 트레이드오프

- **메인 라이브러리 안의 옵션 라우터(ADR-005의 설계)** — 라이브러리 설치에 서버 의존이 딸려 오고 책임 경계가 흐려진다.
  버렸다.
- 감수한 것: 패키지 둘을 관리해야 하고, 서버 쪽이 라이브러리 판을 따라가야 해 release를 맞춰야 한다.

## 결과

- 좋아지는 것: 라이브러리 설치 크기가 줄고, 서버·UI를 따로 버전 관리·배포할 수 있으며, UI에 무엇을 들이든 라이브러리에
  영향이 없다. import-linter 계약이 메인 라이브러리의 FastAPI·Uvicorn import를 CI에서 막는다.
- 감수하는 것: 위의 패키지 관리·release 동기 부담.
- 되돌리려면: 원문에 기록이 없다.
