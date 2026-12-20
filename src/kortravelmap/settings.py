"""``KorTravelMapSettings`` — 본 라이브러리 런타임 설정 (pydantic-settings v2).

본 모듈은 환경변수 ``KOR_TRAVEL_MAP_*``와 ``.env``에서 로딩되는 설정 클래스를
제공한다. 모든 secret은 ``SecretStr``로 보관되어 로그/repr 노출 방지.

ADR 참조
--------
- ADR-005 — 디버그 UI 인증 없음 + 내부망 전용
- ADR-007·ADR-118 — PostgreSQL 18 + PostGIS 3.6 + SQLAlchemy 2 async + asyncpg
- ADR-015 — S3 호환 객체 저장소 (RustFS 1차, MinIO/Ceph/R2 swap)
- ADR-019 — KST aware datetime
- ADR-030 — in-memory 캐시 금지 (``functools.cache`` 한정 narrow 예외)

외부 호출자 측 사용:
    >>> settings = KorTravelMapSettings(pg_dsn='postgresql+asyncpg://runtime:...@db/kor_travel_map')
    >>> settings.pg_dsn is not None
    True

Sprint 1 (본 PR#17) — minimum settings만. Provider key 등은 후속 sprint에
필요한 시점에 점진 추가.
"""

from __future__ import annotations

from importlib import metadata
from typing import Final, Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LogFormat = Literal["json", "console"]

# ``backup_last_success_warn_hours``의 기본값 — 숫자의 정본은 여기 하나다.
# ``infra.consistency``(F9)가 자기 kwarg 기본값으로 이 값을 초 환산해 읽는다. 코드
# 기본값과 env 기본값을 각자 적으면 갈라지고, 갈라진 뒤에는 조용한 쪽이 이긴다.
BACKUP_LAST_SUCCESS_WARN_HOURS_DEFAULT: Final[int] = 48

# ``feature_load_curation_lock_wait_seconds`` 기본값 — settings 없이 만든 client도 같은 값을 쓴다.
FEATURE_LOAD_CURATION_LOCK_WAIT_SECONDS_DEFAULT: Final[int] = 900
# ``feature_load_curation_lock_wait_total_seconds`` 기본값 — 한 적재가 fence 줄에서 쓰는 총 예산.
FEATURE_LOAD_CURATION_LOCK_WAIT_TOTAL_SECONDS_DEFAULT: Final[int] = 3_600


WIKIMEDIA_REPOSITORY_URL: Final = "https://github.com/digitie/kor-travel-map"
"""Wikimedia User-Agent의 연락처 — 공개 저장소 URL(개인 이메일 대신)."""


def _default_wikimedia_user_agent() -> str:
    """``kor-travel-map/<판> (+<공개 저장소 URL>)`` — 일반 클라이언트 이름(개인정보 없음)."""
    try:
        version = metadata.version("kor-travel-map")
    except metadata.PackageNotFoundError:  # pragma: no cover — 설치 없이 소스로 돌 때
        version = "0.2.0-dev"
    return f"kor-travel-map/{version} (+{WIKIMEDIA_REPOSITORY_URL})"


