# ADR-125 — Feature 대표 원천은 "가장 먼저 붙은 primary 연결"이고, 쓰기와 같은 transaction에서 유지되는 표에서 읽는다

- 상태: proposed — 배포 뒤 정합성 검사와 관리자 정렬 실측을 확인하면 accepted
- 날짜: 2026-11-27
- 결정자: 소유자(승인)
- 관계: ADR-128, ADR-133
- 설계 문서: [Feature 대표 원천 — 설계 문서](../architecture/feature-primary-source.md) — 세부 스펙·구현 기록의 정본.
  이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다.

## 맥락

Feature에는 primary 원천 연결이 여럿일 수 있다(병합으로 보존한 원천). 관리자 목록의 provider 정렬·필터, 공개 주변
검색의 provider 필터, dedup 검토 목록이 그중 하나를 "대표 원천"으로 골라 쓴다. 종전 규칙은 "가장 최근에 관측된
primary"였고, 읽을 때마다 원천 계보 표들을 따라가 다시 골랐다.

- 느렸다 — prod 실측에서 provider 정렬이 수 초, 드문 dataset 필터에 이름 정렬을 걸면 수십 초였다.
- 규칙이 흔들렸다 — primary가 둘 이상인 Feature는 가장 자주 적재되는 원천이 대표가 되고, 다른 dataset이 적재되면
  그쪽으로 바뀐다. 이 규칙을 쓰기 시점에 유지하려면 모든 head 관측 갱신(가장 뜨거운 쓰기 경로)에 trigger를 걸어야 한다.

성능 문서의 종전 검토 기록은 대표 원천을 유지하는 열을 새로 만들지 않는다고 적었다. 이 결정은 그 기록을 부분 대체한다 —
유지 권고를 채택하되 열이 아니라 표로 둔다.

## 결정

- **대표 원천은 primary 연결 중 "가장 먼저 붙은 것"이다.** 철회되지 않았고 dataset이 활성인 연결을 먼저 보고, 그 안에서
  가장 먼저 붙은 것을 고른다. 관측 시각·record는 보지 않는다 — 규칙이 기대는 값이 연결 자체와 불변 식별, 드물게 바뀌는
  철회·활성 여부뿐이라 적재가 돌아도 대표가 바뀌지 않는다. 규칙의 정의는 DB view 하나다.
- **대표 원천은 DB trigger가 쓰기와 같은 transaction에서 유지하는 파생 표에 둔다.** 원천 연결을 쓰는 경로가 Python
  repo·SQL procedure·FK cascade·migration에 흩어져 있어, 경로마다 고치지 않고 trigger 한 정의로 모든 경로를 덮는다.
  Feature 표의 열이 아니라 Feature당 한 행인 별도 표다.
- **읽는 쪽은 그 표만 본다.** 규칙을 다시 계산하는 읽기 경로를 두지 않고, 표와 규칙의 일치는 정합성 검사가 전수
  대조한다.

## 검토한 대안과 트레이드오프

- **관측 시각 규칙 유지** — head 갱신마다 trigger가 필요하고 대표가 적재 주기에 따라 계속 바뀐다. 기각.
- **쓰기 경로마다 애플리케이션이 갱신** — 정본이 경로 수만큼 생기고, 새 경로가 빠뜨리면 조용히 어긋난다. 기각.
- **Feature 표의 열** — 원천 연결 변경이 Feature row revision(ETag 조건부 수정의 기준)을 올려 관리자 편집이 충돌로
  거부되고 PinVi 조정이 흔들린다. 연결 쓰기마다 Feature 행 잠금도 새로 잡는다. 기각.
- **materialized view + 주기 refresh** — stale 창이 생기고 refresh job이 하나 는다. 기각.
- 감수한 것 — primary가 둘 이상인 Feature 대부분의 대표가 바뀐다. 병합은 연결의 생성 시각을 그대로 옮기므로 loser의
  연결이 더 오래됐으면 병합 직후 master의 대표가 loser 쪽 원천이 된다(의도). 새 primary 연결 쓰기에 trigger 비용이
  붙고, 여러 Feature의 primary 연결을 반대 순서로 바꾸는 두 transaction 사이에 교착이 생길 수 있다(DB가 한쪽을
  끝내므로 틀린 값은 남지 않는다).

## 결과

- 좋아지는 것: 대표 원천이 적재 주기와 무관하게 안정된다. provider 정렬·dataset 필터가 색인 조회가 되어, prod 규모
  합성 자료에서 수 초~수십 초이던 질의가 수 ms가 됐다.
- 감수하는 것: 대표 원천은 base field를 쓰는 유일한 원천이기도 하다(ADR-133) — 규칙이 바뀌면 목록 순서만이 아니라
  Feature 값이 바뀐다.
- 되돌리려면: forward-only다. 표·trigger를 걷는 것은 forward revision이다.
