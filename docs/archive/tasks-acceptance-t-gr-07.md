# tasks-acceptance 아카이브 — `T-GR-07` (완료)

> `T-GR-07`의 해제 조건 원문이다. 절은 닫혔고, live 문서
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

## T-GR-07

구현 뒤 문서 — 설계 §11 T-GR-07의 문서 항목 중 ADR·etl·integration-map·원장은 PR-0(이 PR)가 선반영했고 남은 것만
여기(§T-GR-00 범위 메모). 수정 파일: `docs/adr/109-geo-release-regeocode.md`(상태 accepted, 열린 결정의 결론 반영),
`docs/runbooks/geo-release-regeocode.md`(신규 1쪽: 흐름도, 배포 순서 geo backfill → PinVi 재vendor → Map pair →
Manager `dagster.yaml` concierge lane(concierge ADR-49 refresh job용, Map 변경 아님 — ADR-109 결정 5.4) → concierge(설계 §9), "첫 토큰은 왜 계획 0건인가(기준선, 소유자 결정 2026-10-15)" FAQ, `data_token` 없음 빨간 Skip 대응, `run_not_launched`/`no_progress`
대응, 큐 worker 겹침, 검증 지표, 롤백 A→B→A가 새 `plan_seq`로 도는 이유), `CHANGELOG.md`(`### geo 릴리스 재지오코딩
(2026-10-xx, ADR-109)`), `docs/etl/address-geocoding.md`·`integration-map.md`·`mois-license-feature-etl.md`·
`concierge-feature-etl.md`·`feature-id-determinism.md`·ADR-108의 "계획/미구현" 표식 제거, `docs/tasks.md`/
`tasks-done.md`/`resume.md`/`journal.md`. 의존: T-GR-01~06·08. 규모 S. doc-only, 즉시 머지.

- `scripts/check_journal_update.py`·`tests/lint/test_task_ledger_conventions.py`·docs 크기 lint 초록.
- `integration-map.md` §2에 geo ↔ Map 항목이 "계획"이 아니라 현재 동작으로 적혀 있고, geo 저장소 ADR-069 참조
  (저장소명+번호)가 남아 있으며 geo 쪽 ADR-069 상태가 accepted임을 확인해 적었다(교차 저장소라 링크가 아니라 참조).
- 정본 문서에 "proposed, 미구현" 표식이 남아 있지 않다 — `rg "ADR-109 p[r]oposed" docs/ --glob '!docs/journal.md'
  --glob '!docs/resume.md' --glob '!docs/tasks-done.md' --glob '!docs/archive/**'` 0건(append-only 원장·아카이브는
  과거 항목을 편집하지 않는다, `tasks-rule.md` §8).
