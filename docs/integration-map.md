# integration-map — PinVi 생태계 연동 정본 (T-217d, D-08)

4개 시스템(kor-travel-map · PinVi · kor-travel-concierge · kor-travel-docker-manager)의
포트·연동 방향·인증·envelope·계약 정본 위치를 **한 장**으로 고정한다.
"한쪽 갱신이 타 repo 전제에 전파되지 않는" 구조적 사고(2026-06-10 검토의 DEC-01류)
재발 방지가 목적이다. 분기별 상호 검증 절차는
[`runbooks/cross-repo-audit-checklist.md`](runbooks/cross-repo-audit-checklist.md).

> 본 문서는 **포인터 지도**다 — 계약 세부는 각 정본을 따른다(§4). 충돌 시 기계
> 정본(OpenAPI) > prose 정본 > 본 문서 순.

> **ADR-054 적용 완료**: public 배포명은 `kor-travel-map`, Python import root는
> `kortravelmap`이다. 구 import root용 호환 shim은 없다.

> **2026-07-27 전환 완료**: 2026-07-18에 발견한 legacy admin ops 삭제와 PinVi caller
> 불일치는 `T-ADM-C6c`에서 해소했다. PinVi는 canonical datasets/pipeline과 제한된
> `ops:read`/`ops:cancel` principal을 사용하고, Docker Manager는 T-VN-41F1J의 별도
> `ops:fixture` principal으로 Map-owned cancel-probe 수명주기만 호출한다. production compatible-pair 활성화와 C7
> destructive live 인수를 통과했다. 삭제된 ops 경로와 URL query Map API key는 호환
> 경로로 부활시키지 않는다.

## 1. 시스템·포트

