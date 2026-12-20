from datetime import UTC, datetime

import httpx
import pytest
from kortravelmap.providers.travel_content import place_bundles
from kortravelmap.settings import KorTravelMapSettings
from krmount import OPEN_APIS
from pydantic import SecretStr

from kortravelmap.dagster import provider_fetchers as pf


async def test_komount_sdk_endpoints_and_missing_position(monkeypatch: pytest.MonkeyPatch) -> None:
    paths = {v: k for k, v in OPEN_APIS.items()}

    def respond(request: httpx.Request) -> httpx.Response:
        number = paths[request.url.path.split("/B553662/")[1]]
        record = {"crseId": "A", "frtrlId": "T", "frtrlNm": "숲길"}
        if number != "15108066":
            record.update(lat="37.5", lot="127")
        return httpx.Response(
            200,
            json=dict(
                header=dict(resultCode="00"), body=dict(items=[record], pageNo=1, totalCount=1)
            ),
        )

    monkeypatch.setattr(
        pf, "outbound_provider_transport", lambda target: httpx.MockTransport(respond)
    )
    settings = KorTravelMapSettings(data_go_kr_service_key=SecretStr("test-only"))
    rows = [r async for r in pf.fetch_krmount_points(settings)]
    assert len(rows) == 17
    bundles = await place_bundles("krmount_points", rows, fetched_at=datetime.now(UTC))
    assert len({b.feature.feature_id for b in bundles}) == 16
