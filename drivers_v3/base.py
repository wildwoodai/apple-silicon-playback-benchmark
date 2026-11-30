#!/usr/bin/env python3
"""
ASPB v3.0 — Black-Box Shipping-App PlayerDriver Base Class & External Probe Bridge.

Every video player under test — with zero exceptions — inherits from `PlayerDriver`
and is measured exclusively through the same external `macos_sck_probe_v3` pipeline
(120Hz ScreenCaptureKit .screen + .audio, RUSAGE_INFO_V6, IOReport GPU Energy,
IOKit AppleSmartBattery SystemLoad, and ProcessInfo.thermalState).

Pure Python 3 stdlib. Zero proprietary internals, zero personal paths.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


V3_DIR = Path(__file__).resolve().parent.parent
PROBE_SWIFT = V3_DIR / "macos_sck_probe_v3.swift"
THERMAL_LABELS = {0: "nominal", 1: "fair", 2: "serious", 3: "critical"}


def ax_is_trusted() -> bool:
    try:
        asvc = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        asvc.AXIsProcessTrusted.restype = ctypes.c_bool
        return bool(asvc.AXIsProcessTrusted())
    except Exception:
        return False


def find_ffprobe() -> Optional[str]:
    candidates: List[Path] = []
    for k in ("ASPB_FFPROBE_BIN", "FFPROBE_BIN"):
        v = os.environ.get(k)
        if v:
            candidates.append(Path(v))
    for k in ("ASPB_FFMPEG_BIN", "FFMPEG_BIN"):
        v = os.environ.get(k)
        if v:
            candidates.append(Path(v).resolve().parent / "ffprobe")
    w = shutil.which("ffprobe")
    if w:
        candidates.append(Path(w))
    for p in (Path("/opt/homebrew/bin/ffprobe"), Path("/usr/local/bin/ffprobe")):
        candidates.append(p)
    for c in candidates:
        if c.is_file() and os.access(c, os.X_OK):
            return str(c.resolve())
    return None


def probe_clip_metadata(path: Path) -> Dict[str, Any]:
    """Read lightweight stream geometry/fps/audio metadata using ffprobe."""
    info: Dict[str, Any] = {
        "width": 3840,
        "height": 2160,
        "fps": 24.0,
        "duration_s": 0.0,
        "codec_name": "",
        "pix_fmt": "",
        "has_audio": False,
        "color_transfer": "",
        "color_space": "",
    }
    ffp = find_ffprobe()
    if not ffp or not path.exists() or path.is_dir():
        return info
    try:
        res = subprocess.run(
            [
                ffp, "-v", "error",
                "-show_entries", "stream=codec_type,codec_name,width,height,pix_fmt,avg_frame_rate,r_frame_rate,duration,color_transfer,color_space:format=duration",
                "-of", "json", str(path),
            ],
            capture_output=True, text=True, timeout=10,
        )
        if res.returncode != 0:
            return info
        data = json.loads(res.stdout)
        for s in data.get("streams") or []:
            ct = s.get("codec_type")
            if ct == "audio":
                info["has_audio"] = True
            elif ct == "video" and not info["codec_name"]:
                info["width"] = int(s.get("width") or info["width"])
                info["height"] = int(s.get("height") or info["height"])
                info["codec_name"] = str(s.get("codec_name") or "")
                info["pix_fmt"] = str(s.get("pix_fmt") or "")
                info["color_transfer"] = str(s.get("color_transfer") or "")
                info["color_space"] = str(s.get("color_space") or "")
                fps_s = s.get("avg_frame_rate") or s.get("r_frame_rate") or "24/1"
                if "/" in fps_s:
                    n, d = fps_s.split("/", 1)
                    if float(d) > 0 and float(n) > 0:
                        info["fps"] = float(n) / float(d)
                elif float(fps_s) > 0:
                    info["fps"] = float(fps_s)
                dur = s.get("duration") or (data.get("format") or {}).get("duration")
                if dur:
                    info["duration_s"] = float(dur)
    except Exception:
        pass
    return info


def get_probe_cache_dir() -> Path:
    env_d = os.environ.get("ASPB_BIN_CACHE")
    if env_d:
        return Path(env_d)
    return Path(tempfile.gettempdir()) / "aspb-v3-bin"


def ensure_probe_v3() -> Path:
    cache_dir = get_probe_cache_dir()
    cache_dir.mkdir(parents=True, exist_ok=True)
    src_bytes = PROBE_SWIFT.read_bytes()
    h = hashlib.sha256(src_bytes).hexdigest()[:12]
    out_bin = cache_dir / f"macos_sck_probe_v3_{h}"
    if out_bin.is_file() and os.access(out_bin, os.X_OK):
        return out_bin
    cmd = [
        "xcrun", "swiftc", "-O", "-parse-as-library",
        "-target", "arm64-apple-macos14.0",
        str(PROBE_SWIFT), "-o", str(out_bin),
    ]
    for fw in (
        "Accelerate", "AppKit", "CoreAudio", "CoreGraphics", "CoreMedia",
        "CoreVideo", "Foundation", "IOKit", "QuartzCore", "ScreenCaptureKit",
    ):
        cmd.extend(["-framework", fw])
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"Failed compiling macos_sck_probe_v3.swift:\n{res.stderr}")
    return out_bin


def run_probe_v3(args_list: List[str], timeout_s: float = 45.0) -> Dict[str, Any]:
    probe_bin = ensure_probe_v3()
    with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tf:
        out_json = Path(tf.name)
    try:
        cmd = [str(probe_bin), *args_list, "--out", str(out_json)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s)
        if out_json.is_file() and out_json.stat().st_size > 0:
            return json.loads(out_json.read_text(encoding="utf-8"))
        return {"status": "probe_error", "error": f"rc={res.returncode} stderr={res.stderr.strip()[:260]}"}
    except subprocess.TimeoutExpired:
        return {"status": "timeout", "error": f"probe timed out after {timeout_s:.1f}s"}
    finally:
        try:
            if out_json.exists():
                out_json.unlink()
        except Exception:
            pass


def list_app_windows(bundle_id: str) -> List[Dict[str, Any]]:
    probe_bin = ensure_probe_v3()
    try:
        res = subprocess.run([str(probe_bin), "--mode", "list-windows"], capture_output=True, text=True, timeout=8)
        if res.returncode != 0:
            return []
        wins = json.loads(res.stdout)
        return [w for w in wins if w.get("bundle_id") == bundle_id]
    except Exception:
        return []


def send_app_key(
    bundle_id: str,
    keycode: int,
    modifiers: Optional[str] = None,
    click_rel: Optional[Tuple[float, float]] = None,
) -> bool:
    if not ax_is_trusted():
        return False
    probe_bin = ensure_probe_v3()
    cmd = [str(probe_bin), "--mode", "send-key", "--bundle-id", bundle_id, "--keycode", str(keycode)]
    if modifiers:
        cmd.extend(["--modifiers", modifiers])
    if click_rel is not None:
        cmd.extend(["--click-rel", f"{click_rel[0]:.3f},{click_rel[1]:.3f}"])
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=6)
        return res.returncode == 0
    except Exception:
        return False


def read_bundle_version(app_bundle: Path) -> str:
    if not app_bundle.exists():
        return "not_installed"
    try:
        res = subprocess.run(
            ["defaults", "read", str(app_bundle / "Contents" / "Info"), "CFBundleShortVersionString"],
            capture_output=True, text=True, timeout=5,
        )
        return res.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def warm_os_file_cache(path: Path, max_bytes: int = 256 * 1024 * 1024) -> None:
    """Deterministic sequential pre-read to place file cleanly in OS page cache before warm trials."""
    targets: List[Path] = []
    if path.is_file():
        targets = [path]
    elif path.is_dir():
        targets = sorted(p for p in path.iterdir() if p.is_file())[:16]
    read_total = 0
    for p in targets:
        try:
            with p.open("rb") as fh:
                while read_total < max_bytes:
                    chunk = fh.read(4 * 1024 * 1024)
                    if not chunk:
                        break
                    read_total += len(chunk)
        except Exception:
            pass


def make_unsupported_t1(
    target_fps: float,
    open_status: str = "unsupported",
    notes: str = "",
    cpu_pct_avg: float = 0.0,
    phys_footprint_peak_mb: float = 0.0,
) -> Dict[str, Any]:
    return {
        "supported": False,
        "open_status": open_status,
        "measurement_method": "optical_barcode_sck_120hz",
        "target_fps": round(float(target_fps), 3),
        "measured_fps": 0.0,
        "sc_capture_fps": None,
        "frames_expected": 0,
        "frames_presented": 0,
        "frames_dropped": 0,
        "drop_rate": 1.0,
        "p50_interval_ms": 0.0,
        "p95_jitter_ms": None,
        "p99_jitter_ms": None,
        "max_stall_ms": 0.0,
        "stalls_over_250ms": 0,
        "cpu_pct_avg": round(float(cpu_pct_avg), 2),
        "cpu_pct_peak": round(float(cpu_pct_avg), 2),
        "phys_footprint_peak_mb": round(float(phys_footprint_peak_mb), 1),
        "rss_peak_mb": round(float(phys_footprint_peak_mb), 1),
        "gpu_device_util_avg": 0.0,
        "gpu_watts_avg": None,
        "system_watts_delta_avg": None,
        "mj_per_frame": None,
        "thermal_state_peak": "nominal",
        "audio_active": False,
        "notes": notes,
    }


def _scale_patches_to_255(patches_01: Optional[List[List[float]]]) -> Optional[List[List[float]]]:
    if not patches_01:
        return None
    return [
        [round(max(0.0, min(255.0, float(c) * 255.0)), 2) for c in rgb[:3]]
        for rgb in patches_01
    ]


def probe_to_trial_t1(
    probe: Dict[str, Any],
    clip: Dict[str, Any],
    *,
    target_fps: float,
    duration_s: float,
    idle_footprint_mb: float = 0.0,
    idle_system_watts: Optional[float] = None,
    min_vis_unique: int = 3,
    extra_notes: str = "",
) -> Dict[str, Any]:
    """Convert raw macos_sck_probe_v3 playback output into a strict schema_v3.json TrialT1/T3/T4 object."""
    if probe.get("status") != "ok":
        return make_unsupported_t1(
            target_fps,
            open_status=str(probe.get("status") or "unsupported"),
            notes=f"Probe failed: {probe.get('error', 'unknown')}",
        )

    bc_locked = bool((probe.get("barcode_lock") or {}).get("locked", False))
    bc_fps = probe.get("barcode_fps")
    bc_unique = int(probe.get("barcode_unique_frames") or 0)
    bc_valid = int(probe.get("barcode_reads_valid") or 0)
    bc_invalid = int(probe.get("barcode_reads_invalid") or 0)
    vis_fps = float(probe.get("visual_fps") or 0.0)
    vis_unique = int(probe.get("visual_unique_frames") or 0)
    is_black = bool(probe.get("is_black_screen", False))
    is_frozen = bool(probe.get("is_frozen", False))
    sc_cap_fps = float(probe.get("sc_capture_fps") or 0.0)
    cap_elapsed = max(0.25, float(probe.get("capture_elapsed_s") or duration_s))

    cpu_avg = float(probe.get("cpu_pct_avg") or 0.0)
    cpu_peak = float(probe.get("cpu_pct_peak") or cpu_avg)
    foot_peak = float(probe.get("footprint_peak_mb") or probe.get("rss_peak_mb") or 0.0)
    rss_peak = float(probe.get("rss_peak_mb") or foot_peak)

    bc_trustworthy = (
        bc_locked
        and bc_fps is not None
        and float(bc_fps) > 0.5
        and bc_unique >= 5
        and bc_valid >= 10
        and (bc_valid / max(1, bc_valid + bc_invalid)) >= 0.45
    )

    if is_black and not bc_trustworthy:
        return make_unsupported_t1(
            target_fps,
            open_status="black_screen",
            notes=f"Black video output (vis_unique={vis_unique}). {extra_notes}".strip(),
            cpu_pct_avg=cpu_avg,
            phys_footprint_peak_mb=foot_peak,
        )

    if bc_trustworthy:
        method = "optical_barcode_sck_120hz"
        measured_fps = float(bc_fps)
        p50_ms = float(probe.get("barcode_p50_interval_ms") or (1000.0 / max(1.0, measured_fps)))
        p95_jit = probe.get("barcode_p95_jitter_ms")
        p99_jit = probe.get("barcode_p99_jitter_ms")
        raw_drop = float(probe.get("barcode_drop_rate") or 0.0)
        frames_presented = max(int(probe.get("barcode_transitions") or 0), bc_unique)
        frames_dropped = int(probe.get("barcode_skipped_frames") or 0)
    elif vis_fps > 0.25 and not is_frozen and vis_unique >= min_vis_unique:
        method = "optical_visual_hash_sck_120hz"
        measured_fps = vis_fps
        p50_ms = float(probe.get("visual_p50_interval_ms") or (1000.0 / max(1.0, measured_fps)))
        p95_jit = probe.get("visual_p95_jitter_ms") if vis_unique >= 5 else None
        p99_jit = probe.get("visual_p99_jitter_ms") if vis_unique >= 5 else None
        raw_drop = max(0.0, 1.0 - measured_fps / max(1.0, target_fps))
        frames_presented = max(int(probe.get("visual_transitions") or 0), vis_unique)
        frames_dropped = max(0, int(round(target_fps * cap_elapsed)) - frames_presented)
    else:
        return make_unsupported_t1(
            target_fps,
            open_status="frozen" if is_frozen else "unsupported",
            notes=f"No optical frame motion (bc_unique={bc_unique}, vis_unique={vis_unique}). {extra_notes}".strip(),
            cpu_pct_avg=cpu_avg,
            phys_footprint_peak_mb=foot_peak,
        )

    # Guard degenerate slideshow jitter identically across all players
    if frames_presented < 5 or (p99_jit is not None and float(p99_jit) <= 0.001 and measured_fps < target_fps * 0.75):
        p95_jit = None
        p99_jit = None

    gpu_util_avg = float(probe.get("gpu_device_util_avg") or 0.0)
    gpu_w = probe.get("gpu_power_avg_w")
    sys_w = probe.get("system_power_avg_w")
    sys_delta_w: Optional[float] = None
    if isinstance(sys_w, (int, float)) and isinstance(idle_system_watts, (int, float)):
        sys_delta_w = round(max(0.0, float(sys_w) - float(idle_system_watts)), 3)

    # Compute mJ/frame from net system power delta if available, else GPU IOReport mJ/frame
    mj_per_frame = probe.get("gpu_mj_per_frame")
    if sys_delta_w is not None and sys_delta_w > 0.05 and measured_fps > 0.5:
        mj_per_frame = round((sys_delta_w * 1000.0) / measured_fps, 2)

    therm_idx = int(probe.get("thermal_state_peak") or 0)
    therm_str = THERMAL_LABELS.get(therm_idx, "nominal")

    ps = probe.get("patch_sampling") or {}
    is_real_cam = bool(clip.get("is_real_camera", False))
    patches_255 = _scale_patches_to_255(ps.get("patches_rgb")) if (not is_real_cam and ps.get("samples", 0) > 0) else None
    ramp_255 = _scale_patches_to_255(ps.get("ramp_rgb")) if (not is_real_cam and ps.get("samples", 0) > 0) else None
    hdr_peak_rgb: Optional[List[float]] = None
    if ps.get("pixel_format") == "rgba16f" and ps.get("edr_peak_channel", 0) > 0:
        pk = float(ps["edr_peak_channel"])
        hdr_peak_rgb = [round(pk, 3), round(pk, 3), round(pk, 3)]

    cs = probe.get("color_stats") or {}
    color_fidelity_mode: Optional[str] = None
    if is_real_cam and clip.get("is_log") and int(cs.get("samples") or 0) > 0:
        l_p05 = float(cs.get("luma_p05") or 0.0)
        l_p95 = float(cs.get("luma_p95") or 0.0)
        l_std = float(cs.get("luma_std") or 0.0)
        sat_p95 = float(cs.get("chroma_sat_p95") or 0.0)
        l_span = l_p95 - l_p05
        # Objective optical contrast & chroma expansion check for camera-original LOG -> Rec.709 auto-conversion:
        # Unconverted flat LOG sits in narrow lifted range (typically luma_p05 > 35-65, span < 115, sat_p95 < 0.22).
        if l_span >= 122.0 and l_p05 <= 42.0 and (l_std >= 38.0 or sat_p95 >= 0.24):
            color_fidelity_mode = "auto_log_or_hdr_10bit"
        else:
            color_fidelity_mode = "unconverted_log_or_clipped"
    elif is_real_cam and clip.get("is_hdr") and ps.get("pixel_format") == "rgba16f" and ps.get("edr_active"):
        color_fidelity_mode = "auto_log_or_hdr_10bit"

    aud = probe.get("audio_sync") or {}
    audio_active = bool(aud.get("audio_active", False))

    # Alpha matte check (ProRes 4444 alpha clip has checkerboard/alpha region in top-left-mid ROI)
    alpha_std = ps.get("alpha_roi_luma_std")
    alpha_verified: Optional[bool] = None
    if (clip.get("requires_alpha") or clip.get("has_alpha")) and alpha_std is not None:
        alpha_verified = float(alpha_std) >= 3.0 or (ps.get("alpha_roi_luma_mean") is not None and float(ps["alpha_roi_luma_mean"]) < 245.0)

    notes_parts = [
        f"bc_locked={bc_locked}",
        f"bc_unique={bc_unique}",
        f"vis_unique={vis_unique}",
        f"sc_hz={sc_cap_fps:.1f}",
        f"stalls250={int(probe.get('stalls_gt250ms_count') or 0)}",
        f"max_stall={float(probe.get('max_stall_ms') or 0.0):.1f}ms",
        f"patch_anch={bool(ps.get('anchored', False))}",
        f"audio_db={aud.get('audio_rms_dbfs', -140)}",
    ]
    if is_real_cam and int(cs.get("samples") or 0) > 0:
        notes_parts.append(
            f"luma={float(cs.get('luma_p05', 0)):.0f}..{float(cs.get('luma_p95', 0)):.0f}(std={float(cs.get('luma_std', 0)):.1f},sat95={float(cs.get('chroma_sat_p95', 0)):.2f})"
        )
    if extra_notes:
        notes_parts.append(extra_notes)

    out: Dict[str, Any] = {
        "supported": True,
        "open_status": "ok",
        "measurement_method": method,
        "target_fps": round(float(target_fps), 3),
        "measured_fps": round(measured_fps, 2),
        "sc_capture_fps": round(sc_cap_fps, 2) if sc_cap_fps > 1.0 else None,
        "frames_expected": int(round(target_fps * cap_elapsed)),
        "frames_presented": int(frames_presented),
        "frames_dropped": int(frames_dropped),
        "drop_rate": round(max(0.0, min(1.0, raw_drop)), 4),
        "p50_interval_ms": round(p50_ms, 3),
        "p95_jitter_ms": round(float(p95_jit), 3) if p95_jit is not None else None,
        "p99_jitter_ms": round(float(p99_jit), 3) if p99_jit is not None else None,
        "max_stall_ms": round(float(probe.get("max_stall_ms") or 0.0), 2),
        "stalls_over_250ms": int(probe.get("stalls_gt250ms_count") or 0),
        "cpu_pct_avg": round(cpu_avg, 2),
        "cpu_pct_peak": round(cpu_peak, 2),
        "phys_footprint_peak_mb": round(foot_peak, 1),
        "phys_footprint_idle_mb": round(float(idle_footprint_mb), 1),
        "rss_peak_mb": round(rss_peak, 1),
        "gpu_device_util_avg": round(gpu_util_avg, 2),
        "gpu_watts_avg": round(float(gpu_w), 3) if isinstance(gpu_w, (int, float)) else None,
        "system_watts_delta_avg": sys_delta_w,
        "mj_per_frame": round(float(mj_per_frame), 2) if isinstance(mj_per_frame, (int, float)) else None,
        "thermal_state_peak": therm_str,
        "audio_active": audio_active,
        "audio_present": audio_active,
        "audio_rms_dbfs": aud.get("audio_rms_dbfs"),
        "av_offset_median_ms": aud.get("av_offset_median_ms"),
        "av_offset_jitter_ms": aud.get("av_offset_jitter_ms"),
        "measured_dar": ps.get("measured_dar"),
        "notes": ", ".join(notes_parts),
    }
    if color_fidelity_mode is not None:
        out["color_fidelity_mode"] = color_fidelity_mode
    if patches_255 is not None:
        out["patch_rgbs_srgb"] = patches_255
    if ramp_255 is not None:
        out["gray_ramp_rgbs_srgb"] = ramp_255
    if hdr_peak_rgb is not None:
        out["hdr_peak_linear_rgb"] = hdr_peak_rgb
    if alpha_verified is not None:
        out["alpha_matte_verified"] = alpha_verified
    return out


class PlayerDriver:
    """
    Base class for all ASPB v3.0 black-box macOS shipping-app player drivers.

    Community contributors adding new players (e.g., mpv, Infuse, Elmedia, Movist Pro)
    only need to subclass `PlayerDriver`, set bundle metadata, and override `open_clip_for_playback()`
    if custom transport triggers are needed.
    """

    player_id: str = "unknown"
    player_name: str = "Unknown Player"
    app_bundle: Path = Path("/Applications/Unknown.app")
    bundle_id: str = ""
    process_name: str = ""
    launch_method: str = "shipping_app_bundle"
    player_profile: str = "default"
    viewer_roi: Optional[Tuple[float, float, float, float]] = None
    exclude_titles: str = "loading,welcome,preferences,settings,about"
    min_window_width: int = 420
    min_window_height: int = 240
    window_wait_s: float = 16.0
    # Default forward-seek keystroke for T5 (Right Arrow = 124)
    seek_keycode: int = 124
    seek_modifiers: Optional[str] = None
    supports_folder_sequences: bool = False
    supports_warm_open: bool = True

    def __init__(self, profile: str = "default") -> None:
        self.player_profile = profile
        self.idle_footprint_mb: float = 0.0

    def is_installed(self) -> bool:
        return self.app_bundle.exists()

    def get_version(self) -> str:
        return read_bundle_version(self.app_bundle)

    def configure_once(self) -> None:
        """Optional idempotent non-playback UX suppression (welcome/update dialogs only)."""
        return

    def quit_cleanly(self) -> None:
        if not self.process_name:
            return
        if subprocess.run(["pgrep", "-x", self.process_name], capture_output=True).returncode != 0:
            return
        subprocess.run(["pkill", "-TERM", "-x", self.process_name], capture_output=True)
        for _ in range(20):
            if subprocess.run(["pgrep", "-x", self.process_name], capture_output=True).returncode != 0:
                time.sleep(0.25)
                return
            time.sleep(0.1)
        subprocess.run(["pkill", "-9", "-x", self.process_name], capture_output=True)
        time.sleep(0.25)

    def resolve_open_target(self, clip_path: Path, clip: Dict[str, Any]) -> Path:
        is_seq = (
            clip.get("container") in ("ari_sequence", "cdng_sequence", "dcp_package")
            or clip.get("format_family") in ("cinemadng", "dcp_j2k")
        )
        if self.supports_folder_sequences and is_seq:
            return clip_path.parent if clip_path.is_file() else clip_path
        return clip_path

    def build_open_command(self, clip_path: Path, clip: Dict[str, Any]) -> List[str]:
        target = self.resolve_open_target(clip_path, clip)
        return ["/usr/bin/open", "-a", str(self.app_bundle), str(target)]

    def wait_for_player_window(self, wait_budget_s: float = 12.0) -> Optional[Dict[str, Any]]:
        ex_list = [x.strip().lower() for x in self.exclude_titles.split(",") if x.strip()]
        deadline = time.time() + wait_budget_s
        while time.time() < deadline:
            wins = list_app_windows(self.bundle_id)
            cands = [
                w for w in wins
                if int(w.get("layer", 0)) == 0
                and float(w.get("width", 0)) >= self.min_window_width
                and float(w.get("height", 0)) >= self.min_window_height
                and not any(ex in str(w.get("title", "")).lower() for ex in ex_list)
            ]
            if cands:
                return max(cands, key=lambda w: float(w["width"]) * float(w["height"]))
            time.sleep(0.10)
        return None

    def trigger_playback(self, win: Dict[str, Any], clip: Dict[str, Any]) -> None:
        """Override in players that open paused and need Spacebar/AppleScript to start playing."""
        return

    def _spawn_open_command(self, clip_path: Path, clip: Dict[str, Any]) -> subprocess.Popen:
        try:
            subprocess.Popen(["caffeinate", "-u", "-t", "60"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass
        cmd = self.build_open_command(clip_path, clip)
        return subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def measure_idle_footprint_mb(self) -> float:
        """Measure shipping app idle physical footprint with no clip loaded."""
        self.quit_cleanly()
        time.sleep(0.25)
        subprocess.run(["/usr/bin/open", "-a", str(self.app_bundle)], capture_output=True)
        time.sleep(2.0)
        pid = 0
        wins = list_app_windows(self.bundle_id)
        if wins:
            pid = int(wins[0].get("pid") or 0)
        if pid <= 0 and self.process_name:
            r = subprocess.run(["pgrep", "-x", self.process_name], capture_output=True, text=True)
            if r.returncode == 0 and r.stdout.strip():
                pid = int(r.stdout.strip().splitlines()[0])
        if pid <= 0:
            bundle_bin = str(self.app_bundle / "Contents" / "MacOS")
            r = subprocess.run(["pgrep", "-f", bundle_bin], capture_output=True, text=True)
            if r.returncode == 0 and r.stdout.strip():
                pid = int(r.stdout.strip().splitlines()[0])
        if pid > 0:
            # Query actual physical footprint via macOS `footprint` or `ps` RSS fallback
            r = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True)
            if r.returncode == 0 and r.stdout.strip().isdigit():
                self.idle_footprint_mb = round(int(r.stdout.strip()) / 1024.0, 1)
            if wins:
                p = run_probe_v3(["--mode", "playback", "--pid", str(pid), "--duration", "0.6", "--wait-window", "2.0", "--barcode", "false", "--audio", "false"], timeout_s=10.0)
                if p.get("status") == "ok" and float(p.get("footprint_peak_mb") or 0.0) > 0:
                    self.idle_footprint_mb = round(float(p["footprint_peak_mb"]), 1)
        self.quit_cleanly()
        return self.idle_footprint_mb

    def _build_probe_common_args(
        self,
        *,
        win_id: Optional[int],
        duration_s: float,
        target_fps: float,
        clip: Dict[str, Any],
        meta: Dict[str, Any],
        capture_audio: bool,
        pixel_format: str,
    ) -> List[str]:
        src_w = int(clip.get("width") or meta.get("width") or 3840)
        src_h = int(clip.get("height") or meta.get("height") or 2160)
        has_barcode = bool(clip.get("has_barcode", not clip.get("is_real_camera", False)))
        args = [
            "--duration", f"{duration_s:.2f}",
            "--wait-window", "3.0",
            "--target-fps", f"{target_fps:.3f}",
            "--barcode", "true" if has_barcode else "false",
            "--audio", "true" if capture_audio else "false",
            "--pixel-format", pixel_format,
            "--src-dims", f"{src_w},{src_h}",
            "--min-width", str(self.min_window_width),
            "--min-height", str(self.min_window_height),
        ]
        if win_id is not None:
            args.extend(["--window-id", str(win_id)])
        elif self.bundle_id:
            args.extend(["--bundle-id", self.bundle_id])
        if self.viewer_roi is not None:
            r = self.viewer_roi
            args.extend(["--roi", f"{r[0]:.4f},{r[1]:.4f},{r[2]:.4f},{r[3]:.4f}"])
        return args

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
        """Run one isolated black-box steady-state trial (T1 / T3 / T4)."""
        clip_path_str = clip.get("resolved_path")
        target_fps = float(clip.get("fps") or 24.0)
        if not clip_path_str or not Path(clip_path_str).exists():
            return make_unsupported_t1(target_fps, "unsupported", notes="Clip missing on disk.")
        clip_path = Path(clip_path_str)
        if clip_path.is_dir() and not self.supports_folder_sequences:
            return make_unsupported_t1(target_fps, "unsupported", notes=f"{self.player_name} does not open sequence folders.")

        meta = probe_clip_metadata(clip_path)
        if not clip.get("fps"):
            target_fps = float(meta.get("fps") or 24.0)
        if warm_cache:
            warm_os_file_cache(clip_path)

        self.quit_cleanly()
        time.sleep(0.25)

        proc = self._spawn_open_command(clip_path, clip)
        win = self.wait_for_player_window(wait_budget_s=self.window_wait_s)
        if not win:
            try:
                proc.terminate()
            except Exception:
                pass
            self.quit_cleanly()
            return make_unsupported_t1(target_fps, "unsupported", notes=f"{self.player_name} did not open a playback window.")

        try:
            self.trigger_playback(win, clip)
            clip_dur = float(clip.get("duration_sec") or meta.get("duration_s") or 6.0)
            cap_dur = min(duration_s, max(1.8, clip_dur - 0.6)) if clip_dur >= 2.5 else duration_s
            p_args = ["--mode", "playback"] + self._build_probe_common_args(
                win_id=int(win["window_id"]),
                duration_s=cap_dur,
                target_fps=target_fps,
                clip=clip,
                meta=meta,
                capture_audio=capture_audio,
                pixel_format=pixel_format,
            )
            probe = run_probe_v3(p_args, timeout_s=cap_dur + 20.0)
        finally:
            try:
                proc.terminate()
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

    def run_watch_open_trial(
        self,
        clip: Dict[str, Any],
        *,
        warm: bool = False,
        timeout_s: float = 12.0,
    ) -> Dict[str, Any]:
        """Run one black-box T2 Open-to-First-Frame trial (cold or warm) via watch-open."""
        clip_path_str = clip.get("resolved_path")
        if not clip_path_str or not Path(clip_path_str).exists():
            return {"supported": False, "cache_state": "warm" if warm else "cold", "open_status": "missing"}
        clip_path = Path(clip_path_str)
        if clip_path.is_dir() and not self.supports_folder_sequences:
            return {"supported": False, "cache_state": "warm" if warm else "cold", "open_status": "unsupported"}

        meta = probe_clip_metadata(clip_path)
        src_w = int(clip.get("width") or meta.get("width") or 3840)
        src_h = int(clip.get("height") or meta.get("height") or 2160)
        has_barcode = bool(clip.get("has_barcode", not clip.get("is_real_camera", False)))

        if not warm:
            self.quit_cleanly()
            time.sleep(0.35)
        else:
            warm_os_file_cache(clip_path)
            if not list_app_windows(self.bundle_id):
                subprocess.run(["/usr/bin/open", "-a", str(self.app_bundle)], capture_output=True)
                time.sleep(1.8)

        cmd = self.build_open_command(clip_path, clip)
        p_args = [
            "--mode", "watch-open",
            "--bundle-id", self.bundle_id,
            "--launch-cmd-json", json.dumps(cmd),
            "--wait-window", f"{timeout_s:.1f}",
            "--barcode", "true" if has_barcode else "false",
            "--src-dims", f"{src_w},{src_h}",
            "--min-width", str(self.min_window_width),
            "--min-height", str(self.min_window_height),
            "--exclude-titles", self.exclude_titles,
        ]
        if warm and self.supports_warm_open:
            p_args.append("--warm-existing")
        if self.viewer_roi is not None:
            r = self.viewer_roi
            p_args.extend(["--roi", f"{r[0]:.4f},{r[1]:.4f},{r[2]:.4f},{r[3]:.4f}"])

        res = run_probe_v3(p_args, timeout_s=timeout_s + 10.0)
        if not warm:
            self.quit_cleanly()

        ok = res.get("status") == "ok" and (res.get("first_nonblack_ms") is not None or res.get("first_barcode_ms") is not None)
        first_nb = res.get("first_barcode_ms") or res.get("first_nonblack_ms")
        return {
            "supported": ok,
            "window_appear_ms": res.get("window_appear_ms"),
            "first_nonblack_frame_ms": first_nb,
            "first_motion_ms": res.get("first_motion_ms"),
            "cache_state": "warm" if warm else "cold",
            "open_status": "ok" if ok else str(res.get("status") or "unsupported"),
        }

    def run_seek_trial(
        self,
        clip: Dict[str, Any],
        *,
        seek_count: int = 5,
        seek_interval_s: float = 1.4,
    ) -> Dict[str, Any]:
        """Run T5 Interactive Forward-Seek trial (5 consecutive keydown -> first new barcode frame)."""
        clip_path_str = clip.get("resolved_path")
        if not clip_path_str or not Path(clip_path_str).exists():
            return {"supported": False, "seeks": []}
        clip_path = Path(clip_path_str)
        meta = probe_clip_metadata(clip_path)
        src_w = int(clip.get("width") or meta.get("width") or 3840)
        src_h = int(clip.get("height") or meta.get("height") or 2160)
        warm_os_file_cache(clip_path)

        self.quit_cleanly()
        time.sleep(0.25)
        proc = self._spawn_open_command(clip_path, clip)
        win = self.wait_for_player_window(wait_budget_s=12.0)
        if not win:
            try:
                proc.terminate()
            except Exception:
                pass
            self.quit_cleanly()
            return {"supported": False, "seeks": []}

        try:
            self.trigger_playback(win, clip)
            time.sleep(0.4)
            p_args = [
                "--mode", "seek",
                "--window-id", str(win["window_id"]),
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
        finally:
            try:
                proc.terminate()
            except Exception:
                pass
            self.quit_cleanly()

        seeks_out: List[Dict[str, Any]] = []
        try:
            import color_delta_e as _cde  # type: ignore
        except Exception:
            _cde = None
        for ev in res.get("events") or []:
            if not ev.get("succeeded") or ev.get("seek_latency_ms") is None:
                continue
            patches_255 = _scale_patches_to_255(ev.get("post_seek_patches_rgb"))
            post_de: Optional[float] = None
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
        return {
            "supported": len(seeks_out) > 0,
            "seeks": seeks_out,
        }

    def run_soak_trial(
        self,
        clip: Dict[str, Any],
        *,
        duration_s: float = 60.0,
        idle_system_watts: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Run T6 60-Second Sustained Soak, Memory-Leak Slope & Energy trial."""
        clip_path_str = clip.get("resolved_path")
        target_fps = float(clip.get("fps") or 60.0)
        if not clip_path_str or not Path(clip_path_str).exists():
            return {"supported": False, "duration_s": 0.0, "target_fps": target_fps}
        clip_path = Path(clip_path_str)
        meta = probe_clip_metadata(clip_path)
        if not clip.get("fps"):
            target_fps = float(meta.get("fps") or 60.0)

        self.quit_cleanly()
        time.sleep(0.3)
        proc = self._spawn_open_command(clip_path, clip)
        win = self.wait_for_player_window(wait_budget_s=self.window_wait_s)
        if not win:
            try:
                proc.terminate()
            except Exception:
                pass
            self.quit_cleanly()
            return {"supported": False, "duration_s": 0.0, "target_fps": target_fps}

        try:
            self.trigger_playback(win, clip)
            p_args = ["--mode", "soak"] + self._build_probe_common_args(
                win_id=int(win["window_id"]),
                duration_s=duration_s,
                target_fps=target_fps,
                clip=clip,
                meta=meta,
                capture_audio=True,
                pixel_format="bgra8",
            )
            probe = run_probe_v3(p_args, timeout_s=duration_s + 25.0)
        finally:
            try:
                proc.terminate()
            except Exception:
                pass
            self.quit_cleanly()

        if probe.get("status") != "ok":
            return {"supported": False, "duration_s": 0.0, "target_fps": target_fps}

        bc_fps = probe.get("barcode_fps")
        vis_fps = float(probe.get("visual_fps") or 0.0)
        fps_avg = float(bc_fps) if (bc_fps is not None and float(bc_fps) > 0.5) else vis_fps
        if fps_avg <= 0.5:
            return {"supported": False, "duration_s": 0.0, "target_fps": target_fps}

        series = probe.get("soak_series") or []
        # Compute 15s p99 jitter first vs last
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
            "target_fps": round(target_fps, 3),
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
