# [향후] Map 콘텐츠·트래킹·큐레이션 확장 TODO 및 설계 참고 정리

- **작성일**: 2026-12-20
- **상태**: Draft (향후 구현 백로그 · 설계 참고용)
- **공통 원칙**:
  1. 각 외부 공공데이터 연동은 관련 `python-*-api` 라이브러리에 위임한다(ADR-006). 해당 라이브러리가 아직 없으면 우선 `kor-travel-map` 내부에 내장하고 추후 분리한다.
  2. 구체적인 DB 스키마·수집 주기·노출 UI 상세는 각 항목 착수 시 별도 ExecPlan/ADR로 확정한다.
  3. **큐레이션(Curated Feature) 주의**: 구 `feature.curated_features` overlay는 ADR-075에서 물리 삭제되었으므로, 신규 큐레이션(100대 명산, 찾아가는 양조장)은 반드시 현행 정본인 **`collection` + `item(membership)` + `theme/source/rule catalog` 계약(`docs/curated-features.md`)**으로 설계한다.

---

## 요약 매트릭스

| # | 항목 | 공공데이터 / 원천 | 현행 구현 상태 (`main` 기준) | `python-*-api` 매핑 | 비고 / 노출 유형 |
|---|---|---|---|---|---|
| 1 | 두루누비 트래킹코스 | `15101974` (한국관광공사) | **`467_tourapi_durunubi_dataset.py` 이미 구현됨** (`courseList` + GPX) | `python-visitkorea-api` (`Durunubi`) | 운영 수집·트래킹코스 UI 노출·`routeList` 보강 점검 필요 |
| 2 | 숲길 정보 + 100대 명산 | `komount.or.kr` (`public_data2`: GPX 6종 + Open API 17종) | `python-krmount-api` 스켈레톤만 존재 (`LICENSE`, `README.md`) | **`python-krmount-api` 신규 구현** | 숲길/등산로 route·POI + **100대 명산은 `pinvi`/`map` curated feature** |
| 3 | 한국산림복지진흥원 소속기관 | `15061976` (CSV, 16건) | 미구현 (`python-krforest-api`는 산림청 휴양림·등산로 연동) | `python-krforest-api` 확장 또는 내장 | 국립산림치유원·숲체원 등 16개 산림복지시설 place 추가 |
| 4 | 국가지질공원 지질명소 | `15137890` (국립공원공단) | 미구현 | `python-knps-api` 확장 또는 내장 | 지질명소 place 추가 |
| 5 | 강문화관 정보 | `15006197` (한국수자원공사) | 미구현 | `python-datagokr-api` 확장 또는 내장 | 전국 강문화관 place 추가 |
| 6 | 농어촌체험휴양마을 + 으뜸촌 | `15117119`(으뜸촌) + `15132811` + 기존 `15013113` | **`464_park_village_datasets.py`로 표준데이터(`15013113`, 1,261건) 기구축** | `python-datagokr-api` 확장 | 기존 마을 Feature에 **으뜸촌 여부(`is_eutteum` 등) 구분 표시** 및 `15132811` 보강 |
| 7 | 찾아가는 양조장 | `15048756` (한국농수산식품유통공사 aT) | 미구현 | `python-datagokr-api` 확장 또는 내장 | **`pinvi`/`map` curated feature**(`collection`/`item`)로 노출 |

---

## 1. 두루누비 서비스 트래킹코스 (`15101974`)

### 현행 구현 상태 (이미 적용 중)
- `alembic/versions/467_tourapi_durunubi_dataset.py` (ADR-130 결정 13)에서 이미 `python-visitkorea-api`의 `tourapi_durunubi_courses` 데이터셋(`courseList` 175건 + 코스별 GPX → route Feature, Dagster job `feature_route_tourapi_durunubi_courses_job`)이 카탈로그에 등록되어 있다.

