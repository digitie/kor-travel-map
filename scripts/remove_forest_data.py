"""kor-travel-forest로 옮긴 숲·산 자료를 Map DB에서 나눠서 지운다. 한 번 쓰고 버리는 도구다.

``docker exec -i <Map API 컨테이너> python - <명령> < scripts/remove_forest_data.py``로 부른다.
명령은 ``count``, ``prepare``, ``delete --expect <count가 낸 수> [--limit N]``, ``finish`` 차례다.

- 대상은 자료 이름으로 고른다. 국립공원 문화자원(``knps_cultural_resources``)과
  손으로 만든 장소는 대상이 아니다.
- ``count``는 읽기만 한다. 지우면 안 되는 기록이 묶여 있으면 이유를 적는다. 그때는 ``delete``도
  멈춘다. 뒤따르는 migration이 멈출 까닭도 함께 본다.
- ``delete``는 한 묶음(기본 500곳)이 거래 하나다. 언제 멈춰도 반쯤 지운 장소가 남지 않고,
  다시 부르면 이어서 지운다. 묶음마다 장소와 원천을 잠근 뒤 지우면 안 되는 기록을 다시 본다.
  도는 동안 생겼으면 그 묶음을 되돌리고 멈춘다.
- ``prepare``는 삭제가 참조를 확인할 때 쓸 임시 인덱스를 만든다. 없으면 한 건마다 큰 표를
  처음부터 읽는다. ``finish``가 없앤다.
- 수집 이력, 상태 변경 이력, 자료 등록, 갱신 정책은 남긴다. 등록은 뒤따르는 migration이 끈다.
  그 migration보다 먼저 끝내야 한다.

되돌릴 수 없다.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
import time
from typing import Any, Final

import asyncpg

OWNER: Final = "ktm_feature_schema_owner"
DATASETS: Final = (
    "knps_campgrounds",
    "knps_geosites",
    "knps_hazard_zones",
    "knps_linear_facilities",
    "knps_park_boundaries",
    "knps_protected_areas",
    "knps_restrooms",
    "knps_shelters",
    "knps_trails",
    "knps_visitor_centers",
    "krforest_arboretums",
    "krforest_dulle_trails",
    "krforest_landslide_forecast_issues",
    "krforest_mountain_trails",
    "krforest_recreation_forests",
    "krforest_welfare",
    "krmount_courses",
    "krmount_points",
)
PROVIDERS: Final = ("python-knps-api", "python-krforest-api", "python-krmount-api")
#: 숲·산과 이름이 비슷하지만 손으로 만들어 Map에 남기는 정원.
KEPT_PLACES: Final = (
    "01a27bb4-dab0-79d6-a141-2e4fe19f5038",
    "01a27bb4-da76-712e-a47b-bc4419324bf3",
)
TOP_100: Final = "forest-top-100"
INDEXES: Final = {
    "tmp_base_field_values_source_entity": "source_entity_key",
    "tmp_base_field_values_source_record": "source_record_key",
}

IDS: Final = """
SELECT provider_dataset_id FROM provider_sync.provider_datasets
 WHERE provider = ANY($1::text[]) AND dataset_key = ANY($2::text[])
"""
COUNTS: Final = """
SELECT d.dataset_key, count(e.source_entity_key) AS entities, count(f.feature_id) AS places,
       count(f.feature_id) FILTER (
           WHERE f.lifecycle_state = 'active' AND f.publication_state = 'published'
       ) AS active
  FROM provider_sync.provider_datasets d
  LEFT JOIN provider_sync.source_entities e USING (provider_dataset_id)
  LEFT JOIN provider_sync.source_links l
         ON l.source_entity_key = e.source_entity_key AND l.source_role = 'primary'
  LEFT JOIN feature.features f USING (feature_id)
 WHERE d.provider_dataset_id = ANY($1::bigint[])
 GROUP BY d.dataset_key ORDER BY d.dataset_key
