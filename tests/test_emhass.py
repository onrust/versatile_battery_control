"""Planbron EMHASS: vertaling, versheid en de engine."""
from custom_components.versatile_battery_control.logic import emhass as em
from custom_components.versatile_battery_control.logic import adapter as ad
from custom_components.versatile_battery_control.logic.engine import Inputs, State, engine_tick

T0 = 1_797_120_000_000 - 1_797_120_000_000 % em.QUARTER_MS


def _items(key, vals):
    from datetime import datetime, timezone
    return [{"date": datetime.fromtimestamp((T0 + i * em.QUARTER_MS) / 1000, timezone.utc).isoformat(), key: str(v)}
            for i, v in enumerate(vals)]


def test_translate_kinds():
    batt = em.parse_forecast(_items("p_batt_forecast", [-3500, -800, 2000, 900, 100, -3500]), "p_batt_forecast")
    grid = em.parse_forecast(_items("p_grid_forecast", [4500, 0, -1500, 0, 200, 150]), "p_grid_forecast")
    c = em.translate(batt, grid, 300)
    kinds = [c[T0 + i * em.QUARTER_MS]["kind"] for i in range(6)]
    assert kinds == ["charge", "self", "discharge", "self", "idle", "self"]
    assert c[T0]["w"] == 3500 and c[T0 + 2 * em.QUARTER_MS]["w"] == 2000
    sch = em.to_schedule(c)
    assert sch[T0]["action"] == "laden"
    assert sch[T0 + 2 * em.QUARTER_MS] == {"action": "ontladen", "power_w": 2000, "self_w": 500}
    assert sch[T0 + 3 * em.QUARTER_MS]["self_w"] == 900
    assert sch[T0 + 4 * em.QUARTER_MS]["action"] == "idle"


def test_status_fresh_stale():
    cmds = em.translate({T0: -1000.0}, {T0: 1000.0}, 300)
    assert em.status(cmds, T0, T0 + 60_000, True) == (True, "")
    assert em.status(cmds, T0 - 31 * 60_000, T0 + 60_000, True)[1] == "stale"
    assert em.status(cmds, T0, T0 + em.QUARTER_MS + 1, True)[1] == "no_current_quarter"
    assert em.status({}, None, T0, False)[1] == "unavailable"


def _run(cmd, imp=500.0, exp=0.0, soc=6.0, ev_kw=0.0):
    inp = Inputs(now_ms=T0 + 60_000, strategy="hybrid", price=0.30, feed_in_discount=0.02, grid_import_w=imp,
                 grid_export_w=exp, wallconnector_kw=ev_kw, cap_kwh=12.0, min_soc_pct=10.0, max_kw=3.5,
                 ha_soc=soc, emhass=cmd)
    st = State()
    st.soc = soc
    out = engine_tick(inp, st)
    return out, ad.classify(out["reason"])


def test_engine_follows_emhass():
    out, cat = _run({"kind": "charge", "w": 3500})
    assert out["power_w"] == 3500 and cat == "fixed_charge"
    out, cat = _run({"kind": "discharge", "w": 2000})
    assert out["power_w"] == -2000 and cat == "fixed_discharge"
    out, cat = _run({"kind": "self", "w": 800})
    assert cat == "follow_house" and out["power_w"] == -500
    out, cat = _run({"kind": "self", "w": 800}, imp=0.0, exp=1200.0)
    assert cat == "follow_house" and out["power_w"] == 1200
    out, cat = _run({"kind": "idle", "w": 0})
    assert out["power_w"] == 0 and cat == "idle"
    # auto laadt en mag niet uit de batterij: geen ontladen
    out, cat = _run({"kind": "discharge", "w": 2000}, imp=11500.0, ev_kw=11.0)
    assert out["power_w"] == 0 and cat == "idle"
    # nooit onder de ondergrens
    out, _ = _run({"kind": "discharge", "w": 2000}, soc=1.2)
    assert out["power_w"] == 0
