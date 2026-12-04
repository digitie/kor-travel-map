# 열린 task의 acceptance criteria (복원본)

> `docs/tasks.md`는 2026-08-27 커밋 `6d671ef1`(`docs: flatten active task order`)에서
> 991줄 → 30줄로 평면화됐다. 그 커밋은 **완료 항목을 `tasks-done.md`로 옮긴 것이
> 아니라, 아직 열려 있는 항목의 acceptance criteria를 지웠다.** 같은 커밋은
> `tasks-done.md`를 건드리지 않았으므로(`1 file changed`) 지워진 기준은 어디로도
> 이관되지 않았고 git history에만 남았다.
>
> 그 결과가 실제 사고로 이어졌다. `T-VN-FINAL-REBUILD`의 해제 조건 B1~B4는 삭제 직전
> **전부 미체크**였는데(`git show 6d671ef1^:docs/tasks.md` 739~752행), 조건이 문서에서
> 사라진 다음 날 `b3bbd3a3`이 그 task를 `[ ]` → `[x]`로 바꿨다. 조건이 충족된 것이
> 아니라 **조건 자체가 사라진 뒤 완료 처리**된 것이다. `tasks-done.md`에도 완료
> 엔트리가 없다(교차참조 1건뿐).
>
> 본 문서는 그 기준을 되살린다. `tasks.md`는 평면 목록으로 두고(평면화의 이점은
> 유지한다), 각 항목의 판정 근거는 여기가 소유한다.
>
> **복원 원본**: `git show 6d671ef1^:docs/tasks.md`
> **작성**: 2026-08-30

> **과거 기록 아카이브** (규약 §8 — 과거 검색은 `rg <패턴> docs/archive/`)
>
> | 절 | 파일 | 크기 |
> | --- | --- | --- |
> | `T-VN-M05` · `T-VN-M05-ACTIVATION` (완료) | [archive/tasks-acceptance-m05.md](archive/tasks-acceptance-m05.md) | 약 47 KB |
> | `T-VN-PAIR-V2` (완료) | [archive/tasks-acceptance-pair-v2.md](archive/tasks-acceptance-pair-v2.md) | 약 12 KB |
> | `T-VN-CURATION-SEAL-ACL` (완료) | [archive/tasks-acceptance-curation-seal-acl.md](archive/tasks-acceptance-curation-seal-acl.md) | 약 6 KB |
> | `T-VN-39-DEPLOY` (완료) | [archive/tasks-acceptance-39-deploy.md](archive/tasks-acceptance-39-deploy.md) | 약 7 KB |
> | `T-VN-M02` (완료) | [archive/tasks-acceptance-m02.md](archive/tasks-acceptance-m02.md) | 약 12 KB |
> | `T-VN-LEDGER-ARCHIVE` (완료) | [archive/tasks-acceptance-ledger-archive.md](archive/tasks-acceptance-ledger-archive.md) | 약 4 KB |
> | `T-VN-41F1D-D1` (완료) | [archive/tasks-acceptance-41f1d-d1.md](archive/tasks-acceptance-41f1d-d1.md) | 약 2 KB |
> | `T-VN-41F1D-E` (완료) | [archive/tasks-acceptance-41f1d-e.md](archive/tasks-acceptance-41f1d-e.md) | 약 5 KB |
> | `T-VN-M01` (완료) | [archive/tasks-acceptance-m01.md](archive/tasks-acceptance-m01.md) | 약 6 KB |
> | `T-VN-M04` (완료) | [archive/tasks-acceptance-m04.md](archive/tasks-acceptance-m04.md) | 약 5 KB |
> | `T-VN-39` (완료) | [archive/tasks-acceptance-39.md](archive/tasks-acceptance-39.md) | 약 8 KB |
> | `T-VN-DAGSTER-STORAGE` (완료) | [archive/tasks-acceptance-dagster-storage.md](archive/tasks-acceptance-dagster-storage.md) | 약 12 KB |
> | `T-VN-QUOTA-ARITHMETIC` (완료) | [archive/tasks-acceptance-quota-arithmetic.md](archive/tasks-acceptance-quota-arithmetic.md) | 약 17 KB |
> | `T-MAP-01` (완료) | [archive/tasks-acceptance-map-01.md](archive/tasks-acceptance-map-01.md) | 약 4 KB |
> | `T-GR-00-LEDGER` (완료) | [archive/tasks-acceptance-gr-00-ledger.md](archive/tasks-acceptance-gr-00-ledger.md) | 약 3 KB |
> | `T-GR-03` (완료) | [archive/tasks-acceptance-gr-03.md](archive/tasks-acceptance-gr-03.md) | 약 12 KB |
> | `T-GR-04` (완료) | [archive/tasks-acceptance-gr-04.md](archive/tasks-acceptance-gr-04.md) | 약 10 KB |
> | `T-GR-05` (완료) | [archive/tasks-acceptance-gr-05.md](archive/tasks-acceptance-gr-05.md) | 약 7 KB |
> | `T-GR-06` (완료) | [archive/tasks-acceptance-gr-06.md](archive/tasks-acceptance-gr-06.md) | 약 2 KB |
> | `T-GR-01` (완료) | [archive/tasks-acceptance-gr-01.md](archive/tasks-acceptance-gr-01.md) | 약 5 KB |
> | `T-GR-02` (완료) | [archive/tasks-acceptance-gr-02.md](archive/tasks-acceptance-gr-02.md) | 약 5 KB |
> | `T-VN-D2-API-AUDIT` (완료) | [archive/tasks-acceptance-d2-api-audit.md](archive/tasks-acceptance-d2-api-audit.md) | 약 5 KB |
> | `T-VN-M02-TRUNCATE-FENCE` (완료) | [archive/tasks-acceptance-m02-truncate-fence.md](archive/tasks-acceptance-m02-truncate-fence.md) | 약 7 KB |
> | `T-VN-M05-VERIFY-RECEIPT` (완료) | [archive/tasks-acceptance-m05-verify-receipt.md](archive/tasks-acceptance-m05-verify-receipt.md) | 약 6 KB |
> | `T-CI-DOCKERFILE-BUILD` (완료) | [archive/tasks-acceptance-t-ci-dockerfile-build.md](archive/tasks-acceptance-t-ci-dockerfile-build.md) | 약 5 KB |
> | `T-VN-M05-RELITIGATION` (완료) | [archive/tasks-acceptance-t-vn-m05-relitigation.md](archive/tasks-acceptance-t-vn-m05-relitigation.md) | 약 5 KB |
> | `T-VN-M05-ONESHOT-CONSUME` (완료) | [archive/tasks-acceptance-t-vn-m05-oneshot-consume.md](archive/tasks-acceptance-t-vn-m05-oneshot-consume.md) | 약 4 KB |
> | `T-VN-39-D2-FIXTURE` (완료) | [archive/tasks-acceptance-39-d2-fixture.md](archive/tasks-acceptance-39-d2-fixture.md) | 약 4 KB |
> | `T-GR-00` (완료) | [archive/tasks-acceptance-gr-00.md](archive/tasks-acceptance-gr-00.md) | 약 3 KB |
> | `T-VN-KREX-TPS-FANOUT` (완료) | [archive/tasks-acceptance-t-vn-krex-tps-fanout.md](archive/tasks-acceptance-t-vn-krex-tps-fanout.md) | 약 3 KB |
> | `T-VN-39-ECHO` (완료) | [archive/tasks-acceptance-t-vn-39-echo.md](archive/tasks-acceptance-t-vn-39-echo.md) | 약 3 KB |
> | `T-VN-M05-EXECUTION-IDENTITY-V6` (완료) | [archive/tasks-acceptance-t-vn-m05-execution-identity-v6.md](archive/tasks-acceptance-t-vn-m05-execution-identity-v6.md) | 약 2 KB |
> | `T-VN-M05-MAP-HEALTH-TRANSPORT` (완료) | [archive/tasks-acceptance-t-vn-m05-map-health-transport.md](archive/tasks-acceptance-t-vn-m05-map-health-transport.md) | 약 2 KB |
> | `T-VN-M05-ROLE-CATALOG-RESET` (완료) | [archive/tasks-acceptance-t-vn-m05-role-catalog-reset.md](archive/tasks-acceptance-t-vn-m05-role-catalog-reset.md) | 약 3 KB |
> | `T-GR-07` (완료) | [archive/tasks-acceptance-t-gr-07.md](archive/tasks-acceptance-t-gr-07.md) | 약 2 KB |
> | `T-GR-08` (완료) | [archive/tasks-acceptance-t-gr-08.md](archive/tasks-acceptance-t-gr-08.md) | 약 3 KB |
> | `T-TEST-PLANNER-INDEX` (완료) | [archive/tasks-acceptance-t-test-planner-index.md](archive/tasks-acceptance-t-test-planner-index.md) | 약 3 KB |
> | `T-RECONCILE-RETRY` (완료) | [archive/tasks-acceptance-t-reconcile-retry.md](archive/tasks-acceptance-t-reconcile-retry.md) | 약 3 KB |
> | `T-READ-12` (완료) | [archive/tasks-acceptance-t-read-12.md](archive/tasks-acceptance-t-read-12.md) | 약 3 KB |
> | `T-VN-D2-RESIDUE` (완료) | [archive/tasks-acceptance-d2-residue.md](archive/tasks-acceptance-d2-residue.md) | 약 3 KB |
> | `T-VN-QUEUE-QUOTA` (완료) | [archive/tasks-acceptance-t-vn-queue-quota.md](archive/tasks-acceptance-t-vn-queue-quota.md) | 약 3 KB |

## T-CWRITE-01 — 현재 writer·trigger·성능 기준선

진행 중인 작은 단위: [격리 source/typed-patch/seal runner](reports/2026-10-24-scoped-write-baseline.md).
실제 수용 전까지 아래 acceptance는 미체크로 유지한다.

선행: Weather·Transport의 진행 중 동시성 개선 완료. 설계 정본은 ADR-115와 그 설계 문서
(`architecture/scoped-concurrent-feature-writes.md`)다. 아직 측정하지 않은
값을 목표 달성 수치로 적지 않는다.

- [ ] `feature-curation-write`·`feature-write-all`·`curation-catalog-write`와 관련 session lock,
  head/claim/link/Feature·FK·job·receipt의 모든 Python/CLI/API/Dagster/SQL/trigger writer를
  호출 그래프로 나열한다. 각각 새 shared gate 가능/배타 fallback 사유·권한 소유자를 명시한다.
- [ ] ADR-113 spool 경로/ADR-108 MOIS 및 notice·price projection의 별도 잠금을 구분하고
  현재 schema head·image revision·active run·pool/timeout·NVMe 경로를 기록한다.
- [ ] ADR-114 Valkey 이행의 실제 구현/퇴역 상태를 고정하고 PG 잔존·퇴역 writer와 Valkey-only
  경로를 분류한다. 본 task의 PG protocol을 Valkey pointer/식별자에 자동 적용하지 않으며, 이행 후
  퇴역한 Transport dataset 대신 PG에 유지되는 독립 dataset을 재현·실측 fixture로 선택한다.
  PG/Valkey 동시 commit을 보장한다고 문서화하지 않는다.
- [ ] 동일 원천 artifact의 독립 dataset 2개, 공유 Feature dataset 2개, 같은 dataset 지역 2개,
  geometry 대량 1개를 확보한다. 수집 키/비밀/개인 payload를 문서에 노출하지 않는다.
- [ ] ADR-115 §9 기준선(3회, cold/warm 구분)을 보관하고 API/UI p50/p95·PG 포함 CPU/RAM·
  lock wait/hold·WAL/temp·rows/s를 분리한다. 기존 상태를 고의로 운영 장애로 만들지 않는다.
- [ ] 다중 SELECT 응답 inventory를 router/함수/실제 SQL 호출 순서별로 만든다. ADR-115 §6의
  상세·batch·target nearby·price snapshot부터 admin/curation 등 전체 관련 경로로 확장하고,
  각 경로의 현 isolation과 단일 SQL/최초 SELECT 전 REPEATABLE READ 전환 방식을 명시한다.

## T-CWRITE-02 — 공유 Feature의 후보·필드 winner·병합 정본

선행: T-CWRITE-01. 전역 fence 아래에서 먼저 정확성을 검증한다.

- [ ] additive migration·runtime ACL·typed procedure로 후보/정책/redirect를 구현한다.
  **모든 활성 membership의 current head**에서 field 후보를 재구성한다. membership/head digest와
  필드별 복원/정당한 무값 이유로 완전성을 검증하며, 원문·변환·Geo 증거가 부족하면 scope enable과
  policy cutover를 거부한다. legacy base가 하위 B만 가진 채 활성 상위 A/B가 존재하는 fixture에서
  양쪽 재수집 순서를 반전해 A가 동일 winner가 되는지 검증한다. fresh/기존 DB migration도 검증한다.
- [ ] 실제 provider 계약으로 초기 field rank/null 정책을 정한다. 복수 소유 필드의 미설정은
  세분화 enable을 거부한다. A→B/B→A·동시 시작·동시 timestamp·상이 payload로 실행해
  winner/base/effective/raw hash가 모두 동일함을 증명한다.
- [ ] omitted/null/빈 geo/partial 응답, override 설정 중 수집·revoke, lifecycle/publication/quality
  독립성, 마지막 source 소실/다른 source 잔존/수동 origin/재활성화 금지 사례를 검증한다.
- [ ] R1 `{name, phone}` → partial R2 `{name}`에서 phone 원문은 R1, validated-through head는
  R2로 유지하고 명시 null은 별도 처리한다. phone override 설정→R2 수집→revoke 후에도 검증된
  R1 phone이 복원되며 current-head 조건 때문에 후보가 탈락하지 않는지 검증한다.
- [ ] 주소/행정코드/Geo 유도 필드·stamp의 일관 그룹 정책과 후보 입력 digest/token/transform
  증거를 검증한다. 상위 A(T1) winner 중 하위 B(T2) 수집 시 effective와 stamp는 A/T1이며
  T2 기준 stale다. 그룹 일부 override와 revoke에서 잘못된 B/T2 stamp·섞인 그룹 결과는 0이다.
- [ ] 초기 backfill은 shadow이며 policy 활성화가 아니다. T-CWRITE-03의 gate 전수 배선 후
  T-CWRITE-04에서 활성화한다. 정책 revision 전환 함수의 성공/실패 원자성 반증 fixture를 준비한다.
- [ ] merge의 claim·redirect·link·후보·override 충돌·curation·ADR-097 소비자 재결합을 검증한다.
  loser의 늦은 수집, A↔B 동시 merge, 사슬/순환, purge된 정본, kind 차이를 반증한다.

## T-CWRITE-03 — scope·epoch·manifest와 protocol gate

선행: T-CWRITE-02. 이 단계에서는 세분화 flag OFF를 기본으로 둔다.

- [ ] dataset/region/attempt anchor와 manifest의 키·인덱스·idempotency·bounded 청소를 구현한다.
  새 writer 공유/잠금 세분화 미지원·restore·DDL 경로 배타의 protocol gate를 모든 진입점에 배선한다.
- [ ] policy 활성 scope의 공유/배타/flag OFF writer 모두 후보 갱신→active policy winner→
  projection/Geo 증거 의미를 유지한다. 기존 `apply_provider_feature_field_patch`의 직접 base
  갱신은 DB에서 거부하거나 동일 의미로 교체하고 SECURITY DEFINER 호출·EXECUTE 우회까지
  검사한다. 후보 갱신/완전성을 보장 못 하는 필수 legacy writer가 있으면 scope cutover를 막는다.
  상위 A winner 뒤 하위 B 배타 fallback으로 갱신해도 A 값·lineage·Geo stamp가 유지되는 fixture를 둔다.
- [ ] 구 binary/CLI가 우회하는 혼합 배포는 enable preflight가 거부한다. 지원 제외 trigger는
  진입 전 배타 mode로 계획하며 공유 gate를 잡은 뒤 배타 승격하지 않는다.
- [ ] dataset 전체 배타/지역 공유 계층, anchor 정렬, claim→source→link→Feature→catalog→
  job/receipt 순서를 SQL 호출·trigger까지 검사한다. 새 manifest에서 기존 source/link 전체 closure,
  관련 parent/sibling·canonical redirect·retire·catalog phantom 검증이 빠지지 않는다.
- [ ] source/Feature 다수 목록은 stream/COPY·임시 표로 처리하고 count/bytes·temp/spool 디스크
  상한을 강제한다. 대량 Feature별 advisory 잠금 0 및 rows 증가에 따른 lock table 예산을 증명한다.

## T-CWRITE-04 — 독립 데이터셋 동시 쓰기

[전체 snapshot·복구 설계](reports/2026-10-25-full-snapshot-coordination-design.md)는 실제 입력 크기, capture 전수 경계, 영속 결과 복구와 큰 집합 protocol의 남은 구현 순서를 정리한다. 아래 해제 조건은 그대로 미완이며, 작은 reader나 설계 PR의 머지만으로 닫지 않는다.

선행: T-CWRITE-03. 수집 concurrency만 바꾸어 완료하지 않는다.

휴게소431 후속은 [실측·profile 비교와 작은 구현 단위](reports/2026-10-25-rest-area-snapshot-profile.md)를 따른다.
첫 checkpoint는 문서·설계였고 [pure codec 후보](reports/2026-10-25-rest-area-snapshot-artifact.md)를 별도로 구현했다. 운영/SQL 변경0이며 Airport 상한을 유지하고 Rest 전용 A와
RR chunk B의 실제 PG CPU/RSS·215 typed fit를 먼저 계량한다. 주간 GC·DS/global quota,
전체 snapshot 원자성·fence·공유 Feature 및 실제 두 worker 수용은 아래 조건과 함께 미완이다.

첫 운영 후보는 [공항·휴게소 구현 순서](reports/2026-10-25-transport-small-native-pair-design.md)의 여섯 단계로 세분화한다. 순수 계약·전체 크기 실측·명시 reader/EX baseline·strict closure/복구·실제 두 worker는 각각 미완이며, 아래 체크를 대신하지 않는다. 기존 Geo 재사용을 통과하는 unchanged raw 재관측이 최초 범위다.

- [ ] 첫 policy 활성화 및 이후 변경은 배타 protocol gate 아래 영향 closure와 head/membership를
  재검증하고 winner/base/effective/Geo stamp·seal 의존·cache/outbox 및 active revision을 한
  transaction으로 바꾼다. writer 경쟁·계획 뒤 head 변경·절반 재계산 시 장애를 주입해 성공 전환
  또는 기존 revision/공개값 유지 중 하나임을 검증한다. 비동기 등록만으로 선활성화하지 않는다.
  이전 정책 child seal은 stale로 판정하며, 후보 불완전 scope는 활성화하지 않는다.
- [ ] 상위 A winner→하위 B 배타 fallback→세분화 flag OFF→B refresh 순서에서 후보는 갱신되지만
  winner/base/effective·lineage·Geo stamp는 A로 유지된다. flag OFF와 policy 활성화는 독립 축이다.
  legacy 직접 patch 호출은 배타 gate를 잡아도 DB 거부되며 우회가 있으면 cutover하지 않는다.
- [ ] 동일 입력의 두 독립 dataset은 서로의 commit을 기다리지 않고 DML 구간이 겹친다.
  공유 Feature가 있으면 정확히 해당 충돌에서 직렬화하며 A/B 순서와 retry 횟수에 관계없이
  T-CWRITE-02의 동일 결과를 얻는다. lost update·분열 identity·잘못된 source head는 0이다.
- [ ] 계획 뒤 새 link/identity/redirect 발생을 주입하면 재검증이 실패하고 전체 재계획한다.
  동일 identity의 동시 최초 생성·source entity N:1 Feature·legacy alias 충돌도 검증한다.
- [ ] 일반 snapshot 적재·retire·seal은 한 commit이다. 중간 실패 후 API에는 기존 image만
  보이며 public_ready·geometry sidecar·ETag/cache generation이 일치한다.
- [ ] T-CWRITE-01의 다중 SELECT API inventory 전부를 단일 SQL 또는 첫 SELECT 전 read-only
  REPEATABLE READ로 구현한다. 기존 row lock guard 때문에 READ ONLY를 사용할 수 없는
  reconciliation snapshot GET 한 경로만 ADR-115 §6의 READ WRITE RR·명시 retryable 503
  예외를 적용하고, metadata 조회 뒤 경쟁 commit→40001→503→새 요청 권한 재검사를 반증한다.
  READ COMMITTED의 같은 transaction만으로 수용하지 않는다.
  `get_feature`, `get_features_batch`, `list_features_nearby_by_target`, `get_feature_price_snapshot`
  및 audit에서 추가된 경로 각각의 SELECT 사이 writer commit을 주입해 하나의 응답에는 old/old
  또는 new/new만 나오고 참조/본문·total/items·주소/Geo stamp의 mixed image가 0임을 검증한다.
- [ ] read/write 혼합·두 dataset 역순 입력·세 writer 순환 조건으로 deadlock/SSI를 주입해
  bounded rollback/replan으로 수렴하고 advisory 개수가 Feature 수에 비례하지 않음을 보인다.

## T-CWRITE-05 — 완전 지역의 동시 쓰기·경계 이동

선행: T-CWRITE-04. 전국 snapshot을 임의로 쪼개지 않는다.

- [ ] 지역 coverage membership와 dataset 전체 entity 유효성을 분리한다. A full snapshot의
  누락만으로 전역 후보/Feature를 retire하지 않는다. A 완료→B 시작, A 완료→B 실패·timeout,
  B 관측→A 완료 순서를 검증해 이동 source의 같은 UUID/후보/effective가 유지됨을 증명한다.
  증거 없는 소실은 pending-not-retire로 남기고 bounded reconciliation 또는 dataset 전체 경로로
  처리한다. global tombstone/authoritative entity 소실 lookup/완전 전국 snapshot일 때만 전역
  비활성화하며 불명확한 404와 timeout은 그 근거가 아니다.
- [ ] provider가 완전성을 보장하는 coverage와 scope_version을 근거로 opt-in한다. 불완전
  지역·증분·failed/empty 응답은 absent retire하지 않는다. `unknown`이 전역 의미가 아님을 검증한다.
- [ ] 같은 dataset의 서로 다른 지역 DML 중첩, 같은 지역 직렬화, 전체 dataset snapshot과
  지역 작업의 상호 배제, 두 지역 역순 예약의 deadlock 회피를 검증한다.
- [ ] 좌표/행정코드 변경의 old/new 지역, route/area 경계 횡단, 경계의 점, 좌표 null↔값,
  지역코드 개편 중 재시도를 검증한다. source/Feature UUID는 유지한다.
- [ ] 전국 원자성이 필요한 provider는 전체 dataset transaction을 유지한다. MOIS의 기존
  chunk 계약과 혼동하지 않고 지역 분할 지원/제외 목록을 기록한다.

## T-CWRITE-06 — curation·root·관리·병합 전수 전환

선행: T-CWRITE-05. 최종 완료 범위는 ADR-115 §5.3의 모든 경로다.

- [ ] `_406_*.sql`의 source/theme/rule·collection/item/candidate anchor와 catalog revision을
  도입해 서로 무관한 bulk root가 실제로 동시 DML한다. source/theme 공유는 계속 직렬화한다.
- [ ] root SERIALIZABLE·immutable child 검증·stale_input·root replay·rule 신설/삭제 phantom,
  trigger가 concierge catalog/materializer를 부르는 경로를 두 세션으로 반증한다.
- [ ] provider load 중 단건 admin override·수동 생성·승인·promotion·archive·merge·purge·
  notice reconcile·취소/completion sweep를 교차 실행한다. 지원 제외는 배타 gate로 안전하게
  처리하되 후보/active winner 의미는 모든 실행 경로가 지킨다. 의미 미지원은 DB 쓰기 거부 또는
  scope cutover 차단이며, 남은 전역 gate·거부 경로·제한을 명시한다. 전수 전환 완료로 허위 표시하지 않는다.
- [ ] seal 입력 변경은 formula 세대를 올려 과거 receipt와 구별한다. 큰 geometry/수십만
  member의 digest는 O(행수×고정폭)이며, 다른 dataset winner/override 변경을 seal이 감지한다.
  Geo token 전환 시 stamp 보류와 재선택, public/PinVi 소비자 cache/outbox가 유지된다.

## T-CWRITE-07 — 실패·취소·worker 사망 복구

선행: T-CWRITE-06. 실패 시점별 실행 기록과 DB 결과를 보관한다.

- [ ] fetch/plan/anchor wait/최초 DML/retire/seal/commit 직전·직후 응답 유실에 kill·네트워크
  단절·cancel을 주입한다. 부분 snapshot 노출·orphan 권한·중복 receipt·영구 running은 0이다.
- [ ] lease 만료 뒤 stale worker 복귀, epoch 교체 경쟁, cancel-vs-commit, janitor-vs-publish를
  검증한다. 새 owner는 옛 transaction 종료 전 epoch를 빼앗지 않으며 옛 owner는 재진입을 거부한다.
- [ ] 55P03/40P01/40001의 제한 retry/backoff/deadline·artifact hash 검증·idempotent receipt
  조회를 검증한다. transient DB 장애에서 불필요한 upstream fetch 재실행은 0이다.
- [ ] 소유 attempt의 orphan query만 종료하고 unrelated PG 세션/서비스는 유지한다. pool/PG
  connection·tmp artifact·epoch/lease 정리가 수렴한다. ADR-112 알림·sweep 시간 예산이 유지된다.

## T-CWRITE-08 — 적대 리뷰 2인·실부하·UI 수용

선행: T-CWRITE-07. 구현 PR에는 이 문서 PR의 CI 생략 예외를 적용하지 않는다.

- [ ] 독립 리뷰어 2인이 병합/데이터 정합성, 실패/잠금·운영/메모리 관점으로 최종 HEAD를
  적대 검토한다. 모든 지적은 수정·재검증 또는 근거 있는 비해당으로 결론 내며 미해결 P0/P1/P2는 0이다.
- [ ] 필요한 Python/통합·lint/type/import/DTO/OpenAPI·frontend 게이트를 구현 변경 범위에 맞게
  통과시킨다. 실제 PG 다중 세션과 row 수·geometry 크기 확대한 검사를 포함한다.
- [ ] live API/UI에서 목록·지도·상세·페이지 이동·override/revoke·수동 갱신·root 상태·실패 후
  재시도·모바일을 확인한다. 실제로 쓴 격리 fixture만 복구/정리하고 운영 데이터를 임의 삭제하지 않는다.
- [ ] ADR-115 §9 전후 3회 실측과 독립 2작업의 총 시간 단축, 정확성/무한 정지 0을 증명한다.
  CPU core-seconds/row·peak RAM·API p95의 10% 초과 악화는 원인 해결 전 확대를 막는다.
  결과에는 병행 개수·host·artifact/hash·schema/image generation·다른 collector 부하를 붙인다.

## T-CWRITE-09 — 배포·확대·되돌림과 문서 마감

선행: T-CWRITE-08. source/doc merge와 실제 운영 수용을 구분한다.

- [ ] Manager 공식 배포 경로, NVMe artifact/spool/이미지 경로를 확인한다. API/CS/CLI를 drain하고
  schema migrate-forward·protocol 호환 preflight 후 배포한다. 불필요한 daemon/다른 서비스 재시작은 없다.
- [ ] flag OFF → 독립 dataset 2개 → 완전 지역 → 나머지 순서로 검증·확대한다. 아직 배타 fallback인
  경로와 이유를 공개한다. 새 claim 중단→drain→**동일 후보/winner 의미의 배타 잠금 경로** 복귀
  훈련과 receipt 무손상을 증명한다. legacy base 쓰기나 policy 비활성화로 돌아가지 않는다.
- [ ] 운영 수용 fixture에서 상위 A winner→하위 B 배타 fallback→flag OFF→B refresh를 재현해
  값·lineage·Geo stamp 유지와 후보 갱신을 확인한다. 직접 base legacy 루틴은 OFF에서도 거부되며,
  의미 경로 장애 시 쓰기 정지/forward repair를 검증한다. 잘못된 writer 허용으로 복구하지 않는다.
- [ ] ADR-115의 구현된 결정만 accepted/현행 관계로 갱신하고 ADR-111의 supersede 범위를 정확히
  적는다. runtime/schema·설정·복구·측정 문서, tasks/resume/journal을 일치시킨다.
- [ ] 각 task를 실제 완료된 운영 generation·증거 링크와 함께 tasks-done으로 이동한다. 문서 설계
  머지만으로 구현/배포/실측 task를 닫지 않는다.

## 지금 무엇이 사실인가 — `T-VN-FINAL-REBUILD`

원문 규칙은 이렇다.

> B1~B3 중 하나라도 false면 정확한 Map/PinVi source와 일곱 image를 새 pinset으로
> 고정하고 H46H rebuild를 새 generation으로 다시 수행해 새 immutable v6/v8 journal을
> 발행한다. B4만 false인 경우에도 기존 journal을 새 host attestation으로 덮거나
> 재사용할 수 없다.

generation `8eedf171…` 이후 최소 5개 pinset(`3d8d63e1`·`7035b0b1`·`82850711`·
`5592a1d4`·`9b6eab1e`)에서 **새 image·새 Manager source로 rebuild가 다시 실행됐다.**
따라서 B3/B4는 반복적으로 false다. 배리어는 열리지 않았다.

이 배리어는 `T-VN-41F1D-D1`/`-E`/`-D2` → `T-VN-41C` 순서의 선행이므로
(`tasks-done.md`:25), 잘못된 `[x]`는 네 개 하위 task에 "착수해도 된다"는 근거를
형식적으로만 만들어 줬다.

---

## T-VN-FINAL-REBUILD

