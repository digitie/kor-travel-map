"""원천 entity의 철회 상태를 영속한다 — ``provider_sync.source_entities.withdrawn_at``·``withdrawal_reason``.

Revision ID: 461_source_entity_withdrawal
Revises: 460_visitor_info_provider_owned

왜 필요한가(T-HIKE-COURSE-FOLLOWUP b, #1575 적대 리뷰). provider 은퇴 SQL은 "이번 철회 대상 밖의
primary가 남은 Feature(병합 master)는 내리지 않는다"(ADR-121 결정 4)를 지킨다. 그런데 "primary
연결이 있다"는 "그 원천이 아직 Feature를 주장한다"가 아니다 — 연결은 은퇴해도 남고, 원천 entity에는
철회 표시가 없었다. 그래서 철회가 **시차를 두고** 오면(재인허가 병합 master의 옛 인허가가 먼저
폐업하고 새 인허가가 나중에 폐업, 다른 dataset 두 원천이 차례로 tombstone·부재, MOIS bulk가 chunk마다
철회) 먼저 철회된 연결이 나중 철회를 막아 master가 영구히 남았다.

무엇을 하는가. entity마다 "마지막으로 철회된 시각과 사유"를 둔다. 모든 provider 철회 경로
(``retire_features_by_source_entity_ids``·``retire_features_absent_from_snapshot``·
``retire_features_withdrawn_by_provider`` — 폐업·tombstone·승격 제외·코스 대체·snapshot 부재)가
대상 entity에 기록하고, 원천에 다시 나타나면(적재의 entity upsert·재관측 — 철회보다 늦은 관측일
때만, 부재 철회는 snapshot에 다시 있으면) 지운다. 보호 판정은 "활성 dataset의 철회되지 않은 다른
primary"만 센다.

- ``withdrawn_at timestamptz``·``withdrawal_reason text`` — 둘 다 NULL이거나 둘 다 값(``ck_source_entities_withdrawal_shape``).
- 사유는 닫힌 집합(``ck_source_entities_withdrawal_reason``): ``provider_tombstone``·
  ``provider_withdrawn``·``provider_superseded``·``provider_snapshot_absent``.
- 기존 행은 NULL — 이 revision 이전의 철회는 기록이 없다. 이미 시차로 남은 master는 다음 철회(또는
  부재 snapshot)가 그 원천을 다시 철회할 때 함께 정리된다.

잠금·시간. 열 둘(기본값 없음 — 표를 다시 쓰지 않는다)과 CHECK 둘을 더한다. alembic env가 upgrade
전체를 **한 transaction**으로 돌리므로 ``ALTER TABLE``이 잡은 ``ACCESS EXCLUSIVE``는 commit까지
유지된다 — 그 사이 ``VALIDATE``가 표를 한 번 훑는 동안(새 열이 전부 NULL이라 검사는 가볍다) 읽기·
쓰기 모두 기다린다. 그래서 잠금 대기는 ``lock_timeout`` 5초로 묶고(진행 중인 적재가 있으면 실패하고
통째로 되돌아간다 — 다시 돌린다), 전체는 ``statement_timeout`` 300초 상한이다. ``NOT VALID``→
``VALIDATE`` 분리는 이 transaction 안에서 잠금 이득이 없지만 두 단계를 나눠 둬 나중에 표가 커졌을 때
같은 문장을 별도 revision으로 옮기기 쉽게 한다.

runtime 권한은 새로 줄 것이 없다 — ``provider_sync``는 표 단위 DML 권한이라 새 열도 같다
(``runtime_privileges._ORDINARY_SCHEMA_PRIVILEGES``).

마지막 문장은 ``SET ROLE ktm_feature_schema_owner``다. forward-only.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from sqlalchemy import text

from alembic import op

revision: str = "461_source_entity_withdrawal"
down_revision: str | Sequence[str] | None = "460_visitor_info_provider_owned"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA_OWNER: Final[str] = "ktm_feature_schema_owner"

#: 철회 사유 — ``feature_repo``의 철회 경로가 쓰는 값과 같다.
WITHDRAWAL_REASONS: Final[tuple[str, ...]] = (
    "provider_tombstone",
    "provider_withdrawn",
    "provider_superseded",
    "provider_snapshot_absent",
)

_ADD_COLUMNS_SQL: Final[str] = """
ALTER TABLE provider_sync.source_entities
    ADD COLUMN withdrawn_at timestamp with time zone,
    ADD COLUMN withdrawal_reason text,
    ADD CONSTRAINT ck_source_entities_withdrawal_shape
        CHECK ((withdrawn_at IS NULL) = (withdrawal_reason IS NULL)) NOT VALID,
    ADD CONSTRAINT ck_source_entities_withdrawal_reason
        CHECK (withdrawal_reason IN ({reasons})) NOT VALID
