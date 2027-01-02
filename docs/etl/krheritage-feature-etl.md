# krheritage-feature-etl.md — 국가유산청 → place/area/event ETL

본 문서는 국가유산청(`python-krheritage-api`) 데이터를 `place`/`area`/`event`
feature로 적재하는 ETL이다.

> **구현 현황 (2026-05-29)**: `kortravelmap.providers.krheritage` 변환 함수 구현
> 완료 — `heritage_items_to_bundles`(place/area, async + reverse_geocoder) /
> `heritage_events_to_bundles`(event). structural Protocol 입력
> (`KrHeritageItem`/`KrHeritageEvent`). `area`는 GIS `Polygon`/`MultiPolygon`
> 경계가 있을 때만 만들고, 경계 없는 사적·명승은 좌표 기반 `place`로 적재한다.
> GIS 경계가 있으면 `Feature.geom`, centroid, `area_square_meters`를 함께 채운다.
> **미구현(후속)**: §10 collect·load 오케스트레이션 / GIS 경계 fetch 배선 /
> §2.5 knps 사찰↔temple dedup.

## 1. 문서 정보

| 항목 | 값 |
|------|----|
| provider | `python-krheritage-api` (legacy alias: `python-kheritage-api`) |
| dataset_key (heritage) | `krheritage_heritage_features` (또는 `search_list`) |
| dataset_key (event) | `krheritage_event_list` (또는 `event_list`) |
| dataset_key (GIS) | `krheritage_gis_spca`, `krheritage_gis_3070426` |
| Feature.kind | `place`, `area`, `event` |
| source_entity_type | `heritage`, `heritage_event` |
| 상세 테이블 | `feature_places`, `feature_areas`, `feature_events`, `feature_files` |
| 코드 entrypoint | `kortravelmap.providers.krheritage`, `kortravelmap.heritage` |
| 갱신 주기 (place/area) | 주 1회 |
| 갱신 주기 (event) | 1일 1회 |

## 2. dataset_key 카탈로그

| dataset_key | 출처 | feature |
|-------------|------|---------|
| `krheritage_heritage_features` (alias `search_list`) | `SearchKindOpenapiList` + `SearchKindOpenapiDt` | `place` 또는 `area` |
| `krheritage_gis_spca` | `gis-heritage.go.kr/openapi/xmlService/spca.do` | 좌표/경계 보강 |
| `krheritage_gis_3070426` | 좌표/면적/규제범위/media metadata 공공데이터 GIS | `area` 경계/detail 보강 |
| `krheritage_event_list` (alias `event_list`) | `selectEventListOpenapi` | `event` |
| `15145324` (data.go.kr id) | 고시/공고 후보 | (향후) `notice` 보강 |
| `15041861` (data.go.kr id) | 무형유산 행사 후보 | (향후) `event` 보강 |

## 3. natural key

