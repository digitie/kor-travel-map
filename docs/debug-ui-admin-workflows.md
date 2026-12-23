# debug-ui-admin-workflows.md - 디버그 UI + Admin 운영 콘솔 구현 사양

본 문서는 `kor-travel-map-admin`를 **디버그 UI이자 admin/운영 콘솔**로 구현하기
위한 상세 사양이다. `docs/architecture/debug-ui-package.md`는 패키지 경계와 라우터 정책의
기준이고, 본 문서는 실제 화면, API, 진행 상태, 검토 흐름을 AI agent가 바로
구현할 수 있도록 풀어 쓴 작업 지시서다.

> **2026-07-17 ADR-064 clean-cut**: Dagster job·provider 운영의 현행 정본은
> `/ops/pipeline`과 `/ops/datasets` 두 화면 및 같은 이름의 REST 그룹이다.
> 이 문서 아래에 남은 `/admin/dagster`, `/ops/providers`, `/ops/import-jobs`,
> `/admin/features/update-requests`, `/admin/provider-refresh-policies`, `/debug/etl`
> 설명은 이전 구현 이력이며 신규 구현 계약이 아니다. public provider read 두 종은
> `/v1/providers`와 `/v1/providers/{provider}/last-sync`로 존치한다.

> **2026-06-11 재점검**: T-218 이후 실제 프론트엔드 17개 경로와 백엔드/OpenAPI를 다시
> 대조한 최신 간극/실시간 판단은
> [`docs/reports/admin-ui-scenario-linkage-recheck-2026-06-11.md`](reports/admin-ui-scenario-linkage-recheck-2026-06-11.md)를
> 우선한다. 이 문서의 오래된 후보 중 일반 `/v1/features/nearby`와 offline upload
> preview/validation/load는 구현됐고, `/admin/providers/*` 직접 run 엔드포인트는 T-207b
> 취소 결정에 따라 `/v1/admin/features/update-requests` `provider_dataset` scope로
> 대체한다.

관련 결정:

- ADR-005 amendment: 운영 인증의 1차 책임은 네트워크 계층에 두고 앱에는 defense-in-depth
  gate를 둔다. admin UI는 login/session과 same-origin BFF 인증을 사용한다.
- ADR-020: 메인 라이브러리와 별도 Python 패키지.
- ADR-031: OpenAPI export drift gate.
- ADR-035: debug UI를 프로덕션 admin/유지보수 UI로도 운영.
- ADR-037: frontend 서버 상태는 TanStack Query, 클라이언트 상태는 Zustand.
- ADR-039: write/bulk/restore 계열 명령은 PostgreSQL advisory lock.
- ADR-045: Docker 독립 프로그램, 독립 DB/Dagster, PinVi OpenAPI 연동.

## 1. 목표

`kor-travel-map-admin`는 ADR-045 이후 단순 보조 UI가 아니라 Docker에서 실행되는
kor-travel-map 독립 프로그램의 admin frontend/backend다. PinVi와는 OpenAPI로
통신하고, 자체 PostgreSQL/PostGIS DB와 자체 Dagster를 가진다.

`kor-travel-map-admin`는 다음 업무를 한 화면 체계에서 처리한다.

1. 모든 `Feature`를 목록/지도에서 확인하고 검색, 필터, 소팅, 페이지 크기 변경을
   지원한다.
2. 운영자가 `Feature`를 수동 추가하고, 기존 feature를 비활성화하거나 영구 삭제할
   수 있다.
3. provider를 강제로 호출해 preview, dry-run, 실제 적재를 수행하고 진행률과 로그를
   확인한다.
4. provider별 상태, cursor, 최근 성공/실패, 다음 실행 시각, 결측/중복 발생량을
   확인한다.
5. provider 적재 중 발생한 중복 후보와 결측/정합성 이슈를 지도 뷰와 테이블 뷰로
   검토하고 처리한다.
6. 오프라인 파일을 업로드해 schema/좌표/주소/중복 검증을 수행하고, 검증/적재 진행률
   확인과 취소를 지원한다.
7. feature 상세 화면에서 원천 payload, 위치, 주변 feature, source link, 파일,
   정합성 이슈, 수동 override를 한 번에 확인한다.
8. OpenAPI로 Dagster feature update request를 만들고, 특정 feature/좌표 반경/시군구
   범위/provider dataset 업데이트를 즉시 실행하거나 큐에 넣는다.
9. 외부 앱 POI/cache target을 고유 key + 좌표로 등록하고, key 기준 주변 feature 조회와
   targeted cache update를 수행한다.

## 2. 비목표와 금지 사항

- 외부 사용자 IAM·역할 체계를 이 패키지에 만들지 않는다. 운영 접근 제어의 1차 책임은
  Cloudflare Tunnel, SSO gateway, IP allowlist, SSH tunnel 등 네트워크 계층에 두되,
  admin UI의 login/session과 same-origin BFF gate는 반드시 유지한다.
- PinVi 사용자용 지도 UI를 만들지 않는다. 본 UI는 개발자/운영자 전용이다.
- 메인 패키지 `kortravelmap`에 FastAPI, Uvicorn, React, Next.js 의존을 추가하지
  않는다.
- provider wrapper, adapter, gateway를 만들지 않는다. `python-*-api` public client와
  typed model을 직접 사용하고, 본 라이브러리는 raw/model -> DTO 변환과 적재만
  담당한다.
- frontend에서 DB에 직접 접근하지 않는다. 모든 접근은 backend REST API를 통한다.
- destructive action을 batch로 먼저 열지 않는다. 비활성화/영구삭제는 단건부터
  구현하고, batch action은 운영 로그와 undo 정책이 정리된 뒤 별도 PR로 확장한다.

## 3. 라우터 prefix 정책

기존 ADR-035 prefix를 따른다.

| Prefix | 용도 | 예 |
|--------|------|----|
| `/debug/...` | 개발자용 provider preview | `/debug/etl/...` |
| `/features/...` | 지도/상세 공통 feature 조회 + service batch read | `/features`, `/features/in-bounds`, `/features/search`, `/features/{feature_id}`, `/features/nearby/by-target`, `POST /features/batch`(ServiceToken) |
| `/admin/...` | 운영자가 데이터를 변경하거나 작업을 실행하는 기능 | `/admin/features`, `/admin/features/update-requests`, `/admin/poi-cache-targets`, `/admin/features/dedup-reviews`, `/admin/features/enrichment-reviews` |
| `/ops/...` | 관측, 로그, 지표, consistency report | `/ops/logs`, `/ops/consistency`, `/ops/metrics` |

기존 구현 주의:

- 현재 `GET /features`는 bbox 기반 지도 목록으로 구현되어 있다. 이 계약을 깨지
  않는다.
- 전역 검색/소팅/페이지네이션용 admin 목록은 `GET /admin/features`로 새로 둔다.
- 새 `/admin/*`, `/ops/*` 라우터는 OpenAPI export를 동반한다.

## 4. Frontend 정보 구조

Frontend 표준 stack:

- Next.js 16 App Router + React 19 + TypeScript.
- TanStack Query: `/features`, `/admin`, `/ops`, `/debug` 서버 상태와 mutation.
- Zustand: map viewport, 지도/테이블 view mode, filter draft, selected feature,
  offline upload wizard 같은 클라이언트 상태.
- generated OpenAPI type + explicit normalization: API 응답 경계.
- controlled React state + `src/lib/form-validation.ts`: 수동 feature 추가, provider 실행,
  offline upload, issue resolve form 상태와 제출 검증.
- TanStack React Table + React Virtual: 운영 목록/검토 화면의 정렬, 선택, row model,
  큰 목록 가상화. 공용 `DataTable`이 기본 표면이다.
- shadcn/ui: Button, Input, Select, Dialog, Sheet, Tabs, Table, Badge, Toast,
  Form, DropdownMenu 등 공통 UI primitive. `Table` primitive는 DataTable의 표시 계층으로만 쓴다.
- MapLibre GL + VWorld style builder: VWorld 지도. `maplibre-vworld` 패키지 dependency는
  두지 않고 `maplibre-vworld-react` web/core 모델을 내부 포팅한다.
- `@kor-travel-map/map-marker-react`: category/maki marker.

Frontend 작업 후에는 `react-doctor` 실행, 결과 검토, 개선 반영이 필수다. 자세한
명령과 완료 기준은 `docs/architecture/openapi-admin-contract.md` §10.

### 4.1 주요 페이지

