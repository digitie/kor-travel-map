# 백업 보존·감사 정책

`300` Alembic baseline부터 kor-travel-map의 백업은 **보존·감사·사고 분석용
artifact**다. 현재 배포물에는 이를 복원하거나 이전 revision으로 되돌리는 지원 경로가
없다. 이 문서는 현재 운영 계약만 설명하며, 과거 restore 절차는 실행 지침이 아니다.

## 현재 지원 범위

지원되는 쓰기 동작은 cold backup 생성뿐이다.

- Admin UI `/admin/backups`는 artifact 목록과 backup command만 노출한다.
- `POST /v1/admin/backups`는 기본적으로 plan을 만들고, 서버의 backup command 기능이
  명시적으로 켜진 경우에만 `execute=true`로 cold backup을 생성한다.
- standalone 개발 환경에서는 `scripts/docker-backup.sh`가 application DB, Dagster
  metadata DB, RustFS 데이터와 canonical manual-feature evidence를 하나의 artifact로
  남긴다.
- n150의 운영 backup 보존 위치·권한·실행 주체는 Docker Manager runbook이 정본이다.
  Map 저장소의 standalone compose 명령을 운영 환경에 대입하지 않는다.

### 외부 instance의 주기 백업 — 현행 (2026-09-08 실측)

`T-VN-H49` 계열이 요구한 "필요한 외부 DB마다 주기 실행과 보존 GC"는 셋에 대해 돌고 있다.
`digitie` crontab이 정본이고 root crontab·systemd timer가 아니다 — **조회를 root로 하면
다른 backup root(`/root/backups`)를 보게 되므로 "백업이 없다"로 잘못 읽힌다**(2026-09-07에
실제로 그렇게 오독했다).

| role | 주기 (UTC) | keep | 실측 |
|---|---|---|---|
| `geo_dagster` | 03:15 | 4 | 19/19 성공, 오류 0, GC 18회 |
| `concierge` | 03:30 | 7 | 19/19 성공, 오류 0, GC 14회 |
| `pinvi` | 03:55 | 7 | 19/19 성공, 오류 0, GC 15회 |

기간은 2026-08-21 → 2026-09-08이고, 각 role은 dump + `.sha256` + `.manifest` 삼종을 남긴다.
`KTDM_BACKUP_ROOT=/home/digitie/backups`가 cron 줄에 명시돼 있다.

**geo application DB는 다른 경로다** — Manager의 `scheduled_backup`이 24시간 주기로
`~/kor-travel-geo/data/backups`에 `.tar.zst`를 남기고 TTL 7일 / `keep_min` 3으로 정리한다.
2026-08-25 이후 디스크 부족으로 멈췄다가 2026-09-07에 재개됐으므로, "최근 성공으로
수렴한다"는 아직 증거가 모자란다(그것이 `T-VN-H49`에 남은 잔여다).

**`map_application`/`map_dagster`는 어느 주기에도 없다.** 그것은 누락이 아니라
`T-VN-H43`의 의도된 보류다(2026-08-06 소유자 지시) — n150은 실 production이 아니고 손상
시 재적재가 정책이다.

**off-box 사본은 아직 없다.** 코드는 있고(`offbox_backup_sync.py`, CLI, 상태 API)
`/opt/.../.env`에 `KTDM_OFFBOX*`가 0개다 — 목적지 호스트·계정·root ssh 키가 소유자 몫이다
(`T-VN-H49-OFFBOX`).

백업 생성은 기본적으로 writer가 멈춘 상태를 요구한다. 의도적인 best-effort snapshot은
명시 opt-in으로만 남길 수 있지만, 그것도 recovery point나 cutover rollback 근거가 되지
않는다.

## Artifact 의미와 읽기 전용 검증

현재 `scripts/docker-backup.sh`가 만든 `meta/manifest.json`은
`schema_version: 4`, `recovery_status: "audit_only_no_restore"`를 기록한다. 이 값은
artifact가 존재해도 현 배포물로 DB·볼륨을 되살릴 수 없다는 명시적인 증거다.

artifact는 감사 시점을 함께 읽을 수 있도록 다음 세 부분을 포함한다.

- application DB `kor_travel_map`의 `postgres/kor_travel_map.dump`
- Dagster metadata DB `kor_travel_map_dagster`의
  `postgres/kor_travel_map_dagster.dump`
- RustFS 상태의 `rustfs/rustfs-data.tar.gz`, 그리고
  `meta/manifest.json`·`meta/SHA256SUMS`

