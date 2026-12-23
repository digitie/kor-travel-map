# khoa-beach-info-etl.md — KHOA 해수욕장정보 → place ETL

본 문서는 **해양수산부** 해수욕장정보(data.go.kr 15058519 — 클라이언트는 `python-khoa-api`에 있어
dataset 이름이 `khoa_*`다, ADR-129 결정 1)를 `place` feature로 적재하는 ETL이다.

> 해수욕장 안내 설계의 원문(종전 ADR-129)은 [mof-beach-visitor-info.md](mof-beach-visitor-info.md)에 2026-12-01 기준 기록으로
> 있다 — 이 문서의 `ADR-129 결정 N`은 그 원문의 번호다. 규칙·스펙의 현행 정본은 이 문서이고, 바꿀 때는 이 문서를 고친다.

## 1. 문서 정보

| 항목 | 값 |
|------|----|
| provider | `python-khoa-api` |
| dataset_key | `khoa_beaches` (`providers/khoa.py:64` `DATASET_KEY_BEACHES`) — feature_id / source_record_key에 박힘 |
| Feature.kind | `place` |
| source_entity_type | `beach` |
| 상세 테이블 | `feature_places` |
| 코드 entrypoint | `kortravelmap.providers.khoa`, `kortravelmap.beaches` |
| 갱신 주기 | 월 1회(schedule `feature_place_khoa_beaches_monthly_schedule`, 매월 9일 03:30 KST) |
| data.go.kr | `15058519` (제공 해양수산부 해양환경정책과, 이용허락범위 제한 없음) |
| endpoint | `https://apis.data.go.kr/1192000/service/OceansBeachInfoService1/getOceansBeachInfo1` |

## 2. 범위 / 책임

- `python-khoa-api`: REST 호출, typed model (`OceanBeachInfo`), pagination.
- `kor-travel-map`: typed model → `Feature(kind=place)` + `PlaceDetail`,
  이미지 → RustFS.
- kor-travel-map Dagster: schedule.

## 3. dataset 매핑

| 항목 | 값 |
|------|----|
| natural key | `원천 정점명::시도::구군` 조합 (ADR-009 `::`) — 표시 이름 접미사와 무관 |
| Feature.name | `beach_display_name(정점명)` — "경포" → "경포해수욕장". "해수욕장"이 있거나 해변·비치·beach로 끝나면 그대로, 끝 괄호 앞에 접미(ADR-129 결정 4) |
| FeatureKind | `place` |
| category | **`01050100`** `TOURISM_NATURE_BEACH` (`providers/khoa.py` `BEACH_CATEGORY`, DA-D-07) — Tier path: 관광 > 자연명소 > 해수욕장 |
| place_kind | `beach` |
| marker_icon | `beach` |
| marker_color | `P-07` (하늘색) |

> **category 코드 (DA-D-07 확정, 2026-06-16)**: 전용 해수욕장 코드
> `01050100 TOURISM_NATURE_BEACH`로 정렬했다(코드 `providers/khoa.py` `BEACH_CATEGORY`).
> 이전 `01020300 TOURISM_NATURAL_LANDSCAPE_COAST_ISLAND`(해안/섬 일반)은 오분류였다.
> 둘 다 maki `beach`라 마커는 무변. category가 `feature_id`에 박히므로 재import 시
> 1회 re-key된다(F-01 결정성 후속과 별개).

## 4. 필드 매핑

ADR-129(2026-11-29)부터. live 행 키는 snake_case(`sido_nm`·`sta_nm`·`beach_wid` …)이고 provider DTO가 둘 다 받는다.
`visitor_info` = `facility_info["visitor_info"]`(`source="mof_beach"`, `attribution="해양수산부"`).

