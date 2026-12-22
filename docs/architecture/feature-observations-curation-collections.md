# Feature 관측과 큐레이션 collection — 설계 문서

> 이 문서는 **ADR-063**의 세부 설계다. 결정과 상태는 [ADR-063](../adr/063-feature-observations-curation-collections.md)이 정본이고, 아래의 번호 붙은 결정(`결정 N`·`§N`)도 ADR-063과 같은 효력을 가진다. 근거·대안의 전문과 세부 스펙·구현 기록은 이 문서가 정본이다.
> 아래 본문은 ADR에 있던 원문을 그대로 옮긴 것이며(2026-12-01), `결정 N`·`§N` 번호와 절 제목은 ADR 시절 그대로다 — 코드·문서의 `ADR-063 결정 N`·`ADR-063 §N` 인용은 이 문서의 같은 번호를 가리킨다.
> 본문의 상태 줄은 옮긴 날 기준 기록이다.
> 원 제목: Feature 관측과 큐레이션 collection을 분리한다

- 상태: accepted
- 날짜: 2026-07-13
- 결정자: human + Codex
- 관련: GitHub #665, T-230, ADR-069

## 컨텍스트

`feature.features`는 물리 장소의 현재 정본이지만 provider 원천과 큐레이션은 서로
다른 수명과 식별 규칙을 가진다. 운영 DB에는 이미 한 Feature에 여러 source record가
연결된 사례와 같은 좌표의 여러 Feature가 대량으로 존재한다.

기존 `feature.curated_features`는 테마·묶음 제목·장소 membership을 한 행에 담고
`(theme_id, feature_id)`를 유일하게 만들었다. 따라서 같은 장소가 `2023-2024
한국관광 100선`과 `2025-2026 한국관광 100선`에 동시에 포함되는 사실을 표현할 수
없었다. 큐레이션 지도는 `DISTINCT ON (feature_id)`로 대표 한 행만 남겨 서로 다른
테마와 회차를 숨겼다.

`provider_sync.source_records`는 payload 변경마다 새 행을 보존하지만
`source_links`도 record version마다 생긴다. 이 때문에 현재 provider 관측과 과거
payload 이력이 같은 배열에 섞이고, 기본 상세 조회가 현재값 전부를 안정적으로
정의하기 어렵다.

## 결정

### 1. Feature는 물리 장소 정본으로 유지한다

- 좌표가 같다는 이유만으로 Feature를 자동 병합하지 않는다. 같은 건물 안의 서로
  다른 업소처럼 동일 좌표가 정상인 경우가 있기 때문이다.
- 논리적으로 같은 장소라는 dedup 결정이 내려진 경우에만 master Feature로 병합한다.
- 서로 다른 Feature가 같은 화면 좌표에 있으면 지도는 기존 겹친 마커 선택 흐름으로
  모두 보여준다.

### 2. provider entity와 payload version을 분리한다

`provider_sync.source_entities`를 추가한다.

- identity는 `(provider, dataset_key, source_entity_type, source_entity_id)`다.
- `current_source_record_key`가 현재 immutable payload version을 가리킨다.
- `first_seen_at`, `last_seen_at`으로 entity 수명을 기록한다.
- `source_records`는 `source_entity_key` FK 아래 immutable 이력을 계속 보존한다.
- `source_links`는 Feature와 `source_entity_key`를 연결한다. 같은 provider entity의
  payload 변경은 link를 늘리지 않는다.
- 한 Feature에는 MOIS와 MCST처럼 여러 `primary` 관측이 동시에 존재할 수 있다.

기본 Feature 상세의 `observations[]`는 entity별 현재 record 전부를 반환한다. 과거
payload는 별도 cursor pagination 이력 API에서 반환한다. 같은 payload를 다시 관측한
시점도 현재성에 포함하므로 current와 이력 순서는 `last_seen_at`, `fetched_at`,
`imported_at`, record key 내림차순을 사용한다. 따라서 `A → B → A` 재관측에서도 마지막
관측 A가 current가 된다.

### 3. 큐레이션 collection과 item을 분리한다

`feature.curation_collections`는 다음을 소유한다.

- 안정 `collection_key`
- theme, title, `edition_key`, description
- source, 공개 범위, 상태, metadata

`feature.curation_items`는 collection의 공식 item과 기존 Feature의 선택적 연결을
소유한다.

