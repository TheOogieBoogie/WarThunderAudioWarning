"""War Thunder /state & /indicators HTTP client and built-in Flight Telemetry Simulator."""

from __future__ import annotations

import copy
import json
import re
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Optional

from wt_betty.models import TelemetrySnapshot

_OIL_TEMP_RE = re.compile(r"^oil temp(?: (\d+))?, C$", re.IGNORECASE)
_WATER_TEMP_RE = re.compile(r"^water temp(?: (\d+))?, C$", re.IGNORECASE)
_RPM_RE = re.compile(r"^RPM(?: (\d+))?$", re.IGNORECASE)


def _to_float(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num != num:  # NaN check
        return None
    return num


def parse_telemetry(
    state_json: Optional[dict[str, Any]],
    indicators_json: Optional[dict[str, Any]] = None,
    timestamp: Optional[float] = None,
    source: str = "war_thunder",
) -> TelemetrySnapshot:
    """Parse raw War Thunder /state and /indicators JSON payloads into a TelemetrySnapshot."""
    now = time.time() if timestamp is None else timestamp
    if not isinstance(state_json, dict):
        return TelemetrySnapshot(timestamp=now, connected=False, valid=False, source=source)

    state_valid = bool(state_json.get("valid", False))
    ind_valid = bool(indicators_json.get("valid", False)) if isinstance(indicators_json, dict) else False

    army = ""
    aircraft_type = ""
    if isinstance(indicators_json, dict) and (
        ind_valid or indicators_json.get("type") or indicators_json.get("army")
    ):
        if indicators_json.get("army"):
            army = str(indicators_json["army"]).strip().lower()
        if indicators_json.get("type"):
            aircraft_type = str(indicators_json["type"]).strip()

    if not army and state_valid:
        # /state flight parameters belong to an active aircraft even when /indicators is unavailable.
        army = "air"

    oil_temps: dict[int, float] = {}
    water_temps: dict[int, float] = {}
    rpms: list[float] = []
    for key, raw_val in state_json.items():
        val = _to_float(raw_val)
        if val is None:
            continue
        m_oil = _OIL_TEMP_RE.match(key)
        if m_oil:
            eng_idx = int(m_oil.group(1)) if m_oil.group(1) else 1
            oil_temps[eng_idx] = val
            continue
        m_water = _WATER_TEMP_RE.match(key)
        if m_water:
            eng_idx = int(m_water.group(1)) if m_water.group(1) else 1
            water_temps[eng_idx] = val
            continue
        if _RPM_RE.match(key):
            rpms.append(val)

    max_rpm: Optional[float] = max(rpms) if rpms else None

    max_oil_temp: Optional[float] = None
    hottest_oil_eng: Optional[int] = None
    if oil_temps:
        hottest_oil_eng, max_oil_temp = max(oil_temps.items(), key=lambda item: item[1])

    max_water_temp: Optional[float] = None
    hottest_water_eng: Optional[int] = None
    if water_temps:
        hottest_water_eng, max_water_temp = max(water_temps.items(), key=lambda item: item[1])

    fuel_kg = _to_float(state_json.get("Mfuel, kg"))
    fuel_max_kg = _to_float(state_json.get("Mfuel0, kg"))
    fuel_pct: Optional[float] = None
    if fuel_kg is not None and fuel_max_kg is not None and fuel_max_kg > 0.0:
        fuel_pct = max(0.0, min(100.0, (fuel_kg / fuel_max_kg) * 100.0))

    ias_kmh = _to_float(state_json.get("IAS, km/h")) or 0.0
    tas_kmh = _to_float(state_json.get("TAS, km/h")) or 0.0
    mach = _to_float(state_json.get("M")) or 0.0
    aoa_deg = _to_float(state_json.get("AoA, deg")) or 0.0
    aos_deg = _to_float(state_json.get("AoS, deg")) or 0.0
    g_load = _to_float(state_json.get("Ny"))
    if g_load is None:
        g_load = 1.0
    altitude_m = _to_float(state_json.get("H, m")) or 0.0
    vertical_speed_ms = _to_float(state_json.get("Vy, m/s")) or 0.0
    gear_pct = _to_float(state_json.get("gear, %"))
    flaps_pct = _to_float(state_json.get("flaps, %"))
    airbrake_pct = _to_float(state_json.get("airbrake, %"))

    # /state is the authoritative heartbeat for active flight telemetry.
    # War Thunder frequently returns {"valid": false} on /indicators for aircraft
    # without full cockpit indicator exports or in certain views/modes.
    is_valid = state_valid

    return TelemetrySnapshot(
        timestamp=now,
        connected=True,
        valid=is_valid,
        indicators_valid=ind_valid,
        army=army,
        aircraft_type=aircraft_type,
        ias_kmh=ias_kmh,
        tas_kmh=tas_kmh,
        mach=mach,
        aoa_deg=aoa_deg,
        aos_deg=aos_deg,
        g_load=g_load,
        altitude_m=altitude_m,
        vertical_speed_ms=vertical_speed_ms,
        gear_pct=gear_pct,
        flaps_pct=flaps_pct,
        airbrake_pct=airbrake_pct,
        fuel_kg=fuel_kg,
        fuel_max_kg=fuel_max_kg,
        fuel_pct=fuel_pct,
        oil_temps_c=oil_temps,
        water_temps_c=water_temps,
        max_oil_temp_c=max_oil_temp,
        hottest_oil_engine=hottest_oil_eng,
        max_water_temp_c=max_water_temp,
        hottest_water_engine=hottest_water_eng,
        max_rpm=max_rpm,
        source=source,
    )


class WarThunderClient:
    """Polls War Thunder's local HTTP telemetry server (default http://127.0.0.1:8111)."""

    def __init__(self, base_url: str = "http://127.0.0.1:8111", timeout: float = 0.4) -> None:
        self._lock = threading.Lock()
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def set_base_url(self, base_url: str) -> None:
        with self._lock:
            self.base_url = base_url.rstrip("/")

    def _fetch_json(self, url: str) -> Optional[dict[str, Any]]:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None

    def poll(self) -> TelemetrySnapshot:
        with self._lock:
            base_url = self.base_url
        now = time.time()
        try:
            state_json = self._fetch_json(f"{base_url}/state")
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, json.JSONDecodeError):
            return TelemetrySnapshot(timestamp=now, connected=False, valid=False, source="war_thunder")

        indicators_json: Optional[dict[str, Any]] = None
        try:
            indicators_json = self._fetch_json(f"{base_url}/indicators")
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, json.JSONDecodeError):
            indicators_json = None

        return parse_telemetry(state_json, indicators_json, timestamp=now, source="war_thunder")