이 경로와 파일명은 backup bundle의 식별·무결성 확인용이다. 어떤 파일도 현재 restore
명령의 입력 계약을 뜻하지 않는다.

외부 서비스의 상태·자격증명·별도 DB는 이 bundle에 포함하지 않는다. 그 보존 범위와
감사 절차는 해당 서비스의 운영 계약을 따른다.

Artifact에서 허용되는 작업은 다음처럼 읽기 전용이다.

1. `SHA256SUMS`와 manifest를 대조해 손상·누락 여부를 확인한다.
2. evidence JSONL의 행 수와 SHA-256 root를 manifest의 값과 비교한다.
3. 운영 사건의 범위, 당시의 command receipt, manual feature evidence를 감사한다.
4. 보존 기간·접근 권한·외부 사본 여부를 Docker Manager의 운영 정책으로 점검한다.

DB dump에는 민감한 운영 데이터가 들어갈 수 있다. artifact와 manifest는 최소 권한으로
보관하고, 실제 운영 host·계정·주소·비밀은 추적 문서에 기록하지 않는다.

## 명시적으로 지원하지 않는 동작

다음은 모두 현재 정책상 금지되어 있으며, 실행해도 지원되는 recovery가 되지 않는다.

- `scripts/docker-restore.sh`, `scripts/docker-restore-swap.sh`,
  `scripts/docker-restore-verify.sh`
- live E2E backup runner의 restore/swap entrypoint
- 이전 `/v1/admin/restore/{backup_id}` 및 hot-swap URI
- 관리자 화면의 Restore/Swap action
- `write-restore-swap-env.py`를 통한 env 생성
- 수동 `pg_restore`, `createdb`, DB rename, volume 교체
- archive Alembic replay, 과거 revision downgrade, `public.alembic_version` 직접 편집

위 shell entrypoint는 어떠한 `SKIP_*`, recovery, apply 환경변수보다 먼저 exit code `2`로
끝난다. retire된 HTTP URI는 `410 RESTORE_UNSUPPORTED`를 반환한다. 이 fail-closed
동작을 우회하기 위해 DB나 Docker volume을 직접 변경해서는 안 된다.

## 공용 엔진 v1 DB 백업 이력 — Manager 백업, Map은 읽기만 (2026-12-17)

common의 DB 백업 엔진(`kortravelcommon.db_backup`·`db_restore_swap`, common
`docs/architecture/backup-restore.md`)은 **DB 하나 = 백업 하나**로
`<root>/<role>/<backup_id>/{db.dump, manifest.json, SHA256SUMS}`(manifest v1)를 만든다.
공용 instance에서 백업·검증·보존 정리·복원 교체를 실행하는 것은 **Manager뿐**이다(설계 §2
실행 주체 표). Map은 DB가 둘이라 역할도 둘이다.

| 역할 | DB |
|---|---|
| `map_app` | application DB(`kor_travel_map`) |
| `map_dagster` | Dagster metadata DB(`kor_travel_map_dagster`) |

RustFS tar·증거 JSONL은 같은 artifact 디렉터리의 **부가 파일**로 둘 수 있고 `SHA256SUMS`가
덮는다. 그 형식과 복원은 엔진 비목표다.

Map이 채택한 것:

- `GET /v1/admin/backups/history` — 두 역할의 v1 artifact 이력(엔진 `list_backups`,
  manifest만 읽음). 깨진 artifact는 목록을 실패시키지 않고 `unreadable`로 보인다.
- `GET /v1/admin/backups/history/{role}/{backup_id}[?verify=true]` — manifest·파일 목록,
  요청 시 엔진 `quick` 검증(manifest·`SHA256SUMS` 전체·덤프 sha256). 신뢰 검사
  (`TrustPolicy`)는 복원 실행자의 blocking 검사라 앱에서는 하지 않고 `trusted: null`이다.
- admin `/admin/backups`의 "DB 백업 이력 (Manager)" — 공용 `BackupHistoryTable`
  (`@kor-travel/ui/backup-restore`)과 상세·quick 검증.
- 설정: `KOR_TRAVEL_MAP_API_DB_BACKUP_ROOT`(Manager 백업 root를 **읽기 전용** mount, 미설정이면
  `configured=false`·빈 이력), `KOR_TRAVEL_MAP_API_DB_BACKUP_EXPECTED_INTERVAL_HOURS`(신선도
  경고, Manager cron 주기와 맞춘다).

Map이 채택하지 않은 것과 이유:

