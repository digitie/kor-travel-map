# journal 아카이브 — 2026-11-27 ~ 2026-11-30 (h)

> `docs/journal.md`에서 §8 상한(225,280 bytes) 여유를 만들려고 옮긴 완전한 절이다(2026-12-18). 본문은 바이트 그대로이고,
> repo 상대 링크가 있는 절은 옮기지 않고 live에 남겼다.

## 2026-11-30 — #1591 적대 리뷰 2인 반영 — 진입 규칙을 행에, F1 면제를 정확히, DB 시각 경계

- 판정 "조건부 머지"·"보류". 같은 브랜치에 반영, 머지·최종 rebase(463~467 뒤 `down_revision`·receipt CHECK)는 부모 지시 대기.
- D2/M2/D9 규칙 기억: 재채점이 `decision_reason`(제안 기록)으로 규칙을 짐작해 반경을 다시 재지 않았고 `include_auto_merge`를
  무시했다. 468에 `match_rule`·`max_distance_m`·`include_auto_merge`를 두고(`core.dedup.DedupAdmissionRule`, CHECK로 조합 고정)
  upsert가 올린 scope의 규칙을 쓴다. 재채점은 같은 `match`·반경(haversine 다시 잼)·밴드로 `_score_candidate`를 부른다 — 반경 밖
  같은 이름 행은 `below_threshold`. 468 backfill은 선형 겹침만(`decision_reason` 접두로 확정), 나머지는 NULL — 규칙 기록 없는 행은
  가장 너그러운 규칙도 못 넘으면 `below_threshold`, 넘으면 `NULL`(적격이라 단정하지 않는다). prod 읽기 전용 재분류: 너그러운 통과
  7,445·미달 13·Feature 비활성 1,537·선형 겹침 120.
- D3: `previous_total_score`·`score_changed_at`(점수가 바뀔 때만), op metadata `regressions`에 10점 이상 하락 행 전부(상한 없음).
  F7은 하루 차분 지표라고 문서에 못박았다.
- D10: 선형 겹침 행은 upsert·재채점 모두 `eligibility` NULL, 자격은 좌표 없이 — F4도 행 규칙을 따른다. F4 술어를 CASE로 감쌌더니
  T-212d EXPLAIN 게이트가 `idx_dedup_status_score` 순서 스캔을 잃어 AND 사슬(`match_rule = 'route_overlap' OR 두 좌표`)로 바꿨다.
- D4~D6 F1: 보강 큐는 `status <> 'accepted'`만, 가격은 `price_response` entity만, MCST 테마 붙임(ADR-121) apply 판정이 link를
  약속하지 않은 entity(ambiguous·unresolved·판정 없음)만 — 단 그 dataset 마지막 판정 뒤 관측된 entity는 면제하지 않는다.
  "F1이 켜지면 진짜 누수" 문구를 "위 계보가 아닌 link 누수, 새 계보는 정의를 함께 고친다"로 고쳤다.
- D7: 재채점 경계를 refresh op가 시작할 때 읽은 DB `now()`로(여유 5분 상수 제거), `refresh_started_at` 없거나 `batch_size <= 0`이면
  재시도 없이 실패. D8: 468 `lock_timeout` 5 s(462와 같은 근거), refresh 창 회피 배포.
- M1/D12: CHANGELOG·PR 본문의 "PinVi 재vendor 불필요"는 틀렸다 — admin exact 재vendor와 `_CONSUMED_ENDPOINTS`의 ops dedup-reviews
  parameter에 `eligibility`가 필요하다. 계약 지문 재고정.
- UI: 행의 채점 시각은 상세에만, 라벨 "후보 규칙 미달"·"dedup 대상 아님"·"미판정", 필터 라벨 "채점 판정"과 aria-label 일치
  (WCAG 2.5.3), 미판정(`unjudged`) 필터, 상세 진입 규칙·직전 점수. 모의 e2e 21건 통과.
- **live e2e(실 API, 모의 아님)** 새 spec `e2e/live/dedup-reviews-eligibility.live.spec.ts`(읽기 전용·데이터 무관): 이 브랜치 API를
  마이그레이션한 PostGIS(testcontainers)에 판정마다 행을 심어 uvicorn으로 띄우고, 빌드한 admin UI(next start, 메모리 6 GB)를 그
  API에 붙여 Playwright live config로 실행 — setup + 1건 통과. 첫 실행은 실행기의 API URL 배선 누락으로 실패(spec 결함 아님).
- D11 시험(실 PostGIS): 규칙별 재채점(반경·이름·밴드·NULL 규칙·좌표 NULL·선형 겹침), 읽기·쓰기 사이 재채점된 행 건너뜀, upsert
  규칙 이력, F1 accepted·가격 비응답·dataset 재활성·테마 붙임 셋, F4·F7 자격 축(공개·유효·좌표·primary) 넷, 선형 겹침 F4, 관리자
  채점 판정 필터(미판정 포함). 후속 등록 `T-F1-PRICE-ENTITY-INDEX`.

## 2026-11-30 — 정합성 F1·F7 오탐과 dedup 큐의 낡은 baseline(alembic 468 임시)

- 조사(11-23~30 prod 보고): F1 343(ERROR)은 전부 오탐이었다 — 340건은 비활성 dataset `visitkorea_festival_events`의 축제
  보강 후보(alembic 449가 ignored로 닫고 이력으로 둠, link는 accept 때만 생김), 3건은 `price_response`(가격 값 행이 계보,
  `price_repo`는 source link를 쓰지 않음). F1이 ERROR로 늘 켜져 `full_load_batch_consistency_gate`가 항상 막혔다. F7 34·F4
  9,115는 lifecycle을 거르지 않아 비활성 Feature를 가리키는 pending 1,537행이 섞였고, refresh upsert가 **다시 내보낸** 쌍만
  갱신해 범주가 바뀐 북카페 쌍이 99.9점 baseline으로 남았다.
- F1: 활성 dataset의 entity 중 `source_links`·`feature_price_values.source_entity_key`·`enrichment_review_queue`(상태 무관)
  어디에도 닿지 않는 것만 센다. 근거는 data-model "feature 정합성 리포트 단계적 도입" 2026-11-30 개정.
- F4·F7: 두 Feature가 모두 dedup 대상인 쌍만. 술어는 #1577 쓰기 직전 재확인과 **한** 함수
  (`dedup_refresh_repo.dedup_eligible_feature_sql`)로 묶었다 — F4·F7·재채점·재확인이 같은 SQL 조각을 쓰고 단위 시험이 고정한다.
  F4 metadata에 `pending_all_count`·`below_threshold_count`.
- 다시 내보내지 않은 pending 행은 **닫지 않는다**(설계 판단 — 관리자 검토 기록 보존, 일시적 데이터 변화로 닫혔다 다시
  열리는 flap 방지). 새 op `rescore_stale_dedup_reviews`(refresh 뒤)가 `scored_at`이 refresh 시작 5분 전보다 이른 pending
  행을 현재 데이터로 다시 매긴다 — `core.dedup.reassess_queued_pair`(후보 생성과 같은 식·판정, 이름 규칙은 그 규칙으로 올라온
  행만, 선형 겹침은 판정 안 함), 500행 묶음마다 읽기 → 연결 없이 채점 → 쓰기, 쓰기는 아직 pending이고 더 새 점수가 없는
  행만. upsert도 `scored_at`·`eligibility='eligible'`을 쓴다. 적격이면 `decision_reason`을 지금 제안으로(auto_merge → manual_review),
  아니면 그대로.
- migration: 표에 jsonb 열이 없어 `ops.dedup_review_queue`에 `scored_at timestamptz`·`eligibility text`(+CHECK)를 더했다.
  번호 **468은 임시**(2차 체인 463~467 뒤) — 지금은 `down_revision = 462`, 그 체인이 머지되면 rebase해 down_revision과
  receipt head CHECK를 고친다. 상수 없는 ADD COLUMN·CHECK 한 번 훑기(약 1만 행), `lock_timeout` 1 s. backfill 없음(NULL =
  기록 전 점수, 첫 refresh가 채운다).
- 관리자: 목록·상세 API에 `scored_at`·`eligibility`, 목록 `eligibility` 반복 필터(admin OpenAPI만 — user·service 불변, admin
  types 재생성). UI 점수 칸 적격성 배지·채점 시각, 필터 "적격성", 상세 점수 줄.
- prod 읽기 전용 실측(새 SQL을 API 컨테이너에서): F1 0(0.2 s), F4 판정 대상 7,578/전체 9,115, F7 31(종전 규칙 32), 재채점
  분류 예상 적격 7,438(이름 규칙 115 포함)·Feature 비활성 1,537·문턱 미달 20·선형 겹침 120. 묶음 읽기 약 0.34 s(19묶음).
- 시험(실 PostGIS): F1 셋 제외·진짜 고아 유지, F4 비활성 쌍 제외·metadata, F7 은퇴 쌍 제외, refresh → 재채점(다시 내보낸 행
  불변·판정된 행 불변·경계 뒤 행 불변·2행 묶음·재실행 0), 읽기와 쓰기 사이 판정된 행 건너뜀, EXPLAIN(적격성 필터 인덱스),
  head-schema 재생성. runbook `dedup-review-rescore.md`(기존 32건: 북카페 쌍 대부분 병합, `다시서점`·`더샵갤러리` 거절).
- 관리자 e2e(소유자 지시 — CI job 없음): `e2e/dedup-reviews-actions.spec.ts`에 적격성 배지(문턱 미달·Feature 비활성 표시,
  적격·미판정은 배지 없음)·필터(`eligibility` param, 한글 옵션)·상세 채점 시각/현재 적격성 3건을 더하고, WSL 컨테이너
  (node 26.13.1 + Playwright 1.65, 메모리 6 GB, 빌드한 next start + 일회용 자격)에서 파일 단위로 실제 실행했다. 첫 실행에서
  필터 시험이 "전체로 돌아가면 같은 query key 캐시를 다시 쓴다"를 놓쳐 실패 → 단언을 첫 요청·화면 기준으로 고쳤다.
- 후속: `T-DEDUP-RESCORE-DEPLOY`(배포 뒤 기대값 확인), `T-DEDUP-F7-BACKLOG`(32건 관리자 판정).

## 2026-11-30 — 두루누비(#1586) 적대 리뷰 2건 반영

