# dagster-boundary.md — kor-travel-map 독립 Dagster 책임 경계

본 문서는 ADR-045 이후 kor-travel-map 독립 프로그램의 Dagster 책임 경계다.

핵심 변경:

- Dagster는 kor-travel-map 독립 프로그램 책임이다.
- kor-travel-map Docker 프로그램이 자체 Dagster webserver/daemon/metadata DB를 가진다.
- 외부 서비스는 kor-travel-map Dagster를 직접 제어하지 않고 kor-travel-map OpenAPI를
  호출한다. 각 외부 서비스가 자체 Dagster를 운영하더라도 kor-travel-map Dagster와
  별개다.
- FastAPI admin API는 feature update request를 만들고, Dagster가 이를 실행한다.
- 메인 라이브러리 `kortravelmap` 자체는 여전히 Dagster를 import하지 않는다.
  Dagster 코드는 별도 패키지 `packages/kor-travel-map-dagster/`에 둔다.

## 1. 책임 매트릭스

| 책임 | 위치 |
|------|------|
| Dagster install / daemon / scheduler | kor-travel-map 독립 프로그램 |
| `@asset`, `@op`, `@job`, `@schedule`, `Definitions` | kor-travel-map Dagster 패키지 |
| Asset/job 이름, dataset_key 매핑, group 구조 | kor-travel-map Dagster |
| Cron schedule (시각, frequency) | kor-travel-map Dagster |
| Asset/job dependency graph | kor-travel-map Dagster |
| `ConcurrencyConfig` 또는 pool 설정(provider 쿼터 보호) | kor-travel-map Dagster |
| Retry policy (`tenacity`/Dagster retry) | kor-travel-map Dagster |
| Run failure 알림 (Slack, Sentry) | kor-travel-map 운영 설정 |
| Dagster metadata DB | `kor_travel_map_dagster` |
| Feature update request queue | kor-travel-map API + `ops.feature_update_requests` |
| Import job progress | kor-travel-map API + `ops.import_jobs` |
| Dagster resource 정의 (engine, file_store, provider clients) | kor-travel-map Dagster |
| **provider 호출 자체** | provider 라이브러리 직접(ADR-006). 단 `kor-travel-concierge-youtube`는 형제 앱 REST export pull(ADR-053) |
| **raw → DTO 변환 (순수 함수)** | **본 라이브러리 (`providers/<name>.py`)** |
| **DB 적재 (raw SQL upsert/COPY)** | **본 라이브러리 (`infra/*_repo.py`)** |
| **객체 저장소 업로드** | **본 라이브러리 (`infra/file_store.py`)** |
| **sync state 갱신** | **본 라이브러리 (`infra/sync_repo.py`)** |
| **import_jobs 큐 관리** | **본 라이브러리 (`infra/jobs_repo.py`)** |
| Dedup scoring / Record Linkage | 본 라이브러리 (`core/scoring.py`) |
| 정합성 검증 룰 (F1~F9) | 본 라이브러리 (`core/integrity.py`, T-201) |
| 외부 사용자/여행계획/POI 도메인 | 외부 서비스 |
| 외부 서비스에서 feature update 요청 | kor-travel-map OpenAPI 호출 |

## 1.1 Dagster metadata storage 마이그레이션

Map 애플리케이션 스키마와 Dagster metadata storage 스키마는 서로 다른 정본이다.
애플리케이션의 `alembic/` chain/head는 `kor_travel_map`만 나타내며,
`kor_travel_map_dagster`의 `public.alembic_version`에는 사용하지 않는다. 반대로
Dagster storage migration은 후보 Dagster 이미지에 설치된 `dagster` 패키지의 migration
graph가 유일한 정본이다. source SHA·패키지 잠금 파일·Map 애플리케이션 Alembic revision으로
head를 추정하는 경로는 없다.

후보 이미지에는 다음 안정 명령이 포함된다.

```text
ktm-dagster-storage head
ktm-dagster-storage migrate
```

- `head`는 DB나 `DAGSTER_HOME`에 연결하지 않고, 후보 이미지가 실제로 설치한 Dagster
  package의 단일 Postgres storage migration head를 한 줄 JSON으로 stdout에 낸다.
  head가 없거나 여러 개면 실패한다.
- `migrate`는 `DAGSTER_HOME`과 그 아래 `dagster.yaml`,
  `KOR_TRAVEL_MAP_DAGSTER_PG_URL`을 명시적으로 요구한다. production `DAGSTER_HOME`은
  root-owned `/opt/dagster/dagster_home` exact path만 허용하고, `dagster.yaml`은 mode `0444`
  regular non-symlink이며 storage target이 해당 env 하나인지 확인한다.
- `migrate`는 **멱등**이다(ADR-102). 배포는 metadata DB를 지우지 않으므로 이 one-shot은
  매 배포 영속 DB 위에서 돈다. metadata DB 전용 session advisory lock 안에서
  (1) DB가 application DB로 보이면(`feature`/`provider_sync`/`ops` schema 또는 설치된
  application graph의 revision) **쓰기 전에** 중단하고, (2) ADR-102 이전 이미지가 남긴
  intent/receipt outbox를 `DROP ... IF EXISTS`로 치우고, (3) `public.alembic_version`이
  없을 때만 Dagster `create_all` + head stamp를 한다. 그 뒤 `dagster instance migrate` +
  `reindex`를 실행하고, 설치된 Dagster가 기대하는 table·column·valid index와 필수 data
  migration marker가 **모두 있는지**(여분은 허용하는 부분집합 검사), `alembic_version`이
  정확히 이미지 head 한 행인지 확인한다. 이미 head인 DB에서는 Dagster migrate/reindex 외에
  바뀌는 것이 없다. permit은 읽지 않는다 — Manager는 ADR-51 D-3(2026-09-27)부터 permit
  디렉터리와 `..._STORAGE_PERMIT_IMAGE_ID`/`..._STORAGE_CONFIG_SHA256`을 더 넣지 않는다(그 전에도
  넣으면 무시했다). Map 자신의 compose(M05·로컬)에 남은 permit volume은 후속 정리 대상이다.
- 명령의 stdout은 로그용 결과 JSON(`kor-travel-map.dagster-storage-migration.v4`,
  `schema`/`status`/`head`) 한 줄만 내며, Dagster CLI·DB 드라이버가 DSN을 포함할 수 있는
  진단 출력은 전달하지 않는다. 실패는 DSN·비밀번호·token을 반사하지 않는 유형화된
  오류로 종료한다. Manager는 stdout을 해석하지 않는다 — exit 0 뒤 metadata DB의
  `public.alembic_version`을 직접 읽어 확인한다.
- Dagster webserver/daemon/code-server entrypoint는 migration을 실행하지 않고, metadata DB
  신원도 다시 증명하지 않는다(ADR-102). 기동 전에는 application head 확인
  (`kortravelmap.dagster.runtime_preflight`)만 돈다. Compose의 `dagster-storage-migrate`
  one-shot service가 성공한 뒤에만 장기 실행 service를 시작한다.

이 경계는 Manager가 이미지 내부에서 head를 읽고, 같은 후보 이미지로 Dagster storage
migration을 수행하도록 만든다. 따라서 stale storage schema의 web/daemon 자동
초기화·stamp를 정상 migration으로 오인할 수 없다.

요약:
- **본 라이브러리**: 변환 + 저장 + 검증 (Dagster 없이도 호출 가능한 함수)
- **kor-travel-map API**: OpenAPI, admin UI, queue 생성, 진행 상태 조회/취소
- **kor-travel-map Dagster**: provider sync, feature update, offline upload load,
  consistency/dedup jobs 실행
- **외부 서비스**: OpenAPI client 소비자

## 1.2 현재 구현된 Feature 적재 asset

`packages/kor-travel-map-dagster`는 1차로 이미 구현·검증된 provider 변환 함수만
Dagster asset으로 연결한다. provider API 호출은 resource가 record iterable을
제공하고, asset은 `raw record → FeatureBundle → 주소/좌표 검증 → PostGIS 적재`
흐름만 소유한다.

