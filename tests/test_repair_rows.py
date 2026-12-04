"""Herstel van archiefrijen met gemeten batterij- en netvermogen."""
from custom_components.versatile_battery_control.logic import archive as arch


def _row(t, price=0.30, charge=0.85, house=0.1, solar=0.0):
    r = [None] * len(arch.COLS)
    r[0] = t
    r[arch.IDX["price"]] = price
    r[arch.IDX["charge"]] = charge
    r[arch.IDX["discharge"]] = 0.0
    r[arch.IDX["house"]] = house
    r[arch.IDX["solar"]] = solar
    r[arch.IDX["imp"]] = 0.95
    r[arch.IDX["exp"]] = 0.0
    r[arch.IDX["rev"]] = -0.2
    r[arch.IDX["soc"]] = 1.3
    r[arch.IDX["plan"]] = "L"
    r[arch.IDX["reason"]] = "Laden @ 3400 W"
    return r


def test_phantom_charge_removed():
    t = 1_796_340_000_000 - 1_796_340_000_000 % arch.QUARTER_MS
    rows = [_row(t)]
    batt = [(t - 60_000, 15.0)]            # stand-by: 15 W ontladen
    net = [(t - 60_000, 400.0)]
    new = arch.repair_rows(rows, batt, net, 0.12)
    r = new[0]
    assert arch.val(r, "charge") == 0.0
    assert abs(arch.val(r, "discharge") - 15 * 0.25 / 1000) < 1e-4
    assert abs(arch.val(r, "imp") - 0.1) < 1e-4
    assert arch.val(r, "plan") == "L" and arch.val(r, "reason") == "Laden @ 3400 W" and arch.val(r, "soc") == 1.3
    # opbrengst: 15 W eigen verbruik tegen 0,30 €/kWh
    assert abs(arch.val(r, "rev") - 15 * 0.25 / 1000 * 0.30) < 1e-5


def test_real_charge_and_revenue():
    t = 1_796_340_000_000 - 1_796_340_000_000 % arch.QUARTER_MS
    batt = [(t, -1000.0)]                  # 1 kW laden uit het net
    net = [(t, 1400.0)]
    r = arch.repair_rows([_row(t)], batt, net, 0.12)[0]
    assert abs(arch.val(r, "charge") - 0.25) < 1e-4
    assert abs(arch.val(r, "rev") - (-0.25 * 0.30)) < 1e-5
    assert arch.val(r, "kind") is not None


def test_no_data_skipped():
    t = 1_796_340_000_000 - 1_796_340_000_000 % arch.QUARTER_MS
    assert arch.repair_rows([_row(t)], [], [(t, 400.0)], 0.12) == []
    # meting te oud
    assert arch.repair_rows([_row(t)], [(t - 3_600_000, 0.0)], [(t, 400.0)], 0.12) == []
