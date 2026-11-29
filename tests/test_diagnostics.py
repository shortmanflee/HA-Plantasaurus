"""Diagnostics download."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)

from custom_components.plantasaurus.const import CONF_API_TOKEN

from .common import FIXTURE

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    from pytest_homeassistant_custom_component.typing import ClientSessionGenerator


async def test_diagnostics_redacts_token(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    loaded_entry: MockConfigEntry,
) -> None:
    assert await async_setup_component(hass, "diagnostics", {})
    result = await get_diagnostics_for_config_entry(hass, hass_client, loaded_entry)
    assert result["entry"]["data"][CONF_API_TOKEN] == "**REDACTED**"
    assert result["snapshot"]["server"] == FIXTURE["server"]
    assert result["last_update_success"] is True
