"""``kortravelmap.infra.dedup_repo`` — dedup 후보 검토 큐 적재 raw SQL repository.

``core.dedup.find_dedup_candidates``가 만든 ``DedupCandidate``(cross-provider
중복 후보)를 ``ops.dedup_review_queue``에 upsert한다 (ADR-016, SPRINT-3 §2.5).
``infra/feature_repo.py``와 같은 설계 — raw SQL ``text()``(ADR-004), commit은
호출자 책임, idempotent upsert.

설계 원칙
---------
- **raw SQL ``text()``만** (ADR-004) — ``_SQL`` 상수로 모아 EXPLAIN 검증 친화.
- **commit은 호출자 책임** — transaction 경계는 오케스트레이션(client)이 잡는다.
- **점수 0~100 변환** — core.scoring 점수는 0.0~1.0, 큐 컬럼은 ``NUMERIC(5,2)``
  0~100 (``ck_dedup_scores``). ``round(score * 100, 2)``로 변환.
- **정본 키로 고정** — 큐의 두 컬럼은 uuid다. 후보를 만든 ``core.dedup``은 provider
  변환기가 준 legacy 주소만 알므로, 적재 직전에
  ``resolve_canonical_feature_ids``로 legacy·uuid 둘 다 받아 정본 uuid로 푼다
  (T-VN-39; weather/price 값 경로와 같은 규율).
- **순서 독립 pair** — 해석된 정본 uuid를 ``feature_id_a < feature_id_b``로
  canonicalize해 ``(a,b)``와 ``(b,a)``가 같은 큐 행으로 수렴한다. self-pair는 큐에
  넣지 않는다 — 서로 다른 두 참조가 같은 Feature를 가리키는 경우도 포함이다.
- **재스캔 안전 (검토 보존)** — canonical ``(feature_id_a, feature_id_b)`` 충돌 시
  ``status='pending'`` 행만 점수/제안 갱신. 운영자가 이미 accepted/rejected/
  merged/ignored한 행은 건드리지 않는다 (``DO UPDATE ... WHERE status='pending'``).
- **FK 선결** — ``feature_id_a/b``는 ``feature.features`` FK(CASCADE)라, 두 feature가
  먼저 적재돼 있어야 한다 (오케스트레이션: features 적재 → dedup 후보 적재).
- **진입 규칙·점수 기준 시각·적격성** (2026-11-30, alembic 468) — upsert는 후보를 올린 scope
  규칙(``match_rule``·``max_distance_m``·``include_auto_merge``,
  ``core.dedup.DedupAdmissionRule``)을 행에 남기고, 점수를 쓸 때마다 ``scored_at``(그
  점수를 현재 데이터로 계산한 시각)과 ``eligibility``(그때 그 규칙을 만족했는가)를 같이
  쓴다. pending 동안 받은 가장 높은 점수를 ``peak_total_score``·``peak_scored_at``에 남긴다
  (회귀 흔적). refresh가 다시 내보내지 않은 pending 행은
  **닫지 않고** :func:`apply_dedup_rescores`가 같은 규칙으로 다시 매긴다 — 관리자 검토
  기록을 지우지 않고, 일시적 데이터 변화로 닫혔다 다시 열리는 flap도 없다.
  ``decision_reason``은 알고리즘 제안일 뿐 규칙 기억이 아니다.

ADR 참조
--------
- ADR-002 — async-only
- ADR-004 — ORM 매핑만, 쿼리는 raw SQL ``text()``
- ADR-016 — Record Linkage 점수 + ``ops.dedup_review_queue``
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Final, Literal

from sqlalchemy import text

from kortravelmap.core.dedup import (
    DEDUP_SCORE_REGRESSION_POINTS,
    ROUTE_OVERLAP_RULE,
    DedupAdmissionRule,
    DedupPoint,
    region_address,
)
from kortravelmap.dto import Coordinate, EventDetail
from kortravelmap.infra.canonical_feature_ids import resolve_canonical_feature_ids
from kortravelmap.infra.dedup_refresh_repo import dedup_eligible_feature_sql

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence
    from datetime import datetime

    from sqlalchemy.ext.asyncio import AsyncSession

    from kortravelmap.core.dedup import DedupCandidate

__all__ = [
    "DEFAULT_ADMISSION_RULE",
    "DedupEligibility",
    "DedupQueueResult",
    "DedupRescore",
    "DedupScoreRegression",
    "StaleDedupReview",
    "apply_dedup_rescores",
    "enqueue_dedup_candidate",
    "enqueue_dedup_candidates",
    "list_stale_dedup_reviews",
    "pending_dedup_reviews",
    "queue_score",
    "score_regression",
]

DedupEligibility = Literal[
    "eligible", "below_threshold", "auto_merge_band_excluded", "feature_ineligible"
]
"""``ops.dedup_review_queue.eligibility`` 값(alembic 468, ``ck_dedup_eligibility``).

