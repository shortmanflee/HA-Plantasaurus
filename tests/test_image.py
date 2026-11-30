"""Plant and spot photos, fetched from the server with the API token."""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING, Any

from homeassistant.helpers import entity_registry as er

from custom_components.plantasaurus.api import PlantasaurusApiClientNotFoundError

from .common import refresh

if TYPE_CHECKING:
    from unittest.mock import AsyncMock

    from freezegun.api import FrozenDateTimeFactory
    from homeassistant.core import HomeAssistant
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

FERN = "image.plantasaurus_plants_boston_fern"
ALOE = "image.plantasaurus_plants_aloe"
SILL = "image.living_room_windowsill_photo"
FLOWERBED = "image.back_garden_flowerbed_photo"
SHELF = "image.living_room_shelf_photo"


async def _fetch(
    hass: HomeAssistant, hass_client: ClientSessionGenerator, entity_id: str
) -> tuple[int, bytes]:
    client = await hass_client()
    response = await client.get(f"/api/image_proxy/{entity_id}")
    return response.status, await response.read()


async def test_plant_photo(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    mock_api: dict[str, AsyncMock],
    hass_client: ClientSessionGenerator,
) -> None:
    fern = hass.states.get(FERN)
    assert fern.state != "unknown"
    assert fern.attributes["media_id"] == 9
    assert fern.attributes["entity_picture"].startswith(f"/api/image_proxy/{FERN}")

    assert await _fetch(hass, hass_client, FERN) == (HTTPStatus.OK, b"JPEGDATA")
    assert await _fetch(hass, hass_client, FERN) == (HTTPStatus.OK, b"JPEGDATA")
    # Fetched once, then served from the cache.
    mock_api["get_media_thumb"].assert_awaited_once_with(9)


async def test_plant_without_photo(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    mock_api: dict[str, AsyncMock],
    hass_client: ClientSessionGenerator,
) -> None:
    aloe = hass.states.get(ALOE)
    assert aloe.state == "unknown"
    assert aloe.attributes["media_id"] is None
    assert "entity_picture" not in aloe.attributes
    status, _ = await _fetch(hass, hass_client, ALOE)
    assert status != HTTPStatus.OK
    mock_api["get_media_thumb"].assert_not_awaited()


async def test_spot_falls_back_to_plant_photo(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
) -> None:
    for entity_id in (SILL, FLOWERBED):
        attributes = hass.states.get(entity_id).attributes
        assert attributes["media_id"] == 9
        assert attributes["plant_id"] == 5
    shelf = hass.states.get(SHELF)
    assert shelf.state == "unknown"
    assert shelf.attributes["media_id"] is None


async def test_photo_change_moves_state_and_refetches(  # noqa: PLR0913
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    snapshot: dict[str, Any],
    mock_api: dict[str, AsyncMock],
    hass_client: ClientSessionGenerator,
    freezer: FrozenDateTimeFactory,
) -> None:
    await _fetch(hass, hass_client, SILL)
    before = hass.states.get(SILL).state

    freezer.tick(60)
    next(s for s in snapshot["spots"] if s["id"] == 1)["image_media_id"] = 20
    await refresh(hass, loaded_entry)

    sill = hass.states.get(SILL)
    assert sill.state != before
    assert sill.attributes["media_id"] == 20
    assert sill.attributes["plant_id"] is None  # the spot's own photo wins
    mock_api["get_media_thumb"].return_value = (b"SPOTPHOTO", "image/png")
    assert await _fetch(hass, hass_client, SILL) == (HTTPStatus.OK, b"SPOTPHOTO")
    assert mock_api["get_media_thumb"].await_args_list[-1].args == (20,)

    # An unchanged photo keeps its state across polls.
    freezer.tick(60)
    await refresh(hass, loaded_entry)
    assert hass.states.get(SILL).state == sill.state

    # Removing the photo clears the state and picture.
    next(s for s in snapshot["spots"] if s["id"] == 1)["image_media_id"] = None
    next(p for p in snapshot["plants"] if p["id"] == 5)["image_media_id"] = None
    await refresh(hass, loaded_entry)
    assert hass.states.get(SILL).state == "unknown"
    assert "entity_picture" not in hass.states.get(SILL).attributes


async def test_photo_fetch_failure(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    mock_api: dict[str, AsyncMock],
    hass_client: ClientSessionGenerator,
) -> None:
    mock_api["get_media_thumb"].side_effect = PlantasaurusApiClientNotFoundError(
        "Not found"
    )
    status, _ = await _fetch(hass, hass_client, FERN)
    assert status != HTTPStatus.OK

    # Not cached: the next request tries again.
    mock_api["get_media_thumb"].side_effect = None
    assert await _fetch(hass, hass_client, FERN) == (HTTPStatus.OK, b"JPEGDATA")


async def test_photo_removed_with_plant(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    snapshot: dict[str, Any],
) -> None:
    ent_reg = er.async_get(hass)
    assert ent_reg.async_get(ALOE) is not None
    snapshot["plants"] = [p for p in snapshot["plants"] if p["id"] != 7]
    await refresh(hass, loaded_entry)
    assert ent_reg.async_get(ALOE) is None
