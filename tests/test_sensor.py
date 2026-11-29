"""Sensors and binary sensors, including live status from linked monitor devices."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT, UnitOfTemperature
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from .common import refresh, setup_entry

if TYPE_CHECKING:
    from unittest.mock import AsyncMock

    from homeassistant.core import HomeAssistant

SILL = "living_room_windowsill"


def _status(hass: HomeAssistant, metric: str, spot: str = SILL) -> str:
    return hass.states.get(f"sensor.{spot}_{metric}_status").state


def _problem(hass: HomeAssistant, spot: str = SILL) -> Any:
    return hass.states.get(f"binary_sensor.{spot}_problem")


def _make_device(
    hass: HomeAssistant, name: str, sensors: dict[str, str]
) -> tuple[str, dict[str, str]]:
    """Register a device from another integration with sensors of the given classes."""
    other = MockConfigEntry(domain="test")
    other.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=other.entry_id, identifiers={("test", name)}, name=name
    )
    ent_reg = er.async_get(hass)
    entity_ids = {}
    for key, device_class in sensors.items():
        entry = ent_reg.async_get_or_create(
            "sensor",
            "test",
            f"{name}_{key}",
            device_id=device.id,
            original_device_class=device_class,
            suggested_object_id=f"{name}_{key}",
            config_entry=other,
        )
        entity_ids[key] = entry.entity_id
    return device.id, entity_ids


@pytest.fixture
def monitors(hass: HomeAssistant, snapshot: dict[str, Any]) -> dict[str, str]:
    """Register a plant monitor and humidity monitor, linked like the server does."""
    monitor_id, monitor = _make_device(
        hass,
        "flower_care",
        {
            "temperature": "temperature",
            "moisture": "moisture",
            "conductivity": "conductivity",
            "battery": "battery",
        },
    )
    humidity_id, humidity = _make_device(
        hass, "lounge_hygro", {"humidity": "humidity", "temperature": "temperature"}
    )
    text = (
        json.dumps(snapshot)
        .replace("MONITOR_DEVICE", monitor_id)
        .replace("HUMIDITY_DEVICE", humidity_id)
    )
    snapshot.clear()
    snapshot.update(json.loads(text))
    hass.states.async_set(
        monitor["temperature"],
        "20",
        {ATTR_UNIT_OF_MEASUREMENT: UnitOfTemperature.CELSIUS},
    )
    hass.states.async_set(monitor["moisture"], "45")
    hass.states.async_set(monitor["conductivity"], "800")
    hass.states.async_set(humidity["humidity"], "60")
    hass.states.async_set(
        humidity["temperature"],
        "35",
        {ATTR_UNIT_OF_MEASUREMENT: UnitOfTemperature.CELSIUS},
    )
    return {**monitor, "humidity": humidity["humidity"]}


async def test_hub_sensors(hass: HomeAssistant, loaded_entry: MockConfigEntry) -> None:
    active = hass.states.get("sensor.plantasaurus_active_plants")
    assert active.state == "5"
    assert active.attributes["instances"] == 3
    assert active.attributes["plant_types"] == 2
    assert active.attributes["spots"] == 3
    issues = hass.states.get("sensor.plantasaurus_device_issues")
    assert issues.state == "1"
    assert issues.attributes["issues"][0]["device_name"] == "Front Lawn Zone"
    assert hass.states.get("binary_sensor.plantasaurus_connected").state == "on"


async def test_plant_sensor(hass: HomeAssistant, loaded_entry: MockConfigEntry) -> None:
    fern = hass.states.get("sensor.plantasaurus_plants_boston_fern")
    assert fern.state == "4"
    assert fern.attributes["friendly_name"] == "Plantasaurus plants Boston fern"
    assert fern.attributes["instances"] == 2
    assert fern.attributes["soil_moisture_range"] == {"min": 30, "max": 70}
    assert [s["entity_id"] for s in fern.attributes["spots"]] == [
        "sensor.living_room_windowsill_plants",
        "sensor.back_garden_flowerbed_plants",
    ]
    assert fern.attributes["spots"][0]["name"] == "Living Room Windowsill"
    monstera = hass.states.get("sensor.plantasaurus_plants_monstera_thai_constellation")
    assert monstera.attributes["cultivar"] == "Thai Constellation"
    assert hass.states.get("sensor.plantasaurus_plants_aloe").state == "0"


async def test_spot_plants_sensor(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    sill = hass.states.get("sensor.living_room_windowsill_plants")
    assert sill.state == "4"
    assert sill.attributes["area"] == "Living Room"
    assert sill.attributes["spot"] == "Windowsill"
    assert sill.attributes["aspect"] == "S"
    assert sill.attributes["occupants"] == [
        {
            "instance_id": 12,
            "name": "Boston fern",
            "plant_name": "Boston fern",
            "nickname": None,
            "quantity": 3,
            "position": None,
            "plant_id": 5,
            "plant_entity_id": "sensor.plantasaurus_plants_boston_fern",
        },
        {
            "instance_id": 11,
            "name": "Monty",
            "plant_name": "Monstera",
            "nickname": "Monty",
            "quantity": 1,
            "position": "2",
            "plant_id": 3,
            "plant_entity_id": "sensor.plantasaurus_plants_monstera_thai_constellation",
        },
    ]
    assert hass.states.get("sensor.living_room_shelf_plants").state == "0"


async def test_device_issue(hass: HomeAssistant, loaded_entry: MockConfigEntry) -> None:
    bed = hass.states.get("binary_sensor.back_garden_flowerbed_device_issue")
    assert bed.state == "on"
    assert bed.attributes["irrigation_zone"]["problem"] == "deleted"
    assert (
        hass.states.get("binary_sensor.living_room_windowsill_device_issue").state
        == "off"
    )


async def test_status_without_sensors(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    # MONITOR_DEVICE isn't a real HA device, so nothing measures the windowsill
    assert _status(hass, "soil_moisture") == "no_sensor"
    # no plants in the shelf, so no range
    assert _status(hass, "temperature", "living_room_shelf") == "no_range"
    # the flowerbed's only plant has no EC range
    assert _status(hass, "soil_ec", "back_garden_flowerbed") == "no_range"
    assert _problem(hass).state == "off"


async def test_status_from_linked_monitors(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_api: dict[str, AsyncMock],
    monitors: dict[str, str],
) -> None:
    await setup_entry(hass, config_entry)

    assert _status(hass, "temperature") == "ok"
    assert _status(hass, "soil_moisture") == "ok"
    assert _status(hass, "soil_ec") == "ok"
    assert _status(hass, "air_humidity") == "ok"
    assert _problem(hass).state == "off"

    moisture = hass.states.get(f"sensor.{SILL}_soil_moisture_status")
    assert moisture.attributes["current"] == 45
    assert moisture.attributes["min"] == 30
    assert moisture.attributes["max"] == 60
    assert moisture.attributes["source_entity_id"] == monitors["moisture"]
    assert moisture.attributes["min_limited_by"] == [
        "sensor.plantasaurus_plants_boston_fern"
    ]
    assert moisture.attributes["max_limited_by"] == [
        "sensor.plantasaurus_plants_monstera_thai_constellation"
    ]
    # air humidity comes from the area's humidity monitor, not the plant monitor
    humidity = hass.states.get(f"sensor.{SILL}_air_humidity_status")
    assert humidity.attributes["source_entity_id"] == monitors["humidity"]

    # Readings change: statuses follow straight away, without polling the server.
    hass.states.async_set(monitors["moisture"], "12")
    await hass.async_block_till_done()
    assert _status(hass, "soil_moisture") == "low"
    problem = _problem(hass)
    assert problem.state == "on"
    assert problem.attributes["problems"] == ["soil_moisture"]

    hass.states.async_set(
        monitors["temperature"],
        "88",
        {ATTR_UNIT_OF_MEASUREMENT: UnitOfTemperature.FAHRENHEIT},
    )
    await hass.async_block_till_done()
    assert _status(hass, "temperature") == "high"  # 31.1 °C > 28
    assert _problem(hass).attributes["problems"] == ["temperature", "soil_moisture"]

    hass.states.async_set(monitors["moisture"], "unavailable")
    hass.states.async_set(
        monitors["temperature"],
        "70",
        {ATTR_UNIT_OF_MEASUREMENT: UnitOfTemperature.FAHRENHEIT},
    )
    await hass.async_block_till_done()
    assert _status(hass, "soil_moisture") == "unknown"
    assert _status(hass, "temperature") == "ok"  # 21.1 °C
    assert _problem(hass).state == "off"


async def test_status_follows_range_changes(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_api: dict[str, AsyncMock],
    monitors: dict[str, str],
    snapshot: dict[str, Any],
) -> None:
    await setup_entry(hass, config_entry)
    sill = next(s for s in snapshot["spots"] if s["id"] == 1)
    ec = next(m for m in sill["ranges"]["metrics"] if m["metric"] == "soil_ec")
    ec.update({"min": 1000, "max": 900, "conflict": True})
    await refresh(hass, config_entry)
    assert _status(hass, "soil_ec") == "conflict"
    assert _problem(hass).state == "on"

    # unlinking the plant monitor on the server
    sill["plant_monitor"] = None
    sill["plant_monitor_device_id"] = None
    ec.update({"min": 350, "max": 2000, "conflict": False})
    await refresh(hass, config_entry)
    assert _status(hass, "soil_moisture") == "no_sensor"
    assert _status(hass, "air_humidity") == "ok"  # still the area's humidity monitor
    hass.states.async_set(monitors["moisture"], "5")
    await hass.async_block_till_done()
    assert _status(hass, "soil_moisture") == "no_sensor"


async def test_links_follow_entity_renames(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    er.async_get(hass).async_update_entity(
        "sensor.plantasaurus_plants_boston_fern", new_entity_id="sensor.fern"
    )
    await hass.async_block_till_done()
    sill = hass.states.get("sensor.living_room_windowsill_plants")
    assert sill.attributes["occupants"][0]["plant_entity_id"] == "sensor.fern"


async def test_monitor_sensor_added_later_is_picked_up(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_api: dict[str, AsyncMock],
    snapshot: dict[str, Any],
) -> None:
    device_id, _ = _make_device(hass, "late_monitor", {})
    sill = next(s for s in snapshot["spots"] if s["id"] == 1)
    sill["plant_monitor"]["device_id"] = device_id
    await setup_entry(hass, config_entry)
    assert _status(hass, "soil_moisture") == "no_sensor"

    other = MockConfigEntry(domain="test")
    other.add_to_hass(hass)
    entry = er.async_get(hass).async_get_or_create(
        "sensor",
        "test",
        "late_moisture",
        device_id=device_id,
        original_device_class="moisture",
        config_entry=other,
    )
    hass.states.async_set(entry.entity_id, "80")
    await hass.async_block_till_done()
    assert _status(hass, "soil_moisture") == "high"
