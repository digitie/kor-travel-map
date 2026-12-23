# standard-data-feature-etl.md — data.go.kr 표준데이터 5종 ETL

본 문서는 공공데이터포털 표준데이터 5종 전용 ETL이다. 별도 provider 라이브러리
없이 본 저장소 내부의 bounded asyncio client (`kortravelmap.standard_data`)로
처리한다. **범용 data.go.kr gateway로 확장 X**.

> 도시공원·농어촌체험휴양마을·관광지 지정 속성 설계의 원문(종전 ADR-132)은
> [standard-data-parks-villages.md](standard-data-parks-villages.md)에 2026-12-01 기준 기록으로 있다 — 이 문서의
> `ADR-132 결정 N`은 그 원문의 번호다. 규칙·스펙의 현행 정본은 이 문서이고, 바꿀 때는 이 문서를 고친다.

## 1. 문서 정보

| 항목 | 값 |
|------|----|
| provider | `data.go.kr-standard` (canonical) |
| 코드 entrypoint | `kortravelmap.standard_data` |
| 코드 구조 | `catalog.py` / `client.py` / `etl.py` / `exceptions.py` |
| 갱신 주기 | dataset별 (월 / 반기 / 연 / 주) |

## 2. 5종 dataset (카테고리 매핑 포함)

| dataset_key | data.go.kr id | Feature.kind | category | 권장 갱신 |
|-------------|--------------|--------------|----------|-----------|
| `standard_tourism_roads` | `15017321` | `route` | **`01020103`** `TOURISM_NATURAL_LANDSCAPE_MOUNTAIN_VALLEY_FOREST_TRAIL` 또는 `01080500` `TOURISM_ACTIVITY_TREKKING` (route_type별 분기) | 연 1회 full + 월 1회 metadata probe |
| `datagokr_museums` | `15017323` | `place` | **`01040000`** `TOURISM_CULTURAL_FACILITY` (fclty_type으로 박물관 `01040100`/미술관 `01040200` 정밀화) | 연 1회 |
| `datagokr_parking_lots` | `15012896` | `place` | **`06010000`** `TRANSPORT_PARKING` | 반기 1회 |
| `datagokr_tourist_attractions` | `15021141` | `place` (경계 source 확인 후 `area` 후보) | **`01000000`** `TOURISM` (대분류, 세부는 trrsrt_se로 분기) | 연 1회 |
| ~~`datagokr_cultural_festivals`~~ | `15013104` | ~~`event`~~ | **퇴역(2026-11-10, migration 449)** — 축제 원천은 TourAPI다(`docs/etl/event-feature-etl.md` §0). dataset 비활성·operation 꺼짐, 기존 Feature는 퇴역 | — |
| `datagokr_traditional_markets` | `15012894` | `place` | **`05070000`** `CONVENIENCE_TRADITIONAL_MARKET` (§7.6) | 월 1회(원천 연간 갱신, 기관 등록분 매월 초 병합) |
| `datagokr_city_parks` | `15012890` | `place` | **`01050200`** `TOURISM_NATURE_PARK` (§7.8, 세부 공원구분은 `facility_info.park_se`) | 월 1회(원천 연간 갱신, 기관 등록분 매월 초 병합) |
| `datagokr_rural_experience_villages` | `15013113` | `place` | **`01080600`** `TOURISM_ACTIVITY_RURAL_EXPERIENCE_VILLAGE` (§7.9) | 월 1회(원천 반기 갱신) |
| ~~전국체육시설표준데이터~~ | `15096288` | — | **포털 공개 파일 없음**(헤더 `totalCount` 0, 제공형태 REST뿐, 2026-11-29) — 적재하지 않는다(ADR-132) | — |

자세한 Tier 1~4 트리는 `docs/architecture/category.md` §4.

## 3. 모듈 구조