- [High] GPX 일시 실패·선/원천 거리 모순으로 bundle을 못 만든 코스가 snapshot에서 빠져 은퇴하던 결함: fetcher가 실패 코스도
  선 없이(`gpx_failed`) 내고, asset이 "원천 목록 − 적재"를 `retained_source_entity_ids`로 넘긴다(main의 주소 검증 drop과 같은
  장치, #1584 공용 배선). 반대 동작을 고정하던 `test_gpx_failures_within_ten_percent_drop_only_those_courses`를 고쳤다.
- [Medium] 목록 원문 `totalCount` 필수(provider는 없으면 받은 행 수로 채운다)·부재 은퇴 급감 가드(직전 대비 20%).
- [Med-Low] GPX 파일마다 `asyncio.wait_for` 60초, job run 상한 1시간 — `FeatureLoadScheduleSpec.hard_runtime_seconds`(새 칸).
  `max_runtime_seconds`는 "freshness 민감 = pool 밖" 분류이기도 해서(`test_geo_heavy_assets_declare_the_pool`) pool 안 적재의
  짧은 상한을 따로 둔다.
- [Low] cron `45 4 6 * *`(관광지 매일 적재와 같은 분) → `35 5 6 * *`. `crsTotlRqrmHour` 분/km 가드(걷기 5~60·자전거 1~20, 밖이면
  싣지 않고 `payload.source_duration_rejected`). kill switch·장부 소진·403·쿼터·급감은 `allow_retries=False`.
- provider 핀 `ec5df89`(PR#25 브랜치 head — main 핀 `372b507`의 PR#24 `detailImage2` 수정을 되돌리는 회귀) → `4074e2b`(PR#25 머지
  커밋, PR#24 포함). pyproject·ci.yml·provider 표면 manifest·provider-contract.
- migration은 #1585 뒤 임시 465였고, 2026-12-01 #1588 머지(`cfa32dfc`) 뒤 최종 `467_tourapi_durunubi_dataset`
  (`down_revision = 466_tourapi_gocamping_dataset`, receipt head CHECK에 460~467 모두)으로 재체인. head-schema·graph·
  forward-only·OpenAPI·types·계약 지문은 다시 생성. 합산 기대값: provider handler 32 → 33, fetcher 계수 43 → 44.
  재체인으로 admin frontend는 재생성 types 말고 바뀐 것이 없어 아래 e2e 결과를 그대로 쓴다.
- admin e2e(live, 소유자 지시 2026-11-30): 세 PR의 admin frontend 변경은 재생성 `src/api/types.ts`뿐이다(소스 변경 없음).
  WSL 격리 스택(PostGIS 2g·당시 임시 head 465 + 고캠핑·두루누비 fixture·관광사진 시드, API local-dev, UI 이미지 1.5g)에서 Playwright
  v1.64.1 컨테이너(3g, worker 1)로 파일별 실행: 새 `tourapi-extra-services.live.spec.ts` 7/7(데이터셋 그리드 두 행, 고캠핑·두루누비
  fixture 미리보기, 두루누비 Route 패널 `walking_course`·`cycling_course`, 휴장 캠핑장 active·`manage_status`, 공개 상세 관광사진
  제1유형·같은 이름 음식점 제외), `features-detail.live` 49 passed·210 skipped(표본 kind 없음), `features-list.live` 323 passed·
  8 failed(페이지 넘김 — 시드 8건뿐이라 '다음'이 비활성, prod 1.09M 전제의 데이터 부족).

## 2026-11-30 — TourAPI 고캠핑(#1585) 적대 리뷰 2건 반영

- [Medium] dedup 범주 하위코드 어긋남: 고캠핑은 업종이 섞이면 `03060000`, MOIS 야영장업·KNPS 야영장은 `03060100` — 정확
  일치 비교라 같은 캠핑장의 범주 성분이 0이었다(상한 0.80). `core.scoring.DEDUP_CATEGORY_FAMILIES=("0306",)`를
  `category_similarity` 한 곳에서 접어 큐 적재·F7 점수 회귀 감시·수동 dedup이 같은 식을 본다(F7은 점수 하락만 세므로 기존
  행에 거짓 경보 없음). 같은 범주라 이름만 같아도 0.65가 되어 고캠핑·TourAPI 레포츠 캠핑장 쌍에 `max_distance_m=300`.
- [Medium-Low] 휴장 은퇴: 운영·휴장을 싣고 `facility_info.manage_status`(원문)·`rest_days` 맨 앞 "현재 휴장"으로 남긴다. 폐업·
  빈 값·모르는 값만 부재 은퇴. 근거(ADR-130 결정 10 개정): 휴장은 원천이 기간과 함께 주는 일시 상태 — 은퇴하면 계절 휴장
  캠핑장이 해마다 사라졌다 나타나며 검색·큐레이션·dedup 검토가 끊기고 휴장 안내를 낼 자리가 없다.
- [Low] kill switch·장부 소진·403·쿼터·급감은 `Failure(allow_retries=False)`(#1584 공용 헬퍼), 부재 은퇴 급감 가드 적용.
- 실 DB 시험(`test_tourapi_gocamping_load`): 운영 → 휴장(+업종 변경으로 분류 03060100 → 03060000) → 운영이 같은 Feature·
  active, 폐업 → 은퇴 → 복귀가 같은 Feature, 0306 dedup 쌍(범주 성분 1.0)·반경 밖 동명 제외.
- migration은 #1584 뒤 임시 464였고, 2026-12-01 #1588 머지(`cfa32dfc`) 뒤 최종 `466_tourapi_gocamping_dataset`
  (`down_revision = 465_place_gallery_images`, receipt head CHECK에 460~466 모두)으로 재체인. head-schema·graph·
  forward-only·OpenAPI·types·계약 지문은 다시 생성. 합산 기대값: provider handler 31 → 32, fetcher 계수 42 → 43, 반경
  dedup 쌍 8 → 15(#1588 표준데이터 쌍 넷 + 캠핑장 0306 쌍 일곱).
- 문서 크기: 재체인 뒤 이 파일이 226,503 bytes로 220 KiB(225,280) 상한을 넘었다(CI
  `test_every_docs_markdown_stays_within_readable_limit`). tasks-rule §8대로 가장 오래된 완전한 절 6개(2026-11-18~19
  T-READ-01·03·04·09·10, 운영 회전 t1118a·t1118e, 16,229 bytes)를 `archive/journal-2026-11c.md`로 원문 그대로 옮기고
  자리에 안내 절을 남겼다. 바이트 보존은 상대 링크 재기준(`reports/…` → `../reports/…`)을 되돌린 본문이 옮기기 전과
  같은지로 검산했다.

## 2026-11-30 — TourAPI 부가 서비스 1/3(관광사진·공용 기반) 적대 리뷰 2건 반영(#1584)

- rebase: #1590(반려동물 op 제거) 뒤로 — `settings.py` 예산 validator 목록에 pet 없음 확인, 생성물(OpenAPI·types·지문)은
  손 병합 없이 재생성. migration 번호는 머지 순서(#1589 → #1588 → #1587 → 이 PR)로 앞 PR 머지 뒤 정한다 — 본문·문서는
  revision을 이름(`place_gallery_images`)으로 부르고, receipt head CHECK는 직전 집합 + `revision`으로 만든다.
- [High] 매칭 후보 분류 제한: 후보 CTE가 분류 `01`(관광)·`0303`(자연휴양림)만 본다 — 같은 이름 MOIS 음식점·숙박업소가
  300 m 안 "같은 장소"로 관광사진을 받던 결함. 실 DB 시험(계곡 + 바로 옆 음식점·모텔·펜션 → 계곡에만, 음식점 제목은
  후보 없음, 휴양림은 붙음).
- [Medium] 잘린 목록: 원문 `totalCount` 필수(`tourapi_declared_total_count` — provider는 없으면 받은 행 수로 채운다).
  급감 가드 `core.snapshot_shrink`(직전 20건 이상에서 20% 넘게 줄면 거부): 관광사진은 표 교체 직전 지금 행 수 대비, 고캠핑·
  두루누비가 쓸 부재 은퇴 가드는 `load_authoritative_feature_snapshot(absent_retire_guard=…)`(같은 transaction 되감기).
  override는 run tag `kor_travel_map.allow_snapshot_shrink=true`.
- [Medium] 읽기 kill switch: api env `KOR_TRAVEL_MAP_TOURAPI_PHOTO_GALLERY_PUBLIC_ENABLED`(기본 true) — 끄면 공개 상세가 표를
  읽지 않고 갤러리를 빼며 place ETag에 `gallery-images-off-v1` 판(국가유산 유형 미확인 이미지와 같은 패턴). Manager 배선은
  별도.
- [Low-Med] 후보 CTE를 분류·이름 접기 키로 거른 뒤 구체화(공개 place 전부 구체화 → 디스크 spill 방지).
- [Low] 같은 사진 접기: TourAPI CMS `cms/resource/<nn>/<id>_imageN_M.*`·`cms2/website/<nn>/<id>.*`를 CMS id로 접는다
  (place 안 갤러리끼리·원천 이미지와 갤러리 사이). 그 밖은 scheme·호스트 대소문자만 무시.
- [Low] 재시도로 낫지 않는 실패(kill switch·장부 소진·403/인증·쿼터·급감)는 `Failure(allow_retries=False)` —
  `tourapi_extra_service_failure` 공용(고캠핑·두루누비 PR도 쓴다).
- 공용 배선: `_load`·`load_feature_bundles_for_dagster`에 `retained_source_entity_ids`(원천에 있었지만 이번에 bundle로 만들지
  못한 entity — 부재 은퇴 제외)·`absent_retire_guard`.
- 최종 재번호(2026-12-01, #1588 머지 `cfa32dfc` 뒤): `465_place_gallery_images`(`down_revision =
  464_park_village_datasets`), receipt head CHECK에 460~465 모두. head-schema·graph·forward-only·OpenAPI·types·계약
  지문은 main 위에서 다시 생성(손 병합 없음). #1587·#1588 머지로 fetcher 계수 기대값 41 → 42.

## 2026-11-30 — 표준데이터 도시공원·체험마을(ADR-132, #1588) 적대 리뷰 2인 반영·464 재번호

- 첫 판(2026-11-29): 공개 파일 길에 도시공원·체험마을 dataset을 더하고 관광지 지정 속성을 싣는 PR. provider
  `python-datagokr-api` PR#26(머지 `52d108a`, PR head `c62a335`과 트리 동일 — 핀 넷 갱신). 체육시설 15096288은 공개
  파일이 없어 넣지 않음.
- 소유자 결정(2026-11-30): 어린이공원·소공원·묘지공원 제외. 실데이터(포털 2026-11-30, 18,376행) 공원구분 16값 중
  제외 셋 12,367행, 적재 6,009행(근린 4,019·기타 632+`기타(…)` 4·문화 482·수변 395·체육 263·역사 200·도시농업 8·
  복합 3·가로 3). 표는 ADR-132 결정 2.
- [높음] 체험마을 은퇴 급감 가드 없음 → 공용 가드(`standard_snapshot_guards`): DB 직전 활성 원본과 비교해 부재 10%
  초과 또는 직전 활성 5개 이상 기관(기관코드, 없으면 `INSTT_NM`)의 통째 부재면 은퇴·적재 없이 `Failure(allow_retries=
  False)`. 기관 이름이 바뀌어도 entity가 남으면 빠진 것이 아니다. 상한 env `KOR_TRAVEL_MAP_STANDARD_RETIRE_MAX_ABSENT_RATIO`.
- [중상] 도시공원: 은퇴 추가(fetcher가 전량을 들고 있고 TourAPI 1.9만도 은퇴 — batch 적재를 전량 `_load`로). 자연키는
  후보를 실데이터로 쟀다: 관리번호 단독 오병합 75키, 기관코드+번호 오병합 11·분열 234쌍, 이름 줄기 오병합 1 →
  `관리번호::공원명` 유지(오병합 0·분열 2), 이름은 NFKC 한글·영숫자만으로 표기 차이를 지운다. 같은 키 500 m 초과는
  `::지번`으로 가른다(전체 6키, 적재 대상 0).
- [중간] 체험마을 키가 다른 행 존재에 따라 바뀜 → 고정 목록(중구·동구·서구·남구·북구·강서구·고성군)이면 늘
  `::시도 계열`(`sido_family`, 시도 개편에 불변), 세종 `없음` → `::세종`.
- [중간] 같은 좌표 공유: 키 3개 이상이 나누는 좌표는 대표점(공원 40곳·142행, 기장 정관·평택 청북 등 지번이 다른 공원
  다섯이 한 점) → 주소 정지오코딩, 못 바꾸면 `coord_precision_digits=3`. 2행(236쌍)은 같은 공원 중복이 많아 제외.
- [중간] ADR-133 문구: "master는 표준데이터(35 > 30)" → 병합 master는 우선순위로 고르지만 base는 먼저 붙은 TourAPI가
  대표로 쓰고 `park_se` 등은 보조 관측(maintenance·ADR).
- [낮음~중간] 같은 dataset 중복(이름 같고 50 m) sibling scope(공원 49쌍) — sibling refresh에 격자 blocking·match. 0 값
  (면적·수용·주차)은 "모름". 체험마을 홈페이지는 `http_url` → `urls.homepage`(평면 키 제거), 나머지 평면 키의 typed
  이전은 `T-STD-TYPED-DETAIL`(보조 관측 공개 계약 뒤). 이용허락범위 "제한 없음"·공공누리 표시 없음(포털 화면 확인).
  시험 행은 규칙(법인 표기·업종 접미사·`테스트` 문구)으로 거르고 수를 metadata에(실측 "미디어코어시스템즈" 1행).
  대표자명은 fetcher가 모델 필드·원문 raw에서 지운다(`without_representative_name`).
- [운영] 좌표 결측 가드(정지오코딩 수요 max(50, 5%)). 새 env는 은퇴 가드 상한 하나(kill switch 둘은 첫 판) — Manager
  배선은 별도.
- 머지 순서(#1589 ADR-133 462 → #1587 위키백과 463)에 따라 migration `462_park_village_datasets` →
  **`464_park_village_datasets`**(`down_revision = 463_place_wikipedia_matches`, receipt CHECK에 462·463·464 모두),
  head-schema·graph·forward-only 재생성. #1587 머지로 fetcher 계수 기대값 39 → 41.
- 시험: unit(공원 필터·키·분리·대표점·0 값·시험 행·마을 키·홈페이지·대표자명), dagster(가드·필터 metadata·fetcher 차단),
  실제 DB(`tests/integration/test_standard_parks_villages_load.py` — 마을 기관 통째 부재·부재 비율 거부 후 무변화, 작은
  부재만 은퇴, 공원 필터·재분류 은퇴, 키 안정, 시험 행·대표자명 DB 부재).
- admin e2e(CI job 없음 — WSL 컨테이너에서 빌드한 frontend에 Playwright 1.65 파일 단위): `ops-datasets`에 464 시드 두
  dataset(도시공원·농어촌체험휴양마을) 그리드 행·상세 라벨 시나리오를 더했다. ops-datasets 49·ops-pipeline 76 통과.
- 2차 리뷰 2인 "머지 가능". 잔여 Low 4건(철회 entity 재부재, 기관 부재 검사 해제 조건, 먼 거리 분할 키 index 의존, 시군구
  개칭 re-key)은 `T-STD-REVIEW-LOWS`로 등록만. 그중 실패 문구는 바로 고쳤다 — 기관 부재로 멈출 때 "비율 상한을 올려도
  풀리지 않고 `…_RETIRE_MAX_ABSENT_RATIO=1.0`일 때만 꺼진다"를 말한다(dagster 단위 시험). #1583 머지 뒤 main 위 리베이스.

## 2026-11-30 — 해양수산부 해수욕장 안내(ADR-129, #1583): 버리던 필드를 typed로, 리뷰 2인 반영

- 원천은 이미 붙어 있었다(`khoa_beaches`, 월간, prod 275건). 폭·총연장(포털 명세 단위 m)·특징·관련 사이트·비상연락처를
  `visitor_info.beach`(`mof_beach`)로 싣고 표시 이름에 "해수욕장"(시도 무관 — 강원 최근접 TourAPI 이름 해변 64·해수욕장 20,
  일괄 개명 고시 없음). 변환 판 `map_projection`으로 275건 재기록, 판은 지문 시험이 강제한다.
- 리뷰: 공개 view가 대표 원천 원문 대체 조회로 "없음"·0.0을 되살렸다 → 대표가 해양수산부면 원문을 읽지 않는다(실제 변환기
  저장값으로 router 시험). 병합 설명 정정 — 병합 1건의 대표는 해양수산부(ADR-133 먼저 붙은 연결), base가 TourAPI 값인 것은
  ADR-133 전 마지막 쓰기 결과이고 "TourAPI 30 > khoa 25"는 남길 행 선정뿐이다(11-29 판의 원인 서술 대체). 해수욕장 쌍 병합
  보류 runbook, PinVi user·admin 재vendor는 회전보다 먼저.
- #1590 위 리베이스: `PetPolicy` 루프 제거·`beach` 루프 유지, OpenAPI·types·지문은 main 위 재생성(maxItems 16 → 17).
- DB 시험 `test_mof_beach_representative_source.py`(비대표 → 보조 관측만, 대표 → loser claim fan-out으로 master 이름) —
  #1589(ADR-133) 머지 뒤 main 위로 다시 리베이스해 실제 PG에서 돈다.
- admin e2e(CI job 없음 — WSL 컨테이너에서 빌드한 frontend에 Playwright 1.65 파일 단위 실행): `feature-detail`에 해양수산부
  해수욕장 상세(일반 패널 + raw `detail`의 `visitor_info.beach`, 재생성 스키마 바인딩) 시나리오를 더했다. feature-detail 6·
  feature-detail-sections 7·features-new 5·dedup-reviews-actions 17·ops-datasets 48 통과.

## 2026-11-30 — 위키백과 보조 안내(ADR-131) 적대 리뷰 2인 반영·#1589 위 rebase (#1587)

- 배경: 2026-11-29 첫 구현(소유자 요청 "장소 상세 정보 원천에 위키백과를 추가", "PyPI Wikipedia-API를 쓰고 새
  `python-wikimedia-api` 저장소는 만들지 않는다")에 적대 리뷰 2건. 소유자 결정 2026-11-30: 내부 테스트 단계는 소량 수동
  실행만, schedule STOPPED, 표본 감사 뒤에 켠다. #1590·#1589(ADR-133, 462) 위로 rebase — migration은 임시로
  `463_place_wikipedia_matches`(`down_revision=462_representative_base_writes`). #1588(463)이 먼저 머지되면 464로 재번호.
- High — 오류 본문: 라이브러리 `geosearch`가 HTTP 200 `error` 본문을 "후보 0건"으로 읽어 matched·요약을 지웠다. httpx
  `event_hooks`로 `/w/api.php`의 `error` 본문을 예외로 바꾸고(라이브러리·직접 호출 모두), `maxlag`·`ratelimited`·429는
  `Retry-After`를 자르지 않고 지킨다(옛 60초 자르기 제거, 15분 넘으면 run 중단 — Robot policy). 재시도는 한곳
  (`_WikimediaUpstream`, 라이브러리 `max_retries=0`), 연속 실패 5번이면 run 중단, 실패한 장소는 저장값 유지. matched 강등은
  같은 입력에서 두 번 연속 관측해야 하고(`demotion_observed_at`), 빈 도입부도 두 번 관측해야 지운다. 삭제는 확정 관측이라
  바로 지운다.
- High — M-1 형제 문서: Jaro-Winkler 0.95가 '44호분'↔'45호분'·'동삼층석탑'↔'서삼층석탑'을 붙였다. 규칙 v2는 **정규화 후
  정확 일치**(제목·label·alias) 또는 식별자 일치만 채택한다 — 형제를 가르는 낱말은 열린 집합이라 거부 목록은 늘 늦다.
  괄호 꼬리 숫자·한정어가 다르면 정확 일치여도 거부(`고분 (44호분)`↔`고분 (45호분)`). 형제 차이 라벨은 감사 근거로 남긴다.
- High — M-2 QID 충돌: 기존 보유자가 무조건 이기던 규칙을 판정 강도(식별자 > 정확)로, 같으면 둘 다
  `ambiguous(qid_conflict)`. 충돌 행은 노린 QID를 남기고, 놓으면 상대에 재판정 요청.
- Medium — M-3 차단 표 `place_wikipedia_blocks`(판정·기록·공개 읽기 셋이 지킴, 넣기는 runbook SQL). M-4 공개 읽기에 규칙
  판·대상 범위 join·판정 때 이름 = 지금 이름·차단 필터, 입력 지문이 바뀐 장소를 최우선 재판정. M-5 매 run matched 전부를
  50개씩 `prop=info|revisions`로 확인, 48시간(24~72) 안 된 판은 받지 않음, 삭제·묵은 넘겨주기는 요약 제거·재판정 요청, 받는
  사이 판이 바뀌면 옛 요약 유지. M-6 `visitor_info_supplements` 항목을 `source` 판별 union으로
  (`WikipediaVisitorSupplement`·`ProviderVisitorSupplement` — ADR-133 결정 3). M-7 출처 문구에 변경 표시. M-8 공개는
  식별자·정확 일치만, 판정 방법은 공개 필드로 내지 않음(ADR-131 §2 근거).
- 운영: constraints에 `httpx==0.28.1`·`tenacity==9.1.4`·`click==8.5.0`, pool `kor_travel_map.wikipedia`, 호출 간격 하한 0.2,
  UA 설정값(이메일 거부), `_client`는 `finally`에서 닫음, Wikidata `Retry-After` 상한 제거, 내부 테스트 기본값(예산 1,000·
  미매칭 재판정 180일·matched 재판정 없음), jsonb 크기 CHECK(64 KiB), `source_url` 호스트 CHECK. 공유 규칙 값은
  `core/wikipedia_match.py`로(infra → providers 역방향 import 회피).
- 시험: unit 매칭 48건(형제 이름·괄호 형제·별칭 정확 일치·차단·강도·판 상태 파싱·신선도 분류·호스트), Dagster 24건(오류
  본문·maxlag 정확 대기·429 120초·15분 초과 중단·연속 실패 중단과 두 client 닫기·신선도 분기·50개 묶음·느린 응답 5초·
  우선순위·pool), api 6건(판별 union·provider 항목), 실제 DB 12건(두 번 관측·입력 변경 즉시·QID 충돌 강도·차단·신선도·읽기
  필터·CHECK·prune/purge, run 전체 2건 — 오류 본문 무삭제·두 번 관측 강등, 삭제·넘겨주기·판 경쟁·새 판).
- 검증: python:3.13-slim(ruff 0.17.6·mypy --strict 3패키지·lint-imports·pytest), PostGIS 18 testcontainers, head-schema 재생성,
  OpenAPI·admin/user-client types·계약 지문 재생성.

## 2026-11-29 — 위키백과 보조 안내(ADR-131, 내부 테스트 단계) 첫 구현

- 설계 중 공개 API 소량 호출(인증 없음, 일반 UA, 총 13건): Wikidata 속성 검색 4·P14061 정의 1·`wbgetclaims` 1·
  `haswbstatement` 검색 1(0건), WDQS SPARQL 1(60초 timeout — 타일 질의 방식을 버린 근거), 숭례문 geosearch·
  wbgetentities·info·extracts 각 1(→ Dagster 시험 fixture). 확인 사실: P14061은 항목에 거의 쓰이지 않고(숭례문 Q465345·
  예시 Q482423 값 없음), TourAPI contentid용 Wikidata 속성은 없다 — 식별자 검색 호출은 두지 않았다.

## 2026-11-30 — ADR-133(#1589) 적대 리뷰 2인 반영 — drain poison pill·비활성 대표·배포 잠금·섞인 1건

- 판정 "조건부 머지 가능"·"고친 뒤 머지". 머지 전 필수 7건 + Low 2건을 같은 브랜치에 반영, 후속 4건은 등록만.
- M1/D2 poison pill: drain이 항목 하나의 예외로 writer transaction 전체를 되돌려 이후 모든 적재·병합이 같은 항목에서
  실패할 수 있었다. 항목마다 `BEGIN … EXCEPTION WHEN OTHERS` 서브트랜잭션, 실패는 대기 행에 `attempts`·`last_error`
  (SQLSTATE+메시지)·`last_failed_at`(CHECK로 셋이 함께), 5회면 보류·하루 뒤 재시도. 취소(statement timeout)는 잡지 않는다.
  재투영은 P(재진입) → Feature 행 `FOR UPDATE` → revision 읽기. procedure OUT이 `o_reprojected·o_skipped·o_failed`로 늘었다.
  queue trigger는 `DO NOTHING` 그대로 — 잠긴 행을 갱신하려 기다리면 trigger를 부른 쓰기와 drain이 서로 기다린다.
  provider patch gate 앞에 registry 검증(쓰기 루프와 같은 조건·오류)을 넣어 비대표의 잘못된 payload가 보조 관측에 쌓이지
  않게 했다. 실제 PG 시험: 없는 parent를 가리키는 관측(23503)·registry에서 퇴역한 path(23514)가 그 항목만 남기고 같은 drain의
  다른 항목은 재투영·writer commit 정상, 고친 뒤 재시도 성공, 비대표 관측의 미등록 path 거부.
- M2 비활성 대표: 규칙 정렬을 `(withdrawn_at IS NOT NULL OR NOT is_active)`로(461 master 보호와 같은 판정),
  `provider_datasets` `AFTER UPDATE OF is_active` trigger 추가. notice 종료 시각은 `_write_notice_end_time`으로 분리해 보조
  관측으로 가면 WARNING + `NoticeReconcileResult.end_time_unapplied`(오류로 끝내면 scope의 모든 notice 적재가 매번 되돌아가
  poison이 된다 — 보고를 택했다). 시험: 비활성 → 살아 있는 원천이 대표·재투영, 재활성 → 복귀; 종료 시각이 살아 있는 대표
  명의로 base에 닿음; 살아 있는 primary가 없을 때 False 보고.
- D1/L1 배포 문서·잠금: docstring의 "뜨거운 표 잠금 없음"은 틀렸다(FK가 `source_links` SHARE ROW EXCLUSIVE, view 교체가
  ACCESS EXCLUSIVE, P advisory, trigger 단계 SHARE ROW EXCLUSIVE). 실제 순서로 다시 썼고, P를 migration 맨 앞에서 잡고, 459와
  같은 "잠금 뒤 따라잡기"(정리 셋 재실행)를 넣었다. `lock_timeout` 1 s → 5 s: SHARE ROW EXCLUSIVE는 autovacuum의 SHARE UPDATE
  EXCLUSIVE와 충돌하고, 일반 autovacuum은 기다리는 쪽의 교착 검사(`deadlock_timeout` 1 s) 때 취소되는데 1 s 상한은 그 검사와
  같은 시각이라 취소 대신 실패할 수 있다. ADR-133에 "배포" 절(Manager one-shot·full writer drain·anti-wraparound 확인·기대
  NOTICE). resume·acceptance의 "462 자동 적용"을 정정했다.
- D3/L3 섞인 1건: 판정식에 `source_links` join(ADR "확인" 첫 질의와 같게)·다중 primary 한정. 정리는 섞인 Feature를 대기열에
  넣고 같은 drain으로(실패 격리). prod 1건(해수욕장)은 대표 원천의 base 행을 TourAPI가 전부 덮었고 다른 Feature에도 없어
  donor가 없다 — record 원문에서 field를 다시 만드는 것은 Python 변환이라 SQL로 불가. `NOTICE`로 수를 남기고 CHANGELOG·
  acceptance의 "다시 투영한다/0건"을 "배포 직후 1, #1583 적재 뒤 0"으로 고쳤다. 같은 위상의 migration 시험 추가(462 뒤 base
  그대로·B는 보조 관측, A의 다음 patch가 base를 A로·B 보존).
- D6: runtime drain EXECUTE를 migration에서 직접 GRANT(457·458과 같은 이유 — 조정기 전 42501).
- D4 관측: `FeatureLoadResult`·Dagster metadata에 `secondary_observed`(보조 관측으로 간 쓰기 — `features_updated`에서 뺌)·
  `base_reprojected`·`base_reprojection_skipped`·`base_reprojection_failed`. drain 호출부 5곳은 caller 이름으로 로그(실패면
  WARNING). runbook `docs/runbooks/representative-source-base.md`("왜 이 field가 안 바뀌나").
- 계약 문구: CHANGELOG "공개 API·OpenAPI 변경 없음" → "스키마 불변, 응답 값 변경 있음"(대표 값·철회/비활성 교체·병합 때
  master 값 변화). PinVi 재vendor 불필요.
- L2: 비대표로 보조 관측에 간 행(stale 분기 포함)은 지오코딩 스탬프·override geo finding을 남기지 않는다. L4/D5: 철회·dataset
  trigger, 정리의 대표 재계산·섞인 base 판정을 primary 2개 이상 Feature로 좁혔다(채우기는 이미 그랬다).
- 후속 등록: `T-REPSRC-F11`·`T-REPSRC-QUEUE-AGE`·`T-REPSRC-ADMIN-PROVENANCE`·`T-REPSRC-FANOUT-BATCH`. 2차 PR rebase 순서는
  PR 본문 끝(#1583 → #1588 463 → #1587 464 → #1584·#1585·#1586 465~467).

## 2026-11-30 — TourAPI 반려동물 op 제거(ADR-126 개정, 소유자 결정)

- 소유자 결정: TourAPI 반려동물 동반여행(`KorPetTourService2` 목록 `areaBasedList2`·상세 `detailPetTour2`)을 쓰지 않는다
  (활용신청 안 함). prod 관광지 run이 매번 목록 403 `SERVICE_KEY_IS_NOT_REGISTERED_ERROR`로 "이번 run은 pet를 받지 않는다"였다.
- 설계: 예산 0이 아니라 경로째 제거 — op Literal·`TOURAPI_DETAIL_OPS`·`TOURAPI_PET_FIELDS`·`_tourapi_pet`·fetcher 분기·
  목록 호출(`_MEMBER_SERVICE_BY_OP`)·설정 `visitkorea_detail_pet_daily_budget`. 공개 계약은 "필드 유지(항상 비어 있음,
  deprecated)" 대신 **제거**를 택했다: 값이 다시 생길 경로를 소유자가 닫았고 서비스 전 단계라 파괴적 변경이 허용되며
  (단일 정본·단순성), prod 저장값이 없고, PinVi 런타임은 키 부재를 `None`으로 읽어 **런타임은** 배포 순서와 무관하게
  깨지지 않는다(회전 순서는 아래 PinVi 줄).
  `pet_note`(소개정보 한 줄)는 다른 op이라 남는다. 근거·비교는 ADR-126 개정 2026-11-30.
- 옛 저장값: `raw_data` 상세 묶음은 아는 op만 잇고 싣는다(다음 관광지 적재에서 hash가 바뀌어 다시 쓰인다 — 원천 소유).
  저장 `visitor_info`의 `pet_policy`·`freshness` `pet`·잘림 `pet_policy`는 모델이 읽을 때 버린다(`extra="forbid"`라 남기면
  공개 상세의 방문 안내 전체가 `null`). migration 없음.
- 계약: OpenAPI user·admin 재생성(service 불변), admin·user-client types, user-client alias `PetPolicy` 제거, openapi-diff
  (schema·enum 변경 줄)·consumer-rollout pending 지문 재고정. Manager compose에 `KOR_TRAVEL_MAP_VISITKOREA_DETAIL_PET_DAILY_BUDGET`
  배선이 남아 있다(`.env.example`·`docker-compose.yml` dagster code-server) — 무시되지만 Manager 쪽 정리 대상.
- PinVi 짝 PR #825: `VisitGuide.pet_policy`·반려동물 배지·소비 필드 핀(`_CONSUMED_FIELD_CONTRACTS`) 제거(M05 pair 계약은
  그대로, `pet_note` 표 줄 유지). 회전 순서: Map 머지 → PinVi user·admin exact 재vendor PR 머지(다른 Map PR들과 한 회차) →
  회전. #1590 이후 Map과 재vendor 전 PinVi 조합은 rotation-preflight에서 실패한다.
- 리뷰 후속(같은 PR): openapi-diff에 `truncated_fields` maxItems 17 → 16을 적고 지문 재고정. 읽기 shim
  `_without_retired_pet`은 유지하고 제거를 `T-PET-SHIM-REMOVE`로 등록(prod `source_records.raw_data->'tourapi_detail_ops' ?
  'pet'`·`visitor_info ? 'pet_policy'` 0건 확인 뒤). Manager PET env 정리는 외부 추적.

## 2026-11-29 — 국가유산 장소 이미지: 공공누리 유형 미확인 목록(ADR-126 개정, 내부 테스트 단계)

- 소유자 결정(원문 "테스트용이니 이미지까지 담아"): `imageNuri` 코드표가 확인되지 않았지만 내부 테스트 단계 한정으로
  국가유산 이미지를 담는다. 정식 공개 전 국가유산청 질의(코드표·원본 URL 직접 표시 허용) 회신으로 재검토, 그 전 공개 시
  `KOR_TRAVEL_MAP_ALLOW_UNVERIFIED_HERITAGE_IMAGES=false`.
- 설계: 확인된 `images`(`ContentLicense` 필수)와 **섞지 않고** 새 목록 `PlaceVisitorInfo.unverified_images`
  (`UnverifiedPlaceImage` — url·caption·attribution·`source_license_code`=`imageNuri` 원값, 변경·상업 허용은 상수 false).
  `kogl_type=None` 같은 상태를 `images`에 넣으면 그 목록의 "유형 확인" 불변식이 깨지고 새 상태를 모르는 소비자가 그대로
  그린다. 별도 필드는 모르는 소비자가 무시한다(fail-closed가 구조로 남는다) — 공개 계약도 additive.
- 원천: provider `python-krheritage-api` PR#13(0.1.2) typed `search.images()` — live 응답은 이미지 전부를 `<item>` 하나에
  `sn`/`imageNuri`/`imageUrl`/`ccimDesc` 반복으로 담아 provider가 문서 순서로 행을 복원한다. fixture 녹화에 keyless 공개
  endpoint를 1회 실호출했다(숭례문 28장; 코드 `A/F`·`B/F`·`C/F`·`D/F`; 호스트 `www.khs.go.kr`, `http` URL — https 200·
  http→https 302). 핀 `e1b346f` → `1dd6702`, provider 표면 manifest·provider-contract §12 갱신.
- 적재: 설정이 켜져 있으면 `fetch_krheritage_items`가 상세마다 `search.images`를 1콜 더 부르고(계수·재시도 경계 동일;
  재시도까지 실패하면 경고 후 그 장소만 이미지 없이 — 테스트용 이미지가 국가유산 적재 전체를 막지 않게), 변환은 대표
  이미지(`imageUrl`) 먼저 + 응답 문서 순서(중복 URL 한 번, 30장 상한)로 담는다. `file_sources` 업로드 경로는 타지 않는다
  (원본 URL 참조만, 호스트 제한은 소비자 몫). 켜진 적재는 `raw_data["images"]`에 받은 목록을 빈 목록까지 남기고(provider
  기본값이 빈 tuple이라 "받음/안 받음"을 설정에 묶었다 — 대표 이미지만 있는 장소도 켤 때 hash가 바뀐다), 끈 적재는 키가
  없다(옛 payload hash). 이름 상한은 모델(`_CutsLongText`, `truncated_fields`의 `unverified_images`)이 자른다(#1580 규칙).
  라이브러리 변환 기본값은 끔(`include_unverified_images=False`), 적재 asset이 설정을 넘긴다.
- 반영 시점: 국가유산 적재는 월 1회(`15 2 2 * *`) — 켜기·끄기의 저장값 반영은 `feature_place_krheritage_items_job` 수동 run.
  관리자·service-admin 상세는 저장값을 그대로 보인다(감춤은 공개 상세만, ADR 예외).
- 끄기: api가 공개 상세에서 즉시 빈 목록을 내고(읽기 투영, place ETag에 `unverified-images-off-v1` 판), 다음 국가유산
  적재가 저장값에서도 지운다. api·dagster 둘 다 같은 env를 받아야 한다 — Manager compose 배선은 끌 때 필요(기본 true라 켜는
  데는 불필요).
- 계약: OpenAPI user·admin 재생성(service 불변), admin·user-client types, user-client alias `UnverifiedPlaceImage`,
  openapi-diff·consumer-rollout pending 지문 재고정. 배포 순서는 `docs/integration-map.md`대로 Map 머지 → PinVi user·admin
  재vendor → pair 회전(다른 Map PR들과 한 회차).
- 규모: 켜진 뒤 첫 국가유산 적재(`feature_place_krheritage_items_job`)는 이미지가 있는 장소 전부의 payload hash가 바뀐다
  (장소 약 4,291건 재기록 + run당 이미지 API 약 4,300콜 — provider 기본 5 rps면 약 15분 추가).
- 시험: unit `test_place_visitor_info`(순서·대표 이미지·잘못된 URL·30장·스위치·raw), api `test_feature_visitor_info`
  (켜짐 공개·끔 즉시 감춤·ETag digest·기본값), dagster fetcher(기본 이미지 부착·끔 미호출·계수 1+2N), 기존 상세 계수·재시도·
  수집 추적 시험은 이미지를 끄고 그대로.

## 2026-11-29 — dedup refresh가 비교 동안 transaction을 쥐지 않게·정합성 보고가 dedup 실패에 끊기지 않게

- 증상: `consistency_dedup_refresh`가 11-24~28 5일 연속 FAILURE(`refresh_dedup_candidates` 4시도 모두 약 34분째
  `ConnectionDoesNotExistError`). 같은 5일 `ops.feature_consistency_reports`가 한 행도 안 쌓였다(마지막 11-23, F10 도입
  #1563 뒤 보고 0건).
- 원인 1: 쌍·sibling refresh가 읽기 → 순수 Python 비교(O(left×right)) → 큐 upsert를 **한 transaction**에 묶었다. 공용
  Postgres가 11-24 04:40Z 재기동하며 `idle_in_transaction_session_timeout=10min`(command line)이 걸렸고, 10분 넘는 비교
  동안 서버가 연결을 끊어 다음 문장(정본 키 해석 uuid `ANY` 조회)이 죽었다. schedule은 RUNNING, tick 정상.
- 원인 2: `run_consistency_check`(·`refresh_search_prominence`)가 `refresh_dedup_candidates` 출력에 의존해, 그 op가 재시도를
  다 쓰면 의존성 실패로 건너뛰어졌다.
- 수정: client가 읽기 transaction → (연결 없이) 비교 → 쓰기 transaction으로 나눈다. 쓰기 직전 활성·공개·유효가 아닌
  Feature가 든 후보는 버린다(`stale_dropped`, `list_dedup_eligible_feature_ids` — 읽기 SQL의 Feature 자격 조건과 같고 scope
  조건은 다시 보지 않는다). `run_consistency_check`는 dedup 출력 의존을 끊고 step 우선순위로 run의 첫 step이 된다(F4는 이번
  refresh 전 큐 상태). refresh op는 마지막 시도에서 scope 실패를 기록하고 나머지 scope를 계속 돈 뒤 정상 반환하고, 새
  `check_dedup_refresh_outcome` op가 run을 FAILURE로 만든다. 선형 겹침 쌍은 계산이 SQL 안이라 그대로 둔다.
- 적대 리뷰 반영: 결정적 실패 때 refresh 4시도가 약 2시간 반이라 보고를 그 뒤에 두면 3시간 상한에 잘릴 수 있어 독립 첫
  branch로 옮겼다. 보고 행에 dedup 상태를 남기는 일은 스키마 변경이라 `T-CONSISTENCY-DEDUP-STATUS`, 배포 확인은
  `T-DEDUP-REFRESH-DEPLOY`.
- 시험: 단위(사건 순서 — 비교 시 열린 transaction 0, stale 후보 제외, 후보 없으면 쓰기 transaction 없음), dagster 단위(그래프
  구조 — 보고 op 입력 0·첫 실행, 마지막 시도 계속·판정 op 실패, 앞 시도는 재raise), integration(비교 중 pool 대여 0·쓰기 직전
  숨긴 Feature 후보 버림).

## 2026-11-29 — TourAPI detailImage2 전량 실패(subImageYN)·상세 장부 건별 예약

- 증상(prod, 배포 07af97d9, 관광지 run 201d7f7f): `detailImage2`가 전부 `TourApiParseError('TourAPI response did not contain
  response.header')`(예: contentid=126508) → "연속 20회 실패 — 받은 0건까지만 쓴다", 로그 `images: 요청 900 · 수신 0 · 예산 900/900`.
  같은 run의 `detailIntro2`(898/900)·`detailWithTour2`(900/900)는 정상, `detailPetTour2` 403은 서비스키 미등록(별건).
- 원인(실측): n150 Map dagster code-server 컨테이너에서 provider 151ef90과 같은 파라미터로 1회 진단 호출 → HTTP 200,
  `{"responseTime":…,"resultCode":"10","resultMsg":"INVALID_REQUEST_PARAMETER_ERROR(subImageYN)"}`. provider `detail_images()`가
  TourAPI 4.0 v2에서 제거된 `subImageYN`을 기본으로 보냈고, v2 게이트웨이는 파라미터 오류를 `response.header` 봉투가 아닌
  최상위 평면 봉투로 돌려주는데 provider가 그 모양을 parse 오류로 뭉갰다.
- 수정(provider, python-visitkorea-api #24): `sub_image_yn` 인자 제거(`imageYN`만), v2 `detailImage2` operation schema에서
  `sub_image_yn` 제거, 평면 봉투를 결과 코드 표로 분류(10/11 request, 20/30 auth, 22 rate_limit, 01/02/04/05/99 server, 03 빈 페이지).
  Map: 핀 `151ef90` → `2e485ef`(provider PR 브랜치 커밋 — 머지 방식이 SHA를 바꾸면 머지 SHA로 재고정), surface manifest 재생성.
- 예산 낭비: `_tourapi_detail_ops`·`_attach_attraction_details`가 계획 전체를 run 시작 때 `reserve(op, len(plan))`로 한꺼번에
  예약해, 20건 만에 멈춘 images가 그날 900을 다 태웠다. fetcher에 `before_call` 훅을 두고 원천 호출 직전마다 장부에 한 건씩
  예약한다 — 호출했으나 실패한 건(쿼터 소모)은 남고, 멈춘 뒤 부르지 않은 몫은 예약되지 않아 같은 날 다음 run이 쓴다.
- 시험: provider — 실측 평면 봉투 fixture, 코드별 분류, 평면 03·평면 성공, `subImageYN` 미송신, schema. Map — fetcher
  `before_call`이 실제 송신 수만 셈(한도 응답 2건·연속 실패 20건), 멈춘 op의 미사용 예산이 장부에 남지 않고 다음 run이 씀,
  `detailCommon2` 경로도 건별.
- 적대 리뷰 2인 반영: 훅(장부 쓰기) 실패는 그 op을 멈추고 받은 데까지 돌려준다(fail-closed, 받은 상세는 버리지 않음).
  provider 실제 예외(평면 10→request, 30→auth, 22→rate_limit)를 Map 정지 로직에 통과시키는 시험. provider 후속 커밋
  `372b507`(웰니스 `detailImage` 포함 명시 표, hub 선거부, 정수 결과 코드, 33→auth)로 핀 재고정.
- 분류 변경의 부수 효과(의도): provider가 01·02·05와 평면 04·99를 `server`로 분류하므로 Map 목록 호출에서 이들이
  일시 오류(`TRANSIENT_FAILURE_KINDS`)로 run 안 재시도된다. 평면 22는 `rate_limit`이라 상세 op을 즉시 멈춘다.
- 고친 호출 실측: n150 code-server에서 `subImageYN` 없이 contentid=126508 1회 — `resultCode=0000`, item 10건, provider
  파싱 10건. 배포 확인: 2026-11-29 KST 장부 images=900은 이미 소진돼 당일 run은 `images: 요청 0`이 정상, 2026-11-30 04:45
  run부터 `수신 M > 0`.

## 2026-11-29 — 두루누비 걷기·자전거 코스 route(ADR-130 결정 13·14)

- 원천: TourAPI `Durunubi` `courseList`(175)·`routeList` + 코스별 GPX. n150 진단 1회(응답 모양만): 필드는 매뉴얼 v4.1과 같고
  소요시간은 `crsTotlRqrmHour`(분)다 — `python-visitkorea-api` typed 모델은 `crsTotlRti`를 읽어 늘 None이었다(라이브러리
  PR #25에서 수정, GPX `fetch_durunubi_gpx` 추가). GPX는 `www.durunubi.kr`의 GPX 1.1 `trk/trkseg/trkpt`+`ele`.
- 설계: ADR-128 코스 모델 재사용. route_type `walking_course`(기존 상수, 쓰던 원천 없음)·`cycling_course`(신설). 선 = GPX 점
  순서 그대로(조립 없음), 출발점 = 첫 점. 공개 출발/도착은 route_type이 아니라 `payload.course_direction='source_gpx'`로
  정한다(선이 한 줄일 때만) — 같은 `walking_course`가 다른 원천에서 방향 없이 올 수 있어서. 소요시간이 없으면 추정하지
  않는다(18분/km는 자전거에 틀린다). 선 길이가 원천 거리와 모순되면 ADR-128 결정 6 가드로 뺀다.
- 하루 장부: 목록 2호출만 예약(GPX는 data.go.kr가 아니라 세지 않음). 큐 runner는 장부가 없어 목록당 3쪽 상한으로만 묶인다.
- migration `467_tourapi_durunubi_dataset`(카탈로그 행만, 2026-12-01 최종 번호) — 고캠핑(466) 뒤. ADR-130 세 PR은
  번호 충돌을 피하려고 관광사진 → 고캠핑 → 두루누비 한 체인으로 쌓았다(번호는 머지 순서로 정한다).
- 공개 표면: `RouteSummaryOut` 설명만 바뀐다(필드·enum 변화 없음). 코스 소개문은 route payload라 공개되지 않는다(후속).

## 2026-11-29 — TourAPI 고캠핑 캠핑장 place dataset(ADR-130 결정 10~12)

- 원천: `GoCamping/basedList` 전량(3,133 = 1,000행 4호출, 2026-11-29 n150 실호출 1회로 모양 확인 — 값은 모두 문자열,
  필드명은 매뉴얼 v4.1과 같다). `python-visitkorea-api` hub의 원문 행을 그대로 쓴다(핀 변경 없음).
- 설계: dataset `tourapi_gocamping`(migration — 첫 판 460 뒤 463, 2026-12-01 최종
  `466_tourapi_gocamping_dataset`). 운영 중(`manageSttus=운영`)만 싣고, 분류는 `induty`로 0306 안에서 고른다. `visitor_info`
  `source="gocamping"`(소개·운영기간·휴장·부대시설·사이트 수·예약·문의·애완동물·오시는 길), **이미지 없음**(응답·포털에
  이용 조건이 없다 — fail-closed). dedup 쌍 4개(MOIS·MCST·KNPS·TourAPI 캠핑장).
- 장부: Dagster run은 asset이 직접 받으며 호출 직전마다 `gocamping` 장부에 1건 예약(소진이면 부르지 않고 실패). 큐 runner는
  장부가 없어 resource로 받고 페이지 상한 8만 묶는다(ADR-130 결정 1). kill switch `KOR_TRAVEL_MAP_TOURAPI_GOCAMPING_ENABLED`.
- 완전성: `totalCount` 없음·순회 중 변화·빈 목록·고유 수 부족이면 `TourApiGoCampingSnapshotIncomplete`(적재·은퇴 없음).
- 공개 계약: `VisitorInfoSource`에 `gocamping`(additive enum) — user·admin OpenAPI·두 types 재생성, 지문 재고정.
- 시험: unit `test_providers_tourapi_gocamping`(분류 10, 운영 필터, visitor_info, 이미지 없음, 중복·좌표·역지오),
  dagster `test_tourapi_gocamping`(페이지·훅 순서·장부 소진·불완전 4종·kill switch·큐 runner 경로).

## 2026-11-29 — TourAPI 부가 서비스(ADR-130) 1/3: 관광사진 → 장소 이미지 보강

- 배경: 소유자가 TourAPI 부가 서비스 셋(관광사진·고캠핑·두루누비)을 같은 data.go.kr 키에 활용신청했다. n150 Map
  code-server 안에서 서비스별 1회 진단 호출(키·URL 미출력): 셋 다 `resultCode 0000`, 관광사진 `galleryList1` 6,115·고캠핑
  `basedList` 3,133·두루누비 `courseList` 175. 값은 전부 문자열, 필드는 매뉴얼(관광사진 v4.2)과 같다. 두루누비 소요시간은
  `crsTotlRqrmHour`라 provider typed 모델(`crsTotlRti`)이 틀렸다(두루누비 PR에서 라이브러리 수정).
- 라이선스: 포털 본문이 관광사진을 "공공누리 1유형"이라 밝힌다(응답에는 이미지별 필드 없음). 고캠핑·두루누비는 메타데이터
  "이용허락범위 제한 없음"뿐이고 이미지 이용 조건이 없다 → 고캠핑 이미지는 fail-closed.
- 연결 필드 없음: `galContentId`는 갤러리 자체 id, `galContentTypeId`는 늘 17 — TourAPI 장소 contentid와 잇는 필드가 없다.
  그래서 제목 접기 키(검색과 같은 SQL) + 촬영장소 시도·시군구 + 모호성(후보 여럿이면 모두 300 m 안일 때만) + 인물 낱말
  제외로 매칭하고 근거 원문을 `match_evidence`에 남긴다(`gallery-title-region-v1`).
- 저장: Feature 밖 파생 표 `feature.place_gallery_images`(migration 465 — 최종 번호, `feature_search_prominence`와 같은 모양 — FK 없음,
  런타임 권한은 조정기). 원천 소유 `visitor_info`(ADR-126 개정 2)를 건드리지 않고 공개 상세가 `visitor_info.images` 뒤에
  잇는다. 원천 안내가 없으면 `source="tourapi_photo_gallery"` 안내를 만든다(OpenAPI enum 1값 추가). 갤러리가 있는 place만
  ETag에 갤러리 digest.
- 공용 기반(고캠핑·두루누비 PR이 같이 쓴다): ADR-130, 서비스별 kill switch(`KOR_TRAVEL_MAP_TOURAPI_*_ENABLED`)·하루 상한
  (`*_DAILY_BUDGET`, 기본 900), `tourapi_list_call_guard`(원천 호출 직전마다 ADR-126 장부에 1건 예약, #1581 건별 예약과 같은
  셈). 장부가 없는 큐 runner 실행은 막지 않고 fetcher run 페이지 상한으로 묶는다(목록 몇 쪽뿐이라 — ADR-130 결정 1).
- migration 번호: 처음 462(#1575의 461 뒤)였고, 2026-12-01 최종 465(#1589 462·#1587 463·#1588 464 뒤)로 재체인.
- 시험: unit(매칭 경계 — 지역·시군구·모호·좌표 없음·인물·상한·순서 무관, 행 파싱·출처·투영), API(투영·ETag·비-place
  미조회·깨진 저장 행), dagster(장부 실물 instance 왕복·소진 시 미호출·불완전·run 상한·kill switch·0건), integration
  (접기 키·지역·비공개 제외·전량 교체·근거 원문), alembic head-schema·migration graph 재생성.

## 2026-11-29 — 등산 코스 은퇴 경로 후속 5건(T-HIKE-COURSE-FOLLOWUP)

- 재리뷰 반영(2인): 철회 해제는 철회보다 늦은 관측만(source replay·옛 snapshot은 풀지 않음, D1·D3), 부재 철회는 다음
  snapshot 키(적재 못 한 retained 포함)에 있으면 해제(D2), 보호 판정은 활성 dataset만(R1), 남김 근거 로그는 이번 호출의
  entity key만 PK 조회(dataset 전체 스캔 제거). 461 잠금 서술(한 transaction이라 ACCESS EXCLUSIVE 유지)·롤백 불가
  (runtime preflight head 일치)·MOIS chunk 분할 의미 변화 정정. 배포 확인은 `T-HIKE-WITHDRAWAL-VERIFY`.

- (a) provider 은퇴를 집합 단위로: 묶음(1,000)마다 상태+proof 한 문장, 같은 `transition_feature_state`를 `executemany`,
  savepoint 하나. procedure·trigger 그대로라 전이 기록·provenance·`row_revision`이 행 단위와 같다(통합 시험이 같은
  transaction의 행 단위 결과와 열 단위 대조). 묶음 40001/40P01이면 그 묶음만 행 단위로 물러난다. 로컬 pg18 컨테이너 MOIS 3,000건 은퇴: 행 단위 52.3 s → 집합 5.1 s(약 10배, 같은 transaction·같은
  DB). prod 57k 약 13분이면 1분대 추정 — 재적재 run 로그로 확인한다.
- (b) 병합 master 보호: 은퇴 SQL은 **아직 주장하는(철회되지 않은)** 다른 primary가 남은 Feature를 내리지 않는다.
  철회를 entity에 영속(alembic 461 `source_entities.withdrawn_at`·`withdrawal_reason`, 모든 철회 경로가 기록, 다시 적재·
  재관측되면 해제)해 철회가 시차를 두고 와도(재인허가 병합·다른 dataset 순차·chunk 분할) master가 결국 내려간다. 남긴
  Feature는 지키는 entity와 함께 로그. 의미가 바뀐 경로: by-ids 은퇴를 쓰는 MOIS CLI Step C·concierge reject/tombstone·
  krheritage legacy·등산 구간 대체·여러 scope가 공유하는 notice Feature(예전엔 다른 primary가 있어도 내렸다). prod MOIS
  bulk 폐업(`license_record_is_promotable`→`_split_withdrawn`)은 원래 sole-source 판정이라 의미가 같다(적대 리뷰 정정).
- (c) 원천 0행이면 적재 전 `Failure`(커버리지 가드가 0에서 지나쳤다). 급감 가드는 두지 않음(ADR-128 개정 절).
- (d) 코스에 안 묶인 구간도 원천에서 사라지면 같은 transaction에서 부재 은퇴(`present_source_entity_ids`).
- (e) KNPS `knps_trails` 은퇴>0 run의 tracked finish·seal 통합 시험.
- ADR-128 개정(2026-11-29), alembic 461. 롤백 주의: (d)로 은퇴한 구간·(b)로 남긴 master는 코드 롤백으로 되돌아가지
  않는다 — 원천 재적재(provider reingest)나 관리자 `PATCH /state`로 복구. 적대 리뷰 2인: (b) 시차 철회 결함(중간) 반영,
  같은 묶음 앞 행이 뒤 행 revision을 바꾸는 fallback 실제 DB 시험 추가. 후속 `T-HIKE-SOURCE-SHRINK`·`T-HIKE-EMPTY-RUNBOOK`.

## 2026-11-29 — TourAPI 공공누리 제0유형 매핑 + 축제 이미지 제2·4·0유형(PinVi ADR-080 짝)

- 배경: PinVi 소유자 결정(2026-11-29 "상용서비스 예정없고, 0유형 허용") — PinVi가 제0·2·4유형 이미지를 표시한다(PinVi
  ADR-080, 상용화하면 2·4를 env로 다시 숨김). 표시 판단은 PinVi 몫이고 Map은 유형을 정확히 담기만 한다.
- 확인: `dto/visitor_info.py` `ContentLicense`·`kogl_license`는 0~4 모두 허용(변경·상업 허용 값은 유형에서 결정).
  관광지(`visitkorea_attractions._tourapi_images`)는 `Type1~4`를 담았지만 `Type0`(2026-01-28 공공누리 개편 신설)을 버렸고,
  축제(`visitkorea.festival_visitor_info`)는 저장 `license`를 이름(1·3)으로만 읽어 원천 코드 그대로 저장된 `Type2`·`Type4`·
  `Type0` 이미지를 버렸다.
- 수정: `tourapi_kogl_type()`(`Type0`~`Type4`, 그 밖은 fail-closed)을 관광지·축제가 함께 쓴다. 축제는 이름 → 코드 순으로
  읽는다(읽기 투영이라 재적재 없이 반영). 관광지 제0유형은 `visitor_info`가 적재 때 만들어지므로 다음 관광지 run부터.
  저장 모양·OpenAPI·migration 변경 없음. python-visitkorea-api `copyright_display_info`는 아직 Type1~4만 안다(Type0은
  "unknown"으로 보존) — Map은 그 표시 helper를 쓰지 않아 영향 없다.
- 시험: unit `test_tourapi_detail_ops`(Type0·2·4 담고 Type5 버림, 허용 값), `test_providers_visitkorea`(축제 이름·코드 5유형,
  모르는 값 버림).
- 축제 ETag 판: 축제 `visitor_info`는 읽기 투영이라 이미지 0·2·4가 더해지면 같은 `row_revision`에서 응답이 바뀐다 —
  `_EVENT_VISITOR_INFO_PROJECTION`을 `event-visitor-info-v3`으로 올렸다(#1580 v2 위). 판 문자열과 digest를 고정하는
  `test_event_projection_version_is_pinned`를 더했다(`_event_etag` helper는 같은 상수로 기대값을 계산해 판 미변경을 못 잡는다).
- Type0 근거 한계: **TourAPI가 실제로 `Type0`을 내는지는 확인하지 못했다**(python-visitkorea-api `display.py`도 Type1~4만
  안다). 매핑은 fail-closed라 무해해 유지한다 — 원천이 `Type0`을 내면 제0유형으로 담고 PinVi가 표시한다.
- 대소문자: Map은 원천 코드를 대소문자 그대로(`Type2`만) 읽고 `type2`는 버린다. PinVi 옛 평면 키 경로는 소문자로 접어
  읽는다(`type2`도 2) — Map이 싣는 값은 늘 `TypeN`이라 실제 차이는 없다.

## 2026-11-29 — 방문 안내(ADR-126) 후속 3건: 잘림 표시·override 원천 소유·신선도

- 잘림: provider 다섯 곳이 상한(8,000/2,000자)에서 몰래 잘랐다(`clean_text(limit=)`·국가유산·축제 슬라이스). 이제
  `clean_text`·provider는 자르지 않고 `PlaceVisitorInfo` wrap validator가 자르며 `truncated_fields`(칸 이름, 중첩은 묶음 이름)를
  남긴다. 중첩 모델은 비공개 표시(`was_truncated`)로 부모에 알린다. pydantic은 `__init__` 경로에서 wrap validator가 다른
  인스턴스를 돌려주는 것을 막으므로(경고 뒤 무시) 부모가 중첩 dict를 먼저 모델로 만들어 표시를 읽는다. 축제 투영 판 v2.
- override 고착: `place.facility_info` override 단위가 열 전체라 관리자 detail 수정(subtype 열 전부를 override로 남김) 한
  번에 방문 안내가 영원히 굳었다(ADR-126 결과에 적힌 성질). migration `460`이 두 루틴의 `facility_info` 대입 한 곳씩을
  바꿨다(459 본문 SHA 고정, 바늘 하나) — provider patch는 override가 있어도 `visitor_info`만 원천 값, override 작성은 운영자
  값의 `visitor_info`를 버리고 현재 값 유지. Python 경계는 operator 입력의 `visitor_info`를 422로 거부. 426 본문을 고정하던
  integration 시험 둘은 460 바늘을 얹어 비교(`tests/integration/_rev460.py`), author 본문 SHA 재고정.
- 신선도: 새로 받은 op에 `fetched_on`(KST)을 남기고 `freshness`(받은 날·받을 때 목록 수정 시각·지금과 다름)를 낸다. 나이
  만료는 두지 않는다(수정 시각이 같으면 원천과 같다). 서비스 목록에서 빠진 관광지의 무장애·반려동물 저장값은 버린다(목록을
  온전히 받은 run만, 빈 목록이면 버리지 않음).
- 계약: additive `truncated_fields`·`freshness`·`VisitorInfoFreshness` — user·admin OpenAPI·admin/user-client types 재생성,
  openapi-diff·consumer-rollout(T-VN-40 pending) 지문 재고정. head-schema·migration graph 재생성.
- 시험: unit(모델 자르기·표시·왕복·빈 판정, provider 잘림·신선도·목록 이탈, operator 거부), API(축제 잘림·저장 표시 노출),
  dagster(`fetched_on`), integration `test_visitor_info_provider_owned.py`(override 뒤 원천 갱신·삭제·DB 우회 입력·철회).
- 배포 뒤 확인은 `T-VISITOR-INFO-FOLLOWUP`.
- 적대 리뷰 2인 반영: (D1) 422가 PATCH에만 있어 `POST …/field-overrides`는 200이었고 `ops.feature_overrides.override_value`에
  운영자 `visitor_info`가 남았다 → 검사를 `author_admin_feature_field_overrides`(세 경로 공통)로 올리고, 460 author 분기도
  루프 전에 `p_values`의 그 키를 떼어 원장에 남지 않게(이중 방어). 공개 라우트 둘의 422 integration 시험. (문서) payload
  hash는 raw_data뿐이라 기존 행은 원천 변경·상세 재수신 전까지 `freshness`·`truncated_fields`가 비어 있다 — ADR·acceptance·
  공개 설명 정정. (배포 순서) Map 머지 → PinVi user+admin(pair) 재vendor → 회전. (잔여) 서비스 목록 완전성 빈틈은
  acceptance 항목. 460 timeout은 435·458 관례(min(기존, 상한), 끝에 복원)로.

## 2026-11-29 — TourAPI 상세 하루 장부가 실제 Dagster instance에서 동작하지 않던 회귀(ADR-126)

- 증상(prod, #1565 배포 뒤): 관광지·축제 상세를 한 건도 받지 않았다 — "호출 장부(instance KV)가 없어 받지 않는다",
  관광지 요청 0·예산 밖 16,371, 상세 op 넷도 요청 0. 배포 전에는 `detailCommon2`를 하루 600건씩 받았다. `kvs` 표에 장부 키 0개.
- 원인: `_DetailCallLedger.of`가 `run_storage.kvs_get`/`kvs_set`을 duck-typing으로 찾았다. Dagster 1.13.24에는 그 이름이 없고
  `DaemonCursorStorage.get_cursor_values`/`set_cursor_values`뿐이다(python:3.13 컨테이너 `inspect`로 확인). 그래서 늘
  "장부 없음" → fail-closed. 시험은 실물에 없는 `kvs_get`을 가진 가짜 KV를 써서 못 잡았다.
- 수정: 실물 `DagsterInstance`일 때만 `instance.daemon_cursor_storage`로 장부를 쓴다(타입이 붙어 이름이 바뀌면 mypy가 잡고,
  런타임에는 조용히 0건이 아니라 run 실패). 큐 runner의 직접 context(instance 없음)만 "장부 없음"이다.
- 원자성: `set_cursor_values`는 Postgres `ON CONFLICT DO UPDATE` upsert(덮어쓰기)라 예약은 read-modify-write다. 장부를 쓰는
  두 asset이 같은 `GEO_HEAVY_POOL`(limit 1·run 단위)이라 겹치지 않는다 — Map DB 원자 장부(migration·client 표면)는 pool이 이미
  배제한 경합을 위한 것이라 들이지 않았다. pool 공유는 시험으로 고정, pool 밖 caller가 생기면 옮긴다(ADR-126 개정 줄).
- 시험: 세 시험 파일의 가짜 KV를 실제 ephemeral instance로, 장부 왕복을 in-memory·sqlite instance로, duck-typed instance 무시,
  두 asset의 pool 공유. 같은 duck-typing 패턴(`mois_chunked_load`의 `get_run_record_by_id`·`get_runs`·`add_run_tags` 등)은
  1.13.24에 실존함을 확인 — 고칠 곳 없음.
- 적대 리뷰 2인: 머지 막는 결함 없음. 권장 반영 — `_attach_attraction_details`는 예산 0(step 재시도 등)이면 장부를 읽지 않고,
  ADR-126 개정에 같은 run 동시 materialize 경합·장부 행 무정리를 적었다.
- 배포 후 확인: (1) 다음 관광지 run 로그 `TourAPI 관광지 상세: 재사용 … · 요청 N · … · 예산 B`(N > 0, B ≤ 850)와
  `TourAPI 상세 {intro,images,pet,accessibility}: 요청 N · … · 예산 x/900`, 축제 run `TourAPI 축제 상세: … 요청 N`(≤ 50).
  "Dagster instance가 없는 실행이라 호출 장부가 없다"는 schedule run에 나오면 안 된다. (2) Dagster storage DB에서
  `SELECT key, value FROM kvs WHERE key LIKE 'kor_travel_map/tourapi_detail_calls/%' ORDER BY key;` — 오늘 KST 날짜 행이
  `common`·op마다 생기고 값이 그날 요청 합과 같다(같은 날 재실행은 남은 몫만 더한다). (3) 예약 RMW의 전제인 pool 상한:
  `SELECT concurrency_key, "limit", using_default_limit FROM concurrency_limits WHERE concurrency_key =
  'kor_travel_map.kor_travel_geo';`가 `limit = 1`(보통 `using_default_limit = true`, `default_limit: 1`)인지 확인한다.

## 2026-11-29 — tasks-acceptance 닫힌 절 10개 아카이브 분리(220 KiB 상한 여유 회복)

- `docs/tasks-acceptance.md`가 221,853 B로 상한(225,280 B, `docs/tasks-rule.md` §8)까지 약 3.4 KB만 남아, 닫힌 절 10개
  (`T-VN-KREX-TPS-FANOUT`·`T-VN-39-ECHO`·`T-VN-M05-EXECUTION-IDENTITY-V6`·`T-VN-M05-MAP-HEALTH-TRANSPORT`·
  `T-VN-M05-ROLE-CATALOG-RESET`·`T-GR-07`·`T-GR-08`·`T-TEST-PLANNER-INDEX`·`T-RECONCILE-RETRY`·`T-READ-12`)를
  `scripts/archive_task_ledger_section.py --apply`로 `docs/archive/`에 옮겼다. 매 이동 체크박스 다중집합 보존 검산 통과,
  221,853 → 203,303 B(여유 약 21.5 KB).
- 도구가 상대 링크로 거절한 닫힌 절(`T-VN-41F1D-D2`·`T-VN-H34`·`T-MAP-02`·`T-READ-01`·`T-READ-02`)과 fence 경계로 STOP인
  절은 두었다. journal(196,673 B)은 여유 28 KB라 분리하지 않았다.

## 2026-11-28 — 등산 코스 적재와 구간 은퇴를 한 transaction으로(완료 seal 불일치 수정)

- 증상: ADR-128(#1569) 뒤 `feature_route_krforest_mountain_trails_job`·`feature_geometry_knps_records`(knps_trails)가 구간
  은퇴가 있는 첫 run마다 child 완료에서 `provider load input changed before child completion`으로 실패(prod krforest
  57,033건·knps 609건 은퇴 run, 은퇴 0건인 재시도만 통과).
- 원인: 코스 적재 transaction 끝에서 잡은 seal 기대값(은퇴 전)을 run 결과로 넘기고, 구간 은퇴는 별도 transaction으로
  commit했다. 완료 seal은 입력 집합 해시(lifecycle·publication 포함)를 다시 계산하므로 어긋난다.
- 수정: `load_authoritative_feature_snapshot(superseded=SupersededSourceEntities(...))` — 코스 적재·코스 부재 은퇴·구간 은퇴·
  seal 캡처가 한 transaction. 은퇴 수는 `FeatureLoadResult.superseded_retired`. 은퇴 실패 시 코스도 rollback돼 중간 상태가
  없다. ADR-128 개정 절. sync 성공 기록 순서(완료 seal 전)는 다른 적재와 같은 기존 계약이라 그대로 둔다(PR 본문에 근거).
- 시험: integration(실제 asset→client→tracked finish·seal, 구간 3건 은퇴 → child done·receipt=결과 seal) — 수정 전
  assets.py로 돌리면 prod와 같은 CheckViolation으로 실패함을 확인. dagster 단위(snapshot 1회·superseded 전달·실패 시 sync 없음).
- 적대 리뷰 2인 반영: drop으로 싣지 못한 코스의 구간이 고아 은퇴되던 것을 막았다(`SupersededSourceEntities`를 코스→구간
  쌍으로, 적재 경로가 drop된 코스를 뺀다). ADR-128에 대량 은퇴 run의 fence 보유(약 33분)·운영 지침, 후속 5건은
  `T-HIKE-COURSE-FOLLOWUP`.

## 2026-11-28 — kor-travel-common 최신 채택(py 0.1.0.dev3·ui 0.2.8·tokens 0.1.9)

- Python 핀 f1faf56(dev2) → aefdc86(tag `py-v0.1.0.dev3`, common registry canonical ref와 같은 SHA). 추가분은
  `kortravelcommon.dagster_ops`(공용 Dagster 실행 상태·제어 계약)뿐이라 Map 코드 변경 없음.
- admin UI: common #98 catalog(73761c5)의 main pack(e131a1e, artifact SHA256 대조 일치)을 vendor하고 guard·common-ref를
  73761c5로 올렸다. 0.2.8은 수집 파이프라인 export 추가(additive), toast는 Map이 쓰지 않아 받지 않는다.

## 2026-11-28 — geo 연결 수립 즉시 거부(ConnectError)도 일시 장애로 다시 보낸다

- prod 등산로 적재(`feature_route_krforest_mountain_trails_job`)가 시도 1(96분, geo 호출 14,637건)·시도 2(3시간 8분,
  34,690건)를 각각 `ConnectError` **단 1건**으로 잃었다. 시도 3은 6시간 상한 안에 끝날 수 없어 취소했다. geo readyz는
  정상(pool 사용률 0)이었다.
- 기존 적재 재시도(`transient_attempts=3`)는 "연결 실패 = 호스트 다운 → 매 시도가 connect 상한만 기다린다"는 이유로
  `ConnectError`를 뺐다. 그러나 상한을 다 쓴 수립은 httpx에서 `ConnectTimeout`(별개 클래스)이고, `ConnectError`는 상한 안에
  실패로 끝난 수립(거부·경로 없음·DNS·TLS)이다. 이제 `ConnectError`는 **10 s·20 s** 뒤 다시 보내고(geo 재기동 하나를 넘기는
  30 s 창 — 2 s·4 s로는 재기동을 못 넘긴다), `ConnectTimeout`·`PoolTimeout`은 여전히 한 번에 끝낸다. 기본(API·admin,
  `transient_attempts=1`)은 그대로다. ADR-116 재시도 절에 개정 줄을 더했다(소유자 승인 범위 확대 — 보고).
- 원인이 미규명이다(예외 클래스명만 남았다). 그래서 다시 보낸 시도를 `GeoCallStats.retries`(`endpoint:원인`, 원인 =
  클래스명+errno 또는 상태 코드)로 세어 run 로그 요약·`geo_retries_total` metadata에 싣고, transport 실패 메시지에도
  errno를 붙였다(URL·키 없음). 재시도로 성공한 일시 장애가 더는 흔적 없이 사라지지 않는다.
- 적대 리뷰 2인(재시도 의미·httpx 계층 / 운영 부하·충분성): 결함 없음. 지적(주석 과장·ADR/settings 문구 drift·재시도
  가시성·6 s 창 부족)을 모두 반영했다.
- 시험: ConnectError 3회·ConnectTimeout/PoolTimeout 1회, 원인별 재시도 계수·errno·backoff 길이.

## 2026-11-28 — Common 수집 파이프라인 UI 적용

수집 파이프라인의 여섯 메뉴가 Common의 메뉴 정의를 사용한다. Dagster 실행 상세에서 공용 오류 로그 필터를 사용할 수 있다.

## 2026-11-27 — TourAPI 상세 op 점진 백필: 소개·이미지·반려동물·무장애 (ADR-126, PR 2/2)

- 원천: TourAPI `detailIntro2`(유형마다 접미사가 다른 이용시간·휴무·주차·주차요금·요금·할인·예약·문의·반려동물 한 줄),
  `detailImage2`(추가 이미지 + `cpyrhtDivCd`), `detailPetTour2`, 무장애 `KorWithService2/detailWithTour2`. 전부
  `python-visitkorea-api` 핀 `151ef90`에 있다(ADR-006 — wrapper 없음, hub `call("with", "detailWithTour2")`).
- op마다 하루 예산이 설정값이다(기본 900, env `KOR_TRAVEL_MAP_VISITKOREA_DETAIL_{INTRO,IMAGE,PET,ACCESSIBILITY}_DAILY_BUDGET`).
  받은 값은 `raw_data["tourapi_detail_ops"][op] = {modified_time, data}`(원천 키 중 쓰는 것만)로 남아 다음 run·replay가
  잇는다. 상세 없는 행의 raw_data는 이 기능 전과 같다(payload hash 불변).
- 우선순위: 새 읽기 `read_detail_priority_scores`(큐레이션 포함 +10, 검색 인지도 0~9) → 낡은 것 → 관광타입 12→14→28 →
  contentid. prod 읽기 전용(2026-11-27): TourAPI 18,894건 모두 인지도 ≥1, 큐레이션 포함 0건, 질의 1.5 s(Dagster 역할로
  읽기 가능). PinVi 여행 일정의 장소별 신호는 Map에 없다. 점수를 못 읽으면 경고 후 계속.
- 낡은 op 값은 다시 받을 때까지 보인다(그 op은 우선 다시 받는다). 한 op의 한도·인증 정지가 다른 op을 막지 않는다.
  replay·step 재시도는 받지 않는다. 기존 `detailCommon2`(overview) 경로는 건드리지 않았다(다른 에이전트가 채움률 11%
  원인 조사 중).
- 적대 리뷰 반영·조정(2026-11-27): 하루 상한을 **KST 날짜별 장부**(Dagster instance KV, 호출 전 예약 — 큐 runner·재실행·
  실패 run도 센다)로 지킨다. 무장애·반려동물은 그 서비스 `areaBasedList2` 목록에 든 contentid만 묻는다(목록 실패면 그 op만
  이번 run 쉼). current 원본은 한 번만 읽고 못 읽으면 멈춘다(fail-closed). op 첫 실패를 로그. TourAPI `overview`·대표 이미지도
  `visitor_info.description`·`images[0]`에 싣는다(평면 키는 기존 소비자용으로 유지) — 다음 run에 관광지 feature 대부분이
  한 번 갱신된다. `주차요금`은 `parking_fee`로 분리.
- overview 채움 조사(별건, PinVi #809) 요청 반영: `detailCommon2` run 예산 관광지 600→**850**·축제 300→**50**(축제는 새·수정
  하루 4~6건), 하루 상한 900 — 셋 다 env로 덮을 수 있다(`KOR_TRAVEL_MAP_VISITKOREA_DETAIL_COMMON_{DAILY,ATTRACTION,FESTIVAL}_BUDGET`,
  빈 값 = 코드 기본값). `detailCommon2`도 같은 날짜 장부를 쓴다. env는 Manager compose code-server에 배선(Manager PR).
- 축제: 공개 상세가 벗기는 `payload`의 소개·대표 이미지를 `visitor_info`로 typed 투영(읽기만, 저장 불변). 투영은
  `row_revision`을 바꾸지 않으므로 event ETag에 투영 판(`event-visitor-info-v1`)을 섞는다(배포 전 304 캐시 방지).
- 적대 리뷰 2차: 큐 runner의 직접 context(instance 없음)는 장부가 없어 상세를 받지 않는다(fail-closed). 반려동물 상세도
  목록과 같은 `KorPetTourService2`에서 받는다(활용신청·쿼터·contentid 일치). 서비스 목록은 제목순(`arrange=A`). 축제 소개는
  정리본 그대로(재정리 시 꺾쇠 소실). 휴양림 raw 새 키도 값이 있을 때만. 공개 `visitor_info` 설명에 축제 포함 → OpenAPI·
  types·계약 지문 재고정.
- 시험: unit `test_tourapi_detail_ops.py`(plan·merge·변환), dagster `test_visitkorea_detail_ops.py`(op별 필드·한도 독립·
  우선순위·replay/재시도 0·설정 예산), integration `test_place_visitor_info.py`(jsonb 왕복·current 원본 읽기·점수).

## 2026-11-27 — place 방문 안내 typed 모델 + 국가유산 설명문·박물관·휴양림 필드 + 공개 API typed (ADR-126, PR 1/2)

- 근거: 상세 콘텐츠 소스 조사(2026-11-27, 소유자 "권장안 대로" — 3·4·5순위). PinVi 상세에 이용시간·휴무·주차·요금·
  이미지·무장애·반려동물이 없었다. 국가유산 `SearchKindOpenapiDt` `content`는 Map이 이미 건마다 부르면서 버렸고, 박물관·
  휴양림 표준데이터의 관람시간·요금·소개·입장료·주요시설도 변환기가 버렸다.
- 설계: `dto.PlaceVisitorInfo`(typed, `extra="forbid"`)를 `facility_info["visitor_info"]`에 두고 `PlaceDetail` validator가
  검증·정규화한다 — DB 컬럼·protocol 함수·migration 불변. 원문 그대로(태그·공백만 정리). 이미지는 이미지마다
  `ContentLicense`(공공누리 0~4, 3·4는 `derivatives_allowed=false`), 유형 모르는 이미지는 담지 않는다.
- 국가유산: 설명문만 담는다(출처 "국가유산청, www.khs.go.kr"). 이미지 API `imageNuri`(`B/F`·`D/F`, 2026-11-27 실호출)의
  공공누리 대응을 국가유산청 문서로 확인하지 못해 이미지는 담지 않는다(fail-closed) — provider에도 typed `images()`가 없다.
- 박물관: 평일·공휴일 관람시간(`HH:MM` 한 줄 원문 — 요일 구간 `business_hours`로 바꾸지 않는다)·휴관·관람료(성인·청소년·
  어린이 숫자)·소개·교통·시설. 휴양림: 입장료·주요시설·수용인원·숙박 여부. 원천 필드는 `raw_data`에 이름 그대로(replay).
- 공개 API: `GET /v1/features/{id}`에 `visitor_info: PlaceVisitorInfo | null`, 같은 값은 `detail.facility_info`에서 뺀다.
  OpenAPI 재생성 + admin frontend·user-client types 재생성. TourAPI 상세 op 백필은 PR 2/2.
- 시험: `tests/unit/test_place_visitor_info.py`(DTO·국가유산), 박물관·휴양림 변환, API `test_feature_visitor_info.py`.
- 적대 리뷰 2인(데이터·라이선스 / API 계약) 1차 반영: 박물관 raw의 새 키는 값이 있을 때만(옛 원본 replay hash 유지 —
  아니면 다음 월간 fetch까지 `ReplayPayloadDrift`), "없음"은 자리표시로 지우지 않음(연중무휴·주차 없음), 국가유산 설명문은
  provider 정리본 그대로(재정리하면 `<삼국유사>` 꺾쇠 소실), 금액 칸 전부 0 + 요금 원문이면 숫자 버림, `00:00~00:00`·`24:xx`
  시각 거름, `ContentLicense.kogl_type` 필수(이미지 전용), `pet_allowed`→`pet_note`, `parking_fee` 분리, 관리자 ETL fixture
  dataclass에 새 필드, user-client alias export, openapi-diff baseline·T-VN-40 pending receipt 지문 재고정(pending 유지),
  공통 정리 함수는 `core/visitor_text.py`로.

## 2026-11-27 — 등산로 구간을 코스로 묶는다(ADR-128)

- 근거(prod 읽기 전용): route 57,690건 = 산림청 등산로 57,047 + KNPS 617 + 둘레길 26, 거리·소요시간·난이도·시종점 이름 0%.
  한 행은 구간이다(산림청 중앙 233 m). 그런데 원천 raw에는 산림청 `PMNTN_LT`(km, geometry와 비율 1.000)·`PMNTN_UPPL`/`GODN`
  (분)·`PMNTN_DFFL`(쉬움/중간/어려움)·`MNTN_CODE`·`PMNTN_NM`, KNPS `코스ID`·`탐방코스(한글)`·`시작점_ID`/`종점_ID`·거리·
  가는/오는시간·난이도(척도 문서 없음)가 있었다 — 변환이 버렸다.
- 구현: `core.route_course`(10 m snap → union/linemerge → 50 m 미만 지선 제거 → path/loop/network, 본선 우선·정점 순서 =
  진행 방향), `providers._route_course`(코스 bundle, `coord`=출발점), `mountain_trail_courses_to_bundles`(산·노선명 연결 성분,
  출발 = 산 구간망 중심에서 가장 먼 말단), `knps_trail_courses_to_bundles`(공원사무소·코스명, 출발 = 노드 그래프 시작),
  Dagster 두 자산이 코스를 싣고 구간을 은퇴. 공개 목록·상세에 `route` 요약(`length_m`·`duration_minutes`·`duration_basis`·
  `difficulty`·`shape`·`start`/`end`). 구간 route 변환도 원천 거리·상행·난이도를 싣는다.
- 함께 고친 결함: field ledger가 `Decimal`을 JSON 문자열로 써 numeric field(`route.total_distance_meters`·
  `area.area_square_meters`)가 처음 non-null이 되는 순간 `base JSON value does not match registry type`으로 적재가 죽었다.
- 발견: KNPS 8구간 geometry가 원천 거리의 수십~수백 배(공원 전체를 훑는 단일 선) → 가드로 코스 선에서 뺐다
  (`T-KNPS-TRAIL-GEOM`). 둘레길 DBF는 원천에서 이중 인코딩·바이트 유실이라 이름 복구 불가.
- 실측(prod 원천 전량 → provider 함수): 산림청 14,252코스(p50 1.0 km, ≥1 km 50%), KNPS 186코스(p50 3.3 km). migration 없음,
  OpenAPI(user·admin) 추가만.
- 다음: `T-HIKE-COURSE`(운영 재적재), PinVi 일정 추가 PR.

## 2026-11-27 — 공개 containing-areas API(이 장소는 어느 국립공원·보호지역 안인가)

- `GET /v1/features/{feature_id}/containing-areas`·`GET /v1/features/containing-areas?lon&lat` — `contained-features`의
  역방향. `feature.feature_areas` 부분 GiST(`public_ready`) + `&&` + `ST_Covers`(4326, `ST_Transform` 없음), 작은 면 먼저,
  `area_kind` 반복 필터, `page_size` 1~50, area 자신 제외, 공개 membership은 `public_features` 조인. 공개 상세에 `area_kind`·
  `route_type` 사본 필드.
- OpenAPI user·full 재생성(service 불변), admin·user-client 타입 재생성, openapi-diff baseline·consumer-rollout pending receipt 갱신.
- 시험: 통합(중첩 정렬·종류 필터·자기 제외·경계 점·바깥 점·은퇴 면 제외·EXPLAIN GiST 사용/변환 없음), 라우터(대표점 전달·
  좌표 없음 422·범위/종류/상한 422·상세 typed 필드). 데이터 정확성은 앞 PR(국립공원 경계 재원천화)의 재적재가 전제다 —
  재적재 전 prod에선 버퍼 면(공식의 2~4.8배)을 그대로 답한다.

## 2026-11-27 — 국립공원 경계 재원천화(3 km 버퍼 → 한국보호지역 국립공원 행)·면 수리

- 근거: prod 읽기 전용 감사 — `national_park` 21건이 공식 면적의 2~4.8배(북한산 240.9 km² vs 76.9, 경주 659.6 vs 136.6·한
  덩어리, 지리산 978.3 vs 483.0), 23곳 중 한려해상·태안해안 없음, `protected_area` 401건 중 14건 `Ring Self-intersection`.
- 원인(원천): 15017313 ZIP 레이어가 `공원경계버퍼/BSI_NPK_BBNDR`이고 `.shp.xml` 처리 이력이 `Buffer … "3 Kilometers" FULL
  ROUND`다. 파싱(투영·ring·hole)은 정확했다 — 원본 면적이 저장 면적과 같다. 누락 2곳은 centroid가 바다라 역지오가 법정동을
  못 줘 strict 검증에서 빠졌다(prod geo 실측).
- 수정: knps-api PR#22(핀 `59fb5b0`) — 한국보호지역 SHP `.cpg` UTF-8, source_id `WDPA_PID`, 이름 `ORIG_NAME`, 공원경계가 버퍼임을
  카탈로그에 명시. Map — `knps_park_boundaries`에 `unloaded_reason`(돌리면 빈 snapshot으로 버퍼 면 은퇴), 국립공원은
  `knps_protected_areas`의 `DESIG_ENG='National Park'` 22행 + 2023-12-31 승격 팔공산(2016 스냅샷의 도립공원 행,
  `KNPS_NATIONAL_PARK_PROMOTIONS`)을 `national_park`/`01020101`로 싣는다. 국립공원 행만 역지오 후보점(centroid →
  representative_point → part별 → 바깥 ring 꼭짓점, `core.geometry.area_anchor_points`)을 차례로 묻고 첫 법정동 점을 대표점으로
  쓴다(일반 보호지역은 centroid 1회 — 해상 보호구역이 빈 답 가드를 넘지 않게). 면은 `normalize_geometry`에서 `make_valid` 후
  면 조각만 남긴다(`repair_area_geometry`, valid 입력은 그대로). KNPS area dataset 적재는 snapshot 부재 은퇴를 켠다.
- 검증: 실제 포털 파일 두 개 → 일회용 PostGIS(alembic head) 재적재 — 국립공원 23곳 공식 면적 대비 0.948~1.036(오대산 최소·한려해상
  최대), 경주 9 part, 버퍼 23건 retired, active 면 invalid 0, 팔공산은 보호지역에서 빠짐. prod geo로 해상 3곳 후보점 실측(태안 첫
  ring 꼭짓점, 다도해 ring 꼭짓점, 한려해상 representative_point). 보호지역 source_id가 행 hash → WDPA id로 바뀌므로 재적재 시
  옛 보호지역 feature는 snapshot 부재로 은퇴하고 새 id로 다시 선다(설계 우선 — 서비스 전).
- 적대 리뷰 2인 반영: `make_valid(method="structure")`(기본 linework는 겹친 곳을 구멍으로 만든다 — shapely 하한 2.1),
  국립공원 후보점 순회를 변환 밖 `knps_national_park_anchors`로(변환 안에서 돌면 ADR-116 재사용 pass 0이 행 좌표 밖을 물어
  dataset 재사용이 꺼졌다), 싣는 area dataset의 bundle 0건은 은퇴 전 실패, drop 행은 snapshot 부재 은퇴에서 제외
  (`retained_source_entity_ids` — etl 공통, drop→은퇴→재활성 flap 방지). 통합 시험: 버퍼 적재→보호지역→버퍼 빈 snapshot 은퇴→0건 거부.
  drop 행 제외는 의도적으로 etl 공통이다 — TourAPI 관광지·축제 등 drop+retire dataset도 이제 drop 행을 은퇴시키지 않는다(계속
  drop되는 행은 옛 버전이 active로 남는다 — 그 수는 각 asset의 미해석 상한이 묶는다). 잔여: 0건 가드만 있고 직전 active 대비
  감소율 하한은 없다(1건만 남는 붕괴는 못 막음), 국립공원 후보점 사전 조회는 재사용 없이 run마다 23곳을 live로 묻는다(소량).
- 재적재 순서(배포 뒤 소유자): `knps_protected_areas` 먼저(admin "지금 실행" 또는 provider_dataset 큐 요청) → 확인 게이트
  (active national_park 23·invalid 0·drop 목록에 국립공원 없음) → `knps_park_boundaries`는 **provider_dataset 큐 요청**으로
  (schedule이 없어졌고 tag 없는 launchpad run은 commit 뒤 membership 기록에서 red가 된다). OpenAPI·migration 없음.

## 2026-11-27 — 휴게소 먹거리(한국도로공사 메뉴) — 휴게소·고속도로 주유소 상세 (ADR-127)

- 소유자 승인 계획(조사 보고서 2순위, LLM 없음): transport가 KREX 0615(휴게소 코드·상하행)·0502(메뉴)를 하루 한 번 수집해
  `rest-area-food` export로 낸다(transport 2026-11-27, python-krex-api #21). Map은 그것을 받아
  - 휴게소 ↔ KREX 표준 코드를 정규화 이름으로 잇는다(`providers.rest_area_food`). **운영 215곳 모두 연결**(정확 213 + 0615·0502
    코드가 갈린 함양 상하행 2곳 합침), 메뉴가 붙는 곳 213곳. 좌표는 쓰지 않는다(0124 좌표가 290 km 어긋난 행).
  - 메뉴를 결정적으로 요약해(대표·프리미엄·추천, 가격 최저·중앙·최고, 여름·겨울 메뉴, 기준일) 새 Valkey 데이터셋
    `transport.rest_area_food`에 싣고(`transport_state_rest_area_food`, 매일 05:07, 코드 기본 STOPPED),
    `/v1/service/transport/rest-areas/{id}`(`food`)·`/fuel-stations/{id}`(`rest_area_food`)가 준다.
  - 오피넷 주유소 ↔ 휴게소 짝은 적재 job이 주유소 export까지 받아 전체를 한 번에 정하고 일대일로 다듬는다(lookup 키).
    **운영 242곳 중 자동 204곳(84.3%)**, 검토 38곳은 `GET /v1/ops/rest-area-food/review`(operator)에만. 적대 리뷰가 찾은 1차
    규칙의 오짝 6건((상)/(하) 기준 차이 2, 휴게소 지명이 든 근처 일반 주유소 4)은 모두 검토로 내려갔다.
  - PG 휴게소 place는 `facility_info.ex_link`(코드·노선·상하행·근거)와 비어 있던 `highway_name`·`direction`을 채운다.
    PG 적재는 먹거리 export가 없으면 실패한다(출렁임 방지).
- `RestAreaState` 모양은 그대로(키 스키마 버전 유지). OpenAPI(admin·service) 갱신, migration 없음.
