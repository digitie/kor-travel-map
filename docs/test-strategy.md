# test-strategy.md — 촘촘하고 다양하고 꼼꼼한 테스트 전략

본 문서는 `kor-travel-map` v2의 테스트 정책이다. 사용자 요청은
"테스트케이스는 최대한 촘촘하고 다양하고 꼼꼼하게". 이를 4단계 테스트 + 명시적
커버리지 목표 + EXPLAIN 검증 + property-based testing + fixture replay로
구현한다.

## 1. 4단계 테스트 구조 (구 ADR-014)

```
tests/
  unit/           — DB 없음. Fake repo (in-memory Protocol 구현).
                    pytest + pytest-asyncio + hypothesis.
                    실행 시간: < 5초/전체.
  integration/    — testcontainers PostGIS (postgis/postgis:18-3.6,
                    n150 공용 instance digest 고정, ADR-118).
                    DDL fixture 세션 단위 적용. raw SQL + 인덱스 EXPLAIN 검증.
                    실행 시간: < 5분/전체.
  e2e/            — 디버그 API + integration DB.
                    httpx.AsyncClient로 FastAPI app 호출.
                    실행 시간: < 5분/전체.
  fixtures/       — replay fixture (provider API 호출 녹화/재생).
                    VCR.py + 직접 저장한 JSON.
                    실행 시간: < 2분/전체.
  fakes/          — Fake 구현체 (단위 테스트가 사용)
  factories/      — pydantic Factory Boy / hypothesis strategy
  conftest.py     — 공통 fixture
```

각 단계는 pytest marker로 분리:

```python
@pytest.mark.unit
async def test_make_feature_id_is_deterministic(): ...

@pytest.mark.integration
async def test_features_repo_upsert_then_get(pg_session): ...

@pytest.mark.e2e
async def test_debug_api_features_in_bounds(client): ...

@pytest.mark.fixture_replay
def test_visitkorea_festival_fixture_replay(fixture_path): ...
```

## 2. 커버리지 목표

| 계층 | 목표 | 강제 |
|------|------|------|
| `core/` | 90%+ branch coverage | CI 강제 |
| `infra/` | 80%+ statement coverage | CI 강제 |
| `providers/` | 70%+ statement (변환 함수당 ≥3 케이스) | CI 강제 |
| `client/` | 80%+ statement | CI 강제 |
| `api/` | 70%+ statement | CI 강제 |
| `dagster/` | 80%+ statement | CI 강제 |
| `dto/` | 100% (Pydantic validator branch) | CI 강제 |
| **전체** | **80%+ branch** | CI 강제 |

`pyproject.toml`의 `[tool.coverage.run]`에 source = `src/kortravelmap`, `branch =
true`. 단계적 상향 schedule은 아래 표 (구 ADR-032, T-014 코드 작성 단계 진입 시
전환):

CI의 메인 라이브러리 전체 coverage 판정은 unit coverage 원시 데이터와 같은 commit의
PostGIS integration coverage를 합산한 뒤 한 번 수행한다. unit job의
부분 측정치만으로 `fail_under`를 판정하지 않는다. DB
transaction/repository 코드는 실제 PostgreSQL 경로를 검증하는 integration suite의 실행
증거가 전체 80% gate에 포함되어야 한다. 별도 배포 패키지인 API와 Dagster는 unit job에서
coverage 파일을 분리해 각각 70%, 80%를 독립 강제한다.

| Sprint | 전체 (branch) | `core/` | `providers/` | `infra/client/api/` |
|--------|---------------|---------|--------------|---------------------|
| Sprint 1 (scaffolding) | 50% | 60% | 50% | 50% |
| Sprint 2 (core + 첫 provider 4건) | 65% | 75% | 55% | 60% |
| Sprint 3 (provider 절반 + infra) | 75% | 85% | 65% | 70% |
| Sprint 4 (integrity + edge cases) | **80%** | **90%** | **70%** | **80%** |
| Sprint 5 (operational entry) | 유지 + 회귀 방지 | 유지 | 유지 | 유지 |

`dto/`는 Sprint 2부터 항상 100% branch 강제 (Pydantic validator는 line 수
적고 critical).

## 3. 단위 테스트 (`tests/unit/`)

### 3.1 대상

- `core/` 전 함수
- `dto/` Pydantic 모델 (validator branch 전체)
- `providers/<name>` 순수 변환 함수 (정상/엣지/실패 ≥ 3개씩)

### 3.2 Fake repo 패턴

```python
# core/protocols.py
class FeatureRepo(Protocol):
    async def upsert_feature(self, feature: Feature) -> Feature: ...
    async def get_feature(self, feature_id: str) -> Feature | None: ...
    async def features_in_bounds(self, *, bbox: BBox, kinds: list[FeatureKind], limit: int = 1000) -> list[Feature]: ...
    # ... ~10 메서드
```

```python
# tests/fakes/in_memory_feature_repo.py (단위 테스트만 사용)
class InMemoryFeatureRepo:
    def __init__(self) -> None:
        self._store: dict[str, Feature] = {}

    async def upsert_feature(self, feature: Feature) -> Feature:
        self._store[feature.feature_id] = feature
        return feature

    async def get_feature(self, feature_id: str) -> Feature | None:
        return self._store.get(feature_id)
    # ...
```

```python
@pytest.mark.unit
async def test_load_pipeline_calls_repos_in_order():
    repo = InMemoryFeatureRepo()
    source = InMemorySourceRepo()
    link = InMemoryLinkRepo()
    file_store = InMemoryFileStore()
    pipeline = LoadPipeline(repo, source, link, file_store)
    bundle = FeatureBundleFactory.build()
    await pipeline.load(bundle)
    assert repo.get_feature(bundle.feature.feature_id) is not None
    assert source.exists(bundle.source_record.source_record_key)
    # ...
```

### 3.3 property-based (hypothesis)

```python
from hypothesis import given, strategies as st

@pytest.mark.unit
@given(
    bjd_code=st.from_regex(r"^\d{10}$", fullmatch=True),
    kind=st.sampled_from(list(FeatureKind)),
    category=st.text(min_size=1, max_size=20),
    source_type=st.text(min_size=1, max_size=30),
    source_natural_key=st.text(min_size=1, max_size=50),
)
def test_make_feature_id_is_deterministic(bjd_code, kind, category, source_type, source_natural_key):
    a = make_feature_id(bjd_code=bjd_code, kind=kind, category=category,
                        source_type=source_type, source_natural_key=source_natural_key)
    b = make_feature_id(bjd_code=bjd_code, kind=kind, category=category,
                        source_type=source_type, source_natural_key=source_natural_key)
    assert a == b
    assert a.startswith(f"f_{bjd_code}_{kind.value[0]}_")
    assert len(a.split("_")[-1]) == 16
```

```python
@given(coord=st.builds(
    Coordinate,
    lat=st.floats(min_value=33.0, max_value=39.5),
    lon=st.floats(min_value=124.0, max_value=132.0),
))
def test_korean_coord_validates_bounds(coord):
    assert Feature(feature_id="f_x", kind="place", name="x", category="x",
                   marker_icon="i", marker_color="P-01", coord=coord)
```

