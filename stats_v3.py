#!/usr/bin/env python3
"""
ASPB v3.0 — Statistical Rigor, Bootstrap CIs, Significance & Weight Sensitivity Engine.

100% pure Python 3 standard library (zero numpy/scipy dependency) with deterministic seeds:
  - `summarize_trials`: median, mean, std, IQR, MAD, min, max, p95, p99.
  - `bootstrap_ci`: 10,000-resample percentile bootstrap 95% confidence intervals.
  - `paired_wilcoxon_signed_rank`: exact permutation test (n <= 12) + tie- & continuity-corrected
    normal approximation (n > 12) for paired player comparisons over common codecs.
  - `pairwise_head_to_head_matrix`: N x N head-to-head matrix strictly over each pair's shared
    supported codecs (eliminating the narrow-player common-intersection collapse problem).
  - `dirichlet_weight_sensitivity`: 1,000-draw Dirichlet weight perturbation analysis proving
    ranking robustness (`rank_stability_pct`, `rank_1_pct`, rank distribution, 95% score band).
"""

from __future__ import annotations

import math
import random
from typing import Any, Dict, List, Optional, Sequence, Tuple


DEFAULT_SEED = 20260301


def _sorted_floats(values: Sequence[float]) -> List[float]:
    return sorted(float(v) for v in values)


def quantile(sorted_vals: Sequence[float], q: float) -> float:
    """Linear-interpolated quantile (NumPy-compatible) on pre-sorted values."""
    n = len(sorted_vals)
    if n == 0:
        return 0.0
    if n == 1:
        return float(sorted_vals[0])
    pos = max(0.0, min(1.0, q)) * (n - 1)
    lo = int(math.floor(pos))
    hi = min(n - 1, lo + 1)
    frac = pos - lo
    return float(sorted_vals[lo]) * (1.0 - frac) + float(sorted_vals[hi]) * frac


