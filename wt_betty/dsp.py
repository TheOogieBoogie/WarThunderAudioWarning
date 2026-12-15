"""Pure-Python WAV DSP, cockpit warning chime synthesis, and radio bandpass filter."""

from __future__ import annotations

import array
import io
import math
import sys
import wave
from pathlib import Path
from typing import Optional, Union

DEFAULT_SAMPLE_RATE = 24000


def read_wav_mono_float(source: Union[bytes, Path, str]) -> tuple[list[float], int]:
    """Read a 16-bit PCM WAV from bytes or file path into normalized mono float samples [-1, 1]."""
    if isinstance(source, (Path, str)):
        raw = Path(source).read_bytes()
    else:
        raw = source

    with wave.open(io.BytesIO(raw), "rb") as wf:
        nchannels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        sample_rate = wf.getframerate()
        nframes = wf.getnframes()
        frames = wf.readframes(nframes)

    if sampwidth != 2:
        raise ValueError(f"Unsupported WAV sample width: {sampwidth} bytes (expected 16-bit PCM)")

    pcm = array.array("h")
    pcm.frombytes(frames)
    if sys.byteorder != "little":
        pcm.byteswap()

    inv = 1.0 / 32768.0
    if nchannels == 1:
        return [s * inv for s in pcm], sample_rate

    mono: list[float] = []
    for i in range(0, len(pcm), nchannels):
        acc = 0.0
        for ch in range(nchannels):
            acc += pcm[i + ch]
        mono.append((acc / nchannels) * inv)
    return mono, sample_rate


def write_wav_16bit_mono(samples: list[float], sample_rate: int = DEFAULT_SAMPLE_RATE) -> bytes:
    """Encode normalized float samples [-1, 1] as 16-bit mono RIFF WAV bytes."""
    pcm = array.array("h")
    for x in samples:
        if x > 1.0:
            x = 1.0
        elif x < -1.0:
            x = -1.0
        pcm.append(int(round(x * 32767.0)))
    if sys.byteorder != "little":
        pcm.byteswap()

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def get_wav_duration_sec(wav_bytes: bytes) -> float:
    """Return exact duration in seconds from WAV header."""
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            rate = wf.getframerate()
            if rate <= 0:
                return 0.0
            return wf.getnframes() / float(rate)
    except Exception:
        return 1.0


def scale_wav_volume(wav_bytes: bytes, volume: float) -> bytes:
    """Scale a 16-bit PCM WAV's amplitude in-memory by volume in [0.0, 1.0].

    Non-16-bit WAVs are returned untouched so custom user files never crash playback.
    """
    vol = max(0.0, min(1.0, float(volume)))
    if abs(vol - 1.0) < 1e-4:
        return wav_bytes
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            params = wf.getparams()
            if params.sampwidth != 2 or params.comptype != "NONE":
                return wav_bytes
            frames = wf.readframes(params.nframes)
    except Exception:
        return wav_bytes

    pcm = array.array("h")
    pcm.frombytes(frames)
    if sys.byteorder != "little":
        pcm.byteswap()

    scaled = array.array("h")
    for s in pcm:
        v = int(round(s * vol))
        if v > 32767:
            v = 32767
        elif v < -32768:
            v = -32768
        scaled.append(v)

    if sys.byteorder != "little":
        scaled.byteswap()

    out = io.BytesIO()
    with wave.open(out, "wb") as wf:
        wf.setparams(params)
        wf.writeframes(scaled.tobytes())
    return out.getvalue()


def _tone_burst(
    freq_hz: float,
    duration_sec: float,
    sample_rate: int,
    amplitude: float = 0.7,
    harmonics: Optional[list[tuple[float, float]]] = None,
    attack_sec: float = 0.008,
    release_sec: float = 0.015,
) -> list[float]:
    n = int(round(duration_sec * sample_rate))
    attack_n = max(1, int(round(attack_sec * sample_rate)))
    release_n = max(1, int(round(release_sec * sample_rate)))
    two_pi = 2.0 * math.pi
    harms = harmonics or [(1.0, 1.0)]
    out: list[float] = []
    for i in range(n):
        t = i / sample_rate
        val = 0.0
        for mult, weight in harms:
            val += weight * math.sin(two_pi * freq_hz * mult * t)
        env = 1.0
        if i < attack_n:
            env = i / attack_n
        elif i >= n - release_n:
            env = max(0.0, (n - i) / release_n)
        out.append(val * amplitude * env)
    return out


def _silence(duration_sec: float, sample_rate: int) -> list[float]:
    return [0.0] * int(round(duration_sec * sample_rate))