- `UNIQUE (collection_id, external_item_id, external_component_id)` exact 제약
- 원천 item과 component 안정키, source record provenance, 순서, 표시 제목·요약
- 선정 상태, 관계, 재사용 정책, metadata
- collection과 item 각각 신뢰된 admin actor의 `created_by`, `updated_by`
- 공식 항목 자체는 항상 저장하며 기존 Feature를 확정하지 못한 경우 `feature_id`는
  null이다. 이 행은 공식 장소명과 주소 hint를 보존한다.

이에 따라 같은 Feature는 서로 다른 collection에 제한 없이 포함될 수 있고, 한 공식
선정 항목이 복합 장소라면 같은 `external_item_id` 아래 서로 다른
`external_component_id`를 여러 Feature에 연결할 수 있다. Feature는 component identity가
아니라 바뀔 수 있는 target이다.
같은 Feature가 한 collection의 서로 다른 하위 코스에 속할 때는 코스별 원천 item
안정키를 보존한다.

### 4. REST는 Feature aggregate와 collection을 정식 계약으로 제공한다

- Feature 단건과 batch의 각 Feature DTO는 `observations[]`, `curations[]`를 반환한다.
- 큐레이션 지도·목록은 Feature별 group과 모든 active membership을 반환한다.
- theme/source/edition 필터는 group을 고르는 `EXISTS` 조건이다. 선택된 group의
  `curations[]`는 관련 active membership 전부를 보존한다.
- Feature group은 `page_size`/`cursor`, collection 목록은
  `(updated_at DESC, collection_id DESC)` keyset `page_size`/`cursor`를 사용하며 모두
  한 페이지 최대 500건이다.
- public collection/item 및 Feature aggregate는 공개·게시·포함 상태만 반환하고 actor
  감사 필드를 제외한다. public `item_count`도 공개 포함 건수만 뜻하며 내부 후보·거절
  건수와 `public_item_count`는 노출하지 않는다. admin collection 상세는 미연결·비공개·보관 item까지 반환하며
  admin collection/item과 Feature 상세에는 `created_by`, `updated_by`를 포함한다.
- admin item은 단건 `PATCH`로 명시적 `feature_id=null`을 포함한 부분 수정을 지원하고,
  `DELETE`는 물리 삭제 대신 item을 보관한다.
- item `POST`는 create-only이며 같은 active identity는 409다. PATCH에서 계약상 nullable인
  필드 외에 명시적 `null`을 보내면 422다. public collection의 hidden/deleted Feature
  연결은 공식 표기만 남긴 미연결 item으로 투영한다.
- DB UUID 식별자는 API 경계에서 검증해 잘못된 값은 422로 거절한다. 생성·`PATCH`는
  active 상태만 허용하고 archive 전환은 `DELETE`로 단일화한다.
- `distinct_by_feature`처럼 데이터를 조건부로 버리는 옵션은 제거한다.

### 5. 큐레이션 CSV는 전용 원자적 import다

- 범용 offline Feature upload와 분리한다. 큐레이션 import는 Feature를 만들거나
  위치를 수정하지 않는다.
- CSV template에는 collection/theme/title/edition/source/item/component 안정키와 기존
  `feature_id` 또는 이름·주소 매칭 hint를 둔다. 좌표는 identity로 사용하지 않는다.
- 매칭 우선순위는 `feature_id` 정확 일치 → 정규화 이름+주소 유일 일치다.
- 0건 또는 2건 이상 후보는 `unmatched`/`ambiguous`로 반환하고 공식 항목은 미연결
  상태로 저장한다. 잘못된 Feature를 강제로 고르지 않는다.
- CSV 형식 오류는 전체 commit을 막고 rollback한다. preview와 commit은 같은
  정규화 결과를 사용한다.
- dry-run은 쓰기 없이 예상 `inserted`/`updated`/`removed`와 삭제 예정 item 전체를
  `removals[]`로 반환해 authoritative replace의 삭제 범위를 commit 전에 확인하게 한다.
- 이름 후보는 입력 행 전체를 `jsonb_to_recordset` 기반 한 번의 batch query로 매칭한다.
  명시한 `feature_id`는 정확히 조회하고, 이름은 대소문자 무시 정확 일치와 선택적 주소
  hint로 최대 3개 후보를 반환한다.
- commit은 파일에 포함된 collection을 원자적으로 replace한다. CSV에서 빠진 item,
  A→B 연결 변경, 연결↔미연결 변경을 함께 반영하고 `inserted`/`updated`/`removed`를
  반환한다. 같은 파일 재업로드는 세 값이 모두 0이고 관련 `updated_at`도 바꾸지 않는
  완전한 no-op이다.
