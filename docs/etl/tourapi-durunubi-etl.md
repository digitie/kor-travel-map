# 두루누비 걷기·자전거 코스 ETL (ADR-130 결정 13·14)

> 결정의 원문은 [tourapi-extra-services.md](tourapi-extra-services.md)(종전 ADR-130) 결정 13·14다 — 2026-12-01 기준 기록이라
> 더 고치지 않는다. 두루누비 코스 적재 규칙·스펙의 현행 정본은 이 문서이고, 바꿀 때는 이 문서를 고친다.

- 원천: 한국관광공사 두루누비 정보 서비스(`B551011/Durunubi`, 공공데이터포털 15101974). `courseList`(코스, 2026-11-29
  175건) + `routeList`(길 — "남파랑길" 같은 길 이름·소개) + 코스별 GPX(`gpxpath`, `https://www.durunubi.kr/…`, GPX 1.1).
- dataset: `python-visitkorea-api` / `tourapi_durunubi_courses` (migration `tourapi_durunubi_dataset` revision — 번호는
  머지 순서로 정해진다).
- job/asset: `feature_route_tourapi_durunubi_courses_job` / `feature_route_tourapi_durunubi_courses`(pool `GEO_HEAVY_POOL`),
  schedule `feature_route_tourapi_durunubi_courses_monthly_schedule`(매월 6일 05:35 KST — 04:45는 관광지 매일 적재와 겹쳐
  비켰다, 기본 STOPPED), run 상한 1시간(`hard_runtime_seconds` — pool 안 적재라 freshness 상한과 다른 칸).

## 흐름

1. kill switch `KOR_TRAVEL_MAP_TOURAPI_DURUNUBI_ENABLED`(기본 true) — false면 원천을 부르기 전에 `Failure`(재시도 없음 —
   장부 소진·인증 실패(403)·쿼터·급감도 `allow_retries=False`).
2. 목록 2개(1,000행 페이지, 목록당 최대 3쪽). Dagster run은 호출 **직전마다** 하루 장부에 1건 예약한다
   (`kor_travel_map/tourapi_detail_calls/durunubi/<KST 날짜>`, 상한 `KOR_TRAVEL_MAP_TOURAPI_DURUNUBI_DAILY_BUDGET`, 기본 900).
   큐 runner(장부 없음)는 페이지 상한으로만 묶인다. 원문 `totalCount`가 있고(없으면 불완전), 페이지마다 같고, 고유 id
   수 = 선언 수여야 완전하다.
3. GPX: `visitkorea.fetch_durunubi_gpx`(https·`durunubi.kr` 호스트만, redirect 거부, 5 MiB 상한) 동시 2개, 파일마다 60초
   상한(`asyncio.wait_for`). data.go.kr 호출이 아니라 장부에 세지 않는다. 실패한 코스는 선 없이(`gpx_failed`) 넘겨 **유지**하고
   (아래 5), 실패가 10%를 넘으면 run 실패(적재·은퇴 없음).
4. 변환(`providers/tourapi_durunubi.py`): 코스 1건 = route Feature 1건.

| 원천 | Map |
|---|---|
| `crsIdx` | natural key(`make_feature_id(bjd_code=None, kind=route, …)`), source_entity_type `durunubi_course` |
| `crsKorNm` | 이름 |
| `brdDiv` DNWW / DNBW | `route_type` `walking_course`(분류 01080500 트레킹·둘레길, 아이콘 park) / `cycling_course`(01080000 액티비티, bicycle) |
| GPX `trkpt` 순서 | `geom`(2D). 세그먼트 틈 ≤ 50 m면 한 선, 아니면 MULTILINESTRING. `coord` = 첫 점(출발점) |
| 선 측지 길이 | `total_distance_meters`. `crsDstnc`(km)는 `payload.source_distance_m`. 모순(3배와 +500 m 초과)이면 싣지 않음 |
| `crsTotlRqrmHour`(분) | `expected_duration_minutes`, `payload.duration_basis='source'`. 없으면 비움(추정하지 않음). 분/km가 걷기 5~60·자전거 1~20 밖이면 싣지 않고 `payload.source_duration_rejected` |
| `crsLevel` 1/2/3 | `difficulty` easy/moderate/hard |
| `crsCycle` 순환형/비순환형 | `payload.course_shape` loop/path(`shape_basis='source'`; 없으면 선 시종점 100 m 판정 `geometry`) |
| (선이 한 줄일 때) | `payload.course_direction='source_gpx'` → 공개 route 요약에 출발/도착 |
| `routeList.themeNm` | `payload.route_name` |
| 원문 | `raw_data.course`·`raw_data.route` 원문, `raw_data.gpx`(점·세그먼트 수, bbox, 좌표 sha256, GPX 이름) — GPX 본문은 저장하지 않음 |

5. 역지오: 출발점, 법정동이 없으면 선 중간점(좌표는 출발점 그대로). 적재: `retire_absent_from_snapshot` — **원천 목록에서
   빠진** 코스만 은퇴한다. 목록에 있지만 이번에 bundle을 못 만든 코스(GPX 실패·거리 모순)는 `retained_source_entity_ids`로
   넘겨 기존 Feature를 유지한다. 부재 은퇴가 직전(은퇴 + snapshot)의 20%를 넘으면 급감 가드가 적재째 되감는다(override:
   run tag `kor_travel_map.allow_snapshot_shrink=true`).

## 공개 표면

- `RouteSummaryOut`(목록·상세의 `route`): `route_type`·`length_m`·`duration_minutes`·`duration_basis`·`difficulty`·`shape`·
  `start`/`end`. 출발/도착은 `hiking_course` 또는 `payload.course_direction='source_gpx'`인 route에만 낸다
  (`infra/route_summary_repo.py`) — route_type만으로 정하지 않는다(같은 `walking_course`가 다른 원천에서 방향 없이 올 수 있다).
- 코스 소개(`crsSummary`·`crsContents`)·관광 포인트·여행자정보·길 소개(`linemsg`·`themedescs`)는 `raw_data`에만 있다. route
  `payload`는 공개 표면에서 벗겨진다(T-VN-05) — 공개하려면 route용 typed 안내 필드가 필요하다(후속).

## 배포 뒤

1. 이미지 회전(alembic `tourapi_durunubi_dataset` 자동 적용) → Dagster에서 `feature_route_tourapi_durunubi_courses_job` 수동
   실행 1회.
2. 확인: run 로그 "두루누비 코스: 원천 N건 → 적재 M건, 유지 K건", 장부 `durunubi` 2건, 공개 `GET /v1/features?bbox=…`의 `route`
   요약(출발/도착·소요시간·난이도). 괜찮으면 schedule을 켠다.
