"""``kortravelmap.infra.wikipedia_repo`` — 위키백과 보조 안내 판정·요약 표 읽기/쓰기(ADR-131).

표는 ``feature.place_wikipedia_matches``(판정·요약)와 ``feature.place_wikipedia_blocks``(관리자 차단
목록)다(migration ``463_place_wikipedia_matches``). Feature 쓰기 문 밖의 파생 표라 Feature 표·source
link는 읽기만 한다. 판정 규칙은 ``kortravelmap.providers.wikipedia``가 정본이고, 이 모듈은

- 대상 장소 목록(관광 소개 원천이 primary인 공개 place + 저장된 판정 상태 + 차단 QID),
- 장소 하나의 판정 기록 — 차단 목록, matched 강등의 두 번 관측 규칙, QID 충돌(식별자 > 정확 일치,
  같으면 둘 다 모호),
- 매칭된 문서의 신선도 기록(요약 갱신·삭제·넘겨주기·빈 도입부),
- 대상에서 빠진 행 정리·전체 삭제(kill switch),
- 공개 상세가 읽는 요약 한 건(규칙 판·공개 판정 방법·대상 범위·이름·차단 필터)

만 맡는다.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Final, Literal

from pydantic import ValidationError
from sqlalchemy import text

from kortravelmap.core.wikipedia_match import (
    MATCH_METHOD_STRENGTH,
    PUBLIC_MATCH_METHODS,
    WIKIPEDIA_MATCH_RULE_VERSION,
    bound_evidence,
    resolve_qid_conflict,
)
from kortravelmap.dto import WikipediaVisitorSupplement

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

__all__ = [
    "WIKIPEDIA_SCOPE_DATASETS",
    "RecordOutcome",
    "WikipediaFreshnessUpdate",
    "WikipediaMatchWrite",
    "WikipediaMatchedArticle",
    "WikipediaScopePlace",
    "WikipediaSupplementRead",
    "apply_wikipedia_freshness",
    "list_wikipedia_matched_articles",
    "list_wikipedia_scope_places",
    "prune_wikipedia_matches",
    "purge_wikipedia_matches",
    "read_wikipedia_supplement",
    "record_wikipedia_match",
]

_LOGGER = logging.getLogger(__name__)

#: 대상 장소의 primary 원천 (provider, dataset_key). 관광 소개 원천만 — MOIS 인허가·주차장·교통은
#: 체인점·동명 업소 오매칭 위험이 크고 소개 가치가 낮아 넣지 않는다(ADR-131 §3).
WIKIPEDIA_SCOPE_DATASETS: Final[tuple[tuple[str, str], ...]] = (
    ("python-visitkorea-api", "visitkorea_tourist_attractions"),
    ("python-krheritage-api", "krheritage_heritage_features"),
    ("python-krheritage-api", "krheritage_extended_heritages"),
    ("python-datagokr-api", "datagokr_museums"),
    ("python-datagokr-api", "datagokr_tourist_attractions"),
    ("python-khoa-api", "khoa_beaches"),
)
_HERITAGE_PROVIDER: Final = "python-krheritage-api"
_HERITAGE_DATASETS: Final = ("krheritage_heritage_features", "krheritage_extended_heritages")


def _literal(value: str) -> str:
    if "'" in value or "\\" in value or ":" in value:
        raise ValueError(f"value is not SQL-literal safe: {value!r}")
    return f"'{value}'"


def _scope_values_sql() -> str:
    return ", ".join(
        f"({_literal(provider)}, {_literal(dataset)})"
        for provider, dataset in WIKIPEDIA_SCOPE_DATASETS
    )


def _scope_cte_sql() -> str:
    """대상 장소 CTE ``scope`` — 공개 place 중 primary 원천이 범위 안인 것."""
    return f"""
