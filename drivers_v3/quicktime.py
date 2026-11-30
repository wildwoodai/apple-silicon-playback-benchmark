#!/usr/bin/env python3
"""
ASPB v3.0 — Black-Box Shipping-App Driver for Apple QuickTime Player (macOS).

Runs `/System/Applications/QuickTime Player.app` with AUDIO ENABLED (removed
`set audio volume to 0`) and AppleScript looped playback, measured strictly via
`macos_sck_probe_v3`.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Any, Dict, Optional

from .base import PlayerDriver, list_app_windows, send_app_key


class QuickTimeDriver(PlayerDriver):
    player_id = "quicktime"
    player_name = "Apple QuickTime Player"
    app_bundle = Path("/System/Applications/QuickTime Player.app")
    bundle_id = "com.apple.QuickTimePlayerX"
    process_name = "QuickTime Player"
    launch_method = "shipping_app_bundle"
    supports_folder_sequences = False
    supports_warm_open = True
    min_window_width = 500
    min_window_height = 300
    exclude_titles = "convert,open,loading,preferences,settings"
    # Note: when barcode locks, macos_sck_probe_v3 anchors to full video rect so bottom patches still read!
    viewer_roi = (0.0, 0.0, 1.0, 0.72)
    seek_keycode = 124  # Right Arrow

    def configure_once(self) -> None:
        cmds = [
            ["defaults", "write", self.bundle_id, "NSQuitAlwaysKeepsWindows", "-bool", "false"],
            ["defaults", "write", self.bundle_id, "ApplePersistenceIgnoreState", "-bool", "true"],
        ]
        for c in cmds:
            subprocess.run(c, capture_output=True)

    def wait_for_player_window(self, wait_budget_s: float = 10.0) -> Optional[Dict[str, Any]]:
        deadline = time.time() + wait_budget_s
        t0 = time.monotonic()
        while time.time() < deadline:
            wins = list_app_windows(self.bundle_id)
            converting = [w for w in wins if "convert" in str(w.get("title", "")).lower()]
            cands = [
                w for w in wins
                if int(w.get("layer", 0)) == 0
                and float(w.get("width", 0)) >= self.min_window_width
                and float(w.get("height", 0)) >= self.min_window_height
                and "convert" not in str(w.get("title", "")).lower()
                and str(w.get("title", "")).lower() != "open"
            ]
            if converting and not cands and (time.monotonic() - t0) > 1.2:
                return None  # Reject transcoding dialogs — not native direct playback
            if cands:
                return max(cands, key=lambda w: float(w["width"]) * float(w["height"]))
            time.sleep(0.12)
        return None

    def trigger_playback(self, win: Dict[str, Any], clip: Dict[str, Any]) -> None:
        time.sleep(0.20)
        # Keep audio volume unmuted for fair CoreAudio & A/V sync parity!
        script = (
            'tell application "QuickTime Player"\n'
            '  if (count of documents) > 0 then\n'
            '    tell front document\n'
            '      try\n'
            '        set looping to true\n'
            '      end try\n'
            '      play\n'
            '      return "ok"\n'
            '    end tell\n'
            '  end if\n'
            '  return "no_doc"\n'
            'end tell'
        )
        try:
            res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=5)
            if res.returncode == 0 and "ok" in res.stdout:
                time.sleep(0.25)
                return
        except Exception:
            pass
        send_app_key(self.bundle_id, 49)
        time.sleep(0.25)
