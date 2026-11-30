# 해수욕장 쌍 병합 보류 (ADR-129 · ADR-133, `T-BEACH-MERGE-OWNERSHIP` 전까지)

해양수산부 해수욕장정보(`python-khoa-api`/`khoa_beaches`)와 TourAPI가 같은 해수욕장을 따로 싣는다. 표시 이름 접미
(ADR-129 결정 4) 뒤 dedup 검토 큐에 해수욕장 쌍(범주 `01050100`)이 늘어난다. **`T-BEACH-MERGE-OWNERSHIP`
(docs/tasks.md)이 끝나기 전에는 이 쌍을 병합하지 않는다.**

## 왜 — 병합 결과를 화면에서 예측할 수 없다

병합은 남길 Feature 행(master)을 `core.scoring` 원천 점수로 고르지만(TourAPI 30 > khoa 25), base 필드는 ADR-133의
**대표 원천 = 두 원천 중 먼저 붙은(살아 있는) primary 연결**이 쓴다. 쌍마다 연결 시각이 달라 결과가 갈린다.

| 먼저 붙은 원천 | 병합 뒤 base | 공개 해수욕장 목록 | 해양수산부 `visitor_info.beach` |
|---|---|---|---|
| 해양수산부 | 해양수산부 값(`place_kind=beach`, "○○해수욕장") | 남는다 | 공개 |
| TourAPI | TourAPI 값(`place_kind=tourapi_attraction`) | **빠진다** | 보조 관측에만(비공개 — ADR-133 `T-SECONDARY-VISITOR-INFO`) |

어느 쪽이든 밀린 원천의 방문 안내(TourAPI 소개·이미지 또는 해양수산부 제원)는 보조 관측으로만 남아 공개 응답에 나오지
않는다. 그래서 대표·목록 소속 규칙을 소유자가 정하기 전에는 병합으로 얻는 것(중복 마커 하나 줄기)보다 잃는 것이 크다.

## 운영자 절차

1. 관리자 UI `/admin/features/dedup-reviews`에서 두 Feature가 모두 범주 `01050100`이고 한쪽이 해양수산부 원천인 항목은
   **병합(merge)·수락(accept)하지 않고 `pending`으로 둔다.** 거절(reject)·무시(ignore)도 하지 않는다 — 결정 뒤 다시
   봐야 한다.
2. 이미 병합된 해수욕장(prod 2026-11-29 기준 1건)은 되돌리지 않는다. ADR-133 배포·ADR-129 첫 적재 뒤 대표(해양수산부)
   값으로 base가 다시 쓰여 목록에 돌아온다(ADR-129 컨텍스트). 아래 "확인" 둘째 질의로 본다.
3. 해수욕장이 아닌 쌍의 검토는 그대로 한다.

## 확인 (prod 읽기 전용 — Map API 컨테이너 DSN에서 유도한 연결)

```sql
-- 보류 대상: 해수욕장 범주이고 한쪽이 해양수산부 원천인 검토 항목(상태별)
SELECT q.status, count(*)
FROM ops.dedup_review_queue q
JOIN feature.features fa ON fa.feature_id = q.feature_id_a
JOIN feature.features fb ON fb.feature_id = q.feature_id_b
WHERE fa.category = '01050100' AND fb.category = '01050100'
  AND EXISTS (
    SELECT 1 FROM provider_sync.source_links sl
    JOIN provider_sync.source_entities se ON se.source_entity_key = sl.source_entity_key
    JOIN provider_sync.provider_datasets d ON d.provider_dataset_id = se.provider_dataset_id
    WHERE sl.feature_id IN (q.feature_id_a, q.feature_id_b) AND d.dataset_key = 'khoa_beaches')
GROUP BY q.status;

-- 해양수산부 원천이 붙은 다중 primary Feature의 대표·place_kind(병합된 해수욕장)
SELECT ps.feature_id, ps.provider AS representative, fp.place_kind, f.name
FROM feature.feature_primary_sources ps
JOIN feature.features f ON f.feature_id = ps.feature_id
JOIN feature.feature_places fp ON fp.feature_id = ps.feature_id
WHERE EXISTS (
    SELECT 1 FROM provider_sync.source_links sl
    JOIN provider_sync.source_entities se ON se.source_entity_key = sl.source_entity_key
    JOIN provider_sync.provider_datasets d ON d.provider_dataset_id = se.provider_dataset_id
    WHERE sl.feature_id = ps.feature_id AND d.dataset_key = 'khoa_beaches')
  AND (SELECT count(*) FROM provider_sync.source_links l
        WHERE l.feature_id = ps.feature_id AND l.source_role = 'primary') > 1;
```

첫 질의의 `merged`가 2026-11-29 기준(5)보다 늘었으면 보류 지침 전에 병합된 것인지 `reviewed_at`으로 보고, 둘째 질의로 그
Feature의 대표·`place_kind`를 기록해 `T-BEACH-MERGE-OWNERSHIP`에 남긴다.

병합된 Feature의 field별 base 출처·보조 관측·재투영 대기열은 `representative-source-base.md`(ADR-133 runbook)의 질의로 본다.

## 해제

`T-BEACH-MERGE-OWNERSHIP`(acceptance)이 대표·공개 목록 규칙을 정하고 구현·시험하면 이 runbook을 지우고 그 결정 문서로
옮긴다.
