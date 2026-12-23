# 국립공원 문화자원 ETL

Map은 국립공원공단 파일 가운데 문화자원(`knps_cultural_resources`)만 싣는다. 탐방안내소, 야영장, 화장실, 대피소, 지질명소, 탐방로,
보호지역은 kor-travel-forest가 싣는다([ADR-139](../adr/139-map-retires-forest-data.md)). 종전 ADR-028의 provider 등록과 파일 해석
책임도 이 문서가 정본이다.

## 1. 원천과 실행

| 항목 | 값 |
|---|---|
| provider | `python-knps-api`. 고정한 커밋은 루트 `pyproject.toml`에 있다 |
| 원천 | 국립공원공단 공공데이터포털 파일 [15003443](https://www.data.go.kr/data/15003443/fileData.do), CSV |
| 인증 | 없음. 라이브러리 카탈로그의 다운로드 주소로 받는다 |
| 호출 속도 | `KnpsClient` 기본값 초당 5회 |
| 변환 코드 | `src/kortravelmap/providers/knps.py` |
| 작업 | `feature_place_knps_points_job` |
| 일정 | `feature_place_knps_points_cultural_resources_monthly_schedule`. 기본 시각은 `schedule_defaults.py`에 있다 |

## 2. 적재 규칙

- 한 행이 장소(`kind=place`) 하나다. 좌표는 원천의 점이다. 좌표가 없거나 한국 범위 밖이면 좌표 없는 장소로 둔다.
- 이름이 없는 행은 싣지 않는다.
- 원천에 법정동코드가 없어 좌표로 역지오코딩한다.
- 라이브러리가 고친 이름은 `raw_data`의 `__map_display_name__`에 함께 남긴다. 원천 행이 그대로여도 이름 변경이 반영된다.

### 2.3 분류

원천의 자원 유형(`RESOURCE_TYPE` 또는 같은 뜻의 열)으로 나눈다.

| 유형에 든 말 | 분류 | `place_kind` | 아이콘 |
|---|---|---|---|
| `사찰` | `01070100` | `temple` | `religious-buddhist` |
| `유적`, `사적`, `기념물` | `01070300` | `historic_site` | `monument` |
| 그 밖 | `01070000` | `cultural_resource` | `monument` |

## 3. 책임 경계

CSV 읽기, 인코딩, 좌표계 변환, 열 이름 변경 검사는 `python-knps-api`가 맡는다. Map은 라이브러리가 돌려준 레코드를 그대로 받아 장소로
바꾼다. 원천 형식이 바뀌면 라이브러리를 먼저 고치고 커밋을 올린다.
