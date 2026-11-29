"""Binary sensors: server connectivity, and per-spot problem and device-issue flags."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory

from .entity import (
    PlantasaurusHubEntity,
    PlantasaurusSpotEntity,
    PlantasaurusSpotLiveEntity,
    async_setup_dynamic_entities,
)
from .models import METRICS
from .status import PROBLEM_STATUSES, read_metric

if TYPE_CHECKING:
    from collections.abc import Iterable

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from .coordinator import PlantasaurusDataUpdateCoordinator
    from .data import PlantasaurusConfigEntry


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001
    entry: PlantasaurusConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up binary sensors, adding more as spots appear."""
    coordinator = entry.runtime_data.coordinator
    async_setup_dynamic_entities(
        entry,
        async_add_entities,
        hub=lambda: [ConnectedBinarySensor(coordinator)],
        per_spot=lambda spot_id: [
            SpotProblemBinarySensor(coordinator, spot_id),
            SpotDeviceIssueBinarySensor(coordinator, spot_id),
        ],
    )


class ConnectedBinarySensor(PlantasaurusHubEntity, BinarySensorEntity):
    """Whether the last poll of the server worked."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: PlantasaurusDataUpdateCoordinator) -> None:
        """Attach to the hub."""
        super().__init__(coordinator, "connected")

    @property
    def available(self) -> bool:
        """Always available: being disconnected is what it reports."""
        return True

    @property
    def is_on(self) -> bool:
        """On while polling succeeds."""
        return self.coordinator.last_update_success


class SpotProblemBinarySensor(PlantasaurusSpotLiveEntity, BinarySensorEntity):
    """On when a condition is too low or high, or no range suits every plant."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(
        self, coordinator: PlantasaurusDataUpdateCoordinator, spot_id: int
    ) -> None:
        """Attach to the spot."""
        super().__init__(coordinator, spot_id, "problem")

    def _metrics(self) -> Iterable[str]:
        return METRICS

    def _statuses(self) -> dict[str, str | None]:
        spot = self.spot
        if spot is None:
            return {}
        return {
            metric: read_metric(
                self.hass, spot, metric, self._sources.get(metric)
            ).status
            for metric in METRICS
        }

    @property
    def is_on(self) -> bool | None:
        """Any metric low, high or in conflict."""
        if self.spot is None:
            return None
        return any(status in PROBLEM_STATUSES for status in self._statuses().values())

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Which metrics are a problem, and every metric's status."""
        statuses = self._statuses()
        if not statuses:
            return None
        return {
            "problems": [
                metric
                for metric, status in statuses.items()
                if status in PROBLEM_STATUSES
            ],
            **{f"{metric}_status": status for metric, status in statuses.items()},
        }


class SpotDeviceIssueBinarySensor(PlantasaurusSpotEntity, BinarySensorEntity):
    """On when a device linked to the spot was deleted from HA or lost its label."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self, coordinator: PlantasaurusDataUpdateCoordinator, spot_id: int
    ) -> None:
        """Attach to the spot."""
        super().__init__(coordinator, spot_id, "device_issue")

    def _devices(self) -> dict[str, Any]:
        spot = self.spot
        if spot is None:
            return {}
        return {
            "plant_monitor": spot.plant_monitor,
            "irrigation_zone": spot.irrigation_zone,
            "humidity_monitor": spot.humidity_monitor,
        }

    @property
    def is_on(self) -> bool | None:
        """Any linked device with a problem."""
        if self.spot is None:
            return None
        return any(ref is not None and ref.problem for ref in self._devices().values())

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Each linked device and its problem, if any."""
        devices = self._devices()
        if not devices:
            return None
        return {
            role: {"device_id": ref.device_id, "name": ref.name, "problem": ref.problem}
            if ref
            else None
            for role, ref in devices.items()
        }
