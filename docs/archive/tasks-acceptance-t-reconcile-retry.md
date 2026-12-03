# tasks-acceptance 아카이브 — `T-RECONCILE-RETRY` (완료)

> `T-RECONCILE-RETRY`의 해제 조건 원문이다. 절은 닫혔고, live 문서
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

## T-RECONCILE-RETRY

배경: ADR-111 결과 §"reconcile sensor 재시도 설계는 후속". 406이 2026-10-12 고착(53200)의 원인을 없앴으므로 급하지
않다. 아래가 모두 참이면 닫는다.

- **잃지 않는다.** 어떤 실패·넘침·재시작에서도 Dagster watermark가 반영하지 않은 run을 지나가지 않는다(DB root가
  없는 run 포함 — 넘침으로 버린 run을 DB page가 다시 집는다는 가정 금지).
- **tick 시간이 유계다.** 실패·성공 합계로 한 tick의 벽시계 상한이 sensor 평가 timeout(기본 60초)보다 확실히 짧고,
  그 상한 안에 cursor 갱신이 끝난다. cursor commit이 DB page 목록 조회 성공에 결박되지 않는다.
- **알림은 경과 시간으로.** "같은 run이 처음 실패한 뒤 N분"으로 멈춤을 알린다 — 서명이 번갈아 바뀌어도 시계가
  초기화되지 않는다. 55P03 같은 일시 실패도 오래 지속되면 알린다.
- **gate 경합과 lock_timeout을 가른다.** root 완결의 gate try 실패는 lock_timeout과 다른 전용 SQLSTATE(또는 표지)로
  구별한다 — 모든 55P03을 "gate 바쁨"으로 보지 않는다.
- **닫기는 명시 목록만.** 닫을 수 있는 SQLSTATE를 명시 목록으로 두고, DB root가 없는 run·취소 중 root·이미 terminal인
  root에서 각각 무엇을 하는지 정한다(닫을 수 없는 머리는 알리고 수동으로 넘길 경로가 있다 — O5(i)).
- **retry_after는 실패 시각 기준**, tick 시작 기준이 아니다. cursor는 비면 앞 판과 바이트가 같고, 커져도 tick body
  크기가 유계다.
- 설계 입력: #1319 리뷰 3회(parking 표 A-H1·A-H2·A-M1~M3·A-L3·B, 최종 H1~H3·M1~M3·L1~L4)와 journal 2026-10-13 ADR-111 항목.
- 설계안: ADR-112(accepted). 위 조건 하나하나가 어디서 충족되는지는 그 ADR의 "해제 조건 대응" 표에 있다.
  닫으려면 ADR-112를 소유자가 승인하고(열린 결정 O1~O5), 그대로 구현하고, 조건마다 검사 하나씩 두어 변이로 빨개지는 것을
  확인해야 한다. 설계 문서만으로는 닫지 않는다.
- 1단계(ADR-112 0-1)는 닫지 않는다.
