# 전국 표준데이터는 포털 공개 파일로 받는다: 도시공원·농어촌체험휴양마을 place, 관광지 지정 속성

> 이 문서는 종전 **ADR-132**이다. ADR 기준(시스템 전반에 걸치고 되돌리기 어려운 아키텍처 결정)에 들지 않는 기능·원천 단위의 설계 결정이라 2026-12-01에 ADR 목록에서 이 문서로 옮겼다.
> 본문은 원문 그대로이며 `결정 N`·`§N` 번호와 절 제목도 그대로다 — 코드·문서의 `ADR-132 …` 인용은 이 문서를 가리킨다. 본문의 "이 ADR"은 이 문서를 뜻하고, 상태 표기는 옮길 당시의 기록이다.
> 옮겼다고 결정의 효력이 바뀌지는 않는다. 이 문서는 옮긴 날 기준 기록이며 더 고치지 않는다 — 규칙·스펙의 현행 정본은 [standard-data-feature-etl.md](standard-data-feature-etl.md)이고 변경도 거기에 쓴다.

상태: 제안·구현 PR #1588 (2026-11-29, 소유자 지시. 2026-11-30 적대 리뷰 2인 반영·소유자 결정 반영). 배포 뒤 첫 적재
실측(행 수·은퇴 가드 값·좌표 보정·dedup 큐)으로 accepted로 올린다.
**의존: ADR-133**(대표 원천 base field 쓰기, #1589 머지 — alembic `462_representative_base_writes`). migration은
#1587(ADR-131) `463_place_wikipedia_matches` 위 `464_park_village_datasets`다.
관련: ADR-006(provider wrapper 금지), ADR-009(feature_id), ADR-034(provider 순서), ADR-044(로컬 우선
조회), ADR-088(DB 카탈로그가 실행 집합의 정본), ADR-109(replay), ADR-125·133(대표 원천), ADR-126·129(방문 안내).

## 배경

소유자 지시(2026-11-29): 공공데이터포털 전국 표준데이터를 **파일 다운로드 방식**으로 받아
`python-datagokr-api`에 반영하고 Map에서 쓴다. 표준데이터 Open API는 운영 서비스키가 활용신청되지
않아 403(`SERVICE_KEY_IS_NOT_REGISTERED_ERROR`)이다.

이미 길이 있다. `python-datagokr-api`의 `StandardFileBackedService`가 포털 상세 화면의 파일 다운로드와
같은 공개 경로(`download/columList.json` → `download/standard.json`)를 서비스키 없이 받고, 선언 0·5만 상한·
짧은 페이지·기형 행·전후 메타데이터 변경을 거부한다(provider PR#24·#25). Map은 전통시장·특화거리·
주차장·박물관·관광지를 이 길로 받는다(`fetch_standard_*` → `_read_datagokr_standard_file`). **새 길을
만들지 않고 이 길에 dataset을 더한다.**

대상 넷을 공식 페이지·파일 헤더로 확인했다(2026-11-29).

| 표준데이터 | 공공데이터포털 | 공개 파일 | 갱신주기 | 운영시간·요금 |
|---|---|---|---|---|
| 전국관광지정보표준데이터 | 15021141 `tn_pubr_public_trrsrt_svc` | 897행 (이미 적재 중) | 연간 | 없음 |
| 전국도시공원정보표준데이터 | 15012890 `tn_pubr_public_cty_park_info_svc` | 18,376행 (지자체 236곳) | 연간 | 없음 |
| 전국농어촌체험휴양마을표준데이터 | 15013113 `tn_pubr_public_frhl_exprn_vilage_svc` | 1,261행 (2개 기관) | 반기 | 없음 |
| 전국체육시설표준데이터 | 15096288 `tn_pubr_public_sports_faci_svc` | **없음** — 헤더 `totalCount` 0·컬럼 1개, 제공형태 REST(국민체육진흥공단 OpenAPI, "실시간")뿐 | — | — |

## 결정

1. **provider(`python-datagokr-api` PR#26 머지 커밋 `52d108a`, PR head `c62a335`과 트리 동일)**:
   `client.city_park`(`PublicCityPark`)·`client.rural_experience_village`(`PublicRuralExperienceVillage`)를 기존
   `StandardFileBackedService`로 더한다. 관광지·도시공원·체험마을의 면적·수용인원·날짜·좌표 자유 표기는
   행(=파일 전체)을 거부하지 않고 None(원문 raw). 체육시설은 파일이 없어 넣지 않는다 — Map도 넣지 않는다.
2. **도시공원 place** — `data.go.kr-standard` / `datagokr_city_parks`, 분류 `01050200`(관광 > 자연명소 >
   공원·광장), place_kind `city_park`, maki `park`.
   - **적재 대상(소유자 결정 2026-11-30)**: 공원구분(`PARK_SE`, 공백 제거 비교)이 **어린이공원·소공원·묘지공원인
     행은 싣지 않는다.** 2026-11-30 공개 파일 실측 18,376행의 공원구분:

     | 공원구분 | 행 | 적재 |
     |---|---:|---|
     | 어린이공원 | 9,271 | 제외 |
     | 근린공원 | 4,019 | 적재 |
     | 소공원 | 3,057 | 제외 |
     | 기타 (+ `기타(녹색쌈지숲)`·`기타(생활환경숲)`·`기타(산림조경숲)`·`기타(공동체정원)` 각 1) | 632 + 4 | 적재 |
     | 문화공원 | 482 | 적재 |
     | 수변공원 | 395 | 적재 |
     | 체육공원 | 263 | 적재 |
     | 역사공원 | 200 | 적재 |
     | 묘지공원 | 39 | 제외 |
     | 도시농업공원 | 8 | 적재 |
     | 문화공원수변공원 | 3 | 적재 |
     | 가로공원 | 3 | 적재 |

     **적재 6,009행, 제외 12,367행.** 제외 목록에 없는 값은 싣는다(`기타`는 「도시공원 및 녹지 등에 관한
     법률」 제15조의 "그 밖에 조례로 정하는 공원"이 온다 — 주제공원). 근거: 어린이·소공원은 생활권 소규모
     공원이라 관광 지도의 공원 밀도만 키우고(위험 2였다), 묘지공원은 관광 대상이 아니다. 시험 행 규칙(아래)도
     적용한다(공원 실측 0행).
   - **자연키 `관리번호::공원명`** — 공원명은 NFKC 뒤 한글·영숫자만 남긴다(띄어쓰기·구두점·괄호 기호 차이
     "랜드마크시티 3호 근린공원"·"공원-112"가 키를 가르지 않는다). 리뷰는 이름 의존을 줄이라 했다 — 적재
     대상 6,009행으로 후보를 쟀다.

     | 자연키 | 키 | 500 m 넘게 떨어진 다른 공원이 한 키(오병합) | 같은 공원(같은 번호·50 m 안)이 두 키(분열) |
     |---|---:|---:|---:|
     | `관리번호` | 5,688 | 75 | 0 |
     | `제공기관코드::관리번호` | 5,991 | 11 | 234 |
     | `관리번호::공원 이름 줄기`(괄호·"공원" 접미 제거) | 5,775 | 1 (경주 황성공원 ↔ 황성문화공원) | 1 |
     | **`관리번호::공원명`(채택)** | 5,777 | **0** | 2 |

     관리번호만 쓰면 다른 공원이 한 Feature로 합쳐지고(인천시설공단 ↔ 서구·연수구, 해운대구 `26350-00001`
     등), 기관코드를 넣으면 행정구역 통합으로 옛·새 기관(광주광역시 ↔ 전남광주통합특별시)이 함께 싣는 같은
     공원이 둘로 갈린다. 이름 의존의 비용은 공원 개명이 은퇴·재생성이라는 것이다 — 대량 개명은 은퇴 가드
     (부재 10%)가 멈추고, 같은 공원이 갈린 경우는 같은 dataset dedup(결정 6)이 검토 큐에 올린다. 번호가
     없으면 `공원명::지번(없으면 도로명)`, 주소도 없으면 좌표(소수 4자리).
   - 같은 키 행: 데이터기준일자가 가장 늦은 행(현재 관리기관의 최신 등록분), 같으면 원문 정렬 JSON이 가장
     작은 행. **같은 키인데 500 m보다 멀면 다른 공원**이라 키 뒤에 `::공백 없는 지번(없으면 도로명·좌표)`을
     붙여 가른다 — 전체 18,376행에서 6키(성남 `41135-00006::탑골공원` 근린 ↔ 어린이 1.4 km 등, 모두 근린
     공원과 어린이·소공원이 같은 번호·이름을 쓴 경우라 제외 규칙 뒤에는 0키).
   - **적재는 은퇴까지 한다(리뷰 반영, 처음 결정 뒤집음).** fetcher가 이미 전량을 들고 있고 TourAPI 관광지
     (1만 9천)도 전량 은퇴 적재다. snapshot 전량을 한 번에 `_load(retire_absent_from_snapshot=True)` — 폐지·
     지정 해제된 공원과 제외 공원구분으로 바뀐 공원이 내려간다. 가드는 결정 8.
3. **농어촌체험휴양마을 place** — `datagokr_rural_experience_villages`, **새 분류 `01080600`**(관광 >
   액티비티 > 농어촌체험마을, maki `village`), place_kind `rural_experience_village`.
   - 관리번호가 없다. **자연키 `마을명::시군구명`, 시군구명이 여러 시도에 있으면 `::시도 계열`** — 그 행만
     보고 정한다(리뷰 지적: 같은 snapshot에서 겹칠 때만 시도를 붙이면 다른 시도에 같은 이름 마을이 생기는
     순간 기존 마을의 키가 바뀐다). 여러 시도에 있는 이름은 고정 목록 `중구·동구·서구·남구·북구·강서구·
     고성군`이고(2026-11-30 파일에서 실제로 겹친 것은 고성군·중구·동구·북구), 시도는 이름이 아니라 **계열**
     (`core.venue_match.sido_family` — `전라남도`·`광주광역시`·`전남광주통합특별시` → `전남`, `강원도` →
     `강원`)이라 행정구역 통합으로 시도 이름이 바뀌어도 키가 같다. 시군구가 `없음`(세종 3행)이면 시군구가
     없는 시도는 계열(`세종`), 그 밖은 주소 앞 두 토큰. 같은 키 행은 payload hash가 가장 작은 행 하나.
   - 적재: snapshot 전량을 한 번에 `_load(retire_absent_from_snapshot=True)` — 지정 해제된 마을은 다음
     적재에서 은퇴한다. 가드는 결정 8.
   - **대표자명(`RPRSNTV_NM`, 개인 이름)은 Map 어디에도 저장하지 않는다.** 변환은 그 필드를 읽지 않고
     raw_data에도 키를 두지 않는다. 여기에 더해 fetcher(`without_representative_name`)가 받은 자리에서 모델
     필드와 원문 `raw`의 키를 지운다 — 정렬 지문·로그·replay·디버그 덤프로 흘러가지 않게. 실제 DB 시험이
     `source_records.raw_data`·Feature 열 어디에도 없음을 확인한다.
   - 홈페이지는 **`Feature.urls.homepage`**(typed, http(s)만 — `core.visitor_text.http_url`)다. `facility_info`
     평면 키 `homepage_url`은 없앴다. scheme 없는 표기(`www.가경주체험마을.com` 등 2행)는 버린다(원문은 raw).
   - 마을 사진 URL은 이용조건(공공누리 유형)이 확인되지 않아 Feature에 싣지 않고 원천 raw에만 둔다
     (ADR-126 이미지 fail-closed와 같은 이유).
   - 원천 raw에 제공기관명(`instt_nm`, `INSTT_NM`)을 더했다 — 은퇴 가드의 기관 판정·출처 추적용.
4. **관광지 지정 속성** — 기존 `datagokr_tourist_attractions` 변환이 버리던 면적·수용인원·주차가능수·
   지정일자·편익/숙박/운동오락/휴양문화/접객/지원 시설·소개·관리기관·기준일자를 `facility_info`에 싣는다.
   새 raw 키는 값이 없으면 raw에서 뺀다 — 이 키가 생기기 전 저장된 원본을 replay해도 같은 payload
   hash다. 값이 있는 행은 한 번 다시 쓰인다(897행).
   지자체 자리표시(`Y`·`N`·`없음`·`해당없음`)는 값이 없는 것으로 본다(원문은 raw).
5. **값 정리(세 dataset 공통, 리뷰 반영)**
   - **0은 "모름"**: 면적·수용인원·주차면수가 0 이하면 `facility_info`에 싣지 않는다(지자체가 빈칸 대신 0을
     적는다 — 0명 수용·0㎡ 공원은 없다. 적재 대상 공원 면적 0이 6행). 원문은 raw에 그대로.
   - **시험 행은 규칙으로 거른다**: 이름에 법인 표기(`주식회사`·`(주)`·`㈜`)가 있거나 이름이 업종 접미사
     (`시스템즈`·`시스템`·`솔루션`·`소프트(웨어)`·`테크놀로지`)로 끝나거나, 이름·프로그램·시설 원문에
     `테스트`·`샘플`·`시험 데이터`·`test`·`sample`·`dummy`가 있으면 싣지 않는다
     (`standard_test_row_reason`). 2026-11-30 실측으로 걸리는 것은 체험마을 "미디어코어시스템즈" 1행(체험
     프로그램 `체험프로그램+테스트`, 서울 종로구로 등록된 화성시 업체 주소)뿐이다. 거른 수와 이름은 asset
     metadata(`standard_test_rows_filtered`·`standard_test_row_names`)에 남는다 — 행 이름을 하드코딩하지 않는다.
   - **같은 좌표를 나눠 쓰는 행**: 서로 다른 자연키 **3행 이상**이 원천 좌표 하나를 쓰면 그 좌표는 장소
     좌표가 아니라 택지개발 지구·필지 **대표점**이다(적재 대상 공원 40곳·142행 — 기장군 정관읍 공원 다섯
     (지번 674~771)이 한 점, 평택 청북지구 근린공원 다섯이 한 점). 그 행은 주소로 정지오코딩하고
     (`facility_info.coord_source = geocode_shared_source`), 주소로도 못 찾으면 원천 좌표를 두되 정밀도를
     3자리(≈100 m, `Feature.coord_precision_digits = 3`, `coord_source = shared_source`)로 낮춘다. 지어낸
     좌표를 내지 않고 대표점이라는 사실을 정밀도로 드러내는 쪽을 골랐다 — 숨기면 지도 한 점에 공원 다섯이
     겹친 채 "정확한 위치"로 보인다. 2행(236쌍)은 같은 공원을 두 기관이 싣거나 한 필지의 공원 둘이라
     대표점으로 보지 않는다. 원천 좌표가 없거나 무효(1행)면 종전대로 주소 정지오코딩(`geocode`).
6. **방문 안내(ADR-126 `PlaceVisitorInfo`)·공개 `detail` 평면 키** — 세 dataset 모두 운영시간·요금이 없어
   방문 안내를 만들지 않는다. 리뷰는 `facility_info` 평면 키(`park_se`·`park_ar`·시설 원문·`exprn_*` …)를
   ADR-129처럼 typed로 옮기라 했다. 이 PR은 **홈페이지만 typed `urls`로 옮기고(결정 3) 나머지는 후속
   `T-STD-TYPED-DETAIL`로 남긴다.** 근거: typed로 옮기려면 `VisitorInfoSource`에 값 둘·공원/마을 묶음 모델을
   더해 공개 OpenAPI·두 types·consumer 지문이 바뀌고 PinVi 재vendor가 따라온다. 그런데 이 원천들은 병합되면
   대부분 비대표라(결정 7) 그 값이 base가 아니라 보조 관측으로 가고, 보조 방문 안내 공개 계약
   (`T-SECONDARY-VISITOR-INFO`, ADR-133 후속 — ADR-131 #1587 뒤)이 정해지기 전에 모양을 정하면 두 번 바꾼다.
7. **중복 병합(ADR-125·133·dedup 큐)** — 반경 300 m blocking + `score_or_same_name` 쌍 넷(검토 큐에 올릴 뿐,
   병합은 관리자).
   - 도시공원 ↔ TourAPI 관광지(공원 `01050200`만), 관광지 표준데이터 ↔ 도시공원,
     체험마을 ↔ TourAPI 관광지, 체험마을 ↔ 관광지 표준데이터.
   - **병합 뒤 누가 base를 쓰나(ADR-133).** 병합에서 남는 Feature(master)는 원천 우선순위(표준데이터 35 >
     TourAPI 30)·좌표·갱신 순으로 고르지만, 이름·좌표·주소·`facility_info`·`urls` 같은 base field는
     **대표 원천 = 가장 먼저 붙은 살아 있는 primary**만 쓴다. TourAPI 공원·관광지는 이 dataset보다 먼저
     적재돼 있으므로 병합하면 **TourAPI가 대표**가 되고, 표준데이터의 값(`park_se`·면적·시설·체험 프로그램
     원문 포함)은 base에서 빠져 보조 관측(`feature.feature_secondary_source_fields`)으로 간다 — 공개 상세에는
     TourAPI 값이 나온다. 표준데이터가 먼저 붙은 Feature(표준데이터끼리의 병합)는 먼저 붙은 쪽이 대표다.
   - **같은 dataset 안 중복(리뷰 반영)**: 도시공원·체험마을 각각 "이름이 같고 50 m 안"을 sibling scope로 검토
     큐에 올린다(`DEFAULT_DEDUP_SIBLING_SCOPES`, `match=same_name`, 격자 blocking). 적재 대상 공원에서 키가
     다른 그런 쌍 49(부산 기장군 "중앙공원" `26710-00015`·`-00017` 0 m 등), 체험마을 0. sibling refresh가
     쌍 규칙과 같은 `max_distance_m`·`match`를 받도록 넓혔다(`core.dedup.find_sibling_candidates`).
8. **적재 가드(리뷰 반영)** — 두 파일은 **기관 파일의 합집합**이다(체험마을 = 한국농어촌공사 1,111 +
   한국어촌어항공단 150, 공원 = 지자체 236곳). 한 기관 파일이 병합에서 빠지면 snapshot은 선언 건수·페이지
   검산을 그대로 통과한 채 줄고, 부재 은퇴가 그 기관의 장소를 전부 내린다. 그래서 은퇴 적재 **전에**
   (`kortravelmap.dagster.standard_snapshot_guards`):
   - **은퇴 가드**: DB의 직전 활성 원본(`read_current_source_records`)과 이번 snapshot을 비교해 ① 부재 비율이
     상한(기본 10%)을 넘거나 ② 직전 활성 entity가 5개 이상이던 제공기관(기관코드, 없으면 `INSTT_NM`)이 통째로
     빠지면 **은퇴·적재 없이 멈춘다**(`Failure(allow_retries=False)`). 기관 이름·코드가 바뀌어도 그 기관의
     entity가 남아 있으면 빠진 것으로 보지 않는다. 원천이 정말 줄었으면 env
     `KOR_TRAVEL_MAP_STANDARD_RETIRE_MAX_ABSENT_RATIO`를 그 run 한 번만 올린다(1.0 = 두 검사 모두 끔).
     값은 metadata(`retire_guard_*`)에 남는다.
   - **좌표 결측 가드**: 정지오코딩이 필요한 행(좌표 결측 + 대표점)이 max(50, 5%)를 넘으면 geo를 부르기 전에
     멈춘다 — 원천 좌표 표기가 바뀌면 모든 행이 결측이 되어 행마다 geo를 부른다(실측: 공원 143/6,009,
     마을 0/1,261).
   - 0행 snapshot·변환 0건은 종전대로 은퇴 전에 실패. replay(ADR-109)는 원천을 관측하지 않은 run이라 가드·
     은퇴·봉인·sync 성공 기록을 하지 않는다.
9. **Dagster** — asset `feature_place_standard_city_parks`·`feature_place_standard_rural_experience_villages`,
   job `…_job`, 월 1회 schedule(`10 3 14 * *`·`30 3 14 * *`, 원천은 연간·반기지만 포털이 매월 초 기관 등록분을
   병합한다), 기본 `STOPPED`(켜는 것은 소유자). replay golden 포함. migration **`464_park_village_datasets`**
   (`down_revision = 463_place_wikipedia_matches`)가 dataset·refresh/preview operation·scope를 카탈로그에
   넣는다(ADR-088).
10. **kill switch** — `KOR_TRAVEL_MAP_STANDARD_CITY_PARKS_ENABLED`·
    `KOR_TRAVEL_MAP_STANDARD_RURAL_EXPERIENCE_VILLAGES_ENABLED`(기본 `true`). `false`면 asset이 원천을 받기
    전에 재시도 없는 실패로 멈춘다 — 기존 Feature는 그대로다. 은퇴 가드 상한 env는 결정 8.
11. **출처·라이선스** — 포털 이용허락범위는 두 dataset 모두 **"제한 없음"**, 비용 무료(2026-11-30 포털
    파일데이터 화면 "이용 조건 및 라이선스 정보" 확인 — 도시공원은 기관 파일(예: 경상남도 창녕군), 체험마을은
    한국농어촌공사 파일). **공공누리 유형은 표시되지 않는다**(표준데이터 화면·기관 파일 화면 모두). 텍스트·
    좌표는 이용허락범위대로 싣고, 출처는 provider(`data.go.kr-standard`)와 원천 raw의 제공기관(`instt_nm`)·
    관리기관(`institution_nm`)이다. 이미지는 공공누리 유형이 없어 싣지 않는다(결정 3). 소관: 도시공원 국토교통부·
    제공 지방자치단체, 체험마을 농림축산식품부·해양수산부·제공 한국농어촌공사·한국어촌어항공단.

## 하지 않은 것

- **전국체육시설표준데이터(15096288)** — 포털 공개 파일이 없다. 국민체육진흥공단 OpenAPI(활용신청 필요) 또는
  MOIS 체육시설업 인허가(이미 적재 중)로 갈지는 별도 결정.
- 방문 안내·`detail` 평면 키의 typed 이전(결정 6, `T-STD-TYPED-DETAIL`), 마을 사진 표시(공공누리 확인 전).

## 결과·위험

1. 공원 개명은 은퇴·재생성이다(자연키에 이름이 있다 — 결정 2 표). 대량 개명은 은퇴 가드가 멈춘다.
2. 은퇴 가드는 진짜 대량 지정 해제도 멈춘다 — 운영자가 원천을 확인하고 env로 한 번 받아들인다.
3. 같은 공원이 서로 다른 관리번호로 두 기관에 실리면 두 Feature가 된다 — 같은 dataset dedup(결정 7)이 검토
   큐에 올린다(자동 병합 없음).
4. 체험마을 마을명·시군구명이 바뀌면 Feature가 은퇴·재생성된다(원천에 안정 번호가 없다).
5. 병합된 공원·마을의 표준데이터 값(`park_se` 등)은 TourAPI가 대표면 공개 상세에 나오지 않는다(보조 관측) —
   보조 관측 공개는 `T-SECONDARY-VISITOR-INFO`.
6. 두 Open API 경로의 camelCase alias는 운영 키로 확인하지 못했다 — Map은 공개 파일만 쓴다.
7. Manager compose: kill switch 두 env와 은퇴 가드 상한 env는 기본값으로 동작해 배선 없이 돈다. 끄거나 상한을
   올리려면 Manager가 Map Dagster code-server(큐 runner가 같은 코드로 돈다면 그 컨테이너도)에 env를 넘겨야 한다.
