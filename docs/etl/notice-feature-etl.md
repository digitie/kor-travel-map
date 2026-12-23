# notice-feature-etl.md — 통합 notice ETL

공지는 `Feature(kind=notice)` + `NoticeDetail`로 적재한다. **지금 적재하는 원천은 산림청 산사태 예보 하나다.**

> 기상특보(KMA)는 [ADR-105](../adr/105-map-drops-weather-functionality.md)로, 교통 돌발(KREX)은
> [ADR-114](../adr/114-weather-transport-state-in-memory-db.md) 결정 7과 [ADR-138](../adr/138-map-retires-transport.md)로 걷었다. 두 원천의 필드 매핑, 수집
> 방법, 주기는 kor-travel-weather와 kor-travel-transport가 맡으므로 2026-12-22에 이 문서에서 지웠다(원문은 git 이력). 두 원천을 위해 만든
> `notice_type`, 마커, lifecycle 규칙은 공용 정의라 남긴다. 교통 돌발 Feature는 퇴역 상태로 저장되어 있다.

## 1. 문서 정보

| 항목 | 값 |
|------|----|
| provider | `python-krforest-api` |
| dataset_key | `krforest_landslide_forecast_issues` |
| Feature.kind | `notice` |
| 상세 테이블 | `feature_notices` |
| 코드 entrypoint | `kortravelmap.providers.krforest_safety` |

## 2. 갱신 주기

산사태가 잦은 5~10월은 매시(`20 * * 5-10 *`), 나머지 달은 하루 6회(`20 1,5,9,13,17,21 * 1-4,11,12 *`)다. 해양 지수·관측값을 임의 문턱으로 notice로 만들지
않는다.

## 2.5 카테고리 매핑

`notice` kind는 **`Feature.category`를 out-of-catalog sentinel `99000000`**
으로 설정 (ADR-023 DTO validator가 빈 값·非8자리 숫자를 금지하므로 placeholder
필수). 분류는 `NoticeDetail.notice_type`이 1차 담당 (`docs/architecture/category.md` §4의
8개 Tier 1과는 별도 축).

marker_icon: `notice_type`별 (예: `alert` / `roadblock` / `rainwear`).
marker_color: `notice_type`별 (`P-13` 위험 / `P-08` 기상 / `P-14` 일반).

자세한 marker 매핑은 `notice_marker_style(notice_type, severity)` helper.

## 3. `notice_type` 표준 값

```python
NOTICE_TYPE_TRAFFIC            = "traffic"
NOTICE_TYPE_TRAFFIC_ACCIDENT   = "traffic_accident"
NOTICE_TYPE_ROAD_CLOSURE       = "road_closure"
NOTICE_TYPE_ROADWORK           = "roadwork"
NOTICE_TYPE_WEATHER_ALERT      = "weather_alert"
NOTICE_TYPE_HEAVY_RAIN         = "heavy_rain_warning"
NOTICE_TYPE_HEAVY_SNOW         = "heavy_snow_warning"
NOTICE_TYPE_HEAT_WAVE          = "heat_wave_warning"
NOTICE_TYPE_SAFETY             = "safety"
NOTICE_TYPE_EARTHQUAKE         = "earthquake"
NOTICE_TYPE_LANDSLIDE          = "landslide_warning"
NOTICE_TYPE_COASTAL_ISOLATION  = "coastal_isolation"
NOTICE_TYPE_ACCESS_RESTRICTION = "access_restriction"   # ADR-027 (generic: 입산통제/해수욕장폐장/공원폐쇄/등산로통제 등)
NOTICE_TYPE_FIRE_ALERT         = "fire_alert"           # ADR-027 (generic: 산불경보 + 향후 화재 일반)

NOTICE_TYPES = (
    NOTICE_TYPE_TRAFFIC, NOTICE_TYPE_TRAFFIC_ACCIDENT, NOTICE_TYPE_ROAD_CLOSURE,
    NOTICE_TYPE_ROADWORK,
    NOTICE_TYPE_WEATHER_ALERT, NOTICE_TYPE_HEAVY_RAIN, NOTICE_TYPE_HEAVY_SNOW,
    NOTICE_TYPE_HEAT_WAVE,
    NOTICE_TYPE_SAFETY, NOTICE_TYPE_EARTHQUAKE, NOTICE_TYPE_LANDSLIDE,
    NOTICE_TYPE_COASTAL_ISOLATION,
    NOTICE_TYPE_ACCESS_RESTRICTION, NOTICE_TYPE_FIRE_ALERT,
)
```