"""
#: 대상 장소와 원천. 아래 확인이 `$1`(자료 번호)로 쓴다.
PLACES: Final = """
SELECT l.feature_id FROM provider_sync.source_links l
  JOIN provider_sync.source_entities e USING (source_entity_key)
 WHERE l.source_role = 'primary' AND e.provider_dataset_id = ANY($1::bigint[])
"""
ENTITIES: Final = """
SELECT source_entity_key FROM provider_sync.source_entities
 WHERE provider_dataset_id = ANY($1::bigint[])
"""
#: 장소나 원천이 대상인지. 처음에는 모든 대상을, 묶음에서는 잠근 것만 본다.
WHOLE: Final = {"places": f"IN ({PLACES})", "entities": f"IN ({ENTITIES})"}
BATCH: Final = {"places": "= ANY($2::uuid[])", "entities": "= ANY($3::text[])"}
#: 있으면 지우지 않는다. 지우면 다른 장소나 고칠 수 없는 기록이 깨진다. (표, 조건)
BLOCKERS: Final = {
    "합친 기록": (
        "ops.feature_merge_history",
        "master_feature_id {places} OR loser_feature_id {places}",
    ),
    "운영자가 고친 값": (
        "ops.feature_overrides",
        "feature_id {places} OR source_entity_key {entities}",
    ),
    "묶음 후보": (
        "feature.theme_feature_candidates",
        "feature_id {places} OR source_entity_key {entities}",
    ),
    "다른 자료가 붙은 판정": (
        "provider_sync.theme_attach_decisions",
        "target_feature_id {places}",
    ),
    "수동 중복 판정": (
        "ops.manual_provider_dedup_cases",
        "manual_feature_id {places} OR provider_feature_id {places}"
        " OR source_entity_key {entities}",
    ),
    "번호 조정": (
        "ops.feature_reference_reconciliation_events",
        "old_feature_id {places} OR replacement_feature_id {places}",
    ),
    "문화 자료 전환 기록": (
        "ops.mcst_theme_transition_items",
        "target_feature_id {places} OR feature_id {places}",
    ),
    "사용자 제안": ("ops.feature_requests", "resolved_feature_id {places}"),
    "손으로 만든 장소": (
        "feature.manual_feature_identity_claims",
        "feature_id {places} AND purged_by_command_id IS NULL",
    ),
    "다른 자료도 쓰는 장소": (
        "provider_sync.source_links l"
        " JOIN provider_sync.source_entities e USING (source_entity_key)",
        "l.feature_id {places} AND NOT e.provider_dataset_id = ANY($1::bigint[])",
    ),
    "이 자료를 보조로 쓰는 장소": (
        "provider_sync.source_links",
        "source_entity_key {entities} AND source_role <> 'primary'",
    ),
    "대표 장소가 둘인 원천": (
        "(SELECT source_entity_key FROM provider_sync.source_links"
        " WHERE source_entity_key {entities} AND source_role = 'primary'"
        " GROUP BY source_entity_key HAVING count(*) > 1) t",
        "true",
    ),
    "대표 원천이 둘인 장소": (
        "(SELECT feature_id FROM provider_sync.source_links"
        " WHERE feature_id {places} AND source_role = 'primary'"
        " GROUP BY feature_id HAVING count(*) > 1) t",
        "true",
    ),
    "이 자료를 출처로 적은 다른 명단 항목": (
        "feature.curation_items i"
        " JOIN provider_sync.source_records r USING (source_record_key)",
        "r.source_entity_key {entities} AND (i.feature_id {places}) IS NOT TRUE",
    ),
    "아래에 다른 장소가 있는 장소": (
        "feature.features f",
        "f.parent_feature_id {places} AND NOT EXISTS ("
        "SELECT 1 FROM provider_sync.source_links l"
        " JOIN provider_sync.source_entities e USING (source_entity_key)"
        " WHERE l.feature_id = f.feature_id AND l.source_role = 'primary'"
        " AND e.provider_dataset_id = ANY($1::bigint[]))",
    ),
    "끝나지 않은 수집": (
        "ops.import_jobs j JOIN ops.import_job_datasets m USING (job_id)",
        "j.status IN ('queued', 'running') AND m.provider_dataset_id = ANY($1::bigint[])",
    ),
    "끝나지 않은 갱신 요청": (
        "ops.import_jobs j JOIN ops.feature_update_requests q USING (job_id)"
        " JOIN ops.feature_update_request_datasets m USING (request_id)",
        "j.status IN ('queued', 'running') AND m.provider_dataset_id = ANY($1::bigint[])",
    ),
}
#: 시작할 때만 본다. 켜지 않은 자료는 지울 수 없고, 나머지는 뒤따르는 migration을 멈춘다.
START_BLOCKERS: Final = {
    "켜져 있지 않은 자료": (
        "provider_sync.provider_datasets",
        "provider_dataset_id = ANY($1::bigint[]) AND NOT is_active",
    ),
    "대상에 든 남길 정원": (
        "provider_sync.source_links",
        "feature_id = ANY(ARRAY['" + "', '".join(KEPT_PLACES) + "']::uuid[])"
        " AND source_entity_key {entities}",
    ),
    "100대 명산 명단의 항목": (
        "feature.curation_items JOIN feature.curation_collections c USING (collection_id)",
        f"c.collection_key = '{TOP_100}'",
    ),
    "이 자료의 주제나 원천을 쓰는 다른 명단": (
        "feature.curation_collections c JOIN feature.curated_themes t USING (theme_id)"
        " LEFT JOIN feature.curated_sources s ON s.source_id = c.source_id",
        f"c.collection_key <> '{TOP_100}' AND (s.provider_dataset_id = ANY($1::bigint[])"
        " OR t.owner_provider_dataset_id = ANY($1::bigint[]))",
    ),
    "이 자료의 규칙을 쓰는 기록": (
        "(SELECT rule_id FROM feature.theme_candidate_generations"
        " UNION ALL SELECT rule_id FROM feature.theme_feature_candidates"
        " UNION ALL SELECT rule_id FROM ops.curation_rule_reconcile_operations) u"
        " JOIN feature.curated_source_rules r USING (rule_id)",
        "r.owner_provider_dataset_id = ANY($1::bigint[])",
    ),
    "이 자료의 원천을 본 기록": (
        "ops.curation_source_observation_receipts o"
        " JOIN feature.curated_sources s USING (source_id)",
        "s.provider_dataset_id = ANY($1::bigint[])",
    ),
}
#: ``count``만 적는다. AI 결과와 보강 검토는 장소와 함께 사라진다.
DETAILS: Final = {
    "AI 조사 결과": ("feature.place_ai_research", "feature_id {places}"),
    "AI 사진": ("feature.place_ai_photos", "feature_id {places}"),
    "보강 검토": (
        "ops.enrichment_review_queue",
        "target_feature_id {places} OR source_entity_key {entities}",
    ),
    "위키백과를 막은 기록": ("feature.place_wikipedia_blocks", "feature_id {places}"),
    "남길 정원(둘이어야 한다)": (
        "feature.features",
        "feature_id = ANY(ARRAY['" + "', '".join(KEPT_PLACES) + "']::uuid[])",
    ),
}
LISTED: Final = f"""
SELECT c.collection_key, count(*) FROM feature.curation_items i
  JOIN feature.curation_collections c USING (collection_id)
 WHERE i.feature_id IN ({PLACES}) GROUP BY c.collection_key ORDER BY c.collection_key
