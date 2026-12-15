"""Tests for ProfileManager auto-classification, preset inheritance, and override persistence."""

import tempfile
import unittest
from pathlib import Path

from wt_betty.models import TelemetrySnapshot
from wt_betty.profiles import ProfileManager


class TestProfileManager(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "profiles.json"
        self.pm = ProfileManager(self.path)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_aircraft_classification(self) -> None:
        self.assertEqual(self.pm.classify_aircraft("bf-109f-4"), "prop")
        self.assertEqual(self.pm.classify_aircraft("f-86f-2"), "early_jet")
        self.assertEqual(self.pm.classify_aircraft("f-84f"), "early_jet")
        self.assertEqual(self.pm.classify_aircraft("a-4e_early"), "early_jet")
        self.assertEqual(self.pm.classify_aircraft("me_262a_1a"), "early_jet")
        self.assertEqual(self.pm.classify_aircraft("f_16c_block_50"), "modern_jet")
        self.assertEqual(self.pm.classify_aircraft("mig_29_9_13"), "modern_jet")
        self.assertEqual(self.pm.classify_aircraft("su_27"), "modern_jet")

        # Verify workspace config/profiles.json includes tailored overrides for user aircraft
        real_pm = ProfileManager(Path(__file__).resolve().parent.parent / "config" / "profiles.json")
        for ac_id, expected_preset in (("a2d-1", "prop"), ("a-4e_early", "early_jet"), ("f-84f", "early_jet")):
            prof = real_pm.resolve_profile(ac_id)
            self.assertTrue(prof["has_override"])
            self.assertEqual(prof["base_preset"], expected_preset)

        # Unknown name with supersonic telemetry -> modern_jet
        supersonic = TelemetrySnapshot(timestamp=1.0, connected=True, valid=True, mach=1.1, ias_kmh=1150.0)
        self.assertEqual(self.pm.classify_aircraft("mystery_x_plane", supersonic), "modern_jet")

    def test_override_save_reload_and_delete(self) -> None:
        resolved = self.pm.save_aircraft_override(
            aircraft_type="spitfire_mk9",
            base_preset="prop",
            thresholds={"wing_rip_ias_kmh": 725.0, "oil_overheat_c": 99.0},
        )
        self.assertTrue(resolved["has_override"])
        self.assertEqual(resolved["thresholds"]["wing_rip_ias_kmh"], 725.0)
        self.assertEqual(resolved["thresholds"]["oil_overheat_c"], 99.0)
        # Inherited field from prop preset
        self.assertEqual(resolved["thresholds"]["stall_aoa_deg"], 18.0)

        # Reload from disk
        pm2 = ProfileManager(self.path)
        reloaded = pm2.resolve_profile("SPITFIRE_MK9")
        self.assertTrue(reloaded["has_override"])
        self.assertEqual(reloaded["thresholds"]["wing_rip_ias_kmh"], 725.0)

        # Delete override
        self.assertTrue(pm2.delete_aircraft_override("spitfire_mk9"))
        reverted = pm2.resolve_profile("spitfire_mk9")
        self.assertFalse(reverted["has_override"])
        self.assertEqual(reverted["thresholds"]["wing_rip_ias_kmh"], 680.0)


if __name__ == "__main__":
    unittest.main()
