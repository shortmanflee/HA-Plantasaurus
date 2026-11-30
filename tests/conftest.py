"""Shared fixtures for the Plantasaurus tests."""

from __future__ import annotations

import copy
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import CONF_URL
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.plantasaurus.api import PlantasaurusApiClient
from custom_components.plantasaurus.const import CONF_API_TOKEN, DOMAIN

from .common import FIXTURE, SERVER_ID, TOKEN, URL, setup_entry

if TYPE_CHECKING:
    from collections.abc import Generator

    from homeassistant.core import HomeAssistant


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load integrations from custom_components in every test."""
    return


@pytest.fixture
def snapshot() -> dict[str, Any]:
    """Return a fresh, editable copy of the server's snapshot payload."""
    return copy.deepcopy(FIXTURE)


@pytest.fixture
def mock_api(snapshot: dict[str, Any]) -> Generator[dict[str, AsyncMock]]:
    """
    Patch the API client's network methods.

    `async_get_snapshot` returns the `snapshot` fixture as it is at call time, so tests
    can edit it and refresh the coordinator to simulate changes on the server.
    """

    async def _get_snapshot(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return copy.deepcopy(snapshot)

    with (
        patch.object(
            PlantasaurusApiClient,
            "async_get_snapshot",
            AsyncMock(side_effect=_get_snapshot),
        ) as get_snapshot,
        patch.object(
            PlantasaurusApiClient, "async_log_spot_event", AsyncMock(return_value=[])
        ) as log_spot_event,
        patch.object(
            PlantasaurusApiClient,
            "async_sync_ha_devices",
            AsyncMock(return_value={}),
        ) as sync_ha_devices,
        patch.object(
            PlantasaurusApiClient,
            "async_get_media_thumb",
            AsyncMock(return_value=(b"JPEGDATA", "image/jpeg")),
        ) as get_media_thumb,
    ):
        yield {
            "get_snapshot": get_snapshot,
            "log_spot_event": log_spot_event,
            "sync_ha_devices": sync_ha_devices,
            "get_media_thumb": get_media_thumb,
        }


@pytest.fixture
def config_entry() -> MockConfigEntry:
    """Return a config entry for the fixture's server."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Plantasaurus (plantasaurus.test)",
        unique_id=SERVER_ID,
        data={CONF_URL: URL, CONF_API_TOKEN: TOKEN},
        options={},
    )


@pytest.fixture
async def loaded_entry(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_api: dict[str, AsyncMock],
) -> MockConfigEntry:
    """Set up the config entry against the fixture snapshot."""
    await setup_entry(hass, config_entry)
    return config_entry
