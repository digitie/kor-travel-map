# tasks-acceptance 아카이브 — `T-HIKE-COURSE-FOLLOWUP` (완료)

> `T-HIKE-COURSE-FOLLOWUP`의 해제 조건 원문이다. 절은 닫혔고, live 문서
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

## T-HIKE-COURSE-FOLLOWUP

#1573(코스 적재·구간 은퇴 한 transaction) 적대 리뷰가 남긴 후속. 대량 은퇴 run의 fence 보유 시간은 ADR-128 개정 절.

- [x] (a) `retire_features_by_source_entity_ids` 행 단위 은퇴(57k 왕복+savepoint)를 집합 단위 SQL로 — 같은 결과·전이
  기록, transaction 시간 실측 단축. #1575: 로컬 실측 3,000건 52.3 s → 5.1 s로 닫는다(prod 구간은 이미 거의 retired라 다음
  run으로 잴 수 없다 — 대량 은퇴 run이 생기면 그 run 로그의 fence 보유 시간을 본다).
- [x] (b) `_INACTIVATE_BY_ENTITY_IDS_SQL`에 병합 master 보호 — 아직 주장하는(철회되지 않은, 461 `withdrawn_at`) 다른
  primary만 센다. 순차 철회 두 시나리오·chunk 분할·재출현 해제 시험 포함.
- [x] (c) krforest 원천 0행이면 커버리지 가드(`source_segment_count` 0)를 우회해 코스 전체가 부재 은퇴될 수 있다 — 빈
  snapshot은 은퇴 전에 실패.
- [x] (d) 코스에 묶이지 않은 구간은 원천에서 사라져도 은퇴되지 않는다 — 덮지 못한 구간 id로 부재 은퇴를 한 번 더.
- [x] (e) knps 경로(`knps_trails`) 구간 은퇴>0 run의 tracked finish·seal integration 시험.