## 4. 통합 테스트 (`tests/integration/`)

### 4.0 정합성 케이스 매트릭스 (ADR-033)

`ops.feature_consistency_reports` F1~F9. Phase 1(F1~F3)은 통합
`tests/integration/test_consistency_reports.py` + 집계 단위
`tests/unit/test_infra_consistency.py`. Phase 2(F4~F8 + Dagster 게이트)는 Sprint 5.

| 케이스 | 정의 | severity | Phase |
|--------|------|----------|-------|
| F1 | orphan source entity — 활성 dataset인데 `source_links`·가격 값 계보·보강 검토 큐 어디에도 없음(2026-11-30 개정) | ERROR | 1 ✅ |
| F2 | detail-bearing kind인데 `detail` JSONB 비어있음 (ADR-018) | ERROR | 1 ✅ |
| F3 | `coord_5179` ≠ `ST_Transform(coord,5179)` (ADR-012) | ERROR | 1 ✅ |
| F4 | `dedup_review_queue` 미해소 초과 — 두 Feature 모두 dedup 대상인 쌍(2026-11-30) | WARN | 2 ✅ |
| F5 | provider `last_success` SLA 초과 | WARN | 2 ✅ |
| F6 | `opening_hours` 모순 (ADR-019) | ERROR | 2 ✅ |
| F7 | cross-provider dedup baseline score regression — 두 Feature 모두 dedup 대상, baseline = 마지막 채점(2026-11-30) | WARN | 2 ✅ |
| F8 | `file_object` orphan (RustFS↔DB) | WARN | 2 ✅ |

집계(`build_report`): `severity_max` = 위반 케이스 최고 severity, 없으면 `OK`.
Phase 1은 **관측만**(Dagster swap 차단 없음).


### 4.1 testcontainers PostGIS

```python
# conftest.py
@pytest.fixture(scope="session")
async def pg_container():
    with PostgresContainer(
        "postgis/postgis@sha256:4a43e3c3e5d55b9208240fc71db543b79c638766280c625a425bd0a2390989c4"
    ) as c:
        c.start()
        yield c

@pytest.fixture(scope="session")
async def pg_engine(pg_container):
    admin_dsn = pg_container.get_connection_url().replace("psycopg2", "asyncpg")
    config = Config("alembic.ini")
    await upgrade_head_with_application_300_bootstrap(config, admin_dsn)
    engine = create_async_engine(admin_dsn)
    yield engine
    await engine.dispose()

@pytest.fixture
async def pg_session(pg_engine):
    async with AsyncSession(pg_engine) as session:
        async with session.begin():     # 테스트 자동 rollback
            yield session
            await session.rollback()
```

### 4.2 EXPLAIN 검증 (필수)

모든 raw SQL `_SQL` 상수마다 EXPLAIN 검증 테스트 1개 이상.

```python
@pytest.mark.integration
async def test_features_nearby_sql_uses_coord_5179_gist(pg_session, seeded_features):
    result = await pg_session.execute(
        text("EXPLAIN (FORMAT JSON, ANALYZE) " + FEATURES_NEARBY_SQL),
        {"lon": 127.0, "lat": 37.5, "radius_m": 1000, "kinds": ["place"], "limit": 50},
    )
    plan = result.scalar_one()[0]["Plan"]
    nodes = _collect_all_nodes(plan)
    assert any("idx_features_coord_5179_gist" in n.get("Index Name", "") for n in nodes), \
        f"expected coord_5179 GIST scan, plan: {plan}"
    assert not any(n.get("Node Type") == "Seq Scan" and n.get("Relation Name") == "features" for n in nodes), \
        f"seq scan on features: {plan}"
```

#### 4.2.1 Tier-2 release 측정 정확성

`scripts/perf_tier2_release_harness.py`는 CI benchmark가 아니라 release/cutover 증거 생성기다.
그러므로 빈 결과나 plan tree 모양에 따라 변하는 누적값을 성공 증거로 남기지
않는다.

- seed/skip-seed 양쪽에서 과거 `perf:f:000001..000200` ID가 없어도 public
  projection의 실제 non-notice ID 200개를 결정적으로 선택하는지 통합 테스트한다.
  seed의 매 29번째 inactive 규칙과 selector 기대값을 동일하게 계산하고 active notice가
  정렬상 먼저 와도 batch 후보에서는 제외되는지 검증한다.
- 199건 이하 public batch 후보, 빈 대표 viewport, EXPLAIN 최상위 Plan 행과 응답
  `returned_rows` 불일치는 모두 fail-closed 대상이다. terminal `LIMIT` 전 별도 count인
  `matched_rows`가 `returned_rows`보다 큰 fixture로 실제 truncation도 단언한다.
- `Shared Read Blocks`는 최상위 Plan의 누적값을 query 전체 정본으로 삼는다.
  root/child 단일 tree와 `Gather -> Append -> parallel child` fixture로 중복 합산이
  없음을 단위 테스트한다.
- 실행시간 p50·p95와 shared read blocks p95는 표본을 오름차순 정렬한 뒤
  nearest-rank `ceil(p × n) - 1`의 0-based index를 사용하고 보간하지 않는다. p95는
  `n=1/20/30/100` fixture로 선택 index와 값을 함께 고정한다.

### 4.3 인덱스 빠짐 회귀 차단

```python
@pytest.mark.integration
async def test_all_required_indexes_exist(pg_engine):
    required = {
        "idx_features_coord_gist", "idx_features_coord_5179_gist",
        "idx_features_kind_category", "idx_features_name_trgm",
        "idx_price_values_observed_at_brin",  # weather 인덱스는 ADR-105 402로 DROP
        # ... 전체 목록
    }
    async with pg_engine.connect() as conn:
        result = await conn.execute(text("""
            SELECT indexname FROM pg_indexes
            WHERE schemaname IN ('feature', 'provider_sync', 'ops')
        """))
        existing = {row[0] for row in result}
    missing = required - existing
    assert not missing, f"missing indexes: {missing}"
```

### 4.4 ON CONFLICT 동작

```python
@pytest.mark.integration
async def test_upsert_feature_is_idempotent(pg_session, feature_factory):
    feature = feature_factory.build()
    await features_repo.upsert(pg_session, feature)
    await features_repo.upsert(pg_session, feature)
    rows = await pg_session.execute(
        text("SELECT count(*) FROM feature.features WHERE feature_id=:fid"),
        {"fid": feature.feature_id},
    )
    assert rows.scalar() == 1
```

### 4.5 transaction 격리

```python
@pytest.mark.integration
async def test_transaction_rolls_back_on_exception(pg_session):
    with pytest.raises(RuntimeError):
        async with pg_session.begin_nested():
            await features_repo.upsert(pg_session, feature_factory.build())
            raise RuntimeError("rollback")
    # SAVEPOINT가 롤백되어야 함
    count = await pg_session.scalar(text("SELECT count(*) FROM feature.features"))
    assert count == 0
```

### 4.6 동시성 (advisory lock)

