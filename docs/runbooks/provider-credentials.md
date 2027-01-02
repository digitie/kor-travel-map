# 외부 서비스 API 키 관리

관리 화면의 **설정 > 비밀번호·키**에서 외부 서비스 API 키를 저장, 교체, 삭제한다. DB에는 암호문만 남는다.
공통 규칙은 kor-travel-common `docs/standards/admin-console.md`의 AC-16이다.

## 대상

| 이름 | 쓰는 곳 | 환경 변수 |
|---|---|---|
| `data_go_kr_service_key` | Dagster 수집 | `KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY` |
| `seoul_open_data_api_key` | Dagster 수집(서울 책방) | `KOR_TRAVEL_MAP_SEOUL_OPEN_DATA_API_KEY` |
| `enckc_api_key` | Dagster 수집(한국민족문화대백과사전) | `KOR_TRAVEL_MAP_ENCKC_API_KEY` |
| `place_research_api_key` | API의 장소 조사 | `KOR_TRAVEL_MAP_PLACE_RESEARCH_API_KEY` |

- 저장한 값이 있으면 그 값을 쓰고, 없으면 환경 변수의 값을 쓴다. 삭제하면 환경 변수로 돌아간다.
- 바꾼 값은 저장한 API 프로세스에서 바로, 다른 프로세스에서 30초 안에 쓴다. 이미 시작한 외부 호출은 전에
  읽은 키로 끝난다.
- API 프로세스는 Dagster의 환경 변수를 보지 못한다. 그래서 Dagster만 쓰는 키는 저장한 값이 없으면 화면에
  "저장 안 함"으로 나온다. 환경 변수가 실제로 있는지는 화면이 확인하지 못한다.
- 서울 책방 수집은 공공데이터포털 키도 함께 확인한다. 그 키가 없거나 읽을 수 없으면 서울 책방도 멈춘다
  (T-SEOUL-BOOKS-KEY).
- 저장, 삭제, 재암호화는 `ops.provider_credential_events`에 이름, 동작, 사용자, 시각만 남는다.

## 암호화 키

488부터 저장과 확인을 kor-travel-common의 `provider_keys`가 한다. 이미 저장한 값과 암호화 키는 그대로 쓴다.

`KOR_TRAVEL_MAP_CREDENTIAL_ENCRYPTION_KEY`를 API와 Dagster code server에 같은 값으로 넣는다. 서버에서 만들어
비밀값 파일에 바로 넣고 화면에 출력하지 않는다. 만드는 함수는 `SecretCipher.generate_key()`다.

**암호화 키는 DB 백업과 따로 보관한다.** 잃으면 저장한 값을 읽을 수 없고, 백업과 함께 두면 암호화한 뜻이
없다.

| 상태 | 저장 | 이미 저장한 키 | 저장하지 않은 키 |
|---|---|---|---|
| 암호화 키 없음 | 503 `SECRET_KEY_MISSING` | 읽을 수 없음. 쓰는 작업이 실패한다 | 환경 변수의 값을 쓴다 |
| 다른 암호화 키 | 된다 | 읽을 수 없음. 쓰는 작업이 실패한다 | 환경 변수의 값을 쓴다 |
| 형식이 틀린 암호화 키 | API와 Dagster가 시작하지 않는다 | | |

읽을 수 없는 키는 화면에 오류로 보인다. 올바른 암호화 키를 다시 넣거나, 저장한 값을 삭제하고 새로 저장한다. 환경
변수의 값으로 몰래 대신하지 않는다.

## 암호화 키 교체

값은 쉼표로 구분한 목록이다. 첫 키로 암호화하고 모든 키로 읽는다.

1. 새 키를 목록 **뒤**에 더해 API와 Dagster에 모두 배포한다.
2. 새 키를 **앞**으로 옮겨 모두 배포한다.
3. API 컨테이너에서 `python -m kortravelmap.infra.provider_credentials rotate`를 실행한다. 바꾼 개수만
   출력한다. 한 개라도 읽지 못하면 아무것도 바꾸지 않는다.
4. 옛 키를 목록에서 빼고 배포한다.

1번을 건너뛰면 아직 옛 설정인 프로세스가 새 키로 암호화한 값을 읽지 못한다.

## DB 이전을 먼저 하기

**DB 이전은 앱을 재구축하기 전에 별도 컨테이너로 먼저 한다.** 운영 API는 시작할 때 DB를 올리지 않는다. 이미지와 DB의 schema
head가 다르면 멈춘다. 이전이 끝나지 않았거나 실패했을 때 앱이 재시작을 되풀이하지 않게, 결과를 본 뒤 앱을 띄운다.

1. 앱을 멈추기 전에 서버 키를 확인한다([access-keys.md](access-keys.md) §서버 키). 새 migration이 멈추는 조건도 이때 본다.
   한 트랜잭션이라 마지막 migration이 멈추면 앞의 것까지 모두 되돌아간다.
