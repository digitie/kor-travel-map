# dedup 검토 큐 재채점·정합성 F1/F4/F7 읽는 법 (2026-11-30, alembic 468)

정의 정본은 `docs/architecture/data-model.md` §9.2(큐 열)와 "feature 정합성 리포트 단계적 도입" 절
(2026-11-30 개정)이다. 이 문서는 운영 절차만 둔다. 모든 질의는 읽기 전용이다. 연결은 Map API 컨테이너의
DSN에서 유도한다(포트를 외워 쓰지 않는다 — `docs/integration-map.md`).

## 1. 무엇이 바뀌었나

- **F1**(ERROR)은 활성 dataset의 source entity 중 `source_links`에도, 설계상 link 없이 닿는 계보에도
  닿지 않는 것만 센다. 계보 면제는 정확한 조건으로만 한다: 가격 **응답** entity(`price_response`)를 값 행이
  가리킬 때, 보강 검토 큐가 **accept 전**(pending·rejected·ignored) 쥐고 있을 때, MCST 테마 붙임 apply
  판정이 link를 약속하지 않았을 때(ambiguous·unresolved·마지막 snapshot 부재). 비활성 dataset은 통째로 뺀다.
  그래서 F1이 켜지면 위 계보가 아닌 link 누수다 — 다만 새 계보(다른 보강 큐 등)가 생기면 그것도 F1에
  보인다(§5 마지막 절). batch 게이트(`full_load_batch_consistency_gate`)는 이 신호로만 막힌다.
- **F4·F7**(WARN)은 두 Feature가 모두 dedup 대상(활성·공개·유효·primary source, 점 규칙은 좌표까지)인 pending
  쌍만 센다. refresh 쓰기 직전 재확인과 같은 술어다.
- **F7은 하루 차분 지표다.** refresh가 다시 내보낸 행은 upsert가, 내보내지 않은 행은 재채점이 매일 baseline을
  다시 깐다. 그래서 F7은 "어제 refresh 뒤 바뀐 것"만 본다. 회귀의 지속 흔적은 큐 행의 `peak_total_score`·
  `peak_scored_at`(pending 동안의 최고점 — 지금 점수와의 차가 누적 하락이다. 하루씩은 작아도 여러 날 쌓인 하락이
  보인다)과 재채점 op metadata `regressions`에 있다. `regressions`는 그 run의 두 쓰기 경로 — refresh upsert(다시
  내보낸 쌍)와 재채점 — 에서 10점 이상 떨어진 쓰기를 하락 폭 순으로 **상위 100건**만 싣고(`path`로 경로 구분),
  `regression_count`·`regression_count_by_path`는 전체를 센다. refresh op metadata에도 upsert 경로분이 따로 있다.
- **refresh가 다시 내보내지 않은 pending 행은 닫지 않고, 그 행의 진입 규칙으로 다시 매긴다.** upsert가 후보를
  올린 규칙(`match_rule` — 점수·같은 이름·점수 또는 같은 이름·선형 겹침, `max_distance_m` 반경,
  `include_auto_merge` 밴드)을 행에 남기고, `consistency_dedup_refresh` job의 `rescore_stale_dedup_reviews` op가
  refresh 뒤 같은 규칙(반경은 다시 잰다)으로 점수·`eligibility`·`scored_at`을 갱신한다. 닫지 않는 이유는 관리자
  검토 기록을 지우지 않고, 일시적 데이터 변화로 닫혔다가 다시 열리는 flap을 막기 위해서다. 판정(병합·거절·
  무시)은 언제나 관리자가 한다. 재채점 경계는 refresh가 시작할 때 읽은 **DB 시각**이다.

