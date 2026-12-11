## 2026-12-12 — provider 적재 쓰기 증폭 축소(T-MDB-WAL, alembic 474)

- **CHANGED (공개 계약 의미)**: Feature의 `updated_at`·`row_revision`은 **값이 실제로 바뀔 때만** 움직인다. 원천 raw만 바뀐
  record(원천 라이브러리 핀 상향·원천 쪽 수정 시각 등)는 base 출처만 옮기고 Feature를 다시 쓰지 않는다 — 종전에는 이런
  record마다 Feature가 갱신된 것처럼 보였다. `updated_at`으로 변경을 따라가는 소비자는 가짜 변경을 덜 받는다.
- **CHANGED (dagster)**: 적재 결과 `features_updated`는 실제로 바뀐 Feature만 센다. 같은 원본 재관측은 dataset당 한 문장으로
  처리돼 run이 짧아진다. `geo_stamps_written`은 새로 쓰거나 바뀐 스탬프만 센다.
- **CHANGED (DB)**: alembic 474 — `idx_feature_base_field_values_source`·`idx_source_entity_heads_lineage`에서 매 적재
  바뀌는 열을 빼고 base·head·entity 표에 fillfactor(85·80·80). 배포는 writer를 멈춘 one-shot(base 색인 재생성 수 분).
