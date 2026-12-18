## 2026-12-17 — 공용 설정 구역·관리자 메뉴·기준 역할 채택

- 설정 화면의 공개 API 키·로그인 감사 표를 공용 `PublicApiKeyPanel`·`AuthEventTable`로 바꿨다. 응답 봉투·`public_api_key_id`·폐기 Idempotency-Key는 어댑터(`src/api/adminSettings.ts`)에 두고, 감사 `denied`·`failed`는 공용 행의 실패로 바꾼다. 폐기 뒤 목록을 다시 받은 다음 끝내 포커스가 결과 안내에 남는다(mocked e2e `settings.spec.ts`가 900ms 지연으로 고정).
- 기준 역할(`viewer` ⊂ `operator` ⊂ `admin`)을 더했다. BFF가 `KOR_TRAVEL_MAP_ADMIN_SESSION_ROLES`를 `X-Kor-Travel-Map-Roles`로 넘기고, API는 route policy `operator` route 안에서 method 기본 등급과 `ADMIN_ROLE_OVERRIDES`로 판정한다. production은 헤더가 없거나 틀리면 403이다. `GET /v1/admin/me` 추가(OpenAPI 갱신).
- rail은 공용 `buildAdminMenu`로 만들고 `railTone="brand"`를 켰다. rail 안 Map 부품은 `kt-` 유틸리티로 옮기고, rail 범위에서 Map 의미 토큰·shadcn alias를 rail 값으로 다시 계산한다. 하단에 `AdminIdentity`.
- 공용 UI·tokens 1.5.0(제작 `ddee232`, 카탈로그 `36d305b`)과 Python 1.7.0(`py-v1.7.0` = `ddee232`)으로 올렸다. vendor tgz·lock integrity·`common-artifacts.json`·프런트 정책 guard ref는 공용 `update_frontend_artifacts.py`로 바꿨다.
- common py 1.7.0의 운영 동작 표 운영자 확정(`resolution_actor`·`resolution_reason`, `resolved_by = 'operator'` CHECK, `ops_action_target_idx`, 새 감사 보호 함수)을 alembic `480_ops_action_resolution`으로 얼렸다(`store_patch_sql` 생성 결과 사이드카, 멱등). 475 사이드카는 sha256으로 고정하고, 단위 시험이 "475 + 480 = 고정한 common 저장 모양"을, 통합 시험이 head 뒤 patch 무변화와 운영자 확정 UPDATE를 본다. ACL 조정기 runtime 열 목록에 두 열을 더했다.
- 배포 결합: 새 API는 production에서 역할 헤더 없는 BFF 요청을 403으로 거부하므로 API와 UI 이미지를 함께 배포한다.
