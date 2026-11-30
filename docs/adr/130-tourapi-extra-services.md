# ADR-130 — TourAPI 부가 서비스 3종(관광사진·고캠핑·두루누비)을 원천으로 붙인다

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
2. **kill switch는 서비스마다 env, 기본 켜짐**(`KOR_TRAVEL_MAP_TOURAPI_{…}_ENABLED`). 끄면 asset이 원천을 부르기
   전에 `Failure`로 멈춘다 — "빈 목록 적재"는 은퇴를 일으키므로 건너뛰기가 아니라 실패다. 저장값은 그대로 남는다.
   schedule은 다른 Feature 적재처럼 `STOPPED`로 생기고 운영자가 켠다.
3. **목록이 불완전하면 아무것도 쓰지 않는다.** 페이지마다 `totalCount`가 같고 고유 id 수가 선언 수와 같을 때만
   snapshot으로 본다(TourAPI 관광지 `VisitKoreaAttractionSnapshotIncomplete`와 같은 기준). 장부 소진·한도·인증
   실패·불완전은 run 실패이고 은퇴·교체를 하지 않는다.
4. 고캠핑·두루누비는 다른 Feature 적재와 같은 snapshot 경로(`retire_absent_from_snapshot`, curation seal,
   dataset 카탈로그 행은 migration)다. 관광사진은 Feature를 만들지 않는다(아래).

### 관광사진 — 이미지가 없는 장소의 보조 이미지 (Feature 아님)

5. **연결 필드가 없다.** `galContentId`는 갤러리 자체 id이고 `galContentTypeId`는 늘 17(사진)이다 — TourAPI
   장소 `contentid`와 잇는 필드가 응답에 없다(매뉴얼·실호출 모두). 그래서 텍스트로 매칭하고, 오매칭을 막으려고
   **모호하면 담지 않는다**(fail-closed).
6. **매칭 규칙 `gallery-title-region-v1`**(전부 만족할 때만):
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
7. **저장은 Feature 밖 파생 표** `feature.place_gallery_images`(migration 462) — 원천 소유인 `visitor_info`를
   건드리지 않는다(ADR-126 개정 2: `visitor_info`는 그 place의 primary 원천 소유). 갱신은 한 transaction의 전량
   교체이고 목록이 완전할 때만 한다. `feature.features` FK는 두지 않는다(검색 인지도 표와 같다 — 은퇴한 Feature의
   행은 공개 읽기에서 보이지 않고 다음 갱신이 지운다).
8. **공개 읽기에서 `visitor_info.images` 뒤에 붙인다.** `GET /v1/features/{id}`가 그 place의 저장 이미지(TourAPI
   등 원천 이미지) **뒤에** 갤러리 사진을 잇는다(같은 URL은 한 번, 합계 30장 상한). place에 `visitor_info`가 없으면
   `source="tourapi_photo_gallery"`인 안내를 만들어 이미지만 담는다. 이미지마다 `license` = 공공누리 제1유형,
   `attribution` = `한국관광공사 (촬영자)`(촬영자 원문이 없으면 `한국관광공사`), `caption` = 갤러리 제목. 원본 URL
   (`galWebImageUrl`)만 참조하고 복사·썸네일 생성은 없다. 갤러리 행이 있는 place만 ETag에 갤러리 digest를 섞는다.
9. **목록 하나만 받는다.** `galleryList1`(제목별 대표 사진, 6,115건 = 1,000행 7호출)만 쓴다. 제목별 추가 사진
   (`galleryDetailList1`)은 제목마다 1호출이라 하루 한도에 맞지 않는다(후속). 주 1회.

### 고캠핑 — 캠핑장 place dataset

10. dataset `tourapi_gocamping`(provider `python-visitkorea-api`), `basedList` 전량(3,133 = 4호출), 주 1회.
    natural key = `contentId`, 좌표 = `mapX`/`mapY`(WGS84), 분류 = `0306` 캠핑장 계열(`induty` 원문으로 세분).
    운영 상태(`manageSttus`)가 "운영"이 아닌 행은 싣지 않는다(snapshot에서 빠지므로 이미 실린 행은 은퇴).
11. 방문 안내(`visitor_info`, `source="gocamping"`, 출처 `한국관광공사 고캠핑`)에 소개·운영기간/운영일·휴장기간·
    부대시설·예약·문의·애완동물 출입·오시는 길·사이트 수를 원문 그대로 싣는다. **이미지는 싣지 않는다** — 응답에
    이용 조건이 없다(fail-closed, ADR-126 결정 4). 원문은 `raw_data`에 남는다.
12. dedup은 기존 캠핑장 쌍(MOIS 야영장업·MCST 레저 캠핑·KNPS 야영장·TourAPI 레포츠 캠핑장)에 고캠핑을 더한다.
    원천 우선순위는 provider 기본(TourAPI 30)이다 — 야영장업 인허가 원장(MOIS 50)이 master다.

### 두루누비 — 걷기·자전거 코스 route dataset

13. dataset `tourapi_durunubi_courses`, `courseList` 전량(175 = 1호출) + `routeList`(길 이름·소개, 1호출), 월 1회.
    코스 하나가 원천이 정한 코스라 **ADR-128 코스 모델을 그대로 쓴다**: `kind=route`, route_type `walking_course`
    (`brdDiv=DNWW`)·`cycling_course`(`DNBW`), `feature_routes`의 거리·소요시간·난이도 열. 거리 = GPX 선의 측지 길이
    (원천 `crsDstnc` km는 payload 검증값), 소요시간 = `crsTotlRqrmHour`(분, `duration_basis='source'`), 난이도 =
    `crsLevel` 1/2/3 → `easy`/`moderate`/`hard`(매뉴얼이 척도를 정의한다 — KNPS와 달리 옮길 수 있다), 모양 =
    `crsCycle`(순환형 → `loop`, 비순환형 → `path`). GPX 점 순서 = 코스 진행 방향이라 출발/도착을 공개 route 요약에
    낸다(ADR-128 결정 9를 두 route_type으로 넓힌다).
14. GPX는 `python-visitkorea-api`가 받는다(허용 호스트 `durunubi.kr`만, https, 크기 상한, GPX 1.1 파싱 → 점 목록).
    Map은 받은 점으로 선을 만들 뿐이다(ADR-006). GPX는 data.go.kr 호출이 아니라 장부에 세지 않는다. GPX를 못 받은
    코스는 그 run에서 빼고(선 없는 route는 싣지 않는다), 못 받은 수가 전체의 10%를 넘으면 snapshot 불완전으로 실패한다.

## 결과

- 긍정: 서비스마다 한도·kill switch·실패가 독립이다. 관광사진은 장소 Feature·원천 소유 안내를 건드리지 않고
  표 하나로 끝나서 끄면(표 비우기) 공개 응답이 종전과 같아진다.
- 부정: 관광사진 매칭은 이름이 정확히 같은 장소만 잡는다 — 재현율이 낮다(설계상 오매칭보다 낫다). 인물 낱말
  필터는 키워드가 없는 인물 사진을 못 거른다. 고캠핑 사진은 쓸 수 없다(이용 조건 확인 전).
- 후속: 고캠핑 이미지 이용 조건을 한국관광공사에 확인; 관광사진 `galleryDetailList1` 추가 사진(운영계정 증설 뒤);
  두루누비 코스 ↔ 산림청 둘레길 선형 겹침 dedup.
