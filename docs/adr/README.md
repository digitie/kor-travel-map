# ADR — Architecture Decision Records

`kor-travel-map`의 누적 ADR. 파일당 1개(`NNN-<slug>.md`)로 둔다. **다음 후보 = ADR-134.** (130~132는 병행 PR이 예약 중 — TourAPI 부가 서비스·위키백과·표준데이터 공개 파일.)

- [ADR-133 — 다중 원천 Feature의 base field는 대표 원천만 쓰고, 다른 원천의 관측은 원천별로 보존해 대표가 바뀌면 다시 투영한다](133-representative-source-owns-base-fields.md) — proposed, 2026-11-29 (alembic 462; ADR-125 규칙에 철회·dataset 비활성 추가·base 쓰기 권한; ADR-126 원천↔원천 완성; 재투영 drain 항목별 실패 격리; 배포는 Manager one-shot + full writer drain; 보조 방문 안내 공개는 #1587 뒤 후속). 2026-11-30 적대 리뷰 2인 반영.
- [ADR-132 — 전국 표준데이터는 포털 공개 파일로 받는다: 도시공원·농어촌체험휴양마을 place, 관광지 지정 속성](132-standard-data-public-files-parks-villages.md) — proposed, 2026-11-29 (소유자 지시; ADR-133·ADR-131 위; provider `python-datagokr-api` PR#26; alembic 464; 2026-11-30 리뷰·소유자 결정 — 어린이·소·묘지공원 제외, 공원 부재 은퇴, 은퇴 가드(기관별·부재 10%), 자연키 행 독립, 시험 행·대표자명 차단; 체육시설 15096288은 공개 파일 없음; 분류 `01080600` 추가).
- [ADR-129 — 해양수산부 해수욕장 원천은 이미 붙어 있다: 버리던 안내를 typed 방문 안내로 싣고, 표시 이름만 바로잡는다](129-mof-beach-visitor-info.md) — proposed, 2026-11-29 (migration 없음; `visitor_info.beach`·`source=mof_beach`; 공개 해수욕장 view 채움; 새 provider·kill switch 없음).

- [ADR-131 — 위키백과 소개는 원천 방문 안내를 덮지 않는 "보조 안내"로, 장소↔문서 매칭은 fail-closed 규칙으로 싣는다](131-wikipedia-visitor-info-supplement.md) — proposed, 2026-11-29·개정 2026-11-30 (내부 테스트 단계·정식 공개 전 재검토; alembic 463(임시); 식별자·정확 일치만 공개, QID 충돌 강도, 관리자 차단 목록, 매 run 신선도; `visitor_info_supplements` `source` 판별 union — ADR-133 결정 3과 같은 목록; CC BY-SA 4.0 `TextContentLicense`).
- [ADR-130 — TourAPI 부가 서비스 3종(관광사진·고캠핑·두루누비)을 원천으로 붙인다](130-tourapi-extra-services.md) — proposed, 2026-11-29 (서비스별 PR; 공용 하루 장부·kill switch; 관광사진은 Feature 밖 파생 표 `place_gallery_images`와 공개 읽기 투영(읽기 kill switch·급감 가드); 고캠핑 place dataset(이미지 fail-closed); 두루누비 코스 route(ADR-128 코스 모델); migration 번호는 머지 순서로 정한다).

- [ADR-128 — 등산로는 원천 구간이 아니라 구간을 이은 "등산 코스"를 Feature로 싣는다](128-hiking-courses-from-trail-segments.md) — proposed, 2026-11-27 (migration 없음; 구간 은퇴; 공개 `route` 요약; KNPS geometry 결함 가드).

- [ADR-127 — 휴게소 먹거리는 transport가 모은 한국도로공사 데이터를 Valkey 상태로 내고, 휴게소 연결·주유소 짝은 Map 규칙이 정한다](127-rest-area-food-from-transport.md) — accepted, 2026-11-27 (소유자 승인; LLM 없음; 휴게소 215/215 연결, 주유소 짝 자동 204/242(일대일); migration 없음). ADR-125·126은 동시 PR(#1563·#1564)이 쓴다.

- [ADR-126 — place 방문 안내는 typed `PlaceVisitorInfo` 하나로 모으고, TourAPI 상세는 오퍼레이션별 예산으로 점진 백필한다](126-place-visitor-info.md) — proposed, 2026-11-27 (ADR-018 확장; migration 없음; 국가유산 이미지는 `imageNuri` 미확인으로 fail-closed). 2026-11-29 개정: 잘림 표시 `truncated_fields`·신선도 `freshness`·override가 `visitor_info`를 덮거나 굳히지 않음(migration 460). 개정 2026-11-29: 국가유산 이미지는 소유자 결정으로 내부 테스트 단계 한정 `unverified_images`에 담음(설정 `KOR_TRAVEL_MAP_ALLOW_UNVERIFIED_HERITAGE_IMAGES`로 끔). 개정 2026-11-30: TourAPI 반려동물 op(`KorPetTourService2`) 제거 — 공개 `pet_policy`·`PetPolicy` 삭제(소유자 결정).

- [ADR-125 — Feature 대표 원천은 "가장 먼저 붙은 primary 연결"이고, 쓰기와 같은 transaction에서 유지되는 표에서 읽는다](125-persisted-feature-primary-source.md) — proposed, 2026-11-27 (소유자 승인 설계 변경; alembic 459, 정합성 검사 F10; performance.md §9.3.3 검토 기록 대체).

- [ADR-124 — 프론트 workspace는 정확한 Node 26.13.1(최신 LTS)과 npm 12.0.1로 고정한다](124-exact-node-26-pin.md) — accepted, 2026-11-17 (소유자 결정; Common T-416; guard 호출 갱신은 Common T-029 뒤 T-417).

- [ADR-123 — 관리자 UI와 지도 공용 구현 채택](123-common-admin-ui.md) — accepted, 2026-11-11(산출물 후보 통합 검증 중).

- [ADR-122 — weather 예보는 `since` 증분을 지금 Valkey 세대에 병합하고, 하루 한 번 전량으로 다시 맞춘다](122-weather-forecast-incremental-ingest.md) — proposed, 2026-11-10 (ADR-114 W3 "전량" 대체; migration 없음; weather since 응답에 tombstone 없음 → 주기 전량).

- [ADR-121 — MCST 테마 목록은 독립 Feature가 아니라 장소 속성이다](121-mcst-theme-lists-as-place-attributes.md) — **accepted**, 2026-11-10 (#1468 A; 소유자 결정 D1=b·D2 반려 업종 미적재·D3 촬영지 큐레이션; 설계 `docs/architecture/place-theme-attributes.md`).

- [ADR-120 — transport 기준정보(휴게소·철도역·항구·공항)는 검색되는 Map place로 둔다](120-transport-reference-places-in-search.md) — proposed, 2026-11-09 (#1459; alembic 438, 검색 cursor v4; ADR-114 결정 7 ② 휴게소·공항 퇴역 취소).

- [ADR-119 — 미확정 Feature 명령 조정과 필드 존재를 보존하는 지문](119-feature-command-reconciliation.md) — proposed, 2026-11-05 (Pinvi #668, Map #1451).
- [ADR-118 — DB 기준을 PostgreSQL 18 + PostGIS 3.6으로, CI는 공용 instance digest 한 lane](118-postgres-18-ci-target.md) — proposed, 2026-10-28 (T-PG18-CI; ADR-007 DB major·ADR-103 CI lane 대체).
- [ADR-117 — SH 스냅샷·스칼라 정책 경로(411~433)를 퇴역하고, P는 배타 전용 bulk gate로 남긴다](117-retire-sh-snapshot-scalar-policy-path.md) — proposed, 2026-10-27 (소유자 승인; prod 읽기 전용 측정에서 경합 효익 0; ADR-115 부분 대체; 구현 alembic 435, #1424의 433 포함; 머지 때 accepted).
- [ADR-116 — payload·좌표·geo 토큰이 그대로인 비-MOIS 행은 역지오코딩하지 않고 저장값을 재사용한다](116-reuse-stored-geo-for-unchanged-rows.md) — **accepted**, 2026-10-24 (#1356·#1357; MCST 첫 적재 재사용 45,930행).
- [ADR-115 — 데이터셋·지역 쓰기 범위와 Feature 병합 충돌 분리](115-scoped-concurrent-feature-writes.md) — **accepted(부분 구현)**, 2026-10-23 제안·2026-10-27 개정 (alembic 411~434, 운영 head 432; **ADR-117이 SH 스냅샷·스칼라 정책·scope 경로를 부분 대체**(435), §11이 현행 잠금 순서 정본).
- [ADR-114 — weather·transport의 현재·예보 상태는 Map이 메모리 DB(Valkey)에 들고, PinVi는 Map REST로 읽는다](114-weather-transport-state-in-memory-db.md) — proposed, 2026-10-23 (소유자 방향 결정, ADR-105 부분 대체; 1단계 transport 키 설계·구현 PR 2026-10-23; 2단계 weather 설계·구현 PR 2026-10-24; 2026-11-24 개정 — 상류 미준비·stale·거부 run 결과 통일, 수집 실패 감사 §4 #9).
- [ADR-113 — 스트리밍 snapshot 적재는 먼저 다 받아 두고, 쓰기 transaction은 그 뒤에 짧게 연다](113-snapshot-load-spool-then-write.md) — proposed, 2026-10-22 (`T-LOAD-LOCK-WAIT` 2안, PR 미머지; 배포 뒤 8개 asset 쓰기 시간 실측으로 accepted).
- [ADR-112 — reconcile sensor는 DB root가 생긴 run만 지나가고, 멈춤은 경과 시간으로 알리고, 정한 실패만 닫는다](112-reconcile-sensor-retry-alert-close.md) — **accepted**, 2026-10-21 (`T-RECONCILE-RETRY` 구현; 2026-10-27 경쟁 절 개정 — 430 READ COMMITTED 완결·434 장부 L).
- [ADR-111 — Feature advisory fence는 Feature마다가 아니라 전역 gate 하나다](111-feature-write-gate-lock.md) — **accepted**, 2026-10-13 (PR #1319; 공용 PG lock table 고갈 53200 근본 수정, alembic 406; 2026-10-27 §2 순서 앞에 P·L 개정).

- [ADR-110 — geo·transport 피호출자가 odroid로 옮겨도 Map은 n150에 남아 REST만 쓴다 — 값의 자리는 Manager, 장애는 timeout(connect 분리)이다](110-geo-transport-hosts-move-to-odroid.md) — proposed, 2026-10-13 (T-MAP-01 #1316 머지·T-MAP-02 구현됨(#1325), 배포 대기; ADR-109 amend; 호스트 플립은 Manager ADR-58·geo ADR-070·transport ADR-014 — 셋 다 proposed로 머지, 실제 이전은 2026-10-14~15 ADR-58 "잠정 시행"; 2026-10-15 사실 갱신 절).
- [ADR-109 — geo 주소 데이터셋 릴리스 감지·재지오코딩](109-geo-release-regeocode.md) — accepted, 2026-10-16 (T-GR-01~08 구현).
- [ADR-108 — MOIS 인허가 재개형 chunk commit 적재](108-mois-resumable-chunked-load.md) — proposed, 2026-10-12.
- [ADR-107 — Dagster 공통 런타임·관리자 UI 채택](107-common-dagster-runtime.md) — accepted, 2026-10-05.

- ADR은 **프로그램 핵심 구조**(의존 계층·데이터/식별 모델·패키지/서비스 구조·REST 계약·
  운영 모델) 결정만 둔다. provider/ETL·도메인 taxonomy·알고리즘·process·운영 결정은 해당 topic
  문서로 이관했다 — 아래 표의 "→ 이관" 항목(원 맥락은 이관 문서 + git history 보존).
- 순수 개발 규칙(금지·프로세스)은 ADR이 아니라 [`SKILL.md` §4](../../SKILL.md)에 둔다 —
  아래 표의 "→ 개발 규칙" 항목.
- 결정이 뒤집힐 때도 핵심 구조 ADR의 이전 기록은 지우지 않고 `superseded by ADR-XXX`로 표시한다.
- 각 ADR은 PR과 함께 커밋되어 코드/문서/결정이 동기된다.

## 목록

| ADR | 제목 | 위치 |
|-----|------|------|
| ADR-001 | v1은 `v1` 브랜치 보존, main은 orphan v2로 재시작 | [001-v1-branch-preserve-main-orphan-v2.md](001-v1-branch-preserve-main-orphan-v2.md) |
| ADR-002 | 의존 계층 강제 + async-only API | [002-dependency-layer-enforcement-async-only.md](002-dependency-layer-enforcement-async-only.md) |
| ADR-003 | ~~(삭제됨)~~ | 삭제 — ADR-045로 폐기된 소비자 함수-호출 연동 모델 |
| ADR-004 | ORM은 매핑만, 쿼리는 raw SQL `text()` | [004-orm-mapping-only-raw-sql-text.md](004-orm-mapping-only-raw-sql-text.md) |
| ADR-005 | 디버그 REST API는 인증 없음, 내부망 전용 (인증 결정은 ADR-066으로 superseded) | [005-debug-rest-api-no-auth-internal-only.md](005-debug-rest-api-no-auth-internal-only.md) |
| ADR-006 | provider adapter/wrapper 신규 생성 금지 | → 개발 규칙 ([SKILL.md §4](../../SKILL.md)) |
| ADR-007 | 의존 스택 — Postgres + PostGIS + SQLAlchemy 2 async + GeoAlchemy2 + GeoPandas (DB major는 ADR-118이 대체 제안) | [007-dependency-stack-postgres-postgis-sqlalchemy.md](007-dependency-stack-postgres-postgis-sqlalchemy.md) |
| ADR-008 | PostGIS extension은 `x_extension` schema에 격리 | [008-postgis-extension-x-extension-schema.md](008-postgis-extension-x-extension-schema.md) |
| ADR-009 | `feature_id` 결정적 생성 (`make_feature_id`) (ADR-068로 superseded) | [009-deterministic-feature-id.md](009-deterministic-feature-id.md) |
| ADR-010 | weather forecast_style + timeline_bucket 두 축 분리 | → 이관 [etl/weather-feature-normalization.md](../etl/weather-feature-normalization.md) |
| ADR-011 | 작업 큐는 `import_jobs` 영속화 + advisory lock + SKIP LOCKED | [011-import-jobs-advisory-lock-skip-locked.md](011-import-jobs-advisory-lock-skip-locked.md) |
| ADR-012 | 공간 쿼리 ST_Transform 1회·인덱스 컬럼 | → 개발 규칙 ([SKILL.md §4](../../SKILL.md)) |
| ADR-013 | bulk insert는 psycopg.copy_* 우선, 안전 마진 30k 파라미터 | → 이관 [architecture/performance.md](../architecture/performance.md) |
| ADR-014 | 테스트 4단계 + Coverage 목표 | → 이관 [test-strategy.md](../test-strategy.md) |
| ADR-015 | 객체 저장소는 S3 호환만 가정, RustFS 1차, MinIO/Ceph/R2 swap | [015-object-store-s3-compatible-rustfs-first.md](015-object-store-s3-compatible-rustfs-first.md) |
| ADR-016 | Record linkage 가중치 0.45/0.35/0.20 + 임계값 0.85/0.65 | → 이관 [architecture/data-model.md](../architecture/data-model.md) |
| ADR-017 | kind별 보관 정책 (place/route/area 무기한, event +20y, notice +1y 등) | → 이관 [architecture/data-model.md](../architecture/data-model.md) |
| ADR-018 | `Feature.detail` 자유 dict 금지 (`DETAIL_MODELS` 분기 강제) | [018-feature-detail-no-free-dict-detail-models.md](018-feature-detail-no-free-dict-detail-models.md) |
| ADR-019 | KST aware datetime만 허용 | → 개발 규칙 ([SKILL.md §4](../../SKILL.md)) |
| ADR-020 | 디버그/admin UI는 별도 Python 패키지 (`kor-travel-map-admin`) | [020-debug-admin-ui-separate-python-package.md](020-debug-admin-ui-separate-python-package.md) |
| ADR-021 | main 직접 push 금지(PR 필수) | → 개발 규칙 ([SKILL.md §4](../../SKILL.md)) |
| ADR-022 | `krtour` implicit namespace + Python import path `kortravelmap` | [022-krtour-namespace-import-path-kortravelmap.md](022-krtour-namespace-import-path-kortravelmap.md) |
| ADR-023 | kraddr-base category 모듈을 kortravelmap.category로 이전 | → 이관 [architecture/architecture.md](../architecture/architecture.md) |
| ADR-024 | canonical provider name python-mois-api로 정정 | → 이관 [architecture/architecture.md](../architecture/architecture.md) |
| ADR-025 | 디버그 UI frontend는 MapLibre GL + VWorld 채택 (현행: `maplibre-vworld-react` 모델 내부 포팅, `maplibre-vworld-js` dependency 제거) | → 이관 [architecture/debug-ui-package.md](../architecture/debug-ui-package.md) |
| ADR-026 | 본 레포 debug/admin UI를 MapLibre/VWorld로 통일 + category→maki 단일 매핑 | → 이관 [architecture/debug-ui-package.md](../architecture/debug-ui-package.md) |
| ADR-027 | forest 카테고리 확장 (대피소 PlaceCategory, hazard_zone area, 일반화된 notice_type) | → 이관 [architecture/category.md](../architecture/category.md) |
| ADR-028 | python-knps-api provider 라이브러리 등록 (+ keyless/file-only amendment + SHP/CSV 파싱 책임=knps-api) | → 이관 [etl/knps-feature-etl.md](../etl/knps-feature-etl.md) |
| ADR-029 | 공통 maki marker/category 매핑 npm 패키지 추출 (@kor-travel-map/map-marker-react) | → 이관 [architecture/debug-ui-package.md](../architecture/debug-ui-package.md) |
| ADR-030 | in-memory 캐시 금지(immutable 예외) | → 개발 규칙 ([SKILL.md §4](../../SKILL.md)) |
| ADR-031 | 디버그 패키지 OpenAPI export 정책 (첫 라우터부터 활성화) | → 이관 [architecture/rest-api.md](../architecture/rest-api.md) |
| ADR-032 | Coverage 단계적 상향 일정 (Sprint 1→5) | → 이관 [test-strategy.md](../test-strategy.md) |
| ADR-033 | feature_consistency_reports 단계적 도입 (F1~F3 → F4~F8 + Dagster 게이트) | → 이관 [architecture/data-model.md](../architecture/data-model.md) |
| ADR-034 | provider 9단계 구현 순서 — MOIS 마지막 군 | → 이관 [architecture/architecture.md](../architecture/architecture.md) |
| ADR-035 | 디버그/관리 REST API를 프로덕션에서도 admin/유지보수 UI로 운영 (코드 외부 인증, /admin·/ops·/debug prefix 분리) | → 이관 [deploy.md](../deploy.md) |
| ADR-036 | maplibre-vworld-js 라이브러리 분리 결정은 T-MAP-VWORLD-04로 superseded; 현행은 `maplibre-vworld-react` 모델 내부 포팅 | → 이관 [architecture/debug-ui-package.md](../architecture/debug-ui-package.md) |
| ADR-037 | 디버그/관리 UI frontend state 관리 — TanStack Query + Zustand | [037-admin-ui-frontend-state-tanstack-query-zustand.md](037-admin-ui-frontend-state-tanstack-query-zustand.md) |
| ADR-038 | GitHub Actions CI/CD 재활성화 — 머지 게이트 다시 켬 | → 이관 [agent-guide.md](../agent-guide.md) |
| ADR-039 | CLI 중복 실행 mutex | → 개발 규칙 ([SKILL.md §4](../../SKILL.md)) |
| ADR-040 | Backup/Restore + 핫스왑 UI | → 이관 [backup-restore.md](../backup-restore.md) |
| ADR-041 | python-kraddr-base 코드 흡수 + 폐기 (PlaceCoordinate 제외) | → 이관 [architecture/architecture.md](../architecture/architecture.md) |
| ADR-042 | 전국관광지정보/전국문화축제 표준데이터를 place/event 1차 source로 채택 (datagokr 경유) — **축제 부분 대체 2026-11-10**: 축제는 TourAPI가 유일한 원천([etl/event-feature-etl.md](../etl/event-feature-etl.md) §0, migration 449) | → 이관 [etl/standard-data-feature-etl.md](../etl/standard-data-feature-etl.md) |
| ADR-043 | @kor-travel-map/map-marker-react npm 게시 보류 — 모노레포 내부 share로만 | → 이관 [architecture/debug-ui-package.md](../architecture/debug-ui-package.md) |
| ADR-044 | 관련 라이브러리 로컬(F:\\dev\\) 우선 조회 + 데이터 정합성 책임은 각 라이브러리 | → 이관 [agent-guide.md](../agent-guide.md) |
| ADR-045 | kor-travel-map은 Docker 독립 프로그램으로 운영하고 외부 경계는 OpenAPI (2026-07-27 admin form 계약 개정) | [045-docker-standalone-program-tripmate-openapi.md](045-docker-standalone-program-tripmate-openapi.md) |
| ADR-046 | 정본 방향 전환은 호환 shim 없이 하고 주소는 kor-travel-geo REST v2로 통일 | [046-no-compat-shim-geo-rest-v2.md](046-no-compat-shim-geo-rest-v2.md) |
| ADR-047 | kor-travel-map 로컬 포트를 API 12701, admin UI 12705, Dagster 12702로 고정 (+.env 키 매핑/stop-fixed-ports) | → 이관 [deploy.md](../deploy.md) |
| ADR-048 | REST API versioning을 admin/ops까지 확장하고 envelope·pagination·parameter·response 정합성 표준을 고정한다 (T-214/T-215 위에 보강) | [048-rest-api-versioning-envelope-pagination.md](048-rest-api-versioning-envelope-pagination.md) |
| ADR-049 | kor-travel-concierge-youtube export를 provider로 pull·정규화 | → 이관 [etl/concierge-feature-etl.md](../etl/concierge-feature-etl.md) |
| ADR-050 | concierge provider export 철회 라이프사이클을 inactive 전환으로 처리 | → 이관 [etl/concierge-feature-etl.md](../etl/concierge-feature-etl.md) |
| ADR-051 | 외부 사용자 feature 제안 반영은 기존 admin feature change API 재사용 | → 이관 [architecture/rest-api.md](../architecture/rest-api.md) |
| ADR-052 | ~~(삭제됨)~~ | 삭제 — RustFS 인프라 소유를 외부 오케스트레이터로 위임(형제 인프라 R&R) |
| ADR-053 | kor-travel-concierge provider identity clean cut | → 이관 [etl/concierge-feature-etl.md](../etl/concierge-feature-etl.md) |
| ADR-054 | 배포명은 `kor-travel-map`, Python import root는 `kortravelmap`로 clean cut한다 | [054-package-identity-rename.md](054-package-identity-rename.md) |
| ADR-055 | REST API Python backend와 admin frontend를 별도 패키지로 분리한다 | [055-split-api-backend-admin-frontend-packages.md](055-split-api-backend-admin-frontend-packages.md) |
| ADR-056 | N150/Odroid 병행 multi-platform Docker build (streaming replication 제외) | → 이관 [deploy.md](../deploy.md) |
| ADR-057 | kor-travel-concierge feature_id를 안정 candidate.id에 고정 (bjd/category 식별자 분리) | → 이관 [etl/feature-id-determinism.md](../etl/feature-id-determinism.md) |
| ADR-058 | geocoder-의존 provider feature_id 결정성을 geocoder 필수화(F-01, re-key 없음)로 보장 | → 이관 [etl/feature-id-determinism.md](../etl/feature-id-determinism.md) |
| ADR-059 | 벤더링된 agent/skill 설정의 언어·context-discovery 예외 정책 | → 이관 [agent-guide.md](../agent-guide.md) |
| ADR-060 | Admin 로그인, frontend proxy, public API key | [060-admin-login-frontend-proxy-public-api-keys.md](060-admin-login-frontend-proxy-public-api-keys.md) |
| ADR-061 | concierge YouTube 그룹핑을 curated 테마 source로(detail_selector rule; auto-publish는 ADR-092로 superseded) | [061-concierge-themes-as-curated-source.md](061-concierge-themes-as-curated-source.md) |
| ADR-062 | 공개 Weather API와 3년 이력 보존 (ADR-104/105로 superseded — Map에서 날씨 기능 제거) | [062-public-weather-api-three-year-history.md](062-public-weather-api-three-year-history.md) |
| ADR-063 | Feature 관측과 큐레이션 collection 분리 | [063-feature-observations-curation-collections.md](063-feature-observations-curation-collections.md) |
| ADR-064 | admin ops 표면을 파이프라인/데이터셋 2페이지로 통합 재작성 | [064-admin-ops-consolidation-two-pages.md](064-admin-ops-consolidation-two-pages.md) |
| ADR-065 | POI target mutation causal receipt와 ETag 조건부 삭제 | [065-poi-target-causal-receipt-conditional-delete.md](065-poi-target-causal-receipt-conditional-delete.md) |
| ADR-066 | Route policy fail-closed와 principal actor | [066-route-policy-fail-closed.md](066-route-policy-fail-closed.md) |
| ADR-067 | 직교 상태 모델과 단일 공개 projection | [067-orthogonal-publication-state.md](067-orthogonal-publication-state.md) |
| ADR-068 | Feature UUID 정본 identity와 legacy alias | [068-feature-uuid-identity.md](068-feature-uuid-identity.md) |
| ADR-069 | DB 소유 provider dataset과 immutable lineage 정본 | [069-provider-datasets-canonical.md](069-provider-datasets-canonical.md) |
| ADR-070 | Feature core와 typed subtype 분해 | [070-feature-subtype-decomposition.md](070-feature-subtype-decomposition.md) |
| ADR-071 | Field-level override 단일화 | [071-field-level-override.md](071-field-level-override.md) |
| ADR-072 | Weather bitemporal 사실과 current summary (weather 부분은 ADR-104/105로 superseded) | [072-weather-bitemporal.md](072-weather-bitemporal.md) |
| ADR-073 | Typed public/service/operator REST 계약 | [073-public-rest-contract.md](073-public-rest-contract.md) |
| ADR-074 | Domain-owned replay, revision, outbox 쓰기 안전성 | [074-write-safety.md](074-write-safety.md) |
| ADR-075 | 보존 우선 cutover와 DDL 규율 | [075-cutover-and-ddl-discipline.md](075-cutover-and-ddl-discipline.md) |
| ADR-076 | C6c compatible-pair manifest v4와 Map 4-image C7 provenance 결박 | [076-c6c-manifest-v4-map-runtime-provenance.md](076-c6c-manifest-v4-map-runtime-provenance.md) |
| ADR-077 | pipeline root 멤버십을 stamp하고 read-time 재귀 lineage 제거 | [077-pipeline-lineage-identity-materialization.md](077-pipeline-lineage-identity-materialization.md) |
| ADR-078 | 가격 current와 history를 full series identity로 조회 | [078-price-series-identity.md](078-price-series-identity.md) |
| ADR-079 | OpenAPI digest를 compatible-pair manifest에 핀하지 않음(v4 유지) | [079-openapi-digest-not-pinned-in-compatible-pair.md](079-openapi-digest-not-pinned-in-compatible-pair.md) |
| ADR-080 | integrity finding 관측을 불변 generation과 observation set으로 정규화 | [080-integrity-observation-generations.md](080-integrity-observation-generations.md) |
| ADR-081 | cache target generation과 pull outbox 전파 | [081-cache-target-generation-outbox-protocol.md](081-cache-target-generation-outbox-protocol.md) |
| ADR-082 | cache-target writer-drain은 Map durable control plane이 소유 | [082-map-owned-cache-target-writer-drain.md](082-map-owned-cache-target-writer-drain.md) |
| ADR-083 | 비파생 UUIDv7 정본 generator와 응답 feature_id 값 전환 | [083-nonderived-uuid-generator-and-value-cutover.md](083-nonderived-uuid-generator-and-value-cutover.md) |
| ADR-084 | Map-owned C6c cancel-probe fixture | [084-map-owned-c6c-cancel-probe-fixtures.md](084-map-owned-c6c-cancel-probe-fixtures.md) |
| ADR-085 | 후보 API image의 설치 application schema head artifact | [085-installed-application-schema-head-artifact.md](085-installed-application-schema-head-artifact.md) |
| ADR-086 | kind별 typed subtype 분해와 배타 arc | [086-typed-feature-subtypes.md](086-typed-feature-subtypes.md) |
| ADR-087 | notice 계보 승자를 계보당 1회로 판정 | [087-notice-lineage-winner-once-per-lineage.md](087-notice-lineage-winner-once-per-lineage.md) |
| ADR-088 | DB 소유 dataset operation과 immutable observation head | [088-provider-dataset-operation-and-observation-model.md](088-provider-dataset-operation-and-observation-model.md) |
| ADR-089 | current summary는 불변 fact를 참조하고 rebuild receipt와 분리한다 | [089-current-summary-fact-reference-and-rebuild-receipt.md](089-current-summary-fact-reference-and-rebuild-receipt.md) |
| ADR-090 | Feature 직교 상태의 final cutover와 DB 전이 감사 (LOGIN role 분리는 ADR-100으로 superseded; procedure/audit 강제는 유지) | [090-feature-state-final-cutover-and-audit.md](090-feature-state-final-cutover-and-audit.md) |
| ADR-091 | Field override의 base/effective lineage 완결 | [091-field-override-base-effective-lineage.md](091-field-override-base-effective-lineage.md) |
| ADR-092 | 큐레이션 membership과 자동 후보를 분리해 단일 쓰기 정본으로 만든다 | [092-curation-canonical-membership-and-candidates.md](092-curation-canonical-membership-and-candidates.md) |
| ADR-093 | 수동 Feature 생성 origin과 identity를 별도 정본으로 둔다 | [093-manual-feature-origin-and-identity.md](093-manual-feature-origin-and-identity.md) |
| ADR-094 | C7 신뢰 경계를 pinned runtime generation v5 + rebuild journal v7로 옮긴다 (ADR-102로 superseded) | [094-c7-pinned-runtime-generation-attestation.md](094-c7-pinned-runtime-generation-attestation.md) |
| ADR-095 | notice 발효 전 철회를 empty 효력 범위로 표현한다 | [095-notice-empty-validity-range.md](095-notice-empty-validity-range.md) |
| ADR-096 | catalog identity는 자연키다 — migration은 Identity 대리키를 고정하지 않는다 | [096-catalog-identity-is-the-natural-key.md](096-catalog-identity-is-the-natural-key.md) |
| ADR-097 | 수동/Provider 중복 판정과 소비자 참조 재결합을 append-only paired protocol로 둔다 | [097-manual-provider-dedup-paired-reconciliation.md](097-manual-provider-dedup-paired-reconciliation.md) |
| ADR-098 | provider Feature identity는 `(dataset, kind, 자연키)`다 — source entity가 아니다 | [098-provider-feature-identity-axis.md](098-provider-feature-identity-axis.md) |
| ADR-099 | causal seal은 행별 digest를 접는다 — 전 행 payload를 한 배열에 모으지 않는다 | [099-curation-seal-member-digest-fold.md](099-curation-seal-member-digest-fold.md) |
| ADR-100 | DB LOGIN role를 3개(migrator/api_runtime/dagster_runtime)에서 1개(`ktm_feature_service`)로 통합한다 | [100-single-login-role-collapse.md](100-single-login-role-collapse.md) |
| ADR-101 | `300`~`313`을 단일 baseline revision `400`으로 접고, 배포 봉인을 걷어낸다 (전제·재접기 절차는 ADR-102로 superseded) | [101-single-baseline-revision-400.md](101-single-baseline-revision-400.md) |
| ADR-102 | 배포는 마이그레이션 전진이다: DB를 보존하고, 배포 봉인과 attestation 체인을 걷어낸다 | [102-migrate-forward-deploys-and-seal-removal.md](102-migrate-forward-deploys-and-seal-removal.md) |
| ADR-103 | n150 prod에서 Map DB는 공용 PostgreSQL instance 안의 전용 DATABASE다 (ADR-045 개정) | [103-map-databases-on-the-shared-instance.md](103-map-databases-on-the-shared-instance.md) |
| ADR-104 | Map은 KMA(기상청)를 적재하지 않는다 — KMA는 kor-travel-weather가 소유한다 | [104-map-does-not-load-kma.md](104-map-does-not-load-kma.md) |
| ADR-105 | Map에서 날씨 feature와 날씨 notice 기능을 지운다 — 정의는 남긴다 | [105-map-drops-weather-functionality.md](105-map-drops-weather-functionality.md) |
| ADR-106 | 주유소·유가·휴게소·고속도로 돌발·공항은 kor-travel-transport export에서 받는다 | [106-transport-data-comes-from-kor-travel-transport.md](106-transport-data-comes-from-kor-travel-transport.md) |
| ADR-107 | Dagster 복구·제한 전송과 관리자 UI의 Common 채택 | [107-common-dagster-runtime.md](107-common-dagster-runtime.md) |
| ADR-108 | MOIS 인허가 적재는 원천 내용을 재개 키로 하는 chunk commit 적재다 | [108-mois-resumable-chunked-load.md](108-mois-resumable-chunked-load.md) |
| ADR-109 | geo 주소 데이터셋 릴리스는 데이터 토큰(`dd1-`)으로 감지하고, 적재 경로를 재사용해 다시 지오코딩한다 (accepted, 2026-10-16 구현) | [109-geo-release-regeocode.md](109-geo-release-regeocode.md) |
| ADR-110 | geo·transport 피호출자가 odroid로 옮겨도 Map은 n150에 남아 REST만 쓴다 — 값의 자리는 Manager, 장애는 timeout(connect 분리)이다 (proposed, T-MAP-02 구현됨(#1325)·배포 대기; ADR-109 amend; 2026-10-15 사실 갱신 — 이전 실행됨) | [110-geo-transport-hosts-move-to-odroid.md](110-geo-transport-hosts-move-to-odroid.md) |
| ADR-111 | Feature advisory fence는 Feature마다가 아니라 전역 gate `feature-write-all` 하나다 — 대량 writer 배타 1회·단건 writer 공유 (accepted; 2026-10-27 순서 앞에 P·L) | [111-feature-write-gate-lock.md](111-feature-write-gate-lock.md) |
| ADR-112 | reconcile sensor는 DB root가 생긴 run만 지나가고, 멈춤은 경과 시간으로 알리고, 정한 실패만 닫는다 (accepted, 구현; 2026-10-27 경쟁 절 개정) | [112-reconcile-sensor-retry-alert-close.md](112-reconcile-sensor-retry-alert-close.md) |
| ADR-113 | 스트리밍 snapshot 적재는 먼저 다 받아 두고(spool), 쓰기 transaction은 그 뒤에 짧게 연다 (proposed) | [113-snapshot-load-spool-then-write.md](113-snapshot-load-spool-then-write.md) |

| ADR-115 | 데이터셋·지역 쓰기 범위와 Feature 병합 충돌 분리 (accepted, 부분 구현; SH·정책 경로는 ADR-117이 대체) | [115-scoped-concurrent-feature-writes.md](115-scoped-concurrent-feature-writes.md) |
| ADR-116 | 바뀌지 않은 비-MOIS 행은 저장 geo를 재사용한다 (accepted) | [116-reuse-stored-geo-for-unchanged-rows.md](116-reuse-stored-geo-for-unchanged-rows.md) |
| ADR-117 | SH 스냅샷·스칼라 정책 경로(411~433) 퇴역, P는 배타 전용 (proposed; alembic 435) | [117-retire-sh-snapshot-scalar-policy-path.md](117-retire-sh-snapshot-scalar-policy-path.md) |
| ADR-118 | DB 기준 PostgreSQL 18 + PostGIS 3.6, CI는 공용 instance digest 한 lane (proposed; ADR-007 DB major·ADR-103 CI lane 대체) | [118-postgres-18-ci-target.md](118-postgres-18-ci-target.md) |
| ADR-122 | weather 예보 `since` 증분을 지금 Valkey 세대에 병합, 하루 한 번 전량 (proposed; ADR-114 W3 전량 대체) | [122-weather-forecast-incremental-ingest.md](122-weather-forecast-incremental-ingest.md) |
| ADR-125 | Feature 대표 원천 = 가장 먼저 붙은 primary 연결, trigger가 유지하는 `feature_primary_sources`에서 읽는다 (proposed; alembic 459) | [125-persisted-feature-primary-source.md](125-persisted-feature-primary-source.md) |
| ADR-131 | 위키백과 소개 = 원천 방문 안내를 덮지 않는 보조 안내(`visitor_info_supplements` `source` 판별 union, CC BY-SA 4.0), 식별자·정확 일치만 (proposed; alembic 463 임시; 내부 테스트 단계) | [131-wikipedia-visitor-info-supplement.md](131-wikipedia-visitor-info-supplement.md) |

## 새 ADR 작성 규약

> 새 ADR을 추가할 때는 위 포맷을 따른다:
>
> - 번호: ADR-NNN (연번)
> - 상태: proposed | accepted | superseded by ADR-XXX
> - 날짜: YYYY-MM-DD
> - 결정자: <agent | human> 또는 둘 모두
> - 본문: 컨텍스트 / 결정 / 근거 / 결과(긍정) / 결과(부정) / 후속
>
> 기존 ADR을 뒤집을 때는 새 ADR을 추가하고, 옛 ADR의 상태를 `superseded by
> ADR-XXX`로 표시한다 — 기존 본문은 지우지 않는다.
