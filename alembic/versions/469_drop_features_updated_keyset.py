"""``feature.features``의 공개 부분 색인 ``idx_features_updated_keyset``을 지운다 — T-READ-07.

Revision ID: 469_drop_features_updated_keyset
Revises: 468_dedup_review_rescore

왜 지우는가(읽기 성능 계획 T-READ-07, 보고서 ``docs/reports/2026-12-04-read07-second-snapshot.md``).
prod 두 스냅샷(2026-11-18 23:02Z → 2026-12-03 23:45Z, 15.0일, 읽기 전용) 사이에 이 색인의 탐색은
10회였고 ``last_idx_scan``이 2026-11-19 01:41Z다 — 그 뒤 14.9일 동안 0회다. 크기는 82 MB이고
적재(15일 동안 live 행 +16.8만·갱신 31.0만)마다 항목이 하나씩 더 생긴다.

같은 열·같은 순서의 **비부분** 색인 ``idx_features_admin_updated_keyset``
``(updated_at DESC, feature_id DESC)``이 있다(0098). 이 부분 색인을 탈 수 있는 질의는 모두 그
색인으로도 같은 순서로 걸을 수 있다 — 공개 3축 술어는 행마다 거르는 filter가 된다. prod
2026-12-04 실측(보고서 §4.1): 표 전체 공개 86.7%, ``updated_at`` 최신 51·500행은 100%·5천행 95.2%·
20만 행 98.4% 공개라 첫 page가 거르는 행은 0이다. 관리자 목록(공개 3축 + ``sort=updated_at``) 첫
page가 이 색인으로 5.1~5.3 ms(지금 partial 5.0~5.2 ms). 읽는 경로(보고서 §4):

- 관리자 목록 ``sort=updated_at``에 공개 3축을 모두 넣은 조합(``admin_feature_repo``) — 3축을
  비우면 원래 admin 색인을 탄다.
- dedup refresh 목록(``dedup_refresh_repo._LIST_DEDUP_FEATURES_TEMPLATE``) — dataset join으로
  좁힌 뒤 ``updated_at DESC`` 정렬.
- 공개 해수욕장 목록(``public_views_repo._PUBLIC_BEACH_LIST_SQL``) — beach subtype join이 먼저
  좁힌다.
- nearby ``sort=last_updated_at`` — 후보를 GiST 반경으로 모은 뒤 정렬한다(keyset 색인 순서
  scan이 아니다).

HOT은 이 revision으로 되살아나지 않는다. ``feature.features``의 모든 UPDATE 경로가
``updated_at = clock_timestamp()``를 쓰고 ``updated_at``은 ``idx_features_admin_updated_keyset``
(남는다, 같은 창 탐색 64회)에 있다 — HOT 조건(색인 열 불변)이 구조적으로 성립하지 않는다.
그래서 계획의 fillfactor 90도 넣지 않는다(빈 자리는 HOT 없이는 같은 page 비-HOT 갱신에만
쓰이고 표만 약 10% 키운다).

모양 확인. 지우기 전에 같은 transaction에서 확인한다 — 다르면 아무것도 바꾸지 않고 실패한다.

- 지울 색인이 ``feature.features``의 btree ``(updated_at DESC, feature_id DESC)``이고 술어가 있다.
- 대체 색인 ``idx_features_admin_updated_keyset``이 같은 표의 btree ``(updated_at DESC, feature_id
  DESC)``이고 술어가 없으며 valid·ready다.

잠금. ``DROP INDEX``는 표에 ``ACCESS EXCLUSIVE``를 잡는다 — 그 동안 읽기도 기다린다. 지우는 일
자체는 catalog와 파일 unlink라 즉시 끝나지만 잠금은 commit까지 간다(이 transaction 끝은 receipt
CHECK 교체뿐이다). ``CONCURRENTLY``는 쓰지 않는다: 이 저장소 migration은 한 transaction이다
(0083·0085·447 선례, 통합 fixture가 바깥 transaction 안에서 돈다).

``lock_timeout``은 5초다(462·468과 같다). ``ACCESS EXCLUSIVE``는 autovacuum의
``SHARE UPDATE EXCLUSIVE``와 충돌한다. PostgreSQL은 일반 autovacuum이 잠금 요청을 막고 있으면
기다리는 쪽의 교착 검사(``deadlock_timeout``, 운영 1000 ms) 때 그 autovacuum을 취소한다.
``lock_timeout``이 1초면 그 검사와 같은 시각에 끝나 autovacuum 하나에도 migration이 실패할 수
있다 — 실패하면 rebuild가 실패해 옛 컨테이너로 되돌아가고, Map·PinVi가 멈췄던 약 40분짜리
회전을 새 tag로 다시 해야 한다. 5초면 검사가 먼저 돈다. 운영 migration은 Manager가 Map
API·UI·code-server·PinVi를 멈춘 뒤 one-shot으로 돌리므로 5초 동안 줄 뒤에서 막힐 앱 읽기는
없다. anti-wraparound vacuum과 사람·agent의 긴 transaction은 취소되지 않으므로 배포 전에
``pg_stat_activity``로 확인한다(보고서 §6). ``statement_timeout`` 30초.

한 transaction이다 — 같은 ``upgrade head``에 469와 함께 실린 다른 revision이 있으면 실패할 때 함께
되돌아간다.

마지막 문장은 ``SET ROLE ktm_feature_schema_owner``다(alembic_version UPDATE가 그 롤로 돈다 —
RESET ROLE 금지).

forward-only(``alembic/env.py``가 모든 downgrade를 거부한다). 되돌릴 일이 생기면 forward revision이
같은 정의로 다시 만든다 — 운영에서는 ``CREATE INDEX CONCURRENTLY``를 손으로 먼저 돌리고
(``docs/runbooks/invalid-index-recovery.md``) revision은 ``IF NOT EXISTS``로 확인만 한다.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from sqlalchemy import text

from alembic import op

revision: str = "469_drop_features_updated_keyset"
down_revision: str | Sequence[str] | None = "468_dedup_review_rescore"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA_OWNER: Final[str] = "ktm_feature_schema_owner"

#: 지우는 색인과 그 자리를 대신하는 색인(같은 키·같은 순서, 술어 없음).
DROPPED_INDEX: Final[str] = "idx_features_updated_keyset"
REPLACEMENT_INDEX: Final[str] = "idx_features_admin_updated_keyset"

#: 두 색인이 공유해야 하는 btree 키 정의(``pg_get_indexdef`` 출력의 ``USING`` 뒤).
_KEY_DEFINITION: Final[str] = "USING btree (updated_at DESC, feature_id DESC)"

_SHAPE_CHECK_SQL: Final[str] = f"""
DO $$
DECLARE
    v_dropped regclass := to_regclass('feature.{DROPPED_INDEX}');
    v_replacement regclass := to_regclass('feature.{REPLACEMENT_INDEX}');
    v_row record;
