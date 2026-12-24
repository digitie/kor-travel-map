# ADR — Architecture Decision Records

`kor-travel-map`의 아키텍처 결정 기록. 파일당 1개(`NNN-<slug>.md`)로 둔다. **다음 후보 = ADR-140.**

## 규약 — ADR에 쓰는 것과 쓰지 않는 것

ADR의 목적은 미래의 나나 동료가 코드를 봤을 때 **왜 이런 구조인지 — 맥락과 트레이드오프 —** 를 이해하게 하는 것이다.
그래서 ADR에는 **시스템 전반에 영향을 주고 되돌리기 어려운 아키텍처 결정**만 쓴다. 세부 구현은 쓰지 않는다. **ADR 목록은 짧아야 한다.**

| | ADR에 쓴다 (아키텍처) | ADR에 쓰지 않는다 (구현 세부) |
|---|---|---|
| 기준 | 나중에 바꾸려면 대규모 리팩토링이나 마이그레이션이 필요한 결정 | 코드 리뷰·리팩토링 수준에서 언제든 고칠 수 있는 결정 |
| 예 | DB 선정, 통신 프로토콜, 인증 방식, 상태 관리 구조와 데이터 흐름, 핵심 프레임워크·라이브러리 도입, 서비스 간 소유 경계와 계약 방식, 식별자·데이터 모델의 축 | 함수·클래스의 내부 알고리즘과 이름, 표의 개별 컬럼 타입·인덱스 튜닝, API의 세부 JSON 필드명·파라미터 이름, UI 컴포넌트 배치, 예외 처리 분기, 임계값·예산 숫자, 롤아웃 단계·측정 기록, 리뷰 반영 이력 |

**먼저 축 규칙을 본다.** 이미 다른 ADR이 그은 경로·경계·모델 위에 dataset·원천·화면·필드·job 하나를 더하는 결정은 ADR이 아니다 —
설계 문서에 쓴다. 축을 처음 긋거나 바꾸는 결정만 ADR이다.

**그다음 세 질문 — 하나라도 "예"면 ADR을 쓴다. 셋 다 "아니오"면 쓰지 않는다.**

1. **비용** — 이 결정을 뒤집는 비용이 큰가? 운영 데이터 재적재나 공개 값 변화가 따르거나, 공개 식별자·계약이 바뀌어 소비자가 함께 바뀌거나,
   둘 이상의 저장소를 순서 맞춰 바꿔야 하면 "예"다. PR·migration 개수는 기준이 아니다.
2. **영향 범위** — 모든 적재기·writer·라우터가 지켜야 하는 구조 불변식(의존 방향, migration 방식, 잠금 순서, 서비스 호출 경계, 쓰기 권한)이거나,
   다른 서비스가 따르지 않으면 틀리게 동작하는 계약 변경이면 "예"다. 한 기능·한 원천·한 화면 안의 규칙, 무시해도 되는 선택 필드·새 endpoint는 "아니오"다.
3. **논쟁과 대안** — 이 결정이 새로 그은 구조·기술·소유 경계의 대안(A vs B)이 있었고, 단점을 감수하고 골랐는가? 한 모듈 안의 방법 비교는 "아니오"다.

**애매하면 ADR로 쓰지 않는다.**

**세부는 제자리에 쓴다.**

| 내용 | 자리 |
|---|---|
| 기능의 전체 흐름·세부 스펙·구현 기록·열린 질문 | 설계 문서 — `docs/architecture/`(기능·구조·모델), `docs/etl/`(원천·적재) |
| 엔드포인트·필드·파라미터 | API 명세(OpenAPI)와 [`docs/architecture/rest-api.md`](../architecture/rest-api.md) |
| 운영 절차 | `docs/runbooks/` |
| 개발 규칙(작업 절차·도구·표기 규약·버전 핀) | [`SKILL.md` §4](../../SKILL.md) |
| 작은 변경의 이유 | PR 본문, 커밋 메시지, 코드 주석 |

- **큰 기능은 설계 문서를 먼저 쓴다.** 전체 흐름과 세부 스펙은 설계 문서에 담고, 그중 핵심 분기점 1~2개만 ADR로 뗀다.
  ADR은 설계 문서를 링크하고, 세부가 바뀌면 설계 문서만 고친다.
- ADR 본문은 **맥락 / 결정 / 검토한 대안과 트레이드오프 / 결과** 네 가지뿐이다. 보통 한 쪽이면 된다.
  구현 기록, 열린 질문, 개정 이력, 세부 번호 색인 같은 절을 ADR에 만들지 않는다(설계 문서에 둔다).
- **리뷰에서 나온 세부 수정을 ADR에 쌓지 않는다.** 결정 자체가 부분적으로 바뀌면 ADR의 결정 문장을 고쳐 쓴다. 결정이 뒤집히면 새 ADR을 쓰고
  옛 ADR은 지우지 않고 `superseded by ADR-XXX`로 표시한다.
