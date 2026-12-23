# feature-db-initialization.md — feature DB 부트스트랩

본 문서는 kor-travel-map 독립 프로그램(ADR-045)이 PostgreSQL + PostGIS 위의 feature
DB를 부트스트랩하고 내부 라이브러리 client를 초기화하는 절차다. PinVi 공유 DB를
사용하지 않는다.

## 1. 부트스트랩 순서

```
1. PostgreSQL 18 + PostGIS 3.6(ADR-118)과 dedicated DB (`kor_travel_map`)를 준비한다.
2. ignored deployment env/vault에서 bootstrap superuser와 application service
   (`ktm_feature_service`)의 서로 다른 credential을 주입한다. ADR-100 이후 application
   LOGIN은 **하나**다 — migrator/API/Dagster 세 이름은 없다.
3. virgin DB에만 `docker compose -f docker-compose.yml -f docker-compose.host.yml
   --profile fresh-init run --rm db-application-schema-fresh`을 명시 confirmation과 함께
   한 번 실행한다. 이 one-shot은 role/schema/extension bootstrap이 끝난 DB에
   `alembic upgrade head`와 런타임 권한 재조정을 차례로 돌린다.
4. migration은 LOGIN `ktm_feature_service` connection에서
   `SET ROLE ktm_feature_schema_owner`로 돈다
   (`KOR_TRAVEL_MAP_ALEMBIC_USE_SCHEMA_OWNER_ROLE=true`).
5. baseline revision `400`은 head 덤프를 통째로 적용한다. 전제(role bootstrap 완료,
   `public`에 예상 밖의 객체 없음)를 확인하고, 스키마·seed·권한 정규화를 한
   transaction에서 끝낸다. PostgreSQL default privilege는 사용하지 않는다.
6. API/Dagster는 같은 runtime DSN으로 연결하고 실제 catalog preflight를 통과한다.
   그 preflight가 `public.alembic_version`을 직접 읽어 **이미지가 아는 head와 DB의
   head가 같은지** 확인한다 — 다르면 기동하지 않는다. Dagster metadata DSN은 별도
   root-owned identity permit의 system ID/name/OID/owner/login과 대조하며,
   application DB identity·application schema를 가리키면 migration이나 runtime 기동
   전에 중단한다.
7. (선택) 객체 저장소 client + provider client를 주입하고 `AsyncKorTravelMapClient`를 만든다.
```

## 2. DB 생성

bootstrap owner password와 모든 DSN은 repository 또는 이 문서에 기록하지 않는다.
`docker/postgres-role-bootstrap.sh`가 dedicated DB superuser connection에만 연결하고
`KOR_TRAVEL_MAP_DB_ROLE_BOOTSTRAP_CONFIRM_DATABASE`의 exact-name 확인 뒤 역할을 provision한다.
외부/shared DB에는 이 script를 compose로 자동 실행하지 않는다.

운영 환경에서도 DB는 kor-travel-map이 소유한다. PinVi는 OpenAPI로만 접근하며
PostgreSQL에 직접 연결하지 않는다 (ADR-045).

## 3. Schema 부트스트랩

