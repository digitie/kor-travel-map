"""Dagster asset에서 재사용하는 FeatureBundle 검증 + DB 적재 helper."""

from __future__ import annotations

import logging
import pickle
from collections import Counter
from dataclasses import dataclass, replace
from tempfile import TemporaryFile
from typing import TYPE_CHECKING, Any, Final, NoReturn

from kortravelmap.client import AddressValidationFinding
from kortravelmap.core.exceptions import IntegrityFindingPersistenceError
from kortravelmap.core.ids import make_integrity_finding_key
from kortravelmap.dto.geo_dataset import DatasetRef, GeoApplied, GeoLoadContext
from kortravelmap.geocoding import (
    REVERSE_RESULT_EMPTY_KEY,
    GeoCallStats,
    geo_dataset_mismatch,
)
from kortravelmap.settings import KorTravelMapSettings

from dagster import Failure
from kortravelmap.dagster.geocode_ratio import geocode_ratio_exceeded
from kortravelmap.dagster.validation import (
    FeatureAddressValidationSummary,
    validate_feature_bundles_address,
)

from .upstream_requests import (
    UPSTREAM_REQUESTS_METADATA_KEY,
    observed_upstream_requests,
)

if TYPE_CHECKING:
    from collections.abc import (
        AsyncIterable,
        AsyncIterator,
        Awaitable,
        Callable,
        Collection,
        Mapping,
        Sequence,
    )

    from kortravelmap.client import AsyncKorTravelMapClient
    from kortravelmap.core.snapshot_shrink import SnapshotShrinkGuard
    from kortravelmap.dto import FeatureBundle
    from kortravelmap.infra.feature_repo import FeatureLoadResult, SupersededSourceEntities

    from dagster import AssetExecutionContext


FEATURE_LOAD_CHUNK_SIZE: Final[int] = 1000
"""Dagster asset이 FeatureBundle을 DB에 적재할 때 사용하는 기본 chunk 크기."""

FEATURE_ID_METADATA_LIMIT: Final[int] = 1000
"""대용량 stream에서 Dagster metadata에 남길 Feature id 표본 상한."""

ADDRESS_VALIDATION_ISSUE_METADATA_LIMIT: Final[int] = 100
"""대용량 stream에서 Dagster metadata에 남길 검증 issue 표본 상한."""


@dataclass(frozen=True)
class AddressFindingObservationReceipt:
    """stale close 권한과 provider sync 성공을 분리하는 관측 receipt (#911).

    source snapshot을 끝까지 읽고, 비어 있지 않은 관측의 finding 전량을 durable하게 기록한
    경우에만 absence를 부정 증거로 사용할 수 있다.
    """

    authoritative_snapshot_complete: bool
    source_observations: int
    findings_observed: int
    findings_unique: int
    findings_upserted: int
    finding_persistence_complete: bool

    @property
    def permits_stale_close(self) -> bool:
        """이 관측의 absence가 기존 finding을 닫을 만큼 강한지 반환한다."""

        return (
            self.authoritative_snapshot_complete
            and self.source_observations > 0
            and self.finding_persistence_complete
            and self.findings_upserted == self.findings_unique
        )

    def merge(
        self,
        other: AddressFindingObservationReceipt,
    ) -> AddressFindingObservationReceipt:
        """같은 provider/dataset의 chunk receipt를 합산한다."""

        return AddressFindingObservationReceipt(
            authoritative_snapshot_complete=(
                self.authoritative_snapshot_complete
                and other.authoritative_snapshot_complete
            ),
            source_observations=self.source_observations + other.source_observations,
            findings_observed=self.findings_observed + other.findings_observed,
            findings_unique=self.findings_unique + other.findings_unique,
            findings_upserted=self.findings_upserted + other.findings_upserted,
            finding_persistence_complete=(
                self.finding_persistence_complete
                and other.finding_persistence_complete
            ),
        )

    def complete_authoritative_snapshot(self) -> AddressFindingObservationReceipt:
        """모든 chunk source iterator가 정상 종료된 뒤 authoritative로 승격한다."""

        return replace(self, authoritative_snapshot_complete=True)

    def as_metadata(self) -> dict[str, object]:
        return {
            "address_observation_authoritative_snapshot_complete": (
                self.authoritative_snapshot_complete
            ),
            "address_observation_source_count": self.source_observations,
            "address_observation_finding_persistence_complete": (
                self.finding_persistence_complete
            ),
            "address_observation_stale_close_permitted": self.permits_stale_close,
        }


@dataclass(frozen=True)
class DagsterFeatureLoadResult:
    """Dagster provider load asset 결과."""

    provider: str
    dataset_key: str
    feature_ids: tuple[str, ...]
    load: FeatureLoadResult
    address_validation: FeatureAddressValidationSummary
    observation_receipt: AddressFindingObservationReceipt
    feature_ids_complete: bool = True

    def as_metadata(self) -> dict[str, object]:
        metadata: dict[str, object] = {
            "provider": self.provider,
            "dataset_key": self.dataset_key,
            "feature_ids": list(self.feature_ids),
            "bundles_total": self.load.bundles_total,
            "features_inserted": self.load.features_inserted,
            "features_updated": self.load.features_updated,
            "source_records_inserted": self.load.source_records_inserted,
            "source_links_inserted": self.load.source_links_inserted,
            "source_links_updated": self.load.source_links_updated,
        }
        metadata.update(self.address_validation.as_metadata())
        metadata.update(self.observation_receipt.as_metadata())
        # 지오코딩 스탬프·geo 재해석 계수(ADR-109) — geo를 배선한 적재에서만 0이 아니다.
        geo_counts = {
            "geo_stamps_written": self.load.geo_stamps_written,
            "geo_stale_rewritten": self.load.geo_stale_rewritten,
            "geo_stale_unchanged": self.load.geo_stale_unchanged,
            "geo_empty_guarded": self.load.geo_empty_guarded,
            "geo_override_stale_findings": self.load.geo_override_stale_findings,
            "geo_partial_kept": self.load.geo_partial_kept,
        }
        if any(geo_counts.values()):
            metadata.update(geo_counts)
        if self.load.superseded_retired:
            metadata["superseded_retired"] = self.load.superseded_retired
        # 대표 원천만 base를 쓴다(ADR-133) — 보조 관측으로 간 쓰기와 적재 끝 재투영 drain 결과.
        representative_counts = {
            "secondary_observed": self.load.secondary_observed,
            "base_reprojected": self.load.base_reprojected,
            "base_reprojection_skipped": self.load.base_reprojection_skipped,
            "base_reprojection_failed": self.load.base_reprojection_failed,
        }
        if any(representative_counts.values()):
            metadata.update(representative_counts)
        if not self.feature_ids_complete:
            metadata["feature_ids_truncated"] = True
        return metadata

    def merge(
        self, other: DagsterFeatureLoadResult
    ) -> DagsterFeatureLoadResult:
        """같은 provider/dataset의 chunk 적재 결과를 합산한다."""
        if self.provider != other.provider or self.dataset_key != other.dataset_key:
            raise ValueError("서로 다른 provider/dataset 적재 결과는 병합할 수 없음")
        return DagsterFeatureLoadResult(
            provider=self.provider,
            dataset_key=self.dataset_key,
            feature_ids=self.feature_ids + other.feature_ids,
            load=self.load.merge(other.load),
            address_validation=_merge_validation_summaries(
                self.address_validation, other.address_validation
            ),
            observation_receipt=self.observation_receipt.merge(
                other.observation_receipt
            ),
            feature_ids_complete=(
                self.feature_ids_complete and other.feature_ids_complete
            ),
        )

    def complete_authoritative_snapshot(self) -> DagsterFeatureLoadResult:
        """chunked provider iterator가 정상 종료된 뒤 close 가능한 snapshot으로 승격한다."""

        return replace(
            self,
            observation_receipt=(
                self.observation_receipt.complete_authoritative_snapshot()
            ),
        )


