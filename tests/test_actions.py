"""Buttons and the plantasaurus.log_event action."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
import voluptuous as vol
from homeassistant.const import ATTR_AREA_ID, ATTR_DEVICE_ID, ATTR_ENTITY_ID
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr

from custom_components.plantasaurus.api import PlantasaurusApiClientRequestError
from custom_components.plantasaurus.const import DOMAIN, SERVICE_LOG_EVENT

from .common import SERVER_ID

if TYPE_CHECKING:
    from unittest.mock import AsyncMock

    from homeassistant.core import HomeAssistant
    from pytest_homeassistant_custom_component.common import MockConfigEntry


def _spot_device_id(hass: HomeAssistant, spot_id: int) -> str:
    device = dr.async_get(hass).async_get_device(
        identifiers={(DOMAIN, f"{SERVER_ID}_spot_{spot_id}")}
    )
    assert device is not None
    return device.id


async def _press(hass: HomeAssistant, entity_id: str) -> None:
    await hass.services.async_call(
        "button", "press", {ATTR_ENTITY_ID: entity_id}, blocking=True
    )


async def test_log_watered_button(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, mock_api: dict[str, AsyncMock]
) -> None:
    await _press(hass, "button.living_room_windowsill_log_watered")
    mock_api["log_spot_event"].assert_awaited_once_with(
        1,
        "watered",
        occurred_at=None,
        notes="Logged from Home Assistant",
        data=None,
        instance_ids=None,
    )


async def test_log_watered_button_error(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, mock_api: dict[str, AsyncMock]
) -> None:
    mock_api["log_spot_event"].side_effect = PlantasaurusApiClientRequestError("nope")
    with pytest.raises(HomeAssistantError, match="nope"):
        await _press(hass, "button.living_room_windowsill_log_watered")


async def test_recheck_devices_button(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, mock_api: dict[str, AsyncMock]
) -> None:
    calls = mock_api["get_snapshot"].await_count
    await _press(hass, "button.plantasaurus_re_check_linked_devices")
    await hass.async_block_till_done()
    mock_api["sync_ha_devices"].assert_awaited_once()
    assert mock_api["get_snapshot"].await_count > calls


async def test_log_event_by_device(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, mock_api: dict[str, AsyncMock]
) -> None:
    mock_api["log_spot_event"].return_value = [{"id": 1, "instance_id": 12}]
    response = await hass.services.async_call(
        DOMAIN,
        SERVICE_LOG_EVENT,
        {
            ATTR_DEVICE_ID: _spot_device_id(hass, 1),
            "event_type": "fed",
            "notes": "Tomato feed",
            "occurred_at": "2026-11-29 08:30:00",
            "data": {"feed": "tomato"},
        },
        blocking=True,
        return_response=True,
    )
    assert response == {"events": [{"id": 1, "instance_id": 12}]}
    mock_api["log_spot_event"].assert_awaited_once_with(
        1,
        "fed",
        # naive times are HA local time (US/Pacific in tests), sent as UTC
        occurred_at=datetime(2026, 11, 29, 16, 30, tzinfo=UTC),
        notes="Tomato feed",
        data={"feed": "tomato"},
        instance_ids=None,
    )


async def test_log_event_by_entity_and_area(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, mock_api: dict[str, AsyncMock]
) -> None:
    living_room = dr.async_get(hass).async_get(_spot_device_id(hass, 1)).area_id
    await hass.services.async_call(
        DOMAIN,
        SERVICE_LOG_EVENT,
        {
            ATTR_ENTITY_ID: "sensor.back_garden_flowerbed_plants",
            ATTR_AREA_ID: living_room,
            "event_type": "watered",
        },
        blocking=True,
    )
    spots = sorted(call.args[0] for call in mock_api["log_spot_event"].await_args_list)
    assert spots == [1, 2, 3]


async def test_log_event_instance_ids_are_split_between_spots(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, mock_api: dict[str, AsyncMock]
) -> None:
    await hass.services.async_call(
        DOMAIN,
        SERVICE_LOG_EVENT,
        {
            ATTR_DEVICE_ID: [_spot_device_id(hass, 1), _spot_device_id(hass, 2)],
            "event_type": "pruned",
            "instance_ids": [11, 13],
        },
        blocking=True,
    )
    calls = {
        call.args[0]: call.kwargs["instance_ids"]
        for call in mock_api["log_spot_event"].await_args_list
    }
    assert calls == {1: [11], 2: [13]}


async def test_log_event_unknown_instance_logs_nothing(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, mock_api: dict[str, AsyncMock]
) -> None:
    with pytest.raises(ServiceValidationError, match="13"):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_LOG_EVENT,
            {
                ATTR_DEVICE_ID: _spot_device_id(hass, 1),
                "event_type": "watered",
                "instance_ids": [11, 13],
            },
            blocking=True,
        )
    mock_api["log_spot_event"].assert_not_awaited()


async def test_log_event_needs_a_spot(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, mock_api: dict[str, AsyncMock]
) -> None:
    hub = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, SERVER_ID)})
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_LOG_EVENT,
            {ATTR_DEVICE_ID: hub.id, "event_type": "watered"},
            blocking=True,
        )
    mock_api["log_spot_event"].assert_not_awaited()


async def test_log_event_rejects_lifecycle_types(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_LOG_EVENT,
            {ATTR_DEVICE_ID: _spot_device_id(hass, 1), "event_type": "moved"},
            blocking=True,
        )
