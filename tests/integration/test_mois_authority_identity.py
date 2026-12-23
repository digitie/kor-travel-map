"""인허가 식별값에 기관 코드를 넣는 이전(486)과 되돌리기, 기관 코드가 바뀐 장소의 이동.

실제 alembic upgrade/downgrade로 시험한다. 장소 번호(``feature_id``)와 내용이 그대로인지, 옮긴 뒤의
적재가 같은 장소를 찾아가는지, 중단 조건에서 아무것도 바뀌지 않는지를 본다.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, closing
from dataclasses import asdict, replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from alembic import command
from kortravelmap.cli.main import build_parser
from kortravelmap.core.ids import make_integrity_finding_key
from kortravelmap.dto import Address, Coordinate
from kortravelmap.dto.geo_dataset import DatasetRef, GeoApplied, GeoLoadContext
from kortravelmap.infra.feature_repo import find_unchanged_active_source_entities, load_bundles
from kortravelmap.mois_authority_changes import (
    AuthorityChange,
    AuthorityChanges,
    LicenseRowKey,
    find_authority_changes,
    read_license_row_keys,
)
from kortravelmap.providers import mois
from kortravelmap.providers.mois import DATASET_KEY_BULK, PROVIDER_NAME
from tests.integration._application_300_bootstrap import alembic_schema_owner_role
from tests.integration.test_alembic_metadata_consistency import application_300_config
from tests.integration.test_mois_resumable_load_repo import _Record

__all__ = ["application_300_config"]

pytestmark = pytest.mark.integration

_BEFORE = "485_forest_overlap_pause"
_MOVED = "486_mois_authority_identity"
_GOLF = _Record(
    "golf_courses",
    "A-1",
    place_name="가나 골프장",
    opn_authority_code="3000000",
    license_date=date(2001, 2, 3),
    road_address="경상북도 가나군 다라면 마바로 1",
)
_YACHT = _Record("yacht_marinas", "A-1", place_name="다라 마리나", opn_authority_code="3010000")
_BAKERY = _Record("bakeries", "3000000-101", place_name="마바 빵집", opn_authority_code="3000000")
_LOADED = [_GOLF, _YACHT, _BAKERY]

#: 원천 key를 저장하는 자식 표. 표마다 골프장 한 행을 두고 새 key를 따라가는지 본다.
_CHILD_TABLES = (
    "feature.feature_primary_sources",
    "feature.feature_base_field_values",
    "feature.provider_field_shadow_candidates",
    "feature.theme_feature_candidates",
    "ops.enrichment_review_queue",
    "ops.feature_overrides",
    "ops.manual_provider_dedup_cases",
)

_SEED_CHILDREN = (
    """
    INSERT INTO ops.feature_overrides (feature_id, field_path, override_value,
        source_provider_dataset_id, source_entity_key, source_record_key)
    SELECT feature_id, 'name', '"고친 이름"', provider_dataset_id, entity_key, record_key FROM golf
    """,
    """
    INSERT INTO feature.provider_field_shadow_candidates (feature_id, policy_revision,
        provider_dataset_id, field_path, source_entity_key, validated_source_record_key,
        validated_source_hash, availability, reason, validated_at)
    SELECT feature_id, 1, provider_dataset_id, 'name', entity_key, record_key, 'a', 'removed',
           'omitted_remove', now() FROM golf
    """,
    """
    INSERT INTO feature.theme_feature_candidates (rule_id, source_entity_key, feature_id,
        source_record_key, rule_row_revision, rule_input_hash, source_record_hash,
        candidate_input_hash)
    SELECT gen_random_uuid(), entity_key, feature_id, record_key, 1, repeat('a', 64), 'a',
           repeat('a', 64) FROM golf
    """,
    """
    INSERT INTO ops.enrichment_review_queue (target_feature_id, source_name, target_name,
        name_score, source_entity_key, source_record_key)
    SELECT feature_id, 'a', 'b', 50, entity_key, record_key FROM golf
    """,
    """
    INSERT INTO ops.manual_provider_dedup_cases (manual_feature_id, manual_creation_command_id,
        manual_feature_row_revision, provider_feature_id, provider_feature_row_revision,
        provider_dataset_id, source_entity_key, source_record_key, source_record_raw_payload_hash,
        source_head_observed_at, manual_feature_snapshot, provider_feature_snapshot, scorer_id,
        scorer_input_sha256, name_score, spatial_score, category_score, total_score,
        distance_meters, evidence_fingerprint, detector_causation, decision_fingerprint)
    SELECT gen_random_uuid(), 1, 1, feature_id, 1, provider_dataset_id, entity_key, record_key, 'a',
           now(), '{}', '{}', 'manual-provider-v1', repeat('a', 64), 1, 1, 1, 1, 0,
           repeat('a', 64), '{}', repeat('a', 64) FROM golf
    """,
)


@asynccontextmanager
async def _session(dsn: str) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(dsn)
    try:
        async with AsyncSession(engine) as session, session.begin():
            yield session
    finally:
        await engine.dispose()


async def _rows(dsn: str, sql: str, **params: Any) -> list[tuple[Any, ...]]:
    async with _session(dsn) as session:
        return [tuple(row) for row in await session.execute(text(sql), params)]


async def _somewhere(_coordinate: Coordinate) -> Address:
    return Address(bjd_code="1111010100", sigungu_code="11110", sido_code="11")


async def _load(
    dsn: str, records: list[_Record], *, at: int = 23, geo_token: str | None = None
) -> None:
    geo = GeoLoadContext(
        geo_applied=GeoApplied(reverse=True, geocode=False),
        current_dataset=DatasetRef(version_token="dv1-" + "a" * 32, data_token=geo_token),
        observed_data_tokens=frozenset(),
    )
    async with _session(dsn) as session:
        bundles = await mois.license_records_to_bundles(
            records,
            fetched_at=datetime(2026, 12, at, tzinfo=UTC),
            dataset_key=DATASET_KEY_BULK,
            reverse_geocoder=_somewhere if geo_token else None,
        )
        await load_bundles(session, bundles, geo=geo if geo_token else None)


async def _places(dsn: str) -> dict[str, str]:
    """식별값 → 장소 번호. claim, 원천 항목, link가 서로 맞는 것만 나온다."""
    rows = await _rows(
        dsn,
        """
        SELECT entity.source_entity_id, claim.feature_id::text
          FROM provider_sync.source_entities AS entity
          JOIN provider_sync.source_links AS link USING (source_entity_key)
          JOIN provider_sync.provider_feature_identities AS claim
            ON claim.feature_id = link.feature_id
           AND claim.natural_key = entity.source_entity_id
          JOIN provider_sync.source_entity_heads AS head USING (source_entity_key)
          JOIN provider_sync.source_records AS record
            ON record.source_record_key = head.current_source_record_key
           AND record.source_entity_key = entity.source_entity_key
         WHERE entity.source_entity_key = 'se_' || encode(sha256(convert_to(
                   :prefix || entity.source_entity_id, 'UTF8')), 'hex')
        """,
        prefix=f"{PROVIDER_NAME}|{DATASET_KEY_BULK}|license_place|",
    )
    return {str(entity_id): str(feature_id) for entity_id, feature_id in rows}


async def _contents(dsn: str) -> list[tuple[Any, ...]]:
    """장소와 필드 값. 식별값이 바뀌어도 한 글자도 달라지면 안 된다."""
    return await _rows(
        dsn,
        """
        SELECT 'feature', feature_id::text, to_jsonb(feature)::text
          FROM feature.features AS feature
        UNION ALL
        SELECT 'value', feature_id::text,
               (to_jsonb(value) - 'source_entity_key')::text
          FROM feature.feature_base_field_values AS value
        UNION ALL
        SELECT 'record', source_record_key, raw_payload_hash || raw_data::text
          FROM provider_sync.source_records
        ORDER BY 1, 2, 3
        """,
    )


async def _guards(dsn: str) -> list[tuple[Any, ...]]:
    """trigger의 켜짐 방식과 색인 이름. 옮기는 동안 바꾼 것이 남으면 안 된다."""
    return await _rows(
        dsn,
        """
        SELECT tgrelid::regclass::text, tgname::text, tgenabled::text FROM pg_trigger
         WHERE NOT tgisinternal
        UNION ALL
        SELECT schemaname, indexname, '' FROM pg_indexes
         WHERE schemaname IN ('feature', 'ops', 'provider_sync')
           AND tablename NOT IN ('source_identity_moves', 'source_identity_distinctions')
        ORDER BY 1, 2, 3
        """,
    )


async def _child_keys(dsn: str) -> set[tuple[str, str]]:
    union = " UNION ALL ".join(
        f"SELECT '{table}' AS name, source_entity_key FROM {table}" for table in _CHILD_TABLES
    )
    rows = await _rows(
        dsn,
        f"SELECT DISTINCT name, source_entity_id FROM ({union}) AS child "
        "JOIN provider_sync.source_entities USING (source_entity_key) "
        "WHERE source_entity_id LIKE 'golf%'",
    )
    return {(str(name), str(entity_id)) for name, entity_id in rows}


async def _migrate(action: Any, config: Config, target: str) -> None:
    with alembic_schema_owner_role():
        await asyncio.to_thread(action, config, target)


async def _load_with_old_identities(
    config: Config, dsn: str, records: list[_Record], monkeypatch: pytest.MonkeyPatch
) -> None:
    """485로 내린 뒤 기관 코드가 없던 때의 식별값으로 적재한다."""
    await _migrate(command.downgrade, config, _BEFORE)
    with monkeypatch.context() as patch:
        patch.setattr(mois, "NATIONALLY_UNIQUE_MNG_NO_SLUGS", mois.PROMOTED_SERVICE_SLUGS)
        await _load(dsn, records)


async def _preflight(dsn: str) -> list[int]:
    """런북의 "486이 멈추는 경우" 조회를 그대로 돌린다."""
    runbook = Path(__file__).parents[2] / "docs/runbooks/mois-authority-identity.md"
    after_marker = runbook.read_text(encoding="utf-8").split("<!-- preflight-486:", 1)[1]
    sql = after_marker.split("```sql", 1)[1].split("```", 1)[0]
    engine = create_async_engine(dsn)
    try:
        async with engine.connect() as connection:
            await connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            result = await connection.exec_driver_sql(sql)
            return [int(count) for _item, count in result.all()]
    finally:
        await engine.dispose()


def _finding_key(entity_id: str) -> str:
    return make_integrity_finding_key(
        provider=PROVIDER_NAME,
        dataset_key=DATASET_KEY_BULK,
        source_entity_type="license_place",
        source_entity_id=entity_id,
        violation_type="mois_reverse_geocode_unresolvable",
    )


async def test_upgrade_keeps_every_place_and_downgrade_brings_the_old_identity_back(
    application_300_config: tuple[Config, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config, dsn = application_300_config
    await _load_with_old_identities(config, dsn, _LOADED, monkeypatch)
    old_places = await _places(dsn)
    assert set(old_places) == {"golf_courses::A-1", "yacht_marinas::A-1", "bakeries::3000000-101"}
    async with _session(dsn) as session:
        await session.execute(text("SET LOCAL session_replication_role = replica"))
        await session.execute(
            text(
                """
                CREATE TEMP TABLE golf ON COMMIT DROP AS
                SELECT link.feature_id, entity.provider_dataset_id,
                       entity.source_entity_key AS entity_key,
                       head.current_source_record_key AS record_key
                  FROM provider_sync.source_entities AS entity
                  JOIN provider_sync.source_links AS link USING (source_entity_key)
                  JOIN provider_sync.source_entity_heads AS head USING (source_entity_key)
                 WHERE entity.source_entity_id = 'golf_courses::A-1'
                """
            )
        )
        for statement in _SEED_CHILDREN:
            await session.execute(text(statement))
        await session.execute(
            text(
                """
                INSERT INTO ops.data_integrity_violations (provider_dataset_id, violation_type,
                    severity, message, status, payload)
                SELECT provider_dataset_id, 'mois_reverse_geocode_unresolvable', 'info', 'm',
                       status, jsonb_build_object('dedupe_key', CAST(:key AS text),
                                          'source_entity_id', 'golf_courses::A-1')
                  FROM golf, unnest(ARRAY['open', 'resolved']) AS status
                """
            ),
            {"key": _finding_key("golf_courses::A-1")},
        )
    contents = await _contents(dsn)
    guards = await _guards(dsn)
    assert await _preflight(dsn) == [2, 0, 0, 0, 0]

    # 뒤 migration이 표를 더하므로 trigger와 색인은 486까지만 올린 자리에서 견준다.
    await _migrate(command.upgrade, config, _MOVED)
    assert await _guards(dsn) == guards
    await _migrate(command.upgrade, config, "head")

    assert await _preflight(dsn) == [0, 0, 0, 0, 0]
    golf_id = "golf_courses::3000000::A-1"
    moved = {
        golf_id: old_places["golf_courses::A-1"],
        "yacht_marinas::3010000::A-1": old_places["yacht_marinas::A-1"],
        "bakeries::3000000-101": old_places["bakeries::3000000-101"],
    }
    assert await _places(dsn) == moved
    assert await _contents(dsn) == contents
    assert await _child_keys(dsn) == {(table, golf_id) for table in _CHILD_TABLES}
    findings = await _rows(
        dsn,
        "SELECT status, payload ->> 'dedupe_key', payload ->> 'source_entity_id' "
        "FROM ops.data_integrity_violations WHERE violation_type LIKE 'mois_reverse%' ORDER BY 1",
    )
    assert findings == [
        ("open", _finding_key(golf_id), golf_id),
        ("resolved", _finding_key("golf_courses::A-1"), "golf_courses::A-1"),
    ]
    # 다음 적재가 그대로인 행으로 본다. 다시 변환하지 않는다.
    async with _session(dsn) as session:
        assert await find_unchanged_active_source_entities(
            session,
            provider=PROVIDER_NAME,
            dataset_key=DATASET_KEY_BULK,
            source_entity_type="license_place",
            payload_hashes={
                mois.license_source_entity_id(r): mois.license_record_payload_hash(r)
                for r in _LOADED
            },
        ) == frozenset(moved)

    # 덮여서 빠졌던 다른 기관의 장소가 새로 생기고, 있던 장소는 같은 번호로 갱신된다.
    other = replace(_GOLF, opn_authority_code="3020000", place_name="사아 골프장")
    await _load(dsn, [replace(_GOLF, telno="000-0000"), other])
    loaded = await _places(dsn)
    new_place = loaded.pop("golf_courses::3020000::A-1")
    assert loaded == moved
    assert new_place not in moved.values()

    # 적재를 시작한 뒤 내려도 옮긴 장소는 번호와 갱신된 내용을 지킨다. 새 장소는 남는다.
    contents = await _contents(dsn)
    await _migrate(command.downgrade, config, _BEFORE)
    assert await _places(dsn) == {**old_places, "golf_courses::3020000::A-1": new_place}
    assert await _contents(dsn) == contents
    assert await _guards(dsn) == guards

    await _migrate(command.upgrade, config, "head")
    assert await _places(dsn) == {**moved, "golf_courses::3020000::A-1": new_place}
    assert await _contents(dsn) == contents


async def test_upgrade_stops_without_changes_when_the_move_is_not_safe(
    application_300_config: tuple[Config, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config, dsn = application_300_config
    nameless = replace(_YACHT, opn_authority_code=None)
    await _load_with_old_identities(config, dsn, [_GOLF, nameless], monkeypatch)
    before = (await _places(dsn), await _contents(dsn), await _guards(dsn))

    async def refused(message: str) -> None:
        with pytest.raises(Exception, match=message):
            await _migrate(command.upgrade, config, "head")
        assert (await _places(dsn), await _contents(dsn), await _guards(dsn)) == before
        assert await _rows(dsn, "SELECT version_num FROM public.alembic_version") == [(_BEFORE,)]

    # 기관 코드가 없는 행
    assert await _preflight(dsn) == [2, 0, 1, 0, 0]
    await refused("1 license rows have no authority code")

    # 옛 코드로 되돌린 동안 다시 적재해, 새 식별값을 이미 다른 장소가 쓰고 있다.
    with monkeypatch.context() as patch:
        patch.setattr(mois, "NATIONALLY_UNIQUE_MNG_NO_SLUGS", mois.PROMOTED_SERVICE_SLUGS)
        await _load(dsn, [_YACHT])
    await _load(dsn, [_GOLF])
    before = (await _places(dsn), await _contents(dsn), await _guards(dsn))
    assert await _preflight(dsn) == [2, 0, 0, 1, 0]
    await refused("target source identity is already in use")

    # 원천 항목 없이 남은 식별값과 끝나지 않은 작업
    async with _session(dsn) as session:
        await session.execute(text("SET LOCAL session_replication_role = replica"))
        await session.execute(
            text(
                "UPDATE provider_sync.source_entities SET source_entity_id = 'golf_courses::1::A-1'"
                " WHERE source_entity_id = 'golf_courses::A-1'"
            )
        )
    async with _session(dsn) as session:
        # 이 DB의 dataset은 꺼져 있어 보통 연결로는 작업에 붙일 수 없다.
        await session.execute(text("SET LOCAL session_replication_role = replica"))
        job_id = await session.scalar(
            text(
                "INSERT INTO ops.import_jobs (job_id, root_id, root_kind, kind, status)"
                " SELECT id, id, 'import_job', 'mois', 'queued' FROM gen_random_uuid() AS id"
                " RETURNING job_id"
            )
        )
        await session.execute(
            text(
                """
                INSERT INTO ops.import_job_datasets
                    (job_id, provider_dataset_id, sync_scope, operation_key)
                SELECT CAST(:job_id AS uuid), provider_dataset_id, 'a', 'b'
                  FROM provider_sync.provider_datasets
                 WHERE provider = :provider AND dataset_key = :dataset_key
                """
            ),
            {"job_id": job_id, "provider": PROVIDER_NAME, "dataset_key": DATASET_KEY_BULK},
        )
    assert await _preflight(dsn) == [1, 1, 0, 0, 1]
    before = (await _places(dsn), await _contents(dsn), await _guards(dsn))
    await refused("unfinished MOIS license job")


async def test_moved_places_can_be_loaded_again_with_the_same_content(
    application_300_config: tuple[Config, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """옮긴 행의 원천 key는 옛 식별값으로 만든 것이다. 적재는 새로 계산한 key를 쓰면 안 된다."""
    config, dsn = application_300_config
    golf = replace(_GOLF, lon=128.5, lat=36.1)
    await _load_with_old_identities(config, dsn, [golf], monkeypatch)
    await _migrate(command.upgrade, config, "head")
    before = await _places(dsn)
    assert set(before) == {"golf_courses::3000000::A-1"}

    # 내용은 그대로이고 geo 자료만 새로 바뀌었다.
    await _load(dsn, [golf], at=24, geo_token="dd1-" + "1" * 32)
    # 내용이 바뀌었다가 옮기기 전의 내용으로 돌아왔다.
    await _load(dsn, [replace(golf, telno="000-0000")], at=25)
    await _load(dsn, [golf], at=26)

    assert await _places(dsn) == before
    assert await _rows(dsn, "SELECT count(*) FROM provider_sync.source_records") == [(2,)]


def _source_db(path: Path, rows: list[_Record]) -> Path:
    path.unlink(missing_ok=True)
    columns = (
        "service_slug", "opn_authority_code", "mng_no", "place_name", "license_date",
        "road_address", "lot_address", "is_open", "source_modified_at",
    )  # fmt: skip
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(f"CREATE TABLE mois_place_master ({', '.join(columns)})")
        connection.executemany(
            f"INSERT INTO mois_place_master VALUES ({', '.join('?' * len(columns))})",
            [
                (
                    r.service_slug, r.opn_authority_code or "", r.mng_no, r.place_name,
                    r.license_date.isoformat() if r.license_date else None,
                    r.road_address, r.lot_address, r.is_open, None,
                )  # fmt: skip
                for r in rows
            ],
        )
    return path


async def _cli(dsn: str, *arguments: str) -> int:
    args = build_parser().parse_args(["--dsn", dsn, "mois-authority-changes", *arguments])
    return int(await args.func(args))


async def test_a_reorganized_authority_is_found_and_moved_without_a_new_place(
    application_300_config: tuple[Config, str],  # noqa: F811
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config, dsn = application_300_config
    closed_down = replace(_GOLF, mng_no="A-2", place_name="자차 골프장")
    twin = replace(_GOLF, mng_no="A-3", place_name="카타 골프장")
    await _load(dsn, [*_LOADED, closed_down, twin])
    before = await _places(dsn)
    contents = await _contents(dsn)

    renumbered = replace(_GOLF, opn_authority_code="3990000", place_name="가나골프장")
    source = _source_db(
        tmp_path / "source.sqlite",
        [
            renumbered,
            _YACHT,
            _BAKERY,
            # 같은 번호를 쓰는 다른 기관의 장소는 바뀐 것이 아니다.
            replace(_GOLF, opn_authority_code="3020000", place_name="사아 골프장"),
            # 후보가 둘이면 스스로 고르지 않는다.
            replace(twin, opn_authority_code="3980000"),
            replace(twin, opn_authority_code="3990000"),
            # 기관 코드가 빈 행은 견줄 수 없다.
            replace(_GOLF, opn_authority_code=None),
        ],
    )
    keys = list(read_license_row_keys(source, mois.PROMOTED_SERVICE_SLUGS))
    assert LicenseRowKey("yacht_marinas", "3010000", "A-1", "다라 마리나") in keys
    assert "bakeries" not in {key.service_slug for key in keys}
    assert all(key.authority_code for key in keys)
    async with _session(dsn) as session:
        found = await find_authority_changes(session, keys)
        assert not await find_authority_changes(session, [])
    assert found == AuthorityChanges(
        changes=(AuthorityChange("golf_courses::3000000::A-1", "golf_courses::3990000::A-1"),),
        ambiguous=(
            AuthorityChange("golf_courses::3000000::A-3", "golf_courses::3980000::A-3"),
            AuthorityChange("golf_courses::3000000::A-3", "golf_courses::3990000::A-3"),
        ),
        superseded=frozenset({"golf_courses::3980000::A-3"}),
    )
    assert found.held == {
        "golf_courses::3990000::A-1", "golf_courses::3980000::A-3", "golf_courses::3990000::A-3"
    }  # fmt: skip
    assert found.counts_by_slug() == {"golf_courses": 2}

    # 기본은 읽기만 한다.
    assert await _cli(dsn, str(source)) == 0
    printed = capsys.readouterr().out
    assert "golf_courses::3000000::A-1\tgolf_courses::3990000::A-1\t가나골프장\t" in printed
    assert printed.count(str(_GOLF.road_address)) == 7
    assert await _places(dsn) == before
    for pair in ("golf_courses::3000000::A-3", "golf_courses::3000000::A-3=golf_courses::1::A-9"):
        assert await _cli(dsn, str(source), "--pair", pair, "--apply") == 2
    # 옛 식별값을 잘못 적으면 기록하지 않는다.
    typo = "golf_courses::3000009::A-3=golf_courses::3990000::A-3"
    assert await _cli(dsn, str(source), "--distinct", typo, "--apply") == 2
    missing = "golf_courses::3000000::A-3=golf_courses::3970000::A-3"
    assert await _cli(dsn, str(source), "--pair", missing, "--apply") == 2
    assert await _cli(dsn, str(tmp_path / "none.sqlite")) == 2
    assert await _places(dsn) == before

    # 다른 업체라고 확인한 짝은 기록하기 전에는 다음에 또 묻는다.
    apart = "golf_courses::3000000::A-3=golf_courses::3990000::A-3"
    assert await _cli(dsn, str(source), "--distinct", apart) == 0
    assert "직접 정해야 함" not in capsys.readouterr().out
    async with _session(dsn) as session:
        assert await find_authority_changes(session, keys) == found

    assert await _cli(dsn, str(source), "--distinct", apart, "--apply") == 0
    after = dict(before)
    after["golf_courses::3990000::A-1"] = after.pop("golf_courses::3000000::A-1")
    after["golf_courses::3980000::A-3"] = after.pop("golf_courses::3000000::A-3")
    assert await _places(dsn) == after
    assert await _contents(dsn) == contents
    async with _session(dsn) as session:
        assert not await find_authority_changes(session, keys)

    # 이어지는 적재는 새 장소를 만들지 않고 옮긴 장소를 갱신한다.
    await _load(dsn, [renumbered])
    assert await _places(dsn) == after

    # 확인해 둔 짝은 옮긴 뒤의 식별값으로도 남는다.
    assert await _rows(
        dsn,
        "SELECT source_entity_id, other_source_entity_id "
        "FROM provider_sync.source_identity_distinctions ORDER BY 1",
    ) == [
        ("golf_courses::3000000::A-3", "golf_courses::3990000::A-3"),
        ("golf_courses::3980000::A-3", "golf_courses::3990000::A-3"),
    ]

    # 486을 내리면 기관 이동도 함께 되돌아간다.
    await _migrate(command.downgrade, config, _BEFORE)
    assert await _places(dsn) == before


def _snapshot_file(path: Path, records: list[_Record]) -> str:
    lines = [json.dumps(asdict(record), ensure_ascii=False, default=str) for record in records]
    path.write_text("\n".join(lines), encoding="utf-8")
    return str(path)


async def _import(dsn: str, *arguments: str) -> int:
    args = build_parser().parse_args(["--dsn", dsn, "import", "mois", *arguments])
    return int(await args.func(args))


async def test_import_does_not_start_while_an_authority_change_is_open(
    application_300_config: tuple[Config, str],  # noqa: F811
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _config, dsn = application_300_config
    path = tmp_path / "snapshot.ndjson"
    assert await _import(dsn, _snapshot_file(path, _LOADED)) == 0
    before = await _places(dsn)
    moved = replace(_GOLF, opn_authority_code="3990000")
    nameless = replace(_GOLF, mng_no="A-9", opn_authority_code=" ")

    capsys.readouterr()
    assert await _import(dsn, _snapshot_file(path, [moved, _YACHT, _BAKERY])) == 2
    assert "golf_courses::3000000::A-1\tgolf_courses::3990000::A-1" in capsys.readouterr().out
    # bulk는 파일에 없는 장소를 내린다. 구분하지 못한 행이 있으면 시작하지 않는다.
    assert await _import(dsn, _snapshot_file(path, [*_LOADED, nameless])) == 2
    assert await _places(dsn) == before

    # 증분은 그 행만 건너뛴다.
    changed = replace(_YACHT, telno="000-0000")
    arguments = ("--mode", "incremental", "--cursor", "20261224")
    assert await _import(dsn, _snapshot_file(path, [changed, nameless]), *arguments) == 0
    assert "빈 행 1개" in capsys.readouterr().err
    assert await _places(dsn) == before
