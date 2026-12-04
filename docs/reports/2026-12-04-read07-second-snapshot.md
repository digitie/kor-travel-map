# T-READ-07 둘째 스냅샷 — `feature.features` 색인 정리와 HOT (2026-12-04)

[읽기 성능 계획](2026-11-17-read-performance-plan.md) §8 `T-READ-07`의 판정 기록이다. 해제 조건은
[`docs/tasks-acceptance.md`](../tasks-acceptance.md)의 같은 ID 절이 소유한다.

- 상태: 측정·판정 완료, 구현(alembic 469) PR, 운영 회전 대기.
- 측정은 읽기 전용이다 — READ ONLY transaction 안에서 통계 view·catalog만 SELECT하고 ROLLBACK했다.
  운영 DB·설정은 바꾸지 않았다.
- 원자료: [`2026-12-04-read07-second-snapshot/`](2026-12-04-read07-second-snapshot/)
  `snapshot-1-20261118T2302Z.json`·`snapshot-2-20261203T2345Z.json`(`feature` schema 전체 색인·표).
  비밀값·호스트 경로는 없다. 둘째 스냅샷을 낸 프로그램은 [`scripts/index_usage_snapshot.py`](../../scripts/index_usage_snapshot.py)로
  저장소에 넣었다(첫째는 같은 열의 부분집합 — 아래 §2).

## 1. 결론 먼저

1. **창 15.0일**(2026-11-18 23:02:56Z → 2026-12-03 23:45:04Z). 사이에 공용 PG가 한 번 재기동했지만
   (2026-11-24 04:40Z) 통계는 이어졌다 — 124개 색인·37개 표의 counter 중 줄어든 것이 0이고, 재기동
   전 시각의 `last_idx_scan`(2026-11-19 01:41Z)이 남아 있다. `stats_reset`은 두 번 다 없음(§2.1).
2. **`features` 색인 18개 중 창 안에서 탐색이 0인 것은 없다.** 가장 적은 것은 `idx_features_sibling`
   8회(0 MiB), `idx_features_updated_keyset` 10회, `idx_features_lower_name_keyset` 31회다.
3. **`idx_features_updated_keyset`(79 MiB)을 지운다(alembic 469).** 탐색 10회가 모두 첫 스냅샷 직후
   하루 안(마지막 2026-11-19 01:41Z)이고 **그 뒤 14.9일 동안 0회**다. 같은 키·같은 순서의 비부분
   `idx_features_admin_updated_keyset`이 그 정렬을 모두 받는다. 2026-12-04 prod 실측으로 `updated_at` 최신 끝에
   비공개 행이 몰려 있지 않고, 관리자 목록 첫 page가 대체 색인으로 5.1~5.3 ms(지금 5.0~5.2 ms)다(§4.1).
4. **HOT은 0 / 310,375**(창 안 갱신)이고 **색인 정리로는 되살아나지 않는다.** `features`의 모든 UPDATE
   경로가 `updated_at = clock_timestamp()`를 쓰고 `updated_at`은 남는 `idx_features_admin_updated_keyset`
   (창 안 탐색 64회, 관리자 목록 기본 정렬)에 있다. HOT 조건(색인 열 불변)이 구조적으로 성립하지 않는다.
5. **fillfactor 90은 넣지 않는다.** HOT이 없으면 빈 자리는 같은 page 비-HOT 갱신에만 쓰이고(비-HOT
   갱신은 page와 상관없이 모든 색인에 새 항목을 만든다) 표만 약 10% 커진다. 지금도 누적 갱신의 58%
   (`n_tup_newpage_upd` 214,859 / `n_tup_upd` 369,624)가 새 page로 간다.
6. `idx_features_lower_name_keyset`(47 MiB)은 같은 키의 비부분 `idx_features_admin_lower_name_keyset`과
   겹치지만 **남긴다** — 창 안 탐색 31회(마지막 2026-12-01)로 계획의 "탐색 0" 기준에 들지 않는다.
   다음 창에서 다시 본다(§5).

## 2. 방법

