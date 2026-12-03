# place 방문 안내(`PlaceVisitorInfo`) — 설계 문서

> 이 문서는 **ADR-126**의 세부 설계다. 결정과 상태는 [ADR-126](../adr/126-place-visitor-info.md)이 정본이고, 아래의 번호 붙은 결정(`결정 N`·`§N`)도 ADR-126과 같은 효력을 가진다. 근거·대안의 전문과 세부 스펙·구현 기록은 이 문서가 정본이다.
> 아래 본문은 ADR에 있던 원문을 그대로 옮긴 것이며(2026-12-01), `결정 N`·`§N` 번호와 절 제목은 ADR 시절 그대로다 — 코드·문서의 `ADR-126 결정 N`·`ADR-126 §N` 인용은 이 문서의 같은 번호를 가리킨다.
> 본문의 상태 줄은 옮긴 날 기준 기록이다.
> 원 제목: place 방문 안내는 typed `PlaceVisitorInfo` 하나로 모으고, TourAPI 상세는 오퍼레이션별 예산으로 점진 백필한다

- 상태: proposed (2026-11-27, 구현 PR과 함께. 배포 뒤 첫 백필 run의 op별 수신 수·채움률을 실측하면 accepted)
- 날짜: 2026-11-27 (개정 2026-11-29 — 잘림·override·신선도, 공공누리 0·2·4, 결정 5 국가유산 유형 미확인 이미지; 개정 2026-11-30 — TourAPI 반려동물 op 제거)
- 결정자: Claude(설계·구현), 소유자 승인("권장안 대로" — 상세 콘텐츠 소스 조사 보고서 §5의 3·4·5순위)
- 관계: ADR-018(자유 dict 금지)을 `facility_info` 안의 방문 안내까지 넓힌다. ADR-006(provider public client 직접
  사용)·ADR-044(provider 로컬 우선)를 그대로 따른다. migration 없음(2026-11-29 잘림·override 개정은 `460` — 아래 개정 절. 국가유산 이미지 개정은 migration 없음).

## 컨텍스트

