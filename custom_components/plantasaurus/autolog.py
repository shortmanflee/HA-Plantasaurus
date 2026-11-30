"""
Log "watered" automatically, from irrigation runs and from soil moisture rises.

Both are options, off by default, because they write to the server.

- Irrigation: when the valve or switch of a spot's irrigation zone device finishes a
  run, log "watered" for every spot on that zone.
- Soil moisture: for indoor and greenhouse spots, a rise of at least N percentage points
  within a few hours means someone watered. Outdoor spots are left out: rain does that.

A spot already logged as watered since the run (or the rise) began is skipped, so a
button press, an irrigation run and a moisture rise for the same watering log it once.
"""

from __future__ import annotations

from collections import deque
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event

from .care import WATERED, async_log_care
from .const import LOGGER
from .status import source_entities

if TYPE_CHECKING:
    from collections.abc import Callable

    from homeassistant.core import Event, EventStateChangedData, HomeAssistant

    from .data import PlantasaurusConfigEntry

RUNNING = frozenset({"on", "open", "opening", "closing"})
STOPPED = frozenset({"off", "closed"})
# Shorter runs are a test click or a glitch, not watering.
MIN_RUN = timedelta(seconds=30)
# A watering shows up as a rise within this window.
RISE_WINDOW = timedelta(hours=6)
INDOOR_ENVIRONMENTS = frozenset({"indoor", "greenhouse"})


