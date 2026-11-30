#!/usr/bin/env python3
"""
ASPB v3.0 — Black-Box Shipping-App Drivers for Sony Catalyst Browse & Catalyst Prepare V3 (macOS).
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Any, Dict

from .base import PlayerDriver, send_app_key


def _maximize_window(proc_name: str) -> None:
    script = f"""
    tell application "System Events"
        if exists process "{proc_name}" then
            tell process "{proc_name}"
                try
                    set position of window 1 to {{0, 25}}
                    set size of window 1 to {{1512, 920}}
                end try
            end tell
        end if
    end tell
    """
    try:
        subprocess.run(["osascript", "-e", script], capture_output=True, timeout=4)
    except Exception:
        pass


class CatalystBrowseDriver(PlayerDriver):
    player_id = "catalyst_browse"
    player_name = "Sony Catalyst Browse"
    app_bundle = Path("/Applications/Catalyst Browse.app")
    bundle_id = "com.sony.SonyCreativeSoftware.Browse"
    process_name = "Catalyst Browse"
    launch_method = "shipping_app_bundle"
    supports_folder_sequences = True
    supports_warm_open = True
    min_window_width = 800
    min_window_height = 500
    window_wait_s = 22.0
    viewer_roi = (0.240, 0.130, 0.760, 0.675)
    seek_keycode = 124  # Right Arrow

    def quit_cleanly(self) -> None:
        subprocess.run(["osascript", "-e", 'tell application "Catalyst Browse" to quit'], capture_output=True, timeout=5)
        super().quit_cleanly()

    def trigger_playback(self, win: Dict[str, Any], clip: Dict[str, Any]) -> None:
        time.sleep(2.4)
        hide_script = """
        tell application "System Events"
            if exists process "Catalyst Browse" then
                tell process "Catalyst Browse"
                    try
                        if exists menu item "Hide Inspector" of menu 1 of menu bar item "View" of menu bar 1 then
                            click menu item "Hide Inspector" of menu 1 of menu bar item "View" of menu bar 1
                        end if
                    end try
                end tell
            end if
        end tell
        """
        subprocess.run(["osascript", "-e", hide_script], capture_output=True, timeout=4)
        _maximize_window(self.process_name)
        time.sleep(0.25)
        send_app_key(self.bundle_id, 49)  # Spacebar
        time.sleep(0.25)


class CatalystPrepareDriver(PlayerDriver):
    player_id = "catalyst_prepare"
    player_name = "Sony Catalyst Prepare"
    app_bundle = Path("/Applications/Catalyst Prepare V3.app")
    bundle_id = "com.sony.SonyCreativeSoftware.Catalyst-Prepare-V3"
    process_name = "Catalyst Prepare V3"
    launch_method = "shipping_app_bundle"
    supports_folder_sequences = True
    supports_warm_open = True
    min_window_width = 800
    min_window_height = 500
    window_wait_s = 24.0
    viewer_roi = (0.035, 0.135, 0.965, 0.675)
    seek_keycode = 124  # Right Arrow

    def quit_cleanly(self) -> None:
        pat = "/Catalyst Prepare V3.app/Contents/MacOS/Catalyst Prepare V3"
        if subprocess.run(["pgrep", "-f", pat], capture_output=True).returncode != 0:
            return
        subprocess.run(["osascript", "-e", 'tell application "Catalyst Prepare V3" to quit'], capture_output=True, timeout=5)
        for _ in range(25):
            if subprocess.run(["pgrep", "-f", pat], capture_output=True).returncode != 0:
                time.sleep(0.3)
                return
            time.sleep(0.1)
        subprocess.run(["pkill", "-9", "-f", pat], capture_output=True)
        time.sleep(0.3)

    def trigger_playback(self, win: Dict[str, Any], clip: Dict[str, Any]) -> None:
        # Catalyst Prepare V3 requires the Qt shell to finish booting before receiving the clip via AppleEvent `open -a`
        time.sleep(2.2)
        _maximize_window(self.process_name)
        time.sleep(0.25)
        clip_path_str = clip.get("resolved_path")
        if clip_path_str:
            target = self.resolve_open_target(Path(clip_path_str), clip).resolve()
            subprocess.run(["/usr/bin/open", "-a", str(self.app_bundle), str(target)], capture_output=True)
            time.sleep(2.4)
        send_app_key(self.bundle_id, 49)  # Spacebar
        time.sleep(0.30)

    def build_open_command(self, clip_path: Path, clip: Dict[str, Any]) -> list[str]:
        # Stage 1: launch shell cleanly; Stage 2 (trigger_playback) hands off the clip once Qt UI is ready
        return ["/usr/bin/open", "-a", str(self.app_bundle)]
