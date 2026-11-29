"""Sensors: server totals, one per plant, and spot occupants and status."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory

from .entity import (
    SPOT_PLANTS_KEY,
    PlantasaurusHubEntity,
    PlantasaurusPlantEntity,
    PlantasaurusSpotEntity,
    PlantasaurusSpotLiveEntity,
    async_setup_dynamic_entities,
    plant_entity_id,
    spot_full_name,
    spot_plants_entity_id,
)
from .models import METRICS
from .status import STATUS_OPTIONS, read_metric

if TYPE_CHECKING:
    from collections.abc import Iterable

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from .coordinator import PlantasaurusDataUpdateCoordinator
    from .data import PlantasaurusConfigEntry

UNIT_PLANTS = "plants"


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001
    entry: PlantasaurusConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up sensors, adding more as spots and plants appear."""
    coordinator = entry.runtime_data.coordinator
    async_setup_dynamic_entities(
        entry,
        async_add_entities,
        hub=lambda: [ActivePlantsSensor(coordinator), DeviceIssuesSensor(coordinator)],
        per_plant=lambda plant_id: [PlantSensor(coordinator, plant_id)],
        per_spot=lambda spot_id: [
            SpotPlantsSensor(coordinator, spot_id),
            *(
                SpotMetricStatusSensor(coordinator, spot_id, metric)
                for metric in METRICS
            ),
        ],
    )


# ---- hub ---------------------------------------------------------------------


