"""Config, reauth, reconfigure and options flows."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_URL
from homeassistant.data_entry_flow import FlowResultType

from custom_components.plantasaurus.api import (
    PlantasaurusApiClientAuthenticationError,
    PlantasaurusApiClientCommunicationError,
    PlantasaurusApiClientError,
    PlantasaurusApiClientNotFoundError,
)
from custom_components.plantasaurus.const import (
    CONF_API_TOKEN,
    CONF_AREA_LABEL_PREFIX,
    CONF_INCLUDE_ARCHIVED,
    CONF_IRRIGATION_LOGGING,
    CONF_MOISTURE_LOGGING,
    CONF_MOISTURE_RISE,
    CONF_SCAN_INTERVAL,
    CONF_SETTLE_HOURS,
    CONF_SUGGEST_AREA,
    DEFAULT_MOISTURE_RISE,
    DEFAULT_SETTLE_HOURS,
    DOMAIN,
)

from .common import SERVER_ID, TOKEN, URL

if TYPE_CHECKING:
    from unittest.mock import AsyncMock

    from homeassistant.core import HomeAssistant
    from pytest_homeassistant_custom_component.common import MockConfigEntry


async def _start(hass: HomeAssistant) -> dict[str, Any]:
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )


async def test_user_flow(hass: HomeAssistant, mock_api: dict[str, AsyncMock]) -> None:
    result = await _start(hass)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_URL: " plantasaurus.test:8000/ ", CONF_API_TOKEN: TOKEN},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Plantasaurus (plantasaurus.test)"
    assert result["data"] == {CONF_URL: URL, CONF_API_TOKEN: TOKEN}
    assert result["result"].unique_id == SERVER_ID


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (PlantasaurusApiClientAuthenticationError("no"), "invalid_auth"),
        (PlantasaurusApiClientCommunicationError("down"), "cannot_connect"),
        (PlantasaurusApiClientNotFoundError("old"), "unsupported_server"),
        (PlantasaurusApiClientError("boom"), "unknown"),
    ],
)
async def test_user_flow_errors_then_recovers(
    hass: HomeAssistant,
    mock_api: dict[str, AsyncMock],
    error: Exception,
    key: str,
) -> None:
    good = mock_api["get_snapshot"].side_effect
    mock_api["get_snapshot"].side_effect = error
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: URL, CONF_API_TOKEN: TOKEN}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": key}

    mock_api["get_snapshot"].side_effect = good
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: URL, CONF_API_TOKEN: TOKEN}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_user_flow_old_server(
    hass: HomeAssistant, mock_api: dict[str, AsyncMock], snapshot: dict[str, Any]
) -> None:
    snapshot["server"]["version"] = "0.1.0"
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: URL, CONF_API_TOKEN: TOKEN}
    )
    assert result["errors"] == {"base": "unsupported_server"}


async def test_user_flow_already_configured(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: dict[str, AsyncMock]
) -> None:
    config_entry.add_to_hass(hass)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_URL: "http://192.168.1.20:8000", CONF_API_TOKEN: TOKEN},
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    # the same server at a new address: the entry picks up the new URL
    assert config_entry.data[CONF_URL] == "http://192.168.1.20:8000"


async def test_reauth(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, mock_api: dict[str, AsyncMock]
) -> None:
    result = await loaded_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_TOKEN: "pts_new"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert loaded_entry.data[CONF_API_TOKEN] == "pts_new"


async def test_reauth_wrong_server(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    mock_api: dict[str, AsyncMock],
    snapshot: dict[str, Any],
) -> None:
    snapshot["server"]["id"] = "someone-else"
    result = await loaded_entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_TOKEN: "pts_new"}
    )
    assert result["reason"] == "wrong_server"
    assert loaded_entry.data[CONF_API_TOKEN] == TOKEN


async def test_reconfigure(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, mock_api: dict[str, AsyncMock]
) -> None:
    result = await loaded_entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_URL: "https://plants.example.com/", CONF_API_TOKEN: "pts_new"},
    )
    assert result["reason"] == "reconfigure_successful"
    assert loaded_entry.data == {
        CONF_URL: "https://plants.example.com",
        CONF_API_TOKEN: "pts_new",
    }


async def test_options(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, mock_api: dict[str, AsyncMock]
) -> None:
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_SCAN_INTERVAL: 15.0,
            CONF_INCLUDE_ARCHIVED: True,
            CONF_SUGGEST_AREA: False,
            CONF_AREA_LABEL_PREFIX: " Zone ",
        },
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert loaded_entry.options == {
        CONF_SCAN_INTERVAL: 15,
        CONF_INCLUDE_ARCHIVED: True,
        CONF_SUGGEST_AREA: False,
        CONF_AREA_LABEL_PREFIX: "Zone",
        CONF_SETTLE_HOURS: DEFAULT_SETTLE_HOURS,
        CONF_IRRIGATION_LOGGING: False,
        CONF_MOISTURE_LOGGING: False,
        CONF_MOISTURE_RISE: DEFAULT_MOISTURE_RISE,
    }
    # reloaded with the new options
    coordinator = loaded_entry.runtime_data.coordinator
    assert coordinator.update_interval.total_seconds() == 900
    mock_api["get_snapshot"].assert_called_with(include_archived=True)


async def test_options_empty_prefix_turns_technical_names_off(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, mock_api: dict[str, AsyncMock]
) -> None:
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_SCAN_INTERVAL: 5, CONF_INCLUDE_ARCHIVED: False, CONF_SUGGEST_AREA: True},
    )
    await hass.async_block_till_done()
    assert loaded_entry.options[CONF_AREA_LABEL_PREFIX] == ""
