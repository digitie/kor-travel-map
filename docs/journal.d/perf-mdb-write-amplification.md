## 2026-12-12 — T-MDB-WAL: provider 적재 쓰기 증폭 축소(alembic 474, 같은 원본 재관측 한 문장)

- 근거(n150 읽기 전용, 통계 기점 2026-11-15): `kor_travel_map` WAL 75.5 GB/27일(하루 약 2.8 GB, `toplevel` 문장만 —
  `track=all` 중첩 중복을 빼면). 최대 기록자는 head upsert
  (17 GB, HOT 0% — `observed_at`이 lineage 색인 열)·`apply_provider_feature_field_patch`(14 GB — base `source_record_key`가 색인
  열·fillfactor 100, raw만 바뀐 record도 Feature 전체 재기록). per-row 문장 각 약 240만 번, 새 record 23만.
- alembic 474: base 색인 `(provider_dataset_id, source_entity_key)`, head lineage 색인 `(lineage_key)`, fillfactor base 85·head 80·
  entity 80. patch procedure는 같은 값·같은 record면 쓰지 않고, 값이 같으면 출처만 옮기며(`base_revision` 그대로), base 값이
  안 바뀐 patch는 effective를 다시 쓰지 않는다(revision·`updated_at` 그대로). 스탬프 같은 값 재기록 생략.
- 코드: `load_bundles`가 같은 원본 bundle을 dataset당 한 문장으로 재관측(`_REOBSERVE_UNCHANGED_BUNDLES_SQL`), source link·entity
  upsert는 같은 값이면 새 판을 남기지 않는다. `features_updated`는 실제로 바뀐 Feature만 센다.
- 측정(로컬 PG 18, prod WAL 설정, 관광지 8천 bundle, cycle마다 CHECKPOINT, main과 동시 실행): 재관측 WAL/bundle −48~−90%·
  시간 약 −95%, raw만 바뀐 record −27~−39%(`features_updated` 8천 → 0), 20% 값 변경 −39%, 6 cycle 합계 870.9 → 517.7 MB(−41%).
  읽기 p50은 잡음 안, dataset 전량 export +12%(head·entity fillfactor 대가). 표는 PR 본문.
- 규칙 정본: `architecture/performance.md` §5.4(받아들인 대가 — effective 어긋남 자가 치유 없음, chunk 안 재관측이 per-row보다 먼저,
  재관측 bundle 스탬프 미갱신, fillfactor 이득·export 증가는 점진(최대 약 +25%), 배포는 임시 이름 색인 → 끝에서 교체). 재현 harness
  `tests/integration/test_bench_write_amplification.py`(`KTM_BENCH_WRITE_AMP=1`).
- 리뷰(#1645) 반영: 한 문장 재관측은 현재 토큰 스탬프만 받는다(옛 토큰 `not_called`는 평소 경로 — 다시 지오코딩), 474 색인은 임시
  이름으로 먼저 만들고 끝에서 교체, WAL 기준선은 `toplevel` 75.5 GB(종전 103 GB는 `track=all` 중복).
- 쓰지 않은 것: 미사용 색인 삭제 — prod 0회 색인(`idx_feature_aliases_alias_c`·`idx_feature_places_opening_hours`·
  `idx_feature_geocode_stamps_data_token`·테마 후보 keyset)은 모두 설계된 드문 읽기(alias map export·정합성·coverage·관리자
  검토)를 받치고, 쓰기 비용이 작다(삽입 위주·저빈도 표). 전역 P gate 대기(6.4k s)는 잠금 설계(ADR-117) 그대로이고 보유 시간만
  줄었다.
- 다음: 474 배포 뒤 `T-MDB-WAL` 재측정(acceptance). 후속 후보 — base 출처를 Feature×원천 한 행으로(field마다 record key 반복).
