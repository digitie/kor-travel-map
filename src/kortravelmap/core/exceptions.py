"""``kortravelmap.core.exceptions`` — 라이브러리 공개 예외 계층.

``docs/architecture/backend-package.md §5`` +
``docs/architecture/debug-ui-package.md §6.4 HTTP 매핑``의 원천.
모든 예외는 ``KorTravelMapError``를 상속한다.

호출자(api / debug-ui)는 본 모듈의 예외만 catch해야 한다. 내부 SQLAlchemy /
asyncpg / httpx 예외가 새는 일이 없도록 ``infra/``/``providers/``/``client/``
레이어에서 본 예외로 wrap한다.

ADR 참조
--------
- ADR-001 — 의존 방향 ``core``는 dto만 import (본 모듈은 stdlib만 사용)
- ADR-002 — async-only API (예외 자체는 sync 객체)

HTTP 매핑 (``docs/architecture/debug-ui-package.md §6.4``)
---------------------------------------------
| 예외 | HTTP | error code |
|------|------|-----------|
| ``ValidationError`` | 422 | ``VALIDATION_ERROR`` |
| ``FeatureNotFoundError`` | 404 | ``FEATURE_NOT_FOUND`` |
| ``SourceRecordNotFoundError`` | 404 | ``SOURCE_RECORD_NOT_FOUND`` |
| ``DuplicateFeatureError`` | 409 | ``DUPLICATE_FEATURE`` |
| ``ImportJobConflictError`` | 409 | ``JOB_CONFLICT`` |
| ``ProviderError`` | 502 | ``PROVIDER_ERROR`` |
| ``FileStoreError`` | 502 | ``FILE_STORE_ERROR`` |
| ``GeoAuthNotConfiguredError`` | 503 | ``GEO_AUTH_NOT_CONFIGURED`` |
| ``GeoRequestError`` | 502 | ``PROVIDER_ERROR`` |
"""

from __future__ import annotations

__all__ = [
    "KorTravelMapError",
    "ValidationError",
    "FeatureNotFoundError",
    "SourceRecordNotFoundError",
    "DuplicateFeatureError",
    "ImportJobConflictError",
    "ProviderError",
    "FileStoreError",
    "FileStoreObjectNotFoundError",
    "GeoAuthNotConfiguredError",
    "GeoRequestError",
    "IntegrityFindingPersistenceError",
    "FeatureSearchCursorError",
    "FeatureSearchCursorInvalidError",
    "FeatureSearchCursorVersionUnsupportedError",
    "FeatureSearchCursorTamperedError",
    "FeatureSearchCursorQueryMismatchError",
]


class KorTravelMapError(Exception):
    """``kortravelmap`` 라이브러리 모든 공개 예외의 베이스.

    호출자는 ``except KorTravelMapError:``로 라이브러리 발 예외 전체를 catch할 수
    있다. 내부 의존(SQLAlchemy / asyncpg / httpx / pyproj)의 raw 예외는
    ``infra``/``providers``/``client`` 레이어에서 본 베이스 또는 적절한 서브클래스로
    wrap해야 한다 (raw 예외 누설 금지, ``docs/architecture/backend-package.md §5``).
    """


class ValidationError(KorTravelMapError):
    """DTO Pydantic validation 실패 또는 도메인 룰 위반.

    ``Feature.detail`` kind mismatch (ADR-018), naive datetime 입력 (ADR-019),
    Korea coordinate bounds 위반, ``NOTICE_TYPES`` 미지원 값 등이 이 예외로
    표준화된다. Pydantic의 ``ValidationError``는 호출자에게 노출하기 전 본
    예외로 래핑한다 (HTTP 422 매핑).
    """


class FeatureNotFoundError(KorTravelMapError):
    """``feature_id``로 조회 시 row 없음.

    ``get_feature(feature_id)`` / ``load_feature_bundles([...])`` 등에서
    요청한 ID가 DB에 존재하지 않거나 ``deleted_at IS NOT NULL`` (soft-deleted)인
    경우 발생. HTTP 404 매핑.
    """


class SourceRecordNotFoundError(KorTravelMapError):
    """``source_record_key``로 조회 시 row 없음.

    provider 적재 결과 추적이나 fixture 회귀 시 raw payload를 다시 끌어올
    때 사용. HTTP 404 매핑.
    """


class DuplicateFeatureError(KorTravelMapError):
    """``feature_id`` 충돌 (다른 source/payload).

    ADR-009 ``make_feature_id``가 결정적이므로 같은 입력은 같은 ID를 낳고
    upsert로 처리된다. 본 예외는 ``content_hash``가 다른데 같은 natural key
    조합으로 ID가 충돌하는 (이론적) 경우, 또는 명시적 upsert가 아닌 insert
    경로에서 race로 ID 중복이 감지될 때 발생.

    HTTP 409 매핑.
    """


class ImportJobConflictError(KorTravelMapError):
    """``import_jobs`` advisory lock 미획득.

    ADR-011 — 같은 ``(provider, dataset_key)`` 조합으로 동시에 다른 워커가
    적재 중이면 PostgreSQL ``pg_try_advisory_xact_lock``이 실패하고 본 예외가
    발생한다. 호출자는 backoff 후 재시도하거나 다음 schedule을 기다린다.

    HTTP 409 매핑.
    """