```python
@pytest.mark.integration
async def test_import_job_advisory_lock_blocks_concurrent(pg_engine):
    async with pg_engine.connect() as conn1, pg_engine.connect() as conn2:
        got1 = await conn1.scalar(text("SELECT pg_try_advisory_lock(:slot)"), {"slot": 42})
        got2 = await conn2.scalar(text("SELECT pg_try_advisory_lock(:slot)"), {"slot": 42})
        assert got1 is True and got2 is False
        await conn1.execute(text("SELECT pg_advisory_unlock(:slot)"), {"slot": 42})
```

### 4.7 bulk COPY 경로

```python
@pytest.mark.integration
async def test_bulk_price_values_copy_handles_100k_rows(pg_engine, generate_price_rows):
    rows = list(generate_price_rows(100_000))  # 100k rows
    await bulk_copy_price_values(pg_engine, rows)
    count = await _scalar(pg_engine, "SELECT count(*) FROM feature.feature_price_values")
    assert count == 100_000
```

## 5. e2e 테스트 (`packages/kor-travel-map-api/tests/`)

e2e/라우터 테스트는 **별도 패키지** `kor-travel-map-api`의 FastAPI app을 띄워
검증한다 (ADR-020). 메인 패키지 `tests/` 트리에는 e2e 디렉토리가 없고, 디버그 UI
테스트는 `packages/kor-travel-map-api/tests/`에 둔다 (`test_routers.py` /
`test_features_router.py` / `test_etl_routers.py` 등 — `TestClient` 기반, 대부분
DB 없이 의존성 override). 실행 환경은 메인 + 디버그 UI 둘 다 설치된 venv
(`uv pip install -e . -e packages/kor-travel-map-admin`). 실 DB round-trip은 메인
패키지 `tests/integration/`(testcontainers PostGIS)이 담당한다.

### 5.1 디버그 FastAPI app 테스트

```python
@pytest.fixture
async def debug_client(pg_engine, file_store):
    # ↓ 메인 라이브러리 X, 별도 패키지 import
    from kortravelmap.api.app import build_app
    app = build_app(engine=pg_engine, file_store=file_store)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as c:
        yield c

@pytest.mark.e2e
async def test_get_features_in_bounds(debug_client, seeded_features):
    r = await debug_client.get("/features/in-bounds",
                               params={"min_lon": 126.0, "min_lat": 37.0,
                                       "max_lon": 128.0, "max_lat": 38.0,
                                       "kinds": ["place"]})
    assert r.status_code == 200
    body = r.json()
    assert "features" in body
    assert len(body["features"]) > 0
```

#### 5.1.1 feature search total·cursor 무결성

T-VN-15는 repository spy와 실제 PostgreSQL 통합 테스트를 함께 둔다. 첫 페이지와 continuation에서
`include_total=false`이면 실행 statement에 COUNT SQL이 0개이고 page-size+1 data SELECT가
1개인지, `true`이면 동일 filter COUNT가 정확히 1개인지 검증한다. `q` 검색은 두 모드 모두
transaction-local pg_trgm threshold 설정 statement가 별도로 실행될 수 있다. 두 모드 모두
items와 next keyset은 같고
`meta.page.total`만 `null`/정수로 달라야 한다.

cursor 회귀는 q trim, filter 중복·순서, bbox float, q 유무 sort, page_size, include_total을 포함한
canonical contract를 고정한다. 같은 의미의 filter 순서 변경은 continuation을 허용하고, q/bbox/
kind/category/page_size/include_total 중 하나라도 의미가 바뀌면 DB 호출 0회와 RFC7807 422
`CURSOR_QUERY_MISMATCH`를 단언한다. payload 또는 signature 한 byte 변조,
truncated/non-base64/oversized token, 유효 서명의 unknown version, 잘못된 kind, NaN/무한대 score는
각각 typed 422(`FEATURE_SEARCH_CURSOR_TAMPERED`/
`FEATURE_SEARCH_CURSOR_INVALID`/`FEATURE_SEARCH_CURSOR_VERSION_UNSUPPORTED`)로 fail-closed해야 한다.
OpenAPI admin/user와 생성 TypeScript type은 네 cursor error code와 `include_total` 기본 false를
같이 고정한다. production settings/entrypoint/Compose matrix는 feature surface가 켜진 상태의 secret
누락·짧음·다른 신뢰 경계 secret 재사용을 기동 전에 거부하고 local-dev 난수 fallback만 허용한다.

#### 5.1.2 public route policy·OpenAPI·user surface 양방향 정합

T-VN-57은 조립된 FastAPI route의 path/method와 `ROUTE_POLICIES`를 단일 입력으로 사용한다.
full OpenAPI의 모든 `PUBLIC_KEYED` operation은 정확히 `PublicApiKey OR LegacyPublicApiKey OR PublicBrowserKey OR ServiceToken`,
`PUBLIC_UNAUTHENTICATED`는 무인증, `SERVICE`는 service scheme이어야 한다. 정책에 없는 operation의
과포함과 정책 operation의 누락을 모두 실패시켜 한 방향 subset 검사로는 통과할 수 없게 한다.

user OpenAPI도 공개 가능한 정책 집합에서 직접 파생하고 full spec과 path/method/security를
양방향 비교한다. operator/debug/metrics가 user spec에 들어오거나 public-keyed route가 빠지거나
같은 path의 method가 달라지면 실패한다. `openapi-typescript`는 security metadata를 생성 타입에
표현하지 않으므로 Python OpenAPI 회귀가 인증 의미를 소유하고, admin/user `gen:types:check`는
query/header/DTO shape drift를 별도로 고정한다.

앱 조립 회귀는 `assert_route_policy_wiring()`을 직접 호출하는 unit gate에만 의존하지 않는다.
PUBLIC_KEYED route를 OPERATOR로, OPERATOR route를 PUBLIC_KEYED로 바꾼 대표 miswire에서
`create_app()` 자체가 실패해야 한다. CORS 회귀는 public route의 실제 GET과
`X-KTM-API-Key`·`X-Kor-Travel-Map-Api-Key`·`If-None-Match` preflight 성공, matching route의 exact
`Access-Control-Allow-Methods`, 304 응답의 `ETag` browser 노출을 확인한다. 같은 route의 DELETE
또는 비공개 trust header는 400과 ACAO 부재로 실패해야 한다. operator/service route는 계속 ACAO
부재다.

#### 5.1.3 사용자 OpenAPI reachable schema raw 경계

user OpenAPI의 모든 operation response schema를 root로 삼아 local `$ref`, array `items`, object
`properties`/`additionalProperties`, `allOf`/`anyOf`/`oneOf`를 cycle-safe하게 재귀 순회한다.
도달 가능한 schema에 `source_record_key`, `raw_data`, `raw_payload_hash`, `fetched_at`,
`imported_at`, `last_seen_at`, provider 원문 의미의 `payload` 또는 curation item `metadata`가
있으면 실패한다. 해당 raw field가 `additionalProperties: true` object면 내부 key를 알 수
없어도 field 자체로 거부한다. 주소처럼 공개 계약에 명시된 다른 object까지 일괄 금지하지는
않는다. 이름이 비슷한 미도달 admin component가 full spec에 존재하는 것은 허용하되 user
spec에서 public response root로 연결되면 실패해야 한다.

