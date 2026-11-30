#!/usr/bin/env python3
"""
ASPB v3.0 — Strict Black-Box Driver for Shipping `/Applications/Framecraft.app`.

Launches the unmodified shipping macOS `.app` bundle via `/usr/bin/open -a` and
measures it exclusively through the shared external `macos_sck_probe_v3` pipeline —
identical to every other player in the benchmark. Zero internal libraries, zero
private APIs, zero debug hooks.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Any, Dict

from .base import PlayerDriver, send_app_key


class FramecraftDriver(PlayerDriver):
    player_id = "framecraft"
    player_name = "Framecraft"
    app_bundle = Path("/Applications/Framecraft.app")
    bundle_id = "com.wildwooddm.framecraft"
    process_name = "Framecraft"
    launch_method = "shipping_app_bundle"
    supports_folder_sequences = True
    supports_warm_open = True
    min_window_width = 640
    min_window_height = 400
    # Forward-step / seek shortcut
    seek_keycode = 124  # Right Arrow
    seek_modifiers = "shift"

    def _clear_recovery_marker(self) -> None:
        """Clear automated-test recovery/autosave state so modal prompts never block consecutive trials."""
        app_sup = Path.home() / "Library" / "Application Support" / "Framecraft"
        sup_dir = app_sup / "SupportReports"
        if sup_dir.is_dir():
            for p in (sup_dir / "session.json",):
                try:
                    if p.exists():
                        p.unlink()
                except Exception:
                    pass
            for p in sup_dir.glob("report-*.json"):
                try:
                    p.unlink()
                except Exception:
                    pass
        autosave_dir = app_sup / "Projects" / "Autosave"
        if autosave_dir.is_dir():
            import shutil as _shutil
            try:
                _shutil.rmtree(autosave_dir, ignore_errors=True)
            except Exception:
                pass

    def configure_once(self) -> None:
        self._clear_recovery_marker()

    def quit_cleanly(self) -> None:
        # Close cleanly via macOS AppleEvent quit (`NSApplication.terminate:`), then clear any
        # automated-termination session marker so recovery modals never block subsequent trials.
        bundle_bin = str(self.app_bundle / "Contents" / "MacOS")
        if subprocess.run(["pgrep", "-f", bundle_bin], capture_output=True).returncode != 0:
            self._clear_recovery_marker()
            return
        try:
            subprocess.run(["osascript", "-e", 'tell application "Framecraft" to quit'], capture_output=True, timeout=5)
        except Exception:
            pass
        for _ in range(40):
            if subprocess.run(["pgrep", "-f", bundle_bin], capture_output=True).returncode != 0:
                time.sleep(0.25)
                self._clear_recovery_marker()
                return
            time.sleep(0.1)
        subprocess.run(["pkill", "-TERM", "-f", bundle_bin], capture_output=True)
        for _ in range(15):
            if subprocess.run(["pgrep", "-f", bundle_bin], capture_output=True).returncode != 0:
                time.sleep(0.25)
                self._clear_recovery_marker()
                return
            time.sleep(0.1)
        subprocess.run(["pkill", "-9", "-f", bundle_bin], capture_output=True)
        time.sleep(0.25)
        self._clear_recovery_marker()

    def trigger_playback(self, win: Dict[str, Any], clip: Dict[str, Any]) -> None:
        # Framecraft auto-opens and auto-plays clips opened via macOS Finder / `open -a`.
        # Allow slightly longer settle for heavy archival/MXF/RAW clips (>400 MB) to finish indexing.
        p_str = clip.get("resolved_path") or ""
        is_heavy = (
            bool(clip.get("is_raw"))
            or str(clip.get("codec_name") or "").lower() in ("ffv1", "jpeg2000", "dcp_j2k")
            or p_str.lower().endswith((".mxf", ".mkv", ".braw", ".r3d", ".nev", ".cine"))
        )
        if not is_heavy and p_str:
            try:
                p_obj = Path(p_str)
                if p_obj.is_file() and p_obj.stat().st_size > 400_000_000:
                    is_heavy = True
            except Exception:
                pass
        time.sleep(3.5 if is_heavy else 1.1)