BEGIN
    IF v_dropped IS NULL THEN
        RAISE EXCEPTION '469: feature.{DROPPED_INDEX} is missing' USING ERRCODE = '55000';
    END IF;
    IF v_replacement IS NULL THEN
        RAISE EXCEPTION '469: feature.{REPLACEMENT_INDEX} is missing' USING ERRCODE = '55000';
    END IF;
    SELECT i.indrelid, i.indpred IS NOT NULL AS partial, i.indisvalid, i.indisready,
           pg_catalog.pg_get_indexdef(i.indexrelid) AS def
      INTO v_row
      FROM pg_catalog.pg_index AS i WHERE i.indexrelid = v_dropped;
    IF v_row.indrelid <> 'feature.features'::regclass
       OR NOT v_row.partial
       OR strpos(v_row.def, '{_KEY_DEFINITION}') = 0 THEN
        RAISE EXCEPTION '469: unexpected shape of {DROPPED_INDEX}: %', v_row.def
            USING ERRCODE = '55000';
    END IF;
    SELECT i.indrelid, i.indpred IS NOT NULL AS partial, i.indisvalid, i.indisready,
           pg_catalog.pg_get_indexdef(i.indexrelid) AS def
      INTO v_row
      FROM pg_catalog.pg_index AS i WHERE i.indexrelid = v_replacement;
    IF v_row.indrelid <> 'feature.features'::regclass
       OR v_row.partial
       OR NOT v_row.indisvalid
       OR NOT v_row.indisready
       OR strpos(v_row.def, '{_KEY_DEFINITION}') = 0 THEN
        RAISE EXCEPTION '469: replacement {REPLACEMENT_INDEX} is not a valid full index: %',
            v_row.def USING ERRCODE = '55000';
    END IF;
END
$$
"""

_DROP_INDEX_SQL: Final[str] = f"DROP INDEX feature.{DROPPED_INDEX}"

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
        '461_source_entity_withdrawal',
        '462_representative_base_writes',
        '463_place_wikipedia_matches',
        '464_park_village_datasets',
        '465_place_gallery_images',
        '466_tourapi_gocamping_dataset',
        '467_tourapi_durunubi_dataset',
        '468_dedup_review_rescore',
        '469_drop_features_updated_keyset'
    ))
"""

#: 실행 순서대로의 upgrade 문장. 창은 소유자 롤로 열고 같은 롤로 끝난다(468과 같다).
_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    _SHAPE_CHECK_SQL,
    _DROP_INDEX_SQL,
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)
#: 모든 잠금 대기 상한. 1초면 ``deadlock_timeout``(1초)의 autovacuum 취소와 같은 시각에 끝나 일반
#: autovacuum 하나에도 migration이 실패할 수 있다(모듈 docstring "잠금", 462·468과 같다).
_LOCK_TIMEOUT_MS: Final[int] = 5000
_STATEMENT_TIMEOUT_CAP_MS: Final[int] = 30000


def upgrade() -> None:
    """모양을 확인하고 공개 partial ``updated_at`` 색인을 지운 뒤 receipt CHECK에 469를 더한다."""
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
    cap("lock_timeout", _LOCK_TIMEOUT_MS)
    for statement in _UPGRADE_STATEMENTS:
        bind.execute(text(statement))
    for name, value in settings.items():
        bind.execute(text("SELECT set_config(:name,:value,true)"), {"name": name, "value": value})
    bind.execute(text("SET ROLE " + _SCHEMA_OWNER))


def downgrade() -> None:
    """되돌리지 않는다 — 색인은 forward revision으로만 다시 만든다."""
    raise RuntimeError(
        "469_drop_features_updated_keyset is forward-only: "
        "색인은 forward revision으로만 다시 만든다."
    )
