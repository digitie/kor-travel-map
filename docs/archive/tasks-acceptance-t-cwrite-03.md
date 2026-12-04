# tasks-acceptance 아카이브 — `T-CWRITE-03` (완료)

> `T-CWRITE-03`의 해제 조건 원문이다. 절은 닫혔고, live 문서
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

## T-CWRITE-03 — scope·epoch·manifest와 protocol gate

선행: T-CWRITE-02. 이 단계에서는 세분화 flag OFF를 기본으로 둔다.

- [ ] dataset/region/attempt anchor와 manifest의 키·인덱스·idempotency·bounded 청소를 구현한다.
  새 writer 공유/잠금 세분화 미지원·restore·DDL 경로 배타의 protocol gate를 모든 진입점에 배선한다.
- [ ] policy 활성 scope의 공유/배타/flag OFF writer 모두 후보 갱신→active policy winner→
  projection/Geo 증거 의미를 유지한다. 기존 `apply_provider_feature_field_patch`의 직접 base
  갱신은 DB에서 거부하거나 동일 의미로 교체하고 SECURITY DEFINER 호출·EXECUTE 우회까지
  검사한다. 후보 갱신/완전성을 보장 못 하는 필수 legacy writer가 있으면 scope cutover를 막는다.
  상위 A winner 뒤 하위 B 배타 fallback으로 갱신해도 A 값·lineage·Geo stamp가 유지되는 fixture를 둔다.
- [ ] 구 binary/CLI가 우회하는 혼합 배포는 enable preflight가 거부한다. 지원 제외 trigger는
  진입 전 배타 mode로 계획하며 공유 gate를 잡은 뒤 배타 승격하지 않는다.
- [ ] dataset 전체 배타/지역 공유 계층, anchor 정렬, claim→source→link→Feature→catalog→
  job/receipt 순서를 SQL 호출·trigger까지 검사한다. 새 manifest에서 기존 source/link 전체 closure,
  관련 parent/sibling·canonical redirect·retire·catalog phantom 검증이 빠지지 않는다.
- [ ] source/Feature 다수 목록은 stream/COPY·임시 표로 처리하고 count/bytes·temp/spool 디스크
  상한을 강제한다. 대량 Feature별 advisory 잠금 0 및 rows 증가에 따른 lock table 예산을 증명한다.
