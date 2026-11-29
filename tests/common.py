"""Helpers shared by the Plantasaurus tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from pytest_homeassistant_custom_component.common import MockConfigEntry

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "snapshot.json").read_text())
SERVER_ID = FIXTURE["server"]["id"]
URL = "http://plantasaurus.test:8000"
TOKEN = "pts_test_token"  # noqa: S105


async def setup_entry(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Add and set up a config entry."""
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def refresh(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Poll the (mocked) server again."""
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
