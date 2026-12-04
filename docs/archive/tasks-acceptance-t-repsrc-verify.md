# tasks-acceptance 아카이브 — `T-REPSRC-VERIFY` (완료)

> `T-REPSRC-VERIFY`의 해제 조건 원문이다. 절은 닫혔고, live 문서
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

## T-REPSRC-VERIFY

ADR-133(구현 PR — journal 2026-11-29·11-30). 462는 자동 적용이 아니다 — Manager의 Map migration one-shot이 full writer
drain 아래에서 돌린다(ADR-133 배포 절). 그 뒤 읽기 전용으로 잰다.

- [x] alembic head가 `462_representative_base_writes`이고 provider patch 본문에 `462 ADR-133` 줄이 둘(registry 선검증·대표
  gate) 있다. migration 로그에 `NOTICE 462 ADR-133: 대표 관측이 없어 남긴 섞인 Feature 1, 실패해 대기열에 남긴 Feature 0`.
  — 2026-12-04 prod 읽기 전용(generation `36bfd323`(Map #1608, 2026-12-03 11:34Z 기동)): head `468_dedup_review_rescore`(462 위), `apply_provider_feature_field_patch` 본문의 `462 ADR-133` 2회.
  one-shot 로그는 다시 읽지 않았다 — 그 "남긴 1건"은 아래 셋째 항목대로 해수욕장 적재 뒤 0이다.
- [x] `feature.feature_secondary_source_fields` 행 수가 배포 전 비대표 primary 연결(prod 819) 중 base 값이 있던 원천 수와
  맞는다(없던 것은 다음 적재에서 채워진다).
  — 2026-12-04 prod 읽기 전용(generation `36bfd323`(Map #1608, 2026-12-03 11:34Z 기동)): 819행(그중 방문 안내 690), 다중 primary Feature 817.
- [x] ADR-133 "확인"의 첫 질의(base에 대표가 아닌 연결 원천 값)가 배포 직후 **1건**(해수욕장 대표·TourAPI base — 대표
  관측이 어디에도 없어 462가 고치지 못한다)이고, #1583 해수욕장 적재 run 뒤 **0건**이다. 0이 아니면 runbook
  `representative-source-base.md` 2로 남은 Feature를 본다.
  — 2026-12-04 prod 읽기 전용(generation `36bfd323`(Map #1608, 2026-12-03 11:34Z 기동)): **0건**. 그 해수욕장 Feature(`01a1c43a…`)의 base 25 field 전부 대표(해양수산부) 명의.
- [x] `feature.feature_base_reprojection_queue` 0행(실패·보류 행이 있으면 `last_error`를 적고 원인을 고친다).
  — 2026-12-04 prod 읽기 전용(generation `36bfd323`(Map #1608, 2026-12-03 11:34Z 기동)): 0행.
- [x] 다중 원천 dataset(박물관 표준·국가유산·TourAPI 관광지)의 다음 run metadata에 `secondary_observed`가 나오고 보조 관측
  `updated_at`이 전진하며, master의 `row_revision`은 비대표 원천 변경만으로는 오르지 않는다. `base_reprojection_failed` 0.
  — 2026-12-04 prod 읽기 전용(generation `36bfd323`(Map #1608, 2026-12-03 11:34Z 기동)): TourAPI 관광지 run `97be5303`(2026-12-02 19:45Z) `secondary_observed` 125·`base_reprojection_failed` 0
  (박물관·국가유산 run은 0이라 키를 내지 않는다 — `etl.py`는 0이 아닐 때만 싣는다). 보조 관측 `updated_at` 최신 12-02 20:25Z,
  819행 중 339행이 Feature `updated_at`보다 1분 넘게 뒤다(보조 갱신이 master를 건드리지 않음).
- [x] F10(대표 원천 drift) 0건 유지, 철회됐거나 비활성 dataset의 원천이 대표인 다중 primary Feature 0건(살아 있는
  primary가 남은 경우).
  — 2026-12-04 prod 읽기 전용(generation `36bfd323`(Map #1608, 2026-12-03 11:34Z 기동)): 정합성 보고 2026-11-30~12-03 F10 모두 0, 죽은 대표 0건.
