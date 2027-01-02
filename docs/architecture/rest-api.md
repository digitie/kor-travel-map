# kor-travel-map REST API — 전 표면 카탈로그 + 정합성 표준

> **상태**: 2026-07-13. PR #317(T-214/T-215)의 `/v1` 1차 정리 위에 ADR-048(admin/ops
> versioning 확장 + envelope/pagination/parameter/response 정합성 표준 + 코드/DB 명명 전파
> T-216a~g)을 얹은 기준선. **T-216a~g는 구현 완료**(런타임 envelope = 공유 `Meta`,
> `page_size`+`cursor`, RFC7807 problem+json) — 아래 본문의 "🔁 변경"·"현재→목표" 표기는
> **이미 반영된 변경 이력**으로 읽는다(구 `limit`/CSV-bbox/`count` 형태는 더는 존재하지 않음).
> **범위**: kor-travel-map **전 표면**(공개/user + admin + ops + debug)의 **단일 계약 정본**
> (ADR-048 #9).
> **정본 우선순위**: 기계 정본 = `packages/kor-travel-map-api/openapi.json`·
> `openapi.user.json`·`openapi.service.json`.
> 충돌 시 **OpenAPI 우선**. 결정 = ADR-048.
> **전환 정책(ADR-048)**: 호환성 미고려 — `/v1` clean cut, 구 경로/alias 없음.
> **표기**: 🆕 신규 · 🔁 변경 · ⚠️ 제거 · ✅#317 = #317로 이미 구현.

> **T-VN-36 final cutover**: admin Feature create/patch/delete는 review request가 아니라 direct
> typed field override/state command로 commit한다. `/v1/admin/features/change-requests*`와
> `/change-reviews`는 제거됐으며 `data_origin`/`data_version`/version receipt는 어떤 HTTP DTO에도
> 노출하지 않는다. 세 축 상태와 audit timeline의 기계 정본은 current OpenAPI다.

---

## vNext 단계적 전환 표면 (ADR-066·067·072~074, 부분 구현)

기계 정본 OpenAPI는 **현재 구현 계약**이다. 공개 조회·검색, route policy 기반 security,
raw lineage 분리와 principal actor, 5-state feature batch는
main에 반영됐다. weather 표면(batch·card·forecast·기상특보 이력)은 ADR-105로 제거했다 —
날씨 정본은 kor-travel-weather다. 아래 표에는 현재 계약과 cache target·refresh 같은 후속 목표를 함께 표시한다.
PinVi가 소비하는 변경은 [`integration-map.md`](../integration-map.md)의 consumer-first 조건을
통과한 compatible pair에서만 활성화한다. 호환 alias는 만들지 않는다.

| 표면 | 목표 resource | 핵심 계약 |
|---|---|---|
| public-keyed | `GET /v1/features/{feature_id}` | kind-discriminated typed detail, `ETag(row_revision)` — 공개 장소 속성이 있으면 `"<rev>-<sha16>"`(ADR-121, 속성의 코드·라벨·묶음·순서 digest) |
| public-keyed | `GET /v1/place-attributes` | 공개 장소 속성 catalog(ADR-121) |
| public-keyed | `GET /v1/features/{search,nearby,in-bounds}` | fingerprint cursor, total opt-in, 지도 mode/truncated/coverage/cluster key |
| public-keyed | `GET /v1/categories` | catalog revision ETag |
| public-keyed | `GET /v1/collections`, `GET /v1/collections/{id}` | collection/item 단일 curation read 정본 |
| service | `POST /v1/features/batch` | `found|retired|suppressed|missing|unchanged` + revision; transport 503 분리 |
| service | `POST /v1/service/feature-requests` | 범용 외부 Feature 요청의 immutable submit; service token + Idempotency-Key |
| service | `PUT/GET/DELETE /v1/service/cache-targets/{system}/{key}` | 단조 source generation, If-None-Match/ETag/If-Match, Idempotency-Key |
| service | `POST/GET /v1/service/refresh-requests[/{id}]` | Idempotency-Key, 202 operation resource |
| service | `/v1/service/cache-target-streams/*`, `/v1/service/cache-target-event-*` | restore fence와 pull claim/ACK/NACK/dead/replay |
| service | `GET /v1/service/cache-target-snapshots/{system}` | fixed MVCC snapshot, active+tombstone Merkle v1 |
| service | `GET /v1/service/cache-target-reconciliations/{id}/snapshot` | active request에 결박된 fixed snapshot paging |
| service | `POST /v1/service/cache-target-reconciliations/{id}/completions` | snapshot/epoch/Merkle receipt와 원자적 ready 전이 |
| operator | `/v1/features/{id}/sources|observations` | raw lineage의 유일한 REST 표면 |
| operator | `/v1/feature-change-requests` | principal actor, revision 재검사 |
| operator | `/v1/ops/datasets/*`, `/v1/ops/pipeline/*` | ADR-064 canonical control plane 유지 |
| operator | `/v1/provider-datasets` | ADR-069 DB-owned dataset 관리 |
| admin | `GET /v1/admin/feature-requests[/{id}]`, `POST /{id}/approve|reject` | pending 목록, manual-create 권한의 terminal 승인/거절과 `manual_request` provenance |

공개 DTO에는 `raw_data`, `raw_payload_hash`, `source_record_key`, provider payload passthrough와
ingestion timestamp(`fetched_at`/`imported_at`/`last_seen_at`)가 없다. 공개 operation의 response
root에서 재귀적으로 도달 가능한 모든 component에 같은 규칙을 적용한다. public DTO와
admin/operator raw DTO는 상속하지 않으며 서로 독립된 projection이다.
공개 curated list/detail도 admin overlay DTO와 분리한 명시적 allowlist를 사용한다.
`PublicCuratedFeatureView`는 `feature_kind`로 판별하는 7종
`place|event|notice|area|route|price|weather` union이다. 주소와 kind별 detail은 strict
중첩 DTO이며, place의 시설·영업시간·전화·리뷰 링크도 검토된 키와 값만 새로 조립한다.
따라서 `detail.payload`, concierge YouTube/transcript/evidence 미러, 알 수 없는 nested raw,
DB/source identity, 선정 감사 필드는 직렬화되지 않고 admin 표면에만 남는다. 알 수 없는 kind는 공개 목록에서 제외하고 상세는 404다(T-VN-05R).
`include_geometry`는 동일 candidate set의 serialization만 바꾸고, `include_total=false`이면 COUNT를
실행하지 않는다. search cursor는 version과 정규화 query fingerprint를 검증하고 HMAC-SHA256으로
payload 무결성을 보호한다. 다른 query 재사용은 `CURSOR_QUERY_MISMATCH`, 변조는
`FEATURE_SEARCH_CURSOR_TAMPERED`로 거부한다. body actor, 동작하지 않는 beach 옵션, 수기 OpenAPI allowlist는
제거하고 route policy에서 public/service/operator profile을 생성한다.

MVT tile, 범용 `feature-context` batch, 물리 listener 분리는 목표 계약이 아니라
T-VN-51~55의 실측 결과가 채택 조건을 충족할 때만 새 결정을 연다.

route policy matrix는 문서·OpenAPI 분류 입력에 그치지 않는다. `create_app()`은 조립된 모든
route의 실제 enforcing dependency가 정책과 일치하는지 startup에서 검증하며, 미분류 route,
PUBLIC_KEYED/OPERATOR 오배선, stale exception ledger는 서버가 listen하기 전에 실패한다.

브라우저 CORS는 public 표면에만 적용하고 route별 실제 HTTP method를 허용한다. request header는
CORS safelist(`Accept`, `Accept-Language`, `Content-Language`, `Content-Type`), conditional GET의
`If-None-Match`, `X-KTM-API-Key`와 전환용 `X-Kor-Travel-Map-Api-Key`만 허용한다. public conditional GET 응답은 `ETag`를
browser JavaScript에 노출한다. 다른 method나 admin/service credential header의
preflight는 400이며 `Access-Control-Allow-Origin`을 내보내지 않는다. service/operator/metrics/
debug 표면은 origin이 허용 목록에 있어도 CORS를 광고하지 않는다(T-VN-H03R).

## 0. 한눈에 — #317이 한 것 vs ADR-048 delta

| 영역 | #317(T-214/T-215) | ADR-048 보강 |
|------|-------------------|-------------|
| versioning | 외부(`/features`·`/curated-*`·`/categories`·`/providers`) `/v1`, **admin/ops 비버저닝** | **admin/ops/debug도 `/v1`**(사용자 지시, T-214b §2.1 supersede) |
| 인증 | `ServiceToken`(#314), 공용 read 비강제 | 유지 |
| feature-update-request | `/tripmate/*` alias 제거 → `/admin/*` 단일 ✅ | 유지(중복 C2 해소됨) |
| 단건 feature add/edit/delete | `/admin/features` POST/PATCH/DELETE + change-requests ✅(K-15) | 유지 |
| envelope | `{data,meta}`(라우터별 `*Meta`) | 공유 `Meta` + **`meta.page{page_size,next_cursor,total}`**, `data`=payload만, `count` 폐기, 성공 meta `request_id` |
| pagination | cursor/page_size(고수준) | `page_size` 단일·2-티어 캡·`total` opt-in·`/features` cursor |
| parameter | bbox 분리 float 권고 | bbox 통일·`state`→`status`·issue noun·다중 반복 |
| error | header 규약(T-214g) | RFC7807 `application/problem+json` body |
| 응답 식별자 | — | surrogate `*_id` / 자연·복합키 `*_key` **전면(본질 기준)**. `cluster_key`(행정코드 자연키) 유지 |
| 전환 | dual-support alias | **무-호환 clean cut**(구 경로/`/debug/health|version` 제거) |
| 코드/DB 명명 | — | 내부 소유 end-to-end 정렬(테이블별 migration) |

---

## 1. 공통 규약 (전 엔드포인트)

### 1.1 Base URL · 포트 (ADR-047)
- API `http://127.0.0.1:12701`(admin UI `12705`, Dagster `12702`; RustFS `12101`/`12105`).
  DB는 docker-manager가 띄우는 **공용 PostgreSQL instance** `kor-travel-shared-postgres`
  (host **`11000`**, loopback 전용) 안의 전용 `kor_travel_map` DATABASE다(ADR-103 — 이전 창
  전까지는 전용 instance `kor-travel-map-postgres`, host `12700`).
  ⚠️ 2026-08-17(docker-manager ADR-37)에 "공유 인스턴스 안의 독립 DATABASE" 구조를 한 번
  폐기했다 — role·ACL·확장이 database가 아니라 cluster 전역이라 database만 나누는 것으로는
  principal이 격리되지 않기 때문이다. 2026-09-28 ADR-103(Manager ADR-53)이 그 결정을 map에
  대해 다시 뒤집었다: 격리는 instance 대신 **DB ACL**로 한다(Manager가 Map DB의 PUBLIC
  CONNECT를 닫는다). **`5432`를 듣는 것은 없다**. consumer는 이 포트를 자기 설정에 박지 말고
  주입받은 DSN을 쓴다. `TRIPMATE_KOR_TRAVEL_MAP_API_BASE_URL`은 host root까지만 포함하고,
  모든 REST path가 `/v1` prefix를 명시한다(예: base `http://127.0.0.1:12701` +
  path `/v1/features/search`). base와 path 양쪽에 `/v1`를 중복 삽입하지 않는다.

### 1.2 Versioning (ADR-048 — #317 확장)
- **전 표면 `/v1`**: `/v1/features/*`·`/v1/categories`·`/v1/providers/*`
  **+ `/v1/admin/*`·`/v1/ops/*`·`/v1/debug/*`**(ADR-048이 #317의 admin 비버저닝을 supersede).
  `/tripmate/*` namespace는 **제거**(kor-travel-map은 PinVi에만 묶이지 않음) — batch는
  `/v1/features/batch`로 일반화.
- **비버저닝 고정**: `/health`·`/readyz`·`/version`. 경로별 shim 금지(ADR-046) — mount 1곳 전환.
- **무-호환 clean cut(ADR-048, 사용자 지시)**: 호환성은 고려하지 않는다. 구 unprefixed
  경로·호환 alias를 유지하지 않고 `/v1`로 **즉시 단일 전환**한다(이중 코드경로 제거). 소비자
  (PinVi)는 안정 spec commit 기준으로 lockstep 추종(T-181) — 별도 dual-support 창 없음.
- **`/vN` major 거버넌스(ADR-048 #13)**: **pre-1.0(현재)** = `/v1` 가변, in-place breaking
  허용(위 clean cut). **v1.0.0 GA에서 `/v1` 동결** → 이후 breaking = `/v2` + N-1 동시지원
  (`Deprecation`/`Sunset` 헤더), OpenAPI major별 분리 export. 즉 "지금은 깨도 되고, GA 후엔
  `/v2`로만 깬다"를 규칙화.

### 1.3 인증 (ADR-066·T-VN-57)
- `PUBLIC_KEYED`의 외부 읽기에는 `X-KTM-API-Key` 헤더가 기본이다. 전환기에는
  `X-Kor-Travel-Map-Api-Key`도 받는다. 사이트를 지정해 발급한 브라우저 키만 `?key=`를 쓸 수 있다.
  중복과 혼용은 거절한다. 기존 서버 키와 사이트 정보가 없는 예전 키는 헤더로만 받는다.
  [발급·사이트·로그 조건](admin-login-proxy-public-api-keys.md#브라우저-읽기-키)을 따른다.
  OpenAPI는 `PublicApiKey`, `LegacyPublicApiKey`, `PublicBrowserKey`, `ServiceToken`을 각각
  대안으로 선언한다. VWorld 공급자 키는 인정하지 않는다. 신뢰하는 관리자 BFF와 서비스 인증은
  기존 권한 검사를 거친다. 외부 키가 그 권한을 부여하지 않는다.
- `POST /v1/features/batch`는
  `RoutePolicy.SERVICE`이며 `ServiceToken`(`X-Kor-Travel-Map-Service-Token`) 전용이다.
  `/health`·`/readyz`·`/version`·기계 판독 `/openapi.json`만 public-unauthenticated다.
- `/v1/admin/*`는 trusted Admin BFF, `/v1/ops/*`는 경로·method별 Admin BFF 또는 제한된
  ops principal, `/metrics`는 metrics token을 사용한다. production은 필요한 secret이나 public
  key gate가 빠진 구성을 기동 전에 거부한다.
- route 추가·삭제 시 runtime policy, full OpenAPI, user OpenAPI를 각각 수기로 갱신하지 않는다.
  `ROUTE_POLICIES`와 조립된 route method metadata에서 파생하고 양방향 전수 drift gate로 고정한다.

### 1.4 응답 envelope (🔁 ADR-048 — payload/meta 완전 분리)
- 성공 `{ "data": <payload>, "meta": <Meta> }`. **`data`는 payload만**:
  단건=`<object>`, 목록=`{items:[…]}`, in-bounds=`{clusters:[…],items:[…]}`,
  batch=`{found:{feature_id:Feature},missing:[…]}`. list의 `items`는 항상 배열이고,
  id-keyed map은 `found`처럼 별도 키를 쓴다.
- **페이지네이션·추적·뷰 해석 메타는 `meta`로 일원화**:
  `meta = { duration_ms, request_id, page?: { page_size, next_cursor, total },
  cluster?: { cluster_unit, drill_down_unit }, feature_match?: { match, exclude } }`(`page`는
  pageable 목록에만, `total`은 opt-in `null` 기본, `cluster`는 in-bounds에만, `feature_match`는
  in-bounds에 선택자 `match`·`exclude`를 보낸 요청에만 — 그 밖에는 **키 자체가 없다**(null도 아니다),
  ADR-134). `data.next_cursor`/`data.total_count`/`data.cluster_unit`/
  파생 `count`는 **폐기**.
- 라우터별 `FeatureListMeta`/`FeatureDetailMeta`/… 중복 → 공유 `Meta` 1개 + `data` payload
  모델. 확장 시 `meta.page`만 늘리면 됨(payload 불변). 성공 응답에도 `request_id`(추적 대칭).

#### 1.4.1 in-bounds cluster 귀속 규칙

- `meta.cluster`가 존재하면 `cluster_unit`은 필수 enum(`sido | sigungu |
  eupmyeondong`)이고, `drill_down_unit`도 필수 필드이되 값은 같은 enum 또는 `null`이다.
  `eupmyeondong`의 다음 단계는 개별 feature이므로 `null`을 반환한다.
- cluster 귀속 정본은 feature에 저장된 canonical 행정코드(`sido_code` / `sigungu_code` /
  `legal_dong_code`)다. bbox와 교차하는 route/area가 행정 경계를 가로질러도 선택한 단위의
  저장 코드 **하나에 정확히 한 번** 귀속하며, 교차 영역별로 여러 cluster에 분할·복제하지
  않는다. 따라서 `feature_count` 합계는 해당 단위 코드가 보강된 items 후보 수와 일치한다.
- geometry의 bbox 교차 부분은 지도 marker 위치를 계산할 때만 사용한다. marker 위치가
  cluster 귀속 코드를 바꾸지 않는다. 선택 단위의 저장 코드가 `null`인 feature는 items에는
  남지만 해당 cluster rollup에서는 제외된다.
- 이 규칙은 본 DB가 feature-level canonical 주소 코드를 보유하고 행정경계 polygon을
  소유하지 않는 현재 구조에 맞춘 것이다. 공간 분할 귀속이 필요해지면 경계 polygon과
  중복 집계 의미를 별도 데이터/API 계약으로 먼저 도입해야 한다.

### 1.5 에러 — RFC 7807 `application/problem+json` (🔁 ADR-048 / T-214g)
```json
{ "type":"https://kor-travel-map/errors/feature-not-found", "title":"Feature not found",
  "status":404, "detail":"…", "code":"FEATURE_NOT_FOUND", "request_id":"01J…",
  "errors":[{"field":"feature_id","message":"…"}] }
```
- `Content-Type: application/problem+json` + `X-Request-ID`. 중앙 핸들러(`app.py`
  `_error_response`)가 통일. `code`·`request_id`는 **top-level 확장 멤버**(소비자 파싱 위치
  고정), 코드 enum(§4)을 확장 `code`로 유지.
- **기계 계약 반영(T-452, ✅ 적용)**: `create_app`의 custom `app.openapi()`가 모든 operation의
  4xx/5xx와 `default` 응답을 RFC7807 `application/problem+json`(`ProblemDetail` schema)으로
  선언한다. FastAPI 자동 `422 application/json`(`HTTPValidationError`)도 problem+json으로
  대체하고, orphan이 된 검증 schema는 제거한다. **본 §1.5 산문 계약과 generated `openapi.json`의
  `ProblemDetail`이 함께 정본**이며, 기계 계약도 `code`·`request_id` 확장 멤버와 `errors[]`
  (`ProblemDetailError`)를 포함한다. `ProblemDetail`은 `extra=allow`라 핸들러가 싣는 추가 키
  (`details` 등)와 검증 오류 원형(`loc`/`msg`)을 모두 허용한다. 산출물은
  `export_openapi.py --check` drift gate(ADR-031)로 고정한다.

### 1.6 페이지네이션 (🔁 ADR-048, T-214e 심화)
**해소된 실측 불일치(T-216 이전)**: 과거에는 page-size 파라미터 3종(`limit` features 평면/
in-bounds/search · `page_size` 그 외 · `run_limit`/`event_limit` dagster), 캡 3종
(`le=5000`/`500`/`200`)이 공존하고 `search`는 cursor인데 `limit`을 썼다. **T-216b/c로
아래 표준으로 통일 완료** — cursor 페이지네이션 표면의 page-size 파라미터(`limit`/`run_limit`/
`event_limit`)는 `page_size`로 통일됐다. **단 예외**: bounded top-N list 엔드포인트
(`/v1/{curated-themes,curated-sources}` 등 curated read + admin curated 미러)는 cursor가
아니라 결과 상한 cap으로서 `limit`(`le=500`, 기본 200)을 명시적으로 유지한다.
**표준(현행)**:
- cursor 페이지네이션 표면은 `page_size`(정수)+opaque `cursor`(base64 keyset)로 통일.
  `limit`/`run_limit`/`event_limit`은 cursor 표면에서 **폐기**(bounded top-N의 `limit` cap은
  위 예외로 유지). 응답은 `meta.page.next_cursor`(null=마지막, §1.4). page_size+1 fetch.
- 2-티어 캡: 기본(detail/admin/ops) 50/최대 200, 지도(`nearby`·`by-target`) 100/최대 500.
- `/v1/features` 평면: `page_size`+`cursor`(`limit le=5000` 폐기). `/v1/features/in-bounds`:
  cursor 없이 `max_items` 하드캡 5000→2000 + 결정적 `feature_id` 정렬(T-212d).
- `meta.page.total`은 `?include_total=true` opt-in(기본 `null`). `/v1/features/search`는
  `include_total=false`일 때 COUNT SQL을 만들거나 실행하지 않고 page-size+1 keyset 조회 한 번만
  수행한다. `true`일 때만 같은 정규화 filter의 별도 COUNT를 실행한다.

#### 1.6.1 feature search cursor v2

- cursor는 `base64url(canonical_payload).base64url(hmac_sha256)`의 opaque token이다. payload는
  `v=2`, cursor kind, query fingerprint, 마지막 keyset(`rank`+`score`+`feature_id` 또는
  `feature_id`)만 가진다. v1(`score`+`feature_id`)은 migration 436과 함께 퇴역했다 — 배포 전에
  받은 v1 cursor는 `FEATURE_SEARCH_CURSOR_VERSION_UNSUPPORTED`다(첫 페이지부터 다시).
  서명은 payload 원문과 cursor kind domain separator를 함께 덮고 `hmac.compare_digest`로
  검증한다. 원 검색어·secret은 cursor에 넣지 않는다.
- query fingerprint는 repository가 실제 SQL에 사용하는 정규화 계약을 canonical JSON으로 만든 뒤
  SHA-256한다. `q`는 trim 후 빈 문자열을 `null`, bbox는 유한한 WGS84 float 4개, `kind`/`category`는
  중복 제거·사전순 정렬(빈 배열은 `null`)한다. 여기에 q 유무로 결정되는 sort
  (`rank ASC, score DESC, feature_id ASC` 또는 `feature_id ASC`), `page_size`, `include_total`을 포함한다.
  따라서 필터 순서만 바꾼 요청은 같은 계약이고, 결과집합·정렬·page metadata를 바꾸는 요청은
  다른 계약이다.
- 디코드 순서는 형식/길이 → HMAC → version/kind → fingerprint → keyset type·finite score다.
  malformed는 `FEATURE_SEARCH_CURSOR_INVALID`, 서명이 맞지만 알 수 없는 version은
  `FEATURE_SEARCH_CURSOR_VERSION_UNSUPPORTED`, 서명 불일치는
  `FEATURE_SEARCH_CURSOR_TAMPERED`, 현재 query와 fingerprint가 다르면
  `CURSOR_QUERY_MISMATCH`인 RFC7807 422다. 어느 실패도 DB query 전에 끝난다.
- HMAC key는 server-only `KOR_TRAVEL_MAP_API_CURSOR_SIGNING_SECRET`이며 public API key,
  service token, admin proxy secret, ops token, metrics token과 공유하지 않는다. production에서 feature search surface가
  켜져 있으면 공백 없는 최소 32자 secret이 없을 때 기동을 거부한다. `local-dev` 미설정 시에만
  process-local 난수 key를 허용하며 재시작·다중 worker 사이 cursor 지속성을 보장하지 않는다.
  운영 rotation은 새 key 배포와 동시에 기존 cursor를 의도적으로 무효화하는 clean cut이다.

#### 1.6.2 feature search 순위·별칭·표시 이름 (migration 436)

`q`가 있으면 후보는 `name % q`(pg_trgm, 문턱 0.2)와 **별칭이 가리키는 이름**
(`feature.feature_search_aliases`, 검색어를 NFC·공백 제거·소문자·NFC로 정규화한 키)이고, 정렬은
`rank ASC, score DESC, feature_id ASC`다. `rank`는 큰 자리부터 다음 순서로 갈린다.

1. 일치 단계 — 별칭이 가리키는 이름 → 이름이 검색어를 품음(공백 무시) → 유사도만.
2. bbox — `q`와 함께 온 bbox는 **필터가 아니라 가중**이다. bbox 안이 먼저이고 밖도 결과에
   남는다(`include_total`도 bbox와 무관). `q` 없이 bbox만 오면 종전처럼 필터다.
3. 목적지 이름 일치(ADR-120) — 이름 전체가 검색어와 같은 목적지(관광·숙박·온천·역·휴게소·공항·
   여객선터미널·전통시장)가 먼저다.
4. 분류 그룹 — 관광(국가유산·문화시설 포함) → 숙박·온천·교통 목적지(기차역·지하철역·휴게소·공항·
   여객선터미널)·전통시장 → 식음 → 그 밖(편의·버스 정류장·택시 승강장·주차·주유·의료·미분류).
   `kortravelmap.category`의 `PLACE_CATEGORY_SEARCH_GROUP_PREFIX_OVERRIDES`(긴 접두 먼저) →
   `…_BY_TIER1`에서 유도한다. 이름이 검색어와 같은 고유 이름 목적지(접두 예외 표의 분류)는 관광과 같은
   그룹이다(`destination_exact_search_group`, 2026-11-10) — "서울역"의 역이 같은 이름의 `01000000`
   관광 행보다 앞이다.
5. 이름 일치 — 이름이 검색어와 같거나, 첫 낱말(지역명, "안동 도산서원")을 뗀 나머지가 같으면 먼저.
6. 분류 구체성 — Tier 1만 있는 코드(`XX000000`)는 하위 분류가 있는 코드보다 뒤.

**분류 의도 검색**(2026-12-12, cursor v10): 검색어 **전체**가 분류 낱말이면("카페"·"주차장"·"오토캠핑장"·
"호텔" — `core.search_region.search_query_category_intent`, 분류 이름 앞부분 일치·흔한 다른 말 포함) 그 분류와
하위·조상(`…000000`)·미분류 코드가 "의도와 맞는" 분류다. 의도와 맞는 행은 4의 분류 그룹이 0이고, 맞서는 행은
본래 그룹과 1 중 큰 값이며 3의 목적지 이름 일치에서 빠진다. 이름에 낱말을 품은 다른 업종(레저·문화시설·
촬영지·체험형 테마파크)이 그 업종보다 앞서던 것을 막는다(PinVi live E2E SRCH-020·022·NEAR-030). 목적지 이름
일치 판정은 의도와 무관한 본래 그룹으로 한다. 브랜드 + 분류 낱말("롯데호텔")·지역 검색("강릉 카페" — 지역
검색의 나머지 분류 팔이 맡는다)은 분류 의도가 아니다.

이름 비교(포함·일치)는 **보이는 이름**(아래 주차장 표시 이름)으로 하고, 비교 키는 양쪽 모두 NFC →
Python `str.isspace()` 공백 집합 제거 → 소문자 → 다시 NFC다(SQL은 같은 집합을 `translate`로 지운다).
지역명 tail은 앞뒤 공백을 걷은 뒤 공백 집합 어느 문자에서든 첫 공백까지 뗀다.

별칭은 저장된 원래 이름의 같은 정규화 키를 비교한다. 주차장 표시 접미사는 별칭 판정에 넣지 않는다.
후보는 기존 이름 trigram GIN으로 먼저 좁히므로 임의의 글자 사이에 공백을 끼운 모든 변형까지
검색된다는 보장은 없다. 목록·총계는 같은 후보 조건을 쓰고 cursor v3로 이전 순위 cursor를 거부한다.
알려진 한계: 첫 낱말(지역명)을 뗀 이름 일치("부산 자갈치시장")는 관광에만 목적지 이름 일치를 준다 —
그런 이름의 역·시장은 같은 이름의 관광 행 뒤일 수 있다.

공개 feature read(`/v1/features`·`in-bounds`·`search`·`nearby`·`nearby/by-target`·
`{feature_id}`·`contained-features`, `/v1/features/batch` trip_card)는 주차장(`06.01`) Feature의
이름에 "주차"가 없으면 "<이름> 주차장"으로 보여 준다(검색의 포함·일치 비교도 이 이름을 쓴다).
저장 값·ETag(`row_revision`)·JSON schema는 그대로다 — 표시 규칙일 뿐이라 배포 직후 ETag/`known_row_revision`으로 캐시된
응답(304·`unchanged`)은 그 Feature의 다음 revision까지 옛 이름을 유지한다.

### 1.7 idempotency · rate limit (T-214g)
- 일반 변경 POST는 endpoint 계약에 따라 `Idempotency-Key`를 사용할 수 있다. canonical
  feature update 생성 `POST /v1/ops/pipeline/requests`는 UUID 형식
  `Idempotency-Key`가 **필수**다. 같은 인증 actor namespace에서 같은 key와 동일한
  정규화 body를 보내면 최초 결과를 `200`으로 재생하고 `idempotent_replay=true`, 최초
  생성은 `201`과 `idempotent_replay=false`를 반환한다. 같은 actor가 같은 key를 다른
  body에 재사용하면 `409 FEATURE_UPDATE_IDEMPOTENCY_CONFLICT`다. 다른 actor의 key 공간은
  독립되어 서로의 결과를 조회·재생·충돌시키지 않는다.
- rate limit은 `429`+`RateLimit-*`+`Retry-After`, lock 경합은
  `409 LOCK_BUSY`+`Retry-After: 15`를 사용한다.

#### Admin domain command ledger (T-VN-12)

- 정적 route inventory가 모든 write operation을 `db_only|external|non_retryable`로
  분류한다. retryable command는 UUID `Idempotency-Key`가 필수이며 actor·operation과 함께
  key 공간을 이룬다. body natural key나 client-side body hash는 command identity가 아니다.
- 최초 요청은 canonical path/body fingerprint를 `ops.domain_commands`에 claim한다. 같은
  actor/operation/key와 같은 fingerprint는 저장된 terminal status/body/header를 그대로
  재생하고, 다른 fingerprint는 `409 IDEMPOTENCY_FINGERPRINT_CONFLICT`다. 다른 actor는 같은
  UUID를 독립적으로 쓸 수 있다.
- DB-only command는 domain 변경과 terminal result를 한 transaction에서 commit/rollback한다.
  외부 효과 command는 도메인 execution row를 먼저 `prepared`, 실행 직전
  `effect_started`, 효과별 proof 확정 뒤 `effect_succeeded`로 전진시킨다. claim만 있거나
  proof가 불충분한 상태는 `409 IDEMPOTENCY_RESULT_PENDING`이며 성공을 합성하지 않는다.
- offline upload create는 DB에 `uploading` reservation과 object identity를 먼저 고정하고
  S3 write 뒤 byte/size/content-type/metadata proof와 `uploaded` 전이를 terminal result와
  함께 commit한다. authoritative `NoSuchKey`만 exact PUT 재개를 허용하고 transport/5xx
  ambiguity는 fail-close한다. delete는 `deleting + delete_command_id`를 원자 예약하므로
  다른 key의 경쟁 요청은 claim까지 rollback된 `409`로 끝난다.
- backup create/delete는 host wrapper가 `maintenance:backup-restore` session lock을
  `pg_try_advisory_lock`으로 잡고 child process 전체 수명 동안 보유한다. 그 전에 API는 같은
  lock 안에서 execution의 immutable `effect_token`에 묶인 고정 이름 global Docker fence를
  생성·inspect한 뒤에만 `effect_started`로 전이한다. fence는 canonical compose service의
  local immutable Image ID와 `--pull=never`, network none, read-only rootfs, capability 제거,
  `no-new-privileges`, 비 root user를 사용한다. command/operation/input digest/source revision/
  Image ID label과 runtime shape가 exact하지 않으면 새 command는 `prepared`에 남는다.
  create destination reservation도 같은 lock 안에서 exact fence 성공 뒤, phase 전이 전에만
  수행한다. reservation 실패는 아직 `prepared`인 exact 자기 fence만 정리하며, 정리를
  증명하지 못하면 manual reconciliation으로 남긴다. maintenance lock을 얻은 요청은 execution
  phase를 다시 읽으므로 stale `prepared` retry가 exact fence와 phase 전이를 반복하지 않는다.
  wrapper가
  `TERM`/`INT`를 받으면 호출자 detach만 기록하고 daemon effect와 연결된 child에는 전달하지
  않는다. child output은 API pipe와 분리된 임시 spool에 저장하며 direct child와 process
  group이 자연 terminal에 도달한 뒤에만 lock을 해제한다. API cancellation은 호출자에게
  응답하지 못한 채 bounded하게 반환하고 timeout은 `504 BACKUP_COMMAND_TIMEOUT`으로
  bounded 반환하지만, execution row는 `effect_started`로 남고 wrapper supervision은 계속된다.
  wrapper와 local child group이 hard crash로 사라지면 session lock은 풀릴 수 있지만 daemon의
  global fence는 남는다. marker 없는 `effect_started` 동일 command는 script 호출 전에
  `409 BACKUP_EFFECT_MANUAL_RECONCILIATION_REQUIRED`로 차단하고, 다른 command도 fence
  preflight에서 mutation 없이 `prepared`로 남긴다. 문제 응답은 secret이 아닌 command ID,
  operation, effect token, input digest, fence name과 안전한 수동 절차를 제공한다. missing/
  foreign/mismatched fence나 marker는 자동 채택하지 않는다. API 내부 backup delete는 같은 lock을
  effect·proof·terminal DB commit까지 직접 보유한다. exact command marker/reservation 없는
  기존 backup artifact는 새 command 결과로 채택하지 않는다. wrapper가
  exact marker를 만든 뒤 동일 command를 재시도하면 외부 효과를 반복하지 않고 marker proof로
  terminal result를 확정한다. hard crash 뒤 marker는 외부 운영자가 실제 workload terminal과
  output identity를 확인한 경우에만 만들며, marker proof 전에 fence를 해제하지 않는다.
- admin UI는 resource command slot 또는 create draft slot에 UUID와 submission fingerprint를
  함께 동결한다. response-loss/transport ambiguity에서는 같은 submission만 같은 UUID로
  재시도하며 내용이 달라지면 로컬에서 차단한다. 성공·확정 실패·인증 actor 전환 때 slot을
  해제한다.

### 1.8 좌표 · datetime
- WGS84 lon,lat. bbox=`min_lon,min_lat,max_lon,max_lat`. 목록 좌표는 평면 `lon`/`lat`.
  datetime ISO 8601 KST-aware.

### 1.9 파라미터 규약 (🔁 ADR-048 — T-216f 적용 완료)
- **bbox 분리 float 4개로 통일**(`search`의 CSV `bbox` 제거 — clean cut, 적용 완료).
- 다중값 필터는 단수 반복(`?kind=a&kind=b`/`category`/`provider`/`status`).
- lifecycle 상태 필드 `status`로 통일(`import-jobs`/`offline-uploads`/`feature-update-requests`
  의 `state` 개명; `severity` 별개 축). issue/violation noun은 외부 표면에서 `issue_*`.
- 범위 `min_*`/`max_*`, 시각 `*_from`/`*_to`, 정렬 `sort`(+`order`).

---

## 2. 엔드포인트 카탈로그 (목표 `/v1` 전 표면, #317 반영)

> 본 문서가 전 표면 계약 정본이다.

### 2.1 상태 확인 (비버저닝)
```
GET /health        GET /readyz        GET /version
```
`/readyz`는 DB와 PostGIS를 확인해 200 또는 503을 낸다. 본문에는 `ok`/`degraded`만 있고, 컴포넌트별 까닭은
`/v1/ops/health-deep`에서 본다.

### 2.2 `/v1/features/*` — 조회 (user+admin 공용)
```
GET /v1/features                        # page_size+cursor (T-216b 적용 완료; 구 limit-only 폐기)
GET /v1/features/search                 # q|bbox, page_size+cursor, meta.page.total opt-in
GET /v1/features/in-bounds              # clusters[](cluster_key=행정코드)/items[], max_items cap, match/exclude 선택자(ADR-134)
GET /v1/features/nearby                 # 반경, page_size+cursor, distance_m
GET /v1/features/nearby/by-target       # 등록 POI cache target 주변
GET  /v1/features/{feature_id}          # 단건 상세
GET  /v1/features/{feature_id}/observations/{source_entity_key}/history
GET  /v1/features/{feature_id}/boundaries           # 국가유산 지정·보호구역 도형(다른 기관 자료)
GET  /v1/features/{feature_id}/contained-features   # area 안의 점 feature
GET  /v1/features/{feature_id}/containing-areas     # 이 feature를 덮는 area (역방향)
GET  /v1/features/containing-areas?lon=&lat=        # 좌표를 덮는 area
GET  /v1/features/rail-stations?identity_key=        # transport 역 키로 역 장소 찾기(반복, 1~20개)
POST /v1/features/batch                 # trip_card 5-state batch, cap≤200 (ServiceToken)
```
- **보조 자료**(2027-01-02): 상세의 `supplements`는 다른 기관의 자료를 자료별로 묶는다(이름, 출처 표기, 기준일,
  `details`). `details`의 모양은 자료마다 다르고 모르는 칸은 무시한다. 도형은 크기 때문에 상세에 싣지 않고
  `/boundaries`로 따로 준다. 많아서 뒤를 자르면 `is_truncated`, 점이 많아 단순하게 만든 경계는 `is_simplified`가
  참이다. 규칙은 [문화유산·관광 보강 자료](../etl/tourism-supplements.md).
- **containing-areas**(2026-11-27): 점(또는 feature 대표점 `coord`)을 **덮는**(`ST_Covers`, 경계 위
  포함) 공개 area를 작은 면 먼저 돌려준다. query `area_kind`(반복, `AreaKind` 값 — `national_park`·
  `protected_area`·`hazard_zone`…), `page_size`(1~50, 기본 20). item은 `feature_id`·`name`·`category`·
  `area_kind`(열린 집합 — 모르는 값은 일반 area)·`boundary_source`·`area_square_meters`·marker. feature 기준 조회는
  그 feature가 area면 자신을 빼고, 대표 좌표가 없으면 200 + 빈 `items`(`lon`/`lat` null). 좌표 조회는 lon 124~132·
  lat 33~39.5 밖이면 422. **대표점 한 점 기준이다** — 점 feature(place·event)용이며, route·area의 대표점은 기하
  무게중심(국립공원은 면 위 anchor)이라 선·면 전체의 포함 관계가 아니다. cursor가 없다(중첩은 실측 한 자릿수,
  상한 50). "○○국립공원 안" 표시는 `area_kind=national_park&area_kind=protected_area(&area_kind=hazard_zone)`를
  명시한다(작은 면 먼저라 필터 없이 부르면 해수욕장·야영장 면이 앞에 섞인다). 공간 술어는
  `feature.feature_areas`의 부분 GiST(`idx_feature_areas_geom_gist`, `public_ready`)를 타고 4326 그대로다
  (ADR-012, `tests/integration/test_areas_containing_point.py`의 EXPLAIN 시험). 소비자는 `hazard_zone`만
  경고 표시로 다룬다. 공개 상세(`GET /v1/features/{feature_id}`)는 `area_kind`·`route_type`(detail 값의
  사본, 해당 kind가 아니면 null)을 함께 싣는다. 상세 ETag는 `row_revision` 기반이라 배포 직후 304 재검증 소비자는 새
  필드 없는 본문을 들고 있을 수 있다 — 없으면 `detail.area_kind`를 읽는다.
- **rail-stations**(2026-12-23): transport의 역 키(`transport_ref.lines[].identity_key`와 같은 형식)를 한 번에 20개까지 받아 그 역의
  `feature_id`, `name`, 좌표를 준다. 공개 장소가 없는 키는 결과에서 빠지며 오류가 아니다. PinVi가 앞뒤 역 이름을 누를 수 있는지
  정할 때 쓴다. 역은 약 1,300곳이라 분류 색인으로 좁혀 읽고 새 색인은 두지 않는다.
- 공개 지도 범위 조회의 Concierge 영상 후보는 이름·범주·도로명·좌표가 같고 조회 조건에 맞는 공개 후보 중 가장 작은 ID만 표시한다.
  단건 상세의 `detail.videos[]`는 같은 후보군의 영상 ID(`video_id`), 제목(`title`), 채널(`channel`),
  중복을 뺀 시작 시각 목록(`starts`)이다. 영상 변경은 ETag에도 반영한다. 영상이 없으면 필드를 생략한다.
- 단건과 batch의 각 Feature 상세는 `curations[]`와 `observations[]`를 함께 반환한다.
  `observations[]`는 Feature에 연결된 provider entity별 **현재 immutable payload 전부**이며,
  여러 `source_role='primary'` 관측도 버리지 않는다. payload의 과거 version은
  `/{feature_id}/observations/{source_entity_key}/history`에서 `page_size`(기본 50, 최대 200)+
  `cursor`로 최신순 조회한다.
- 관측 DTO는 entity/record 식별자, `raw_data`와 hash, 원천 이름·주소·좌표, entity/record
  관측 시각, Feature link의 role·match method·confidence·primary 여부를 함께 반환한다.
  history 정렬 키는 `record_last_seen_at DESC`, `fetched_at DESC`, `imported_at DESC`,
  `source_record_key DESC`이고 cursor는 해당 `feature_id`/`source_entity_key`에 묶인다.
  잘못되거나 다른 관측에 재사용한 cursor는 422, 첫 page에 해당 link가 없으면 404이며,
  마지막 cursor 다음은 200과 빈 `items`다.

#### Weather 표면 제거(ADR-105)

- 옛 `POST /v1/features/weather/batch`(T-VN-16A/C), `GET /v1/features/{feature_id}/weather`,
  `.../weather/snapshot`과 지도 목록의 `weather_summary` 필드는 ADR-105로 제거했다. Map은
  weather kind를 적재하지 않으며, 날씨 소비자는 kor-travel-weather API를 쓴다. `kind='weather'`
  정의(enum·CHECK 값)는 남으므로 일반 조회는 그런 행을 일반 Feature로 다룬다.
- ⚠️ `/tripmate/*` namespace **제거**(kor-travel-map은 PinVi 전용이 아니다). batch는
  `POST /v1/features/batch`(service read, ServiceToken)로 일반화, `/tripmate/
  feature-update-requests*`는 #317로 `/v1/admin/*`에 이미 이전(중복 C2 해소).

### 2.4 참조 데이터
```
GET /v1/categories                       GET /v1/providers/{provider}/last-sync
GET /v1/providers                        # 전 provider×dataset 신선도 목록 (T-217g, D-07)
```
- `GET /v1/providers`(T-217g): `provider_sync_state` 전량을 `data={items:[...]}`로 반환
  (provider/dataset_key/sync_scope/status/last_success_at/last_failure_at/
  consecutive_failures, 내부 cursor 비노출). provider×dataset 조합이 유한해
  `/v1/categories`처럼 비페이지네이션 bounded reference 패턴. 외부 소비자 상태판용이며,
  admin 운영 화면은 더 완결된 `/ops/datasets` 계약을 사용한다. 빈 환경은 200 + 빈 `items`.

### 2.4.1 `/v1/public/*` — 공개 해수욕장/축제 뷰 (PinVi T-130)

PinVi T-130(`/public/*`)이 요구하는 해수욕장/축제 공개 조회 뷰의 제안 사양은
[`docs/architecture/public-views-api.md`](public-views-api.md)를 따른다. T-222b(2026-06-12)부터
이 표면은 `openapi.user.json` 사용자 profile과 `@kor-travel-map/map-user-client` 생성 타입에
포함한다.

엔드포인트:

```
GET /v1/public/beaches
GET /v1/public/beaches/map-markers
GET /v1/public/beaches/{feature_id}
GET /v1/public/festivals/monthly
GET /v1/public/festivals/map-markers
GET /v1/public/festivals/{feature_id}
```

핵심 결정 전제:

- 해수욕장 판별은 category 단일값이 아니라 해양수산부 해수욕장 원천(`khoa_beaches`) primary 연결이다(2026-12-04,
  종전 `detail.place_kind='beach'`).
  KHOA provider category는 DA-D-07로 `01050100`(`TOURISM_NATURE_BEACH`)로 정렬됐다
  (구 `01020300`은 오분류, 구 feature는 alembic 0027로 정리).
- 수질/KHOA index 필드는 schema에 nullable/빈 배열로 열어 두되,
  값 projection은 후속 marine 확정 후 채운다. 옛 `latest_weather` 필드는 값을 채운 적 없이
  ADR-105로 제거했다.
- 축제 월별 뷰는 `EventDetail.starts_on`/`ends_on` 기간 겹침으로 집계한다.

### 2.4.2 (제거) 공개 weather forecast/history API

ADR-062의 `/v1/features/weather/forecast`, `/v1/features/{feature_id}/weather/forecast`,
`/v1/features/weather/alerts`, `/v1/admin/features/weather/alerts`는 ADR-105로 제거했다.
기상 예보·특보는 kor-travel-weather가 소유한다.

### 2.4.3 `/v1/curations*` — 테마형 큐레이션 (collection/item)

세계음식점, 독립서점, 카페가 있는 서점, 도서관, 무장애 관광지 같은 테마형 source는
[`docs/curated-features.md`](../curated-features.md)의 collection/item 계약을 따른다.
PinVi는 service detail-snapshot 표면을 읽어 `app.curated_trip_plans` /
`app.curated_plan_pois`로 복사한다. PinVi의 `/notice-plans`는 호환 API alias일
뿐 신규 정본명이 아니다.

> T-VN-40C(alembic `0225`)가 legacy overlay 표면
> (`GET /v1/curated-features*`, `/v1/curated-sources`, `/v1/curated-themes`)을 물리
> 삭제했다. 그 계약 원문은
> [`docs/archive/curated-features-legacy-overlay.md`](../archive/curated-features-legacy-overlay.md).

공개 read 표면은 `openapi.user.json` 사용자 profile과
`@kor-travel-map/map-user-client` 타입에 포함한다.

```
GET /v1/curations
GET /v1/curations/collections
GET /v1/curations/collections/{collection_id}
GET /v1/curations/features/{feature_id}
```

공개 목록은 표시 텍스트와 cursor만 받는다. `theme_id`, `source_id`,
`provider_dataset_id` 같은 내부 identity 필터는 admin 표면에만 둔다. 응답의 판별 union과
strict nested projection은 알 수 없는 kind/필드를 fail-closed 처리한다(T-VN-05R).

write/admin 표면은 `/v1/admin/curations*`(collection/item)과
`/v1/admin/curated-{themes,sources,source-rules}`(catalog)로 둔다.

### 2.4.4 `/v1/curations*` — collection/item 큐레이션 (ADR-063)

연도별 한국관광 100선, 국가유산 방문 캠페인, 스탬프투어처럼 같은 Feature가 여러
회차·코스·공식 목록에 포함되는 데이터의 정본 read 표면이다. 하나의 Feature marker/목록
행에 관련 membership을 `curations[]`로 모두 묶어 반환한다.

```
GET /v1/curations                            # Feature별 group, page_size+cursor
GET /v1/curations/collections                # 공개 collection 목록, page_size+cursor
GET /v1/curations/collections/{collection_id}# collection + included item 전체
GET /v1/curations/features/{feature_id}      # Feature + 공개 membership 전체
```

`GET /v1/curations`는 `theme_slug`, `edition_key`, `provider`, `q`, 분리 bbox 4개,
`page_size`(기본 100, 최대 500), `cursor`를 받는다. 필터는 반환할 Feature group을 고르는
조건이고, 선택된 group의 `curations[]`는 그 Feature의 관련 공개 active membership을
모두 보존한다. 응답 item은 `{feature, curations, curation_count}`다. marker 수와
membership 수를 구분하므로 같은 장소가 2023~2024·2025~2026 회차에 모두 속해도 marker는
하나이고 상세 정보는 둘 다 보인다.

`GET /v1/curations/collections`는 `theme_slug`, `edition_key`, `provider`, `q`,
`page_size`(기본 200, 최대 500), `cursor`를 받는다. 정렬과 cursor 경계는
`updated_at DESC, collection_id DESC`이고 잘못된 cursor는 422다. public 목록·상세는
`status=published`, `visibility=public`, 미보관 collection만 대상으로 하며 상세 item도
미보관 `status=included`만 반환한다.

collection 상세의 item은 `feature_id`가 nullable이다. 기존 Feature와 안전하게 연결하지
못한 공식 항목도 `place_name`, `address_hint`, 원천키와 함께 반환한다. 미연결 항목에는
Feature 좌표·category가 없으며 임의 인접 위치로 대체하지 않는다. Feature별 group과
Feature 상세에는 연결된 item만 나타난다. 공개 item은 source record identity와 자유형
`metadata`를 반환하지 않는다. 동일 저장 row를 쓰더라도 admin collection/item DTO는 별도
타입으로 `source_record_key`와 `metadata`를 보존한다. public DTO가 admin DTO의 base class가
되거나 그 반대가 되는 상속 구조는 금지한다. public collection summary의 `item_count`는 실제
반환 가능한 active `included` item 수만 뜻하며 후보·거절 건수와 `public_item_count`는
노출하지 않는다. admin summary는 전체 active `item_count`와 공개 가능한
`public_item_count`를 함께 반환한다. 연결 Feature가 hidden/deleted로 바뀐 public
collection item은 공식 `place_name`/`address_hint`는 보존하되 Feature ID·본문·좌표·주소·
source record 연결을 제거한 미연결 item으로 투영한다.

연결된 public item은 현재 `feature_id`와 exact하게 결박된 accepted link decision이
있어야 한다. `address_hint` 후보, decision 없는 link, migration이
`legacy_unattributed`로 분류한 기존 link는 공개하지 않는다. Admin item은
`current_import_row_id`, `accepted_link_decision_id`, `link_match_basis`,
`link_resolver_version`, `link_evidence`, `link_actor`, `link_decided_at`을 반환한다.
CSV commit 응답은 새 append-only receipt의 `import_batch_id`를 반환하고 dry-run은 null이다.
multipart의 선택 `provenance_file`은 CSV digest·ordered identity를 commit 전에 strict
검증해 각 durable import row의 provenance로 같은 transaction에 저장한다. official
resource collection은 sidecar가 없거나 검증에 실패하면 import 전체를 거부한다.
`GET /v1/admin/curations/import-batches/{import_batch_id}`와
`GET /v1/admin/curations/items/{curation_item_id}/current-import-row`는 batch와 current row
payload/provenance를 admin에 반환한다.

`GET /v1/admin/curations/link-audit`는 현재 연결됐지만 공개 승인에 쓸 수 없는
provenance-less/legacy item을 `(collection_id, curation_item_id)` stable cursor로 조회하고
`has_more`/`next_cursor`를 반환한다. limit 잘림을 전체 `count`로 오해하게 만들지 않는다.

### 2.5 `/v1/admin/*` — 운영자 (인프라 SSO + kill-switch)
```
GET    /v1/admin/features                              # 목록(page_size+cursor)
GET    /v1/admin/features/in-bounds                    # raw bbox items/cluster(3축 AND 반복 필터)
GET    /v1/admin/features/{feature_id}                 # 상세
GET    /v1/admin/features/{feature_id}/revision        # row_revision + raw strong ETag 편집 기준
GET    /v1/admin/features/{feature_id}/price           # 비공개 포함 admin price card
POST   /v1/admin/features                              # ✅#317 단건 생성(K-15)
PATCH  /v1/admin/features/{feature_id}                 # ✅#317 수정
DELETE /v1/admin/features/{feature_id}                 # ✅#317 soft delete
PATCH  /v1/admin/features/{feature_id}/state            # publication/quality patch 또는 retire(If-Match)
POST   /v1/admin/features/{feature_id}/state/reactivate # 현재 source 증거를 요구하는 재활성
GET    /v1/admin/features/{feature_id}/state/transitions # append-only 상태 전이 이력
POST   /v1/admin/features/{feature_id}/field-overrides        # T-VN-36 typed field override author(If-Match)
POST   /v1/admin/features/{feature_id}/field-overrides/revoke # T-VN-36 override 철회 → base 복귀(If-Match)
# T-VN-36(0104)이 whole-row 변경요청 모델을 제거했다. 아래 3개는 더 이상 없다:
#   POST /v1/admin/features/change-requests/{request_id}/{approve,reject}
#   GET  /v1/admin/features/change-requests
GET/POST /v1/admin/offline-uploads  (+ {upload_id}[/preview|/validate|/validation|/load])
DELETE /v1/admin/offline-uploads/{upload_id}           # ✅#397 정리 lifecycle(진행중 409·객체 best-effort 삭제)
GET    /v1/admin/poi-cache-targets
GET/PUT/DELETE /v1/admin/poi-cache-targets/{external_system}/{target_key}  # 복합 자연키 + ETag/If-Match 삭제
# T-214f의 PinVi 직접 write 금지는 ADR-081이 service route에 한해 supersede한다.
# PinVi는 admin/AdminBFF를 사용하지 않고 아래 ServiceToken resource만 사용한다.
GET/POST /v1/admin/backups   GET /v1/admin/backups/{backup_id}
DELETE /v1/admin/backups/{backup_id}                   # 🆕 정리 lifecycle
GET    /v1/admin/backups/history   GET /v1/admin/backups/history/{role}/{backup_id}[?verify=true]
#   Manager가 공용 엔진(manifest v1)으로 만든 map_app·map_dagster DB 백업 이력 — 읽기 전용.
# retired POST /v1/admin/restore/{backup_id}[/swap]는 OpenAPI 밖 compatibility URI이며
# 인증 뒤 410 RESTORE_UNSUPPORTED만 반환한다. 복원 교체는 Manager만 실행한다
# (docs/backup-restore.md §공용 엔진 v1 DB 백업 이력).
GET    /v1/admin/features/dedup-reviews   PATCH /v1/admin/features/dedup-reviews/{review_id}        # 🔁 복수+param
GET    /v1/admin/features/enrichment-reviews   PATCH /v1/admin/features/enrichment-reviews/{review_id} # 🔁
GET    /v1/admin/issues   GET/PATCH /v1/admin/issues/{issue_id}                  # 🔁 noun 일치

GET    /v1/admin/curations                              # collection 목록/필터
POST   /v1/admin/curations                              # theme·title·edition 포함 수동 생성
GET    /v1/admin/curations/{collection_id}              # 미연결 포함 item 전체
PATCH  /v1/admin/curations/{collection_id}              # 제목/회차/상태/공개범위 수정
DELETE /v1/admin/curations/{collection_id}              # collection soft archive
POST   /v1/admin/curations/{collection_id}/items        # Feature 연결 또는 미연결 item 수동 추가
PATCH  /v1/admin/curations/{collection_id}/items/{curation_item_id} # item 부분 수정/Feature 연결 해소
DELETE /v1/admin/curations/{collection_id}/items/{curation_item_id} # item soft archive
GET    /v1/admin/curations/import-template.csv          # UTF-8 BOM CSV 양식 다운로드
POST   /v1/admin/curations/import?dry_run=true|false    # CSV preview/원자적 authoritative replace
```

#### 관리자 Feature 검색 범위와 중복 검토 읽기

`GET /v1/admin/features`와 전용 service 읽기 `GET /v1/service/admin-features`는
`search_scope=all|feature`를 받는다. feature는 이름·주소·UUID/legacy alias만 검색한다.
기본 all은 거기에 원천 식별자(`source_entity_id`, 현재 record의 `source_record_key`)를 더한다.
원천 JSON 본문(`raw_data`)은 어느 범위에서도 검색하지 않는다(#1475 — 인덱스로 받을 수 없는
505 MB 전 스캔이 검색 시간의 대부분이었다). parameter·기본값은 그대로다.
PinVi 후속 소비자 PR은 기본 관리자 장소 검색에 feature 범위를 명시적으로 선택한다.
두 범위 모두 기존 필터·정렬·cursor와 현재 원천 head의 provenance를 유지한다.

`GET /v1/ops/dedup-reviews`는 기존 중복 검토 목록 DTO와 필터를 제공한다.
인증은 기존 `require_ops_operator`의 trusted Admin BFF 또는 ops token + `ops:read`다.
public/service token과 cancel token은 이 목록을 읽을 수 없다.
이 읽기 표면에는 판정·병합 mutation이나 detail write route를 만들지 않는다.
기존 `/v1/admin/features/dedup-reviews/{id}`의 쓰기 인증·멱등 계약은 그대로다.

### 2.6 cache target service stream (ADR-081, T-VN-41 producer foundation)

```text
PUT|GET|DELETE /v1/service/cache-targets/{external_system}/{target_key}
POST /v1/service/refresh-requests
GET  /v1/service/refresh-requests/{request_id}
GET  /v1/service/cache-target-streams/{external_system}
POST /v1/service/cache-target-streams/{external_system}/restore-fences
POST /v1/service/cache-target-event-claims
POST /v1/service/cache-target-event-acks
POST /v1/service/cache-target-event-nacks
GET  /v1/service/cache-target-event-dead-letters/{event_id}
POST /v1/service/cache-target-event-dead-letters/{event_id}/replays
GET  /v1/service/cache-target-snapshots/{external_system}
POST /v1/service/cache-target-reconciliations
POST /v1/service/cache-target-reconciliations/{request_id}/seals
GET  /v1/service/cache-target-reconciliations/{request_id}/snapshot
POST /v1/service/cache-target-reconciliations/{request_id}/completions
```

모두 `X-Kor-Travel-Map-Service-Token`을 쓰되 token principal의 `consumer_id`와 external system을 exact
결박한다. 한 canonical `(consumer_id, sorted external_systems)` binding은 다음 네 역할을 각각 정확히
하나 갖는다.

| 역할 | exact scope 집합 | 호출 |
|---|---|---|
| command | `{cache-target:command}` | source PUT/DELETE, refresh create |
| consumer | `{cache-target:read, cache-target:claim, cache-target:ack, cache-target:nack, cache-target:snapshot}` | source/stream/refresh read, relay, snapshot/completion |
| restore | `{cache-target:restore-fence}` | restore fence |
| recovery | `{cache-target:recovery, cache-target:recovery-replay}` | reconciliation begin/seal, dead-letter read/replay |

scope 목록의 순서는 의미가 없지만 exact 집합 밖 mixed/partial/extra profile, 역할 누락·중복, 비정렬 system
allowlist는 기동을 막는다. 서로 겹치지 않는 complete binding 여러 개는 서로 다른 `consumer_id`에만
허용한다. 한 consumer가 여러 system을 소비하면 한 sorted union binding으로 표현하며 같은 consumer의
분할 binding은 기동을 막는다. external system 소유권, token digest, `principal_id`는 전역 unique다.
역할 digest는 public VWorld/API key를 포함한 다른 configured credential digest와도 달라야 한다. 각
service operation은 OpenAPI `x-required-service-scope`로 요구 scope를 노출하고 runtime도 같은 inventory의
exact scope를 전달한다. wrong-role은 metadata/domain service 호출 전에 `403`이다. request-bound
reconciliation은 scope-only 검사 → metadata 조회 → consumer/external-system 결박 순서다. 기존
`cache-target:consumer` umbrella는
enum·validator·인증 fallback에서 clean cut 제거한다. command principal도 consumer·snapshot·restore·
recovery 경로를 호출할 수 없다. command writer가 PUT/DELETE 후 source GET으로 CAS를 이어가거나 refresh
`Location`을 polling할 때는 consumer credential로 전환한다. PinVi에 admin proxy secret이나 ops mutation
권한을 주지 않는다. ACK처럼 external system이 없는 mutation은 `consumer_id`의 전역 단일 binding 소유권과
claim 결박으로 cross-binding을 막고, NACK처럼 system이 있는 mutation은 allowlist도 직접 검사한다.
`external_system`과 `target_key`는 trim된 Unicode NFC canonical identity만 허용한다. `target_key`는
source path/body와 `cache_target_keys` scope에서 모두 512자 이하이다. repository와 DB CHECK도 같은
규칙을 강제하며, 비정규 service/admin/ops 입력은 `422 VALIDATION_ERROR`다. NFC-equivalent 두 문자열이
서로 다른 durable head/request가 된 뒤 Merkle identity나 refresh lookup에서 충돌할 수 없다. refresh
`target_keys`는 1~500개의 중복 없는 canonical key 배열이며 중복도 service 호출 전에 `422`로 거부한다.

restore-fence `201`의 `data`는 새 stream control과 함께 `fence_id`, 직전 epoch/control version,
`invalidated_claim_count`, `superseded_delivery_count`, `superseded_reconciliation_count`, nullable
`superseded_reconciliation_request_id`를 반환한다. fence는 active `preparing|running`
reconciliation을 terminal `superseded`/`restore_fenced`로 원자 종결한다. exact Idempotency-Key replay는
최초 count/UUID/version을 그대로 반환하며 구 request의 snapshot/seal/completion은
`RECONCILIATION_SUPERSEDED` `409`다.
HTTP DTO는 `superseded_reconciliation_count == 0` iff request ID가 `null`, count가 `1` iff
request ID가 UUID인 상관 불변식을 after validator로 강제한다. OpenAPI 3.1 schema도 object-level
`oneOf`의 `0/null`, `1/format: uuid` 두 branch로 같은 관계를 기계 검증 가능하게 고정한다.
`GET /v1/ops/cache-target-operations/{operation_id}`의 status는 자유 문자열이 아니라 reconciliation
`preparing|running|succeeded|failed|superseded`, delivery
`pending|leased|retry|dead|delivered|superseded`, admin 접수 `accepted`의 합집합 enum이다. 응답
`operation_id`는 UUID이며 non-UUID producer 결과는 응답 직렬화 전에 fail-close한다.

target create는 `If-None-Match: *`, update/delete는 직전 GET/성공 응답의 raw strong ETag를
`If-Match`로 보낸다. `source_generation`은 ETag나 queue generation을 대체하지 않는다. `412`는
자동 rebase하지 않고 snapshot reconcile 뒤 새 command로 해결한다. 모든 네트워크 재시도 command는
UUID `Idempotency-Key`와 canonical body fingerprint를 사용하며 same key/different body는 `409`다.
DELETE exact replay `200`은 tombstone head의 nullable identity를 반환하지 않고, 최초 DELETE가 만든
historical `target_id`와 post-delete strong ETag를 immutable source receipt에서 그대로 반환한다.
mutation 응답 DTO는 `target_id`, `entity_tag`, 양의 `target_sequence`를 required non-null로 강제해
`restore_epoch + source_generation + target_sequence + target_id` generation 4-tuple을 완성한다. GET read
projection만 tombstone의 nullable identity와 `target_sequence`를 허용한다. 이 ETag는 삭제된 incarnation의
재생 영수증이며 후속 create/update precondition으로 재사용하지 않는다.

restore fence는 직전 stream ETag를 요구한다. 성공 transaction은 epoch N+1, 기존 claim 무효화,
barrier receipt와 구 epoch의 모든 `pending|retry|leased|dead` delivery를 terminal `superseded`로
종결한다. `delivered`는 보존하며 exact fence replay는 delivery version을 다시 증가시키지 않는다.
claim은 external system별 현재 restore epoch의 global stream 하나를 lease하고 ACK는
claim의 external-system-scoped `relay_order` contiguous prefix만 전진한다. 번호는 global sequence에서
전역 unique하게 배정되지만 서로 다른 stream 사이의 commit 순서를 뜻하지 않는다. NACK permanent/max-attempt는 dead letter로
stream을 막으며 뒤 순서를 건너뛰지 않는다. 첫 미ACK이 아닌 event를 dead 전이하려면 앞 prefix를
먼저 ACK해야 하고 그렇지 않으면 mutation 없이 `409`다. replay는 같은 immutable event identity와
fingerprint만 재활성화한다.

ops stream status는 backlog/dead/delivered와 별도로 누적 `superseded_count`를 반환한다. 과거 epoch의
superseded dead는 dead-letter GET/list/replay와 reconciliation dead 0 gate에서 제외되며, 현재 epoch의
dead만 새 epoch consumer를 차단한다.

snapshot page는 `snapshot_id`, `restore_epoch`, `high_watermark_cursor`, `count`, `merkle_root`가
끝까지 고정되며 `created_at`/`expires_at`으로 cursor의 실제 수명을 함께 공개한다. 첫 page의 immutable
header/item INSERT와 성공 응답은 하나의 route transaction으로 commit한다. 동일 stream/version의
유효한 일반 snapshot은 내부 header에 global cursor와 분리 저장한 source-material
`cache_target.state_applied` watermark 및 restore epoch가 현재 값과 exact할 때 재사용한다. 별도 stream
`FOR SHARE` barrier statement가 기존 outbox writer 완료 뒤 identity/head를 읽고 새 writer를 막는다.
모든 outbox event writer transaction은 head/target/link 접근 전에 stream을 `FOR UPDATE`로 잠그고
stream → head/target/link 순서를 지킨다. 여러 system이면 정렬 순서로 stream을 먼저 모두 잠가 각
external system cursor를 해당 stream의 commit-safe contiguous prefix로 만든다.
`relay_order`는 Identity/default가 아니라 DB trigger가 stream lock 획득 뒤 명시적 sequence에서 배정한다.
application 사전 잠금은 교착 방지, trigger는 모든 insert의 allocation 순서 강제를 각각 소유한다.
link/refresh/stream-reconciled event는 재사용을 깨지 않는다. 재사용 cursor는
현재 outbox exact max가 아니라 immutable safe replay lower-bound일 수 있으므로 consumer가 이후 event를
다시 읽어 중복을 제거한다. server handoff 직전 75분 floor를 통과하지 못한 수명 부족과 생성 경합은 각각
`503 snapshot_ttl_too_short`, `503 snapshot_busy`와 `Retry-After: 1`로 실패한다. consumer는 실제 수신
시 60분 floor를 다시 검사한다.
barrier/첫 stream lock wait는 5초, snapshot statement는 5분으로 제한한다. server cursor의 statement
timeout은 각 `FETCH`마다 재적용되므로 generic 첫 barrier 또는 seal/request 첫 lock부터 두 scan, 모든
INSERT와 receipt 조회까지 별도 누적 5분 deadline을 적용한다. 초과는 각각
`503 snapshot_barrier_timeout + Retry-After: 1`, `503 snapshot_build_timeout + Retry-After: 300`
으로 반환한다. build timeout만 예산값을 쓰는 이유는 그 요청이 예산을 **통째로 태웠기**
때문이다 — 1초 뒤 재시도는 즉시 advisory lock을 다시 잡고 같은 예산을 또 태워 그 stream을
barrier를 놓지 않는 100% duty cycle로 물린다.

reuse miss 뒤 system별 미만료·미참조 generic snapshot이 이미 2개면 세 번째 복사를 만들지 않는다.
가장 오래된 expiry까지 `429 snapshot_capacity_exceeded + Retry-After`로 대기시켜 유효 cursor를 보존하고
live generic 저장량을 stream cardinality의 2배로 제한한다. request-bound snapshot은 이 count에서 제외한다.
단일 snapshot은 server cursor 두 번 순회와 incremental Merkle로 process memory를 `O(log N)`에
가깝게 유지한다. item **500,000**개 또는 canonical material **56 MiB**를 넘으면 header/item 부분
material을 만들지 않고 각각 `413 snapshot_item_limit_exceeded`,
`413 snapshot_byte_limit_exceeded`로 실패한다.

**두 상한은 모두 시간 방어선이다** — admission이 받아들인 크기는 build 예산의 절반 안에
끝나야 한다. n150 실측(`docs/reports/t-vn-41s-budget-ceiling-2026-08-21.md`)에서 500,000은
123.0초로 예산 300초의 41%다. byte 상한이 따로 있는 이유는 `target_key`가 계약상 512자까지
허용돼 같은 item 수에서도 재료량이 16배 흔들리기 때문이며, 정상 폭(103 B/item) stream에서는
item 상한이 먼저 걸린다. 두 관계는 CI가 지킨다
(`test_snapshot_item_limit_fits_the_shipped_build_budget`,
`test_material_byte_limit_fits_the_shipped_build_budget`).

413은 `Retry-After`가 없는 terminal이다 — stream을 나눠 다시 요청해야 한다.

**material/receipt 분리(T-VN-41S, migration `0231`)**. 고정한 source membership은 `material`이 소유하고,
`snapshot_id`는 "누가 언제 그것을 받아갔는가"를 적는 immutable **receipt**다. generic page와 two-phase
reconciliation seal은 같은 material을 **양방향으로** 공유하되 각자 receipt를 만든다. 그래서 세 가지가
consumer에게 보인다.

- 같은 source 상태를 다시 요청하면 `snapshot_id`는 **달라진다**. 같은 것을 받았는지는
  `merkle_root`/`count`로 판정한다. `high_watermark_cursor`는 같은 material을 재사용하는 동안
  같지만, GC/compaction이 그 material을 거둬 간 뒤 다시 만들면 더 높은 값이 나온다 — 여전히
  안전한 lower-bound다.
- 재사용해도 `expires_at`은 물려받지 않고 매번 full TTL로 시작한다. 그래서 "잔여 TTL이 75분 넘는
  material만 재사용한다"는 앞선 문턱이 사라졌다.
- `high_watermark_cursor`는 material을 **처음 고정할 때** 관측한 값이다. 재사용 시점의 더 높은 값을
  주면 그 사이에 낀 비-membership event를 consumer가 건너뛴다.

만료·미참조 일반 snapshot만 bounded GC하며 reconciliation request가 참조하면 terminal 이후에도
보존한다. hourly background GC는 전역 try-lock, system round-robin, batch별 commit, 시간/statement/
no-progress 예산을 사용하고 종료 시 expired backlog와 total/unexpired/referenced count를 한 번만 기록한다.
같은 관측에 snapshot relation/index bytes, dead tuple, vacuum lag와 threshold reason을 기록한다.
실행당 기본 2백만 item은 설정 상한이며 n150 실측 처리량 보장이 아니다. 기본 STOPPED schedule은
production enable 전에 켜고 backlog 경보를 확인한다. 상세 계약은 ADR-081의 설계 문서
[cache-target-generation-outbox-protocol.md](cache-target-generation-outbox-protocol.md)가 정본이며 PinVi paired
contract checksum 통과 뒤에만 enable한다.

terminal reconciliation item compaction 뒤 그 receipt의 page는 retry 불가능한
`410 SNAPSHOT_MATERIAL_COMPACTED`와 보존된 snapshot ID/count/root/compacted 시각을 반환한다.
**compaction 판정은 만료 판정보다 앞선다** — compaction 후보는 정의상 미만료 receipt가 없으므로,
만료를 먼저 보면 이 410은 도달할 수 없다. 둘 다 참일 때 더 구체적인 쪽을 답한다.

compactor는 hourly GC batch의 한 단계다(별도 schedule을 두지 않는다). 보존 기간(기본 30일)을 넘긴
terminal reconciliation의 material을 표시하고 item을 bounded로 비운다. **receipt와 material row는
지우지 않는다** — `item_count`/`merkle_root`가 감사 증거다.

referenced snapshot은 reconciliation 감사 영수증이라 GC가 삭제하지 않는다. 따라서 job execution
metadata만 직전값으로 추정하지 않고, acquired GC run의 `Dagster run_id`와 referenced item/header count를
`ops.poi_cache_target_snapshot_gc_observations`에 기록한다. insert identity 순서는 GC 전역 lock 안의 실제
drain 순서이며 같은 run retry는 최초 관측치와 증가율 기준선 분류를 재사용한다. 최소 간격 미달이나
적격 baseline 또는 직전 acquired보다 동일/역행한 DB 시각 표본은 다음 증가율 기준선으로 승격하지
않아 짧은 재실행이 이후 급증을 흡수하지
않는다. 각 행은 이 적격 기준선과 별도로 직전 acquired count도 복사해, 짧은 표본 뒤 감소를 간격과
무관하게 탐지한다. overlap skip은 관측치를 만들지 않는다. 관측 이력은 기본 90일 보존한다.

hourly job은 현재 count와 직전 적격 baseline의 관측 시각·count·delta·시간당 증가율을 exact metadata로
남긴다. 두 관측 간격이 기본 300초 미만이면 증가율은 `not_observed`이며 임의 추정하지 않는다. 기본
ceiling은 referenced item 16,800,000/header 168, 증가율은 item 100,000/hour/header 1/hour다. 현재
PinVi의 단일 snapshot 최대 100,000 item과 hourly cadence에서 7일치 보존량을 초기 guardrail로 삼은
값이며, 다중 external system이나 reconciliation cadence 변경 시 run config에서 함께 조정한다. 어느
ceiling이든 초과하면 `referenced_alert=true`, exact reason 목록과 Dagster warning을 남기되 GC 성공을
실패로 바꾸거나 불필요한 retry를 유발하지 않는다. item/header 감소는 최소 간격과 무관하게 별도
inventory-loss reason으로 경보한다. overlap skip, acquired 후 관측 불능, 비전진 DB 시각은 threshold
false로 숨기지 않고 별도 observation issue reason과 warning을 남긴다. 첫 acquired run은 절대량
ceiling만 평가한다. 관측 테이블은 파생 데이터이므로 앱 rollback 때 보존하고 0078 이상으로 forward
recovery한다. 명시적 schema downgrade만 이를 폐기하며 재-upgrade 뒤 첫 run부터 기준선을 다시 만든다.

`cache_target.reconciled`의 payload는
`request_id`, `snapshot_id`, `actual_merkle_root`, `expected_merkle_root`, `status`, `version`
여섯 필드만 허용한다. `source_payload_fingerprint`는 `expected_merkle_root`와 같아야 하며,
request→fixed snapshot→terminal receipt 인과관계를 consumer가 검증할 수 있어야 한다.

초기 cutover는 service recovery principal의 2단계 reconciliation으로 수행한다.
`POST /v1/service/cache-target-reconciliations`는 UUID `Idempotency-Key`와 `If-None-Match: *`
(stream 없음) 또는 직전 stream control `If-Match`를 요구하고, claim을 끊고 stream을 fenced 상태로
만든 뒤 snapshot 없이 `preparing` request를 만든다. begin 응답의 `ETag`는 stream이 아니라
reconciliation request entity(`request_id:phase_version`)이며, fenced stream control ETag는 body
`stream_entity_tag`에 별도로 반환한다. PinVi writer는 이 fenced epoch에서 desired target/tombstone을
PUT/DELETE로 backfill한다.

`POST /v1/service/cache-target-reconciliations/{request_id}/seals`는 begin 응답의 reconciliation
`ETag`를 `If-Match`로 요구하고 UUID `Idempotency-Key`를 받는다. body의 `external_system`,
`consumer_id`, `expected_restore_epoch`, `expected_item_count`, `expected_merkle_root`를 현재 Map
source heads와 같은 transaction에서 비교한다. exact match일 때만 immutable fixed snapshot을 저장하고
request를 `running`으로 전환하며, seal 성공 응답의 `ETag`도 같은 reconciliation request의 새
phase version이다. mismatch는 snapshot 저장과 phase 전이를 rollback한 `412`이며 request는
`preparing`으로 남는다. 두 command 모두 body와 precondition header를 domain ledger fingerprint에
포함해 same-key/same-body exact response replay와 changed-body `409`를 보장한다.
seal·request-bound snapshot·completion은 먼저 저장된 reconciliation request metadata를 읽고,
그 metadata의 `consumer_id`와 `external_system`으로 ServiceToken principal을 검증한 뒤에만 body
값·ETag·snapshot checksum을 비교한다. 따라서 권한 없는 principal은 다른 system/request의 현재
snapshot identity나 checksum mismatch 세부 정보를 `412`로 관측할 수 없다.

admin reconciliation 시작은 destructive recovery gate를 요구하며 begin+seal을 한 transaction으로
수행하는 one-step convenience다. consumer completion은 `cache-target:snapshot` principal과
request/system/consumer/snapshot/epoch/root를 exact 결박하고 UUID Idempotency-Key로 terminal 응답을
재생한다. stream read의 active reconciliation descriptor는 `preparing|running` strict union이며
consumer는 `running` descriptor에서 request와 fixed snapshot identity를 발견한 뒤 request-bound
snapshot만 page한다. `preparing` request나 일반 snapshot read가 새로 만든 snapshot은 completion
근거가 아니다.

admin one-step reconciliation의 `CacheTargetOperationResponse.data.snapshot_id`는 해당 request가
생성·seal한 fixed snapshot UUID다. operation 조회도 같은 값을 유지하며, 아직 snapshot이 없는 service
begin `preparing` receipt에서는 `null`이다. isolated live gate는 요청 전에 주입된 snapshot ID를
재사용하지 않고 이 operation receipt의 ID와 최종 stream `last_snapshot.snapshot_id`를 비교한다.

PATCH/DELETE correction UI는 `GET .../{feature_id}/revision`의 body `row_revision`과 응답 header
`ETag`를 먼저 읽고, 이어서 `GET .../{feature_id}` detail의 `feature.row_revision`과 같을 때만
불변 `CorrectionBasis`를 확정한다. 둘이 다르면 경쟁 갱신이므로 제한 횟수만 다시 읽고 실패 시
쓰기 조작을 닫는다. `ETag`는 따옴표를 포함한 raw header 문자열을 그대로 보존해 `If-Match`로
전달하며 mutation 직전에 revision을 재조회하거나 최신값으로 자동 rebasing하지 않는다.

stale basis의 PATCH/DELETE는 `412 Precondition Failed`다. consumer는 draft를 보존하고 자동
재시도하지 않으며, 운영자의 명시적 reload가 성공한 경우에만 최신 detail과 새 basis로 교체한다.
이 규칙은 기존 REST/OpenAPI request·response schema와 DB schema를 변경하지 않는다.
- **backup 감사 actor**: backup create/delete의 managed-file registry event actor는 router
  body가 아니라 admin BFF 인증에서 얻은 `AdminProxyContext.actor`만 사용한다. restore/swap은
  request model·execution plan·managed-file event가 없고, retire URI는 인증 뒤
  `410 RESTORE_UNSUPPORTED`만 반환한다. standalone compose는 destructive enablement를 기본
  `false`로 해석하고 shell/root project interpolation 환경의 명시적 `true`만 허용한다.
  package API `env_file`은 compose opt-in 근거가 아니다. 승인된 Manager production 형상은
  별도 canonical literal `true`와 raw/resolved/runtime attestation을 소유한다(T-VN-H02R, #796).
- **admin 공간·카드 read**: admin 지도는 공개 `/v1/features*`를 재사용하지 않는다.
  `/v1/admin/features/in-bounds`는 typed core/subtype row를 직접 조회한다. lifecycle,
  publication, quality 반복 filter는 각 축 안에서는 OR, 축 사이는 AND로 item과 cluster에
  동일하게 적용한다. 응답의 `items`와 `clusters`는
  양 mode에서 모두 필수 배열이며 사용하지 않는 쪽을 `[]`로 반환한다. bbox 후보는 point의 `coord`와
  route/area의 exact geometry 교차를 함께 사용하고, cluster 귀속은 저장 canonical 행정코드로
  feature당 한 번만 계산한다. `/price` admin subresource도 public visibility와
  무관한 admin-any 대상만 명시적으로 읽는다. legacy `status`/삭제 timestamp는 상태 판단에 쓰지
  않는다. public endpoint와
  `feature.public_features`의 공개 술어는 변경하지 않는다(T-VN-04A, #741).
- **Feature update 감사 actor**: create와 run-now body는 `operator`/`actor` override를
  받지 않으며 포함하면 422다. 저장 `operator`는 인증된 admin proxy의
  `AdminProxyContext.actor`에서만 파생한다. 실행 계획 필드 외에 create body만 `reason`을
  받는다. run-now body는 빈 strict object이며 priority/reason을 바꾸거나 새 요청을 만들지 않고
  기존 canonical job의 최초 `dispatch_requested_at`만 기록한다. queued 재호출과 running 조회는
  같은 request를 `200`으로 반환하고 terminal 상태는 `409`다.
- **target-selector scope**: KMA grid 3종은 `provider_dataset` scope에서만
  `target_grids` 또는 `external_system:<name>`으로 선택한다. 이 pair를
  provider/dataset filter로 지정한 non-direct 요청은 `422`로 거절한다.
  non-direct 요청은 provider 또는 dataset_key filter를 하나 이상 요구해
  source record의 비지원 pair가 worker에서 늦게 실패하는 경로를 차단한다.
- **version 0/1 모델(#317)**: provider 적재=`data_origin='provider', data_version=0`,
  사용자 요청=`'user_request', data_version=1`, `feature.feature_versions` snapshot +
  `ops.feature_change_requests`. `KOR_TRAVEL_MAP_API_FEATURE_CHANGE_REVIEW_MODE=require_review|
  immediate`. provider 재적재는 version 1/ soft delete를 덮거나 되살리지 않는다.
- **큐레이션 수동 입력**: collection 생성은 기존 `theme_id` 또는 inline
  `theme_slug`+`theme_name`+`theme_group` 전체 중 하나를 요구하고 `title`, `edition_key`,
  source/status/visibility/metadata를 받는다. item은 `feature_id` 또는 `place_name` 중 하나가
  필요하다. DB 식별자인 collection/item/theme/source ID는 OpenAPI `uuid`이며 잘못된 값은
  DB까지 보내지 않고 422로 거절한다. 생성·`PATCH`는 active 상태만 받고 보관 전환은
  `DELETE`로 단일화한다. item `POST`는 create-only라 같은 active identity가 있으면 409다.
  item `PATCH`는 모든 표시·관계·상태 필드와 명시적 `feature_id=null`을 지원한다. 표시·
  identity·상태·metadata 같은 non-null 필드의 명시적 `null`은 422이며 주소 hint·item 설명·
  source record와 `feature_id`처럼 계약상 nullable인 필드만 연결 해소할 수 있다.
  `DELETE`는 `status=archived`와 `archived_at`을 기록한다. 같은 `external_item_id`를 여러
  Feature에 연결할 수 있지만, 같은 collection과 `external_item_id`의 연결 행과 미연결 행을
  동시에 두는 것은 422로 거절한다. admin collection 목록도
  `page_size`(기본 200, 최대 500)+`cursor`를 쓰며 status/visibility/theme/edition/provider/
  검색어와 `include_archived`를 지원한다. admin collection 상세는 보관 item까지 모두
  반환하고, admin Feature 상세의 `sources[]`는 entity별 현재 record 전부,
  `curations[]`는 보관되지 않은 collection/item의 연결 membership을 공개 상태와 무관하게
  모두 반환한다.
- **감사 필드 경계**: collection과 item의 `created_by`/`updated_by`는 요청 body/query가
  아니라 인증된 admin proxy context에서 정한다. admin collection/item DTO와 admin
  Feature 상세에는 이 두 필드를 노출하고, public collection/item DTO와 public Feature
  상세에는 노출하지 않는다.
- **CSV import**: UTF-8/BOM, 최대 2 MiB·2,000행·셀 10,000자. 정확한 20개 header는
  `resources/curations/template.csv`와 다운로드 endpoint가 정본이다. `dry_run=true`는
  구조 검증과 Feature 후보뿐 아니라 예상 `inserted`/`updated`/`removed`, 삭제 예정 item
  전체인 `removals[]`(`AdminCurationItemView`)를 반환한다. 형식 오류(`invalid_rows>0`)는
  commit 전체를 막고, 0건/복수 Feature 후보(`unmatched`/`ambiguous`)는
  `unresolved_rows`로 보고하되 공식 item을
  nullable `feature_id`로 저장한다. 이름 후보는 batch query로 찾는다. commit은 파일에
  포함된 collection을 원자적으로 replace하고 `inserted`/`updated`/`removed`를 반환하므로
  삭제·A→B·연결↔미연결 변경을 반영한다. 같은 파일을 다시 올리면 세 변경 수가 모두 0이고
  collection/theme/source/item의 `updated_at`도 불필요하게 바꾸지 않는다. 동시 import는
  transaction advisory lock으로 직렬화하고 대상 collection row lock을 UUID 순서로 잡는다.
  후보 해소 뒤 같은 source item이 연결·미연결로 섞이거나 같은 membership이 중복되면
  dry-run 행 오류로 표시하고 commit 전체를 422로 막는다. commit의 `removals[]`는 사전
  preview가 아니라 lock 안의 실제 `DELETE ... RETURNING` 결과이므로 `removed`와 항상 같다.

### 2.6 `/v1/ops/*` — 옵저버빌리티
```
GET  /v1/ops/health-deep · metrics · consistency/{reports,issues}
GET  /v1/ops/system-logs · api-call-logs
GET  /v1/ops/datasets · datasets/detail
PUT  /v1/ops/datasets/refresh-policy
POST /v1/ops/datasets/preview                        # fixture-only, 외부 호출 budget 0
GET  /v1/ops/pipeline/overview · executions · events · dagster-runs · schedules
GET  /v1/ops/pipeline/executions                     # root 목록 + current cancellation summary
GET  /v1/ops/pipeline/executions/{kind}/{execution_id}
                                                      # root 상세 + current member/run 결과
POST /v1/ops/pipeline/executions/import_job/{execution_id}/cancel
POST /v1/ops/pipeline/executions/update_request/{execution_id}/cancel
                                                      # root 계층 취소(kind=import_job|update_request)
PUT  /v1/ops/contract-fixtures/c6c-cancel-probe/{transaction_id}
GET  /v1/ops/contract-fixtures/c6c-cancel-probe/{transaction_id}
POST /v1/ops/contract-fixtures/c6c-cancel-probe/{transaction_id}/finalize
                                                      # Docker Manager `ops:fixture` 전용, service OpenAPI 정본
POST /v1/ops/pipeline/requests                        # 필수 UUID Idempotency-Key; 생성(201)/재생·활성 재사용(200)
POST /v1/ops/pipeline/requests/preview                # 비영속 실행 계획 미리보기(200)
POST /v1/ops/pipeline/requests/{request_id}/run-now   # 동일 canonical job 우선 dispatch(200)
WS   /v1/ops/live                                    # admin UI 실시간 invalidation 채널(WebSocket)
```

Dagster 실행·스케줄 조작, import job/event, 갱신 요청, provider 상태·정책은 위 두
canonical 그룹만 사용한다. C6B clean-cut 이후 `/ops/dagster*`, `/ops/import-jobs*`,
`/ops/import-job-events`, `/ops/providers*`, `/admin/features/update-requests*`,
`/admin/provider-refresh-policies*`는 존재하지 않는다.

`GET /v1/ops/{metrics,health-deep,system-logs,api-call-logs,consistency/*}`는
canonical 조작 표면과 동일하게 trusted admin BFF 또는 read token과 `ops:read` scope의
AND 결합만 허용한다. service token, cancel token, headerless 요청은 권한을 얻지 못한다.
OpenAPI full profile은 각 GET에 `AdminBFF OR (OpsToken AND OpsScope)`를 선언하고 user
profile에서는 ops 전체를 제외한다. PinVi 관측 consumer는 issue #392에서 같은 read
principal을 선전환하며, Map/PinVi exact heads는 C6c manifest v4의 동일 source pair로만
활성화한다.

T-VN-41F1J의 `contract-fixtures/c6c-cancel-probe` 3 route는 normal canonical ops나
AdminBFF가 아닌 Docker Manager의 exact `ops:fixture` principal만 받는다. AdminBFF나 PinVi에
이 route의 소비자 권한을 만들지 않는다. runtime full `openapi.json`과
`openapi.service.json`에는 포함하고 user profile에는 제외한다. `PUT`은 Map-generated job ID와
capability generation을 멱등 반환하고, `GET`은 durable state를 읽으며, `finalize`는 canonical
cancellation history를 지우지 않고 fixture만 terminal로 닫는다. consumed/finalized receipt는
Map이 검증한 immutable `canonical_unsafe_outcome`(exact `409`, code, root job, cancellation ID)을
반환하므로 Manager는 response loss 뒤 이를 durable evidence로 기록하고 cancel POST를 반복하지 않는다.
PinVi는 기존 import-job cancel route로 한 번만 호출한다. Manager 성공 판정은
`409 PIPELINE_CANCELLATION_UNSAFE` 하나이며 다른 status/code는 fail-closed한다. schema/state/재개 규칙은
[`c6c-cancel-probe-fixture.md`](c6c-cancel-probe-fixture.md)를 따른다.

`POST /v1/ops/pipeline/requests`의 응답에는 서로 다른 두 멱등성 결과를 항상 함께 둔다.
`idempotent_replay`는 동일 `Idempotency-Key` 요청 재생 여부이고,
`reused_active_request`는 새 key로 제출한 계획이 이미 실행 중인 같은 canonical 계획을
재사용했는지 여부다. 따라서 두 필드는 서로 대체하지 않는다. 같은 인증 actor namespace에서
같은 key의 body가 최초 요청과 다르면 기존 결과를 반환하지 않고
`409 FEATURE_UPDATE_IDEMPOTENCY_CONFLICT`로 거절한다. 다른 actor의 동일 key는 별도 요청이다.

- **Canonical provider operation(T-ADM-C3e, #679)**: schedule/manual/sensor/backfill
  feature-load는 Dagster run당 `import_job` root 한 건과 exact provider/dataset pair child로
  영속한다. correlation은 `(kind,id)`이고 `dagster_run_id`나 GraphQL 응답을 목록 cursor로
  쓰지 않는다. pipeline overview/timeline, datasets grid latest, datasets detail recent는 같은 C3b
  lineage/root projection을 소비한다. overview의 `operations_by_status`, `active_operations`,
  `failed_operations_24h`도 raw member가 아니라 canonical root를 한 번만 센다. provider와
  dataset filter를 함께 주면 같은 child pair가
  두 값을 모두 만족해야 하며 독립 배열의 cross-product는 금지한다.
- **Execution 응답 어휘**: root와 pair child lifecycle은 각각
  `queued|running|done|failed|cancelled`, C3d cancellation workflow/result, raw Dagster status,
  freshness, `trigger_kind`는 별도 필드다. `provider_datasets[]`는 exact pair와 nullable selected
  `sync_scope`, non-null selected member id와 status를 보존한다. feature-load run의
  `projected_job`은 root 자체로 고정하고 pair별 상태는 이 배열에서만 읽는다. datasets coverage는
  `db_recorded_canonical_operations`다. grid/detail은 같은 DB snapshot에서 가장 최근 terminal
  `latest_execution`과 queued/running 우선 `active_execution`을 따로 계산한다. 따라서 더 최신
  terminal root가 있어도 기존 active root를 가리지 않는다. detail의 `run_history`는
  `{items,next_cursor,canonical_url}`이고 URL은 `provider`·`dataset_key`·`sync_scope`를 함께 전달하며,
  일반 dataset과 orphan 기본 state는 선택 scope·typed `dataset_wide`·NULL pair를 같은 이력으로
  이어 간다. `sync_scope`만 단독으로 pipeline 목록에 전달하는 요청은 422다.
  상세 계약은 `docs/architecture/openapi-admin-contract.md` §7.2.1이다.
  raw status 필드명은 nullable `dagster_run_status`이며 engine create/start/finish 시각을 응답
  시각으로 사용한다. root progress는 완료 pair 비율, exact SUCCESS는 100이고 partial
  failure/cancel은 완료 비율을 보존한다.
- **Provider dataset scope 갱신(T-ADM-C45X-B, #686)**: request JSON의 nullable
  `sync_scope`는 운영자가 보낸 requested 값만 보존하고, 실제 실행 identity는 연결 canonical
  job의 non-null `effective_sync_scope`다. 일반 dataset은 명시 scope를 거부하고
  `dataset_wide`, KMA grid 3종은 기본 `target_grids` 또는 활성 target이 있는
  `external_system:<exact-name>`만 허용한다. 생성 응답은 `requested_sync_scope`,
  `effective_sync_scope`, `reused_active_request`를 함께 반환한다. 같은
  provider/dataset/effective scope의 queued/running 요청은 계획이 완전히 같을 때만 `200`으로
  재사용하고 priority/operator/reason/policy 등이 다르면 기존 request 링크를 포함한 `409`다.
  `/v1/ops/datasets`의 `catalog.scope_refresh`가 selector/effect/default/allowed scopes/reason을
  서버 정본으로 제공한다. (옛 KMA grid runner — target 격자 해석·`KmaWeatherTargetScopeEmptyError`·
  `kma.target_scope_empty` event — 는 ADR-104/105로 제거했다. `target_grids` scope 값과
  일반 scope 처리는 catalog 정의로 남는다.)
- **Dataset exact-scope event 이력(AUD-686/C7B-API)**:
  `/v1/ops/datasets/detail`의 `event_history`는
  `{items,next_cursor,canonical_url}`을 반환하고 각 item은 non-null `sync_scope`를 가진다.
  `GET /v1/ops/pipeline/events`는 `provider`·`dataset_key`와 함께 nullable `sync_scope` filter를
  받고 각 event에 nullable effective scope를 반환한다. scope 조건은 ORDER/LIMIT 전에 적용한다.
  migration 0057부터 event의 canonical effective scope는 typed `ops.import_job_events.sync_scope`
  열과 partial access index가 정본이다. run/event cursor에는 모든 filter fingerprint를 묶어 다른
  job/level/provider/dataset/scope에서 재사용하면 422로 거절한다. API scope는
  `dataset_wide|target_grids|external_system:<exact-name>`만 허용하며 내부 state namespace
  `default`는 URL에 노출하지 않는다. `dataset_key`는 provider namespace 안의 값이므로
  provider 없는 dataset-only event filter도 422로 거절한다.
- **Pipeline 계층 취소(T-ADM-C3d, #680)**: body는 최대 500자의 nullable `reason`만 허용한다.
  `operator`/`actor`를 포함한 알 수 없는 필드는 422이며, actor는 admin 인증의
  `AdminProxyContext.actor`에서만 파생한다. `import_job`이 request branch 안에 있으면
  request root로 canonicalize하고, request owner branch/duplicate non-owner request/
  standalone 미소유 partition/nested request 경계는
  `docs/architecture/data-model.md` §9.8.1과 동일하다.
- **조회 overlay**: executions 목록과 상세의 root에는 nullable
  `cancellation {cancellation_id,status,requested_at,requested_by,reason,retryable,
  unresolved_member_count}`를 싣는다. current attempt는 active attempt 우선, 없으면 최신
  attempt다. 이 overlay와 상세 결과는 cancellation 테이블만 읽는 DB-only projection이며
  조회 시 Dagster를 호출하지 않는다. root/request/projected job의 base `status`는 그대로 두며
  cancellation status로 덮지 않는다. 상세의 cancellation은 current attempt `members[]`와
  `dagster_runs[]`도 포함하므로 502/503 뒤 reload해도 대상별 결과와 오류가 보존된다.
  member 결과가 `cancel_failed`여도 attempt `status='retryable'`이면 transient 외부 실패라
  재시도 action을 활성화하고, `status='failed'`이면 권위 있는 reconcile 불가라
  비활성화한다. attempt status는 workflow의
  `in_progress`/`retryable`/`completed`/`failed`이고, 실제
  `cancelled`/`already_terminal`/`cancel_failed`는 member/run `result`에만 나타난다.
- **응답 정본**: 200 `data`는 `cancellation_id`, `previous_cancellation_id`, canonical
  `root {kind,id}`, attempt `status`, `members[]`, `dagster_runs[]`,
  `committed_data_rolled_back:false`, `warnings[]`를 반환한다. 각 member/run은
  member는 canonical import job을 가리키는 `job_id`, nullable `operation_kind`,
  `requires_run_termination`, nullable `dagster_run_id`, `initial_status`,
  `result`(`pending`/`cancelled`/`already_terminal`/`cancel_failed`), `terminal_status`, nullable
  structured `error`를 갖는다. run은 `dagster_run_id`, nullable `initial_status`, nullable
  `termination_reserved_at`, 같은 `result`/`terminal_status`/`error`를 갖고, Dagster 첫 조회가 실패한 run의
  `initial_status`는 null이다. root가 terminal이어도 active descendant가 있으면 root 결과만
  `already_terminal`로 두고 descendant 취소를 계속한다.
  이미 commit된 scope 데이터와 외부 provider 효과는 rollback하지 않으며 이 사실을
  boolean과 warning으로 항상 드러낸다. cancel action의 200은 attempt
  `status='completed'`이고 모든 member/run result가 `cancelled`/`already_terminal`, 즉
  `pending`/`cancel_failed`가 하나도 없을 때만 허용한다.
- **실행 순서**: 짧은 DB transaction에서 frozen scope·정규화 member/run·base marker와
  durable audit를 먼저 commit한 뒤 transaction 밖에서 Dagster terminate를 호출한다.
  preliminary canonical resolve 뒤 전용 `AsyncConnection`으로 canonical root별 nonblocking
  coordinator lease를 먼저 획득·commit하고, 그 다음 marker/audit prepare transaction을 시작한다.
  lease 획득 전 attempt/marker 생성은 금지하며 lease connection은 exact unlock까지 물리적으로
  pin하되 외부 phase에서는 열린 transaction을 유지하지 않는다.
  lease 경합은 `409 PIPELINE_CANCELLATION_IN_PROGRESS`로 반환한다. lease 획득 뒤 남아 있는
  `in_progress` attempt는 crash 복구로 재개한다. active run은 외부 호출 전에
  `termination_reserved_at` NULL CAS·첫 권위 `initial_status`·audit를 같은 transaction에
  commit하며, CAS 패자는 외부 mutation을 호출하지 않는다. 이미 값이 있으면 같은 attempt에서
  `terminateRun`을 재호출하지 않고 terminal poll만 수행한다. 이 경계는 attempt별 at-most-once
  dispatch를 보장한다. mutation HTTP timeout이나 응답 유실도 같은 attempt에서 재호출하지 않고
  terminal poll을 먼저 수행한 뒤에만 retryable 여부를 정한다. 반대로 명시적인 HTTP status
  오류나 해석 가능한 GraphQL/protocol 거절은 dispatch 불명으로 바꾸지 않고 원래 502 원인을
  즉시 보존한다. poll까지 실패한 응답 유실도 최초 transport 원인을 detail에 유지한다.
  취소 snapshot과 child attach/enqueue는 같은 canonical root transaction lock을 공유한다.
  terminal 재조회 뒤 같은 attempt/marker/run임을 확인한 짧은 transaction에서만 base
  상태를 확정한다. marker로 claim이 차단된 generic queued member는 DB CAS로 `cancelled`다.
  단, C3e의 feature-load kind이면서 non-NULL `dagster_run_id`를 가진 queued member는 run-backed
  active로 분류해 같은 run을 한 번 reserve/terminate하고 authoritative `CANCELED` 확인 뒤
  `cancelled`로 확정한다. QUEUED→STARTED 경쟁도 같은 poll 경로로 처리한다. running member는
  `CANCELED` 확인 때만 `cancelled`다. 권위 있는 `SUCCESS`/`FAILURE`는 정확한
  member-run mapping일 때만 `done`/`failed`로 reconcile한다. 종료 확인 전이나 terminate
  실패 때 running member를 `cancelled`로 반환하거나 기록하지 않는다.
- **no-op/멱등성**: terminal root에 active descendant가 없고 취소 이력이 없으면
  `already_terminal` member와 `status='completed'`인 durable attempt를 새로 만들고 200을
  반환하며 Dagster를 호출하지 않는다. marker와 최신 `status='completed'` attempt가 이미 있으면
  새 attempt/audit을 만들지 않고 같은 member/run 결과를 200으로 replay하며 terminate도
  재호출하지 않는다. 최신 retryable attempt는 no-op보다 먼저 미해결 frozen member만
  재시도하고, terminal root 아래 active descendant가 있으면 일반 취소를 계속한다.
- **재시도**: retryable 응답의 `details.cancellation_id`를 기준으로 같은 action을 다시
  호출한다. 서버는 이전 frozen scope의 미해결 member만 새 attempt로 복사하며 hierarchy를
  다시 탐색하지 않는다. 같은 Dagster run은 attempt당 한 번만 terminate한다. marker는
  terminal 뒤에도 durable하게 남아 worker claim/write와 새 descendant 생성을 막고, retry
  CAS만 이전 attempt id를 새 id로 바꾼다.
  `termination_reserved_at` commit 직후 실제 HTTP 전 crash가 난 run은 orphan attempt에서
  poll만 한 뒤 미종결이면 `DAGSTER_TERMINATION_TIMEOUT` retryable·503으로 닫고, 다음 attempt에서
  새 dispatch 기회를 얻는다.
- **오류**: root 부재는 404 `PIPELINE_EXECUTION_NOT_FOUND`, 동시 active attempt는 409
  `PIPELINE_CANCELLATION_IN_PROGRESS`, Dagster run id가 없는 active local job이나
  marker/run mapping 불일치처럼 안전하게 중단을 증명할 수 없는 경우는 409
  `PIPELINE_CANCELLATION_UNSAFE`다. GraphQL protocol 오류·`TerminateRunFailure`·
  `RunNotFound`는 502 `DAGSTER_TERMINATE_FAILED`, 연결 불가/timeout은 503
  `DAGSTER_UNAVAILABLE`/`DAGSTER_TERMINATION_TIMEOUT`이다. 모든 오류는
  `application/problem+json`이고, retry 가능한 502/503과 concurrent 409에는
  `Retry-After`를 포함한다. 세 공개 cancellation operation의 OpenAPI 409/502/503 response
  header에도 optional integer seconds로 선언하며 admin generated type과 browser error 객체가
  RFC7807 본문·재시도 초를 보존한다. Next same-origin BFF는 response header allowlist에
  `Retry-After`를 포함하되 임의 upstream header는 전달하지 않는다. 409/502/503도 durable
  attempt/marker를 기록할 수 있으므로 UI는 성공 여부와 무관하게 root 목록/detail을
  invalidate하고 다시 읽는다. 오류 응답에서 연결 member를 알 수 없으면 import job detail/event와
  feature update request detail의 singular query-key prefix 전체를 무효화한다. lease loser는
  winner의 prepare commit을 짧게 bounded DB-only
  reload하며, current attempt가 보이면 `details.cancellation_id`/미해결 member/run을 포함한다.
  bounded reload 뒤에도 pre-marker winner라 current attempt가 보이지 않으면 409 details는 canonical
  `root`와 `cancellation:null`을 명시한다. GET detail의
  in-progress overlay와 5xx `details.members[]`/`dagster_runs[]`는 같은 result enum을
  사용하므로 `pending`을 반환할 수 있다. 실패 attempt와 대상별 error는 응답 전에 영속되며
  marker는 유지된다.
- **mutator 차단**: pipeline cancellation은 reason-only body와 endpoint의
  `AdminProxyContext.actor`, 단일 coordinator/DTO/error adapter를 사용한다. direct
  `cancel_import_job`/`cancel_update_request`를 호출하지 않는다. main-library
  `AsyncKorTravelMapClient.cancel_update_request`는 Dagster HTTP 경계가 아니므로 marker-guarded
  low-level API로만 남고 REST coordinator로 사용하지 않는다.
  cancel/requeue, payload update, stale recovery, batch/load-batch attach를 포함한 모든 base
  status·payload·lineage mutation은 marker guard를 적용하며 event/system audit append만
  허용한다. 따라서 구 endpoint나 내부 repository 호출로 marker를 우회해 상태를 바꿀 수
  없다.

- **`WS /v1/ops/live`·`GET /v1/ops/live/events`·`GET /v1/ops/capabilities`(routers/ops_live.py)**:
  kor-travel-common 공용 운영 실시간 채널(common `docs/architecture/ops-console.md` §5, ADR-022)을 그대로 쓴다
  (2026-12-12, T-OPS-CONSOLE P1). 브라우저가 API origin에 직접 붙고(`Origin` 허용 목록 밖은 accept 전 403),
  admin BFF `POST /api/ops/live-ticket`이 발급한 30초 1회용 `kt1.` ticket을 하위 프로토콜로 보낸다(서버는
  `kt-ops-live.v1`만 되돌림). 원장 topic `x.map.*`의 이벤트를 `since`(capabilities `meta.live_cursor`)부터 받고 15분
  lease 뒤 재개한다. polling 대체·capabilities는 ops REST 인증(관리자 BFF = `ops:read`·`ops:logs`·`ops:metrics`,
  `ops:read` 서비스 토큰 = `ops:read`). REST 두 경로는 admin OpenAPI에 common `Ops*` 스키마로 실리고(2026-12-13,
  common dev10) WS는 OpenAPI 밖이다. Map 쪽 산문 계약은 `docs/architecture/openapi-admin-contract.md` §`WS /ops/live`, 생산 지점은
  `docs/architecture/data-model.md` §9.12다.

### 2.7 `/v1/debug/*` — 없음

```
✅ /v1/debug/* 표면 없음. /debug/health · /debug/version은 T-214h(clean cut)에서,
   /debug/mois-license/{license_id}는 2026-09-03에 제거됐다. 상태확인은
   /health·/version·/v1/ops/health-deep로, dataset preview는
   `/v1/ops/datasets/preview` fixture-only로 수렴한다.
```

`GET /v1/debug/mois-license/{license_id}`(SPRINT-4 Step D)는 `debug_routes_enabled`
뒤에 있었다. 그 flag의 코드 기본값은 `true`(local-dev)이고 Docker image 기본
profile은 `production`이며, production은 인증이 없다는 이유로 `false`를 강제한다.
그래서 기본 설정으로 생성한 `openapi.json`은 **운영이 절대 제공하지 않는 라우트**를
기술했고, 실행 중 표면과 계약을 바이트 비교하는 M05 live attestation은 운영
구성에서 통과할 수 없었다(2026-09-03 격리 e2e: 이미지 161 path / 계약 162 path).

도입 이후 admin frontend에 호출부가 한 번도 생기지 않았고 운영에서는 도달할 수 없는
표면이었으므로 라우트를 제거했다. `debug_routes_enabled` flag와 production 거부
규칙은 남긴다 — 미래에 `/debug` 표면이 생기면 운영이 그것을 거부해야 한다.
표면이 다시 계약에 들어오는 것은
`packages/kor-travel-map-api/tests/test_openapi_contract_is_the_production_surface.py`가
막는다.

`GET /v1/curations*`를 포함한 모든
public-keyed operation은 같은 `require_public_api_key` 경계다. production keyless 요청은
401이고 public key 또는 service principal만 public OpenAPI 계약에 선언한다. trusted admin
BFF의 내부 우회는 기존 same-origin UI 동작을 위한 runtime 경계이며 user OpenAPI principal로
노출하지 않는다.
- **action sub-resource 규약(ADR-048 #8)**: 부수효과 상태전이는 `POST {col}/{id}/{verb}`
  (`deactivate`/`cancel`/`run-now`/`approve`/`reject`/`load`/`validate`/`swap`), 순수 수정은
  `PATCH {id}`, 생성 `POST {col}`, 조회 `GET`. 신규 action도 같은 형태로 확장.

---

## 3. 데이터 계약 핵심

| 항목 | 정본 | 비고 |
|------|------|------|
| feature_id | `f_{bjd\|global}_{kind[0]}_{sha1[:16]}` 문자열 | UUID 아님. **값 불변식**(아래) |
| 표시명 | `name`(not `title`) | |
| 좌표(목록) | 평면 `lon`/`lat`(cross-repo 정본, ADR-048 #10) | PinVi DEC-07도 `lon`/`lat`로 정렬 |
| 주소 | 구조화 `address`+`*_code` | |
| category | 8자리 코드 + `/v1/categories` label | |
| 날씨 | metric 목록 + `forecast_style` | |
| provider 관측 | Feature 상세 `observations[]`; entity별 현재 record, 별도 history cursor | payload version을 Feature link로 중복하지 않음 |
| 큐레이션 | Feature 상세 `curations[]`; collection 상세는 nullable `feature_id` item 포함 | theme/title/edition/source를 membership마다 완전 보존 |
| envelope | `{data,meta}`, 목록 `data={items}` + `meta.page{page_size,next_cursor,total}`, batch `data={found,missing}` | §1.4 |

### 3.1 응답 필드 명명 규약 (🔁 ADR-048 — 의미/본질 기준 전면 적용)
- **식별자(외부 read 포함)**: 시스템 단일 surrogate = `*_id`, **복합/자연키 = `*_key`**.
  응답 본문 전체에 적용 — surrogate `review_id`→`review_id`, `issue_id`→`issue_id`,
  ops 로그/내부 키 `*_key`→`*_id`. **`*_key` 유지(본질이 자연/복합키)**: `cluster_key`
  (**행정구역 코드 sido/sigungu/eupmyeondong = 자연키 → 유지**; 2차의 `cluster_id` 개명 철회,
  #316 재리뷰 C), 복합 자연키 `target_key`(+`external_system`), provider/source 어휘
  (`dataset_key` 등 ADR-044), canonical `feature_id`. 호환 동기의 "동결" 버킷은 두지 않고
  본질로 분류한다.
- **상태**: `status`로 통일(`state` 개명). `severity` 별개 축.
- **timestamp**: `*_at`(ISO 8601 KST). 목록 길이용 `count`는 폐기(=`len(items)`), 전체 수는
  `meta.page.total`(opt-in).

### 3.2 `feature_id` 값 불변식 (안정성, ADR-048 #11)
외부 `feature_id` **값**은 provider 재적재·사용자 편집(#317 v0/v1)·버전 승급·soft delete에도
**바뀌지 않는다**. 정체성이 바뀌는 사건(bjd 변경 등)은 id 변경이 아니라 **새 feature + link**로
모델링한다. 소비자(PinVi)가 FK·snapshot 키로 영속화하므로 값 안정성을 계약으로 보장.

### 3.3 envelope 불변식 (안정성, ADR-048 #12)
- `meta`는 **모든 응답에 항상 present**(단건 GET 포함). 성공 `meta`/에러 problem+json 모두
  `request_id`를 싣는다.
- `meta.page.next_cursor`는 **항상 키로 존재**, 소진 시 `null`(omit 금지) — 페이지 종료 신호.
- in-bounds의 `cluster_unit`처럼 payload 해석에 필요한 view metadata는 `data`가 아니라
  `meta.cluster`에 둔다. `data`는 `items`/`clusters` 같은 실제 payload만 담는다.

---

## 4. 표준 에러 코드
`FEATURE_NOT_FOUND`(404) · `INVALID_BBOX`(422) · `TOO_MANY_IDS`(422) · `VALIDATION_ERROR`(422) ·
`FEATURE_SEARCH_CURSOR_INVALID`(422) · `FEATURE_SEARCH_CURSOR_VERSION_UNSUPPORTED`(422) ·
`FEATURE_SEARCH_CURSOR_TAMPERED`(422) · `CURSOR_QUERY_MISMATCH`(422)
· `RATE_LIMITED`(429) · `LOCK_BUSY`(409,`Retry-After:15`) · `DESTRUCTIVE_DISABLED`(403) ·
`UNAUTHORIZED`(401) · `UPSTREAM_UNAVAILABLE`(503) ·
`PIPELINE_EXECUTION_NOT_FOUND`(404) · `PIPELINE_CANCELLATION_IN_PROGRESS`(409) ·
`PIPELINE_CANCELLATION_UNSAFE`(409) · `DAGSTER_TERMINATE_FAILED`(502) ·
`DAGSTER_UNAVAILABLE`(503) · `DAGSTER_TERMINATION_TIMEOUT`(503).

### 4.1 표준 헤더 규약 (T-214g)
| 헤더 | 방향 | 의미 | 상태 |
|------|------|------|------|
| `X-Request-ID` | 응답(전체) | 요청 상관추적. `meta.request_id`/problem+json `request_id`와 동일 | **구현됨** |
| `Retry-After` | 응답(429/409/502/503) | rate limit·lock 경합·pipeline 취소 재시도 지연(초). LOCK_BUSY=15 | **부분 구현**(LOCK_BUSY, pipeline은 T-ADM-C3d) |
| `Idempotency-Key` | 요청(변경 POST) | endpoint별 멱등 key. `/ops/pipeline/requests`는 actor-scoped UUID 필수이며 같은 actor+body만 재생 | **구현됨** |
| `RateLimit-Limit`/`RateLimit-Remaining`/`RateLimit-Reset` | 응답(429) | rate limit 상태 | 규약(구현 T-216) |
| `Deprecation`/`Sunset` | 응답 | GA 후 `/v1`→`/v2` 전환 예고(ADR-048 #13). pre-1.0 clean cut에선 미사용 | 규약(GA 후) |

에러 본문은 RFC 7807 `application/problem+json`(§1.5), 머신 코드는 위 enum을 확장 `code`로.

---

## 5. 변경 이력: 구 형태 → 현행 (ADR-048 delta; T-216a~g + #317 모두 적용 완료)
> 아래 "구 형태" 열은 **이미 폐기된 과거 상태**다(T-216a~g·#317로 "현행" 열로 전환 완료).
> 신규 소비자는 "현행" 열만 계약으로 본다 — 구 `limit`/CSV-bbox/`count`/`state` 형태는 더는 응답에 없다.

| 구 형태(폐기) | 현행 | 종류 |
|------|------|------|
| `/admin/*`·`/ops/*`·`/debug/*` 비버저닝 | `/v1/…`(clean cut, alias 없음) | 🔁 ADR-048 |
| 라우터별 `*Meta`, `data.next_cursor`/`count` | 공유 `Meta` + `meta.page{page_size,next_cursor,total}` | 🔁 envelope |
| page-size `limit`/`run_limit`/`event_limit` | `page_size`(2-티어 캡) | 🔁 |
| `limit le=5000`(features), in-bounds | `page_size`+`cursor` / `max_items` 2000 | 🔁 |
| `search` 항상 COUNT | `meta.page.total` opt-in | 🔁 |
| `search` bbox CSV | 분리 float | 🔁 |
| in-bounds `data.cluster_unit` | `meta.cluster.cluster_unit` | 🔁 |
| batch `data.items` id-keyed map | `data.found` id-keyed map + `data.missing[]` | 🔁 |
| `state`(jobs/uploads/requests) | `status` | 🔁 |
| 응답 surrogate `*_key`(review/violation/log…) | `*_id` (`cluster_key` 등 자연키는 유지) | 🔁 |
| 좌표 `lon`/`lat` ↔ PinVi `longitude`/`latitude` | `lon`/`lat`로 cross-repo 정렬 | 🔁 #10 |
| `{issue_id}`/`{review_id}` | `{issue_id}`/`{review_id}`, `*-reviews` 복수 | 🔁 |
| `{error:{…}}` | problem+json(`code`/`request_id` 확장) | 🔁 |
| `/debug/health`·`/debug/version` | 제거(clean cut) | 🔁 |
| 2개 계약 doc | `rest-api.md` 단일 정본으로 통합 | ✅ 단일화 |
| `/tripmate/feature-update-requests*` | `/admin/*` | ✅#317 |
| `POST /tripmate/features/batch` | `POST /features/batch`(ServiceToken) | ✅ `/tripmate` namespace 제거 |
| `POST /admin/features` 등 add/edit/delete | (구현됨) | ✅#317 K-15 |

---

## 6. 미해결 / 결정 로그
- **K-15(단건 add API)**: #317로 `POST /admin/features` 구현 → 해소. PinVi T-179 의존 풀림.
- **DEC-05**: 재적재(admin)와 사용자 제안(PinVi→승인→`/admin/features`) 분리(확정).
- **정본 수렴(T-216g)**: 본 문서가 전 표면 단일 계약 정본이다(ADR-048 #9). 구 소비 매핑 view 문서는 제거됐다.
- **Batch 응답 키**: `items`는 list array 전용으로 고정하고, batch id-keyed map은 `found`로
  둔다(PinVi 3차 리뷰 반영).
- **codegen(T-210e)**: `/v1` 안정 commit에서 진행.
- **PinVi T-130 공개 뷰**: 해수욕장/축제 공개 뷰는
  `docs/architecture/public-views-api.md`와 `openapi.user.json`을 따른다(T-222b).
- **curation collections**: 공식·수동 목록은 ADR-063의 `/v1/curations*` 계약을
  사용하며 `docs/curated-features.md`와 `openapi.user.json`을 따른다. 서로 다른 회차
  정보를 대표 1행으로 접지 않는다. 구 `curated_features` overlay 표면은 T-VN-40C에서
  물리 삭제됐다.

---

## 7. 코드/DB 레벨 명명 전파 (내부 어휘 정렬, ADR-048 #7)
REST 단 명명 통일(`*_key`→`*_id`, `state`→`status`)을 **내부 소유 식별자/상태는 물리 컬럼·
ORM·repo까지 end-to-end 정렬**(ADR-046 무-shim), provider/복합키는 경계 보존(ADR-044).

| 식별자/필드 | 출처 | 전파 | 목표 | blast |
|---|---|---|---|---|
| `review_id` | 내부 ops | ✅ | `review_id` | 291 |
| `issue_id` | 내부 ops | ✅ | `issue_id` | 118 |
| `coord_key`/`system_log_id`/`api_call_log_id`/`override_id`/`step_id` | 내부 | ✅ | `*_id` | 28/28/26/13/5 |
| `state`(import_jobs/offline_uploads/feature_update_requests) | 내부 | ✅ | `status` | 3 테이블 |
| `dataset_key`/`source_record_key`/`source_entity_id` | provider/source(ADR-044) | ❌ | 유지 | 859/398/234 |
| `cluster_key` | 행정구역 코드 = 자연키 | ❌ | 유지(규칙상 `*_key`) | — |
| `target_key`(+`external_system`) | 복합 자연키(근거 있음) | ❌ | 유지 | 130 |
| `feature_id` | canonical | ❌ | 불변 | — |

전략: edge projection(`AS …`) / ORM attr 개명 / **물리 컬럼 개명(migration)** 중, 내부 소유는
물리 개명을 **테이블별 1-PR**(migration+ORM+repo raw SQL+테스트+OpenAPI/frontend regen,
codegraph impact 선행). raw `text()` SQL이 물리명을 써서 ORM attr만으로는 부분 정렬.

---

## 8. 이관된 결정 (구 ADR)

도메인/process/운영 성격이라 ADR에서 빼고 본 REST API 정본으로 이관한 결정들이다.

- **OpenAPI export 정책 — 첫 라우터부터 활성화 + profile drift gate** (구 ADR-031): FastAPI 첫
  라우터 등장 PR부터 `packages/kor-travel-map-api/openapi.json`(admin profile)과
  `openapi.user.json`(사용자 profile), `openapi.service.json`(서버 간 profile)을 저장소에
  커밋하고, `scripts/export_openapi.py
  --profile all --check`를 `.github/workflows/openapi.yml` CI drift gate로 돌린다. 라우터/DTO
  변경 PR은 반드시 openapi diff를 동반(누락 시 CI fail)하므로, 라우터 변경의 외부 효과(frontend
  type·외부 도구)가 PR diff에서 즉시 가시화되고 frontend 도입 시 type drift 부담이 0이 된다.
  메인 라이브러리 `kortravelmap`은 FastAPI 미의존(ADR-020)이라 본 정책은 항상 api/admin 패키지
  한정이다.
- **OpenAPI profile 분리 + SemVer 버저닝** (구 ADR-031, ADR-045 D-3 amendment): OpenAPI를
  admin 전체 schema, 사용자 공개 schema, `ServiceToken` 서버 간 schema로 별도 export하고
  profile별 drift를 함께 검사한다. 사용자 profile에는 `RoutePolicy.SERVICE`를 섞지 않는다.
  spec 버저닝은 SemVer(필드 추가=minor / 제거·의미변경=major), 변경은 CHANGELOG `### API`
  섹션에 기록하고 frontend client는 `openapi-typescript` codegen으로 생성한다. (기계 정본 우선순위는
  §0 헤더 참조 — 충돌 시 OpenAPI 우선.)
- **외부 사용자 feature 제안 = 기존 admin change API 재사용(신규 수신 endpoint 미신설)** (구
  ADR-051): 외부 소비자의 검토된 feature 추가/수정/삭제 제안은 별도 `suggestions` API를 만들지
  않고 기존 `/v1/admin/features*` change API(#317, §2.5)를 수신 구간으로 재사용한다 — 별도 수신
  API는 #317 설계와 기능 중복이라 철회했다. 수신된 제안은 `change-requests` 큐로 들어가
  `KOR_TRAVEL_MAP_API_FEATURE_CHANGE_REVIEW_MODE`(기본 `require_review`)에 따라 운영자 최종
  승인 또는 immediate 적용된다(DEC-05, §6과 동일 결정). 동작 합의 5건(T-217c, 코드 실측 기반):
  멱등은 `make_feature_id(source_type="user_request", source_natural_key=idempotency_key)`로
  결정적 feature_id 생성(같은 key 재시도 = 같은 feature_id), 출처 태깅은 전용 필드 없이
  `operator` 고정 + `reason` 머리에 `[suggestion:<ref_id>]` prefix(D-11 익명 — 불투명 참조 ID만
  저장, 개인정보 비저장), admin 인증은 12701 `/v1/admin/*`의 `admin_destructive_enabled`
  kill-switch + 인프라 SSO/IP allowlist(§1.3), closure는 사용자 삭제 요청의 retired/suppressed
  상태 전이와 immutable receipt로 남기며 provider 재활성을 막는다. 일시 노출 중단은
  `PATCH .../state`의 publication/quality patch로 표현한다. 거절/반려는
  change-request `request_id`/`status`로 노출되어 외부 소비자가 폴링 조회한다.

---

## 9. 변경 이력
- 2026-07-13: ADR-063에 따라 Feature provider entity/current observation과 immutable
  history를 분리하고, collection/item 큐레이션 public/admin API·수동 입력·CSV
  preview/commit 계약을 추가했다. Feature 단건/batch/admin 상세는 모든 현재 관측과
  연결 큐레이션 membership을 배열로 반환한다.
- 2026-06-09: #317(T-214/T-215) `/v1` 1차 정리 위에 ADR-048(admin/ops versioning 확장 +
  envelope/pagination/parameter/response 정합성 표준 + 코드/DB 명명 전파)을 반영.
- 2026-06-09(2차, #316 무-호환 재검토): 외부 read 동결 carve-out 제거, envelope
  페이지네이션을 `meta.page`로 분리(`data`=payload만, `count` 폐기), dual-support 제거 →
  `/v1` clean cut + `/debug/health|version` 제거, action sub-resource 규약, 단일 정본 수렴.
- 2026-06-09(3차, #316 PinVi 재리뷰 A–F 반영): (B) 좌표명 cross-repo 정렬 = `lon`/`lat`
  (ADR-048 #10), (C) **`cluster_key`는 행정코드 자연키라 유지**(2차 `cluster_id` 철회),
  (D) `feature_id` **값 불변식** 명문화(§3.2), (E) envelope 불변식 lock(§3.3 — `meta` 항상
  present·`request_id`·`next_cursor` null-not-omit), (F) `/vN` major 거버넌스(§1.2, #13).
  실행 T-216a~g.
- 2026-06-09(4차, #316 PinVi 3차 잔여 반영): batch id-keyed map은 `items`가 아니라
  `found`로 분리하고, in-bounds `cluster_unit`은 payload에서 `meta.cluster.cluster_unit`로 이동.
  base URL은 host root만 포함하고 path가 `/v1`를 명시한다고 고정.

## Feature 명령의 결과 조정 (ADR-119)

> 결정의 원문(종전 ADR-119)은 [feature-command-reconciliation.md](feature-command-reconciliation.md)에 2026-12-01 기준 기록으로
> 있다. 현행 계약은 이 절과 `integration-map.md` "Pinvi 미확정 Feature 승인 조정" 절이다.

POST /v1/admin/feature-commands/reconcile은 기존 admin frontend 인증을 사용한다. operation은 admin.feature.patch 또는 admin.feature.delete, 원래 feature_id·typed payload·expected_revision(원래 strong If-Match), UUID idempotency_key, expected_actor와 access_reason(공백 제거 후5~500자)이 필수다. expected_actor는 인증 context와 같아야 하며 다른 actor의 원장을 조회하는 권한이 아니다.

응답 data는 state(abandoned/pending/completed), actor, operation, idempotency_key, feature_id, request_fingerprint, command_id와 receipt다. completed에만 원래 typed receipt가 있다. 현재 Feature가 없거나 revision이 바뀌어도 같은 입력의 확정 결과를 원장에서 회수한다. claim-only는 pending이며 dispatch 해제 증거가 아니다.

abandoned는 같은 actor/op/key의 실행 기록이 없는 것을 잠금 아래 확인하고 claim+terminal409를 커밋한 결과다. 이후 늦은 원래 요청은 DOMAIN_COMMAND_ABANDONED409(또는 지문 충돌)로 닫히며 mutation하지 않는다. 조정 응답 유실 뒤 동일 요청을 재시도해도 같은 command_id의 결과를 돌려준다. 조정 사유는 원래 중단 기록에 원자적으로 남긴다.

PATCH는437 이후 필드 존재를 보존하는 지문v2를 쓴다. 기존v1 PATCH는 생략/명시NULL을 증명할 수 없어 원래 PATCH 재시도와 조정 모두 LEGACY_FINGERPRINT_UNVERIFIABLE409다. 원장을 재표기하거나 자동 해제하지 않는다. DELETE와 다른 operation의v1은 유지한다. 다른 입력은 IDEMPOTENCY_KEY_REUSED409, actor assertion 불일치는403, 검증 불가능한 저장 receipt는 COMMAND_RECEIPT_UNVERIFIABLE503이다. 오류·pending·legacy불확정은 소비자의 해제 증거가 아니다.

새 승인에는 새로운 attempt 키를 쓰되 전송 전에 영속화하고 재시도에는 같은 키/입력/actor를 사용해야 한다. 단순 부재 GET·키 재사용·임의 actor·직접 DB 조회로 이 계약을 대체하지 않는다.


## ADR-134 지도 조회 선택자 `match`/`exclude` (2026-12-01)

- `GET /v1/features/in-bounds`(item·cluster)에 반복 query `match`·`exclude`. 선택자는 `<kind>` 또는
  `<kind>:<8자리 분류 코드>`이고 코드는 **하위 분류 전체**(접두 판정)다. `match`끼리 **OR**, `exclude` 우선, 각 16개
  (중복 제거 뒤). item과 cluster가 **같은 술어 하나**를 쓴다.
- 잘못된 선택자는 422 `VALIDATION_ERROR` + `details`(`invalid_selectors`·`unknown_kinds`·`unknown_categories`, 개수 상한
  `parameter`·`max_items`·`received`, 25자 길이 상한 `parameter`·`max_length`). 옛 `kind`·`category`는 그대로 동작하되 한
  요청에 섞으면 422 `conflicting_parameters`.
- 응답 `meta.feature_match = {match, exclude}` — 선택자를 보낸 요청에서만, 중복 제거·코드포인트 순 원문(소비자는 집합으로
  비교해 다르면 결과를 쓰지 않는다). 그 밖의 요청·operation에는 키가 없다(응답 bytes가 도입 전과 같다).
- 계약·SQL·바인드 불변식·측정 게이트·배포 확인·옛 파라미터 전환 단계는
  [`feature-match-selectors.md`](feature-match-selectors.md)가 정본이다. `/features` 목록·search·nearby는 아직 옛 파라미터만
  받는다(같은 문서 §8).

## ADR-121 장소 속성 (2026-11-10)

- `attribute` 반복 query(최대 5개, 중복은 하나로 셈, **AND**): `GET /v1/features`·`/search`·`/in-bounds`
  (item·cluster)·`/nearby`·`/nearby/by-target`, `GET /v1/admin/features/in-bounds`. 모르는 코드, 공개 경로의
  `admin_only` 코드, 48자 초과는 422 `VALIDATION_ERROR`. `GET /v1/admin/features`에는 아직 없다 —
  `/v1/service/admin-features`가 같은 handler를 써서 service 계약이 바뀌기 때문이다(repo는 이미 받는다).
- 응답: 목록·검색·in-bounds item·nearby·contained-features 행의 `attribute_codes: string[]`(정렬, 공개 코드),
  상세 `attributes: [{code, label, group}]`. 늘 실리지만 스키마상 optional이다 — 없으면 `[]`로 읽는다.
- 검색 cursor는 version을 올리지 않고 필터가 있을 때만 fingerprint에 넣는다.
- `GET /v1/admin/theme-attach-decisions`(operator, 읽기 전용): `dataset_key`·`state`·`page_size`(≤200)·`cursor`.
- service batch(trip card)와 `openapi.service.json`은 바뀌지 않는다.