- PinVi 상세 카드에 이용시간·휴무·주차·요금·이미지·무장애·반려동물이 없다. 원천은 이미 있다.
  - TourAPI(KorService2) `detailIntro2`(유형마다 접미사가 다른 이용시간·휴무·주차·요금 필드), `detailImage2`(추가
    이미지 + 공공누리 유형 `cpyrhtDivCd`), `detailPetTour2`(반려동물), 무장애 `KorWithService2/detailWithTour2`.
    `python-visitkorea-api`가 전부 감싼다(핀 `151ef90` → 2026-11-29 `372b507`: `detailImage2`가 v2에서 제거된
    `subImageYN`을 보내 전량 `resultCode=10`이던 것을 고친 판, python-visitkorea-api#24).
  - 국가유산청 `SearchKindOpenapiDt`의 설명문 `content` — Map은 이미 이 상세를 건마다 부르면서 `content`를 버렸다.
  - 박물관·미술관 표준데이터의 관람시간·휴관·관람료·소개·교통, 휴양림 표준데이터의 입장료·주요시설·수용인원·숙박 —
    변환기가 버렸다.
- TourAPI 개발계정 한도는 **오퍼레이션마다** 하루 1,000이다. 관광지·문화시설·레포츠는 약 1만 8천 건이다.
- `PlaceDetail.facility_info`는 provider별 자유 dict다. 새 필드를 거기에 흩으면 원천마다 이름이 갈라지고(ADR-018이
  막으려던 것), 새 DB 컬럼을 만들면 DB 쪽 protocol 함수(`_425`~`_431` 등) 전부를 바꿔야 한다.

## 결정

1. **typed 모델 하나.** `kortravelmap.dto.PlaceVisitorInfo`(`extra="forbid"`)가 원천 무관 방문 안내다 —
   `description`·`usage_hours`·`rest_days`·`parking`·`fee_text`·`fees[]`·`discount`·`reservation`·`inquiry`·
   `transport`·`facilities`·`capacity`·`accommodation_available`·`pet_note`·`parking_fee`·`images[]`·`accessibility[]`·
   `pet_policy`, 그리고 `source`·`attribution`·`reference_date`. 소비자는 모르는 enum 값·필드를 무시한다
   (원천이 늘면 값이 더해진다). 배지는 원문을 해석하지 않고 `accessibility`가 비지 않음·`pet_policy` 있음으로
   판단한다. "없음"은 자리표시로 지우지 않는다(휴무 "없음"·주차 "없음"은 뜻이 있다).
   **(개정 2026-11-30: `pet_policy`·`PetPolicy`와 반려동물 배지 규칙은 제거됐다 — 아래 개정 절. `pet_note`는 남는다.)**
2. **저장 위치는 `facility_info["visitor_info"]`.** `PlaceDetail`의 validator가 그 키를 `PlaceVisitorInfo`로
   검증·정규화한다(맞지 않으면 `ValidationError`, 출처뿐인 빈 안내는 키째 뺀다). `facility_info`는 DB에서 통째
   jsonb라 **DB 컬럼·protocol 함수·migration이 바뀌지 않는다.**
3. **원문 그대로.** 태그·HTML entity·공백만 정리한다. 요약·재작성·번역 없음. 박물관 평일·공휴일 시각은
   `business_hours`(요일 구간)로 바꾸지 않는다 — "공휴일"은 요일이 아니다. `HH:MM`으로 맞춘 한 줄 원문이다.
4. **이미지 라이선스는 이미지마다, fail-closed.** `PlaceImage.license`(`ContentLicense`)는 공공누리 유형 0~4가
   있어야 한다. `derivatives_allowed`·`commercial_allowed`는 유형에서 결정된다(3·4유형 → 변경 금지). 유형을 모르는
   이미지는 담지 않는다. 원본 URL만 참조하고 Map은 썸네일을 만들지 않는다.
5. **국가유산 이미지는 담지 않는다.** 이미지 API `SearchImageOpenapi`의 `imageNuri` 값(`B/F`·`D/F` — 2026-11-27
   실호출)이 어떤 공공누리 유형인지 국가유산청 문서로 확인하지 못했다. 저작권정책은 "공공누리 마크가 붙은 저작물만
   자유이용"이다. 코드표가 확인되고 provider가 typed `images()`를 내면 그때 담는다. 설명문은 담는다
   (출처 "국가유산청, www.khs.go.kr", 소유자 지시). 설명문 텍스트의 공공누리 유형 표기도 Open API 쪽에서는
   확인하지 못했다(국가유산청 보도자료 텍스트는 제1유형) — 근거 확인은 후속이고, 확인 결과가 다르면 설명문도
   같은 fail-closed로 뺀다. provider가 이미 태그를 걷고 entity를 푼 본문이라 Map은 다시 정리하지 않는다
   (다시 걸면 `<삼국유사>` 같은 꺾쇠가 지워진다).
   - **개정(2026-11-29, 소유자 결정 — 원문 "테스트용이니 이미지까지 담아"). 내부 테스트 단계 한정으로 국가유산
     이미지를 담는다.** 공공누리 유형은 여전히 확인되지 않았으므로 결정 4의 불변식은 바꾸지 않는다.
     - **따로 담는다.** `PlaceVisitorInfo.unverified_images: list[UnverifiedPlaceImage]`(원본 URL·원천 이름·출처
       "국가유산청, www.khs.go.kr"·원천 코드 원값 `source_license_code` = `imageNuri`, `derivatives_allowed`·
       `commercial_allowed`는 상수 false). `images`(유형 확인)에 `kogl_type=None` 같은 상태로 섞지 않는다 —
       섞으면 `images`를 읽는 소비자가 기대는 "유형 확인" 불변식이 깨지고, 새 상태를 모르는 소비자가 그대로 그릴 수
       있다. 별도 필드면 모르는 소비자는 무시해 아무것도 그리지 않는다(fail-closed가 구조로 남는다). 공개 계약도
       additive(새 선택 필드 + 스키마 1개)다. 조건을 모르므로 가장 엄격한 쪽(제4유형과 같은 변경금지·상업 이용금지)으로
       다룬다. 이름(`caption`) 상한은 다른 원문처럼 모델이 한 곳에서 자르고 `truncated_fields`에 `unverified_images`로
       남긴다(provider는 자르지 않는다 — 아래 잘림 개정과 같은 규칙).
     - **원천.** provider `python-krheritage-api` 0.1.2(PR#13)의 typed `search.images()`(`SearchImageOpenapi`). live 응답은
       이미지 전부를 `<item>` 하나 안에 `sn`/`imageNuri`/`imageUrl`/`ccimDesc` 반복으로 담는다(provider가 문서 순서로 행
       복원). 2026-11-29 실측 코드는 `A/F`·`B/F`·`C/F`·`D/F`, 이미지 호스트는 `www.khs.go.kr`(`http://` URL — 같은 경로
       `https://`가 200, `http`는 https로 302). 순서는 상세의 대표 이미지(`imageUrl`)가 있으면 맨 앞, 나머지는 **응답 문서
       순서**(같은 URL은 한 번), 상한 30장. 원본 URL만 참조한다 — `file_sources`(객체 저장소 업로드) 경로를 타지 않고
       Map은 복사·썸네일을 만들지 않는다. **Map은 이미지 호스트를 제한하지 않고 원천 URL을 그대로 낸다** — 표시 호스트
       허용(https 올림 포함)은 소비자 몫이다(PinVi ADR-081: `www.khs.go.kr`). 이미지 목록 원값은 `raw_data["images"]`
       (provider 필드 이름 그대로)에 감사·추적용으로 남는다. 코드표가 확인돼도 저장 `visitor_info`는 적재 때 만들어지므로
       매핑을 바꾸면 국가유산 적재를 다시 돌려야 반영된다(읽기 투영이 아니다).
     - **설정 하나로 끈다.** `KOR_TRAVEL_MAP_ALLOW_UNVERIFIED_HERITAGE_IMAGES`(기본 true — 소유자 결정). 켜져 있으면
       적재가 장소마다 이미지 목록을 1콜 더 받고(run당 약 4,300콜 추가), 변환이 `unverified_images`를 채우며
       `raw_data["images"]`에 받은 목록을 **빈 목록까지** 남긴다. 끄면 ① 공개 상세가 저장값과 상관없이 즉시 빈 목록을
       내고(읽기 투영 — place ETag에 `unverified-images-off-v1` 판을 섞어 304 캐시가 가리지 않게), ② 다음 국가유산 적재가
       이미지 API를 부르지 않고 `raw_data["images"]` 키를 빼서 payload hash가 바뀌므로 `facility_info`를 새로 써 저장값에서도
       지운다. provider `HeritageDetail.images` 기본값이 빈 tuple이라 "받았는데 비었다"와 "받지 않았다"를 값으로 가를 수
       없어 raw 기록 여부를 이 설정에 묶었다 — 그래야 대표 이미지만 있고 목록이 빈 장소도 켤 때 hash가 바뀌어 채워지고,
       끌 때 지워진다. 라이브러리 변환 함수의 기본값은 끔이다(`include_unverified_images=False`).
     - **반영 시점.** 국가유산 적재는 **월 1회**(`feature_place_krheritage_items_monthly_schedule`, `15 2 2 * *`)다. 켜기
       (첫 채움)와 끄기의 저장값 정리는 다음 정기 run까지 기다리지 않으려면 `feature_place_krheritage_items_job`을 수동으로
       돌린다. 공개 응답의 감춤(①)은 api 재기동만으로 즉시다.
     - **이미지 호출 실패.** 상세처럼 재시도 경계·upstream 계수를 지나지만, 재시도까지 실패하면 **경고를 남기고 그 장소만
       이미지 없이** 적재한다(종목마다 실패 수 요약 경고). 내부 테스트용 이미지 하나가 설명문·좌표·주소를 포함한 국가유산
       적재 전체를 멈추게 하지 않기 위해서다. 그 장소는 그 run에서 빈 목록으로 기록되고 다음 run이 다시 받는다 — 일시
       장애가 길면 그만큼 이미지가 빠진다(로그로 드러난다).
     - **관리자 표면 예외.** kill switch는 공개 `GET /v1/features/{id}` 투영에만 걸린다. 관리자·service-admin 상세
       (`admin_features._detail_response`·`service_admin_features_detail`)는 인증된 운영자 화면이라 저장값
       (`detail.facility_info.visitor_info`)을 그대로 보인다 — 끈 뒤 저장값이 지워졌는지 확인하는 자리다.
     - **기한.** 정식 공개 전에 국가유산청 질의(① `imageNuri` 코드표 — 공공누리 유형과의 대응, ② 원본 URL 직접 표시
       (hotlink) 허용 여부)의 회신으로 다시 판단한다. 회신 전에 정식 공개하면 이 설정을 false로 내린다(api·dagster 둘 다
       — Manager compose 배선). 회신이 공공누리 유형을 주면 `unverified_images`를 비우고 `images`(확인된
       `ContentLicense`)로 옮긴다.
6. **TourAPI 상세 = 오퍼레이션별 점진 백필.**
   - op 네 개(`intro`·`images`·`pet`·`accessibility`)마다 하루 예산이 설정값이다
     (`KOR_TRAVEL_MAP_VISITKOREA_DETAIL_{INTRO,IMAGE,PET,ACCESSIBILITY}_DAILY_BUDGET`, 기본 900 = 개발계정 1,000 − 수동
     조회 몫 100). 운영계정 증설 뒤 env만 올린다. 관광지 run은 하루 한 번이라 run 예산 = 하루 예산이다. 축제는 이 넷을
     쓰지 않는다(`detailCommon2`뿐). **(개정 2026-11-30: `pet` op과 `…_PET_DAILY_BUDGET`은 제거 — op은 셋이다.)**
   - 받은 값은 `raw_data["tourapi_detail_ops"][op] = {modified_time, data}`로 남는다. 다음 run은 목록
     `modified_time`이 같은 op을 다시 받지 않는다. 빈 값은 "받았으나 원천에 없음"이다.
   - 우선순위: 큐레이션 포함(+10) + 검색 인지도(`feature_search_prominence` 0~9) 점수 → 낡은 것 먼저 → 관광지(12) →
     문화시설(14) → 레포츠(28) → contentid. PinVi 여행 일정의 장소별 신호는 Map에 없다 — 큐레이션 포함이 가장 가까운
     신호다. 점수를 못 읽으면 경고 후 점수 없이 진행한다.
   - 낡은 op 값(목록 수정 시각이 바뀜)은 다시 받을 때까지 그대로 보인다. 목록 수정 시각은 아무 필드 편집에도 바뀌므로
     받기 전에 지우면 맞는 안내까지 사라진다. 그 op은 우선 다시 받는다.
   - 한 op이 한도·인증 실패로 멈춰도 다른 op은 계속한다. replay와 step 재시도는 받지 않는다(저장값만 이어 쓴다).
   - **하루 상한은 KST 날짜별 장부로 지킨다**(Dagster instance KV `kor_travel_map/tourapi_detail_calls/<op>/<날짜>`). 호출 전에
     예약하므로 재실행·수동 launch·적재 실패 run도 센다. 장부가 없는 실행(큐 runner의 직접 context)은 상세를 받지 않는다
     (fail-closed — 상세는 schedule run이 채운다). `detailCommon2`(관광지 850·축제 50, 하루 900)도 같은 장부다.
     하루 상한·run 예산은 전부 env(빈 값 = 코드 기본값)라 운영계정 증설은 설정 변경뿐이다.
   - **개정(2026-11-29, prod 회귀).** 장부 저장소는 `DagsterInstance.daemon_cursor_storage`의
     `get_cursor_values`/`set_cursor_values`다(Dagster 1.13.24 실측 — `kvs_get`/`kvs_set`은 없다). 첫 구현은 없는 이름을
     duck-typing으로 찾아 실제 instance에서 늘 "장부 없음"이 됐고, 배포 뒤 상세를 한 건도 받지 않았다. 이제 실물
     `DagsterInstance`일 때만 장부를 쓰고 타입이 붙은 API로 부른다(이름이 바뀌면 mypy, 그래도 새면 run 실패). 시험은 가짜 KV가
     아니라 실제 ephemeral·sqlite instance로 왕복한다. `set_cursor_values`는 upsert이고 원자적 증가가 없어 예약은
     read-modify-write다 — 장부를 쓰는 관광지·축제 asset이 같은 pool(`GEO_HEAVY_POOL`, `default_limit: 1`·`granularity: run`,
     Manager 공용 yaml도 같다 — ADR-112)이라 직렬로만 돈다(시험이 pool 공유를 고정). pool 밖 caller를 더하면 Map DB 원자
     장부(`used = used + n`)로 옮긴다. 남은 한계: pool은 run 단위라 **같은 run에서 두 asset을 함께 materialize**하면(schedule
     job은 asset마다 따로라 수동 선택 launch뿐) step 병렬로 `common` 장부를 같이 읽어 그 run은 하루 상한을 최대 축제 몫(+50)
     넘길 수 있고, 늦게 쓴 쪽이 먼저 쓴 예약을 덮어 그날 남은 run의 상한 판단도 그만큼 느슨해진다(원천 `rate_limit`이 최후
     방어선). 장부 행(`kvs`, 날짜×op 하루 5행)은 정리하지 않는다 — cursor API에 삭제가 없고 연 2천 행 미만이다.
   - 무장애·반려동물은 그 서비스 `areaBasedList2`(별도 오퍼레이션, 제목순) 목록에 든 contentid만 묻고 상세도 같은 서비스
     (`KorWithService2/detailWithTour2`·`KorPetTourService2/detailPetTour2`)에서 받는다 — 각 서비스 활용신청이 따로 필요하다. contentid가 국문 서비스와
     같다는 전제는 배포 뒤 표본으로 확인한다. 목록 실패면 그 op만 이번 run 쉰다.
     **(개정 2026-11-30: 반려동물 `KorPetTourService2`는 쓰지 않는다 — 무장애 목록만 받는다.)**
   - TourAPI 관광지 `overview`·대표 이미지(`firstimage`, 목록 공공누리 유형)도 `description`·`images[0]`에 싣는다(정본 하나).
     `facility_info.overview`·`image_url` 평면 키는 기존 소비자가 옮길 때까지 남는다. 축제는 저장을 바꾸지 않고 공개 읽기에서
     `payload`의 소개·대표 이미지를 `visitor_info`로 투영한다 — 저장값이 아니라 ETag에 투영 판을 섞는다. 서비스 목록에서
     빠진 관광지의 옛 무장애·반려동물 값은 남는다(후속: 빠지면 숨김).
7. **공개 API는 typed 필드 하나.** `GET /v1/features/{id}` 응답에 `visitor_info: PlaceVisitorInfo | null`을 더하고,
   같은 값을 `detail.facility_info`에서는 뺀다(정본 하나). 저장값이 모델에 맞지 않으면 500 대신 `null`이다.

## 결과

- 긍정: 원천 넷의 방문 안내가 한 계약으로 나간다. DB 변경 없이 typed 검증이 쓰기 경계(`PlaceDetail`)에 걸린다.
  한도는 설정 한 줄로 올라간다.
- 부정: `facility_info` 안 키 하나에 대한 typed 검증이라 DB 수준 제약은 없다(쓰기는 전부 `PlaceDetail`을 지나므로
  검증 실익은 같다). 운영자 override 단위가 `place.facility_info` 열 전체라, 운영자가 그 열을 고친 feature는
  방문 안내도 그 시점 값으로 굳는다(provider 갱신이 막힌다 — 기존 `overview`와 같은 성질). 하위 키 override는
  후속이다. 박물관 raw에 새로 더한 키는 값이 없으면 넣지 않는다 — 이 기능 전 저장 원본의 replay hash가 같아야
  한다. 개발계정이면 op마다 1만 8,894건 ÷ 900 ≈ 21일이 걸린다. 무장애·반려동물 서비스는 서비스키에 따로
  활용신청이 있어야 한다(없으면 첫 호출에서 그 op만 멈춘다).
- 후속: 국가유산 `imageNuri` 코드표·원본 URL 직접 표시 허용을 국가유산청에 질의(회신 전 정식 공개 시
  `KOR_TRAVEL_MAP_ALLOW_UNVERIFIED_HERITAGE_IMAGES=false`) — typed `images()`는 provider 0.1.2로 생겼다(2026-11-29 개정);
  TourAPI 운영계정 증설 뒤 예산 상향; 기존 국가유산 대표 이미지(`file_sources`, 라이선스 없음)의 표시 정책.

## 개정 2026-11-29 — 잘림 표시·override 원천 소유·신선도 (후속 3건, `T-VISITOR-INFO-FOLLOWUP`)

1. **잘림은 모델 한 곳에서 자르고 표시한다.** 종전에는 provider 다섯 곳(`clean_text(limit=…)`·국가유산·축제 `[:8000]`)이
   몰래 잘라 소비자가 "더 보기"·원문 링크를 판단할 수 없었다. 이제 `clean_text`·provider는 자르지 않고
   `PlaceVisitorInfo`(wrap validator)가 상한(소개문 8,000자·그 밖 2,000자, 중첩 묶음 포함)에서 잘라
   `truncated_fields: list[VisitorInfoTextField]`(칸 이름, 중첩은 `images`·`accessibility`·`pet_policy` — **2026-11-30 개정으로
   `pet_policy` 제거**, 지금은 `images`·`unverified_images`·`accessibility`)에 남긴다. 상한을
   넘는 원문이 있어도 run은 멈추지 않는다(종전과 같음). 원문은 `raw_data`에 그대로다. 자르지 않았으면 저장 모양이 종전과
   같다(`exclude_defaults`). 대안 — 문장 끝에 "…" 표식: 원문을 바꾸고 소비자가 문자열을 해석해야 해 버렸다. 축제 투영 판
   `event-visitor-info-v2`(ETag).
2. **`visitor_info`는 원천 소유다 — override가 덮지도 굳히지도 않는다.** 결과 절의 "운영자가 `facility_info`를 고친 feature는
   방문 안내가 굳는다"를 고쳤다. 관리자 detail 수정은 subtype 열 전부를 override로 남겨 `business_hours`만 고쳐도 굳었다.
   migration `460_visitor_info_provider_owned`: `apply_provider_feature_field_patch`는 `place.facility_info` override가 있어도
   `visitor_info` 키만 원천 값으로 바꾸고(원천이 빼면 지운다), `author_feature_field_overrides`는 운영자 값에서
   `visitor_info`를 떼고 현재 값을 둔다(override 원장 `override_value`에도 남기지 않는다). Python 경계
   (`author_admin_feature_field_overrides` — PATCH·수동 생성·`POST …/field-overrides` 공통)는 `facility_info.visitor_info`가 든
   operator 입력을 422로 **거부**한다(조용히 버리면 반영된 줄 안다). 근거: 방문 안내는 원천 기관 출처를 단 원문이라 운영자
   편집 대상이 아니다. 하위 키 override(`place.facility_info.visitor_info` field path)는 registry·materializer 전체를 바꾸는데
   얻는 것이 없어 택하지 않았다 — 운영자가 틀린 원천 안내를 숨겨야 하는 요구가 생기면 그때 별도 결정이다. 철회는 종전대로
   base 전체. 이미 굳은 행은 그 원천의 다음 갱신 패치에서 풀린다(원천 payload가 같아 패치가 없으면 그대로 — 확인 질의는
   acceptance `T-VISITOR-INFO-FOLLOWUP`).
3. **신선도는 노출하고, 만료는 근거 소멸로만 한다.** `raw_data.tourapi_detail_ops[op].fetched_on`(받은 KST 날짜 — 새로 받는
   op만; 옛 묶음에 채워 넣지 않아 옛 원본 hash 불변)을 남기고, `PlaceVisitorInfo.freshness: list[VisitorInfoFreshness]`
   (`section` = op, `fetched_on`, `source_modified_at` = 받을 때 목록 수정 시각, `outdated` = 지금 목록 수정 시각과 다름)를
   낸다. 나이 기반 만료는 두지 않는다 — 목록 수정 시각이 같으면 원천 값과 같고, 다르면 그 op이 우선 다시 받힌다(§6). 낡은
   값을 지우면 맞는 안내까지 사라진다(§6 그대로). 대신 **서비스 목록에서 빠진 관광지의 무장애·반려동물 저장값은 버린다**
   (2026-11-30 개정: 반려동물 op은 없어졌다 — 지금은 무장애만)
   (§6 "후속: 빠지면 숨김"): 목록을 온전히 받은 run에서만, 목록이 비었으면 버리지 않는다. replay·목록 실패 run은 그대로다.
   run 로그에 op별 "목록 이탈로 버림" 수(0이 아닐 때).
   **기존 행은 바로 채워지지 않는다**(리뷰 정정): 관광지 payload hash는 `raw_data`만으로 계산되고 기존 행은 hash가
   바뀔 때만 다시 쓰이며 관광지는 재투영 대상이 아니다. 그래서 `freshness`·`truncated_fields`는 그 행의 원천이 바뀌거나
   상세 op을 새로 받거나(새 `fetched_on`이 raw를 바꾼다) 목록 이탈로 값을 버릴 때 처음 나타난다. 국가유산·박물관·휴양림
   기존 행의 `truncated_fields`도 원천이 바뀔 때까지 비어 있다. 공개 계약 설명에 "`freshness`가 비어 있음 = 받은 적
   없음 또는 배포 전에 받음", "`truncated_fields`가 비어 있음 = 자른 것이 없거나 배포 전 저장 행"을 적었다. 한 번에
   채우려면 해당 dataset을 강제 재투영(저장 raw로 bundle을 다시 만들어 hash와 무관하게 쓰기)하는 경로가 필요한데, 지금
   그런 경로는 축제·일부 dataset에만 있다 — 필요해지면 별도 결정으로 제안한다(이 개정 범위 밖).
   공개 계약 변경은 전부 additive(`truncated_fields`·`freshness`, 스키마 `VisitorInfoFreshness`) — user·admin OpenAPI 재고정.

## 개정 2026-11-29 — TourAPI 공공누리 제0유형 매핑·축제 이미지 제0·2·4유형 (PinVi ADR-080 짝)

1. TourAPI `cpyrhtDivCd` → 공공누리 유형 매핑을 `Type0`~`Type4`로 넓혔다(`visitkorea_attractions.tourapi_kogl_type`, 관광지·축제
   공용). 그 밖의 값은 종전처럼 담지 않는다(fail-closed). 대소문자는 원천 그대로만(`Type2`, `type2`는 버림) — PinVi 옛 평면 키
   경로는 소문자로 접지만 Map이 싣는 값은 늘 `TypeN`이라 차이가 없다.
2. **TourAPI가 실제로 `Type0`을 내는지는 확인하지 못했다**(python-visitkorea-api `display.py`도 Type1~4만 안다). 제0유형은
   2026-01-28 공공누리 개편으로 생긴 유형이라 매핑만 미리 둔다 — 원천이 `Type0`을 내면 제0유형(변경·상업 허용)으로 담고,
   표시는 소비자(PinVi ADR-080)가 정한다.
3. 축제 `visitor_info`는 저장 `license`를 이름(1·3)으로만 읽어 원천 코드 그대로 저장된 `Type0`·`Type2`·`Type4` 대표 이미지를
   버렸다 — 이름 → 코드 순으로 읽는다. 읽기 투영이라 재적재 없이 반영되므로 축제 투영 판을 `event-visitor-info-v3`(ETag)로
   올렸다. 관광지 제0유형은 적재 때 만들어지므로 다음 관광지 run부터.

## 개정 2026-11-29 — 원천↔원천: 대표 원천의 방문 안내가 base, 다른 원천의 것은 보조(ADR-133, alembic 462)

- 개정 2026-11-29(후속 3건)의 2는 override↔원천만 정했다. 한 place에 primary 원천이 둘 이상이면 각 원천의 provider patch가 `facility_info`
  (그 안의 `visitor_info`)를 적재 순서대로 덮었다. 이제 base(`facility_info.visitor_info` 포함)는 대표 원천(ADR-125)만
  쓰고, 다른 원천의 `visitor_info`는 원천별 보조 관측 `feature.feature_secondary_source_fields`의
  `field_values -> 'place.facility_info' -> 'visitor_info'`로 남는다(ADR-133 결정 2·3). 공개 노출은 ADR-131(#1587)의
  `visitor_info_supplements` 계약에 provider 원천 항목을 더하는 후속(`T-SECONDARY-VISITOR-INFO`)이다.
- 아래 개정 2026-11-30(반려동물 op 제거)과 독립이다 — 보조 관측은 provider patch payload 그대로라, 지운 `pet_policy`가
  옛 비대표 관측에 남아 있어도 공개 경로가 없고, 후속 공개 때 `PlaceVisitorInfo`로 읽으면 같은 읽기 shim이 버린다.

## 개정 2026-11-30 — TourAPI 반려동물(`KorPetTourService2`) op 제거 (소유자 결정)

1. **결정.** 소유자가 TourAPI 반려동물 동반여행 서비스(`KorPetTourService2` — 서비스 목록 `areaBasedList2` +
   상세 `detailPetTour2`)를 **쓰지 않기로** 했다(활용신청 안 함). prod 관광지 run은 이 서비스의 목록에서 매번 HTTP 403
   `SERVICE_KEY_IS_NOT_REGISTERED_ERROR`를 받고 "이번 run은 pet를 받지 않는다"로 넘어갔다 — 한 번도 값을 받지 못했다.
2. **예산 0이 아니라 경로째 지운다.** `TourApiDetailOp`/`TOURAPI_DETAIL_OPS`에서 `pet`을, `TOURAPI_PET_FIELDS`·
   `_tourapi_pet`·fetcher의 `detailPetTour2` 호출·`_MEMBER_SERVICE_BY_OP["pet"]`(목록 호출)·설정
   `visitkorea_detail_pet_daily_budget`(env `KOR_TRAVEL_MAP_VISITKOREA_DETAIL_PET_DAILY_BUDGET`)을 지웠다. 쓰지 않는 원천을
   예산 0으로 남기면 계약·설정·시험이 "언젠가 올 값"을 계속 약속하고, 매 run의 403 경고가 진짜 장애를 가린다. 남은 env는
   설정 모델이 `extra="ignore"`라 무시된다(Manager compose 배선 `KOR_TRAVEL_MAP_VISITKOREA_DETAIL_PET_DAILY_BUDGET`은 Manager
   쪽 후속 정리 대상). Dagster 장부 키 `kor_travel_map/tourapi_detail_calls/pet/<날짜>`는 더 생기지 않는다(옛 행은 날짜 키라
   그대로 두어도 무해 — §6의 "장부 행은 정리하지 않는다"와 같다).
3. **공개 계약: 필드를 지운다(유지·deprecated 표기안을 버린다).** `PlaceVisitorInfo.pet_policy`·스키마 `PetPolicy`·
   `VisitorInfoTextField`의 `pet_policy`·`VisitorInfoSection`의 `pet`을 지웠고 `freshness` 상한은 4 → 3이다(user·full-admin
   bytes 변경, service 불변). 비교:
   - *유지(항상 비어 있음, deprecated)*: 소비자 변경 0이지만 계약이 영원히 비는 필드를 약속하고, PinVi가 그 필드로
     반려동물 배지·펼침 UI·핀·시험을 계속 유지한다. 값이 다시 생길 경로(활용신청)는 소유자가 닫았다 — "원천이 늘면
     값이 더해진다"는 규칙으로 언제든 additive로 되살릴 수 있으므로 지금 자리를 남길 이유가 없다.
   - *제거(택함)*: 서비스 전 단계라 파괴적 변경이 허용되고(ADR-066~075 원칙 순서 — 단일 정본·단순성), 실제 저장값이
     없다(1). PinVi 런타임은 `visitor_info.get("pet_policy")`로 읽어 키가 없으면 `None` — **런타임은** Map이 먼저 배포돼도
     깨지지 않는다. 단 pinned pair 회전은 PinVi 재vendor PR이 먼저 머지돼야 한다(이 변경 이후 Map과 재vendor 전 PinVi
     조합은 rotation-preflight에서 실패한다). PinVi는 짝 PR(#825)로 소비 코드와 소비 필드 핀(`_CONSUMED_FIELD_CONTRACTS`)을
     지우고(M05 pair 계약은 그대로), 다음 user·admin exact 재vendor에 이 bytes를 포함한다.
   - `pet_note`(소개정보 `detailIntro2`의 `chkpet*` 한 줄)는 다른 op에서 오므로 **그대로** 둔다.
4. **이미 저장된 값.** 실측상 prod에는 반려동물 값이 없다(1). 그래도 확인할 수 없는 저장값에 대비해:
   - `raw_data["tourapi_detail_ops"]["pet"]`은 `_stored_ops`가 아는 op만 잇고 `_attraction_to_bundle`도 아는 op만 `raw_data`에
     싣는다 — 그런 행은 다음 관광지 적재에서 raw가 바뀌어(payload hash 변경) 다시 쓰이며 사라진다(원천 소유, #1580 규칙).
   - 저장 `visitor_info`에 남았을 수 있는 `pet_policy`·`freshness` `pet`·잘림 `pet_policy`는 `PlaceVisitorInfo`가 **읽을 때
     버린다**(`extra="forbid"`라 남겨 두면 공개 상세가 방문 안내 전체를 `null`로 떨어뜨린다). 그 행도 같은 재적재에서
     새 투영으로 덮인다. migration은 없다.
5. **PinVi 짝(#825).** PinVi `VisitGuide.pet_policy`(`VisitPetPolicy`)·반려동물 배지(`hasPetBadge`·`petPolicyLines`)·소비
   필드 핀(`_CONSUMED_FIELD_CONTRACTS`의 `PlaceVisitorInfo.pet_policy`·`PetPolicy`)을 지운다. M05 pair 계약은 그대로다.
   `pet_note` 표 줄은 남는다.
6. **후속.** 읽기 shim(`_without_retired_pet`)은 prod 저장값 0건을 확인한 뒤 지운다(`T-PET-SHIM-REMOVE`). Manager compose의
   `KOR_TRAVEL_MAP_VISITKOREA_DETAIL_PET_DAILY_BUDGET` 배선 정리는 Manager 저장소 일이다(외부 추적).
