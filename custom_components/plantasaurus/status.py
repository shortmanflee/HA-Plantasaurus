"""
Compare a spot's live sensor readings with its tolerable ranges.

The server links each spot to HA *devices* (a plant monitor, and the area's
humidity monitor). Here we turn a device into the sensor entity that measures a
metric, read its state, and classify it against the spot's range.

Light is different: a lux reading means nothing at night, so it is judged by the daily
light integral (see light.py) against a range built here from the plants' light ranges.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfTemperature,
)
from homeassistant.helpers import entity_registry as er
from homeassistant.util.unit_conversion import TemperatureConverter

from .models import MetricBounds

if TYPE_CHECKING:
    from datetime import datetime, timedelta

    from homeassistant.core import HomeAssistant, State

    from .models import Plant, Spot

# Which sensor device class measures each metric.
METRIC_DEVICE_CLASS = {
    "temperature": "temperature",
    "soil_moisture": "moisture",
    "soil_ec": "conductivity",
    "air_humidity": "humidity",
    "illuminance": "illuminance",
}

STATUS_OK = "ok"
STATUS_LOW = "low"
STATUS_HIGH = "high"
STATUS_NO_SENSOR = "no_sensor"
STATUS_NO_RANGE = "no_range"
STATUS_CONFLICT = "conflict"
# Soil moisture above the range soon after watering: expected, not a problem.
STATUS_SETTLING = "settling"
STATUS_OPTIONS = [
    STATUS_OK,
    STATUS_LOW,
    STATUS_HIGH,
    STATUS_NO_SENSOR,
    STATUS_NO_RANGE,
    STATUS_CONFLICT,
]
PROBLEM_STATUSES = frozenset({STATUS_LOW, STATUS_HIGH, STATUS_CONFLICT})

LIGHT = "light"
DLI_UNIT = "mol/(m²·d)"
# OpenPlantbook's light_mmol limits, turned into a daily light integral in mol/(m²·d)
# the way the community plant integration does (Olen/homeassistant-plant). The unit
# of light_mmol is not documented clearly; change this one factor if that changes.
MMOL_TO_DLI = 0.0036


def status_options(metric: str) -> list[str]:
    """Return the states a metric's status sensor can take."""
    if metric == "soil_moisture":
        return [*STATUS_OPTIONS, STATUS_SETTLING]
    return list(STATUS_OPTIONS)


@dataclass(frozen=True, slots=True)
class MetricReading:
    """One metric in one spot. `status` is None while the sensor has no reading."""

    metric: str
    status: str | None
    value: float | None
    source_entity_id: str | None


def find_source_entity(
    hass: HomeAssistant, device_id: str | None, metric: str
) -> str | None:
    """Find the enabled sensor entity on `device_id` that measures `metric`."""
    if not device_id:
        return None
    device_class = METRIC_DEVICE_CLASS[metric]
    registry = er.async_get(hass)
    matches = sorted(
        entry.entity_id
        for entry in er.async_entries_for_device(registry, device_id)
        if entry.domain == "sensor"
        and (entry.device_class or entry.original_device_class) == device_class
    )
    return matches[0] if matches else None


def read_value(state: State | None, metric: str) -> float | None:
    """Read a number from a state, converting temperatures to °C (the ranges' unit)."""
    if state is None or state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE, ""):
        return None
    try:
        value = float(state.state)
    except ValueError:
        return None
    if metric == "temperature":
        unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
        if unit in (UnitOfTemperature.FAHRENHEIT, UnitOfTemperature.KELVIN):
            value = TemperatureConverter.convert(value, unit, UnitOfTemperature.CELSIUS)
    return value


def classify(  # noqa: PLR0911 - one return per status reads best
    bounds: MetricBounds | None, *, has_source: bool, value: float | None
) -> str | None:
    """Classify a reading; None means the sensor exists but has no usable reading."""
    if bounds is None or (bounds.min is None and bounds.max is None):
        return STATUS_NO_RANGE
    if bounds.conflict:
        return STATUS_CONFLICT
    if not has_source:
        return STATUS_NO_SENSOR
    if value is None:
        return None
    if bounds.min is not None and value < bounds.min:
        return STATUS_LOW
    if bounds.max is not None and value > bounds.max:
        return STATUS_HIGH
    return STATUS_OK


def source_entities(hass: HomeAssistant, spot: Spot) -> dict[str, str | None]:
    """Metric -> the sensor entity measuring it for this spot."""
    out: dict[str, str | None] = {}
    for metric in METRIC_DEVICE_CLASS:
        bounds = spot.metrics.get(metric)
        device = spot.device_for(bounds.source if bounds else _default_source(metric))
        out[metric] = find_source_entity(
            hass, device.device_id if device else None, metric
        )
    return out


def read_metric(
    hass: HomeAssistant, spot: Spot, metric: str, source_entity_id: str | None
) -> MetricReading:
    """Read and classify one metric for a spot."""
    value = (
        read_value(hass.states.get(source_entity_id), metric)
        if source_entity_id
        else None
    )
    status = classify(
        spot.metrics.get(metric), has_source=source_entity_id is not None, value=value
    )
    return MetricReading(
        metric=metric, status=status, value=value, source_entity_id=source_entity_id
    )


def settle(
    status: str | None,
    metric: str,
    *,
    last_watered: datetime | None,
    period: timedelta,
    now: datetime,
) -> str | None:
    """Report high soil moisture within `period` of watering as settling."""
    if (
        metric == "soil_moisture"
        and status == STATUS_HIGH
        and last_watered is not None
        and now - last_watered < period
    ):
        return STATUS_SETTLING
    return status


def dli_bounds(spot: Spot, plants: dict[int, Plant]) -> MetricBounds:
    """
    Return the daily light integral range that suits every plant in the spot.

    Built like the server builds the other ranges: the highest minimum and the lowest
    maximum across the spot's plants, in conflict when they cross.
    """
    lows: dict[int, float] = {}
    highs: dict[int, float] = {}
    for plant_id in {o.plant_id for o in spot.occupants}:
        plant = plants.get(plant_id)
        light = plant.ranges.get("light_mmol", {}) if plant else {}
        if light.get("min") is not None:
            lows[plant_id] = round(light["min"] * MMOL_TO_DLI, 1)
        if light.get("max") is not None:
            highs[plant_id] = round(light["max"] * MMOL_TO_DLI, 1)
    low = max(lows.values()) if lows else None
    high = min(highs.values()) if highs else None
    return MetricBounds(
        metric=LIGHT,
        label="Daily light integral",
        unit=DLI_UNIT,
        min=low,
        max=high,
        conflict=low is not None and high is not None and low > high,
        min_limited_by=tuple(sorted(pid for pid, v in lows.items() if v == low)),
        max_limited_by=tuple(sorted(pid for pid, v in highs.items() if v == high)),
        source="plant_monitor",
    )


def _default_source(metric: str) -> str:
    return "humidity_monitor" if metric == "air_humidity" else "plant_monitor"
