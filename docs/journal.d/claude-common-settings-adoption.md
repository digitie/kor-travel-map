## 2026-12-17 — 공용 설정 구역·관리자 메뉴·기준 역할 채택

- 설정 화면의 공개 API 키·로그인 감사 표를 공용 `PublicApiKeyPanel`·`AuthEventTable`로 바꿨다. 응답 봉투·`public_api_key_id`·폐기 Idempotency-Key는 어댑터(`src/api/adminSettings.ts`)에 두고, 감사 `denied`·`failed`는 공용 행의 실패로 바꾼다. 폐기 뒤 목록을 다시 받은 다음 끝내 포커스가 결과 안내에 남는다(mocked e2e `settings.spec.ts`가 900ms 지연으로 고정).
- 기준 역할(`viewer` ⊂ `operator` ⊂ `admin`)을 더했다. BFF가 `KOR_TRAVEL_MAP_ADMIN_SESSION_ROLES`를 `X-Kor-Travel-Map-Roles`로 넘기고, API는 route policy `operator` route 안에서 method 기본 등급과 `ADMIN_ROLE_OVERRIDES`로 판정한다. production은 헤더가 없거나 틀리면 403이다. `GET /v1/admin/me` 추가(OpenAPI 갱신).
- rail은 공용 `buildAdminMenu`로 만들고 `railTone="brand"`를 켰다. rail 안 Map 부품은 `kt-` 유틸리티로 옮기고, rail 범위에서 Map 의미 토큰·shadcn alias를 rail 값으로 다시 계산한다. 하단에 `AdminIdentity`.
- 공용 UI 1.5.0·Python 1.7.0은 아직 배포 전이다. Python은 후보 커밋 `03be919`로 임시 고정했고 vendor tgz는 바꾸지 않았다.
- 다음: 공용 1.5.0/1.7.0 배포 뒤 vendor tgz·lock integrity·`common-artifacts.json`·Python 태그 고정을 바꾸고 `gen:types`·전체 프런트엔드 게이트를 다시 돌린다.
