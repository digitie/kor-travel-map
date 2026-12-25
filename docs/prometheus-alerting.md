# Map API Prometheus 경보

[규칙 정본](../deploy/prometheus/alerts.yml)과 [운영 버전 시험](../deploy/prometheus/tests/alerts_test.yml)은 이 저장소에서 관리한다. Manager가 수집 대상과 규칙 사본을 관리한다. Dagster 실행 실패 알림은 기존 경로에 맡긴다.

## 수집과 운영 확인

- 대상은 n150의 `kor-travel-map-api`, 포트 `12701`, `GET /metrics`다. 운영 환경은 전용 Bearer 인증을 요구한다. Manager가 수집 토큰과 API의 지표 활성화를 함께 관리한다. 401이면 토큰 연결과 접근 경계를 먼저 확인한다. 일반 사용자·관리자 인증을 재사용하지 않는다.
- API 프로세스별 메모리에 지표가 있으므로 운영 작업자 수가 하나인지 확인한다. 배포 후 Manager에서 `up{job="kor-travel-map-api",host="n150"} == 1`과 지표 표본을 먼저 확인한다.
- 확인한 배포 커밋을 사본 머리에 기록하고 Manager에 규칙을 반영한다. 수집 실패가 계속되면 인증·경로·네트워크를 확인한다. 잘못된 경보는 Manager 사본을 이전 판으로 되돌린다.

## 경보 판정

`ScrapeDown`은 수집 실패 5분 후 긴급 경보다. 같은 호스트의 노드 수집기도 중단되면 개별 경보를 억제한다. 수집 대상 자체가 등록되지 않은 경우에는 `up` 표본도 없으므로 등록 여부를 별도로 확인한다.

`Api5xxRatio`는 최근 5분간 오류율 5% 초과, 초당 요청 0.05건 초과, 최근 10분간 오류 5건 이상이 모두 10분 이어지면 긴급 경보다. `Api5xxPresent`는 최근 5분간 오류가 있는 상태가 10분 이어지면 경고한다. 동적 경로의 첫 표본만으로는 증가량을 알 수 없다.

`kor_travel_map_http_requests_total`의 `status_code`를 센다. `surface="system"`(`/health`, `/readyz`, `/version`)과 `/v1/ops/health-deep`을 제외한다. 지표 경로는 API가 계측하지 않는다. 공개 조회의 2초 대기 제한으로 생긴 503도 포함한다.

- `DbPoolWaitSlow`는 5분간 풀 대기 1초 초과 비율이 1%를 넘고 10분간 해당 대기가 5건 이상인 상태가 10분 이어질 때 경고한다.
- `DbPoolNearTimeout`은 최근 10분간 10초 초과 대기가 한 건이라도 있으면 즉시 경고한다. 관리·운영·쓰기 요청의 장기 대기와 긴 쿼리를 확인한다.
- 두 경보는 전체 횟수에서 각각 `le="1.0"`, `le="10.0"` 누적 버킷을 뺀다. 경계값과 같은 대기는 초과에 포함하지 않는다.
- `DbPoolOverflow`는 초과 연결이 15분 지속될 때 경고한다. 기본 풀 크기와 사용 중인 연결 수를 대조한다.

## 검증

`ci.yml`의 `policy` job이 Common의 검사기를 돌린다. `deploy/prometheus/lint.toml`로 이름·라벨·시험 연결을 확인하고 `prom/prometheus:v2.53.1`의 `promtool check rules`와 `promtool test rules`로 판정을 검증한다. API 단위 시험은 인증된 수집 응답에서 규칙의 지표와 라벨을 대조한다. 로컬에 이미지가 없으면 단위 시험의 promtool 단계는 건너뛰지만 워크플로에서는 필수다.