| Route | 목적 | 기본 API |
|-------|------|----------|
| `/` | 운영 홈. 최근 job, provider 실패, 열린 이슈, dedup pending 요약 | `/ops/metrics`, `/ops/import-jobs`, `/admin/features/dedup-reviews`, `/ops/dagster/summary` |
| `/features` | feature 운영 목록. 지도/테이블 전환 | `/admin/features`, `/features`, `/features/{feature_id}` |
| `/admin/features/new` | 수동 feature 추가 change request | `POST /v1/admin/features`, `/v1/features/nearby`, kor-travel-geo REST v2 |
| `/features/[feature_id]` | 상세, 위치, 원천, 이슈, 조치 | `/v1/features/{feature_id}`, `/v1/admin/features/{feature_id}`, `/v1/features/{feature_id}/weather` |
| `/ops/providers` | provider별 상태 목록 + provider 상세, dataset 상태, sync cursor, refresh policy 편집 (구 `/admin/providers`, `/admin/providers/[provider]`는 별도 frontend 경로로 만들지 않고 `/ops/providers`로 접었다. `/admin/providers/*` REST는 backend-only) | `/ops/providers` |
| `/ops/pipeline` | request/import job root 타임라인, 실행 상세, event, Dagster run, schedule 조작 | `/v1/ops/pipeline/*` |
| `/ops/datasets` | provider/dataset 카탈로그와 최신 실행 상태, 즉시 갱신 | `/v1/ops/datasets`, `/v1/ops/pipeline/requests*` |
| `/admin/features/dedup-reviews` | 중복 후보 검토 | `/admin/features/dedup-reviews`, `/admin/features/dedup-reviews/{review_id}` |
| `/admin/features/enrichment-reviews` | enrichment 후보 검토 | `/admin/features/enrichment-reviews`, `/admin/features/enrichment-reviews/{review_id}` |
| `/admin/issues` | 이슈 있는 feature 지도/테이블 | `/admin/issues/features` |
| `/admin/offline-uploads` | 오프라인 파일 업로드, 검증, 적재 | `/admin/offline-uploads` |
| `/admin/features/update-requests` | 좌표/반경/시군구/provider 기준 업데이트 요청 | `/admin/features/update-requests` |
| `/admin/poi-cache-targets` | 외부 POI/cache target 등록/삭제/정책 관리 | `/admin/poi-cache-targets` |
| `/ops/providers` (refresh policy 편집) | provider별 update 주기/rate limit 정책 (별도 frontend 경로로 만들지 않고 `/ops/providers`로 접었다. `/admin/provider-refresh-policies` REST는 backend-only) | `/admin/provider-refresh-policies` |
| `/admin/settings` | 외부 서비스 API 키 저장/교체/삭제, 외부에 발급한 키의 발급·바꾸기·폐기·사용량 조회, admin 로그인 감사 이벤트 조회 | `/v1/admin/settings`, `/v1/admin/public-api-keys`, `/v1/admin/auth-events` |
| `/` (운영 홈 summary) | feature/source/job/dedup/issue/consistency summary (별도 frontend 경로로 만들지 않고 운영 홈 `/`에서 소비한다. `/ops/metrics` REST는 backend-only) | `/ops/metrics` |
| `/ops/consistency` | consistency report와 issue 큐 | `/ops/consistency/reports`, `/ops/consistency/issues` |
| `/ops/logs` | system/API/job event 로그 | `/ops/system-logs`, `/ops/api-call-logs`, `/ops/import-job-events` |
| `/debug/etl` | provider 변환 preview | 기존 `/debug/etl/*` |

### 4.2 네비게이션 그룹

- **Features**: `/features`, `/features/[feature_id]`, `/admin/features/new`, `/admin/issues`.
- **Providers**: `/ops/providers` (provider 목록 + 상세 + 강제 실행/refresh policy 편집).
- **Pipeline**: `/ops/pipeline`에서 실행·event·Dagster·schedule을 통합하고,
  `/ops/datasets`에서 provider/dataset 상태와 즉시 갱신을 다룬다.
- **Review**: `/admin/features/dedup-reviews`, `/admin/features/enrichment-reviews`, missing data queue, consistency samples.
- **Ops**: `/admin/dagster`, `/admin/settings`, `/ops/logs`, `/ops/consistency`, `/ops/metrics`.
- **Debug**: `/debug/etl`.

### 4.3 현재 구현과 남은 연결부 (2026-06-11)

현재 구현된 admin/frontend 페이지 경로는 `/`, `/features`, `/etl`, `/admin/features`,
`/admin/features/change-requests`, `/admin/issues`, `/admin/features/dedup-reviews`,
`/admin/features/enrichment-reviews`, `/admin/features/update-requests`,
`/admin/poi-cache-targets`, `/admin/offline-uploads`, `/admin/backups`,
`/admin/settings`, `/ops/pipeline`, `/ops/datasets`,
`/ops/providers`, `/ops/consistency`, `/ops/logs`다.

T-221 종료 기준으로 admin UI/UX 시나리오 연결성의 핵심 gap은 닫았다. 후속은 T-222
공개 해수욕장/축제 뷰 API부터 진행한다.

- `WS /v1/ops/live`는 T-221c에서 구현됐다. job/request/upload/run topic을
  snapshot revision signal로 전송하고, frontend는 관련 query를 즉시 invalidate한다.
- `/ops/providers`: T-221d에서 provider/dataset 상세, sync cursor(ops 상세 전용),
  최근 `provider_dataset` update request 링크, refresh policy 편집 UI를 연결했다.
  중복 `/admin/providers/{provider}/datasets/{dataset_key}/runs`는 만들지 않는다.
- `/ops/logs`: T-221e에서 system/API log에 더해 `ops.import_job_events` 전역 stream을
  붙였다. `provider`/`dataset_key`/`job_id`/`level` 필터와 job 상세 링크를 제공한다.
- `/debug/explain`: T-221e 재판정 결과 admin REST/UI로 열지 않는다. raw SQL 입력
  화면은 운영 콘솔 blast radius가 크고, 성능 검증은 통합 테스트 EXPLAIN gate와
  운영 DB read-only 세션/runbook으로 충분하다. 필요해지면 별도 task에서 allowlist
  query catalog 방식으로만 재검토한다.
- `/debug/fixtures`: 별도 REST/UI를 만들지 않는다. 현재 `/debug/etl`의 fixture/live
  변환 preview와 `docs/debug-fixture-workflow.md`의 파일 기반 capture/replay가 정본이다.
  provider별 fixture 저장 자동화가 필요해지면 provider 라이브러리 쪽 fixture 도구와 함께
  별도 task로 연다.

## 5. 공통 UX 규칙

### 5.1 지도와 테이블 전환

Feature 검토 화면은 항상 지도 뷰와 테이블 뷰를 전환할 수 있어야 한다.

- 뷰 전환 상태는 URL query와 Zustand에 동시에 반영한다.
  - 예: `/features?view=map&lifecycle_state=active&publication_state=published&quality_state=valid&kind=place`
  - 예: `/features?view=table&q=국립공원&page_size=100`
- 지도 뷰에서는 현재 지도 중심점과 bbox가 1차 기준이다.
- 테이블 뷰에서는 `name asc`가 기본 정렬이다.
- 테이블 뷰는 검색어, 소팅, 페이지 크기 변경이 즉시 가능해야 한다.
- 같은 필터 상태에서 지도 뷰와 테이블 뷰를 오가도 선택 feature와 검색 조건이
  유지되어야 한다.

### 5.2 페이지 크기

테이블 페이지 크기 옵션:

```
25, 50, 100, 200, 500
```

기본값은 `50`이다. 운영자가 고른 값은 URL query `page_size`와 localStorage에 저장한다.
500을 넘는 대량 다운로드는 UI 목록이 아니라 별도 export job으로 처리한다.

### 5.3 검색/필터/정렬 query 표준

모든 목록 API는 가능한 한 같은 query 이름을 쓴다.

| Query | 의미 |
|-------|------|
| `q` | 이름, 주소, feature_id, source id 부분 검색 |
| `kind` | 반복 가능. `place`, `event`, `notice`, `price`, `weather`, `route`, `area` |
| `category` | 8자리 category code. 반복 가능 |
| `lifecycle_state` | `active`, `retired` |
| `publication_state` | `draft`, `published`, `suppressed` |
| `quality_state` | `valid`, `quarantined` |
| `provider` | canonical provider name |
| `dataset_key` | provider dataset key |
| `issue_type` | 결측/중복/정합성 이슈 타입 |
| `severity` | `info`, `warning`, `error`, `critical` 또는 `OK`, `WARN`, `ERROR` |
| `page_size` | 25, 50, 100, 200, 500 |
| `cursor` | keyset pagination cursor |
| `sort` | 정렬 컬럼 |
| `order` | `asc` 또는 `desc` |

offset pagination은 초기 구현에서는 허용할 수 있으나 MOIS bulk 이후 큰 테이블에서는
느려진다. 최종 목표는 keyset cursor다.

### 5.4 공통 상태 표시

목록과 상세에는 다음 badge를 공통으로 노출한다.

- `lifecycle_state`: active, retired.
- `publication_state`: draft, published, suppressed.
- `quality_state`: valid, quarantined.
- `kind`: place, event, notice, price, weather, route, area.
- `provider`: primary source provider.
- `issues`: duplicate pending, missing coordinate, missing address, consistency
  warning, provider failed, manual override.
- `updated_at`: 마지막 갱신 시각, KST 표시.
- `last_updated_at`: API 응답에 항상 포함하는 KST aware 최신 갱신 시각.

목록 API는 `feature.detail` JSONB, source raw payload, file payload를 반환하지 않는다.
이 값은 `GET /features/{feature_id}` 같은 상세 API에서만 반환한다.

## 6. Feature 운영 목록

### 6.1 Backend API

#### `GET /admin/features`

전역 feature 검색, 필터, 정렬, 페이지네이션.

Query:

| 이름 | 타입 | 기본값 | 설명 |
|------|------|--------|------|
| `q` | string | 없음 | `name`, 주소 JSON, `feature_id`, source id 검색 |
| `kind` | string[] | 전체 | feature kind 반복 파라미터 |
| `category` | string[] | 전체 | category code 반복 파라미터 |
| `lifecycle_state` | string[] | 전체 | lifecycle 반복 파라미터 |
| `publication_state` | string[] | 전체 | publication 반복 파라미터 |
| `quality_state` | string[] | 전체 | quality 반복 파라미터 |
| `provider` | string[] | 전체 | primary source provider |
| `dataset_key` | string[] | 전체 | source dataset |
| `has_coord` | boolean | 없음 | 좌표 보유 여부 |
| `has_issue` | boolean | 없음 | 열린 이슈 보유 여부 |
| `issue_type` | string[] | 전체 | 이슈 타입 |
| `updated_from` | datetime | 없음 | KST aware |
| `updated_to` | datetime | 없음 | KST aware |
| `page_size` | int | 50 | 25/50/100/200/500 |
| `cursor` | string | 없음 | keyset cursor |
| `sort` | string | `name` | `name`, `updated_at`, `created_at`, `kind`, `provider`, `issue_count` |
| `order` | string | `asc` | `asc`, `desc` |

