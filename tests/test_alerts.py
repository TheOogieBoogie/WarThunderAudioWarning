"""Tests for stateful cockpit AlertEngine: all 8 rules, sustain, hysteresis, cooldowns, gating."""

import tempfile
import unittest
from pathlib import Path

from wt_betty.alerts import AlertEngine
from wt_betty.models import AlertId, TelemetrySnapshot
from wt_betty.profiles import ProfileManager


def _make_snap(ts: float, **kwargs) -> TelemetrySnapshot:
    defaults = dict(
        timestamp=ts,
        connected=True,
        valid=True,
        army="air",
        aircraft_type="bf-109f-4",
        ias_kmh=420.0,
        tas_kmh=450.0,
        mach=0.36,
        aoa_deg=3.0,
        g_load=1.0,
        altitude_m=2000.0,
        gear_pct=0.0,
        fuel_kg=200.0,
        fuel_max_kg=350.0,
        fuel_pct=57.1,
        oil_temps_c={1: 80.0},
        water_temps_c={1: 85.0},
        max_oil_temp_c=80.0,
        hottest_oil_engine=1,
        max_water_temp_c=85.0,
        hottest_water_engine=1,
    )
    defaults.update(kwargs)
    return TelemetrySnapshot(**defaults)


class TestAlertEngine(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.pm = ProfileManager(Path(self._tmp.name) / "profiles.json")
        self.profile = self.pm.resolve_profile("unknown_prop")  # prop preset
        self.engine = AlertEngine()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_runway_idle_suppresses_stall_aoa_over_g_and_gear(self) -> None:
        for t in (0.0, 0.5, 1.0, 2.0):
            triggers, statuses, _ = self.engine.evaluate(
                _make_snap(t, ias_kmh=0.0, aoa_deg=22.0, g_load=1.0, gear_pct=100.0),
                self.profile,
            )
            self.assertEqual(triggers, [])
            self.assertFalse(statuses[AlertId.STALL].active)
            self.assertFalse(statuses[AlertId.HIGH_AOA].active)
            self.assertFalse(statuses[AlertId.GEAR_OVERSPEED].active)

    def test_tank_or_invalid_clears_and_suppresses_alerts(self) -> None:
        # Trigger wing_rip first
        self.engine.evaluate(_make_snap(0.0, ias_kmh=720.0), self.profile)
        triggers, statuses, _ = self.engine.evaluate(_make_snap(0.3, ias_kmh=720.0), self.profile)
        self.assertEqual(triggers[0][0], AlertId.WING_RIP)
        self.assertTrue(statuses[AlertId.WING_RIP].active)

        # Switch to tank -> clears immediately
        triggers, statuses, _ = self.engine.evaluate(
            _make_snap(0.5, army="tank", ias_kmh=720.0), self.profile
        )
        self.assertEqual(triggers, [])
        self.assertFalse(statuses[AlertId.WING_RIP].active)

    def test_wing_rip_sustain_hysteresis_and_cooldown(self) -> None:
        # First tick starts sustain timer (0.2s)
        triggers, statuses, _ = self.engine.evaluate(_make_snap(10.0, ias_kmh=690.0), self.profile)
        self.assertEqual(triggers, [])
        self.assertFalse(statuses[AlertId.WING_RIP].active)

        # After 0.25s -> triggers!
        triggers, statuses, _ = self.engine.evaluate(_make_snap(10.25, ias_kmh=690.0), self.profile)
        self.assertEqual([t[0] for t in triggers], [AlertId.WING_RIP])
        self.assertTrue(statuses[AlertId.WING_RIP].active)

        # Inside hysteresis band (670 >= 680 - 20 = 660) -> stays active, no repeat before cooldown
        triggers, statuses, _ = self.engine.evaluate(_make_snap(11.0, ias_kmh=670.0), self.profile)
        self.assertEqual(triggers, [])
        self.assertTrue(statuses[AlertId.WING_RIP].active)

        # After cooldown (2.5s) -> repeats
        triggers, _, _ = self.engine.evaluate(_make_snap(12.8, ias_kmh=670.0), self.profile)
        self.assertEqual([t[0] for t in triggers], [AlertId.WING_RIP])

        # Below hysteresis band (655 < 660) -> clears
        triggers, statuses, _ = self.engine.evaluate(_make_snap(13.0, ias_kmh=655.0), self.profile)
        self.assertEqual(triggers, [])
        self.assertFalse(statuses[AlertId.WING_RIP].active)

    def test_high_aoa_yields_to_stall_and_priority_ordering(self) -> None:
        # High AoA (15 deg >= 14, < 18)
        self.engine.evaluate(_make_snap(0.0, aoa_deg=15.0), self.profile)
        triggers, statuses, _ = self.engine.evaluate(_make_snap(0.4, aoa_deg=15.0), self.profile)
        self.assertEqual([t[0] for t in triggers], [AlertId.HIGH_AOA])
        self.assertTrue(statuses[AlertId.HIGH_AOA].active)

        # Escalate to Stall (20 deg >= 18) -> high_aoa clears, stall activates
        self.engine.evaluate(_make_snap(0.5, aoa_deg=20.0), self.profile)
        triggers, statuses, _ = self.engine.evaluate(_make_snap(0.9, aoa_deg=20.0), self.profile)
        self.assertEqual([t[0] for t in triggers], [AlertId.STALL])
        self.assertTrue(statuses[AlertId.STALL].active)
        self.assertFalse(statuses[AlertId.HIGH_AOA].active)

    def test_gear_overheat_fuel_and_over_g_all_trigger_sorted_by_priority(self) -> None:
        snap0 = _make_snap(
            0.0,
            ias_kmh=300.0,
            gear_pct=100.0,
            g_load=9.2,
            max_oil_temp_c=112.0,
            max_water_temp_c=120.0,
            fuel_pct=10.0,
        )
        self.engine.evaluate(snap0, self.profile)
        # Advance past longest sustain (2.0s for low_fuel)
        snap1 = _make_snap(
            2.1,
            ias_kmh=300.0,
            gear_pct=100.0,
            g_load=9.2,
            max_oil_temp_c=112.0,
            max_water_temp_c=120.0,
            fuel_pct=10.0,
        )
        triggers, statuses, _ = self.engine.evaluate(snap1, self.profile)
        triggered_ids = [t[0] for t in triggers]
        self.assertEqual(
            triggered_ids,
            [
                AlertId.OVER_G,
                AlertId.GEAR_OVERSPEED,
                AlertId.WATER_OVERHEAT,
                AlertId.OIL_OVERHEAT,
                AlertId.LOW_FUEL,
            ],
        )
        for aid in triggered_ids:
            self.assertTrue(statuses[aid].active)

    def test_hangar_zero_fuel_does_not_trigger_low_fuel(self) -> None:
        # Hangar / wrecked ground state: valid=True, IAS=1, RPM=0, fuel=0/1701
        for t in (0.0, 1.0, 3.0):
            triggers, statuses, _ = self.engine.evaluate(
                _make_snap(
                    t,
                    ias_kmh=1.0,
                    gear_pct=100.0,
                    max_rpm=0.0,
                    fuel_kg=0.0,
                    fuel_max_kg=1701.0,
                    fuel_pct=0.0,
                ),
                self.profile,
            )
            self.assertEqual(triggers, [])
            self.assertFalse(statuses[AlertId.LOW_FUEL].active)

        # Airborne dead-stick (IAS=350, fuel=0) MUST still trigger low_fuel
        self.engine.evaluate(
            _make_snap(10.0, ias_kmh=350.0, max_rpm=0.0, fuel_kg=0.0, fuel_max_kg=1701.0, fuel_pct=0.0),
            self.profile,
        )
        triggers, statuses, _ = self.engine.evaluate(
            _make_snap(12.2, ias_kmh=350.0, max_rpm=0.0, fuel_kg=0.0, fuel_max_kg=1701.0, fuel_pct=0.0),
            self.profile,
        )
        self.assertEqual([t[0] for t in triggers], [AlertId.LOW_FUEL])
        self.assertTrue(statuses[AlertId.LOW_FUEL].active)

    def test_mph_speed_unit_formats_alert_value_text_in_mph(self) -> None:
        self.engine.evaluate(_make_snap(0.0, ias_kmh=690.0), self.profile, speed_unit="mph")
        triggers, statuses, _ = self.engine.evaluate(
            _make_snap(0.3, ias_kmh=690.0), self.profile, speed_unit="mph"
        )
        self.assertEqual([t[0] for t in triggers], [AlertId.WING_RIP])
        self.assertIn("429 mph", statuses[AlertId.WING_RIP].value_text)


if __name__ == "__main__":
    unittest.main()
