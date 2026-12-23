# 인허가 식별값에 기관 코드 넣기 — 반영, 되돌리기, 기관 개편

인허가 35개 업종은 관리번호가 기관(개방자치단체) 안에서만 고유하다. 관리번호만으로 행을 구분하던 동안 다른 기관의
장소가 하나로 합쳐져 34개 업종 63,750행 가운데 13,649행만 남았다. 이제 이 업종의 식별값은
`{업종}::{기관 코드}::{관리번호}`다. 일반음식점, 휴게음식점, 제과점, 숙박업, 농어촌민박, 대규모점포, 목욕장업 7개는
관리번호가 전국에서 고유해 `{업종}::{관리번호}` 그대로다. 업종 목록은 코드의
`providers.mois.AUTHORITY_KEYED_SERVICE_SLUGS`가 정본이다.

**이미 있는 장소의 번호(`feature_id`)는 바뀌지 않는다.** migration 486은 원천 식별값만 옮긴다. 어느 기관의
장소인지는 지금 저장된 원천 행의 기관 코드로 정하고, 이름이나 주소로 추정하지 않는다.

## 반영 순서

1. 인허가 적재 일정(`feature_place_mois_licenses_monthly_schedule`)과 이어 달리기 sensor를 멈춘다.
   **적재를 시작할 때까지 끈 채로 두고 reset하지 않는다.** reset하면 코드 기본값(켜짐)으로 돌아가 다음 정기 시각에
   적재가 먼저 시작된다.
2. 아래 "486이 멈추는 경우"를 조회한다. `옮길 행`을 뺀 나머지가 모두 0이어야 한다.
3. 앱을 멈춘 상태에서 새 이미지로 migration을 돌린다. 개발 PC에서는 1분이 안 걸렸다. 그동안 원천과 장소
   표의 쓰기가 기다린다. 잠금을 5초 안에 못 얻거나 한 문장이 10분을 넘기면 모두 되돌아간다. 원인을 치우고 다시 돌린다.
4. 옮긴 수와 남은 수를 본다. 첫 조회는 2번의 `옮길 행`과 같고, 둘째는 0이어야 한다.

   ```sql
   SELECT reason, count(*) FROM provider_sync.source_identity_moves GROUP BY reason;

   SELECT count(*)
     FROM provider_sync.source_identity_moves AS moved
     LEFT JOIN provider_sync.source_entities AS entity
       ON entity.source_entity_key = moved.new_source_entity_key
    WHERE entity.source_entity_key IS NULL;
   ```

5. **원본을 다시 받는다.** `mois_localdata_source_sync`를 적재와 따로 한 번 돌린다. 2.5~3.3시간 걸리고 원본
   SQLite 파일은 약 5~6GB다. 받는 동안 `-wal` 파일이 더 생기니 원본 volume의 빈 공간을 먼저 본다. 적재 run이 스스로 원본을
   받게 두면 4시간 한도를 거의 다 쓴다. 옛 형식의 원본 DB 파일은 이 작업이 지우고 전 업종을 새로 받는다. 손으로 지우지 않아도
   된다. 다 받기 전에 시작한 적재 run은 옛 파일을 쓰지 않는다.
6. 아래 "원본의 행 수 확인"을 한다.
7. 기관 코드가 바뀐 장소가 있는지 `ktmctl mois-authority-changes`로 본다("기관 코드가 바뀌었을 때"). 있으면 적재 전에 옮긴다.
8. PostgreSQL이 쓰는 디스크의 빈 공간을 본다. 적재로 약 17GB 늘어날 것으로 추정한다. 그 뒤 아래 "적재 동안 원본을 다시 받지
   않게 하기"의 run_config로 **Dagster launchpad에서** 적재를 시작한다. Map의 "지금 실행"은 run_config를 비우므로 쓰지 않는다.
   빠졌던 다른 기관의 장소가 이때 새로 생긴다. 이미 있던 장소는 내용이 같으면 다시 처리하지 않는다.
9. 적재 run이 `STARTED`가 되면 적재 일정과 이어 달리기 sensor를 `start`로 켠다. reset은 쓰지 않는다.
10. 적재가 끝나면 아래 "적재 뒤에 볼 값"을 본다.