응답:

```json
{
  "data": {
    "items": [
      {
        "feature_id": "f_1111010100_p_abcd1234...",
        "kind": "place",
        "name": "광화문",
        "category": "01070300",
        "lifecycle_state": "active",
        "publication_state": "published",
        "quality_state": "valid",
        "lon": 126.9769,
        "lat": 37.5759,
        "address_label": "서울특별시 종로구 ...",
        "primary_provider": "python-krheritage-api",
        "primary_dataset_key": "krheritage_heritage_features",
        "issue_count": 0,
        "issues": [],
        "updated_at": "2026-06-01T10:12:00+09:00"
      }
    ],
    "next_cursor": "opaque-cursor-or-null"
  },
  "meta": {
    "count": 50,
    "page_size": 50,
    "sort": "name",
    "order": "asc",
    "duration_ms": 18
  }
}
```

정렬 규칙:

- `sort=name&order=asc`는 한글 이름순을 기본으로 한다.
- 같은 이름이면 `feature_id asc`로 tie-break한다.
- `sort=updated_at`은 `updated_at, feature_id` keyset을 쓴다.
- `sort=issue_count`는 열린 이슈 수 desc가 기본이다.

검색 규칙:

- `q`는 빈 문자열이면 무시한다.
- 한글/영문 NFKC 정규화 후 검색한다.
- 이름 검색은 `pg_trgm` 인덱스를 활용한다.
- 주소 검색은 초기에는 JSONB text cast + trigram 또는 별도 generated column 중
  구현 난이도 낮은 방식을 선택하되, EXPLAIN에서 seq scan이 나오면 별도 인덱스
  설계를 추가한다.

### 6.2 Frontend 테이블

필수 컬럼:

- 이름
- kind
- category 표시명
- status
- 주소 요약
- primary provider
- issue badge
- updated_at
- actions

테이블 row click:

- 기본 동작은 `/features/{feature_id}` 상세로 이동.
- `Ctrl`/`Cmd` click은 새 탭 허용.

Row actions:

- 상세 보기
- 지도에서 보기
- 비활성화
- 영구 삭제

비활성화/영구 삭제 버튼은 row hover만으로 숨기지 말고 actions 메뉴에 둔다. 실수 클릭을
막기 위해 destructive action은 확인 모달을 반드시 거친다.

## 7. Feature 지도 목록

### 7.1 기존 `GET /features`

현재 구현된 bbox 목록 API는 지도 뷰의 기본 데이터 소스다.

필수 query:

- `min_lon`
- `min_lat`
- `max_lon`
- `max_lat`

선택 query:

- `kind` 반복 파라미터
- `limit`
- 후속 확장: `lifecycle_state`, `publication_state`, `quality_state`, `category`, `issue_type`

지도 뷰는 bbox 이동/zoom 변화 시 TanStack Query로 refetch한다. frontend는 좌표를
소수 4자리 정도로 양자화해 지나친 refetch를 줄인다.

### 7.2 `GET /features/nearby` (후속)

중심점 주변 feature 조회. feature 상세 검토와 지도 중심 주변 목록에서 사용할 수 있는
후속 설계다. 2026-06-03 현재 REST 구현은 없고, 구현된 주변 조회는 외부 POI/cache
target 기준 `GET /features/nearby/by-target`이다.

Query:

| 이름 | 타입 | 기본값 | 설명 |
|------|------|--------|------|
| `lon` | number | 필수 | WGS84 longitude |
| `lat` | number | 필수 | WGS84 latitude |
| `radius_m` | int | 500 | 50, 100, 250, 500, 1000, 3000 |
| `kind` | string[] | 전체 | 반복 가능 |
| `exclude_feature_id` | string | 없음 | 현재 feature 제외 |
| `limit` | int | 200 | 최대 500 |
| `sort` | string | `distance` | `distance`, `name`, `updated_at` |

성능 규칙:

- 입력 좌표는 CTE에서 한 번만 `ST_Transform`한다.
- 술어는 `feature.features.coord_5179`에 대해 `ST_DWithin`을 사용한다.
- `ST_Transform(feature.features.coord, ...)`를 술어 안에 넣지 않는다.

## 8. Feature 수동 추가

### 8.1 화면

Route: `/admin/features/new`

폼 섹션:

1. 기본 정보
   - kind
   - name
   - category
   - lifecycle/publication/quality: 기본 `active`/`published`/`valid`, 운영자가 각 축을 독립 제어
2. 위치
   - lon/lat 직접 입력
   - 지도 클릭으로 좌표 지정
   - 주소 입력 후 geocode
   - 좌표 입력 후 reverse geocode
3. 주소
   - `Address` DTO 필드
   - 법정동코드, 시도/시군구 code 자동 보강
4. 상세
   - kind별 detail form
   - `PlaceDetail`, `EventDetail`, `NoticeDetail`, `RouteDetail`, `AreaDetail`
5. 출처
   - provider는 항상 `manual`
   - operator memo
   - 원천 URL 또는 참고 메모

### 8.2 Backend API

#### `POST /admin/features`

수동 feature 생성.

요청:

```json
{
  "kind": "place",
  "name": "수동 등록 장소",
  "category": "01070300",
  "lifecycle_state": "active",
  "publication_state": "published",
  "quality_state": "valid",
  "coord": {"lon": 126.978, "lat": 37.5665},
  "address": {},
  "detail": {},
  "urls": {},
  "operator": "local-admin",
  "reason": "현장 확인 후 수동 등록",
  "source_note": "운영자 입력"
}
```

처리 규칙:

- `provider='manual'`, `dataset_key='manual_features'`인 `SourceRecord`를 생성한다.
- `source_entity_type='manual_feature'`.
- `source_entity_id`는 서버가 생성한 UUID를 사용한다.
- `make_feature_id(...)`를 사용한다. raw string concat 금지.
- `bjd_code`가 있으면 feature_id bucket에 사용하고, 없으면 `global` fallback을
  허용하되 좌표가 있으면 reverse 결과 bjd 결측 시 `reverse_geocode_failed`,
  좌표·주소가 모두 없으면 `missing_address` issue를 남긴다.
- detail은 자유 dict가 아니라 kind별 Pydantic detail 모델 검증을 반드시 통과해야 한다.
- `SourceLink.source_role='primary'`, `match_method='manual'`, `confidence=100`.
- 생성 직후 중복 후보 검색을 실행하고 후보가 있으면 `ops.dedup_review_queue`에
  넣는다.

응답:

```json
{
  "data": {
    "feature_id": "f_1111010100_p_...",
    "dedup_candidates": 2,
    "issues": ["reverse_geocode_failed"]
  },
  "meta": {"duration_ms": 42}
}
```

검증 실패:

- 422: DTO validation error.
- 409: 동일 manual source key 또는 feature_id 충돌.

## 9. Feature 비활성화와 영구 삭제

### 9.1 상태 전이

`PATCH /admin/features/{feature_id}/state`는 strong `If-Match`와 `reason_code`를 요구한다.
`action='patch'`는 publication/quality 중 하나 이상을 원자적으로 바꾸고, `action='retire'`는
lifecycle을 retired와 publication을 suppressed로 전환한다. retire는 provider 재활성을 막는 typed
`lifecycle_state='retired'` override를 같은 transaction에 남긴다.

재활성은 `POST /admin/features/{feature_id}/state/reactivate` 전용 command다. 현재 dataset·source
entity·current source record 증거와 strong `If-Match`를 요구하며, 성공 시 retired override를 원자적으로
해제한다. 상세 화면은 `GET /admin/features/{feature_id}/state/transitions`의 append-only timeline을
독립적으로 표시한다.

### 9.2 사용자 요청 soft delete

#### `DELETE /admin/features/{feature_id}`

`DELETE /admin/features/{feature_id}`는 영구 삭제가 아니라 사용자 요청 soft delete다.
대상 kind는 `place`, `event`만 허용한다. 처리 모드는
`KOR_TRAVEL_MAP_API_FEATURE_CHANGE_REVIEW_MODE`에 따라 `require_review`면 pending,
`immediate`면 같은 transaction에서 applied가 된다.

구현 상태(T-215a): backend 구현 완료. admin UI queue 화면과 approve/reject workflow는
T-215b 후속이다. hard delete는 별도 audit log 설계 후 후속으로만 다룬다.

UI는 실수 방지를 위해 삭제 사유와 `feature_id` 확인을 요구한다. `require_review` 모드에서는
삭제 요청이 승인되기 전까지 지도/목록 effective row는 바뀌지 않는다.

요청 body:

```json
{
  "operator": "local-admin",
  "reason": "사용자 삭제 요청 승인"
}
```

처리 규칙:

- 요청은 `ops.feature_change_requests(action='delete')`에 저장된다.
- 적용 시 상태 command가 lifecycle을 retired, publication을 suppressed로 전환하고,
  immutable user-request receipt와 typed feature snapshot을 남긴다.
- provider 재적재와 snapshot 누락 정리는 이 row를 되살리지 않는다.
- `provider_sync.source_records`, `source_links`, `feature_files`는 hard delete하지 않는다.

스키마 gap:

- hard delete용 일반 admin audit log는 아직 없다. destructive action 구현 전
  `ops.admin_audit_log` 추가가 권장된다.

## 10. Feature 상세

Route: `/features/[feature_id]`

### 10.1 필수 섹션

1. Header
   - name, feature_id, kind, category, lifecycle/publication/quality badge, primary provider, updated_at.
