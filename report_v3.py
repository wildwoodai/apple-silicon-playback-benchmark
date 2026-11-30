#!/usr/bin/env python3
"""
ASPB v3.0 — Publication-Grade Neutral Benchmark Report Generator (Pure Python 3 Stdlib).

Generates clean, vendor-neutral Markdown reports and compact JSON summaries from
`scoring_v3.py` leaderboard JSONs:
  1. Decoupled Pareto Leaderboard (`PQE-1000` with 95% Bootstrap CIs vs `Format Coverage %`)
  2. 6-Track Performance Profile (`T1 Fluency`, `T2 Cold/Warm Open`, `T3 Optical Color ΔE2000`,
     `T4 Real-World Stress & Track B Camera Originals`, `T5 Interactive Seek`, `T6 60s Soak & Energy`)
  3. T1 Category Breakdown (with synthetic open-RAW transparently separated at <= 10% weight)
  4. Full N x N Pairwise Head-to-Head Matrix (delta + paired Wilcoxon p-value over shared codecs)
  5. 1,000-Draw Dirichlet Weight-Sensitivity Rank Stability Table
  6. Pure-SVG Pareto Scatter Chart (zero matplotlib/PIL required!)

Strict neutrality invariant: zero proprietary player internals, zero marketing language,
zero personal/local filesystem paths.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional


def _fmt_num(val: Optional[float], digits: int = 1, suffix: str = "") -> str:
    if val is None:
        return "—"
    return f"{val:.{digits}f}{suffix}"


def _fmt_ci(ci: Optional[List[float]], digits: int = 1) -> str:
    if not ci or len(ci) != 2 or ci[0] is None or ci[1] is None:
        return "—"
    return f"[{ci[0]:.{digits}f}, {ci[1]:.{digits}f}]"


def render_pareto_svg(leaderboard: List[Dict[str, Any]], width: int = 760, height: int = 440) -> str:
    """Render a clean zero-dependency SVG Pareto scatter plot (Coverage % vs PQE-1000)."""
    pad_l, pad_r, pad_t, pad_b = 70, 175, 42, 56
    pw = width - pad_l - pad_r
    ph = height - pad_t - pad_b

    palette = [
        "#2563eb", "#059669", "#d97706", "#7c3aed",
        "#dc2626", "#0891b2", "#4b5563", "#db2777", "#65a30d", "#ea580c",
    ]

    lines: List[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="ASPB v3.0 Playback Quality vs Coverage Pareto Chart">',
        '  <style>',
        '    text { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; fill: #1f2937; }',
        '    .title { font-size: 14px; font-weight: 700; }',
        '    .axis { font-size: 11px; fill: #4b5563; }',
        '    .lbl { font-size: 10.5px; font-weight: 600; }',
        '    .grid { stroke: #e5e7eb; stroke-width: 1; }',
        '  </style>',
        f'  <rect width="{width}" height="{height}" fill="#ffffff" rx="8"/>',
        f'  <text x="{pad_l}" y="24" class="title">ASPB v3.0 Pareto Frontier: Playback Quality (PQE-1000) vs. Format Coverage (%)</text>',
    ]

    # Grid lines (Y: 500..1000, X: 0..100%)
    y_min, y_max = 500.0, 1000.0
    for yv in (500, 600, 700, 800, 900, 1000):
        py = pad_t + ph * (1.0 - (yv - y_min) / (y_max - y_min))
        lines.append(f'  <line x1="{pad_l}" y1="{py:.1f}" x2="{pad_l + pw}" y2="{py:.1f}" class="grid"/>')
        lines.append(f'  <text x="{pad_l - 8}" y="{py + 4:.1f}" text-anchor="end" class="axis">{yv}</text>')

    for xv in (0, 20, 40, 60, 80, 100):
        px = pad_l + pw * (xv / 100.0)
        lines.append(f'  <line x1="{px:.1f}" y1="{pad_t}" x2="{px:.1f}" y2="{pad_t + ph}" class="grid"/>')
        lines.append(f'  <text x="{px:.1f}" y="{pad_t + ph + 18}" text-anchor="middle" class="axis">{xv}%</text>')

    # Axes border
    lines.append(f'  <rect x="{pad_l}" y="{pad_t}" width="{pw}" height="{ph}" fill="none" stroke="#9ca3af" stroke-width="1.2"/>')
    lines.append(f'  <text x="{pad_l + pw / 2:.1f}" y="{height - 14}" text-anchor="middle" class="axis">T1 Format Coverage (%)</text>')
    lines.append(f'  <text x="18" y="{pad_t + ph / 2:.1f}" text-anchor="middle" transform="rotate(-90 18 {pad_t + ph / 2:.1f})" class="axis">Playback Quality &amp; Efficiency (PQE-1000)</text>')

    # Points + error bars (Bootstrap 95% CI) + right-side legend
    for idx, row in enumerate(leaderboard):
        col = palette[idx % len(palette)]
        cov = max(0.0, min(100.0, float(row.get("t1_coverage_pct") or 0.0)))
        pqe = max(y_min, min(y_max, float(row.get("pqe_1000") or y_min)))
        px = pad_l + pw * (cov / 100.0)
        py = pad_t + ph * (1.0 - (pqe - y_min) / (y_max - y_min))

        ci = row.get("pqe_ci_95")
        if ci and len(ci) == 2 and ci[0] is not None and ci[1] is not None:
            y_lo = pad_t + ph * (1.0 - (max(y_min, min(y_max, float(ci[0]))) - y_min) / (y_max - y_min))
            y_hi = pad_t + ph * (1.0 - (max(y_min, min(y_max, float(ci[1]))) - y_min) / (y_max - y_min))
            lines.append(f'  <line x1="{px:.1f}" y1="{y_hi:.1f}" x2="{px:.1f}" y2="{y_lo:.1f}" stroke="{col}" stroke-width="2" opacity="0.55"/>')

        lines.append(f'  <circle cx="{px:.1f}" cy="{py:.1f}" r="6" fill="{col}" stroke="#ffffff" stroke-width="1.5"/>')

        # Legend entry on right panel
        ly = pad_t + 16 + idx * 24
        lx = pad_l + pw + 14
        name = str(row.get("player_name", row.get("player_id", "")))[:20]
        lines.append(f'  <circle cx="{lx}" cy="{ly - 3}" r="4.5" fill="{col}"/>')
        lines.append(f'  <text x="{lx + 10}" y="{ly}" class="lbl">{name}</text>')
        lines.append(f'  <text x="{lx + 10}" y="{ly + 11}" class="axis" style="font-size:9.5px">{row["pqe_1000"]:.1f} · {cov:.0f}%</text>')

    lines.append("</svg>\n")
    return "\n".join(lines)


def generate_markdown_report(scored: Dict[str, Any], title: Optional[str] = None) -> str:
    """Render a complete neutral scientific ASPB v3.0 Markdown report."""
    hw = scored.get("hardware") or {}
    env = scored.get("environment") or {}
    lb = scored.get("pareto_leaderboard") or []
    players = scored.get("players") or {}
    chip = hw.get("chip_brand", "Apple Silicon")
    header_title = title or f"ASPB v3.0 — {chip} Media Playback Benchmark Report"

    out: List[str] = []
    out.append(f"# {header_title}\n")
    out.append(f"> **Specification:** `{scored.get('schema_version', 'ASPB-3.0')}` (Strict Black-Box Optical `ScreenCaptureKit` 120Hz + OS Telemetry)")
    out.append(f"> **Host Hardware:** {chip} ({hw.get('cpu_total_cores', '?')} CPU cores, eff={hw.get('effective_cpu_cores', '?')}; {hw.get('gpu_cores', '?')}-core GPU; {hw.get('ram_gb', '?')} GB RAM; {hw.get('display_refresh_hz', 120)} Hz; macOS {hw.get('macos_version', '?')})")
    out.append(f"> **Measurement Symmetry:** `strict_optical={scored.get('strict_optical', True)}` · `energy_gpu_mode={scored.get('energy_gpu_mode', 'unknown')}` · `ac_power={env.get('ac_power', 'unknown')}` · `thermal={env.get('thermal_state', 'unknown')}`")
    if env.get("storage_bottleneck_warning"):
        out.append(f"> **Storage Note:** Corpus volume uncached read speed (`{env.get('corpus_volume_read_mbps', '?')} MB/s`) is below `1000 MB/s`; per-codec achievable FPS ceilings are normalized to host storage bandwidth.")
    out.append("")

    # Section 1: Decoupled Primary Pareto Table
    out.append("## 1. Primary Decoupled Leaderboard (Playback Quality vs. Format Coverage)\n")
    out.append("ASPB v3.0 separates **Playback Quality & Efficiency (`PQE-1000`)** (measured strictly over formats each player supports, with 10,000-resample Bootstrap 95% CIs) from **Format Coverage (`COV-%`)**. The multi-track composite (`ASPB-3.0`) is shown as a secondary rollup.\n")
    out.append("| PQE Rank | Player | Version | Profile | **PQE-1000** | 95% Bootstrap CI | T1 Coverage | Common-Core | Common-All | ASPB-3.0 Composite | PQE Rank Stability |")
    out.append("|---:|---|---|---|---:|:---:|---:|---:|---:|---:|---:|")
    for row in lb:
        out.append(
            f"| #{row['pqe_rank']} | **{row['player_name']}** | `{row.get('player_version') or '—'}` | `{row.get('player_profile', 'default')}` "
            f"| **{row['pqe_1000']:.1f}** | `{_fmt_ci(row.get('pqe_ci_95'))}` "
            f"| `{row['t1_supported']}` ({row['t1_coverage_pct']:.1f}%) "
            f"| {_fmt_num(row.get('common_core_score'))} | {_fmt_num(row.get('common_all_score'))} "
            f"| {row['aspb3_composite_score']:.1f} (#{row['composite_rank']}) "
            f"| {_fmt_num(row.get('pqe_rank_stability_pct'), 1, '%')} |"
        )
    out.append("")
    out.append(f"*Common-Core Intersection: `{len(scored.get('common_core_codecs') or [])}` delivery & cinema mezzanine codecs. Common-All Intersection: `{len(scored.get('common_all_codecs') or [])}` codecs.*\n")

    # Section 2: 6-Track Capability & Performance Profile
    out.append("## 2. Multi-Track Performance Profile (Tracks T1–T6)\n")
    out.append("| Player | T1 Fluency (Supp) | T2 Open Warm / Cold (ms) | T3 Color Mean ΔE2000 | T4 Edge Cases | Track B Real Camera | T5 Seek Med (ms) | T6 60s Soak · Leak · Energy |")
    out.append("|---|---:|---:|---:|---:|---:|---:|---|")
    for row in lb:
        pid = row["player_id"]
        sp = players.get(pid, {})
        tr = sp.get("tracks") or {}
        t1 = tr.get("t1_core_fluency") or {}
        t2 = tr.get("t2_open_latency") or {}
        t3 = tr.get("t3_color_fidelity") or {}
        t4 = tr.get("t4_real_world_stress") or {}
        t5 = tr.get("t5_interactive_seek") or {}
        t6 = tr.get("t6_sustained_soak") or {}

        t2_str = f"{_fmt_num(t2.get('warm_median_ms'), 0)} / {_fmt_num(t2.get('cold_median_ms'), 0)}" if t2.get("present") else "—"
        t3_str = f"{_fmt_num(t3.get('mean_delta_e2000'), 2)} ({_fmt_num(t3.get('supported_score_1000'))})" if t3.get("present") else "—"
        ec = t4.get("edge_cases") or {}
        tb = t4.get("track_b_real_camera") or {}
        t4e_str = f"{_fmt_num(ec.get('supported_score_1000'))} (`{ec.get('supported_count', 0)}/{ec.get('total_count', 0)}`)" if t4.get("present") else "—"
        t4b_str = f"{_fmt_num(tb.get('supported_score_1000'))} (`{tb.get('supported_count', 0)}/{tb.get('total_count', 0)}`)" if tb.get("total_count") else "—"
        t5_str = f"{_fmt_num(t5.get('median_seek_latency_ms'), 1)} ({_fmt_num(t5.get('supported_score_1000'))})" if t5.get("present") else "—"
        if t6.get("present") and t6.get("supported_score_1000") is not None:
            slope = _fmt_num(t6.get("max_leak_slope_mb_per_min"), 1, " MB/m")
            mj = _fmt_num(t6.get("mean_mj_per_frame"), 1, " mJ/f")
            t6_str = f"{t6['supported_score_1000']:.1f} · {slope} · {mj}"
        else:
            t6_str = "—"

        out.append(
            f"| **{row['player_name']}** | {_fmt_num(t1.get('supported_score_1000'))} "
            f"| {t2_str} | {t3_str} | {t4e_str} | {t4b_str} | {t5_str} | {t6_str} |"
        )
    out.append("")

    # Section 3: T1 Category Breakdown
    t1_cats = ((scored.get("weights") or {}).get("t1_categories") or {})
    if t1_cats and lb:
        out.append("## 3. Track T1 Category Breakdown (Supported-Only / Coverage)\n")
        cat_keys = list(t1_cats.keys())
        header = "| Player | " + " | ".join(f"{k} ({t1_cats[k]*100:.0f}%)" for k in cat_keys) + " |"
        sep = "|---|" + "|".join(["---:"] * len(cat_keys)) + "|"
        out.append(header)
        out.append(sep)
        for row in lb:
            pid = row["player_id"]
            cs = ((players.get(pid) or {}).get("tracks") or {}).get("t1_core_fluency", {}).get("category_scores", {})
            cells = []
            for k in cat_keys:
                c = cs.get(k) or {}
                s_val = _fmt_num(c.get("supported_only_score"))
                cells.append(f"{s_val} (`{c.get('supported_count', 0)}/{c.get('total_count', 0)}`)")
            out.append(f"| **{row['player_name']}** | " + " | ".join(cells) + " |")
        out.append("")

    # Section 4: Pairwise Head-to-Head Matrix
    h2h = scored.get("pairwise_head_to_head") or {}
    if len(lb) >= 2 and h2h:
        out.append("## 4. Pairwise Head-to-Head Matrix (Matched Supported Codecs Only)\n")
        out.append("Each cell `(row vs. column)` shows mean score delta (`row − col`), shared codec count `n`, and two-sided paired Wilcoxon signed-rank significance (`*` denotes `p < 0.05`).\n")
        pids = [r["player_id"] for r in lb]
        short_names = {r["player_id"]: r["player_name"] for r in lb}
        out.append("| Row vs. Col | " + " | ".join(short_names[p] for p in pids) + " |")
        out.append("|---|" + "|".join([":---:"] * len(pids)) + "|")
        for pa in pids:
            cells = []
            for pb in pids:
                if pa == pb:
                    cells.append("—")
                    continue
                entry = (h2h.get(pa) or {}).get(pb) or {}
                delta = entry.get("delta")
                cnt = entry.get("common_count", 0)
                sig = "*" if entry.get("significant_05") else ""
                if delta is None or cnt == 0:
                    cells.append("n=0")
                else:
                    sign = "+" if delta > 0 else ""
                    cells.append(f"`{sign}{delta:.1f}{sig}` (n={cnt})")
            out.append(f"| **{short_names[pa]}** | " + " | ".join(cells) + " |")
        out.append("")

    # Section 5: Dirichlet Weight-Sensitivity Analysis
    ws = (scored.get("weight_sensitivity") or {}).get("pqe_subscores") or {}
    ws_players = ws.get("players") or {}
    if ws_players:
        out.append(f"## 5. Weight-Sensitivity Proof ({ws.get('n_draws', 1000)}-Draw Dirichlet Perturbation)\n")
        out.append("Randomly perturbs sub-score weights (`S_rt`, `S_smooth`, `S_eff`, `S_color`) around the baseline specification to verify that rankings do not hinge on arbitrary weight choices.\n")
        out.append("| Player | Base PQE Rank | Rank Stability % | Rank #1 % | Rank Range | 95% Score Band |")
        out.append("|---|---:|---:|---:|:---:|:---:|")
        for row in lb:
            pid = row["player_id"]
            wp = ws_players.get(pid) or {}
            out.append(
                f"| **{row['player_name']}** | #{wp.get('base_rank', '—')} "
                f"| {_fmt_num(wp.get('rank_stability_pct'), 1, '%')} "
                f"| {_fmt_num(wp.get('rank_1_pct'), 1, '%')} "
                f"| `#{wp.get('min_rank', '?')}–#{wp.get('max_rank', '?')}` "
                f"| `[{_fmt_num(wp.get('score_p025'))}, {_fmt_num(wp.get('score_p975'))}]` |"
            )
        out.append("")

    return "\n".join(out) + "\n"


def generate_compact_summary(scored: Dict[str, Any]) -> Dict[str, Any]:
    """Emit a clean machine-readable summary JSON suitable for web/CI ingestion."""
    return {
        "schema_version": scored.get("schema_version", "ASPB-3.0"),
        "hardware": scored.get("hardware", {}),
        "environment": scored.get("environment", {}),
        "energy_gpu_mode": scored.get("energy_gpu_mode"),
        "common_core_count": len(scored.get("common_core_codecs") or []),
        "common_all_count": len(scored.get("common_all_codecs") or []),
        "pareto_leaderboard": scored.get("pareto_leaderboard", []),
        "weight_sensitivity": scored.get("weight_sensitivity", {}),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="ASPB v3.0 Neutral Markdown, JSON & SVG Report Generator")
    ap.add_argument("--input", type=Path, required=True, help="Scored leaderboard_v3.json from scoring_v3.py")
    ap.add_argument("--md-out", type=Path, required=True, help="Output Markdown report path")
    ap.add_argument("--summary-json", type=Path, default=None, help="Optional compact summary JSON output")
    ap.add_argument("--svg-out", type=Path, default=None, help="Optional Pareto scatter SVG output")
    ap.add_argument("--title", type=str, default=None, help="Optional custom report title")
    args = ap.parse_args()

    scored = json.loads(args.input.read_text(encoding="utf-8"))
    md = generate_markdown_report(scored, title=args.title)
    args.md_out.parent.mkdir(parents=True, exist_ok=True)
    args.md_out.write_text(md, encoding="utf-8")

    if args.summary_json is not None:
        args.summary_json.parent.mkdir(parents=True, exist_ok=True)
        args.summary_json.write_text(json.dumps(generate_compact_summary(scored), indent=2) + "\n", encoding="utf-8")

    if args.svg_out is not None:
        args.svg_out.parent.mkdir(parents=True, exist_ok=True)
        args.svg_out.write_text(render_pareto_svg(scored.get("pareto_leaderboard") or []), encoding="utf-8")

    print(f"[ASPB v3.0 Report] Wrote Markdown report -> {args.md_out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
