"""Config flow for Plantasaurus: server URL plus an API token."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_URL
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from yarl import URL

from .api import (
    PlantasaurusApiClient,
    PlantasaurusApiClientAuthenticationError,
    PlantasaurusApiClientCommunicationError,
    PlantasaurusApiClientError,
    PlantasaurusApiClientNotFoundError,
)
from .const import (
    CONF_API_TOKEN,
    CONF_AREA_LABEL_PREFIX,
    CONF_INCLUDE_ARCHIVED,
    CONF_IRRIGATION_LOGGING,
    CONF_MOISTURE_LOGGING,
    CONF_MOISTURE_RISE,
    CONF_SCAN_INTERVAL,
    CONF_SETTLE_HOURS,
    CONF_SUGGEST_AREA,
    DEFAULT_AREA_LABEL_PREFIX,
    DEFAULT_INCLUDE_ARCHIVED,
    DEFAULT_IRRIGATION_LOGGING,
    DEFAULT_MOISTURE_LOGGING,
    DEFAULT_MOISTURE_RISE,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SETTLE_HOURS,
    DEFAULT_SUGGEST_AREA,
    DOMAIN,
    LOGGER,
    MIN_SERVER_VERSION,
)
from .coordinator import UnsupportedServerError, check_snapshot
from .models import Snapshot

if TYPE_CHECKING:
    from collections.abc import Mapping

    from .data import PlantasaurusConfigEntry

URL_SELECTOR = selector.TextSelector(
    selector.TextSelectorConfig(type=selector.TextSelectorType.URL)
)
TOKEN_SELECTOR = selector.TextSelector(
    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
)


def normalize_url(url: str) -> str:
    """Trim spaces and trailing slashes, and assume http:// when no scheme is given."""
    url = url.strip().rstrip("/")
    if "://" not in url:
        url = f"http://{url}"
    return url.removesuffix("/api/v1")


def _number(low: int, high: int, unit: str) -> selector.NumberSelector:
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=low,
            max=high,
            step=1,
            unit_of_measurement=unit,
            mode=selector.NumberSelectorMode.BOX,
        )
    )


class PlantasaurusFlowHandler(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Plantasaurus."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: PlantasaurusConfigEntry,  # noqa: ARG004
    ) -> PlantasaurusOptionsFlow:
        """Options: polling interval, archived spots, area suggestions."""
        return PlantasaurusOptionsFlow()

    async def _async_validate(
        self, url: str, token: str, errors: dict[str, str]
    ) -> Snapshot | None:
        """Fetch the snapshot. Returns it, or fills `errors` and returns None."""
        client = PlantasaurusApiClient(
            url=url, token=token, session=async_get_clientsession(self.hass)
        )
        try:
            snapshot = Snapshot.parse(await client.async_get_snapshot())
            check_snapshot(snapshot)
        except PlantasaurusApiClientAuthenticationError:
            errors["base"] = "invalid_auth"
        except PlantasaurusApiClientNotFoundError, UnsupportedServerError:
            errors["base"] = "unsupported_server"
        except PlantasaurusApiClientCommunicationError as exception:
            LOGGER.debug("Cannot connect to %s: %s", url, exception)
            errors["base"] = "cannot_connect"
        except PlantasaurusApiClientError:
            LOGGER.exception("Unexpected error talking to Plantasaurus at %s", url)
            errors["base"] = "unknown"
        else:
            return snapshot
        return None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the server URL and an API token."""
        errors: dict[str, str] = {}
        if user_input is not None:
            url = normalize_url(user_input[CONF_URL])
            snapshot = await self._async_validate(
                url, user_input[CONF_API_TOKEN], errors
            )
            if snapshot is not None:
                await self.async_set_unique_id(snapshot.server_id)
                self._abort_if_unique_id_configured(updates={CONF_URL: url})
                return self.async_create_entry(
                    title=f"Plantasaurus ({URL(url).host})",
                    data={CONF_URL: url, CONF_API_TOKEN: user_input[CONF_API_TOKEN]},
                )

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Required(CONF_URL): URL_SELECTOR,
                        vol.Required(CONF_API_TOKEN): TOKEN_SELECTOR,
                    }
                ),
                {CONF_URL: (user_input or {}).get(CONF_URL)},
            ),
            errors=errors,
            description_placeholders={
                "min_version": MIN_SERVER_VERSION,
                "example_url": "http://plantasaurus.local:8000",
            },
        )

    async def async_step_reauth(
        self,
        entry_data: Mapping[str, Any],  # noqa: ARG002
    ) -> ConfigFlowResult:
        """Start reauth after the token was refused."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new API token for the same server."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            snapshot = await self._async_validate(
                entry.data[CONF_URL], user_input[CONF_API_TOKEN], errors
            )
            if snapshot is not None:
                await self.async_set_unique_id(snapshot.server_id)
                self._abort_if_unique_id_mismatch(reason="wrong_server")
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_API_TOKEN: user_input[CONF_API_TOKEN]}
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_API_TOKEN): TOKEN_SELECTOR}),
            errors=errors,
            description_placeholders={"url": entry.data[CONF_URL]},
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the URL (and token) of the same server."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            url = normalize_url(user_input[CONF_URL])
            snapshot = await self._async_validate(
                url, user_input[CONF_API_TOKEN], errors
            )
            if snapshot is not None:
                await self.async_set_unique_id(snapshot.server_id)
                self._abort_if_unique_id_mismatch(reason="wrong_server")
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={
                        CONF_URL: url,
                        CONF_API_TOKEN: user_input[CONF_API_TOKEN],
                    },
                )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Required(CONF_URL): URL_SELECTOR,
                        vol.Required(CONF_API_TOKEN): TOKEN_SELECTOR,
                    }
                ),
                {CONF_URL: (user_input or {}).get(CONF_URL, entry.data[CONF_URL])},
            ),
            errors=errors,
        )