role·ownership·membership 정본은 `docker/postgres-role-bootstrap.sh`다. 핵심은
`ktm_feature_schema_owner`가 DB/application schema object를 소유하고,
유일한 LOGIN인 `ktm_feature_service`만 해당 NOLOGIN group으로 `SET ROLE`할 수
있다는 점이다(ADR-100). 그 membership은 `INHERIT FALSE, SET TRUE`이므로 평소에는
schema owner 권한을 **수동적으로 갖지 않고**, migration 동안만 명시적으로 켠다.
`ktm_feature_runtime` membership은 반대로 `INHERIT TRUE, SET FALSE`라 런타임 권한은
그냥 상속된다. 런타임 preflight가 이 두 축을 각각 확인한다. 0095 이후 runtime이 `EXECUTE`할 수 있는
feature procedure는 `create_feature_with_initial_state`, `transition_feature_state`,
`materialize_user_feature_change_provenance`, `materialize_provider_feature_version`,
`author_lifecycle_override`, `revoke_lifecycle_override` 여섯 개뿐이고, base Feature
axis/audit direct DML은 허용하지 않는다. provider version `0`은 마지막으로 반영된
provider baseline만 가리킨다. user whole-row fence가 provider core/subtype 변경을 막은
refresh는 raw source observation만 최신화하고 user effective row를 provider snapshot으로
재기록하지 않는다. 이 임시 snapshot bridge는 T-VN-36 effective lineage가 대체한다.
bootstrap은 `REASSIGN OWNED`를 쓰지 않는다. 초기 dedicated superuser가 PostgreSQL
system object도 소유할 수 있으므로, map DB·`feature`/`provider_sync`/`ops`/`x_extension`
object만 명시적으로 transfer한다. 이어지는 ACL 재조정은 `feature.features`,
`feature.feature_state_transitions`, `feature.feature_versions`, `ops.feature_overrides`를
direct runtime mutation policy에서 제외하고, 새 feature relation은 명시 inventory 추가 전
deployment를 fail-closed 한다. lifecycle override author/revoke는 typed SECURITY DEFINER
procedure만 사용하며 runtime의 raw override `UPDATE`/`DELETE`는 허용하지 않는다.

## 4. Alembic 마이그레이션

```bash
# fresh DB: bootstrap이 끝난 뒤 한 번.
alembic upgrade head
python -m kortravelmap.infra.runtime_privileges

# 현재 revision 확인
alembic current

# downgrade/stamp-back/DB restore는 지원하지 않는다. revision의 `downgrade()`는
# 거부하고, `alembic/env.py`가 그보다 먼저 `alembic downgrade`를 거절한다. 실패는
# 새 forward revision으로만 처리한다.
# 예외는 하나다. 자기 표만 지우는 484는 이전 이미지로 되돌릴 때 내릴 수 있다
# (`alembic downgrade 483_cluster_notice_points`, docs/runbooks/provider-credentials.md).
```

`alembic/env.py`는 async DSN 정규화, migration connection 수명의
`SET ROLE ktm_feature_schema_owner`(flag가 true일 때), 그리고
`search_path = public, x_extension`를 강제한다. active `300` graph의 revision 정본은
**정확히 하나의 `public.alembic_version`** 이며, `ops.alembic_version` 같은 별도
version table은 생성하거나 수용하지 않는다. `400_schema_baseline.py`의 catalog 전제
검사가 그 physical contract를 확인한다.

퇴역 lineage(`0200`~`0236`)는 읽기 전용 archive다. 그것을 가리키는 DB는 이 이미지가
해석하지 못하며, in-place stamp/upgrade 경로도 없다 — 새로 만든다.

## 5. KorTravelMapSettings 로드

```python
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

class KorTravelMapSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="KOR_TRAVEL_MAP_", env_file=".env")

    pg_dsn: SecretStr | None = None
    pg_dsn_sync: SecretStr | None = None
    pg_pool_size: int = 10
    pg_max_overflow: int = 10
    pg_pool_pre_ping: bool = True

    object_store_endpoint_url: str = "http://127.0.0.1:12101"
    object_store_bucket: str = "kor-travel-map"
    object_store_region: str = "us-east-1"
    object_store_access_key_id: SecretStr | None = None
    object_store_secret_access_key: SecretStr | None = None
    object_store_public_base_url: str | None = "http://127.0.0.1:12101/kor-travel-map"

    kor_travel_geo_pg_dsn: SecretStr | None = None

    log_level: str = "INFO"
    log_format: Literal["json", "console"] = "json"
```

환경변수 우선순위: 프로세스 환경 → `.env` 파일 → default다. `pg_dsn`에는 default가
없으며 deployment API/Dagster는 전용 runtime DSN을 반드시 주입한다. `.env`는 권한 600.

## 6. AsyncEngine 생성

```python
from sqlalchemy.ext.asyncio import create_async_engine, AsyncEngine

def create_feature_engine(settings: KorTravelMapSettings) -> AsyncEngine:
    return create_async_engine(
        settings.pg_dsn.get_secret_value(),
        pool_size=settings.pg_pool_size,
        max_overflow=settings.pg_max_overflow,
        pool_pre_ping=settings.pg_pool_pre_ping,
        connect_args={
            "server_settings": {
                "search_path": "public,x_extension",
                "application_name": "kor-travel-map",
            }
        },
    )
```

