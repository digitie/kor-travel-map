# 공영주차장을 저장된 장소와 대조해 싣기 — 반영, 첫 적재, 되돌리기

전국주차장 표준데이터의 관리번호는 기관끼리 겹치고, 기관이 번호를 다시 매기기도 한다. 번호로 장소를 정하던 동안 두 가지가
일어났다. 2026년 12월 파일 19,697행으로 센 값이다.

- 번호가 겹치는 1,124행이 버려졌다. 그 가운데 다른 시설이 섞여 있었다.
- 내용이 다른 시설로 바뀐 장소가 있다.

이제 적재할 때마다 파일의 행을 저장된 장소와 대조한다. 규칙은 `src/kortravelmap/core/parking_match.py`의 모듈 설명이
정본이다. **이미 있는 장소의 번호(`feature_id`)와 식별값은 바뀌지 않는다.** DB migration은 없다. 내용이 바뀌었던 장소는
지금 저장된 시설로 둔다.

## 반영 순서

1. **주차장 일정을 끈다.** Dagster 화면에서 `feature_place_standard_parking_lots_monthly_schedule`을 stop한다. 배포
   전에는 매월 4일 04:45에 돈다. 옛 코드로 적재하면 장소의 내용이 또 다른 시설로 바뀔 수 있다. reset은 쓰지 않는다. 코드 기본값이 켜짐이다.
2. 배포 직전에 아래 "저장된 여행 세기"를 한다. 0이면 다음으로 간다.
3. 배포한다.
4. **주차장 적재를 직접 한 번 돌린다.** `feature_place_standard_parking_lots_job`을 launchpad에서 시작한다. 정기 적재에
   맡기면 다음 달 6일까지 결과를 볼 수 없다.
5. 아래 "적재 결과 보기"를 한다.
6. 첫 적재 결과가 맞으면 일정을 start로 다시 켠다. reset은 쓰지 않는다. 끈 채로 두면 주차장이 더는 갱신되지 않는다.

## 저장된 여행 세기

내용이 다른 시설로 바뀐 장소를 저장한 여행이 있는지 본다. 두 DB 모두 읽기 전용이다.

Map DB에서 이름과 주소가 함께 바뀌고 약 500m 넘게 옮겨 간 장소와 마지막으로 바뀐 시각을 뽑아 `moved.txt`에 둔다
(`psql -XAt -F ' '`).

```sql
BEGIN READ ONLY;
SET LOCAL statement_timeout = '10s';
WITH version AS (
    SELECT record.source_entity_key, record.imported_at,
           regexp_replace(record.raw_data ->> 'prkplce_nm', '\s', '', 'g') AS name,
           regexp_replace(coalesce(nullif(record.raw_data ->> 'rdnmadr', ''),
                                   record.raw_data ->> 'lnmadr'), '\s', '', 'g') AS address,
           (record.raw_data ->> 'latitude')::float8 AS lat,
           (record.raw_data ->> 'longitude')::float8 AS lon
      FROM provider_sync.provider_datasets AS dataset
      JOIN provider_sync.source_entities AS entity USING (provider_dataset_id)
      JOIN provider_sync.source_records AS record USING (source_entity_key)
     WHERE dataset.dataset_key = 'datagokr_parking_lots'
), change AS (
    SELECT source_entity_key, imported_at,
           name <> lag(name) OVER history AND address <> lag(address) OVER history
           AND (abs(lat - lag(lat) OVER history) > 0.005
                OR abs(lon - lag(lon) OVER history) > 0.005) AS moved
      FROM version
    WINDOW history AS (PARTITION BY source_entity_key ORDER BY imported_at)
)
SELECT link.feature_id, to_char(max(change.imported_at) AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')
  FROM change JOIN provider_sync.source_links AS link USING (source_entity_key)
 WHERE change.moved
 GROUP BY link.feature_id;
ROLLBACK;
```

PinVi DB에서 그 장소를 저장한 수와, 바뀌기 전에 저장한 수를 센다. 여행이나 사람을 알아볼 값은 뽑지 않는다.