> **ADR-027 결정**: `access_restriction` / `fire_alert`는 forest/beach/urban
> 등 모든 도메인에서 재사용. provider별 출처는 `NoticeDetail.payload.domain`
> 으로 구분 (예: `'forest'`, `'beach'`, `'urban'`). `road_closure`(도로)는
> 별도 유지 — *도로 통제*와 *지역/시설 출입 제한*은 의미 분리.

`normalize_notice_type(value)`가 한/영 alias 정규화:

| 입력 | 출력 |
|------|------|
| `"호우주의보"`, `"호우경보"`, `"heavy_rain"` | `heavy_rain_warning` |
| `"대설"`, `"폭설"`, `"heavy_snow"` | `heavy_snow_warning` |
| `"폭염"`, `"폭염주의보"` | `heat_wave_warning` |
| `"지진"`, `"earthquake"` | `earthquake` |
| `"산사태"`, `"landslide"` | `landslide_warning` |
| `"바다갈라짐"`, `"coastal_isolation"` | `coastal_isolation` |
| `"교통사고"`, `"accident"` | `traffic_accident` |
| `"통제"`, `"도로통제"`, `"road_closure"` | `road_closure` |
| `"공사"`, `"도로공사"`, `"roadwork"` | `roadwork` |
| `"입산통제"`, `"입산제한"`, `"forest_access"`, `"hiking_closure"` | `access_restriction` (ADR-027) |
| `"해수욕장폐장"`, `"beach_closure"`, `"공원폐쇄"`, `"park_closure"` | `access_restriction` (ADR-027) |
| `"산불경보"`, `"forest_fire"`, `"fire"`, `"화재경보"` | `fire_alert` (ADR-027) |

provider 원문 등급/문구는 `NoticeDetail.payload`에 보존.

## 4. NoticeDetail

```python
class NoticeDetail(BaseModel):
    feature_id: str
    notice_type: str                          # NOTICE_TYPES 중 (validator로 정규화)
    severity: int | None = Field(default=None, ge=0, le=5)   # 공통 등급
    valid_start_time: datetime | None = None
    valid_end_time: datetime | None = None
    source_agency: str | None = None          # 발령기관
    officer_name: str | None = None
    payload: dict = Field(default_factory=dict)
```

`severity` 공통 등급:
- `0`: 정보 알림
- `1`: 주의보
- `2`: 경보
- `3`: 긴급
- `4`: 위험
- `5`: 매우 위험 / 즉시 대응

provider 원문 등급은 `payload`. 예시:
```python
severity = 2  # 경보
payload = {"provider_grade": "Level3"}
```

## 5. dataset별 매핑

### 5.3 krforest_landslide_forecast_issues _(C05D 구현됨)_

authoritative source는 공공데이터포털 `15074798`
`forecastIssueService/forecastIssueList` 하나다. 산불위험지수는 WeatherValue,
산불·산사태 통계는 이력, 사방댐·취약지는 시설/영역 데이터이므로 notice에 섞지 않는다.

| 공식 원문 필드 | 목표 typed 필드 | NoticeDetail 매핑 |
|----------------|-----------------|------------------|
| `frcstIssuKindNm` | `issue_kind` | `notice_type=landslide_warning`, 원문 종류는 payload |
| `ocrnFrcstIssuInsttNm` | `issuing_agency` | `source_agency`와 영향 행정구역 단서 |
| `frcstIssuStts` | `issue_status` | 발령은 present, 해제는 absent event |
| `frstFrcstIssuDt` | `issued_at` | `valid_start_time` 또는 lifecycle event 시각 |

`python-krforest-api@f9254e6`은 이 endpoint를 `RawRecord`로만 노출한다. C05D에서
typed model과 시각 정밀도·기관/종류 기반 사건 identity를 먼저 고정하고, 같은 계보의
발령·해제를 `event` lifecycle로 처리한다. 좌표를 추정하지 않고 공식 기관/행정구역
필드가 제공하는 scope만 보존한다.

### 5.4 사건 단위 identity + 라이프사이클 (#632)

notice feature의 정체성은 **발표/스냅샷이 아니라 사건**이다 — 발표 단위 키가
재발표마다 새 feature를 만들던 중복(prod 6,164건 중 계보 1,317개, ~4.7×)을
identity 재설계로 해소했다:

아래 두 원천은 지금 적재하지 않는다. 저장된 행과 0046 규칙을 읽을 때만 쓴다.