| 항목 | 첫 스냅샷 | 둘째 스냅샷 |
| --- | --- | --- |
| 시각(UTC) | 2026-11-18 23:02:56 | 2026-12-03 23:45:04 |
| 대상 | n150 운영 Map DB(공용 PG18, ADR-103), generation t1118e | 같은 DB, Map `36bfd323` |
| 실행 | Map API 컨테이너 안, 그 컨테이너 DSN, READ ONLY | 같음(`scripts/index_usage_snapshot.py`와 같은 SQL) |
| 범위 | `feature` schema 색인 124·표 37 | 색인 137·표 44(그 사이 생긴 표 7개 — 비교는 공통 124·37) |
| 열 | `idx_scan`·`idx_tup_read`·`idx_tup_fetch`·크기·unique/primary, 표 `seq_scan`·`idx_scan`·`n_tup_upd`·`n_tup_hot_upd`·live/dead·autovacuum 시각·크기 | 왼쪽 + `last_idx_scan`·`pg_get_indexdef`·`pg_statio_*`·`n_tup_ins/del/newpage_upd`·reloptions·all-visible·`pg_postmaster_start_time()` |
| 사전 확인 | — | `~/preflight.sh chain`(Dagster Map run 1개 진행·pin verify FAIL — 둘 다 읽기 전용 통계에는 무관), `~/gate-slot.sh`(io-guard 통과, PSI io full avg60 0%), KST 08:45(05:45–07:00 밖) |

`pg_stat_statements`는 preload에는 있으나 Map DB에 확장이 없다(2026-11-17과 같음) — 질의별 집계는 쓰지
않았다.

### 2.1 창이 이어졌다는 근거

계획은 "둘 사이에 기동 시각이나 reset이 바뀌었으면 창을 다시 시작한다"고 적었다. 공용 PG는 2026-11-24
04:40Z에 재기동했다. 그래도 창을 버리지 않은 이유:

- PostgreSQL 15+는 깨끗한 종료 때 누적 통계를 디스크에 쓰고 기동 때 되읽는다. 비정상 종료면 0으로 돌아간다.
- 공통 124개 색인의 `idx_scan`, 37개 표의 `seq_scan`·`n_tup_upd` 중 첫 스냅샷보다 **작은 값이 하나도 없다.**
- `idx_features_updated_keyset`의 `last_idx_scan`이 재기동 **전** 시각(2026-11-19 01:41Z)이고 counter가
  10이다 — 통계가 재기동을 넘어 보존됐다는 직접 증거다.
- `pg_stat_database.stats_reset`은 두 스냅샷 모두 NULL이다.

## 3. `feature.features` — 표

| 항목 | 첫 스냅샷 | 둘째 스냅샷 | 창 안 차이 |
| --- | ---: | ---: | ---: |
| heap | 379 MiB | 468 MiB | +89 MiB |
| 색인 18개 합 | 721 MiB | 878 MiB | +157 MiB |
| `n_live_tup` | 441,944 | 609,748 | +167,804 |
| `n_tup_upd` | 59,249 | 369,624 | **+310,375** |
| `n_tup_hot_upd` | 0 | 0 | **0 (HOT 0%)** |
| `n_tup_newpage_upd`(누적) | — | 214,859 | (누적 갱신의 58%) |
| `seq_scan` | 321 | 2,550 | +2,229 |
| 표 `idx_scan` | 22,246,656 | 130,507,599 | +108,260,943 |
| autovacuum | 마지막 11-18 05:49Z | 22회, 마지막 12-03 03:53Z | (453 문턱이 돈다) |
| all-visible | — | 59,898 / 59,898 page(100%) | — |
| reloptions | — | autovacuum 셋(453), fillfactor 없음(100) | — |

같은 창 `feature` schema의 다른 표 HOT 비율(갱신 1,000건 이상): `feature_places` 13.4%, `feature_routes`
14.9%, `feature_cluster_points` 13.9%, `feature_primary_sources` 0.0%(fillfactor 90이지만 갱신 167,760 중
HOT 2), `feature_base_field_values` 0.0%(199만 건). `features`만의 문제가 아니다 — 이 보고서의 범위 밖이다.