| `eligibility` | UI 라벨 | 뜻 | 관리자 할 일 |
|---|---|---|---|
| `eligible` | (배지 없음) | 마지막 채점에서 그 행의 진입 규칙 만족 | 평소대로 검토 |
| `below_threshold` | 후보 규칙 미달 | 두 Feature는 dedup 대상인데 지금 데이터로는 진입 규칙 미달 — 점수 문턱(65점)·같은 이름·반경·종류·행사 회차 중 하나 | 대개 거절(`rejected`). 원천 오류로 점수가 떨어진 진짜 중복이면 병합 |
| `auto_merge_band_excluded` | 자동 병합 점수대 | 점수가 자동 병합 밴드(85점 이상)로 올랐는데 그 행의 규칙이 그 밴드를 큐에 올리지 않는다(`include_auto_merge=false` scope). **미달이 아니라 강한 중복이다** | 상세 비교 뒤 대개 병합. 거절하지 않는다 — "후보 규칙 미달"과 섞지 않으려고 따로 둔 값이다 |
| `feature_ineligible` | dedup 대상 아님 | 한쪽 이상이 은퇴·비공개·격리·대표 원천 없음(점 규칙은 좌표 없음까지) | 대개 무시(`ignored`) — 상대가 병합 패자면 이미 끝난 쌍이다 |
| `NULL` | 미판정 | 선형 겹침 규칙 행(점 두 개로는 다시 볼 수 없다 — upsert·재채점 모두 NULL), 또는 진입 규칙 기록이 없는 행(468 이전)이 너그러운 해석을 통과 | 상세 비교로 직접 판단. refresh가 다시 내보내면 규칙이 채워지고 판정된다 |

## 2. 관리자 UI

`/admin/features/dedup-reviews` — 점수 칸에 **후보 규칙 미달·자동 병합 점수대·dedup 대상 아님**만 배지가 붙는다
(적격·미판정은 배지 없음 — 대부분이 적격이라 소음이다). 필터 줄 **채점 판정**(전체·후보 규칙 미달·자동 병합
점수대·dedup 대상 아님·적격·
미판정)으로 고른다. 상세 비교 대화상자의 점수 줄에 마지막 채점 시각·마지막 채점 판정·진입 규칙(반경)·직전
점수가 있다. 채점 시각은 매일 같은 날짜라 목록에는 두지 않는다. 목록은 여전히 점수 내림차순이다.

## 3. 배포 뒤 첫 날 — 무엇을 기대하나

배포(468)는 `consistency_dedup_refresh` 창(05:45 KST 시작, p95 약 54분)을 피한다 — 정합성 보고 transaction이
큐 표를 읽는 동안 468의 ACCESS EXCLUSIVE가 `lock_timeout`(5초)에 걸린다. 정합성 보고는 job의 **첫 step**이라
그날 refresh 전 상태다. 2026-11-30 prod 실측(새 규칙을 읽기 전용으로 돌린 값)과 기대값:

| 보고 | 배포 직후 첫 보고(재채점 전) | 그 다음 보고(첫 재채점 뒤) |
|---|---|---|
| F1 | 0 (종전 343) | 0 |
| F4 `pending_count` | 약 7,580 (종전 9,115) — WARN 유지(임계 1,000) | 약 7,580 ± 그날 적재분 |
| F4 `pending_all_count` | 약 9,115 | 같음(닫지 않는다) |
| F4 `below_threshold_count` | 0(재채점 전) | 13 이상 — 아래 |
| F7 | 약 31 (종전 32~34) | 0~수 건 — 그 하루 사이 데이터 변화만 |

첫 refresh가 다시 내보낸 행은 진입 규칙이 채워지고 `eligible`이 된다. 나머지(규칙 기록 없는 468 이전 행)의
2026-11-30 분류 예상: dedup 대상 아님 1,537, 선형 겹침(판정 안 함) 120, 너그러운 해석에서도 미달(후보 규칙
미달) 13, 나머지는 다시 내보내지지 않았으면 미판정이다 — 반경·밴드를 몰라 적격이라 단정하지 않는다. op 출력
metadata의 `by_eligibility`·`regression_count`·`regressions`(상위 100건)로 확인한다. 468은 pending 행의
`peak_total_score`를 그때 점수로 채우므로(시각은 NULL) 첫 재채점 뒤 "최고점 − 지금 점수"가 배포 뒤 누적 하락이다.

## 4. 기존 F7 32건 처리 지침 (2026-11-30 목록)

모두 `mcst_*`·`datagokr_*` ↔ `visitkorea_tourist_attractions` 쌍이다. TourAPI 쪽 범주·좌표가 원천에서
바뀌어 점수가 떨어졌고, 대부분 refresh scope 밖으로 나가 다시 내보내지지 않는다 — 그래서 규칙 기록 없이
**미판정**이나 **후보 규칙 미달**로 보인다. 판정 배지보다 이 목록과 상세 비교를 기준으로 처리한다. 관리자 UI에서
dataset 필터(`mcst_cafe_bookstores_csv`)와 채점 판정 필터로 찾는다.