- **번호는 다시 쓰지 않는다.** ADR 목록에서 빠진 번호(아래 번호 색인)도 그 번호 그대로 남는다. 다음 번호 = (ADR 목록 ∪ 번호 색인)의 최대 + 1.
- **번호 인용.** 코드와 문서는 결정을 `ADR-NNN`, `ADR-NNN 결정 N`, `ADR-NNN §N`으로 인용한다. 2026-12-01 범위 재정리에서 세부를 설계 문서로
  옮기면서 **번호와 절 제목은 바꾸지 않았다**. ADR 본문에 그 번호가 없으면 그 ADR의 "설계 문서" 줄이 가리키는 문서의 같은 번호를 뜻하고,
  ADR 목록에 그 ADR이 없으면 아래 번호 색인이 가리키는 문서를 뜻한다.
- **옮긴 결정의 효력.**
  - ADR의 설계 문서(그 ADR에서 옮긴 원문)에 있는 **번호 붙은 결정(`결정 N`·`§N`의 결정 항목)은 그 ADR과 같은 효력·상태를 가진다.**
    설계 문서의 스펙·구현 기록 부분만 일반 설계 문서처럼, 바꾸는 PR에서 함께 고치고 PR 본문에 적는다.
  - 번호 색인으로 옮긴 결정의 효력도 그대로다. 구속력은 옮긴 문서의 머리 안내가 가리키는 **현행 정본**에 있다(안내가 현행 정본을 따로
    가리키지 않으면 옮긴 문서 자체가 정본이다). 결정을 바꾸려면 그 현행 정본을 PR로 고치고, 원래 상태가 accepted였던 결정은 소유자 승인을 받는다.
    현행 정본을 따로 가리키는 "옮긴 날 기준 기록"은 고치지 않는다 — 기록과 현행 정본이 다르면 현행 정본이 이긴다.
  - 옮긴 결정이 나중에 accepted가 되면 번호 색인의 "원래 상태·날짜" 칸에 `→ accepted(YYYY-MM-DD)`를 덧붙인다(옮긴 날 기준 기록은 고치지 않는다).
  - 이런 결정과 충돌하는 작업은 멈추고 소유자에게 묻는다.
- **이 규약이 앞선다.** 앞선 ADR·지침 문서에 "결정마다 ADR", "새 provider·필드·인덱스·schema 변경은 ADR 동반" 같은 문장이 남아 있어도 이 규약을 따른다.
- 이 재정리 전의 색인(긴 설명이 붙은 최근 ADR 목록 포함)은 git 이력에 있다: `git show e80639d59:docs/adr/README.md`.

### 새 ADR 틀

```markdown
# ADR-NNN — <결정을 한 문장으로>

- 상태: proposed | accepted | superseded by ADR-XXX
- 날짜: YYYY-MM-DD
- 결정자: <누구>
- 관계: <대체·의존하는 ADR 번호>
- 설계 문서: <세부가 있는 문서 링크 — 없으면 줄을 뺀다>

## 맥락
## 결정
## 검토한 대안과 트레이드오프
## 결과
```

파일은 `docs/adr/NNN-<slug>.md` 하나에 ADR 하나다. 추가하면 아래 "ADR 목록" 표에 행을 더하고 머리의 "다음 후보" 번호를 올린다.

## ADR 목록

중요한 설계 결정만 있다. 세부 스펙은 각 ADR의 "설계 문서"에 있다.

