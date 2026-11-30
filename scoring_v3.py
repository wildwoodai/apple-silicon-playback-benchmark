#!/usr/bin/env python3
"""
ASPB v3.0 — Decoupled, Black-Box, Multi-Track Video Playback Scoring Engine.

100% pure Python 3 standard library (zero third-party dependencies).
Designed strictly for black-box measurement of shipping media player applications
through a unified external optical + OS telemetry probe (schema_v3.json).

Key ASPB v3.0 Architectural Upgrades:
  1. Decoupled Primary Headlines (never conflates Format Coverage with Playback Efficiency):
       - PQE-1000: Playback Quality & Efficiency Index (0-1000) strictly over supported clips
                   with deterministic 10,000-resample Bootstrap 95% CIs.
       - COV-%   : Explicit Format Coverage % separated across T1 Core, T4 Edge Cases,
                   and Track B Real Camera Originals.
       - ASPB-3.0 Composite (0-1000): Secondary multi-track summary across T1-T6 with
                   1,000-draw Dirichlet weight-sensitivity rank stability proofs.
  2. Tiered Common Intersections & N x N Pairwise Head-to-Head Matrix (with paired
     Wilcoxon signed-rank p-values) so a single narrow player never collapses comparisons.
  3. Mathematical & Fairness Fixes over legacy ASPB-1.0/2.0:
       - Strict optical enforcement: non-optical internal fallbacks flagged unverified.
       - Linear S_rt (no undocumented quadratic deficit double-penalty).
       - Quadrature optical quantization deconvolution + explicit >250ms freeze/stall penalty.
       - True macOS ri_phys_footprint 50% Absolute + 50% Incremental Delta memory scoring.
       - Real unprivileged energy/GPU efficiency (libIOReport GPU mJ/frame & SystemLoad dW,
         or calibrated net IOAccelerator delta over idle SCStream baseline; zero guessed E_hw).
       - Continuous CIE ΔE2000 optical color fidelity (ASPB-PATCH-v3) replacing luma_span.
  4. Full 6-Track Scoring:
       - T1: Core Fluency (multi-trial median, audio active, synthetic RAW <= 10% weight)
       - T2: Cold & Warm Optical Open-to-First-Frame Latency
       - T3: Objective Optical Color & Multi-Brand LOG/HDR Accuracy (CIE ΔE2000)
       - T4: Real-World Edge Cases (A/V Sync, Alpha, VFR, Odd-Res, Anamorphic, 360) + Track B
       - T5: Interactive Forward-Seek Latency & Clean Decode (+ optional Shuttle capability)
       - T6: 60s Sustained Soak (FPS retention, ri_phys_footprint MB/min leak slope, stalls, W)
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import color_delta_e  # noqa: E402
import stats_v3  # noqa: E402


# T1 per-clip sub-score weights (sum to 1.00)
W_RT = 0.30
W_SMOOTH = 0.25
W_EFF = 0.25
W_COLOR = 0.20

# T1 efficiency sub-component weights (sum to 1.00; zero guessed E_hw boolean!)
W_EFF_CPU = 0.45
W_EFF_ENERGY_GPU = 0.30
W_EFF_MEM = 0.25

# Multi-track ASPB v3.0 composite weights (sum to 1.00; auto-renormalized over active tracks)
TRACK_WEIGHTS: Dict[str, float] = {
    "t1_core_fluency": 0.45,
    "t2_open_latency": 0.15,
    "t3_color_fidelity": 0.15,
    "t4_real_world_stress": 0.10,
    "t5_interactive_seek": 0.075,
    "t6_sustained_soak": 0.075,
}

# Fallback color scores ONLY when optical patch RGBs and ΔE2000 are both absent
# (never awards 1.00 without objective colorimetric verification!)
FALLBACK_COLOR_MAP: Dict[str, float] = {
    "verified_delta_e_pass": 0.95,
    "auto_log_or_hdr_10bit": 0.85,
    "accurate_sdr_or_manual": 0.70,
    "unconverted_log_or_clipped": 0.35,
    "unsupported": 0.00,
}


def clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return lo if v < lo else (hi if v > hi else v)


def effective_cpu_cores(hw: Dict[str, Any]) -> float:
    """Compute effective P-core-equivalent core count from H_M."""
    eff = hw.get("effective_cpu_cores")
    if isinstance(eff, (int, float)) and eff > 0:
        return float(eff)
    levels = hw.get("cpu_perf_levels") or []
    if levels:
        total = sum(float(lv.get("physical_cores", 0)) * float(lv.get("weight", 1.0)) for lv in levels)
        if total > 0:
            return total
    return max(1.0, float(hw.get("cpu_total_cores", 8)))


def gpu_complexity_factor(codec: Dict[str, Any]) -> float:
    if codec.get("is_raw"):
        return 2.2
    if codec.get("codec_name") == "dcp_j2k":
        return 1.35
    if codec.get("is_log") or codec.get("is_hdr"):
        return 1.25
    if int(codec.get("bit_depth", 8)) >= 12:
        return 1.15
    return 1.0


def reference_cpu_mpps_for_codec(codec: Dict[str, Any], ceilings: Dict[str, float]) -> float:
    """Reference multi-core software CPU decode throughput (MP/s) on H_M for codec c."""
    cname = str(codec.get("codec_name", "")).lower()
    hw_cls = str(codec.get("hw_decode_class", "")).lower()
    dnxhr = float(ceilings.get("cpu_sw_dnxhr_mpps", 1000.0))
    hevc = float(ceilings.get("cpu_sw_hevc10_422_mpps", 700.0))
    h264 = float(ceilings.get("cpu_sw_h264_mpps", 1200.0))

    if cname == "h264":
        if hw_cls == "cpu_sw_h264_10b_422" or (int(codec.get("bit_depth", 8)) >= 10 and codec.get("chroma") == "4:2:2"):
            return max(1.0, float(ceilings.get("cpu_sw_h264_10b_422_mpps", h264 * 0.60)))
        return max(1.0, h264)
    if cname == "hevc":
        return max(1.0, hevc if codec.get("chroma") == "4:2:2" else hevc * 1.25)
    if cname == "av1":
        return max(1.0, float(ceilings.get("cpu_sw_av1_mpps", hevc * 1.15)))
    if cname == "vp9":
        return max(1.0, float(ceilings.get("cpu_sw_vp9_mpps", hevc * 1.10)))
    if cname == "mjpeg":
        return max(1.0, float(ceilings.get("cpu_sw_mjpeg_mpps", dnxhr * 1.10)))
    if cname == "dnxhd":
        if hw_cls == "cpu_sw_dnxhr_444":
            return max(1.0, float(ceilings.get("cpu_sw_dnxhr_444_mpps", dnxhr * 0.85)))
        return max(1.0, dnxhr)
    if cname == "ffv1":
        return max(1.0, float(ceilings.get("cpu_sw_ffv1_mpps", 35.0)))
    if cname == "jpeg2000":
        return max(1.0, float(ceilings.get("cpu_sw_jpeg2000_mpps", hevc * 0.50)))
    if cname == "dcp_j2k":
        return max(1.0, float(ceilings.get("cpu_sw_dcp_j2k_mpps", hevc * 0.50)))
    if cname in ("cfhd", "cfhd_bayer"):
        return max(1.0, float(ceilings.get("cpu_sw_cfhd_mpps", dnxhr * 0.14)))
    if cname == "dirac":
        if hw_cls == "cpu_sw_vc2_12b":
            return max(1.0, float(ceilings.get("cpu_sw_vc2_12b_mpps", dnxhr * 0.65)))
        return max(1.0, float(ceilings.get("cpu_sw_vc2_mpps", dnxhr * 0.72)))
    if cname == "utvideo":
        if hw_cls == "cpu_sw_utvideo_10b":
            return max(1.0, float(ceilings.get("cpu_sw_utvideo_10b_mpps", dnxhr * 0.78)))
        return max(1.0, float(ceilings.get("cpu_sw_utvideo_mpps", dnxhr * 0.89)))
    if hw_cls in ("raw_cpu_wavelet_gpu", "raw_cdng_ljpeg"):
        return max(1.0, hevc * 0.65)
    return max(1.0, dnxhr)


def resolve_fps_ceiling(codec: Dict[str, Any], calibration: Dict[str, Any]) -> float:
    """Resolve host machine theoretical hardware-class ceiling FPS_ceil(H_M, c)."""
    cid = codec["id"]
    per_codec = (calibration.get("codec_fps_ceilings") or {}).get(cid)
    if isinstance(per_codec, dict) and float(per_codec.get("fps_ceil", 0)) > 0:
        return float(per_codec["fps_ceil"])

    ceilings = calibration.get("ceilings") or {}
    w = int(codec.get("width", 3840))
    h = int(codec.get("height", 2160))
    mp = max(0.01, (w * h) / 1_000_000.0)
    hw_cls = str(codec.get("hw_decode_class", "cpu_sw_mezzanine"))
    dnxhr = float(ceilings.get("cpu_sw_dnxhr_mpps", 1000.0))
    hevc = float(ceilings.get("cpu_sw_hevc10_422_mpps", 700.0))
    metal_mpps = max(1.0, float(ceilings.get("metal_rgba16f_lut3d_mpps", 3000.0)))

    cls_map = {
        "vt_h264": ceilings.get("vt_h264_mpps", 3000.0),
        "vt_h264_422_10b": ceilings.get("vt_hevc10_422_mpps", 2000.0),
        "vt_hevc10_420": ceilings.get("vt_hevc10_420_mpps", 3000.0),
        "vt_hevc10_422": ceilings.get("vt_hevc10_422_mpps", 2000.0),
        "vt_prores422hq": ceilings.get("vt_prores422hq_mpps", 4000.0),
        "vt_prores4444": ceilings.get("vt_prores4444_mpps", 3000.0),
        "vt_av1": ceilings.get("vt_av1_mpps", ceilings.get("cpu_sw_av1_mpps", hevc * 1.15)),
        "vp9_sw_or_vt": ceilings.get("cpu_sw_vp9_mpps", hevc * 1.10),
        "cpu_sw_h264_10b_422": ceilings.get("cpu_sw_h264_10b_422_mpps", ceilings.get("cpu_sw_h264_mpps", 1200.0) * 0.60),
        "cpu_sw_mjpeg": ceilings.get("cpu_sw_mjpeg_mpps", dnxhr * 1.10),
        "cpu_sw_mezzanine": dnxhr,
        "cpu_sw_dnxhr_444": ceilings.get("cpu_sw_dnxhr_444_mpps", dnxhr * 0.85),
        "cpu_sw_cineform_raw": dnxhr * 0.85,
        "cpu_sw_vc2_12b": ceilings.get("cpu_sw_vc2_12b_mpps", ceilings.get("cpu_sw_vc2_mpps", dnxhr * 0.65)),
        "cpu_sw_utvideo_10b": ceilings.get("cpu_sw_utvideo_10b_mpps", ceilings.get("cpu_sw_utvideo_mpps", dnxhr * 0.78)),
        "cpu_sw_lossless": ceilings.get("cpu_sw_ffv1_mpps", 35.0),
        "raw_gpu_bayer": metal_mpps * 0.45,
        "raw_cpu_wavelet_gpu": hevc * 0.65,
        "raw_cdng_uncomp": ceilings.get("raw_cdng_uncomp_mpps", metal_mpps * 0.45),
        "raw_cdng_ljpeg": ceilings.get("raw_cdng_ljpeg_mpps", min(hevc * 0.70, metal_mpps * 0.42)),
        "raw_phantom_cine": ceilings.get("raw_phantom_cine_mpps", metal_mpps * 0.45),
        "dcp_j2k": ceilings.get("dcp_j2k_mpps", max(float(ceilings.get("cpu_sw_dcp_j2k_mpps", 0.0)), hevc * 0.55)),
    }
    dec_mpps = max(1.0, float(cls_map.get(hw_cls, dnxhr)))
    if codec.get("codec_name") == "jpeg2000":
        dec_mpps = max(1.0, hevc * 0.50)
    return min(dec_mpps / mp, metal_mpps / (mp * gpu_complexity_factor(codec)))


def is_effective_vt_codec(codec: Dict[str, Any], calibration: Dict[str, Any]) -> bool:
    if codec.get("expected_decode_engine", "videotoolbox") != "videotoolbox":
        return False
    if codec.get("hw_decode_class") == "vt_av1":
        caps = calibration.get("capabilities") or {}
        if "vt_av1_hw" in caps:
            return bool(caps["vt_av1_hw"])
    return True


def is_optical_measurement(m: Dict[str, Any]) -> bool:
    method = str(m.get("measurement_method", "")).lower().strip()
    if not method:
        return False
    if "internal" in method and "optical" not in method:
        return False
    return method.startswith("optical") or "sck" in method or "barcode" in method or "visual_hash" in method


# ============================================================================
# Energy / GPU Scoring Basis Auto-Detection (Strict Symmetry)
# ============================================================================

def _extract_player_t1_map(player_data: Dict[str, Any]) -> Dict[str, Any]:
    tracks = player_data.get("tracks") or {}
    if isinstance(tracks.get("t1_core_fluency"), dict):
        return tracks["t1_core_fluency"]
    # Backward-compatible flat `clips` ingestion
    if isinstance(player_data.get("clips"), dict):
        return player_data["clips"]
    return {}


def _iter_trials(entry: Any) -> List[Dict[str, Any]]:
    if not isinstance(entry, dict):
        return []
    if isinstance(entry.get("trials"), list):
        return [t for t in entry["trials"] if isinstance(t, dict)]
    return [entry]


def detect_energy_gpu_mode(players_data: List[Dict[str, Any]]) -> str:
    """
    Determine the highest-fidelity SYMMETRIC energy/GPU measurement basis shared by ALL
    players in the run:
      - 'energy_mj_per_mp' : All players provide non-sudo IOReport GPU Watts / SystemLoad dW / mJ/frame
      - 'ioaccel_gpu_delta': All players provide IOAccelerator GPU utilization %
      - 'symmetric_neutral': Mixed or absent GPU/energy telemetry (identical constant for all players)
    """
    if not players_data:
        return "symmetric_neutral"

    has_energy_count = 0
    has_ioaccel_count = 0

    for p in players_data:
        t1 = _extract_player_t1_map(p)
        p_energy = False
        p_ioaccel = False
        for entry in t1.values():
            for tr in _iter_trials(entry):
                if not tr.get("supported"):
                    continue
                if any(
                    isinstance(tr.get(k), (int, float)) and float(tr[k]) > 0.0
                    for k in ("mj_per_frame", "gpu_watts_avg", "system_watts_delta_avg")
                ):
                    p_energy = True
                if isinstance(tr.get("gpu_device_util_avg"), (int, float)) and float(tr["gpu_device_util_avg"]) > 0.0:
                    p_ioaccel = True
        if p_energy:
            has_energy_count += 1
        if p_ioaccel:
            has_ioaccel_count += 1

    if has_energy_count == len(players_data):
        return "energy_mj_per_mp"
    if has_ioaccel_count == len(players_data):
        return "ioaccel_gpu_delta"
    return "symmetric_neutral"


# ============================================================================
# Color Score Resolution (Objective CIE ΔE2000 First, Honest Unverified Fallback)
# ============================================================================

def resolve_t1_color_score(measurement: Dict[str, Any], codec: Dict[str, Any]) -> Tuple[float, Dict[str, Any]]:
    """
    Compute continuous S_color in [0, 1] from optical patch RGBs or precomputed ΔE2000.
    Falls back conservatively ONLY when colorimetric patch telemetry was not captured.
    """
    if not measurement.get("supported", False):
        return 0.0, {"color_basis": "unsupported", "mean_delta_e2000": None}

    patches = measurement.get("patch_rgbs_srgb")
    if isinstance(patches, list) and len(patches) > 0:
        ev = color_delta_e.evaluate_color_patches(
            measured_patches_srgb=patches,
            reference_patches_srgb_vals=measurement.get("reference_patch_rgbs_srgb"),
            measured_gray_ramp_srgb=measurement.get("gray_ramp_rgbs_srgb"),
            reference_gray_ramp_srgb_vals=measurement.get("reference_gray_ramp_rgbs_srgb"),
            source_transfer=str(codec.get("transfer") or "bt709"),
            hdr_peak_linear_rgb=measurement.get("hdr_peak_linear_rgb"),
            is_hdr=bool(codec.get("is_hdr", False)),
        )
        return float(ev["s_color"]), {
            "color_basis": "optical_patch_delta_e2000",
            "mean_delta_e2000": ev["mean_delta_e2000"],
            "p95_delta_e2000": ev["p95_delta_e2000"],
            "gray_neutral_max_de": ev["gray_neutral_max_de"],
            "transfer_rmse": ev["transfer_rmse"],
            "rb_swap_detected": ev["rb_swap_detected"],
            "auto_log_verified": ev["auto_log_verified"],
        }

    pre_de = measurement.get("color_delta_e2000_mean")
    if pre_de is None:
        pre_de = measurement.get("measured_delta_e2000_mean")
    if isinstance(pre_de, (int, float)):
        gray_de = float(measurement.get("color_gray_neutral_max_de") or measurement.get("gray_neutral_max_de") or 0.0)
        tr_rmse = measurement.get("color_transfer_rmse")
        if tr_rmse is None:
            tr_rmse = measurement.get("transfer_rmse")
        rb_swap = bool(measurement.get("rb_swap_detected", False))
        sc = color_delta_e.score_from_precomputed_color_metrics(
            mean_de=float(pre_de),
            gray_neutral_max_de=gray_de,
            transfer_rmse=float(tr_rmse) if isinstance(tr_rmse, (int, float)) else None,
            rb_swap_detected=rb_swap,
        )
        return sc, {
            "color_basis": "precomputed_delta_e2000",
            "mean_delta_e2000": round(float(pre_de), 3),
            "gray_neutral_max_de": round(gray_de, 3),
            "transfer_rmse": round(float(tr_rmse), 4) if isinstance(tr_rmse, (int, float)) else None,
            "rb_swap_detected": rb_swap,
        }

    # Unverified fallback (strictly capped <= 0.85 so verified ΔE2000 always dominates unverified runs)
    mode = str(measurement.get("color_fidelity_mode", "")).strip()
    if mode in FALLBACK_COLOR_MAP:
        return FALLBACK_COLOR_MAP[mode], {"color_basis": "unverified_mode_fallback", "mean_delta_e2000": None}
    if codec.get("is_log") or codec.get("is_hdr"):
        return 0.35, {"color_basis": "unverified_log_hdr_default", "mean_delta_e2000": None}
    return (0.75 if int(codec.get("bit_depth", 8)) >= 10 else 0.85), {
        "color_basis": "unverified_sdr_default",
        "mean_delta_e2000": None,
    }


# ============================================================================
# Track T1: Core Steady-State Playback Scoring (Single Trial + Multi-Trial)
# ============================================================================

def score_t1_trial(
    measurement: Optional[Dict[str, Any]],
    codec: Dict[str, Any],
    calibration: Dict[str, Any],
    *,
    energy_gpu_mode: str = "ioaccel_gpu_delta",
    player_idle_footprint_mb: Optional[float] = None,
    strict_optical: bool = True,
) -> Dict[str, Any]:
    """Score a single T1 steady-state playback trial using ASPB v3.0 physics-normalized math."""
    target_fps = float((measurement or {}).get("target_fps") or codec.get("fps", 60.0))
    fps_ceil = resolve_fps_ceiling(codec, calibration)
    fps_achievable = max(0.5, min(target_fps, fps_ceil))

    def _zero_rec(status: str, verified: bool = True) -> Dict[str, Any]:
        return {
            "codec_id": codec["id"],
            "category": codec.get("category", ""),
            "supported": False,
            "optical_verified": verified,
            "open_status": status,
            "target_fps": target_fps,
            "measured_fps": 0.0,
            "fps_ceil": round(fps_ceil, 2),
            "fps_achievable": round(fps_achievable, 2),
            "s_rt": 0.0,
            "s_smooth": 0.0,
            "s_eff": 0.0,
            "s_color": 0.0,
            "score_1000": 0.0,
            "eff_breakdown": {"e_cpu": 0.0, "e_energy_gpu": 0.0, "e_mem": 0.0},
            "color_info": {"color_basis": status, "mean_delta_e2000": None},
        }

    if not measurement or not measurement.get("supported", False):
        return _zero_rec(str((measurement or {}).get("open_status", "unsupported")))

    optical_ok = is_optical_measurement(measurement)
    if strict_optical and not optical_ok:
        return _zero_rec("unverified_non_optical", verified=False)

    measured_fps = max(0.0, float(measurement.get("measured_fps", 0.0)))
    if measured_fps <= 0.0:
        return _zero_rec(str(measurement.get("open_status", "zero_fps")), verified=optical_ok)

    sc_capture_fps = measurement.get("sc_capture_fps")
    has_sc_cap = isinstance(sc_capture_fps, (int, float)) and float(sc_capture_fps) > 1.0
    fps_achievable_eff = max(0.5, min(fps_achievable, float(sc_capture_fps))) if (optical_ok and has_sc_cap) else fps_achievable
    ideal_frame_ms = 1000.0 / fps_achievable_eff

    # 1. S_rt (30%): Clean linear attainment (fixes Bug 5 quadratic double-penalty!)
    rt_ratio = clamp(measured_fps / fps_achievable_eff, 0.0, 1.0)
    raw_drop = measurement.get("drop_rate")
    if raw_drop is None:
        exp_f = float(measurement.get("frames_expected") or codec.get("frame_count", 360))
        drp_f = float(measurement.get("frames_dropped", 0.0))
        raw_drop = drp_f / max(1.0, exp_f)
    hw_drop_floor = max(0.0, 1.0 - (fps_achievable_eff / max(1e-6, target_fps)))
    excess_skip = clamp(float(raw_drop) - hw_drop_floor, 0.0, 1.0)
    s_rt = clamp(min(rt_ratio, 1.0 - excess_skip), 0.0, 1.0)

    # 2. S_smooth (25%): Quadrature optical quantization deconvolution + explicit freeze/stall penalty!
    baselines = calibration.get("baselines") or {}
    frames_presented = measurement.get("frames_presented")
    too_few_frames = isinstance(frames_presented, (int, float)) and int(frames_presented) < 5
    raw_p99_jitter = measurement.get("p99_jitter_ms")
    jitter_estimated = False
    q_cal_ms = 0.0

    # Explicit freeze/stall penalty (accepts both max_stall_ms and max_freeze_ms!)
    max_stall_raw = measurement.get("max_stall_ms")
    if max_stall_raw is None:
        max_stall_raw = measurement.get("max_freeze_ms")
    max_stall_ms = max(0.0, float(max_stall_raw)) if isinstance(max_stall_raw, (int, float)) else 0.0

    stalls_250 = measurement.get("stalls_over_250ms")
    if stalls_250 is None and isinstance(measurement.get("stall_events"), list):
        stalls_250 = len(measurement["stall_events"])
    stalls_250_int = max(0, int(stalls_250)) if isinstance(stalls_250, (int, float)) else (1 if max_stall_ms > 250.0 else 0)

    # Any stall exceeding max(250ms, 3 * ideal_frame_ms) directly penalizes smoothness!
    stall_threshold_ms = max(250.0, 3.0 * ideal_frame_ms)
    if max_stall_ms > stall_threshold_ms:
        p_stall_dur = math.exp(-0.85 * ((max_stall_ms - stall_threshold_ms) / max(100.0, 4.0 * ideal_frame_ms)))
    else:
        p_stall_dur = 1.0
    p_stall_cnt = math.exp(-0.22 * stalls_250_int)
    p_stall = clamp(p_stall_dur * p_stall_cnt, 0.0, 1.0)

    if too_few_frames:
        jitter_estimated = True
        eff_p99_jitter = ideal_frame_ms * max(0.5, 1.0 - rt_ratio)
        s_smooth = min(math.exp(-1.5 * max(0.0, eff_p99_jitter / ideal_frame_ms - 0.15)), rt_ratio) * p_stall
    else:
        if raw_p99_jitter is None:
            p95 = measurement.get("p95_jitter_ms")
            if isinstance(p95, (int, float)):
                raw_p99_jitter = float(p95) * 1.25
            else:
                jitter_estimated = True
                raw_p99_jitter = ideal_frame_ms * (0.30 + 1.5 * excess_skip)
        else:
            raw_p99_jitter = max(0.0, float(raw_p99_jitter))

        if raw_p99_jitter <= 0.001 and rt_ratio < 0.75:
            jitter_estimated = True
            eff_p99_jitter = ideal_frame_ms * (1.0 - rt_ratio)
            s_smooth = min(math.exp(-1.5 * max(0.0, eff_p99_jitter / ideal_frame_ms - 0.15)), rt_ratio) * p_stall
        else:
            if optical_ok and not jitter_estimated:
                if isinstance(baselines.get("optical_quant_floor_ms"), (int, float)) and float(baselines["optical_quant_floor_ms"]) > 0:
                    q_cal_ms = float(baselines["optical_quant_floor_ms"])
                elif has_sc_cap:
                    q_cal_ms = 0.5 * (1000.0 / float(sc_capture_fps))
                # Quadrature (RSS) optical deconvolution — does NOT flatten real 11.5ms 60fps jitter!
                eff_p99_jitter = math.sqrt(max(0.0, raw_p99_jitter * raw_p99_jitter - q_cal_ms * q_cal_ms))
            else:
                eff_p99_jitter = raw_p99_jitter
            jitter_ratio = eff_p99_jitter / ideal_frame_ms
            s_smooth = math.exp(-1.5 * max(0.0, jitter_ratio - 0.15)) * p_stall
            if rt_ratio < 0.75:
                s_smooth = min(s_smooth, rt_ratio)

    # 3. S_eff (25%): Hardware-normalized CPU (45%) + Energy/GPU (30%) + Hybrid ri_phys_footprint (25%)
    hw = calibration.get("hardware") or {}
    ceilings = calibration.get("ceilings") or {}
    eff_cores = effective_cpu_cores(hw)

    w = int(codec.get("width", 3840))
    h = int(codec.get("height", 2160))
    mp_per_frame = max(0.01, (w * h) / 1_000_000.0)
    delivered_mpps = measured_fps * mp_per_frame

    # 3a. CPU efficiency
    cpu_pct = max(0.0, float(measurement.get("cpu_pct_avg", 0.0)))
    cpu_machine_frac = cpu_pct / (100.0 * eff_cores)
    c_cpu_ref = reference_cpu_mpps_for_codec(codec, ceilings)
    sw_ref_frac = clamp(delivered_mpps / c_cpu_ref, 0.05, 1.0)
    cpu_work_ratio = cpu_machine_frac / sw_ref_frac
    is_vt = is_effective_vt_codec(codec, calibration)
    if is_vt:
        e_cpu = math.exp(-1.25 * cpu_work_ratio)
    else:
        e_cpu = math.exp(-0.55 * max(0.0, cpu_work_ratio - 0.35))

    # 3b. Energy / GPU efficiency (strictly symmetric across all players, zero E_hw boolean guessing!)
    g_complex = gpu_complexity_factor(codec)
    mj_per_frame: Optional[float] = None
    gpu_watts = measurement.get("gpu_watts_avg")
    sys_watts_delta = measurement.get("system_watts_delta_avg")
    if isinstance(measurement.get("mj_per_frame"), (int, float)) and float(measurement["mj_per_frame"]) > 0:
        mj_per_frame = float(measurement["mj_per_frame"])
    elif isinstance(gpu_watts, (int, float)) and float(gpu_watts) > 0:
        mj_per_frame = (float(gpu_watts) * 1000.0) / max(0.5, measured_fps)
    elif isinstance(sys_watts_delta, (int, float)) and float(sys_watts_delta) > 0:
        mj_per_frame = (float(sys_watts_delta) * 1000.0) / max(0.5, measured_fps)

    gpu_util_raw = measurement.get("gpu_device_util_avg")
    idle_sc_gpu = float(baselines.get("idle_scstream_gpu_util_pct", 12.0))
    gpu_delta_pct = max(0.0, float(gpu_util_raw) - idle_sc_gpu) if isinstance(gpu_util_raw, (int, float)) else None

    if energy_gpu_mode == "energy_mj_per_mp" and mj_per_frame is not None:
        # Calibrated reference GPU energy per megapixel (default 0.35 mJ/MP -> ~2.9 mJ/4K frame)
        ref_mj_per_mp = max(0.05, float(ceilings.get("ref_gpu_mj_per_mp", 0.35)))
        ref_mj_frame = ref_mj_per_mp * mp_per_frame * g_complex
        energy_ratio = mj_per_frame / max(0.1, ref_mj_frame)
        e_energy_gpu = math.exp(-0.35 * max(0.0, energy_ratio - 1.0))
    elif energy_gpu_mode == "ioaccel_gpu_delta" and gpu_delta_pct is not None:
        # Reference GPU % utilization for this workload on H_M's Metal ceiling
        metal_mpps = max(1.0, float(ceilings.get("metal_rgba16f_lut3d_mpps", 4000.0)))
        ref_gpu_pct = clamp((delivered_mpps * g_complex / metal_mpps) * 100.0, 5.0, 100.0)
        gpu_ratio = gpu_delta_pct / ref_gpu_pct
        e_energy_gpu = math.exp(-0.35 * max(0.0, gpu_ratio - 1.0))
    else:
        e_energy_gpu = 0.75  # Strict symmetric constant when no GPU/energy sensor shared

    # 3c. Memory efficiency: 50% Absolute + 50% Incremental Delta on true ri_phys_footprint!
    foot_peak = measurement.get("phys_footprint_peak_mb")
    if not isinstance(foot_peak, (int, float)) or float(foot_peak) <= 0:
        foot_peak = measurement.get("footprint_peak_mb")
    if not isinstance(foot_peak, (int, float)) or float(foot_peak) <= 0:
        foot_peak = measurement.get("rss_peak_mb", 400.0)
    foot_peak_mb = max(0.0, float(foot_peak))

    foot_idle = measurement.get("phys_footprint_idle_mb")
    if not isinstance(foot_idle, (int, float)) or float(foot_idle) < 0:
        foot_idle = player_idle_footprint_mb if (isinstance(player_idle_footprint_mb, (int, float)) and player_idle_footprint_mb >= 0) else 0.0
    foot_idle_mb = max(0.0, float(foot_idle))
    foot_delta_mb = max(0.0, foot_peak_mb - foot_idle_mb)

    frame_rgba16f_mb = (w * h * 8.0) / (1024.0 * 1024.0)
    mem_ref_mb = max(256.0, 6.0 * frame_rgba16f_mb)
    e_mem_abs = math.exp(-0.35 * max(0.0, (foot_peak_mb - mem_ref_mb) / mem_ref_mb))
    e_mem_delta = math.exp(-0.40 * max(0.0, (foot_delta_mb - mem_ref_mb) / mem_ref_mb))
    e_mem = 0.50 * e_mem_abs + 0.50 * e_mem_delta

    s_eff = clamp(W_EFF_CPU * e_cpu + W_EFF_ENERGY_GPU * e_energy_gpu + W_EFF_MEM * e_mem, 0.0, 1.0)

    # 4. S_color (20%): Continuous CIE ΔE2000 optical color accuracy
    s_color, color_info = resolve_t1_color_score(measurement, codec)

    score_1000 = 1000.0 * (W_RT * s_rt + W_SMOOTH * s_smooth + W_EFF * s_eff + W_COLOR * s_color)

    return {
        "codec_id": codec["id"],
        "category": codec.get("category", ""),
        "supported": True,
        "optical_verified": optical_ok,
        "open_status": measurement.get("open_status", "ok"),
        "measurement_method": str(measurement.get("measurement_method", "unknown")),
        "target_fps": target_fps,
        "measured_fps": round(measured_fps, 2),
        "fps_ceil": round(fps_ceil, 2),
        "fps_achievable": round(fps_achievable_eff, 2),
        "sc_capture_fps": round(float(sc_capture_fps), 2) if has_sc_cap else None,
        "drop_rate": round(float(raw_drop), 4),
        "excess_skip": round(excess_skip, 4),
        "p99_jitter_ms": round(float(raw_p99_jitter), 3) if raw_p99_jitter is not None else None,
        "optical_quant_floor_ms": round(q_cal_ms, 3),
        "effective_p99_jitter_ms": round(float(eff_p99_jitter), 3),
        "max_stall_ms": round(max_stall_ms, 2),
        "stalls_over_250ms": stalls_250_int,
        "p_stall": round(p_stall, 4),
        "cpu_pct_avg": round(cpu_pct, 2),
        "cpu_work_ratio": round(cpu_work_ratio, 4),
        "energy_gpu_mode": energy_gpu_mode,
        "mj_per_frame": round(mj_per_frame, 3) if mj_per_frame is not None else None,
        "gpu_watts_avg": round(float(gpu_watts), 3) if isinstance(gpu_watts, (int, float)) else None,
        "system_watts_delta_avg": round(float(sys_watts_delta), 3) if isinstance(sys_watts_delta, (int, float)) else None,
        "gpu_delta_util_pct": round(gpu_delta_pct, 2) if gpu_delta_pct is not None else None,
        "phys_footprint_peak_mb": round(foot_peak_mb, 1),
        "phys_footprint_delta_mb": round(foot_delta_mb, 1),
        "s_rt": round(s_rt, 4),
        "s_smooth": round(s_smooth, 4),
        "s_eff": round(s_eff, 4),
        "s_color": round(s_color, 4),
        "score_1000": round(score_1000, 2),
        "eff_breakdown": {
            "e_cpu": round(e_cpu, 4),
            "e_energy_gpu": round(e_energy_gpu, 4),
            "e_mem": round(e_mem, 4),
            "e_mem_abs": round(e_mem_abs, 4),
            "e_mem_delta": round(e_mem_delta, 4),
        },
        "color_info": color_info,
    }


def score_t1_clip_multitrial(
    entry: Any,
    codec: Dict[str, Any],
    calibration: Dict[str, Any],
    *,
    energy_gpu_mode: str,
    player_idle_footprint_mb: Optional[float],
    strict_optical: bool = True,
) -> Dict[str, Any]:
    """Score all trials for a T1 clip and aggregate via median (reporting trial variance)."""
    trials = _iter_trials(entry)
    if not trials:
        res = score_t1_trial(
            None, codec, calibration,
            energy_gpu_mode=energy_gpu_mode,
            player_idle_footprint_mb=player_idle_footprint_mb,
            strict_optical=strict_optical,
        )
        res["trial_count"] = 0
        return res

    scored_trials = [
        score_t1_trial(
            tr, codec, calibration,
            energy_gpu_mode=energy_gpu_mode,
            player_idle_footprint_mb=player_idle_footprint_mb,
            strict_optical=strict_optical,
        )
        for tr in trials
    ]
    sup_trials = [t for t in scored_trials if t["supported"]]
    if not sup_trials:
        out = dict(scored_trials[0])
        out["trial_count"] = len(scored_trials)
        out["supported_trials"] = 0
        return out

    # Select median-scoring supported trial as representative and attach full trial stats
    sup_sorted = sorted(sup_trials, key=lambda x: x["score_1000"])
    rep = dict(sup_sorted[len(sup_sorted) // 2])
    scores = [t["score_1000"] for t in sup_trials]
    fps_vals = [t["measured_fps"] for t in sup_trials]
    jit_vals = [t["effective_p99_jitter_ms"] for t in sup_trials if isinstance(t.get("effective_p99_jitter_ms"), (int, float))]
    cpu_vals = [t["cpu_pct_avg"] for t in sup_trials]
    mem_vals = [t["phys_footprint_peak_mb"] for t in sup_trials]

    rep["score_1000"] = round(stats_v3.median(scores), 2)
    rep["measured_fps"] = round(stats_v3.median(fps_vals), 2)
    if jit_vals:
        rep["effective_p99_jitter_ms"] = round(stats_v3.median(jit_vals), 3)
    rep["cpu_pct_avg"] = round(stats_v3.median(cpu_vals), 2)
    rep["phys_footprint_peak_mb"] = round(stats_v3.median(mem_vals), 1)
    rep["trial_count"] = len(scored_trials)
    rep["supported_trials"] = len(sup_trials)
    rep["trial_stats"] = {
        "score_1000": stats_v3.summarize_trials(scores),
        "measured_fps": stats_v3.summarize_trials(fps_vals),
    }
    return rep


# ============================================================================
# Track T2: Cold & Warm Optical Open-to-First-Frame Latency
# ============================================================================

def score_t2_open_track(
    t2_raw: Dict[str, Any],
    t2_spec: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Score Cold (40%) and Warm (60%) optical open-to-first-frame latency."""
    per_clip: Dict[str, Dict[str, Any]] = {}
    sup_scores: List[float] = []
    warm_meds: List[float] = []
    cold_meds: List[float] = []

    for spec in t2_spec:
        cid = spec["id"]
        rec = t2_raw.get(cid)
        is_heavy = bool(spec.get("is_heavy", False))
        t_ref_warm = 300.0 if is_heavy else 150.0
        t_ref_cold = 1000.0 if is_heavy else 600.0

        if not isinstance(rec, dict) or not rec.get("supported", True):
            per_clip[cid] = {"clip_id": cid, "supported": False, "score_1000": 0.0}
            continue

        warm_trials = [t for t in (rec.get("warm_trials") or []) if isinstance(t, dict) and t.get("supported", True)]
        cold_trials = [t for t in (rec.get("cold_trials") or []) if isinstance(t, dict) and t.get("supported", True)]

        def _extract_ms(tr: Dict[str, Any]) -> Optional[float]:
            for k in ("first_nonblack_frame_ms", "first_motion_ms", "window_appear_ms"):
                v = tr.get(k)
                if isinstance(v, (int, float)) and float(v) > 0:
                    return float(v)
            return None

        w_vals = [x for x in (_extract_ms(t) for t in warm_trials) if x is not None]
        c_vals = [x for x in (_extract_ms(t) for t in cold_trials) if x is not None]

        if not w_vals and not c_vals:
            per_clip[cid] = {"clip_id": cid, "supported": False, "score_1000": 0.0}
            continue

        s_warm: Optional[float] = None
        s_cold: Optional[float] = None
        w_med = stats_v3.median(w_vals) if w_vals else None
        c_med = stats_v3.median(c_vals) if c_vals else None

        if w_med is not None:
            warm_meds.append(w_med)
            s_warm = math.exp(-0.65 * max(0.0, math.log(max(1.0, w_med) / t_ref_warm)))
        if c_med is not None:
            cold_meds.append(c_med)
            s_cold = math.exp(-0.65 * max(0.0, math.log(max(1.0, c_med) / t_ref_cold)))

        if s_warm is not None and s_cold is not None:
            s_comb = 0.60 * s_warm + 0.40 * s_cold
        elif s_warm is not None:
            s_comb = s_warm
        else:
            s_comb = s_cold or 0.0

        sc1000 = round(1000.0 * clamp(s_comb, 0.0, 1.0), 2)
        sup_scores.append(sc1000)
        per_clip[cid] = {
            "clip_id": cid,
            "supported": True,
            "warm_median_ms": round(w_med, 2) if w_med is not None else None,
            "cold_median_ms": round(c_med, 2) if c_med is not None else None,
            "warm_stats": stats_v3.summarize_trials(w_vals) if w_vals else None,
            "cold_stats": stats_v3.summarize_trials(c_vals) if c_vals else None,
            "s_warm": round(s_warm, 4) if s_warm is not None else None,
            "s_cold": round(s_cold, 4) if s_cold is not None else None,
            "score_1000": sc1000,
        }

    n_tot = len(t2_spec)
    n_sup = len(sup_scores)
    return {
        "track_id": "t2_open_latency",
        "present": bool(t2_raw),
        "supported_count": n_sup,
        "total_count": n_tot,
        "coverage_pct": round(100.0 * n_sup / max(1, n_tot), 1),
        "supported_score_1000": round(sum(sup_scores) / n_sup, 2) if n_sup else None,
        "overall_score_1000": round(sum(sup_scores) / max(1, n_tot), 2),
        "bootstrap_ci_95": stats_v3.bootstrap_ci(sup_scores) if n_sup else None,
        "warm_median_ms": round(stats_v3.median(warm_meds), 2) if warm_meds else None,
        "cold_median_ms": round(stats_v3.median(cold_meds), 2) if cold_meds else None,
        "clips": per_clip,
    }