```
src/kortravelmap/standard_data/
  __init__.py
  catalog.py        — dataset id, endpoint URL, feature kind, 갱신 주기
  client.py         — StandardDataClient (async), fetch_page, iter_pages, debug_dataset
  etl.py            — raw row → DTO 변환 + EtlJobSpec
  exceptions.py     — StandardDataClientError, StandardDataConfigError, StandardDataParseError
```

## 4. catalog.py

```python
@dataclass(frozen=True)
class StandardDataset:
    key: str                                  # dataset_key (e.g., "standard_tourism_roads")
    data_go_kr_id: str                        # e.g., "15017321"
    endpoint_url: str
    feature_kind: FeatureKind
    suggested_interval: timedelta
    response_format: Literal["json", "xml"] = "json"
    description: str = ""

CATALOG: dict[str, StandardDataset] = {
    "standard_tourism_roads": StandardDataset(
        key="standard_tourism_roads", data_go_kr_id="15017321",
        endpoint_url="http://api.data.go.kr/openapi/tn_pubr_public_trrsrt_tour_road_api",
        feature_kind=FeatureKind.ROUTE,
        suggested_interval=timedelta(days=365),
        description="표준 관광길 (무장애/등산/트레킹/관광길)",
    ),
    "datagokr_museums": StandardDataset(
        key="datagokr_museums", data_go_kr_id="15017323",
        endpoint_url="...",
        feature_kind=FeatureKind.PLACE, suggested_interval=timedelta(days=365),
    ),
    "datagokr_parking_lots": StandardDataset(
        key="datagokr_parking_lots", data_go_kr_id="15012896",
        endpoint_url="...",
        feature_kind=FeatureKind.PLACE, suggested_interval=timedelta(days=183),
    ),
    "datagokr_tourist_attractions": StandardDataset(
        key="datagokr_tourist_attractions", data_go_kr_id="15021141",
        endpoint_url="...",
        feature_kind=FeatureKind.PLACE, suggested_interval=timedelta(days=365),
    ),
    "standard_cultural_festivals": StandardDataset(
        key="standard_cultural_festivals", data_go_kr_id="15013104",
        endpoint_url="...",
        feature_kind=FeatureKind.EVENT, suggested_interval=timedelta(days=30),
    ),
}
```

## 5. client.py

```python
class StandardDataClient:
    def __init__(self, *, service_key: SecretStr, timeout: int = 30):
        self._service_key = service_key
        self._http = httpx.AsyncClient(timeout=timeout)
    
    async def __aenter__(self): return self
    async def __aexit__(self, *args): await self._http.aclose()
    
    async def fetch_page(self, dataset: StandardDataset, *, page_no: int = 1,
                         num_of_rows: int = 100) -> StandardDataPage:
        ...
    
    async def aiter_pages(self, dataset: StandardDataset, *, page_size: int = 100,
                          max_pages: int | None = None) -> AsyncIterator[StandardDataPage]:
        page_no = 1
        while True:
            page = await self.fetch_page(dataset, page_no=page_no, num_of_rows=page_size)
            yield page
            if max_pages and page_no >= max_pages: break
            if not page.has_more: break
            page_no += 1
    
    async def debug_dataset(self, dataset_key: str, *, page_no: int = 1,
                            num_of_rows: int = 5) -> dict:
        """raw response 한 page만 반환 (디버그 UI 용)."""
        ...
```

## 6. API key 우선순위

env 우선순위 (위가 더 우선):
1. `DATAGOKR_API_KEY`
2. `DATA_GO_KR_SERVICE_KEY`
3. `PUBLIC_DATA_SERVICE_KEY`
4. `SERVICE_KEY`

JSON/XML 모두 파싱 (provider별로 응답 format 차이).

## 7. etl.py 변환

### 7.1 tourism_roads (route)

