"""
Daily light integral (DLI) per spot, from its plant monitor's illuminance sensor.

A lux reading is a moment's light: low every evening, whatever the plant gets in a day.
What matters to a plant is the day's total, so we add up the light through the day:

    PPFD (µmol/m²/s) ≈ lux * 0.0185   (sunlight; LED grow lights differ)
    DLI (mol/m²/d)   = Σ PPFD * seconds / 1,000,000, reset at local midnight

Light is judged on the last *complete* day (yesterday) so the evening never looks dark.
A day is complete when no more than an hour of it is missing (HA stopped, the sensor
unavailable, or tracking started part way through the day).

The running totals are saved, so restarting HA loses at most the time it was down.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .status import find_source_entity, read_value

if TYPE_CHECKING:
    from collections.abc import Callable

    from homeassistant.core import Event, EventStateChangedData, HomeAssistant

    from .data import PlantasaurusConfigEntry

LUX_TO_PPFD = 0.0185
# Gaps longer than this between readings (e.g. HA was off) are counted as missing
# rather than filled with the last reading.
MAX_GAP = timedelta(hours=1)
# A day with more missing than this isn't judged.
MAX_MISSING = timedelta(hours=1)
TICK = timedelta(minutes=5)
STORAGE_VERSION = 1
SAVE_DELAY = 60  # seconds


def light_signal(entry_id: str) -> str:
    """Dispatcher signal sent when any spot's light totals change."""
    return f"{DOMAIN}_{entry_id}_light"


@dataclass(slots=True)
class DayLight:
    """One local day's light so far."""

    day: str  # ISO date
    total: float = 0.0  # mol/m²
    missing: float = 0.0  # seconds of the day without a usable reading

    @property
    def complete(self) -> bool:
        """Whether the day is covered well enough to judge."""
        return self.missing <= MAX_MISSING.total_seconds()


@dataclass(slots=True)
class SpotLight:
    """Light tracking state for one spot."""

    entity_id: str | None = None
    today: DayLight | None = None
    yesterday: DayLight | None = None
    lux: float | None = None  # the reading in force since `since`
    since: datetime | None = None


def _next_midnight(when: datetime) -> datetime:
    local = dt_util.as_local(when)
    return dt_util.as_utc(dt_util.start_of_local_day(local.date() + timedelta(days=1)))


def _local_day(when: datetime) -> date:
    return dt_util.as_local(when).date()


def advance(state: SpotLight, now: datetime) -> None:
    """Add the light from `state.since` to `now`, rolling days over at midnight."""
    if state.today is None or state.since is None:
        midnight = dt_util.as_utc(dt_util.start_of_local_day(_local_day(now)))
        state.today = DayLight(
            day=_local_day(now).isoformat(), missing=(now - midnight).total_seconds()
        )
        state.since = now
        return
    usable = state.lux is not None and now - state.since <= MAX_GAP
    start = state.since
    while start < now:
        midnight = _next_midnight(start)
        end = min(now, midnight)
        seconds = (end - start).total_seconds()
        if usable and state.lux is not None:
            state.today.total += state.lux * LUX_TO_PPFD * seconds / 1_000_000
        else:
            state.today.missing += seconds
        if end == midnight:
            state.yesterday = state.today
            state.today = DayLight(day=_local_day(midnight).isoformat())
        start = end
    state.since = now


