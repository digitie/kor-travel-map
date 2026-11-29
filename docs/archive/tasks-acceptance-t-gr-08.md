# tasks-acceptance 아카이브 — `T-GR-08` (완료)

> `T-GR-08`의 해제 조건 원문이다. 절은 닫혔고, live 문서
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

## T-GR-08

ADR-109 결정 7. 수정 파일: `packages/kor-travel-map-dagster/src/kortravelmap/dagster/resources.py`(`mois_license_records`
:695 config `source_mode`; `PROVIDER_RECORD_RESOURCE_DEFINITIONS`의 datagokr_file_data·standard_data records resource),
`src/kortravelmap/infra/`(entity head current `source_records.raw_data` 조회 — `provider_dataset_id` 단위 keyset), 각
provider record 모델 `from_raw(raw_data)`, tests. MOIS의 replay 제외는 **별도 코드가 아니라** T-GR-03의 unchanged CTE
토큰 조건(`feature_geocode_stamps.reverse_outcome = 'not_called'`)이다 — replay 읽기 keyset이 선필터한다면 같은 술어로만
(`raw_data.legal_dong_code` 유무로 빼면 스탬프 없는 행이 `coverage.unstamped`에 영구히 남아 완료 판정이 불가능하다).
의존: T-GR-03·04. 규모 M. **가정**: `raw_data`가 fetch 시 record 모델 직렬화와 1:1 — 첫 단계에서 golden으로 확인하고,
아니면 그 provider는 fetch 모드로 남기고 이 절에 적는다.

- replay bundle == fetch bundle(golden, MOIS·datagokr_file_data·standard_data 3 provider).
- 스탬프 없는 payload-bjd 행 N건을 가진 MOIS 픽스처에서 replay 1 run 뒤 `not_called` 스탬프 N건·reverse 호출 0회·
  `coverage.unstamped` 0; 같은 픽스처로 두 번째 run은 변환 0건.
- replay run은 provider HTTP 0회(효과 테스트 — 전송 계층 fake가 호출을 센다).
- `became_current`가 항상 False(`fetched_at` 원 값 유지)이고 lifecycle 전이가 없다 — provider에서 사라진 entity를
  되살리지 않는다.
- MOIS replay 1 run 소요(격리 스택, 업종 하나)를 PR 본문에 기록한다.
- 구현 메모(2026-10-16, `feat/t-gr-08-replay-mode`, #1333 리뷰 반영): golden 통과 = 축제·standard 4종·fileData
  4종(9 operation, launchable = replay 목록 파생; 비활성 넷은 `skipped(disabled)`라 효과 없음). **MOIS는 golden
  실패**(raw가 record 필드 24개를 남기지 않는다) → replay 없음, **센서도 내지 않는다**(R2 — 전국 Phase A·50만 행·
  예정 밖 은퇴 방지; `SENSOR_MANUAL_OPERATION_KEYS`, 사유 값 재사용으로 OpenAPI 불변) → 운영자 수동 실행 뒤 skip.
  MOIS fetch는 TTL 안에서만 쿼터 0, 지나면 증분 Phase A가 data.go.kr 호출(TTL ≥168 권고). MOIS replay는 소유자 위임
  결정으로 당분간 없음(raw 전체 저장 기각, SQLite 무다운로드 replay는 필요 확인 시). "MOIS replay 소요"는 해당
  없음; MOIS 술어 항목은 fetch 경로 통합 테스트. replay는 seal·sync state를 쓰지 않고, 부분·빈 읽기/변환과 hash
  불일치는 commit 전 실패.