```python
def tourism_road_row_to_bundle(row, *, dataset, fetched_at):
    route_type = _classify_route_type(row.road_name)
    feature_id = make_feature_id(
        bjd_code=row.bjd_code, kind=FeatureKind.ROUTE,
        category=STANDARD_ROUTE_CATEGORY,
        source_type="tourism_road", source_natural_key=row.road_id,
    )
    return FeatureBundle(
        feature=Feature(
            feature_id=feature_id, kind=FeatureKind.ROUTE,
            name=row.road_name, ...,
            detail=RouteDetail(
                feature_id=feature_id,
                route_type=route_type,
                total_distance_meters=row.distance_m,
                expected_duration_minutes=row.duration_min,
                ...
            ),
            ...
        ),
        ...
    )

def _classify_route_type(road_name: str) -> str:
    name = road_name.strip()
    if "무장애" in name or "장애물없는" in name:
        return ROUTE_TYPE_ACCESSIBLE_WALK
    if "등산" in name:
        return ROUTE_TYPE_HIKING_TRAIL
    if "트레킹" in name or "트래킹" in name:
        return ROUTE_TYPE_TREKKING
    return ROUTE_TYPE_TOURISM_ROAD                       # 기본
```

### 7.2 museums (place)

`place_kind="museum"` 또는 `"art_gallery"`. category: `CULTURE_MUSEUM` /
`CULTURE_ART_GALLERY`.

### 7.3 parking_lots (place)

`place_kind="parking_lot"`. category: `TRANSPORT_PARKING_LOT`. 시설 정보:
주차면 수, 운영시간, 유료/무료.

**원천은 포털 공개 파일이다(2026-11-10).** Open API `tn_pubr_prkplce_info_api`는 운영 키가
HTTP 403 `SERVICE_KEY_IS_NOT_REGISTERED_ERROR`(마지막 성공 2026-11-03)라
`client.parking.iter_file_pages()`(15012896, 서비스키 없음)로 옮겼다 — 실측 18,994행, 좌표 없음
750. 행은 같은 `PublicParkingLot` 모델이고 자연키 `prkplce_no`도 같은 문자열이라 feature
identity는 그대로다(prod 17,986 entity 중 17,875가 파일에 있다. 나머지 111은 다음 적재에서
갱신되지 않을 뿐 은퇴하지 않는다 — 이 asset은 은퇴 경로가 아니다). 파일의 `PRKPLCE_NO`는
18,994행 중 17,878개만 고유하고 같은 번호의 행 내용이 다르다(1,030개 번호). Open API 시절에는 나중
행이 덮었다(순서 의존). 이제 fetcher가 번호마다 원문 정렬 JSON이 가장 작은 행 하나만 내준다 —
순서와 무관하게 같은 행이 남는다(첫 적재에서 이 번호들의 내용이 한 번 바뀔 수 있다). 페이지 크기
1만·5천·단일 페이지 다운로드 결과가 같음을 확인했다. 행에는 `colNmList`에 없는 `INSTT_CODE`도
실린다 — Open API 때는 null이었으므로(provider alias 없음) 첫 적재에서 source record가 한 번 새로 쓰인다. 선언 건수와 받은 행 수가 다르거나 0이면 `StandardFileSnapshotIncomplete`로
실패한다.

### 7.3a museums·tourist_sites 원천 (공개 파일 — 2026-11-10)

박물관미술관(15017323)·관광지(15021141)도 `client.museum_art`·`client.tourist_attraction`의
`iter_file_pages()`(서비스키 없음)로 받는다 — 실측 1,070행·897행. 박물관 Open API는 운영 키 403,
관광지는 아직 `00`이지만 같은 키라 함께 옮겼다. 파일 행은 `colNmList`에 없는 `INSTT_CODE`(제공
기관 코드)를 싣는다 — Open API는 싣지 않아(provider alias 없음) prod `raw_data.instt_code`는 전부 null이었다.
이 코드는 시설마다 다르지 않으므로(박물관 1,070행에 215개·관광지 897행에 164개) **identity로 쓰지 않는다** —
박물관·관광지·주차장 변환 모두 `instt_code`를 키 후보에서 뺐다(2026-11-11). 자연키는 두 경로 모두
`이름::도로명`(주차장은 `prkplce_no`)이고, 파일에서 만든 키 1,043·879개가 전부 prod에 있다(prod에만 있는
10·2개는 옛 적재분). 은퇴 경로가 아니므로 내려가는 Feature는 없다. 같은 자연키 행(박물관 26·관광지 18개 키,
내용이 다르다)은 적재가 나중 행으로 덮으므로 fetcher가 원문 정렬 JSON 순서로 내준다 — 파일 순서와
무관하게 같은 행이 남는다(첫 적재에서 이 키들의 내용이 한 번 바뀔 수 있다). `raw_data.instt_code`가
null에서 값으로 바뀌므로 첫 적재는 세 dataset의 source record를 한 번 새로 쓴다(identity는 그대로).

