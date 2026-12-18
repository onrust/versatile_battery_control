"""Config flow en options flow."""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    ALPHAESS_SUGGEST, CONF_BATT_CHARGE_ENERGY, CONF_BATT_CUTOFF, CONF_BATT_DISCHARGE_ENERGY, CONF_BATT_POWER,
    CONF_BATT_POWER_INVERT, CONF_BATT_SOC, CONF_DISPATCH_MODE, CONF_DISPATCH_POWER, CONF_DISPATCH_SWITCH,
    CONF_PHASE_CURRENT, CONF_PHASE_VOLTAGE, CONF_DISPATCH_DURATION, CONF_DISPATCH_SOC,
    CONF_DISPATCH_START_SENSOR, CONF_DISPATCH_ACTIVE_SENSOR, CONF_DISPATCH_MODE_SENSOR, CONF_DISPATCH_RESET,
    CONF_CAPACITY, CONF_DEPRECIATION, CONF_EMHASS_BATT, CONF_EMHASS_GRID, CONF_EV_ENERGY, CONF_EV_POWER, CONF_EXPORT_ENERGY,
    CONF_FEED_IN, CONF_FORECAST_REMAINING, CONF_FORECAST_TODAY, CONF_FORECAST_TOMORROW,
    CONF_GRID_EXPORT, CONF_GRID_IMPORT, CONF_IMPORT_ENERGY, CONF_MAX_POWER, CONF_NAME,
    CONF_NORDPOOL, CONF_PRICE, CONF_SOLAR_ENERGY, CONF_SOLAR_POWER, DEFAULT_NAME, DOMAIN,
)


def _sensor(**kw) -> selector.EntitySelector:
    return selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor", **kw))


def _num(min_, max_, step, unit) -> selector.NumberSelector:
    return selector.NumberSelector(selector.NumberSelectorConfig(
        min=min_, max=max_, step=step, unit_of_measurement=unit, mode=selector.NumberSelectorMode.BOX))


def sensors_schema() -> vol.Schema:
    return vol.Schema({
        vol.Required(CONF_NAME, default=DEFAULT_NAME): str,
        vol.Required(CONF_NORDPOOL): _sensor(),
        vol.Optional(CONF_PRICE): _sensor(),
        vol.Required(CONF_GRID_IMPORT): _sensor(),
        vol.Required(CONF_GRID_EXPORT): _sensor(),
        vol.Required(CONF_SOLAR_POWER): _sensor(),
        vol.Required(CONF_SOLAR_ENERGY): _sensor(),
        vol.Required(CONF_IMPORT_ENERGY): _sensor(),
        vol.Required(CONF_EXPORT_ENERGY): _sensor(),
        vol.Optional(CONF_EV_POWER): _sensor(),
        vol.Optional(CONF_EV_ENERGY): _sensor(),
        vol.Required(CONF_FORECAST_TODAY): _sensor(),
        vol.Required(CONF_FORECAST_TOMORROW): _sensor(),
        vol.Optional(CONF_FORECAST_REMAINING): _sensor(),
    })


def _entity(domain: str) -> selector.EntitySelector:
    return selector.EntitySelector(selector.EntitySelectorConfig(domain=domain))


def battery_entities_schema() -> vol.Schema:
    return vol.Schema({
        vol.Required(CONF_BATT_SOC): _sensor(),
        vol.Required(CONF_BATT_POWER): _sensor(),
        vol.Required(CONF_BATT_POWER_INVERT, default=False): bool,
        vol.Optional(CONF_BATT_CUTOFF): _sensor(),
        vol.Optional(CONF_BATT_CHARGE_ENERGY): _sensor(),
        vol.Optional(CONF_BATT_DISCHARGE_ENERGY): _sensor(),
        vol.Optional(CONF_PHASE_CURRENT): _sensor(),
        vol.Optional(CONF_PHASE_VOLTAGE): _sensor(),
        vol.Optional(CONF_DISPATCH_SWITCH): _entity("switch"),
        vol.Optional(CONF_DISPATCH_MODE): _entity("select"),
        vol.Optional(CONF_DISPATCH_POWER): _entity("number"),
        vol.Optional(CONF_DISPATCH_DURATION): _entity("number"),
        vol.Optional(CONF_DISPATCH_SOC): _entity("number"),
        vol.Optional(CONF_DISPATCH_START_SENSOR): _sensor(),
        vol.Optional(CONF_DISPATCH_ACTIVE_SENSOR): _sensor(),
        vol.Optional(CONF_DISPATCH_MODE_SENSOR): _sensor(),
        vol.Optional(CONF_DISPATCH_RESET): _entity("button"),
    })


def suggest_battery_entities(hass) -> dict[str, str]:
    """Voorstellen op basis van de AlphaESS Modbus-integratie (eerste passende entiteit)."""
    out: dict[str, str] = {}
    ids = sorted(hass.states.async_entity_ids())
    for key, (domain, suffix) in ALPHAESS_SUGGEST.items():
        for eid in ids:
            if eid.startswith(domain + ".") and "alphaess" in eid and eid.endswith(suffix):
                out[key] = eid
                break
    return out


def battery_schema() -> vol.Schema:
    return vol.Schema({
        vol.Required(CONF_CAPACITY, default=8.0): _num(1, 100, 0.5, "kWh"),
        vol.Required(CONF_MAX_POWER, default=3.0): _num(0.5, 50, 0.5, "kW"),
        vol.Required(CONF_DEPRECIATION, default=8): _num(0, 100, 1, "cent"),
        vol.Required(CONF_FEED_IN, default=0.11): _num(0, 1, 0.001, "€/kWh"),
    })


class VersatileBatteryConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        if user_input is not None:
            self._data.update(user_input)
            return await self.async_step_battery_entities()
        return self.async_show_form(step_id="user", data_schema=sensors_schema())

    async def async_step_battery_entities(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            self._data.update(user_input)
            return await self.async_step_battery()
        schema = self.add_suggested_values_to_schema(battery_entities_schema(), suggest_battery_entities(self.hass))
        return self.async_show_form(step_id="battery_entities", data_schema=schema)

    async def async_step_battery(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            self._data.update(user_input)
            return self.async_create_entry(title=self._data[CONF_NAME], data=self._data)
        return self.async_show_form(step_id="battery", data_schema=battery_schema())

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry) -> config_entries.OptionsFlow:
        return VersatileBatteryOptionsFlow()


class VersatileBatteryOptionsFlow(config_entries.OptionsFlow):
    """Sensoren aanpassen (de batterij-instellingen zelf zijn entiteiten)."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        current = {**suggest_battery_entities(self.hass), **self.config_entry.data, **self.config_entry.options}
        schema = vol.Schema({**sensors_schema().schema, **battery_entities_schema().schema,
                             vol.Optional(CONF_EMHASS_BATT): _sensor(), vol.Optional(CONF_EMHASS_GRID): _sensor()})
        return self.async_show_form(step_id="init", data_schema=self.add_suggested_values_to_schema(schema, current))
