"""Realistic Neural TTS (Microsoft Edge TTS + ffmpeg) and offline Windows SAPI5 voice pack generator."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Optional

from wt_betty.dsp import DEFAULT_SAMPLE_RATE, build_callout_wav
from wt_betty.models import ALERT_DEFINITIONS, MALE_PHRASES, ORDERED_ALERT_IDS

_LIST_VOICES_PS = r"""
Add-Type -AssemblyName System.Speech
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
$voices = @()
foreach ($v in $synth.GetInstalledVoices()) {
    if ($v.Enabled) {
        $info = $v.VoiceInfo
        $voices += [PSCustomObject]@{
            name = $info.Name
            gender = $info.Gender.ToString()
            culture = $info.Culture.Name
        }
    }
}
$synth.Dispose()
$voices | ConvertTo-Json -Compress
"""

_SYNTH_BATCH_PS = r"""
param([string]$JobFile)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Speech
$job = Get-Content -Raw -Path $JobFile -Encoding UTF8 | ConvertFrom-Json
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer

$installed = $synth.GetInstalledVoices() | Where-Object { $_.Enabled }
$chosen = $null
if ($job.voice_name) {
    foreach ($v in $installed) {
        if ($v.VoiceInfo.Name -eq $job.voice_name) {
            $chosen = $v.VoiceInfo.Name
            break
        }
    }
}
if (-not $chosen) {
    foreach ($v in $installed) {
        if ($v.VoiceInfo.Gender.ToString() -eq "Female") {
            $chosen = $v.VoiceInfo.Name
            break
        }
    }
}
if ($chosen) {
    $synth.SelectVoice($chosen)
}
$synth.Rate = [int]$job.rate
$synth.Volume = 100