"""
CULTURAL: Final = """
SELECT count(DISTINCT e.source_entity_key) AS entities, count(r.source_record_key) AS records
  FROM provider_sync.provider_datasets d
  JOIN provider_sync.source_entities e USING (provider_dataset_id)
  LEFT JOIN provider_sync.source_records r USING (source_entity_key)
 WHERE d.provider = 'python-knps-api' AND d.dataset_key = 'knps_cultural_resources'
"""

BY_PLACE: Final = "feature_id = ANY($1::uuid[])"
BY_ENTITY: Final = "source_entity_key = ANY($1::text[])"
#: 묶음 하나를 지우는 차례. 장소가 먼저 사라져야 원천을 지울 수 있다. (이름, SQL, 장소로 고르는가)
STEPS: Final = (
    # 읽는 쪽이 바뀐 것을 알도록 명단과 항목의 판을 함께 올린다. 잠그는 차례는 운영 명령과 같다.
    (
        "추천 명단",
        "UPDATE feature.curation_collections SET row_revision = row_revision + 1,"
        " updated_by = 'remove-forest-data', updated_at = now() WHERE collection_id IN"
        f" (SELECT collection_id FROM feature.curation_items WHERE {BY_PLACE})",
        True,
    ),
    (
        "추천 명단 항목",
        "UPDATE feature.curation_items SET feature_id = NULL, source_record_key = NULL,"
        " status = 'archived', archived_at = COALESCE(archived_at, now()),"
        " row_revision = row_revision + 1, updated_by = 'remove-forest-data',"
        f" updated_at = now() WHERE {BY_PLACE}",
        True,
    ),
    ("점검 기록", f"DELETE FROM ops.data_integrity_violations WHERE {BY_PLACE}", True),
    (
        "중복 후보",
        "DELETE FROM ops.dedup_review_queue"
        " WHERE feature_id_a = ANY($1::uuid[]) OR feature_id_b = ANY($1::uuid[])",
        True,
    ),
    ("장소", f"DELETE FROM feature.features WHERE {BY_PLACE}", True),
    (
        "번호 기록",
        f"DELETE FROM provider_sync.provider_feature_identities WHERE {BY_PLACE}",
        True,
    ),
    ("원천 연결", f"DELETE FROM provider_sync.source_links WHERE {BY_ENTITY}", False),
    ("보강 후보", f"DELETE FROM ops.enrichment_review_queue WHERE {BY_ENTITY}", False),
    ("원천 최신 표시", f"DELETE FROM provider_sync.source_entity_heads WHERE {BY_ENTITY}", False),
    ("원천 기록", f"DELETE FROM provider_sync.source_records WHERE {BY_ENTITY}", False),
    ("원천", f"DELETE FROM provider_sync.source_entities WHERE {BY_ENTITY}", False),
)
NEXT: Final = """
SELECT source_entity_key FROM provider_sync.source_entities
 WHERE provider_dataset_id = ANY($1::bigint[])
 ORDER BY source_entity_key LIMIT $2 FOR UPDATE
