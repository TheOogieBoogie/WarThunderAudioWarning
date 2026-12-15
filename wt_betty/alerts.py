"""Stateful War Thunder cockpit warning evaluator with hysteresis, sustain, and cooldowns."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import threading
from typing import Any, Optional

from wt_betty.models import (
    ALERT_DEFINITIONS,
    ORDERED_ALERT_IDS,
    AlertEvent,
    AlertId,
    AlertStatus,
    TelemetrySnapshot,
    format_speed,
)


@dataclass
class _RuleRuntime:
    condition_since: Optional[float] = None
    active: bool = False
    triggered_at: Optional[float] = None
    last_emitted_at: Optional[float] = None
    value_text: str = ""


class AlertEngine:
    """Evaluates TelemetrySnapshots against an aircraft profile and emits prioritized triggers."""

    def __init__(self, max_events: int = 100) -> None:
        self._lock = threading.RLock()
        self._states: dict[str, _RuleRuntime] = {
            alert_id: _RuleRuntime() for alert_id in ORDERED_ALERT_IDS
        }
        self._events: deque[AlertEvent] = deque(maxlen=max_events)

    def reset(self, timestamp: Optional[float] = None) -> list[AlertEvent]:
        with self._lock:
            cleared_events: list[AlertEvent] = []
            for alert_id, rt in self._states.items():
                if rt.active:
                    rt.active = False
                    rt.triggered_at = None
                    if timestamp is not None:
                        ev = AlertEvent(
                            timestamp=timestamp,
                            alert_id=alert_id,
                            kind="cleared",
                            message=f"{ALERT_DEFINITIONS[alert_id].short_label} cleared",
                        )
                        self._events.appendleft(ev)
                        cleared_events.append(ev)
                rt.condition_since = None
                rt.value_text = ""
            return cleared_events

    def record_event(self, event: AlertEvent) -> None:
        with self._lock:
            self._events.appendleft(event)

    def get_recent_events(self, limit: int = 40) -> list[dict[str, Any]]:
        with self._lock:
            return [ev.to_dict() for ev in list(self._events)[:limit]]

    def get_statuses(self, audio_sources: Optional[dict[str, str]] = None) -> dict[str, AlertStatus]:
        sources = audio_sources or {}
        with self._lock:
            result: dict[str, AlertStatus] = {}
            for alert_id in ORDERED_ALERT_IDS:
                defn = ALERT_DEFINITIONS[alert_id]
                rt = self._states[alert_id]
                result[alert_id] = AlertStatus(
                    alert_id=alert_id,
                    active=rt.active,
                    triggered_at=rt.triggered_at,
                    last_played_at=rt.last_emitted_at,
                    value_text=rt.value_text,
                    severity=defn.severity,
                    priority=defn.priority,
                    label=defn.label,
                    short_label=defn.short_label,
                    audio_source=sources.get(alert_id, "generated"),
                )
            return result

    def evaluate(
        self,
        snapshot: TelemetrySnapshot,
        profile: dict[str, Any],
        audio_sources: Optional[dict[str, str]] = None,
        speed_unit: str = "kmh",
    ) -> tuple[list[tuple[str, int, str]], dict[str, AlertStatus], list[AlertEvent]]:
        """Evaluate one telemetry tick.

        Returns:
            triggers: list of (alert_id, priority, value_text) sorted by priority descending
            statuses: dict[alert_id, AlertStatus]
            new_events: list of AlertEvent generated during this tick
        """
        with self._lock:
            now = snapshot.timestamp
            if not snapshot.connected or not snapshot.valid or (snapshot.army and snapshot.army != "air"):
                cleared = self.reset(timestamp=now)
                return [], self.get_statuses(audio_sources), cleared

            thresholds = profile.get("thresholds", {})
            alerts_cfg = profile.get("alerts", {})

            airborne_min_ias = float(thresholds.get("airborne_min_ias_kmh", 80.0))
            is_airborne = (snapshot.ias_kmh >= airborne_min_ias) or (
                snapshot.gear_pct is not None and snapshot.gear_pct < 5.0 and snapshot.ias_kmh > 40.0
            )

            # Evaluate stall condition first so high_aoa yields cleanly to stall
            stall_condition, stall_text = self._check_stall(snapshot, thresholds, is_airborne, speed_unit)
            stall_enabled = bool(alerts_cfg.get(AlertId.STALL, {}).get("enabled", True))
            stall_engaged = stall_enabled and (stall_condition or self._states[AlertId.STALL].active)

            checks: dict[str, tuple[bool, str]] = {
                AlertId.WING_RIP: self._check_wing_rip(snapshot, thresholds, speed_unit),
                AlertId.STALL: (stall_condition, stall_text),
                AlertId.OVER_G: self._check_over_g(snapshot, thresholds, is_airborne),
                AlertId.HIGH_AOA: self._check_high_aoa(snapshot, thresholds, is_airborne, stall_engaged),
                AlertId.GEAR_OVERSPEED: self._check_gear_overspeed(snapshot, thresholds, speed_unit),
                AlertId.WATER_OVERHEAT: self._check_water_overheat(snapshot, thresholds),
                AlertId.OIL_OVERHEAT: self._check_oil_overheat(snapshot, thresholds),
                AlertId.LOW_FUEL: self._check_low_fuel(snapshot, thresholds, is_airborne),
            }

            triggers: list[tuple[str, int, str]] = []
            new_events: list[AlertEvent] = []
            sources = audio_sources or {}

            for alert_id in ORDERED_ALERT_IDS:
                defn = ALERT_DEFINITIONS[alert_id]
                rt = self._states[alert_id]
                cfg = alerts_cfg.get(alert_id, {})
                enabled = bool(cfg.get("enabled", True))
                sustain_sec = max(0.0, float(cfg.get("sustain_sec", defn.default_sustain_sec)))
                cooldown_sec = max(0.2, float(cfg.get("cooldown_sec", defn.default_cooldown_sec)))

                cond, value_text = checks[alert_id]
                if not enabled:
                    cond = False

                if cond:
                    rt.value_text = value_text
                    if rt.condition_since is None:
                        rt.condition_since = now

                    if not rt.active and (now - rt.condition_since) >= sustain_sec:
                        rt.active = True
                        rt.triggered_at = now
                        rt.last_emitted_at = now
                        triggers.append((alert_id, defn.priority, value_text))
                        ev = AlertEvent(
                            timestamp=now,
                            alert_id=alert_id,
                            kind="triggered",
                            message=f"{defn.short_label}: {value_text}",
                            audio_source=sources.get(alert_id, "generated"),
                        )
                        self._events.appendleft(ev)
                        new_events.append(ev)
                    elif rt.active:
                        if rt.last_emitted_at is None or (now - rt.last_emitted_at) >= cooldown_sec:
                            rt.last_emitted_at = now
                            triggers.append((alert_id, defn.priority, value_text))
                else:
                    rt.condition_since = None
                    if rt.active:
                        rt.active = False
                        rt.triggered_at = None
                        ev = AlertEvent(
                            timestamp=now,
                            alert_id=alert_id,
                            kind="cleared",
                            message=f"{defn.short_label} cleared",
                        )
                        self._events.appendleft(ev)
                        new_events.append(ev)
                    rt.value_text = ""

            triggers.sort(key=lambda item: item[1], reverse=True)
            return triggers, self.get_statuses(audio_sources), new_events

    def _check_wing_rip(
        self, s: TelemetrySnapshot, th: dict[str, Any], speed_unit: str = "kmh"
    ) -> tuple[bool, str]:
        rt = self._states[AlertId.WING_RIP]
        ias_lim = float(th.get("wing_rip_ias_kmh", 680.0))
        mach_lim = float(th.get("wing_rip_mach", 0.0))

        ias_hit = s.ias_kmh >= ias_lim
        mach_hit = mach_lim > 0.0 and s.mach >= mach_lim
        if not rt.active:
            active = ias_hit or mach_hit
        else:
            ias_clear = s.ias_kmh < (ias_lim - 20.0)
            mach_clear = mach_lim <= 0.0 or s.mach < (mach_lim - 0.03)
            active = not (ias_clear and mach_clear)

        spd = format_speed(s.ias_kmh, speed_unit)
        if mach_hit and not ias_hit:
            text = f"M {s.mach:.2f} (IAS {spd})"
        else:
            text = f"IAS {spd} (M {s.mach:.2f})"
        return active, text

    def _check_stall(
        self,
        s: TelemetrySnapshot,
        th: dict[str, Any],
        is_airborne: bool,
        speed_unit: str = "kmh",
    ) -> tuple[bool, str]:
        if not is_airborne:
            return False, ""
        rt = self._states[AlertId.STALL]
        stall_aoa = float(th.get("stall_aoa_deg", 18.0))
        stall_ias = float(th.get("stall_ias_kmh", 155.0))
        gear_retracted = s.gear_pct is None or s.gear_pct < 50.0

        aoa_abs = abs(s.aoa_deg)
        aoa_hit = aoa_abs >= stall_aoa
        ias_hit = gear_retracted and s.ias_kmh <= stall_ias

        if not rt.active:
            active = aoa_hit or ias_hit
        else:
            aoa_clear = aoa_abs < (stall_aoa - 2.0)
            ias_clear = (not gear_retracted) or (s.ias_kmh > (stall_ias + 15.0))
            active = not (aoa_clear and ias_clear)

        spd = format_speed(s.ias_kmh, speed_unit)
        if aoa_hit:
            text = f"AoA {s.aoa_deg:.1f}° / IAS {spd}"
        else:
            text = f"IAS {spd} / AoA {s.aoa_deg:.1f}°"
        return active, text

    def _check_over_g(
        self,
        s: TelemetrySnapshot,
        th: dict[str, Any],
        is_airborne: bool,
    ) -> tuple[bool, str]:
        if not is_airborne:
            return False, ""
        rt = self._states[AlertId.OVER_G]
        max_g = float(th.get("max_g", 8.5))
        if not rt.active:
            active = s.g_load >= max_g
        else:
            active = s.g_load >= (max_g - 1.0)
        return active, f"{s.g_load:.1f} G"

    def _check_high_aoa(
        self,
        s: TelemetrySnapshot,
        th: dict[str, Any],
        is_airborne: bool,
        stall_engaged: bool,
    ) -> tuple[bool, str]:
        if not is_airborne or stall_engaged:
            return False, ""
        rt = self._states[AlertId.HIGH_AOA]
        high_aoa = float(th.get("high_aoa_deg", 14.0))
        aoa_abs = abs(s.aoa_deg)
        if not rt.active:
            active = aoa_abs >= high_aoa
        else:
            active = aoa_abs >= (high_aoa - 2.0)
        return active, f"AoA {s.aoa_deg:.1f}°"

    def _check_gear_overspeed(
        self, s: TelemetrySnapshot, th: dict[str, Any], speed_unit: str = "kmh"
    ) -> tuple[bool, str]:
        if s.gear_pct is None:
            return False, ""
        rt = self._states[AlertId.GEAR_OVERSPEED]
        gear_max_ias = float(th.get("gear_max_ias_kmh", 260.0))
        if not rt.active:
            active = s.gear_pct > 10.0 and s.ias_kmh >= gear_max_ias
        else:
            active = s.gear_pct > 5.0 and s.ias_kmh >= (gear_max_ias - 15.0)
        return active, f"Gear {s.gear_pct:.0f}% @ {format_speed(s.ias_kmh, speed_unit)}"

    def _check_water_overheat(self, s: TelemetrySnapshot, th: dict[str, Any]) -> tuple[bool, str]:
        if s.max_water_temp_c is None:
            return False, ""
        rt = self._states[AlertId.WATER_OVERHEAT]
        limit_c = float(th.get("water_overheat_c", 112.0))
        if not rt.active:
            active = s.max_water_temp_c >= limit_c
        else:
            active = s.max_water_temp_c >= (limit_c - 4.0)
        eng = f" #{s.hottest_water_engine}" if s.hottest_water_engine and len(s.water_temps_c) > 1 else ""
        return active, f"Water{eng} {s.max_water_temp_c:.0f}°C"

    def _check_oil_overheat(self, s: TelemetrySnapshot, th: dict[str, Any]) -> tuple[bool, str]:
        if s.max_oil_temp_c is None:
            return False, ""
        rt = self._states[AlertId.OIL_OVERHEAT]
        limit_c = float(th.get("oil_overheat_c", 105.0))
        if not rt.active:
            active = s.max_oil_temp_c >= limit_c
        else:
            active = s.max_oil_temp_c >= (limit_c - 4.0)
        eng = f" #{s.hottest_oil_engine}" if s.hottest_oil_engine and len(s.oil_temps_c) > 1 else ""
        return active, f"Oil{eng} {s.max_oil_temp_c:.0f}°C"

    def _check_low_fuel(
        self,
        s: TelemetrySnapshot,
        th: dict[str, Any],
        is_airborne: bool,
    ) -> tuple[bool, str]:
        engine_running = s.max_rpm is not None and s.max_rpm > 100.0
        if not is_airborne and not engine_running:
            return False, ""
        if s.fuel_pct is None or s.fuel_max_kg is None or s.fuel_max_kg <= 0.0:
            return False, ""
        rt = self._states[AlertId.LOW_FUEL]
        limit_pct = float(th.get("low_fuel_pct", 15.0))
        if not rt.active:
            active = s.fuel_pct <= limit_pct
        else:
            active = s.fuel_pct <= (limit_pct + 3.0)
        kg_str = f" ({s.fuel_kg:.0f} kg)" if s.fuel_kg is not None else ""
        return active, f"Fuel {s.fuel_pct:.1f}%{kg_str}"
