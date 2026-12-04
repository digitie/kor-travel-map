"""표준데이터 공개 파일 snapshot 적재 가드 — 은퇴 급감·좌표 결측(ADR-132 리뷰 반영).

도시공원·농어촌체험휴양마을 공개 파일은 **여러 제공기관 파일의 합집합**이다(포털이 매월 초
기관 등록분을 병합한다). 체험마을은 한국농어촌공사 1,111행 + 한국어촌어항공단 150행
(2026-11-30), 도시공원은 지자체 236곳이다. 한 기관 파일이 병합에서 빠지면 snapshot은 선언
건수·페이지 검산을 그대로 통과한 채 줄어들고, 부재 은퇴(``retire_absent_from_snapshot``)는
그 기관의 장소를 전부 내린다. 그래서 은퇴 적재 **전에** 직전 활성 entity와 이번 snapshot을
비교해, 부재 비율이 상한을 넘거나 활성 entity가 있던 기관이 통째로 빠지면 아무것도 쓰지
않고 멈춘다(fail-closed).

좌표 결측 가드는 정지오코딩 폭주를 막는다 — 원천 좌표 표기가 바뀌면(비숫자·도분초) 모든
행이 "좌표 없음"이 되어 행마다 geo를 부른다.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Final

from dagster import Failure

if TYPE_CHECKING:
    from kortravelmap.providers.standard_data import StandardRowSelection

__all__ = [
    "GEOCODE_DEMAND_FLOOR",
    "GEOCODE_DEMAND_MAX_RATIO",
    "RETIRE_GROUP_MIN_ACTIVE",
    "RetirementCheck",
    "check_snapshot_retirement",
    "guard_snapshot_retirement",
    "khoa_beach_sido_of",
    "refuse_geocode_storm",
    "refuse_unsafe_retirement",
    "standard_institution_of",
]

RETIRE_GROUP_MIN_ACTIVE: Final = 5
"""제공기관이 "통째로 빠졌다"고 볼 최소 직전 활성 수. 이보다 작은 기관은 부재 비율 가드가 덮는다."""

GEOCODE_DEMAND_MAX_RATIO: Final = 0.05
"""정지오코딩이 필요한 행(좌표 결측 + 대표점)의 상한 비율. 2026-11-30 실측: 도시공원
6,009행 중 143행(2.4%, 결측 1 + 대표점 142), 체험마을 1,261행 중 0."""
GEOCODE_DEMAND_FLOOR: Final = 50
"""작은 snapshot에서 몇 행이 비율을 넘기는 일로 멈추지 않게 하는 하한."""


def _failure_metadata(values: Mapping[str, object]) -> dict[str, Any]:
    """``Failure(metadata=…)``가 받는 모양(값은 JSON 호환 원시값·목록·dict다)."""
    return dict(values)


def khoa_beach_sido_of(raw_data: Mapping[str, Any]) -> str | None:
    """해양수산부 해수욕장 원천 raw → 시도(``sido_name``). fetcher가 시도별로 페이지를 돈다."""
    value = raw_data.get("sido_name")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def standard_institution_of(raw_data: Mapping[str, Any]) -> str | None:
    """원천 raw → 제공기관 식별(기관코드 우선, 없으면 제공기관명 ``INSTT_NM``)."""
    for key in ("instt_code", "instt_nm"):
        value = raw_data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


@dataclass(frozen=True)
class RetirementCheck:
    """은퇴 적재 전 비교 결과 — 직전 활성 entity 대비 이번 snapshot."""

    previous_active: int
    absent: int
    max_absent_ratio: float
    missing_groups: tuple[str, ...] = ()
    group_previous: Mapping[str, int] | None = None
    explained_absent: tuple[str, ...] = ()
    """이번 snapshot에 없지만 호출자가 이유를 아는 직전 활성 entity(키 규칙 변경·의도한 거름).
    ``absent``에 세지 않는다 — 그래도 적재는 이들을 은퇴시킨다."""

    @property
    def absent_ratio(self) -> float:
        return self.absent / self.previous_active if self.previous_active else 0.0

    @property
    def disabled(self) -> bool:
        return self.max_absent_ratio >= 1.0

    @property
    def safe(self) -> bool:
        if self.disabled or self.previous_active == 0:
            return True
        return self.absent_ratio <= self.max_absent_ratio and not self.missing_groups

    def as_metadata(self) -> dict[str, object]:
        return {
            "retire_guard_previous_active": self.previous_active,
            "retire_guard_absent": self.absent,
            "retire_guard_absent_ratio": round(self.absent_ratio, 4),
            "retire_guard_max_absent_ratio": self.max_absent_ratio,
            "retire_guard_missing_institutions": list(self.missing_groups),
            "retire_guard_disabled": self.disabled,
            "retire_guard_explained_absent": len(self.explained_absent),
            "retire_guard_explained_absent_ids": list(self.explained_absent[:40]),
        }


def check_snapshot_retirement(
    previous: Mapping[str, str | None],
    snapshot_ids: Collection[str],
    snapshot_groups: Collection[str],
    *,
    max_absent_ratio: float,
    min_group_active: int = RETIRE_GROUP_MIN_ACTIVE,
) -> RetirementCheck:
    """직전 활성(``source_entity_id → 제공기관``)과 이번 snapshot을 비교한다(순수 함수).

    - 부재 = 직전 활성인데 snapshot에 없는 entity.
    - 기관이 **있다** = 그 기관 행이 snapshot에 하나라도 있거나, 그 기관의 직전 활성
      entity가 하나라도 snapshot에 남았다(기관 이름·코드가 바뀌어도 entity가 남으면 빠진 것이
      아니다). 직전 활성이 ``min_group_active`` 이상인 기관이 없으면 ``missing_groups``에 든다.
    """
    present = set(snapshot_ids)
    groups_now = {group for group in snapshot_groups if group}
    absent = sum(1 for entity_id in previous if entity_id not in present)
    counts: dict[str, int] = {}
    survived: set[str] = set()
    for entity_id, group in previous.items():
        if not group:
            continue
        counts[group] = counts.get(group, 0) + 1
        if entity_id in present:
            survived.add(group)
    missing = tuple(
        sorted(
            group
            for group, count in counts.items()
            if count >= min_group_active and group not in groups_now and group not in survived
        )
    )
    return RetirementCheck(
        previous_active=len(previous),
        absent=absent,
        max_absent_ratio=max_absent_ratio,
        missing_groups=missing,
        group_previous=counts,
    )


def refuse_unsafe_retirement(check: RetirementCheck, *, label: str, env_name: str) -> None:
    """가드가 안전하지 않다고 보면 적재 전에 재시도 없이 멈춘다(아무것도 쓰지 않는다)."""
    if check.safe:
        return
    reasons: list[str] = []
    remedies: list[str] = []
    if check.absent_ratio > check.max_absent_ratio:
        reasons.append(
            f"직전 활성 {check.previous_active}건 중 {check.absent}건"
            f"({check.absent_ratio:.1%})이 이번 snapshot에 없다(상한 {check.max_absent_ratio:.0%})"
        )
        remedies.append(f"원천이 정말 줄었음을 확인했으면 {env_name}을 그 run 한 번만 올린다")
    if check.missing_groups:
        missing = ", ".join(check.missing_groups)
        reasons.append(f"활성 장소가 있던 묶음(제공기관·시도)이 통째로 빠졌다: {missing}")
        # 기관 부재 검사는 비율 상한과 별개다 — 상한을 올려도 풀리지 않는다(리뷰 Low).
        remedies.append(
            f"기관 부재 검사는 비율 상한을 올려도 풀리지 않고 {env_name}=1.0(가드 전체 끔)일 "
            "때만 꺼진다 — 그 기관이 정말 빠졌음을 확인한 run에서만 1.0으로 둔다"
        )
    raise Failure(
        description=(
            f"{label}: " + "; ".join(reasons) + " — 원천 목록 결손으로 보고 은퇴·적재 없이 "
            "멈춘다. " + "; ".join(remedies) + "."
        ),
        metadata=_failure_metadata(check.as_metadata()),
        allow_retries=False,
    )


async def guard_snapshot_retirement(
    client: object,
    *,
    provider: str,
    dataset_key: str,
    bundles: Sequence[Any],
    max_absent_ratio: float,
    label: str,
    env_name: str,
    explains_absent: Callable[[str, Collection[str]], bool] | None = None,
    group_of: Callable[[Mapping[str, Any]], str | None] = standard_institution_of,
    min_group_active: int = RETIRE_GROUP_MIN_ACTIVE,
) -> RetirementCheck:
    """DB의 직전 활성 원본을 읽어 :func:`check_snapshot_retirement` → 안전하지 않으면 멈춘다.

    읽지 못하면(client에 ``read_current_source_records``가 없음) 은퇴 판단 근거가 없으므로 멈춘다.

    ``explains_absent(직전 entity id, 이번 snapshot id 집합)``가 참인 부재는 원천 결손이 아니라
    호출자가 아는 변화(자연키 규칙 변경·의도한 거름)라 부재 비율에서 뺀다 — metadata에 따로 남고,
    적재는 그대로 은퇴시킨다. 설명하지 못한 부재만 가드가 센다.

    ``group_of``는 "통째로 빠지면 원천 결손"으로 볼 묶음(기본 제공기관)이다 — 해양수산부 해수욕장은
    시도별로 페이지를 돌므로 시도(:func:`khoa_beach_sido_of`)다. ``min_group_active``는 통째 부재를
    볼 묶음의 최소 직전 활성 수다(해수욕장은 1 — 울산처럼 몇 곳뿐인 시도도 통째로 빠지면 멈춘다).
    철회된 entity(``withdrawn_at``)는 직전 활성에 세지 않는다.
    """
    read = getattr(client, "read_current_source_records", None)
    if not callable(read):
        raise Failure(
            description=(
                f"{label}: 직전 활성 원본을 읽을 수 없다"
                "(client에 read_current_source_records 없음) "
                "— 은퇴 가드 없이 은퇴하지 않도록 멈춘다."
            ),
            allow_retries=False,
        )
    current, _expected = await read(provider=provider, dataset_key=dataset_key)
    # 이미 철회된 entity(병합 Feature가 다른 살아 있는 primary로 남아 연결만 남은 것)는 직전 활성이
    # 아니다 — 세면 매 run 같은 부재가 비율에 쌓인다(리뷰 M).
    previous = {
        str(record.source_entity_id): group_of(record.raw_data)
        for record in current
        if getattr(record, "withdrawn_at", None) is None
    }
    snapshot_ids = {str(bundle.source_record.source_entity_id) for bundle in bundles}
    explained = (
        tuple(
            sorted(
                entity_id
                for entity_id in previous
                if entity_id not in snapshot_ids and explains_absent(entity_id, snapshot_ids)
            )
        )
        if explains_absent is not None
        else ()
    )
    check = check_snapshot_retirement(
        previous,
        snapshot_ids | set(explained),
        [
            group
            for bundle in bundles
            if (group := group_of(bundle.source_record.raw_data))
        ],
        max_absent_ratio=max_absent_ratio,
        min_group_active=min_group_active,
    )
    if explained:
        check = replace(check, explained_absent=explained)
    refuse_unsafe_retirement(check, label=label, env_name=env_name)
    return check


def refuse_geocode_storm(selection: StandardRowSelection[Any], *, label: str) -> None:
    """정지오코딩이 필요한 행(좌표 결측 + 대표점)이 상한을 넘으면 변환 전에 멈춘다.

    원천 좌표 표기가 바뀌면 모든 행이 결측이 되어 행마다 geo를 부른다 — 그것은 적재가 아니라 원천
    형식 변화다. 재시도해도 같으므로 재시도하지 않는다.
    """
    rows = len(selection.rows)
    demand = selection.missing_coordinates + selection.shared_coordinate_rows
    limit = max(GEOCODE_DEMAND_FLOOR, int(rows * GEOCODE_DEMAND_MAX_RATIO))
    if demand > limit:
        raise Failure(
            description=(
                f"{label}: {rows}행 중 {demand}행(좌표 없음 {selection.missing_coordinates}·대표점 "
                f"{selection.shared_coordinate_rows})이 주소 정지오코딩을 요구한다(상한 {limit}) — "
                "원천 좌표 형식이 바뀐 것으로 보고 geo를 부르기 전에 멈춘다."
            ),
            metadata=_failure_metadata(selection.as_metadata()),
            allow_retries=False,
        )