**2027년 1월 4일(월) 적재와의 관계.** 배포와 5번은 그 전에 끝낸다. 정기 적재는 1번에서 끈 일정이라 돌지 않는다.
1월 3일(일) 22:10에는 정기 원본 갱신이 한 번 더 돈다. **그것이 끝난 뒤** 6번과 7번을 다시 하고 적재를 시작한다. 1월
1일자로 행정구역이 바뀌었다면 7번에서 드러난다. 정기 갱신이 월요일 04:00이고 정기 적재가 매월 2일인 것은 #1728을 배포하기
전의 일정이다. 배포하면 일요일 22:10과 매월 18일 10:20이 된다. 배포한 뒤 `mois_localdata_source_sync_weekly_schedule`이
켜져 있고 다음 회차가 일요일 22:10인지 확인한다. 꺼져 있으면 원본이 갱신되지 않는다.

켠 적재 일정의 첫 회차는 1월 18일 10:20이다. 그때 적재가 아직 돌고 있으면 건너뛴다. 끝났으면 바뀐 행만 싣는다.

### 적재 동안 원본을 다시 받지 않게 하기

적재는 며칠 걸리고 run은 최대 4시간마다 새로 시작한다. 새 run은 원본이 24시간보다 오래됐으면 적재하기 전에 전국 파일을 처음부터
다시 받는다. 2.5~3.3시간이 걸려 그 run은 거의 적재하지 못한다. 게다가 **42개 업종 가운데 하나만 받지 못해도 그 run은 실패하고,
이어 달리기 sensor는 실패한 run을 잇지 않는다.** 그래서 이번 적재에만 기한을 늘린다.

1. **1월 3일 22:10 원본 갱신이 성공으로 끝났는지 꼭 확인한다.** 업종 하나가 실패해도 앞서 받은 원본의 완료 표식이 남아 있어,
   그대로 시작하면 그 업종만 옛 행인 채로 적재된다. 실패한 업종이 있으면 "업종 하나가 실패했을 때"대로 채운 뒤 시작한다.
2. Dagster launchpad에서 `feature_place_mois_licenses_job`을 아래 run_config로 시작한다. 192시간이면 다음
   일요일 정기 갱신이 끝날 때까지 덮는다.

   ```yaml
   resources:
     mois_load_plan:
       config:
         source_max_age_hours: 192
   ```

3. **첫 run의 run_config에 192가 있는지 확인한다.** 빠졌으면 그 run을 멈추고 다시 띄운다. 이어 달리는 run은 첫 run의 값을
   물려받는다.
4. **되돌릴 것은 없다.** 정기 일정이 띄우는 run은 이 값을 쓰지 않아 다시 24시간이 된다. 손으로 다시 띄울 때는 적재가 끝나기
   전이면 같은 run_config를 주고, 끝난 뒤면 주지 않는다.

`KOR_TRAVEL_MAP_MOIS_SOURCE_SYNC_TTL_HOURS`를 늘려도 같지만, 그러려면 Dagster code-server 컨테이너가 이 env를 받아야 하고
바꿀 때마다 컨테이너를 다시 만들어야 한다. 지금 compose는 이 env를 API에만 준다. 정기 원본 갱신은 두 값과 상관없이 매주 돈다.

### 적재 뒤에 볼 값

적재 run마다 결과 metadata에 남는다. 이어 달린 run이 여럿이면 **마지막 `complete` run**의 값을 본다.

| 값 | 기대 | 다르면 |
|---|---|---|
| `mois_authority_rows_held` | 0 | 보류한 행이 있다. "기관 코드가 바뀌었을 때"대로 옮기거나 정하고 다시 돌린다. |
| `mois_authority_rows_superseded` | 3 이하 | 2026-12-23 파일로 세면 일부 업소뿐이다. 더 많으면 다른 장소가 섞였는지 본다. |
| `mois_rows_without_authority` | 비어 있음 | 12-23 파일에는 없었다. 원천 파일의 기관 코드 칸을 본다. |
| `mois_geo_sido_conflicts` | 정해진 값 없음 | 시도가 달라 버린 주소의 수다. 그 행은 좌표 없이 들어온다. run마다 센 값이라 모든 run을 더한다. 갑자기 크면 geo 자료를 본다. |

### 486이 멈추는 경우

