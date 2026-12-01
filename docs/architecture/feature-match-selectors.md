# 지도 조회 선택자 `match`/`exclude` — 설계 (ADR-134)

- 상태: PR-1(공개 `GET /v1/features/in-bounds`) 구현. 2026-12-01.
- 결정: [ADR-134](../adr/134-feature-match-selectors.md). 이 문서는 그 결정의 계약·SQL·시험·배포 정본이다.
  문법·오류 코드·상한·echo 형식은 ADR이 아니라 여기와 OpenAPI가 갖는다.
- 소비자 쪽(PinVi 탐색 지도 분류 칩, `kinds`/`category_groups` 번역, fail closed)은 PinVi
  `docs/architecture/explore-map-category-chips.md`가 갖는다.

## 1. 왜 바꾸는가 (사실)

- 옛 공개 필터는 `kind = ANY(:kinds)` **AND** `category = ANY(:categories)`(정확 일치)다. OR도, "음식점
  전체" 같은 상위 분류도 표현할 수 없다.
- 소비자가 응답을 직접 걸러 그 틈을 메우면 서버가 센 묶음(cluster) 개수와 항목 목록이 어긋난다. PinVi가
  주유소를 in-bounds 응답에서 빼고 있어서 이미 그렇다(PinVi `transport_place_overlap.py`).
- **묶음 개수와 항목 목록은 같은 서버 술어 하나에서 나와야 한다.** 이 설계의 모든 선택이 이 요구에서 나온다.

### 1.1 분류 카탈로그와 저장 값

- 정적 카탈로그 `PLACE_CATEGORY_DEFINITIONS`(`kortravelmap.category`)가 정본이다. 깊이 0은 `00000000`
  (미분류) 하나뿐이고 나머지는 깊이 1~4다. DB에는 카탈로그 표도 `features.category` FK·CHECK도 없다.
- 코드 체계는 `AABBCCDD`이고 없는 단계는 `00`이다. 카탈로그에는 "중간 단계가 `00`인데 뒤 단계가 0이 아닌"
  코드가 없다 — 그래서 `code[:2*depth]`가 하위 분류 전체의 접두다.
- 저장 값의 깊이는 원천마다 다르다(MOIS `02010100`·`02010000`, MCST `02000000`·`01000000` 등).
  `Feature.category`는 8자리 숫자만 검사하므로 **카탈로그 밖 코드도 저장된다**(대표 예 `99000000` — notice
  ·weather sentinel). 접두 판정은 이런 행도 맞게 다룬다(잎 코드 전개는 놓친다).

| kind | 저장 분류 |
|---|---|
| place | 카탈로그 전 계층 |
| event | 항상 `01090000` |
| notice / weather | `99000000` sentinel |
| price | 부모 장소 분류 상속(휴게소 유가 `06040101`, 퇴역 opinet `06020000`) |
| route / area | `01080500`·`01020103` / `01020101` 등 |

## 2. 계약 (PR-1: `GET /v1/features/in-bounds`만)

### 2.1 파라미터

- `match`, `exclude` — 둘 다 **반복 query**이고 생략할 수 있다. items·clusters 두 모드 모두에 같은 술어로
  걸린다.
- 선택자 문법: `<kind>` 또는 `<kind>:<8자리 카탈로그 코드>`. 코드는 **그 분류의 하위 분류 전체**를 뜻한다.
- `match`끼리는 **OR**, `exclude`에 맞는 feature는 `match`와 상관없이 빠진다(**제외 우선**).
  - `match`가 없으면 "모든 kind − 제외"다.
  - `match`가 `exclude`에 완전히 포함되면 200 빈 결과다(예: `match=place&exclude=place`).
- `provider`·`attribute`와는 AND로 직교한다.
- Query 선언에는 `pattern`·`maxItems`를 두지 않는다. 검증은 코드에서 한다 — Query 선언 위반은
  `details={"errors": …}`로만 나가 아래의 커스텀 `details`가 실리지 않는다(`place_attribute_params`와 같은 방식).
- 옛 `kind`·`category`는 전환 기간 동안 그대로 동작한다. **한 요청에 옛 계열과 새 계열을 섞으면 422**다
  (두 계열의 결합 의미를 정의하지 않는다).
- `GET /v1/features`(평면 목록)·search·nearby·by-target·contained-features는 PR-1 범위 밖이다(§8).

### 2.2 검증 (모두 422 `VALIDATION_ERROR`, problem+json `details`)

검사 순서는 개수 → 문법 → kind → 분류 코드이고, 처음 실패한 단계의 값 전부를 싣는다.

