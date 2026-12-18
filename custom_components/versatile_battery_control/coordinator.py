"""Coördinator: verzamelt invoer uit Home Assistant en laat de rekenmodules draaien."""
from __future__ import annotations

import asyncio
import logging
import os
import time
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, State as HAState, callback
from homeassistant.helpers.event import async_call_later, async_track_state_change_event, async_track_time_change, async_track_time_interval
from homeassistant.helpers.storage import Store

from .archive_store import ArchiveStore
from .const import (
    FLOOR_CHARGE_W, FLOOR_TARGET_PCT, FLOOR_TRIGGER_PCT, FLOOR_TRIGGER_SECONDS,
    CONF_CAPACITY, CONF_DEPRECIATION, CONF_EV_ENERGY, CONF_EV_POWER, CONF_EXPORT_ENERGY, CONF_FEED_IN,
    CONF_FORECAST_REMAINING, CONF_FORECAST_TODAY, CONF_FORECAST_TOMORROW, CONF_GRID_EXPORT, CONF_GRID_IMPORT,
    CONF_IMPORT_ENERGY, CONF_MAX_POWER, CONF_NORDPOOL, CONF_PRICE, CONF_SOLAR_ENERGY, CONF_SOLAR_POWER,
    CONF_BATT_CHARGE_ENERGY, CONF_BATT_CUTOFF, CONF_BATT_DISCHARGE_ENERGY, CONF_BATT_POWER, CONF_BATT_POWER_INVERT,
    CONF_BATT_SOC, CONF_DISPATCH_MODE, CONF_DISPATCH_POWER, CONF_DISPATCH_SWITCH, CONF_PHASE_CURRENT, CONF_PHASE_VOLTAGE,
    DEFAULT_OPERATING_MODE, OPERATING_MODES, PHASE_STALE_SECONDS,
    DEFAULT_EV_POLICY, DEFAULT_STRATEGY, DOMAIN, PLAN_SOURCES, DEFAULT_PLAN_SOURCE,
    CONF_EMHASS_BATT, CONF_EMHASS_GRID, DEFAULT_EMHASS_BATT, DEFAULT_EMHASS_GRID, EMHASS_BATT_ATTR, EMHASS_GRID_ATTR, EV_POLICIES, LEGACY_OPTIONS, NUMBER_SETTINGS, PROFILE_KEYS, REPLAN_DELAY_SECONDS, REPLAN_KEYS, STRATEGIES, TICK_SECONDS,
)
from .logic import consumption_profile as cp
from .logic import forecast as fc
from .logic import zon_log
from .logic import archive as arch
from .controller import DispatchController
from .logic import adapter as ad
from .logic.messages import msg
from .logic import emhass as em
from .logic import limiter as lim
from .logic.engine import Block, Inputs, State as EngineState, engine_tick
from .logic.planner import AMS, Params, make_consumption_fn, parse_prices, plan_day
from .logic.simulation import SimBlock, SimInputs, simulate

_LOGGER = logging.getLogger(__name__)

STORE_VERSION = 1
UNAVAILABLE = ("unknown", "unavailable", "", None)


def _to_ms(v: Any) -> int | None:
    """Recorder-statistieken: start kan seconden (float) of milliseconden zijn."""
    if v is None:
        return None
    if isinstance(v, datetime):
        return int(v.timestamp() * 1000)
    v = float(v)
    return int(v * 1000) if v < 1e11 else int(v)


def _num(state: HAState | None, default: float | None = None) -> float | None:
    if state is None or state.state in UNAVAILABLE:
        return default
    try:
        return float(state.state)
    except ValueError:
        return default


def _power_w(state: HAState | None, default: float = 0.0) -> float:
    v = _num(state, None)
    if v is None:
        return default
    unit = state.attributes.get("unit_of_measurement")
    if unit == "kW":
        return v * 1000
    if unit == "MW":
        return v * 1_000_000
    return v


def _iso(v: Any) -> str:
    if isinstance(v, datetime):
        return v.isoformat()
    return str(v)