### TODO 및 보강·점검 사항
- [ ] 실제 운영 DB에서 `feature_route_tourapi_durunubi_courses_job` 실행 및 GPX 파싱·경로 단순화(geometry) 품질 확인.
- [ ] 길 목록(`routeList`: 해파랑길·남파랑길·서해랑길·DMZ 평화의 길) 메타데이터와 코스(`courseList`) 간 상위 그룹핑 및 `map`/`pinvi` 트래킹코스 뷰 노출 확인.
- [ ] GPX 파싱 로직은 `kor-travel-common`의 GPX/SHP 공용화 검토와 연계.

---

## 2. 한국등산·트레킹지원센터(`komount.or.kr`) 숲길 정보 & `python-krmount-api` & 100대 명산

### 원천 조사 (`https://komount.or.kr/html/index.do?html=public_data2`)
해당 페이지의 모든 항목은 `www.data.go.kr`로 연결되며, **파일데이터 6종(전부 GPX)** + **오픈API 17종(전부 JSON+XML)**으로 구성되어 있다.

- **파일데이터 (GPX 6종)**:
  1. 국가숲길 코스 (`15108080`)
  2. 전국 주요 봉우리 코스 (`15108086`)
  3. **산림청 100대명산 (`15098177`)**
  4. 9정맥 종주코스 (`15098181`)
  5. 백두대간 종주길 (`15098180`)
  6. 오감만족 숲길 (`15098179`)
- **오픈API (JSON+XML 17종)**:
  - **100대명산 7종**: 숲길입구노면(`15097961`), 숲길노면(`15097960`), 갈림길(`15097955`), 봉우리POI(`15097953`), 관광POI(`15097949`), 교통시설POI(`15097948`), 숲길POI(`15097947`)
  - **주요 종주·숲길 5종**: 국가숲길 POI(`15108060`), 9정맥코스(`15098013`), 백두대간종주코스(`15097964`), 오감만족숲길 POI(`15098010`), 숲길 연결망 POI(`15097966`)
  - **전국주요봉우리 POI 5종**: 야생동식물(`15108069`), 건강효과(`15108066`), 위험지역(`15108067`), 자연경관(`15108063`), 문화자원(`15108062`)

### TODO 및 설계 시 참고·보강 사항
- [ ] **`digitie/python-krmount-api` 라이브러리 구축** (현재 `LICENSE`·`README.md`만 있는 스켈레톤 상태):
  - 우선순위 1: 100대명산 GPX(`15098177`) + 100대명산 POI/노면 API 7종 + 국가숲길(`15108080`/`15108060`) + 백두대간/9정맥/오감만족 GPX.
  - 기존 `python-krforest-api`의 산림청 등산로(SHP) 데이터와 중복되는 코스/봉우리 경계를 명확히 구분해 중첩 렌더링 방지.
- [ ] **100대 명산 Curated Feature 노출 (`pinvi`, `map`)**:
  - `docs/curated-features.md` 현행 계약(`collection` + `item(membership)`)에 따라 "산림청 100대 명산" collection을 생성하고, 각 명산 봉우리/대표 Feature에 membership을 연결(미매칭 시 nullable `feature_id` + `place_name`/`address_hint` 보존).

---

## 3. 한국산림복지진흥원 소속기관 정보 (`15061976`)

### 원천 조사
- **데이터명**: `한국산림복지진흥원_소속기관정보` (`https://www.data.go.kr/data/15061976/fileData.do`)
- **형식·규모**: CSV, 16건(수시 갱신, 최종 수정 2025-07-07), WGS84 좌표 포함.
- **주요 컬럼**: `연번`, `기관`, `연락처`, `구주소`, `도로명주소`, `위도`, `경도`, `법정코드` *(주의: 미리보기 기준 말미 빈 헤더 셀 3개 존재 → 파서에서 빈 컬럼 방어 필요)*.
- **내용**: 한국산림복지진흥원 본원 및 전국 국립산림치유원·국립숲체원·국립하늘숲추모원 등 16개 산림복지시설.