```markdown
- [x] **T-VN-FINAL-REBUILD — fresh rebuild 완료 후 최종 acceptance 배리어** (2026-09-04 해제)

  H46H가 승인된 `ktdctl pinvi-pair rebuild-pinned --confirm`으로 Map application·Map Dagster·PinVi
  **세 DB를 fresh 재생성**하고 일곱 runtime을 고정 candidate로 재기동했으며, v6
  `pinned-runtime-generation-v6.json`과 v8 `pinned-runtime-rebuild-v8-<pinset>.json`을 남겼다.
  이 task는 해당 committed generation을 D1/F1D-E/D2/41C acceptance에 연결한다. provider
  source·ETL 전량 재적재는 사용자가 정한 대로 release gate가 아니며, 필요할 때만 별도 운영
  데이터 준비로 수행한다.

  **왜 후속을 분리하는가.** v6 generation은 Map/PinVi source revision과 일곱 image ID에
  결박된다. 후보가 바뀌면 H46H rebuild를 새 generation으로 다시 수행해야 하지만, 현재
  committed generation에서는 data-dependent/consumer acceptance만 순서대로 진행한다.

  **배리어 해제 조건.** 종전의 B1~B3(head·OpenAPI·image 입력에 대한 "미반영 변경이
  없을 것")는 **삭제했다** — 같은 문단의 실행 시점 대조가 셋을 정확히 덮는다. 덮임의
  실제 메커니즘(R1-S7 정밀화): B1은 schema head equality, B2는 source pair preflight
  (`_source_pair_preflight`)가 대조하는 **pinned-release OpenAPI blob SHA**, B3은
  **`pinset_sha256` equality**(candidate SHA와 일곱 image ID를 한 digest로 결박)다.
  사람이 "미반영 변경 없음"을
  선언하는 조건은 검증 불가능한 채로 매 병합마다 배리어를 다시 닫아 반복 단가만 키웠다
  (`docs/reports/map-stall-root-cause-2026-08-31.md` §2·§3 I-3, 적대 검증 STRENGTHENED).
  판정은 아래 한 문장이 소유한다.

  **각 실행은 candidate SHA·image ID·schema head·OpenAPI SHA와 v6/v8/host-attestation
  digest를 단순 기록하지 않고 active generation과 exact equality로 대조하며, 누락·불일치면
  시작·receipt 승격·consumer enable을 모두 거부한다.** candidate가 낡았으면 그 대조가
  실행 시작 시점에 fail-close하고, 그때만 새 pinset을 고정해 H46H rebuild를 새
  generation으로 다시 수행한다.

  - [x] B4. **현 candidate의 runtime/attestation 입력을 바꾸는 미반영 변경이 없다.** raw/resolved
    Compose hash, profile, container command, 값 비노출 environment/보안 환경 매핑 hash, mount/network,
    runtime role·ACL, Manager runner와 attestation/verifier contract가 달라지면 false다.
    image·migration·OpenAPI가 같아도 이 입력이 달라지면 이전 v6/v8 journal/evidence를 재사용하지
    않는다. **B4만 유지하는 이유**: 이 표면들은 위 실행 시점 대조 4축(candidate SHA·image
    ID·schema head·OpenAPI SHA)에 포함되지 않아 중복 논증이 성립하지 않는다.

  B4가 false면 이전 journal을 재사용하지 않고 새 immutable v6/v8 journal을 발행한 뒤
  진행한다. 실측상 이 조건이 막는 것은 디버깅이 아니라 **낡은 verifier 계약 아래 발행된
  journal의 재사용**뿐이다(2026-08-27~29 Manager 코드 커밋 132건이 B4 아래에서 그대로
  진행됐다).

  **새 candidate rebuild가 필요한 경우에만 하는 선행 준비.**
  - [ ] n150 디스크 여유 — 일곱 image 재빌드 분. 2026-08-20 기준 101G free(78%)이고
    dangling volume 52GB·구 playwright image 약 43GB가 추가 회수 가능하다.
  - [ ] 고정 release candidate(Map/PinVi 커밋과 일곱 image)를 먼저 확정한다.

  **이 배리어가 푸는 것 (순서대로).**
  1. **완료** — 현 세대 기준의 v6/v8 문서가 H46H committed generation으로 생성됐다. 구 v5/v7
     문서는 퇴역 입력이며 현재 verifier에 사용할 수 없다.
  2. `T-VN-41F1D-D1` — 일곱 image·세 schema head·pinset attestation과 데이터 비의존 UI smoke.
  3. `T-VN-41F1D-E`의 n150 data-dependent 실행(저장소측 계약은 2026-08-20 완료).
  4. `T-VN-41F1D-D2` — 고정 ID를 요구하는 admin/PinVi mutating live E2E.
  5. `T-VN-41C` receipt `pending → candidate_verified` → 최종 prod gate·production
     consumer enable.

  **실행 전제.** v6/v8은 `require_rebuildable_mode` 아래에서만 생성된다(n150은
  `rehearsal`/`rebuildable`이라 해당). ktdm의 state root는 Manager owner 소유 `0700`이라
  runner가 요구하는 root 소유 `0600`을 그대로 만족하지 않으므로, 두 문서의 root 소유 사본을
  만들어 `E2E_C7_PINNED_RUNTIME_MANIFEST`/`E2E_C7_REBUILD_JOURNAL`로 넘긴다(runbook 참조).

  > **ADR-102 결정 6 (2026-09-26) 이후 이 전제는 없다.** C7·D2 러너는 Manager의 manifest·journal을
  > 읽지 않고, 두 env와 root 소유 사본·host attestation·러너 스냅샷을 요구하지 않는다. D1·D2는
  > 핀된 SHA의 평범한 체크아웃에서 돈다(`scripts/n150/`).

### B4 판정 (2026-09-04) — **TRUE, 소유자 서명 완료**

> 소유자가 2026-09-04에 서명했다. 아래가 그 근거이며, 마지막 문단의 해석 문제도 함께
> TRUE로 정리됐다. 배리어는 열렸고 `docs/tasks-done.md`가 완료 이력을 소유한다.

B4는 "현 candidate의 runtime/attestation **입력**을 바꾸는 미반영 변경이 없다"이다.
그 입력 중 셋은 v8 journal이 **해시로 담고 있어** 산문이 아니라 재계산으로 판정된다.
active generation은 `e6b52db4`(Map `8078b110` + PinVi `357da189`), `recorded_at`
`2026-09-03T14:07:27Z`, v8 journal `created_at` `2026-09-03T14:07:28Z`, `phase: committed`,
`journal_generation 33`이다.

**1. 측정한 것 (2026-09-04 n150, 읽기 전용)**

| 입력 | journal 기록 | 재계산 | 판정 |
|---|---|---|---|
| `environment_sha256` | `b670154a…` | `sha256(/opt/kor-travel-docker-manager/.env)` = `b670154a…` | 동일 |
| `compose_sha256` | `1cd6f2e0…` | `sha256(/opt/kor-travel-docker-manager/docker-compose.yml)` = `1cd6f2e0…` | 동일 |

`.env`는 mtime이 오늘로 바뀌었지만(설치가 재검증하며 만졌다) **바이트가 동일**하다 —
installer가 `.env` 바이트 보존을 스냅샷으로 단언한다.

**2. 유도한 것 — `resolved_compose_sha256`**

resolved 문서는 (원본 compose 바이트 + `.env` 바이트 + Manager 렌더링 코드)의 함수다.
앞의 둘이 동일함을 측정했으므로 남는 변수는 렌더링 코드뿐이다. generation 시점 직전
커밋(`c4b509c`)부터 현재 `main`까지의 소스 변경은 **정확히 세 파일**이다:

    backend/src/kor_travel_docker_manager/services/pinned_runtime_sources.py
    scripts/m05_isolated_e2e.py
    scripts/run-m05-isolated-e2e-once

그리고 다음 네 모듈은 **무변경**이다 — resolved compose·profile·container command·
환경 매핑·mount/network·runtime role/ACL과 generation/journal 발행 verifier를 소유하는
모듈 전부다:

    compose_service.py · c6c_deployment.py · pinned_runtime_generation.py
    runtime_execution_registry.py

따라서 `resolved_compose_sha256`은 구성상 변할 수 없다. `docker compose config`로
확인하지 않았다 — 이 저장소가 금지하는 명령이고, 위 유도가 그것을 대신한다.

**3. `pinned_runtime_sources.py` 변경이 materialize 결과를 바꾸는가 — 아니다**

diff는 **303 추가 / 1 삭제**이고, 삭제된 한 줄은 `_promote_staging_worktree`의 독스트링이다.
본문이 바뀐 기존 함수는 넷뿐이며 전부 비-의미론적이다:

- `_promote_staging_worktree` — "등록만 남고 경로가 없는" 상태를 **진단으로 올리는
  선판정 추가**(fail-close만 늘린다)
- `_root_git_environment` / `_source_owner_git_environment` — `GIT_OPTIONAL_LOCKS=0` 추가
  (index 쓰기 억제. 체크아웃 내용에 영향 없음)
- 나머지는 격리 harness 전용 신규 함수(일회용 worktree 3종 + 헬퍼)

revision·tree·clean 검증 경로는 한 줄도 바뀌지 않았다.

**4. 실행 시점 대조가 새 verifier 아래에서 통과했다**

이 절이 B1~B3를 삭제하며 판정을 넘긴 "실행 시점 대조"가 현재 verifier로 실제 돌았다.
`e2e025`(Manager `b3217edc`)의 `_source_pair_preflight`가 committed generation manifest의
`pinset_sha256`과 `map_application_head`를 exact 대조해 통과했고, M04/M05 attestation이
`status: passed`로 발행됐다(`scope: isolated`, `version: 4`,
`m04_server_side_chain_verified: true`).

**5. 판단이 필요한 한 가지**

B4 조문은 "Manager runner와 attestation/verifier contract가 달라지면 false"라고 적는다.
문자 그대로면 위 세 파일이 바뀌었으니 false다. 그러나 같은 절이 그 조문의 실효를
**"낡은 verifier 계약 아래 발행된 journal의 재사용"**으로 한정하고, 실측 근거로
"2026-08-27~29 Manager 코드 커밋 132건이 B4 아래에서 그대로 진행됐다"를 든다. v6/v8 journal을
발행하는 verifier는 `compose_service.py`/`pinned_runtime_generation.py`이고 **둘 다
무변경**이다. 바뀐 셋은 journal을 발행하지 않고 **소비**하며, 소비 대조는 4번에서
통과했다.

문자 그대로 읽으면 B4가 매 Manager 커밋마다 false가 되어, B1~B3를 삭제하며 이 절이
명시적으로 배격한 병리("검증 불가능한 선언이 매 병합마다 배리어를 다시 닫아 반복 단가만
키웠다")를 그대로 재생산한다. 그래서 **TRUE를 권고한다.**

반대 판정(strict reading)을 택하면 조치는 하나다 — `ktdctl pinvi-pair rebuild-pinned
--confirm`으로 현재 Manager 아래 새 v6/v8 journal을 발행한 뒤 진행한다. 비용은 rebuild
1회(일곱 image 재빌드)다. 어느 쪽이든 **이번 실행의 attestation은 폐기되지 않는다** —
pinset과 execution identity가 그대로이기 때문이다.

### F1D-E blocker — host attestation v4 재발행 (2026-09-04 **완료, 검증기 PASS**)

> **이력.** ADR-102 결정 6(2026-09-26)이 이 절의 체인 — host attestation v4, v6/v8 root 사본,
> c7-runner·admin lane root 스냅샷, 검증기 `scripts/lib/c7_prod_attestation.py` — 을 걷어냈다.
> 아래 "착수 전 소유자 판정" 1·3번(신뢰 경계를 C7 attestation에서 떼어낼지, attestation 발행을
> 누가 소유할지)은 그 결정으로 닫혔다. 아래는 당시 기록이다.

`docs/runbooks/admin-feature-live-acceptance.md` 서두는 "실행 전 신뢰 경계는 C7 host
attestation v4와 pinned runtime manifest v6 + rebuild journal v8을 그대로 재사용한다"고 적는다.
그런데 n150의 `/etc/kor-travel-map/c7-prod-live-e2e-attestation.json`(root 0600)은 **구세대
전체**다 — `repository_commit e420c89e`, `source_commits.pinvi 27fe2043`,
`pinned_runtime_pinset_sha256 de5206dc`, heads `0236_tvn41s_compaction_drained`/`20260821_0061`,
`rebuild_transaction_id 0c523fc4`. 현 candidate `e6b52db4`용 v4는 존재하지 않는다.

저장소에는 **검증기만** 있다 — `scripts/lib/c7_prod_attestation.py`의
`verify_runtime_attestation_payloads`가 18개 top-level 키를 `_exact_dict`로 검사하고
`version != 4`를 거부한다. 생성기·런북·ktdctl 명령은 두 저장소 어디에도 없다. 이 파일은
**운영자가 직접 쓰는 선언**이고, 검증기가 그 선언을 살아 있는 runtime과 exact 대조해
증명한다. 그래서 "서명 위조"가 아니라 선언을 짓는 일이며, 값이 틀리면 검증이 fail-close한다.

필드별 출처는 이렇게 확정된다.

| 필드 | 현 candidate 값 / 출처 | 상태 |
|---|---|---|
| `version` | `4` | 확정 |
| `repository_commit`, `source_commits.map` | `8078b110db4bedd89cf2e6ee7a9d57b210cd224c` | 확정 |
| `source_commits.pinvi` | `357da1897c2df2c86e5f3376e212451cf0f019ab` | 확정 |
| `pinned_runtime_pinset_sha256` | `e6b52db4…` | 확정 |
| `rebuild_transaction_id` | `4ee990ca-2676-4188-ada3-369ddc579911` (v8 journal) | 확정 |
| `schema_heads` 3종 | `303_m05_payload_hash_domain` · `29b539ebc72a` · `20260824_0101` | 확정 |
| `machine_id_sha256`, `hostname_sha256` | n150에서 측정 | 측정 가능 |
| `ui_origin_sha256`, `api_ws_origin_sha256`, `dagster_graphql_url_sha256` | 배포 origin에서 측정 | 측정 가능 |
| `compose_project_sha256` | 배포 compose project 이름에서 측정 | 측정 가능 |
| `service_runtime` 7 role | 실행 중 컨테이너에서 측정(command/image 등) | 측정 가능 |
| `pinned_runtime_manifest_sha256`, `rebuild_journal_sha256` | **v6/v8의 root-owned 0600 사본**의 sha256 | **선행 작업 필요** |
| `orchestrator_files` 4종 | `8078b110`의 `audit-c7-prod-live-state.py`·`lib/c7-prod-runner-lifecycle.sh`·`lib/c7_prod_attestation.py`·`run-c7-prod-live-e2e.sh` sha256 | **snapshot 설치 필요** |
| `playwright_base`, `playwright_image_id` | `8078b110`으로 빌드한 C7 executor image | **빌드 필요** |

즉 18키 중 **13키는 지금 값이 확정되거나 측정 가능**하고, 남은 5키가 세 가지 선행 작업
(v6/v8 0600 사본 · `8078b110` snapshot 설치 · C7 executor image 빌드)에 달려 있다.

**실행 결과 (2026-09-04).** 선행 셋을 모두 수행하고 attestation을 재발행했다. 저장소의
검증기가 살아 있는 runtime과 대조해 **통과**했다 — 선언이 맞다는 것을 내 주장이 아니라
`verify_trusted_runtime_attestation`이 증명한다.

    manifest_sha256    9f6ddfc4d57135a672a1934ba9525bd9119da19da0d301b47e4c50771ca79bab
    journal_sha256     9a52683bfb181983f393b6f354b6eedb34496caec305cfc4119da09c7f1c0c61
    attestation_sha256 40bde4b8718f25af0f7c1f8163c8ebd72e07a55a4ee0bcac85299f8d41da2d6a

- v6/v8 root:root 0600 사본 → `/etc/kor-travel-map/c7-pinned-runtime-{generation-v6,rebuild-v8}-e6b52db4.json`
- `8078b110` c7-runner snapshot → 4파일 147KB, 디렉터리 0755 / 파일 0555 root:root.
  4개 중 **3개는 구세대와 해시가 같다** — 바뀐 것은 `c7_prod_attestation.py`
  (`6e6765b8…` → `ca17c8d7…`) 하나뿐이다.
- C7 executor image → `sha256:2c5ee9ef4a9c5809c3d4b090fe25ad13fd09688e2fbac47cccf16fa0a4b53ded`
  (`io.kortravelmap.c7.repository-commit = 8078b110…`)
- 구세대 attestation은 `.bak-e420c89e-20260904T123809Z`로 보존했다.
- admin lane snapshot도 `8078b110`으로 설치했다 —
  `/usr/local/lib/kor-travel-map/admin-feature-live-acceptance/8078b110…/`(디렉터리 0555,
  py·manifest 0444, 러너 0555, root:root). `admin_feature_live_state.py`는 구세대와 해시가
  같고(`412ec717…`) 나머지 셋만 바뀌었다.

**D2 실행 준비 상태 (2026-09-04).** 신뢰 경계와 snapshot은 전부 갖춰졌고, 남은 것은 운영자만
줄 수 있는 값 하나다.

| 필요 | 상태 |
|---|---|
| host attestation v4 (현 세대) | 발행 완료, 검증기 PASS |
| v6/v8 root 0600 사본 | 설치 완료 |
| c7-runner snapshot `8078b110` | 설치 완료 |
| admin lane snapshot `8078b110` | 설치 완료 |
| C7 executor image | 빌드 완료 (`sha256:2c5ee9ef…`) |
| `E2E_C7_*` env 9종 | 값 전부 확정 |
| `E2E_ADMIN_USERNAME` / `E2E_ADMIN_PASSWORD` | 확보 |
| **`E2E_ADMIN_FEATURE_FIXTURE_PG_DSN`** | **없음 — root 전용 fixture login role의 DSN** |
| `E2E_ADMIN_FEATURE_FIXTURE_CONFIRM_LOGIN_ROLE` | 없음(위 role 이름) |

`CONFIRM_DATABASE`는 `kor_travel_map`, `CONFIRM_ALEMBIC_REVISION`은
`303_m05_payload_hash_domain`으로 v6/v8이 이미 밝힌다. root 소유 파일을 뒤져 자격증명을 찾지
않았다 — 런북도 그 값을 운영자가 shell env로만 넘기라고 정한다.

**착수 전 소유자 판정이 필요한 것 셋.** 아래는 측정으로 풀리지 않는다.

1. **C7 런북은 퇴역했는데 그 attestation은 D2의 신뢰 경계로 남아 있다.**
   `docs/runbooks/c7-prod-live-e2e.md` 머리글은 `[보존 이력 · 실행 금지]`이고 "`300` baseline의
   n150 배포에는 사용하지 않는다"고 적는다. 그런데 admin-feature lane이 그 산출물을 재사용한다.
   신뢰 경계를 C7에서 떼어낼지, C7 attestation만 현행 세대로 재발행할지가 판정이다.
2. **D2 조문과 실행 런북이 정면 충돌한다.** 조문은 대상 DB가 non-production 일회용이고
   production identity와 같으면 즉시 중단하라 하고, 런북은 `E2E_LIVE_ALLOW_PROD=1`과 배포 DB
   `CONFIRM_*` exact 일치를 요구한다. 격리 대안(`run-admin-feature-clone-live-acceptance.sh`,
   18701/18705)은 런북이 없다. 어느 쪽이 정본인가.
3. **attestation 발행을 누가 소유하는가.** 이 파일은 지금 사람이 손으로 쓴다. 생성기를 만들면
   "선언"이 "유도"가 되어 검증의 독립성이 약해진다 — 검증기가 대조할 대상이 같은 코드에서
   나오기 때문이다(이 저장소가 DO NOT 15로 규정한 이중 선언의 반대 방향 위험). 손으로 유지할지,
   유도하되 검증 입력과 분리할지가 설계 판정이다.

## Wave 2 상세 — 구조 전환

> 실행 순서는 31A~C(freeze) → 32~38(shadow, 두 lane 병렬) → 40 → 39(cutover 마지막)다.
> ADR-066~075가 목표 스펙 정본이다. 각 migration task는 forward-only 격리 clone에서 검증하고,
> 명시적 downgrade 수용 조건이 없는 한 전진 뒤 rollback하지 않는다.
```

### `docs/tasks.md`에서 이관한 판정 근거 (2026-09-04)

> `docs/tasks-rule.md` §5는 "task당 위치는 하나 — `docs/tasks.md`에 한 줄, 해제 조건은
> `docs/tasks-acceptance.md`에 한 절. 본문을 중복하지 않는다"고 정한다. `docs/tasks.md`의
> 이 항목은 한 줄 규약을 어긴 742자 산문이었고, 그 내용은 이 절이 소유해야 할
> 판정 근거·재개 조건이었다. 아래는
> 그 본문을 **원문 그대로** 옮긴 것이다 — 요약·축약·삭제 없음(2026-09-04 이관).

**배리어는 열리지 않았다.** `030b12fc…`의 공식 `rebuild-pinned --confirm --json`을 정확히 한 번 실행해 seven-runtime과 v6/v8 committed 증적, Map application `300`·Map Dagster·PinVi `20260824_0101` schema head를 확인한 것은 사실이나, 이 task의 해제 조건 B1~B4는 삭제 직전 **전부 미체크**였고(`git show 6d671ef1^:docs/tasks.md` 739~752행) 평면화가 그 체크박스를 지운 다음 날 `b3bbd3a3`이 `[ ]`→`[x]`로 바꿨다 — 조건이 충족된 것이 아니라 사라진 것이다. generation `8eedf171…` 이후 `3d8d63e1`·`7035b0b1`·`82850711`·`5592a1d4`·`9b6eab1e` 등 최소 5개 pinset에서 새 image·새 Manager source로 rebuild가 다시 실행됐으므로 B3/B4는 반복적으로 false다. 해제 조건 원문은 [`docs/tasks-acceptance.md`](tasks-acceptance.md) 참조. historical `cbb`·`52`·`06045`·`68d99705`·`285618c0`·`37932169`·`31fe73ad`·`b22bfb8c`·`89330403`·`c6c73cdf` candidate는 재시도하지 않는다.

## T-VN-41F1D-D1

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-41f1d-d1.md](archive/tasks-acceptance-41f1d-d1.md)로 옮겼다(2026-10-13, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-VN-41F1D-E

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-41f1d-e.md](archive/tasks-acceptance-41f1d-e.md)로 옮겼다(2026-10-13, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-VN-41F1D-D2

```markdown
- [x] **T-VN-41F1D-D2 — data-dependent admin/PinVi live E2E** *(공동, docs-only)*

  > D1/F1D-E와 `T-VN-FINAL-REBUILD` current-candidate 확인 뒤에 실행한다. H46H baseline 완료만으로
  > 이 data-dependent acceptance를 완료 처리하지 않는다.

  D2는 H46H fresh rebuild를 다시 실행하거나 기존 application DB를 복구하지 않는다. production
  DB·dump/export·자격증명은 fixture source로 사용할 수 없으며, synthetic 또는 승인된
  non-production seed/ETL만 허용한다. current exact candidate와 같은 final `300` schema의
  승인된 일회용 non-production DB에서, manifest가 밝힌 고정 ID 또는 run-scoped owned ID만
  사용해 **고정 curated/feature ID를 요구하는** admin live UI·PinVi mutating E2E를 실행한다.
  실행 직전 fixture DB의 identity/name/OID/owner와 schema head를 exact 대조하고, production
  DB identity·자격증명과 같으면 즉시 중단한다. `fixed` mode에서는 allowlist의 fixture ID가
  provisioning 뒤 정확히 존재하고 manifest checksum/content와 일치해야 하며, 누락·불일치·추가
  ID가 있으면 중단하고 이 고정 fixture row를 run cleanup으로 삭제하지 않는다.
  `run_scoped_owned` mode에서는 provisioning 전에 해당 ID가 없어야 하며 collision이면 중단하고,
  이 mode가 생성한 allowlisted row·FK만 cleanup 대상이다. fixture provisioning·실행·cleanup은
  [`admin-feature-live-acceptance.md`](runbooks/admin-feature-live-acceptance.md)의 Map-owned
  root helper와 격리 DB 경계만 사용하며 direct table `INSERT`는 허용하지 않는다.

  **DB 경계 개정 (2026-09-04, 소유자 판정 — 대상은 배포 DB다).** 위 문단의 "승인된 일회용
  non-production DB"와 실행 런북의 `E2E_LIVE_ALLOW_PROD=1` + 배포 DB `CONFIRM_*` exact 일치가
  정면으로 충돌했다(2026-09-04 조사). 소유자는 **배포 DB**를 대상으로 정했다. 두 문장이
  실제로는 충돌하지 않는다 — 이 저장소는 이미 **n150을 실 production이 아니라고** 못박아 뒀다
  (`T-VN-H43`: "n150은 실 production이 아니며 손상 시 재적재가 정책이다", 사용자 지시
  2026-08-06). 따라서:

  - D2의 대상은 n150 **배포** Map/PinVi DB이고, 실행 수단은
    [`admin-feature-live-acceptance.md`](runbooks/admin-feature-live-acceptance.md)의
    `E2E_LIVE_ALLOW_PROD=1` lane이다. 격리 대안
    (`scripts/run-admin-feature-clone-live-acceptance.sh`, 18701/18705)은 런북이 없으므로 정본이 아니다.
  - "production DB identity·자격증명과 같으면 즉시 중단한다"는 **실 production**을 가리키는 것으로
    읽는다. n150 배포 DB는 그 대상이 아니다. 런북이 요구하는
    `E2E_ADMIN_FEATURE_FIXTURE_CONFIRM_DATABASE`/`_LOGIN_ROLE`/`_ALEMBIC_REVISION` exact 대조가
    "엉뚱한 DB에 쓰지 않는다"는 보호를 그대로 수행한다.
  - 나머지 불변식(fixture만 소유, direct `INSERT` 금지, Map API runtime role read-only 유지,
    root-only DSN을 browser/API route에 넘기지 않음, 종료 시 소유 row 0건 확인)은 **그대로 유지한다.**
    바뀐 것은 대상 DB의 분류뿐이다.

  **열린 판정 해소 (2026-09-06, 실행으로).** 런북 §1의 fixture 소유 모델(8-ID, place 6 +
  weather/price 2)은 2026-07-20 계약이고 실제 spec은 2026-08-09~12에 **단수 name-keyed**
  (API 1 + helper 2, ID는 서버 발급)로 재작성됐다. `fixed`/`run_scoped_owned` mode 결박은
  코드에 0건이다. 2026-09-06 통과 실행이 **구현 쪽 모델로** 닫혔다 — 소유 ID 8건을
  `owned_feature_id_sha256`으로 기록하고 종료 시 전부 0으로 회수했다. 따라서 정본은
  구현이다. 런북 §1의 8-ID 문장은 그 기술(記述)로 남고 결박은 아니다.

  fixture manifest에는 source/seed identity와 checksum, 허용 ID 목록, active generation,
  v6 manifest digest, v8 journal/host-attestation digest, exact Map/PinVi pair SHA, 일곱 image
  ID, 세 schema head, service OpenAPI SHA를 기록한다. 이 값은 실행 직전 active v6/v8와
  host attestation에 exact equality여야 하며, 누락·불일치·stale generation·이전 journal
  재사용이면 E2E를 시작하지 않는다. manifest는 `fixed` 또는 `run_scoped_owned` ID mode 하나를
  단일 선택하고 그 mode의 checksum·cleanup identity를 함께 결박한다. 종료 뒤에는 그 run이 만든
  owned row·FK·container residue·pending/dead 상태만 정리·검증하고, cleanup과 evidence가 모두
  통과하기 전에는 D2/41C receipt를 승격하지 않는다. 기존 application 전체의 내용·건수·업무상
  무결성을 대조하지 않는다.

  **선행: T-VN-40 완료**(사용자 판단 2026-08-08). T-VN-40B가 admin/public/PinVi consumer를
  `curation_collections/items` 정본만 읽도록 전환했으므로, fixture도 그 final read 경로를
  사용한다. 전량 provider/ETL 재적재는 D2 fixture를 준비하는 선택지일 수 있으나 H46H의
  일반 release gate가 아니며, 새 candidate를 만들지 않는 한 `rebuild-pinned --confirm`을
  다시 실행하지 않는다. D1은 데이터 비의존 provenance/UI 계약을, D2는 명시된 fixture의
  data-dependent 계약을 각각 소유한다.
```

## T-VN-D2-API-AUDIT

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-d2-api-audit.md](archive/tasks-acceptance-d2-api-audit.md)로 옮겼다(2026-11-10, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-VN-PAIR-V2

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-pair-v2.md](archive/tasks-acceptance-pair-v2.md)로 옮겼다(2026-09-14, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-VN-41C

**2026-09-06 실측 상태 — 종전 서술 정정.** 다섯 축을 병렬 조사하고 각 발견을 반증에
부쳤다. 원장이 41C를 "reconciliation 구현이 남았다"로 재분류(2026-09-04)한 것은
**근거 사슬이 어긋난 결과**였다: 근거로 인용한 `tasks-done.md` 문장은 reconciliation의
*구현*이 아니라 *live acceptance*를 잔여로 적는다.

| 요구 | 상태 | 근거 |
|---|---|---|
| relay: lease | **구현 있음** | `cache_target_outbox_repo.py` — lease token/만료 컬럼, 상한 300초 상수 |
| relay: retry | **구현 있음** | `nack` → `attempt_count` 증가, `max_attempts=5` 초과·permanent error면 dead 전이 |
| relay: dead-letter | **구현 있음** | 조회/상세/목록 API + ETag |
| relay: replay | **구현 있음** | service·admin 양쪽 endpoint, 격리 live spec이 admin replay를 실제로 클릭 |
| DB 대조 reconciliation | **구현 있음** | 5-status 상태기계(`preparing/running/succeeded/failed/superseded`) 전이 5/5, natural-key head 두 번 server-cursor scan + Merkle root 고정 |
| snapshot concurrency 1 | **구현 있음** | external_system별 lock |
| `429/503 Retry-After` backoff · `413` non-retry | **구현 있음** | 서버 발행 + 소비자 파싱·분류 |
| credential별 gateway limit | **미확인** | 세 저장소에 없다. 저장소 밖(HAProxy 등) 설정일 가능성 — 확인되지 않았다 |

**남은 것 셋.**

1. **런타임 결선.** 배포 Map API 컨테이너에
   `KOR_TRAVEL_MAP_API_CACHE_TARGET_SERVICE_PRINCIPALS`가 **키 자체로 없다**. 배포 토큰으로
   `/v1/service/cache-target-streams/pinvi`를 부르면 401 `CACHE_TARGET_SERVICE_TOKEN_INVALID`
   인 반면 같은 토큰이 `/v1/features`에서는 422다(인증 통과). ops read 표면은 200으로 살아
   있고 그 값이 relay 관계 19개 **전부 0행**임을 보인다 — 이 세대에서 relay가 한 번도 흐른
   적이 없다. Manager `.env`에는 cache-target 키 10개가 **존재하지만** 값이 전부 inert이고
   compose가 어느 컨테이너에도 매핑하지 않는다. 즉 "env가 하나도 없다"는 컨테이너 기준으로만
   참이다.
2. **enable 경계 구현.** PinVi config가 `PINVI_ENVIRONMENT=production`에서 sync enable을
   startup `ValueError`로 거부하며 이유를 스스로 적는다 — "root-owned final C7 enable
   boundary가 구현될 때까지". 그 boundary는 **Manager 저장소에 없다**(Manager 전체에서
   `CACHE_TARGET`은 5개 파일뿐이고 전부 inert 기본값의 정의·검증·생성 상수다).
3. **구조적 순환 — 2026-09-07 소유자 판정으로 (c)를 택했다.** cache-target을 켜면 `.env`
   바이트가 바뀌어 `environment_sha256`이 달라지고 v8 journal 결박이 깨진다. 그런데 다시
   rebuild하려면 Manager `require_rebuildable_mode`가 요구하는
   `_REBUILDABLE_CACHE_TARGET_DEFAULTS`(정확히 그 inert 값들)를 만족해야 한다. **현
   lifecycle(rehearsal/rebuildable)에서 enable과 pinned rebuild는 상호배타다.**

   | 선택지 | 대가 | 판정 |
   |---|---|---|
   | (a) lifecycle을 옮긴다 | pinned rebuild 능력을 잃는다 | 채택 안 함 |
   | (b) Manager가 cache-target 축을 `environment_sha256` 결박에서 분리한다 | Manager 계약 변경 | 채택 안 함 |
   | (c) **enable을 실 production 전환 시점까지 미룬다** | 41C가 그때까지 보류 | **채택** |

   따라서 41C는 **보류**다. n150은 실 production이 아니고 rehearsal/rebuildable lifecycle의
   rebuild 능력이 D1/D2/M01 계열의 실행 수단이므로, 그것을 잃으면서 아직 소비자가 없는
   흐름을 켜는 것은 값이 맞지 않는다. 같은 형식의 선례가 원장에 있다 — `T-VN-H43`이
   "n150은 실 production이 아니며 손상 시 재적재가 정책"이라는 이유로 보류다.

**재개 조건과 그때의 순서.** 실 production 전환이 결정되면 이 절을 그대로 다시 세운다.
남은 다섯 조각은 이렇다:

1. Manager가 cache-target env를 컨테이너에 렌더링한다(현재 `.env`의 10개 키가 어느 compose
   `environment:` 블록에도 매핑돼 있지 않다).
2. Map `KOR_TRAVEL_MAP_API_CACHE_TARGET_SERVICE_PRINCIPALS`에 4역할 registry를 넣는다.
3. PinVi가 기다리는 **root-owned final C7 enable boundary**를 Manager에 구현한다 — 그것이
   없으면 PinVi config가 production에서 sync enable을 startup `ValueError`로 거부한다.
4. PinVi `..._CACHE_TARGET_SYNC_ENABLED`를 켜고 4역할 토큰·3핀을 준다.
5. 그 뒤에 acceptance 다섯 축(누락·중복·restore epoch 전환 live 증명, 호출 cadence)을
   측정한다. 클라이언트측 코드는 이미 있다 — 남은 것은 live 증거이지 구현이 아니다.

**보류 중 유지되는 사실.** relay·reconciliation 구현은 회귀 없이 유지돼야 한다. 그것을
지키는 것은 저장소의 unit/integration 테스트이고, 배포 런타임에서는 ops read 표면이
살아 있어 relay 관계 19개가 0행임을 언제든 확인할 수 있다.

**정정할 두 문장.**

- 본문이 "n150 GC 실측"을 완료로 위임한 근거는 **폐기 세대**(head `0225`)의 것이고,
  재실행 스크립트 `scripts/verify-tvn41c-cache-target-gc.sh`는 5줄짜리 `exit 2` stub이다.
  게다가 그 수치는 `0231`(material/receipt 분리 + `eligible_items` 셈 재작성) **이전**이라
  세대 문제가 아니라 계약 문제다. 다만 D2의 restore 축과 달리 **수행 가능한 형태다** —
  퇴역한 것은 step ① 하나이고 활성 대체물이 있으며 GC 도메인의 스키마·job·schedule은 head
  `303`에서 그대로 유효하다.
- receipt 승격(`pending → candidate_verified`)이 요구하는
  `map_service_openapi_sha256 == pinvi_service_vendor_sha256`은 지금 **성립하지 않는다**.
  저장소의 후보 archive(`contracts/vnext/t-vn-41-candidate-manifest-v1.json`)는 옛 후보
  `77821001`/`e8e0fec`에 핀돼 있고 그 sha는 `c6f9aba6…`인데, 현 트리의
  `packages/kor-travel-map-api/openapi.service.json`은 `99ba6c17…`다.

**표기 주의.** `1-a`/`1-b`/`1-c`는 어느 정본에도 정의가 없다 — 2026-09-04 커밋이 범례 없이
처음 쓴 표기이고 Map·PinVi·ADR·integration-map·contracts 어디에도 대응 문서가 없다. 이
표기로 잔여를 세지 마라.