def median(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    return quantile(_sorted_floats(values), 0.50)


def summarize_trials(values: Sequence[float]) -> Dict[str, Any]:
    """Compute robust & parametric summary statistics across N trials."""
    s = _sorted_floats(values)
    n = len(s)
    if n == 0:
        return {
            "n": 0,
            "mean": None,
            "median": None,
            "std": None,
            "iqr": None,
            "mad": None,
            "min": None,
            "max": None,
            "p95": None,
            "p99": None,
        }
    mean_v = sum(s) / n
    med_v = quantile(s, 0.50)
    if n > 1:
        var_v = sum((x - mean_v) ** 2 for x in s) / (n - 1)
        std_v = math.sqrt(max(0.0, var_v))
    else:
        std_v = 0.0
    q25 = quantile(s, 0.25)
    q75 = quantile(s, 0.75)
    iqr_v = q75 - q25
    abs_devs = sorted(abs(x - med_v) for x in s)
    mad_v = quantile(abs_devs, 0.50)
    return {
        "n": n,
        "mean": round(mean_v, 4),
        "median": round(med_v, 4),
        "std": round(std_v, 4),
        "iqr": round(iqr_v, 4),
        "mad": round(mad_v, 4),
        "min": round(s[0], 4),
        "max": round(s[-1], 4),
        "p95": round(quantile(s, 0.95), 4),
        "p99": round(quantile(s, 0.99), 4),
    }


def bootstrap_ci(
    values: Sequence[float],
    *,
    stat: str = "mean",
    n_resamples: int = 10000,
    confidence: float = 0.95,
    seed: int = DEFAULT_SEED,
) -> Dict[str, Any]:
    """
    Deterministic percentile bootstrap confidence interval (default 10,000 resamples, 95% CI).
    Optimized in pure Python 3 stdlib so 10,000 resamples execute in milliseconds.
    """
    arr = [float(v) for v in values]
    n = len(arr)
    if n == 0:
        return {
            "n": 0,
            "stat": stat,
            "estimate": None,
            "ci_lo": None,
            "ci_hi": None,
            "confidence": confidence,
            "n_resamples": n_resamples,
        }

    if stat == "median":
        est = median(arr)
    else:
        est = sum(arr) / n

    if n == 1:
        return {
            "n": 1,
            "stat": stat,
            "estimate": round(est, 4),
            "ci_lo": round(est, 4),
            "ci_hi": round(est, 4),
            "confidence": confidence,
            "n_resamples": n_resamples,
        }

    # Check zero-variance fast path
    if max(arr) == min(arr):
        return {
            "n": n,
            "stat": stat,
            "estimate": round(est, 4),
            "ci_lo": round(est, 4),
            "ci_hi": round(est, 4),
            "confidence": confidence,
            "n_resamples": n_resamples,
        }

    rng = random.Random(seed)
    choices = rng.choices
    boots: List[float] = [0.0] * n_resamples
    inv_n = 1.0 / n

    if stat == "median":
        mid = n // 2
        is_odd = (n & 1) == 1
        for i in range(n_resamples):
            samp = choices(arr, k=n)
            samp.sort()
            boots[i] = samp[mid] if is_odd else 0.5 * (samp[mid - 1] + samp[mid])
    else:
        for i in range(n_resamples):
            boots[i] = sum(choices(arr, k=n)) * inv_n

    boots.sort()
    alpha = max(1e-6, min(0.5, (1.0 - confidence) * 0.5))
    lo = quantile(boots, alpha)
    hi = quantile(boots, 1.0 - alpha)
    return {
        "n": n,
        "stat": stat,
        "estimate": round(est, 4),
        "ci_lo": round(lo, 4),
        "ci_hi": round(hi, 4),
        "confidence": confidence,
        "n_resamples": n_resamples,
    }


def ols_slope(xs: Sequence[float], ys: Sequence[float]) -> float:
    """Ordinary least squares slope dy/dx (e.g., memory footprint leak slope MB/min)."""
    n = min(len(xs), len(ys))
    if n < 2:
        return 0.0
    mx = sum(xs[:n]) / n
    my = sum(ys[:n]) / n
    num = sum((xs[i] - mx) * (ys[i] - my) for i in range(n))
    den = sum((xs[i] - mx) ** 2 for i in range(n))
    if den <= 1e-12:
        return 0.0
    return num / den


def paired_wilcoxon_signed_rank(
    a: Sequence[float],
    b: Sequence[float],
    zero_tol: float = 1e-9,
) -> Dict[str, Any]:
    """
    Two-sided paired Wilcoxon signed-rank test on matched samples (a_i, b_i).
    Uses exact sign-flip enumeration for non-zero pairs n <= 12 (zero approximation error),
    and tie- + continuity-corrected normal approximation for n > 12.
    """
    n_pairs = min(len(a), len(b))
    if n_pairs == 0:
        return {
            "n_pairs": 0,
            "n_nonzero": 0,
            "w_plus": 0.0,
            "w_minus": 0.0,
            "w_stat": 0.0,
            "z_stat": None,
            "p_value": 1.0,
            "median_diff": None,
            "mean_diff": None,
            "rank_biserial_r": 0.0,
            "method": "empty",
        }

    diffs = [float(a[i]) - float(b[i]) for i in range(n_pairs)]
    mean_diff = sum(diffs) / n_pairs
    med_diff = median(diffs)

    nz = [d for d in diffs if abs(d) > zero_tol]
    n_nz = len(nz)
    if n_nz == 0:
        return {
            "n_pairs": n_pairs,
            "n_nonzero": 0,
            "w_plus": 0.0,
            "w_minus": 0.0,
            "w_stat": 0.0,
            "z_stat": 0.0,
            "p_value": 1.0,
            "median_diff": round(med_diff, 4),
            "mean_diff": round(mean_diff, 4),
            "rank_biserial_r": 0.0,
            "method": "all_tied",
        }

    # Assign average ranks to absolute differences (handling ties properly)
    indexed = sorted(enumerate(nz), key=lambda x: abs(x[1]))
    ranks = [0.0] * n_nz
    tie_groups: List[int] = []
    i = 0
    while i < n_nz:
        j = i + 1
        val_i = abs(indexed[i][1])
        while j < n_nz and abs(abs(indexed[j][1]) - val_i) <= zero_tol:
            j += 1
        avg_rank = 0.5 * ((i + 1) + j)
        for k in range(i, j):
            ranks[indexed[k][0]] = avg_rank
        t_size = j - i
        if t_size > 1:
            tie_groups.append(t_size)
        i = j

    w_plus = sum(ranks[k] for k in range(n_nz) if nz[k] > 0.0)
    w_minus = sum(ranks[k] for k in range(n_nz) if nz[k] < 0.0)
    total_rank_sum = n_nz * (n_nz + 1) * 0.5
    w_stat = min(w_plus, w_minus)
    rank_biserial = (w_plus - w_minus) / total_rank_sum if total_rank_sum > 0 else 0.0

    # Exact permutation p-value for n_nz <= 12 (<= 4096 states, instant!)
    if n_nz <= 12:
        # Enumerate all 2^n_nz sign assignments using DP over doubled integer ranks
        scaled = [int(round(r * 2.0)) for r in ranks]
        total_scaled = sum(scaled)
        target_lo = int(round(w_stat * 2.0))
        dp: Dict[int, int] = {0: 1}
        for sr in scaled:
            nxt: Dict[int, int] = {}
            for s_val, cnt in dp.items():
                nxt[s_val] = nxt.get(s_val, 0) + cnt
                nxt[s_val + sr] = nxt.get(s_val + sr, 0) + cnt
            dp = nxt
        total_states = 1 << n_nz
        extreme = sum(cnt for s_val, cnt in dp.items() if s_val <= target_lo or (total_scaled - s_val) <= target_lo)
        p_val = min(1.0, extreme / float(total_states))
        return {
            "n_pairs": n_pairs,
            "n_nonzero": n_nz,
            "w_plus": round(w_plus, 3),
            "w_minus": round(w_minus, 3),
            "w_stat": round(w_stat, 3),
            "z_stat": None,
            "p_value": round(p_val, 6),
            "median_diff": round(med_diff, 4),
            "mean_diff": round(mean_diff, 4),
            "rank_biserial_r": round(rank_biserial, 4),
            "method": "exact",
        }

    # Normal approximation with tie correction & continuity correction
    mean_w = n_nz * (n_nz + 1) * 0.25
    tie_corr = sum(t * (t * t - 1) for t in tie_groups) / 48.0
    var_w = (n_nz * (n_nz + 1) * (2 * n_nz + 1)) / 24.0 - tie_corr
    if var_w <= 1e-12:
        z_stat = 0.0
        p_val = 1.0
    else:
        # Continuity correction toward mean
        diff_w = abs(w_plus - mean_w)
        z_stat = max(0.0, diff_w - 0.5) / math.sqrt(var_w)
        if w_plus < mean_w:
            z_stat = -z_stat
        p_val = math.erfc(abs(z_stat) / math.sqrt(2.0))

    return {
        "n_pairs": n_pairs,
        "n_nonzero": n_nz,
        "w_plus": round(w_plus, 3),
        "w_minus": round(w_minus, 3),
        "w_stat": round(w_stat, 3),
        "z_stat": round(z_stat, 4),
        "p_value": round(min(1.0, max(0.0, p_val)), 6),
        "median_diff": round(med_diff, 4),
        "mean_diff": round(mean_diff, 4),
        "rank_biserial_r": round(rank_biserial, 4),
        "method": "normal_approx_tie_corrected",
    }


def pairwise_head_to_head_matrix(
    players_clip_scores: Dict[str, Dict[str, float]],
    tie_margin: float = 1.0,
) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """
    Compute full N x N pairwise head-to-head comparison matrix.
    For every pair (A, B), compares scores STRICTLY over codecs supported by BOTH A and B.
    """
    pids = sorted(players_clip_scores.keys())
    matrix: Dict[str, Dict[str, Dict[str, Any]]] = {p: {} for p in pids}

    for pa in pids:
        scores_a = players_clip_scores[pa]
        for pb in pids:
            if pa == pb:
                matrix[pa][pb] = {
                    "common_count": len(scores_a),
                    "score_a": round(sum(scores_a.values()) / len(scores_a), 2) if scores_a else None,
                    "score_b": round(sum(scores_a.values()) / len(scores_a), 2) if scores_a else None,
                    "delta": 0.0,
                    "wins_a": 0,
                    "wins_b": 0,
                    "ties": len(scores_a),
                    "wilcoxon_p": 1.0,
                    "significant_05": False,
                }
                continue

            scores_b = players_clip_scores[pb]
            shared = sorted(set(scores_a.keys()) & set(scores_b.keys()))
            if not shared:
                matrix[pa][pb] = {
                    "common_count": 0,
                    "score_a": None,
                    "score_b": None,
                    "delta": None,
                    "wins_a": 0,
                    "wins_b": 0,
                    "ties": 0,
                    "wilcoxon_p": 1.0,
                    "significant_05": False,
                }
                continue

            va = [scores_a[cid] for cid in shared]
            vb = [scores_b[cid] for cid in shared]
            mean_a = sum(va) / len(va)
            mean_b = sum(vb) / len(vb)
            wins_a = sum(1 for x, y in zip(va, vb) if (x - y) > tie_margin)
            wins_b = sum(1 for x, y in zip(va, vb) if (y - x) > tie_margin)
            ties = len(shared) - wins_a - wins_b
            wtest = paired_wilcoxon_signed_rank(va, vb)
            matrix[pa][pb] = {
                "common_count": len(shared),
                "score_a": round(mean_a, 2),
                "score_b": round(mean_b, 2),
                "delta": round(mean_a - mean_b, 2),
                "wins_a": wins_a,
                "wins_b": wins_b,
                "ties": ties,
                "wilcoxon_p": wtest["p_value"],
                "rank_biserial_r": wtest["rank_biserial_r"],
                "significant_05": bool(wtest["p_value"] < 0.05),
            }
    return matrix


def dirichlet_weight_sensitivity(
    player_component_scores: Dict[str, Dict[str, float]],
    base_weights: Dict[str, float],
    *,
    n_draws: int = 1000,
    concentration: float = 20.0,
    seed: int = DEFAULT_SEED,
) -> Dict[str, Any]:
    """
    1,000-draw Dirichlet weight-sensitivity analysis.

    Draws weight vectors w ~ Dirichlet(concentration * base_weights) using exact
    Gamma variates (pure Python stdlib `random.gammavariate`), computes composite scores
    for every player on every draw, and measures `rank_stability_pct` (fraction of draws
    retaining the player's baseline rank) plus `rank_1_pct` and 95% score band.
    """
    comp_keys = [k for k, w in base_weights.items() if float(w) > 0.0]
    pids = list(player_component_scores.keys())
    if not comp_keys or not pids:
        return {"n_draws": n_draws, "concentration": concentration, "players": {}}

    w_sum = sum(float(base_weights[k]) for k in comp_keys)
    norm_w = [float(base_weights[k]) / w_sum for k in comp_keys]
    alphas = [max(0.25, concentration * w) for w in norm_w]

    # Baseline scores & ranks
    mat: Dict[str, List[float]] = {
        pid: [float(player_component_scores[pid].get(k, 0.0)) for k in comp_keys]
        for pid in pids
    }

    def _rank_for_weights(ws: Sequence[float]) -> Tuple[Dict[str, float], Dict[str, int]]:
        sc = {pid: sum(mat[pid][j] * ws[j] for j in range(len(ws))) for pid in pids}
        ordered = sorted(pids, key=lambda p: (-round(sc[p], 6), p))
        rk = {p: idx + 1 for idx, p in enumerate(ordered)}
        return sc, rk

    base_scores, base_ranks = _rank_for_weights(norm_w)

    rank_counts: Dict[str, Dict[int, int]] = {pid: {} for pid in pids}
    draw_scores: Dict[str, List[float]] = {pid: [] for pid in pids}
    same_as_base: Dict[str, int] = {pid: 0 for pid in pids}
    rank1_hits: Dict[str, int] = {pid: 0 for pid in pids}

    rng = random.Random(seed)
    gammav = rng.gammavariate

    for _ in range(n_draws):
        raw_g = [gammav(a, 1.0) for a in alphas]
        tot_g = sum(raw_g)
        if tot_g <= 0.0:
            ws = norm_w
        else:
            ws = [g / tot_g for g in raw_g]
        sc, rk = _rank_for_weights(ws)
        for pid in pids:
            r = rk[pid]
            draw_scores[pid].append(sc[pid])
            rank_counts[pid][r] = rank_counts[pid].get(r, 0) + 1
            if r == base_ranks[pid]:
                same_as_base[pid] += 1
            if r == 1:
                rank1_hits[pid] += 1

    out_players: Dict[str, Dict[str, Any]] = {}
    for pid in sorted(pids, key=lambda p: (base_ranks[p], p)):
        ds = sorted(draw_scores[pid])
        dist = {str(r): round(100.0 * c / n_draws, 2) for r, c in sorted(rank_counts[pid].items())}
        out_players[pid] = {
            "base_rank": base_ranks[pid],
            "base_score": round(base_scores[pid], 2),
            "rank_stability_pct": round(100.0 * same_as_base[pid] / n_draws, 2),
            "rank_1_pct": round(100.0 * rank1_hits[pid] / n_draws, 2),
            "min_rank": min(rank_counts[pid].keys()),
            "max_rank": max(rank_counts[pid].keys()),
            "score_p025": round(quantile(ds, 0.025), 2),
            "score_p975": round(quantile(ds, 0.975), 2),
            "rank_distribution_pct": dist,
        }

    return {
        "n_draws": n_draws,
        "concentration": concentration,
        "seed": seed,
        "components": {k: round(norm_w[i], 4) for i, k in enumerate(comp_keys)},
        "players": out_players,
    }