| 시스템 | 역할 | 로컬 고정 포트 | 근거 |
|---|---|---|---|
| **kor-travel-map** | feature 정본 owner — 공공 API+후보 정규화·dedup·PostGIS 조회 (독립 Docker, ADR-045) | API **12701** · admin UI 12705 · Dagster 12702 · rustfs 12101/12105 · postgres — **standalone 5432 / n150 prod 공용 11000 안의 DB `kor_travel_map`**(이전 창 전까지 12700, 아래 ⚠️) | ADR-047, ADR-103 |
| **PinVi** | 사용자 여행 계획/협업/공유 서비스 — feature **consumer** | n150: postgres 공용 **11000**(DB `pinvi`) · api **12801** · dagster 12802 · web 12805 (PinVi 저장소 자체 기본값은 api 9021 · web 9022) | PinVi README, ADR-047 |
| **kor-travel-concierge** | YouTube 콘텐츠 → 장소 후보 추출/검수 — feature 후보 **provider**. 현 코드/provider 이름은 `kor-travel-concierge` 계열 | API **12601** · MCP 12602 · web 12605 | kor-travel-concierge `.env.example` / `docs/feature-export-api.md` |
| **kor-travel-docker-manager** | 공용 인프라 일괄 관리(docker-compose+Web UI) — **공용 PostGIS**(map 포함, ADR-103)·RustFS·관측 스택 소유 | PostGIS 공용 **11000**(map 전용 12700은 이전 창에서 퇴역, 아래 ⚠️) · RustFS S3 **12101**/console 12105 · Prometheus 12102 · cAdvisor 12103 · Grafana 12104(ADR-48 대역 예외 — Manager `docs/ports.md`; 옛 표기 12401/12301/12205는 낡은 값이었고 `12301`은 이제 transport gateway다) | kor-travel-docker-manager README, ADR-052 amendment, docker-manager ADR-35·ADR-53 |
| **kor-travel-transport** | 교통 데이터 수집·저장(오피넷 주유소·유가, 고속도로 돌발·휴게소·휴게소 유가, 공항 주차·메타데이터) — Map 주유소·휴게소·돌발·공항 feature의 **provider**(ADR-106) | **2026-10-14부터 호스트 odroid**(ADR-110 사실 갱신 절): 소비자는 **API gateway `12301`**을 부른다(odroid backend `12302`·frontend `12303`; 옛 n150 backend `14001`은 n150에 없다) · 공개 `pr-api` 경유 export 불가. 운영 origin 정본은 Manager compose 기본값(`KOR_TRAVEL_MAP_KOR_TRAVEL_TRANSPORT_BASE_URL`, Manager #476) + root `.env`; Manager ADR-58 R2(proposed) 뒤에는 registry `hosts:` 파생 기본값뿐이고 root `.env`의 URL 재정의는 `targets validate`가 거부한다(키·토큰만 `.env`). Map 저장소에는 주소를 적지 않는다 | kor-travel-transport ADR-013·ADR-014(proposed), Manager ADR-58 "잠정 시행", `docs/openapi.json` |
| (보조) kor-travel-geo | geocoding REST v2 정본. 현 API/env 표기는 kor-travel-geo 계열. **ADR-109(accepted, 2026-10-16 구현)**: Map은 `POST /v2/dataset/version`의 데이터 토큰 `data_token`(`dd1-`, geo ADR-069 — 그 저장소에서 accepted) **동등성** 소비자 — 다르면 릴리스 센서(기본 STOPPED)/`/detect`가 재지오코딩 계획을 만들고, 없으면 계획 없이 Skip, 첫 토큰은 기준선. 운영은 [`runbooks/geo-release-regeocode.md`](runbooks/geo-release-regeocode.md). **2026-10-14~15부터 호스트 odroid**(ADR-110 사실 갱신 절; API 12501·UI 12505, geo Dagster는 odroid 자체 plane), 포트 불변 — 운영 origin 정본은 Manager compose 기본값 `KOR_TRAVEL_MAP_DOCKER_GEO_BASE_URL`(Map 서비스 4곳, Manager #476/#479) + root `.env`; Manager ADR-58 R2(proposed) 뒤에는 registry `hosts:` 파생 기본값뿐이고 `.env` URL 재정의는 validate가 거부. n150 geo 컨테이너는 단계 11 전까지 남아 있으나 Map은 부르지 않는다 | **12501** | ADR-046/047, ADR-109, ADR-110·geo ADR-070(proposed) |

> ⚠️ **n150 prod의 PostgreSQL은 공용 instance 하나다 (ADR-103, Manager ADR-53).**
> map은 2026-09-29 10:48~11:33Z 이전 창에서 옮겼다(Part A 공용 튜닝 재시작 → Part B 이전, V1~V9 통과).
>
> | 포트 | 컨테이너 | 담는 것 | listen |
> |---|---|---|---|
> | **11000** | `kor-travel-shared-postgres` (`postgis/postgis:18-3.6`, 실행 image `sha256:4a43e3c3…`; 2026-10-27 16→18 pg_upgrade, Manager #562) | `kor_travel_geo`·`kor_travel_weather`·`kor_travel_transport`·`kor_travel_concierge`·`pinvi`와 각 `_dagster`, **`kor_travel_map`·`kor_travel_map_dagster`(2026-09-29부터)** | `127.0.0.1` |
> | ~~12700~~ | `kor-travel-map-postgres` | **2026-09-29 멈춤(exited, 컨테이너·PGDATA 보존)** — 이전 전 `kor_travel_map` · `_dagster`와 검증 잔여 `ktm_40b`·`ktm_bootstrap`·`ktm_gcverify*`. 72시간 관찰·소유자 수락 뒤 컨테이너만 제거(PGDATA는 롤백용으로 계속 보존) | — |
>
> 2026-08-17부터 한동안은 프로젝트마다 전용 인스턴스(geo 12500 · concierge 12600 · map 12700 ·
> pinvi 12800)였다. 그 뒤 map 외에는 공용 11000으로 옮겼고, 2026-09-28 Manager #429가 옛 전용
> 인스턴스들을 목록에서 지우고 n150의 `pinvi-postgres`를 내렸다(데이터 디렉터리는 보존).
> 같은 날 소유자가 map도 공용 instance로 옮기기로 결정했다(ADR-103) — 아래 "왜 DB만 나누는
> 것으로 부족했나"의 cluster 전역 문제는 Manager가 막는다: Map DB의 PUBLIC CONNECT를 닫고
> (다른 프로젝트 role은 CONNECT할 수 없다), 앱 DB에 연결 상한을 건다. `ktm_*` role 이름은
> cluster 전역을 점유한다(받아들인 위험).
>
> **이전 뒤 달라지는 것** — 공용 instance는 glibc 이미지(이전 당시 PG 16.9·PostGIS 3.5.2, 2026-10-27부터
> PG 18.6·PostGIS 3.6.4, collation `en_US.utf8`)다. 순서가 digest·lock·Python 비교에 들어가는 text 키는
> `COLLATE "C"`로 고정했고, CI `integration` job은 그 digest 하나에서 돈다(`lane: pg18`, ADR-118). Map bootstrap은 그
> instance의 기존 admin으로 fresh DB에서 한 번 돈다(새 superuser 없음).
>
> **`5432`를 듣는 것은 없다.** 옛 문서를 보고 그리로 붙으면 연결 자체가 실패한다.
>
> **왜 DB만 나누는 것으로 부족했나** — `role`·ACL·확장은 DB가 아니라 **cluster
> 전역**이다. 2026-08-15에 map을 전용 인스턴스로 뺀 뒤에도 통합 인스턴스에 `ktm_`
> 역할 7개가 남아 있었고, map migrator 자격증명으로 `kor_travel_geo`에 실제로
> 접속됐다(`CONNECTED as ktm_feature_migrator`). 그것이 docker-manager ADR-35가 map을
> 분리한 근거이고, 같은 근거가 concierge·pinvi에도 적용돼 2026-08-17에 넷으로 나눴다
> (그 뒤 map 외에는 다시 공용 11000으로 모였다 — 위 표).
>
> ⚠️ `docker exec <컨테이너> psql`에 **반드시 `-p`를 준다.** 전부
> `network_mode: host`라 포트를 생략하면 컨테이너 기본값(5432)을 찾아 실패한다.
> map DB에 닿을 때는 instance·port·superuser를 외워 쓰지 않는다 — 실행 중인 Map API
> 컨테이너의 `KOR_TRAVEL_MAP_PG_DSN`이 정본이다. `scripts/n150/adjudicate.sh`는 그 컨테이너
> 안에서 읽기 전용으로 세고, `scripts/n150/repin.sh`는 D2 fixture DSN을 그 DSN에서 유도한다.
>
> 잔여물 주의 — `ktm-tvn36-db`(:18736) / `ktm-tvn38-db`(:18732)에도 같은 이름의 DB가
> 있지만 `features`가 1행인 껍데기다. 정본이 아니다.

## 2. 연동 방향 (데이터 흐름)

```
[공공 API provider 라이브러리들]──────────────┐
                                              ▼ (krtour Dagster live fetch)
[kor-travel-transport :12301] ──(service export pull, ADR-106)──┐
   GET /v1/service/exports/{fuel-stations,rest-areas,          │
       rest-area-fuel-prices,rest-area-food,                   │
       highway-incidents/active,airports}                      ▼
[kor-travel-concierge :12601] ──(REST export pull)──▶ [kor-travel-map :12701]
   GET /api/v1/features/{snapshot|changes}        feature_id 생성·dedup·정합성
   (krtour Dagster가 주기 pull, ADR-053)                │
                                                        │ OpenAPI /v1 (HTTP)
                                                        ▼
                          [PinVi api :9021] ◀──(read: in-bounds/search/nearby/
                            trip·POI·공유·협업          batch/categories
                                  ▲                     /providers + curations
                                  │                     — weather 경로는 ADR-105로 제거)
                                  │                  ◀──(admin: /v1/admin/features*
                          [PinVi web :9022]          — 사용자 제안 승인 반영, ADR-051;
                                                       ops: canonical datasets/pipeline)

[kor-travel-docker-manager] ═══ 인프라 계층(별도 데이터 흐름 없음): PostGIS 4개(125/126/127/128 대역의 x00)·RustFS(12101) 구동/관리
[kor-travel-docker-manager Prometheus :12401] ┄┄(목표: Authorization Bearer metrics token으로
       12701 scrape — ADR-066 T-VN-02. 현재 docker-manager prometheus.yml에
       12701 job 없음, 배포 시 인증과 함께 신규 추가)┄▶ [kor-travel-map :12701/metrics]
```

- PinVi ↔ kor-travel-map: **HTTP만**(라이브러리 import·공유 DB 없음, ADR-045/PinVi ADR-026).
- transport·weather가 원천인 **장소 상세 정보**(주유소 등급·이력, 공항 운항·주차, 역 시간표 등)는 PinVi 서버가 원천 서비스의
  service export에서 직접 읽는다(ADR-135, PinVi ADR-086 — 2026-12-02 소유자 정책). Map은 장소 카탈로그·지도 표면과 원천 조인 키를 낸다.
- PinVi 탐색 지도 in-bounds 필터는 ADR-134 선택자(`match`·`exclude`, OR·제외 우선)로 옮겨 간다 — Map 응답
  `meta.feature_match` echo를 PinVi가 집합으로 대조해 다르면 fail closed. 계약·배포 순서(PinVi 재vendor가 쌍 교체보다
  먼저)는 [`architecture/feature-match-selectors.md`](architecture/feature-match-selectors.md).
- PinVi admin ops의 현재 계약은 `/v1/ops/datasets`·`/v1/ops/pipeline`이다. 삭제된
  `/v1/ops/dagster/summary`·`/v1/ops/providers*`·`/v1/ops/import-jobs*`는 alias로 부활시키지
  않는다. KTM frontend 전용 BFF secret·trusted CIDR을 PinVi에 공유하거나 넓히지 않으며
  server-to-server용 최소 service/operator principal을 별도로 둔다.
- service principal은 `X-Kor-Travel-Map-Ops-Token`과 권한 설명용
  `X-Kor-Travel-Map-Ops-Scope`를 함께 보낸다. read secret은 canonical datasets/pipeline의
  `GET` + `ops:read`, cancel secret은
  `POST /v1/ops/pipeline/executions/import_job/{id}/cancel` + `ops:cancel`에만 결박한다. scope
  문자열 자체는 권한 근거가 아니며 secret·method·exact route가 모두 맞아야 한다. cancel
  결박은 canonical hyphenated(8-4-4-4-12) UUID 표기만 exact 매칭한다 — 비정규 UUID 표기는
  `403` fail-closed다. API를 ASGI `root_path`(prefix) 아래에 mount하면 exact path 매칭이
  전부 실패해 cancel binding이 전면 fail-closed된다(현 배포는 root mount 전제). schedule,
  policy, preview, claim, update-request 등 나머지 mutation은 service principal에 항상 `403`이고
  trusted frontend BFF만 실행한다. token 누락은 `401`, token 또는 결박 불일치는 `403`, token이
  있는데 scope가 없거나 알 수 없는 값이면 `422` RFC7807이다. 감사 actor는 설정값이 아닌
  코드 상수 `service:pinvi`이며 요청 `X-Kor-Travel-Map-Actor`를 신뢰하지 않는다. 제거된
  `KOR_TRAVEL_MAP_API_OPS_ACTOR`가 존재하면 API 시작을 거부한다. T-VN-41F1J의 fixture
  secret은 `PUT|GET /v1/ops/contract-fixtures/c6c-cancel-probe/{transaction_id}`와
  `POST .../{transaction_id}/finalize` + `ops:fixture`에만 결박하고, actor는 코드 상수
  `service:docker-manager`다. fixture token은 read/cancel token이나 PinVi 권한을 넓히지 않는다.
- 관리자 BFF 요청에는 세션 기준 역할 `X-Kor-Travel-Map-Roles`(`viewer`·`operator`·`admin`, BFF 환경
  `KOR_TRAVEL_MAP_ADMIN_SESSION_ROLES`)가 붙는다. production API는 이 헤더가 없거나 틀리면 `403`이다.
  서비스 token principal은 역할이 없고 위 결박만 따른다. 등급 표는
  `docs/architecture/admin-login-proxy-public-api-keys.md` 2026-12-17 개정.
- 이 principal은 canonical datasets/pipeline router에만 적용한다. 기존 trusted frontend BFF는
  그대로 통과하고 `/v1/admin/*`, legacy unguarded ops, frontend BFF 인증 권한은 얻지 않는다.
- map API는 `KOR_TRAVEL_MAP_API_OPS_READ_TOKEN`,
  `KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN`, `KOR_TRAVEL_MAP_API_OPS_FIXTURE_TOKEN`, production 필수 게이트
  `KOR_TRAVEL_MAP_API_OPS_PRINCIPAL_REQUIRED`, PinVi API는
  `PINVI_KOR_TRAVEL_MAP_OPS_READ_TOKEN`과
  `PINVI_KOR_TRAVEL_MAP_OPS_CANCEL_TOKEN`을 사용한다. 양쪽 token은 각각 모든 공백을 금지한
  32자 이상이며 세 token은 서로와 admin BFF secret·public service token과 모두 달라야
  한다. fixture token은 Docker Manager에만 주입한다. map local은 required=`false`일 때 세 token이
  모두 없거나 모두 명시적 빈 문자열인 경우만 principal을 끌 수 있다. missing+empty, 한쪽 empty/non-empty, partial set은 direct
  uvicorn과 launcher에서 모두 거부한다. n150 production은 required=`true`와 non-empty 세 token을
  함께 주입한다. map token/required는 API package env에만 두고 root `.env`, frontend,
  Dagster webserver/daemon에는 주입하지 않는다. Dagster image entrypoint도
  `KOR_TRAVEL_MAP_API_OPS_*`가 하나라도 존재하면 값이 비어 있어도 시작을 거부한다.
- n150에서는 `kor-travel-docker-manager` 배포 lane이 map API의 required=`true`와 세 token,
  PinVi API의 read/cancel 대응 token, Manager의 fixture 대응 token을 각 컨테이너에만 주입한다.
  fixture token은 PinVi container에 절대 주입하지 않는다. 2026-07-27 canonical
  read/cancel principal smoke와 C7을 통과해 활성화했다. 이후 배포도 secret 선주입 → map API →
  signed read/cancel smoke → PinVi API 순서를 유지하고, rollback은 검증된 Map/PinVi image
  pair를 함께 복원한다. 한 token이라도 없거나 짧거나 공백을 포함하거나 세 token 중 둘이 같으면
  새 pair를 활성화하지 않는다.
- `/v1/features/search` cursor 서명에는 API 전용
  `KOR_TRAVEL_MAP_API_CURSOR_SIGNING_SECRET`을 사용한다. 이 값은 public API key나
  admin/service/ops/metrics credential과 공유하지 않고 map API container에만 주입한다.
  production features surface는 공백 없는 32자 이상 값이 없으면 기동을 거부한다. n150
  cutover에서는 API 재생성 전에 secret을 먼저 주입하고, 첫 page cursor로 같은 query의 다음
  page 성공과 query 변경·변조 cursor의 typed 422를 확인한다. 값 rotation은 발급 당시 key로
  만든 기존 cursor를 즉시 무효화하므로 배포 창의 허용 동작으로 기록하며, local-dev의
  process-local fallback은 재시작·multi-worker 간 cursor 연속성을 보장하지 않는다.

| PinVi 용도 | 폐기된 KTM 호출 | 현재 canonical 호출 | 적용된 의미 변환 |
|---|---|---|---|
| ETL/Dagster summary | `GET /v1/ops/dagster/summary` | `GET /v1/ops/pipeline/overview` | 새 overview DTO로 PinVi summary 재조립; 관측 metrics는 별도 `ops:read` 인증 표면 |
| provider/dataset 상태 | `GET /v1/ops/providers*` | `GET /v1/ops/datasets`, `GET /v1/ops/datasets/detail` | provider-only 행을 provider×dataset×exact-scope projection으로 교체 |
| import job 목록 | `GET /v1/ops/import-jobs` | `GET /v1/ops/pipeline/executions?kind=import_job` | legacy job envelope를 root execution timeline·cursor 계약으로 교체 |
| import job 취소 | `POST /v1/ops/import-jobs/{id}/cancel` | `POST /v1/ops/pipeline/executions/import_job/{id}/cancel` | body operator 제거, 인증 principal actor + reason만 전달 |

- PinVi curated plan import: kor-travel-map canonical curation collection/item을
  service detail-snapshot(`/v1/service/curation-{collections,items}/…/detail-snapshot`)으로
  읽어 PinVi `app.curated_trip_plans` / `app.curated_plan_pois`에 복사한다.
  `notice_plans`는 PinVi 호환 API alias일 뿐 신규 정본명이 아니다. 전환기 legacy
  `curated_features` overlay와 그 REST 표면은 T-VN-40C에서 물리 삭제됐고, 예전 참조를
  옮기는 대응표는 `GET /v1/service/curation-cutover/identity-mappings`가 제공한다.
- kor-travel-concierge → kor-travel-map: **pull 모델** — concierge는 export API만 제공, krtour Dagster가
  가져가 `FeatureBundle`로 소유(ADR-053). `operation=upsert` 적재 /
  `reject`·`tombstone` → 대응 feature `status='inactive'` 전환(ADR-050 #4, T-217b).
- PinVi ↛ kor-travel-concierge: 직접 연동 없음 — YouTube 후보는 kor-travel-map feature를 통해서만
  PinVi에 도달한다. PinVi `curated_trip_plans` 생성에도 kor-travel-concierge는 관여하지 않는다.
- kor-travel-geo ↔ kor-travel-map — **Map → geo(현재)**: `POST /v2/{reverse,geocode}`·`/v2/regions/within-radius`를
  적재·admin 이슈 액션·`sigungu_by_radius` scope가 호출한다(header key 인증, §4). **geo 릴리스 감지(현재 동작, ADR-109
  accepted 2026-10-16)**: geo는 Map을 호출하지 않는다. Map Dagster 센서 `kor_travel_geo_release_sensor`(기본 **STOPPED**)
  또는 admin `/v1/ops/geo-releases/detect`가 `POST /v2/dataset/version`을 읽어 `data_token`(geo 저장소 ADR-069, accepted)이
  바뀌면 in-process로 계획을 만들고 전용 feature load job을 RunRequest로 띄운다(큐 `feature_update_requests` 아님).
  재빌드(토큰 동일)는 0건, `data_token` 없음은 Skip, 첫 토큰은 기준선. MOIS 항목은 센서가 내지 않는다(운영자 수동).
  주기·Skip 조건·전이 규칙은 ADR-109 결정 5, 운영은 [`runbooks/geo-release-regeocode.md`](runbooks/geo-release-regeocode.md).
- **Map → geo·transport가 LAN을 건넌다(2026-10-14~15 이전 실행, [종전 ADR-110](architecture/geo-transport-odroid-host-move.md) proposed — 사실 갱신 절).** 두 피호출자는
  odroid에 있고(geo `12501`, transport API gateway `12301` — 위 transport 박스의 포트) 화살표는
  n150 → odroid LAN이며, 피호출자 다운은 RST가 아니라 **timeout**이다 — client timeout은 connect/read로 나뉜다(T-MAP-02):
  connect **4 s**(geo·transport 공통), read·write·pool geo **10 s**·transport **30 s**. 생성 지점은 팩토리
  `geo_http_timeout`·`transport_http_timeout`만 쓴다(lint 강제; file:line은 ADR-110 컨텍스트 3). 값의 자리는 오늘 Manager compose 기본값 +
  root `.env`이고, Manager ADR-58 R2(proposed) 뒤에는 registry `hosts:` 파생 기본값뿐이라 root `.env`의
  URL 재정의는 `targets validate`가 거부한다 — Map 저장소에는 주소를 적지 않는다(#508 redaction
  guard도 같은 뜻). geo 키 검증의 의미는 바뀌지 않는다(오늘도 대조된다 — ADR-110 컨텍스트 4; geo 재적재 뒤 재발급만
  절차). UI 재빌드 없음(BFF `/api/geo`는 런타임 `KOR_TRAVEL_GEO_INTERNAL_URL` 우선). weather는 Map이 호출하지
  않으므로(ADR-105) 해당 없음.

PinVi admin Feature 목록·단건의 별도 service read 계약은
[전용 scope 보고서](reports/2026-10-25-pinvi-admin-feature-read-scope.md)를 따른다.
기존 admin write/BFF 또는 legacy token에 읽기 권한을 암묵적으로 추가하지 않는다.

## 3. 인증·envelope — 표면별 의도적 차이 (D-08)

통일하지 않는다 — 표면 성격이 다르다. 아래 표가 "왜 다르지" 재논의를 막는 고정값이다.

| 표면 | 현재 인증 경계 | 성공 envelope | 에러 |
|---|---|---|---|
| kor-travel-map 공용 read (`RoutePolicy.PUBLIC_KEYED`) | production에서 `X-Kor-Travel-Map-Api-Key` 또는 `X-Kor-Travel-Map-Service-Token`. URL `key` query는 폐기했고 full/user OpenAPI는 route policy에서 같은 OR 계약을 생성한다 | `{data, meta}` — `meta.page.next_cursor` | RFC7807 `problem+json`(top-level `code`) |
| kor-travel-map service resource (`/v1/features/batch` — weather batch는 ADR-105로 제거, `/v1/service/cache-target*`, `/v1/service/refresh-requests*`, `/v1/service/feature-alias-maps*`) | production 필수 `X-Kor-Travel-Map-Service-Token`; cache-target은 command=`{command}`, consumer=`{read,claim,ack,nack,snapshot}`, restore=`{restore-fence}`, recovery=`{recovery,recovery-replay}` exact 역할 principal과 canonical consumer/system binding을 추가 결박 | 〃 | 〃 |
| kor-travel-map PinVi admin Feature read (`/v1/service/admin-features`, `/v1/service/admin-features/{feature_id}` — GET 둘뿐) | 전용 `X-Kor-Travel-Map-Service-Token`. API는 digest `KOR_TRAVEL_MAP_API_PINVI_ADMIN_FEATURES_READ_TOKEN_SHA256`만 들고 scope `pinvi:admin-features:read` principal로 해석한다. 미설정이면 fail-closed(401). 다른 scope의 유효 자격 증명은 403이며, 그 판정과 기동 distinctness는 `settings.py`의 inbound 자격 증명 목록 하나를 쓴다. AdminBFF secret·legacy service token에 읽기 권한을 더하지 않는다([보고서](reports/2026-10-25-pinvi-admin-feature-read-scope.md)) | admin read와 같은 `{data, meta}`·DTO | 〃 |
| kor-travel-map admin + canonical ops (`/v1/admin/*`·`/v1/ops/{datasets,pipeline}*`) | same-origin Next.js BFF의 proxy secret + actor + trusted peer CIDR. Docker는 secret 필수·frontend 단일 `/32` | 〃 | 〃 |
| kor-travel-map ops live WebSocket | BFF가 발급한 짧은 수명 HMAC subprotocol ticket + DB nonce 단일 소비 + bounded lease | WebSocket event frame | 인증/만료는 data frame 없이 close 4401/4408 |
| kor-travel-map Prometheus `/metrics` | production 필수 `KOR_TRAVEL_MAP_API_METRICS_TOKEN`의 `Authorization: Bearer` scrape identity(ADR-066 결정 4, T-VN-02) | Prometheus exposition | 비-Bearer/불일치 401 |
| kor-travel-map 관측 ops (`/v1/ops/{metrics,consistency/*,health-deep,dedup-reviews,calls/outbound,calls/inbound}`, deprecated 별칭 `api-call-logs`) | AdminBFF 또는 `X-Kor-Travel-Map-Ops-Token` + `X-Kor-Travel-Map-Ops-Scope: ops:read` | 표면별 기존 envelope(`calls/*`는 공용 운영 envelope) | RFC7807 `problem+json` |
| kor-travel-map 운영 로그·타임라인·호출 한 건 (`/v1/ops/logs`, `/v1/ops/system-logs`, `/v1/ops/timeline/{request_id}`, `/v1/ops/calls/{call_id}`) | AdminBFF 또는 `X-Kor-Travel-Map-Ops-Token`(**`KOR_TRAVEL_MAP_API_OPS_LOGS_TOKEN`**) + `X-Kor-Travel-Map-Ops-Scope: ops:logs` — logs token은 이 네 경로(GET)에만 결박, `ops:read` token은 403 | 공용 운영 envelope `{data, meta}`(`meta.page.next_cursor` = 서명 cursor), `system-logs`는 옛 응답 모양 | RFC7807(`CURSOR_TAMPERED` 422 포함) |
| kor-travel-map C6c contract fixture (`/v1/ops/contract-fixtures/c6c-cancel-probe/*`) | Docker Manager만 `X-Kor-Travel-Map-Ops-Token` + `X-Kor-Travel-Map-Ops-Scope: ops:fixture`; AdminBFF·PinVi·read/cancel token은 불허 | `{data, meta}` durable fixture receipt | RFC7807 `problem+json` |
| kor-travel-concierge export (`/api/v1/features/*`) | DB `read` scope `X-API-Key` | **무-envelope** `{items, next_cursor, has_more}` (내부 export 단순 계약) | HTTP status |
| kor-travel-transport export (`/v1/service/exports/*`) | `X-Kor-Travel-Transport-Service-Token`(32자+, transport `TRANSPORT_SERVICE_EXPORT_TOKEN` = Map `KOR_TRAVEL_MAP_KOR_TRAVEL_TRANSPORT_SERVICE_TOKEN`) **그리고** 접속 peer 주소(transport `SERVICE_EXPORT_ALLOWED_CLIENTS_CSV`, 기본 loopback — `Host` header는 보지 않는다). 어긋나면 404로 경로를 숨긴다. Map 쪽 base URL은 `KOR_TRAVEL_MAP_KOR_TRAVEL_TRANSPORT_BASE_URL`(운영: **2026-10-14부터 odroid transport API gateway `12301`** — 값은 Manager compose 기본값/root `.env`; gateway가 `/v1/service/exports/*`를 n150 LAN 주소에만 연다(XFF 불가, peer = Map code-server의 LAN 주소). 2026-10-15 실측: 토큰 200·무토큰 404 — ADR-110 사실 갱신 절 3) | **무-envelope**. 주유소·휴게소·휴게소 유가는 `{items, next_cursor, has_more, collection}` cursor 페이지, 돌발은 `{collected_at, items, collection}` 활성 집합 전체, 공항은 `{generated_at, items}`. 근거 수집 이력 없음·실패·stale이면 모든 export가 503 | RFC7807 `problem+json`(+ 가산 `code`·`Retry-After`, 2026-11-24). Map은 `failure_kind`(`transport_hidden`·`transport_not_current`·`transport_empty`·`transport_contract`·`transport_malformed_upstream`·503 code별 10종(T4 전용 `EXPORT_QUERY_TIMEOUT` 제외)·`transport_request_rejected`)로 가른다 — packages/kor-travel-map-dagster/README.md, ADR-106 2026-11-24 개정 |
| PinVi 자체 API (`:9021`) | 쿠키 세션/OAuth | PinVi 자체 `Envelope` | PinVi 자체 |

**공개 read의 prod 자격 증명 — 지금은 service token뿐이다(소유자 결정 2026-12-04).** prod Map
`ops.public_api_keys`에는 행이 없고, 그것이 **의도된 상태**다. 공개 키는 외부 소비자가 생길 때
발급한다.

- 지금 공개 표면을 부르는 내부 소비자는 공개 키를 쓰지 않는다 — PinVi는
  `X-Kor-Travel-Map-Service-Token`, admin UI는 trusted proxy(BFF)다. Map 공개 키 env를 가진 prod
  컨테이너는 없다.
- **표가 비어 있으면 `X-Kor-Travel-Map-Api-Key` 요청은 전부 401이다.** 장애가 아니라 ADR-060대로
  fail-closed한 결과다(활성 key가 없으면 거부). 공개 표면 smoke는 소유자 승인 아래 service token으로 부른다.
- 경위: 2026-09-29 공용 instance로 옮길 때(ADR-103) Map DB를 새로 만들었고 키를 다시 발급하지 않았다
  (2026-12-04 읽기 전용 확인 — `n_tup_ins`·`n_tup_del` 0, `relfilenode = oid`). 2026-08-05 H42 재적재 때도
  같은 모양으로 사라졌다. DB를 새로 만들면 키는 따라오지 않는다 — 이전·재생성·복원 체크리스트에 확인 칸이 있다.
- **발급할 때:** admin UI 설정 화면(또는 BFF를 거친 `POST /v1/admin/public-api-keys`, body `label`)으로 만든다.
  admin proxy를 거쳐야 `created_by`에 운영자 actor가 남고 감사된다 — DB에 직접 INSERT하지 않는다.
  원문은 발급 응답에만 한 번 나오므로 받은 즉시 Manager root `.env`의 소비자 변수에 넣는다(채팅·로그·저장소에
  남기지 않는다). 폐기는 `POST /v1/admin/public-api-keys/{public_api_key_id}/revoke`다.

PinVi 기본 관리자 Feature 검색을 연결할 때는 `search_scope=feature`로 이름·주소·ID를 검색한다.
기본 all은 원천 식별자(`source_entity_id`·현재 `source_record_key`)까지 본다. 원천 JSON 본문은
2026-11-10(#1475)부터 어느 범위에서도 검색하지 않는다. 중복 검토 목록은 `GET /v1/ops/dedup-reviews`에
기존 ops read 자격을 보내며, admin 쓰기나 public/service principal로 fallback하지 않는다.
Map 변경 머지 뒤 PinVi 소비자 PR에서 경로·parameter를 연결한다.


좌표는 전 구간 WGS84 평면 `lon`/`lat`(lon-first), bbox는 분리 4-float
`min_lon/min_lat/max_lon/max_lat`(ADR-048 #10 — cross-repo 정본).

### 3.1 vNext PinVi 단계적 cutover

ADR-073의 공개 조회·검색, canonical ops principal, 5-state feature batch는 현재 OpenAPI와
production compatible pair에 반영됐다. (sparse weather batch는 ADR-105로 Map에서 제거됐다.)
cache target처럼 미완인 항목은 각 T-VN task와 PinVi consumer가 함께 준비된 compatible
pair에서만 활성화한다. 현재 계약은 배포 source에 결박된 OpenAPI snapshot으로 판정한다.

**2026-08-25 이후 정본은 docker-manager의 pinned runtime manifest version 6과 rebuild
journal version 8이었다.** v4 compatible-pair와 manifest v5/journal v7은 C7 신뢰 경계에서
호환 변환 없이 퇴역했다. **2026-09-26~27 Manager ADR-51:** v8 journal은 B3에서 코드째 지워졌고,
D-1부터 M05·`pin verify`는 `deploy-status.json`을 보며, v6 manifest 쓰기는 D-2에서 멈춘다 —
아래 v6/v8 서술은 이력이다.

> **ADR-102 결정 6 (2026-09-26) — Map은 v6/v8을 더 읽지 않는다.** 아래 목록 중 "C7이 요구한다"는
> 서술은 이력이다. C7·D2 러너(`scripts/run-c7-prod-live-e2e.sh`,
> `scripts/run-admin-feature-live-acceptance.sh`)는 핀된 SHA의 평범한 체크아웃에서 돌고, Manager의
> manifest·journal·host attestation을 재파싱하지 않는다(`scripts/lib/c7_prod_attestation.py` 삭제).
> 떠 있는 image가 핀된 세대인지는 Manager가 대조하고, Map 러너는 caller env와 `docker inspect`로
> origin·compose runtime·cursor secret 위생·Map image revision·executor label만 본다
> (`scripts/lib/c7_prod_runtime.py`). 따라서 Manager 내부 파일의 모양 변경(ADR-51의
> `deploy-status.json` 전환 포함)은 Map과의 paired PR을 요구하지 않는다.

- v6 manifest는 `{version, active_generation}` 두 키만 갖는다. `active_generation`은 일곱
  image ID(Map API·UI·Dagster web·Dagster daemon, PinVi API·web·dagster), Map/PinVi source
  revision, 세 schema head(`map_application_head`·`map_dagster_head`·`pinvi_head`),
  `pinset_sha256`, application `300` paired candidate evidence와 `recorded_at`의 exact
  15-field다. rollback slot은 없다.
- v8 journal은 그 세대를 commit한 transaction의 receipt다. C7은 phase `committed`,
  candidate가 manifest `active_generation`과 **전체 동등**, candidate evidence의 중복 결박,
  application create/final DB identity, root/finalize operation result, application/metadata
  permit digest, Dagster metadata DB/LOGIN role identity, cancel probe `finalized`를 exact
  schema로 요구한다.
- Map C7 attestation(host document version 4)은 일곱 image ID를 실제 compose runtime과 각각
  비교하고, 세 schema head·`pinset_sha256`·journal `transaction_id`를 generation과 exact
  대조한다. Map application head는 runner가 측정한 실제 Alembic head와도 대조한다.
  v4/v5 manifest, v7 journal이나 누락·추가 필드는 호환 변환 없이 거부한다.

C7P 코드 병합만으로 production 활성화가 되지는 않는다. initial C6c/C7 cutover는
producer/consumer blocker를 닫고 main의 exact commit으로 image를 빌드한 뒤 2026-07-27
완료했다(당시 v4 capture 경로). 후속 세대는 rebuildable transaction → attestation → live
인수 순서를 반복한다.

#### M05 runtime pinning·결박 정본 (2026-08-28)

M05의 새 후보를 만들 때 Map·PinVi 어느 저장소도 현재 runtime pinset을 수동 SHA 전사,
source 상수, 또는 자체 Compose 명령으로 바꾸지 않는다. **`kor-travel-docker-manager`의
trusted `ktdctl`만이 pinning·Map/PinVi pair 결박·one-shot 실행 계약의 정본**이다. 새
후보는 `ktdctl pin rotate-pair` 한 번으로 두 revision을 함께 회전한다. role별 `pin rotate`와
기존 terminal pinset의 재사용은 금지한다.

PinVi의 isolated Compose 경로도 이 권한 경계를 우회하지 않는다. Manager가 해당
transaction·pinset·Manager/Map/PinVi revision에 결박해 private `0600`으로 만든 admission
receipt를 PinVi가 no-follow로 검증할 때만 실행을 허용한다. 호출자가 준 환경변수 marker,
수동 Compose 명령, 임의 receipt는 admission이 아니며 legacy marker는 명시적으로 거절한다.
이 receipt 생성·주입과 검증 계약의 정본 역시 Docker Manager `ktdctl` release와 PinVi paired
PR이다.

회전 뒤에는 인증된 Manager API `GET /api/v1/runtime-pins`로 pair를 확인하고, n150에서
`sudo ktdctl pin verify`가 exit 0이며 M05 launcher의 source pair preflight가 통과해야 한다.
Manager ADR-51 D-1(#411)부터 그 preflight는 커밋된 `deploy-status.json`(committed·현재 release
pinset·Map application head)을 보고, `GET /api/v1/pinned-runtime/generation`과 `pinset_binding`
(`pending_rebuild`/`match`)은 삭제됐다. 직전 배포가 실패해 `in_progress`로 남았으면 한 번 커밋될
때까지 M05는 거부한다. private deploy-status와 raw launcher 출력은 Map·PinVi consumer가 읽지 않는다.
(ADR-102 결정 6 이전에는 Map C7 attestation이 manifest v6/journal v8을 소비해 paired PR이
필요했다 — 그 소비는 사라졌다.)

따라서 새 M04/M05 n150 isolated E2E의 순서는 Manager release와 Map·PinVi source CI, exact-head
전문 적대 리뷰 두 건, `rotate-pair`, 재구축 커밋, `pin verify` 0과 M05 preflight 통과, 새
root-owned leaf의 정확히 한 번인 launcher다. terminal receipt가 나오면 그 exact pinset은 Manager registry에서
즉시 block하고 어떤 consumer도 재실행하지 않는다.

| 변경 | PinVi 선행 조건 | KTM 전환 조건 |
|---|---|---|
| ops datasets/pipeline | **완료** — canonical caller, 최소 service/operator principal, 삭제 경로 0건 | **완료** — commit pair 인증·응답 smoke와 C7 |
| ops 관측 read | **완료** — consistency/log caller `ops:read` 전환과 direct caller inventory | **완료** — operator gate·route exception 0건, production principal smoke |
| feature batch | 5-state typed DTO, transport 503 stale 유지, opaque UUID 보존 | state classifier와 revision, pinned service OpenAPI |
| Feature UUID | legacy alias-map DB 이관과 모든 FK/consumer 참조 shadow 검증 | UUID read/write 전환, alias lookup 보존, checksum 일치 |
| ~~weather~~ | **제거(ADR-105, 2026-10-01)** — 날씨 정본은 kor-travel-weather, PinVi는 T-365에서 이미 옮겼다 | 해당 없음 — Map에 weather 경로 없음 |
| cache target/refresh | **paired PR 전 미완** — generation·conditional ETag·Idempotency-Key·strict pull consumer | **producer foundation 진행** — service resource, restore fence, same-tx outbox, pull lease/replay/snapshot |
| public/operator 분리 | 공개 DTO의 raw lineage 의존 0건, operator principal 사용 | route matrix·read-only DB role·표면별 OpenAPI SHA |

Cutover는 consumer 배포 → contract/OpenAPI SHA 확인 → production clone의 **읽기 전용** shadow
검증 → KTM write fence → KTM API/DB의 controlled forward handoff → PinVi 활성화 → 양방향
smoke → soak 순서다. `300` baseline 이후 clone은 검증용 관측 입력일 뿐 production DB의
복원원본이 아니다. PITR, dump restore, Alembic downgrade/stamp-back, 이전 pinned compatible
pair로의 rollback은 지원하지 않는다. 어느 gate든 실패하면 새 writer를 열지 않고 해당 단계에서
멈춘 뒤 새 forward-fix candidate와 controlled handoff로만 해소한다(ADR-075).

`/v1/features/search` 전환에는 `include_total=false`의 COUNT 0회, `true`의 COUNT 1회,
동일 정규화 query에서만 이어지는 signed cursor, 알 수 없는 version·변조·query mismatch의
typed 422를 포함한다. production API의 cursor signing secret은 다른 runtime과 frontend로
전파하지 않으며 실제 값은 배포 전용 env에만 둔다.

현재 compatible pair에 포함된 공개 read·feature batch는 활성 계약이다. 후속 service resource는
각 T-VN task와 PinVi mirror task가 활성화 시점을 소유한다.
어느 경우에도 구 계약용 호환 alias는 두지 않는다.

#### cache target paired stream (ADR-081)

cache target 전파는 Map→PinVi callback push가 아니라 PinVi가 Map service stream을 pull하고
contiguous prefix를 ACK하는 at-least-once 계약이다. 양쪽 공통 event discriminator는
`event_type`이고 exact 값은 다음 네 개뿐이다.

- `cache_target.state_applied`
- `cache_target.links_reconciled`
- `refresh_request.status_changed`
- `cache_target.reconciled`

Map은 `restore_epoch`, PinVi는 target `source_generation`, Map result writer는
`target_sequence`를 소유한다. target 의미 순서는 이 tuple이고 global sequence가 배정한
`relay_order` cursor는 external system별 delivery prefix에만 쓴다. event inbox commit과 ACK는 순서가 다르다. PinVi는 inbox dedupe,
target tuple CAS, DB cache generation, consumer checkpoint를 한 transaction에 먼저 commit하고
그 뒤 ACK한다. ACK 유실은 동일 event 재전달이며 side effect를 추가하지 않는다.
`external_system`과 `target_key`는 양쪽 모두 trim된 Unicode NFC canonical form으로 전송한다.
`target_key` 상한은 source와 refresh scope 모두 512자다. Map API/repository/DB가 비정규 identity를
거부하므로 NFC-equivalent identity를 별도 target/request로 생성해 snapshot Merkle이나 refresh를
오염시킬 수 없다.

Map의 모든 outbox writer transaction은 system stream을 head/target/link보다 먼저 잠근다. DB trigger는
그 stream lock 뒤에만 global sequence에서 `relay_order`를 배정하므로 각 external system cursor는 같은
stream에서 늦게 commit되는 더 낮은 event를 추월하지 않는 commit-safe prefix다. global sequence는 번호의
전역 uniqueness만 제공하고 서로 다른 stream의 commit 순서를 보장하지 않는다. snapshot reuse cursor는 생성 당시의 안전한 lower-bound로
유지될 수 있으므로 PinVi는 그 뒤 event를 재조회하고 immutable inbox receipt로 중복을 제거한다.

**2026-08-20(Map migration `0231`)**: snapshot이 material(무엇을 고정했는가)과 receipt(누가 언제
받아갔는가)로 갈렸다. PinVi가 보는 변화는 하나다 — 같은 source 상태를 다시 요청하면 `snapshot_id`가
**달라진다**. 따라서 "같은 snapshot을 받았는가"는 `snapshot_id`가 아니라 `merkle_root`/`count`로
판정해야 한다. 재사용 receipt는 만료 시각을 물려받지 않고 매번 full TTL로 시작한다.

`high_watermark_cursor`는 **그 material이 처음 고정될 때**의 안전한 lower-bound다. 같은 material을
재사용하는 동안에는 값이 올라가지 않지만, GC나 compaction이 그 material을 거둬 간 뒤 같은 source
상태로 다시 만들면 **더 높은 값**이 나온다(그 시점의 `max(relay_order)`). 여전히 안전한 lower-bound라
동작에는 문제가 없고, PinVi는 위 문단대로 그 뒤 event를 재조회하면 된다 — 다만 "root/count가 같으면
cursor도 같다"로 읽으면 안 된다.

`410 SNAPSHOT_MATERIAL_COMPACTED`는 reconciliation 경로뿐 아니라 **generic snapshot cursor에서도**
난다. 두 receipt가 같은 material을 공유하기 때문이다.

restore/cutover는 stream GET의 raw ETag를 기준으로 restore-fence command를 호출해 Map epoch를
N+1로 올린 뒤 writer를 연다. 이 transaction은 더 낮은 epoch의 모든 non-delivered delivery를
terminal `superseded`로 종결하므로 구 pending/retry/lease/dead가 새 epoch claim이나 dead gate에
섞이지 않는다. exact fence replay는 같은 receipt를 반환하고 delivery version을 바꾸지 않는다.
이때 Map은 active `preparing|running` reconciliation도 terminal `superseded`로 종결하고 fence 응답에
대체한 request UUID와 count를 포함한다. PinVi는 이 UUID가 자기 active request라면 구
snapshot/seal/completion을 중단하고 새 epoch stream ETag로 begin부터 다시 시작한다. exact fence
replay의 claim/delivery/reconciliation count와 request UUID는 최초 응답과 같아야 한다.
restored payload의 epoch를 신뢰하지 않는다. fixed snapshot은
active+tombstone Merkle v1과 pinned service OpenAPI를 함께 검증한다. credential, principal scope,
contract SHA, epoch, snapshot checksum 중 하나라도 맞지 않으면 PinVi consumer는 fail-closed한다.
source PUT/DELETE와 refresh create는 exact `cache-target:command` principal만 사용한다. 기존
`cache-target:consumer` umbrella는 registry와 인증 fallback에서 clean cut 제거한다. 한 canonical
`(consumer_id, sorted external_systems)` binding은 command=`{command}`,
consumer=`{read,claim,ack,nack,snapshot}`, restore=`{restore-fence}`,
recovery=`{recovery,recovery-replay}` 네 역할을 각각 정확히 하나 가져야 한다. complete하고 서로 겹치지
않는 binding 여러 개는 서로 다른 consumer에만 허용한다. 한 `consumer_id`는 정확히 한 canonical system
tuple을 소유하며 여러 system은 한 sorted union binding으로 표현한다. 이 규칙이 external-system 없는
ACK의 cross-binding claim 제거를 막는다. external system의 binding 소유권, token digest,
`principal_id`는 전역 unique이며 public VWorld/API key와 역할 token digest 재사용도 기동을 막는다. 각
17개 operation은 OpenAPI `x-required-service-scope`로 요구 scope를 노출하고 runtime도 같은 inventory를
사용한다. request-bound reconciliation은 scope를 metadata 조회 전에 검사한다. command
writer가 PUT/DELETE 후 source GET으로 CAS를 이어가거나 refresh `Location`을 polling하는 GET에서는
consumer credential로 명시적으로 전환한다. command principal은 consumer·snapshot·restore·recovery를
호출하지 못한다. 이 권한 분리부터 Map service OpenAPI SHA를 다시 pin하고 compatible pair를 contract
generation 7로 올린다. generation 6 조합은 command 표면 활성화에 사용할 수 없다.
성공한 `cache_target.reconciled` payload는 exact
`{request_id, snapshot_id, actual_merkle_root, expected_merkle_root, status, version}`이며,
envelope의 `source_payload_fingerprint`는 expected root와 같다. PinVi는 이 request/snapshot identity를
inbox receipt와 함께 원자적으로 보존한다.

Map producer foundation PR만 merge된 상태는 `T-VN-41C` 완료나 production enable이 아니다.
PinVi paired PR → contract pin → isolated restore clone/backfill → Merkle 일치 → duplicate/gap/epoch
live → soak를 모두 통과한 compatible pair에서만 enable한다.

### 3.2 feature batch 5-state 계약 (T-VN-11, 적용 완료)

`POST /v1/features/batch`는 요청 순서를 보존하는
`found|retired|suppressed|missing|unchanged` discriminated union이다. `found`는 최신 공개
`trip_card`, `unchanged`는 소비자 `known_row_revision`과 같은 공개 feature,
`retired`는 lifecycle tombstone, `suppressed`는 존재하지만 공개 projection에서 제외된
feature, `missing`은 저장소에 없는 identity다. 따라서 비공개와 미존재를 같은 상태로
축약하지 않으며 PinVi는 같은 typed state를 Web·Map·Mobile 표시 resolver에서 사용한다.

**echo 계약 (T-VN-32C 값 전환에서 명문화)**: batch item·found/missing 키의
`feature_id`**와 found item의 `trip_card.feature_id`(item echo와 동일 값)**는
**요청 표기를 그대로 보존**한다(옛 weather batch `POST /v1/features/weather/batch`의 target echo도
같은 규칙이었으나 ADR-105로 경로째 제거됐다) — Map이 응답 read 표면의 `feature_id` 값을
UUID 정본으로 전환(T-VN-32C PR-2)한 뒤에도, batch 계열 echo는 canonicalize하지
않는다. 소비자(PinVi `kor_travel_map.py`의 echo 등식 검증)는 legacy `f_*`로
보내면 legacy를, UUID로 보내면 UUID를 그대로 돌려받는다. 조회 자체는 Map
경계에서 legacy/UUID 양형식을 해석한다(ADR-068 결정 3). **형식 위반 참조**
(공백 패딩/256자 초과)는 경계 해석 대상에서 제외되어 종전과 동일하게 해당
item만 missing/no_data가 된다 — batch의 per-item 상태 기계 격리는 값 전환
후에도 유지된다(리뷰 M1로 422 격상안 철회). 코드 정본은
`kortravelmap.api.identity_projection` 모듈 docstring이다.

### 3.3 body actor 제거 (T-VN-20, ADR-066 D-2) — PinVi 전송 중단 필요

T-VN-20이 모든 admin write의 감사 actor를 인증 principal(admin BFF의
`X-Kor-Travel-Map-Actor`)에서만 파생하도록 완결했다. request body의
`operator`/`actor`/`created_by`/`reviewed_by`는 더 이상 감사 actor 원천이 아니다.

PinVi `origin/main`의 `apps/api/app/clients/kor_travel_map_admin.py`가 아직 body로
보내는 필드는 **수용하되 무시**(accept-and-ignore)한다 — 아래 endpoint는 body에
해당 필드가 있어도 `422`가 아니고, 값은 무시되며 저장 actor는 principal이다:

| KTM endpoint | PinVi가 보내는 body 필드 | 처리 |
|---|---|---|
| `POST/PATCH/DELETE /v1/admin/features*`, `.../change-requests/{id}/approve\|reject` | `operator`(고정 `"pinvi-admin"`) | 수용·무시, actor=principal |
| `PATCH /v1/admin/issues/{id}` | `operator` | 수용·무시, actor=principal |
| `PATCH /v1/admin/dedup-reviews/{id}` | `reviewed_by` | 수용·무시, actor=principal |

**PinVi follow-up (별도 PR)**: 위 3개 client 메서드에서 `operator`/`reviewed_by`
body 전송을 제거한다(감사 actor는 KTM이 BFF principal로 기록하므로 불필요). 제거 전까지
KTM은 deprecated 필드로 수용하며, 두 필드 모두 OpenAPI에 `deprecated: true`로 표기된다.

반면 PinVi가 **호출하지 않는** admin frontend 전용 write(auth-event `actor`, curated
select/unselect `actor`, enrichment review `reviewed_by`, offline upload
`created_by`·validate `operator`)는 body 필드를 **schema에서 제거**했다 — 옛 caller가
보내면 `422`다(admin frontend는 이미 전송 중단, BFF actor header만 사용).

### 3.4 cache-target Map writer-drain (T-VN-41D, ADR-082)

cache-target diagnostic/cutover의 Map Dagster producer quiescence는 공개 HTTP 계약이
아니다. Docker Manager가 frozen Compose로 candidate Map API image의 private typed runner를
실행하고, Map은 own application DB의 durable lease로 schedule/sensor의 기존 상태와 owned
Dagster run의 terminal-cancel 결과를 보관한다. Manager journal에는 opaque lease UUID와
secret-free receipt SHA-256만 남긴다.

이 runner는 `begin|attest|restore`만 허용하며, cache-target command/consumer/restore/recovery
4-role token, 일반 admin/ops schedule·cancel endpoint, 외부 GraphQL을 재사용하지 않는다.
`restore`는 Map Dagster daemon을 재기동하기 전에 원래 running instigation만 복원·attest한다.
정본 상태/입출력/schema/recovery와 isolated rehearsal은
[`architecture/cache-target-writer-drain.md`](architecture/cache-target-writer-drain.md)다. 결정의 원문(종전 ADR-082)은
[`architecture/map-owned-cache-target-writer-drain.md`](architecture/map-owned-cache-target-writer-drain.md)에 2026-12-01 기준
기록으로 있다.

### 3.5 C6c cancel-probe Map fixture (T-VN-41F1J, ADR-084)

Docker Manager는 candidate Map이 ready인 뒤 F1D transaction ID로 fixture ensure/read/finalize
service API만 호출한다. Map은 해당 ID의 running/no-Dagster-run job과 canonical cancellation
연결을 durable하게 소유하고, PinVi는 기존 `ops:cancel`로 보통 cancel request 한 번만 보낸다.
Manager는 exact `409 PIPELINE_CANCELLATION_UNSAFE`와 cancellation ID를 확인한 뒤 finalize한다.
`404`, `502`, `503`, timeout, 다른 409는 모두 실패이고, transaction state가 `consumed`이면
cancel을 다시 보내지 않는다. 세부 상태 전이와 API는
[`architecture/c6c-cancel-probe-fixture.md`](architecture/c6c-cancel-probe-fixture.md)가 정본이다. 결정의 원문(종전
ADR-084)은 [`architecture/map-owned-c6c-cancel-probe-fixtures.md`](architecture/map-owned-c6c-cancel-probe-fixtures.md)에
2026-12-01 기준 기록으로 있다.

### 3.7 `external_system:*` exact-target scope 레지스트리 (T-C7-SCOPE-REGISTRY)

**선언 주체는 카탈로그다.** 제출 가능한 `sync_scope` 집합의 정본은
`provider_sync.provider_dataset_operation_scopes` 행이며 `external_system:*`도 예외가 아니다
(ADR-088). 이름을 코드나 env에서 즉석으로 만들 수 없다 — 선언되지 않은 값은
`infra/feature_update_repo.py`의 `_ACTIVE_DATASET_MEMBERSHIPS_SQL` exact join에서 0행이 되어
preview/create가 `422`로 죽고, 요청·job·sync state 표의 exact FK 4종이 그 행을 구조로 요구한다.
`api/ops_dataset_service.py::_scope_refresh_capability`가 "external_system:*는 scope 행으로
선언돼야 허용된다"를 강제한다.

**근거 — 왜 `target_grids`가 아닌가.** 고정 external system scope는 인수·외부 소비자 실행을
스케줄 운영에서 격리한다. `target_grids`를 쓰면 (a) 실행 대상이 "모든 활성 cache target +
extra points"라 PinVi가 target을 등록하는 순간 그 실행이 전체 대상에 provider I/O를 내고
`membership_fingerprint`가 비결정적이 되며, (b) `provider_sync_state(dataset, target_grids,
operation)` **한 행**을 스케줄 job과 공유해 실행이 운영 cursor를 덮는다. external system scope는
`provider_sync_state(dataset, external_system:<name>, operation)` 전용 행으로 갈라진다.

**운영 조회 표면.**

| 무엇 | 어디 |
|---|---|
| 선언된 scope 목록 | `provider_sync.provider_dataset_operation_scopes` |
| 화면/API 투영 | `/v1/ops/datasets` grid·detail의 `scopes[]` (`sync_scope`, `operation_key`, `provider_dataset_id`) |
| 제출 가능 여부 판정 | `api/ops_dataset_service.py::_scope_refresh_capability` |
| 요청 시 exact join | `infra/feature_update_repo.py::_ACTIVE_DATASET_MEMBERSHIPS_SQL` |
| 실행 cursor | `provider_sync_state(provider_dataset_id, sync_scope, operation_key)` |

**현재 선언된 이름.** `external_system:c7-e2e` 하나이며 migration
`0224_c7_external_system_scope`가 KMA 초단기실황(`python-kma-api` /
`kma_ultra_short_nowcast`)에 선언했다. **2026-10-01부터 이 행은 제출할 수 없다** — 그 dataset의
refresh operation이 `401_retire_map_kma_refresh`로 꺼져(ADR-104) exact join이 0행이다. 행은
이력 FK 때문에 남긴다. 그래서 지금 제출 가능한 `external_system:*` scope는 없다. 새 이름을 쓰려면 **migration으로 행을 선언**해야 하고,
그 migration은 dataset의 enabled refresh operation이 정확히 하나임을 확인한 뒤 넣는다 —
조용히 0행을 넣고 통과하면 소비자가 `422`로 죽고 원인이 감춰진다.

**동시 실행 제약.** 같은 이름을 쓰는 실행끼리는 `provider_sync_state` 한 행과
`membership_fingerprint`를 공유한다. 따라서 그 scope를 쓰는 live 실행은 서로 직렬화해야 한다.
잠금 없이 병렬로 돌리면 실패가 실제 회귀인지 경합인지 구분할 수 없다. 이 직렬화를 맡던 C7 잠금
(`e2e/live/_ops-c7-exact-scope-lock.ts`, T-C7-LIVE-SERIAL)은 2026-10-01 KMA C7 spec과 함께
지워졌다(ADR-104/105) — 지금은 제출 가능한 `external_system:*` scope가 없어 잠글 대상도 없다. 새 이름을
선언하면 그 live 실행의 직렬화를 함께 다시 세운다.

**C7 기준 5(queue sensor → worker run)는 `external_system:*` 없이 돈다.** 2026-10-02부터
`ops-c7-update-request-write`가 `provider_dataset` × **`dataset_wide`** request 하나를
krairport 공항(`python-krairport-api` / `krairport_airports`, operation
`feature_place_krairport_airports_job`)에 낸다. 그 dataset이 선언한 scope가 `dataset_wide`
하나라 membership이 정확히 한 행으로 고정되고(exact), fetcher가 번들 정적 데이터만 읽어 upstream
호출이 0이다. migration은 필요 없었다. 직렬화는 API가 맡는다 — 같은 membership에 다른 활성
request가 있으면 `409 ACTIVE_SCOPE_CONFLICT`라, spec은 만들기 전에 그 dataset의 활성 실행 0을
확인하고 409면 남의 실행을 건드리지 않고 멈춘다. `dataset_wide`는 월간 스케줄 job과 같은
`provider_sync_state` 행을 갱신한다 — 같은 번들을 다시 적재하는 것이라 스케줄 실행 한 번과 같은
효과다. 실제 prod 쓰기(번들 공항 place feature의 idempotent upsert)다 — runbook
`docs/runbooks/c7-prod-live-e2e.md`.

### 3.6 범용 Feature 요청 (T-VN-M04)

외부 consumer가 Map에 없는 Feature를 필요로 하면 직접 생성하지 않고 Map에 요청한다. Map admin만
승인·거절할 수 있으며, 승인으로 생긴 Feature는 `manual_request` origin과 제출·해결 domain command
두 인과 edge를 함께 보존한다. PinVi는 이 계약의 첫 consumer일 뿐 endpoint·role·origin은 PinVi에
종속되지 않는다.

- **제출**: `POST /v1/service/feature-requests`, `ServiceToken`과 `Idempotency-Key`가 필수다.
  body는 client UUID `request_id`, `kind`, `name`, 한국 좌표(`lon` 124..132, `lat` 33..39.5),
  `categories`, 선택 `note`다. 서비스 principal은 `service:feature-request`이고 request는 immutable이다.
- **발견·결정**: Admin BFF는 `GET /v1/admin/feature-requests?status=pending`으로 대기 요청을 보고,
  `POST /v1/admin/feature-requests/{request_id}/approve` 또는 `/reject`를 보낸다. 승인은 8자리 category와
  `P-01`..`P-16` marker만 고르며, 이름·종류·좌표는 제출 payload와 반드시 같다.
- **결과**: 승인 성공은 200과 terminal `approved`, exact identity 충돌도 durable terminal
  `exact_conflict` 200으로 남긴다. 이미 처리된 요청의 다른 전이는 409이다. provider가 나중에 같은
  실체를 발행해도 자동 병합하지 않고 M05의 운영자 판정으로 넘긴다.
- **권한**: 서비스 제출·admin 승인/거절·raw table DML은 각 SECURITY DEFINER routine 및 executor ACL로
  분리한다. runtime은 queue relation을 직접 읽거나 쓰지 못한다.

### 3.7 Admin 수동 Feature provenance identity (T-VN-M02/M05)

`GET /v1/admin/features/{feature_id}/creation-provenance`의 최상위 `data.feature_id`는 path의 raw
입력 echo가 아니다. Map boundary resolver가 `feature.features` 정본에서 해석한 **opaque Feature ID**이며,
legacy alias·UUID 어느 경로 입력도 같은 canonical opaque 값으로 수렴한다. `data.feature_uuid`는 그
Feature의 별도 canonical UUID이고 항상 필수다. reader는 UUID로 immutable claim/origin evidence를 읽고,
응답 조립 전에 reader UUID와 resolver UUID를, claim이 있으면 claim UUID도 다시 대조한다. 하나라도 다르면
응답을 만들지 않고 fail-close한다.

`data.claim.feature_id`는 역사적 immutable claim relation의 UUID 열로서 상위 opaque `data.feature_id`와
같은 이름이지만 다른 축이다. claim UUID는 반드시 `data.feature_uuid`와 같아야 하며, 그 저장 계약을
opaque ID로 바꾸지 않는다.

PinVi M05 attestation은 다음 세 조건을 모두 만족하기 전까지 paired receipt를 승격하거나 live gate를
통과시킬 수 없다.

1. vendored full/admin OpenAPI와 pair provenance를 Map source revision·artifact SHA-256에 exact 재고정한다.
2. provenance의 opaque `feature_id`를 M04 approved request의 resolved reference와 대조한다.
3. provenance `feature_uuid`를 canonical UUID로 파싱해 M05 case의 `manual_feature.feature_uuid`와
   `event.old_feature.feature_uuid` 양쪽과 각각 대조하고, **검증된 provenance UUID**를 receipt에 기록한다.

누락·비정규 UUID·양쪽 UUID 중 하나라도 불일치하면 PinVi는 fail-close한다. 이 규칙은 ADR-083의 batch
echo 예외가 아니라, admin provenance가 해석된 Feature identity/evidence를 반환하는 별도 cross-repo
계약이다.

## 4. 계약 정본 위치

| 계약 | 정본(공급자 repo) | 소비측 view |
|---|---|---|
| kor-travel-map 전 표면 REST | `docs/architecture/rest-api.md` + 기계 정본 `packages/kor-travel-map-api/openapi{,.user,.service}.json` | PinVi `docs/integrations/kor-travel-map-rest-api.md` |
| PinVi canonical ops | 본 repo `docs/reports/system-structure-api-schema-review-2026-07-16.md` D-11/F-17 + 본 문서 §2 principal 계약 | PinVi admin client·provider-sync proxy·contract test와 `docs/integrations/kor-travel-map-rest-api.md` |
| PinVi T-130 공개 해수욕장/축제 뷰 | 본 repo `docs/architecture/public-views-api.md` + `openapi.user.json`(T-222b 구현) | PinVi `docs/api/public.md` / `docs/kor-travel-map-requirements.md` §6 |
| canonical curation item → PinVi curated trip plans | 본 repo ADR-092 + service `openapi.service.json`의 `/v1/service/curation-items/{curation_item_id}/detail-snapshot`; 전용 `pinvi:curation-snapshot:read` ServiceToken만 허용하고 AdminBFF secret/CIDR은 공유하지 않음 | PinVi `docs/kor-travel-map-requirements.md`의 canonical curation item import 절과 vendored service contract |
| kor-travel-transport service export | kor-travel-transport `docs/openapi.json`(CI `export_openapi.py --check`) + ADR-013. Map이 필요하면 transport API를 바꾼다(pin 없음). 휴게소 먹거리 `rest-area-food`(KREX 0615·0502)는 ADR-127 | 본 repo `providers/kor_travel_transport.py`의 엄격 런타임 검증 + 대표 응답 `tests/unit/golden/kor-travel-transport/`(ADR-106) |
| **transport 현재 상태(ADR-114 1단계)** | 본 repo ADR-114 "구현 설계 — 1단계" D6 + `openapi.service.json`의 `/v1/service/transport/*` 10 route(service token). 값은 Valkey(Manager Map Valkey 서비스, env `KOR_TRAVEL_MAP_VALKEY_URL`) — Valkey 장애는 이 표면만 503. 가격 추이는 transport T4 `GET /v1/service/exports/fuel-stations/{station_key}/price-history`(transport ADR-013·`docs/map-service-price-history.md`)를 요청 시 한 페이지씩 전한다 — Map `product_code`/`since`/`until`→transport `product`/`from`/`to`, cursor 불투명 전달(다음 페이지는 같은 `product_code`), cursor 요청의 transport 409는 HTTP 409 `TRANSPORT_PRICE_HISTORY_CURSOR_EXPIRED`(처음부터 다시), 그 밖의 실패는 현재가 + `history.status=unavailable`(이유; unavailable은 이력의 끝이 아니다). 운영에서 켜려면 Manager compose `kor-travel-map-api` 서비스에 transport 주소·토큰·`KOR_TRAVEL_MAP_TRANSPORT_PRICE_HISTORY_ENABLED`를 더하는 PR이 필요하고, 순서는 Map 머지 → PinVi service·admin 재vendor → pair 회전(preflight가 digest 불일치를 거부)이다(ADR-114 D6) | PinVi(전환 예정, ADR-114 이행 순서 4) |
| **weather 현재·예보·세 구간 요약(ADR-114 2단계)** | 본 repo ADR-114 "구현 설계 — 2단계" W7 + `openapi.service.json`의 `/v1/service/weather/*` 5 route(service token — `/nearest`는 부분마다 데이터가 있는 가장 가까운 위치, `POST /locations/batch`는 feature_id·weather location_id 50곳). 값은 같은 Map Valkey. 원천은 kor-travel-weather `GET /v1/service/exports/{locations,current,forecasts,daily-summaries}`(W1·W2·W3·W5, header `X-Admin-Token` — 설정 `KOR_TRAVEL_MAP_KOR_TRAVEL_WEATHER_AUTH_HEADER`, 특보는 범위 밖)를 Map Dagster code-server가 `KOR_TRAVEL_MAP_KOR_TRAVEL_WEATHER_{BASE_URL,SERVICE_TOKEN}`로 읽는다 | PinVi(전환 예정, ADR-114 이행 순서 4 — odroid weather 직접 호출을 대체) |
| kor-travel-concierge feature export | kor-travel-concierge `docs/feature-export-api.md`(로컬 경로는 `F:\dev\kor-travel-concierge`, 프로젝트명은 `kor-travel-concierge`) | 본 repo: `docs/etl/concierge-feature-etl.md` + `providers/kor_travel_concierge.py` docstring |
| PinVi 사용자 제안 연동(합의 5건) | 본 repo `docs/architecture/rest-api.md` (구 ADR-051) | PinVi `docs/integrations/kor-travel-map-rest-api.md` §7 |
| **PinVi M05 수동 Feature provenance attestation** | 본 repo `GET /v1/admin/features/{feature_id}/creation-provenance`의 full/admin OpenAPI + 본 문서 §3.7; top-level opaque `feature_id`/`feature_uuid` 쌍 | PinVi `m05_activation_attestation.py`와 vendored full/admin OpenAPI·pair provenance. 두 UUID의 semantic equality를 actual attestation에서 강제 |
| YouTube 후보 detail 소비(TM-08) | 본 repo `docs/architecture/rest-api.md` (T-217f) | PinVi UX 기획 |
| cache-target Map writer-drain | `docs/architecture/cache-target-writer-drain.md` + Map API image private typed runner (public OpenAPI 미노출) | Docker Manager T-049F frozen Compose receipt parser |
| **C6c cancel-probe fixture** | `docs/architecture/c6c-cancel-probe-fixture.md` + `openapi.service.json`의 `ops:fixture` 3 route + ADR-084 | Docker Manager F1D orchestrator; PinVi는 기존 cancel relay만 소비 |
| **curation collection 표면** | 본 repo `packages/kor-travel-map-api/src/kortravelmap/api/routers/curations.py` + `openapi{,.user}.json`. CSV 정본은 `resources/curations/*.csv` + `manifest.json` | runtime identity lookup 소비자는 없음. PinVi pinned OpenAPI snapshot의 schema field hit는 호출 소비가 아님(2026-07-30) |
| **feature alias-map 이관 (T-VN-32C)** | 본 repo `contracts/feature-alias-map-v1-golden.json`(`feature-alias-map-v1` — Map/PinVi 독립 재계산 golden) + `GET /v1/service/feature-alias-maps{,/checksum}`(`openapi.service.json`). 이관·복구 경계 전용 bulk read(ADR-068 결정 3) — 런타임 alias lookup 표면이 아니다 | PinVi vendored `apps/api/tests/contract/feature-alias-map-v1-golden.json` + 독립 구현 `app/core/feature_alias_contract.py` + 이관 실행기 `pinvi-feature-uuid-cutover` |
| geocoding | kor-travel-geo REST v2 (`POST /v2/{reverse,geocode}`) + public API key header 인증. **ADR-109(accepted, 구현 T-GR-01)**: 네 v2 응답 최상위 `dataset{version_token, data_token}`(geo ADR-069, accepted)을 Map 클라이언트가 선택 파싱(없으면 None)하고 `KorTravelGeoRestClient.dataset_version()`이 `POST /v2/dataset/version`을 읽는다. Map은 geo 스펙을 vendoring·핀하지 않는다(자체 픽스처 — `dataset` 있음/없음 둘 다). 호스트 이전(ADR-110, 2026-10-14~15 실행)은 계약을 바꾸지 않았다 — 핀 금지 그대로 | ADR-046 + geo ADR-064; ADR-109 + geo ADR-069(accepted); ADR-110(호스트) |
| 인프라(PostGIS·RustFS) 구동/포트 | **kor-travel-docker-manager** `docker-compose.yml`+README (ADR-052 amendment) | 각 repo는 사용자 — 포트 값은 ADR-047과 정합 |

> **`collection_key`는 안정 식별자가 아니다 (2026-07-30).** 공개/admin 응답에 실리지만
> 마이그레이션 `0045` → `0065`에서 형식이 **두 번** 바뀌었다(`0065`가 legacy collection 52개를
> `legacy:<theme_uuid>:<source_uuid>:<md5(title)>`로 재작성한다). admin collection 생성의 필수
> 입력·저장 필드이고 목록 검색 대상이며, CSV import도 `ON CONFLICT (collection_key)`로
> upsert한다. 반면 runtime path에서 collection을 식별하는 값은 `collection_id` UUID다.
> 따라서 `collection_key`는 운영·import용 mutable business key로만 쓰고, 외부의 장기 참조나
> path identity에는 **`collection_id`를 사용한다**. CSV 정본의
> `korean-tourism-100:*` 같은 key는 이번 legacy 재작성 대상이 아니지만, 그 사실을 전체
> `collection_key` 안정성 계약으로 확대하지 않는다.

**원칙**: 계약 정본은 공급자 repo가 갖고(ADR-044), 소비자 repo 문서는 머리말에
"정본 링크 + view" 선언을 둔다. 형제 repo 실측은 반드시 `git fetch` 후
**origin/main** 기준(stale 본 체크아웃 함정 — 2026-06-10 검토에서 2건 사고).

kor-travel-map backend의 geo 호출은 public API key를 URL query로 보내지 않고
`X-KTG-API-Key` header로만 보낸다. Map은 geo public endpoint만 호출하며
`X-KTG-Actor`/`X-KTG-Roles`/`X-KTG-Admin-Proxy-Secret`을 보내거나 admin 권한을
위임받지 않는다. Map 설정 `KOR_TRAVEL_MAP_KOR_TRAVEL_GEO_API_KEY`에는 geo public key를
넣으며 Map admin BFF/service/ops token과 공유하지 않는다. Docker Manager는 이 source를
Map UI의 server-only `KOR_TRAVEL_GEO_API_KEY`로만 별칭 결선한다. Next.js `/api/geo`
프록시는 public/VWorld alias나 browser query key를 받지 않고 같은 header로 전송하며,
geo의 credential rejection은 `503 GEO_API_KEY_REJECTED`로 fail-close한다. 이 credential은
frontend Docker build arg/source digest나 `NEXT_PUBLIC_*` runtime에 포함하지 않는다.

**ADR-121(2026-11-10)은 user·admin 스펙을 바꾸고 service 스펙은 그대로다** — `attribute` query·`attribute_codes`·
`attributes`·`/v1/place-attributes`·`/v1/admin/theme-attach-decisions`. 순서: Map 머지 → PinVi user+admin 재vendor
(`_CLIENT_QUERY_PARAMETERS`에 `attribute` 추가 포함) → pair 회전.

**Map admin OpenAPI(`packages/kor-travel-map-api/openapi.json`)가 바뀌면 PinVi의 vendored admin 스냅샷을 재vendor해야
한다** — 단일 핀 `apps/api/tests/unit/_kor_travel_map_snapshot_pin.py`(`UPSTREAM_COMMIT`·`SNAPSHOT_SHA256`) +
`test_kor_travel_map_admin_contract.py` 이중 핀 + `scripts/generate_m05_pair_contract.py` 재실행, Map API 배포 **전**
머지(2026-10-12 t1013b에서 회전 preflight가 digest 불일치로 거부됐다; user/service 스냅샷은 별도 핀).

**전역 잠금과 큐 단일 transaction** — 모든 feature 쓰기는 전역 advisory xact lock
`lock_feature_curation_write`(`src/kortravelmap/infra/feature_repo.py:146-156`)를 지나고, 큐 runner는 dataset 전체를
executor transaction 하나로 묶는다(`dagster/feature_update_runner.py:490-518`) — 현재 사실. 그래서 geo 릴리스 전용
job(ADR-109, 구현됨)이 큐 run과 겹치면 첫 chunk가 잠금 대기로 `GEO_HEAVY_POOL`을 쥔 채 run 상한까지
멎을 수 있다. 릴리스 센서의 Skip 규칙은 ADR-109 결정 5(4)가 정본이다. 반대 방향(전용 job 중 큐 run)은 chunk
사이에 끼어들 뿐 손상이 없다(둘 다 run-scoped 토큰).

## Pinvi 미확정 Feature 승인 조정 (ADR-119 / Pinvi #668)

> 결정의 원문(종전 ADR-119)은 [`architecture/feature-command-reconciliation.md`](architecture/feature-command-reconciliation.md)에
> 2026-12-01 기준 기록으로 있다. 현행 계약은 이 절과 `architecture/rest-api.md` "Feature 명령의 결과 조정" 절이다.

Map #1451은 admin Feature PATCH/DELETE 원장에 한정한 POST /v1/admin/feature-commands/reconcile을 추가한다. 원래 actor/operation/key·입력을 같은 canonical 규칙으로 비교하고 부재를 영구 중단한다. Pinvi는 저장 actor를 현재 인증 actor와 대조하고, aborted를 추측하거나 claim-only/인증 오류/계약 오류에서 dispatch를 비우지 않는다.

Pinvi 소비자 PR은 이 owner 계약이 병합된 뒤 admin OpenAPI를 exact vendor하고, 명시적인 사유·확인/감사·typed 오류와 해제 후 새 attempt 키를 연결한다. 새 attempt 키는 전송 전에 저장하며 재시도마다 새로 만들지 않는다. 과거v1 PATCH는 원래 필드 존재 기록이 없어 자동 확정할 수 없다. Map/Pinvi 둘 다 그 불확정을 표시하고 기존 dispatch를 보존한다.

이 변경은 운영 실행·배포·receipt 승격을 뜻하지 않는다. paired receipt는 pending이며 최종 prod 적용/시험은 Claude Code 담당이다.

## 공용 운영 콘솔 채택 (kor-travel-common ops console, 2026-12-12)

> 정본은 kor-travel-common이다 — 설계 [`docs/architecture/ops-console.md`](https://github.com/digitie/kor-travel-common/blob/main/docs/architecture/ops-console.md)(accepted 2026-12-12, common PR #112),
> 결정 [ADR-022](https://github.com/digitie/kor-travel-common/blob/main/docs/adr/022-ops-live-websocket-protocol-and-fanout.md)(WS 실시간 채널·이벤트 원장·fan-out)·
> [ADR-023](https://github.com/digitie/kor-travel-common/blob/main/docs/adr/023-ops-telemetry-commonization-reopens-adr-020.md)(요청 ID·로그·호출 로그 공통화, common ADR-020 일부 대체).
> 이 절은 Map에 무엇을 뜻하는지만 요약한다 — 세부 계약을 여기 복사하지 않는다. 채택 작업은 `tasks.md` `T-OPS-CONSOLE`.

- **단계**: common P0(공용 프리미티브: Python `kortravelcommon` `ops` extra + `@kor-travel/ui` 계약 타입·`ops-status` 레지스트리·
  `useOpsLive`·`ActionButton`·`JsonModal`)가 먼저다. **Map은 P1 — 진행 중(common P0 먼저)**, PinVi도 P1, geo·transport·weather는
  P2(나중, 다른 에이전트), 호스트 지표는 P3(Manager 외부 선행).
- **Map P1 PR1(2026-12-12, alembic 475)**: 원장(`ops.ops_event`, namespace `KTML` = 1263816012)·458 퇴역·
  `/v1/ops/live` 교체·POI target receipt `meta.live_seq`. 새 설정: **`KT_OPS_LIVE_TICKET_SECRET`**(Manager가
  앱마다 API·admin UI 두 컨테이너에 같은 값으로 주입, 32바이트 이상 — 비면 WS는 꺼지고 화면은 REST polling), **`KT_OPS_LIVE_ALLOWED_ORIGINS`**
  (Manager 공용 env — registry `ops_console` 파생으로 다섯 앱 API에 주입, admin UI origin 공백·쉼표 구분, 비면·밖이면 403). admin UI는 `NEXT_PUBLIC_KOR_TRAVEL_MAP_API`의 origin에
  `wss://`로 붙는다(API 앞 proxy는 upgrade 허용·idle ≥ 60초). PR2 = Dagster 브리지, PR3 = 로그·동작 화면.
- **채택 화면**: 운영 개요·Dagster 카탈로그·job 상세·실행 상세·실패 알림·스케줄·센서·데이터셋 신선도·자원·실시간 지표·API 호출·로그
  (공용 셸 "운영" 묶음, 앱 고유 화면은 `/ops/x/<section>` 확장 칸). Map P1의 우선 범위는 실행 상세·실패 알림·로그다.
- **백엔드 계약**: `{ops}` = `/v1/ops`. 공용 접미사(`capabilities`·`overview`·`dagster/*`·`failures`·`datasets`·`resources`·`calls/*`·`logs`·
  `timeline/{request_id}`·`actions`)와 공용 envelope·서명 keyset cursor(S3)를 쓴다. 쓰기는 `POST {ops}/actions` 하나(멱등 `Idempotency-Key`,
  결과 `accepted·unchanged·blocked·unknown·rejected`, 서버가 `allowed_actions`·확인 단계 판정).
- **WS `{ops}/live`**: 브라우저가 Map **API origin에 직접** 붙는다(BFF 중계 없음). 서버 `Origin` 허용 목록(관리자 화면 origin만) +
  30초 1회용 ticket(`kt1.…`, `Sec-WebSocket-Protocol`로 전달, 서버는 `kt-ops-live.v1`만 되돌림), 연결 lease 15분 뒤 `since`로 재개.
  현행 `/v1/ops/live`(연결별 2초 DB polling·60초 ticket·재개 없음·`Origin` 검사 없음)를 대체한다.
- **이벤트 원장**: 앱 DB마다 `ops_event`(transactional outbox). 도메인 쓰기와 **같은 transaction**에서 `emit_event`, commit 순서 `seq`
  (원장 advisory 잠금 + `CACHE 1` sequence), **두 번 미루는 deferred trigger라 원장 잠금이 transaction의 마지막 잠금**이다(교착 방지).
  보존 24시간, seq 기준 삭제. 앱 runtime 역할은 `emit_event` EXECUTE만 갖는다.
- **Map 고유 — 458·ADR-065 퇴역**: 원장이 들어오면 alembic `458_live_topic_commit_bump`의 topic revision 표식을 원장 이벤트로 대체하고
  458을 퇴역한다. 그 표식을 즉시 읽는 POI target causal receipt(종전 ADR-065,
  [`architecture/poi-target-causal-receipt-conditional-delete.md`](architecture/poi-target-causal-receipt-conditional-delete.md))는 원장 `seq`
  기반으로 다시 설계한다(원장 trigger를 `IMMEDIATE`로 만들지 않는다). `record_dagster_run_failure` sensor는 브리지로 대체한다(같은 사실 두 곳 금지).
- **Dagster 브리지**: API 프로세스 중 leader 하나(pooler를 거치지 않는 전용 세션의 advisory lock + epoch fencing)가 공용 Dagster webserver를
  2~5초 적응형으로 polling해 run·step·schedule·sensor 변화를 원장에 낸다. Map 실패 경보·`ops_run_summary`·실패 서명의 원천이다.
- **지표**: 호스트·컨테이너는 Prometheus(n150; node-exporter는 Manager 외부 선행), DB 활동은 Manager가 만든 `ops_monitor` `SECURITY DEFINER`
  함수(앱 역할에 `pg_read_all_stats`를 주지 않는다).
- **경보**: 다섯 앱 공용 Telegram 운영 bot·그룹 하나(메시지에 앱 이름), 비밀은 Manager가 주입한다.
  Map(PR2, alembic 476): API 컨테이너 env `KOR_TRAVEL_MAP_API_OPS_BRIDGE_ENABLED=true`(브리지 켜기, Map 고유). 경보 비밀은 Manager
  `ops_console` 블록이 다섯 앱에 같은 이름으로 주입하는 공용 env를 읽는다 — `KT_OPS_TELEGRAM_BOT_TOKEN`(비밀)·`KT_OPS_TELEGRAM_CHAT_ID`
  (운영 **그룹** id, 음수 — bot 자신의 id면 403)·`KT_OPS_APP`(경보 첫 줄 `[map]`). 빈 값(`${…:-}`)은 미설정이라 경보 전달 기록은
  `disabled`다. 선택 `KOR_TRAVEL_MAP_API_OPS_LAUNCHABLE_JOBS`(JSON 배열, `job.launch` 허용 job), 주기
  `KOR_TRAVEL_MAP_API_OPS_BRIDGE_{ACTIVE,IDLE,CATALOG}_INTERVAL_SECONDS`(기본 2·5·60). 브리지는 Map Dagster 코드 위치
  (`KOR_TRAVEL_MAP_API_DAGSTER_REPOSITORY_LOCATION_NAME`)의 run만 읽고, leader 세션은 pooler를 거치지 않는 직접 DSN이다.
- **Map 동작**: `POST /v1/ops/actions`(Idempotency-Key = `action_id`)가 Map Dagster 쓰기의 유일한 경로다. 종전
  `/v1/ops/pipeline/schedules/{name}/commands`는 같은 경로 facade다. `ops:read`·`ops:cancel` 서비스 토큰은 동작을 하지 못한다
  (관리자 BFF만, run 취소·강제 종료는 `KOR_TRAVEL_MAP_API_DESTRUCTIVE_ENABLED=true` 배포만).
- **가림·보존**: 가림 규칙 정본은 common `kortravelcommon/ops/redaction.json`(앱은 더할 수만 있다), 저장 전·외부 전송 전·응답 직렬화 전에 적용,
  원장 `data`에는 자유 텍스트를 넣지 않는다. 보존 기본값: 원장 24시간·`ops_log` 14일·요청 로그 7일·호출 로그 30일·`ops_action` 400일.
  현행 `ops.system_log`·`ops.api_call_log`·로그 cursor(서명 없음)는 공용 레코드·S3 cursor로 옮긴다.
- **텔레메트리(PR3, alembic 477)** — 옛 `ops.system_log`·`ops.api_call_log`를 지우고(행은 옮기지 않음 — 가리지 않은 원문) 공용
  레코드로 옮겼다.
  - **요청 ID**: common `RequestIdMiddleware`. 수신 `X-Request-ID`(UUID v4/v7·ULID)는 **믿는 peer만** 쓴다 — admin BFF(proxy secret +
    trusted CIDR + actor), ops token(read/cancel/fixture/logs), 서비스 token(`X-Kor-Travel-Map-Service-Token`의 공용·cache-target·PinVi
    scoped digest). 브라우저 직접 요청은 서버가 발급한다. PinVi는 ops token으로 부르므로 PinVi가 보낸 ID가 Map `meta.request_id`와
    `ops.ops_*` 기록에 그대로 남는다(PinVi의 meta provenance 검사가 계속 맞는다).
  - **기록**: `ops.ops_request_log`(오류·느린 요청 ≥1초·쓰기 전부, 읽기 10%), `ops.ops_log`(WARNING 이상 + 같은 transaction의
    `log.tail` 원장 이벤트; 도메인 감사성 로그는 `record_ops_log`가 도메인 transaction 안에서), `ops.ops_call_log`(Map이 만드는 httpx
    client 전부 — target `kor-travel-geo`·`kor-travel-transport`·`kor-travel-weather`·`kor-travel-concierge`·`dagster`·`wikipedia`·
    `seoul-open-data`, 타임라인 peer는 앱 이름). provider 라이브러리 내부 client는 아직 계측하지 않는다(라이브러리에 client 주입점이
    필요 — 후속).
  - **API**: `GET /v1/ops/logs?source=system|request|audit|run`(`run`은 Dagster 브리지 전 501), `GET /v1/ops/timeline/{request_id}`
    (`?local_only=true`), `GET /v1/ops/calls/{outbound,inbound,{call_id}}`. 타임라인 병합 대상 앱은 고정 목록
    `KOR_TRAVEL_MAP_API_OPS_TIMELINE_PEERS`(JSON — `app`·`targets`·`ops_base_url`·`token_header`·`token`·`extra_headers`)뿐이다(SSRF 금지).
  - **PinVi 연동**: `list_system_logs`는 `/v1/ops/logs?source=system`과 정확 단계·logger 필터 또는
    404·405 때 쓰는 `/v1/ops/system-logs` 모두 `ops:logs`가 필요하다. `ops:read`로 대신하지 않는다.
    `list_ops_api_call_logs`는 `/v1/ops/calls/inbound`와 별칭 `/v1/ops/api-call-logs`에 `ops:read`를 쓴다.
    `system-logs` 별칭의 `source`는 logger 이름
    (`kortravelmap.` 접두 생략)이고 `request_id`는 이제 서버 필터다.

## Common 연결 경로

장소 정보는 Map이 소유한다. Pinvi의 여행 원장과 배포 세대는 각각 Pinvi와 Manager에서 관리한다.

| 경계 | 확인 위치 | 확인할 동작 |
|---|---|---|
| 소비 범위 | [kor-travel-common.lock.json](../kor-travel-common.lock.json) | 패키지 버전과 잠금 파일 경로를 대조한다. |
| API | [packages/kor-travel-map-api/src/kortravelmap/api/app.py](../packages/kor-travel-map-api/src/kortravelmap/api/app.py) | 잘못된 입력의 응답과 공개 필드, 관리자 권한을 확인한다. |
| 관리 화면 | [packages/kor-travel-map-admin/frontend/src/app/layout.tsx](../packages/kor-travel-map-admin/frontend/src/app/layout.tsx) | 세션 변경 후 이전 데이터가 남는지 확인한다. |
| 수집 | [packages/kor-travel-map-dagster/src/kortravelmap/dagster/definitions.py](../packages/kor-travel-map-dagster/src/kortravelmap/dagster/definitions.py) | 예약 상태와 실행 주체가 둘 이상 생기지 않는지 확인한다. |
| 검사 | [.github/workflows/common-adoption.yml](../.github/workflows/common-adoption.yml) | 공용 검사기의 고정 리비전과 이 저장소의 실제 검사 범위를 확인한다. |

## 공용 패키지를 갱신할 때

Common의 `docs/evidence/releases/frontend-artifact-update.md`에 따라 제작 커밋과 카탈로그 커밋을 구분한다. 산출물의 SHA-256과 npm 잠금 파일의 무결성 값을 각각 대조한다.
`tools/update_frontend_artifacts.py`의 기본 실행으로 변경 계획부터 확인한다. 이 저장소의 대상 인자는 `--workspace packages/kor-travel-map-admin/frontend`이다.
관리자 앱의 선언은 루트 npm 잠금 파일에서 해당 작업공간 항목과 대조한다. 루트 자체의 의존성으로 해석하지 않는다.

| 대조 대상 | 확인 위치 |
|---|---|
| 프런트 선언 | [packages/kor-travel-map-admin/frontend/package.json](../packages/kor-travel-map-admin/frontend/package.json) |
| npm 잠금 | [package-lock.json](../package-lock.json) |
| 산출물 기록 | [packages/kor-travel-map-admin/frontend/common-artifacts.json](../packages/kor-travel-map-admin/frontend/common-artifacts.json) |
| Python 잠금과 제약 | [docker/constraints-dagster.txt](../docker/constraints-dagster.txt) |
| 프런트 정책 호출과 `common-ref` | [common-frontend-policy.yml](../.github/workflows/common-frontend-policy.yml) |
| 본문·보조문과 페이지 배경의 대비 | [packages/kor-travel-map-admin/frontend/src/app/globals.css (both)](../packages/kor-travel-map-admin/frontend/src/app/globals.css) |

1. [채택 명세](../kor-travel-common.lock.json)의 종류·경로·범위를 [채택 검사](../.github/workflows/common-adoption.yml)의 `--lock` 순서와 대조한다. 정책 호출 SHA와 해당 `common-ref`를 맞추고 별도 체크아웃에 `tools/consumer_adoption.py`가 있는지 확인한다.
2. Common #286 검사기는 `--palette`에 지정한 색상 두 쌍과 `--ux`의 변경분을 검사한다. Common `docs/standards/ux-guide.md` UX-G9에 따라 실제 화면에서 키보드 이동과 초점 표시도 확인한다.
3. 운영 정보 가림은 [저장소 도구](../.github/workflows/common-repo-tooling.yml)의 redaction-check에서 `docs` 범위를 확인한다. Common #286은 문서 링크 전체와 변경 문서의 새 가림 대상을 따로 검사한다.
4. 워크플로 버전 정책은 소비자 루트에서 Common의 `tools/check_versions.py`에 `. --manifest kor-travel-common.lock.json`을 넘겨 별도로 확인한다. 루트 경로를 생략하면 엄격 검사 범위가 달라진다.
5. [OpenAPI 검사](../.github/workflows/openapi.yml)와 [경보 규칙 검사](../.github/workflows/prometheus-rules.yml)의 [규칙 설정](../deploy/prometheus/lint.toml)은 별도로 확인한다. 채택 명세만으로 API 응답이나 경보 규칙을 검증할 수 없다.

### 관리자 설정과 접근성

[설정 화면](../packages/kor-travel-map-admin/frontend/src/app/admin/settings/settings-client.tsx) · [연결 점검](../packages/kor-travel-map-admin/frontend/src/app/admin/api-test/api-test-client.tsx)

Common #286과 #288은 UI 1.7.3·Python 1.9.2 통합 발행본에 함께 포함된다. 설정 구역은 Common `packages/ui/README.md`의 ‘관리자 설정 구역’을 따른다. `SettingsWorkspace`에는 권한과 표시 조건을 확인한 구역만 전달한다.

| 앱 내 경로 | 구역과 접근 조건 |
|---|---|
| [/admin/settings](../packages/kor-travel-map-admin/frontend/src/app/admin/settings/page.tsx) | `credentials`에 공개 키를 표시한다. 관리자만 비밀번호 변경과 공개 키 발급·폐기를 할 수 있고 `audit`에서 로그인 기록을 본다. |
| [/admin/settings/credentials](../packages/kor-travel-map-admin/frontend/src/app/admin/settings/credentials/page.tsx) | `credentials`만 표시하며 로그인 기록을 조회하지 않는다. |
| [/admin/settings/audit](../packages/kor-travel-map-admin/frontend/src/app/admin/settings/audit/page.tsx) | 관리자의 `audit`만 열고 공개 키를 조회하지 않는다. 비관리자에게는 구역 밖에 권한 안내를 표시한다. |
| [/admin/api-test](../packages/kor-travel-map-admin/frontend/src/app/admin/api-test/page.tsx) | 사용자 식별과 관리자 역할 확인 후 `checks`에서 지도 DB를 수동 점검한다. |

공개 키 목록과 로그인 기록의 오류는 해당 조회만 다시 실행한다. 점검 화면의 권한 대기·거부 문구는 재시도 버튼이 아니다. `MapOpsSession`의 `clearOnFocus`와 설정 세션 검사로 복귀 직전 발급한 키의 늦은 응답이 원문 표시나 재조회를 일으키지 않는지 확인한다.

[화면 오류 패널](../packages/kor-travel-map-admin/frontend/src/components/app-error-panel.tsx)은 복구 방법을 결정한 뒤 표시용 상세 정보만 가린다. 화면 복구와 설정 조회 재시도는 별개다.

[서버 점검 시험](../packages/kor-travel-map-api/tests/test_admin_roles.py)에서 허용된 작업과 거부 응답을 대조한다. DB 점검은 관리자만 허용한다. 운영자 요청은 403, 관리자가 대소문자를 바꾼 점검 ID를 보내면 404여야 한다. [파일 관리](../packages/kor-travel-map-admin/frontend/src/app/admin/files/page.tsx)의 접근 권한은 점검 권한과 별도로 확인한다.

[화면 회귀 시험](../packages/kor-travel-map-admin/frontend/src/app/admin/settings/settings-session.test.tsx) · [지도 표식 건너뛰기와 확대 안내](../packages/kor-travel-map-admin/frontend/src/components/vworld-map-view.tsx) · [구역 회귀 시험](../packages/kor-travel-map-admin/frontend/src/app/admin/settings/settings-client.test.tsx)

같은 화면에서 표시할 구역이 둘 이상이면 이동 버튼으로 초점을 옮긴다. 주소와 입력값은 유지한다. 구역이 사라지면 남은 허용 영역으로 초점을 복구하며 설정 밖의 초점은 가져오지 않는다.

좁은 화면에서는 공개 키 행마다 열 이름과 폐기 대상을 확인한다. 폐기 확인을 취소하면 해당 버튼으로 초점이 돌아와야 한다.

Common `docs/standards/admin-console.md` AC-12·17에 따라 역할 응답이 잘못되면 쓰기를 잠그고 안내한다. 조회 재시도는 저장·삭제·점검을 재실행하지 않는다. 실행 권한은 서버에서 다시 확인한다.
