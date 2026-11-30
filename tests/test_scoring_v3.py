#!/usr/bin/env python3
"""
ASPB v3.0 — Comprehensive Unit, Colorimetry, Statistics & Analytical Invariance Test Suite.

100% pure Python 3 standard library. Verifies:
  1. Exact CIE ΔE2000 against Sharma, Wu & Dalal (2005) Table 1 reference vectors (< 1e-4).
  2. Color defect detection (R/B swap, Bayer green cast, unconverted S-Log3/C-Log2, transfer round-trips).
  3. Scoring edge cases & v2 bug fixes (strict optical gate, linear S_rt, quadrature jitter,
     >250ms freeze/stall penalty, hybrid ri_phys_footprint abs+delta, zero-coverage PQE decoupling).
  4. All 6 tracks (T1-T6) + Track B real camera + A/V sync + anamorphic DAR + alpha + soak OLS leak slope.
  5. Statistical rigor (deterministic 10,000-resample Bootstrap 95% CI, exact & normal paired Wilcoxon,
     N x N pairwise matrix antisymmetry, 1,000-draw Dirichlet weight sensitivity).
  6. Analytical scale-invariance across simulated M1 Air, M2 Pro, M3 Max, and M6 hardware profiles.
  7. Neutral Markdown + SVG report generation (`report_v3.py`).
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from typing import Any, Dict, List

V3_DIR = Path(__file__).resolve().parent.parent
if str(V3_DIR) not in sys.path:
    sys.path.insert(0, str(V3_DIR))

import color_delta_e  # noqa: E402
import report_v3  # noqa: E402
import scoring_v3  # noqa: E402
import stats_v3  # noqa: E402


# Sharma, Wu & Dalal (2005) Table 1 CIEDE2000 reference test pairs: (lab1, lab2, expected_de00)
SHARMA_2005_PAIRS = [
    ((50.0000, 2.6772, -79.7751), (50.0000, 0.0000, -82.7485), 2.0425),
    ((50.0000, 3.1571, -77.2803), (50.0000, 0.0000, -82.7485), 2.8615),
    ((50.0000, 2.8361, -74.0200), (50.0000, 0.0000, -82.7485), 3.4412),
    ((50.0000, -1.3802, -84.2814), (50.0000, 0.0000, -82.7485), 1.0000),
    ((50.0000, 0.0000, 0.0000), (50.0000, -1.0000, 2.0000), 2.3669),
    ((50.0000, -1.0000, 2.0000), (50.0000, 0.0000, 0.0000), 2.3669),
    ((50.0000, 2.4900, -0.0010), (50.0000, -2.4900, 0.0009), 7.1792),
    ((50.0000, 2.4900, -0.0010), (50.0000, -2.4900, 0.0010), 7.1792),
    ((50.0000, 2.4900, -0.0010), (50.0000, -2.4900, 0.0011), 7.2195),
    ((50.0000, 2.5000, 0.0000), (73.0000, 25.0000, -18.0000), 27.1492),
    ((50.0000, 2.5000, 0.0000), (61.0000, -5.0000, 29.0000), 22.8977),
    ((50.0000, 2.5000, 0.0000), (56.0000, -27.0000, -3.0000), 31.9030),
    ((50.0000, 2.5000, 0.0000), (58.0000, 24.0000, 15.0000), 19.4535),
    ((50.0000, 2.5000, 0.0000), (50.0000, 3.1736, 0.5854), 1.0000),
    ((60.2574, -34.0099, 36.2677), (60.4626, -34.1751, 39.4387), 1.2644),
    ((63.0109, -31.0961, -5.8663), (62.8187, -29.7946, -4.0864), 1.2630),
    ((61.2901, 3.7196, -5.3901), (61.4292, 2.2480, -4.9620), 1.8731),
    ((35.0831, -44.1164, 3.7933), (35.0232, -40.0716, 1.5901), 1.8645),
    ((22.7233, 20.0904, -46.6940), (23.0331, 14.9730, -42.5619), 2.0373),
    ((36.4612, 47.8580, 18.3852), (36.2715, 50.5065, 21.2231), 1.4146),
    ((90.8027, -2.0831, 1.4410), (91.1528, -1.6435, 0.0447), 1.4441),
    ((90.9257, -0.5406, -0.9208), (88.6381, -0.8985, -0.7239), 1.5381),
    ((6.7747, -0.2908, -2.4247), (5.8714, -0.0985, -2.2286), 0.6377),
    ((2.0776, 0.0795, -1.1350), (0.9033, -0.0636, -0.5514), 0.9082),
]


def make_chip_calibration(
    brand: str,
    eff_cores: float,
    total_cores: int,
    gpu_cores: int,
    ram_gb: float,
    scale: float,
    vt_av1_hw: bool = True,
) -> Dict[str, Any]:
    return {
        "schema_version": "ASPB-3.0",
        "hardware": {
            "arch": "arm64",
            "chip_brand": brand,
            "cpu_total_cores": total_cores,
            "effective_cpu_cores": eff_cores,
            "gpu_cores": gpu_cores,
            "ram_gb": ram_gb,
            "display_refresh_hz": 120.0,
            "macos_version": "15.0",
        },
        "environment": {
            "ac_power": True,
            "thermal_state": "nominal",
            "corpus_volume_read_mbps": 3200.0,
            "storage_bottleneck_warning": False,
        },
        "capabilities": {"vt_av1_hw": vt_av1_hw, "ioreport_gpu_energy": True, "battery_system_load_mw": True},
        "baselines": {
            "idle_system_watts": 6.0,
            "idle_gpu_watts": 0.4,
            "idle_scstream_gpu_util_pct": 10.0,
            "optical_quant_floor_ms": 4.167,
        },
        "ceilings": {
            "vt_h264_mpps": 3000.0 * scale,
            "vt_hevc10_420_mpps": 3200.0 * scale,
            "vt_hevc10_422_mpps": 2200.0 * scale,
            "vt_prores422hq_mpps": 5000.0 * scale,
            "vt_prores4444_mpps": 3500.0 * scale,
            "vt_av1_mpps": (1600.0 * scale) if vt_av1_hw else (450.0 * scale),
            "cpu_sw_h264_mpps": 1200.0 * scale,
            "cpu_sw_h264_10b_422_mpps": 600.0 * scale,
            "cpu_sw_hevc10_422_mpps": 650.0 * scale,
            "cpu_sw_av1_mpps": 450.0 * scale,
            "cpu_sw_vp9_mpps": 900.0 * scale,
            "cpu_sw_mjpeg_mpps": 700.0 * scale,
            "cpu_sw_dnxhr_mpps": 850.0 * scale,
            "cpu_sw_dnxhr_444_mpps": 650.0 * scale,
            "cpu_sw_cfhd_mpps": 140.0 * scale,
            "cpu_sw_ffv1_mpps": 32.0 * scale,
            "cpu_sw_jpeg2000_mpps": 55.0 * scale,
            "cpu_sw_dcp_j2k_mpps": 70.0 * scale,
            "cpu_sw_vc2_mpps": 520.0 * scale,
            "cpu_sw_vc2_12b_mpps": 400.0 * scale,
            "cpu_sw_utvideo_mpps": 800.0 * scale,
            "cpu_sw_utvideo_10b_mpps": 600.0 * scale,
            "metal_rgba16f_lut3d_mpps": 6000.0 * scale,
            "disk_seq_read_mbps": 3200.0,
            "ref_gpu_mj_per_mp": 0.35,
        },
    }


class TestColorDeltaE2000(unittest.TestCase):
    """Verify exact CIEDE2000 math & colorimetric defect detection."""

    def test_sharma_2005_reference_vectors(self) -> None:
        for idx, (lab1, lab2, expected) in enumerate(SHARMA_2005_PAIRS, 1):
            got = color_delta_e.ciede2000(lab1, lab2)
            self.assertAlmostEqual(
                got, expected, delta=1e-4,
                msg=f"Sharma 2005 pair #{idx} mismatch: got {got:.6f}, expected {expected:.4f}",
            )

    def test_transfer_roundtrips(self) -> None:
        for x in (0.0, 0.005, 0.018, 0.18, 0.5, 0.9, 1.0):
            self.assertAlmostEqual(color_delta_e.srgb_channel_to_linear(color_delta_e.linear_channel_to_srgb(x)), x, places=5)
            self.assertAlmostEqual(color_delta_e.bt709_eotf(color_delta_e.bt709_oetf(x)), x, places=5)
            self.assertAlmostEqual(color_delta_e.pq_eotf(color_delta_e.pq_oetf(x)), x, places=5)
            self.assertAlmostEqual(color_delta_e.hlg_eotf_inverse_oetf(color_delta_e.hlg_oetf(x)), x, places=5)
            self.assertAlmostEqual(color_delta_e.slog3_eotf(color_delta_e.slog3_oetf(x)), x, places=5)

    def test_exact_patches_score_perfect(self) -> None:
        ref = color_delta_e.reference_patches_srgb()
        ramp = color_delta_e.reference_gray_ramp_srgb()
        ev = color_delta_e.evaluate_color_patches(ref, measured_gray_ramp_srgb=ramp, source_transfer="bt709")
        self.assertTrue(ev["valid"])
        self.assertAlmostEqual(ev["mean_delta_e2000"], 0.0, places=3)
        self.assertEqual(ev["s_color"], 1.0)
        self.assertFalse(ev["rb_swap_detected"])

    def test_rb_channel_swap_detected_and_crushed(self) -> None:
        ref = color_delta_e.reference_patches_srgb()
        swapped = [(b, g, r) for (r, g, b) in ref]
        ev = color_delta_e.evaluate_color_patches(swapped, source_transfer="bt709")
        self.assertTrue(ev["rb_swap_detected"])
        self.assertLessEqual(ev["s_color"], 0.05)

    def test_bayer_green_cast_caught_by_neutral_axis(self) -> None:
        ref = color_delta_e.reference_patches_srgb()
        # Add heavy green cast (+45 G on neutral patches) — huge luma_span, yet visibly broken!
        green_cast = [(r * 0.85, min(255.0, g + 45.0), b * 0.85) for (r, g, b) in ref]
        ev = color_delta_e.evaluate_color_patches(green_cast, source_transfer="bt709")
        self.assertGreater(ev["gray_neutral_max_de"], 12.0)
        self.assertLess(ev["s_color"], 0.30)

    def test_unconverted_slog3_vs_converted_rec709(self) -> None:
        unconv = color_delta_e.unconverted_transfer_patches_srgb("slog3")
        ev_flat = color_delta_e.evaluate_color_patches(unconv, source_transfer="slog3")
        self.assertFalse(ev_flat["auto_log_verified"])
        self.assertLess(ev_flat["s_color"], 0.45)

        good = color_delta_e.reference_patches_srgb()
        ev_good = color_delta_e.evaluate_color_patches(good, source_transfer="slog3")
        self.assertTrue(ev_good["auto_log_verified"])
        self.assertEqual(ev_good["s_color"], 1.0)


class TestStatsV3(unittest.TestCase):
    """Verify deterministic Bootstrap CIs, Wilcoxon signed-rank, Pairwise H2H & Dirichlet sensitivity."""

    def test_bootstrap_ci_deterministic_and_brackets_estimate(self) -> None:
        vals = [920.0, 935.0, 940.0, 955.0, 960.0, 975.0, 980.0, 985.0]
        c1 = stats_v3.bootstrap_ci(vals, n_resamples=10000, seed=42)
        c2 = stats_v3.bootstrap_ci(vals, n_resamples=10000, seed=42)
        self.assertEqual(c1, c2)
        self.assertLess(c1["ci_lo"], c1["estimate"])
        self.assertGreater(c1["ci_hi"], c1["estimate"])

    def test_wilcoxon_exact_and_normal_approx(self) -> None:
        # Exact n=8 where A strictly beats B on every codec -> p = 2 / 2^8 = 0.0078125
        a = [950.0, 960.0, 970.0, 940.0, 955.0, 965.0, 975.0, 980.0]
        b = [900.0, 910.0, 920.0, 905.0, 915.0, 925.0, 930.0, 935.0]
        w_ex = stats_v3.paired_wilcoxon_signed_rank(a, b)
        self.assertEqual(w_ex["method"], "exact")
        self.assertAlmostEqual(w_ex["p_value"], 2.0 / 256.0, places=5)
        self.assertEqual(w_ex["rank_biserial_r"], 1.0)

        # Normal approx n=16
        a16 = [950.0 + i for i in range(16)]
        b16 = [900.0 + i * 0.5 for i in range(16)]
        w_norm = stats_v3.paired_wilcoxon_signed_rank(a16, b16)
        self.assertEqual(w_norm["method"], "normal_approx_tie_corrected")
        self.assertLess(w_norm["p_value"], 0.001)

    def test_pairwise_h2h_antisymmetry(self) -> None:
        m = stats_v3.pairwise_head_to_head_matrix({
            "pA": {"c1": 960.0, "c2": 950.0, "c3": 940.0},
            "pB": {"c1": 920.0, "c2": 930.0},
        })
        self.assertEqual(m["pA"]["pB"]["common_count"], 2)
        self.assertAlmostEqual(m["pA"]["pB"]["delta"], -m["pB"]["pA"]["delta"], places=4)
        self.assertEqual(m["pA"]["pB"]["wins_a"], 2)
        self.assertEqual(m["pB"]["pA"]["wins_b"], 2)

    def test_dirichlet_sensitivity_dominant_vs_tradeoff(self) -> None:
        # Player A dominates every component -> 100% rank stability
        s_dom = stats_v3.dirichlet_weight_sensitivity(
            {
                "alpha": {"S_rt": 990, "S_smooth": 980, "S_eff": 970, "S_color": 990},
                "beta":  {"S_rt": 880, "S_smooth": 860, "S_eff": 820, "S_color": 850},
            },
            {"S_rt": 0.30, "S_smooth": 0.25, "S_eff": 0.25, "S_color": 0.20},
            n_draws=1000,
        )
        self.assertEqual(s_dom["players"]["alpha"]["rank_stability_pct"], 100.0)
        self.assertEqual(s_dom["players"]["alpha"]["rank_1_pct"], 100.0)

        # Trade-off pair: X wins smoothness/color, Y wins rt/eff -> stability < 100%
        s_tr = stats_v3.dirichlet_weight_sensitivity(
            {
                "x": {"S_rt": 850, "S_smooth": 990, "S_eff": 800, "S_color": 990},
                "y": {"S_rt": 990, "S_smooth": 800, "S_eff": 990, "S_color": 800},
            },
            {"S_rt": 0.30, "S_smooth": 0.25, "S_eff": 0.25, "S_color": 0.20},
            n_draws=1000,
        )
        self.assertLess(s_tr["players"]["x"]["rank_stability_pct"], 100.0)
        self.assertGreater(s_tr["players"]["y"]["rank_1_pct"], 10.0)


class TestScoringV3EdgeCasesAndFairness(unittest.TestCase):
    """Verify every ASPB v3.0 math fix, fairness guard, and 6-track end-to-end scoring."""

    def setUp(self) -> None:
        self.cal = make_chip_calibration("Apple M6", 9.4, 12, 12, 32.0, scale=1.5)
        self.codec_60 = {
            "id": "h264_8b_420_4k60",
            "category": "tier1_core_delivery",
            "codec_name": "h264",
            "width": 3840,
            "height": 2160,
            "fps": 60.0,
            "frame_count": 360,
            "bit_depth": 8,
            "chroma": "4:2:0",
            "transfer": "bt709",
            "is_log": False,
            "is_hdr": False,
            "is_raw": False,
            "hw_decode_class": "vt_h264",
            "expected_decode_engine": "videotoolbox",
        }

    def test_strict_optical_rejects_internal_telemetry(self) -> None:
        m_int = {
            "supported": True,
            "measurement_method": "internal_metal_telemetry",
            "measured_fps": 60.0,
            "drop_rate": 0.0,
            "p99_jitter_ms": 0.5,
            "cpu_pct_avg": 10.0,
            "phys_footprint_peak_mb": 200.0,
        }
        res = scoring_v3.score_t1_trial(m_int, self.codec_60, self.cal, strict_optical=True)
        self.assertFalse(res["supported"])
        self.assertFalse(res["optical_verified"])
        self.assertEqual(res["score_1000"], 0.0)

    def test_linear_s_rt_no_quadratic_double_penalty(self) -> None:
        m = {
            "supported": True,
            "measurement_method": "optical_barcode_sck_120hz",
            "measured_fps": 30.0,
            "sc_capture_fps": 120.0,
            "drop_rate": 0.50,
            "frames_presented": 180,
            "p99_jitter_ms": 6.0,
            "cpu_pct_avg": 15.0,
            "phys_footprint_peak_mb": 250.0,
        }
        res = scoring_v3.score_t1_trial(m, self.codec_60, self.cal)
        self.assertAlmostEqual(res["s_rt"], 0.50, places=3)

    def test_quadrature_jitter_distinguishes_locked_vs_jittery_60fps(self) -> None:
        base = {
            "supported": True,
            "measurement_method": "optical_barcode_sck_120hz",
            "measured_fps": 60.0,
            "sc_capture_fps": 120.0,
            "drop_rate": 0.0,
            "frames_presented": 360,
            "cpu_pct_avg": 15.0,
            "phys_footprint_peak_mb": 250.0,
            "color_delta_e2000_mean": 1.2,
        }
        locked = scoring_v3.score_t1_trial({**base, "p99_jitter_ms": 4.5}, self.codec_60, self.cal)
        jittery = scoring_v3.score_t1_trial({**base, "p99_jitter_ms": 11.5}, self.codec_60, self.cal)
        self.assertGreater(locked["s_smooth"], 0.99)
        self.assertLess(jittery["s_smooth"], 0.60)

    def test_freeze_stall_over_1000ms_heavily_penalized(self) -> None:
        clean = {
            "supported": True,
            "measurement_method": "optical_barcode_sck_120hz",
            "measured_fps": 60.0,
            "sc_capture_fps": 120.0,
            "drop_rate": 0.0,
            "frames_presented": 360,
            "p99_jitter_ms": 4.5,
            "max_stall_ms": 20.0,
            "stalls_over_250ms": 0,
            "cpu_pct_avg": 15.0,
            "phys_footprint_peak_mb": 250.0,
        }
        frozen = {**clean, "max_stall_ms": 1500.0, "stalls_over_250ms": 2}
        r_clean = scoring_v3.score_t1_trial(clean, self.codec_60, self.cal)
        r_frozen = scoring_v3.score_t1_trial(frozen, self.codec_60, self.cal)
        self.assertEqual(r_clean["p_stall"], 1.0)
        self.assertLess(r_frozen["p_stall"], 0.05)
        self.assertLess(r_frozen["s_smooth"], 0.05)

    def test_hybrid_phys_footprint_abs_plus_delta_fairness(self) -> None:
        # NLE with large idle shell (2200MB) but tiny clip delta (150MB) vs leaky player (200MB idle -> 2350MB playing)
        common = {
            "supported": True,
            "measurement_method": "optical_barcode_sck_120hz",
            "measured_fps": 60.0,
            "sc_capture_fps": 120.0,
            "drop_rate": 0.0,
            "frames_presented": 360,
            "p99_jitter_ms": 4.5,
            "cpu_pct_avg": 15.0,
            "phys_footprint_peak_mb": 2350.0,
        }
        nle_tight = scoring_v3.score_t1_trial(common, self.codec_60, self.cal, player_idle_footprint_mb=2200.0)
        leaky_app = scoring_v3.score_t1_trial(common, self.codec_60, self.cal, player_idle_footprint_mb=200.0)
        self.assertGreater(nle_tight["eff_breakdown"]["e_mem"], leaky_app["eff_breakdown"]["e_mem"] + 0.35)

    def test_full_six_track_decoupled_leaderboard_and_report(self) -> None:
        codecs_spec = json.loads((V3_DIR / "codecs_v3.json").read_text(encoding="utf-8"))
        t1_codecs = codecs_spec["t1_core_fluency"]["codecs"]
        good_patches = [list(rgb) for rgb in color_delta_e.reference_patches_srgb()]
        good_ramp = [list(rgb) for rgb in color_delta_e.reference_gray_ramp_srgb()]
        flat_slog3 = [list(rgb) for rgb in color_delta_e.unconverted_transfer_patches_srgb("slog3")]

        # Build two realistic shipping players:
        #  - player_broad: supports all T1 clips cleanly, fast open/seek, accurate color, clean 60s soak
        #  - player_lean: supports ONLY tier1_core_delivery (narrow coverage!) with high quality -> verifies PQE vs COV decoupling!
        def _trial(fps: float, cpu: float, mem: float, patches: Any, gpu_w: float = 1.2) -> Dict[str, Any]:
            return {
                "supported": True,
                "measurement_method": "optical_barcode_sck_120hz",
                "target_fps": fps,
                "measured_fps": fps,
                "sc_capture_fps": 120.0,
                "frames_presented": int(fps * 6),
                "drop_rate": 0.0,
                "p99_jitter_ms": 4.6,
                "max_stall_ms": 18.0,
                "stalls_over_250ms": 0,
                "cpu_pct_avg": cpu,
                "phys_footprint_peak_mb": mem,
                "gpu_watts_avg": gpu_w,
                "patch_rgbs_srgb": patches,
                "gray_ramp_rgbs_srgb": good_ramp,
            }

        p_broad = {
            "schema_version": "ASPB-3.0",
            "player_id": "player_broad",
            "player_name": "Broad Reference Player",
            "player_version": "1.0.0",
            "idle_phys_footprint_mb": 140.0,
            "tracks": {
                "t1_core_fluency": {
                    c["id"]: {"trials": [_trial(c["fps"], 14.0, 290.0, good_patches, 1.1) for _ in range(3)]}
                    for c in t1_codecs
                },
                "t2_open_latency": {
                    c["id"]: {
                        "supported": True,
                        "warm_trials": [{"supported": True, "first_nonblack_frame_ms": 135.0} for _ in range(3)],
                        "cold_trials": [{"supported": True, "first_nonblack_frame_ms": 480.0} for _ in range(2)],
                    }
                    for c in codecs_spec["t2_open_latency"]
                },
                "t3_color_fidelity": {
                    c["id"]: {"supported": True, "patch_rgbs_srgb": good_patches, "gray_ramp_rgbs_srgb": good_ramp}
                    for c in codecs_spec["t3_color_fidelity"]
                },
                "t4_real_world_stress": {
                    **{
                        c["id"]: {**_trial(c["fps"], 18.0, 320.0, good_patches, 1.2), "audio_present": True, "av_offset_median_ms": 4.0, "av_offset_jitter_ms": 2.0, "measured_dar": c.get("expected_dar"), "alpha_matte_verified": True}
                        for c in codecs_spec["t4_real_world_stress"]["synthetic_edge_cases"]
                    },
                    **{
                        c["id"]: _trial(c["fps"], 25.0, 420.0, good_patches, 1.8)
                        for c in codecs_spec["t4_real_world_stress"]["track_b_real_camera"]
                    },
                },
                "t5_interactive_seek": {
                    c["id"]: {
                        "supported": True,
                        "seeks": [{"latency_ms": 65.0, "target_frame": 120, "landed_frame": 120, "clean_decode": True} for _ in range(5)],
                    }
                    for c in codecs_spec["t5_interactive_seek"]
                },
                "t6_sustained_soak": {
                    c["id"]: {
                        "supported": True,
                        "duration_s": 60.0,
                        "target_fps": c["fps"],
                        "fps_first_15s": c["fps"],
                        "fps_last_15s": c["fps"],
                        "samples_1hz": [{"t_s": t, "fps": c["fps"], "phys_footprint_mb": 300.0 + 0.02 * t} for t in range(1, 61)],
                        "stalls_over_250ms": 0,
                        "gpu_watts_avg": 1.3,
                        "system_watts_delta_avg": 3.2,
                    }
                    for c in codecs_spec["t6_sustained_soak"]
                },
            },
        }

        p_lean = {
            "schema_version": "ASPB-3.0",
            "player_id": "player_lean",
            "player_name": "Lean Delivery Player",
            "player_version": "2.1.0",
            "idle_phys_footprint_mb": 90.0,
            "tracks": {
                "t1_core_fluency": {
                    c["id"]: {"trials": [_trial(c["fps"], 18.0, 220.0, flat_slog3 if c.get("is_log") else good_patches, 1.4) for _ in range(3)]}
                    for c in t1_codecs
                    if c["category"] == "tier1_core_delivery"
                },
                "t2_open_latency": {
                    c["id"]: {
                        "supported": True,
                        "warm_trials": [{"supported": True, "first_nonblack_frame_ms": 220.0} for _ in range(3)],
                        "cold_trials": [{"supported": True, "first_nonblack_frame_ms": 750.0} for _ in range(2)],
                    }
                    for c in codecs_spec["t2_open_latency"][:3]
                },
                "t3_color_fidelity": {
                    c["id"]: {"supported": True, "patch_rgbs_srgb": flat_slog3 if c.get("is_log") else good_patches}
                    for c in codecs_spec["t3_color_fidelity"][:4]
                },
                "t4_real_world_stress": {},
                "t5_interactive_seek": {
                    codecs_spec["t5_interactive_seek"][0]["id"]: {
                        "supported": True,
                        "seeks": [{"latency_ms": 240.0, "target_frame": 120, "landed_frame": 135, "clean_decode": True} for _ in range(5)],
                    }
                },
                "t6_sustained_soak": {
                    codecs_spec["t6_sustained_soak"][0]["id"]: {
                        "supported": True,
                        "duration_s": 60.0,
                        "target_fps": 60.0,
                        "fps_first_15s": 60.0,
                        "fps_last_15s": 54.0,
                        "leak_slope_mb_per_min": 45.0,
                        "stalls_over_250ms": 3,
                        "gpu_watts_avg": 2.4,
                        "system_watts_delta_avg": 5.5,
                    }
                },
            },
        }

        res = scoring_v3.score_leaderboard_v3([p_broad, p_lean], codecs_spec, self.cal, n_dirichlet_draws=1000)
        self.assertEqual(res["energy_gpu_mode"], "energy_mj_per_mp")
        self.assertEqual(len(res["pareto_leaderboard"]), 2)

        # Decoupling proof: player_lean has low coverage (<30%) yet still receives a fair high PQE-1000 (>700)!
        lean_row = next(r for r in res["pareto_leaderboard"] if r["player_id"] == "player_lean")
        broad_row = next(r for r in res["pareto_leaderboard"] if r["player_id"] == "player_broad")
        self.assertLess(lean_row["t1_coverage_pct"], 35.0)
        self.assertGreater(lean_row["pqe_1000"], 700.0)
        self.assertLess(lean_row["aspb3_composite_score"], 350.0)
        self.assertGreater(broad_row["pqe_1000"], lean_row["pqe_1000"])
        self.assertGreaterEqual(broad_row["pqe_rank_stability_pct"], 98.0)

        # Verify neutral Markdown + SVG report rendering
        md = report_v3.generate_markdown_report(res)
        self.assertIn("Primary Decoupled Leaderboard", md)
        self.assertIn("Pairwise Head-to-Head Matrix", md)
        self.assertIn("Dirichlet Perturbation", md)
        svg = report_v3.render_pareto_svg(res["pareto_leaderboard"])
        self.assertTrue(svg.startswith("<svg ") and "</svg>" in svg)

    def test_analytical_cross_chip_scale_invariance(self) -> None:
        """Verify identical rank order and <= 2.0% PQE drift across M1 Air / M2 Pro / M3 Max / M6."""
        codecs_spec = json.loads((V3_DIR / "codecs_v3.json").read_text(encoding="utf-8"))
        chips = [
            make_chip_calibration("Apple M1 Air", 5.8, 8, 7, 16.0, scale=0.65, vt_av1_hw=False),
            make_chip_calibration("Apple M2 Pro", 7.8, 10, 16, 16.0, scale=0.95, vt_av1_hw=False),
            make_chip_calibration("Apple M3 Max", 13.8, 16, 40, 64.0, scale=1.40, vt_av1_hw=True),
            make_chip_calibration("Apple M6", 9.4, 12, 12, 32.0, scale=1.55, vt_av1_hw=True),
        ]
        # Use codecs with consistent HW decode class across M1..M6 (H.264/HEVC/ProRes/DNxHR)
        subset = [c for c in codecs_spec["t1_core_fluency"]["codecs"] if c["hw_decode_class"] != "vt_av1"][:10]
        good_patches = [list(rgb) for rgb in color_delta_e.reference_patches_srgb()]

        # Scale player CPU & GPU utilization proportionally to each chip's calibrated ceilings (constant hardware work ratio!)
        pqes_by_player: Dict[str, List[float]] = {"fast": [], "medium": [], "heavy": []}
        ranks_seen = []

        for chip in chips:
            eff_c = chip["hardware"]["effective_cpu_cores"]
            ceil = chip["ceilings"]
            idle_sc_gpu = chip["baselines"]["idle_scstream_gpu_util_pct"]
            metal_mpps = ceil["metal_rgba16f_lut3d_mpps"]
            players = []
            for pid, cpu_mult, gpu_mult, jit_ms, mem_mb in (
                ("fast", 0.12, 0.85, 4.5, 260.0),
                ("medium", 0.45, 1.35, 7.2, 520.0),
                ("heavy", 0.90, 2.20, 11.5, 1100.0),
            ):
                clips = {}
                for c in subset:
                    fps = min(c["fps"], scoring_v3.resolve_fps_ceiling(c, chip))
                    mp_s = fps * (c["width"] * c["height"] / 1_000_000.0)
                    c_ref = scoring_v3.reference_cpu_mpps_for_codec(c, ceil)
                    sw_frac = max(0.05, min(1.0, mp_s / c_ref))
                    cpu_pct = cpu_mult * sw_frac * 100.0 * eff_c
                    g_complex = scoring_v3.gpu_complexity_factor(c)
                    ref_gpu_pct = max(5.0, min(100.0, (mp_s * g_complex / metal_mpps) * 100.0))
                    gpu_util = idle_sc_gpu + gpu_mult * ref_gpu_pct
                    clips[c["id"]] = {
                        "supported": True,
                        "measurement_method": "optical_barcode_sck_120hz",
                        "target_fps": c["fps"],
                        "measured_fps": fps,
                        "sc_capture_fps": 120.0,
                        "frames_presented": int(fps * 6),
                        "drop_rate": max(0.0, 1.0 - fps / c["fps"]),
                        "p99_jitter_ms": jit_ms,
                        "max_stall_ms": 20.0,
                        "stalls_over_250ms": 0,
                        "cpu_pct_avg": cpu_pct,
                        "phys_footprint_peak_mb": mem_mb,
                        "gpu_device_util_avg": gpu_util,
                        "patch_rgbs_srgb": good_patches,
                    }
                players.append({"player_id": pid, "player_name": pid, "tracks": {"t1_core_fluency": clips}})

            lb = scoring_v3.score_leaderboard_v3(players, codecs_spec, chip, n_dirichlet_draws=200)
            ranks_seen.append([r["player_id"] for r in lb["pareto_leaderboard"]])
            for r in lb["pareto_leaderboard"]:
                pqes_by_player[r["player_id"]].append(r["pqe_1000"])

        # Exact identical rank order across all 4 chips
        for rk in ranks_seen:
            self.assertEqual(rk, ["fast", "medium", "heavy"])
        # Score drift within <= 2.0% across all 4 Apple Silicon generations
        for pid, vals in pqes_by_player.items():
            spread_pct = 100.0 * (max(vals) - min(vals)) / max(1.0, sum(vals) / len(vals))
            self.assertLessEqual(spread_pct, 2.0, f"Cross-chip drift too large for {pid}: {vals} ({spread_pct:.2f}%)")


if __name__ == "__main__":
    unittest.main()
