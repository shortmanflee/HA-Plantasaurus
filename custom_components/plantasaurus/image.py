"""
Photos: one per plant (its cover photo) and one per spot.

The server needs the API token to serve media, so each entity fetches its photo
through the integration's client, and HA serves it on to dashboards with its own
short-lived access tokens. The thumbnail (at most 400px) is fetched, not the
original, which can be up to 20MB.

A photo is fetched once and kept until the snapshot names a different media id.
That change also moves the entity's state (the time the photo last changed), which
tells dashboards to load the new one.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.image import Image, ImageEntity
from homeassistant.core import callback
from homeassistant.util import dt as dt_util

from .api import PlantasaurusApiClientError
from .const import LOGGER
from .entity import (
    PlantasaurusPlantEntity,
    PlantasaurusSpotEntity,
    async_setup_dynamic_entities,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from .coordinator import PlantasaurusDataUpdateCoordinator
    from .data import PlantasaurusConfigEntry
    from .models import Snapshot, Spot

SPOT_PHOTO_KEY = "photo"


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001
    entry: PlantasaurusConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up photos, adding more as spots and plants appear."""
    coordinator = entry.runtime_data.coordinator
    async_setup_dynamic_entities(
        entry,
        async_add_entities,
        per_plant=lambda plant_id: [PlantPhoto(coordinator, plant_id)],
        per_spot=lambda spot_id: [SpotPhoto(coordinator, spot_id)],
    )


def spot_photo_source(data: Snapshot, spot: Spot) -> tuple[int | None, int | None]:
    """
    Return (media id, plant id) of the photo to show for a spot.

    The spot's own photo wins. Without one, the first of its plants that has a photo
    stands in (plant id set). Neither gives (None, None).
    """
    if spot.image_media_id is not None:
        return spot.image_media_id, None
    for occupant in spot.occupants:
        plant = data.plants.get(occupant.plant_id)
        if plant is not None and plant.image_media_id is not None:
            return plant.image_media_id, plant.id
    return None, None


class _PlantasaurusPhoto(ImageEntity):
    """Fetches a server photo by media id and follows changes to that id."""

    coordinator: PlantasaurusDataUpdateCoordinator
    _attr_content_type = "image/jpeg"
    _media_id: int | None = None

    def _current_media_id(self) -> int | None:
        """Media id the latest snapshot names for this photo."""
        raise NotImplementedError

    def _follow_photo(self) -> None:
        """Drop the cached photo and move the state when the media id changes."""
        media_id = self._current_media_id()
        if media_id == self._media_id:
            return
        self._media_id = media_id
        self._cached_image = None
        self._attr_image_last_updated = (
            dt_util.utcnow() if media_id is not None else None
        )

    @callback
    def _handle_coordinator_update(self) -> None:
        self._follow_photo()
        super()._handle_coordinator_update()  # type: ignore[misc]

    @property
    def entity_picture(self) -> str | None:
        """No picture when there's no photo, so cards don't show a broken image."""
        return super().entity_picture if self._media_id is not None else None

    async def async_image(self) -> bytes | None:
        """Return the photo's thumbnail, fetching it from the server if needed."""
        media_id = self._media_id
        if media_id is None:
            return None
        if self._cached_image is not None:
            return self._cached_image.content
        try:
            content, content_type = await self.coordinator.client.async_get_media_thumb(
                media_id
            )
        except PlantasaurusApiClientError as exception:
            LOGGER.debug("Could not fetch photo %s: %s", media_id, exception)
            return None
        if not content_type.startswith("image/"):
            content_type = "image/jpeg"
        if media_id == self._media_id:  # the photo didn't change while fetching
            self._cached_image = Image(content_type=content_type, content=content)
            self._attr_content_type = content_type
        return content


class PlantPhoto(_PlantasaurusPhoto, PlantasaurusPlantEntity):
    """A plant's cover photo, on the Plants device next to its sensor."""

    def __init__(
        self, coordinator: PlantasaurusDataUpdateCoordinator, plant_id: int
    ) -> None:
        """
        Attach to the Plants device.

        The unique id is the plant sensor's (the registry keeps image and sensor ids
        apart), so the photo is removed along with the plant's sensor.
        """
        PlantasaurusPlantEntity.__init__(self, coordinator, plant_id)
        ImageEntity.__init__(self, coordinator.hass)
        self._follow_photo()

    def _current_media_id(self) -> int | None:
        plant = self.plant
        return plant.image_media_id if plant else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """The server's media id, for building links to the full-size photo."""
        return {"media_id": self._media_id}


class SpotPhoto(_PlantasaurusPhoto, PlantasaurusSpotEntity):
    """A spot's photo, or one of its plants' when the spot has none."""

    def __init__(
        self, coordinator: PlantasaurusDataUpdateCoordinator, spot_id: int
    ) -> None:
        """Attach to the spot's device."""
        PlantasaurusSpotEntity.__init__(self, coordinator, spot_id, SPOT_PHOTO_KEY)
        ImageEntity.__init__(self, coordinator.hass)
        self._follow_photo()

    def _source(self) -> tuple[int | None, int | None]:
        spot = self.spot
        if spot is None:
            return None, None
        return spot_photo_source(self.coordinator.data, spot)

    def _current_media_id(self) -> int | None:
        return self._source()[0]

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """The media id, and the plant whose photo stands in for the spot's."""
        media_id, plant_id = self._source()
        return {"media_id": media_id, "plant_id": plant_id}