2. 위치
   - MapLibre GL + VWorld 지도.
   - 선택 feature marker.
   - 주변 feature marker.
   - 좌표 없음이면 "좌표 없음" 상태와 주소/geocode action.
3. 상세 데이터
   - kind별 detail JSON을 읽기 좋은 form/table로 표시.
   - raw JSON toggle 제공.
4. 주소
   - `Address` DTO 직렬화 결과.
   - legal/admin dong code.
   - kor-travel-geo REST v2 reverse/geocode 재검증 버튼.
   - provider 원천 주소와 좌표 기준 kor-travel-geo 주소 비교 결과.
   - `AddressMatchReport`(`match_level`, provider_address, normalized_address,
     distance_m, notes).
   - 주소/좌표 불일치가 있으면 "주소 검토 필요" badge와 issue action.
5. 원천
   - source links.
   - source records.
   - raw payload hash.
   - fetched/imported time.
6. 파일
   - primary/thumbnail/gallery.
   - RustFS object key, public_url, checksum, dimensions.
7. 이슈
   - 열린 missing/consistency/dedup issue.
   - 처리 action.
8. 변경/운영 이력
   - manual override.
   - 상태 전이 및 delete audit.
   - provider job references.

### 10.2 주변 feature 검토

상세 화면에는 "주변 feature" 패널을 둔다.

지도 뷰:

- 중심점은 현재 feature 좌표다.
- 기본 반경은 500m.
- 반경 옵션: 50m, 100m, 250m, 500m, 1000m, 3000m.
- marker 색상:
  - 현재 feature: 강조색.
  - 중복 후보: warning 색.
  - 이슈 보유: error 색.
  - 일반 주변 feature: category marker color.

테이블 뷰:

- 기본 정렬은 `name asc`.
- 검색 가능.
- sort: `name`, `distance`, `kind`, `category`, `provider`, `updated_at`.
- row action: 상세 열기, dedup 후보로 추가, keep separate 표시.

## 11. Provider 상태와 refresh policy

### 11.1 Provider 목록/상세

Route: `/ops/providers`

#### `GET /ops/providers`

provider×dataset별 sync state와 refresh policy 요약.

응답 item:

```json
{
  "provider": "python-mois-api",
  "dataset_key": "mois_license_features_bulk",
  "sync_scope": "default",
  "status": "active",
  "last_success_at": "2026-06-01T02:10:00+09:00",
  "last_failure_at": "2026-06-01T04:11:00+09:00",
  "consecutive_failures": 2,
  "next_run_after": "2026-06-02T02:00:00+09:00",
  "refresh_policy": {
    "source_kind": "openapi",
    "targeted_policy": "allow_targeted",
    "min_interval_seconds": 60,
    "max_requests_per_minute": 60,
    "max_concurrent": 1
  }
}
```

`GET /providers` 사용자 표면은 cursor를 숨긴다. `GET /ops/providers/{provider}`는
운영 상세 표면이므로 dataset별 `sync_states[].cursor`, refresh policy, 최근
`provider_dataset` update request summary와 관련 link를 포함한다.

### 11.2 Provider refresh policy

Route: `/admin/provider-refresh-policies`

#### `GET /admin/provider-refresh-policies`

provider/dataset별 policy 목록. query `provider`, `enabled`, `limit`을 지원한다.

#### `GET /admin/provider-refresh-policies/{provider}/{dataset_key}`

단건 policy 조회. 없으면 404.

#### `PUT /admin/provider-refresh-policies/{provider}/{dataset_key}`

full upsert. `system_interval_seconds`/`optimal_interval_seconds`는
`min_interval_seconds`와 선언된 request/min/hour/day rate-limit floor보다 짧을 수 없다.

통합 화면의 canonical `PUT /ops/datasets/refresh-policy`는 body에 필수 nullable
`expected_revision`을 받는다. 정책이 없을 때만 `null`로 생성하고, 기존 정책은 조회 응답의
양수 10진 문자열 `revision`과 일치할 때만 갱신해 DB BIGINT revision을 원자적으로 1 올린다.
stale/create-update 종류 불일치는 write 없이 `409
PROVIDER_REFRESH_POLICY_REVISION_CONFLICT`와 현재 record/revision을 반환한다. UI는
`draftBaseRevision`과 `latestObservedRevision`을 분리하고 base/local/latest 3-way 비교 뒤
서버 값 폐기 또는 local 변경 재적용을 운영자가 명시적으로 선택하게 한다.
조정 전에는 저장 UI와 submit을 모두 막고, policy/history 탭 및 browser Back/Forward에서도
policy panel을 mount한 채 초안·base·conflict를 유지한다. concurrent create로 서버 행이
먼저 생겼다면 `source_kind`는 서버 불변값을 사용하고 local 선택을 replay하지 않는다.
revision/source_kind conflict와 BIGINT revision 소진은 모두 현재 record/revision이 있는
typed `409`이며 `9007199254740993` 이상의 revision도 10진 문자열로 손실 없이 처리한다.

### 11.3 Provider dataset 갱신 요청

중복 실행 endpoint인 `POST /admin/providers/{provider}/datasets/{dataset_key}/runs`는
구현하지 않는다. provider/dataset 직접 갱신은 feature update request의
`provider_dataset` scope를 사용한다.

```json
{
  "scope": {
    "type": "provider_dataset",
    "provider": "python-mois-api",
    "dataset_key": "mois_license_features_bulk",
    "sync_scope": "kr"
  },
  "providers": ["python-mois-api"],
  "dataset_keys": ["mois_license_features_bulk"],
  "run_mode": "queued",
  "operator": "local-admin",
  "reason": "provider dataset refresh"
}
```

처리 규칙:

- 응답은 `FeatureUpdateRequestRecord` envelope다.
- 생성된 request의 `job_id`는
  `/ops/pipeline?execution=import_job:{job_id}`에서 진행 상태를 본다.
- request 상세는 `/admin/features/update-requests/{request_id}`에서 확인한다.
- 같은 scope 동시 실행은 feature update request의 advisory lock과 queue 처리 규칙을 따른다.
- provider client 호출은 provider 라이브러리 public API를 직접 사용한다.

## 12. Import job 진행 상태

### 12.1 Job 상태

`ops.import_jobs.status` 값:

- `queued`
- `running`
- `done`
- `failed`
- `cancelled`

권장 단계(`current_stage`):

1. `queued`
2. `acquiring_lock`
3. `fetching`
4. `normalizing`
5. `validating`
6. `geocoding`
7. `dedup_scoring`
8. `loading`
9. `consistency_check`
10. `finalizing`
11. `done`

`progress`는 0-100 정수다. provider total count를 알 수 없으면 단계별 가중치를
사용한다.

권장 가중치:

| 단계 | 가중치 |
|------|--------|
| acquiring_lock | 2 |
| fetching | 30 |
| normalizing | 15 |
| validating | 15 |
| geocoding | 10 |
| dedup_scoring | 10 |
| loading | 15 |
| consistency_check | 3 |

### 12.2 Job 목록

#### `GET /v1/ops/pipeline/executions`

Query:

- `kind`
- `status`
- `provider`
- `dataset_key`
- `sync_scope`
- `load_batch_id`
- `parent_job_id`
- `created_from`
- `created_to`
- `page_size`
- `cursor`

request와 import job hierarchy를 canonical root로 접은 목록이다. 기본 정렬은
`created_at DESC, id DESC, kind DESC`이고 keyset cursor를 쓴다.
`load_batch_id`와 `parent_job_id`는 대표 작업 하나가 아니라 root의 전체 component
membership에서 판정하며 cursor와 `LIMIT`보다 먼저 적용한다. UI의
`/ops/pipeline?load_batch_id=...` 링크는 이 서버 query로 전달한다.

### 12.3 Job 상세

#### `GET /v1/ops/import-jobs/{job_id}`의 canonical 링크 계약

응답:

```json
{
  "data": {
    "job_id": "c2ef3a84-...",
    "kind": "provider_import",
    "load_batch_id": "35e8999f-...",
    "parent_job_id": "6aeff02d-...",
    "status": "running",
    "progress": 37,
    "current_stage": "fetching",
    "payload": {"provider": "python-mois-api", "dataset_key": "mois_license_features_bulk"},
    "source_checksum": null,
    "status_url": "/v1/ops/pipeline/executions/import_job/c2ef3a84-...",
    "links": [
      {"rel": "events", "href": "/v1/ops/pipeline/events?job_id=c2ef3a84-..."},
      {"rel": "load_batch", "href": "/v1/ops/pipeline/executions?load_batch_id=35e8999f-..."},
      {"rel": "dagster_run", "href": "/v1/ops/pipeline/dagster-runs/run-1"}
    ],
    "started_at": "2026-06-01T10:00:00+09:00",
    "heartbeat_at": "2026-06-01T10:04:11+09:00",
    "finished_at": null,
    "error_message": null
  }
}
```

`status_url`과 HATEOAS `href`는 모두 REST API canonical URL이다. UI 이동용
`EntityLink`만 `/ops/pipeline?...`을 만든다. Dagster 링크는 typed
`ops.import_jobs.dagster_run_id`를 우선하며 payload의 충돌 값은 무시하고, run ID는
path segment로 percent-encode한다. 실행 상세는
`GET /v1/ops/pipeline/executions/{kind}/{execution_id}`, event는
`GET /v1/ops/pipeline/events?job_id=...`에서 확인한다.

### 12.4 진행 상태 업데이트 방식

기본 구현(T-221c):

- `WS /v1/ops/live`가 `import_jobs`, `import_job:{job_id}`,
  `import_job_events:{job_id}`, `feature_update_requests`, `offline_uploads`,
  `dagster_runs` topic을 다중화한다.
