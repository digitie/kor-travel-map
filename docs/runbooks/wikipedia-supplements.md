# 위키백과 보조 안내 운영 (ADR-131, 내부 테스트 단계)

공개 상세 `visitor_info_supplements`의 위키백과 항목을 싣는 Dagster job `place_wikipedia_supplements`의 운영 절차다.
결정과 규칙은 [wikipedia-visitor-supplement-etl.md](../etl/wikipedia-visitor-supplement-etl.md)(종전 ADR-131)가 정본이다. 표는
`feature.place_wikipedia_matches`(판정·요약)와 `feature.place_wikipedia_blocks`(관리자 차단 목록)다.

내부 테스트 단계의 원칙(소유자 결정 2026-11-30): **schedule은 STOPPED로 두고 소량 수동 실행만 한다. 표본 감사가 끝난
뒤에 schedule을 켠다.**

## 0. DB에 붙기

운영 map DB의 host·port를 외워 쓰지 않는다 — Map API 컨테이너의 `KOR_TRAVEL_MAP_PG_DSN`(`+asyncpg`를 뗀 값)으로
붙는다(`scripts/n150/README.md`와 같은 방식). 아래 읽기 질의는 그 로그인 그대로, 차단 목록 쓰기만
`SET ROLE ktm_feature_schema_owner`로 한다(런타임 롤은 차단 표를 읽기만 한다).

## 1. 수동 실행

1. 배포에 migration `463_place_wikipedia_matches`(임시 번호 — 최종 번호는 머지 때 정해진다)가 들어갔는지 본다.
2. Dagster UI → `place_wikipedia_supplements` → Launch(설정 없음). 한 run이 새로 판정하는 장소 수는
   `KOR_TRAVEL_MAP_WIKIPEDIA_RUN_PLACE_BUDGET`(기본 1,000)이다. 처음 몇 번은 env를 100~300으로 낮춰 돌려도 된다
   (code-server 재기동 필요).
3. run metadata를 본다: `matched`·`ambiguous`·`unmatched`·`demotion_pending`·`qid_conflict`·`blocked`(판정),
   `summaries_set`·`summaries_cleared`·`revisions_unsettled`·`changed_during_fetch`·`empty_intro`(신선도),
   `failed`·`requests`·`waited_seconds`(원천).
   - `failed`가 있으면 그 장소·묶음은 이번 run에서 건너뛰었고 **저장값은 그대로**다(원천 오류·지연은 지우지 않는다).
   - run이 "연속 5번 실패"로 멈추면 원천·망 장애다 — 시간을 두고 다시 돌린다.
   - run이 "N초 기다리라고 했다"로 멈추면 Wikimedia가 15분 넘게 쉬라고 한 것이다 — 그 시간이 지난 뒤 다시 돌린다
     (더 일찍 다시 묻지 않는다 — Robot policy).
   - run이 "Wikimedia 원천 형식 변경 N건"으로 실패하면 원천(또는 Wikipedia-API) 응답 모양이 바뀐 것이다. 다시 돌려도
     같다. **어긋난 응답의 내용은 하나도 쓰지 않았고, 이번 run에서 그 전에 판정·갱신한 장소는 그대로 남는다.** 판정 단계
     (`geosearch`·`wbgetentities`)·`extracts`의 형식 변경이면 신선도 확인(삭제·넘겨주기 요약 정리)은 끝까지 돌았고,
     `info|revisions`면 신선도 확인도 멈췄다(메시지에 적힌다). metadata `schema_drift_endpoint`·`schema_drift_missing`·
     `schema_drift_unseen_keys`·`schema_drift_identifiers`(문서 제목·QID·feature_id)로 바뀐 키와 처음 어긋난 행을 확인하고
     코드(`kortravelmap.providers.wikipedia`의 `_*_FIELDS` 표·파서, Map Dagster의 라이브러리 hook)를 고친다(설계 문서 §6a).

## 2. 표본 감사

정확 일치·식별자 일치만 공개한다. 감사는 `matched` 표본을 사람이 열어 보는 것이다.