| ADR | 제목 | 상태 | 설계 문서 |
|---|---|---|---|
| [ADR-001](001-v1-branch-preserve-main-orphan-v2.md) | v1은 `v1` 브랜치 보존, main은 orphan v2로 재시작 | accepted | — |
| [ADR-002](002-dependency-layer-enforcement-async-only.md) | 의존 계층 강제 + async-only API | accepted | — |
| [ADR-004](004-orm-mapping-only-raw-sql-text.md) | ORM은 매핑만, 쿼리는 raw SQL `text()` | accepted | — |
| [ADR-005](005-debug-rest-api-no-auth-internal-only.md) | 디버그 REST API는 인증 없음, 내부망 전용 | superseded by ADR-066 | [adr-005-debug-rest-api-no-auth-internal-only.md](../archive/adr-005-debug-rest-api-no-auth-internal-only.md) |
| [ADR-007](007-dependency-stack-postgres-postgis-sqlalchemy.md) | 의존 스택 — Postgres + PostGIS + SQLAlchemy 2 async + GeoAlchemy2 (GeoPandas는 2026-12-22 개정으로 제외) | accepted | — |
| [ADR-008](008-postgis-extension-x-extension-schema.md) | PostGIS extension은 `x_extension` schema에 격리 | accepted | — |
| [ADR-009](009-deterministic-feature-id.md) | `feature_id` 결정적 생성 (`make_feature_id`) | superseded by ADR-068 | — |
| [ADR-011](011-import-jobs-advisory-lock-skip-locked.md) | 작업 큐는 `import_jobs` 영속화 + advisory lock + SKIP LOCKED | accepted | [import-jobs-queue.md](../architecture/import-jobs-queue.md) |
| [ADR-015](015-object-store-s3-compatible-rustfs-first.md) | 객체 저장소는 S3 호환만 가정, RustFS 1차, MinIO/Ceph/R2 swap | accepted | — |
| [ADR-018](018-feature-detail-no-free-dict-detail-models.md) | `Feature.detail` 자유 dict 금지 (`DETAIL_MODELS` 분기 강제) | accepted | — |
| [ADR-020](020-debug-admin-ui-separate-python-package.md) | 디버그/admin UI는 별도 Python 패키지 (`kor-travel-map-admin`) | accepted (부분 대체 ADR-055·066) | [api-server-separate-python-package.md](../architecture/api-server-separate-python-package.md) |
| [ADR-037](037-admin-ui-frontend-state-tanstack-query-zustand.md) | 디버그/관리 UI frontend state 관리 — TanStack Query + Zustand | accepted | — |
| [ADR-045](045-docker-standalone-program-tripmate-openapi.md) | kor-travel-map은 Docker 독립 프로그램으로 운영하고 외부 경계는 OpenAPI | accepted | [standalone-program-openapi-boundary.md](../architecture/standalone-program-openapi-boundary.md) |
| [ADR-046](046-no-compat-shim-geo-rest-v2.md) | 정본 방향 전환은 호환 shim 없이 하고 주소는 kor-travel-geo REST v2로 통일 | accepted | [no-compat-shim-geo-address-canonical.md](../architecture/no-compat-shim-geo-address-canonical.md) |
| [ADR-048](048-rest-api-versioning-envelope-pagination.md) | REST API versioning을 admin/ops까지 확장하고 envelope·pagination·parameter·response 정합성 표준을 고정한다 | accepted | [rest-api-versioning-envelope-standard.md](../architecture/rest-api-versioning-envelope-standard.md) |
| [ADR-054](054-package-identity-rename.md) | 배포명은 `kor-travel-map`, Python import root는 `kortravelmap`로 clean cut한다 | accepted | [package-identity-clean-cut.md](../architecture/package-identity-clean-cut.md) |
| [ADR-055](055-split-api-backend-admin-frontend-packages.md) | REST API Python backend와 admin frontend를 별도 패키지로 분리한다 | accepted | [api-backend-admin-frontend-split.md](../architecture/api-backend-admin-frontend-split.md) |
| [ADR-060](060-admin-login-frontend-proxy-public-api-keys.md) | Admin 로그인, frontend proxy, public API key | accepted | [admin-login-proxy-public-api-keys.md](../architecture/admin-login-proxy-public-api-keys.md) |
| [ADR-063](063-feature-observations-curation-collections.md) | Feature 관측과 큐레이션 collection을 분리한다 | accepted | [feature-observations-curation-collections.md](../architecture/feature-observations-curation-collections.md) |
| [ADR-066](066-route-policy-fail-closed.md) | Route policy fail-closed와 principal actor | accepted | — |
| [ADR-067](067-orthogonal-publication-state.md) | 직교 상태 모델과 단일 공개 projection | accepted | — |
| [ADR-068](068-feature-uuid-identity.md) | Feature UUID 정본 identity와 legacy alias | accepted | — |
| [ADR-069](069-provider-datasets-canonical.md) | DB 소유 provider dataset과 immutable lineage 정본 | accepted | — |
| [ADR-070](070-feature-subtype-decomposition.md) | Feature core와 typed subtype 분해 | accepted (부분 대체 ADR-086) | — |
| [ADR-071](071-field-level-override.md) | Field-level override 단일화 | accepted | — |
| [ADR-072](072-weather-bitemporal.md) | Weather bitemporal 사실과 current summary | superseded by ADR-104/105 | [adr-072-weather-bitemporal.md](../archive/adr-072-weather-bitemporal.md) |
| [ADR-073](073-public-rest-contract.md) | Typed public/service/operator REST 계약 | accepted | — |
| [ADR-074](074-write-safety.md) | Domain-owned replay, revision, outbox 쓰기 안전성 | accepted | [write-safety.md](../architecture/write-safety.md) |
| [ADR-075](075-cutover-and-ddl-discipline.md) | 보존 우선 cutover와 DDL 규율 | accepted | [cutover-and-ddl-discipline.md](../architecture/cutover-and-ddl-discipline.md) |
| [ADR-081](081-cache-target-generation-outbox-protocol.md) | cache target generation과 pull outbox 전파 | accepted | [cache-target-generation-outbox-protocol.md](../architecture/cache-target-generation-outbox-protocol.md) |
| [ADR-083](083-nonderived-uuid-generator-and-value-cutover.md) | 비파생 UUIDv7 정본 generator와 응답 feature_id 값 전환 | accepted | [nonderived-uuid-generator-and-value-cutover.md](../architecture/nonderived-uuid-generator-and-value-cutover.md) |
| [ADR-086](086-typed-feature-subtypes.md) | kind별 typed subtype 분해와 배타 arc | accepted | [typed-feature-subtypes.md](../architecture/typed-feature-subtypes.md) |
| [ADR-088](088-provider-dataset-operation-and-observation-model.md) | DB 소유 dataset operation과 immutable observation head | accepted | [provider-dataset-operation-and-observation-model.md](../architecture/provider-dataset-operation-and-observation-model.md) |
| [ADR-090](090-feature-state-final-cutover-and-audit.md) | Feature 직교 상태의 final cutover와 DB 전이 감사 | accepted (부분 대체 ADR-100) | [feature-state-final-cutover-and-audit.md](../architecture/feature-state-final-cutover-and-audit.md) |
| [ADR-092](092-curation-canonical-membership-and-candidates.md) | 큐레이션 membership과 자동 후보를 분리해 단일 쓰기 정본으로 만든다 | accepted | [curation-membership-and-candidates.md](../architecture/curation-membership-and-candidates.md) |
| [ADR-093](093-manual-feature-origin-and-identity.md) | 수동 Feature의 origin과 exact identity claim을 분리한다 | accepted | [manual-feature-origin-and-identity.md](../architecture/manual-feature-origin-and-identity.md) |
| [ADR-097](097-manual-provider-dedup-paired-reconciliation.md) | 수동/Provider 중복 판정과 소비자 참조 재결합을 append-only paired protocol로 둔다 | accepted | [manual-provider-dedup-reconciliation.md](../architecture/manual-provider-dedup-reconciliation.md) |
| [ADR-098](098-provider-feature-identity-axis.md) | provider Feature identity는 `(dataset, kind, 자연키)`다 — source entity가 아니다 | accepted | [provider-feature-identity.md](../architecture/provider-feature-identity.md) |
| [ADR-100](100-single-login-role-collapse.md) | DB LOGIN role를 3개에서 1개로 통합한다 | accepted | [db-single-login-role.md](../architecture/db-single-login-role.md) |
| [ADR-102](102-migrate-forward-deploys-and-seal-removal.md) | 배포는 마이그레이션 전진이다: DB를 보존하고, 배포 봉인과 attestation 체인을 걷어낸다 | accepted | [migrate-forward-deploys.md](../architecture/migrate-forward-deploys.md) |
| [ADR-103](103-map-databases-on-the-shared-instance.md) | n150 prod에서 Map DB는 공용 PostgreSQL instance 안의 전용 DATABASE다 (ADR-045 개정) | accepted | [map-db-on-shared-postgres-instance.md](../architecture/map-db-on-shared-postgres-instance.md) |
| [ADR-104](104-map-does-not-load-kma.md) | Map은 KMA(기상청)를 적재하지 않는다 — KMA는 kor-travel-weather가 소유한다 | accepted | — |
| [ADR-105](105-map-drops-weather-functionality.md) | Map에서 날씨 feature와 날씨 notice 기능을 지운다 — 정의는 남긴다 | accepted | — |
| [ADR-106](106-transport-data-comes-from-kor-travel-transport.md) | 주유소·유가·휴게소·고속도로 돌발·공항은 kor-travel-transport export에서 받는다 | accepted (적재는 ADR-138로 종료) | — |
| [ADR-107](107-common-dagster-runtime.md) | Dagster 복구·제한 전송과 관리자 UI의 Common 채택 | accepted | [common-dagster-runtime-adoption.md](../architecture/common-dagster-runtime-adoption.md) |
| [ADR-109](109-geo-release-regeocode.md) | geo 주소 데이터셋 릴리스는 데이터 토큰으로 감지하고, 적재 경로를 재사용해 다시 지오코딩한다 | accepted | [geo-dataset-release-regeocoding.md](../etl/geo-dataset-release-regeocoding.md) |
| [ADR-111](111-feature-write-gate-lock.md) | Feature advisory fence는 Feature마다가 아니라 전역 gate 하나다 | accepted | [feature-write-gate-lock.md](../architecture/feature-write-gate-lock.md) |
| [ADR-114](114-weather-transport-state-in-memory-db.md) | weather·transport의 현재·예보 상태는 Map이 메모리 DB(Valkey)에 들고, PinVi는 Map REST로 읽는다 | superseded (ADR-137·138) | — |
| [ADR-115](115-scoped-concurrent-feature-writes.md) | 데이터셋·지역 쓰기 범위와 Feature 병합 충돌을 분리한다 | accepted (부분 대체 ADR-117) | [scoped-concurrent-feature-writes.md](../architecture/scoped-concurrent-feature-writes.md) |
| [ADR-117](117-retire-sh-snapshot-scalar-policy-path.md) | SH 스냅샷·스칼라 정책 경로(411~433)를 퇴역하고, P는 배타 전용 bulk gate로 남긴다 | accepted | [sh-snapshot-path-retirement.md](../architecture/sh-snapshot-path-retirement.md) |
| [ADR-118](118-postgres-18-ci-target.md) | DB 기준을 PostgreSQL 18 + PostGIS 3.6으로 올린다 (ADR-007·ADR-103 부분 대체) | accepted | [postgres-18-baseline.md](../architecture/postgres-18-baseline.md) |
| [ADR-121](121-mcst-theme-lists-as-place-attributes.md) | MCST 테마 목록은 독립 Feature가 아니라 장소 속성이다 | accepted | [mcst-theme-lists-as-place-attributes.md](../architecture/mcst-theme-lists-as-place-attributes.md) |
| [ADR-123](123-common-admin-ui.md) | 관리자 UI와 지도 공용 구현 채택 | accepted | [common-admin-ui-adoption.md](../architecture/common-admin-ui-adoption.md) |
| [ADR-125](125-persisted-feature-primary-source.md) | Feature 대표 원천은 "가장 먼저 붙은 primary 연결"이고, 쓰기와 같은 transaction에서 유지되는 표에서 읽는다 | proposed | [feature-primary-source.md](../architecture/feature-primary-source.md) |
| [ADR-126](126-place-visitor-info.md) | place 방문 안내는 typed `PlaceVisitorInfo` 하나로 모은다 | proposed | [place-visitor-info.md](../architecture/place-visitor-info.md) |
| [ADR-133](133-representative-source-owns-base-fields.md) | 다중 원천 Feature의 base field는 대표 원천만 쓰고, 다른 원천의 관측은 원천별로 보존해 대표가 바뀌면 다시 투영한다 | proposed | [representative-source-base-fields.md](../architecture/representative-source-base-fields.md) |
| [ADR-134](134-feature-match-selectors.md) | 지도 조회 필터는 서버가 한 술어로 평가하는 선택자(match/exclude, OR)로 표현하고, 분류 코드는 하위 분류 전체를 뜻한다 | proposed | [feature-match-selectors.md](../architecture/feature-match-selectors.md) |
| [ADR-135](135-consumers-read-transport-weather-detail-from-source.md) | transport·weather가 원천인 상세 정보는 PinVi가 원천 서비스에서 직접 읽는다 — Map은 장소와 조인 키를 낸다 (ADR-114 부분 대체) | accepted | — |
| [ADR-136](136-rest-area-identity-and-fuel-link.md) | 휴게소 정체는 transport와 같은 `name::route::direction`이고, 휴게소 유가는 한국도로공사 표준 코드로 잇는다 | accepted | [rest-area-fuel-link.md](../etl/rest-area-fuel-link.md) |
| [ADR-137](137-map-retires-weather-relay.md) | Map Weather 중계·상태 적재 종료 | accepted | — |
| [ADR-138](138-map-retires-transport.md) | Map 교통 중계·적재 종료와 장소 보존 | accepted | — |
| [ADR-139](139-map-retires-forest-data.md) | 숲·산 자료의 수집과 저장 종료 | accepted | — |
| [ADR-140](140-admin-accounts.md) | 관리자 계정 여럿과 두 가지 권한 | accepted | — |