$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(
    [int]$job.sample_rate,
    [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,
    [System.Speech.AudioFormat.AudioChannel]::Mono
)

foreach ($item in $job.items) {
    $synth.SetOutputToWaveFile($item.out_path, $fmt)
    $synth.Speak($item.phrase)
    $synth.SetOutputToNull()
}
$synth.Dispose()
Write-Output $chosen
"""


def list_sapi_voices() -> list[dict[str, str]]:
    """Return installed Windows SAPI5 voices as a list of {name, gender, culture}."""
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "-"],
            input=_LIST_VOICES_PS,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return []
        parsed = json.loads(proc.stdout.strip())
        if isinstance(parsed, dict):
            return [parsed]
        if isinstance(parsed, list):
            return [v for v in parsed if isinstance(v, dict) and "name" in v]
    except Exception:
        return []
    return []


def ensure_voice_packs_readme(voice_packs_root: Path) -> None:
    voice_packs_root.mkdir(parents=True, exist_ok=True)
    readme = voice_packs_root / "README.txt"
    if not readme.exists():
        lines = [
            "War Thunder 'Bitching Betty' Voice Packs",
            "========================================",
            "",
            "How to use custom WAV voice callouts:",
            "1. Drop any 16-bit PCM .wav file into: voice_packs/<pack_name>/custom/",
            "2. Name the file to match the alert ID (exact filenames below):",
            "",
        ]
        for alert_id in ORDERED_ALERT_IDS:
            defn = ALERT_DEFINITIONS[alert_id]
            lines.append(f"   - {alert_id}.wav   ({defn.label} — default: \"{defn.default_phrase}\")")
        lines.extend(
            [
                "",
                "Any file in custom/ automatically overrides the auto-generated file in generated/.",
                "You can also create additional voice packs by making a new folder under voice_packs/",
                "with custom/ and generated/ subfolders, then selecting it in the Web UI.",
                "",
            ]
        )
        readme.write_text("\n".join(lines), encoding="utf-8")


def read_pack_manifest(pack_dir: Path) -> dict[str, Any]:
    manifest_path = Path(pack_dir) / "manifest.json"
    if manifest_path.exists():
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def _synthesize_edge_tts_batch(
    phrase_map: dict[str, str],
    voice_name: str,
    rate_str: str = "+5%",
    pitch_str: str = "+0Hz",
    sample_rate: int = DEFAULT_SAMPLE_RATE,
) -> dict[str, bytes]:
    """Synthesize all alert phrases concurrently via Microsoft Edge Neural TTS and convert to WAV."""
    try:
        import edge_tts  # type: ignore
    except ImportError:
        return {}

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return {}

    raw_wavs: dict[str, bytes] = {}
    with tempfile.TemporaryDirectory(prefix="wt_betty_neural_") as tmp:
        tmp_path = Path(tmp)

        async def _gen_one(alert_id: str, text: str) -> tuple[str, Path]:
            mp3_path = tmp_path / f"{alert_id}.mp3"
            comm = edge_tts.Communicate(text=text, voice=voice_name, rate=rate_str, pitch=pitch_str)
            await comm.save(str(mp3_path))
            return alert_id, mp3_path

        async def _gen_all() -> list[tuple[str, Path]]:
            tasks = [_gen_one(aid, phrase_map[aid]) for aid in ORDERED_ALERT_IDS]
            return await asyncio.gather(*tasks)

        try:
            mp3_results = asyncio.run(_gen_all())
        except Exception as exc:
            print(f"[WT Betty Neural TTS] Edge TTS failed, falling back to SAPI5: {exc}", file=sys.stderr)
            return {}

        for alert_id, mp3_path in mp3_results:
            if not mp3_path.exists() or mp3_path.stat().st_size == 0:
                continue
            wav_path = tmp_path / f"{alert_id}.wav"
            proc = subprocess.run(
                [
                    ffmpeg_bin,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    str(mp3_path),
                    "-ar",
                    str(sample_rate),
                    "-ac",
                    "1",
                    "-c:a",
                    "pcm_s16le",
                    str(wav_path),
                ],
                capture_output=True,
                timeout=20,
                check=False,
            )
            if proc.returncode == 0 and wav_path.exists() and wav_path.stat().st_size > 44:
                raw_wavs[alert_id] = wav_path.read_bytes()

    return raw_wavs


def _synthesize_sapi_batch(
    phrase_map: dict[str, str],
    voice_name: str,
    sapi_rate: int,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
) -> tuple[dict[str, bytes], str]:
    raw_wavs: dict[str, bytes] = {}
    chosen_voice = voice_name
    with tempfile.TemporaryDirectory(prefix="wt_betty_sapi_") as tmp:
        tmp_path = Path(tmp)
        items = [
            {
                "alert_id": alert_id,
                "phrase": phrase_map[alert_id],
                "out_path": str(tmp_path / f"{alert_id}.wav"),
            }
            for alert_id in ORDERED_ALERT_IDS
        ]
        job_file = tmp_path / "job.json"
        script_file = tmp_path / "synth.ps1"
        job_file.write_text(
            json.dumps(
                {
                    "voice_name": voice_name,
                    "rate": sapi_rate,
                    "sample_rate": int(sample_rate),
                    "items": items,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        script_file.write_text(_SYNTH_BATCH_PS, encoding="utf-8")

        try:
            proc = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(script_file),
                    "-JobFile",
                    str(job_file),
                ],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if proc.returncode == 0:
                out_voice = proc.stdout.strip()
                if out_voice:
                    chosen_voice = out_voice.splitlines()[-1].strip()
                for item in items:
                    wav_path = Path(item["out_path"])
                    if wav_path.exists() and wav_path.stat().st_size > 44:
                        raw_wavs[item["alert_id"]] = wav_path.read_bytes()
        except Exception:
            pass
    return raw_wavs, chosen_voice


def generate_voice_pack(
    pack_dir: Path,
    phrases: dict[str, str] | None = None,
    voice_name: str = "Microsoft Zira Desktop",
    rate: int = 1,
    radio_filter: bool = True,
    include_chimes: bool = True,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    style: str = "military",
    tts_engine: str = "neural",
    neural_voice: Optional[str] = None,
) -> dict[str, Any]:
    """Generate realistic neural (or SAPI5 fallback) WAV callouts in pack_dir/generated/."""
    pack_dir = Path(pack_dir)
    generated_dir = pack_dir / "generated"
    custom_dir = pack_dir / "custom"
    generated_dir.mkdir(parents=True, exist_ok=True)
    custom_dir.mkdir(parents=True, exist_ok=True)
    ensure_voice_packs_readme(pack_dir.parent)

    is_male = style == "male"
    if is_male:
        default_phrase_table = MALE_PHRASES
    else:
        default_phrase_table = {aid: defn.default_phrase for aid, defn in ALERT_DEFINITIONS.items()}
    phrase_map: dict[str, str] = {}
    for alert_id in ORDERED_ALERT_IDS:
        phrase_map[alert_id] = (phrases or {}).get(alert_id) or default_phrase_table[alert_id]

    if neural_voice:
        target_neural = neural_voice
    elif is_male:
        target_neural = "en-US-ChristopherNeural"
    else:
        target_neural = "en-US-AriaNeural"

    sapi_fallback_voice = "Microsoft David Desktop" if is_male else voice_name
    raw_wavs: dict[str, bytes] = {}
    tts_engine_used = "chime_only"
    chosen_voice = target_neural if tts_engine == "neural" else sapi_fallback_voice

    if tts_engine == "neural":
        rate_pct = max(-25, min(35, int(rate) * 5))
        rate_str = f"{rate_pct:+d}%"
        pitch_str = "-2Hz" if is_male else "+0Hz"
        raw_wavs = _synthesize_edge_tts_batch(
            phrase_map=phrase_map,
            voice_name=target_neural,
            rate_str=rate_str,
            pitch_str=pitch_str,
            sample_rate=sample_rate,
        )
        if len(raw_wavs) == len(ORDERED_ALERT_IDS):
            tts_engine_used = "neural"
            chosen_voice = target_neural

    if tts_engine_used != "neural":
        sapi_rate = int(max(-5, min(5, rate)))
        raw_wavs, chosen_voice = _synthesize_sapi_batch(
            phrase_map=phrase_map,
            voice_name=sapi_fallback_voice,
            sapi_rate=sapi_rate,
            sample_rate=sample_rate,
        )
        if len(raw_wavs) == len(ORDERED_ALERT_IDS):
            tts_engine_used = "sapi"

    written: list[str] = []
    for alert_id in ORDERED_ALERT_IDS:
        defn = ALERT_DEFINITIONS[alert_id]
        raw_bytes = raw_wavs.get(alert_id)
        final_wav = build_callout_wav(
            voice_wav_bytes=raw_bytes,
            chime_style=defn.chime_style,
            radio_filter=radio_filter,
            include_chime=include_chimes or (raw_bytes is None),
            sample_rate=sample_rate,
        )
        out_file = generated_dir / f"{alert_id}.wav"
        out_file.write_bytes(final_wav)
        written.append(alert_id)

    pack_label = "Tactical Male" if is_male else "Military Betty"
    manifest = {
        "pack_name": pack_dir.name,
        "label": pack_label,
        "style": style,
        "tts_engine_used": tts_engine_used,
        "neural_voice": target_neural,
        "voice_name": chosen_voice,
        "sapi_used": tts_engine_used == "sapi",
        "neural_used": tts_engine_used == "neural",
        "speech_rate": int(rate),
        "radio_filter": bool(radio_filter),
        "include_chimes": bool(include_chimes),
        "phrases": phrase_map,
    }
    (pack_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return {
        "ok": True,
        "pack_name": pack_dir.name,
        "style": style,
        "tts_engine_used": tts_engine_used,
        "neural_used": tts_engine_used == "neural",
        "sapi_used": tts_engine_used == "sapi",
        "voice_name": chosen_voice,
        "generated_alerts": written,
    }


def ensure_builtin_packs(
    voice_packs_root: Path,
    default_phrases: dict[str, str],
    voice_name: str = "Microsoft Zira Desktop",
    rate: int = 1,
    radio_filter: bool = True,
    include_chimes: bool = True,
    force: bool = False,
    tts_engine: str = "neural",
    neural_voice: str = "en-US-AriaNeural",
) -> list[dict[str, Any]]:
    """Ensure both built-in packs ('default' Military Betty and 'male' Tactical Male) exist."""
    results: list[dict[str, Any]] = []
    default_dir = Path(voice_packs_root) / "default"
    if force or pack_needs_generation(default_dir):
        results.append(
            generate_voice_pack(
                pack_dir=default_dir,
                phrases=default_phrases,
                voice_name=voice_name,
                rate=rate,
                radio_filter=radio_filter,
                include_chimes=include_chimes,
                style="military",
                tts_engine=tts_engine,
                neural_voice=neural_voice,
            )
        )

    male_dir = Path(voice_packs_root) / "male"
    if force or pack_needs_generation(male_dir):
        results.append(
            generate_voice_pack(
                pack_dir=male_dir,
                phrases=MALE_PHRASES,
                voice_name="Microsoft David Desktop",
                rate=rate,
                radio_filter=radio_filter,
                include_chimes=include_chimes,
                style="male",
                tts_engine=tts_engine,
                neural_voice="en-US-ChristopherNeural",
            )
        )
    return results


def pack_needs_generation(pack_dir: Path) -> bool:
    generated_dir = Path(pack_dir) / "generated"
    for alert_id in ORDERED_ALERT_IDS:
        wav_path = generated_dir / f"{alert_id}.wav"
        if not wav_path.exists() or wav_path.stat().st_size <= 44:
            return True
    return False
