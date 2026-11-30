"""Setup, devices, and keeping the registries in step with the server."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.plantasaurus.api import (
    PlantasaurusApiClientAuthenticationError,
    PlantasaurusApiClientCommunicationError,
    PlantasaurusApiClientNotFoundError,
)
from custom_components.plantasaurus.const import CONF_SUGGEST_AREA, DOMAIN

from .common import SERVER_ID, refresh, setup_entry

if TYPE_CHECKING:
    from unittest.mock import AsyncMock

    from homeassistant.core import HomeAssistant
    from pytest_homeassistant_custom_component.typing import WebSocketGenerator


def _device(hass: HomeAssistant, key: str) -> dr.DeviceEntry | None:
    return dr.async_get(hass).async_get_device(identifiers={(DOMAIN, key)})


async def test_setup_creates_devices(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    assert loaded_entry.state is ConfigEntryState.LOADED

    hub = _device(hass, SERVER_ID)
    assert hub is not None
    assert hub.sw_version == "0.2.0"
    assert hub.configuration_url == "http://plantasaurus.test:8000"

    plants = _device(hass, f"{SERVER_ID}_plants")
    assert plants is not None
    assert plants.via_device_id == hub.id

    windowsill = _device(hass, f"{SERVER_ID}_spot_1")
    assert windowsill is not None
    assert windowsill.name == "Windowsill"
    assert windowsill.model == "Spot"
    assert windowsill.via_device_id == hub.id
    area = ar.async_get(hass).async_get_area(windowsill.area_id)
    assert area is not None
    assert area.name == "Living Room"

    assert _device(hass, f"{SERVER_ID}_spot_2").name == "Flowerbed"
    assert _device(hass, f"{SERVER_ID}_spot_3") is not None

    # 3 plants x (sensor + photo), 3 spots x 16 entities, 3 hub sensors/binary
    # sensors + 1 button
    entities = er.async_entries_for_config_entry(
        er.async_get(hass), loaded_entry.entry_id
    )
    assert len(entities) == 3 * 2 + 3 * 16 + 4


async def test_suggest_area_off(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: dict[str, AsyncMock]
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=config_entry.title,
        unique_id=SERVER_ID,
        data=dict(config_entry.data),
        options={CONF_SUGGEST_AREA: False},
    )
    await setup_entry(hass, entry)
    device = _device(hass, f"{SERVER_ID}_spot_1")
    assert device.area_id is None
    assert device.name == "Living Room Windowsill"  # the area has to be in the name
    assert hass.states.get("sensor.living_room_windowsill_plants").state == "4"


@pytest.mark.parametrize(
    ("error", "state"),
    [
        (PlantasaurusApiClientCommunicationError("down"), ConfigEntryState.SETUP_RETRY),
        (PlantasaurusApiClientAuthenticationError("no"), ConfigEntryState.SETUP_ERROR),
        (PlantasaurusApiClientNotFoundError("old"), ConfigEntryState.SETUP_ERROR),
    ],
)
async def test_setup_errors(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_api: dict[str, AsyncMock],
    error: Exception,
    state: ConfigEntryState,
) -> None:
    mock_api["get_snapshot"].side_effect = error
    await setup_entry(hass, config_entry)
    assert config_entry.state is state


async def test_auth_failure_starts_reauth(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: dict[str, AsyncMock]
) -> None:
    mock_api["get_snapshot"].side_effect = PlantasaurusApiClientAuthenticationError(
        "no"
    )
    await setup_entry(hass, config_entry)
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == [SOURCE_REAUTH]


@pytest.mark.parametrize(
    "change",
    [
        {"server": {"id": "someone-else", "version": "0.2.0"}},
        {"server": {"id": SERVER_ID, "version": "0.1.9"}},
        {"api_version": 2},
    ],
    ids=["other-server", "old-version", "new-api-version"],
)
async def test_unusable_server_fails_setup(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_api: dict[str, AsyncMock],
    snapshot: dict[str, Any],
    change: dict[str, Any],
) -> None:
    snapshot.update(change)
    await setup_entry(hass, config_entry)
    assert config_entry.state is ConfigEntryState.SETUP_ERROR


async def test_server_swap_after_setup_makes_entities_unavailable(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, snapshot: dict[str, Any]
) -> None:
    snapshot["server"]["id"] = "someone-else"
    await refresh(hass, loaded_entry)
    assert hass.states.get("sensor.plantasaurus_active_plants").state == "unavailable"
    assert hass.states.get("binary_sensor.plantasaurus_connected").state == "off"


async def test_new_spot_and_plant_are_added(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, snapshot: dict[str, Any]
) -> None:
    shed = {**snapshot["spots"][2], "id": 9, "name": "Shed", "area_id": 2}
    snapshot["spots"].append(shed)
    snapshot["plants"].append(
        {**snapshot["plants"][0], "id": 20, "common_name": "Basil", "cultivar": None}
    )
    await refresh(hass, loaded_entry)

    assert _device(hass, f"{SERVER_ID}_spot_9").name == "Shed"
    assert hass.states.get("sensor.back_garden_shed_plants").state == "0"
    assert hass.states.get("sensor.plantasaurus_plants_basil").state == "0"


async def test_removed_spot_and_plant_are_cleaned_up(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, snapshot: dict[str, Any]
) -> None:
    assert hass.states.get("sensor.plantasaurus_plants_aloe") is not None
    snapshot["spots"] = [s for s in snapshot["spots"] if s["id"] != 3]
    snapshot["plants"] = [p for p in snapshot["plants"] if p["id"] != 7]
    await refresh(hass, loaded_entry)

    assert _device(hass, f"{SERVER_ID}_spot_3") is None
    assert hass.states.get("sensor.living_room_shelf_plants") is None
    assert er.async_get(hass).async_get("sensor.plantasaurus_plants_aloe") is None
    assert hass.states.get("sensor.plantasaurus_plants_aloe") is None

    # ...and they come back if the server has them again (e.g. after a restore)
    snapshot["spots"].append(
        {**snapshot["spots"][0], "id": 3, "name": "Shelf", "area_id": 1}
    )
    await refresh(hass, loaded_entry)
    assert _device(hass, f"{SERVER_ID}_spot_3") is not None
    assert hass.states.get("sensor.living_room_shelf_plants") is not None


async def test_spot_rename_follows_server(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, snapshot: dict[str, Any]
) -> None:
    next(s for s in snapshot["spots"] if s["id"] == 1)["name"] = "Bay window"
    await refresh(hass, loaded_entry)
    assert _device(hass, f"{SERVER_ID}_spot_1").name == "Bay window"
    # entity ids are kept, so history and dashboards keep working
    assert hass.states.get("sensor.living_room_windowsill_plants") is not None


async def test_unload(hass: HomeAssistant, loaded_entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_unload(loaded_entry.entry_id)
    await hass.async_block_till_done()
    assert loaded_entry.state is ConfigEntryState.NOT_LOADED


async def test_remove_device(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    hass_ws_client: WebSocketGenerator,
) -> None:
    assert await async_setup_component(hass, "config", {})
    client = await hass_ws_client(hass)

    async def remove(key: str) -> bool:
        device = _device(hass, key)
        await client.send_json_auto_id(
            {
                "type": "config/device_registry/remove_config_entry",
                "config_entry_id": loaded_entry.entry_id,
                "device_id": device.id,
            }
        )
        return (await client.receive_json())["success"]

    assert not await remove(SERVER_ID)
    assert not await remove(f"{SERVER_ID}_plants")
    assert not await remove(f"{SERVER_ID}_spot_1")  # still on the server

    stale = dr.async_get(hass).async_get_or_create(
        config_entry_id=loaded_entry.entry_id,
        identifiers={(DOMAIN, f"{SERVER_ID}_spot_99")},
    )
    assert stale is not None
    assert await remove(f"{SERVER_ID}_spot_99")
