"""Buttons: re-check linked HA devices, and log watering for a spot."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError

from .api import PlantasaurusApiClientError
from .const import DOMAIN
from .entity import (
    PlantasaurusHubEntity,
    PlantasaurusSpotEntity,
    async_setup_dynamic_entities,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from .coordinator import PlantasaurusDataUpdateCoordinator
    from .data import PlantasaurusConfigEntry


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001
    entry: PlantasaurusConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up buttons, adding more as spots appear."""
    coordinator = entry.runtime_data.coordinator
    async_setup_dynamic_entities(
        entry,
        async_add_entities,
        hub=lambda: [RecheckDevicesButton(coordinator)],
        per_spot=lambda spot_id: [LogWateredButton(coordinator, spot_id)],
    )


class RecheckDevicesButton(PlantasaurusHubEntity, ButtonEntity):
    """Ask Plantasaurus to re-read its linked devices from Home Assistant now."""

    _attr_icon = "mdi:refresh"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: PlantasaurusDataUpdateCoordinator) -> None:
        """Attach to the hub."""
        super().__init__(coordinator, "recheck_devices")

    async def async_press(self) -> None:
        """Run the server's HA sync, then refresh so issues update."""
        try:
            await self.coordinator.client.async_sync_ha_devices()
        except PlantasaurusApiClientError as exception:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="sync_failed",
                translation_placeholders={"error": str(exception)},
            ) from exception
        await self.coordinator.async_request_refresh()


class LogWateredButton(PlantasaurusSpotEntity, ButtonEntity):
    """Log a 'watered' event for every plant in the spot."""

    _attr_icon = "mdi:watering-can"

    def __init__(
        self, coordinator: PlantasaurusDataUpdateCoordinator, spot_id: int
    ) -> None:
        """Attach to the spot."""
        super().__init__(coordinator, spot_id, "log_watered")

    async def async_press(self) -> None:
        """Log the event on the server."""
        try:
            await self.coordinator.client.async_log_spot_event(
                self.spot_id, "watered", notes="Logged from Home Assistant"
            )
        except PlantasaurusApiClientError as exception:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="log_event_failed",
                translation_placeholders={"error": str(exception)},
            ) from exception