"""
PRIMARY: Final = f"""
SELECT feature_id FROM provider_sync.source_links
 WHERE {BY_ENTITY} AND source_role = 'primary' ORDER BY feature_id
"""
LOCK_PLACES: Final = f"""
SELECT feature_id FROM feature.features WHERE {BY_PLACE} ORDER BY feature_id FOR UPDATE
"""
LOCK_RECORDS: Final = f"""
SELECT 1 FROM provider_sync.source_records WHERE {BY_ENTITY} ORDER BY source_record_key FOR UPDATE
"""


class Stop(Exception):
    """사람이 읽을 이유. 접속 주소는 담지 않는다."""


async def dataset_ids(db: Any) -> list[int]:
    return [row[0] for row in await db.fetch(IDS, list(PROVIDERS), list(DATASETS))]


async def count(db: Any, ids: list[int]) -> int:
    total = 0
    for key, entities, places, active in await db.fetch(COUNTS, ids):
        print(f"{key}\t{places}\t공개 {active}\t원천 {entities}")
        total += places
        if places != entities:
            print("  장소와 원천의 수가 다르다")
    others = await db.fetchval("SELECT count(*) FROM feature.features") - total
    listed = await db.fetchval(
        f"SELECT count(*) FROM feature.curation_items WHERE feature_id IN ({PLACES})", ids
    )
    print(f"모두\t{total}\n다른 장소\t{others}\n추천 명단 항목\t{listed}")
    return total


async def numbers(
    db: Any, checks: dict[str, tuple[str, str]], scope: dict[str, str], *args: Any
) -> list[tuple[str, int]]:
    """확인마다 몇 건인지. 문장 하나라 모두 같은 때를 본다."""
    # 빈 줄 하나가 쓰지 않은 인자의 형을 정한다.
    given = ", ".join(("$1::bigint[]", "$2::uuid[]", "$3::text[]")[: len(args)])
    sql = f"SELECT NULL AS name, 0 AS number WHERE num_nulls({given}) < 0"
    for name, (table, where) in checks.items():
        sql += f" UNION ALL SELECT '{name}', count(*) FROM {table} WHERE {where}".format(**scope)
    return [(row["name"], row["number"]) for row in await db.fetch(sql, *args)]


async def blockers(db: Any, ids: list[int]) -> list[str]:
    found = await numbers(db, BLOCKERS | START_BLOCKERS, WHOLE, ids)
    return [f"{name} {number}" for name, number in found if number]


async def details(db: Any, ids: list[int]) -> None:
    print(f"자료\t{len(ids)}/{len(DATASETS)}")
    for key, number in await db.fetch(LISTED, ids):
        print(f"보관할 항목\t{number}\t{key}")
    for name, number in await numbers(db, DETAILS, WHOLE, ids):
        print(f"{name}\t{number}")
    entities, records = await db.fetchrow(CULTURAL)
    print(f"남길 문화자원\t{entities}\t원천 기록 {records}")


async def lock_batch(db: Any, ids: list[int], size: int) -> tuple[list[str], list[Any]]:
    """다음 묶음의 원천과 장소를 잠그고, 잠근 뒤에 보이는 것으로 다시 확인한다.

    잠금을 기다리는 동안 끝난 거래는 기다린 문장에 보이지 않는다. 그래서 확인은 따로 읽는다.
    장소, 원천, 원천 기록을 잠그면 셋을 외래 키로 가리키는 기록이 새로 생기지 못한다.
    """
    keys = [row[0] for row in await db.fetch(NEXT, ids, size)]
    if not keys:
        return [], []
    places = [row[0] for row in await db.fetch(PRIMARY, keys)]
    locked = [row[0] for row in await db.fetch(LOCK_PLACES, places)]
    if not places == locked == [row[0] for row in await db.fetch(f"{PRIMARY} FOR UPDATE", keys)]:
        raise Stop("잠그는 동안 장소와 원천의 짝이 바뀌었다. 이 묶음은 지우지 않았다")
    await db.execute(LOCK_RECORDS, keys)
    found = await numbers(db, BLOCKERS, BATCH, ids, places, keys)
    if reasons := [f"{name} {number}" for name, number in found if number]:
        raise Stop(
            "도는 동안 지우면 안 되는 기록이 생겼다. 이 묶음은 지우지 않았다: " + ", ".join(reasons)
        )
    return keys, places


async def missing_indexes(db: Any) -> list[str]:
    valid = await db.fetch(
        "SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid"
        " WHERE i.indisvalid AND c.relname = ANY($1::text[])",
        list(INDEXES),
    )
    return sorted(set(INDEXES) - {row[0] for row in valid})


async def prepare(db: Any) -> None:
    for name in await missing_indexes(db):
        await db.execute(f"DROP INDEX CONCURRENTLY IF EXISTS feature.{name}")  # 만들다 만 것
        await db.execute(
            f"CREATE INDEX CONCURRENTLY {name}"
            f" ON feature.feature_base_field_values ({INDEXES[name]})"
        )
        print(f"만듦\t{name}")


async def finish(db: Any) -> None:
    for name in INDEXES:
        await db.execute(f"DROP INDEX CONCURRENTLY IF EXISTS feature.{name}")
    print("임시 인덱스를 없앴다")


async def delete(
    db: Any, ids: list[int], *, expect: int, batch: int, limit: int, pause: float
) -> None:
    if missing := await missing_indexes(db):
        raise Stop(f"prepare를 먼저 실행한다: {', '.join(missing)}")
    total = await count(db, ids)
    if total != expect:
        raise Stop(f"대상이 {total}곳이다. {expect}곳이 아니다")
    others = await db.fetchval("SELECT count(*) FROM feature.features") - total
    if reasons := await blockers(db, ids):
        raise Stop("지우면 안 되는 기록이 있다: " + ", ".join(reasons))
    done, sums, started = 0, dict.fromkeys((name for name, _, _ in STEPS), 0), time.monotonic()
    while done < limit:
        async with db.transaction(isolation="read_committed"):
            await db.execute("SET LOCAL lock_timeout = '5s'")
            await db.execute("SET LOCAL statement_timeout = '120s'")
            keys, places = await lock_batch(db, ids, min(batch, limit - done))
            if not keys:
                break
            for name, sql, by_place in STEPS:
                chosen = places if by_place else keys
                changed = int((await db.execute(sql, chosen)).rpartition(" ")[2])
                sums[name] += changed
                if name in ("장소", "원천") and changed != len(chosen):
                    raise Stop(f"{name}: {changed}건을 지웠다. 예상과 달라 이 묶음을 되돌린다")
        done += len(keys)
        print(f"{done}\t{time.monotonic() - started:.0f}초", flush=True)
        await asyncio.sleep(pause)
    if not await db.fetchval(f"SELECT EXISTS ({ENTITIES})", ids):
        for table in (
            "provider_sync.notice_lifecycle_scopes",
            "provider_sync.provider_feature_identities",
            "ops.data_integrity_violations",
        ):
            await db.execute(
                f"DELETE FROM {table} WHERE provider_dataset_id = ANY($1::bigint[])", ids
            )
    print("\n".join(f"{name}\t{number}" for name, number in sums.items()))
    left = await count(db, ids)
    now = await db.fetchval("SELECT count(*) FROM feature.features") - left
    note = "" if now == others else "  (그사이 수집이 있었는지 확인한다)"
    print(f"다른 장소 {others} → {now}{note}")


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("count", "prepare", "delete", "finish"))
    parser.add_argument("--expect", type=int)
    parser.add_argument("--batch", type=int, default=500)
    parser.add_argument("--limit", type=int, default=10**9)
    parser.add_argument("--pause", type=float, default=0.5)
    args = parser.parse_args()
    if args.command == "delete" and args.expect is None:
        parser.error("delete에는 --expect가 필요하다")
    dsn = re.sub(r"^postgresql\+\w+://", "postgresql://", os.environ["KOR_TRAVEL_MAP_PG_DSN"])
    db = await asyncpg.connect(dsn, server_settings={"application_name": "remove-forest-data"})
    try:
        if args.command == "count":
            await db.execute("SET default_transaction_read_only = on")
        await db.execute(f"SET ROLE {OWNER}")
        ids = await dataset_ids(db)
        if args.command == "count":
            await count(db, ids)
            await details(db, ids)
            print("막는 기록\t" + (", ".join(await blockers(db, ids)) or "없음"))
        elif args.command == "prepare":
            await prepare(db)
        elif args.command == "finish":
            await finish(db)
        else:
            await delete(
                db,
                ids,
                expect=args.expect,
                batch=args.batch,
                limit=args.limit,
                pause=args.pause,
            )
    finally:
        await db.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Stop as reason:
        sys.exit(f"멈춤: {reason}")
    except (asyncpg.PostgresError, OSError) as error:
        sys.exit(f"멈춤: {type(error).__name__}: {getattr(error, 'message', '')}")
