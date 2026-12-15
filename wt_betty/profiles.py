"""Aircraft profile management and auto-classification."""

from __future__ import annotations

import copy
import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Optional

from wt_betty.models import ALERT_DEFINITIONS, TelemetrySnapshot

_MODERN_JET_RE = re.compile(
    r"(?:^|[\W_])("
    r"f[-_]?14|f[-_]?15|f[-_]?16|f[-_]?18|fa[-_]?18|f[-_]?4|f[-_]?5|f[-_]?104|f[-_]?105|f[-_]?111|f[-_]?20|"
    r"mig[-_]?21|mig[-_]?23|mig[-_]?25|mig[-_]?27|mig[-_]?29|"
    r"su[-_]?17|su[-_]?22|su[-_]?24|su[-_]?25|su[-_]?27|su[-_]?30|su[-_]?33|su[-_]?34|su[-_]?39|"
    r"mirage[-_]?2000|mirage[-_]?f1|mirage[-_]?iii|mirage[-_]?5|rafale|kfir|"
    r"ef[-_]?2000|typhoon|jas[-_]?39|gripen|viggen|ja[-_]?37|aj[-_]?37|j[-_]?35|draken|"
    r"j[-_]?7|j[-_]?8|j[-_]?10|j[-_]?11|jh[-_]?7|tornado|harrier|av[-_]?8|jaguar|lightning|f[-_]?100|a[-_]?10"
    r")(?:$|[\W_0-9a-z])",
    re.IGNORECASE,
)

_EARLY_JET_RE = re.compile(
    r"(?:^|[\W_])("
    r"me[-_]?262|he[-_]?162|ar[-_]?234|ho[-_]?229|"
    r"f[-_]?80|p[-_]?80|f[-_]?84|f[-_]?86|f[-_]?89|f2h|f9f|f3d|fj[-_]?4|sabre|"
    r"mig[-_]?9|mig[-_]?15|mig[-_]?17|mig[-_]?19|yak[-_]?15|yak[-_]?17|yak[-_]?23|yak[-_]?38|la[-_]?15|la[-_]?200|il[-_]?28|"
    r"meteor|vampire|venom|sea[-_]?hawk|attacker|swift|hunter|canberra|b[-_]?57|"
    r"a[-_]?4|g[-_]?91|mystere|ouragan|barougan|vautour|etendard|j[-_]?29|tunnan|a[-_]?32|lansen|sk[-_]?60|saab[-_]?105|kikka|r2y2"
    r")(?:$|[\W_0-9a-z])",
    re.IGNORECASE,
)


def _default_alerts_config() -> dict[str, dict[str, Any]]:
    return {
        alert_id: {
            "enabled": True,
            "sustain_sec": definition.default_sustain_sec,
            "cooldown_sec": definition.default_cooldown_sec,
            "phrase": definition.default_phrase,
        }
        for alert_id, definition in ALERT_DEFINITIONS.items()
    }


def _default_profiles_data() -> dict[str, Any]:
    return {
        "presets": {
            "prop": {
                "label": "WWII Piston / Prop",
                "thresholds": {
                    "airborne_min_ias_kmh": 80.0,
                    "high_aoa_deg": 14.0,
                    "stall_aoa_deg": 18.0,
                    "stall_ias_kmh": 155.0,
                    "wing_rip_ias_kmh": 680.0,
                    "wing_rip_mach": 0.78,
                    "gear_max_ias_kmh": 260.0,
                    "oil_overheat_c": 105.0,
                    "water_overheat_c": 112.0,
                    "low_fuel_pct": 15.0,
                    "max_g": 8.5,
                },
                "alerts": _default_alerts_config(),
            },
            "early_jet": {
                "label": "Early / Subsonic Jet",
                "thresholds": {
                    "airborne_min_ias_kmh": 130.0,
                    "high_aoa_deg": 15.0,
                    "stall_aoa_deg": 20.0,
                    "stall_ias_kmh": 200.0,
                    "wing_rip_ias_kmh": 950.0,
                    "wing_rip_mach": 0.92,
                    "gear_max_ias_kmh": 360.0,
                    "oil_overheat_c": 115.0,
                    "water_overheat_c": 120.0,
                    "low_fuel_pct": 15.0,
                    "max_g": 9.5,
                },
                "alerts": _default_alerts_config(),
            },
            "modern_jet": {
                "label": "Supersonic / Modern Jet",
                "thresholds": {
                    "airborne_min_ias_kmh": 160.0,
                    "high_aoa_deg": 18.0,
                    "stall_aoa_deg": 26.0,
                    "stall_ias_kmh": 220.0,
                    "wing_rip_ias_kmh": 1320.0,
                    "wing_rip_mach": 1.25,
                    "gear_max_ias_kmh": 450.0,
                    "oil_overheat_c": 125.0,
                    "water_overheat_c": 130.0,
                    "low_fuel_pct": 15.0,
                    "max_g": 10.5,
                },
                "alerts": _default_alerts_config(),
            },
        },
        "aircraft_overrides": {},
    }