scope AS MATERIALIZED (
    SELECT f.feature_id
    FROM feature.public_features AS f
    JOIN feature.feature_primary_sources AS ps ON ps.feature_id = f.feature_id
    JOIN provider_sync.provider_datasets AS pd
      ON pd.provider_dataset_id = ps.provider_dataset_id
    WHERE f.kind = 'place'
      AND (pd.provider, pd.dataset_key) IN ({_scope_values_sql()})
)"""


@dataclass(frozen=True, slots=True)
class WikipediaScopePlace:
    """대상 장소 하나와 저장된 판정 상태(없으면 ``state is None``)."""

    feature_id: str
    name: str
    lon: float | None
    lat: float | None
    address_text: str | None
    heritage_key: str | None
    has_description: bool
    state: str | None
    reason: str | None
    place_fingerprint: str | None
    rule_version: str | None
    decided_at: datetime | None
    wikidata_qid: str | None
    revision_id: int | None
    blocked_qids: frozenset[str] = frozenset()
    demotion_observed_at: datetime | None = None
    recheck_requested: bool = False


async def list_wikipedia_scope_places(session: AsyncSession) -> list[WikipediaScopePlace]:
    """대상 장소 전부와 저장된 판정·차단 QID(읽기 전용). 우선순위는 호출자가 정한다."""
    heritage_datasets = ", ".join(map(_literal, _HERITAGE_DATASETS))
    sql = f"""