class KorTravelMapSettings(BaseSettings):
    """본 라이브러리 런타임 설정.

    환경변수 prefix는 ``KOR_TRAVEL_MAP_``. ``.env`` 파일은 권한 600 (``AGENTS.md
    §"DO NOT" #8``). secret 필드는 모두 ``SecretStr``로 wrap.

    Sprint 1 시점에는 PostgreSQL DSN + 객체 저장소 + 로깅 최소 필드만.
    Provider API keys는 Sprint 2부터 provider별 추가
    (``docs/external-apis.md`` §2 환경변수 카탈로그).
    """

    model_config = SettingsConfigDict(
        env_prefix="KOR_TRAVEL_MAP_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",  # 다른 prefix env (예: TRIPMATE_*) 침범 차단
        hide_input_in_errors=True,
        # **빈 env는 '값 없음'으로 읽는다.**
        #
        # compose는 자격증명을 `${X:-}`로 배선하므로 운영자가 `.env`를 채우지
        # 않아도 변수는 **항상 정의되고 값이 빈 문자열**이다. 그러면 pydantic이
        # `SecretStr("")`를 만들고, provider fetcher들이 공통으로 쓰는
        # `if secret is None:` 가드가 **배포 형상에서는 한 번도 발화하지 않는다**
        # (2026-09-19 적대 리뷰). 키 없는 스택이 빠른 실패 대신 무인증 상류
        # 호출을 내고, OpiNet처럼 run당 호출 예산이 있는 provider에서는 그
        # 예산만큼 헛돈다.
        #
        # 이 값은 **env에서 온 빈 문자열에만** 적용된다 — 코드가 명시적으로
        # 넘긴 ""는 그대로다. 그래서 "비어 있음"의 의미가 자리마다 갈리지 않는다.
        env_ignore_empty=True,
    )

    place_research_api_key: SecretStr | None = Field(
        default=None,
        repr=False,
        exclude=True,
        description="요청한 장소만 조사하는 GPT-6 Luna 인증 키",
    )

    # ── PostgreSQL (ADR-007) ─────────────────────────────────────────────
    pg_dsn: SecretStr | None = Field(
        default=None,
        description=(
            "SQLAlchemy 2 async DSN. 기본 DSN은 제공하지 않는다. API/Dagster "
            "운영 process에는 bootstrap/schema owner가 아닌 전용 runtime login DSN을 "
            "ignored EnvironmentFile 또는 vault에서 반드시 주입."
        ),
    )
    runtime_db_preflight_required: bool = Field(
        default=False,
        description=(
            "True면 API/Dagster runtime 기동 시 ADR-090의 실제 DB privilege "
            "boundary를 fail-closed로 검증한다. 배포 compose는 반드시 True를 주입하며, "
            "라이브러리 단위 테스트·명시적 engine 주입에는 기본 False를 유지한다."
        ),
    )

    # ── 객체 저장소 (S3 호환, ADR-015) ─────────────────────────────────
    object_store_endpoint_url: str | None = Field(
        default="http://127.0.0.1:12101",
        description=(
            "RustFS/MinIO/Ceph/R2 endpoint URL. 로컬 RustFS 표준 S3 API 예시는 "
            "``http://127.0.0.1:12101``이고 console은 ``http://127.0.0.1:12105``. "
            "``None``이면 AWS S3 기본 endpoint 사용."
        ),
    )
    object_store_bucket: str = Field(
        default="kor-travel-map",
        description="feature_files 저장 bucket 이름.",
    )
    object_store_region: str = Field(
        default="us-east-1",
        description="S3 호환 client region. RustFS/MinIO 로컬 기본은 ``us-east-1``.",
    )
    object_store_access_key_id: SecretStr | None = Field(
        default=None,
        description="S3 호환 access key ID. boto3 표준 chain도 사용 가능.",
    )
    object_store_secret_access_key: SecretStr | None = Field(
        default=None,
        description="S3 호환 secret access key.",
    )
    object_store_public_base_url: str | None = Field(
        default="http://127.0.0.1:12101/kor-travel-map",
        description="feature_files 공개 URL base. CDN/프록시 사용 시 해당 URL로 교체.",
    )
    object_store_prefix: str = Field(
        default="features",
        description="feature_files 객체 key prefix.",
    )
    offline_upload_bucket: str = Field(
        default="kor-travel-map-uploads",
        description="admin offline upload 원본 파일 보존 bucket (ADR-045 D-14).",
    )
    offline_upload_prefix: str = Field(
        default="offline-uploads",
        description="admin offline upload 원본 파일 객체 key prefix.",
    )
    offline_upload_max_bytes: int = Field(
        default=100 * 1024 * 1024,
        gt=0,
        description=(
            "admin offline upload 1개 파일 최대 크기(bytes). 라우터는 "
            "Content-Length 사전 차단과 실제 read 상한으로 이 값을 강제한다."
        ),
    )

    @property
    def object_store_access_key(self) -> SecretStr | None:
        """이전 문서 예시의 짧은 속성명 호환 alias."""
        return self.object_store_access_key_id

    @property
    def object_store_secret_key(self) -> SecretStr | None:
        """이전 문서 예시의 짧은 속성명 호환 alias."""
        return self.object_store_secret_access_key

    # ── kor-travel-geo REST API v2 (geocoding, ADR-006/044) ─────────────────
    kor_travel_geo_base_url: SecretStr | None = Field(
        default=None,
        description=(
            "kor-travel-geo REST 서비스 base URL (로컬 기본 예: ``http://127.0.0.1:12501``). "
            "``None``이면 정/역지오코딩 보강 비활성 (좌표만으로 적재). 호출 측이 "
            "이 URL로 ``httpx.AsyncClient(base_url=...)``를 만들어 "
            "``KorTravelGeoRestClient``에 주입한다 (python 패키지/DB 의존 없음)."
        ),
    )
    kor_travel_geo_timeout_seconds: float = Field(
        default=10.0,
        ge=0.2,
        le=30.0,
        description=(
            "kor-travel-geo REST 호출의 read·write·pool timeout seconds(ADR-110 결정 3). "
            "연결 수립 상한은 ``kor_travel_geo_connect_timeout_seconds``가 따로 정한다. "
            "모든 geo client는 ``kortravelmap.geocoding.geo_http_timeout``으로 두 값을 함께 읽는다."
        ),
    )
    kor_travel_geo_connect_timeout_seconds: float = Field(
        default=4.0,
        ge=0.2,
        le=10.0,
        description=(
            "kor-travel-geo TCP 연결 수립 timeout seconds(ADR-110 결정 3). geo는 다른 "
            "호스트(odroid)에 있어 그 호스트가 꺼지면 연결 거부(RST)가 아니라 무응답이다 — "
            "이 값이 없으면 호출마다 read 상한까지 기다린다. 기본 4초 — Linux는 SYN을 "
            "약 1초·3초에 재전송하므로 2초면 첫 재전송 하나만 기다리고, 이 상한을 다 쓴 "
            "연결 수립(ConnectTimeout)은 적재에서도 재시도하지 않아 과부하 순간의 느린 수립 "
            "한 번이 MOIS run 전체를 실패시킨다(상한 안에 실패로 끝난 수립 — 거부 등 "
            "ConnectError — 은 적재에서 재시도한다). Manager compose가 이 env를 넘기지 "
            "않으므로 기본값이 곧 운영 값이다. "
            "env ``KOR_TRAVEL_MAP_KOR_TRAVEL_GEO_CONNECT_TIMEOUT_SECONDS``."
        ),
    )
    kor_travel_geo_preflight_required: bool = Field(
        default=False,
        description=(
            "True면 기동 시 kor-travel-geo가 이 API key를 **실제로 받아들이는지** "
            "1회 호출로 확인한다. ``preflight()``는 형태만 보므로 다른 서비스의 키를 "
            "넣어도 통과한다 — 2026-08-13 prod 사고가 그것이었다(VWorld 키가 결선돼 "
            "geo가 401로 거부, 정/역지오코딩이 전부 실패하는 동안 preflight는 초록). "
            "키가 거부되면 기동을 막고(fail-close), geo에 도달하지 못하면 경고만 "
            "남기고 진행한다(fail-open) — geo는 별도 stack이라 그쪽 지연이 map 부팅 "
            "교착이 되면 안 되기 때문. ``kor_travel_geo_base_url``이 없으면 건너뛴다."
        ),
    )
    kor_travel_geo_api_key: SecretStr | None = Field(
        default=None,
        description=(
            "kor-travel-geo public endpoint 인증용 API key. Map backend는 이 값을 "
            "URL query가 아닌 ``X-KTG-API-Key`` header로만 보내며 admin role이나 "
            "trusted-proxy 권한을 요청하지 않는다."
        ),
    )

    @field_validator("wikipedia_user_agent")
    @classmethod
    def _wikimedia_user_agent_has_no_personal_contact(cls, value: str) -> str:
        """User-Agent에 이메일(``@``)·제어 문자를 싣지 않는다 — 연락처는 공개 저장소 URL이다."""
        if "@" in value:
            raise ValueError(
                "wikipedia_user_agent에는 이메일을 넣지 않는다(공개 저장소 URL을 쓴다)"
            )
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
            raise ValueError("wikipedia_user_agent에 제어 문자가 있다")
        return value.strip()

    @field_validator("kor_travel_geo_base_url")
    @classmethod
    def _validate_kor_travel_geo_base_url(
        cls,
        value: SecretStr | None,
    ) -> SecretStr | None:
        """Geo base URL에는 origin만 허용해 진단·경로 경계에 비밀을 두지 않는다."""
        if value is None:
            return None
        raw_value = value.get_secret_value()
        invalid_url = False
        parsed_port: int | None = None
        try:
            parsed = urlsplit(raw_value)
            # ``hostname``만 읽으면 잘못된 port 문자열은 지연 실패하므로 여기서 강제한다.
            parsed_port = parsed.port
        except ValueError:
            invalid_url = True
            parsed = None
        if (
            invalid_url
            or parsed is None
            or parsed.scheme not in {"http", "https"}
            or parsed.hostname is None
            or parsed.username is not None
            or parsed.password is not None
            or (parsed_port is not None and parsed_port == 0)
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(
                "kor_travel_geo_base_url은 userinfo/query/fragment/path가 없는 "
                "HTTP(S) origin이어야 합니다."
            )
        return SecretStr(raw_value.rstrip("/"))

    # ── Admin on-demand address/POI search ────────────────────────────────
    kakao_local_rest_api_key: SecretStr | None = Field(
        default=None,
        description=(
            "Admin curated feature place search용 Kakao Local REST API key. "
            "env ``KOR_TRAVEL_MAP_KAKAO_LOCAL_REST_API_KEY``."
        ),
    )
    naver_search_client_id: SecretStr | None = Field(
        default=None,
        description=(
            "Admin curated feature place search용 NAVER Search API client id. "
            "env ``KOR_TRAVEL_MAP_NAVER_SEARCH_CLIENT_ID``."
        ),
    )
    naver_search_client_secret: SecretStr | None = Field(
        default=None,
        description=(
            "Admin curated feature place search용 NAVER Search API client secret. "
            "env ``KOR_TRAVEL_MAP_NAVER_SEARCH_CLIENT_SECRET``."
        ),
    )
    google_places_api_key: SecretStr | None = Field(
        default=None,
        description=(
            "Admin curated feature place search용 Google Places API key. "
            "env ``KOR_TRAVEL_MAP_GOOGLE_PLACES_API_KEY``."
        ),
    )

    # ── Provider API credentials (Dagster resource wiring, ADR-044/045) ──
    data_go_kr_service_key: SecretStr | None = Field(
        default=None,
        description=(
            "data.go.kr gateway 공통 service key. source env는 "
            "``DATA_GO_KR_SERVICE_KEY``이며 datagokr/krheritage/MOIS 계열 provider "
            "resource가 참조한다."
        ),
    )
    krmount_point_dataset_ids: str = Field(
        default="15097947,15098010",
        description="활용 승인을 받은 KOMOUNT 숲길 지점 자료 번호 목록(쉼표 구분, 최대 17개).",
    )
    seoul_open_data_api_key: SecretStr | None = Field(
        default=None,
        description=(
            "서울 열린데이터광장(``openapi.seoul.go.kr``) 인증키. data.go.kr과 "
            "**다른 포털이고 키도 다르다** — 서울시 자체 발급이라 ``DATA_GO_KR_SERVICE_KEY``로는 "
            "호출되지 않는다. 현재 이 키를 쓰는 곳은 서울 책방(OA-21062, "
            "service ``TbSlibBookstoreInfo``) 하나다 — 종전 odcloud 원천이 404 "
            "``등록되지 않은 서비스 입니다``로 사라졌다. "
            "env ``SEOUL_OPEN_DATA_API_KEY``."
        ),
    )
    provider_http_timeout_seconds: float = Field(
        default=20.0,
        gt=0.0,
        le=60.0,
        description=(
            "DataGoKr/KHOA 등 provider client 생성 시 주입하는 HTTP timeout seconds "
            "(T-VN-H45). lib 기본 10s는 "
            "data.go.kr 지연 스파이크에서 대량 순차 호출 asset을 만성 실패시켰다. "
            "상한 60s: 경계당 최악 wall ≈ upstream_retry attempts 2 × (내부 "
            "retries 1+1) × timeout + backoff — 격자 187개 병적 상한이 dagster "
            "run 한도 6h를 넘지 않도록 묶는다(기본 20s ≈ 4.4h). "
            "env ``KOR_TRAVEL_MAP_PROVIDER_HTTP_TIMEOUT_SECONDS``."
        ),
    )
    provider_upstream_retry_budget_percent: int = Field(
        default=5,
        ge=0,
        le=100,
        description=(
            "다건 provider run의 예상 호출 경계 수 대비 재시도 예산 비율(%) "
            "(T-VN-H45 후속). 기본 5%이며 minimum과 hard cap 32 사이로 제한된다. "
            "env ``KOR_TRAVEL_MAP_PROVIDER_UPSTREAM_RETRY_BUDGET_PERCENT``."
        ),
    )
    provider_upstream_retry_budget_minimum: int = Field(
        default=8,
        ge=0,
        le=32,
        description=(
            "다건 provider run 재시도 예산 하한(T-VN-H45 후속). 작은 시도/페이지 "
            "순회도 기존 8회 허용량을 유지하며 hard cap은 32다. env "
            "``KOR_TRAVEL_MAP_PROVIDER_UPSTREAM_RETRY_BUDGET_MINIMUM``."
        ),
    )
    provider_field_shadow_scopes: frozenset[tuple[str, str]] = Field(
        default_factory=frozenset,
        max_length=128,
        description=(
            "ADR115 shadow를 명시적으로 허용한 (provider,dataset_key) 쌍. 기본 빈 집합은 SQL0회다. "
            "env KOR_TRAVEL_MAP_PROVIDER_FIELD_SHADOW_SCOPES는 JSON 배열의 쌍 목록이다."
        ),
    )

    @field_validator("provider_field_shadow_scopes")
    @classmethod
    def _validate_shadow_scopes(
        cls, scopes: frozenset[tuple[str, str]]
    ) -> frozenset[tuple[str, str]]:
        for provider, dataset in scopes:
            if any(
                not item or item != item.strip() or len(item) > 128 for item in (provider, dataset)
            ):
                raise ValueError("shadow scope는 정확한 provider/dataset 자연키여야 합니다.")
        return scopes

    provider_field_shadow_policy_revision: int | None = Field(
        default=None,
        ge=1,
        description=(
            "ADR115 shadow 후보 정책 revision. 기본 None은 OFF이며 기존 수집에 추가 SQL이 없다. "
            "명시 정책과 normalizer field-presence 증거가 필요하다. "
            "공개 winner/lock mode는 바꾸지 않는다. "
            "env KOR_TRAVEL_MAP_PROVIDER_FIELD_SHADOW_POLICY_REVISION."
        ),
    )

    @field_validator("provider_field_shadow_policy_revision", mode="before")
    @classmethod
    def _reject_shadow_revision_bool(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("shadow revision은 bool이 아닌 양의 정수여야 합니다.")
        return value

    feature_load_curation_lock_wait_seconds: int = Field(
        default=FEATURE_LOAD_CURATION_LOCK_WAIT_SECONDS_DEFAULT,
        ge=0,
        le=3_600,
        description=(
            "provider 적재 transaction이 ``feature-curation-write`` fence를 처음 잡을 때 "
            "기다리는 상한(초). Dagster 엔진의 ``lock_timeout=30000``은 다른 적재의 쓰기 "
            "단계 뒤에서 30초 만에 55P03으로 실패했다(2026-10-22). 그 한 문장만 늘리고 직후 "
            "되돌린다. 이 상한보다 오래 쥐는 적재(실측: 스트리밍 snapshot이 fetch·역지오코딩을 "
            "transaction 안에서 하며 1시간 넘게 — ADR-113이 쓰기 단계로 줄였다) 뒤에서는 "
            "이 한 번의 대기가 끝나고, 그때는 "
            "``feature_load_curation_lock_wait_total_seconds`` 예산 안에서 받아 둔 입력으로 "
            "쓰기만 다시 연다. API 단건 writer·reconcile sensor·completion sweep의 자기 "
            "상한은 그대로지만, 줄 선 적재들이 fence를 이어 잡으면 그들이 끼어들 틈은 "
            "줄어든다. ``0``은 끈다(엔진 값 그대로, 다시 열기도 없음). 상한 1시간 — run "
            "상한 2~6시간 안. "
            "env ``KOR_TRAVEL_MAP_FEATURE_LOAD_CURATION_LOCK_WAIT_SECONDS``."
        ),
    )
    feature_load_curation_lock_wait_total_seconds: int = Field(
        default=FEATURE_LOAD_CURATION_LOCK_WAIT_TOTAL_SECONDS_DEFAULT,
        ge=0,
        le=14_400,
        description=(
            "provider 적재 한 번이 ``feature-curation-write`` fence 줄에서 쓰는 **총** 예산(초, "
            "T-LOAD-LOCK-WAIT 3안). 한 번의 대기(``feature_load_curation_lock_wait_seconds``)가 "
            "55P03으로 끝나면 아무것도 쓰지 않은 채 rollback된 transaction을 닫고, 짧게 쉰 뒤 "
            "**이미 받아 둔 입력**(spool·메모리 bundle)으로 쓰기 transaction을 다시 연다 — Dagster "
            "retry가 fetch·역지오코딩부터 다시 하지 않게. 예산이 남은 동안만이고 마지막 대기는 "
            "남은 예산으로 줄인다. 기본 1시간은 실측 최장 보유(등산로 대량 은퇴 run 약 33분, "
            "ADR-128)를 덮는다. 단건 대기보다 작으면 다시 열지 않는다(종전 동작). 큐 경로처럼 "
            "바깥 transaction에 결합된 client는 rollback이 바깥까지 되감으므로 다시 열지 않는다. "
            "상한 4시간. run 상한은 job마다 다르므로(durunubi 3,600초, 대형 bulk 6시간) Dagster "
            "적재 경로는 이 예산을 run 상한 − 600초 안으로 다시 깎는다. "
            "env ``KOR_TRAVEL_MAP_FEATURE_LOAD_CURATION_LOCK_WAIT_TOTAL_SECONDS``."
        ),
    )
    dagster_address_validation: Literal["strict", "drop", "off"] = Field(
        default="strict",
        description=(
            "Dagster feature 적재 주소/좌표 검증 정책(#376). ``strict``(error "
            "이슈 1건이라도 있으면 run 실패 — 종전 동작) / ``drop``(error row만 "
            "제외하고 적재, 제외 건수·feature_id는 run 메타데이터에 기록) / "
            "``off``(전부 적재, 검증 요약만 기록). 실데이터에는 소수의 주소↔좌표 "
            "불일치가 항상 존재하므로 운영은 ``drop`` 권장 — 격리분은 "
            "``/admin/issues`` geocode retry/manual override로 처리. "
            "env ``KOR_TRAVEL_MAP_DAGSTER_ADDRESS_VALIDATION``."
        ),
    )
    mcst_max_items_per_dataset: int = Field(
        default=50000,
        ge=1,
        le=100000,
        description=(
            "MCST 파일데이터 CSV dataset당 1 run 최대 row 수(#395) — 이상 "
            "응답(비정상 거대 CSV) 방어. 기본 50000은 2026-06-12 live 실측 최대 "
            "(leisure_activity_facilities_csv 24,537행)의 약 2배 여유. "
            "env ``KOR_TRAVEL_MAP_MCST_MAX_ITEMS_PER_DATASET``."
        ),
    )
    mcst_theme_attach_mode: Literal["off", "dry_run", "apply"] = Field(
        default="off",
        description=(
            "MCST 테마 목록 붙임 적재 모드(ADR-121). ``off``(현행 목록별 Feature) / "
            "``dry_run``(현행 적재 + 판정 개수만 보고) / ``apply``(master에 enrichment link로 "
            "붙이고 master가 없을 때만 MCST 장소 Feature). ``apply``는 기존 MCST Feature 전환과 "
            "같은 운영 창에서만 켠다 — 전환 뒤 ``off``로 되돌리는 것은 롤백이 아니다. "
            "env ``KOR_TRAVEL_MAP_MCST_THEME_ATTACH_MODE``."
        ),
    )
    visitkorea_detail_common_daily_budget: int | None = Field(
        default=None,
        ge=0,
        le=1_000_000,
        description=(
            "TourAPI ``detailCommon2``(소개문·홈페이지) **하루** 호출 상한 — 관광지·축제 run이 "
            "함께 쓰고 "
            "KST 날짜별 장부로 묶인다. 기본 900(개발계정 1,000 − 수동 조회 100). 운영계정 증설 뒤 "
            "env로 올린다. "
            "env ``KOR_TRAVEL_MAP_VISITKOREA_DETAIL_COMMON_DAILY_BUDGET`` — 비우면(빈 문자열 포함) "
            "코드 기본값."
        ),
    )
    visitkorea_detail_common_attraction_budget: int | None = Field(
        default=None,
        ge=0,
        le=1_000_000,
        description=(
            "관광지 run 한 번의 ``detailCommon2`` 예산(기본 850). 하루 상한의 남은 몫으로 더 "
            "줄어든다. "
            "env ``KOR_TRAVEL_MAP_VISITKOREA_DETAIL_COMMON_ATTRACTION_BUDGET`` — 비우면(빈 문자열 "
            "포함) 코드 기본값."
        ),
    )
    visitkorea_detail_common_festival_budget: int | None = Field(
        default=None,
        ge=0,
        le=1_000_000,
        description=(
            "축제 run 한 번의 ``detailCommon2`` 예산(기본 50 — 창 안 축제의 새·수정 건은 하루 "
            "4~6건). "
            "env ``KOR_TRAVEL_MAP_VISITKOREA_DETAIL_COMMON_FESTIVAL_BUDGET`` — 비우면(빈 문자열 "
            "포함) 코드 기본값."
        ),
    )
    visitkorea_detail_intro_daily_budget: int | None = Field(
        default=None,
        ge=0,
        le=1_000_000,
        description=(
            "TourAPI ``detailIntro2``(이용시간·휴무·주차·요금) 하루 호출 상한(ADR-126, 기본 900). "
            "env ``KOR_TRAVEL_MAP_VISITKOREA_DETAIL_INTRO_DAILY_BUDGET`` — 비우면(빈 문자열 포함) "
            "코드 기본값."
        ),
    )
    visitkorea_detail_image_daily_budget: int | None = Field(
        default=None,
        ge=0,
        le=1_000_000,
        description=(
            "TourAPI ``detailImage2``(추가 이미지·공공누리 유형) 하루 호출 상한(ADR-126, 기본 "
            "900). "
            "env ``KOR_TRAVEL_MAP_VISITKOREA_DETAIL_IMAGE_DAILY_BUDGET`` — 비우면(빈 문자열 포함) "
            "코드 기본값."
        ),
    )
    # 반려동물(``KorPetTourService2/detailPetTour2``) 예산은 없다 — 그 서비스를 쓰지 않는다
    # (소유자 결정 2026-11-30, ADR-126 개정). 남은 env
    # ``KOR_TRAVEL_MAP_VISITKOREA_DETAIL_PET_DAILY_BUDGET``은 ``extra="ignore"``라 무시된다.
    visitkorea_detail_accessibility_daily_budget: int | None = Field(
        default=None,
        ge=0,
        le=1_000_000,
        description=(
            "TourAPI 무장애 ``KorWithService2/detailWithTour2`` 하루 호출 상한(ADR-126, 기본 900). "
            "env ``KOR_TRAVEL_MAP_VISITKOREA_DETAIL_ACCESSIBILITY_DAILY_BUDGET`` — 비우면(빈 "
            "문자열 포함) 코드 기본값."
        ),
    )
    # ── TourAPI 부가 서비스(ADR-130) — 서비스마다 활용신청·하루 한도(개발계정 1,000)가 따로다 ──
    tourapi_photo_gallery_enabled: bool = Field(
        default=True,
        description=(
            "관광사진(``PhotoGalleryService1``) 장소 이미지 보강 kill switch(ADR-130). false면 그 "
            "asset이 원천을 부르지 않고 멈춘다(저장된 매칭은 그대로 — 공개 노출은 "
            "``tourapi_photo_gallery_public_enabled``가 따로 끈다). "
            "env ``KOR_TRAVEL_MAP_TOURAPI_PHOTO_GALLERY_ENABLED``(dagster)."
        ),
    )
    tourapi_photo_gallery_public_enabled: bool = Field(
        default=True,
        description=(
            "공개 상세(``GET /v1/features/{id}``)가 관광사진 갤러리 이미지를 "
            "``visitor_info.images`` 뒤에 잇는가(ADR-130 결정 8 읽기 kill switch). false면 "
            "저장 표(``place_gallery_images``)는 그대로 두고 공개 상세만 즉시 갤러리 이미지를 "
            "빼며 place ETag에 투영 판을 섞는다(국가유산 유형 미확인 이미지와 같은 패턴). "
            "관리자 화면은 영향 없음. "
            "env ``KOR_TRAVEL_MAP_TOURAPI_PHOTO_GALLERY_PUBLIC_ENABLED``(api)."
        ),
    )
    tourapi_gocamping_enabled: bool = Field(
        default=True,
        description=(
            "고캠핑(``GoCamping``) 캠핑장 place 적재 kill switch(ADR-130). false면 그 asset이 "
            "원천을 부르지 않고 멈춘다(적재·은퇴 없음). "
            "env ``KOR_TRAVEL_MAP_TOURAPI_GOCAMPING_ENABLED``."
        ),
    )
    tourapi_durunubi_enabled: bool = Field(
        default=True,
        description=(
            "두루누비(``Durunubi``) 걷기·자전거 코스 route 적재 kill switch(ADR-130). false면 그 "
            "asset이 원천을 부르지 않고 멈춘다(적재·은퇴 없음). "
            "env ``KOR_TRAVEL_MAP_TOURAPI_DURUNUBI_ENABLED``."
        ),
    )
    tourapi_photo_gallery_daily_budget: int | None = Field(
        default=None,
        ge=0,
        le=1_000_000,
        description=(
            "관광사진 서비스 하루 호출 상한(ADR-130, 기본 900 = 개발계정 1,000 − 수동 조회 100). "
            "KST 날짜별 장부로 묶인다. env ``KOR_TRAVEL_MAP_TOURAPI_PHOTO_GALLERY_DAILY_BUDGET`` — "
            "비우면(빈 문자열 포함) 코드 기본값."
        ),
    )
    tourapi_gocamping_daily_budget: int | None = Field(
        default=None,
        ge=0,
        le=1_000_000,
        description=(
            "고캠핑 서비스 하루 호출 상한(ADR-130, 기본 900). KST 날짜별 장부로 묶인다. "
            "env ``KOR_TRAVEL_MAP_TOURAPI_GOCAMPING_DAILY_BUDGET`` — 비우면(빈 문자열 포함) 코드 "
            "기본값."
        ),
    )
    tourapi_durunubi_daily_budget: int | None = Field(
        default=None,
        ge=0,
        le=1_000_000,
        description=(
            "두루누비 서비스 하루 호출 상한(ADR-130, 기본 900). KST 날짜별 장부로 묶인다(GPX 파일 "
            "내려받기는 data.go.kr 호출이 아니라 세지 않는다). "
            "env ``KOR_TRAVEL_MAP_TOURAPI_DURUNUBI_DAILY_BUDGET`` — 비우면(빈 문자열 포함) 코드 "
            "기본값."
        ),
    )

    @field_validator(
        "visitkorea_detail_common_daily_budget",
        "visitkorea_detail_common_attraction_budget",
        "visitkorea_detail_common_festival_budget",
        "visitkorea_detail_intro_daily_budget",
        "visitkorea_detail_image_daily_budget",
        "visitkorea_detail_accessibility_daily_budget",
        "tourapi_photo_gallery_daily_budget",
        "tourapi_gocamping_daily_budget",
        "tourapi_durunubi_daily_budget",
        mode="before",
    )
    @classmethod
    def _blank_budget_is_default(cls, value: object) -> object:
        """compose가 ``${VAR:-}``로 빈 값을 넘겨도 코드 기본값을 쓴다(빈 문자열 = 미설정)."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    krheritage_kind_codes: str = Field(
        default="11,12,13,15,16",
        description=(
            "국가유산 items live fetch 대상 종목코드(ccbaKdcd) comma 목록(#380). "
            "기본 11 국보/12 보물/13 사적/15 천연기념물/16 명승. "
            "env ``KOR_TRAVEL_MAP_KRHERITAGE_KIND_CODES``."
        ),
    )
    krheritage_max_items_per_run: int = Field(
        default=5000,
        ge=1,
        le=100000,
        description=(
            "국가유산 items 1 run 최대 record 수(#380) — detail이 1건당 1콜이라 "
            "과호출 방어(``mcst_max_items_per_dataset`` 패턴). "
            "env ``KOR_TRAVEL_MAP_KRHERITAGE_MAX_ITEMS_PER_RUN``."
        ),
    )
    allow_unverified_heritage_images: bool = Field(
        default=True,
        description=(
            "국가유산 장소 이미지를 공공누리 유형 미확인 상태로 담고 공개할지"
            "(ADR-126 개정 2026-11-29, 소유자 결정 — **내부 테스트 단계 한정**). "
            "켜면 적재가 이미지 목록(``SearchImageOpenapi``)을 장소마다 1콜 더 받아 "
            "``visitor_info.unverified_images``에 담는다. 끄면 공개 상세가 즉시 그 목록을 "
            "비우고(저장값은 그대로), 다음 국가유산 적재가 저장값에서도 지운다. "
            "**정식 공개 전, 국가유산청 회신(``imageNuri`` 코드표·원본 URL 직접 표시 "
            "허용)을 받기 전까지는 false로 둔다.** api·dagster 두 컨테이너가 같은 값을 "
            "읽어야 한다. env ``KOR_TRAVEL_MAP_ALLOW_UNVERIFIED_HERITAGE_IMAGES``."
        ),
    )
    mois_source_db_path: str | None = Field(
        default=None,
        description=(
            "미리 sync된 MOIS 소스 SQLite DB 경로(Phase A 산출물). 미설정/파일 "
            "부재 시 fetcher가 명확히 실패. env ``KOR_TRAVEL_MAP_MOIS_SOURCE_DB_PATH``."
        ),
    )
    mois_source_sync_ttl_hours: int = Field(
        default=24,
        description=(
            "Phase B read 전 MOIS 소스 DB freshness 게이트 TTL(시간). 소스 DB가 이 "
            "시간 내 sync됐으면 read 경로에서 전국 Phase A sync를 생략한다(#617 리뷰 — "
            "RUNNING 센서를 통한 무조건 전국 재sync 방지). env "
            "``KOR_TRAVEL_MAP_MOIS_SOURCE_SYNC_TTL_HOURS``. 0이면 항상 sync."
        ),
    )
    mois_geocode_concurrency: int = Field(
        default=2,
        ge=1,
        le=8,
        description=(
            "MOIS 재개형 적재(ADR-108)가 kor-travel-geo 역지오코딩을 동시에 보내는 상한. "
            "geo에는 batch endpoint가 없어 이것이 처리량과 geo 부하를 함께 정한다 — geo는 "
            "odroid(A55 ×4)에서 돌아 CPU가 좁으므로 기본값은 보수적으로 2다(ADR-110 결정 6, "
            "odroid geo CPU 보호). "
            "env ``KOR_TRAVEL_MAP_MOIS_GEOCODE_CONCURRENCY``."
        ),
    )
    reverse_geocode_concurrency: int = Field(
        default=2,
        ge=1,
        le=8,
        description=(
            "비-MOIS 역지오코딩 적재(ADR-116 재사용 경로)가 저장값이 없는 좌표를 kor-travel-geo에 "
            "동시에 미리 묻는 상한. 1이면 선조회 없이 변환이 좌표를 하나씩 묻는다. geo가 odroid "
            "(A55 ×4)에 있어 MOIS와 같은 보수적 기본값 2다 — 2026-10-23 MCST 첫 적재는 순차 조회로 "
            "10만 행에 6시간을 넘겼다. env ``KOR_TRAVEL_MAP_REVERSE_GEOCODE_CONCURRENCY``."
        ),
    )
    mois_geocode_degraded_ratio: float = Field(
        default=0.05,
        gt=0.0,
        le=1.0,
        description=(
            "MOIS 재개형 적재(ADR-108)에서 역지오코딩이 빈 답을 낸 행의 비율 상한. 업종 하나(관측 "
            "200행 이상) 또는 run 전체가 이 비율을 넘으면 run을 실패시키지 않고 **degraded**로 "
            "표시한다 — 봉인·sync 성공을 남기지 않고, 그 행들은 적재하지 않았으므로 "
            "다음 run이 다시 시도한다. 지역 하나의 geo layer가 비는 부분 장애를 "
            "조용한 손실로 끝내지 않게 한다. "
            "env ``KOR_TRAVEL_MAP_MOIS_GEOCODE_DEGRADED_RATIO``."
        ),
    )
    mois_load_priority_slugs: tuple[str, ...] = Field(
        default=(),
        max_length=64,
        description=(
            "MOIS 재개형 적재(ADR-108)에서 기본 순서(숙박 → 리조트·테마 → 관광·문화 → "
            "레저 → MICE → 쇼핑 → 관광식당 → 대량 식음, "
            "``providers.mois.MOIS_SLUG_LOAD_GROUPS``)보다 **먼저** 걸을 업종(PROMOTED "
            "슬러그). 적힌 순서대로 맨 앞에 서고 나머지는 기본 순서다. 업종을 고르지는 않는다 "
            "— 선택은 run_config ``service_slugs``다. 이름·중복·숙박 흡수 순서(lodgings → "
            "tourist_accommodations → tourism_businesses, 호텔 안 시설은 그 뒤)는 MOIS plan을 만들 "
            "때 검증한다(어기면 run이 적재 전에 실패한다). 기본 빈 값은 기본 순서다. "
            "env ``KOR_TRAVEL_MAP_MOIS_LOAD_PRIORITY_SLUGS``(JSON 배열)."
        ),
    )

    @field_validator("mois_load_priority_slugs")
    @classmethod
    def _validate_mois_priority_slugs(cls, slugs: tuple[str, ...]) -> tuple[str, ...]:
        # 공백만 걷는다. 이름·중복·숙박 흡수 순서 검사는 ``providers.mois.order_service_slugs``
        # 한 곳에서 MOIS plan을 만들 때 한다 — settings는 API·CLI에서도 만들어지므로 MOIS 값 하나가
        # 다른 프로세스를 멈추게 하지 않는다.
        return tuple(slug.strip() for slug in slugs)

    mois_load_run_budget_seconds: int = Field(
        default=14_400,
        ge=60,
        le=19_800,
        description=(
            "MOIS 재개형 적재 run 하나가 새 chunk를 시작하지 않는 시간 상한(초, ADR-108). "
            "run 상한 6시간(21,600초) 안에서 Phase A sync·마지막 chunk·봉인 여유를 남긴다 — "
            "기본 4시간, 최대 5.5시간. 상한에 닿으면 그때까지 commit한 chunk를 남기고 "
            "정상 종료하며 다음 run이 이어 간다. "
            "env ``KOR_TRAVEL_MAP_MOIS_LOAD_RUN_BUDGET_SECONDS``."
        ),
    )
    backup_last_success_warn_hours: int = Field(
        default=BACKUP_LAST_SUCCESS_WARN_HOURS_DEFAULT,
        ge=1,
        description=(
            "ADR-033 F9 — ``backup_root``의 **최신 성공** artifact가 이 시간보다 낡으면 "
            "severity=WARN(observe-only, 적재 차단 없음). "
            "기본 48h인 이유: 관측된 예약 주기는 24h이고 정상일 때도 다음 틱 직전의 최신 "
            "artifact 나이는 24h + 실행시간까지 간다 — 24h로 "
            "잡으면 아무 일 없는 날에도 매일 한 번 운다. 48h는 '예약 2회 연속 불발'이라 "
            "노이즈가 아니고, 보존 TTL 7일보다 5일 이르므로 보유분이 TTL로 깎이기 전에 "
            "울린다. 주기를 바꾸면 이 값도 그 2배로 맞춘다. "
            "env ``KOR_TRAVEL_MAP_BACKUP_LAST_SUCCESS_WARN_HOURS``. "
            "**두 수의 출처는 이 저장소가 아니다** — 2026-09-16에 n150 geo 컨테이너에서 "
            "직접 읽은 값이다(`KTG_BACKUP_SCHEDULE_INTERVAL_HOURS=24`, 그리고 복구 직후 "
            "백업이 00:30:30Z에 시작해 00:53:37Z에 `state=done`으로 끝난 23분). "
            "여기서 확인할 수 없으므로 출처를 밝힌다 — geo 주기가 바뀌면 이 값도 "
            "따라가야 하는데, 그 사실을 아는 검사는 없다."
        ),
    )
    file_registry_e2e_backup_ttl_days: int = Field(
        default=7,
        description=(
            "파일 registry scan의 orphan rule: manifest mode가 live-e2e 러너이거나 "
            "backup_id가 e2e- prefix인 백업 artifact가 이 일수를 넘기면 "
            "``orphan(e2e_backup_expired)``로 표시(삭제 후보 flag-only). env "
            "``KOR_TRAVEL_MAP_FILE_REGISTRY_E2E_BACKUP_TTL_DAYS``."
        ),
    )
    file_registry_extra_roots: str | None = Field(
        default=None,
        description=(
            "파일 registry scan 추가 루트 — ``logical=path[,logical=path]``. "
            "컨테이너에 bind-mount한 호스트 경로를 스캔 대상에 추가하는 운영자 "
            "탈출구(기본 스캔은 backup_root/mois_source/S3 버킷만). env "
            "``KOR_TRAVEL_MAP_FILE_REGISTRY_EXTRA_ROOTS``."
        ),
    )
    knps_point_dataset_key: str = Field(
        default="knps_visitor_centers",
        description=(
            "KNPS point feature-load asset이 적재할 file dataset key "
            "(``knps.file_datasets()`` 카탈로그 key). fetcher와 asset의 "
            "``knps_point_dataset_key`` resource가 같은 값을 쓰도록 한다."
        ),
    )
    knps_geometry_dataset_key: str = Field(
        default="knps_trails",
        description=(
            "KNPS geometry(route/area) feature-load asset이 적재할 file dataset key."
        ),
    )
    datagokr_file_data_dataset_key: str = Field(
        default="datagokr_seoul_bookstores",
        description=(
            "data.go.kr curated fileData 공용 feature-load asset이 적재할 dataset key. "
            "feature update runner는 요청 scope의 dataset_key로 이 값을 덮어쓴다."
        ),
    )
    kor_travel_concierge_base_url: str | None = Field(
        default=None,
        description=(
            "kor-travel-concierge REST API base URL. **scheme+host[:port]만** 넣는다 "
            "(경로 segment 금지 — fetcher가 절대경로 ``/api/v1/...``로 호출하므로 base의 "
            "경로는 httpx join에서 버려진다, C-07). 예: ``http://127.0.0.1:12601``. 설정 시 "
            "Dagster ``kor_travel_concierge_youtube_features`` resource가 "
            "``/api/v1/features/{snapshot|changes}``를 pull한다(ADR-053/ADR-050)."
        ),
    )
    kor_travel_concierge_api_key: SecretStr | None = Field(
        default=None,
        description=(
            "kor-travel-concierge 외부 호출용 ``X-API-Key`` 값. kor-travel-concierge에서 "
            "외부 소비자용으로 발급한 DB ``read`` scope 키를 사용한다."
        ),
    )
    kor_travel_concierge_feature_sync_endpoint: Literal["snapshot", "changes"] = Field(
        default="changes",
        description=(
            "kor-travel-concierge feature pull endpoint 선택. 기본 ``changes``: cursor 없이 "
            "시작하면 후보당 1행으로 압축된 export ledger 전체(upsert/reject/tombstone)를 "
            "sequence 순으로 재생하므로 full sync와 철회(제거 목록·검수 회수) 전파를 동시에 "
            "만족한다. ``snapshot``은 **active upsert만** 반환해 reject/tombstone이 소비되지 "
            "않는다 — 철회 전파가 필요 없는 일회성 초기 적재 검증 용도로만 쓴다."
        ),
    )
    kor_travel_concierge_feature_cursor: str | None = Field(
        default=None,
        description=(
            "kor-travel-concierge incremental 시작 cursor. 운영 cursor 영속화가 붙기 전 "
            "초기 wiring/수동 재개용 값."
        ),
    )
    kor_travel_concierge_feature_page_size: int = Field(
        default=200,
        ge=1,
        le=500,
        description=(
            "kor-travel-concierge feature export page size. 상한 500은 kor-travel-concierge "
            "``FEATURE_EXPORT_LIMIT_MAX``와 정렬(초과분은 서버가 silent 클램프하므로 "
            "계약상 상한을 일치시킨다, T-217a)."
        ),
    )
    kor_travel_concierge_timeout_seconds: float = Field(
        default=20.0,
        ge=0.2,
        le=60.0,
        description="kor-travel-concierge REST 호출 timeout seconds.",
    )

    kor_travel_transport_base_url: str | None = Field(
        default=None,
        description=(
            "kor-travel-transport REST API base URL. **scheme+host[:port]만** 넣는다 — fetcher가 "
            "절대경로 ``/v1/service/exports/*``로 호출한다(ADR-106). 운영 origin은 Manager compose "
            "기본값/root ``.env``가 정하고 호스트는 ADR-110을 따른다(2026-10-14부터 odroid의 API "
            "gateway). transport는 접속 peer 주소"
            "(``SERVICE_EXPORT_ALLOWED_CLIENTS_CSV``, 기본 loopback)로 닫으므로 reverse proxy나 "
            "docker bridge를 거쳐 허용 대역 밖에서 오면 404다(``Host`` header는 보지 않는다). "
            "env ``KOR_TRAVEL_MAP_KOR_TRAVEL_TRANSPORT_BASE_URL``."
        ),
    )
    kor_travel_transport_service_token: SecretStr | None = Field(
        default=None,
        description=(
            "kor-travel-transport export 토큰(``X-Kor-Travel-Transport-Service-Token``). "
            "transport의 "
            "``TRANSPORT_SERVICE_EXPORT_TOKEN``과 같은 값이다(32자 이상). "
            "env ``KOR_TRAVEL_MAP_KOR_TRAVEL_TRANSPORT_SERVICE_TOKEN``."
        ),
    )
    kor_travel_transport_page_size: int = Field(
        default=500,
        ge=1,
        le=1000,
        description=(
            "kor-travel-transport 현재 집합 export(주유소·휴게소·휴게소 유가) page size. "
            "상한 1000은 transport ``MAX_PAGE_SIZE``와 같다."
        ),
    )
    kor_travel_transport_reference_page_size: int = Field(
        default=2000,
        ge=1,
        le=5000,
        description=(
            "kor-travel-transport 기준정보 snapshot export(철도역·항구, T3) page size. "
            "transport 기본 1000·상한 5000. snapshot 첫 페이지 구성 비용은 limit과 무관하므로 "
            "키우면 페이지 수만 준다(철도역 약 1.5천 행이면 1페이지, 감사 MC-10)."
        ),
    )
    kor_travel_transport_timeout_seconds: float = Field(
        default=30.0,
        ge=0.2,
        le=120.0,
        description=(
            "kor-travel-transport REST 호출의 read·write·pool timeout seconds(ADR-110 결정 3). "
            "연결 수립 상한은 ``kor_travel_transport_connect_timeout_seconds``가 따로 정한다."
        ),
    )
    kor_travel_transport_connect_timeout_seconds: float = Field(
        default=4.0,
        ge=0.2,
        le=10.0,
        description=(
            "kor-travel-transport TCP 연결 수립 timeout seconds(ADR-110 결정 3). transport는 다른 "
            "호스트(odroid)에 있어 꺼지면 무응답이다. "
            "기본 4초(SYN 재전송 약 1초·3초를 둘 다 기다린다). "
            "env ``KOR_TRAVEL_MAP_KOR_TRAVEL_TRANSPORT_CONNECT_TIMEOUT_SECONDS``."
        ),
    )

    # ── Valkey 상태 저장소 (ADR-114) ─────────────────────────────────────
    valkey_url: SecretStr | None = Field(
        default=None,
        description=(
            "transport·weather 현재 상태를 담는 Valkey(Redis 호환) URL(ADR-114). "
            "``redis://:password@host:port/0`` 형식이고 비밀번호가 들어 있어 비밀로 다룬다. "
            "비어 있으면 상태 적재 job은 실패하고 상태 REST는 503이다(나머지 Map 기능은 영향 "
            "없음). "
            "env ``KOR_TRAVEL_MAP_VALKEY_URL``."
        ),
    )
    valkey_connect_timeout_seconds: float = Field(
        default=1.0,
        ge=0.1,
        le=10.0,
        description=(
            "Valkey TCP 연결 수립 상한(초). 같은 호스트의 컨테이너라 짧게 둔다 — 꺼져 있으면 상태 "
            "REST가 이 시간 안에 503을 낸다. env ``KOR_TRAVEL_MAP_VALKEY_CONNECT_TIMEOUT_SECONDS``."
        ),
    )
    valkey_socket_timeout_seconds: float = Field(
        default=2.0,
        ge=0.1,
        le=60.0,
        description=(
            "Valkey 명령 하나의 응답 상한(초). env "
            "``KOR_TRAVEL_MAP_VALKEY_SOCKET_TIMEOUT_SECONDS``."
        ),
    )
    # ── 표준데이터 공개 파일 신규 원천 kill switch(ADR-132) ──
    # 기본은 켜짐이다. 끄면 그 적재 asset이 원천을 받기 전에 재시도 없는 실패로 멈춘다 — 기존
    # Feature는 그대로 남는다(은퇴하지 않는다). 다시 켜면 다음 적재가 이어 받는다.
    standard_city_parks_enabled: bool = Field(
        default=True,
        description=(
            "전국도시공원정보표준데이터(15012890) 적재 kill switch. False면 "
            "``feature_place_standard_city_parks`` asset이 원천을 받기 전에 멈춘다(기존 "
            "Feature 보존). env ``KOR_TRAVEL_MAP_STANDARD_CITY_PARKS_ENABLED``."
        ),
    )
    standard_rural_experience_villages_enabled: bool = Field(
        default=True,
        description=(
            "전국농어촌체험휴양마을표준데이터(15013113) 적재 kill switch. False면 "
            "``feature_place_standard_rural_experience_villages`` asset이 원천을 받기 전에 "
            "멈춘다(기존 Feature 보존). env "
            "``KOR_TRAVEL_MAP_STANDARD_RURAL_EXPERIENCE_VILLAGES_ENABLED``."
        ),
    )
    standard_retire_max_absent_ratio: float = Field(
        default=0.10,
        ge=0.0,
        le=1.0,
        description=(
            "도시공원·체험마을 공개 파일 은퇴 가드(ADR-132). 직전에 활성이던 원천 entity "
            "중 이번 snapshot에 없는 비율이 이 값을 넘거나, 활성 entity가 있던 제공기관"
            "(``INSTT_NM``)이 통째로 빠지면 은퇴·적재 없이 멈춘다(fail-closed). 원천이 정말 "
            "줄었음을 확인한 run 한 번만 올리고 되돌린다(1.0이면 두 검사 모두 끈다). env "
            "``KOR_TRAVEL_MAP_STANDARD_RETIRE_MAX_ABSENT_RATIO``."
        ),
    )
    khoa_beach_retire_max_absent_ratio: float = Field(
        default=0.10,
        ge=0.0,
        le=1.0,
        description=(
            "해양수산부 해수욕장정보 부재 은퇴 가드(T-MOF-BEACH-129 후속 2026-12-04). "
            "직전에 활성이던 원천 entity 중 이번 snapshot에 없는 비율이 이 값을 넘거나, "
            "활성 entity가 있던 시도가 "
            "통째로 빠지면 은퇴·적재 없이 멈춘다(fail-closed). 원천이 정말 줄었음을 확인한 run "
            "한 번만 올리고 되돌린다(1.0이면 두 검사 모두 끈다). env "
            "``KOR_TRAVEL_MAP_KHOA_BEACH_RETIRE_MAX_ABSENT_RATIO``."
        ),
    )
    transport_price_history_enabled: bool = Field(
        default=False,
        description=(
            "주유소 가격 추이를 transport T4 "
            "``/v1/service/exports/fuel-stations/{station_key}/price-history``"
            "에서 읽어 전할지(ADR-114 결정 4). 꺼져 있으면 추이는 "
            "``unavailable``(``disabled``)이고 "
            "현재가만 준다. transport에 그 경로가 배포된 뒤 켠다. "
            "env ``KOR_TRAVEL_MAP_TRANSPORT_PRICE_HISTORY_ENABLED``."
        ),
    )
    transport_price_history_timeout_seconds: float = Field(
        default=5.0,
        ge=0.2,
        le=30.0,
        description=(
            "가격 추이 프록시의 transport read 상한(초). 사용자 요청 경로라 적재 fetcher(30초)보다 "
            "짧다. 연결 수립은 ``kor_travel_transport_connect_timeout_seconds``를 따른다. "
            "env ``KOR_TRAVEL_MAP_TRANSPORT_PRICE_HISTORY_TIMEOUT_SECONDS``."
        ),
    )

    # ── 위키백과 보조 안내(ADR-131) — 내부 테스트 단계, 정식 공개 전 재검토 ──
    # 기본값은 "소량 수동 실행"(schedule STOPPED) 단계에 맞춘다 — 근거는 ADR-131 §7.
    wikipedia_enabled: bool = Field(
        default=True,
        description=(
            "위키백과 보조 안내 kill switch. false면 공개 상세가 즉시 "
            "``visitor_info_supplements=[]``를 내고(읽지 않음), Dagster job "
            "``place_wikipedia_supplements``는 외부 호출 없이 판정·요약 행을 전부 지운다(관리자 "
            "차단 목록은 남긴다). api와 Dagster code-server가 같은 값을 읽어야 한다. env "
            "``KOR_TRAVEL_MAP_WIKIPEDIA_ENABLED``."
        ),
    )
    wikipedia_run_place_budget: int = Field(
        default=1000,
        ge=1,
        le=100_000,
        description=(
            "job 한 번이 새로 판정하는 장소 수 상한(우선순위: 입력 지문 바뀜 → 두 번째 관측·재판정 "
            "요청 → 규칙 판 바뀜 → 판정 없음(원천 소개문 없는 곳 먼저) → 오래된 미매칭). 매칭된 "
            "문서의 신선도 확인은 이 예산과 따로 매 run 전부 한다. env "
            "``KOR_TRAVEL_MAP_WIKIPEDIA_RUN_PLACE_BUDGET``."
        ),
    )
    wikipedia_unmatched_recheck_days: int = Field(
        default=180,
        ge=1,
        le=3650,
        description=(
            "미매칭·모호 판정을 다시 판정하는 주기(일). 매칭된 장소는 주기로 재판정하지 않는다 — "
            "입력 지문·규칙 판이 바뀌거나 재판정 요청이 있을 때만, 문서 변화는 매 run 신선도 "
            "확인이 맡는다. env ``KOR_TRAVEL_MAP_WIKIPEDIA_UNMATCHED_RECHECK_DAYS``."
        ),
    )
    wikipedia_request_interval_seconds: float = Field(
        default=0.5,
        ge=0.2,
        le=10.0,
        description=(
            "위키백과·Wikidata 호출 사이 최소 간격(초, 직렬 호출 — Wikimedia Robot policy의 "
            "비인증 Action API 동시성 1·초당 5건 미만). 서버가 1초 넘게 걸린 호출 뒤에는 5초를 "
            "쉰다. env ``KOR_TRAVEL_MAP_WIKIPEDIA_REQUEST_INTERVAL_SECONDS``."
        ),
    )
    wikipedia_revision_settle_hours: int = Field(
        default=48,
        ge=24,
        le=72,
        description=(
            "이 시간보다 어린 개정판(편집)은 받지 않는다(반달리즘 회피 — 그동안 이전 요약을 "
            "유지한다). 넘겨주기 전환도 이만큼 지난 뒤에 반영한다. env "
            "``KOR_TRAVEL_MAP_WIKIPEDIA_REVISION_SETTLE_HOURS``."
        ),
    )
    wikipedia_user_agent: str = Field(
        default_factory=_default_wikimedia_user_agent,
        min_length=10,
        max_length=200,
        description=(
            "Wikimedia 호출 User-Agent(Wikimedia User-Agent policy). 기본값은 일반 클라이언트 "
            "이름·판과 공개 저장소 URL이다. 이메일·개인 이름은 넣지 않는다(``@``가 있으면 "
            "거부). Wikipedia-API가 뒤에 자기 이름을 덧붙인다. env "
            "``KOR_TRAVEL_MAP_WIKIPEDIA_USER_AGENT``."
        ),
    )

    # ── transport 상태 job 상류 경고 기준(ADR-106 2026-11-24 개정 "나이 기준 혼합") ──
    # transport가 503 code로 "근거 수집이 현재가 아니다"라고 하거나 경합 503이 HTTP 층 재시도로
    # 풀리지 않으면, 상태 job은 **서비스 세대의 원천 나이**를 이 기준과 견준다: 안이면
    # 초록(건너뜀), 넘으면
    # 빨강(재시도 없는 실패). 각 기준은 그 데이터셋의 읽기 stale 기준(``max_age``)보다 작아야 한다 —
    # 데이터가 stale로 보이기 전에 빨간 신호가 먼저 난다(상한 ``lt``가 그 ``max_age``다).
    transport_state_fuel_stations_alert_after_seconds: int = Field(
        default=18 * 3600,
        ge=60,
        lt=48 * 3600,
        description=(
            "주유소 상태 job 상류 경고 기준(초). 기본 18시간 = transport 유가 수집 주기(8시간) 두 "
            "번 + 수집 소요(1~2시간) — 한 주기를 놓친 것은 초록으로 넘긴다. 상한은 읽기 stale 기준 "
            "48시간. "
            "env ``KOR_TRAVEL_MAP_TRANSPORT_STATE_FUEL_STATIONS_ALERT_AFTER_SECONDS``."
        ),
    )
    transport_state_rest_area_fuel_prices_alert_after_seconds: int = Field(
        default=9 * 3600,
        ge=60,
        lt=48 * 3600,
        description=(
            "휴게소 유가 상태 job 상류 경고 기준(초). 기본 9시간 = transport 휴게소 유가 수집 "
            "주기(4시간) 두 번 + 수집 소요. 상한은 읽기 stale 기준 48시간. "
            "env ``KOR_TRAVEL_MAP_TRANSPORT_STATE_REST_AREA_FUEL_PRICES_ALERT_AFTER_SECONDS``."
        ),
    )
    transport_state_rest_area_fuel_join_min_rate: float = Field(
        default=0.5,
        ge=0.0,
        le=1.0,
        description=(
            "휴게소 유가 ↔ 휴게소 연결 비율의 경보 하한(ADR-136). 유가 행 중 휴게소에 붙는 행의 "
            "비율이 이보다 낮거나 0건이면 휴게소 유가 상태 job이 빨갛게 끝나고(값은 교체한다) "
            "서비스 응답의 join.status가 degraded·unavailable이다. 2026-12-02 운영 실측 0.98. "
            "적재 때 세대 meta에 함께 적혀 API도 같은 기준으로 판정한다. "
            "env ``KOR_TRAVEL_MAP_TRANSPORT_STATE_REST_AREA_FUEL_JOIN_MIN_RATE``."
        ),
    )
    transport_state_highway_incidents_alert_after_seconds: int = Field(
        default=20 * 60,
        ge=60,
        lt=30 * 60,
        description=(
            "고속도로 돌발 상태 job 상류 경고 기준(초). 기본 20분 — 5분 수집 한두 번의 실패는 "
            "초록으로 넘긴다. 상한은 읽기 stale 기준 30분. "
            "env ``KOR_TRAVEL_MAP_TRANSPORT_STATE_HIGHWAY_INCIDENTS_ALERT_AFTER_SECONDS``."
        ),
    )
    transport_state_rest_areas_alert_after_seconds: int = Field(
        default=2 * 86400,
        ge=60,
        lt=8 * 86400,
        description=(
            "휴게소 상태 job 상류 경고 기준(초). 기본 2일(매일 적재 두 번). 상한은 읽기 stale "
            "기준 8일. env ``KOR_TRAVEL_MAP_TRANSPORT_STATE_REST_AREAS_ALERT_AFTER_SECONDS``."
        ),
    )
    transport_state_rest_area_food_alert_after_seconds: int = Field(
        default=2 * 86400,
        ge=60,
        lt=8 * 86400,
        description=(
            "휴게소 먹거리 상태 job 상류 경고 기준(초, ADR-127). "
            "기본 2일(transport 하루 한 번 수집의 두 주기). "
            "상한은 읽기 stale 기준 8일. "
            "env ``KOR_TRAVEL_MAP_TRANSPORT_STATE_REST_AREA_FOOD_ALERT_AFTER_SECONDS``."
        ),
    )
    transport_state_airports_alert_after_seconds: int = Field(
        default=2 * 86400,
        ge=60,
        lt=8 * 86400,
        description=(
            "공항 상태 job 상류 경고 기준(초). 기본 2일(매일 적재 두 번). 공항 세대에는 원천 수집 "
            "시각이 없어 적재·재확인 시각으로 잰다. 상한은 읽기 stale 기준 8일. "
            "env ``KOR_TRAVEL_MAP_TRANSPORT_STATE_AIRPORTS_ALERT_AFTER_SECONDS``."
        ),
    )

    # ── kor-travel-weather Map export (ADR-114 2단계) ─────────────────────
    kor_travel_weather_base_url: str | None = Field(
        default=None,
        description=(
            "kor-travel-weather REST API base URL(**scheme+host[:port]만**). Map Dagster의 "
            "``weather_state_*`` job이 절대경로 ``/v1/service/exports/*``(W1~W5)로 부른다. "
            "Map API는 weather를 부르지 않는다. 운영은 odroid weather API(ADR-110). "
            "env ``KOR_TRAVEL_MAP_KOR_TRAVEL_WEATHER_BASE_URL``."
        ),
    )
    kor_travel_weather_service_token: SecretStr | None = Field(
        default=None,
        description=(
            "kor-travel-weather export 토큰. weather의 기존 관리자 header ``X-Admin-Token``으로 "
            "보낸다 — 값은 weather ``KOR_TRAVEL_WEATHER_ADMIN_TOKEN``과 같다(비밀). "
            "env ``KOR_TRAVEL_MAP_KOR_TRAVEL_WEATHER_SERVICE_TOKEN``."
        ),
    )
    kor_travel_weather_auth_header: str = Field(
        default="X-Admin-Token",
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9-]+$",
        description=(
            "weather export 인증 header 이름. 기본은 weather의 기존 관리자 header "
            "``X-Admin-Token``(그 토큰은 weather 관리자 쓰기와 cursor 서명 키를 겸한다 — "
            "ADR-114 W8의 받아들인 위험). "
            "weather가 읽기 전용 export 토큰을 내면 이 값과 토큰만 바꾼다(Map 코드 변경 없음). "
            "env ``KOR_TRAVEL_MAP_KOR_TRAVEL_WEATHER_AUTH_HEADER``."
        ),
    )
    kor_travel_weather_page_size: int = Field(
        default=2_000,
        ge=1,
        le=5_000,
        description=(
            "kor-travel-weather export page size. 상한 5000은 weather export ``limit`` 상한과 같다"
            "(weather는 본문 4 MiB에서도 페이지를 끊는다). "
            "env ``KOR_TRAVEL_MAP_KOR_TRAVEL_WEATHER_PAGE_SIZE``."
        ),
    )
    kor_travel_weather_forecast_page_size: int = Field(
        default=200,
        ge=1,
        le=5_000,
        description=(
            "weather 예보(W3) export page size. weather는 페이지마다 그 위치들의 artifact를 "
            "읽으므로, 위치가 한 페이지에 다 들면 요청 하나가 전량을 읽는다(2026-11-11 단기 약 "
            "1,450곳·odroid eMMC cold 약 1,174초 → read timeout). 작게 나눠 요청마다 timeout "
            "안에 들게 한다(ADR-122). "
            "env ``KOR_TRAVEL_MAP_KOR_TRAVEL_WEATHER_FORECAST_PAGE_SIZE``."
        ),
    )
    kor_travel_weather_timeout_seconds: float = Field(
        default=60.0,
        ge=0.2,
        le=300.0,
        description=(
            "kor-travel-weather REST 호출의 read·write·pool timeout seconds. 연결 수립 상한은 "
            "``kor_travel_weather_connect_timeout_seconds``가 따로 정한다(ADR-110 결정 3과 같은 "
            "이유 — weather는 다른 호스트에 있다). "
            "env ``KOR_TRAVEL_MAP_KOR_TRAVEL_WEATHER_TIMEOUT_SECONDS``."
        ),
    )
    kor_travel_weather_connect_timeout_seconds: float = Field(
        default=4.0,
        ge=0.2,
        le=10.0,
        description=(
            "kor-travel-weather TCP 연결 수립 timeout seconds. "
            "env ``KOR_TRAVEL_MAP_KOR_TRAVEL_WEATHER_CONNECT_TIMEOUT_SECONDS``."
        ),
    )
    weather_daily_summary_days: int = Field(
        default=14,
        ge=1,
        le=31,
        description=(
            "Valkey에 보관하는 weather 하루 세 구간(아침·점심·저녁) 요약의 일수(ADR-114 결정 1, "
            "소유자가 바꿀 수 있는 보관 기간). weather W5 ``days`` 상한 31과 같다. "
            "1이면 전날 구간이 없어 응답의 ``vs_previous_day``가 언제나 null이다. "
            "env ``KOR_TRAVEL_MAP_WEATHER_DAILY_SUMMARY_DAYS``."
        ),
    )
    weather_forecast_full_resync_hours: float = Field(
        default=24.0,
        ge=0.0,
        le=168.0,
        description=(
            "weather 예보(W3) 적재가 증분(``since``) 대신 전량을 다시 받는 주기(시간, ADR-122). "
            "weather since 응답에는 제거 tombstone이 없어 주기 전량이 그 사이 생긴 제거를 고친다. "
            "0이면 증분을 끄고 매번 전량을 받는다(되돌리기). "
            "env ``KOR_TRAVEL_MAP_WEATHER_FORECAST_FULL_RESYNC_HOURS``."
        ),
    )

    # ── 로깅 ─────────────────────────────────────────────────────────────
    log_level: str = Field(
        default="INFO",
        description=(
            "structlog 로깅 레벨. ``DEBUG``/``INFO``/``WARNING``/``ERROR``. "
            "운영 기본 ``INFO``."
        ),
    )
    log_format: LogFormat = Field(
        default="json",
        description="``json`` (운영) 또는 ``console`` (로컬 개발).",
    )

    # ── 옵션 동작 ─────────────────────────────────────────────────────────
    #
    # ``log_api_calls``가 여기 있었다(2026-09-13 제거). 설명은 "provider 호출 횟수를
    # ``ops.api_call_log``에 기록"이라고 약속했는데 **두 군데가 틀렸다**.
    #
    # 1. 이 필드를 읽는 코드가 저장소 어디에도 없었다. 실제로 표를 채우는 것은
    #    API 패키지의 별도 설정 ``api_call_log_enabled``다.
    # 2. 그 표는 provider 호출이 아니라 **Map API로 들어오는 요청**을 기록한다
    #    (``app.py``의 미들웨어가 ``request.method``/``request.url.path``/
    #    ``response.status_code``를 넣는다). upstream 요청 수와 무관하다.
    #
    # 쿼터 산수의 분자를 찾다가 이 자리를 먼저 보게 되는데, 여기에는 분자가 없다.
    # 그것을 아는 유일한 방법이 소스를 읽는 것이어서는 안 된다.

    # Sprint 2~5에서 추가될 필드 (현 시점 미정의):
    #   - settings for Record Linkage 임계값 override (ADR-016).
    #   - settings for opening_hours 시간대 정책 (ADR-019).