- server는 DB trigger 없이 topic snapshot revision을 polling하고, 변경된 topic만
  `snapshot`/`update` frame으로 전송한다.
- frontend는 WebSocket payload를 화면 source of truth로 저장하지 않고,
  TanStack Query invalidate signal로만 사용한다. aggregate topic은 실행/event의
  `live` 첫 페이지와 현재 선택한 실행 또는 Dagster run 상세만 무효화하며, cursor로
  조사 중인 `paged` query는 유지한다.
- 기존 `GET /ops/import-jobs*` polling은 WebSocket이 막힌 환경의 fallback으로 유지한다.
- `status`가 terminal(`done`, `failed`, `cancelled`)이면 polling을 멈춘다.
- `/ops/pipeline` 상세 패널은 root와 대표 작업, parent/batch/request/upload/Dagster
  연결, event timeline, cancel form을 한 화면에서 제공한다.

### 12.5 취소

#### `POST /v1/ops/pipeline/executions/{import_job|update_request}/{execution_id}/cancel`

요청:

```json
{
  "operator": "local-admin",
  "reason": "잘못된 scope로 실행"
}
```

queued/running job만 best-effort로 `cancelled` 전이한다. 이미 terminal 상태면 `409`를
반환한다. 현재 구현은 DB 상태 전이와 event 기록이며, 이미 실행 중인 외부 프로세스를
강제 종료하지 못할 수 있다.

처리 규칙:

- `queued` job은 즉시 `cancelled`.
- `running` job은 cooperative cancel이다.
- runner는 stage boundary와 row batch boundary마다 cancel flag를 확인한다.
- 이미 DB에 commit된 row는 자동 rollback되지 않는다. 취소 응답과 job summary에
  partial load 여부를 표시한다.
- cancellation flag는 schema 추가 전에는 `payload.cancel_requested_at`에 저장할 수
  있으나, 정식 구현 전 `ops.import_jobs.cancel_requested_at`,
  `cancel_requested_by`, `cancel_reason` 컬럼 추가를 권장한다.

## 13. 운영 로그 확인

### 13.1 Backend API

#### `GET /ops/import-job-events`

import job event stream을 provider/API/job 실패 확인용으로 조회한다. system/API 호출 로그는
각각 `GET /ops/system-logs`, `GET /ops/api-call-logs`에서 조회하고, admin UI는
`/ops/logs` 한 화면의 탭으로 묶는다.

Query:

- `provider`
- `dataset_key`
- `job_id`
- `feature_id`
- `severity`
- `error_code`
- `from`
- `to`
- `q`
- `page_size`
- `cursor`

응답 item:

```json
{
  "log_id": "opaque",
  "occurred_at": "2026-06-01T10:04:00+09:00",
  "severity": "error",
  "provider": "python-mois-api",
  "dataset_key": "mois_license_features_bulk",
  "job_id": "c2ef3a84-...",
  "feature_id": null,
  "stage": "fetching",
  "error_code": "PROVIDER_TIMEOUT",
  "message": "MOIS API timeout",
  "details": {"page": 42, "retry": 3}
}
```

스키마 gap:

- 현재 `ops.api_call_log`는 provider API 호출 로그만 담기 좋고, job stage별 이벤트에는
  부족하다.
- T-221b에서 `ops.import_job_events`를 추가했다:

```sql
CREATE TABLE ops.import_job_events (
  event_id UUID PRIMARY KEY DEFAULT x_extension.gen_random_uuid(),
  job_id UUID NOT NULL REFERENCES ops.import_jobs(job_id) ON DELETE CASCADE,
  provider TEXT,
  dataset_key TEXT,
  sync_scope TEXT,
  feature_id TEXT,
  stage TEXT,
  level TEXT NOT NULL, -- debug, info, warning, error, critical
  code TEXT,
  message TEXT NOT NULL,
  payload JSONB NOT NULL DEFAULT '{}'::jsonb,
  quarantined_at TIMESTAMPTZ,
  occurred_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_import_job_events_time
  ON ops.import_job_events (occurred_at DESC, event_id DESC)
  WHERE quarantined_at IS NULL;
CREATE INDEX idx_import_job_events_job_time
  ON ops.import_job_events (job_id, occurred_at DESC, event_id DESC)
  WHERE quarantined_at IS NULL;
CREATE INDEX idx_import_job_events_provider_time
  ON ops.import_job_events (provider, occurred_at DESC, event_id DESC)
  WHERE provider IS NOT NULL AND quarantined_at IS NULL;
CREATE INDEX idx_import_job_events_provider_dataset_time
  ON ops.import_job_events (
    provider, dataset_key, occurred_at DESC, event_id DESC
  )
  WHERE provider IS NOT NULL
    AND dataset_key IS NOT NULL
    AND quarantined_at IS NULL;
CREATE INDEX idx_import_job_events_level_time
  ON ops.import_job_events (level, occurred_at DESC, event_id DESC)
  WHERE quarantined_at IS NULL;
CREATE INDEX idx_import_job_events_provider_dataset_scope_time
  ON ops.import_job_events (
    provider, dataset_key, sync_scope, occurred_at DESC, event_id DESC
  )
  WHERE provider IS NOT NULL
    AND dataset_key IS NOT NULL
    AND sync_scope IS NOT NULL
    AND quarantined_at IS NULL;

-- 457: 0052 singleton을 slot 행 집합으로 대체. reader는 SUM(revision).
CREATE TABLE ops.import_job_event_clock_slots (
  slot_id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  revision BIGINT NOT NULL DEFAULT 0 CHECK (revision >= 0),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
```

0052 migration은 격리 component의 기존 event에 parent와 같은 `quarantined_at`을 backfill한다.
이 marker는 migration 전용 불변값이며 REST와 `/ops/live`는 parent를 join하지 않고 event의
`quarantined_at IS NULL`을 직접 적용한다. `/ops/live` revision은 전역 최신 1건 또는 job별 최근
5건과 `event_clock_revision`(slot 합)으로 계산하고 exact 전체 건수를 polling마다 다시 세지
않는다. event DML의 AFTER STATEMENT에서 다른 transaction이 잡지 않은 slot 하나를 한 번 증가시켜
late commit도 누락하지 않으며(긴 transaction이 다른 event 기록을 기다리게 하지 않는다, 457)
`updated_at`은 진단용이고 변경 판정 정본은 합이다. Slot은 event AFTER trigger 안의 증가 외 직접
INSERT/UPDATE/DELETE/TRUNCATE를 거부한다. Event TRUNCATE도 AFTER STATEMENT
clock 증가를 거치므로 bulk cleanup이 invalidation을 우회하지 않는다.

0057은 canonical update event에 owner의 typed `provider`/`dataset_key`/`sync_scope`를 고정한다.
dataset key는 provider namespace에 속하므로 dataset-only event 조회와 단독 인덱스는 제거하고,
provider+dataset 또는 exact-scope 인덱스만 사용한다.

## 14. 중복 후보 검토

### 14.1 Backend API

#### `GET /admin/features/dedup-reviews`

Query:

- `status`: 기본 `pending`
- `provider`
- `dataset_key`
- `kind`
- `category`
- `min_score`
- `max_score`
- `q`
- `bbox`
- `page_size`
- `cursor`
- `sort`: 기본 `total_score`
- `order`: 기본 `desc`

응답 item:

```json
{
  "review_id": "uuid",
  "status": "pending",
  "total_score": 87.2,
  "name_score": 91.0,
  "spatial_score": 82.0,
  "category_score": 100.0,
  "feature_a": {
    "feature_id": "f_...",
    "name": "같은 장소 A",
    "lon": 126.9,
    "lat": 37.5,
    "provider": "python-mois-api"
  },
  "feature_b": {
    "feature_id": "f_...",
    "name": "같은 장소 B",
    "lon": 126.9001,
    "lat": 37.5001,
    "provider": "python-datagokr-api"
  },
  "distance_m": 12.4,
  "created_at": "2026-06-01T11:00:00+09:00"
}
```

#### `PATCH /admin/features/dedup-reviews/{review_id}`

요청:

```json
{
  "decision": "merged",
  "master_feature_id": "f_master...",
  "decision_reason": "동일 장소로 확인",
  "reviewed_by": "local-admin"
}
```

`decision`:

- `accepted`: 중복으로 판단했으나 merge는 아직 하지 않음.
- `rejected`: 중복 아님.
- `merged`: master로 병합 완료.
- `ignored`: 현재는 판단하지 않음. 다시 열 수 있어야 한다.

처리 규칙:

- `merged`는 `feature_merge_history`를 남긴다.
- 병합 구현 전에는 `accepted`까지만 먼저 열어도 된다. 이 경우 UI에서 "merge
  pending"으로 표시한다.
- 병합은 destructive 성격이 있으므로 ADR-039 mutex `dedup-merge:{feature_id}`를
  적용한다.

### 14.2 UI

Dedup review는 split view가 기본이다.

- 좌측: 후보 목록.
- 우측: 두 feature 비교.
- 지도: 두 좌표와 거리 line.
- 상세 비교: name, category, address, phones, urls, provider, raw source.
- action: keep separate, duplicate accepted, merge into A, merge into B, ignore.

Keyboard shortcut은 후속으로만 추가한다. 초기 구현은 버튼 기반으로 충분하다.

## 15. 결측치와 정합성 이슈 처리

### 15.1 이슈 타입

Provider 적재와 consistency check는 다음 issue type을 생성하거나 집계한다.

