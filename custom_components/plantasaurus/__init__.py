"""
The Plantasaurus integration.

Polls a Plantasaurus server and shows its areas, spots and plants in Home Assistant.
https://github.com/shortmanflee/HA-Plantasaurus
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.const import CONF_URL, Platform
from homeassistant.core import callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.translation import async_get_translations
from homeassistant.loader import async_get_loaded_integration

from .api import PlantasaurusApiClient
from .autolog import async_start_autolog
from .const import (
    CONF_API_TOKEN,
    CONF_IRRIGATION_LOGGING,
    CONF_MOISTURE_LOGGING,
    CONF_MOISTURE_RISE,
    DEFAULT_IRRIGATION_LOGGING,
    DEFAULT_MOISTURE_LOGGING,
    DEFAULT_MOISTURE_RISE,
    DOMAIN,
)
from .coordinator import PlantasaurusDataUpdateCoordinator
from .data import PlantasaurusData
from .entity import (
    parse_spot_device_key,
    plant_unique_id,
    plants_device_key,
    spot_device_name,
)
from .light import LightTracker
from .services import async_setup_services

if TYPE_CHECKING:
    from collections.abc import Callable

    from homeassistant.core import Event, HomeAssistant
    from homeassistant.helpers.typing import ConfigType

    from .data import PlantasaurusConfigEntry
    from .models import Snapshot

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.IMAGE,
    Platform.NUMBER,
    Platform.SENSOR,
]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:  # noqa: ARG001
    """Register actions once, whatever entries exist."""
    async_setup_services(hass)
    return True


async def async_setup_entry(
    hass: HomeAssistant, entry: PlantasaurusConfigEntry
) -> bool:
    """Set up one Plantasaurus server."""
    client = PlantasaurusApiClient(
        url=entry.data[CONF_URL],
        token=entry.data[CONF_API_TOKEN],
        session=async_get_clientsession(hass),
    )
    coordinator = PlantasaurusDataUpdateCoordinator(hass, entry, client)
    entry.runtime_data = PlantasaurusData(
        client=client,
        coordinator=coordinator,
        integration=async_get_loaded_integration(hass, entry.domain),
        light=LightTracker(hass, entry),
        entity_names=await async_get_translations(
            hass, hass.config.language, "entity", {DOMAIN}
        ),
    )
    await coordinator.async_config_entry_first_refresh()

    @callback
    def _on_update() -> None:
        async_sync_registry(hass, entry)

    entry.async_on_unload(coordinator.async_add_listener(_on_update))
    entry.async_on_unload(
        hass.bus.async_listen(
            er.EVENT_ENTITY_REGISTRY_UPDATED, _registry_listener(hass, entry)
        )
    )
    await entry.runtime_data.light.async_start()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    async_sync_registry(hass, entry)
    options = entry.options
    async_start_autolog(
        hass,
        entry,
        irrigation=options.get(CONF_IRRIGATION_LOGGING, DEFAULT_IRRIGATION_LOGGING),
        moisture_rise=options.get(CONF_MOISTURE_RISE, DEFAULT_MOISTURE_RISE)
        if options.get(CONF_MOISTURE_LOGGING, DEFAULT_MOISTURE_LOGGING)
        else None,
    )
    return True


def _registry_listener(
    hass: HomeAssistant, entry: PlantasaurusConfigEntry
) -> Callable[[Event[er.EventEntityRegistryUpdatedData]], None]:
    """
    Re-write our entities when an entity they point at is created or renamed.

    Attributes link entities together (a spot's occupants to plant sensors, plants to
    spots, statuses to monitor sensors). Those links are looked up in the entity
    registry, so they need refreshing when one of our entities is registered (at setup,
    the other side of a link may not exist yet) or renamed, and when a sensor appears
    on a linked monitor device.
    """
    pending = False

    @callback
    def _flush() -> None:
        nonlocal pending
        pending = False
        if entry.runtime_data.coordinator.data is not None:
            entry.runtime_data.coordinator.async_update_listeners()

    @callback
    def _changed(event: Event[er.EventEntityRegistryUpdatedData]) -> None:
        nonlocal pending
        data = event.data
        if data["action"] == "remove" or pending:
            return
        if data["action"] == "update" and "entity_id" not in data["changes"]:
            return
        registry_entry = er.async_get(hass).async_get(data["entity_id"])
        if registry_entry is None:
            return
        snapshot = entry.runtime_data.coordinator.data
        linked = _linked_device_ids(snapshot) if snapshot else set()
        if (
            registry_entry.config_entry_id == entry.entry_id
            or registry_entry.device_id in linked
        ):
            pending = True
            hass.loop.call_soon(_flush)

    return _changed


def _linked_device_ids(snapshot: Snapshot) -> set[str]:
    """HA device ids the server has linked to any spot."""
    return {
        ref.device_id
        for spot in snapshot.spots.values()
        for ref in (spot.plant_monitor, spot.humidity_monitor, spot.irrigation_zone)
        if ref is not None
    }


async def async_unload_entry(
    hass: HomeAssistant, entry: PlantasaurusConfigEntry
) -> bool:
    """Unload a server."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


@callback
def async_sync_registry(hass: HomeAssistant, entry: PlantasaurusConfigEntry) -> None:
    """
    Keep the registries in step with the server after each poll.

    - Spot devices whose spot is gone (deleted, or archived and hidden) are removed.
    - Plant sensors whose plant is gone are removed.
    - Spot devices follow spot and area renames. A name the user gave the device in
      HA is kept separately (name_by_user) and still wins.
    """
    server_id = entry.unique_id
    data = entry.runtime_data.coordinator.data
    if not server_id or data is None:
        return
    dev_reg = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(dev_reg, entry.entry_id):
        spot_id = _spot_id_of(server_id, device)
        if spot_id is None:
            continue
        spot = data.spots.get(spot_id)
        if spot is None:
            dev_reg.async_update_device(
                device.id, remove_config_entry_id=entry.entry_id
            )
            continue
        name = spot_device_name(entry, spot, data.areas.get(spot.area_id))
        if device.name != name:
            dev_reg.async_update_device(device.id, name=name)

    ent_reg = er.async_get(hass)
    current = {plant_unique_id(server_id, plant_id) for plant_id in data.plants}
    prefix = plant_unique_id(server_id, 0).removesuffix("0")
    for entity in er.async_entries_for_config_entry(ent_reg, entry.entry_id):
        if entity.unique_id.startswith(prefix) and entity.unique_id not in current:
            ent_reg.async_remove(entity.entity_id)


def _spot_id_of(server_id: str, device: dr.DeviceEntry) -> int | None:
    for domain, key in device.identifiers:
        if (
            domain == DOMAIN
            and (spot_id := parse_spot_device_key(server_id, key)) is not None
        ):
            return spot_id
    return None


async def async_remove_config_entry_device(
    hass: HomeAssistant,  # noqa: ARG001
    entry: PlantasaurusConfigEntry,
    device: dr.DeviceEntry,
) -> bool:
    """Let users delete a spot device only once the spot has gone from the server."""
    server_id = entry.unique_id or ""
    keys = {key for domain, key in device.identifiers if domain == DOMAIN}
    if server_id in keys or plants_device_key(server_id) in keys:
        return False
    spot_id = _spot_id_of(server_id, device)
    return spot_id is None or spot_id not in entry.runtime_data.coordinator.data.spots
