#!/usr/bin/env python3
"""
ASPB v3.0 — Black-Box Shipping-App Driver for ASSIMILATE Play Pro (macOS).
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Any, Dict, Optional

from .base import (
    PlayerDriver,
    make_unsupported_t1,
    probe_clip_metadata,
    probe_to_trial_t1,
    run_probe_v3,
    send_app_key,
    warm_os_file_cache,
)


class AssimilateDriver(PlayerDriver):
    player_id = "assimilate"
    player_name = "ASSIMILATE Play Pro"
    app_bundle = Path("/Applications/Assimilate.app")
    bundle_id = "com.assimilateinc.Assimilate"
    process_name = "Assimilate"
    launch_method = "shipping_app_bundle"
    supports_folder_sequences = True
    supports_warm_open = False
    min_window_width = 800
    min_window_height = 500
    window_wait_s = 22.0
    viewer_roi = (0.0, 0.0, 1.0, 0.90)
    seek_keycode = 124  # Right Arrow

    def trigger_playback(self, win: Dict[str, Any], clip: Dict[str, Any]) -> None:
        # Wait briefly for canvas init, dismiss recovery bar if present, Fit -> Loop -> Play -> Fullscreen
        time.sleep(2.2)
        if subprocess.run(["pgrep", "-x", self.process_name], capture_output=True).returncode != 0:
            return
        send_app_key(self.bundle_id, 56, click_rel=(0.008, 0.710))
        time.sleep(0.16)
        send_app_key(self.bundle_id, 56, click_rel=(0.443, 0.654))
        time.sleep(0.16)
        send_app_key(self.bundle_id, 56, click_rel=(0.320, 0.710))
        time.sleep(0.16)
        send_app_key(self.bundle_id, 56, click_rel=(0.525, 0.710))
        time.sleep(0.16)
        send_app_key(self.bundle_id, 56, click_rel=(0.464, 0.654))
        time.sleep(0.20)

    def run_playback_trial(
        self,
        clip: Dict[str, Any],
        *,
        duration_s: float = 4.5,
        capture_audio: bool = True,
        pixel_format: str = "bgra8",
        idle_system_watts: Optional[float] = None,
        warm_cache: bool = True,
    ) -> Dict[str, Any]:
        res = super().run_playback_trial(
            clip, duration_s=duration_s, capture_audio=capture_audio,
            pixel_format=pixel_format, idle_system_watts=idle_system_watts, warm_cache=warm_cache,
        )
        # Guard against Assimilate's pulsing "Failed to open file" splash screen
        if res.get("supported") and "bc_locked=False" in str(res.get("notes", "")):
            if int(res.get("frames_presented") or 0) <= 10 and float(res.get("rss_peak_mb") or 0.0) < 480.0:
                return make_unsupported_t1(
                    float(clip.get("fps") or 24.0),
                    open_status="unsupported",
                    notes="Assimilate Play Pro showed failed-to-open splash screen.",
                )
        return res
