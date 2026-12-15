"""Runtime controller coordinating telemetry polling, profiles, alerts, audio, and SSE clients."""

from __future__ import annotations

import json
import os
import queue
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

from wt_betty.alerts import AlertEngine
from wt_betty.audio import AudioEngine
from wt_betty.models import (
    ALERT_DEFINITIONS,
    MALE_PHRASES,
    NEURAL_VOICES,
    ORDERED_ALERT_IDS,
    AlertEvent,
    AppSettings,
    TelemetrySnapshot,
)
from wt_betty.profiles import ProfileManager
from wt_betty.telemetry import TelemetrySimulator, WarThunderClient
from wt_betty.updater import UpdateManager
from wt_betty.voice_gen import (
    ensure_builtin_packs,
    ensure_voice_packs_readme,
    generate_voice_pack,
    list_sapi_voices,
    read_pack_manifest,
)


class BettyController:
    """Central runtime coordinator for the War Thunder Voice Warning System."""

    def __init__(
        self,
        base_dir: Path,
        dry_run_audio: bool = False,
        auto_generate_voices: bool = True,
    ) -> None:
        self.base_dir = Path(base_dir)
        self.config_dir = self.base_dir / "config"
        self.voice_packs_dir = self.base_dir / "voice_packs"
        self.settings_path = self.config_dir / "settings.json"
        self.profiles_path = self.config_dir / "profiles.json"

        self._lock = threading.RLock()
        self.settings = self._load_settings()
        self.profiles = ProfileManager(self.profiles_path)
        self.wt_client = WarThunderClient(base_url=self.settings.wt_url)
        self.simulator = TelemetrySimulator()
        self.alert_engine = AlertEngine()

        ensure_voice_packs_readme(self.voice_packs_dir)
        if auto_generate_voices:
            default_profile = self.profiles.resolve_profile("")
            ensure_builtin_packs(
                voice_packs_root=self.voice_packs_dir,
                default_phrases=self.profiles.get_phrases_for_profile(default_profile),
                voice_name=self.settings.sapi_voice,
                rate=self.settings.speech_rate,
                radio_filter=self.settings.radio_filter,
                include_chimes=self.settings.include_chimes,
                force=False,
                tts_engine=self.settings.tts_engine,
                neural_voice=self.settings.neural_voice,
            )

        if not (self.voice_packs_dir / self.settings.active_voice_pack).is_dir():
            self.settings.active_voice_pack = "default"
            self._save_settings(self.settings)

        self.audio = AudioEngine(
            voice_packs_root=self.voice_packs_dir,
            active_pack=self.settings.active_voice_pack,
            volume=self.settings.volume,
            muted=self.settings.muted,
            dry_run=dry_run_audio,
        )
        self.updater = UpdateManager(
            base_dir=self.base_dir,
            repo=self.settings.update_repo,
        )

        self._sapi_voices_cache: Optional[list[dict[str, str]]] = None
        self._last_snapshot = TelemetrySnapshot(timestamp=time.time(), connected=False, valid=False)
        self._last_profile = self.profiles.resolve_profile("")
        self._last_aircraft_type: str = ""
        self._sticky_aircraft_type: str = ""
        self._last_statuses = self.alert_engine.get_statuses(self.audio.get_audio_sources())

        self._subscribers: set[queue.Queue[str]] = set()
        self._sub_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._poll_thread: Optional[threading.Thread] = None

    def _load_settings(self) -> AppSettings:
        if self.settings_path.exists():
            try:
                data = json.loads(self.settings_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return AppSettings.from_dict(data)
            except Exception:
                pass
        settings = AppSettings()
        self._save_settings(settings)
        return settings

    def _save_settings(self, settings: AppSettings) -> None:
        self.settings_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.settings_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(settings.to_dict(), indent=2), encoding="utf-8")
        os.replace(tmp, self.settings_path)

    def get_sapi_voices(self) -> list[dict[str, str]]:
        if self._sapi_voices_cache is None:
            self._sapi_voices_cache = list_sapi_voices()
        return list(self._sapi_voices_cache)

    def set_shutdown_callback(self, callback: Callable[[], None]) -> None:
        self.updater.set_shutdown_callback(callback)

    def start(self) -> None:
        if self._poll_thread is not None and self._poll_thread.is_alive():
            return
        self._stop_event.clear()
        self._poll_thread = threading.Thread(target=self._poll_loop, name="wt-betty-poll", daemon=True)
        self._poll_thread.start()
        if self.settings.auto_check_updates:
            self.updater.check_async(delay_sec=2.0)

    def stop(self) -> None:
        self._stop_event.set()
        if self._poll_thread is not None:
            self._poll_thread.join(timeout=2.0)
        self.audio.stop()

    def subscribe(self) -> queue.Queue[str]:
        q: queue.Queue[str] = queue.Queue(maxsize=4)
        with self._sub_lock:
            self._subscribers.add(q)
        return q

    def unsubscribe(self, q: queue.Queue[str]) -> None:
        with self._sub_lock:
            self._subscribers.discard(q)

    def _broadcast_state(self) -> None:
        payload = json.dumps(self.get_status_payload(include_voices=False))
        with self._sub_lock:
            subs = list(self._subscribers)
        for q in subs:
            try:
                q.put_nowait(payload)
            except queue.Full:
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass
                try:
                    q.put_nowait(payload)
                except queue.Full:
                    pass

    def step_once(self) -> dict[str, Any]:
        """Run a single telemetry poll + alert evaluation + audio dispatch tick."""
        if self.simulator.enabled:
            snap = self.simulator.snapshot()
        else:
            snap = self.wt_client.poll()

        with self._lock:
            if not snap.connected or not snap.valid:
                self._sticky_aircraft_type = ""
            elif snap.aircraft_type:
                self._sticky_aircraft_type = snap.aircraft_type
            elif self._sticky_aircraft_type:
                snap.aircraft_type = self._sticky_aircraft_type

            manual_spec = self.settings.manual_profile

        profile = (
            self.profiles.resolve_manual_profile(manual_spec)
            if manual_spec
            else None
        ) or self.profiles.resolve_profile(snap.aircraft_type, snap)
        audio_sources = self.audio.get_audio_sources()

        with self._lock:
            if snap.valid and snap.aircraft_type and snap.aircraft_type != self._last_aircraft_type:
                self._last_aircraft_type = snap.aircraft_type
                tag = "override" if profile["has_override"] else profile["base_preset"]
                self.alert_engine.record_event(
                    AlertEvent(
                        timestamp=snap.timestamp,
                        alert_id="system",
                        kind="info",
                        message=f"Aircraft detected: {snap.aircraft_type} ({tag})",
                    )
                )

            triggers, statuses, _ = self.alert_engine.evaluate(
                snap, profile, audio_sources, speed_unit=self.settings.speed_unit
            )
            self._last_snapshot = snap
            self._last_profile = profile
            self._last_statuses = statuses

        # Play highest-priority trigger (and allow preemption for multiple triggers)
        for alert_id, priority, _ in triggers:
            self.audio.play_alert(alert_id, priority)

        return self.get_status_payload(include_voices=False)

    def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            t0 = time.monotonic()
            try:
                self.step_once()
                self._broadcast_state()
            except Exception:
                pass
            poll_hz = max(1.0, min(30.0, float(self.settings.poll_hz)))
            interval = 1.0 / poll_hz
            elapsed = time.monotonic() - t0
            sleep_for = max(0.01, interval - elapsed)
            self._stop_event.wait(timeout=sleep_for)

    def get_status_payload(self, include_voices: bool = True) -> dict[str, Any]:
        with self._lock:
            audio_sources = self.audio.get_audio_sources()
            alerts_dict = {}
            for alert_id in ORDERED_ALERT_IDS:
                st = self._last_statuses[alert_id].to_dict()
                st["audio_source"] = audio_sources.get(alert_id, st.get("audio_source", "generated"))
                alerts_dict[alert_id] = st

            payload: dict[str, Any] = {
                "telemetry": self._last_snapshot.to_dict(),
                "alerts": alerts_dict,
                "alert_order": ORDERED_ALERT_IDS,
                "profile": self._last_profile,
                "available_profiles": self.profiles.list_selectable_profiles(),
                "settings": self.settings.to_dict(),
                "simulator": self.simulator.get_state_dict(),
                "voice_packs": self.audio.list_voice_packs(),
                "voice_pack_labels": self._get_voice_pack_labels(),
                "update": self.updater.get_status(),
                "recent_events": self.alert_engine.get_recent_events(40),
            }
            if include_voices:
                payload["sapi_voices"] = self.get_sapi_voices()
                payload["neural_voices"] = NEURAL_VOICES
            return payload

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if "wt_url" in patch:
                self.settings.wt_url = str(patch["wt_url"]).strip() or "http://127.0.0.1:8111"
                self.wt_client.set_base_url(self.settings.wt_url)
            if "poll_hz" in patch:
                self.settings.poll_hz = max(1.0, min(30.0, float(patch["poll_hz"])))
            if "volume" in patch:
                self.settings.volume = max(0.0, min(1.0, float(patch["volume"])))
                self.audio.set_volume(self.settings.volume)
            if "muted" in patch:
                self.settings.muted = bool(patch["muted"])
                self.audio.set_muted(self.settings.muted)
            if "active_voice_pack" in patch:
                pack = str(patch["active_voice_pack"]).strip() or "default"
                self.settings.active_voice_pack = pack
                self.audio.set_active_pack(pack)
            if "sapi_voice" in patch:
                self.settings.sapi_voice = str(patch["sapi_voice"]).strip()
            if "tts_engine" in patch:
                eng = str(patch["tts_engine"]).strip().lower()
                if eng in ("neural", "sapi"):
                    self.settings.tts_engine = eng
            if "neural_voice" in patch:
                nv = str(patch["neural_voice"]).strip()
                if nv:
                    self.settings.neural_voice = nv
            if "speech_rate" in patch:
                self.settings.speech_rate = int(max(-5, min(5, int(patch["speech_rate"]))))
            if "radio_filter" in patch:
                self.settings.radio_filter = bool(patch["radio_filter"])
            if "include_chimes" in patch:
                self.settings.include_chimes = bool(patch["include_chimes"])
            if "manual_profile" in patch:
                self.settings.manual_profile = str(patch["manual_profile"]).strip()
            if "speed_unit" in patch:
                unit = str(patch["speed_unit"]).strip().lower()
                if unit in ("kmh", "mph"):
                    self.settings.speed_unit = unit
            if "auto_check_updates" in patch:
                self.settings.auto_check_updates = bool(patch["auto_check_updates"])
            if "update_repo" in patch:
                repo = str(patch["update_repo"]).strip()
                if repo:
                    self.settings.update_repo = repo
                    self.updater.set_repo(repo)
            self._save_settings(self.settings)
        self.step_once()
        self._broadcast_state()
        return self.settings.to_dict()

    def test_alert(self, alert_id: str) -> dict[str, Any]:
        if alert_id not in ALERT_DEFINITIONS:
            raise ValueError(f"Unknown alert_id: {alert_id}")
        defn = ALERT_DEFINITIONS[alert_id]
        source = self.audio.play_alert(alert_id, defn.priority, force=True)
        self.alert_engine.record_event(
            AlertEvent(
                timestamp=time.time(),
                alert_id=alert_id,
                kind="test",
                message=f"TEST: {defn.short_label}",
                audio_source=source,
            )
        )
        self._broadcast_state()
        return {"ok": True, "alert_id": alert_id, "audio_source": source}

    def control_simulator(self, payload: dict[str, Any]) -> dict[str, Any]:
        if "enabled" in payload:
            was_enabled = self.simulator.enabled
            self.simulator.set_enabled(bool(payload["enabled"]))
            if was_enabled != self.simulator.enabled:
                self.alert_engine.reset(timestamp=time.time())
        if "scenario" in payload and payload["scenario"]:
            self.simulator.apply_scenario(str(payload["scenario"]))
            self.alert_engine.reset(timestamp=time.time())
        if "fields" in payload and isinstance(payload["fields"], dict):
            self.simulator.update_fields(payload["fields"])
        self.step_once()
        self._broadcast_state()
        return self.simulator.get_state_dict()

    def check_for_updates(self) -> dict[str, Any]:
        status = self.updater.check_for_updates()
        self.alert_engine.record_event(
            AlertEvent(
                timestamp=time.time(),
                alert_id="system",
                kind="info",
                message=status.get("status_message", "Update check finished"),
            )
        )
        self._broadcast_state()
        return status

    def apply_update(self) -> dict[str, Any]:
        res = self.updater.apply_update(dry_run=False)
        msg = (
            f"Installing update v{res['version']} and restarting..."
            if res.get("ok")
            else f"Update failed: {res.get('error', 'unknown error')}"
        )
        self.alert_engine.record_event(
            AlertEvent(timestamp=time.time(), alert_id="system", kind="info", message=msg)
        )
        self._broadcast_state()
        return res

    def _get_voice_pack_labels(self) -> dict[str, str]:
        labels: dict[str, str] = {}
        for pack in self.audio.list_voice_packs():
            manifest = read_pack_manifest(self.voice_packs_dir / pack)
            if manifest.get("label"):
                labels[pack] = str(manifest["label"])
            elif pack == "default":
                labels[pack] = "Military Betty"
            elif pack == "male":
                labels[pack] = "Tactical Male"
            else:
                labels[pack] = pack
        return labels

    def regenerate_voices(
        self,
        phrases_override: Optional[dict[str, str]] = None,
        all_builtin: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            pack_name = self.settings.active_voice_pack
            pack_dir = self.voice_packs_dir / pack_name
            manifest = read_pack_manifest(pack_dir)
            style = str(manifest.get("style") or ("male" if pack_name == "male" else "military"))
            if style == "male":
                phrases = dict(MALE_PHRASES)
                if isinstance(manifest.get("phrases"), dict):
                    phrases.update({k: str(v) for k, v in manifest["phrases"].items() if v})
            else:
                phrases = self.profiles.get_phrases_for_profile(self._last_profile)
            if phrases_override and style != "male":
                for k, v in phrases_override.items():
                    if k in ALERT_DEFINITIONS and str(v).strip():
                        phrases[k] = str(v).strip()
            voice_name = self.settings.sapi_voice
            tts_engine = self.settings.tts_engine
            neural_voice = self.settings.neural_voice
            rate = self.settings.speech_rate
            radio_filter = self.settings.radio_filter
            include_chimes = self.settings.include_chimes

        if all_builtin:
            default_phrases = self.profiles.get_phrases_for_profile(self._last_profile)
            results = ensure_builtin_packs(
                voice_packs_root=self.voice_packs_dir,
                default_phrases=default_phrases,
                voice_name=voice_name,
                rate=rate,
                radio_filter=self.settings.radio_filter,
                include_chimes=include_chimes,
                force=True,
                tts_engine=tts_engine,
                neural_voice=neural_voice,
            )
            self.audio.reload_pack()
            self._broadcast_state()
            return {
                "ok": True,
                "packs": results,
                "generated_alerts": results[0]["generated_alerts"],
                "voice_name": results[0]["voice_name"],
                "tts_engine_used": results[0]["tts_engine_used"],
                "sapi_used": all(r["sapi_used"] for r in results),
            }

        if style == "male" and neural_voice == "en-US-AriaNeural":
            target_neural = "en-US-ChristopherNeural"
        else:
            target_neural = neural_voice
        result = generate_voice_pack(
            pack_dir=pack_dir,
            phrases=phrases,
            voice_name=voice_name,
            rate=rate,
            radio_filter=radio_filter,
            include_chimes=include_chimes,
            style=style,
            tts_engine=tts_engine,
            neural_voice=target_neural,
        )
        self.audio.reload_pack()
        self.alert_engine.record_event(
            AlertEvent(
                timestamp=time.time(),
                alert_id="system",
                kind="info",
                message=f"Regenerated voice pack '{pack_name}' ({result['voice_name']}, {result['tts_engine_used']})",
            )
        )
        self._broadcast_state()
        return result
