"""갱신 정책이 꺼진 자료의 적재 run을 시작에서 멈춘다.

관리 화면의 시작과 "지금 실행"은 API가 먼저 막는다. 그 밖의 시작(Dagster 화면의 직접 실행,
재실행, backfill, 켜진 채 저장된 schedule)은 모두 run 안의 ``feature_operation_guard`` 초기화를
지나므로 여기서 막는다.

막힌 run은 실패가 아니라 **CANCELED**로 끝난다. Dagster는 실행 중 예외가 났을 때 run이
CANCELING이면 CANCELED로 마감한다. 그래서 먼저 CANCELING으로 바꾸고 사유를 남긴 뒤 예외를
던진다. CANCELED는 손으로 취소한 run처럼 기록만 남고 실패 경보를 보내지 않는다.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any, Final, NoReturn

from kortravelmap.providers.feature_operation_registry import FEATURE_OPERATION_HANDLERS
from kortravelmap.settings import KorTravelMapSettings

from dagster import DagsterRunStatus

POLICY_SKIPPED_RUN_TAG: Final = "kor_travel_map.refresh_policy_skipped_run"
"""정책 때문에 건너뛴 run의 id. 재실행이 tag를 물려받아도 값이 달라 새 run과 섞이지 않는다."""

POLICY_SKIP_MESSAGE: Final = "갱신 정책이 꺼져 건너뜀"


class RefreshPolicyDisabled(RuntimeError):
    """이 run이 실을 자료의 갱신 정책이 모두 꺼져 있다."""


def policy_skipped(run: Any) -> bool:
    """정책 때문에 건너뛰어 취소된 run인지."""
    skipped: bool = run.tags.get(POLICY_SKIPPED_RUN_TAG) == run.run_id
    return skipped and run.status == DagsterRunStatus.CANCELED


def run_operation_groups(run: Any, operation_key: str | None) -> tuple[tuple[str, ...], ...]:
    """run이 실행하는 적재 단위마다 후보 operation key.

    job으로 시작한 run은 operation 하나다. asset을 골라 시작한 run은 operation tag가 없어 asset마다
    찾는다. asset 하나를 자료별 job이 나눠 쓰면(공공데이터 파일) 후보가 여럿이다.
    """
    if operation_key is None and run.job_name in FEATURE_OPERATION_HANDLERS:
        operation_key = run.job_name
    if operation_key is not None:
        return ((operation_key,),)
    selected = {key.to_user_string() for key in run.asset_selection or ()}
    return tuple(
        tuple(
            handler.operation_key
            for handler in FEATURE_OPERATION_HANDLERS.values()
            if asset_key in handler.asset_keys
        )
        for asset_key in sorted(selected)
    )


def _configured_dataset_keys(run_config: Mapping[str, Any]) -> frozenset[str]:
    """run_config가 resource마다 고른 자료(KNPS·공공데이터 파일)."""
    return frozenset(
        str(config["dataset_key"])
        for resource in (run_config.get("resources") or {}).values()
        if isinstance(resource, Mapping)
        and isinstance(config := resource.get("config"), Mapping)
        and config.get("dataset_key")
    )


def _default_dataset_keys() -> frozenset[str]:
    """run_config로 고르지 않았을 때 resource가 쓰는 자료."""
    settings = KorTravelMapSettings()
    return frozenset(
        {
            settings.knps_point_dataset_key,
            settings.knps_geometry_dataset_key,
            settings.datagokr_file_data_dataset_key,
        }
    )


def disabled_datasets(
    run: Any,
    states: Mapping[str, Mapping[str, bool]],
    *,
    groups: Collection[Collection[str]],
    declared: Collection[str],
) -> tuple[str, ...]:
    """이 run을 멈추게 하는 자료. 비면 그대로 실행한다.

    적재 단위가 실을 자료를 run_config → 실행 manifest 선언 → resource 기본값 순서로 정하고,
    정해지지 않으면 그 단위의 자료 전부로 본다. 그 자료가 **모두** 꺼졌을 때만 멈춘다.
    asset을 여럿 고른 run은 한 단위만 꺼져 있어도 멈춘다. 꺼진 자료를 빼고 다시 실행한다.
    """
    choices = (_configured_dataset_keys(run.run_config or {}), declared, _default_dataset_keys())
    disabled: set[str] = set()
    for group in groups:
        members: dict[str, bool] = {}
        for operation_key in group:
            members.update(states.get(operation_key, {}))
        chosen = next(
            (keys for choice in choices if (keys := members.keys() & set(choice))),
            set(members),
        )
        if chosen and not any(members[key] for key in chosen):
            disabled |= chosen
    return tuple(sorted(disabled))


def skip_run(instance: Any, run: Any, datasets: Collection[str]) -> NoReturn:
    """run을 CANCELING으로 바꾸고 사유를 남긴 뒤 멈춘다."""
    message = f"{POLICY_SKIP_MESSAGE}: {', '.join(datasets)}"
    if run.status != DagsterRunStatus.CANCELING:
        instance.add_run_tags(run.run_id, {POLICY_SKIPPED_RUN_TAG: run.run_id})
        instance.report_run_canceling(run, message=message)
    raise RefreshPolicyDisabled(message)
