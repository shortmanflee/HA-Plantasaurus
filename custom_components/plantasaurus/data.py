"""Runtime data for the Plantasaurus integration."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.loader import Integration

    from .api import PlantasaurusApiClient
    from .coordinator import PlantasaurusDataUpdateCoordinator
    from .light import LightTracker


type PlantasaurusConfigEntry = ConfigEntry[PlantasaurusData]


@dataclass
class PlantasaurusData:
    """What each config entry keeps while loaded."""

    client: PlantasaurusApiClient
    coordinator: PlantasaurusDataUpdateCoordinator
    integration: Integration
    light: LightTracker
    # Translated entity names, keyed like "component.plantasaurus.entity.sensor.x.name",
    # used to build entity ids before the entities are added (see naming.py).
    entity_names: dict[str, str] = field(default_factory=dict)
