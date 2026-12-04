"""Stuurt de echte batterij via de Dispatch-entiteiten van de AlphaESS Modbus-integratie.

Alleen twee standen worden ooit geschreven (zie logic/adapter.py):
- NATIVE: Dispatch uit, de batterij volgt zelf het huis.
- SOC_CONTROL: Dispatch modus 2 met vast vermogen en stop-SoC.

Watchdog: de looptijd staat op DISPATCH_DURATION_MIN minuten en wordt elke DISPATCH_REFRESH_SECONDS
opnieuw gezet (dat herstart de timer). Valt Home Assistant of VBC weg, dan loopt de Dispatch af en
valt de batterij terug op zijn eigen zelfverbruik.

Een schrijffout (bijv. een waarde buiten het bereik) stopt het sturen niet: VBC meldt de fout en probeert het
opnieuw; de looptijd wordt altijd eerst ververst. Het vermogen wordt begrensd tot het bereik van Dispatch Power.

Bewaking: wijkt de batterij af van wat VBC heeft gezet (bijv. omdat de app ingrijpt), of staat er een
andere Dispatch-modus dan 2 aan, dan zet VBC de Dispatch uit, schakelt naar Advies en maakt een melding.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

from homeassistant.core import HomeAssistant

from .const import (
    CONF_DISPATCH_ACTIVE_SENSOR, CONF_DISPATCH_DURATION, CONF_DISPATCH_MODE, CONF_DISPATCH_MODE_SENSOR,
    CONF_DISPATCH_POWER, CONF_DISPATCH_RESET, CONF_DISPATCH_SOC, CONF_DISPATCH_START_SENSOR, CONF_DISPATCH_SWITCH, CONTROL_GRACE_SECONDS,
    CONTROL_KEYS, DISPATCH_DURATION_MIN, DISPATCH_REFRESH_SECONDS, MIN_WRITE_INTERVAL_SECONDS, SOC_CONTROL_OPTION,
)
from .logic import adapter as ad

_LOGGER = logging.getLogger(__name__)
BAD = ("unknown", "unavailable", None, "")


def _f(state) -> Optional[float]:
    try:
        return float(state.state)
    except (AttributeError, TypeError, ValueError):
        return None


class DispatchController:
    def __init__(self, hass: HomeAssistant, cfg: dict[str, Any]) -> None:
        self.hass = hass
        self.cfg = cfg
        self.lock = asyncio.Lock()
        self.expected: Optional[str] = None      # NATIVE / SOC_CONTROL zoals laatst gezet
        self.sent_kw: Optional[float] = None
        self.sent_soc: Optional[int] = None
        self.last_write_ms = 0
        self.last_refresh_ms = 0
        self.mismatch = 0
        self.last_check_ms = 0
        self.status = ""                         # korte tekst voor de diagnose
        self.writes = 0
        self.external: Optional[str] = None      # door _apply gevonden ingreep van buitenaf
        self.write_error: Optional[str] = None   # laatste schrijffout (None = laatste schrijfactie gelukt)
        self.clamped_kw: Optional[float] = None  # gevraagd vermogen buiten het bereik van Dispatch Power

    # ------------------------------------------------------------------ hulpjes
    def missing(self) -> list[str]:
        return [k for k in CONTROL_KEYS if not self.cfg.get(k)]

    def _st(self, key: str):
        eid = self.cfg.get(key)
        return self.hass.states.get(eid) if eid else None

    def available(self) -> bool:
        return all((s := self._st(k)) is not None and s.state not in BAD for k in CONTROL_KEYS)

    async def _call(self, domain: str, service: str, key: str, data: Optional[dict] = None) -> None:
        await self.hass.services.async_call(domain, service, {"entity_id": self.cfg[key], **(data or {})}, blocking=True)
        self.writes += 1

    # ------------------------------------------------------------------ toepassen
    async def apply(self, cmd: dict, now_ms: int) -> None:
        if self.lock.locked():
            return
        async with self.lock:
            try:
                await self._apply(cmd, now_ms)
            except Exception as err:  # noqa: BLE001 - de tick mag niet stoppen
                self._failed(err)

    def _failed(self, err: Exception) -> None:
        if self.write_error is None:
            _LOGGER.warning("Batterij aansturen mislukt: %s", err)
        self.write_error = str(err) or type(err).__name__
        self.status = f"schrijven mislukt: {self.write_error}"

    def _power_range(self) -> tuple[float, float]:
        """Bereik van Dispatch Power (kW) zoals de AlphaESS-integratie het toestaat (Inverter AC Limit)."""
        st = self._st(CONF_DISPATCH_POWER)
        try:
            lo, hi = float(st.attributes.get("min")), float(st.attributes.get("max"))
        except (AttributeError, TypeError, ValueError):
            return -1e9, 1e9
        return (lo, hi) if lo < hi else (-1e9, 1e9)

    async def _apply(self, cmd: dict, now_ms: int) -> None:
        if not self.available():
            self.status = "batterij-entiteiten niet beschikbaar"
            return
        sw_on = self._st(CONF_DISPATCH_SWITCH).state == "on"
        if cmd["mode"] == ad.NATIVE:
            if sw_on:
                await self._call("switch", "turn_off", CONF_DISPATCH_SWITCH)
                self.last_write_ms = now_ms
            self.expected, self.sent_kw, self.sent_soc = ad.NATIVE, None, None
            self.write_error = None
            self.status = "Dispatch uit"
            return
        if cmd["mode"] != ad.SOC_CONTROL:
            return
        if self.expected == ad.SOC_CONTROL and not sw_on and (now_ms - self.last_write_ms) > 10_000 \
                and (now_ms - self.last_refresh_ms) < DISPATCH_DURATION_MIN * 60_000:
            # VBC had de Dispatch aan en ververst op tijd; iemand anders heeft hem uitgezet: niet terugvechten
            self.external = "De Dispatch is buiten VBC om uitgezet"
            return
        want = float(cmd["dispatch_kw"] or 0.0)
        lo, hi = self._power_range()
        kw = round(max(lo, min(hi, want)), 1)
        self.clamped_kw = want if abs(kw - want) >= 0.05 else None
        soc = int(cmd["stop_soc"] if cmd["stop_soc"] is not None else 100)
        soc = max(4, min(100, soc))
        wrote = False
        error: Optional[Exception] = None
        # watchdog eerst: een fout verderop mag de lopende Dispatch nooit laten aflopen
        if sw_on and (now_ms - self.last_refresh_ms) / 1000 >= DISPATCH_REFRESH_SECONDS:
            await self._call("number", "set_value", CONF_DISPATCH_DURATION, {"value": DISPATCH_DURATION_MIN})
            self.last_refresh_ms = now_ms
            wrote = True
        if self._st(CONF_DISPATCH_MODE).state != SOC_CONTROL_OPTION:
            await self._call("select", "select_option", CONF_DISPATCH_MODE, {"option": SOC_CONTROL_OPTION})
            wrote = True
        cur_kw = _f(self._st(CONF_DISPATCH_POWER))
        if self.sent_kw is None or cur_kw is None or abs(cur_kw - kw) >= 0.05:
            smaller = self.sent_kw is not None and abs(kw) < abs(self.sent_kw)
            if not sw_on or smaller or (now_ms - self.last_write_ms) / 1000 >= MIN_WRITE_INTERVAL_SECONDS:
                try:
                    await self._call("number", "set_value", CONF_DISPATCH_POWER, {"value": kw})
                    self.sent_kw = kw
                except Exception as err:  # noqa: BLE001 - de rest van de reeks gaat door
                    error = err
                wrote = True
        cur_soc = _f(self._st(CONF_DISPATCH_SOC))
        if cur_soc is None or int(round(cur_soc)) != soc:
            await self._call("number", "set_value", CONF_DISPATCH_SOC, {"value": soc})
            wrote = True
        self.sent_soc = soc
        if not sw_on:
            await self._call("number", "set_value", CONF_DISPATCH_DURATION, {"value": DISPATCH_DURATION_MIN})
            await self._call("switch", "turn_on", CONF_DISPATCH_SWITCH)
            self.last_refresh_ms = now_ms
            wrote = True
        if wrote:
            self.last_write_ms = now_ms
        if self.expected != ad.SOC_CONTROL:
            self.mismatch = 0
        self.expected = ad.SOC_CONTROL
        if error is not None:
            self._failed(error)
            return
        self.write_error = None
        self.status = f"SoC-control {kw:+.1f} kW, stop {soc}%" + (f" (begrensd van {want:+.1f})" if self.clamped_kw is not None else "")

    async def release(self, emergency: bool = False) -> None:
        """Dispatch uitzetten (bij Uit/Advies, afsluiten of een probleem).

        Sinds de AlphaESS Modbus-update na v1.16.0 doet 'schakelaar uit' niets als de schakelaar al uit staat. Loopt er toch een
        dispatch (registers zeggen actief, bijv. gestart door de app), of is het een noodstop, dan gebruikt VBC de
        knop Dispatch Reset, die elke lopende dispatch stopt."""
        async with self.lock:
            sw = self._st(CONF_DISPATCH_SWITCH)
            start = _f(self._st(CONF_DISPATCH_START_SENSOR))
            try:
                if sw is not None and sw.state == "on":
                    await self._call("switch", "turn_off", CONF_DISPATCH_SWITCH)
                if self.cfg.get(CONF_DISPATCH_RESET) and (emergency or (start == 1 and (sw is None or sw.state != "on"))):
                    await self._call("button", "press", CONF_DISPATCH_RESET)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Dispatch uitzetten mislukt: %s", err)
            self.expected, self.sent_kw, self.sent_soc, self.mismatch, self.external = None, None, None, 0, None
            self.write_error = None
            self.status = "losgelaten"

    # ------------------------------------------------------------------ bewaking
    def check(self, now_ms: int) -> Optional[str]:
        """Retourneert een probleemomschrijving als VBC moet stoppen met sturen, anders None."""
        if self.external:
            return self.external
        if self.expected is None:
            return None
        start = _f(self._st(CONF_DISPATCH_START_SENSOR))
        mode_reg = _f(self._st(CONF_DISPATCH_MODE_SENSOR))
        active = _f(self._st(CONF_DISPATCH_ACTIVE_SENSOR))
        sel = self._st(CONF_DISPATCH_MODE)
        # direct gevaarlijk: een andere actieve modus dan 2
        if start == 1 and mode_reg is not None and int(mode_reg) not in (0, 2):
            return f"Dispatch-modus {int(mode_reg)} actief (alleen modus 2 is veilig)"
        if self.expected == ad.SOC_CONTROL and sel is not None and sel.state not in BAD and sel.state != SOC_CONTROL_OPTION \
                and (now_ms - self.last_write_ms) / 1000 > 10:
            return f"Dispatch-modus is gewijzigd naar '{sel.state}'"
        if (now_ms - self.last_write_ms) / 1000 < CONTROL_GRACE_SECONDS or (now_ms - self.last_check_ms) < 30_000:
            return None
        if self.write_error is not None:
            # de afwijking komt van VBC's eigen mislukte schrijfactie, niet van iemand anders: niet stoppen
            self.mismatch = 0
            return None
        self.last_check_ms = now_ms
        ok = True
        sw = self._st(CONF_DISPATCH_SWITCH)
        if self.expected == ad.SOC_CONTROL:
            if sw is not None and sw.state == "off":
                ok = False                     # iemand heeft de Dispatch uitgezet
            elif start is not None and start != 1:
                ok = False
            elif active is not None and self.sent_kw is not None and abs(active - self.sent_kw * 1000) > 150:
                ok = False
        elif self.expected == ad.NATIVE:
            if start == 1:
                ok = False                     # iemand anders (bijv. de app) heeft een Dispatch gestart
        self.mismatch = 0 if ok else self.mismatch + 1
        if self.mismatch >= 2:
            return "De batterij doet iets anders dan VBC heeft ingesteld (wordt hij ook door de app of iets anders aangestuurd?)"
        if not ok:
            self.sent_kw = None                # één keer opnieuw zetten
        return None