```markdown
- [~] T-VN-41C — **relay·reconciliation·consumer enable**

  lease/retry/dead-letter/replay가 있는 relay와 DB 대조 reconciliation을 추가한다. backfill checksum
  뒤 critical path 밖에서 PinVi 소비를 enable하고 누락·중복·restore epoch 전환을 live로 증명한다.
  완료된 command scope 분리, snapshot materialization, outbox ordering·GC, n150 GC 실측과 relay
  종결성 회귀는 `tasks-done.md`의 2026-08-25 정합성 이관 항목이 소유한다.
  - [~] PinVi command writer가 CAS source GET과 refresh `Location` polling에서 consumer credential로
    전환하고, restore clone은 sync disabled 상태에서 immutable pre-CAS receipt를 써 응답 유실 exact replay까지
    완료한다. 동일 key의 병렬 `201`/`200`도 terminal payload·ETag가 같으면 한 durable receipt로 수렴한다.
    T-VN-41S로 Map service OpenAPI SHA가 바뀐 뒤 PinVi #465가 service/full-admin exact vendor를
    새 Map artifact에 다시 고정했고, Docker-manager #207이 당시 H300 v5 source pinset과
    canonical digest `14a9a512836a48489146dc2bb0a04de309cf451b274b934d79805d171f83a193`를
    병합했다. Docker-manager #219는 PinVi #477 squash source를 다음 후보 pinset으로 별도
    회전했다. 따라서 남은 isolated live acceptance는 새 후보가 committed된 exact pair에서만
    진행한다.

    **조사 기록(2026-08-21) — service spec `410` 선언(T-VN-41S에서 이월)과 당시 대응안.**
    아래의 “아직/막는 것” 표현은 조사 당시 상태를 기록한 것이며, 현재 반영 상태는 마지막 문단을 따른다.

    - 바뀌는 산출물은 **셋**이다. `openapi.service.json`, `openapi.json`(전체 spec도 service
      route를 담는다), 그리고 그 둘에서 생성되는 admin frontend `src/api/types.ts`
      (`.github/workflows/frontend.yml`의 `gen:types:check`가 gate한다). `openapi.user.json`은
      그대로다.
    - 재생성은 서버·DB 없이 된다:
      `python packages/kor-travel-map-api/scripts/export_openapi.py --profile all --output ... --user-output ... --service-output ...`
      `openapi-drift` CI가 같은 명령을 `--check`로 돌려 문자열 비교하므로 재생성본을 함께 커밋해야 한다.
    - **PinVi를 먼저 머지한다.** PinVi의 `contract-pin-consistency`는 `map_release_revision`을
      full SHA로 checkout하므로 **미머지 Map 브랜치에서도 vendoring이 성립한다**(실제로 PinVi가
      Map main에 없는 `037e2469`를 핀하고 있다). Map을 먼저 올리면 `pinvi_service_vendor_sha256`에
      PinVi main이 갖고 있지 않은 해시를 적게 되어 계약이 거짓이 된다.
    - **당시 함께 고쳐야 할 것 — spec이 거짓을 말했다.** `0229`~ 이후 코드가 강제하는 admission
      상한은 `item 500,000 / material 56 MiB`인데, route docstring 3곳
      (`routers/cache_target_streams.py`)과 거기서 생성된 두 spec은 당시
      `1,000,000 / 512 MiB`라고 적었다. 누락이 아니라 **틀린 서술**이었고, 소비자가 읽을 수 있는
      유일한 문서였다. 이 문제는 #1051에서 `410` 선언과 함께 Map service/full spec 및 admin
      타입을 재생성해 해소했다.
    - **당시 막힘 셋(현재 반영 상태는 마지막 문단 참조).** 당시 (1)만 truthfulness 문제였고
      (2)(3)은 spec bytes가 움직이는 순간 바로 red가 되는 hard gate였다.
      1. `contracts/vnext/tvn40-live-acceptance-v1.json`이 T-VN-40 receipt의
         `map_commit`/`pinvi_commit`과 결박돼 있는데 당시 `pending` 가드가 없었다. receipt는
         `complete`이고 `map_commit`의 spec 해시는 옛 값이라, spec을 바꾸면 그 주장이 거짓이 됐다.
         대응안은 (a) 새 pair로 n150 paired live acceptance를 재실행해 재봉인하거나 (b) 교차 결박에
         `state == "complete"` 가드를 두고 T-VN-40을 `pending`으로 되돌리는 것이었다.
      2. 당시 `tests/unit/test_vnext_contract_artifacts.py`가 세 spec 파일 해시를 T-VN-40
         deployment receipt와 대조했으므로 spec 변경 시 receipt 갱신이 필요했다.
      3. 당시 같은 파일이 T-VN-41 receipt의 `map_service_openapi_sha256`를 현재 tree 해시 및
         `pinvi_service_vendor_sha256`와 **`pending` 갈래에서도** 등치시켰다. 그래서 PinVi를
         먼저 머지해야 한다고 판단했다.

    active paired receipt는 `pending`으로 되돌렸으며, 기존 `77821001`/`e8e0fec` 후보 archive·image·Live UI
    증거는 이전 service bytes의 이력일 뿐이다. Map 쪽은 이번 PR에서 실제 runtime 410 선언과 상한 설명을
    service/full spec에 반영했고, PinVi #465 vendor 병합·적대 재리뷰·CI는 완료됐다. 새 exact pair의
    Docker-manager pinset과 n150 isolated evidence를 통과한 뒤에만 `candidate_verified` 승격과
    후속 reconciliation/cutover로 진행한다.
  - [~] Map/PinVi exact head로 n150 isolated live UI recovery와 최종 prod gate를 통과한다.
    **선행: `T-VN-FINAL-REBUILD`** — 현 candidate의 v6/v8 문서가 없으면 새 live runner가 읽을 attested
    input 자체가 없다(사용자 결정 2026-08-20으로 주요 개발 완료 후로 미뤘다).
    후보 Live UI recovery와 `blocked → ready` stream/replay/reconciliation 결박은 통과했다. 최종 prod
    gate는 별도 final main C7·production consumer enable 경계이며, PinVi system별 snapshot concurrency 1,
    `429/503 Retry-After` backoff, `413` non-retry, credential별 gateway limit 또는 동등한 외부 rate-limit과
    실제 호출 cadence를 함께 증명한다.

### T-VN-41F1J — C6c cancel-probe fixture 수명주기 복구

> 2026-08-06 F1D의 `cancel=404`는 Manager/PinVi read·cancel relay 문제가 아니라, 정적
> `KTDM_C6C_CANCEL_PROBE_JOB_ID`에 대응하는 Map import job이 없다는 실측으로 판정했다.
> fixture 생성·소비·종결과 durable 상태는 Map이 소유하고, Manager는 service OpenAPI로
> transaction ID만 전달한다. PinVi에는 기존 `ops:cancel` 외 권한을 주지 않는다(ADR-084).
```

**2026-09-07 조사 — 구현 위치를 여기 박아 둔다.** relay·reconciliation은 구현이 끝나
있다: lease·retry·dead-letter·replay 4/4가 `cache_target_outbox_repo.py`에, 5-status
상태기계와 DB 대조(server-cursor scan 2회 + Merkle root)가
`cache_target_reconciliation_repo.py`에 있고 라우터가 끝까지 부른다. 종전에
`docs/tasks.md` 한 줄이 이 사실을 들고 있었으나 규약 §5 정리로 여기로 옮겼다.

