# public-views-api — PinVi T-130 공개 뷰용 kor-travel-map API 사양

> **상태**: 구현됨(2026-06-12, T-222b). `openapi.user.json` 사용자 profile과
> `@kor-travel-map/map-user-client` 생성 타입에 포함한다.
> 후속 소비/픽스처 동기화는 `docs/tasks.md` T-222c.
> **목적**: PinVi T-130(`/public/*`)이 요구하는 해수욕장/축제 공개 조회 뷰를
> kor-travel-map 쪽 사용자 API 계약으로 먼저 고정한다.

## 1. 경계

- kor-travel-map은 feature 정본과 도메인 뷰를 제공한다.
- PinVi는 자기 `/public/*` 라우터에서 이 API를 서버측으로 호출해 비로그인
  사용자에게 재가공한다. PinVi 사용자/세션/여행계획 데이터는 포함하지 않는다.
- 별도 인증 없는 공개 노출은 PinVi 책임이다. kor-travel-map의 `/v1/public/*`는
  기존 `/v1/features/*` 조회와 같은 내부망/API `12701` 경계에 둔다.
- 응답 envelope, error, pagination은 `docs/architecture/rest-api.md`의 ADR-048 규약을 따른다.

## 2. 엔드포인트

### 2.1 `GET /v1/public/beaches`

해수욕장 공개 목록 뷰.

질의 파라미터:

| 이름 | 타입 | 기본값 | 설명 |
|---|---|---|---|
| `sido_code` | string | 없음 | 시도 코드 |
| `sigungu_code` | string | 없음 | 시군구 코드 |
| `q` | string | 없음 | 이름/주소 검색 |
| `page_size` | int | 50 | 최대 200 |
| `cursor` | string | 없음 | keyset cursor |

응답 `data.items[]`: `BeachPublicView`.

### 2.2 `GET /v1/public/beaches/map-markers`

지도 layer용 경량 marker.

질의 파라미터:

| 이름 | 타입 | 기본값 | 설명 |
|---|---|---|---|
| `min_lon`, `min_lat`, `max_lon`, `max_lat` | number | 없음 | 있으면 bbox 제한 |
| `sido_code`, `sigungu_code` | string | 없음 | 행정구역 제한 |
| `max_items` | int | 500 | 최대 2000 |

응답:

```json
{
  "data": {
    "layer_key": "beach",
    "display_name": "해수욕장",
    "marker_icon": "beach",
    "marker_color": "P-07",
    "items": [
      {
        "feature_id": "f_global_p_...",
        "name": "광안리 해수욕장",
        "lon": 129.118,
        "lat": 35.155,
        "sigungu_code": "26110"
      }
    ]
  },
  "meta": {
    "duration_ms": 8,
    "request_id": "01J..."
  }
}
```

### 2.3 `GET /v1/public/beaches/{feature_id}`

해수욕장 단건 상세. `BeachPublicView` 1건을 반환한다. `feature_id`는 불투명 문자열이다.

### 2.4 `GET /v1/public/festivals/monthly`

월별 활성 축제 뷰.

질의 파라미터:

| 이름 | 타입 | 기본값 | 설명 |
|---|---|---|---|
| `year` | int | 현재 KST | 기준 연도 |
| `month` | int | 현재 KST | 기준 월 |
| `sido_code`, `sigungu_code` | string | 없음 | 행정구역 제한 |
| `min_lon`, `min_lat`, `max_lon`, `max_lat` | number | 없음 | bbox 제한(4값 함께, 일부만이면 422). 목록과 `months` count 모두에 적용, 행정구역과 AND (2026-11-17) |
| `page_size` | int | 12 | 최대 50 |
| `cursor` | string | 없음 | keyset cursor — 바쁜 달은 `meta.page.next_cursor`로 이어 받는다 |
| `include_months` | bool | true | 전후 월 count summary 포함 |

기간 판정:

- `EventDetail.starts_on <= month_end`
- `EventDetail.ends_on IS NULL OR EventDetail.ends_on >= month_start`
- `status='active'`
- bbox가 있으면 `coord && ST_MakeEnvelope(..., 4326)` — `coord` GiST 인덱스, 변환 없음(ADR-012).
  좌표 없는 축제는 bbox 조회에서 빠진다.

