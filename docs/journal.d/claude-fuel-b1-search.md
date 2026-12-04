## 2026-12-05 — 주유소 place PG 정본 유지 + payload 정규화·매일 적재(PR #1635)

- 소유자 결정: B-1(주유소 PG place 퇴역)·검색 투영 기각 → 주유소는 canonical place로 남는다(ADR-114 결정 7 ② 닫음,
  `T-STATE-03` ② 하지 않음).
- 원인 실측(prod 읽기 전용, dataset 99 직전 두 적재 짝 11,758): payload hash 100% 변경, 유가·가격 시각·판촉 키를 빼면 3.3%,
  좌표 3·이름 46. 원천 `raw`에 섞인 가격 때문에 unchanged 경로와 ADR-116 geo 재사용이 꺼져 75분 전량 재기록·역지오코딩이었다.
- 코드: `providers.opinet.OPINET_STATION_VOLATILE_RAW_KEYS`(유종 `_P`·`_DT`, `MARKER_P`, 판촉 `*_CONTS` 5) 제거 뒤 hash,
  run metadata `fuel_station_payload_{total,changed,changed_ratio}`(0.3 초과 경고), cron `5 3 * * 1` → `35 0 * * *`(이름은
  유지 — instigator 고아 방지). 배포 뒤 첫 적재 1회만 전량.
- 리뷰 2인 APPROVE. 배포 메모: 배포 전 `ops.dagster_schedule_overrides`에 이 schedule 행이 없는지 확인, 첫 전량은 낮에 수동 실행.
- 다음: 배포 뒤 둘째 적재의 `fuel_station_payload_changed_ratio`·run 시간·stamp 수 확인(`T-FUEL-PAYLOAD-STABLE`).
