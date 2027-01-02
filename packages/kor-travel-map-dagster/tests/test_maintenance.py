"""consistency/dedup refresh Dagster job unit test."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock

import pytest
from dagster import Failure, build_op_context
from kortravelmap.client import (
    DEDUP_REGRESSION_METADATA_LIMIT,
    CacheTargetSnapshotGcDrainResult,
    DedupRefreshResult,
    DedupRescoreResult,
    DedupScoreRegression,
    IntegrityFindingSyncResult,
    dedup_regression_metadata,
)
from kortravelmap.core.dedup import DedupCandidate
from kortravelmap.dto import Address, Coordinate
from kortravelmap.infra.admin_feature_code_check_repo import AdminFeatureCodeCheck
from kortravelmap.infra.consistency import CaseResult, ConsistencyReport
from kortravelmap.infra.dedup_refresh_repo import DedupRefreshScope
from kortravelmap.infra.dedup_repo import DedupQueueResult
from kortravelmap.infra.feature_repo import BaseReprojectionBacklog
from kortravelmap.infra.search_prominence_repo import SearchProminenceRefreshResult

import kortravelmap.dagster.maintenance as maintenance_mod
from kortravelmap.dagster.maintenance import (
    DEFAULT_DEDUP_SCOPE_PAIRS,
    MAINTENANCE_RETRY_POLICY,
    OPS_CONSOLE_RETENTION,
    cache_target_snapshot_gc_job,
    consistency_dedup_refresh_job,
    drain_expired_cache_target_snapshots_op,
)

_DB_NOW = datetime(2026, 11, 30, 20, 45, 1, tzinfo=UTC)
"""fake client의 DB 시각 — 앱 시계(``datetime.now``)와 일부러 다르다."""

pytestmark = pytest.mark.filterwarnings(
    "ignore:Parameter `owners` of initializer `SensorDefinition.__init__`"
    ".*:dagster_shared.utils.warnings.BetaWarning"
)


@pytest.fixture(autouse=True)
def ledger_purge_calls(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, int]]:
    """hourly job의 원장 보존 삭제는 DB를 연다 — 단위 시험은 호출만 기록한다."""
    calls: list[dict[str, int]] = []

    async def _purge(*, hours: int, budget_seconds: int) -> tuple[int, int]:
        calls.append({"hours": hours, "budget_seconds": budget_seconds})
        return 4242, 17

    monkeypatch.setattr(maintenance_mod, "_purge_ops_event_ledger", _purge)
    return calls


def test_purge_ops_event_ledger_op_uses_24h_default_and_reports(
    ledger_purge_calls: list[dict[str, int]],
) -> None:
    context = build_op_context(op_config={})
    result = asyncio.run(maintenance_mod.purge_ops_event_ledger_op(context))
    assert result == {"purged_through": 4242, "deleted": 17, "retention_hours": 24}
    assert ledger_purge_calls == [{"hours": 24, "budget_seconds": 600}]



class _NoOpsConsoleTablesEngine:
    """476 전 DB 흉내 — ``to_regclass``가 언제나 NULL이라 운영 콘솔 보존 정비가 건너뛴다."""

    def __init__(self) -> None:
        self.checked: list[str] = []

    def connect(self) -> Any:
        engine = self

        class _Conn:
            async def __aenter__(self) -> Any:
                return self

            async def __aexit__(self, *exc: object) -> None:
                return None

            async def execute(self, _sql: object, params: dict[str, str]) -> Any:
                engine.checked.append(params["t"])
                return SimpleNamespace(scalar_one=lambda: False)

        return _Conn()


class _Client:
    engine: Any

    def __init__(self) -> None:
        self.engine = _NoOpsConsoleTablesEngine()
        self.pairs: list[tuple[DedupRefreshScope, DedupRefreshScope, bool]] = []
        self.pair_options: list[dict[str, object]] = []
        self.route_overlaps: list[
            tuple[DedupRefreshScope, DedupRefreshScope, float, float]
        ] = []
        self.siblings: list[tuple[DedupRefreshScope, bool]] = []
        self.sibling_options: list[dict[str, object]] = []
        self.consistency_calls: list[dict[str, Any]] = []
        self.notice_purge_calls: list[str] = []
        self.finding_purge_calls: list[str] = []
        self.snapshot_gc_calls: list[dict[str, object]] = []
        self.order: list[str] = []

    async def drain_expired_cache_target_snapshots(
        self, **kwargs: object
    ) -> CacheTargetSnapshotGcDrainResult:
        self.snapshot_gc_calls.append(kwargs)
        return CacheTargetSnapshotGcDrainResult(
            acquired=True,
            skipped=False,
            batches=3,
            deleted_items=2_500,
            deleted_headers=4,
            compacted_materials=6,
            remaining_items=17,
            remaining_headers=2,
            total_items=10_000,
            total_headers=20,
            unexpired_unreferenced_items=4_000,
            unexpired_unreferenced_headers=8,
            referenced_items=5_983,
            referenced_headers=10,
            observation_run_id=str(kwargs["observation_run_id"]),
            observed_at=datetime(2026, 8, 2, 1, 0, tzinfo=UTC),
            observation_referenced_items=5_983,
            observation_referenced_headers=10,
            previous_observation_run_id="previous-run",
            previous_observed_at=datetime(2026, 8, 2, 0, 0, tzinfo=UTC),
            previous_referenced_items=4_983,
            previous_referenced_headers=9,
            growth_baseline_observation_run_id="previous-run",
            growth_baseline_observed_at=datetime(2026, 8, 2, 0, 0, tzinfo=UTC),
            growth_baseline_referenced_items=4_983,
            growth_baseline_referenced_headers=9,
            observation_growth_baseline_eligible=True,
            observation_growth_min_interval_seconds=300,
            snapshot_table_bytes=2_100_000_000,
            snapshot_index_bytes=1_100_000_000,
            snapshot_dead_tuples=100_001,
            snapshot_vacuum_lag_seconds=7_201,
        )

    async def purge_expired_notices(self, *, retention: str = "1 year") -> int:
        self.notice_purge_calls.append(retention)
        return 7

    async def purge_resolved_integrity_findings(
        self, *, retention: str = "90 days"
    ) -> int:
        self.finding_purge_calls.append(retention)
        return 11

    async def purge_ops_records(self, purge: Any) -> dict[str, object]:
        self.ops_purge_calls = getattr(self, "ops_purge_calls", 0) + 1
        return {"purged": {"ops.ops_log": 3}, "errors": {}}

    async def read_base_reprojection_backlog(self) -> BaseReprojectionBacklog:
        return BaseReprojectionBacklog(queued=0, held=0, oldest_age_seconds=0)

    async def list_admin_feature_code_checks(
        self, *, days: int, limit: int
    ) -> list[AdminFeatureCodeCheck]:
        return []

    async def refresh_search_prominence(self) -> SearchProminenceRefreshResult:
        self.prominence_calls = getattr(self, "prominence_calls", 0) + 1
        return SearchProminenceRefreshResult(computed=340_000, changed=12, deleted=3)

    async def current_database_time(self) -> datetime:
        """DB 시계 — 재채점 경계는 앱 시계가 아니라 이것이다(리뷰 D7)."""
        self.order.append("db_clock")
        return _DB_NOW

    async def rescore_stale_dedup_reviews(
        self, *, scored_before: datetime, batch_size: int = 500
    ) -> DedupRescoreResult:
        self.order.append("rescore")
        self.rescore_calls = [
            *getattr(self, "rescore_calls", []),
            {"scored_before": scored_before, "batch_size": batch_size},
        ]
        return DedupRescoreResult(
            scored_before=scored_before,
            examined=4,
            updated=3,
            batches=1,
            by_eligibility={"eligible": 2, "below_threshold": 1, "feature_ineligible": 1},
            dropped=2,
            regressions=(
                DedupScoreRegression(
                    review_id="rk-drop", score_before=99.96, score_after=79.96, path="rescore"
                ),
            ),
        )

    async def refresh_dedup_candidates_for_scope_pair(
        self,
        left_scope: DedupRefreshScope,
        right_scope: DedupRefreshScope,
        *,
        include_auto_merge: bool = True,
        **options: object,
    ) -> DedupRefreshResult:
        self.order.append("pair")
        self.pairs.append((left_scope, right_scope, include_auto_merge))
        self.pair_options.append(options)
        return _refresh_result("pair", left_scope, right_scope)

    async def refresh_route_overlap_dedup_candidates(
        self,
        left_scope: DedupRefreshScope,
        right_scope: DedupRefreshScope,
        *,
        buffer_m: float,
        min_overlap_ratio: float,
    ) -> DedupRefreshResult:
        self.route_overlaps.append((left_scope, right_scope, buffer_m, min_overlap_ratio))
        return _refresh_result("route_overlap", left_scope, right_scope)

    async def refresh_sibling_dedup_candidates(
        self,
        scope: DedupRefreshScope,
        *,
        include_auto_merge: bool = True,
        **options: object,
    ) -> DedupRefreshResult:
        self.siblings.append((scope, include_auto_merge))
        self.sibling_options.append(options)
        return _refresh_result("sibling", scope, None)

    async def run_consistency_report(
        self,
        *,
        batch_id: str | None = None,
        persist: bool = True,
        sample_limit: int = 20,
        dedup_pending_threshold: int = 1000,
    ) -> ConsistencyReport:
        self.order.append("consistency")
        self.consistency_calls.append(
            {
                "batch_id": batch_id,
                "persist": persist,
                "sample_limit": sample_limit,
                "dedup_pending_threshold": dedup_pending_threshold,
            }
        )
        return ConsistencyReport(
            batch_id="batch-unit",
            severity_max="WARN",
            cases=[
                CaseResult(
                    code="F4",
                    severity="WARN",
                    description="dedup backlog",
                    count=1,
                    sample_ids=["rk-1"],
                    metadata={
                        "pending_count": 3,
                        "threshold": dedup_pending_threshold,
                        "over_threshold": True,
                    },
                )
            ],
            summary={
                "total_violations": 1,
                "cases_evaluated": 4,
                "by_code": {"F1": 0, "F2": 0, "F3": 0, "F4": 1},
                "case_metadata": {
                    "F4": {
                        "pending_count": 3,
                        "threshold": dedup_pending_threshold,
                        "over_threshold": True,
                    }
                },
            },
        )

    async def record_address_validation_findings(
        self, findings: object, **kwargs: object
    ) -> IntegrityFindingSyncResult:
        """T-VN-H30A: durable finding 기록 (테스트 double은 보관만 한다)."""
        self.recorded_findings = list(findings)  # type: ignore[arg-type]
        count = len(self.recorded_findings)
        return IntegrityFindingSyncResult(count, count, count)


def test_consistency_dedup_refresh_job_executes_configured_scopes() -> None:
    client = _Client()

    result = consistency_dedup_refresh_job.execute_in_process(
        run_config={
            "ops": {
                "refresh_dedup_candidates": {
                    "config": {
                        "pairs": [
                            {
                                "left": {
                                    "provider": "knps",
                                    "dataset_key": "knps_cultural_resources",
                                    "categories": ["01070100"],
                                },
                                "right": {
                                    "provider": "krheritage",
                                    "dataset_key": "krheritage_heritage_features",
                                    "limit": 50,
                                    "cursor_updated_at": "2026-06-05T10:00:00+00:00",
                                    "cursor_feature_id": "feature:cursor",
                                },
                            }
                        ],
                        "sibling_scopes": [
                            {
                                "provider": "mois",
                                "dataset_key": "mois_license_features_bulk",
                            }
                        ],
                        "include_auto_merge": False,
                        "limit": 100,
                    }
                },
                "run_consistency_check": {
                    "config": {
                        "persist": True,
                        "sample_limit": 7,
                        "dedup_pending_threshold": 2,
                    }
                },
                "purge_resolved_integrity_findings": {
                    "config": {"retention": "120 days"}
                },
            }
        },
        resources={"kor_travel_map_client": client, "reverse_geocoder": None},
    )

    assert result.success
    assert client.pairs[0][0].provider == "knps"
    assert client.pairs[0][0].categories == ("01070100",)
    assert client.pairs[0][1].limit == 50
    assert client.pairs[0][1].cursor_updated_at is not None
    assert client.pairs[0][1].cursor_feature_id == "feature:cursor"
    assert client.pairs[0][2] is False
    assert client.siblings[0][0].provider == "mois"
    assert client.consistency_calls == [
        {
            "batch_id": None,
            "persist": True,
            "sample_limit": 7,
            "dedup_pending_threshold": 2,
        }
    ]

    dedup_output = result.output_for_node("refresh_dedup_candidates")
    assert dedup_output["pair_scope_count"] == 1
    assert dedup_output["sibling_scope_count"] == 1
    assert dedup_output["queue_inserted"] == 2

    # 다시 내보내지 않은 pending 행 재채점(2026-11-30) — refresh가 시작할 때 읽은 **DB 시각**이
    # 경계다(리뷰 D7 — scored_at이 DB now()라 앱 시계와 섞지 않는다). refresh가 끝난 뒤 한 번 돈다.
    assert dedup_output["refresh_started_at"] == _DB_NOW.isoformat()
    # 다시 내보낸 쌍의 점수 하락도 남는다(#1591 N1).
    assert dedup_output["regression_count"] == 1
    assert dedup_output["regressions"] == [
        {"review_id": "rk-up", "from": 95.0, "to": 70.0, "drop": 25.0, "path": "upsert"},
    ]
    assert client.order.index("db_clock") < client.order.index("pair")
    assert client.rescore_calls == [{"scored_before": _DB_NOW, "batch_size": 500}]
    assert client.order.index("rescore") > max(
        index for index, step in enumerate(client.order) if step == "pair"
    )
    assert result.output_for_node("rescore_stale_dedup_reviews") == {
        "scored_before": _DB_NOW.isoformat(),
        "examined": 4,
        "updated": 3,
        "skipped": 1,
        "batches": 1,
        "by_eligibility": {"eligible": 2, "below_threshold": 1, "feature_ineligible": 1},
        "dropped": 2,
        # 이 run의 10점 이상 하락 — refresh upsert와 재채점 두 경로를 하락 폭 순으로 모은다
        # (F7은 하루 차분이라 이것이 지속 흔적이다, 리뷰 D3·N1).
        "regression_count": 2,
        "regressions": [
            {"review_id": "rk-up", "from": 95.0, "to": 70.0, "drop": 25.0, "path": "upsert"},
            {"review_id": "rk-drop", "from": 99.96, "to": 79.96, "drop": 20.0, "path": "rescore"},
        ],
        "regression_count_by_path": {"upsert": 1, "rescore": 1},
    }

    consistency_output = result.output_for_node("run_consistency_check")
    assert consistency_output["severity_max"] == "WARN"
    assert "dedup_queue_inserted" not in consistency_output
    assert client.finding_purge_calls == ["120 days"]
    assert result.output_for_node("purge_resolved_integrity_findings") == {
        "purged": 11,
        "retention": "120 days",
    }
    # 검색 인지도(P6)는 dedup 갱신 뒤 한 번 다시 계산한다.
    assert client.prominence_calls == 1
    assert result.output_for_node("refresh_search_prominence") == {
        "computed": 340_000,
        "changed": 12,
        "deleted": 3,
    }


def test_refresh_dedup_uses_default_scopes_when_config_empty() -> None:
    # pairs/sibling_scopes op_config 미지정 → DEFAULT_DEDUP_SCOPE_PAIRS 적용.
    client = _Client()

    result = consistency_dedup_refresh_job.execute_in_process(
        resources={"kor_travel_map_client": client, "reverse_geocoder": None},
    )

    assert result.success
    # 선형 겹침 쌍(#1468)은 점 비교가 아니라 별도 client 메서드로 간다.
    assert len(client.pairs) + len(client.route_overlaps) == len(DEFAULT_DEDUP_SCOPE_PAIRS)
    # 기본 cross-provider pair: KNPS 문화시설/사찰 ↔ 국가유산(canonical provider name).
    assert client.pairs[0][0].provider == "python-knps-api"
    assert client.pairs[0][1].provider == "python-krheritage-api"
    # 박물관/미술관 ↔ MOIS museums_and_art_galleries(01040000).
    assert client.pairs[1][0].provider == "data.go.kr-standard"
    assert client.pairs[1][0].dataset_key == "datagokr_museums"
    assert client.pairs[1][1].provider == "python-mois-api"
    assert client.pairs[1][1].categories == ("01040000",)
    # 관광지 ↔ MOIS 관광사업체(01000000).
    assert client.pairs[2][0].dataset_key == "datagokr_tourist_attractions"
    assert client.pairs[2][1].categories == ("01000000",)
    # 전통시장 쌍은 위치가 아니라 내용으로 찾는다(다른 PR이 pair를 더해도 깨지지 않게, #1459).
    market_pairs = {
        (right.provider, right.dataset_key, right.categories)
        for left, right, _include_auto_merge in client.pairs
        if left.provider == "data.go.kr-standard"
        and left.dataset_key == "datagokr_traditional_markets"
    }
    assert market_pairs == {
        ("python-mois-api", None, ("05050000", "05030000")),
        ("data.go.kr-standard", "datagokr_tourist_attractions", ()),
    }
    # TourAPI 관광지·문화시설·레포츠(#1459) — 기존 원천과 11쌍으로 비교한다. 양쪽 상한 40,000은
    # 1만 9천 건 전체를 덮는다(기본 5,000이면 최근 갱신분만 비교된다).
    tourapi = [
        (left, right)
        for left, right, _include_auto_merge in client.pairs
        if left.provider == "python-visitkorea-api"
        and left.dataset_key == "visitkorea_tourist_attractions"
    ]
    assert tourapi
    assert {left.limit for left, _right in tourapi} == {40000}
    assert {right.limit for _left, right in tourapi} == {40000}
    # (오른쪽 provider, dataset, 왼쪽 범주 접두사 집합) — 쌍 하나하나를 고정한다(11쌍).

    def _prefixes(categories: tuple[str, ...]) -> frozenset[str]:
        return frozenset(code[:4] for code in categories)

    got = sorted(
        (right.provider, right.dataset_key or "", sorted(_prefixes(left.categories)))
        for left, right in tourapi
    )
    assert len(tourapi) == 11
    expected = [
        ("python-krheritage-api", "", ["0107"]),
        ("python-knps-api", "", ["0102"]),
        ("python-khoa-api", "", ["0105"]),
        ("python-mois-api", "", ["0108"]),  # 골프장
        ("python-mcst-api", "", ["0108"]),  # 골프장
        ("python-mois-api", "", ["0306"]),
        ("python-mcst-api", "", ["0306"]),
        ("data.go.kr-standard", "datagokr_museums", ["0100", "0101", "0104", "0105", "0107"]),
        ("python-mcst-api", "", ["0100", "0101", "0104", "0105", "0107"]),
        ("python-mois-api", "", ["0100", "0101", "0104", "0107", "0108"]),
    ]
    for provider, dataset, prefixes in expected:
        assert (provider, dataset, prefixes) in got, (provider, dataset, prefixes)
    standard = [
        left for left, right in tourapi if right.dataset_key == "datagokr_tourist_attractions"
    ]
    assert len(standard) == 1
    assert not any(code.startswith(("03", "0108")) for code in standard[0].categories)
    for left, right in tourapi:
        if right.provider in {"python-mois-api", "python-mcst-api"} and right.categories:
            assert left.categories == right.categories
    # 체육시설(01080400)은 MOIS 쪽 수가 너무 많아 비교하지 않는다.
    assert all(
        "01080400" not in right.categories
        for _left, right in tourapi
        if right.provider == "python-mois-api"
    )
    # MCST가 관광 일반으로 싣는 호텔 ↔ MOIS 숙박(2026-11-09 감사) — 위치가 아니라 내용으로 찾는다.
    lodging_pairs = {
        (right.provider, right.categories)
        for left, right, _include_auto_merge in client.pairs
        if left.provider == "python-mcst-api" and left.categories == ("01000000",)
    }
    assert lodging_pairs == {
        ("python-mois-api", ("03010000", "03010100", "03020100", "03020200")),
    }
    # 해수욕장 해양수산부 ↔ TourAPI(ADR-129 결정 4 후속, T-BEACH-MERGE-OWNERSHIP) — 점수는 전수
    # 비교(탐색 반경 없음)이고 근접 판정은 core 상수 반경(``score_or_proximity``). 내용으로 찾는다.
    beach_options = [
        options
        for (left, right, _include_auto_merge), options in zip(
            client.pairs, client.pair_options, strict=True
        )
        if right.provider == "python-khoa-api" and left.provider == "python-visitkorea-api"
    ]
    assert beach_options == [{"match": "score_or_proximity"}]
    # 같은 dataset 안 중복(ADR-132) — 도시공원·체험마을, 이름이 같고 50 m 안(격자 blocking).
    assert [(scope.provider, scope.dataset_key) for scope, _auto in client.siblings] == [
        ("data.go.kr-standard", "datagokr_city_parks"),
        ("data.go.kr-standard", "datagokr_rural_experience_villages"),
    ]
    assert client.sibling_options == [
        {"max_distance_m": 50.0, "match": "same_name"},
        {"max_distance_m": 50.0, "match": "same_name"},
    ]

    dedup_output = result.output_for_node("refresh_dedup_candidates")
    assert dedup_output["pair_scope_count"] == len(DEFAULT_DEDUP_SCOPE_PAIRS)
    assert dedup_output["sibling_scope_count"] == 2

    # notice purge op(#632)도 같은 job에서 기본 보존 기간으로 실행된다.
    assert client.notice_purge_calls == ["1 year"]
    purge_output = result.output_for_node("purge_expired_notices")
    assert purge_output == {"purged": 7, "retention": "1 year"}
    assert client.finding_purge_calls == ["90 days"]
    assert result.output_for_node("purge_resolved_integrity_findings") == {
        "purged": 11,
        "retention": "90 days",
    }
    # 운영 콘솔 브리지 산출 표 보존(476) — 표가 없는 DB는 건너뛴다.
    assert result.output_for_node("purge_ops_console_records") == {"purged": {}}
    assert client.engine.checked == [table for table, _column, _days in OPS_CONSOLE_RETENTION]


def test_consistency_dedup_refresh_ops_have_retry_policy() -> None:
    retry_by_name = {
        node_def.name: node_def.retry_policy
        for node_def in consistency_dedup_refresh_job.all_node_defs
    }

    assert retry_by_name["refresh_dedup_candidates"] == MAINTENANCE_RETRY_POLICY
    # 묶음마다 commit하고 다시 읽을 때 이미 쓴 행은 빠지므로 재시도는 남은 행부터 잇는다.
    assert retry_by_name["rescore_stale_dedup_reviews"] == MAINTENANCE_RETRY_POLICY
    assert retry_by_name["run_consistency_check"] == MAINTENANCE_RETRY_POLICY
    assert retry_by_name["refresh_search_prominence"] == MAINTENANCE_RETRY_POLICY
    assert retry_by_name["purge_expired_notices"] == MAINTENANCE_RETRY_POLICY
    assert (
        retry_by_name["purge_resolved_integrity_findings"]
        == MAINTENANCE_RETRY_POLICY
    )
    assert retry_by_name["purge_ops_records"] == MAINTENANCE_RETRY_POLICY
    assert retry_by_name["purge_ops_console_records"] == MAINTENANCE_RETRY_POLICY
    # 판정만 하는 op — 재시도해도 결과가 같다.
    assert retry_by_name["check_dedup_refresh_outcome"] is None


class _FailingPairClient(_Client):
    """``python-krheritage-api`` 쪽 쌍만 실패하는 client(연결 끊김 흉내)."""

    async def refresh_dedup_candidates_for_scope_pair(
        self,
        left_scope: DedupRefreshScope,
        right_scope: DedupRefreshScope,
        *,
        include_auto_merge: bool = True,
        **options: object,
    ) -> DedupRefreshResult:
        if right_scope.provider == "python-krheritage-api":
            self.pairs.append((left_scope, right_scope, include_auto_merge))
            raise ConnectionError("connection was closed in the middle of operation")
        return await super().refresh_dedup_candidates_for_scope_pair(
            left_scope, right_scope, include_auto_merge=include_auto_merge, **options
        )


def test_dedup_refresh_final_attempt_still_writes_consistency_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """마지막 시도의 scope 실패는 기록하고 계속 — 정합성 보고는 쓰이고 run은 실패한다.

    2026-11-24~28: ``refresh_dedup_candidates``가 재시도를 다 쓰고 실패하자 뒤의
    ``run_consistency_check``가 의존성 실패로 건너뛰어져 ``ops.feature_consistency_reports``가
    5일 동안 한 행도 쌓이지 않았다.
    """
    monkeypatch.setattr(maintenance_mod, "_is_final_attempt", lambda _context: True)
    client = _FailingPairClient()

    result = consistency_dedup_refresh_job.execute_in_process(
        resources={"kor_travel_map_client": client, "reverse_geocoder": None},
        raise_on_error=False,
    )

    assert not result.success
    # 실패한 쌍 뒤의 쌍도 모두 시도했다.
    assert len(client.pairs) + len(client.route_overlaps) == len(DEFAULT_DEDUP_SCOPE_PAIRS)
    dedup_output = result.output_for_node("refresh_dedup_candidates")
    failures = cast(list[dict[str, Any]], dedup_output["failures"])
    failed_rights = {failure["right_scope"]["provider"] for failure in failures}
    assert failed_rights == {"python-krheritage-api"}
    assert dedup_output["failed_scope_count"] == len(failures) > 0
    assert {failure["error_type"] for failure in failures} == {"ConnectionError"}
    # 정합성 보고·검색 인지도는 돌았다.
    assert len(client.consistency_calls) == 1
    assert client.prominence_calls == 1
    # 실패한 쌍의 pending 행도 다시 내보내지 않은 행이다 — 재채점은 돈다.
    assert len(client.rescore_calls) == 1
    # run 실패 신호는 판정 op가 낸다.
    failed_steps = {
        event.step_key for event in result.all_events if event.event_type_value == "STEP_FAILURE"
    }
    assert failed_steps == {"check_dedup_refresh_outcome"}


def test_dedup_refresh_non_final_attempt_reraises_for_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """마지막 시도가 아니면 첫 오류를 그대로 올린다 — retry policy가 다시 돌린다."""
    monkeypatch.setattr(maintenance_mod, "_is_final_attempt", lambda _context: False)
    client = _FailingPairClient()
    context = build_op_context(resources={"kor_travel_map_client": client}, op_config={})

    with pytest.raises(ConnectionError):
        asyncio.run(_invoke_refresh(context))
    # 첫 쌍(KNPS ↔ 국가유산)에서 멈췄다.
    assert len(client.pairs) == 1
    assert client.consistency_calls == []


def test_final_attempt_follows_retry_policy() -> None:
    budget = MAINTENANCE_RETRY_POLICY.max_retries
    final = cast(Any, maintenance_mod)._is_final_attempt  # noqa: SLF001
    assert not final(SimpleNamespace(retry_number=budget - 1))
    assert final(SimpleNamespace(retry_number=budget))


def test_consistency_check_is_an_independent_first_branch() -> None:
    """정합성 보고는 dedup refresh에 의존하지 않고 같은 run에서 맨 먼저 돈다(2026-11-29).

    refresh가 결정적으로 실패하면 4시도·재시도 지연으로 2시간 반 가까이 걸린다. 보고가 그 뒤에
    있으면 run 시간 상한(3시간)에 잘릴 수 있다.
    """
    job_def = consistency_dedup_refresh_job
    deps = job_def.graph.dependencies
    by_node = {invocation.name: inputs for invocation, inputs in deps.items()}
    assert by_node.get("run_consistency_check", {}) == {}
    assert not job_def.graph.node_named("run_consistency_check").definition.input_defs
    # dedup 출력에 기대는 것은 재채점·검색 인지도·판정 op뿐이다.
    dependents = {
        node
        for node, inputs in by_node.items()
        for dep in inputs.values()
        if getattr(dep, "node", None) == "refresh_dedup_candidates"
    }
    assert dependents == {
        "rescore_stale_dedup_reviews",
        "refresh_search_prominence",
        "check_dedup_refresh_outcome",
    }
    report_def = job_def.graph.node_named("run_consistency_check").definition
    assert report_def.tags["dagster/priority"] == str(
        maintenance_mod.CONSISTENCY_CHECK_STEP_PRIORITY
    )
    assert int(maintenance_mod.CONSISTENCY_CHECK_STEP_PRIORITY) > 0

    client = _Client()
    result = job_def.execute_in_process(
        resources={"kor_travel_map_client": client, "reverse_geocoder": None}
    )
    assert result.success
    assert client.order[0] == "consistency"
    assert client.order.count("consistency") == 1


async def _invoke_refresh(context: Any) -> object:
    return await maintenance_mod.refresh_dedup_candidates_op(context)  # type: ignore[misc]


async def _invoke_rescore(context: Any, dedup_refresh: dict[str, object]) -> object:
    return await maintenance_mod.rescore_stale_dedup_reviews_op(  # type: ignore[misc]
        context, dedup_refresh
    )


def test_rescore_uses_configured_batch_size_and_refresh_start() -> None:
    client = _Client()
    context = build_op_context(
        resources={"kor_travel_map_client": client}, op_config={"batch_size": 200}
    )
    started = datetime(2026, 11, 30, 18, 0, tzinfo=UTC)

    output = asyncio.run(_invoke_rescore(context, {"refresh_started_at": started.isoformat()}))

    assert client.rescore_calls == [{"scored_before": started, "batch_size": 200}]
    assert cast(dict[str, object], output)["updated"] == 3


def test_rescore_caps_regressions_to_the_largest_drops_and_counts_all() -> None:
    """op metadata는 하락 폭 상위 100건만, ``regression_count``는 전체를 센다(#1591 리뷰)."""
    client = _Client()
    context = build_op_context(resources={"kor_travel_map_client": client})
    upsert = [
        DedupScoreRegression(f"rk-up-{index:03d}", 100.0, round(90.0 - index * 0.1, 2), "upsert")
        for index in range(150)
    ]
    refresh_output: dict[str, object] = {
        "refresh_started_at": "2026-11-30T18:00:00+00:00",
        **dedup_regression_metadata(upsert),
    }
    assert refresh_output["regression_count"] == 150
    assert len(cast(list[object], refresh_output["regressions"])) == DEDUP_REGRESSION_METADATA_LIMIT

    output = cast(dict[str, object], asyncio.run(_invoke_rescore(context, refresh_output)))

    assert output["regression_count"] == 151
    assert output["regression_count_by_path"] == {"upsert": 150, "rescore": 1}
    kept = cast(list[dict[str, object]], output["regressions"])
    assert len(kept) == DEDUP_REGRESSION_METADATA_LIMIT
    # 합친 상위 100건 — 가장 큰 하락(upsert 24.9점)부터, 재채점 20점은 그 사이에 든다.
    assert kept[0] == {
        "review_id": "rk-up-149", "from": 100.0, "to": 75.1, "drop": 24.9, "path": "upsert",
    }
    drops = [cast(float, item["drop"]) for item in kept]
    assert drops == sorted(drops, reverse=True)
    rescored = {"review_id": "rk-drop", "from": 99.96, "to": 79.96, "drop": 20.0, "path": "rescore"}
    assert rescored in kept


def test_rescore_refuses_refresh_output_without_start_time() -> None:
    """경계 시각 없이 돌면 무엇이 "다시 내보내지 않은 행"인지 정할 수 없다 — 재시도 없이 멈춘다."""
    client = _Client()
    context = build_op_context(resources={"kor_travel_map_client": client}, op_config={})

    with pytest.raises(Failure, match="refresh_started_at"):
        asyncio.run(_invoke_rescore(context, {"pair_scope_count": 1}))
    assert getattr(client, "rescore_calls", []) == []


def test_rescore_rejects_non_positive_batch_size_without_retry() -> None:
    client = _Client()
    context = build_op_context(
        resources={"kor_travel_map_client": client}, op_config={"batch_size": 0}
    )

    with pytest.raises(Failure, match="batch_size") as raised:
        asyncio.run(
            _invoke_rescore(context, {"refresh_started_at": "2026-11-30T18:00:00+00:00"})
        )
    assert raised.value.allow_retries is False
    assert getattr(client, "rescore_calls", []) == []


def test_cache_target_snapshot_gc_job_reports_metadata_and_has_retry_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _Client()
    clock = iter([100.0, 110.0])
    monkeypatch.setattr(maintenance_mod, "monotonic", lambda: next(clock))

    result = cache_target_snapshot_gc_job.execute_in_process(
        run_config={
            "ops": {
                "drain_expired_cache_target_snapshots": {
                    "config": {
                        "max_batches": 25,
                        "max_seconds": 45,
                        "item_limit": 800,
                        "header_limit": 40,
                        "batch_statement_timeout_ms": 5_000,
                        "referenced_item_ceiling": 5_000,
                        "referenced_header_ceiling": 9,
                        "referenced_item_growth_ceiling_per_hour": 900,
                        "referenced_header_growth_ceiling_per_hour": 0,
                        "referenced_growth_min_interval_seconds": 300,
                        "observation_retention_days": 30,
                        "snapshot_table_byte_ceiling": 2_000_000_000,
                        "snapshot_index_byte_ceiling": 1_000_000_000,
                        "snapshot_dead_tuple_ceiling": 100_000,
                        "snapshot_vacuum_lag_ceiling_seconds": 7_200,
                    }
                }
            }
        },
        resources={"kor_travel_map_client": client},
    )

    assert result.success
    assert len(client.snapshot_gc_calls) == 1
    assert client.snapshot_gc_calls[0] == {
        "max_batches": 25,
        "max_seconds": 45,
        "item_limit": 800,
        "header_limit": 40,
        "batch_statement_timeout_ms": 5_000,
        "observation_run_id": result.run_id,
        "observation_retention_days": 30,
        "observation_growth_min_interval_seconds": 300,
    }
    assert result.output_for_node("drain_expired_cache_target_snapshots") == {
        "acquired": True,
        "skipped": False,
        "batches": 3,
        "deleted_items": 2_500,
        "deleted_headers": 4,
        "compacted_materials": 6,
        "remaining_items": 17,
        "remaining_headers": 2,
        "total_items": 10_000,
        "total_headers": 20,
        "unexpired_unreferenced_items": 4_000,
        "unexpired_unreferenced_headers": 8,
        "referenced_items": 5_983,
        "referenced_headers": 10,
        "backlog_observed": True,
        "backlog_alert": True,
        "capacity_item_ceiling": 20_000,
        "elapsed_seconds": 10.0,
        "deleted_items_per_hour": 900_000.0,
        "referenced_observation_available": True,
        "referenced_observation_status": "observed",
        "referenced_observation_issue": False,
        "referenced_observation_issue_reasons": [],
        "referenced_observation_run_id": result.run_id,
        "referenced_observed_at": "2026-08-02T01:00:00+00:00",
        "referenced_observation_items": 5_983,
        "referenced_observation_headers": 10,
        "previous_referenced_observation_run_id": "previous-run",
        "previous_referenced_observed_at": "2026-08-02T00:00:00+00:00",
        "previous_referenced_items": 4_983,
        "previous_referenced_headers": 9,
        "growth_baseline_observation_run_id": "previous-run",
        "growth_baseline_observed_at": "2026-08-02T00:00:00+00:00",
        "growth_baseline_referenced_items": 4_983,
        "growth_baseline_referenced_headers": 9,
        "referenced_observation_growth_baseline_eligible": True,
        "referenced_observation_elapsed_seconds": 3_600.0,
        "referenced_items_delta": 1_000,
        "referenced_headers_delta": 1,
        "referenced_growth_baseline_elapsed_seconds": 3_600.0,
        "referenced_items_growth_baseline_delta": 1_000,
        "referenced_headers_growth_baseline_delta": 1,
        "referenced_growth_rate_observed": True,
        "referenced_growth_unobserved_reason": "observed",
        "referenced_items_growth_per_hour": 1_000.0,
        "referenced_headers_growth_per_hour": 1.0,
        "referenced_item_ceiling": 5_000,
        "referenced_header_ceiling": 9,
        "referenced_item_growth_ceiling_per_hour": 900,
        "referenced_header_growth_ceiling_per_hour": 0,
        "referenced_growth_min_interval_seconds": 300,
        "referenced_observation_retention_days": 30,
        "referenced_item_ceiling_alert": True,
        "referenced_header_ceiling_alert": True,
        "referenced_retention_ceiling_alert": True,
        "referenced_item_growth_alert": True,
        "referenced_header_growth_alert": True,
        "referenced_growth_alert": True,
        "referenced_item_inventory_loss_alert": False,
        "referenced_header_inventory_loss_alert": False,
        "referenced_inventory_loss_alert": False,
        "referenced_alert": True,
        "referenced_alert_reasons": [
            "referenced_item_ceiling",
            "referenced_header_ceiling",
            "referenced_item_growth",
            "referenced_header_growth",
        ],
        "referenced_requires_attention": True,
        "snapshot_storage_observed": True,
        "snapshot_table_bytes": 2_100_000_000,
        "snapshot_index_bytes": 1_100_000_000,
        "snapshot_total_relation_bytes": 3_200_000_000,
        "snapshot_dead_tuples": 100_001,
        "snapshot_vacuum_lag_seconds": 7_201,
        "snapshot_table_byte_ceiling": 2_000_000_000,
        "snapshot_index_byte_ceiling": 1_000_000_000,
        "snapshot_dead_tuple_ceiling": 100_000,
        "snapshot_vacuum_lag_ceiling_seconds": 7_200,
        "snapshot_table_byte_alert": True,
        "snapshot_index_byte_alert": True,
        "snapshot_dead_tuple_alert": True,
        "snapshot_vacuum_lag_alert": True,
        "snapshot_storage_alert": True,
        "snapshot_storage_alert_reasons": [
            "snapshot_table_bytes",
            "snapshot_index_bytes",
            "snapshot_dead_tuples",
            "snapshot_vacuum_lag",
        ],
        "snapshot_storage_observation_issue": False,
        "snapshot_storage_observation_issue_reasons": [],
        "snapshot_storage_requires_attention": True,
    }
    retry_by_name = {
        node_def.name: node_def.retry_policy
        for node_def in cache_target_snapshot_gc_job.all_node_defs
    }
    assert (
        retry_by_name["drain_expired_cache_target_snapshots"]
        == MAINTENANCE_RETRY_POLICY
    )


def test_cache_target_snapshot_gc_job_marks_skipped_backlog_unobserved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _SkippedClient:
        async def drain_expired_cache_target_snapshots(
            self, **_kwargs: object
        ) -> CacheTargetSnapshotGcDrainResult:
            return CacheTargetSnapshotGcDrainResult(
                acquired=False,
                skipped=True,
                batches=0,
                deleted_items=0,
                deleted_headers=0,
                remaining_items=None,
                remaining_headers=None,
            )

    clock = iter([200.0, 201.0])
    monkeypatch.setattr(maintenance_mod, "monotonic", lambda: next(clock))
    result = cache_target_snapshot_gc_job.execute_in_process(
        resources={"kor_travel_map_client": _SkippedClient()},
    )

    assert result.success
    output = result.output_for_node("drain_expired_cache_target_snapshots")
    assert output["acquired"] is False
    assert output["skipped"] is True
    assert output["remaining_items"] == "not_observed"
    assert output["remaining_headers"] == "not_observed"
    assert output["total_items"] == "not_observed"
    assert output["total_headers"] == "not_observed"
    assert output["unexpired_unreferenced_items"] == "not_observed"
    assert output["unexpired_unreferenced_headers"] == "not_observed"
    assert output["referenced_items"] == "not_observed"
    assert output["referenced_headers"] == "not_observed"
    assert output["backlog_observed"] is False
    assert output["backlog_alert"] is False
    assert output["referenced_observation_available"] is False
    assert output["referenced_observation_status"] == "overlap_skipped"
    assert output["referenced_observation_issue"] is True
    assert output["referenced_observation_issue_reasons"] == [
        "gc_overlap_skipped"
    ]
    assert output["referenced_growth_rate_observed"] is False
    assert output["referenced_observation_run_id"] == "not_observed"
    assert output["referenced_items_growth_per_hour"] == "not_observed"
    assert output["referenced_retention_ceiling_alert"] is False
    assert output["referenced_growth_alert"] is False
    assert output["referenced_alert"] is False
    assert output["referenced_alert_reasons"] == []
    assert output["referenced_requires_attention"] is True
    assert output["snapshot_storage_observed"] is False
    assert output["snapshot_table_bytes"] == "not_observed"
    assert output["snapshot_storage_alert"] is False
    assert output["snapshot_storage_observation_issue_reasons"] == [
        "gc_overlap_skipped"
    ]
    assert output["snapshot_storage_requires_attention"] is True


@pytest.mark.asyncio
async def test_cache_target_snapshot_gc_warns_when_vacuum_is_not_observed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _NoVacuumClient(_Client):
        async def drain_expired_cache_target_snapshots(
            self, **kwargs: object
        ) -> CacheTargetSnapshotGcDrainResult:
            result = await super().drain_expired_cache_target_snapshots(**kwargs)
            return replace(
                result,
                snapshot_table_bytes=100,
                snapshot_index_bytes=100,
                snapshot_dead_tuples=0,
                snapshot_vacuum_lag_seconds=None,
            )

    clock = iter([300.0, 301.0])
    monkeypatch.setattr(maintenance_mod, "monotonic", lambda: next(clock))
    log = Mock()
    metadata: list[dict[str, object]] = []
    context = SimpleNamespace(
        resources=SimpleNamespace(kor_travel_map_client=_NoVacuumClient()),
        op_config={},
        run_id="vacuum-not-observed-run",
        log=log,
        add_output_metadata=metadata.append,
    )

    output = await drain_expired_cache_target_snapshots_op.compute_fn.decorated_fn(
        cast(Any, context)
    )

    assert output["snapshot_storage_alert"] is False
    assert output["snapshot_storage_observation_issue_reasons"] == [
        "snapshot_vacuum_not_observed"
    ]
    assert output["snapshot_storage_requires_attention"] is True
    log.warning.assert_any_call(
        "cache-target snapshot storage 관측 품질 경고: %s",
        ["snapshot_vacuum_not_observed"],
    )
    assert metadata == [output]


def test_cache_target_snapshot_gc_first_observation_checks_only_ceiling() -> None:
    sample = CacheTargetSnapshotGcDrainResult(
        acquired=True,
        skipped=False,
        batches=1,
        deleted_items=0,
        deleted_headers=0,
        remaining_items=0,
        remaining_headers=0,
        referenced_items=101,
        referenced_headers=2,
        observation_run_id="first-run",
        observed_at=datetime(2026, 8, 2, 0, 0, tzinfo=UTC),
        observation_referenced_items=101,
        observation_referenced_headers=2,
        observation_growth_baseline_eligible=True,
        observation_growth_min_interval_seconds=300,
    )

    metadata = maintenance_mod._cache_target_referenced_alert_metadata(
        sample,
        item_ceiling=100,
        header_ceiling=2,
        item_growth_ceiling_per_hour=1,
        header_growth_ceiling_per_hour=1,
        growth_min_interval_seconds=300,
        observation_retention_days=90,
    )

    assert metadata["referenced_item_ceiling_alert"] is True
    assert metadata["referenced_header_ceiling_alert"] is False
    assert metadata["referenced_growth_rate_observed"] is False
    assert metadata["referenced_growth_alert"] is False
    assert metadata["referenced_alert_reasons"] == ["referenced_item_ceiling"]


def test_cache_target_snapshot_gc_does_not_extrapolate_short_interval() -> None:
    sample = CacheTargetSnapshotGcDrainResult(
        acquired=True,
        skipped=False,
        batches=1,
        deleted_items=0,
        deleted_headers=0,
        remaining_items=0,
        remaining_headers=0,
        referenced_items=200,
        referenced_headers=3,
        observation_run_id="second-run",
        observed_at=datetime(2026, 8, 2, 0, 1, tzinfo=UTC),
        observation_referenced_items=200,
        observation_referenced_headers=3,
        growth_baseline_observation_run_id="first-run",
        growth_baseline_observed_at=datetime(2026, 8, 2, 0, 0, tzinfo=UTC),
        growth_baseline_referenced_items=100,
        growth_baseline_referenced_headers=2,
        previous_observation_run_id="first-run",
        previous_observed_at=datetime(2026, 8, 2, 0, 0, tzinfo=UTC),
        previous_referenced_items=100,
        previous_referenced_headers=2,
        observation_growth_baseline_eligible=False,
        observation_growth_min_interval_seconds=300,
    )

    metadata = maintenance_mod._cache_target_referenced_alert_metadata(
        sample,
        item_ceiling=1_000,
        header_ceiling=10,
        item_growth_ceiling_per_hour=1,
        header_growth_ceiling_per_hour=1,
        growth_min_interval_seconds=300,
        observation_retention_days=90,
    )

    assert metadata["referenced_items_delta"] == 100
    assert metadata["referenced_observation_elapsed_seconds"] == 60.0
    assert metadata["referenced_growth_rate_observed"] is False
    assert metadata["referenced_items_growth_per_hour"] == "not_observed"
    assert metadata["referenced_growth_alert"] is False
    assert metadata["referenced_growth_unobserved_reason"] == (
        "minimum_interval_not_reached"
    )


def test_cache_target_snapshot_gc_alerts_inventory_loss_without_min_interval() -> None:
    sample = CacheTargetSnapshotGcDrainResult(
        acquired=True,
        skipped=False,
        batches=1,
        deleted_items=0,
        deleted_headers=0,
        remaining_items=0,
        remaining_headers=0,
        observation_run_id="loss-run",
        observed_at=datetime(2026, 8, 2, 0, 1, tzinfo=UTC),
        observation_referenced_items=90,
        observation_referenced_headers=1,
        growth_baseline_observation_run_id="baseline-run",
        growth_baseline_observed_at=datetime(2026, 8, 2, 0, 0, tzinfo=UTC),
        growth_baseline_referenced_items=100,
        growth_baseline_referenced_headers=2,
        previous_observation_run_id="baseline-run",
        previous_observed_at=datetime(2026, 8, 2, 0, 0, tzinfo=UTC),
        previous_referenced_items=100,
        previous_referenced_headers=2,
        observation_growth_baseline_eligible=False,
        observation_growth_min_interval_seconds=300,
    )

    metadata = maintenance_mod._cache_target_referenced_alert_metadata(
        sample,
        item_ceiling=1_000,
        header_ceiling=10,
        item_growth_ceiling_per_hour=1_000,
        header_growth_ceiling_per_hour=10,
        growth_min_interval_seconds=300,
        observation_retention_days=90,
    )

    assert metadata["referenced_growth_rate_observed"] is False
    assert metadata["referenced_item_inventory_loss_alert"] is True
    assert metadata["referenced_header_inventory_loss_alert"] is True
    assert metadata["referenced_inventory_loss_alert"] is True
    assert metadata["referenced_alert_reasons"] == [
        "referenced_item_inventory_loss",
        "referenced_header_inventory_loss",
    ]


def test_cache_target_snapshot_gc_marks_unavailable_and_nonforward_separately() -> None:
    unavailable = CacheTargetSnapshotGcDrainResult(
        acquired=True,
        skipped=False,
        batches=1,
        deleted_items=0,
        deleted_headers=0,
        remaining_items=0,
        remaining_headers=0,
    )
    unavailable_metadata = maintenance_mod._cache_target_referenced_alert_metadata(
        unavailable,
        item_ceiling=1_000,
        header_ceiling=10,
        item_growth_ceiling_per_hour=1_000,
        header_growth_ceiling_per_hour=10,
        growth_min_interval_seconds=300,
        observation_retention_days=90,
    )
    assert unavailable_metadata["referenced_observation_status"] == "unavailable"
    assert unavailable_metadata["referenced_observation_issue_reasons"] == [
        "referenced_observation_unavailable"
    ]
    assert unavailable_metadata["referenced_alert"] is False
    assert unavailable_metadata["referenced_requires_attention"] is True

    nonforward = CacheTargetSnapshotGcDrainResult(
        acquired=True,
        skipped=False,
        batches=1,
        deleted_items=0,
        deleted_headers=0,
        remaining_items=0,
        remaining_headers=0,
        observation_run_id="clock-run",
        observed_at=datetime(2026, 8, 2, 0, 0, tzinfo=UTC),
        observation_referenced_items=10,
        observation_referenced_headers=1,
        growth_baseline_observation_run_id="baseline-run",
        growth_baseline_observed_at=datetime(2026, 8, 2, 0, 0, tzinfo=UTC),
        growth_baseline_referenced_items=10,
        growth_baseline_referenced_headers=1,
        previous_observation_run_id="baseline-run",
        previous_observed_at=datetime(2026, 8, 2, 0, 0, tzinfo=UTC),
        previous_referenced_items=10,
        previous_referenced_headers=1,
        observation_growth_baseline_eligible=False,
        observation_growth_min_interval_seconds=300,
    )
    nonforward_metadata = maintenance_mod._cache_target_referenced_alert_metadata(
        nonforward,
        item_ceiling=1_000,
        header_ceiling=10,
        item_growth_ceiling_per_hour=1_000,
        header_growth_ceiling_per_hour=10,
        growth_min_interval_seconds=300,
        observation_retention_days=90,
    )
    assert nonforward_metadata["referenced_observation_status"] == (
        "non_forward_database_clock"
    )
    assert nonforward_metadata["referenced_observation_issue_reasons"] == [
        "non_forward_database_clock"
    ]
    assert nonforward_metadata["referenced_growth_unobserved_reason"] == (
        "non_forward_database_clock"
    )


@pytest.mark.parametrize(
    ("value", "minimum", "maximum"),
    [
        (0, 1, None),
        (10_001, 1, 10_000),
        (-1, 0, None),
        (3_651, 1, 3_650),
    ],
)
def test_cache_target_snapshot_gc_rejects_invalid_config(
    value: int,
    minimum: int,
    maximum: int | None,
) -> None:
    with pytest.raises(Failure, match="test_value config") as exc_info:
        maintenance_mod._bounded_int_config(
            value,
            name="test_value",
            default=1,
            minimum=minimum,
            maximum=maximum,
        )
    assert exc_info.value.allow_retries is False


def _refresh_result(
    mode: str,
    left_scope: DedupRefreshScope,
    right_scope: DedupRefreshScope | None,
) -> DedupRefreshResult:
    return DedupRefreshResult(
        mode=mode,
        left_scope=left_scope,
        right_scope=right_scope,
        left_count=1,
        right_count=1 if right_scope is not None else 0,
        candidates=[
            DedupCandidate(
                feature_id_a=f"{mode}-a",
                feature_id_b=f"{mode}-b",
                name_a="불국사",
                name_b="불국사",
                score=0.9,
                decision="auto_merge",
                name_score=1.0,
                spatial_score=1.0,
                category_score=1.0,
            )
        ],
        queue=DedupQueueResult(
            candidates_total=1,
            inserted=1,
            # sibling refresh가 다시 내보낸 쌍 하나의 점수가 떨어졌다(#1591 N1 — upsert 경로 하락).
            regressions=(
                (DedupScoreRegression("rk-up", 95.0, 70.0, "upsert"),) if mode == "sibling" else ()
            ),
        ),
    )


# ── #1468 원천 겹침 쌍 ────────────────────────────────────────────────────────


_PairKey = tuple[str, str | None, str, str | None]


def _default_pair_calls() -> tuple[_Client, dict[_PairKey, dict[str, object]]]:
    client = _Client()
    result = consistency_dedup_refresh_job.execute_in_process(
        resources={"kor_travel_map_client": client, "reverse_geocoder": None},
    )
    assert result.success
    by_key = {
        (left.provider, left.dataset_key, right.provider, right.dataset_key): {
            "left": left,
            "right": right,
            **options,
        }
        for (left, right, _auto), options in zip(client.pairs, client.pair_options, strict=True)
    }
    return client, by_key


@pytest.mark.parametrize(
    ("key", "radius", "match"),
    [
        # MCST 촬영지 ↔ 국가유산(T-DEDUP-MEDIA-HERITAGE: 도산서원 316 m·소수서원 32 m).
        (
            (
                "python-mcst-api",
                "mcst_media_famous_places_csv",
                "python-krheritage-api",
                "krheritage_heritage_features",
            ),
            1000.0,
            "same_name",
        ),
        # 도시공원·체험마을 표준데이터(ADR-132) ↔ TourAPI·관광지 표준데이터 — 300 m 반경.
        (
            (
                "data.go.kr-standard",
                "datagokr_city_parks",
                "python-visitkorea-api",
                "visitkorea_tourist_attractions",
            ),
            300.0,
            "score_or_same_name",
        ),
        (
            (
                "data.go.kr-standard",
                "datagokr_tourist_attractions",
                "data.go.kr-standard",
                "datagokr_city_parks",
            ),
            300.0,
            "score_or_same_name",
        ),
        (
            (
                "data.go.kr-standard",
                "datagokr_rural_experience_villages",
                "python-visitkorea-api",
                "visitkorea_tourist_attractions",
            ),
            300.0,
            "score_or_same_name",
        ),
        (
            (
                "data.go.kr-standard",
                "datagokr_rural_experience_villages",
                "data.go.kr-standard",
                "datagokr_tourist_attractions",
            ),
            300.0,
            "score_or_same_name",
        ),
        # 찾아가는 양조장 ↔ TourAPI 관광지·체험마을.
        (
            (
                "python-datagokr-api",
                "datagokr_visiting_breweries",
                "python-visitkorea-api",
                "visitkorea_tourist_attractions",
            ),
            300.0,
            "score_or_proximity",
        ),
        (
            (
                "python-datagokr-api",
                "datagokr_visiting_breweries",
                "data.go.kr-standard",
                "datagokr_rural_experience_villages",
            ),
            300.0,
            "score_or_same_name",
        ),
        # 향토문화유산·온천·관광안내소·공연전시 일정.
        (
            (
                "data.go.kr-standard",
                "datagokr_local_heritages",
                "python-krheritage-api",
                "krheritage_heritage_features",
            ),
            300.0,
            "score_or_same_name",
        ),
        (
            (
                "data.go.kr-standard",
                "datagokr_local_heritages",
                "python-visitkorea-api",
                "visitkorea_tourist_attractions",
            ),
            300.0,
            "score_or_same_name",
        ),
        (
            (
                "data.go.kr-standard",
                "datagokr_local_heritages",
                "data.go.kr-standard",
                "datagokr_tourist_attractions",
            ),
            300.0,
            "score_or_same_name",
        ),
        (
            (
                "data.go.kr-standard",
                "datagokr_hot_springs",
                "python-visitkorea-api",
                "visitkorea_tourist_attractions",
            ),
            300.0,
            "same_name",
        ),
        (
            (
                "data.go.kr-standard",
                "datagokr_hot_springs",
                "data.go.kr-standard",
                "datagokr_tourist_attractions",
            ),
            300.0,
            "same_name",
        ),
        (
            (
                "data.go.kr-standard",
                "datagokr_tourist_information_centers",
                "python-visitkorea-api",
                "visitkorea_tourist_attractions",
            ),
            300.0,
            "same_name",
        ),
        (
            (
                "python-mcst-api",
                "mcst_culture_events",
                "python-visitkorea-api",
                "visitkorea_festivals",
            ),
            1000.0,
            "score_or_same_name",
        ),
    ],
)
def test_default_pairs_include_1468_source_overlap_rules(
    key: _PairKey, radius: float, match: str
) -> None:
    _client, by_key = _default_pair_calls()
    assert key in by_key, key
    call = by_key[key]
    assert call["max_distance_m"] == radius
    assert call["match"] == match




def test_default_pairs_compare_tourapi_festivals_with_heritage_events() -> None:
    # 2026-11-10 실측: TourAPI "담양 국가유산야행" ↔ 국가유산 행사 "담양 국가유산 야행" 같은 기간·
    # 325 m(정선·함안도 같다). 축제가 TourAPI 단독 원천이 되면서 두 event 원천이 겹친다.
    _client, by_key = _default_pair_calls()
    call = by_key[
        (
            "python-visitkorea-api",
            "visitkorea_festivals",
            "python-krheritage-api",
            "krheritage_event_list",
        )
    ]
    left = cast(DedupRefreshScope, call["left"])
    right = cast(DedupRefreshScope, call["right"])
    assert left.kinds == ("event",)
    assert right.kinds == ("event",)
    assert call["max_distance_m"] == 1000.0
    assert call["match"] == "score_or_same_name"


def _campground_family_pair(call: dict[str, object]) -> bool:
    """양쪽 scope가 캠핑장(0306) 범주로만 좁혀진(또는 고캠핑 dataset인) 쌍."""
    sides = [cast(DedupRefreshScope, call["left"]), cast(DedupRefreshScope, call["right"])]
    return all(
        side.dataset_key == "tourapi_gocamping"
        or (
            bool(side.categories)
            and all(code.startswith("0306") for code in side.categories)
        )
        for side in sides
    )


def test_default_pairs_leave_mcst_to_adr121_attach() -> None:
    # MCST 테마 목록은 ADR-121 attach 엔진이 기존 Feature에 붙인다 — #1468 C의 MCST 쌍은 없다.
    # 예외는 둘이다. 캠핑장(0306) 쌍의 반경 — 0306 단위 범주 비교
    # (core.scoring.DEDUP_CATEGORY_FAMILIES)로 같은 범주가 된 캠핑장 쌍은 전국 동명을 끊으려고
    # 반경을 단다(ADR-130 결정 12, 2026-11-30 리뷰). 그리고 촬영지 ↔ 국가유산 — 촬영지는 속성이
    # 아니라 장소라(ADR-121 D3) 붙지 못한 행이 MCST 장소로 남는다(T-DEDUP-MEDIA-HERITAGE).
    # 공연·전시 일정은 테마 목록이 아니라 행사라 TourAPI 행사와 비교한다.
    _client, by_key = _default_pair_calls()
    radius_pairs = {
        key
        for key, call in by_key.items()
        if "max_distance_m" in call and not _campground_family_pair(call)
    }
    mcst = {key for key in radius_pairs if "python-mcst-api" in (key[0], key[2])}
    assert mcst == {
        (
            "python-mcst-api",
            "mcst_media_famous_places_csv",
            "python-krheritage-api",
            "krheritage_heritage_features",
        ),
        (
            "python-mcst-api",
            "mcst_media_famous_places_csv",
            "python-krheritage-api",
            "krheritage_extended_heritages",
        ),
        (
            "python-mcst-api",
            "mcst_culture_events",
            "python-visitkorea-api",
            "visitkorea_festivals",
        ),
    }


def test_every_campground_pair_is_radius_blocked() -> None:
    # 캠핑장 하위 코드는 같은 범주로 비교되므로 이름만 같으면 0.65 — 반경 없이 두면 전국 동명이
    # 쌍이 된다.
    _client, by_key = _default_pair_calls()
    campground = {key: call for key, call in by_key.items() if _campground_family_pair(call)}
    # TourAPI 레포츠 캠핑장 2 + 고캠핑 3.
    assert len(campground) == 5
    assert all(call.get("max_distance_m") == 300.0 for call in campground.values()), campground


def test_existing_pairs_keep_their_call_shape() -> None:
    # 반경·판정 방식은 그것을 적은 쌍에만 간다 — 기존 쌍은 예전과 같은 호출이다.
    client, by_key = _default_pair_calls()
    knps_heritage = by_key[("python-knps-api", None, "python-krheritage-api", None)]
    assert "max_distance_m" not in knps_heritage
    assert "match" not in knps_heritage
    # 2026-11-10 3 → 4: TourAPI 축제 ↔ 국가유산 행사(1 km, score_or_same_name).
    # 2026-11-29 4 → 8: 도시공원·체험마을 표준데이터 쌍 넷(300 m, ADR-132).
    # 2026-11-30 8 → 15: 캠핑장 0306 쌍 7개(TourAPI 레포츠 3·고캠핑 4)에 반경 300 m
    # (ADR-130 결정 12).
    # 2026-12-04 15 → 16: MCST 촬영지 ↔ 국가유산(1 km, same_name, T-DEDUP-MEDIA-HERITAGE).
    # 2026-12-04 16 → 17: TourAPI 해수욕장 ↔ 해양수산부에 score_or_proximity — 탐색 반경 없음,
    # 근접 반경은 규칙 상수 PROXIMITY_RADIUS_M 600 m(ADR-129 결정 4 후속, T-BEACH-MERGE-OWNERSHIP).
    # 2026-12-22: 찾아가는 양조장 ↔ TourAPI 관광지·체험마을 두 쌍(300 m).
    # 2026-12-23: 숲·산 이관으로 KNPS 야영장·산림청이 낀 네 쌍을 뺐다.
    # 2027-01-02 14 → 21: 향토문화유산 셋, 온천 둘, 관광안내소 하나, 공연·전시 일정 하나.
    # 같은 날 21 → 23: 국가유산 추가 종목 ↔ 촬영지, ↔ 향토문화유산.
    assert sum(1 for options in client.pair_options if options) == 23


def test_configured_pair_dispatches_match_radius_and_route_overlap() -> None:
    client = _Client()
    result = consistency_dedup_refresh_job.execute_in_process(
        run_config={
            "ops": {
                "refresh_dedup_candidates": {
                    "config": {
                        "pairs": [
                            {
                                "left": {"provider": "a"},
                                "right": {"provider": "b"},
                                "max_distance_m": 250,
                                "match": "same_name",
                            },
                            {
                                "left": {"provider": "c"},
                                "right": {"provider": "d"},
                                "match": "route_overlap",
                                "buffer_m": "20",
                                "min_overlap_ratio": 0.7,
                            },
                        ]
                    }
                }
            }
        },
        resources={"kor_travel_map_client": client, "reverse_geocoder": None},
    )
    assert result.success
    assert client.pair_options == [{"max_distance_m": 250.0, "match": "same_name"}]
    assert [
        (lft.provider, rgt.provider, buf, ratio)
        for lft, rgt, buf, ratio in client.route_overlaps
    ] == [("c", "d", 20.0, 0.7)]


@pytest.mark.parametrize(
    "pair_extra",
    [
        {"match": "fuzzy"},
        {"max_distance_m": 0},
        {"max_distance_m": True},
        {"match": "route_overlap", "buffer_m": 30},  # min_overlap_ratio 없음
        {"buffer_m": 30},  # 점 쌍에 선형 옵션
        {"match": "route_overlap", "buffer_m": 30, "min_overlap_ratio": 0.5, "max_distance_m": 9},
        {"match": "same_name"},  # 반경 없음
    ],
)
def test_configured_pair_rejects_invalid_rule(pair_extra: dict[str, object]) -> None:
    client = _Client()
    result = consistency_dedup_refresh_job.execute_in_process(
        run_config={
            "ops": {
                "refresh_dedup_candidates": {
                    "config": {
                        "pairs": [
                            {"left": {"provider": "a"}, "right": {"provider": "b"}, **pair_extra}
                        ]
                    }
                }
            }
        },
        resources={"kor_travel_map_client": client, "reverse_geocoder": None},
        raise_on_error=False,
    )
    assert not result.success
    assert client.pairs == []
    assert client.route_overlaps == []

def test_default_city_park_tourapi_pair_scopes_park_code() -> None:
    # TourAPI 관광지 1만 9천 전체가 아니라 공원 범주만 1만 8천 도시공원과 견준다(ADR-132).
    _client, by_key = _default_pair_calls()
    call = by_key[
        (
            "data.go.kr-standard",
            "datagokr_city_parks",
            "python-visitkorea-api",
            "visitkorea_tourist_attractions",
        )
    ]
    left = cast(DedupRefreshScope, call["left"])
    right = cast(DedupRefreshScope, call["right"])
    assert right.categories == ("01050200",)
    assert left.limit >= 20_000


@pytest.mark.parametrize(
    ("backlog", "reasons"),
    [
        (BaseReprojectionBacklog(queued=0, held=0, oldest_age_seconds=0), []),
        (BaseReprojectionBacklog(queued=2, held=0, oldest_age_seconds=172_800), []),
        (BaseReprojectionBacklog(queued=2, held=0, oldest_age_seconds=172_801), ["oldest_age"]),
        (BaseReprojectionBacklog(queued=1, held=1, oldest_age_seconds=60), ["held"]),
    ],
    ids=["empty", "at-limit", "old", "held"],
)
async def test_reprojection_queue_alert(
    backlog: BaseReprojectionBacklog, reasons: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _Client()

    async def _read() -> BaseReprojectionBacklog:
        return backlog

    client.read_base_reprojection_backlog = _read  # type: ignore[method-assign]
    context = build_op_context(resources={"kor_travel_map_client": client})
    warnings: list[str] = []
    monkeypatch.setattr(
        context.log, "warning", lambda message, *args, **_kwargs: warnings.append(message)
    )
    result = await maintenance_mod.check_base_reprojection_queue_op(context)  # type: ignore[misc]
    assert result["alert_reasons"] == reasons
    assert result["alert"] is bool(reasons)
    assert ["base 재투영 대기열 alert" in message for message in warnings] == [True] * bool(reasons)


async def test_admin_feature_codes_are_compared_with_the_geocoded_code() -> None:
    client = _Client()
    checks = [
        AdminFeatureCodeCheck(str(n), 127.0 + n, 37.5, "1111010100") for n in range(3)
    ]
    recorded: list[tuple[str, str]] = []

    async def _list(*, days: int, limit: int) -> list[AdminFeatureCodeCheck]:
        return checks

    async def _record(check: AdminFeatureCodeCheck, *, geo_legal_dong_code: str) -> bool:
        recorded.append((check.feature_id, geo_legal_dong_code))
        return geo_legal_dong_code != check.legal_dong_code

    async def _reverse(coord: Coordinate) -> Address | None:
        return {
            "127.0": Address(bjd_code="1111010100"),
            "128.0": Address(bjd_code="2611010100"),
        }.get(str(coord.lon))

    client.list_admin_feature_code_checks = _list  # type: ignore[method-assign]
    client.record_admin_feature_code_check = _record  # type: ignore[attr-defined]
    context = build_op_context(
        resources={"kor_travel_map_client": client, "reverse_geocoder": _reverse}
    )
    result = await maintenance_mod.check_admin_feature_codes_op(context)  # type: ignore[misc]
    assert recorded == [("0", "1111010100"), ("1", "2611010100")]
    assert result == {"checked": 3, "unanswered": 1, "opened": 1}
