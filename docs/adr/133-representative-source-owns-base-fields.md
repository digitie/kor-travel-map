# ADR-133 — 다중 원천 Feature의 base field는 대표 원천만 쓰고, 다른 원천의 관측은 원천별로 보존해 대표가 바뀌면 다시 투영한다

- 상태: proposed (2026-11-29, 구현 PR과 함께 — alembic `462_representative_base_writes`). 배포 뒤 아래 "확인"의 질의가
  0건이면 accepted.
- 결정자: Claude(설계·구현), 리뷰에서 확인된 적재 결함(원천 간 마지막 쓰기 승리) 수정 지시.
- 관계: ADR-125(대표 원천 = 가장 먼저 붙은 primary)를 **base 쓰기 권한**으로 넓히고 규칙에 철회(461, #1575)를 더한다.
  ADR-126(방문 안내는 원천 소유, 460)의 "한 place에 한 원천"을 원천↔원천까지 완성한다. ADR-131(위키백과 보조 안내 #1587)·
  ADR-130(관광사진 #1584) — Feature 밖 보조 정보 — 와 같은 "대표 안내 + 보조 목록" 모양을 provider 원천에도 쓴다.

## 배경

- `feature.apply_provider_feature_field_patch`는 base ledger(`feature_base_field_values`)를 field_path마다 갱신하면서 그
  원천이 대표인지 보지 않았다. 한 Feature에 primary 원천이 둘 이상이고 둘 다 그 Feature로 관측을 보내면 이름·좌표·주소·
  `place_kind`·`facility_info`(그 안의 `visitor_info`)·`urls`가 적재 순서에 따라 뒤집힌다(원천 간 마지막 쓰기 승리). 460은
  override↔원천의 `visitor_info` 소유만 정했다.
- prod 읽기 전용 실측(2026-11-29, n150 `kor_travel_map`):
  - primary가 둘 이상인 Feature 817건(대표 dataset: 박물관 표준데이터 341, 국가유산 283, 표준데이터 관광지 141, MOIS 51,
    해수욕장 1). 비대표 primary 연결 819개.
  - **비대표 원천의 claim이 그 Feature를 가리키는 것은 1개**(해수욕장 대표 Feature에 TourAPI 관광지 claim). 이 1건은 base
    전부가 비대표 TourAPI 값이다(이름·주소·urls·phones·category·marker…, 11-29 적재가 덮음) — 결함이 실제로 일어난 모양.
  - 나머지 818개 중 728개는 claim이 **병합 loser**(retired·suppressed)를 가리킨다. claim은 INSERT 전용이라 병합
    (`merge_repo._MOVE_LINKS_SQL`)이 연결만 master로 옮기고 claim은 loser에 남는다. 그 원천을 다시 적재하면 loser에 연결이
    다시 생기고 base·관측이 loser에만 쌓인다 — **master는 그 원천의 갱신(방문 안내 포함)을 받지 못한다.** 90개는 claim
    Feature에 그 원천 연결이 없다(병합 뒤 그 원천이 다시 적재되지 않음).
- 새 원천 PR(해수욕장 #1583, TourAPI 관광사진·고캠핑·두루누비 #1584~#1586, 위키백과 #1587, 표준데이터 #1588)이 들어오면
  한 장소에 붙는 원천이 늘어 두 모양이 모두 커진다.

## 결정

1. **base field는 대표 원천만 쓴다.** 대표는 `feature.feature_primary_sources.source_entity_key`(ADR-125)다. provider patch
   procedure가 source evidence·Feature 행 잠금·revision 확인 뒤 대표를 한 번 읽어(PK 조회) 다른 원천이면 base·effective를
   건드리지 않고 끝낸다(`o_applied_field_count = 0`, `row_revision` 그대로 — ETag 불변). source record·head·link·sync
   상태·철회 해제(#1575)는 종전대로 전진한다(procedure 밖의 적재 단계). 대표가 없는 Feature(primary 0)는 종전대로 쓴다.
   원천 하나인 Feature(전부의 99.8%)는 대표 = 그 원천이라 동작이 같다. 원천 관측이 아니라 Feature 수준에서 계산한
   결과(notice 재조정의 `notice.valid_end_time` — 모든 계보로 계산)는 대표 원천 명의로 쓴다
   (`feature_repo._base_writer_membership_for_feature`; 대표 dataset이 비활성이면 종전처럼 그 scope 원천).
2. **비대표 원천의 관측은 원천별로 보존한다** — 표 `feature.feature_secondary_source_fields(feature_id, source_entity_key)`:
   provider patch payload 그대로(`field_values`·`geometry_wkt`), field 단위 병합(base ledger와 같은 의미), record·hash·관측
   시각. FK는 연결(`source_links` PK)에 `ON DELETE CASCADE ON UPDATE CASCADE` — 연결이 끊기면 지워지고 병합이 연결을
   옮기면 따라간다. 쓰기는 DB procedure뿐(런타임 SELECT).
3. **방문 안내(ADR-126)는 대표 원천의 것이 Feature의 `visitor_info`(base)이고, 다른 원천의 것은 보조 목록이다.** 보조
   원천의 `visitor_info`는 2의 표 `field_values -> 'place.facility_info' -> 'visitor_info'`로 잃지 않는다. 원천마다 기관·
   출처·라이선스가 다른 원문이라 한 문서로 합치지 않는다(ADR-126 "원문 그대로", ADR-131 "두 글을 한 문단으로 합치지
   않는다"와 같다). **공개 노출은 이 PR 범위 밖**이다 — `visitor_info_supplements` 계약은 ADR-131(#1587)이 위키백과용으로
   정의 중이라 그것이 머지된 뒤 provider 원천 항목(`source` = provider dataset, `attribution`은 그 `visitor_info`의 값 그대로,
   공공누리 이미지는 `ContentLicense` 그대로)을 같은 목록에 더한다(후속 `T-SECONDARY-VISITOR-INFO`). 관광사진(#1584)처럼
   이미지를 대표 안내 뒤에 잇는 규칙도 같은 후속에서 정한다.
4. **대표 규칙에 철회를 더한다(ADR-125 결정 1 개정).** 대표 = **철회되지 않은**(`source_entities.withdrawn_at IS NULL`)
   primary를 먼저, 그 안에서 가장 먼저 붙은 것(`created_at`, `source_entity_key COLLATE "C"`). 모두 철회됐으면 종전 규칙.
   근거: 461의 병합 master 보호는 "철회되지 않은 다른 primary"가 있으면 master를 남긴다 — 그때 base가 철회된(폐업·
   tombstone) 원천의 이름·좌표로 굳으면 틀린 값이다. 철회 유무가 바뀌면 `source_entities` 행 trigger(`AFTER UPDATE OF
   withdrawn_at`, `WHEN` 유무 변화 — 보통 적재의 entity upsert는 C 수준 `WHEN`에서 걸러진다)가 그 원천의 primary Feature를
   다시 계산한다. 관측 시각은 여전히 보지 않는다(ADR-125의 안정성 — 철회는 드문 사건이다). dataset 비활성화는 규칙에 넣지
   않는다(아래 남은 것).
5. **대표가 바뀌면 다시 투영한다.** `feature_primary_sources`의 대표가 값→다른 값으로 바뀐 행에서 행 trigger가 그
   Feature를 대기열 `feature.feature_base_reprojection_queue`에 넣고, protocol gate P를 쥔 writer(적재 `load_bundles`·
   재관측·은퇴 둘·병합)가 같은 transaction 끝에서 `feature.drain_feature_base_reprojection`(P 먼저 → 대기 행
   `FOR UPDATE SKIP LOCKED` → 하나씩 `reproject_feature_base_from_representative`)으로 비운다. trigger에서 바로 하지 않는
   것은 provider patch가 P를 **맨 먼저** 잡아야 하기 때문이다(ADR-115·117, 대표를 바꾸는 쓰기는 이미 행 잠금 뒤 —
   `tests/lint/test_feature_write_lock_order.py`가 잡는다). 관리자 SQL procedure처럼 P를 쥐지 않는 경로가 쌓은 것은 다음
   P writer(보통 다음 적재)가 함께 비운다. 새 대표의 관측은
   ① 그 Feature의 보조 관측(2), 없고 base에 다른 원천 값이 있으면 ② 그 원천이 base를 쓴 다른 같은 kind Feature(base 행이
   가장 많은 것 — 병합 뒤 claim이 남은 loser)에서 읽는다. 그 관측의 record가 지금 head이고 dataset이 활성일 때만 같은
   procedure(대표 경로)로 쓴다 — 아니면 대기 행만 지우고 새 대표의 다음 관측이 쓴다(writer를 오류로 죽이지 않는다).
   대표 경로의 쓰기는 먼저 **밀려나는 원천**(base를 가진 다른 연결 원천)의 base 값을 보조 관측으로 옮기고(이미 있으면
   보조 관측이 더 새 것이라 이긴다), 이번에 쓰는 field를 대표 자신의 보조 관측에서 걷는다(대표가 되기 전 값이 나중
   재투영에서 더 새 base를 덮지 않게). 철회가 풀리면 같은 경로로 되돌아간다.
6. **적재는 claim Feature에 쓴 관측을 그 원천이 primary로 붙은 다른 Feature에도 보낸다(fan-out).** 병합된 원천의 관측이
   master에 닿게 한다 — master에서 대표면 base, 아니면 보조 관측(받는 쪽 판정은 1의 procedure가 한다). 같은 kind만.
   추가 비용은 바뀐 행(`became_current`)마다 `source_links(source_entity_key)` 색인 조회 한 번. claim을 master로 옮기는
   방안은 아래 대안.
7. **배포 정리(462).** ① primary가 둘 이상인 Feature의 비대표 원천에 대해 2의 표를 base ledger에서 채운다(그 원천의 base
   행이 가장 많은 같은 kind Feature — 대개 loser). ② 철회 원천이 대표였던 Feature의 대표를 4의 규칙으로 다시 계산한다.
   ③ base에 대표가 아닌 원천 값이 섞인 Feature(prod 1건)를 5로 다시 투영한다. trigger는 정리 뒤에 만든다.

## 대안

- **field마다 원천 우선순위(예: 이름은 A, 좌표는 B)**: 정책 표·materializer 전체가 필요하고(411~433 scalar policy 경로가
  그 모양이었고 ADR-117이 퇴역시켰다) "왜 이 값인가"를 설명하기 어렵다. 단일 대표가 단순하고 ADR-125와 정본이 같다. 기각.
- **비대표 관측을 버림(가장 단순)**: 보조 원천의 방문 안내·대표 교체 때의 값을 잃는다. 기각.
- **보조 관측을 `facility_info` 안 키로**: provider patch가 열을 통째 바꾸므로 원천마다 지워지고, 460 루틴에 또 예외가
  는다(ADR-131이 같은 이유로 버렸다). 기각.
- **대표 교체 시 trigger에서 바로(또는 deferred constraint trigger로 commit 직전) 재투영**: 대표를 바꾸는 쓰기는 이미
  Feature 도메인 행 잠금을 쥔 뒤라, P를 쥐지 않은 transaction이면 그 뒤에 P를 새로 잡는다 — P를 쥔 대량 writer와 교착할
  수 있는 순서다(전역 잠금 순서 위반). 즉시 trigger는 병합 도중 master `row_revision`도 움직인다. 대기열 + P writer가
  비우는 쪽이 순서를 지킨다. 기각.
- **병합 때 loser claim을 master로 다시 묶기**: claim은 INSERT 전용(ADR-098 식별 불변)이고 loser의 lifecycle 전이·은퇴
  판정이 claim에 기대 있다. fan-out은 식별을 바꾸지 않고 같은 효과(master가 관측을 받음)를 낸다. 후속 검토 거리로 남긴다.

## 결과

- 긍정: 병합 master의 이름·좌표·`place_kind`·urls·방문 안내가 적재 순서와 무관해진다(대표 하나가 정본). 보조 원천의
  관측이 원천별로 남아 대표 교체·보조 노출에 쓸 수 있다. 병합된 원천의 갱신이 master에 닿는다. 원천 하나인 Feature는
  같은 동작이고 추가 비용은 PK 조회 한 번(procedure)과 바뀐 행마다 색인 조회 한 번(fan-out).
- 부정: 대표 교체 직후 새 대표의 관측이 head와 다르면(②의 donor가 옛 record) base는 새 대표의 다음 관측까지 옛 값이다.
  대표가 비활성 dataset이면(규칙에 없음) 그 원천은 증거 잠금에서 쓰지 못하고 다른 원천은 보조 관측만 남아 base가 굳는다
  — dataset 비활성화는 운영자가 퇴역할 때만 하고 그때 Feature도 은퇴하므로 지금은 다루지 않는다.
  병합된 원천은 loser에도 계속 연결·관측이 쌓인다(기존 동작, 이 결정이 바꾸지 않음).
- 확인(배포 뒤, 읽기 전용):
  ```sql
  -- base에 대표가 아닌 연결 원천 값이 남은 Feature (기대 0 — 대표 관측이 head와 다를 때만 일시적으로 남는다)
  SELECT count(DISTINCT b.feature_id)
    FROM feature.feature_base_field_values b
    JOIN feature.feature_primary_sources ps USING (feature_id)
    JOIN provider_sync.source_links l
      ON l.feature_id = b.feature_id AND l.source_entity_key = b.source_entity_key
   WHERE b.source_entity_key <> ps.source_entity_key;
  -- 보조 관측 수와 그중 방문 안내가 있는 것
  SELECT count(*), count(*) FILTER (WHERE field_values -> 'place.facility_info' ? 'visitor_info')
    FROM feature.feature_secondary_source_fields;
  ```
- 후속: `T-SECONDARY-VISITOR-INFO`(보조 방문 안내 공개 — #1587 머지 뒤), 정합성 검사에 위 첫 질의(F11) 편입 검토.