`search_path`는 DB 레벨 `ALTER DATABASE`로 박혀 있지만 connection 레벨에서도
강제 (서로 다른 운영 환경 호환).

## 7. 객체 저장소 (S3 호환) client

```python
import boto3
from botocore.config import Config as BotoConfig

def create_file_store(settings: KorTravelMapSettings):
    if not settings.object_store_access_key_id:
        return None  # 옵션 — 이미지/문서 사용 안 하면 None 가능
    s3 = boto3.client(
        "s3",
        endpoint_url=settings.object_store_endpoint_url,
        aws_access_key_id=settings.object_store_access_key_id.get_secret_value(),
        aws_secret_access_key=settings.object_store_secret_access_key.get_secret_value(),
        region_name=settings.object_store_region,
        config=BotoConfig(signature_version="s3v4"),
    )
    return RustfsFileStore(s3, bucket=settings.object_store_bucket,
                           public_base_url=settings.object_store_public_base_url)
```

RustFS / MinIO / Ceph / AWS S3 / Cloudflare R2 모두 동일 API (ADR-015).

## 8. Geocoder 주입

`kor-travel-geo`의 `AsyncAddressClient`를 본 라이브러리에 주입한다.

```python
from kraddr.geo import AsyncAddressClient

async def create_kor_travel_geo_client(settings: KorTravelMapSettings):
    if not settings.kor_travel_geo_pg_dsn:
        return None  # geocoding 미사용 — Address.legal_dong_code는 null로
    return AsyncAddressClient(pg_dsn=settings.kor_travel_geo_pg_dsn.get_secret_value())
```

geocoder 없이도 라이브러리는 동작한다. 주소 보강만 안 됨.

## 9. Provider client 주입 (선택)

provider 라이브러리는 호출 시점에 주입하거나 client 생성 시 dict로:

```python
from python_visitkorea_api import AsyncVisitKoreaClient
from python_kma_api import AsyncKmaClient

providers = {
    "visitkorea": AsyncVisitKoreaClient(service_key=...),
    "kma": AsyncKmaClient(api_key=...),
    # 필요한 것만
}
```

provider 라이브러리는 자기 환경변수(`KMA_API_KEY` 등)를 직접 읽는다 (본 라이브러리
설정 영역 X).

## 10. AsyncKorTravelMapClient 생성

```python
from kortravelmap import AsyncKorTravelMapClient

settings = KorTravelMapSettings()
engine = create_feature_engine(settings)
file_store = create_file_store(settings)
kor_travel_geo_client = await create_kor_travel_geo_client(settings)

async with AsyncKorTravelMapClient(
    engine=engine,
    file_store=file_store,
    kor_travel_geo_client=kor_travel_geo_client,
    providers=providers,
    settings=settings,
) as client:
    # 조회 / 적재 / 운영
    feature = await client.get_feature("f_1111010100_p_abc123")
```

`async with`가 끝나면 client는 자동 cleanup (engine은 호출자가 별도 dispose).

## 11. 통합 부트스트랩 함수 (선택)

라이브러리는 부트스트랩 편의 함수를 제공할 수 있다 (확정 결정 보류):

```python
async def bootstrap_from_env() -> AsyncKorTravelMapClient:
    """환경변수만으로 client 부트스트랩.
    
    디버그 / CLI / 단순 스크립트 용. 운영 API/Dagster는 명시적 의존성 주입.
    """
    settings = KorTravelMapSettings()
    engine = create_feature_engine(settings)
    file_store = create_file_store(settings)
    kor_travel_geo_client = await create_kor_travel_geo_client(settings)
    return AsyncKorTravelMapClient(
        engine=engine,
        file_store=file_store,
        kor_travel_geo_client=kor_travel_geo_client,
        providers={},  # provider는 호출 시점에 주입
        settings=settings,
    )
```

## 12. 헬스체크

`client.healthz()`는 다음을 ping:

