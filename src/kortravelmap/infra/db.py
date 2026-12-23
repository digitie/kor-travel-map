"""``kortravelmap.infra.db`` — SQLAlchemy 2 async engine + session factory.

라이브러리 자체는 engine instance를 만들지 않는다. 호출자(api / Dagster /
테스트)가 ``KorTravelMapSettings.pg_dsn``으로 engine을 만들고 client/repo에
주입한다 (ADR-003 함수 라이브러리 + ADR-004 raw SQL).

본 모듈은 두 헬퍼만 제공한다:

- ``make_async_engine(dsn)`` — DSN → ``AsyncEngine`` (asyncpg driver 강제).
- ``make_async_session_factory(engine)`` — ``AsyncEngine`` →
  ``async_sessionmaker[AsyncSession]``.
- ``make_connection_session_factory(connection)`` — 이미 잡은 ``AsyncConnection``
  하나에 묶인 ``async_sessionmaker[AsyncSession]`` (pool에서 두 번째 연결을 꺼내지 않음).

ADR 참조
--------
- ADR-002 — async-only API
- ADR-003 — 호출자는 engine을 주입
- ADR-004 — ORM 매핑만, 쿼리는 raw SQL ``text()``
- ADR-007·ADR-118 — PostgreSQL 18 + SQLAlchemy 2 async + asyncpg
- ADR-008 — extension은 ``x_extension`` schema 격리

Sprint 1 scope
--------------
본 PR(#21)은 engine/session factory + testcontainers conftest. ORM 모델
(``infra/models.py``)과 repository(``infra/feature_repo.py``)는 Sprint 2
첫 provider 적재 직전 PR.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, cast

from sqlalchemy import create_engine, make_url, text
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from kortravelmap.infra.application_schema_head import application_schema_head

if TYPE_CHECKING:
    from pydantic import SecretStr
    from sqlalchemy import Engine
    from sqlalchemy.pool import Pool

    from kortravelmap.settings import KorTravelMapSettings

__all__ = [
    "RuntimeDbPrivilegeBoundaryError",
    "assert_runtime_db_privilege_boundary",
    "make_async_engine",
    "make_sync_engine",
    "make_async_session_factory",
    "make_connection_session_factory",
    "normalize_async_dsn",
]


_ASYNCPG_PREFIX: str = "postgresql+asyncpg://"
"""SQLAlchemy 2 async DSN scheme — asyncpg driver 강제."""


class RuntimeDbPrivilegeBoundaryError(RuntimeError):
    """실제 runtime DB session이 ADR-090 권한 경계를 벗어났을 때의 기동 오류."""


#: ADR-098 provider wrapper. EXECUTE는 `ktm_feature_create_provider_executor`에만
#: 있다(`docker/postgres-role-bootstrap.sh`). ADR-100 이전에는 그 role이
#: `ktm_feature_dagster_runtime`에만 부여돼 provider 적재 identity 하나였지만,
#: LOGIN role 통합 이후 단일 `ktm_feature_service`가 이 procedure의 EXECUTE
#: 권한을 갖는다 — 다만 실제로 이 procedure를 호출하는 애플리케이션 코드는
#: 여전히 Dagster 경로뿐이다(ADR-100 §3, 호출 대상은 바뀌지 않음).
_PROVIDER_FEATURE_CREATE_PROCEDURE = (
    "feature.create_provider_feature_with_initial_state(jsonb,jsonb,text,text,text,jsonb)"
)
_GENERIC_FEATURE_CREATE_PROCEDURE = (
    "feature.create_feature_with_initial_state(jsonb,text,text,text,jsonb)"
)

_SHARED_RUNTIME_FEATURE_PROCEDURES = frozenset(
    {
        "feature.apply_provider_feature_field_patch(uuid,bigint,text,text,bigint,jsonb,jsonb)",
        "feature.author_feature_field_overrides(uuid,bigint,text,text,bigint,jsonb,jsonb)",
        # 462(ADR-133): 대표가 바뀐 Feature의 base 재투영 대기열 비우기.
        "feature.drain_feature_base_reprojection(integer)",
        "feature.author_lifecycle_override(uuid,text,text,boolean,text,text,bigint)",
        "feature.reactivate_admin_feature_state(uuid,bigint,text,text,bigint,text,text)",
        "feature.record_provider_field_candidates(uuid,bigint,text,text,bigint,text,boolean,jsonb,jsonb)",
        "feature.revoke_feature_field_overrides(uuid,bigint,text,text,bigint,text[])",
        "feature.revoke_lifecycle_override(uuid,text,bigint)",
        "feature.transition_admin_feature_state(uuid,text,text,text,bigint,text,text,text)",
        "feature.transition_feature_state(uuid,text,text,text,bigint,jsonb)",
    }
)

# ruff: noqa: E501 — 이 모듈은 `::regprocedure` 시그니처를 SQL 문자열 안에
# 담는다. 재키(T-VN-39)로 `text`가 `uuid`가 되면서 몇 줄이 100자를 넘는데,
# SQL 리터럴이라 파이썬 문자열 연결로 나눌 수 없다(나누면 SQL이 깨진다).

_MANUAL_FEATURE_CREATE_PROCEDURE = (
    "feature.create_admin_manual_feature_with_initial_state(jsonb,bigint)"
)
_MANUAL_FEATURE_PROVENANCE_FUNCTION = "feature.read_admin_manual_feature_provenance(uuid)"
_MANUAL_CURATION_FEATURE_CREATE_PROCEDURE = (
    "feature.create_manual_curation_item_with_feature_command(jsonb,jsonb,bigint)"
)
_FEATURE_REQUEST_SUBMIT_PROCEDURE = "feature.submit_feature_request(uuid,jsonb,bigint)"
_FEATURE_REQUEST_APPROVE_PROCEDURE = (
    "feature.approve_feature_request_with_initial_state(uuid,jsonb,bigint)"
)
_FEATURE_REQUEST_REJECT_PROCEDURE = "feature.reject_feature_request(uuid,text,bigint)"
_FEATURE_REQUEST_READ_FUNCTION = "feature.read_feature_request(uuid)"
_FEATURE_REQUEST_LIST_FUNCTION = "feature.list_feature_requests(text,integer)"
_M05_CANDIDATE_PROCEDURE = "feature.record_manual_provider_dedup_candidate(uuid,uuid,jsonb,jsonb)"
#: 카탈로그가 돌려주는 표기에는 공백이 없다. 여기에만 공백을 두면 같은 프로시저가
#: "빠졌다"와 "예상 밖이다" **양쪽**에 동시에 걸린다 — 2026-09-10 실측.
_M05_DECISION_PROCEDURE = (
    "feature.resolve_manual_provider_dedup_case_v2("
    "uuid,text,text,bigint,bigint,uuid,text,text,bigint)"
)
_M05_LEASE_PROCEDURE = "feature.lease_feature_reference_reconciliation_event_v2(text,uuid)"
#: 448(ADR-121 R4) MCST 전환 실행기의 M05 사건 writer.
_MCST_TRANSITION_EVENT_PROCEDURE = "feature.record_mcst_theme_transition_event(uuid)"
#: T-VN-39/ADR-098 claim 축 해석기. 파이썬 repo가 직접 부르므로 EXECUTE가 공유 그룹
#: `ktm_feature_runtime`에 있고, 따라서 두 런타임 로그인 모두 이것을 갖는다.
_PROVIDER_FEATURE_ID_RESOLVER_FUNCTION = (
    "feature.resolve_provider_feature_id(bigint,text,text)"
)
_M05_ACK_PROCEDURE = (
    "feature.ack_feature_reference_reconciliation_event_v2(text,uuid,uuid,bigint,text,text,bigint)"
)
_M05_SUBSCRIPTION_PROVISION_PROCEDURE = (
    "feature.provision_feature_reference_reconciliation_subscription(text,bigint,text,bigint)"
)
_M05_ACK_PREFLIGHT_FUNCTION = (
    "feature.preflight_feature_reference_reconciliation_ack_v2(text,uuid,text,text)"
)
_M05_CASE_READ_FUNCTION = "feature.read_manual_provider_dedup_case(uuid)"
_M05_CASE_LIST_FUNCTION = (
    "feature.list_manual_provider_dedup_cases(text,timestamp with time zone,uuid,integer)"
)
#: T-VN-M05-3 detector가 manual origin 대상을 여는 유일한 경로(migration 304).
#: dagster 허용목록이 종전 **빈 집합**이었으므로, 이 등록이 없으면 함수가
#: 배포되는 순간 모든 Dagster 프로세스가 기동 preflight에서 죽는다.
_M05_DETECTOR_MANUAL_LIST_FUNCTION = (
    "feature.list_manual_provider_dedup_detector_manuals(uuid,integer)"
)
#: provider 적재가 자기 transaction의 causal seal을 읽는 통로(0209, T-VN-CURATION-SEAL-ACL).
#: 적재는 `ktm_curation_provider_executor` 멤버십으로 이것을 받는다 — 그 executor에
#: 걸린 다른 grant는 전부 PROCEDURE라서, 이것이 그 경로로 오는 **첫 SECURITY DEFINER
#: 함수**다. 그래서 등록을 빠뜨리기 쉽고, 빠뜨리면 위 detector 함수와 똑같이
#: 배포되는 순간 모든 Dagster 프로세스가 기동 preflight에서 죽는다.
_PROVIDER_CURATION_SEAL_FUNCTION = (
    "feature.current_provider_curation_input_set(bigint)"
)

_ADMIN_CURATION_FEATURE_PROCEDURES = frozenset(
    {
        _MANUAL_CURATION_FEATURE_CREATE_PROCEDURE,
        "feature.apply_curation_import_items_command(jsonb,text,text,bigint,text)",
        # 302 — import 행별 manual child linkage 기록기 (admin executor 전용).
        (
            "ops.record_curation_import_manual_feature_child("
            "uuid,integer,text,text,bigint,uuid,uuid,uuid,uuid)"
        ),
        # 0222 — canonical collections lock. admin executor만(dedup review 라우터·ktmctl).
        "feature.merge_lock_curation_collections(uuid,uuid)",
        "feature.archive_curated_source_command(uuid,bigint,bigint,text,text)",
        "feature.archive_curated_source_rule_command(uuid,bigint,bigint,text,text)",
        "feature.archive_curated_theme_command(uuid,bigint,bigint,text,text)",
        "feature.archive_curation_collection_command(uuid,bigint,bigint,text)",
        "feature.archive_curation_item_command(uuid,uuid,bigint,bigint,text)",
        "feature.claim_curation_import_plan_command(uuid,text,bigint,text)",
        "feature.complete_curation_import_plan_command(uuid,bigint,uuid,jsonb,text)",
        (
            "feature.create_curated_source_command("
            "bigint,text,text,text,text,text,text,text,jsonb,bigint,text)"
        ),
        (
            "feature.create_curated_source_rule_command("
            "uuid,uuid,text,text,jsonb,jsonb,text,integer,boolean,jsonb,bigint,text)"
        ),
        "feature.create_curated_theme_command(text,text,text,text,text,jsonb,bigint,text)",
        (
            "feature.create_curation_collection_command("
            "text,uuid,uuid,text,text,text,text,text,jsonb,bigint,text)"
        ),
        (
            "feature.create_curation_import_plan_command("
            "uuid,text,text,text,jsonb,jsonb,jsonb,timestamp with time zone,bigint,text)"
        ),
        (
            "feature.create_curation_item_command("
            "uuid,uuid,text,text,text,text,text,text,integer,text,text,text,text,jsonb,bigint,text)"
        ),
        ("feature.materialize_theme_candidate_generation(uuid,text,uuid,uuid,bigint,text,jsonb)"),
        (
            "feature.patch_curated_source_command("
            "uuid,bigint,text,text,text,text,text,text,text,jsonb,bigint,text)"
        ),
        (
            "feature.patch_curated_source_rule_command("
            "uuid,bigint,text,text,jsonb,jsonb,text,integer,boolean,jsonb,bigint,text)"
        ),
        (
            "feature.patch_curated_theme_command("
            "uuid,bigint,text,text,text,text,text,jsonb,bigint,text)"
        ),
        (
            "feature.patch_curation_collection_command("
            "uuid,bigint,uuid,uuid,text,text,text,text,text,jsonb,bigint,text)"
        ),
        (
            "feature.patch_curation_item_command("
            "uuid,uuid,bigint,uuid,text,text,text,text,text,text,integer,"
            "text,text,text,text,jsonb,bigint,text)"
        ),
        (
            "feature.promote_theme_feature_candidate("
            "uuid,uuid,text,text,text,text,text,text,integer,text,text,text,"
            "bigint,bigint,bigint,bigint,text,text)"
        ),
        (
            "feature.reclassify_curation_quarantine_command("
            "uuid,bigint,text,uuid,bigint,uuid[],text,text,bigint,text)"
        ),
        "feature.reject_theme_feature_candidate(uuid,bigint,bigint,text,text)",
        (
            "feature.resolve_curation_import_collection_command("
            "text,uuid,uuid,text,text,bigint,text)"
        ),
        "feature.touch_curation_import_collection_command(uuid,bigint,text)",
    }
)

_PROVIDER_CURATION_FEATURE_PROCEDURES = frozenset(
    {
        "feature.finalize_provider_curation_root(uuid)",
        ("feature.seal_provider_curation_snapshot_receipt(uuid,bigint,text,text,bigint,text)"),
    }
)

_PROVIDER_OPERATION_PROCEDURES = frozenset(
    {
        (
            "ops.append_provider_feature_attempt_event_command("
            "text,bigint,text,text,integer,text,jsonb)"
        ),
        (
            "ops.ensure_provider_feature_operation_command("
            "text,text,text,jsonb,timestamp with time zone,timestamp with time zone,text)"
        ),
        (
            "ops.finish_provider_feature_membership_command("
            "uuid,bigint,text,text,boolean,timestamp with time zone)"
        ),
        (
            "ops.transition_provider_feature_operation_terminal_command("
            "uuid,text,text,text,text,timestamp with time zone,timestamp with time zone,boolean)"
        ),
    }
)

_ADMIN_CANCELLATION_SECURITY_DEFINER_FUNCTIONS = frozenset(
    {
        ("ops.fill_provider_cancellation_starts_command(uuid,text,timestamp with time zone)"),
        (
            "ops.transition_provider_cancellation_job_command("
            "uuid,uuid,text,text[],text,text,text,timestamp with time zone,"
            "timestamp with time zone,boolean,text,text[])"
        ),
    }
)

#: ADR-100: `ktm_feature_api_runtime`/`ktm_feature_dagster_runtime` LOGIN 두
#: role이 `ktm_feature_service` 하나로 통합됐다. 이 role은 두 옛 role이 각각
#: 갖던 procedure execute 권한의 **합집합**을 그대로 받는다(bootstrap 스크립트가
#: 양쪽 executor role 멤버십을 모두 부여) — 호출하는 애플리케이션 코드 자체는
#: 안 바뀌었으므로(API는 여전히 admin 계열만, Dagster는 여전히 provider 계열만
#: 실제로 호출) 이 allowlist는 "이 login이 가질 수 있는 것"이지 "실제로 쓰는
#: 것"이 아니다.
_EXPECTED_RUNTIME_APPLICATION_PROCEDURES = {
    "ktm_feature_service": (
        _SHARED_RUNTIME_FEATURE_PROCEDURES
        | frozenset(
            {
                _MANUAL_FEATURE_CREATE_PROCEDURE,
                _FEATURE_REQUEST_SUBMIT_PROCEDURE,
                _FEATURE_REQUEST_APPROVE_PROCEDURE,
                _FEATURE_REQUEST_REJECT_PROCEDURE,
                _M05_DECISION_PROCEDURE,
                _M05_LEASE_PROCEDURE,
                _M05_ACK_PROCEDURE,
                _MCST_TRANSITION_EVENT_PROCEDURE,
                _M05_SUBSCRIPTION_PROVISION_PROCEDURE,
                _GENERIC_FEATURE_CREATE_PROCEDURE,
                _PROVIDER_FEATURE_CREATE_PROCEDURE,
                _M05_CANDIDATE_PROCEDURE,
            }
        )
        | _ADMIN_CURATION_FEATURE_PROCEDURES
        | _PROVIDER_CURATION_FEATURE_PROCEDURES
        | _PROVIDER_OPERATION_PROCEDURES
    ),
}

_OPS_LEDGER_SECURITY_DEFINER_FUNCTIONS = frozenset(
    {
        "ops.emit_event(text,text,text,jsonb,text,text)",
        "ops.ops_event_advance_watermark(interval)",
        "ops.ops_event_delete_purged(integer)",
    }
)

_EXPECTED_RUNTIME_APPLICATION_SECURITY_DEFINER_FUNCTIONS = {
    "ktm_feature_service": (
        _ADMIN_CANCELLATION_SECURITY_DEFINER_FUNCTIONS
        | frozenset(
            {
                _MANUAL_FEATURE_PROVENANCE_FUNCTION,
                _FEATURE_REQUEST_READ_FUNCTION,
                _FEATURE_REQUEST_LIST_FUNCTION,
                _M05_ACK_PREFLIGHT_FUNCTION,
                _M05_CASE_READ_FUNCTION,
                _M05_CASE_LIST_FUNCTION,
                _PROVIDER_FEATURE_ID_RESOLVER_FUNCTION,
                _M05_DETECTOR_MANUAL_LIST_FUNCTION,
                _PROVIDER_CURATION_SEAL_FUNCTION,
                "feature.upsert_provider_geocode_stamps_ex(uuid[],text[],text,text)",
                "ops.lock_scoped_feature_write_protocol(boolean)",
                "ops.lock_provider_feature_tracking_protocol(boolean)",
                # 475 운영 이벤트 원장(common `ledger_upgrade_sql`): runtime 역할의 이벤트 기록과
                # 정비 역할의 보존(purge) 두 함수. ADR-100 단일 LOGIN이 두 역할을 다 가지므로
                # 셋 모두 이 LOGIN에 보인다(T-OPS-CONSOLE-MAINT-LOGIN에서 정비 LOGIN을 나눈다).
                *_OPS_LEDGER_SECURITY_DEFINER_FUNCTIONS,
            }
        )
    ),
}


_RUNTIME_DB_PRIVILEGE_SQL = text(
    """
    SELECT
        (has_table_privilege(session_user,'feature.feature_geocode_stamps','INSERT')
         OR has_table_privilege(session_user,'feature.feature_geocode_stamps','UPDATE')
         OR has_table_privilege(session_user,'feature.feature_geocode_stamps','DELETE')
         OR has_table_privilege(session_user,'feature.feature_geocode_stamps','TRUNCATE'))
            AS can_mutate_geocode_stamps_directly,
        session_user::text AS session_user,
        current_user::text AS current_user,
        runtime_role.rolsuper AS is_superuser,
        runtime_role.rolcreaterole AS can_create_role,
        runtime_role.rolbypassrls AS bypasses_rls,
        -- ADR-100: "schema owner의 member인가"와 "SET ROLE 할 수 있는가"는 더 이상
        -- 묻지 않는다 — 통합된 LOGIN이 migration을 돌려야 하므로 둘 다 구조적으로
        -- 참이다. 대신 **수동적으로 갖는가**를 묻는다. `USAGE`는 `inherit_option`을
        -- 따르므로, bootstrap이 `INHERIT FALSE`로 주는 한 이 셋은 거짓이어야 하고
        -- 누가 `INHERIT TRUE`로 바꾸면 여기서 빨개진다. 아래 has_table_privilege
        -- 계열은 전부 inherited 권한만 보므로 이 축을 스스로 관측하지 못한다.
        pg_has_role(session_user, 'ktm_feature_schema_owner', 'USAGE')
            AS inherits_schema_owner,
        pg_has_role(session_user, 'ktm_feature_audit_writer', 'USAGE')
            AS inherits_audit_writer,
        pg_has_role(session_user, 'ktm_feature_state_procedure_owner', 'USAGE')
            AS inherits_state_procedure_owner,
        pg_has_role(session_user, 'ktm_feature_runtime', 'SET')
            AS can_set_runtime_group_role,
        has_schema_privilege(session_user, 'feature', 'CREATE')
            AS can_create_in_feature_schema,
        has_table_privilege(session_user, 'feature.public_features', 'SELECT')
            AS can_read_public_features,
        has_table_privilege(session_user, 'ops.feature_override_field_paths', 'SELECT')
            AS can_read_feature_override_field_paths,
        -- 이미지가 아는 head와 DB가 있는 head가 같은지 본다. 종전에는 Manager가
        -- 서명한 final permit이 이 성질을 담당했고, 그것은 root 소유 mount와 봉인된
        -- receipt 파일 다발을 요구했다. 성질 자체는 "runtime이 자기 이미지와 다른
        -- 스키마의 DB에 붙지 않는다"이고, 그건 여기서 in-process로 잴 수 있다.
        (
            SELECT array_agg(applied.version_num::text ORDER BY applied.version_num)
            FROM public.alembic_version AS applied
        ) AS applied_alembic_heads,
        -- runtime은 그 표를 **읽기만** 해야 한다. 쓰기까지 되면 스키마를 바꾸지 않고
        -- head만 고쳐 위 검사를 통과시킬 수 있다. object 권한 검사는 inherited
        -- 권한만 보므로(`INHERIT FALSE`인 schema owner 경유는 세지 않는다) 이 술어는
        -- 통합 LOGIN에서도 여전히 갈린다.
        has_table_privilege(session_user, 'public.alembic_version', 'SELECT')
            AS can_read_alembic_version,
        (
            has_table_privilege(session_user, 'public.alembic_version', 'INSERT')
            OR has_table_privilege(session_user, 'public.alembic_version', 'UPDATE')
            OR has_table_privilege(session_user, 'public.alembic_version', 'DELETE')
            OR has_table_privilege(session_user, 'public.alembic_version', 'TRUNCATE')
        ) AS can_write_alembic_version,
        -- PostgreSQL stores functions and procedures in pg_proc; the public
        -- privilege inquiry is has_function_privilege even for a regprocedure.
        has_function_privilege(
            session_user,
            'feature.create_feature_with_initial_state(jsonb,text,text,text,jsonb)'::regprocedure,
            'EXECUTE'
        ) AS can_execute_create_procedure,
        has_function_privilege(
            session_user,
            'feature.create_admin_manual_feature_with_initial_state(jsonb,bigint)'::regprocedure,
            'EXECUTE'
        ) AS can_execute_manual_create_procedure,
        has_function_privilege(
            session_user,
            'feature.transition_feature_state(uuid,text,text,text,bigint,jsonb)'::regprocedure,
            'EXECUTE'
        ) AS can_execute_transition_procedure,
        has_function_privilege(
            session_user,
        'feature.author_lifecycle_override(uuid,text,text,boolean,text,text,bigint)'::regprocedure,
            'EXECUTE'
        ) AS can_execute_author_lifecycle_override_procedure,
        has_function_privilege(
            session_user,
            'feature.revoke_lifecycle_override(uuid,text,bigint)'::regprocedure,
            'EXECUTE'
        ) AS can_execute_revoke_lifecycle_override_procedure,
        has_function_privilege(
            session_user,
            'feature.apply_provider_feature_field_patch('
            'uuid,bigint,text,text,bigint,jsonb,jsonb)'::regprocedure,
            'EXECUTE'
        ) AS can_execute_provider_field_patch_procedure,
        has_function_privilege(
            session_user,
            'feature.author_feature_field_overrides(uuid, bigint, text, text, bigint, jsonb, jsonb)'::regprocedure,
            'EXECUTE'
        ) AS can_execute_field_override_author_procedure,
        has_function_privilege(
            session_user,
            'feature.revoke_feature_field_overrides(uuid, bigint, text, text, bigint, text[])'::regprocedure,
            'EXECUTE'
        ) AS can_execute_field_override_revoke_procedure,
        has_function_privilege(
            session_user,
            'feature.transition_admin_feature_state(uuid, text, text, text, bigint, text, text, text)'::regprocedure,
            'EXECUTE'
        ) AS can_execute_admin_transition_procedure,
        has_function_privilege(
            session_user,
            'feature.reactivate_admin_feature_state(uuid, bigint, text, text, bigint, text, text)'::regprocedure,
            'EXECUTE'
        ) AS can_execute_admin_reactivation_procedure,
        ARRAY(
            SELECT candidate_routine.oid::regprocedure::text
            FROM pg_catalog.pg_proc AS candidate_routine
            JOIN pg_catalog.pg_namespace AS candidate_schema
              ON candidate_schema.oid = candidate_routine.pronamespace
            WHERE candidate_schema.nspname IN ('feature', 'provider_sync', 'ops')
              AND candidate_routine.prokind = 'p'
              AND has_function_privilege(
                    session_user,
                    candidate_routine.oid,
                    'EXECUTE'
              )
            ORDER BY candidate_routine.oid::regprocedure::text
        ) AS executable_application_procedures,
        ARRAY(
            SELECT candidate_routine.oid::regprocedure::text
            FROM pg_catalog.pg_proc AS candidate_routine
            JOIN pg_catalog.pg_namespace AS candidate_schema
              ON candidate_schema.oid = candidate_routine.pronamespace
            WHERE candidate_schema.nspname IN ('feature', 'provider_sync', 'ops')
              AND candidate_routine.prokind = 'f'
              AND candidate_routine.prosecdef
              AND has_function_privilege(
                    session_user,
                    candidate_routine.oid,
                    'EXECUTE'
              )
            ORDER BY candidate_routine.oid::regprocedure::text
        ) AS executable_application_security_definer_functions,
        has_table_privilege(session_user, 'feature.features', 'INSERT')
            AS can_insert_feature_directly,
        has_column_privilege(session_user, 'feature.features', 'lifecycle_state', 'UPDATE')
            AS can_update_lifecycle_directly,
        has_column_privilege(session_user, 'feature.features', 'publication_state', 'UPDATE')
            AS can_update_publication_directly,
        has_column_privilege(session_user, 'feature.features', 'quality_state', 'UPDATE')
            AS can_update_quality_directly,
        (
            has_table_privilege(session_user, 'feature.feature_state_transitions', 'INSERT')
            OR has_table_privilege(session_user, 'feature.feature_state_transitions', 'UPDATE')
            OR has_table_privilege(session_user, 'feature.feature_state_transitions', 'DELETE')
            OR has_table_privilege(session_user, 'feature.feature_state_transitions', 'TRUNCATE')
        ) AS can_mutate_transition_audit_directly,
        (
            has_table_privilege(
                session_user, 'feature.manual_feature_identity_claims', 'SELECT'
            )
            OR has_table_privilege(
                session_user, 'feature.manual_feature_identity_claims', 'INSERT'
            )
            OR has_table_privilege(
                session_user, 'feature.manual_feature_identity_claims', 'UPDATE'
            )
            OR has_table_privilege(
                session_user, 'feature.manual_feature_identity_claims', 'DELETE'
            )
            OR has_table_privilege(
                session_user, 'feature.manual_feature_identity_claims', 'TRUNCATE'
            )
        ) AS can_access_manual_feature_claims_directly,
        (
            has_table_privilege(
                session_user, 'feature.feature_creation_origins', 'SELECT'
            )
            OR has_table_privilege(
                session_user, 'feature.feature_creation_origins', 'INSERT'
            )
            OR has_table_privilege(
                session_user, 'feature.feature_creation_origins', 'UPDATE'
            )
            OR has_table_privilege(
                session_user, 'feature.feature_creation_origins', 'DELETE'
            )
            OR has_table_privilege(
                session_user, 'feature.feature_creation_origins', 'TRUNCATE'
            )
        ) AS can_access_feature_creation_origins_directly,
        (
            has_table_privilege(session_user, 'ops.feature_requests', 'SELECT')
            OR has_table_privilege(session_user, 'ops.feature_requests', 'INSERT')
            OR has_table_privilege(session_user, 'ops.feature_requests', 'UPDATE')
            OR has_table_privilege(session_user, 'ops.feature_requests', 'DELETE')
            OR has_table_privilege(session_user, 'ops.feature_requests', 'TRUNCATE')
        ) AS can_access_feature_requests_directly,
        EXISTS (
            SELECT 1
            FROM unnest(ARRAY[
                'ops.manual_provider_dedup_cases',
                'ops.manual_provider_dedup_resolutions',
                'ops.feature_reference_reconciliation_events',
                'ops.feature_reference_reconciliation_acks',
                'ops.feature_reference_reconciliation_subscriptions',
                'ops.feature_reference_reconciliation_leases'
            ]::text[]) AS m05(relation_name)
            WHERE has_table_privilege(session_user, m05.relation_name, 'SELECT')
               OR has_table_privilege(session_user, m05.relation_name, 'INSERT')
               OR has_table_privilege(session_user, m05.relation_name, 'UPDATE')
               OR has_table_privilege(session_user, m05.relation_name, 'DELETE')
               OR has_table_privilege(session_user, m05.relation_name, 'TRUNCATE')
        ) AS can_access_manual_provider_dedup_directly,
        (
            has_table_privilege(session_user, 'ops.feature_overrides', 'INSERT')
            OR has_table_privilege(session_user, 'ops.feature_overrides', 'UPDATE')
            OR has_table_privilege(session_user, 'ops.feature_overrides', 'DELETE')
            OR has_table_privilege(session_user, 'ops.feature_overrides', 'TRUNCATE')
        ) AS can_mutate_feature_overrides_directly,
        (
            has_table_privilege(session_user, 'feature.feature_base_field_values', 'INSERT')
            OR has_table_privilege(session_user, 'feature.feature_base_field_values', 'UPDATE')
            OR has_table_privilege(session_user, 'feature.feature_base_field_values', 'DELETE')
            OR has_table_privilege(session_user, 'feature.feature_base_field_values', 'TRUNCATE')
        ) AS can_mutate_feature_base_values_directly,
        (
            has_table_privilege(session_user, 'ops.feature_override_field_paths', 'INSERT')
            OR has_table_privilege(session_user, 'ops.feature_override_field_paths', 'UPDATE')
            OR has_table_privilege(session_user, 'ops.feature_override_field_paths', 'DELETE')
            OR has_table_privilege(session_user, 'ops.feature_override_field_paths', 'TRUNCATE')
        ) AS can_mutate_feature_override_registry_directly,
        has_function_privilege(
            session_user,
            'feature.write_feature_state_transition()'::regprocedure,
            'EXECUTE'
        ) AS can_execute_audit_writer_directly
    FROM pg_catalog.pg_roles AS runtime_role
    WHERE runtime_role.rolname = session_user
    """
)


def _runtime_db_privilege_problems(
    row: Mapping[str, object],
    *,
    expected_login: str,
) -> list[str]:
    """catalog receipt 한 행을 사람이 읽을 수 있는 fail-closed 원인으로 바꾼다."""

    problems: list[str] = []
    if row.get("session_user") != expected_login:
        problems.append(f"session_user must be {expected_login!r}")
    if row.get("current_user") != row.get("session_user"):
        problems.append("session_user and current_user must be identical")

    expected_heads = [application_schema_head()]
    raw_heads = row.get("applied_alembic_heads")
    # `array_agg`는 행이 없으면 NULL을 준다 — 그것과 빈 배열을 같게 다룬다. 카탈로그
    # 행은 `Mapping[str, object]`로 들어오므로 형태를 여기서 좁힌다: 배열이 아닌 값이
    # 오면 기대와 다르다는 것 자체가 문제다.
    applied_heads = list(raw_heads) if isinstance(raw_heads, (list, tuple)) else []
    if applied_heads != expected_heads:
        problems.append(
            f"applied Alembic head must be exactly {expected_heads!r} "
            f"(observed {applied_heads!r})"
        )
    if not row.get("can_read_alembic_version"):
        problems.append("runtime login must be able to read public.alembic_version")
    if row.get("can_write_alembic_version"):
        problems.append("runtime login must not be able to write public.alembic_version")

    # ADR-100: `has_schema_owner_membership`와 `can_set_schema_owner_role`은 이 집합에서
    # 빠졌다. 통합 전에는 migration만 `ktm_feature_migrator`로 돌았고 api/dagster LOGIN은
    # schema owner가 될 수 없었다. 이제 LOGIN이 하나이고 그 하나가 migration도 돌려야
    # 하므로 bootstrap이 `GRANT ktm_feature_schema_owner TO ktm_feature_service
    # WITH INHERIT FALSE, SET TRUE`를 준다 — 두 술어는 구조적으로 참이 되어 남겨두면
    # 모든 런타임 preflight가 fail-close 한다.
    #
    # **잃는 것을 정확히 적는다**: 침해된 런타임이 `SET ROLE ktm_feature_schema_owner`를
    # 거쳐 그 owner가 SET 할 수 있는 모든 것 — `ktm_feature_audit_writer`,
    # `ktm_feature_state_procedure_owner` 등 — 에 닿을 수 있다. 즉 DDL만이 아니라
    # audit 행 위조와 상태표 소유까지 열린다. 통합 전에는 그 경로가 api/dagster
    # login에 아예 없었다. 이것은 "한 LOGIN이 migration도 돌린다"의 직접적 귀결이고
    # 이 preflight가 되돌릴 수 있는 종류가 아니다.
    #
    # 되돌릴 수 없는 대신 **여전히 참인 축을 명시적으로 고정한다**: 그 권한을
    # 수동적으로 갖지는 않는다. 아래 `inherits_*` 셋이 그것이고, 누가 bootstrap의
    # 부여를 `INHERIT TRUE`로 바꾸면 거기서 빨개진다. 아래 has_table_privilege 계열은
    # inherited 권한만 보므로 그 변화를 스스로 관측하지 못한다 — 그게 이 셋이
    # 필요한 이유다. `can_create_in_feature_schema`는 CREATE 축만 덮는다.
    #
    # `can_set_runtime_group_role`은 그대로 둔다: bootstrap이 `ktm_feature_runtime`은
    # `SET FALSE`로 주므로 이 술어는 여전히 거짓이어야 하고, 여전히 갈린다.
    forbidden_true_fields = {
        "can_mutate_geocode_stamps_directly": "runtime login must not mutate geocode stamps directly",
        "is_superuser": "runtime login must not be SUPERUSER",
        "can_create_role": "runtime login must not have CREATEROLE",
        "bypasses_rls": "runtime login must not have BYPASSRLS",
        "inherits_schema_owner": (
            "runtime login must not passively hold ktm_feature_schema_owner privileges"
        ),
        "inherits_audit_writer": (
            "runtime login must not passively hold ktm_feature_audit_writer privileges"
        ),
        "inherits_state_procedure_owner": (
            "runtime login must not passively hold ktm_feature_state_procedure_owner privileges"
        ),
        "can_set_runtime_group_role": ("runtime login must not SET ROLE ktm_feature_runtime"),
        "can_create_in_feature_schema": "runtime login must not CREATE in feature schema",
        "can_insert_feature_directly": "runtime login must not INSERT feature.features directly",
        "can_update_lifecycle_directly": (
            "runtime login must not UPDATE feature.features.lifecycle_state directly"
        ),
        "can_update_publication_directly": (
            "runtime login must not UPDATE feature.features.publication_state directly"
        ),
        "can_update_quality_directly": (
            "runtime login must not UPDATE feature.features.quality_state directly"
        ),
        "can_mutate_transition_audit_directly": (
            "runtime login must not mutate feature.feature_state_transitions directly"
        ),
        "can_access_manual_feature_claims_directly": (
            "runtime login must not access manual Feature identity claims directly"
        ),
        "can_access_feature_creation_origins_directly": (
            "runtime login must not access Feature creation origins directly"
        ),
        "can_access_feature_requests_directly": (
            "runtime login must not access Feature requests directly"
        ),
        "can_access_manual_provider_dedup_directly": (
            "runtime login must not access manual/provider dedup evidence directly"
        ),
        "can_mutate_feature_overrides_directly": (
            "runtime login must not mutate ops.feature_overrides directly"
        ),
        "can_mutate_feature_base_values_directly": (
            "runtime login must not mutate feature.feature_base_field_values directly"
        ),
        "can_mutate_feature_override_registry_directly": (
            "runtime login must not mutate ops.feature_override_field_paths directly"
        ),
        "can_execute_audit_writer_directly": (
            "runtime login must not EXECUTE the audit writer function directly"
        ),
    }
    for field_name, message in forbidden_true_fields.items():
        if row.get(field_name) is not False:
            problems.append(message)

    required_true_fields = {
        "can_read_public_features": ("runtime login must SELECT feature.public_features"),
        "can_read_feature_override_field_paths": (
            "runtime login must SELECT ops.feature_override_field_paths"
        ),
        "can_execute_transition_procedure": ("runtime login must EXECUTE transition_feature_state"),
        "can_execute_author_lifecycle_override_procedure": (
            "runtime login must EXECUTE author_lifecycle_override"
        ),
        "can_execute_revoke_lifecycle_override_procedure": (
            "runtime login must EXECUTE revoke_lifecycle_override"
        ),
        "can_execute_provider_field_patch_procedure": (
            "runtime login must EXECUTE apply_provider_feature_field_patch"
        ),
        "can_execute_field_override_author_procedure": (
            "runtime login must EXECUTE author_feature_field_overrides"
        ),
        "can_execute_field_override_revoke_procedure": (
            "runtime login must EXECUTE revoke_feature_field_overrides"
        ),
        "can_execute_admin_transition_procedure": (
            "runtime login must EXECUTE transition_admin_feature_state"
        ),
        "can_execute_admin_reactivation_procedure": (
            "runtime login must EXECUTE reactivate_admin_feature_state"
        ),
    }
    for field_name, message in required_true_fields.items():
        if row.get(field_name) is not True:
            problems.append(message)

    # ADR-100: API/Dagster가 예전엔 서로 다른 LOGIN이라 이 둘은 상호 배타적으로
    # 검증됐다(API는 manual만, Dagster는 generic/provider만). 지금은 단일
    # `ktm_feature_service`가 두 procedure 모두에 대한 EXECUTE 권한을 갖는다 —
    # 실제로 어느 코드 경로가 어느 procedure를 호출하는지는 이 preflight의
    # 검증 범위 밖이다(DB 권한만 검증한다). 그래서 상호 배타 단언은 "둘 다
    # 가진다" 단언으로 바뀐다.
    if row.get("can_execute_create_procedure") is not True:
        problems.append("runtime login must EXECUTE create_feature_with_initial_state")
    if row.get("can_execute_manual_create_procedure") is not True:
        problems.append(
            "runtime login must EXECUTE create_admin_manual_feature_with_initial_state"
        )

    expected_procedures = _EXPECTED_RUNTIME_APPLICATION_PROCEDURES.get(expected_login)
    if expected_procedures is None:
        problems.append(
            f"runtime privilege preflight has no procedure allowlist for {expected_login!r}"
        )
        return problems

    actual_procedures_value = row.get("executable_application_procedures")
    if not isinstance(actual_procedures_value, (list, tuple)):
        problems.append("runtime application procedure catalog must be a PostgreSQL text array")
        return problems
    actual_procedures = frozenset(
        procedure for procedure in actual_procedures_value if isinstance(procedure, str)
    )
    if len(actual_procedures) != len(actual_procedures_value):
        problems.append("runtime application procedure catalog must contain only text signatures")
        return problems

    missing_procedures = sorted(expected_procedures - actual_procedures)
    if missing_procedures:
        problems.append(
            "runtime login is missing expected application procedures: "
            + ", ".join(missing_procedures)
        )
    unexpected_procedures = sorted(actual_procedures - expected_procedures)
    if unexpected_procedures:
        problems.append(
            "runtime login must not EXECUTE unexpected application procedures: "
            + ", ".join(unexpected_procedures)
        )

    expected_functions = _EXPECTED_RUNTIME_APPLICATION_SECURITY_DEFINER_FUNCTIONS.get(
        expected_login
    )
    if expected_functions is None:
        problems.append(
            "runtime privilege preflight has no SECURITY DEFINER function allowlist for "
            f"{expected_login!r}"
        )
        return problems

    actual_functions_value = row.get("executable_application_security_definer_functions")
    if not isinstance(actual_functions_value, (list, tuple)):
        problems.append(
            "runtime application SECURITY DEFINER function catalog must be a PostgreSQL text array"
        )
        return problems
    actual_functions = frozenset(
        function for function in actual_functions_value if isinstance(function, str)
    )
    if len(actual_functions) != len(actual_functions_value):
        problems.append(
            "runtime application SECURITY DEFINER function catalog must contain only "
            "text signatures"
        )
        return problems

    missing_functions = sorted(expected_functions - actual_functions)
    if missing_functions:
        problems.append(
            "runtime login is missing expected application SECURITY DEFINER functions: "
            + ", ".join(missing_functions)
        )
    unexpected_functions = sorted(actual_functions - expected_functions)
    if unexpected_functions:
        problems.append(
            "runtime login must not EXECUTE unexpected application SECURITY DEFINER "
            "functions: " + ", ".join(unexpected_functions)
        )
    return problems


async def assert_runtime_db_privilege_boundary(
    engine: AsyncEngine,
    *,
    expected_login: str,
) -> None:
    """runtime DSN으로 ADR-090 procedure-only DB 권한 경계를 실제로 검증한다.

    이 검사는 migration/bootstrap role이 아닌 API·Dagster runtime login에서만 호출한다.
    catalog object나 state procedure가 누락된 DB도 안전한 "실패"로 다뤄 기동을 막는다.
    """

    try:
        async with engine.connect() as connection:
            row = (await connection.execute(_RUNTIME_DB_PRIVILEGE_SQL)).mappings().one_or_none()
            receipt_row: Mapping[str, object] | None = cast(Mapping[str, object] | None, row)
    except Exception as exc:  # noqa: BLE001 - catalog/preflight 실패는 원인과 함께 기동 차단
        raise RuntimeDbPrivilegeBoundaryError(
            "runtime DB privilege preflight could not read the ADR-090 catalog boundary"
        ) from exc

    if receipt_row is None:
        raise RuntimeDbPrivilegeBoundaryError(
            "runtime DB privilege preflight could not resolve session_user in pg_roles"
        )

    # ``mappings()`` has string aliases in the query above; SQLAlchemy exposes
    # them as the wider ``RowMapping`` protocol, so retain that catalog contract
    # explicitly at this boundary.
    problems = _runtime_db_privilege_problems(
        receipt_row,
        expected_login=expected_login,
    )
    if problems:
        raise RuntimeDbPrivilegeBoundaryError(
            "runtime DB privilege preflight failed: " + "; ".join(problems)
        )


def normalize_async_dsn(dsn: str) -> str:
    """raw ``postgresql://`` / ``postgres://`` / ``psycopg2``-style DSN을
    SQLAlchemy ``postgresql+asyncpg://`` 형태로 정규화한다.

    testcontainers의 ``get_connection_url()``은 보통 ``postgresql+psycopg2://``
    또는 ``postgresql://``를 반환하므로 본 함수로 변환한다 (ADR-007 asyncpg).

    Parameters
    ----------
    dsn
        DSN. 예: ``postgresql://user:pw@host:5432/db``,
        ``postgresql+psycopg2://...``, 이미 ``postgresql+asyncpg://...``.

    Returns
    -------
    str
        ``postgresql+asyncpg://...`` 형태.

    Raises
    ------
    ValueError
        DSN이 PostgreSQL scheme이 아닌 경우.
    """
    if not dsn:
        raise ValueError("dsn은 비어 있을 수 없음.")
    if dsn.startswith(_ASYNCPG_PREFIX):
        return dsn
    if dsn.startswith("postgresql+psycopg2://"):
        return _ASYNCPG_PREFIX + dsn[len("postgresql+psycopg2://") :]
    if dsn.startswith("postgresql+psycopg://"):
        return _ASYNCPG_PREFIX + dsn[len("postgresql+psycopg://") :]
    if dsn.startswith("postgresql://"):
        return _ASYNCPG_PREFIX + dsn[len("postgresql://") :]
    if dsn.startswith("postgres://"):
        return _ASYNCPG_PREFIX + dsn[len("postgres://") :]
    raise ValueError(
        f"dsn={dsn!r}은 PostgreSQL scheme이 아님 (postgresql:// 또는 postgresql+asyncpg:// 필요)."
    )


def require_pg_dsn(settings: KorTravelMapSettings) -> SecretStr:
    """runtime DSN을 꺼내거나, 없으면 그 사실을 명시적으로 알린다.

    ADR-090 이후 ``pg_dsn`` 기본값이 없다. 호출부마다 ``None`` 분기를 따로 쓰면
    같은 상황에 서로 다른 오류가 나오므로(``AttributeError``까지 섞였다) 한 자리로
    모은다. 문구는 API의 engine 초기화(`api/db.py`)와 같게 유지한다.
    """

    if settings.pg_dsn is None:
        raise RuntimeError(
            "KOR_TRAVEL_MAP_PG_DSN runtime DSN is required; no application DSN fallback exists"
        )
    return settings.pg_dsn


def make_async_engine(
    dsn: str | SecretStr,
    *,
    echo: bool = False,
    pool_size: int = 5,
    max_overflow: int = 10,
    pool_pre_ping: bool = True,
    server_settings: Mapping[str, str] | None = None,
    poolclass: type[Pool] | None = None,
) -> AsyncEngine:
    """``AsyncEngine`` 인스턴스를 만든다 (asyncpg driver).

    Parameters
    ----------
    dsn
        DSN. ``str`` 또는 Pydantic ``SecretStr`` (``KorTravelMapSettings.pg_dsn``).
        자동으로 ``postgresql+asyncpg://``로 정규화.
    echo
        SQL echo (디버그용). 운영에선 ``False``.
    pool_size
        connection pool 기본 크기.
    max_overflow
        pool 초과 허용량.
    pool_pre_ping
        체크아웃 시 ``SELECT 1`` 확인 (idle 끊김 방지). 운영 권장 ``True``.
    server_settings
        asyncpg 신규 연결에 적용할 PostgreSQL session setting. 호출자가
        명시한 설정만 전달하며 기본값은 빈 맵이다.
    poolclass
        connection pool 클래스. ``None``(기본)이면 SQLAlchemy 기본
        (``AsyncAdaptedQueuePool``)이다. API는 체크아웃 대기를 재는 하위 클래스를
        넘긴다(T-READ-02) — 크기·overflow·timeout 의미는 같아야 한다.

    Returns
    -------
    AsyncEngine
        호출자가 ``await engine.dispose()`` 책임을 진다.
    """
    raw_dsn = dsn.get_secret_value() if hasattr(dsn, "get_secret_value") else str(dsn)
    normalized = normalize_async_dsn(raw_dsn)
    pool_options: dict[str, type[Pool]] = {} if poolclass is None else {"poolclass": poolclass}
    return create_async_engine(
        normalized,
        echo=echo,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_pre_ping=pool_pre_ping,
        # 오류 문장은 기록에 남는다. 검색어 같은 조회 값은 싣지 않는다.
        hide_parameters=True,
        connect_args=(
            {"server_settings": dict(server_settings)} if server_settings is not None else {}
        ),
        **pool_options,
    )


def make_sync_engine(dsn: str | SecretStr, *, statement_seconds: int | None = None) -> Engine:
    """동기 엔진(psycopg). 이벤트 루프 밖에서 가끔 짧게 읽고 쓰는 자리에만 쓴다.

    쓸 때만 연결하고 바로 닫는다. 수집 프로세스마다 놀고 있는 연결을 남기지 않으려는 것이다. 업무 쿼리는 :func:`make_async_engine`을 쓴다. 연결이 안 되면 5초 뒤에 실패하고 오류에 값을
    싣지 않는다.
    """
    url = make_url(dsn if isinstance(dsn, str) else dsn.get_secret_value())
    options = (
        {}
        if statement_seconds is None
        else {"options": f"-c statement_timeout={statement_seconds * 1000}"}
    )
    return create_engine(
        url.set(drivername="postgresql+psycopg"),
        poolclass=NullPool,
        connect_args={"connect_timeout": 5, **options},
        hide_parameters=True,
    )


def make_async_session_factory(
    engine: AsyncEngine,
) -> async_sessionmaker[AsyncSession]:
    """``AsyncEngine`` → ``async_sessionmaker``.

    호출 측은 ``async with session_factory() as session:`` 패턴으로 사용한다.
    ``expire_on_commit=False`` — commit 후에도 ORM 인스턴스가 stale 되지 않게
    (단, 본 라이브러리는 raw SQL 위주이므로 거의 영향 없음).

    Parameters
    ----------
    engine
        ``make_async_engine``의 결과.

    Returns
    -------
    async_sessionmaker[AsyncSession]
    """
    return async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )


def make_connection_session_factory(
    connection: AsyncConnection,
) -> async_sessionmaker[AsyncSession]:
    """이미 checkout한 ``AsyncConnection`` 하나에 묶인 session factory.

    ``make_async_session_factory``와 같은 session 옵션을 쓰되 bind가 engine이 아니라
    **connection**이다. 이 factory가 만드는 session은 pool에서 연결을 새로 꺼내지
    않고 주어진 physical connection을 순차로 재사용한다. 각 session은 connection이
    transaction 밖일 때 자기 transaction을 시작하고, 자기 ``commit``/``rollback``으로
    그것을 끝낸다. 그래서 session-level advisory lock을 쥔 connection 위에서 여러
    단계를 각각 commit할 수 있다.

    호출자 계약
    -----------
    - ``connection``은 transaction 밖이어야 한다(lock 획득 SELECT의 autobegin을
      먼저 commit). 그렇지 않으면 session이 바깥 transaction에 합류해 commit이
      실제로 일어나지 않는다.
    - 한 connection은 동시에 한 문장만 실행한다. 이 factory의 session들을
      ``asyncio.gather`` 등으로 동시에 쓰면 안 된다.
    """
    return async_sessionmaker(
        bind=connection,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