### 7.4 tourist_sites (place)

`place_kind="tourist_site"`. category: `TOURISM_*`. 경계가 있는 일부는 향후
`area`로 변환 후보.

2026-11-29(ADR-132): 지정 관광지 속성 — 면적(`ar`)·수용인원(`aceptnc_co`)·주차가능수(`prkplce_co`)·
지정일자(`appn_date`)·공공편익/숙박/운동오락/휴양문화/접객/지원 시설 원문·관광지소개(`trrsrt_intrcn`)·
관리기관명·데이터기준일자를 `facility_info`에 싣는다. 지자체 자리표시(`Y`·`N`·`없음`·`해당없음`)는 값이
없는 것으로 보고, 원문은 `raw_data`에 남는다. 새 raw 키는 값이 없으면 넣지 않는다 — 그 전에 저장된
원본을 replay해도 payload hash가 같다. 운영시간·요금 칸이 없어 방문 안내(ADR-126)는 만들지 않는다.

### 7.5 cultural_festivals (event) — 퇴역

2026-11-10 소유자 결정("datagokr 축제 소스는 아예 쓰지마")으로 쓰지 않는다. 키가 403
`SERVICE_KEY_IS_NOT_REGISTERED_ERROR`(마지막 성공 2026-10-31)였다. 변환기·fetcher·asset·job·
schedule을 지웠고 migration 449가 operation을 끄고 dataset을 비활성으로 내리며 기존 Feature를
퇴역한다. 축제 정본은 `docs/etl/event-feature-etl.md`(TourAPI `searchFestival2`).

### 7.6 traditional_markets (place, #1459)

원천: 공공데이터포털 15012894 전국전통시장표준데이터(소상공인시장진흥공단, 갱신 연간,
수정일 2025-11-26 확인)의 **포털 공개 파일**이다 — `client.traditional_market.iter_file_pages()`
(provider PR#24 `9922dd2`)가 상세 화면의 파일 다운로드와 같은 경로(`download/columList.json` →
`download/standard.json`)로 **서비스키 없이** 전량을 받는다(2026-11-09 실측 1,393행, 좌표 없음 16).
표준 Open API `tn_pubr_public_trdit_mrkt_api`는 운영 키가 활용신청되지 않아 HTTP 403이라 쓰지
않는다(fallback도 두지 않는다 — 같은 키로는 403이다).

- 파일 검산(provider): 선언 0·5만 건 상한 거부, 페이지 길이 불일치·기형 행 거부, 순회 전후
  메타데이터 변경 거부, UTF-8(BOM)/CP949 해독. Map fetcher는 받은 행 수가 선언 `totalCount`와
  같지 않거나 0이면 `StandardFileSnapshotIncomplete`로 실패한다(은퇴 전에).
- 컬럼: 파일은 원천 테이블의 대문자 snake(`MRKT_NM`)라 Open API의 camelCase(`mrktNm`)와 다르다.
  provider가 소문자로 typed 필드(`mrkt_nm`)에 대응하고 원문 행은 `raw`에 둔다 — Map 변환·
  `raw_data`·replay는 typed 필드만 읽으므로 원천 경로와 무관하다. 파일에만 `INSTT_NM`이 있다.

- 변환: `providers.standard_data.traditional_markets_to_bundles` → place, category `05070000`
  (`docs/architecture/category.md` §12), `place_kind="traditional_market"`, maki `shop`, `P-04`.
