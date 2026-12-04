# tasks-acceptance 아카이브 — `T-MATCH-SELECTORS-PR1` (완료)

> `T-MATCH-SELECTORS-PR1`의 해제 조건 원문이다. 절은 닫혔고, live 문서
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

## T-MATCH-SELECTORS-PR1

근거: ADR-134, 설계 `docs/architecture/feature-match-selectors.md` §5·§7. 코드·시험·OpenAPI·계약 지문은 Map PR-1이 싣는다.

- [x] 측정 게이트: n150에서 main 빌드 기준선(`kind×4`)과 PR 술어로 사례 (0)·(a)~(e)를 재고 PR 본문에 싣는다 — (0)은 EXPLAIN
  Filter 동일·p50 측정 오차 안, (a)~(e)는 cluster Gather·Parallel Seq Scan 유지·SubPlan 없음, items
  `idx_features_coord_gist` 주도, p50 +10% 이내. 넘으면(특히 (a)) 수치와 함께 머지 전 소유자·리뷰어 판단을 받는다.
  #1593 본문: (0) 1.00·0.98(계획 동일), (a) 1.23 — 2026-12-04 소유자 수락(정확성 우선, 설계 §5 판정), (b)~(e) 0.57~1.05.
- [x] PinVi PR-2a(Map PR-1 머지 커밋 기준 user·service·admin exact 재vendor, `_CLIENT_QUERY_PARAMETERS` in-bounds에
  `match`·`exclude`)가 머지되고 쌍 교체(`rotate-pinned-pair`)가 M05 preflight를 통과한다. PinVi #833(`ff54ea04` 재vendor)·
  #834(PR-2b), 배포 쌍 map `36bfd323`·pinvi `ab67456f`에 셋 다 포함(2026-12-04 확인).
- [x] 배포 확인 3종이 운영 Map API에서 참이다: `match=bogus` → 422 `unknown_kinds`, `match=place:06020000&exclude=place:06020000`
  → 200·`items == []`, 선택자를 보낸 응답에 `meta.feature_match`. 결과를 journal에 남긴다. 2026-12-04(map `36bfd323`,
  PinVi service token — 공개 키 0행): 422 `["bogus"]`, 200·0건·echo, 선택자 응답에만 키(옛 `kind` 응답엔 없음).