- 한 파일 안의 동일 `(collection_key, source_item_key, source_component_key)`는
  commit 전에 거절한다. 한 공식 복합 장소의 component가 연결·미연결 상태로 섞이는 것은
  허용한다.
- Feature 후보 해소 뒤 실제 identity도 다시 검사한다. 같은 source item의 서로 다른
  component가 동일 Feature를 중복 참조하면 dry-run에 행 오류를 반환하고 commit 전체를 막는다.
- 여러 collection의 authoritative replace가 경합하지 않도록 import transaction은
  전용 advisory lock으로 직렬화한다. 대상 collection row lock은 UUID 정렬 순서로
  획득하고, 수동 item 추가·수정·보관도 해당 collection row를 먼저 잠근다. commit
  `removals[]`는 lock 안의 실제 `DELETE ... RETURNING` 결과라 `removed`와 일치한다.

### 6. 호환 계층은 만들지 않는다

현재 계약을 사용하는 외부 소비자가 없다는 사용자 결정에 따라 새 public/admin UI와
Feature aggregate는 collection/item 계약만 사용한다. DB migration은 기존 운영
큐레이션을 새 구조로 변환한다. 기존 source-rule 자동화 writer가 남아 있는 전환 기간에는
`curated_features` 변경 trigger가 collection/item을 즉시 동기화해 split-brain을 막는다.
신규 공식·수동 큐레이션의 정본은 collection/item이며 public 응답은 감사 주체를 노출하지
않고, admin write 감사 주체는 신뢰된 admin proxy context에서만 가져온다.

### 7. 표현력이 큰 데이터를 조용히 버리는 downgrade는 금지한다

0044 migration은 연결된 source entity에 immutable record가 둘 이상 있으면 downgrade를
거절한다. 새 entity link 하나만으로는 구 record별 link의 role·confidence·생성 시각을
정확히 복원할 수 없기 때문이다. 운영자는 이력을 먼저 export하고 명시적으로 정리한 뒤에만
구 스키마로 내릴 수 있다.

0045 migration의 downgrade는 기존 `curated_features`만으로 완전히 재구성할 수 있는
legacy collection/item에만 허용한다. 신규 collection, 수동 변경, 연결/미연결 membership,
collection actor 또는 legacy `selected_by`와 일치하지 않는 item actor처럼 구 flat overlay가
표현할 수 없는 행이 하나라도 있으면 PostgreSQL `P0001` 예외로 transaction 전체를 중단한다.
운영자는 먼저 데이터를 export하거나 명시적으로 정리해야 하며 migration이 이를 조용히
삭제해서는 안 된다.

## 근거

- collection과 membership을 분리하면 테마·회차 제목의 중복과 수정 이상을 없앤다.
- entity와 record version을 분리하면 현재 관측 조회가 index lookup으로 단순해지고
  payload history 보존과 충돌하지 않는다.
- Feature aggregate는 admin UI와 외부 REST가 같은 다중성 의미를 공유하게 한다.
- 좌표 자동 병합 금지는 동일 건물의 서로 다른 장소를 오합치하는 위험을 피한다.

## 결과(긍정)

- 같은 장소의 여러 연도·캠페인·provider 정보를 손실 없이 저장하고 한 번에 조회한다.
- 지도 marker 수와 상세 membership 수를 분리해 렌더 성능을 유지한다.
- 공식 CSV를 repo seed와 운영 import 양쪽에서 같은 계약으로 재사용한다.
- provider 현재값과 이력의 의미가 명확해진다.

## 결과(부정)

- migration이 source link와 기존 큐레이션 데이터를 변환해야 한다.
- curated REST/frontend/Dagster 내부 계약을 함께 바꾸므로 변경 범위가 크다.
- 목록 aggregate의 pagination을 먼저 Feature/collection key로 제한한 뒤 배열을 붙이는
  방식으로 구현하지 않으면 page 경계 오류가 생길 수 있다.

## 후속

- migration 전후 행 수와 orphan 여부를 통합 테스트로 검증한다.
- aggregate SQL은 실제 인덱스 사용을 `EXPLAIN` gate로 확인한다.
- Feature merge는 loser의 source entity link와 curation item을 master로 함께 옮긴다.
- n150 prod에서 공식 seed CSV를 적재하고 실제 중복 회차 Feature로 REST/UI live E2E를
  수행한다.

## 개정 (2026-07-18, ADR-069)

