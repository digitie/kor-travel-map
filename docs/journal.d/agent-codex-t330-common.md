## 2026-12-15 — Common 종료 상태 확인

- [Common #195](https://github.com/digitie/kor-travel-common/pull/195) UI 제작본 `fbd3a3fad165`과 정책 `ff120b4dbf94`에 고정했다. Python은 `c0001652f24c`를 유지한다.
- 서버에서 정상 종료를 시작한 WebSocket의 중복 close 호출을 생략한다. 공용 UI 시험 667건이 통과했고 공식 산출물과 로컬 제작본이 일치했다.

## 2026-12-14 — 운영 공통 코드 전환

- [Common T-330](https://github.com/digitie/kor-travel-common/pull/179)의 소비자 전환 범위를 점검한다. 권한·도메인 계약·색상은 유지한다.
- [Common #193](https://github.com/digitie/kor-travel-common/pull/193)·[#194](https://github.com/digitie/kor-travel-common/pull/194)를 반영한 1.0.0 후보로 Python과 관리자 화면의 원본 커밋을 `c0001652f24c`에 맞췄다. 산출물 목록과 CI 정책은 `2a2fbb8cab5a`에 고정했다. [제작 이력과 원장](../packages/kor-travel-map-admin/frontend/vendor/README.md)에 직전 후보 기록도 남겼다.
- Map의 ‘실시간 로그’ 탭을 떠날 때 공용 클라이언트는 서버가 `hello.disconnect_supported=true`를 알린 연결에서만 `disconnect`를 보내고 서버의 정상 종료를 기다린다. 미지원 연결은 기존 방식으로 닫는다. 기간별 로그 조회와 폴링에는 이 절차가 적용되지 않는다.
- 로컬에서 Python 의존성 세 곳과 CI 참조 두 곳을 확인했다. 보관 파일 8개의 이름·버전·SHA-512를 원장과 대조하고 웹에서 쓰는 7개의 경로·버전·무결성 값을 잠금 파일과 대조했다.
- 다음: 후보의 CI 결과와 실제 브라우저에서의 실시간 로그 종료를 확인한다. 최종 패키지 고정 전에는 배포하지 않는다.
