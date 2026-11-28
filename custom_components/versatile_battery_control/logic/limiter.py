"""Fasebegrenzer: houdt de stroom op één fase onder de ingestelde grens.

Conventies (gelijk aan de engine): ``desired_w`` > 0 = laden, < 0 = ontladen.
``batt_dis_w`` is het gemeten AC-vermogen van de batterij, > 0 = ontladen.
``grid_net_w`` is de gemeten netafname min teruglevering (inclusief de batterij).

De fasestroom van een P1-meter (bijv. Tibber Pulse) is zonder teken. Het teken leiden
we af uit de richting van het totale netvermogen; dat klopt zolang de batterijfase de
dominante fase is.

Gedrag: snel omlaag (direct), langzaam omhoog (pas na ``hold_s`` seconden onder de grens,
daarna met ``ramp_w_per_s``). Is de meting te oud, dan wordt het vermogen 0.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass
class LimiterState:
    out_w: float = 0.0                  # laatst uitgegeven vermogen
    limited: bool = False               # zitten we in een begrensde of oplopende fase
    under_since_ms: Optional[int] = None
    last_ms: Optional[int] = None


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def limit(desired_w: float, phase_a: Optional[float], voltage_v: Optional[float], batt_dis_w: float,
          grid_net_w: float, max_a: float, margin_a: float, stale: bool, now_ms: int, st: LimiterState,
          enabled: bool = True, hold_s: float = 30.0, ramp_w_per_s: float = 30.0) -> dict:
    """Begrens ``desired_w``. Retourneert power_w, limited, reason ('', 'phase', 'stale') en details."""
    dt = 0.0 if st.last_ms is None else max(0.0, (now_ms - st.last_ms) / 1000)
    st.last_ms = now_ms
    out = {"power_w": desired_w, "limited": False, "reason": "", "base_a": None, "lo_w": None, "hi_w": None,
           "limit_a": max(0.0, max_a - margin_a)}
    if not enabled:
        st.out_w, st.limited, st.under_since_ms = desired_w, False, None
        return out
    if stale or phase_a is None:
        st.out_w, st.limited, st.under_since_ms = 0.0, True, None
        out.update(power_w=0.0, limited=True, reason="stale")
        return out

    u = voltage_v if voltage_v and 150 <= voltage_v <= 280 else 230.0
    i_eff = out["limit_a"]
    sign = 1.0 if grid_net_w >= 0 else -1.0
    i_l1 = sign * abs(phase_a)
    i_base = i_l1 + batt_dis_w / u               # stroom zonder batterij (ontladen verlaagt de afname)
    lo, hi = u * (-i_eff - i_base), u * (i_eff - i_base)
    target = _clamp(desired_w, lo, hi)
    out.update(base_a=round(i_base, 2), lo_w=round(lo), hi_w=round(hi))

    clipped = abs(target - desired_w) > 1
    if clipped:
        st.out_w, st.limited, st.under_since_ms = target, True, None
        out.update(power_w=target, limited=True, reason="phase")
        return out

    if not st.limited:
        st.out_w = target
        return out

    # we kwamen uit een begrenzing: eerst even wachten, dan rustig oplopen naar het gewenste vermogen
    if st.under_since_ms is None:
        st.under_since_ms = now_ms
    prev = st.out_w
    if prev != 0 and target != 0 and (prev > 0) != (target > 0):
        prev = 0.0                                # richting omgedraaid: vanaf 0 opnieuw oplopen
    if abs(target) <= abs(prev):
        nxt = target                              # omlaag mag altijd direct
    elif (now_ms - st.under_since_ms) / 1000 < hold_s:
        nxt = prev
    else:
        sgn = 1.0 if target > 0 else -1.0
        nxt = prev + sgn * min(ramp_w_per_s * dt, abs(target) - abs(prev))
    nxt = _clamp(nxt, lo, hi)
    if abs(nxt - target) <= 1:
        nxt, st.limited, st.under_since_ms = target, False, None
    st.out_w = nxt
    out.update(power_w=nxt, limited=st.limited, reason="phase" if st.limited else "")
    return out