SIMULATOR_SCENARIOS: dict[str, dict[str, Any]] = {
    "cruise": {
        "label": "Level Cruise (Safe)",
        "aircraft_type": "bf-109f-4",
        "ias_kmh": 420.0,
        "tas_kmh": 455.0,
        "mach": 0.37,
        "aoa_deg": 3.0,
        "g_load": 1.0,
        "altitude_m": 2500.0,
        "vertical_speed_ms": 0.0,
        "gear_pct": 0.0,
        "oil_temp_c": 78.0,
        "water_temp_c": 84.0,
        "fuel_pct": 65.0,
        "fuel_max_kg": 350.0,
    },
    "runway_idle": {
        "label": "Runway Idle (Safe)",
        "aircraft_type": "bf-109f-4",
        "ias_kmh": 0.0,
        "tas_kmh": 0.0,
        "mach": 0.0,
        "aoa_deg": 12.0,
        "g_load": 1.0,
        "altitude_m": 45.0,
        "vertical_speed_ms": 0.0,
        "gear_pct": 100.0,
        "oil_temp_c": 60.0,
        "water_temp_c": 65.0,
        "fuel_pct": 95.0,
        "fuel_max_kg": 350.0,
    },
    "high_aoa": {
        "label": "High AoA Turn",
        "aircraft_type": "bf-109f-4",
        "ias_kmh": 320.0,
        "tas_kmh": 340.0,
        "mach": 0.28,
        "aoa_deg": 15.5,
        "g_load": 3.8,
        "altitude_m": 2100.0,
        "vertical_speed_ms": -4.0,
        "gear_pct": 0.0,
        "oil_temp_c": 88.0,
        "water_temp_c": 94.0,
        "fuel_pct": 55.0,
        "fuel_max_kg": 350.0,
    },
    "stall": {
        "label": "Impending Stall",
        "aircraft_type": "bf-109f-4",
        "ias_kmh": 135.0,
        "tas_kmh": 145.0,
        "mach": 0.12,
        "aoa_deg": 21.0,
        "g_load": 0.8,
        "altitude_m": 1200.0,
        "vertical_speed_ms": -14.0,
        "gear_pct": 0.0,
        "oil_temp_c": 82.0,
        "water_temp_c": 89.0,
        "fuel_pct": 50.0,
        "fuel_max_kg": 350.0,
    },
    "wing_rip": {
        "label": "Wing-Rip Dive",
        "aircraft_type": "bf-109f-4",
        "ias_kmh": 790.0,
        "tas_kmh": 830.0,
        "mach": 0.76,
        "aoa_deg": 1.0,
        "g_load": 2.5,
        "altitude_m": 1800.0,
        "vertical_speed_ms": -75.0,
        "gear_pct": 0.0,
        "oil_temp_c": 92.0,
        "water_temp_c": 98.0,
        "fuel_pct": 60.0,
        "fuel_max_kg": 350.0,
    },
    "gear_overspeed": {
        "label": "Gear Overspeed",
        "aircraft_type": "bf-109f-4",
        "ias_kmh": 330.0,
        "tas_kmh": 345.0,
        "mach": 0.28,
        "aoa_deg": 2.0,
        "g_load": 1.1,
        "altitude_m": 600.0,
        "vertical_speed_ms": 8.0,
        "gear_pct": 100.0,
        "oil_temp_c": 84.0,
        "water_temp_c": 90.0,
        "fuel_pct": 85.0,
        "fuel_max_kg": 350.0,
    },
    "overheat": {
        "label": "Engine Overheat",
        "aircraft_type": "bf-109f-4",
        "ias_kmh": 380.0,
        "tas_kmh": 410.0,
        "mach": 0.33,
        "aoa_deg": 4.0,
        "g_load": 1.0,
        "altitude_m": 3200.0,
        "vertical_speed_ms": 12.0,
        "gear_pct": 0.0,
        "oil_temp_c": 116.0,
        "water_temp_c": 122.0,
        "fuel_pct": 48.0,
        "fuel_max_kg": 350.0,
    },
    "low_fuel": {
        "label": "Bingo / Low Fuel",
        "aircraft_type": "bf-109f-4",
        "ias_kmh": 400.0,
        "tas_kmh": 430.0,
        "mach": 0.35,
        "aoa_deg": 3.0,
        "g_load": 1.0,
        "altitude_m": 2200.0,
        "vertical_speed_ms": -2.0,
        "gear_pct": 0.0,
        "oil_temp_c": 85.0,
        "water_temp_c": 90.0,
        "fuel_pct": 8.0,
        "fuel_max_kg": 350.0,
    },
    "over_g": {
        "label": "Over-G Pull",
        "aircraft_type": "bf-109f-4",
        "ias_kmh": 580.0,
        "tas_kmh": 610.0,
        "mach": 0.50,
        "aoa_deg": 11.0,
        "g_load": 9.6,
        "altitude_m": 2000.0,
        "vertical_speed_ms": 15.0,
        "gear_pct": 0.0,
        "oil_temp_c": 88.0,
        "water_temp_c": 95.0,
        "fuel_pct": 55.0,
        "fuel_max_kg": 350.0,
    },
    "jet_supersonic": {
        "label": "F-16 Supersonic Overspeed",
        "aircraft_type": "f_16c_block_50",
        "ias_kmh": 1510.0,
        "tas_kmh": 1680.0,
        "mach": 1.38,
        "aoa_deg": 2.0,
        "g_load": 1.4,
        "altitude_m": 3500.0,
        "vertical_speed_ms": -10.0,
        "gear_pct": 0.0,
        "oil_temp_c": 95.0,
        "water_temp_c": None,
        "fuel_pct": 42.0,
        "fuel_max_kg": 3100.0,
    },
}


