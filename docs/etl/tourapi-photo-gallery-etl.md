# TourAPI 관광사진 → 장소 이미지 보강 (ADR-130 관광사진)

> 결정: [ADR-130](../adr/130-tourapi-extra-services.md) 결정 1~9. 이 문서는 운영 절차·코드 위치만 둔다.

## 무엇을 하는가

한국관광공사 관광사진 갤러리(`PhotoGalleryService1`, 공공데이터포털 15101914, 공공누리 제1유형)의 제목별 대표
사진을 공개 place에 매칭해 `feature.place_gallery_images`(migration 462)를 통째로 바꾼다. Feature·원천 소유
`visitor_info`는 건드리지 않는다. 공개 `GET /v1/features/{id}`가 읽을 때 `visitor_info.images` **뒤에** 잇는다.

| 단계 | 코드 |
|---|---|
| 목록 받기(`galleryList1`, 제목순 `arrange=B`, 1,000행 페이지, run 상한 12쪽) | `dagster/provider_fetchers.py` `fetch_tourapi_photo_gallery_rows` |
| 원문 행 → 사진 | `providers/tourapi_photo_gallery.py` `gallery_photos_from_rows` |
| 후보 찾기(제목 접기 키 = 이름 접기 키, 공개 place) | `infra/place_gallery_repo.py` `gallery_title_candidates` |
| 매칭(`gallery-title-region-v1`) | `core/gallery_match.py` `match_gallery_photos` |
| 표 교체(한 transaction, advisory lock) | `infra/place_gallery_repo.py` `replace_place_gallery_images` |
| 공개 투영·ETag | `api/routers/features.py` `_visitor_info_with_gallery`·`_gallery_digest` |
| asset·job·schedule | `dagster/tourapi_photo_gallery.py` (`tourapi_photo_gallery_images_job`, 월 06:15 KST, 기본 STOPPED) |

## 매칭 규칙 `gallery-title-region-v1` (모호하면 담지 않음)

1. 갤러리 제목 접기 키(검색과 같은 SQL: NFC·공백 제거·소문자·끝 괄호 제거) = 공개 place 이름 접기 키.
2. 촬영장소(`galPhotographyLocation`)에 시도가 있고 place 주소 시도와 같다. 시군구가 있으면 그것도 같다("수원시"는
   "수원시 팔달구"와 맞는다). place 주소 필드끼리 시도가 어긋나면 판정하지 않는다.
3. 지역이 맞는 후보가 하나 — 여럿이면 모든 쌍이 300 m 안일 때만 전부에 붙인다(원천별로 따로 실린 같은 장소).
4. 키워드에 인물 낱말(`인물`·`사람`·`모델`·`남성`·`여성`·`어린이`·`아이`·`가족`·`연인`·`커플`)이 없다.
5. place마다 최대 5장(촬영월 최신순, 같은 URL 한 번).

근거는 행마다 `match_evidence`(원문 행 전체 `raw`, 접기 키, 파싱한 시도·시군구, 이름 후보 수·지역 후보 수·후보 간
최대 거리, 붙인 feature id 목록).

## 한도·kill switch

- 하루 상한 `KOR_TRAVEL_MAP_TOURAPI_PHOTO_GALLERY_DAILY_BUDGET`(기본 900). 호출 직전마다 Dagster instance KV 장부
  `kor_travel_map/tourapi_detail_calls/photo_gallery/<KST 날짜>`에 1건 예약. run 한 번 = 7호출(2026-11-29 6,115건).
- `KOR_TRAVEL_MAP_TOURAPI_PHOTO_GALLERY_ENABLED=false`면 원천을 부르지 않고 실패(표 그대로).
- 목록 불완전(페이지마다 totalCount가 다름·고유 id 수 ≠ 선언 수·run 상한 초과)·장부 소진·0건이면 표를 바꾸지 않고 실패.

## 배포 뒤 실행

1. 회전(이미지 배포) 때 alembic `462_place_gallery_images`가 적용된다(표만 만든다 — 비어 있으면 공개 응답은 종전과 같다).
2. Dagster UI에서 `tourapi_photo_gallery_images_job`을 한 번 수동 실행 → run metadata의 `matched_photos`·
   `matched_features`·`skipped_*`를 본다.
3. 표본 확인(읽기 전용): `SELECT title, photography_location, match_evidence->>'candidates_in_region' FROM
   feature.place_gallery_images ORDER BY refreshed_at DESC LIMIT 20` + 해당 place 상세의 `visitor_info.images`.
4. 오매칭이 보이면 kill switch를 끄고 `DELETE FROM feature.place_gallery_images`(표 비우기 = 공개 응답 원복).
5. 괜찮으면 `tourapi_photo_gallery_images_weekly_schedule`을 켠다.
