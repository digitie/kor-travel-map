# MOIS 숙박 우선 적재 — 확인·병합·전체 사슬 완주

T-MOIS-LODGING-FIRST의 운영 절차다. 코드는 #1466(업종 순서·상호 정규화·442 별칭·업태 분류·숙박 계열
중복 흡수·좌표 정지오코딩)과 #1615(geo 불가 정지 뒤 이어 달리기·우선 업종 설정)다. 설계 정본은
[`etl/mois-feature-etl.md`](../etl/mois-feature-etl.md) §6·§10.1과
[`etl/mois-resumable-chunked-load.md`](../etl/mois-resumable-chunked-load.md) §3이다.

## 0. 지금 상태 (2026-12-04 읽기 전용 확인)

| 단계 | 상태 | 근거 |
| --- | --- | --- |
| 숙박 업종만 수동 적재 | 끝남 | run `da4ff7c8`(11-10, `budget_exhausted`) → `50e03fe5`(11-11, `complete`) → `2998e89d`·`c001a974`. lodgings 31,457·농어촌민박 36,761·관광숙박 188 등 영업중 entity |
| 감사 예시 호텔 통칭 검색 | 별칭 8개 전부 active MOIS 숙박 Feature 하나를 가리킨다(`03010100`) | `feature.feature_search_aliases` ↔ `feature.features` 대조 |
| MCST `01000000` ↔ MOIS 숙박 검토 큐 | pending 68건(eligible 59), 병합 0 | `ops.dedup_review_queue` |
| 이어 달리기 sensor | RUNNING, 그러나 **멈춰 있다** | 12-01 전체 사슬 `f2125cdb`→`1081d0e6`→`f7ffe03b`→`6cdd5d86`(모두 `budget_exhausted`) 뒤 `15de3f57`(12-02 13:12)이 geo `504 Gateway Timeout`으로 FAILURE. sensor는 "실패 run은 잇지 않는다"로 SKIP 중 |
| 전 업종 적재 | 42종 모두 일부 이상, 일반음식점 107,500·휴게음식점 127,992(진행 중) | `provider_sync.source_entities`(dataset `mois_license_features_bulk`) |

DB 조회는 [`scripts/n150/README.md`](../../scripts/n150/README.md) §DB에 닿는 법(API 컨테이너 DSN, `READ ONLY`)대로 한다.
Dagster GraphQL은 n150 `127.0.0.1:11002`(공용 webserver, host network)다.

## 1. 숙박 업종만 수동 적재 (다시 할 때)

1. preflight: MOIS 소스 DB가 신선한지(`KOR_TRAVEL_MAP_MOIS_SOURCE_SYNC_TTL_HOURS`), geo `/v2/dataset/version`이 200인지,
   GEO_HEAVY pool을 쓰는 미종료 run이 없는지([`docker-app.md`](docker-app.md)의 읽기 전용 검사)를 본다. 셋 다 PASS일 때만 띄운다.
2. Dagster launchpad에서 `feature_place_mois_licenses_job`을 아래 run_config로 띄운다(업종 선택 run은 봉인·다른 업종 은퇴를 하지 않는다).

   ```yaml
   resources:
     mois_load_plan:
       config:
         service_slugs: [lodgings, tourist_accommodations, tourist_pensions, rural_homestays,
                         foreigner_city_homestays, hanok_experience, general_campgrounds, auto_campgrounds]
   ```

3. `budget_exhausted`면 이어 달리기 sensor가 같은 run_config로 잇는다. `complete`가 나올 때까지 본다.

## 2. 통칭 검색 확인

- 별칭 8개(`core.business_name.CURATED_BRAND_SEARCH_ALIASES`)가 각각 active·published MOIS 숙박 Feature **하나**를 가리키는지
  DB에서 본다(0이나 2 이상이면 실패).
- 공개 검색 smoke는 공개 키가 없으면 401이다 — PinVi service token으로 부르는 것은 소유자 승인 뒤에만 한다.
  "신라호텔"·"현대호텔목포"·"조선팰리스"·"켄싱턴호텔설악"·"JW메리어트서울"이 숙박(03)으로 첫 행이고 같은 시설이 두 번 나오지 않아야 한다.
- 남은 이름 결함(후속 후보, 이 runbook 범위 밖): 법인명이 곧 상호인 행은 표시 이름이 회사명으로 남는다 —
  서울 중구의 `호텔롯데`(MCST "롯데호텔 서울"에서 68 m)·`조선호텔앤리조트`(128 m). 롯데는 #1499 검색 접기·452 별칭이 덮는다.

## 3. MCST 같은 호텔은 검토 큐에서 MOIS master로 병합

기본 dedup scope pair가 MCST `01000000` ↔ MOIS 숙박 쌍을 검토 큐에 올린다(자동 병합 아님). 자동 master 선정은 MCST를
고를 수 있으므로, 관리자가 admin UI 중복 검토에서 **`master_feature_id`를 MOIS 쪽으로 지정해** 병합한다.
점수만 보지 말고 이름·주소·거리를 보고, 다른 시설(같은 건물의 다른 브랜드 등)은 거절한다. 큐 재채점은
[`dedup-review-rescore.md`](dedup-review-rescore.md).

## 4. 이어 달리기 사슬을 봉인까지

1. 12-02의 `15de3f57`은 #1615 전 코드로 실패해 `geo_unavailable` tag가 없다 — **배포 뒤에도 sensor가 스스로 잇지 않는다.**
   멈춘 사슬은 수동으로 한 번 다시 띄운다 — 전 업종으로 `feature_place_mois_licenses_job`을 Dagster launchpad에서 띄우고, run_config에는
   `resources.mois_load_plan.config.source_max_age_hours: 192`만 준다([이유](mois-authority-identity.md) §적재 동안 원본을 다시 받지 않게 하기).
   재개 키가 원천
   내용이라 commit된 chunk는 건너뛰고 끊긴 자리부터 이어 간다. #1615 배포 뒤에는 geo 일시 장애로 멈춘 run(tag
   `kor_travel_map.mois_load.outcome=geo_unavailable`)을 sensor가 30분 뒤 스스로 잇는다(같은 자리에서 연속 6회 멈추면 다시 사람 차례).
2. run마다 tag를 본다: `outcome`(`budget_exhausted`/`complete`/`geo_unavailable`), `records_converted`, `geocode_degraded`,
   `full_coverage=true`. 4시간 run 하나가 약 3만~5만 행을 적재한다(12-01~02 실측) — 남은 행 기준 며칠 걸린다.
3. 완료 기준: `full_coverage=true`·`outcome=complete`·`geocode_degraded` 없음인 run 하나. 그 run이 curation seal과
   provider sync 성공을 남긴다(봉인). degraded면 다음 run이 빈 답 행만 다시 조회하고, 연속 두 번이면 붉게 끝난다 —
   geo 해당 지역 layer를 확인한다.
4. 봉인 뒤 월간 schedule(`feature_place_mois_licenses_monthly_schedule`, 매월 18일 10:20)이 바뀐 행만 갱신한다.
