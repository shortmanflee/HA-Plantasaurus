"""Technical area names (from area labels like "Area GF-02") in entity ids."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import label_registry as lr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.plantasaurus.const import (
    CONF_AREA_LABEL_PREFIX,
    CONF_SUGGEST_AREA,
    DOMAIN,
)
from custom_components.plantasaurus.naming import technical_name

from .common import SERVER_ID, refresh, setup_entry

if TYPE_CHECKING:
    from typing import Any
    from unittest.mock import AsyncMock

    from homeassistant.core import HomeAssistant


def _label_area(hass: HomeAssistant, area_name: str, *label_names: str) -> str:
    """Create (or reuse) an HA area with the given labels; return its id."""
    labels = lr.async_get(hass)
    label_ids = {
        (labels.async_get_label_by_name(n) or labels.async_create(n)).label_id
        for n in label_names
    }
    areas = ar.async_get(hass)
    area = areas.async_get_area_by_name(area_name) or areas.async_create(area_name)
    areas.async_update(area.id, labels=label_ids)
    return area.id


def _entity_ids(hass: HomeAssistant, entry: MockConfigEntry, spot_id: int) -> set[str]:
    device = dr.async_get(hass).async_get_device(
        identifiers={(DOMAIN, f"{SERVER_ID}_spot_{spot_id}")}
    )
    return {
        e.entity_id for e in er.async_entries_for_device(er.async_get(hass), device.id)
    }


@pytest.mark.parametrize(
    ("label", "prefix", "expected"),
    [
        ("Area GF-02", "Area", "GF-02"),
        ("area gf-02", "Area", "gf-02"),
        ("Area: FF-1", "Area", "FF-1"),
        ("Area  GF-02 ", "Area", "GF-02"),
        ("Areas GF-02", "Area", None),
        ("GF-02", "Area", None),
        ("Area", "Area", None),
        ("Room B1", "Room", "B1"),
        ("Area GF-02", "", None),
    ],
)
def test_technical_name(label: str, prefix: str, expected: str | None) -> None:
    assert technical_name(label, prefix) == expected


async def test_technical_names_in_entity_ids(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: dict[str, AsyncMock]
) -> None:
    _label_area(hass, "Living Room", "Area GF-02", "Indoor")
    await setup_entry(hass, config_entry)

    assert _entity_ids(hass, config_entry, 1) == {
        "image.gf_02_windowsill_photo",
        "sensor.gf_02_windowsill_plants",
        "sensor.gf_02_windowsill_temperature_status",
        "sensor.gf_02_windowsill_soil_moisture_status",
        "sensor.gf_02_windowsill_soil_ec_status",
        "sensor.gf_02_windowsill_air_humidity_status",
        "binary_sensor.gf_02_windowsill_problem",
        "binary_sensor.gf_02_windowsill_device_issue",
        "sensor.gf_02_windowsill_light_status",
        "sensor.gf_02_windowsill_daily_light_integral",
        "sensor.gf_02_windowsill_last_watered",
        "sensor.gf_02_windowsill_last_fed",
        "binary_sensor.gf_02_windowsill_needs_watering",
        "button.gf_02_windowsill_log_watered",
        "button.gf_02_windowsill_log_fed",
        "number.gf_02_windowsill_watering_interval",
    }
    assert hass.states.get("sensor.gf_02_windowsill_plants").state == "4"
    # the device still shows in the Living Room area, named after the spot
    device = dr.async_get(hass).async_get_device(
        identifiers={(DOMAIN, f"{SERVER_ID}_spot_1")}
    )
    assert ar.async_get(hass).async_get_area(device.area_id).name == "Living Room"
    assert device.name == "Windowsill"
    # an area without a technical label keeps the area name
    assert "sensor.back_garden_flowerbed_plants" in _entity_ids(hass, config_entry, 2)
    # links between entities use the new ids
    fern = hass.states.get("sensor.plantasaurus_plants_boston_fern")
    assert fern.attributes["spots"][0]["entity_id"] == "sensor.gf_02_windowsill_plants"


async def test_existing_entity_ids_are_kept(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_api: dict[str, AsyncMock],
    snapshot: dict[str, Any],
) -> None:
    await setup_entry(hass, config_entry)
    assert "sensor.living_room_windowsill_plants" in _entity_ids(hass, config_entry, 1)

    # labelling the area later doesn't rename existing entities...
    _label_area(hass, "Living Room", "Area GF-02")
    await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()
    assert "sensor.living_room_windowsill_plants" in _entity_ids(hass, config_entry, 1)

    # ...but new spots in that area get the technical name
    snapshot["spots"].append(
        {**snapshot["spots"][2], "id": 9, "name": "Plant stand", "area_id": 1}
    )
    await refresh(hass, config_entry)
    assert "sensor.gf_02_plant_stand_plants" in _entity_ids(hass, config_entry, 9)


async def test_device_area_set_by_user_wins(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: dict[str, AsyncMock]
) -> None:
    # The user already moved the spot's device to the kitchen (e.g. before its
    # entities were created), so the kitchen's technical name applies.
    kitchen = _label_area(hass, "Kitchen", "Area GF-03")
    config_entry.add_to_hass(hass)
    dr.async_get(hass).async_get_or_create(
        config_entry_id=config_entry.entry_id,
        identifiers={(DOMAIN, f"{SERVER_ID}_spot_1")},
        name="Windowsill",
        suggested_area=None,
    )
    device = dr.async_get(hass).async_get_device(
        identifiers={(DOMAIN, f"{SERVER_ID}_spot_1")}
    )
    dr.async_get(hass).async_update_device(device.id, area_id=kitchen)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert "sensor.gf_03_windowsill_plants" in _entity_ids(hass, config_entry, 1)


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ({CONF_AREA_LABEL_PREFIX: "Room"}, "sensor.b1_windowsill_plants"),
        ({CONF_AREA_LABEL_PREFIX: ""}, "sensor.living_room_windowsill_plants"),
        (
            {CONF_SUGGEST_AREA: False},  # device in no area: nothing to look up
            "sensor.living_room_windowsill_plants",
        ),
    ],
)
async def test_prefix_option(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_api: dict[str, AsyncMock],
    options: dict[str, Any],
    expected: str,
) -> None:
    _label_area(hass, "Living Room", "Area GF-02", "Room B1")
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=config_entry.title,
        unique_id=SERVER_ID,
        data=dict(config_entry.data),
        options=options,
    )
    await setup_entry(hass, entry)
    assert expected in _entity_ids(hass, entry, 1)
