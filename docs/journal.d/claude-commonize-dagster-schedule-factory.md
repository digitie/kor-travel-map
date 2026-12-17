## 2026-12-17 — 공용화: Map schedule 생성을 공용 `schedule_factory` 하나로

- 무엇: Map Dagster schedule 10곳(9개 모듈 — `schedules`·`maintenance`·`file_registry_scan`·`manual_provider_dedup`·
  `mois_source_sync`·`tourapi_photo_gallery`·`transport_state`·`weather_state`·`wikipedia`)이 각자
  `ScheduleDefinition`을 만들던 것을 `kortravelmap.dagster.schedule_factory.map_schedule` 한 경로로 모았다. 그
  위에 공용 `kortravelcommon.dagster_schedules.schedule_factory`(코드 위치 `MAP_CODE_LOCATION_NAME`·KST 고정,
  `coalescing_schedule` 합치기)가 있고, Map은 코드 기본 상태(`schedule_defaults`)와 cron override(`schedule_overrides`)만
  얹는다. Map 자체 합치기(`_coalescing_execution_fn`·`coalesce_active_runs`)는 지웠다.
- 바뀐 동작: 합치기가 두 schedule(MOIS 월간·산사태 6회)에서 **모든 schedule**로 넓어졌다 — 같은 job의 미종료 run이
  있으면 tick을 합친다(수동 run 포함). 예외는 run_config만 바꿔 같은 job을 나눠 쓰는 KNPS dataset 계열
  (`SHARED_JOB_FEATURE_LOAD_SCHEDULES`, 레지스트리에서 유도) — job 단위로 합치면 2분 뒤 dataset tick이 앞 run에 합쳐져
  그 달 적재가 빠진다. 미종료 상태는 공용 기준(QUEUED·STARTING·STARTED·CANCELING)이라 NOT_STARTED·MANAGED는 더는
  tick을 막지 않는다. 멈춘 QUEUED run 하나가 시계를 영원히 막지 않게 cron 최소 간격 세 배(하한 30분)를 공용
  `queued_stale_after_seconds`로 준다. 합친 tick의 skip 사유 문자열은 공용 기본값이다(옛 "<상태> run(<id>)" 문구 없음).
- 공용에 없는 것(후속 공용 단계 후보): `schedule_factory`의 schedule 단위 기본 상태(지금은 상태별 factory 둘),
  합치기 끄기·합치기 키(job 대신 tag/run_config — KNPS 공유 job), skip 사유에 막은 run id·상태 싣기.
- 다음: 배포 뒤 n150 Dagster UI에서 schedule 기본 상태·cron이 그대로인지(이름 집합 불변) 확인.
