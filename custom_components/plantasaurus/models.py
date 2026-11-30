"""
Typed view of the server's `GET /homeassistant/snapshot` payload.

Parsing is lenient: unknown fields are ignored, so a newer server that adds fields
still works. A breaking change shows up as a different `api_version`, which the
coordinator refuses.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from homeassistant.util import dt as dt_util

if TYPE_CHECKING:
    from datetime import datetime

# Metric keys shared by spot ranges and plant ranges.
METRICS = ("temperature", "soil_moisture", "soil_ec", "air_humidity")


@dataclass(frozen=True, slots=True)
class DeviceRef:
    """An HA device the server has linked to a spot or area."""

    device_id: str
    name: str | None
    problem: str | None  # "deleted" | "label_removed" | None

    @classmethod
    def parse(cls, data: dict[str, Any] | None) -> DeviceRef | None:
        """Build from the server's HADeviceRef (or None)."""
        if not data or not data.get("device_id"):
            return None
        return cls(
            device_id=data["device_id"],
            name=data.get("name"),
            problem=data.get("problem"),
        )


@dataclass(frozen=True, slots=True)
class Area:
    """Top of the location hierarchy, e.g. Back Garden."""

    id: int
    name: str
    environment: str | None
    sort_order: int
    humidity_monitor: DeviceRef | None

    @classmethod
    def parse(cls, data: dict[str, Any]) -> Area:
        """Build from the server's AreaRead."""
        return cls(
            id=data["id"],
            name=data["name"],
            environment=data.get("environment"),
            sort_order=data.get("sort_order") or 0,
            humidity_monitor=DeviceRef.parse(data.get("humidity_monitor")),
        )


@dataclass(frozen=True, slots=True)
class Occupant:
    """An active plant instance in a spot."""

    instance_id: int
    plant_id: int
    plant_name: str
    nickname: str | None
    quantity: int
    position_label: str | None

    @classmethod
    def parse(cls, data: dict[str, Any]) -> Occupant:
        """Build from the server's OccupantSummary."""
        return cls(
            instance_id=data["instance_id"],
            plant_id=data["plant_id"],
            plant_name=data["plant_name"],
            nickname=data.get("nickname"),
            quantity=data.get("quantity") or 1,
            position_label=data.get("position_label"),
        )


@dataclass(frozen=True, slots=True)
class MetricBounds:
    """The tolerable range for one metric in a spot: its plants' overlap."""

    metric: str
    label: str
    unit: str
    min: float | None
    max: float | None
    conflict: bool
    min_limited_by: tuple[int, ...]
    max_limited_by: tuple[int, ...]
    source: str  # "plant_monitor" | "humidity_monitor"

    @classmethod
    def parse(cls, data: dict[str, Any]) -> MetricBounds:
        """Build from the server's MetricBounds."""
        return cls(
            metric=data["metric"],
            label=data.get("label") or data["metric"],
            unit=data.get("unit") or "",
            min=data.get("min"),
            max=data.get("max"),
            conflict=bool(data.get("conflict")),
            min_limited_by=tuple(data.get("min_limited_by") or ()),
            max_limited_by=tuple(data.get("max_limited_by") or ()),
            source=data.get("source") or "plant_monitor",
        )


