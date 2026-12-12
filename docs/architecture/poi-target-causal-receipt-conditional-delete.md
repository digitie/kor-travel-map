# POI target mutation causal receipt와 ETag 조건부 삭제

> 이 문서는 종전 **ADR-065**이다. ADR 기준(시스템 전반에 걸치고 되돌리기 어려운 아키텍처 결정)에 들지 않는 기능·원천 단위의 설계 결정이라 2026-12-01에 ADR 목록에서 이 문서로 옮겼다.
> 본문은 원문 그대로이며 `결정 N`·`§N` 번호와 절 제목도 그대로다 — 코드·문서의 `ADR-065 …` 인용은 이 문서를 가리킨다. 본문의 "이 ADR"은 이 문서를 뜻하고, 상태 표기는 옮길 당시의 기록이다.
> 옮겼다고 결정의 효력이 바뀌지는 않는다. 이 문서는 옮긴 날 기준 기록이며 더 고치지 않는다 — 규칙·스펙의 현행 정본은 [poi-cache-update-targets.md](../poi-cache-update-targets.md)이고 변경도 거기에 쓴다.

- 상태: accepted
- 날짜: 2026-07-18
- 결정자: human, Codex
- 관련: ADR-074 — resource revision과 generation/outbox 쓰기 안전성

## 컨텍스트

`dataset_projection`은 여러 원본 table mutation이 공유하는 global revision topic이다. C7 live E2E가
POI target write 시각 이후 증가한 임의 revision을 원인 증거로 인정하면, socket 재연결 snapshot이나
동시 운영자 write만으로 테스트가 통과할 수 있다. 또한 자연키로 GET해 UUID와 body를 확인한 뒤 같은
자연키로 DELETE하면 두 요청 사이 다른 actor가 PUT으로 같은 UUID를 갱신하거나
delete/recreate한 새 target을 지울 수 있다. UUID만으로는 같은 row의 갱신을 구분하지 못한다.

## 결정

POI target PUT/DELETE는 source transaction 안에서 statement trigger 실행 뒤
`ops.ops_live_topic_revisions`의 `dataset_projection` revision을 읽어
`meta.dataset_projection_revision`으로 반환한다. Alembic 0058은 target에
`lock_version BIGINT NOT NULL DEFAULT 1 CHECK (lock_version >= 1)`을 추가하고 모든 UPDATE의
BEFORE trigger가 `OLD.lock_version + 1`을 강제한다. server canonical strong ETag는
`"{lowercase-canonical-uuid}:{positive-version}"`이며 단건·목록 body의 `entity_tag`와
GET/PUT/DELETE 응답 header가 octet-exact하게 같다.

DELETE는 `If-Match`를 필수화한다. active natural key를 `FOR UPDATE`로 잠근 뒤 UUID와 version을
비교하고, 일치할 때만 natural key+UUID+version predicate UPDATE를 실행한다. 첫 조회가 없으면
READ COMMITTED의 새 statement에서 한 번 더 잠금 조회해 concurrent recreate는 `412`, 실제 부재는
`404`로 구분한다. header 누락은 `428`, weak/wildcard/쉼표 결합 multiple/물리적 duplicate
line/noncanonical UUID 대소문자·0 또는 비정규 version·malformed 값은 `422`, UUID/version
mismatch는 `412`다.

executor link snapshot 교체는 대상 UUID를 정렬하고 모든 active parent를 먼저 `FOR KEY SHARE`로
잠근 뒤에만 link 비활성화/upsert를 실행한다. link도 `target_id, feature_id` 순서로 처리한다. parent
DELETE의 `FOR UPDATE`와 직렬화되며, delete가 먼저 끝난 inactive parent는 전체 link 갱신에서 빠진다.
두 경로의 잠금 순서는 항상 parent → link다.

## 근거

- topic poll은 여러 commit을 한 update frame으로 합칠 수 있다. 따라서 mutation 전에 이미 열린 같은
  socket의 `dataset_projection` **update** frame에서 `data.live_revision >= receipt`를 확인해야 한다.
  reconnect socket의 snapshot과 top-level fingerprint `revision`은 causal 증거가 아니다.
- `If-Match`는 HTTP 표준 조건부 mutation이며 별도 custom ownership header보다 의미가 명확하다.
- UUID는 row identity일 뿐 entity version이 아니다. server-owned BIGINT와 trigger가 모든 writer를
  포괄하므로 client가 version을 건너뛰거나 같은 UUID의 최신 PUT을 stale DELETE로 지울 수 없다.

## 결과(긍정)

- coalesced concurrent revision은 허용하면서 reconnect snapshot과 fingerprint가 C7 causal assertion을
  대신 통과하지 못한다.
- 확인 뒤 target이 PUT 또는 재생성돼도 stale ETag는 최신 target을 삭제하지 않는다.
- link reactivation과 soft-delete가 직렬화되어 삭제 완료 후 active link가 남지 않는다.
- admin UI와 자동화가 같은 ETag/If-Match 계약으로 안전하게 soft-delete한다.
- admin UI는 선택 객체를 복제해 보관하지 않고 target UUID로 최신 list row를 파생한다. `412`는
  list/nearby/dataset/pipeline projection을 모두 refetch하고 그동안 삭제 조작을 막으므로 다음 DELETE가
  새 opaque tag를 쓴다.

