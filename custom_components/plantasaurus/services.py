"""The `plantasaurus.log_event` action: log a care event for targeted spots."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.target import (
    TargetSelection,
    async_extract_referenced_entity_ids,
)
from homeassistant.util import dt as dt_util

from .api import PlantasaurusApiClientError
from .const import CARE_EVENT_TYPES, DOMAIN, SERVICE_LOG_EVENT
from .entity import parse_spot_device_key

if TYPE_CHECKING:
    from .data import PlantasaurusConfigEntry

ATTR_EVENT_TYPE = "event_type"
ATTR_NOTES = "notes"
ATTR_OCCURRED_AT = "occurred_at"
ATTR_DATA = "data"
ATTR_INSTANCE_IDS = "instance_ids"

LOG_EVENT_SCHEMA = vol.Schema(
    {
        **cv.TARGET_SERVICE_FIELDS,
        vol.Required(ATTR_EVENT_TYPE): vol.In(CARE_EVENT_TYPES),
        vol.Optional(ATTR_NOTES): cv.string,
        vol.Optional(ATTR_OCCURRED_AT): cv.datetime,
        vol.Optional(ATTR_DATA): dict,
        vol.Optional(ATTR_INSTANCE_IDS): vol.All(cv.ensure_list, [vol.Coerce(int)]),
    }
)


def _targeted_spots(
    hass: HomeAssistant, call: ServiceCall
) -> list[tuple[PlantasaurusConfigEntry, int]]:
    """Return (entry, spot id) for every spot targeted directly or via entity/area."""
    selected = async_extract_referenced_entity_ids(hass, TargetSelection(call.data))
    ent_reg = er.async_get(hass)
    device_ids = set(selected.referenced_devices)
    for entity_id in selected.referenced | selected.indirectly_referenced:
        entry = ent_reg.async_get(entity_id)
        if entry is not None and entry.platform == DOMAIN and entry.device_id:
            device_ids.add(entry.device_id)

    dev_reg = dr.async_get(hass)
    found: dict[tuple[str, int], tuple[PlantasaurusConfigEntry, int]] = {}
    for device_id in device_ids:
        device = dev_reg.async_get(device_id)
        if device is None:
            continue
        for config_entry_id in device.config_entries:
            config_entry = hass.config_entries.async_get_entry(config_entry_id)
            if (
                config_entry is None
                or config_entry.domain != DOMAIN
                or not config_entry.unique_id
            ):
                continue
            for domain, key in device.identifiers:
                spot_id = (
                    parse_spot_device_key(config_entry.unique_id, key)
                    if domain == DOMAIN
                    else None
                )
                if spot_id is not None:
                    found[(config_entry.entry_id, spot_id)] = (config_entry, spot_id)
    return [found[key] for key in sorted(found)]


async def _async_log_event(call: ServiceCall) -> ServiceResponse:
    hass = call.hass
    targets = _targeted_spots(hass, call)
    if not targets:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="no_spots_targeted"
        )

    occurred_at = call.data.get(ATTR_OCCURRED_AT)
    if occurred_at is not None:
        occurred_at = dt_util.as_utc(
            occurred_at
        )  # naive times are taken as HA's local time
    wanted: set[int] | None = (
        set(call.data[ATTR_INSTANCE_IDS]) if ATTR_INSTANCE_IDS in call.data else None
    )

    # Split instance_ids between spots first, so nothing is logged if one is wrong.
    plan: list[tuple[PlantasaurusConfigEntry, int, list[int] | None]] = []
    matched: set[int] = set()
    for entry, spot_id in targets:
        if entry.state is not ConfigEntryState.LOADED:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="entry_not_loaded",
                translation_placeholders={"title": entry.title},
            )
        if wanted is None:
            plan.append((entry, spot_id, None))
            continue
        spot = entry.runtime_data.coordinator.data.spots.get(spot_id)
        here = sorted(wanted & {o.instance_id for o in spot.occupants}) if spot else []
        matched.update(here)
        if here:
            plan.append((entry, spot_id, here))
    if wanted is not None and (missing := wanted - matched):
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="instances_not_in_spots",
            translation_placeholders={"ids": ", ".join(map(str, sorted(missing)))},
        )

    events: list[dict[str, Any]] = []
    for entry, spot_id, instance_ids in plan:
        try:
            events.extend(
                await entry.runtime_data.client.async_log_spot_event(
                    spot_id,
                    call.data[ATTR_EVENT_TYPE],
                    occurred_at=occurred_at,
                    notes=call.data.get(ATTR_NOTES),
                    data=call.data.get(ATTR_DATA),
                    instance_ids=instance_ids,
                )
            )
        except PlantasaurusApiClientError as exception:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="log_event_failed",
                translation_placeholders={"error": str(exception)},
            ) from exception
    return {"events": events}


def async_setup_services(hass: HomeAssistant) -> None:
    """Register the integration's actions (once, for all entries)."""
    hass.services.async_register(
        DOMAIN,
        SERVICE_LOG_EVENT,
        _async_log_event,
        schema=LOG_EVENT_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
