# provider-contract.md — Provider 계약과 wrapper 금지 원칙

> **T-226 / ADR-054**: public 배포명과 Python import root는 `kor-travel-map` /
> `kortravelmap`로 clean cut할 예정이다. 형제 프로젝트 표시는 `kor-travel-geo`,
> `kor-travel-concierge` 기준으로 맞춘다. 본 문서의 `kortravelmap.*` provider module 표기는
> T-226c/d/e 적용 전 현재 코드 기준이다.

## 1. 핵심 원칙 (ADR-006)

본 라이브러리는 **provider client에 대한 wrapper/adapter/gateway를 새로 만들지
않는다**. `python-*-api` 라이브러리의 안정된 public client와 typed model을 그대로
사용하고, 결과를 `Feature`/`SourceRecord`/`SourceLink`/`WeatherValue`/`PriceValue`/
`FeatureFileSource`로 정규화하는 **순수 함수**만 둔다.

### 1.1 허용

- `python_visitkorea_api.AsyncVisitKoreaClient`를 그대로 import.
- 그 client를 호출해서 받은 typed model을 인자로 받는 변환 함수
  (`providers.visitkorea.festival_to_bundles(items)`).
- 변환 함수는 모듈 함수 또는 `@staticmethod`. 인스턴스 상태 없음.

### 1.2 금지

- `class VisitKoreaWrapper`, `class KmaGateway`, `class OpiNetAdapter` 같은 layer.
- "단순 전달용" alias 모듈 (`from python_visitkorea_api import ... as VKAPI`).
- provider client 메서드의 시그니처를 바꾸는 facade.
- pagination/cursor를 라이브러리 안에서 재구현 (provider 라이브러리 책임).

### 1.3 부족한 endpoint/model

provider 라이브러리에 부족한 endpoint, typed model, raw payload 보존이 발견되면
**해당 `python-*-api` 저장소에서 먼저 고친다**. 본 라이브러리/PinVi에 임시
facade를 만들지 않는다.

### 1.4 로컬 우선 조회 + 데이터 정합성 책임 (ADR-044)