### TODO 및 설계 시 참고·보강 사항
- [ ] 소규모 정적 파일(16건)이므로 `python-krforest-api`에 파일데이터셋으로 추가하거나 1차로 `kor-travel-map`에 내장해 place Feature로 적재.
- [ ] 기존 산림청 자연휴양림(`python-krforest-api`) 및 TourAPI 관광지 데이터와의 중복 여부(시설명·좌표 근접 매칭) 확인.

---

## 4. 국가지질공원 지질명소 (`15137890`)

### 원천 조사
- **데이터명**: `국립공원공단_국가지질공원 지질명소` (`https://www.data.go.kr/data/15137890/fileData.do`)
- **제공 기관**: 국립공원공단.

### TODO 및 설계 시 참고·보강 사항
- [ ] 파일 포맷(CSV/JSON), 좌표계(WGS84 여부 또는 지오코딩 필요 여부), 소속 지질공원명·명소 설명·탐방 안내 컬럼 확인.
- [ ] `python-knps-api`(국립공원공단 파일데이터 라이브러리)에 데이터셋을 추가해 연동하는 것이 가장 자연스러움(미추가 시 1차 내장).

---

## 5. 강문화관 정보 (`15006197`)

### 원천 조사
- **데이터명**: `한국수자원공사_강문화관 정보` (`https://www.data.go.kr/data/15006197/fileData.do`)
- **제공 기관**: 한국수자원공사(K-water). 전국 4대강·주요 강문화관의 명칭, 주소, 전화번호, 운영시간, 주요 시설 현황 제공.

### TODO 및 설계 시 참고·보강 사항
- [ ] 위경도 컬럼 포함 여부 확인(미포함 시 `kor-travel-geo` / VWorld 지오코딩 보강 파이프라인 연계).
- [ ] `python-datagokr-api`(이미 K-water 관련 모듈 보유) 확장 또는 1차 내장 검토.

---

## 6. 농어촌체험휴양마을 & 으뜸촌 구분 (`15117119` + `15132811`)

### 현행 구현 상태 (이미 부분 적용 중)
- `alembic/versions/464_park_village_datasets.py` (ADR-132)에서 이미 전국농어촌체험휴양마을표준데이터(`15013113`, 1,261건, `datagokr_rural_experience_villages`)가 `python-datagokr-api` 경유로 등록되어 있다.

### 원천 조사
- **`15117119`**: `한국농어촌공사_농촌체험휴양마을 으뜸촌 정보` (`https://www.data.go.kr/data/15117119/fileData.do`) — 농림축산식품부·한국농어촌공사 선정 우수 체험휴양마을(으뜸촌) 목록.
- **`15132811`**: 농어촌체험휴양마을 관련 파일데이터 (`https://www.data.go.kr/data/15132811/fileData.do`) — 체험 프로그램/상세 보강 컬럼 확인 필요.

### TODO 및 설계 시 참고·보강 사항
- [ ] 기존 `datagokr_rural_experience_villages`(`15013113`) Feature와 `15117119`(으뜸촌)·`15132811` 간 매칭 키(마을명 + 시도/시군구 또는 주소·좌표) 확정.
- [ ] **으뜸촌 구분 표출**: Feature 속성(예: `is_eutteum: bool` + 선정 연도/등급) 또는 큐레이션 `collection`으로 **으뜸촌 배지·필터·강조 마커**를 구분해 표시.
- [ ] `python-datagokr-api`에 두 파일데이터셋 추가 검토.

---

## 7. 찾아가는 양조장 (`15048756`) — Curated Feature

### 원천 조사
- **데이터명**: `한국농수산식품유통공사_찾아가는양조장정보` (`https://www.data.go.kr/data/15048756/fileData.do`)
- **제공 기관**: 한국농수산식품유통공사(aT).
- **제공 내용**: 농림축산식품부·aT 선정 우수 전통주 양조장 명칭, 위치, 연락처, 역사성·지역 연계성·체험 프로그램 정보(파일데이터 + Open API).

