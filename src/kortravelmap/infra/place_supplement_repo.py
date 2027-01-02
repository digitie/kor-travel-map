"""장소 보조 자료(``feature.place_supplements``) 읽기·전량 교체.

- :func:`refresh_place_supplements` — 원천 목록 전량을 장소와 맞춰 그 자료의 행을 한 transaction에서
  통째로 바꾼다. 목록이 완전할 때만 부른다(호출자 책임). 직전보다 크게 줄면 지우지 않고 멈춘다.
- 못 붙인 행도 남긴다 — 몇 건을 왜 못 붙였는지 관리 화면에서 볼 수 있다.
- :func:`list_place_supplements`·:func:`list_place_boundaries` — 공개 상세가 읽는다.

``feature.features``와 원천 표는 읽기만 한다.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.types import Text

from kortravelmap.core.place_supplement import (
    HeritageIndex,
    HeritageKey,
    SupplementCandidate,
    SupplementItem,
    SupplementMatch,
    heritage_key,
    match_heritage,
    match_supplement,
    summarize_matches,
    without_past_forecast,
)
from kortravelmap.core.place_supplement_catalog import (
    HERITAGE_IDENTITY,
    SUPPLEMENT_DATASETS,
    SupplementDataset,
)
from kortravelmap.core.snapshot_shrink import DEFAULT_SNAPSHOT_SHRINK_GUARD, SnapshotShrinkGuard
from kortravelmap.infra.search_prominence_repo import _name_key_sql

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

__all__ = [
    "PlaceBoundary",
    "PlaceSupplement",
    "SupplementDatasetCounts",
    "SupplementRefreshResult",
    "SupplementRow",
    "list_place_boundaries",
    "list_place_supplements",
    "list_supplement_rows",
    "place_supplement_digest",
    "purge_place_supplements",
    "read_supplement_payloads",
    "refresh_place_supplements",
    "supplement_dataset_counts",
    "tourapi_content_ids",
]

_CANDIDATE_STATEMENT_TIMEOUT: Final[str] = "10min"
_INSERT_BATCH: Final[int] = 500


def _name_candidates_sql() -> str:
    # 이름 접기 키를 거른 뒤에만 구체화한다 — 공개 장소 전부를 구체화하면 디스크로 넘친다
    # (관광사진 매칭과 같다).
    return f"""
WITH wanted AS MATERIALIZED (
    SELECT t.name, {_name_key_sql("t.name")} AS name_key
    FROM unnest(CAST(:names AS text[])) AS t(name)
),
keys AS MATERIALIZED (
    SELECT DISTINCT name_key FROM wanted WHERE name_key <> ''
),
places AS MATERIALIZED (
    SELECT k.* FROM (
        SELECT CAST(f.feature_id AS text) AS feature_id, f.name, f.category, f.address,
               x_extension.ST_X(f.coord) AS lon, x_extension.ST_Y(f.coord) AS lat,
               {_name_key_sql("f.name")} AS name_key
        FROM feature.public_features AS f
        WHERE f.kind IN ('place', 'area')
          AND f.category LIKE ANY (CAST(:category_patterns AS text[]))
    ) AS k
    WHERE k.name_key IN (SELECT name_key FROM keys)
)
SELECT w.name AS wanted_name, p.feature_id, p.name, p.category, p.address, p.lon, p.lat,
       ARRAY(
           SELECT DISTINCT pd.provider
           FROM provider_sync.source_links AS sl
           JOIN provider_sync.source_entities AS se ON se.source_entity_key = sl.source_entity_key
           JOIN provider_sync.provider_datasets AS pd
             ON pd.provider_dataset_id = se.provider_dataset_id
           WHERE sl.feature_id = CAST(p.feature_id AS uuid) AND sl.source_role = 'primary'
       ) AS providers
