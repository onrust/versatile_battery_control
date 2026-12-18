<div align="center">

<img src="assets/icon.svg" width="110" alt="Versatile Battery Control-icoon">

# Versatile Battery Control

**Slimme sturing van een echte thuisbatterij op dynamische prijzen, je zonnepanelen en je eigen verbruik.**

Een Home Assistant-integratie die plant wanneer je batterij laadt en ontlaadt, en hem daarna ook echt aanstuurt.
Het is de opvolger van [Virtual Battery](https://github.com/onrust/virtual_battery): dezelfde planner,
nu voor een fysieke batterij.

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz)
[![Release](https://img.shields.io/github/v/release/onrust/versatile_battery_control)](https://github.com/onrust/versatile_battery_control/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

[![ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/onrust)

*English version: [README.md](README.md)*

</div>

---

> [!WARNING]
> VBC stuurt echte hardware aan. Begin in de modus **Advies**, kijk een tijdje of de beslissingen kloppen,
> en schakel pas daarna naar **Sturen**. Gebruik op eigen risico; zie de [disclaimer](#disclaimer).

## Inhoud

1. [Wat het doet](#wat-het-doet)
2. [Ondersteunde batterijen](#ondersteunde-batterijen)
3. [Vereisten](#vereisten)
4. [Installatie](#installatie)
5. [Instellen](#instellen)
6. [Bedrijfsmodi](#bedrijfsmodi)
7. [Hoe VBC de batterij aanstuurt](#hoe-vbc-de-batterij-aanstuurt)
8. [Veiligheid](#veiligheid)
9. [Fasebegrenzer](#fasebegrenzer)
10. [Planbron EMHASS](#planbron-emhass-optioneel)
11. [Dashboard](#dashboard)
12. [Entiteiten en instellingen](#entiteiten-en-instellingen)
13. [Acties](#acties)
14. [Steun het project](#steun-het-project) · [Ontwikkeling](#ontwikkeling) · [Disclaimer](#disclaimer)

## Wat het doet

* Plant een **laad- en ontlaadschema** op de kwartierprijzen van vandaag en morgen, rekening houdend met rendement,
  slijtage, je terugleverkorting en een minimale winst per kWh.
* Beslist elke 2 seconden wat de batterij moet doen, op basis van je **werkelijke** verbruik en zonne-opbrengst.
* **Strategieën**: hybride (prijs + zelfverbruik), prijsoptimalisatie, nul op de meter, nu laden, nu ontladen en uit.
* **Zonoverschot** wordt alleen opgeslagen als dat meer oplevert dan terugleveren: vergeleken met het bijladen dat het plan
  echt van plan is, of met het beste latere gebruik van die stroom.
* Eigen verbruik wordt altijd gewaardeerd tegen de marktprijs van dat kwartier.
* Een zelflerend **verbruiksprofiel** (per weekdag en uur, zonder de auto en zonder de batterij zelf).
* **EV-beleid**: of de batterij je laadpaal mag voeden (nooit, alleen 's nachts, altijd).
* **Fasebegrenzer**: houdt de stroom op de fase van de batterij onder een grens die je zelf instelt.
* **Gemeten opbrengst** van de echte batterij (inclusief rustverbruik en verliezen), naast de opbrengst volgens VBC.
* Een kant-en-klaar **dashboard** dat vanzelf wordt aangemaakt, en alle teksten in het Nederlands en Engels.

<p align="center">
  <img src="assets/screenshots/how-it-works.png" width="900" alt="Hoe Versatile Battery Control werkt: invoer, planner en engine, uitvoer en opdrachten aan de batterij">
</p>

<p align="center">
  <img src="assets/screenshots/example-schedule.png" width="900"
       alt="Voorbeeld: prijscurve met gepland laden (blauw) en ontladen (oranje) en de laadtoestand die daaruit volgt">
  <br><em>Voorbeeldplan van de planner op echte Nordpool-prijzen (16 kWh / 7 kW, 5 % ondergrens). Laden is blauw, ontladen oranje.</em>
</p>

## Ondersteunde batterijen

| Batterij | Integratie | Status |
|---|---|---|
| AlphaESS VitaPower 3600 AC | [AlphaESS Modbus (senalse)](https://github.com/senalse/ha-alphaess-modbus), Modbus TCP | getest |
| Andere AlphaESS-modellen met dezelfde Dispatch-registers (bijv. SMILE) | idem | zou moeten werken, niet getest |

VBC praat met de batterij alleen via de entiteiten van die integratie (Dispatch-schakelaar, modus, vermogen, stop-SoC,
looptijd) en schrijft zelf dus nooit Modbus-registers. Andere merken kunnen later worden toegevoegd met een eigen adapter.

## Vereisten

| Wat | Waarom |
|---|---|
| Home Assistant **2025.1** of nieuwer, met de **recorder** | statistieken voor het verbruiksprofiel en de zoncorrectie |
| Een **Nordpool**-sensor met `raw_today` / `raw_tomorrow`, ingesteld op je all-in prijs | de prijzen sturen het plan |
| **Netvermogen** (afname en teruglevering) en de **energietellers** van het net | wat het huis afneemt of teruglevert |
| **Zonvermogen** en een **zon-energieteller** | live opbrengst en werkelijke opbrengst |
| **Zonvoorspelling** voor vandaag en morgen met `wh_period_15m` ([Open-Meteo Solar Forecast](https://github.com/rany2/ha-open-meteo-solar-forecast)) | verwachte opbrengst |
| De integratie **[AlphaESS Modbus](https://github.com/senalse/ha-alphaess-modbus)**, werkend en verbonden met je batterij | SoC, vermogen en de Dispatch-bediening |
| Een sensor voor de **stroom per fase** (optioneel, aanbevolen) | de fasebegrenzer (bijv. Tibber Pulse, HomeWizard P1) |
| Vermogen en energie van de laadpaal (optioneel) | EV-beleid en een schoon verbruiksprofiel |
| Dashboardkaarten via HACS: **apexcharts-card** en **power-flow-card-plus** | voor de grafieken op het dashboard |

> Er kan maar één systeem tegelijk sturen: zet de prijs- of AI-sturing in de app van de fabrikant uit voordat je **Sturen** gebruikt.
> Het eigen icoon heeft Home Assistant 2026.3 of nieuwer nodig.

## Installatie

### HACS (aanbevolen)

1. HACS → ⋮ → **Aangepaste repositories** → voeg `https://github.com/onrust/versatile_battery_control` toe, categorie **Integratie**.
2. Zoek **Versatile Battery Control**, klik op **Downloaden** en **herstart Home Assistant**.
3. **Instellingen → Apparaten & diensten → Integratie toevoegen → Versatile Battery Control**.

### Handmatig

Kopieer `custom_components/versatile_battery_control` naar `<config>/custom_components/`, herstart en voeg de integratie toe.

## Instellen

Het instellen gaat in drie stappen:

1. **Sensoren**: prijzen, net, zon, voorspelling en (optioneel) de laadpaal.
2. **Batterij-entiteiten**: bij een AlphaESS met de Modbus-integratie zijn die **al voor je ingevuld**. Controleer ze en vul
   zelf de **stroom en spanning** van de fase van de batterij in. De vijf Dispatch-entiteiten zijn nodig om te sturen;
   de drie registersensoren en de knop Dispatch Reset gebruikt VBC voor de bewaking en een noodstop.
3. **Batterij**: bruikbare capaciteit, maximaal vermogen (standaard 3,0 kW), slijtage per cyclus en terugleverkorting.

Alles behalve de sensoren kun je later als entiteit op het dashboard aanpassen. De sensoren wijzig je via
**Configureren** bij de integratie.

## Bedrijfsmodi

| Modus | Wat er gebeurt |
|---|---|
| **Uit** | VBC doet niets; de batterij werkt volgens de instellingen in de app. |
| **Advies** (standaard) | VBC plant en toont de opdracht die hij *zou* sturen, zonder iets te schrijven. |
| **Sturen** | VBC stuurt de batterij aan. |

## Hoe VBC de batterij aanstuurt

VBC gebruikt maar twee standen:

* **Dispatch uit**: de batterij volgt het huis met zijn eigen meter (nul op de meter en laden op zonoverschot).
  Dit gebruikt VBC als het plan zegt *huis voeden* of *zonoverschot opslaan*. Zolang dit loopt, schrijft VBC niets.
* **Dispatch modus 2 (State of Charge Control) met een vast vermogen**: gepland laden uit het net, gepland verkopen,
  stilstaan, of het huis voeden zonder een ladende auto te voeden. Het vermogen wordt alleen geschreven als het minstens
  0,1 kW verandert; de looptijd (5 minuten) wordt elke minuut vernieuwd als watchdog.

Dispatch-modus 1 en 19 worden **nooit** gebruikt: op de VitaPower lieten die de batterij op vol vermogen ontladen.

<p align="center">
  <img src="assets/screenshots/dashboard-real-battery.png" width="560" alt="Dashboardkaart die de opdracht van VBC naast de werkelijke stand van de batterij zet">
  <br><em>De kaart "Echte batterij": de opdracht van VBC naast wat de batterij op dat moment doet.</em>
</p>

## Veiligheid

* **Watchdog**: elke opdracht duurt 5 minuten en wordt elke minuut vernieuwd. Stopt Home Assistant of VBC, dan valt de
  batterij binnen 5 minuten terug op zijn eigen zelfverbruik.
* **Bewaking**: wordt er een andere Dispatch-modus dan 2 actief, wijzigt iemand de modus of zet iemand de Dispatch uit,
  of doet de batterij iets anders dan VBC heeft ingesteld (bijvoorbeeld omdat de app ook stuurt), dan stopt VBC: hij drukt
  op Dispatch Reset, schakelt naar **Advies** en toont een melding. Hij vecht nooit terug.
* **Vermogensbereik**: VBC blijft binnen het bereik van Dispatch Power (bij AlphaESS bepaald door *Inverter AC Limit* van de
  integratie), ook als *Maximaal vermogen* hoger staat. Mislukt een schrijfactie toch, dan meldt VBC de fout één keer en
  blijft hij sturen; de looptijd wordt altijd eerst vernieuwd, zodat de Dispatch niet ongemerkt afloopt.
* **Ondergrens**: VBC gebruikt de hoogste van zijn eigen minimum-SoC en de ontlaad-cutoff die hij uit de batterij leest. Zakt
  de laadtoestand toch 3 minuten lang minstens 1% daaronder (door rustverbruik of een SoC-correctie van de BMS), dan laadt VBC
  direct bij met 1 kW, ongeacht de prijs, tot de ondergrens + 1%.

## Fasebegrenzer

Met een sensor voor de stroom per fase houdt VBC de stroom op de fase van de batterij onder *maximale stroom − marge*
(standaard 25 A − 2 A). Bij een overschrijding schroeft hij direct terug; komt er weer ruimte, dan loopt hij langzaam op
(na 30 s, in stappen). Is de meting ouder dan 30 s, dan gaat het batterijvermogen naar 0.
De begrenzer werkt alleen op de fase van de batterij en kan andere fasen niet ontlasten.

## Planbron EMHASS (optioneel)

Naast zijn eigen planning kan VBC het plan van [EMHASS](https://github.com/davidusb-geek/emhass) uitvoeren. Kies met
**Planbron** (`select.<naam>_plan_source`) tussen *VBC* en *EMHASS*; de keuze blijft bewaard na een herstart. De
aansturing van de batterij blijft altijd bij VBC.

VBC leest `sensor.p_batt_forecast` en `sensor.p_grid_forecast` (instelbaar in de opties) en vertaalt het lopende
kwartier zo:

| EMHASS | VBC |
|---|---|
| batterij onder de *EMHASS-drempel* (standaard 300 W) | niets doen |
| laden met netafname | geforceerd laden met het EMHASS-vermogen |
| laden zonder netafname (zon-overschot) | eigen regeling van de batterij |
| ontladen met teruglevering | geforceerd ontladen met het EMHASS-vermogen |
| ontladen zonder teruglevering | eigen regeling van de batterij |

Het plan wordt letterlijk uitgevoerd, zonder VBC's eigen afwegingen. De ondergrens met direct bijladen, de cutoff-SoC,
de fasebegrenzer, het EV-beleid, de vermogensgrens en de bewaking blijven altijd actief. De planbron werkt bij de
strategieën *Prijsoptimalisatie* en *Hybride*; de handmatige strategieën gaan voor.

Is het plan ouder dan 30 minuten, onbeschikbaar of zonder het huidige kwartier, dan valt VBC terug op zijn eigen
planning en meldt dat één keer. Is het plan weer vers, dan gaat VBC vanzelf terug naar EMHASS. **Actieve planbron**
toont welke van de twee nu stuurt; de historie legt dat per kwartier vast.

## Dashboard

Bij een nieuwe installatie maakt VBC zelf het dashboard **VBC** (`/vbc-dashboard`) in de zijbalk aan, gevuld met je eigen
entiteiten. Met de actie `versatile_battery_control.generate_dashboard` kun je het altijd opnieuw opbouwen of bijwerken.
Lukt automatisch aanmaken niet, dan toont VBC een melding en schrijft hij de configuratie naar
`/config/versatile_battery_control/dashboard.yaml`, om te plakken in een nieuw dashboard (raw-configuratie-editor).

Met een echte batterij tonen het stroomdiagram en de historie altijd wat er echt gebeurt (gemeten batterij- en
netvermogen, en de gemeten opbrengst), in elke bedrijfsmodus. Ook de opbrengsttellers en de gemiddelde
inkoopprijs volgen dan de metingen. Wat de planner wil, zie je in het plan, het schema en de
reden. Kwartieren die eerder met plannerwaarden zijn opgeslagen, herstelt VBC eenmalig met de recorder-historie; met de
actie `repair_history` kan dat opnieuw.

<p align="center">
  <img src="assets/screenshots/dashboard-forecast.png" width="900" alt="Voorspelling: verwachte zonne-opbrengst per uur voor vandaag en morgen">
  <br><em>Voorspelling: verwachte zonne-opbrengst voor vandaag en morgen.</em>
</p>
<p align="center">
  <img src="assets/screenshots/dashboard-history.png" width="900" alt="Historie: totalen van de gekozen dag, prijs en laadtoestand, laden en ontladen per kwartier">
  <br><em>Historie: kies een dag en een kwartier en zie wat de batterij deed en waarom.</em>
</p>
<p align="center">
  <img src="assets/screenshots/dashboard-history-tooltip.png" width="700" alt="Historiegrafiek met een tooltip met het plan en het werkelijke resultaat van een kwartier">
</p>

## Entiteiten en instellingen

De belangrijkste:

* `select.<naam>_operating_mode`, `select.<naam>_strategy`, `select.<naam>_ev_policy`
* `sensor.<naam>_advice`: de opdracht aan de batterij, met diagnose in de attributen (modus, vermogen, begrenzer, `store_diag`)
* `sensor.<naam>_reason`: waarom de batterij doet wat hij doet
* `sensor.<naam>_real_revenue_today` / `_total`: gemeten opbrengst van de echte batterij
* `sensor.<naam>_revenue_today` / `_total`: de opbrengst volgens de eigen berekening van VBC
* Instellingen: capaciteit, max. vermogen, minimum-SoC, rendement, slijtage, terugleverkorting, minimale winst per kWh,
  maximale fasestroom en marge, zon-zekerheid en opties voor het verbruiksprofiel.

## Acties

| Actie | Wat het doet |
|---|---|
| `versatile_battery_control.generate_dashboard` | dashboard aanmaken of bijwerken (`create`, `url_path`, `title`) en de configuratie teruggeven |
| `versatile_battery_control.repair_history` | historie per kwartier opnieuw uitrekenen met de gemeten batterij- en netwaarden (`days`) |
| `versatile_battery_control.set_state` | de opbrengsttellers of de gemiddelde inkoopprijs van de opgeslagen energie zetten |

## Steun het project

VBC is gratis en open source. Bespaart het je geld of tijd, dan kun je me op een kop koffie trakteren:

[![ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/onrust)

Ideeën, foutmeldingen en pull requests zijn welkom in de [issue tracker](https://github.com/onrust/versatile_battery_control/issues).

## Ontwikkeling

```
python -m venv .venv && .venv/bin/pip install pytest-homeassistant-custom-component
.venv/bin/python -m pytest
```

De rekenmodules (planner, engine, begrenzer, adapter) zijn onafhankelijk van Home Assistant en staan in
`custom_components/versatile_battery_control/logic/`.

## Disclaimer

VBC stuurt een echte batterij aan. De software wordt geleverd zoals hij is, zonder enige garantie. Je bent zelf
verantwoordelijk voor je installatie, je instellingen en het naleven van de garantievoorwaarden van je batterij en de
lokale regels. Resultaten hangen af van prijzen, voorspellingen en instellingen; dit is geen financieel advies.
