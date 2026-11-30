"""Client for the Plantasaurus REST API."""

from __future__ import annotations

import asyncio
import math
import socket
from contextlib import suppress
from http import HTTPStatus
from typing import TYPE_CHECKING, Any

import aiohttp

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from datetime import datetime


class PlantasaurusApiClientError(Exception):
    """General API error."""


class PlantasaurusApiClientCommunicationError(PlantasaurusApiClientError):
    """The server couldn't be reached, or answered with a server error."""


class PlantasaurusApiClientAuthenticationError(PlantasaurusApiClientError):
    """The API token was refused."""


class PlantasaurusApiClientRateLimitError(PlantasaurusApiClientCommunicationError):
    """The server asked us to back off."""

    def __init__(self, message: str, retry_after: int | None = None) -> None:
        """Store the backoff period requested by the server."""
        super().__init__(message)
        self.retry_after = retry_after


class PlantasaurusApiClientNotFoundError(PlantasaurusApiClientError):
    """The endpoint or resource doesn't exist (e.g. a server too old)."""


class PlantasaurusApiClientRequestError(PlantasaurusApiClientError):
    """The server refused the request as invalid (4xx with a detail message)."""


def _parse_retry_after(response: aiohttp.ClientResponse) -> int:
    """Return the backoff period (whole seconds) from the Retry-After header."""
    value: float | None = None
    retry_after = response.headers.get("Retry-After")
    if retry_after is not None:
        with suppress(ValueError):
            value = float(retry_after)
    if value is not None and math.isfinite(value) and value >= 0:
        return math.ceil(value)
    return 60


async def _detail(response: aiohttp.ClientResponse) -> str:
    """Return the server's error message (FastAPI puts it in `detail`)."""
    with suppress(aiohttp.ContentTypeError, ValueError):
        body = await response.json()
        detail = body.get("detail") if isinstance(body, dict) else None
        if isinstance(detail, str):
            return detail
        if detail is not None:
            return str(detail)
    return f"HTTP {response.status}"


async def _verify_response_or_raise(response: aiohttp.ClientResponse) -> None:
    """Turn HTTP errors into typed exceptions."""
    if response.status in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN):
        msg = await _detail(response)
        raise PlantasaurusApiClientAuthenticationError(msg)
    if response.status == HTTPStatus.TOO_MANY_REQUESTS:
        msg = "Rate limited by the server"
        raise PlantasaurusApiClientRateLimitError(
            msg, retry_after=_parse_retry_after(response)
        )
    if response.status == HTTPStatus.NOT_FOUND:
        raise PlantasaurusApiClientNotFoundError(await _detail(response))
    if HTTPStatus.BAD_REQUEST <= response.status < HTTPStatus.INTERNAL_SERVER_ERROR:
        raise PlantasaurusApiClientRequestError(await _detail(response))
    if response.status >= HTTPStatus.INTERNAL_SERVER_ERROR:
        msg = f"Server error: {await _detail(response)}"
        raise PlantasaurusApiClientCommunicationError(msg)


async def _read_json(response: aiohttp.ClientResponse) -> Any:
    return await response.json()


async def _read_image(response: aiohttp.ClientResponse) -> tuple[bytes, str]:
    content_type = response.headers.get("Content-Type", "image/jpeg")
    return await response.read(), content_type.split(";")[0].strip()


class PlantasaurusApiClient:
    """Talks to one Plantasaurus server with an API token."""

    def __init__(self, url: str, token: str, session: aiohttp.ClientSession) -> None:
        """Set up the client. `url` is the server root, e.g. http://plantasaurus.local:8000."""
        self._base = url.rstrip("/") + "/api/v1"
        self._token = token
        self._session = session

    async def async_get_snapshot(
        self, *, include_archived: bool = False
    ) -> dict[str, Any]:
        """Everything the integration shows, in one call."""
        return await self._api_wrapper(
            "get",
            "/homeassistant/snapshot",
            params={"include_archived": "true" if include_archived else "false"},
        )

    async def async_log_spot_event(  # noqa: PLR0913
        self,
        spot_id: int,
        event_type: str,
        *,
        occurred_at: datetime | None = None,
        notes: str | None = None,
        data: dict[str, Any] | None = None,
        instance_ids: list[int] | None = None,
    ) -> list[dict[str, Any]]:
        """Log one care event for every active plant in a spot; return the events."""
        body: dict[str, Any] = {"event_type": event_type, "data": data or {}}
        if occurred_at is not None:
            body["occurred_at"] = occurred_at.isoformat()
        if notes:
            body["notes"] = notes
        if instance_ids is not None:
            body["instance_ids"] = instance_ids
        return await self._api_wrapper("post", f"/spots/{spot_id}/events", json=body)

    async def async_sync_ha_devices(self) -> dict[str, Any]:
        """Ask the server to re-read its linked devices from Home Assistant now."""
        return await self._api_wrapper("post", "/homeassistant/sync")

    async def async_get_media_thumb(self, media_id: int) -> tuple[bytes, str]:
        """Return a photo's thumbnail (at most 400px) and its content type."""
        return await self._api_wrapper(
            "get", f"/media/{media_id}/thumb", read=_read_image
        )

    async def _api_wrapper(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        json: dict[str, Any] | None = None,
        read: Callable[[aiohttp.ClientResponse], Awaitable[Any]] = _read_json,
    ) -> Any:
        """Make a request and return the body, decoded by `read` (JSON by default)."""
        try:
            async with asyncio.timeout(30):
                response = await self._session.request(
                    method=method,
                    url=f"{self._base}{path}",
                    headers={"Authorization": f"Bearer {self._token}"},
                    params=params,
                    json=json,
                )
                await _verify_response_or_raise(response)
                return await read(response)
        except TimeoutError as exception:
            msg = f"Timed out talking to Plantasaurus: {exception}"
            raise PlantasaurusApiClientCommunicationError(msg) from exception
        except (aiohttp.ClientError, socket.gaierror) as exception:
            msg = f"Could not reach Plantasaurus: {exception}"
            raise PlantasaurusApiClientCommunicationError(msg) from exception
        except PlantasaurusApiClientError:
            raise
        except Exception as exception:
            msg = f"Unexpected error talking to Plantasaurus: {exception}"
            raise PlantasaurusApiClientError(msg) from exception
