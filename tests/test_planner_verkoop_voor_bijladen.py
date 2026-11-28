"""Bestaande voorraad verkopen vóór goedkoop bijladen (ontladen VOOR laden, ook het verkoopdeel)."""
from datetime import datetime, timedelta

from custom_components.versatile_battery_control.logic.planner import AMS, Params, make_consumption_fn, plan_day


def _hours(prices):
    start = datetime(2026, 11, 5, 19, 0, tzinfo=AMS)
    return [{"key": int((start + timedelta(minutes=15 * i)).timestamp() * 1000), "price": p, "dur_h": 0.25}
            for i, p in enumerate(prices)]


def _plan(korting, soc=3.0):
    # avondpiek vanavond, nacht 0,41 om bij te laden, morgen een nog hogere piek (0,59)
    prijzen = [0.567, 0.560, 0.554] + [0.52] * 13 + [0.41] * 16 + [0.59] * 8
    hours = _hours(prijzen)
    params = Params(capacity_kwh=12.0, max_power_kw=3.5, wear_per_kwh=0.004, feed_in_discount=korting,
                    start_soc=soc, min_soc_pct=0.0, solar_factor=0.0, min_margin=0.0)
    return hours, plan_day(hours, params, hours[0]["key"], make_consumption_fn(None, 600), {})


def test_voorraad_wordt_verkocht_op_volle_kracht_in_de_duurste_kwartieren():
    hours, res = _plan(korting=0.0)
    p = [res.schedule[h["key"]]["power_w"] for h in hours[:3]]
    assert all(res.schedule[h["key"]]["action"] == "ontladen" for h in hours[:3])
    assert p[0] >= 3000 and p[1] >= 3000      # niet alleen het huisverbruik (600 W)


def test_geen_verkoop_als_terugleverkorting_het_verlies_geeft():
    hours, res = _plan(korting=0.11)
    for h in hours[:3]:
        s = res.schedule[h["key"]]
        # met korting is verkopen en bijladen verliesgevend: hooguit het eigen verbruik uit de batterij
        assert s["power_w"] <= (s.get("self_w") or 0) + 1


# Echte prijzen (Nordpool NL, 5-6 november 2026) en zonneprognose: vanavond staat de duurste piek (0,567) vóór het
# goedkope bijladen om 02:45; morgenavond is de piek nog hoger (0,59). Dat is het geval dat eerder misging.
PRIJZEN_VANDAAG = [0.39,0.385,0.38,0.377,0.381,0.388,0.391,0.395,0.396,0.394,0.39,0.392,0.392,0.39,0.391,0.388,0.389,0.39,0.392,0.387,0.374,0.371,0.364,0.363,0.386,0.434,0.441,0.448,0.481,0.497,0.504,0.506,0.524,0.504,0.496,0.484,0.49,0.471,0.448,0.412,0.444,0.41,0.408,0.404,0.395,0.39,0.394,0.385,0.387,0.389,0.386,0.39,0.388,0.397,0.388,0.387,0.388,0.398,0.426,0.472,0.446,0.492,0.508,0.541,0.516,0.554,0.566,0.562,0.572,0.571,0.566,0.565,0.568,0.566,0.567,0.557,0.567,0.56,0.554,0.545,0.547,0.545,0.523,0.513,0.516,0.502,0.499,0.485,0.488,0.476,0.475,0.458,0.456,0.449,0.445,0.433]
PRIJZEN_MORGEN = [0.443,0.43,0.423,0.421,0.433,0.429,0.424,0.422,0.418,0.42,0.418,0.414,0.414,0.415,0.413,0.41,0.417,0.411,0.404,0.406,0.41,0.401,0.405,0.414,0.418,0.455,0.496,0.496,0.535,0.537,0.538,0.533,0.555,0.54,0.525,0.501,0.521,0.496,0.485,0.448,0.487,0.453,0.433,0.426,0.429,0.417,0.415,0.417,0.411,0.415,0.413,0.411,0.415,0.417,0.423,0.429,0.432,0.44,0.469,0.491,0.482,0.511,0.524,0.532,0.539,0.548,0.564,0.554,0.558,0.568,0.587,0.592,0.581,0.579,0.579,0.575,0.582,0.568,0.557,0.556,0.548,0.541,0.528,0.522,0.519,0.507,0.503,0.476,0.496,0.48,0.477,0.464,0.476,0.453,0.444,0.43]
ZON_5 = [0] * 7 + [86, 1440, 2876, 3868, 4268, 4142, 3527, 2548, 1366, 328] + [0] * 7
ZON_6 = [0] * 8 + [984, 1405, 2415, 3073, 3635, 2877, 2243, 1000, 229] + [0] * 7


def test_echte_prijzen_voorraad_vanavond_verkocht_in_de_duurste_kwartieren():
    start = datetime(2026, 11, 5, 0, 0, tzinfo=AMS)
    hours = [{"key": int((start + timedelta(minutes=15 * i)).timestamp() * 1000), "price": p, "dur_h": 0.25}
             for i, p in enumerate(PRIJZEN_VANDAAG + PRIJZEN_MORGEN)]
    solar = {}
    for h in hours:
        d = datetime.fromtimestamp(h["key"] / 1000, AMS)
        solar[h["key"]] = (ZON_5 if d.day == 5 else ZON_6)[d.hour] / 4 / 1000
    now = int(datetime(2026, 11, 5, 19, 12, tzinfo=AMS).timestamp() * 1000)
    params = Params(capacity_kwh=12.0, max_power_kw=3.5, wear_per_kwh=0.05 / 12, feed_in_discount=0.0,
                    start_soc=3.138, min_soc_pct=5.0, solar_factor=1.0, min_margin=0.0)
    res = plan_day(hours, params, now, make_consumption_fn(None, 600), solar)
    # 19:00, 19:15 en 19:30 (0,567 / 0,56 / 0,554) op (bijna) vol vermogen, niet alleen het huisverbruik
    nu_blokken = [h for h in hours if datetime.fromtimestamp(h["key"] / 1000, AMS).hour == 19
                  and datetime.fromtimestamp(h["key"] / 1000, AMS).day == 5][:3]
    assert sum(res.schedule[h["key"]]["power_w"] for h in nu_blokken) >= 3 * 2000