def _normalize_address_validation_mode(value: bool | str) -> str:
    """``strict_address`` resource 값 → 검증 모드 문자열 (#376).

    bool은 하위호환 — ``True``는 ``strict``, ``False``는 ``off``.
    """
    if value is True:
        return "strict"
    if value is False:
        return "off"
    mode = str(value)
    if mode not in {"strict", "drop", "off"}:
        raise ValueError(f"unknown address validation mode: {mode!r}")
    return mode


#: 이 비율을 넘게 버리면 **적재가 아니라 소실**로 본다.
#:
#: 왜 하한이 필요한가. drop 모드는 error가 난 row만 빼고 나머지를 적재한다. 그 설계는
#: "대부분 멀쩡한데 몇 개가 나쁘다"를 전제로 하는데, 전제가 깨진 것을 **아무도 세지
#: 않았다.** 2026-09-19 prod 실측: `krforest_landslide_forecast_issues`가 상류에서
#: 10,467건을 받아 **10,467건 전부**를 `missing_address`로 버렸고, notice feature는
#: 0건이 됐는데 job은 SUCCESS로 끝났다. error-severity 위반 10,467건이
#: `ops.data_integrity_violations`에 `open`으로 쌓여 있었지만 아무도 읽지 않았다.
#: 기록만으로는 부족하다 — 소실은 run을 **멈춰 세워야** 한다.
#:
#: **이 값은 측정값이 아니라 의미의 경계다.** 버린 것이 남긴 것보다 많으면 그 실행은
#: 데이터셋을 적재한 것이 아니다. 다만 측정과 얼마나 떨어져 있는지는 적어 둔다 —
#: 같은 날 실측에서 landslide를 뺀 모든 dataset의 error-severity 탈락률은 **0%**였고,
#: landslide도 주소 단서를 살리면 1.5%(위치 단서가 정말 없는 156/10,562)다.
#: 즉 이 하한은 정상값의 33배 위에 있다.
_DATASET_LOSS_DROP_RATIO: Final[float] = 0.5


async def _fail_before_load(
    context: AssetExecutionContext,
    client: AsyncKorTravelMapClient,
    *,
    validation: FeatureAddressValidationSummary,
    provider: str,
    dataset_key: str,
    source_identities: Mapping[str, tuple[str, str]],
    description: str,
    extra_metadata: Mapping[str, Any] | None = None,
) -> NoReturn:
    """적재 **전에** 죽되, 죽기 전에 증거를 durable하게 남긴다.

    T-VN-H30A: 여기서 죽는 run이 바로 증거가 가장 필요한 run이다. 적재가 없으므로
    FK 대상도 없다 — 전부 unlinked로 남기고 id는 payload로만 나른다.

    strict 모드와 적재율 하한이 **같은 경로**를 쓴다. 따로 두면 나중에 생긴 쪽이
    기록을 빠뜨린 채 던지기 쉽고, 그 결과는 "왜 죽었는지 모르는 빨간 run"이다.
    """

    failed_findings = _address_validation_findings(
        validation,
        provider=provider,
        dataset_key=dataset_key,
        loaded_feature_ids=frozenset(),
        dropped_feature_ids=frozenset(
            issue.feature_id
            for issue in validation.issues
            if issue.severity == "error"
        ),
        source_identities=source_identities,
    )
    failure_metadata = dict(validation.as_metadata())
    if extra_metadata:
        failure_metadata.update(extra_metadata)
    try:
        sync = await _strict_failure_finding_client(
            context, client
        ).record_address_validation_findings(
            failed_findings,
            provider=provider,
            dataset_key=dataset_key,
            run_id=_dagster_run_id(context),
        )
    except IntegrityFindingPersistenceError as exc:
        failure_metadata.update(
            {
                "address_validation_findings_observed": exc.observed_count,
                "address_validation_findings_unique": exc.unique_count,
                "address_validation_findings_upserted": 0,
                "address_validation_findings_unrecorded": exc.unique_count,
            }
        )
        _add_output_metadata(context, failure_metadata)
        raise Failure(
            description="Feature 주소/좌표 검증 finding durable 기록 실패",
            metadata=failure_metadata,
        ) from None
    failure_metadata.update(
        {
            "address_validation_findings_observed": sync.observed_count,
            "address_validation_findings_unique": sync.unique_count,
            "address_validation_findings_upserted": sync.upserted_count,
        }
    )
    if sync.unrecorded_count:
        failure_metadata["address_validation_findings_unrecorded"] = (
            sync.unrecorded_count
        )
        _add_output_metadata(context, failure_metadata)
        raise Failure(
            description="Feature 주소/좌표 검증 finding durable 기록 불완전",
            metadata=failure_metadata,
        )
    _add_output_metadata(context, failure_metadata)
    raise Failure(description=description, metadata=failure_metadata)