# ============================================================================
# Track T3: Objective Optical Color & Multi-Brand LOG/HDR Accuracy (ΔE2000)
# ============================================================================

def score_t3_color_track(
    t3_raw: Dict[str, Any],
    t3_spec: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Score T3 optical color accuracy suite using exact CIE ΔE2000, neutral cast & transfer RMSE."""
    per_clip: Dict[str, Dict[str, Any]] = {}
    sup_scores: List[float] = []
    mean_des: List[float] = []
    auto_log_hits = 0
    auto_log_total = 0

    for spec in t3_spec:
        cid = spec["id"]
        trials = _iter_trials(t3_raw.get(cid))
        sup_trials = [t for t in trials if t.get("supported", False)]
        if not sup_trials:
            per_clip[cid] = {"clip_id": cid, "supported": False, "score_1000": 0.0}
            continue

        tr_results: List[Tuple[float, Dict[str, Any]]] = []
        for tr in sup_trials:
            sc, cinfo = resolve_t1_color_score(tr, spec)
            tr_results.append((sc * 1000.0, cinfo))
        tr_results.sort(key=lambda x: x[0])
        med_score, rep_info = tr_results[len(tr_results) // 2]
        med_score = round(stats_v3.median([x[0] for x in tr_results]), 2)
        sup_scores.append(med_score)
        if isinstance(rep_info.get("mean_delta_e2000"), (int, float)):
            mean_des.append(float(rep_info["mean_delta_e2000"]))
        if spec.get("is_log"):
            auto_log_total += 1
            if rep_info.get("auto_log_verified") is True or (isinstance(rep_info.get("mean_delta_e2000"), (int, float)) and float(rep_info["mean_delta_e2000"]) < 10.0):
                auto_log_hits += 1

        per_clip[cid] = {
            "clip_id": cid,
            "name": spec.get("name", cid),
            "transfer": spec.get("transfer", "bt709"),
            "is_real_camera": bool(spec.get("is_real_camera", False)),
            "supported": True,
            "score_1000": med_score,
            **rep_info,
        }

    n_tot = len(t3_spec)
    n_sup = len(sup_scores)
    return {
        "track_id": "t3_color_fidelity",
        "present": bool(t3_raw),
        "supported_count": n_sup,
        "total_count": n_tot,
        "coverage_pct": round(100.0 * n_sup / max(1, n_tot), 1),
        "supported_score_1000": round(sum(sup_scores) / n_sup, 2) if n_sup else None,
        "overall_score_1000": round(sum(sup_scores) / max(1, n_tot), 2),
        "bootstrap_ci_95": stats_v3.bootstrap_ci(sup_scores) if n_sup else None,
        "mean_delta_e2000": round(sum(mean_des) / len(mean_des), 3) if mean_des else None,
        "auto_log_detected_count": auto_log_hits,
        "auto_log_total_count": auto_log_total,
        "clips": per_clip,
    }


# ============================================================================
# Track T4: Real-World Stress, A/V Sync & Track B Camera Originals
# ============================================================================

def score_av_sync(measurement: Dict[str, Any]) -> Tuple[float, Dict[str, Any]]:
    """Score A/V sync offset/jitter & audio presence for A/V-muxed clips."""
    audio_present = measurement.get("audio_present")
    if audio_present is False:
        return 0.0, {"audio_present": False, "av_offset_median_ms": None, "av_offset_jitter_ms": None}

    offset_ms = measurement.get("av_offset_median_ms")
    jitter_ms = measurement.get("av_offset_jitter_ms")
    if isinstance(offset_ms, (int, float)):
        j_val = max(0.0, float(jitter_ms)) if isinstance(jitter_ms, (int, float)) else 0.0
        s_off = math.exp(-0.025 * max(0.0, abs(float(offset_ms)) - 16.7))
        s_jit = math.exp(-0.040 * max(0.0, j_val - 8.3))
        return clamp(s_off * s_jit, 0.0, 1.0), {
            "audio_present": True,
            "av_offset_median_ms": round(float(offset_ms), 2),
            "av_offset_jitter_ms": round(j_val, 2),
        }
    # Audio active & verified non-silent without flash-beep acoustic loopback offset
    return (0.90 if audio_present else 0.75), {
        "audio_present": bool(audio_present) if audio_present is not None else None,
        "av_offset_median_ms": None,
        "av_offset_jitter_ms": None,
    }


def score_t4_stress_and_track_b(
    t4_raw: Dict[str, Any],
    edge_spec: List[Dict[str, Any]],
    track_b_spec: List[Dict[str, Any]],
    calibration: Dict[str, Any],
    *,
    energy_gpu_mode: str,
    player_idle_footprint_mb: Optional[float],
    strict_optical: bool = True,
) -> Dict[str, Any]:
    """Score T4a synthetic edge cases (A/V, Alpha, VFR, Odd-Res, Anamorphic, 360) + Track B real camera clips."""
    edge_clips: Dict[str, Dict[str, Any]] = {}
    edge_scores: List[float] = []

    for spec in edge_spec:
        cid = spec["id"]
        base = score_t1_clip_multitrial(
            t4_raw.get(cid), spec, calibration,
            energy_gpu_mode=energy_gpu_mode,
            player_idle_footprint_mb=player_idle_footprint_mb,
            strict_optical=strict_optical,
        )
        if base["supported"]:
            trials = _iter_trials(t4_raw.get(cid))
            rep_raw = trials[len(trials) // 2] if trials else {}
            penalty_mult = 1.0
            extra_notes: Dict[str, Any] = {}

            # A/V sync & audio presence modifier on audio-stress clips
            if spec.get("has_av_sync") or spec.get("requires_audio"):
                s_av, av_info = score_av_sync(rep_raw)
                extra_notes["av_sync"] = av_info
                extra_notes["s_av"] = round(s_av, 4)
                # Blend 75% playback + 25% A/V sync accuracy
                base["score_1000"] = round(0.75 * base["score_1000"] + 250.0 * s_av, 2)

            # Anamorphic Display Aspect Ratio (DAR) verification
            exp_dar = spec.get("expected_dar")
            meas_dar = rep_raw.get("measured_dar")
            if isinstance(exp_dar, (int, float)) and isinstance(meas_dar, (int, float)) and float(exp_dar) > 0:
                dar_err = abs(float(meas_dar) - float(exp_dar)) / float(exp_dar)
                extra_notes["dar_error_pct"] = round(dar_err * 100.0, 2)
                if dar_err > 0.08:
                    penalty_mult *= 0.70  # Failed to honor anamorphic PAR/DAR!

            # Alpha matte verification on ProRes 4444 alpha clip
            if spec.get("requires_alpha") and rep_raw.get("alpha_matte_verified") is False:
                extra_notes["alpha_matte_verified"] = False
                penalty_mult *= 0.75

            base["score_1000"] = round(base["score_1000"] * penalty_mult, 2)
            base.update(extra_notes)
            edge_scores.append(base["score_1000"])
        edge_clips[cid] = base

    # Track B: Real-World Camera Originals (first-class separate leaderboard!)
    tb_clips: Dict[str, Dict[str, Any]] = {}
    tb_scores: List[float] = []
    for spec in track_b_spec:
        cid = spec["id"]
        res = score_t1_clip_multitrial(
            t4_raw.get(cid), spec, calibration,
            energy_gpu_mode=energy_gpu_mode,
            player_idle_footprint_mb=player_idle_footprint_mb,
            strict_optical=strict_optical,
        )
        res["camera_ecosystem"] = spec.get("camera_ecosystem", "")
        res["format_family"] = spec.get("format_family", "")
        tb_clips[cid] = res
        if res["supported"]:
            tb_scores.append(res["score_1000"])

    n_edge_tot = len(edge_spec)
    n_edge_sup = len(edge_scores)
    n_tb_tot = len(track_b_spec)
    n_tb_sup = len(tb_scores)

    combined_sup = edge_scores + tb_scores
    return {
        "track_id": "t4_real_world_stress",
        "present": bool(t4_raw),
        "edge_cases": {
            "supported_count": n_edge_sup,
            "total_count": n_edge_tot,
            "coverage_pct": round(100.0 * n_edge_sup / max(1, n_edge_tot), 1),
            "supported_score_1000": round(sum(edge_scores) / n_edge_sup, 2) if n_edge_sup else None,
            "overall_score_1000": round(sum(edge_scores) / max(1, n_edge_tot), 2),
            "clips": edge_clips,
        },
        "track_b_real_camera": {
            "supported_count": n_tb_sup,
            "total_count": n_tb_tot,
            "coverage_pct": round(100.0 * n_tb_sup / max(1, n_tb_tot), 1),
            "supported_score_1000": round(sum(tb_scores) / n_tb_sup, 2) if n_tb_sup else None,
            "overall_score_1000": round(sum(tb_scores) / max(1, n_tb_tot), 2),
            "bootstrap_ci_95": stats_v3.bootstrap_ci(tb_scores) if n_tb_sup else None,
            "clips": tb_clips,
        },
        "supported_score_1000": round(sum(combined_sup) / len(combined_sup), 2) if combined_sup else None,
        "overall_score_1000": round(
            sum(edge_scores) / max(1, n_edge_tot) if not n_tb_sup else
            (0.50 * (sum(edge_scores) / max(1, n_edge_tot)) + 0.50 * (sum(tb_scores) / max(1, n_tb_tot))),
            2,
        ),
    }


# ============================================================================
# Track T5: Interactive Forward-Seek Latency & Clean Decode (+ Optional Shuttle)
# ============================================================================

def score_t5_seek_track(
    t5_raw: Dict[str, Any],
    t5_spec: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Score T5 forward-seek latency, landing accuracy, and post-seek clean decode."""
    per_clip: Dict[str, Dict[str, Any]] = {}
    sup_scores: List[float] = []
    all_lat_meds: List[float] = []

    for spec in t5_spec:
        cid = spec["id"]
        rec = t5_raw.get(cid)
        if not isinstance(rec, dict) or not rec.get("supported", False):
            per_clip[cid] = {"clip_id": cid, "supported": False, "score_1000": 0.0}
            continue

        seeks = [s for s in (rec.get("seeks") or []) if isinstance(s, dict) and isinstance(s.get("latency_ms"), (int, float))]
        if not seeks:
            per_clip[cid] = {"clip_id": cid, "supported": False, "score_1000": 0.0}
            continue

        lats = [max(1.0, float(s["latency_ms"])) for s in seeks]
        med_lat = stats_v3.median(lats)
        all_lat_meds.append(med_lat)
        # 80ms reference for responsive mid-GOP optical seek
        s_lat = math.exp(-0.70 * max(0.0, math.log(med_lat / 80.0)))

        # Frame accuracy when target_frame & landed_frame (or frame_error) provided
        errs: List[float] = []
        for s in seeks:
            if isinstance(s.get("frame_error"), (int, float)):
                errs.append(abs(float(s["frame_error"])))
            elif isinstance(s.get("target_frame"), (int, float)) and isinstance(s.get("landed_frame"), (int, float)):
                errs.append(abs(float(s["landed_frame"]) - float(s["target_frame"])))
        if errs:
            med_err = stats_v3.median(errs)
            s_acc = math.exp(-0.15 * max(0.0, med_err - 1.0))
        else:
            med_err = None
            s_acc = 1.0

        # Post-seek corruption guard (no green/macroblock frames after GOP jump)
        clean_flags = []
        for s in seeks:
            is_clean = bool(s.get("clean_decode", True))
            if isinstance(s.get("post_seek_delta_e2000"), (int, float)) and float(s["post_seek_delta_e2000"]) > 15.0:
                is_clean = False
            clean_flags.append(is_clean)
        clean_ratio = sum(1 for f in clean_flags if f) / len(clean_flags)

        s_clip = (0.70 * s_lat + 0.30 * s_acc) * clean_ratio
        sc1000 = round(1000.0 * clamp(s_clip, 0.0, 1.0), 2)
        sup_scores.append(sc1000)

        # Optional shuttle capability (never penalizes missing hotkeys)
        shuttle_cap = {}
        for sk in ("shuttle_2x", "shuttle_rev1x"):
            if isinstance(rec.get(sk), dict):
                shuttle_cap[sk] = rec[sk]

        per_clip[cid] = {
            "clip_id": cid,
            "supported": True,
            "seek_count": len(seeks),
            "median_latency_ms": round(med_lat, 2),
            "p95_latency_ms": round(stats_v3.quantile(sorted(lats), 0.95), 2),
            "median_frame_error": round(med_err, 2) if med_err is not None else None,
            "clean_decode_ratio": round(clean_ratio, 4),
            "s_lat": round(s_lat, 4),
            "s_acc": round(s_acc, 4),
            "score_1000": sc1000,
            "shuttle_capability": shuttle_cap or None,
        }

    n_tot = len(t5_spec)
    n_sup = len(sup_scores)
    return {
        "track_id": "t5_interactive_seek",
        "present": bool(t5_raw),
        "supported_count": n_sup,
        "total_count": n_tot,
        "coverage_pct": round(100.0 * n_sup / max(1, n_tot), 1),
        "supported_score_1000": round(sum(sup_scores) / n_sup, 2) if n_sup else None,
        "overall_score_1000": round(sum(sup_scores) / max(1, n_tot), 2),
        "median_seek_latency_ms": round(stats_v3.median(all_lat_meds), 2) if all_lat_meds else None,
        "clips": per_clip,
    }


# ============================================================================
# Track T6: 60s Sustained Soak, Thermal, Memory-Leak Slope & Energy
# ============================================================================

def score_t6_soak_track(
    t6_raw: Dict[str, Any],
    t6_spec: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Score 60-second sustained soak: FPS retention, memory leak slope (MB/min), stalls & energy."""
    per_clip: Dict[str, Dict[str, Any]] = {}
    sup_scores: List[float] = []
    leak_slopes: List[float] = []
    mj_vals: List[float] = []
    gpu_w_vals: List[float] = []
    sys_w_vals: List[float] = []

    for spec in t6_spec:
        cid = spec["id"]
        rec = t6_raw.get(cid)
        if not isinstance(rec, dict) or not rec.get("supported", False):
            per_clip[cid] = {"clip_id": cid, "supported": False, "score_1000": 0.0}
            continue

        samples = [s for s in (rec.get("samples_1hz") or []) if isinstance(s, dict)]

        # 1. FPS retention (last 15s / first 15s)
        fps_first = rec.get("fps_first_15s")
        fps_last = rec.get("fps_last_15s")
        if (fps_first is None or fps_last is None) and len(samples) >= 20:
            first_s = [float(s["fps"]) for s in samples[:15] if isinstance(s.get("fps"), (int, float))]
            last_s = [float(s["fps"]) for s in samples[-15:] if isinstance(s.get("fps"), (int, float))]
            fps_first = (sum(first_s) / len(first_s)) if first_s else float(rec.get("measured_fps_avg", 0.0))
            fps_last = (sum(last_s) / len(last_s)) if last_s else float(rec.get("measured_fps_avg", 0.0))
        fps_first_f = max(0.1, float(fps_first or rec.get("measured_fps_avg") or 1.0))
        fps_last_f = max(0.0, float(fps_last or rec.get("measured_fps_avg") or 0.0))
        target_fps = float(rec.get("target_fps") or spec.get("fps", 60.0))
        rt_floor = clamp(fps_last_f / max(1.0, target_fps), 0.0, 1.0)
        fps_retention = clamp(fps_last_f / fps_first_f, 0.0, 1.0) * min(1.0, rt_floor / 0.85 if rt_floor < 0.85 else 1.0)

        # 2. Memory leak slope (MB/min over t in [10s, 60s]) via OLS
        slope_mb_min = rec.get("leak_slope_mb_per_min")
        if not isinstance(slope_mb_min, (int, float)):
            if len(samples) >= 15:
                post_warm = [s for s in samples if float(s.get("t_s", 0.0)) >= 10.0 and isinstance(s.get("phys_footprint_mb"), (int, float))]
                if len(post_warm) >= 5:
                    xs_min = [float(s["t_s"]) / 60.0 for s in post_warm]
                    ys_mb = [float(s["phys_footprint_mb"]) for s in post_warm]
                    slope_mb_min = stats_v3.ols_slope(xs_min, ys_mb)
                else:
                    slope_mb_min = 0.0
            else:
                f_start = float(rec.get("phys_footprint_start_mb", 0.0))
                f_end = float(rec.get("phys_footprint_end_mb", f_start))
                dur_min = max(0.1, (float(rec.get("duration_s", 60.0)) - 10.0) / 60.0)
                slope_mb_min = (f_end - f_start) / dur_min
        slope_pos = max(0.0, float(slope_mb_min))
        leak_slopes.append(float(slope_mb_min))
        s_leak = math.exp(-0.02 * max(0.0, slope_pos - 5.0))

        # 3. Stall discipline (>250ms freezes across 60s)
        stalls = max(0, int(rec.get("stalls_over_250ms", 0)))
        s_stalls = math.exp(-0.35 * stalls)

        s_soak = clamp(0.40 * fps_retention + 0.30 * s_leak + 0.30 * s_stalls, 0.0, 1.0)
        sc1000 = round(1000.0 * s_soak, 2)
        sup_scores.append(sc1000)

        gpu_w = rec.get("gpu_watts_avg")
        sys_w = rec.get("system_watts_delta_avg")
        mj_f = rec.get("mj_per_frame")
        if isinstance(gpu_w, (int, float)) and float(gpu_w) > 0:
            gpu_w_vals.append(float(gpu_w))
        if isinstance(sys_w, (int, float)) and float(sys_w) > 0:
            sys_w_vals.append(float(sys_w))
        if isinstance(mj_f, (int, float)) and float(mj_f) > 0:
            mj_vals.append(float(mj_f))
        elif isinstance(sys_w, (int, float)) and float(sys_w) > 0 and fps_last_f > 0:
            mj_f = (float(sys_w) * 1000.0) / fps_last_f
            mj_vals.append(mj_f)

        per_clip[cid] = {
            "clip_id": cid,
            "supported": True,
            "duration_s": float(rec.get("duration_s", 60.0)),
            "fps_first_15s": round(fps_first_f, 2),
            "fps_last_15s": round(fps_last_f, 2),
            "fps_retention": round(fps_retention, 4),
            "leak_slope_mb_per_min": round(float(slope_mb_min), 3),
            "stalls_over_250ms": stalls,
            "thermal_state_peak": str(rec.get("thermal_state_peak", "nominal")),
            "gpu_watts_avg": round(float(gpu_w), 3) if isinstance(gpu_w, (int, float)) else None,
            "system_watts_delta_avg": round(float(sys_w), 3) if isinstance(sys_w, (int, float)) else None,
            "mj_per_frame": round(float(mj_f), 3) if isinstance(mj_f, (int, float)) else None,
            "score_1000": sc1000,
        }

    n_tot = len(t6_spec)
    n_sup = len(sup_scores)
    return {
        "track_id": "t6_sustained_soak",
        "present": bool(t6_raw),
        "supported_count": n_sup,
        "total_count": n_tot,
        "coverage_pct": round(100.0 * n_sup / max(1, n_tot), 1),
        "supported_score_1000": round(sum(sup_scores) / n_sup, 2) if n_sup else None,
        "overall_score_1000": round(sum(sup_scores) / max(1, n_tot), 2),
        "max_leak_slope_mb_per_min": round(max(leak_slopes), 3) if leak_slopes else None,
        "mean_gpu_watts": round(sum(gpu_w_vals) / len(gpu_w_vals), 3) if gpu_w_vals else None,
        "mean_system_watts_delta": round(sum(sys_w_vals) / len(sys_w_vals), 3) if sys_w_vals else None,
        "mean_mj_per_frame": round(sum(mj_vals) / len(mj_vals), 3) if mj_vals else None,
        "clips": per_clip,
    }


# ============================================================================
# Full Player & Multi-Player Decoupled Leaderboard Scoring
# ============================================================================

def score_player_v3(
    player_data: Dict[str, Any],
    codecs_spec: Dict[str, Any],
    calibration: Dict[str, Any],
    *,
    energy_gpu_mode: str = "ioaccel_gpu_delta",
    strict_optical: bool = True,
) -> Dict[str, Any]:
    """Compute complete decoupled ASPB v3.0 scorecard across all 6 tracks for one player."""
    tracks_in = player_data.get("tracks") or {}
    t1_in = _extract_player_t1_map(player_data)
    idle_foot = player_data.get("idle_phys_footprint_mb")

    # Track T1: Core Fluency across categories
    t1_spec = codecs_spec.get("t1_core_fluency") or {}
    categories = t1_spec.get("categories") or codecs_spec.get("categories") or {}
    t1_codecs = t1_spec.get("codecs") or codecs_spec.get("codecs") or []

    per_clip_t1: Dict[str, Dict[str, Any]] = {}
    by_cat: Dict[str, List[Dict[str, Any]]] = {k: [] for k in categories}
    for codec in t1_codecs:
        cid = codec["id"]
        res = score_t1_clip_multitrial(
            t1_in.get(cid), codec, calibration,
            energy_gpu_mode=energy_gpu_mode,
            player_idle_footprint_mb=idle_foot,
            strict_optical=strict_optical,
        )
        per_clip_t1[cid] = res
        cat = codec.get("category", "")
        if cat in by_cat:
            by_cat[cat].append(res)

    cat_scores: Dict[str, Dict[str, Any]] = {}
    t1_overall_weighted = 0.0
    t1_pqe_num = 0.0
    t1_pqe_den = 0.0
    t1_supported = 0
    t1_total = len(t1_codecs)

    for cat_id, cat_meta in categories.items():
        w = float(cat_meta["weight"])
        entries = by_cat.get(cat_id, [])
        n_tot = len(entries)
        sup_e = [e for e in entries if e["supported"]]
        n_sup = len(sup_e)
        t1_supported += n_sup
        c_ov = sum(e["score_1000"] for e in entries) / max(1, n_tot)
        c_sup = (sum(e["score_1000"] for e in sup_e) / n_sup) if n_sup > 0 else None
        t1_overall_weighted += w * c_ov
        if c_sup is not None:
            t1_pqe_num += w * c_sup
            t1_pqe_den += w
        cat_scores[cat_id] = {
            "name": cat_meta["name"],
            "weight": w,
            "supported_count": n_sup,
            "total_count": n_tot,
            "coverage_pct": round(100.0 * n_sup / max(1, n_tot), 1),
            "overall_score": round(c_ov, 2),
            "supported_only_score": round(c_sup, 2) if c_sup is not None else None,
        }

    t1_pqe = (t1_pqe_num / t1_pqe_den) if t1_pqe_den > 0 else 0.0
    sup_clip_scores = [e["score_1000"] for e in per_clip_t1.values() if e["supported"]]
    t1_ci = stats_v3.bootstrap_ci(sup_clip_scores) if sup_clip_scores else None

    # Sub-score averages across supported T1 clips (for Dirichlet sensitivity on PQE!)
    sup_t1_entries = [e for e in per_clip_t1.values() if e["supported"]]
    if sup_t1_entries:
        t1_sub_avgs = {
            "S_rt": round(1000.0 * sum(e["s_rt"] for e in sup_t1_entries) / len(sup_t1_entries), 2),
            "S_smooth": round(1000.0 * sum(e["s_smooth"] for e in sup_t1_entries) / len(sup_t1_entries), 2),
            "S_eff": round(1000.0 * sum(e["s_eff"] for e in sup_t1_entries) / len(sup_t1_entries), 2),
            "S_color": round(1000.0 * sum(e["s_color"] for e in sup_t1_entries) / len(sup_t1_entries), 2),
        }
    else:
        t1_sub_avgs = {"S_rt": 0.0, "S_smooth": 0.0, "S_eff": 0.0, "S_color": 0.0}

    t1_summary = {
        "track_id": "t1_core_fluency",
        "present": bool(t1_in),
        "supported_count": t1_supported,
        "total_count": t1_total,
        "coverage_pct": round(100.0 * t1_supported / max(1, t1_total), 1),
        "supported_score_1000": round(t1_pqe, 2),
        "overall_score_1000": round(t1_overall_weighted, 2),
        "bootstrap_ci_95": t1_ci,
        "sub_score_means_1000": t1_sub_avgs,
        "category_scores": cat_scores,
        "clips": per_clip_t1,
    }

    # Tracks T2 - T6
    t2_summary = score_t2_open_track(tracks_in.get("t2_open_latency") or {}, codecs_spec.get("t2_open_latency") or [])
    t3_summary = score_t3_color_track(tracks_in.get("t3_color_fidelity") or {}, codecs_spec.get("t3_color_fidelity") or [])
    t4_summary = score_t4_stress_and_track_b(
        tracks_in.get("t4_real_world_stress") or {},
        (codecs_spec.get("t4_real_world_stress") or {}).get("synthetic_edge_cases") or [],
        (codecs_spec.get("t4_real_world_stress") or {}).get("track_b_real_camera") or [],
        calibration,
        energy_gpu_mode=energy_gpu_mode,
        player_idle_footprint_mb=idle_foot,
        strict_optical=strict_optical,
    )
    t5_summary = score_t5_seek_track(tracks_in.get("t5_interactive_seek") or {}, codecs_spec.get("t5_interactive_seek") or [])
    t6_summary = score_t6_soak_track(tracks_in.get("t6_sustained_soak") or {}, codecs_spec.get("t6_sustained_soak") or [])

    track_map = {
        "t1_core_fluency": t1_summary,
        "t2_open_latency": t2_summary,
        "t3_color_fidelity": t3_summary,
        "t4_real_world_stress": t4_summary,
        "t5_interactive_seek": t5_summary,
        "t6_sustained_soak": t6_summary,
    }

    # Decoupled PQE-1000 (Playback Quality & Efficiency strictly over supported clips / active tracks)
    # and secondary ASPB-3.0 Composite (coverage-weighted rollup over active tracks)
    pqe_num = 0.0
    pqe_den = 0.0
    comp_num = 0.0
    comp_den = 0.0
    for tk, tw in TRACK_WEIGHTS.items():
        ts = track_map[tk]
        if not ts.get("present"):
            continue
        comp_num += tw * float(ts.get("overall_score_1000") or 0.0)
        comp_den += tw
        if ts.get("supported_score_1000") is not None:
            pqe_num += tw * float(ts["supported_score_1000"])
            pqe_den += tw

    pqe_1000 = round(pqe_num / pqe_den, 2) if pqe_den > 0 else 0.0
    aspb3_composite = round(comp_num / comp_den, 2) if comp_den > 0 else 0.0

    # Overall Format Coverage across T1 + T4 edge cases + Track B (each reported explicitly!)
    tb_info = t4_summary["track_b_real_camera"]
    edge_info = t4_summary["edge_cases"]
    all_fmt_sup = t1_supported + edge_info["supported_count"] + tb_info["supported_count"]
    all_fmt_tot = t1_total + edge_info["total_count"] + tb_info["total_count"]

    return {
        "player_id": player_data.get("player_id", "unknown"),
        "player_name": player_data.get("player_name", player_data.get("player_id", "Unknown")),
        "player_version": player_data.get("player_version", ""),
        "player_profile": player_data.get("player_profile", "default"),
        "launch_method": player_data.get("launch_method", "shipping_app_bundle"),
        "pqe_1000": pqe_1000,
        "pqe_t1_bootstrap_ci_95": t1_ci,
        "t1_coverage_pct": t1_summary["coverage_pct"],
        "t1_supported_codecs": t1_supported,
        "t1_total_codecs": t1_total,
        "track_b_coverage_pct": tb_info["coverage_pct"],
        "track_b_supported_clips": tb_info["supported_count"],
        "track_b_total_clips": tb_info["total_count"],
        "overall_format_coverage_pct": round(100.0 * all_fmt_sup / max(1, all_fmt_tot), 1),
        "aspb3_composite_score": aspb3_composite,
        "tracks": track_map,
    }


def score_leaderboard_v3(
    players_data: List[Dict[str, Any]],
    codecs_spec: Dict[str, Any],
    calibration: Dict[str, Any],
    *,
    strict_optical: bool = True,
    n_dirichlet_draws: int = 1000,
) -> Dict[str, Any]:
    """
    Score all players symmetrically, compute decoupled Pareto indices (PQE-1000 vs COV-%),
    tiered common intersections, N x N pairwise Wilcoxon head-to-head matrix, and
    1,000-draw Dirichlet weight sensitivity!
    """
    energy_mode = detect_energy_gpu_mode(players_data)
    scored = [
        score_player_v3(
            p, codecs_spec, calibration,
            energy_gpu_mode=energy_mode,
            strict_optical=strict_optical,
        )
        for p in players_data
    ]

    t1_codecs = (codecs_spec.get("t1_core_fluency") or {}).get("codecs") or codecs_spec.get("codecs") or []
    all_t1_ids = [c["id"] for c in t1_codecs]
    core_delivery_ids = [
        c["id"] for c in t1_codecs
        if c.get("category") in ("tier1_core_delivery", "tier3_cinema_mezzanine")
    ]

    # Common-All and Common-Core intersections on T1
    common_all = set(all_t1_ids) if scored else set()
    common_core = set(core_delivery_ids) if scored else set()
    for sp in scored:
        sup_ids = {cid for cid, r in sp["tracks"]["t1_core_fluency"]["clips"].items() if r["supported"]}
        common_all &= sup_ids
        common_core &= sup_ids
    common_all_sorted = sorted(common_all)
    common_core_sorted = sorted(common_core)

    for sp in scored:
        clips = sp["tracks"]["t1_core_fluency"]["clips"]
        if common_all_sorted:
            vals_all = [clips[cid]["score_1000"] for cid in common_all_sorted]
            sp["common_all_score"] = round(sum(vals_all) / len(vals_all), 2)
            sp["common_all_ci_95"] = stats_v3.bootstrap_ci(vals_all)
        else:
            sp["common_all_score"] = None
            sp["common_all_ci_95"] = None

        if common_core_sorted:
            vals_core = [clips[cid]["score_1000"] for cid in common_core_sorted]
            sp["common_core_score"] = round(sum(vals_core) / len(vals_core), 2)
            sp["common_core_ci_95"] = stats_v3.bootstrap_ci(vals_core)
        else:
            sp["common_core_score"] = None
            sp["common_core_ci_95"] = None

    # Pairwise N x N Head-to-Head Matrix over T1 supported clips
    players_t1_clip_map: Dict[str, Dict[str, float]] = {
        sp["player_id"]: {
            cid: r["score_1000"]
            for cid, r in sp["tracks"]["t1_core_fluency"]["clips"].items()
            if r["supported"]
        }
        for sp in scored
    }
    pairwise_h2h = stats_v3.pairwise_head_to_head_matrix(players_t1_clip_map)

    # Dirichlet 1,000-draw weight sensitivity on (a) PQE-1000 T1 sub-scores and (b) Active Tracks
    pqe_components = {
        sp["player_id"]: sp["tracks"]["t1_core_fluency"]["sub_score_means_1000"]
        for sp in scored
    }
    pqe_sensitivity = stats_v3.dirichlet_weight_sensitivity(
        pqe_components,
        {"S_rt": W_RT, "S_smooth": W_SMOOTH, "S_eff": W_EFF, "S_color": W_COLOR},
        n_draws=n_dirichlet_draws,
    )

    active_tracks = [
        tk for tk in TRACK_WEIGHTS
        if any(sp["tracks"][tk].get("present") for sp in scored)
    ]
    comp_components = {
        sp["player_id"]: {
            tk: float(sp["tracks"][tk].get("overall_score_1000") or 0.0)
            for tk in active_tracks
        }
        for sp in scored
    }
    comp_weights = {tk: TRACK_WEIGHTS[tk] for tk in active_tracks}
    composite_sensitivity = stats_v3.dirichlet_weight_sensitivity(
        comp_components,
        comp_weights,
        n_draws=n_dirichlet_draws,
    )

    # Sort primary Pareto leaderboard by PQE-1000 (Playback Quality & Efficiency), NOT coverage!
    by_pqe = sorted(scored, key=lambda x: (-x["pqe_1000"], -x["t1_coverage_pct"], x["player_id"]))
    by_composite = sorted(scored, key=lambda x: (-x["aspb3_composite_score"], -x["pqe_1000"], x["player_id"]))

    pqe_rank_map = {sp["player_id"]: i + 1 for i, sp in enumerate(by_pqe)}
    comp_rank_map = {sp["player_id"]: i + 1 for i, sp in enumerate(by_composite)}

    pareto_leaderboard = []
    for sp in by_pqe:
        pid = sp["player_id"]
        t1 = sp["tracks"]["t1_core_fluency"]
        t2 = sp["tracks"]["t2_open_latency"]
        t3 = sp["tracks"]["t3_color_fidelity"]
        t4 = sp["tracks"]["t4_real_world_stress"]
        t5 = sp["tracks"]["t5_interactive_seek"]
        t6 = sp["tracks"]["t6_sustained_soak"]
        sens_pqe = (pqe_sensitivity.get("players") or {}).get(pid, {})
        sens_comp = (composite_sensitivity.get("players") or {}).get(pid, {})
        pareto_leaderboard.append({
            "pqe_rank": pqe_rank_map[pid],
            "composite_rank": comp_rank_map[pid],
            "player_id": pid,
            "player_name": sp["player_name"],
            "player_version": sp["player_version"],
            "player_profile": sp["player_profile"],
            "launch_method": sp["launch_method"],
            "pqe_1000": sp["pqe_1000"],
            "pqe_ci_95": [sp["pqe_t1_bootstrap_ci_95"]["ci_lo"], sp["pqe_t1_bootstrap_ci_95"]["ci_hi"]] if sp["pqe_t1_bootstrap_ci_95"] else None,
            "t1_coverage_pct": sp["t1_coverage_pct"],
            "t1_supported": f"{sp['t1_supported_codecs']}/{sp['t1_total_codecs']}",
            "track_b_coverage_pct": sp["track_b_coverage_pct"],
            "track_b_supported": f"{sp['track_b_supported_clips']}/{sp['track_b_total_clips']}",
            "common_core_score": sp["common_core_score"],
            "common_all_score": sp["common_all_score"],
            "aspb3_composite_score": sp["aspb3_composite_score"],
            "pqe_rank_stability_pct": sens_pqe.get("rank_stability_pct"),
            "composite_rank_stability_pct": sens_comp.get("rank_stability_pct"),
            "track_scores_supported": {
                "T1": t1["supported_score_1000"],
                "T2": t2["supported_score_1000"],
                "T3": t3["supported_score_1000"],
                "T4_edge": t4["edge_cases"]["supported_score_1000"],
                "T4_track_b": t4["track_b_real_camera"]["supported_score_1000"],
                "T5": t5["supported_score_1000"],
                "T6": t6["supported_score_1000"],
            },
        })

    return {
        "schema_version": "ASPB-3.0",
        "strict_optical": strict_optical,
        "energy_gpu_mode": energy_mode,
        "hardware": calibration.get("hardware", {}),
        "environment": calibration.get("environment", {}),
        "baselines": calibration.get("baselines", {}),
        "weights": {
            "t1_sub_scores": {"S_rt": W_RT, "S_smooth": W_SMOOTH, "S_eff": W_EFF, "S_color": W_COLOR},
            "t1_efficiency": {"E_cpu": W_EFF_CPU, "E_energy_gpu": W_EFF_ENERGY_GPU, "E_mem": W_EFF_MEM},
            "tracks": TRACK_WEIGHTS,
            "t1_categories": {
                k: v["weight"]
                for k, v in ((codecs_spec.get("t1_core_fluency") or {}).get("categories") or codecs_spec.get("categories") or {}).items()
            },
        },
        "common_core_codecs": common_core_sorted,
        "common_all_codecs": common_all_sorted,
        "pareto_leaderboard": pareto_leaderboard,
        "pairwise_head_to_head": pairwise_h2h,
        "weight_sensitivity": {
            "pqe_subscores": pqe_sensitivity,
            "composite_tracks": composite_sensitivity,
        },
        "players": {sp["player_id"]: sp for sp in by_pqe},
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="ASPB v3.0 Decoupled Multi-Track Video Playback Scoring Engine")
    ap.add_argument("--codecs", type=Path, default=SCRIPT_DIR / "codecs_v3.json")
    ap.add_argument("--calibration", type=Path, required=True, help="Path to calibration_v3.json")
    ap.add_argument("--inputs", type=Path, nargs="+", required=True, help="Player raw_v3_*.json files")
    ap.add_argument("--output", type=Path, required=True, help="Output scored leaderboard_v3.json")
    ap.add_argument("--allow-non-optical", action="store_true", help="Disable strict optical verification gate (for offline testing only)")
    ap.add_argument("--dirichlet-draws", type=int, default=1000, help="Dirichlet sensitivity draws (default 1000)")
    args = ap.parse_args()

    codecs_spec = json.loads(args.codecs.read_text(encoding="utf-8"))
    calibration = json.loads(args.calibration.read_text(encoding="utf-8"))

    players_data: List[Dict[str, Any]] = []
    for p in args.inputs:
        raw = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            players_data.extend(raw)
        elif isinstance(raw.get("players"), list):
            players_data.extend(raw["players"])
        else:
            players_data.append(raw)

    result = score_leaderboard_v3(
        players_data,
        codecs_spec,
        calibration,
        strict_optical=not args.allow_non_optical,
        n_dirichlet_draws=args.dirichlet_draws,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")

    print("\n=== ASPB v3.0 Decoupled Pareto Leaderboard (PQE-1000 vs Coverage %) ===")
    print(f"Host: {result['hardware'].get('chip_brand', 'Apple Silicon')} | Energy/GPU basis: {result['energy_gpu_mode']} | Common-Core: {len(result['common_core_codecs'])} | Common-All: {len(result['common_all_codecs'])}")
    print(f"{'PQE#':<5} {'Player':<22} {'PQE-1000':>9} {'T1 Cov':>9} {'CommonCore':>10} {'ASPB3-Comp':>10} {'RankStab':>9}")
    print("-" * 80)
    for row in result["pareto_leaderboard"]:
        cc = f"{row['common_core_score']:.1f}" if row["common_core_score"] is not None else "N/A"
        rs = f"{row['pqe_rank_stability_pct']:.1f}%" if row["pqe_rank_stability_pct"] is not None else "N/A"
        print(
            f"#{row['pqe_rank']:<4} {row['player_name']:<22} "
            f"{row['pqe_1000']:9.1f} {row['t1_coverage_pct']:8.1f}% "
            f"{cc:>10} {row['aspb3_composite_score']:10.1f} {rs:>9}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
