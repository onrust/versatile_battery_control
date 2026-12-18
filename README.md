<div align="center">

<img src="assets/icon.svg" width="110" alt="Versatile Battery Control icon">

# Versatile Battery Control

**Smart control of a real home battery on dynamic prices, your solar panels and your own consumption.**

A Home Assistant integration that plans when your battery charges and discharges, and then actually steers it.
It is the successor of [Virtual Battery](https://github.com/onrust/virtual_battery): the same planner,
now driving a physical battery.

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz)
[![Release](https://img.shields.io/github/v/release/onrust/versatile_battery_control)](https://github.com/onrust/versatile_battery_control/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

[![ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/onrust)

*Nederlandse versie: [README.nl.md](README.nl.md)*

</div>

---

> [!WARNING]
> VBC controls real hardware. Start in **Advice** mode, check for a while that its decisions make sense,
> and only then switch to **Control**. Use at your own risk; see the [disclaimer](#disclaimer).

## Contents

1. [What it does](#what-it-does)
2. [Supported batteries](#supported-batteries)
3. [Requirements](#requirements)
4. [Installation](#installation)
5. [Setup](#setup)
6. [Operating modes](#operating-modes)
7. [How VBC controls the battery](#how-vbc-controls-the-battery)
8. [Safety](#safety)
9. [Phase limiter](#phase-limiter)
10. [Plan source EMHASS](#plan-source-emhass-optional)
11. [Dashboard](#dashboard)
12. [Entities and settings](#entities-and-settings)
13. [Services](#services)
14. [Support the project](#support-the-project) · [Development](#development) · [Disclaimer](#disclaimer)

## What it does

* Plans a **charge / discharge schedule** on the 15-minute prices of today and tomorrow, taking round-trip
  efficiency, wear, your feed-in discount and a minimum profit per kWh into account.
* Decides every 2 seconds what the battery should do, using your **real** consumption and solar production.
* **Strategies**: hybrid (price + self-consumption), price optimization, zero on the meter, charge now, discharge now and off.
* **Solar surplus** is stored only when that is worth more than feeding it in, valued against the charging the plan really
  intends to do or against the best later use of that energy.
* Self-consumption is always valued at the market price of that quarter.
* A self-learning **consumption profile** (per weekday and hour, excluding the EV and the battery itself).
* **EV policy**: whether the battery may supply your EV charger (never, at night only, always).
* **Phase limiter**: keeps the current on the battery's phase below a limit you set.
* **Measured revenue** of the real battery (including standby use and losses), next to the revenue VBC expects.
* A ready-made **dashboard** that is created automatically, and English and Dutch texts throughout.

<p align="center">
  <img src="assets/screenshots/how-it-works.png" width="900" alt="How Versatile Battery Control works: inputs, planner and engine, outputs and battery commands">
</p>

<p align="center">
  <img src="assets/screenshots/example-schedule.png" width="900"
       alt="Example: price curve with planned charging (blue) and discharging (orange) and the resulting state of charge">
  <br><em>Example plan made by the planner on real Nordpool prices (16 kWh / 7 kW, 5 % floor). Charging is blue, discharging orange.</em>
</p>

## Supported batteries

| Battery | Integration | Status |
|---|---|---|
| AlphaESS VitaPower 3600 AC | [AlphaESS Modbus (senalse)](https://github.com/senalse/ha-alphaess-modbus), Modbus TCP | tested |
| Other AlphaESS models with the same Dispatch registers (e.g. SMILE) | same | should work, untested |

VBC talks to the battery only through the entities of that integration (Dispatch switch, mode, power, stop SoC, duration),
so it never writes Modbus registers itself. Other brands can be added later as a separate adapter.

## Requirements

| What | Why |
|---|---|
| Home Assistant **2025.1** or newer with the **recorder** | statistics for the consumption profile and the solar correction |
| A **Nordpool** sensor with `raw_today` / `raw_tomorrow`, configured with your all-in price | prices drive the plan |
| **Grid power** (import and export) and the grid **energy counters** | what the house draws or feeds in |
| **Solar power** and a **solar energy counter** | live production and actual yield |
| **Solar forecast** for today and tomorrow with `wh_period_15m` ([Open-Meteo Solar Forecast](https://github.com/rany2/ha-open-meteo-solar-forecast)) | expected production |
| The **[AlphaESS Modbus](https://github.com/senalse/ha-alphaess-modbus)** integration, working and reading your battery | SoC, power and the Dispatch controls |
| A **per-phase current** sensor (optional, recommended) | the phase limiter (e.g. Tibber Pulse, HomeWizard P1) |
| EV charger power and energy (optional) | EV policy and a clean consumption profile |
| Dashboard cards via HACS: **apexcharts-card** and **power-flow-card-plus** | for the charts on the dashboard |

> Only one controller at a time: switch off price/AI control in the manufacturer's app before you use **Control**.
> The custom icon needs Home Assistant 2026.3 or newer.

## Installation

### HACS (recommended)

1. HACS → ⋮ → **Custom repositories** → add `https://github.com/onrust/versatile_battery_control`, category **Integration**.
2. Search for **Versatile Battery Control**, click **Download** and **restart Home Assistant**.
3. **Settings → Devices & services → Add integration → Versatile Battery Control**.

### Manual

Copy `custom_components/versatile_battery_control` to `<config>/custom_components/`, restart and add the integration.

## Setup

The setup has three steps:

1. **Sensors**: prices, grid, solar, forecast and (optionally) the EV charger.
2. **Battery entities**: for an AlphaESS with the Modbus integration these are **filled in for you**. Check them, and add
   the **phase current and voltage** of the battery's phase yourself. The five Dispatch entities are needed for Control;
   the three register sensors and the Dispatch Reset button are used for monitoring and emergency stops.
3. **Battery**: usable capacity, maximum power (default 3.0 kW), wear per cycle and feed-in discount.

Everything except the sensors can be changed later as entities on the dashboard. The sensor choices can be changed via
**Configure** on the integration.

## Operating modes

| Mode | What happens |
|---|---|
| **Off** | VBC does nothing; the battery runs on its own app settings. |
| **Advice** (default) | VBC plans and shows the command it *would* send, without writing anything. |
| **Control** | VBC steers the battery. |

## How VBC controls the battery

VBC only ever uses two states:

* **Dispatch off**: the battery follows the house with its own meter (zero on the meter and charging on solar surplus).
  Used when the plan says *cover the house* or *store solar surplus*. VBC writes nothing while this runs.
* **Dispatch mode 2 (State of Charge Control) with a fixed power**: planned charging from the grid, planned selling,
  standing still, or covering the house without supplying a charging EV. Power is written only when it changes by 0.1 kW
  or more; the duration (5 minutes) is renewed every minute as a watchdog.

Dispatch modes 1 and 19 are **never** used: on the VitaPower they made the battery discharge at full power.

<p align="center">
  <img src="assets/screenshots/dashboard-real-battery.png" width="560" alt="Dashboard card comparing what VBC commands with what the battery is doing now">
  <br><em>The "real battery" card: VBC's command next to what the battery is actually doing (Dutch interface).</em>
</p>

## Safety

* **Watchdog**: every command lasts 5 minutes and is renewed every minute. If Home Assistant or VBC stops, the battery
  falls back to its own self-consumption within 5 minutes.
* **Monitoring**: if another Dispatch mode than 2 becomes active, if someone changes the mode or switches Dispatch off,
  or if the battery does something else than VBC set (e.g. the app is also controlling it), VBC stops: it presses
  Dispatch Reset, switches to **Advice** and shows a notification. It never fights back.
* **Power range**: VBC stays within the range of Dispatch Power (for AlphaESS set by the integration's *Inverter AC Limit*),
  even if *Maximum power* is set higher. If a write still fails, VBC reports the error once and keeps controlling; the
  duration is always refreshed first, so the Dispatch never silently expires.
* **Floor**: VBC uses the highest of its own minimum SoC and the discharge cutoff read from the battery. If the state of charge
  still drops at least 1 % below it (standby use, or a SoC correction by the BMS) for 3 minutes, VBC recharges right away
  at 1 kW, regardless of the price, up to the floor + 1 %.

## Phase limiter

With a per-phase current sensor, VBC keeps the current on the battery's phase below *maximum current − margin*
(default 25 A − 2 A). It throttles immediately when the limit is exceeded and releases slowly (after 30 s, in steps)
once there is room again. If the measurement is older than 30 s, the battery power goes to 0.
The limiter only affects the battery's own phase; it cannot relieve other phases.

## Plan source EMHASS (optional)

Besides its own planning, VBC can execute the plan of [EMHASS](https://github.com/davidusb-geek/emhass). Choose with
**Plan source** (`select.<name>_plan_source`) between *VBC* and *EMHASS*; the choice survives a restart. Controlling
the battery always stays with VBC.

VBC reads `sensor.p_batt_forecast` and `sensor.p_grid_forecast` (configurable in the options) and translates the
current quarter as follows:

| EMHASS | VBC |
|---|---|
| battery below the *EMHASS threshold* (default 300 W) | do nothing |
| charging with grid import | forced charging at the EMHASS power |
| charging without grid import (solar surplus) | the battery's own control |
| discharging with feed-in | forced discharging at the EMHASS power |
| discharging without feed-in | the battery's own control |

The plan is executed literally, without VBC's own considerations. The minimum SoC with immediate recharge, the cutoff
SoC, the phase limiter, the EV policy, the power limit and the monitoring always stay active. The plan source applies
to the strategies *Price optimization* and *Hybrid*; the manual strategies take precedence.

If the plan is older than 30 minutes, unavailable or lacks the current quarter, VBC falls back to its own planning and
reports this once. Once the plan is current again, VBC returns to EMHASS by itself. **Active plan source** shows which
of the two is in control; the history records it per quarter.

## Dashboard

On a new installation VBC creates the dashboard **VBC** (`/vbc-dashboard`) in the sidebar by itself, filled with your
own entities. You can rebuild or update it at any time with the action `versatile_battery_control.generate_dashboard`.
If automatic creation is not possible, VBC shows a notification and writes the configuration to
`/config/versatile_battery_control/dashboard.yaml`, to paste into a new dashboard (raw configuration editor).

With a real battery the power flow diagram and the history always show what really happens (measured battery and grid
power, and the measured revenue), in every operating mode. The revenue counters and the average
purchase price then follow the measurements too. What the planner wants is shown in the plan, the schedule and
the reason. Quarters stored earlier with planner values are repaired once from the recorder history; the action
`repair_history` runs this again.

<p align="center">
  <img src="assets/screenshots/dashboard-forecast.png" width="900" alt="Forecast view: expected solar yield per hour for today and tomorrow">
  <br><em>Forecast view: expected solar yield for today and tomorrow.</em>
</p>
<p align="center">
  <img src="assets/screenshots/dashboard-history.png" width="900" alt="History view: totals of the chosen day, price and state of charge, charging and discharging per quarter">
  <br><em>History view: pick a day and a quarter to see what the battery did and why (Dutch interface).</em>
</p>
<p align="center">
  <img src="assets/screenshots/dashboard-history-tooltip.png" width="700" alt="History chart with a tooltip showing the plan and the actual result of a quarter">
</p>

## Entities and settings

The most important ones:

* `select.<name>_operating_mode`, `select.<name>_strategy`, `select.<name>_ev_policy`
* `sensor.<name>_advice`: the battery command, with diagnostics in its attributes (mode, power, limiter, `store_diag`)
* `sensor.<name>_reason`: why the battery does what it does
* `sensor.<name>_real_revenue_today` / `_total`: measured revenue of the real battery
* `sensor.<name>_revenue_today` / `_total`: the revenue according to VBC's own calculation
* Settings: capacity, max power, minimum SoC, round-trip efficiency, wear, feed-in discount, minimum profit per kWh,
  phase maximum current and margin, solar certainty and consumption profile options.

## Services

| Action | What it does |
|---|---|
| `versatile_battery_control.generate_dashboard` | create or update the dashboard (`create`, `url_path`, `title`) and return its configuration |
| `versatile_battery_control.repair_history` | recalculate the history per quarter from the measured battery and grid values (`days`) |
| `versatile_battery_control.set_state` | set the revenue counters or the average cost of the stored energy |

## Support the project

VBC is free and open source. If it saves you money or time, you can buy me a coffee:

[![ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/onrust)

Ideas, bug reports and pull requests are welcome in the [issue tracker](https://github.com/onrust/versatile_battery_control/issues).

## Development

```
python -m venv .venv && .venv/bin/pip install pytest-homeassistant-custom-component
.venv/bin/python -m pytest
```

The calculation modules (planner, engine, limiter, adapter) are independent of Home Assistant and live in
`custom_components/versatile_battery_control/logic/`.

## Disclaimer

VBC controls a real battery. It is provided as is, without any warranty. You are responsible for your installation,
your settings and compliance with your battery's warranty and local rules. Results depend on prices, forecasts and
settings; this is not financial advice.
