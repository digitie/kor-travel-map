# tasks-acceptance 아카이브 — `T-VN-D2-RESIDUE` (완료)

> `T-VN-D2-RESIDUE`의 해제 조건 원문이다. 절은 닫혔고, live 문서
> [`../tasks-acceptance.md`](../tasks-acceptance.md)가 220 KiB(225,280 bytes)
> 상한에 닿아 `docs/tasks-rule.md` §8대로 분리했다(2026-12-01).
>
> **본문은 바이트 단위로 보존했다** — 옮기기만 했고 한 글자도 고치지 않았다
> (파일 끝 빈 줄만 하나로 정규화).
>
> **분리 전에 쟀다.** `scripts/archive_task_ledger_section.py`가 확인한 것:
> 이 절의 fence 마커 4개(짝), 시작·끝 경계 모두
> fence 밖, 그리고 옮긴 뒤 두 파일의 `parse_checkboxes` 결과 합이 옮기기 전과
> **다중집합으로 같음**. 2026-09-13에 제목 기준으로 원장을 통째로 쪼개려다
> 되돌린 적이 있는데, 그때 깨진 것이 바로 이 성질이다.
>
> 과거 검색은 `rg <패턴> docs/archive/`.

## T-VN-D2-RESIDUE

```markdown
- [ ] T-VN-D2-RESIDUE — **D2가 run마다 은퇴 Feature 1행을 prod에 남긴다**
```

**무엇이 참이면 닫히는가.**

1. [x] D2가 완주한 뒤 prod에 그 run이 만든 행이 **하나도 남지 않는다** —
   **#1218(`fc6e7efb`, 2026-09-12)이 이미 고쳤다.** `purge`를 러너 호출부와
   supervisor 허용목록 양쪽에 들여 lane 안에서 돌게 했다.
2. [x] 그 성질을 재는 검사가 있다 — `tests/lint/test_lane_operations_are_declared_once.py`
   (같은 PR, 10 passed). lane operation 선언이 세 군데에서 갈라지지 않는 것을 본다.

**2026-09-16 정정 — 이 조문은 닫힌 지 나흘 지나 있었다.** 고침(#1218)은
2026-09-12에 들어왔는데 조문만 열린 채 남았다.

**t44a 배포(2026-09-16)의 D2 산출물이 그것을 직접 증명한다** —
`/var/lib/kor-travel-map/admin-feature-live-acceptance/run-6955e21e…/direct-purge.json`:

```json
{"action": "purge", "counts": {"features": 0, ...},
 "purged": {"features": 1, "field_overrides": 7}, "lane_residue_total": 0}
```

lane이 만든 Feature 1건과 딸린 override 7건을 **실제로 지웠고** 잔여물 0이다.
prod에서 따로 센 `feature.features` **0행**과 일치한다 — lane의 자기 신고와 DB 실측이
같은 답을 낸다. 그리고 `run-admin-feature-live-acceptance.sh:488`이
모든 게이트 뒤에서 `run_helper purge`를 부르고, `admin_feature_live_supervisor.py:560`의
`choices`에 `purge`가 있다 — 이 절이 "넷뿐이다"라고 적은 목록은 낡았다.

**남은 교훈은 원장 쪽이다.** 고쳐도 조문이 닫히지 않으면 열린 항목이 실제보다
많아 보이고, 그 상태로 "다음 한 작업"을 고르면 이미 끝난 일을 다시 연다 —
방금 그럴 뻔했다.

**무엇이 관측됐나 — 2026-09-11.**

D2가 `phase: passed`로 완주한 직후 prod에 `E2E TVN36 state fixture {run_id}` 한 행이
`retired/suppressed`로 남아 있었다(`features_total=1`). lane의 자기 잔여물 검사는
통과했다 — 그 검사가 세는 것은 provider fixture 쪽이고, API-owned 행의 삭제는
`purge` action의 몫이기 때문이다.

그런데 **D2는 `purge`를 부르지 않는다.** `admin_feature_live_supervisor.py`의
`--helper-action` 선택지는 `seed`·`cleanup`·`audit`·`api-audit` 넷이고,
`run-admin-feature-live-acceptance.sh`도 그 넷만 부른다. `purge`의 유일한 호출자는
clone lane(`run-admin-feature-clone-live-acceptance.sh`)이며, 그 lane은
`E2E_ADMIN_FEATURE_FIXTURE_CONFIRM_*` 세 변수를 넘기지 않아 helper가 먼저 멈춘다.

즉 **D2를 돌릴 때마다 prod가 은퇴 행 하나씩 늘어난다.** 2026-09-11에는 손으로
306의 감사 경로(`feature.purge_manual_feature`)를 불러 정리했고 잔여물 0을 확인했다.
그 손작업이 규약이 되어서는 안 된다.

**적대 리뷰(2026-09-11)의 완결성 비평이 이것을 지목했다** — purge 경로를 고치는 데
리뷰 한 축을 썼는데, 정작 그 경로는 D2에서 도달 불가였다는 것이 함께 드러났다.
