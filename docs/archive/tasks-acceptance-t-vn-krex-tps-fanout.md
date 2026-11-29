# tasks-acceptance 아카이브 — `T-VN-KREX-TPS-FANOUT` (완료)

> `T-VN-KREX-TPS-FANOUT`의 해제 조건 원문이다. 절은 닫혔고, live 문서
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

## T-VN-KREX-TPS-FANOUT

**무엇이 참이면 닫히는가.**

1. [x] krex 요청이 **프로세스 수와 무관하게** 초당 5건을 넘지 않는다 —
   `feature_update_runner`의 `provider_rate_gate`(advisory lock + 교대 간격).
2. [x] **동시 run을 흉내 내는** 검사가 있다. 한 프로세스 안에서만 재면 지금도
   초록이었다 — 그래서 이 구멍이 안 보였다.
   (`test_queue_serializes_rate_gated_providers.py` + 등록 완전성 lint)
3. [x] **집행하지 않는다 — 그리고 그것이 맞다.** 조문이 허용한 두 답 중 뒤쪽이다.

   `ops.provider_refresh_policies`는 **prod에서 0행이다**(2026-09-16 실측, seed도 0).
   그리고 행이 없을 때 `_skip_reason()`은 `"allow_targeted"`로 **fail-open**한다
   (`feature_update_executor.py:386-388`). 그래서 gate가 그 테이블을 읽게 만들면
   **읽을 값이 없어 통과**시키고, 지금처럼 언제나 적용되는 코드 상수보다 **나빠진다.**
   상한을 DB로 옮기는 것은 그 테이블이 실제로 채워지고 fail-**close**가 된 뒤의 일이다.

   같은 테이블의 `max_requests_per_day`·`min_interval_seconds`도 호출을 막지 않는다 —
   전자는 upsert 시 간격 정합성 검증에만(`provider_refresh_schema.py:73-86`), 후자는
   consistency 리포트의 SLA 판정에만 쓰인다. **세 필드 다 기록이지 집행이 아니다.**
   그 사실을 `docs/etl/upstream-quota.md` §2에 적었다.
4. [x] gate가 prod 실행 경계에 있다 — t44a 배포(`e9b877b39`) 후 컨테이너에서 직접
   읽었다: `PROVIDER_RATE_GATES = {'krex': 0.2}`, 선언 operation 4건,
   `FeatureUpdateAssetRunner.__call__`이 gate를 지나며 **계수기보다 바깥**이다.
   (아직 남은 것: krex run이 실제로 동시에 뜬 사례에서 합계를 관측한 것은 아니다 —
   prod feature materialization이 0건이라 그 사례가 없다.)

**무엇이 관측됐나 — 2026-09-14.** 근거·수치·표는 `docs/etl/upstream-quota.md` §2
"열려 있는 구멍"이 정본이다. 요약: 큐 센서가 틱당 RunRequest를 10개 내고
`dagster.yaml`이 4를 동시에 돌려 버킷이 넷 → **최대 20 TPS**. 순차성은 run **하나
안에서만** 참이었다. 적대 리뷰어 둘이 독립적으로 같은 자리를 짚었다.
