# 대표 원천 base field 쓰기 — 설계 문서

> 이 문서는 **ADR-133**의 세부 설계다. 결정과 상태는 [ADR-133](../adr/133-representative-source-owns-base-fields.md)이 정본이고, 아래의 번호 붙은 결정(`결정 N`·`§N`)도 ADR-133과 같은 효력을 가진다. 근거·대안의 전문과 세부 스펙·구현 기록은 이 문서가 정본이다.
> 아래 본문은 ADR에 있던 원문을 그대로 옮긴 것이며(2026-12-01), `결정 N`·`§N` 번호와 절 제목은 ADR 시절 그대로다 — 코드·문서의 `ADR-133 결정 N`·`ADR-133 §N` 인용은 이 문서의 같은 번호를 가리킨다.
> 본문의 상태 줄은 옮긴 날 기준 기록이다.
> 원 제목: 다중 원천 Feature의 base field는 대표 원천만 쓰고, 다른 원천의 관측은 원천별로 보존해 대표가 바뀌면 다시 투영한다

- 상태: proposed (2026-11-29, 구현 PR과 함께 — alembic `462_representative_base_writes`; 2026-11-30 적대 리뷰 2인 반영).
  배포 뒤 아래 "확인"의 질의가 기대값(첫 질의는 #1583 적재 전 1, 뒤 0)이면 accepted.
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
   원천 하나인 Feature(전부의 99.8%)는 대표 = 그 원천이라 동작이 같다. 대표 판정 **앞에서** registry 검증(쓰기 루프와 같은
   조건·같은 오류 `ck_feature_provider_field_path`)을 먼저 한다 — 비대표 원천의 잘못된 payload가 보조 관측에 조용히
   쌓였다가 대표 교체 때 터지지 않게(리뷰 M1). 원천 관측이 아니라 Feature 수준에서 계산한
   결과(notice 재조정의 `notice.valid_end_time` — 모든 계보로 계산)는 대표 원천 명의로 쓴다
   (`feature_repo._base_writer_membership_for_feature`; 대표 dataset이 비활성이거나 head가 없으면 그 scope 원천). 그 명의가
   대표가 아니라 보조 관측으로 가면(살아 있는 primary가 없을 때뿐 — 4) 오류로 끝내지 않고 WARNING과
   `NoticeReconcileResult.end_time_unapplied`로 보고한다 — scope 하나의 그런 Feature가 그 scope의 모든 notice 적재를 매번
   되돌리지 않게(리뷰 M2).
2. **비대표 원천의 관측은 원천별로 보존한다** — 표 `feature.feature_secondary_source_fields(feature_id, source_entity_key)`:
   provider patch payload 그대로(`field_values`·`geometry_wkt`), field 단위 병합(base ledger와 같은 의미), record·hash·관측
   시각. FK는 연결(`source_links` PK)에 `ON DELETE CASCADE ON UPDATE CASCADE` — 연결이 끊기면 지워지고 병합이 연결을
   옮기면 따라간다. 쓰기는 DB procedure뿐(런타임 SELECT).
3. **방문 안내(ADR-126)는 대표 원천의 것이 Feature의 `visitor_info`(base)이고, 다른 원천의 것은 보조 목록이다.** 보조
   원천의 `visitor_info`는 2의 표 `field_values -> 'place.facility_info' -> 'visitor_info'`로 잃지 않는다. 원천마다 기관·
   출처·라이선스가 다른 원문이라 한 문서로 합치지 않는다(ADR-126 "원문 그대로", ADR-131 "두 글을 한 문단으로 합치지
   않는다"와 같다). **공개 노출(2026-12-04 `T-SECONDARY-VISITOR-INFO`)**: 공개 상세(`GET /v1/features/{id}`)의
   `visitor_info_supplements`에 `source="provider"` 항목(`ProviderVisitorSupplement` — 그 원천의 `visitor_info` 원문 그대로,
   출처는 그 안의 `source`·`attribution`, 이미지는 공공누리 `ContentLicense` 그대로)으로 싣는다. 읽기는
   `infra.secondary_visitor_repo` 질의 하나 — 그 원천이 **지금도** primary로 붙어 있고, entity가 철회되지 않았고, dataset이
   활성이며, 대표 원천도 대표와 같은 dataset도 아닐 때만(같은 dataset의 중복 행은 거의 같은 소개라 겹친다). 대표 안내와 같은 공개 투영(유형 미확인 이미지 감춤)을 거치고 빈 안내는 뺀다. 순서는
   위키백과 항목 먼저, 그 뒤 provider 항목(`dataset_key`, `source_entity_key` 순), 합쳐서 10개에서 자른다. 보조 관측 행의
   (원천 키, `updated_at`)을 ETag digest에 섞는다(행이 없으면 ETag 종전 그대로). 보조 원천의 이미지를 대표 안내 뒤에
   잇지는 않는다 — 원천마다 출처가 달라 항목 안에 둔다(관광사진 갤러리만 예외, 결정 2 위 ADR 본문). 공개 스키마는 그대로이고
   (판별 union 멤버는 ADR-131 때 이미 정의), 설명 문자열만 바뀌었다(user·admin OpenAPI 재고정).
4. **대표 규칙에 "살아 있음"을 더한다(ADR-125 결정 1 개정).** 대표 = **철회되지 않았고 dataset이 활성인**
   (`source_entities.withdrawn_at IS NULL AND provider_datasets.is_active`) primary를 먼저, 그 안에서 가장 먼저 붙은 것
   (`created_at`, `source_entity_key COLLATE "C"`) — 정렬 키 `(withdrawn_at IS NOT NULL OR NOT is_active)`. 모두 살아 있지
   않으면 종전 규칙. 근거: 461의 병합 master 보호는 "철회되지 않은 **활성 dataset의** 다른 primary"가 있으면 master를
   남긴다 — 그때 base가 철회된(폐업·tombstone) 원천이나 비활성 dataset 원천(증거 잠금이 그 원천의 쓰기를 거부한다)의
   값으로 굳으면 틀린 값이다. 처음 구현은 철회만 넣고 dataset 비활성은 "남은 것"으로 두었으나 리뷰(M2)가 두 판정의
   불일치를 지적해 같은 판정으로 맞췄다. 철회 유무가 바뀌면 `source_entities` 행 trigger(`AFTER UPDATE OF withdrawn_at`,
   `WHEN` 유무 변화 — 보통 적재의 entity upsert는 C 수준 `WHEN`에서 걸러진다)가, dataset 활성이 바뀌면
   `provider_datasets` 행 trigger(`AFTER UPDATE OF is_active`)가 그 원천(dataset)이 primary로 붙은 **primary가 둘 이상인**
   Feature만 다시 계산한다(primary 하나면 규칙 결과가 같다 — 리뷰 L4/D5). 관측 시각은 여전히 보지 않는다(ADR-125의
   안정성 — 철회·dataset 비활성은 드문 사건이다).
5. **대표가 바뀌면 다시 투영한다.** `feature_primary_sources`의 대표가 값→다른 값으로 바뀐 행에서 행 trigger가 그
   Feature를 대기열 `feature.feature_base_reprojection_queue`에 넣고, protocol gate P를 쥔 writer(적재 `load_bundles`·
   재관측·은퇴 둘·병합)가 같은 transaction 끝에서 `feature.drain_feature_base_reprojection`(P 먼저 → 대기 행
   `FOR UPDATE SKIP LOCKED` → 하나씩 `reproject_feature_base_from_representative`)으로 비운다. trigger에서 바로 하지 않는
   것은 provider patch가 P를 **맨 먼저** 잡아야 하기 때문이다(ADR-115·117, 대표를 바꾸는 쓰기는 이미 행 잠금 뒤 —
   `tests/lint/test_feature_write_lock_order.py`가 잡는다). 관리자 SQL procedure처럼 P를 쥐지 않는 경로가 쌓은 것은 다음
   P writer(보통 다음 적재)가 함께 비운다. **항목마다 서브트랜잭션**(`BEGIN … EXCEPTION WHEN OTHERS`)이다 — 처음 구현은
   한 항목의 예외가 writer transaction 전체를 되돌려, 그 뒤 모든 적재·병합이 같은 항목에서 계속 실패하는 poison pill
   이었다(리뷰 M1/D2). 이제 실패한 항목은 그 변경만 되돌리고 대기 행에 `attempts`·`last_error`(SQLSTATE + 메시지)·
   `last_failed_at`을 남긴다. 연속 5회 실패하면 보류(dead-letter)되어 마지막 실패 뒤 하루가 지나야 다시 고른다(그 사이
   writer가 매번 같은 실패에 서브트랜잭션을 쓰지 않게). 취소(statement timeout)는 잡지 않는다. trigger는 이미 행이 있으면
   그대로 둔다(`DO NOTHING`) — drain이 잠근 행을 갱신하려 기다리면 trigger를 부른 쓰기가 쥔 Feature 행을 drain이 기다리는
   교착이 된다. 재투영은 P(재진입) 뒤 Feature 행을 `FOR UPDATE`로 잠근 다음 revision을 읽는다(읽은 revision이 patch
   전에 바뀌어 40001로 끝나지 않게). 새 대표의 관측은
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
7. **배포 정리(462).** 셋 모두 primary가 둘 이상인 Feature(prod 817)로 범위를 좁힌다. ① 그 비대표 원천에 대해 2의 표를
   base ledger에서 채운다(그 원천의 base 행이 가장 많은 같은 kind Feature — 대개 loser). ② 철회됐거나 dataset이 비활성인
   primary가 있는 Feature의 대표를 4의 규칙으로 다시 계산한다. ③ base에 대표가 아닌 **연결된** 원천 값이 섞인 Feature
   ("확인" 첫 질의와 같은 판정)를 대기열에 넣고 5의 drain으로 다시 투영한다(항목마다 실패 격리 — 실패는 대기열에 남아
   배포 뒤 첫 P writer가 다시 시도한다). trigger는 정리 뒤에 만들고, 그 잠금 아래에서 ①~③을 한 번 더 돈다(따라잡기,
   459와 같다). **대표의 관측을 어디서도 찾지 못한 섞인 Feature는 고치지 못한다** — prod의 1건(해수욕장 대표 Feature)이
   그렇다: 대표(해수욕장) 원천의 base 행을 TourAPI가 전부 덮었고, 그 원천이 base를 쓴 다른 Feature도 없다. record
   payload(원천 원문)에서 field를 다시 만드는 것은 Python 변환이라 SQL migration이 할 수 없다. 462는 `NOTICE`로 그 수를
   남기고 비대표 값은 보조 관측에 채워 둔다. 대표 원천의 다음 쓰기 — #1583(해수욕장 visitor_info) 배포 뒤 첫 해수욕장
   적재는 변환이 바뀌어 payload hash가 달라지므로 그 Feature에 쓴다 — 가 base를 대표 값으로 바꾸고 섞임이 풀린다.
8. **범주별 원천 우선순위(2026-12-04 소유자 결정, alembic `471_category_rep_priority`, `T-BEACH-MERGE-OWNERSHIP`).**
   표 `feature.representative_source_priorities(category, provider_dataset_id, priority, scope, reason)` — 그 범주에서
   그 dataset의 primary를 대표로 먼저 고른다(`priority` 큰 것 먼저, 없으면 0). `scope='dataset'`은 그 dataset이 **그
   범주만** 싣는 원천(지정 목록 기관)이라 Feature의 현재 범주와 무관하게 걸리고, `scope='feature_category'`는 여러
   범주를 싣는 원천용으로 Feature의 현재 `category`가 맞을 때만 걸린다(첫 행 없음 — 장치만). 정렬 키는
   `(살아 있지 않음) → 범주 우선순위 DESC → created_at → source_entity_key` — 철회됐거나 dataset이 비활성인 원천은
   우선순위가 있어도 대표가 아니다(4와 같은 판정). 해수욕장 전용 분기가 아니라 일반 장치이고 첫 행은 해수욕장
   `01050100` × 해양수산부 `khoa_beaches`다: 해수욕장법 지정 목록·제원의 정본이 해양수산부라 어느 원천이 먼저 붙었든
   해양수산부가 대표다. 근거: "먼저 붙은 원천" 규칙에서는 TourAPI가 먼저 붙은 해수욕장 쌍을 병합하면 base가
   `place_kind=tourapi_attraction`이 되고 해양수산부 제원이 보조 관측으로 밀려 공개 해수욕장 목록에서 빠졌다(병합 보류의
   원인 — 옛 runbook `beach-merge-hold.md`).
   - **해양수산부 행은 `dataset` 범위다(적대 리뷰 2인 2026-12-04).** Feature 범주는 대표의 base 값이라, Feature 범주로만
     판정하면 TourAPI가 먼저 붙어 범주를 해안·섬(`01020300`)으로 쓴 병합 master에서 우선순위가 걸리지 않고 해양수산부가
     대표가 될 기회가 없다 — "원천명+해변" 짝이 바로 그 모양이다. 해양수산부는 해수욕장만 싣는다(변환기 상수 시험
     `test_category_representative_priority.py`). 그래서 운영자가 범주를 바꿔도 대표·공개 목록 소속은 그대로다 —
     목록에서 빼려면 연결을 끊거나(분리) 원천이 철회한다.
   - **`feature_category` 행의 순환 조건**: 범주는 대표의 base 값이므로 그 행의 범주는 그 원천이 싣는 범주로만 둔다(대표가
     되면 범주가 유지된다).
   - **유지**: `features` 행 trigger `trg_features_zz_primary_source_category`(`AFTER UPDATE OF category`, 값 변화)가
     primary 둘 이상이고 그중 하나의 dataset이 옛·새 범주의 `feature_category` 행에 있을 때만 대표를 다시 계산한다. 대표가
     바뀌면 5의 대기열·drain이 다시 투영한다. 우선순위 표는 migration만 쓴다(런타임 SELECT) — 행을 바꾸는 migration이
     대표 재계산·drain을 함께 돈다(471의 정리와 같다). 잠금: P를 쥐지 않는 관리자 override(`features` 행 → 이 trigger의
     `feature_primary_sources` 행)와 P writer의 철회·dataset 활성 trigger 경로(`feature_primary_sources` 행 → drain의
     `features` 행)가 드물게 교착할 수 있다 — PostgreSQL 교착 검출이 한쪽을 40P01로 끝내고 관리자 경로는 재시도 가능
     오류로 낸다. `feature_category` 행이 생길 때까지 이 trigger는 대표를 바꾸지 않는다. override로 바뀐 대표의 재투영은
     다음 P writer가 한다.
   - **공개 해수욕장 목록 소속**(같은 결정): 해양수산부 원천(`khoa_beaches`, dataset 활성)이 primary로 붙어 있고 철회되지
     않은 Feature다(대표 규칙이 해양수산부를 고르는 "살아 있음" 조건과 같다)(`public_views_repo._PUBLIC_BEACH_SOURCE_PREDICATE_SQL`). `place_kind`·대표로 판정하지 않는다 — 병합 전·후
     같은 장소가 목록에 한 번만 나온다(병합 loser는 `public_features`에 없다).
   - **밀린 원천의 방문 안내**(TourAPI 소개·이미지·이용 안내)는 3의 보조 관측이고, 공개는 `visitor_info_supplements`의
     `source=provider` 항목이다(`T-SECONDARY-VISITOR-INFO`).
   - **이름이 갈리는 해수욕장 쌍**("원천명+해변" 약 57건): 범주·반경 규칙으로 검토 큐에 올린다(자동 병합 없음 —
     ADR-129 결정 4 후속, dedup scope 설정).
   - prod 읽기 전용(2026-12-04): 해양수산부가 붙은 다중 primary Feature는 1건이고 대표는 이미 해양수산부(먼저 붙음).
     471 배포 정리의 기대값은 바뀐 대표 0·재투영 0이다.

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
- 공개 계약: **스키마는 그대로지만 응답 값은 바뀐다.** OpenAPI·필드 모양 변경은 없다. 그러나 ① 다중 원천 Feature의
  이름·좌표·주소·분류·`facility_info`(방문 안내)·urls가 "마지막에 쓴 원천" 대신 대표 원천의 값이 된다 — 배포 정리와 첫
  적재 뒤 일부 Feature의 값과 ETag가 바뀐다. ② 대표가 철회되거나 dataset이 비활성이 되면 대표가 살아 있는 원천으로
  바뀌고 base가 그 원천 값으로 다시 투영된다(4·5). ③ 병합에서 loser 연결이 더 오래됐으면 master의 값이 loser 원천 값으로
  바뀐다(ADR-125 개정 절). 소비자(PinVi)는 값 변화만 보며 재vendor가 필요 없다.
- 부정: 대표 교체 직후 새 대표의 관측이 head와 다르면(②의 donor가 옛 record) base는 새 대표의 다음 관측까지 옛 값이다.
  대표의 관측을 어디서도 찾지 못한 Feature도 같다(prod 배포 시점 1건 — 7). 살아 있는 primary가 하나도 없는 Feature는
  가장 먼저 붙은 원천이 대표로 남고 그 원천의 dataset이 비활성이면 base가 굳는다(쓸 수 있는 원천이 없다 — 은퇴 판정의
  영역). 병합된 원천은 loser에도 계속 연결·관측이 쌓인다(기존 동작, 이 결정이 바꾸지 않음). 보류(dead-letter)된 대기
  행은 하루에 한 번 다시 시도된다 — 원인을 고치기 전까지 그 Feature의 base는 옛 대표 값이다(관측 절의 질의로 본다).
- 관측(리뷰 D4): 적재 결과·Dagster metadata에 `secondary_observed`(보조 관측으로 간 쓰기 — `features_updated`에 세지
  않는다)와 `base_reprojected`·`base_reprojection_skipped`·`base_reprojection_failed`(적재 끝 drain)를 남긴다. 다른 drain
  호출부(재관측·은퇴 둘·병합)는 처리한 것이 있으면 호출부 이름과 함께 로그(실패가 있으면 WARNING)를 남긴다. 비대표
  원천의 행에는 지오코딩 스탬프를 남기지 않는다(대표의 주소가 그 토큰으로 다시 계산된 것이 아니다 — 리뷰 L2). "왜 이
  field가 안 바뀌나" 추적 질의는 `docs/runbooks/representative-source-base.md`.
- 확인(배포 뒤, 읽기 전용):
  ```sql
  -- base에 대표가 아닌 연결 원천 값이 남은 Feature (기대: #1583 해수욕장 적재 전 1 — 대표 관측이 없는 1건(7),
  -- 그 뒤 0. 대표 관측이 head와 다를 때만 일시적으로 남는다)
  SELECT count(DISTINCT b.feature_id)
    FROM feature.feature_base_field_values b
    JOIN feature.feature_primary_sources ps USING (feature_id)
    JOIN provider_sync.source_links l
      ON l.feature_id = b.feature_id AND l.source_entity_key = b.source_entity_key
   WHERE b.source_entity_key <> ps.source_entity_key;
  -- 보조 관측 수와 그중 방문 안내가 있는 것
  SELECT count(*), count(*) FILTER (WHERE field_values -> 'place.facility_info' ? 'visitor_info')
    FROM feature.feature_secondary_source_fields;
  -- 재투영 대기열(기대 0 — 실패·보류 행이 있으면 last_error를 본다)
  SELECT feature_id, attempts, last_error, last_failed_at, queued_at
    FROM feature.feature_base_reprojection_queue ORDER BY queued_at;
  ```
- 감시(2026-12-25): 위 첫 질의는 정합성 검사 F11이다(primary가 둘 이상인 Feature만 본다). 매일 정비 작업의
  `check_base_reprojection_queue`가 가장 오래된 대기 행이 이틀을 넘거나 보류 행(`attempts >= 5`)이 있으면 경보를 남긴다.
- 후속(등록만): `T-SECONDARY-VISITOR-INFO`(보조 방문 안내 공개 — #1587 머지 뒤), `T-REPSRC-ADMIN-PROVENANCE`(관리자 API에 field별 base 출처
  노출), `T-REPSRC-FANOUT-BATCH`(fan-out 왕복을 chunk 단위로 묶기).

## 배포

운영 migration은 Manager의 Map migration one-shot이 소유한다(production API entrypoint는 migration을 돌리지 않는다 —
`docker/api-entrypoint.sh`; ADR-125 배포 절과 같다). "462 자동 적용"이 아니다. OpenAPI 변경 없음(값 변화는 위 공개 계약).

- 선행 조건: **full writer drain** — Map Dagster의 적재 sensor·schedule을 멈추고 진행 중 run·큐 요청이 0인지 본다.
  462는 P를 맨 먼저 잡으므로 진행 중인 적재·병합·은퇴가 있으면 5 s 안에 P를 얻지 못하고 통째로 되돌아간다. P를 쓰지 않는
  관리자 단건 편집은 ⑤의 잠금 창에 걸리면 503 `LOCK_TIMEOUT`으로 끝날 수 있다(재시도 가능). `pg_stat_progress_vacuum`에 `source_links`·`source_entities`·`provider_datasets`·
  `feature_primary_sources`의 anti-wraparound vacuum이 없는지 본다(일반 autovacuum은 잠금 대기 5 s 안에 취소된다 — 아래).
- 단계(실제 잠금): ⓪ P(배타 advisory) — commit까지 P writer 전부가 기다린다. ① 보조 관측 표·대기열 표 생성 — FK가
  `source_links`에 `SHARE ROW EXCLUSIVE`, 규칙 view 교체가 view에 `ACCESS EXCLUSIVE`. ② 함수·procedure 교체(본문 SHA 고정
  바늘), runtime drain 실행권. ③ trigger 함수. ④ 정리(7의 ①~③) — 다중 primary 817건과 그 base 행만 본다. ⑤ `LOCK TABLE
  provider_datasets, source_entities, feature_primary_sources IN SHARE ROW EXCLUSIVE`(writer와 같은 순서) → trigger 셋.
  ⑥ 따라잡기 — ⑤의 잠금 아래에서 ④를 한 번 더(④와 ⑤ 사이 P 없이 들어온 변화를 닫는다). 전체는 정리 규모상 수 초로
  추정한다(다중 primary 817건, 섞인 1건; `statement_timeout`은 min(기존, 300 s)).
- `lock_timeout` 5 s(종전 1 s에서 올림): ①·⑤의 `SHARE ROW EXCLUSIVE`는 autovacuum의 `SHARE UPDATE EXCLUSIVE`와 충돌한다.
  PostgreSQL은 일반 autovacuum이 잠금 요청을 막으면 기다리는 쪽의 교착 검사(`deadlock_timeout` 기본 1 s) 때 그 vacuum을
  취소하는데, `lock_timeout`이 1 s면 그 검사와 같은 시각에 끝나 취소 대신 migration이 실패할 수 있다.
- 기대 로그: 정리·따라잡기마다 "섞인 base 재투영 N건, 건너뜀 M건, 실패 K건". prod는 섞인 1건이 대표 관측이 없어 건너뛰어
  `NOTICE 462 ADR-133: 대표 관측이 없어 남긴 섞인 Feature 1, 실패해 대기열에 남긴 Feature 0`이 나온다(정상 — 7).
- 실패: 잠금 5 s·문장 300 s를 넘으면 migration 전체가 되돌아간다(한 transaction — 반쪽 상태 없음). drain을 확인하고 다시
  돌린다.
- 확인: 위 "확인" 질의, F10 0건, 첫 적재 run metadata의 `base_reprojection_failed` 0, 40P01 없음. `T-REPSRC-VERIFY`.
- 되돌리기: forward-only. 옛 이미지는 drain procedure를 부르지 않지만 gate·trigger는 DB에 남아 계속 동작한다(대기열은
  다음 새 이미지 writer가 비운다).