immutable entity/record 분리와 collection/item 결정은 유지한다. provider×dataset identity를 각
entity/record에 문자열로 반복하던 부분은 ADR-069의 DB-owned `provider_datasets` FK로 정규화하고,
record는 부모 entity의 identity를 중복 저장하지 않는다. curation lifecycle은 이 개정의 범위 밖이다.

## 개정 (2026-07-27, T-VN-H13b)

authoritative source 누락과 operator archive를 분리한다. CSV에서 빠진 item은 삭제하지 않고
`source_present=false`로 보존하며 재등장 때 제공자 파생 필드만 갱신한다.
`status`·`curation_relation`·`reuse_policy`와 archived tombstone은 operator-owned 상태다.
0065 시점의 `collection_id + external_item_id + feature_id` exact identity는
archived/NULL까지 포함한 DB unique로
한 행만 허용해 tombstone과 공개 active row의 공존을 원천 차단한다.

전환기 `curated_features` trigger도 물리 DELETE/INSERT 대신 같은 보존 규칙을 따른다.
legacy와 canonical 양쪽에 operator provenance를 두고, canonical 운영자 수정은 legacy 공개
표면에도 같은 transaction에서 역동기화한다. legacy DELETE 뒤 같은 `source_record_key`가 새
UUID로 재등장하면 기존 source-absent membership을 복원하되 archived tombstone은 보존한다.
source record가 없는 projection도 theme/source/feature의 durable external identity를 재사용한다.
`legacy_projection_id` deferrable FK와 partial unique가 projection과 item 관계를 명시하며,
Feature merge로 item UUID를 분리해도 관계를 잃지 않는다.

찾아가는 양조장과 100대 명산은 수집이 항목을 직접 넣는다(`infra/travel_collections.py`). 원천 기록이 바뀌면 항목의 `source_record_key`만 같은 원천 개체의 현재 기록으로 옮긴다.
이 키는 제공자 소유 필드다. 운영자가 고친 값과 연결 결정은 그대로 둔다. 원천의 연결이 항목의 Feature와 다르거나 항목이 제외·거절·보관 상태면 옮기지 않는다. 원천에서 빠진 항목은
시스템이 연결했고 운영자 소유 필드를 고치지 않은 것만 숨긴다. 숨길 항목이 20%를 넘으면(주소 표기가 바뀐 경우 포함) 숨기지 않고 적재째 되감는다. 분모는 이번 명단과
숨길 항목을 더한 수다(`core/snapshot_shrink.py`, 확인한 실행만 run tag `kor_travel_map.allow_snapshot_shrink=true`).

찾아가는 양조장은 수집할 때 기존 장소에 바로 연결하지 않고 새 장소로 넣는다. 같은 곳은 매일 도는 중복 탐지(`consistency_dedup_refresh`)가 TourAPI 관광지·체험마을과
300 m 안에서 비교해 검토 목록에 올리고, 관리자가 합치면 먼저 있던 장소가 남아 명단 항목이 그 장소를 가리킨다. 좌표가 없는 양조장은 비교되지 않으므로 직접 확인한다.
원천의 주소 칸에는 도로명과 지번이 섞여 있어 나눠서 묻고, 옛 시도 이름은 지금 이름으로 바꿔 묻는다. 식별 키는 원문 주소로 만든다.

Feature merge는 source presence를 OR하고 `source_updated_at`과 `operator_updated_at`을 각각
provider 필드와 operator override의 독립 revision으로 사용하며 tombstone을 최우선한다.
import는 advisory→Feature→collection→item, merge는 정렬한 master/loser
Feature→legacy→collection→item 순서로 진행한다. legacy cross-title 조회는 target collection 뒤
source collection parent를 잠그지 않고 item만 잠근다. `source_present=false`, 독립 operator
provenance, non-direct legacy mapping 또는 detached marker는 구 스키마가 표현할 수 없으므로
0065 downgrade는 해당 durable state가 있으면 `P0001`로 중단한다. 운영 중 revision write는 실제
쓰기 순서를 보존하기 위해 `clock_timestamp()`를 사용한다.

