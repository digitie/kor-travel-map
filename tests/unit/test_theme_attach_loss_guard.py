"""MCST 붙임 apply 손실 가드 — 빈·급감 snapshot이 판정·link를 못 지운다(T-F1-THEME-EMPTY-SNAPSHOT).

판정이 전부 지워지면 F1의 MCST 면제 경계(그 dataset 판정의 최신 ``decided_at``)가 ``-infinity``가
되어 옛 ambiguous·unresolved·부재 entity가 F1 ERROR로 돌아온다. 종전 가드는 link만, 그것도 20개
이상일 때만 봤다.
"""

from __future__ import annotations

import pytest

from kortravelmap.infra.theme_attach_repo import ThemeAttachReport, _loss_refusal


@pytest.mark.parametrize(
    ("links", "decisions"),
    [
        ((1, 1), (3, 3)),  # link 20개 미만 — 종전 가드가 통과시키던 모양
        ((0, 0), (2, 2)),  # link 없이 판정만(ambiguous·unresolved만 남은 dataset)
        ((5, 5), (0, 0)),  # 판정 없이 link만
    ],
)
def test_empty_snapshot_is_refused_whatever_the_count(
    links: tuple[int, int], decisions: tuple[int, int]
) -> None:
    reason = _loss_refusal(observed=0, links=links, decisions=decisions)
    assert reason is not None
    assert "빈 snapshot" in reason


def test_empty_snapshot_on_an_empty_dataset_is_accepted() -> None:
    """지울 것이 없으면(첫 적재가 빈 파일) 거부할 이유가 없다."""
    assert _loss_refusal(observed=0, links=(0, 0), decisions=(0, 0)) is None


def test_small_natural_change_is_accepted() -> None:
    assert _loss_refusal(observed=9, links=(3, 1), decisions=(10, 1)) is None


def test_decision_shrink_is_refused_like_links() -> None:
    """link가 적은 dataset도 판정이 20% 넘게(20개 이상) 빠지면 거부한다."""
    reason = _loss_refusal(observed=30, links=(2, 0), decisions=(80, 50))
    assert reason is not None
    assert "판정 80개 중 50개" in reason


def test_link_shrink_is_still_refused() -> None:
    reason = _loss_refusal(observed=30, links=(60, 40), decisions=(60, 10))
    assert reason is not None
    assert "enrichment link 60개 중 40개" in reason


def test_shrink_below_the_floor_is_accepted() -> None:
    """빼려는 수가 20개 미만이면 비율과 무관하게 받아들인다(작은 집합의 자연 변동)."""
    assert _loss_refusal(observed=2, links=(10, 8), decisions=(30, 19)) is None


@pytest.mark.parametrize(
    ("existing", "absent", "refused"),
    [
        (100, 20, False),  # absent == existing × 0.2 — 초과만 거부한다
        (100, 21, True),
        (99, 20, True),  # absent == 20(하한) — 본다, 20 > 19.8
        (200, 19, False),  # 하한 미만
        (5000, 1000, False),  # 큰 집합에서도 경계는 정확하다(float 반올림 없음)
        (5000, 1001, True),
    ],
)
def test_exact_boundaries(existing: int, absent: int, refused: bool) -> None:
    for links, decisions in (((existing, absent), (0, 0)), ((0, 0), (existing, absent))):
        reason = _loss_refusal(observed=existing - absent, links=links, decisions=decisions)
        assert (reason is not None) is refused


def test_override_is_recorded_in_run_metadata_only_when_used() -> None:
    plain = ThemeAttachReport(mode="apply", dataset_key="mcst_x")
    assert "theme_attach_loss_guard_overridden" not in plain.as_metadata()
    overridden = ThemeAttachReport(
        mode="apply",
        dataset_key="mcst_x",
        decisions_removed=3,
        loss_guard_overridden="빈 snapshot이 판정 3개를 전부 지우려 한다(관측 0행)",
    )
    recorded = str(overridden.as_metadata()["theme_attach_loss_guard_overridden"])
    assert recorded.startswith("빈 snapshot")