@dataclass(frozen=True, slots=True)
class Spot:
    """A place within an area, e.g. Windowsill."""

    id: int
    area_id: int
    name: str
    archived: bool
    sort_order: int
    traits: dict[str, Any]
    plant_monitor: DeviceRef | None
    irrigation_zone: DeviceRef | None
    humidity_monitor: DeviceRef | None
    occupants: tuple[Occupant, ...]
    plant_count: int
    metrics: dict[str, MetricBounds]
    image_media_id: int | None = None
    # Latest event of each type among the spot's current plants (server 0.3.0+).
    last_events: dict[str, datetime] = field(default_factory=dict)
    # False when the server doesn't send last_events at all (older than 0.3.0).
    last_events_known: bool = False

    @property
    def quantity(self) -> int:
        """How many plants live here, counting groups by their quantity."""
        return sum(o.quantity for o in self.occupants)

    def device_for(self, source: str) -> DeviceRef | None:
        """Return the linked HA device that measures metrics of this source."""
        return (
            self.plant_monitor if source == "plant_monitor" else self.humidity_monitor
        )

    @classmethod
    def parse(cls, data: dict[str, Any]) -> Spot:
        """Build from the server's SnapshotSpot."""
        ranges = data.get("ranges") or {}
        metrics = {
            m["metric"]: MetricBounds.parse(m) for m in ranges.get("metrics") or []
        }
        return cls(
            id=data["id"],
            area_id=data["area_id"],
            name=data["name"],
            archived=bool(data.get("archived")),
            sort_order=data.get("sort_order") or 0,
            traits={
                key: data.get(key)
                for key in (
                    "spot_type",
                    "aspect",
                    "sun_exposure",
                    "is_container",
                    "soil_type",
                )
                if data.get(key) is not None
            },
            plant_monitor=DeviceRef.parse(data.get("plant_monitor")),
            irrigation_zone=DeviceRef.parse(data.get("irrigation_zone")),
            humidity_monitor=DeviceRef.parse(data.get("humidity_monitor")),
            occupants=tuple(Occupant.parse(o) for o in data.get("occupants") or []),
            plant_count=ranges.get("plant_count") or 0,
            metrics=metrics,
            image_media_id=data.get("image_media_id"),
            last_events=_parse_last_events(data.get("last_events")),
            last_events_known=isinstance(data.get("last_events"), dict),
        )


def _parse_last_events(data: Any) -> dict[str, datetime]:
    """Turn {"watered": "2026-11-28T08:00:00Z", "fed": null} into datetimes."""
    if not isinstance(data, dict):
        return {}
    times = {event_type: _parse_time(value) for event_type, value in data.items()}
    return {event_type: when for event_type, when in times.items() if when}


@dataclass(frozen=True, slots=True)
class Plant:
    """A master plant record (species or cultivar)."""

    id: int
    common_name: str
    scientific_name: str | None
    cultivar: str | None
    category: str | None
    openplantbook_pid: str | None
    image_media_id: int | None
    ranges: dict[str, dict[str, float | None]]
    active_instance_count: int
    active_instance_rows: int
    spot_ids: tuple[int, ...]

    @classmethod
    def parse(cls, data: dict[str, Any]) -> Plant:
        """Build from the server's SnapshotPlant."""
        return cls(
            id=data["id"],
            common_name=data["common_name"],
            scientific_name=data.get("scientific_name"),
            cultivar=data.get("cultivar"),
            category=data.get("category"),
            openplantbook_pid=data.get("openplantbook_pid"),
            image_media_id=data.get("image_media_id"),
            ranges={
                key: {"min": value.get("min"), "max": value.get("max")}
                for key, value in (data.get("ranges") or {}).items()
                if isinstance(value, dict)
            },
            active_instance_count=data.get("active_instance_count") or 0,
            active_instance_rows=data.get("active_instance_rows") or 0,
            spot_ids=tuple(data.get("spot_ids") or ()),
        )


@dataclass(slots=True)
class Snapshot:
    """One poll's worth of server state, indexed for entities."""

    api_version: int
    server_id: str
    server_version: str
    generated_at: datetime | None
    areas: dict[int, Area]
    spots: dict[int, Spot]
    plants: dict[int, Plant]
    issues: list[dict[str, Any]]
    raw: dict[str, Any] = field(repr=False)

    @classmethod
    def parse(cls, data: dict[str, Any]) -> Snapshot:
        """Build from the snapshot JSON."""
        server = data.get("server") or {}
        return cls(
            api_version=data.get("api_version", 0),
            server_id=str(server.get("id") or ""),
            server_version=str(server.get("version") or ""),
            generated_at=_parse_time(data.get("generated_at")),
            areas={a["id"]: Area.parse(a) for a in data.get("areas") or []},
            spots={s["id"]: Spot.parse(s) for s in data.get("spots") or []},
            plants={p["id"]: Plant.parse(p) for p in data.get("plants") or []},
            issues=list(data.get("issues") or []),
            raw=data,
        )


def _parse_time(value: Any) -> datetime | None:
    when = dt_util.parse_datetime(value) if isinstance(value, str) else None
    return dt_util.as_utc(when) if when else None


def version_tuple(version: str) -> tuple[int, ...]:
    """Turn '0.2.0' into (0, 2, 0); '0.3.0rc1' keeps leading digits only."""
    parts = []
    for piece in version.split("."):
        digits = ""
        for char in piece:
            if not char.isdigit():
                break
            digits += char
        parts.append(int(digits) if digits else 0)
    return tuple(parts)
