"""Plan van EMHASS vertalen naar opdrachten voor VBC (pure Python, geen HA).

EMHASS publiceert per kwartier:
- p_batt_forecast: batterijvermogen in W, > 0 = ontladen, < 0 = laden
- p_grid_forecast: netvermogen in W, > 0 = afname, < 0 = teruglevering

Vertaling per kwartier (drempel ``thr`` in W):
- |p_batt| < thr                         -> idle (0 W vasthouden)
- laden en netafname >= thr              -> charge (geforceerd laden met |p_batt|)
- laden zonder netafname (zonoverschot)  -> self (eigen regeling van de batterij)
- ontladen en teruglevering >= thr       -> discharge (geforceerd ontladen met p_batt)
- ontladen zonder teruglevering          -> self (eigen regeling van de batterij)
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

QUARTER_MS = 900_000
MAX_AGE_MS = 30 * 60_000        # ouder plan = niet meer vers

CHARGE, DISCHARGE, SELF, IDLE = "charge", "discharge", "self", "idle"


def _num(x: Any) -> Optional[float]:
    try:
        f = float(x)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def parse_forecast(items: Any, key: str) -> dict[int, float]:
    """Lijst [{"date": iso, key: waarde}, ...] -> {start_ms: waarde}."""
    out: dict[int, float] = {}
    if not isinstance(items, list):
        return out
    for it in items:
        if not isinstance(it, dict):
            continue
        v = _num(it.get(key))
        try:
            t = int(datetime.fromisoformat(str(it.get("date"))).timestamp() * 1000)
        except (TypeError, ValueError):
            continue
        if v is not None:
            out[t] = v
    return out


def translate(batt: dict[int, float], grid: dict[int, float], thr: float) -> dict[int, dict]:
    """{start_ms: {"kind", "w", "batt_w", "grid_w"}} per kwartier."""
    thr = max(0.0, float(thr))
    out: dict[int, dict] = {}
    for t, pb in batt.items():
        pg = grid.get(t, 0.0)
        if abs(pb) < thr:
            kind, w = IDLE, 0.0
        elif pb < 0:
            kind, w = (CHARGE, -pb) if pg >= thr else (SELF, -pb)
        else:
            kind, w = (DISCHARGE, pb) if pg <= -thr else (SELF, pb)
        out[t] = {"kind": kind, "w": round(w), "batt_w": round(pb), "grid_w": round(pg)}
    return out


def current(cmds: dict[int, dict], now_ms: int) -> Optional[dict]:
    """Opdracht voor het kwartier waarin ``now_ms`` valt (of None)."""
    for t in sorted(cmds, reverse=True):
        if t <= now_ms < t + QUARTER_MS:
            return cmds[t]
        if t + QUARTER_MS <= now_ms:
            break
    return None


def status(cmds: dict[int, dict], updated_ms: Optional[int], now_ms: int, available: bool) -> tuple[bool, str]:
    """(vers?, reden als niet vers)."""
    if not available:
        return False, "unavailable"
    if updated_ms is None or now_ms - updated_ms > MAX_AGE_MS:
        return False, "stale"
    if current(cmds, now_ms) is None:
        return False, "no_current_quarter"
    return True, ""


def to_schedule(cmds: dict[int, dict]) -> dict[int, dict]:
    """VBC-dagschema (voor grafieken en de verwachte opbrengst)."""
    sch: dict[int, dict] = {}
    for t, c in cmds.items():
        if c["kind"] == CHARGE:
            sch[t] = {"action": "laden", "power_w": int(c["w"])}
        elif c["kind"] == DISCHARGE:
            export = max(0, -c["grid_w"])
            sch[t] = {"action": "ontladen", "power_w": int(c["w"]), "self_w": int(max(0, c["w"] - export))}
        elif c["kind"] == SELF and c["batt_w"] > 0:
            sch[t] = {"action": "ontladen", "power_w": int(c["w"]), "self_w": int(c["w"])}
        else:
            sch[t] = {"action": "idle", "power_w": 0}
    return sch