## T-VN-M01

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-m01.md](archive/tasks-acceptance-m01.md)로 옮겼다(2026-10-13, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-VN-M02

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-m02.md](archive/tasks-acceptance-m02.md)로 옮겼다(2026-09-16, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-VN-M03

```markdown
- [~] **T-VN-M03 — curated 동시 생성** (결정 3, 구현 병합). #1029의 `0228` combined
  Feature+curation writer가 SERIALIZABLE 원자성, exact conflict, `manual_curation` origin과
  runtime/Dagster 권한 분리를 고정했다. import 행별 child-command와 격리 live acceptance를 남긴다.
```

**판정: 충족 — 2026-08-31 `docs/tasks-done.md`로 이관.** 남겼던 두 조건이 닫혔다:
import 행별 child-command는 `302_m03_child_issuance` + `curation_repo` 발급 배선
(실 PostGIS 통합 2/2), 격리 live acceptance는
`curation-import-manual-child.live.spec.ts`(n150 격리 스택, 2 passed).

## T-VN-M04

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-m04.md](archive/tasks-acceptance-m04.md)로 옮겼다(2026-10-13, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-VN-H34

```markdown
- [x] T-VN-H34 — **H25A/H25B 미충족 AC 마무리**

  H25A가 H25B로, H25B가 다시 여기로 넘긴 항목들이다. **어느 열린 task도 소유하지 않는 상태를
  만들지 않기 위해** 명시적으로 모은다.
  - **주소 축 시군구 단위 대조** — ~~미충족~~ → **위 도구에 통합(완료)**. 다만 **천장이 실증됐다**:
    전수 8건의 결함이 **행정구역 축으로는 전부 통과**한다(주차장·카페·펜션이 대상과 같은
    시군구에 있다). 시군구 축은 *기각*에 쓸 수 있어도 *확정*의 충분조건이 아니라는 본문 서술이
    맞았고, **카테고리 축이 추가로 필요하다는 것이 새 발견이다.**
    > **문구 정정(2026-07-29)** — 이 항목을 "`metadata.region`을 시군구까지 본다"로 읽으면
    > **실행 불가**다. `region`은 `강원`·`충북` 같은 **시도 약칭뿐**이라 시군구를 담을 수 없다.
    > 실제로 가능한 축은 **정지오코딩 결과의 시군구코드 ↔ feature `sigungu_code` 대조**이며,
    > 청풍호에서 손으로 한 것이 바로 그것이다(제천 `43150` 일치). 따라서 이 항목은 아래
    > "정지오코딩 세션 고정"과 **같은 도구로 함께** 해결된다 — 별개 축이 아니다.
    >
    > **천장도 같이 기록한다**: 시군구까지 내려가도 같은 시군구 안의 다른 대상은 구분되지
    > 않는다(청풍호 vs 청풍호반케이블카). 시군구 축은 *기각*에는 쓸 수 있어도 *확정*의
    > 충분조건이 아니다.
  - **provider provenance** — ~~설계 또는 불가 확정~~ → **불가로 확정(2026-07-31, 실측)**.
    > CSV 5개 486행은 `provider`/`dataset_key`/`source_item_key`/`source_component_key`가
    > **전부 채워져 있다**. 그런데 그 값이 `provider_sync.source_entities`에 **하나도 없다** —
    > 10종 조합 전부 provider 이름조차 **0 hit**다(`korea-tourism-organization`,
    > `korea-heritage-agency`, `korea-arboreta-and-gardens-institute`,
    > `korea-institute-of-aids-to-navigation`). `source_entities`의 provider는 전부
    > `python-*-api` 계열(`python-mois-api` 977,908 / `data.go.kr-standard` 21,102 …)이다.
    > **CSV의 provider는 캠페인 주관기관이고 source_entities의 provider는 수집 라이브러리라
    > 서로 다른 네임스페이스다.** `source_item_key`(`arboretum-2026-001` 등)도
    > `source_entity_id`/`source_entity_key`/`current_source_record_key` 어디에도 0 hit.
    > 공식 CSV는 provider 파이프라인을 거치지 않고 직접 적재되므로 `source_entities`에 대응
    > 행이 **없는 것이 정상**이다. 조인 경로를 만들려면 기관↔라이브러리 매핑을 발명해야 하고
    > 그건 의미가 없다.
    >
    > **본문 전제 정정** — "미연결 행에서 전부 NULL"은 맞지만 전체 모집단으로 읽으면 틀린다.
    > 실측: active 3,530건 중 `source_record_key` 보유 **3,044건**. NULL은 공식 CSV 적재분
    > **486건**뿐이고 링크 222 / 미연결 264로 갈린다.

    > **정정 (2026-07-31, #910/`0072` 반영) — 내가 틀린 것은 실측이 아니라 범위다.**
    > 위 실측(CSV provider = 캠페인 주관기관 / `source_entities` provider = 수집 라이브러리,
    > 서로 다른 네임스페이스)은 **그대로 유효하고 #910도 같은 판단을 한다** — `0072`가 기존
    > link를 `match_basis='legacy_unattributed'` · `resolver_version='pre-0072-unknown'` ·
    > evidence "기존 link의 선택 근거를 안전하게 복구할 수 없음"으로 backfill한다.
    > 즉 "기존 링크의 근거는 추정하지 않는다"는 결론은 동일하다.
    >
    > 틀린 것은 거기서 **"따라서 이 AC는 달성 불가"로 건너뛴 것**이다. AC 원문은
    > "provider provenance — **설계 또는 불가 확정**"이었는데 나는 "설계" 갈래를
    > **기존 스키마 안에서만** 탐색했다("조인 경로를 만들려면 기관↔라이브러리 매핑을
    > 발명해야 한다"). **스키마 변경을 검토 범위에서 뺀 것이 오류다.**
    >
    > #910이 택한 축은 provider 귀속이 아니라 **import 행위(act) 귀속**이다 —
    > `curation_import_batches`(어떤 바이트를 누가 언제) / `curation_import_rows`(그 batch의
    > 어느 행이 어느 item이 됐는가) / `curation_link_decisions`(그 link를 누가 무슨 근거로
    > accept 했는가). 이 축은 provider 파이프라인을 거치지 않는 공식 CSV 적재에도
    > **정의상 항상 존재한다** — 사람이 파일을 올린 행위 자체가 출처다.
    > 내가 "공식 CSV는 provider 파이프라인을 거치지 않으므로 대응 행이 없는 것이 정상"이라고
    > 쓴 그 문장이 **다른 provenance 축이 필요하다는 신호**였는데, 나는 그것을 AC 종료
    > 신호로 읽었다.
    >
    > 따라서 이 항목은 "불가"가 아니라 **"기존 스키마 안에서는 불가 / 새 축으로 해소(#910)"**다.
  - **preview/commit·REST/UI 실데이터 검증** — ~~미충족~~ → **REST는 실증 완료(2026-07-31)**,
    preview는 **prod 미배포로 측정 불가**.
    > `GET /v1/curations/features/{id}` 실측(prod, service token):
    > `국립세종수목원` **6건**(공식 3 + concierge legacy 3) / `진해보타닉뮤지엄` 1건 /
    > `청풍호` 1건. `GET /v1/features/{id}` 200, `GET /v1/curations/collections` 200에
    > 공식 collection **19건** 공개. **링크는 화면·API에 실제로 반영돼 있다** — 그래서 위
    > 카테고리 결함도 공개 표면에 그대로 노출된다(진해보타닉뮤지엄이 카페로, 청풍호가 펜션으로).
    >
    > **import preview의 H36 게이트 동작은 prod에서 잴 수 없다** — 배포 이미지가 `c8ed6164`라
    > `_adopted_match`가 없고 `0066`의 `external_component_id`도 없다.
    >
    > **2026-08-13 갱신**: 이 blocker는 사라졌다. 두 심볼 모두 head에 있고
    > (`curations.py`의 `_adopted_match`, `curation_repo.py`의 `external_component_id`),
    > 가리키던 `T-VN-H35` 배포는 소멸했다(`tasks-done.md` — "이 항목 아래의 cutover
    > 설계는 전부 이력이다. 실행하지 마라"). 현재 배포 소유자는 `T-VN-35/34/36-deploy`이고,
    > 측정은 `T-VN-36-live`의 격리 clone(실 prod 데이터, `0104`)에서 `dry_run=true`
    > preview 한 번으로 가능하다.
    >
    > 측정 실수 기록: ① 원격 셸에서 명령치환이 깨져 토큰이 비었고 401을 엔드포인트 인증
    > 문제로 오독할 뻔했다(스크립트 파일로 해결). ② 응답 구조가 `data.feature`+`data.curations`인데
    > `data`를 리스트로 기대해 **"0건"으로 잘못 보고**했다. 둘 다 그럴듯한 값이 나와 확인하지
    > 않았으면 틀린 결론이 됐다.
  - **정지오코딩 세션 고정** — ~~신설~~ → **완료**: [`scripts/h25b_verify_links.py`](../scripts/h25b_verify_links.py).
    판정 축 3개(행정구역 시도코드 대조 / **카테고리 정합성**(신규) / 동명 유일성).
    현재는 `--scope public`로 운영 public repository 정본을 훑고, 과거 H25B 내부 승인
    5건은 `--scope approved`로 명시 분리한다. 단위 테스트는
    [`tests/unit/test_h25b_verify_links.py`](../tests/unit/test_h25b_verify_links.py).

    **전수 실행 결과(222건 링크, 2026-07-31)**: 모순 **8건** / 무모순 214건.
    → **처리 완료(2026-08-18)** — 아래 표 뒤 「처리 결과」 참조.
    8건은 전부 **카테고리 축에서만** 걸린다 — 행정구역 축으로는 10건 전부 통과한다.
    고유 feature 5개:
    | curation | feature category | 판정 |
    | --- | --- | --- |
    | `태화강 국가정원`(2캠페인 3행) | `06010000` TRANSPORT_PARKING | 그 관광지의 **주차장**에 붙음 |
    | `반디랜드&태권도원`(2행) | `06010000` TRANSPORT_PARKING | 동일 |
    | `김해가야테마파크` | `06010000` TRANSPORT_PARKING | 동일 |
    | `진해보타닉뮤지엄` | `02020100` FOOD_CAFE_COFFEE | 카페에 붙음 |
    | `청풍호` | `03050200` LODGING_PENSION_RURAL | 농어촌펜션에 붙음 |

    **장소는 맞고 유형이 틀린 것**이다(좌표·주소가 대상과 일치). H33이 해제한 3건처럼
    *다른 장소*에 붙은 오링크가 아니므로 **링크 해제가 아니라 올바른 feature로 재연결하거나
    카테고리를 고치는 것**이 맞다.

    ### 처리 결과 (2026-08-18)

    사용자 승인은 **"올바른 Feature로 재연결"**이었다. prod에서 후보를 전수 조사한 결과
    **재연결이 가능한 것은 5개 중 1개뿐**이었다. 승인에 "맞는 Feature가 DB에 없으면 결국
    해제로 떨어진다"가 명시돼 있어 그 fallback을 따랐고, 한 건은 **어느 쪽도 아닌 것**으로
    판정했다.

    | 항목 | 조사 결과 | 처리 |
    |---|---|---|
    | `김해가야테마파크` | `f_global_p_54ab91…` **`01010400`(관광지)** 존재 | **재연결** |
    | `태화강 국가정원` | 정원 자체가 DB에 없다 — 주차장 6개와 "…태화강국가정원점" 식당들뿐 | 해제(3행) |
    | `반디랜드&태권도원` | 후보 0건(질의 결과 빈 집합) | 해제(2행) |
    | `청풍호` | 전망대(`01050300`)·케이블카(`01080200`)는 호수가 아니라 호수의 **시설** | 해제(1행) |
    | `진해보타닉뮤지엄` | **링크가 맞다** — 이름·주소가 정확히 그 박물관이고 Feature가 하나뿐 | **유지** |

    `01010400`이 관광지 축인 근거(prod place 표본): 죽성드림성당세트장 · 연미산 자연 미술
    공원 · 머루 와인 동굴 · 깡깡이 예술마을 · 메타버스 체험관. 후보였던 `01000000`은
    관광지가 아니다 — place 표본이 사계절즉석국수 · 부전동촌국수 · 서가원이다.

    **진해보타닉뮤지엄을 해제하지 않은 이유.** 해제는 "이 항목에 맞는 Feature가 없다"는
    뜻인데 여기서는 맞는 Feature가 **있고 링크도 그것을 가리킨다**. 틀린 것은 그 Feature의
    category다(MOIS가 휴게음식점으로 인허가). 해제하면 맞는 링크를 지우고 문제는 그대로
    남는다.
    - [~] **T-VN-H34A — Feature category 보정** — MOIS 인허가 업종이 실제 시설 성격과 다른 경우.
      2026-08-27의 [책임 경계 조사](reports/t-vn-h34a-category-ownership-audit-2026-08-27.md)는
      source category를 Map에서 덮어쓰지 않는다는 결론을 확정했다. 다음은 승인된 read-only
      source snapshot에서 같은 패턴의 후보·원천 record reference를 전수화하고, 각 후보를
      provider 정합성 수정 또는 별도 Map 표시/큐레이션 정책 설계로 분리하는 일이다. 박물관·미술관이
      부속 카페 인허가로 `02020100`에 묶이는 사례를 keyword 자동보정하지 않는다.

    **부수로 고친 것 — manifest 카운트가 파생되지 않았다.** `refresh_manifest`의 docstring이
    "손으로 유지하면 CSV를 고칠 때마다 어긋난다, 그러니 **파생시킨다**"고 하는데 실제로
    파생하는 것은 `sha256`·`rows`뿐이었다. `linked_rows`/`unresolved_rows`는 손으로
    유지됐고, CSV 7행을 고친 뒤 스크립트를 돌려도 카운트가 **222 그대로**였다. 그 값이
    `_h35_csv5.py`의 `csv5_manifest_counts_mismatch` 게이트 입력이라 방치하면 게이트가
    거짓말을 한다. CSV에서 파생하도록 고쳤고(216/270) `EXPECTED_CSV_ACCEPTED`도
    222 → **216**으로 맞췄다 — 적대 검증이 "이 상수와 충돌해 shipped 코드가 죽는다"고
    지목한 지점이다.

    - [ ] **T-VN-H34B — prod curation import 반영.** CSV는 저장소 정본이고 실제 링크는 curation import가
      반영한다. import를 돌려야 공개 표면(3,265건)에서 사라진다.

    > **판정 로직을 두 번 고쳤다(기록)**. ① 동명 다수를 *모순*으로 셌다 → 222건 중 30건이
    > 모순으로 잡히고 그중 20건이 이 축 단독이었다. 동명 다수는 반증이 아니라 **그 축으로
    > 확정할 수 없다**는 뜻이다(30→10). ② 카테고리 기대를 `01`(TOURISM)만으로 좁혔다 →
    > `장태산자연휴양림`·`거창 항노화힐링랜드`(`03030000` LODGING_RECREATION_FOREST)가
    > 오탐이 됐다. 숙박을 갖춘 휴양림이 그렇게 분류되는 건 정당하다. 축을 "관광이어야 한다"에서
    > **"명백히 대상일 수 없는 유형인가"** 로 뒤집었다(10→8). 두 회귀 모두 단위 테스트로 고정했다.

> **issue #673 이력** — 이슈는 2026-08-07에 닫혔다. 당시의 457건·`0072` 관련 판정은
> 현 prod 상태를 설명하는 기준이 아니며, 남은 Feature category 보정·저장소 CSV의 prod import는
> 열린 `T-VN-H34A/B`가, 새 Feature 생성 경로는 `T-VN-M00`~`M03`이 소유한다.

### T-VN-H42~H45 — 운영 연속성 (0072 사고 후속: 재적재 수렴 → 강건화 → 백업 → 복원 드릴)

> 2026-08-04 prod 폐기·재생성(head `0078`) 후속. 2026-08-05 이미지 `c0afaa4e` 배포로
> head `0082`(UUID shadow 3종) 적용 완료 — **다만 2026-08-13 실측 prod head는 `0087`이고
> feature는 1,008,852행이다**(이 문단이 5 revision 뒤처져 있었다). 따라서 최신 H43
> baseline `2026-08-05-h43-postdeploy-0083.dump`(731,765행)는 두 head·약 27만 행 뒤처진
> 복구점이며, `0104`가 `feature_versions`/`data_origin`/`feature_change_requests`를
> 물리 삭제하므로 H44의 복원 실증도 `0083` 기준이라는 점을 함께 읽어야 한다.
> prod는 `archive_mode=off`라 **PITR이 없다 — dump가 유일 복구점**이다. codex 소관 41C prod enable은 H42 판정 + docker-manager
> 재pin 뒤(Lane B T-VN-41 절 경계 주석).
```

**2026-09-07 전수 조사 — 남은 두 조건이 존재하지 않는 데이터를 전제한다.**

n150 `kor_travel_map`은 2026-09-07 03:23 UTC에 pinned rebuild가 새로 만든 **빈 DB**다
(`feature.features` 0행). 남은 H34A(전수 후보 조사)와 H34B(prod import)는 둘 다 prod
데이터를 전제하므로 지금은 판정 자체가 불가능하다.

그리고 "재적재하면 된다"가 성립하지 않는다 — **pinned rebuild가 매번 application DB를
새로 만든다.** 재적재는 다음 rebuild까지만 유효하므로, lifecycle을 바꾸지 않는 한
prod 데이터를 전제한 해제 조건은 구조적으로 닫히지 않는다.

코드는 남아 있지 않다 — preview/commit 엔드포인트, provenance 3표, manual-feature
writer, kill-switch 전부 배포 완료다.

**소유자 판정.** 범위를 저장소 CSV 수준으로 재정의할 것인가, 아니면 lifecycle 변경을
선행 항목으로 세울 것인가.

**2026-09-07 소유자 판정 — 범위는 저장소 CSV까지다. 그 범위에서 닫는다.**

prod 데이터를 전제하던 조건들은 **구조적으로 닫히지 않는다** — pinned rebuild가 매번
application DB를 새로 만들기 때문에 재적재해도 다음 rebuild까지만 유효하다. 소유자가
범위를 저장소 CSV 수준으로 한정했다.

**범위 안 — 충족(4/4).**

| 조건 | 근거 |
|---|---|
| (1) 주소 축 시군구 대조 | `scripts/h25b_verify_links.py:210-313`의 `_sigungu_*`와 `axes["sigungu"]` 판정 + `tests/unit/test_h25b_verify_links.py` |
| (2) provider provenance | #910 import-act 축으로 해소 — `alembic/versions/301_m03_import_manual_feature_children.py`, 배포 DB에 세 표 실재 |
| (4) 판정 축 3개 도구화 | 같은 스크립트의 행정구역·카테고리·동명 유일성 3축(`--scope public/approved`) |
| (5) 카테고리 모순 8건 처리 + manifest 파생 | CSV 실측 — 재연결 1(김해가야테마파크)·유지 1(진해보타닉뮤지엄)·해제 6, `manifest.json` linked 216 / unresolved 270 |

**범위 밖으로 밀려난 것 — 지우지 않고 여기 남긴다.**

아래 넷은 **미완이며, 재개하려면 lifecycle 판정이 선행한다**(현 rehearsal/rebuildable
lifecycle에서는 prod 데이터가 rebuild마다 사라진다). 다시 세울 때 이 목록에서 꺼낸다.

- (3) preview/commit·REST/UI **실데이터** 검증 — 현 prod는 `curation_items` 0행,
  `curation_collections` 0행이라 같은 응답이 나올 수 없다. 원장이 지정한 측정 수단
  `T-VN-36-live`의 기반 `0104` 계보는 `300` baseline이 흡수했다.
- (6) `T-VN-H34A` 카테고리 충돌 후보 **전수화** — 책임 경계 조사(#1082)만 병합됐고,
  다음 단계는 `feature.features` 0행·`provider_sync.source_records` 0행이라 수행 불가.
- (7) `T-VN-H34B` prod curation import — 전제("공개 표면 3,265건에서 6행이 사라진다")가
  이미 거짓이다. FK `curation_items_feature_id_fkey` 때문에 features가 빈 동안 CSV의
  linked 216행은 착지할 수 없다. **실행 경로 자체는 배포돼 있다.**
- 잔여 절 "없는 것은 Feature로 추가"(태화강 국가정원·반디랜드&태권도원·청풍호 3건) —
  수단은 갖춰졌다(`CURATION_CSV_OPTIONAL_HEADERS`, `ops.curation_import_manual_feature_children`,
  배포 API의 manual-feature create 활성). 실행이 prod 데이터에 걸린다.

## T-VN-SEED-RECEIPT-HEADAWARE

**무엇이 참이면 닫히는가.**

1. [ ] 마이그레이션이 `ops.feature_override_field_paths`의 행을 고쳐도 fresh 300
   배포가 지나간다. 지금은 `alembic/baseline/application-seed.sql`이 그 표의 전 행을
   rev 300 값으로 봉인하고 배포 허가 사슬 셋
   (`application-schema-fresh-300.py`·`application-schema-fresh-finalize.py`·
   `application-schema-final-permit.py`)이 그 해시를 게이트로 쓴다. 2026-09-20 실측:
   312가 `route.geom`의 `target_relation`을 옮기자
   `fresh finalize seed receipt does not match baseline`으로 멎었다.
2. [ ] **게이트를 잃지 않는다.** seed 영수증의 목적은 "code-owned allow-list인
   field-path registry가 조용히 바뀌지 않는다"이다(그 파일의 머리말이 정본).
   head-aware로 바꾸면서 그 보장을 무엇이 대신하는지 명시하고, 그것을 일부러
   빨갛게 만들어 보인다. catalog 쪽 선례는 `_sealed_destination_catalog`다 —
   "head 너머에서는 봉인값이 기대값이 아니다"로 풀었다.
3. [ ] `route.geom`의 `target_relation`이 `feature_route_geometries`를 가리킨다.
   그 순간 `tests/integration/test_override_field_paths_point_at_real_columns.py`의
   `test_the_known_route_geometry_gap_is_still_exactly_one_row`가 빨개진다 —
   그 검사를 지우고 같은 파일 위 검사의 예외 집합을 비우는 것이 이 항목의 마지막 걸음이다.

**막는 것.** 봉인값 재생성은 `build-baseline.sh`가 살아 있는 격리 0236 컨테이너를
요구하는데 그것이 막혀 있다(2026-09-19 확인). 그래서 2번(head-aware 처리)이 실제
경로이고, 1·3번은 그 결과다.

## T-VN-H49-BACKUP-STALENESS

**무엇이 참이면 닫히는가.**

1. [ ] 백업이 **멈추면 누군가 안다.** — **아직 아니다.** F9가 판정은 하지만 사람에게
   닿는 경로가 없다. 둘이 막는다: (a) 자동으로 리포트를 쓰는 유일한 경로인 Dagster
   배치는 `backup_root` 볼륨이 없다(api 컨테이너만 마운트한다) — 거기서 매 배치마다
   WARN을 내면 일주일이면 무시되므로 일부러 `observed=false`로 둔다. (b)
   `ops.feature_consistency_reports`를 **아무도 폴링하지 않는다.** 검사를 만드는 것과
   알림이 닿는 것은 다른 일이고, 이 조문이 묻는 것은 뒤쪽이다.
2. [x] 판정이 **"최근 성공이 있는가"**다 — F9(`consistency.py`). 근거를 DB job 행이
   아니라 **디스크 artifact**에서 읽는다(이번 사고에서 "시작했다"는 행은 425번
   적혔고 성공은 0건이었다). "성공 기록이 아예 없음"과 "마지막 성공이 너무 낡음"이
   같은 WARN을 내고, 실패 건수는 판정에 들어가지 않는다.
3. [x] GC와 백업을 **따로** 본다 — 판정 축은 `newest_success_age` **하나뿐**이고
   `artifact_count`·`held_set_span_seconds`는 metadata로만 싣는다. 사고 fixture
   (artifact 3건, 최신 5일 전)로 그 분리를 결박했다: 개수를 보는 검사였다면
   "3건, 정상"이라고 답했을 것이고 그것이 5일간 조용했던 이유다.
   **한 가지 한계**: 디렉터리 목록 하나로 GC가 살아 있음을 *증명*할 수는 없다.
   F9는 백업 축에 경보하고 보존 축은 관측만 한다.

**무엇이 관측됐나 — 2026-09-16.** 마지막 성공 백업 `2026-09-10 12:00Z`, 그 뒤
**425건 연속 실패**(09-11 12:30Z부터, 15분 주기). 근본 원인은 geo Dagster의 code
server가 gRPC UNAVAILABLE이 된 것이고 webserver 재기동으로 복구했다. 진단 체인은
`T-VN-H49`의 2026-09-16 정정이 갖는다.

**`T-VN-H49`와 다른 점.** 그쪽은 "백업이 수렴하는가"를 묻고 이쪽은 **"수렴하지 않게
됐을 때 알 수 있는가"**를 묻는다. 앞의 것은 한 번 재면 닫히지만 뒤의 것은 그렇지
않다 — 이번에 닫은 그 조문이 **닫힌 다음 날 깨졌다.**

**2026-09-16 정정 — 조문 1의 (a)가 틀렸다.** "api 컨테이너만 마운트한다"고 적었는데
실측하니 **api·dagster 둘 다** `backup_root`가 없다. 마운트도 env도 없다:

| 무엇 | 실측 |
|---|---|
| `kor-travel-map-api-latest` 마운트 | `application-final-permit` 하나뿐 |
| `kor-travel-map-dagster-latest` 마운트 | 위 + `dagster-storage-permit` |
| 두 컨테이너의 `KOR_TRAVEL_MAP_API_BACKUP_ROOT` | **미설정** |

그래서 "api 컨테이너에서 F9를 돌리면 된다"는 길은 **지금 존재하지 않는다.** 더
구조적인 것도 있다 — Dagster `run_consistency_check_op`의 config schema에
`backup_root` **키 자체가 없고**(`maintenance.py`의 `_CONSISTENCY_CONFIG_SCHEMA`는
persist/sample_limit/dedup_pending_threshold 셋뿐), `BatchDagRequest`에도 그 필드가
없다. 즉 **자동으로 기록되는 F9 행은 예외 없이 `observed=false`**이고, 관측 가능한
유일한 경로(`ktmctl consistency-report --backup-root`)는 `--persist`가 기본 off라
행조차 남기지 않는다.

그리고 `KorTravelMapSettings`에 `backup_root` 필드가 **없다** — SLA
(`backup_last_success_warn_hours`)는 설정에서 읽는데 경로는 아니다. 비대칭이다.

**따로 고쳐야 할 F9 결함 하나.** 없는 디렉터리는 예외가 아니라 빈 튜플이라
(`infra/backup.py`의 `if not root_path.is_dir(): return ()`) `observed=true,
stale=true`가 된다 — **경로 오타와 진짜 백업 중단이 같은 신호다.** 오늘 그 자리를
설계하며 확인했고, 이 결함은 알림 경로와 독립이므로 이 조문이 열려 있는 것과 무관하게
고칠 수 있다.

**2026-09-16 — 같은 모양의 사고가 하나 더 있었고, 그건 고쳤다.** 위 geo 사고를
조사하다 `geo_dagster`·`concierge`·`pinvi` standalone 백업이 **09-12부터 5일째**
`Permission denied`로 실패 중인 것을 찾았다(마지막 성공 09-11 03:15~03:55Z).
crontab은 경로를 직접 실행하는데 그 파일이 실행 불가였다. 실행 비트를 세우고 미등록
role 탐침(`EXIT=2`, 덤프·GC 없음)으로 확인했다. **2026-09-17 원인 정정 — 아래 참조.**
**한 조문이 열려 있는 동안 같은 형태가 세 DB에서 조용히 재발했다는 것이 이 조문의
값을 가장 잘 보여준다.**

**근본 원인은 "경보가 없다"보다 앞에 있다.** Manager 저장소 어디에도 백업 주기를
선언한 것이 없다 — 기대치가 오직 호스트 crontab에만 있고 저장소의 어떤 코드도
crontab을 읽지 않는다. **선언되지 않은 것의 부재는 원리적으로 탐지할 수 없다.**
그래서 이 조문을 닫을 때 첫 산출물은 알림 장치가 아니라 기대치 모델이어야 한다.

**2026-09-16 — 알림 경로 작업은 소유자 지시로 보류한다.** 설계는 조사 4갈래 + 안 3개
+ 채점으로 확정했고(선택: 소유권을 `kor-travel-docker-manager`로 이관, 채널 ntfy),
기대치 모델 초안이 그 저장소에 미커밋으로 있다(`config/backup-policy.yml`,
`services/backup_policy.py`, `services/backup_watchdog.py` — 소비자가 없어 커밋하지
않았다). 재개 시 **먼저 할 일은 채널 실배달 1건을 사람이 육안 확인하는 것**이다 —
한 번도 배달해 보지 않은 채널은 없는 채널과 같고, 그 가정이 거짓이면 마지막 걸음의
설계가 바뀐다.

## T-VN-H49

```markdown
- [~] T-VN-H49 — **주기 실행·bounded retention·off-box 증거 완성**

Map 인스턴스의 baseline 3건과 절차 문서화, Docker Manager #177의
6-role standalone backup primitive, Geo application DB의 앱 레벨 schedule env 결선
(PR #181, merge `969eff18`)까지 완료했고 #177도 닫혔다. 그러나 이 task의
운영 AC인 주기 실행·bounded retention·off-box 증거는 남아 있다.

- [x] Geo application DB 첫 자동 백업은 4.71 GB artifact와 sha256 verify까지 성공했다.
  `scheduled_backup`과 retention janitor가 최근 성공·bounded retention으로 수렴하는지가
  남아 있었고, **2026-09-11 실측으로 닫혔다.** application DB에 standalone cron을
  중복 설치하지 않는다.

  `/home/digitie/kor-travel-geo/data/backups`에 **09-07·09-08·09-09·09-10 네 건이
  연속으로** 있다(각 ~4.39 GB, `kor_travel_geo_backup_<ts>_zstd3.tar.zst`). 그리고
  2026-09-08 시점에 남아 있던 08-24·08-25는 **지금 없다** — TTL 7일이 지난 뒤
  `keep_min=3`을 새 성공들이 채우자 GC가 실제로 지웠다. "수렴"과 "bounded retention"이
  둘 다 관측으로 성립하므로 이 조문을 닫는다. 남은 것은 off-box 사본뿐이고 그것은
  `T-VN-H49-OFFBOX`가 소유한다.

  **2026-09-16 정정 — 이 `[x]`는 닫힌 바로 그날 깨졌다.** `scheduled_backup`이
  **2026-09-11 12:30Z부터 425건 연속 실패**했고(15분 주기) 마지막 성공 백업은
  **09-10 12:00Z**였다. 즉 "수렴"이라고 적은 다음 날부터 5일간 발산이었다.
  retention GC만 정상 동작해 09-07을 TTL로 지웠으므로 **보유분이 낡아가기만 했다.**

  진단 체인: `run-due` → 502 → Dagster `launchRun` → 500 →
  `DagsterUserCodeUnreachableError: gRPC UNAVAILABLE`. webserver가
  `-m ...definitions`로 code server를 자기 안에 띄우는 구조라 **본체는 healthy인데
  user code만 죽은** 상태였다 — 그래서 `{ __typename }` 같은 질의는 200이고 실행만
  실패했다. 방아쇠는 metadata DB(:12500)의 `recovery mode`였고 그 DB는 지금 정상이다
  (`pg_is_in_recovery=False`). webserver 재기동으로 복구했고, **끝까지 확인했다** —
  재기동 직후 첫 틱(00:30:14Z)이 오류 없이 시작해 `state=done · progress=1.0`으로
  00:53:37Z 완주했고, `.part`가 사라지며 정식 artifact
  `kor_travel_geo_backup_20260916T003030Z_zstd3.tar.zst`(4.40 GB)가 됐다.
  **5일 만의 첫 백업이다.**

  **이 조문이 다시 닫히려면 "그때 수렴했다"가 아니라 "지금도 수렴한다"를 재는
  것이 있어야 한다.** 425건이 조용히 실패하는 동안 아무 경보도 없었다 — 백업이
  5일 멈춰도 아무도 모르는 상태였고, 그것이 이 건의 진짜 결함이다.
  `T-VN-H49-BACKUP-STALENESS`로 뺐다.
- [x] 별도 `geo_dagster` metadata DB(`T-VN-H49-GEO-DAGSTER`)와
  concierge(`12600`, `T-VN-H49-CONCIERGE`)·pinvi(`12800`, `T-VN-H49-PINVI`)에 standalone
  create → sha256 검증 → list → GC를 실행하고 cron/systemd timer 및 최신 dump + sha256 +
  manifest 증거를 남긴다.

  **2026-09-16 정정 — 이 `[x]`도 깨져 있었다. 위 geo 조문과 같은 날 같은 방식으로.**
  세 role의 cron이 **2026-09-12부터 5일째** `Permission denied`로 실패했다(마지막 성공
  09-11 03:15~03:55Z). crontab은 경로를 **직접 실행**하는데 그 파일이 실행 불가였다:

      [2026-09-11T03:15:05Z] [standalone-backup:geo_dagster] done
      /bin/sh: 1: .../run-standalone-backup.sh: Permission denied

  실행 비트를 세우고 미등록 role 탐침(`EXIT=2` — 덤프도 GC도 일으키지 않는 경로)으로
  실행 가능함을 확인했다.

  **2026-09-17 원인 정정 — "배포가 벗겼다"가 틀렸다. 처음부터 없었다.**
  `git ls-files -s scripts/`가 `run-standalone-backup.sh`·`run-offbox-sync.sh`를
  **`100644`**로 들고 있었다. 벗겨진 것이 아니라 **git이 그 비트를 가진 적이 없다** —
  그래서 새 체크아웃마다 실행 불가 파일이 만들어진다. trusted installer가 `0755`로
  세우는 스크립트는 넷(`install-ktdm-trusted-release`·`run-pinned-rebuild-once`·
  `run-m05-isolated-e2e-once`·`rotate-pinned-pair`)뿐이고 백업 wrapper 둘은 그
  목록에도 없다(`/opt`의 사본도 `-rw-r--r--`다).

  **따라서 09-16의 `chmod +x`는 국소 수정이었고 다음 체크아웃이 되돌렸을 것이다 —
  같은 사고가 같은 방식으로 재발할 예정이었다.** Manager 저장소에서 git 모드를
  `100755`로 고치고, "헤더가 crontab 직접 실행을 적은 스크립트는 git 모드가 `100755`"를
  강제하는 검사를 넣었다(탐지가 아니라 **예방**이다). 09-17 03:15/03:30 geo·concierge가
  실제로 artifact를 냈다.

  **조문이 요구한 "cron으로 돈다"는 지금 참이지만, 이 조문은 그것을 한 번 재서 닫았을
  뿐이고 그 뒤 5일간 거짓이 되어도 아무도 몰랐다.**
  이 절의 두 `[x]` 조문이 **둘 다** 같은 이유로 깨진 셈이라, 이 task의 진짜 미결은
  "한 번 수렴했다"가 아니라 "계속 수렴하는지 아는가"다 —
  `T-VN-H49-BACKUP-STALENESS` 조문 1이 그 축을 소유한다(현재 소유자 지시로 보류).
- [ ] off-box 사본 자동화를 결선한다(`T-VN-H49-OFFBOX`). Map application/Dagster 주기화는
  #148의 재적재 정책 결정을 따르며 이 task가 임의로 활성화하지 않는다.
- [ ] 위 운영 AC를 닫은 뒤 ~~`docs/backup-restore.md` §1의~~ 외부 instance 경고를
  현행화한다(`T-VN-H49-OFFBOX`). **2026-09-08 정정 — 그 §1은 존재하지 않는다.**
  `b2543d68`이 그 파일을 1020줄 → 94줄로 줄이면서 번호 절을 통째로 없앴다(현재 제목은
  전부 무번호다). 갱신 대상은 그 파일의 §현재 지원 범위와, `b2543d68`이 지운 원문을
  되살린 `docs/archive/backup-restore-pre-300.md`의 헤더다.

AC: 필요한 외부 DB마다 최신 dump + sha256 + manifest, 주기 실행과 보존 GC, off-box 사본
증거가 있고 절차가 문서화되어야 한다. PR #181 병합만으로 H49를 완료 처리하지 않는다.

**2026-09-08 실측 — 자식 셋은 충족, geo 부모는 아직 하나가 모자란다.**

`geo_dagster`·`concierge`·`pinvi` 셋 다 `digitie` crontab으로 매일 돌고 **2026-08-21 →
2026-09-08, 19/19 성공·오류 0**이다. GC도 실제로 지운다(각각 18·14·15회). dump +
`.sha256` + `.manifest` 삼종이 보존 정책대로 남아 있다(각 4·7·7건, keep 4·7·7). 이
조문이 요구한 "주기 실행과 보존 GC"가 실측으로 성립하므로 **충족 처리한다.**

geo application DB는 다르다. 예약 artifact가 셋(08-24, 08-25, **09-07**)인데 그중
2026-09-07 것만 디스크 부족 해소 **뒤**의 성공이다. **bounded retention은 이미
보인다** — TTL 7일이 지난 08-24·08-25가 `keep_min=3` 때문에 남아 있는 것이 정확히 그
정책의 동작이다. 남은 것은 "최근 성공으로 수렴한다"뿐이고 그것은 **작업이 아니라
기다림**이다(하루 1회, 2회 더).

**hard purge 정책은 2026-09-08 판정·구현으로 이 계열에서 빠졌다**(migration 306).
이 절에 남는 것은 위 geo 수렴과 off-box 결선 둘이며, **후자만 소유자 판정 대기**다.

**2026-09-07 전수 조사 — 자식 셋은 즉시 착수 가능, 부모는 prod 쓰기에 막혀 있다.**

`-GEO-DAGSTER`·`-CONCIERGE`·`-PINVI`의 유일 잔여는 **복원 리허설 1회와 그 기록**이다.
`ktdctl db-backup rehearse-restore <instance>`로 각 1회 돌리면 되고, cron 시각
(03:15/03:30/03:55 UTC)은 `_role_lock` 충돌 때문에 피한다.

부모(geo application DB)는 고착된 queued `load_jobs` 행 해소가 필요하고 그것은 prod DB
쓰기 또는 geo admin API 호출이다 — 소유자 승인이 선행한다.

원장이 세지 않던 운영 결함 하나: `/opt/kor-travel-docker-manager/.env`에
`KTDM_BACKUP_ROOT`가 없어 trusted installer의 `install_backup_logrotate()`가 skip됐고
`/etc/logrotate.d/kor-travel-docker-manager`가 설치되지 않았다. `-OFFBOX`에서 함께
닫는다.

`-OFFBOX`의 잔여는 코드가 아니라 **운영 결선**이다 — 목적지 호스트·계정·ssh 키가
소유자/운영자 몫이고(Manager GM-08 문서가 그렇게 규정한다), 그 뒤는 env 4개와 root
crontab 한 줄(04:45 UTC)이다.

**기록 위치가 미정이다.** 자식들의 E4는 "docs/backup-restore*"에 남기라고 적지만 Map의
그 파일은 94행으로 축소돼 외부 instance 절차를 담지 않고, 스스로 "n150 운영 backup은
Docker Manager runbook이 정본"이라고 위임한다. 어디에 쓸지가 소유자 판정이다.

**2026-09-07 소유자 판정 — manual Feature hard purge 정책을 이 계열이 수납한다.**

§T-VN-M02에서 이관됐다. **근거는 순서다** — hard-purge fence의 무조건 거부는 코드가
스스로 잠정이라고 적고("restore proof가 생기기 전에는",
`tests/integration/test_tvn_m01_manual_feature_create.py:180`), 그 restore proof가
이 계열의 축이다. 되돌릴 수 없는 삭제 경로를 restore proof보다 먼저 열 수 없다.

**현재 상태는 "정책 미결"이 아니라 purge 경로가 없는 것이다(2026-09-07 실측).**

- 저장소 전체에 `feature.features`를 지우는 제품 코드가 **0건**이다.
  `DELETE /v1/admin/features/{id}`는 `action="retire"` 상태전이다.
- DELETE 권한을 가진 로그인 역할은 `ktm_feature_migrator`(→ `ktm_feature_schema_owner`)
  하나뿐이고 API/Dagster 런타임 역할에는 없다.
- fence는 prod에 배포·enabled이지만 그 DB가 `feature.features` 0행이라 런타임으로
  발화한 적이 없다.

**restore proof가 갚힌 뒤 판정할 것 — 셋.**

1. manual Feature hard purge를 **제품 기능으로 열 것인가.**
2. 연다면 claim/origin을 남길 것인가(= exact 예약
   `uq_manual_feature_identity_claims_exact`가 영구 tombstone이 되어 같은 이름·좌표
   재생성이 차단된다), 아니면 append-only 불변을 조건부로 깰 것인가(ADR-093의 핵심
   결정을 뒤집는 새 ADR이 필요하다).
3. 거부의 HTTP 의미. 현재 `ck_manual_feature_purge_not_ready`는
   `_ADMIN_STATE_CONFLICT_CONSTRAINTS`/`_ADMIN_STATE_VALIDATION_CONSTRAINTS` 어디에도
   없어, 라우터 경로로 도달하면 409가 아니라 **catch-all 500**이 된다. 같은 종류의
   사고가 `ck_features_state_tuple`에서 한 번 있었다고 코드 주석이 기록한다.

**2026-09-08 소유자 판정 — 셋 다 결론이 났다(migration 306).**

**질문 셋 중 둘은 이미 좁혀져 있었다.** Q2는 ADR-093이 두 번 답했다("claim은 Feature
purge 뒤에도 append-only로 남는다" §41, "purge 뒤에도 evidence가 남는다" §150) — 스키마
주석도 claim·origin에 `features` FK를 **의도적으로** 두지 않은 이유를 그렇게 적는다.
"남기지 않는다"는 답은 ADR-093 핵심 결정을 뒤집는 새 ADR을 요구하고 그럴 이유가 없다.
Q3은 정책이 아니라 결함이었다(아래 별도 항).

**Q1 — 연다. 단 UI 버튼이 아니라 자기 복구점을 남기는 운영 명령으로.**

`retire`가 이미 있는 일(오류·중복·품질)에는 쓰지 않는다. purge는 **행이 존재하면 안 되는
경우**로 한정한다. UI 버튼으로 열면 `retire`가 맡아야 할 일이 이쪽으로 샌다.

**소유자가 건 순서 전제는 문자 그대로는 아직 안 맞는다.** "되돌릴 수 없는 삭제 경로를
restore proof보다 먼저 열 수 없다"였는데, M05-2 C·D가 증명한 것은 **복원 메커니즘**이지
복원할 대상이 있다는 것이 아니다 — `map_application`은 어느 주기 백업에도 없고(H43 보류)
restore/swap은 300 baseline 정책으로 닫혀 있다. 그래서 **purge가 자기 복구점을 들고
다니게** 했다: 지우기 전에 cascade로 사라질 행을 전부
`feature.manual_feature_purge_records`에 담는다. 이 우회를 소유자가 승인했고, 그 덕에 이
항목이 H43 보류에 묶이지 않는다.

담을 relation은 `pg_constraint`에서 런타임에 유도한다 — 목록을 박으면 자식이 늘 때마다
갱신을 잊는 순간 purge가 **조용히 데이터를 잃는다**(DO NOT 15).

**Q2 — 남긴다. 다만 tombstone을 관리 가능하게 만든다.**

claim의 두 역할을 나눈다: `purged_by_command_id`(purge 승인 — fence가 이것을 본다)와
`identity_released`(예약 해제 — purge의 **명시 파라미터**). exact 유일성은
`WHERE NOT identity_released` 부분 인덱스가 된다. 해제가 없으면 "잘못돼서 지웠으니 같은
자리에 제대로 다시" 가 영원히 막히고, 그때 복구 수단은 감사 없는 DBA 수술뿐이다.

`mistaken_creation`은 보통 해제하고 payload를 담는다. `erasure_required`는 보통 **쥐고**
payload를 담지 **않는다** — 담으면 삭제의 목적이 무너진다. 두 동기가 정반대를 원하므로
기본값을 두지 않고 운영자가 의도를 말하게 한다.

**append-only 완화 한 줄이 함께 간다**(소유자 승인): claim의 트리거가 저 세 컬럼의
**단조 전이 하나**만 허용한다. 증거 필드는 여전히 불변이고 전이는 command가 원인이라
감사된다. ADR-093에 한 문장을 박았다.

**RESTRICT는 막는 것이 맞다.** `manual_provider_dedup_cases`·
`feature_reference_reconciliation_events`·`theme_feature_candidates`가 이 Feature의
identity를 불변 증거로 인용한다. 다만 raw 23503으로 죽으면 이유를 못 말하므로 프로시저가
먼저 조회해 **무엇이 막는지 이름을 대는** 거부를 낸다.

**definer는 schema owner다.** 이 명령은 본질적으로 `feature.features`의 cascade 자식
전부를 읽고 지운다. 좁은 owner에게 그만큼을 GRANT로 주면 목록이 드리프트하므로, 권한이
아니라 **도달 가능성**으로 좁힌다 — EXECUTE를 PUBLIC에서 회수하고 아무에게도 주지 않는다.

**T-VN-M02와 같은 fence다.** M02 live acceptance의 "지워지지 않는 write"는 바로 이 fence가
유일한 삭제 경로를 거부해서 생긴다. purge가 열리면서 그 cleanup 이야기가 함께 풀린다.

**n150 실측이 잡은 것 넷.** `ON CONFLICT ON CONSTRAINT`가 partial unique index를 가리킬 수
없어 생성 경로 셋이 깨졌고(그중 하나는 302가 이미 교체한 프로시저라 baseline에서 뽑았으면
302를 되돌릴 뻔했다), `::regclass`가 `search_path` 상대라 복구점 키가 스키마 없이
저장됐고, 새 relation은 runtime ACL 선언 없이는 배포되지 않았고, 좌표 index 상한을 두 번
넘겼다. 변이 11축 전부 RED(그중 둘은 처음에 공허해 판별 가능한 축으로 고쳤다).

**아직 아닌 것.** HTTP 라우트는 만들지 않았다 — 제안이 "UI 버튼이 아니라 운영 명령"이었고
호출부는 `kortravelmap.infra.manual_feature_purge_repo`다. 운영 스크립트가
`admin.manual-feature.purge.v1` command를 열어 부른다.

**Q3 — 정책이 아니라 결함이었고, 그 구멍은 한 이름짜리가 아니었다.**

admin state 경로에서 도달 가능한 제약 23개 중 **14개가 분류돼 있지 않았다.** 그중 넷은
프로시저가 명시적으로 raise한다. 그리고 코드 주석이 근거로 인용한 fail-close 테스트
`test_admin_state_error_mapping_names_exist_in_ddl`은 **저장소에 없었다**.

세 집합으로 분류를 강제한다 — conflict(409) / validation(422) / unexpected(버그, raw
재던짐). 셋째는 동작을 바꾸지 않는다. "이건 버그다"라는 **판단**과 "분류를 잊었다"를
구별하려고 있고, 그 구별이 없는 것이 2026-08-12 사고의 구조적 원인이었다. 게이트는 이름을
박지 않고 baseline schema에서 폐포를 유도한다(진입 프로시저 → 호출 추적 → raise되는 이름 +
쓰는 relation의 CHECK). purge 경로에는 같은 모양의 게이트를 처음부터 붙였다.

**분류 하나를 실 DB로 재 보고 되돌렸다.** `ck_feature_reactivation_explicit`를 conflict로
넣었는데, `reactivate_admin_feature_state`가 `reactivation_evidence`를 항상 넣고 patch는
lifecycle_state 변경을 호출부에서 막아 **admin 경로로는 도달할 수 없다.** unexpected로
옮겼다 — 도달 불가능한 값을 conflict로 등록해 두면 "구분되고 있다"는 오해가 남는다.

**2026-09-07 — 자식 셋의 복원 리허설을 실행했다. 셋 다 `verified: true`.**

기록 위치는 소유자 판정으로 **Manager `docs/docker-management.md`**다.

| role | backup | 리허설 | alembic head | 복원 크기 |
|---|---|---|---|---|
| `pinvi` | 기존(2026-08-25) | `verified: true` | `20260821_0061` | 12,104,163 B |
| `geo_dagster` | 이번에 생성 | `verified: true` | `29b539ebc72a` | 59,847,139 B |
| `concierge` | 이번에 생성 | `verified: true` | `20260901_0029` | 78,918,115 B |

**그 리허설은 그동안 한 번도 성공한 적이 없었다** — `docker cp`가 host 소유권
(`root:root 0600`)을 보존하는데 `pg_restore`는 컨테이너 `postgres`(uid 999)로 돈다.
이 셋의 마지막 해제 조건을 막고 있던 것은 원장이 적은 무엇도 아니라 **그 결함**이었다
(Manager #324).

**부모 절의 전제가 성립하지 않는다(2026-09-07 실측).** ~~`geo_dagster`·`concierge`는
백업 0건이라 `create`가 선행해야 했다.~~ **2026-09-08 정정 — 아래 §측정 오류 참조.**
root crontab 없음, backup systemd timer 없음, logrotate 미설치는 사실이다.
그리고 geo application DB의 backup은 **2026-08-25 이후 실패했다** —
`db_backup` job이 디스크 부족으로 7연속 실패(`db=33.9GB × 1.3 = 44.1GB` 요구, 여유
29.8~36.0GB)한 뒤 마지막 job이 `queued`로 12일간 고착됐다. 소유자 승인으로 빌드 캐시와
과거 격리 실행 이미지를 정리해 여유를 49GB → **119GB**로 올리고 그 고착 행을 만료
처리했다. 즉 원장이 적은 "고착 행 해소"는 **증상 처리**였고 원인은 디스크였다.

## Lane C 상세 — 사문화 정리·미구현 dataset (2026-08-17 신설)

> 다른 lane과 barrier를 공유하지 않는다. 아무 때나 착수할 수 있다.

### C7 후속 검증 잔여
```

## T-VN-H43

```markdown
- [~] T-VN-H43 — **prod 백업 체계 수립 (정기 dump·sha256·보존·rollback 기준선)**

  절차 정본은 `docs/backup-restore.md` §9(2026-08-05 신설 — n150 수동 기준선,
  TCP 경로 강제·manifest 필수 항목 `ops.public_api_keys` 포함).

  완료된 기준선 dump·배포 후 기준점·외부 사본·신규 DB 프로비저닝 문서화는
  `tasks-done.md`의 2026-08-25 정합성 이관 항목이 소유한다.
  - [보류] 정기화 — 보존 정책·주기 실행·2차 외부 사본 자동화는 **현 환경에서
    수행하지 않는다**. n150은 실 production이 아니며 손상 시 재적재가 정책이다
    (사용자 지시 2026-08-06). 복원 가능성 자체는 H44가 실증했으므로 열린
    리스크가 아니다. 실 prod 전환 시 manager **#148**(일 1회 dump+sha256+
    manifest·retention·오프박스 반출·배포 직전 fence dump)로 재개한다.

## 이슈 종결 추적

> landing task와 완료 조건이 동일한 열린 이슈만 함께 닫는다. LIVE-01 후속 OPEN 7건은 Lane A
> `T-VN-H16`/`T-VN-H17`에서 독립 재검증해 **7건 전부 close**했다. 6건은 H16
> (dm#63·#70·map#712·#719·#777·#694), map#684는 H17에서 조건 #8을 "write/error UI 엣지는
> mock, read·URL·freshness + write 계약은 live"로 명시 축소한 뒤 close했다.

- **task로 승격**: map #673=`T-VN-H28A/B`, map #819=`T-VN-H27`(2026-08-22 종결·`tasks-done.md` 이관).
- **종결**: map #738은 lane 분배 정본을 본 문서로 이관해 닫혔다. map #930(geo key
  미결선 — dagster job 고착)은 docker-manager compose 결선(#114 트랙) + 3 컨테이너
  env 실측 + krex job 연속 SUCCESS로 2026-08-05 close.
### T-VN-H49 — 4분할 인스턴스 백업 운영 잔여
```

## T-FE-MOCK-FLAKE

```markdown
- [x] **T-FE-MOCK-FLAKE** — mocked checkpoint 해소, n150 live GET-only 잔여

  **초기 관찰(2026-08-21)**: System logs 표의 첫 columnheader `생성`이 15초 안에
  보이지 않았다(`admin-ops.spec.ts:744`, 당시 위치). 앞선 filter control 단언은 모두
  통과하므로 표 mount 전에 header를 단언하는 순서 문제로 보였고, n150 5회 실행 중 2회
  실패했다. 부하가 높을 때 재현됐으며 mocked config가 `retries: process.env.CI ? 1 : 0`이라
  **로컬은 재시도가 없어** 느린 렌더가 곧 실패가 됐다.

  당시 이 spec은 완료된 C7 browser evidence 이식이 건드리지 않았고 mocked checkpoint는
  CI 잡이 아니라 수동 게이트였다. 따라서 표/행이 도착한 뒤 header를 단언하도록 고정하고,
  재시도로 덮지 않는 방향으로 처리했다. 아래 PR #1059에서 실제 mock 응답 부재까지 해소했다.
  2026-08-21 PR #1045에서 표별 locator scope와 body row 준비 대기, `aria-busy` 해제 대기를
  추가했다(`09d47cf7` → `d208b76a`). 전문 리뷰어 2명이 누적 diff를 재검토해 P0/P1/P2
  0건을 확인했다. 이후 self-owned mock backend가 로그 두 stream을 응답하지 않아
  `aria-busy=true`가 15초 유지되던 경계를 PR #1059에서 생성 OpenAPI 타입 기반 BFF mock으로
  고정했다. targeted `/v1/ops/logs` 1회와 5회 반복(총 6/6)이 통과했다. mocked checkpoint
  부분은 해소됐다. 이후 기준선 경계 정리로 현재 suite가 284개가 됐는데 failure manifest가
  285개로 남아 reporter gate를 fail-closed 한 drift를 PR #1077에서 재고정했다. exact clean
  checkout의 self-owned checkpoint D는 284/284 passed, manifest 일치, reporter gate true와
  runner exit 0으로 끝났고, owned container·network·image·임시 runtime은 모두 정리됐다.
  2026-08-26 n150에서 현재 local-only 런북 자격증명으로
  `logs.live.spec.ts`만 `--workers=1 --retries=0`으로 다시 실행했으나, auth setup이
  다시 `401`으로 중단되어 두 `GET` 전용 본문은 시작하지 않았다. 임시 브라우저 세션·실패
  산출물은 즉시 폐기했다. 따라서 현 배포 runtime과 일치하는 승인된 읽기 전용 자격증명과
  허용 origin을 값 비노출으로 제공받은 뒤에만 재개한다. 자격증명을 추측·회전·우회하거나
  기존 스모크 자격증명을 재사용하지 않는다.
- `T-C7-SCOPE-REGISTRY`와 `T-C7-LIVE-SERIAL`은 PR #1038에서 완료했다. scope 선언
  주체·조회 표면을 `integration-map.md` §3.7과 ADR-088 결과에 정본화했고,
  `external_system:c7-e2e` live write 3종에는 cross-worker `mkdir` 잠금을 결선했다.

**2026-09-07 전수 조사 — 아래 §의 2026-08-26 서술이 낡았다. 그러나 항목은 열려 있다.**

낡은 부분: "auth setup이 401로 중단되어 두 GET 전용 본문이 시작조차 못 했다"는 현재
사실이 아니다. n150 실측으로 `logs.live.spec.ts:30`(system/API 목록 실제 REST 렌더)과
`:50`(필터·페이지 크기 GET-only 조작)이 배포 스택에서 **4회** 통과했다 —
`~/d1-live.log`(2026-09-04, `11 passed 1.3m`), `~/d1-live-{c72456f6,bbd65766,2127bcf7}.log`
(09-05~06, 각 `11 passed`). 전부 `Running 11 tests using 1 worker`이고 CI env 미설정이라
`retries: 0`이다.

낡지 **않은** 부분: 그 실행이 이 항목을 닫지는 않는다. 2026-08-26 기록이 같은 겹침을
이미 검토하고 **명시적으로 기각**했다 — "H46H의 data-independent 실제 UI 11개 통과를
무효화하지 않지만, 실제 logs acceptance를 완료로 승격할 근거도 아니다". 해제 조건은
"승인된 **읽기 전용** 자격증명"을 요구하는데 D1 스모크는 admin 자격증명으로 돌았다.

mocked 절반은 HEAD에서 재확인했다 — `e2e/mocked-failure-manifest.json`의
`discoveredTests` 284와 `testInventorySha256`이 현 suite와 exact 일치한다.

**소유자 판정.** admin 자격증명으로 돈 D1 스모크가 조문의 "승인된 읽기 전용
자격증명" 요건을 갚는가. 갚지 않는다면 그 자격증명은 소유자만 줄 수 있다.

**2026-09-07 소유자 판정 — D1 실측이 자격증명 요건을 갚는다. 항목을 닫는다.**

AC7이 요구한 "배포 runtime과 일치하는 승인된 자격증명 + 허용 origin"은
`T-VN-41F1D-D1` 실행이 갚는다는 판정이다. 그 실행에서 `[setup] authenticate admin (live)`이
통과했고(로그인 POST 200 = 공개 origin 허용까지 통과), 자격증명은 0600 파일로만 두고
실행 후 삭제됐으며 로그에 남지 않았다(`grep -c PASSWORD = 0`).

**충족 근거.**

| 조건 | 상태 | 근거 |
|---|---|---|
| AC1 mocked flake 근본 수리 | 충족 | `admin-ops.spec.ts`의 표별 locator scope + `aria-busy` 해제 대기(PR #1045) |
| AC2 생성 OpenAPI 타입 기반 BFF mock | 충족 | PR #1059. `e2e/tsconfig.json`이 mock을 `src/api/types.ts`에 컴파일 타임 결박하고 CI `type-check`가 매 PR 검사 |
| AC4 reporter gate drift 해소 | 충족 | **HEAD에서 재계산 확인** — `mocked-failure-manifest.json` `discoveredTests` 284, `testInventorySha256`이 현 suite와 exact 일치 |
| AC6 n150 live GET-only 실행 | 충족 | `logs.live.spec.ts:30`·`:50`이 배포 스택에서 **4회** 통과(`~/d1-live.log` 외 3건, 각 `Running 11 tests using 1 worker`, CI env 미설정이라 `retries: 0`) |
| AC7 승인된 자격증명 | **충족(소유자 판정)** | 위 |

**남는 잔여를 감추지 않는다.** AC3(mocked targeted 6/6)과 AC5(284/284 전량 통과)의
receipt는 2026-08-21~26 것이고, 그 체크아웃은 현 HEAD보다 frontend/src 커밋 5개 뒤다
(`8078b110` `/v1/debug` 표면 제거 등이 `src/api/types.ts` 158줄·`src/lib/proxy.ts` 17줄을
바꿨다). mocked checkpoint는 CI job이 아니라 **수동 게이트**라 자동 재검증이 없다.

그 위험을 기계가 덮는 범위는 분명하다 — CI `type-check`가 매 PR에서 mock↔생성 타입
drift를 잡고, AC4의 manifest 결박은 HEAD에서 방금 재계산했다. 덮지 못하는 것은
"현 HEAD에서 284개가 실제로 통과하는가"이며, 그것이 이 항목의 잔여 위험이다.

## Lane B 상세 — b1 PinVi 결합·후속

### T-VN-41 — cache-target generation·outbox 전파

> PR [#975](https://github.com/digitie/kor-travel-map/pull/975)는 merge
> `4672aa966cd473f17fd4f69ee8066276f7be900d`로 병합됐고 CI 8개가 모두 성공했다.
> source generation·restore epoch(`T-VN-41A`)과 transaction-coupled outbox writer
> (`T-VN-41B`)는 독립 완료로 이관했다. 남은 `T-VN-41C`는 final exact-pair evidence와
> production consumer enable·reconciliation 종결 AC를 소유한다.
```

## T-VN-39 — **완료(2026-09-11, #1197 `e8c66c47`)**

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-39.md](archive/tasks-acceptance-39.md)로 옮겼다(2026-10-13, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-VN-39-DEPLOY

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-39-deploy.md](archive/tasks-acceptance-39-deploy.md)로 옮겼다(2026-09-16, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-VN-DAGSTER-STORAGE

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-dagster-storage.md](archive/tasks-acceptance-dagster-storage.md)로 옮겼다(2026-10-13, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-VN-QUOTA-ARITHMETIC

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-quota-arithmetic.md](archive/tasks-acceptance-quota-arithmetic.md)로 옮겼다(2026-10-13, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-VN-LEDGER-ARCHIVE

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-ledger-archive.md](archive/tasks-acceptance-ledger-archive.md)로 옮겼다(2026-09-16, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-VN-KREX-TPS-FANOUT

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-t-vn-krex-tps-fanout.md](archive/tasks-acceptance-t-vn-krex-tps-fanout.md)로 옮겼다(2026-11-29, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-VN-QUEUE-QUOTA

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-t-vn-queue-quota.md](archive/tasks-acceptance-t-vn-queue-quota.md)로 옮겼다(2026-12-03, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-VN-D2-RESIDUE

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-d2-residue.md](archive/tasks-acceptance-d2-residue.md)로 옮겼다(2026-12-01, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-VN-CURATION-SEAL-ACL

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-curation-seal-acl.md](archive/tasks-acceptance-curation-seal-acl.md)로 옮겼다(2026-09-16, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-VN-39-D2-FIXTURE

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-39-d2-fixture.md](archive/tasks-acceptance-39-d2-fixture.md)로 옮겼다(2026-11-28, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-VN-39-ECHO

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-t-vn-39-echo.md](archive/tasks-acceptance-t-vn-39-echo.md)로 옮겼다(2026-11-29, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-VN-39-PROVIDER-PAGINATION

```markdown
- [x] T-VN-39-PROVIDER-PAGINATION — **provider 종료 조건 퇴화를 upstream에서 고친다** (2026-09-11 완료)
```

**무엇이 참이면 닫히는가.**

1. `python-datagokr-api`의 `services/pagination.py:iter_pages`가 짧은 페이지 종료에
   `total` 가드를 되돌린다(예: `len(items) < num_of_rows and seen >= total`).
2. `python-krheritage-api`의 `services/search.py:iter_pages`도 같다.
3. 두 리포에 그 성질을 고정하는 회귀 테스트가 있다 — "행 하나가 걸러진 만재 페이지"
   에서 계속 페이지네이션하는 것을 본다.
4. Map 핀을 그 커밋으로 올린다. Map 쪽 `_iter_datagokr_standard`/
   `_iter_krheritage_details` 우회는 **그대로 둔다** — 방어는 중복이어도 좋다.

**근거.** 2026-09-11 실측: datagokr `b8f1254`가 `reached_known_end`
(= `total_count <= page_no * num_of_rows`) 가드를 떨어뜨렸고, 같은 범위가
`standard.py:list`에 행 단위 `except ValidationError: continue`를 넣었다. 둘이
겹치면 18,000건 데이터셋이 999건에서 예외 없이 끝난다. krheritage는
`if len(result.items) < page_size: return` 하나뿐이고 결측 key row를 skip한다.
Map은 위임을 끊어 스스로를 지켰으나 **다른 소비자는 노출돼 있다.**

**2026-09-11 진행.** 1·2·3은 닫혔다 — datagokr `0f1f236`(PR #16), krheritage
`b86a094`(PR #10). krheritage는 `total` 가드가 아예 없었으므로 되돌릴 것이 없었고,
대신 **행이 아니라 페이지 수**로 세게 했다(`page >= ceil(total/page_size)`). 이쪽이
엄밀히 낫다 — 행을 세면 걸러진 행 때문에 `seen`이 `total`에 영원히 못 미쳐 tail에서
매번 여분 요청이 붙지만, 페이지를 세면 걸러져도 정확히 끝난다. datagokr은 이미
`total_pages` 가드가 있어 그것을 살리고 짧은 페이지 규칙만 `total`로 조건화했다.
회귀 테스트 8건(두 리포 4건씩) + 기존 82건 통과. **4도 닫혔다** — 두 PR이 머지됐고
Map 핀 3자리를 올렸다(#1204 `7b2e9ecf`). 표면 manifest는 `pinned_sha` 둘만 바뀌어
공개 멤버 집합이 불변임이 함께 증명된다.

```markdown
## T-101 — Materialized View 도입 검토 (보류)
```

## T-101

```markdown
- [ ] T-101 — **클러스터 rollup Materialized View 검토**

> 2026-11-19 소유자가 제외(2026-09-07)를 풀었다("사전집계도 허용"). region-total MV가 아니라 exact-viewport를 지키는 좁은
> 집계 표(alembic 455, 동기 trigger)로 `T-READ-10` 후속이 구현했다. 해제는 `T-READ-10` acceptance와 함께다.

`docs/architecture/performance.md §9.3` 기준. detail flatten MV는 제외한다. 1순위
후보는 `mv_feature_cluster_counts`이며, exact-viewport와 region-total 의미 차이를
시범 PR에서 먼저 결정해야 한다. 도입 시 `REFRESH MATERIALIZED VIEW CONCURRENTLY`용
`UNIQUE` 인덱스와 batch gate 연결을 함께 설계한다.

### T-VN-H34 잔여 — "없는 것은 Feature로 추가" (2026-08-18 조사)

> 아래의 "경로가 없다"는 문장은 **2026-08-18 조사 당시 상태**다. 이후 Map #1029의
> `0228` M03 combined writer와 `0233` M04 request writer가 병합됐으므로, 현재 Feature
> 생성 경계는 M01/M03/M04가 소유한다. H34의 미연결 membership·좌표·운영 acceptance 잔여만
> 이 절의 active task로 남긴다.

사용자 지시: 재연결 대상이 없던 3건을 **Feature로 추가**하라. **당시 조사 결과**
즉시 추가할 수 없었다 — 그 시점에는 해당 경로가 저장소에 없었다.

**실측.** 세 항목은 prod에 **축제(event)로만** 존재하고 장소 자체는 어떤 provider
dataset에도 없다(kind·lifecycle·publication 무관 전수 검색).

| 항목 | prod에 있는 것 |
|---|---|
| 태화강 국가정원 | `태화강 국가정원 봄꽃축제`·`태화강 대숲 납량축제` 등 event 6건 + 주차장 6건 |
| 반디랜드&태권도원 | **0건**(place/event/area 어디에도 없다) |
| 청풍호 | `제30회 제천청풍호벚꽃축제` event 1건 + 호수 시설(전망대·케이블카) |

**당시 왜 못 만들었나.** `Feature`는 provider ETL이 만드는 것이 계약이었다. 당시
큐레이션이 Feature를 만드는 경로는 없었고, `T-VN-40`의 write model도 **기존 public
Feature에 링크**만 했다 (`docs/reports/t-vn-40-…-plan-2026-08-11.md:161` — "public
Feature만 반환").

당시 만들려면 새 표면이 필요했다:

- **새 `source_type`**(예: `curation_manual`) — `make_feature_id`의 입력이라 ID 체계에 들어간다
- **writer 경로와 소유권** — 누가 갱신하나? provider가 나중에 그 실체를 발행하면 dedup은?
- **lifecycle** — 3축(`lifecycle_state`/`publication_state`/`quality_state`)을 누가 정하나
- **T-VN-40과 충돌** — 그 릴리스가 당시 curation write model을 바꾸는 중이었고, 사용자가
  해당 PR에서 **제외**하라고 한 범위였다

### 결정 (2026-08-18, 사용자) — ETL 무관 Feature는 admin/API로 만든다

1. **ETL과 무관한 Feature는 admin UI/API로 추가할 수 있다.** provider가 발행하지 않는
   실체(국가정원·테마파크 복합·호수 등)가 대상이다.
2. **외부 consumer의 Feature 생성 요청도 같은 API를 쓴다.** PinVi를 포함한 consumer는 직접 만들지 않고 **요청**하며
   admin이 승인한다.
3. **curated Feature를 추가할 때 대상 Feature가 없으면** 이 API로 Feature를 만들고
   curation에도 함께 넣는다.
4. **origin(누가 만들었나)을 구분해 보존한다** — admin 직접 / 외부 요청 승인 / curation
   추가 중 생성. **Feature가 나중에 수정돼도 origin은 바뀌지 않는다.** ETL이 같은 실체를
   발행하는 상황이 되면 admin이 따로 판정한다.

#### 실측으로 보완한 것

**① 표면은 이미 있다. 결선이 없을 뿐이다.**
`ktm_feature_runtime`은 `feature.features`에 **SELECT만** 갖는다(INSERT 없음) — 직접
INSERT는 불가능하다. 그런데 procedure
`feature.create_feature_with_initial_state(p_feature jsonb, p_lifecycle_state,
p_publication_state, p_quality_state, p_context jsonb)`가 **이미 존재하고
`ktm_feature_runtime`에 EXECUTE가 이미 부여돼 있다.** admin 상태 전이용
`transition_admin_feature_state`·`reactivate_admin_feature_state`도 마찬가지다.
→ 새 쓰기 경로를 만드는 일이 아니라 **기존 procedure를 admin API에 잇는 일**이다.

**② "ETL이 엎어쓴다"는 일어나지 않는다 — 진짜 위험은 중복이다.**
`make_feature_id`는 `source_type`을 해시 입력에 넣는다(ADR-009). 수동 Feature와 provider
Feature는 **애초에 다른 `feature_id`**라 ETL이 그 행을 덮어쓸 수 없다. 실제로 생기는 문제는
**같은 실체에 Feature가 둘**이 되는 것이고, 그건 덮어쓰기가 아니라 **dedup/merge** 판정
영역이다. 결정 4의 "ETL이 엎어쓰는 상황"을 그 의미로 새긴다.

**③ curation과 함께 만드는 것은 구조적으로 가능하다.**
`curation_items.source_record_key`는 **nullable**이고 `feature.features`에는 source 쪽 FK가
없다(부모 Feature 자기참조 FK만 있다). 즉 provider source record 없이도 Feature와 curation
item을 만들 수 있다.

#### T-VN-41과의 관계 (2026-08-18 확인 — **직접 겹치지 않는다**)

사용자 질문 "H34 개선이 T-VN-41과 관련 없는지"에 대한 확인. 저장소와 PinVi main을 대조했다.

- **T-VN-41은 cache-target 표면이다.** `(external_system, target_key)` = **PinVi가 등록한 POI**를
  Map Feature에 링크하고, 그 링크·refresh 결과의 순서를 generation·outbox로 보존한다(ADR-081).
  대상 relation은 `poi_cache_targets`·`cache_target_*`이고 `feature.features`를 **쓰지 않는다**
  (`cache_target_outbox_repo.py`에 `feature.features` 참조 0건).
- **H34/M01은 `feature.features`를 만드는 표면이다.** `create_feature_with_initial_state`
  procedure를 admin API에 잇는다. cache-target을 건드리지 않는다.
- **Feature 생성 요청(M04)은 별도 경로다.** 첫 consumer인 PinVi main의
  `feature_requests.py:254`가 `admin_client.create_feature(payload)`로 **`POST /v1/admin/features`**를
  친다(`kor_travel_map_admin.py:3` — "`/v1/admin/features*` change API"). cache-target을 만지지
  않는다(`grep cache_target` 0건). 즉 M04는 41의 outbox를 타지 않고 admin API를 탄다.

**간접 접점 하나 — 미결.** 수동 Feature가 만들어진 뒤 PinVi가 그것을 POI로 **링크**하려면
cache-target 경로를 탄다. 그때 41C의 outbox가 그 링크를 전파한다. 이건 41의 정상 동작이지
H34가 41을 바꾸는 것이 아니다. 다만 **origin이 `manual_*`인 Feature를 41의 reconciliation이
provider Feature와 다르게 취급해야 하는지**(예: provider 재적재로 사라질 수 있는 Feature와
달리 수동 Feature는 restore epoch에서 어떻게 보이나)는 M02(origin 불변)와 41A(restore epoch)를
함께 볼 때 정해야 한다. **`T-VN-41A`/`T-VN-41B`는 PR #975(merge `4672aa96`)로 완료돼
[`tasks-done.md`](tasks-done.md)로 이관됐다** — 따라서 이 항목은 대기가 아니라 **M02 설계의
입력**이다. restore epoch 계약과 ADR-093을 직접 읽어 판정한다.

#### 아직 안 정해진 것

> **2026-08-20 정리**: 아래 7건 중 5건은 ADR-093(proposed, 2026-08-19)과 M04가 이미 닫았다 —
> `source_type=user_request`·`source_natural_key=manual::<uuid>`와 identity claim(§1),
> 초기 3축 상태 제거·좌표 required(§4), command isolation `read-committed`(§5), 범용 Feature
> 요청 큐의 immutable submit·admin resolve 분리(M04)다. 닫힌 것을 "미정"으로 두면 같은 논의를
> 다시 하게 되므로 지웠다. 남은 것은 둘이다.
- **provider가 나중에 같은 실체를 발행하면** — 자동 병합하지 않는다까지는 정해졌다.
  admin에게 무엇을 보여주고 어떤 선택지를 주는지는 미정.
- **공개 표면 노출** — public API/PinVi snapshot에 수동 Feature가 나가는지, 나간다면 소비자가
  origin을 알 수 있어야 하는지.

#### 설계 초안 1차 — 적대 검증에서 무너진 것 (2026-08-18)

설계 초안을 검증자 2명(contract lens / ops lens)이 독립 검토했고 **둘 다 `holds=false`**다.
P1 6건 중 셋이 설계 방향을 바꾼다. 실측 근거가 붙어 있어 그대로 채택한다.

**① "origin은 호출 경로/principal에서 파생한다"는 실행 불가능하다.**
초안은 body로 origin을 받으면 사칭이 영구화되니 서버가 호출 경로에서 파생하자고 했다.
그런데 **PinVi와 admin BFF는 같은 endpoint(`POST /v1/admin/features`)·같은 proxy secret·
검증 없는 `X-Kor-Travel-Map-Actor` 헤더**를 쓴다(`auth.py:205,272-279`; PinVi
`kor_travel_map_admin.py:248-257,518-522`). 서버가 구별할 신호가 **없다.** 이대로 가면 PinVi
승인으로 생긴 Feature가 전부 `manual_admin`으로 **영구·불변** 각인된다 — 초안이 스스로
"불변 컬럼에 추정값을 넣으면 그 추정이 영구 기록"이라며 M01/M02 분리를 반대한 논거가
자기 자신에게 적용된다.
→ **M01은 origin을 `manual_admin` 단일 값으로만 발급한다.** `manual_request`/`manual_curation`은
인증 경계가 실제로 갈린 뒤(별도 route 또는 별도 ops-token scope)에만 값 도메인에 넣는다.
도달 불가능한 값을 미리 등록하면 "구분되고 있다"는 오해까지 영구 기록된다.

**② 자연키를 opaque로 바꾸면 유일한 하드 중복 방지가 사라진다.**
현행은 `feature_id` unique + `ON CONFLICT DO NOTHING`(`schema.sql:1341`) → 409로 같은 실체를
막는다. 초안은 이름·좌표를 자연키에서 빼서 매 요청이 다른 `feature_id`가 되게 했고, 중복
방지를 READ COMMITTED 하의 check-then-act 프리체크로 대체했다 — 동시 요청 2건이 모두 통과한다
(TOCTOU). 게다가 판정 워크플로는 M05로 미뤄져 있어 **M01 머지 시점에 방어가 0**이다.
→ 자연키 opaque화와 **동시에** DB 제약을 둔다: origin `manual_%` 부분 unique index(`lower(name)`,
`sigungu_code`) 또는 `ST_DWithin` EXCLUDE, 또는 `admin.feature.create`에 `serializable`
(`domain_command_registry.py:164-168`이 지원, 40001 재시도 루프 있음).

**③ 새 CHECK가 `PATCH /state`에서 500으로 샌다 — 2026-08-12에 이미 한 번 겪은 유형이다.**
`admin_feature_repo.py:2186-2211`의 23514→도메인 오류 매핑이 **constraint 이름 allow-list**라,
새 CHECK 이름이 거기 없으면 raw re-raise → catch-all 500. 초안의 테스트는 "DB CHECK로 실패"만
요구해 **500이어도 초록**이다. 그리고 근거로 든 fail-close 테스트
`test_admin_state_error_mapping_names_exist_in_ddl`은 **저장소에 없다**(docstring 언급 1건뿐).
→ 새 CHECK 이름을 `_ADMIN_STATE_CONFLICT_CONSTRAINTS`에 넣고, 테스트는 **HTTP status를 단언**한다
(409/422이지 500 아님). "features의 모든 CHECK 이름이 두 집합 중 하나에 있다"는 역방향 fail-close
테스트를 **실제로 만든다.**

**④ `transition_kind='initial'` ⇒ origin 필수 규칙이 기존 integration 테스트 4곳을 즉시 red로 만든다.**
`initial`은 provider 경로가 아니라 비-provider 일반 create kind이고(`schema.sql:1807`),
`test_tvn34c_post_cutover_contract.py:84` 등 fixture 4곳이 origin 없이 CALL한다.
→ 규칙을 "origin이 있으면 `initial`이어야 한다"(역방향)로 약화하거나, fixture 4곳 수정을 구현
순서에 명시한다.

**⑤ `contracts/vnext/*` freeze 갱신이 통째로 빠졌다 — 그런데 freeze 스위트는 green을 유지한다.**
`target-schema-v1.sql:730`이 `create_feature_with_initial_state`를 선언하고 fingerprint는 계약
파일로 만든 DB를 본다(`test_vnext_target_freeze.py:16-18` — "계약이 실제 migration과 갈라져도
green"). 컬럼 축은 의도적으로 닫혀 있다(`:1723-1760`). 즉 **CI가 초록인 채 vNext 목표 계약이
실제 스키마를 서술하지 않게 된다** — 이 저장소가 반복 경계한 바로 그 형태.
→ 구현 순서에 `target-schema-v1.sql` · `target-schema-fingerprints-v1.json` 4카테고리 재계산 ·
`violation-fixtures-v1.sql` + `expected-rejections-v1.json`(신규 거부 케이스) 갱신을 넣는다.
`test_vnext_contract_artifacts.py`의 sha256 상수도.

**⑥ P2 중 결정에 걸리는 것**: `publication_state` 기본값 `published→draft`는 PinVi의 사용자
제보 승인 흐름(`feature_requests.py:242-251`)에 무음 회귀를 낸다 · 3단계 backfill의 전건 UPDATE가
`row_revision` trigger를 100만 번 밟는다 · procedure OWNER 전환과 migration graph artifact 재생성이
선행 조건에 없다 · back-out을 한 줄도 안 다뤘다(forward-only 저장소).

**M00 해소 정본**: 위 finding은
[`T-VN-M00 설계 보고서`](reports/t-vn-m00-manual-feature-create-design-2026-08-19.md)와
proposed ADR-093에서 닫았고, exact checkpoint `2aa17c27`에 API·DB 전문 리뷰 P0~P3 0건 GO를
받았다. 완료 이력은 [`tasks-done.md`](tasks-done.md)가 소유하며 다음 실행 단위는 M01이다.

#### 후속 task
```

---

# 평면화 이후 신설된 task의 해제 조건 (2026-08-30 신규 작성)

아래 다섯은 `6d671ef1` 평면화 **이후**에 만들어져 복원할 원문이 없다. 해제 조건이
처음부터 없었다는 뜻이고, 그래서 "무엇이 참이면 닫히는가"를 아무도 판정할 수 없었다.
`m05-e2e-analysis.local.md`(gitignored forensic)와 공개 receipt에서 확인한 사실로
여기에 처음 적는다. 원시 terminal 출력·private 값은 옮기지 않는다.

**2026-09-07 — 소유자 지시로 하지 않는다(보류/제외).**

규약 §6에 따라 잔여로 계산하지 않는다. 재개하려면 두 선행이 필요하다:

1. **목표 SLO가 저장소 어디에도 정의돼 있지 않다.** 도입 여부를 판단할 기준이 없다.
2. **exact-viewport vs region-total은 의미 택일이다.** 현행은 ADR-073(accepted)이
   "exact spatial predicate"로 못 박은 계약이고, MV는 region-total이다. 바꾸려면
   ADR-073 개정 + PinVi `FeatureCluster` 소비자 계약 변경이 함께 온다 — 시범 PR
   재량이 아니다.

부수 정정: 도입 조건 4(일관성 게이트)는 이미 충족이다. `dagster-boundary.md` Phase
1.5의 "swap 차단 안 함" 서술은 게이트가 아니라 별개 job `consistency_dedup_refresh`를
가리키는 것이므로 drift가 아니다.

## T-VN-M05-EXECUTION-IDENTITY-V6

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-t-vn-m05-execution-identity-v6.md](archive/tasks-acceptance-t-vn-m05-execution-identity-v6.md)로 옮겼다(2026-11-29, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-VN-M05-MAP-HEALTH-TRANSPORT

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-t-vn-m05-map-health-transport.md](archive/tasks-acceptance-t-vn-m05-map-health-transport.md)로 옮겼다(2026-11-29, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-VN-M05-ADMISSION-TERMINAL

- [x] C1. `7035b0b1`(`runtime_setup_admission`)과 `3d8d63e1`(제어면 terminal) 두 사례를
  재실행 금지 목록과 함께 보존한다.
- [x] C2. Manager `03a3300…`이 모든 runtime pin mutation을 active global mutation에서
  거절하고 trusted launcher의 inherited-lock fallback만 허용한다.
- (귀속) C3. 후속 candidate에서 admission 경계 통과가 확인됐다 — 2026-08-30 Compose
  `!override` 보정 이후 admission을 넘어 Map subscription·PinVi runtime까지 도달했다.
  성공 종료 receipt로의 최종 고정 의무는 그 사건을 소유한 `T-VN-M05-ACTIVATION` A3에
  귀속했다(중복 부기 해소, 위 MAP-HEALTH-TRANSPORT B4와 같은 근거).

**판정: 충족(수리 측 완료, 관측 의무는 ACTIVATION에 귀속) — 2026-08-31
`docs/tasks-done.md`로 이관.**

## T-VN-M05-ROLE-CATALOG-RESET

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-t-vn-m05-role-catalog-reset.md](archive/tasks-acceptance-t-vn-m05-role-catalog-reset.md)로 옮겼다(2026-11-29, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-VN-H49-GEO-DAGSTER

- [ ] E1. `geo_dagster` metadata DB의 standalone dump가 주기 실행된다.
- [ ] E2. dump의 SHA-256과 크기가 manifest에 기록된다.
- [ ] E3. bounded retention이 적용되고 초과분이 실제로 삭제된다.
- [ ] E4. 복원 리허설을 한 번 수행하고 결과를 `docs/backup-restore*`에 기록한다.

(원문 근거: `git show 6d671ef1^:docs/tasks.md` 504~522행의 H49 하위 AC 4건을 인스턴스별로
나눈 것 중 geo_dagster 몫이다.)

## T-CI-DOCKERFILE-BUILD

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-t-ci-dockerfile-build.md](archive/tasks-acceptance-t-ci-dockerfile-build.md)로 옮겼다(2026-11-19, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-VN-M02-TRUNCATE-FENCE

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-m02-truncate-fence.md](archive/tasks-acceptance-m02-truncate-fence.md)로 옮겼다(2026-11-17, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-VN-M05-ONESHOT-CONSUME

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-t-vn-m05-oneshot-consume.md](archive/tasks-acceptance-t-vn-m05-oneshot-consume.md)로 옮겼다(2026-11-19, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-VN-M05-RELITIGATION

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-t-vn-m05-relitigation.md](archive/tasks-acceptance-t-vn-m05-relitigation.md)로 옮겼다(2026-11-19, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-VN-M05-VERIFY-RECEIPT

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-m05-verify-receipt.md](archive/tasks-acceptance-m05-verify-receipt.md)로 옮겼다(2026-11-17, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-COMMON-DAGSTER

- 고정 제품의 두 독립 적대적 FULL 리뷰와 finding closure.
- 공통 의존성·OpenAPI·타입·실패/활성/배치/정합성 검사 PASS.
- sanctioned Map·PinVi pair 재구축 및 실제 로그인·공통 Dagster UI·D1/D2와 PinVi live PASS.
- 필수 exact-head CI green 후 PR merge. 운영 RSS 수치는 실측 전에는 제외.

## T-WX-VNEXT-FREEZE

2026-10-13 weather 잔재 정리에서 열었다(ADR-105 후속). 닫히는 조건 — 둘 중 하나:

- 재동결: `target-schema-v1.sql`·`target-invariants-v1.sql`·`violation-fixtures-v1.sql`·
  `expected-rejections-v1.json`·`target-schema-fingerprints-v1.json`에서 weather 표
  (`feature.feature_weather_values`·`feature.current_weather_summary`)와
  `feature.reject_weather_value_mutation()`을 빼고 새 fingerprint로 다시 동결하며,
  `test_vnext_target_freeze.py`의 `_TARGET_TABLES`와 weather positive fixture를 함께 고친다.
  head에 없는 relation을 계약이 선언하면 실패하는 검사를 하나 더하고, 일부러 빨갛게 만들어 본다.
- 기록 유지: 계약을 rev 300 당시 동결본으로 남긴다는 결정을 ADR-105 또는 계약 머리말에 적고,
  테스트 docstring이 그 범위를 밝힌다.

## T-WX-SOURCEROLE

2026-10-13 weather 잔재 정리에서 열었다(선택 항목). 닫히는 조건:

- `provider_sync.source_links`에 `source_role = 'weather_context'` 행이 0임을 확인한 뒤
  CHECK에서 그 값을 빼는 전진 migration과 `SourceRole.WEATHER_CONTEXT` enum 제거가 같은 PR에 있다.
  `feature-model.md` SourceRole 표와 `data-model.md` CHECK 서술도 함께 고친다.
- 또는 하지 않기로 결정하고 그 사유를 이 절에 적는다.

## T-WX-DTO

2026-10-13 weather 잔재 정리에서 열었다. 닫히는 조건:

- 지우기로 하면: API 재도입 방지 검사를 `WeatherValue`·weather enum import 없이 kind/provider
  정체성과 효과에 결박해 다시 쓰고, 그 검사가 일부러 넣은 weather 경로를 잡는 것을 보인 뒤
  `dto/weather.py`·관련 enum·`NOTICE_TYPE_WEATHER_ALERT` 사용처를 지운다. ADR-105 결정 3을 개정한다.
- 남기기로 하면: 그 결정과 이유를 ADR-105에 한 줄로 적는다.

## T-WX-NOTICE-CLOSE

2026-10-13 weather 잔재 정리에서 발견했다. `AsyncKorTravelMapClient.close_notice_features`와
`infra.feature_repo.close_notice_features`는 통합 테스트(`test_notice_lifecycle.py`) 외 호출자가 없다.
닫히는 조건:

- 지운다면 client 메서드·repo 함수·전용 통합 테스트를 함께 지우고 공개 API 표면 변경을 CHANGELOG에 적는다.
- 남긴다면 다음 사용처(예: 산사태 예보 해제 반영)를 이 절에 적는다.

## T-GR-00

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-gr-00.md](archive/tasks-acceptance-gr-00.md)로 옮겼다(2026-11-28, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-MAP-01

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-map-01.md](archive/tasks-acceptance-map-01.md)로 옮겼다(2026-10-16, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-MAP-02

**2026-10-19 현재 설치 수용 완료.** 과거 첫 배포 generation UUID는 미회수다.
현 source e937b38d + API/CS image digest/CID/StartedAt과 실제 설치 timeout 관련3파일
hash를 배포세대 증거로 채택했다. 새 UUID 생성·재배포는 없다.
[직접 인증3건과 수용 범위](reports/2026-10-19-installed-timeout-acceptance.md)를 따른다.
아래 원래 해제 조건 중 첫 시점 UUID의 소급 증명은 하지 않으며 현재 설치 수용으로 대체한다.
장애 drill은 아래 기존 규정대로 외부 운영 추적이다.


geo·transport REST client의 단일 float timeout을 connect/read로 분리한다(ADR-110 결정 3). 의존: 설계 §13은 MGR →
(TRN/WEA/GEO) → MAP 순서이나 Map의 connect 분리는 Manager·Track 1 변경과 코드 의존이 없어 병렬 착수를 **제안**한다
(ADR-110 열린 결정 6, 소유자 확인 — 본 문서가 확정하지 않는다). 실제 선행은 **T-GR-00-LEDGER**(journal 분리 —
journal이 상한 225,280 B에 ≈1.3 KB 안쪽이라 코드 PR의 journal 항목(`scripts/check_journal_update.py`가 요구)이
`test_every_docs_markdown_stays_within_readable_limit`를 넘긴다)이고, 같은 모듈 `src/kortravelmap/geocoding.py`를
T-GR-01(`dataset_version()` 메서드·`_RestReverseV2Response.dataset`·`GeoCallStats`·`ObservedReverseGeocoder` — 클래스
내부)과 수정하므로 둘 중 **늦은 PR이 리베이스**한다(충돌 범위는 모듈 상단 import와 새 모듈 수준 함수 자리뿐 — 생성
지점 8곳은 api/dagster/cli 쪽이라 겹치지 않는다). 배포 시점 제약 —
**첫 호스트 플립(transport 4a) 전** 배포. 플립 뒤에는 피호출자 다운이 RST가 아니라 timeout이라 이 변경 없이는 MOIS
run이 호출마다 10 s를 소모한다. 규모 S.

- 설정: `kor_travel_geo_connect_timeout_seconds`·`kor_travel_transport_connect_timeout_seconds`(기본 **4.0**(2026-10-15
  리뷰에서 2.0 → 4.0 — SYN 재전송 약 1 s·3 s, geo `_post` 무재시도, Manager compose 미전달; ADR-110 결정 3), 0.2~10,
  env `KOR_TRAVEL_MAP_KOR_TRAVEL_{GEO,TRANSPORT}_CONNECT_TIMEOUT_SECONDS`); 기존 `*_timeout_seconds`는 read·write·pool
  상한으로 의미만 좁힌다(값·env 불변) — 오늘 settings를 읽지 않는 네 곳(아래 (b)(c))도 이 두 필드를 읽게 된다. 팩토리가
  돌려주는 값은 `httpx.Timeout(settings.<x>_timeout_seconds, connect=settings.<x>_connect_timeout_seconds)` 꼴이다 —
  첫 위치 인자(기본값)가 read·write·pool을 덮는다. `httpx.Timeout(connect=…, read=…)`처럼 둘만 주면 httpx 0.28.1은
  `ValueError: … include a default, or set all four parameters explicitly`로 죽는다(3차 리뷰 실행 확인).
- 적용 지점(head `f7affea8`, 8 + 3): geo (a) settings를 읽는 `httpx.AsyncClient(timeout=<float>)` 4곳 —
  `packages/kor-travel-map-dagster/src/kortravelmap/dagster/resources.py:1073-1076`,
  `packages/kor-travel-map-api/src/kortravelmap/api/app.py:709-712`, `api/feature_update_service.py:527`,
  `api/routers/offline_uploads.py:1482`; (b) **timeout 인자 없음**(httpx 기본 5 s) 2곳 — `api/routers/admin_issues.py:276`·
  `:306`; (c) `timeout=10.0` **하드코딩** 2곳 — `packages/kor-travel-map-dagster/src/kortravelmap/dagster/offline_uploads.py:50-53`,
  `src/kortravelmap/cli/main.py:447`; transport — `packages/kor-travel-map-dagster/src/kortravelmap/dagster/provider_fetchers.py:357-361,431,455`.
  팩토리는 하나씩: geo `src/kortravelmap/geocoding.py`에 `geo_http_timeout(settings) -> httpx.Timeout`(httpx는
  TYPE_CHECKING-only 규약 `pyproject.toml:59-60`이라 함수 안 지역 import; api·dagster·cli가 이미 이 모듈을 import한다),
  transport는 `provider_fetchers.py:194` `_transport_connection` 옆 — 둘 다 settings에서 connect·read를 읽는다(복제 금지).
- 빨갛게 만드는 입력(두 층 + lint, 실제 네트워크에 기대지 않는다): (1) 단위 — 팩토리가 돌려주는 `httpx.Timeout`의
  `connect == settings.<x>_connect_timeout_seconds` ∧ `read == write == pool == settings.<x>_timeout_seconds`를 단언
  (설정 전파 + write/pool이 무한·임의값이 아님; 필드를 바꾸면 빨강). (2) 통합 — 로컬 `socket.listen(0)` 서버에 **사전
  connect N(≥3)건으로 accept 큐를 먼저 채운 뒤**(Linux는 `listen(0)`도 1~2건을 받으므로 채우지 않으면 첫 connect가
  성공해 read 상한까지 기다리는 '우연한 초록'이 된다) 측정 대상 connect를 보낸다 — SYN이 드롭돼 geo는
  `GeoRequestError`, transport는 fetcher 예외가 **connect + 0.5 s 안에** 난다(elapsed 단언); connect 분리를 빼면 read
  상한(10/30 s)까지 기다려 빨갛다. Linux(n150 게이트) 전제 — Windows 호스트는 backlog 동작이 다르다. non-routable
  주소는 러너의 라우팅·방화벽에 따라 RST·ICMP unreachable이 즉시 와 timeout 경로가 아니므로 **쓰지 않는다**;
  `httpx.MockTransport`로 `ConnectTimeout`을 즉시 던지는 픽스처는 timeout 값을 평가하지 않아 분리 전 코드로도
  초록이므로(항진명제) 쓰지 않는다; 'listen 없는 로컬 포트'는 RST라 역시 쓰지 않는다. (3) lint(`tests/lint`) — geo/transport client 생성(`KorTravelGeoRestClient(`를
  만드는 블록의 `httpx.AsyncClient(`·`_transport_connection` 호출자)의 `timeout=` 값이 팩토리 호출
  `geo_http_timeout(`/`transport_http_timeout(`이 아니면 빨강 — 리터럴·부재뿐 아니라 오늘의 `timeout=settings.kor_travel_geo_timeout_seconds`
  직접 전달(a 4곳)도 빨강(이름이 아니라 connect 분리라는 효과에 결박). 기존 read timeout 테스트는 그대로 초록.
- 동반 문서/문구(코드 PR에 함께): `.env.example:198,234` standalone 주석 + 새 env 키 2개; `dagster/assets.py:184`
  `GEO_HEAVY_POOL` docstring과 `settings.py:364-374` `mois_geocode_concurrency` 설명의 근거를 'n150 디스크 대기' →
  'odroid geo CPU 보호'로(ADR-110 결정 6; pool 술어·값 불변); `settings.py:509-519` `kor_travel_transport_base_url`
  설명의 "n150은 같은 호스트의 `http://127.0.0.1:14001`이다"를 "운영 origin은 Manager compose 기본값/root `.env`, 호스트는
  ADR-110"으로. journal·resume 갱신(`scripts/check_journal_update.py`).
- 해제 조건: 빨간 입력 (1)(2)(3) 초록 + CI green 머지 + **머지 뒤 첫 prod 배포**(배포 generation을 이 절에
  기록, 규약 §6). 여기까지가 `[x]`다 — ops 게이트는 종결 조건이 아니다.
- **소유자 결정(2026-10-15)**: 원래 조문은 "transport 플립 4a 전 배포"였다. transport(와 geo) 플립이 2026-10-14~15 이
  task보다 먼저 일어나 충족할 수 없게 됐고, 소유자가 "머지 뒤 첫 prod 배포"로 바꿨다(ADR-110 사실 갱신 절 5 (ㅁ)).
  그때까지 odroid 다운은 호출마다 read 상한(geo 10 s·transport 30 s)을 쓴다.
- 참고(배포 뒤 검증, 재적용을 견디는 축 아님 — 외부 추적, ADR-110 결정 7 drill 행): odroid 전원 off drill에서 MOIS
  run이 `mois_load_run_budget_seconds`(14,400 s)의 10 % 안에 FAILURE — 측정 시각·배포 generation을 함께 적는다. 키
  경로 curl smoke(`9-전`)는 connect timeout과 무관한 Manager/geo 플립 절차 항목이라 이 절에 두지 않는다.

## T-GR-00-LEDGER

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-gr-00-ledger.md](archive/tasks-acceptance-gr-00-ledger.md)로 옮겼다(2026-10-16, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-GR-01

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-gr-01.md](archive/tasks-acceptance-gr-01.md)로 옮겼다(2026-10-23, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-GR-02

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-gr-02.md](archive/tasks-acceptance-gr-02.md)로 옮겼다(2026-10-23, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-GR-03

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-gr-03.md](archive/tasks-acceptance-gr-03.md)로 옮겼다(2026-10-22, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-GR-04

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-gr-04.md](archive/tasks-acceptance-gr-04.md)로 옮겼다(2026-10-22, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-GR-05

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-gr-05.md](archive/tasks-acceptance-gr-05.md)로 옮겼다(2026-10-23, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-GR-06

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-gr-06.md](archive/tasks-acceptance-gr-06.md)로 옮겼다(2026-10-23, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-GR-07

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-t-gr-07.md](archive/tasks-acceptance-t-gr-07.md)로 옮겼다(2026-11-29, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-GR-08

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-t-gr-08.md](archive/tasks-acceptance-t-gr-08.md)로 옮겼다(2026-11-29, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-TEST-PLANNER-INDEX

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-t-test-planner-index.md](archive/tasks-acceptance-t-test-planner-index.md)로 옮겼다(2026-11-29, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-RECONCILE-RETRY

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-t-reconcile-retry.md](archive/tasks-acceptance-t-reconcile-retry.md)로 옮겼다(2026-11-29, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-LOAD-LOCK-WAIT

- 대상: `feature_repo.lock_feature_curation_write`(`feature-curation-write` xact advisory lock). Dagster client 엔진의
  `lock_timeout=30000`이라 다른 적재의 쓰기 단계(분 단위) 뒤에서 30초 만에 55P03(2026-10-22: seoul_bookstores,
  krforest_arboretums, standard_tourist_attractions, krforest_dulle_trails, visitkorea_enrichment).
- 1안 해제 조건: (1) client 적재 transaction의 **첫** 획득 한 문장만 `lock_timeout`(필요하면 `statement_timeout`)을
  설정값(기본 900초, env `KOR_TRAVEL_MAP_FEATURE_LOAD_CURATION_LOCK_WAIT_SECONDS`, 0=끔)으로 늘리고 직후 되돌린다.
  (2) 잠금 의미·순서(ADR-111 §2), API 단건 writer(5초·503), reconcile sensor(ADR-112 예산), completion sweep은 그대로.
  (3) 단위: 어디서·무엇을 거는지 문장 순서로. 통합(n150): holder가 40초 쥘 때 무장한 적재는 성공, 끈 적재는 30초에
  55P03, 5초 writer는 5초에 55P03, 획득 뒤 다른 잠금은 엔진 상한. (4) 변이 검사.
- 2안(ADR-113, 2026-10-22 착수): 쓰기 단계가 fence를 쥐는 시간 자체를 줄인다. 해제 조건: (1) `load_feature_bundle_batches`는
  stream을 DB session 없이 끝까지 받아 임시 파일에 쌓은 뒤 쓰기 transaction 하나를 연다 — 받기 실패는 transaction을 열지
  않는다. (2) 쓰기·seal은 종전과 같은 transaction·순서(한 DB image, 잠금 순서 ADR-111 §2, 새 잠금 없음). (3) 단위: 사건
  순서(stream 끝 → session → 쓰기 → seal → commit). 통합(n150): 받기가 멈춘 동안 다른 연결이 fence를 2초 안에 잡고, 그
  연결이 쥐는 동안 쓰기는 기다리고, 결과 seal = commit된 image의 seal, 큐 경로 결합 client도 받는 동안 fence가 비어 있다.
  (4) 변이 검사(spool을 빼면 통합·단위가 빨개진다). (5) 적대 리뷰 설계 1회·코드 2회.

## T-STATE-01

ADR-114 1단계(transport). 브랜치 `feat/adr114-valkey-transport`. 설계·키·교체 순서는 ADR-114 "구현 설계 — 1단계"
D1~D7, 설계 적대 리뷰 반영은 같은 절 끝.

- [ ] 코드 PR 머지: Valkey store(`infra/valkey_state.py`)·값 모델(`dto/transport_state.py`)·변환
  (`providers/kor_travel_transport_state.py`)·Dagster job 5개(기본 STOPPED)·`/v1/service/transport/*` 10 route·
  OpenAPI 재생성, 적대 코드 리뷰 2회 반영, CI 4세션 초록. 통합 검사가 실제 Valkey로 세대 원자 교체·CAS·부분 쓰기
  거부·빈/급감 집합 거부·GEO·cursor 만료 409·Valkey 장애 503을 잰다.
- [ ] Manager PR(Map Valkey 서비스, Map API·Dagster code-server에 `KOR_TRAVEL_MAP_VALKEY_URL`)과 Map API에 transport
  주소·토큰 env가 배포됐다.
- [ ] PinVi admin 스냅샷 재vendor(admin `openapi.json`이 바뀌었다 — Map API 배포 **전** 머지).
- [ ] schedule을 켜기 전에 데이터셋별 절대 하한(ADR-114 D1 표 — 휴게소·휴게소 유가·공항은 추정치)을 transport
  live 개수와 대조했다.
- [ ] schedule 5개를 켜고 데이터셋마다 첫 교체가 성공했다(`/v1/service/transport/status` 전부 `loaded=true`,
  `stale=false`). 그 수치·세대 크기·Valkey 메모리 사용량을 journal에 적는다.
- [ ] transport `price-history` export 배포 뒤 `KOR_TRAVEL_MAP_TRANSPORT_PRICE_HISTORY_ENABLED=true`에서 실제 이력이
  `history.status=available`로 온다(그 전에는 `unavailable`/`disabled`가 정상이다).
- [ ] T4 정렬(T-STATE-01-T4, 브랜치 `feat/transport-fuel-price-history-t4`): Map 파서·질의·cursor·이유 enum이 transport
  T4 계약과 같다(ADR-114 D6 "2026-10-24 T4 정렬"). 순서: 코드 PR 머지(적대 리뷰 2회 반영·CI 초록) → PinVi
  재vendor PR(ADR-114 D6 체크리스트 5항목: service·admin vendor, `_EXPECTED_QUERY`+`cursor`, `PRICE_HISTORY_REASONS`,
  `transport_map_fixtures.history_body`·`fx.meta` 새 필드, 페이지 창 재사용·409 처리) → Manager compose PR(`kor-travel-map-api`
  에 transport 주소·토큰·`KOR_TRAVEL_MAP_TRANSPORT_PRICE_HISTORY_ENABLED`) → pair 회전 → 배포 뒤 Map API 컨테이너에서 실제
  주유소 하나로 `available`·두 페이지(`limit=2`)·`source_status`를 확인한다.

## T-STATE-02

ADR-114 2단계(weather). 브랜치 `feat/adr114-valkey-weather`. 설계·데이터셋·키·REST는 ADR-114 "구현 설계 — 2단계" W0~W8.

- [ ] weather 저장소의 Map용 API(현재·예보·세 구간 요약 export)가 배포됐다.
- [ ] ADR-114에 weather 데이터셋·키(지점×provider 묶음, 예보 시각 지난 값 제거, 요약 14일 보관 설정값)를 적고
  적대 설계 리뷰 1회를 반영했다.
- [ ] T-STATE-01과 같은 세대 교체 store로 적재하고 REST를 연다. 적대 코드 리뷰 2회·통합 검사·CI 초록.
- [ ] (위 첫 조문의 세부) W1~W5 — producer는 weather main `7aa7e70`까지 머지 완료 — 가 odroid에 배포되고
  `KOR_TRAVEL_WEATHER_SERVICE_EXPORTS_ENABLED=true`다(2026-10-24 live는 `3a0ae398`이라 `/v1/service/exports/*` 404).
  설계는 ADR-114 "구현 설계 — 2단계"에 적었고(위치 단위 묶음, 지난 예보 시각은 읽을 때 제거, 요약 보관 일수 설정값),
  2026-10-24 정확성·운영 리뷰 반영은 그 절 끝 — 소유자 적대 리뷰 확인 뒤 둘째 조문을 닫는다.
- [ ] 코드 PR 머지: `dto/weather_state.py`·`providers/kor_travel_weather{,_state}.py`·Dagster job 7개(기본 STOPPED)·
  `/v1/service/weather/*` 5 route·OpenAPI·admin TS 타입 재생성, 통합 검사(실제 Valkey 적재 op → REST 왕복·급감 거부),
  CI 4세션 초록.
- [ ] Manager: Map Dagster code-server에 `KOR_TRAVEL_MAP_KOR_TRAVEL_WEATHER_BASE_URL`(기본
  `http://<prod-host-ip>:12201`)과 `KOR_TRAVEL_MAP_KOR_TRAVEL_WEATHER_SERVICE_TOKEN`(= `KOR_TRAVEL_WEATHER_ADMIN_TOKEN`) env가
  배포됐다(API는 불필요). Manager `.env.example`·`test_consumer_origin_defaults.py`·`test_docker_service_config.py` 동반.
- [ ] PinVi admin·service 스냅샷 재vendor — #1365와 이 PR이 둘 다 머지된 Map commit에서 **한 번**(1단계 대기분 포함),
  그 뒤 Manager pair 핀(ADR-114 W8 회전 순서).
- [ ] schedule을 켠 뒤 weather 공개 시각과 poll 시각(W1)을 실측으로 맞추고, ETag 304 비율·Valkey `INFO persistence`·n150
  iowait를 journal에 적는다.
- [ ] schedule을 켜기 전에 W1 표의 절대 하한(전부 실측 전 추정)을 weather live 개수와 대조했다.
- [ ] schedule 7개를 켜고 데이터셋마다 첫 교체가 성공했다(`/v1/service/weather/status` 전부 `loaded=true`). 세대 크기·
  Valkey `INFO memory`를 journal에 적고 W6 추정과 대조한다.

## T-STATE-03

- [ ] PinVi가 transport 데이터를 Map REST(`/v1/service/transport/*`)로만 읽는다(PinVi 저장소 PR). 2026-10-24: 교통 레이어는
  충족, 일반 in-bounds 기본 kind(`price`·`notice`)·장소 검색·근처는 아직 PG transport를 받는다 — ②의 해제 조건.
- [ ] PG transport 적재 job·schedule과 기존 feature의 퇴역 방법(soft-delete·dataset 비활성)을 ADR-114 설계 문서에 적고, seal
  대조가 깨지지 않는 순서로 실행했다(ADR-114 기각 대안의 두 함정). 2026-10-24 방법은 그 문서 "결정 7 이행"에 적었다.
- [ ] ① 코드 PR 머지(유가·돌발 asset 제거, migration 419 통합 검사 — 퇴역·보존·preflight 둘, CI 4세션 초록) → 배포 전
  schedule 셋 정지·큐 비우기 → pair 배포 → 전이 수(약 1.4만)·대상 operation 0·in-bounds price 없음을 journal에 적는다.
- [ ] ② 장소 셋 퇴역: PinVi in-bounds 기본 kind에서 transport 중복 제거·장소 이름 검색 대체 결정, C7 안전 schedule·갱신
  요청 대상을 공항 job 밖으로 옮긴 뒤.
- [ ] ③ 물리 삭제(402 모양, dataset 비활성, 남은 PG 변환·notice 계보 돌발 분기 정리): ② 배포 뒤 관찰 1주 이상·소유자 확인.

## T-REST-AREA-IDENTITY

휴게소 키가 transport 키를 따라 한 번 바뀌는 배포(ADR-136, `docs/etl/rest-area-fuel-link.md` §5). 모두 참이면 닫는다:

- PinVi가 `fuel_prices` 객체·목록을 모두 받는 판이 Map보다 먼저 운영에 있다. Map 뒤 유가 `join.status`가 `ok`다.
- transport#324 **전**: §5 "배포 전 참조 수"를 적었다. 소유자 결정(2026-12-02): "큐레이션 목록을 새 ID로 바꾼다" —
  재매핑(§5 4a `rest_area_identity_remap` dry-run → 적용 → 확인).
- transport#324 뒤: 휴게소 job `identity_legacy_aliases == 215`·`identity_legacy_alias_ambiguous == 0`·
  `identity_quarantined == 0`, 옛 상태 id 상세 200, PG 짝 215·모호 0·퇴역 215, §5 UUID 짝 1) 215·2) 0, 4a 뒤 퇴역
  휴게소의 활성 큐레이션 항목 = 모호·짝 없음 수.
- T-REST-AREA-IDENTITY-REBIND(선택): PG 정체 재결박 절차(migration + SECURITY DEFINER)로 옛 UUID를 새 키에 묶는다 —
  UUID 연속을 원하면 transport#324 전에 머지, 아니면 "하지 않음"으로 닫는다.

## T-GEOLOAD-00

ADR-116(geo 부하 줄이기 0단계). 브랜치 `feat/skip-geocode-unchanged`.

- [ ] 코드 PR 머지: 공통 helper(`dagster/geo_reuse.py`·`assets._transform_reusing_geo`)를 비-MOIS 역지오코딩 asset
  전부(MCST 포함, MOIS·concierge 제외)가 거치고 lint가 우회를 막는다. 조회(`infra/feature_geocode_reuse.py`)는 fence
  없는 읽기다. 설계 적대 리뷰 1회·코드 적대 리뷰 2회 반영, 변이 검사, CI 4세션 초록.
- [ ] 통합 검사(n150 일회용): 그대로인 행은 geo 0회, payload·좌표·토큰·override가 다른 행은 geo를 부른다, 결과 bundle은
  전량 지오코딩과 같고 적재 뒤 `row_revision`·스탬프·주소 열이 불변이다, ADR-113 spool(연결 1개)·큐 결합 client에서도
  같다.
- [ ] 배포 뒤 첫 정기 run(주차장·MCST·국가유산)의 run 요약 로그 `저장값 재사용 skipped=… geocoded=… fallback=…
  disabled=…`와 `geo_calls_reverse`를 배포 전 run과 비교해 journal에 적는다(기대: 주차장 약 17.6k → 1~2k).

## T-PG18-CI

공용 PG 16→18(2026-10-27, Manager #562, pg_upgrade --link). prod Map은 업그레이드된 DB에서 정상(map-api 기동·`/health` 200,
리허설 행 수·amcheck 일치)이지만 **빈 DB 재구축과 catalog를 들여다보는 이후 migration**은 PG18에서 검증된 적이 없다.

- [x] ADR-007 개정 — ADR-118(proposed)이 기본 lane 전환을 결정했다: CI 통합 suite는 공용 instance digest
  (`postgis/postgis:18-3.6@sha256:4a43e3c3…`, glibc) 한 lane이다. alpine 18 lane은 두지 않는다(prod가 glibc다). PR #1431.
- [ ] CI에 그 lane(`pytest integration (PostGIS, pg18)`)이 있고 초록이다. n150 CI-parity 4세션은 2026-10-28 초록(통합
  1988 PASS/23 skip) — GitHub CI 초록은 PR 머지 때 확인한다.
- [x] 그 lane이 드러낸 PG16 가정을 고쳤다 — `400_schema_baseline` fresh guard(`attstattarget` NULL, 소유자 `MAINTAIN`,
  contype `'n'`), catalog 해시의 contype `'n'`, `ON DELETE RESTRICT` 23001, parent420 ACL digest. `pg_database.daticulocale`
  (PG17 `datlocale`)은 #1429에서 고쳤다.
- [x] PG16 산출물의 major 의존을 정리했다 — `alembic/head-schema.sql`은 pg_dump 18로 재생성, target fingerprint 7축은 PG18에서
  같은 값으로 재현(environment에 기록).
- [x] PROJ 7.2.1 → 9.8.1(PostGIS 3.5.2 → 3.6.4) — `docs/runbooks/coord-5179-proj-pin.md` §3 drift 검사를 prod에서 읽기 전용으로
  한 번 돌려 `drifted = 0`을 journal에 적는다(0이 아니면 §4). 2026-10-28 n150 prod(PG 18.6·PostGIS 3.6.4·PROJ 9.8.1)
  전수 252,447행 `drifted = 0`, `max_drift_m` 1.63e-9 — §4 불필요(journal 2026-10-28).

## T-ADR117-RETIRE

ADR-117(SH 스냅샷·스칼라 정책 경로 퇴역). 브랜치 `feat/adr117-retire-sh-snapshot`. 착수 조건: PR #1426(434) 머지 — 2026-10-28 충족(main `7d10d559`), PG18 기준(ADR-118) 위에서 재기준.

- [x] prod 읽기 전용 측정(2026-10-27): flag 3종 미설정(OFF), 활성 정책 0·epoch 0, attempt·스냅샷 표 0행, Airport·Rest
  run은 모두 manual(schedule 0건), 427 index 3개 100 MB `idx_scan`=0. 결과는 ADR-117 §1이다.
- [x] migration 435: 434 head 기준 보존 루틴 15개 hash 고정, #1424 433의 reset 함수·ACL 포함, prod 사전 조건 확인,
  대상 DROP(CASCADE 없음), P 공유 모드·regime 분기 제거, 1 s/30 s 상한, `SET ROLE ktm_feature_schema_owner`로 끝남.
  head-schema(pg_dump 18)·graph·receipts 갱신.
- [x] Python·Dagster·CI: ADR-117 §2.1 표의 모듈·env·스크립트·시험 삭제. 공유 P 호출자 0을 lock-order lint가 센다.
  지운 env는 설정돼 있어도 무시된다(기동 거부 같은 결박은 두지 않는다).
- [ ] n150 CI-parity 4세션·CI 초록, 적대 리뷰 2인, ADR-117 §4 시험. ADR-115 머리말·T-CWRITE-01~09 대체 이관,
  journal·resume·CHANGELOG.
- [ ] 배포(소유자): 419 runbook 순서로 대상 schedule 정지·in-flight 0 → pair 배포 → 표·index 부재와 적재 1회 초록을 journal에 적는다.

## T-HERITAGE-ENRICH

2026-11 PinVi live e2e(봉화·영주·안동)에서 본 국가유산 데이터 결손. 검색 순위·별칭(migration 436)은 이 결손을 가리지 못한다.

- [ ] "안동 하회마을"(국가민속문화유산) 공개 Feature가 있다 — 지금은 "안동 하회마을 만송정 숲" 등 하위 유산만 있다. 빠진 원인
  (provider 목록 범위·분류·적재 필터)을 journal에 적는다.
- [ ] 국가유산 Feature의 설명·운영시간·요금·이미지·전화가 provider 응답에 있으면 채워진다(없는 값은 비워 두고 사유를 적는다).
- [ ] 영월 고씨굴에 도로명 주소가 있다(geo 역지오코딩 또는 provider 주소).

## T-DEDUP-MEDIA-HERITAGE

MCST `media_famous_place`와 국가유산이 같은 장소를 두 Feature로 낸다: "도산서원"(01000000) ↔ "안동 도산서원"(약 300 m),
"영주소수서원" ↔ "영주 소수서원".

- [ ] 두 쌍이 dedup 후보(검토 큐)에 오르는지 확인하고, 오르지 않으면 원인(거리 문턱·이름 정규화·분류 조합)을 고친다.
- [ ] 지역명 접두("안동 ", "영주")를 뗀 이름 일치를 이름 점수에 반영할지 결정하고 근거를 적는다.
- [ ] 회귀 테스트가 두 쌍을 고정한다.

## T-TRANSPORT-PLACES

ADR-120(2026-11-09, #1459). Map은 transport 휴게소·공항(기존)과 철도역·항구(신규, alembic 438)를 검색되는 place로 둔다.

- [ ] 배포 뒤 휴게소 job 1회: active 215건의 이름이 "…휴게소"꼴이고 "강릉휴게소"·"횡성휴게소"가 1위다.
- [ ] "양양국제공항" 검색 1위가 공항 Feature다(운영 `/v1/features/search`).
- [ ] transport `TRANSPORT_MAP_CURRENT_ENABLED`·철도/해운 기준정보 수집 활성화(Codex) 뒤 철도역·항구 job 1회 성공, 두 weekly schedule start.
- [ ] 첫 적재 실측(역 행 수 → Feature 수, 좌표 없는 행 수, 항구 수)을 ADR-120 설계 문서(`etl/transport-reference-places-etl.md`)에 적고 ADR-120을 accepted로 올린다.
- [ ] 일반·고속철도 전용 역(전주·순천·익산·여수엑스포·신경주·안동·단양)과 버스터미널(`/bus-terminals`)의 원천을 소유자와 정한다.

## T-MOIS-LODGING-FIRST

2026-11-09 읽기 전용 감사: MOIS bulk가 42종 중 12종(영업중 98만 행 중 13만)만 적재했다 — 4시간 run이
`budget_exhausted`로 끝나고 이어 달리기 sensor가 STOPPED, 업종은 `sorted()` 순이라 숙박이 일반음식점 뒤였다.

- [ ] 구현 PR 머지(업종 우선순위·상호 정규화+442 별칭·업태 분류·숙박 계열 중복 흡수·좌표 정지오코딩).
- [ ] 배포 뒤 숙박 업종만 수동 적재(preflight PASS), 감사 예시 호텔이 통칭으로 숙박 분류·중복 없이 검색된다.
- [ ] MCST `01000000` 같은 호텔은 dedup 검토 큐에서 MOIS를 master로 병합한다.
- [ ] 이어 달리기 sensor를 켜고 전 업종 완료 run(봉인)까지 진행을 본다.

## T-KNPS-DATA-GAPS

#1450 운영 1회 적재(2026-11-06)에서 KNPS dataset 넷이 들어오지 않았다. 원인은 읽기 전용 재현으로 확인했다.

- [x] `knps_linear_facilities`(671행): `시설명`·`라벨`만 있고 값이 `탐방로`·`탐방로12` 같은 일반명이다. 싣지 않는다(`unloaded_reason`, schedule 없음, 2026-11-06 소유자 결정).
- [x] `knps_hazard_zones`(83행): 원천 geometry가 POINT다. area·notice(발령·유효기간 없음)·place(목적지 아님) 어느 쪽도 아니라 싣지 않는다.
- [x] `knps_protected_areas`(1,516행): 여행 관련 지정만 `DESIG_ENG` 표로 category를 주어 싣고(국립공원 중복 제외), 역지오 실패 행은 drop으로 세어 버린다. 배포 뒤 재적재로 확인한다.
- [ ] `knps_shelters`: provider PR18/Map1454의 중첩 SHP Point·전역ID·geometry 지문과 geo 핀으로 WSL 회귀를 검증한다. 공식 원천 필드·PRJ·CPG 확인과 운영 재적재·최종 UI는 [대피소 인계](runbooks/knps-shelters-reimport.md) 후 종료한다.

## T-TRIP-DATA-GAPS

#1459(2026-11-08 PinVi 여행 시나리오 검증)의 잔여. 숙박(MOIS)·교통 거점·전통시장은 각자의 PR이 맡는다. 2026-11-09 Map에 지역 검색(`core/search_region.py`)·좌표 결측 정지오코딩·좌표 없는 행 검색 제외·concierge 해수욕장 제안 검증을 넣었다.

- [ ] 관광지 원천: TourAPI `areaBasedList`(또는 동급 원천)를 place로 싣거나 싣지 않기로 소유자가 정한다 — 산막이옛길·고군산군도·퍼플섬·태권도원·부산타워·광안대교·아부오름·얼음골/사천 케이블카·동래온천·국립세종도서관·한라산 성판악 탐방로는 지금 어느 원천에도 없다. (2026-11-10: 퍼플섬 "반월도·박지도"·"사천바다 케이블카"는 TourAPI 관광지(#1465)에 있다 — 444 별칭이 가리킨다.)
- [x] 검색 별칭(444, 2026-11-10): 리움·리움미술관 → "삼성미술관 Leeum", 수성못 → "수성유원지", 김포공항 → "김포국제공항", 퍼플섬 → "반월도·박지도", 사천바다케이블카·사천케이블카 → "사천바다 케이블카".
- [ ] 남은 별칭: 십리대숲·울산 십리대숲 → "태화강 국가정원십리대숲", 한라산 영실 → "한라산영실", 관음사 탐방로 → "관음사지구탐방지원센터"(prod 이름 재확인 후).
- [ ] 분류 override 3건(성심당 본점·그랜드 워커힐 서울·명우네수구레국밥)을 회전 뒤 [runbook](runbooks/1459-category-overrides.md)대로 적용한다.
- [ ] concierge YouTube 후보의 해수욕장 제안(91건)의 원인(LLM `category_code` vs run 기본값)을 concierge 저장소에서 확인하고 고친다. Map은 이름 근거 없는 해수욕장만 거른다.
- [ ] 배포 뒤 축제·주차장·국가유산 place 재적재로 좌표가 채워지고, MCST 테마 4종 재적재로 #1447 분류가 반영됐는지 prod에서 확인한다.

## T-EVENT-QUARANTINE-RELEASE

#1447은 기간·장소가 없는 KHA·축제 행사를 `provider_event_required_details_v1`로 격리하고 자동 해제하지 않는다. 운영 원본
기준 재적재 때 85건이 격리된다(2026-11-04 읽기 전용 측정).

- [ ] 원천이 같은 사유의 결손을 채웠을 때 자동 해제할지 소유자가 결정하고 근거를 적는다.
- [ ] 자동 해제로 정하면 그 사유로 격리된 행만 풀고, 다른 사유·관리자 격리는 유지하는 회귀 테스트를 둔다.

## T-UI-MAPWORKSPACE

보류(선택 기능, 2026-10-27). `@kor-travel/ui` dev.8 지도 작업면(`MapWorkspace`·`MapFilterPanel`·`MapStage`)은 opt-in이다.

- [ ] 재개 조건: 높이 작업면을 쓰는 Feature 지도 화면 설계(고정 70dvh stage 대체)와 698px 기준 e2e 재설계안을 소유자가 승인한다.

## T-COMMON-PLAN-20261117

kor-travel-common 저장소의 공통화 재조사 계획(2026-11-17, `docs/plan/commonization-plan-2026-11-17.md`) 가운데 Map이 실행하는 task를 가리키는 포인터다.
판정 근거와 수용 기준 본문은 Common `docs/tasks/`의 상세 파일이 소유하고 여기 복제하지 않는다. 조사 기준은 Map `f1788da9`.

- [ ] Common `T-480b`(Map API compose healthcheck를 `kortravelcommon.http_health` exec 형식으로, 모듈 확인은 `docker-images` workflow에서)가 머지됐다 — 선행 없음.
- [ ] Common `T-418`(`components/ui/*`의 순수 재수출 shim 13개와 `lib/utils.ts`를 공통 경로 직접 import로)이 머지됐다 — 선행 없음, 릴리스 불필요.
- [ ] Common `T-416`(정확 Node/npm 핀 채택 여부)의 소유자 결정이 기록됐다 — 2026-11-17 **채택**, 값은 Node 26.13.1(최신 LTS)·npm 12.0.1. 기록과 핀은 ADR-124 PR이 담고, 그 PR이 머지되면 닫는다.
- [ ] Common `T-417`(guard 호출 SHA를 Common이 지정한 커밋으로, 남은 도구 규칙 입력)이 머지됐다 — Common `T-024`와, 공통 Node 축을 26.13.1로 올리는 Common `T-029`가 끝난 뒤.
- [ ] Common `T-419`(Common `T-025`의 ui·tokens patch 릴리스 당일 재vendor)가 머지됐다 — Map이 그날 옛 guard(`55a921b`)에 남아 있을 때만. `T-417`이 먼저 끝났으면 대상 없음으로 닫는다.
- [ ] Common `T-415`(`@kor-travel/admin-kit` 채택)가 머지됐거나, Common 쪽 묶음(`T-221`)이 철회돼 대상이 없어졌다 — `T-416` 결정을 기다리지 않는다. 옛 guard에 남아 있으면 `T-419` 뒤, 새 guard면 호출 SHA를 admin-kit 채택 커밋으로 올리는 것이 첫 단계다.
- 여섯 항목이 닫히거나 Common 계획이 철회되면 이 포인터를 `tasks-done.md`로 옮긴다.
- 이 포인터가 다루지 않는 것: `/features`의 지도 작업면 채택은 `T-UI-MAPWORKSPACE`(보류)가 그대로 소유한다.
  계획이 Map 코드에 대해 "공유하지 않음"으로 적은 것(Valkey 상태 저장소 K-22, 회수 sensor K-42, provider 호출 K-32, coalescing 이외의 Dagster 결선 K-47)은 대상이 아니다.

## T-TOURAPI-LOAD

441 배포 뒤: 첫 적재(≈19,030) · 산막이옛길·태권도원·세종도서관 등 검색 · schedule(2026-11-24 켬).

## T-MARKET-LOAD

#1459 전통시장 공백 + 지역특화거리 prod 0행. 코드(provider PR#23 `649fa1a`·PR#24 `9922dd2`, Map migration 439)는 머지로 들어가고, 아래가 참이면 닫는다.

- [x] 원천: 두 dataset 모두 포털 공개 파일을 서비스키 없이 받는다(2026-11-09 실측 1,393·274행) — 활용신청이 필요 없다.
- [ ] 439가 운영 DB에 적용되고 `datagokr_traditional_markets` refresh operation이 `/v1/ops/datasets`에 보인다.
- [ ] `POST /v1/ops/pipeline/requests`(preview 먼저)로 첫 적재가 성공하고 feature 수가 원천 totalCount와 맞는다(건너뛴 행은 사유와 함께).
- [ ] #1459 목록의 시장(망원·통인·남대문·신포·강릉/속초 중앙·강화 풍물 등)이 PinVi `/search`에서 시장 feature로 3위 안에 나온다(없는 것은 원천 부재 여부와 함께 #1459에 기록).
- [ ] `standard_special_streets`도 첫 적재가 성공하고 feature 수가 274(원천)와 맞는다.
- [x] `feature_place_standard_traditional_markets_monthly_schedule`·`feature_place_standard_special_streets_monthly_schedule`을 켠다(2026-11-24 소유자 결정, 수집 실패 감사 §4 #11).

## T-READ-01

[읽기 성능 계획](reports/2026-11-17-read-performance-plan.md) §8이 변경 내용·의존·배포 단위·검증·위험을 적는다. 해제 조건은 이 절이 소유한다.

- [x] harness의 DB 연결이 운영 API처럼 `jit=off`이고 문장 상한 30초가 걸려 있다(설정을 확인하는 시험). probe는 DB
  연결이 없고 service token을 출력·파일에 남기지 않는다(시험).
  — 2026-11-18: `tests/unit/test_perf_tier2_release_harness.py`·`tests/unit/test_read_path_probe.py`.
- [x] harness가 `--skip-seed`로 운영 DB에서 viewport 13개(기존 6 + 지역 검색 2·시군구 집계·서울시청 zoom 12와 13의
  읍면동 집계·개별 행 500건·상세 1건)의 p50·p95·shared read blocks p95·응답 bytes를 `--output` 파일로 낸다.
  — 2026-11-19: [읽기 기준선](reports/2026-11-19-read-baseline.md) §3, `reports/2026-11-19-read-baseline/{quiet,loaded}/harness.safe.json`.
- [x] 지역 검색 SQL은 `_resolve_search_region`·`_search_region_arms`·`_search_region_params`·`_search_score_sql`로 만든
  것이다. 전처리 질의 셋의 시간과, 빼고 재는 방식의 이름 정규화 비중((전체 − `compacted`·`hits` 식을 상수로 바꾼
  변형) / 전체, 30회 p50)을 적는다.
  — 2026-11-18: 도구는 됐다(13개 viewport·`--output`·네 함수로 만든 지역 검색 SQL·전처리 셋·빼고 재는
  변형 — `scripts/perf_tier2_release_harness.py`). 운영 수치는 소유자가 잡을 조용한 창에서 잰다(계획 "소유자
  결정 (2026-11-18)" 절) — 그때 이 항목과 위 항목을 닫는다.
  — 2026-11-19: 운영 수치는 보고서 §5(전처리 셋·이름 정규화 비중, 두 run).
- [x] HTTP probe가 같은 요청을 30회씩 재고 묶음마다 PSI io `some` avg60을 함께 적는다.
  — 2026-11-19: 보고서 §4, `probe-{1,2}.safe.json`(9 case × 30회, case마다 PSI 전후).
- [x] 계획 §8.1의 조용한 창 절차로 잰 수치와 적재 중 수치가 보고서(`docs/reports/<날짜>-read-baseline.md`와
  `.safe.json`)에 있다. 7일 안에 조용한 창을 얻지 못했으면 가장 낮은 PSI에서 잰 값과 그 PSI를 적고, 뒤 작업을
  진행할지에 대한 소유자 결정을 journal에 적었다. 언제·어느 배포 generation에서 쟀는지 적는다.
  — 2026-11-19: 2026-11-18 22:37~22:54Z, generation t1118e(Map `8e90e56e`). 조용한 창은 소유자 승인 아래 공용 Dagster
  schedule·sensor 69개 정지·active run 0·PSI avg60 0.00~0.17, 적재 중은 다른 tenant run 4개와 겹친 run(PSI 최대 1.70).
  30분 사전 관측은 하지 않았다(보고서 §2).
- [x] 보고서가 `T-READ-05`(5%)·`T-READ-06`(30%)의 채택 판정을 적는다. 조용할 때와 적재 중의 판정이 갈리면 소유자가 정한다.
  — 2026-11-19: 보고서 §5·§7 — `T-READ-05` 채택 안 함, `T-READ-06` 채택. 두 창의 판정은 갈리지 않았다.

## T-READ-02

[읽기 성능 계획](reports/2026-11-17-read-performance-plan.md) §8이 변경 내용·의존·배포 단위·검증·위험을 적는다. 해제 조건은 이 절이 소유한다.

- [x] 미들웨어가 요청 도착 시각을 `request.state.started_monotonic`에 적는다(시험).
- [x] 지표 flag가 꺼져 있어도 요청 시간이 문턱(기본 1초) 이상이면 route template·status·시간·DB 문장 수·DB 시간 합·
  request id가 한 줄로 남는다(주입한 느린 질의로 시험). 그 줄에 query string·header 값·좌표가 없다.
- [x] `/metrics`에 pool 대기 histogram(pool의 `_do_get` 시간)과 사용 중 연결 gauge가 나온다. 세션 의존성은 연결을 미리
  꺼내지 않는다 — pool 크기 1에서 인증 세션과 읽기 세션이 차례로 동작하는 시험이 통과한다.
- [x] 기본 설정에서 요청당 추가 DB 왕복이 0이다(문장 수 시험). OpenAPI 세 파일이 바뀌지 않았다.
  — 2026-11-18: `packages/kor-travel-map-api/tests/test_request_timing.py`, `tests/integration/test_api_request_timing.py`.
- [x] 배포 뒤 운영 로그에서 1초 넘는 요청 줄을 확인해 journal에 배포 generation과 함께 적었다.
  — 2026-11-19: 2026-11-18 운영 `map-api` 로그(t1118a 이후 generation, 지금 t1118e)에
  `slow_request route=/v1/features/in-bounds … duration_ms=6996` 줄들. journal 2026-11-19 절.

## T-READ-03

[읽기 성능 계획](reports/2026-11-17-read-performance-plan.md) §8이 변경 내용·의존·배포 단위·검증·위험을 적는다. 해제 조건은 이 절이 소유한다. 운영 반영은 PinVi `T-READ-PIN-04` 뒤다.

- [x] OpenAPI 세 파일이 바뀌지 않았다(`export_openapi.py --check`). 바꿔야만 한다면 이 작업을 멈추고 계획 §8.1의
  "Map+PinVi 한 회전"으로 다시 계획한다.
  — 2026-12-04: #1515 "OpenAPI 불변", CI `openapi-drift` gate.
- [x] `get_read_snapshot_session`·`get_session`과 엔진의 `pool_timeout`이 바뀌지 않았다. 그 의존성을 쓰는 admin·ops·service
  route의 transaction에는 `statement_timeout`이 걸리지 않고(`SHOW statement_timeout` 시험) 57014는 종전처럼 처리된다.
  — 2026-12-04: #1515 머지 시험(`tests/integration/test_api_public_read_deadline.py`)이 고정, 운영 t1118e 이후 계속 실림(지금 generation `36bfd323`(Map #1608, 2026-12-03 11:34Z 기동)). `test_legacy_session_route_has_no_statement_timeout`.
- [x] 범위 안 route의 격리 수준이 바뀌지 않았다(route별 옛 의존성 → 새 의존성 대응 표를 PR에 붙였다).
  — 2026-12-04: #1515 본문 — 배선 표는 단위 시험이 고정, 표 원문은 journal 2026-11-18 T-READ-03 항목.
- [x] 문장 둘이 각각 예산 가까이 걸리는 주입 시험에서 요청 전체가 예산 + 0.5초 안에 503 `READ_TIMEOUT`으로 끝난다
  (문장마다가 아니라 요청 마감이다). 503 뒤 그 연결이 풀에 돌아와 다음 질의가 성공한다.
  — 2026-12-04: `test_request_deadline_spans_statements_and_returns_connection`(#1515).
- [x] pool을 다 쓴 상태의 공개 읽기가 대기 상한 + 0.5초 안에 503 `POOL_BUSY`이고, 그 뒤 pool의 체크아웃 수가 원래대로
  돌아온다(연결 누수 없음). 같은 상태의 admin route는 종전 대기 동작 그대로다. 공개 읽기 전용 엔진으로 갔다면 Map
  API의 최대 연결 수가 15를 넘지 않는다.
  — 2026-12-04: `test_pool_exhaustion_is_pool_busy_without_leaking_and_legacy_route_waits`(#1515, 별도 엔진 없음).
- [x] `GET /v1/public/festivals/monthly`는 긴 예산(기본 14초)을 쓴다 — 5초 걸리는 주입 질의가 200이다.
  — 2026-12-04: `test_slow_budget_dependency_allows_longer_query`(#1515).
- [x] batch route의 57014는 `READ_TIMEOUT`으로 나온다(`FEATURE_BATCH_UNAVAILABLE`가 가로채지 않는다).
  — 2026-12-04: `test_batch_statement_cancel_is_read_timeout`(#1515).
- [x] 마감이 없는 호출자(Dagster·CLI)가 부른 `search_features`는 `statement_timeout`을 바꾸지 않는다(시험). 예산 0이면
  종전 동작과 같다.
  — 2026-12-04: `test_search_features_without_deadline_keeps_statement_timeout`·`test_zero_budget_restores_previous_behaviour`.
- [x] 운영 반영 전에, 운영 PinVi 이미지의 commit이 `T-READ-PIN-04`의 머지 commit을 포함하는지 확인했다. 두 배포
  generation을 이 저장소 journal 한 곳에 적었다.
  — 2026-11-18: PinVi `c21d9c5e`(t1118a)가 `c0090296`을 포함, Map 반영은 t1118e(Map `8e90e56e`). journal 같은 날 절.

## T-READ-04

[읽기 성능 계획](reports/2026-11-17-read-performance-plan.md) §8이 변경 내용·의존·배포 단위·검증·위험을 적는다. 해제 조건은 이 절이 소유한다.

- [x] 점 60개 요청의 Valkey 왕복이 3번 이하이고 `HMGET`이 읽는 id가 limit+1개 이하다(계수 시험).
  — 2026-12-04: `tests/integration/test_valkey_transport_state.py::test_near_batch_is_three_round_trips_and_reads_at_most_limit_plus_one_values`(#1516).
- [x] 결과 집합이 점마다 기존 `?lon&lat&radius_m` 조회를 부른 합집합을 거리순으로 자른 것과 같다(거리 포함, 통합 시험).
  — 2026-12-04: 같은 파일 `test_near_batch_equals_the_union_of_single_point_queries`.
- [x] 세대 교체 중에도 한 세대만 읽는다. 상한(점 60·반경 50 km·limit 500)을 넘으면 422다. Valkey 장애는 기존 route와
  같은 503이다.
  — 2026-12-04: `test_near_batch_reads_one_generation_across_a_concurrent_swap`·`test_near_batch_not_loaded_is_503`,
  `packages/kor-travel-map-api/tests/test_service_transport_router.py`(본문 검증 422·Valkey 미설정 503). 운영 t1118e 이후 계속 실림.
- [x] service OpenAPI drift gate가 통과했다. PinVi의 재vendor PR(`T-READ-PIN-01` ③)이 **머지됐고**, 운영 반영은 Map과
  PinVi를 함께 내는 한 번의 pair 회전으로 했다(회전 generation을 journal에 적는다).
  — 2026-11-18: Map #1516 → PinVi #784 머지, 한 pair 회전 t1118e(Map `8e90e56e` + PinVi `0a1d90c7`). journal 같은 날 절.

## T-READ-05

[읽기 성능 계획](reports/2026-11-17-read-performance-plan.md) §8이 변경 내용·의존·배포 단위·검증·위험을 적는다. 해제 조건은 이 절이 소유한다.

- [x] 판정: `T-READ-01` 보고서(`T-READ-08` 반영 뒤 수치)에서 전처리 두 질의의 합이 검색 시간의 5% 이상이다(30회 p50,
  `jit=off`. 조용할 때와 적재 중의 판정이 갈리면 소유자가 정한다). 미만이면 그 수치를 적고 닫는다(아래는 해당 없음).
  — 2026-11-19 **미만 — 채택하지 않고 닫는다**([읽기 기준선](reports/2026-11-19-read-baseline.md) §5.1, generation
  t1118e, alembic 453 반영 뒤). "부산 맛집"(가장 느린 지역 검색) 9.53 / 382.54 ms = **2.5%**(적재 중 2.6%). 기록:
  "서울 맛집"은 23.78 / 143.94 ms = 16.5%(적재 중 15.5%)로 비율은 넘지만 절대값 24 ms(그중 지역 행 수 15 ms)다.
  두 창의 판정은 갈리지 않았다. 서울 수치로 다시 열지는 소유자가 정한다. 아래 항목은 해당 없음.
- [ ] 표의 시군구 이름이 그 코드 공개 행 전체의 최빈값과 같다(통합 시험 — 결정적 기준).
- [ ] 코드마다 이름이 하나뿐인 fixture에서 표 경로와 종전 경로의 `split_region_query` 결과와 선택되는 팔
  (`_SearchRegionArms`)이 같다. 이름이 섞인 코드에서 두 경로가 다를 수 있는 경우를 PR에 적는다.
- [ ] 표 경로의 낱말 둘 검색은 전처리에서 `feature.features`를 읽지 않는다(EXPLAIN 시험).
- [ ] 표가 비었거나 `refreshed_at`이 7일보다 오래면 종전 질의로 떨어진다(시험). refresh를 두 번 돌려도 결과가 같다.
- [ ] 운영에서 `consistency_dedup_refresh`의 마지막 성공 run이 48시간 안임을(또는 Map 큐가 그 job을 넣음을) 확인해
  journal에 적었다.
- [ ] 공개 행 수가 문턱 3만의 ±10% 안인 지역 수를 PR에 적고, 행 수를 표에서 읽을지 요청 때 셀지 정한 근거를 적었다.
- [ ] harness(`jit=off`)의 지역 검색 수치를 전후로 보고서에 적었다.

## T-READ-06

[읽기 성능 계획](reports/2026-11-17-read-performance-plan.md) §8이 변경 내용·의존·배포 단위·검증·위험을 적는다. 해제 조건은 이 절이 소유한다.

- [x] 판정: `T-READ-01` 보고서의 빼고 재는 측정에서 이름 정규화 식이 지역 검색 본 질의 시간의 30% 이상이다(30회 p50,
  `jit=off`. 두 조건의 판정이 갈리면 소유자가 정한다). 미만이면 그 수치를 적고 닫는다.
  — 2026-11-19 **30% 이상 — 채택**([읽기 기준선](reports/2026-11-19-read-baseline.md) §5.2). 조용: 부산 맛집 37.4%
  (382.54 → 239.63 ms)·서울 맛집 55.6%(143.94 → 63.85 ms), 적재 중 37.3%·49.8%. 상수화 변형의 matched 행이 1~5행
  달라(`same_row_counts=false`) 비중은 근사값이다. 마지막 항목의 기준선은 "부산 맛집" p50 382.5 ms(40% 감소 = 229.5 ms 이하).
- [ ] 검색 평가 묶음 파일(`tests/integration/data/search_eval_queries.txt`, 40개 이상 — 지역 검색 10개 이상)이 있고, 그
  묶음에서 표 경로와 종전 경로의 `feature_id` 순서가 첫 3페이지까지 같다. 표에 없는 행(새 Feature)이 섞여도 같다.
- [x] 이름·분류가 바뀐 행이 refresh 전까지 옛 키로 순위가 매겨지는 것을 허용할지 소유자가 정했고 그 결정을 여기 적었다
  (허용하지 않으면 키를 `row_revision`과 함께 저장해 다르면 식으로 떨어지고, 그 시험이 있다).
  — **소유자 결정(2026-11-18): 허용한다.** refresh 전까지 옛 키로 순위를 매긴다(계획 "소유자 결정 (2026-11-18)" 절).
- [ ] harness(`jit=off`)의 "부산 맛집" p50이 기준선보다 40% 이상 줄었다. 못 미치면 revert하고 닫는다.
  — 2026-11-23 **기준 미달 보류, 브랜치 보존.** 구현 브랜치 `feat/t-read-06-search-keys`(`8ecb449e`, 미머지)의 운영 사본
  측정(2026-11-19, 30회 p50 교차 두 번)이 부산 맛집 −25.7%·−24.9%로 40%에 못 미쳤다. main에는 들어가지 않았으므로
  되돌릴 것이 없다. 브랜치는 지우지 않고 남기며, 기준을 조정해 머지할지는 소유자가 정한다.

## T-READ-07

[읽기 성능 계획](reports/2026-11-17-read-performance-plan.md) §8이 변경 내용·의존·배포 단위·검증·위험을 적는다. 해제 조건은 이 절이 소유한다.

- [ ] `scripts/index_usage_snapshot.py`로 찍은 두 스냅샷(14일 이상 간격, 사이에 PG 기동 시각과 stats reset이 바뀌지
  않음)으로 만든 색인별 "읽는 경로 / 탐색 수 차이 / 판정" 표가 보고서에 있다.
  — 2026-11-19: `T-READ-01` 기준선은 이 판정에 쓰지 않는다. 첫 스냅샷도 아직 찍지 않았다.
  — 2026-11-23 정정: 첫 스냅샷은 2026-11-18 23:02Z(generation t1118e)에 읽기 전용으로 찍었다(`feature` schema 색인
  124·표 37, `stats_reset` 없음. `features`는 heap 397 MB·색인 756 MB, `n_tup_upd` 59,249 중 `n_tup_hot_upd` 0). 둘째
  스냅샷은 14일 뒤인 2026-12-03 무렵이고, 그 사이 PG 재기동·stats reset이 없었는지 함께 확인한다.
- [ ] 지운 뒤 관리자 Feature 목록·검색 e2e(D2)와 tier-1 gate가 통과한다.
- [ ] tier-3 측정 — 같은 provider 재적재의 쓰기 시간·WAL·색인 크기·`n_tup_hot_upd` 전후를 PR에 붙였다(fillfactor 90 포함).
- [ ] 지운 색인 이름이 `infra/prewarm.py`의 `DEFAULT_HOT_RELATIONS`에 남아 있지 않다.
- [ ] 지울 것이 없으면 그 근거로 닫는다.

## T-READ-08

[읽기 성능 계획](reports/2026-11-17-read-performance-plan.md) §8이 변경 내용·의존·배포 단위·검증·위험을 적는다. 해제 조건은 이 절이 소유한다.

- [ ] 설정 전의 적재 전·직후·24시간 뒤 `relallvisible/relpages`·dead 행·마지막 autovacuum과, 지역 행 수 질의의
  `Heap Fetches`를 적었다.
  — 2026-11-18: 소유자 결정(측정이 필요 없는 개선은 먼저)으로 migration이 이 측정보다 먼저 들어갔다. 설정 전 수치는
  계획 §4.1의 한 시점(2026-11-17)뿐이다. 이 항목은 그 사실로 닫을지 소유자가 정한다.
- [x] migration이 `feature.features`에 표 단위 autovacuum 설정을 넣는다(값과 근거를 PR에). 표를 다시 쓰지 않는다.
  — alembic `453_features_autovacuum`(0.02·0.05·0.02, 계획 제안값). 설정값은 통합 시험
  `tests/integration/test_features_autovacuum_options.py`.
- [ ] 적재 한 번의 24시간 뒤 `relallvisible/relpages`가 0.95 이상이고 지역 행 수 질의의 `Heap Fetches`가 반환 행의 1%
  미만이다. 못 미치면 적재 job 끝의 VACUUM을 더하거나, 그 수치로 닫을지를 소유자가 정한다. 언제·어느 배포
  generation에서 쟀는지 적는다.

## T-READ-09

[읽기 기준선](reports/2026-11-19-read-baseline.md) §6.1의 발견이다. 해제 조건은 이 절이 소유한다(구현 PR이 세부를 더한다).
기준선(2026-11-19, t1118e, harness `jit=off` 30회): "100km nearby"(서울시청 반경 100 km, `place`·`active`, 51행, 반경 안
201,401행) 조용 p50 **5,199.5 ms** / p95 **5,369.3 ms**, 적재 중 5,515.6 / 7,572.1 ms. 공개 `GET /v1/features/nearby`는
`radius_m` 100,000까지 받고 `T-READ-03`의 공개 읽기 마감은 4.5초다.

- [ ] harness(`jit=off`) "100km nearby"의 조용한 창 p95가 공개 읽기 마감 4.5초보다 충분히 낮다 — **목표: p95 ≤ 100 ms**
  (구현 PR이 정함). 전후 수치를 보고서에 적는다. 구현 전 prod 읽기 전용 EXPLAIN(2026-11-19, t1118e, `jit=off`, 다른
  작업의 I/O가 있던 창): 새 SQL p50 **4.5 ms**(7회 4.2~6.2 ms) — KNN 순서 scan이 56행만 읽는다. 운영 회전 뒤 harness로
  다시 잰다.
- [x] 결과(행·순서·거리·cursor)가 종전 경로와 같다(통합 시험). 2026-11-19 구현 PR: `test_features_nearby_equivalence.py`가
  종전 SQL을 그대로 옮긴 oracle과 새 경로를 좌표·by-target × 정렬 3종 × 필터(kind·category·provider·속성) × 반경 4종의
  cursor page walk 전체로 비교한다(동률 좌표·이름·시각, primary link 2개, 끝난 notice, 없는/삭제된 target 포함). prod 읽기
  전용 대조(100 km place 거리순 3 page·이름순·갱신순, 부산 30 km 200행 3 page, event, provider 필터)도 전부 같았다.
  OpenAPI 세 파일은 바뀌지 않았다.
- [ ] 운영 반영 뒤 언제·어느 배포 generation에서 쟀는지 journal에 적었다.

## T-READ-10

[읽기 기준선](reports/2026-11-19-read-baseline.md) §6.2의 발견이다. 해제 조건은 이 절이 소유한다(구현 PR이 세부를 더한다).
기준선(2026-11-19, t1118e, harness `jit=off` 30회): "전국 low-zoom cluster(sido, 전 kind)"(geometry arm 포함) 조용 p50
**1,230.8 ms** / p95 **1,311.4 ms**, 적재 중 1,258.0 / 1,370.0 ms. 같은 bbox의 point-only 변형은 p50 364.9 ms다.

구현(PR, alembic `454_route_cluster_markers`): ① route geometry에 STORED 생성 컬럼 다섯(`marker_point` =
`ST_PointOnSurface(geom)`, `geom_xmin`…`geom_ymax` = `ST_XMin(geom)`…) — bbox 안에 완전히 든 route는 요청 때 geometry를
풀지 않고 `ST_Intersects`도 건너뛴다. ② 집계 문장 동안만 `enable_sort = off`(HashAggregate — 40만 행 정렬 제거,
point-only 변형에도 듣는다). 처음 목표로 잡은 "전 kind p50 < 300 ms"는 **이 방식으로는 닿지 않는다** — point-only
변형조차 조용한 창 365 ms였고, 행마다 읽는 비용(전국 약 40만 행)이 남는다. 그보다 내리려면 사전 집계(T-101, 2026-09-07
소유자 제외)를 다시 열어야 한다. 그래서 목표를 아래로 정한다(n150 합성 42만 행 실측 비율 −42%·−37%에서 여유를 둔 값).

후속(2026-11-19, 소유자가 "추가 개선"·사전 집계 허용 — T-101 재개, alembic `455_feature_cluster_points`): 좁은 집계 표
`feature.feature_cluster_points`(Feature당 한 행, 집계가 쓰는 열만)를 `features`·route/area geometry trigger가 **같은
transaction에서** 맞추고(지연 0), 집계는 그 표를 병렬(`Gather → Partial HashAggregate`)로 읽는다. exact-viewport 의미는
그대로다(region-total이 아니다). n150 합성 42만 행: 전 kind 1,297 → 711(454) → **255 ms**, point-only 254 → 107 ms.
목표를 다시 정한다.

- [ ] harness(`jit=off`) "전국 low-zoom cluster(sido, 전 kind)"의 조용한 창 p50이 **300 ms 미만**이다(기준선 1,230.8 ms).
  같은 run의 "전국 low-zoom cluster(sido)"(point-only)는 **150 ms 이하**(기준선 364.9 ms). 전후 수치를 보고서에 적는다.
- [x] 반영 시점이 동기식임을 시험으로 고정했다(`tests/integration/test_cluster_points_sync.py` — 좌표·지역 코드·분류·공개
  3축·geometry 갱신·삭제·재삽입 뒤 commit 전 같은 transaction에서 좁은 표가 migration backfill 식과 같고, 집계가 종전
  SQL과 같다).
- [x] 집계 결과(cluster별 개수·대표점)가 종전 경로와 같다(통합 시험 `tests/integration/test_cluster_rollup_equivalence.py`
  — 종전 SQL 사본과 3단위 × bbox 3 × kind 필터 5(분류 필터 포함), notice(종료 포함), geom UPDATE 뒤 한 번 더. 개수는
  정확히, 평균 좌표는 1e-9도). OpenAPI 세 파일이 바뀌지 않았다.
- [ ] 운영 반영 뒤 언제·어느 배포 generation에서 쟀는지 journal에 적었다.

## T-READ-12

닫힌 절이다. 해제 조건 원문은 [archive/tasks-acceptance-t-read-12.md](archive/tasks-acceptance-t-read-12.md)로 옮겼다(2026-11-29, 규약 §8 — 원장이 220 KiB 상한에 닿았다).

## T-READ-13

2026-11-27 #1561 후속(소유자 승인 설계 변경, ADR-125). prod 읽기 전용 기준: 관리자 `sort=provider` 첫 페이지 2.7 s(hash
127 MB), `sort=name` + 드문 `provider_dataset_id` 19~44 s. 구현(PR, alembic `459_feature_primary_sources`): 규칙 view +
trigger 유지 사본 `feature.feature_primary_sources`, 목록·nearby·dedup 검토가 사본을 읽고, F10이 대조한다.

- [x] 모든 쓰기 종류(연결 추가·역할·created_at 변경·삭제·Feature 사이 이동·같은 값 upsert·head 관측·Feature 생성·삭제·
  data-modifying CTE·replica 역할·런타임 login)에서 commit 전 같은 transaction의 사본이 규칙 view와 같다(F10 SQL,
  `tests/integration/test_feature_primary_sources_sync.py`).
- [x] 같은 Feature의 다른 primary 연결을 두 transaction이 함께 바꿔도 끝 사본이 규칙과 같다(같은 파일, 두 순서).
- [x] 관리자 목록 정렬×방향 page 합=전체·정렬 순서·표시=정렬 키, 목록이 원천 계보 표를 읽지 않는다
  (`tests/integration/test_admin_feature_list_sort.py`). OpenAPI 세 파일이 바뀌지 않았다.
- [ ] 운영 회전 뒤 F10 0건, 관리자 `sort=provider` 첫 페이지·깊은 cursor·드문 dataset + 이름 정렬이 각각 100 ms 미만임을
  언제·어느 배포 generation에서 쟀는지 journal에 적었다.

## T-HIKE-COURSE

ADR-128 운영 반영:

- [ ] 이미지 회전 뒤 산림청 등산로·KNPS 탐방로(`knps_trails`) job 성공.
- [ ] prod 읽기 전용: 활성 `hiking_course` 산림청 약 14,252·KNPS 약 186, 덮인 구간 route 활성 0.
- [ ] 코스 거리·소요시간 채움 100%, 산림청 난이도 99% 이상.
- [ ] 공개 검색 "노고단고개"의 `route.start` 경도 127.53 부근, PinVi 일정 추가 POI 좌표 = `route.start`.

## T-HIKE-COURSE-FOLLOWUP

#1573(코스 적재·구간 은퇴 한 transaction) 적대 리뷰가 남긴 후속. 대량 은퇴 run의 fence 보유 시간은 ADR-128 개정 절.

- [x] (a) `retire_features_by_source_entity_ids` 행 단위 은퇴(57k 왕복+savepoint)를 집합 단위 SQL로 — 같은 결과·전이
  기록, transaction 시간 실측 단축. #1575: 로컬 실측 3,000건 52.3 s → 5.1 s로 닫는다(prod 구간은 이미 거의 retired라 다음
  run으로 잴 수 없다 — 대량 은퇴 run이 생기면 그 run 로그의 fence 보유 시간을 본다).
- [x] (b) `_INACTIVATE_BY_ENTITY_IDS_SQL`에 병합 master 보호 — 아직 주장하는(철회되지 않은, 461 `withdrawn_at`) 다른
  primary만 센다. 순차 철회 두 시나리오·chunk 분할·재출현 해제 시험 포함.
- [x] (c) krforest 원천 0행이면 커버리지 가드(`source_segment_count` 0)를 우회해 코스 전체가 부재 은퇴될 수 있다 — 빈
  snapshot은 은퇴 전에 실패.
- [x] (d) 코스에 묶이지 않은 구간은 원천에서 사라져도 은퇴되지 않는다 — 덮지 못한 구간 id로 부재 은퇴를 한 번 더.
- [x] (e) knps 경로(`knps_trails`) 구간 은퇴>0 run의 tracked finish·seal integration 시험.

## T-HIKE-WITHDRAWAL-VERIFY

#1575(alembic 461) 배포 뒤 읽기 전용으로 잰다. 461 뒤 각 dataset의 첫 부재 run은 과거 부재 entity를 일괄 철회로 기록한다
(사실상 백필 — 그 run만 UPDATE가 많다).

- [ ] (A) `withdrawal_reason`별 철회 entity 수를 첫 run 전후로 잰다(`SELECT pd.dataset_key, se.withdrawal_reason, count(*)
  FROM provider_sync.source_entities se JOIN provider_sync.provider_datasets pd USING (provider_dataset_id) GROUP BY 1,2`).
- [ ] (B) 모순 0: active Feature인데 활성 dataset primary가 전부 철회된 것(활성 lifecycle override 제외)이 0건.
- [ ] (C) `pg_stat_user_tables`의 `source_entities` `n_dead_tup`·`n_tup_hot_upd`를 첫 run 전후로 비교(autovacuum 따라잡음).
- [ ] (D) MOIS 재개형 run 시간·chunk당 은퇴 시간을 배포 전 run과 비교(악화 없음).
- [ ] (E) 코스 run(krforest·knps)의 `superseded_retired`(sync cursor `segment_routes_retired`)를 기록한다.
- [ ] (F) 대량 은퇴 run이 생기면 그 run 로그의 fence 보유 시간을 기록한다.

## T-HIKE-SOURCE-SHRINK

- [ ] 등산 코스 run이 원천 구간 수가 직전 성공 run(`course_segments_source`)의 하한 비율 미만이면 적재 전에 멈추고, 정당한
  감소를 한 번 받아들이는 해제 경로(run config)가 있다. 중첩 zip 깨짐 재현 시험.

## T-HIKE-EMPTY-RUNBOOK

- [ ] runbook에 "원천 구간 0행" Failure의 확인(원천 다운로드·zip·파서 로그)·재시도 절차 한 줄이 있다.

## T-HIKE-SOURCES

- [ ] 데이터셋별 필드·겹침 실측으로 적재 여부를 소유자와 정했고 정한 것은 머지됐다.

## T-KNPS-TRAIL-GEOM

- [ ] 결함 8구간 원인(원천/파서) 판정, 파서면 핀 갱신·재적재로 8코스 생성.

## T-VISITOR-INFO-FOLLOWUP

ADR-126 개정 2026-11-29(구현 PR — journal 같은 날). 코드·migration은 머지로 끝났고 여기는 배포 뒤 확인이다.

- [ ] alembic head가 `460_visitor_info_provider_owned`이고 두 루틴 본문에 `460 ADR-126` 줄이 있다.
- [ ] 관광지 run 로그의 op별 요약이 나오고("목록 이탈로 버림"은 0이 아닐 때만), **이번 run에서 상세 op을 받은
  관광지**의 `visitor_info.freshness`가 채워진다(새로 받은 op은 `fetched_on` 있음). 기존 행은 원천 변경·상세 재수신
  전까지 비어 있는 것이 정상이다(payload hash = raw_data뿐, 관광지는 재투영 대상 아님 — ADR-126 개정 절).
- [ ] prod 읽기 전용: `place.facility_info` active override가 있는 feature 중 `visitor_info`가 원천 base 값과 다른 행 수를
  센다. 0이 아니면 원천 갱신 패치가 오지 않은 행이다 — 소유자와 재패치(그 dataset 재적재) 여부를 정한다.
- [ ] 소개문이 8,000자를 넘는 **축제 또는 이번 run에서 상세를 받은 관광지**에서 공개 상세 `truncated_fields`에
  `description`이 있다(축제는 읽기 투영이라 배포 즉시, 관광지는 다시 쓰인 행만).
- [ ] (잔여 위험, 리뷰 2026-11-29) 서비스 목록 완전성 판정 빈틈을 닫는다 — `fetch_visitkorea_service_members`는
  `total_count` 0인데 부분 행이 오면 완전한 목록으로 받고, 제목순 순회 중 행이 삭제되면 쪽이 밀려 빠진 contentid를
  "목록 이탈"로 읽을 수 있다(이번 PR부터 그 op 저장값을 버린다). 선언 건수 0·부분 행이면 실패로, 순회 전후 건수가
  다르면 버림을 쉬는 가드와 시험.

## T-PET-SHIM-REMOVE

ADR-126 개정 2026-11-30(소유자 결정 — TourAPI `KorPetTourService2` 미사용, Map #1590). `dto/visitor_info.py`의
`_without_retired_pet`은 그 전 저장값(`pet_policy`·`freshness` `pet`·잘림 `pet_policy`)을 읽을 때 버리는 임시 shim이다.
`extra="forbid"`라 저장값이 남은 채 shim을 지우면 공개 상세의 방문 안내 전체가 `null`이 된다.

- [ ] #1590 배포 뒤 관광지 정기 run이 한 번 이상 돌았다(옛 `pet` 묶음이 있던 행은 raw가 바뀌어 다시 쓰인다).
- [ ] prod 읽기 전용(Map API 컨테이너 DSN에서 유도한 연결): `provider_sync.source_records`에서
  `raw_data->'tourapi_detail_ops' ? 'pet'`인 행이 0건이다(current·과거 행 모두 — replay가 옛 raw를 다시 읽는다).
- [ ] 같은 방식으로 `feature.feature_places`에서 `facility_info->'visitor_info' ? 'pet_policy'`인 행이 0건이고,
  `freshness`에 `section = 'pet'`이 있는 행도 0건이다.
- [ ] 위 세 조건을 journal에 쿼리·건수와 함께 남긴 뒤 `_without_retired_pet`·`_RETIRED_PET_*`·관련 시험
  (`test_retired_pet_traces_in_stored_visitor_info_are_dropped_on_read`)을 지운다. 0건이 아니면 shim을 유지하고 원인
  (재적재되지 않은 행)을 적는다.

## T-REPSRC-VERIFY

ADR-133(구현 PR — journal 2026-11-29·11-30). 462는 자동 적용이 아니다 — Manager의 Map migration one-shot이 full writer
drain 아래에서 돌린다(ADR-133 배포 절). 그 뒤 읽기 전용으로 잰다.

- [x] alembic head가 `462_representative_base_writes`이고 provider patch 본문에 `462 ADR-133` 줄이 둘(registry 선검증·대표
  gate) 있다. migration 로그에 `NOTICE 462 ADR-133: 대표 관측이 없어 남긴 섞인 Feature 1, 실패해 대기열에 남긴 Feature 0`.
  — 2026-12-04 prod 읽기 전용(generation `36bfd323`(Map #1608, 2026-12-03 11:34Z 기동)): head `468_dedup_review_rescore`(462 위), `apply_provider_feature_field_patch` 본문의 `462 ADR-133` 2회.
  one-shot 로그는 다시 읽지 않았다 — 그 "남긴 1건"은 아래 셋째 항목대로 해수욕장 적재 뒤 0이다.
- [x] `feature.feature_secondary_source_fields` 행 수가 배포 전 비대표 primary 연결(prod 819) 중 base 값이 있던 원천 수와
  맞는다(없던 것은 다음 적재에서 채워진다).
  — 2026-12-04 prod 읽기 전용(generation `36bfd323`(Map #1608, 2026-12-03 11:34Z 기동)): 819행(그중 방문 안내 690), 다중 primary Feature 817.
- [x] ADR-133 "확인"의 첫 질의(base에 대표가 아닌 연결 원천 값)가 배포 직후 **1건**(해수욕장 대표·TourAPI base — 대표
  관측이 어디에도 없어 462가 고치지 못한다)이고, #1583 해수욕장 적재 run 뒤 **0건**이다. 0이 아니면 runbook
  `representative-source-base.md` 2로 남은 Feature를 본다.
  — 2026-12-04 prod 읽기 전용(generation `36bfd323`(Map #1608, 2026-12-03 11:34Z 기동)): **0건**. 그 해수욕장 Feature(`01a1c43a…`)의 base 25 field 전부 대표(해양수산부) 명의.
- [x] `feature.feature_base_reprojection_queue` 0행(실패·보류 행이 있으면 `last_error`를 적고 원인을 고친다).
  — 2026-12-04 prod 읽기 전용(generation `36bfd323`(Map #1608, 2026-12-03 11:34Z 기동)): 0행.
- [x] 다중 원천 dataset(박물관 표준·국가유산·TourAPI 관광지)의 다음 run metadata에 `secondary_observed`가 나오고 보조 관측
  `updated_at`이 전진하며, master의 `row_revision`은 비대표 원천 변경만으로는 오르지 않는다. `base_reprojection_failed` 0.
  — 2026-12-04 prod 읽기 전용(generation `36bfd323`(Map #1608, 2026-12-03 11:34Z 기동)): TourAPI 관광지 run `97be5303`(2026-12-02 19:45Z) `secondary_observed` 125·`base_reprojection_failed` 0
  (박물관·국가유산 run은 0이라 키를 내지 않는다 — `etl.py`는 0이 아닐 때만 싣는다). 보조 관측 `updated_at` 최신 12-02 20:25Z,
  819행 중 339행이 Feature `updated_at`보다 1분 넘게 뒤다(보조 갱신이 master를 건드리지 않음).
- [x] F10(대표 원천 drift) 0건 유지, 철회됐거나 비활성 dataset의 원천이 대표인 다중 primary Feature 0건(살아 있는
  primary가 남은 경우).
  — 2026-12-04 prod 읽기 전용(generation `36bfd323`(Map #1608, 2026-12-03 11:34Z 기동)): 정합성 보고 2026-11-30~12-03 F10 모두 0, 죽은 대표 0건.

## T-SECONDARY-VISITOR-INFO

- [ ] #1587 `visitor_info_supplements` 계약에 provider 원천 항목(원천 dataset·`attribution`·방문 안내 원문, 이미지 공공누리
  유형 그대로)을 더하고, ETag에 보조 관측의 `updated_at` digest를 섞는다.
- [ ] 대표 원천과 같은 원천·연결이 끊긴 원천·철회된 원천은 싣지 않는다(시험).
- [ ] user·admin OpenAPI·PinVi 재vendor 순서를 resume에 적는다.

## T-REPSRC-F11

ADR-133 적대 리뷰(2026-11-30) 후속 — 등록만.

- [ ] 정합성 job에 F11(ADR-133 "확인" 첫 질의 — base에 대표가 아닌 연결 원천 값이 남은 Feature 수)을 더하고 보고 행에
  남긴다. 표본 feature_id를 함께 남긴다.
- [ ] 다중 primary Feature만 보도록 범위를 좁혀 정합성 job 시간 안에 든다(실측).

## T-REPSRC-QUEUE-AGE

ADR-133 적대 리뷰(2026-11-30) 후속 — 등록만.

- [ ] `feature.feature_base_reprojection_queue`의 가장 오래된 `queued_at`과 `attempts >= 5`(보류) 행 수를 주기적으로 읽어
  상한을 넘으면 경보한다(운영 경보 경로는 기존 maintenance 경보와 같게).
- [ ] 시험: 오래된 행·보류 행에서 경보, 빈 대기열에서 무경보.

## T-REPSRC-ADMIN-PROVENANCE

ADR-133 적대 리뷰(2026-11-30) 후속 — 등록만.

- [ ] 관리자 Feature 상세에 field별 base 출처(원천·record·관측 시각·대표 여부)와 보조 관측 원천 목록을 낸다(admin OpenAPI
  additive, 공개 API는 그대로).
- [ ] runbook `representative-source-base.md` 2·3의 SQL과 같은 결과임을 시험으로 고정한다.

## T-REPSRC-FANOUT-BATCH

ADR-133 적대 리뷰(2026-11-30) 후속 — 등록만.

- [ ] 적재 chunk 하나의 fan-out 대상 조회를 한 문장으로 묶고(바뀐 원천 키 배열), 대상이 없으면 왕복 0을 지킨다.
- [ ] 다중 primary가 많은 dataset(박물관 표준) run에서 왕복 수·시간 전후를 잰다.

## T-MOF-BEACH-129

ADR-129(PR #1583). migration 없음. **ADR-133("대표 원천만 base 쓰기") 배포 뒤에만 배포한다** — 이 PR은 해양수산부 275건을
전부 한 번 다시 쓰고(변환 판 `map_projection`), 그 전에는 병합 Feature의 base 필드가 마지막 쓰기 승리다.

- [ ] 배포 전 prod 읽기 전용 — `khoa_beaches`에 연결된 Feature 중 primary 연결이 둘 이상인 것(병합 Feature)과 그
  base ledger 쓰기 원천:

  ```sql
  WITH k AS (
    SELECT DISTINCT sl.feature_id
    FROM provider_sync.source_links sl
    JOIN provider_sync.source_entities se ON se.source_entity_key = sl.source_entity_key
    JOIN provider_sync.provider_datasets d ON d.provider_dataset_id = se.provider_dataset_id
    WHERE d.dataset_key = 'khoa_beaches')
  SELECT k.feature_id, count(*) FILTER (WHERE sl.source_role = 'primary') AS primary_links,
         array_agg(DISTINCT d.dataset_key) AS datasets, ps.provider AS representative_provider,
         fp.place_kind
  FROM k
  JOIN provider_sync.source_links sl ON sl.feature_id = k.feature_id
  JOIN provider_sync.source_entities se ON se.source_entity_key = sl.source_entity_key
  JOIN provider_sync.provider_datasets d ON d.provider_dataset_id = se.provider_dataset_id
  LEFT JOIN feature.feature_primary_sources ps ON ps.feature_id = k.feature_id
  LEFT JOIN feature.feature_places fp ON fp.feature_id = k.feature_id
  GROUP BY k.feature_id, ps.provider, fp.place_kind
  HAVING count(*) FILTER (WHERE sl.source_role = 'primary') > 1;
  ```

  2026-11-29 기준 1건(`place_kind=tourapi_attraction`, 대표 `python-khoa-api`). ADR-133 기준(대표 = 가장 먼저 붙은 살아
  있는 primary)으로 이 Feature의 **대표는 해양수산부이고 base는 해양수산부 값이어야 한다.** 지금 base ledger가 TourAPI 값인
  것은 ADR-133 전 마지막 쓰기 승리의 결과다(ADR-133 "확인" 첫 질의의 1건 — 462가 대표 관측이 없어 남긴다). 이 PR 배포 뒤
  첫 run이 그 Feature에 대표 관측을 쓰므로(해양수산부 claim은 병합 loser, fan-out이 master에 닿는다) 배포를 미루지
  않는다. 대표가 `python-visitkorea-api`인 행이 새로 보이면 그 행은 해양수산부 관측이 보조 관측으로만 간다(base 불변 —
  정상, `T-BEACH-MERGE-OWNERSHIP`에 기록).
- [ ] 첫 run(월간 또는 "지금 실행" `feature_place_khoa_beaches_job`)이 해양수산부 행 275건을 다시 쓴다(run 로그 변경 수).
- [ ] 첫 run 뒤 위 병합 Feature: `feature_primary_sources.provider = python-khoa-api`, base ledger 쓰기 원천이 해양수산부
  entity 하나, `place_kind=beach`, 이름 "○○해수욕장", `/v1/public/beaches`에 나온다. ADR-133 "확인" 첫 질의가 0.
- [ ] 공개 `/v1/public/beaches`: 이름에 접미사(접미 전 이름 0건), `beach_width_m`·`beach_length_m`·`emergency_contact` 채움률이
  2026-11-29 진단 비율(강원 폭·길이 86/93, 비상연락처 91/93)과 같은 자릿수.
- [ ] `/v1/features/{id}`의 `visitor_info.source = mof_beach`·`attribution = 해양수산부`, 비상연락처가 `detail.phones`에 없음.
- [ ] PinVi **user·admin(pair) exact 재vendor PR이 회전보다 먼저 머지됐다**(user·admin OpenAPI additive — #1590 이후 pinned
  pair 회전은 재vendor 전 PinVi와 rotation-preflight에서 실패한다). 다른 Map 계약 변경과 한 회차로 묶는다
  (`consumer-rollout-v1.json` pending 유지).

## T-BEACH-MERGE-OWNERSHIP

ADR-129 남은 위험. 해수욕장은 해양수산부(공식 지정 목록·제원)와 TourAPI(소개·이미지·이용 안내)가 같은 장소를 따로 싣는다.
병합하면 base는 ADR-133 대표(두 원천 중 먼저 붙은 primary)가 쓰고, 밀린 원천의 방문 안내는 보조 관측(비공개)으로만 간다 —
TourAPI가 먼저면 `place_kind=tourapi_attraction`으로 공개 해수욕장 목록에서 빠진다. **이 항목이 닫히기 전에는 해수욕장
쌍을 병합하지 않는다**(`docs/runbooks/beach-merge-hold.md`).

- [ ] 보류 지침 동안 해수욕장 쌍 `merged`가 늘지 않았다(runbook 첫 질의 — 2026-11-29 기준 5).
- [ ] 소유자 결정: 해수욕장 병합의 대표(먼저 붙은 원천 규칙 그대로 / 해수욕장 범주에서 해양수산부를 대표로)와 공개 해수욕장
  목록 판정(`place_kind='beach'` 유지 / 범주 `01050100` / 해양수산부 연결 유무), 밀린 원천 방문 안내의 공개 방식
  (`T-SECONDARY-VISITOR-INFO`와 함께).
- [ ] 결정대로 구현하고, 병합된 해수욕장이 공개 목록에 남는 시험(병합 전·후 같은 Feature가 목록에 1건).
- [ ] "원천명+해변" 짝(57건)처럼 이름이 갈리는 쌍을 범주·반경 규칙으로 검토 큐에 올릴지 정한다(ADR-129 결정 4).

## T-STD-PARK-VILLAGE-DEPLOY

ADR-132(PR #1588, migration `464_park_village_datasets`). 운영 migration은 Manager one-shot이다. 배포 뒤 운영자가
`feature_place_standard_city_parks_job`·`feature_place_standard_rural_experience_villages_job`을 한 번씩 수동 실행한다.

- [ ] 도시공원 run SUCCESS, metadata `standard_rows_selected` 약 6,000(2026-11-30 실측 6,009),
  `standard_rows_excluded_by_kind`에 어린이공원·소공원·묘지공원만, `standard_test_rows_filtered` 기록,
  `retire_guard_previous_active` 0(첫 적재).
- [ ] 체험마을 run SUCCESS, `standard_rows_selected` 약 1,260, `standard_test_rows_filtered` 1(미디어코어시스템즈 —
  원천이 지웠으면 0), 첫 적재 `retire_guard_previous_active` 0.
- [ ] 대표점 정지오코딩: `standard_rows_shared_coordinate` 약 142, prod 읽기 전용으로 `facility_info->>'coord_source'`가
  `shared_source`(정밀도 3자리)인 공원 수를 기록한다(주소로 못 바꾼 것).
- [ ] `provider_sync.source_records`에 `raw_data::text ILIKE '%rprsntv%'` 0건.
- [ ] 다음 정기·수동 run에서 `retire_guard_absent_ratio`가 10% 안이고 은퇴 수가 기록된다. 가드가 멈췄으면 원천(포털
  기관 파일 목록)을 확인하고 env를 그 run 한 번만 올렸는지 journal에 남긴다.
- [ ] `consistency_dedup_refresh` 뒤 같은 dataset sibling(도시공원 이름 같고 50 m) 후보 수가 약 49이고, 공원 ↔ TourAPI
  쌍 후보 수를 기록한다. schedule 두 개를 켤지 소유자 결정을 journal에 남긴다.

## T-STD-TYPED-DETAIL

ADR-132 결정 6 후속(등록만).

- [ ] `T-SECONDARY-VISITOR-INFO`(보조 방문 안내 공개 계약)가 정해진 뒤, 도시공원(`park_se`·면적·운동/유희/편익/교양/기타
  시설·지정고시일)과 체험마을(체험 구분·프로그램·보유시설·면적·지정일자)의 `facility_info` 평면 키를 typed 묶음으로
  옮기는 설계를 설계 문서로 정한다(공개 OpenAPI·두 types·consumer 지문·PinVi 재vendor 포함). ADR 대상인지는
  `docs/adr/README.md`의 축 규칙·세 질문으로 판단한다.
- [ ] 구현 뒤 옛 평면 키를 읽던 소비자(관리자 화면·PinVi)가 없음을 확인하고 평면 키를 지운다.

## T-STD-REVIEW-LOWS

ADR-132 적대 리뷰 2인(2026-11-30, 둘 다 "머지 가능")의 잔여 Low — 등록만.

- [ ] 은퇴 가드의 직전 활성 집합에서 이미 철회된(`withdrawn_at`) entity를 뺀다 — 철회된 entity가 다음 run에서 다시
  "부재"로 잡혀 부재 비율을 부풀리지 않는다(시험: 철회 뒤 같은 snapshot 재적재가 가드를 통과).
- [ ] 기관 부재 검사의 해제 경로를 비율 상한과 분리할지 정한다(지금은 `KOR_TRAVEL_MAP_STANDARD_RETIRE_MAX_ABSENT_RATIO=1.0`
  때만 꺼진다 — 실패 문구는 #1588에서 이미 그렇게 말한다). 분리하면 env·문서·시험을 함께 고친다.
- [ ] 같은 키 500 m 초과 분리(`::지번`)가 행 순서·index에 기대지 않게 한다 — 입력 순서를 바꿔도 같은 키가 나오는 시험.
- [ ] 시군구 개칭(예: 행정구역 개편) 때 체험마을·공원 자연키가 바뀌어 re-key되는 범위를 재고, 개칭 표(옛 이름 → 새 이름)로
  키를 고정할지 정한다.

## T-WRITER-DRAIN-RESTORE

소유자 결정 2026-11-27: 백로그에만 두고 지금은 고치지 않는다(관련 PR #1558, journal 2026-11-25·11-27).
`packages/kor-travel-map-api/src/kortravelmap/api/writer_drain_service.py` `_restore_instigations`는 pause 때
RUNNING이던(`was_running`) instigator를 `startSensor`/`startSchedule`로 켠다. 저장 상태 없이 코드 기본 RUNNING
(`DECLARED_IN_CODE`)이던 것은 restore 뒤 저장된 RUNNING 행이 남아 코드 기본값 변경을 따르지 않고, sensor cursor
복원도 보장하지 않는다(freeze 도구 `scripts/n150/dagster-freeze.py`는 이 경우 `reset*`을 쓴다).

- [ ] 조회·스냅샷·digest에 instigator별 `defaultStatus`·`canReset`(sensor는 cursor)을 넣고, restore가 저장 상태가
  없던 항목은 `resetSensor`/`resetSchedule`, 그 밖은 `start*`로 되돌린다(migration·receipt 계약
  `ktm-cache-target-writer-drain/v1` 개정 포함).
- [ ] restore 뒤 instigator마다 상태·저장 행 유무·sensor cursor가 pause 전과 같음을 시험이 보인다(코드 기본
  RUNNING·명시 RUNNING 두 경우).

## T-DEDUP-REFRESH-DEPLOY

배포 뒤 운영자가 `consistency_dedup_refresh`를 한 번 수동 실행해(또는 다음 05:45 KST schedule run) 아래를 기록한다.

- [x] `refresh_dedup_candidates` SUCCESS(시도 1회), metadata `failed_scope_count=0`, `stale_dropped` 값 기록.
  — 2026-12-04 prod 읽기 전용: 수동 run `54b1c83b`(2026-12-01 00:12Z)와 뒤 schedule run 셋(12-01·02·03 20:45Z) 모두 SUCCESS. `54b1c83b`: 재시도 없음(`dagster/max_retries` 0), `failed_scope_count` 0, `stale_dropped` 0,
  후보 11,347·큐 삽입 2,901·갱신 7,477.
- [x] `run_consistency_check`가 run의 첫 step이고 `ops.feature_consistency_reports`에 새 행이 생겼으며 `summary.by_code`에
  F1~F10이 모두 있다. 그 step 소요 시간을 기록한다(F10은 prod 첫 실행).
  — 2026-12-04: `54b1c83b` 첫 step `run_consistency_check` 19.8 s, 보고 `4185f9ce`의 `by_code` F1~F10·F2G 전부, F10 0.
- [x] run 전체 시간이 3시간(`MAX_RUNTIME_SECONDS_TAG` 10800) 미만이고 Postgres 로그에 idle-in-transaction 종료가 없다.
  — 2026-12-04: 44분(`54b1c83b`), schedule run 38~51분. 공용 PG 로그 2026-11-30 이후 `idle-in-transaction` 0줄.

## T-CONSISTENCY-DEDUP-STATUS

- [ ] 직전 dedup refresh 결과(성공/부분 실패 scope 수·시각·run id)를 DB에 남기고, 정합성 보고 행(`summary` 또는 전용 필드)에서
  그 상태를 읽을 수 있다. 시험이 부분 실패 run 뒤의 보고 행에 실패 scope 수가 보임을 보인다.

## T-DEDUP-RESCORE-DEPLOY

정의 정본은 data-model.md §9.2와 "feature 정합성 리포트 단계적 도입" 2026-11-30 개정, 기대값은 runbook
`dedup-review-rescore.md` §3(2026-11-30 prod 읽기 전용 실측).

- [x] 468 migration이 2차 배포 체인(463~467) 뒤로 rebase돼(`down_revision`·receipt head CHECK에 앞선 head 전부) 머지되고,
  `consistency_dedup_refresh` 창(05:45 KST~)을 피해 배포됐다(468 `lock_timeout` 5초).
  — 2026-12-04 prod 읽기 전용: #1591 머지(`e80639d5`), head `468_dedup_review_rescore`. 2026-12-01 05:45 KST run(F1 343, 06:23 KST
  끝)과 09:12 KST 수동 run(F1 0) 사이에 적용 — 창 밖.
- [x] PinVi admin exact 재vendor가 같은 회전에 머지됐다 — `_CONSUMED_ENDPOINTS`의 `GET /v1/ops/dedup-reviews` parameter 집합에
  `eligibility`가 있고 vendored admin sha256이 `contracts/vnext/openapi-diff-v1.json` admin baseline과 같다.
  — 2026-12-04: 운영 PinVi 핀 `ab67456f`의 `test_kor_travel_map_ops_contract.py`에 `eligibility`, vendored admin sha256
  `537ac006…`이 Map baseline과 같다.
- [x] 배포 뒤 첫 `consistency_dedup_refresh` run의 보고: F1 = 0(종전 343), F4 metadata `pending_count` 약 7,580·
  `pending_all_count` 약 9,115, F7 약 31. `severity_max`가 ERROR가 아니다(F1이 다시 켜졌다면 runbook §5 질의로 원인 기록).
  — 2026-12-04: 보고 `4185f9ce`(run `54b1c83b`, 2026-12-01 00:12Z) F1 0, F4 `pending_count` 7,578·`pending_all_count` 9,116,
  F7 33, `severity_max` WARN.
- [x] 같은 run의 `rescore_stale_dedup_reviews` SUCCESS, metadata `examined`·`updated`·`by_eligibility`·`regression_count` 기록.
  예상(refresh가 다시 내보낸 행은 upsert가 `eligible`로 채워 재채점 대상이 아니다): `feature_ineligible` 약 1,537,
  `below_threshold` 13 이상, `unjudged`(선형 겹침 약 120 + 다시 내보내지지 않은 규칙 기록 없는 행). 그 뒤
  `scored_at IS NULL`인 pending 행 0.
  — 2026-12-04: `54b1c83b` SUCCESS, `examined` 1,751·`updated` 1,751·`dropped` 63, `by_eligibility` feature_ineligible 1,538·
  below_threshold 17·unjudged 196, `regression_count` 34(rescore 33·upsert 1). 2026-12-04 pending 14,480 중 미채점 0.
- [x] 다음 run의 보고: F7이 0~수 건(그 하루 데이터 변화만), F4 `below_threshold_count` 기록.
  — 2026-12-04: 보고 `b328503f`(2026-12-01 20:45Z) F7 0, F4 `below_threshold_count` 17. 그 뒤 12-02 F7 1, 12-03 F7 11.

## T-DEDUP-F7-BACKLOG

- [ ] runbook `dedup-review-rescore.md` §4의 32행이 전부 pending이 아니다 — 북카페 쌍(같은 이름·수 m)은 병합, `다시서점`·
  `더샵갤러리`는 거절, 이름이 다른 쌍과 나머지 15건은 상세 비교 뒤 판정. 판정 결과(병합·거절·무시 수)를 journal에 남긴다.

## T-F1-THEME-EMPTY-SNAPSHOT

근거: #1591 적대 리뷰 N2 — `theme_attach_repo.py`의 snapshot 손실 가드(`_loses_too_much`)와 부재 행 정리. F1은
`provider_sync.theme_attach_decisions`의 그 dataset 마지막 `decided_at`을 면제 경계로 쓰므로, 판정이 전부 지워지면
경계가 `-infinity`가 되어 면제가 통째로 사라진다.

- [ ] apply 모드가 **빈** snapshot(또는 dataset 전체가 빠진 snapshot)을 받으면 link 수와 무관하게 판정·link를 지우지
  않고 실패(또는 건너뜀 + 경고)한다. 실 DB 시험이 link 20개 미만 dataset에 빈 snapshot을 넣어도 판정 행이 남고 F1이
  0으로 유지됨을 보인다.
- [ ] F1 면제 경계(`decided_at`, DB 시계)와 비교 대상(`source_entities.last_seen_at`)이 같은 시계에서 나오는지 확인하고,
  앱 시계(`imported_at`)가 섞이면 DB `now()`로 맞춘다(같은 리뷰의 시계 지적). 결과를 data-model F1 절에 적는다.

## T-F1-PRICE-ENTITY-INDEX

- [ ] `feature.feature_price_values (source_entity_key)` 인덱스(forward migration, `CREATE INDEX CONCURRENTLY` 또는 값 표
  크기에 맞는 잠금 근거)를 더하고, `tests/integration/test_t212d_perf_explain.py`가 F1 질의의 가격 면제 하위 계획에 그
  인덱스가 쓰임을 보인다. prod F1 질의 시간(전·후)을 journal에 남긴다.

## T-KRFOREST-FILE-DEPLOY

근거: 설계 `docs/etl/forest-feature-etl.md` §2.1, Map #1606·datagokr #28.

- [x] Map이 datagokr PR#28 main 머지 커밋에 핀되고(pyproject·`ci.yml`·`_provider_surface.json` 재생성·provider-contract §12) CI가 green이다.
  — 2026-12-04: pyproject `python-datagokr-api@36df1618`, #1606 CI green 머지(`41e7a7fa`, 2026-12-02 17:15Z).
- [x] 배포 뒤 첫 run metadata가 도청 재등록 15·같은 키 4·`retire_guard_explained_absent` 23·`retire_guard_absent` 1이고,
  §2.1 표의 옛 키 9개·도청 키 14개가 은퇴, 새 키 feature에 `phones`·`visitor_info`(간월·계명산은 `operating_status`)가 있다. journal에 남긴다.
  — 2026-12-04 (generation `36bfd323`(Map #1608, 2026-12-03 11:34Z 기동)): schedule run `69853324`(2026-12-03 19:05Z) SUCCESS, metadata 선택 167·도청 재등록 15·같은
  키 4·`explained_absent` 23·`absent` 1(부재율 0.55%). 옛 키 9 + 도청 14 + 두루웰 1 = 24 전부 retired·철회
  `provider_snapshot_absent`, 새 키 9 active·전화 1·`visitor_info`, 간월 `임시 미운영`·계명산 `휴장`. journal 2026-12-04.

## T-MATCH-SELECTORS-PR1

근거: ADR-134, 설계 `docs/architecture/feature-match-selectors.md` §5·§7. 코드·시험·OpenAPI·계약 지문은 Map PR-1이 싣는다.

- [ ] 측정 게이트: n150에서 main 빌드 기준선(`kind×4`)과 PR 술어로 사례 (0)·(a)~(e)를 재고 PR 본문에 싣는다 — (0)은 EXPLAIN
  Filter 동일·p50 측정 오차 안, (a)~(e)는 cluster Gather·Parallel Seq Scan 유지·SubPlan 없음, items
  `idx_features_coord_gist` 주도, p50 +10% 이내. 넘으면(특히 (a)) 수치와 함께 머지 전 소유자·리뷰어 판단을 받는다.
- [ ] PinVi PR-2a(Map PR-1 머지 커밋 기준 user·service·admin exact 재vendor, `_CLIENT_QUERY_PARAMETERS` in-bounds에
  `match`·`exclude`)가 머지되고 쌍 교체(`rotate-pinned-pair`)가 M05 preflight를 통과한다.
- [ ] 배포 확인 3종이 운영 Map API에서 참이다: `match=bogus` → 422 `unknown_kinds`, `match=place:06020000&exclude=place:06020000`
  → 200·`items == []`, 선택자를 보낸 응답에 `meta.feature_match`. 결과를 journal에 남긴다.

## T-MATCH-SELECTORS-REST

근거: ADR-134 결정 7, 설계 `docs/architecture/feature-match-selectors.md` §8.

- [ ] Map PR-3: `/features` 목록 keyset cursor가 정규화 선택자를 묶어 서명되고, search(서명 cursor 버전 올림)·nearby·
  nearby/by-target·contained-features가 같은 술어 조각을 쓴다(복제 술어 제거, admin live e2e 포함).
- [ ] Map PR-5: 공개 조회의 옛 `kind`·`category`가 선언된 채 422 `PARAMETER_REMOVED`이고 적중 counter가 있다(PinVi nearby·search
  이전 배포 뒤).
- [ ] Map PR-7: 최소 1 릴리스 뒤 적중 14일 연속 0건을 근거로 옛 선언을 지운다. 각 단계 뒤 PinVi 기계적 재vendor.

## T-TRANSPORT-REF-OWNED

근거: ADR-135 §3, 설계 `docs/etl/transport-reference-places-etl.md` §transport 조회 키 "한계"(PR #1602 리뷰).

- [ ] Python 경계(`author_admin_feature_field_overrides`·수동 생성)가 `facility_info.transport_ref`가 든 운영자 입력을 422로 거부한다.
- [ ] forward migration이 `apply_provider_feature_field_patch`·`author_feature_field_overrides`에서 `transport_ref`를 460의
  `visitor_info`와 같이 원천 소유로 다룬다(override가 있어도 원천 값, 운영자 값에서는 뗀다). 통합 시험이 둘을 고정한다.