| asset 이름 | resource key | dataset_key | group |
|-----------|--------------|-------------|-------|
| `feature_place_transport_fuel_stations` | `transport_fuel_stations` | `transport_fuel_stations` | `features_place` |
| `feature_place_transport_rest_areas` | `transport_rest_areas` | `transport_rest_areas` | `features_place` |
| `feature_place_krheritage_items` | `krheritage_items` | `krheritage_heritage_features` | `features_place` |
| `feature_event_krheritage_events` | `krheritage_events` | `krheritage_event_list` | `features_event` |
| `feature_place_mois_licenses` | `mois_license_records` | `mois_license_features_bulk` 기본 | `features_place` |
| `feature_place_knps_points` | `knps_point_records` | `knps_point_dataset_key` resource | `features_place` |
| `feature_geometry_knps_records` | `knps_geometry_records` | `knps_geometry_dataset_key` resource | `features_geometry` |
| `feature_place_krforest_recreation_forests` | `krforest_recreation_forests` | `krforest_recreation_forests` | `features_place` |
| `feature_place_krforest_arboretums` | `krforest_arboretums` | `krforest_arboretums` | `features_place` |
| `feature_route_krforest_mountain_trails` | `krforest_mountain_trails` | `krforest_mountain_trails` | `features_route` |
| `feature_route_krforest_dulle_trails` | `krforest_dulle_trails` | `krforest_dulle_trails` | `features_route` |
| `feature_notice_krforest_landslide_forecast_issues` | `krforest_landslide_forecast_issues` | `krforest_landslide_forecast_issues` | `features_notice` |
| `feature_place_standard_museums` | `standard_museums` | `datagokr_museums` | `features_place` |
| `feature_place_standard_tourist_attractions` | `standard_tourist_attractions` | `datagokr_tourist_attractions` | `features_place` |
| `feature_place_standard_parking_lots` | `standard_parking_lots` | `datagokr_parking_lots` | `features_place` |
| `feature_place_standard_traditional_markets` | `standard_traditional_markets` | `datagokr_traditional_markets` | `features_place` |
| `feature_place_standard_city_parks` | `standard_city_parks` | `datagokr_city_parks` | `features_place` |
| `feature_place_standard_rural_experience_villages` | `standard_rural_experience_villages` | `datagokr_rural_experience_villages` | `features_place` |
| `feature_place_visitkorea_tourist_attractions` | `visitkorea_tourist_attractions` | `visitkorea_tourist_attractions` | `features_place` |
| `feature_place_khoa_beaches` | `khoa_beaches` | `khoa_beaches` | `features_place` |
| `feature_place_transport_airports` | `transport_airports` | `transport_airports` | `features_place` |
| `feature_event_visitkorea_festivals` | `visitkorea_festivals` | `visitkorea_festivals` | `features_event` |
| `feature_place_kor_travel_concierge_youtube` | `kor_travel_concierge_youtube_features` | `youtube_place_candidates` | `features_place` |
| `feature_place_datagokr_file_data` | `datagokr_file_data_records` + `datagokr_file_data_dataset_key` | `datagokr_*` fileData 4종 (`DATAGOKR_FILEDATA_DATASETS`) | `features_place` |
| `feature_place_mcst_culture` | `mcst_culture_records` (파일데이터 13) | `mcst_<slug>` 13종 (`MCST_FILE_DATASETS`) | `features_place` |

weather kind asset 전부(KMA·AirKorea·KREX 휴게소 기상·산림청 산악기상·산불위험예보)와 KMA 기상특보
notice asset, 매분 weather current summary schedule은 2026-10-01 ADR-104·ADR-105로 제거됐다. 이 아래
과거 기록 중 weather를 말하는 단락은 기록이다. KMA(기상청) asset·job·schedule은 2026-10-01 ADR-104로 제거됐다 — KMA는 kor-travel-weather가
소유하고 Map은 KMA data.go.kr 오퍼레이션을 부르지 않는다. 재도입은
`packages/kor-travel-map-dagster/tests/test_map_dagster_has_no_weather.py`가 막는다.

T-VN-40부터 별도 curated overlay asset group은 제거됐다. provider full-snapshot의 authoritative
terminal receipt가 source observation과 candidate generation을 같은 transaction에서 실행한다.

> **2026-10-24 ADR-114 결정 7(1단계, migration `419_retire_pg_transport_values`)** — 유가(주유소·휴게소)·고속도로 돌발의 PG 적재(asset·job·schedule·resource·preview)는 퇴역했고 그 Feature는 `retired`·`suppressed`다. 현재 값은 Valkey `transport_state_*`와 `/v1/service/transport/*`가 준다. 아래 유가·돌발 서술은 이력이다. 장소(주유소·휴게소·공항 place) 적재는 그대로다.

`transport_*` asset 여섯(주유소 place/price, 휴게소 place/price, 고속도로 돌발, 공항)은 2026-10-02
ADR-106부터 provider 라이브러리(OpiNet·KREX·krairport)가 아니라 kor-travel-transport의 내부 export
(`GET /v1/service/exports/*`, transport ADR-013)를 읽는다. provider는 `kor-travel-transport`
(`source_kind=internal`)다. export가 404(토큰·접속 주소·버전)·503(근거 수집 이력 없음·실패·stale)이거나
`collection` 플래그가 서 있거나 완전 snapshot이 0건이면 fetcher가 `failure_kind`를 가진 예외로 실패하고,
그 run은 아무것도 적재·삭제·종료하지 않는다. 공항은 §10의 월 1회 schedule이 있다.

`kortravelmap.providers.datagokr_file_data`는 공용
`feature_place_datagokr_file_data` asset 하나를 사용한다. 정기 실행은
`DATAGOKR_FILEDATA_DATASETS`의 4개 dataset별 schedule이 같은 asset에 서로 다른
`datagokr_file_data_dataset_key`/`datagokr_file_data_records` resource config를 주입해
월 1회 적재한다.

공통 resource:

- `kor_travel_map_client`: `AsyncKorTravelMapClient`.
- `reverse_geocoder`: kor-travel-geo REST v2 기반 `ReverseGeocoder`.
  - ADR-058/F-01로 `reverse_geocoder`는 **필수**다 — base resource는
    `KOR_TRAVEL_MAP_KOR_TRAVEL_GEO_BASE_URL` 미설정 시 `RuntimeError`를 낸다(조용히
    None을 주지 않는다 — feature_id 결정성 보장).
  - blast radius = `_COMMON_RESOURCE_KEYS`를 `required_resource_keys`로 갖는 모든
    feature-load asset(위 §1.1 provider asset들 + `feature_place_mcst_culture`)이 base URL
    미설정 시 resource init에서 함께 실패한다(asset 본문 진입 전 차단).
  - curated_* / maintenance / offline_upload / sensors / batch_dag는 이 key를 쓰지 않는다.
    (종전의 예외였던 KMA 예보 asset은 ADR-104로 제거됐다.)