class VersatileBatteryCoordinator:
    """Keeps the state of the battery and publishes it to the entities."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.cfg: dict[str, Any] = {**entry.data, **entry.options}
        self.store: Store = Store(hass, STORE_VERSION, f"versatile_battery_control.{entry.entry_id}")

        # instellingen (entiteiten lezen en schrijven hier)
        self.settings: dict[str, Any] = {k: v[4] for k, v in NUMBER_SETTINGS.items()}
        self.settings["capacity"] = float(self.cfg.get(CONF_CAPACITY, self.settings["capacity"]))
        self.settings["max_power"] = float(self.cfg.get(CONF_MAX_POWER, self.settings["max_power"]))
        self.settings["depreciation"] = float(self.cfg.get(CONF_DEPRECIATION, self.settings["depreciation"]))
        self.settings["feed_in_discount"] = float(self.cfg.get(CONF_FEED_IN, self.settings["feed_in_discount"]))
        self.settings["strategy"] = DEFAULT_STRATEGY
        self.settings["ev_policy"] = DEFAULT_EV_POLICY
        self.settings["operating_mode"] = DEFAULT_OPERATING_MODE
        self.settings["plan_source"] = DEFAULT_PLAN_SOURCE

        # planbron EMHASS: vertaald plan, versheid en meldingen
        self.emhass: dict[str, Any] = {"cmds": {}, "sig": None, "updated_ms": None, "fresh": False, "reason": "",
                                       "active": False, "fallback_notified": False, "schedule": {}}
        self.schedule_vbc: dict[int, dict] = {}

        # echte batterij: laatste metingen, begrenzer en adapter
        self.batt: dict[str, Any] = {}
        self.control: dict[str, Any] = {}
        self.limiter_state = lim.LimiterState()
        self.adapter_state = ad.AdapterState()
        self.controller = DispatchController(hass, self.cfg)
        self.dashboard_done = False
        self.floor_recover = {"active": False, "below_since": None}
        self.store_bonus = 0.0     # €/kWh: zon eerder opslaan als morgen onbekend en donker is
        # gemeten opbrengst en gemiddelde inkoopprijs van de echte batterij
        self.real = {"today": 0.0, "total": 0.0, "day": None, "avgcost": None}

        # rekenstaat
        self.engine_state = EngineState()
        self.outputs: dict[str, Any] = {}
        self.schedule: dict[int, dict] = {}
        self.plan_info: dict[str, Any] = {}
        self.solar_raw: dict[int, float] = {}
        self.solar_corr: dict[int, float] = {}
        self.solar_sensor: dict[str, Any] = {}
        self.profile: list | None = None
        self.profile_info: dict[str, Any] = {}
        self.sim: dict[str, Any] = {}
        self.nowcast: dict[str, Any] = {}
        self.restored: dict[str, Any] = {}
        self.day: str | None = None

        # dagarchief + weergavekeuze (datum/tijd)
        self.archive = ArchiveStore(hass, entry.entry_id)
        self.acc: arch.QuarterAcc | None = None
        self._last_arch_ms = 0
        self.view_date: str | None = None      # None = vandaag volgen
        self.view_time: str | None = None      # None = huidig kwartier volgen (HH:MM)
        self._imported = False
        self._acc_src: str | None = None
        self._repaired = False
        self._write_err_notified: str | None = None
        self._day_cache: tuple | None = None
        self._arch_save_unsub: CALLBACK_TYPE | None = None

        self._listeners: list[CALLBACK_TYPE] = []
        self._unsubs: list[CALLBACK_TYPE] = []
        self._replan_unsub: CALLBACK_TYPE | None = None
        self._profile_unsub: CALLBACK_TYPE | None = None
        self._plan_lock = asyncio.Lock()
        self._tick_running = False
        self._last_tick_ms = 0.0
        self._save_unsub: CALLBACK_TYPE | None = None

    # ------------------------------------------------------------------ levenscyclus
    async def async_setup(self) -> None:
        data = await self.store.async_load() or {}
        for k, v in (data.get("settings") or {}).items():
            if k in self.settings:
                self.settings[k] = LEGACY_OPTIONS.get(v, v) if k in ("strategy", "ev_policy") else v
        if self.settings["strategy"] not in STRATEGIES:
            self.settings["strategy"] = DEFAULT_STRATEGY
        if self.settings["ev_policy"] not in EV_POLICIES:
            self.settings["ev_policy"] = DEFAULT_EV_POLICY
        if self.settings["operating_mode"] not in OPERATING_MODES:
            self.settings["operating_mode"] = DEFAULT_OPERATING_MODE
        if self.settings["plan_source"] not in PLAN_SOURCES:
            self.settings["plan_source"] = DEFAULT_PLAN_SOURCE
        self.restored = {"soc": data.get("soc"), "total": data.get("total"), "today": data.get("today"), "avgcost": data.get("avgcost")}
        self.day = data.get("day")
        # bestaande installaties (al opgeslagen gegevens zonder deze sleutel) krijgen geen extra dashboard
        self.dashboard_done = bool(data.get("dashboard_done", bool(data)))
        if isinstance(data.get("real"), dict):
            self.real.update({k: data["real"].get(k, self.real[k]) for k in self.real})
        if self.settings["operating_mode"] == "control" and self.controller.missing():
            self.settings["operating_mode"] = "advice"
        self.view_date = data.get("view_date")
        self.view_time = data.get("view_time")
        self._imported = data.get("imported") == 3
        self._repaired = data.get("repaired") == 1
        if data.get("acc"):
            try:
                self.acc = arch.QuarterAcc.from_dict(data["acc"])
                if not 0 <= self.acc.solar <= arch.SOLAR_MAX_W / 1000 * 0.25:
                    self.acc.solar = 0.0
            except (KeyError, TypeError):
                self.acc = None
        now_ms = int(time.time() * 1000)
        await self.archive.async_load_day(arch.day_of(now_ms))
        await self.archive.async_load_day(self.view_date or arch.day_of(now_ms))
        if data.get("profile"):
            self.profile = data["profile"]

    @callback
    def async_start(self) -> None:
        hass = self.hass
        self._unsubs.append(async_track_time_interval(hass, self._async_tick, timedelta(seconds=TICK_SECONDS)))
        self._unsubs.append(async_track_time_change(hass, self._async_quarter, minute=list(range(0, 60, 5)), second=0))
        self._unsubs.append(async_track_time_change(hass, self._async_hourly, minute=5, second=0))
        self._unsubs.append(async_track_time_change(hass, self._async_log_forecast, hour=6, minute=0, second=0))
        self._unsubs.append(async_track_time_change(hass, self._async_log_actual, hour=0, minute=5, second=0))
        self._unsubs.append(async_track_time_change(hass, self._async_purge_archive, hour=3, minute=10, second=0))
        self._unsubs.append(async_track_state_change_event(hass, [self.cfg[CONF_NORDPOOL]], self._async_prices_changed))
        self.entry.async_create_background_task(hass, self._async_initial(), "versatile_battery_control_initial")

    async def _async_initial(self) -> None:
        await self.async_refresh_profile()
        await self.async_replan()
        if not self._imported:
            await self.async_import_history(10)
        if not self._repaired and self.cfg.get(CONF_BATT_POWER):
            await self.async_repair_history(10)

    async def async_shutdown(self) -> None:
        if self.settings["operating_mode"] == "control":
            await self.controller.release()
        for u in self._unsubs:
            u()
        self._unsubs.clear()
        for u in (self._replan_unsub, self._profile_unsub, self._save_unsub):
            if u:
                u()
        if self._arch_save_unsub:
            self._arch_save_unsub()
        await self.store.async_save(self._data_to_save())
        await self.archive.async_save()

    # ------------------------------------------------------------------ pub/sub naar entiteiten
    @callback
    def async_add_listener(self, update: CALLBACK_TYPE) -> CALLBACK_TYPE:
        self._listeners.append(update)

        def _remove() -> None:
            if update in self._listeners:
                self._listeners.remove(update)

        return _remove

    @callback
    def _notify(self) -> None:
        for cb in list(self._listeners):
            cb()

    # ------------------------------------------------------------------ instellingen
    @callback
    def async_set_setting(self, key: str, value: Any) -> None:
        if self.settings.get(key) == value:
            return
        if key == "operating_mode" and value == "control" and self.controller.missing():
            self._notify_user("Sturen kan niet: vul eerst in de opties van VBC de Dispatch-entiteiten in "
                              f"({', '.join(self.controller.missing())}).")
            self._notify()
            return
        if key == "operating_mode" and value != "control" and self.settings.get(key) == "control":
            self.hass.async_create_task(self.controller.release())
        self.settings[key] = value
        self._request_save(5, urgent=True)
        self._notify()
        if key in REPLAN_KEYS:
            self._schedule_replan()
        if key in PROFILE_KEYS:
            self._schedule_profile()

    @callback
    def _schedule_replan(self) -> None:
        if self._replan_unsub:
            self._replan_unsub()
        self._replan_unsub = async_call_later(self.hass, REPLAN_DELAY_SECONDS, self._async_replan_cb)

    @callback
    def _schedule_profile(self) -> None:
        if self._profile_unsub:
            self._profile_unsub()
        self._profile_unsub = async_call_later(self.hass, REPLAN_DELAY_SECONDS, self._async_profile_cb)

    async def _async_replan_cb(self, _now: datetime) -> None:
        self._replan_unsub = None
        await self.async_replan()

    async def _async_profile_cb(self, _now: datetime) -> None:
        self._profile_unsub = None
        await self.async_refresh_profile()
        await self.async_replan()

    @callback
    def _request_save(self, delay: float = 60, urgent: bool = False) -> None:
        """Opslaan met vertraging; een lopende timer wordt niet steeds opgeschoven (anders schrijft de 2-s tick nooit weg)."""
        if self._save_unsub is not None:
            if not urgent:
                return
            self._save_unsub()
        self._save_unsub = async_call_later(self.hass, delay, self._async_do_save)

    async def _async_do_save(self, _now: datetime) -> None:
        self._save_unsub = None
        await self.store.async_save(self._data_to_save())

    def _data_to_save(self) -> dict[str, Any]:
        st = self.engine_state
        return {
            "settings": self.settings,
            "soc": st.soc if st.soc is not None else self.restored.get("soc"),
            "total": st.total if st.total is not None else self.restored.get("total"),
            "today": st.today if st.today is not None else self.restored.get("today"),
            "avgcost": st.avgcost if st.avgcost is not None else self.restored.get("avgcost"),
            "day": self.day,
            "profile": self.profile,
            "view_date": self.view_date,
            "view_time": self.view_time,
            "imported": 3 if self._imported else 0,
            "repaired": 1 if self._repaired else 0,
            "acc": self.acc.to_dict() if self.acc else None,
            "real": self.real,
            "dashboard_done": self.dashboard_done,
        }

    # ------------------------------------------------------------------ invoer lezen
    def _state(self, key: str) -> HAState | None:
        eid = self.cfg.get(key)
        return self.hass.states.get(eid) if eid else None

    def _nordpool_raw(self) -> tuple[list[dict], bool]:
        st = self._state(CONF_NORDPOOL)
        if st is None:
            return [], False
        a = st.attributes
        valid = bool(a.get("tomorrow_valid"))
        today = [{"start": _iso(h["start"]), "end": _iso(h["end"]), "value": h.get("value")} for h in (a.get("raw_today") or [])]
        tomorrow = [{"start": _iso(h["start"]), "end": _iso(h["end"]), "value": h.get("value")} for h in (a.get("raw_tomorrow") or [])] if valid else []
        return today + tomorrow, valid

    def _blocks(self) -> list[Block]:
        raw, _ = self._nordpool_raw()
        out = []
        for h in raw:
            try:
                s = datetime.fromisoformat(h["start"])
                e = datetime.fromisoformat(h["end"])
            except ValueError:
                continue
            dur = (e - s).total_seconds() / 3600
            out.append(Block(key=int(round(s.timestamp() * 1000)), start_iso=s.astimezone(AMS).isoformat(),
                             price=None if h["value"] is None else float(h["value"]), dur_h=dur if dur > 0 else 0.25))
        return out

    def _current_price(self) -> float:
        st = self._state(CONF_PRICE) or self._state(CONF_NORDPOOL)
        return _num(st, 0.0) or 0.0

    def _solar_factor(self) -> float:
        return fc.solar_factor(self.settings["solar_certainty"])

    def _wear_per_kwh(self) -> float:
        cap = max(1.0, min(100.0, self.settings["capacity"]))
        return max(0.0, self.settings["depreciation"] / 100) / cap

    # ------------------------------------------------------------------ echte batterij lezen
    def _read_battery(self, now_ms: int) -> dict[str, Any]:
        """SoC (%), AC-vermogen (W, > 0 = ontladen), cutoff (%) en de fasestroom. Bij een ontbrekende waarde
        blijft de laatst bekende SoC staan; het vermogen telt dan als 0."""
        b = self.batt
        pct = _num(self._state(CONF_BATT_SOC))
        if pct is not None and 0 <= pct <= 100:
            b["soc_pct"], b["soc_ms"] = pct, now_ms
        b["available"] = pct is not None
        pw = self._state(CONF_BATT_POWER)
        w = _power_w(pw, float("nan"))
        if w != w:  # nan
            w, b["power_ok"] = 0.0, False
        else:
            b["power_ok"] = True
        b["power_w"] = -w if self.cfg.get(CONF_BATT_POWER_INVERT) else w
        cut = _num(self._state(CONF_BATT_CUTOFF))
        if cut is not None and 0 <= cut <= 100:
            b["cutoff_pct"] = cut
        ph = self._state(CONF_PHASE_CURRENT)
        b["phase_a"] = _num(ph)
        seen = getattr(ph, "last_reported", None) or getattr(ph, "last_updated", None) if ph is not None else None
        b["phase_age_s"] = (now_ms / 1000 - seen.timestamp()) if seen else None
        b["phase_v"] = _num(self._state(CONF_PHASE_VOLTAGE))
        sw = self._state(CONF_DISPATCH_SWITCH)
        md = self._state(CONF_DISPATCH_MODE)
        pwr = self._state(CONF_DISPATCH_POWER)
        b["dispatch_on"] = None if sw is None else sw.state == "on"
        b["dispatch_mode"] = None if md is None else md.state
        b["dispatch_kw"] = _num(pwr)
        return b

    def _store_bonus(self, tomorrow_valid: bool, profile_fn, now_ms: int) -> float:
        """Zolang de prijzen van morgen onbekend zijn en de zon morgen het verwachte huisverbruik niet dekt,
        slaat VBC zon-overschot ook op als terugleveren nu tot de minimale winst per kWh beter lijkt."""
        if tomorrow_valid:
            self._bonus_reason = "prijzen morgen bekend"
            return 0.0
        solar = _num(self._state(CONF_FORECAST_TOMORROW))
        if solar is None:
            return 0.0
        solar *= self._solar_factor()
        d0 = datetime.fromtimestamp(now_ms / 1000, AMS).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        start = int(d0.timestamp() * 1000)
        house = sum(profile_fn(start + h * 3_600_000) for h in range(24)) / 1000
        self._bonus_reason = f"morgen zon {solar:.1f} kWh, huis {house:.1f} kWh"
        return float(self.settings["min_margin"]) if solar < house else 0.0

    def _floor_pct(self) -> float:
        """Effectieve ondergrens: de hoogste van de eigen minimum-SoC en de ontlaad-cutoff van de batterij."""
        return max(float(self.settings["min_soc"]), float(self.batt.get("cutoff_pct") or 0.0))

    def _max_kw(self) -> float:
        """Maximaal vermogen voor plan en sturing: de instelling, maar nooit meer dan Dispatch Power toestaat
        (bij AlphaESS bepaald door Inverter AC Limit). Zonder sturing-entiteit: alleen de instelling."""
        m = float(self.settings["max_power"])
        if self.cfg.get(CONF_DISPATCH_POWER):
            lo, hi = self.controller._power_range()
            if hi < 1e8:
                m = min(m, hi, -lo)
        return max(0.1, m)

    def _soc_kwh(self) -> float:
        pct = self.batt.get("soc_pct")
        if pct is not None:
            return self.settings["capacity"] * pct / 100
        st = self.engine_state
        return st.soc if st.soc is not None else (self.restored.get("soc") or 0.0)

    # ------------------------------------------------------------------ 2-seconden tick (engine)
    async def _async_tick(self, _now: datetime) -> None:
        if self._tick_running:
            return
        self._tick_running = True
        try:
            now_ms = int(time.time() * 1000)
            today = fc.day_of(now_ms)
            st = self.engine_state
            if self.day is not None and self.day != today:
                st.today = 0.0          # dagwissel: dagopbrengst terug op 0
            self.day = today
            r = self.restored
            b = self._read_battery(now_ms)
            st.soc = self._soc_kwh()             # altijd rekenen vanaf de gemeten SoC
            meas_net = _power_w(self._state(CONF_GRID_IMPORT)) - _power_w(self._state(CONF_GRID_EXPORT))
            net = meas_net + b["power_w"]        # netvermogen zónder de echte batterij
            real = self._real_battery()
            if real:
                self._real_sync(st, now_ms)      # opbrengst en inkoopprijs volgen de metingen, niet de simulatie
            self._emhass_tick(now_ms)
            inp = Inputs(
                now_ms=now_ms,
                strategy=self.settings["strategy"],
                ev_policy=self.settings["ev_policy"],
                lang="nl" if str(self.hass.config.language).lower().startswith("nl") else "en",
                price=self._current_price(),
                feed_in_discount=self.settings["feed_in_discount"],
                max_margin=self.settings["max_margin"],
                grid_import_w=max(0.0, net),
                grid_export_w=max(0.0, -net),
                wallconnector_kw=_power_w(self._state(CONF_EV_POWER)) / 1000,
                solar_w=_power_w(self._state(CONF_SOLAR_POWER), float("nan")),
                solar_remaining_today_kwh=_num(self._state(CONF_FORECAST_REMAINING)),
                base_load_fallback_w=self.profile_info.get("fallback_w", 400.0),
                profile=self.profile,
                cap_kwh=self.settings["capacity"],
                min_soc_pct=self._floor_pct(),
                max_kw=self._max_kw(),
                depreciation_per_cycle=self.settings["depreciation"] / 100,
                ha_soc=st.soc if st.soc is not None else (r.get("soc") or 0.0),
                ha_total=st.total if st.total is not None else (r.get("total") or 0.0),
                ha_today=st.today if st.today is not None else (r.get("today") or 0.0),
                ha_avgcost=st.avgcost if st.avgcost is not None else (r.get("avgcost") or 0.0),
                blocks=self._blocks(),
                schedule=self.schedule,
                emhass=em.current(self.emhass["cmds"], now_ms) if self.emhass["active"] else None,
                solar_map=self.solar_corr,
                solar_factor=self._solar_factor(),
                rte=self.settings["rte"] / 100,
                store_bonus=self.store_bonus,
            )
            self.outputs = await self.hass.async_add_executor_job(engine_tick, inp, st)
            self.outputs["plan_source"] = "emhass" if self.emhass["active"] else "vbc"
            self._real_revenue_tick(now_ms, meas_net, net)
            if real:
                self._real_sync(st, now_ms)
                self.outputs.update(revenue_today=round(self.real["today"], 3),
                                    revenue_total=round(self.real["total"], 3),
                                    avg_cost=round(st.avgcost or 0.0, 3))
            self._control_tick(now_ms, meas_net)
            await self._archive_tick(now_ms, inp)
            self._notify()
            self._request_save()
        except Exception:  # noqa: BLE001 - de tick moet nooit stoppen
            _LOGGER.exception("Fout in engine-tick")
        finally:
            self._tick_running = False

    @callback
    # ------------------------------------------------------------------ planbron EMHASS
    def _emhass_read(self) -> tuple[dict[int, dict], int | None, bool]:
        """Lees en vertaal het EMHASS-plan (alleen opnieuw als de sensoren of de drempel veranderd zijn)."""
        bid = self.cfg.get(CONF_EMHASS_BATT) or DEFAULT_EMHASS_BATT
        gid = self.cfg.get(CONF_EMHASS_GRID) or DEFAULT_EMHASS_GRID
        sb, sg = self.hass.states.get(bid), self.hass.states.get(gid)
        ok = sb is not None and sb.state not in ("unknown", "unavailable") and \
            sg is not None and sg.state not in ("unknown", "unavailable")
        if not ok:
            return {}, None, False
        thr = float(self.settings["emhass_threshold"])
        sig = (sb.last_updated, sg.last_updated, thr)
        if sig != self.emhass["sig"]:
            batt = em.parse_forecast(sb.attributes.get(EMHASS_BATT_ATTR[0]), EMHASS_BATT_ATTR[1])
            grid = em.parse_forecast(sg.attributes.get(EMHASS_GRID_ATTR[0]), EMHASS_GRID_ATTR[1])
            cmds = em.translate(batt, grid, thr)
            self.emhass.update(sig=sig, cmds=cmds, schedule=em.to_schedule(cmds),
                               updated_ms=int(min(sb.last_updated, sg.last_updated).timestamp() * 1000))
        return self.emhass["cmds"], self.emhass["updated_ms"], True

    def _emhass_tick(self, now_ms: int) -> None:
        """Bepaal de actieve planbron: EMHASS als die gekozen is en het plan vers is, anders VBC (met melding)."""
        e = self.emhass
        chosen = self.settings["plan_source"] == "emhass"
        if not chosen:
            if e["active"]:
                e["active"] = False
                self.schedule = self.schedule_vbc
                self._schedule_replan()
            e.update(fresh=False, reason="", fallback_notified=False)
            return
        cmds, upd, avail = self._emhass_read()
        fresh, reason = em.status(cmds, upd, now_ms, avail)
        e.update(fresh=fresh, reason=reason)
        nl = str(self.hass.config.language).lower().startswith("nl")
        if fresh and not e["active"]:
            e["active"] = True
            self.schedule = e["schedule"]
            if e["fallback_notified"]:
                self._notify_user("EMHASS-plan is weer actueel: VBC volgt weer het EMHASS-plan." if nl
                                  else "EMHASS plan is current again: VBC follows the EMHASS plan again.")
            e["fallback_notified"] = False
            self._schedule_replan()
        elif fresh:
            self.schedule = e["schedule"]
        elif not fresh:
            was = e["active"]
            e["active"] = False
            self.schedule = self.schedule_vbc
            if not e["fallback_notified"]:
                why = {"unavailable": "de EMHASS-sensoren zijn niet beschikbaar" if nl else "the EMHASS sensors are unavailable",
                       "stale": "het EMHASS-plan is ouder dan 30 minuten" if nl else "the EMHASS plan is older than 30 minutes",
                       "no_current_quarter": "het EMHASS-plan bevat het huidige kwartier niet" if nl
                       else "the EMHASS plan does not contain the current quarter"}.get(reason, reason)
                self._notify_user((f"Planbron EMHASS: {why}. VBC valt terug op zijn eigen planning en gaat automatisch "
                                   "terug naar EMHASS zodra het plan weer vers is.") if nl else
                                  (f"Plan source EMHASS: {why}. VBC falls back to its own planning and returns to "
                                   "EMHASS automatically once the plan is current again."))
                e["fallback_notified"] = True
            if was:
                self._schedule_replan()

    def emhass_status(self) -> dict[str, Any]:
        e, now_ms = self.emhass, int(time.time() * 1000)
        cur = em.current(e["cmds"], now_ms) if e["cmds"] else None
        return {
            "chosen": self.settings["plan_source"], "active": "emhass" if e["active"] else "vbc",
            "emhass_fresh": e["fresh"], "fallback_reason": e["reason"] or None,
            "emhass_age_min": round((now_ms - e["updated_ms"]) / 60000, 1) if e["updated_ms"] else None,
            "emhass_now": cur,
        }

    def _notify_user(self, text: str) -> None:
        self.hass.async_create_task(self.hass.services.async_call(
            "persistent_notification", "create",
            {"title": "Versatile Battery Control", "message": text, "notification_id": f"{DOMAIN}_{self.entry.entry_id}"}))

    def _real_battery(self) -> bool:
        return bool(self.cfg.get(CONF_BATT_POWER)) and bool(self.batt.get("power_ok"))

    def _real_sync(self, st, now_ms: int) -> None:
        """Met een echte batterij volgen de opbrengsttellers en de gemiddelde inkoopprijs de metingen. De engine
        rekent per tick met een aangenomen laad-/ontlaadvermogen; omdat de SoC elke tick weer de gemeten SoC is, zou
        zijn eigen opbrengst geplande-maar-niet-uitgevoerde laadacties toch meetellen."""
        day = arch.day_of(now_ms)
        if self.real.get("day") != day:
            self.real["day"], self.real["today"] = day, 0.0
        if self.real.get("avgcost") is None:
            self.real["avgcost"] = min(float(st.avgcost or 0.0), self._current_price())
        st.today, st.total, st.avgcost = self.real["today"], self.real["total"], self.real["avgcost"]

    def _real_revenue_tick(self, now_ms: int, meas_net: float, net_without: float) -> None:
        """Gemeten opbrengst van de echte batterij: kosten zonder batterij min kosten met batterij.
        Eigen verbruik wordt zo vanzelf tegen de importprijs van dat moment gewaardeerd."""
        last = getattr(self, "_real_last_ms", None)
        self._real_last_ms = now_ms
        if last is None or not self.batt.get("power_ok"):
            return
        dt_h = min(max(0.0, (now_ms - last) / 3_600_000), 10 / 3600)   # gaten > 10 s niet meetellen
        price = self._current_price()
        exp_price = price - self.settings["feed_in_discount"]
        cost = lambda n: (price * max(0.0, n) - exp_price * max(0.0, -n)) / 1000 * dt_h
        delta = cost(net_without) - cost(meas_net)
        day = arch.day_of(now_ms)
        if self.real.get("day") != day:
            self.real["day"], self.real["today"] = day, 0.0
        self.real["today"] += delta
        self.real["total"] += delta
        # gemiddelde inkoopprijs per bruikbare kWh, uit het gemeten laden (net: importprijs, zon: terugleverprijs)
        avg = self.real.get("avgcost")
        if avg is not None:
            floor_kwh = self.settings["capacity"] * self._floor_pct() / 100
            usable = max(0.0, self._soc_kwh() - floor_kwh)
            p = float(self.batt.get("power_w") or 0.0)
            if p < -30:
                e = -p / 1000 * dt_h
                stored = e * math.sqrt(self.settings["rte"] / 100)
                pc = price if meas_net > 0 else exp_price
                self.real["avgcost"] = (usable * avg + e * pc) / max(usable + stored, 1e-6)
            elif usable <= 0.0001:
                self.real["avgcost"] = 0.0

    def _floor_recover_tick(self, now_ms: int) -> None:
        """Is de SoC (door rustverbruik of een BMS-correctie) onder de ondergrens gezakt, dan direct bijladen,
        ongeacht de prijs. Pas na FLOOR_TRIGGER_SECONDS onder de drempel, zodat een losse SoC-sprong niets doet;
        stoppen bij ondergrens + FLOOR_TARGET_PCT, zodat het niet steeds opnieuw begint."""
        fr, out = self.floor_recover, self.outputs
        soc = self.batt.get("soc_pct")
        floor = self._floor_pct()
        target = floor + FLOOR_TARGET_PCT
        allowed = self.settings["strategy"] not in ("off", "discharge_now") and floor > 0
        if soc is None or not allowed:
            fr.update(active=False, below_since=None)
            return
        if fr["active"]:
            if soc >= target:
                fr.update(active=False, below_since=None)
        elif soc <= floor - FLOOR_TRIGGER_PCT:
            if fr["below_since"] is None:
                fr["below_since"] = now_ms
            if (now_ms - fr["below_since"]) / 1000 >= FLOOR_TRIGGER_SECONDS:
                fr["active"] = True
        else:
            fr["below_since"] = None
        if not fr["active"]:
            return
        w = min(FLOOR_CHARGE_W, self._max_kw() * 1000)
        if float(out.get("power_w") or 0) < w:
            lang = "nl" if str(self.hass.config.language).lower().startswith("nl") else "en"
            out["power_w"] = w
            out["reason"] = msg(lang, "floor_recover", w=int(w), soc=f"{soc:g}", floor=f"{floor:g}", target=f"{target:g}")

    def _measured_flow(self, meas_net: float) -> None:
        """Met een echte batterij tonen de stroomsensoren (laden/ontladen, effectieve afname/teruglevering) en de historie
        altijd wat er echt gebeurt: gemeten batterijvermogen en gemeten netvermogen, in elke bedrijfsmodus. Wat de
        planner wil, staat in het plan, het schema en de reden. Zonder (werkend) batterijvermogen: de plannerwaarden."""
        out, b = self.outputs, self.batt
        if not self.cfg.get(CONF_BATT_POWER) or not b.get("power_ok"):
            out["flow_source"] = "plan"
            return
        p = float(b.get("power_w") or 0.0)          # positief = ontladen
        out["charge_w"] = round(max(0.0, -p))
        out["discharge_w"] = round(max(0.0, p))
        out["effective_import_w"] = round(max(0.0, meas_net))
        out["effective_export_w"] = round(max(0.0, -meas_net))
        out["flow_source"] = "measured"

    def _control_tick(self, now_ms: int, meas_net: float) -> None:
        """Begrenzer en adapter na de engine. In v0.1 wordt er alleen geadviseerd, nooit geschreven."""
        b, out = self.batt, self.outputs
        self._floor_recover_tick(now_ms)
        desired = float(out.get("power_w") or 0)
        has_phase = bool(self.cfg.get(CONF_PHASE_CURRENT))
        age = b.get("phase_age_s")
        stale = has_phase and (b.get("phase_a") is None or age is None or age > PHASE_STALE_SECONDS)
        lr = lim.limit(desired, b.get("phase_a"), b.get("phase_v"), b.get("power_w", 0.0), meas_net,
                       self.settings["phase_max_current"], self.settings["phase_margin"], stale, now_ms,
                       self.limiter_state, enabled=has_phase)
        category = ad.classify(out.get("reason") or "")
        cmd = ad.decide(category, lr["power_w"], lr["limited"], self.settings["operating_mode"], b.get("soc_pct"),
                        self._floor_pct(), now_ms, self.adapter_state, ev_blocked=bool(out.get("ev_blocked")))
        mode_now = self.settings["operating_mode"]
        if mode_now == "control":
            problem = self.controller.check(now_ms)
            if problem:
                _LOGGER.warning("VBC stopt met sturen: %s", problem)
                self.settings["operating_mode"] = "advice"
                self._request_save(2, urgent=True)
                self.hass.async_create_task(self.controller.release(emergency=True))
                self._notify_user(f"VBC is gestopt met sturen en staat nu op Advies. Reden: {problem}. "
                                  "De batterij werkt weer op zijn eigen regeling.")
            else:
                self.hass.async_create_task(self.controller.apply(cmd, now_ms))
                err = self.controller.write_error
                if err and err != self._write_err_notified:
                    self._notify_user(f"VBC kon de batterij niet aansturen zoals gepland: {err}. VBC blijft sturen en "
                                      "probeert het opnieuw; controleer de instellingen (bijv. Maximaal vermogen en "
                                      "Inverter AC Limit van de AlphaESS-integratie).")
                self._write_err_notified = err
        self._measured_flow(meas_net)
        nl = str(self.hass.config.language).lower().startswith("nl")
        if cmd["mode"] == ad.NONE:
            text = "Uit" if nl else "Off"
        elif cmd["mode"] == ad.NATIVE:
            text = "Dispatch uit (eigen regeling batterij)" if nl else "Dispatch off (battery's own control)"
        else:
            kw = cmd["dispatch_kw"]
            text = (f"SoC-control {kw:+.1f} kW" + (f", stop {cmd['stop_soc']}%" if cmd["stop_soc"] is not None else "")).replace(".", "," if nl else ".")
        limit_txt = ""
        if lr["reason"] == "phase":
            limit_txt = (f"begrensd door fasestroom ({lr['limit_a']:g} A)" if nl else f"limited by phase current ({lr['limit_a']:g} A)")
        elif lr["reason"] == "stale":
            limit_txt = ("fasemeting te oud: vermogen 0" if nl else "phase measurement stale: power 0")
        if limit_txt:
            out["reason"] = f"{out.get('reason') or ''} — {limit_txt}"[:255]
        self.control = {
            "command": text, "mode": cmd["mode"], "dispatch_kw": cmd["dispatch_kw"], "stop_soc": cmd["stop_soc"],
            "category": category, "desired_w": round(desired), "limited_w": round(lr["power_w"]),
            "limited": lr["limited"], "limit_reason": lr["reason"], "limit_a": lr["limit_a"], "base_a": lr["base_a"],
            "window_w": [lr["lo_w"], lr["hi_w"]], "writes_per_hour": cmd["writes_per_hour"],
            "floor_pct": self._floor_pct(), "operating_mode": self.settings["operating_mode"],
            "store_diag": out.get("store_diag"), "ev_blocked": bool(out.get("ev_blocked")),
            "controller": self.controller.status, "writes_total": self.controller.writes,
            "battery": {k: b.get(k) for k in ("soc_pct", "power_w", "cutoff_pct", "phase_a", "phase_age_s",
                                              "dispatch_on", "dispatch_mode", "dispatch_kw")},
        }

    # ------------------------------------------------------------------ dagarchief
    def _plan_char(self, key: int) -> str:
        a = (self.schedule.get(key) or {}).get("action")
        return {"laden": "L", "ontladen": "O"}.get(a, "I")

    def _soc_plan_at(self, key: int) -> float | None:
        best = None
        for t, v in self.sim.get("soc_reeks") or []:
            if abs(t - key) <= 450000 and (best is None or abs(t - key) < abs(best[0] - key)):
                best = (t, v)
        return best[1] if best else None

    async def _archive_tick(self, now_ms: int, inp: Inputs) -> None:
        key = arch.quarter_start(now_ms)
        if self.acc is not None and self.acc.key != key:
            await self._finalize_acc()
        if self.acc is None:
            self.acc = arch.QuarterAcc(key, inp.price, self._plan_char(key), self._soc_plan_at(key))
            self._last_arch_ms = 0
        dt = (now_ms - self._last_arch_ms) / 1000 if self._last_arch_ms else 0.0
        self._last_arch_ms = now_ms
        solar = inp.solar_w if inp.solar_w == inp.solar_w else None
        out = self.outputs
        src = out.get("flow_source", "plan")
        if src == "measured":                      # gemeten opbrengst van de echte batterij in de historie
            out = {**out, "revenue_total": self.real["total"]}
        if src != self._acc_src:
            self.acc.last_total = None             # andere opbrengstbron: geen sprong in het kwartier
            self._acc_src = src
        self.acc.add(dt, out, solar, inp.wallconnector_kw * 1000)

    async def _finalize_acc(self) -> None:
        acc, self.acc = self.acc, None
        if acc is None or acc.seconds < 60:
            return
        await self.archive.async_add_rows([acc.to_row()], overwrite=True)
        if self._arch_save_unsub is None:
            self._arch_save_unsub = async_call_later(self.hass, 30, self._async_save_archive)

    async def _async_save_archive(self, _now: datetime) -> None:
        self._arch_save_unsub = None
        await self.archive.async_save()

    async def _async_purge_archive(self, _now: datetime) -> None:
        await self.archive.async_purge()
        await self.archive.async_save()

    # ------------------------------------------------------------------ weergave: gekozen dag en tijdstip
    def view_day(self) -> str:
        return self.view_date or arch.day_of(time.time() * 1000)

    def view_hhmm(self) -> str:
        if self.view_time:
            return self.view_time
        return datetime.now(AMS).strftime("%H:%M")

    async def async_set_view_date(self, day: str | None) -> None:
        if day == arch.day_of(time.time() * 1000):
            day = None
        if day:
            await self.archive.async_load_day(day)
        self.view_date = day
        self._request_save(5, urgent=True)
        self._notify()

    @callback
    def async_set_view_time(self, hhmm: str | None) -> None:
        self.view_time = hhmm
        self._request_save(5, urgent=True)
        self._notify()

    def day_view_data(self) -> dict:
        day = self.view_day()
        sig = (day, self.archive.version)
        if self._day_cache is None or self._day_cache[0] != sig:
            self._day_cache = (sig, arch.day_view(self.archive.rows_for_day(day), day))
        return self._day_cache[1]

    def moment_data(self) -> dict:
        day, hhmm = self.view_day(), self.view_hhmm()
        row = arch.moment_row(self.archive.rows_for_day(day), day, hhmm)
        if row is None and self.acc is not None and day == arch.day_of(self.acc.key):
            live = self.acc.to_row()
            if arch.moment_row([live], day, hhmm):
                row = live
        out: dict = {"datum": day, "tijd": hhmm, "gevonden": row is not None}
        if row is not None:
            g = {c: arch.val(row, c) for c in arch.COLS}
            q = 0.25
            out.update({
                "kwartier_start": datetime.fromtimestamp(g["t"] / 1000, AMS).strftime("%H:%M"),
                "prijs": g["price"], "plan_actie": g["plan"], "soort": g["kind"], "soc": g["soc"], "soc_plan": g["soc_plan"],
                "reden": g["reason"], "huis_kwh": g["house"], "auto_kwh": g["ev"],
                "huis_excl_auto_kwh": None if g["ev"] is None else round((g["house"] or 0) - g["ev"], 4), "zon_kwh": g["solar"], "geladen_kwh": g["charge"],
                "ontladen_kwh": g["discharge"], "afname_kwh": g["imp"], "terug_kwh": g["exp"], "opbrengst": g["rev"],
                "vermogen_w": round(((g["charge"] or 0) - (g["discharge"] or 0)) / q * 1000),
            })
        return out

    # ------------------------------------------------------------------ historie uit de recorder inladen
    def _own_entity(self, key: str) -> str | None:
        from homeassistant.helpers import entity_registry as er
        return er.async_get(self.hass).async_get_entity_id("sensor", DOMAIN, f"{self.entry.entry_id}_{key}")

    async def async_import_history(self, days: int = 10) -> int:
        """Vul het archief met kwartieren uit de recorder-historie (bestaande kwartieren blijven staan)."""
        from homeassistant.components.recorder import get_instance
        from homeassistant.components.recorder.history import get_significant_states

        days = max(1, min(int(days), 60))
        num_map = {"charge_power": "charge_w", "discharge_power": "discharge_w", "house_consumption": "house_w",
                   "effective_import": "imp_w", "effective_export": "exp_w", "soc": "soc", "revenue_total": "rev_total"}
        ids: dict[str, str] = {}
        for key, name in num_map.items():
            eid = self._own_entity(key)
            if eid:
                ids[name] = eid
        if "charge_w" not in ids or "soc" not in ids:
            return 0
        reason_id = self._own_entity("reason")
        if self.cfg.get(CONF_SOLAR_POWER):
            ids["solar_w"] = self.cfg[CONF_SOLAR_POWER]
        if self.cfg.get(CONF_EV_POWER):
            ids["ev_w"] = self.cfg[CONF_EV_POWER]
        ev_factor = {"kW": 1000.0, "MW": 1_000_000.0}.get((self._state(CONF_EV_POWER).attributes.get("unit_of_measurement") if self._state(CONF_EV_POWER) else None), 1.0)
        ids["price"] = self.cfg.get(CONF_PRICE) or self.cfg[CONF_NORDPOOL]
        all_ids = list(ids.values()) + ([reason_id] if reason_id else [])
        now_ms = int(time.time() * 1000)
        end_total = arch.quarter_start(now_ms)
        start_total = arch.quarter_start(now_ms - days * 86_400_000)
        added = 0
        t0 = start_total
        while t0 < end_total:
            t1 = min(t0 + 86_400_000, end_total)
            start = datetime.fromtimestamp(t0 / 1000, timezone.utc)
            end = datetime.fromtimestamp(t1 / 1000, timezone.utc)
            try:
                res = await get_instance(self.hass).async_add_executor_job(
                    lambda: get_significant_states(self.hass, start, end, all_ids, include_start_time_state=True,
                                                   significant_changes_only=False, no_attributes=True))
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Historie ophalen mislukt")
                return added
            num: dict[str, list] = {}
            for name, eid in ids.items():
                pts = []
                for st in res.get(eid, []):
                    try:
                        v = float(st.state)
                    except (TypeError, ValueError):
                        continue
                    ts = st.last_updated.timestamp() * 1000 if st.last_updated else t0
                    pts.append((int(max(ts, t0)), v * (ev_factor if name == "ev_w" else 1.0)))
                num[name] = sorted(pts)
            txt = {"reason": sorted((int(max(st.last_updated.timestamp() * 1000, t0)), st.state)
                                    for st in res.get(reason_id, []) if st.state not in ("unknown", "unavailable"))} if reason_id else {}
            rows = await self.hass.async_add_executor_job(arch.rows_from_history, num, txt, t0, t1)
            for r in rows:                       # kwartieren met foutieve zonwaarde herstellen (plan/soc_plan behouden)
                oud = self.archive.get_row(r[0])
                if oud is not None and arch.needs_repair(oud):
                    r[arch.IDX["plan"]], r[arch.IDX["soc_plan"]] = oud[arch.IDX["plan"]], oud[arch.IDX["soc_plan"]]
                    await self.archive.async_add_rows([r], overwrite=True)
                    added += 1
            added += await self.archive.async_add_rows(rows)
            t0 = t1
        self._imported = True
        await self.archive.async_save()
        self._request_save(2, urgent=True)
        self._notify()
        _LOGGER.info("Historie ingeladen: %s kwartieren", added)
        return added

    async def async_repair_history(self, days: int = 10) -> int:
        """Herstel de historie met metingen: laden/ontladen/afname/teruglevering/opbrengst per kwartier opnieuw
        uitrekenen uit de recorder-historie van het batterijvermogen en de netmeter. Nodig voor kwartieren die
        (vóór v0.3.3, of in Advies) met plannerwaarden zijn opgeslagen."""
        from homeassistant.components.recorder import get_instance
        from homeassistant.components.recorder.history import get_significant_states

        if not self.cfg.get(CONF_BATT_POWER):
            return 0
        days = max(1, min(int(days), 60))
        invert = bool(self.cfg.get(CONF_BATT_POWER_INVERT))
        ids = {"batt": self.cfg[CONF_BATT_POWER], "imp": self.cfg.get(CONF_GRID_IMPORT), "exp": self.cfg.get(CONF_GRID_EXPORT)}
        ids = {k: v for k, v in ids.items() if v}
        now_ms = int(time.time() * 1000)
        end_total = arch.quarter_start(now_ms)               # het lopende kwartier niet aanraken
        day0 = datetime.fromtimestamp(now_ms / 1000, AMS).replace(hour=0, minute=0, second=0, microsecond=0)
        fixed = 0
        for d in range(days, -1, -1):
            start_dt = day0 - timedelta(days=d)
            t0 = int(start_dt.timestamp() * 1000)
            t1 = min(int((start_dt + timedelta(days=1)).timestamp() * 1000), end_total)
            if t1 <= t0:
                continue
            day = arch.day_of(t0)
            await self.archive.async_load_day(day)
            rows = [r for r in self.archive.rows_for_day(day) if r[0] + arch.QUARTER_MS <= end_total]
            if not rows:
                continue
            start = datetime.fromtimestamp((t0 - arch.STALE_MS) / 1000, timezone.utc)
            end = datetime.fromtimestamp(t1 / 1000, timezone.utc)
            try:
                res = await get_instance(self.hass).async_add_executor_job(
                    lambda: get_significant_states(self.hass, start, end, list(ids.values()), include_start_time_state=True,
                                                   significant_changes_only=False, no_attributes=False))
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Historie ophalen voor herstel mislukt")
                return fixed
            series: dict[str, list] = {}
            for key, eid in ids.items():
                pts = []
                for st in res.get(eid, []):
                    w = _power_w(st, float("nan"))
                    if w != w or not st.last_updated:
                        continue
                    pts.append((int(st.last_updated.timestamp() * 1000), -w if (key == "batt" and invert) else w))
                series[key] = sorted(pts)
            imp = series.get("imp", [])
            if "exp" in series:                        # netvermogen = afname - teruglevering op elk meetmoment
                net = []
                ti = te = 0
                vi = ve = 0.0
                for t in sorted({t for t, _ in imp} | {t for t, _ in series["exp"]}):
                    while ti < len(imp) and imp[ti][0] <= t:
                        vi = imp[ti][1]; ti += 1
                    while te < len(series["exp"]) and series["exp"][te][0] <= t:
                        ve = series["exp"][te][1]; te += 1
                    net.append((t, vi - ve))
            else:
                net = imp
            new = await self.hass.async_add_executor_job(
                arch.repair_rows, rows, series.get("batt", []), net, float(self.settings["feed_in_discount"]))
            if new:
                fixed += await self.archive.async_add_rows(new, overwrite=True)
        self._repaired = True
        self._day_cache = None
        await self.archive.async_save()
        self._request_save(2, urgent=True)
        self._notify()
        _LOGGER.info("Historie hersteld met metingen: %s kwartieren", fixed)
        return fixed

    # ------------------------------------------------------------------ periodieke taken
    async def _async_quarter(self, _now: datetime) -> None:
        await self.async_replan()

    async def _async_hourly(self, _now: datetime) -> None:
        await self.async_refresh_profile()

    async def _async_prices_changed(self, event: Event) -> None:
        old, new = event.data.get("old_state"), event.data.get("new_state")
        if old is None or new is None:
            return
        keys = ("raw_today", "raw_tomorrow", "tomorrow_valid")
        if any(old.attributes.get(k) != new.attributes.get(k) for k in keys):
            self._schedule_replan()

    # ------------------------------------------------------------------ statistieken
    async def _stats(self, ids: list[str], start: datetime, end: datetime) -> dict[str, list[dict]]:
        from homeassistant.components.recorder import get_instance
        from homeassistant.components.recorder.statistics import statistics_during_period

        ids = [i for i in ids if i]
        if not ids:
            return {}
        try:
            return await get_instance(self.hass).async_add_executor_job(
                statistics_during_period, self.hass, start, end, set(ids), "hour", None, {"change"})
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Statistieken ophalen mislukt")
            return {}

    @staticmethod
    def _changes(rows: list[dict] | None) -> dict[int, float]:
        out: dict[int, float] = {}
        for r in rows or []:
            ms, ch = _to_ms(r.get("start")), r.get("change")
            if ms is not None and ch is not None:
                out[ms] = float(ch)
        return out

    # ------------------------------------------------------------------ verbruiksprofiel (uurlijks)
    async def async_refresh_profile(self) -> None:
        sid = {cp.PV: self.cfg.get(CONF_SOLAR_ENERGY), cp.IMPORT: self.cfg.get(CONF_IMPORT_ENERGY),
               cp.EXPORT: self.cfg.get(CONF_EXPORT_ENERGY), cp.CAR: self.cfg.get(CONF_EV_ENERGY),
               cp.BATT_CHARGE: self.cfg.get(CONF_BATT_CHARGE_ENERGY), cp.BATT_DISCHARGE: self.cfg.get(CONF_BATT_DISCHARGE_ENERGY)}
        now_ms = int(time.time() * 1000)
        weeks = self.settings["profile_weeks"]
        end_ms, begin_ms = cp.window(now_ms, weeks)
        res = await self._stats(list(sid.values()), datetime.fromtimestamp(begin_ms / 1000, timezone.utc),
                                datetime.fromtimestamp(end_ms / 1000, timezone.utc))
        if not res:
            return
        series = {k: self._changes(res.get(v)) for k, v in sid.items() if v}
        # batterij-tellers meten aan de DC-kant: omrekenen naar wat er aan de AC-kant (huis/net) in- en uitging
        ow = math.sqrt(self.settings["rte"] / 100)
        if cp.BATT_CHARGE in series:
            series[cp.BATT_CHARGE] = {t: v / ow for t, v in series[cp.BATT_CHARGE].items()}
        if cp.BATT_DISCHARGE in series:
            series[cp.BATT_DISCHARGE] = {t: v * ow for t, v in series[cp.BATT_DISCHARGE].items()}
        fallback = self.profile_info.get("fallback_w", 400.0)
        profile, det = await self.hass.async_add_executor_job(
            cp.compute_profile, series, end_ms, weeks, self.settings["profile_weight_last"],
            self.settings["profile_mix"], fallback, now_ms)
        if det["hours_used"] == 0:
            return
        self.profile = profile
        self.profile_info = {**det, "fallback_w": fallback, "updated": datetime.now(timezone.utc).isoformat()}
        self._request_save(10)
        self._notify()

    # ------------------------------------------------------------------ plannen (elke 5 minuten / bij wijziging)
    async def async_replan(self) -> None:
        async with self._plan_lock:
            try:
                await self._replan()
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Herberekenen mislukt")

    async def _replan(self) -> None:
        now_ms = int(time.time() * 1000)
        # 1. zonvoorspelling + nowcast
        a_today = (self._state(CONF_FORECAST_TODAY).attributes.get("wh_period_15m") if self._state(CONF_FORECAST_TODAY) else None)
        a_tom = (self._state(CONF_FORECAST_TOMORROW).attributes.get("wh_period_15m") if self._state(CONF_FORECAST_TOMORROW) else None)
        raw = fc.parse_forecast({str(k): v for k, v in (a_today or {}).items()}, {str(k): v for k, v in (a_tom or {}).items()})
        if raw:
            hour = (now_ms // 3600000) * 3600000
            res = await self._stats([self.cfg.get(CONF_SOLAR_ENERGY)], datetime.fromtimestamp((hour - 30 * 3600000) / 1000, timezone.utc),
                                    datetime.fromtimestamp(hour / 1000, timezone.utc))
            actual = self._changes(res.get(self.cfg.get(CONF_SOLAR_ENERGY)))
            nc = fc.nowcast(raw, actual, now_ms)
            self.solar_raw, self.solar_corr = raw, nc["corr"]
            self.solar_sensor = fc.hourly_sensor(raw, nc["corr"], nc["ratio"], nc["hours_used"], now_ms)
            self.nowcast = nc
        # 2. dagschema
        raw_prices, tomorrow_valid = self._nordpool_raw()
        hours = parse_prices(raw_prices, [], False)
        profile_fn = make_consumption_fn(self.profile, self.profile_info.get("fallback_w", 400.0))
        self.store_bonus = self._store_bonus(tomorrow_valid, profile_fn, now_ms)
        params = Params(
            capacity_kwh=self.settings["capacity"], min_soc_pct=self._floor_pct(), max_power_kw=self._max_kw(),
            wear_per_kwh=self._wear_per_kwh(), feed_in_discount=self.settings["feed_in_discount"],
            min_margin=self.settings["min_margin"],
            start_soc=self._soc_kwh(), rte=self.settings["rte"] / 100,
            solar_factor=self._solar_factor(), base_load_w=self.profile_info.get("fallback_w", 400.0))
        result = await self.hass.async_add_executor_job(
            plan_day, hours, params, now_ms, profile_fn, self.solar_corr, self.schedule_vbc or self.schedule)
        self.schedule_vbc = result.schedule
        self.schedule = self.emhass["schedule"] if self.emhass["active"] else self.schedule_vbc
        self.plan_info = {"plan": result.plan, "solar_surplus_kwh": round(result.solar_surplus_kwh, 2), "blocks": result.n_blocks,
                          "store_bonus": self.store_bonus, "store_bonus_reason": getattr(self, "_bonus_reason", "")}
        # 3. verwachte opbrengst
        blocks = []
        for h in raw_prices:
            if h["value"] is None:
                continue
            s = datetime.fromisoformat(h["start"])
            e = datetime.fromisoformat(h["end"])
            key = int(round(s.timestamp() * 1000))
            dur = (e - s).total_seconds() / 3600
            blocks.append(SimBlock(key=key, end_ms=int(round(e.timestamp() * 1000)) if dur > 0 else key + 900000,
                                   price=float(h["value"]), dur_h=dur if dur > 0 else 0.25, plan=self.schedule.get(key)))
        blocks.sort(key=lambda b: b.key)
        st = self.engine_state
        sim_in = SimInputs(
            now_ms=now_ms, strategy=self.settings["strategy"], feed_in_discount=self.settings["feed_in_discount"],
            max_margin=self.settings["max_margin"],
            soc_kwh=self._soc_kwh(),
            realised_today=st.today if st.today is not None else (self.restored.get("today") or 0.0),
            cap_kwh=self.settings["capacity"], max_power_w=self._max_kw() * 1000,
            wear_per_kwh=self._wear_per_kwh(), profile=self.profile,
            base_load_fallback_w=self.profile_info.get("fallback_w", 400.0), solar_map=self.solar_corr,
            solar_factor=self._solar_factor(), blocks=blocks, tomorrow_valid=tomorrow_valid, min_soc_pct=self._floor_pct(),
            rte=self.settings["rte"] / 100, store_bonus=self.store_bonus)
        self.sim = await self.hass.async_add_executor_job(simulate, sim_in)
        self.sim["calculated_at"] = datetime.now(timezone.utc).isoformat()
        self._notify()

    # ------------------------------------------------------------------ log
    def _log_path(self) -> str:
        return self.hass.config.path("versatile_battery_control", "zon_log.jsonl")

    async def _append_log(self, line: str | None) -> None:
        if not line:
            return
        path = self._log_path()

        def _write() -> None:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(line + "\n")

        await self.hass.async_add_executor_job(_write)

    async def _async_log_forecast(self, _now: datetime) -> None:
        await self._append_log(zon_log.forecast_record(self.solar_raw, self._solar_factor(), int(time.time() * 1000)))

    async def _async_log_actual(self, _now: datetime) -> None:
        now_ms = int(time.time() * 1000)
        hour = (now_ms // 3600000) * 3600000
        ids = {"pv": self.cfg.get(CONF_SOLAR_ENERGY), "imp": self.cfg.get(CONF_IMPORT_ENERGY),
               "exp": self.cfg.get(CONF_EXPORT_ENERGY), "car": self.cfg.get(CONF_EV_ENERGY)}
        res = await self._stats(list(ids.values()), datetime.fromtimestamp((hour - 48 * 3600000) / 1000, timezone.utc),
                                datetime.fromtimestamp(hour / 1000, timezone.utc))
        if not res:
            return
        s = {k: self._changes(res.get(v)) for k, v in ids.items()}
        await self._append_log(zon_log.actual_record(s["pv"], s["imp"], s["exp"], s["car"], now_ms))
