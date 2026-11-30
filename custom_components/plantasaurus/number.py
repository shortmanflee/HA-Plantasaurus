"""Numbers: each spot's watering interval, used when moisture can't be read."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.number import NumberMode, RestoreNumber
from homeassistant.const import EntityCategory, UnitOfTime

from .care import default_watering_interval
from .entity import PlantasaurusSpotEntity, async_setup_dynamic_entities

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
    """Set up numbers, adding more as spots appear."""
    coordinator = entry.runtime_data.coordinator
    async_setup_dynamic_entities(
        entry,
        async_add_entities,
        per_spot=lambda spot_id: [WateringIntervalNumber(coordinator, spot_id)],
    )


class WateringIntervalNumber(PlantasaurusSpotEntity, RestoreNumber):
    """
    Days between waterings, used by Needs watering when moisture can't be read.

    Kept in Home Assistant (restored after restarts), not on the server. 0 turns the
    schedule off. New spots start at 7 days, or off for outdoor spots.
    """

    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 0
    _attr_native_max_value = 90
    _attr_native_step = 0.5
    _attr_native_unit_of_measurement = UnitOfTime.DAYS

    def __init__(
        self, coordinator: PlantasaurusDataUpdateCoordinator, spot_id: int
    ) -> None:
        """Attach to the spot, starting at the default for its environment."""
        super().__init__(coordinator, spot_id, "watering_interval")
        area = self.area
        self._attr_native_value = default_watering_interval(
            area.environment if area else None
        )

    async def async_added_to_hass(self) -> None:
        """Restore the user's choice."""
        await super().async_added_to_hass()
        if (last := await self.async_get_last_number_data()) is not None and (
            last.native_value is not None
        ):
            self._attr_native_value = last.native_value
        self._apply()

    async def async_set_native_value(self, value: float) -> None:
        """Store the new interval and re-evaluate Needs watering."""
        self._attr_native_value = value
        self._apply()
        self.async_write_ha_state()

    def _apply(self) -> None:
        if self._attr_native_value is None:
            return
        self.coordinator.care.set_watering_interval(
            self.spot_id, self._attr_native_value
        )
        self.coordinator.async_update_listeners()
