# ADR-107 — Dagster 복구·제한 전송과 관리자 UI의 Common 채택

- 상태: accepted
- 날짜: 2026-10-05
- 결정자: human, Codex
- 설계 문서: [Dagster 복구·제한 전송과 관리자 UI의 Common 채택 — 설계 문서](../architecture/common-dagster-runtime-adoption.md) —
  세부 스펙·구현 기록의 정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다.

## 맥락

Map의 긴 수집과 Dagster 조회가 다른 요청에 실패를 전파하거나, 최근 실행 목록 밖의 활성 job을 숨길 수 있었다.
Weather·Transport·Geo·PinVi와 같은 복구·메모리·관리자 UI 기반을 쓰라는 사용자 지시가 있었다.

## 결정

- **API·Dagster 패키지는 kor-travel-common의 HTTP·Dagster 확장을 고정 commit으로 소비하고, 관리자 UI는 같은 공통
  로그인·메뉴·Dagster UI 산출물을 쓴다.**
- **Map의 canonical operation·curation snapshot·queue·인증·REST 경계는 앱이 계속 소유한다.** 저장소를 우회하는 자동 write
  run 복제는 허용하지 않고 기존 identity와 복구 절차를 쓴다.

## 검토한 대안과 트레이드오프

대안 비교 기록 없음. 감수한 것: 요청별 HTTP client는 불확실한 연결 재사용을 막지만 새 요청마다 연결을 만드는 비용이 든다.
shared Dagster 운영 설정은 Manager의 배포 경계를 따른다.

## 결과

- 좋아지는 것: 공통 timeout·응답 제한과 job runtime tag가 적용되고, step·DB 연결·bundle 배치가 제한된다.
- 감수하는 것: 위의 연결 생성 비용과 Manager 배포 경계에 대한 의존.
- 되돌리려면: 원문에 기록이 없다.
