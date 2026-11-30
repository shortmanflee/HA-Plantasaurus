"""
Base entities, device info and stable ids for Plantasaurus.

Devices:
- the hub (one per server),
- "Plants" (one per server), holding one sensor per master plant,
- one per spot.

Every id is built from the server id plus the server's primary key, never from names, so
renaming a spot or plant keeps its entities and history.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.button import ButtonEntity
from homeassistant.components.image import ImageEntity
from homeassistant.components.number import NumberEntity
from homeassistant.components.sensor import SensorEntity
from homeassistant.const import CONF_URL
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import (
    async_track_point_in_utc_time,
    async_track_state_change_event,
)
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .care import WATERED, settle_period
from .const import ATTRIBUTION, CONF_SUGGEST_AREA, DEFAULT_SUGGEST_AREA, DOMAIN
from .coordinator import PlantasaurusDataUpdateCoordinator
from .light import light_signal
from .naming import technical_object_id
from .status import (
    LIGHT,
    MetricReading,
    classify,
    dli_bounds,
    read_metric,
    settle,
    source_entities,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from datetime import datetime

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity import Entity
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from .data import PlantasaurusConfigEntry
    from .models import Area, MetricBounds, Plant, Spot

MANUFACTURER = "Plantasaurus"


# ---- ids --------------------------------------------------------------------


def plants_device_key(server_id: str) -> str:
    """Device identifier of the Plants device."""
    return f"{server_id}_plants"


def spot_device_key(server_id: str, spot_id: int) -> str:
    """Device identifier of a spot."""
    return f"{server_id}_spot_{spot_id}"


def parse_spot_device_key(server_id: str, key: str) -> int | None:
    """Return the spot id in a device identifier, or None if it isn't a spot's."""
    prefix = f"{server_id}_spot_"
    if not key.startswith(prefix):
        return None
    rest = key.removeprefix(prefix)
    return int(rest) if rest.isdigit() else None


def plant_unique_id(server_id: str, plant_id: int) -> str:
    """Return the unique id of a plant's sensor."""
    return f"{server_id}_plant_{plant_id}"


def spot_unique_id(server_id: str, spot_id: int, key: str) -> str:
    """Return the unique id of one of a spot's entities."""
    return f"{server_id}_spot_{spot_id}_{key}"


SPOT_PLANTS_KEY = "plants"


def plant_entity_id(hass: HomeAssistant, server_id: str, plant_id: int) -> str | None:
    """Look up the entity id of a plant's sensor (users can rename it)."""
    return er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, plant_unique_id(server_id, plant_id)
    )


def spot_plants_entity_id(
    hass: HomeAssistant, server_id: str, spot_id: int
) -> str | None:
    """Look up the entity id of a spot's Plants sensor."""
    return er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, spot_unique_id(server_id, spot_id, SPOT_PLANTS_KEY)
    )


def spot_full_name(spot: Spot, area: Area | None) -> str:
    """Name a spot with its area, e.g. 'Living Room Windowsill'."""
    return f"{area.name} {spot.name}" if area else spot.name


def spot_device_name(
    entry: PlantasaurusConfigEntry, spot: Spot, area: Area | None
) -> str:
    """
    Name a spot's device.

    When the device goes into the matching HA area, HA already shows the area (and puts
    it in entity ids), so the device is just 'Windowsill'. Otherwise the area is part of
    the name, because spot names repeat across areas.
    """
    if entry.options.get(CONF_SUGGEST_AREA, DEFAULT_SUGGEST_AREA):
        return spot.name
    return spot_full_name(spot, area)


def plant_display_name(plant: Plant) -> str:
    """'Tomato' or 'Tomato (Sungold)'."""
    return (
        f"{plant.common_name} ({plant.cultivar})"
        if plant.cultivar
        else plant.common_name
    )


# ---- device info -------------------------------------------------------------


def hub_device_info(
    entry: PlantasaurusConfigEntry, server_id: str, version: str | None
) -> DeviceInfo:
    """Describe the server device."""
    return DeviceInfo(
        identifiers={(DOMAIN, server_id)},
        name="Plantasaurus",
        manufacturer=MANUFACTURER,
        model="Server",
        sw_version=version,
        configuration_url=entry.data.get(CONF_URL),
        entry_type=DeviceEntryType.SERVICE,
    )