- ``eligible`` — 마지막 채점(``scored_at``)에서 그 행의 진입 규칙을 만족했다.
- ``below_threshold`` — 두 Feature는 dedup 대상인데 지금 데이터로는 진입 규칙을 만족하지 않는다
  (점수 문턱·이름 규칙·반경·종류·행사 회차 — ``core.dedup.DedupRuleVerdict``). 관리자 UI는
  "후보 규칙 미달"로 구분한다.
- ``auto_merge_band_excluded`` — 점수가 자동 병합 밴드(85점 이상)로 올랐는데 그 행의 규칙이 그
  밴드를 큐에 올리지 않는다(``include_auto_merge=False``). 미달이 아니라 강한 중복이다 — 관리자
  UI는 "자동 병합 점수대"로 구분한다(#1591 N3).
- ``feature_ineligible`` — 한쪽 이상이 dedup 대상 자격(활성·공개·유효·primary source, 점 규칙은
  좌표까지)을 잃었다.

``NULL``은 판정하지 않았다는 뜻이다 — 선형 겹침 규칙 행(upsert·재채점 모두 ``NULL`` — 점 두 개로는
그 규칙을 다시 볼 수 없다), 진입 규칙 기록이 없는 행(468 이전)이 너그러운 해석을 통과했을 때, 열
도입 전 점수."""


# ─── SQL 상수 (EXPLAIN 검증 대상) ───────────────────────────────────────────

# status 기본 'pending'. 충돌 시 pending 행만 점수/제안 갱신 (검토 완료 행 보존).
# RETURNING (xmax = 0): INSERT면 true(신규), DO UPDATE면 false(갱신).
# WHERE로 update가 스킵되면 RETURNING row 자체가 없음 → skipped (이미 검토됨).
# 후보는 방금 진입 규칙을 통과했으므로 적격성은 'eligible'이다 — 선형 겹침 규칙만 재채점과 같게
# NULL(판정 안 함)이다(:eligibility가 그 값을 싣는다). 최고점은 GREATEST로만 올린다(SET의 오른쪽은
# 모두 갱신 전 행을 본다). prior CTE는 같은 문장의 snapshot이라 갱신 전 점수를 돌려준다 — 하락
# 보고(``regressions``)용이다. refresh는 동시에 하나만 돌아 그 사이 다른 점수 쓰기가 없다.
_UPSERT_DEDUP_SQL: Final[str] = """
WITH prior AS (
    SELECT total_score
    FROM ops.dedup_review_queue
    WHERE feature_id_a = CAST(:feature_id_a AS uuid)
      AND feature_id_b = CAST(:feature_id_b AS uuid)
)
INSERT INTO ops.dedup_review_queue (
    feature_id_a, feature_id_b,
    total_score, name_score, spatial_score, category_score,
    status, decision_reason, scored_at, eligibility,
    match_rule, max_distance_m, include_auto_merge, peak_total_score, peak_scored_at
) VALUES (
    CAST(:feature_id_a AS uuid), CAST(:feature_id_b AS uuid),
    :total_score, :name_score, :spatial_score, :category_score,
    'pending', :decision_reason, now(), CAST(:eligibility AS text),
    CAST(:match_rule AS text), CAST(:max_distance_m AS double precision),
    CAST(:include_auto_merge AS boolean), :total_score, now()
)
ON CONFLICT (feature_id_a, feature_id_b) DO UPDATE SET
    peak_scored_at = CASE
        WHEN EXCLUDED.total_score > GREATEST(
            ops.dedup_review_queue.peak_total_score, ops.dedup_review_queue.total_score
        )
        THEN now()
        ELSE ops.dedup_review_queue.peak_scored_at
    END,
    peak_total_score = GREATEST(
        ops.dedup_review_queue.peak_total_score,
        ops.dedup_review_queue.total_score,
        EXCLUDED.total_score
    ),
    total_score = EXCLUDED.total_score,
    name_score = EXCLUDED.name_score,
    spatial_score = EXCLUDED.spatial_score,
    category_score = EXCLUDED.category_score,
    decision_reason = EXCLUDED.decision_reason,
    scored_at = EXCLUDED.scored_at,
    eligibility = EXCLUDED.eligibility,
    match_rule = EXCLUDED.match_rule,
    max_distance_m = EXCLUDED.max_distance_m,
    include_auto_merge = EXCLUDED.include_auto_merge
WHERE ops.dedup_review_queue.status = 'pending'
RETURNING
    CAST(review_id AS text) AS review_id,
    (xmax = 0) AS inserted,
    (SELECT total_score FROM prior) AS prior_total_score
"""

# 이번 refresh가 다시 내보내지 않은(= 점수 기준 시각이 refresh 시작 전인) pending 행 한 묶음.
# keyset은 review_id — 쓰기가 scored_at을 바꿔 행이 이 집합에서 빠지므로 OFFSET은 쓸 수 없다.
# 두 Feature의 dedup 자격은 refresh 쓰기 직전 재확인과 같은 술어로 본다 — 선형 겹침 규칙은 그
# 읽기 SQL처럼 대표점(coord)을 요구하지 않는다(``features_eligible_without_coord``).
_STALE_DEDUP_REVIEWS_SQL: Final[str] = f"""
SELECT
    CAST(q.review_id AS text) AS review_id,
    q.decision_reason,
    q.total_score,
    q.match_rule, q.max_distance_m, q.include_auto_merge,
    CAST(fa.feature_id AS text) AS feature_id_a,
    fa.name AS name_a, fa.category AS category_a, fa.kind AS kind_a,
    fa.address ->> 'sido_name' AS sido_name_a, fa.address ->> 'sigungu_name' AS sigungu_name_a,
    x_extension.ST_X(fa.coord) AS lon_a, x_extension.ST_Y(fa.coord) AS lat_a,
    ea.event_kind AS event_kind_a, ea.starts_on AS starts_on_a, ea.ends_on AS ends_on_a,
    ea.venue_name AS venue_name_a,
    CAST(fb.feature_id AS text) AS feature_id_b,
    fb.name AS name_b, fb.category AS category_b, fb.kind AS kind_b,
    fb.address ->> 'sido_name' AS sido_name_b, fb.address ->> 'sigungu_name' AS sigungu_name_b,
    x_extension.ST_X(fb.coord) AS lon_b, x_extension.ST_Y(fb.coord) AS lat_b,
    eb.event_kind AS event_kind_b, eb.starts_on AS starts_on_b, eb.ends_on AS ends_on_b,
    eb.venue_name AS venue_name_b,
    ({dedup_eligible_feature_sql("fa")} AND {dedup_eligible_feature_sql("fb")})
        AS features_eligible,
    ({dedup_eligible_feature_sql("fa", require_coord=False)}
     AND {dedup_eligible_feature_sql("fb", require_coord=False)})
        AS features_eligible_without_coord
FROM ops.dedup_review_queue AS q
JOIN feature.features AS fa ON fa.feature_id = q.feature_id_a
JOIN feature.features AS fb ON fb.feature_id = q.feature_id_b
LEFT JOIN feature.feature_events AS ea ON ea.feature_id = q.feature_id_a
LEFT JOIN feature.feature_events AS eb ON eb.feature_id = q.feature_id_b
WHERE q.status = 'pending'
  AND (q.scored_at IS NULL OR q.scored_at < CAST(:scored_before AS timestamptz))
  AND (
    CAST(:after_review_id AS uuid) IS NULL
    OR q.review_id > CAST(:after_review_id AS uuid)
  )
ORDER BY q.review_id
LIMIT CAST(:limit AS integer)
"""

# 재채점 한 묶음을 한 문장으로 쓴다. 다시 읽은 뒤 사이에 관리자가 판정했거나(status) 다른
# 경로가 더 새 점수를 썼으면(scored_at) 그 행은 건너뛴다 — 읽기와 쓰기는 다른 transaction이다.
# decision_reason은 적격일 때만 지금 규칙의 제안으로 바꾸고, 아니면 기존 값을 둔다(COALESCE).
# 진입 규칙 열은 건드리지 않는다(그것은 refresh가 다시 내보낼 때만 바뀐다). 실제로 쓴 행만 돌려준다.
_APPLY_DEDUP_RESCORES_SQL: Final[str] = """
UPDATE ops.dedup_review_queue AS q
SET peak_scored_at = CASE
        WHEN v.total_score > GREATEST(q.peak_total_score, q.total_score) THEN now()
        ELSE q.peak_scored_at
    END,
    peak_total_score = GREATEST(q.peak_total_score, q.total_score, v.total_score),
    total_score = v.total_score,
    name_score = v.name_score,
    spatial_score = v.spatial_score,
    category_score = v.category_score,
    decision_reason = COALESCE(v.decision_reason, q.decision_reason),
    eligibility = v.eligibility,
    scored_at = now()
FROM unnest(
    CAST(:review_ids AS uuid[]),
    CAST(:total_scores AS numeric[]),
    CAST(:name_scores AS numeric[]),
    CAST(:spatial_scores AS numeric[]),
    CAST(:category_scores AS numeric[]),
    CAST(:decision_reasons AS text[]),
    CAST(:eligibilities AS text[])
) AS v(
    review_id, total_score, name_score, spatial_score, category_score,
    decision_reason, eligibility
)
WHERE q.review_id = v.review_id
  AND q.status = 'pending'
  AND (q.scored_at IS NULL OR q.scored_at < CAST(:scored_before AS timestamptz))
RETURNING CAST(q.review_id AS text) AS review_id
"""

# pending 후보 조회 — idx_dedup_status_score (status, total_score DESC) 사용.
_PENDING_DEDUP_SQL: Final[str] = """
SELECT
    review_id,
    -- T-VN-39: 두 컬럼은 uuid다. 이 함수는 dict를 그대로 돌려주고 상위가
    -- JSON으로 직렬화하므로 경계에서 text로 고정한다 — 짝인
    -- `pending_enrichment_reviews`가 이미 같은 처방을 쓴다.
    CAST(feature_id_a AS text) AS feature_id_a,
    CAST(feature_id_b AS text) AS feature_id_b,
    total_score, name_score, spatial_score, category_score,
    status, decision_reason, created_at
FROM ops.dedup_review_queue
WHERE status = 'pending'
ORDER BY total_score DESC, review_id
LIMIT :limit
"""

# 0~100 NUMERIC(5,2) score 컬럼 — 조회 시 Decimal → float 변환 (JSON 친화).
_SCORE_COLUMNS: Final[tuple[str, ...]] = (
    "total_score",
    "name_score",
    "spatial_score",
    "category_score",
)


DedupWritePath = Literal["upsert", "rescore"]
"""큐 점수를 쓴 경로 — ``upsert``(refresh가 다시 내보낸 쌍)·``rescore``(다시 내보내지 않은 행)."""


@dataclass(frozen=True)
class DedupScoreRegression:
    """큐 점수가 회귀 문턱(``DEDUP_SCORE_REGRESSION_POINTS``, F7과 같은 10점) 이상 떨어진 쓰기."""

    review_id: str
    score_before: float
    score_after: float
    path: DedupWritePath

    @property
    def drop(self) -> float:
        return round(self.score_before - self.score_after, 2)


def score_regression(
    review_id: str,
    score_before: float | None,
    score_after: float,
    path: DedupWritePath,
) -> DedupScoreRegression | None:
    """쓰기 한 건이 회귀면 그 기록, 아니면 ``None``(새 행·문턱 미만 하락·상승)."""
    if score_before is None or score_before - score_after < DEDUP_SCORE_REGRESSION_POINTS:
        return None
    return DedupScoreRegression(
        review_id=review_id, score_before=score_before, score_after=score_after, path=path
    )


@dataclass(frozen=True)
class DedupQueueResult:
    """``enqueue_dedup_candidates`` 적재 결과 카운트.

    - ``candidates_total`` — 입력 후보 수.
    - ``inserted`` — 신규 큐 등록.
    - ``updated`` — 기존 pending 행 점수/제안 갱신 (재스캔).
    - ``skipped`` — 이미 검토된 행(status != pending) → 보존 (점수 갱신 안 함).
    - ``regressions`` — 갱신한 pending 행 중 점수가 회귀 문턱 이상 떨어진 행 전부(#1591 N1).
    """

    candidates_total: int = 0
    inserted: int = 0
    updated: int = 0
    skipped: int = 0
    regressions: tuple[DedupScoreRegression, ...] = ()


def _canonical_pair(feature_id_a: str, feature_id_b: str) -> tuple[str, str] | None:
    """검토 큐 저장용 feature pair를 순서 독립 key로 정규화한다.

    **인자는 정본 uuid의 canonical 소문자 표기다.** 큐 컬럼이 uuid이고
    ``ck_dedup_pair_order``가 ``feature_id_a < feature_id_b``를 uuid 순서로
    검사하므로, 여기서 매기는 순서도 같아야 한다 — canonical 표기는 하이픈
    위치가 고정이고 16진수는 ASCII 순서가 바이트 순서와 같아서 문자열 비교가
    uuid 비교와 일치한다.
    """
    if feature_id_a == feature_id_b:
        return None
    return (
        (feature_id_a, feature_id_b)
        if feature_id_a < feature_id_b
        else (feature_id_b, feature_id_a)
    )


async def _canonical_ids_for(
    session: AsyncSession, candidates: Sequence[DedupCandidate]
) -> Mapping[str, str]:
    """후보들이 든 참조를 **한 번에** 정본 uuid로 푼다 (왕복 2회 고정).

    T-VN-39 전 이 repo는 후보가 든 문자열을 그대로 uuid 컬럼에 넣었다. 그런데
    후보를 만드는 ``core.dedup``은 provider 변환기가 준 legacy 주소밖에 알지
    못하므로, 재키 뒤 운영 경로는 전부 22P02였다 — weather/price 값 경로와
    **같은 부류이고 같은 처방**이다.

    미해석 참조는 조용히 넘기지 않는다. 그대로 두면 FK 위반으로 죽는데 그 오류는
    어느 참조가 문제인지 말하지 않고, 이 repo의 계약("features 적재 후 호출")이
    깨졌다는 사실 자체가 호출자가 알아야 할 정보다.
    """
    refs = [
        ref
        for candidate in candidates
        for ref in (candidate.feature_id_a, candidate.feature_id_b)
    ]
    return await resolve_canonical_feature_ids(session, refs)


def _rule_params(rule: DedupAdmissionRule) -> dict[str, Any]:
    """진입 규칙 → 큐 열. 선형 겹침은 반경·밴드를 갖지 않는다(``ck_..._admission_rule``)."""
    if rule.match == "route_overlap":
        return {"match_rule": rule.match, "max_distance_m": None, "include_auto_merge": None}
    return {
        "match_rule": rule.match,
        "max_distance_m": rule.max_distance_m,
        "include_auto_merge": rule.include_auto_merge,
    }


def _candidate_params(
    candidate: DedupCandidate, canonical: Mapping[str, str], rule: DedupAdmissionRule
) -> dict[str, Any] | None:
    """``DedupCandidate`` → ``_UPSERT_DEDUP_SQL`` bind params.

    core.scoring 점수(0.0~1.0)를 큐 컬럼(0~100 NUMERIC)으로 ``×100`` 변환.
    ``decision_reason``에는 알고리즘 제안(auto_merge/manual_review)을 보관하고, 후보를 올린 규칙은
    진입 규칙 열에 남긴다. 적격성은 ``eligible``이고 선형 겹침만 재채점과 같게 ``NULL``이다.

    self-pair 판정은 **해석 후**에 한다 — 서로 다른 두 참조(legacy alias와 그
    정본 uuid)가 같은 Feature를 가리킬 수 있고, 그것은 큐에 넣을 쌍이 아니다.
    """
    pair = _canonical_pair(
        canonical[candidate.feature_id_a], canonical[candidate.feature_id_b]
    )
    if pair is None:
        return None
    feature_id_a, feature_id_b = pair
    return {
        "feature_id_a": feature_id_a,
        "feature_id_b": feature_id_b,
        "total_score": round(candidate.score * 100, 2),
        "name_score": round(candidate.name_score * 100, 2),
        "spatial_score": round(candidate.spatial_score * 100, 2),
        "category_score": round(candidate.category_score * 100, 2),
        "decision_reason": candidate.reason or candidate.decision,
        "eligibility": None if rule.match == "route_overlap" else "eligible",
        **_rule_params(rule),
    }


#: ``find_dedup_candidates`` 기본값과 같은 진입 규칙 — 점수, 반경 없음, 자동 병합 밴드 포함.
DEFAULT_ADMISSION_RULE: Final[DedupAdmissionRule] = DedupAdmissionRule()


async def enqueue_dedup_candidate(
    session: AsyncSession,
    candidate: DedupCandidate,
    *,
    rule: DedupAdmissionRule = DEFAULT_ADMISSION_RULE,
) -> str:
    """``DedupCandidate`` 하나를 ``ops.dedup_review_queue``에 upsert.

    Returns
    -------
    str
        ``"inserted"`` (신규) / ``"updated"`` (pending 행 점수 갱신) /
        ``"skipped"`` (이미 검토 완료된 행이라 보존).
    """
    canonical = await _canonical_ids_for(session, [candidate])
    outcome, _regression = await _upsert_candidate(session, candidate, canonical, rule)
    return outcome


async def _upsert_candidate(
    session: AsyncSession,
    candidate: DedupCandidate,
    canonical: Mapping[str, str],
    rule: DedupAdmissionRule,
) -> tuple[str, DedupScoreRegression | None]:
    """이미 해석된 정본 키 표를 받아 한 후보를 upsert한다 — (결과, 회귀면 그 기록)."""
    params = _candidate_params(candidate, canonical, rule)
    if params is None:
        return "skipped", None
    result = await session.execute(text(_UPSERT_DEDUP_SQL), params)
    row = result.first()
    if row is None:
        return "skipped", None
    if bool(row.inserted):
        return "inserted", None
    prior = row.prior_total_score
    regression = score_regression(
        str(row.review_id),
        float(prior) if prior is not None else None,
        float(params["total_score"]),
        "upsert",
    )
    return "updated", regression


async def enqueue_dedup_candidates(
    session: AsyncSession,
    candidates: Iterable[DedupCandidate],
    *,
    rule: DedupAdmissionRule = DEFAULT_ADMISSION_RULE,
) -> DedupQueueResult:
    """``DedupCandidate`` 다수를 같은 session(transaction)에서 순차 upsert.

    commit은 호출자 책임. FK상 두 feature(``feature_id_a/b``)가 먼저 적재돼
    있어야 한다 (오케스트레이션이 features 적재 후 호출). ``rule``은 이 후보들을 만든
    ``find_*_candidates`` 호출의 규칙이다 — 재채점이 그것을 그대로 다시 적용한다.
    """
    materialized = list(candidates)
    canonical = await _canonical_ids_for(session, materialized)
    inserted = updated = skipped = total = 0
    regressions: list[DedupScoreRegression] = []
    for candidate in materialized:
        total += 1
        outcome, regression = await _upsert_candidate(session, candidate, canonical, rule)
        if outcome == "inserted":
            inserted += 1
        elif outcome == "updated":
            updated += 1
        else:
            skipped += 1
        if regression is not None:
            regressions.append(regression)
    return DedupQueueResult(
        candidates_total=total,
        inserted=inserted,
        updated=updated,
        skipped=skipped,
        regressions=tuple(regressions),
    )


async def pending_dedup_reviews(
    session: AsyncSession, *, limit: int = 100
) -> list[dict[str, Any]]:
    """검토 대기(``status='pending'``) 후보 list — total_score 내림차순.

    운영자 검토 UI / 디버깅용. 점수 컬럼은 ``float``로 변환해 반환 (JSON 친화).
    DTO 매핑은 상위(client/debug-ui) 책임 — 본 repo는 raw row만.
    """
    rows = (
        await session.execute(text(_PENDING_DEDUP_SQL), {"limit": limit})
    ).mappings().all()
    result: list[dict[str, Any]] = []
    for row in rows:
        data = dict(row)
        for col in _SCORE_COLUMNS:
            value = data.get(col)
            if value is not None:
                data[col] = float(value)
        result.append(data)
    return result


# ─── 다시 내보내지 않은 pending 행 재채점 (2026-11-30) ───────────────────────


@dataclass(frozen=True)
class StaleDedupReview:
    """점수 기준 시각이 오래된 pending 큐 행 1건 — 두 Feature의 **현재** 값과 함께.

    ``feature_a``/``feature_b``는 ``core.dedup.DedupInput``을 만족한다(행사면 ``detail``이
    ``EventDetail``). ``features_eligible``은 두 Feature가 모두 dedup 대상 자격을 갖는가
    (``dedup_eligible_feature_sql``)다 — 선형 겹침 규칙이면 대표점(coord)을 요구하지 않는다.
    ``rule``은 행에 남은 진입 규칙(``None`` = 468 이전 기록 없음), ``total_score``는 지금 저장된
    점수(0~100)다.
    """

    review_id: str
    decision_reason: str | None
    total_score: float
    rule: DedupAdmissionRule | None
    feature_a: DedupPoint
    feature_b: DedupPoint
    features_eligible: bool


@dataclass(frozen=True)
class DedupRescore:
    """큐 행 1건에 쓸 재채점 결과. 점수는 core.scoring의 0.0~1.0이다(쓸 때 0~100으로 바꾼다).

    ``decision_reason``이 ``None``이면 큐의 기존 값을 둔다. ``score_before``는 읽을 때의 저장
    점수(0~100)로, 하락 보고(``regressions``)에 쓴다 — 쓰기는 그 사이 점수가 바뀐 행을 건너뛰므로
    실제로 쓴 행의 갱신 전 점수와 같다.
    """

    review_id: str
    score_before: float
    score: float
    name_score: float
    spatial_score: float
    category_score: float
    decision_reason: str | None
    eligibility: DedupEligibility | None


def _stale_point(row: Any, side: str) -> DedupPoint:
    lon = row[f"lon_{side}"]
    lat = row[f"lat_{side}"]
    feature_id = str(row[f"feature_id_{side}"])
    event_kind = row[f"event_kind_{side}"]
    return DedupPoint(
        feature_id=feature_id,
        name=str(row[f"name_{side}"]),
        coord=(
            Coordinate(lon=Decimal(str(lon)), lat=Decimal(str(lat)))
            if lon is not None and lat is not None
            else None
        ),
        category=str(row[f"category_{side}"]),
        kind=str(row[f"kind_{side}"]),
        # refresh 읽기(``dedup_refresh_repo._row_to_feature``)와 같은 모양 — 행사 회차 비교가
        # 같은 입력을 본다.
        detail=(
            EventDetail(
                feature_id=feature_id,
                event_kind=event_kind,
                starts_on=row[f"starts_on_{side}"],
                ends_on=row[f"ends_on_{side}"],
                venue_name=row[f"venue_name_{side}"],
            )
            if event_kind is not None
            else None
        ),
        address=region_address(row[f"sido_name_{side}"], row[f"sigungu_name_{side}"]),
    )


async def list_stale_dedup_reviews(
    session: AsyncSession,
    *,
    scored_before: datetime,
    after_review_id: str | None,
    limit: int,
) -> list[StaleDedupReview]:
    """``scored_at``이 ``scored_before``보다 이르거나 없는 pending 행을 ``review_id`` 순으로 읽는다.

    호출자는 마지막 행의 ``review_id``를 다음 묶음의 ``after_review_id``로 넘긴다.
    """
    if limit <= 0:
        raise ValueError("limit must be greater than 0")
    rows = (
        await session.execute(
            text(_STALE_DEDUP_REVIEWS_SQL),
            {
                "scored_before": scored_before,
                "after_review_id": after_review_id,
                "limit": limit,
            },
        )
    ).mappings().all()
    reviews: list[StaleDedupReview] = []
    for row in rows:
        rule = _row_rule(row)
        route = rule is not None and rule.match == "route_overlap"
        reviews.append(
            StaleDedupReview(
                review_id=str(row["review_id"]),
                decision_reason=row["decision_reason"],
                total_score=float(row["total_score"]),
                rule=rule,
                feature_a=_stale_point(row, "a"),
                feature_b=_stale_point(row, "b"),
                features_eligible=bool(
                    row["features_eligible_without_coord" if route else "features_eligible"]
                ),
            )
        )
    return reviews


def _row_rule(row: Any) -> DedupAdmissionRule | None:
    """행의 진입 규칙 열 → ``DedupAdmissionRule``. 기록이 없으면(468 이전) ``None``."""
    match = row["match_rule"]
    if match is None:
        return None
    if match == "route_overlap":
        return ROUTE_OVERLAP_RULE
    radius = row["max_distance_m"]
    return DedupAdmissionRule(
        match=match,
        max_distance_m=float(radius) if radius is not None else None,
        include_auto_merge=bool(row["include_auto_merge"]),
    )


def queue_score(value: float) -> float:
    """core.scoring 0.0~1.0 → 큐 ``NUMERIC(5,2)`` 0~100 (``_candidate_params``와 같은 반올림)."""
    return round(value * 100, 2)


def _queue_score(value: float) -> Decimal:
    return Decimal(str(queue_score(value)))


async def apply_dedup_rescores(
    session: AsyncSession,
    rescores: Sequence[DedupRescore],
    *,
    scored_before: datetime,
) -> set[str]:
    """재채점 한 묶음을 쓴다 — 아직 pending이고 그 사이 더 새 점수가 쓰이지 않은 행만.

    반환은 실제로 쓴 행의 ``review_id`` 집합. commit은 호출자 책임이다.
    """
    if not rescores:
        return set()
    result = await session.execute(
        text(_APPLY_DEDUP_RESCORES_SQL),
        {
            "review_ids": [r.review_id for r in rescores],
            "total_scores": [_queue_score(r.score) for r in rescores],
            "name_scores": [_queue_score(r.name_score) for r in rescores],
            "spatial_scores": [_queue_score(r.spatial_score) for r in rescores],
            "category_scores": [_queue_score(r.category_score) for r in rescores],
            "decision_reasons": [r.decision_reason for r in rescores],
            "eligibilities": [r.eligibility for r in rescores],
            "scored_before": scored_before,
        },
    )
    return {str(review_id) for review_id in result.scalars().all()}