- place / area: `ccbaKdcd-ccbaAsno-ccbaCtcd` (3 코드 조합)
- event: 행사(프로그램) 키 `program::<sha256 앞 32자>` — 정규화한 행사명(`subTitle`)·주관 단체(`groupName`)·
  지역(`sido`+`gugun`)·장소(`subDesc`)에서 만든다. 행사명이 없으면 `seqNo`를 더한다(#1468 D).
  회차 날짜·`seqNo`는 키에 없다 — 원천은 회차마다 한 행이고 같은 행사가 `seqNo`를 바꿔 반복된다.
  그 이전의 회차별 키(`seqNo::시작일::종료일`, `행사명::시작일::장소`)로 남은 Feature는 적재 asset이
  비지 않은 snapshot에서 retired로 내린다.

## 4-pre. 카테고리 매핑 (`docs/architecture/category.md` §4)

| 유산 유형 | 권장 category code | Tier path |
|----------|-------------------|-----------|
| 전통사찰 | **`01070100`** `TOURISM_HERITAGE_TEMPLE` | 관광 > 국가유산 > 전통사찰 |
| 궁궐·왕릉 | **`01070200`** `TOURISM_HERITAGE_PALACE_ROYAL_TOMB` | 관광 > 국가유산 > 궁궐·왕릉 |
| 사적·기념물 | **`01070300`** `TOURISM_HERITAGE_HISTORIC_SITE` | 관광 > 국가유산 > 사적·기념물 |
| 한옥·민속마을 | **`01070400`** `TOURISM_HERITAGE_HANOK_FOLK_VILLAGE` | 관광 > 국가유산 > 한옥·민속마을 |
| 미분류 유산 (대분류만) | **`01070000`** `TOURISM_HERITAGE` | 관광 > 국가유산 |
| 천연기념물 | **`01020000`** `TOURISM_NATURAL_LANDSCAPE` | 관광 > 자연경관 |
| 명승·천연기념물 가운데 이름이 폭포·동굴인 곳 | **`01020400`** `TOURISM_NATURAL_LANDSCAPE_WATERFALL_CAVE` | 관광 > 자연경관 > 폭포·동굴 |
| 그 밖의 명승 | **`01070300`** `TOURISM_HERITAGE_HISTORIC_SITE` | 관광 > 국가유산 > 사적·기념물 |
| 무형유산 행사 | event는 카테고리 외 — `EventDetail.event_kind="intangible_heritage"` | n/a |

marker_icon: `monument` / `religious-buddhist` / `castle` / `village` (유형별).
marker_color: `P-07` (하늘색).

## 4. kind 판정 룰

| 유산 유형 | FeatureKind | 비고 |
|----------|-------------|------|
| 국보 / 보물 / 등록문화유산 | `place` | 대부분 단일 건물/객체 |
| 사적 / 사적 및 명승 / 명승 | `place` 또는 `area` | GIS 경계 없으면 좌표 기반 `place`, Polygon/MultiPolygon 경계가 있으면 `area` |
| 매장유산 | `area` | 발굴지 구역 |
| 천연기념물 | `place` (경계 없음) / `area` (서식지/보호구역 GIS 있음) | 케이스별 |
| 무형유산 — 전수교육관/공연장 | `place` | 시설 |
| 무형유산 — 공연/교육 프로그램 | `event` | 기간성 |

`provider 분류 → kind` 매핑 함수 (`_classify_heritage_kind(item)`):
```python
def _classify_heritage_kind(item) -> FeatureKind:
    if item.ccba_kdcd in ("11", "12"):       # 국보/보물
        return FeatureKind.PLACE
    if item.ccba_kdcd in ("13", "15", "16"): # 사적/명승/천연기념물
        return FeatureKind.AREA if item.has_polygon_boundary() else FeatureKind.PLACE
    if item.ccba_kdcd in ("18", "79"):       # 국가민속문화유산/국가등록문화유산
        return FeatureKind.PLACE
    if item.ccba_kdcd in ("17", "22", "80"): # 무형유산
        return FeatureKind.PLACE
    return FeatureKind.PLACE                  # default
```

### 4.1 받는 종목과 거르는 기준

수집은 둘이다. 서로의 장소를 바꾸거나 내리지 않는다.

| 작업 | dataset | 종목 |
|---|---|---|
| `feature_place_krheritage_items` | `krheritage_heritage_features` | 국보 11, 보물 12, 사적 13, 명승 15, 천연기념물 16 |
| `feature_place_krheritage_extended_heritages` | `krheritage_extended_heritages` | 국가민속 18, 국가등록 79, 시도유형 21, 시도기념물 23, 시도민속 24, 문화유산자료 31, 시도자연유산 55 |

앞의 종목은 `krheritage_kind_codes`로 정한다. 뒤의 일곱 종목은 여기에 넣으면 실패한다.

둘째 작업은 종목마다 받아서 바로 저장한다. 한 종목이 실패해도 나머지는 이어 받고, 마지막에 실패로 끝낸다.
작은 종목부터 받는다. 세 종목이 잇달아 일시 오류로 실패하면 멈춘다. 시작한 지 두 시간이 지나면 새 종목을 시작하지 않는다. 다시
실행하면 20일 안에 저장한 종목을 건너뛰고 남은 종목부터 받는다. 상세 실패 상한은 종목의 대상 수에 맞춘다.

두 작업 모두 목록에서 행이 있어야 할 쪽이 비면 끝으로 보지 않는다. 연결 오류처럼 다시 부르고, 그래도 비면 실패로
끝낸다. 첫째 작업은 아무것도 저장하지 않고, 둘째 작업은 그 종목만 저장하지 않는다.

일곱 종목은 책·그림·불상처럼 찾아갈 자리가 없는 것이 많아 다음을 싣지 않는다.

- 지정이 해제된 행(목록의 `ccbaCncl`이 `Y`). 상세도 부르지 않는다. 전에 실은 곳이면 내린다. 그 종목의 목록을
  끝까지 받은 때에만 하고, 세 곳이 넘으면서 저장된 곳의 10%
  (`KOR_TRAVEL_MAP_STANDARD_RETIRE_MAX_ABSENT_RATIO`)도 넘으면 그 종목을 저장하지 않고 실패한다. 말없이 목록에서 빠진 곳은 내리지 않는다.
- 상세 유형분류의 소분류(`mcodeName`)가 `동산`으로 시작하는 등록문화유산.
- 대분류(`gcodeName`)가 `유물`·`기록유산`인 것. 석불·비석·석장승과 이름에 `마애`가 든 것은 원천 좌표가
  있으면 싣는다.

싣지 않은 수는 run 로그에 남는다. 이미지는 거른 뒤에만 받는다. 첫째 작업의 다섯 종목은 저장된 장소가
사라지거나 바뀌지 않게 거르지 않는다. 일곱 종목은 분류의 자연유산을 자연경관(`01020000`), 주거건축을
한옥·민속마을(`01070400`)로 보낸다.

## 5. 상세 매핑

### 5.1 place (`PlaceDetail`)

- `place_kind` ∈ `heritage_site` / `natural_heritage`(명승 15·천연기념물 16·시도자연유산 55) /
  `intangible_heritage_venue`(무형유산 17·22·80)
- 종목코드는 국가유산청 목록 응답의 `ccmaName`을 따른다. 15는 명승, 16은 천연기념물, 31은 문화유산자료다.
  두 코드를 바꿔 읽어 적재한 행은 다음 정기 수집에서 분류와 `place_kind`를 고친다. Feature 번호는 그대로다.
- payload: 지정일, 관리자, 유산유형, provider 분류

### 5.2 area (`AreaDetail`)

- `area_kind` ∈ `heritage_area` / `natural_heritage_area` / `buried_heritage_area`
- `boundary_source` ∈ `gis_3070426` / `gis_spca`
- `area_square_meters`: 면적 (m²)
- `regulation_scope`: 보호/규제 범위
- `administrative_office`: 관리기관
- `feature.feature_areas.geom`: GIS `GeoFeature.geometry`를 PostGIS MultiPolygon으로
  (`MULTIPOLYGON(4326)` NOT NULL, ADR-086)

### 5.3 event (`EventDetail`)

- `event_kind`: `"heritage_event"`
- `starts_on`/`ends_on`: 회차 시작일의 최소 ~ 종료일의 최대
- `venue_name`, `tel`: 장소 원문/첫 연락처
- `content_id`: 행사 키(§3)
- `payload.sessions`: 회차 기간 목록(`starts_on`/`ends_on`, 시간순·중복 제거), `payload.seq_nos`,
  `payload.schedule_texts`(원 `subDate` — 요일·시간 문구), `payload.group_name`
- `payload.coordinate_source`: `provider` / `venue_feature`(+`venue_feature_id`·`venue_feature_name`) /
  `address_geocode`
- `SourceRecord.raw_data`: `{"sessions": [원 행…]}` (같은 행이 여러 달 응답에 다시 와도 한 번)
- `area_code`/`sigungu_code`: 행정구역 코드 (있으면)

## 6. 좌표·주소

- 좌표: `longitude`/`latitude` (WGS84). `gis_spca`/`gis_3070426`에서 보강.
  북한에 있는 유산은 원천 좌표가 없고, 주소로도 찾지 않아 좌표 없이 적재한다(`address-geocoding.md` §1).
- 주소: `location_text` 또는 GIS `properties.address`.
- reverse geocoder 권장 — 정확한 `legal_dong_code` 보강.
- event 좌표(#1468 D): 원천에 좌표·번지 주소가 없다. (1) 장소 문자열을 조각으로 나눠(`,`·`/`·" 및 "·
  " 또는 ", 괄호·"일원/일대/주변/내/앞/등/외" 제거) 앞 조각부터 같은 시도·시군구의 **이름이 같은** 좌표 있는
  공개 장소 Feature를 찾는다(`core/venue_match.py`, 후보는 `infra/venue_candidates_repo.py`의 trigram
  `ILIKE`). 국가유산 본체 우선, 동명 후보가 1 km보다 흩어지면 고르지 않는다. 일반 시설 낱말뿐인
  조각("기념관"·"행사장")은 보지 않는다. 빌린 점은 reverse가 법정동을 확인할 때만 쓴다(아니면 버린다). (2) 못 찾으면 번지가 든
  조각만 kor-travel-geo 정지오코딩(`geocode_missing_coordinate`). 2026-11-10 prod 표본으로 1,316개
  행사 중 310개(23.6%, 국가유산 본체 136)가 (1)로 좌표를 얻는다 — 나머지는 향교·서원·고택 등 Map에
  아직 없는 장소다.

## 7. 미디어 (RustFS)

```python
def krheritage_to_file_sources(item, *, feature_id, source_record_key):
    sources = []
    for i, img in enumerate(item.images or []):
        sources.append(FeatureFileSource(
            feature_id=feature_id, source_url=img.image_url,
            role="primary" if i == 0 else "gallery",
            display_order=i, file_type="image",
            alt_text=img.image_description,
            provider="python-krheritage-api",
            dataset_key="krheritage_heritage_features",
            source_record_key=source_record_key,
        ))
    for v in item.videos or []:
        sources.append(FeatureFileSource(
            feature_id=feature_id, source_url=v.video_url,
            file_type="video", role="gallery", display_order=len(sources),
            provider="python-krheritage-api",
            dataset_key="krheritage_heritage_features",
            source_record_key=source_record_key,
        ))
    for a in item.narrations or []:
        sources.append(FeatureFileSource(
            feature_id=feature_id, source_url=a.audio_url,
            file_type="audio", role="gallery", display_order=len(sources),
            provider="python-krheritage-api",
            dataset_key="krheritage_heritage_features",
            source_record_key=source_record_key,
        ))
    for doc in item.files or []:
        if doc.file_url.lower().endswith(".pdf"):
            sources.append(FeatureFileSource(
                feature_id=feature_id, source_url=doc.file_url,
                file_type="document", content_type="application/pdf",
                role="gallery", display_order=len(sources),
                provider="python-krheritage-api",
                dataset_key="krheritage_heritage_features",
                source_record_key=source_record_key,
            ))
    return sources
```

## 8. provider client 호출

- place/area: `client.heritage.aiter_all_details(...)` 또는
  `client.search.aiter_all_details(...)`
- event: `client.event.aiter_months(months_back=1, months_ahead=3, ...)`
- GIS: `await client.gis.spca(...)` → `GeoFeatureCollection`

## 9. Run config keys

```python
{
    "page_size": 100,
    "max_pages": None,
    "ccba_kdcd": None,              # 유산 종류 코드 필터
    "ccba_ctcd": None,              # 시도 코드 필터
    "ccba_asno": None,              # 지정번호 필터
    "st_ccba_asdt": None,           # 지정일 시작
    "st_ccba_aedt": None,           # 지정일 종료
    "ccba_cndt": None,              # 시군구 코드
    "ccba_mnm1": None,              # 명칭 부분 일치
    "search_year": None,            # event 검색 연도
    "search_month": None,           # event 검색 월
    "months_back": 1,               # event 과거 N개월
    "months_ahead": 3,              # event 미래 N개월
}
```

camelCase API key는 provider 호출 직전에 snake_case로 변환.

## 10. DB 적재

```python
from kortravelmap.heritage import (
    collect_krheritage_heritage_features,
    load_krheritage_heritage_result,
    collect_krheritage_events,
    load_krheritage_event_result,
)

# place/area
result = await collect_krheritage_heritage_features(
    client, run, reverse_geocoder=reverse, rustfs_store=store,
)
await load_krheritage_heritage_result(async_session, result, rustfs_store=store)
await async_session.commit()

# event
event_result = await collect_krheritage_events(
    client, run, reverse_geocoder=reverse,
)
await load_krheritage_event_result(async_session, event_result)
await async_session.commit()
```

## 11. Dagster

| 항목 | place/area | event |
|------|-----------|-------|
| asset 이름 | `feature_place_krheritage_heritage` + `feature_area_krheritage_gis_spca` | `feature_event_krheritage_events` |
| JOB_SPEC | `kortravelmap.providers.krheritage.HERITAGE_JOB_SPEC` | `EVENT_JOB_SPEC` |
| suggested cron | `0 2 * * 1` (주 1회 월요일) | `0 3 * * *` (일 1회) |
| group | `features_place` + `features_area` | `features_event` |
| ConcurrencyConfig | `krheritage_api: max_concurrent=1` | 동일 |

## 12. provider_sync_state cursor 예시

```python
ProviderSyncState(
    provider="python-krheritage-api",
    dataset_key="search_list",
    sync_scope="global",
    cursor={"last_page_no": 25, "last_ccba_kdcd": "11"},
)
```

## 13. API 키 환경변수

```
KHERITAGE_API_KEY=...                    # 옛 이름 (호환)
KRHERITAGE_API_KEY=...                   # 권장
DATA_GO_KR_SERVICE_KEY=...               # data.go.kr 통합 키
```

## 14. 검증

### 14.1 fixture (≥ 3)

- `heritage_place_national_treasure.json` — 국보 (place)
- `heritage_area_with_boundary.json` — 사적 (area + geometry)
- `heritage_event_monthly.json` — 무형유산 행사 (event)
- `heritage_place_natural_monument_no_boundary.json` — 천연기념물 (place fallback)
- `heritage_with_pdf_attachment.json` — 문서 첨부 적재

### 14.2 통합 테스트

- place/area kind 판정 (`_classify_heritage_kind`) 분기 전수 검증
- area의 GeoJSON → `feature.feature_areas.geom` PostGIS MULTIPOLYGON 적재
- GIS spca 응답으로 area 면적 보강 (`area_square_meters` 갱신)

## 15. 후속

- 무형유산 행사 dataset (`15041861`) 통합
- 고시/공고 dataset (`15145324`) → notice 변환
- GIS 데이터 정합성 (T-201 케이스 F3: 면적 비교)