```bash
psql -XAt -v ids="$(cut -d' ' -f1 moved.txt | paste -sd,)" -v times="$(cut -d' ' -f2 moved.txt | paste -sd,)" <<'SQL'
BEGIN READ ONLY;
SET LOCAL statement_timeout = '10s';
SELECT count(*) AS saved, count(*) FILTER (WHERE poi.created_at < moved.at) AS saved_before_change
  FROM unnest(string_to_array(:'ids', ','), string_to_array(:'times', ',')::timestamptz[]) AS moved(id, at)
  JOIN app.trip_day_pois AS poi ON coalesce(poi.feature_uuid::text, poi.feature_id) = moved.id;
ROLLBACK;
SQL
```

첫째 수가 0이 아니면 배포를 멈춘다. 저장 당시의 이름과 좌표는 `feature_snapshot`에, Map의 옛 내용은 `source_records`에
남아 있어 어느 시설을 저장했는지 알 수 있다. 그 장소만 저장 당시의 시설에 맞출지 정한 뒤 배포한다.

## 적재 결과 보기

값은 run 결과 metadata에 있다. 모의한 기대값은 배포 담당이 따로 갖고 있다.

| 값 | 뜻 |
|---|---|
| `parking_rows` | 파일의 행. 아래 여섯 가지로 모두 나뉜다. |
| `parking_matched_same` | 기관, 번호, 이름이 같은 곳 |
| `parking_matched_renumbered`, `_institution`, `_renamed` | 번호, 기관 코드, 이름이 바뀌었지만 같은 곳 |
| `parking_merged` | 두 기관이 올린 같은 시설이라 하나로 실은 행 |
| `parking_new` | 새로 생긴 장소. 두 번째 적재부터는 실제로 늘어난 만큼만 나온다. |
| `parking_held` | 어느 장소인지 정하지 못해 싣지 않은 행. 저장된 장소는 그대로다. |
| `parking_absent` | 저장돼 있지만 파일에 없는 장소. 숨기지 않는다(`T-PARKING-ABSENT`). |

- **첫 적재에서 `parking_merged`를 본다.** 기대값보다 뚜렷이 많으면 다른 시설을 합쳤을 수 있다. 두 기관의 행은 번호와
  이름이 같고 1km 안일 때 합치며, 100m를 넘으면 주소가 분명히 다른 행은 합치지 않는다. 주소가 분명히 다르다는 것은
  시군구나 지번, 도로명 건물번호를 견줘 다른 것이다.
- **보류한 행이 있으면** `parking_held_entity_ids`의 장소를 관리 화면에서 본다. 같은 이름의 주차장이 가까이 여럿이고 번호가
  함께 바뀐 경우다. 원천이 바뀌면 다음 적재에서 풀린다.
- **합친 시설을 한 기관이 다시 매기면** 두 기관의 번호가 달라져 다른 기관의 행이 새 장소로 생긴다. 같은 자리에 같은 이름이 둘
  보이면 이 경우다.

### "주차장을 하나도 싣지 않았다"로 실패했을 때

아래 둘 가운데 하나다. 다시 돌려도 같다. 아무것도 쓰지 않은 상태다.

| 실패한 이유 | 볼 것 |
|---|---|
| 새 장소가 저장된 장소의 5%를 넘음 | `parking_recent_unmatched`가 작으면 원천이 늘어난 것이다. **첫 적재에서 나올 수 있다.** 번호가 겹쳐 빠졌던 곳에 그동안 늘어난 곳이 더해진다. 11월에서 12월 사이에는 약 720곳이 늘었다. |
| 직전에 있던 장소의 5% 넘게 짝을 잃음 | 파일이 잘렸거나 기관 코드 체계가 바뀌었다. 원인을 알기 전에는 넘기지 않는다. |

원천이 정말 바뀐 것을 확인했으면 launchpad에서 run tag `kor_travel_map.allow_parking_match_change=true`를 붙여 그 run만
넘긴다.

## 되돌리기

1. **주차장 일정을 끄고 도는 run이 없는지 본다.**
2. 이전 이미지로 바꾼다. 이 변경은 DB를 바꾸지 않으므로 내릴 migration이 없다. 함께 나간 다른 변경의 migration은 그 문서를
   따른다.
3. **이전 이미지로는 주차장을 싣지 않는다.** 번호로 다시 덮고, 새로 생긴 장소를 번호로 한 번 더 만든다.

새로 생긴 장소는 실제로 있는 주차장이라 그대로 둔다. 다시 올리면 이어서 갱신된다. 기존 장소의 이전 내용은 `source_records`에
남아 있다.