def _dataset_loss_metadata(*, dropped: int, observed: int) -> dict[str, Any]:
    return {
        "dataset_loss_dropped": dropped,
        "dataset_loss_observed": observed,
        "dataset_loss_ratio": round(dropped / observed, 4) if observed else 0.0,
        "dataset_loss_ratio_limit": _DATASET_LOSS_DROP_RATIO,
    }


def _dataset_was_lost(*, dropped: int, observed: int) -> bool:
    """이 실행이 dataset을 적재한 것이 아니라 **잃은** 것인가."""

    return observed > 0 and dropped / observed > _DATASET_LOSS_DROP_RATIO


async def load_feature_bundles_for_dagster(
    *,
    context: AssetExecutionContext,
    client: AsyncKorTravelMapClient,
    bundles: Sequence[FeatureBundle],
    provider: str,
    dataset_key: str,
    strict_address: bool | str = True,
    authoritative_snapshot_complete: bool = False,
    source_entity_type: str | None = None,
    retire_absent_from_snapshot: bool = False,
    superseded: SupersededSourceEntities | None = None,
    retained_source_entity_ids: Collection[str] = (),
    absent_retire_guard: SnapshotShrinkGuard | None = None,
    chunk_size: int = FEATURE_LOAD_CHUNK_SIZE,
    load_all: Callable[
        [Sequence[FeatureBundle], GeoLoadContext | None], Awaitable[FeatureLoadResult]
    ]
    | None = None,
    enforce_loss_guard: bool = True,
    geo_applied: GeoApplied | None = None,
    current_dataset: DatasetRef | None = None,
    geo_stats: GeoCallStats | None = None,
    empty_reverse_ratio: float | None = None,
) -> DagsterFeatureLoadResult:
    """주소/좌표 검증 후 ``AsyncKorTravelMapClient``로 PostGIS에 적재한다.

    ``empty_reverse_ratio``는 run 빈 답 가드의 문턱을 dataset이 바꿀 때만 준다(None이면
    settings 값). 행 단위로 법정동이 없을 수밖에 없어 drop을 고른 dataset이 쓴다(#1450).

    ``retained_source_entity_ids``는 원천 snapshot에 있었지만 이번에 bundle로 만들지 못한 entity다
    (두루누비 GPX 일시 실패 등) — 주소 검증 drop과 같이 부재 은퇴에서 뺀다(기존 Feature 유지).
    ``absent_retire_guard``는 부재 은퇴 급감 가드다(ADR-130 결정 3, 같은 transaction에서 되감는다).

    ``strict_address``(모드 ``strict``/``drop``/``off``, bool 하위호환)는
    error-severity 검증 이슈 처리 정책을 정한다 — ``strict``는 run 실패,
    ``drop``은 해당 row만 제외 + 메타데이터 기록, ``off``는 전부 적재 (#376).

    ``enforce_loss_guard=False``는 drop 모드 소실 하한을 이 호출에서 끈다. 재개형 적재
    (ADR-108)는 한 호출이 chunk 하나(꼬리 chunk는 1~3행)라 여기서 비율을 재면 한 행이
    100% 소실이 된다. 그 적재기는 업종 누적·최소 표본으로 같은 하한을 스스로 잰다.
    """
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    if superseded is not None and not (
        authoritative_snapshot_complete and retire_absent_from_snapshot and load_all is None
    ):
        # 대신하는 단위의 은퇴는 snapshot 적재·seal과 한 transaction이어야만 뜻이 있다(ADR-128).
        raise ValueError("superseded는 authoritative snapshot 부재 은퇴 적재에서만 쓴다")
    if (retained_source_entity_ids or absent_retire_guard is not None) and not (
        authoritative_snapshot_complete and retire_absent_from_snapshot and load_all is None
    ):
        raise ValueError(
            "retained_source_entity_ids·absent_retire_guard는 snapshot 부재 은퇴 적재에서만 쓴다"
        )

    mode = _normalize_address_validation_mode(strict_address)
    source_observations = len(bundles)
    validation = validate_feature_bundles_address(bundles)
    # drop 모드가 bundles를 재할당하기 **전에** 잡는다 — 그러지 않으면 drop된 레코드의
    # 원천 identity를 잃고 dedupe_key가 payload hash 기반 source_record_key로 되돌아가지
    # 않도록, drop 전 bundle에서 type+id를 함께 잡는다.
    source_identities = _source_identities(bundles)
    # strict는 이름 그대로 모든 error에서 run을 중단한다. 영구 손실을 제한하는
    # DROPPABLE_ISSUE_CODES allowlist는 drop 모드에만 적용한다.
    if mode == "strict" and validation.has_errors:
        codes = ", ".join(
            issue.code for issue in validation.issues if issue.severity == "error"
        )
        await _fail_before_load(
            context,
            client,
            validation=validation,
            provider=provider,
            dataset_key=dataset_key,
            source_identities=source_identities,
            description=f"Feature 주소/좌표 검증 실패: {codes}",
        )

    dropped_feature_count = 0
    # drop은 "원천에 없다"가 아니라 "이번엔 싣지 못했다"다 — snapshot 부재 은퇴에서 뺀다.
    dropped_source_entity_ids: frozenset[str] = frozenset()
    dropped_feature_ids: tuple[str, ...] = ()
    dropped_feature_id_set: frozenset[str] = frozenset()
    dropped_feature_ids_truncated = False
    if mode == "drop" and validation.has_blocking_errors:
        error_feature_ids = {
            issue.feature_id for issue in validation.blocking_issues
        }
        dropped = [
            bundle
            for bundle in bundles
            if bundle.feature.feature_id in error_feature_ids
        ]
        bundles = [
            bundle
            for bundle in bundles
            if bundle.feature.feature_id not in error_feature_ids
        ]
        dropped_feature_count = len(dropped)
        dropped_source_entity_ids = frozenset(
            bundle.source_record.source_entity_id for bundle in dropped
        )
        dropped_feature_id_set = frozenset(
            bundle.feature.feature_id for bundle in dropped
        )
        sorted_dropped_feature_ids = sorted(dropped_feature_id_set)
        dropped_feature_ids = tuple(
            sorted_dropped_feature_ids[:FEATURE_ID_METADATA_LIMIT]
        )
        dropped_feature_ids_truncated = (
            len(sorted_dropped_feature_ids) > len(dropped_feature_ids)
        )
        # 적재 **전에** 센다. 이 하한이 터지면 아무것도 적재하지 않는다 —
        # dataset의 절반 넘게 버린 실행을 성공으로 남기면, 남은 조각이 그 dataset의
        # 전부인 것처럼 보이고 그 상태가 다음 snapshot의 기준이 된다.
        if enforce_loss_guard and _dataset_was_lost(
            dropped=dropped_feature_count, observed=source_observations
        ):
            await _fail_before_load(
                context,
                client,
                validation=validation,
                provider=provider,
                dataset_key=dataset_key,
                source_identities=source_identities,
                description=(
                    f"{dataset_key}: 상류 {source_observations}건 중 "
                    f"{dropped_feature_count}건을 주소/좌표 검증에서 버렸다 — "
                    "적재가 아니라 소실이다. provider payload가 바뀌었는지, "
                    "변환이 위치 단서를 잃었는지 확인할 것."
                ),
                extra_metadata=_dataset_loss_metadata(
                    dropped=dropped_feature_count, observed=source_observations
                ),
            )

    geo_load = _geo_load_context(geo_applied, current_dataset, geo_stats)
    # run 빈 답 가드(ADR-109 결정 4) — 적재 **전**에 본다. 문턱을 넘으면 아무것도 쓰지 않고
    # 실패한다.
    await _confirm_geo_behind_cache(geo_stats)
    _raise_if_empty_answers_exceeded(
        geo_applied, geo_stats, dataset_key=dataset_key, ratio=empty_reverse_ratio
    )
    if load_all is not None:
        load = await load_all(bundles, geo_load)
    elif authoritative_snapshot_complete:
        # Curation child receipt must be causally tied to one committed DB image.
        # Chunk transactions would allow another run to interleave and make the
        # last chunk's seal describe a mixed snapshot.
        if retire_absent_from_snapshot:
            if source_entity_type is None:
                raise ValueError(
                    "snapshot retirement에는 source_entity_type이 필요합니다"
                )
            load, _ = await client.load_authoritative_feature_snapshot(
                bundles,
                provider=provider,
                dataset_key=dataset_key,
                source_entity_type=source_entity_type,
                retire_absent_from_snapshot=True,
                retained_source_entity_ids=dropped_source_entity_ids
                | frozenset(retained_source_entity_ids),
                absent_retire_guard=absent_retire_guard,
                geo=geo_load,
                # 같은 transaction에서 seal 전에 은퇴시킨다 — 따로 commit하면 seal이 어긋난다.
                # drop으로 싣지 못한 코스의 구간은 대신할 코스가 없으니 빼고 넘긴다(ADR-128).
                superseded=(
                    None
                    if superseded is None
                    else superseded.without(dropped_source_entity_ids)
                ),
            )
        else:
            load = await client.load_feature_bundles(
                bundles, curation_dataset=(provider, dataset_key), geo=geo_load
            )
    else:
        load = None
        for start in range(0, len(bundles), chunk_size):
            chunk = bundles[start : start + chunk_size]
            chunk_load = await client.load_feature_bundles(chunk, geo=geo_load)
            load = chunk_load if load is None else load.merge(chunk_load)
        if load is None:
            load = await client.load_feature_bundles(bundles, geo=geo_load)
    assert load is not None

    result = DagsterFeatureLoadResult(
        provider=provider,
        dataset_key=dataset_key,
        feature_ids=tuple(bundle.feature.feature_id for bundle in bundles),
        load=load,
        address_validation=validation,
        observation_receipt=AddressFindingObservationReceipt(
            authoritative_snapshot_complete=authoritative_snapshot_complete,
            source_observations=source_observations,
            findings_observed=0,
            findings_unique=0,
            findings_upserted=0,
            finding_persistence_complete=False,
        ),
    )
    metadata = result.as_metadata()
    if dropped_feature_count:
        # silent cap 금지 — drop 모드에서 격리한 row를 메타데이터로 노출한다.
        metadata["address_validation_dropped_count"] = dropped_feature_count
        metadata["address_validation_dropped_feature_ids"] = list(dropped_feature_ids)
        metadata["address_validation_dropped_feature_ids_truncated"] = (
            dropped_feature_ids_truncated
        )

    # T-VN-H30A: run metadata는 run이 사라지면 함께 사라진다. 검증 결과를
    # ops.data_integrity_violations에 durable하게 남겨 /admin/issues에서 보이게 한다.
    # **적재 후에** 기록한다 — feature_id/source_record_key가 FK라 적재 전에는 대상이 없다.
    loaded_ids = {bundle.feature.feature_id for bundle in bundles}
    findings = _address_validation_findings(
        validation,
        provider=provider,
        dataset_key=dataset_key,
        loaded_feature_ids=loaded_ids,
        dropped_feature_ids=dropped_feature_id_set,
        source_identities=source_identities,
    )
    finding_observed = 0
    finding_unique = 0
    finding_upserted = 0
    finding_persistence_complete = False
    try:
        sync = await client.record_address_validation_findings(
            findings,
            provider=provider,
            dataset_key=dataset_key,
            run_id=_dagster_run_id(context),
        )
    except IntegrityFindingPersistenceError as exc:
        finding_observed = exc.observed_count
        finding_unique = exc.unique_count
        metadata.update(
            {
                "address_validation_findings_observed": exc.observed_count,
                "address_validation_findings_unique": exc.unique_count,
                "address_validation_findings_upserted": 0,
                "address_validation_findings_unrecorded": exc.unique_count,
            }
        )
        # `transaction_destroyed`면 완화 모드라도 계속 갈 수 없다. 그 실패의
        # rollback이 **적재까지 되감았고**, 여기서 삼키면 되감긴 적재 위로 sync
        # cursor가 전진해 다음 run이 그 구간을 영구히 건너뛴다(조용한 데이터 손실).
        # 완화 모드가 완화하는 것은 "finding을 못 남긴 것"이지 "적재가 사라진 것"이
        # 아니다.
        if mode == "strict" or exc.transaction_destroyed:
            _add_output_metadata(context, metadata)
            raise Failure(
                description=(
                    "Feature 주소/좌표 검증 finding durable 기록 실패"
                    + (
                        " — 이 실패가 적재 transaction까지 되감았다"
                        if exc.transaction_destroyed
                        else ""
                    )
                ),
                metadata={
                    "address_validation_findings_observed": exc.observed_count,
                    "address_validation_findings_unique": exc.unique_count,
                    "address_validation_findings_upserted": 0,
                    "address_validation_findings_unrecorded": exc.unique_count,
                },
            ) from None
    else:
        finding_observed = sync.observed_count
        finding_unique = sync.unique_count
        finding_upserted = sync.upserted_count
        finding_persistence_complete = sync.unrecorded_count == 0
        metadata.update(
            {
                "address_validation_findings_observed": sync.observed_count,
                "address_validation_findings_unique": sync.unique_count,
                "address_validation_findings_upserted": sync.upserted_count,
            }
        )
        if sync.unrecorded_count:
            metadata["address_validation_findings_unrecorded"] = sync.unrecorded_count
            if mode == "strict":
                _add_output_metadata(context, metadata)
                raise Failure(
                    description="Feature 주소/좌표 검증 finding durable 기록 불완전",
                    metadata={
                        "address_validation_findings_observed": sync.observed_count,
                        "address_validation_findings_unique": sync.unique_count,
                        "address_validation_findings_upserted": sync.upserted_count,
                        "address_validation_findings_unrecorded": (
                            sync.unrecorded_count
                        ),
                    },
                )

    result = replace(
        result,
        observation_receipt=AddressFindingObservationReceipt(
            authoritative_snapshot_complete=authoritative_snapshot_complete,
            source_observations=source_observations,
            findings_observed=finding_observed,
            findings_unique=finding_unique,
            findings_upserted=finding_upserted,
            finding_persistence_complete=finding_persistence_complete,
        ),
    )
    metadata.update(result.observation_receipt.as_metadata())
    if geo_applied is not None:  # 배선 안 된 경로(테스트 대역 포함)는 context.log를 건드리지 않는다
        metadata.update(
            geo_run_metadata(geo_applied, current_dataset, geo_stats, log=context.log)
        )
    _add_output_metadata(context, metadata)
    return result


