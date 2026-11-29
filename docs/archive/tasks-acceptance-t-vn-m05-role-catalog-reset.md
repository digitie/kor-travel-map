# tasks-acceptance 아카이브 — `T-VN-M05-ROLE-CATALOG-RESET` (완료)

> `T-VN-M05-ROLE-CATALOG-RESET`의 해제 조건 원문이다. 절은 닫혔고, live 문서
> [`../tasks-acceptance.md`](../tasks-acceptance.md)가 220 KiB(225,280 bytes)
> 상한에 닿아 `docs/tasks-rule.md` §8대로 분리했다(2026-11-29).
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

## T-VN-M05-ROLE-CATALOG-RESET

> **완료 — 2026-08-31 `docs/tasks-done.md`로 이관.** 아래는 판정 근거 보존용이다.

- [x] D1. `31fe73ad`·`b22bfb8c`·`c6c73cdf` 세 candidate를 각각 `target_not_isolated`·
  `foreign_membership`·`foreign_membership` terminal로 보존하고 재시도하지 않는다.
- [x] D2. 재시도 금지가 문서로 선언돼 있다.

**판정: 충족. 실행 잔여 없음 — `tasks-done.md` 이관 대상이다.** (이 항목이 왜 열려
있었는지는 문서에 근거가 없었다. 조건을 적고 나니 닫을 수 있다는 것이 드러난다.)

### 측정 오류 정정 (2026-09-08)

**"n150에 예약 백업이 아예 없다"는 틀렸다.** `digitie`의 crontab에 셋이 매일 돈다:

```
CRON_TZ=UTC
15 3 * * * KTDM_BACKUP_ROOT=/home/digitie/backups ... run-standalone-backup.sh geo_dagster 4
30 3 * * * KTDM_BACKUP_ROOT=/home/digitie/backups ... run-standalone-backup.sh concierge  7
55 3 * * * KTDM_BACKUP_ROOT=/home/digitie/backups ... run-standalone-backup.sh pinvi      7
```

`/home/digitie/backups`에 세 role 모두 dump + `.sha256` + `.manifest` 삼종이 보존 정책대로
있고(각 12·21·23 파일), 로그는 2026-08-21부터 **18일 연속 성공, 실패 0건**이며 GC가 하루
한 건씩 지운다. 즉 "주기 백업이 최근 성공과 bounded retention으로 수렴한다"는 부모 전제는
**수렴할 대상이 돌지 않는 상태가 아니라 이미 돌고 있었다.**

**왜 틀렸나.** `backup_root_for_role()`은 `KTDM_BACKUP_ROOT`가 없으면 `~/backups`로 떨어진다.
cron은 그 값을 명시하지만, **root로 실행한 `ktdctl db-backup list`는 `/root/backups`를 본다.**
2026-09-07 실측이 root로 돌았고, 그래서 "백업 0건"으로 읽혔다 — 실제로는 다른 디렉터리를
보고 있었다. `sudo ls /root/backups`는 지금도 원장이 적은 그대로다(`map_application` 1건,
`map_dagster` 1건, `pinvi` 2건).

**이 정정이 뒤집지 않는 것.** `map_application`은 어느 cron에도 없다 — 그것은 `T-VN-H43`의
의도된 보류다. 그리고 M05-2가 근거로 삼은 사실, 즉 **manual-feature evidence를 담은
`map_application` backup이 만들어진 적이 없다**는 그대로다: home root의 것은 2026-08-22
(614MB, 300 이전 세대), root의 최신 것은 2026-09-07 23:26에 내가 만든 것이다.

**교훈은 도구가 아니라 관측 지점이다.** 같은 명령이 실행 사용자에 따라 다른 곳을 본다.
"없다"를 기록하기 전에 **어디를 봤는지**를 함께 기록해야 한다.