486은 아래 넷 가운데 하나라도 있으면 아무것도 바꾸지 않고 실패한다. 앱을 멈추기 전에 읽기 전용으로 미리 본다. Dagster run이
0이어도 작업 표에 `queued`나 `running` 행이 남아 있을 수 있다.

<!-- preflight-486: 통합 시험이 이 조회를 그대로 실행한다 -->
```sql
WITH target AS MATERIALIZED (
    SELECT entity.provider_dataset_id AS dataset_id,
           entity.source_entity_id AS old_id,
           coalesce(btrim(record.raw_data ->> 'opn_authority_code'), '') AS authority
      FROM provider_sync.provider_datasets AS dataset
      JOIN provider_sync.source_entities AS entity USING (provider_dataset_id)
      LEFT JOIN provider_sync.source_entity_heads AS head USING (source_entity_key)
      LEFT JOIN provider_sync.source_records AS record
        ON record.source_record_key = head.current_source_record_key
     WHERE dataset.provider = 'python-mois-api'
       AND entity.source_entity_type = 'license_place'
       AND split_part(entity.source_entity_id, '::', 3) = ''
       AND split_part(entity.source_entity_id, '::', 1) NOT IN (
           'bakeries', 'general_restaurants', 'large_scale_retail_stores', 'lodgings',
           'public_baths', 'rest_cafes', 'rural_homestays')
), moved AS MATERIALIZED (
    SELECT dataset_id, old_id,
           split_part(old_id, '::', 1) || '::' || authority || '::' || split_part(old_id, '::', 2)
               AS new_id
      FROM target
), unfinished AS (
    SELECT job.job_id
      FROM ops.import_jobs AS job
      JOIN ops.import_job_datasets AS member USING (job_id)
      JOIN provider_sync.provider_datasets AS dataset USING (provider_dataset_id)
     WHERE job.status IN ('queued', 'running') AND dataset.provider = 'python-mois-api'
    UNION
    SELECT job.job_id
      FROM ops.feature_update_request_datasets AS member
      JOIN ops.feature_update_requests AS request USING (request_id)
      JOIN ops.import_jobs AS job ON job.job_id = request.job_id
      JOIN provider_sync.provider_datasets AS dataset
        ON dataset.provider_dataset_id = member.provider_dataset_id
     WHERE job.status IN ('queued', 'running') AND dataset.provider = 'python-mois-api'
)
SELECT '1 옮길 행' AS item, count(*) FROM target
UNION ALL
SELECT '2 끝나지 않은 인허가 작업', count(*) FROM unfinished
UNION ALL
SELECT '3 기관 코드가 비었거나 형식이 다른 행', count(*)
  FROM target WHERE authority !~ '^[0-9A-Za-z]+$'
UNION ALL
SELECT '4 새 식별값을 이미 쓰는 행', count(*)
  FROM moved
 WHERE EXISTS (
           SELECT 1 FROM provider_sync.source_entities AS taken
            WHERE taken.provider_dataset_id = moved.dataset_id
              AND taken.source_entity_type = 'license_place'
              AND taken.source_entity_id = moved.new_id)
    OR EXISTS (
           SELECT 1 FROM provider_sync.provider_feature_identities AS claim
            WHERE claim.provider_dataset_id = moved.dataset_id
              AND claim.natural_key = moved.new_id)
UNION ALL
SELECT '5 원천 항목이 없는 식별값', count(*)
  FROM provider_sync.provider_feature_identities AS claim
  JOIN provider_sync.provider_datasets AS dataset USING (provider_dataset_id)
 WHERE dataset.provider = 'python-mois-api'
   AND split_part(claim.natural_key, '::', 3) = ''
   AND split_part(claim.natural_key, '::', 1) NOT IN (
       'bakeries', 'general_restaurants', 'large_scale_retail_stores', 'lodgings',
       'public_baths', 'rest_cafes', 'rural_homestays')
   AND NOT EXISTS (
       SELECT 1 FROM target
        WHERE target.dataset_id = claim.provider_dataset_id AND target.old_id = claim.natural_key)
 ORDER BY 1;
```

### 원본의 행 수 확인

