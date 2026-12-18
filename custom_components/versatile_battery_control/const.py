"""Constants for Versatile Battery Control."""
from __future__ import annotations

VERSION = "0.4.0"

DOMAIN = "versatile_battery_control"
PLATFORMS = ["sensor", "number", "select", "date", "time"]

# --- configuratie (config flow) ---
CONF_NAME = "name"
CONF_NORDPOOL = "nordpool_sensor"
CONF_PRICE = "price_sensor"                    # optioneel: actuele (all-in) prijs, anders Nordpool-stand
CONF_GRID_IMPORT = "grid_import_power"         # W of kW, afname
CONF_GRID_EXPORT = "grid_export_power"         # W of kW, teruglevering
CONF_SOLAR_POWER = "solar_power"
CONF_SOLAR_ENERGY = "solar_energy"             # kWh teller (statistiek)
CONF_IMPORT_ENERGY = "grid_import_energy"      # kWh teller
CONF_EXPORT_ENERGY = "grid_export_energy"      # kWh teller
CONF_EV_POWER = "ev_power"                     # optioneel
CONF_EMHASS_BATT = "emhass_batt_forecast"      # optioneel: EMHASS p_batt_forecast (planbron EMHASS)
CONF_EMHASS_GRID = "emhass_grid_forecast"      # optioneel: EMHASS p_grid_forecast
DEFAULT_EMHASS_BATT = "sensor.p_batt_forecast"
DEFAULT_EMHASS_GRID = "sensor.p_grid_forecast"
EMHASS_BATT_ATTR = ("battery_scheduled_power", "p_batt_forecast")   # (lijst-attribuut, sleutel per kwartier)
EMHASS_GRID_ATTR = ("forecasts", "p_grid_forecast")
CONF_EV_ENERGY = "ev_energy"                   # optioneel
CONF_FORECAST_TODAY = "forecast_today"
CONF_FORECAST_TOMORROW = "forecast_tomorrow"
CONF_FORECAST_REMAINING = "forecast_remaining"  # optioneel
CONF_CAPACITY = "capacity_kwh"
CONF_MAX_POWER = "max_power_kw"
CONF_DEPRECIATION = "depreciation_cent"
CONF_FEED_IN = "feed_in_discount"

# --- echte batterij (v0.1: alleen lezen) ---
CONF_BATT_SOC = "battery_soc"                    # % SoC
CONF_BATT_POWER = "battery_power"                # W, AC-vermogen van de omvormer, > 0 = ontladen
CONF_BATT_POWER_INVERT = "battery_power_invert"  # True als de sensor > 0 = laden gebruikt
CONF_BATT_CUTOFF = "battery_discharge_cutoff"    # % ontlaad-cutoff in de batterij (optioneel)
CONF_BATT_CHARGE_ENERGY = "battery_charge_energy"        # kWh-teller geladen (optioneel)
CONF_BATT_DISCHARGE_ENERGY = "battery_discharge_energy"  # kWh-teller ontladen (optioneel)
CONF_PHASE_CURRENT = "phase_current"             # A, stroom op de fase van de batterij (optioneel)
CONF_PHASE_VOLTAGE = "phase_voltage"             # V, spanning op die fase (optioneel)
CONF_DISPATCH_SWITCH = "dispatch_switch"         # voor v0.2 (sturen) en om de huidige stand te tonen
CONF_DISPATCH_MODE = "dispatch_mode"
CONF_DISPATCH_POWER = "dispatch_power"
CONF_DISPATCH_DURATION = "dispatch_duration"     # number, minuten (wordt steeds opnieuw gezet = watchdog)
CONF_DISPATCH_SOC = "dispatch_stop_soc"          # number, stop-SoC in %
CONF_DISPATCH_START_SENSOR = "dispatch_start_sensor"    # sensor, register: 1 = dispatch actief
CONF_DISPATCH_ACTIVE_SENSOR = "dispatch_active_sensor"  # sensor, register: actief vermogen (W, < 0 = laden)
CONF_DISPATCH_MODE_SENSOR = "dispatch_mode_sensor"      # sensor, register: modusnummer
CONF_DISPATCH_RESET = "dispatch_reset"           # button: stopt elke lopende dispatch, ook als de schakelaar uit staat
CONTROL_KEYS = ("dispatch_switch", "dispatch_mode", "dispatch_power", "dispatch_duration", "dispatch_stop_soc")
SOC_CONTROL_OPTION = "State of Charge Control (2)"
DISPATCH_DURATION_MIN = 5
DISPATCH_REFRESH_SECONDS = 60
CONTROL_GRACE_SECONDS = 75       # na een schrijfactie: zo lang wachten voor de controle (registers worden ~30 s gepold)
MIN_WRITE_INTERVAL_SECONDS = 5

