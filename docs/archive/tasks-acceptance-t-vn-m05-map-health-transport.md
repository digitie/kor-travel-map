# tasks-acceptance 아카이브 — `T-VN-M05-MAP-HEALTH-TRANSPORT` (완료)

> `T-VN-M05-MAP-HEALTH-TRANSPORT`의 해제 조건 원문이다. 절은 닫혔고, live 문서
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

## T-VN-M05-MAP-HEALTH-TRANSPORT

**규명된 원인**: 경합이 아니었다. Manager driver가 생성한 Compose override가
`ports: !reset`을 썼는데, Compose에서 `!reset`은 "지우고 아래 값으로 교체"가 아니라 해당
attribute를 default(빈 list)로 되돌리는 태그다. 의도는 `!override`였다. 그래서
`services.api`에 `ports` key가 아예 없는 상태로 렌더링됐고(`api_has_ports=false`, rendered
config 실물에서 확인), 컨테이너 내부 healthcheck와 `up --wait`는 통과하는데 **host publish
socket이 애초에 존재하지 않았다.** driver는 없는 포트에 1초 간격 6회 재접속하고 종료했다.

이것이 `41be91fe`·`5512ce12`·`b46743ea`·`9b6eab1e` 네 candidate가 서로 다른
Map/PinVi/Manager revision에서 **동일 지점**에 멈춘 이유다 — Map/PinVi source와 무관한
정적 결함이므로 source를 바꿔서는 통과할 수 없었다.

- [x] B1. rendered Compose override가 Map API의 host loopback publish를 실제로 남긴다
  (`!reset` → `!override`).
- [x] B2. 같은 결함을 execution 소비 전에 잡는 preflight가 있다 — Manager
  `scripts/m05_isolated_e2e.py`의 `runtime_loopback_publish_invalid`(Docker inspect
  바인딩 확인)와 `runtime_loopback_publish_config_invalid`(rendered config 확인).
  (원 인용 SHA `1f20ab36`은 세 저장소 어디서도 해석되지 않아 file 참조로 교체했다.)
- [x] B3. 후속 candidate가 Map health를 통과한다. 2026-08-30 Compose `!override` 보정
  이후 phase가 `map_subscription_http_failed` → `runtime_command_failed` → PinVi 경계로
  전진했다.
- (귀속) B4. Map `/health`의 성공 종료 관측 의무는 그 사건을 소유한
  `T-VN-M05-ACTIVATION`의 A3에 귀속했다 — 같은 사건 하나를 두 task가 각자 기다리는
  중복 부기였다(`docs/reports/map-stall-root-cause-2026-08-31.md` §3 I-6).

**판정: 충족(수리 측 완료, 관측 의무는 ACTIVATION에 귀속) — 2026-08-31
`docs/tasks-done.md`로 이관.**