응답 `data.months[]`는 기준 월의 전월/당월/익월 summary이고, `data.items[]`는
`FestivalPublicView`다.

### 2.5 `GET /v1/public/festivals/map-markers`

축제 지도 layer용 marker.

질의 파라미터:

| 이름 | 타입 | 기본값 | 설명 |
|---|---|---|---|
| `year`, `month` | int | 현재 KST | 기간 겹침 기준 |
| `min_lon`, `min_lat`, `max_lon`, `max_lat` | number | 없음 | bbox 제한 |
| `max_items` | int | 500 | 최대 2000 |

### 2.6 `GET /v1/public/festivals/{feature_id}`

축제 단건 상세. `FestivalPublicView` 1건을 반환한다.

## 3. 스키마

### 3.1 `BeachPublicView`

| 필드 | 타입 | 출처 |
|---|---|---|
| `feature_id` | string | `FeatureDetailResponse.feature_id` |
| `display_name` | string | `Feature.name` |
| `lon`, `lat` | number/null | `Feature.coord` |
| `sido_code`, `sigungu_code`, `legal_dong_code` | string/null | `FeatureDetailResponse` |
| `address` | object | 구조화 `Address` |
| `road_address`, `jibun_address` | string/null | `address`에서 projection |
| `marker_icon`, `marker_color` | string/null | feature marker |
| `beach_kind` | string/null | `facility_info.beach_kind`(override 자리·변환기도 같은 원문을 씀) → `visitor_info.beach.characteristics` → 대표 원천 raw `beach_kind` (ADR-129) |
| `beach_width_m`, `beach_length_m` | number/null | 미터. `facility_info.beach_width_m`·`beach_length_m`(override 자리) → `visitor_info.beach.width_m`·`length_m` → 대표 원천 raw 키 |
| `beach_material` | string/null | `beach_type`/`beach_material` 키(해양수산부 원천은 채우지 않는다 — 특징은 `beach_kind`) |
| `emergency_contact` | string/null | `detail.phones[0]`·`facility_info.emergency_contact`(override 자리) → `visitor_info.beach.emergency_contact`(보건지소 등 비상연락처 원문) → raw |
| `related_site_name`, `related_site_url` | string/null | `visitor_info.beach.related_site_*` — 원천 "관련사이트"(지자체 관광 안내 등, 홈페이지 아님). 원천 소유(override 대상 아님) |
| `homepage_url`, `image_url` | string/null | `urls.homepage`, `detail.facility_info.image_url`, FeatureFile |
| `latest_water_quality` | object/null | 현재 null. KHOA 수질 값 projection은 후속 marine 확정 후 채움 |
| `upcoming_index_forecasts` | array | 현재 빈 배열. KHOA index forecast projection은 후속 확정 후 채움 |
| `source_providers` | array[string] | SourceLink 또는 provider 요약 |
| `updated_at` | datetime | feature updated_at |

"대표 원천 raw" 단계는 대표 원천(`feature_primary_sources` → `provider_datasets`)이 해양수산부(`python-khoa-api`/
`khoa_beaches`)면 건너뛴다 — 그 원문은 원천 값 그대로("없음"·0)이고 쓸 수 있는 값은 이미 typed 묶음에 있다(ADR-129
결정 5). 다른 원천(옛 모양 원문)만 raw로 대체한다.

해수욕장 판별 기준:

1. `kind='place'`
2. 해양수산부 해수욕장 원천(`python-khoa-api`/`khoa_beaches`)이 primary로 붙어 있고 철회되지 않음 — 2026-12-04
   소유자 결정(`T-BEACH-MERGE-OWNERSHIP`; 종전 `detail.place_kind='beach'`). 병합 전·후 같은 장소가 한 번 나온다.
   해수욕장 범주의 대표는 늘 해양수산부라(alembic 471) 병합 뒤 base도 해양수산부 값이다.
