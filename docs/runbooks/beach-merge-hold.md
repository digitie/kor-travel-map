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

## 해제 — 469 배포 **뒤에만** (`T-BEACH-MERGE-OWNERSHIP` 소유자 결정 2026-12-04)

결정: 해수욕장 범주(`01050100`)에서는 해양수산부가 늘 대표다(alembic `469_category_rep_priority` — ADR-133 결정 1 개정,
설계 문서 [representative-source-base-fields.md](../architecture/representative-source-base-fields.md) 결정 8). 공개 해수욕장
목록 소속은 해양수산부 원천 연결이다. 그래서 469가 prod에 적용되기 전에는 위 보류를 그대로 지킨다.

**제품 의존 — PinVi가 보조 안내를 그리기 전에는 풀지 않는다.** 병합하면 TourAPI 소개·사진은 대표(해양수산부) 안내가
아니라 `visitor_info_supplements`의 `source="provider"` 항목으로만 나온다(#1627). PinVi는 지금 provider 항목을 건너뛰므로,
PinVi가 그것을 그리기 전(`T-WIKIPEDIA` ⑤)에 병합하면 PinVi에서 병합 해수욕장의 TourAPI 소개·사진이 사라진다.

배포·해제 순서: #1625(해양수산부 부재 은퇴) + `feature_place_khoa_beaches_job` 수동 1회(05:45~07:00 KST 밖 — 구름포·
송지호오토캠핑장 은퇴, 공개 275 → 273) → #1627(보조 안내 공개) → #1617(이 결정, migration 471 예정) → #1626(이름 갈리는 쌍
검토 큐) → PinVi user·admin 재vendor + `T-WIKIPEDIA` ⑤ → 아래 4의 해제.

1. #1617 migration 배포(Manager Map migration one-shot, full writer drain 선행 — 설계 문서 "배포" 절과 같다). 05:45~07:00 KST는 피한다.
   기대 로그: `469 범주 대표 우선순위: 바뀐 대표 0건, 재투영 0건, …`(prod 2026-12-04 실측 — 병합 해수욕장 1건은 이미
   해양수산부 대표).
2. 새 이미지 API·Dagster 회전(공개 목록 소속 술어가 API 이미지에 있다).
3. 확인(prod 읽기 전용):

   ```sql
   -- 우선순위 행 1
   SELECT category, provider_dataset_id, priority FROM feature.representative_source_priorities;
   -- 살아 있는 해양수산부가 붙은 Feature의 대표가 모두 해양수산부(범주 무관 — 기대 0)
   SELECT count(*) FROM feature.feature_primary_sources ps
   WHERE EXISTS (SELECT 1 FROM provider_sync.source_links sl
         JOIN provider_sync.source_entities se USING (source_entity_key)
         JOIN provider_sync.provider_datasets d USING (provider_dataset_id)
         WHERE sl.feature_id = ps.feature_id AND sl.source_role = 'primary'
           AND d.dataset_key = 'khoa_beaches' AND se.withdrawn_at IS NULL AND d.is_active)
     AND ps.provider IS DISTINCT FROM 'python-khoa-api';
   -- F10(사본 = 규칙) 0, 재투영 대기열 0
   ```

   `/v1/public/beaches` 전체 수가 배포 전과 같다(위 순서대로면 #1625 뒤 273).
4. 해제(위 순서의 마지막 — PinVi ⑤ 배포 확인 뒤): 관리자 UI `/admin/features/dedup-reviews`의 해수욕장 `pending` 쌍을 보통 검토대로 병합·거절한다. 첫 몇 건은
   병합 직후 그 Feature의 대표가 해양수산부, `place_kind=beach`, 이름 "○○해수욕장", `/v1/public/beaches`에 1건인지 본다.
   TourAPI 소개·이미지는 보조 관측으로 남는다(공개는 `T-SECONDARY-VISITOR-INFO`).
5. journal에 해제 날짜를 남기고 이 runbook을 지운다(결정은 설계 문서 결정 8에 있다).