**북카페 쌍 대부분은 실제 중복이다 — 병합한다.** 같은 이름·수 m 안이고 TourAPI가 같은 서점을 관광지
범주(`01040000`)로 다시 실었을 뿐이다. master는 병합 화면 추천을 따른다.

| review(앞 8자리) | MCST 북카페 | TourAPI | 거리 |
|---|---|---|---|
| `f86f7192` | 최인아책방 | 최인아책방 | 0.1 m |
| `9d04533f` | 삼일문고 | 삼일문고 | 0.1 m |
| `dd0cb6e6` | 심플책방 | 심플책방 | 0.3 m |
| `b66026d1` | 책봄 | 책봄 | 0.7 m |
| `f54f79fe` | 동네책방 스몰굿씽 | 동네책방 스몰굿씽 | 0.9 m |
| `f3e216da` | 과학책방 갈다 | 과학책방 갈다 | 1.0 m |
| `1d2a09c1` | 물레책방 | 물레책방 | 1.0 m |
| `ac2b52f2` | 고래책방 | 고래책방 | 1.1 m |
| `968ddb0b` | 더폴락 | 더폴락 | 1.3 m |
| `b579050c` | 설악산책 | 설악산책 | 12.4 m |
| `fad67880` | 우리글방 | 우리글방 북카페 | 2.1 m |
| `f5520ea8` | 쓰다북스 | 쓰다북스 x 원더러스트커피 | 0.5 m |
| `bba22e60` | 북파크 | 북파크라운지 | 1.7 m |
| `b52ab1b5` | 카페틔움 | 독립서점 틔움 | 0.9 m |
| `380f3d26` | 연의공원북카페 | 에코스페이스 연의 | 0.1 m |

이름이 다른 북카페 쌍은 상세 비교로 한 번 더 본다 — `ac709cd6` 노들서가 ↔ 노들섬(섬 안 서점과 섬 전체로
보인다), `670304aa` 휘게문고 대전점 ↔ 디즈니스토어 현대프리미엄아울렛 대전점(같은 건물의 다른 가게로
보인다)은 같은 장소가 아닐 가능성이 높다.

**`다시서점`·`더샵갤러리`는 거짓 후보다 — 거절한다.** 이름만 같고 1.2 km(`07203e64` 다시서점)·8.4 km
(`3b944690` 더샵갤러리) 떨어진 다른 가게다. 같은 범주일 때 이름 0.45 + 범주 0.20 = 65점으로 문턱에 걸려
올라왔고, TourAPI 범주가 바뀐 지금은 45점이다. 이름이 같아 규칙 기록이 없는 동안에는 **미판정**으로 보인다
(같은 이름 규칙의 반경을 모르므로) — 배지와 무관하게 거절한다.

나머지 15건은 개별 판단이다 — 이름·좌표가 원천 수정으로 바뀐 쌍이다.

| review | 왼쪽 | TourAPI | 바뀐 것 |
|---|---|---|---|
| `6125ce30` | 덕유캠프농장 | 무주눈꽃 덕유캠프 | 이름 |
| `a61871cb` | 달궁힐링야영장 | 지리산국립공원 달궁2야영장 | 이름·좌표(438 m) |
| `3b2fc9cd` | 달궁힐링야영장 | 지리산국립공원 달궁1야영장 | 이름(67 m) |
| `6c757519` | 서린낙지 | 서울 종로 낙지볶음 골목 | 좌표(85 m) |
| `50aff60e`·`61992f30` | 부남강변유원지(MCST 두 dataset) | 부남강변 유원지 | 좌표(388 m) |
| `08b3f0f9` | 칠천량해전공원(표준데이터) | 칠천량해전공원전시관 | 좌표(69 m) |
| `c3b08112` | 오금근린공원 | 오금공원 | 좌표(530 m) |
| `57b51233`·`9927fb05` | 오금공원서울유아숲체험현장(MCST 두 dataset) | 오금공원 | 좌표(530 m) |
| `9ec80aaf`·`6300cba7`·`a2b6a783` | 인천아트플랫폼(MCST 세 dataset) | 인천 아트플랫폼 | 좌표(88 m) |

같은 TourAPI Feature에 MCST 여러 dataset이 걸린 묶음(부남강변·오금공원·인천아트플랫폼)은 하나를 병합하면
나머지가 `feature_ineligible`이 된다(TourAPI 쪽이 패자일 때) — 그 행은 무시로 닫는다.

## 5. 점검 질의