async def load_feature_bundle_batches_for_dagster(
    *,
    context: AssetExecutionContext,
    client: AsyncKorTravelMapClient,
    batches: AsyncIterable[Sequence[FeatureBundle]],
    provider: str,
    dataset_key: str,
    strict_address: bool | str,
    load_all: Callable[
        [AsyncIterable[Sequence[FeatureBundle]], GeoLoadContext | None],
        Awaitable[FeatureLoadResult],
    ],
    geo_applied: GeoApplied | None = None,
    current_dataset: DatasetRef | None = None,
    geo_stats: GeoCallStats | None = None,
    authoritative_snapshot_complete: bool = True,
) -> DagsterFeatureLoadResult:
    """대용량 provider batch를 materialize하지 않고 한 DB transaction으로 적재한다.

    ``authoritative_snapshot_complete=False``는 replay run(ADR-109 결정 7)이다 — 영수증이 snapshot
    완료를 주장하지 않으므로 membership 완료가 curation seal을 쓰지 않는다.

    변환된 bundle은 현재 batch만 보유한다. validation summary와 durable finding,
    경량 feature id만 누적하고, ``load_all``은 모든 batch를 동일 session/transaction에
    흘려 넣어 authoritative curation seal과 같은 DB image를 보게 한다. client는 이 stream을
    쓰기 transaction **전에** 끝까지 받아 둔다(ADR-113) — 아래 가드가 던지면 transaction은
    열리지도 않는다.
    """

    mode = _normalize_address_validation_mode(strict_address)
    validation = FeatureAddressValidationSummary(
        total=0,
        issue_count=0,
        error_count=0,
        warning_count=0,
        issues=(),
    )
    feature_ids: list[str] = []
    loaded_feature_count = 0
    dropped_feature_ids: list[str] = []
    dropped_feature_id_set: set[str] = set()
    dropped_feature_count = 0
    dropped_feature_ids_truncated = False
    strict_failure = False
    dataset_lost = False
    sync_observed = 0
    sync_unique = 0
    sync_upserted = 0

    # Finding은 Feature transaction commit 뒤 FK-linked 상태로 기록해야 한다. 전량을
    # 메모리에 보관하지 않고 batch tuple만 임시 spool에 직렬화한 뒤 bounded chunk로
    # 재생한다. 파일 수명은 이 호출로 제한되며 정상/예외 모두 즉시 닫힌다.
    with TemporaryFile() as finding_spool:

        async def _validated_batches() -> AsyncIterator[Sequence[FeatureBundle]]:
            nonlocal dropped_feature_count, dropped_feature_ids_truncated
            nonlocal loaded_feature_count, strict_failure, validation
            nonlocal dataset_lost
            async for raw_batch in batches:
                batch = list(raw_batch)
                batch_validation = validate_feature_bundles_address(batch)
                validation = _merge_validation_summaries(validation, batch_validation)
                source_identities = _source_identities(batch)
                if mode == "strict" and batch_validation.has_errors:
                    strict_failure = True
                    failed_findings = _address_validation_findings(
                        batch_validation,
                        provider=provider,
                        dataset_key=dataset_key,
                        loaded_feature_ids=frozenset(),
                        dropped_feature_ids=frozenset(
                            issue.feature_id
                            for issue in batch_validation.issues
                            if issue.severity == "error"
                        ),
                        source_identities=source_identities,
                    )
                    pickle.dump(tuple(failed_findings), finding_spool)
                    raise Failure(
                        description="Feature 주소/좌표 검증 실패: "
                        + ", ".join(
                            issue.code
                            for issue in batch_validation.issues
                            if issue.severity == "error"
                        ),
                        metadata=validation.as_metadata(),
                    )

                dropped_ids: set[str] = set()
                if mode == "drop" and batch_validation.has_blocking_errors:
                    dropped_ids = {
                        issue.feature_id for issue in batch_validation.blocking_issues
                    }
                    dropped_feature_count += sum(
                        bundle.feature.feature_id in dropped_ids for bundle in batch
                    )
                    remaining_dropped = FEATURE_ID_METADATA_LIMIT - len(dropped_feature_ids)
                    new_distinct_ids = sorted(dropped_ids - dropped_feature_id_set)
                    if len(new_distinct_ids) > remaining_dropped:
                        dropped_feature_ids_truncated = True
                    if remaining_dropped > 0:
                        new_sample_ids = new_distinct_ids[:remaining_dropped]
                        dropped_feature_ids.extend(new_sample_ids)
                        dropped_feature_id_set.update(new_sample_ids)
                    batch = [
                        bundle
                        for bundle in batch
                        if bundle.feature.feature_id not in dropped_ids
                    ]
                loaded_ids = {bundle.feature.feature_id for bundle in batch}
                loaded_feature_count += len(batch)
                remaining_sample = FEATURE_ID_METADATA_LIMIT - len(feature_ids)
                if remaining_sample > 0:
                    feature_ids.extend(
                        bundle.feature.feature_id for bundle in batch[:remaining_sample]
                    )
                findings = _address_validation_findings(
                    batch_validation,
                    provider=provider,
                    dataset_key=dataset_key,
                    loaded_feature_ids=loaded_ids,
                    dropped_feature_ids=frozenset(dropped_ids),
                    source_identities=source_identities,
                )
                if findings:
                    pickle.dump(tuple(findings), finding_spool)
                yield batch
            # batch를 다 흘린 **뒤**, 그러나 loader가 쓰기 transaction을 열기 **전**이다
            # (client가 stream을 먼저 다 받는다, ADR-113). 여기서 던지면 아무것도 쓰지
            # 않는다 — `load_all`이 돌아온 뒤에 세면 이미 commit된 소실을 뒤늦게 신고하는
            # 꼴이 된다.
            # run 빈 답 가드(ADR-109 결정 4) — 같은 자리(전부 흘린 뒤, 쓰기 전)에서 본다.
            await _confirm_geo_behind_cache(geo_stats)
            _raise_if_empty_answers_exceeded(geo_applied, geo_stats, dataset_key=dataset_key)
            if _dataset_was_lost(
                dropped=dropped_feature_count, observed=validation.total
            ):
                dataset_lost = True
                raise Failure(
                    description=(
                        f"{dataset_key}: 상류 {validation.total}건 중 "
                        f"{dropped_feature_count}건을 주소/좌표 검증에서 버렸다 — "
                        "적재가 아니라 소실이다."
                    ),
                    metadata={
                        **validation.as_metadata(),
                        **_dataset_loss_metadata(
                            dropped=dropped_feature_count, observed=validation.total
                        ),
                    },
                )

        try:
            load = await load_all(
                _validated_batches(), _geo_load_context(geo_applied, current_dataset, geo_stats)
            )
        except Failure:
            if strict_failure or dataset_lost:
                finding_spool.seek(0)
                while findings := _load_finding_chunk(finding_spool):
                    await _strict_failure_finding_client(
                        context, client
                    ).record_address_validation_findings(
                        tuple(
                            replace(
                                finding,
                                linked=False,
                                source_record_key=None,
                                feature_id=None,
                            )
                            for finding in findings
                        ),
                        provider=provider,
                        dataset_key=dataset_key,
                        run_id=_dagster_run_id(context),
                    )
            raise

        finding_spool.seek(0)
        finding_sync_called = False
        while findings := _load_finding_chunk(finding_spool):
            sync = await client.record_address_validation_findings(
                findings,
                provider=provider,
                dataset_key=dataset_key,
                run_id=_dagster_run_id(context),
            )
            finding_sync_called = True
            sync_observed += sync.observed_count
            sync_unique += sync.unique_count
            sync_upserted += sync.upserted_count
        if not finding_sync_called:
            sync = await client.record_address_validation_findings(
                (),
                provider=provider,
                dataset_key=dataset_key,
                run_id=_dagster_run_id(context),
            )
            sync_observed += sync.observed_count
            sync_unique += sync.unique_count
            sync_upserted += sync.upserted_count
    result = DagsterFeatureLoadResult(
        provider=provider,
        dataset_key=dataset_key,
        feature_ids=tuple(feature_ids),
        load=load,
        address_validation=validation,
        observation_receipt=AddressFindingObservationReceipt(
            authoritative_snapshot_complete=authoritative_snapshot_complete,
            source_observations=validation.total,
            findings_observed=sync_observed,
            findings_unique=sync_unique,
            findings_upserted=sync_upserted,
            finding_persistence_complete=sync_unique == sync_upserted,
        ),
        feature_ids_complete=loaded_feature_count <= FEATURE_ID_METADATA_LIMIT,
    )
    metadata = result.as_metadata()
    if dropped_feature_count:
        metadata["address_validation_dropped_count"] = dropped_feature_count
        metadata["address_validation_dropped_feature_ids"] = dropped_feature_ids
        metadata["address_validation_dropped_feature_ids_truncated"] = (
            dropped_feature_ids_truncated
        )
    if geo_applied is not None:  # 배선 안 된 경로(테스트 대역 포함)는 context.log를 건드리지 않는다
        metadata.update(
            geo_run_metadata(geo_applied, current_dataset, geo_stats, log=context.log)
        )
    _add_output_metadata(context, metadata)
    return result