원본 갱신은 받은 전국 파일의 행 수가 직전보다 1%(최소 2행) 넘게 줄면 그 업종을 실패로 끝내고 직전 행을 남긴다. **새 형식으로
처음 받을 때는 견줄 직전 행이 없어, 잘린 파일도 성공으로 끝난다.** 그래서 적재 전에 2026년 12월 23일 파일의 행 수와 직접
견준다. 원본 SQLite DB를 읽기 전용(`?mode=ro`)으로 열어 돌린다. 컨테이너 안에서 여는 예시는
[mois-license-feature-etl.md](../etl/mois-license-feature-etl.md) §13.2에 있다.

<!-- baseline-20261223: 단위 시험이 이 조회를 그대로 실행한다 -->
```sql
WITH baseline(service_slug, expected) AS (VALUES
    ('amusement_facilities_other', 7352), ('auto_campgrounds', 985), ('bakeries', 71608),
    ('city_tour_businesses', 116), ('comprehensive_amusement_facilities', 82),
    ('comprehensive_resorts', 42), ('comprehensive_sports_facilities', 619),
    ('foreigner_city_homestays', 16005), ('foreigners_entertainment_restaurants', 678),
    ('general_amusement_facilities', 1843), ('general_campgrounds', 4957),
    ('general_restaurants', 2317514), ('golf_courses', 655), ('hanok_experience', 3275),
    ('horse_riding', 293), ('ice_rinks', 251), ('international_convention_facilities', 21),
    ('international_convention_planners', 2680), ('large_scale_retail_stores', 4209),
    ('lodgings', 59225), ('movie_theaters', 5251), ('museums_and_art_galleries', 1270),
    ('performance_halls', 2847), ('public_baths', 17946), ('registered_sports_facilities', 5),
    ('rest_cafes', 657209), ('rural_homestays', 56274), ('ski_resorts', 23), ('sledding', 526),
    ('special_resorts', 217), ('swimming_pools', 1909), ('tourism_businesses', 2676),
    ('tourist_accommodations', 4639), ('tourist_cruises', 96),
    ('tourist_entertainment_restaurants', 23), ('tourist_pensions', 1703),
    ('tourist_performance_halls', 29), ('tourist_railways', 26), ('tourist_restaurants', 536),
    ('tourist_theater_entertainment', 186), ('traditional_temples', 1907), ('yacht_marinas', 32)
)
SELECT baseline.service_slug, baseline.expected, log.status, log.fetched_count,
       (SELECT count(*) FROM mois_place_master AS place
         WHERE place.service_slug = baseline.service_slug) AS stored
  FROM baseline
  LEFT JOIN mois_batch_sync_log AS log
    ON log.service_slug = baseline.service_slug AND log.sync_kind = 'localdata_full'
 WHERE log.status IS NOT 'success'
    OR log.fetched_count IS NOT stored
    OR log.fetched_count < baseline.expected - max(2, baseline.expected / 100)
    OR log.fetched_count > baseline.expected + max(20, baseline.expected / 20)
 ORDER BY baseline.service_slug;
```

한 줄도 나오지 않아야 한다. 받은 수가 기준보다 1%(최소 2행) 넘게 적거나 5%(최소 20행) 넘게 많은 업종, 실패한 업종, 받은 수와
저장한 수가 다른 업종이 나온다. **나오면 적재를 시작하지 않는다.** 그 업종만 다시 받아 본다.

### 업종 하나가 실패했을 때

원본 갱신은 실패한 업종의 직전 행을 두고 나머지를 받은 뒤 실패로 끝난다. 완료 표식은 새로 써지지 않는다. 앞서 받은 표식이 기한
안이면 적재가 그 업종의 옛 행으로 시작되고, 없거나 기한이 지났으면 원본을 처음부터 다시 받는다. 둘 다 피하려면
실패한 업종만 지정해 `mois_localdata_source_sync`를 한 번 더 돌린다. 42개 업종이 모두 24시간
(`KOR_TRAVEL_MAP_MOIS_SOURCE_SYNC_TTL_HOURS`) 안에 성공했으면 이때 완료 표식이 써지고 적재가 그 원본을 쓴다.

```yaml
ops:
  sync_mois_localdata_source_db:
    config:
      service_slugs: ["golf_courses"]
```

