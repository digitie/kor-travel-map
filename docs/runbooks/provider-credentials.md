# 외부 서비스 API 키 관리

관리 화면의 **설정 > 비밀번호·키**에서 외부 서비스 API 키를 저장, 교체, 삭제한다. DB에는 암호문만 남는다.
공통 규칙은 kor-travel-common `docs/standards/admin-console.md`의 AC-16이다.

## 대상

| 이름 | 쓰는 곳 | 환경 변수 |
|---|---|---|
| `data_go_kr_service_key` | Dagster 수집 | `KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY` |
| `seoul_open_data_api_key` | Dagster 수집(서울 책방) | `KOR_TRAVEL_MAP_SEOUL_OPEN_DATA_API_KEY` |
| `place_research_api_key` | API의 장소 조사 | `KOR_TRAVEL_MAP_PLACE_RESEARCH_API_KEY` |

- 저장한 값이 있으면 그 값을 쓰고, 없으면 환경 변수의 값을 쓴다. 삭제하면 환경 변수로 돌아간다.
- 바꾼 값은 저장한 API 프로세스에서 바로, 다른 프로세스에서 30초 안에 쓴다. 이미 시작한 외부 호출은 전에
  읽은 키로 끝난다.
- API 프로세스는 Dagster의 환경 변수를 보지 못한다. 그래서 Dagster만 쓰는 키는 저장한 값이 없으면 화면에
  "저장한 값 없음"으로 나온다. 수집이 멈췄다는 뜻이 아니다.
- 저장, 삭제, 재암호화는 `ops.provider_credential_events`에 이름, 동작, 사용자, 시각만 남는다.

## 암호화 key

`KOR_TRAVEL_MAP_CREDENTIAL_ENCRYPTION_KEY`를 API와 Dagster code server에 같은 값으로 넣는다. 서버에서 만들어
비밀값 파일에 바로 넣고 화면에 출력하지 않는다. 만드는 함수는 `SecretCipher.generate_key()`다.

**이 key는 DB 백업과 따로 보관한다.** key를 잃으면 저장한 값을 읽을 수 없고, 백업과 함께 두면 암호화한 뜻이
없다.

| 상태 | 저장 | 이미 저장한 키 | 저장하지 않은 키 |
|---|---|---|---|
| key 없음 | 503 `SECRET_KEY_MISSING` | 읽을 수 없음. 쓰는 작업이 실패한다 | 환경 변수의 값을 쓴다 |
| 다른 key | 된다 | 읽을 수 없음. 쓰는 작업이 실패한다 | 환경 변수의 값을 쓴다 |
| 형식이 틀린 key | API와 Dagster가 시작하지 않는다 | | |

읽을 수 없는 키는 화면에 오류로 보인다. 올바른 key를 다시 넣거나, 저장한 값을 삭제하고 새로 저장한다. 환경
변수의 값으로 몰래 대신하지 않는다.

## 암호화 key 교체

값은 쉼표로 구분한 목록이다. 첫 key로 암호화하고 모든 key로 읽는다.

1. 새 key를 목록 **뒤**에 더해 API와 Dagster에 모두 배포한다.
2. 새 key를 **앞**으로 옮겨 모두 배포한다.
3. API 컨테이너에서 `python -m kortravelmap.infra.provider_credentials rotate`를 실행한다. 바꾼 개수만
   출력한다. 한 개라도 읽지 못하면 아무것도 바꾸지 않는다.
4. 옛 key를 목록에서 빼고 배포한다.

1번을 건너뛰면 아직 옛 설정인 프로세스가 새 key로 암호화한 값을 읽지 못한다.

## 이전 이미지로 되돌리기

484 이전 이미지는 schema head가 다르면 시작하지 않는다. 앱을 멈춘 뒤 **새 이미지로** 다음을 실행하고 이전
이미지를 띄운다. 실행 조건(DSN, schema owner 역할)은 migration one-shot과 같다.

```bash
python -m alembic downgrade 483_cluster_notice_points
```

저장한 키와 변경 기록이 지워지고 앱은 환경 변수의 값으로 돌아간다. 다시 올린 뒤에는 키를 새로 저장한다. 483
아래로는 내릴 수 없다.