""".format(reasons=", ".join(f"'{reason}'" for reason in WITHDRAWAL_REASONS))

_VALIDATE_SQL: Final[tuple[str, ...]] = (
    "ALTER TABLE provider_sync.source_entities "
    "VALIDATE CONSTRAINT ck_source_entities_withdrawal_shape",
    "ALTER TABLE provider_sync.source_entities "
    "VALIDATE CONSTRAINT ck_source_entities_withdrawal_reason",
)

_RECEIPT_HEAD_CHECK_SQL: Final[str] = """
ALTER TABLE ops.application_schema_operation_receipts
    DROP CONSTRAINT ck_application_schema_operation_receipts_head,
    ADD CONSTRAINT ck_application_schema_operation_receipts_head CHECK(destination_head IN (
        '300',
        '301_m03_import_children',
        '302_m03_child_issuance',
        '303_m05_payload_hash_domain',
        '304_m05_detector_manuals',
        '305_m05_relitigation_fence',
        '306_m02_manual_feature_purge',
        '307_m02_truncate_fence',
        '308_t39_provider_identities',
        '309_t39_feature_id_rekey',
        '310_seoul_source_move',
        '311_seal_member_digest',
        '312_route_geometry_sidecar',
        '313_single_service_role',
        '400',
        '401_retire_map_kma_refresh',
        '402_remove_map_weather_data',
        '403_drop_kma_notice_lineage',
        '404_transport_provider_identity',
        '405_mois_freshness_sla',
        '406_feature_write_gate',
        '407_feature_geocode_stamps',
        '408_kor_travel_geo_releases',
        '409_geo_release_item_reasons',
        '410_provider_field_shadow',
        '411_scoped_feature_write_kernel',
        '412_provider_scalar_projection',
        '413_legacy_sql_protocol_entry',
        '414_manual_dedup_protocol',
        '415_state_lifecycle_protocol',
        '416_field_override_protocol',
        '417_protocol_ex_reentry',
        '418_creation_protocol',
        '419_retire_pg_transport_values',
        '420_exclusive_provider_refresh',
        '421_stamp_writer_boundary',
        '422_heritage_evidence_reader',
        '423_exclusive_context_select',
        '424_tracking_protocol_prefix',
        '425_provider_base_update_first',
        '426_provider_patch_protocol',
        '427_transport_airport_reader',
        '428_bounded_curation_capture',
        '429_strict_sh_data_guards',
        '430_provider_snapshot_recovery',
        '431_transport_rest_reader',
        '432_rest_snapshot_atomic',
        '433_snapshot_ready_plan_reset',
        '434_protocol_entry_narrowing',
        '435_retire_sh_snapshot_path',
        '436_feature_search_aliases',
        '437_feature_command_fingerprints',
        '438_transport_reference_places',
        '439_traditional_market_dataset',
        '441_tourapi_attraction_dataset',
        '442_mois_brand_search_aliases',
        '444_trip_search_aliases',
        '446_mcst_place_attributes',
        '447_admin_search_trgm_indexes',
        '448_mcst_theme_transition',
        '449_tourapi_festivals_primary',
        '450_incheon_airport_search_alias',
        '451_feature_search_prominence',
        '452_lotte_hotel_search_alias',
        '453_features_autovacuum',
        '454_route_cluster_markers',
        '455_feature_cluster_points',
        '456_feature_update_retry',
        '457_event_clock_slots',
        '458_live_topic_commit_bump',
        '459_feature_primary_sources',
        '460_visitor_info_provider_owned',
        '461_source_entity_withdrawal'
    ))
"""

_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    _ADD_COLUMNS_SQL,
    *_VALIDATE_SQL,
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)
#: 열 추가(``ACCESS EXCLUSIVE``, catalog만) — 진행 중인 적재를 이만큼만 기다린다.
_ALTER_LOCK_TIMEOUT_MS: Final[int] = 5000
_LOCK_TIMEOUT_MS: Final[int] = 1000
_STATEMENT_TIMEOUT_CAP_MS: Final[int] = 300000


def upgrade() -> None:
    """철회 열·제약을 더하고 receipt head CHECK에 461을 더한다."""
    bind = op.get_bind()
    settings = {
        str(name): str(value)
        for name, value in bind.execute(
            text(
                "SELECT name,setting FROM pg_settings "
                "WHERE name IN ('lock_timeout','statement_timeout')"
            )
        ).all()
    }

    def cap(name: str, limit: int) -> None:
        prior = int(settings[name])
        bind.execute(
            text("SELECT set_config(:name,:value,true)"),
            {"name": name, "value": str(min(prior, limit) if prior else limit)},
        )

    cap("statement_timeout", _STATEMENT_TIMEOUT_CAP_MS)
    for statement in _UPGRADE_STATEMENTS:
        cap(
            "lock_timeout",
            _ALTER_LOCK_TIMEOUT_MS if statement == _ADD_COLUMNS_SQL else _LOCK_TIMEOUT_MS,
        )
        bind.execute(text(statement))
    for name, value in settings.items():
        bind.execute(text("SELECT set_config(:name,:value,true)"), {"name": name, "value": value})
    bind.execute(text("SET ROLE " + _SCHEMA_OWNER))


def downgrade() -> None:
    """되돌리지 않는다 — 열은 forward revision으로만 걷는다."""
    raise RuntimeError(
        "461_source_entity_withdrawal is forward-only: 열은 forward revision으로만 걷는다."
    )
