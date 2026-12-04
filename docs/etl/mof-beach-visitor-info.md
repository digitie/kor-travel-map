# 해양수산부 해수욕장 원천은 이미 붙어 있다: 버리던 안내를 typed 방문 안내로 싣고, 표시 이름만 바로잡는다

> 이 문서는 종전 **ADR-129**이다. ADR 기준(시스템 전반에 걸치고 되돌리기 어려운 아키텍처 결정)에 들지 않는 기능·원천 단위의 설계 결정이라 2026-12-01에 ADR 목록에서 이 문서로 옮겼다.
> 본문은 원문 그대로이며 `결정 N`·`§N` 번호와 절 제목도 그대로다 — 코드·문서의 `ADR-129 …` 인용은 이 문서를 가리킨다. 본문의 "이 ADR"은 이 문서를 뜻하고, 상태 표기는 옮길 당시의 기록이다.
> 옮겼다고 결정의 효력이 바뀌지는 않는다. 이 문서는 옮긴 날 기준 기록이며 더 고치지 않는다 — 규칙·스펙의 현행 정본은 [khoa-beach-info-etl.md](khoa-beach-info-etl.md)이고 변경도 거기에 쓴다.

- 상태: proposed (2026-11-29, 구현 PR #1583과 함께. 배포 뒤 첫 월간 run에서 채움률·공개 해수욕장 응답을 실측하면 accepted).
  2026-11-30 적대 리뷰 2인 반영 — 공개 view 원문 대체 조회 차단(결정 5), 병합 설명을 ADR-133 기준으로 정정(컨텍스트·결과),
  판 강제 시험(결정 3), 강원 이름·폭/길이 단위 근거(결정 4·컨텍스트), 해수욕장 쌍 병합 보류 지침(결과).
- **선행 조건: ADR-133(#1589 — main에 머지됨, "대표 원천만 base 필드를 쓴다")이 먼저 배포돼야 한다.** 이 PR은 모든 해양수산부 행을
  한 번 다시 쓴다(결정 3). 그 전에는 원천↔원천 base 필드가 마지막 쓰기 승리라, 대표가 TourAPI인 병합 Feature의 base까지
  해양수산부 값으로 덮인다(ADR-133 뒤에는 그 쓰기가 보조 관측으로 간다).
- 날짜: 2026-11-29
- 결정자: Claude(설계·구현). 요청은 "해양수산부 해수욕장정보를 원천으로 붙여라"였다.
- 관계: ADR-126(`PlaceVisitorInfo`)을 해수욕장으로 넓힌다. ADR-006(provider public client 직접 사용)·
  ADR-044(provider 로컬 우선)·ADR-024(provider 정본 이름)·ADR-125(대표 원천) 그대로. migration 없음.

## 컨텍스트 — 원천은 이미 연결돼 있었다

요청 전제(새 원천·새 dataset)와 달리 Map은 해양수산부 해수욕장정보(data.go.kr 15058519,
`apis.data.go.kr/1192000/service/OceansBeachInfoService1/getOceansBeachInfo1`)를 **이미** 싣고 있다.

| 항목 | 현재 |
|---|---|
| provider 클라이언트 | `python-khoa-api` `KhoaClient.aoceans_beach_info(sido_nm, …)` · DTO `OceanBeachInfo`. Map 핀은 `pyproject.toml`의 `008f65e`(khoa PR#16 형식 변경 감지, 그 조상 khoa#14 async 전용)이고, live snake_case 행·`getOceansBeachInfo` 래퍼 파싱은 그 조상 `0ccb5ed`(khoa#6, issue #5)에서 들어왔다 |
| 변환 | `kortravelmap.providers.khoa.beaches_to_bundles` → place, category `01050100` 해수욕장, `place_kind=beach` |
| dataset | `python-khoa-api` / `khoa_beaches` (source_type이 feature_id 해시 입력) |
| Dagster | asset `feature_place_khoa_beaches`, job `feature_place_khoa_beaches_job`, schedule `…_monthly_schedule` (`55 4 4 * *` KST), 17개 시도 순회·시도당 100행 페이지·절대 30페이지 상한·호출 단위 재시도 |
| 적재 | 공용 Feature 적재 경로 — 시도별 페이지 stream을 100건 batch(`_record_batches`)로 변환해 `_load`(source record·head·link·Feature upsert, ADR-115 범위 잠금). 이 PR은 적재 경로를 바꾸지 않는다 |
| dedup | `DEFAULT_DEDUP_SCOPE_PAIRS`의 TourAPI 해수욕장(`01050100`) ↔ `python-khoa-api` 쌍(검토 큐) |
| 공개 API | `GET /v1/public/beaches{,/map-markers,/{feature_id}}` — `place_kind='beach'` 기준 |

prod 읽기 전용 실측(2026-11-29): `khoa_beaches`에 연결된 Feature 275건(대표 원천은 전부 `python-khoa-api`), 공개
해수욕장 274건, 수집 실패 감사(2026-11-23)에서 11-03 run 정상. 빠진 1건은 TourAPI 해수욕장과 병합된 Feature다.
**그 Feature의 대표 원천은 해양수산부(khoa)다** — 대표는 ADR-125·133의 "가장 먼저 붙은(살아 있는) primary 연결"이고,
병합이 남긴 Feature 행(master)이 TourAPI 쪽이었던 것과는 별개다(`core.scoring`의 원천 점수는 병합 때 **어느 Feature
행을 남길지**만 고른다 — base를 누가 쓰는지가 아니다). 그런데 ADR-133 전에는 원천 간 base 쓰기가 마지막 쓰기 승리여서,
claim이 그 Feature를 가리키는 TourAPI 적재(2026-11-29)가 이름·분류·`place_kind=tourapi_attraction`까지 base를 TourAPI
값으로 덮었다(ADR-133 배경의 "비대표 claim 1건"). 공개 해수욕장 목록은 `place_kind='beach'`만 고르므로 빠졌다.
**ADR-133 뒤에는 대표(해양수산부)만 base를 쓰므로, 이 PR 배포 뒤 첫 해양수산부 적재가 그 Feature의 base를
해양수산부 값(`place_kind=beach`, 이름 "○○해수욕장", `visitor_info.beach`)으로 다시 쓰고 목록에 돌아온다**(ADR-133
결정 7 마지막 문장 — 해양수산부 claim은 병합 loser에 있고 fan-out이 master에 닿는다). TourAPI 값은 보조 관측으로 남는다.

빠진 것:

1. **원천 필드 절반을 버렸다.** 변환기가 `beach_kind`·`image_url`만 남기고 폭·총연장·관련 사이트(이름·URL)·
   비상연락처를 `raw_data`에도 싣지 않았다. 그래서 공개 해수욕장 view의 `beach_width_m`·`beach_length_m`·
   `emergency_contact`는 prod에서 언제나 `null`이다(view는 그 키를 읽도록 이미 짜여 있었다).
   `docs/etl/khoa-beach-info-etl.md` §4는 이 필드들이 실린다고 적어 코드와 어긋났다.
2. **표시 이름이 "경포"다.** 원천 정점명(`sta_nm`)은 "해수욕장"을 붙이지 않는다 — 2026-11-29 진단 호출(강원 93건)과
   prod 275건 모두 접미사가 없다. 같은 해수욕장의 TourAPI 이름은 "경포해수욕장"(212)·"경포해변"(140)이라
   1.5 km 안 짝 256건(평균 162 m)의 최근접 TourAPI 이름은 "원천명+해수욕장" 122건·"원천명+해변" 57건이다. 접미 전
   "경포"↔"경포해수욕장"은 Jaro-Winkler 0.822라 종합 점수(이름 0.45·거리 0.35·범주 0.20)가 162 m에서 0.584로 검토 큐
   임계값 0.65에 못 든다.

원천 응답 필드(포털 명세·진단 호출 일치): `num, sidoNm, gugunNm, staNm, beachWid(해변폭), beachLen(해변총연장),
beachKnd(특징), linkAddr(관련사이트), linkNm(관련사이트 이름), beachImg(이미지), linkTel(비상연락처), lat, lon`.
**폭·총연장 단위는 미터다** — 포털 명세(data.go.kr 15058519 응답 항목)의 항목 설명이 "해변폭(m)"·"해변총연장(m)"이고
샘플이 80·300이다. 진단 호출 값(부산 일광 폭 20·총연장 1,100, 강원 경포 60·1,800)도 미터로 읽어야 실제 해변 규모와 맞고,
`python-khoa-api`가 같은 뜻으로 `beach_width_m`·`beach_length_m`(float)라 이름 붙인다. Map은 환산하지 않는다
(0 이하·100 km 초과는 "모름").
**개장기간(개장일·폐장일) 필드는 없다.** 이미지는 강원 93건 전부 비었다. 관련 사이트는 대부분 `http`이고
"없음" 같은 자리표시가 섞인다. 좌표 없는 행이 3/93. 포털 갱신주기는 "실시간"이지만 해수욕장 목록·제원은
연 단위로 바뀐다. 이용허락범위 "제한 없음", 제공 해양수산부 해양환경정책과.

## 결정

1. **provider 라이브러리는 `python-khoa-api`에 둔다(이미 있다 — 새 라이브러리 PR 없음).** 이 오퍼레이션은
   국립해양조사원이 아니라 해양수산부 본부(`1192000`) 것이지만, `python-khoa-api`는 이름과 달리 "해양 관측·해수욕"
   도메인 클라이언트이고 같은 도메인의 해수욕지수(KHOA)·해수욕장 관측소 번들을 이미 가진다. `python-datagokr-api`는
   표준데이터·파일데이터 범용 클라이언트라 도메인이 맞지 않는다. 옮기면 provider 이름(`python-khoa-api`)이
   `make_feature_id`의 source_type에 들어가 275건이 **re-key**된다 — 얻는 것(이름의 정확성)이 비용(전량 re-key·
   병합 이력·PinVi 참조 이동)보다 작다. 출처 표시는 provider 이름이 아니라 방문 안내 `attribution="해양수산부"`가
   맡는다.
2. **버리던 필드를 typed 방문 안내로 싣는다.** `PlaceVisitorInfo.source`에 `mof_beach`를 더하고, 해수욕장 전용
   중첩 묶음 `beach: BeachProfile`을 둔다 — `characteristics`(특징 원문)·`width_m`·`length_m`·`related_site_name`·
   `related_site_url`·`emergency_contact`. 원문 그대로(ADR-126 §3), 상한·잘림 표시는 다른 중첩 묶음과 같다
   (`truncated_fields`에 `beach`). 0 이하·비정상 폭/길이는 "모름"(`null`)이다.
   - 대안 — 기존 칸에 흩기(`inquiry`=비상연락처, `facilities`=특징): 비상연락처는 해수욕장 문의처가 아니라 보건지소
     번호이고 특징은 시설이 아니다. 뜻이 다른 칸에 넣으면 소비자가 잘못 그린다. 버렸다.
   - 대안 — `facility_info` 평면 키(`beach_width_m` …): ADR-018·126이 막으려던 자유 dict다. 버렸다.
   - **비상연락처는 `detail.phones`에, 관련 사이트는 `urls.homepage`에 올리지 않는다.** 앞은 보건지소 번호, 뒤는
     지자체 관광 안내·사진 팝업(`koreaimg.com/…popuplist…`) 같은 연결이라 "이 해수욕장의 전화·홈페이지"가 아니다.
   - URL이 http(s)가 아니면("없음") URL과 사이트 이름 모두 담지 않는다(원문은 `raw_data`에 남는다).
   - 이미지(`beachImg`)는 방문 안내 `images`에 넣지 않는다 — 이미지별 공공누리 유형을 원천이 주지 않는다
     (ADR-126 §4 fail-closed). 기존 `facility_info.image_url`은 그대로다.
3. **`raw_data`에 새 원천 키(모델 필드 이름 그대로, 값이 없으면 넣지 않음)와 변환 판 `map_projection`
   (`mof-beach-v1`)을 더한다.** 적재는 payload hash가 바뀐 행만 다시 쓰므로, 판 키가 없으면 새 필드가 모두 빈 행은
   표시 이름(결정 4)이 영원히 반영되지 않는다. 판 키로 **275건 전부**가 다음 run에서 한 번 다시 쓰인다(ADR-116 재사용이
   빠져 역지오코딩 275회 — 한 번). 원천 값이 같아도 변환이 다른 Feature를 내게 바뀌면 판을 올린다.
   - **판은 시험이 강제한다(리뷰 2026-11-30).** 판을 손으로 올리는 규칙은 잊기 쉽고, 잊으면 새 필드가 빈 행이 조용히 옛
     변환에 남는다. `tests/unit/test_providers_khoa.py`가 고정 입력 4행(자리표시·0·괄호 이름·좌표 없음·상한 초과 포함)의
     변환 결과(Feature 전체 — 시각·None 제외 — 와 판을 뺀 raw) 지문을 판마다 표로 고정한다. 변환이 바뀌면 실패하고 "판을
     올리고 새 줄을 더하라"고 말한다. 표의 마지막 줄 = 현재 판, 판마다 지문이 달라야 한다(같으면 올릴 이유가 없다).
   - 대안 — 판을 `raw_data` 밖(hash 입력에만)에 두기: `SourceRecord.raw_payload_hash = make_payload_hash(raw_data)`
     (ADR-009, DTO 계약)를 깨고 저장된 raw만으로 hash를 다시 셀 수 없게 된다(위반 선례는 concierge geo 토큰 하나).
     `raw_data`의 해양수산부 행은 이미 provider 모델 필드로 만든 Map 쪽 스냅샷이라 판 키 하나가 원천 원문을 바꾸지
     않는다. 대신 공개 view가 해양수산부 원문을 읽지 않게 했다(결정 5) — 판 키가 응답으로 새지 않는다. 버렸다.
4. **표시 이름에만 "해수욕장"을 붙인다.** `beach_display_name`: "해수욕장"이 이름 어디든 있거나 "해변"·"비치"·
   "beach"(대소문자 무시)로 **끝나면** 그대로, 아니면 붙인다("경포" → "경포해수욕장"). 끝 괄호는 떼어 판정하고 접미사를
   괄호 앞에 둔다("송정(구덕포)" → "송정해수욕장(구덕포)"). "해변가"·"해변공원"처럼 중간에 든 말은 해수욕장 이름이 아니라
   접미사가 붙는다(시험 고정). 해수욕장법상 지정 해수욕장 목록이고 원천 서비스명도 "해수욕장정보"다. 자연키
   (`정점명::시도::구군`)는 원천 정점명 그대로라 **feature_id는 바뀌지 않는다.**
   - **강원도도 "해수욕장"이다(리뷰 2026-11-30 확인).** 원천 `sido_name`은 약칭 "강원"이고(prod 86건, 이름이 "해변"으로
     끝나는 행 0) "해변"/"해수욕장" 구분을 주지 않는다. 현지 표기는 섞여 있다 — prod 강원 해양수산부 86건의 1.5 km 안
     최근접 TourAPI 이름은 "…해변" 64·"…해수욕장" 20, TourAPI 강원 해수욕장 범주 96건은 "해변" 66·"해수욕장" 33
     (다른 시도는 충남 46:6, 전남 48:22처럼 "해수욕장"이 많다). 강원도 전체를 "해변"으로 바꾼 고시·공식 명칭은 찾지
     못했다 — 2011년 국립공원관리공단의 "해변" 개칭은 한려해상·태안해안·다도해·변산반도 국립공원 안 74곳이고, 강원 시군의
     최근 운영 공지·보도도 "해수욕장"과 "해변"을 함께 쓴다. 그래서 시도로 규칙을 가르지 않는다: 원천 서비스명이
     "해수욕장정보"이고 지정 근거(해수욕장법)의 명칭이 "해수욕장"이다. 원천 이름이 이미 "해변"으로 끝나면 그대로다.
     강원의 "…해변" TourAPI 짝은 이름으로 검토 큐에 들기 어렵다(64건) — 이름에 기대지 않는 짝 규칙은
     `T-BEACH-MERGE-OWNERSHIP` 셋째 항목이다. 시험: `test_display_suffix_does_not_depend_on_sido`.
   - dedup 효과(162 m 기준): "원천명+해수욕장" 짝 122건은 0.584 → 0.664로 검토 큐에 든다. **"원천명+해변" 짝 57건은
     오히려 떨어진다**("경포"↔"경포해변" 0.604 → "경포해수욕장"↔"경포해변" 0.585 — 둘 다 임계값 밑). 이 57건은 접미 전후
     모두 큐에 들지 않으므로 잃는 것은 없지만, 짝 찾기를 이름에 기대지 않는 규칙(같은 범주·반경)은 후속이다.
   - **후속 결정(2026-12-04 소유자, `T-BEACH-MERGE-OWNERSHIP` 넷째 항목): 같은 범주·반경 규칙으로 검토 큐에 올린다
     (자동 병합 없음).** dedup 진입 규칙 `score_or_proximity`(`core.dedup`): 점수 규칙(종전처럼 전수 비교 — 탐색
     반경 없음; 긴 해변은 대표점이 0.5~1.8 km 갈리고 지금 pending 점수 쌍 12건이 500 m 밖이라 그 진입을 지킨다)에
     더해, 범주 묶음이 같고 **근접 반경 600 m**(`PROXIMITY_RADIUS_M` — 규칙 이름에 묶인 상수, 큐 행의
     `max_distance_m`은 탐색 반경) 안이면 이름과 무관하게 `manual_review`(`manual_review:proximity=<m>m`). 근접으로만
     오른 후보는 **상호 최근접이고 두 쪽 모두 이번 비교에 점수·같은 이름 후보가 없을 때만** 남긴다(같은 해안의 이웃
     해수욕장 오짝 거름 — 재채점은 쌍 단위라 이 거름은 다시 하지 않는다). 이름 키가 같으면 사유는 `same_name`이다.
     점수는 바꾸지 않는다(F7·자동 병합 밴드 그대로). 두 집합 비교 전용(같은 dataset sibling은 거부). DB는 alembic
     `469_dedup_proximity_rule`(큐 진입 규칙 CHECK의 `score` 갈래에 값 추가).
   - 근거(prod 2026-12-04 읽기 전용 — 해양수산부 271·TourAPI 해수욕장 390건을 내려받아 같은 코드로 모의): 점수 후보
     190건은 그대로이고 근접 후보가 반경 500 m에서 54건, 550·600 m에서 56건, 700 m에서 57건이다. 600 m가 더하는 둘
     ("장봉도 옹암해변" ↔ "옹암해수욕장" 501 m, "표선해수욕장" ↔ "표선해비치" 538 m)은 같은 해수욕장이다. 600 m의
     56건 중 뚜렷한 오짝은 2건("공현진1리해변" ↔ "공현2리해수욕장" 153 m, "백리포해수욕장" ↔ "방주골해수욕장"
     97 m) — 상호 최근접 거름 전(반경만, 500 m)에는 약 72건 중 약 18건이었다(죽도↔인구, 큰풀안↔작은풀안,
     남애1리↔남애3리, 거진1리↔거진11리, 전촌↔나정 등).
5. **공개 해수욕장 view 우선순위: 평면 detail 값 → `visitor_info.beach` → 대표 원천 원문.** 평면 값
   (`facility_info.beach_kind`·`beach_width_m`·`beach_length_m`, `phones[0]`)은 운영자 override가 쓰는 자리라 먼저다 —
   `visitor_info`는 원천 소유라 override 대상이 아니므로(ADR-126 개정) 원천 묶음을 앞에 두면 운영자 수정이 가려진다.
   해양수산부 변환기는 평면 `beach_kind`(특징과 같은 원문)만 쓰고 폭·길이·연락처 평면 키·`phones`는 쓰지 않으므로, override가
   없으면 typed 값이 나온다. nullable `related_site_name`·`related_site_url`을 더한다(additive, 평면 대응 없음).
   `/v1/features/{id}`의 `visitor_info`도 같은 값을 낸다(user·admin OpenAPI additive). `beach` 묶음은 `source=mof_beach`일
   때만 허용된다(모델 검증). 특징·사이트 이름·비상연락처의 "없음"·"미상"은 값이 아니다(원문은 raw에 남는다).
   - **대표 원천이 해양수산부(`python-khoa-api`/`khoa_beaches`)면 셋째 단계(원문 대체 조회)를 하지 않는다(리뷰
     2026-11-30).** 원문은 원천 값 그대로("없음", 폭 0.0)라 대체 조회가 변환기가 거른 값을 되살렸다. 그 원천의 쓸 수 있는
     값은 이미 typed `visitor_info.beach`·평면 `beach_kind`에 있다. 대표는 공개 row가 `feature_primary_sources` →
     `provider_datasets`로 읽는다(PK 조회). 다른 원천(옛 모양 원문 `beachWid` 등)은 종전대로 대체 조회한다. 시험은
     변환기가 실제로 만든 저장값·원문으로 공개 row를 만든다(`test_public_views_router.py`).
6. **주기·스위치는 바꾸지 않는다.** 월간 schedule(매월 4일 04:55 KST)이 목록·제원 변화 속도에 맞다. 새 kill
   switch env는 두지 않는다 — Feature 적재 schedule은 `default_status=STOPPED`로 생기고 운영자가 Dagster에서 켠
   상태(instigator)가 정본이며(schedules.py), 끄는 것도 그 토글이다. env를 더하면 같은 사실의 정본이 둘이 된다.
   새 원천 호출·새 Manager compose 배선도 없다(같은 서비스키·같은 오퍼레이션).

## 결과

- 긍정: 공개 해수욕장 view의 폭·길이·비상연락처가 처음으로 채워진다. PinVi는 `/v1/features/{id}`의
  `visitor_info.beach` 또는 `/v1/public/beaches`에서 같은 원문을 읽는다. 표시 이름이 실제 이름이 되고, "원천명+해수욕장"
  TourAPI 짝 122건이 검토 큐 임계값을 넘는다("+해변" 짝 57건은 접미 전후 모두 큐 밖 — 결정 4).
- 공개 계약: user·admin OpenAPI가 additive로 바뀐다(service 불변). **PinVi user·admin(pair) exact 재vendor PR이
  필요하고, 회전보다 먼저 머지한다** — #1590 이후 pinned pair 회전은 Map 바이트와 PinVi vendor가 같아야
  rotation-preflight를 통과한다. 런타임은 배포 순서와 무관하다(모르는 필드·enum 값 무시 규칙).
- 부정·남은 위험:
  - **표시 이름 변경으로 dedup 검토 후보가 늘어난다**(자동 병합은 없다 — `THRESHOLD_AUTO`는 표시만). 관리자가
    해수욕장 쌍을 병합하면 `core.scoring`이 남길 Feature 행(master)을 고르고(TourAPI 30 > khoa 25 — 행 선정일 뿐),
    **base는 ADR-133의 대표 = 두 원천 중 먼저 붙은 primary 연결이 쓴다.** 해양수산부 연결이 먼저면 base는 해양수산부
    값(`place_kind=beach`, 공개 해수욕장 목록에 남는다)이고 TourAPI의 소개·이미지 등 방문 안내는 보조 관측으로만 간다.
    TourAPI 연결이 먼저면 `place_kind=tourapi_attraction`이 되어 **공개 해수욕장 목록에서 빠지고**, 해양수산부의
    `visitor_info.beach`(폭·길이·비상연락처)는 보조 관측으로만 남아 공개되지 않는다(보조 안내 공개는 ADR-133
    `T-SECONDARY-VISITOR-INFO`). 어느 쪽이 될지는 쌍마다 연결 시각에 달려 있어 운영자가 화면에서 예측하기 어렵다.
    그래서 **`T-BEACH-MERGE-OWNERSHIP`이 끝나기 전에는 해수욕장 쌍(범주 `01050100`, 해양수산부↔TourAPI)을 병합하지
    않는다**(운영 지침 — `docs/runbooks/beach-merge-hold.md`, 검토 큐 항목은 `pending`으로 둔다).
    해수욕장 병합의 대표·공개 목록 소속 결정은 그 후속이다. 배포 전 확인 질의는 `docs/tasks-acceptance.md`
    `T-MOF-BEACH-129`.
  - 공개 해수욕장 view는 여전히 `place_kind='beach'`만 본다 — TourAPI에만 있는 해수욕장(prod 393건 중 해양수산부와
    짝이 없는 것)은 나오지 않는다. 목록을 범주(`01050100`) 기준으로 넓힐지는 제품 결정이다.
  - 개장기간은 이 원천에 없다. 해수욕지수(KHOA 15142484, 개장 상태 `opnStat` 포함)·수질적합(15056705)은 후속
    후보이고 활용신청 여부는 확인하지 않았다.
- 배포: migration 없음. ADR-133 배포 뒤에 배포한다. 다음 월간 run(또는 수동 "지금 실행")이 275건을 한 번 다시 쓴다.
