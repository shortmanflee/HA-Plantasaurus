"""The HTTP client, against a mocked server."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

import aiohttp
import pytest
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.plantasaurus.api import (
    PlantasaurusApiClient,
    PlantasaurusApiClientAuthenticationError,
    PlantasaurusApiClientCommunicationError,
    PlantasaurusApiClientNotFoundError,
    PlantasaurusApiClientRateLimitError,
    PlantasaurusApiClientRequestError,
)

from .common import FIXTURE, TOKEN, URL

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from pytest_homeassistant_custom_component.test_util.aiohttp import (
        AiohttpClientMocker,
    )

SNAPSHOT_URL = f"{URL}/api/v1/homeassistant/snapshot"


def _client(hass: HomeAssistant) -> PlantasaurusApiClient:
    return PlantasaurusApiClient(f"{URL}/", TOKEN, async_get_clientsession(hass))


async def test_get_snapshot(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(SNAPSHOT_URL, json=FIXTURE)
    assert await _client(hass).async_get_snapshot(include_archived=True) == FIXTURE
    _method, url, _data, headers = aioclient_mock.mock_calls[0]
    assert url.query["include_archived"] == "true"
    assert headers["Authorization"] == f"Bearer {TOKEN}"


async def test_log_spot_event(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(f"{URL}/api/v1/spots/1/events", json=[{"id": 5}])
    events = await _client(hass).async_log_spot_event(
        1,
        "watered",
        occurred_at=datetime(2026, 11, 29, 8, 0, tzinfo=UTC),
        notes="Irrigation",
        instance_ids=[11],
    )
    assert events == [{"id": 5}]
    assert aioclient_mock.mock_calls[0][2] == {
        "event_type": "watered",
        "data": {},
        "occurred_at": "2026-11-29T08:00:00+00:00",
        "notes": "Irrigation",
        "instance_ids": [11],
    }


async def test_sync_ha_devices(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(f"{URL}/api/v1/homeassistant/sync", json={"configured": True})
    assert await _client(hass).async_sync_ha_devices() == {"configured": True}


async def test_get_media_thumb(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(
        f"{URL}/api/v1/media/9/thumb",
        content=b"\xff\xd8JPEG",
        headers={"Content-Type": "image/jpeg; charset=binary"},
    )
    assert await _client(hass).async_get_media_thumb(9) == (
        b"\xff\xd8JPEG",
        "image/jpeg",
    )
    assert aioclient_mock.mock_calls[0][3]["Authorization"] == f"Bearer {TOKEN}"


async def test_get_media_thumb_missing(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(
        f"{URL}/api/v1/media/9/thumb", status=404, json={"detail": "Not found"}
    )
    with pytest.raises(PlantasaurusApiClientNotFoundError):
        await _client(hass).async_get_media_thumb(9)


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, PlantasaurusApiClientAuthenticationError),
        (403, PlantasaurusApiClientAuthenticationError),
        (404, PlantasaurusApiClientNotFoundError),
        (422, PlantasaurusApiClientRequestError),
        (429, PlantasaurusApiClientRateLimitError),
        (502, PlantasaurusApiClientCommunicationError),
    ],
)
async def test_http_errors(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    status: int,
    error: type[Exception],
) -> None:
    aioclient_mock.get(SNAPSHOT_URL, status=status, json={"detail": "Server says no"})
    with pytest.raises(error):
        await _client(hass).async_get_snapshot()


async def test_error_detail_is_kept(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(
        f"{URL}/api/v1/spots/1/events",
        status=422,
        json={"detail": "occurred_at cannot be in the future"},
    )
    with pytest.raises(PlantasaurusApiClientRequestError, match="future"):
        await _client(hass).async_log_spot_event(1, "watered")


async def test_connection_error(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(SNAPSHOT_URL, exc=aiohttp.ClientConnectionError("refused"))
    with pytest.raises(PlantasaurusApiClientCommunicationError):
        await _client(hass).async_get_snapshot()


async def test_timeout(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(SNAPSHOT_URL, exc=TimeoutError())
    with pytest.raises(PlantasaurusApiClientCommunicationError):
        await _client(hass).async_get_snapshot()
