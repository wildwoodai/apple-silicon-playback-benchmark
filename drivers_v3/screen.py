#!/usr/bin/env python3
"""
ASPB v3.0 — Black-Box Shipping-App Driver for Video Village Screen (macOS).
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Any, Dict

from .base import PlayerDriver, send_app_key


class ScreenDriver(PlayerDriver):
    player_id = "screen"
    player_name = "Video Village Screen"
    app_bundle = Path("/Applications/Screen.app")
    bundle_id = "co.videovillage.Screen"
    process_name = "Screen"
    launch_method = "shipping_app_bundle"
    supports_folder_sequences = True
    supports_warm_open = True
    min_window_width = 500
    min_window_height = 300
    exclude_titles = "loading,welcome,preferences,settings"
    seek_keycode = 124  # Right Arrow (+Shift = jump)
    seek_modifiers = "shift"

    def configure_once(self) -> None:
        cmds = [
            ["defaults", "write", self.bundle_id, "userSuppressedProVideoFormatsVersionCheck", "-string", "2.3.0"],
            ["defaults", "write", self.bundle_id, "userMadeSafariExtensionDecision", "-bool", "true"],
            ["defaults", "write", self.bundle_id, "userMadeExtensionAssociationDecision", "-bool", "true"],
            ["defaults", "write", self.bundle_id, "showWelcomeScreenOnLaunchOrActive", "-bool", "false"],
            ["defaults", "write", self.bundle_id, "showWelcomeScreenOnMovieClose", "-bool", "false"],
            ["defaults", "write", self.bundle_id, "NSQuitAlwaysKeepsWindows", "-bool", "false"],
            ["defaults", "write", self.bundle_id, "dropFramesDuringPlayback", "-bool", "true"],
            ["defaults", "write", self.bundle_id, "allowFFmpegHardwareAcceleration", "-bool", "true"],
            ["defaults", "write", self.bundle_id, "automaticallySetsEmbeddedLUT", "-bool", "true"],
        ]
        for c in cmds:
            subprocess.run(c, capture_output=True)

    def quit_cleanly(self) -> None:
        subprocess.run(["osascript", "-e", 'tell application "Screen" to quit'], capture_output=True, timeout=4)
        super().quit_cleanly()

    def trigger_playback(self, win: Dict[str, Any], clip: Dict[str, Any]) -> None:
        # Allow Screen to finish loading Frame 0 before toggling Spacebar playback
        time.sleep(1.2)
        send_app_key(self.bundle_id, 49)  # Spacebar
        time.sleep(0.20)
