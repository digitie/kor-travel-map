# ADR-115 — 데이터셋·지역 쓰기 범위와 Feature 병합 충돌을 분리한다

- 상태: accepted — ADR-117이 부분 대체
- 날짜: 2026-10-23
- 결정자: 사용자(설계 요청), Codex(설계)
- 관계: ADR-074, ADR-097, ADR-098, ADR-109, ADR-111, ADR-114, ADR-117
- 설계 문서: [데이터셋·지역 쓰기 범위와 Feature 병합 충돌 분리 — 설계 문서](../architecture/scoped-concurrent-feature-writes.md) —
  세부 스펙·구현 기록의 정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다.

## 맥락

Feature 의미 쓰기는 전역 잠금 아래에서 직렬화된다(ADR-111). 서로 다른 dataset의 적재도 쓰기 구간에서는 한 줄로 선다.
그 줄을 dataset·지역 범위로 나누려는 설계였다. 범위는 PostgreSQL에 유지되는 Feature이고, Valkey에 두는 weather·transport
상태(ADR-114)는 다루지 않는다. 범위·지역 잠금과 정책 전환, protocol gate의 공유 진입으로 독립 쓰기를 겹치려던 경로는
ADR-117이 퇴역시켰다. 지금의 쓰기 잠금 모델(전역 gate·잠금 순서, protocol gate와 pipeline lineage 잠금의 writer별
분류)은 ADR-111과 ADR-117이 정한다. 이 ADR에 남는 것은 범위를 어떻게 나누든 지켜야 하는 정확성 불변식이다.

전역 잠금 이름에 dataset을 붙이는 것만으로는 안전하지 않다. 서로 다른 dataset의 source가 같은 Feature에 연결되면
필드·상태·큐레이션·seal의 읽기/쓰기 집합이 겹친다. 지역도 좌표 이동, 경계 geometry, 수동 병합 때문에 독립성의 증거가
아니다. 결정 당시 base 값은 원천별 후보를 모두 담지 않아, 같은 필드에 두 dataset이 쓰면 결과가 실행 순서에 좌우될 수
있었다 — 전역 직렬화는 동시에 깨지는 것을 막을 뿐 원천 사이의 우선순위를 정하지 않는다. READ COMMITTED에서는 같은
transaction 안에서도 SELECT마다 snapshot이 달라져, 여러 조회로 만드는 응답은 서로 다른 commit을 섞어 볼 수 있다.

## 결정

- **같은 Feature에 닿는 충돌의 승자는 결정적 규약으로 정한다 — 커밋 순서가 아니다.** 필드 후보의 순서는 명시된 필드별
  provider 순위, 그 provider가 보장하는 관측 최신성, 안정된 자연키 순이다. 서로 다른 provider의 시계, DB-local ID, commit
  도착 순서로 승자를 가르지 않는다.
- **지역 snapshot에 없다는 것은 전역 소실이 아니다.** 한 지역의 완전 snapshot에서 빠지면 그 지역 coverage만 absent로 둘 수
  있다. 전역 소실은 dataset 전체의 완전 snapshot, provider의 전역 tombstone, 또는 그 identity에 대한 권위 있는 조회의 명시적
  소실 답이 있을 때만 확정한다.
- **이름·좌표가 같다는 것만으로 다른 dataset의 Feature를 자동 병합하지 않는다.** 병합은 기존에 승인된 dedup 경로와 ADR-097의
  paired reconciliation으로만 한다.
- **API 응답이 여러 SELECT로 이루어지면 한 DB image를 본다.** 관련 조회를 한 SQL로 합치거나, 첫 SELECT 전에 연 read-only
  REPEATABLE READ transaction이 응답 전체를 감싼다. 이미 시작된 READ COMMITTED transaction 중간에서 isolation만 올리지
  않는다. 예외는 행 잠금 guard가 있는 재조정 snapshot 조회 하나다 — 기존 권한 범위의 READ WRITE REPEATABLE READ로 읽고,
  정상 경쟁 갱신으로 직렬화가 실패하면 재시도 가능한 503을 돌려준다. 이 규약을 구현·검증하기 전의 경로는 단일 image를
  보장한다고 주장하지 않는다. 별도 HTTP 페이지 사이의 같은 snapshot은 약속하지 않는다.

## 검토한 대안과 트레이드오프

- **전역 잠금 이름에 dataset이나 지역을 붙여 나눈다** — 같은 Feature에 여러 dataset의 source가 붙고 지역은 독립성의
  증거가 아니라서, 범위가 달라도 읽기/쓰기 집합이 겹친다. 기각.
- **Feature마다 advisory lock을 둔다** — 공용 lock table을 고갈시킨 방식이다(ADR-111). 잠금 수가 Feature 수에 비례하면
  안 된다. 기각.
- **고정 hash stripe로 나눈다** — 전국 작업이 모두 같은 stripe를 잡게 되어 진짜 동시 쓰기의 해법이 아니다. 기각.
- **전체 세대 staging과 공개 release pointer** — reader·retire·seal을 모두 바꾸는 일이라 넣지 않았다(별도 ADR이
  필요하다). snapshot 하나를 한 transaction으로 공개하는 기존 의미를 유지한다.
- 감수한 것 — 겹치는 Feature의 직렬화는 본질적이라 전역 잠금을 나눠도 사라지지 않는다. 범위를 나누는 일은 잠금 이름만
  바꾸는 작은 패치가 아니라 후보·정책·closure·fencing을 모두 구현하는 일이다.

## 결과

- 좋아지는 것: 쓰기를 어떤 범위로 나누든 승자·소실·병합의 판정이 실행 순서와 수집 범위에 좌우되지 않는다. 여러 조회로
  만드는 응답이 한 시점의 상태를 보인다.
- 감수하는 것: 서로 다른 dataset의 대량 쓰기는 겹치지 않고 직렬화된다. 동시 쓰기를 다시 추진하려면 실제 경합을 먼저
  측정해 효익을 보인 뒤 새 ADR로 시작한다(ADR-117).
- 되돌리려면: forward-only다. schema를 내리거나 gate를 모르는 옛 binary로 돌아가지 않고 앞으로 고친다.
