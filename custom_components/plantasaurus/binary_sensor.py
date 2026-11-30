"""Binary sensors: server connectivity, and per-spot problem and watering flags."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.util import dt as dt_util

from .care import WATERED
from .entity import (
    PlantasaurusHubEntity,
    PlantasaurusSpotEntity,
    PlantasaurusSpotLiveEntity,
    async_setup_dynamic_entities,
)
from .models import METRICS
from .status import LIGHT, PROBLEM_STATUSES, STATUS_SETTLING

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import datetime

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
            SpotNeedsWateringBinarySensor(coordinator, spot_id),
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
    """
    On when a condition is too low or high, or no range suits every plant.

    Light counts by yesterday's daily light integral, and soil moisture that is high
    soon after watering (settling) doesn't count.
    """

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _follows_light = True

    def __init__(
        self, coordinator: PlantasaurusDataUpdateCoordinator, spot_id: int
    ) -> None:
        """Attach to the spot."""
        super().__init__(coordinator, spot_id, "problem")

    def _metrics(self) -> Iterable[str]:
        return METRICS

    def _next_change(self) -> datetime | None:
        if self._statuses().get("soil_moisture") == STATUS_SETTLING:
            return self.settling_ends()
        return None

    def _statuses(self) -> dict[str, str | None]:
        if self.spot is None:
            return {}
        readings = {metric: self.reading(metric) for metric in (*METRICS, LIGHT)}
        return {
            metric: reading.status if reading else None
            for metric, reading in readings.items()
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


class SpotNeedsWateringBinarySensor(PlantasaurusSpotLiveEntity, BinarySensorEntity):
    """
    On when the spot needs water.

    With a soil moisture sensor and a range: when moisture is below the range.
    Otherwise: when the spot's watering interval has passed since it was last watered.
    Unknown when neither can be judged (no reading, no interval, or no watering logged).
    """

    def __init__(
        self, coordinator: PlantasaurusDataUpdateCoordinator, spot_id: int
    ) -> None:
        """Attach to the spot."""
        super().__init__(coordinator, spot_id, "needs_watering")

    def _metrics(self) -> Iterable[str]:
        return ("soil_moisture",)

    def _interval(self) -> float:
        spot, area = self.spot, self.area
        if spot is None:
            return 0
        return self.coordinator.care.watering_interval(
            spot, area.environment if area else None
        )

    def _due(self) -> datetime | None:
        """When the schedule says water is due, if a schedule applies."""
        last, interval = self.last_event(WATERED), self._interval()
        if last is None or interval <= 0:
            return None
        return last + timedelta(days=interval)

    def _judge(self) -> tuple[bool | None, str | None]:
        """(needs water, by "soil_moisture" or "schedule")."""
        spot = self.spot
        if spot is None:
            return None, None
        reading = self.reading("soil_moisture")
        bounds = spot.metrics.get("soil_moisture")
        if (
            reading is not None
            and reading.value is not None
            and bounds is not None
            and bounds.min is not None
        ):
            return reading.value < bounds.min, "soil_moisture"
        due = self._due()
        if due is None:
            return None, None
        return dt_util.utcnow() >= due, "schedule"

    def _next_change(self) -> datetime | None:
        _, method = self._judge()
        return self._due() if method == "schedule" else None

    @property
    def is_on(self) -> bool | None:
        """Whether to water now."""
        return self._judge()[0]

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """How it was decided, and the numbers behind it."""
        spot = self.spot
        if spot is None:
            return None
        _, method = self._judge()
        reading = self.reading("soil_moisture")
        bounds = spot.metrics.get("soil_moisture")
        due = self._due()
        return {
            "method": method,
            "soil_moisture": reading.value if reading else None,
            "soil_moisture_min": bounds.min if bounds else None,
            "last_watered": self.last_event(WATERED),
            "watering_interval_days": self._interval(),
            "next_watering": due if method == "schedule" else None,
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
