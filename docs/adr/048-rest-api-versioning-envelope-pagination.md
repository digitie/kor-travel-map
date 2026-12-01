# ADR-048: REST API versioning을 admin/ops까지 확장하고 envelope·pagination·parameter·response 정합성 표준을 고정한다

- 상태: accepted
- 날짜: 2026-06-09
- 결정자: 사용자
- 관계: ADR-045, ADR-046, ADR-068, ADR-073, ADR-083
- 설계 문서: [REST API versioning·envelope·pagination 정합성 표준 — 설계 문서](../architecture/rest-api-versioning-envelope-standard.md) —
  세부 스펙·구현 기록의 정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다(코드·문서의 `ADR-048 #N`도 그
  결정 번호다). 기존 설계 문서: [rest-api.md](../architecture/rest-api.md)(전 표면 계약의 정본).

## 맥락

앞선 정리가 외부 표면의 `/v1` 계약을 다시 쓰고 옛 alias를 걷어 냈지만 두 가지가 남았다.

- admin·ops·debug 표면은 버전 없이 두기로 고정돼 있었는데, 소유자가 admin 표면도 versioning하라고 지시했다.
- 코드를 실측하니 표면마다 어긋난 것이 남아 있었다 — 라우터마다 따로 둔 메타 모델, 여러 종류의 page-size 파라미터와
  상한, 두 가지 bbox 인코딩, 상태 필드 이름과 응답 식별자 접미사의 불일치.

## 결정

- **versioning을 전 표면으로 넓히고, breaking change의 수단은 major version 하나로 둔다.** admin·ops·debug 표면도 외부
  표면과 같은 version prefix 아래에 두고 liveness 확인 경로만 버전 없이 둔다. 소비자 전용 namespace는 두지 않는다 — Map은
  범용 표면이다. 1.0 GA 전에는 현재 major를 그 자리에서 바꿀 수 있고, GA에서 동결한 뒤에는 새 major를 내고 직전 major를
  함께 지원한다.
- **전 표면이 응답·요청 규약 하나를 공유한다.** 응답은 payload와 메타(페이지네이션·추적·뷰 해석)를 분리한 공유 envelope
  하나이고, pagination·parameter·응답 식별자 명명·오류 형식도 표면마다 따로 두지 않는다. 오류는 RFC 7807 problem+json으로
  낸다.
- **외부에 나가는 `feature_id` 값은 바뀌지 않는다.** provider 재적재·사용자 편집·버전 승급·soft delete에도 같은 값이고,
  정체성이 바뀌는 사건은 id 변경이 아니라 새 feature와 link로 모델링한다. 단서 하나: 정본 identity를 UUID로 옮기면서
  응답 `feature_id` 값을 계획된 cutover로 한 번 바꿨다(ADR-083). 정본 identity와 응답 값의 형식은 ADR-068·ADR-083이 정한다.

## 검토한 대안과 트레이드오프

- **admin·ops·debug를 버전 없이 두기(앞선 정리의 결정)** — breaking change를 나눌 수단이 운영 표면에는 없게 된다. 소유자
  지시로 뒤집었다.
- **REST 경계에서만 이름을 바꾸고 안쪽은 영구 매핑으로 두기** — 무-shim 원칙(ADR-046)과 어긋난다. 물리 컬럼·ORM·repo까지
  이름을 맞추는 쪽을 골랐고, 테이블별 migration과 큰 기계적 변경을 감수했다. 자연키·복합키·provider 어휘는 본질이 달라
  개명 대상이 아니다.
- **이중 지원·deprecation 기간 두기** — 두지 않았다. pre-production 단계라 외부 소비자를 한 번에 깨는 것을 의도적으로
  받아들였고, 안정 spec이 소비자가 따라올 기준이다.

## 결과

- 좋아지는 것: 외부·내부 전 표면이 버전·envelope·pagination·오류·명명 규약을 공유한다. 응답 모양을 한 곳에서 바꿀 수 있고
  요청 추적이 일관된다. 사람이 읽는 계약 정본은 전 표면 문서 하나로, 기계 정본은 OpenAPI로 모이고 둘이 어긋나면 OpenAPI가
  우선한다.
- 감수하는 것: admin·ops까지 version prefix 아래로 옮기면서 라우터 mount·OpenAPI export·frontend·문서를 한꺼번에 바꿔야
  한다. 내부 식별자의 물리 개명은 테이블별 migration과 큰 기계적 변경을 부른다.
- 되돌리려면: 기록 없음. 계약을 다시 바꾸는 일은 위 major version 규칙을 따른다.