class TelemetrySimulator:
    """Interactive mock flight telemetry generator for testing alerts without War Thunder running."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.enabled: bool = False
        self.active_scenario: str = "cruise"
        self._fields: dict[str, Any] = copy.deepcopy(SIMULATOR_SCENARIOS["cruise"])

    def set_enabled(self, enabled: bool) -> None:
        with self._lock:
            self.enabled = bool(enabled)

    def apply_scenario(self, scenario_name: str) -> dict[str, Any]:
        with self._lock:
            if scenario_name not in SIMULATOR_SCENARIOS:
                raise ValueError(f"Unknown scenario: {scenario_name}")
            self.active_scenario = scenario_name
            self._fields = copy.deepcopy(SIMULATOR_SCENARIOS[scenario_name])
            return self.get_state_dict()

    def update_fields(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            for key, val in patch.items():
                if key == "aircraft_type":
                    self._fields["aircraft_type"] = str(val).strip()
                elif key == "water_temp_c" and (val is None or val == ""):
                    self._fields["water_temp_c"] = None
                elif key in (
                    "ias_kmh",
                    "tas_kmh",
                    "mach",
                    "aoa_deg",
                    "g_load",
                    "altitude_m",
                    "vertical_speed_ms",
                    "gear_pct",
                    "oil_temp_c",
                    "water_temp_c",
                    "fuel_pct",
                    "fuel_max_kg",
                ):
                    self._fields[key] = float(val)
            self.active_scenario = "custom"
            return self.get_state_dict()

    def get_state_dict(self) -> dict[str, Any]:
        with self._lock:
            return {
                "enabled": self.enabled,
                "active_scenario": self.active_scenario,
                "fields": copy.deepcopy(self._fields),
                "scenarios": {k: v["label"] for k, v in SIMULATOR_SCENARIOS.items()},
            }

    def snapshot(self) -> TelemetrySnapshot:
        with self._lock:
            f = copy.deepcopy(self._fields)
        now = time.time()
        fuel_max = float(f.get("fuel_max_kg") or 350.0)
        fuel_pct = max(0.0, min(100.0, float(f.get("fuel_pct", 65.0))))
        fuel_kg = fuel_max * (fuel_pct / 100.0)

        state_json: dict[str, Any] = {
            "valid": True,
            "IAS, km/h": float(f.get("ias_kmh", 0.0)),
            "TAS, km/h": float(f.get("tas_kmh", f.get("ias_kmh", 0.0))),
            "M": float(f.get("mach", 0.0)),
            "AoA, deg": float(f.get("aoa_deg", 0.0)),
            "AoS, deg": 0.0,
            "Ny": float(f.get("g_load", 1.0)),
            "H, m": float(f.get("altitude_m", 0.0)),
            "Vy, m/s": float(f.get("vertical_speed_ms", 0.0)),
            "gear, %": float(f.get("gear_pct", 0.0)),
            "flaps, %": 0.0,
            "airbrake, %": 0.0,
            "Mfuel, kg": fuel_kg,
            "Mfuel0, kg": fuel_max,
            "oil temp 1, C": float(f.get("oil_temp_c", 75.0)),
        }
        if f.get("water_temp_c") is not None:
            state_json["water temp 1, C"] = float(f["water_temp_c"])

        indicators_json = {
            "valid": True,
            "army": "air",
            "type": str(f.get("aircraft_type") or "bf-109f-4"),
        }
        return parse_telemetry(state_json, indicators_json, timestamp=now, source="simulator")
