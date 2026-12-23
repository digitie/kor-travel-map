"""kor-travel-forest로 옮긴 숲·산 자료를 Map DB에서 나눠서 지운다. 한 번 쓰고 버리는 도구다.

``docker exec -i <Map API 컨테이너> python - <명령> < scripts/remove_forest_data.py``로 부른다.
명령은 ``count``, ``prepare``, ``delete --expect <count가 낸 수> [--limit N]``, ``finish`` 차례다.

- 대상은 자료 이름으로 고른다. 국립공원 문화자원(``knps_cultural_resources``)과
  손으로 만든 장소는 대상이 아니다.
- ``count``는 읽기만 한다. 지우면 안 되는 기록이 묶여 있으면 이유를 적는다. 그때는 ``delete``도
  멈춘다.
- ``delete``는 한 묶음(기본 500곳)이 거래 하나다. 언제 멈춰도 반쯤 지운 장소가 남지 않고,
  다시 부르면 이어서 지운다.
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
#: 있으면 지우지 않는다. 지우면 다른 장소나 고칠 수 없는 기록이 깨진다. (표, 조건)
BLOCKERS: Final = {
    "합친 기록": (
        "ops.feature_merge_history",
        f"master_feature_id IN ({PLACES}) OR loser_feature_id IN ({PLACES})",
    ),
    "운영자가 고친 값": ("ops.feature_overrides", f"feature_id IN ({PLACES})"),
    "묶음 후보": (
        "feature.theme_feature_candidates",
        f"feature_id IN ({PLACES}) OR source_entity_key IN ({ENTITIES})",
    ),
    "수동 중복 판정": (
        "ops.manual_provider_dedup_cases",
        f"manual_feature_id IN ({PLACES}) OR provider_feature_id IN ({PLACES})"
        f" OR source_entity_key IN ({ENTITIES})",
    ),
    "번호 조정": (
        "ops.feature_reference_reconciliation_events",
        f"old_feature_id IN ({PLACES}) OR replacement_feature_id IN ({PLACES})",
    ),
    "문화 자료 전환 기록": (
        "ops.mcst_theme_transition_items",
        f"target_feature_id IN ({PLACES}) OR feature_id IN ({PLACES})",
    ),
    "사용자 제안": ("ops.feature_requests", f"resolved_feature_id IN ({PLACES})"),
    "손으로 만든 장소": (
        "feature.manual_feature_identity_claims",
        f"feature_id IN ({PLACES}) AND purged_by_command_id IS NULL",
    ),
    "다른 자료도 쓰는 장소": (
        "provider_sync.source_links l"
        " JOIN provider_sync.source_entities e USING (source_entity_key)",
        f"l.feature_id IN ({PLACES}) AND NOT e.provider_dataset_id = ANY($1::bigint[])",
    ),
    "이 자료를 보조로 쓰는 장소": (
        "provider_sync.source_links",
        f"source_entity_key IN ({ENTITIES}) AND source_role <> 'primary'",
    ),
    "아래에 다른 장소가 있는 장소": (
        "feature.features",
        f"parent_feature_id IN ({PLACES}) AND feature_id NOT IN ({PLACES})",
    ),
    "끝나지 않은 수집": (
        "ops.import_jobs j JOIN ops.import_job_datasets m USING (job_id)",
        "j.status IN ('queued', 'running') AND m.provider_dataset_id = ANY($1::bigint[])",
    ),
}

BY_PLACE: Final = "feature_id = ANY($1::uuid[])"
BY_ENTITY: Final = "source_entity_key = ANY($1::text[])"
#: 묶음 하나를 지우는 차례. 장소가 먼저 사라져야 원천을 지울 수 있다. (이름, SQL, 장소로 고르는가)
STEPS: Final = (
    (
        "추천 명단 항목",
        "UPDATE feature.curation_items SET feature_id = NULL, source_record_key = NULL,"
        f" status = 'archived', archived_at = now(), updated_at = now() WHERE {BY_PLACE}",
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
SELECT e.source_entity_key, l.feature_id FROM provider_sync.source_entities e
  LEFT JOIN provider_sync.source_links l
         ON l.source_entity_key = e.source_entity_key AND l.source_role = 'primary'
 WHERE e.provider_dataset_id = ANY($1::bigint[])
 ORDER BY e.source_entity_key LIMIT $2 FOR UPDATE OF e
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


async def blockers(db: Any, ids: list[int]) -> list[str]:
    found = [
        (name, await db.fetchval(f"SELECT count(*) FROM {table} WHERE {where}", ids))
        for name, (table, where) in BLOCKERS.items()
    ]
    return [f"{name} {number}" for name, number in found if number]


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
        async with db.transaction():
            await db.execute("SET LOCAL lock_timeout = '5s'")
            await db.execute("SET LOCAL statement_timeout = '120s'")
            rows = await db.fetch(NEXT, ids, min(batch, limit - done))
            if not rows:
                break
            keys = [row["source_entity_key"] for row in rows]
            places = [row["feature_id"] for row in rows if row["feature_id"]]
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
