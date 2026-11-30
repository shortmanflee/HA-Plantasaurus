"""
When each spot was last watered and fed, and logging care events.

The server reports the latest event of each type per spot in the snapshot (0.3.0+).
Events logged from Home Assistant are also remembered here, so "Last watered" and
"Needs watering" change as soon as the event is logged instead of at the next poll,
and still work with a server that doesn't report last events yet.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from .api import PlantasaurusApiClientError
from .const import (
    CONF_SETTLE_HOURS,
    DEFAULT_SETTLE_HOURS,
    DEFAULT_WATERING_INTERVAL,
    DEFAULT_WATERING_INTERVAL_OUTDOOR,
    DOMAIN,
)

if TYPE_CHECKING:
    from .data import PlantasaurusConfigEntry
    from .models import Snapshot, Spot

WATERED = "watered"
FED = "fed"


class CareLog:
    """Latest care events per spot, from the server and from what HA logged."""

    def __init__(self) -> None:
        """Start empty."""
        self._local: dict[tuple[int, str], datetime] = {}
        self._intervals: dict[int, float] = {}

    def last(self, spot: Spot, event_type: str) -> datetime | None:
        """When the spot last had this event, or None if never (or not known)."""
        times = [
            when
            for when in (
                spot.last_events.get(event_type),
                self._local.get((spot.id, event_type)),
            )
            if when is not None
        ]
        return max(times) if times else None

    def record(self, spot_id: int, event_type: str, when: datetime) -> None:
        """Remember an event HA just logged."""
        key = (spot_id, event_type)
        current = self._local.get(key)
        if current is None or when > current:
            self._local[key] = when

    def prune(self, snapshot: Snapshot) -> None:
        """
        Forget local events the server now accounts for.

        Once a snapshot generated after the event says what the latest event is, the
        server is right (the event may have been deleted there since).
        """
        if snapshot.generated_at is None:
            return
        for spot_id, event_type in list(self._local):
            spot = snapshot.spots.get(spot_id)
            if spot is None or (
                spot.last_events_known
                and self._local[(spot_id, event_type)] <= snapshot.generated_at
            ):
                del self._local[(spot_id, event_type)]

    def watering_interval(self, spot: Spot, environment: str | None) -> float:
        """Days between waterings when moisture can't be read; 0 turns it off."""
        if spot.id in self._intervals:
            return self._intervals[spot.id]
        return default_watering_interval(environment)

    def set_watering_interval(self, spot_id: int, days: float) -> None:
        """Store the interval chosen on the spot's Watering interval entity."""
        self._intervals[spot_id] = days


def default_watering_interval(environment: str | None) -> float:
    """Outdoor spots get rain, so their schedule is off unless the user sets one."""
    if environment == "outdoor":
        return DEFAULT_WATERING_INTERVAL_OUTDOOR
    return DEFAULT_WATERING_INTERVAL


def settle_period(entry: PlantasaurusConfigEntry) -> timedelta:
    """How long after watering high soil moisture is expected."""
    return timedelta(hours=entry.options.get(CONF_SETTLE_HOURS, DEFAULT_SETTLE_HOURS))


async def async_log_care(  # noqa: PLR0913
    entry: PlantasaurusConfigEntry,
    spot_id: int,
    event_type: str,
    *,
    occurred_at: datetime | None = None,
    notes: str | None = None,
    data: dict[str, Any] | None = None,
    instance_ids: list[int] | None = None,
) -> list[dict[str, Any]]:
    """
    Log an event for a spot's plants on the server, and remember it.

    Raises HomeAssistantError if the server refuses or can't be reached.
    """
    coordinator = entry.runtime_data.coordinator
    try:
        events = await entry.runtime_data.client.async_log_spot_event(
            spot_id,
            event_type,
            occurred_at=occurred_at,
            notes=notes,
            data=data,
            instance_ids=instance_ids,
        )
    except PlantasaurusApiClientError as exception:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="log_event_failed",
            translation_placeholders={"error": str(exception)},
        ) from exception
    if events:  # an empty spot logs nothing
        coordinator.care.record(
            spot_id, event_type, _event_time(events, occurred_at or dt_util.utcnow())
        )
        coordinator.async_update_listeners()
    return events


def _event_time(events: list[dict[str, Any]], fallback: datetime) -> datetime:
    """When the server says the events happened (they share one time)."""
    for event in events:
        value = event.get("occurred_at") if isinstance(event, dict) else None
        when = dt_util.parse_datetime(value) if isinstance(value, str) else None
        if when is not None:
            return dt_util.as_utc(when)
    return dt_util.as_utc(fallback)
