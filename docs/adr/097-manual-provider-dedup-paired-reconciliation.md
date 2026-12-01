# ADR-097 — 수동/Provider 중복 판정과 소비자 참조 재결합을 append-only paired protocol로 둔다

- 상태: accepted
- 날짜: 2026-08-21
- 결정자: human(paired cutover 선택), Codex(구현안)
- 관계: ADR-063, ADR-068, ADR-074, ADR-075, ADR-081, ADR-093
- 설계 문서: [수동/Provider 중복 판정과 소비자 참조 재결합 — 설계 문서](../architecture/manual-provider-dedup-reconciliation.md) —
  세부 스펙·구현 기록의 정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다. 기존 설계 문서:
  [T-VN-M05 수동/Provider 중복 판정과 paired 참조 재결합 설계](../reports/t-vn-m05-manual-provider-dedup-design-2026-08-21.md)

## 맥락

수동 생성 경로는 provider 밖에서 만든 Feature의 identity와 origin을 불변으로 보존한다(ADR-093). 나중에 provider가 같은
실체를 발행하면 두 Feature가 공존한다. 기존 dedup 검토 큐는 provider끼리의 일반 후보 큐다 — 수동 origin을 후보 입력으로
읽지 않고, 점수가 높으면 master 자동 선정·원천 연결 이동·loser 상태 전이를 허용하므로 이 경우의 안전 경계로 쓸 수 없다.

수동 Feature는 PinVi 같은 외부 소비자가 참조하는 대상일 수 있다. Map DB만 병합하면 소비자는 은퇴한 identity를 계속
보관한다. 반대로 Map이 소비자 DB를 직접 갱신하면 OpenAPI 경계(ADR-045)를 깨고, 네트워크 실패와 재시도에서 어느 쪽이
적용됐는지 증명할 수 없다.

## 결정

- **수동/provider 중복은 일반 dedup 경로와 분리한 전용 후보·판정으로 다루고, 자동 병합하지 않는다.** 점수가 기존 자동 임계
  이상이어도 후보는 언제나 관리자 판단 대상이다. 후보와 판정은 고치거나 지울 수 없는 append-only 증거이고, 원천·Feature·
  채점 기준이 달라지면 종전 회차는 대체된 것으로 닫고 새 회차를 만든다.
- **판정은 관리자가 생존자를 명시해서 하고, 은퇴하는 것은 수동 Feature뿐이다.** 생존자는 provider Feature만 될 수 있으며
  원천 연결 이동, 일반 loser 연쇄, provider Feature 은퇴는 하지 않는다. 수동 Feature가 은퇴하는 판정은 소비자가 해야 할
  참조 조치(재결합 또는 분리)를 불변 event로 남긴다.
- **소비자 참조의 재결합은 Map이 소비자 DB를 고치지 않고, 소비자가 event를 당겨 가 자기 transaction에서 반영한 뒤 ack하는
  protocol로 한다.** event 계약은 특정 소비자의 이름을 식별자·역할·환경변수·경로에 넣지 않는 service 계약이다. principal마다
  한 worker가 가장 이른 미확인 event부터 순서대로 처리하고, ack와 구독 cursor는 append-only로 남는다. 이 protocol은 paired
  cutover다 — 첫 소비자가 같은 명세를 vendoring해 durable worker와 격리된 paired 시험을 통과한 release에서만 켠다.

## 검토한 대안과 트레이드오프

별도 대안 절은 없고, 원문의 컨텍스트가 다음 비교를 적는다.

- **기존 일반 dedup 큐와 자동 master 선정 경로를 쓰기** — provider끼리의 후보 큐라 수동 origin을 읽지 않고 높은 점수에는 자동
  병합을 허용한다. 수동 Feature의 안전 경계로 쓸 수 없다. 기각.
- **Map DB만 병합하기** — 소비자가 은퇴한 identity를 계속 보관한다. 기각.
- **Map이 소비자 DB를 직접 갱신하기** — OpenAPI 경계를 깨고, 실패·재시도에서 어느 쪽이 적용됐는지 증명할 수 없다. 기각.

## 결과

- 좋아지는 것: origin과 provider 계보를 보존한 채 사람만 생존자와 참조 조치를 정한다. Map과 소비자가 각각 실패해도
  append-only event·ack·receipt로 재시도 위치를 판별할 수 있다. 한 principal의 전달은 순서와 단일 worker가 보장돼 참조 변경이
  역순으로 적용되는 경로가 없다. provider ETL의 원천 연결·lifecycle 정본이 일반 dedup 병합과 섞이지 않는다.
- 감수하는 것: 역할·ACL, backup, OpenAPI vendor, 소비자 migration, paired live 증거가 한 release 계약이 되어 구현 범위가 작지
  않다. 첫 소비자에서 큐레이션 receipt에 묶인 참조처럼 이 protocol이 바꾸지 않는 대상은 막힌 채 미확인으로 남고, 독립된
  다른 protocol이 풀어야 한다.
- 되돌리려면: 되돌리는 절차는 원문에 없다. 후보·판정·event·ack는 고치거나 지울 수 없는 증거로 남고, 소비자가 같은 명세를
  vendoring한 paired 계약이다.
