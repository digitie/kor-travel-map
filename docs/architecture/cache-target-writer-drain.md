# cache-target Map writer-drain control plane

## 1. 목적과 경계

T-VN-41D는 cache-target diagnostic과 최초 cutover의 writer fence 앞에서 Map Dagster
producer를 안전하게 비우는 **Map 소유** control plane이다. Docker Manager는 전역
lock, frozen Compose, 전체 writer stop, audit-only backup artifact와 journal을 소유한다. 반면
schedule/sensor의 원래 상태, Dagster run의 terminal-cancel 판단과 그 복구 증적은 Map만
소유한다.

이는 공개 REST, admin UI, 기존 `/v1/ops` cancel/schedule endpoint의 확장이 아니다.
Manager가 frozen resolved Compose에서 candidate Map API image를 one-shot runner로만
실행하는 private typed command다. 따라서 별도 장기 token을 만들지 않고, cache-target
4-role token registry와 ops/admin/service token을 재사용하지 않는다. runner의 stdin/stdout
경계에는 credential, run ID, GraphQL 원문, schedule/sensor 이름을 내보내지 않는다.

## 2. 상태와 호출 계약

Manager journal의 상태는 다음 순서를 강제한다.

```text
prepared -> writers_fencing -> writers_draining [fsync]
         -> writers_drained [fsync] -> writers_stopping [fsync]
         -> writers_fenced
```

`writers_fencing`은 frozen Compose·현재 compatible pair·Map command image만 읽어
검증한다. 첫 Map mutation 전에는 반드시 `writers_draining`을 fsync한다. Map command는
다음 입력만 받는다.

```json
{
  "contract_version": "ktm-cache-target-writer-drain/v2",
  "operation": "begin|attest|restore",
  "owner_kind": "diagnostic|cutover",
  "owner_id": "canonical-lowercase-uuid",
  "lease_id": "canonical-lowercase-uuid 또는 begin에서는 없음",
  "prior_receipt_sha256": "attest/restore의 64자 lowercase sha256"
}
```

출력은 하나의 secret-free receipt JSON이다. Map 내부 DB에는 exact instigation/run
identity를 저장할 수 있지만, Manager journal과 CLI JSON에는 `lease_id`, receipt SHA-256,
상태, bounded count만 남긴다. Manager는 receipt의 canonical digest, owner, contract
revision 및 terminal status를 검증한 뒤에만 다음 phase로 진행한다.

`begin`은 다음을 idempotent하게 수행한다.

1. owner가 같은 active lease가 있으면 같은 receipt를 재현하고, 다른 owner의 active
   lease가 있으면 fail-close한다.
2. 모든 Map schedule/sensor의 identity와 이전 running/stopped 상태를 durable하게 기록한다.
3. running instigation을 pause한 뒤, Map-owned run만 bounded grace window에서 기다린다.
   grace 뒤 처음 관측되는 각 run은 run별 CAS reservation 뒤 한 번의 typed terminal-cancel로
   수렴시킨다. pause와 이미 enqueue된 late run은 원자적이지 않으므로 terminal poll마다 새로
   보인 run도 같은 CAS 경로로 넣되, dispatch 결과가 불명확한 run은 재전송하지 않고 `attest`로
   실제 terminal 상태를 판정한다.
4. active lease, paused instigation, Map Dagster nonterminal run 0을 같은 receipt로
   attest한 경우에만 `drained`를 반환한다.

`attest`는 lease·snapshot digest·paused instigation·nonterminal run 0을 다시 확인하며,
어느 하나라도 달라지면 stop을 시작하지 않는다. `restore`는 lease에 기록된 **기존 running
상태만** 정확히 되돌린 후 재attest한다(정확한 의미는 아래 §2.1). 이미 restore된 lease의 같은 요청은 같은 terminal
receipt를 재현한다. 다른 owner, snapshot/receipt digest 불일치, unknown phase 또는 restore
실패는 새 mutation·journal archive를 막는다.

### 2.1 restore가 되돌리는 것(contract v2, T-WRITER-DRAIN-RESTORE)

v1 restore는 pause 때 RUNNING이던 instigator를 `startSchedule`/`startSensor`로 켰다. 저장 상태 없이 코드
기본값(`DECLARED_IN_CODE`)으로 돌던 instigator는 pause가 저장 STOPPED 행을 만들고 restore가 그것을 저장
RUNNING으로 바꿨다 — 뒤에 코드 기본값을 STOPPED로 바꿔도 계속 돈다. v2는 lease 시작 때 instigator마다
Dagster `defaultStatus`(`default_running`)와 `canReset`(명시 저장 상태 유무, `had_stored_status`)을 snapshot
digest에 넣는다. restore는:

