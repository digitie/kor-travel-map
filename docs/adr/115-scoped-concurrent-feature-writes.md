# ADR-115 — 데이터셋·지역 쓰기 범위와 Feature 병합 충돌을 분리한다

- 상태: accepted — ADR-117이 부분 대체
- 날짜: 2026-10-23
- 결정자: 사용자(설계 요청), Codex(설계)
- 관계: ADR-074, ADR-091, ADR-097, ADR-098, ADR-099, ADR-108, ADR-109, ADR-111, ADR-114, ADR-117
- 설계 문서: [데이터셋·지역 쓰기 범위와 Feature 병합 충돌 분리 — 설계 문서](../architecture/scoped-concurrent-feature-writes.md) —
  세부 스펙·구현 기록의 정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다.

## 맥락

Feature 의미 쓰기는 전역 잠금 아래에서 직렬화된다(ADR-111). 서로 다른 dataset의 적재도 쓰기 구간에서는 한 줄로 선다.
그 줄을 dataset·지역 범위로 나누려는 설계다. 범위는 PostgreSQL에 유지되는 Feature이고, Valkey에 두는 weather·transport
상태(ADR-114)는 다루지 않는다.

전역 잠금 이름에 dataset을 붙이는 것만으로는 안전하지 않다. 서로 다른 dataset의 source가 같은 Feature에 연결되면
필드·상태·큐레이션·seal의 읽기/쓰기 집합이 겹친다. 지역도 좌표 이동, 경계 geometry, 수동 병합 때문에 독립성의 증거가
아니다. 결정 당시 base 값은 원천별 후보를 모두 담지 않아, 같은 필드에 두 dataset이 쓰면 결과가 실행 순서에 좌우될 수
있었다 — 전역 직렬화는 동시에 깨지는 것을 막을 뿐 원천 사이의 우선순위를 정하지 않는다.

## 결정

- **쓰기 범위를 나누는 일과 같은 Feature에 닿는 충돌을 다루는 일을 분리한다.** dataset이나 지역으로 잠금을 나눈다고
  쓰기가 독립이 되지 않는다. 같은 Feature를 쓰는 충돌은 범위가 달라도 직렬화한다. 잠금은 결정적 winner 규약을 먼저 세운
  뒤에 나누고, 원천 소실(retire)과 명시 병합에서도 정확성 불변식을 지킨다. 이 불변식과 규약은 문제 정의로 남아 있다.
  범위·지역 잠금과 정책 전환, protocol gate의 공유 진입으로 독립 쓰기를 겹치려던 경로는 ADR-117이 퇴역시켰다.
- **Feature 도메인을 쓰는 대량·확정 writer는 행 잠금보다 먼저 protocol gate(P)를 배타로 잡는다.** P는 전역 잠금 순서의
  맨 앞이고(ADR-111) 공유 모드가 없다(ADR-117) — 대량 writer끼리는 P에서 직렬화된다. 상태·lifecycle·필드 override·
  생성·승인 같은 단건·관리 명령은 P를 잡지 않고 행 잠금과 ADR-111의 gate로 직렬화한다. provider 증거나 적재가 쥐는
  의미 쓰기 fence를 잡는 관리 writer는 P를 잡는다 — P 없이 적재·병합과 겹치면 잠금 순서가 순환한다.
- **provider tracking 쓰기는 확정과 장부로 가른다.** 확정(seal·root 완결·권위 finish)은 P를 배타로 잡은 뒤 pipeline
  lineage(L)를 잡고, 장부(ensure·시도 기록·실패/취소 종결)는 L만 잡는다. L 뒤에 P를 새로 잡지 않는다. 확정이 P를 쥔
  동안에도 장부 쓰기는 P에서 기다리지 않고 L에서만 직렬화된다.
- **API 응답이 여러 SELECT로 이루어지면 한 DB image를 본다.** 관련 조회를 한 SQL로 합치거나, 첫 SELECT 전에 연 read-only
  REPEATABLE READ transaction이 응답 전체를 감싼다. 이미 시작된 READ COMMITTED transaction 중간에서 isolation만 올리지
  않는다. 별도 HTTP 페이지 사이의 같은 snapshot은 약속하지 않는다.

## 검토한 대안과 트레이드오프

- **전역 잠금 이름에 dataset이나 지역을 붙여 나눈다** — 같은 Feature에 여러 dataset의 source가 붙고 지역은 독립성의
  증거가 아니라서, 범위가 달라도 읽기/쓰기 집합이 겹친다. 기각.
- **Feature마다 advisory lock을 둔다** — 공용 lock table을 고갈시킨 방식이다(ADR-111). 잠금 수가 Feature 수에 비례하면
  안 된다. 기각.
- **고정 hash stripe로 나눈다** — 전국 작업이 모두 같은 stripe를 잡게 되어 진짜 동시 쓰기의 해법이 아니다. 기각.
- **전체 세대 staging과 공개 release pointer** — reader·retire·seal을 모두 바꾸는 일이라 넣지 않았다(별도 ADR이
  필요하다). snapshot 하나를 한 transaction으로 공개하는 기존 의미를 유지한다.
- **provider 증거를 먼저 잡는 관리 writer도 P 없이 돌린다** — 여러 bundle을 차례로 쓰는 적재, Feature 뒤에 link를 잡는
  병합과 순환한다는 것이 리뷰에서 드러났다. P를 유지했고, 적재가 도는 동안 그 writer가 기다리는 문제는 남는다.
- 감수한 것 — 겹치는 Feature의 직렬화는 본질적이라 전역 잠금을 나눠도 사라지지 않는다. 범위를 나누는 일은 잠금 이름만
  바꾸는 작은 패치가 아니라 후보·정책·closure·fencing을 모두 구현하는 일이다.

## 결과

- 좋아지는 것: 어느 writer가 P와 L을 어떤 순서로 잡는지가 한 분류로 고정된다. lint가 모든 루틴과 Python 호출에서 그
  순서를 세고, DB가 공유 P와 순서를 어긴 tracking 진입을 거부한다. 단건·관리 명령은 대량 적재가 쥔 P 뒤에서 기다리지
  않는다 — 같은 Feature를 쥔 경우에만 그 행에서 기다린다.
- 감수하는 것: 서로 다른 dataset의 대량 쓰기는 겹치지 않고 P에서 직렬화된다. 동시 쓰기를 다시 추진하려면 실제 경합을
  먼저 측정해 효익을 보인 뒤 새 ADR로 시작한다(ADR-117).
- 되돌리려면: forward-only다. schema를 내리거나 gate를 모르는 옛 binary로 돌아가지 않고 앞으로 고친다.
