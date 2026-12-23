"""갱신 정책이 꺼진 자료의 적재 run을 적재 전에 멈춘다.

관리 화면의 시작과 "지금 실행"은 API가 먼저 막는다. 그 밖의 시작(Dagster 화면의 직접 실행,
재실행, backfill, 켜진 채 저장된 schedule)은 모두 run 안의 ``feature_operation_guard``를 쓰므로
여기서 막는다.

**판정과 멈춤은 자리가 다르다.** 판정은 guard를 만들 때 하고, 멈춤은 asset 본문의 시작에서 한다.
Dagster는 resource 초기화 실패를 asset의 재시도 정책대로 다시 하고 ``allow_retries=False``도 보지
않는다. 그래서 초기화에서 멈추면 재시도를 기다리는 동안 run이 실행 자리를 잡고 있다. guard는 멈출
자료를 싣기만 하고, 원천을 읽는 resource는 그 표시를 보면 외부 호출 없이 빈 값을 준다.

막힌 run은 실패가 아니라 **CANCELED**로 끝난다. Dagster는 step이 실패했을 때 run이 CANCELING이면
CANCELED로 마감한다. 그래서 먼저 CANCELING으로 바꾸고 사유를 남긴 뒤 예외를 던진다. CANCELED는
손으로 취소한 run처럼 기록만 남고 실패 경보를 보내지 않는다.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any, Final, NamedTuple, NoReturn

from kortravelmap.providers.feature_operation_registry import FEATURE_OPERATION_HANDLERS
from kortravelmap.settings import KorTravelMapSettings

from dagster import DagsterRunStatus, Failure

POLICY_SKIPPED_RUN_TAG: Final = "kor_travel_map.refresh_policy_skipped_run"
"""정책 때문에 건너뛴 run의 id. 재실행이 tag를 물려받아도 값이 달라 새 run과 섞이지 않는다."""

POLICY_SKIP_MESSAGE: Final = "갱신 정책이 꺼져 건너뜀"


_ALL_ASSETS_JOB: Final = "__ASSET_JOB"
"""asset을 골라 시작한 run의 job 이름. 고르지 않으면 모든 asset을 실행한다."""


class _DatasetChoice(NamedTuple):
    """자료 하나를 골라 싣는 asset이 그 자료를 읽는 resource들과 기본값 설정."""

    resources: tuple[str, str]
    setting: str


_DATASET_CHOICES: Final[Mapping[str, _DatasetChoice]] = {
    "feature_place_knps_points": _DatasetChoice(
        ("knps_point_dataset_key", "knps_point_records"), "knps_point_dataset_key"
    ),
    "feature_geometry_knps_records": _DatasetChoice(
        ("knps_geometry_dataset_key", "knps_geometry_records"), "knps_geometry_dataset_key"
    ),
    "feature_place_datagokr_file_data": _DatasetChoice(
        ("datagokr_file_data_dataset_key", "datagokr_file_data_records"),
        "datagokr_file_data_dataset_key",
    ),
}


def policy_skipped(run: Any) -> bool:
    """정책 때문에 건너뛰어 취소된 run인지."""
    skipped: bool = run.tags.get(POLICY_SKIPPED_RUN_TAG) == run.run_id
    return skipped and run.status == DagsterRunStatus.CANCELED


def run_operation_groups(run: Any, operation_key: str | None) -> tuple[tuple[str, ...], ...]:
    """run이 실행하는 적재 단위마다 후보 operation key.

    job으로 시작한 run은 operation 하나다. asset을 골라 시작한 run은 operation tag가 없어 asset마다
    찾는다. asset을 고르지 않았으면 전부다. asset 하나를 자료별 job이 나눠 쓰면(공공데이터 파일)
    후보가 여럿이다.
    """
    if operation_key is None and run.job_name in FEATURE_OPERATION_HANDLERS:
        operation_key = run.job_name
    if operation_key is not None:
        return ((operation_key,),)
    nothing_selected = not run.asset_selection and not run.asset_check_selection
    if run.job_name == _ALL_ASSETS_JOB and nothing_selected:
        selected = {key for item in FEATURE_OPERATION_HANDLERS.values() for key in item.asset_keys}
    else:
        selected = {key.to_user_string() for key in run.asset_selection or ()}
    return tuple(
        tuple(
            handler.operation_key
            for handler in FEATURE_OPERATION_HANDLERS.values()
            if asset_key in handler.asset_keys
        )
        for asset_key in sorted(selected)
    )


def _chosen_dataset_keys(
    group: Collection[str], run_config: Mapping[str, Any]
) -> frozenset[str]:
    """자료를 골라 싣는 asset이 실제로 읽을 자료. 고르는 asset이 아니면 빈 집합.

    자료 이름과 레코드를 resource 둘이 따로 고른다. 둘이 어긋날 수 있으므로 모두 담고, 비운 쪽은
    resource와 같은 기본값으로 채운다.
    """
    configured = run_config.get("resources") or {}
    chosen: set[str] = set()
    for operation_key in group:
        for asset_key in FEATURE_OPERATION_HANDLERS[operation_key].asset_keys:
            if (choice := _DATASET_CHOICES.get(asset_key)) is None:
                continue
            default = getattr(KorTravelMapSettings(), choice.setting)
            for name in choice.resources:
                config = (configured.get(name) or {}).get("config") or {}
                chosen.add(str(config.get("dataset_key") or default))
    return frozenset(chosen)


def disabled_datasets(
    run: Any,
    states: Mapping[str, Mapping[str, bool]],
    *,
    groups: Collection[Collection[str]],
    declared: Collection[str],
) -> tuple[str, ...]:
    """이 run을 멈추게 하는 자료. 비면 그대로 실행한다.

    - 자료를 골라 싣는 asset(KNPS, 공공데이터 파일)은 고른 자료가 **하나라도** 꺼졌으면 멈춘다.
    - 여러 자료를 함께 싣는 asset은 실행 manifest가 선언한 자료(없으면 전부)가 **모두** 꺼졌을
      때만 멈춘다.
    - asset을 여럿 고른 run은 한 asset만 막혀도 멈춘다. 꺼진 자료를 빼고 다시 실행한다.
    """
    everything = {key: on for members in states.values() for key, on in members.items()}
    disabled: set[str] = set()
    for group in groups:
        members = {key for operation_key in group for key in states.get(operation_key, {})}
        chosen = _chosen_dataset_keys(group, run.run_config or {})
        disabled |= {key for key in chosen if everything.get(key) is False}
        if chosen & members:
            continue
        together = members & set(declared) or members
        if together and not any(everything[key] for key in together):
            disabled |= together
    return tuple(sorted(disabled))


def skip_run(instance: Any, run_id: str, datasets: Collection[str]) -> NoReturn:
    """run을 CANCELING으로 바꾸고 사유를 남긴 뒤 재시도 없이 멈춘다.

    asset 본문에서만 부른다. 이미 끝났거나 취소 중인 run은 상태도 tag도 바꾸지 않는다.
    """
    message = f"{POLICY_SKIP_MESSAGE}: {', '.join(datasets)}"
    run = instance.get_run_by_id(run_id)
    if run is not None and not run.is_finished and run.status != DagsterRunStatus.CANCELING:
        instance.add_run_tags(run_id, {POLICY_SKIPPED_RUN_TAG: run_id})
        instance.report_run_canceling(run, message=message)
    raise Failure(description=message, allow_retries=False)
