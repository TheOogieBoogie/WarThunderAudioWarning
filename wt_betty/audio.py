"""Priority-preempting Windows WAV audio playback engine with custom voice-pack overrides."""

from __future__ import annotations

import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from wt_betty.dsp import build_callout_wav, get_wav_duration_sec, scale_wav_volume
from wt_betty.models import ALERT_DEFINITIONS, ORDERED_ALERT_IDS

try:
    import winsound  # type: ignore
except ImportError:  # pragma: no cover
    winsound = None  # type: ignore


@dataclass
class _CachedClip:
    wav_bytes: bytes
    duration_sec: float
    source: str  # "custom" | "generated" | "synth_tone"
    mtime: float


@dataclass
class _PendingAlert:
    alert_id: str
    priority: int
    enqueued_at: float
    ttl_sec: float = 2.0


class AudioEngine:
    """Thread-safe audio engine with live volume scaling, priority preemption, and hot-reload."""

    def __init__(
        self,
        voice_packs_root: Path,
        active_pack: str = "default",
        volume: float = 0.85,
        muted: bool = False,
        dry_run: bool = False,
    ) -> None:
        self.voice_packs_root = Path(voice_packs_root)
        self.active_pack = active_pack
        self.volume = max(0.0, min(1.0, float(volume)))
        self.muted = bool(muted)
        self.dry_run = bool(dry_run)

        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._cache: dict[tuple[str, str], _CachedClip] = {}
        self._stop_event = threading.Event()

        # Playback state
        self._current_alert_id: Optional[str] = None
        self._current_priority: int = -1
        self._current_ends_at: float = 0.0
        self._temp_dir = tempfile.TemporaryDirectory(prefix="wt_betty_play_")
        self._slot_idx: int = 0
        self._last_play_path: Optional[Path] = None
        self._pending: Optional[_PendingAlert] = None

        # Telemetry for tests & diagnostics
        self.play_history: list[tuple[str, int, str, float]] = []

        self._worker = threading.Thread(target=self._worker_loop, name="wt-betty-audio", daemon=True)
        self._worker.start()

    def list_voice_packs(self) -> list[str]:
        if not self.voice_packs_root.exists():
            return ["default"]
        packs = sorted(
            p.name for p in self.voice_packs_root.iterdir() if p.is_dir() and not p.name.startswith(".")
        )
        return packs or ["default"]

    def set_active_pack(self, pack_name: str) -> None:
        with self._lock:
            self.active_pack = pack_name
            self._cache.clear()

    def reload_pack(self) -> None:
        with self._lock:
            self._cache.clear()

    def set_volume(self, volume: float) -> None:
        with self._lock:
            self.volume = max(0.0, min(1.0, float(volume)))

    def set_muted(self, muted: bool) -> None:
        with self._lock:
            self.muted = bool(muted)
            if self.muted:
                self._pending = None
                self._purge_playback_unlocked()

    def _resolve_clip_unlocked(self, alert_id: str) -> _CachedClip:
        pack = self.active_pack
        pack_dir = self.voice_packs_root / pack
        custom_path = pack_dir / "custom" / f"{alert_id}.wav"
        generated_path = pack_dir / "generated" / f"{alert_id}.wav"

        chosen_path: Optional[Path] = None
        source = "synth_tone"
        if custom_path.exists() and custom_path.stat().st_size > 44:
            chosen_path = custom_path
            source = "custom"
        elif generated_path.exists() and generated_path.stat().st_size > 44:
            chosen_path = generated_path
            source = "generated"

        cache_key = (pack, alert_id)
        mtime = chosen_path.stat().st_mtime if chosen_path is not None else 0.0
        cached = self._cache.get(cache_key)
        if cached and cached.source == source and abs(cached.mtime - mtime) < 1e-6:
            return cached

        if chosen_path is not None:
            raw = chosen_path.read_bytes()
        else:
            defn = ALERT_DEFINITIONS.get(alert_id)
            chime = defn.chime_style if defn else "caution"
            raw = build_callout_wav(None, chime, radio_filter=False, include_chime=True)

        clip = _CachedClip(
            wav_bytes=raw,
            duration_sec=max(0.15, get_wav_duration_sec(raw)),
            source=source,
            mtime=mtime,
        )
        self._cache[cache_key] = clip
        return clip

    def get_audio_sources(self) -> dict[str, str]:
        with self._lock:
            return {alert_id: self._resolve_clip_unlocked(alert_id).source for alert_id in ORDERED_ALERT_IDS}

    def get_audio_bytes(self, alert_id: str) -> tuple[bytes, str]:
        with self._lock:
            clip = self._resolve_clip_unlocked(alert_id)
            return scale_wav_volume(clip.wav_bytes, self.volume), clip.source

    def play_alert(self, alert_id: str, priority: int, force: bool = False) -> str:
        """Schedule an alert for playback, preempting lower-priority callouts immediately."""
        with self._lock:
            clip = self._resolve_clip_unlocked(alert_id)
            if self.muted and not force:
                return clip.source

            now = time.monotonic()
            is_busy = now < self._current_ends_at

            if force or not is_busy or priority > self._current_priority:
                self._start_playback_unlocked(alert_id, priority, clip, now)
                self._cond.notify_all()
                return clip.source

            # Otherwise keep the highest-priority pending alert in the 1-slot queue
            if self._pending is None or priority >= self._pending.priority:
                self._pending = _PendingAlert(alert_id=alert_id, priority=priority, enqueued_at=now)
                self._cond.notify_all()
            return clip.source

    def _purge_playback_unlocked(self) -> None:
        self._current_alert_id = None
        self._current_priority = -1
        self._current_ends_at = 0.0
        if not self.dry_run and winsound is not None:
            try:
                winsound.PlaySound(None, winsound.SND_PURGE)
            except RuntimeError as exc:
                print(f"[WT Betty Audio] Purge warning: {exc}", file=sys.stderr)

    def _start_playback_unlocked(
        self,
        alert_id: str,
        priority: int,
        clip: _CachedClip,
        now: float,
    ) -> None:
        if not self.dry_run and winsound is not None:
            try:
                winsound.PlaySound(None, winsound.SND_PURGE)
            except RuntimeError as exc:
                print(f"[WT Betty Audio] Purge warning: {exc}", file=sys.stderr)

        scaled = scale_wav_volume(clip.wav_bytes, self.volume)
        slot_path = Path(self._temp_dir.name) / f"slot_{self._slot_idx}.wav"
        self._slot_idx = (self._slot_idx + 1) % 4
        try:
            slot_path.write_bytes(scaled)
            self._last_play_path = slot_path
        except OSError as exc:
            print(f"[WT Betty Audio] Failed to write playback file: {exc}", file=sys.stderr)
            return

        self._current_alert_id = alert_id
        self._current_priority = priority
        self._current_ends_at = now + clip.duration_sec
        self.play_history.append((alert_id, priority, clip.source, time.time()))
        if len(self.play_history) > 100:
            self.play_history = self.play_history[-100:]

        if not self.dry_run and winsound is not None:
            try:
                winsound.PlaySound(str(slot_path), winsound.SND_FILENAME | winsound.SND_ASYNC)
            except (RuntimeError, OSError) as exc:
                print(f"[WT Betty Audio] Playback failed for '{alert_id}': {exc}", file=sys.stderr)

    def _worker_loop(self) -> None:
        while not self._stop_event.is_set():
            with self._cond:
                now = time.monotonic()
                if self._pending is None:
                    self._cond.wait(timeout=0.25)
                    continue

                # Drop stale pending alerts
                if (now - self._pending.enqueued_at) > self._pending.ttl_sec:
                    self._pending = None
                    continue

                if now >= self._current_ends_at:
                    req = self._pending
                    self._pending = None
                    if not self.muted:
                        clip = self._resolve_clip_unlocked(req.alert_id)
                        self._start_playback_unlocked(req.alert_id, req.priority, clip, time.monotonic())
                else:
                    wait_sec = min(0.2, max(0.01, self._current_ends_at - now))
                    self._cond.wait(timeout=wait_sec)

    def stop(self) -> None:
        self._stop_event.set()
        with self._cond:
            self._pending = None
            self._purge_playback_unlocked()
            self._cond.notify_all()
        self._worker.join(timeout=1.5)
        try:
            self._temp_dir.cleanup()
        except OSError:
            pass