class ProfileManager:
    """Loads, resolves, and persists aircraft threshold presets and overrides."""

    def __init__(self, profiles_path: Path) -> None:
        self.profiles_path = Path(profiles_path)
        self._lock = threading.RLock()
        self._data: dict[str, Any] = _default_profiles_data()
        self.load()

    def load(self) -> None:
        with self._lock:
            if self.profiles_path.exists():
                with self.profiles_path.open("r", encoding="utf-8") as fh:
                    loaded = json.load(fh)
                if isinstance(loaded, dict) and "presets" in loaded:
                    self._data = loaded
                    self._data.setdefault("aircraft_overrides", {})
                    return
            self._data = _default_profiles_data()
            self._save_unlocked()

    def _save_unlocked(self) -> None:
        self.profiles_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.profiles_path.with_suffix(".json.tmp")
        with tmp_path.open("w", encoding="utf-8") as fh:
            json.dump(self._data, fh, indent=2)
        os.replace(tmp_path, self.profiles_path)

    def get_all_data(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data)

    def classify_aircraft(
        self,
        aircraft_type: str,
        telemetry: Optional[TelemetrySnapshot] = None,
    ) -> str:
        name = (aircraft_type or "").strip()
        if name:
            if _MODERN_JET_RE.search(name):
                return "modern_jet"
            if _EARLY_JET_RE.search(name):
                return "early_jet"
        if telemetry is not None:
            if telemetry.mach >= 0.88:
                return "modern_jet"
            if telemetry.ias_kmh >= 760.0 and telemetry.max_water_temp_c is None:
                return "early_jet"
            if (
                telemetry.max_rpm is not None
                and telemetry.max_rpm >= 5500.0
                and telemetry.max_water_temp_c is None
            ):
                return "early_jet"
        return "prop"

    def _find_override_key(self, aircraft_type: str) -> Optional[str]:
        overrides = self._data.get("aircraft_overrides", {})
        if aircraft_type in overrides:
            return aircraft_type
        lower = aircraft_type.lower()
        for key in overrides:
            if key.lower() == lower:
                return key
        return None

    def resolve_profile(
        self,
        aircraft_type: str = "",
        telemetry: Optional[TelemetrySnapshot] = None,
    ) -> dict[str, Any]:
        with self._lock:
            clean_type = (aircraft_type or "").strip()
            override_key = self._find_override_key(clean_type) if clean_type else None
            override = self._data["aircraft_overrides"].get(override_key) if override_key else None

            if override and override.get("base_preset") in self._data["presets"]:
                base_preset = override["base_preset"]
            else:
                base_preset = self.classify_aircraft(clean_type, telemetry)
                if base_preset not in self._data["presets"]:
                    base_preset = "prop"

            preset_data = self._data["presets"][base_preset]
            merged_thresholds = copy.deepcopy(preset_data.get("thresholds", {}))
            merged_alerts = _default_alerts_config()
            for alert_id, cfg in preset_data.get("alerts", {}).items():
                if alert_id in merged_alerts and isinstance(cfg, dict):
                    merged_alerts[alert_id].update(cfg)

            if override:
                for key, val in override.get("thresholds", {}).items():
                    merged_thresholds[key] = val
                for alert_id, cfg in override.get("alerts", {}).items():
                    if alert_id in merged_alerts and isinstance(cfg, dict):
                        merged_alerts[alert_id].update(cfg)

            return {
                "aircraft_type": clean_type or "default",
                "base_preset": base_preset,
                "preset_label": preset_data.get("label", base_preset),
                "has_override": override is not None,
                "manual": False,
                "thresholds": merged_thresholds,
                "alerts": merged_alerts,
            }

    def resolve_manual_profile(self, manual_profile: str) -> Optional[dict[str, Any]]:
        """Resolve an explicitly locked profile ('preset:<name>' or 'aircraft:<id>')."""
        spec = (manual_profile or "").strip()
        if not spec:
            return None
        with self._lock:
            if spec.startswith("preset:"):
                preset_name = spec.split(":", 1)[1].strip()
                if preset_name not in self._data["presets"]:
                    return None
                preset_data = self._data["presets"][preset_name]
                merged_alerts = _default_alerts_config()
                for alert_id, cfg in preset_data.get("alerts", {}).items():
                    if alert_id in merged_alerts and isinstance(cfg, dict):
                        merged_alerts[alert_id].update(cfg)
                return {
                    "aircraft_type": "default",
                    "base_preset": preset_name,
                    "preset_label": preset_data.get("label", preset_name),
                    "has_override": False,
                    "manual": True,
                    "thresholds": copy.deepcopy(preset_data.get("thresholds", {})),
                    "alerts": merged_alerts,
                }
            if spec.startswith("aircraft:"):
                ac_id = spec.split(":", 1)[1].strip()
                if not ac_id:
                    return None
                resolved = self.resolve_profile(ac_id)
                resolved["manual"] = True
                return resolved
        return None

    def list_selectable_profiles(self) -> list[dict[str, str]]:
        """Return options for the Web UI Profile Lock dropdown."""
        with self._lock:
            items: list[dict[str, str]] = [{"value": "", "label": "Auto-Detect"}]
            for preset_id, pdata in self._data.get("presets", {}).items():
                items.append(
                    {
                        "value": f"preset:{preset_id}",
                        "label": f"Preset: {pdata.get('label', preset_id)}",
                    }
                )
            for ac_id in sorted(self._data.get("aircraft_overrides", {}).keys()):
                items.append({"value": f"aircraft:{ac_id}", "label": f"Aircraft: {ac_id}"})
            return items

    def save_aircraft_override(
        self,
        aircraft_type: str,
        base_preset: str,
        thresholds: Optional[dict[str, Any]] = None,
        alerts: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        clean_type = (aircraft_type or "").strip()
        if not clean_type:
            raise ValueError("aircraft_type must be non-empty")
        with self._lock:
            if base_preset not in self._data["presets"]:
                raise ValueError(f"Unknown base_preset: {base_preset}")

            existing_key = self._find_override_key(clean_type)
            target_key = existing_key or clean_type
            entry: dict[str, Any] = {"base_preset": base_preset}
            if thresholds:
                entry["thresholds"] = {k: float(v) for k, v in thresholds.items()}
            if alerts:
                cleaned_alerts: dict[str, dict[str, Any]] = {}
                for alert_id, cfg in alerts.items():
                    if alert_id in ALERT_DEFINITIONS and isinstance(cfg, dict):
                        cleaned_alerts[alert_id] = {
                            "enabled": bool(cfg.get("enabled", True)),
                            "sustain_sec": max(0.0, float(cfg.get("sustain_sec", ALERT_DEFINITIONS[alert_id].default_sustain_sec))),
                            "cooldown_sec": max(0.2, float(cfg.get("cooldown_sec", ALERT_DEFINITIONS[alert_id].default_cooldown_sec))),
                            "phrase": str(cfg.get("phrase", ALERT_DEFINITIONS[alert_id].default_phrase)).strip()
                            or ALERT_DEFINITIONS[alert_id].default_phrase,
                        }
                if cleaned_alerts:
                    entry["alerts"] = cleaned_alerts

            self._data["aircraft_overrides"][target_key] = entry
            self._save_unlocked()
            return self.resolve_profile(target_key)

    def delete_aircraft_override(self, aircraft_type: str) -> bool:
        clean_type = (aircraft_type or "").strip()
        with self._lock:
            key = self._find_override_key(clean_type)
            if not key:
                return False
            del self._data["aircraft_overrides"][key]
            self._save_unlocked()
            return True

    def update_preset(
        self,
        preset_name: str,
        thresholds: Optional[dict[str, Any]] = None,
        alerts: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        with self._lock:
            if preset_name not in self._data["presets"]:
                raise ValueError(f"Unknown preset: {preset_name}")
            preset = self._data["presets"][preset_name]
            if thresholds:
                for k, v in thresholds.items():
                    preset["thresholds"][k] = float(v)
            if alerts:
                preset.setdefault("alerts", _default_alerts_config())
                for alert_id, cfg in alerts.items():
                    if alert_id in ALERT_DEFINITIONS and isinstance(cfg, dict):
                        preset["alerts"].setdefault(alert_id, {})
                        preset["alerts"][alert_id].update(
                            {
                                "enabled": bool(cfg.get("enabled", True)),
                                "sustain_sec": max(0.0, float(cfg.get("sustain_sec", ALERT_DEFINITIONS[alert_id].default_sustain_sec))),
                                "cooldown_sec": max(0.2, float(cfg.get("cooldown_sec", ALERT_DEFINITIONS[alert_id].default_cooldown_sec))),
                                "phrase": str(cfg.get("phrase", ALERT_DEFINITIONS[alert_id].default_phrase)).strip()
                                or ALERT_DEFINITIONS[alert_id].default_phrase,
                            }
                        )
            self._save_unlocked()
            return copy.deepcopy(preset)

    def get_phrases_for_profile(self, profile: Optional[dict[str, Any]] = None) -> dict[str, str]:
        alerts = (profile or {}).get("alerts", {})
        phrases: dict[str, str] = {}
        for alert_id, definition in ALERT_DEFINITIONS.items():
            cfg = alerts.get(alert_id, {})
            phrases[alert_id] = str(cfg.get("phrase") or definition.default_phrase)
        return phrases