positive fixture는 forecast·alert·curation public response의 typed field만 도달함을,
negative fixture는 direct property, nested `$ref`, array, `allOf`/`anyOf`/`oneOf`, recursive cycle에
주입한 forbidden field가 모두 탐지됨을 고정한다. full/user OpenAPI와 admin/user 생성
TypeScript drift도 같은 PR의 필수 gate다.

### 5.2 인증 없음 동작 확인 (ADR-005)

```python
@pytest.mark.e2e
async def test_debug_api_requires_no_auth(debug_client):
    # 인증 헤더 없이도 200
    r = await debug_client.get("/features/in-bounds",
                               params={"min_lon": 126.0, "min_lat": 37.0,
                                       "max_lon": 128.0, "max_lat": 38.0})
    assert r.status_code == 200
    # Authorization 헤더가 있어도 동작은 동일
    r2 = await debug_client.get("/features/in-bounds",
                                params={...},
                                headers={"Authorization": "Bearer anything"})
    assert r2.json() == r.json()
```

### 5.3 0.0.0.0 바인드 경고 (ADR-005 후속)

```python
@pytest.mark.e2e
def test_warns_when_binding_to_all_interfaces(caplog):
    from kortravelmap.api.app import warn_if_external_bind
    with caplog.at_level("WARNING"):
        warn_if_external_bind("0.0.0.0")
    assert any("internal-only" in r.message.lower() for r in caplog.records)
```

### 5.4 Playwright UI e2e의 한계 — render-smoke 위주

admin frontend의 Playwright e2e suite는 n150 Linux 우선으로 실행하며, 현재 **render-smoke 위주**라
"33/33 passing" 같은 통과 수치가 곧 **UI-level 커버리지**를 뜻하지는 않는다.
`features/new`와 3개 상세 페이지는 아직 시나리오로 커버되지 않는다
(상세는 `docs/reports/e2e-scenario-coverage-2026-06-16.md`). 당시 함께 적혀 있던
legacy curated-features 화면은 T-VN-40C에서 삭제됐고, canonical
`/admin/features/curated`는 mocked e2e 3종(`curated-features`,
`curated-features-mutations`, `curation-quarantine`)이 덮는다.

#### 5.4.1 ops mocked UI projection·pagination 수용 기준

`/ops/datasets` 상태 요약은 `aria-label="데이터셋 상태 요약"` landmark를 먼저 고른 뒤 그 안의
행·실패·SLA 초과·미실행·이슈 count를 exact 검증한다. 표·drawer·다른 landmark의 같은 문자열은
요약 증거가 아니다. 정상 grid fixture에서 요약 대상 원천 행은 유지한 채 summary projection 하나를
제거하거나 다른 값으로 오염하는 negative contract도 두어, page-global text 단언으로의 퇴행을
검출한다.

`/ops/pipeline` 실행과 전역 event mocked 수용 fixture는 각각 11건 이상을 두 주입 페이지에 나누고
cursor별 응답을 명시한다. 이 fixture의 6+6 분할은 canonical `page_size=50`의 실제 overflow 증거가
아니라 UI cursor plumbing·DOM identity 증거다. 실제 page-size overflow는 n150 live에서 51건 이상으로
별도 검증한다. 다음-page 조작 뒤 request의 provider/dataset/sync_scope와 cursor가 exact인지,
각 페이지 DOM의 전체 `data-row-identity` 배열이 응답 tuple 배열과 순서까지 같은지 검증한다.
페이지 내부는 total-order가 엄격한 내림차순이어야 하며 페이지끼리 서로소이고 page 1의 마지막
identity가 page 2의 첫 identity보다 앞서야 한다. 첫 행 존재, count summary, 페이지 전체 문자열만의
단언은 #694·#719 수용 증거로 인정하지 않는다.

#### 5.4.2 correction 편집 기준·stale draft 수용 기준

frontend client 단위 회귀는 `/revision` → detail 순서, 같은 `row_revision`에서만 basis 확정,
불일치 시 제한 재시도와 raw `ETag` 보존을 검증한다. PATCH/DELETE 함수는 호출자가 넘긴
`entityTag` 없이는 호출할 수 없어야 하며 mutation 내부 revision GET이 한 번도 발생하지 않음을
고정한다. correction query는 전역 query retry 설정과 무관하게 자체 `retry=false`를 사용해 지속
불일치가 정확히 3 pair/HTTP 6회에서 끝나야 한다.

mocked Playwright는 edit basis를 읽은 뒤 서버 revision을 증가시켜 첫 PATCH가 원래 raw
`If-Match`로 전송되고 `412`가 되는 흐름을 만든다. 실패 뒤 입력 draft가 byte-for-byte 유지되고,
명시적 최신값 다시 불러오기 전에는 background refetch가 form이나 basis를 바꾸지 않으며, reload
뒤에만 새 detail·ETag로 재제출되는지 확인한다. delete도 선택 feature의 basis를 사용하고 mutation
직전 자동 revision GET이 없음을 별도 fixture로 증명한다. 최초 detail 응답을 지연한 동안 reason,
name, 좌표를 입력하는 fixture는 응답 뒤에도 전체 draft가 그대로인지 확인한다. 412 뒤 explicit
reload가 500으로 실패하면 React Query에 남은 old data를 적용하거나 conflict를 reset하지 않고,
두 번째 성공 reload 뒤에만 form과 basis를 바꾸는 음성 회귀를 둔다.

n150 live destructive E2E의 임시 correction 정리는 DELETE 직전에 `/revision`을 읽어 얻은 raw
`ETag`를 `If-Match`로 전달한다. cleanup의 `428`/`412`를 무시하지 않고 복구 실패로 남기며,
작성한 feature와 change request가 최종 상태에서 제거·복원됐는지 read-only 재검증한다.
정상 live UI update/delete도 form basis `/revision` 응답의 raw `ETag`를 각각 capture하고 실제
PATCH/DELETE request `If-Match`와 exact equality를 단정한다.

### 5.5 C7 prod 파괴적 live E2E의 복구·인과성 gate

C7 prod runner는 실행자 입력만으로 prod를 주장하지 않는다. 러너는 핀된 SHA의 평범한 `git archive`
체크아웃에서 돈다 — ADR-102 결정 6이 root 소유 snapshot, host attestation(machine-id/hostname,
command·env hash), Manager의 pinned runtime manifest·rebuild journal 재파싱을 걷어냈다. 떠 있는
image가 핀된 세대인지는 Manager가 대조한다. 러너의 runtime preflight(`scripts/lib/c7_prod_runtime.py`)는
caller env와 `docker inspect`만으로 공개 origin 세 개의 canonical hash, compose service 일곱의
running/healthy·단일 compose project·서로 다름, T-VN-15 cursor secret 위생, Map 네 image의 OCI
revision == `E2E_C7_EXPECTED_GIT_COMMIT`, executor image ID·label을 대조한다. Map API image의 Alembic
`current == unique heads`와 `alembic check`, 로그인 POST `200 + Set-Cookie`도 선행 조건이다. 로그인은
session/auth audit를 만들 수 있는 domain-state 비파괴 검증이며, 나머지는 read-only다. 이 preflight를
모두 통과하기 전에는 고정 state root의 `BLOCKED.json`과 mutation journal을 만들지 않는다. 값은
로그·attachment에 출력하지 않는다. unit gate(`tests/unit/test_c7_prod_runtime.py`)는 각 조건의 위반을
실제 예외로 확인한다. runner 문자열만 검사하는 정적 fixture는 이 gate를 대체하지 않는다.

