"""
Technical area names in entity ids.

Some setups give each Home Assistant area a label holding a short technical name, for
example the area "Living Room" labelled "Area GF-02". Entities in that area are then
expected to be named after the technical name: `sensor.gf_02_windowsill_plants` rather
than `sensor.living_room_windowsill_plants`.

When a spot's device sits in such an area, its entities suggest that id the first time
they are registered. Ids that already exist are never changed, so renames made in Home
Assistant are kept.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import label_registry as lr
from homeassistant.util import slugify

from .const import (
    CONF_AREA_LABEL_PREFIX,
    CONF_SUGGEST_AREA,
    DEFAULT_AREA_LABEL_PREFIX,
    DEFAULT_SUGGEST_AREA,
    DOMAIN,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .data import PlantasaurusConfigEntry


def technical_name(label_name: str, prefix: str) -> str | None:
    """Return 'GF-02' from the label 'Area GF-02' (prefix 'Area'), else None."""
    if not prefix.strip():
        return None
    match = re.fullmatch(
        rf"\s*{re.escape(prefix.strip())}[\s:]+(\S.*?)\s*", label_name, re.IGNORECASE
    )
    return match.group(1) if match else None


def area_technical_slug(
    hass: HomeAssistant, area_id: str | None, prefix: str
) -> str | None:
    """Return the slug of an area's technical name ('gf_02'), if it has one."""
    if area_id is None or (area := ar.async_get(hass).async_get_area(area_id)) is None:
        return None
    labels = lr.async_get(hass)
    names = sorted(
        name
        for label_id in area.labels
        if (label := labels.async_get_label(label_id)) is not None
        and (name := technical_name(label.name, prefix))
    )
    return slugify(names[0]) if names else None


def spot_area_id(
    hass: HomeAssistant,
    entry: PlantasaurusConfigEntry,
    device_key: str,
    area_name: str | None,
) -> str | None:
    """
    Return the HA area a spot's device is in, or will be in once it is created.

    An existing device keeps whatever area it has (the user may have moved it). A new
    device goes into the area named like its Plantasaurus area, when that option is on.
    """
    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, device_key)})
    if device is not None:
        return device.area_id
    if area_name and entry.options.get(CONF_SUGGEST_AREA, DEFAULT_SUGGEST_AREA):
        area = ar.async_get(hass).async_get_area_by_name(area_name)
        return area.id if area else None
    return None


def technical_object_id(  # noqa: PLR0913 - all keyword-only
    hass: HomeAssistant,
    entry: PlantasaurusConfigEntry,
    *,
    device_key: str,
    area_name: str | None,
    device_name: str,
    entity_name: str | None,
) -> str | None:
    """Return 'gf_02_windowsill_plants' when the spot's area has a technical name."""
    prefix = entry.options.get(CONF_AREA_LABEL_PREFIX, DEFAULT_AREA_LABEL_PREFIX)
    area_id = spot_area_id(hass, entry, device_key, area_name)
    slug = area_technical_slug(hass, area_id, prefix)
    if slug is None:
        return None
    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, device_key)})
    if device is not None:
        device_name = device.name_by_user or device.name or device_name
    return slugify(" ".join(part for part in (slug, device_name, entity_name) if part))