### TODO 및 설계 시 참고·보강 사항
- [ ] `docs/curated-features.md` 현행 계약(`collection` + `item(membership)`)으로 **"찾아가는 양조장" curated feature**를 `pinvi`와 `map`에 노출.
- [ ] 기존 `feature.features` POI와 매칭되지 않는 양조장은 공식 `place_name`/`address_hint`로 보존하거나 `15048756` 자체 place Feature를 생성한 뒤 membership 연결.
- [ ] `python-datagokr-api` 확장 또는 1차 내장 검토.

---

## 연계 참고 (`kor-travel-transport` 협업)
- `kor-travel-transport`에서 추가 예정인 **전국 졸음쉼터**(`ex.co.kr`)가 휴게소 export(`facility_type: 'service_area'`(휴게소) | `'rest_area'`(졸음쉼터))로 넘어오면, `map`과 `pinvi`의 휴게소 보기에서 휴게소(`service_area`)와 졸음쉼터(`rest_area`)를 모두 표시하되 서로 다른 마커로 구분해야 한다.

## #1691 구현 및 검증 기록

481의 신규 작업 이름은 `feature_{place|route}_{dataset}_job`이다. 모두 전국 단위 갱신이다. 위 조사표는 착수 당시 기록이며 아래는 구현 후의 수집 계약이다.

| dataset | 입력 | 처리 |
|---|---|---|
| krmount_courses | KOMOUNT GPX 6종 | route, geometry_source=krmount_gpx. 자료 번호와 원본 member, 구간 수, 도형 지문을 보존한다. 한국 범위를 벗어난 트랙과 유효선이 없는 트랙을 제외한다. |
| krmount_points | KOMOUNT OpenAPI 17종 | place, 자료 번호·원천 ID·숲길 ID·위치로 구분한다. 15108066 등 좌표나 이름을 확인할 수 없는 행은 제외 수에 합산한다. |
| krforest_welfare | 15061976 | 장소·전화번호와 원천 충돌 표시. 좌표 또는 주소 충돌을 자동 지오코딩으로 덮지 않는다. |
| knps_geosites | 15137890 | 대표주소·지질공원명·구분, 유효 WGS84 쌍을 사용한다. |
| datagokr_river_museums | 15006197 | 주소 지오코딩, 전화번호·운영시간·주요시설·구간을 제공한다. |
| datagokr_visiting_breweries | 15048756 | 주소 지오코딩, 주종·방문 방식·유효기간과 홈페이지를 보존한다. |
| transport_shelters | /v1/service/exports/mobility/shelters | 같은 수집 시각의 offset 페이지, facility_type=rest_area. 기존 /rest-areas의 휴게소는 service_area다. |

기존 두루누비 작업은 typed routeList·courseList를 읽고 연결한다. 공개 route 요약에 route_idx, route_name, dataset_id, mountain_name을 더했다. 지도에서 KOMOUNT와 산림청 SHP를 구분할 수 있도록 원천을 독립적으로 보존한다. 15098177의 공식 폴더 이름당 처음 적재된 유효 코스 하나와 15048756의 자체 장소만 선정한다. 같은 원천의 갱신은 원본 참조만 바꾸며 운영자의 연결·거절은 보존한다. 사라진 행을 자동으로 은퇴시키지 않는다.

15013113의 기존 적재 시 15132811, 15117119를 함께 읽는다. 양쪽 유일 일치만 facility_info의 program, program_type, is_eutteum, eutteum_year에 담는다. 미매칭은 알 수 없음으로 남긴다. 대표자명은 저장하지 않는다.

실제 운영 적재와 UI는 확인하지 않았다. 키가 필요한 두루누비와 KOMOUNT OpenAPI는 대역 응답으로 시험했다. 공개 파일 실측에서는 지질명소 한 곳과 산림복지기관 한 곳의 원천 좌표 쌍이 유효하지 않았다. 강문화관과 양조장에는 원천 좌표가 없으며 주소 지오코더 연결 전에는 좌표가 비어 있다.
