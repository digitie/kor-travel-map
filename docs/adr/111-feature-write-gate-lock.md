# ADR-111 — Feature advisory fence는 Feature마다가 아니라 전역 gate 하나다

- 상태: accepted
- 날짜: 2026-10-13
- 결정자: Claude
- 관계: ADR-011, ADR-103, ADR-115, ADR-117
- 설계 문서: [Feature 쓰기 전역 gate와 잠금 순서 — 설계 문서](../architecture/feature-write-gate-lock.md) — 세부 스펙·
  구현 기록의 정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다.

## 맥락

curation과 Feature 의미 writer는 같은 Feature를 동시에 바꾸지 않으려고 Feature마다 transaction 범위 advisory lock을
잡아 왔다. 단건 writer에게는 맞는 모양이다. 그런데 dataset 전체를 건드리는 대량 프로시저들도 같은 잠금을 대상
Feature마다 하나씩 잡았다.

advisory lock은 transaction이 끝날 때까지 공유 lock table의 칸 하나를 차지하고, 그 표는 cluster 전체가 함께 쓴다.
Map DB는 공용 PostgreSQL instance 안에 있다(ADR-103). Feature 약 1만 2천 건인 dataset 하나의 root 완결이 lock table을
다 써 롤백됐고, 재시도가 되풀이되는 동안 같은 cluster의 다른 tenant까지 lock을 잡지 못했다. lock table 설정을 올리는
것은 상한을 옮길 뿐이다 — 수십만 행인 원천이 있다.

## 결정

- **Feature advisory fence는 전역 gate 하나다.** 대량 writer는 Feature별 잠금 대신 전역 gate를 배타로 한 번 잡는다 —
  잠금 수가 데이터 크기와 무관해진다. 단건 writer는 Feature별 잠금 바로 앞에서 같은 gate를 공유로 잡는다. "Feature 잠금
  앞에는 언제나 gate"라는 규칙 하나로 두고(방금 발급한 새 Feature에도 같다) 예외 목록을 만들지 않는다. 두 writer의
  Feature 집합이 겹치면 직렬화된다는 종전 보장은 그대로다 — 단건끼리는 공유라 서로 막지 않고 Feature별 잠금이 막는다.
  적재기는 원천 수신과 지오코딩을 이 fence를 쥔 쓰기 transaction 밖에서 끝내고, fence는 쓰는 동안만 쥔다
  ([snapshot-load-spool-then-write.md](../architecture/snapshot-load-spool-then-write.md)).
- **한 transaction이 잡는 전역 잠금의 순서는 하나다.** protocol gate(P) → pipeline lineage(L) → curation import →
  Feature·curation 의미 쓰기 fence → 전역 gate → Feature별 잠금 → curation catalog 쓰기 순이다. 공유로 든 gate를 같은
  transaction에서 배타로 올리지 않는다. SQL 루틴(중첩 호출과 trigger 포함)과 Python 호출이 모두 이 순서를 따르고,
  lint가 head schema의 모든 루틴을 펼쳐 센다. 맨 앞의 P와 L, writer별 분류는 ADR-115가 더했고 P는 배타 전용이다(ADR-117).

## 검토한 대안과 트레이드오프

- **대량 writer의 Feature 잠금을 그냥 지운다** — Feature 잠금을 잡는 모든 writer가 이미 의미 쓰기 fence를 든다면
  Feature 잠금은 중복이라 지워도 된다. 사실이 아니다. 그 fence를 잡지 않는 관리 명령들이 있어, 지우면 그 명령과 root
  완결이 같은 Feature를 동시에 바꿀 수 있다. gate는 그 경로들을 고치지 않고 같은 직렬화를 유지한다. 기각.
- **lock table 설정을 올린다** — Manager 쪽 응급조치였다. 상한을 옮길 뿐이다.
- 감수한 것 — 서로 다른 dataset의 대량 writer 둘이 동시에 도는 것을 잃는다. 잃는 것은 그것뿐이다.

## 결과

- 좋아지는 것: 대량 writer 한 transaction의 advisory lock 수가 데이터 크기와 무관한 상수다. lock table 칸 수보다
  Feature가 많은 dataset의 root 완결도 통과한다(통합 검사가 센다).
- 감수하는 것: 서로 다른 dataset의 대량 writer는 직렬화된다. 단건 API 명령은 대량 writer 뒤에서 대기 상한까지
  기다리고, 넘으면 재시도 가능한 503을 받는다(OpenAPI·PinVi 계약은 바뀌지 않는다). root 완결은 gate를 기다리지
  않는다 — gate가 바쁘면 그 시도는 실패하고 나중에 다시 한다.
- 되돌리려면: forward-only다. 앞으로 고친다 — 옛 코드를 새 schema에 다시 올리는 것은 검증하지 않았고 되돌림을
  약속하지 않는다.