def _address_validation_findings(
    validation: FeatureAddressValidationSummary,
    *,
    provider: str,
    dataset_key: str,
    loaded_feature_ids: frozenset[str] | set[str],
    dropped_feature_ids: frozenset[str],
    source_identities: Mapping[str, tuple[str, str]],
) -> list[AddressValidationFinding]:
    """검증 issue → durable finding (T-VN-H30A).

    ``dedupe_key``는 provider/dataset/code와 source entity **type+id** 전체를
    SHA256으로 만든다.

    ``source_record_key``를 쓰면 안 된다 — 그 키는 ``raw_payload_hash``에서 파생되므로
    (``core.ids.make_source_record_key``) provider export에서 무관한 필드 하나만 바뀌어도
    새 key가 되고, 같은 문제가 **매 export마다 새 열린 이슈**로 쌓인다. MOIS 규모(977k)에서는
    큐가 단조 증가한다. source entity type+id는 payload 변경과 무관하게 안정적이다.
    """
    findings: list[AddressValidationFinding] = []
    for issue in validation.issues:
        linked = issue.feature_id in loaded_feature_ids
        identity = source_identities.get(issue.source_record_key)
        if identity is None:
            raise ValueError(
                "주소 검증 finding의 source identity가 없음: "
                f"{issue.source_record_key}"
            )
        source_entity_type, source_entity_id = identity
        findings.append(
            AddressValidationFinding(
                dedupe_key=make_integrity_finding_key(
                    provider=provider,
                    dataset_key=dataset_key,
                    source_entity_type=source_entity_type,
                    source_entity_id=source_entity_id,
                    violation_type=issue.code,
                ),
                violation_type=issue.code,
                severity=issue.severity,
                message=issue.message,
                provider=provider,
                dataset_key=dataset_key,
                source_record_key=issue.source_record_key,
                feature_id=issue.feature_id,
                linked=linked,
                payload={
                    "feature_id": issue.feature_id,
                    "source_record_key": issue.source_record_key,
                    "provider_address": issue.provider_address,
                    "bjd_code": issue.bjd_code,
                    "sigungu_code": issue.sigungu_code,
                    "dropped": issue.feature_id in dropped_feature_ids,
                },
            )
        )
    return findings


