# TourAPI 부가 서비스 3종(관광사진·고캠핑·두루누비)을 원천으로 붙인다

> 이 문서는 종전 **ADR-130**이다. ADR 기준(시스템 전반에 걸치고 되돌리기 어려운 아키텍처 결정)에 들지 않는 기능·원천 단위의 설계 결정이라 2026-12-01에 ADR 목록에서 이 문서로 옮겼다.
> 본문은 원문 그대로이며 `결정 N`·`§N` 번호와 절 제목도 그대로다 — 코드·문서의 `ADR-130 …` 인용은 이 문서를 가리킨다. 본문의 "이 ADR"은 이 문서를 뜻하고, 상태 표기는 옮길 당시의 기록이다.
> 옮겼다고 결정의 효력이 바뀌지는 않는다. 이 문서는 옮긴 날 기준 기록이며 더 고치지 않는다 — 규칙·스펙의 현행 정본은 [tourapi-photo-gallery-etl.md](tourapi-photo-gallery-etl.md)·[tourapi-gocamping-etl.md](tourapi-gocamping-etl.md)·[tourapi-durunubi-etl.md](tourapi-durunubi-etl.md)이고 변경도 거기에 쓴다.

- 상태: proposed (2026-11-29, 서비스별 구현 PR과 함께. 배포 뒤 서비스마다 첫 run의 수신 수·매칭/적재 수를
  실측하면 accepted)
- 날짜: 2026-11-29
- 결정자: Claude(설계·구현), 소유자 지시(세 서비스 활용신청 완료, 내부 테스트 단계·비상업)
- 관계: ADR-006(provider public client 직접 사용)·ADR-044(로컬 우선 조회)·ADR-034(provider 단계·dedup)·
  ADR-126(`PlaceVisitorInfo`·TourAPI 하루 장부)·ADR-128(코스 route 모델)을 그대로 따른다.
  서비스마다 PR이 따로다 — 관광사진(이 ADR과 공용 장부·설정), 고캠핑, 두루누비(+ `python-visitkorea-api` PR).

- **의존(머지 순서): ADR-133**(대표 원천만 base 필드를 쓰고 보조 원천은 따로 보존 — 원천↔원천 base field 마지막 쓰기
  승리 결함의 근본 수정)이 먼저 머지된다. 관광사진은 그 설계의 "보조 원천" 갈래다: Feature base 필드·원천 소유
  `visitor_info`를 쓰지 않고 Feature 밖 파생 표(`place_gallery_images`)에만 남기며 공개 읽기에서 대표 원천 안내 **뒤에**
  잇는다(결정 7·8). 고캠핑은 일반 place 원천이라 dedup 병합(결정 12)에서 대표가 아니면 ADR-133 규칙대로 base를 쓰지
  않는다 — 이 ADR은 그 규칙을 바꾸지 않는다. 두루누비 코스는 어떤 dedup·선형 겹침 쌍에도 들지 않는다(병합 없음).
  번호는 병행 PR 조정으로 129 → 130(2026-11-29, 129 해수욕장·131 위키백과·132 표준데이터·133 대표 원천 base).

## 컨텍스트

- 한국관광공사 TourAPI의 부가 서비스 셋을 같은 data.go.kr 서비스키에 활용신청했다(2026-11-29 n150 실호출 1회씩:
  모두 HTTP 200·`resultCode 0000`. 관광사진 `PhotoGalleryService1/galleryList1` totalCount 6,115, 고캠핑
  `GoCamping/basedList` 3,133, 두루누비 `Durunubi/courseList` 175). 개발계정 한도는 **서비스마다** 하루 1,000이다.
- `python-visitkorea-api`(핀 `151ef90`)는 세 서비스를 이미 `TourApiHubClient.call(service, operation, …)`로
  감싼다(원문 행 dict). Map은 무장애·반려동물 서비스와 같은 방식으로 이 public client를 직접 쓴다(adapter 없음).
