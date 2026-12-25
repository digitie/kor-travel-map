"""``admin_feature_repo`` DB 무관 단위 테스트."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy.exc import DBAPIError

from kortravelmap.infra import admin_feature_repo as repo
from kortravelmap.infra.merge_repo import MergeError, MergeOutcome

_NOW = datetime(2026, 6, 3, tzinfo=UTC)
_REVIEW_KEY_1 = "00000000-0000-0000-0000-000000000001"
_REVIEW_KEY_2 = "00000000-0000-0000-0000-000000000002"


class _Mappings:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def all(self) -> list[dict[str, Any]]:
        return self._rows

    def first(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None

    def one(self) -> dict[str, Any]:
        return self._rows[0]

    def one_or_none(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None


class _Result:
    def __init__(self, rows: list[dict[str, Any]] | None = None) -> None:
        self._rows = rows or []

    def mappings(self) -> _Mappings:
        return _Mappings(self._rows)

    def first(self) -> object | None:
        return object() if self._rows else None

    def one_or_none(self) -> Any:
        if not self._rows:
            return None
        return type("Row", (), self._rows[0])()

    def one(self) -> Any:
        return type("Row", (), self._rows[0])()

    def scalar_one(self) -> Any:
        return next(iter(self._rows[0].values()))

    def scalars(self) -> _Result:
        return self

    def all(self) -> list[Any]:
        return [next(iter(row.values())) for row in self._rows]


class _Session:
    def __init__(self, results: list[_Result]) -> None:
        self._results = results
        self.calls: list[dict[str, Any]] = []

    async def execute(self, statement: object, params: dict[str, Any]) -> _Result:
        self.calls.append({"statement": str(statement), "params": params})
        return self._results.pop(0)


def _feature_row(feature_id: str = "feature-1") -> dict[str, Any]:
    return {
        "feature_id": feature_id,
        "kind": "place",
        "name": "광화문",
        "category": "01070300",
        "lifecycle_state": "active",
        "publication_state": "published",
        "quality_state": "valid",
        "lon": 126.9769,
        "lat": 37.5759,
        "address_label": "서울특별시 종로구",
        "primary_provider": "python-mois-api",
        "primary_dataset_key": "mois_license_features_bulk",
        "issue_count": 1,
        "issues": json.dumps(
            [
                {
                    "issue_id": "issue-1",
                    "violation_type": "missing_address",
                    "severity": "warning",
                    "message": "주소 검토 필요",
                }
            ],
            ensure_ascii=False,
        ),
        "created_at": _NOW,
        "updated_at": _NOW,
        # 목록 SQL이 마지막 행의 정렬 키를 그대로 내보낸다 — cursor는 이 값으로 만든다.
        "sort_key": 1,
    }


def _dedup_row(review_id: str = _REVIEW_KEY_1) -> dict[str, Any]:
    return {
        "review_id": review_id,
        "status": "pending",
        "total_score": 90,
        "name_score": 95,
        "spatial_score": 85,
        "category_score": 100,
        "feature_id_a": "feature-a",
        "feature_uuid_a": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        "name_a": "장소 A",
        "kind_a": "place",
        "category_a": "01070300",
        "lon_a": 126.9,
        "lat_a": 37.5,
        "provider_a": "python-mois-api",
        "dataset_key_a": "mois_license_features_bulk",
        "feature_id_b": "feature-b",
        "feature_uuid_b": None,
        "name_b": "장소 B",
        "kind_b": "place",
        "category_b": "01070300",
        "lon_b": None,
        "lat_b": None,
        "provider_b": None,
        "dataset_key_b": None,
        "distance_m": None,
        "decision_reason": "manual_review",
        "reviewed_by": None,
        "reviewed_at": None,
        "created_at": _NOW,
        "scored_at": _NOW,
        "eligibility": "below_threshold",
    }


def test_admin_feature_cursor_round_trip_all_sorts() -> None:
    for sort, order, sort_key in (
        ("name", "asc", "광화문"),
        ("kind", "asc", "place"),
        ("provider", "asc", ""),
        ("updated_at", "desc", _NOW),
        ("created_at", "asc", _NOW),
        ("issue_count", "desc", 1),
    ):
        row = {**_feature_row(), "sort_key": sort_key}
        cursor = repo._encode_cursor(row, sort=sort, order=order)
        params = repo._cursor_params(cursor, sort=sort, order=order)
        assert params["cursor_feature_id"] == "feature-1"

    with pytest.raises(ValueError, match="invalid admin features cursor"):
        repo._cursor_params("not-base64", sort="name", order="asc")
    with pytest.raises(ValueError, match="invalid admin features cursor"):
        repo._cursor_params(cursor, sort="name", order="asc")


def test_admin_feature_row_and_json_helpers() -> None:
    assert repo._normalize_values(["a", "", "b"]) == ["a", "b"]
    assert repo._normalize_values([]) is None
    assert repo._normalize_query("  Ａ  ") == "A"
    assert repo._json_array('[{"a": 1}, 2]') == ({"a": 1},)

    row = repo._admin_feature_row(_feature_row())
    assert row.feature_id == "feature-1"
    assert row.lon == 126.9769
    assert row.issue_count == 1
    assert row.issues[0]["violation_type"] == "missing_address"


def test_user_override_payload_rejects_provider_owned_detail_and_keeps_null_coord() -> None:
    with pytest.raises(ValueError, match="provider-owned detail field"):
        repo._override_payload_for_change(
            feature_id="feature-user-override",
            feature_uuid="00000000-0000-4000-8000-000000000099",
            kind="place",
            payload={"detail": {"payload": {"provider_raw": "cannot-edit"}}},
            include_required_create_fields=False,
        )

    values, geometry_wkt = repo._override_payload_for_change(
        feature_id="feature-user-override",
        feature_uuid="00000000-0000-4000-8000-000000000099",
        kind="place",
        payload={"coord": None},
        include_required_create_fields=False,
    )
    assert values == {"core.coord_precision_digits": None}
    assert geometry_wkt == {"core.coord": None}


@pytest.mark.parametrize("include_required_create_fields", [False, True])
def test_override_payload_rejects_operator_visitor_info(
    include_required_create_fields: bool,
) -> None:
    """방문 안내는 원천 소유다(ADR-126, 460) — operator 입력은 조용히 버리지 않고 거부한다."""
    payload: dict[str, object] = {
        "detail": {
            "facility_info": {
                "note": "운영자",
                "visitor_info": {"source": "tourapi", "attribution": "한국관광공사"},
            }
        }
    }
    if include_required_create_fields:
        payload |= {
            "name": "사용자 장소",
            "category": "01070300",
            "marker_icon": "marker",
            "marker_color": "P-02",
        }
    with pytest.raises(ValueError, match="facility_info.visitor_info"):
        repo._override_payload_for_change(
            feature_id="feature-visitor-info",
            feature_uuid="00000000-0000-4000-8000-000000000101",
            kind="place",
            payload=payload,
            include_required_create_fields=include_required_create_fields,
        )
    values, _ = repo._override_payload_for_change(
        feature_id="feature-visitor-info",
        feature_uuid="00000000-0000-4000-8000-000000000101",
        kind="place",
        payload={"detail": {"facility_info": {"note": "운영자"}}},
        include_required_create_fields=False,
    )
    assert values["place.facility_info"] == {"note": "운영자"}


def test_create_override_payload_does_not_claim_omitted_subtype_defaults() -> None:
    """detail 없는 admin 생성은 subtype 기본값을 operator intent로 만들지 않는다."""

    values, geometry_wkt = repo._override_payload_for_change(
        feature_id="feature-create-no-detail",
        feature_uuid="00000000-0000-4000-8000-000000000100",
        kind="place",
        payload={
            "name": "사용자 장소",
            "category": "01070300",
            "marker_icon": "marker",
            "marker_color": "P-02",
            "coord": {"lon": 126.978, "lat": 37.5665},
        },
        include_required_create_fields=True,
    )

    assert values == {
        "core.name": "사용자 장소",
        "core.category": "01070300",
        "core.marker_icon": "marker",
        "core.marker_color": "P-02",
        "core.coord_precision_digits": 6,
    }
    assert geometry_wkt == {"core.coord": "POINT(126.978 37.5665)"}


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["place", "event"])
async def test_create_initial_payload_sends_the_canonical_key_to_the_wrapper(
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
) -> None:
    """payload의 ``feature_id``는 서버가 발급한 UUIDv7 그 자체다.

    T-VN-39/ADR-098 결정 6 이전에는 ``make_feature_id``로 legacy ``f_*``를 유도해
    ``feature_id``에 싣고 uuid를 ``feature_uuid`` 키로 함께 보냈다. 재키 후 wrapper의
    allow-list에는 ``feature_uuid``가 없고 ``feature_id``는 UUIDv7이어야 하므로 그
    브리지는 성립하지 않는다. kind가 달라도 서버 발급 uuid 하나뿐이라 kind별로 다른
    id를 기대하던 파라미터도 의미를 잃었다 — kind는 subtype 분기만 태운다.
    """

    async def _write_subtype(_session: object, **_: Any) -> None:
        return None

    async def _author(
        _session: object,
        feature_id: str,
        **_: Any,
    ) -> repo.FeatureFieldOverrideCommand:
        return repo.FeatureFieldOverrideCommand(
            feature_id=feature_id,
            row_revision=2,
            command_id=71,
            applied_field_count=6,
        )

    candidate_uuid = "0198d9f1-7a31-7e52-8ea8-cb2548d3a891"
    monkeypatch.setattr(repo, "candidate_feature_uuid", lambda: candidate_uuid)
    monkeypatch.setattr(repo, "write_subtype", _write_subtype)
    monkeypatch.setattr(repo, "author_admin_feature_field_overrides", _author)
    session = _Session(
        [
            _Result(
                [
                    {
                        "o_outcome": "created",
                        "o_feature_id": candidate_uuid,
                        "o_row_revision": 1,
                        "o_existing_feature_id": None,
                    }
                ]
            )
        ]
    )

    result = await repo.create_admin_feature_with_field_overrides(
        session,  # type: ignore[arg-type]
        payload={
            "kind": kind,
            "name": "n150 생성",
            "category": "01070300",
            "coord": {"lon": 127.5, "lat": 36.5},
            "marker_icon": "marker",
            "marker_color": "P-02",
        },
        reason_code="tvn36-create",
        operator="admin:n150",
        command_id=71,
    )

    initial_payload = json.loads(session.calls[0]["params"]["feature_payload"])
    assert isinstance(result, repo.AdminManualFeatureCreated)
    assert result.feature_uuid == candidate_uuid
    assert result.feature_id == candidate_uuid
    assert session.calls[0]["params"]["domain_command_id"] == 71
    assert "create_admin_manual_feature_with_initial_state" in session.calls[0][
        "statement"
    ]
    assert initial_payload["feature_id"] == candidate_uuid
    # allow-list에 없는 키다 — 남기면 `ck_feature_create_payload`(23514).
    assert "feature_uuid" not in initial_payload
    assert initial_payload["lon"] == 127.5
    assert initial_payload["lat"] == 36.5
    assert initial_payload["coord_precision_digits"] == 6
    assert "coord" not in initial_payload
    assert result.applied_field_count == 6


@pytest.mark.asyncio
async def test_create_exact_duplicate_returns_winner_before_subtype(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    candidate_uuid = "0198d9f1-7a31-7e52-8ea8-cb2548d3a891"
    winner_uuid = "0198d9f2-7a31-7e52-8ea8-cb2548d3a892"
    monkeypatch.setattr(repo, "candidate_feature_uuid", lambda: candidate_uuid)
    subtype_calls: list[object] = []

    async def _unexpected_subtype(*args: object, **_kwargs: object) -> None:
        subtype_calls.extend(args)

    monkeypatch.setattr(repo, "write_subtype", _unexpected_subtype)
    session = _Session(
        [
            _Result(
                [
                    {
                        "o_outcome": "exact_conflict",
                        "o_feature_id": None,
                        "o_row_revision": None,
                        "o_existing_feature_id": winner_uuid,
                    }
                ]
            )
        ]
    )

    result = await repo.create_admin_feature_with_field_overrides(
        session,  # type: ignore[arg-type]
        payload={
            "kind": "place",
            "name": "동시 중복",
            "category": "01070300",
            "coord": {"lon": 127.5, "lat": 36.5},
            "marker_icon": "marker",
            "marker_color": "P-02",
        },
        reason_code="tvn-m01-create",
        operator="admin:n150",
        command_id=72,
    )

    assert result == repo.AdminManualFeatureExactDuplicate(
        existing_feature_uuid=winner_uuid
    )
    assert subtype_calls == []


def test_manual_create_db_error_mapper_is_allow_listed_and_does_not_leak_driver_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver_error = DBAPIError(
        None,
        None,
        RuntimeError("private actor/token/payload"),
        False,
    )
    attempted_uuid = "0198d9f1-7a31-7e52-8ea8-cb2548d3a891"

    monkeypatch.setattr(
        repo,
        "_driver_constraint_identity",
        lambda _error: ("23514", "ck_manual_feature_identity_coord_range"),
    )
    with pytest.raises(repo.AdminManualFeatureValidationError) as validation:
        repo._raise_admin_manual_feature_create_procedure_error(
            driver_error,
            attempted_feature_uuid=attempted_uuid,
        )
    assert validation.value.field == "coord"
    assert "private" not in str(validation.value)

    monkeypatch.setattr(
        repo,
        "_driver_constraint_identity",
        # T-VN-39: `uq_features_feature_uuid`는 shadow 컬럼과 함께 사라졌다.
        # identity 충돌의 현행 얼굴은 정본 키의 PK다.
        lambda _error: ("23505", "pk_features"),
    )
    with pytest.raises(repo.AdminManualFeatureIdentityConflict) as identity:
        repo._raise_admin_manual_feature_create_procedure_error(
            driver_error,
            attempted_feature_uuid=attempted_uuid,
        )
    assert identity.value.feature_uuid == attempted_uuid
    assert "private" not in str(identity.value)

    monkeypatch.setattr(
        repo,
        "_driver_constraint_identity",
        lambda _error: ("23514", "ck_manual_feature_create_executor"),
    )
    with pytest.raises(DBAPIError) as unknown:
        repo._raise_admin_manual_feature_create_procedure_error(
            driver_error,
            attempted_feature_uuid=attempted_uuid,
        )
    assert unknown.value is driver_error


@pytest.mark.asyncio
async def test_manual_feature_provenance_reader_maps_verified_snapshot() -> None:
    feature_uuid = "0198d9f1-7a31-7e52-8ea8-cb2548d3a891"
    session = _Session(
        [
            _Result(
                [
                    {
                        "feature_id": feature_uuid,
                        "feature_kind": "place",
                        "name_key": "m02 provenance 장소",
                        "lon_e6": 127_500_000,
                        "lat_e6": 36_500_000,
                        "claim_basis": "manual_create",
                        "claimed_at": _NOW,
                        "claimed_by_command_id": 71,
                        "origin_kind": "manual_admin",
                        "creation_command_id": 71,
                        "creator_principal_id": "admin-ui-bff.manual-feature-create.v1",
                        "created_by_actor": "admin:m02",
                        "origin_created_at": _NOW,
                        "invoker_role": "ktm_feature_service",
                        "procedure_definer": "ktm_manual_feature_procedure_owner",
                    }
                ]
            )
        ]
    )

    provenance = await repo.get_admin_manual_feature_provenance(
        session,  # type: ignore[arg-type]
        feature_uuid=feature_uuid,
    )

    assert provenance == repo.AdminManualFeatureProvenance(
        feature_id=feature_uuid,
        claim=repo.ManualFeatureIdentityClaim(
            feature_id=feature_uuid,
            feature_kind="place",
            name_key="m02 provenance 장소",
            lon_e6=127_500_000,
            lat_e6=36_500_000,
            claim_basis="manual_create",
            claimed_at=_NOW,
            claimed_by_command_id=71,
        ),
        origin=repo.FeatureCreationOrigin(
            origin_kind="manual_admin",
            creation_command_id=71,
            creator_principal_id="admin-ui-bff.manual-feature-create.v1",
            created_by_actor="admin:m02",
            created_at=_NOW,
            invoker_role="ktm_feature_service",
            procedure_definer="ktm_manual_feature_procedure_owner",
        ),
    )
    assert session.calls[0]["params"] == {"feature_uuid": feature_uuid}


@pytest.mark.asyncio
async def test_manual_feature_provenance_reader_rejects_partial_evidence() -> None:
    session = _Session(
        [
            _Result(
                [
                    {
                        "feature_id": "0198d9f1-7a31-7e52-8ea8-cb2548d3a891",
                        "feature_kind": "place",
                        "name_key": None,
                        "lon_e6": 127_500_000,
                        "lat_e6": 36_500_000,
                        "claim_basis": "manual_create",
                        "claimed_at": _NOW,
                        "claimed_by_command_id": 71,
                        "origin_kind": None,
                        "creation_command_id": None,
                        "creator_principal_id": None,
                        "created_by_actor": None,
                        "origin_created_at": None,
                        "invoker_role": None,
                        "procedure_definer": None,
                    }
                ]
            )
        ]
    )

    with pytest.raises(repo.AdminManualFeatureInvariantError, match="부분 행"):
        await repo.get_admin_manual_feature_provenance(
            session,  # type: ignore[arg-type]
            feature_uuid="0198d9f1-7a31-7e52-8ea8-cb2548d3a891",
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "wrapper_row",
    [
        # T-VN-39/ADR-098 결정 6 — wrapper OUT은 넷이다: o_outcome · o_feature_id(uuid)
        # · o_row_revision · o_existing_feature_id(uuid). legacy 문자열 축과
        # `o_feature_uuid`는 사라졌다. 각 행이 무엇을 어기는지는 그대로 보존한다.
        {
            # exact_conflict인데 success OUT이 함께 왔다.
            "o_outcome": "exact_conflict",
            "o_feature_id": "0198d9f1-7a31-7e52-8ea8-cb2548d3a891",
            "o_row_revision": None,
            "o_existing_feature_id": "0198d9f2-7a31-7e52-8ea8-cb2548d3a892",
        },
        {
            # exact_conflict인데 승자가 없다.
            "o_outcome": "exact_conflict",
            "o_feature_id": None,
            "o_row_revision": None,
            "o_existing_feature_id": None,
        },
        {
            # created인데 exact-conflict 승자가 함께 왔다.
            "o_outcome": "created",
            "o_feature_id": "0198d9f1-7a31-7e52-8ea8-cb2548d3a891",
            "o_row_revision": 1,
            "o_existing_feature_id": "0198d9f2-7a31-7e52-8ea8-cb2548d3a892",
        },
        {
            # 정본 키가 UUIDv7이 아니다(v4).
            "o_outcome": "created",
            "o_feature_id": "00000000-0000-4000-8000-000000000001",
            "o_row_revision": 1,
            "o_existing_feature_id": None,
        },
        {
            # 최초 row revision이 1 미만이다.
            "o_outcome": "created",
            "o_feature_id": "0198d9f1-7a31-7e52-8ea8-cb2548d3a891",
            "o_row_revision": 0,
            "o_existing_feature_id": None,
        },
        {
            # 알 수 없는 outcome.
            "o_outcome": "unexpected",
            "o_feature_id": None,
            "o_row_revision": None,
            "o_existing_feature_id": None,
        },
    ],
)
async def test_manual_create_rejects_malformed_wrapper_outcome(
    monkeypatch: pytest.MonkeyPatch,
    wrapper_row: dict[str, Any],
) -> None:
    monkeypatch.setattr(
        repo,
        "candidate_feature_uuid",
        lambda: "0198d9f1-7a31-7e52-8ea8-cb2548d3a891",
    )
    session = _Session([_Result([wrapper_row])])

    with pytest.raises(repo.AdminManualFeatureInvariantError):
        await repo.create_admin_feature_with_field_overrides(
            session,  # type: ignore[arg-type]
            payload={
                "kind": "place",
                "name": "불변식 검증",
                "category": "01070300",
                "coord": {"lon": 127.5, "lat": 36.5},
                "marker_icon": "marker",
                "marker_color": "P-02",
            },
            reason_code="tvn-m01-create",
            operator="admin:n150",
            command_id=73,
        )


@pytest.mark.asyncio
async def test_manual_create_rejects_non_uuid7_generator(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        repo,
        "candidate_feature_uuid",
        lambda: "00000000-0000-4000-8000-000000000001",
    )
    session = _Session([])

    with pytest.raises(repo.AdminManualFeatureInvariantError):
        await repo.create_admin_feature_with_field_overrides(
            session,  # type: ignore[arg-type]
            payload={
                "kind": "place",
                "name": "generator fault",
                "category": "01070300",
                "coord": {"lon": 127.5, "lat": 36.5},
                "marker_icon": "marker",
                "marker_color": "P-02",
            },
            reason_code="tvn-m01-create",
            operator="admin:n150",
            command_id=74,
        )
    assert session.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("operator", "reason_code", "command_id", "expected_error", "expected_field"),
    [
        ("", "valid reason", 76, repo.AdminManualFeatureInvariantError, None),
        ("admin:n150", "", 76, repo.AdminManualFeatureValidationError, "reason"),
        ("admin:n150", "valid reason", 0, repo.AdminManualFeatureInvariantError, None),
    ],
)
async def test_manual_create_separates_trusted_command_faults_from_request_validation(
    operator: str,
    reason_code: str,
    command_id: int,
    expected_error: type[Exception],
    expected_field: str | None,
) -> None:
    session = _Session([])

    with pytest.raises(expected_error) as raised:
        await repo.create_admin_feature_with_field_overrides(
            session,  # type: ignore[arg-type]
            payload={
                "kind": "place",
                "name": "command boundary",
                "category": "01070300",
                "coord": {"lon": 127.5, "lat": 36.5},
                "marker_icon": "marker",
                "marker_color": "P-02",
            },
            reason_code=reason_code,
            operator=operator,
            command_id=command_id,
        )
    assert getattr(raised.value, "field", None) == expected_field
    assert session.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("receipt_override", "expected_message"),
    [
        ({"feature_id": "wrong"}, "causation"),
        ({"command_id": 999}, "causation"),
        ({"row_revision": 1}, "causation"),
        ({"applied_field_count": 5}, "causation"),
    ],
)
async def test_manual_create_rejects_mismatched_override_receipt(
    monkeypatch: pytest.MonkeyPatch,
    receipt_override: dict[str, Any],
    expected_message: str,
) -> None:
    candidate_uuid = "0198d9f1-7a31-7e52-8ea8-cb2548d3a891"
    feature_id = candidate_uuid
    monkeypatch.setattr(repo, "candidate_feature_uuid", lambda: candidate_uuid)

    async def _write_subtype(_session: object, **_: Any) -> None:
        return None

    async def _author(_session: object, _feature_id: str, **_: Any) -> Any:
        receipt = {
            "feature_id": feature_id,
            "row_revision": 2,
            "command_id": 75,
            "applied_field_count": 6,
        }
        receipt.update(receipt_override)
        return repo.FeatureFieldOverrideCommand(**receipt)

    monkeypatch.setattr(repo, "write_subtype", _write_subtype)
    monkeypatch.setattr(repo, "author_admin_feature_field_overrides", _author)
    session = _Session(
        [
            _Result(
                [
                    {
                        "o_outcome": "created",
                        "o_feature_id": feature_id,
                        "o_row_revision": 1,
                        "o_existing_feature_id": None,
                    }
                ]
            )
        ]
    )

    with pytest.raises(repo.AdminManualFeatureInvariantError, match=expected_message):
        await repo.create_admin_feature_with_field_overrides(
            session,  # type: ignore[arg-type]
            payload={
                "kind": "place",
                "name": "receipt 검증",
                "category": "01070300",
                "coord": {"lon": 127.5, "lat": 36.5},
                "marker_icon": "marker",
                "marker_color": "P-02",
            },
            reason_code="tvn-m01-create",
            operator="admin:n150",
            command_id=75,
        )


@pytest.mark.asyncio
async def test_list_admin_features_builds_params_and_next_cursor() -> None:
    session = _Session(
        [
            # 후보 SQL: 같은 feature가 두 갈래에서 나와도 한 번만 넘긴다.
            _Result([{"feature_id": "feature-2"}, {"feature_id": "feature-1"},
                     {"feature_id": "feature-1"}]),
            *_list_results([_feature_row("feature-1"), _feature_row("feature-2")]),
        ]
    )

    page = await repo.list_admin_features(
        session,  # type: ignore[arg-type]
        q=" 광화문 ",
        provider_dataset_id=42,
        has_issue=True,
        page_size=1,
        sort="issue_count",
        order="desc",
    )

    assert len(page.items) == 1
    assert page.next_cursor is not None
    probe, main = _list_calls(session)
    assert probe["params"] == {"q_like": "%광화문%", "q_candidate_limit": 8001}
    # 기본 범위(all)의 후보는 원천 식별자 갈래까지 보고, 원천 JSON 본문은 보지 않는다(#1475).
    assert "qse.source_entity_id ILIKE" in probe["statement"]
    assert "qhead.current_source_record_key ILIKE" in probe["statement"]
    assert "raw_data" not in probe["statement"]
    params = main["params"]
    assert params["q_like"] == "%광화문%"
    assert params["q_exact"] is None
    assert params["q_candidate_ids"] == ["feature-1", "feature-2"]
    assert params["provider_dataset_id"] == 42
    assert params["has_issue"] is True
    assert "ANY(CAST(CAST(:q_candidate_ids AS text[]) AS uuid[]))" in main["statement"]
    # LIMIT 함정 방지: 후보 경로의 base는 id 배열에서 시작하도록 물질화한다.
    assert "\nbase AS MATERIALIZED (" in main["statement"]
    assert "raw_data::text" not in main["statement"]


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", ["all", "feature"])
@pytest.mark.parametrize("q", ["공원", "공항", "aB", "A역", "공%", "공_"])
async def test_admin_short_search_preserves_scope_and_patterns(
    scope: repo.AdminFeatureSearchScope, q: str,
) -> None:
    session = _Session(_list_results([]))
    await repo.list_admin_features(session, q=q, search_scope=scope)  # type: ignore[arg-type]
    [main] = _list_calls(session)
    sql = main["statement"]
    assert main["params"]["q_like"] == f"%{q}%"
    hangul = q in {"공원", "공항"}
    op = "LIKE" if hangul else "ILIKE"
    for column in ("f.name", "f.address::text", "qa.alias"):
        assert f"{column} {op} CAST(:q_like AS text)" in sql
    assert ("CAST(f.feature_id AS text) ILIKE" in sql) == (not hangul)
    for column in ("qse.source_entity_id", "qhead.current_source_record_key"):
        assert (f"{column} {op} CAST(:q_like AS text)" in sql) == (scope == "all")


@pytest.mark.asyncio
async def test_list_admin_features_falls_back_to_scan_over_candidate_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(repo, "_ADMIN_FEATURES_Q_CANDIDATE_CAP", 1)
    session = _Session(
        [
            _Result([{"feature_id": "feature-1"}, {"feature_id": "feature-2"}]),
            *_list_results([_feature_row("feature-1")]),
        ]
    )

    await repo.list_admin_features(
        session,  # type: ignore[arg-type]
        q="광화문",
        search_scope="feature",
    )

    probe, main = _list_calls(session)
    assert probe["params"]["q_candidate_limit"] == 5
    # feature 범위 후보는 원천 갈래를 보지 않는다.
    assert "provider_sync" not in probe["statement"]
    assert "q_candidate_ids" not in main["params"]
    assert ":q_candidate_ids" not in main["statement"]
    assert "f.name ILIKE CAST(:q_like AS text)" in main["statement"]
    assert "AS qsl" not in main["statement"]


@pytest.mark.asyncio
async def test_list_admin_features_truncated_probe_is_not_a_candidate_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """probe가 한도에 닿으면 중복을 걸러 상한 안이어도 잘린 집합이라 훑는다."""
    monkeypatch.setattr(repo, "_ADMIN_FEATURES_Q_CANDIDATE_CAP", 1)
    session = _Session(
        [
            _Result([{"feature_id": "feature-1"}] * 5),
            *_list_results([_feature_row("feature-1")]),
        ]
    )

    await repo.list_admin_features(session, q="광화문")  # type: ignore[arg-type]

    probe, main = _list_calls(session)
    assert probe["params"]["q_candidate_limit"] == 5
    assert "q_candidate_ids" not in main["params"]
    assert "base AS MATERIALIZED" not in main["statement"]


@pytest.mark.asyncio
async def test_list_admin_features_without_query_has_no_text_clause() -> None:
    session = _Session(_list_results([_feature_row("feature-1")]))

    await repo.list_admin_features(session)  # type: ignore[arg-type]

    (call,) = _list_calls(session)
    assert call["params"]["q_like"] is None
    assert ":q_like" not in call["statement"]


def _list_results(rows: list[dict[str, Any]]) -> list[_Result]:
    """``list_admin_features``의 본 질의 결과 — 앞뒤로 plan_cache_mode 설정 문장이 돈다."""

    prior = _Result([{"prior_plan_cache_mode": "auto", "prior_jit": "on"}])
    return [prior, _Result(rows), _Result()]


def _list_calls(session: _Session) -> tuple[dict[str, Any], ...]:
    """plan_cache_mode 설정 문장을 뺀 호출 — 후보 probe와 본 질의만."""

    return tuple(call for call in session.calls if "plan_cache_mode" not in call["statement"])


def _key_phase(statement: str) -> str:
    """목록 SQL의 키 단계(``page`` 앞까지) — 전체 feature에 도는 부분이다."""

    head, sep, _ = statement.partition("\npage AS (")
    assert sep, statement
    return head


def _decoration_phase(statement: str) -> str:
    _, sep, tail = statement.partition("LIMIT :limit_plus_one\n)")
    assert sep, statement
    return tail


@pytest.mark.parametrize("sort", ["name", "updated_at", "created_at", "kind"])
def test_admin_features_key_phase_has_no_display_laterals(sort: str) -> None:
    """정렬 키가 feature 열이면 키 단계에 원천·이슈 LATERAL이 없다.

    종전에는 표시용 LATERAL이 키 단계 안에 있어서 ``kind`` 정렬이 전체 feature(prod 43만 행)
    마다 원천 계보 다섯 표와 이슈 집계를 돈 뒤에 top-N을 골랐다(유휴 n150 18.6 s).
    """
    statement = repo._admin_features_sql(sort=sort, order="desc")

    key = _key_phase(statement)
    assert "LEFT JOIN LATERAL" not in key
    assert "provider_sync.source_entity_heads AS head" not in key
    assert "data_integrity_violations" not in key
    decoration = _decoration_phase(statement)
    # 표시 값은 페이지 행에만 붙는다 — 대표 원천은 유지된 표에서 읽는다(ADR-125).
    assert "feature.feature_primary_sources AS ps" not in key
    assert "LEFT JOIN feature.feature_primary_sources AS ps" in decoration
    assert "provider_sync.source_entity_heads" not in statement
    assert "jsonb_agg(" in decoration
    assert "ORDER BY page.sort_key DESC, page.feature_id DESC" in decoration


def test_admin_features_issue_sort_counts_without_aggregating_issue_bodies() -> None:
    statement = repo._admin_features_sql(sort="issue_count", order="desc")

    key = _key_phase(statement)
    assert "count(*)::integer AS issue_count" in key
    assert "jsonb_agg(" not in key
    assert "provider_sync.source_entity_heads AS head" not in key
    assert "base.issue_count > 0" in statement


def test_admin_features_provider_sort_walks_the_persisted_primary_source() -> None:
    """``provider`` 정렬은 유지된 대표 원천 표를 색인 keyset으로 걷는다(ADR-125).

    #1561까지는 필터를 통과한 feature 전부의 대표 원천을 원천 계보 다섯 표에서 ``DISTINCT ON``
    집합으로 골랐다(prod 2.1 s·hash 약 127 MB). 키 단계는 이제 원천 계보를 읽지 않고, 정렬 키와
    keyset의 id가 ``idx_feature_primary_sources_provider_keyset``의 두 열이다.
    """

    statement = repo._admin_features_sql(sort="provider", order="asc")

    key = _key_phase(statement)
    assert "JOIN feature.feature_primary_sources AS ps" in key
    assert "ps.feature_id AS feature_id" in key
    assert "COALESCE(ps.provider, '') AS sort_key" in key
    assert "DISTINCT ON" not in statement
    assert "LEFT JOIN LATERAL" not in key
    assert "provider_sync.source_entity_heads" not in statement
    assert ":provider_dataset_id" not in statement


@pytest.mark.parametrize("sort", ["name", "provider"])
def test_admin_features_provider_filter_reads_the_primary_source_in_key_phase(sort: str) -> None:
    statement = repo._admin_features_sql(sort=sort, order="asc", provider_filter=True)

    assert "ps.provider_dataset_id = CAST(:provider_dataset_id AS bigint)" in _key_phase(statement)


def test_admin_features_has_issue_filter_counts_in_key_phase() -> None:
    statement = repo._admin_features_sql(sort="name", order="asc", issue_filter=True)

    key = _key_phase(statement)
    assert "count(*)::integer AS issue_count" in key
    assert "provider_sync.source_entity_heads AS head" not in key
    assert "CAST(:has_issue AS boolean)" in statement


def test_admin_features_cursor_carries_the_sql_sort_key() -> None:
    """cursor 값은 keyset이 비교하는 ``lower(name)`` 값이다 — 응답의 원문 이름이 아니다.

    원문을 실으면 en_US 정렬에서 ``'gs25' < 'GS25'``라 같은 이름의 행이 asc에서는 빠지고
    desc에서는 같은 행이 끝없이 되돌아왔다(prod 실측: 같은 이름 4건 → asc 1건, desc 같은 행 반복).
    """
    row = {"feature_id": "0198d9f1-7a31-7e52-8ea8-cb2548d3a891", "sort_key": "gs25 강남점"}

    cursor = repo._encode_cursor(row, sort="name", order="asc")

    params = repo._cursor_params(cursor, sort="name", order="asc")
    assert params["cursor_text"] == "gs25 강남점"
    assert params["cursor_feature_id"] == row["feature_id"]


def test_admin_features_cursor_normalizes_datetime_and_count_keys() -> None:
    feature_id = "0198d9f1-7a31-7e52-8ea8-cb2548d3a891"

    dt_cursor = repo._encode_cursor(
        {"feature_id": feature_id, "sort_key": _NOW}, sort="updated_at", order="desc"
    )
    count_cursor = repo._encode_cursor(
        {"feature_id": feature_id, "sort_key": 3}, sort="issue_count", order="desc"
    )

    assert repo._cursor_params(dt_cursor, sort="updated_at", order="desc")["cursor_dt"] == _NOW
    assert repo._cursor_params(count_cursor, sort="issue_count", order="desc")["cursor_int"] == 3


@pytest.mark.asyncio
async def test_list_admin_features_forces_custom_plan_and_restores_it() -> None:
    """본 질의 동안만 custom plan 강제·JIT 끄기를 하고 직전 값으로 되돌린다."""

    session = _Session(_list_results([_feature_row("feature-1")]))

    await repo.list_admin_features(session, sort="provider")  # type: ignore[arg-type]

    on, main, off = session.calls
    assert "set_config('plan_cache_mode', 'force_custom_plan', true)" in on["statement"]
    assert "page AS (" in main["statement"]
    assert "set_config('jit', 'off', true)" in on["statement"]
    assert "CAST(:prior_plan_cache_mode AS text), true" in off["statement"]
    assert "CAST(:prior_jit AS text), true" in off["statement"]
    assert off["params"] == {"prior_plan_cache_mode": "auto", "prior_jit": "on"}


def test_feature_id_exact_query_detects_full_feature_ids() -> None:
    # 완전한 feature_id(f_{bjd}_{kind}_{sha1[:16]})는 그대로 반환 → PK fast-path.
    assert (
        repo._feature_id_exact_query("f_1168010100_p_a1b2c3d4e5f6a7b8")
        == "f_1168010100_p_a1b2c3d4e5f6a7b8"
    )
    assert (
        repo._feature_id_exact_query("f_global_e_0123456789abcdef") == "f_global_e_0123456789abcdef"
    )
    # 부분 검색어·비-feature_id는 None → 기존 ILIKE 경로 유지.
    assert repo._feature_id_exact_query("광화문") is None
    assert repo._feature_id_exact_query("f_1168010100_p_a1b2c3") is None
    assert repo._feature_id_exact_query("a1b2c3d4e5f6a7b8") is None
    assert repo._feature_id_exact_query("f_1168010100_p_a1b2c3d4e5f6a7b8x") is None
    assert repo._feature_id_exact_query(None) is None


@pytest.mark.asyncio
async def test_list_admin_features_full_id_uses_pk_fast_path() -> None:
    feature_id = "f_1168010100_p_a1b2c3d4e5f6a7b8"
    session = _Session(_list_results([_feature_row(feature_id)]))

    await repo.list_admin_features(
        session,  # type: ignore[arg-type]
        q=f"  {feature_id}  ",
        page_size=20,
        sort="updated_at",
        order="desc",
    )

    (call,) = _list_calls(session)
    # 등가 파라미터만 바인딩, ILIKE substring은 비활성.
    assert call["params"]["q_exact"] == feature_id
    assert call["params"]["q_like"] is None
    # T-VN-39: `f.feature_id = :q_exact`는 이제 `uuid = text`라 42883이다. legacy 문자열은
    # 그것이 실제로 사는 곳(`feature_aliases.alias`)에서 uuid로 풀어 넘기고, 바깥은
    # 그대로 `pk_features` 등가로 남는다.
    assert "FROM feature.feature_aliases AS qa" in call["statement"]
    assert "WHERE qa.alias = CAST(:q_exact AS text)" in call["statement"]
    # q-필터 상관 서브쿼리(source_records AS qsr)·:q_like는 타지 않는다.
    # (기본 소스 조회용 source_records AS sr projection은 두 경로 모두 남아 있으므로 qsr로 구분.)
    assert "AS qsr" not in call["statement"]
    assert ":q_like" not in call["statement"]


@pytest.mark.asyncio
async def test_get_admin_feature_detail_aggregates_rows_without_feature_files_table() -> None:
    feature_row = {
        "feature_id": "feature-1",
        "kind": "place",
        "name": "광화문",
        "category": "01070300",
        "lifecycle_state": "active",
        "publication_state": "published",
        "quality_state": "valid",
        "lon": 126.9769,
        "lat": 37.5759,
        "coord_precision_digits": 5,
        "address": '{"road": "서울특별시 종로구 세종대로 1"}',
        "detail": '{"place_kind": "attraction"}',
        "urls": '{"homepage": "https://example.test"}',
        "raw_refs": '[{"source": "fixture"}]',
        "legal_dong_code": "1111010100",
        "road_name_code": None,
        "road_address_management_no": None,
        "admin_dong_code": "1111051500",
        "sido_code": "11",
        "sigungu_code": "11110",
        "marker_icon": "landmark",
        "marker_color": "P-01",
        "parent_feature_id": None,
        "sibling_group_id": None,
        "row_revision": 1,
        "created_at": _NOW,
        "updated_at": _NOW,
    }
    source_row = {
        "source_entity_key": "se-feature-1",
        "source_record_key": "sr-feature-1",
        "provider": "python-mois-api",
        "dataset_key": "mois_license_features_bulk",
        "source_entity_type": "license_place",
        "source_entity_id": "sr-feature-1",
        "source_version": "20260603",
        "source_role": "primary",
        "match_method": "natural_key",
        "confidence": 100,
        "is_primary_source": True,
        "raw_name": "광화문",
        "raw_address": "서울특별시 종로구 세종대로 1",
        "raw_longitude": 126.9769,
        "raw_latitude": 37.5759,
        "raw_payload_hash": "hash-1",
        "raw_data": '{"id": "sr-feature-1"}',
        "fetched_at": _NOW,
        "imported_at": _NOW,
        "observed_at": _NOW,
        "expires_at": None,
        "linked_at": _NOW,
    }
    issue_row = {
        "issue_id": "issue-1",
        "provider": "python-mois-api",
        "dataset_key": "mois_license_features_bulk",
        "source_record_key": "sr-feature-1",
        "violation_type": "missing_address",
        "severity": "warning",
        "message": "주소 누락",
        "payload": '{"field": "address"}',
        "status": "open",
        "detected_at": _NOW,
        "resolved_at": None,
    }
    override_row = {
        "override_id": "override-1",
        "source_record_key": None,
        "field_path": "lifecycle_state",
        "source_value": '"active"',
        "override_value": '"retired"',
        "prevent_provider_reactivation": True,
        "status": "active",
        "reason": "운영상 제외",
        "created_by": "local-admin",
        "created_at": _NOW,
    }
    transition_row = {
        "transition_id": 41,
        "from_lifecycle_state": "active",
        "from_publication_state": "published",
        "from_quality_state": "valid",
        "to_lifecycle_state": "retired",
        "to_publication_state": "suppressed",
        "to_quality_state": "valid",
        "transition_kind": "admin_retire",
        "reason_code": "operator_retire",
        "principal": "local-admin",
        "causation_ref": None,
        "provider_dataset_id": None,
        "source_entity_key": None,
        "source_record_key": None,
        "occurred_at": _NOW,
        "row_revision": 2,
    }
    session = _Session(
        [
            _Result([feature_row]),
            _Result([source_row]),
            _Result([issue_row]),
            _Result([override_row]),
            _Result([{"exists": False}]),
            _Result([transition_row]),
        ]
    )

    detail = await repo.get_admin_feature_detail(
        session,  # type: ignore[arg-type]
        "feature-1",
    )

    assert detail is not None
    assert detail.feature.row_revision == 1
    assert detail.feature.raw_refs == [{"source": "fixture"}]
    assert detail.sources[0].raw_data == {"id": "sr-feature-1"}
    assert detail.issues[0].payload == {"field": "address"}
    assert detail.overrides[0].override_value == "retired"
    assert detail.files == ()
    assert detail.state_transitions[0].transition_id == 41
    assert "feature.feature_state_transitions" in session.calls[-1]["statement"]


@pytest.mark.asyncio
async def test_admin_state_commands_call_named_procedures_and_return_receipts() -> None:
    session = _Session(
        [
            _Result(
                [
                    {
                        "feature_id": "feature-1",
                        "row_revision": 8,
                        "o_feature_id": "feature-1",
                        "o_row_revision": 8,
                        "o_transition_id": 41,
                    }
                ]
            ),
            _Result(
                [
                    {
                        "feature_id": "feature-1",
                        "lifecycle_state": "active",
                        "publication_state": "suppressed",
                        "quality_state": "valid",
                        "row_revision": 8,
                    }
                ]
            ),
        ]
    )

    result = await repo.transition_admin_feature_state(
        session,  # type: ignore[arg-type]
        "feature-1",
        publication_state="suppressed",
        expected_row_revision=7,
        reason_code="operator_suppress",
        operator="local-admin",
        action="patch",
    )

    assert result.audit_transition_id == 41
    assert result.publication_state == "suppressed"
    command = session.calls[0]
    assert "feature.transition_admin_feature_state" in command["statement"]
    assert command["params"]["action"] == "patch"
    assert command["params"]["reason_code"] == "operator_suppress"


@pytest.mark.asyncio
async def test_admin_reactivation_passes_source_evidence_to_named_procedure() -> None:
    session = _Session(
        [
            _Result(
                [
                    {
                        "o_feature_id": "feature-1",
                        "o_row_revision": 12,
                        "o_transition_id": 42,
                    }
                ]
            ),
            _Result(
                [
                    {
                        "feature_id": "feature-1",
                        "lifecycle_state": "active",
                        "publication_state": "suppressed",
                        "quality_state": "valid",
                        "row_revision": 12,
                    }
                ]
            ),
        ]
    )

    result = await repo.reactivate_admin_feature_state(
        session,  # type: ignore[arg-type]
        "feature-1",
        expected_row_revision=11,
        reason_code="source_revalidated",
        operator="local-admin",
        provider_dataset_id=17,
        source_entity_key="entity:17",
        source_record_key="record:17",
    )

    assert result.audit_transition_id == 42
    command = session.calls[0]
    assert "feature.reactivate_admin_feature_state" in command["statement"]
    assert command["params"]["provider_dataset_id"] == 17
    assert command["params"]["source_entity_key"] == "entity:17"

def test_dedup_row_mapping() -> None:
    item = repo._dedup_review_row(_dedup_row())

    assert item.feature_a.feature_id == "feature-a"
    assert item.feature_a.feature_uuid == "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    assert item.feature_b.feature_uuid is None
    assert item.feature_b.lon is None
    assert item.distance_m is None
    # alembic 468 — 재채점 판정과 점수 기준 시각(관리자 목록이 문턱 미달을 구분한다).
    assert item.eligibility == "below_threshold"
    assert item.scored_at == _NOW


@pytest.mark.asyncio
async def test_list_dedup_reviews_and_decision() -> None:
    session = _Session(
        [
            _Result([{"total_count": 2}]),
            _Result([_dedup_row(_REVIEW_KEY_1)]),
        ]
    )

    page = await repo.list_dedup_reviews(
        session,  # type: ignore[arg-type]
        providers=["python-mois-api"],
        min_score=80,
        page_size=1,
    )

    assert len(page.items) == 1
    assert page.total_count == 2
    assert session.calls[0]["statement"] == repo._DEDUP_REVIEW_COUNT_SQL
    params = session.calls[1]["params"]
    assert params["providers"] == ["python-mois-api"]
    assert params["min_score"] == 80
    assert params["limit_plus_one"] == 2
    assert params["cursor_review_id"] is None
    assert params["cursor_score"] is None

    changed = await repo.set_dedup_review_decision(
        _Session([_Result([{"review_id": _REVIEW_KEY_1}])]),  # type: ignore[arg-type]
        _REVIEW_KEY_1,
        decision="accepted",
        reviewed_by="local-admin",
    )
    assert changed is True

    unchanged = await repo.set_dedup_review_decision(
        _Session([_Result([])]),  # type: ignore[arg-type]
        _REVIEW_KEY_1,
        decision="ignored",
    )
    assert unchanged is False


@pytest.mark.asyncio
async def test_list_dedup_reviews_uses_fast_count_without_expansion_filters() -> None:
    session = _Session(
        [
            _Result([{"total_count": 1}]),
            _Result([_dedup_row(_REVIEW_KEY_1)]),
        ]
    )

    page = await repo.list_dedup_reviews(
        session,  # type: ignore[arg-type]
        min_score=80,
        eligibilities=["below_threshold"],
        page_size=1,
    )

    assert page.total_count == 1
    # 적격성은 큐 표의 열이라 확장 없는 빠른 count에서 거른다.
    assert session.calls[0]["statement"] == repo._DEDUP_REVIEW_FAST_COUNT_SQL
    assert "JOIN feature.features" not in session.calls[0]["statement"]
    assert "q.eligibility = ANY" in session.calls[0]["statement"]
    assert session.calls[0]["params"]["eligibilities"] == ["below_threshold"]
    assert session.calls[1]["params"]["eligibilities"] == ["below_threshold"]


@pytest.mark.asyncio
async def test_merge_dedup_review_auto_and_explicit_master(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _merge_from_review(
        _session: object,
        review_id: str,
        *,
        merged_by: str | None = None,
        reason: str | None = None,
    ) -> MergeOutcome:
        assert review_id == _REVIEW_KEY_1
        assert merged_by == "local-admin"
        assert reason == "dup"
        return MergeOutcome("feature-a", "feature-b", 1, 0, "merge-1", True)

    async def _apply_feature_merge(
        _session: object,
        *,
        master_id: str,
        loser_id: str,
        score: float | None = None,
        review_id: str | None = None,
        merged_by: str | None = None,
        reason: str | None = None,
    ) -> MergeOutcome:
        assert master_id == "feature-b"
        assert loser_id == "feature-a"
        assert score == 90.0
        assert review_id == _REVIEW_KEY_1
        return MergeOutcome(master_id, loser_id, 0, 0, "merge-2", True)

    monkeypatch.setattr(repo, "merge_from_review", _merge_from_review)
    monkeypatch.setattr(repo, "apply_feature_merge", _apply_feature_merge)

    auto = await repo.merge_dedup_review(
        object(),  # type: ignore[arg-type]
        _REVIEW_KEY_1,
        merged_by="local-admin",
        reason="dup",
    )
    assert auto.merge_id == "merge-1"

    explicit = await repo.merge_dedup_review(
        _Session([_Result([_dedup_row(_REVIEW_KEY_1)])]),  # type: ignore[arg-type]
        _REVIEW_KEY_1,
        master_feature_id="feature-b",
    )
    assert explicit.master_feature_id == "feature-b"

    with pytest.raises(MergeError, match="master_feature_id"):
        await repo.merge_dedup_review(
            _Session([_Result([_dedup_row(_REVIEW_KEY_1)])]),  # type: ignore[arg-type]
            _REVIEW_KEY_1,
            master_feature_id="other",
        )


def test_review_cursor_rejects_bad_uuid_and_non_finite_score() -> None:
    """유효 fingerprint를 통과해도 비-UUID review_id·비유한 score cursor는 ValueError.

    이 값들이 SQL의 CAST(... AS uuid)/numeric까지 새면 DataError(→500)이거나 NaN이
    최대로 정렬돼 keyset이 top으로 조용히 리셋되므로 Python 측에서 fail-closed한다.
    라우터는 이 ValueError를 422로 매핑한다(500 아님).
    """
    fingerprint = repo._review_filter_fingerprint(
        "dedup_review", {"statuses": ["pending"]}
    )
    bad_uuid = repo._encode_review_cursor(
        kind="dedup_review",
        fingerprint=fingerprint,
        review_id="not-a-uuid",
        score="1.0",
    )
    with pytest.raises(ValueError, match="invalid dedup_review cursor"):
        repo._review_cursor_params(
            bad_uuid, kind="dedup_review", fingerprint=fingerprint
        )
    for bad_score in ("NaN", "Infinity", "-Infinity"):
        cursor = repo._encode_review_cursor(
            kind="dedup_review",
            fingerprint=fingerprint,
            review_id="00000000-0000-0000-0000-000000000001",
            score=bad_score,
        )
        with pytest.raises(ValueError, match="invalid dedup_review cursor"):
            repo._review_cursor_params(
                cursor, kind="dedup_review", fingerprint=fingerprint
            )
    # 정상 cursor는 그대로 keyset 파라미터로 통과한다.
    good = repo._encode_review_cursor(
        kind="dedup_review",
        fingerprint=fingerprint,
        review_id="00000000-0000-0000-0000-000000000001",
        score="90.5",
    )
    params = repo._review_cursor_params(
        good, kind="dedup_review", fingerprint=fingerprint
    )
    assert params["cursor_review_id"] == "00000000-0000-0000-0000-000000000001"
    assert params["cursor_score"] == "90.5"


def test_review_fingerprint_is_multiselect_order_independent() -> None:
    """multi-select 필터 값 순서가 바뀌어도 같은 fingerprint여야 cursor가 유지된다."""
    forward = repo._review_filter_fingerprint(
        "dedup_review",
        {"providers": ["python-mois-api", "python-visitkorea-api"]},
    )
    reversed_ = repo._review_filter_fingerprint(
        "dedup_review",
        {"providers": ["python-visitkorea-api", "python-mois-api"]},
    )
    assert forward == reversed_
    # 값 집합 자체가 달라지면 fingerprint도 달라진다.
    subset = repo._review_filter_fingerprint(
        "dedup_review", {"providers": ["python-mois-api"]}
    )
    assert forward != subset
