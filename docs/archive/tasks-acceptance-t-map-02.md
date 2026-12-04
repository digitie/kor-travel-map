# tasks-acceptance 아카이브 — `T-MAP-02` (완료)

> `T-MAP-02`의 해제 조건 원문이다. 절은 닫혔고, live 문서
> [`../tasks-acceptance.md`](../tasks-acceptance.md)가 220 KiB(225,280 bytes)
> 상한에 닿아 `docs/tasks-rule.md` §8대로 분리했다(2026-12-04).
>
> **본문은 바이트 단위로 보존했다** — 옮기기만 했고 한 글자도 고치지 않았다
> (파일 끝 빈 줄만 하나로 정규화).
>
> **분리 전에 쟀다.** `scripts/archive_task_ledger_section.py`가 확인한 것:
> 이 절의 fence 마커 0개(짝), 시작·끝 경계 모두
> fence 밖, 그리고 옮긴 뒤 두 파일의 `parse_checkboxes` 결과 합이 옮기기 전과
> **다중집합으로 같음**. 2026-09-13에 제목 기준으로 원장을 통째로 쪼개려다
> 되돌린 적이 있는데, 그때 깨진 것이 바로 이 성질이다.
>
> 과거 검색은 `rg <패턴> docs/archive/`.

## T-MAP-02

**2026-10-19 현재 설치 수용 완료.** 과거 첫 배포 generation UUID는 미회수다.
현 source e937b38d + API/CS image digest/CID/StartedAt과 실제 설치 timeout 관련3파일
hash를 배포세대 증거로 채택했다. 새 UUID 생성·재배포는 없다.
[직접 인증3건과 수용 범위](/docs/reports/2026-10-19-installed-timeout-acceptance.md)를 따른다.
아래 원래 해제 조건 중 첫 시점 UUID의 소급 증명은 하지 않으며 현재 설치 수용으로 대체한다.
장애 drill은 아래 기존 규정대로 외부 운영 추적이다.


geo·transport REST client의 단일 float timeout을 connect/read로 분리한다(ADR-110 결정 3). 의존: 설계 §13은 MGR →
(TRN/WEA/GEO) → MAP 순서이나 Map의 connect 분리는 Manager·Track 1 변경과 코드 의존이 없어 병렬 착수를 **제안**한다
(ADR-110 열린 결정 6, 소유자 확인 — 본 문서가 확정하지 않는다). 실제 선행은 **T-GR-00-LEDGER**(journal 분리 —
journal이 상한 225,280 B에 ≈1.3 KB 안쪽이라 코드 PR의 journal 항목(`scripts/check_journal_update.py`가 요구)이
`test_every_docs_markdown_stays_within_readable_limit`를 넘긴다)이고, 같은 모듈 `src/kortravelmap/geocoding.py`를
T-GR-01(`dataset_version()` 메서드·`_RestReverseV2Response.dataset`·`GeoCallStats`·`ObservedReverseGeocoder` — 클래스
내부)과 수정하므로 둘 중 **늦은 PR이 리베이스**한다(충돌 범위는 모듈 상단 import와 새 모듈 수준 함수 자리뿐 — 생성
지점 8곳은 api/dagster/cli 쪽이라 겹치지 않는다). 배포 시점 제약 —
**첫 호스트 플립(transport 4a) 전** 배포. 플립 뒤에는 피호출자 다운이 RST가 아니라 timeout이라 이 변경 없이는 MOIS
run이 호출마다 10 s를 소모한다. 규모 S.

- 설정: `kor_travel_geo_connect_timeout_seconds`·`kor_travel_transport_connect_timeout_seconds`(기본 **4.0**(2026-10-15
  리뷰에서 2.0 → 4.0 — SYN 재전송 약 1 s·3 s, geo `_post` 무재시도, Manager compose 미전달; ADR-110 결정 3), 0.2~10,
  env `KOR_TRAVEL_MAP_KOR_TRAVEL_{GEO,TRANSPORT}_CONNECT_TIMEOUT_SECONDS`); 기존 `*_timeout_seconds`는 read·write·pool
  상한으로 의미만 좁힌다(값·env 불변) — 오늘 settings를 읽지 않는 네 곳(아래 (b)(c))도 이 두 필드를 읽게 된다. 팩토리가
  돌려주는 값은 `httpx.Timeout(settings.<x>_timeout_seconds, connect=settings.<x>_connect_timeout_seconds)` 꼴이다 —
  첫 위치 인자(기본값)가 read·write·pool을 덮는다. `httpx.Timeout(connect=…, read=…)`처럼 둘만 주면 httpx 0.28.1은
  `ValueError: … include a default, or set all four parameters explicitly`로 죽는다(3차 리뷰 실행 확인).