| lease 시작 때 | restore 시점 관측 | restore 동작 | 결과(`restore_result`) |
| --- | --- | --- | --- |
| 멈춰 있었다 | 멈춰 있다 | 건드리지 않는다 | `not_requested` |
| 돌았다 | 돌고 있다 | 건드리지 않는다 | `already_running` |
| 코드 기본값으로 돌았다(`canReset` 거짓) | 멈춰 있다 | `resetSchedule`/`resetSensor` — `DECLARED_IN_CODE`로 | `reset` |
| 명시 저장 RUNNING | 멈춰 있다 | `startSchedule`/`startSensor` | `restored` |

저장 상태의 출처는 **어느 mutation을 쓸지만** 정한다. 검증(원래 멈춘 것이 그대로인지, 재attest)은 실행 여부만
본다 — drain 동안 누가 `reset`(freeze 도구)해도 restore가 막히지 않는다.

sensor cursor는 **되돌리지 않는다.** stop 뒤에도 진행 중이던 tick이 cursor를 쓰고(Dagster
`SensorLaunchContext`), 운영자가 일부러 옮겼을 수 있다 — 되감으면 처리한 구간을 다시 돈다. pause 직후 값은
`paused_cursor`(stop 응답에서 읽음)로 DB에 관측 기록만 남는다. 어긋남은 그 행과 Dagster 화면으로 본다.

코드 기본 상태가 drain 동안 바뀌었으면(배포) restore는 아무것도 바꾸기 전에 `DAGSTER_DEFAULT_STATUS_CHANGED`로
멈춘다. 운영자 절차: 바뀐 instigator(`default_running` ≠ 현재 `defaultStatus`)를 Dagster 화면에서 의도대로
켜거나 끄고, lease는 Map DB에서 그 판단과 함께 수동으로 닫는다(`restored`) — 같은 restore를 반복해도 풀리지 않는다.
이 검사는 어떤 mutation보다 먼저 돈다 — RUNNING→STOPPED로 바뀐 코드 기본값에 `reset*`을 보내 STOPPED가 돌아와
lease가 `restoring`에 갇히는 일이 없다.

drain lease가 active(`draining`·`drained`·`restoring`)인 동안 freeze 도구(`scripts/n150/dagster-freeze.py`나 rotation
스크립트)로 stop·start·reset을 하지 않는다 — restore는 실행 여부만 맞추므로 결과는 맞지만 저장 상태의 출처가
lease 기록과 어긋난다.

470 이전에 만든 lease 행(`default_running`·`had_stored_status` NULL)은 v1 digest 그대로 맞고 restore도 v1처럼
`start*`만 한다. 실측 시험은 `tests/integration/test_writer_drain_restore_dagster.py`(실제 Dagster instance·
`dagster-graphql` 스키마·Map DB).

## 3. durable schema

Map application DB의 `ops` schema가 lease 정본이다. 데이터는 small, update-heavy control
state이므로 event-log JSON을 한 행에 누적하지 않고 lease·instigation·run을 정규화한다.

| relation | 핵심 열 | 불변식/색인 |
| --- | --- | --- |
| `ops.cache_target_writer_drain_leases` | opaque UUID PK, `owner_kind`, `owner_id`, `state`, `snapshot_sha256`, `receipt_sha256`, `created_at`, `updated_at`, `restored_at`, secret-free failure code | `(owner_kind, owner_id)` unique; `draining|drained|restoring`는 partial unique index로 전역 하나만 허용 |
| `ops.cache_target_writer_drain_instigations` | `(lease_id, kind, selector_id)` PK, durable state/origin identity, `was_running`, `default_running`·`had_stored_status`(470, 원래 상태의 출처), `paused_cursor`(470, sensor 관측 기록), pause/restore 결과 | lease FK와 `(lease_id, kind, selector_id)` B-tree; raw GraphQL payload 없음 |
| `ops.cache_target_writer_drain_runs` | `(lease_id, dagster_run_id)` PK, initial status, cancel reservation/result, terminal status | lease FK; terminal cancel의 한 번 실행과 crash resume을 CAS로 보장 |

모든 timestamp는 `TIMESTAMPTZ`, 상태는 진화 가능한 `TEXT CHECK`, snapshot/receipt digest는
lowercase SHA-256 `TEXT CHECK`로 둔다. active lease lookup과 owner replay는 B-tree index를
사용한다. lease가 terminal이면 history는 보존하되, migration/DB restore 경로는 active lease가
남은 상태에서 downgrade나 새 drain을 허용하지 않는다.