WITH {_scope_cte_sql()}
SELECT
    f.feature_id::text AS feature_id,
    f.name,
    x_extension.ST_X(f.coord) AS lon,
    x_extension.ST_Y(f.coord) AS lat,
    COALESCE(f.address ->> 'road', f.address ->> 'legal') AS address_text,
    h.heritage_key,
    (p.facility_info #>> '{{visitor_info,description}}') IS NOT NULL AS has_description,
    m.state,
    m.reason,
    m.place_fingerprint,
    m.rule_version,
    m.decided_at,
    m.wikidata_qid,
    m.revision_id,
    m.demotion_observed_at,
    COALESCE(m.recheck_requested, false) AS recheck_requested,
    ARRAY(
        SELECT b.wikidata_qid FROM feature.place_wikipedia_blocks AS b
        WHERE b.feature_id = s.feature_id ORDER BY b.wikidata_qid
    ) AS blocked_qids
FROM scope AS s
JOIN feature.public_features AS f ON f.feature_id = s.feature_id
LEFT JOIN feature.feature_places AS p ON p.feature_id = s.feature_id
LEFT JOIN LATERAL (
    SELECT min(se.source_entity_id) AS heritage_key
    FROM provider_sync.source_links AS sl
    JOIN provider_sync.source_entities AS se ON se.source_entity_key = sl.source_entity_key
    JOIN provider_sync.provider_datasets AS hd
      ON hd.provider_dataset_id = se.provider_dataset_id
    WHERE sl.feature_id = s.feature_id
      AND hd.provider = {_literal(_HERITAGE_PROVIDER)}
      AND hd.dataset_key IN ({heritage_datasets})
) AS h ON true
LEFT JOIN feature.place_wikipedia_matches AS m ON m.feature_id = s.feature_id
ORDER BY s.feature_id
"""
    rows = (await session.execute(text(sql))).mappings().all()
    return [
        WikipediaScopePlace(
            feature_id=str(row["feature_id"]),
            name=str(row["name"]),
            lon=None if row["lon"] is None else float(row["lon"]),
            lat=None if row["lat"] is None else float(row["lat"]),
            address_text=row["address_text"],
            heritage_key=row["heritage_key"],
            has_description=bool(row["has_description"]),
            state=row["state"],
            reason=row["reason"],
            place_fingerprint=row["place_fingerprint"],
            rule_version=row["rule_version"],
            decided_at=row["decided_at"],
            wikidata_qid=row["wikidata_qid"],
            revision_id=None if row["revision_id"] is None else int(row["revision_id"]),
            blocked_qids=frozenset(str(qid) for qid in row["blocked_qids"] or ()),
            demotion_observed_at=row["demotion_observed_at"],
            recheck_requested=bool(row["recheck_requested"]),
        )
        for row in rows
    ]


@dataclass(frozen=True, slots=True)
class WikipediaMatchWrite:
    """판정 한 건의 기록. 요약은 여기서 쓰지 않는다 — 매칭된 문서의 요약은 신선도 확인
    (:func:`apply_wikipedia_freshness`)만 쓴다. 같은 (QID, 제목)으로 ``matched``가 이어지면 저장된
    요약을 지키고, 그 밖에는 비운다."""

    feature_id: str
    state: Literal["matched", "ambiguous", "unmatched"]
    reason: str
    wikidata_qid: str | None
    article_title: str | None
    place_name: str
    place_fingerprint: str
    rule_version: str
    evidence: Mapping[str, Any]
    match_method: Literal["identifier", "exact_name"] | None = None


RecordOutcome = Literal[
    "recorded", "demotion_pending", "blocked", "took_qid", "qid_taken", "qid_conflict"
]
"""기록 결과 — ``demotion_pending``은 matched 강등의 첫 관측이라 아무것도 바꾸지 않았다는 뜻이다."""

_CLAIM_REASONS: Final = ("qid_taken", "qid_conflict")
"""``ambiguous``인데 노리던 QID·판정 방법·제목을 남기는 사유(QID 충돌 판정이 다시 읽는다)."""


_OWN_ROW_SQL: Final = """
SELECT m.state, m.reason, m.match_method, m.wikidata_qid, m.article_title,
       m.place_fingerprint, m.rule_version, m.demotion_observed_at,
       EXISTS (
           SELECT 1 FROM feature.place_wikipedia_blocks AS b
           WHERE b.feature_id = m.feature_id AND b.wikidata_qid = m.wikidata_qid
       ) AS stored_blocked
FROM feature.place_wikipedia_matches AS m
WHERE m.feature_id = CAST(:feature_id AS uuid)
FOR UPDATE OF m
"""

_BLOCKED_SQL: Final = """
SELECT EXISTS (
    SELECT 1 FROM feature.place_wikipedia_blocks
    WHERE feature_id = CAST(:feature_id AS uuid) AND wikidata_qid = :qid
)
"""

_PENDING_DEMOTION_SQL: Final = """
UPDATE feature.place_wikipedia_matches
SET demotion_observed_at = now(),
    evidence = evidence || jsonb_build_object('pending_demotion', CAST(:pending AS jsonb))
WHERE feature_id = CAST(:feature_id AS uuid)
"""

_CONTENDERS_SQL: Final = """
SELECT feature_id::text AS feature_id, state, match_method
FROM feature.place_wikipedia_matches
WHERE wikidata_qid = :qid
  AND feature_id <> CAST(:feature_id AS uuid)
  AND (state = 'matched' OR reason IN ('qid_taken', 'qid_conflict'))
ORDER BY feature_id
FOR UPDATE
"""

_DEMOTE_CONTENDER_SQL: Final = """
UPDATE feature.place_wikipedia_matches
SET state = 'ambiguous', reason = :reason,
    summary = NULL, revision_id = NULL, revision_timestamp = NULL, summary_fetched_at = NULL,
    checked_at = NULL, demotion_observed_at = NULL, empty_intro_observed_at = NULL,
    evidence = evidence || jsonb_build_object(CAST(:reason AS text), jsonb_build_object(
        'qid', CAST(:qid AS text), 'by_feature_id', CAST(:by AS text))),
    decided_at = now()
WHERE feature_id = CAST(:feature_id AS uuid)
"""

_REQUEST_RECHECK_SQL: Final = """
UPDATE feature.place_wikipedia_matches
SET recheck_requested = true
WHERE wikidata_qid = :qid
  AND feature_id <> CAST(:feature_id AS uuid)
  AND state = 'ambiguous'
  AND reason IN ('qid_taken', 'qid_conflict')
"""

_UPSERT_SQL: Final = """
INSERT INTO feature.place_wikipedia_matches AS t (
    feature_id, state, reason, match_method, wikidata_qid, article_title, place_name,
    place_fingerprint, rule_version, evidence, decided_at, recheck_requested
) VALUES (
    CAST(:feature_id AS uuid), :state, :reason, :method, :qid, :title, :place_name,
    :fingerprint, :rule_version, CAST(:evidence AS jsonb), now(), false
)
ON CONFLICT (feature_id) DO UPDATE SET
    state = EXCLUDED.state,
    reason = EXCLUDED.reason,
    match_method = EXCLUDED.match_method,
    wikidata_qid = EXCLUDED.wikidata_qid,
    article_title = EXCLUDED.article_title,
    place_name = EXCLUDED.place_name,
    place_fingerprint = EXCLUDED.place_fingerprint,
    rule_version = EXCLUDED.rule_version,
    evidence = EXCLUDED.evidence,
    decided_at = EXCLUDED.decided_at,
    recheck_requested = false,
    demotion_observed_at = NULL,
    summary = CASE WHEN :keep THEN t.summary END,
    revision_id = CASE WHEN :keep THEN t.revision_id END,
    revision_timestamp = CASE WHEN :keep THEN t.revision_timestamp END,
    summary_fetched_at = CASE WHEN :keep THEN t.summary_fetched_at END,
    checked_at = CASE WHEN :keep THEN t.checked_at END,
    empty_intro_observed_at = CASE WHEN :keep THEN t.empty_intro_observed_at END
"""


async def record_wikipedia_match(
    session: AsyncSession, write: WikipediaMatchWrite
) -> RecordOutcome:
    """판정 한 건을 기록한다(호출자 transaction 안).

    1. 차단 — ``matched``인데 (장소, QID)가 차단 목록에 있으면 ``unmatched(blocked)``로 쓴다.
    2. 두 번 관측 — 저장 행이 같은 입력(지문·규칙 판)의 ``matched``이고 그 QID가 차단되지 않았는데,
       새 판정이 같은 (QID, 제목)의 ``matched``가 아니면 **첫 관측은 표시만 한다**
       (``demotion_pending`` — 상태·요약 그대로). 다음 run에서 또 그렇게 관측되면 바꾼다. 일시적인
       원천 흔들림(후보 누락·Wikidata 편집 중)이 공개 요약을 지우지 않게 한다.
    3. 한 문서 = 한 장소 — ``matched``면 같은 QID를 노리는 다른 행과 판정 방법 강도로 겨룬다
       (:func:`~kortravelmap.core.wikipedia_match.resolve_qid_conflict`).
    4. 노리던 QID를 놓으면, 그 QID 때문에 ``ambiguous``가 된 다른 장소에 재판정을 요청한다.
    """
    if write.state == "matched" and (
        write.wikidata_qid is None or write.article_title is None or write.match_method is None
    ):
        raise ValueError("matched 판정에는 QID·문서 제목·판정 방법이 있어야 한다")
    params = {"feature_id": write.feature_id}
    own = (await session.execute(text(_OWN_ROW_SQL), params)).mappings().first()
    state: str = write.state
    reason = write.reason
    method: str | None = write.match_method
    qid = write.wikidata_qid
    title = write.article_title
    evidence: dict[str, Any] = dict(write.evidence)
    outcome: RecordOutcome = "recorded"

    if state == "matched":
        blocked = (
            await session.execute(text(_BLOCKED_SQL), {**params, "qid": qid})
        ).scalar_one()
        if blocked:
            evidence["blocked_qid"] = qid
            state, reason, method, qid, title = "unmatched", "blocked", None, None, None
            outcome = "blocked"

    same_match = (
        own is not None
        and own["state"] == "matched"
        and state == "matched"
        and own["wikidata_qid"] == qid
        and own["article_title"] == title
    )
    if (
        own is not None
        and own["state"] == "matched"
        and not same_match
        and outcome != "blocked"
        and not own["stored_blocked"]
        and own["place_fingerprint"] == write.place_fingerprint
        and own["rule_version"] == write.rule_version
        and own["demotion_observed_at"] is None
    ):
        pending = {"state": state, "reason": reason, "qid": qid, "title": title}
        await session.execute(
            text(_PENDING_DEMOTION_SQL),
            {**params, "pending": json.dumps(pending, ensure_ascii=False, sort_keys=True)},
        )
        return "demotion_pending"

    if state == "matched" and qid is not None and method is not None:
        contenders = (
            (await session.execute(text(_CONTENDERS_SQL), {**params, "qid": qid}))
            .mappings()
            .all()
        )
        verdict = resolve_qid_conflict(method, [str(row["match_method"]) for row in contenders])
        if verdict == "take":
            for row in contenders:
                await session.execute(
                    text(_DEMOTE_CONTENDER_SQL),
                    {
                        "feature_id": row["feature_id"],
                        "reason": "qid_taken",
                        "qid": qid,
                        "by": write.feature_id,
                    },
                )
            outcome = "took_qid" if contenders else "recorded"
        elif verdict == "conflict":
            mine = MATCH_METHOD_STRENGTH.get(method, 0)
            rivals = [
                row
                for row in contenders
                if row["state"] == "matched"
                and MATCH_METHOD_STRENGTH.get(str(row["match_method"]), 0) == mine
            ]
            for row in rivals:
                await session.execute(
                    text(_DEMOTE_CONTENDER_SQL),
                    {
                        "feature_id": row["feature_id"],
                        "reason": "qid_conflict",
                        "qid": qid,
                        "by": write.feature_id,
                    },
                )
            evidence["qid_conflict"] = {
                "qid": qid,
                "with_feature_ids": [str(row["feature_id"]) for row in contenders],
            }
            state, reason = "ambiguous", "qid_conflict"
            outcome = "qid_conflict"
        else:
            evidence["qid_taken"] = {
                "qid": qid,
                "by_feature_ids": [str(row["feature_id"]) for row in contenders],
            }
            state, reason = "ambiguous", "qid_taken"
            outcome = "qid_taken"

    claims = state == "matched" or reason in _CLAIM_REASONS
    keep = (
        own is not None
        and own["state"] == "matched"
        and state == "matched"
        and own["wikidata_qid"] == qid
        and own["article_title"] == title
    )
    await session.execute(
        text(_UPSERT_SQL),
        {
            **params,
            "state": state,
            "reason": reason,
            "method": method if claims else None,
            "qid": qid if claims else None,
            "title": title if claims else None,
            "place_name": write.place_name,
            "fingerprint": write.place_fingerprint,
            "rule_version": write.rule_version,
            "evidence": json.dumps(bound_evidence(evidence), ensure_ascii=False, sort_keys=True),
            "keep": keep,
        },
    )
    old_claim = None if own is None else own["wikidata_qid"]
    new_claim = qid if claims else None
    if old_claim is not None and old_claim != new_claim:
        await session.execute(text(_REQUEST_RECHECK_SQL), {**params, "qid": old_claim})
    return outcome


@dataclass(frozen=True, slots=True)
class WikipediaMatchedArticle:
    """신선도 확인 대상 — ``matched`` 행 하나의 문서와 저장된 판."""

    feature_id: str
    wikidata_qid: str
    article_title: str
    revision_id: int | None


async def list_wikipedia_matched_articles(session: AsyncSession) -> list[WikipediaMatchedArticle]:
    """``matched`` 행 전부(제목 순 — 묶음 호출이 같은 순서로 돈다)."""
    rows = (
        (
            await session.execute(
                text(
                    "SELECT feature_id::text AS feature_id, wikidata_qid, article_title, "
                    "revision_id FROM feature.place_wikipedia_matches "
                    "WHERE state = 'matched' ORDER BY article_title, feature_id"
                )
            )
        )
        .mappings()
        .all()
    )
    return [
        WikipediaMatchedArticle(
            feature_id=str(row["feature_id"]),
            wikidata_qid=str(row["wikidata_qid"]),
            article_title=str(row["article_title"]),
            revision_id=None if row["revision_id"] is None else int(row["revision_id"]),
        )
        for row in rows
    ]


@dataclass(frozen=True, slots=True)
class WikipediaFreshnessUpdate:
    """매칭된 문서 하나의 신선도 기록.

    - ``touch`` — 저장한 판이 최신이다(확인 시각만).
    - ``set`` — 새 판의 요약(``summary`` 필수).
    - ``clear`` — 삭제·넘겨주기(확정 관측): 요약을 지우고 재판정을 요청한다.
    - ``empty_intro`` — 묵은 새 판의 도입부가 비었다: 첫 관측은 표시만, 두 번째에 요약을 지운다.
    """

    feature_id: str
    wikidata_qid: str
    article_title: str
    action: Literal["touch", "set", "clear", "empty_intro"]
    summary: WikipediaVisitorSupplement | None = None
    reason: str | None = None


_FRESHNESS_GUARD: Final = """
WHERE feature_id = CAST(:feature_id AS uuid)
  AND state = 'matched' AND wikidata_qid = :qid AND article_title = :title
"""

_FRESHNESS_SQL: Final[Mapping[str, str]] = {
    "touch": "UPDATE feature.place_wikipedia_matches SET checked_at = now()" + _FRESHNESS_GUARD,
    "set": """
UPDATE feature.place_wikipedia_matches
SET summary = CAST(:summary AS jsonb), revision_id = :revision_id,
    revision_timestamp = :revision_timestamp, summary_fetched_at = :retrieved_at,
    checked_at = now(), empty_intro_observed_at = NULL
"""
    + _FRESHNESS_GUARD,
    "clear": """
UPDATE feature.place_wikipedia_matches
SET summary = NULL, revision_id = NULL, revision_timestamp = NULL, summary_fetched_at = NULL,
    checked_at = now(), empty_intro_observed_at = NULL, recheck_requested = true,
    evidence = evidence || jsonb_build_object('article_gone',
        jsonb_build_object('reason', CAST(:reason AS text), 'observed_at', now()))
"""
    + _FRESHNESS_GUARD,
    "empty_intro": """
UPDATE feature.place_wikipedia_matches
SET checked_at = now(),
    empty_intro_observed_at = COALESCE(empty_intro_observed_at, now()),
    summary = CASE WHEN empty_intro_observed_at IS NULL THEN summary END,
    revision_id = CASE WHEN empty_intro_observed_at IS NULL THEN revision_id END,
    revision_timestamp = CASE WHEN empty_intro_observed_at IS NULL THEN revision_timestamp END,
    summary_fetched_at = CASE WHEN empty_intro_observed_at IS NULL THEN summary_fetched_at END
"""
    + _FRESHNESS_GUARD,
}


async def apply_wikipedia_freshness(
    session: AsyncSession, update: WikipediaFreshnessUpdate
) -> bool:
    """신선도 확인 결과를 기록한다 → 행을 바꿨는가(그사이 판정이 바뀌었으면 ``False``)."""
    params: dict[str, Any] = {
        "feature_id": update.feature_id,
        "qid": update.wikidata_qid,
        "title": update.article_title,
    }
    if update.action == "set":
        summary = update.summary
        if summary is None:
            raise ValueError("action=set에는 요약이 있어야 한다")
        if summary.wikidata_id != update.wikidata_qid:
            raise ValueError("요약의 QID가 판정 QID와 다르다")
        params.update(
            {
                "summary": summary.model_dump_json(),
                "revision_id": summary.revision_id,
                "revision_timestamp": summary.revision_timestamp,
                "retrieved_at": summary.retrieved_at,
            }
        )
    elif update.action == "clear":
        params["reason"] = update.reason or "missing"
    result = await session.execute(text(_FRESHNESS_SQL[update.action]), params)
    return bool(getattr(result, "rowcount", 0))


async def prune_wikipedia_matches(session: AsyncSession) -> int:
    """대상에서 빠진(비공개·삭제·원천 변경) 장소의 판정 행을 지운다 → 지운 수.

    관리자 차단 목록은 남긴다(파생 데이터가 아니라 운영자 결정이다).
    """
    sql = f"""
WITH {_scope_cte_sql()}
DELETE FROM feature.place_wikipedia_matches AS m
WHERE NOT EXISTS (SELECT 1 FROM scope AS s WHERE s.feature_id = m.feature_id)
"""
    result = await session.execute(text(sql))
    return int(getattr(result, "rowcount", 0) or 0)


async def purge_wikipedia_matches(session: AsyncSession) -> int:
    """kill switch — 판정·요약을 전부 지운다 → 지운 수. 관리자 차단 목록은 남긴다."""
    result = await session.execute(text("DELETE FROM feature.place_wikipedia_matches"))
    return int(getattr(result, "rowcount", 0) or 0)


@dataclass(frozen=True, slots=True)
class WikipediaSupplementRead:
    """공개 상세가 읽는 요약 한 건과 ETag용 digest."""

    supplement: WikipediaVisitorSupplement
    digest: str


def _read_sql() -> str:
    methods = ", ".join(_literal(method) for method in PUBLIC_MATCH_METHODS)
    return f"""
SELECT m.summary, m.revision_id, m.summary_fetched_at
FROM feature.place_wikipedia_matches AS m
JOIN feature.public_features AS f ON f.feature_id = m.feature_id
JOIN feature.feature_primary_sources AS ps ON ps.feature_id = m.feature_id
JOIN provider_sync.provider_datasets AS pd ON pd.provider_dataset_id = ps.provider_dataset_id
WHERE m.feature_id = CAST(:feature_id AS uuid)
  AND m.state = 'matched'
  AND m.summary IS NOT NULL
  AND m.rule_version = :rule_version
  AND m.match_method IN ({methods})
  AND m.place_name = f.name
  AND f.kind = 'place'
  AND (pd.provider, pd.dataset_key) IN ({_scope_values_sql()})
  AND NOT EXISTS (
      SELECT 1 FROM feature.place_wikipedia_blocks AS b
      WHERE b.feature_id = m.feature_id AND b.wikidata_qid = m.wikidata_qid
  )
"""


async def read_wikipedia_supplement(
    session: AsyncSession, feature_id: str
) -> WikipediaSupplementRead | None:
    """공개 상세용 요약(없으면 ``None``).

    공개 조건(ADR-131 §1·§4): 지금 규칙 판의 ``matched``, 공개 판정 방법(식별자·정확 일치),
    공개·대상 범위 place, 판정 때 이름이 지금 이름과 같음, 관리자 차단 아님. 저장값이 모델에
    맞지 않으면 경고 후 ``None``(500 대신).
    """
    row = (
        (
            await session.execute(
                text(_read_sql()),
                {"feature_id": feature_id, "rule_version": WIKIPEDIA_MATCH_RULE_VERSION},
            )
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    try:
        supplement = WikipediaVisitorSupplement.model_validate(row["summary"])
    except ValidationError as exc:
        _LOGGER.warning(
            "위키백과 보조 안내가 모델에 맞지 않아 비운다: feature_id=%s errors=%d",
            feature_id,
            exc.error_count(),
        )
        return None
    retrieved_at = row["summary_fetched_at"]
    marker = f"wikipedia|{row['revision_id']}|{retrieved_at.isoformat() if retrieved_at else ''}"
    digest = hashlib.sha256(marker.encode()).hexdigest()[:16]
    return WikipediaSupplementRead(supplement=supplement, digest=digest)