| 조건 | `details` |
|---|---|
| 중복 제거 뒤 `match` > 16 또는 `exclude` > 16 | `{"max_items": 16, "received": n}` |
| 빈 문자열, 문법 불일치(앞뒤 공백 포함 — 값을 다듬지 않는다, 전각 숫자 등) | `{"invalid_selectors": [...]}` |
| kind가 `FeatureKind`가 아님 | `{"unknown_kinds": [...]}` |
| 코드가 카탈로그에 없음(`99000000` 포함) | `{"unknown_categories": [...]}` |
| 깊이 0 코드 `00000000`(match·exclude 모두) | `{"unknown_categories": ["00000000"]}` |
| 옛 계열(`kind`·`category`)과 새 계열을 한 요청에 섞음 | `{"conflicting_parameters": [...]}` (보낸 이름 정렬) |

- 카탈로그에 있는 코드는 **활성·비활성을 모두 받는다.** 접두의 뜻이 잘 정의되기 때문이다.
- 검증은 DB를 읽지 않는다(카탈로그는 코드 상수).

### 2.3 정규화와 echo

- 정규화는 **중복 제거와 코드포인트 순 정렬뿐**이다. 선택자 원문을 바꾸지 않고, 포함 관계
  (`place` ⊇ `place:02010000`)도 지우지 않는다(합집합이라 결과가 같다).
- 정규화된 목록이 응답 `meta.feature_match = {"match": [...], "exclude": [...]}`다. 두 키는 늘 있고(없으면
  빈 배열), `match`나 `exclude`를 보낸 요청에서만 채운다. 옛 파라미터 요청과 필터 없는 요청은 `null`이다.
- 이 정규화는 **계약**이다. 소비자는 보낸 선택자와 **집합으로** 비교해 다르면 결과를 쓰지 않는다(fail
  closed — 옛 Map이 모르는 query를 조용히 버리는 경우를 막는다).
- `Meta`는 모든 REST 표면이 공유하므로 `feature_match`(기본 null)가 user·service·full-admin OpenAPI에 함께
  실린다. in-bounds 밖에서는 항상 null이다.

### 2.4 코드 위치

| 자리 | 역할 |
|---|---|
| `kortravelmap.category.category_subtree_prefix(code)` | 카탈로그 깊이로 `code[:2*depth]`. 카탈로그 밖·깊이 0은 `ValueError` |
| `kortravelmap.core.feature_match` | `FeatureSelector`·`FeatureMatch` 값 객체, `parse_feature_match`(검증·정규화), `effective_kinds`, `echo()` |
| `kortravelmap.infra.feature_repo` | `_feature_match_filter_sql`(술어 조각), `feature_match_binds`(바인드), `features_in_bbox`·`cluster_features_in_bbox`의 `feature_match` 인자, cluster 갈래 판정 |
| `kortravelmap.api.feature_match_params` | Query 선언(description만), `resolve_feature_match` — 422 변환·혼용 거절 |
| `kortravelmap.api.response` | `FeatureMatchMeta`, `Meta.feature_match`, `make_meta(feature_match=…)` |

## 3. 접두 helper와 카탈로그 변경 절차

- `category_subtree_prefix`는 기존 private helper 둘(`category/_presentation._category_prefix` — 검색 순위,
  `core/search_region._category_prefix` — 지역 검색)과 **깊이 1 이상에서 같은 값**을 낸다. 깊이 0에서는 둘이
  `"00"`·`"00000000"`으로 갈리고 새 helper만 거절한다. 두 helper는 각자 용도에 남긴다.
- 전개는 요청마다 Python에서 한 번 한다. SQL은 접두로만 비교한다.
- 시험은 카탈로그를 **런타임에 순회**한다(건수를 하드코딩하지 않는다): ① B ≠ A인 모든 쌍에서 "B가 A의
  `parent_code` 사슬상 자손 ⇔ B가 `category_subtree_prefix(A)`로 시작"(A 깊이 ≥ 1), ② 깊이 ≥ 1에서 세
  helper가 같음, ③ 깊이 0과 카탈로그 밖 코드는 예외.
- **카탈로그 코드가 공개 필터 계약의 일부가 된다.** 코드의 비활성화는 계약을 깨지 않는다(받아들인다).
  번호 변경·삭제는 선택자 소비자를 깨는 변경이다 — `contracts/vnext/consumer-rollout-v1.json`의 소비자
  전환 절차를 따른다: ① 새 코드를 먼저 더하고(옛 코드 유지), ② 소비자(PinVi 칩 상수 등)를 새 코드로 옮겨
  배포하고, ③ 옛 코드 선택자 적중이 없음을 확인한 뒤 옛 코드를 지운다. 지우는 PR은 422 `unknown_categories`
  가 새로 날 수 있음을 PR 본문에 적는다.

