# Admin 로그인·frontend proxy·public API key — 설계 문서

> 이 문서는 **ADR-060**의 세부 설계다. 결정과 상태는 [ADR-060](../adr/060-admin-login-frontend-proxy-public-api-keys.md)이 정본이고, 아래의 번호 붙은 결정(`결정 N`·`§N`)도 ADR-060과 같은 효력을 가진다. 근거·대안의 전문과 세부 스펙·구현 기록은 이 문서가 정본이다.
> 아래 본문은 ADR에 있던 원문을 그대로 옮긴 것이며(2026-12-01), `결정 N`·`§N` 번호와 절 제목은 ADR 시절 그대로다 — 코드·문서의 `ADR-060 결정 N`·`ADR-060 §N` 인용은 이 문서의 같은 번호를 가리킨다.
> 본문의 상태 줄은 옮긴 날 기준 기록이다.
> 원 제목: Admin 로그인, frontend proxy, public API key

- 상태: accepted
- 날짜: 2026-06-23
- 개정: ADR-066 — production fail-closed route policy와 principal-only actor
- 개정: T-VN-H01/PR #794 — Map public API key를 header-only로 clean-cut
- 개정: 2026-08-14 — Map/Geo consumer key와 VWorld provider key fallback 제거
- 개정: 2026-12-30 — [브라우저 읽기 키](#브라우저-읽기-키)만 사이트를 확인하고 주소로 허용

## 맥락

기존 ADR-005/035는 admin UI와 debug REST를 내부망 전제로 두고 코드 레벨 인증을 두지
않았다. 그러나 admin UI가 운영 기능과 외부 노출 API key 발급까지 담당하게 되면서,
브라우저에서 FastAPI를 직접 호출하는 구조는 세션·감사 기록·API key 관리 요구를 만족하기
어렵다.

`kor-travel-geo` PR#399에서 같은 문제를 Next.js admin UI 로그인, HttpOnly 세션 쿠키,
Next API proxy, backend trusted-proxy header, VWorld 호환 public API key로 해결했다.
`kor-travel-map`도 같은 UX와 보안 경계를 따른다.

## 결정

1. Admin frontend는 `admin` 단일 계정으로 로그인한다. 비밀번호 원문은 저장하지 않고
   PBKDF2-SHA256 해시만 gitignored `.env`에 둔다.
2. 세션은 Next.js server-side 코드가 서명한 HttpOnly/SameSite=Strict cookie로 관리한다.
   세션 payload에는 만료 시간, session id, user-agent fingerprint를 넣고 logout 시 process-local
   revocation map에 등록한다.
3. 브라우저의 FastAPI REST 호출은 `/api/proxy` Next BFF를 통한다. BFF는 세션 검증 후
   `X-Kor-Travel-Map-Actor`와 `X-Kor-Travel-Map-Admin-Proxy-Secret`을 FastAPI에 주입한다.
   FastAPI admin router는 secret이 설정된 환경에서 이 헤더와 trusted proxy CIDR을 확인한다.
4. 로그인 시도와 로그아웃은 `ops.admin_auth_events`에 저장하고 admin settings 화면에서 조회한다.
   감사 기록 실패는 로그인 성공/실패 응답을 깨뜨리지 않는 best-effort로 처리한다.
5. Public API key는 `ops.public_api_keys`에 SHA-256 hash와 hint만 저장한다. 원문 key는 생성
   응답에서 한 번만 보여준다. 검증 hot path는 active hash를 process-local TTL cache로 보관하고
   생성/폐기 시 cache를 무효화한다.
6. Public REST surface는 `key` query parameter를 VWorld 호환 32자 영숫자 형식으로 받는다.
   trusted admin proxy 또는 service-token 요청은 key 검증을 우회한다.
7. 브라우저의 `kor-travel-geo` v2 직접 호출만 public `key` query를 사용한다. Map
   backend(API/Dagster/CLI)는 query credential을 금지하고 geo trusted proxy identity header와
   shared secret을 사용한다.
8. Login rate-limit/audit의 client IP는 기본적으로 `X-Forwarded-For`/`X-Real-IP`를 신뢰하지
   않는다. reverse proxy가 해당 헤더를 덮어쓰는 배포에서만
   `KOR_TRAVEL_MAP_UI_TRUST_PROXY_HEADERS=true`로 opt-in한다.
9. Username이 맞지 않아도 PBKDF2 password verification을 수행해 timing 차이를 줄인다.

## 결과

- Admin UI는 로그인 전 모든 app/API route를 `/login`으로 보낸다.
- FastAPI secret은 브라우저에 노출되지 않는다.
- DB에는 API key 원문이 남지 않는다.
- 기존 로컬/테스트 하위호환을 위해 `admin_proxy_secret`이 없는 설정에서는 admin gate를 강제하지
  않는다. 실제 운용 `.env`에는 secret을 넣어 프론트 프록시 경계를 활성화한다.
- `kor-travel-geo` 호출 경로(CLI/API/Dagster/live test)는 같은 public API key를
  `SecretStr`로 보관하고 `X-KTG-API-Key` header로만 보낸다. URL query와
  `X-KTG-Actor`/`X-KTG-Roles`/`X-KTG-Admin-Proxy-Secret`은 사용하지 않으며 Map에 geo
  admin 권한을 위임하지 않는다. 결선 검증은 `KorTravelGeoRestClient` 생성 시점이며
  미결선은 `GeoAuthNotConfiguredError` → HTTP 503이다.

## 개정 (2026-07-18, ADR-066)

로그인·HttpOnly 세션·same-origin frontend proxy·해시된 public API key 구조는 유지한다.
다만 production에서 secret 미설정 통과는 폐기하고, 모든 route를 policy matrix로 분류하며,
감사 actor는 검증된 proxy principal에서만 파생한다. body actor와 production opt-out은 더 이상
계약이 아니다.

## 브라우저 읽기 키

2026-12-30부터 결정 6과 T-VN-H01의 일괄 주소 인증 금지를 다음 범위에서만 변경한다.

- 관리자 설정의 외부 키에서 ‘서버나 앱’ 또는 ‘브라우저 지도’를 선택한다. 서버는
  `X-KTM-API-Key` 헤더를 쓴다. 기존 `X-Kor-Travel-Map-Api-Key`는 전환용이다.
  `sites`가 비었거나 기록되지 않은 예전 키는 항상 헤더 전용이다. 서버 키를
  브라우저 키로 전환할 수 없다. 사이트를 지정해 따로 발급하고 필요 없어진 키는 폐기한다.
- 브라우저 키는 허용 사이트(예를 들어 `https://maps.example`)를 하나 이상 지정한다.
  공용 정책은 헤더와 `?key=` 양쪽에서 `Origin`을 확인한다. 그 헤더가 없을 때만
  `Referer`에서 사이트를 읽는다. `Origin`에 경로나 쿼리가 섞이면 거절하고 `Referer`는 경로를 허용한다.
  프로토콜·호스트·포트가 일치해야 하며 와일드카드는 쓰지 않는다.
  CORS 허용 목록도 따로 충족해야 한다. 비브라우저 호출자는 출처를 꾸밀 수 있으므로
  공개 자료만 허용하고 발급 시 한도와 만료를 정한다.
- `PUBLIC_READ_PATHS`에서 명시한 공개 읽기의 GET과 등록된 HEAD에만 적용한다.
  키 전달 수단은 하나만 쓴다. 값이 같거나 빈 값이 섞여도 중복을 거절한다.
  내부 인증 자료와 함께 보내면 거절한다. 관리자·서비스·일괄 요청에는 외부 키 권한이 없다.
  관리자 프록시도 외부 키를 내부로 전달하지 않는다. Map에서 Geo로 가는 서버 연동은 그대로 둔다.
- 주소 키가 포함된 응답은 저장과 리퍼러 전송을 금지하고 자동 경로 보정으로 주소를 돌려주지 않는다.
  앱은 Uvicorn 접근·오류 로그를 공용 필터로 가리고 운영 기록에는 경로 틀만 남긴다.
  주소를 방문 기록이나 분석 도구에 남기지 않도록 페이지 링크로 쓰지 않는다.
  [앞단 로그 확인](../runbooks/docker-app.md#브라우저-읽기-키의-앞단-로그)을 마친 뒤 공개한다.

## 이전 결정 (2026-07-20, T-VN-H01/PR #794)

결정 6의 Map public REST `key` query parameter는 폐기한다.
`RoutePolicy.PUBLIC_KEYED` operation은 `X-Kor-Travel-Map-Api-Key` header 또는
`X-Kor-Travel-Map-Service-Token`만 받으며 URL query 호환 경로는 두지 않는다.
OpenAPI `PublicApiKey` security scheme도 같은 header 이름과 `in: header`를 사용한다.
이 clean-cut은 access log·browser history·Referer에 Map credential이 남는 경로를 제거한다.

결정 7의 `kor-travel-geo` 호출은 별도 공급자 계약이다. 브라우저의 geo public API는
VWorld 호환 query를 사용하고, Map backend는 `X-KTG-API-Key` header만 사용한다.

## 개정 (2026-08-14, credential 경계 분리)

VWorld 호환이라는 말은 key의 wire 형식만 뜻한다. `ops.public_api_keys`에 active Map key가
없을 때 VWorld provider key를 Map 공개 인증에 쓰던 fallback을 제거한다. geo REST v2 호출도
geo가 Map frontend/backend consumer에 발급한 별도 public key만 사용하며 VWorld provider key를
대입하지 않는다. 활성 Map key 부재나 geo consumer key 누락은 각각 401/503으로 fail-close한다.

## 개정 (2026-08-19, T-VN-H46F)

브라우저가 geo public API에 `key` query를 직접 보내는 경로를 폐기한다. 브라우저는
same-origin `/api/geo/*` BFF만 호출하고, BFF는 server runtime
`KOR_TRAVEL_GEO_API_KEY`의 ASCII 영숫자 32자 발급 형식을 검증한 뒤
`X-KTG-API-Key` header로만 geo에 전달한다. browser query의 `key`는 버리며 공개 build
alias와 VWorld provider key는 credential source가 될 수 없다.

## 개정 (2026-12-17, 관리자 기준 역할 — common ADR-024)

결정 1의 단일 계정은 유지하되, 세션에 공용 기준 역할 `viewer`(조회자) ⊂ `operator`(운영자) ⊂
`admin`(관리자)을 붙인다(정본: kor-travel-common `docs/standards/admin-console.md` AC-10~15,
Python `kortravelcommon.admin_roles`).

- BFF(Next.js 서버)가 `KOR_TRAVEL_MAP_ADMIN_SESSION_ROLES`(쉼표 구분, 없거나 비면 `admin`)를 읽어
  위계를 펼친 값을 `X-Kor-Travel-Map-Roles`로 API에 넘긴다. `/api/proxy`와 로그인 감사 기록 요청이
  모두 보낸다. 브라우저가 보낸 같은 헤더는 proxy 허용 목록에서 버린다. 형식이 틀린 설정은 `invalid`를
  보내 API가 403으로 거부하게 한다(조용히 `admin`으로 올리지 않는다).
- API는 BFF 인증(CIDR + proxy secret + actor)을 통과한 요청에서만 이 헤더를 읽는다
  (`require_admin_frontend`, `require_ops_operator`의 BFF 경로). production에서 헤더가 없거나 비었거나
  모르는 역할이면 403이다. 개발 환경은 헤더가 **없을 때만** 세 역할 전부(기존 단일 관리자)다.
  운영자가 `curl`로 admin API를 부를 때도 production에서는 이 헤더가 필요하다.
- route 등급은 route policy의 `operator` 정책 route 안에서 나눈다(`kortravelmap.api.admin_roles`).
  기본은 method — 읽기는 `viewer`, 그 밖은 `operator`. 예외는 `ADMIN_ROLE_OVERRIDES`에만 두며
  `assert_route_policy_wiring`이 그 항목이 실제 route·method를 가리키는지 검사한다.

| 경로 | 최소 역할 |
| --- | --- |
| admin·ops 읽기(GET), `GET /v1/admin/me`, `GET /v1/admin/public-api-keys` | viewer |
| admin·ops 쓰기(POST·PUT·PATCH), ops 동작 tier 0~2(실행·일정·센서·취소·실패 음소거) | operator |
| `POST /v1/admin/public-api-keys`, `POST …/{id}/revoke`, `GET /v1/admin/auth-events` | admin |
| `require_admin_destructive_enabled`가 거는 파괴적 작업, 모든 DELETE, 중복 검토의 병합, ops 동작 tier 3(`run.force_terminate`) | admin |
| `POST /v1/admin/auth-events`(BFF 로그인 경계 기록) | viewer |

- ops 서비스 token(`ops:read`·`ops:cancel`·`ops:logs`)은 역할이 없고 기존 결박 규칙만 따른다.
- `GET /v1/admin/me`는 `{actor, roles}`(낮은 권한부터)를 돌려주며 rail 하단 공용 `AdminIdentity`가 쓴다.
- 설정 화면은 공용 `PublicApiKeyPanel`·`AuthEventTable`(UI 1.5.0)을 쓰고, 관리자가 아닌 세션은 키
  쓰기를 막고 로그인 기록을 요청하지 않는다. API가 같은 등급으로 다시 막는다.

## 개정 (2026-12-23, 공용 로그인과 접근 키)

로그인, 외부에 발급한 키, 서버 키의 구현을 kor-travel-common으로 바꾼다. 결정은 그대로이고 아래만 달라진다.

- **결정 5:** 키의 저장과 확인은 `kortravelcommon.external_keys`가 한다. 표 `ops.public_api_keys`는 그대로 쓰고 권한, 만료,
  한도, 사이트 열을 더한다(489). 확인할 때 DB를 읽지 않는다. 사용 중인 키를 메모리에 두고 주기적으로, 그리고 발급·바꾸기·폐기
  뒤에 바로 다시 읽는다.
- **결정 8:** 접속 주소는 앞단 프록시의 단 수(`KOR_TRAVEL_MAP_UI_TRUSTED_PROXY_HOPS`)로 정한다. 비우면 옛 이름
  `KOR_TRAVEL_MAP_UI_TRUST_PROXY_HEADERS`를 읽는다.
- 서버 키도 공용 확인 함수로 본다. 키마다 다음 키(`…_NEXT`)를 함께 받아 멈추지 않고 바꾼다. 권한은 앞과 같다. 운영 설정에서는
  짧은 값과 예시 값을 받지 않는다.
- 설정 화면은 공용 `ExternalKeysScreen`을 쓴다. `PATCH /v1/admin/public-api-keys/{id}`(만료와 한도)는 admin,
  `GET …/{id}/usage`는 viewer 등급이다.
- 발급과 목록 응답의 모양이 바뀐다. `public_api_key_id`는 `id`, `state`는 `status`, 발급 응답의 `key`는 `api_key`다.

운영 방법은 [access-keys.md](../runbooks/access-keys.md)에 있다.

## 개정 (2026-12-24, 관리자 계정 여럿)

결정 1의 단일 계정과 2026-12-17 개정의 세션 역할 설정을 [ADR-140](../adr/140-admin-accounts.md)으로 바꾼다.

- BFF는 요청마다 계정 저장소에서 이름과 역할을 읽어 `X-Kor-Travel-Map-Actor`와 `X-Kor-Travel-Map-Roles`로 넘긴다.
  `KOR_TRAVEL_MAP_ADMIN_SESSION_ROLES`는 없앴다. 저장소를 읽지 못하면 역할을 짐작하지 않고 503으로 답한다.
- 로그인과 로그아웃 기록은 계정을 확인하기 전에도 남기므로 늘 `viewer`로 보낸다. 화면에서는 남길 수 없다.
- 위 표에서 `DELETE`는 모두 `admin`으로 올린다. `DELETE`가 아니지만 지우거나 덮어쓰는 API와 외부 서비스의 변경 알림 등록도
  `admin`이다. 운영자가 쓰는 API의 전체 목록은 `packages/kor-travel-map-api/tests/test_admin_accounts.py`가 고정한다.
- 관리자 헤더가 하나라도 있는데 관리자 인증이 실패한 요청은 서버 키나 공개 키가 맞아도 403이다. 다른 서버는 관리자 헤더 없이
  자기 키만 보낸다.
