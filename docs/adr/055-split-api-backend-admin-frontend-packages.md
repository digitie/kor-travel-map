# ADR-055: REST API Python backend와 admin frontend를 별도 패키지로 분리한다

- 상태: accepted
- 날짜: 2026-06-13
- 결정자: 사용자
- 관계: ADR-020, ADR-045, ADR-046, ADR-054
- 설계 문서: [REST API backend·admin frontend 패키지 분리 — 설계 문서](../architecture/api-backend-admin-frontend-split.md) —
  세부 스펙·구현 기록의 정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다. 기존 설계 문서:
  [debug-ui-package.md](../architecture/debug-ui-package.md)(API·admin 패키지 경계와 라우터 정책).

## 맥락

ADR-020·ADR-045 이후 admin 이름의 패키지 하나가 FastAPI REST backend와 Next.js admin UI를 함께 담고 있었다. 그런데 그
backend는 admin이 아닌 공개(user-facing) REST 표면도 제공하고, 성능 계측도 admin 라우터가 아니라 REST API 전체를 대상으로
한다. admin이라는 Python 배포 이름은 backend의 책임을 admin UI로 오해하게 만들었고, 설정 prefix도 API 서버 설정과
frontend 설정을 섞어 보이게 했다.

## 결정

- **REST/OpenAPI backend는 admin frontend와 별개인 Python 배포다.** 공개·admin·ops·debug REST를 한 FastAPI app으로 내는
  backend가 자기 패키지·import 이름·설정 prefix를 갖고, OpenAPI export와 기계 정본(전체 spec과 공개 subset spec)도 그
  패키지에 둔다.
- **admin frontend는 backend의 소비자이지 backend의 identity가 아니다.** admin 이름은 Next.js frontend 패키지가 갖는다.
  Docker에서도 api service는 backend 패키지를 설치하고 frontend service는 frontend만 빌드한다.

## 검토한 대안과 트레이드오프

- **backend와 frontend를 admin 이름의 한 패키지에 두기(종전 상태)** — backend는 admin 경로만 맡지 않는데 이름이 그 책임을
  admin UI로 오해하게 하고, API 서버 설정과 frontend 설정이 한 prefix에 섞여 보인다. 버렸다.

## 결과

- 좋아지는 것: backend 패키지의 이름과 설정이 실제 책임(REST API 전체)과 맞는다. Docker·CI·OpenAPI drift gate가 backend와
  frontend build를 따로 다뤄 변경 영향과 실패 원인을 더 분명히 추적한다.
- 감수하는 것: 옛 backend 이름·import·설정·frontend 환경변수를 위한 호환 shim이 없다(ADR-046).
- 되돌리려면: 기록 없음.