def plants_device_info(server_id: str) -> DeviceInfo:
    """Describe the device holding one sensor per master plant."""
    return DeviceInfo(
        identifiers={(DOMAIN, plants_device_key(server_id))},
        name="Plantasaurus plants",
        manufacturer=MANUFACTURER,
        model="Plant library",
        entry_type=DeviceEntryType.SERVICE,
        via_device=(DOMAIN, server_id),
    )


def spot_device_info(
    entry: PlantasaurusConfigEntry, server_id: str, spot: Spot, area: Area | None
) -> DeviceInfo:
    """Describe a spot's device, suggesting the HA area named like its area."""
    info = DeviceInfo(
        identifiers={(DOMAIN, spot_device_key(server_id, spot.id))},
        name=spot_device_name(entry, spot, area),
        manufacturer=MANUFACTURER,
        model="Spot",
        via_device=(DOMAIN, server_id),
    )
    if area and entry.options.get(CONF_SUGGEST_AREA, DEFAULT_SUGGEST_AREA):
        info["suggested_area"] = area.name
    return info


# ---- entities ----------------------------------------------------------------


class PlantasaurusEntity(CoordinatorEntity[PlantasaurusDataUpdateCoordinator]):
    """Base for every Plantasaurus entity."""

    _attr_attribution = ATTRIBUTION
    _attr_has_entity_name = True

    @property
    def server_id(self) -> str:
        """The server this entity belongs to (the config entry's unique id)."""
        return self.coordinator.config_entry.unique_id or ""


class PlantasaurusHubEntity(PlantasaurusEntity):
    """An entity on the server device."""

    def __init__(
        self, coordinator: PlantasaurusDataUpdateCoordinator, key: str
    ) -> None:
        """Attach to the hub device."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{self.server_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = hub_device_info(
            coordinator.config_entry, self.server_id, coordinator.data.server_version
        )


class PlantasaurusPlantEntity(PlantasaurusEntity):
    """A master plant's entity, on the Plants device."""

    def __init__(
        self, coordinator: PlantasaurusDataUpdateCoordinator, plant_id: int
    ) -> None:
        """Attach to the Plants device."""
        super().__init__(coordinator)
        self.plant_id = plant_id
        self._attr_unique_id = plant_unique_id(self.server_id, plant_id)
        self._attr_device_info = plants_device_info(self.server_id)

    @property
    def plant(self) -> Plant | None:
        """Return the plant from the latest snapshot."""
        return self.coordinator.data.plants.get(self.plant_id)

    @property
    def available(self) -> bool:
        """Unavailable once the plant is gone from the server."""
        return super().available and self.plant is not None

    @property
    def name(self) -> str | None:
        """Follow renames on the server."""
        plant = self.plant
        return plant_display_name(plant) if plant else None


class PlantasaurusSpotEntity(PlantasaurusEntity):
    """An entity on a spot's device."""

    def __init__(
        self, coordinator: PlantasaurusDataUpdateCoordinator, spot_id: int, key: str
    ) -> None:
        """Attach to the spot's device."""
        super().__init__(coordinator)
        self.spot_id = spot_id
        spot = coordinator.data.spots[spot_id]
        self._attr_unique_id = spot_unique_id(self.server_id, spot_id, key)
        self._attr_translation_key = key
        self._attr_device_info = spot_device_info(
            coordinator.config_entry,
            self.server_id,
            spot,
            coordinator.data.areas.get(spot.area_id),
        )
        self._suggest_technical_entity_id(spot)

    def _suggest_technical_entity_id(self, spot: Spot) -> None:
        """
        Suggest an id from the area's technical name, e.g. gf_02_windowsill_plants.

        Only for entities not registered yet: HA keeps an existing entity's id.
        """
        domain = _platform_domain(self)
        hass = self.coordinator.hass
        entry = self.coordinator.config_entry
        if domain is None or er.async_get(hass).async_get_entity_id(
            domain, DOMAIN, self._attr_unique_id
        ):
            return
        area = self.coordinator.data.areas.get(spot.area_id)
        names = entry.runtime_data.entity_names
        object_id = technical_object_id(
            hass,
            entry,
            device_key=spot_device_key(self.server_id, spot.id),
            area_name=area.name if area else None,
            device_name=spot_device_name(entry, spot, area),
            entity_name=names.get(
                f"component.{DOMAIN}.entity.{domain}.{self._attr_translation_key}.name"
            ),
        )
        if object_id:
            self.entity_id = f"{domain}.{object_id}"

    @property
    def spot(self) -> Spot | None:
        """Return the spot from the latest snapshot."""
        return self.coordinator.data.spots.get(self.spot_id)

    @property
    def area(self) -> Area | None:
        """The spot's area in the latest snapshot."""
        spot = self.spot
        return self.coordinator.data.areas.get(spot.area_id) if spot else None

    @property
    def available(self) -> bool:
        """Unavailable once the spot is gone (deleted, or archived and hidden)."""
        return super().available and self.spot is not None