## 4. crash recovery와 cutover 경계

`writers_draining`은 attempt budget을 소비하는 durable mutation boundary다. begin 성공 뒤
Manager receipt fsync 전 crash, grace timeout, cancel 응답 유실, `writers_drained` fsync 실패,
다른 diagnostic ID 시작은 모두 같은 owner lease의 `attest → restore`를 먼저 수행한다.

writer stop 뒤 crash한 diagnostic/cutover recovery는 Map Dagster webserver만 먼저
recreate하고(daemon은 계속 정지), private runner로 `restore`한다. 그 receipt와 prior
compatible pair attestation이 맞은 뒤에만 daemon을 포함한 writer를 재기동한다. 이 순서가
없으면 schedule을 먼저 열어 새 run을 만들 수 있으므로 archive/resume하지 않는다.

cutover에서 backup artifact를 남기기 전후 어느 drain 실패도 DB restore나 old runtime coupled
rollback으로 처리하지 않는다. Map lease의 `restore`는 **writer schedule/sensor 상태를 원래대로
되돌리는 control-plane operation**일 뿐 DB 복원이 아니다. pair re-attestation 뒤 writer를
재개하거나, schema/contract failure이면 writer fence를 유지해 `300` 위의 forward fix를 새
candidate로 검증한다. 개발 중간 데이터는 recovery 대상이 아니며 file source 또는 ETL 재실행으로
재생성한다. backup artifact는 read-only 감사 검증만 한다.

## 5. 격리 검증

실제 production host-mode Compose는 프로젝트명을 바꿔도 고정 port·host mount를 공유하므로
격리 rehearsal로 사용하지 않는다. 이 task는 다음 순서를 고정한다.

1. Map lease repository/GraphQL client는 fake Dagster와 isolated Postgres에서 pause, late
   run, timeout/cancel, receipt-loss, crash resume, exact restore를 검증한다.
2. Manager model/orchestration은 frozen runner receipt를 fake로 주입해 phase, attempt budget,
   pre-backup recovery, journal tamper와 no-generic-compose-bypass를 검증한다.
3. 별도 ephemeral Compose project의 fake Map private command로 실제 frozen runner의
   `begin → attest → restore` stdin/argv/receipt 경계를 rehearsal한다. fixture는 전용 network와
   temporary bind mount만 쓰며 canonical production `.env`, host network, production
   database/bucket을 참조하지 않는다. webserver-only restore와 pair 재기동 순서는 Manager
   orchestration phase 회귀에서 따로 검증한다.

production/n150 검증은 위 세 단계와 별도 명시 승인을 모두 통과한 뒤의 다음 단계다.

## 6. schema regression 경계

writer-drain migration은 `0079_cache_target_writer_drain`가 단일 Alembic head가 된 시점부터
H35 helper의 synthetic regression target에도 포함됐었다. `PRE_SCHEMA`(`0063_pipeline_root_id`),
`TARGET_SCHEMA`(`0079_cache_target_writer_drain`), `FORWARD_BOUNDARY`(`schema_0079`)는
`_h35_schema_version.py`가 한 번만 정의했으나 그 helper 세트는 T-VN-C01(2026-08-18)에서
퇴역했다 — 위 값은 이제 **역사 기록**이고 살아 있는 코드가 참조하지 않는다.
당시 preflight·migrate·CSV5·GC·verify
receipt가 같은 `schema_0079` 경계를 요구한다. H35의 과거 prod cutover 자체는 폐기됐으므로
이는 CI의 isolated `0063→0079` schema-chain 검증일 뿐 production/n150 실행 권한을 뜻하지
않는다.

특히 CSV5가 받는 accepted `migrate` receipt는 `schema_after=0079`만으로 충분하지 않으며,
`schema_before=0063`도 정확히 일치해야 한다. 따라서 0078에서 0079로만 움직인 중간 receipt는
정식 chain으로 승격될 수 없고 fail-close한다.

H35 catalog fingerprint는 `ops.cache_target_writer_drain_leases`,
`ops.cache_target_writer_drain_instigations`, `ops.cache_target_writer_drain_runs`의 relation,
column, PK/UK/FK/CHECK와 active-lease partial unique index까지 고정한다. 따라서 migration이
존재만 하고 fence의 durable 불변식이 사라진 경우도 verify가 fail-close한다.
