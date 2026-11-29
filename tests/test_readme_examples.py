"""The README's dashboard and automation templates work against real entities."""

# ruff: noqa: RUF001 - the dashboard uses a real multiplication sign

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.template import Template

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from pytest_homeassistant_custom_component.common import MockConfigEntry

# Keep in step with the "Dashboard" section of README.md.
DASHBOARD = """
{%- set spots = states.sensor
     | selectattr('attributes.occupants', 'defined')
     | sort(attribute='attributes.sort_order')
     | list %}
{%- for area, items in spots | groupby('attributes.area') %}
## {{ area }}
{%- for spot in items %}
{%- set problem = device_entities(device_id(spot.entity_id))
     | select('search', '_problem$') | first %}
**{{ spot.attributes.spot }}**{{ ' ⚠️' if is_state(problem, 'on') }}
{%- for plant in spot.attributes.occupants %}
- {{ plant.name }}{{ ' ×' ~ plant.quantity if plant.quantity > 1 }}
{%- else %}
- *empty*
{%- endfor %}
{% endfor %}
{%- endfor %}
"""

# Keep in step with the "Log watering when a zone finishes" automation in README.md.
SPOTS_ON_ZONE = """
{{ states.sensor
   | selectattr('attributes.irrigation_zone_device_id', 'defined')
   | selectattr('attributes.irrigation_zone_device_id', 'eq',
                device_id(trigger.entity_id))
   | map(attribute='entity_id') | list }}
"""


async def test_dashboard_template(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    rendered = Template(DASHBOARD, hass).async_render(parse_result=False)
    lines = [line for line in rendered.splitlines() if line.strip()]
    assert lines == [
        "## Back Garden",
        "**Flowerbed**",
        "- Boston fern",
        "## Living Room",
        "**Windowsill**",
        "- Boston fern ×3",
        "- Monty",
        "**Shelf**",
        "- *empty*",
    ]


async def test_spots_on_zone_template(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    # Pretend the flowerbed's zone is a real valve entity whose device id matches.
    device = dr.async_get(hass).async_get_device(
        identifiers={("plantasaurus", f"{loaded_entry.unique_id}_spot_2")}
    )
    hass.states.async_set(
        "sensor.back_garden_flowerbed_plants",
        "1",
        {
            **hass.states.get("sensor.back_garden_flowerbed_plants").attributes,
            "irrigation_zone_device_id": device.id,
        },
    )
    rendered = Template(SPOTS_ON_ZONE, hass).async_render(
        {"trigger": {"entity_id": "sensor.back_garden_flowerbed_plants"}}
    )
    assert rendered == ["sensor.back_garden_flowerbed_plants"]