2. 도는 run과 대기 중인 run이 0인 것을 보고 Dagster와 API를 멈춘다.
3. **새 API 이미지로** 아래를 실행한다. `KOR_TRAVEL_MAP_PG_DSN` 한 줄만 담은 권한 600 임시 파일을 쓰고 끝나면 지운다.
   운영 `.env`를 통째로 넘기지 않는다. 오래 걸릴 수 있으니 접속이 끊겨도 계속 돌게 `-d`로 띄우고, 도중에 멈추지 않는다.

   ```bash
   docker run -d --name map-db-upgrade --network <DB 네트워크> --env-file <DSN만 담은 임시 파일> \
     -e KOR_TRAVEL_MAP_ALEMBIC_USE_SCHEMA_OWNER_ROLE=true \
     --entrypoint /bin/sh <새 API 이미지> \
     -ec '/usr/local/bin/python -I -m alembic upgrade head
          /usr/local/bin/python -I -m kortravelmap.infra.runtime_privileges'
   docker logs -f map-db-upgrade
   docker wait map-db-upgrade   # 종료 코드. 0이어야 한다
   docker rm map-db-upgrade
   ```

   둘째 명령은 새 표의 권한을 맞춘다. 빼면 앱이 새 표를 읽지 못한다. 끝난 컨테이너는
   꼭 지운다. 남기면 `docker inspect`에 접속 문자열이 보이고 다시 돌릴 때 이름이 겹친다.
4. 종료 코드가 0이고 DB의 `alembic_version`이 새 head인 것을 본 뒤 앱을 재구축한다. `alembic`은 한
   트랜잭션이라 실패하면 모두 되돌아가고, 이때는 이전 이미지를 그대로 다시 띄울 수 있다. 둘째 명령만 실패했으면 그것만 다시
   돌린다.

## 이전 이미지로 되돌리기

API는 이미지와 DB의 schema head가 다르면 시작하지 않는다. 어디까지 내릴지는 돌아갈 이미지로 정한다.

- **485 이미지로 돌아갈 때:** 목적지는 `485_forest_overlap_pause`다. **486부터 489까지는 한 번에 나가므로 그 배포를 되돌릴 때의
  목적지가 이것이다.** 저장한 키와 바꾼 수집 주기는 옛 표의 모양으로 돌아간다. 수집 부하 기록과 외부에 발급한 키의 사용량은
  사라진다. 만료나 한도를 정한 외부 키가 있으면 멈춘다([access-keys.md](access-keys.md) §되돌리기). 숲·산 자료의 등록이 다시
  켜지지만 갱신 정책은 꺼진 채로 만들어진다. 인허가 식별값이 함께 돌아가므로
  [mois-authority-identity.md](mois-authority-identity.md) §되돌리기를 먼저 읽는다. 아래 1번은 필요 없다. 484 이하로 내릴 때도
  여기를 지난다.
- **484 이미지로 돌아갈 때:** 아래 명령의 목적지를 `484_provider_credentials`로 바꾼다. 485의 색인만 지워지고
  저장한 키는 남으므로 1번은 필요 없다.
- **그보다 이전 이미지로 돌아갈 때:** 아래 그대로 483까지 내린다. 저장한 키가 지워진다.

**488 앞뒤의 이미지를 함께 띄우지 않는다.** 서로의 표를 읽지 못한다. 새 이미지를 모두 내리고, DB를 내린 뒤, 이전 이미지를
띄운다.

어느 쪽이든 485가 끈 숲·산 자료의 갱신 정책은 꺼진 채로 남는다([common-dagster.md](common-dagster.md) §숲·산 자료 수집 정지).

1. 관리 화면에서 저장한 키의 **이름**을 적어 둔다. 내리면 값도 기록도 남지 않는다.
2. 새 run이 시작되지 않게 하고 실행 중인 run이 0인 것을 본 뒤 Dagster code-server를 멈춘다. 그다음 API를
   멈춘다. 표가 없는 동안 새 Dagster가 돌면 이 키를 쓰는 수집은 환경 변수로 대신하지 않고 실패한다.
3. **새 API 이미지로** 아래를 실행한다. 네트워크와 DSN은 migration one-shot과 같게 준다. 운영 `.env`를 통째로
   넘기지 말고, `KOR_TRAVEL_MAP_PG_DSN` 한 줄만 담은 권한 600 임시 파일을 만들어 쓰고 끝나면 지운다.
4. 이전 API 이미지로 `kortravelmap.infra.runtime_privileges`를 실행한다. 내리면서 다시 만든 표의 권한을 맞춘다. 명령은 위
   "DB 이전을 먼저 하기" 3번에서 `alembic` 줄만 뺀 것이다.
5. 이전 이미지를 띄운다. `KOR_TRAVEL_MAP_MIGRATION_EXPECTED_HEAD`는 띄우는 이미지의 schema head와 같아야 한다. 다르면 API가
   시작하지 않는다. Manager는 재구축할 때 이미지에서 읽어 넣는다.

```bash
docker run --rm --network <DB 네트워크> --env-file <DSN만 담은 임시 파일> \
  -e KOR_TRAVEL_MAP_ALEMBIC_USE_SCHEMA_OWNER_ROLE=true \
  --entrypoint /bin/sh <새 API 이미지> \
  -c 'exec /usr/local/bin/python -I -m alembic downgrade 483_cluster_notice_points'
```

`--entrypoint`를 빼면 이미지의 기본 entrypoint가 인자를 무시하고 서버를 띄운다.

483까지 내리면 저장한 키와 변경 기록이 지워지고 앱은 환경 변수의 값으로 돌아간다. 다시 올린 뒤에는 키를 새로 저장한다. 483
아래로는 내릴 수 없다.
