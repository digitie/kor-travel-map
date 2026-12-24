## 2026-12-24 — 조회 계획 시험의 bitmap 판정, 취소 연결 정리의 제한 시간

- PostgreSQL은 같은 키 조회를 일반 색인 읽기나 bitmap 방식으로 실행한다. bitmap이면 `Index Cond`가 표 node가 아니라 하위 `Bitmap Index Scan`에 있다. 해수욕장 계획 시험은 표 node만 봐서, 앞 시험이 표를 부풀려 놓으면 좋은 계획인데도 실패했다. `perf_gate.is_key_lookup`이 두 방식을 모두 알아본다. 순차 읽기, 다른 키, 키가 뒤쪽 열인 색인, 읽은 뒤에 거르는 조건은 통과하지 못한다.
- 계획을 보는 다른 시험도 훑었다. 같은 가정은 큐레이션 이름 검색 시험 하나에 더 있어 같은 판정으로 바꿨다. 이제 색인을 쓰는지만이 아니라 `feature_id`로 찾는지까지 본다.
- 취소 연결 정리 시험은 PostgreSQL이 CPU를 제때 못 받으면 실패한다. 실패 기록에서 PostgreSQL은 잠금이나 입출력을 기다리지 않았고, 시험용 PostgreSQL 컨테이너의 CPU만 줄이면 같은 단계에서 실패한다. 문장마다 0.1초로 끊어서, 전체 시간이 남아도 종료 요청을 보내지 못한 채 포기했다. 종료 확인 문장들이 전체 상한 0.6초를 함께 쓰게 했다. 전체 상한은 그대로다. 2026-10-25 보고서의 "개별 0.1초"는 이 값으로 바뀐다.
- 시험용 엔진(`migrated_engine`, `pg_engine`, `test_provider_catalog.py`의 엔진)은 새 연결을 transaction이 열린 채로 넘겼다. 그 안에서는 `pg_stat_activity`가 처음 읽은 값만 돌려주어, 이미 끝난 연결도 남은 것으로 보인다. 운영 연결처럼 transaction 없이 넘긴다.
- 확인하지 못해도 취소 요청의 응답 내용은 달라지지 않는다. 오류 기록이 남을 뿐이다. DB가 멈춘 경우에는 응답이 최대 약 0.5초 늦어질 수 있다.
- `tests/integration/_stall_recorder.py`는 감싼 시험이 실패하면 그동안의 PostgreSQL 대기 상태, event loop와 쓰레기 수집이 멈춘 시간, 컴퓨터와 PostgreSQL 컨테이너의 CPU 대기를 예외에 붙인다.
- 통합 시험은 파일이 끝날 때마다 commit하고 남긴 장소를 비운다(`_no_leftover_features`). 수집 작업 표가 빠져 있어, 작업을 세는 시험(`test_status_repo.py`, `test_mois_loader.py`, `test_pipeline_repo.py`)이 파일 순서에 따라 실패했다. 작업 표도 함께 비운다.
