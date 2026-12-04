# tasks-acceptance 아카이브 — `T-CWRITE-02` (완료)

> `T-CWRITE-02`의 해제 조건 원문이다. 절은 닫혔고, live 문서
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

## T-CWRITE-02 — 공유 Feature의 후보·필드 winner·병합 정본

선행: T-CWRITE-01. 전역 fence 아래에서 먼저 정확성을 검증한다.

- [ ] additive migration·runtime ACL·typed procedure로 후보/정책/redirect를 구현한다.
  **모든 활성 membership의 current head**에서 field 후보를 재구성한다. membership/head digest와
  필드별 복원/정당한 무값 이유로 완전성을 검증하며, 원문·변환·Geo 증거가 부족하면 scope enable과
  policy cutover를 거부한다. legacy base가 하위 B만 가진 채 활성 상위 A/B가 존재하는 fixture에서
  양쪽 재수집 순서를 반전해 A가 동일 winner가 되는지 검증한다. fresh/기존 DB migration도 검증한다.
- [ ] 실제 provider 계약으로 초기 field rank/null 정책을 정한다. 복수 소유 필드의 미설정은
  세분화 enable을 거부한다. A→B/B→A·동시 시작·동시 timestamp·상이 payload로 실행해
  winner/base/effective/raw hash가 모두 동일함을 증명한다.
- [ ] omitted/null/빈 geo/partial 응답, override 설정 중 수집·revoke, lifecycle/publication/quality
  독립성, 마지막 source 소실/다른 source 잔존/수동 origin/재활성화 금지 사례를 검증한다.
- [ ] R1 `{name, phone}` → partial R2 `{name}`에서 phone 원문은 R1, validated-through head는
  R2로 유지하고 명시 null은 별도 처리한다. phone override 설정→R2 수집→revoke 후에도 검증된
  R1 phone이 복원되며 current-head 조건 때문에 후보가 탈락하지 않는지 검증한다.
- [ ] 주소/행정코드/Geo 유도 필드·stamp의 일관 그룹 정책과 후보 입력 digest/token/transform
  증거를 검증한다. 상위 A(T1) winner 중 하위 B(T2) 수집 시 effective와 stamp는 A/T1이며
  T2 기준 stale다. 그룹 일부 override와 revoke에서 잘못된 B/T2 stamp·섞인 그룹 결과는 0이다.
- [ ] 초기 backfill은 shadow이며 policy 활성화가 아니다. T-CWRITE-03의 gate 전수 배선 후
  T-CWRITE-04에서 활성화한다. 정책 revision 전환 함수의 성공/실패 원자성 반증 fixture를 준비한다.
- [ ] merge의 claim·redirect·link·후보·override 충돌·curation·ADR-097 소비자 재결합을 검증한다.
  loser의 늦은 수집, A↔B 동시 merge, 사슬/순환, purge된 정본, kind 차이를 반증한다.