def _load_finding_chunk(spool: object) -> tuple[AddressValidationFinding, ...]:
    """pickle spool의 다음 bounded finding chunk를 읽는다."""

    try:
        value = pickle.load(spool)  # type: ignore[arg-type]
    except EOFError:
        return ()
    if not isinstance(value, tuple) or not all(
        isinstance(item, AddressValidationFinding) for item in value
    ):
        raise RuntimeError("address validation finding spool이 손상되었습니다.")
    return value


def _merge_validation_summaries(
    left: FeatureAddressValidationSummary,
    right: FeatureAddressValidationSummary,
) -> FeatureAddressValidationSummary:
    merged_grades = Counter(left.evidence_grade_counts)
    merged_grades.update(right.evidence_grade_counts)
    merged_name_states = Counter(left.name_state_counts)
    merged_name_states.update(right.name_state_counts)
    return FeatureAddressValidationSummary(
        total=left.total + right.total,
        issue_count=left.issue_count + right.issue_count,
        error_count=left.error_count + right.error_count,
        warning_count=left.warning_count + right.warning_count,
        # T-VN-H28B: 커버리지를 합치지 않으면 batch가 2개 이상인 run에서 빈 dict가 나가
        # "측정 안 됨"과 "잴 것이 없음"을 구분할 수 없게 된다.
        evidence_grade_counts=dict(merged_grades),
        name_state_counts=dict(merged_name_states),
        issues=(left.issues + right.issues)[:ADDRESS_VALIDATION_ISSUE_METADATA_LIMIT],
    )


