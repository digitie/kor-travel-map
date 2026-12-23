"""요청된 장소만 한 번에 하나씩 처리한다. 외부 I/O 동안 DB 연결을 점유하지 않는다."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from typing import Any
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from kortravelmap.infra import place_research_repo as repo
from kortravelmap.infra.provider_credentials import ProviderCredentialUnreadable, credential_cache
from kortravelmap.place_research.models import ResearchOutput
from kortravelmap.providers.tourapi_photo_gallery import gallery_place_image
from kortravelmap.settings import KorTravelMapSettings

_LOG = logging.getLogger(__name__)
Provider = Callable[[dict[str, Any], KorTravelMapSettings], Awaitable[ResearchOutput]]


async def run_once(
    sessions: async_sessionmaker[AsyncSession], settings: KorTravelMapSettings, provider: Provider
) -> bool:
    credentials = await credential_cache.load(sessions, settings)
    try:
        key = credentials.resolve(settings, "place_research_api_key")
    except ProviderCredentialUnreadable:
        # 관리 화면에 오류로 보인다. 키를 다시 저장하면 이어서 처리한다.
        return False
    if key is None or not key.get_secret_value().strip():
        return False
    if key is not settings.place_research_api_key:
        settings = settings.model_copy(update={"place_research_api_key": key})
    async with sessions.begin() as session:
        job = await repo.claim(
            session,
            gallery=settings.tourapi_photo_gallery_public_enabled,
            wikipedia=settings.wikipedia_enabled,
        )
    if job is None:
        return False
    token, place = job
    fid = UUID(place["feature_id"])
    output = None
    try:
        for entry in place.pop("gallery_rows", []):
            try:
                place["images"].append(
                    gallery_place_image(
                        image_url=entry.image_url,
                        title=entry.title,
                        photographer=entry.photographer,
                    )
                )
            except ValidationError:
                continue
        async with asyncio.timeout(600):
            output = ResearchOutput.model_validate(await provider(place, settings))
    except Exception:
        # 예외 문자열에는 자격 증명·요청 본문·외부 응답이 있을 수 있다.
        _LOG.warning("장소 조사에 실패했습니다.")
    async with sessions.begin() as session:
        saved = await repo.finish(session, fid, token, output)
        if not saved and output is not None:
            # 원천 판이 바뀌었다면 재시도한다. 임대가 회수됐다면 이 쓰기도 무시된다.
            await repo.finish(session, fid, token, None)
    return True


async def _loop(engine: AsyncEngine, settings: KorTravelMapSettings, provider: Provider) -> None:
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    while True:
        try:
            if await run_once(sessions, settings, provider):
                continue
        except Exception:
            _LOG.error("장소 조사 큐 처리에 실패했습니다.")
        await asyncio.sleep(5)


@asynccontextmanager
async def research_worker(
    settings: KorTravelMapSettings, enabled: bool, get_engine: Callable[[], Awaitable[AsyncEngine]]
) -> AsyncIterator[None]:
    # 키는 관리 화면에서 나중에 저장할 수 있으므로 지금 없어도 시작한다.
    if not enabled:
        yield
        return
    from kortravelmap.place_research.research import research_place

    task = asyncio.create_task(
        _loop(await get_engine(), settings, research_place), name="place-research"
    )
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