class _Follower:
    """Follows a changing set of entities, re-resolved after every poll."""

    def __init__(self, hass: HomeAssistant, entry: PlantasaurusConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self._tracked: list[str] = []
        self._unsub: Callable[[], None] | None = None

    def start(self) -> None:
        coordinator = self.entry.runtime_data.coordinator
        self.entry.async_on_unload(coordinator.async_add_listener(self._resolve))
        self.entry.async_on_unload(self._unfollow)
        self._resolve()

    @callback
    def _resolve(self) -> None:
        raise NotImplementedError

    @callback
    def _on_state(self, event: Event[EventStateChangedData]) -> None:
        raise NotImplementedError

    def _follow(self, entity_ids: list[str]) -> None:
        if entity_ids == self._tracked and (self._unsub or not entity_ids):
            return
        self._unfollow()
        self._tracked = entity_ids
        if entity_ids:
            self._unsub = async_track_state_change_event(
                self.hass, entity_ids, self._on_state
            )

    @callback
    def _unfollow(self) -> None:
        if self._unsub is not None:
            self._unsub()
            self._unsub = None

    def _log_watered(
        self, spot_ids: list[int], since: datetime, notes: str, data: dict
    ) -> None:
        """Log watered for spots not already logged since `since`, in the background."""
        snapshot = self.entry.runtime_data.coordinator.data
        care = self.entry.runtime_data.coordinator.care
        for spot_id in spot_ids:
            spot = snapshot.spots.get(spot_id)
            if spot is None or not spot.occupants:
                continue
            last = care.last(spot, WATERED)
            if last is not None and last >= since:
                continue
            self.entry.async_create_background_task(
                self.hass,
                _async_log(self.entry, spot_id, notes, data),
                f"plantasaurus log watered for spot {spot_id}",
            )


async def _async_log(
    entry: PlantasaurusConfigEntry, spot_id: int, notes: str, data: dict
) -> None:
    try:
        await async_log_care(entry, spot_id, WATERED, notes=notes, data=data)
    except HomeAssistantError as exception:
        LOGGER.warning("Could not log watering for spot %s: %s", spot_id, exception)


class IrrigationLogger(_Follower):
    """Logs watered when an irrigation zone's valve or switch finishes a run."""

    def __init__(self, hass: HomeAssistant, entry: PlantasaurusConfigEntry) -> None:
        """Start with no zones; they are resolved from the snapshot."""
        super().__init__(hass, entry)
        self._spots_of: dict[str, list[int]] = {}  # entity id -> spot ids
        self._started: dict[str, datetime] = {}

    @callback
    def _resolve(self) -> None:
        snapshot = self.entry.runtime_data.coordinator.data
        if snapshot is None:
            return
        zones: dict[str, list[int]] = {}
        for spot in snapshot.spots.values():
            zone = spot.irrigation_zone
            if zone is not None and not zone.problem:
                zones.setdefault(zone.device_id, []).append(spot.id)
        registry = er.async_get(self.hass)
        spots_of: dict[str, list[int]] = {}
        for device_id, spot_ids in zones.items():
            for entity in er.async_entries_for_device(registry, device_id):
                # A child lock is a switch too; only plain ones run water.
                if (
                    entity.domain in ("valve", "switch")
                    and entity.entity_category is None
                ):
                    spots_of[entity.entity_id] = sorted(spot_ids)
        self._spots_of = spots_of
        for entity_id in list(self._started):
            if entity_id not in spots_of:
                del self._started[entity_id]
        for entity_id in spots_of:
            state = self.hass.states.get(entity_id)
            if state is not None and state.state in RUNNING:
                self._started.setdefault(entity_id, state.last_changed)
        self._follow(sorted(spots_of))

    @callback
    def _on_state(self, event: Event[EventStateChangedData]) -> None:
        entity_id = event.data["entity_id"]
        new = event.data["new_state"]
        if new is None or entity_id not in self._spots_of:
            return
        if new.state in RUNNING:
            self._started.setdefault(entity_id, new.last_changed)
            return
        if new.state not in STOPPED or entity_id not in self._started:
            return  # unavailable mid-run: keep waiting for it to stop
        started = self._started.pop(entity_id)
        duration = new.last_changed - started
        if duration < MIN_RUN:
            return
        minutes = max(1, round(duration.total_seconds() / 60))
        self._log_watered(
            self._spots_of[entity_id],
            started,
            notes=f"Irrigation run of {minutes} min ({new.name})",
            data={
                "source": "irrigation",
                "entity_id": entity_id,
                "duration_seconds": round(duration.total_seconds()),
            },
        )


class MoistureLogger(_Follower):
    """Logs watered when an indoor spot's soil moisture jumps."""

    def __init__(
        self, hass: HomeAssistant, entry: PlantasaurusConfigEntry, rise: float
    ) -> None:
        """Log when moisture rises by `rise` percentage points."""
        super().__init__(hass, entry)
        self.rise = rise
        self._spots_of: dict[str, list[int]] = {}  # moisture sensor -> spot ids
        self._history: dict[str, deque[tuple[datetime, float]]] = {}

    @callback
    def _resolve(self) -> None:
        snapshot = self.entry.runtime_data.coordinator.data
        if snapshot is None:
            return
        spots_of: dict[str, list[int]] = {}
        for spot in snapshot.spots.values():
            area = snapshot.areas.get(spot.area_id)
            if area is None or area.environment not in INDOOR_ENVIRONMENTS:
                continue
            entity_id = source_entities(self.hass, spot).get("soil_moisture")
            if entity_id:
                spots_of.setdefault(entity_id, []).append(spot.id)
        self._spots_of = spots_of
        for entity_id in list(self._history):
            if entity_id not in spots_of:
                del self._history[entity_id]
        self._follow(sorted(spots_of))

    @callback
    def _on_state(self, event: Event[EventStateChangedData]) -> None:
        entity_id = event.data["entity_id"]
        new = event.data["new_state"]
        if new is None or entity_id not in self._spots_of:
            return
        if new.state in (STATE_UNKNOWN, STATE_UNAVAILABLE):
            return
        try:
            value = float(new.state)
        except ValueError:
            return
        now = new.last_updated
        history = self._history.setdefault(entity_id, deque())
        while history and now - history[0][0] > RISE_WINDOW:
            history.popleft()
        if history:
            low_time, low = min(history, key=lambda item: item[1])
            if value - low >= self.rise:
                history.clear()
                history.append((now, value))
                self._log_watered(
                    self._spots_of[entity_id],
                    low_time,
                    notes=f"Soil moisture rose from {low:g}% to {value:g}%",
                    data={
                        "source": "soil_moisture",
                        "entity_id": entity_id,
                        "from": low,
                        "to": value,
                    },
                )
                return
        history.append((now, value))


def async_start_autolog(
    hass: HomeAssistant,
    entry: PlantasaurusConfigEntry,
    *,
    irrigation: bool,
    moisture_rise: float | None,
) -> None:
    """Start whichever automatic loggers are switched on in options."""
    if irrigation:
        IrrigationLogger(hass, entry).start()
    if moisture_rise:
        MoistureLogger(hass, entry, moisture_rise).start()