3. category는 판별로 쓰지 않는다. KHOA
   provider category는 DA-D-07(2026-06-16)로 전용 `01050100`(자연명소>해수욕장,
   `TOURISM_NATURE_BEACH`)로 정렬됐다 — 예전 `01020300`(해안/섬 일반)은 오분류였고
   구 feature는 alembic 0027로 정리한다.

목록과 marker 조회는 해수욕장 id를 먼저 구하고 거기서 출발한다. 목록은 정렬해 한 쪽을 자른 뒤 그 행에만 상세와
원천을 붙인다(`public_views_repo._PUBLIC_BEACH_MEMBER_CTE_SQL`).

### 3.2 `FestivalPublicView`

| 필드 | 타입 | 출처 |
|---|---|---|
| `feature_id` | string | `FeatureDetailResponse.feature_id` |
| `festival_name` | string | `Feature.name` |
| `venue_name` | string/null | `EventDetail.venue_name` |
| `event_start_date`, `event_end_date` | date/null | `EventDetail.starts_on`, `EventDetail.ends_on` |
| `event_status` | string | `scheduled`, `ongoing`, `ended`, `unknown` 계산값 |
| `lon`, `lat` | number/null | `Feature.coord` |
| `address` | object | 구조화 `Address` |
| `road_address`, `jibun_address` | string/null | `address`에서 projection |
| `sido_code`, `sigungu_code` | string/null | feature/address |
| `festival_content` | string/null | primary source raw payload `fstvl_co` 또는 detail payload |
| `organizer_name` | string/null | `detail.payload.organizer_name` |
| `provider_org_name` | string/null | `detail.payload.provider_org_name` |
| `auspc_instt_name`, `suprt_instt_name` | string/null | primary source raw payload |
| `phone_number` | string/null | `EventDetail.tel` |
| `homepage_url` | string/null | `urls.homepage` 또는 visitkorea enrichment |
| `reference_date` | date/null | primary source raw payload `reference_date` |
| `marker_icon`, `marker_color` | string/null | feature marker |
| `source_providers` | array[string] | SourceLink |
| `updated_at` | datetime | feature updated_at |

`event_status` 계산:

- `ongoing`: `starts_on <= today <= ends_on`
- `scheduled`: `starts_on > today`
- `ended`: `ends_on < today`
- `unknown`: 시작/종료일이 부족한 경우

## 4. 구현 결정과 후속

1. 해수욕장 판별은 해양수산부 해수욕장 원천 연결이다(2026-12-04, 종전 `detail.place_kind='beach'`). KHOA provider category는
   DA-D-07로 `01050100`(`TOURISM_NATURE_BEACH`)로 정렬됐고(구 `01020300`은 오분류, 0027
   cleanup), 어느 경우든 공개 view 판별은 category 단일값에 의존하지 않는다.
2. KHOA 해수욕장 폭/길이/재질은 공개 schema에 nullable 필드로 열어 두고,
   현재는 `facility_info` 또는 primary raw payload에 값이 있으면 projection한다.
   provider 모델 보강은 후속 task로 분리한다.
3. 수질·KHOA index는 이번 구현에서 null/빈 배열로 고정한다. 별도 marine 표면은 후속 결정으로
   둔다. (`latest_weather` 필드는 ADR-105로 응답에서 제거됐다 — 날씨 정본은 kor-travel-weather.)
4. 축제 상세 content/주최/주관/후원/reference_date는 `source_records.raw_data`의
   primary source payload를 함께 읽어 projection한다.

## 5. 테스트 기준

- 공개 해수욕장 list/detail은 해양수산부 원천 연결 픽스처와 연결 없는 해수욕장 모양 픽스처(목록 밖), 병합 전·후 1건
  시험을 포함한다.
- festival monthly는 시작일·종료일 겹침, 좌표 없음, 종료일 없음, multi-month event를
  검증한다.
- 목록은 `meta.page.next_cursor`를 사용하고 `data.next_cursor`를 만들지 않는다.
- PinVi 변환 테스트는 `BeachPublicView`/`FestivalPublicView` 픽스처를 고정해
  `docs/api/public.md` 셰입과 동기화한다.
