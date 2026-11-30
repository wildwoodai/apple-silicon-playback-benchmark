#!/usr/bin/env python3
"""
ASPB v3.0 — Black-Box Shipping-App Driver for VLC media player (macOS).

Runs `/Applications/VLC.app` with AUDIO ENABLED (fair CoreAudio clock & decode parity)
and measures strictly through `macos_sck_probe_v3` (zero internal RC FPS fallback).
"""

from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .base import (
    PlayerDriver,
    make_unsupported_t1,
    probe_clip_metadata,
    probe_to_trial_t1,
    run_probe_v3,
    warm_os_file_cache,
)


class VlcDriver(PlayerDriver):
    player_id = "vlc"
    player_name = "VLC media player"
    app_bundle = Path("/Applications/VLC.app")
    bundle_id = "org.videolan.vlc"
    process_name = "VLC"
    launch_method = "shipping_app_bundle"
    supports_folder_sequences = False
    supports_warm_open = False
    min_window_width = 320
    min_window_height = 200
    seek_keycode = 124  # Right Arrow (+Shift = +3s jump in VLC macOS)
    seek_modifiers = "shift"

    @property
    def vlc_bin(self) -> Path:
        return self.app_bundle / "Contents" / "MacOS" / "VLC"

    def get_version(self) -> str:
        if not self.vlc_bin.exists():
            return "not_installed"
        try:
            res = subprocess.run([str(self.vlc_bin), "--version"], capture_output=True, text=True, timeout=5)
            first = (res.stdout or res.stderr).splitlines()[0].strip()
            m = re.search(r"(\d+\.\d+\.\d+[^\s]*)", first)
            return m.group(1) if m else first
        except Exception:
            return super().get_version()

    def build_open_command(self, clip_path: Path, clip: Dict[str, Any]) -> List[str]:
        # Audio ON (no --no-audio!) so audio decoding & A/V sync run fairly across players
        return [
            str(self.vlc_bin),
            "--no-video-title-show",
            "--no-interact",
            "--no-osd",
            "--loop",
            str(clip_path),
        ]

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
        clip_path_str = clip.get("resolved_path")
        target_fps = float(clip.get("fps") or 24.0)
        if not clip_path_str or not Path(clip_path_str).exists():
            return make_unsupported_t1(target_fps, "unsupported", notes="Clip missing on disk.")
        clip_path = Path(clip_path_str)
        if clip_path.is_dir():
            return make_unsupported_t1(target_fps, "unsupported", notes="VLC does not open image-sequence directories.")

        meta = probe_clip_metadata(clip_path)
        if not clip.get("fps"):
            target_fps = float(meta.get("fps") or 24.0)
        if warm_cache:
            warm_os_file_cache(clip_path)

        self.quit_cleanly()
        time.sleep(0.2)

        proc = subprocess.Popen(
            self.build_open_command(clip_path, clip),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            win = self.wait_for_player_window(wait_budget_s=8.0)
            if not win:
                return make_unsupported_t1(target_fps, "unsupported", notes="VLC opened no video window.")
            time.sleep(0.3)
            p_args = ["--mode", "playback"] + self._build_probe_common_args(
                win_id=int(win["window_id"]),
                duration_s=duration_s,
                target_fps=target_fps,
                clip=clip,
                meta=meta,
                capture_audio=capture_audio,
                pixel_format=pixel_format,
            )
            probe = run_probe_v3(p_args, timeout_s=duration_s + 20.0)
        finally:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            self.quit_cleanly()

        return probe_to_trial_t1(
            probe, clip,
            target_fps=target_fps,
            duration_s=duration_s,
            idle_footprint_mb=self.idle_footprint_mb,
            idle_system_watts=idle_system_watts,
        )