class ProviderError(KorTravelMapError):
    """provider client 호출 실패 (HTTP 5xx, timeout, rate-limit 등).

    ``python-{provider}-api``의 raw 예외(httpx.HTTPStatusError, asyncio.TimeoutError,
    provider 자체 RateLimitExceeded 등)를 ``providers/``에서 본 예외로 wrap.
    ADR-006 — provider client는 직접 사용하되 예외만 정규화한다.

    HTTP 502 매핑.
    """


class FileStoreError(KorTravelMapError):
    """object store(RustFS / S3 호환) 접근 실패.

    ``upload_feature_files()``의 multipart upload 실패, signed URL 생성 실패,
    bucket 존재하지 않음 등을 wrap한다 (``docs/architecture/feature-files-rustfs.md`` 참조).

    HTTP 502 매핑.
    """


class FileStoreObjectNotFoundError(FileStoreError):
    """객체 저장소가 key 부재를 권위 있게 확인했을 때 발생."""


class GeoAuthNotConfiguredError(KorTravelMapError):
    """kor-travel-geo public API key 인증이 결선되지 않았다.

    backend-to-backend 호출은 public API key를 URL query로 전달하지 않고
    ``X-KTG-API-Key`` header로 보낸다. Map은 geo public endpoint만 호출하며
    admin trusted-proxy 권한을 갖지 않는다.
    **서버측 설정 결함**이므로 호출자 입력 오류(422)나 상태 충돌(409)이 아니라
    ``ValidationError`` 계열과 분리한다.

    HTTP 503 매핑 — ``base_url`` 미설정(``SigunguResolverUnavailable`` /
    ``_KorTravelGeoUnavailable``)과 같은 등급으로 다룬다.
    """


class GeoRequestError(KorTravelMapError):
    """kor-travel-geo 호출이 transport/HTTP 오류로 실패했다.

    원본 ``httpx`` 예외는 request URL·header를 보존하므로 상위 boundary로 전달하지
    않는다. 본 예외는 query와 credential을 제거한 method/status/path만 담는다.

    ``upstream_unavailable``은 **geo가 지금 답할 수 없었다**(transport 실패·5xx)인지를
    가른다. 참이면 같은 요청을 나중에 다시 보내면 지나갈 수 있다 — 재개형 적재(MOIS,
    ADR-108)는 이것을 보고 실패를 "geo 불가 정지"로 다뤄 잠시 뒤 이어 달린다. 거짓(응답 계약
    오류·4xx)은 다시 보내도 같은 결과다. ``status_code``는 geo가 HTTP 오류로 답했을 때의 상태다.

    HTTP 502 매핑.
    """

    def __init__(
        self,
        message: str,
        *,
        upstream_unavailable: bool = False,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.upstream_unavailable = upstream_unavailable
        self.status_code = status_code


class IntegrityFindingPersistenceError(KorTravelMapError):
    """주소 검증 finding을 durable ledger에 기록하지 못했을 때 발생.

    ``transaction_destroyed``는 **삼켜도 되는 실패인지**를 가른다. client가
    executor의 transaction에 결합돼 있으면(dagster feature-update runner의
    ``join_transaction_mode="rollback_only"``) 이 실패의 rollback이 **바깥
    transaction까지 되감는다** — 그 뒤로 호출자가 계속 진행하면 이미 되감긴 적재
    위에 sync cursor가 전진하고, 그 cursor를 보고 다음 run이 조용히 건너뛴다.

    그래서 그 경우에는 호출자가 완화 모드(``off``/``drop``)라도 삼키면 안 된다.
    """

    def __init__(
        self,
        *,
        provider: str,
        dataset_key: str,
        observed_count: int,
        unique_count: int,
        error_type: str,
        transaction_destroyed: bool = False,
    ) -> None:
        self.provider = provider
        self.dataset_key = dataset_key
        self.observed_count = observed_count
        self.unique_count = unique_count
        self.error_type = error_type
        self.transaction_destroyed = transaction_destroyed
        super().__init__(
            "주소 검증 finding durable 기록 실패 "
            f"(provider={provider!r}, dataset_key={dataset_key!r}, "
            f"observed={observed_count}, unique={unique_count}, "
            f"error_type={error_type}, "
            f"transaction_destroyed={transaction_destroyed})"
        )


class FeatureSearchCursorError(ValidationError):
    """Feature search cursor 검증 실패의 typed base."""


class FeatureSearchCursorInvalidError(FeatureSearchCursorError):
    """Cursor 형식·kind·keyset 값이 유효하지 않다."""


class FeatureSearchCursorVersionUnsupportedError(FeatureSearchCursorError):
    """무결성은 확인됐지만 cursor version을 지원하지 않는다."""


class FeatureSearchCursorTamperedError(FeatureSearchCursorError):
    """Cursor HMAC이 일치하지 않아 변조된 payload로 판정했다."""


class FeatureSearchCursorQueryMismatchError(FeatureSearchCursorError):
    """Cursor가 현재 search query/filter/page 계약에 속하지 않는다."""
