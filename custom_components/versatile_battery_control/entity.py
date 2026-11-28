"""Gedeelde basisklasse."""
from __future__ import annotations

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.util import slugify

from .const import CONF_NAME, DOMAIN, VERSION
from .coordinator import VersatileBatteryCoordinator


class VersatileBatteryEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False
    _platform_domain = "sensor"

    def __init__(self, coordinator: VersatileBatteryCoordinator, key: str) -> None:
        self.coordinator = coordinator
        self._key = key
        self._attr_translation_key = key
        # taalonafhankelijke entity_id: <domein>.<naam>_<sleutel> (dashboards blijven dan werken)
        self.entity_id = f"{self._platform_domain}.{slugify(coordinator.cfg.get(CONF_NAME, 'versatile_battery_control'))}_{key}"
        self._attr_unique_id = f"{coordinator.entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.entry.entry_id)},
            name=coordinator.cfg.get(CONF_NAME, "Versatile Battery Control"),
            manufacturer="Versatile Battery Control",
            model="Battery control",
            sw_version=VERSION,
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.coordinator.async_add_listener(self._handle_update))

    @callback
    def _handle_update(self) -> None:
        self.async_write_ha_state()