- **복원 교체·되돌림·latch 해소·이전 DB 삭제·drill** — 공용 instance의 파괴적 동작은 Manager만
  실행한다. Map API 역할은 superuser가 아니고(엔진 `INSUFFICIENT_PRIVILEGE`) 앱 이미지에는
  `psql`·`pg_restore`가 없다. retire된 `/v1/admin/restore/*`는 그대로 `410 RESTORE_UNSUPPORTED`다.
- **읽기 전용 복원 계획(`plan_restore_swap`)** — 엔진 계획은 `PgTools`로 대상 instance에
  `psql`을 실행하고 `pg_restore --list`로 TOC를 재계산하며, 실행 역할의 superuser 여부·역할
  목록·WAL·공간을 읽는다. Map API에서 계산하면 항상 `INSUFFICIENT_PRIVILEGE`가 섞인 다른 계획이
  되므로 운영자가 본 계획과 Manager가 실행할 계획이 갈린다. Manager가 계획을 읽는 경로를 내기
  전까지 Map은 계획 화면을 두지 않는다.
- **백업 생성·보존 정리** — Manager cron 몫이다. Map 앱 컨테이너는 백업 root에 쓰지 않는다.
- **`scripts/docker-backup.sh` 교체** — standalone 스택의 cold backup은 앱 DB·Dagster DB·RustFS
  tar·증거 JSONL을 writer 정지·domain-command fence·marker와 함께 **한 artifact**로 묶는다.
  엔진은 DB 하나 단위이고 writer 정지(`drain`)·부가 파일·command 원장 marker를 갖지 않으므로
  이 스크립트를 대체하지 못한다. 그대로 둔다(위 §Artifact 의미).
- **복원 뒤 `evidence_restore` epoch 증가** — Manager `smoke` hook 명령으로 둔다(설계 §9).
  Map 쪽 명령은 아래 §복원본을 받았을 때의 `repair_restored_database`다.

## application `300` 전환과의 구분

기존 production application DB의 `0236_tvn41s_compaction_drained → 300` in-place handoff는
지원하지 않는다. Docker Manager가 고정 candidate를 먼저 봉인한 뒤 application DB를 파기·
재생성하고, final role bootstrap → restricted fresh root `300` → DB-atomic receipt →
finalize·permit 순서로 완성하는 fresh-only rebuild가 유일한 전환 경로다.

backup artifact는 이 rebuild의 선행 gate, rollback 근거 또는 복원점이 아니다. 일반
`alembic stamp`, 직접 version-table SQL, dump restore, 기존 DB/volume 재채택은 모두 지원
경로가 아니며, 실패는 새 forward-fix candidate로만 해소한다.

## 300 이전 기록은 지운 것이 아니라 옮겼다

커밋 `b2543d68`이 이 문서에서 지운 926줄 중 실측으로만 알 수 있었던 부분을
[`docs/archive/backup-restore-pre-300.md`](archive/backup-restore-pre-300.md)에 남겼다 —
§2.1(per-database dump가 담지 않는 것), §8.1(prod 복구, 특히 ④ "role·ACL을 다시 맞춘다"),
§9(n150 수동 기준선), §10(복원 리허설 드릴과 함정 목록).

**그 명령들을 그대로 실행하지 말 것.** restore/swap은 위 §명시적으로 지원하지 않는 동작
그대로 닫혀 있다. 남긴 이유는 절차가 아니라 **거기 적힌 실패 양상** 때문이다 —
2026-09-08 M05-2 작업이 같은 결함 둘을 다시 만났고(소유권을 벗기는 `pg_restore` 옵션,
dump 시점 fencing token을 달고 살아 돌아오는 lease), 그 기록이 이미 있었다는 사실을
뒤늦게 알았다.

## 향후 recovery를 설계하려면

`300`용 recovery가 필요해지면 별도 설계와 별도 PR에서 처음부터 정의한다. 최소한 다음을
함께 제공해야 한다.

- 현재 schema/seed/role 계약에 맞는 recovery artifact format과 독립 verifier
- fresh target과 source artifact의 명시적 identity·checksum·권한 검증
- 불변 데이터와 mutable runtime projection의 복구 의미
- Docker/DB/volume mutation 전후의 writer fence와 auditable receipt
- 격리된 disposable target에서의 restore acceptance 및 live UI의 안전한 노출 방식

그 설계와 검증이 merge되기 전에는 이 문서의 backup artifact를 recovery에 사용하지
않는다.

## M05 evidence — 지금 있는 것 (2026-09-08)

restore는 **여전히 비활성이다.** 위 §명시적으로 지원하지 않는 동작은 그대로다. 아래는
그 정책을 바꾸는 것이 아니라, §향후 recovery를 설계하려면의 항목 일부가 이미 코드로
있고 실측됐다는 기록이다.

