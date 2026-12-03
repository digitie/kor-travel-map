# 대표 원천 base 추적 — "왜 이 field가 안 바뀌나" (ADR-133, alembic 462)

primary 원천이 둘 이상인 Feature는 **대표 원천만 base field를 쓴다**(ADR-133). 다른 원천의 관측은
`feature.feature_secondary_source_fields`에 원천별로 남고 공개 값에는 반영되지 않는다. 그래서 "원천
값은 바뀌었는데 공개 응답이 그대로다"는 결함이 아닐 수 있다. 아래 순서로 본다. 모두 읽기 전용이다.

연결: Map API 컨테이너의 DSN에서 유도한다(포트를 외워 쓰지 않는다 — `docs/integration-map.md`).
`:feature_id`는 정본 uuid다.

## 1. 대표는 누구인가 — 규칙대로인가

규칙(ADR-125 + ADR-133 결정 4): 철회되지 않았고 dataset이 활성인 primary를 먼저, 그 안에서 가장 먼저
붙은 것. `not_live = false`인 첫 행이 대표여야 한다(모두 `true`면 첫 행).

```sql
SELECT sl.source_entity_key, sl.created_at, pd.provider, pd.dataset_key, pd.is_active,
       se.withdrawn_at, se.withdrawal_reason,
       (se.withdrawn_at IS NOT NULL OR NOT pd.is_active) AS not_live,
       sl.source_entity_key = ps.source_entity_key AS is_representative
  FROM provider_sync.source_links AS sl
  JOIN provider_sync.source_entities AS se USING (source_entity_key)
  JOIN provider_sync.provider_datasets AS pd ON pd.provider_dataset_id = se.provider_dataset_id
  JOIN feature.feature_primary_sources AS ps ON ps.feature_id = sl.feature_id
 WHERE sl.feature_id = CAST(:feature_id AS uuid)
   AND sl.source_role = 'primary'
 ORDER BY not_live, sl.created_at, sl.source_entity_key COLLATE "C";
```

`is_representative`가 첫 행에 없으면 사본이 어긋났다 — 정합성 검사 F10을 본다.

## 2. 그 field를 base에서 누가 썼나

```sql
SELECT b.field_path, b.source_entity_key, b.source_record_key, b.observed_at,
       b.source_entity_key = ps.source_entity_key AS by_representative,
       EXISTS (SELECT 1 FROM ops.feature_overrides AS o
                WHERE o.feature_id = b.feature_id AND o.field_path = b.field_path
                  AND o.status = 'active') AS overridden
  FROM feature.feature_base_field_values AS b
  JOIN feature.feature_primary_sources AS ps USING (feature_id)
 WHERE b.feature_id = CAST(:feature_id AS uuid)
   AND b.field_path = :field_path;
```

- `overridden = true`: 운영자 override가 effective 값을 쥔다(base와 무관 — ADR-126 개정의 `visitor_info` 예외 제외).
- `by_representative = false`: 대표가 바뀌었는데 아직 재투영되지 않았다(3) 또는 대표 관측을 찾지 못했다(462 배포 정리의
  "남긴" Feature — 대표 원천의 다음 쓰기가 고친다).
- `by_representative = true`인데 값이 원천과 다르다: 그 대표 원천의 현재 record가 아직 적재되지 않았다(source head·run 확인).

## 3. 다른 원천의 관측은 어디 있나

```sql
SELECT source_entity_key, source_record_key, observed_at, updated_at,
       field_values -> :field_path AS observed_value,
       geometry_wkt -> :field_path AS observed_geometry
  FROM feature.feature_secondary_source_fields
 WHERE feature_id = CAST(:feature_id AS uuid)
 ORDER BY source_entity_key;
```

비대표 원천의 갱신은 여기만 전진한다(Feature `row_revision`·ETag는 그대로). 적재 run metadata의
`secondary_observed`가 이 쓰기 수다.

## 4. 재투영 대기열에 걸려 있나

```sql
SELECT feature_id, queued_at, attempts, last_error, last_failed_at
  FROM feature.feature_base_reprojection_queue
 ORDER BY queued_at;
```

- 행이 있고 `attempts = 0`: 대표가 바뀐 뒤 아직 P writer(적재·재관측·은퇴·병합)가 돌지 않았다 — 다음 run이 비운다.
- `attempts > 0`: 재투영이 실패했다. `last_error`는 `SQLSTATE 메시지`다(예: `23503` 지워진 parent를 가리키는 관측,
  `23514 provider cannot write field path …` registry에서 퇴역한 path). 5회 실패하면 보류되어 마지막 실패 뒤 하루가 지나야
  다시 시도한다. 원인을 고친 뒤 바로 다시 시도하게 하려면 그 행을 `attempts = 0, last_error = NULL, last_failed_at = NULL`로
  되돌린다(운영 DB 쓰기 — 소유자 승인 뒤).
- run metadata의 `base_reprojection_failed`·로그 `base 재투영 대기열(<caller>)` WARNING이 같은 사건이다.

## 5. notice 종료 시각이 반영되지 않았다

notice 재조정은 종료 시각을 대표 원천 명의로 쓴다. 살아 있는 primary가 하나도 없고 가장 먼저 붙은 원천의 dataset이
비활성이면 쓸 명의가 없어 보조 관측으로 간다 — 로그 `notice 종료 시각을 base에 쓰지 못했다`와
`NoticeReconcileResult.end_time_unapplied`. 1의 질의로 primary의 철회·dataset 활성을 본다.