판정 분포와 아직 채점 안 된 pending 행(`eligibility` NULL은 미판정 — `match_rule`로 선형 겹침과 규칙 기록 없음을
가른다):

```sql
SELECT eligibility, match_rule, count(*), min(scored_at), max(scored_at)
  FROM ops.dedup_review_queue
 WHERE status = 'pending'
 GROUP BY 1, 2 ORDER BY 3 DESC;
```

`scored_at IS NULL`인 pending 행이 배포 뒤 첫 refresh가 지나도 남아 있으면 `rescore_stale_dedup_reviews`
op가 돌지 않았거나 실패했다 — 그 run의 op 로그를 본다(재시도는 남은 행부터 잇는다: 쓴 행은 `scored_at`이
경계 뒤가 되어 다시 읽히지 않는다). op가 `refresh_started_at` 없이 실행되거나 `batch_size`가 0 이하면 재시도
없이 실패로 끝난다 — 설정을 고친 뒤 job을 다시 돌린다.

후보 규칙 미달 목록(관리자 UI 필터와 같다):

```sql
SELECT q.review_id, q.total_score, q.peak_total_score, q.match_rule, q.max_distance_m,
       q.scored_at, fa.name, fb.name
  FROM ops.dedup_review_queue AS q
  JOIN feature.features AS fa ON fa.feature_id = q.feature_id_a
  JOIN feature.features AS fb ON fb.feature_id = q.feature_id_b
 WHERE q.status = 'pending' AND q.eligibility = 'below_threshold'
 ORDER BY q.total_score DESC;
```

점수 회귀 흔적 — F7은 하루 차분이라 사라진 회귀도 여기 남는다. 최고점은 오를 때만 바뀌므로 작은 변화가 흔적을
덮지 않고, 여러 날에 걸친 누적 하락도 보인다(`peak_scored_at` NULL = 468 이전 점수에서 시작한 최고점):

```sql
SELECT review_id, peak_total_score, total_score,
       peak_total_score - total_score AS drop, peak_scored_at, eligibility
  FROM ops.dedup_review_queue
 WHERE status = 'pending' AND peak_total_score - total_score >= 10
 ORDER BY drop DESC;
```

F1이 다시 켜졌을 때 — 어느 dataset·종류인가(F1 정의의 면제 계보를 그대로 옮긴 질의다):

```sql
SELECT pd.provider, pd.dataset_key, se.source_entity_type, count(*),
       min(se.first_seen_at), max(se.first_seen_at)
  FROM provider_sync.source_entities AS se
  JOIN provider_sync.provider_datasets AS pd ON pd.provider_dataset_id = se.provider_dataset_id
 WHERE pd.is_active
   AND NOT EXISTS (SELECT 1 FROM provider_sync.source_links AS sl
                    WHERE sl.source_entity_key = se.source_entity_key)
   AND NOT (se.source_entity_type = 'price_response'
            AND EXISTS (SELECT 1 FROM feature.feature_price_values AS pv
                         WHERE pv.source_entity_key = se.source_entity_key))
   AND NOT EXISTS (SELECT 1 FROM ops.enrichment_review_queue AS q
                    WHERE q.source_entity_key = se.source_entity_key
                      AND q.status <> 'accepted')
   AND NOT (se.last_seen_at <= COALESCE(
              (SELECT w.last_applied_at FROM provider_sync.theme_attach_watermarks AS w
                WHERE w.provider_dataset_id = se.provider_dataset_id), '-infinity'::timestamptz)
            AND NOT EXISTS (SELECT 1 FROM provider_sync.theme_attach_decisions AS t
                             WHERE t.provider_dataset_id = se.provider_dataset_id
                               AND t.natural_key = se.source_entity_id
                               AND t.state NOT IN ('ambiguous', 'unresolved')))
 GROUP BY 1, 2, 3 ORDER BY 4 DESC;
```

가격 값 면제는 `feature_price_values.source_entity_key` 인덱스 없이 돈다(2026-11-30 prod 0.2초). 가격 표가
커져 F1이 느려지면 후속 `T-F1-PRICE-ENTITY-INDEX`를 집는다.

새 계보(예: 다른 보강 큐)가 설계상 link 없이 entity를 쥐게 되면 F1 정의(`infra/consistency.py`
`CONSISTENCY_CASES` F1)와 data-model 절, 이 질의를 함께 고친다 — 하나만 고치면 보고와 문서가 갈라진다.