| dataset | 자연키 (사건 단위) | 라이프사이클 |
|---------|-------------------|-------------|
| `kma_weather_alerts` | `{region_code}::{현상 토큰}` (`kma_alert_natural_key`) — tm_fc/seq/등급 제외. 현상 토큰(호우/풍랑/…)은 `notice_type`이 generic으로 접는 특보를 구분한다 | rolling window의 발표·해제를 계보별 최신 event로 접는다. 발표는 `present=true`, 해제는 `present=false`이며 bundle 적재·event 상태·Feature 종료/재개를 한 transaction에서 반영한다 |
| `krex_traffic_notices` | 사건 단서 `occurred_date::…::incident_type_code` (기존) — **feature_id에서 bjd_code 제거**(이동하는 정체가 동 경계를 넘으면 재키잉되던 버그) | authoritative snapshot의 활성 계보 집합을 CAS한 뒤 bundle 적재·member 상태·중복 정리·Feature 종료/재개를 한 transaction에서 반영한다 |

Alembic 0046부터 라이프사이클 정본은
`provider_sync.notice_lifecycle_scopes`와 `provider_sync.notice_lineage_states`다. scope PK는
`(provider, dataset_key, source_entity_type)`이며 `mode`는 전체 목록형 `snapshot`과
발표·해제형 `event` 중 하나다. member row가 없는 계보는 `unknown`으로 취급하며, 특히 KMA
3일 rolling window에서 보이지 않았다는 이유만으로 `false`로 바꾸지 않는다. 0046은 기존
계보를 backfill하지 않으므로 이 보수적 규칙이 배포 직후의 오종료도 막는다.

모든 notice 상태 materialize는 전역 transaction advisory lock
`hashtextextended('kortravelmap:notice-snapshot-reconcile', 0)`으로 직렬화한다. 같은 Feature가
여러 provider/dataset 계보에 연결돼도 scope 하나만 보고 닫지 않고, 계보별 구조적 winner를
전역으로 다시 계산한다. open-ended `present=true`가 하나라도 있으면 Feature를 열고, finite
present만 있으면 가장 늦은 provider `valid_until`까지 노출한다. `unknown` winner가 섞이면
이미 열린 종료시각을 줄이지 않고 명시 finite present가 더 길 때만 연장한다. 모든 winner가
`false`일 때만 닫으며 `valid_end_time`에는 그 winner들의 마지막 `changed_at`(최댓값)을 쓴다.
이 규칙으로 한 provider의 소멸·해제가 다른 provider의 활성 공지를 지우지 않는다.

KMA는 발표 bundle 원문의 `issued_at`(없으면 `valid_start_time`/`fetched_at`)과 해제의
`closed_at`을 event 시각으로 사용하고, 발표의 `effective_until`은 member `valid_until`로
분리해 보존한다. 한 rolling window 안에서는 계보별 최신 한 건만 남긴다. 저장된 같은
계보보다 오래된 event는 상태와 bundle 적재에서 모두 무시하고, 같은 시각의 발표·해제 또는
예정 종료 충돌은 실패시킨다. 반면 다른 계보의 늦은 event는 scope watermark와 무관하게
적용한다. 발표·해제 상태, 수락된 최신 bundle 적재, 공유 winner 재평가가 원자적이므로 이전
해제보다 늦은 재발표는 같은 Feature를 다시 열고, 실제 해제가 예정 종료보다 빠르면 더 이른
시각에 닫는다. 이미 지난 finite 발표 bundle은 soft-delete Feature를 되살리지 않는다. event가
없는 batch도 scope `applied_at`을 전진시켜 관측 사실을 남긴다.

read 경로 — **수집 feed에 없는(종료된) notice는 모든 API read에서 기본 제외**한다
(사용자 요구: "수집 시 notice가 없으면 과거 자료로 보여주지 말고 노출하지 않음").
종료 판정은 `valid_end_time`이 채워졌는지로만 하며(last_seen 최신성에 의존하지 않으므로
이후 poll이 실패해도 이미 닫힌 notice는 계속 숨는다), KREX snapshot 상태 반영과 KMA 해제가
이 컬럼을 채운다:

- 지도 bbox·클러스터, 이름 검색(`search_features`), 주변
  (`features_nearby`/POI target), 영역 포함(`features_contained_in_area`), 카테고리
  카운트(`category_feature_counts`)는 모두 계보별 latest만 남기고
  `valid_end_time`이 지난 notice를 숨긴다(`_PUBLIC_ACTIVE_NOTICE_FILTER_SQL`).
- admin feature 목록(`list_admin_features`)도 **기본 제외**로 전환 —
  감사가 필요하면 `include_ended=true`(API query param) / `종료 포함`으로 조회.
