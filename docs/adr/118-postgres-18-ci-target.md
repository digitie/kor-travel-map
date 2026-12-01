# ADR-118 — DB 기준을 PostgreSQL 18 + PostGIS 3.6으로 올린다 (ADR-007·ADR-103 부분 대체)

- 상태: accepted (2026-12-01 소유자 확정)
- 날짜: 2026-10-28
- 결정자: human(지시), Claude(설계·구현)
- 관계: ADR-007, ADR-103
- 설계 문서: [PostgreSQL 18 + PostGIS 3.6 DB 기준과 CI lane — 설계 문서](../architecture/postgres-18-baseline.md) — 세부
  스펙·구현 기록의 정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다.

## 맥락

n150 공용 PostgreSQL instance가 2026-10-27 in-place 업그레이드로 PostgreSQL 16에서 18로, PostGIS 3.5에서 3.6으로
올랐다(Manager 쪽 작업). prod Map은 업그레이드된 DB에서 정상이다.

그런데 Map CI는 PG16 이미지에서만 돌았다. 빈 DB 재구축과 catalog를 들여다보는 migration은 PG18에서 검증된 적이
없었고, PG18로 처음 돌리자 fresh 설치가 첫 migration에서 멈췄다 — baseline migration의 guard가 PG16의 catalog 모양을
숫자로 박아 두었고, schema 오라클도 PG16의 dump 출력이었다.

## 결정

- **DB 기준은 PostgreSQL 18 + PostGIS 3.6이다.** prod(공용 instance)·CI·standalone compose가 같은 major다. ADR-007의
  DB major(PostgreSQL 16 + PostGIS 3.5)를 대체하고 나머지 스택은 그대로다. CI도 이 major에서만 검증한다 — ADR-103이
  적은 CI 구성(PG16 이미지 둘)은 대체되고, 공용 instance·collation 결정은 그대로다.

## 검토한 대안과 트레이드오프

대안 비교 기록 없음. 감수한 것은 둘이다.

- PG16에서 돌던 것을 CI가 더는 보지 않는다. 16 instance가 더 없으므로 잃는 운영 근거는 없다.
- 공용 instance의 이미지 핀은 Manager 핀의 사본이고 두 저장소 사이에 drift 검출기가 없다. Manager가 이미지를 올리면
  이 저장소의 값도 같은 묶음으로 바꾼다.

## 결과

- 좋아지는 것: CI가 prod와 같은 major·PostGIS·collation에서 빈 DB 재구축을 매 PR 증명한다.
- 감수하는 것: standalone 사용자는 새 volume으로 DB를 다시 만든다(prod는 Manager가 이미 옮겼다). PostGIS와 함께 좌표
  변환 라이브러리(PROJ)의 major도 올랐다 — 표본 점의 변환 결과는 두 판에서 같았고, prod에서 drift 검사를 한 번 돌리는
  것이 해제 조건에 들어 있다.
- 되돌리려면: 16으로 되돌리는 경로는 없다. Manager가 in-place로 올렸고 롤백 경로를 두지 않았다.
