"""Tests for GitHub Releases update checker and safe self-updater."""

import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from wt_betty.updater import UpdateManager, is_newer_version, parse_version


class TestUpdater(unittest.TestCase):
    def test_version_parsing_and_comparison(self) -> None:
        self.assertEqual(parse_version("v1.0.0"), (1, 0, 0))
        self.assertEqual(parse_version("V2.10.3-beta"), (2, 10, 3))
        self.assertTrue(is_newer_version("v1.0.1", "1.0.0"))
        self.assertTrue(is_newer_version("v2.0.0", "1.9.9"))
        self.assertFalse(is_newer_version("v1.0.0", "1.0.0"))
        self.assertFalse(is_newer_version("1.0.0-beta", "1.0.0"))
        self.assertFalse(is_newer_version("v0.9.9", "1.0.0"))

    def test_check_for_updates_detects_newer_release(self) -> None:
        fake_release = {
            "tag_name": "v1.2.0",
            "html_url": "https://github.com/TheOogieBoogie/WarThunderAudioWarning/releases/tag/v1.2.0",
            "body": "Added new cockpit alerts",
            "zipball_url": "https://api.github.com/repos/TheOogieBoogie/WarThunderAudioWarning/zipball/v1.2.0",
            "assets": [
                {
                    "name": "WTBetty-v1.2.0-win64.zip",
                    "browser_download_url": "https://example.com/WTBetty-v1.2.0-win64.zip",
                }
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            mgr = UpdateManager(Path(tmp), repo="TheOogieBoogie/WarThunderAudioWarning", current_version="1.0.0")
            with patch.object(mgr, "_fetch_latest_release_json", return_value=fake_release):
                status = mgr.check_for_updates()
            self.assertTrue(status["update_available"])
            self.assertEqual(status["latest_version"], "1.2.0")
            self.assertTrue(status["download_url"])

            # Up-to-date case
            mgr2 = UpdateManager(Path(tmp), repo="TheOogieBoogie/WarThunderAudioWarning", current_version="1.2.0")
            with patch.object(mgr2, "_fetch_latest_release_json", return_value=fake_release):
                status2 = mgr2.check_for_updates()
            self.assertFalse(status2["update_available"])

    def test_apply_update_dry_run_preserves_user_config_and_custom_wavs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            app_dir = tmp_path / "app"
            (app_dir / "config").mkdir(parents=True)
            (app_dir / "voice_packs" / "default" / "custom").mkdir(parents=True)
            (app_dir / "wt_betty").mkdir(parents=True)

            # Existing user data that MUST be preserved
            (app_dir / "config" / "settings.json").write_text('{"volume": 0.42}', encoding="utf-8")
            (app_dir / "config" / "profiles.json").write_text('{"custom": true}', encoding="utf-8")
            (app_dir / "voice_packs" / "default" / "custom" / "stall.wav").write_bytes(b"RIFF_USER_CUSTOM")
            (app_dir / "wt_betty" / "version_marker.txt").write_text("old", encoding="utf-8")

            # Build fake release zip containing new code AND default config/custom files
            zip_file = tmp_path / "release.zip"
            with zipfile.ZipFile(zip_file, "w") as zf:
                zf.writestr("WTBetty/wt_betty/version_marker.txt", "new-v1.1.0")
                zf.writestr("WTBetty/config/settings.json", '{"volume": 0.99}')
                zf.writestr("WTBetty/config/profiles.json", '{"custom": false}')
                zf.writestr("WTBetty/voice_packs/default/custom/stall.wav", b"SHOULD_NOT_OVERWRITE")

            mgr = UpdateManager(app_dir, repo="TheOogieBoogie/WarThunderAudioWarning", current_version="1.0.0")
            fake_release = {
                "tag_name": "v1.1.0",
                "html_url": "https://example.com/release",
                "body": "Release notes",
                "zipball_url": "https://example.com/release.zip",
                "assets": [],
            }
            with patch.object(mgr, "_fetch_latest_release_json", return_value=fake_release):
                mgr.check_for_updates()

            def _fake_download(url: str, dest: Path, timeout: float = 60.0) -> None:
                dest.write_bytes(zip_file.read_bytes())

            with patch.object(mgr, "_download_file", side_effect=_fake_download):
                res = mgr.apply_update(dry_run=True)

            self.assertTrue(res["ok"])
            self.assertEqual((app_dir / "wt_betty" / "version_marker.txt").read_text(encoding="utf-8"), "new-v1.1.0")
            # User settings, profiles, and custom WAVs MUST remain untouched!
            self.assertEqual((app_dir / "config" / "settings.json").read_text(encoding="utf-8"), '{"volume": 0.42}')
            self.assertEqual((app_dir / "config" / "profiles.json").read_text(encoding="utf-8"), '{"custom": true}')
            self.assertEqual(
                (app_dir / "voice_packs" / "default" / "custom" / "stall.wav").read_bytes(),
                b"RIFF_USER_CUSTOM",
            )


if __name__ == "__main__":
    unittest.main()