## 4. SQL

### 4.1 바인드 (일곱 개)

| 바인드 | 담는 것 | PinVi 기본(전체) 요청 | `{음식점}` |
|---|---|---|---|
| `whole_kinds` | 코드 없는 match 선택자의 kind | `{event,notice,place,price}` | NULL |
| `cat_prefixes` | 코드 있는 match 선택자의 분류 접두 | NULL | `{0201}` |
| `cat_kinds` | 코드 있는 match 선택자의 kind | NULL | `{place}` |
| `cat_keys` | `kind:접두` | NULL | `{place:0201}` |
| `excl_prefixes` | exclude 선택자의 접두. kind 전체 제외면 `''` | `{0602}` | `{0602}` |
| `excl_kinds` | exclude 선택자의 kind | `{event,notice,place,price}` | `{place}` |
| `excl_keys` | `kind:접두`. kind 전체 제외면 `kind:` | `{event:0602,notice:0602,place:0602,price:0602}` | `{place:0602}` |

**builder 불변식**(`feature_match_binds`, 단위 시험으로 고정):

1. 쓰지 않는 갈래의 바인드는 **NULL**이다. 빈 배열 `{}`을 넣지 않는다 — 빈 배열이면 "match 없음" 가드가
   거짓이 되고 `= ANY('{}')`도 거짓이라 모든 행이 걸러진다.
2. (`cat_prefixes`, `cat_kinds`, `cat_keys`)와 (`excl_prefixes`, `excl_kinds`, `excl_keys`)는 묶음째 NULL이거나
   묶음째 비어 있지 않다.
3. 모든 exclude 선택자는 key 하나를 낸다 — 분류가 있으면 `<kind>:<접두>`, kind 전체면 `<kind>:`.
4. kind 전체 제외는 `excl_prefixes`에 빈 문자열 `''`도 넣는다. 컬럼 먼저 검사가 `category ^@ ''`로 통과해야
   하기 때문이다(key만 넣으면 제외가 조용히 사라진다).
5. match의 kind 전체 선택자는 `whole_kinds`로만 간다. cat 갈래에 빈 접두를 넣지 않는다.
6. 배열은 중복 없이 코드포인트 순이다.

`feature_match_binds()`(인자 없음)는 일곱 키 모두 NULL이다. **이 SQL을 직접 바인드하는 호출자는 이 dict를
펼쳐 넣는다**(`**feature_match_binds()`): `scripts/perf_tier2_release_harness.py`, `tests/integration/perf_gate.py`,
`test_t212d_perf_explain.py`, `test_cluster_rollup_equivalence.py`, `test_in_bounds_completeness.py`,
`test_public_features_view.py`. 단위 시험이 "조각의 바인드 이름 집합 = helper 키 집합"을 고정한다.

### 4.2 술어 (`_feature_match_filter_sql`, `_bbox_attribute_filter_sql` 안)

```sql
  AND (
    (CAST(:whole_kinds AS text[]) IS NULL AND CAST(:cat_keys AS text[]) IS NULL)   -- match 없음
    OR (
      CAST(:whole_kinds AS text[]) IS NOT NULL
      AND {a}.kind = ANY (CAST(:whole_kinds AS text[]))
    )
    OR (
      CAST(:cat_keys AS text[]) IS NOT NULL
      AND {a}.category ^@ ANY (CAST(:cat_prefixes AS text[]))
      AND {a}.kind = ANY (CAST(:cat_kinds AS text[]))
      AND ({a}.kind || ':' || {a}.category) ^@ ANY (CAST(:cat_keys AS text[]))
    )
  )
  AND (
    CAST(:excl_keys AS text[]) IS NULL
    OR (
      {a}.category ^@ ANY (CAST(:excl_prefixes AS text[]))
      AND {a}.kind = ANY (CAST(:excl_kinds AS text[]))
      AND ({a}.kind || ':' || {a}.category) ^@ ANY (CAST(:excl_keys AS text[]))
    ) IS NOT TRUE
  )
```

- **갈래마다 바인드 가드**: 안 쓰는 갈래는 custom plan에서 상수로 접혀 사라진다.
- **접두 검사는 컬럼 먼저**: `category ^@ ANY(접두)` → `kind = ANY` → 연결 문자열. 대부분의 행이 앞 두 검사에서
  탈락해 문자열 연결을 하지 않는다. 마지막 검사가 (kind, 접두) 짝을 정확히 판정한다 — 구분자 `:` 때문에
  kind끼리 엉키지 않는다(`place:0201`과 `price:0201`).