- `fetched_at`: batch 기준 aware `datetime`(없으면 KST 현재 시각).
- 주소 검증 모드: `strict`|`drop`|`off` 문자열, 기본 `strict`
  (`KorTravelMapSettings.dagster_address_validation`, #376). `strict`는 주소/좌표
  검증 error가 있으면 적재 전 중단한다. 구 `strict_address: bool`은 back-compat로
  남는다(`True`→`strict`, `False`→`off`).

## 2. 표준 Job/Asset 패턴

```python
# packages/kor-travel-map-dagster/assets/visitkorea_festivals.py (후보 위치)
from dagster import asset, RetryPolicy, AssetExecutionContext
from kortravelmap import AsyncKorTravelMapClient
from kortravelmap.infra.sync_state_repo import SyncState  # infra dataclass, not dto

# 주기성은 FreshnessPolicy가 아니라 §10 cron schedule로 잡는다(현재 freshness 미사용).
@asset(
    group_name="features_event",
    retry_policy=RetryPolicy(max_retries=5, delay=60, backoff="exponential"),
    deps=[],  # 다른 asset 의존 없으면
)
async def feature_event_visitkorea_festivals(
    ctx: AssetExecutionContext,
    visitkorea,                # Dagster resource: provider client
    kor_travel_map_client: AsyncKorTravelMapClient,  # Dagster resource
) -> "FeatureLoadResult":
    """raw → bundles → upload files → load → sync state."""
    
    # 1. provider 호출 (provider 라이브러리 직접)
    items = list(await visitkorea.search_festival(...))
    ctx.log.info("fetched", extra={"count": len(items)})

    # 2. 변환 (본 라이브러리 순수 함수)
    bundles = list(
        kor_travel_map_client.providers.visitkorea.festival_to_bundles(
            items, fetched_at=ctx.run.created_timestamp,
        )
    )

    # 3. 적재
    result = await kor_travel_map_client.load_feature_bundles(bundles)
    ctx.add_output_metadata(result.as_metadata())

    # 5. sync state — `upsert_sync_state`는 아직 미구현(후속 PR)이므로 현재는
    #    cursor를 전진시키는 `record_sync_success`(SyncState 반환)를 쓴다.
    await kor_travel_map_client.record_sync_success(
        provider="python-visitkorea-api",
        dataset_key="visitkorea_festival_events",
        cursor={"last_pageNo": items[-1].pageNo if items else None},
    )
    return result
```

5단계는 표준. provider별 차이는 1, 2, 3에 한정 (4, 5는 동일).

## 3. Dagster 없이도 호출 가능 (테스트/디버그)

본 라이브러리의 모든 helper는 Dagster context 없이 호출 가능:

```python
# 통합 테스트 또는 디버그 스크립트
async def main():
    settings = KorTravelMapSettings()
    engine = create_async_engine(settings.pg_dsn.get_secret_value())
    client = AsyncKorTravelMapClient(engine=engine, ...)
    
    # provider 직접 호출
    visitkorea = AsyncVisitKoreaClient(...)
    items = list(await visitkorea.search_festival(...))
    
    # 라이브러리 변환 + 적재
    bundles = list(client.providers.visitkorea.festival_to_bundles(items))
    result = await client.load_feature_bundles(bundles)
    print(result)

asyncio.run(main())
```

이래서 unit/integration 테스트가 Dagster 의존 없이 빠르게 돈다 (`docs/test-
strategy.md`).

## 4. dataset_key 표준 (본 라이브러리 제공)

`kortravelmap.providers.<name>` 모듈마다 `DATASET_KEY: Final[str]` 상수 노출.
kor-travel-map Dagster asset/job이 이 상수를 import해서 dataset_key를 일관 사용:

```python
# packages/kor-travel-map-dagster/assets/visitkorea_festivals.py
from kortravelmap.providers.visitkorea import DATASET_KEY as VISITKOREA_FESTIVAL_DATASET_KEY

# asset 이름 / Dagster metadata에 사용
ctx.log.info("loaded", extra={"dataset_key": VISITKOREA_FESTIVAL_DATASET_KEY})
```

전체 dataset_key 카탈로그는 `docs/architecture/provider-contract.md` §3.

## 5. asset/job 명명 규약

kor-travel-map Dagster의 asset/job 이름 **명명 가이드라인**이다. 실제 구현된 asset
정본은 §1.1이며, 아래 표에서 `feature_<kind>_<provider>_<entity>` 형식과 group이
아직 구현되지 않은 provider는 `forward-looking`으로 표시한다. 구현된 C05A~D 행은
§1.1의 실제 asset 이름과 동일하게 유지한다.

| asset 이름 | dataset_key | group |
|-----------|-------------|-------|
| `feature_event_visitkorea_festivals` | `visitkorea_festivals` | `features_event` |
| `feature_place_mois_licenses` | `mois_license_features_bulk` | `features_place` |
| `feature_place_transport_fuel_stations` | `transport_fuel_stations` | `features_place` |
| `feature_place_khoa_beaches` | `khoa_beaches` | `features_place` |
| `feature_place_krheritage_items` | `krheritage_heritage_features` | `features_place` |
| `feature_area_krheritage_gis_spca` (forward-looking) | `krheritage_gis_spca` | `features_area` |
| `feature_event_krheritage_events` | `krheritage_event_list` | `features_event` |
| `feature_place_krforest_recreation_forests` | `krforest_recreation_forests` | `features_place` |
| `feature_route_krforest_mountain_trails` | `krforest_mountain_trails` | `features_route` |
| `feature_route_krforest_dulle_trails` | `krforest_dulle_trails` | `features_route` |
| `feature_place_transport_rest_areas` | `transport_rest_areas` | `features_place` |
| `feature_notice_krforest_landslide_forecast_issues` (C05D) | `krforest_landslide_forecast_issues` | `features_notice` |
| `feature_dedup_review` | (운영) | `features_quality` |
| `feature_consistency_reports` | (운영, T-201) | `features_quality` |

## 6. ConcurrencyConfig (provider 쿼터)

```python
# packages/kor-travel-map-dagster/definitions.py
from dagster import Definitions, ConcurrencyConfig

defs = Definitions(
    assets=[...],
    resources={...},
    asset_concurrency_configs={
        "opinet_api":    ConcurrencyConfig(max_concurrent=1),
        "kma_api":       ConcurrencyConfig(max_concurrent=1),
        "datagokr_api":  ConcurrencyConfig(max_concurrent=2),
        "visitkorea_api": ConcurrencyConfig(max_concurrent=1),
        "krheritage_api": ConcurrencyConfig(max_concurrent=1),
        "kakao_local":   ConcurrencyConfig(max_concurrent=2),
        # 객체 저장소 (S3 호환)는 max_concurrent 4~8 정도 (provider 아님)
        "object_store_uploader": ConcurrencyConfig(max_concurrent=8),
    },
)
```

provider별 max_concurrent는 그 provider의 분당 쿼터 / 안전 마진으로 결정.

## 7. Resource 정의 (kor-travel-map Dagster)

```python
# packages/kor-travel-map-dagster/resources.py
from dagster import resource, ResourceDefinition
from kortravelmap import AsyncKorTravelMapClient

@resource(config_schema={...})
def kor_travel_map_client_resource(init_context):
    settings = KorTravelMapSettings()
    engine = create_async_engine(settings.pg_dsn.get_secret_value())
    file_store = create_file_store(settings)
    kor_travel_geo = AsyncAddressClient(...)
    providers = {...}
    return AsyncKorTravelMapClient(
        engine=engine, file_store=file_store,
        kor_travel_geo_client=kor_travel_geo, providers=providers,
        settings=settings,
    )

@resource
def visitkorea_resource(init_context):
    return AsyncVisitKoreaClient(service_key=...)

# ... 나머지 provider
```

본 라이브러리는 resource 정의를 노출하지 않는다 — Dagster 의존하지 않으므로.

## 7.1 OpenAPI 기반 feature update queue

Admin UI 또는 외부 서비스는 Dagster를 직접 호출하지 않고 다음 OpenAPI를 호출한다.

```http
POST /ops/pipeline/requests
```

대표 scope:

- `feature_ids`: 특정 feature 목록.
- `center_radius`: 특정 좌표 중심 반경 `n` km 안 feature.
- `sigungu_by_radius`: 특정 좌표 중심 반경 `n` km와 교차/포함되는 시군구의 feature.
- `bbox`: 지도 bbox 안 feature.
- `provider_dataset`: 특정 provider/dataset/sync_scope.

처리 흐름:

1. API가 scope를 검증하고 대상 feature/provider/dataset을 계산한다.
2. API가 `ops.feature_update_requests`와 `ops.import_jobs` row를 만든다.
3. `run_mode=queued`이면 Dagster sensor가 canonical job이 queued인 request를 JOIN으로
   peek하고 `(request_id, generation)` worker run을 만든다. lifecycle 상태 전이는 canonical
   job 한 행에서만 수행한다.
4. `run_mode=now`도 request/job row를 먼저 저장하고, 같은 sensor queue에서 감지한다.
5. Dagster run은 provider 호출, DTO 변환, 적재, dedup refresh, consistency check를
   수행하고 progress를 `ops.import_jobs`에 갱신한다.
6. API는 `GET /ops/pipeline/executions/update_request/{id}`와
   `GET /ops/pipeline/executions/import_job/{job_id}`로 진행 상태를 제공한다.

세부 OpenAPI 계약은 `docs/architecture/openapi-admin-contract.md`.

## 8. EtlJobSpec helper (선택, 본 라이브러리 제공)

kor-travel-map Dagster가 asset/job 정의할 때 참고용으로, 본 라이브러리가 `EtlJobSpec` dataclass를
제공할 수 있다:

```python
# kortravelmap.dto.etl
from dataclasses import dataclass

@dataclass(frozen=True)
class EtlJobSpec:
    """provider별 ETL 메타데이터.
    
    kor-travel-map Dagster 정의 시 참고용. 메인 라이브러리에는 Dagster import 없음."""
    provider: str
    dataset_key: str
    source_entity_type: str
    feature_kind: FeatureKind | None       # 단일 kind면
    full_scan_interval_days: int | None
    interval_minutes: int | None
    suggested_concurrency: int = 1
    suggested_group_name: str = "features_misc"
    description: str = ""
```

provider 모듈마다 `JOB_SPEC: Final[EtlJobSpec]` 노출:

```python
# kortravelmap.providers.visitkorea
JOB_SPEC = EtlJobSpec(
    provider="python-visitkorea-api",
    dataset_key="visitkorea_festival_events",
    source_entity_type="festival",
    feature_kind=FeatureKind.EVENT,
    full_scan_interval_days=1,
    interval_minutes=None,
    suggested_concurrency=1,
    suggested_group_name="features_event",
    description="VisitKorea (TourAPI) 축제/행사 일 1회 전체 스캔",
)
```

kor-travel-map Dagster는 위 spec을 참고해 asset/schedule을 정의 (메인 라이브러리의
직접 Dagster 의존성은 아님).

## 9. import_jobs 큐와 Dagster의 관계

본 라이브러리의 `ops.import_jobs` 테이블은 Dagster run storage와 **중복이 아니라
분리**:

| 큐 | 용도 |
|----|------|
| Dagster run storage (`kor_travel_map_dagster`) | Dagster run/event/asset metadata |
| `ops.import_jobs` (`kor_travel_map`) | admin/OpenAPI에서 보는 작업 진행률과 취소 상태 |
| `ops.feature_update_requests` (`kor_travel_map`) | 지리 범위/provider 범위 업데이트 요청 |

운영 시 정기 적재와 사용자 트리거 update 모두 Dagster가 실행한다. admin API는
OpenAPI 계약과 queue/progress를 관리한다. 둘 다 advisory lock으로 race를 방지한다
(ADR-011/039).

feature update request 큐는 T-208e 이후 다음 흐름을 따른다.

1. `feature_update_request_queue_sensor`가 120초 간격으로(2026-12-12 15초에서 — §9.2)
   `AsyncKorTravelMapClient.peek_update_requests(limit=10)`를 호출한다.
2. Sensor는 DB 상태를 바꾸지 않고 한 tick에 최대
   `FEATURE_UPDATE_SENSOR_MAX_RUN_REQUESTS=10`개 request id를 Dagster `RunRequest`
   config/tag에 담아 `feature_update_request_worker` 배치를 요청한다(120초당 최대 10
   RunRequest).
3. Worker op `execute_feature_update_request`가
   `AsyncKorTravelMapClient.execute_feature_update_request()`를 호출해 request/import job
   상태 전이와 provider refresh runner 실행을 한 흐름으로 처리한다.
4. Worker run 실패는 `feature_update_request_failure_sensor`가 감지해
   `fail_update_request()`를 best-effort 호출하고, 선택 notifier resource에 알림
   payload를 전달한다.

### 9.2 sensor 최소 간격과 run executor (2026-12-12)

공유 instance(`dagster_shared`)의 `job_ticks`는 sensor 평가마다 한 행을 쓰고 daemon이 오래된 행을 지운다 —
n150 `pg_stat_statements`에서 그 purge(`DELETE FROM job_ticks …`)가 instance 전체에서 가장 비싼 문장이었다.
Map sensor 14개가 하루 약 4만 1천 tick(거의 전부 건너뜀)을 남겼다. 각 sensor가 기다리는 것에 맞춰 간격을 늘렸다:

| sensor | 전 | 후 | 기다리는 것 · 지연 대가 |
| --- | --- | --- | --- |
| `feature_update_request_queue_sensor` | 15초 | 120초 | 관리자·API 갱신 요청(24시간 0건). 요청 → worker run이 최대 2분 늦다 |
| `feature_update_request_failure_sensor` | 30초(기본) | 120초 | worker run 실패(하루 몇 건). request가 `running`으로 2분 더 남을 수 있다 |
| `feature_operation_{queued,starting,started,canceling,success,failure,canceled}_sensor` | 30초(기본) | 120초 | Map run 상태 이벤트. tick당 run 5건(Dagster `DAGSTER_RUN_STATUS_SENSOR_PROCESS_LIMIT`, panel-only 포함) → 상태마다 시간당 약 150 run(n150 최대 61/시간), operation 이벤트는 tick당 하나라 시간당 30건 |
| `feature_operation_reconciliation_sensor` | 30초 | 300초 | 놓친 이벤트·active root 뒷받침. 확정 지연 300초·멈춤 900초보다 촘촘할 이유가 없다 |
| `failed_transport_state_run_sensor` | 30초(기본) | 300초 | transport 상태 job 실패(7일 65건). 알림(ERROR 로그)이 최대 5분 늦다 |
| ~~`mcst_job_failure_sensor`·`mcst_job_canceled_sensor`~~ | 30초(기본) | 300초 → **삭제** | 월 1회 MCST job. 2026-12-12 alembic 476에서 퇴역 — Dagster 실패는 API 운영 콘솔 브리지(실패 서명·경보)가 본다 |
| `mois_load_continuation_sensor`·`kor_travel_geo_release_sensor` | 300초 | 300초 | 그대로 |

하루 tick: 약 40,900 → 약 8,200(−80%). 가장 느린 sensor × 10이 Map API sensor tick 창(1시간) 안이어야 한다
(`tests/unit/test_dagster_tick_window.py`) — 상한은 360초다.

run executor는 kortravelcommon 0.1.0.dev5 `dagster_runtime`을 쓴다. `DefaultRunLauncher`는 run마다 code location을 다시
import하는 run worker를 띄우고, `multiprocess_executor`는 step마다 자식 프로세스를 하나 더 띄워 import를 반복한다.

- 재시도 대기가 없는 job — transport·weather 상태 job 12개, `feature_operation_completion`,
  `feature_update_request_worker`, `map_run_heartbeat`, `full_load_batch_consistency_gate`, `offline_upload_load`,
  `place_wikipedia_supplements`, `tourapi_photo_gallery_images_job` — 은 `single_process_job`·
  `SINGLE_PROCESS_EXECUTOR`(run 하나 = 프로세스 하나)다. 상태 job의 Valkey 재시도는 op 안에서 기다리고
  `seconds_to_wait=0`으로 요청한다(`upstream_signal.retry_state_store_outage`) — in-process executor의 재시도 대기는
  종료 요청·run 상한 취소를 막기 때문이다.
- 재시도 대기(`RetryPolicy(delay=...)`)가 있는 job — 적재 asset job, `consistency_dedup_refresh`,
  `cache_target_snapshot_gc`, `managed_file_scan`, `manual_provider_dedup_detection`, `mois_localdata_source_sync` —
  은 Definitions 기본 `RETRY_WAIT_EXECUTOR`(종전 `multiprocess_executor.configured({"max_concurrent": 1})`와 같다)다.
  이 op들은 async라 sync 전용 `dagster_retry.retry_in_op`을 쓸 수 없다.
- `tests/test_executor_selection.py`가 job마다 `executor_for(ops)`와 같은지 대조한다. `consolidated_job`은 쓰지 않는다 —
  자주 도는 상태 job은 cron이 서로 다르고(:03/10분·:17·:25/:40·:27·:48), job마다 실패·stale 판정·run 상한·우선순위가
  따로라 run 하나로 묶으면 그 경계를 잃는다.

### 9.1 Canonical provider feature-load tracking (T-ADM-C3e)

schedule/manual/sensor/backfill feature-load run은 `ops.import_jobs`에 run root 한 건과 선택한
exact provider/dataset pair child를 남긴다. immutable operation registry가 job/asset selection,
registry version, 해석된 비민감 run-config snapshot을 canonical catalog와 교차 검증한다.
등록 작업의 identity 누락·불일치는 provider resource factory 전 DB-only guard에서 fail-closed하며
provider I/O와 DB load는 0이다. registry 밖 임의 user-code job만 canonical coverage 없이 Dagster
보조 패널에 남긴다.

event-backed QUEUED/STARTING/STARTED/CANCELING 각 run-status sensor가 root와 selection 전체 child를
1차 ensure한다. event mapping이 없는 NOT_STARTED/MANAGED는 periodic scan/guard가 queued-like로
처리한다. 모든 live
provider resource가 guard에 의존하며, public asset wrapper가 raw runner 직전 마지막 ensure와 자기
pair 성공을 기록한다. MCST raw runner는 wrapper-owned pair completion callback만 호출한다.
`FeatureUpdateAssetRunner`는 raw 함수 경로이므로 standalone tracking을 만들지 않는다. terminal과
놓친 event는 provider-resource-free run-status/reconciliation sensor가 마무리하며, DB→Dagster
active-root keyset scan은 매 sweep 끝에서 처음으로 wrap한다. main library는 Dagster enum을 import하지
않고 자체 문자열 Literal과 짧은-transaction client method만 노출한다.

Dagster SUCCESS run의 root 완결(`reconcile_dagster_feature_run` 안의 `feature.finalize_provider_curation_root`
CALL)은 sensor tick에서 하지 않는다(ADR-112 결정 0-1). sensor는 SUCCESS run에 ensure만 하고, 완결은
`feature_operation_completion` job의 run이 한다. 그 run 하나는 active root 목록을 한 번 훑어 Dagster SUCCESS인 root를
차례로 완결하는 sweep이다. pool `kor_travel_map.feature_operation_completion`으로 인스턴스 전역에서 하나씩 돈다.
1차 요청은 success 상태 sensor가 SUCCESS run마다 내고(아직 시작하지 않은 sweep이 있으면 생략), reconcile sensor의 DB
page는 "SUCCESS인데 active"인 root를 보면 15분 간격으로 뒷받침 요청을 낸다. 완결 전까지 root는 `running`이고 `done`은
완결과 같은 트랜잭션에서만 생긴다. root 하나의 완결 실패는 sweep run을 실패시키지 않는다(error 로그·metadata, 다음 sweep이
재시도). FAILURE·CANCELED reconcile은 완결이 없어 sensor 안에 그대로 있다. sweep의 트랜잭션은
`client_connection_check_interval=10s`를 걸어, sweep worker가 죽으면 서버가 그 완결 CALL을 스스로 취소한다.

reconcile sensor의 재시도·멈춤 알림·닫기는 ADR-112 결정 1~7이다. Dagster page는 run R을 (a) operation key 없음,
(b) 이번 tick에 R의 root가 있음을 확인함, (c) abandon이 R의 `reconcile_abandoned` 기록을 commit함 중 하나일 때만
지나가고, 아니면 R에서 멈춰 R을 머리(head)로 둔다. tick 본문은 고정 40초(Dagster page 마감 +20초, DB page +40초)이고,
sensor가 여는 트랜잭션마다 서버 쪽 `statement_timeout`(남은 시간 − 3초)·`lock_timeout`(min(5초, 남은 시간 − 4초))을
`set_config(..., true)`로 건다(SERIALIZABLE이면 isolation 문 다음). run storage 동기 읽기는 slot 하나짜리
`call_with_deadline`에서 돈다. 멈춤 시계는 cursor 선택 키 `head`·`db_watch`(비면 cursor 바이트가 앞 판과 같다)이고,
처음 본 실패에서 15분이 지나면 `ops.system_log`에 `feature_operation.reconcile_stalled`를 시계마다 한 시간에 한 행
남긴다. 정한 실패(CLOSABLE)만 `abandon_dagster_feature_run`으로 닫고, 나머지는 재시도·알림만 한다. 운영자 수동 닫기는
`ktmctl reconcile-abandon <run_id> --dagster-status <STATUS|missing>`이다.

root raw Dagster status와 engine create/start/finish timestamp는 DB lifecycle과 별도로 보존한다.
root progress는 완료 pair 비율이고 pair별 결과는 `provider_datasets[]`가 정본이다. C3d marker가
먼저면 sensor는 base를 덮지 않고 cancellation coordinator가 same-marker CAS로 raw terminal과
engine timestamp를 기록한다. queued feature-load+run-id는 generic queued DB-only 취소가 아니라
run-backed active라 shared run을 한 번 terminate하고 authoritative terminal을 reconcile한다.

offline upload load job은 T-208h 이후 다음 흐름을 따른다.

1. Admin API/UI가 원본 파일을 RustFS 등 객체 저장소에 보존하고
   `ops.offline_uploads` row를 만든다. D-14 기준 운영 버킷은 `kor-travel-map-uploads`이며,
   원본은 만료 없이 보존한다.
2. 운영자가 admin UI에서 load를 누르면 admin API가 Dagster GraphQL `launchRun`으로
   `offline_upload_load` job을 `upload_id` config와 함께 실행한다. Dagster UI에서
   같은 job을 수동 실행할 수도 있다.
3. Op `load_offline_upload`는 `offline_upload_store` resource로 `storage_key` bytes를
   읽고, `byte_size`와 `checksum_sha256`을 검증한다.
4. 현재 첫 구현은 JSON/JSONL `FeatureBundle` dump만 지원한다. parser는 kind별 detail
   DTO hydrate 후 `FeatureBundle` validation을 수행한다.
5. `AsyncKorTravelMapClient.run_offline_upload_load_job()`이 provider/dataset/scope advisory
   lock을 잡고 `ops.import_jobs` + `ops.offline_uploads` 상태 전이와 PostGIS 적재를 한
   transaction으로 처리한다.
6. 기본 `offline_upload_store` resource는 `KOR_TRAVEL_MAP_OBJECT_STORE_*`와
   `KOR_TRAVEL_MAP_OFFLINE_UPLOAD_BUCKET`에서 RustFS/S3 호환 client를 만든다.
7. Multipart `/admin/offline-uploads*` 기본 API/UI는 T-208h에서 구현됐다.
   CSV/TSV column mapping과 validation wizard는 후속 T-208i다.

## 10. 정기 schedule 구현 (kor-travel-map Dagster)

`packages/kor-travel-map-dagster/src/kortravelmap/dagster/schedules.py`가
현재 schedule이 필요한 Feature 적재 asset의 provider별 schedule을 등록한다. 모든 schedule은
`execution_timezone="Asia/Seoul"`이고, 같은 시각에 외부 API 호출이 몰리지 않도록
분/요일을 분산한다. 기본 status는 `schedule_defaults.RUNNING_BY_DEFAULT_SCHEDULES`가 정한다
(2026-12-04): prod에서 의도해서 돌리는 schedule은 기본 `RUNNING`, 새 schedule·첫 적재 확인 전은 기본
`STOPPED`다. Dagster에 저장된 instigator 상태(`start`/`stop`)는 코드 기본값을 덮는 drift이고, n150 회전은
`reset`으로 코드 기본값에 수렴한다([scripts/n150/README.md §Dagster freeze](../../scripts/n150/README.md#dagster-freeze)).
standalone·격리 live 환경에서 daemon을 띄우면 기본 RUNNING schedule이 돈다 — 돌리지 않을 환경에서는 stop한다.

| schedule | asset job | cron | 비고 |
|----------|-----------|------|------|
| `feature_event_visitkorea_festivals_daily_schedule` | `feature_event_visitkorea_festivals_job` | `35 4 * * *` | TourAPI 축제·행사 매일(유일한 축제 원천, 2026-11-10 — 표준데이터 축제·보강 job 퇴역) |
| `feature_place_transport_fuel_stations_weekly_schedule` | `feature_place_transport_fuel_stations_job` | `35 0 * * *` | 주유소 place 매일 00:35 KST — 이름의 weekly는 역사(geo-heavy pool, transport export, 바뀐 주유소만 — 가격·판촉 키는 payload에서 뺀다) |
| `feature_place_transport_rest_areas_weekly_schedule` | `feature_place_transport_rest_areas_job` | `20 4 * * 1` | 휴게소 place 주 1회(transport export) |
| `feature_route_krforest_mountain_trails_monthly_schedule` | `feature_route_krforest_mountain_trails_job` | `25 4 4 * *` | 산림청 등산로 월 1회(C05A) |
| `feature_route_krforest_dulle_trails_monthly_schedule` | `feature_route_krforest_dulle_trails_job` | `35 4 4 * *` | 산림청 둘레길 월 1회(C05A) |
| `feature_notice_krforest_landslide_forecast_issues_six_daily_schedule` | `feature_notice_krforest_landslide_forecast_issues_job` | `20 1,5,9,13,17,21 * * *` | 산림청 산사태 예보발령·해제 하루 6회(C05D) |
| `feature_place_krheritage_items_monthly_schedule` | `feature_place_krheritage_items_job` | `15 2 2 * *` | 국가유산 item 월 1회 |
| `feature_event_krheritage_events_monthly_schedule` | `feature_event_krheritage_events_job` | `25 3 2 * *` | 국가유산 행사 월 1회 |
| `feature_place_mois_licenses_monthly_schedule` | `feature_place_mois_licenses_job` | `35 4 2 * *` | MOIS 재개형 적재 월 1회 시작(활성 run과 합침, ADR-108) |
| `feature_place_knps_points_monthly_schedule` | `feature_place_knps_points_job` | `45 3 3 * *` | KNPS point 월 1회(노브 dataset) |
| `feature_place_knps_points_<dataset>_monthly_schedule` | `feature_place_knps_points_job` | `47~53 3 3 * *` | 나머지 KNPS point dataset마다 1개(registry 유도, #1450) |
| `feature_geometry_knps_records_monthly_schedule` | `feature_geometry_knps_records_job` | `15 4 3 * *` | KNPS geometry 월 1회(노브 dataset) |
| `feature_geometry_knps_records_<dataset>_monthly_schedule` | `feature_geometry_knps_records_job` | `17~19 4 3 * *` | 나머지 적재 대상 KNPS geometry dataset마다 1개(위험지역·선형시설 제외, #1450) |
| `feature_place_kor_travel_concierge_youtube_monthly_schedule` | `feature_place_kor_travel_concierge_youtube_job` | `40 3 3 * *` | kor-travel-concierge YouTube 후보 월 1회 |
| `feature_place_mcst_culture_monthly_schedule` | `feature_place_mcst_culture_job` | `30 4 3 * *` | MCST 문화 파일데이터 13종 월 1회 |
| `mois_localdata_source_sync_weekly_schedule` | `mois_localdata_source_sync` | `0 4 * * 1` | MOIS LOCALDATA source DB sync 주 1회 |
| `consistency_dedup_refresh_daily_schedule` | `consistency_dedup_refresh` | `45 5 * * *` | F1~F10 consistency report(첫 step) + DB 기준 dedup 후보 refresh + 다시 내보내지 않은 pending 후보 재채점(2026-11-30, data-model §9.2) |

MOIS 적재 run은 시간 상한(기본 4시간)에서 멈추고 `kor_travel_map.mois_load.outcome=budget_exhausted`를
남긴다. `feature_place_mois_licenses_continuation_sensor`(기본 STOPPED, 5분 간격)가 마지막 run이
성공·`budget_exhausted`일 때만 같은 run_config로 다음 run을 띄운다. 큐 runner는 MOIS를 건너뛴다
(`dedicated_job_only`). 운영 절차는 [mois-license-feature-etl.md §13](../etl/mois-license-feature-etl.md).

운영 임계값은 SPEC V8 v8_0 + 실제 부하 기반으로 kor-travel-map 운영자가 조정한다.
maintenance schedule `cache_target_snapshot_gc_hourly_schedule`·`managed_file_scan_six_hourly_schedule`·
`manual_provider_dedup_detection_daily_schedule`·`mois_localdata_source_sync_weekly_schedule`은 2026-12-04부터
기본 `RUNNING`이다(prod에서 켜 둔 것을 코드로 옮김).
`consistency_dedup_refresh_daily_schedule`은 2026-11-10(#1468)부터 기본 `RUNNING`이다 —
provider 적재와 달리 `feature_update_request_queue_sensor`가 이 job을 대신 돌려 주지 않아서,
시계가 꺼져 있으면 dedup 후보를 아무도 갱신하지 않았다(prod 큐 367건이 그대로 남았다).
Dagster `default_status`는 **저장된 인스턴스 상태가 없을 때만** 적용된다. UI/API에서 한 번이라도
멈춘 적이 있으면 배포 뒤에도 멈춰 있으므로, 배포 뒤 상태를 보고 필요하면 start한다(admin UI
`POST /v1/ops/pipeline/schedules/consistency_dedup_refresh_daily_schedule/commands`
`{command: start}`, `Idempotency-Key` 필수). 끄는 것도 같은 경로(`stop`)다.

purge job/schedule은 현재 구현되어 있지 않다. RustFS/offline-upload 원본은 ADR-045
D-14 기준 만료 없이 보존하므로, TTL·삭제 정책과 실제 job이 함께 구현되기 전까지
Dagster schedule 표에 purge 항목을 추가하지 않는다.

## 11. Asset materialization metadata

`FeatureLoadResult.as_metadata()`가 Dagster metadata로 변환:

```python
{
  "features_upserted": MetadataValue.int(150),
  "source_records_upserted": MetadataValue.int(152),
  "source_links_upserted": MetadataValue.int(150),
  "files_uploaded": MetadataValue.int(45),
  "weather_values_upserted": MetadataValue.int(0),
  "price_values_upserted": MetadataValue.int(0),
  "duration_ms": MetadataValue.int(2340),
  "first_feature_id": MetadataValue.text("f_..."),
  "last_feature_id": MetadataValue.text("f_..."),
}
```

본 라이브러리는 dict로 반환한다. kor-travel-map Dagster 패키지가 `MetadataValue.*`로
변환한다. 메인 라이브러리는 Dagster를 import하지 않는다.

## 12. 정합성 게이트 패턴 (T-200, kor-travel-geo ADR-017 미러)

T-205d 이후 `ops.import_jobs`는 `load_batch_id`와 self-FK `parent_job_id`를
갖는다. T-200은 이 컬럼을 사용해 batch root와 기존 실제 source load import job을
연결하고, consistency gate를 통과한 경우에만 `mv_refresh` 단계를 기록한다.

```
[root job: load_batch_id=UUID, parent_job_id=NULL]
  ├── child: offline_upload_load 또는 feature_update_request import job
  ├── child: ... (기존 runner가 실제 실행을 끝낸 import job id)
  └── 모두 완료 후:
      [gate: consistency_check (parent_job_id=root)]
        ↓ severity_max != ERROR
      [mv_refresh (strategy='swap')]
```

- root job은 `ops.import_jobs`에 `load_batch_id=UUID`, `parent_job_id=NULL`로 등록한다.
- Dagster job 이름은 `full_load_batch_consistency_gate`, op 이름은
  `run_full_load_batch_consistency_gate`다.
- `child_job_ids`로 받은 실제 import job은 같은 `load_batch_id`와 root
  `parent_job_id`를 저장한다.
- child job이 모두 `done`이면 `consistency_check` import job을 만들고
  `run_consistency_checks(batch_id=load_batch_id)`를 실행한다.
- `severity_max=ERROR`이면 `mv_refresh`를 만들지 않고 root/gate job을 `failed`로 닫는다.
- `severity_max=OK/WARN`이면 `mv_refresh` job을 만든다. 현재 schema에는 운영 MV가
  없으므로 `materialized_views=[]` 기본 실행은 `skipped:no_materialized_views` payload를
  남긴다. `materialized_views=["schema.view"]`를 주면 `swap`은 현재
  `REFRESH MATERIALIZED VIEW CONCURRENTLY`로 매핑된다.
- `swap`/`concurrently` 전략으로 넘기는 MV는 refresh identity `UNIQUE` 인덱스와 최초
  비-concurrent populate가 끝난 상태여야 한다. T-101로 실제 MV를 도입할 때 migration
  체크리스트에 `CREATE UNIQUE INDEX`와 최초 `REFRESH MATERIALIZED VIEW schema.view`를
  포함한다.
- `plan_only=true`는 DB write 없이 child job 존재 여부만 확인한다.

**도입 시점은 ADR-033** (accepted, T-014에 묶어 전환) — 두 단계로 분할:

- **Phase 1 (Sprint 3~4, T-201a)** — ✅ **구현 완료 (2026-05-29)**: 스키마
  (`alembic 0003`, `ops.feature_consistency_reports`) + F1~F3 critical 케이스
  (orphan source / detail 누락 / CRS drift) — `infra/consistency.py`
  `run_consistency_checks`. Dagster 게이트 **미적용** — 검증만(관측).
- **Phase 1.5 (ADR-045 T-208f)** — ✅ **구현 완료 (2026-06-03)**:
  `consistency_dedup_refresh` Dagster maintenance job. DB에 적재된 feature를
  provider/dataset scope로 다시 읽어 pair/sibling dedup 후보 큐를 갱신한 뒤 현재
  `run_consistency_checks()`가 평가하는 F1~F7 report를 저장한다. 도입 당시 범위는
  F1~F4였고, 여전히 **관측/refresh** 단계이며 `severity_max=ERROR`여도 materialized
  view swap 차단은 하지 않는다.
- **Phase 1.75 (ADR-045 T-200)** — ✅ **구현 완료 (2026-06-04)**:
  root/child import job batch 연결, `consistency_check` gate, ERROR 시 `mv_refresh`
  차단, `mv_refresh` 추적 job을 구현했다. F5~F8 violation gate와 실제 MV 카탈로그는
  아직 별도다.
- **Phase 2 (Sprint 5 운영 진입 직전, T-201b)**: F5~F8 + 실제 운영 MV 카탈로그/refresh
  정책, dry-run report 첨부, admin UI 승인/거절/재시도 UX를 붙인다. dry-run report
  산출 경로는 `ktmctl consistency-report`이며, 기본은 `persist=false`라 DB에
  report row를 쓰지 않는다.

운영 enable 전 report 산출 예:

```bash
kor-travel-map --dsn "$KOR_TRAVEL_MAP_PG_DSN" consistency-report \
  --known-file-objects /path/to/rustfs-objects.jsonl \
  --output docs/reports/t-201b-phase2-dry-run-report-YYYY-MM-DD.md
```

`--persist`를 붙이면 같은 결과를 `ops.feature_consistency_reports`에도 저장한다.
`--fail-on-error`는 CI/운영 preflight에서 `severity_max=ERROR`일 때 exit 1로 실패시킨다.

구현 위치:

- 메인 라이브러리: `src/kortravelmap/infra/batch_dag.py`
- client wrapper: `AsyncKorTravelMapClient.run_batch_dag_consistency_gate(...)`
- Dagster: `packages/kor-travel-map-dagster/src/kortravelmap/dagster/batch_dag.py`

## 13. 운영 알림 (kor-travel-map)

메인 라이브러리는 알림 sink를 결정하지 않는다. kor-travel-map 운영 프로그램이:
- Dagster `RunStatusSensor`로 run failure → Sentry/Slack
- `data_integrity_violations.severity='critical'` 신규 row → 알림
- `import_jobs.status='failed'` 신규 row → 알림
- provider `last_error` 빈도 threshold 초과 → 알림

본 라이브러리는 위 테이블/로그만 충실히 기록.

## 14. 로컬/운영 Dagster 기동

로컬 venv 검증은 Docker fresh/normal 경로가 application `300`, dedicated
`kor_travel_map_dagster` identity와 Dagster storage migration을 먼저 완료한 뒤에만
`npm run admin:stack`을 사용한다. 이 launcher는 두 loopback DB를 읽기 전용으로 검증하고
canonical `docker/dagster.yaml`을 설치한 뒤 webserver/daemon을 함께 관리한다. DB 생성,
Alembic upgrade, Dagster storage migration은 수행하지 않으며 production profile·authority·
permit 입력을 거부한다. bootstrap/application login을 metadata DSN으로 재사용하거나 임의
`DAGSTER_HOME`·수동 명령으로 production을 기동하지 않는다.

production은 일반 `docker compose up` 또는 직접 `dagster-webserver` 실행이 아니다. Docker
Manager가 핀된 pair의 candidate image를 빌드·대조한 뒤(ADR-51: 마이그레이션 전진, receipt·permit
없음) 같은 immutable image로 storage migration one-shot, code-server, webserver, daemon을
기동한다.

메인 라이브러리 단독으로는 Dagster를 띄우지 않는다 (의존성 X). Dagster 실행 코드는
kor-travel-map 독립 프로그램 패키지에 둔다. 디버그 / 적재 검증은 admin API
(`kortravelmap.api`) 또는 직접 Python 스크립트로도 가능하다.

Docker compose는 `dagster-db-init`로 같은 Postgres container 안에
`kor_travel_map_dagster` DB를 보장하고, `docker/dagster.yaml`의 `storage.postgres` 설정으로
run/event/schedule metadata를 영속화한다. `dagster dev`는 로컬 단일 프로세스 편의
명령으로만 사용할 수 있고 운영 compose에서는 사용하지 않는다.

같은 `docker/dagster.yaml`은 run monitoring도 켠다. 컨테이너 재시작으로 worker process만
사라지고 metadata가 `STARTED`/`STARTING`에 남으면 queued-run 동시성 슬롯이 영구 점유되므로,
시작·취소 10분 및 전체 실행 6시간 상한으로 고아 run을 실패 처리해 슬롯을 회수한다.
전역 상한은 과거 정상 MOIS bulk run(약 2시간 48분)을 끊지 않도록 잡았다. 최신성이 중요한
고속도로 돌발 notice와 주유소 유가 job(2026-10-24 ADR-114 결정 7로 퇴역 — 이력)은 Dagster 1.13의 공개
`MAX_RUNTIME_SECONDS_TAG`(`dagster/max_runtime`)를 `7200`으로 선언해 schedule·수동 실행
모두 2시간 상한을 적용한다(2026-10-02 ADR-106 이후 이름). process 재개는 하지 않아 부분 적재를 중복 실행하지 않는다
(`max_resume_run_attempts: 0`). provider 적재는 멱등이고 다음 schedule 또는 명시적 재실행으로
복구한다.

provider 동시성도 같은 파일에서 실제로 강제한다. `concurrency.pools.default_limit: 1`과
`granularity: run`이 schedule·수동 실행을 포함한 instance 전역 동시 실행을 pool마다 1개로 제한한다.
Dagster DB에 운영자가 별도 pool 값을 수동 입력해야만 성립하는 계약이 아니다. 2026-10-02 ADR-106으로
OpiNet 쿼터 pool(`kor_travel_map.opinet_api`)은 사라졌다 — 상류 쿼터는 kor-travel-transport가 진다.
역지오코딩을 하는 적재(주유소·휴게소 place 포함)는 `kor_travel_map.kor_travel_geo` pool을 선언한다.
(2026-10-24 ADR-114 결정 7로 돌발 PG 적재와 함께 그 pool·DB lock은 사라졌다 — 아래 두 단락은 이력이다.) 고속도로 돌발 notice의 `kor_travel_map.highway_incident_snapshot` pool은 10분 schedule보다 실행이 길 때
이전/newer snapshot의 load·reconcile 순서가 역전되는 것을 막는다. 다만 targeted feature update worker는
asset 함수를 직접 호출하므로 pool만으로는 모든 실행 경로를 포괄하지 못한다. 돌발 notice는 dataset 전용
`provider-run:kor-travel-transport:transport_highway_incidents` PostgreSQL session advisory lock을
fetch 시작부터 load/reconcile/sync 성공 기록까지 유지한다. DB lock이 서로 다른 process와
Dagster instance를 포함한 최종 상호 배제 경계이고, pool은 불필요한 시작과 lock 대기를 줄인다.
connection이 끊기면 lock은 PostgreSQL이 회수한다. persisted sync cursor watermark도 이미 반영한
과거/같은 notice snapshot의 load를 거부한다. 이후 다른 provider pool을 추가하면 안전한 기본값
1에서 시작해 근거가 있을 때만 인스턴스 설정을 확장한다.

아래 OpiNet targeted update·당일 coalescing 단락은 2026-10-02 ADR-106 이전 기록이다(코드에서 지웠다 —
transport export에는 쿼터가 없다). OpiNet targeted update는 별도 예외 경계가 있었다. 현재 `low_top_area` fetcher는 요청의
feature/bbox/cache-target scope가 아니라 설정된 전국 회전 window를 읽으므로,
`provider_dataset` 이외 scope는 provider 호출 전에
`skipped(global_provider_not_targetable)`로 끝낸다. 서로 다른 target 요청이 같은 전국 조회를
반복해 quota를 고갈시키는 것을 막고, 실제 갱신은 system schedule 또는 명시적 provider-wide
실행이 담당한다. 이 두 경로도 provider DB lock 안에서 cursor `loaded_at` 기준 dataset별 KST
당일 성공을 합치되(DB commit 시각은 자정 통과 오판 때문에 쓰지 않음),
price는 성공 cursor의 적재값 전체가 실제 당일 관측값일 때만 합친다
(`today_values_count == price_values_upserted > 0`). 이때 `latest_observed_at`도 cursor의
`loaded_at`과 같은 KST 날짜여야 하므로, 전일 값만 또는 날짜가 섞인 성공 run은 다음 정식
schedule을 막지 않는다.

(이력, ADR-114 결정 7 이전) 고속도로 돌발 notice schedule은 고빈도 snapshot에만 opt-in한 tick coalescing도 적용했다.
2026-12-17부터 tick 합치기는 opt-in이 아니라 **모든 Map schedule의 기본값**이다: schedule은 전부
`kortravelmap.dagster.schedule_factory.map_schedule` → 공용 `kortravelcommon.dagster_schedules.schedule_factory`
(`coalescing_schedule`)로 만들고, 같은 job의 run이 `QUEUED`, `STARTING`, `STARTED`, `CANCELING` 중 하나면(수동 run
포함, 소유는 run의 code location origin 또는 `kortravelcommon/project=map` tag) 새 `RunRequest`를 만들지 않는다. skip
사유는 공용 기본 문구이고 막은 run id·상태는 싣지 않는다(공용 공백). 따라서 주기보다 실행이 길어도 scheduled run
backlog가 늘지 않는다. dequeue되지 않는 QUEUED run 하나가 시계를 영원히 막지 않도록, cron 최소 간격 세 배(하한
30분)보다 오래 QUEUED인 run만 남으면 한 번 더 띄운다(공용 `queued_stale_after_seconds`). 예외는 run_config만 바꿔 같은 job을 나눠 쓰는 KNPS dataset schedule
(`SHARED_JOB_FEATURE_LOAD_SCHEDULES`) — job 단위로 합치면 2분 뒤 dataset tick이 앞 run에 합쳐져 그 달 적재가 빠지므로
합치지 않는다. 조회와 run 생성 사이의 경합까지 원자적으로 막는 장치는 아니며, 그 경우에도 DB advisory lock이 실제
동시 실행과 적용 순서 역전을 막는다.

로컬 `npm run admin:stack`은 사전 준비된 loopback `kor_travel_map_dagster` DB의 dedicated
login/owner/권한·membership·application DB 분리를 읽기 전용으로 확인하고,
`docker/dagster.yaml`을 `$DAGSTER_HOME/dagster.yaml`로 설치한 뒤 `dagster-webserver`와
`dagster-daemon`을 별도 프로세스로 띄운다. DB가 없거나 storage가 미적용이면 만들지 않고
실패한다. `$DAGSTER_HOME`에
`schedules/schedules.db*`가 생기면 Postgres instance config를 읽지 못한 회귀로 본다.

feature update worker 실행에는 `kor_travel_map_client`와 `feature_update_runner` resource가
필수다. 실패 알림은 선택 resource `feature_update_failure_notifier`로 연결한다.

## 14.1 cache target outbox와 reconciliation 경계 (ADR-081)

API와 main library repository는 target/link/refresh 결과와 outbox event를 같은 PostgreSQL
transaction에 기록한다. 여기에는 원격 HTTP I/O가 없다. main library는 delivery claim/ACK/NACK,
snapshot/Merkle 계산에 필요한 DB helper와 typed DTO만 제공하며 `dagster`를 import하지 않는다.

PinVi consumer는 Map의 ServiceToken claim API를 pull하므로 Map Dagster가 callback을 push하지 않는다.
Dagster maintenance는 다음 운영 보조만 담당한다.

- 만료 lease reclaim·attempt/dead 상태의 주기 관측과 retention
- fixed snapshot/reconciliation receipt의 checksum 재검증
- backlog/dead/blocked stream metric과 operator-visible 상태 갱신

restore fence, replay, ACK/NACK의 정본은 API/domain transaction이다. Dagster run 상태나
운영 원장(`ops.ops_event`)을 outbox delivery 상태로 추론하지 않는다. schedule은 paired consumer가
backfill/checksum gate를 통과할 때까지 기본 `STOPPED`이고, 중지해도 critical writer와 outbox 보존은
계속된다.

## 15. 본 라이브러리가 노출하는 helper 요약

`AsyncKorTravelMapClient`:
- `.providers.<name>.<entity>_to_bundles(items, fetched_at=...) -> Iterable[FeatureBundle]`
- `.upload_feature_files(sources) -> list[FeatureFile]`
- `.load_feature_bundles(bundles, *, prune_existing=False) -> FeatureLoadResult`
- `.record_sync_success(provider, dataset_key, sync_scope='default', cursor, ...) -> SyncState` (cursor 전진; `upsert_sync_state`는 후속 PR 미구현)
- `.get_sync_state(provider, dataset_key, sync_scope='default') -> SyncState | None`
- `.claim_next_import_job() -> ImportJob | None`
- `.update_import_job(job_id, *, state, progress, current_stage, error_message) -> None`
- `.run_batch_dag_consistency_gate(child_job_ids, ..., plan_only=False) -> BatchDagRunResult`
- `.healthz() -> HealthCheck`

`kortravelmap.infra.jobs_repo`의 쓰기 경계:

- `enqueue_unpaired_import_job` / `start_unpaired_import_job` — 단일 pair가 없는 orchestration
- `enqueue_provider_dataset_import_job` / `start_provider_dataset_import_job` — required typed
  `ProviderDatasetOperationKey`를 가진 실행

dataclasses:
- `FeatureBundle`, `FeatureLoadResult` (with `.as_metadata()`)
- `SyncState` (infra dataclass, dto 아님), `ImportJob`
- `EtlJobSpec` (옵션, asset 정의 참고용)

## 16. 비책임 (다시 확인)

본 라이브러리는:
- `dagster` package를 import하지 않는다
- `@asset` / `@op` / `@job` / `@schedule` 데코레이터 사용 안 함
- Dagster repository / Definitions 정의 안 함
- ScheduleDefinition, SensorDefinition 정의 안 함
- Dagster `Config`, `RunConfig` 정의 안 함

위는 모두 kor-travel-map Dagster 패키지 책임이다.

본 라이브러리는 **순수 함수와 DTO + DB 적재 helper**만 제공 → Dagster 없이도
import해서 사용 가능 → 단위 테스트가 Dagster 의존 없이 빠르게 동작.