- 응답 모양(2026-11-29 실호출, 키·URL 미출력): 세 서비스 모두 값이 문자열인 평면 행이다. 필드 이름은 매뉴얼
  (`api.visitkorea.or.kr` 활용가이드 zip — 관광사진 v4.2, 고캠핑 v4.1, 두루누비 v4.1)과 같다. 두루누비 소요시간은
  `crsTotlRqrmHour`(분)이다 — provider typed 모델(`DurunubiCourseItem.required_time`)은 `crsTotlRti`를 읽어 늘
  비어 있다(라이브러리 결함, 두루누비 PR에서 고친다). GPX(`gpxpath`)는 `https://www.durunubi.kr/…`의 GPX 1.1
  `trk/trkseg/trkpt`(+`ele`) 파일이다.
- **라이선스(포털 원문 2026-11-29 확인).** 세 서비스 메타데이터는 모두 "이용허락범위 제한 없음"이다. 관광사진은
  본문이 사진을 "공공누리 1유형의 콘텐츠"라고 밝힌다. 응답에는 세 서비스 모두 **이미지별 라이선스 필드가 없다**
  (TourAPI 국문 `detailImage2`의 `cpyrhtDivCd` 같은 것이 없다). 고캠핑 이미지(`firstImageUrl`·`imageList`)는
  캠핑장 사업자가 올린 사진이고 포털·매뉴얼 어디에도 이미지 이용 조건이 없다.

## 결정

### 공통 — 하루 장부·kill switch·적재 경로

