# tasks-acceptance 아카이브 — `T-VN-39-PROVIDER-PAGINATION` (완료)

> `T-VN-39-PROVIDER-PAGINATION`의 해제 조건 원문이다. 절은 닫혔고, live 문서
> [`../tasks-acceptance.md`](../tasks-acceptance.md)가 220 KiB(225,280 bytes)
> 상한에 닿아 `docs/tasks-rule.md` §8대로 분리했다(2026-12-04).
>
> **본문은 바이트 단위로 보존했다** — 옮기기만 했고 한 글자도 고치지 않았다
> (파일 끝 빈 줄만 하나로 정규화).
>
> **분리 전에 쟀다.** `scripts/archive_task_ledger_section.py`가 확인한 것:
> 이 절의 fence 마커 2개(짝), 시작·끝 경계 모두
> fence 밖, 그리고 옮긴 뒤 두 파일의 `parse_checkboxes` 결과 합이 옮기기 전과
> **다중집합으로 같음**. 2026-09-13에 제목 기준으로 원장을 통째로 쪼개려다
> 되돌린 적이 있는데, 그때 깨진 것이 바로 이 성질이다.
>
> 과거 검색은 `rg <패턴> docs/archive/`.

## T-VN-39-PROVIDER-PAGINATION

```markdown
- [x] T-VN-39-PROVIDER-PAGINATION — **provider 종료 조건 퇴화를 upstream에서 고친다** (2026-09-11 완료)
```

**무엇이 참이면 닫히는가.**

1. `python-datagokr-api`의 `services/pagination.py:iter_pages`가 짧은 페이지 종료에
   `total` 가드를 되돌린다(예: `len(items) < num_of_rows and seen >= total`).
2. `python-krheritage-api`의 `services/search.py:iter_pages`도 같다.
3. 두 리포에 그 성질을 고정하는 회귀 테스트가 있다 — "행 하나가 걸러진 만재 페이지"
   에서 계속 페이지네이션하는 것을 본다.
4. Map 핀을 그 커밋으로 올린다. Map 쪽 `_iter_datagokr_standard`/
   `_iter_krheritage_details` 우회는 **그대로 둔다** — 방어는 중복이어도 좋다.

**근거.** 2026-09-11 실측: datagokr `b8f1254`가 `reached_known_end`
(= `total_count <= page_no * num_of_rows`) 가드를 떨어뜨렸고, 같은 범위가
`standard.py:list`에 행 단위 `except ValidationError: continue`를 넣었다. 둘이
겹치면 18,000건 데이터셋이 999건에서 예외 없이 끝난다. krheritage는
`if len(result.items) < page_size: return` 하나뿐이고 결측 key row를 skip한다.
Map은 위임을 끊어 스스로를 지켰으나 **다른 소비자는 노출돼 있다.**

**2026-09-11 진행.** 1·2·3은 닫혔다 — datagokr `0f1f236`(PR #16), krheritage
`b86a094`(PR #10). krheritage는 `total` 가드가 아예 없었으므로 되돌릴 것이 없었고,
대신 **행이 아니라 페이지 수**로 세게 했다(`page >= ceil(total/page_size)`). 이쪽이
엄밀히 낫다 — 행을 세면 걸러진 행 때문에 `seen`이 `total`에 영원히 못 미쳐 tail에서
매번 여분 요청이 붙지만, 페이지를 세면 걸러져도 정확히 끝난다. datagokr은 이미
`total_pages` 가드가 있어 그것을 살리고 짧은 페이지 규칙만 `total`로 조건화했다.
회귀 테스트 8건(두 리포 4건씩) + 기존 82건 통과. **4도 닫혔다** — 두 PR이 머지됐고
Map 핀 3자리를 올렸다(#1204 `7b2e9ecf`). 표면 manifest는 `pinned_sha` 둘만 바뀌어
공개 멤버 집합이 불변임이 함께 증명된다.
