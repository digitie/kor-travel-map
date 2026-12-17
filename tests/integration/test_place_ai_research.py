"""실제 이행 스키마에서 조사 큐의 경합·재시도·원천 보존을 확인한다."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from kortravelmap.infra import place_research_repo as repo
from kortravelmap.place_research.models import DownloadedPhoto, ResearchOutput, ResearchResult
from tests.integration._subtype_seed import seed_feature_subtype

pytestmark = pytest.mark.integration


async def _place(session: AsyncSession, state: str = "published") -> UUID:
    raw = bytearray(uuid4().bytes)
    raw[6] = 0x70
    fid = UUID(bytes=bytes(raw))
    await session.execute(
        text("""INSERT INTO feature.features
        (feature_id, kind, name, category, coord, publication_state)
        VALUES (:id,'place','조사 시험','01040100',
          x_extension.ST_SetSRID(x_extension.ST_MakePoint(127,37),4326),:state)"""),
        {"id": fid, "state": state},
    )
    await seed_feature_subtype(session, feature_id=str(fid), kind="place")
    return fid


async def _claim(session: AsyncSession) -> UUID:
    job = await repo.claim(session, gallery=True, wikipedia=True)
    assert job is not None
    token, place = job
    assert place["name"] == "조사 시험"
    assert place["latitude"] == 37
    assert place["longitude"] == 127
    assert place["images"] == []
    assert place["wikipedia_url"] is None
    return token


def _output(*sources: str) -> ResearchOutput:
    return ResearchOutput(
        result=ResearchResult(description="조사 결과"),
        photos=[
            DownloadedPhoto(
                content=b"\xff\xd8\xffabc",
                content_type="image/jpeg",
                source_url=f"https://example.org/{source}",
                caption="촬영자와 이용 조건",
            )
            for source in sources
        ],
    )


async def test_only_requested_public_place_and_late_completion(
    migrated_session: AsyncSession,
) -> None:
    s = migrated_session
    assert await repo.submit(s, await _place(s, "suppressed")) is None
    fid = await _place(s)
    assert not await repo.refresh(s, fid)
    assert await repo.claim(s, gallery=False, wikipedia=False) is None
    receipt = await repo.submit(s, fid)
    assert receipt
    assert await repo.submit(s, fid) == receipt
    token = await _claim(s)
    assert not await repo.refresh(s, fid)
    assert await repo.claim(s, gallery=False, wikipedia=False) is None
    await repo.edit(s, fid, ResearchResult(description="관리자"))
    assert not await repo.finish(s, fid, token, _output("old"))
    assert await repo.refresh(s, fid)
    token = await _claim(s)
    await repo.remove(s, fid)
    assert not await repo.refresh(s, fid)
    again = await repo.submit(s, fid)
    assert again
    assert again["revision"] != receipt["revision"]
    assert not await repo.finish(s, fid, token, _output("old"))
    assert (
        await s.scalar(text("SELECT name FROM feature.features WHERE feature_id=:id"), {"id": fid})
        == "조사 시험"
    )


async def test_retry_lease_and_partial_photo_preservation(migrated_session: AsyncSession) -> None:
    s = migrated_session
    fid = await _place(s)
    await repo.submit(s, fid)
    expire = text("UPDATE feature.place_ai_research SET available_at=now() WHERE feature_id=:id")
    stale = await _claim(s)
    await s.execute(expire, {"id": fid})
    fresh = await _claim(s)
    assert not await repo.finish(s, fid, stale, _output())
    assert await repo.finish(s, fid, fresh, _output("one", "two"))
    for output in (_output(), _output("one")):
        assert await repo.refresh(s, fid)
        assert await repo.finish(s, fid, await _claim(s), output)
    assert await repo.refresh(s, fid)
    for _ in range(3):
        assert await repo.finish(s, fid, await _claim(s), None)
        assert await repo.claim(s, gallery=False, wikipedia=False) is None
        await s.execute(expire, {"id": fid})
    rows, total = await repo.listing(s, "조사", "failed", 10, 0)
    assert total == 1
    assert len(rows[0]["photos"]) == 2
    assert rows[0]["photos"][0]["caption"] == "촬영자와 이용 조건"
    photo_id = UUID(rows[0]["photos"][0]["photo_id"])
    assert await repo.photo(s, fid, photo_id) == (b"\xff\xd8\xffabc", "image/jpeg")
    # 이전 성공 사진만 지워도 마지막 재조사 실패와 기존 결과가 그대로 보여야 한다.
    assert await repo.remove_photo(s, fid, photo_id)
    assert await repo.photo(s, fid, photo_id) is None
    after = await repo.detail(s, fid)
    assert after
    assert after["revision"] > rows[0]["revision"]
    assert after["status"] == "failed"
    assert after["error_code"] == "RESEARCH_FAILED"
    assert after["completed_at"] == rows[0]["completed_at"]
    assert after["result"] == rows[0]["result"]
    assert after["photos"] == rows[0]["photos"][1:]
    assert not await repo.remove_photo(s, fid, photo_id)
    assert await repo.detail(s, fid) == after
    assert await repo.refresh(s, fid)
    token = await _claim(s)
    assert not await repo.finish(s, fid, stale, _output("one"))
    assert await repo.finish(s, fid, token, _output())
    assert await repo.photo(s, fid, photo_id) is None
    await repo.remove(s, fid)
    assert not await s.scalar(
        text("SELECT count(*) FROM feature.place_ai_photos WHERE feature_id=:id"), {"id": fid}
    )


async def test_photo_delete_preserves_active_claim(migrated_session: AsyncSession) -> None:
    s = migrated_session
    fid = await _place(s)
    await repo.submit(s, fid)
    assert await repo.finish(s, fid, await _claim(s), _output("one"))
    assert await repo.refresh(s, fid)
    queued = await repo.detail(s, fid)
    assert queued
    photo_id = UUID(queued["photos"][0]["photo_id"])
    assert not await repo.remove_photo(s, fid, photo_id)
    assert await repo.detail(s, fid) == queued
    owner = await _claim(s)
    running = await repo.detail(s, fid)
    assert not await repo.remove_photo(s, fid, photo_id)
    assert await repo.detail(s, fid) == running
    assert await repo.finish(s, fid, owner, _output())
    assert await repo.photo(s, fid, photo_id) is not None


async def test_incomplete_refresh_cannot_displace_saved_photos(
    migrated_session: AsyncSession,
) -> None:
    s = migrated_session
    fid = await _place(s)
    await repo.submit(s, fid)
    assert await repo.finish(s, fid, await _claim(s), _output("1", "2", "3", "4", "5"))
    before = await repo.detail(s, fid)
    assert before
    retained = before["photos"]
    first = retained[0]

    # 1번의 일시 장애로 6번까지 내려받아도 원래 1번 사진과 설명을 잃지 않는다.
    for sources in (("2", "3", "4", "5", "6"), ("fallback",)):
        assert await repo.refresh(s, fid)
        partial = _output(*sources)
        partial.photos_incomplete = True
        partial.result.description = "새 조사"
        assert await repo.finish(s, fid, await _claim(s), partial)
        row = await repo.detail(s, fid)
        assert row
        assert row["status"] == "completed"
        assert row["result"] == {"description": "새 조사"}
        retained = row["photos"]
        assert retained[0] == first
        assert [p["source_url"] for p in retained] == [p["source_url"] for p in before["photos"]]
        assert await repo.photo(s, fid, UUID(first["photo_id"])) == (
            b"\xff\xd8\xffabc",
            "image/jpeg",
        )

    # 한 자리가 비면 새 사진 한 장만 추가한다. 기존 사진의 위치와 설명은 그대로 둔다.
    assert await repo.remove_photo(s, fid, UUID(retained[-1]["photo_id"]))
    assert await repo.refresh(s, fid)
    additions = _output("6", "7")
    additions.photos_incomplete = True
    assert await repo.finish(s, fid, await _claim(s), additions)
    filled = await repo.detail(s, fid)
    assert filled
    assert filled["photos"][:-1] == retained[:-1]
    assert filled["photos"][-1]["source_url"] == additions.photos[0].source_url

    # 모든 사진을 정상적으로 받은 재조사는 새 목록으로 교체한다.
    assert await repo.refresh(s, fid)
    complete = _output("2", "3", "4", "5", "6")
    assert await repo.finish(s, fid, await _claim(s), complete)
    row = await repo.detail(s, fid)
    assert row
    assert [p["source_url"] for p in row["photos"]] == [p.source_url for p in complete.photos]


@pytest.fixture
async def committed_place(migrated_engine: AsyncEngine) -> AsyncIterator[UUID]:
    # 별도 API 연결에서도 보이도록 커밋한 장소는 migrated_session의 롤백 대상이 아니다.
    async with AsyncSession(migrated_engine) as admin, admin.begin():
        fid = await _place(admin)
    try:
        yield fid
    finally:
        # 이 시험의 원천만 지운다. 하위 유형·조사·사진은 FK로 함께 정리된다.
        async with AsyncSession(migrated_engine) as admin, admin.begin():
            deleted = await admin.scalar(
                text("DELETE FROM feature.features WHERE feature_id = :id RETURNING feature_id"),
                {"id": fid},
            )
            assert deleted == fid


async def test_concurrent_submission_and_skip_locked(
    committed_place: UUID, api_runtime_engine: AsyncEngine
) -> None:
    fid = committed_place
    sessions = async_sessionmaker(api_runtime_engine)

    async def submit() -> dict[str, Any] | None:
        async with sessions.begin() as s:
            return await repo.submit(s, fid)

    a, b = await asyncio.gather(submit(), submit())
    assert a
    assert a == b
    async with sessions.begin() as first, sessions.begin() as second:
        await _claim(first)
        async with asyncio.timeout(3):
            assert await repo.claim(second, gallery=False, wikipedia=False) is None


async def test_worker_does_not_claim_without_key_and_releases_connection(
    committed_place: UUID, api_runtime_engine: AsyncEngine
) -> None:
    from pydantic import SecretStr

    from kortravelmap.place_research.worker import run_once
    from kortravelmap.settings import KorTravelMapSettings

    fid = committed_place
    sessions = async_sessionmaker(api_runtime_engine)
    cfg = KorTravelMapSettings.model_construct(place_research_api_key=None)

    async def provider(place: dict[str, Any], settings: KorTravelMapSettings) -> ResearchOutput:
        assert settings is cfg
        assert place["feature_id"] == str(fid)
        assert set(place) == {
            "feature_id",
            "name",
            "category",
            "address",
            "latitude",
            "longitude",
            "images",
            "wikipedia_url",
        }
        # 크기 1인 풀에서 조사 중에도 다른 트랜잭션이 가능해야 한다.
        async with sessions.begin() as s:
            row = await repo.detail(s, fid)
            assert row is not None
            assert row["status"] == "running"
        return _output("one")

    async def fail(place: dict[str, Any], settings: KorTravelMapSettings) -> ResearchOutput:
        raise ValueError("외부 오류 원문")

    async with sessions.begin() as s:
        ticket = await repo.submit(s, fid)
    assert not await run_once(sessions, cfg, provider)
    async with sessions.begin() as s:
        assert await repo.submit(s, fid) == ticket
    cfg = cfg.model_copy(update={"place_research_api_key": SecretStr("test-only")})
    async with asyncio.timeout(5):
        assert await run_once(sessions, cfg, provider)
    async with sessions.begin() as s:
        assert await repo.refresh(s, fid)
    assert await run_once(sessions, cfg, fail)
    async with sessions.begin() as s:
        row = await repo.detail(s, fid)
        assert row is not None
        assert row["status"] == "queued"
        assert row["error_code"] == "RESEARCH_FAILED"
        assert row["result"] == {"description": "조사 결과"}
        assert len(row["photos"]) == 1


async def test_source_change_and_expired_last_attempt(migrated_session: AsyncSession) -> None:
    s = migrated_session
    fid = await _place(s)
    await repo.submit(s, fid)
    token = await _claim(s)
    # 실행 중 장소의 판이 달라진 경우를 원천 변경 없이 재현한다.
    await s.execute(
        text("""UPDATE feature.place_ai_research SET source_revision=0
        WHERE feature_id=:fid"""),
        {"fid": fid},
    )
    assert not await repo.finish(s, fid, token, _output("stale"))
    assert await repo.finish(s, fid, token, None)
    expire = text("UPDATE feature.place_ai_research SET available_at=now() WHERE feature_id=:fid")
    for _ in range(2):
        await s.execute(expire, {"fid": fid})
        token = await _claim(s)
    await s.execute(expire, {"fid": fid})
    assert not await repo.finish(s, fid, token, _output("late"))
    assert await repo.claim(s, gallery=False, wikipedia=False) is None
    row = await repo.detail(s, fid)
    assert row is not None
    assert row["error_code"] == "LEASE_EXPIRED"
    assert row["status"] == "failed"
    assert row["photos"] == []


async def test_hidden_place_keeps_admin_record_but_cannot_run(
    migrated_session: AsyncSession,
) -> None:
    s = migrated_session
    fid = await _place(s, "suppressed")
    # 요청 직후 비공개로 전환된 상황을 원천 변경 없이 구성한다.
    await s.execute(
        text("INSERT INTO feature.place_ai_research(feature_id) VALUES (:id)"), {"id": fid}
    )
    assert await repo.submit(s, fid) is None
    assert await repo.claim(s, gallery=True, wikipedia=True) is None
    row = await repo.detail(s, fid)
    assert row is not None
    assert row["status"] == "failed"
    assert row["error_code"] == "PLACE_UNAVAILABLE"
    assert not await repo.refresh(s, fid)
    rows, total = await repo.listing(s, str(fid), "failed", 10, 0)
    assert total == 1
    assert rows == [row]
