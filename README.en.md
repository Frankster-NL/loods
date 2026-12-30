# Loods

[Nederlands](README.md) | **English**

Solar-first charging for the **Zaptec Go 2**. Works out of the box with Home Assistant, or with only a Zaptec login and a HomeWizard P1 meter.

[![Add Loods to Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FFrankster-NL%2Floods)

*Loods* is Dutch for harbour pilot.

> Version 0.2.1. Fast charging and the fuse guard have been seen working on one real Go 2. Solar charging, phase switching and departure plans have **only been tested in simulation**. It starts in observe-only mode for that reason.

## Compared with evcc

evcc supports hundreds of devices, multiple charge points, home battery control and many vehicles. If you need that, use evcc. Loods does one charger, and does these things differently:

| | evcc (December 2026) | Loods |
|---|---|---|
| Zaptec support | Needs a sponsor token | Free, MIT licence |
| Setup with Home Assistant | You add each device or entity | Finds charger, meter, sun, car and price itself |
| Go 2 relay limit (20 per session) | Not counted in its Zaptec driver | Counted; gets more patient as they run out |
| Slow Zaptec telemetry | Uses the reported charge power | Predicts the draw and checks it against the P1 meter |
| Phase switch 1 to 3 | Lowers to the minimum current, then switches | Pauses, switches, resumes |

## Compared with Zaptec Sense

Zaptec's own [Sense](https://www.zaptec.com/charging-solutions/zaptec-sense) also guards the main fuse and charges on solar surplus. It is supported by Zaptec and needs no Home Assistant. Choose Loods if you want to combine sun with a departure time, charge to a battery percentage, put a home battery first, or control charging from Home Assistant. Do not use both on one charger.

## Install in Home Assistant

**From GitHub:** click **Add app repository to my Home Assistant** at the top, then install Loods from the App store. If the button does not work, go to Settings > Apps > App store > ⋮ > Repositories and add `https://github.com/Frankster-NL/loods`.

**Locally:** copy the `loods` folder to your local apps folder, then App store > ⋮ > Check for updates.

Then follow [the manual](loods/DOCS.md#english).

Loods speaks Dutch and English. It follows Home Assistant; change it under **Settings > Language**.

## Without Home Assistant OS

```sh
docker compose up -d --build   # edit docker-compose.yaml first
```

Try it with nothing connected: `cd loods && pip install -r requirements.txt && python -m loods --demo --data /tmp/loods`

## How it is built

| File | Job |
|---|---|
| `controller.py` | All control rules, no I/O |
| `planner.py` | Cheapest quarter-hours before departure, with few starts |
| `chargers/` | Zaptec through Home Assistant, or straight from the cloud |
| `discovery.py` | Finds meters and prices through the Energy dashboard |
| `i18n.py` | Dutch and English names for Home Assistant and the export |
| `sim.py` | House, sun, car and a Go 2 with its quirks, for tests and demo |

Tests: `pip install pytest && PYTHONPATH=loods:tests pytest tests` (the full-program test needs mosquitto, the language test needs Node).

The Zaptec driver is written from [docs.zaptec.com](https://docs.zaptec.com). No evcc code is used: evcc's own Zaptec driver is not under its MIT licence.

Loods is an independent project, not affiliated with Zaptec or evcc. MIT licence.
