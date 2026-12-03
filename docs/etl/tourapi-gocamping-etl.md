# TourAPI 고캠핑 → 캠핑장 place ETL

> 결정의 원문은 [tourapi-extra-services.md](tourapi-extra-services.md)(종전 ADR-130) 결정 1~4·10~12다 — 2026-12-01 기준
> 기록이라 더 고치지 않는다. 고캠핑 적재 규칙·스펙의 현행 정본은 이 문서이고, 바꿀 때는 이 문서를 고친다.

## 원천

- 한국관광공사 "고캠핑 정보 조회서비스_GW"(공공데이터포털 15101933), `B551011/GoCamping/basedList`.
  활용가이드 v4.1(`api.visitkorea.or.kr` 매뉴얼 zip `1704160387374`).
- `python-visitkorea-api` `TourApiHubClient.call("gocamping", "basedList", page_no=…, num_of_rows=1000)` — 원문 행
  dict(값은 모두 문자열, 2026-11-29 실호출). Map에 adapter 없음(ADR-006). 2026-11-29 운영 키 3,133건 = 4호출.
- 서비스키 `KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY`(그 키에 15101933 활용신청 필요). 개발계정 하루 1,000.

## 받기 — `fetch_tourapi_gocamping_sites`

- 1,000행 페이지, run 페이지 상한 8(`TOURAPI_GOCAMPING_MAX_PAGES`). `before_call` 훅이 원천 호출(재시도 포함) **직전마다**
  불린다.
- 완전성(실패 = `TourApiGoCampingSnapshotIncomplete`, 적재·은퇴 없음): 응답에 `totalCount`가 있다 · 페이지마다 같다 ·
  목록이 비지 않았다 · 고유 `contentId` 수 ≥ 선언 수.

## 하루 장부·kill switch

- Dagster run(schedule·수동 launch)은 asset이 직접 받는다. 훅 = `tourapi_list_call_guard(context, "gocamping", daily)` —
  ADR-126 장부(`kor_travel_map/tourapi_detail_calls/gocamping/<KST 날짜>`)에 한 건씩 예약, 남은 몫이 없으면 부르지 않고
  run 실패. 하루 상한 env `KOR_TRAVEL_MAP_TOURAPI_GOCAMPING_DAILY_BUDGET`(기본 900).
- 큐 runner(장부 없는 직접 context)는 records resource `tourapi_gocamping`으로 받고 페이지 상한만 묶는다(경고 로그).
- `KOR_TRAVEL_MAP_TOURAPI_GOCAMPING_ENABLED=false`면 원천을 부르기 전에 실패(저장값 그대로).

## 변환 — `providers/tourapi_gocamping.py`

| 항목 | 값 |
|---|---|
| dataset / provider | `tourapi_gocamping` / `python-visitkorea-api` |
| source_entity_type / 자연키 | `gocamping_site` / `contentId` |
| 이름·좌표 | `facltNm` · `mapX`(경도)/`mapY`(위도) WGS84 |
| 주소 | `addr1`(도로명 꼴이면 도로명, 아니면 지번) + 역지오코딩 법정동, `zipcode` 5자리 |
| 분류 | `induty`: 일반야영장 `03060000` · 자동차야영장 `03060100` · 글램핑 `03060201` · 카라반 `03060202` · 글램핑+카라반 `03060200` · 그 밖 조합/빈 값 `03060000` |
| 적재 조건 | `manageSttus`가 `운영`·`휴장`(휴장은 은퇴가 아니다 — 결정 10 개정). 폐업·빈 값·모르는 값은 snapshot에서 빠져 은퇴 |
| `raw_data` | 원문 행 전체(`firstImageUrl` 포함) |
| `facility_info` | `gocamping_content_id`·`manage_status`(원문 `운영`·`휴장`)·`induty`·`location_class`(`lctCl`)·`address_detail`·`homepage_url`·`reservation_url`·`attribution`·`modified_time` |

`visitor_info`(`source="gocamping"`, 출처 `한국관광공사 고캠핑`, 기준일 = `modifiedtime` 날짜, 이름표만 붙인 원문):

| 칸 | 원천 |
|---|---|
| `description` | `intro`, 없으면 `lineIntro` |
| `usage_hours` | `운영기간: {operPdCl} · 운영일: {operDeCl}` |
| `rest_days` | 휴장이면 `현재 휴장` · `휴장기간 {hvofBgnde} ~ {hvofEnddle}` |
| `facilities` | `부대시설: {sbrsCl}` · `부대시설 기타: {sbrsEtc}` · `주변 이용 가능 시설: {posblFcltyCl}` |
| `capacity` | 사이트 수(일반야영장·자동차야영장·글램핑·카라반·개인 카라반, 0 제외) |
| `reservation` | `resveCl` · `resveUrl` |
| `inquiry` / `transport` | `tel` / `direction` |
| `pet_note` | `애완동물 출입: {animalCmgCl}` |
| `accommodation_available` | 늘 `true` |
| `images` | **없음** — 응답·포털에 이용 조건이 없다(fail-closed, ADR-126 결정 4) |

## 적재·dedup·schedule

- `feature_place_tourapi_gocamping`(pool `GEO_HEAVY_POOL`) → `retire_absent_from_snapshot`, 주소 검증 `drop`(법정동 미해석이
  `max(15, 1%)`을 넘으면 은퇴 전에 실패). 0행·변환 0건도 은퇴 전에 실패.
- **급감 가드**(ADR-130 결정 3): 부재 은퇴가 직전 집합(은퇴 + snapshot)의 20%를 넘으면 적재째 되감고 실패한다. 원천이 진짜로
  줄었으면 그 run만 run tag `kor_travel_map.allow_snapshot_shrink=true`.
- kill switch·장부 소진·인증 실패(403)·쿼터·급감은 step 재시도 없이 실패(`allow_retries=False`).
- job `feature_place_tourapi_gocamping_job`, schedule `feature_place_tourapi_gocamping_weekly_schedule`(월 05:15 KST,
  `STOPPED`로 생김 — ADR-133 배포 뒤 첫 수동 run을 확인하고 켠다). dataset 카탈로그는 migration `tourapi_gocamping_dataset`
  revision(번호는 머지 순서로 정해진다).
- dedup 쌍(`dagster/maintenance.py`): 고캠핑 ↔ MOIS·MCST·KNPS 캠핑장(0306)·TourAPI 관광지 캠핑장. master는 원천
  우선순위(MOIS 야영장업 50 > KNPS 45 > TourAPI 30 > MCST 20). 범주는 **0306 단위**로 비교한다
  (`core.scoring.DEDUP_CATEGORY_FAMILIES` — 고캠핑 `03060000`과 MOIS·KNPS `03060100`이 같은 범주), 같은 범주라 이름만
  같아도 0.65가 되므로 반경 300 m(`max_distance_m`)로 끊는다(TourAPI 레포츠 캠핑장 쌍도 같다).