| provider 필드 (DTO) | 저장 위치 |
|--------------|--------------|
| `sidoNm`/`gugunNm` (`sido_name`/`gugun_name`) | 주소 fallback(`admin`·`sido_name`·`sigungu_name`) + natural key |
| `staNm` (`name`) | natural key(원문) · `Feature.name`(표시 이름, 접미사) |
| `lat`, `lon` | `Feature.coord` (WGS84). 없으면 좌표·bjd 없음 |
| `beachWid` (`beach_width_m`) | `visitor_info.beach.width_m` — 미터(포털 명세 "해변폭(m)"), 0 이하·100 km 초과 → 없음 |
| `beachLen` (`beach_length_m`) | `visitor_info.beach.length_m` — 미터(포털 명세 "해변총연장(m)"), 같은 거르기 |
| `beachKnd` 특징 (`beach_kind`) | `visitor_info.beach.characteristics` + `facility_info["beach_kind"]`(종전) |
| `linkAddr` (`link_url`) | `visitor_info.beach.related_site_url` (http(s)만 — "없음"은 버림). `urls.homepage` 아님 |
| `linkNm` (`link_name`) | `visitor_info.beach.related_site_name` (URL이 있을 때만) |
| `linkTel` 비상연락처 (`emergency_contact`) | `visitor_info.beach.emergency_contact` (보건지소 번호 — `phones` 아님) |
| `beachImg` (`image_url`) | `facility_info["image_url"]`(종전). 공공누리 유형 미상이라 `visitor_info.images` 아님 |
| 위 값 | `source_records.raw_data`(모델 필드 이름, 새 키는 값 있을 때만) + 변환 판 `map_projection`(`mof-beach-v1` — 모든 행 hash를 한 번 바꿔 표시 이름을 반영) |

개장기간(개장일·폐장일) 필드는 원천에 없다. 특징·사이트 이름·비상연락처의 "없음"·"미상"은 값으로 싣지 않는다(raw에는 원문).
공개 해수욕장 view는 대표 원천이 해양수산부면 raw를 다시 읽지 않는다 — raw의 "없음"·0이 되살아나지 않게(ADR-129 결정 5).

변환 판(`BEACH_PROJECTION_VERSION`)은 `tests/unit/test_providers_khoa.py`의 지문 표가 강제한다: 같은 원천 값에서 변환
결과(Feature·raw)가 바뀌면 시험이 실패하고, 판을 올리고 새 지문 줄을 더해야 통과한다(ADR-129 결정 3).

표시 이름 접미("해수욕장")는 시도와 무관하다. 원천 `sido_name`은 약칭("강원")이고 "해변"/"해수욕장" 구분이 없으며,
강원 현지 표기는 "해변"·"해수욕장"이 섞여 있어(prod 2026-11-30 최근접 TourAPI 이름 64:20) 시도별 규칙을 두지 않는다
(ADR-129 결정 4 근거).

## 5. 주소·좌표

- 좌표: WGS84 그대로 `Coordinate(lon=..., lat=...)`.
- 주소: 기본 `Address(display_address=f"{sidoNm} {gugunNm}")` — 시도/구군 한글만.
- reverse geocoder 권장 — 정확한 `legal_dong_code` + `road_name_code` 보강.

> **feature_id 안정성 caveat (F-01)**: KHOA 원본은 source-native 행정코드를 주지
> 않아 `bjd_code`가 reverse-geocode로 산출된다. feature_id가 이 `bjd_code`를
> 포함하므로 결과적으로 **geocoder 의존적**이다 — geocoder 버전/응답이 바뀌면 동일
> 정점의 feature_id가 흔들릴 수 있다. 상세는
> `full-consistency-audit-2026-06-16.md` F-01 참조.

## 6. 파일 (RustFS)

```python
def khoa_beach_to_file_sources(item, *, feature_id, source_record_key):
    if not item.beach_img or not item.beach_img.startswith(("http://", "https://")):
        return []                            # 상대 경로/파일명만은 payload만
    return [FeatureFileSource(
        feature_id=feature_id, source_url=item.beach_img,
        role="primary", display_order=0, file_type="image",
        provider="python-khoa-api",
        dataset_key="khoa_beaches",          # providers/khoa.py:64 DATASET_KEY_BEACHES
        source_record_key=source_record_key,
    )]
```

## 7. DB 적재