- 자연키(`source_entity_id`): `시장명::시도시군구`(도로명, 없으면 지번 주소의 앞 두 토큰, 공백 제거) —
  원천에 관리번호가 없고(`instt_code`는 제공 지자체 코드라 공유된다) 시장명은 전국에 겹친다("중앙시장").
  번지·도로명 정정, 괄호 동명, 비어 있던 도로명 채움 같은 연간 편집이 키를 바꾸지 않게 지역까지만 쓴다.
  같은 snapshot에서 시장명·지역이 겹치는 행만 `::전체 주소`를 붙이고(새 동명 시장이 같은 시군구에 생기면 그
  둘의 키가 바뀐다 — 감수한 비용), 주소가 없으면 좌표(소수 4자리)가 지역을 대신한다. 그래도 같은 키는 원천
  payload hash가 가장 작은 행 하나만 남긴다(페이지 순서 무관). 그래서 변환은 snapshot 전량을 한 번에 받는다.
- 좌표: 원천 위경도. 없거나 무효면 공용 정지오코더(`_address_geocoder`, #1463)로 도로명 → 지번 순으로 찾고
  (`facility_info.coord_source="geocode"`), 그 좌표도 역지오코딩한다. 정지오코딩 좌표는
  `raw_data`에 넣지 않는다(replay가 원천 그대로 다시 변환한다). 2026-11-09 공식 미리보기 499행 중
  좌표 없는 행은 3행.
- `facility_info`: 시장유형·개설주기·점포수·취급품목·사용가능상품권·홈페이지·공중화장실/주차장
  보유여부(원문 `Y`/`N`)·개설연도·데이터기준일자.
- dedup: `maintenance.DEFAULT_DEDUP_SCOPE_PAIRS`에 MOIS 대규모점포(`05050000`·`05030000` — 업태
  '시장'인 대규모점포도 백화점 기본값으로 적재된다)와 관광지 표준데이터 pair. 범주가 달라 점수 상한
  0.80 → manual_review만 생긴다.
- 은퇴: 1,400건 안팎이라 snapshot을 한 번에 받아 `retire_absent_from_snapshot=True`로 적재한다
  (krforest와 같은 경로) — 다음 적재에 없는 시장은 은퇴한다. **0행 snapshot은 실패시킨다**(datagokr는
  resultCode 03을 빈 페이지로 주므로 "못 받았음"이 "없음"으로 읽혀 전부 은퇴할 수 있다). replay run은
  은퇴·봉인·sync 성공 기록을 하지 않는다.
- schedule `feature_place_standard_traditional_markets_monthly_schedule`(`10 3 5 * *`, 기본 STOPPED).

## 8. EtlJobSpec

각 dataset마다 `JOB_SPEC: EtlJobSpec` 노출:

```python
def make_standard_data_job_spec(dataset: StandardDataset) -> EtlJobSpec:
    return EtlJobSpec(
        provider="data.go.kr-standard",
        dataset_key=dataset.key,
        source_entity_type=_default_source_entity_type(dataset),
        feature_kind=dataset.feature_kind,
        full_scan_interval_days=int(dataset.suggested_interval.days),
        interval_minutes=None,
        suggested_concurrency=2,
        suggested_group_name=f"features_{dataset.feature_kind.value}",
        description=dataset.description,
    )

JOB_SPECS: dict[str, EtlJobSpec] = {
    key: make_standard_data_job_spec(ds) for key, ds in CATALOG.items()
}
```

## 9. payload_hash → upsert

같은 payload_hash는 `source_records` 한 번만 저장 (`docs/architecture/data-model.md` §2
UNIQUE constraint).

## 10. Dagster

| asset (PinVi) | dataset_key | cron | group |
|-----------------|-------------|------|-------|
| `feature_route_standard_tourism_roads` | `standard_tourism_roads` | `0 2 1 1 *` (연 1회) | `features_route` |
| `feature_place_datagokr_museums` | `datagokr_museums` | `0 2 1 1 *` (연 1회) | `features_place` |
| `feature_place_datagokr_parking_lots` | `datagokr_parking_lots` | `0 2 1 1,7 *` (반기) | `features_place` |
| `feature_place_datagokr_tourist_attractions` | `datagokr_tourist_attractions` | `0 2 1 1 *` (연 1회) | `features_place` |
| `feature_event_standard_festivals` | `standard_cultural_festivals` | `0 2 * * 1` (주 1회) | `features_event` |

ConcurrencyConfig: `datagokr_api: max_concurrent=2`.

## 11. 검증

### fixture (≥ 3)

- `tourism_road_accessible.json` — 무장애산책길 (`route_type=accessible_walk`)
- `tourism_road_hiking.json` — 등산로 (`route_type=hiking_trail`)
- `tourism_road_trekking.json` — 트레킹 코스
- `museum_typical.json` — 박물관 정상
- `parking_lot_typical.json` — 주차장 정상
- `cultural_festival_typical.json` — 축제

### 통합 테스트

- `_classify_route_type` 분기 전수
- payload_hash 같으면 source_record 1개만 (idempotent)
- API key fallback chain (env 순서)

## 12. 디버그

```bash
# 디버그 패키지에서 (별도)
curl -X POST http://127.0.0.1:12701/debug/standard-data \
     -H 'content-type: application/json' \
     -d '{"dataset_key": "standard_tourism_roads", "page_no": 1, "num_of_rows": 5}'
```

`StandardDataClient.debug_dataset()`가 raw response 한 page만 반환.

## 13. 후속

- 새 표준데이터 dataset 추가는 ADR + `CATALOG` 확장. **범용 gateway 확장 금지**
  — 5종 bounded.
- 무료 표준데이터 ↔ 유료 dataset 분리 검토 (data.go.kr 비용 정책 확인).
- 표준데이터별 `source_entity_id` 안정성 검증 (provider 변경 시 deprecation).

## 14. 이관된 결정 (구 ADR)

- **표준데이터 2종을 place/event 1차 source로 채택** (구 ADR-042): 전국관광지정보
  표준데이터(place)와 전국문화축제표준데이터(event)를 1차 source로 쓴다. 표준
  데이터는 행안부/공공데이터포털이 안정 운영하여 갱신 주기가 명시되고 schema
  변경이 announce되며, visitkorea TourAPI 대비 좌표 nullable·축제 데이터 정합성
  문제가 적다. (5종 dataset·dataset_key·갱신주기는 §2에 정본.)
- **[대체됨 2026-11-10 → `event-feature-etl.md` §0]** 아래 축제 결정은 더 이상 유효하지
  않다. 축제는 TourAPI가 유일한 1차 원천이고 표준데이터 축제·이름 매칭 enrichment는 퇴역했다.
- **축제 1차 source 전환 + visitkorea enrichment 강등** (구 ADR-042): 축제의
  1차 source를 visitkorea festival → `standard_cultural_festivals`로 바꾸고,
  visitkorea는 image/상세 description/contentId 매핑을 채우는 enrichment
  (`source_role='enrichment'`)로 활용한다. "여러 source가 같은 entity를 채운다"는
  본 라이브러리의 1차 use case에서 표준데이터 primary + visitkorea enrichment가
  정석 패턴이기 때문이다.
- **참고 — 이후 변경된 항목**: ADR-042는 provider 경계를 별도
  `python-datagokr-api` 라이브러리에 두기로 했으나, 현재는 별도 provider 라이브러리
  없이 본 저장소 내부의 bounded asyncio client(`kortravelmap.standard_data`)로
  처리한다(§1·§3). ADR-042의 임시 dataset_key(`datagokr_tourism_points` /
  `datagokr_cultural_festivals`)는 현 §2 명명(`datagokr_tourist_attractions` /
  `standard_cultural_festivals`)으로 대체됐다.

### 7.7 special_streets (place anchor, 공개 파일 — 2026-11-09)

`standard_special_streets`도 같은 이유(운영 키 403, prod 0행)로 Open API에서 **포털 공개 파일**
(15017322, `client.special_street.iter_file_pages()`)로 옮겼다 — 실측 274행, 좌표 없음 28. 좌표 없는 행은
공용 정지오코더로 찾는다. 적재는 전통시장과 같은 snapshot 은퇴 경로(`retire_absent_from_snapshot`, 0행·
선언 미달 실패)다. 자연키 `거리명::도로명(없으면 지번)`은 그대로 둔다(prod 0행이라 재키 비용이 없고,
실데이터에 같은 키가 없다). `DISABLED_FEATURE_LOAD_SCHEDULES`에서 뺐고 schedule은 STOPPED로 생긴다.

### 7.8 city_parks (place, 공개 파일 — 2026-11-29, ADR-132)

원천: 15012890 전국도시공원정보표준데이터(지자체 236곳, 갱신 연간)의 포털 공개 파일 —
`client.city_park.iter_file_pages()`(provider PR#26, 핀 `52d108a`), 서비스키 없음, 2026-11-30 실측 18,376행.
Open API `tn_pubr_public_cty_park_info_api`는 운영 키 활용신청이 없어 쓰지 않는다. 이용허락범위 "제한 없음"
(공공누리 유형 표시 없음).

- 변환: `providers.standard_data.city_parks_to_bundles` → place `01050200`, `place_kind="city_park"`,
  maki `park`, `P-05`. 행 선택은 `select_city_park_rows`(snapshot 전체를 본다 — asset이 전량을 한 번에 넘긴다).
- **적재 대상(소유자 결정 2026-11-30)**: 공원구분이 어린이공원(9,271)·소공원(3,057)·묘지공원(39)인 행은
  싣지 않는다(`CITY_PARK_EXCLUDED_KINDS`, 공백 제거 비교). 근린·기타·문화·수변·체육·역사·도시농업·
  `문화공원수변공원`·가로공원·`기타(…)`는 싣는다 → **6,009행**. 표는 ADR-132 결정 2.
- 자연키: `관리번호::공원명`(공원명은 NFKC 뒤 한글·영숫자만 — 띄어쓰기·구두점 차이에 흔들리지 않는다).
  관리번호 단독은 다른 공원을 75키 합치고, 기관코드를 넣으면 같은 공원이 234쌍 갈린다(ADR-132 결정 2 표).
  번호가 없으면 `공원명::지번(없으면 도로명)`, 주소도 없으면 좌표.
- 같은 키의 행: 데이터기준일자가 가장 늦은 행, 같으면 원문 정렬 JSON이 가장 작은 행. **500 m보다 멀면 다른
  공원**이라 `::지번`을 붙여 가른다(전체 6키, 적재 대상 0키).
- 좌표: 원천 위경도. 없거나 무효(1행)면 주소 정지오코딩(`coord_source="geocode"`). 서로 다른 키 3행 이상이
  한 좌표를 나눠 쓰면 대표점(적재 대상 40곳·142행)이라 주소 정지오코딩(`geocode_shared_source`), 주소로도
  못 찾으면 원천 좌표에 정밀도 3자리(`coord_precision_digits=3`, `shared_source`).
- `facility_info`: 관리번호·공원구분·면적(0 이하는 "모름"으로 뺌)·운동/유희/편익/교양/기타 시설 원문·지정고시일·
  관리기관명·기준일자. raw에 제공기관명(`instt_nm`)을 더했다.
- 시험 행: `standard_test_row_reason`(법인 표기·업종 접미사·`테스트`/`test` 문구) — 공원 실측 0행.
- 적재: snapshot 전량을 한 번에 `_load(retire_absent_from_snapshot=True)` — **부재 은퇴**(폐지·지정 해제·
  제외 공원구분으로 바뀐 공원). 가드(`standard_snapshot_guards`): 은퇴 전 부재 비율 10% 초과·직전 활성 5개
  이상 기관의 통째 부재면 은퇴·적재 없이 멈춤, 변환 전 정지오코딩 수요(결측+대표점) max(50, 5%) 초과면 멈춤.
  거른 수·가드 값은 metadata(`standard_rows_*`·`standard_test_rows_filtered`·`retire_guard_*`).
- dedup: TourAPI 관광지(`01050200`만)·관광지 표준데이터와 반경 300 m `score_or_same_name` 쌍, 그리고 **같은
  dataset 안** 이름이 같고 50 m 안인 sibling(적재 대상에서 49쌍). 병합 뒤 base는 ADR-133 대표(먼저 붙은
  TourAPI)가 쓰고 `park_se` 등 표준데이터 값은 보조 관측이다.
- schedule `feature_place_standard_city_parks_monthly_schedule`(`10 3 14 * *`, 기본 STOPPED).
- kill switch `KOR_TRAVEL_MAP_STANDARD_CITY_PARKS_ENABLED`(기본 true) — false면 원천을 받기 전에 재시도 없이 실패.
  은퇴 가드 상한 `KOR_TRAVEL_MAP_STANDARD_RETIRE_MAX_ABSENT_RATIO`(기본 0.10, 1.0 = 가드 끔).

### 7.9 rural_experience_villages (place, 공개 파일 — 2026-11-29, ADR-132)

원천: 15013113 전국농어촌체험휴양마을표준데이터(한국농어촌공사 1,111 + 한국어촌어항공단 150, 갱신 반기)의
포털 공개 파일 — `client.rural_experience_village.iter_file_pages()`, 서비스키 없음, 2026-11-30 실측 1,261행.
이용허락범위 "제한 없음"(공공누리 유형 표시 없음).

- 변환: `providers.standard_data.rural_experience_villages_to_bundles` → place `01080600`(새 분류,
  `docs/architecture/category.md`), `place_kind="rural_experience_village"`, maki `village`, `P-15`.
- 자연키: `마을명::시군구명`, 시군구명이 여러 시도에 있으면(`중구·동구·서구·남구·북구·강서구·고성군`)
  `::시도 계열`(`sido_family` — `전라남도`·`광주광역시`·`전남광주통합특별시` → `전남`). **그 행만 보고 정한다**
  — 다른 행이 생겨도 키가 바뀌지 않는다. 시군구 `없음`(세종 3행)은 `마을명::세종`. 같은 키는 한 행.
- `facility_info`: 체험프로그램 구분·내용 원문(`+` 구분)·보유시설·면적(0 이하 뺌)·지정일자·관리기관명·기준일자.
  홈페이지는 `Feature.urls.homepage`(http(s)만, scheme 없는 2행은 버림).
- 싣지 않는 것: 대표자명(개인 이름 — fetcher `without_representative_name`이 받은 자리에서 모델 필드·원문
  `raw`의 키를 지우고, 변환 raw에도 키가 없다), 마을 사진 URL(공공누리 미확인 — raw에만), 시험 행(2026-11-30
  "미디어코어시스템즈" 1행 — 규칙으로 거르고 수를 metadata에).
- 적재: 전통시장과 같이 `retire_absent_from_snapshot=True`(지정 해제 마을 은퇴), 0행·변환 0건은 실패. 은퇴 가드는
  도시공원과 같다 — 한 기관 파일(예: 한국어촌어항공단 150)이 병합에서 빠지면 멈춘다.
- dedup: TourAPI 관광지·관광지 표준데이터와 반경 300 m `score_or_same_name` 쌍, 같은 dataset 안 이름이 같고
  50 m 안인 sibling(실측 0쌍).
- schedule `feature_place_standard_rural_experience_villages_monthly_schedule`(`30 3 14 * *`, 기본 STOPPED).
- kill switch `KOR_TRAVEL_MAP_STANDARD_RURAL_EXPERIENCE_VILLAGES_ENABLED`(기본 true), 은퇴 가드 상한은 위와 같다.
