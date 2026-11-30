#!/usr/bin/env python3
"""
ASPB v3.0 — Black-Box Shipping-App Driver for IINA (macOS).

Runs `/Applications/IINA.app` with AUDIO ENABLED (removed `--mpv-mute=yes`) and
default VideoToolbox hardware acceleration, measured strictly via `macos_sck_probe_v3`.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List

from .base import PlayerDriver


class IinaDriver(PlayerDriver):
    player_id = "iina"
    player_name = "IINA"
    app_bundle = Path("/Applications/IINA.app")
    bundle_id = "com.colliderli.iina"
    process_name = "IINA"
    launch_method = "shipping_app_bundle"
    supports_folder_sequences = False
    supports_warm_open = True
    min_window_width = 400
    min_window_height = 240
    exclude_titles = "highlights,welcome to iina,settings,preferences,loading"
    seek_keycode = 124  # Right Arrow (+Shift = exact short jump in mpv/IINA)
    seek_modifiers = "shift"

    @property
    def iina_cli(self) -> Path:
        return self.app_bundle / "Contents" / "MacOS" / "iina-cli"

    def configure_once(self) -> None:
        ver = self.get_version()
        cmds = [
            ["defaults", "write", self.bundle_id, "SUHasLaunchedBefore", "-bool", "true"],
            ["defaults", "write", self.bundle_id, "SUSendProfileInfo", "-bool", "false"],
            ["defaults", "write", self.bundle_id, "SUEnableAutomaticChecks", "-bool", "false"],
            ["defaults", "write", self.bundle_id, "resumeLastPosition", "-bool", "false"],
            ["defaults", "write", self.bundle_id, "NSQuitAlwaysKeepsWindows", "-bool", "false"],
            ["defaults", "write", self.bundle_id, "ApplePersistenceIgnoreState", "-bool", "true"],
            ["defaults", "write", self.bundle_id, "enableControlBarAutoHide", "-bool", "true"],
            ["defaults", "write", self.bundle_id, "controlBarAutoHideTimeout", "-float", "0.1"],
            ["defaults", "write", self.bundle_id, "enableOSD", "-bool", "false"],
            ["defaults", "write", self.bundle_id, "disableAnimations", "-bool", "true"],
            ["defaults", "write", self.bundle_id, "actionAfterLaunch", "-int", "2"],
            ["defaults", "write", self.bundle_id, "hardwareDecoder", "-int", "1"],
            ["defaults", "write", self.bundle_id, "lastVersion", "-string", ver if ver != "unknown" else "1.5.1"],
        ]
        for c in cmds:
            subprocess.run(c, capture_output=True)

    def build_open_command(self, clip_path: Path, clip: Dict[str, Any]) -> List[str]:
        if self.iina_cli.is_file():
            # Audio ON (no --mpv-mute=yes!) for fair audio-clock & A/V sync parity
            return [
                str(self.iina_cli),
                "--no-stdin",
                "--keep-running",
                "--mpv-loop-file=inf",
                "--mpv-osd-level=0",
                "--mpv-video-margin-ratio-top=0.05",
                str(clip_path),
            ]
        return super().build_open_command(clip_path, clip)

    def trigger_playback(self, win: Dict[str, Any], clip: Dict[str, Any]) -> None:
        # Allow IINA OSC auto-hide (0.1s configured) before capture
        time.sleep(0.35)