class PlantasaurusSpotLiveEntity(PlantasaurusSpotEntity):
    """
    A spot entity that also follows the live state of the spot's linked monitor sensors.

    Ranges change only when the snapshot is polled, but readings change all the
    time, so we subscribe to the source sensors' state changes and re-evaluate
    straight away. Entities that depend on light also follow the daily light
    integral, and entities whose state changes with time alone (a watering falling
    due, a settling period ending) wake themselves up at that time.
    """

    _sources: dict[str, str | None]
    _unsub_state: Callable[[], None] | None = None
    _unsub_wakeup: Callable[[], None] | None = None
    _follows_light = False

    def __init__(
        self, coordinator: PlantasaurusDataUpdateCoordinator, spot_id: int, key: str
    ) -> None:
        """Start with no sources; they are resolved once added to hass."""
        super().__init__(coordinator, spot_id, key)
        self._sources = {}

    def _metrics(self) -> Iterable[str]:
        """Metrics this entity depends on."""
        raise NotImplementedError

    def _next_change(self) -> datetime | None:
        """When the state next changes with no new reading or poll, if ever."""
        return None

    async def async_added_to_hass(self) -> None:
        """Resolve sources and start following them."""
        await super().async_added_to_hass()
        if self._follows_light:
            self.async_on_remove(
                async_dispatcher_connect(
                    self.hass,
                    light_signal(self.coordinator.config_entry.entry_id),
                    self.async_write_ha_state,
                )
            )
        self._refresh_sources()

    async def async_will_remove_from_hass(self) -> None:
        """Stop following the source sensors."""
        self._unsubscribe()
        self._cancel_wakeup()
        await super().async_will_remove_from_hass()

    @callback
    def _handle_coordinator_update(self) -> None:
        """Re-resolve sources (linked devices may have changed), then write."""
        self._refresh_sources()
        super()._handle_coordinator_update()

    @callback
    def async_write_ha_state(self) -> None:
        """Write, then wake up again when the state would next change by itself."""
        super().async_write_ha_state()
        self._cancel_wakeup()
        when = self._next_change() if self.hass else None
        if when is not None and when > dt_util.utcnow():
            self._unsub_wakeup = async_track_point_in_utc_time(
                self.hass, self._on_wakeup, when
            )

    @callback
    def _on_wakeup(self, _now: datetime) -> None:
        self._unsub_wakeup = None
        self.async_write_ha_state()

    def _cancel_wakeup(self) -> None:
        if self._unsub_wakeup is not None:
            self._unsub_wakeup()
            self._unsub_wakeup = None

    @callback
    def _refresh_sources(self) -> None:
        spot = self.spot
        all_sources = source_entities(self.hass, spot) if spot else {}
        sources = {metric: all_sources.get(metric) for metric in self._metrics()}
        if sources == self._sources and (
            self._unsub_state or not any(sources.values())
        ):
            return
        self._sources = sources
        self._unsubscribe()
        tracked = sorted({entity_id for entity_id in sources.values() if entity_id})
        if tracked:
            self._unsub_state = async_track_state_change_event(
                self.hass, tracked, self._on_source_state
            )

    @callback
    def _on_source_state(self, _event: object) -> None:
        self.async_write_ha_state()

    def _unsubscribe(self) -> None:
        if self._unsub_state is not None:
            self._unsub_state()
            self._unsub_state = None

    # ---- readings shared by status, problem and needs-watering entities ----

    def last_event(self, event_type: str) -> datetime | None:
        """When the spot last had this care event."""
        spot = self.spot
        return self.coordinator.care.last(spot, event_type) if spot else None

    def reading(self, metric: str) -> MetricReading | None:
        """
        Read and classify one metric, with the adjustments for time of day and care.

        Soil moisture above range soon after watering is "settling". Light is judged
        on yesterday's daily light integral rather than the current lux.
        """
        spot = self.spot
        if spot is None:
            return None
        if metric == LIGHT:
            return self._light_reading(spot)
        reading = read_metric(self.hass, spot, metric, self._sources.get(metric))
        status = settle(
            reading.status,
            metric,
            last_watered=self.last_event(WATERED),
            period=settle_period(self.coordinator.config_entry),
            now=dt_util.utcnow(),
        )
        if status == reading.status:
            return reading
        return MetricReading(
            metric=metric,
            status=status,
            value=reading.value,
            source_entity_id=reading.source_entity_id,
        )

    def settling_ends(self) -> datetime | None:
        """When a settling soil moisture status would turn back into high."""
        last = self.last_event(WATERED)
        if last is None:
            return None
        return last + settle_period(self.coordinator.config_entry)

    def light_bounds(self) -> MetricBounds | None:
        """Return the spot's daily light integral range."""
        spot = self.spot
        return dli_bounds(spot, self.coordinator.data.plants) if spot else None

    def _light_reading(self, spot: Spot) -> MetricReading:
        light = self.coordinator.config_entry.runtime_data.light
        source = light.source(spot.id)
        day = light.last_day(spot.id)
        value = round(day.total, 2) if day is not None and day.complete else None
        return MetricReading(
            metric=LIGHT,
            status=classify(
                dli_bounds(spot, self.coordinator.data.plants),
                has_source=source is not None,
                value=value,
            ),
            value=value,
            source_entity_id=source,
        )