| 위 절의 요구 | 지금 있는 것 |
|---|---|
| recovery artifact format과 독립 verifier | `kortravelmap.infra.evidence_export`(canonical JSONL + manifest fragment) / `evidence_verify.verify_bundle()`(번들만 보고 DB에 쓰지 않는다) |
| identity·checksum 검증 | manifest의 relation별 행 수·SHA-256 대조. exporter와 `scripts/docker-backup.sh`의 SELECT를 테스트가 문자 그대로 대조한다 |
| 불변 데이터와 mutable projection의 복구 의미 | `evidence_restore` — 아래 참조 |
| writer fence | `evidence_restore.invalidate_leases()` |
| 격리된 disposable target에서의 acceptance | Docker Manager의 standalone backup 리허설(카탈로그 지문 대조) |

### 복원본을 받았을 때 (`evidence_restore`)

`pg_dump`는 스키마 전체를 담으므로 복원본에는
`ops.feature_reference_reconciliation_leases`가 dump 시점의 `worker_id`·`lease_epoch`·
`lease_expires_at`을 달고 그대로 살아 돌아온다. 복원본은 원본의 **사본**이라 같은
`(worker_id, lease_epoch)` 쌍이 양쪽에서 동시에 유효하다 — 원본을 향해 돌던 worker가
복원본의 cursor도 밀 수 있다.

`repair_restored_database(connection, apply=...)`가 세 단계를 순서대로 한다.

1. **preflight** — 필수 relation 존재, 그 relation에 달린 트리거가 **켜져 있는지**
   (`--disable-triggers` 복원은 append-only 보호를 꺼 둔 채로 남긴다), 그리고 행 수준
   그래프 정합.
2. **cursor 재구축** — 불변 ACK/event의 연속 prefix에서 `acked_through_sequence`를
   다시 만든다. 정합한 스냅숏에는 drift가 0이어야 하므로 어느 방향이든 drift는 실패로
   보고한다(보고하면서 수리한다).
3. **lease 무효화** — holder와 만료를 지우고 `lease_epoch`을 **올린다.** epoch을 올리지
   않으면 복원 전 worker의 fencing token이 복원본에서도 유효하다.

`apply=False`면 아무것도 쓰지 않는다. **preflight가 실패하면 수리하지 않는다** —
검증되지 않은 상태를 고치는 것은 손상을 되돌릴 수 없게 확정하는 일이다.

이 도구는 복원 자체(`pg_restore` 실행)를 하지 않는다. 이미 복원된 연결을 받아 M05
delivery 상태만 본다. evidence root 밖 relation과 RustFS 실물은 다루지 않는다.

복원·재생성 뒤에는 `ANALYZE`를 한 번 실행한다. 통계가 없으면 느린 조회 계획이 골라질 수 있다. DB 주인이나 superuser로 실행하고
`permission denied to analyze` 경고가 없는지 본다. 권한이 없으면 표를 건너뛰고도 종료 코드는 0이다.

복원·재생성 뒤에는 활성 공개 키도 센다(2026-12-04 추가) —
`SELECT count(*) FROM ops.public_api_keys WHERE state = 'active'`. 새로 만든 DB에는 키가 없고,
복원본에는 dump 시점의 키가 돌아온다 — dump 뒤에 폐기한 키도 다시 active다(그것은 폐기한다). 0이면 외부 소비자가
있을 때만 admin proxy로 다시 발급해 Manager root `.env`에 넣는다 — 소비자가 없으면 0이 의도된
상태다([integration-map](integration-map.md) §3).


## MOIS 분류 근거 보존 (#1438)

이 변경 뒤 새로 수집하는 MOIS 원본 중 업태로 분류를 세분화하는 슬러그(일반음식점·
휴게음식점·관광숙박업·대규모점포)에는 `subtype_name`, `business_type_name`,
`culture_sports_business_type_name`도 저장한다. 그 밖의 슬러그는 업태가 분류를 바꾸지
못하므로 저장하지 않는다 — 넣으면 배포 뒤 재개형 적재가 그 슬러그 전체를 바뀐 것으로
보고 역지오코딩부터 다시 한다(#1444 리뷰). 재수집과 hash 사전 계산은 같은
분류 함수를 사용한다. 이전에 저장한 원본에는 세 필드가 없을 수 있으므로 원천 재수집이
필요하며, 완전한 typed record 복원이나 과거 원본의 무손실 replay를 의미하지 않는다.
건물·의료·위생·시설 세부 필드 손실 회귀는 계속 유지한다.