```python
async def healthz(self) -> HealthCheck:
    return HealthCheck(
        engine_ok=await self._ping_engine(),
        object_store_ok=await self._ping_object_store() if self._file_store else None,
        schemas_present=await self._check_schemas(),
        alembic_head=await self._check_alembic_at_head(),
    )
```

- engine ping: `SELECT 1`
- object store ping: bucket HEAD
- schema 존재: `pg_namespace` 조회
- Alembic head: **정확히 하나의** `public.alembic_version` row가 이미지가 아는
  head와 같고, 런타임 preflight가 그것을 직접 읽어 확인

디버그 API `/health`가 이를 노출 (별도 패키지, ADR-020).

## 13. 통합 테스트 부트스트랩

통합 테스트도 운영과 같은 경로를 쓴다. testcontainers의 disposable DB에서
`tests/integration/_application_300_bootstrap.py`가 final role/extension inventory를
준비하고, `ktm_feature_service`로 `alembic upgrade head`를 돌린다. 테스트 helper는
production operator interface가 아니며, 직접 schema 생성이나 수동 version table을 새
fixture 예제로 추가하지 않는다.

## 14. 멀티-DB / 멀티-환경

- **dev**: `kor_travel_map` (로컬 PostgreSQL)
- **integration test**: testcontainers (자동)
- **운영**: kor-travel-map 독립 DB (`kor_travel_map`) + Dagster metadata DB
  (`kor_travel_map_dagster`)

같은 라이브러리가 세 환경 모두 지원한다. ADR-100 이후 DSN 이름은
`KOR_TRAVEL_MAP_PG_DSN` 하나이고, Alembic과 그 직후 ACL 재조정도 같은 DSN을 쓴다 —
다른 것은 그 세션이 `SET ROLE ktm_feature_schema_owner`를 켜는지 여부뿐이다.
bootstrap owner credential은 별개이며 compose가 합성하지 않는다.

## 15. 초기화 실패 케이스

| 케이스 | 검출 위치 | 조치 |
|--------|----------|------|
| runtime DSN 미설정 | Compose/API/Dagster startup | required interpolation 또는 privilege preflight가 기동 차단 |
| DB 접근 거부 | `engine.connect()` | `OperationalError` → caller 처리 |
| schema 부재 | `client.healthz()` | warning + 사용자에게 부트스트랩 안내 |
| DB head가 이미지 head와 다름 | 런타임 privilege preflight | Map runtime을 기동하지 않는다; 맞는 이미지로 바꾸거나 DB를 올린다 |
| 확장 미설치 | 첫 SQL 실행 시 (`function st_makepoint does not exist`) | error |
| object store 접근 실패 | `client.upload_feature_files()` | `FileStoreError` |

graceful degradation:
- file_store=None: 이미지 업로드 비활성 (`NotImplementedError`)
- kor_travel_geo_client=None: 주소 보강 비활성 (legal_dong_code null 허용)
- providers={}: collect만 외부 호출 안 됨 (변환은 호출자가 직접)

## 16. 운영 체크리스트

- [ ] PostgreSQL 18 + PostGIS 3.6 컨테이너 healthy
- [ ] schema 4종 존재
- [ ] 확장 4종 존재
- [ ] `search_path` 올바름 (`SHOW search_path` → `public, x_extension`)
- [ ] `public.alembic_version`이 한 행이고 그 값이 이미지의 alembic head와 일치
- [ ] 객체 저장소 bucket healthy (RustFS healthcheck)
- [ ] `KOR_TRAVEL_MAP_*` 환경변수 모두 설정
- [ ] provider API 키 (kor-travel-map API/Dagster 환경)
- [ ] `client.healthz()` 모든 항목 true
- [ ] (재생성·이전 뒤) 활성 공개 키를 센다 — `SELECT count(*) FROM ops.public_api_keys WHERE state = 'active'`. DB를 새로 만들면 키는 따라오지 않는다. 0이면 외부 소비자가 있는지 보고, 있으면 admin proxy로 다시 발급해 Manager root `.env`에 넣는다(없으면 0이 의도된 상태 — [integration-map](../integration-map.md) §3)