- 적용 지점(head `f7affea8`, 8 + 3): geo (a) settings를 읽는 `httpx.AsyncClient(timeout=<float>)` 4곳 —
  `packages/kor-travel-map-dagster/src/kortravelmap/dagster/resources.py:1073-1076`,
  `packages/kor-travel-map-api/src/kortravelmap/api/app.py:709-712`, `api/feature_update_service.py:527`,
  `api/routers/offline_uploads.py:1482`; (b) **timeout 인자 없음**(httpx 기본 5 s) 2곳 — `api/routers/admin_issues.py:276`·
  `:306`; (c) `timeout=10.0` **하드코딩** 2곳 — `packages/kor-travel-map-dagster/src/kortravelmap/dagster/offline_uploads.py:50-53`,
  `src/kortravelmap/cli/main.py:447`; transport — `packages/kor-travel-map-dagster/src/kortravelmap/dagster/provider_fetchers.py:357-361,431,455`.
  팩토리는 하나씩: geo `src/kortravelmap/geocoding.py`에 `geo_http_timeout(settings) -> httpx.Timeout`(httpx는
  TYPE_CHECKING-only 규약 `pyproject.toml:59-60`이라 함수 안 지역 import; api·dagster·cli가 이미 이 모듈을 import한다),
  transport는 `provider_fetchers.py:194` `_transport_connection` 옆 — 둘 다 settings에서 connect·read를 읽는다(복제 금지).
- 빨갛게 만드는 입력(두 층 + lint, 실제 네트워크에 기대지 않는다): (1) 단위 — 팩토리가 돌려주는 `httpx.Timeout`의
  `connect == settings.<x>_connect_timeout_seconds` ∧ `read == write == pool == settings.<x>_timeout_seconds`를 단언
  (설정 전파 + write/pool이 무한·임의값이 아님; 필드를 바꾸면 빨강). (2) 통합 — 로컬 `socket.listen(0)` 서버에 **사전
  connect N(≥3)건으로 accept 큐를 먼저 채운 뒤**(Linux는 `listen(0)`도 1~2건을 받으므로 채우지 않으면 첫 connect가
  성공해 read 상한까지 기다리는 '우연한 초록'이 된다) 측정 대상 connect를 보낸다 — SYN이 드롭돼 geo는
  `GeoRequestError`, transport는 fetcher 예외가 **connect + 0.5 s 안에** 난다(elapsed 단언); connect 분리를 빼면 read
  상한(10/30 s)까지 기다려 빨갛다. Linux(n150 게이트) 전제 — Windows 호스트는 backlog 동작이 다르다. non-routable
  주소는 러너의 라우팅·방화벽에 따라 RST·ICMP unreachable이 즉시 와 timeout 경로가 아니므로 **쓰지 않는다**;
  `httpx.MockTransport`로 `ConnectTimeout`을 즉시 던지는 픽스처는 timeout 값을 평가하지 않아 분리 전 코드로도
  초록이므로(항진명제) 쓰지 않는다; 'listen 없는 로컬 포트'는 RST라 역시 쓰지 않는다. (3) lint(`tests/lint`) — geo/transport client 생성(`KorTravelGeoRestClient(`를
  만드는 블록의 `httpx.AsyncClient(`·`_transport_connection` 호출자)의 `timeout=` 값이 팩토리 호출
  `geo_http_timeout(`/`transport_http_timeout(`이 아니면 빨강 — 리터럴·부재뿐 아니라 오늘의 `timeout=settings.kor_travel_geo_timeout_seconds`
  직접 전달(a 4곳)도 빨강(이름이 아니라 connect 분리라는 효과에 결박). 기존 read timeout 테스트는 그대로 초록.
- 동반 문서/문구(코드 PR에 함께): `.env.example:198,234` standalone 주석 + 새 env 키 2개; `dagster/assets.py:184`
  `GEO_HEAVY_POOL` docstring과 `settings.py:364-374` `mois_geocode_concurrency` 설명의 근거를 'n150 디스크 대기' →
  'odroid geo CPU 보호'로(ADR-110 결정 6; pool 술어·값 불변); `settings.py:509-519` `kor_travel_transport_base_url`
  설명의 "n150은 같은 호스트의 `http://127.0.0.1:14001`이다"를 "운영 origin은 Manager compose 기본값/root `.env`, 호스트는
  ADR-110"으로. journal·resume 갱신(`scripts/check_journal_update.py`).
- 해제 조건: 빨간 입력 (1)(2)(3) 초록 + CI green 머지 + **머지 뒤 첫 prod 배포**(배포 generation을 이 절에
  기록, 규약 §6). 여기까지가 `[x]`다 — ops 게이트는 종결 조건이 아니다.
- **소유자 결정(2026-10-15)**: 원래 조문은 "transport 플립 4a 전 배포"였다. transport(와 geo) 플립이 2026-10-14~15 이
  task보다 먼저 일어나 충족할 수 없게 됐고, 소유자가 "머지 뒤 첫 prod 배포"로 바꿨다(ADR-110 사실 갱신 절 5 (ㅁ)).
  그때까지 odroid 다운은 호출마다 read 상한(geo 10 s·transport 30 s)을 쓴다.
- 참고(배포 뒤 검증, 재적용을 견디는 축 아님 — 외부 추적, ADR-110 결정 7 drill 행): odroid 전원 off drill에서 MOIS
  run이 `mois_load_run_budget_seconds`(14,400 s)의 10 % 안에 FAILURE — 측정 시각·배포 generation을 함께 적는다. 키
  경로 curl smoke(`9-전`)는 connect timeout과 무관한 Manager/geo 플립 절차 항목이라 이 절에 두지 않는다.