- **조회**: provider 라이브러리의 client·model·codes·스펙을 확인할 때는
  `F:\dev\` (WSL `~/dev/`) 아래 **로컬 체크아웃을 1차 source**로 본다
  (`F:\dev\python-*-api/src/...`). GitHub 원격 fetch는 로컬에 없을 때만
  fallback — GitHub 404/private는 "미존재" 근거가 아니다.
- **데이터 정합성**: 코드 매핑(예: OpiNet 제품코드 `B027`/`C004`/`K015`),
  필드 의미, 단위, 분류값의 **1차 책임은 각 provider 라이브러리**에 있다. 본
  라이브러리는 그 정의를 **신뢰·미러**하고 재정의·재해석하지 않는다(변환만).
  불일치 발견 시 **provider 라이브러리(+공식 API 스펙) 기준**으로 정렬하고
  필요하면 그 라이브러리에 직접 PR로 수정한다.
- 사례: PR#53에서 본 lib `OPINET_PRODUCT_KEY_MAP`이 upstream `python-opinet-
  api` `codes.py` 및 OpiNet 공식 스펙과 `C004`/`K015`가 뒤바뀌어 있던 것을
  upstream 기준으로 정렬.
- 예외: `kor-travel-concierge-youtube`는 공공 `python-*-api` 라이브러리가 아니라
  형제 앱 `kor-travel-concierge`의 `/api/v1/features/{snapshot|changes}` REST
  export를 pull하는 외부 app provider다. kor-travel-map은 client wrapper를 만들지
  않고, export item JSON을 `providers.kor_travel_concierge.kor_travel_concierge_items_to_bundles`
  순수 함수로 `FeatureBundle`화한다.

## 2. canonical provider name

`core.providers.CANONICAL_PROVIDER_NAMES`:

```
python-kraddr-base
kor-travel-geo
python-visitkorea-api
python-mois-api
python-opinet-api
python-krex-api
python-kma-api
python-krairport-api
python-khoa-api
python-datagokr-api
python-airkorea-api
python-mcst-api
python-krforest-api
python-krheritage-api
python-knps-api
python-kasi-api
data.go.kr-standard
google-places-api-new
kakao-local-api
naver-search-api
kor-travel-concierge-youtube
manual
system
```

`normalize_provider_name(value)`가 짧은 alias(`kma`, `opinet`, `visitkorea`,
`pykma`, ...)를 canonical로 변환한다. DB에는 항상 canonical name 저장.

## 3. dataset_key 명명 규약

`{provider_short}_{dataset_name}_{scope?}` 형태. 예:

> **2026-10-02 ADR-106**: 아래 표의 `opinet_*`·`krex_*`·`krairport_*` dataset은 비활성이다. Map은 그 데이터를 provider `kor-travel-transport`(`source_kind=internal`)의 `transport_*` dataset 여섯으로 kor-travel-transport 내부 export에서 받는다. 이 라이브러리들은 Map 의존에서 빠졌다(쿼터·키는 transport가 진다).

| dataset_key | provider | 의미 |
|------------|----------|------|
| `visitkorea_festivals` | python-visitkorea-api | 축제/행사 1차 event(유일한 축제 원천, 2026-11-10) |
| `visitkorea_tourist_attractions` | python-visitkorea-api | 관광지·문화시설·레포츠(contentTypeId 12·14·28) 1차 place, 자연키 contentid, 상세는 run 예산 600(#1459, `docs/etl/visitkorea-tourist-attraction-etl.md`) |
| `tourapi_durunubi_courses` | python-visitkorea-api | 두루누비 걷기·자전거 코스 1차 route, 자연키 crsIdx, GPX 선(ADR-130, `docs/etl/tourapi-durunubi-etl.md`) |
| `mois_license_features_bulk` | python-mois-api | 인허가 영업중 snapshot (place 승격) |
| `mois_license_features_history` | python-mois-api | 이력조회 기반 incremental |
| `mois_license_features_closed` | python-mois-api | 폐업/취소 처리 |
| `mois_license_detail` | python-mois-api | on-demand detail (캐시만) |
| `opinet_fuel_station_details` | python-opinet-api | 주유소 detail + 가격 |
| `krex_rest_areas` | python-krex-api | 고속도로 휴게소 |
| `youtube_place_candidates` | kor-travel-concierge-youtube | YouTube 장소 후보 export |
| `krex_rest_area_prices` | python-krex-api | 휴게소 유가 시계열 |
| `krex_rest_area_weather` | python-krex-api | 휴게소 관측 weather |
| `krex_traffic_notices` | python-krex-api | 교통 공지 |
| `kma_short_forecast` | python-kma-api | 단기예보 |
| `kma_ultra_short_nowcast` | python-kma-api | 초단기실황 |
| `kma_mid_forecast` | python-kma-api | 중기예보 |
| `kma_weather_alerts` | python-kma-api | 특보 |
| `mcst_<slug>` (13종) | python-mcst-api | 파일데이터 CSV 13종(`mcst_world_restaurants_csv`/`mcst_independent_bookstores_csv`/`mcst_children_bookstores_csv`/`mcst_used_bookstores_csv`/`mcst_golf_courses_status` 등, 컬럼 방언 4종). 메타표 `providers.mcst.MCST_FILE_DATASETS`. 제외 3종(`tourism_attractions_csv`/`recommended_travel_destinations_csv`/`public_libraries` — 기사형/통계)은 `MCST_EXCLUDED_FILE_DATASETS` + `docs/etl/mcst-feature-etl.md` §3 (#395 + T-223b) |
| `datagokr_seoul_bookstores` | python-datagokr-api(레지스트리 신원) / **원천은 서울 열린데이터광장** | 서울특별시 책방(서점) 현황정보. 2026-09-18 data.go.kr odcloud가 404 `등록되지 않은 서비스 입니다`로 사라져 **원천만** OA-21062(`TbSlibBookstoreInfo`)로 옮겼다(2026-09-19, 라이브 606건). dataset_key·provider 이름은 provider_dataset row·operation key·봉인된 300 카탈로그가 쥐고 있어 바꾸지 않는다. 키도 별개다 — `SEOUL_OPEN_DATA_API_KEY`. 분기는 `dagster.provider_fetchers._FILE_DATA_SOURCE_OVERRIDES`. 2026-12-02부터 호출·파싱은 `seoulgokr` public client(`iter_bookstore_pages`)가 소유한다 — 열 누락 drift·총계 불일치·200 안의 오류 코드는 라이브러리 오류로 run을 실패시키고, Map은 원천 행(`SeoulBookstore.raw`)을 종전 dialect로 넘긴다(feature 신원 불변) |
| `datagokr_gyeonggi_muslim_friendly_restaurants` | python-datagokr-api | 경기도 무슬림 친화 음식점 fileData |
| `datagokr_ansan_world_restaurants` | python-datagokr-api | 안산 세계맛집(다문화 세계음식점) fileData |
| `datagokr_jeju_local_restaurants` | python-datagokr-api | 제주 향토음식점 지정 현황 fileData |
| `standard_special_streets` | data.go.kr-standard | 전국지역특화거리표준데이터(15017322) 포털 공개 파일(서비스키 불필요, 2026-11-09 §7.7). 개별 POI보다 area/anchor source이며 현재는 `theme_area_anchor` place로 보존 |
| `datagokr_city_parks` | data.go.kr-standard | 전국도시공원정보표준데이터(15012890) 포털 공개 파일(서비스키 불필요). 공원 place `01050200`, 어린이·소·묘지공원 제외(소유자 결정 2026-11-30, 6,009행), 자연키 `관리번호::공원명`(관리번호가 유일하지 않다), 같은 키는 기준일 최신 행(500 m 넘으면 가름). snapshot 부재 은퇴 + 은퇴 가드(ADR-132, `docs/etl/standard-data-feature-etl.md` §7.8) |
| `datagokr_rural_experience_villages` | data.go.kr-standard | 전국농어촌체험휴양마을표준데이터(15013113) 포털 공개 파일(서비스키 불필요). 체험마을 place `01080600`, 자연키 `마을명::시군구명`(여러 시도에 있는 시군구명은 `::시도 계열`), snapshot 부재 은퇴 + 은퇴 가드(기관별 존재·부재 10%). 대표자명은 fetcher가 지우고 싣지 않는다(ADR-132, 같은 문서 §7.9) |
| `datagokr_traditional_markets` | data.go.kr-standard | 전국전통시장표준데이터(15012894) 포털 공개 파일(서비스키 불필요, `iter_file_pages`). 전통시장 place `05070000`, 자연키 `시장명::시도시군구`(동명 충돌 시 전체 주소). Open API는 운영 키 403이라 쓰지 않는다(#1459, `docs/etl/standard-data-feature-etl.md` §7.6) |
| `khoa_beaches` | python-khoa-api | 해수욕장 정보. 이 문자열은 source_type/feature_id/source_record_key에 baked → 변경 시 기존 행 re-key 필요 (실제 코드 `khoa.py:64`) |
| `krforest_recreation_forests` | python-krforest-api(신원) / 원천 호출 python-datagokr-api | 휴양림. 전국휴양림표준데이터(15013111) 포털 공개 파일(서비스키 불필요, 2026-12-02 — Open API `tn_pubr_public_rcrfrst_api`는 운영 키 403). 자연키 `휴양림명::시도명`(제공기관코드는 키 아님), `docs/etl/forest-feature-etl.md` §2.1 |
| `krforest_arboretums` | python-krforest-api | 수목원 (구현, `krforest.py:92`) |
| `krforest_mountain_trails` | python-krforest-api | forest.go.kr `PBD0000041` 등산로 route (C05A 구현) |
| `krforest_dulle_trails` | python-krforest-api | forest.go.kr `PBD0000031` 둘레길 route (C05A 구현) |
| `krforest_mountain_weather` | python-krforest-api | data.go.kr `15084696` 산악기상 관측 (C05B 구현) |
| `krforest_wildfire_risk_forecast` | python-krforest-api | data.go.kr `15084817` 산불위험 V2 D1~D4 예보 (C05C 구현) |
| `krforest_landslide_forecast_issues` | python-krforest-api | data.go.kr `15074798` 산사태 발령·해제 (C05D 구현) |
| `krheritage_heritage_features` | python-krheritage-api | 국가유산 search_list |
| `krheritage_gis_spca` | python-krheritage-api | 사적/명승 boundary |
| `krheritage_gis_3070426` | python-krheritage-api | 천연기념물 boundary |
| `krheritage_event_list` | python-krheritage-api | 국가유산 행사 |
| `knps_park_boundaries` | python-knps-api | 공원경계 **3 km 버퍼** — **싣지 않음**(돌리면 예전 버퍼 면 은퇴). 국립공원 경계는 `knps_protected_areas`의 국립공원 행 |
| `knps_trails` | python-knps-api | 국립공원 탐방로 (route, LineString) |
| `knps_linear_facilities` | python-knps-api | 국립공원 선형시설 — **싣지 않음**(이름이 일반명뿐, #1450) |
| `knps_visitor_centers` | python-knps-api | 탐방안내소 (place) |
| `knps_hazard_zones` | python-knps-api | 위험지역 — **싣지 않음**(원천이 POINT·유효기간 없음, #1450) |
| `knps_protected_areas` | python-knps-api | 국립공원 23곳(`National Park` 22 + 2023 승격 팔공산, `area_kind='national_park'`) + 보호지역 중 여행 관련 지정 (area, `area_kind='protected_area'`, 지정 종류별 category, #1450). 면은 저장 전 `make_valid` |
| `knps_weather_stations` | python-knps-api | 산악 기상관측시설 (weather anchor) |
| `knps_restrooms` | python-knps-api | 국립공원 화장실 (place) |
| `knps_cultural_resources` | python-knps-api | 국립공원 문화자원 (place, RESOURCE_TYPE 분기) |
| `knps_campgrounds` | python-knps-api | 야영장 (place) |
| `knps_shelters` | python-knps-api | 대피소·산장 (place, `LODGING_MOUNTAIN_SHELTER_KNPS`, ADR-027) |
| `knps_basic_statistics` | python-knps-api | 기초통계 (feature 본문 X, timeseries, `needs_verification`) |
| `knps_visitor_statistics` | python-knps-api | 월별 탐방객 통계 (feature 본문 X, timeseries) |
| `knps_lod_table_catalog` | python-knps-api | LOD 메타 카탈로그 (적재 안 함, upstream 보강용) |
| ~~`knps_recommended_courses`~~ | ~~python-knps-api~~ | knps-api PR#3 source 삭제 — visitkorea/scrape로 이전 |
| ~~`knps_park_photos`~~ | ~~python-knps-api~~ | knps-api PR#3 source 삭제 — KNPS web 직접 fetch |
| ~~`knps_access_restrictions`~~ | ~~python-knps-api~~ | knps-api PR#3 source 삭제 — `python-krforest-api`/scrape로 이전 (별도 ADR) |
| ~~`knps_fire_alerts`~~ | ~~python-knps-api~~ | knps-api PR#3 source 삭제 — 소방청/산림청으로 이전 (별도 ADR) |
| `standard_tourism_roads` | data.go.kr-standard | 관광길 표준데이터 |
| `datagokr_museums` | data.go.kr-standard | 전국박물관미술관정보표준데이터(15017323) 포털 공개 파일(서비스키 불필요, 2026-11-10). 자연키 `이름::도로명` |
| `datagokr_parking_lots` | data.go.kr-standard | 전국주차장정보표준데이터(15012896) 포털 공개 파일(서비스키 불필요, 2026-11-10). 자연키 `prkplce_no` |
| `datagokr_tourist_attractions` | data.go.kr-standard | 전국관광지정보표준데이터(15021141) 포털 공개 파일(서비스키 불필요, 2026-11-10). 자연키 `이름::도로명` |
| ~~`datagokr_cultural_festivals`~~ | data.go.kr-standard | 문화축제 표준 — **퇴역 2026-11-10**(migration 449) |
| `place_phone_enrichment` | kakao-local-api / naver-search-api / google-places-api-new | 전화번호 보강 |

신규 추가는 ADR + `docs/<provider>-feature-etl.md`.

### 3.1 curated source 후보

테마형 source는 [`docs/curated-features.md`](../curated-features.md)가 정본이다(그
문서의 catalog 절 — `curated_themes`/`curated_sources`/`curated_source_rules`는 40C
이후에도 provider 후보화의 입력으로 남는다). 현재 구현된 `mcst_<slug>` 13종과 T-223b
fileData/특화거리 source는 `feature.curated_source_rules`의 기본 후보로 바로 쓸 수 있다.

- `python-mcst-api`: 중고서점은 `mcst_used_bookstores_csv`로 구현됐다(T-223b,
  provider PR#11). 독립서점·카페가 있는 서점·아동서점·세계음식점 계열과 같은
  문화정보원 source 성격이다.
- `python-datagokr-api`: 서울 책방, 경기도 무슬림 친화 음식점, 안산 세계맛집,
  제주 향토음식점 fileData 4종을 구현했다(T-223b, provider PR#10). 이 중 **서울
  책방만 원천이 바뀌었다** — data.go.kr odcloud가 사라져 서울 열린데이터광장
  OA-21062로 옮겼고, 변환 dialect는 한글 열과 영문 열을 **둘 다** 받는다(백필로
  남은 odcloud CSV를 다시 통과시킬 수 있어야 한다).
- `data.go.kr-standard`: 전국지역특화거리표준데이터를 구현했다(T-223b). 거리명·좌표·
  점포수·관리기관을 area/anchor metadata로 보존하고, 개별 점포 POI로 과해석하지 않는다.
- 신규 source도 wrapper/facade 없이 provider public client/typed model을 먼저 정렬한 뒤,
  본 저장소에서는 raw → `FeatureBundle` 변환과 curated overlay rule만 둔다.

## 4. provider 카탈로그 (책임 매트릭스)

| provider | FeatureKind | source_role | 갱신 주기 | 비고 |
|----------|-------------|-------------|----------|------|
| provider | FeatureKind | source_role | 갱신 주기 | 비고 |
|----------|-------------|-------------|----------|------|
| **data.go.kr-standard (via `python-datagokr-api`)** | event, place, route | primary | 표준데이터별 (행안부 announce) | **1차 source** for 축제(ADR-042) + 관광지/특화거리 6종 dataset. Protocol `CulturalFestivalItem` (PR#34) |
| python-visitkorea-api | event, place | **enrichment** (축제, ADR-042 supersede) / primary (그 외) | 일 1회 | 축제는 좌표 nullable 허용. ADR-042 (2026-05-27) 이후 datagokr 1차 + visitkorea 2차 |
| python-mois-api | place | primary | 주 1회 (full) + 일 1회 incremental + on-demand | 영업중 + PROMOTED_SERVICE_SLUGS (42종) 승격, EXCLUDED 제외 — `docs/etl/mois-feature-etl.md` |
| python-opinet-api | place + price | primary | hours (가격), 일 (상세) | PriceValue 시계열 |
| python-krex-api | place + price + notice | primary | 시간/분 단위 | 휴게소 + 교통 공지. 휴게소 기상(weather)은 2026-10-01 제거(ADR-105) |
| python-kma-api | weather | weather_context | **Map 적재 없음(ADR-104/105)** | 2026-10-01부터 kor-travel-weather가 소유. Map은 KMA를 부르지 않고, 변환 계약·의존 핀도 없다 |
| python-krairport-api | weather, place | weather_context, enrichment | 시간 | 공항 운항·날씨 |
| python-khoa-api | place, weather | primary, weather_context | 일 / 시간 | 해수욕장·해양 지수. C03에서 근거 source 없는 coastal notice 계획 폐기 |
| python-airkorea-api | weather | weather_context | **Map 적재 없음(ADR-105)** | 2026-10-01 제거. 날씨·대기질은 kor-travel-weather가 소유 |
| python-krforest-api | place, route, notice | primary | 월 1회 / 하루 6회 | 휴양림(신원만 — 원천 호출은 2026-12-02부터 python-datagokr-api 공개 파일)·수목원·등산로·둘레길, 산사태 발령·해제. 산악기상·산불위험(weather)은 2026-10-01 제거(ADR-105) |
| python-knps-api | place, route, area, weather | primary | 월/분기/연 (파일 데이터) | keyless file-only. 국립공원 경계·탐방로·선형시설·시설·위험지역·특별보호구역·문화자원·대피소 (`docs/etl/knps-feature-etl.md`, ADR-028 amendment) |
| python-krheritage-api | place, area, event | primary | 주 (place/area), 일 (event) | media → RustFS |
| python-kasi-api | (calendar) | (system) | 주 1회 | 공휴일/달력 (PinVi utility) |
| python-datagokr-api (data.go.kr-standard/fileData) | event, place, route | primary | 표준데이터별 / fileData별 | 표준데이터 9종(공개 파일 8 — 휴양림은 `krforest_recreation_forests` 신원으로 적재) + curated fileData 4종. 본 lib에서 직접 사용 (ADR-042/T-223b) — 위 첫 행 참조 |
| python-mcst-api | place | primary | 주 (파일데이터 CSV) | keyless 파일 다운로드(#395). 세계음식점/서점류/레저·캠핑/미디어 촬영지/골프장 등 13 dataset — MOIS dedup pair는 실데이터 확인 후 (`docs/etl/mcst-feature-etl.md` §7) |
| seoulgokr (python-seoulgokr-api) | place | primary | 월 1회 | 서울 책방 OA-21062 하나. dataset_key·provider 신원은 `python-datagokr-api`/`datagokr_seoul_bookstores` 그대로(위 fileData 행) — 원천 호출만 이 lib |
| kakao-local-api | place | enrichment | on-demand | 전화번호 보강 |
| naver-search-api | place | enrichment | on-demand | 전화번호 보강 |
| google-places-api-new | place | enrichment | on-demand | 전화번호 보강 (Text Search New) |
| kor-travel-geo | (geocoder) | base_address, base_coordinate | on-demand | 주소·좌표 보강. `kortravelmap.geocoding.KorTravelGeoRestClient`가 REST v2 `POST /v2/reverse`, `POST /v2/geocode` 호출. 로컬 FastAPI 기본 `http://127.0.0.1:12501` |
| ~~python-kraddr-base~~ | — | — | — | **ADR-041 (PR#37, 2026-05-28) 흡수 완료**. `Address` DTO + `core/address.py` utility는 본 lib로 이전. `PlaceCoordinate`는 명시적 제외 (좌표는 `Coordinate` 단일). archive 후보. |

## 5. provider 모듈 표준 구조

`src/kortravelmap/providers/<name>.py`:

```python
"""<provider> 변환 모듈.

라이브러리는 <python-NAME-api>의 public client/typed model을 직접 사용하고,
본 모듈에서 raw → DTO 변환만 수행한다 (ADR-006).
"""
from __future__ import annotations

from kortravelmap.dto import (
    Feature, FeatureKind, FeatureStatus,
    PlaceDetail,  # or EventDetail / ...
    SourceRecord, SourceLink, SourceRole,
    RawDataRef, FeatureBundle,
)
from kortravelmap.core.ids import make_feature_id, make_source_record_key, make_payload_hash
from kortravelmap.core.providers import normalize_provider_name

PROVIDER: Final[str] = "python-<NAME>-api"
DATASET_KEY: Final[str] = "<short>_<dataset>"
SOURCE_ENTITY_TYPE: Final[str] = "<entity_type>"
CATEGORY: Final[str] = "<PlaceCategoryCode value>"
MARKER_ICON: Final[str] = "<maki>"
MARKER_COLOR: Final[str] = "P-NN"
FULL_SCAN_INTERVAL_DAYS: Final[int] = 7  # 또는 1, 30 ...


def <entity>_to_bundle(item: <ProviderTypedModel>, *, fetched_at: datetime) -> FeatureBundle:
    """provider typed model → FeatureBundle.
    
    순수 함수. 부수효과 없음. DB/HTTP/파일시스템 의존 없음.
    """
    raw = item.model_dump()                      # provider model이 pydantic이라면
    payload_hash = make_payload_hash(raw)
    source_record_key = make_source_record_key(
        provider=PROVIDER,
        dataset_key=DATASET_KEY,
        source_entity_type=SOURCE_ENTITY_TYPE,
        source_entity_id=str(item.id),
        raw_payload_hash=payload_hash,
    )
    feature_id = make_feature_id(
        bjd_code=_extract_bjd(item),             # provider 모델에서 추출
        kind=FeatureKind.PLACE,
        category=CATEGORY,
        source_type=SOURCE_ENTITY_TYPE,
        source_natural_key=str(item.id),
    )
    feature = Feature(
        feature_id=feature_id,
        kind=FeatureKind.PLACE,
        name=item.name,
        coord=_coord(item),
        address=_address(item),
        category=CATEGORY,
        marker_icon=MARKER_ICON,
        marker_color=MARKER_COLOR,
        raw_refs=[RawDataRef(
            provider=PROVIDER,
            dataset_key=DATASET_KEY,
            source_entity_id=str(item.id),
            source_role=SourceRole.PRIMARY,
            fetched_at=fetched_at,
            payload_hash=payload_hash,
        )],
    )
    detail = PlaceDetail(
        feature_id=feature_id,
        place_kind="...",
        phones=[item.tel] if item.tel else [],
        # ...
    )
    feature.detail = detail
    source_record = SourceRecord(
        provider=PROVIDER, dataset_key=DATASET_KEY,
        source_entity_type=SOURCE_ENTITY_TYPE, source_entity_id=str(item.id),
        raw_payload_hash=payload_hash,
        raw_data=raw,
        fetched_at=fetched_at,
        source_record_key=source_record_key,
    )
    source_link = SourceLink(
        feature_id=feature_id,
        source_record_key=source_record_key,
        source_role=SourceRole.PRIMARY,
        match_method="natural_key",
        confidence=100,
    )
    return FeatureBundle(
        feature=feature,
        source_record=source_record,
        source_link=source_link,
    )


def <entity>_to_bundles(items: Iterable[<ProviderTypedModel>],
                        *, fetched_at: datetime | None = None) -> Iterator[FeatureBundle]:
    ts = fetched_at or kst_now()
    for item in items:
        yield <entity>_to_bundle(item, fetched_at=ts)
```

## 6. 변환 함수 검증 룰

각 provider 변환 함수는 다음을 만족해야 한다:

- **결정성** — 같은 입력 → 같은 `source_record_key`, `payload_hash`는 무조건 성립한다.
  `feature_id`의 결정성은 **조건부**다: `make_feature_id`가 `bjd_code`를 임베딩하므로,
  source-native 법정동 코드를 가진 provider(MOIS)만 무조건 안정적이고, reverse-geocode로
  bjd를 채우는 provider는 geocoder 가용성/출력 안정성에 의존한다 (§6.1 참조).
- **순수성** — DB/HTTP/파일시스템 의존 없음. 시간은 인자로 받음.
- **idempotent** — 결과 bundle을 두 번 적재해도 row 1개 (`ON CONFLICT DO
  UPDATE`).
- **좌표 검증** — 한국 영역 밖이면 `coord=None` + `data_integrity_violations`에
  `violation_type='F1_coord_outside_bjd'` 또는 `'coord_outside_korea'` 기록.
- **payload 보존** — `SourceRecord.raw_data`에 provider 원문 dict 전체.
  `raw_payload_hash`가 다르면 새 source_record (schema drift 감지).
- **media URL** — PR#26 최소 `FeatureBundle`에는 포함하지 않는다.
  `FeatureFileSource` DTO가 구현되는 후속 PR에서 리스트로 모으고, 실제 업로드는
  `client.upload_feature_files(sources)`가 별도 단계에서 수행.

### 6.1 feature_id 안정성 (조건부 결정성)

`make_feature_id`는 `bjd_code`(법정동 코드)와 `category`를 feature_id에 임베딩한다.
따라서 feature_id의 결정성은 bjd_code를 어떻게 얻느냐에 달려 있다.

- **무조건 안정 (1종)**: `python-mois-api`만 source payload에 법정동 코드를
  native로 들고 있어, geocoder 없이도 같은 입력 → 같은 feature_id가 무조건 성립한다.
- **조건부 안정 (~10종)**: `knps`, `krheritage`, `mcst`, `krforest`,
  `datagokr_file_data`, `khoa`, `krairport`, `opinet`, `standard_data`
  계열은 source에 bjd_code가 없어 **reverse-geocode로 bjd를 채운다**. 따라서
  feature_id 결정성은 geocoder(kor-travel-geo REST v2)의 **가용성 + 출력 안정성**에
  조건부다. geocoder가 응답하지 않거나 같은 좌표에 대해 다른 bjd를 돌려주면
  같은 source 입력이라도 feature_id가 달라질 수 있다.
- **함의**: 위 §6의 "같은 입력 → 같은 feature_id"는 MOIS에서만 무조건 참이고,
  나머지 provider에서는 geocoder 상태를 고정한 전제에서만 성립한다. 이 패턴의
  완화책(concierge anchoring)은 ADR-057을 참조하고, 알려진 갭은
  `docs/reports/full-consistency-audit-2026-06-16.md` F-01에 정리돼 있다.

## 7. 적재 흐름

```python
# kor-travel-map Dagster asset 측
async with AsyncKorTravelMapClient(engine=engine, file_store=store, providers={...}) as client:
    # 1. provider 호출 (provider 라이브러리 직접 사용)
    items = list(visitkorea_client.search_festival(...))
    
    # 2. 변환 (라이브러리 facade)
    bundles = list(client.providers.visitkorea.festival_to_bundles(items))
    
    # 3. DB 적재
    result = await client.load_feature_bundles(bundles)
    
    # 4. sync state 갱신
    await client.upsert_sync_state(ProviderSyncState(
        provider="python-visitkorea-api",
        dataset_key="visitkorea_festival_events",
        last_success_at=kst_now(),
        cursor={"last_pageNo": items[-1].pageNo if items else None},
    ))
```

### 7.1 행사 필수 정보 격리와 자동 해제 (T-EVENT-QUARANTINE-RELEASE, 2026-12-04)

**결정(소유자 승인): 자동 해제.** 기간(`starts_on`·`ends_on`)이나 장소(`venue_name`)가 없는
행사는 `provider_event_required_details_v1`로 격리한다(#1447). 나중 적재에서 원천이 그 결손을
채우면 **이 사유로 들어간 격리만** 적재 경로가 푼다. 대상 dataset은 `krheritage_event_list`와
`visitkorea_festivals`(`feature_repo._EVENT_QUALITY_SCOPES`)다.

- **사유의 저장**: 품질 축은 `valid|quarantined` 한 값이고 사유는 append-only
  `feature.feature_state_transitions`에만 있다(ADR-090). 그래서 "이 행의 격리 사유"는
  **격리에 들어간 마지막 전이**(`to_quality_state='quarantined'`, 직전이 quarantined가 아님)의
  `reason_code`다. 새 열·migration은 두지 않는다.
- **해제 조건**(모두 참): 현재 원본 head로 재투영 중이고 lifecycle이 active, 관리자 override가 반영된
  최종 `feature_events`에 세 필드가 다 있고, 격리 진입 전이가 `provider_sync`·이 사유·**같은
  dataset**이며, 그 뒤 provider 아닌 주체(`admin`·`merge`·`system` 등)의 전이가 없다.
- **유지**: 관리자 격리, 다른 사유의 격리, 그리고
  이 사유로 격리된 뒤 운영자가 상태를 건드린 행(다중 사유). 품질 축이 한 값이라 "이 사유만
  지운다"는 상태를 바꾸지 않는 것이다 — 남은 판단의 주인이 풀 때까지 격리로 남는다.
- **대칭**: 해제된 행이 다시 결손이면 같은 사유로 다시 격리한다(관리자가 `valid`로 바꾼 행도 —
  #1447부터의 동작 그대로). 축제는 이 변경 전 기존 행 재검사가 없었고 이제 같은 규칙을 따른다.
- **첫 생성**: 변환이 격리로 내는 행사(결손뿐)는 생성 전이도 `provider_initial`이 아니라 이
  사유로 남긴다. 이 변경 **전** 생성된 행의 `provider_initial` 생성 격리(같은 dataset·직전 상태 없음)도
  **같은 사유로 본다**(소유자 결정 2026-12-04 "풀 것") — 두 scope의 변환이 격리를 내는 경우는 필수 정보
  결손뿐이기 때문이다(#1447·#1482 외 다른 provider 격리 경로 없음). 해제 audit의
  `quarantine_reason_code`가 `provider_initial`로 남아 구분된다.
- **audit**: 해제는 `provider_sync` 전이(principal은 DB가 dataset에서 파생하는 `provider:…` — 사람
  아닌 적재 주체, 근거 원본 receipt 포함), reason `provider_event_required_details_released_v1`,
  `causation_ref`는 JSON `{"became_present": [...], "quarantine_reason_code": "...",
  "quarantine_transition_id": N, "released_reason": "provider_event_required_details_v1"}`. 격리 전이의 `causation_ref`는
  `{"missing_fields": [...]}`다. 이 기록 전의 격리(2026-11 재투영 격리 포함)는 결손 필드를 남기지
  않았으므로 해제 때 `became_present`는 `null`(모름)이다 — 지어내지 않는다. admin 상세 timeline은
  지금 `causation_ref`를 그리지 않는다(API 응답·SQL에서 본다).
- **운영자 판단**: 이미 격리된 행에 `quality=quarantined` PATCH는 no-op이라 거부된다. 원천이 채워도
  격리로 묶어 두려면 다른 축을 바꾸는 상태 전이(예: publication `suppressed`)를 남긴다 — provider 아닌
  전이가 하나라도 있으면 자동 해제하지 않는다(보수적: publication만 바꾼 전이도 막는다). 반대로 자동
  해제에 맡기려면 운영자가 직접 `valid`로 푼다. 관리자 field override가 기간·장소를 채운 경우도
  "최종 표시 정보가 완전"이므로 다음 적재가 푼다(audit는 provider_sync로 남는다 — 격리 판정과 같은 기준).
- **KHA 장소 보완 = 대체 + 옛 행 은퇴**: 국가유산 행사 자연키(프로그램 키)는 행사명·단체·주소·**장소**를
  포함한다. 원천이 장소를 채우면 같은 entity가 아니라 **새 Feature**가 생긴다(해제는 기간이 채워진 경우만;
  축제 자연키는 `content_id`라 둘 다 해제). KHA 행사 적재는 부재 은퇴를 하지 않으므로 소유자 결정
  (2026-12-04 "예전꺼 정리")대로 KHA 적재 transaction이 장소 없는 옛 Feature를 **후계가 있을 때만**
  은퇴시킨다(`retire_placeless_events_superseded_by_venue`, 결과 metadata `superseded_retired`).
  - 같은 행사의 판정: 두 Feature의 현재 원본 회차 행(`raw_data.sessions[]`) 가운데 provider 회차 키
    `seqNo::sDate::eDate`(provider `occurrence_key`와 같은 축) 또는 행사명·시도·시군구·주관 단체·기간
    `subTitle::sido::gugun::groupName::sDate::eDate`가 하나라도 같다. 행사명+기간만으로는 다른 향교·지역의
    같은 이름 행사가 겹친다(prod 106키, 예: "인의예지 놀이마당") — 시도·시군구는 장소가 비어도 회차 행에 있다. 후계는 장소가 있는 active KHA 행사 Feature다(여럿이면 feature_id 순 첫 것).
  - 옛 행 조건: active·장소 없음·이 사유(또는 옛 `provider_initial` 생성 격리)로 격리 중·그 뒤 운영자
    전이 없음·**이번 snapshot에 다시 오지 않음**(다시 오면 다음 적재가 재활성해 flap한다). 주소 검증으로
    이번에 싣지 못한 행도 snapshot에 있던 것으로 보고, 적재할 행이 하나도 없으면(원천 장애일 수 있다)
    아무것도 은퇴시키지 않는다.
  - 전이: 옛 Feature 자신의 현재 원본 증거로 `provider_sync`, `(retired, suppressed, 품질 그대로)`,
    reason `provider_event_superseded_by_venue_v1`, `causation_ref`
    `{"matched_occurrence_key": "...", "successor_feature_id": "<uuid>"}`. provider 은퇴라 lifecycle
    override를 만들지 않는다 — 원천이 장소 없는 행을 다시 보내면 종전처럼 재활성된다.
  - 후계가 없으면 아무것도 하지 않는다 — 옛 행은 격리로 남는다.

**배포 뒤 확인.** 2026-11-04 모의 측정의 85건(KHA 장소 없음 82 등)은 낡은 기준이다. 2026-12-04 prod
읽기 전용 확인: 격리 중 KHA 행사는 **4건**(모두 생성 시 `provider_initial` 격리, 여전히 장소 없음)이고 후계는
**0건**이다. 그래서 다음 적재의 예상 효과는 원천이 채운 경우에 한해 **최대 4건 해제**, 후계 은퇴는 **오늘 기준
0건**이다. 배포 직전에 아래 0)~2b)를 돌려 이 수를 다시 적는다.

```sql
-- 0) 배포 직전 audit watermark(뒤 쿼리는 이 값 이후만 본다 — PK 범위 스캔)
SELECT max(transition_id) AS watermark FROM feature.feature_state_transitions;

-- 1) 배포 직전 격리 중 행사와 그 격리 진입 사유. 규칙이 건드릴 수 있는 행 = transition_kind
--    provider_sync이고 reason_code가 v1 또는 (provider_initial·from_quality_state NULL)이며
--    operator_touched=false. reason_code별로 세면 "옛 provider_initial 규칙(결정 1)"이 건드릴 수를 본다.
--    격리 행사부터 고르고 feature_id 인덱스로 audit를 찾는다. 결과 feature_id는 보관한다.
SELECT f.feature_id, e.reason_code, e.transition_kind, e.from_quality_state,
       EXISTS (SELECT 1 FROM feature.feature_state_transitions l
               WHERE l.feature_id = f.feature_id AND l.transition_id > e.transition_id
                 AND l.transition_kind <> 'provider_sync') AS operator_touched
FROM feature.features f
CROSS JOIN LATERAL (
  SELECT t.transition_id, t.transition_kind, t.reason_code, t.from_quality_state
  FROM feature.feature_state_transitions t
  WHERE t.feature_id = f.feature_id AND t.to_quality_state = 'quarantined'
    AND t.from_quality_state IS DISTINCT FROM 'quarantined'
  ORDER BY t.transition_id DESC LIMIT 1) e
WHERE f.kind = 'event' AND f.quality_state = 'quarantined' AND f.lifecycle_state = 'active';

-- 2) 축제 scope 추가로 다음 적재에 새로 격리될 기존 valid 축제 수
SELECT count(*) FROM feature.features f
JOIN feature.feature_events ev USING (feature_id)
JOIN provider_sync.source_links sl ON sl.feature_id = f.feature_id AND sl.source_role = 'primary'
JOIN provider_sync.source_entities se USING (source_entity_key)
JOIN provider_sync.provider_datasets d USING (provider_dataset_id)
WHERE d.dataset_key = 'visitkorea_festivals' AND f.lifecycle_state = 'active'
  AND f.quality_state = 'valid'
  AND (ev.starts_on IS NULL OR ev.ends_on IS NULL OR btrim(coalesce(ev.venue_name, '')) = '');

-- 2b) 결정 2(장소 없는 옛 KHA 은퇴)가 지금 상태로 건드릴 수: 장소 없는 격리 KHA 행사 중
--     같은 회차 키(seqNo::sDate::eDate 또는 subTitle::sido::gugun::groupName::sDate::eDate)의
--     장소 있는 active KHA 행사가 있는 것.
--     (운영자 전이·snapshot 재등장 조건은 적재 때 함수가 더 거른다 — 이 수는 상한이다.)
WITH kha AS (
  SELECT f.feature_id, btrim(coalesce(ev.venue_name, '')) = '' AS placeless, f.quality_state,
         r.raw_data
  FROM provider_sync.provider_datasets d
  JOIN provider_sync.source_entities se ON se.provider_dataset_id = d.provider_dataset_id
  JOIN provider_sync.source_entity_heads h ON h.source_entity_key = se.source_entity_key
  JOIN provider_sync.source_records r ON r.source_record_key = h.current_source_record_key
  JOIN provider_sync.source_links sl
    ON sl.source_entity_key = se.source_entity_key AND sl.source_role = 'primary'
  JOIN feature.features f
    ON f.feature_id = sl.feature_id AND f.kind = 'event' AND f.lifecycle_state = 'active'
  JOIN feature.feature_events ev ON ev.feature_id = f.feature_id
  WHERE d.dataset_key = 'krheritage_event_list'),
k AS (
  SELECT kha.feature_id, x.k
  FROM kha CROSS JOIN LATERAL jsonb_array_elements(
    CASE WHEN jsonb_typeof(kha.raw_data -> 'sessions') = 'array'
         THEN kha.raw_data -> 'sessions' ELSE '[]'::jsonb END) s(row)
  CROSS JOIN LATERAL (VALUES
    (CASE WHEN btrim(coalesce(s.row ->> 'seqNo', '')) <> '' THEN 'sn:' || btrim(s.row ->> 'seqNo')
          || '::' || coalesce(s.row ->> 'sDate', '') || '::' || coalesce(s.row ->> 'eDate', '') END),
    (CASE WHEN btrim(coalesce(s.row ->> 'subTitle', '')) <> ''
               AND btrim(coalesce(s.row ->> 'sDate', '')) <> ''
          THEN 'title:' || btrim(s.row ->> 'subTitle')
               || '::' || btrim(coalesce(s.row ->> 'sido', ''))
               || '::' || btrim(coalesce(s.row ->> 'gugun', ''))
               || '::' || btrim(coalesce(s.row ->> 'groupName', ''))
               || '::' || (s.row ->> 'sDate') || '::' || coalesce(s.row ->> 'eDate', '') END)) x(k)
  WHERE x.k IS NOT NULL)
SELECT count(DISTINCT o.feature_id) AS placeless_with_successor,
       (SELECT count(*) FROM kha WHERE placeless AND quality_state = 'quarantined')
         AS placeless_quarantined_total
FROM kha o JOIN k ok ON ok.feature_id = o.feature_id
JOIN k nk ON nk.k = ok.k AND nk.feature_id <> o.feature_id
JOIN kha n ON n.feature_id = nk.feature_id AND NOT n.placeless
WHERE o.placeless AND o.quality_state = 'quarantined';

-- 3) 다음 KHA·축제 적재 뒤: 해제 / 재격리(기존 행) / 새 행 생성 격리 / 후계 은퇴를 나눠 센다
SELECT CASE WHEN reason_code = 'provider_event_required_details_released_v1' THEN 'released'
            WHEN reason_code = 'provider_event_superseded_by_venue_v1' THEN 'retired_superseded'
            WHEN from_quality_state IS NULL THEN 'quarantined_at_create'
            ELSE 'requarantined' END AS outcome,
       count(DISTINCT feature_id)
FROM feature.feature_state_transitions
WHERE transition_id > :watermark
  AND reason_code IN ('provider_event_required_details_released_v1',
                      'provider_event_required_details_v1',
                      'provider_event_superseded_by_venue_v1')
GROUP BY 1;
-- 1)에서 보관한 feature_id와 3)의 released·retired_superseded를 맞춰 기준 격리의 행방을 적는다.
```

## 8. enrichment provider 처리

`kakao-local-api`, `naver-search-api`, `google-places-api-new`는 enrichment
전용. (`python-mcst-api`는 T-220부터 primary place provider — §2 표 참조.)
다음 규약:

- 새 feature를 만들지 않는다 — 기존 feature를 찾아서 `SourceLink
  (source_role='enrichment')` + 필드 보강.
- 보강 대상은 명시적으로 제한 (예: place 전화번호만, 리뷰 링크만).
- 자체 좌표/주소는 신뢰도 낮음 — 기존 `coord`/`address`를 덮어쓰지 않는다
  (`source_role='correction'`로 명시 시에만 가능).
- `match_method`는 `'place_phone_search'` 등 구체적으로.

### 8.1 위키백과 보조 안내(ADR-131)

위키백과는 enrichment link를 만들지 않는다 — Feature·source link·`visitor_info`(원천 소유)를 건드리지 않고 Feature 밖
파생 표 `feature.place_wikipedia_matches`에 판정·요약을 둔다. 공개 client는 PyPI **Wikipedia-API**(`wikipediaapi`, git 핀이
아니라 PyPI 판 정확 핀 — `packages/kor-travel-map-dagster/pyproject.toml`·`docker/constraints-dagster.txt`, 라이브러리가
정확히 요구하는 `httpx`·`tenacity`·`click`도 constraints에 핀)를 `geosearch`·`extracts`에 그대로 쓴다. 라이브러리 범위 밖인
Wikidata `wbgetentities`와 MediaWiki 판 상태(`prop=info|revisions`, 50개 묶음·판 시각)는 Dagster가 공개 Action API를
`httpx`로 직접 부른다(새 adapter 저장소 없음 — 소유자 결정 2026-11-29). HTTP 200 `error` 본문은 응답 hook이 예외로 바꾸고,
`Retry-After`는 자르지 않는다. 매칭 규칙 정본은 `kortravelmap.providers.wikipedia`, 규칙 판·판정 강도는
`kortravelmap.core.wikipedia_match`.

## 9. weather provider 처리

KMA를 본축으로 두고 다른 weather provider는 같은 `valid_at`의 부가 source.
WeatherValue로 일관 적재.

| provider | weather_domain | forecast_style | timeline_bucket |
|----------|----------------|----------------|----------------|
| python-kma-api | `kma_ultra_short_nowcast` | nowcast | ultra_short |
| python-kma-api | `kma_short_forecast` | short | short |
| python-kma-api | `kma_mid_forecast` | mid | mid |
| python-krforest-api | `forest_mountain_weather` (C05B) | observed | ultra_short |
| python-krforest-api | `forest_fire_risk` (C05C) | index | short |
| python-krex-api | `rest_area_weather` | observed | ultra_short |
| python-khoa-api | `beach_marine` | index | short |
| python-airkorea-api | `air_quality` | observed | ultra_short |
| python-krairport-api | `airport_weather` | observed | ultra_short |
| data.go.kr-standard (농업기상) | `agri_weather` | observed | ultra_short |
| data.go.kr-standard (k-water sluice) | `hydro_weather` | observed | ultra_short |

상세 metric_key 매핑은 별도 문서(`weather-feature-normalization.md`,
코드 작성 단계에서 v1 docs를 v2 기준으로 정리해 옮긴다).

## 10. provider별 ETL 문서 표준 10섹션

`docs/<provider>-feature-etl.md`는 다음 10섹션 구조를 따른다:

1. 문서 정보: provider, dataset_key, FeatureKind, source_entity_type, 갱신 주기,
   entrypoint
2. 범위: 책임 분리 (provider 라이브러리 vs 본 라이브러리 vs PinVi)
3. Provider 경계: public client/typed model 직접 사용, wrapper 금지 재확인
4. Dataset 매핑: natural key, FeatureKind, detail table, source_role
5. 주소/좌표: 본 저장소 DTO (`Address`, `Coordinate`) + `core/address.py`
   utility, `kor-travel-geo` REST geocoding, match report
6. 파일: RustFS 적재 대상, FeatureFileSource 매핑
7. DB 적재: collect/load 함수, transaction owner, prune 정책
8. Dagster: PinVi가 정의하는 asset 이름, schedule
9. 검증: unit/integration/fixture 케이스
10. 후속: provider 라이브러리에서 먼저 할 일

기존 v1 docs(`docs/etl/event-feature-etl.md` 등)는 코드 작성 단계 진입 시 v2
기준으로 일괄 정리해 옮긴다 (`v1` 브랜치에서 참고).

## 11. wrapper 금지 자동 검증 (제안)

`tests/unit/test_no_provider_wrapper.py` (코드 작성 단계):

```python
def test_no_provider_wrapper_classes():
    # providers/ 모듈에는 class가 facade 외에는 정의되지 않는다.
    # 단순 함수와 dataclass만 허용.
    forbidden_class_names = (
        # *Wrapper, *Gateway, *Adapter, *Facade(except top facade)
        re.compile(r".*(Wrapper|Gateway|Adapter)$"),
    )
    for path in Path("src/kortravelmap/providers").rglob("*.py"):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                for pat in forbidden_class_names:
                    assert not pat.match(node.name), f"forbidden wrapper class: {node.name} in {path}"
```

상기 룰은 ADR-006의 자동 강제 수단으로 코드 작성 단계에서 도입.

## 12. provider 라이브러리 git URL + commit sha 핀 (status 표)

`pyproject.toml`의 `providers` extra. 특정 sha 핀은 reproducible build를
보장한다 — 업그레이드는 ADR + journal 기록. 현재 상태:

| provider | pyproject 핀 | 본 lib Protocol | 활성 PR | 메모 |
|----------|--------------|-----------------|---------|------|
| python-kraddr-base | **제거** | — | — | ADR-041 (PR#37) 흡수 완료. archive 후보 |
| kor-travel-geo | REST 서비스(직접 의존 없음) | `KorTravelGeoRestClient` + `ReverseGeocoder`/`AddressGeocoder` 콜러블 | PR#90/#123 | on-demand geocoder. 최신 로컬 FastAPI 포트 `12501` 기준 |
| python-datagokr-api | `@15663cd` | `CulturalFestivalItem` (PR#34, #374 재정렬) + `PublicSpecialStreetItem` + `PublicTraditionalMarketItem`(#1459) + `PublicCityParkItem`·`PublicRuralExperienceVillageItem`(ADR-132) + `krforest.RecreationForestItem`(→ `PublicRecreationForest`) + fileData raw 변환 | PR#34, provider PR#10·PR#26·PR#28 | `1684772`(2026-12-12, provider PR#29): public client `http_transport` 주입점(borrowed, 생략 시 종전 기본 client) — Dagster가 호출 로그 transport를 넘겨 provider 호출이 `ops.ops_call_log`에 남는다. ADR-042 1차 축제 source. `36df161`(2026-12-02, provider PR#28 squash merge commit — PR head `c68b3f5`와 트리 동일): 전국휴양림표준데이터(15013111) 공개 파일 `recreation_forest`(식별 키 휴양림명·시도명, `INSTT_*`·관리기관명·면적은 형식 변경 검사 제외) — `krforest_recreation_forests`의 원천(Open API 403). 이 핀은 PR#27(형식 변경 감지 — 검증된 공개 파일 표는 키가 사라지면 `SchemaDriftError`)도 들인다. `52d108a`(PR#26 merge commit, PR head `c62a335`과 트리 동일): 도시공원·농어촌체험휴양마을 공개 파일, 관광지 자유 표기 관대화. `26a5be3`: 주차장 시간 필드 분수값 float(provider #6, T-212e). `1967fb6`: 주차장 요금/수치 int 필드 관용 파싱. `48e458b`: T-223b fileData 4종 + 전국지역특화거리 service/model. `b8f1254`: 공용 pagination 헬퍼 추출 — **종료 조건에서 `reached_known_end` 가드가 빠지고 행 단위 `except ValidationError: continue`가 들어와** 기형 행 하나가 목록을 조용히 끊을 수 있었다. `fd099b2` **상향(2026-09-11, PR#16)**: 짧은 페이지 종료를 declared total로 조건화해 그 퇴화를 닫았다(total이 없으면 멈추지 않고 빈 페이지를 기다린다). Map의 `_iter_datagokr_standard` 우회는 **그대로 둔다** — 방어는 중복이어도 좋다 |
| python-kma-api | **제거** | — | — | ADR-104/105(2026-10-01). Map은 KMA를 부르지도 읽지도 않는다 — kor-travel-weather가 소유한다. Dagster 경로(ADR-104)·변환 Protocol·weather 적재(ADR-105)가 사라진 뒤 핀 `@4ac9a32`와 표면 manifest 항목도 걷어냈다. 이력은 git과 ADR-010/104/105 |
| python-airkorea-api | **제거** | — | — | ADR-105(2026-10-01). 대기질은 kor-travel-weather가 소유한다. 핀 `@fc5c009`와 표면 manifest 항목을 걷어냈다 |
| python-khoa-api | `@54ab501` | (후속 PR) | PR#8 | `54ab501`(2026-12-12, provider PR#17): public client `http_transport` 주입점(borrowed, 생략 시 종전 기본 client) — Dagster가 호출 로그 transport를 넘겨 provider 호출이 `ops.ops_call_log`에 남는다. `008f65e`(2026-12-03, provider PR#16): `KhoaSchemaDriftError` — 해수욕장정보 13필드(부산 실측) + totalCount 범위 안 빈 페이지. 해수욕장·해양 지수. snake_case live row 파싱 정정(khoa#5/PR#6, #378 pin bump). `3314f68`: **asyncio 전용 전환(provider PR#13)** — sync `oceans_beach_info()`/`close()` 제거. Map `fetch_khoa_beaches`가 async generator로 이동하고 `aoceans_beach_info`/`aclose`를 쓴다. `20c7207`: `serviceKey`를 보내는 ODMI·해수욕장정보 기본 URL을 HTTPS로 전환(provider PR#8, T-VN-H45 후속). C03에서 46개 ODMI catalog에 notice event/model이 없음을 확인해 coastal notice 계획 폐기 |
| python-krforest-api | `@d88a87b` | `ForestSpatialFeature`, `MountainWeather`, `WildfireRiskForecast`, `LandslideForecastIssue` | PR#9 merge | `afdfab3`(2026-12-12, provider PR#17): public client `http_transport` 주입점(borrowed, 생략 시 종전 기본 client) — Dagster가 호출 로그 transport를 넘겨 provider 호출이 `ops.ops_call_log`에 남는다. `b9435e0`(2026-12-03, provider PR#16): `ForestSchemaDriftError` — 산사태 예보발령·등산로/둘레길 SHP 실측, 수목원 포인트 SHP 미검증(경고만), data.go.kr endpoint 전부 https. C05A nested SHP route + C05B typed observed weather + C05C V2 fire index + C05D issue lifecycle. provider PR#9 merge SHA 고정. `70814c9`(2026-09-19): 표준데이터 gateway가 `{header, body}` 래퍼를 벗어 산림 표준데이터 3종이 파싱에서 전멸한 것을 좁은 가지로 수용(provider PR#15) |
| python-opinet-api | `@dcfb41a` | (후속 PR) | — | Sprint 2 §2.3 PriceValue |
| python-krex-api | `@d153f3c` | `KrexTrafficNoticeItem` 재정렬 (#378) | — | Sprint 2 §2.4 multi-kind. incident → `openapi/burstInfo/realTimeSms`(apiId 0611) repoint(krex#8/PR#9) — 좌표 일부 row 보유, 종료 시각 컬럼 없음. 휴게소 유가의 `X`/`-`/`N/A` 가격 sentinel은 결측값으로 파싱. `realTimeSMSList`와 0 이상 `count`가 없는 HTTP 200 본문은 authoritative empty가 아니라 `KrexParseError`(krex#11) |
| python-visitkorea-api | `@d3fe2c6` | `VisitKoreaFestivalItem`(enrichment) + `VisitKoreaAttractionItem`(#1459) | — | `548bd51`(2026-12-12, provider PR#27): public client `http_transport` 주입점(borrowed, 생략 시 종전 기본 client) — Dagster가 호출 로그 transport를 넘겨 provider 호출이 `ops.ops_call_log`에 남는다. ADR-042: 축제는 enrichment 2차. 관광지(12)는 1차 place(`TourItem`, 신 분류 lclsSystm). 두루누비 코스(ADR-130)는 `hub.call` 원문 행 + `fetch_durunubi_gpx`(Protocol 없음, Map 쪽 `DurunubiCourseRecord`). `7a6f9c8`(2026-12-03, provider PR#26): `TourApiSchemaDriftError` — typed 목록·상세 표(실측), 원문 `call()`은 envelope(totalCount 범위 안 빈 페이지)만 |
| python-knps-api | `@ec44def` | `KnpsPointRecord`/`KnpsGeometryRecord` | PR#25 | `157c9f7`(2026-12-12, provider PR#25): public client `http_transport` 주입점(borrowed, 생략 시 종전 기본 client) — Dagster가 호출 로그 transport를 넘겨 provider 호출이 `ops.ops_call_log`에 남는다. keyless file-only, geo extra 필수. PR22 한국보호지역 SHP `.cpg`(UTF-8)·`WDPA_PID` source_id·`ORIG_NAME` 이름, 공원경계(15017313)는 3 km 버퍼임을 명시. PR18 대피소 중첩 SHP Point·ID/geometry 지문·손상 입력 사전 검증. PR19 현재 공식 배포본(평면 SHP 22건·잘린 UTF-8 필드명). PR20 이름 앞 現/舊 표식 제거(원문은 raw). ADR-028 amendment 2026-05-25. `16e3954`: trails vertex 행 → 코스 단위 LINESTRING 조립(provider PR#10). `7bf5a3f`(2026-12-03, provider PR#23): header 별칭 표(전부 실측) `KnpsSchemaDriftError`, 빈 파일 `failure_kind="empty"`, 해석 못 하는 `.prj`는 `failure_kind="crs"`. PR#24(2026-12-04, T-KNPS-TRAIL-GEOM): 탐방로 구간 `source_id`를 전부 자연키 `seg:<사무소>:<분류>:<일련>`으로(원천 관리번호가 4자리 사무소에서 뭉개져 1,277구간이 12개 선으로 이어지던 것), 끊긴 vertex 조각 이음·500 m 초과 경고 |
| python-krmount-api | `@942ff34` | `Record`·`Track` | 산행 지점·GPX | 실제 모델 변환 시험 |
| python-krheritage-api | `@eec6589` | `KrHeritageItem`/`KrHeritageItemKey` — `HeritageDetail` 재정렬 (#380), `manager`→`owner` (8cde3af) | — | `eec6589`(2026-12-12, provider PR#15): public client `http_transport` 주입점(borrowed, 생략 시 종전 기본 client) — Dagster가 호출 로그 transport를 넘겨 provider 호출이 `ops.ops_call_log`에 남는다. items+events live fetcher 배선. `1dd6702` **상향(2026-11-29, provider PR#13 0.1.2)**: typed `search.images()`(`SearchImageOpenapi` — 이미지 전부가 `<item>` 하나 안 반복이라 문서 순서로 행 복원)와 `HeritageDetail.images`. 설정 `allow_unverified_heritage_images`(기본 true, 내부 테스트 단계 — ADR-126 개정)가 켜져 있으면 fetcher가 상세마다 1콜 더 받아 붙이고(선택 필드라 Protocol 멤버가 아니라 `getattr`), 변환은 `visitor_info.unverified_images`(공공누리 유형 미확인, `imageNuri` 원값 보존)에 담는다. items는 **keyless**(khs.go.kr — transport는 apis.data.go.kr에만 serviceKey 주입). scope/상한 settings `krheritage_kind_codes`(기본 11,12,13,15,16)/`krheritage_max_items_per_run`(detail 1콜/건). event 자연키는 provider `HeritageEvent.occurrence_key`와 같은 `sn::starts_on::ends_on`(`seqNo`는 프로그램 id — 회차마다 반복), `sn` 빈 값은 `title::starts_on::place` fallback. `e1b346f` **상향(2026-10-22, provider #12 0.1.1)**: event 필드를 live 응답(`seqNo`/`sDate`/`eDate`/`subDesc`/`contact`/`sido`/`gugun` …)에 맞춤 — 그 전 핀은 전부 None을 내 prod 첫 적재가 5306/5306 `missing_address`였다. Map 변환부는 속성 → 원 payload 키 순으로 읽어 핀 전후 같은 값을 낸다. `6076b52`: 목록 응답 `result` 레벨 복합키/좌표 병합(live detail 100% 실패 수정) + 결측 key row skip(provider #5/PR#6, T-212e). `8cde3af` **상향(2026-09-11)**: `HeritageDetail.manager` 삭제 → 부모 `HeritageSummary.owner`(동일 alias `ccbaAdmin`)로 일원화 — Protocol은 이미 `owner`로 재결박돼 있다. 보류 사유였던 `iter_all` 종료 조건 퇴화(`page * size >= total` → `len(items) < page_size`, 결측 key row skip과 겹쳐 조용한 절단)는 `545a016` **상향(2026-09-11, PR#10)**으로 닫혔다 — declared total로 끝내되 **행이 아니라 페이지 수**로 센다(`page >= ceil(total/page_size)`). Map이 위임을 끊어 되찾은 권위(`fetch_krheritage_items`가 `search.list`를 `dagster/provider_pagination`의 `iter_paginated_items`로 소진)는 **그대로 둔다**. GIS 경계(geom) 보강은 후속. media → RustFS. `cd5f90a`(2026-12-03, provider PR#14): 목록·상세·이미지·행사 표(전부 실측) `SchemaDriftError`, HTTP 200 HTML 오류 page는 빈 결과가 아니라 `PayloadParseError` |
| python-krairport-api | `@fe2143b` | (Sprint 3 PR) | — | 공항 운항·날씨 |
| python-mois-api | `@5bbb9dc` | (Sprint 4 PR) | — | `5bbb9dc`(2026-12-12, provider PR#15): public client `http_transport` 주입점(borrowed, 생략 시 종전 기본 client) — Dagster가 호출 로그 transport를 넘겨 provider 호출이 `ops.ops_call_log`에 남는다. ADR-024 canonical name 정정. 4단계 lifecycle. `2fccbe2`(2026-12-03, provider PR#14): LOCALDATA 헤더 15필드(인허가 194종 실측)·날짜/좌표 값 형식 변경 → `MoisSchemaDriftError`(`retryable=False`). Phase A는 업종마다 격리(절반 이상 실패해야 op 실패, `mois_slug_failure_limit`) |
| python-kasi-api | placeholder | (Sprint 4 PR) | — | KASI 영업주기 |
| Wikipedia-API (PyPI) | `==0.16.0` (Dagster 패키지) | 없음 — 응답을 `providers.wikipedia` dataclass로 받는다 | ADR-131 | 위키백과 보조 안내(`geosearch`·`extracts`). MIT, 라이브러리가 정확히 요구하는 `httpx==0.28.1`·`tenacity==9.1.4`·`click==8.5.0`을 constraints에도 핀. `py.typed` 없음(mypy override). 재시도는 끄고(`max_retries=0`) Map이 `Retry-After`를 그대로 지킨다. Wikidata `wbgetentities`·판 상태 `prop=info|revisions`는 직접 호출 |
| python-mcst-api | `@d3a6021` | slug 메타표 13종 + 방언 4종 + `parse_kcisa_coordinates` (#395/T-223b) | T-220a~c → #395 재배선, provider PR#11 | `d3a6021`(2026-12-12, provider PR#22): public client `http_transport` 주입점(borrowed, 생략 시 종전 기본 client) — Dagster가 호출 로그 transport를 넘겨 provider 호출이 `ops.ops_call_log`에 남는다. CSV 파일 다운로드 주경로(keyless `FileDataClient`, provider #6/#7/#9). 적재 13 + 제외 3(기사형/통계 — `MCST_EXCLUDED_FILE_DATASETS`). `c011f6e`: 중고서점 OpenAPI/CSV 보강. asset 1종(slug별 분리 적재). `0f5a8fe`(2026-09-19): 아동서점 CSV 원천이 fileDataNo 282→484로 이동(provider PR#19). dedup pair는 실데이터 확인 후 등록 검토(`docs/etl/mcst-feature-etl.md` §7). `5eda5d5`(2026-12-03, provider PR#21, 기본 브랜치 `master`): CSV 열 alias 표 `McstSchemaDriftError`(`result_code="SCHEMA_DRIFT"` — fetcher가 slug 실패 사유로 그대로 싣는다) |
| seoulgokr | `@dbfa7e6` | 없음 — 원천 행(`SeoulBookstore.raw`)을 `datagokr_file_data` dialect로 넘긴다 | provider PR#2 | 서울 열린데이터광장. 저장소 `python-seoulgokr-api`, **배포 이름 `seoulgokr`**(핀도 그 이름이다). 서울 책방 OA-21062(`TbSlibBookstoreInfo`) — `iter_bookstore_pages`가 받은 행 수로 전진하며 첫 페이지 `list_total_count`와 대조(`SeoulBookstoreSnapshotError`), 열 누락은 `SeoulBookstoreSchemaError`. `dbfa7e6`은 PR#2(#3 drift guard 위) main 머지 커밋. 8088 포트에 TLS가 없어 `allow_insecure_http=True`를 명시한다 |

**형식 변경 감지(drift guard) — 2026-12-03 일괄 상향의 Map 정책.** 위 provider는 모두 "모델 필드 → 원천 키
별칭" 표(`verified` 표시)를 갖고, 선언 필드의 별칭이 응답의 **모든 행**에서 없을 때만 실패한다(값이 빈 키·일부 행의
부재·새 키는 정상). 미검증 필드만 사라지면 모드와 무관하게 경고만 낸다. 오류는 `retryable=False`(또는 분류 없음)라
`provider_call_with_retry`가 다시 부르지 않는다. **Map은 기본 `schema_drift="raise"`를 그대로 쓰고 `warn`을 넘기지
않는다** — `warn`이 바꾸는 것은 실측으로 확인된 필드뿐이고, 그것이 통째로 사라지면 모든 feature의 그 값이 비는 적재가
성공으로 나가기 때문이다(은퇴 적재에서는 데이터 손실). 미검증·불안정 경로는 이미 라이브러리가 경고로만 둔다(krforest
수목원 포인트 SHP, mois `publishers`, visitkorea 미표본 오퍼레이션). 실패의 폭은 Map 호출 지점이 정한다: mcst는 slug마다
(`McstSlugFailure`), krheritage 상세는 장소마다(이번 run에서 싣지 않고 기존 Feature 유지 — 목록 행으로 실으면 법정동이 달라져
`feature_id`가 바뀔 수 있다, 빠진 수가 min(50, 2%)를 넘으면 적재 전 실패 — 일시 장애가 과반이면 재시도 유지), mois Phase A는 업종마다(provider 오류만 격리, 성공 업종을 반영한 뒤 재시도 없이 op 실패 — 절반 이상이면 그 자리에서
멈춤, Phase B 직전 경로는 하나만 실패해도 실패), visitkorea 상세·krheritage 이미지는 항목마다 격리하고, 그 밖의 snapshot
fetcher(해수욕장·산사태·등산로·국가유산 목록/상세/행사·KNPS 파일·TourAPI 목록)는 asset 하나를 실패시킨다 — 부분
snapshot으로 은퇴시키지 않는다는 기존 규칙과 같은 방향이다. 형식 변경 실패는 step 재시도를 사지 않는다
(`raise_terminal_if_provider_schema_drift` — feature 적재 경계·MOIS sync op).
krheritage 상세는 1행 응답이라 "모든 행" 완충이 없다(실측 5건 전부 같은 25키 — khs XML 템플릿) — 그래서 위의 장소 단위
격리를 둔다. 알려진 잔여 위험(코드 변경 없음): khoa 해수욕장 13필드는 부산 표본 하나로만 실측됐다.

**상향 보류였던 핀 — 2026-09-11 해소.** 아래 두 건은 provider HEAD가 Map에 회귀를
일으켜 의도적으로 올리지 않던 것이고, `T-VN-39-PROVIDER-PAGINATION`이 **upstream에서**
고쳐 보류 사유가 사라졌다(ADR-044 — 데이터 정합성 1차 책임은 provider).

| provider | 보류였던 사유 | 어떻게 닫혔나 |
|---|---|---|
| python-datagokr-api | `services/standard.py`가 pydantic 검증 실패 행을 `except ValidationError: continue`로 **조용히 건너뛰고**, `services/pagination.py`가 종료 조건에서 `reached_known_end`(`total_count <= page_no * num_of_rows`) 논리곱을 지워 `len(items) < num_of_rows`만으로 멈췄다. 두 성질이 겹치면 만재 페이지에서 1행만 실패해도 나머지 데이터셋을 조용히 버린다. | `fd099b2`(PR#16) — 짧은 페이지 종료를 declared total로 조건화했다. total이 없으면 멈추지 않고 빈 페이지를 기다린다(tail에 요청 한 번이 더 붙는 대신 절단이 없다). 기존 `total_pages` 가드는 그대로다. |
| python-krheritage-api | `services/search.py:iter_pages`가 `page * result.size >= result.total`(권위) → `len(result.items) < page_size`(짧은 페이지 휴리스틱)로 바뀌었다. 결측 key row skip(PR#6)과 겹치면 같은 절단이 된다. | `545a016`(PR#10) — declared total로 끝내되 **행이 아니라 페이지 수**로 센다(`page >= ceil(total/page_size)`). 걸러진 행이 있어도 정확히 끝나므로 행을 세는 것보다 엄밀히 낫다. |

**Map 쪽 우회는 걷지 않는다.** `_iter_datagokr_standard`와 `fetch_krheritage_items`의 (2026-11-11: 표준데이터가 전부 공개 파일·퇴역으로 옮겨 `_iter_datagokr_standard`는 제거했다.)
`iter_paginated_items` 소진은 그대로 둔다 — 같은 성질을 두 층이 각각 보장하는 것은
중복이지 모순이 아니고, upstream이 다시 퇴화해도 Map은 서지 않는다.

`krforest`·`visitkorea`는 같은 감사를 받았으나 `page.has_next_page`(total 유래 술어)로 끝내므로 안전함을 확인했다.

**최신 sha 갱신 절차**:
1. provider 저장소에서 안정 commit sha 확인 (사용자 모니터링). **provider 기본 브랜치에 머지된 커밋만**
   핀한다 — PR head 핀은 lint job의 `scripts/check_provider_pins_merged.py`(`git merge-base --is-ancestor`,
   원격 `HEAD` 기준)가 막는다. 핀은 `<dist> @ git+https://github.com/digitie/<repo>.git@<40자 SHA>` 모양이어야
   하고, 이 모양이 아닌 root `git+` 의존은 `test_every_root_git_dependency_is_read_as_a_pin`이 막는다.
2. `pyproject.toml` `[providers]` extra의 해당 라인 주석에 sha 박음.
3. **`python scripts/generate_provider_surface_manifest.py`로 표면 manifest 재생성.**
   `tests/lint/test_provider_protocol_conformance.py`가 manifest 핀과 `pyproject.toml`
   핀을 대조하므로, 재생성을 빠뜨리면 CI가 실패한다 — manifest가 낡은 provider 표면을
   보면서 통과하는 상태는 만들 수 없다.
4. 같은 게이트가 `Protocol` 멤버가 새 sha의 실모델에 있는지 확인한다. 없으면 Protocol과
   사용처를 함께 재결박한다(예: `KrHeritageItem.manager` → `owner`, `8cde3af`).
   Protocol을 새로 만들었다면 `providers/_source_models.py`에 결박 또는 **사유를 적은**
   면제를 선언해야 한다 — 선언 없는 Protocol은 게이트가 거부한다.
5. 이 표의 sha 칸을 같이 고친다. 표와 `pyproject.toml`이 어긋난 채 방치된 적이 있다
   (knps `@5e88fb4`, airkorea `@22996a4` — 둘 다 실제 핀의 조상이었다).
6. `docs/journal.md`에 sha 갱신 entry.
7. 큰 schema breaking은 provider ETL 설계 문서에 쓴다. Map의 공개 계약·식별자까지 바뀌면 ADR 대상인지
   `docs/adr/README.md`의 축 규칙·세 질문으로 판단한다.

운영 환경은 `pip install -e ".[providers]"`로 git URL을 fetch — `[providers]`
extra는 optional이므로 본 라이브러리 자체 install (`pip install -e .`)에는
영향 없음.
