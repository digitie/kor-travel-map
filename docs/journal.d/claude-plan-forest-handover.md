## 2026-12-22 — 숲·산 이전과 옮겨 간 문서 정리를 할 일로 등록

- 소유자 지시로 `T-DOCS-MOVED`, `T-FOREST-SOURCE`, `T-FOREST-RETIRE`를 열고 해제 조건을 적었다. 코드와 기존 문서는 바꾸지 않았다.
- weather·transport 문서는 파일 이름과 머리말만 보고 시작 목록을 만들었다. 전수 조사와 삭제 판정은 `T-DOCS-MOVED`에서 한다.
- #1709의 숲길 지점·GPX 코스 과제를 forest 계획으로 옮겼다. 운영 DB를 읽기 전용으로 세어 두 데이터가 0건임을 확인했다. 양조장과 공통 명단 수정은 아래처럼 이 PR에 묶었다.

## 2026-12-22 — 양조장·공통 명단 수정(#1709)을 검토해 묶음

- 운영 실패를 읽기 전용으로 확인했다. 찾아가는 양조장 첫 수집이 `permission denied for table curation_collections`로 끝났다. 서비스 역할은 그 표에
  SELECT만 가진다. 옛 코드를 서비스 역할로 돌리면 같은 오류가 나고, #1709의 코드로는 통과한다.
- PinVi는 같은 버전에 ETag가 다르거나 버전이 줄면 가져오기를 거절한다. 공개 버전에 항목 변경을 더하는 이유가 이것이다.
- 실제 수집 경로 전체(적재, 완료, 빠진 항목 숨김)를 서비스 역할로 두 번 돌리는 시험을 더했다. 운영 수집은 실행하지 않았다.

## 2026-12-22 — 옮겨 간 weather·transport 문서 정리(T-DOCS-MOVED)

- 문서 11개를 지우고 3개를 줄였다. 계속 지킬 결정은 ADR-104·105·106·114로, 저장된 교통 장소의 식별자는
  `etl/transport-reference-places-etl.md`로 옮겼다. 문서별 판정은 acceptance §T-DOCS-MOVED에 있다.
- 휴게소 ↔ 주유소 연결 규칙의 근거와 실측은 transport 문서에 없어 `etl/rest-area-fuel-link.md`에 남겼다. transport로 옮기면 지울 수 있다.
- 관측 스택 포트 안내를 실제 값(Prometheus 12102, cAdvisor 12103, Grafana 12104)으로 고쳤다. n150에서 듣는 포트와 Manager 설정으로 확인했다.
- 대상 코드가 없어진 열린 할 일(`T-STATE-VALKEY-GEN-LEAK` 등)은 닫지 않고 표시만 했다. 소유자 확인이 필요하다.

## 2026-12-22 — 간헐적으로 실패하던 멈춤 감시 시험을 고침

- `test_reading_proc_io_does_not_count_as_progress`가 CI에서 가끔 실패했다. `/proc/self/io`는 프로세스 전체를 센다. pytest-xdist worker에서는
  execnet 수신 스레드가 다음 시험 묶음을 파이프로 받으며 값을 늘린다. 스레드별 I/O와 스택으로 확인했고, xdist 없이는 나타나지 않았다. 제품 코드의 문제는
  아니다.
- 스레드가 하나뿐인 하위 프로세스에서 재도록 바꿨다. 실제로 읽은 만큼 값이 늘어나는지도 함께 본다. 호출마다 값이 느는 옛 결함과 상수를 돌려주는 결함을 넣으면
  모두 실패한다.
- 다음: kor-travel-common의 `tests/test_stall_watchdog.py`에도 같은 시험이 있다. 같은 방법으로 고친다.
