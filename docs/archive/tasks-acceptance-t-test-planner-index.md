# tasks-acceptance 아카이브 — `T-TEST-PLANNER-INDEX` (완료)

> `T-TEST-PLANNER-INDEX`의 해제 조건 원문이다. 절은 닫혔고, live 문서
> [`../tasks-acceptance.md`](../tasks-acceptance.md)가 220 KiB(225,280 bytes)
> 상한에 닿아 `docs/tasks-rule.md` §8대로 분리했다(2026-11-29).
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

## T-TEST-PLANNER-INDEX

- 대상: `tests/integration/test_tvn34_public_projection_spine.py::test_public_partial_indexes_have_exact_state_predicate_and_explain_proof`.
  `enable_seqscan=off`인데도 플래너가 `idx_features_updated_keyset` 대신 다른 경로를 고르는 실행이 있다 — #1328
  브랜치 GitHub CI glibc job 2/3 실패(2026-10-15~16, run 38802087146·38826531437), n150 CI-parity 1회 실패, 격리 재실행은
  매번 초록. 같은 세션 앞쪽 통합 테스트가 롤백으로 남긴 dead tuple·자동 ANALYZE 시점에 따라 통계가 달라지는 것으로 본다.
- 해제 조건: (1) 원인을 실측으로 확정한다(실패 실행의 전체 plan 기록 — 지금 단언 메시지는 plan을 잘라 낸다).
  (2) 시드 뒤 대상 표 `ANALYZE` 또는 쿼리별 플래너 설정 고정 등으로 **결정적으로** 만든다 — 재시도·skip 금지.
  (3) 앞쪽에 대량 적재·롤백 테스트를 둔 순서로 20회 연속 초록(n150), 그리고 고정을 되돌리면 같은 순서에서 빨강이
  재현됨을 보인다. (4) 단언이 실패할 때 plan 전문을 남긴다.
- 구현 메모(2026-10-17, `fix/t-test-planner-index`): **원인** — 같은 열 `(updated_at DESC, feature_id DESC)`의 partial
  `idx_features_updated_keyset`과 술어 없는 `idx_features_admin_updated_keyset`이 경쟁한다. seed가 전부 공개 행이라 3축
  술어 선택도가 1이고 partial의 이점은 Filter 비용(약 0.19)뿐이다. 앞 테스트가 공개 행을 commit→delete하고 admin 목록처럼
  admin 인덱스만 훑으면 죽은 항목의 LP_DEAD 표시가 admin 쪽에만 남아 다음 insert가 admin에서만 자리를 다시 쓰고 partial은
  page를 쪼갠다 — n150 재현 partial 622~744 page vs admin 127 page, 그때 plan: `Limit (cost=0.29..6.91) -> Index Scan using
  idx_features_admin_updated_keyset ... Filter: (lifecycle_state = 'active' ...)`(CI 실패 `0.41..6.79`와 같은 꼴). **고정**:
  (a) 테스트 transaction 안에서 keyset 인덱스 쌍 두 벌(updated·lower name)을 `REINDEX`(롤백되어 흔적 없음) — 크기가 이
  테스트의 데이터로만 정해진다; (b) 같은 수의 비공개(`draft`) 행을 더 새 `updated_at`으로 심고(그중 25행은 같은 이름) —
  admin 경로가 반을 걸러야 해 추정 비용 차가 18% 이상(시나리오 실측); (c) 실패하면 plan 전문을 남긴다. 재시도·skip 없음.
  재현 하네스는 n150 전용 scratch(커밋 안 함): 앞 테스트가 25 000행 commit→delete→admin 순회 ×4.
