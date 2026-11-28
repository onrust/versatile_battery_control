"""Zon-overschot opslaan (v0.2.2): waarde = max(gepland bijladen zonder rendementscorrectie,
latere waarde x rendement - slijtage), plus de voorkeur voor opslaan als morgen onbekend en donker is."""
from datetime import datetime, timedelta

from custom_components.versatile_battery_control.logic.adapter import classify
from custom_components.versatile_battery_control.logic.engine import Block, Inputs, State, engine_tick
from custom_components.versatile_battery_control.logic.planner import AMS

NOW = datetime(2026, 11, 28, 13, 0, tzinfo=AMS)


def _run(now_price, blocks_spec, soc=10.3, bonus=0.0):
    """blocks_spec: lijst (prijs, actie, vermogen_w) vanaf het huidige kwartier."""
    blocks, sched = [], {}
    for i, (price, action, w) in enumerate(blocks_spec):
        t = NOW + timedelta(minutes=15 * i)
        k = int(t.timestamp() * 1000)
        blocks.append(Block(key=k, start_iso=t.isoformat(), price=price, dur_h=0.25))
        sched[k] = {"action": action, "power_w": w}
    inp = Inputs(now_ms=int(NOW.timestamp() * 1000) + 60_000, strategy="hybrid", price=now_price, feed_in_discount=0.0,
                 grid_import_w=0, grid_export_w=1700, solar_w=2200, profile=None, base_load_fallback_w=450,
                 cap_kwh=12, max_kw=3.0, depreciation_per_cycle=0.08, ha_soc=soc, blocks=blocks, schedule=sched,
                 rte=0.8, store_bonus=bonus)
    return engine_tick(inp, State())


def test_planned_refill_cheaper_than_export_now():
    # gepland bijladen voor 0,345 > terugleveren 0,338: opslaan (oude regel vergeleek 0,345*0,894-slijtage = 0,302)
    spec = [(0.338, "idle", 0)] + [(0.40, "idle", 0)] * 30 + [(0.345, "laden", 3000)] * 4 + [(0.45, "ontladen", 3000)] * 8
    out = _run(0.338, spec)
    assert out["power_w"] > 1000, out["reason"]
    assert classify(out["reason"]) == "follow_surplus"


def test_cheap_hours_not_planned_are_ignored():
    # goedkope uren zonder geplande lading tellen niet; de latere waarde (piek 0,445, x0,8 - slijtage = 0,349) wint
    spec = [(0.338, "idle", 0)] + [(0.40, "idle", 0)] * 20 + [(0.327, "idle", 0)] * 8 + [(0.445, "ontladen", 3000)] * 12
    out = _run(0.338, spec)
    assert out["power_w"] > 1000, out["reason"]
    assert "later" in out["reason"]


def test_feed_in_when_later_value_too_low():
    # latere piek 0,40: 0,40*0,8 - slijtage = 0,313 < 0,338 en geen gepland bijladen -> terugleveren
    spec = [(0.338, "idle", 0)] + [(0.36, "idle", 0)] * 20 + [(0.40, "ontladen", 3000)] * 12
    out = _run(0.338, spec)
    assert out["power_w"] <= 0, out["reason"]


def test_unknown_tomorrow_prefers_storing():
    spec = [(0.338, "idle", 0)] + [(0.36, "idle", 0)] * 20 + [(0.40, "ontladen", 3000)] * 12
    out = _run(0.338, spec, bonus=0.03)
    assert out["power_w"] > 1000, out["reason"]
    assert "morgen" in out["reason"]
    assert classify(out["reason"]) == "follow_surplus"
