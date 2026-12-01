# ADR-123 — 관리자 UI와 지도 공용 구현 채택

- 상태: accepted — 사용자 확정 방향이며 배포 승인과는 구분한다
- 날짜: 2026-11-11
- 결정자: 사용자
- 관계: ADR-037
- 설계 문서: [관리자 UI와 지도 공용 구현 채택 — 설계 문서](../architecture/common-admin-ui-adoption.md) — 세부 스펙·구현
  기록의 정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다.

## 맥락

원문에 맥락 절은 따로 없다. 범위는 Map frontend이고 DB·인증 세션·REST·transport 정책은 바꾸지 않는다. 운영 표·UI
primitive·지도·로그인을 앱마다 따로 두지 않고 공용 구현으로 옮기는 결정이다.

## 결정

- **운영 표는 common VirtualTable 한 구현을, 버튼·dialog 같은 Radix primitive는 common을 쓴다.** 앱의 추가 변형·도메인
  행위는 얇은 로컬 조합에 둔다.
- **지도 생성·해제·VWorld 스타일은 공용 web/core public API에 맡기고, 도메인 마커·클러스터·geometry 정책은 Map에
  둔다.** 모든 앱은 부모가 제공한 같은 패키지와 원장을 쓴다.
- **로그인은 common LoginForm을 쓰고, 원격 상태는 Query·UI 상태는 Zustand라는 기존 경계(ADR-037)를 유지한다.**

## 검토한 대안과 트레이드오프

대안 비교 기록 없음. 감수한 것: 기존 표 컴포넌트의 public props와 타입 사용을 보존해야 하고, Base UI와 범용 floating
위치 계산을 걷어 낸다. 복잡한 편집 폼은 별도 단위로 옮기며 기존 검증을 지우지 않는다.

## 결과

- 좋아지는 것: 운영 표·primitive·지도·로그인이 여러 앱에서 한 구현으로 모인다.
- 감수하는 것: 공용 패키지의 최종 commit과 pack 고정을 부모가 정하므로 그와 함께 움직여야 한다. 새 UI 이미지는 검증·독립
  리뷰·CI·머지·부모 승인 뒤에만 배포한다.
- 되돌리려면: 원문에 기록이 없다.
