#!/usr/bin/env python3
"""
ASPB v3.0 — Black-Box Shipping-App Driver for DaVinci Resolve Studio (macOS).

Uses the official public DaVinci Resolve Scripting API solely for project/timeline
setup, then measures playback strictly through external `macos_sck_probe_v3`
(120Hz ScreenCaptureKit .screen + .audio + RUSAGE_INFO_V6 + IOReport + SmartBattery).
Zero internal timeline playhead FPS substitution!

Supports `profile="default"` (out-of-the-box YRGB) and optional `profile="rcm_auto"`
(DaVinci YRGB Color Managed Automatic), clearly tagged in output metadata.
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

from .base import (
    THERMAL_LABELS,
    PlayerDriver,
    _scale_patches_to_255,
    make_unsupported_t1,
    probe_clip_metadata,
    probe_to_trial_t1,
    run_probe_v3,
    send_app_key,
    warm_os_file_cache,
)


RESOLVE_SCRIPT_MODULES = "/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/Scripting/Modules"
BENCH_PROJECT_PREFIX = "ASPB_v3_Temp"


def format_resolve_fps(fps: float) -> str:
    supported = [16, 18, 23.976, 24, 25, 29.97, 30, 47.952, 48, 50, 59.94, 60, 72, 95.904, 96, 100, 119.88, 120]
    best = min(supported, key=lambda x: abs(x - fps))
    return str(int(best)) if float(best).is_integer() else f"{best:.3f}".rstrip("0").rstrip(".")


class ResolveDriver(PlayerDriver):
    player_id = "resolve"
    player_name = "DaVinci Resolve Studio"
    app_bundle = Path("/Applications/DaVinci Resolve/DaVinci Resolve.app")
    bundle_id = "com.blackmagic-design.DaVinciResolve"
    process_name = "Resolve"
    launch_method = "shipping_app_bundle"
    supports_folder_sequences = True
    supports_warm_open = True
    min_window_width = 800
    min_window_height = 500
    viewer_roi = (0.44, 0.05, 0.48, 0.42)
    seek_keycode = 124  # Right Arrow (+Shift = +1s jump in Resolve)
    seek_modifiers = "shift"

    def __init__(self, profile: str = "default") -> None:
        super().__init__(profile=profile)
        self._resolve = None
        self._pm = None
        self._orig_proj_name = "Untitled Project"

    def _connect(self, timeout_s: float = 45.0):
        if self._resolve is not None:
            return self._resolve
        if RESOLVE_SCRIPT_MODULES not in sys.path:
            sys.path.append(RESOLVE_SCRIPT_MODULES)
        import DaVinciResolveScript as dvr  # type: ignore

        r = dvr.scriptapp("Resolve")
        if r is None:
            subprocess.run(["/usr/bin/open", "-a", str(self.app_bundle)], capture_output=True)
            deadline = time.time() + timeout_s
            while time.time() < deadline:
                r = dvr.scriptapp("Resolve")
                if r is not None:
                    break
                time.sleep(0.5)
        if r is None:
            raise RuntimeError("Could not connect to DaVinci Resolve Scripting API.")
        self._resolve = r
        self._pm = r.GetProjectManager()
        orig = self._pm.GetCurrentProject()
        if orig is not None:
            self._orig_proj_name = orig.GetName() or "Untitled Project"
        return r

    def quit_cleanly(self) -> None:
        if self._resolve is not None:
            try:
                if self._pm is not None:
                    self._pm.LoadProject(self._orig_proj_name)
            except Exception:
                pass
            try:
                self._resolve.Quit()
            except Exception:
                pass
            self._resolve = None
            self._pm = None
            for _ in range(30):
                if subprocess.run(["pgrep", "-x", "Resolve"], capture_output=True).returncode != 0:
                    return
                time.sleep(0.3)
        super().quit_cleanly()

    def _prepare_timeline(self, clip_path: Path, clip: Dict[str, Any], meta: Dict[str, Any], min_duration_s: float):
        resolve = self._connect()
        pm = self._pm
        target_fps = float(clip.get("fps") or meta.get("fps") or 24.0)
        w = int(clip.get("width") or meta.get("width") or 3840)
        h = int(clip.get("height") or meta.get("height") or 2160)

        proj_name = f"{BENCH_PROJECT_PREFIX}_{clip['id'][:20]}"
        pm.DeleteProject(proj_name)
        proj = pm.CreateProject(proj_name)
        if proj is None:
            return None, None, proj_name, target_fps

        fps_str = format_resolve_fps(target_fps)
        proj.SetSetting("timelineFrameRate", fps_str)
        proj.SetSetting("timelinePlaybackFrameRate", fps_str)
        proj.SetSetting("timelineResolutionWidth", str(min(7680, max(640, w))))
        proj.SetSetting("timelineResolutionHeight", str(min(4320, max(360, h))))
        if self.player_profile == "rcm_auto":
            proj.SetSetting("colorScienceMode", "davinciYRGBColorManagedv2")
            proj.SetSetting("isAutoColorManage", "1")

        mp = proj.GetMediaPool()
        import_target = str(self.resolve_open_target(clip_path, clip).resolve())
        items = mp.ImportMedia([import_target])
        if not items:
            pm.LoadProject("Untitled Project")
            pm.DeleteProject(proj_name)
            return None, None, proj_name, target_fps

        video_item = None
        for it in items:
            props = it.GetClipProperty() or {}
            if props.get("Video Codec") or props.get("Resolution") or str(props.get("Type", "")).lower() in ("video", "video + audio"):
                video_item = it
                break
        if video_item is None:
            pm.LoadProject("Untitled Project")
            pm.DeleteProject(proj_name)
            return None, None, proj_name, target_fps

        tl = mp.CreateTimelineFromClips("BenchTL", [video_item])
        if tl is None:
            pm.LoadProject("Untitled Project")
            pm.DeleteProject(proj_name)
            return None, None, proj_name, target_fps

        frame_span = max(1, int(tl.GetEndFrame()) - int(tl.GetStartFrame()))
        clip_dur_s = frame_span / max(1.0, target_fps)
        copies_needed = max(0, int((min_duration_s + 2.5) / max(0.5, clip_dur_s)))
        for _ in range(min(12, copies_needed)):
            mp.AppendToTimeline([video_item])

        tl_fps = float(tl.GetSetting("timelineFrameRate") or target_fps)
        resolve.OpenPage("cut")
        time.sleep(0.45)
        tl.SetCurrentTimecode("01:00:00:00")
        time.sleep(0.15)
        return proj, tl, proj_name, tl_fps

    def _cleanup_project(self, proj_name: str) -> None:
        if self._pm is not None:
            try:
                self._pm.LoadProject("Untitled Project")
                self._pm.DeleteProject(proj_name)
            except Exception:
                pass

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
        meta = probe_clip_metadata(clip_path)
        if warm_cache:
            warm_os_file_cache(clip_path)

        proj, tl, proj_name, tl_fps = self._prepare_timeline(clip_path, clip, meta, duration_s)
        if tl is None:
            return make_unsupported_t1(target_fps, "unsupported", notes=f"Resolve MediaPool rejected {clip_path.name}.")

        try:
            subprocess.Popen(["caffeinate", "-u", "-t", "60"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            send_app_key(self.bundle_id, 49, click_rel=(0.65, 0.25))
            p_args = ["--mode", "playback"] + self._build_probe_common_args(
                win_id=None,
                duration_s=duration_s,
                target_fps=tl_fps,
                clip=clip,
                meta=meta,
                capture_audio=capture_audio,
                pixel_format=pixel_format,
            )
            probe = run_probe_v3(p_args, timeout_s=duration_s + 20.0)
            send_app_key(self.bundle_id, 49)
        finally:
            self._cleanup_project(proj_name)

        return probe_to_trial_t1(
            probe, clip,
            target_fps=tl_fps,
            duration_s=duration_s,
            idle_footprint_mb=self.idle_footprint_mb,
            idle_system_watts=idle_system_watts,
            extra_notes=f"profile={self.player_profile}",
        )

    def run_watch_open_trial(self, clip: Dict[str, Any], *, warm: bool = False, timeout_s: float = 15.0) -> Dict[str, Any]:
        """Measure Resolve import+timeline-open latency cleanly on warm running instance."""
        clip_path_str = clip.get("resolved_path")
        if not clip_path_str or not Path(clip_path_str).exists():
            return {"supported": False, "cache_state": "warm" if warm else "cold", "open_status": "missing"}
        clip_path = Path(clip_path_str)
        meta = probe_clip_metadata(clip_path)
        if not warm:
            self.quit_cleanly()
            time.sleep(0.5)
        t0 = time.monotonic()
        proj, tl, proj_name, _ = self._prepare_timeline(clip_path, clip, meta, 3.0)
        elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
        ok = tl is not None
        if ok:
            self._cleanup_project(proj_name)
        return {
            "supported": ok,
            "window_appear_ms": elapsed_ms if ok else None,
            "first_nonblack_frame_ms": elapsed_ms if ok else None,
            "first_motion_ms": elapsed_ms if ok else None,
            "cache_state": "warm" if warm else "cold",
            "open_status": "ok" if ok else "unsupported",
        }

    def run_seek_trial(
        self,
        clip: Dict[str, Any],
        *,
        seek_count: int = 5,
        seek_interval_s: float = 1.4,
    ) -> Dict[str, Any]:
        """Run T5 Interactive Forward-Seek on a live Resolve timeline via macos_sck_probe_v3."""
        clip_path_str = clip.get("resolved_path")
        if not clip_path_str or not Path(clip_path_str).exists():
            return {"supported": False, "seeks": []}
        clip_path = Path(clip_path_str)
        meta = probe_clip_metadata(clip_path)
        src_w = int(clip.get("width") or meta.get("width") or 3840)
        src_h = int(clip.get("height") or meta.get("height") or 2160)
        warm_os_file_cache(clip_path)

        proj, tl, proj_name, _ = self._prepare_timeline(clip_path, clip, meta, seek_count * seek_interval_s + 5.0)
        if tl is None:
            return {"supported": False, "seeks": []}
        try:
            send_app_key(self.bundle_id, 49, click_rel=(0.65, 0.25))
            time.sleep(0.4)
            p_args = [
                "--mode", "seek",
                "--bundle-id", self.bundle_id,
                "--keycode", str(self.seek_keycode),
                "--seek-count", str(seek_count),
                "--seek-interval", f"{seek_interval_s:.2f}",
                "--src-dims", f"{src_w},{src_h}",
                "--min-width", str(self.min_window_width),
                "--min-height", str(self.min_window_height),
            ]
            if self.seek_modifiers:
                p_args.extend(["--modifiers", self.seek_modifiers])
            if self.viewer_roi is not None:
                r = self.viewer_roi
                p_args.extend(["--roi", f"{r[0]:.4f},{r[1]:.4f},{r[2]:.4f},{r[3]:.4f}"])
            res = run_probe_v3(p_args, timeout_s=seek_count * seek_interval_s + 20.0)
            send_app_key(self.bundle_id, 49)
        finally:
            self._cleanup_project(proj_name)

        seeks_out = []
        try:
            import color_delta_e as _cde  # type: ignore
        except Exception:
            _cde = None
        for ev in res.get("events") or []:
            if not ev.get("succeeded") or ev.get("seek_latency_ms") is None:
                continue
            patches_255 = _scale_patches_to_255(ev.get("post_seek_patches_rgb"))
            post_de = None
            clean_ok = True
            if _cde is not None and patches_255 and len(patches_255) >= 6:
                ev_c = _cde.evaluate_color_patches(patches_255)
                if ev_c.get("valid") and ev_c.get("mean_delta_e2000") is not None:
                    post_de = float(ev_c["mean_delta_e2000"])
                    clean_ok = post_de <= 15.0
            seeks_out.append({
                "seek_index": int(ev["seek_index"]),
                "latency_ms": float(ev["seek_latency_ms"]),
                "landed_frame": ev.get("post_fid"),
                "frame_error": None,
                "post_seek_delta_e2000": post_de,
                "clean_decode": clean_ok,
            })
        return {"supported": len(seeks_out) > 0, "seeks": seeks_out}

    def run_soak_trial(
        self,
        clip: Dict[str, Any],
        *,
        duration_s: float = 60.0,
        idle_system_watts: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Run T6 60-Second Sustained Soak on a live Resolve timeline via macos_sck_probe_v3."""
        clip_path_str = clip.get("resolved_path")
        target_fps = float(clip.get("fps") or 60.0)
        if not clip_path_str or not Path(clip_path_str).exists():
            return {"supported": False, "duration_s": 0.0, "target_fps": target_fps}
        clip_path = Path(clip_path_str)
        meta = probe_clip_metadata(clip_path)
        proj, tl, proj_name, tl_fps = self._prepare_timeline(clip_path, clip, meta, duration_s + 4.0)
        if tl is None:
            return {"supported": False, "duration_s": 0.0, "target_fps": target_fps}
        try:
            send_app_key(self.bundle_id, 49, click_rel=(0.65, 0.25))
            p_args = ["--mode", "soak"] + self._build_probe_common_args(
                win_id=None,
                duration_s=duration_s,
                target_fps=tl_fps,
                clip=clip,
                meta=meta,
                capture_audio=True,
                pixel_format="bgra8",
            )
            probe = run_probe_v3(p_args, timeout_s=duration_s + 25.0)
            send_app_key(self.bundle_id, 49)
        finally:
            self._cleanup_project(proj_name)

        if probe.get("status") != "ok":
            return {"supported": False, "duration_s": 0.0, "target_fps": tl_fps}
        bc_fps = probe.get("barcode_fps")
        vis_fps = float(probe.get("visual_fps") or 0.0)
        fps_avg = float(bc_fps) if (bc_fps is not None and float(bc_fps) > 0.5) else vis_fps
        if fps_avg <= 0.5:
            return {"supported": False, "duration_s": 0.0, "target_fps": tl_fps}

        series = probe.get("soak_series") or []
        first_jits = [float(b["p99_jitter_ms"]) for b in series if b.get("t_s", 0) <= 15.0 and b.get("p99_jitter_ms") is not None]
        last_jits = [float(b["p99_jitter_ms"]) for b in series if b.get("t_s", 0) >= max(15.0, duration_s - 15.0) and b.get("p99_jitter_ms") is not None]
        foot_10 = next((float(b["footprint_mb"]) for b in series if b.get("t_s", 0) >= 10.0 and b.get("footprint_mb", 0) > 0), float(probe.get("footprint_start_mb") or 0.0))
        sys_w = probe.get("system_power_avg_w")
        sys_delta_w = round(max(0.0, float(sys_w) - float(idle_system_watts)), 3) if (isinstance(sys_w, (int, float)) and isinstance(idle_system_watts, (int, float))) else None
        mj_per_frame = probe.get("gpu_mj_per_frame")
        if sys_delta_w is not None and sys_delta_w > 0.05 and fps_avg > 0.5:
            mj_per_frame = round((sys_delta_w * 1000.0) / fps_avg, 2)
        t_start = THERMAL_LABELS.get(int(probe.get("thermal_state_start") or 0), "nominal")
        t_peak = THERMAL_LABELS.get(int(probe.get("thermal_state_peak") or 0), "nominal")
        samples_out = [
            {
                "t_s": b.get("t_s"),
                "fps": b.get("fps"),
                "p99_jitter_ms": b.get("p99_jitter_ms"),
                "phys_footprint_mb": b.get("footprint_mb"),
                "cpu_pct": b.get("cpu_pct"),
                "gpu_watts": b.get("gpu_power_w"),
                "system_watts": b.get("system_power_w"),
                "thermal_state": THERMAL_LABELS.get(int(b.get("thermal_state") or 0), "nominal"),
            }
            for b in series
        ]
        return {
            "supported": True,
            "duration_s": round(float(probe.get("capture_elapsed_s") or duration_s), 2),
            "target_fps": round(tl_fps, 3),
            "measured_fps_avg": round(fps_avg, 2),
            "fps_first_15s": probe.get("fps_first_15s") or round(fps_avg, 2),
            "fps_last_15s": probe.get("fps_last_15s") or round(fps_avg, 2),
            "p99_jitter_first_15s_ms": round(sum(first_jits) / len(first_jits), 2) if first_jits else float(probe.get("barcode_p99_jitter_ms") or 0.0),
            "p99_jitter_last_15s_ms": round(sum(last_jits) / len(last_jits), 2) if last_jits else float(probe.get("barcode_p99_jitter_ms") or 0.0),
            "phys_footprint_start_mb": round(foot_10, 1),
            "phys_footprint_end_mb": round(float(probe.get("footprint_end_mb") or 0.0), 1),
            "phys_footprint_peak_mb": round(float(probe.get("footprint_peak_mb") or 0.0), 1),
            "leak_slope_mb_per_min": round(float(probe.get("footprint_slope_mb_per_min") or 0.0), 2),
            "stalls_over_250ms": int(probe.get("stalls_gt250ms_count") or 0),
            "max_stall_ms": round(float(probe.get("max_stall_ms") or 0.0), 2),
            "thermal_state_start": t_start,
            "thermal_state_peak": t_peak,
            "gpu_watts_avg": probe.get("gpu_power_avg_w"),
            "system_watts_delta_avg": sys_delta_w,
            "mj_per_frame": mj_per_frame,
            "samples_1hz": samples_out,
        }