class LightTracker:
    """Keeps the daily light integral of every spot with an illuminance sensor."""

    def __init__(self, hass: HomeAssistant, entry: PlantasaurusConfigEntry) -> None:
        """Set up storage; call async_start to begin tracking."""
        self.hass = hass
        self.entry = entry
        self.spots: dict[int, SpotLight] = {}
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}.light"
        )
        self._unsub_state: Callable[[], None] | None = None
        self._tracked: list[str] = []

    async def async_start(self) -> None:
        """Load saved totals and follow the illuminance sensors."""
        saved = await self._store.async_load() or {}
        for key, data in (saved.get("spots") or {}).items():
            self.spots[int(key)] = _load_spot(data)
        coordinator = self.entry.runtime_data.coordinator
        self.entry.async_on_unload(coordinator.async_add_listener(self._resolve))
        self.entry.async_on_unload(
            async_track_time_interval(self.hass, self._tick, TICK)
        )
        self.entry.async_on_unload(self._stop)
        self._resolve()

    async def _stop(self) -> None:
        """Save straight away: a reload reads the totals back at once."""
        if self._unsub_state is not None:
            self._unsub_state()
            self._unsub_state = None
        now = dt_util.utcnow()
        for state in self.spots.values():
            if state.entity_id:
                advance(state, now)
        await self._store.async_save(self._data())

    @callback
    def _resolve(self) -> None:
        """Find each spot's illuminance sensor (devices may have changed)."""
        snapshot = self.entry.runtime_data.coordinator.data
        if snapshot is None:
            return
        now = dt_util.utcnow()
        for spot_id in list(self.spots):
            if spot_id not in snapshot.spots:
                del self.spots[spot_id]
        for spot in snapshot.spots.values():
            monitor = spot.plant_monitor
            entity_id = find_source_entity(
                self.hass, monitor.device_id if monitor else None, "illuminance"
            )
            state = self.spots.get(spot.id)
            if entity_id is None:
                if state is not None:
                    state.entity_id = None
                continue
            if state is None:
                state = self.spots[spot.id] = SpotLight()
            if state.entity_id != entity_id:
                state.entity_id = entity_id
            advance(state, now)
            state.lux = read_value(self.hass.states.get(entity_id), "illuminance")
        tracked = sorted(s.entity_id for s in self.spots.values() if s.entity_id)
        if tracked != self._tracked or (tracked and self._unsub_state is None):
            if self._unsub_state is not None:
                self._unsub_state()
                self._unsub_state = None
            self._tracked = tracked
            if tracked:
                self._unsub_state = async_track_state_change_event(
                    self.hass, tracked, self._on_state
                )
        self._changed()

    @callback
    def _on_state(self, event: Event[EventStateChangedData]) -> None:
        entity_id = event.data["entity_id"]
        now = dt_util.utcnow()
        for state in self.spots.values():
            if state.entity_id == entity_id:
                advance(state, now)
                state.lux = read_value(event.data["new_state"], "illuminance")
        self._changed()

    @callback
    def _tick(self, _now: datetime) -> None:
        now = dt_util.utcnow()
        for state in self.spots.values():
            if state.entity_id:
                advance(state, now)
        self._changed()

    @callback
    def _changed(self) -> None:
        self._store.async_delay_save(self._data, SAVE_DELAY)
        async_dispatcher_send(self.hass, light_signal(self.entry.entry_id))

    def _data(self) -> dict[str, Any]:
        return {
            "spots": {
                str(spot_id): {
                    "entity_id": state.entity_id,
                    "today": asdict(state.today) if state.today else None,
                    "yesterday": asdict(state.yesterday) if state.yesterday else None,
                    "lux": state.lux,
                    "since": state.since.isoformat() if state.since else None,
                }
                for spot_id, state in self.spots.items()
            }
        }

    def today(self, spot_id: int) -> DayLight | None:
        """Today's light so far, if the spot has an illuminance sensor."""
        state = self.spots.get(spot_id)
        if state is None or state.entity_id is None or state.today is None:
            return None
        if state.today.day != _local_day(dt_util.utcnow()).isoformat():
            return None  # not advanced past midnight yet
        return state.today

    def last_day(self, spot_id: int) -> DayLight | None:
        """Yesterday's light, if it was tracked; check `complete` before judging."""
        state = self.spots.get(spot_id)
        if state is None or state.entity_id is None or state.yesterday is None:
            return None
        expected = _local_day(dt_util.utcnow()) - timedelta(days=1)
        if state.yesterday.day != expected.isoformat():
            return None  # older than yesterday: tracking stopped for a while
        return state.yesterday

    def source(self, spot_id: int) -> str | None:
        """Return the illuminance sensor followed for a spot."""
        state = self.spots.get(spot_id)
        return state.entity_id if state else None


def _load_spot(data: dict[str, Any]) -> SpotLight:
    def day(value: Any) -> DayLight | None:
        return DayLight(**value) if isinstance(value, dict) else None

    since = dt_util.parse_datetime(data["since"]) if data.get("since") else None
    return SpotLight(
        entity_id=data.get("entity_id"),
        today=day(data.get("today")),
        yesterday=day(data.get("yesterday")),
        lux=data.get("lux"),
        since=dt_util.as_utc(since) if since else None,
    )