`MoisRowCountDropError`는 파일이 직전보다 크게 줄었다는 뜻이다. 다시 받아도 같으면 원천 사이트에서 그 업종의 전체 수를
확인한다. 정말 줄어든 것이면 `max_shrink_ratio: 1.0`을 더해 받아들인다. 이 값은 업종을 지정했을 때만 쓸 수 있고 정기 일정은
쓰지 않는다.

## 되돌리기

DB 백업은 필요 없다. 486은 옛 값과 새 값을 `provider_sync.source_identity_moves`에 남기고, 내릴 때 이 기록을 거꾸로
따라간다.

1. 인허가 적재 일정, 이어 달리기 sensor, 원본 갱신 일정, **국가유산 수집 일정**을 멈추고 도는 run과 대기 중인 run이 0인
   것을 확인한다.
2. Dagster code-server와 API를 멈춘다. **지금 떠 있던 API 이미지로** 아래를 실행한다. 이전 이미지는 자신보다
   뒤에 나온 migration을 몰라 내리지 못한다. 실행 방법은 [provider-credentials.md](provider-credentials.md)
   §이전 이미지로 되돌리기와 같고 목적지만 다르다.

   ```bash
   alembic downgrade 485_forest_overlap_pause
   ```

3. 원본 DB 파일과 `-wal`, `-shm`, `.synced` 파일을 지운다. 옛 라이브러리는 새 형식의 파일을 쓰지 못한다.
4. 이전 이미지로 올린다. **인허가 적재는 멈춘 채로 둔다.** 옛 코드로 적재하면 다른 기관의 장소가 다시 덮인다.

- **국가유산 수집도 멈춘 채로 둔다.** 486과 함께 나간 코드가 북한 국가유산의 잘못된 좌표를 막는다. 이전 이미지로 수집하면 걷은
  좌표가 남한의 엉뚱한 곳에 다시 찍힌다.
- **487부터 489까지도 함께 내려간다.** 숲·산 자료의 등록이 다시 켜지고 갱신 정책은 꺼진 채로 만들어진다. 숲·산 일정은 켜지 않는다.
  486 이미지로만 돌아가면 목적지를 `486_mois_authority_identity`로 하고 여기 적힌 나머지는 하지 않는다.
- **옮긴 원천 항목이 지워졌으면 내릴 수 없다.** 기록에 있는 항목이 하나라도 없으면 아무것도 바꾸지 않고 실패한다. 지금은 인허가
  원천 항목을 지우는 작업이 없다. 위 4번의 둘째 조회가 0이면 내릴 수 있다.
- 다른 업체라고 확인해 둔 짝(`source_identity_distinctions`)은 내릴 때 지워진다. 다시 올린 뒤에는 새로 기록한다.

어디까지 돌아가는지는 새 버전으로 적재를 시작했는지에 달렸다.

| 시점 | 돌아가는 것 | 돌아가지 않는 것 |
|---|---|---|
| 적재 전 | 식별값이 모두 486 이전과 같아진다. 장소는 그대로다. | 없음 |
| 적재 뒤 | 486이 옮긴 장소는 옛 식별값으로 돌아간다. 번호와 그동안 갱신된 내용은 유지된다. | 새로 생긴 장소는 지워지지 않는다. 새 형식의 식별값으로 남아 지도와 검색에 나오지만 옛 코드가 갱신하지 못한다. |

다시 올리면 돌아갔던 장소가 새 식별값으로 옮겨지고, 남아 있던 장소는 그대로 이어서 쓴다. 되돌린 동안 옛 코드로 적재했다면
한 장소의 새 식별값을 두 행이 원할 수 있고, 그때 486은 아무것도 바꾸지 않고 실패한다.

## 기관 코드가 바뀌었을 때

행정구역이나 담당 부서가 개편되면 같은 장소가 새 기관 코드로 나온다. 그대로 적재하면 장소가 둘이 된다. 같은 업종, 관리번호,
이름인데 기관만 다른 행이 있으면 이렇게 본다.

| 적재된 옛 기관의 행 | 같은 장소로 보는 조건 | 결과 |
|---|---|---|
| 파일에 없음 | 인허가일자와 주소가 같다 | 옮길 장소 |
| 파일에 없음 | 둘 가운데 하나만 같거나 일자가 비었다 | 직접 정해야 하는 장소 |
| 파일에 폐업으로 남음 | 새 행이 영업 중이고 인허가일자와 주소가 같다 | 옮길 장소 |
| 파일에 폐업으로 남음 | 새 행이 영업 중이고 인허가일자는 같지만 주소가 다르다 | 직접 정해야 하는 장소 |
| 파일에 영업 중으로 남음 | 인허가일자와 주소가 같고, 새 행이 나중에 수정됐다 | 옮길 장소 |