provider 변환 entrypoint은 `providers/khoa.py`의 `beaches_to_bundles`이고,
적재 orchestration은 Dagster asset `feature_place_khoa_beaches`
(`run_feature_place_khoa_beaches`)가 맡는다.

```python
from kortravelmap.providers.khoa import beaches_to_bundles

# OceanBeachInfo items → list[FeatureBundle] (place, category 01050100)
bundles = await beaches_to_bundles(
    items,
    fetched_at=fetched_at,
    reverse_geocoder=reverse_geocoder,
)
```

Dagster 측 적재(`packages/kor-travel-map-dagster/.../assets.py`):

```python
async def run_feature_place_khoa_beaches(context):
    records = await _record_list(context, "khoa_beaches")
    bundles = await beaches_to_bundles(
        records,
        fetched_at=await _fetched_at(context),
        reverse_geocoder=_reverse_geocoder(context),
    )
    # 가드(7.1) 뒤 한 transaction으로 적재·부재 은퇴·봉인
    return await _load(
        context,
        provider=KHOA_PROVIDER_NAME,
        dataset_key=DATASET_KEY_BEACHES,
        bundles=bundles,
        authoritative_snapshot_complete=True,
        source_entity_type="beach",
        retire_absent_from_snapshot=True,
        geo_applied=GeoApplied(reverse=True, geocode=False),
    )
```

전국 시도 (`SIDO_NM` 17종)를 순회하며 각 시도별 page 끝까지. 페이지당 `numOfRows` 100.

### 7.1 부재 은퇴와 가드 (T-MOF-BEACH-129 후속, 2026-12-04)

해수욕장정보는 해수욕장법 지정 해수욕장 **목록**이다 — 목록에서 빠진 곳(지정 해제·명칭 변경)은 내린다. 종전 적재는
스트리밍 적재라 부재 은퇴가 없었고, prod에서 10-22 뒤 원천에서 빠진 2곳(`구름포::충남::태안군`,
`송지호오토캠핑장::강원::고성군`)이 옛 이름(접미사 없음)·`visitor_info.beach` 없이 활성으로 남았다(2026-12-04 실측:
활성 entity 275, 마지막 run 관측 273). 이제 snapshot 전량(약 300행)을 한 transaction으로
`load_authoritative_feature_snapshot(retire_absent_from_snapshot=True, source_entity_type="beach")`로 적재한다. 순서가 가드다.

1. **완전성(fetcher)** — 시도마다 raw `totalCount` 선언과 받은 행을 맞춘다. 행을 받았는데 선언이 없거나, 받은 행이 선언보다
   적거나, 페이지마다 선언이 다르면 `KhoaBeachSnapshotIncomplete`(적재·은퇴 없음, 공용 페이지네이터는 경고만 낸다). 행도
   선언도 없는 시도는 경고만 — 시도 통째 부재는 4가 잡는다.
2. **0행·변환 0건** → 실패(재시도 없음).
3. **하한** — 변환 결과가 `KHOA_BEACH_SNAPSHOT_FLOOR`(200) 밑이면 실패(첫 적재 포함). 정말 줄었으면 하한을 PR로 낮춘다.
4. **부재 가드**(ADR-132 `guard_snapshot_retirement` 재사용, 묶음 = 시도 `sido_name`) — 직전 활성 entity 대비 부재 비율이
   `KOR_TRAVEL_MAP_KHOA_BEACH_RETIRE_MAX_ABSENT_RATIO`(기본 0.10)를 넘거나, 활성 해수욕장이 있던 시도가(한 곳뿐이어도)
   통째로 빠지면 은퇴·적재 없이 실패(재시도 없음). 이미 철회된 원천(병합 Feature에 연결만 남은 것)은 직전 활성에 세지 않는다
   — 세면 같은 부재가 run마다 비율에 쌓인다. 원천이 정말 줄었음을 확인한 run 한 번만 env를 올린다(1.0이면 두 검사 모두 끔,
   ADR-132와 같은 env 방식 — 컨테이너 env라 남으므로 기본보다 높으면 run마다 경고한다).
