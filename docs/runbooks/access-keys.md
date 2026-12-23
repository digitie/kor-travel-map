# 접근 키 관리

Map API는 접근 키를 두 가지로 나눈다. 저장, 확인, 화면의 규칙은 kor-travel-common이 갖고
([api-callers.md](https://github.com/digitie/kor-travel-common/blob/main/docs/runbooks/api-callers.md)),
여기에는 Map에서 하는 일만 적는다.

| 종류 | 쓰는 곳 | 보관 | 할 수 있는 일 |
|---|---|---|---|
| 외부에 발급한 키 | `X-Kor-Travel-Map-Api-Key` 헤더 | DB에 해시만 | 공개 읽기(`public:read`)만 |
| 서버 키 | `X-Kor-Travel-Map-Service-Token`, `X-Kor-Travel-Map-Ops-Token` | 환경 변수 | 키마다 정해진 일 하나 |

외부에 발급한 키로는 어떤 헤더에 넣어도 관리, 운영, 서버 전용 경로를 부를 수 없다. 서버 키와 값이 같은 키도 외부 키로 받지
않는다. 둘 다 `test_access_keys.py`가 모든 경로를 돌며 확인한다.

## 외부에 발급한 키

관리 화면의 **설정 > 비밀번호·키**에서 발급, 바꾸기, 폐기, 사용량 보기를 한다. 관리자만 바꿀 수 있고 조회자는 보기만 한다.

- 원문은 발급 결과 창에서 한 번만 보인다. 닫으면 다시 볼 수 없으니 새로 발급한다.
- 만료일과 분·하루 한도를 정할 수 있다. 비우면 제한이 없다. **우리 앱끼리 쓰는 키는 만료와 한도를 비운다.**
- 489를 적용하기 전에 발급한 키는 만료와 한도 없이 그대로 쓴다.
- 발급, 바꾸기, 폐기는 처리한 API 프로세스에서 바로 적용된다.
- 사용량은 날짜와 경로별 호출 수이며 90일 동안 남는다. 화면에는 최근 30일이 나온다.
- 키 목록을 아직 읽지 못한 동안 외부 키 요청은 503과 `Retry-After`를 받는다. 서버 키는 DB와 상관없이 된다.

| 거절 | 응답 |
|---|---|
| 키가 없음, 틀림, 폐기됨, 만료됨 | 401 |
| 정한 사이트가 아님, 권한이 없음 | 403 |
| 한도를 넘음 | 429와 `Retry-After` |

Map은 키를 헤더로만 받는다. 그래서 화면에는 서버에서 쓰는 키만 있고 웹사이트용 키는 없다.

## 서버 키

운영 설정(`KOR_TRAVEL_MAP_API_PROFILE=production`)에서는 32자보다 짧거나 `change-me`처럼 예시로 보이는 값이 하나라도 있으면
API가 시작하지 않는다. 오류에는 환경 변수 이름과 사유만 나온다. 해시로 넣는 키(`…_TOKEN_SHA256`)는 원문을 알 수 없어 형식만
본다.

**배포할 때 키를 먼저 확인하고 migration은 그 뒤에 한다.** migration을 끝낸 다음 API가 시작하지 않으면, 이전 이미지로 돌아갈 때
DB도 내려야 한다.

1. 지금 앱을 멈추기 전에, compose의 API 이미지를 새 이미지로 지정하고 아래 명령만 돌린다. DB에는 접속하지 않고 값도 출력하지
   않는다. 설정 파일을 `docker run --env-file`로 바로 주지 않는다. compose가 더하는 값이 빠지고 따옴표도 다르게 읽는다.

   ```bash
   docker compose run --rm --no-deps \
     --entrypoint /usr/local/bin/python <API 서비스> -I -m kortravelmap.api.settings_check
   ```

   `--entrypoint`를 빼면 이미지의 기본 entrypoint가 인자를 무시하고 서버를 띄운다.

2. 문제가 나오면 `환경 변수 이름: 사유`를 보고 설정을 고친 뒤 다시 돌린다. `too_short`는 32자보다 짧은 값, `example_value`는
   예시로 보이는 값, `bad_characters`는 헤더에 실을 수 없는 글자가 있는 값이다. 여러 설정을 함께
   본 오류는 사유만 나올 수 있다.
3. `API runtime settings are valid`가 나오면 앱을 멈추고 DB를 옮긴다([provider-credentials.md](provider-credentials.md) §DB 이전을
   먼저 하기).

API 컨테이너도 시작할 때 같은 확인을 한다.

### 멈추지 않고 바꾸기

지금 키와 다음 키를 함께 받는다. 다음 키의 이름은 끝에 `_NEXT`를 붙인 것이고 권한은 지금 키와 같다.

1. 새 키를 `…_NEXT`에 넣고 Map API를 배포한다.
2. 부르는 쪽이 새 키를 쓰게 한다.
3. `/metrics`의 `kor_travel_map_service_token_requests_total`에서 그 키의 `slot="current"`가 더 늘지 않는지 본다.
4. 새 키를 원래 이름으로 옮기고 `…_NEXT`를 비워 배포한다.

지금 키 없이 `…_NEXT`만 있거나 다른 권한의 키와 값이 같으면 시작하지 않는다. cache target principal의 다음 키는 JSON 항목의
`next_token_sha256`이다. 다음 키를 받는 이름은 `packages/kor-travel-map-api/.env.example`에 있다.

## 되돌리기

옛 이미지는 만료와 한도를 모른다. 그런 조건을 정한 사용 중인 키가 있으면 `alembic downgrade 488_common_admin_tables`가 아무것도
바꾸지 않고 멈춘다. 이전 이미지로 돌아갈 때는 485까지 내리며 이때도 여기서 멈춘다. 그 키를 폐기하거나 조건을 비운 뒤 다시 내린다. 내리면 사용량 기록은 지워지고 키는 남는다. 명령을 실행하는
방법은 [provider-credentials.md](provider-credentials.md) §이전 이미지로 되돌리기와 같다.

`KOR_TRAVEL_MAP_API_PUBLIC_API_KEY_CACHE_TTL_S`는 없앴다. 설정에 남아 있으면 배포할 때 지운다.
