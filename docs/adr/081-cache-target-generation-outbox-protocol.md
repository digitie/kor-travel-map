# ADR-081: cache target generation과 pull outbox 전파

- 상태: accepted
- 날짜: 2026-07-31
- 결정자: 사용자 + Codex
- 관계: ADR-074
- 설계 문서: [cache target generation·pull outbox 전파 — 설계 문서](../architecture/cache-target-generation-outbox-protocol.md) —
  세부 스펙·구현 기록의 정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다. 기존 설계 문서:
  [cache target generation outbox runbook](../runbooks/cache-target-generation-outbox.md)

## 맥락

cache target은 자연키 identity와 HTTP ETag, target–feature 링크와 refresh 결과를 갖지만 외부 정본의 **순서**를 보존하지
않았다. soft delete 뒤 같은 자연키를 새 row로 만들 수 있어서, target row에 세대 값 하나를 더하는 것으로는 늦게 도착한
삭제·upsert가 복구 뒤 상태를 되살리는 것을 막지 못한다. 이미 있던 두 단조값(queue worker의 CAS 값, HTTP resource의
ETag)은 소유자와 뜻이 달라 외부 순서로 다시 쓸 수 없다.

PinVi는 DB도 배포 단위도 따로다. 두 서비스의 쓰기를 한 transaction으로 묶거나 Map의 critical write가 원격 응답을
기다리게 하면 dual-write와 장애 전파가 생긴다. 반대로 live revision 신호나 best-effort callback으로는 누락·중복·복구
세대 전환을 재구성할 수 없다.

## 결정

- **전파는 Map transaction에 묶인 outbox와 PinVi의 pull·ACK다.** target 적용·삭제, 링크 교체, refresh 상태 전이와 그
  결과 event는 같은 Map DB transaction에서 commit된다. Map은 PinVi에 callback을 push하지 않는다 — PinVi가 service
  stream을 pull하고, 자기 DB에 반영을 commit한 뒤에만 ACK한다(at-least-once이고 중복은 소비자가 걸러 낸다). 한 stream
  안에서는 앞선 event를 건너뛰지 않는다.
- **순서의 정본은 Map이 소유하는 복구 세대(restore epoch)와 PinVi가 만드는 target 세대(source generation)다.** 같은 세대
  안의 결과 event 순서는 Map이 매긴다. 자연키별 head와 tombstone을 target row와 따로 남겨, row가 삭제·재생성돼도 낮은
  세대나 지난 복구 세대의 명령이 상태를 바꾸지 못한다. 전달 순번은 전달과 paging에만 쓴다. 복구 세대는 Map의 restore
  fence만 올린다 — 복구(restore)한 쪽은 복원한 상태로 쓰거나 내보내기 전에 그 명령을 부르고, 소비는 고정 snapshot의
  checksum이 양쪽에서 맞은 뒤에만 다시 켠다.
- **PinVi는 ServiceToken 전용 service 표면으로만 쓰고 읽는다.** admin route와 admin credential을 주지 않는다. token은
  역할별로 겹치지 않는 최소 권한으로 나눈다. 과거의 "PinVi service write 금지"는 이 표면에 한해 대체하고, admin의 ETag
  계약([종전 ADR-065](../architecture/poi-target-causal-receipt-conditional-delete.md))은 그대로 둔다.

## 검토한 대안과 트레이드오프

- **두 서비스의 쓰기를 한 transaction으로 묶거나 Map write가 원격 응답을 기다리기** — dual-write와 장애 전파가 생긴다.
  버렸다.
- **live revision 신호·best-effort callback push** — 누락·중복·복구 세대 전환을 재구성하지 못한다. 버렸다.
- **target row에 세대 값 한 칼럼만 더하기** — 삭제 뒤 같은 자연키를 새로 만들 수 있어 늦은 명령이 옛 상태를 되살린다.
  자연키별 head와 tombstone을 따로 두었다.
- **이미 있는 queue CAS 값·resource ETag를 외부 순서로 재사용** — 소유자와 뜻이 다른 값이다. 버렸다.
- 감수한 것: 순서를 엄격히 지키므로, 처리하지 못하는 event 하나가 풀릴 때까지 같은 stream의 뒤 전파가 멈춘다(의도한
  동작). head·event·outbox·전달·snapshot 상태와, 두 저장소가 함께 돌리는 checksum 기준 vector의 운영이 늘어난다.

## 결과

- 좋아지는 것: target·링크·refresh와 그 event 사이의 dual-write가 사라지고, 복구 뒤 옛 상태가 되살아나지 않는다. 소비자
  장애와 처리 불가 event가 Map의 critical write를 막지 않으며 운영자가 재현·재생할 수 있다. 두 DB를 직접 잇지 않고도
  누락·중복을 증명한다.
- 감수하는 것: Map 쪽 구현만으로는 끝나지 않는다 — PinVi의 짝 consumer, 계약 고정, 격리 환경의 live 증명이 모두 있어야
  소비를 켠다. 소비는 기본으로 꺼져 있고 조건이 하나라도 빠지면 fail-closed다.
- 되돌리려면: 되돌리는 절차는 기록되지 않았다. 다만 서버 간 인증의 뜻이 바뀌는 변경은 계약 세대를 올려 Map과 PinVi가
  함께 다시 고정해야 한다(역할 분리가 그렇게 들어갔다).