Playwright는 host npm/Chromium이 아니라 `docker/c7-playwright.Dockerfile`로 만든 immutable image ID에서
worker 1·retry 0으로 실행한다. executor의 source commit/base digest label도 runner env와 같아야 한다.
container는 creator PID/PGID/session ID/start ticks와 outcome을 먼저 fsync한
`docker create --pull=never`와 valid CID 검증 뒤
`docker start --attach`를 분리해, SIGKILL create gap에서도 실행 중인 미추적 container를 만들지 않는다.
실제 Dagster repository에는 `feature_update_request_worker`가 정확히 하나인 job으로 존재해야 하고,
terminal `runOrError`의 job name, request ID, 양수 generation, `provider_dataset` scope와 queue sensor tag를
REST request와 exact 비교한다. spec별 redacted JUnit/HTML/JSON은 root-owned evidence에 보존하되
운영값을 픽셀로 노출할 수 있는 screenshot과 auth storage/cookie를 담을 수 있는 trace ZIP은
생성하지 않는다.

POI target mutation은 PUT 전에 자연키와 intended body를 원자 journal에 먼저 기록하고 응답 뒤
UUID·strong ETag·version을 보강한다. 모든 DELETE/cleanup은 직전 exact GET ETag를 `If-Match`로
사용하며 `412`는 concurrent update 증거로 실패 처리한다. create/update/delete 각각은 연결을
다시 열지 않은 같은 WebSocket(common `kt-ops-live.v1`, `x.map.poi_cache_target` 구독)에서 mutation 직전 frame
cursor 이후에 응답 `meta.live_seq`와 **같은 seq**의 event를 확인한다(ADR-065 receipt 2026-12-12 개정). 최종 read-only 검증은 각 자연키의
exact RFC7807 `404 application/problem+json`과 owned external-system active list 0을 다시 확인한다.

> **2026-10-01 — KMA lane 퇴역(ADR-104/105).** 아래 단락 중 KMA request·KMA exact pair·KMA journal·
> KMA cursor를 다루는 계약은 KMA exact-scope 3-spec과 함께 지워진 경로의 **기록**이다. 현재 C7 blocking
> gate는 `docs/runbooks/c7-prod-live-e2e.md` 머리말이 정본이다. POI target·journal·lock 일반 계약은 유효하다.

KMA request 전에는 owned external-system의 active target 전체 key/UUID/ETag 집합을 journal과 exact
비교한다. 실행·event 다음 페이지는 request의 provider/dataset/sync_scope/cursor와 response item
tuple·`next_cursor`를 함께 검증한다. `route.fetch()`를 사용하는 interception은 handler in-flight
settlement가 끝나기 전 teardown하지 않는다.

같은 자연키를 삭제 후 재생성하는 시나리오는 새 UUID·ETag·version을 active 소유 객체로 교체하고
이전 UUID는 삭제된 history로 분리해 최종 두 identity를 모두 검증한다. PUT 응답 유실은 exact GET
재탐색, 서버 부재 시 동일 PUT 1회 재생, 다시 exact GET 순으로 처리한다. 어느 단계에서도 body·UUID·
strong ETag를 증명하지 못하면 target 삭제와 restored 성공을 금지한다.

preview 응답은 request의 provider-dataset scope, 빈 중복 filters, update policy, run mode, priority와
exact 일치해야 한다. terminal matched scope의 eligible/skipped/executed 집합은 KMA exact pair의
합집합이어야 하며 다른 provider/dataset을 허용하지 않는다. KMA metadata와 cursor의 fingerprint는
소문자 64자리 SHA-256, base datetime은 달력상 유효한 비어 있지 않은 `YYYYMMDDHHmm`만 허용한다.

KMA/sensor/schedule/runner journal은 임시 파일 fsync 뒤 rename하고 최종 파일과 부모 디렉터리도
fsync한다. runner state·lock·`BLOCKED.json`은 root-owned `0700` 고정 경로만 사용하며
`XDG_STATE_HOME` override를 fail-closed한다. 실패·signal·부분 복구 때는 `BLOCKED.json`을 유지하고
`audit-c7-prod-live-state.py`가 값이나 UUID 없이 lock/journal phase/runtime/temp/evidence 안전성만 보고한다.
이 순서와 모든 route handler settlement→unroute 순서는 source 계약과 subprocess lock 회귀 테스트로
고정한다.

누적 journal의 이전 payload는 현재 in-memory state를 합치기 전에 독립적으로 restored residue를
통과해야 한다. 합칠 때 현재 target/request/idempotency key나 더 전진한 status는 이전 snapshot으로
덮어쓰지 않는다. 서로 다른 scenario의 current pending 상태는 이전 restored 판정 입력에 포함하지
않는다. create와 실제 run-now/provider dispatch는 각각 직전 서버 active target 전체 집합 barrier를
독립적으로 통과해야 한다.

자연키 recreate는 삭제된 history UUID와 다른 새 UUID 및 version 1 strong ETag를 요구한다. 최종
runner는 non-empty history와 current/history UUID 상호 배타성을 교차 검증한다. lock 파일은
`O_NOFOLLOW|O_CREAT`로 열고 regular/root-owned/`0600`을 fstat한 같은 FD에 non-blocking flock을
보유하며 shell truncate redirection을 사용하지 않는다.

standalone POI journal도 temp fsync→rename→final fsync→parent fsync 순서를 따른다. PUT 응답 유실은
intended body exact GET 후 404일 때만 동일 PUT을 한 번 재생하고, 응답과 후속 GET의 body·UUID·strong
ETag·version을 다시 exact 비교한다. causal receipt가 유실됐거나 identity가 불확실하면 runner의
`BLOCKED.json`을 남기며 intended body 검증 없는 identity-only cleanup delete를 금지한다. KMA cursor
`base_datetime`은 달력상 유효한 비어 있지 않은 `YYYYMMDDHHmm` 필수값이다.

target 전체 집합 barrier는 `external_system`별 `page_size=500` cursor를 최대 두 페이지까지 완주해
501건을 검증한다. continuation page가 비거나 cursor가 반복되고, 상한 뒤에도 cursor가 남거나 다른
external-system item이 섞이면 불완전한 소유권 증거이므로 mutation을 금지한다. preview의
`matched_scope.provider_datasets`는 KMA provider/dataset/effective scope 한 쌍과 비음수 정수
`feature_count`를 반드시 포함해야 하며 빈 배열과 추가 pair는 실패다.

