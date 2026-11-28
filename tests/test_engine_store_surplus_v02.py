"""Zon-overschot opslaan: terugleverprijs nu tegen inkoopprijs straks, zonder dubbele rendementscorrectie,
plus de voorkeur voor opslaan als de prijzen van morgen onbekend zijn en het morgen donker is."""
from datetime import datetime, timedelta

from custom_components.versatile_battery_control.logic.adapter import classify
from custom_components.versatile_battery_control.logic.engine import Block, Inputs, State, engine_tick
from custom_components.versatile_battery_control.logic.planner import AMS


def _run(now_price, later_price, bonus=0.0):
    now = datetime(2026, 11, 28, 13, 0, tzinfo=AMS)
    blocks = []
    for i in range(44):                 # rest van de dag
        t = now + timedelta(minutes=15 * i)
        price = now_price if i == 0 else (later_price if i >= 38 else 0.42)
        blocks.append(Block(key=int(t.timestamp() * 1000), start_iso=t.isoformat(), price=price, dur_h=0.25))
    sched = {b.key: {"action": "idle", "power_w": 0} for b in blocks}
    inp = Inputs(now_ms=int(now.timestamp() * 1000) + 60_000, strategy="hybrid", price=now_price, feed_in_discount=0.0,
                 grid_import_w=0, grid_export_w=1700, solar_w=2200, profile=None, base_load_fallback_w=450,
                 cap_kwh=12, max_kw=3.0, depreciation_per_cycle=0.08, ha_soc=10.3, blocks=blocks, schedule=sched,
                 rte=0.8, store_bonus=bonus)
    return engine_tick(inp, State())


def test_store_when_export_below_later_purchase():
    # terugleveren 0,320 < later inkopen 0,337: opslaan (vroeger werd 0,337*0,894-slijtage = 0,295 vergeleken)
    out = _run(0.320, 0.337)
    assert out["power_w"] > 1000, out["reason"]
    assert classify(out["reason"]) == "follow_surplus"


def test_feed_in_when_export_above_later_purchase():
    out = _run(0.338, 0.337)
    assert out["power_w"] <= 0, out["reason"]


def test_unknown_tomorrow_prefers_storing():
    out = _run(0.338, 0.337, bonus=0.03)
    assert out["power_w"] > 1000, out["reason"]
    assert "morgen" in out["reason"]
    assert classify(out["reason"]) == "follow_surplus"
