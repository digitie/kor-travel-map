# ADR-100: DB LOGIN role를 3개에서 1개로 통합한다

- 상태: accepted
- 날짜: 2026-09-21
- 결정자: 사용자 + Claude
- 관계: ADR-090
- 설계 문서: [DB 단일 LOGIN role — 설계 문서](../architecture/db-single-login-role.md) — 세부 스펙·구현 기록의 정본. 이 ADR의
  결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다. 기존 설계 문서:
  [feature DB 부트스트랩](../architecture/feature-db-initialization.md)

## 맥락

vNext 우선순위가 정확성 → 단일 정본/설계적 우월성 → 단순성 → 보안 → 확장성 → 실측 성능 → 호환성 순으로 개정되어 단순성이
보안보다 위로 올라왔다. 같은 시기에 PinVi는 다중 role 모델을 버리고 geo·concierge·weather와 같은 단일 scoped app role
패턴으로 바꿨다.

ADR-090은 Map의 DB LOGIN 경계를 셋으로 나눴다 — schema DDL을 하는 migrator, API 서버의 runtime 계정, Dagster의 runtime
계정이다. 이 분리의 목적은 둘이었다. 하나는 runtime이 상태·감사 표에 SECURITY DEFINER procedure로만 쓴다는 강제 경계
자체이고, 다른 하나는 그 안에서 "이 쓰기가 API에서 왔는가 Dagster에서 왔는가"를 접속 계정으로 구분하는 부가적인 출처
세분화다.

LOGIN 계정이 셋이면 Manager의 배포 표면도 세 배가 된다 — 비밀번호, DSN, compose 환경변수, 자격증명 회전·재발급 경로가
계정 수만큼이다. 한쪽만 옮기고 다른 쪽을 놓치는 half-cutover 결함은 이 축의 개수에 비례한다.

## 결정

- **migrator·API runtime·Dagster runtime 세 LOGIN role을 하나로 통합한다.** migration, API, Dagster가 같은 LOGIN으로
  접속하고, 그 role이 종전 세 role의 membership을 합쳐 받는다. schema owner 권한은 자동으로 상속하지 않는다 — migration만
  명시적으로 role을 전환해 쓴다.
- **procedure와 trigger가 강제하는 쓰기 경계(ADR-090)는 바꾸지 않는다.** NOLOGIN owner 계층, SECURITY DEFINER procedure,
  감사 trigger는 그대로이고, runtime은 여전히 상태·감사 표에 직접 DML하지 못하고 procedure로만 쓴다.
- **접속 계정으로 호출 주체를 구분하던 감사 신호는 명시적으로 버린다.** 통합 뒤의 새 감사 행은 API가 쓴 것과 Dagster가 쓴
  것을 구분하지 않는다(과거 행의 구분은 남는다). 이 구분이 다시 필요해지면 접속 정체성에 암묵적으로 얹지 않고 procedure
  인자로 명시적 caller tag를 넘기는 방식으로 만든다.

## 검토한 대안과 트레이드오프

대안 비교 기록 없음 — 원문은 종전의 세 LOGIN 분리와만 견준다. 버리는 것은 procedure·trigger가 강제하는 1차 보안 경계가
아니라, 그 경계 안에서만 존재하던 2차 세분화(호출 주체가 API인지 Dagster인지)와 그것을 지키려고 배포 표면에 떠 있던 세
계정의 관리 비용이다. 우선순위 재배열(단순성이 보안보다 위)을 PinVi에 이어 Map의 LOGIN 경계에도 같게 적용했다.

## 결과

- 좋아지는 것: Manager 배포 표면의 role 자격증명이 세 벌에서 한 벌로 준다. 한 축만 옮기고 다른 축을 놓치는 종류의 결함
  표면이 그만큼 준다.
- 감수하는 것: 감사 기록에서 "API가 만든 변경"과 "Dagster가 만든 변경"을 구분할 수 없다. 한 연결이 종전 두 runtime이 하던
  일을 모두 할 수 있다.
- 되돌리려면: 되돌리는 절차는 원문에 없다. 통합은 Map의 role bootstrap·procedure 본문과 Manager의 bootstrap service·DSN
  설정을 함께 바꿨고, 통합 뒤에 쌓인 감사 행에는 호출 주체 구분이 없다.
