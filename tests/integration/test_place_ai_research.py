"""실제 이행 스키마에서 조사 큐의 경합·재시도·원천 보존을 확인한다."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from kortravelcommon.secrets import SecretCipher
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from kortravelmap.infra import place_research_repo as repo
from kortravelmap.infra.manual_feature_purge_repo import PURGE_OPERATION, purge_manual_feature
from kortravelmap.infra.provider_credentials import api_provider_keys, reset_provider_keys
from kortravelmap.place_research.models import DownloadedPhoto, ResearchOutput, ResearchResult
from kortravelmap.place_research.worker import run_once
from kortravelmap.settings import KorTravelMapSettings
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


@pytest.mark.parametrize("action", ["edit", "remove_photo", "refresh", "remove", "claim", "finish"])
async def test_manual_purge_captures_committed_research(
    committed_place: UUID,
    migrated_engine: AsyncEngine,
    api_runtime_engine: AsyncEngine,
    action: str,
) -> None:
    """삭제가 쓰기 커밋을 기다린 다음 복구 자료를 읽어야 한다."""
    fid = committed_place
    sessions = async_sessionmaker(api_runtime_engine)
    async with sessions.begin() as s:
        assert await repo.submit(s, fid)
        token = None if action == "claim" else await _claim(s)
        if token is not None and action != "finish":
            assert await repo.finish(s, fid, token, _output("one"))

    # 삭제 명령과 수동 장소 예약은 삭제 트랜잭션 안에만 만들고 검증 후 함께 롤백한다.
    async with AsyncSession(migrated_engine) as purge:
        await purge.execute(text("SET TRANSACTION ISOLATION LEVEL READ COMMITTED"))
        actor = f"admin:purge-{fid}"
        command = text("""
            INSERT INTO ops.domain_commands(actor, operation, idempotency_key, request_fingerprint)
            VALUES (:actor, :op, x_extension.gen_random_uuid(), repeat('d', 64))
            RETURNING command_id""")
        create_id = await purge.scalar(
            command, {"actor": actor, "op": "admin.manual-feature-create.manual-v1"}
        )
        await purge.execute(
            text("""INSERT INTO feature.manual_feature_identity_claims
                (feature_id, feature_kind, name_key, lon_e6, lat_e6,
                 claimed_by_command_id, claim_basis, claimed_at)
                VALUES (:fid, 'place', '조사 시험', 127000000, 37000000,
                        :command, 'manual_create', clock_timestamp())"""),
            {"fid": fid, "command": create_id},
        )
        command_id = await purge.scalar(command, {"actor": actor, "op": PURGE_OPERATION})
        assert command_id is not None
        waiter = await purge.scalar(text("SELECT pg_backend_pid()"))
        async with asyncio.TaskGroup() as tasks, sessions.begin() as writer:
            if action == "claim":
                await _claim(writer)
            elif action == "finish":
                assert token is not None
                assert await repo.finish(writer, fid, token, _output())
            else:
                before = await repo.detail(writer, fid, lock=True)
                assert before
                if action == "edit":
                    await repo.edit(writer, fid, ResearchResult(description="수정"))
                elif action == "refresh":
                    assert await repo.refresh(writer, fid)
                elif action == "remove":
                    await repo.remove(writer, fid)
                else:
                    photo_id = UUID(before["photos"][0]["photo_id"])
                    assert await repo.remove_photo(writer, fid, photo_id)
            expected = await repo.detail(writer, fid)
            tasks.create_task(
                purge_manual_feature(
                    purge,
                    feature_uuid=str(fid),
                    reason_code="mistaken_creation",
                    release_identity=True,
                    actor=actor,
                    command_id=command_id,
                )
            )
            # 실제 잠금 대기를 확인한 뒤 커밋한다. 시간 지연으로 순서를 추정하지 않는다.
            async with asyncio.timeout(5):
                for _ in range(300):
                    if await writer.scalar(
                        text("SELECT pg_backend_pid() = ANY(pg_blocking_pids(:waiter))"),
                        {"waiter": waiter},
                    ):
                        break
                    await asyncio.sleep(0.01)
                else:
                    pytest.fail("수동 삭제가 조사 쓰기 트랜잭션을 기다리지 않았다")
        captured = await purge.scalar(
            text(
                "SELECT captured_rows FROM feature.manual_feature_purge_records "
                "WHERE feature_id=:fid"
            ),
            {"fid": fid},
        )
        assert captured
        if action == "remove":
            assert expected is None
            assert "feature.place_ai_research" not in captured
            assert "feature.place_ai_photos" not in captured
            return
        assert expected
        row = captured["feature.place_ai_research"][0]
        assert row["status"] == expected["status"]
        assert row["revision"] == expected["revision"]
        assert row["result"] == expected["result"]
        assert [p["photo_id"] for p in captured.get("feature.place_ai_photos", [])] == [
            p["photo_id"] for p in expected["photos"]
        ]


async def test_claim_skips_locked_parent_before_locking_research(
    committed_place: UUID,
    migrated_engine: AsyncEngine,
    api_runtime_engine: AsyncEngine,
    migrated_session: AsyncSession,
) -> None:
    fid = committed_place
    sessions = async_sessionmaker(api_runtime_engine)
    async with sessions.begin() as s:
        assert await repo.submit(s, fid)
    async with AsyncSession(migrated_engine) as purge:
        await purge.execute(
            text("SELECT 1 FROM feature.features WHERE feature_id=:fid FOR UPDATE"), {"fid": fid}
        )
        async with sessions.begin() as worker, asyncio.timeout(3):
            assert await repo.claim(worker, gallery=False, wikipedia=False) is None
            assert await purge.scalar(
                text(
                    "SELECT 1 FROM feature.place_ai_research WHERE feature_id=:fid "
                    "FOR UPDATE NOWAIT"
                ),
                {"fid": fid},
            )
        # 삭제 대상을 건너뛰고 같은 큐의 다른 장소는 선점한다.
        async with asyncio.timeout(3):
            other = await _place(migrated_session)
            assert await repo.submit(migrated_session, other)
            job = await repo.claim(migrated_session, gallery=False, wikipedia=False)
            assert job
            assert job[1]["feature_id"] == str(other)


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
    committed_place: UUID, api_runtime_engine: AsyncEngine, migrated_engine: AsyncEngine
) -> None:
    fid = committed_place
    sessions = async_sessionmaker(api_runtime_engine)
    cfg = KorTravelMapSettings.model_construct(place_research_api_key=None)

    async def provider(place: dict[str, Any], settings: KorTravelMapSettings) -> ResearchOutput:
        assert settings.place_research_api_key == SecretStr("test-only")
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
        # 외부 호출 중에는 별도 연결에서 원천과 조사 행을 모두 즉시 잠글 수 있다.
        async with migrated_engine.begin() as other:
            assert await other.scalar(
                text("""SELECT 1 FROM feature.features f
                    JOIN feature.place_ai_research r USING(feature_id)
                    WHERE f.feature_id=:fid FOR UPDATE OF f, r NOWAIT"""),
                {"fid": fid},
            )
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
    keys = api_provider_keys(api_runtime_engine, cfg)
    assert not await run_once(sessions, cfg, provider, keys)
    async with sessions.begin() as s:
        assert await repo.submit(s, fid) == ticket
    cfg = cfg.model_copy(update={"place_research_api_key": SecretStr("test-only")})
    keys = api_provider_keys(api_runtime_engine, cfg)
    async with asyncio.timeout(5):
        assert await run_once(sessions, cfg, provider, keys)
    async with sessions.begin() as s:
        assert await repo.refresh(s, fid)
    assert await run_once(sessions, cfg, fail, keys)
    async with sessions.begin() as s:
        row = await repo.detail(s, fid)
        assert row is not None
        assert row["status"] == "queued"
        assert row["error_code"] == "RESEARCH_FAILED"
        assert row["result"] == {"description": "조사 결과"}
        assert len(row["photos"]) == 1


async def test_worker_uses_the_key_saved_on_the_admin_screen(
    committed_place: UUID, api_runtime_engine: AsyncEngine, migrated_engine: AsyncEngine
) -> None:
    fid = committed_place
    sessions = async_sessionmaker(api_runtime_engine)
    settings = KorTravelMapSettings(
        _env_file=None,
        credential_encryption_key=SecretStr(SecretCipher.generate_key()),
        place_research_api_key=SecretStr("env-test-value"),
    )
    other_key = settings.model_copy(
        update={"credential_encryption_key": SecretStr(SecretCipher.generate_key())}
    )
    used: list[str] = []

    async def provider(_place: dict[str, Any], given: KorTravelMapSettings) -> ResearchOutput:
        assert given.place_research_api_key is not None
        used.append(given.place_research_api_key.get_secret_value())
        return _output("one")

    keys = api_provider_keys(api_runtime_engine, settings)
    unreadable = api_provider_keys(api_runtime_engine, other_key)
    try:
        async with sessions.begin() as s:
            await repo.submit(s, fid)
        await keys.save({"place_research_api_key": "stored-test-value"}, actor="test")
        # 저장한 키를 읽을 수 없으면 환경 변수의 키로 대신하지 않고 작업도 가져가지 않는다.
        assert not await run_once(sessions, other_key, provider, unreadable)
        async with sessions.begin() as s:
            row = await repo.detail(s, fid)
            assert row is not None
            assert row["status"] == "queued"
        assert used == []
        assert await run_once(sessions, settings, provider, keys)
        assert used == ["stored-test-value"]
    finally:
        reset_provider_keys()
        async with migrated_engine.begin() as connection:
            await connection.execute(text("DELETE FROM ops.provider_credentials"))
            await connection.execute(text("DELETE FROM ops.provider_credential_events"))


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
