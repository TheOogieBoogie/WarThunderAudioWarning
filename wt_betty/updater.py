"""GitHub Releases update checker and safe self-updater for WT Betty."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable, Optional

from wt_betty import GITHUB_REPO, __version__

_VERSION_NUM_RE = re.compile(r"(\d+)")
_PRESERVED_CONFIG_FILES = {"settings.json", "profiles.json"}


def parse_version(version_str: str) -> tuple[int, ...]:
    """Parse a semantic version tag like 'v1.2.3' or '1.2.3-beta' into a tuple of ints."""
    raw = (version_str or "").strip()
    if raw.lower().startswith("v"):
        raw = raw[1:]
    # Strip pre-release / build metadata
    core = raw.split("-", 1)[0].split("+", 1)[0]
    nums = [int(m) for m in _VERSION_NUM_RE.findall(core)]
    return tuple(nums) if nums else (0,)


def is_newer_version(latest: str, current: str) -> bool:
    """Return True if `latest` is strictly greater than `current`."""
    a = parse_version(latest)
    b = parse_version(current)
    max_len = max(len(a), len(b))
    a_pad = a + (0,) * (max_len - len(a))
    b_pad = b + (0,) * (max_len - len(b))
    return a_pad > b_pad


def _find_extracted_root(extract_dir: Path) -> Path:
    entries = [p for p in extract_dir.iterdir() if p.name != "__MACOSX"]
    if len(entries) == 1 and entries[0].is_dir():
        return entries[0]
    return extract_dir


def _copy_preserving_user_data(src_root: Path, dst_root: Path) -> None:
    """Copy updated files into dst_root while preserving user config & custom WAVs."""
    for src_path in src_root.rglob("*"):
        rel = src_path.relative_to(src_root)
        parts_lower = [p.lower() for p in rel.parts]
        if ".git" in parts_lower or "__pycache__" in parts_lower:
            continue
        if "custom" in parts_lower:
            continue
        if len(parts_lower) == 2 and parts_lower[0] == "config" and parts_lower[1] in _PRESERVED_CONFIG_FILES:
            if (dst_root / rel).exists():
                continue

        target = dst_root / rel
        if src_path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_path, target)


class UpdateManager:
    """Checks GitHub Releases for newer versions and applies updates safely."""

    def __init__(
        self,
        base_dir: Path,
        repo: str = GITHUB_REPO,
        current_version: str = __version__,
        shutdown_callback: Optional[Callable[[], None]] = None,
    ) -> None:
        self.base_dir = Path(base_dir)
        self.repo = (repo or GITHUB_REPO).strip()
        self.current_version = current_version
        self._shutdown_callback = shutdown_callback
        self._lock = threading.RLock()
        self._status: dict[str, Any] = {
            "current_version": self.current_version,
            "latest_version": "",
            "update_available": False,
            "checking": False,
            "updating": False,
            "status_message": "Not checked yet",
            "release_url": f"https://github.com/{self.repo}/releases",
            "release_notes": "",
            "asset_name": "",
            "download_url": "",
            "checked_at": None,
            "error": "",
            "is_frozen": self.is_frozen,
            "repo": self.repo,
        }

    @property
    def is_frozen(self) -> bool:
        return bool(getattr(sys, "frozen", False))

    def set_repo(self, repo: str) -> None:
        with self._lock:
            clean = (repo or GITHUB_REPO).strip()
            self.repo = clean
            self._status["repo"] = clean
            self._status["release_url"] = f"https://github.com/{clean}/releases"

    def set_shutdown_callback(self, callback: Callable[[], None]) -> None:
        with self._lock:
            self._shutdown_callback = callback

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._status)

    def _fetch_latest_release_json(self, timeout: float = 6.0) -> dict[str, Any]:
        url = f"https://api.github.com/repos/{self.repo}/releases/latest"
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": f"WT-Betty/{self.current_version}",
                "Accept": "application/vnd.github+json",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise ValueError("Unexpected GitHub API response")
        return parsed

    def _select_download_asset(self, release_data: dict[str, Any]) -> tuple[str, str]:
        assets = release_data.get("assets") or []
        zip_assets = [
            a for a in assets if isinstance(a, dict) and str(a.get("name", "")).lower().endswith(".zip")
        ]

        if self.is_frozen:
            # Prefer a Windows release zip (e.g. WTBetty-v1.0.1-win64.zip)
            for asset in zip_assets:
                name = str(asset.get("name", ""))
                if "win" in name.lower() or "wtbetty" in name.lower():
                    return name, str(asset.get("browser_download_url", ""))
            if zip_assets:
                return str(zip_assets[0].get("name", "")), str(zip_assets[0].get("browser_download_url", ""))
            return "", ""

        # Source / Python install: prefer GitHub zipball_url
        zipball = str(release_data.get("zipball_url") or "")
        if zipball:
            tag = str(release_data.get("tag_name") or "latest")
            return f"source-{tag}.zip", zipball
        if zip_assets:
            return str(zip_assets[0].get("name", "")), str(zip_assets[0].get("browser_download_url", ""))
        return "", ""

    def check_for_updates(self, timeout: float = 6.0) -> dict[str, Any]:
        with self._lock:
            self._status["checking"] = True
            self._status["error"] = ""
            self._status["status_message"] = "Checking GitHub for updates..."

        now = time.time()
        try:
            data = self._fetch_latest_release_json(timeout=timeout)
            tag = str(data.get("tag_name") or "").strip()
            latest_ver = tag.lstrip("vV") or tag
            asset_name, download_url = self._select_download_asset(data)
            update_avail = is_newer_version(latest_ver, self.current_version)
            release_url = str(data.get("html_url") or f"https://github.com/{self.repo}/releases")
            notes = str(data.get("body") or "").strip()

            with self._lock:
                self._status.update(
                    {
                        "latest_version": latest_ver,
                        "update_available": update_avail,
                        "checking": False,
                        "checked_at": now,
                        "release_url": release_url,
                        "release_notes": notes,
                        "asset_name": asset_name,
                        "download_url": download_url,
                        "error": "",
                        "status_message": (
                            f"Update available: v{latest_ver} (current v{self.current_version})"
                            if update_avail
                            else f"Up to date (v{self.current_version})"
                        ),
                    }
                )
        except urllib.error.HTTPError as exc:
            msg = "No published releases yet" if exc.code == 404 else f"GitHub API error (HTTP {exc.code})"
            with self._lock:
                self._status.update(
                    {
                        "checking": False,
                        "checked_at": now,
                        "error": "" if exc.code == 404 else msg,
                        "status_message": msg,
                    }
                )
        except Exception as exc:
            with self._lock:
                self._status.update(
                    {
                        "checking": False,
                        "checked_at": now,
                        "error": str(exc),
                        "status_message": f"Update check failed: {exc}",
                    }
                )

        return self.get_status()

    def check_async(self, delay_sec: float = 2.0) -> None:
        def _runner() -> None:
            if delay_sec > 0:
                time.sleep(delay_sec)
            self.check_for_updates()

        threading.Thread(target=_runner, name="wt-betty-update-check", daemon=True).start()

    def _download_file(self, url: str, dest: Path, timeout: float = 60.0) -> None:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": f"WT-Betty/{self.current_version}"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp, dest.open("wb") as out:
            shutil.copyfileobj(resp, out)

    def apply_update(self, dry_run: bool = False) -> dict[str, Any]:
        """Download, validate, and apply the latest GitHub Release while preserving user data."""
        with self._lock:
            if self._status["updating"]:
                return {"ok": False, "error": "Update already in progress"}
            if not self._status["checked_at"]:
                need_check = True
            else:
                need_check = False

        if need_check:
            self.check_for_updates()

        with self._lock:
            if not self._status["update_available"]:
                return {"ok": False, "error": "Already up to date"}
            download_url = self._status["download_url"]
            latest_ver = self._status["latest_version"]
            if not download_url:
                return {"ok": False, "error": "No downloadable ZIP asset found for this release"}
            self._status["updating"] = True
            self._status["error"] = ""
            self._status["status_message"] = f"Downloading v{latest_ver}..."

        staging_dir = Path(tempfile.mkdtemp(prefix="wt_betty_update_"))
        try:
            zip_path = staging_dir / "update.zip"
            self._download_file(download_url, zip_path)

            extract_dir = staging_dir / "extracted"
            extract_dir.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(zip_path, "r") as zf:
                zf.extractall(extract_dir)

            payload_root = _find_extracted_root(extract_dir)

            if dry_run:
                _copy_preserving_user_data(payload_root, self.base_dir)
                with self._lock:
                    self._status["updating"] = False
                    self._status["status_message"] = f"Updated to v{latest_ver}"
                shutil.rmtree(staging_dir, ignore_errors=True)
                return {"ok": True, "restarting": False, "version": latest_ver}

            # Windows detached helper script: waits for PID exit, copies files preserving user data, relaunches
            pid = os.getpid()
            helper_bat = staging_dir / "apply_update.bat"
            if self.is_frozen:
                exe_path = self.base_dir / "WTBetty.exe"
                relaunch_cmd = f'start "" "{exe_path}"'
            else:
                relaunch_cmd = f'start "" /D "{self.base_dir}" "{sys.executable}" main.py'

            bat_lines = [
                "@echo off",
                "setlocal",
                f"set TARGET_PID={pid}",
                "set /a TRIES=0",
                ":waitloop",
                'tasklist /FI "PID eq %TARGET_PID%" 2>NUL | find /I "%TARGET_PID%" >NUL',
                "if not errorlevel 1 (",
                "  set /a TRIES+=1",
                "  if %TRIES% LSS 30 (",
                "    ping -n 1 -w 500 127.0.0.1 >NUL",
                "    goto waitloop",
                "  )",
                ")",
                f'robocopy "{payload_root}" "{self.base_dir}" /E /IS /IT /R:3 /W:1 /XF settings.json profiles.json /XD custom .git __pycache__ >NUL',
                relaunch_cmd,
                f'rmdir /S /Q "{staging_dir}" >NUL 2>&1',
                "endlocal",
            ]
            helper_bat.write_text("\r\n".join(bat_lines) + "\r\n", encoding="utf-8")

            creation_flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(
                subprocess, "DETACHED_PROCESS", 0
            )
            subprocess.Popen(
                ["cmd", "/c", str(helper_bat)],
                close_fds=True,
                creationflags=creation_flags,
            )

            with self._lock:
                self._status["status_message"] = f"Installing v{latest_ver} and restarting..."
                cb = self._shutdown_callback

            if cb is not None:
                threading.Timer(0.6, cb).start()

            return {"ok": True, "restarting": True, "version": latest_ver}
        except Exception as exc:
            shutil.rmtree(staging_dir, ignore_errors=True)
            with self._lock:
                self._status["updating"] = False
                self._status["error"] = str(exc)
                self._status["status_message"] = f"Update failed: {exc}"
            return {"ok": False, "error": str(exc)}
