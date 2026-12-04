# tasks-acceptance 아카이브 — `T-KRFOREST-FILE-DEPLOY` (완료)

> `T-KRFOREST-FILE-DEPLOY`의 해제 조건 원문이다. 절은 닫혔고, live 문서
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

## T-KRFOREST-FILE-DEPLOY

근거: 설계 `docs/etl/forest-feature-etl.md` §2.1, Map #1606·datagokr #28.

- [x] Map이 datagokr PR#28 main 머지 커밋에 핀되고(pyproject·`ci.yml`·`_provider_surface.json` 재생성·provider-contract §12) CI가 green이다.
  — 2026-12-04: pyproject `python-datagokr-api@36df1618`, #1606 CI green 머지(`41e7a7fa`, 2026-12-02 17:15Z).
- [x] 배포 뒤 첫 run metadata가 도청 재등록 15·같은 키 4·`retire_guard_explained_absent` 23·`retire_guard_absent` 1이고,
  §2.1 표의 옛 키 9개·도청 키 14개가 은퇴, 새 키 feature에 `phones`·`visitor_info`(간월·계명산은 `operating_status`)가 있다. journal에 남긴다.
  — 2026-12-04 (generation `36bfd323`(Map #1608, 2026-12-03 11:34Z 기동)): schedule run `69853324`(2026-12-03 19:05Z) SUCCESS, metadata 선택 167·도청 재등록 15·같은
  키 4·`explained_absent` 23·`absent` 1(부재율 0.55%). 옛 키 9 + 도청 14 + 두루웰 1 = 24 전부 retired·철회
  `provider_snapshot_absent`, 새 키 9 active·전화 1·`visitor_info`, 간월 `임시 미운영`·계명산 `휴장`. journal 2026-12-04.