# entiteit-suffixen van de AlphaESS Modbus-integratie (senalse/ha-alphaess-modbus), voor voorstellen in de config flow
ALPHAESS_SUGGEST = {
    CONF_BATT_SOC: ("sensor", "_battery_state_of_charge"),
    CONF_BATT_POWER: ("sensor", "_inverter_power_l1"),
    CONF_BATT_CUTOFF: ("sensor", "_discharging_cutoff_soc"),
    CONF_BATT_CHARGE_ENERGY: ("sensor", "_total_energy_charge_battery"),
    CONF_BATT_DISCHARGE_ENERGY: ("sensor", "_total_energy_discharge_battery"),
    CONF_DISPATCH_SWITCH: ("switch", "_dispatch"),
    CONF_DISPATCH_MODE: ("select", "_dispatch_mode"),
    CONF_DISPATCH_POWER: ("number", "_dispatch_power"),
    CONF_DISPATCH_DURATION: ("number", "_dispatch_duration"),
    CONF_DISPATCH_SOC: ("number", "_dispatch_stop_at_soc"),
    CONF_DISPATCH_START_SENSOR: ("sensor", "_dispatch_start"),
    CONF_DISPATCH_ACTIVE_SENSOR: ("sensor", "_dispatch_active_power"),
    CONF_DISPATCH_MODE_SENSOR: ("sensor", "_dispatch_mode"),
    CONF_DISPATCH_RESET: ("button", "_dispatch_reset"),
}

OPERATING_MODES = ["off", "advice", "control"]
DEFAULT_OPERATING_MODE = "advice"
PHASE_STALE_SECONDS = 30
# Bijladen onder de ondergrens: SoC minstens FLOOR_TRIGGER_PCT onder de ondergrens, FLOOR_TRIGGER_SECONDS lang
# (een enkele SoC-sprong van de BMS telt niet), dan direct laden met FLOOR_CHARGE_W tot ondergrens + FLOOR_TARGET_PCT.
FLOOR_TRIGGER_PCT = 1.0
FLOOR_TRIGGER_SECONDS = 180
FLOOR_TARGET_PCT = 1.0
FLOOR_CHARGE_W = 1000.0

DEFAULT_NAME = "VBC"

# --- instellingen die als entiteiten beschikbaar zijn ---
STRATEGIES = ["price_optimization", "zero_meter", "hybrid", "charge_now", "discharge_now", "off"]
EV_POLICIES = ["never", "night_only", "always"]
PLAN_SOURCES = ["vbc", "emhass"]
DEFAULT_PLAN_SOURCE = "vbc"
DEFAULT_STRATEGY = "hybrid"
DEFAULT_EV_POLICY = "never"

# Oudere (Nederlandstalige) opslagwaarden -> sleutels
LEGACY_OPTIONS = {
    "Prijsoptimalisatie": "price_optimization",
    "Nul op de meter": "zero_meter",
    "Hybride (prijs + zelfverbruik)": "hybrid",
    "Nu opladen": "charge_now",
    "Nu ontladen": "discharge_now",
    "Uit": "off",
    "Nooit": "never",
    "Alleen 's avonds/'s nachts": "night_only",
    "Altijd toegestaan (indien voordelig)": "always",
}

# key: (min, max, step, unit, default, mode)
NUMBER_SETTINGS = {
    "capacity": (1.0, 100.0, 0.5, "kWh", 8.0, "slider"),
    "max_power": (0.5, 50.0, 0.1, "kW", 3.0, "slider"),
    "min_soc": (0.0, 50.0, 1.0, "%", 10.0, "slider"),
    "rte": (50.0, 100.0, 1.0, "%", 80.0, "slider"),
    "phase_max_current": (6.0, 80.0, 1.0, "A", 25.0, "box"),
    "phase_margin": (0.0, 10.0, 0.5, "A", 2.0, "box"),
    "depreciation": (0.0, 100.0, 1.0, "cent", 8.0, "slider"),
    "feed_in_discount": (0.0, 1.0, 0.001, "€/kWh", 0.11, "box"),
    "max_margin": (0.0, 1.0, 0.001, "€/kWh", 0.15, "box"),
    "min_margin": (0.0, 0.3, 0.005, "€/kWh", 0.03, "box"),
    "solar_certainty": (0.0, 100.0, 5.0, "%", 80.0, "slider"),
    "profile_weeks": (2.0, 6.0, 1.0, None, 4.0, "slider"),
    "profile_weight_last": (0.0, 100.0, 1.0, "%", 20.0, "slider"),
    "profile_mix": (0.0, 100.0, 5.0, "%", 10.0, "slider"),
    "emhass_threshold": (0.0, 3000.0, 50.0, "W", 300.0, "box"),
}
# instellingen die de planning direct beïnvloeden -> herberekenen (3 s vertraging)
REPLAN_KEYS = {"rte", "capacity", "min_soc", "max_power", "depreciation", "strategy", "solar_certainty", "feed_in_discount", "max_margin", "min_margin", "ev_policy",
               "plan_source", "emhass_threshold"}
PROFILE_KEYS = {"profile_weeks", "profile_weight_last", "profile_mix"}

TICK_SECONDS = 2
REPLAN_DELAY_SECONDS = 3
