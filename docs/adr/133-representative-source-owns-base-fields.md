# ADR-133 — 다중 원천 Feature의 base field는 대표 원천만 쓰고, 다른 원천의 관측은 원천별로 보존해 대표가 바뀌면 다시 투영한다

- 상태: proposed — 배포 뒤 확인 질의가 기대값이면 accepted
- 날짜: 2026-11-29
- 결정자: Claude(설계·구현)
- 관계: ADR-125, ADR-126
- 설계 문서: [대표 원천 base field 쓰기 — 설계 문서](../architecture/representative-source-base-fields.md) — 세부 스펙·
  구현 기록의 정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다. 기존 설계 문서:
  [대표 원천 base 추적 runbook](../runbooks/representative-source-base.md)

## 맥락

provider 적재가 Feature의 base 값을 field마다 갱신할 때 그 원천이 대표인지 보지 않았다. 한 Feature에 primary 원천이
둘 이상이고 둘 다 관측을 보내면 이름·좌표·주소·분류·방문 안내·URL이 적재 순서에 따라 뒤집힌다(원천 간 마지막 쓰기
승리). 앞선 결정은 운영자 override와 원천 사이의 방문 안내 소유만 정했다.

prod 읽기 전용 실측에서 primary가 둘 이상인 Feature는 수백 건이었다. 한 건은 base 전부가 비대표 원천 값으로 덮여
있었다 — 결함이 실제로 일어난 모양이다. 대부분은 다른 모양이었다: 병합이 연결만 master로 옮기고 원천의 claim은
loser에 남아, 그 원천을 다시 적재하면 관측이 loser에만 쌓이고 master는 그 원천의 갱신을 받지 못한다. 새 원천이
붙을수록 두 모양이 모두 커진다.

## 결정

- **base field는 대표 원천만 쓴다.** 대표는 철회되지 않았고 dataset이 활성인 primary 중 가장 먼저 붙은 것이다(ADR-125).
  판정은 DB의 provider patch procedure 안에서 한다 — 대표가 아닌 원천의 관측은 base·effective 값과 row revision을
  건드리지 않는다. 원천이 하나인 Feature는 동작이 같다.
- **다른 원천의 관측은 원천별로 보존하고, 대표가 바뀌면 그 관측으로 base를 다시 투영한다.** 방문 안내도 같다 — 대표
  원천의 것이 Feature의 방문 안내이고 다른 원천의 것은 보조 목록이며 한 문서로 합치지 않는다. 예외로 관광사진 갤러리
  이미지는 Feature 밖 파생 표에 두고 공개 읽기에서 대표 안내의 이미지 뒤에 잇는다
  ([tourapi-extra-services.md](../etl/tourapi-extra-services.md) 결정 8). 보조 원천의 안내를 공개로 내는 규칙은 후속에서
  정한다. 재투영은 trigger에서 바로 하지 않고 대기열에 넣어, protocol gate를 쥔 writer가 자기 transaction 끝에서 비운다.
- **적재는 관측을 그 원천이 primary로 붙은 다른 Feature에도 보낸다.** 병합으로 연결이 옮겨진 원천의 갱신이 master에
  닿는다 — 받는 Feature에서 대표면 base가 되고 아니면 보조 관측으로 남는다.
- **원천의 철회는 원천 entity에 영속하고, 모든 provider 철회 경로가 그것을 기록한다.** 병합된 Feature는 철회되지 않은,
  활성 dataset의 다른 primary가 남아 있는 동안만 남긴다. 철회는 그보다 늦은 관측만 푼다(종전 ADR-128의 2026-11-29 개정 2 —
  [hiking-course-etl.md](../etl/hiking-course-etl.md)).

## 검토한 대안과 트레이드오프

- **field마다 원천 우선순위(이름은 A, 좌표는 B)** — 정책 표와 materializer 전체가 필요하고(ADR-117이 퇴역시킨 scalar
  policy 경로가 그 모양이었다) "왜 이 값인가"를 설명하기 어렵다. 단일 대표가 단순하고 ADR-125와 정본이 같다. 기각.
- **비대표 관측을 버리기(가장 단순)** — 보조 원천의 방문 안내와 대표 교체 때 쓸 값을 잃는다. 기각.
- **보조 관측을 place 상세 속성(jsonb) 안의 키로** — provider patch가 그 열을 통째로 바꾸므로 원천마다 지워지고 원천
  소유 규칙에 예외가 는다. 기각.
- **대표 교체 때 trigger에서 바로(또는 commit 직전에) 재투영** — 대표를 바꾸는 쓰기는 이미 Feature 행 잠금을 쥔 뒤라
  그 뒤에 gate를 새로 잡게 된다. gate를 쥔 대량 writer와 교착할 수 있는 순서다(전역 잠금 순서 위반). 기각.
- **병합 때 loser의 claim을 master로 다시 묶기** — claim은 쓰고 나면 고치지 않는 기록이고(ADR-098 식별 불변) loser의
  lifecycle 전이·은퇴 판정이 claim에 기대 있다. 관측을 여러 Feature에 보내는 쪽이 식별을 바꾸지 않고 같은 효과를 낸다.
  후속 검토 거리로 남겼다.

## 결과

- 좋아지는 것: 병합 master의 이름·좌표·분류·URL·방문 안내가 적재 순서와 무관해진다(대표 하나가 정본). 보조 원천의
  관측이 원천별로 남아 대표 교체와 보조 노출에 쓸 수 있다. 병합된 원천의 갱신이 master에 닿는다.
- 감수하는 것: 공개 스키마는 그대로지만 **응답 값은 바뀐다** — 다중 원천 Feature의 값과 ETag가 "마지막에 쓴 원천"
  대신 대표 원천의 값이 된다(소비자는 재vendor가 필요 없다). 대표 교체 직후 새 대표의 쓸 수 있는 관측이 없으면
  base는 새 대표의 다음 관측까지 옛 값이다. 살아 있는 primary가 하나도 없고 대표의 dataset이 비활성이면 base가 굳는다.
- 되돌리려면: forward-only다. 배포는 운영 migration one-shot과 full writer drain이 선행 조건이다.
