"""Vertaalt de beslissing van de engine naar een opdracht voor de batterij.

Getest op de AlphaESS VitaPower (28-11-2026):
- 'State of Charge Control (2)' met een vast vermogen werkt (AC-zijde, ~6 s reactietijd,
  een nieuwe waarde wordt overgenomen terwijl Dispatch aan staat).
- Dispatch uit = de eigen zelfverbruikregeling van de batterij (volgt het huis met de eigen P1-meter,
  laadt op zonoverschot).
- Modus 1 en 19 zijn NIET bruikbaar (de batterij ontlaadt dan op vol vermogen) en worden nooit gekozen.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from .messages import M

NATIVE = "native"            # Dispatch uit: eigen regeling van de batterij
SOC_CONTROL = "soc_control"  # Dispatch modus 2 met vast vermogen
NONE = "none"                # VBC doet niets (bedrijfsmodus uit)

# (categorie, reden-sleutel) in volgorde van controle; 'charge_with_reason' is algemeen en staat daarom achteraan
CATEGORIES: tuple[tuple[str, str], ...] = (
    ("off", "off"),
    ("fixed_charge", "charge_cheapest"),
    ("fixed_charge", "manual_charge"),
    ("fixed_charge", "floor_recover"),
    ("fixed_charge", "emhass_charge"),
    ("fixed_discharge", "emhass_discharge"),
    ("follow_house", "emhass_self"),
    ("fixed_discharge", "discharge_best_moment"),
    ("fixed_discharge", "manual_discharge"),
    ("follow_house", "self_use_now"),
    ("follow_house", "discharge_cover_house"),
    ("follow_house", "discharge_cover_ev"),
    ("follow_surplus", "store_surplus_unknown"),
    ("follow_surplus", "store_surplus_later"),
    ("follow_surplus", "store_surplus"),
    ("follow_surplus", "charge_with_reason"),
)


def _pattern(template: str) -> re.Pattern:
    parts = re.split(r"\{[a-z_]+\}", template)
    return re.compile(".*?".join(re.escape(p) for p in parts), re.S)


_PATTERNS: list[tuple[str, re.Pattern]] = [
    (cat, _pattern(table[key]))
    for cat, key in CATEGORIES for table in M.values() if key in table
]


def classify(reason: str) -> str:
    """Categorie van de reden-tekst van de engine; alles wat niet past is 'idle'."""
    for cat, pat in _PATTERNS:
        if pat.fullmatch(reason or ""):
            return cat
    return "idle"


@dataclass
class AdapterState:
    mode: Optional[str] = None
    mode_since_ms: int = 0
    pending: Optional[str] = None
    pending_since_ms: int = 0
    sent_kw: Optional[float] = None
    writes: list = field(default_factory=list)   # tijdstippen (ms) van (virtuele) schrijfacties


def decide(category: str, power_w: float, limited: bool, operating_mode: str, soc_pct: Optional[float],
           floor_pct: float, now_ms: int, st: AdapterState, hold_s: float = 30.0, min_delta_kw: float = 0.1,
           ev_blocked: bool = False) -> dict:
    """Kies modus en vermogen. ``power_w`` in engine-conventie (> 0 = laden)."""
    if operating_mode == "off":
        st.mode, st.pending = NONE, None
        return {"mode": NONE, "dispatch_kw": None, "stop_soc": None, "write": False, "writes_per_hour": 0}

    # De eigen regeling van de batterij volgt de hele P1-meter, inclusief de auto. Mag de batterij de auto niet voeden,
    # dan stuurt VBC zelf met een vast vermogen (het huisverbruik zonder auto).
    wanted = NATIVE if (category in ("follow_house", "follow_surplus") and not limited and not ev_blocked) else SOC_CONTROL
    # niet heen en weer springen: een wissel naar NATIVE pas na hold_s; naar SOC_CONTROL direct
    # (een vast vermogen of een begrenzing moet meteen gelden)
    mode = st.mode or wanted
    if wanted != mode:
        if wanted == SOC_CONTROL:
            mode = wanted
        else:
            if st.pending != wanted:
                st.pending, st.pending_since_ms = wanted, now_ms
            if (now_ms - st.pending_since_ms) / 1000 >= hold_s:
                mode = wanted
    if mode == wanted:
        st.pending = None
    if mode != st.mode:
        st.mode, st.mode_since_ms = mode, now_ms

    dispatch_kw = None
    stop_soc = None
    if mode == SOC_CONTROL and wanted == NATIVE:
        # wachten op de overgang naar de eigen regeling: 0 W vasthouden, niet het berekende vermogen. Dat is in dit
        # geval een schatting op metingen waarin de vorige vaste opdracht nog zit (bijv. de eigen teruglevering van
        # de batterij die voor zonneoverschot wordt aangezien) en kan de batterij kort uit het net laten laden.
        power_w = 0.0
    if mode == SOC_CONTROL:
        dispatch_kw = round(-power_w / 1000, 1)          # AlphaESS: negatief = laden
        if dispatch_kw == 0:
            dispatch_kw = 0.0
        if dispatch_kw < 0:
            stop_soc = 100
        elif dispatch_kw > 0:
            stop_soc = max(4, round(floor_pct))
        else:
            stop_soc = round(soc_pct) if soc_pct is not None else None

    write = False
    if mode == SOC_CONTROL:
        if st.sent_kw is None or abs((st.sent_kw or 0) - dispatch_kw) >= min_delta_kw - 1e-9:
            write = True
            st.sent_kw = dispatch_kw
    else:
        if st.sent_kw is not None:
            write = True                                  # Dispatch uitzetten
        st.sent_kw = None
    if write:
        st.writes.append(now_ms)
    st.writes = [t for t in st.writes if now_ms - t <= 3_600_000]
    return {"mode": mode, "dispatch_kw": dispatch_kw, "stop_soc": stop_soc, "write": write,
            "writes_per_hour": len(st.writes)}
