"""Integration tests for the local HTTP Web API, static assets, simulator, and audio preview."""

import json
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

from wt_betty.models import AlertId
from wt_betty.runtime import BettyController
from wt_betty.web import create_server


class TestWebApi(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base_dir = Path(self._tmp.name)
        static_dir = Path(__file__).resolve().parent.parent / "static"

        self.controller = BettyController(
            base_dir=self.base_dir,
            dry_run_audio=True,
            auto_generate_voices=False,
        )
        self.controller.start()
        self.server = create_server(self.controller, "127.0.0.1", 0, static_dir)
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.controller.stop()
        self.thread.join(timeout=2.0)
        self._tmp.cleanup()

    def _get(self, path: str) -> tuple[int, dict, bytes]:
        with urllib.request.urlopen(f"{self.base_url}{path}", timeout=3.0) as resp:
            return resp.status, dict(resp.headers), resp.read()

    def _post(self, path: str, payload: dict) -> tuple[int, dict]:
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def test_static_and_status_and_simulator_trigger(self) -> None:
        status, _, html = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn(b"WT BETTY", html)

        fav_status, _, fav_ico = self._get("/favicon.ico")
        self.assertEqual(fav_status, 200)
        self.assertGreater(len(fav_ico), 100)

        png_status, _, fav_png = self._get("/favicon.png")
        self.assertEqual(png_status, 200)
        self.assertTrue(fav_png.startswith(b"\x89PNG"))

        status, _, raw = self._get("/api/status")
        self.assertEqual(status, 200)
        data = json.loads(raw.decode("utf-8"))
        self.assertIn("telemetry", data)
        self.assertIn("alerts", data)
        self.assertIn("update", data)

        upd_status, _, upd_raw = self._get("/api/update")
        self.assertEqual(upd_status, 200)
        upd_data = json.loads(upd_raw.decode("utf-8"))
        self.assertIn("current_version", upd_data)

        # Activate wing_rip scenario and wait past sustain (0.2s)
        code, sim_resp = self._post("/api/simulator", {"enabled": True, "scenario": "wing_rip"})
        self.assertEqual(code, 200)
        self.assertTrue(sim_resp["ok"])

        time.sleep(0.45)
        _, _, raw2 = self._get("/api/status")
        data2 = json.loads(raw2.decode("utf-8"))
        self.assertTrue(data2["alerts"][AlertId.WING_RIP]["active"])

    def test_profiles_settings_test_alert_and_audio_endpoint(self) -> None:
        code, prof_resp = self._post(
            "/api/profiles/override",
            {
                "aircraft_type": "bf-109f-4",
                "base_preset": "prop",
                "thresholds": {"wing_rip_ias_kmh": 760.0},
            },
        )
        self.assertEqual(code, 200)
        self.assertTrue(prof_resp["profile"]["has_override"])
        self.assertEqual(prof_resp["profile"]["thresholds"]["wing_rip_ias_kmh"], 760.0)

        code, set_resp = self._post(
            "/api/settings",
            {
                "volume": 0.65,
                "muted": False,
                "manual_profile": "preset:modern_jet",
                "speed_unit": "mph",
                "tts_engine": "neural",
                "neural_voice": "en-US-AnaNeural",
            },
        )
        self.assertEqual(code, 200)
        self.assertAlmostEqual(set_resp["settings"]["volume"], 0.65)
        self.assertEqual(set_resp["settings"]["manual_profile"], "preset:modern_jet")
        self.assertEqual(set_resp["settings"]["speed_unit"], "mph")
        self.assertEqual(set_resp["settings"]["tts_engine"], "neural")
        self.assertEqual(set_resp["settings"]["neural_voice"], "en-US-AnaNeural")

        _, _, status_raw = self._get("/api/status")
        status_data = json.loads(status_raw.decode("utf-8"))
        self.assertEqual(status_data["profile"]["base_preset"], "modern_jet")
        self.assertTrue(status_data["profile"]["manual"])
        self.assertEqual(status_data["settings"]["speed_unit"], "mph")

        code, test_resp = self._post("/api/test-alert", {"alert_id": "stall"})
        self.assertEqual(code, 200)
        self.assertTrue(test_resp["ok"])

        status, headers, wav = self._get("/api/audio/stall")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "audio/wav")
        self.assertTrue(wav.startswith(b"RIFF"))


if __name__ == "__main__":
    unittest.main()
