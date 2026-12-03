# ADR-074: Domain-owned replay, revision, outbox 쓰기 안전성

- 상태: accepted
- 날짜: 2026-07-18
- 결정자: 사용자 + Codex
- 관계: ADR-081
- 설계 문서: [쓰기 안전성(replay·revision·outbox) — 설계 문서](../architecture/write-safety.md) — 세부 스펙·구현 기록의
  정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다.

## 맥락

일부 pipeline·schedule command에는 append-only replay ledger와 CAS가 있었지만 다른 쓰기에는 같은 의미가 없었다. 전송
재시도, 낡은 admin 수정, cache target의 세대 역전이 저마다 다른 오류를 만들었다. 그렇다고 하나의 범용 ledger로 합치면
lifecycle이 더 불명확해진다.

## 결정

- **재시도 안전성은 command domain이 각자 소유한다.** 재시도가 필요한 domain마다 호출 주체의 이름공간·operation·멱등
  키와 정규화한 요청 본문의 지문, 최초 결과를 저장하는 append-only ledger를 둔다. 같은 키에 같은 본문이 오면 최초
  결과를 그대로 돌려주고, 다른 본문이 오면 충돌로 거부한다. 같은 범위의 실행을 하나로 막는 업무 single-flight와 HTTP
  재시도의 replay는 서로 다른 책임으로 둔다.
- **관리자 쪽 command는 공용 command 저장소 하나에 기록하고, 네트워크 재시도가 가능한 command는 빠짐없이 분류한다.**
  공용 저장소는 호출 주체·operation·멱등 키·정규화한 요청 지문을 바뀌지 않는 claim으로, 최초 terminal 결과를
  append-only로 남긴다. DB 안에서 끝나는 command는 업무 변경과 claim·결과를 한 transaction에 둔다.
- **mutable resource는 단조 revision과 조건부 쓰기로 지킨다.** 쓰기는 편집을 시작할 때 본 revision을 조건으로 보내야
  하고, 조건이 없거나 낡았으면 거부한다. 소비자는 편집을 시작한 snapshot을 바뀌지 않는 편집 기준으로 보존한다 — 쓰기
  직전에 최신 revision을 다시 읽어 기준을 자동으로 바꾸지 않는다.
- **DB commit 뒤의 외부 전파는 transactional outbox와 멱등 relay가 맡는다.** 중요한 쓰기 경로는 원격 소비자의 성공을
  기다리지 않는다. cache target의 세대 순서와 전파 protocol은 ADR-081이 구체화한다.

## 검토한 대안과 트레이드오프

- **모든 재시도 안전장치를 하나의 범용 ledger로 합치기** — lifecycle이 더 불명확해진다. resource의 lifecycle에 맞는
  안전장치(revision·outbox·세대)는 domain이 소유해야 replay 결과와 동시성의 뜻이 분명하다. 기각 — 관리자 command의 멱등
  claim·결과를 모으는 공용 저장소는 이것과 별개로 둔다.
- **낡은 쓰기가 거부된 뒤 자동 재시도·자동 rebasing** — 금지했다. admin UI는 작성 중인 초안과 실패한 편집 기준을
  보존하고, 운영자가 최신 snapshot을 명시적으로 다시 불러왔을 때만 편집 기준을 바꾼다.
- **쓰기 경로에서 원격 소비자의 성공을 기다리기** — 하지 않는다. revision은 lost update를, outbox는 dual-write를 따로
  푼다.

## 결과

- 좋아지는 것: 재시도, 경쟁 수정, 순서 역전, 외부 전파 실패를 서로 구분하고 복구할 수 있다.
- 감수하는 것: command별 ledger와 outbox의 운영·purge가 필요하다. DB 밖에 효과를 내는 command는 실행 상태와 증거를
  함께 운영해야 하고, 강제 종료 뒤 효과의 종료를 증명할 수 없으면 자동 복구하지 않고 운영자의 대조를 기다린다.
- 되돌리려면: 전환은 domain별로 독립 도입한다 — relay는 backfill과 대조가 끝난 뒤 켜고, 실패하면 소비를 멈춰 outbox를
  보존한다. revision을 이해하지 못하는 소비자는 그 resource를 전환하기 전에 먼저 배포한다.