- **exclude는 NULL-safe**다(`IS NOT TRUE`).
- 이 조각 **하나**를 items 두 변형(`_FEATURES_IN_BBOX_SQL`·`_WITH_GEOMETRY_SQL`, 별칭 `f`)과 cluster 모든 갈래
  (`_cluster_bbox_sql`의 point·bbox 안 geometry·bbox를 가로지르는 geometry·notice, 별칭 `cluster_point`/`f`)가
  쓴다. `feature.feature_cluster_points`의 `kind`·`category`(NOT NULL)는 트리거가 `features`와 같은 transaction에서
  맞추므로 "cluster 합 = 행정코드 있는 items 후보 수" 불변식이 그대로다.
- 옛 `:kinds`/`:categories` 줄은 옛 파라미터가 사라질 때까지 남는다(§8).
- 새 조각에 `ST_Transform`·상관 subquery가 없다(ADR-012, cluster parallel scan 유지). `^@ ANY`와 `||`는
  parallel-safe다. 새 인덱스는 두지 않는다.

### 4.3 cluster 갈래 판정

- **실효 kind** = 옛 `kind`가 있으면 그것, 없으면 `match` 선택자의 kind 집합. `exclude`는 실효 kind를 넓히지
  않는다(exclude만 있으면 제한 없음).