FROM wanted AS w
JOIN places AS p ON p.name_key = w.name_key
"""


_IDENTITY_SQL: Final[str] = """
SELECT se.source_entity_id, CAST(f.feature_id AS text) AS feature_id, f.name, f.category,
       CAST(NULL AS jsonb) AS address,
       x_extension.ST_X(f.coord) AS lon, x_extension.ST_Y(f.coord) AS lat,
       (
           SELECT sr.raw_data->>'link_number'
           FROM provider_sync.source_entity_heads AS head
           JOIN provider_sync.source_records AS sr
             ON sr.source_record_key = head.current_source_record_key
           WHERE head.source_entity_key = se.source_entity_key
       ) AS link_number
FROM provider_sync.provider_datasets AS pd
JOIN provider_sync.source_entities AS se ON se.provider_dataset_id = pd.provider_dataset_id
JOIN provider_sync.source_links AS sl ON sl.source_entity_key = se.source_entity_key
JOIN feature.public_features AS f ON f.feature_id = sl.feature_id
WHERE pd.provider = :provider AND pd.dataset_key = ANY (CAST(:dataset_keys AS text[]))
  AND se.withdrawn_at IS NULL
  AND sl.source_role <> 'duplicate_candidate'
"""


def _candidate(row: Mapping[str, Any]) -> SupplementCandidate:
    address = row["address"]
    return SupplementCandidate(
        feature_id=str(row["feature_id"]),
        name=str(row["name"]),
        category=str(row["category"] or ""),
        address=address if isinstance(address, Mapping) else None,
        lon=None if row["lon"] is None else float(row["lon"]),
        lat=None if row["lat"] is None else float(row["lat"]),
        providers=frozenset(row.get("providers") or ()),
    )


async def _by_name(
    session: AsyncSession, names: Collection[str], categories: Sequence[str]
) -> dict[str, list[SupplementCandidate]]:
    if not names:
        return {}
    statement = text(_name_candidates_sql()).bindparams(
        bindparam("names", type_=ARRAY(Text())),
        bindparam("category_patterns", type_=ARRAY(Text())),
    )
    rows = (
        await session.execute(
            statement,
            {
                "names": sorted(names),
                "category_patterns": [f"{prefix}%" for prefix in categories] or ["%"],
            },
        )
    ).mappings()
    found: dict[str, list[SupplementCandidate]] = {}
    for row in rows:
        found.setdefault(str(row["wanted_name"]), []).append(_candidate(dict(row)))
    return found


async def _by_identity(
    session: AsyncSession, dataset: SupplementDataset
) -> tuple[dict[str, list[SupplementCandidate]], dict[str, list[SupplementCandidate]]]:
    """(원천 번호 → 장소, 국가유산 연계번호 → 장소)."""
    if dataset.identity is None:
        return {}, {}
    provider, dataset_keys = dataset.identity
    rows = (
        await session.execute(
            text(_IDENTITY_SQL), {"provider": provider, "dataset_keys": list(dataset_keys)}
        )
    ).mappings()
    found: dict[str, list[SupplementCandidate]] = {}
    links: dict[str, list[SupplementCandidate]] = {}
    for row in rows:
        candidate = _candidate(dict(row))
        found.setdefault(str(row["source_entity_id"]), []).append(candidate)
        if row["link_number"]:
            links.setdefault(str(row["link_number"]), []).append(candidate)
    return found, links


async def tourapi_content_ids(session: AsyncSession) -> frozenset[str]:
    """공개 장소가 있는 TourAPI ``contentid`` — 이 안에 있는 곳만 상세를 받는다."""
    found, _ = await _by_identity(session, SUPPLEMENT_DATASETS["visitkorea_barrier_free"])
    return frozenset(found)


async def _matches(
    session: AsyncSession, dataset: SupplementDataset, items: Sequence[SupplementItem]
) -> list[SupplementMatch]:
    await session.execute(
        text("SELECT set_config('statement_timeout', :value, true)"),
        {"value": _CANDIDATE_STATEMENT_TIMEOUT},
    )
    identity, links = await _by_identity(session, dataset)
    heritage: dict[tuple[str, str], list[tuple[HeritageKey, SupplementCandidate]]] = {}
    if dataset.identity == HERITAGE_IDENTITY:
        for natural_key, candidates in identity.items():
            key = heritage_key(natural_key)
            if key is not None:
                heritage.setdefault((key.kdcd, key.asno), []).extend(
                    (key, candidate) for candidate in candidates
                )

    index = HeritageIndex(by_number=heritage, by_link=links)

    def source_candidates(item: SupplementItem) -> Sequence[SupplementCandidate]:
        if item.source_id is None:
            return ()
        if dataset.identity == HERITAGE_IDENTITY:
            return match_heritage(item.source_id, item.title, index)
        return identity.get(item.source_id, ())

    names = {name for item in items for name in (*item.names, *item.aliases)}
    by_name = (
        await _by_name(session, names, dataset.categories)
        if any(proof != "source_id" for proof in dataset.proofs)
        else {}
    )

    def named(wanted: Sequence[str]) -> list[SupplementCandidate]:
        return list({c.feature_id: c for name in wanted for c in by_name.get(name, ())}.values())

    return [
        match_supplement(
            item,
            by_source_id=source_candidates(item),
            by_name=named(item.names),
            by_alias=named(item.aliases),
            proofs=dataset.proofs,
        )
        for item in items
    ]


_COUNT_SQL: Final[str] = """
SELECT count(*) AS total, count(*) FILTER (WHERE state = 'attached') AS attached
FROM feature.place_supplements WHERE dataset_key = :dataset_key
"""

_INSERT_SQL: Final[str] = """
INSERT INTO feature.place_supplements (
    dataset_key, source_key, title, state, feature_ids, match_evidence, payload,
    reference_date, source_url, is_ready, geom, refreshed_at
)
SELECT :dataset_key, r.source_key, r.title, r.state,
       ARRAY(SELECT CAST(e AS uuid) FROM jsonb_array_elements_text(r.feature_ids) AS e ORDER BY e),
       r.match_evidence, r.payload, r.reference_date, r.source_url, r.is_ready,
       CASE WHEN r.geometry IS NULL THEN NULL ELSE
           x_extension.ST_Multi(x_extension.ST_CollectionExtract(x_extension.ST_MakeValid(
               x_extension.ST_Transform(
                   x_extension.ST_SetSRID(
                       x_extension.ST_GeomFromGeoJSON(CAST(r.geometry AS text)), 5179
                   ), 4326
               )
           ), 3))
       END,
       now()
FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS r(
    source_key text, title text, state text, feature_ids jsonb, match_evidence jsonb,
    payload jsonb, reference_date date, source_url text, is_ready boolean, geometry jsonb
)
RETURNING 1
"""


def _row(item: SupplementItem, match: SupplementMatch) -> dict[str, Any]:
    return {
        "source_key": item.source_key,
        "title": item.title,
        "state": match.state,
        "feature_ids": list(match.feature_ids),
        "match_evidence": {**match.evidence, "reason": match.reason},
        "payload": dict(item.payload),
        "reference_date": item.reference_date.isoformat() if item.reference_date else None,
        "source_url": item.source_url,
        "is_ready": item.is_ready,
        "geometry": item.geometry,
    }


@dataclass(frozen=True, slots=True)
class SupplementRefreshResult:
    items: int
    deleted: int
    inserted: int
    counts: Mapping[str, int]
    """붙인 수와, 못 붙인 까닭별 수."""


async def _lock(session: AsyncSession, dataset_key: str) -> None:
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"kortravelmap.place_supplements.{dataset_key}"},
    )


async def refresh_place_supplements(
    session: AsyncSession,
    dataset_key: str,
    items: Sequence[SupplementItem],
    *,
    complete: bool = True,
    shrink_guard: SnapshotShrinkGuard | None = DEFAULT_SNAPSHOT_SHRINK_GUARD,
) -> SupplementRefreshResult:
    """원천 목록 전량으로 맞춰 이 자료의 행을 통째로 바꾼다(호출자 transaction 안).

    ``complete=False``면 목록을 다 받지 못한 것이다. 받은 행만 바꾸고 나머지는 그대로 둔다.

    전체 수나 붙인 수가 직전보다 크게 줄면 :class:`~kortravelmap.core.snapshot_shrink.
    SnapshotShrinkRefused`로 멈춘다.
    """
    dataset = SUPPLEMENT_DATASETS[dataset_key]
    await _lock(session, dataset_key)
    matches = await _matches(session, dataset, items)
    counts = summarize_matches(matches)
    if complete and shrink_guard is not None:
        previous = (
            (await session.execute(text(_COUNT_SQL), {"dataset_key": dataset_key})).mappings().one()
        )
        shrink_guard.check(previous=int(previous["total"]), current=len(items))
        shrink_guard.check(previous=int(previous["attached"]), current=counts["attached"])
    deleted = await purge_place_supplements(
        session, dataset_key, source_keys=None if complete else [item.source_key for item in items]
    )
    rows = [_row(item, match) for item, match in zip(items, matches, strict=True)]
    inserted = 0
    for start in range(0, len(rows), _INSERT_BATCH):
        payload = json.dumps(rows[start : start + _INSERT_BATCH], ensure_ascii=False)
        inserted += len(
            (
                await session.execute(
                    text(_INSERT_SQL), {"dataset_key": dataset_key, "rows": payload}
                )
            ).fetchall()
        )
    return SupplementRefreshResult(
        items=len(items), deleted=deleted, inserted=inserted, counts=counts
    )


async def purge_place_supplements(
    session: AsyncSession, dataset_key: str, *, source_keys: Collection[str] | None = None
) -> int:
    """이 자료의 행을 지운다 → 지운 수. ``source_keys``를 주면 그 행만 지운다."""
    statement = text(
        "DELETE FROM feature.place_supplements WHERE dataset_key = :dataset_key "
        "AND (CAST(:source_keys AS text[]) IS NULL "
        "OR source_key = ANY (CAST(:source_keys AS text[]))) RETURNING 1"
    ).bindparams(bindparam("source_keys", type_=ARRAY(Text())))
    rows = await session.execute(
        statement,
        {
            "dataset_key": dataset_key,
            "source_keys": None if source_keys is None else sorted(source_keys),
        },
    )
    return len(rows.fetchall())


async def read_supplement_payloads(
    session: AsyncSession, dataset_key: str
) -> dict[str, dict[str, Any]]:
    """저장한 내용(상세를 받은 행만) — 바뀌지 않은 곳의 상세를 다시 받지 않는다.

    상세를 받았는데 보일 시설이 없던 곳도 읽는다. 빼면 그런 곳을 매번 다시 받는다.
    """
    rows = await session.execute(
        text(
            "SELECT source_key, payload FROM feature.place_supplements "
            "WHERE dataset_key = :dataset_key AND payload <> '{}'::jsonb"
        ),
        {"dataset_key": dataset_key},
    )
    return {str(row.source_key): dict(row.payload) for row in rows}


# ── 공개 읽기 ─────────────────────────────────────────────────────────────


SUPPLEMENTS_PER_DATASET: Final = 200
"""장소 한 곳에 자료 하나가 내는 최대 건수. 경복궁의 전각 해설이 가장 많아 100건 안팎이다."""
SUPPLEMENTS_MAX_BYTES: Final = 256 * 1024
"""장소 한 곳에 자료 하나가 내는 내용의 최대 크기(JSON 글자 수)."""
BOUNDARIES_PER_PLACE: Final = 20
BOUNDARY_MAX_POINTS: Final = 2_000
"""점이 이보다 많은 경계는 화면에서 쓰게 단순화한다."""
_BOUNDARY_TOLERANCE_DEGREES: Final = 0.00005
"""단순화하며 움직일 수 있는 거리. 약 5m다."""


@dataclass(frozen=True, slots=True)
class PlaceSupplement:
    dataset_key: str
    source_key: str
    title: str
    payload: Mapping[str, Any]
    reference_date: date | None
    source_url: str | None
    refreshed_at: datetime
    is_truncated: bool = False
    """이 자료의 행이 상한을 넘어 뒤를 잘랐다."""


async def list_place_supplements(
    session: AsyncSession, feature_id: str, *, today: date, hidden: Collection[str] = ()
) -> list[PlaceSupplement]:
    """장소 한 곳에 붙은 보조 자료. ``hidden``에 적은 자료는 읽지 않는다.

    자료마다 건수와 크기의 상한이 있다. 예측은 ``today``부터만 낸다.
    """
    statement = text(
        """