class ActivePlantsSensor(PlantasaurusHubEntity, SensorEntity):
    """How many plants you have, counting groups by quantity."""

    _attr_icon = "mdi:sprout"
    _attr_native_unit_of_measurement = UNIT_PLANTS
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: PlantasaurusDataUpdateCoordinator) -> None:
        """Attach to the hub."""
        super().__init__(coordinator, "active_plants")

    @property
    def native_value(self) -> int:
        """Sum of every plant's active instances."""
        return sum(
            p.active_instance_count for p in self.coordinator.data.plants.values()
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Totals for dashboards."""
        data = self.coordinator.data
        return {
            "instances": sum(p.active_instance_rows for p in data.plants.values()),
            "plant_types": sum(
                1 for p in data.plants.values() if p.active_instance_count
            ),
            "spots": len(data.spots),
            "areas": len(data.areas),
        }


class DeviceIssuesSensor(PlantasaurusHubEntity, SensorEntity):
    """Linked HA devices Plantasaurus can no longer find, or that lost a label."""

    _attr_icon = "mdi:link-variant-off"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: PlantasaurusDataUpdateCoordinator) -> None:
        """Attach to the hub."""
        super().__init__(coordinator, "device_issues")

    @property
    def native_value(self) -> int:
        """Number of issues."""
        return len(self.coordinator.data.issues)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The issues, as the server reports them."""
        return {
            "issues": [
                {
                    "area": issue.get("area_name"),
                    "spot": issue.get("spot_name"),
                    "role": issue.get("role"),
                    "device_id": issue.get("device_id"),
                    "device_name": issue.get("device_name"),
                    "problem": issue.get("problem"),
                }
                for issue in self.coordinator.data.issues
            ]
        }


# ---- plants --------------------------------------------------------------------


class PlantSensor(PlantasaurusPlantEntity, SensorEntity):
    """A master plant: how many you have, its care ranges and where it lives."""

    _attr_icon = "mdi:flower"
    _attr_native_unit_of_measurement = UNIT_PLANTS
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> int | None:
        """Active instances, counting groups by quantity."""
        plant = self.plant
        return plant.active_instance_count if plant else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Plant details, and links to the spots it lives in."""
        plant = self.plant
        if plant is None:
            return None
        data = self.coordinator.data
        spots = []
        for spot_id in plant.spot_ids:
            spot = data.spots.get(spot_id)
            if spot is None:  # archived spots are left out unless included in options
                continue
            spots.append(
                {
                    "spot_id": spot_id,
                    "name": spot_full_name(spot, data.areas.get(spot.area_id)),
                    "entity_id": spot_plants_entity_id(
                        self.hass, self.server_id, spot_id
                    ),
                }
            )
        return {
            "plant_id": plant.id,
            "common_name": plant.common_name,
            "scientific_name": plant.scientific_name,
            "cultivar": plant.cultivar,
            "category": plant.category,
            "openplantbook_pid": plant.openplantbook_pid,
            "instances": plant.active_instance_rows,
            "spots": spots,
            **{f"{key}_range": bounds for key, bounds in plant.ranges.items()},
        }


# ---- spots ---------------------------------------------------------------------


class SpotPlantsSensor(PlantasaurusSpotEntity, SensorEntity):
    """
    What lives in a spot. The `occupants` attribute is what dashboards list.

    Each occupant links to its master plant's sensor through `plant_entity_id`.
    """

    _attr_icon = "mdi:pot-mix"
    _attr_native_unit_of_measurement = UNIT_PLANTS
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self, coordinator: PlantasaurusDataUpdateCoordinator, spot_id: int
    ) -> None:
        """Attach to the spot."""
        super().__init__(coordinator, spot_id, SPOT_PLANTS_KEY)

    @property
    def native_value(self) -> int | None:
        """Plants in the spot, counting groups by quantity."""
        spot = self.spot
        return spot.quantity if spot else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """The spot's place in the hierarchy, its traits, devices and occupants."""
        spot, area = self.spot, self.area
        if spot is None:
            return None
        return {
            "spot_id": spot.id,
            "spot": spot.name,
            "area_id": spot.area_id,
            "area": area.name if area else None,
            "environment": area.environment if area else None,
            "area_sort_order": area.sort_order if area else 0,
            "sort_order": spot.sort_order,
            "archived": spot.archived,
            **spot.traits,
            "plant_monitor_device_id": spot.plant_monitor.device_id
            if spot.plant_monitor
            else None,
            "irrigation_zone_device_id": spot.irrigation_zone.device_id
            if spot.irrigation_zone
            else None,
            "humidity_monitor_device_id": spot.humidity_monitor.device_id
            if spot.humidity_monitor
            else None,
            "occupants": [
                {
                    "instance_id": o.instance_id,
                    "name": o.nickname or o.plant_name,
                    "plant_name": o.plant_name,
                    "nickname": o.nickname,
                    "quantity": o.quantity,
                    "position": o.position_label,
                    "plant_id": o.plant_id,
                    "plant_entity_id": plant_entity_id(
                        self.hass, self.server_id, o.plant_id
                    ),
                }
                for o in spot.occupants
            ],
        }


class SpotMetricStatusSensor(PlantasaurusSpotLiveEntity, SensorEntity):
    """Whether one condition (e.g. soil moisture) suits every plant in a spot."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = STATUS_OPTIONS

    def __init__(
        self, coordinator: PlantasaurusDataUpdateCoordinator, spot_id: int, metric: str
    ) -> None:
        """Attach to the spot."""
        self.metric = metric
        super().__init__(coordinator, spot_id, f"{metric}_status")

    def _metrics(self) -> Iterable[str]:
        return (self.metric,)

    @property
    def native_value(self) -> str | None:
        """Return ok/low/high/no_sensor/no_range/conflict; None with no reading."""
        spot = self.spot
        if spot is None:
            return None
        return read_metric(
            self.hass, spot, self.metric, self._sources.get(self.metric)
        ).status

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """The reading, the range, and which plants set each limit."""
        spot = self.spot
        if spot is None:
            return None
        reading = read_metric(
            self.hass, spot, self.metric, self._sources.get(self.metric)
        )
        bounds = spot.metrics.get(self.metric)
        return {
            "current": reading.value,
            "min": bounds.min if bounds else None,
            "max": bounds.max if bounds else None,
            "unit": bounds.unit if bounds else None,
            "source_entity_id": reading.source_entity_id,
            "min_limited_by": [
                plant_entity_id(self.hass, self.server_id, pid) or pid
                for pid in (bounds.min_limited_by if bounds else ())
            ],
            "max_limited_by": [
                plant_entity_id(self.hass, self.server_id, pid) or pid
                for pid in (bounds.max_limited_by if bounds else ())
            ],
        }
