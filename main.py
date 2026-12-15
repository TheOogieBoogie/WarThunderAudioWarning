"""CLI entrypoint for the War Thunder Custom 'Bitching Betty' Voice Warning System."""

from __future__ import annotations

import argparse
import sys
import threading
import webbrowser
from pathlib import Path

from wt_betty.runtime import BettyController
from wt_betty.web import create_server


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="War Thunder Custom 'Bitching Betty' Voice Warning System"
    )
    parser.add_argument("--host", default=None, help="Web UI bind host (default from config/settings.json)")
    parser.add_argument("--port", type=int, default=None, help="Web UI bind port (default 8765)")
    parser.add_argument("--wt-url", default=None, help="War Thunder telemetry base URL (default http://127.0.0.1:8111)")
    parser.add_argument("--no-browser", action="store_true", help="Do not open the web dashboard automatically")
    parser.add_argument("--sim", action="store_true", help="Start with the Flight Telemetry Simulator enabled")
    parser.add_argument("--regenerate-voices", action="store_true", help="Regenerate default WAV voice pack on startup")
    parser.add_argument("--generate-only", action="store_true", help="Generate voice pack WAVs and exit")
    parser.add_argument("--check-update", action="store_true", help="Check GitHub Releases for updates and exit")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if getattr(sys, "frozen", False):
        base_dir = Path(sys.executable).resolve().parent
    else:
        base_dir = Path(__file__).resolve().parent

    controller = BettyController(
        base_dir=base_dir,
        dry_run_audio=args.generate_only or args.check_update,
        auto_generate_voices=not args.check_update,
    )

    if args.check_update:
        status = controller.updater.check_for_updates()
        print(f"[WT Betty] {status['status_message']}")
        if status.get("release_url"):
            print(f"[WT Betty] Releases: {status['release_url']}")
        controller.stop()
        return 0

    if args.wt_url:
        controller.update_settings({"wt_url": args.wt_url})

    if args.regenerate_voices or args.generate_only:
        res = controller.regenerate_voices(all_builtin=True)
        for pack_res in res.get("packs", [res]):
            print(
                f"[WT Betty] Pack '{pack_res.get('pack_name', 'default')}' ({pack_res.get('style', 'military')}): "
                f"generated {len(pack_res['generated_alerts'])} callouts "
                f"(voice: {pack_res['voice_name']}, engine: {pack_res.get('tts_engine_used', 'sapi')})"
            )
        if args.generate_only:
            controller.stop()
            return 0

    if args.sim:
        controller.control_simulator({"enabled": True, "scenario": "cruise"})

    host = args.host or controller.settings.web_host
    port = args.port if args.port is not None else controller.settings.web_port
    server = create_server(controller, host, port, base_dir / "static")
    controller.set_shutdown_callback(lambda: threading.Thread(target=server.shutdown, daemon=True).start())
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}"

    controller.start()
    print(f"[WT Betty] Voice Warning System running at {url}")
    print(f"[WT Betty] Polling War Thunder telemetry at {controller.settings.wt_url}/state")
    print("[WT Betty] Press Ctrl+C to stop.")

    if not args.no_browser and controller.settings.open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[WT Betty] Shutting down...")
    finally:
        server.shutdown()
        server.server_close()
        controller.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