execution identity는 `(created_at, id, kind)`, event identity는 `(occurred_at, event_id)` total order를
사용한다. 각 API page는 중복 없는 엄격 내림차순, page 1과 page 2는 서로소이면서 경계 순서를
보존해야 한다. UI table은 각 행에 불투명 `data-row-identity`를 제공하고 현재 응답 tuple 배열과 DOM
전체 행 배열을 순서까지 exact 비교한다. 일부 행 존재나 단순 화면 text 변경은 cursor 증거가 아니다.

standalone POI 첫 create에는 실제 route가 `route.fetch()`로 upstream commit 응답·ETag·causal receipt를
먼저 보관한 뒤 client response만 abort하는 결정적 fault를 주입한다. exact GET으로 같은 intended
body/UUID/ETag/version을 재탐색하고 보관 receipt와 일치할 때만 성공하며, commit 증거가 없으면
BLOCKED한다. route handler가 모두 settlement된 뒤에만 interception을 제거한다.

## 6. fixture replay (`tests/fixtures/`)

### 6.1 구조

```
tests/fixtures/
  visitkorea/
    festival_full_scan_seoul_2026.json
    festival_full_scan_empty_response.json
    festival_full_scan_missing_image.json
  mois/
    license_promoted_restaurant.json
    license_excluded_billiards.json
    license_closed.json
  krheritage/
    heritage_place_natural_monument.json
    heritage_area_with_boundary.json
    heritage_event_monthly.json
  ...
```

### 6.2 fixture 스키마

```json
{
  "name": "festival_full_scan_seoul_2026",
  "function": "visitkorea.festival_to_bundles",
  "description": "VisitKorea 축제 정상 케이스 — 2026년 5월 서울",
  "input": {
    "params": {"areaCode": "1", "eventStartDate": "20260501"}
  },
  "request": {
    "method": "GET",
    "url": "http://apis.data.go.kr/.../searchFestival",
    "headers": {"Accept": "application/json"}
  },
  "response": {
    "status": 200,
    "body": { ... raw provider response ... }
  },
  "parsed": { ... provider typed model dump ... },
  "processed": [ ... FeatureBundle list dump ... ],
  "assertion": {
    "type": "snapshot",
    "fields": ["feature_id", "kind", "name", "detail.event_kind", "raw_refs[0].provider"]
  },
  "meta": {
    "captured_at": "2026-05-21T10:00:00+09:00",
    "captured_by": "claude",
    "redactions": ["api_key", "Authorization"]
  }
}
```

### 6.3 replay 실행

```python
@pytest.mark.fixture_replay
@pytest.mark.parametrize("fixture_path", _discover_fixtures("visitkorea"))
def test_visitkorea_fixture_replay(fixture_path):
    fixture = load_fixture(fixture_path)
    runner = RUNNERS[fixture.function]
    actual = runner(fixture.input)
    assert_against_fixture(actual, fixture)
```

`RUNNERS`는 provider 변환 함수의 dispatch dict. `assert_against_fixture`는 fixture
`assertion.type`에 따라 snapshot/schema_only/required_fields/count 검증.

### 6.4 민감정보 자동 마스킹

fixture 저장 helper가 `api_key`, `Authorization`, `serviceKey`, `X-Naver-Client-*`,
`KakaoAK` 헤더 등을 자동으로 `<REDACTED>`로 치환한다.

```python
# tests/fixtures_helper.py
SENSITIVE_KEYS = {"api_key", "serviceKey", "service_key", "Authorization",
                  "X-Naver-Client-Id", "X-Naver-Client-Secret", "KakaoAK", "X-Goog-Api-Key"}

def mask_sensitive(obj):
    if isinstance(obj, dict):
        return {k: ("<REDACTED>" if k in SENSITIVE_KEYS else mask_sensitive(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [mask_sensitive(v) for v in obj]
    return obj
```

## 7. 시나리오 매트릭스

각 provider 변환 함수는 최소 ≥3 케이스:

| 케이스 종류 | 예시 |
|------------|------|
| 정상 | 일반적인 provider 응답 |
| 엣지 — 빈 필드 | 좌표 없음, 주소 없음, 전화 없음 |
| 엣지 — 다중 | image 2개, sibling group 형성 |
| 엣지 — 경계값 | 좌표 한국 영역 밖, 날짜 미래/과거 극단 |
| 엣지 — UTF-8 | 특수문자, 한글-한자 혼합, 이모지 |
| 실패 — 잘못된 payload | 필수 필드 누락 → ValidationError |
| 실패 — schema drift | 새 필드 발견 → payload에 저장 후 raw_payload_hash 변경 |
| 폐업/취소 | MOIS: 영업중 X |
| 제외 업종 | MOIS: 미용실, PC방 등 |

### 7.1 검증 차원

| 차원 | 검증 |
|------|------|
| 결정성 | 같은 입력 → 같은 feature_id, 같은 hash |
| 멱등성 | 같은 입력 2회 적재 → 1개 row, updated_at만 갱신 |
| 정합성 | feature.coord ∈ 한국 영역, address 코드 매핑 일관 |
| schema | DTO ValidationError가 적절히 발생 |
| 인덱스 | 통합 테스트 EXPLAIN으로 |
| 성능 | 100k row 적재 시간, 반경 검색 응답시간 |

### 7.2 Canonical provider operation 회귀 (T-ADM-C3e)