| issue_type | 설명 | 일반 처리 |
|------------|------|-----------|
| `missing_coordinate` | 지도 표시 좌표 없음 | geocode, manual coord 입력, ignored |
| `missing_address` | 주소 없음 또는 kor-travel-geo 정규화 실패 | geocode/reverse 재시도, manual address 입력 |
| `missing_bjd_code` | 법정동코드 없음 | kor-travel-geo 보강, manual code 입력 |
| `provider_address_mismatch` | provider 주소와 좌표 기준 kor-travel-geo 주소가 서로 다른 장소로 보임 | 지도 비교, 좌표/주소 수정, source ignored |
| `provider_address_partial_match` | 시군구/읍면동은 맞지만 상세 주소가 불완전하거나 다름 | kor-travel-geo 결과 채택, manual address 보정 |
| `geocode_failed` | 주소 문자열로 좌표를 찾지 못함 | 주소 수정 후 geocode 재시도, manual coord |
| `reverse_geocode_failed` | 좌표로 주소를 찾지 못함 | 좌표 수정 후 reverse 재시도, manual address |
| `missing_category` | category 결정 실패 | category 선택 |
| `invalid_coordinate` | 한국 bbox 밖 또는 좌표 순서 의심 | 좌표 수정, source ignored |
| `detail_validation_error` | kind별 detail DTO 검증 실패 | provider 변환 수정 또는 source ignored |
| `duplicate_pending` | dedup review pending | dedup 처리 |
| `orphan_source_record` | source record가 feature와 연결되지 않음 | 재적재 또는 ignored |
| `provider_fetch_failed` | provider 호출 실패 | 재시도, key/limit 확인 |
| `file_validation_failed` | offline/file source 검증 실패 | 파일 수정 후 재업로드 |
| `stale_provider_sync` | sync가 오래 멈춤 | provider 강제 실행 |

> producer 상태(F-02 구현, 2026-06-16): `reverse_geocode_failed`는 주소 검증기
> (validation.py)가 **좌표-있음+bjd-없음**(reverse 호출이 bjd를 못 냄) 케이스에서 발행한다.
> `geocode_failed`(forward, 주소→좌표)는 적재 경로에 forward-geocode가 없어 아직 미발행
> (정의만 존재) — forward-geocode 경로가 생기면 연결한다.

### 15.2 Backend API

#### `GET /admin/issues/features`

이슈가 있는 feature만 모아서 조회한다. 지도/테이블 양쪽에서 사용한다.

Query:

- `issue_type`
- `severity`
- `provider`
- `dataset_key`
- `kind`
- `category`
- `status`
- `bbox` 또는 `min_lon/min_lat/max_lon/max_lat`
- `q`
- `view_mode`: `map` 또는 `table`
- `page_size`
- `cursor`
- `sort`
- `order`

기본 정렬:

- 지도 뷰: severity desc, distance asc 또는 updated_at desc.
- 테이블 뷰: `name asc`.

응답 item은 feature summary와 issue summary를 함께 반환한다.

#### `PATCH /admin/issues/{issue_key}`

결측/정합성 이슈 처리. 주소/좌표 이슈는 kor-travel-geo 재시도와 수동 override를 모두
지원해야 한다.

요청 예:

```json
{
  "action": "resolve",
  "resolution": {
    "field_path": "coord",
    "value": {"lon": 126.978, "lat": 37.5665}
  },
  "operator": "local-admin",
  "reason": "지도에서 수동 확인"
}
```

`action`:

- `resolve`
- `ignore`
- `reopen`
- `retry_geocode`
- `retry_reverse_geocode`
- `apply_kor_travel_geo_address`
- `manual_override`

> `acknowledge`는 미구현이다. status `acknowledged`로 가는 transition이 없어 action
> 목록에서 제외한다. 필요해지면 별도 task에서 status 전이와 함께 추가한다.

주소/좌표 이슈 resolution 예:

```json
{
  "action": "manual_override",
  "resolution": {
    "field_path": "address",
    "value": {
      "road": "서울특별시 종로구 세종대로 172",
      "legal": "서울특별시 종로구 세종로 1-68",
      "bjd_code": "1111011900",
      "sigungu_code": "11110",
      "sido_code": "11"
    },
    "coord": {"lon": 126.9769, "lat": 37.5759},
    "prevent_provider_overwrite": true
  },
  "operator": "local-admin",
  "reason": "provider 주소와 좌표가 충돌하여 지도에서 수동 확인"
}
```

`apply_kor_travel_geo_address`는 좌표 기준 kor-travel-geo reverse 결과를 그대로 정본으로
채택한다. `manual_override`는 `ops.feature_overrides`에 field_path `address`,
`coord`, `legal_dong_code` 등을 기록하고, provider 재적재가 이 값을 덮어쓰지 않게
D-8의 `prevent_provider_reactivation`/override 정책을 따른다.

스키마 주의:

- 현재 구현된 `ops.feature_consistency_reports`는 batch 집계 테이블이다.
- "이슈 1건 = 1행" 운영 큐가 필요하면 `ops.data_integrity_violations`를 실제
  마이그레이션으로 도입해야 한다. `docs/architecture/data-model.md §9.5`가 계획 스키마다.

### 15.3 UI

Route: `/admin/issues`

지도 뷰:

- 이슈 보유 feature만 표시한다.
- severity별 marker 강조:
  - critical/error: 빨강
  - warning: 주황
  - info: 회색
- marker 클릭 시 issue detail panel을 연다.
- 결측 좌표 feature는 지도에 직접 표시할 수 없으므로 별도 "좌표 없음" side list에
  노출한다.

테이블 뷰:

- 기본 이름순.
- 검색/소팅/페이지 크기 변경 가능.
- action column:
  - 상세
  - 지도에서 보기
  - 좌표/주소 보강
  - ignored 처리
  - provider 재실행

## 16. 오프라인 파일 업로드와 검증

### 16.1 목적

외부 API가 막혔거나 대량 원천 파일을 수동 확보한 경우, 운영자가 파일을 업로드해
provider 변환/검증/적재 파이프라인을 같은 방식으로 실행한다.

### 16.2 지원 파일 형식

현재 구현(T-208i):

- JSON
- JSONL
- CSV
- TSV

후속:

- GeoJSON
- ZIP 압축 Shapefile

Shapefile ZIP 필수 구성:

- `.shp`
- `.shx`
- `.dbf`
- `.prj`

인코딩:

- UTF-8 우선.
- CP949/EUC-KR fallback은 가능하되 검증 결과에 감지 인코딩을 표시한다.

### 16.3 Backend API

#### `POST /admin/offline-uploads`

multipart upload.

필드:

- `file`: 업로드 파일.
- `provider`: canonical provider.
- `dataset_key`: dataset key.
- `sync_scope`: optional. 기본 `default`.
- `created_by`: optional.

크기 제한:

- `KOR_TRAVEL_MAP_OFFLINE_UPLOAD_MAX_BYTES`를 넘는 파일은 `413`으로 거절한다.
- 기본값은 `104857600` bytes(100 MiB)다.
- 라우터는 `Content-Length`로 명백히 큰 요청을 먼저 차단하고, 실제 `file.read()`도
  `max_bytes + 1`까지만 수행해 무제한 메모리 버퍼링을 막는다.

응답:

```json
{
  "data": {
    "upload_id": "uuid",
    "provider": "offline-test-provider",
    "dataset_key": "offline_jsonl",
    "sync_scope": "default",
    "original_filename": "features.jsonl",
    "storage_backend": "rustfs",
    "storage_key": "offline-uploads/{upload_id}/features.jsonl",
    "state": "uploaded",
    "checksum_sha256": "hex",
    "byte_size": 123456,
    "detected_format": "jsonl",
    "status_url": "/admin/offline-uploads/{upload_id}",
    "load_url": "/admin/offline-uploads/{upload_id}/load"
  },
  "meta": {
    "duration_ms": 120,
    "bucket": "kor-travel-map-uploads",
    "object_key": "offline-uploads/{upload_id}/features.jsonl",
    "content_type": "application/x-ndjson"
  }
}
```

저장 위치:

- 개발/운영 공통: RustFS bucket `kor-travel-map-uploads` (로컬 S3 API 포트 `12101`,
  console `12105`).
- 보존 만료 없음. 자동 cleanup/lifecycle job을 두지 않는다(D-14).
- 단, object write 후 DB metadata row 생성이 실패한 같은 요청 안에서는 방금 쓴
  object를 보상 삭제한다. 이 write-rollback 예외는 등록 완료된 원본의 보존 정책이나
  purge/lifecycle job을 의미하지 않는다.
- 원본 파일은 git에 절대 커밋하지 않는다.

#### `GET /admin/offline-uploads`

오프라인 업로드 목록. `created_at DESC, upload_id DESC` keyset cursor를 사용한다.

Query:

- `state`: optional. `uploaded`, `validating`, `validated`, `validation_failed`,
  `loading`, `loaded`, `load_failed`, `cancelled`.
- `cancelled`는 현재 offline upload cancel API가 붙기 전까지 reserved terminal state다.
- `provider`: optional.
- `dataset_key`: optional.
- `page_size`: 1~200. 기본 50.
- `cursor`: optional.

응답:

```json
{
  "count": 1,
  "items": [
    {
      "upload_id": "uuid",
      "provider": "offline-test-provider",
      "dataset_key": "offline_jsonl",
      "state": "uploaded",
      "status_url": "/admin/offline-uploads/uuid",
      "load_url": "/admin/offline-uploads/uuid/load"
    }
  ],
  "next_cursor": null
}
```

#### `GET /admin/offline-uploads/{upload_id}`

단건 metadata를 조회한다. 저장소 원본 bytes는 반환하지 않는다.

#### `GET /admin/offline-uploads/{upload_id}/preview`

CSV/TSV header와 sample row를 반환한다. 저장소 원본을 읽어 size/checksum을 먼저
검증하므로, DB metadata와 RustFS/S3 object가 어긋난 경우 409를 반환한다.

Query:

- `sample_size`: 1~200. 기본 20.