## 결과(부정)

- 모든 DELETE caller는 목록/단건 body의 `entity_tag`를 합성하지 않고 그대로 전달해야 한다.
- proxy와 생성 OpenAPI/type이 `If-Match`, ETag, mutation revision을 보존해야 한다.
- UPDATE마다 BIGINT version과 dataset projection revision이 증가해 쓰기 비용이 소폭 늘어난다.

## 후속

- C7 live E2E는 create PUT 전에 연 socket을 navigation 없이 유지한다. create PUT, update PUT,
  DELETE 각각 mutation 직전 frame cursor 이후의 `dataset_projection` update만 허용하고
  `data.live_revision >= mutation receipt`를 단언한다. snapshot과 top-level fingerprint revision은
  비교하지 않는다. DELETE는 update PUT 응답의 최신 `entity_tag`를 그대로 보내며 fresh GET으로
  대체하지 않는다.

## 개정 (2026-11-24, alembic 458)

topic 증가가 statement 시점에서 commit 직전으로 옮겨졌다(`docs/architecture/data-model.md` §9.13). 원본 statement
trigger는 표식만 남기므로, PUT/DELETE는 receipt를 읽기 전에 `SET CONSTRAINTS ops.trg_ops_live_topic_pending_apply
IMMEDIATE`로 자기 표식을 먼저 적용하고 읽은 뒤 `DEFERRED`로 되돌린다(`get_dataset_projection_revision`). 적용한
topic 행을 그 transaction이 commit까지 쥐므로 "`live_revision >= receipt`이면 그 mutation이 commit돼 보인다"는
결정은 그대로다. 값은 statement당이 아니라 topic을 바꾼 commit당 1씩 오른다 — receipt 비교는 크기 비교라 영향이 없다.

## 개정 (2026-12-12, alembic 475 — 운영 원장 seq receipt)

458 topic revision이 공용 운영 콘솔의 이벤트 원장(`ops.ops_event`, `docs/architecture/data-model.md` §9.12)으로
대체되면서 receipt도 원장 `seq`로 옮겼다. 위 2026-11-24 개정의 `SET CONSTRAINTS … IMMEDIATE`는 원장에서 쓸 수 없다
— 원장 반영은 두 번 미루는 deferred trigger라 transaction의 **마지막 잠금**이어야 하고(교착 방지, common 설계
§5.7), 그 trigger를 즉시화하면 원장 잠금을 transaction 중간에 잡는다.

- **생산**: PUT/DELETE 처리기가 mutation과 **같은 transaction**에서
  `ops.emit_event('x.map.poi_cache_target', key=<target_id>, kind='upserted'|'deleted',
  data={target_id, lock_version, deleted}, dedupe_key='poi-target:<target_id>:<lock_version>')`를 부른다
  (`poi_cache_target_repo.emit_poi_cache_target_live_event`). 모든 UPDATE가 `lock_version`을 올리므로 dedupe_key는
  쓰기 하나를 가리킨다.
- **receipt**: commit **뒤** 같은 세션에서 그 dedupe_key의 `seq`와 원장 `ledger_id`를 읽어
  `meta.live_seq`(10진 문자열)·`meta.ledger_id`로 돌려준다(`read_poi_cache_target_live_receipt`). 원장 반영은
  commit과 원자적이라 commit이 끝나면 그 행은 반드시 있다(삭제 하한 1시간). 그래도 commit 뒤 조회 자체가 실패하면
  (연결 끊김) 한 번 다시 읽고, 그래도 안 되면 500 대신 **200 + `live_seq = null`**을 돌려준다 — 쓰기는 이미 commit됐고,
  재시도한 DELETE가 412가 되는 함정을 피한다. 클라이언트는 null이면 인과 대기 없이 스냅샷을 다시 읽는다.
  `meta.dataset_projection_revision`은 지웠다(PinVi는 쓰지 않는다).
- **인과**: 원장 seq 순서 = commit 순서이므로 `seq ≥ live_seq`를 받은 수신자는 그 mutation을 이미 본다. 종전보다
  강하다 — "그 topic의 어떤 증가 ≥ receipt"가 아니라 **그 쓰기 자체의 이벤트**(같은 seq·key)를 받는다.
- **C7 live e2e**(`e2e/live/poi-cache-targets-write.live.spec.ts`): mutation 전에 연 socket으로
  `x.map.poi_cache_target`을 capabilities `live_cursor`부터 구독하고, 각 PUT/DELETE의 `live_seq`와 **같은 seq**의
  event를 그 socket에서 받는지 단언한다.
- 잠금 비용: receipt 작성자도 다른 이벤트 writer처럼 commit 직전 원장 잠금만 짧게 잡는다(보유 p99 6.0 ms, 개발
  장비 실측 — `docs/reports/ops-ledger-lock-measurement-2026-12-12.md`). 458 때처럼 topic 행을 API transaction 끝까지
  쥐지 않는다.

