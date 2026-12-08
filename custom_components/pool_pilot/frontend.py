"""Frontend registration for the bundled Pool Pilot Dashboard card."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from homeassistant.components.http import StaticPathConfig
from homeassistant.core import CoreState, EVENT_HOMEASSISTANT_STARTED, Event, HomeAssistant

from .const import DOMAIN, VERSION

_LOGGER = logging.getLogger(__name__)

CARD_FILENAME = "pool-pilot-dashboard-card.js"
STATIC_URL = f"/{DOMAIN}/frontend"
CARD_URL = f"{STATIC_URL}/{CARD_FILENAME}"
RESOURCE_URL = f"{CARD_URL}?v={VERSION}"

_DATA_STATIC_REGISTERED = f"{DOMAIN}_frontend_static_registered"
_DATA_RESOURCE_REGISTERED = f"{DOMAIN}_frontend_resource_registered"
_DATA_START_LISTENER_REGISTERED = f"{DOMAIN}_frontend_start_listener_registered"


def _get_lovelace_data(hass: HomeAssistant) -> Any:
    """Return the Lovelace data object across supported Home Assistant layouts."""
    return hass.data.get("lovelace")


def _get_resource_mode(lovelace: Any) -> str | None:
    """Return Lovelace resource mode."""
    if lovelace is None:
        return None
    if isinstance(lovelace, dict):
        return lovelace.get("resource_mode") or lovelace.get("mode")
    return getattr(lovelace, "resource_mode", getattr(lovelace, "mode", None))


def _get_resources(lovelace: Any) -> Any:
    """Return Lovelace resource collection."""
    if lovelace is None:
        return None
    if isinstance(lovelace, dict):
        return lovelace.get("resources")
    return getattr(lovelace, "resources", None)


async def _async_register_static_path(hass: HomeAssistant) -> None:
    """Serve the bundled dashboard JavaScript."""
    if hass.data.get(_DATA_STATIC_REGISTERED):
        return

    www_path = Path(__file__).parent / "www"
    try:
        await hass.http.async_register_static_paths(
            [StaticPathConfig(STATIC_URL, www_path, False)]
        )
    except RuntimeError:
        # The route can already exist when the integration is reloaded.
        _LOGGER.debug("Pool Pilot frontend static path is already registered")

    hass.data[_DATA_STATIC_REGISTERED] = True


async def _async_register_lovelace_resource(hass: HomeAssistant) -> None:
    """Register or update the bundled card as a Lovelace resource."""
    if hass.data.get(_DATA_RESOURCE_REGISTERED):
        return

    lovelace = _get_lovelace_data(hass)
    resource_mode = _get_resource_mode(lovelace)
    resources = _get_resources(lovelace)

    if resource_mode != "storage":
        _LOGGER.info(
            "Pool Pilot Dashboard resource was not auto-registered because Lovelace "
            "resources are not in storage mode. Add %s manually as a module.",
            RESOURCE_URL,
        )
        return

    if resources is None:
        _LOGGER.warning("Pool Pilot Dashboard could not access Lovelace resources")
        return

    # Ensure the storage collection is loaded before checking for an existing item.
    get_info = getattr(resources, "async_get_info", None)
    if get_info is not None:
        await get_info()

    for item in resources.async_items():
        url = str(item.get("url", ""))
        if url.split("?", 1)[0] != CARD_URL:
            continue

        if url != RESOURCE_URL or item.get("type") != "module":
            await resources.async_update_item(
                item["id"],
                {"url": RESOURCE_URL, "res_type": "module"},
            )
        hass.data[_DATA_RESOURCE_REGISTERED] = True
        return

    await resources.async_create_item(
        {
            "url": RESOURCE_URL,
            "res_type": "module",
        }
    )
    hass.data[_DATA_RESOURCE_REGISTERED] = True


async def async_setup_frontend(hass: HomeAssistant) -> None:
    """Set up the bundled Pool Pilot Dashboard frontend once per HA run."""
    await _async_register_static_path(hass)

    if hass.state == CoreState.running:
        await _async_register_lovelace_resource(hass)
        return

    if hass.data.get(_DATA_START_LISTENER_REGISTERED):
        return

    async def _async_on_started(_event: Event) -> None:
        await _async_register_lovelace_resource(hass)

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, _async_on_started)
    hass.data[_DATA_START_LISTENER_REGISTERED] = True