응답:

```json
{
  "data": {
    "upload_id": "uuid",
    "state": "uploaded",
    "detected_format": "csv"
  },
  "meta": {
    "parsed_format": "csv",
    "encoding": "utf-8",
    "delimiter": ",",
    "headers": ["name", "lon", "lat", "address"],
    "sample_rows": [{"name": "장소", "lon": "126.9780", "lat": "37.5665"}],
    "rows_total": 1,
    "rows_sampled": 1,
    "bytes_read": 128,
    "checksum_sha256_actual": "hex"
  }
}
```

#### `POST /admin/offline-uploads/{upload_id}/validate`

CSV/TSV column mapping 검증 job을 생성하고 `ops.import_jobs.payload`에 결과를 저장한다.
성공 시 `ops.offline_uploads.status='validated'`, 실패 시 `validation_failed`로 전이한다.

요청:

```json
{
  "sample_size": 1000,
  "column_mapping": {
    "name": "name",
    "lon": "lon",
    "lat": "lat",
    "address": "address",
    "source_id": "source_id",
    "bjd_code": "bjd_code",
    "category": "category",
    "default_category": "02020101",
    "default_marker_icon": "marker",
    "default_marker_color": "P-01",
    "default_place_kind": "offline_upload"
  },
  "operator": "local-admin"
}
```

검증 단계:

1. 파일 존재, checksum, size 확인.
2. format parse.
3. schema/header 확인.
4. 좌표 범위 확인.
5. `bjd_code`가 없으면 주소 geocode, 그래도 안 되면 좌표 reverse로 kor-travel-geo 보강.
6. DTO `FeatureBundle` 변환 가능성 확인.
7. issue summary 생성.

`KOR_TRAVEL_MAP_KOR_TRAVEL_GEO_BASE_URL=http://127.0.0.1:12501`가 설정된 경우 admin API는
kor-travel-geo REST v2 `POST /v2/geocode`, `POST /v2/reverse`를 호출한다. 설정이 없거나
결과에 법정동코드가 없으면 좌표가 있는 행은 `reverse_geocode_failed`,
좌표·주소가 모두 없는 행은 `missing_address` issue가 된다.

응답:

```json
{
  "data": {
    "upload_id": "uuid",
    "state": "validated",
    "validation_job_id": "job-id"
  },
  "meta": {
    "job_id": "job-id",
    "job_status": "done",
    "valid_rows": 10,
    "error_rows": 0,
    "issues": []
  }
}
```

#### `GET /admin/offline-uploads/{upload_id}/validation`

가장 최근 validation job payload를 반환한다. `validation_job_id`가 없으면 404를
반환한다.

#### `POST /admin/offline-uploads/{upload_id}/load`

업로드 metadata를 기준으로 Dagster `offline_upload_load` job을 실행한다.

처리 규칙:

- JSON/JSONL은 `uploaded`, `validated`, `load_failed` 상태를 load 가능
  상태로 본다.
- CSV/TSV는 `validation_job_id`가 있고 상태가 `validated`, `load_failed`일 때만 load
  가능하다.
- API는 Dagster GraphQL `launchRun`으로 `offline_upload_load` run을 시작한다.
- `upload_id`는 Dagster op config `ops.load_offline_upload.config.upload_id`로 전달한다.
- advisory lock은 provider/dataset/scope 기준으로 잡는다.
- load job이 실제 실행되면 `AsyncKorTravelMapClient.run_offline_upload_load_job()`이
  `ops.import_jobs` row와 `ops.offline_uploads.status`를 전이한다. CSV/TSV load는
  validation job payload의 column mapping을 재사용한다.

응답:

```json
{
  "data": {
    "upload_id": "uuid",
    "state": "uploaded",
    "load_url": "/admin/offline-uploads/uuid/load"
  },
  "meta": {
    "duration_ms": 50,
    "dagster_run_id": "run-id",
    "dagster_status": "QUEUED"
  }
}
```

#### `POST /admin/offline-uploads/{upload_id}/cancel`

upload validation 또는 load job 취소 요청. **후속**. 실제 취소는 연결된 job cancel
API로 위임한다. 그 전까지 `cancelled` 상태는 schema/DB terminal state로만 예약한다.

### 16.4 스키마

T-208g에서 다음 테이블을 도입했고, T-208h에서 기본 `/admin/offline-uploads*`
REST/UI가 이 테이블을 사용한다. validation wizard와 CSV/TSV mapping은 후속이다.

```sql
CREATE TABLE ops.offline_uploads (
  upload_id UUID PRIMARY KEY DEFAULT x_extension.gen_random_uuid(),
  provider TEXT NOT NULL,
  dataset_key TEXT NOT NULL,
  sync_scope TEXT NOT NULL DEFAULT 'default',
  original_filename TEXT NOT NULL,
  storage_backend TEXT NOT NULL,
  storage_key TEXT NOT NULL,
  byte_size BIGINT NOT NULL,
  checksum_sha256 CHAR(64) NOT NULL,
  detected_format TEXT,
  detected_encoding TEXT,
  status TEXT NOT NULL DEFAULT 'uploaded',
  validation_job_id UUID REFERENCES ops.import_jobs(job_id) ON DELETE SET NULL,
  load_job_id UUID REFERENCES ops.import_jobs(job_id) ON DELETE SET NULL,
  created_by TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_offline_uploads_provider_dataset
  ON ops.offline_uploads (provider, dataset_key, created_at DESC);
CREATE INDEX idx_offline_uploads_status
  ON ops.offline_uploads (status, created_at DESC);
```

## 17. Dashboard

Route: `/`

운영 홈은 설명 페이지가 아니라 바로 쓸 수 있는 콘솔이어야 한다.

필수 위젯:

- running jobs
- failed jobs in last 24h
- provider failures
- pending dedup reviews
- issue features count
- stale provider sync count
- recent error logs
- recent manual actions

#### `GET /ops/metrics`

> 구 초안의 `GET /admin/dashboard`는 별도로 만들지 않았다. 운영 홈 summary는 구현된
> `GET /ops/metrics`로 제공한다(아래 응답 shape은 그 요약 위젯용 예시다).

응답:

```json
{
  "data": {
    "running_jobs": 1,
    "failed_jobs_24h": 2,
    "providers_failed": 1,
    "pending_dedup_reviews": 391,
    "open_issue_features": 182,
    "stale_provider_sync": 3,
    "recent_errors": [],
    "recent_jobs": []
  },
  "meta": {"duration_ms": 10}
}
```

## 18. MapLibre VWorld 사용 규칙

- 지도는 `maplibre-vworld-react`의 web/core 모델을 따른 MapLibre GL + VWorld 구현을
  사용한다. Kakao Maps SDK를 추가하지 않는다.
- 좌표 입력/출력은 외부 인터페이스에서 항상 `(lon, lat)` 순서다.
- marker는 가능하면 `@kor-travel-map/map-marker-react`의 category/maki 매핑을 재사용한다.
- 지도 중심과 zoom은 Zustand store에 둔다.
- bbox refetch, nearby refetch는 TanStack Query hook으로 감싼다.
- marker가 1000개를 넘으면 cluster 또는 viewport culling을 적용한다.
- 좌표 없는 feature는 지도에 억지로 표시하지 않고 별도 list로 노출한다.

## 19. Data model 추가 후보 요약

본 사양을 완전히 구현하려면 현 스키마만으로 부족한 부분이 있다. 구현 PR에서 한꺼번에
넣지 말고, 기능별로 작게 나누어 마이그레이션한다.

| 후보 | 목적 | 우선순위 |
|------|------|----------|
| `ops.import_job_events` | job stage별 로그, 에러, progress detail | 높음 |
| `ops.offline_uploads` | 업로드 원본 파일 메타, validation/load job 연결 | 높음 |
| `ops.data_integrity_violations` | feature 단위 이슈 큐 | 높음 |
| `ops.admin_audit_log` | 비활성화, 영구삭제, manual override 감사 | 높음 |
| `ops.provider_run_summaries` | provider/dataset별 최근 count, duration, issue summary | 중간 |

`ops.admin_audit_log` 권장 shape:

```sql
CREATE TABLE ops.admin_audit_log (
  audit_id UUID PRIMARY KEY DEFAULT x_extension.gen_random_uuid(),
  action TEXT NOT NULL,
  target_type TEXT NOT NULL,
  target_id TEXT NOT NULL,
  operator TEXT,
  reason TEXT,
  before_value JSONB,
  after_value JSONB,
  payload JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_admin_audit_target ON ops.admin_audit_log (target_type, target_id, created_at DESC);
CREATE INDEX idx_admin_audit_action ON ops.admin_audit_log (action, created_at DESC);
```

## 20. TanStack Query/Zustand 구현 컨벤션

API module:

- `src/api/features.ts`: `/features/*`, `/admin/features`.
- `src/api/providers.ts`: `/admin/providers/*`.
- `src/api/importJobs.ts`: `/ops/import-jobs/*`.
- `src/api/live.ts`: `WS /ops/live` signal → TanStack Query invalidation.
- `src/api/ops.ts`: `/ops/metrics`, `/ops/consistency/*`.
- `src/api/dedup.ts`: `/admin/features/dedup-reviews/*`.
- `src/api/issues.ts`: `/admin/issues/*`.
- `src/api/offlineUploads.ts`: `/admin/offline-uploads/*`.
- `src/api/updateRequests.ts`: `/admin/features/update-requests/*`.
- `src/api/poiCacheTargets.ts`: `/admin/poi-cache-targets/*`,
  `/features/nearby/by-target`.
- `src/api/providerRefreshPolicies.ts`: `/admin/provider-refresh-policies/*`.
- `src/api/dagster.ts`: `/ops/dagster/*` + Dagster webserver public URL.