def _geo_load_context(
    geo_applied: GeoApplied | None,
    current_dataset: DatasetRef | None,
    geo_stats: GeoCallStats | None,
) -> GeoLoadContext | None:
    """적재 경로에 넘길 geo 입력. 관측 토큰은 stats의 집합을 **그대로** 가리킨다(배치 경로에서
    적재 시점까지 본 토큰이 다 보이게)."""
    if geo_applied is None:
        return None
    return GeoLoadContext(
        geo_applied=geo_applied,
        current_dataset=current_dataset,
        # 계수가 없으면 None — geo를 쓰는 run이면 effective_token이 닫힌다(fail closed).
        observed_data_tokens=geo_stats.observed_data_tokens if geo_stats is not None else None,
    )


async def _confirm_geo_behind_cache(geo_stats: GeoCallStats | None) -> None:
    """캐시가 답한 run의 빈 답이 geo 장애 때문이 아닌지, 쓰기 전에 마지막으로 확인한다."""
    if geo_stats is not None and geo_stats.confirm_empty_answers is not None:
        await geo_stats.confirm_empty_answers()


def _raise_if_empty_answers_exceeded(
    geo_applied: GeoApplied | None,
    geo_stats: GeoCallStats | None,
    *,
    dataset_key: str,
    ratio: float | None = None,
) -> None:
    """비-MOIS run의 역지오코딩 빈 답 비율이 문턱을 넘으면 run을 실패시킨다(ADR-109 결정 4).

    ``ratio``가 None이면 settings 문턱(``mois_geocode_degraded_ratio``)을 쓴다.

    분모는 ``calls['reverse']``(좌표 있는 행만 reverse로 간다)와 캐시가 답한 좌표의 합이다. 캐시가
    답한 좌표를 빼면 매번 다시 묻는 빈 답만 남아, geo가 멀쩡해도 문턱을 넘는다. 분자는 행 단위
    최종 빈 답 ``empty[REVERSE_RESULT_EMPTY_KEY]``(region fallback까지 비었을 때) — 둘 다 run 전체
    누적이다. 문턱·표본 하한은 MOIS와 같은 :mod:`.geocode_ratio`다. MOIS는 이 wrapper에
    ``geo_stats``를 넘기지 않으므로 여기 걸리지 않는다 — 자기 루프에서 degraded로 끝낸다.
    """
    if geo_applied is None or not geo_applied.reverse or geo_stats is None:
        return
    total = geo_stats.calls.get("reverse", 0) + geo_stats.cache.get("hit", 0)
    empty = geo_stats.empty.get(REVERSE_RESULT_EMPTY_KEY, 0)
    if ratio is None:
        ratio = KorTravelMapSettings().mois_geocode_degraded_ratio
    if geocode_ratio_exceeded(empty=empty, total=total, ratio=ratio):
        raise Failure(
            description=(
                f"{dataset_key}: kor-travel-geo 역지오코딩 빈 답 {empty}/{total}건 — 문턱 "
                f"{ratio:.0%} 초과. geo 부분장애로 보고 적재하지 않는다(주소 열을 비우고 현재 "
                "토큰으로 봉인하지 않도록 — ADR-109 결정 4)."
            ),
            metadata={
                "geo_reverse_calls": total,
                "geo_reverse_empty": empty,
                "geo_empty_ratio_threshold": ratio,
            },
        )


