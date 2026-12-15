# War Thunder Custom "Bitching Betty" Voice Warning System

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

## Quick Start

1. Double-click `start_betty.bat` or run:
   ```powershell
   python main.py
   ```
2. Your browser will open the Cockpit Dashboard at `http://127.0.0.1:8765`.
3. Launch **War Thunder** and enter a test flight or battle (War Thunder serves local telemetry on `http://localhost:8111` automatically on PC).
4. Want to test right now without War Thunder open? Open the **Flight Simulator** tab in the dashboard (or run `python main.py --sim`) and click any scenario preset!

## CLI Options

```powershell
python main.py --sim                  # Start in Simulator Mode
python main.py --port 8765            # Custom web UI port
python main.py --no-browser           # Run headless without opening browser
python main.py --regenerate-voices    # Rebuild generated WAV voice pack
python main.py --generate-only        # Generate voice pack WAVs and exit
```

## Custom Voice Callouts

Place any 16-bit PCM `.wav` file into `voice_packs/<pack_name>/custom/` using these exact filenames:

- `wing_rip.wav`
- `stall.wav`
- `over_g.wav`
- `high_aoa.wav`
- `gear_overspeed.wav`
- `water_overheat.wav`
- `oil_overheat.wav`
- `low_fuel.wav`

Files in `custom/` hot-reload automatically and take priority over `generated/`.

## Sharing With Friends

### Option 1 — Standalone Windows App (No Python Needed!)
1. Double-click `build_exe.bat` (installs PyInstaller if needed and builds `dist\WTBetty\WTBetty.exe` with `config/`, `static/`, and all pre-generated `voice_packs/`).
2. Right-click `dist\WTBetty` → **Compress to ZIP file** and send it to your friends (Discord/Google Drive/etc.).
3. Your friends just unzip and double-click **`WTBetty.exe`** — no Python, pip, or ffmpeg required!

### Option 2 — Zip the Project Folder (If Friends Have Python 3)
1. Zip the entire `WarThunderAudioWarning` folder (keep the pre-generated `voice_packs/` folder inside!).
2. Friends unzip and double-click **`start_betty.bat`**. Because the realistic neural `.wav` files are already pre-generated inside `voice_packs/`, they don't need to install `edge-tts` or `ffmpeg` unless they want to regenerate custom phrases.

### Option 3 — GitHub Repository
Push this folder to a GitHub repo (or upload the zipped `dist\WTBetty` folder to a **GitHub Release**) so friends can always download the latest version cleanly.

## Running Tests

```powershell
python -m unittest discover -s tests -v
```
