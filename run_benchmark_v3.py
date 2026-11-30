#!/usr/bin/env python3
"""
ASPB v3.0 — Unified Black-Box Multi-Track Benchmark Orchestrator.

Runs any subset of installed macOS video players across any subset of the 6 ASPB v3.0 tracks
(T1 Core Fluency, T2 Cold/Warm Open Latency, T3 Objective Color ΔE2000, T4 Real-World Stress
+ Track B Camera Originals, T5 Interactive Seek, T6 60s Sustained Soak & Energy) strictly
sequentially with identical external optical/audio/OS measurement symmetry.

Emits clean `raw_v3_<player>.json` files conforming to `schema_v3.json` (zero personal paths,
zero proprietary internals) and automatically invokes `scoring_v3.py` and `report_v3.py`.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


V3_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(V3_DIR))

from drivers_v3 import all_player_ids, get_driver, list_installed_players  # noqa: E402
from drivers_v3.base import PlayerDriver  # noqa: E402


# Balanced stratified matrix covering all 6 tiers & tracks cleanly in ~30-45 min across 9 players
STANDARD_PRESET_IDS: set[str] = {
    # T1 Core Fluency (18 stratified codecs across all 6 tiers)
    "h264_8b_420_4k60", "hevc_10b_422_4k60", "hevc_10b_420_4k60_hdr10", "av1_8b_420_4k60", "vp9_8b_420_4k60",
    "h264_8b_420_4k120", "prores_422hq_4k120",
    "prores_422_hq_4k60", "prores_4444_10b_4k60", "dnxhr_hqx_10b_4k60",
    "cineform_10b_422_4k60", "ffv1_16b_rgb_4k30", "utvideo_8b_422_4k60", "mjpeg_422_1080p60",
    "edge_av_h264_4k60_aac2ch", "edge_prores4444_alpha_4k30",
    "cinemadng_uncomp_12b_4k24", "dcp_unencrypted_4k24",
    # T2 Open-to-First-Frame (6 stratified codecs)
    "open_h264_8b_4k60", "open_hevc_10b_422_4k60", "open_av1_8b_4k60",
    "open_prores_422_hq_4k60", "open_dnxhr_hqx_4k60", "open_ffv1_16b_4k30",
    # T3 Objective Color (7 synthetic + 6 multi-brand real LOG)
    "color_rec709_8b_sdr", "color_rec709_10b_sdr", "color_bt601_matrix_sdr", "color_full_range_sdr",
    "color_slog3_10b", "color_hdr10_pq_10b", "color_hlg_10b",
    "real_color_sony_slog3", "real_color_canon_clog2", "real_color_fuji_flog2",
    "real_color_panasonic_vlog", "real_color_nikon_nlog", "real_color_apple_log",
    # T4 Edge Cases (all 6) + Track B Camera Originals (10 verified public-URL formats)
    "stress_avsync_h264_4k60_aac2ch", "stress_avsync_prores_4k60_pcm51",
    "stress_prores4444_alpha_4k30", "stress_vfr_h264_24_60_4k",
    "stress_oddres_hevc_1918x1078_60", "stress_anamorphic_1440x1080_dar169",
    "tb_braw_bmcc6k_5to1", "tb_red2_komodox_6k_r3d", "tb_nikon_z8_nraw_nlog",
    "tb_sony_venice_xocn_xt", "tb_sony_venice_xocn_st", "tb_arri_alexa35_logc4_mxf",
    "tb_canon_c400_clog2_mxf", "tb_phantom_14b_bayer_cine", "tb_dcp_xctech_4k", "tb_hevc_dv_p81_hdr10",
    # T5 Interactive Seek (2 clips: Long-GOP 120 + All-Intra)
    "seek_h264_4k60_gop120", "seek_prores422hq_4k60",
    # T6 Sustained Soak (both 60s heavy 4K60 streams)
    "soak_hevc10_422_4k60_60s", "soak_prores422hq_4k60_60s",
}


def ensure_clean_desktop(players: List[PlayerDriver]) -> None:
    try:
        subprocess.run(["caffeinate", "-u", "-t", "1"], capture_output=True, timeout=3)
    except Exception:
        pass
    for drv in players:
        try:
            drv.quit_cleanly()
        except Exception:
            pass
    time.sleep(0.5)


def resolve_synthetic_clip(
    clip_spec: Dict[str, Any],
    corpus_dir: Optional[Path],
    fallback_dir: Optional[Path],
) -> Optional[Path]:
    fn = str(clip_spec.get("filename") or "")
    cid = str(clip_spec.get("id") or "")
    for d in (corpus_dir, fallback_dir):
        if d is None or not d.is_dir():
            continue
        if fn:
            cand = d / fn
            if cand.exists():
                return cand
            # Reused sequence folders may use alternate frame naming (e.g. CDNG_UNCOMP_000001.dng)
            if "/" in fn and cand.parent.is_dir():
                for pat in ("ASSETMAP.xml", "*.dng", "*.DNG", "*.ari", "*.ARI", "*.R3D", "*.r3d"):
                    hits = sorted(cand.parent.glob(pat))
                    if hits:
                        return hits[0]
                if any(cand.parent.iterdir()):
                    return cand.parent
        # Match by codec id prefix/substring (useful when reusing existing corpus)
        for p in sorted(d.iterdir()):
            if cid and cid in p.name:
                if p.is_dir():
                    for pat in ("ASSETMAP.xml", "*.dng", "*.DNG", "*.ari", "*.ARI", "*.R3D", "*.r3d"):
                        hits = sorted(p.glob(pat))
                        if hits:
                            return hits[0]
                    if any(p.iterdir()):
                        return p
                    continue
                return p
    return None


def build_real_footage_index(
    manifest_path: Optional[Path],
    real_footage_dir: Optional[Path],
) -> Dict[str, Path]:
    """Map manifest_id -> resolved local Path inside user-supplied --real-footage-dir (never persisted!)."""
    index: Dict[str, Path] = {}
    if not manifest_path or not manifest_path.is_file() or not real_footage_dir or not real_footage_dir.is_dir():
        return index
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    entries = data.get("entries") or data.get("clips") or []
    all_paths = sorted(
        p for p in real_footage_dir.rglob("*")
        if (p.is_file() or p.is_dir()) and not p.name.startswith(".")
    )
    for e in entries:
        mid = e.get("id")
        if not mid:
            continue
        pats: List[str] = []
        for k in ("expected_filename", "filename", "filename_pattern"):
            v = e.get(k)
            if isinstance(v, str) and v:
                pats.append(v)
        for k in ("expected_filename_patterns", "match_globs", "filename_patterns"):
            vs = e.get(k)
            if isinstance(vs, list):
                pats.extend(str(x) for x in vs if x)
        mid_tokens = [tok for tok in mid.lower().split("_") if len(tok) >= 3]

        def _rank_hit(p: Path) -> Tuple[int, int, str]:
            low = p.name.lower()
            overlap = sum(1 for tok in mid_tokens if tok in low)
            # Prefer exact format keyword alignment (e.g., ProRes vs ARRIRAW on Alexa35 MXF)
            bonus = 0
            if "prores" in mid.lower():
                bonus += 4 if "prores" in low else (-4 if "arriraw" in low else 0)
            if "arriraw" in mid.lower():
                bonus += 4 if "arriraw" in low else 0
            return (-(overlap + bonus), 0 if p.is_file() else 1, str(p))

        found: Optional[Path] = None
        for pat in pats:
            clean = pat[3:] if pat.startswith("**/") else pat
            clean_low = clean.lower()
            hits = [p for p in all_paths if fnmatch.fnmatch(p.name.lower(), clean_low)]
            if hits:
                hits.sort(key=_rank_hit)
                found = hits[0]
                break
        if found is None:
            low_mid = mid.lower()
            hits = [p for p in all_paths if low_mid in p.name.lower()]
            if hits:
                hits.sort(key=_rank_hit)
                found = hits[0]
        if found is not None and found.exists():
            index[mid] = found
    return index


def resolve_clip_entry(
    spec_item: Dict[str, Any],
    *,
    corpus_dir: Optional[Path],
    fallback_dir: Optional[Path],
    real_index: Dict[str, Path],
    t1_by_id: Dict[str, Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    entry = dict(spec_item)
    if "ref_t1_id" in spec_item and spec_item["ref_t1_id"] in t1_by_id:
        base = dict(t1_by_id[spec_item["ref_t1_id"]])
        base.update(entry)
        entry = base

    if entry.get("is_real_camera") or entry.get("manifest_id"):
        mid = str(entry.get("manifest_id") or entry.get("id") or "")
        p = real_index.get(mid)
        if p is None:
            return None
        entry["resolved_path"] = str(p)
        entry["has_barcode"] = False
        entry["is_real_camera"] = True
        return entry

    p = resolve_synthetic_clip(entry, corpus_dir, fallback_dir)
    if p is None:
        return None
    entry["resolved_path"] = str(p.resolve())
    entry["has_barcode"] = bool(entry.get("has_barcode", True))
    entry["is_real_camera"] = False
    return entry


def run_player_suite(
    drv: PlayerDriver,
    spec: Dict[str, Any],
    *,
    tracks: set[str],
    corpus_dir: Optional[Path],
    fallback_dir: Optional[Path],
    real_index: Dict[str, Path],
    trials: int,
    cold_trials: int,
    duration_s: float,
    soak_duration_s: float,
    cooldown_s: float,
    only_ids: Optional[set[str]],
    idle_system_watts: Optional[float],
    skip_idle_footprint: bool,
) -> Dict[str, Any]:
    drv.configure_once()
    if not skip_idle_footprint:
        print(f"  [{drv.player_id}] Measuring shipping-app idle physical footprint...", flush=True)
        drv.measure_idle_footprint_mb()
        print(f"  [{drv.player_id}] idle_phys_footprint_mb = {drv.idle_footprint_mb:.1f} MiB", flush=True)

    t1_list = (spec.get("t1_core_fluency") or {}).get("codecs") or []
    t1_by_id = {c["id"]: c for c in t1_list}

    tracks_out: Dict[str, Any] = {}

    def _want(cid: str) -> bool:
        return only_ids is None or cid in only_ids

    # Track T1: Core Fluency (multi-trial)
    if "T1" in tracks:
        t1_res: Dict[str, Any] = {}
        t1_run = [c for c in t1_list if _want(c["id"])]
        for idx, c in enumerate(t1_run, 1):
            cid = c["id"]
            clip = resolve_clip_entry(c, corpus_dir=corpus_dir, fallback_dir=fallback_dir, real_index=real_index, t1_by_id=t1_by_id)
            if clip is None:
                continue
            pix_fmt = "rgba16f" if clip.get("is_hdr") else "bgra8"
            trial_list: List[Dict[str, Any]] = []
            for tr_i in range(1, trials + 1):
                print(f"  [{drv.player_id} T1 {idx}/{len(t1_run)} t={tr_i}/{trials}] {cid} ...", flush=True)
                res = drv.run_playback_trial(
                    clip,
                    duration_s=duration_s,
                    capture_audio=True,
                    pixel_format=pix_fmt,
                    idle_system_watts=idle_system_watts,
                    warm_cache=True,
                )
                trial_list.append(res)
                print(
                    f"    -> sup={res['supported']} fps={res['measured_fps']}/{res['target_fps']} "
                    f"p99jit={res['p99_jitter_ms']}ms stall={res['max_stall_ms']}ms "
                    f"cpu={res['cpu_pct_avg']}% foot={res['phys_footprint_peak_mb']}MB "
                    f"gpuW={res['gpu_watts_avg']} aud={res['audio_active']}",
                    flush=True,
                )
                if not res["supported"]:
                    break  # Don't repeat trials on cleanly unsupported formats
                time.sleep(cooldown_s)
            t1_res[cid] = {"trials": trial_list}
        tracks_out["t1_core_fluency"] = t1_res

    # Track T2: Cold & Warm Open-to-First-Frame Latency
    if "T2" in tracks:
        t2_res: Dict[str, Any] = {}
        t2_list = [c for c in (spec.get("t2_open_latency") or []) if _want(c["id"])]
        for idx, c in enumerate(t2_list, 1):
            cid = c["id"]
            clip = resolve_clip_entry(c, corpus_dir=corpus_dir, fallback_dir=fallback_dir, real_index=real_index, t1_by_id=t1_by_id)
            if clip is None:
                continue
            cold_list: List[Dict[str, Any]] = []
            warm_list: List[Dict[str, Any]] = []
            for ti in range(1, cold_trials + 1):
                print(f"  [{drv.player_id} T2-cold {idx}/{len(t2_list)} t={ti}/{cold_trials}] {cid} ...", flush=True)
                r = drv.run_watch_open_trial(clip, warm=False, timeout_s=12.0)
                cold_list.append(r)
                print(f"    -> ok={r['supported']} nb={r.get('first_nonblack_frame_ms')}ms mot={r.get('first_motion_ms')}ms", flush=True)
                if not r["supported"]:
                    break
                time.sleep(cooldown_s)
            if any(x["supported"] for x in cold_list):
                for ti in range(1, trials + 1):
                    print(f"  [{drv.player_id} T2-warm {idx}/{len(t2_list)} t={ti}/{trials}] {cid} ...", flush=True)
                    r = drv.run_watch_open_trial(clip, warm=True, timeout_s=10.0)
                    warm_list.append(r)
                    print(f"    -> ok={r['supported']} nb={r.get('first_nonblack_frame_ms')}ms mot={r.get('first_motion_ms')}ms", flush=True)
                    time.sleep(cooldown_s * 0.5)
                drv.quit_cleanly()
            any_ok = any(x["supported"] for x in cold_list + warm_list)
            t2_res[cid] = {"supported": any_ok, "cold_trials": cold_list, "warm_trials": warm_list}
        tracks_out["t2_open_latency"] = t2_res

    # Track T3: Objective Optical Color Accuracy (ΔE2000 + HDR RGBA16F)
    if "T3" in tracks:
        t3_res: Dict[str, Any] = {}
        t3_list = [c for c in (spec.get("t3_color_fidelity") or []) if _want(c["id"])]
        for idx, c in enumerate(t3_list, 1):
            cid = c["id"]
            clip = resolve_clip_entry(c, corpus_dir=corpus_dir, fallback_dir=fallback_dir, real_index=real_index, t1_by_id=t1_by_id)
            if clip is None:
                continue
            pix_fmt = "rgba16f" if clip.get("is_hdr") or str(clip.get("transfer", "")).lower() in ("pq", "hlg") else "bgra8"
            print(f"  [{drv.player_id} T3 {idx}/{len(t3_list)}] {cid} (fmt={pix_fmt}) ...", flush=True)
            res = drv.run_playback_trial(
                clip,
                duration_s=min(3.5, duration_s),
                capture_audio=False,
                pixel_format=pix_fmt,
                idle_system_watts=idle_system_watts,
                warm_cache=True,
            )
            print(f"    -> sup={res['supported']} patches={len(res.get('patch_rgbs_srgb') or [])} ramp={len(res.get('gray_ramp_rgbs_srgb') or [])}", flush=True)
            t3_res[cid] = {"trials": [res]}
            time.sleep(cooldown_s)
        tracks_out["t3_color_fidelity"] = t3_res

    # Track T4: Real-World Edge Cases + Track B Camera Originals
    if "T4" in tracks:
        t4_res: Dict[str, Any] = {}
        t4_spec = spec.get("t4_real_world_stress") or {}
        combined_t4 = list(t4_spec.get("synthetic_edge_cases") or []) + list(t4_spec.get("track_b_real_camera") or [])
        t4_run = [c for c in combined_t4 if _want(c["id"])]
        for idx, c in enumerate(t4_run, 1):
            cid = c["id"]
            clip = resolve_clip_entry(c, corpus_dir=corpus_dir, fallback_dir=fallback_dir, real_index=real_index, t1_by_id=t1_by_id)
            if clip is None:
                continue
            print(f"  [{drv.player_id} T4 {idx}/{len(t4_run)}] {cid} (real={clip.get('is_real_camera')}) ...", flush=True)
            res = drv.run_playback_trial(
                clip,
                duration_s=duration_s,
                capture_audio=True,
                pixel_format="bgra8",
                idle_system_watts=idle_system_watts,
                warm_cache=True,
            )
            res["is_track_b_real_camera"] = bool(clip.get("is_real_camera"))
            print(
                f"    -> sup={res['supported']} fps={res['measured_fps']}/{res['target_fps']} "
                f"av_off={res.get('av_offset_median_ms')}ms dar={res.get('measured_dar')} alpha={res.get('alpha_matte_verified')}",
                flush=True,
            )
            t4_res[cid] = {"trials": [res]}
            time.sleep(cooldown_s)
        tracks_out["t4_real_world_stress"] = t4_res

    # Track T5: Interactive Forward-Seek Latency
    if "T5" in tracks:
        t5_res: Dict[str, Any] = {}
        t5_list = [c for c in (spec.get("t5_interactive_seek") or []) if _want(c["id"])]
        for idx, c in enumerate(t5_list, 1):
            cid = c["id"]
            clip = resolve_clip_entry(c, corpus_dir=corpus_dir, fallback_dir=fallback_dir, real_index=real_index, t1_by_id=t1_by_id)
            if clip is None:
                continue
            print(f"  [{drv.player_id} T5 {idx}/{len(t5_list)}] {cid} ...", flush=True)
            res = drv.run_seek_trial(clip, seek_count=5, seek_interval_s=1.4)
            lats = [s["latency_ms"] for s in res.get("seeks") or []]
            print(f"    -> sup={res['supported']} seeks={len(lats)}/5 lats={lats}", flush=True)
            t5_res[cid] = res
            time.sleep(cooldown_s)
        tracks_out["t5_interactive_seek"] = t5_res

    # Track T6: 60s Sustained Soak, Memory Drift & Energy
    if "T6" in tracks:
        t6_res: Dict[str, Any] = {}
        t6_list = [c for c in (spec.get("t6_sustained_soak") or []) if _want(c["id"])]
        for idx, c in enumerate(t6_list, 1):
            cid = c["id"]
            clip = resolve_clip_entry(c, corpus_dir=corpus_dir, fallback_dir=fallback_dir, real_index=real_index, t1_by_id=t1_by_id)
            if clip is None:
                continue
            print(f"  [{drv.player_id} T6 {idx}/{len(t6_list)}] {cid} ({soak_duration_s:.0f}s soak) ...", flush=True)
            res = drv.run_soak_trial(clip, duration_s=soak_duration_s, idle_system_watts=idle_system_watts)
            print(
                f"    -> sup={res['supported']} fps={res.get('measured_fps_avg')} "
                f"slope={res.get('leak_slope_mb_per_min')}MB/min stalls={res.get('stalls_over_250ms')} "
                f"gpuW={res.get('gpu_watts_avg')} sysΔW={res.get('system_watts_delta_avg')}",
                flush=True,
            )
            t6_res[cid] = res
            time.sleep(max(3.0, cooldown_s))
        tracks_out["t6_sustained_soak"] = t6_res

    return {
        "schema_version": "ASPB-3.0",
        "player_id": drv.player_id,
        "player_name": drv.player_name,
        "player_version": drv.get_version(),
        "player_profile": drv.player_profile,
        "launch_method": drv.launch_method,
        "measurement_probe": "macos_sck_120hz_v3",
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "idle_phys_footprint_mb": round(drv.idle_footprint_mb, 1),
        "tracks": tracks_out,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="ASPB v3.0 Unified Black-Box Multi-Track Benchmark Runner")
    ap.add_argument("--players", type=str, default=",".join(all_player_ids()), help="Comma-separated player IDs")
    ap.add_argument("--profile", type=str, default="default", help="Player profile tag (e.g. default, rcm_auto)")
    ap.add_argument("--tracks", type=str, default="T1,T2,T3,T4,T5,T6", help="Comma-separated tracks to execute")
    ap.add_argument("--codecs", type=Path, default=V3_DIR / "codecs_v3.json")
    ap.add_argument("--corpus-dir", type=Path, default=None, help="Generated v3 synthetic corpus directory")
    ap.add_argument("--fallback-corpus-dir", type=Path, default=None, help="Optional secondary corpus dir for reused clips")
    ap.add_argument("--real-footage-dir", type=Path, default=None, help="Optional user-supplied third-party real camera footage dir")
    ap.add_argument("--footage-manifest", type=Path, default=None, help="Optional footage_manifest.json mapping manifest_id -> filenames")
    ap.add_argument("--calibration", type=Path, default=None, help="Host calibration_v3.json path")
    ap.add_argument("--trials", type=int, default=3, help="Multi-trial repeat count for T1 & T2 warm")
    ap.add_argument("--cold-trials", type=int, default=2, help="Cold launch repeat count for T2 cold")
    ap.add_argument("--duration", type=float, default=4.5, help="Steady-state capture duration (s)")
    ap.add_argument("--soak-duration", type=float, default=60.0, help="T6 soak duration (s)")
    ap.add_argument("--cooldown", type=float, default=1.0, help="Per-clip cooldown (s)")
    ap.add_argument("--player-cooldown", type=float, default=3.0, help="Per-player cooldown (s)")
    ap.add_argument("--preset", type=str, default="full", choices=["full", "standard"], help="Clip matrix preset ('standard' = balanced 6-track stratified matrix)")
    ap.add_argument("--only", type=str, default=None, help="Optional comma-separated clip IDs to run")
    ap.add_argument("--skip-idle-footprint", action="store_true", help="Skip blank-app idle footprint measurement")
    ap.add_argument("--resume", action="store_true", help="Reuse existing valid raw_v3_<player>.json outputs instead of re-running")
    ap.add_argument("--output-dir", type=Path, required=True, help="Directory for raw_v3_<player>.json & scored outputs")
    ap.add_argument("--skip-scoring", action="store_true")
    ap.add_argument("--list-installed", action="store_true")
    args = ap.parse_args()

    if args.list_installed:
        info = list_installed_players()
        print("Installed macOS players:")
        for pid, meta in info.items():
            print(f"  {pid:<18} | installed={meta['installed']:<5} | ver={meta['version']:<12} | {meta['player_name']}")
        return 0

    spec = json.loads(args.codecs.read_text(encoding="utf-8"))
    tracks = {t.strip().upper() for t in args.tracks.split(",") if t.strip()}
    only_ids = {s.strip() for s in args.only.split(",") if s.strip()} if args.only else None
    if args.preset == "standard":
        only_ids = (only_ids & STANDARD_PRESET_IDS) if only_ids is not None else set(STANDARD_PRESET_IDS)
    player_ids = [p.strip().lower() for p in args.players.split(",") if p.strip()]
    # Run Resolve last in multi-player single-process invocations so its native scripting library
    # cannot affect subsequent sibling drivers' subprocess/window discovery.
    if "resolve" in player_ids and len(player_ids) > 1:
        player_ids = [p for p in player_ids if p != "resolve"] + ["resolve"]
    drivers = [get_driver(pid, profile=args.profile) for pid in player_ids]

    missing = [d.player_id for d in drivers if not d.is_installed()]
    if missing:
        print(f"[WARN] Skipping uninstalled players: {', '.join(missing)}", flush=True)
        drivers = [d for d in drivers if d.is_installed()]
    if not drivers:
        raise SystemExit("No requested players are installed.")

    idle_sys_w: Optional[float] = None
    if args.calibration and args.calibration.is_file():
        cal = json.loads(args.calibration.read_text(encoding="utf-8"))
        idle_sys_w = (cal.get("baselines") or {}).get("idle_system_watts")

    real_index = build_real_footage_index(args.footage_manifest, args.real_footage_dir)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    raw_paths: List[Path] = []

    ensure_clean_desktop(drivers)
    for idx, drv in enumerate(drivers, 1):
        out_path = args.output_dir / f"raw_v3_{drv.player_id}.json"
        if args.resume and out_path.is_file():
            try:
                existing = json.loads(out_path.read_text(encoding="utf-8"))
                if existing.get("schema_version") == "ASPB-3.0" and existing.get("player_id") == drv.player_id:
                    print(f"\n==================== [{idx}/{len(drivers)}] ASPB v3.0 Reusing existing {out_path.name} (--resume) ====================", flush=True)
                    raw_paths.append(out_path)
                    continue
            except Exception:
                pass
        print(f"\n==================== [{idx}/{len(drivers)}] ASPB v3.0 Running {drv.player_name} ({drv.get_version()}) ====================", flush=True)
        raw_out = run_player_suite(
            drv, spec,
            tracks=tracks,
            corpus_dir=args.corpus_dir,
            fallback_dir=args.fallback_corpus_dir,
            real_index=real_index,
            trials=args.trials,
            cold_trials=args.cold_trials,
            duration_s=args.duration,
            soak_duration_s=args.soak_duration,
            cooldown_s=args.cooldown,
            only_ids=only_ids,
            idle_system_watts=idle_sys_w,
            skip_idle_footprint=args.skip_idle_footprint,
        )
        out_path.write_text(json.dumps(raw_out, indent=2) + "\n", encoding="utf-8")
        raw_paths.append(out_path)
        print(f"[ASPB v3.0] Wrote {out_path.name}", flush=True)
        ensure_clean_desktop([drv])
        if idx < len(drivers):
            time.sleep(args.player_cooldown)

    if args.skip_scoring or not args.calibration or not args.calibration.is_file():
        return 0

    scored_path = args.output_dir / "aspb_v3_scored.json"
    score_cmd = [
        sys.executable, str(V3_DIR / "scoring_v3.py"),
        "--codecs", str(args.codecs),
        "--calibration", str(args.calibration),
        "--inputs", *[str(p) for p in raw_paths],
        "--output", str(scored_path),
    ]
    print("\n==================== Scoring ASPB v3.0 Leaderboard ====================", flush=True)
    subprocess.run(score_cmd, check=True)

    report_script = V3_DIR / "report_v3.py"
    if report_script.is_file():
        md_path = args.output_dir / "REPORT-ASPB-v3.md"
        sum_path = args.output_dir / "summary_v3.json"
        svg_path = args.output_dir / "pareto_pqe_vs_coverage.svg"
        subprocess.run(
            [
                sys.executable, str(report_script),
                "--input", str(scored_path),
                "--md-out", str(md_path),
                "--summary-json", str(sum_path),
                "--svg-out", str(svg_path),
            ],
            check=True,
        )
        print(f"[ASPB v3.0] Report written to {md_path} (+ {svg_path.name})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
