# 인수인계 2026-12-05 — 다음 Map·PinVi rot과 열린 작업

Claude 세션 사용량이 바닥나 Codex(또는 다음 세션)가 이어받는다. 이 문서가 이어받을 일의 정본이다.
비밀·내부 IP는 적지 않는다 — 실제 값은 n150 호스트와 Manager `.env`에만 있다.

## 0. 지금 상태 (2026-12-05 KST 07:30 무렵)

- Map main: #1611~#1638 머지 완료. alembic head **472**(#1626). #1637(473)은 CI 마지막 1개 대기, 이 문서 PR보다 먼저 머지된다.
- PinVi main: #859~#862 머지 완료(#862 = `daily_summaries`를 weather에서 직접 읽음).
- n150 `/` 사용률 85%(다른 에이전트가 정리). preflight는 90%에서 FAIL.
- 열린 PR (머지 순서대로):
  1. **Map #1633** journal 조각 방식 — 리뷰 APPROVE(델타 포함), CI green. #1637 다음에 머지. 이 PR 이후 모든 PR은 `docs/journal.md`·`CHANGELOG.md`를 직접 고치지 않고 `docs/journal.d/`·`changelog.d/` 조각을 더한다(`docs/tasks-rule.md` §9). 후속 nit PR 브랜치는 이미 push됨(조각 `--check`를 lint에 연결, 예외 조건 축소, BOM).
  2. **Map #1635** 주유소 P1 — 원천 payload에서 휘발 키(`*_P`·`*_DT`·`MARKER_P`·`*_CONTS`)를 빼고 hash, 주유소 place 적재 주 1회 → 매일. 적대 리뷰 진행 중이었다(결과 미반영 — 아래 §2).
  3. **Map #1639** `transport_ref.kind="fuel_station"` — #1635 위에 쌓임(stacked). OpenAPI user·full, types 2곳, contracts 지문. #1635 다음 머지.
  4. **PinVi #863** 주유소 상세 유가 칸 — Map #1639의 `fuel_station` kind 소비. Map보다 먼저 배포해도 안전(잠자는 분기).

## 1. 다음 rot 범위와 순서

