# Feature 모델과 Map 저장 경계

[Common Feature 모델](https://github.com/digitie/kor-travel-common/blob/153f356090ccaa007522b6a9bad5e9a7db41123d/docs/architecture/feature-model.md)이 종류별 모델과 공개 필드의 정본이다. [식별자 계약](https://github.com/digitie/kor-travel-common/blob/153f356090ccaa007522b6a9bad5e9a7db41123d/docs/architecture/feature-contract.md)은 기존 별칭·UUID·나열 순서와 참조 검증을 정의한다.

Map의 `dto`와 `core.ids`는 같은 타입과 함수를 다시 내보낸다. 원본 자료와 적재 작업, 저장·공개 정책은 Map에서 관리한다. 링크 호환을 위해 기존 저장 관련 절 번호를 유지한다.

## 10. 영업시간

장소의 `feature.feature_places.business_hours`와 행사의 `feature.feature_events.opening_hours`는
선택적 JSONB다. 형식과 조회 시점 판정은 [영업시간](feature-opening-hours.md)을 따른다.

## 11. `SourceRecord`

```python
class SourceRecord(BaseModel):
    source_record_key: str                # make_source_record_key(...) 결과
    provider: str
    dataset_key: str
    source_entity_type: str
    source_entity_id: str
    raw_payload_hash: str
    source_version: str | None = None
    raw_name: str | None = None
    raw_address: str | None = None
    raw_longitude: Decimal | None = None
    raw_latitude: Decimal | None = None
    raw_data: dict[str, Any] = Field(default_factory=dict)
    fetched_at: datetime
    imported_at: datetime = Field(default_factory=kst_now)
    expires_at: datetime | None = None
```

고유성: `(provider, dataset_key, source_entity_type, source_entity_id, raw_payload_hash)`.
`SourceRecord`는 `dto`가 `core`를 import하지 않도록 `.key()` 메서드를 두지 않는다.
provider 변환 함수가 `make_payload_hash(...)`와 `make_source_record_key(...)`를
호출해 `source_record_key`를 명시적으로 넣는다.

## 12. `SourceLink`

```python
class SourceLink(BaseModel):
    feature_id: str
    source_record_key: str
    source_role: SourceRole = SourceRole.ENRICHMENT
    match_method: str                    # 'natural_key', 'reverse_geocode', 'place_phone_search', 'dedup_merge', ...
    confidence: int = Field(ge=0, le=100)
    created_at: datetime = Field(default_factory=kst_now)
```

primary 판정은 `source_role=SourceRole.PRIMARY` 하나로 표현한다.

## 13. `FeatureFile` (persisted row) / `FeatureFileSource` (dto)

`kortravelmap.dto`에 있는 파일 모델은 **`FeatureFileSource` 하나**다(업로드 전
입력). 아래 `FeatureFile`은 객체 저장소 적재 후의 **저장 row 형상**(`feature.
feature_files` 테이블, `docs/architecture/data-model.md` §5 정본)을 기록한 것으로, repo/SQL이
관리하며 별도 Pydantic dto 클래스로 구현돼 있지 않다. RustFS/업로드 계약 정본은
`docs/architecture/feature-files-rustfs.md`다.

```python
# persisted row 형상 (feature.feature_files) — dto 클래스 아님
class FeatureFile:
    file_id: str                         # make_feature_file_id(feature_id, bucket, object_key)
    feature_id: str
    file_type: Literal["image", "video", "audio", "document", "file"] = "image"
    storage_backend: str = "s3"          # validator로 's3' 강제 (RustFS 포함)
    bucket: str
    object_key: str
    source_url: str | None = None
    public_url: str | None = None
    content_type: str | None = None
    byte_size: int | None = Field(default=None, ge=0)
    checksum_sha256: str | None = None
    width: int | None = Field(default=None, ge=1)
    height: int | None = Field(default=None, ge=1)
    role: Literal["primary", "thumbnail", "gallery"] = "gallery"
    display_order: int = Field(default=0, ge=0)
    alt_text: str | None = None
    provider: str | None = None
    dataset_key: str | None = None
    source_record_key: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=kst_now)
    updated_at: datetime = Field(default_factory=kst_now)
```

```python
class FeatureFileSource(BaseModel):
    """provider 측 ETL이 생성하는 업로드 입력 DTO."""
    feature_id: str
    source_url: str
    role: Literal["primary", "thumbnail", "gallery"] = "gallery"
    display_order: int = 0
    provider: str | None = None
    dataset_key: str | None = None
    source_record_key: str | None = None
    content_type: str | None = None
    alt_text: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
```

`upload_feature_files(sources)` → 다운로드 + 업로드 + FeatureFile 메타 생성.

## 14. `WeatherValue` (ADR-010)

> **정의만 유지(ADR-105).** Map은 `WeatherValue`를 적재·저장·조회하지 않는다 — 값 표는 migration
> `402`가 DROP했고 키 함수 `make_weather_value_key`도 제거됐다. DTO와 enum은 API 재도입 방지 검사가
> 기대는 정의로 남긴다. 아래는 당시 계약 기록이다.

```python
class WeatherValue(BaseModel):
    feature_id: str
    provider: str
    weather_domain: WeatherDomain
    forecast_style: ForecastStyle
    timeline_bucket: TimelineBucket | None = None
    metric_key: str = Field(min_length=1)    # T1H, TMP, REH, WSD, RN1, PTY, SKY, FIRE_RISK ...
    issued_at: datetime | None = None
    valid_at: datetime | None = None
    valid_from: datetime | None = None
    valid_until: datetime | None = None
    observed_at: datetime | None = None
    source_metric_key: str | None = None     # provider 원문 키
    source_metric_name: str | None = None
    metric_name: str | None = None           # 표준 이름 (한글 가능)
    value_number: Decimal | None = None
    value_text: str | None = None
    unit: str | None = None                  # deg_c, %, m/s, mm, code, score ...
    severity: str | None = None
    normalization_version: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    collected_at: datetime = Field(default_factory=kst_now)
    source_record_key: str | None = None

    def identity(self) -> tuple:
        return (self.feature_id, self.provider, self.weather_domain.value,
                self.forecast_style.value, self.metric_key,
                self.issued_at, self.valid_at, self.observed_at)
```

`timeline_bucket`은 분류 결과라 unique key에 포함 안 함. 자세한 매핑은
`docs/etl/weather-feature-normalization.md` (별도).

## 15. `PriceValue`

```python
class PriceValue(BaseModel):
    feature_id: str
    provider: str                        # canonical provider name (ADR-024)
    price_domain: PriceDomain            # provider별 가격 dataset 식별자 (enum)
    product_key: str                     # 'gasoline', 'diesel', 'lpg', 'adult', 'child', ...
    product_name: str | None = None      # 표준 한글 이름
    source_product_key: str | None = None    # provider 원천 product code
    source_product_name: str | None = None   # provider 원천 product 이름
    observed_at: datetime
    value_number: Decimal                # NUMERIC(14,4) 정합, 0 이상
    unit: str = "KRW"                    # 'KRW', 'KRW/L', 'KRW/회' ...
    normalization_version: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    collected_at: datetime = Field(default_factory=kst_now)
    source_record_key: str | None = None

    def identity(self) -> tuple:
        return (self.feature_id, self.provider, self.price_domain.value,
                self.product_key, self.observed_at)
```

> `PricePoint`(price_category/retention_days)은 현재 dto에 구현되어 있지 않다.
> price 시계열은 `PriceValue`만 dto이고, `feature_id`는 `kind=price` anchor
> feature를 참조한다. DB 정본은 `feature.feature_price_values`
> (`docs/architecture/data-model.md` §8.2)다.

## 16. `ProviderSyncStateRow` (dto 아님 — ORM row)

provider sync state는 dto Pydantic 모델이 아니라 `infra/models.py`의 SQLAlchemy
ORM row `ProviderSyncStateRow`(`provider_sync.provider_sync_state` 테이블 매핑)다.
실제 컬럼 집합과 CHECK는 `docs/architecture/data-model.md` §4가 정본이다. 아래는 그 요약이다 —
초기 설계에 있던 `metadata_hash`/`last_observed_source_version`/`last_attempt_at`/
`last_full_scan_at`/`last_error`/`last_error_at`/`extra`는 구현 스키마에서 제외됐고,
실패 추적은 `last_failure_at` + `consecutive_failures`로 대체됐다.

```python
class ProviderSyncStateRow(Base):  # infra/models.py, provider_sync.provider_sync_state
    provider: str                  # PK
    dataset_key: str               # PK
    sync_scope: str                # PK (DEFAULT 없음)
    status: str = "active"         # active, paused, disabled, failed
    cursor: dict[str, Any]         # JSONB, default {}
    last_success_at: datetime | None = None
    last_failure_at: datetime | None = None
    consecutive_failures: int = 0
    next_run_after: datetime | None = None
    updated_at: datetime           # DEFAULT now()
```

## 17. `ImportJob` (dto 아님 — repo dataclass)

`ImportJob`은 dto Pydantic 모델이 아니라 `infra/jobs_repo.py`의 frozen dataclass
(`ops.import_jobs` 행 표현, repo 반환용)다. 별도 `ImportJobState` enum은 없고
`status`는 `str`다(허용 값 `queued`/`running`/`done`/`failed`/`cancelled`는
`ops.import_jobs` CHECK으로 강제 — `docs/architecture/data-model.md` §9.1 정본).

```python
@dataclass(frozen=True)
class ImportJob:  # infra/jobs_repo.py
    job_id: str
    kind: str                            # 'visitkorea_festival_full_scan', ...
    payload: dict[str, Any]
    status: str                          # queued / running / done / failed / cancelled
    progress: int
    current_stage: str | None
    source_checksum: str | None
    error_message: str | None
    load_batch_id: str | None = None     # T-200 full-load batch id
    parent_job_id: str | None = None     # root import job self-FK
```

`started_at`/`finished_at`/`heartbeat_at`/`created_at` 등 lifecycle 타임스탬프 컬럼은
`ops.import_jobs` 테이블에 있으며 repo dataclass에는 포함되지 않는다.

## 18. `FeatureBundle` (provider → load 전달 단위)

```python
class FeatureBundle(BaseModel):
    feature: Feature
    source_record: SourceRecord
    source_link: SourceLink

    @property
    def detail(self) -> PlaceDetail | EventDetail | NoticeDetail | RouteDetail | AreaDetail | None: ...
```

`AsyncKorTravelMapClient.load_feature_bundles(bundles)`이 받는 단위.
`detail`은 별도 필드가 아니라 `feature.detail` alias다. PR#26 기준 bundle은
`feature`/`source_record`/`source_link` 3개 필수 필드만 받으며,
`file_sources`/`weather_values`/`price_values`는 해당 DTO가 구현되는 후속 PR에서
추가한다. `FeatureBundle`은 `source_link.feature_id == feature.feature_id`와
`source_link.source_record_key == source_record.source_record_key`를 검증한다.
