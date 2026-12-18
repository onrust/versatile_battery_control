"""Tests voor config flow en het opstarten van de integratie."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.versatile_battery_control.const import DOMAIN

AMS = ZoneInfo("Europe/Amsterdam")

SENSORS = {
    "name": "VB test",
    "nordpool_sensor": "sensor.nordpool",
    "grid_import_power": "sensor.net_afname",
    "grid_export_power": "sensor.net_teruglevering",
    "solar_power": "sensor.zon_vermogen",
    "solar_energy": "sensor.zon_energie",
    "grid_import_energy": "sensor.net_import_kwh",
    "grid_export_energy": "sensor.net_export_kwh",
    "ev_power": "sensor.laadpaal_vermogen",
    "forecast_today": "sensor.forecast_vandaag",
    "forecast_tomorrow": "sensor.forecast_morgen",
}
BATT_ENT = {
    "battery_soc": "sensor.alphaess_vitapower_battery_state_of_charge",
    "battery_power": "sensor.alphaess_vitapower_inverter_power_l1",
    "battery_power_invert": False,
    "battery_discharge_cutoff": "sensor.alphaess_vitapower_discharging_cutoff_soc",
    "phase_current": "sensor.stroom_l1",
    "phase_voltage": "sensor.spanning_l1",
}
BATTERY = {"capacity_kwh": 8.0, "max_power_kw": 2.5, "depreciation_cent": 8, "feed_in_discount": 0.11}


def _price_attrs():
    day0 = datetime.now(AMS).replace(hour=0, minute=0, second=0, microsecond=0)
    def day(d0, base):
        return [{"start": d0 + timedelta(minutes=15 * i), "end": d0 + timedelta(minutes=15 * (i + 1)),
                 "value": round(base + 0.1 * (1 if 17 <= (i // 4) <= 20 else 0) - 0.05 * (1 if 2 <= (i // 4) <= 5 else 0), 3)} for i in range(96)]
    return {"raw_today": day(day0, 0.3), "raw_tomorrow": day(day0 + timedelta(days=1), 0.32), "tomorrow_valid": True}


def _forecast_attrs(offset_days):
    day0 = datetime.now(AMS).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=offset_days)
    wh = {}
    for i in range(96):
        h = i / 4
        wh[(day0 + timedelta(minutes=15 * i)).isoformat()] = max(0, 1200 * (1 - ((h - 12.5) / 5) ** 2)) if 7 <= h <= 18 else 0
    return {"wh_period_15m": wh}


def _set_states(hass: HomeAssistant) -> None:
    hass.states.async_set("sensor.nordpool", "0.30", _price_attrs())
    hass.states.async_set("sensor.net_afname", "1200", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.net_teruglevering", "0", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.zon_vermogen", "0", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.laadpaal_vermogen", "0", {"unit_of_measurement": "kW"})
    hass.states.async_set("sensor.forecast_vandaag", "10", _forecast_attrs(0))
    hass.states.async_set("sensor.forecast_morgen", "10", _forecast_attrs(1))
    hass.states.async_set("sensor.alphaess_vitapower_battery_state_of_charge", "50", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.alphaess_vitapower_inverter_power_l1", "0", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.alphaess_vitapower_discharging_cutoff_soc", "10", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.stroom_l1", "5", {"unit_of_measurement": "A"})
    hass.states.async_set("sensor.spanning_l1", "230", {"unit_of_measurement": "V"})


async def test_config_flow(hass: HomeAssistant) -> None:
    _set_states(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], SENSORS)
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "battery_entities"
    # voorstellen uit de AlphaESS-integratie
    sugg = {str(k): k.description.get("suggested_value") for k in result["data_schema"].schema if k.description}
    assert sugg["battery_soc"] == "sensor.alphaess_vitapower_battery_state_of_charge"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], BATT_ENT)
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "battery"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], BATTERY)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["nordpool_sensor"] == "sensor.nordpool"
    assert result["data"]["capacity_kwh"] == 8.0
    # tweede instantie wordt geweigerd
    again = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert again["type"] is FlowResultType.ABORT


async def test_setup_and_run(hass: HomeAssistant) -> None:
    _set_states(hass)
    entry = MockConfigEntry(domain=DOMAIN, data={**SENSORS, **BATT_ENT, **BATTERY}, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    # entiteiten bestaan
    names = {s.entity_id for s in hass.states.async_all() if s.entity_id.startswith(("sensor.vb_test", "number.vb_test", "select.vb_test"))}
    assert "select.vb_test_strategy" in names or any(n.endswith("strategie") for n in names), names
    assert len(names) >= 25, names

    # een tick laten draaien
    async_fire_time_changed(hass, datetime.now(timezone.utc) + timedelta(seconds=3))
    await hass.async_block_till_done(wait_background_tasks=True)
    soc = hass.states.get("sensor.vb_test_soc")
    assert soc is not None and soc.state not in ("unknown", "unavailable"), soc

    # instelling wijzigen -> opgeslagen in de coördinator
    coord = hass.data[DOMAIN][entry.entry_id]
    await hass.services.async_call("number", "set_value", {"entity_id": "number.vb_test_capacity", "value": 12}, blocking=True)
    assert coord.settings["capacity"] == 12.0
    await hass.services.async_call("select", "select_option", {"entity_id": "select.vb_test_strategy", "option": "charge_now"}, blocking=True)
    assert coord.settings["strategy"] == "charge_now"

    # planning draait
    await coord.async_replan()
    assert len(coord.schedule) == 192
    assert coord.sim.get("state") is not None

    # "Nu opladen" -> laden met vol vermogen
    async_fire_time_changed(hass, datetime.now(timezone.utc) + timedelta(seconds=8))
    await hass.async_block_till_done(wait_background_tasks=True)
    p = hass.states.get("sensor.vb_test_power")
    assert p is not None and float(p.state) > 0, p

    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_custom_name(hass: HomeAssistant) -> None:
    """Een andere instantienaam geeft gewoon <naam>_<sleutel> entiteiten, zonder 'vb_test'."""
    _set_states(hass)
    entry = MockConfigEntry(domain=DOMAIN, data={**SENSORS, **BATT_ENT, **BATTERY, "name": "Mijn Thuisbatterij"}, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    async_fire_time_changed(hass, datetime.now(timezone.utc) + timedelta(seconds=3))
    await hass.async_block_till_done(wait_background_tasks=True)
    for eid in ("sensor.mijn_thuisbatterij_soc", "number.mijn_thuisbatterij_capacity", "select.mijn_thuisbatterij_strategy"):
        assert hass.states.get(eid) is not None, eid
    assert not [s for s in hass.states.async_all() if "vb_test" in s.entity_id]


async def test_legacy_options_migrate(hass: HomeAssistant, hass_storage) -> None:
    """Oude (Nederlandse) opslagwaarden van strategie/EV-beleid worden naar sleutels omgezet."""
    _set_states(hass)
    entry = MockConfigEntry(domain=DOMAIN, data={**SENSORS, **BATT_ENT, **BATTERY}, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    hass_storage[f"{DOMAIN}.{entry.entry_id}"] = {"version": 1, "minor_version": 1, "key": f"{DOMAIN}.{entry.entry_id}",
        "data": {"settings": {"strategy": "Nul op de meter", "ev_policy": "Alleen 's avonds/'s nachts"}}}
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coord = hass.data[DOMAIN][entry.entry_id]
    assert coord.settings["strategy"] == "zero_meter"
    assert coord.settings["ev_policy"] == "night_only"


async def test_real_battery_advice(hass: HomeAssistant) -> None:
    """SoC uit de batterij, huisverbruik zonder batterij, ondergrens uit de cutoff, advies en fasebegrenzing."""
    _set_states(hass)
    entry = MockConfigEntry(domain=DOMAIN, data={**SENSORS, **BATT_ENT, **BATTERY}, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coord = hass.data[DOMAIN][entry.entry_id]

    # batterij ontlaadt 1000 W, net toont daardoor 200 W afname: huis = 1200 W
    hass.states.async_set("sensor.alphaess_vitapower_inverter_power_l1", "1000", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.net_afname", "200", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.alphaess_vitapower_battery_state_of_charge", "40", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.alphaess_vitapower_discharging_cutoff_soc", "15", {"unit_of_measurement": "%"})
    async_fire_time_changed(hass, datetime.now(timezone.utc) + timedelta(seconds=3))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert coord.outputs["house_w"] == 1200
    assert abs(coord.engine_state.soc - 8.0 * 0.40) < 0.05
    assert coord._floor_pct() == 15.0                       # cutoff (15) > eigen minimum (10)
    assert float(hass.states.get("sensor.vb_test_effective_min_soc").state) == 15.0
    adv = hass.states.get("sensor.vb_test_advice")
    assert adv is not None and adv.state not in ("unknown", "unavailable", ""), adv

    # handmatig laden met vol vermogen terwijl L1 al 22 A afneemt: begrensd tot (23 - 22) * 230 W
    await hass.services.async_call("select", "select_option", {"entity_id": "select.vb_test_strategy", "option": "charge_now"}, blocking=True)
    hass.states.async_set("sensor.alphaess_vitapower_inverter_power_l1", "0", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.net_afname", "5000", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.stroom_l1", "22", {"unit_of_measurement": "A"})
    async_fire_time_changed(hass, datetime.now(timezone.utc) + timedelta(seconds=6))
    await hass.async_block_till_done(wait_background_tasks=True)
    c = coord.control
    assert c["desired_w"] > 2000 and c["limited"] and abs(c["limited_w"] - 230) <= 1, c
    assert c["mode"] == "soc_control" and c["dispatch_kw"] == -0.2, c
    assert "begrensd" in coord.outputs["reason"] or "limited" in coord.outputs["reason"]

    # bedrijfsmodus uit: geen opdracht
    await hass.services.async_call("select", "select_option", {"entity_id": "select.vb_test_operating_mode", "option": "off"}, blocking=True)
    async_fire_time_changed(hass, datetime.now(timezone.utc) + timedelta(seconds=9))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert coord.control["mode"] == "none"
    assert await hass.config_entries.async_unload(entry.entry_id)


CTRL_ENT = {
    "dispatch_switch": "switch.alphaess_vitapower_dispatch",
    "dispatch_mode": "select.alphaess_vitapower_dispatch_mode",
    "dispatch_power": "number.alphaess_vitapower_dispatch_power",
    "dispatch_duration": "number.alphaess_vitapower_dispatch_duration",
    "dispatch_stop_soc": "number.alphaess_vitapower_dispatch_stop_at_soc",
    "dispatch_start_sensor": "sensor.alphaess_vitapower_dispatch_start",
    "dispatch_active_sensor": "sensor.alphaess_vitapower_dispatch_active_power",
    "dispatch_mode_sensor": "sensor.alphaess_vitapower_dispatch_mode",
}


def _fake_alphaess(hass: HomeAssistant) -> list:
    """Nagebootste AlphaESS-entiteiten: services passen de toestand aan en houden een logboek bij."""
    log: list = []
    hass.states.async_set(CTRL_ENT["dispatch_switch"], "off")
    hass.states.async_set(CTRL_ENT["dispatch_mode"], "Normal Mode (5)", {"options": ["State of Charge Control (2)", "Normal Mode (5)", "No Battery Charge (19)"]})
    hass.states.async_set(CTRL_ENT["dispatch_power"], "0.0")
    hass.states.async_set(CTRL_ENT["dispatch_duration"], "0.0")
    hass.states.async_set(CTRL_ENT["dispatch_stop_soc"], "35.0")
    hass.states.async_set(CTRL_ENT["dispatch_start_sensor"], "0")
    hass.states.async_set(CTRL_ENT["dispatch_active_sensor"], "0")
    hass.states.async_set(CTRL_ENT["dispatch_mode_sensor"], "0")

    def _regs():
        on = hass.states.get(CTRL_ENT["dispatch_switch"]).state == "on"
        hass.states.async_set(CTRL_ENT["dispatch_start_sensor"], "1" if on else "0")
        kw = float(hass.states.get(CTRL_ENT["dispatch_power"]).state)
        hass.states.async_set(CTRL_ENT["dispatch_active_sensor"], str(int(kw * 1000)) if on else "0")
        hass.states.async_set(CTRL_ENT["dispatch_mode_sensor"], "2" if on else "0")

    async def sw(call):
        log.append(("switch", call.service, None))
        hass.states.async_set(CTRL_ENT["dispatch_switch"], "on" if call.service == "turn_on" else "off")
        _regs()

    async def num(call):
        log.append(("number", call.data["entity_id"], call.data["value"]))
        hass.states.async_set(call.data["entity_id"], str(float(call.data["value"])))
        _regs()

    async def sel(call):
        log.append(("select", call.data["entity_id"], call.data["option"]))
        hass.states.async_set(call.data["entity_id"], call.data["option"], hass.states.get(call.data["entity_id"]).attributes)

    for s in ("turn_on", "turn_off"):
        hass.services.async_register("switch", s, sw)
    hass.services.async_register("number", "set_value", num)
    hass.services.async_register("select", "select_option", sel)
    return log


async def _tick(hass, seconds):
    async_fire_time_changed(hass, datetime.now(timezone.utc) + timedelta(seconds=seconds))
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_control(hass: HomeAssistant) -> None:
    """Sturen: modus 2 met vermogen, watchdog-looptijd, Dispatch uit bij eigen regeling, en stoppen bij ingrijpen."""
    _set_states(hass)
    entry = MockConfigEntry(domain=DOMAIN, data={**SENSORS, **BATT_ENT, **CTRL_ENT, **BATTERY}, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coord = hass.data[DOMAIN][entry.entry_id]
    # na de setup registreren, zodat de nagebootste services die van de echte platforms vervangen
    log = _fake_alphaess(hass)
    hass.services.async_register("persistent_notification", "create", lambda call: log.append(("notify", call.data["message"], None)))

    # handmatig laden -> modus 2, vermogen -2.5 kW (max 2.5 in deze test), stop 100%, looptijd 5, schakelaar aan
    coord.async_set_setting("strategy", "charge_now")
    coord.async_set_setting("operating_mode", "control")
    assert coord.settings["operating_mode"] == "control"
    await _tick(hass, 3)
    assert hass.states.get(CTRL_ENT["dispatch_switch"]).state == "on", log
    assert hass.states.get(CTRL_ENT["dispatch_mode"]).state == "State of Charge Control (2)"
    assert float(hass.states.get(CTRL_ENT["dispatch_power"]).state) == -2.5
    assert float(hass.states.get(CTRL_ENT["dispatch_stop_soc"]).state) == 100
    assert float(hass.states.get(CTRL_ENT["dispatch_duration"]).state) == 5
    assert ("switch", "turn_on", None) in log
    assert coord.controller.expected == "soc_control"

    # gevaarlijke modus van buitenaf -> stoppen, Dispatch uit, Advies, melding
    hass.states.async_set(CTRL_ENT["dispatch_mode_sensor"], "19")
    await _tick(hass, 6)
    assert coord.settings["operating_mode"] == "advice"
    assert hass.states.get(CTRL_ENT["dispatch_switch"]).state == "off"
    assert any(x[0] == "notify" for x in log), log

    # opnieuw sturen, nu 'Uit' als strategie -> engine idle -> modus 2 met 0 kW
    coord.async_set_setting("strategy", "off")
    coord.async_set_setting("operating_mode", "control")
    await _tick(hass, 9)
    assert hass.states.get(CTRL_ENT["dispatch_switch"]).state == "on"
    assert float(hass.states.get(CTRL_ENT["dispatch_power"]).state) == 0.0

    # iemand zet de Dispatch uit -> VBC vecht niet terug maar stopt met sturen
    coord.controller.last_write_ms -= 20_000
    hass.states.async_set(CTRL_ENT["dispatch_switch"], "off")
    await _tick(hass, 12)
    await _tick(hass, 15)
    assert coord.settings["operating_mode"] == "advice"
    assert hass.states.get(CTRL_ENT["dispatch_switch"]).state == "off"

    # Uit -> geen schrijfacties meer
    coord.async_set_setting("operating_mode", "off")
    n = len(log)
    await _tick(hass, 18)
    assert len(log) == n
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_control_requires_entities(hass: HomeAssistant) -> None:
    _set_states(hass)
    hass.services.async_register("persistent_notification", "create", lambda call: None)
    entry = MockConfigEntry(domain=DOMAIN, data={**SENSORS, **BATT_ENT, **BATTERY}, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coord = hass.data[DOMAIN][entry.entry_id]
    coord.async_set_setting("operating_mode", "control")
    assert coord.settings["operating_mode"] == "advice"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_ev_blocked_and_reset(hass: HomeAssistant) -> None:
    """Auto laadt en mag niet uit de batterij: geen eigen regeling maar modus 2 met huisverbruik zonder auto.
    Noodstop gebruikt Dispatch Reset."""
    _set_states(hass)
    ent = {**CTRL_ENT, "dispatch_reset": "button.alphaess_vitapower_dispatch_reset"}
    entry = MockConfigEntry(domain=DOMAIN, data={**SENSORS, **BATT_ENT, **ent, **BATTERY}, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coord = hass.data[DOMAIN][entry.entry_id]
    log = _fake_alphaess(hass)
    hass.states.async_set("button.alphaess_vitapower_dispatch_reset", "unknown")
    hass.services.async_register("button", "press", lambda call: log.append(("button", "press", None)))
    hass.services.async_register("persistent_notification", "create", lambda call: log.append(("notify", call.data["message"], None)))

    # huis 1200 W + auto 2 kW (afname 3200 W), Nul op de meter, EV-beleid 'nooit'
    hass.states.async_set("sensor.net_afname", "3200", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.laadpaal_vermogen", "2.0", {"unit_of_measurement": "kW"})
    coord.async_set_setting("strategy", "zero_meter")
    coord.async_set_setting("ev_policy", "never")
    coord.async_set_setting("operating_mode", "control")
    await _tick(hass, 3)
    c = coord.control
    assert c["ev_blocked"] and c["mode"] == "soc_control", c
    assert abs(c["dispatch_kw"] - 1.2) < 0.05, c                  # alleen het huis, niet de auto
    assert hass.states.get(CTRL_ENT["dispatch_switch"]).state == "on"

    # zonder auto: na de wachttijd terug naar de eigen regeling
    hass.states.async_set("sensor.laadpaal_vermogen", "0", {"unit_of_measurement": "kW"})
    hass.states.async_set("sensor.net_afname", "1200", {"unit_of_measurement": "W"})
    await _tick(hass, 6)
    assert coord.control["mode"] == "soc_control"               # nog binnen de wachttijd van 30 s
    coord.adapter_state.pending_since_ms -= 40_000             # de coördinator rekent met de echte klok
    await _tick(hass, 40)
    assert coord.control["mode"] == "native", coord.control
    assert hass.states.get(CTRL_ENT["dispatch_switch"]).state == "off"

    # noodstop: gevaarlijke modus actief terwijl de schakelaar uit staat -> Dispatch Reset
    coord.async_set_setting("ev_policy", "never")
    hass.states.async_set(CTRL_ENT["dispatch_start_sensor"], "1")
    hass.states.async_set(CTRL_ENT["dispatch_mode_sensor"], "19")
    await _tick(hass, 45)
    assert coord.settings["operating_mode"] == "advice"
    assert ("button", "press", None) in log, log
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_generate_dashboard_creates_dashboard(hass: HomeAssistant) -> None:
    """generate_dashboard maakt het dashboard direct aan in Home Assistant (storage-modus)."""
    from homeassistant.setup import async_setup_component
    from homeassistant.components.lovelace.const import LOVELACE_DATA

    assert await async_setup_component(hass, "lovelace", {})
    _set_states(hass)
    entry = MockConfigEntry(domain=DOMAIN, data={**SENSORS, **BATT_ENT, **BATTERY}, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    # nieuwe installatie: het dashboard is al vanzelf aangemaakt
    assert "vbc-dashboard" in hass.data[LOVELACE_DATA].dashboards
    assert hass.data[DOMAIN][entry.entry_id].dashboard_done
    res = await hass.services.async_call(DOMAIN, "generate_dashboard", {}, blocking=True, return_response=True)
    assert res["dashboard"]["created"], res["dashboard"]
    store = hass.data[LOVELACE_DATA].dashboards["vbc-dashboard"]
    cfg = await store.async_load(False)
    assert cfg["views"][0]["sections"]
    # nog een keer: bijwerken van het bestaande dashboard
    res = await hass.services.async_call(DOMAIN, "generate_dashboard", {}, blocking=True, return_response=True)
    assert res["dashboard"]["created"]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_floor_recover(hass: HomeAssistant) -> None:
    """SoC onder de ondergrens (rustverbruik / BMS-correctie): na 3 minuten direct bijladen tot ondergrens + 1%."""
    _set_states(hass)
    entry = MockConfigEntry(domain=DOMAIN, data={**SENSORS, **BATT_ENT, **BATTERY}, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coord = hass.data[DOMAIN][entry.entry_id]
    coord.async_set_setting("min_soc", 10.0)
    coord.async_set_setting("strategy", "zero_meter")     # planner laadt niet uit het net (klokonafhankelijk)
    soc_ent = "sensor.alphaess_vitapower_battery_state_of_charge"

    # 9,6%: onder de ondergrens, maar niet 1% eronder -> niets
    hass.states.async_set(soc_ent, "9.6", {"unit_of_measurement": "%"})
    await _tick(hass, 3)
    assert coord.floor_recover["below_since"] is None and not coord.floor_recover["active"]

    # 8%: drempel bereikt, maar pas na 3 minuten ingrijpen (een losse BMS-sprong telt niet)
    hass.states.async_set(soc_ent, "8.0", {"unit_of_measurement": "%"})
    await _tick(hass, 6)
    assert coord.floor_recover["below_since"] is not None and not coord.floor_recover["active"]
    coord.floor_recover["below_since"] -= 200_000          # de coördinator rekent met de echte klok
    await _tick(hass, 9)
    c = coord.control
    assert coord.floor_recover["active"], coord.floor_recover
    assert c["mode"] == "soc_control" and c["dispatch_kw"] == -1.0, (c, coord.outputs["reason"])
    assert "ondergrens" in coord.outputs["reason"] or "minimum" in coord.outputs["reason"]

    # 10,4%: nog doorladen (doel is 11%)
    hass.states.async_set(soc_ent, "10.4", {"unit_of_measurement": "%"})
    await _tick(hass, 12)
    assert coord.floor_recover["active"]
    # 11%: klaar
    hass.states.async_set(soc_ent, "11.0", {"unit_of_measurement": "%"})
    await _tick(hass, 15)
    assert not coord.floor_recover["active"]

    # strategie 'Uit': nooit bijladen
    coord.async_set_setting("strategy", "off")
    hass.states.async_set(soc_ent, "7.0", {"unit_of_measurement": "%"})
    coord.floor_recover["below_since"] = 0
    await _tick(hass, 18)
    assert not coord.floor_recover["active"]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_measured_flow_in_control(hass: HomeAssistant) -> None:
    """Met een echte batterij tonen stroomdiagram en historie altijd het gemeten batterij- en netvermogen."""
    _set_states(hass)
    entry = MockConfigEntry(domain=DOMAIN, data={**SENSORS, **BATT_ENT, **CTRL_ENT, **BATTERY}, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coord = hass.data[DOMAIN][entry.entry_id]
    _fake_alphaess(hass)
    hass.services.async_register("persistent_notification", "create", lambda call: None)
    coord.async_set_setting("strategy", "off")      # planner wil niets; de batterij laadt toch (bv. bijladen)
    hass.states.async_set("sensor.alphaess_vitapower_inverter_power_l1", "-1000", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.net_afname", "1454", {"unit_of_measurement": "W"})

    coord.settings["operating_mode"] = "advice"
    await _tick(hass, 3)
    assert coord.outputs["flow_source"] == "measured"
    assert coord.outputs["charge_w"] == 1000

    coord.settings["operating_mode"] = "control"
    coord._measured_flow(1454.0)
    o = coord.outputs
    assert o["flow_source"] == "measured"
    assert (o["charge_w"], o["discharge_w"], o["effective_import_w"], o["effective_export_w"]) == (1000, 0, 1454, 0)
    assert o["house_w"] == 454
    coord.batt["power_w"] = 800.0
    coord._measured_flow(-300.0)
    assert (o["charge_w"], o["discharge_w"], o["effective_import_w"], o["effective_export_w"]) == (0, 800, 0, 300)
    coord.settings["operating_mode"] = "off"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_power_clamp_and_write_error(hass: HomeAssistant) -> None:
    """Vermogen boven het bereik van Dispatch Power wordt begrensd; een schrijffout stopt het sturen niet."""
    _set_states(hass)
    entry = MockConfigEntry(domain=DOMAIN, data={**SENSORS, **BATT_ENT, **CTRL_ENT, **BATTERY}, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coord = hass.data[DOMAIN][entry.entry_id]
    log = _fake_alphaess(hass)
    notes: list = []
    hass.services.async_register("persistent_notification", "create", lambda call: notes.append(call.data["message"]))
    pw = CTRL_ENT["dispatch_power"]
    hass.states.async_set(pw, "0", {"min": -2.0, "max": 2.0})
    assert coord._max_kw() == 2.0                     # instelling 2.5, bereik 2.0
    coord.async_set_setting("strategy", "charge_now")
    coord.async_set_setting("operating_mode", "control")
    await _tick(hass, 3)
    assert float(hass.states.get(pw).state) == -2.0, log
    assert coord.controller.write_error is None

    # schrijffout op het vermogen: watchdog wordt wel ververst, sturen blijft aan, één melding
    async def _boom(call):
        raise ValueError("Value out of range")
    hass.services.async_register("number", "set_value", _boom)
    coord.controller.sent_kw = None
    coord.controller.last_refresh_ms = 0
    await _tick(hass, 6)
    await _tick(hass, 9)
    assert coord.controller.write_error and "range" in coord.controller.write_error
    coord.controller.last_write_ms -= 200_000
    coord.controller.last_check_ms = 0
    await _tick(hass, 12)
    assert coord.settings["operating_mode"] == "control"
    assert sum("niet aansturen" in n for n in notes) == 1, notes
    coord.settings["operating_mode"] = "off"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_revenue_follows_measurements(hass: HomeAssistant) -> None:
    """Met een echte batterij tellen geplande-maar-niet-uitgevoerde laadacties niet mee in de opbrengst."""
    _set_states(hass)
    entry = MockConfigEntry(domain=DOMAIN, data={**SENSORS, **BATT_ENT, **BATTERY}, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coord = hass.data[DOMAIN][entry.entry_id]
    coord.async_set_setting("strategy", "charge_now")     # planner wil laden, batterij staat stil (Advies)
    hass.states.async_set("sensor.alphaess_vitapower_inverter_power_l1", "0", {"unit_of_measurement": "W"})
    for i in range(10):
        await _tick(hass, 3 + 2 * i)
    o = coord.outputs
    assert abs(o["revenue_today"] - coord.real["today"]) < 1e-3
    assert abs(o["revenue_today"]) < 0.01
    assert o["avg_cost"] <= 0.5
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_plan_source_emhass(hass: HomeAssistant) -> None:
    """Planbron EMHASS: terugval met melding zonder plan, volgen zodra het plan vers is, planbron in de uitvoer."""
    import time as _t
    from datetime import datetime as _dt, timezone as _tz
    _set_states(hass)
    entry = MockConfigEntry(domain=DOMAIN, data={**SENSORS, **BATT_ENT, **BATTERY}, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coord = hass.data[DOMAIN][entry.entry_id]
    notes: list = []
    hass.services.async_register("persistent_notification", "create", lambda call: notes.append(call.data["message"]))
    coord.async_set_setting("strategy", "hybrid")
    coord.async_set_setting("plan_source", "emhass")
    await _tick(hass, 3)
    assert not coord.emhass["active"] and coord.emhass["reason"] == "unavailable"
    assert sum("EMHASS" in n for n in notes) == 1
    await _tick(hass, 5)
    assert sum("EMHASS" in n for n in notes) == 1          # één melding, niet elke tick

    q = int(_t.time() * 1000) // 900_000 * 900_000
    iso = lambda i: _dt.fromtimestamp((q + i * 900_000) / 1000, _tz.utc).isoformat()
    hass.states.async_set("sensor.p_batt_forecast", "-3000", {"battery_scheduled_power": [
        {"date": iso(i), "p_batt_forecast": "-3000.0"} for i in range(-1, 4)]})
    hass.states.async_set("sensor.p_grid_forecast", "3500", {"forecasts": [
        {"date": iso(i), "p_grid_forecast": "3500.0"} for i in range(-1, 4)]})
    await _tick(hass, 7)
    assert coord.emhass["active"]
    assert coord.outputs["plan_source"] == "emhass"
    assert "EMHASS" in coord.outputs["reason"] and coord.outputs["power_w"] > 0
    ent = [s for s in hass.states.async_all("sensor") if s.entity_id.endswith("active_plan_source") or s.entity_id.endswith("actieve_planbron")]
    assert ent and ent[0].state == "emhass", [s.entity_id for s in hass.states.async_all("sensor")][:5]
    assert any("weer actueel" in n or "current again" in n for n in notes)

    hass.states.async_set("sensor.p_batt_forecast", "unavailable")
    await _tick(hass, 9)
    assert not coord.emhass["active"] and coord.outputs["plan_source"] == "vbc"
    coord.async_set_setting("plan_source", "vbc")
    await _tick(hass, 11)
    assert not coord.emhass["active"]
    assert await hass.config_entries.async_unload(entry.entry_id)