SELECT dataset_key, source_key, title, payload, reference_date, source_url, refreshed_at,
       kept < total AS is_truncated
FROM (
    SELECT numbered.*,
           count(*) FILTER (WHERE fits) OVER (PARTITION BY dataset_key) AS kept,
           count(*) OVER (PARTITION BY dataset_key) AS total
    FROM (
        SELECT dataset_key, source_key, title, payload, reference_date, source_url, refreshed_at,
               row_number() OVER w <= :max_rows
                   AND sum(length(CAST(payload AS text))) OVER w <= :max_bytes AS fits
        FROM feature.place_supplements
        WHERE feature_ids @> ARRAY[CAST(:feature_id AS uuid)] AND is_ready
          AND dataset_key <> ALL (CAST(:hidden AS text[]))
        WINDOW w AS (PARTITION BY dataset_key ORDER BY title, source_key)
    ) AS numbered
) AS counted
WHERE fits
ORDER BY dataset_key, title, source_key
"""
    ).bindparams(bindparam("hidden", type_=ARRAY(Text())))
    rows = await session.execute(
        statement,
        {
            "feature_id": feature_id,
            "hidden": sorted(hidden),
            "max_rows": SUPPLEMENTS_PER_DATASET,
            "max_bytes": SUPPLEMENTS_MAX_BYTES,
        },
    )
    found = []
    for row in rows:
        payload: dict[str, Any] | None = dict(row.payload)
        dataset = SUPPLEMENT_DATASETS.get(str(row.dataset_key))
        if payload is not None and dataset is not None and dataset.is_forecast:
            payload = without_past_forecast(payload, today)
        if payload is None:
            continue
        found.append(
            PlaceSupplement(
                dataset_key=str(row.dataset_key),
                source_key=str(row.source_key),
                title=str(row.title),
                payload=payload,
                reference_date=row.reference_date,
                source_url=row.source_url,
                refreshed_at=row.refreshed_at,
                is_truncated=bool(row.is_truncated),
            )
        )
    return found


def place_supplement_digest(rows: Sequence[PlaceSupplement]) -> str | None:
    """ETag에 섞을 값(16자 hex). 붙은 자료가 없으면 ``None``이라 ETag가 그대로다."""
    if not rows:
        return None
    material = json.dumps(
        [
            [row.dataset_key, row.source_key, row.title, row.payload, str(row.reference_date)]
            for row in rows
        ],
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(material.encode()).hexdigest()[:16]


@dataclass(frozen=True, slots=True)
class PlaceBoundary:
    source_key: str
    title: str
    payload: Mapping[str, Any]
    geometry: Mapping[str, Any]
    is_simplified: bool
    refreshed_at: datetime


async def list_place_boundaries(
    session: AsyncSession, feature_id: str
) -> tuple[list[PlaceBoundary], bool]:
    """(장소에 붙은 국가유산 지정·보호구역 경계, 상한을 넘어 잘랐는가). EPSG:4326 GeoJSON이다.

    점이 많은 경계는 단순화해 낸다. 저장한 도형은 원래 그대로다.
    """
    result = await session.execute(
        text(
            """