```sql
-- 판정 분포
SELECT state, reason, match_method, count(*)
  FROM feature.place_wikipedia_matches GROUP BY 1, 2, 3 ORDER BY 4 DESC;

-- matched 표본 50건 — 장소 이름·문서·거리·근거
SELECT m.feature_id, m.place_name, m.article_title, m.wikidata_qid, m.match_method,
       m.revision_id, m.revision_timestamp,
       (SELECT c ->> 'distance_m' FROM jsonb_array_elements(m.evidence -> 'candidates') AS c
         WHERE c ->> 'verdict' IN ('passed', 'identifier') LIMIT 1) AS distance_m,
       'https://ko.wikipedia.org/w/index.php?oldid=' || m.revision_id AS shown_revision
  FROM feature.place_wikipedia_matches AS m
 WHERE m.state = 'matched'
 ORDER BY random() LIMIT 50;

-- 정확 일치가 아니라 놓친 후보(형제 차이·근접 이름) — 규칙을 넓힐지 판단할 때
SELECT m.place_name, c ->> 'title' AS title, c ->> 'verdict' AS verdict, c ->> 'name_score' AS score
  FROM feature.place_wikipedia_matches AS m,
       jsonb_array_elements(m.evidence -> 'candidates') AS c
 WHERE c ->> 'verdict' LIKE 'sibling_%' OR c ->> 'verdict' = 'near_name'
 LIMIT 100;

-- 두 번 관측 대기·재판정 요청·QID 충돌
SELECT feature_id, place_name, state, reason, demotion_observed_at, recheck_requested,
       evidence -> 'pending_demotion' AS pending, evidence -> 'qid_conflict' AS conflict
  FROM feature.place_wikipedia_matches
 WHERE demotion_observed_at IS NOT NULL OR recheck_requested
    OR reason IN ('qid_conflict', 'qid_taken');
```

공개 응답에서 보이는지는 `GET /v1/features/{feature_id}`의 `visitor_info_supplements`로 확인한다. 공개 읽기는
지금 규칙 판·대상 범위·판정 때 이름 = 지금 이름·차단 아님일 때만 낸다(ADR-131 §1).

## 3. 잘못 붙은 매칭 막기 — 차단 목록

차단은 (장소, Wikidata QID) 한 쌍이다. 넣는 즉시 공개 읽기에서 사라지고, 다음 run부터 그 QID는 그 장소의 후보가
되지 않는다(이미 `matched`면 다음 판정이 두 번 관측을 기다리지 않고 바로 내린다).

```sql
BEGIN;
SET ROLE ktm_feature_schema_owner;
INSERT INTO feature.place_wikipedia_blocks (feature_id, wikidata_qid, reason, blocked_by)
VALUES ('<feature_id uuid>', 'Q123456', '형제 문서 오매칭 — 45호분 문서가 44호분에 붙음', '<운영자 식별자>')
ON CONFLICT (feature_id, wikidata_qid) DO NOTHING;
-- 판정 행을 바로 재판정 대상으로(선택)
UPDATE feature.place_wikipedia_matches SET recheck_requested = true
 WHERE feature_id = '<feature_id uuid>';
COMMIT;

-- 확인
SELECT * FROM feature.place_wikipedia_blocks WHERE feature_id = '<feature_id uuid>';
```

- `reason`은 비지 않은 500자 이내, `blocked_by`는 200자 이내(개인 이메일 대신 운영자 식별자).
- 풀기: 같은 롤로 `DELETE FROM feature.place_wikipedia_blocks WHERE feature_id = … AND wikidata_qid = …;` 다음
  run이 다시 판정한다.
- kill switch·대상 정리(prune)는 차단 목록을 지우지 않는다.

## 4. 끄기 (kill switch)

1. Manager compose에서 Map api와 Map Dagster code-server 둘 다 `KOR_TRAVEL_MAP_WIKIPEDIA_ENABLED=false`로 바꾸고
   재기동한다. api는 그 즉시 빈 목록을 낸다(표를 읽지 않는다).
2. `place_wikipedia_supplements`를 한 번 돌리면 외부 호출 없이 판정 행을 전부 지운다(`purged`). 차단 목록은 남는다.
3. PinVi 쪽만 숨길 때는 pinvi-api의 `PINVI_WIKIPEDIA_ENABLED=false`(PinVi ADR-082).

## 5. schedule 켜기 (표본 감사 뒤)

표본 감사에서 오매칭이 없거나 차단으로 다 처리됐을 때만 `place_wikipedia_supplements_monthly_schedule`을 켠다. 켜기
전에 ADR-131 §3의 처리량 기본값(run 예산·미매칭 재판정 주기)을 다시 정하고
[wikipedia-visitor-supplement-etl.md](../etl/wikipedia-visitor-supplement-etl.md) §3을 고친다.