Query key 예:

```typescript
["admin-features", filters]
["feature-detail", featureId]
["nearby-features", lon, lat, radiusM, filters]
["providers"]
["provider", provider]
["import-jobs", filters]
["import-job", jobId]
["dedup-reviews", filters]
["issue-features", filters]
["offline-upload", uploadId]
["feature-update-requests", filters]
["feature-update-request", requestId]
["poi-cache-targets", filters]
["poi-cache-target", externalSystem, targetKey]
["nearby-features-by-target", externalSystem, targetKey, radiusKm, filters]
["provider-refresh-policies"]
["ops", "dagster", "summary", runLimit]
["ops", "metrics"]
["ops", "consistency", "reports", filters]
["ops", "consistency", "issues", filters]
["ops-error-logs", filters]
```

Mutation 후 invalidation:

| Mutation | invalidate |
|----------|------------|
| feature 생성 | `admin-features`, `features`, `feature-detail` |
| feature 비활성화/삭제 | `admin-features`, `features`, `feature-detail`, `issue-features` |
| provider_dataset update request 생성 | `feature-update-requests`, `import-jobs`, `providers`, `dashboard` |
| job cancel | `import-job`, `import-jobs`, `dashboard` |
| dedup decision | `dedup-reviews`, `feature-detail`, `issue-features`, `admin-features` |
| issue resolve/ignore | `issue-features`, `feature-detail`, `dashboard` |
| offline upload validate/load | `offline-upload`, `import-jobs`, `dashboard` |
| feature update request 생성/취소 | `feature-update-requests`, `import-jobs`, `dashboard`, `providers` |
| poi cache target upsert/delete | `poi-cache-targets`, `feature-update-requests`, `nearby-features-by-target`, `dashboard` |

Zustand store:

- map viewport: center, zoom, bounds.
- selected feature id.
- active view mode: map/table.
- feature filters.
- issue filters.
- provider run form draft.
- feature update request form draft.
- offline upload wizard state.

서버 데이터를 Zustand에 복제하지 않는다. 서버 응답은 TanStack Query cache가 source of
truth다.

## 21. 테스트 기준

### 21.1 Backend unit

- `GET /admin/features` query validation.
- sort/page_size/cursor validation.
- `POST /admin/features` manual source record 생성 계약.
- deactivate/delete dry-run/confirmation.
- provider run 중복 lock conflict.
- job cancel state transition.
- dedup decision state transition.
- offline upload validation request validation.
- feature update request scope validation (`feature_ids`, `center_radius`,
  `sigungu_by_radius`, `bbox`, `provider_dataset`).
- poi cache target key/coordinate idempotency validation.
- provider refresh policy override가 rate limit을 넘을 때 422 반환.
- Dagster summary가 GraphQL success/unavailable/error 상태를 UI가 표시 가능한 DTO로
  변환.

### 21.2 Backend integration

PostGIS testcontainers에서 검증:

- `/admin/features` 검색이 `idx_features_name_trgm` 또는 적절한 index를 사용.
- 후속 `/features/nearby`가 추가되면 `coord_5179` GiST index를 사용.
- manual create -> source_records/source_links/features 3테이블 정합.
- deactivate -> provider 재적재가 override를 존중.
- delete dry-run -> 실제 cascade count와 일치.
- provider run -> import_jobs progress/status transition.
- feature update request -> scope resolution -> import_jobs/Dagster run 연결.
- cache target A/B 반경 교집합 -> 같은 feature/provider scope는 한 번만 queue.
- `GET /features/nearby/by-target` -> summary 응답에 detail JSONB/raw payload 없음.
- dedup review -> feature_merge_history 또는 status update.
- issue query -> data_integrity_violations 또는 consistency sample 조회.

### 21.3 Frontend e2e

Playwright e2e는 n150 Linux 환경에서 우선 실행한다. n150에서 실행할 수 없을 때만
Windows 호스트 브라우저를 fallback으로 사용하며, 서버는 Linux/WSL/Docker에서 유지한다.

필수 시나리오:

1. `/features` 진입, table view, 검색, page size 변경, 이름순 확인.
2. `/features` map view, marker 클릭, 상세 패널/상세 페이지 이동.
3. `/features/[id]`에서 주변 feature table이 이름순으로 뜨고 sort/search 동작.
4. 수동 feature draft 생성.
5. 비활성화 확인 모달과 reason 필수 검증.
6. 삭제 dry-run 후 feature_id 입력 전 실제 삭제 버튼 disabled.
7. provider 상세에서 강제 run 생성 후 job 상세 진행률 polling.
8. job cancel 요청 후 terminal state 확인.
9. dedup review에서 keep separate 또는 accepted 처리.
10. issue map/table 전환.
11. offline upload validation job 생성과 progress 확인.
12. 좌표 중심 반경 feature update request 생성 후 queued 상태와 job progress 확인.
13. 반경 내 시군구 feature update request dry-run 결과 확인.
14. poi cache target 등록, key 기준 주변 feature 조회, target 삭제 후 update 제외 확인.
15. provider refresh policy 수정 시 rate limit 초과 validation 확인.
16. `/admin/dagster`에서 자체 요약 UI, schedule/sensor tick, recent run 선택 시
    failure/event detail, Dagster iframe embed를 확인. 로컬 첫 실행 Dagster 커뮤니티
    모달은 `POST /ops/dagster/nux-seen` 처리 후 표시되지 않아야 한다.
17. API error 발생 시 error toast와 로그 링크 표시.

### 21.4 OpenAPI drift

새 라우터/DTO 추가 시:

```bash
python packages/kor-travel-map-api/scripts/export_openapi.py \
  --profile all

python packages/kor-travel-map-api/scripts/export_openapi.py \
  --profile all --check
```

frontend type generation이 도입된 라우터는 `npm run gen:types`도 함께 실행한다.

### 21.5 React Doctor

frontend 작업이 포함된 PR은 React Doctor를 실행한다.

```bash
cd packages/kor-travel-map-admin/frontend
npm run doctor
```

아직 `doctor` script가 없으면 첫 frontend PR에서 추가한다. 실행 결과는 단순 첨부가
아니라 검토 후 개선까지 해야 한다. 개선하지 않는 항목은 false positive 또는 의도한
tradeoff 근거를 PR 설명이나 `docs/journal.md`에 남긴다.

## 22. 구현 순서 제안

큰 기능을 한 PR로 묶지 않는다.

1. **Admin feature list**
   - `GET /admin/features`
   - `/features` table view
   - 검색/소팅/page_size
2. **Feature detail/nearby**
   - `GET /features/{feature_id}`.
   - 일반 좌표 기준 `/features/nearby`는 아직 REST 계약이 없다.
   - 외부 POI/cache target 기준 주변 feature는 `GET /features/nearby/by-target` 사용.
3. **Manual feature create + 상태 전이**
   - `POST /admin/features`
   - `PATCH /admin/features/{id}/state`, `POST /admin/features/{id}/state/reactivate`
   - `GET /admin/features/{id}/state/transitions`의 append-only audit timeline을 표시한다.
4. **Delete dry-run + hard delete**
   - `DELETE /admin/features/{id}?dry_run=true`
   - 실제 delete는 확인 UI와 함께.
5. **Provider status**
   - `GET /admin/providers`
   - `GET /admin/providers/{provider}`
6. **Provider run + import job progress**
   - `POST /admin/features/update-requests` (`scope_type=provider_dataset`)
   - `/ops/import-jobs`
   - `/ops/import-jobs/{job_id}`
   - `/ops/import-jobs/{job_id}/cancel`
   - `WS /ops/live`
7. **Error log/events**
   - `ops.import_job_events` migration.
   - `/ops/logs`.
8. **Dedup review UI**
   - pending list.
   - decision patch.
   - merge는 별도 PR.
9. **Issue feature view**
   - `ops.data_integrity_violations` migration.
   - `/admin/issues` map/table.
10. **Offline upload**
    - upload metadata.
    - validation job.
    - load job.
11. **Feature update request**
    - ✅ `ops.feature_update_requests` migration.
    - ✅ `POST /admin/features/update-requests`.
    - ✅ `center_radius`, `sigungu_by_radius`, `cache_target_keys` dry-run.
    - ✅ runner 주입형 request 실행 본체.
    - ✅ Dagster sensor/worker 연결.
12. **POI/cache target**
    - ✅ `ops.poi_cache_targets`, `ops.poi_cache_target_feature_links`,
      `ops.provider_refresh_policies` migration.
    - ✅ `PUT/DELETE /admin/poi-cache-targets/{external_system}/{target_key}`.
    - ✅ `GET /features/nearby/by-target`.
    - ✅ `scope.type='cache_target_keys'` dry-run/load core.

## 23. 완료 기준

각 기능 PR의 완료 기준:

- OpenAPI drift 없음.
- backend unit/integration 테스트 추가.
- frontend route가 있으면 lint, type-check, build, React Doctor, Playwright e2e 추가.
- destructive action은 dry-run, confirmation, audit log가 있어야 한다.
- provider 실행/적재 action은 advisory lock과 job progress를 가져야 한다.
- feature update request는 OpenAPI로 즉시 실행/큐잉, 진행률 조회, 취소까지 가능해야 한다.
- cache target 기반 갱신은 고유 key 삭제/좌표 conflict/교집합 dedup/rate limit clamp를
  테스트해야 한다.
- 모든 feature 목록/상세 응답에는 KST aware `last_updated_at`이 있어야 한다.
- journal 조각 `docs/journal.d/<브랜치>.md` 추가(정본 journal·resume는 PR에서 고치지 않는다 — `docs/tasks-rule.md` §9).
- main package 의존 방향과 FastAPI 금지 계약을 건드리지 않는다.
