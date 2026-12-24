# Map 관리자 계정과 비밀번호

관리 화면의 **설정 > 비밀번호·키**에서 관리자가 계정을 더하고 권한을 바꾸고 멈춘다. 결정은 [ADR-140](adr/140-admin-accounts.md)에 있다.

- 권한은 둘이다. 관리자는 모든 것을 한다. 운영자는 조회, 수집, 검수, 작업 실행을 하고 삭제, 병합, 설정, 키, 계정, 로그인 기록은 다루지 못한다.
- 계정을 더하면 임시 비밀번호가 한 번만 보인다. 3일 안에 로그인해 바꿔야 다른 화면을 쓸 수 있다.
- 권한을 바꾸거나 계정을 멈추면 다음 요청부터 적용된다. 자기 계정은 멈추거나 관리자 권한을 뺄 수 없다.
- 운영자도 자기 비밀번호는 같은 화면에서 바꾼다.

`KOR_TRAVEL_MAP_UI_PASSWORD_DB`를 생략하면 설정한 계정 하나로 로그인하고 계정 추가와 비밀번호 교체는 할 수 없다. 준비 상태 조회는 200과 `state: "unconfigured"`로 답한다.
빈 값도 설정으로 간주한다. 활성화한 뒤에는 파일 누락, 권한 오류, 계정 불일치 시 로그인을 거부한다.

## 최초 준비

- 기존 `KOR_TRAVEL_MAP_UI_ADMIN_PASSWORD_HASH`에 `pbkdf2_sha256$반복수$salt$hash` 해시를 사용한다. salt와 32바이트 해시의 인코딩은 패딩 없는 Base64URL이다.
- `KOR_TRAVEL_MAP_UI_SESSION_SECRET`에는 독립적인 무작위 비밀을 유지한다. 계정은 `KOR_TRAVEL_MAP_UI_ADMIN_USERNAME`의 앞뒤 공백을 제거한 값이며 기본값은 admin이다.
- `KOR_TRAVEL_MAP_UI_ADMIN_USERNAME`은 첫 관리자의 이름이다. 저장소를 만들 때 쓴 이름과 다르면 로그인을 거부한다. 프록시가 외부 Host와 전달 헤더를 검증하고 덮어써야 한다. POST에는 허용된 Origin이 필수다.

Map 최종 standalone 이미지에는 초기화 모듈이 남지 않을 수 있다. 전체 의존성이 설치된 builder의 /app에서 초기화한다.

단일 호스트의 전용 영속 디렉터리 `/var/lib/kor-travel/map-ui/auth`를 컨테이너의 같은 경로에 읽기·쓰기로 연결한다.
UI 실행 사용자 node 소유, 모드 0700으로 준비한다. SQLite 저널도 함께 쓸 수 있도록 디렉터리 전체를 연결한다.
다른 서비스와 공유하거나 네트워크 파일시스템에 두지 않는다.

서버 시작 전에 동일 마운트와 계정 설정을 사용해 한 번만 실행한다.
Node 26과 해당 릴리스의 전체 UI 의존성이 있는 /app에서 node 사용자로 실행한다.

```sh
cd /app
umask 077
node --input-type=module <<'NODE'
import { initializePasswordStore } from "@kor-travel/ui/admin-password-rotation";
const actor = process.env.KOR_TRAVEL_MAP_UI_ADMIN_USERNAME?.trim() || "admin";
initializePasswordStore("/var/lib/kor-travel/map-ui/auth/password.sqlite", actor);
NODE
```

기존 파일은 덮어쓰지 않는다. 파일 소유자와 모드 0600을 확인하고 UI 서버에 다음 값을 설정한다.

```dotenv
KOR_TRAVEL_MAP_UI_PASSWORD_DB=/var/lib/kor-travel/map-ui/auth/password.sqlite
```

## 검증과 복구

로그인 후 `GET /api/auth/password`의 버전 0을 확인한다. 같은 경로에 JSON으로
`current_password`, `new_password`, `expected_version`을 POST한다.
10분 동안 처리 중이거나 거부된 시도 5건부터 429가 적용된다. 로그인 제한은 별도다.
비밀번호를 바꾸면 바꾼 기기만 이어서 쓰고 그 계정의 다른 세션은 끝난다. 버전 1과 새 로그인 성공, 이전 비밀번호 거부를 확인한 다음 초기 해시를 환경에서 제거한다.
재시작 후에도 같은 계정, 마운트, DB 경로와 새 로그인을 확인한다.

배포한 뒤에는 관리자로 `GET /api/auth/accounts`를 불러 `state`가 `ready`인지 본다. `unconfigured`나 `read_only`면 저장소의 경로나
권한이 빠진 것이다. 이전 버전으로 되돌리면 첫 계정만 로그인할 수 있다.

계정 여럿을 처음 배포할 때는 다음을 지킨다.

1. 배포 전에 값을 출력하지 않고 두 가지를 확인한다. 지금 웹의 `KOR_TRAVEL_MAP_ADMIN_SESSION_ROLES`가 비었거나 `admin`인지 본다.
   더 낮으면 첫 계정의 권한이 올라가므로 멈춘다. PinVi 컨테이너의 `PINVI_KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET`이 비었는지 본다.
   값이 있으면 Map의 비밀, 허용 주소와 맞아야 한다. 맞지 않으면 PinVi의 요청이 403으로 거절된다.
2. API를 먼저, 웹을 나중에 올린다. 되돌릴 때는 웹을 먼저, API를 나중에 되돌린다.
3. 운영자 계정은 둘 다 올린 뒤 만든다. 이전 API는 운영자의 삭제를 막지 않는다.

DB에는 해시와 감사 기록이 있다. 중지 상태에서 안전하게 백업하고 장애 시 같은 경로와 권한으로 복원한다.
이전 백업은 당시 비밀번호를 다시 활성화할 수 있다. 초기화 재실행이나 경로 해제로 복구하지 않는다.
