# Docker 독립 프로그램과 OpenAPI 경계 — 설계 문서

> 이 문서는 **ADR-045**의 세부 설계다. 결정과 상태는 [ADR-045](../adr/045-docker-standalone-program-tripmate-openapi.md)이 정본이고, 아래의 번호 붙은 결정(`결정 N`·`§N`)도 ADR-045과 같은 효력을 가진다. 근거·대안의 전문과 세부 스펙·구현 기록은 이 문서가 정본이다.
> 아래 본문은 ADR에 있던 원문을 그대로 옮긴 것이며(2026-12-01), `결정 N`·`§N` 번호와 절 제목은 ADR 시절 그대로다 — 코드·문서의 `ADR-045 결정 N`·`ADR-045 §N` 인용은 이 문서의 같은 번호를 가리킨다.
> 본문의 상태 줄은 옮긴 날 기준 기록이다.
> 원 제목: kor-travel-map은 Docker 독립 프로그램으로 운영하고 외부 경계는 OpenAPI

- **상태**: accepted (2026-06-01)
- **날짜**: 2026-06-01
- **결정자**: 사용자
- **supersedes**: ADR-003의 함수 직접 호출 운영 모델, ADR-035의 "debug-ui"
  범위 표현 일부
- **개정**: 2026-07-27 T-VN-43 — admin form dependency 계약을 실제 source 경계로 정렬
- **개정**: 2026-09-28 [ADR-103](../adr/103-map-databases-on-the-shared-instance.md) — n150 prod에서
  결정 1의 "독립 PostGIS DB"는 Manager 공용 instance 안의 전용 DATABASE다

### 컨텍스트

초기 v2 설계는 `kor-travel-map`을 외부 소비자가 같은 Python process에서 import하는
하부 라이브러리로 정의했다. 그러나 admin 기능 범위가 feature 전체 운영, provider
강제 적재, 중복/결측 검토, offline upload, Dagster 기반 업데이트 큐까지 커지면서
다음 요구가 확정됐다.

- kor-travel-map은 Docker에서 실행되는 **독자 프로그램**이어야 한다.
- DB도 공유 DB가 아니라 kor-travel-map이 소유하는 독립 PostgreSQL/PostGIS DB다.
- Dagster도 kor-travel-map 프로그램 안에 둔다.
- 외부 소비자와의 통신은 OpenAPI 기반 HTTP API로 한다(라이브러리 직접 import 금지).
- OpenAPI는 우선 admin UI를 기준으로 설계하고, 외부 연동 시 필요한 사용자/서비스
  API를 보완·확장한다.
- Dagster는 feature 업데이트를 수행하는 내부 실행 엔진이며, OpenAPI로 즉시 실행
  또는 큐잉을 제어할 수 있어야 한다.

### 결정