| 경계 | 필수 회귀 |
|------|-----------|
| migration | 0050→0051 up/down, single head, exact-one request/event pair backfill, linked request 우선·multi/partial/blank/non-string identity NULL 보존, cancellation operation kind/run-termination iff backfill, run engine timestamp 컬럼/CHECK up/down, raw run status, root/child CHECK와 partial unique |
| 동시성 | 같은 run selection 동시 ensure가 root 1행+child N행, pair 누락 0; marker 선점은 ensure/provider I/O 0, ensure 선점은 child 전부 frozen scope, 반대 lock 순서 0 |
| cross-row | feature-kind constraint trigger의 parent kind/root-child trimmed run/create-time 일치, generic batch 다른 run 허용, root trigger/registry mismatch conflict, root/child identity update·root-first delete 거부, terminal/marked attach 거부 |
| retry | 첫 2회 exception 뒤 3회 성공은 root/child 각 1행 `done`; 최종 retry 실패는 각 1행 `failed`; attempt는 event로만 기록 |
| sensor/resource | event-backed QUEUED/STARTING/STARTED/CANCELING sensor와 NOT_STARTED/MANAGED periodic/guard ensure 분리, guard가 provider resource보다 선행, marker 선점 시 fetcher I/O 0, pre-resource failure/queued cancel, terminal duplicate delivery; 등록 job identity drift는 fail-closed/provider I/O·DB load 0, 비등록 arbitrary job만 panel-only |
| 공유 run | multi-asset와 MCST에서 pipeline root 1개, exact child N개, C3d frozen scope child 전부, Dagster terminate 1회 |
| partial success | MCST 전반 pair load/empty-skip 성공 뒤 후반 pair 최종 실패는 완료 child `done`, 나머지 `failed`; callback 없는 raw runner tracking 0 |
| terminal | SUCCESS exact child-set mismatch 또는 non-done child는 done 승격 없이 known active root/child를 `tracking_invariant` failed로 원자 종료하고 active 잔존 0, 전부 done일 때 root만 done; same-marker C3d도 같은 run 단위 frozen predicate와 원자 CAS, raw status 별도 보존 |
| stale recovery | 장시간 feature-load root/child는 generic recovery 제외; active/unavailable/not-found Dagster run을 heartbeat만으로 failed 처리 0 |
| queue ownership | feature-load queued root/child는 generic claim 제외; canonical API cancel은 run terminate/CANCELED 확인 1회, terminate 실패는 base queued+retryable/cancel_failed 뒤 같은 frozen member retry, QUEUED→STARTED race의 SUCCESS/FAILURE는 status/progress/stage/error/raw status/engine times까지 same-marker CAS로 reconcile, generic queued는 DB-only |
| writer ownership | reserved feature kind의 generic enqueue/start/finish/heartbeat/cancel/payload/requeue/attach는 fail-closed; append-only event와 same-marker C3d terminal writer만 허용 |
| event order | STARTED→늦은 QUEUED/STARTING, terminal→QUEUED/STARTED, duplicate delivery는 상태 역전 0과 명시 noop/blocked |
| engine 관측 | raw Dagster status는 terminal 뒤 불변이고 C3d marker 소유 terminal도 같은 CAS로 갱신; late reconcile은 authoritative create/start/finish 시각을 복구하고 완료 child finish는 보존하며 NULL start는 유일한 effective start로 보충; crash resume는 cancellation run에 저장한 동일 시각 재사용, drift/finish-before-start는 tracking conflict |
| watermark reconcile | QUEUED/STARTED/SUCCESS/CANCELED DB 실패와 run-status cursor 전진 뒤 missing root/terminal 복구, page commit 뒤 cursor 전진, crash page 멱등 재생; DB→Dagster end cursor는 다음 tick beginning으로 wrap해 장기 run의 후속 terminal과 late old-created root 회수 |
| sensor readiness | tracking sensor 전부 default RUNNING, cutover cursor 명시 초기화, 첫 tick commit/readback 전 launch ingress 0 |
| terminal CAS | sensor/retry가 `done`/`failed`/`cancelled` 또는 cancellation marker 행을 reopen/overwrite하지 않음 |
| update request | `FeatureUpdateAssetRunner` raw 호출은 standalone feature-load root 0개이고 기존 request root만 유지 |
| identity | schedule spec/asset registry의 모든 exact pair가 provider catalog에 존재하며 alias·placeholder·배열 cross-product 없음 |
| read model | twin/nested/duplicate-owner/standalone/cycle에서 overview/timeline/grid/detail의 `(kind,id)`, root/pair status 동일; direct scope는 linked typed member 1항목의 metadata만 보강; feature run projected job은 root 고정으로 pair UUID/order에 무관 |
| request identity | 0052 up/down, writer 선잠금·동시 writer 차단, jobless·terminal-source scope 불일치·reserved Dagster kind request별 canonical job 재연결, active/cancellation relink와 malformed scope/provider/dataset 필터·persisted dry-run 차단, `dry_run` 컬럼 제거·down 복원, filter JSONB→`TEXT[]`→JSONB type/default 전환, 모든 scope object/type 및 direct pair/sync shape, provider/dataset 배열 1차원·unique·32/64개·trim·길이 검증, `job_id NOT NULL/RESTRICT`, canonical job kind/scope pair 교차검증과 import kind/pair 불변 trigger, job index partial→unconditional→partial |
| overview | status/queued+running active/최근 24시간 failure는 canonical root 단위이며 timeline root count와 동일, multi-pair child N배 부풀림 0; 기존 import/update 분리 6필드 제거 |
| progress/stage | child done=100, root progress=`floor(100*done/total)`; partial failure/cancel은 완료 비율 보존, exact SUCCESS는 100, stage는 고정 lifecycle 어휘 |
| pagination | detail recent cursor가 pipeline total order와 같고 1,000 root 이상에서 page 누락·중복과 grid latest 누락 0 |
| filter/index | provider-only와 provider+dataset exact pair filter, event의 무필터/job/provider/pair/level/exact-scope별 전용 `EXPLAIN` index gate; provider 없는 dataset-only는 API/repository에서 422/`ValueError` |
| 계약 drift | base/cancellation/nullable `dagster_run_status`/freshness/trigger status와 engine 시각 분리, pipeline/datasets 양쪽 OpenAPI admin/user drift와 admin generated type drift; cancellation member operation kind/run-termination 및 cancellation run engine start/finish 포함 |
| writer | offline validate/load/reserve, MOIS 3종, exact update member는 실컬럼+event pair; multi-scope/batch aggregate NULL; event mismatch 거부 |
| 배포 | API/manual/backfill/schedule/sensor ingress 차단, active 0 drain, 두 번 backfill, Dagster 전 구성 재기동, 신 API/Dagster 정지 후 migration-image downgrade |

### 7.3 Weather semantic UNIQUE cutover 회귀 (T-VN-17R) — 기록

> ADR-105 migration `402`가 `feature.feature_weather_values`를 DROP했다. 7.3·7.4는 당시 0060 cutover와
> writer 회귀의 기록이며 현행 head에는 해당 표·writer가 없다.

0060은 실제 migration을 0059 DB에 적용하는 두-connection 회귀로 검증한다. DELETE trigger의
advisory gate로 dedup statement 내부를 결정적으로 멈춘 동안 다른 connection의 weather INSERT는
statement timeout으로 막혀야 한다. gate 해제 뒤 migration은 valid·ready·unique·NULLS NOT DISTINCT
index와 semantic duplicate 0건을 한 번에 남겨야 한다. 과거 concurrent build를 중복 fixture에서
의도적으로 실패시켜 INVALID index를 만든 뒤, 새 0060이 별도 짧은 retry transaction에서 이를
제거하고 정상 index로 재생성하는 복구 회귀도 필수다. retry 잔여의 `ACCESS EXCLUSIVE` 정리는 별도 짧은
autocommit transaction이어야 하며, fresh cutover가 dedup에서 멈춘 동안 실제 migration PID는
`SHARE ROW EXCLUSIVE`만 보유하고 concurrent SELECT가 성공해야 한다. VALIDATE 직전 실제 table
blocker를 먼저 queue해 session lock timeout이 5초 안에 실패하고, valid UNIQUE+NOT VALID 제약의 미stamp 상태를 같은 migration이
재시도 복구하는지도 검증한다. 실패 경로의 `asyncio.to_thread`는 cancel로 끝났다고 간주하지 않고
DB backend 종료와 bounded join 뒤에만 fresh DB를 drop한다. 기존 range/payload/FK 오염은 첫 commit
전 `23514`, 현재 head에서 0060 아래로 향하는 downgrade는 descendant DDL 전에 schema/version/index
무변경 fail-closed여야 한다. SQL 문자열 순서만 확인하는 테스트는 수용 증거가 아니다.

