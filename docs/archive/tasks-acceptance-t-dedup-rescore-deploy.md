# tasks-acceptance 아카이브 — `T-DEDUP-RESCORE-DEPLOY` (완료)

> `T-DEDUP-RESCORE-DEPLOY`의 해제 조건 원문이다. 절은 닫혔고, live 문서
> [`../tasks-acceptance.md`](../tasks-acceptance.md)가 220 KiB(225,280 bytes)
> 상한에 닿아 `docs/tasks-rule.md` §8대로 분리했다(2026-12-04).
>
> **본문은 바이트 단위로 보존했다** — 옮기기만 했고 한 글자도 고치지 않았다
> (파일 끝 빈 줄만 하나로 정규화).
>
> **분리 전에 쟀다.** `scripts/archive_task_ledger_section.py`가 확인한 것:
> 이 절의 fence 마커 0개(짝), 시작·끝 경계 모두
> fence 밖, 그리고 옮긴 뒤 두 파일의 `parse_checkboxes` 결과 합이 옮기기 전과
> **다중집합으로 같음**. 2026-09-13에 제목 기준으로 원장을 통째로 쪼개려다
> 되돌린 적이 있는데, 그때 깨진 것이 바로 이 성질이다.
>
> 과거 검색은 `rg <패턴> docs/archive/`.

## T-DEDUP-RESCORE-DEPLOY

정의 정본은 data-model.md §9.2와 "feature 정합성 리포트 단계적 도입" 2026-11-30 개정, 기대값은 runbook
`dedup-review-rescore.md` §3(2026-11-30 prod 읽기 전용 실측).

- [x] 468 migration이 2차 배포 체인(463~467) 뒤로 rebase돼(`down_revision`·receipt head CHECK에 앞선 head 전부) 머지되고,
  `consistency_dedup_refresh` 창(05:45 KST~)을 피해 배포됐다(468 `lock_timeout` 5초).
  — 2026-12-04 prod 읽기 전용: #1591 머지(`e80639d5`), head `468_dedup_review_rescore`. 2026-12-01 05:45 KST run(F1 343, 06:23 KST
  끝)과 09:12 KST 수동 run(F1 0) 사이에 적용 — 창 밖.
- [x] PinVi admin exact 재vendor가 같은 회전에 머지됐다 — `_CONSUMED_ENDPOINTS`의 `GET /v1/ops/dedup-reviews` parameter 집합에
  `eligibility`가 있고 vendored admin sha256이 `contracts/vnext/openapi-diff-v1.json` admin baseline과 같다.
  — 2026-12-04: 운영 PinVi 핀 `ab67456f`의 `test_kor_travel_map_ops_contract.py`에 `eligibility`, vendored admin sha256
  `537ac006…`이 Map baseline과 같다.
- [x] 배포 뒤 첫 `consistency_dedup_refresh` run의 보고: F1 = 0(종전 343), F4 metadata `pending_count` 약 7,580·
  `pending_all_count` 약 9,115, F7 약 31. `severity_max`가 ERROR가 아니다(F1이 다시 켜졌다면 runbook §5 질의로 원인 기록).
  — 2026-12-04: 보고 `4185f9ce`(run `54b1c83b`, 2026-12-01 00:12Z) F1 0, F4 `pending_count` 7,578·`pending_all_count` 9,116,
  F7 33, `severity_max` WARN.
- [x] 같은 run의 `rescore_stale_dedup_reviews` SUCCESS, metadata `examined`·`updated`·`by_eligibility`·`regression_count` 기록.
  예상(refresh가 다시 내보낸 행은 upsert가 `eligible`로 채워 재채점 대상이 아니다): `feature_ineligible` 약 1,537,
  `below_threshold` 13 이상, `unjudged`(선형 겹침 약 120 + 다시 내보내지지 않은 규칙 기록 없는 행). 그 뒤
  `scored_at IS NULL`인 pending 행 0.
  — 2026-12-04: `54b1c83b` SUCCESS, `examined` 1,751·`updated` 1,751·`dropped` 63, `by_eligibility` feature_ineligible 1,538·
  below_threshold 17·unjudged 196, `regression_count` 34(rescore 33·upsert 1). 2026-12-04 pending 14,480 중 미채점 0.
- [x] 다음 run의 보고: F7이 0~수 건(그 하루 데이터 변화만), F4 `below_threshold_count` 기록.
  — 2026-12-04: 보고 `b328503f`(2026-12-01 20:45Z) F7 0, F4 `below_threshold_count` 17. 그 뒤 12-02 F7 1, 12-03 F7 11.
