"""Overgang van een vaste opdracht naar de eigen regeling: tijdens de wachttijd 0 W, nooit het berekende vermogen."""
from custom_components.versatile_battery_control.logic import adapter as ad


def test_hold_zero_before_native():
    st = ad.AdapterState()
    t0 = 1_000_000
    # geforceerd ontladen 3 kW
    r = ad.decide("fixed_discharge", -3000.0, False, "control", 60.0, 10.0, t0, st)
    assert r["mode"] == ad.SOC_CONTROL and r["dispatch_kw"] == 3.0
    # kwartierwissel naar zelfverbruik; de engine schat (ten onrechte) 1,8 kW laden uit 'zonneoverschot'
    r = ad.decide("follow_house", 1800.0, False, "control", 60.0, 10.0, t0 + 2000, st)
    assert r["mode"] == ad.SOC_CONTROL and r["dispatch_kw"] == 0.0
    r = ad.decide("follow_house", 1700.0, False, "control", 60.0, 10.0, t0 + 20_000, st)
    assert r["dispatch_kw"] == 0.0
    # na de wachttijd naar de eigen regeling
    r = ad.decide("follow_house", 1700.0, False, "control", 60.0, 10.0, t0 + 33_000, st)
    assert r["mode"] == ad.NATIVE and r["dispatch_kw"] is None


def test_limited_self_consumption_keeps_power():
    # begrensd of auto aan het laden: VBC stuurt zelf met het berekende vermogen (geen eigen regeling)
    st = ad.AdapterState()
    r = ad.decide("follow_house", -800.0, True, "control", 60.0, 10.0, 1_000_000, st)
    assert r["mode"] == ad.SOC_CONTROL and r["dispatch_kw"] == 0.8