1. **운영 단위**
   - kor-travel-map은 Docker Compose 또는 단일 배포 묶음으로 실행되는 독립 프로그램이다.
   - 논리 서비스는 `api`(FastAPI/OpenAPI), `frontend`(Next.js admin UI),
     `dagster`(feature update orchestration), `postgres`(독립 PostGIS DB),
     선택 `rustfs`(객체 저장소)로 나눈다.
   - `kor-travel-map-admin` 패키지는 구 `kor-travel-map-admin`에서 rename 완료된
     **kor-travel-map admin/API 프로그램**이다. 역할은 "debug UI"를 넘어 독립
     프로그램의 API/admin 표면을 제공한다(ADR-020 amendment, PR#148).

2. **외부 경계**
   - 외부 소비자는 `kor-travel-map`을 직접 import하지 않고, kor-travel-map DB에도
     직접 연결하지 않는다.
   - 외부 경계는 OpenAPI(HTTP)로만 노출한다 — feature 조회/상세/업데이트 요청은
     생성된 OpenAPI client로 호출한다.
   - `feature_id`는 외부 참조 값으로 노출되며, 본 레포 밖에서의 저장/FK 처리는
     소비자 책임으로 본 레포가 규정하지 않는다.

3. **OpenAPI 우선순위**
   - 1차 OpenAPI는 admin UI가 쓰는 API를 기준으로 작성한다.
   - admin API는 `/admin/...`, `/ops/...`, `/features/...`, `/debug/...` prefix를
     사용한다.
   - 외부 사용자/서비스 연동 API는 admin API를 재사용하되, 필요한 응답 경량화,
     공개 필드 제한, batch 조회, 캐시 헤더 등을 후속으로 추가한다.
   - OpenAPI schema drift gate는 계속 유지한다(ADR-031).

4. **독립 DB**
   - 운영 DB 이름 기본값은 `kor_travel_map`.
   - schema는 기존 `feature`, `provider_sync`, `ops`, `x_extension`을 유지한다.
   - 필요하면 Dagster metadata는 같은 PostgreSQL instance의 별도 DB
     `kor_travel_map_dagster` 또는 별도 schema로 둔다. 운영 단순성을 위해 Docker Compose
     기본값은 같은 Postgres container 안의 별도 DB를 권장한다.

5. **독립 Dagster**
   - Dagster asset/job/schedule은 kor-travel-map 프로그램 소유다.
   - provider 정기 적재, feature 업데이트, consistency check, dedup candidate refresh,
     offline upload load는 kor-travel-map Dagster가 실행한다.
   - admin API는 Dagster run을 직접 만들거나 `ops.import_jobs`에 queue item을 만들고,
     Dagster sensor/worker가 이를 claim해 실행한다.
   - 동일 provider/dataset/scope 또는 destructive job은 ADR-039 advisory lock을
     적용한다.

6. **OpenAPI 기반 feature update 요청**
   - admin UI 또는 외부 소비자는 OpenAPI로 feature update request를 만들 수 있다.
   - 지원 scope:
     - `feature_ids`: 특정 feature_id 목록 업데이트.
     - `center_radius`: 특정 좌표 중심 반경 `n` km 안의 feature 업데이트.
     - `sigungu_by_radius`: 특정 좌표 중심 반경 `n` km와 교차하거나 그 안에 있는
       시군구를 계산하고, 해당 시군구의 feature를 업데이트.
     - `bbox`: bbox 안의 feature 업데이트.
     - `provider_dataset`: 특정 provider/dataset/sync_scope 업데이트.
   - 실행 방식:
     - `run_mode="queued"`: queue에 등록 후 worker/Dagster가 순서대로 실행.
     - `run_mode="now"`: 가능한 즉시 실행. 단 lock이 잡혀 있으면 409 또는 queued
       fallback 정책을 명확히 반환.
     - `dry_run=true`: 대상 feature/provider count와 예상 작업만 계산하고 실행하지 않음.

7. **Frontend stack**
   - **2026-07-27 T-VN-43 개정**: 이 항목의 기존 React Hook Form + Zod resolver 표준은
     실제 admin source 경계와 불일치해 폐기한다. admin frontend는 Next.js, React, TypeScript,
     TanStack Query, Zustand, TanStack React Table, TanStack React Virtual, shadcn/ui generated
     source + Base UI, MapLibre GL + VWorld style builder,
     `@kor-travel-map/map-marker-react`를 표준 stack으로 쓴다.
   - 서버 상태는 TanStack Query, 클라이언트 UI 상태는 Zustand가 소유한다. form은 controlled
     React state와 framework-independent `src/lib/form-validation.ts`로 제출 경계에서 검증한다.
     source import가 없는 React Hook Form·resolver·Zod package를 재도입하지 않는다.
   - 이 개정은 kor-travel-map admin에만 적용한다. PinVi frontend의 별도 D-4 Zod mirror 결정은
     범위 밖이며 변경하지 않는다.
   - admin 지도는 `maplibre-vworld-js`/`maplibre-vworld` npm dependency를 두지 않고,
     `maplibre-vworld-react`의 web/core 모델을 내부 포팅한 MapLibre/VWorld 구현을 쓴다.
   - frontend 작업 후에는 React Doctor를 실행하고 결과를 검토·개선해야 한다.

### 근거

- admin/운영 기능이 커지면 소비자 process 안에 라이브러리로 끼워 넣는 방식은
  배포·장애 격리·DB 소유권이 흐려진다.
- 독립 DB와 OpenAPI는 kor-travel-map의 데이터/운영 책임을 외부 경계와 명확히 나눈다.
- Dagster가 kor-travel-map 내부에 있으면 provider rate limit, 정합성 검사, offline
  upload load, feature update queue를 한 곳에서 제어할 수 있다.
- OpenAPI를 admin UI 기준으로 먼저 만들면 실제 운영 화면이 API 계약을 계속 검증한다.
  외부 연동 API는 이후 필요한 공개 범위에 맞춰 얇게 확장하면 된다.

### 결과 (긍정)

- kor-travel-map 배포, DB migration, provider key, Dagster schedule을 외부와 독립적으로
  운영할 수 있다.
- 외부 소비자는 HTTP/OpenAPI client만 알면 되므로 언어·프로세스·DB 경계가 명확하다.
- admin UI와 외부 소비자가 같은 OpenAPI 기반 계약을 공유하므로 schema drift를 줄인다.
- 지리 범위 기반 업데이트를 queue로 제어할 수 있어 운영자가 문제 구역만 즉시
  재적재할 수 있다.

### 결과 (부정)

- HTTP boundary가 생겨 직렬화/네트워크 비용과 장애 지점이 늘어난다.
- OpenAPI versioning, client generation, backward compatibility 관리가 필요하다.
- 기존 문서의 "함수 직접 호출/공유 DB" 표현을 ADR-045 기준으로 정리해야 한다.
- Docker Compose, Dagster metadata DB, migration 순서까지 운영해야 한다.

### 후속

- `docs/architecture/architecture.md` 큰 그림을 독립 프로그램 모델로 갱신.
- `docs/architecture/debug-ui-package.md`와 `docs/debug-ui-admin-workflows.md`에 standalone,
  OpenAPI, frontend stack, React Doctor, Dagster queue 제어 사양 반영.
- `docs/architecture/dagster-boundary.md`를 kor-travel-map-owned Dagster 모델로 갱신.
- Docker Compose 운영 문서와 admin-first OpenAPI 계약 문서 추가.