SELECT source_key, title, payload, is_simplified, refreshed_at,
       CAST(x_extension.ST_AsGeoJSON(
           CASE WHEN is_simplified
                THEN x_extension.ST_Multi(
                    x_extension.ST_SimplifyPreserveTopology(geom, :tolerance))
                ELSE geom END, 6
       ) AS jsonb) AS geometry
FROM (
    SELECT source_key, title, payload, geom, refreshed_at,
           x_extension.ST_NPoints(geom) > :max_points AS is_simplified
    FROM feature.place_supplements
    WHERE feature_ids @> ARRAY[CAST(:feature_id AS uuid)] AND is_ready AND geom IS NOT NULL
    ORDER BY source_key
    LIMIT :limit
) AS matched
ORDER BY source_key
"""
        ),
        {
            "feature_id": feature_id,
            "tolerance": _BOUNDARY_TOLERANCE_DEGREES,
            "max_points": BOUNDARY_MAX_POINTS,
            "limit": BOUNDARIES_PER_PLACE + 1,
        },
    )
    rows = result.all()
    boundaries = [
        PlaceBoundary(
            source_key=str(row.source_key),
            title=str(row.title),
            payload=dict(row.payload),
            geometry=dict(row.geometry),
            is_simplified=bool(row.is_simplified),
            refreshed_at=row.refreshed_at,
        )
        for row in rows[:BOUNDARIES_PER_PLACE]
    ]
    return boundaries, len(rows) > BOUNDARIES_PER_PLACE


# ── 관리 화면 ─────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class SupplementDatasetCounts:
    dataset_key: str
    attached: int
    ambiguous: int
    unattached: int
    not_ready: int
    refreshed_at: datetime | None
    reference_date: date | None


async def supplement_dataset_counts(session: AsyncSession) -> dict[str, SupplementDatasetCounts]:
    rows = await session.execute(
        text(
            "SELECT dataset_key, "
            "count(*) FILTER (WHERE state = 'attached') AS attached, "
            "count(*) FILTER (WHERE state = 'ambiguous') AS ambiguous, "
            "count(*) FILTER (WHERE state = 'unattached') AS unattached, "
            "count(*) FILTER (WHERE NOT is_ready) AS not_ready, "
            "max(refreshed_at) AS refreshed_at, max(reference_date) AS reference_date "
            "FROM feature.place_supplements GROUP BY dataset_key"
        )
    )
    return {
        str(row.dataset_key): SupplementDatasetCounts(
            dataset_key=str(row.dataset_key),
            attached=int(row.attached),
            ambiguous=int(row.ambiguous),
            unattached=int(row.unattached),
            not_ready=int(row.not_ready),
            refreshed_at=row.refreshed_at,
            reference_date=row.reference_date,
        )
        for row in rows
    }


@dataclass(frozen=True, slots=True)
class SupplementRow:
    source_key: str
    title: str
    state: str
    reason: str | None
    feature_ids: tuple[str, ...]
    is_ready: bool
    reference_date: date | None
    source_url: str | None


async def list_supplement_rows(
    session: AsyncSession,
    dataset_key: str,
    *,
    state: str | None = None,
    after: str | None = None,
    limit: int = 50,
) -> list[SupplementRow]:
    """자료 하나의 행을 ``source_key`` 순으로 읽는다. ``after`` 다음부터 ``limit``건."""
    rows = await session.execute(
        text(
            "SELECT source_key, title, state, match_evidence->>'reason' AS reason, "
            "CAST(feature_ids AS text[]) AS feature_ids, is_ready, reference_date, source_url "
            "FROM feature.place_supplements "
            "WHERE dataset_key = :dataset_key "
            "AND (CAST(:state AS text) IS NULL OR state = :state) "
            "AND (CAST(:after AS text) IS NULL OR source_key > :after) "
            "ORDER BY source_key LIMIT :limit"
        ),
        {"dataset_key": dataset_key, "state": state, "after": after, "limit": limit},
    )
    return [
        SupplementRow(
            source_key=str(row.source_key),
            title=str(row.title),
            state=str(row.state),
            reason=row.reason,
            feature_ids=tuple(str(value) for value in row.feature_ids),
            is_ready=bool(row.is_ready),
            reference_date=row.reference_date,
            source_url=row.source_url,
        )
        for row in rows
    ]
