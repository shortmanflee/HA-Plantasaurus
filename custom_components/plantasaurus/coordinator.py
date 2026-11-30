"""Polls the Plantasaurus snapshot for all entities."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    PlantasaurusApiClientAuthenticationError,
    PlantasaurusApiClientError,
    PlantasaurusApiClientNotFoundError,
    PlantasaurusApiClientRateLimitError,
)
from .care import CareLog
from .const import (
    CONF_INCLUDE_ARCHIVED,
    CONF_SCAN_INTERVAL,
    DEFAULT_INCLUDE_ARCHIVED,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    LOGGER,
    MIN_SERVER_VERSION,
    SNAPSHOT_API_VERSION,
)
from .models import Snapshot, version_tuple

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .api import PlantasaurusApiClient
    from .data import PlantasaurusConfigEntry


class UnsupportedServerError(Exception):
    """The server is too old, or speaks a snapshot version we don't understand."""


def check_snapshot(snapshot: Snapshot) -> None:
    """Raise UnsupportedServerError unless this integration can use the snapshot."""
    if snapshot.api_version != SNAPSHOT_API_VERSION:
        msg = (
            f"Plantasaurus snapshot api_version {snapshot.api_version} is not "
            f"supported (expected {SNAPSHOT_API_VERSION}); update the integration"
        )
        raise UnsupportedServerError(msg)
    if version_tuple(snapshot.server_version) < version_tuple(MIN_SERVER_VERSION):
        msg = (
            f"Plantasaurus {snapshot.server_version} is too old; "
            f"version {MIN_SERVER_VERSION} or newer is required"
        )
        raise UnsupportedServerError(msg)
    if not snapshot.server_id:
        msg = "Plantasaurus did not report a server id"
        raise UnsupportedServerError(msg)


class PlantasaurusDataUpdateCoordinator(DataUpdateCoordinator[Snapshot]):
    """Fetches one snapshot per poll and shares it with every entity."""

    config_entry: PlantasaurusConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: PlantasaurusConfigEntry,
        client: PlantasaurusApiClient,
    ) -> None:
        """Set up polling at the interval chosen in options."""
        minutes = entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        super().__init__(
            hass,
            LOGGER,
            name=DOMAIN,
            update_interval=timedelta(minutes=minutes),
            config_entry=entry,
        )
        self.client = client
        self.care = CareLog()

    async def _async_update_data(self) -> Snapshot:
        """Fetch and check the snapshot."""
        include_archived = self.config_entry.options.get(
            CONF_INCLUDE_ARCHIVED, DEFAULT_INCLUDE_ARCHIVED
        )
        try:
            raw = await self.client.async_get_snapshot(
                include_archived=include_archived
            )
        except PlantasaurusApiClientAuthenticationError as exception:
            raise ConfigEntryAuthFailed(exception) from exception
        except PlantasaurusApiClientNotFoundError as exception:
            msg = (
                "This Plantasaurus server has no snapshot endpoint; "
                f"version {MIN_SERVER_VERSION} or newer is required"
            )
            raise ConfigEntryError(msg) from exception
        except PlantasaurusApiClientRateLimitError as exception:
            raise UpdateFailed(
                exception, retry_after=exception.retry_after
            ) from exception
        except PlantasaurusApiClientError as exception:
            raise UpdateFailed(exception) from exception

        snapshot = Snapshot.parse(raw)
        try:
            check_snapshot(snapshot)
        except UnsupportedServerError as exception:
            raise ConfigEntryError(str(exception)) from exception
        if (
            self.config_entry.unique_id
            and snapshot.server_id != self.config_entry.unique_id
        ):
            # A different server (or one whose data folder was reset) answers at this
            # URL. Carrying on would attach its spots and plants to this entry.
            msg = (
                f"The Plantasaurus server at this address has a different server id "
                f"({snapshot.server_id}) from the one set up "
                f"({self.config_entry.unique_id}). If its data folder was reset, set "
                "PLANTASAURUS_SERVER_ID back to the old id, or remove and re-add "
                "the integration"
            )
            raise ConfigEntryError(msg)
        self.care.prune(snapshot)
        return snapshot