범위: Map main(#1639까지) + PinVi main(#863까지) + common ui 0.2.9(이미 main). 주유소 payload 모양이 바뀌므로
**#1635와 #1639는 반드시 같은 배포**여야 첫 적재 전량 재기록(주유소 약 11.8k행, 약 75분)이 한 번으로 끝난다.

1. #1635·#1639 리뷰 지적 반영 → 각 CI green → #1635 머지 → #1639를 main 위로 리베이스/동기화(이제 #1633 규칙: 조각만) → CI green → 머지. alembic 변경 없음.
2. PinVi #863 리뷰 → CI green → squash 머지.
3. n150 `/` < 90% 확인(`preflight.sh chain` PASS).
4. rot 실행(§3).
5. rot 뒤: Manager #680 설치(§4), 확인(§5).

머지 규칙: Map·transport·weather·common은 merge commit, PinVi·Manager·라이브러리는 squash. main 직접 push 금지. 코드 PR은 CI green + 적대 리뷰 2인 뒤 머지, 문서·기계적 변경은 예외.

## 2. #1635·#1639 리뷰 결과 (2026-12-05, 둘 다 APPROVE, 막는 결함 없음)

배포 전 필수 확인: `SELECT * FROM ops.dagster_schedule_overrides WHERE schedule_name='feature_place_transport_fuel_stations_weekly_schedule'` —
행이 있으면 코드의 매일 cron이 무시된다(`schedule_overrides.py:107`). 첫 전량 run(약 75분)은 가능하면 낮에 수동 실행.
배포 뒤: 첫 run `changed_ratio`≈1·모든 주유소에 `transport_ref kind=fuel_station`, 둘째 run `changed_ratio`<0.05.
반영 요청한 nit(작성 에이전트가 처리 중, 남았으면 이어서): payload 밖 필드 변경 시 재기록 원칙 런북, `changed_ratio`>0.3 경고,
contracts `openapi-diff-v1.json` 생성기로 재생성, `FUEL_STATION_CATEGORY`→`PlaceCategoryCode.TRANSPORT_FUEL`, `transport_ref` 설명 첫 문장,
PinVi #863은 상태 id 404(Valkey 8h·PG 매일 갱신 차이)에서 가격 칸만 숨길 것. 롤백은 이미지 되돌림(전량 재기록 1회 더).

### 원래 리뷰 체크리스트

- 저장 payload에서 가격·판촉 키를 빼도 그 값을 읽는 곳이 없는가(admin UI, export, PinVi, Feature 속성, 검색 텍스트). `raw_payload_hash = hash(raw_data)` 불변식은 유지된다(저장 payload 자체를 정규화).
- 빼는 키 목록이 실제 OpiNet 원천 키를 다 덮는가(`python-opinet-api` 로컬 체크아웃, transport export 모양).
- 매일 적재 시각이 KST 05:45~07:00 창·무거운 job과 겹치지 않는가. #1631 이후 schedule 기본값은 `schedule_defaults.py`가 정본.
- `fuel_station_state_feature_id(uni_id)`가 Valkey 상태 id와 모든 주유소에서 같은가.
- OpenAPI 변경이 additive뿐인가, 두 곳 types(admin frontend·user-client) 재생성, contracts 지문.

## 3. rot 실행 (n150)

스크립트: `docs/runbooks/handoff/rot-pair.sh`(rot5x 호스트 스크립트를 일반화). 호스트 전제 파일은 스크립트 머리말에 있다.

```sh
# 개발 PC(WSL)에서. MAP·PV는 머지된 main의 40자 sha.
MAP=$(git -C <map-checkout> rev-parse origin/main); PV=$(git -C <pinvi-checkout> rev-parse origin/main)
tr -d '\r' < docs/runbooks/handoff/rot-pair.sh | ssh n150 'sudo -n tee /root/rot-pair.sh >/dev/null && sudo -n chmod 700 /root/rot-pair.sh'
ssh n150 "sudo -n systemd-run --unit=rot-<tag> --collect --setenv=GEO_READY_URL=<geo>/v1/readyz \
  /bin/bash /root/rot-pair.sh <tag> $MAP $PV 'Apply Map <sha8> (#1633 #1635 #1637 #1638 #1639) + PinVi <sha8> (#862 #863)'"
# 진행 확인 (ROT_DONE까지)
ssh n150 'sudo -n grep -v WAIT /root/rot-<tag>.log'
```

- `<tag>`는 매번 새 값(예: `r54a`). 같은 tag면 스크립트가 거부한다.
- `<geo>`는 Manager가 정본인 geo origin(odroid). 값은 Manager `.env`/registry에서 읽는다.
- 스크립트가 하는 일: 조율 대기(다른 rot/manager unit 없음, global lock 비어 있음, 05:45~07:00 창 밖) → PinVi DB 백업 → `freeze_all.py stop`(3회 재시도) → 게이트(preflight PASS, io-guard 0, Dagster run 0, map DB vacuum 0, geo ready 3/3) → `chain-guard-pv.sh`(= `chain17.sh` + `PINVI_OVERRIDE`) → rebuild commit 직후 unfreeze → D1·D2 결과.
- 성공: 로그에 `D1D2_GREEN`. 실패면 `/root/chain-<tag>.log`와 `journalctl -u chain-guard-<tag>`를 본다. **`--restart` 금지**, `git worktree prune` 금지.
- Map alembic 469~473은 Manager one-shot migrate가 적용한다(api entrypoint도 `alembic upgrade head`).
- 첫 회전에서 #1631의 새 `unfreeze`가 schedule 저장 행을 지우고 코드 기본값(48개 RUNNING)으로 수렴시킨다. 롤백 시 주의는 `scripts/n150/README.md` §코드 기본값이 정본.

## 4. rot 뒤 Manager #680 설치

Manager main(#680 = Map 운영 경고 logger를 공용 run의 `managed_python_loggers`에 등록)을 n150에 설치하고,
dagster instance 설정을 다시 준비한 뒤 공용 daemon·webserver·code-server를 다시 만든다. **Map run이 하나도 없을 때**
한다. 절차는 Manager 저장소 runbook(dagster-instance-config prepare)이 정본.

## 5. rot 뒤 확인

- Map: alembic head 473, `/ops/logs`에 MCST 실패 sensor(`mcst_job_failure_sensor`) RUNNING, F1 수치 배포 전과 같음(워터마크 backfill).
- 주유소: 다음 날 첫 적재 1회만 전량(약 75분), 그다음부터 run metadata의 changed/total이 수백/11.8k. PinVi에서 검색으로 연 주유소에 유가 칸.
- PinVi #862: Map API 로그에서 `/nearest`·`/locations/{id}`에 `sections=daily_summaries` 0건(명령은 PinVi `docs/integrations/kor-travel-weather.md` §10.6).
- Telegram 경보 chat id: PinVi admin 쪽 값은 이 rot에서 반영된다(Manager `.env`는 이미 바뀜).

## 6. 그 밖의 열린 작업

| 항목 | 상태 / 다음 할 일 |
| --- | --- |
| weather `daily_summaries` 퇴역 | 1단계(PinVi #862) 완료. 2단계 Map `T-STATE-WEATHER-DAILY-RETIRE`: job·schedule 제거 배포 → Valkey 키 정리 → section·OpenAPI 정리. 3단계 weather W5 route 제거(접근 0건 하루 확인 뒤). 4단계 요약 보존 31→15일(소유자 승인, **마지막에**, 되돌릴 수 없음). 계획 정본: weather `docs/design/weather-detail-state-cache.md` §9 |
| transport 고속도로 (Codex 배포 완료) | 04:20 KST 보존 job 첫 실행 결과, 24h WAL 비교(배포 전 기준값 기록), 12-08 일별 분할 전환 효과, 2027-01-12 무렵 legacy 표 삭제(약 35GB). transport #353(0058) 배포 여부 확인 |
| weather (Codex 배포 0051 확인됨) | #337 보존 정리 따라잡기·디스크 회수 확인 |
| MOIS | #1615 배포 뒤 `feature_place_mois_licenses_job` 재실행 여부 소유자 결정, MCST↔MOIS 중복 68건 검토 |
| #1633 후속 nit PR | 브랜치 push됨. #1633 머지 뒤 PR 열고 CI green이면 머지 |
| 롤백 노트 | #1631: 새 방식 회전 뒤 #1631 이전 이미지로 되돌리면 schedule 48개 STOPPED — `start` 또는 snapshot 회전 |