legacy collection key는 mutable `theme_slug` 대신
`legacy:<theme UUID>:<source UUID>:<md5(title)>`를 사용한다. 동일 key group의 복수 collection은
`:split:<collection_id>`로 operator state를 각각 보존한다. migration은 임의 admin key와 겹칠 수
있는 staging namespace를 만들지 않고 충돌 없는 최종 key를 직접 배정한다. runtime base key가
수동 collection에 선점되면 projection UUID별 key가 아니라 group-shared `:split:legacy` fallback을
사용한다. 0064 slug 재사용이 탈취한 active/archived projection은 명시적
`legacy_projection_id`로 원 theme/source에 복구한다. 반면 구 스키마에는 canonical-only item과
원 projection 사이의 durable owner link가 없다. external identity도 여러 theme가 같은 provider
record를 사용할 수 있어 owner 증거가 아니며 timestamp도 실제 owner 교체 시각이 아니다. 따라서
모든 legacy-marker collection의 canonical-only item은 owner를 추정하지 않고 원 payload 그대로
`draft/admin_only` migration quarantine에 보존한다. 이전 projection이 0065 전에 삭제된 경우도
같은 규칙이 적용된다. `metadata.migrated_from`은 admin PATCH로 지울 수 있었으므로 migration은
marker와 immutable `legacy:` collection key namespace의 합집합을 보수적 provenance로 사용한다.
`quarantine:`은 과거 theme slug에서 예약되지 않았으므로 broad prefix는 제외 근거가 아니다.
migration이 생성한 exact `legacy:quarantine:<UUID>` key와 immutable
`created_by='migration:0065'`가 모두 일치할 때만 재격리 후보에서 제외해
upgrade→downgrade→re-upgrade에서도 collection UUID·직접 원본 provenance·item 위치를 유지한다.
admin PATCH가 quarantine metadata에 `migrated_from`을 추가해도 upgrade·downgrade 양쪽 stable-key
rewrite가 같은 결합 증거를 제외해 key를 바꾸지 않는다.

merge가 충돌 해소용으로 archive한 legacy projection은 detached marker로 canonical source에서
영구 분리하고, legacy admin actor는 요청 body가 아니라 인증 principal에서만 받는다.
trigger-wide session flag는 두지 않으며 marker 생성은 canonical UUID mirror 부재·same-theme
master 존재·exact archive 전이를 DB가 직접 확인한 경우에만 허용한다.

## 개정 (2026-07-27, T-VN-H24)

0066부터 공식 source item과 펼쳐진 membership component를 분리한다. durable identity는
`collection_id + external_item_id + external_component_id`이고 `feature_id`는 nullable·mutable
target이다. 한 source item의 component가 연결·미연결로 섞이거나 나중에 다른 Feature로
재연결되어도 같은 `curation_item_id`, source absence와 operator 상태·감사 이력을 유지한다.
source에 현재 존재하는 active component 둘이 같은 non-null Feature를 참조하는 것은
`uq_curation_items_active_source_feature` partial unique로 거부한다.

CSV/API는 `source_component_key`/`external_component_id`를 명시한다. 단일 component의 기본값은
`primary`이고 복합 공식 항목은 `component-01`처럼 source 내에서 안정된 키를 사용한다.
0065 기존 canonical 단일 item은 `primary`, legacy projection 및 같은 source item의 다중 행은
UUID 기반 `legacy:<UUID>`로 무손실 백필한다. 첫 authoritative reimport는 동일 source
item·Feature target을 근거로 source에 현재 존재하거나 과거 누락된
`legacy:<UUID>` 행 자체를 새 component key로 승계해 UUID와 operator 상태·감사 이력을
유지한다. source에서 빠진 legacy 행은 `source_present=false`로 남으므로 새 current
component의 Feature target을 점유하지 않는다. 전환기 `curated_features` trigger가 만드는
신규 projection membership도 INSERT 시 projection UUID 기반 `legacy:<UUID>`를 사용해 같은 source record의
다중 Feature를 component unique와 충돌 없이 표현한다. 0065로의 downgrade는 여러 component가 구
feature-target identity에서
충돌하면 mutation 전에 중단한다.

operator가 보관한 `legacy:<UUID>` tombstone도 incoming component identity만 같은 행에
승계한다. source/provider 필드와 archive/operator 상태는 바꾸지 않으며, 승계된 exact tombstone이
같은 component의 자동 재삽입을 차단한다. 같은 source item·Feature target에 승계 가능한
`legacy:<UUID>` 행이 둘 이상이면 임의의 UUID나 operator 이력을 선택하지 않는다. preview와
commit은 동일한 명시적 오류로 mutation 전에 fail-close한다. 아직 commit되지 않아 row lock으로
보이지 않는 신규 collection도 theme upsert·create·import가 같은 transaction write-boundary
advisory lock에 먼저 진입한다. 그 안에서 여러 collection import는 key 정렬 순서로 잠근 뒤
Feature를 잠가 theme→key 또는 key→theme 역전과 create+add 교착을 함께 막는다.

