# War Thunder Custom "B*tching Betty" Voice Warning System

A zero-dependency Python cockpit voice warning system for **War Thunder**. It polls War Thunder's built-in local telemetry server (`http://127.0.0.1:8111/state` and `/indicators`) and triggers prioritized cockpit audio callouts when your aircraft hits critical flight thresholds.

## Features

- **8 Cockpit Alerts with Hysteresis, Sustain Debounce & Priority Preemption**:
  - `wing_rip` — Wing-rip overspeed (IAS km/h or Mach limit)
  - `stall` — Impending stall (high AoA or low IAS when airborne with gear retracted)
  - `over_g` — Structural over-G limit (`Ny`)
  - `high_aoa` — High angle of attack (`AoA, deg`, cleanly yields to Stall)
  - `gear_overspeed` — Landing gear left down at high speed (`gear, %` + IAS)
  - `water_overheat` — Multi-engine coolant/water overheat (`water temp N, C`)
  - `oil_overheat` — Multi-engine oil overheat (`oil temp N, C`)
  - `low_fuel` — Bingo / low fuel percentage (`Mfuel, kg` / `Mfuel0, kg`)
- **Smart Flight Gating**: Automatically ignores menus, hangar, ground vehicles (`army != "air"`), and runway idle states so Betty won't spam stall alerts on the airfield.
- **Auto-Detected Aircraft Profiles**: Classifies aircraft into `prop`, `early_jet`, or `modern_jet` presets using `/indicators["type"]` and telemetry hints, with per-aircraft custom overrides saved to `config/profiles.json`.
- **2 Built-In Realistic Neural Voice Packs** (24 kHz Microsoft Azure Neural TTS with offline SAPI5 fallback):
  - `default` (**Military Betty** — `en-US-AriaNeural` + cockpit headset EQ & military chimes)
  - `male` (**Tactical Male** — `en-US-ChristopherNeural` + cockpit headset EQ & military chimes)
  - Drop your own `.wav` files into `voice_packs/<pack>/custom/` (e.g., `stall.wav`, `wing_rip.wav`) to immediately override any callout.
- **KM/H & MPH Toggle**: One-click `UNITS: KM/H` / `UNITS: MPH` toggle in the top bar converts HUD, annunciators, simulator, and threshold editor automatically.
- **Built-In Auto-Updater**: Checks [GitHub Releases](https://github.com/TheOogieBoogie/WarThunderAudioWarning/releases) automatically on startup and lets you install new releases in one click while preserving your `config/settings.json`, `config/profiles.json`, and custom WAVs.
- **Cockpit MFD Web Dashboard + Built-in Flight Simulator**: Live HUD telemetry, glowing Master Caution/Warning annunciator panel, interactive threshold editor, and a 10-scenario Flight Telemetry Simulator to test every alert without opening War Thunder.