def synthesize_chime(style: str, sample_rate: int = DEFAULT_SAMPLE_RATE) -> list[float]:
    """Synthesize an authentic military cockpit attention-getter chime."""
    if style == "overspeed":
        # Rapid 4-tick overspeed clacker/chirp (~0.28s)
        samples: list[float] = []
        freqs = [1480.0, 1820.0, 1480.0, 1820.0]
        for f in freqs:
            samples.extend(
                _tone_burst(f, 0.045, sample_rate, amplitude=0.62, harmonics=[(1.0, 0.8), (2.0, 0.25)])
            )
            samples.extend(_silence(0.025, sample_rate))
        return samples

    if style == "stall":
        # Urgent dual-burst stall horn warbler (~0.32s)
        samples = []
        two_pi = 2.0 * math.pi
        for _ in range(2):
            dur = 0.135
            n = int(round(dur * sample_rate))
            for i in range(n):
                t = i / sample_rate
                f = 760.0 + 140.0 * math.sin(two_pi * 24.0 * t)
                raw = (
                    0.65 * math.sin(two_pi * f * t)
                    + 0.25 * math.sin(two_pi * f * 3.0 * t)
                    + 0.12 * math.sin(two_pi * f * 5.0 * t)
                )
                env = min(1.0, i / 160.0, (n - i) / 220.0)
                samples.append(raw * 0.65 * env)
            samples.extend(_silence(0.035, sample_rate))
        return samples

    if style == "aoa":
        # Pulsing F-16 style AoA tone (2 crisp 1150 Hz pulses, ~0.25s)
        samples = []
        for _ in range(2):
            samples.extend(
                _tone_burst(1150.0, 0.095, sample_rate, amplitude=0.6, harmonics=[(1.0, 0.85), (3.0, 0.15)])
            )
            samples.extend(_silence(0.035, sample_rate))
        return samples

    if style == "gear":
        # Distinctive landing gear warning horn (~0.35s)
        samples = []
        dur = 0.30
        n = int(round(dur * sample_rate))
        two_pi = 2.0 * math.pi
        for i in range(n):
            t = i / sample_rate
            raw = (
                0.55 * math.sin(two_pi * 440.0 * t)
                + 0.35 * math.sin(two_pi * 554.37 * t)
                + 0.20 * math.sin(two_pi * 880.0 * t)
                + 0.12 * math.sin(two_pi * 1320.0 * t)
            )
            env = min(1.0, i / 200.0, (n - i) / 300.0)
            samples.append(raw * 0.58 * env)
        samples.extend(_silence(0.04, sample_rate))
        return samples

    # Default: "caution" — classic F/A-18 dual-tone "deedle-deedle" master caution (~0.35s)
    samples = []
    for f in (800.0, 1000.0, 800.0, 1000.0):
        samples.extend(
            _tone_burst(f, 0.078, sample_rate, amplitude=0.62, harmonics=[(1.0, 0.9), (2.0, 0.12)])
        )
        samples.extend(_silence(0.012, sample_rate))
    return samples


def _trim_silence(
    samples: list[float],
    sample_rate: int,
    threshold: float = 0.008,
    pad_sec: float = 0.025,
) -> list[float]:
    if not samples:
        return samples
    start = 0
    end = len(samples) - 1
    while start < len(samples) and abs(samples[start]) < threshold:
        start += 1
    while end > start and abs(samples[end]) < threshold:
        end -= 1
    if start >= end:
        return samples
    pad = int(round(pad_sec * sample_rate))
    s_idx = max(0, start - pad)
    e_idx = min(len(samples), end + pad + 1)
    return samples[s_idx:e_idx]


def _highpass_1st(samples: list[float], cutoff_hz: float, sample_rate: int) -> list[float]:
    rc = 1.0 / (2.0 * math.pi * cutoff_hz)
    dt = 1.0 / sample_rate
    alpha = rc / (rc + dt)
    out = [0.0] * len(samples)
    if not samples:
        return out
    prev_y = 0.0
    prev_x = samples[0]
    for i, x in enumerate(samples):
        y = alpha * (prev_y + x - prev_x)
        out[i] = y
        prev_y = y
        prev_x = x
    return out


def _lowpass_1st(samples: list[float], cutoff_hz: float, sample_rate: int) -> list[float]:
    rc = 1.0 / (2.0 * math.pi * cutoff_hz)
    dt = 1.0 / sample_rate
    alpha = dt / (rc + dt)
    out = [0.0] * len(samples)
    if not samples:
        return out
    prev_y = samples[0]
    for i, x in enumerate(samples):
        y = prev_y + alpha * (x - prev_y)
        out[i] = y
        prev_y = y
    return out


def apply_radio_filter(samples: list[float], sample_rate: int = DEFAULT_SAMPLE_RATE) -> list[float]:
    """Apply clean cockpit headset EQ (260-3800 Hz), gentle warmth, and normalization."""
    if not samples:
        return samples

    trimmed = _trim_silence(samples, sample_rate)
    filtered = _highpass_1st(trimmed, 260.0, sample_rate)
    filtered = _lowpass_1st(filtered, 3800.0, sample_rate)

    peak = max((abs(x) for x in filtered), default=0.0)
    if peak > 1e-6:
        gain = 0.92 / peak
        filtered = [x * gain for x in filtered]

    drive = 1.25
    inv_tanh = 1.0 / math.tanh(drive)
    saturated = [math.tanh(x * drive) * inv_tanh for x in filtered]

    peak2 = max((abs(x) for x in saturated), default=0.0)
    if peak2 > 1e-6:
        scale = 0.90 / peak2
        saturated = [x * scale for x in saturated]
    return saturated


def build_callout_wav(
    voice_wav_bytes: Optional[bytes],
    chime_style: Optional[str],
    radio_filter: bool = True,
    include_chime: bool = True,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
) -> bytes:
    """Combine optional cockpit chime + optional radio-filtered voice into a 16-bit mono WAV."""
    speech_samples: list[float] = []
    sr = sample_rate

    if voice_wav_bytes:
        speech_samples, sr = read_wav_mono_float(voice_wav_bytes)
        if radio_filter:
            speech_samples = apply_radio_filter(speech_samples, sr)
        else:
            speech_samples = _trim_silence(speech_samples, sr)
            peak = max((abs(x) for x in speech_samples), default=0.0)
            if peak > 1e-6:
                scale = 0.90 / peak
                speech_samples = [x * scale for x in speech_samples]

    combined: list[float] = []
    if include_chime and chime_style:
        chime = synthesize_chime(chime_style, sr)
        combined.extend(chime)
        if speech_samples:
            combined.extend(_silence(0.04, sr))

    combined.extend(speech_samples)
    if not combined:
        combined = synthesize_chime(chime_style or "caution", sr)

    return write_wav_16bit_mono(combined, sr)