주소는 시도와 시군구를 뺀 나머지를 견준다. 인허가일자만 같고 주소가 다르면 다른 도시의 업체일 수 있다. 옮기면 저장된 여행의
장소가 그 도시로 바뀌므로 스스로 옮기지 않는다.

관리번호와 이름만으로는 잇지 않는다. 이름이 흔한 사찰은 여러 기관에서 같은 번호를 쓴다. 두 행이 모두 파일에 있고 옛 기관의 행이
적재된 적이 없으면, 옛 기관의 행으로는 장소를 만들지 않는다.

적재는 멈추지 않는다. 옮기거나 정해야 하는 **새 행만 보류**하고 나머지를 끝까지 적재한 뒤, run을 실패로 끝내며 업종별 수와 짝을
남긴다. 그 run은 전체를 확인한 것으로 기록되지 않는다. 옮긴 뒤 적재를 다시 돌리면 보류한 행만 처리한다.

기관 코드가 비어 있는 행도 그 행만 건너뛰고 수를 남긴다. 업종마다 10행과 1% 가운데 큰 값을 넘거나 절반 이상이 비면
끝까지 적재한 뒤 run을 실패로 끝낸다. `ktmctl import mois`는
기관 코드가 바뀐 장소가 있으면 시작하지 않는다. bulk는 파일에 없는 장소를 내리기 때문에 기관 코드가 빈 행이 있어도 시작하지 않는다.

1. **모든 적재와 원본 갱신이 멈춘 것을 확인한다.** 옮기는 동안 모든 원천이 함께 쓰는 표를 잠근다. 다른 적재가 돌면 5초 안에
   잠금을 못 얻어 실패하거나, 그 적재가 기다린다.
2. Dagster code-server 컨테이너에서 목록을 본다. 읽기만 한다.

   ```bash
   ktmctl mois-authority-changes "$KOR_TRAVEL_MAP_MOIS_SOURCE_DB_PATH"
   ```

   한 줄에 옛 식별값, 새 식별값, 이름, 옛 주소, 새 주소가 나온다. 옛 기관 코드에서 새 기관 코드로 바뀐 것이 실제 개편과 맞는지 본다.
3. "직접 정해야 함"으로 나온 짝은 두 주소를 보고 정한다. 같은 장소면 다음 명령에 `--pair 옛값=새값`을, 다른 업체면
   `--distinct 옛값=새값`을 더한다. 적재된 적이 없는 옛 식별값은 받지 않는다.
   건너뛴 옛 기관의 행(`mois_authority_rows_superseded`)이 다른 업체라면, 적재된 것은 새 기관의 행이므로 순서를 바꿔
   `--distinct 새값=옛값`으로 적는다. 자동으로 찾은 짝이 틀렸을 때도 `--distinct`를 쓴다. 기록해 두면 다음부터 묻지 않는다.
4. 같은 명령에 `--apply`를 붙여 옮긴다. 장소 번호는 바뀌지 않고, 옮긴 기록이 남아 되돌릴 수 있다.
5. 2번을 다시 돌려 0곳인 것을 확인하고 적재를 다시 시작한다.

**기관과 상호가 함께 바뀐 장소는 찾지 못한다.** 그런 장소는 새 장소로 들어오고 옛 장소가 갱신되지 않은 채 남는다. 한 번
들어온 뒤에는 `--pair`로 옮길 수 없다. 새 식별값을 이미 새 장소가 쓰기 때문이다. 그래서 개편이 있었다면 **적재 전에**
2번 목록에서 "파일에 없음"으로 나온 장소를 확인하고, 짝이 있으면 `--pair`로 옮긴다.

다른 시도로 옮겨 간 지역에는 옛 기관과 새 기관의 행이 모두 영업 중으로 남은 업소가 일부 있다(2026-12-23). 위 규칙으로 새 기관의
행만 쓴다. 이미 옛 기관의 행으로 적재된 곳은 2번 목록에 나온다.
