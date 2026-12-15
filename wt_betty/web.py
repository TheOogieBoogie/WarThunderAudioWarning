"""Local HTTP server (ThreadingHTTPServer) serving the Cockpit Web UI, REST API, and SSE stream."""

from __future__ import annotations

import json
import mimetypes
import queue
import threading
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from wt_betty.models import ALERT_DEFINITIONS
from wt_betty.runtime import BettyController


class BettyHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        controller: BettyController,
        static_dir: Path,
    ) -> None:
        self.controller = controller
        self.static_dir = Path(static_dir)
        self.shutdown_event = threading.Event()
        super().__init__(server_address, BettyRequestHandler)

    def shutdown(self) -> None:
        self.shutdown_event.set()
        super().shutdown()


class BettyRequestHandler(BaseHTTPRequestHandler):
    server: BettyHTTPServer  # type: ignore[assignment]

    def log_message(self, format: str, *args: Any) -> None:
        # Keep console clean while gaming
        return

    def _send_json(self, status: int, data: Any) -> None:
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        raw = self.rfile.read(min(length, 1_048_576))
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError("JSON body must be an object")
        return parsed

    def _serve_static(self, rel_path: str) -> None:
        safe_name = rel_path.lstrip("/") or "index.html"
        target = (self.server.static_dir / safe_name).resolve()
        static_root = self.server.static_dir.resolve()
        if not str(target).startswith(str(static_root)) or not target.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "Not found")
            return
        content = target.read_bytes()
        ctype, _ = mimetypes.guess_type(str(target))
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype or "application/octet-stream")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(content)

    def _handle_sse(self) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        q = self.server.controller.subscribe()
        try:
            initial = json.dumps(self.server.controller.get_status_payload(include_voices=False))
            self.wfile.write(f"data: {initial}\n\n".encode("utf-8"))
            self.wfile.flush()

            while not self.server.shutdown_event.is_set():
                try:
                    msg = q.get(timeout=0.5)
                    self.wfile.write(f"data: {msg}\n\n".encode("utf-8"))
                    self.wfile.flush()
                except queue.Empty:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            self.server.controller.unsubscribe(q)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path in ("/", "/index.html"):
            self._serve_static("index.html")
            return
        if path in ("/style.css", "/app.js", "/favicon.ico", "/favicon.png"):
            self._serve_static(path.lstrip("/"))
            return
        if path == "/api/status":
            self._send_json(HTTPStatus.OK, self.server.controller.get_status_payload(include_voices=True))
            return
        if path == "/api/update":
            self._send_json(HTTPStatus.OK, self.server.controller.updater.get_status())
            return
        if path == "/api/events":
            self._handle_sse()
            return
        if path == "/api/profiles":
            ctrl = self.server.controller
            self._send_json(
                HTTPStatus.OK,
                {
                    "data": ctrl.profiles.get_all_data(),
                    "active_profile": ctrl.get_status_payload(include_voices=False)["profile"],
                },
            )
            return
        if path.startswith("/api/audio/"):
            alert_id = path.split("/api/audio/", 1)[1].strip("/")
            if alert_id not in ALERT_DEFINITIONS:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown alert: {alert_id}"})
                return
            wav_bytes, source = self.server.controller.audio.get_audio_bytes(alert_id)
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(wav_bytes)))
            self.send_header("X-Audio-Source", source)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(wav_bytes)
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found"})

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        ctrl = self.server.controller

        try:
            body = self._read_json_body()
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        try:
            if path == "/api/settings":
                updated = ctrl.update_settings(body)
                self._send_json(HTTPStatus.OK, {"ok": True, "settings": updated})
                return

            if path == "/api/test-alert":
                alert_id = str(body.get("alert_id", "")).strip()
                res = ctrl.test_alert(alert_id)
                self._send_json(HTTPStatus.OK, res)
                return

            if path == "/api/simulator":
                sim_state = ctrl.control_simulator(body)
                self._send_json(HTTPStatus.OK, {"ok": True, "simulator": sim_state})
                return

            if path == "/api/profiles/override":
                aircraft_type = str(body.get("aircraft_type", "")).strip()
                base_preset = str(body.get("base_preset", "prop")).strip()
                resolved = ctrl.profiles.save_aircraft_override(
                    aircraft_type=aircraft_type,
                    base_preset=base_preset,
                    thresholds=body.get("thresholds"),
                    alerts=body.get("alerts"),
                )
                ctrl.step_once()
                self._send_json(HTTPStatus.OK, {"ok": True, "profile": resolved})
                return

            if path == "/api/profiles/preset":
                preset_name = str(body.get("preset_name", "")).strip()
                updated_preset = ctrl.profiles.update_preset(
                    preset_name=preset_name,
                    thresholds=body.get("thresholds"),
                    alerts=body.get("alerts"),
                )
                ctrl.step_once()
                self._send_json(HTTPStatus.OK, {"ok": True, "preset": updated_preset})
                return

            if path == "/api/voices/regenerate":
                res = ctrl.regenerate_voices(body.get("phrases"))
                self._send_json(HTTPStatus.OK, res)
                return

            if path == "/api/update/check":
                status = ctrl.check_for_updates()
                self._send_json(HTTPStatus.OK, {"ok": True, "update": status})
                return

            if path == "/api/update/apply":
                res = ctrl.apply_update()
                code = HTTPStatus.OK if res.get("ok") else HTTPStatus.BAD_REQUEST
                self._send_json(code, res)
                return
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found"})

    def do_DELETE(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/profiles/override":
            qs = urllib.parse.parse_qs(parsed.query)
            aircraft = (qs.get("aircraft") or [""])[0].strip()
            deleted = self.server.controller.profiles.delete_aircraft_override(aircraft)
            self.server.controller.step_once()
            self._send_json(HTTPStatus.OK, {"ok": True, "deleted": deleted})
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found"})


def create_server(controller: BettyController, host: str, port: int, static_dir: Path) -> BettyHTTPServer:
    return BettyHTTPServer((host, port), controller, static_dir)
