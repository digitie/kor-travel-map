# tasks-acceptance 아카이브 — `T-FE-MOCK-FLAKE` (완료)

> `T-FE-MOCK-FLAKE`의 해제 조건 원문이다. 절은 닫혔고, live 문서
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

## T-FE-MOCK-FLAKE

```markdown
- [x] **T-FE-MOCK-FLAKE** — mocked checkpoint 해소, n150 live GET-only 잔여

  **초기 관찰(2026-08-21)**: System logs 표의 첫 columnheader `생성`이 15초 안에
  보이지 않았다(`admin-ops.spec.ts:744`, 당시 위치). 앞선 filter control 단언은 모두
  통과하므로 표 mount 전에 header를 단언하는 순서 문제로 보였고, n150 5회 실행 중 2회
  실패했다. 부하가 높을 때 재현됐으며 mocked config가 `retries: process.env.CI ? 1 : 0`이라
  **로컬은 재시도가 없어** 느린 렌더가 곧 실패가 됐다.

  당시 이 spec은 완료된 C7 browser evidence 이식이 건드리지 않았고 mocked checkpoint는
  CI 잡이 아니라 수동 게이트였다. 따라서 표/행이 도착한 뒤 header를 단언하도록 고정하고,
  재시도로 덮지 않는 방향으로 처리했다. 아래 PR #1059에서 실제 mock 응답 부재까지 해소했다.
  2026-08-21 PR #1045에서 표별 locator scope와 body row 준비 대기, `aria-busy` 해제 대기를
  추가했다(`09d47cf7` → `d208b76a`). 전문 리뷰어 2명이 누적 diff를 재검토해 P0/P1/P2
  0건을 확인했다. 이후 self-owned mock backend가 로그 두 stream을 응답하지 않아
  `aria-busy=true`가 15초 유지되던 경계를 PR #1059에서 생성 OpenAPI 타입 기반 BFF mock으로
  고정했다. targeted `/v1/ops/logs` 1회와 5회 반복(총 6/6)이 통과했다. mocked checkpoint
  부분은 해소됐다. 이후 기준선 경계 정리로 현재 suite가 284개가 됐는데 failure manifest가
  285개로 남아 reporter gate를 fail-closed 한 drift를 PR #1077에서 재고정했다. exact clean
  checkout의 self-owned checkpoint D는 284/284 passed, manifest 일치, reporter gate true와
  runner exit 0으로 끝났고, owned container·network·image·임시 runtime은 모두 정리됐다.
  2026-08-26 n150에서 현재 local-only 런북 자격증명으로
  `logs.live.spec.ts`만 `--workers=1 --retries=0`으로 다시 실행했으나, auth setup이
  다시 `401`으로 중단되어 두 `GET` 전용 본문은 시작하지 않았다. 임시 브라우저 세션·실패
  산출물은 즉시 폐기했다. 따라서 현 배포 runtime과 일치하는 승인된 읽기 전용 자격증명과
  허용 origin을 값 비노출으로 제공받은 뒤에만 재개한다. 자격증명을 추측·회전·우회하거나
  기존 스모크 자격증명을 재사용하지 않는다.
- `T-C7-SCOPE-REGISTRY`와 `T-C7-LIVE-SERIAL`은 PR #1038에서 완료했다. scope 선언
  주체·조회 표면을 `integration-map.md` §3.7과 ADR-088 결과에 정본화했고,
  `external_system:c7-e2e` live write 3종에는 cross-worker `mkdir` 잠금을 결선했다.

**2026-09-07 전수 조사 — 아래 §의 2026-08-26 서술이 낡았다. 그러나 항목은 열려 있다.**

낡은 부분: "auth setup이 401로 중단되어 두 GET 전용 본문이 시작조차 못 했다"는 현재
사실이 아니다. n150 실측으로 `logs.live.spec.ts:30`(system/API 목록 실제 REST 렌더)과
`:50`(필터·페이지 크기 GET-only 조작)이 배포 스택에서 **4회** 통과했다 —
`~/d1-live.log`(2026-09-04, `11 passed 1.3m`), `~/d1-live-{c72456f6,bbd65766,2127bcf7}.log`
(09-05~06, 각 `11 passed`). 전부 `Running 11 tests using 1 worker`이고 CI env 미설정이라
`retries: 0`이다.

낡지 **않은** 부분: 그 실행이 이 항목을 닫지는 않는다. 2026-08-26 기록이 같은 겹침을
이미 검토하고 **명시적으로 기각**했다 — "H46H의 data-independent 실제 UI 11개 통과를
무효화하지 않지만, 실제 logs acceptance를 완료로 승격할 근거도 아니다". 해제 조건은
"승인된 **읽기 전용** 자격증명"을 요구하는데 D1 스모크는 admin 자격증명으로 돌았다.

mocked 절반은 HEAD에서 재확인했다 — `e2e/mocked-failure-manifest.json`의
`discoveredTests` 284와 `testInventorySha256`이 현 suite와 exact 일치한다.

**소유자 판정.** admin 자격증명으로 돈 D1 스모크가 조문의 "승인된 읽기 전용
자격증명" 요건을 갚는가. 갚지 않는다면 그 자격증명은 소유자만 줄 수 있다.

**2026-09-07 소유자 판정 — D1 실측이 자격증명 요건을 갚는다. 항목을 닫는다.**

AC7이 요구한 "배포 runtime과 일치하는 승인된 자격증명 + 허용 origin"은
`T-VN-41F1D-D1` 실행이 갚는다는 판정이다. 그 실행에서 `[setup] authenticate admin (live)`이
통과했고(로그인 POST 200 = 공개 origin 허용까지 통과), 자격증명은 0600 파일로만 두고
실행 후 삭제됐으며 로그에 남지 않았다(`grep -c PASSWORD = 0`).

**충족 근거.**

| 조건 | 상태 | 근거 |
|---|---|---|
| AC1 mocked flake 근본 수리 | 충족 | `admin-ops.spec.ts`의 표별 locator scope + `aria-busy` 해제 대기(PR #1045) |
| AC2 생성 OpenAPI 타입 기반 BFF mock | 충족 | PR #1059. `e2e/tsconfig.json`이 mock을 `src/api/types.ts`에 컴파일 타임 결박하고 CI `type-check`가 매 PR 검사 |
| AC4 reporter gate drift 해소 | 충족 | **HEAD에서 재계산 확인** — `mocked-failure-manifest.json` `discoveredTests` 284, `testInventorySha256`이 현 suite와 exact 일치 |
| AC6 n150 live GET-only 실행 | 충족 | `logs.live.spec.ts:30`·`:50`이 배포 스택에서 **4회** 통과(`~/d1-live.log` 외 3건, 각 `Running 11 tests using 1 worker`, CI env 미설정이라 `retries: 0`) |
| AC7 승인된 자격증명 | **충족(소유자 판정)** | 위 |

**남는 잔여를 감추지 않는다.** AC3(mocked targeted 6/6)과 AC5(284/284 전량 통과)의
receipt는 2026-08-21~26 것이고, 그 체크아웃은 현 HEAD보다 frontend/src 커밋 5개 뒤다
(`8078b110` `/v1/debug` 표면 제거 등이 `src/api/types.ts` 158줄·`src/lib/proxy.ts` 17줄을
바꿨다). mocked checkpoint는 CI job이 아니라 **수동 게이트**라 자동 재검증이 없다.

그 위험을 기계가 덮는 범위는 분명하다 — CI `type-check`가 매 PR에서 mock↔생성 타입
drift를 잡고, AC4의 manifest 결박은 HEAD에서 방금 재계산했다. 덮지 못하는 것은
"현 HEAD에서 284개가 실제로 통과하는가"이며, 그것이 이 항목의 잔여 위험이다.
```