def geo_run_metadata(
    geo_applied: GeoApplied | None,
    current_dataset: DatasetRef | None,
    geo_stats: GeoCallStats | None,
    *,
    log: logging.Logger,
) -> dict[str, object]:
    """run의 geo 사용 신호·현재 토큰·관측 불일치를 output metadata로 낸다(ADR-109 결정 2·3).

    ``geo_applied``가 None인 호출(아직 배선되지 않은 경로 — MOIS 재개형 적재는 T-GR-03)은 아무것도
    싣지 않는다. 응답이 run-scoped 현재 토큰과 다른 ``data_token``을 냈으면 WARNING 1건 +
    ``geo_dataset_mismatch=true`` — 그 run의 스탬프는 옛 토큰이고 다음 센서 tick이 다시 계획한다.
    경고는 ``log``(적재 wrapper가 넘기는 ``context.log``)로 낸다 — 모듈 logger는
    ``managed_python_loggers``에 없어 Dagster event stream에 닿지 않는다.
    """
    if geo_applied is None:
        return {}
    observed = sorted(geo_stats.observed_data_tokens) if geo_stats is not None else []
    mismatch = geo_dataset_mismatch(current_dataset, observed)
    if mismatch:
        log.warning(
            "kor-travel-geo 데이터셋이 run 도중 바뀌었다: run-scoped %s, 응답 관측 %s — "
            "이 run의 스탬프는 옛 토큰이다(다음 tick이 다시 계획한다)",
            current_dataset.data_token if current_dataset is not None else None,
            observed,
        )
    # 저장값 재사용(ADR-116), 캐시, 시도가 달라 버린 답의 계수다.
    # run 누적이다(같은 resource 계수를 가리킨다).
    reuse = (
        {
            name: value
            for name, value in geo_stats.as_metadata().items()
            if name.startswith(("geo_reuse_", "geo_cache_", "geo_sido_"))
        }
        if geo_stats is not None
        else {}
    )
    return {
        "geo_applied_reverse": geo_applied.reverse,
        "geo_applied_geocode": geo_applied.geocode,
        "geo_data_token": (
            current_dataset.data_token
            if current_dataset is not None and current_dataset.data_token is not None
            else "none"
        ),
        "geo_dataset_mismatch": mismatch,
        **reuse,
    }


def _add_output_metadata(
    context: AssetExecutionContext, metadata: Mapping[str, object]
) -> None:
    """asset output metadata를 싣는다 — **분자를 여기서 합친다.**

    이 함수가 **feature asset 경로의 초크포인트**다. 그래서 "이 run이 upstream에
    몇 번 요청했는가"를 여기서 한 번 합치면 asset을 하나씩 고치지 않아도 된다.

    **이 패키지에서 metadata를 내보내는 유일한 자리는 아니다.** op/sensor/maintenance
    쪽은 ``context.add_output_metadata``를 직접 부른다(그쪽은 분자를 스스로 싣는다).
    feature asset이 그 길로 새면 센 값이 버려지므로 - 실제로 visitkorea enrichment
    asset이 그랬다(2026-09-13 3차 적대 리뷰) - ``tests/lint``가 feature asset
    모듈에서 직접 호출을 막는다.

    **이 자리는 성공한 run만 덮는다.** 실패한 step은 output을 내지 않으므로 여기서
    실은 값은 사라진다 — 2026-09-13 2차 적대 리뷰가 종전 문장("실패 경로에도 함께
    실린다")을 거짓으로 판정했다. 실패한 run의 소비량은 쿼터 소진이면
    :mod:`~.quota_exhaustion`의 ``Failure`` metadata가, 그 밖이면
    :func:`~.feature_operation_tracking._log_spend_on_failure`의 경고 로그가 받는다.

    **호출자가 이미 그 key를 담았으면 덮지 않는다.** 자기 수를 아는 asset이
    있다면 그쪽이 더 정확하다.
    """

    merged = dict(metadata)
    observed = observed_upstream_requests()
    if observed is not None and UPSTREAM_REQUESTS_METADATA_KEY not in merged:
        merged[UPSTREAM_REQUESTS_METADATA_KEY] = observed
    try:
        context.add_output_metadata(merged)
    except Exception as exc:
        if exc.__class__.__name__ != "DagsterInvalidPropertyError":
            raise


def _source_identities(
    bundles: Sequence[FeatureBundle],
) -> dict[str, tuple[str, str]]:
    """``source_record_key`` → 원천 entity type+id."""
    return {
        bundle.source_record.source_record_key: (
            bundle.source_record.source_entity_type,
            bundle.source_record.source_entity_id,
        )
        for bundle in bundles
    }


def _dagster_run_id(
    context: AssetExecutionContext, *, resolved_run_id: str | None = None
) -> str | None:
    """이 step attempt의 외부 식별자. 직접 호출에서는 없을 수 있다 (T-VN-H32R).

    ``run_id``가 없으면 immutable observation generation을 만들지 않고 close receipt도
    발행하지 않는다. 직접 호출은 absence를 증명하지 못하므로 **닫지 않는 쪽**으로
    fail-safe한다. Dagster retry는 같은 run 안에서도 서로 다른 observation set이므로
    attempt 1부터 suffix를 붙인다. 최초 attempt는 기존 receipt identity를 보존한다.
    """
    if resolved_run_id is None:
        try:
            run_id = context.run_id
        except Exception:
            return None
    else:
        # caller가 정본 run guard로 고정한 ID에 같은 attempt framing만 적용한다.
        if not isinstance(resolved_run_id, str) or not resolved_run_id.strip():
            return None
        run_id = resolved_run_id
    if not run_id:
        return None
    try:
        retry_number = int(context.retry_number)
    except Exception:
        retry_number = 0
    normalized_run_id = str(run_id)
    return (
        normalized_run_id
        if retry_number <= 0
        else f"{normalized_run_id}::retry:{retry_number}"
    )


def _strict_failure_finding_client(
    context: AssetExecutionContext,
    fallback: AsyncKorTravelMapClient,
) -> AsyncKorTravelMapClient:
    """외부 data transaction이 rollback돼도 strict 실패 증거는 별도 commit한다."""
    try:
        candidate = context.resources.feature_update_evidence_client
    except Exception:
        return fallback
    return candidate if isinstance(candidate, AsyncKorTravelMapClient) else fallback