### 7.4 Weather collected_at 단조 upsert 회귀 (T-VN-H09) — 기록

head schema의 실제 `ON CONFLICT` writer에 같은 semantic tuple을 T1→T2와 T2→T1 순서로 각각
적재한다. 두 순서 모두 최종 `collected_at/value`가 T2에 대응해야 하며, T2→T1 provider
backfill은 row `ctid`도 바꾸지 않아야 한다. 같은 `collected_at`에서 값이 다른 correction은
후속 값으로 갱신하고, 그 결과를 완전히 동일하게 재생하면 `ctid`가 유지되는 물리 no-op을
검증한다. DTO와 DB의 non-null `TIMESTAMPTZ` 계약이 NULL 정책의 수용 증거다.

## 8. 테스트 데이터 정책

- **단위 테스트 fixture**: 소량 (≤ 50 row), ext4 `tests/unit/factories.py`.
- **통합 테스트 seed**: 중량 (수백~수천 row), ext4 `tests/integration/conftest.py`.
  generate by hand 또는 hypothesis seeded.
- **fixture replay**: provider 응답 1~10건씩, ext4 `tests/fixtures/<provider>/`.
  민감정보 마스킹 필수.
- **부하 테스트**: NTFS `data/loadtest/`, 100k+ row.

## 9. CI 워크플로

정본은 `.github/workflows/ci.yml`이다. PR에서는 다음 순서와 gate를 강제한다.

1. unit job이 운영 이미지와 같은 Python 3.14로 메인 unit/lint와 Dagster 테스트를 실행한다. 부분 측정치에는
   `fail_under=0`을 적용하고 원시 coverage를 artifact로 보존한다.
2. API 테스트는 `api` job 둘이 나눠 돈다. API 70%(`unit-gate`가 합산), Dagster 80% coverage를
   메인 파일과 분리해 독립 판정한다. 세 suite 모두 pytest-xdist `-n auto --dist loadfile`로 파일 단위 병렬 실행한다 —
   한 파일 안의 시험 순서·module fixture는 단일 프로세스와 같다. 전역 상태를 파일 사이로
   넘기는 시험은 이 분배에서 깨지므로 쓰지 않는다.
3. PostGIS integration 실행 job 둘(`pytest integration run (PostGIS, pg18, 1/2)` 등)은 unit을 기다리지
   않고 나눠 돌며 자기 원시 coverage를 보존한다(이 run 몫에는 `fail_under=0`). 판정 job
   (`pytest integration (PostGIS, pg18)`, required)이 unit과 integration 원시 데이터를
   합산해 메인 전체 `fail_under=80`을 판정한다.
4. 문서·`changelog.d/`·admin frontend만 바꾼 PR은 integration 실행을 건너뛴다
   (`scripts/ci_integration_scope.py`, 판정은 `tests/unit/test_ci_integration_scope.py`가 고정).
   판정 job은 그때도 결과를 내며, 건너뛸 근거가 없는데 실행이 없으면 실패한다.
5. fixture replay는 별도 job으로 실행한다. lint, OpenAPI drift, frontend build/type gate는
   각 전용 workflow를 `ci.yml`이 모든 PR에서 부른다.
6. 나눈 시험은 `scripts/ci_test_shards.py`가 파일 단위로 고른다. integration은 파일들이 DB 하나를
   이어서 쓰므로 수집 순서를 지키며 앞뒤로 자른다. 판정 job은 조각에서 실제로 돈
   시험의 합이 전체 수집 목록과 같은지 확인한다. 빠지거나 두 번 돈 시험이 있으면 실패한다.
   조각이 고르지 않다는 경고가 나오면 artifact `durations-*`로 `.github/test-durations/`를 갱신한다.
7. `gate`가 모든 job의 결과를 모은다. 필수 검사는 이것 하나로 옮긴다
   (`docs/runbooks/branch-protection.md` §4).

combined `coverage.xml`은 integration 실행이 통과했을 때 판정 job이 분석 artifact로 보존한다.
slow/live 외부 서비스 검증은 정규 PR gate와 분리한다.

## 10. 회귀 차단 룰 (PR block 사유)

- Coverage 목표 미달 (단계적 상향)
- EXPLAIN 통합 테스트가 `Seq Scan` 검출
- 새 raw SQL이 EXPLAIN 테스트 없이 추가
- 새 인덱스가 `test_all_required_indexes_exist`에 빠짐
- 새 provider 변환 함수가 fixture 3개 미만
- DTO field 추가/삭제가 validator branch 테스트 없음

## 11. 부하/카오스 테스트 (nightly)

- 100k feature seed → in-bounds 응답시간 < 200ms (p95)
- 10k price values bulk COPY → 10초 이내 (weather 값 표는 ADR-105로 제거)
- 1k import_jobs 동시 큐잉 → advisory lock 동작 확인
- 동일 fixture를 10회 적재 → row count 변동 없음
- Postgres 재시작 → `import_jobs` 재시작 시 running→failed 자동 마크

## 12. 테스트 작성 우선순위 (Sprint 진입 시)

1. **dto/** Pydantic validator branch 100% (가장 빠른 회귀 차단)
2. **core/ids, core/scoring** 단위 + property-based
3. **infra/features_repo** 통합 + EXPLAIN 검증
4. **providers/<name>** fixture 3개씩
5. **client.py** 단위 (Fake repo)
6. **api/** e2e
7. **부하/카오스** nightly

## 13. 이관된 결정 (구 ADR)

provider/ETL·process·테스트 운영 결정이라 ADR에서 분리해 본 문서로 이관한다.
추적성만 남기고 본문 중복은 두지 않는다.

- **4단계 테스트 구조 + 계층별 coverage 목표** (구 ADR-014): `tests/`를
  unit(DB 없음, Fake repo, hypothesis) / integration(testcontainers PostGIS
  `postgis/postgis:18-3.6` 공용 instance digest 고정(ADR-118), raw SQL EXPLAIN 인덱스 검증) /
  e2e(httpx.AsyncClient) / fixtures(provider 호출 녹화·재생) 4단계로 분리하고
  `core/ 90%·infra/ 80%·providers/ 70%·전체 80%`를 목표로 두며, 모든 provider
  변환 함수는 정상/엣지/실패 ≥3 fixture를 강제한다. kor-travel-geo 테스트 분리
  패턴 + "촘촘하고 다양하고 꼼꼼하게" 요청이 근거 (§1·§2에서 결정).

- **Coverage 단계적 상향 일정 (Sprint 1→5)** (구 ADR-032): 최종 coverage 목표를
  한 번에 강제하지 않고 Sprint별 `fail_under`를 점진 상향(전체 50→65→75→80%)해
  매 PR마다의 협상 비용을 0으로 만들고, 단계 상향 PR은 항상 gap 해소 PR과
  묶어 red main을 막는다. `dto/`만 line이 적고 validator branch가 곧
  비즈니스 룰이라 Sprint 2부터 100% branch를 항상 강제한다 (§2 Sprint별 표에서
  결정).