Alembic은 여러 revision을 한 transaction에서 연속 실행할 수 있다. 0066은 component backfill 뒤
`SET CONSTRAINTS ALL IMMEDIATE`로 0065의 `INITIALLY DEFERRED` FK와 sync trigger event를 먼저
검사·소진하고 나서 `NOT NULL`·unique DDL을 수행한다. event 검증이 실패하면 같은 migration
transaction 전체가 원자적으로 중단되며 부분 전진하지 않는다.

## 개정 (2026-07-31, T-VN-H31R / #909)

CSV source row, Feature 후보, 운영자가 승인한 link를 서로 다른 사실로 분리한다.
`address_hint`는 후보 preview를 위한 비권위 evidence이며 그 자체로 current link를 만들지
못한다. current link는 CSV가 명시한 `feature_id` 또는 admin이 검토 후 승인한 append-only
decision만 가리킨다.

주소 후보는 JSON 직렬화 검색을 폐기한다. Unicode NFKC와 공백을 정규화한 뒤
`road`·`legal`·`admin`·`sido_name`·`sigungu_name`의 literal token만 읽고,
시도→시군구→읍면동→리 hierarchy를 같은 주소 field 안에서 보존한다. `%`와 `_`는
패턴 문법이 아니라 일반 literal이며 단어 내부 substring은 일치가 아니다. 행정구역 개편명은
versioned alias 표로 canonicalize하되 서로 다른 hierarchy evidence가 충돌하면 fail-close한다.
이 matcher는 이름 index로 좁힌 후보의 preview에만 쓰므로 검색 인덱스를 위해 원문 JSON을
중복 materialize하지 않는다.

성공한 authoritative import는 batch와 각 source row의 exact SHA-256 identity를 append-only로
저장한다. item은 current import row를 가리키며 원 payload와 구조화 provenance를 보존한다.
Feature link도 별도 append-only decision으로 actor/time/basis/resolver version/evidence와
대상 Feature를 기록한다. 현재 item의 `feature_id`와 decision pointer는 composite FK로 같은
item·target을 가리키도록 강제한다. revoke나 이전 row 재적용은 새 forward decision/import를
만들고 대상 item만 갱신하며 unrelated collection/item을 되감지 않는다.

기존 provenance 없는 link는 `legacy_unattributed`로 명시하고 공개 승인 근거로 사용하지 않는다.
#907 이후 unsafe resolver의 결과를 추정으로 정상화하지 않고 감사 대상으로 격리한다. 공식
seed는 새 계약으로 재적재해 explicit link와 행별 provenance를 다시 확정한다.

Feature merge도 이 경계를 우회하지 않는다. 현재 non-legacy accepted decision이 있는 active
membership만 master target의 `forward_recovery` decision으로 재승인한다.
`legacy_unattributed`·NULL·revoked link는 accepted pointer 없이 감사 대상으로 남는다.
duplicate loser membership은 link를 revoke한 archive tombstone으로 보존하고, loser provider
projection이 이기면 survivor 소유 merge import row와 trusted decision을 새로 append한다.
과거처럼 provenance가 참조하는 item을 물리 삭제하거나 current row와 다른 source projection을
조용히 만들지 않는다.

한 external item에 source에서 빠진 과거 component와 active component가 공존하는 정상
상태도 merge 입력이다. duplicate reconcile은 master×loser many-to-many join 결과에 갱신
우선순위를 맡기지 않는다. external item별 active canonical survivor와 provider winner를
`source_present`·archive 상태·source revision·UUID 순으로 하나씩 결정하고, 충돌하는 loser
current는 일반 move 전에 coalesce한다. source-absent 과거 component는 identity와 provenance를
유지한 master history로 이동하며 active `(collection, external_item, feature)`는 정확히 한
행만 남는다.

세 history table은 공통 DB trigger가 UPDATE·DELETE·TRUNCATE를 거부하고 batch→row 삭제도
`RESTRICT`한다. decision의 import row와 supersedes target은 composite FK로 같은 item에만
속하며 self-supersede를 금지한다. 공식 등대 seed는 admin multipart import에서 exact CSV와
결박된 sidecar를 hard-require하고, strict 검증한 각 행을 durable row provenance로 저장한다.
batch/current-row admin 조회와 stable cursor audit가 운영 검토·선택 재적용 근거를 제공한다.