## 4. `feature.features` — 색인별 판정

크기는 MiB(`pg_relation_size`), 탐색·읽은 행은 창 안 차이다. 읽는 경로는 저장소 grep(`src/`·`alembic/`·
`packages/`)으로 찾았다.

| 색인 | 크기 1 → 2 | 탐색 1 → 2 | **창 안 탐색** | 창 안 읽은 행 | `last_idx_scan` | 읽는 경로 | 판정 |
| --- | ---: | ---: | ---: | ---: | --- | --- | --- |
| `idx_features_admin_address_trgm` | 166 → 204 | 39 → 425 | **386** | 739,499 | 12-03 11:48 | 관리자 검색 주소 갈래(447, #1475) | 남김 |
| `idx_features_admin_updated_keyset` | 70 → 84 | 0 → 64 | **64** | 1,012,144 | 12-03 03:52 | 관리자 목록 `sort=updated_at`(기본) | 남김 — 469 뒤 공개 `updated_at` 정렬도 받는다 |
| `idx_features_admin_feature_id_trgm` | 75 → 84 | 39 → 423 | **384** | 418 | 12-03 11:48 | 관리자 검색 uuid 조각(447) | 남김 |
| **`idx_features_updated_keyset`** | 72 → 79 | 0 → 10 | **10** | 3,177 | **11-19 01:41** | 관리자 목록에 공개 3축을 모두 넣은 `sort=updated_at`, dedup refresh 목록, 공개 해수욕장 목록, nearby `sort=last_updated_at` — 모두 같은 키의 비부분 색인으로 같은 순서를 걷는다 | **지움(469)** — 14.9일 0회, 대체 색인 있음 |
| `idx_features_admin_created_keyset` | 43 → 59 | 0 → 52 | **52** | 2,991 | 12-03 03:52 | 관리자 목록 `sort=created_at` | 남김 |
| `idx_features_admin_lower_name_keyset` | 38 → 50 | 60 → 1,289 | **1,229** | 75,171,349 | 12-03 11:48 | 관리자 목록 `sort=name`·검색 흔한 q(0098, #1475) | 남김 |
| `idx_features_admin_lower_name_trgm` | 46 → 48 | 39 → 423 | **384** | 220,359 | 12-03 11:48 | 관리자 검색 이름 갈래(447) | 남김 |
| `idx_features_name_trgm` | 39 → 47 | 16,287 → 20,507 | **4,220** | 6,134,568 | 12-03 10:05 | 공개 검색 | 남김 |
| `uq_features_id_kind` | 34 → 47 | 4,692,188 → 23,302,861 | **18,610,673** | 148,519,664 | 12-03 22:51 | 복합 FK 6개의 대상 `(feature_id, kind)` | 남김(제약) |
| `idx_features_lower_name_keyset` | 37 → 47 | 2 → 33 | **31** | 7,224,395 | 12-01 01:16 | 공개 이름순 keyset | 남김 — 다음 창 후보(§5) |
| `idx_features_coord_gist` | 29 → 36 | 20,246 → 23,673 | **3,427** | 563,172,640 | 12-03 12:07 | 공개 bbox(in-bounds) | 남김 |
| `idx_features_coord_5179_gist` | 27 → 34 | 82 → 250,102 | **250,020** | 39,693,162 | 12-03 11:48 | nearby 반경·KNN(`T-READ-09`) | 남김(계획상 대상 아님) |
| `pk_features` | 22 → 30 | 16,350,364 → 105,083,314 | **88,732,950** | 132,289,944 | 12-03 22:51 | PK | 남김 |
| `idx_features_kind_category` | 8 → 10 | 99 → 570 | **471** | 6,304,884 | 12-03 21:35 | 공개 kind·category 필터 | 남김 |
| `idx_features_sigungu` | 7 → 9 | 1,166,914 → 1,822,060 | **655,146** | 114,582,823 | 12-02 01:57 | 지역 검색·세기 | 남김 |
| `idx_features_legal_dong_code` | 7 → 9 | 234 → 1,452 | **1,218** | 511,450,665 | 12-03 10:13 | 법정동 필터 | 남김 |
| `idx_features_parent` | 1 → 1 | 63 → 333 | **270** | 0 | 12-03 11:49 | 부모 Feature 조회 | 남김 |
| `idx_features_sibling` | 0 → 0 | 0 → 8 | **8** | 0 | 12-01 06:02 | sibling 묶음 조회 | 남김(1 MiB 미만, 쓰기 비용도 NOT NULL 행만) |

첫 스냅샷의 크기 합 721 MiB 중 지우는 것은 79 MiB(둘째 스냅샷 기준, 색인 합 878 MiB의 9%)다. 적재마다
INSERT와 비-HOT UPDATE가 만드는 색인 항목이 18개에서 17개로 준다(공개 행에서만 — partial이므로).

### 4.1 대체 색인이 같은 순서를 걷는다는 근거

- 두 색인의 키는 `pg_get_indexdef` 기준 글자 그대로 `USING btree (updated_at DESC, feature_id DESC)`이고,
  남는 쪽은 술어가 없다. 공개 3축으로 거른 `ORDER BY updated_at DESC, feature_id DESC LIMIT n`은 그 색인을
  앞에서부터 걸으며 비공개 행만 filter로 버린다 — Sort가 생기지 않는다(새 통합 시험
  `test_public_updated_keyset_walks_full_index_without_sort`가 확인한다).
- 버리는 몫(리뷰 지적 반영 — 처음 판의 "색인 크기 비 93%"는 근거로 쓰지 않는다). 창 안 크기 증가는 partial
  +6.7 MB·비부분 +15.4 MB라 새 항목의 약 43%만 공개 행으로 보였다 — 비공개 행이 최신 쪽에 몰려 있으면 비부분 색인을
  앞에서 걷는 질의가 많이 거를 수 있다. 그래서 2026-12-04 02:48Z prod에서 읽기 전용으로 직접 쟀다(PSI io full avg60
  9.5%, Map Dagster run 1개 진행 중; 원자료 `updated-keyset-skew-20261204T0248Z.json`).

  | 범위 | 공개 3축 행 | 비율 |
  | --- | ---: | ---: |
  | 표 전체(610,055행) | 529,029 | 86.7% (나머지 retired·suppressed 81,022, quarantined 4) |
  | `updated_at DESC` 상위 51 | 51 | 100% |
  | 상위 500 | 500 | 100% |
  | 상위 5,000 | 4,760 | 95.2% |
  | 상위 50,000 | 49,630 | 99.3% |
  | 상위 200,000(2026-11-28까지) | 196,748 | 98.4% |

  최신 끝에 비공개 행이 몰려 있지 않다. 창 안 증가 차이는 retire(공개 → retired·suppressed 전이)와 갱신이 비부분 색인에만
  새 항목을 남기고(partial은 그 행을 지운다), 두 색인의 page 분할·정리 이력이 다른 데서 온다 — 지금 보이는 행 분포가
  아니다.

  관리자 목록 SQL(`admin_feature_repo._admin_features_sql(sort="updated_at", order="desc")`, 공개 3축, 첫 page 51행)
  `EXPLAIN (ANALYZE, BUFFERS)` 3회씩. "469 뒤"는 3축 배열에 없는 값 하나를 더해(`['active','__none__']` 등 — 결과 행은
  같고 planner 추정도 같다) partial 술어를 증명하지 못하게 한 것이다(운영 DB는 바꾸지 않았다):

  | 경우 | 쓰인 색인 | 실행 ms | shared hit / read | filter로 버린 행 |
  | --- | --- | --- | --- | ---: |
  | 지금(partial 있음) | `idx_features_updated_keyset` (Index Only Scan) | 17.7(첫 회) · 5.2 · 5.1 | 2,283 / 0 | 0 |
  | 469 뒤 모사 | `idx_features_admin_updated_keyset` (Index Scan) | 5.1 · 5.1 · 5.3 | 2,280 / 0 | 0 |
  | 단순 keyset(`LIMIT 51`) 지금 | partial | 0.04~0.06 | 53 / 0 | — |
  | 단순 keyset 469 뒤 모사 | 비부분 | 0.04~0.05 | 50 / 0 | 0 |

  처음 쓴 모사(`(col || '') = ANY(...)`)는 planner 추정을 0.5%로 떨어뜨려 Sort 계획(1.3~2.2 s)을 골랐다 — 실제 469 뒤의
  계획이 아니라 모사의 왜곡이라 버렸다. 깊은 page(5천 행 근처, 95%)에서는 거르는 행이 몇 % 생길 수 있다. 회전 뒤 tier-1
  확인에 관리자 목록 `sort=updated_at` 지연을 넣는다(§6).
- 창 안에서 partial을 쓴 질의는 10회였고 마지막이 2026-11-19다. 대체 색인으로 옮겨 느려질 질의가 운영에서
  관측되지 않았다.

### 4.2 HOT을 막는 색인 열

HOT은 갱신이 **어느 색인 열도 바꾸지 않을 때**만 된다(PG16+의 BRIN 같은 summarizing 색인은 예외 — 이 표에는
없다). `features`를 갱신하는 경로(`alembic/head-schema.sql` 함수 본문의 `UPDATE feature.features` 4곳 — provider base
update(425)·patch protocol(426) 계열과 `sync_subtype_public_ready` 등 — 그리고 412/430의 scalar
projection)는 **모두** `updated_at = clock_timestamp()`를 쓴다. `row_revision`은 trigger가 올리지만 색인
열이 아니다.

| 색인 열 | 그 열을 가진 색인 | 갱신마다 바뀌나 |
| --- | --- | --- |
| `updated_at` | `idx_features_admin_updated_keyset`(남음), `idx_features_updated_keyset`(469가 지움) | **항상** |
| `name` | `name_trgm`, `lower_name_keyset`, `admin_lower_name_*` | provider 값이 바뀔 때 |
| `coord` / `coord_5179` | `coord_gist`, `coord_5179_gist` | 좌표가 바뀔 때 |
| `address` | `admin_address_trgm` | 주소가 바뀔 때 |
| `lifecycle_state`·`publication_state`·`quality_state` | partial 술어 7개 | 상태 전이 때 |
| `kind`·`category`·`sigungu_code`·`legal_dong_code`·`parent_feature_id`·`sibling_group_id` | 각 색인 | 드물다 |

`updated_at` 한 열이 모든 갱신을 비-HOT으로 만든다. HOT을 되살리려면 `updated_at`을 어느 색인에서도 빼야
한다 — 관리자 목록 기본 정렬(창 안 64회, 1백만 행 읽음)의 keyset 경로를 다른 설계로 옮기는 일이고
`T-READ-07`의 범위("쓰지 않는 색인만 지운다")를 넘는다. 이득도 작다: 갱신의 58%가 이미 새 page로 가는
지금, HOT이 되더라도 page 빈 자리(fillfactor)까지 함께 바꿔야 효과가 나고 그 둘을 합친 재적재 측정
(tier-3)이 먼저다. 그래서 이 PR은 HOT 회복을 주장하지 않는다.

## 5. 남긴 것과 다음

- `idx_features_lower_name_keyset`(47 MiB): 같은 키의 비부분 `idx_features_admin_lower_name_keyset`이 있어
  구조적으로 겹친다. 창 안 31회 탐색에 회당 약 23만 행을 읽었다(전체를 걷는 이름순 목록). 다음 스냅샷
  (469 회전 뒤 14일 이상)에서 0회면 같은 방식으로 지운다. 둘째 스냅샷이 그 창의 첫 스냅샷이 된다.
- `feature` schema의 다른 표에도 창 안 탐색 0인 비제약 색인이 있다 — `idx_feature_aliases_alias_c` 38 MiB,
  `idx_feature_places_opening_hours` 17 MiB, `idx_theme_feature_candidates_rule_open_keyset` 16 MiB,
  `..._state_keyset` 13 MiB, `idx_candidate_transitions_candidate_keyset` 9 MiB,
  `idx_theme_feature_candidates_feature_state` 8 MiB, `idx_feature_geocode_stamps_data_token` 6 MiB(모두
  `last_idx_scan` NULL). `T-READ-07`은 `features`만 다루므로 손대지 않았다 — 읽는 경로를 확인한 뒤 별도
  항목으로 다룰 후보다.
- acceptance의 tier-3 측정(같은 provider 재적재 전후 쓰기 시간·WAL·색인 크기·`n_tup_hot_upd`)은 아직이다.
  fillfactor를 넣지 않으므로 측정 대상은 469의 색인 하나 감소분이다.

## 6. 배포 메모(다음 Map 회전)

469는 손 작업이 아니라 **표준 회전**에 실린다.

- 경로: `rot5x`(Dagster `freeze_all` + 진행 중 run 0 확인) → `chain-guard-pv` → `chain17` → Manager pinned rebuild.
  "적재를 멈춘다"는 `rot5x`의 `freeze_all`이다(따로 하는 단계가 아니다).
- Manager가 Map API·UI·code-server·PinVi를 멈춘 뒤 one-shot `kor-travel-map-application-schema`가 `alembic upgrade head`를
  **한 번** 돌린다(재시도 없음).
- 469는 `DROP INDEX`(비-CONCURRENTLY, 한 transaction)라 `features`에 `ACCESS EXCLUSIVE`를 잡는다. 지우는 일은 즉시
  끝난다. `lock_timeout` 5초(462·468과 같다 — `deadlock_timeout` 1000 ms의 autovacuum 취소가 먼저 돌게), statement 30초.
- 모양 확인: 지울 색인이 btree `(updated_at DESC, feature_id DESC)`의 partial이고 대체 색인이 같은 키의 valid·ready
  비부분 색인일 때만 지운다. 아니면 아무것도 바꾸지 않고 `55000`으로 실패한다.
- **한 transaction**이다: 같은 `upgrade head`에 469와 함께 실린 다른 revision이 있으면 실패할 때 함께 되돌아간다.
- 실패하면: DB는 468에 그대로(반쪽 상태 없음) → rebuild 실패 → chain-guard가 옛 컨테이너를 `docker start` → rot5x가
  unfreeze → D1/D2는 돌지 않는다. 원인은 API 로그가 아니라 `/root/rebuild-ktdm-rebuild-<tag>/stderr.log`에서 본다.
  다시 할 때는 새 tag로 `rot5x`부터.

사전 확인:

- `~/preflight.sh chain` PASS(`/` 90% 이하 포함 — 2026-12-03 23:44Z 89%, 466 GB 중 407 GB 사용·여유 55 GB).
- io-guard 0(`~/gate-slot.sh`).
- KST 05:45–07:00 밖, 05:45 dedup refresh 창 밖.
- Map DB `pg_stat_activity`에 사람·agent의 긴 session·transaction이 없다(취소되지 않는 잠금 대기 원인).
- 디스크: Map DB는 n150 공용 PG(`kor-travel-shared-postgres`) 안, PGDATA는 호스트 `/`(`~/kor-travel-shared-data/pgdata`).
  469는 공간을 쓰지 않고 약 79 MiB를 돌려준다.

회전 뒤:

- schema head = 469, `pg_indexes`에 `idx_features_updated_keyset`이 없다.
- D1/D2 green(관리자 Feature 목록·검색 e2e 포함).
- tier-1 gate. 여기에 관리자 목록 `sort=updated_at`(공개 3축 포함·미포함) 첫 page 지연을 더한다 — §4.1 모사 5.1~5.3 ms와
  같은 범위인지.

되돌림: forward-only다. 필요하면 운영에서 `CREATE INDEX CONCURRENTLY idx_features_updated_keyset ON feature.features
(updated_at DESC, feature_id DESC) WHERE lifecycle_state = 'active' AND publication_state = 'published' AND
quality_state = 'valid'`를 손으로 먼저 돌리고(약 80 MiB, INVALID면 [runbook](../runbooks/invalid-index-recovery.md)),
다음 revision이 `IF NOT EXISTS`로 확인만 한다. prewarm 목록(`infra/prewarm.py`)에서는 이 PR이 이름을 뺐다.
