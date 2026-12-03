# ADR-090: Feature 직교 상태의 final cutover와 DB 전이 감사

- 상태: accepted — LOGIN role 분리 부분만 ADR-100이 대체했다
- 날짜: 2026-08-09
- 결정자: 사용자 + Codex
- 관계: ADR-067, ADR-074, ADR-075, ADR-100
- 설계 문서: [Feature 직교 상태의 final cutover와 DB 전이 감사 — 설계 문서](../architecture/feature-state-final-cutover-and-audit.md) —
  세부 스펙·구현 기록의 정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다.

## 맥락

ADR-067이 lifecycle·publication·quality 세 축과 단일 공개 projection을 정했지만, 그때의 상태 열들에는 provider 은퇴,
운영자 비활성, 사용자 삭제, 병합 tombstone이 섞여 있었다. 애플리케이션만 감사 event를 쓰면 raw SQL writer·migration·
fixture가 우회하고, 옛 상태와 새 상태를 함께 유지하는 dual-write는 공개·재활성화·override의 정본을 다시 둘로 나눈다.

서비스 전 단계라 중간 DB와 옛 API binary의 호환·rollback을 보전할 이유가 없었다.

## 결정

- **Feature 상태를 쓰는 길은 DB가 소유한 procedure뿐이다.** runtime은 Feature 생성과 상태 축 변경의 직접 DML 권한을 갖지
  않고, 로그인하지 않는 전용 owner role의 security-definer procedure만 실행한다. runtime 세션은 owner 권한을 상속하지
  않으며, 기동할 때 실제 세션으로 procedure 전용 권한을 확인한다. (LOGIN role을 migrator·API·Dagster로 나누던 부분은
  ADR-100이 하나로 합쳤다 — 이 경계는 그대로다.)
- **상태 전이의 감사 정본은 DB trigger가 쓰는 append-only 기록이다.** 애플리케이션이 아니라 DB가 쓰므로 raw SQL·
  migration·fixture를 포함한 모든 writer가 같은 증거 경계에 묶인다. 한 명령의 여러 축 변경은 이전·이후 tuple 한 행으로
  남고, 기록은 Feature가 purge된 뒤에도 보존된다. runtime은 감사 기록을 직접 쓰거나 고칠 수 없다.
- **final cutover는 forward-only다 — 옛 상태 열을 새 축과 나란히 두지 않는다.** 옛 상태·soft-delete 열은 모든 reader·
  writer·API·UI·계약·소비자를 전환해 검증한 뒤 한 번의 final migration에서 물리 삭제한다. dual-write, shadow 열, legacy
  trigger, 옛 binary로의 rollback을 만들지 않는다. ADR-067의 shadow 보존 rollback 경로를 대체하고, 보존 우선
  규율(ADR-075)은 서비스 전 재구축 범위에서 적용하지 않는다.

## 검토한 대안과 트레이드오프

- **애플리케이션만 감사 event를 쓰기** — raw SQL writer·migration·fixture가 우회한다. DB trigger로 옮겼다.
- **옛 상태와 새 상태의 dual-write·shadow 보존(ADR-067의 rollback 경로)** — 공개·재활성화·override의 정본을 다시 둘로
  나눈다. 서비스 전이라 호환·rollback을 보전할 이유가 없어 버렸다.
- 감수한 것: 준비 단계의 migration은 단독으로 배포할 수 없고, final migration은 API·UI·Dagster·PinVi를 함께 다시 만들어
  검증해야 한다.

## 결과

- 좋아지는 것: 공개 술어·인덱스·service batch·admin 조작이 하나의 상태 tuple 정본을 공유한다. 상태 전이의 애플리케이션
  주체, DB 세션 신원, 사유와 revision이 모든 쓰기 경로에서 남고 purge 뒤에도 보존된다. provider가 다시 나타나 운영자의
  은퇴를 덮는 경쟁을 procedure와 typed lifecycle override가 없앤다.
- 감수하는 것: 권한 경계는 owner로 접속한 세션에는 적용되지 않으므로 서비스는 owner가 아닌 LOGIN role로 접속해야 한다.
  LOGIN role을 하나로 합친 뒤로는 감사 기록의 DB 세션 신원으로 API가 쓴 변경과 Dagster가 쓴 변경을 구분할 수
  없다(ADR-100).
- 되돌리려면: 옛 binary로의 rollback 경로를 만들지 않는다 — 옛 열은 final migration에서 물리 삭제하고 dual-write를 두지
  않는다. 고칠 일은 forward로 한다.