class PlantasaurusOptionsFlow(OptionsFlowWithReload):
    """Options; the entry reloads when they change."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the options."""
        if user_input is not None:
            return self.async_create_entry(
                data={
                    **user_input,
                    CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
                    CONF_SETTLE_HOURS: int(user_input[CONF_SETTLE_HOURS]),
                    CONF_MOISTURE_RISE: int(user_input[CONF_MOISTURE_RISE]),
                    # An empty field is left out of user_input; store "" (= off).
                    CONF_AREA_LABEL_PREFIX: user_input.get(
                        CONF_AREA_LABEL_PREFIX, ""
                    ).strip(),
                }
            )
        options = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_SCAN_INTERVAL,
                        default=options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                    ): _number(1, 60, "min"),
                    vol.Required(
                        CONF_INCLUDE_ARCHIVED,
                        default=options.get(
                            CONF_INCLUDE_ARCHIVED, DEFAULT_INCLUDE_ARCHIVED
                        ),
                    ): selector.BooleanSelector(),
                    vol.Required(
                        CONF_SUGGEST_AREA,
                        default=options.get(CONF_SUGGEST_AREA, DEFAULT_SUGGEST_AREA),
                    ): selector.BooleanSelector(),
                    vol.Optional(
                        CONF_AREA_LABEL_PREFIX,
                        description={
                            "suggested_value": options.get(
                                CONF_AREA_LABEL_PREFIX, DEFAULT_AREA_LABEL_PREFIX
                            )
                        },
                    ): selector.TextSelector(),
                    vol.Required(
                        CONF_SETTLE_HOURS,
                        default=options.get(CONF_SETTLE_HOURS, DEFAULT_SETTLE_HOURS),
                    ): _number(0, 168, "h"),
                    vol.Required(
                        CONF_IRRIGATION_LOGGING,
                        default=options.get(
                            CONF_IRRIGATION_LOGGING, DEFAULT_IRRIGATION_LOGGING
                        ),
                    ): selector.BooleanSelector(),
                    vol.Required(
                        CONF_MOISTURE_LOGGING,
                        default=options.get(
                            CONF_MOISTURE_LOGGING, DEFAULT_MOISTURE_LOGGING
                        ),
                    ): selector.BooleanSelector(),
                    vol.Required(
                        CONF_MOISTURE_RISE,
                        default=options.get(CONF_MOISTURE_RISE, DEFAULT_MOISTURE_RISE),
                    ): _number(2, 50, "%"),
                }
            ),
        )
