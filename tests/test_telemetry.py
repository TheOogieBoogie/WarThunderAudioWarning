"""Tests for War Thunder /state & /indicators telemetry parsing and simulator."""

import unittest

from wt_betty.telemetry import TelemetrySimulator, parse_telemetry


class TestTelemetryParsing(unittest.TestCase):
    def test_full_multi_engine_prop_payload(self) -> None:
        state = {
            "valid": True,
            "IAS, km/h": 410,
            "TAS, km/h": 445,
            "M": 0.36,
            "AoA, deg": 6.4,
            "AoS, deg": -0.5,
            "Ny": 2.2,
            "H, m": 3200,
            "Vy, m/s": 8.5,
            "gear, %": 0,
            "flaps, %": 20,
            "airbrake, %": 0,
            "Mfuel, kg": 120,
            "Mfuel0, kg": 400,
            "oil temp 1, C": 92,
            "oil temp 2, C": 111,
            "water temp 1, C": 118,
            "water temp 2, C": 103,
        }
        indicators = {"valid": True, "army": "air", "type": "p-38l"}
        snap = parse_telemetry(state, indicators, timestamp=100.0)

        self.assertTrue(snap.connected)
        self.assertTrue(snap.valid)
        self.assertEqual(snap.army, "air")
        self.assertEqual(snap.aircraft_type, "p-38l")
        self.assertAlmostEqual(snap.ias_kmh, 410.0)
        self.assertAlmostEqual(snap.fuel_pct, 30.0)
        self.assertEqual(snap.max_oil_temp_c, 111.0)
        self.assertEqual(snap.hottest_oil_engine, 2)
        self.assertEqual(snap.max_water_temp_c, 118.0)
        self.assertEqual(snap.hottest_water_engine, 1)

    def test_jet_missing_water_and_fixed_gear_missing_gear(self) -> None:
        state = {
            "valid": True,
            "IAS, km/h": 1100,
            "M": 1.05,
            "AoA, deg": 4.0,
            "Ny": 1.0,
            "Mfuel, kg": 500,
            "Mfuel0, kg": 0,  # Zero-division guard
            "oil temp 1, C": 98,
        }
        indicators = {"valid": True, "army": "air", "type": "f_16c_block_50"}
        snap = parse_telemetry(state, indicators, timestamp=101.0)

        self.assertIsNone(snap.gear_pct)
        self.assertIsNone(snap.max_water_temp_c)
        self.assertIsNone(snap.fuel_pct)
        self.assertEqual(snap.max_oil_temp_c, 98.0)

    def test_tank_vehicle_is_identified_as_tank(self) -> None:
        state = {"valid": True, "IAS, km/h": 0}
        indicators = {"valid": True, "army": "tank", "type": "germ_pzkpfw_VI_ausf_h1_tiger"}
        snap = parse_telemetry(state, indicators, timestamp=102.0)
        self.assertEqual(snap.army, "tank")
        self.assertTrue(snap.valid)

    def test_state_valid_with_indicators_invalid_stays_valid(self) -> None:
        import tempfile
        from pathlib import Path
        from wt_betty.profiles import ProfileManager

        state = {
            "valid": True,
            "IAS, km/h": 499,
            "TAS, km/h": 536,
            "M": 0.44,
            "AoA, deg": -4.7,
            "Ny": -1.4,
            "H, m": 1583,
            "Mfuel, kg": 317,
            "Mfuel0, kg": 1061,
            "RPM 1": 9444,
            "oil temp 1, C": 47,
        }
        indicators = {"valid": False}
        snap = parse_telemetry(state, indicators, timestamp=200.0)
        self.assertTrue(snap.connected)
        self.assertTrue(snap.valid)
        self.assertFalse(snap.indicators_valid)
        self.assertEqual(snap.army, "air")
        self.assertEqual(snap.max_rpm, 9444.0)

        with tempfile.TemporaryDirectory() as tmp:
            pm = ProfileManager(Path(tmp) / "profiles.json")
            self.assertEqual(pm.classify_aircraft(snap.aircraft_type, snap), "early_jet")

    def test_simulator_scenarios(self) -> None:
        sim = TelemetrySimulator()
        sim.apply_scenario("wing_rip")
        snap = sim.snapshot()
        self.assertEqual(snap.source, "simulator")
        self.assertTrue(snap.valid)
        self.assertGreaterEqual(snap.ias_kmh, 750.0)


if __name__ == "__main__":
    unittest.main()