def _platform_domain(entity: Entity) -> str | None:
    """Return the platform (sensor, binary_sensor, button, ...) an entity belongs to."""
    for base, domain in (
        (SensorEntity, "sensor"),
        (BinarySensorEntity, "binary_sensor"),
        (ButtonEntity, "button"),
        (NumberEntity, "number"),
        (ImageEntity, "image"),
    ):
        if isinstance(entity, base):
            return domain
    return None


# ---- dynamic entities -----------------------------------------------------------


def async_setup_dynamic_entities(
    entry: PlantasaurusConfigEntry,
    async_add_entities: AddEntitiesCallback,
    *,
    hub: Callable[[], Iterable[Entity]] | None = None,
    per_spot: Callable[[int], Iterable[Entity]] | None = None,
    per_plant: Callable[[int], Iterable[Entity]] | None = None,
) -> None:
    """
    Add entities now, and again whenever new spots or plants appear on the server.

    Spots and plants that disappear are removed by `async_sync_registry` in
    __init__; forgetting them here lets them be re-added if they come back (e.g.
    after a restore).
    """
    coordinator = entry.runtime_data.coordinator
    known_spots: set[int] = set()
    known_plants: set[int] = set()

    if hub is not None:
        async_add_entities(hub())

    @callback
    def _sync() -> None:
        data = coordinator.data
        new: list[Entity] = []
        if per_spot is not None:
            current = set(data.spots)
            known_spots.intersection_update(current)
            for spot_id in sorted(current - known_spots):
                new.extend(per_spot(spot_id))
                known_spots.add(spot_id)
        if per_plant is not None:
            current = set(data.plants)
            known_plants.intersection_update(current)
            for plant_id in sorted(current - known_plants):
                new.extend(per_plant(plant_id))
                known_plants.add(plant_id)
        if new:
            async_add_entities(new)

    _sync()
    entry.async_on_unload(coordinator.async_add_listener(_sync))