1. **하루 상한은 ADR-126 장부를 그대로 쓴다.** 서비스 key가 장부 op 이름이다
   (`kor_travel_map/tourapi_detail_calls/{photo_gallery|gocamping|durunubi}/{KST 날짜}`). 원천 호출 **직전마다**
   한 건씩 예약하고(`tourapi_list_call_guard` — PR #1581의 상세 op 건별 예약과 같은 셈), 남은 몫이 없으면 부르지
   않고 `TourApiDailyBudgetExhausted`로 멈춘다. 하루 상한은 서비스마다 env
   `KOR_TRAVEL_MAP_TOURAPI_{PHOTO_GALLERY|GOCAMPING|DURUNUBI}_DAILY_BUDGET`(기본 900 = 1,000 − 수동 조회 100).
   장부를 쓰는 asset은 모두 `GEO_HEAVY_POOL`이라 장부 read-modify-write가 직렬로만 돈다(ADR-126 개정과 같은 근거).
   - **장부가 없는 실행(큐 runner의 직접 context)은 막지 않는다** — ADR-126 상세 op과 다르다. 상세는 하루
     수백 건이라 장부 없이 받으면 한도를 넘기지만, 부가 서비스는 run 한 번이 목록 몇 쪽(관광사진 7·고캠핑 4·
     두루누비 2호출, 1,000행 페이지)이라 fetcher의 **run 페이지 상한**이 그 run을 묶는다. 큐 run은 사람이 낸
     요청이라 하루 몇 번이다. 장부 밖 호출은 그날 장부에 남지 않는다(알려진 한계 — 원천 `rate_limit` 응답이 최후
     방어선이고, 그 run은 목록이 끝까지 오지 않아 적재 없이 실패한다).
2. **kill switch는 서비스마다 env, 기본 켜짐**(`KOR_TRAVEL_MAP_TOURAPI_{…}_ENABLED`, dagster). 끄면 asset이 원천을
   부르기 전에 `Failure`로 멈춘다 — "빈 목록 적재"는 은퇴를 일으키므로 건너뛰기가 아니라 실패다. 저장값은 그대로 남는다.
   schedule은 다른 Feature 적재처럼 `STOPPED`로 생기고 운영자가 켠다.
   - **재시도로 낫지 않는 실패는 step 재시도를 끈다**(`Failure(allow_retries=False)`, 2026-11-30 리뷰): kill switch 꺼짐,
     그날 장부 소진, 인증 실패(활용신청 없는 서비스키 403·결과 코드 30), 일일 쿼터 소진, 급감 가드(결정 3). 같은 run의
     재시도 3회는 같은 이유로 다시 멈추거나 그날 한도만 더 쓴다. 불완전 목록·일시 장애는 재시도를 남긴다.
3. **목록이 불완전하면 아무것도 쓰지 않는다.** 페이지마다 `totalCount`가 같고 고유 id 수가 선언 수와 같을 때만
   snapshot으로 본다(TourAPI 관광지 `VisitKoreaAttractionSnapshotIncomplete`와 같은 기준). 장부 소진·한도·인증
   실패·불완전은 run 실패이고 은퇴·교체를 하지 않는다.
   - **`totalCount`는 원문에서 읽고 필수다**(2026-11-30 리뷰). provider `Page.total_count`는 원문에 `totalCount`가
     없으면 받은 행 수로 채워서, 그것을 믿으면 잘린 한 쪽이 "선언 수와 같은 완전한 목록"이 된다
     (`tourapi_declared_total_count`).
   - **급감 가드.** 선언 수까지 함께 줄어든 목록(원천 쪽 장애)은 위 검사로 못 잡는다. 그래서 교체·은퇴 직전 같은
     transaction에서 직전 집합 대비 남는 수를 보고, **20% 넘게 줄면**(직전 20건 이상일 때) 아무것도 쓰지 않고 실패한다
     (`core.snapshot_shrink`): 관광사진은 지금 표의 행 수 대비 새 매칭 행 수, 고캠핑·두루누비는 부재 은퇴 수 대비
     (`load_authoritative_feature_snapshot(absent_retire_guard=…)` — 예외가 적재까지 되감는다). 원천이 진짜로 줄었으면
     운영자가 그 run 한 번만 run tag `kor_travel_map.allow_snapshot_shrink=true`로 넘긴다.
4. 고캠핑·두루누비는 다른 Feature 적재와 같은 snapshot 경로(`retire_absent_from_snapshot`, curation seal,
   dataset 카탈로그 행은 migration)다. 관광사진은 Feature를 만들지 않는다(아래).

### 관광사진 — 이미지가 없는 장소의 보조 이미지 (Feature 아님)

5. **연결 필드가 없다.** `galContentId`는 갤러리 자체 id이고 `galContentTypeId`는 늘 17(사진)이다 — TourAPI
   장소 `contentid`와 잇는 필드가 응답에 없다(매뉴얼·실호출 모두). 그래서 텍스트로 매칭하고, 오매칭을 막으려고
   **모호하면 담지 않는다**(fail-closed).
6. **매칭 규칙 `gallery-title-region-v1`**(전부 만족할 때만):
   - **후보는 관광 분류 place뿐이다**(2026-11-30 리뷰, 첫 배포 전이라 같은 판에 더했다): 분류 코드가 Tier 1 `01`(관광)이거나
     `0303`(자연휴양림)인 공개 place만 후보다. 음식점(`02`)·휴양림 밖 숙박(`03` — 호텔·모텔·펜션·게스트하우스·리조트·
     캠핑장·대피소)·온천/사우나(`04`)·생활편의는 후보가 아니다. MOIS 인허가 음식점·숙박업소가 관광지와 같은 이름을 흔히
     쓰고("OO계곡"·"OO해변"), 분류 제한이 없으면 300 m 안 업소가 "같은 장소"로 함께 사진을 받는다. 후보 CTE는 분류·이름
     접기 키로 **거른 뒤에** 구체화한다(공개 place 전부를 구체화하면 디스크로 넘친다).
   - 갤러리 제목(`galTitle`)의 접기 키(검색과 같은 키 — 공백·대소문자·NFC·끝 괄호)가 공개 place 이름의 접기 키와
     **같다**(부분 일치·키워드 일치는 쓰지 않는다 — "경복궁 봄"은 "경복궁"에 붙지 않는다).
   - 촬영장소(`galPhotographyLocation`)가 시도를 담고(없으면 담지 않는다), 그 시도가 place 주소의 시도와 같다.
     촬영장소가 시군구까지 담으면 시군구도 같아야 한다.
   - 그 (이름, 지역)의 공개 place 후보가 **한 곳**이다 — 후보가 여럿이면 모두 서로 300 m 안(원천별로 따로 실린 같은
     장소)일 때만 그 후보 전부에 붙이고, 그보다 멀면 모호로 보고 담지 않는다.
   - 사람·인물 사진은 담지 않는다(이용 제한 "명예훼손·인격권 침해 금지" — 장소 안내 사진으로 쓰기에 인물이 주제인
     사진은 위험하다): 키워드(`galSearchKeyword`)에 인물 낱말(`인물`·`사람`·`모델`·`남성`·`여성`·`어린이`·`아이`·
     `가족`·`연인`·`커플`)이 있으면 뺀다. 기업 CI/BI는 우리가 쓰지 않는다(장소 안내 표시뿐).
   - 근거(갤러리 원문 행 전체, 접기 키, 파싱한 지역, 후보 수·거리)를 행마다 `match_evidence`로 남긴다.
7. **저장은 Feature 밖 파생 표** `feature.place_gallery_images`(migration `place_gallery_images`) — 원천 소유인 `visitor_info`를
   건드리지 않는다(ADR-126 개정 2: `visitor_info`는 그 place의 primary 원천 소유). 갱신은 한 transaction의 전량
   교체이고 목록이 완전할 때만 한다. 새 행이 지금 표보다 20% 넘게 줄면 지우지 않는다(결정 3 급감 가드). `feature.features` FK는 두지 않는다(검색 인지도 표와 같다 — 은퇴한 Feature의
   행은 공개 읽기에서 보이지 않고 다음 갱신이 지운다).
8. **공개 읽기에서 `visitor_info.images` 뒤에 붙인다.** `GET /v1/features/{id}`가 그 place의 저장 이미지(TourAPI
   등 원천 이미지) **뒤에** 갤러리 사진을 잇는다(같은 URL은 한 번, 합계 30장 상한). place에 `visitor_info`가 없으면
   `source="tourapi_photo_gallery"`인 안내를 만들어 이미지만 담는다. 이미지마다 `license` = 공공누리 제1유형,
   `attribution` = `한국관광공사 (촬영자)`(촬영자 원문이 없으면 `한국관광공사`), `caption` = 갤러리 제목. 원본 URL
   (`galWebImageUrl`)만 참조하고 복사·썸네일 생성은 없다. 갤러리 행이 있는 place만 ETag에 갤러리 digest를 섞는다.
   - **같은 사진은 한 번.** 같은 사진이 TourAPI CMS의 `cms/resource/<nn>/<id>_image2_1.jpg`(장소 이미지)와
     `cms2/website/<nn>/<id>.jpg`(갤러리)로 경로만 달리 실린다 — 호스트 `tong.visitkorea.or.kr`의 이 두 경로는 CMS
     `<id>`로 접고(원천 이미지가 먼저 남는다), 그 밖은 scheme·호스트 대소문자만 무시한 URL로 접는다(`image_identity_key`).
     내용 해시는 이미지를 받아야 해서 하지 않는다.
   - **읽기 kill switch**(2026-11-30 리뷰): api env `KOR_TRAVEL_MAP_TOURAPI_PHOTO_GALLERY_PUBLIC_ENABLED`(기본 true).
     false면 공개 상세가 표를 읽지 않고 즉시 갤러리 이미지를 빼며, place ETag에 투영 판(`gallery-images-off-v1`)을
     섞는다 — 국가유산 유형 미확인 이미지 감춤(ADR-126 개정)과 같은 패턴. 저장 표는 그대로이고 dagster kill switch(결정
     2)와 독립이다(적재를 멈추는 것과 공개를 끄는 것은 다른 결정이다). 관리자 화면은 갤러리를 싣지 않는다.
9. **목록 하나만 받는다.** `galleryList1`(제목별 대표 사진, 6,115건 = 1,000행 7호출)만 쓴다. 제목별 추가 사진
   (`galleryDetailList1`)은 제목마다 1호출이라 하루 한도에 맞지 않는다(후속). 주 1회.

### 고캠핑 — 캠핑장 place dataset

10. dataset `tourapi_gocamping`(provider `python-visitkorea-api`), `basedList` 전량(3,133 = 4호출), 주 1회.
    natural key = `contentId`, 좌표 = `mapX`/`mapY`(WGS84), 분류 = `0306` 캠핑장 계열(`induty` 원문으로 세분).
    운영 상태(`manageSttus`)가 "운영"·"휴장"인 행을 싣고, 그 밖(폐업·빈 값·모르는 값)은 싣지 않는다(snapshot에서
    빠지므로 이미 실린 행은 은퇴).
    - **휴장은 은퇴가 아니다**(2026-11-30 리뷰 개정 — 첫 설계는 "운영"만 실었다). 근거: (1) 휴장은 원천이 "잠시 닫았다"고
      말하는 상태이고 같은 행이 휴장기간(`hvofBgnde`·`hvofEnddle`)을 함께 준다 — 없어진 시설이 아니다. (2) 은퇴시키면
      공개에서 사라졌다가 다시 열 때 재활성화로 돌아오는데, 그 사이 검색·큐레이션·dedup 검토가 은퇴 상태를 보고 끊긴다
      (계절 휴장 캠핑장이 해마다 사라졌다 나타난다). (3) 휴장 정보 자체가 방문 안내다 — 은퇴하면 "지금 휴장"을 알릴 자리가
      없다. 그래서 영업 상태 칸(`facility_info.manage_status` 원문)과 방문 안내 휴무 줄(`rest_days` 맨 앞 "현재 휴장")로
      남긴다. Feature identity는 자연키(`contentId`) 축이라 휴장 ↔ 운영, 분류(`induty`) 변경에도 같은 Feature다.
      폐업은 은퇴(부재)이고, 다시 운영으로 오면 같은 Feature가 되살아난다(실 DB 시험).
11. 방문 안내(`visitor_info`, `source="gocamping"`, 출처 `한국관광공사 고캠핑`)에 소개·운영기간/운영일·휴장기간·
    부대시설·예약·문의·애완동물 출입·오시는 길·사이트 수를 원문 그대로 싣는다. **이미지는 싣지 않는다** — 응답에
    이용 조건이 없다(fail-closed, ADR-126 결정 4). 원문은 `raw_data`에 남는다.
12. dedup은 기존 캠핑장 쌍(MOIS 야영장업·MCST 레저 캠핑·KNPS 야영장·TourAPI 레포츠 캠핑장)에 고캠핑을 더한다.
    **범주는 0306 단위로 비교한다**(2026-11-30 리뷰): 고캠핑은 업종이 섞이면 `03060000`, MOIS·KNPS는 `03060100` 등으로
    같은 캠핑장을 다른 하위 코드에 싣는다 — 정확 일치면 범주 성분이 0이라 점수가 0.80에서 막혔다.
    `core.scoring.DEDUP_CATEGORY_FAMILIES`(`0306`)가 `category_similarity` 한 곳에서 접으므로 큐 적재·F7 점수 회귀 감시·
    수동 dedup이 같은 식을 본다. 같은 범주 쌍은 이름만 같아도 0.65가 되므로 캠핑장 쌍은 모두 반경 300 m
    (`max_distance_m`)로 끊는다(MOIS ↔ KNPS 야영장 쌍과 같은 실측 근거, TourAPI 레포츠 캠핑장 쌍 포함).
    원천 우선순위는 provider 기본(TourAPI 30)이다 — 야영장업 인허가 원장(MOIS 50)이 master다.

### 두루누비 — 걷기·자전거 코스 route dataset

13. dataset `tourapi_durunubi_courses`, `courseList` 전량(175 = 1호출) + `routeList`(길 이름·소개, 1호출), 월 1회.
    코스 하나가 원천이 정한 코스라 **ADR-128 코스 모델을 그대로 쓴다**: `kind=route`, route_type `walking_course`
    (`brdDiv=DNWW`)·`cycling_course`(`DNBW`), `feature_routes`의 거리·소요시간·난이도 열. 거리 = GPX 선의 측지 길이
    (원천 `crsDstnc` km는 payload 검증값), 소요시간 = `crsTotlRqrmHour`(분, `duration_basis='source'`), 난이도 =
    `crsLevel` 1/2/3 → `easy`/`moderate`/`hard`(매뉴얼이 척도를 정의한다 — KNPS와 달리 옮길 수 있다), 모양 =
    `crsCycle`(순환형 → `loop`, 비순환형 → `path`). GPX 점 순서 = 코스 진행 방향이라 출발/도착을 공개 route 요약에
    낸다(ADR-128 결정 9를 넓힌다). 넓히는 기준은 route_type이 아니라 provider가 적는 `payload.course_direction=
    'source_gpx'`다 — 같은 `walking_course`가 다른 원천에서 방향 없이 올 수 있고, GPX 세그먼트가 50 m보다 떨어져
    여러 선으로 남은 코스도 방향을 주장하지 않는다. 소요시간이 없으면 추정하지 않는다(18분/km는 자전거에 틀리다).
    원천 소요시간이 거리 대비 분/km 타당 범위(걷기 5~60, 자전거 1~20) 밖이면 단위 오류로 보고 싣지 않는다
    (`payload.source_duration_rejected`에 원값, 2026-11-30 리뷰).
14. GPX는 `python-visitkorea-api`가 받는다(허용 호스트 `durunubi.kr`만, https, 크기 상한, GPX 1.1 파싱 → 점 목록).
    Map은 받은 점으로 선을 만들 뿐이다(ADR-006). GPX는 data.go.kr 호출이 아니라 장부에 세지 않는다(파일마다
    60초 상한, run 상한 1시간). **원천 목록에 있지만 이번에 선을 만들지 못한 코스(GPX 일시 실패·선이 원천 거리와
    모순)는 은퇴시키지 않는다**(2026-11-30 리뷰 개정 — 첫 구현은 그 run에서 빼 부재 은퇴로 이어졌다): 적재가
    `retained_source_entity_ids`로 넘겨 기존 코스를 그대로 둔다(주소 검증 drop과 같은 장치). 은퇴는 원천 목록에서
    빠진 코스뿐이다. 못 받은 수가 전체의 10%를 넘으면 여전히 snapshot 불완전으로 실패한다(경보). 목록 `totalCount`는
    원문 필수이고, 부재 은퇴는 결정 3의 급감 가드를 받는다.

## 결과

- 긍정: 서비스마다 한도·kill switch·실패가 독립이다. 관광사진은 장소 Feature·원천 소유 안내를 건드리지 않고
  표 하나로 끝나서 끄면(표 비우기) 공개 응답이 종전과 같아진다.
- 부정: 관광사진 매칭은 이름이 정확히 같은 장소만 잡는다 — 재현율이 낮다(설계상 오매칭보다 낫다). 인물 낱말
  필터는 키워드가 없는 인물 사진을 못 거른다. 고캠핑 사진은 쓸 수 없다(이용 조건 확인 전).
- 후속: 고캠핑 이미지 이용 조건을 한국관광공사에 확인; 관광사진 `galleryDetailList1` 추가 사진(운영계정 증설 뒤);
  두루누비 코스 ↔ 산림청 둘레길 선형 겹침 dedup.