- 실효 kind가 제한 없음이거나 route·area를 포함할 때만 geometry 갈래 SQL을 쓴다. 나머지는 point 전용(#1455).
  옛 `kind=place`, `match=place`, `match=place:02010000`은 모두 point 전용이다.

### 4.4 접힘과 계획

| 요청 | custom plan에서 남는 것 |
|---|---|
| 선택자 없음(옛 `kind×4` 포함, 일곱 바인드 모두 NULL) | **조각 전체가 사라진다 — Filter가 조각 도입 전과 같다** |
| kind 전체 선택자만 | `kind = ANY(:whole_kinds)` 하나 |
| 분류 선택자만 | cat 갈래만 |
| exclude 없음 | exclude 절이 사라진다 |

- 시험(`tests/integration/test_feature_match_in_bounds.py`): 선택자 없는 요청의 `EXPLAIN (VERBOSE, COSTS OFF)`
  전체가 같은 SQL에서 조각을 뺀 것과 글자까지 같다 — items 두 변형, cluster point 전용·전체, 옛 `kind×4`와
  kind 없음. 대조군으로 선택자가 있으면 `^@`가 Filter에 남는다.
- cluster 경로는 `force_custom_plan`이라 늘 접힌다. items 경로는 같은 연결에서 여러 번 돈 뒤 generic plan을
  고를 수 있고, 그때는 가드가 런타임에 단락된다(결과는 같다).
- `kind = ANY(…)`는 kind MCV 선택도를 준다. 연결식에는 통계가 없다. 주의할 곳은 items의
  `ORDER BY feature_id LIMIT`이 PK 순 scan으로 뒤집히는 희소 선택이다 — §5 측정으로 본다.

## 5. 측정 게이트 (PR 본문에 첨부)

- 도구: n150 합성 42만 행 + 운영 DB 읽기 전용 측정. 운영 DB 측정 스크립트는 `BEGIN READ ONLY` 안에서
  main 모양 술어와 PR 모양 술어를 번갈아 재고 p50을 낸다(PR 본문에 위치·결과를 싣는다).
- 기준선: **main 빌드의 `kind=place&kind=event&kind=notice&kind=price` 요청.**
- 사례: (0) 옛 `kind×4` 요청을 PR 빌드에서, (a) 전국 sido — `match` 4 kind + kind별 주유소 `exclude` 4개,
  (b) 전국 sido `match=place:02010000`, (c) sigungu zoom 10 `{event, place:02010000, place:02020000}`,
  (d) items zoom 14 도심 `{place:02020000}`, (e) items zoom 14 산간 `{place:03000000}`(희소).
- 통과 기준: (0) EXPLAIN Filter가 main과 같고 p50이 측정 오차 안. (a)~(e) cluster EXPLAIN에 Gather·Parallel
  Seq Scan 유지·SubPlan 없음, items EXPLAIN이 `idx_features_coord_gist` 주도. p50 목표는 기준선 +10% 이내.
- **(a)는 목표를 넘을 수 있다**(리뷰 합성 실측: 집계만 65 → 100 ms). 넘으면 수치를 PR 본문에 싣고 머지 전에
  소유자·리뷰어 판단을 받는다. 기준을 조용히 낮추지 않는다 — exclude 행 필터는 묶음과 항목을 맞추는 데 필요한
  비용이다(정확성이 실측 성능보다 앞선다).

## 6. 시험 (Map PR-1)

| 층 | 파일 | 내용 |
|---|---|---|
| unit | `tests/unit/test_feature_match.py` | 문법·kind·카탈로그 밖(`99000000`·`02019900`)·`00000000` 거절, 비활성 코드 수락(가짜 비활성 항목 주입), 정규화·echo, 16 상한(중복 제거 뒤), 카탈로그 순회 접두 3종, builder 불변식 6, 바인드 이름 = helper 키, 조각 공유, 갈래 판정 |
| API | `packages/kor-travel-map-api/tests/test_features_in_bounds_match.py` | 422 problem+json 커스텀 `details`, 두 모드 echo, 옛 파라미터 동작·echo 없음, 혼용 422, OpenAPI에 pattern·maxItems 없음 |
| integration | `tests/integration/test_feature_match_in_bounds.py` | 설계 의미표 행마다 items(두 변형) = 참조 구현 = 읍면동 cluster membership, sido 합, `exclude=notice`, `match=place&exclude=place`, 카탈로그 밖 `02019900` 포함·`02000000` 제외, 갈래 판정(ST_Intersects 호출 수), EXPLAIN 접힘 |
| integration | `test_cluster_rollup_equivalence.py`·`test_in_bounds_completeness.py` | 선택자 판으로 확장(오라클 SQL = 좁은 표 = 요청 경로, exact 공간 universe) |

## 7. 배포

- 마이그레이션·데이터 변경이 없다.
- OpenAPI user·service·full-admin bytes가 모두 바뀐다(`Meta` 공유). PinVi는 vendoring한 스냅샷·M05 쌍 계약으로
  Map을 고정하므로 **PinVi 재vendor(PR-2a)가 먼저 머지돼야 쌍 교체가 된다.**
- 순서: Map PR-1 머지 → PinVi PR-2a(기계적 재vendor) 머지 → 쌍 교체(`rotate-pinned-pair`) → **배포 확인 3종** →
  PinVi PR-2b(기능) 머지·교체 → PinVi live spec.
- **배포 확인 3종**(쌍 교체 직후, 공개 키로 Map API를 직접 부른다):
  1. `GET /v1/features/in-bounds?…&match=bogus` → 422, `details.unknown_kinds == ["bogus"]`.
  2. `…&match=place:06020000&exclude=place:06020000` → 200, `data.items == []`.
  3. 선택자를 보낸 응답에 `meta.feature_match`가 있다(정규화된 echo).
- (PR-1, PR-2a) 쌍은 오늘과 같다 — PinVi가 옛 `kind×4`를 보내고 그 요청의 Filter는 main과 같다(§4.4).
- 롤백: (PR-1, PR-2a) → 이전 쌍은 둘을 함께 되돌린다. 옛 파라미터가 살아 있는 동안 PinVi 기능 PR만 되돌려도
  계약상 안전하다.

## 8. 옛 파라미터 전환 단계

| 단계 | 저장소 | 내용 |
|---|---|---|
| PR-1 | Map | in-bounds 선택자·echo(이 문서). 옛 `kind`·`category` 유지, 혼용 422 |
| PR-3 | Map | `/features` 목록(선행: 정규화 선택자를 묶은 **서명 keyset cursor**), search(서명 cursor 계약의 `categories` → 선택자, 버전 올림), nearby, nearby/by-target, contained-features를 같은 조각으로. admin frontend 공개 nearby 호출 이전 + admin live e2e. 같은 모양의 복제 술어(search·이름 검색·nearby)를 이 조각으로 바꾼다 |
| PR-5 | Map | 모든 공개 조회에서 옛 `kind`·`category`를 선언한 채 422 `PARAMETER_REMOVED`로 막고 적중 counter를 단다. 혼용 422 규칙을 없앤다(PinVi nearby·search 이전 배포 뒤) |
| PR-7 | Map | 최소 1 릴리스가 지나고 적중이 14일 연속 0건이면 옛 선언을 지운다. 판정 근거를 PR 본문에 적는다 |

각 Map 단계 뒤에는 PinVi 기계적 재vendor가 따른다. PR-5 배포 뒤에는 PinVi 기능 PR 이전으로 롤백할 수 없다 —
배포 영수증에 그 창이 닫힌다고 적는다.