## 번호 색인(이관·개발 규칙·삭제)

ADR 목록에 없는 번호다. ADR 기준(중요한 설계 결정)에 들지 않아 설계 문서·개발 규칙으로 옮겼거나(2026-12-01 범위 재정리 포함) 지운 번호다. 번호는 다시 쓰지 않는다. 옮긴 결정의 효력은 그대로다(위 규약 "옮긴 결정의 효력"). 본문의 `결정 N`·`§N` 번호와 절 제목도 옮긴 문서에 그대로 있다.

| ADR | 원 제목 | 옮긴 문서 | 원래 상태·날짜 |
|---|---|---|---|
| ADR-003 | (삭제됨) | ADR-045로 폐기된 소비자 함수-호출 연동 모델 | 삭제 |
| ADR-006 | provider adapter/wrapper 신규 생성 금지 | [SKILL.md §4](../../SKILL.md) | 종전 이관(개발 규칙) |
| ADR-010 | weather forecast_style + timeline_bucket 두 축 분리 | [etl/weather-feature-normalization.md](../etl/weather-feature-normalization.md) | 종전 이관 |
| ADR-012 | 공간 쿼리 ST_Transform 1회·인덱스 컬럼 | [SKILL.md §4](../../SKILL.md) | 종전 이관(개발 규칙) |
| ADR-013 | bulk insert는 psycopg.copy_* 우선, 안전 마진 30k 파라미터 | [architecture/performance.md](../architecture/performance.md) | 종전 이관 |
| ADR-014 | 테스트 4단계 + Coverage 목표 | [test-strategy.md](../test-strategy.md) | 종전 이관 |
| ADR-016 | Record linkage 가중치 0.45/0.35/0.20 + 임계값 0.85/0.65 | [architecture/data-model.md](../architecture/data-model.md) | 종전 이관 |
| ADR-017 | kind별 보관 정책 (place/route/area 무기한, event +20y, notice +1y 등) | [architecture/data-model.md](../architecture/data-model.md) | 종전 이관 |
| ADR-019 | KST aware datetime만 허용 | [SKILL.md §4](../../SKILL.md) | 종전 이관(개발 규칙) |
| ADR-021 | main 직접 push 금지(PR 필수) | [SKILL.md §4](../../SKILL.md) | 종전 이관(개발 규칙) |
| ADR-022 | `krtour` implicit namespace + Python import path `kortravelmap` | [python-import-namespace.md](../architecture/python-import-namespace.md) | accepted, 2026-05-24 |
| ADR-023 | kraddr-base category 모듈을 kortravelmap.category로 이전 | [architecture/architecture.md](../architecture/architecture.md) | 종전 이관 |
| ADR-024 | canonical provider name python-mois-api로 정정 | [architecture/architecture.md](../architecture/architecture.md) | 종전 이관 |
| ADR-025 | 디버그 UI frontend는 MapLibre GL + VWorld 채택 (현행: `maplibre-vworld-react` 모델 내부 포팅, `maplibre-vworld-js` dependency 제거) | [architecture/debug-ui-package.md](../architecture/debug-ui-package.md) | 종전 이관 |
| ADR-026 | 본 레포 debug/admin UI를 MapLibre/VWorld로 통일 + category→maki 단일 매핑 | [architecture/debug-ui-package.md](../architecture/debug-ui-package.md) | 종전 이관 |
| ADR-027 | forest 카테고리 확장 (대피소 PlaceCategory, hazard_zone area, 일반화된 notice_type) | [architecture/category.md](../architecture/category.md) | 종전 이관 |
| ADR-028 | python-knps-api provider 라이브러리 등록 (+ keyless/file-only amendment + SHP/CSV 파싱 책임=knps-api) | [etl/knps-feature-etl.md](../etl/knps-feature-etl.md) | 종전 이관 |
| ADR-029 | 공통 maki marker/category 매핑 npm 패키지 추출 (@kor-travel-map/map-marker-react) | [architecture/debug-ui-package.md](../architecture/debug-ui-package.md) | 종전 이관 |
| ADR-030 | in-memory 캐시 금지(immutable 예외) | [SKILL.md §4](../../SKILL.md) | 종전 이관(개발 규칙) |
| ADR-031 | 디버그 패키지 OpenAPI export 정책 (첫 라우터부터 활성화) | [architecture/rest-api.md](../architecture/rest-api.md) | 종전 이관 |
| ADR-032 | Coverage 단계적 상향 일정 (Sprint 1→5) | [test-strategy.md](../test-strategy.md) | 종전 이관 |
| ADR-033 | feature_consistency_reports 단계적 도입 (F1~F3 → F4~F8 + Dagster 게이트) | [architecture/data-model.md](../architecture/data-model.md) | 종전 이관 |
| ADR-034 | provider 9단계 구현 순서 — MOIS 마지막 군 | [architecture/architecture.md](../architecture/architecture.md) | 종전 이관 |
| ADR-035 | 디버그/관리 REST API를 프로덕션에서도 admin/유지보수 UI로 운영 (코드 외부 인증, /admin·/ops·/debug prefix 분리) | [deploy.md](../deploy.md) | 종전 이관 |
| ADR-036 | maplibre-vworld-js 라이브러리 분리 결정은 T-MAP-VWORLD-04로 superseded; 현행은 `maplibre-vworld-react` 모델 내부 포팅 | [architecture/debug-ui-package.md](../architecture/debug-ui-package.md) | 종전 이관 |
| ADR-038 | GitHub Actions CI/CD 재활성화 — 머지 게이트 다시 켬 | [agent-guide.md](../agent-guide.md) | 종전 이관 |
| ADR-039 | CLI 중복 실행 mutex | [SKILL.md §4](../../SKILL.md) | 종전 이관(개발 규칙) |
| ADR-040 | Backup/Restore + 핫스왑 UI | [backup-restore.md](../backup-restore.md) | 종전 이관 |
| ADR-041 | python-kraddr-base 코드 흡수 + 폐기 (PlaceCoordinate 제외) | [architecture/architecture.md](../architecture/architecture.md) | 종전 이관 |
| ADR-042 | 전국관광지정보/전국문화축제 표준데이터를 place/event 1차 source로 채택 (datagokr 경유) — **축제 부분 대체 2026-11-10**: 축제는 TourAPI가 유일한 원천([etl/event-feature-etl.md](../etl/event-feature-etl.md) §0, migration 449) | [etl/standard-data-feature-etl.md](../etl/standard-data-feature-etl.md) | 종전 이관 |
| ADR-043 | @kor-travel-map/map-marker-react npm 게시 보류 — 모노레포 내부 share로만 | [architecture/debug-ui-package.md](../architecture/debug-ui-package.md) | 종전 이관 |
| ADR-044 | 관련 라이브러리 로컬(F:\\dev\\) 우선 조회 + 데이터 정합성 책임은 각 라이브러리 | [agent-guide.md](../agent-guide.md) | 종전 이관 |
| ADR-047 | kor-travel-map 로컬 포트를 API 12701, admin UI 12705, Dagster 12702로 고정 (+.env 키 매핑/stop-fixed-ports) | [deploy.md](../deploy.md) | 종전 이관 |
| ADR-049 | kor-travel-concierge-youtube export를 provider로 pull·정규화 | [etl/concierge-feature-etl.md](../etl/concierge-feature-etl.md) | 종전 이관 |
| ADR-050 | concierge provider export 철회 라이프사이클을 inactive 전환으로 처리 | [etl/concierge-feature-etl.md](../etl/concierge-feature-etl.md) | 종전 이관 |
| ADR-051 | 외부 사용자 feature 제안 반영은 기존 admin feature change API 재사용 | [architecture/rest-api.md](../architecture/rest-api.md) | 종전 이관 |
| ADR-052 | (삭제됨) | RustFS 인프라 소유를 외부 오케스트레이터로 위임(형제 인프라 R&R) | 삭제 |
| ADR-053 | kor-travel-concierge provider identity clean cut | [etl/concierge-feature-etl.md](../etl/concierge-feature-etl.md) | 종전 이관 |
| ADR-056 | N150/Odroid 병행 multi-platform Docker build (streaming replication 제외) | [deploy.md](../deploy.md) | 종전 이관 |
| ADR-057 | kor-travel-concierge feature_id를 안정 candidate.id에 고정 (bjd/category 식별자 분리) | [etl/feature-id-determinism.md](../etl/feature-id-determinism.md) | 종전 이관 |
| ADR-058 | geocoder-의존 provider feature_id 결정성을 geocoder 필수화(F-01, re-key 없음)로 보장 | [etl/feature-id-determinism.md](../etl/feature-id-determinism.md) | 종전 이관 |
| ADR-059 | 벤더링된 agent/skill 설정의 언어·context-discovery 예외 정책 | [agent-guide.md](../agent-guide.md) | 종전 이관 |
| ADR-061 | kor-travel-concierge YouTube 그룹핑을 curated 테마 source로 삼는다 | [concierge-youtube-curated-themes.md](../etl/concierge-youtube-curated-themes.md) | accepted(auto-publish 부분은 ADR-092가 대체), 2026-07-08 |
| ADR-062 | 공개 Weather API와 3년 이력 보존 | [adr-062-public-weather-api-three-year-history.md](../archive/adr-062-public-weather-api-three-year-history.md) | superseded by ADR-104/105, 2026-07-09 |
| ADR-064 | admin ops 표면을 파이프라인/데이터셋 2페이지로 통합 재작성한다 | [admin-ops-consolidation.md](../architecture/admin-ops-consolidation.md) | accepted, 2026-07-14 |
| ADR-065 | POI target mutation causal receipt와 ETag 조건부 삭제 | [poi-target-causal-receipt-conditional-delete.md](../architecture/poi-target-causal-receipt-conditional-delete.md) | accepted, 2026-07-18 |
| ADR-076 | C6c manifest v4에 Map 네 runtime image provenance를 결박한다 | [adr-076-c6c-manifest-v4-map-runtime-provenance.md](../archive/adr-076-c6c-manifest-v4-map-runtime-provenance.md) | superseded by ADR-094, 2026-07-19 |
| ADR-077 | pipeline root 멤버십을 stamp하고 read-time 재귀 lineage를 제거 | [pipeline-root-membership-stamp.md](../architecture/pipeline-root-membership-stamp.md) | accepted, 2026-07-24 |
| ADR-078 | 가격 current와 history를 full series identity로 조회 | [adr-078-price-series-identity.md](../archive/adr-078-price-series-identity.md) | superseded by ADR-089, 2026-07-27 |
| ADR-079 | OpenAPI digest를 compatible-pair manifest에 핀하지 않는다 | [adr-079-openapi-digest-not-pinned-in-compatible-pair.md](../archive/adr-079-openapi-digest-not-pinned-in-compatible-pair.md) | superseded by ADR-094(판단은 유지), 2026-07-29 |
| ADR-080 | integrity finding 관측을 불변 generation과 observation set으로 정규화한다 | [integrity-observation-generations.md](../architecture/integrity-observation-generations.md) | accepted, 2026-07-31 |
| ADR-082 | cache-target writer-drain은 Map durable control plane이 소유한다 | [map-owned-cache-target-writer-drain.md](../architecture/map-owned-cache-target-writer-drain.md) | accepted, 2026-08-04 |
| ADR-084 | Map-owned C6c cancel-probe fixture | [map-owned-c6c-cancel-probe-fixtures.md](../architecture/map-owned-c6c-cancel-probe-fixtures.md) | accepted, 2026-08-06 |
| ADR-085 | 후보 API image의 설치 application schema head artifact | [installed-application-schema-head-artifact.md](../architecture/installed-application-schema-head-artifact.md) | accepted, 2026-08-06 |
| ADR-087 | notice 계보 key를 물화하고 인덱스로 찾는다 | [notice-lineage-key-materialization.md](../architecture/notice-lineage-key-materialization.md) | accepted, 2026-08-07 |
| ADR-089 | current summary는 불변 fact를 참조하고 rebuild receipt와 분리한다 | [current-summary-fact-reference-and-rebuild-receipt.md](../architecture/current-summary-fact-reference-and-rebuild-receipt.md) | accepted, 2026-08-08 |
| ADR-091 | Field override의 base/effective lineage 완결 | [field-override-base-effective-lineage.md](../architecture/field-override-base-effective-lineage.md) | accepted, 2026-08-10 |
| ADR-094 | C7 신뢰 경계를 compatible-pair manifest v4에서 pinned runtime generation v5 + rebuild journal v7로 옮긴다 | [adr-094-c7-pinned-runtime-generation-attestation.md](../archive/adr-094-c7-pinned-runtime-generation-attestation.md) | superseded by ADR-102, 2026-08-20 |
| ADR-095 | notice 발효 전 철회를 empty 효력 범위로 표현한다 | [notice-empty-validity-range.md](../architecture/notice-empty-validity-range.md) | accepted, 2026-08-21 |
| ADR-096 | catalog identity는 자연키다 — migration은 Identity 대리키를 고정하지 않는다 | [catalog-identity-natural-key.md](../architecture/catalog-identity-natural-key.md) | accepted, 2026-08-21 |
| ADR-099 | causal seal은 행별 digest를 접는다 — 전 행 payload를 한 배열에 모으지 않는다 | [curation-seal-fold-and-route-geometry.md](../architecture/curation-seal-fold-and-route-geometry.md) | accepted, 2026-09-19 |
| ADR-101 | `300`~`313`을 단일 baseline revision `400`으로 접고, 배포 봉인을 걷어낸다 | [single-baseline-and-deploy-seal-removal.md](../architecture/single-baseline-and-deploy-seal-removal.md) | accepted(전제·재접기 절차는 ADR-102가 대체), 2026-09-23 |
| ADR-108 | MOIS 인허가 적재는 원천 내용을 재개 키로 하는 chunk commit 적재다 | [mois-resumable-chunked-load.md](../etl/mois-resumable-chunked-load.md) | proposed, 2026-10-12 |
| ADR-110 | geo·transport 피호출자가 odroid로 옮겨도 Map은 n150에 남아 REST만 쓴다 — 값의 자리는 Manager, 장애는 timeout(connect 분리)이다 | [geo-transport-odroid-host-move.md](../architecture/geo-transport-odroid-host-move.md) | proposed, 2026-10-13 |
| ADR-112 | reconcile sensor는 root가 생긴 run만 지나가고, 멈춤은 경과 시간으로 알리고, 정한 실패만 닫는다 | [reconcile-sensor-retry-alert-close.md](../architecture/reconcile-sensor-retry-alert-close.md) | accepted, 2026-10-21 |
| ADR-113 | 스트리밍 snapshot 적재는 먼저 다 받아 두고, 쓰기 transaction은 그 뒤에 짧게 연다 | [snapshot-load-spool-then-write.md](../architecture/snapshot-load-spool-then-write.md) | accepted(2026-12-01 소유자 확정), 2026-10-22 |
| ADR-116 | 비-MOIS 적재도 payload·좌표·geo 토큰이 그대로인 행은 역지오코딩하지 않고 저장값을 다시 쓴다 | [stored-geo-reuse-for-unchanged-rows.md](../etl/stored-geo-reuse-for-unchanged-rows.md) | accepted(2026-10-24 수용), 2026-10-23 |
| ADR-119 | 미확정 Feature 명령 조정과 필드 존재를 보존하는 지문 | [feature-command-reconciliation.md](../architecture/feature-command-reconciliation.md) | proposed, 2026-11-05 |
| ADR-120 | transport 기준정보(휴게소·철도역·항구·공항)는 검색되는 Map place로 둔다 | [transport-reference-places-etl.md](../etl/transport-reference-places-etl.md) | accepted(2026-12-01 소유자 확정), 2026-11-09 |
| ADR-122 | weather 예보는 `since` 증분을 지금 Valkey 세대에 병합하고, 하루 한 번 전량으로 다시 맞춘다 | [weather-forecast-incremental-ingest.md](../etl/weather-forecast-incremental-ingest.md) | proposed, 2026-11-10 |
| ADR-124 | 프론트 workspace는 정확한 Node(최신 LTS)와 npm 한 버전으로 고정한다. 지금 값은 `.nvmrc`와 `package.json`에 있다 | [frontend-workspace-node-npm-pin.md](../architecture/frontend-workspace-node-npm-pin.md) | accepted, 2026-11-17 |
| ADR-127 | 휴게소 먹거리는 transport가 모은 한국도로공사 데이터를 Valkey 상태로 내고, 휴게소 연결·주유소 짝은 Map 규칙이 정한다 | [rest-area-food-etl.md](../etl/rest-area-food-etl.md) | accepted, 2026-11-27 |
| ADR-128 | 등산로는 원천 구간이 아니라 구간을 이은 "등산 코스"를 Feature로 싣는다 | 경로 요약은 [tourapi-durunubi-etl.md](../etl/tourapi-durunubi-etl.md), 원천 철회는 [data-model.md](../architecture/data-model.md). 등산로 조립은 kor-travel-forest | superseded (ADR-139) |
| ADR-129 | 해양수산부 해수욕장 원천은 이미 붙어 있다: 버리던 안내를 typed 방문 안내로 싣고, 표시 이름만 바로잡는다 | [mof-beach-visitor-info.md](../etl/mof-beach-visitor-info.md) | proposed, 2026-11-29 |
| ADR-130 | TourAPI 부가 서비스 3종(관광사진·고캠핑·두루누비)을 원천으로 붙인다 | [tourapi-extra-services.md](../etl/tourapi-extra-services.md) | proposed, 2026-11-29 |
| ADR-131 | 위키백과 소개는 원천 방문 안내를 덮지 않는 "보조 안내"로, 장소↔문서 매칭은 fail-closed 규칙으로 싣는다 | [wikipedia-visitor-supplement-etl.md](../etl/wikipedia-visitor-supplement-etl.md) | proposed(내부 테스트 단계), 2026-11-29 |
| ADR-132 | 전국 표준데이터는 포털 공개 파일로 받는다: 도시공원·농어촌체험휴양마을 place, 관광지 지정 속성 | [standard-data-parks-villages.md](../etl/standard-data-parks-villages.md) | proposed, 2026-11-29 |