- infra raw 단건/다건(`get_feature_row`/`get_feature_rows_by_ids`)은 admin 감사와 내부
  참조를 위해 종료 notice도 보존한다. 그러나 public feature 상세·observation history·
  service batch는 `public_active_notice_feature_ids`로 같은 active/latest 필터를 적용해
  종료/구버전 ID를 404 또는 `missing`으로 처리한다.

중복 자체는 원자적 lifecycle materialize가 write 시점에 soft-delete하고, 구세대 identity
잔존분은 마이그레이션 `0040_notice_dedup_cleanup`이 일회성 정리했다.
latest 판정은 feature·계보에 연결된 current source record 중
`(COALESCE(last_seen_at, imported_at, fetched_at), source_record_key)` 내림차순의
**실제 한 행**을 먼저 고른 뒤, feature 사이에서 같은 tuple → 현 canonical identity →
`feature_id` 오름차순으로 결정한다. 두 컬럼의 `max()`를 따로 합성하면 존재하지 않는
tuple이 생겨 read에서 winner가 둘 남거나 write lifecycle materialize가 다른 feature를
남길 수 있으므로 그 방식은 사용하지 않는다.

`snapshot` mode는 전체 현재 목록을 받는 원천에 쓴다. 활성 계보 집합의 fingerprint를 만들고, 0046 scope의 `applied_at`보다 과거인
snapshot은 거부한다. 같은 시각·같은 fingerprint는 멱등 재적용이고, 같은 시각·다른 fingerprint는 충돌로 실패한다. member `changed_at`은
`present`가 실제로 바뀔 때만 갱신한다. bundle 적재, 상태 동기화, 중복 정리, 종료·재개를 한 transaction에서 실행하므로 부분 반영은 없다.
지금 이 mode로 적재하는 원천은 없다.

## 6. 핵심 함수

```python
# providers/krforest_safety.py
def landslide_forecast_issues_to_bundles(
    items: Iterable[LandslideForecastIssueItem], *, fetched_at: datetime
) -> list[FeatureBundle]:
    ...
```

## 7. 마커 스타일

| notice_type | maki icon | color |
|-------------|-----------|-------|
| `traffic`, `traffic_accident`, `road_closure`, `roadwork` | `roadblock` | `P-14` (검정) |
| `weather_alert`, `heavy_rain_warning` | `rainwear` | `P-08` (파랑) |
| `heavy_snow_warning` | `snowflake` | `P-07` (하늘) |
| `heat_wave_warning` | `temperature` | `P-15` (주홍) |
| `earthquake` | `alert` | `P-14` |
| `landslide_warning` | `alert` | `P-12` (갈색) |
| `coastal_isolation` | `alert` | `P-13` (회색) |
| `access_restriction` (ADR-027) | `barrier` | `P-13` (회색) |
| `fire_alert` (ADR-027) | `fire-station` | `P-15` (주홍) |
| 기타 `safety` | `alert` | `P-14` |

`notice_marker_style(notice_type, severity)` helper 제공.

## 8. Dagster

| asset | dataset_key | cron | group |
|-------|-------------|------|-------|
| `feature_notice_krforest_landslide_forecast_issues` | `krforest_landslide_forecast_issues` | 5~10월 `20 * * 5-10 *`, 나머지 달 `20 1,5,9,13,17,21 * 1-4,11,12 *` | `features_notice` |

ConcurrencyConfig: provider별 `max_concurrent=1`.

## 9. 보관 정책

`docs/architecture/data-model.md` §7 + ADR-017:
- notice 종료일(없으면 발표일) +1년 후 purge — **구현됨(#632)**:
  `feature_repo.purge_expired_notices`(soft-delete, ADR-017 원문 보존)를
  maintenance job(`consistency_dedup_refresh`)의 `purge_expired_notices` op가
  주기 실행한다. 보존 기간은 op config `retention`(기본 `'1 year'`).
- 활성(현재 유효) notice만 frontend에 표시 — bbox/검색 read 필터가
  `valid_end_time` 지난 notice를 숨긴다(§5.4).

## 10. 검증

### fixture

- C05D: `krforest_landslide_issued.json`, `krforest_landslide_released.json`,
  `krforest_landslide_same_lineage_reissued.json`

### 통합 테스트

- `normalize_notice_type` 한/영 alias 전수 검증
- `severity` 정규화 (provider 등급 → 0-5)
- 만료 notice purge 동작
- frontend 표시 필터 (`valid_end_time > now()`)

## 11. 후속

- 산사태 발령의 공식 행정구역 코드/geometry source가 제공될 때만 위치·영역을 보강한다.
- 알림 자동 전송 (PinVi trip POI가 영향 지역과 겹치면 사용자에게 push).
