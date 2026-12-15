"""Tests for pure-Python WAV DSP, radio filter, volume scaling, and AudioEngine."""

import math
import tempfile
import unittest
from pathlib import Path

from wt_betty.audio import AudioEngine
from wt_betty.dsp import (
    apply_radio_filter,
    build_callout_wav,
    get_wav_duration_sec,
    read_wav_mono_float,
    scale_wav_volume,
    synthesize_chime,
    write_wav_16bit_mono,
)
from wt_betty.models import AlertId


def _rms(samples: list[float]) -> float:
    return math.sqrt(sum(x * x for x in samples) / max(1, len(samples)))


class TestDspAndAudio(unittest.TestCase):
    def test_chimes_and_radio_filter_produce_valid_wav(self) -> None:
        for style in ("caution", "stall", "overspeed", "aoa", "gear"):
            chime = synthesize_chime(style)
            self.assertGreater(len(chime), 2000)
            self.assertGreater(_rms(chime), 0.05)

        raw_voice = write_wav_16bit_mono(synthesize_chime("caution"))
        filtered_samples = apply_radio_filter(synthesize_chime("caution"))
        self.assertGreater(len(filtered_samples), 1000)
        self.assertLessEqual(max(abs(x) for x in filtered_samples), 1.0)

        callout = build_callout_wav(raw_voice, "stall", radio_filter=True, include_chime=True)
        self.assertTrue(callout.startswith(b"RIFF"))
        self.assertGreater(get_wav_duration_sec(callout), 0.4)

    def test_builtin_default_and_male_packs_exist(self) -> None:
        packs_root = Path(__file__).resolve().parent.parent / "voice_packs"
        eng = AudioEngine(packs_root, active_pack="default", dry_run=True)
        try:
            packs = eng.list_voice_packs()
            self.assertIn("default", packs)
            self.assertIn("male", packs)
            self.assertNotIn("anime", packs)
        finally:
            eng.stop()

    def test_volume_scaling_halves_rms(self) -> None:
        wav = write_wav_16bit_mono(synthesize_chime("aoa"))
        half = scale_wav_volume(wav, 0.5)
        s_full, _ = read_wav_mono_float(wav)
        s_half, _ = read_wav_mono_float(half)
        ratio = _rms(s_half) / _rms(s_full)
        self.assertAlmostEqual(ratio, 0.5, places=2)

    def test_audio_engine_custom_override_and_preemption(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            packs_root = Path(tmp)
            gen_dir = packs_root / "default" / "generated"
            cust_dir = packs_root / "default" / "custom"
            gen_dir.mkdir(parents=True)
            cust_dir.mkdir(parents=True)

            sample_wav = write_wav_16bit_mono(synthesize_chime("caution"))
            (gen_dir / "stall.wav").write_bytes(sample_wav)
            (gen_dir / "oil_overheat.wav").write_bytes(sample_wav)
            (cust_dir / "stall.wav").write_bytes(sample_wav)

            engine = AudioEngine(packs_root, active_pack="default", volume=0.8, dry_run=True)
            try:
                sources = engine.get_audio_sources()
                self.assertEqual(sources[AlertId.STALL], "custom")
                self.assertEqual(sources[AlertId.OIL_OVERHEAT], "generated")
                self.assertEqual(sources[AlertId.WING_RIP], "synth_tone")

                # Play lower-priority oil_overheat, then immediately preempt with higher-priority stall
                src1 = engine.play_alert(AlertId.OIL_OVERHEAT, priority=55)
                src2 = engine.play_alert(AlertId.STALL, priority=95)
                self.assertEqual(src1, "generated")
                self.assertEqual(src2, "custom")
                self.assertEqual(len(engine.play_history), 2)
                self.assertEqual(engine.play_history[-1][0], AlertId.STALL)
                self.assertIsNotNone(engine._last_play_path)
                self.assertTrue(engine._last_play_path.exists())
                self.assertTrue(engine._last_play_path.read_bytes().startswith(b"RIFF"))
                temp_dir_path = Path(engine._temp_dir.name)
            finally:
                engine.stop()
            self.assertFalse(temp_dir_path.exists())


if __name__ == "__main__":
    unittest.main()
