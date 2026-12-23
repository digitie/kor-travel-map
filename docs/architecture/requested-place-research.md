# Pinvi가 요청한 장소의 AI 조사

Pinvi가 여행에 저장한 장소를 Map에 요청하면 Map은 정본 장소 UUID로 조사 한 건을 접수한다.
여행·사용자 정보는 받지 않는다. 접수 시점에는 외부 검색을 실행하지 않는다.
기존 장소와 방문 안내, 갤러리, 위키백과 연결은 읽기만 한다. 공개 상세 응답에도 조사 결과를 합치지 않는다.

## 접수

`POST /v1/service/features/{feature_id}/ai-research`는 본문과 쿼리 매개변수 없이 호출한다.
`X-Kor-Travel-Map-Service-Token` 헤더 한 개에 Pinvi 전용 토큰을 넣는다.
Map은 `KOR_TRAVEL_MAP_API_PINVI_AI_RESEARCH_TOKEN_SHA256`에 설정한 소문자 SHA-256 값과 대조한다.
권한은 `pinvi:ai-research:submit` 하나다. 설정이 없거나 토큰이 잘못되면 인증에 실패한다.
기존 조회 전용 자격 증명이나 공용 서비스 토큰을 재사용할 수 없다.

- 정본 UUID와 기존 별칭은 같은 행을 가리킨다. 활성·공개·유효 상태인 장소만 접수한다.
- 신규·중복 모두 202로 `data.feature_id`, `data.status`, `data.revision`과 `meta`를 반환한다.
  중복 요청은 완료·실패한 행도 재실행하지 않고 현재 상태를 돌려준다.
- 조회할 수 없는 장소는 404, 허용하지 않은 입력은 422다.
- 조사 행을 삭제한 뒤에는 Pinvi가 새로 요청해야 한다. 관리자 재조사로 행을 만들 수 없다.

## 관리자 API

기본 경로는 `/v1/admin/ai-research`다. 신뢰하는 관리자 프록시의 인증과 작업자 헤더가 필요하다.
로컬에서도 프록시 인증이 설정되지 않으면 거부한다. 두 삭제 작업에는 기존 파괴적 작업 허용 설정도 필요하다.

| 메서드 | 기본 경로 뒤에 붙일 경로 | 동작과 성공 응답 |
| --- | --- | --- |
| GET | 없음 | 이름 또는 UUID로 검색하는 `q`, 상태 `status`, `limit` 1~100, `offset`을 받는다. `data.items`와 `data.total`을 반환한다. |
| GET | `/{feature_id}` | 조사 상세와 현재 판을 나타내는 ETag를 반환한다. |
| PATCH | `/{feature_id}` | `{"result":{"description":"새 설명"}}`처럼 보낸 항목만 바꾼다. 명시한 null은 해당 값을 지운다. 갱신한 상세를 반환한다. |
| POST | `/{feature_id}/refresh` | 기존 완료·실패 건을 대기로 돌리고 202와 상세를 반환한다. |
| DELETE | `/{feature_id}` | 조사 결과와 종속 사진을 함께 삭제하고 200과 `data.feature_id`, `data.deleted=true`를 반환한다. |
| GET | `/{feature_id}/photos/{photo_id}` | 저장한 사진 바이트를 원래 미디어 유형으로 반환한다. 공유 캐시에 저장하지 않는다. |
| DELETE | `/{feature_id}/photos/{photo_id}` | 해당 장소의 사진 한 장만 삭제하고 200과 갱신한 상세를 반환한다. |

변경 요청에는 최신 `revision`을 큰따옴표로 감싼 강한 ETag를 `If-Match`에 보낸다.
누락은 428, 형식 오류는 422, 판 불일치는 412다. 판이 바뀌면 다시 읽고 편집 내용을 확인한다.
기존 요청이 없으면 404, 대기·실행 중이거나 비공개로 전환된 장소의 재조사는 409다.

조사 결과는 공통 `OpeningHours` 형식의 `opening_hours`, 설명 `description`, 후기 요약
`review_summary`, 폐업 여부 `closed`, 추천 메뉴 `recommended_menus`, 대표 메뉴
`signature_menus`, 입장료·숙박료 등 `prices`, 홈페이지 `homepage_url`, 예약 주소
`booking_urls`, 근거 주소 `sources`로 구성한다. 세 가격 목록의 항목은 이름 `name`과
선택 항목 `price`를 갖는다. 사진 목록에는 `photo_id`, `source_url`, `caption`, `content_type`이 있다.
촬영자·출처·이용 조건을 담은 설명은 사진과 함께 표시한다.

## 실행과 복구

이행 `479_place_ai_research`와 런타임 권한 조정을 마친 뒤 API 프로세스에서
`KOR_TRAVEL_MAP_API_AI_RESEARCH_WORKER_ENABLED=true`와 `KOR_TRAVEL_MAP_PLACE_RESEARCH_API_KEY`를
함께 설정한다. 키는 관리 화면에서 저장해도 된다([운영 절차](../runbooks/provider-credentials.md)). 기본값은 실행
중지다. 키가 없거나 읽을 수 없으면 선점하거나 시도 횟수를 올리지 않는다.

1. `feature.place_ai_research`의 요청 행이 작업 큐다. 프로세스마다 한 건씩
   `FOR UPDATE SKIP LOCKED`로 선점해 `queued`에서 `running`으로 전환한다.
   공개 상태를 다시 확인하고 원천 판과 작업 소유권을 기록한 뒤 연결을 반환한다.
2. `research_place(place, settings)`에 정본 UUID 문자열, 장소명, 분류, 주소, 좌표,
   확인된 원천 사진과 공개 갤러리의 `PlaceImage` 목록, 승인된 위키백과 주소를 넘긴다.
   검색에는 이름·분류·주소만 사용한다. 한 번의 실행 제한은 10분, 임대는 15분이다.
3. 소유권과 임대, 원천 공개 상태와 판이 유효할 때만 결과와 사진을 한 트랜잭션에서 확정한다.
   성공은 `completed`다. JPEG·PNG·WebP를 장당 5 MiB까지 최대 5장 저장한다.
   사진이 없으면 기존 사진을 유지한다. 일부만 받으면 같은 주소의 사진을 교체하고
   남은 자리에는 기존 사진을 순서대로 보존한다.
4. 실패하면 기존 결과와 사진을 유지한다. 1분, 2분 뒤 재시도하고 세 번째 실패에서
   `failed`로 바꾼다. 프로세스가 중단되면 임대 만료 후 다른 워커가 이어받는다.
   외부 오류 원문은 저장하지 않는다.
5. 대기·실행 중에는 결과 편집, 사진 삭제, 조사 삭제와 재조사를 모두 409로 거부한다.
   행 잠금 안에서 판과 상태를 확인하므로 진행 중인 작업은 유지된다. 조사 삭제는 종속 사진도 지운다.
   전역 시퀀스로 판을 발급하므로 같은 장소를 재접수해도 과거 변경 요청이 통과하지 않는다.
   관리자가 이후 명시적으로 재조사하면 새 결과가 수동 편집 값을 대체할 수 있다.
