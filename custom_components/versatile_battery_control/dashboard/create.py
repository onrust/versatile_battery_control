"""Het dashboard direct in Home Assistant aanmaken of bijwerken (storage-modus).

Home Assistant biedt integraties hiervoor geen officiële API. We gebruiken daarom dezelfde
dashboards-collectie als het scherm Instellingen > Dashboards (via het websocket-commando
'lovelace/dashboards/create'). Lukt dat niet, bijvoorbeeld na een wijziging in Home Assistant,
dan valt de service terug op het teruggeven van de configuratie om zelf te plakken.
"""
from __future__ import annotations

import inspect
import logging
from typing import Any, Optional

from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)


def _dashboards_collection(hass: HomeAssistant):
    from homeassistant.components.websocket_api.const import DOMAIN as WS_DOMAIN

    handlers = hass.data.get(WS_DOMAIN) or {}
    entry = handlers.get("lovelace/dashboards/create")
    if not entry:
        return None
    handler = inspect.unwrap(entry[0])
    owner = getattr(handler, "__self__", None)
    return getattr(owner, "storage_collection", None)


async def async_create_or_update(hass: HomeAssistant, url_path: str, title: str, config: dict[str, Any],
                                 icon: str = "mdi:battery-sync") -> Optional[str]:
    """Maak het dashboard aan (of werk de inhoud bij). Geeft None bij succes, anders een foutomschrijving."""
    try:
        from homeassistant.components.lovelace.const import LOVELACE_DATA

        data = hass.data.get(LOVELACE_DATA)
        if data is None:
            return "lovelace is niet geladen"
        if url_path not in data.dashboards:
            coll = _dashboards_collection(hass)
            if coll is None:
                return "dashboards-collectie niet gevonden"
            await coll.async_create_item({"url_path": url_path, "title": title, "icon": icon,
                                          "show_in_sidebar": True, "require_admin": False})
        store = data.dashboards.get(url_path)
        if store is None or not hasattr(store, "async_save"):
            return "dashboard niet beschikbaar in storage-modus"
        await store.async_save(config)
        return None
    except Exception as err:  # noqa: BLE001 - terugvallen op handmatig plakken
        _LOGGER.warning("Dashboard automatisch aanmaken mislukt: %s", err)
        return str(err) or err.__class__.__name__
