## 2026-12-23 — 외부 서비스 API 키를 관리 화면에서 저장

- **ADDED** 관리 화면 설정에서 외부 서비스 API 키 세 개를 저장, 교체, 삭제한다. DB에는 암호문만 둔다.
- **ADDED** `GET`·`PATCH /v1/admin/settings`. 값은 돌려주지 않는다.
- **ADDED** 환경 변수 `KOR_TRAVEL_MAP_CREDENTIAL_ENCRYPTION_KEY`(선택). 없으면 저장만 막히고 환경 변수의 키는 그대로 쓴다.