5. **은퇴** — 기존 경로(`retire_features_absent_from_snapshot`): 부재 entity를 철회(`withdrawn_at`)로 기록하고, 다른 살아
   있는 primary가 없는 Feature만 retired·suppressed로 내린다. TourAPI와 병합된 해수욕장은 Feature가 남고 해양수산부
   원천만 철회된다(ADR-133 — 대표가 살아 있는 원천으로 바뀌어 다시 투영된다). 원천에 돌아오면 철회가 풀린다.

**배포(2026-12-04 기준).** schedule은 월간(지금은 `30 3 9 * *` KST)이라 기다리지 않는다 — 배포 뒤 `feature_place_khoa_beaches_job`을
수동으로 한 번(KST 05:45~07:00 밖, #1626 전). prod 실측(2026-12-04): 활성 entity 275, 12-03 run 관측 273 — 기대는 위 두 곳만
철회·은퇴, 공개 해수욕장 275 → 273. 확인 질의: 두 곳의 `source_entities.withdrawn_at`·연결 Feature `lifecycle_state`, 활성 entity
수. 묶음 순서: #1625 + 수동 run → #1627 → #1617 → #1626 → PinVi 재vendor + T-WIKIPEDIA ⑤ → 해수욕장 병합 보류 해제.

replay(원천을 관측하지 않은 run)는 3·4를 건너뛰고 은퇴·봉인·sync 성공 기록을 하지 않는다. 가드 값은 asset metadata
(`retire_guard_*`)에 남는다. 공개 해수욕장 목록 소속이 "해양수산부 원천 primary 연결·철회 안 됨"이 되면(#1617) 은퇴·철회된
곳은 목록에서도 빠진다.

## 8. MOIS 충돌 정책

MOIS 인허가에 같은 위치 / 명칭 해수욕장이 있는 경우:
- MOIS: 영업/시설 정보 우선
- KHOA: 공식 위치/특성/이미지 우선
- 두 feature를 `sibling_group_id`로 묶고 dedup_review_queue에 후보로.

자세한 dedup 패턴은 ADR-016 + `docs/architecture/data-model.md` §9.2.

## 9. Dagster

| 항목 | 값 |
|------|----|
| asset 이름 | `feature_place_khoa_beaches` |
| JOB_SPEC | `kortravelmap.providers.khoa.JOB_SPEC` (beach) |
| cron | `30 3 9 * *` KST (매월 9일 — 해수욕장 신규/변경 드뭄). 켜고 끄기는 Dagster schedule 토글(별도 env 없음) |
| group | `features_place` |
| ConcurrencyConfig | `khoa_api: max_concurrent=1` |

KHOA coastal notice 계획은 C03에서 근거 event source 부재로 폐기했다. 이 asset은
해수욕장 place만 소유한다.

## 10. 검증

### 10.1 fixture (≥ 3)

- `oceans_beach_info_donghae.json` — 정상 (강원도 동해안 5건, 이미지 있음)
- `oceans_beach_info_no_image.json` — `beachImg` 빈 값
- `oceans_beach_info_no_phone.json` — `linkTel` 없음
- `oceans_beach_info_empty_sido.json` — 빈 시도 (페이지 0)
- `oceans_beach_info_relative_image_path.json` — 상대 경로 (skip 확인)

### 10.2 통합 테스트

- 17 시도 모두 page 1까지 수집 → seed 데이터로 적재.
- 이미지 PUT → MinIO testcontainer.
- 같은 station 적재 2회 → idempotent.

## 11. 후속

- 해수욕장별 marine 지수 (수온, 파고, 적조) — `weather-feature-normalization.md`의
  `beach_marine` weather_domain.
- 해수욕장 운영기간 (개장일/폐장일) → `feature_special_days`로 비개장일 표시.
- 해수욕장 안전 공지는 authoritative event source가 새로 확인될 때 별도 제품 결정으로
  재진입한다. 해양 지수·관측값의 임의 threshold로 공지를 합성하지 않는다.
