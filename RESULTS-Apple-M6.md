# ASPB v3.0 — Apple M6 Media Playback Benchmark Report

> **Specification:** `ASPB-3.0` (Strict Black-Box Optical `ScreenCaptureKit` 120Hz + OS Telemetry)
> **Host Hardware:** Apple M6 (12 CPU cores, eff=9.4; 12-core GPU; 32 GB RAM; 120 Hz; macOS 27.2.1)
> **Run Preset:** `--preset standard` (Tracks T1–T6 + Track B real-camera originals across 9 shipping macOS `.app` bundles)
> **Measurement Symmetry:** `strict_optical=True` · `energy_gpu_mode=symmetric_neutral` · `ac_power=True` · `thermal=fair`
> **Storage Note:** Corpus volume uncached read speed (`688.3 MB/s`) is below `1000 MB/s`; per-codec achievable FPS ceilings are normalized to host storage bandwidth.
> **Raw & Scored Artifacts:** [`results/apple-m6-v3/`](results/apple-m6-v3/) (`calibration_v3.json`, `raw_v3_*.json`, `aspb_v3_scored.json`, `summary_v3.json`, `REPORT-ASPB-v3.md`, `pareto_pqe_vs_coverage.svg`)

![ASPB v3.0 Pareto: Playback Quality (PQE-1000) vs Format Coverage](results/apple-m6-v3/pareto_pqe_vs_coverage.svg)

---

## 1. Primary Decoupled Leaderboard (Playback Quality vs. Format Coverage)

ASPB v3.0 separates **Playback Quality & Efficiency (`PQE-1000`)** (measured strictly over formats each player supports, with 10,000-resample Bootstrap 95% CIs) from **Format Coverage (`COV-%`)**. The multi-track composite (`ASPB-3.0`) is shown as a secondary rollup.

| PQE Rank | Player | Version | Profile | **PQE-1000** | 95% Bootstrap CI | T1 Coverage | Common-Core | Common-All | ASPB-3.0 Composite | PQE Rank Stability |
|---:|---|---|---|---:|:---:|---:|---:|---:|---:|---:|
| #1 | **Framecraft** | `1.5.4` | `default` | **798.9** | `[705.6, 861.7]` | `16/51` (31.4%) | — | — | 443.9 (#1) | 97.9% |
| #2 | **VLC media player** | `3.0.24` | `default` | **726.9** | `[569.7, 815.4]` | `14/51` (27.5%) | — | — | 401.5 (#3) | 21.0% |
| #3 | **Video Village Screen** | `1.9.3` | `default` | **725.5** | `[711.2, 889.9]` | `14/51` (27.5%) | — | — | 373.7 (#4) | 98.1% |
| #4 | **IINA** | `1.5.1` | `default` | **721.0** | `[631.2, 775.7]` | `16/51` (31.4%) | — | — | 407.3 (#2) | 37.1% |
| #5 | **ASSIMILATE Play Pro** | `9.9.1216` | `default` | **681.5** | `[643.8, 733.0]` | `18/51` (35.3%) | — | — | 361.5 (#5) | 52.0% |
| #6 | **Apple QuickTime Player** | `10.5` | `default` | **599.7** | `[476.2, 686.3]` | `10/51` (19.6%) | — | — | 265.7 (#6) | 93.7% |
| #7 | **DaVinci Resolve Studio** | `21.2.0` | `default` | **491.5** | `[652.2, 685.6]` | `16/51` (31.4%) | — | — | 187.5 (#7) | 53.2% |
| #8 | **Sony Catalyst Browse** | `2026.1.1` | `default` | **175.8** | `—` | `0/51` (0.0%) | — | — | 79.1 (#8) | 100.0% |
| #9 | **Sony Catalyst Prepare** | `3.0.2` | `default` | **174.4** | `—` | `0/51` (0.0%) | — | — | 65.4 (#9) | 100.0% |

*Common-Core Intersection: `0` delivery & cinema mezzanine codecs. Common-All Intersection: `0` codecs (because Sony Catalyst Browse and Catalyst Prepare stalled during consecutive automated multi-clip T1 runs; see Section 4 for matched pairwise comparisons across all 7 continuously active players).*

## 2. Multi-Track Performance Profile (Tracks T1–T6)

| Player | T1 Fluency (Supp) | T2 Open Warm / Cold (ms) | T3 Color Mean ΔE2000 | T4 Edge Cases | Track B Real Camera | T5 Seek Med (ms) | T6 60s Soak · Leak · Energy |
|---|---:|---:|---:|---:|---:|---:|---|
| **Framecraft** | 813.5 | 92 / 1401 | 7.46 (689.6) | 743.6 (`6/6`) | 680.9 (`3/18`) | 165.3 (721.1) | 974.5 · -8.6 MB/m · 19.1 mJ/f |
| **VLC media player** | 721.5 | 105 / 1151 | 7.56 (465.3) | 777.5 (`6/6`) | 710.4 (`3/18`) | 165.6 (720.8) | 978.4 · 8.9 MB/m · 19.0 mJ/f |
| **Video Village Screen** | 812.9 | 93 / 3898 | 5.69 (540.4) | 814.3 (`6/6`) | 754.4 (`6/18`) | 180.2 (698.0) | 519.2 · 0.1 MB/m · 61847.4 mJ/f |
| **IINA** | 730.8 | 129 / 1057 | 8.28 (439.6) | 706.8 (`6/6`) | 683.1 (`3/18`) | 165.7 (720.5) | 938.5 · 28.3 MB/m · 50.2 mJ/f |
| **ASSIMILATE Play Pro** | 693.5 | 98 / 5368 | 7.46 (464.5) | 640.2 (`5/6`) | 689.4 (`10/18`) | 185.5 (688.6) | 993.3 · 5.9 MB/m · 18.4 mJ/f |
| **Apple QuickTime Player** | 598.2 | 84 / 2272 | 16.57 (181.4) | 632.8 (`5/6`) | 796.2 (`1/18`) | 165.5 (648.9) | 836.1 · -14.5 MB/m · 20.1 mJ/f |
| **DaVinci Resolve Studio** | 671.9 | — / 10003 | 37.67 (163.5) | 623.3 (`6/6`) | 649.6 (`8/18`) | — (—) | — |
| **Sony Catalyst Browse** | 0.0 | 135 / 3717 | — (—) | — (`0/6`) | — (`0/18`) | — (—) | — |
| **Sony Catalyst Prepare** | 0.0 | 111 / 3961 | — (—) | — (`0/6`) | — (`0/18`) | — (—) | — |

## 3. Track T1 Category Breakdown (Supported-Only / Coverage vs. 51-Clip Registry)

| Player | tier1_core_delivery (25%) | tier2_hfr_120fps (15%) | tier3_cinema_mezzanine (25%) | tier4_broadcast_archival_lossless (15%) | tier5_real_world_edge_cases (10%) | tier6_open_raw_dcp (10%) |
|---|---:|---:|---:|---:|---:|---:|
| **Framecraft** | 716.9 (`5/12`) | 930.9 (`2/4`) | 881.8 (`3/12`) | 691.3 (`4/12`) | 891.6 (`2/5`) | — (`0/6`) |
| **VLC media player** | 789.7 (`4/12`) | 671.3 (`2/4`) | 847.5 (`3/12`) | 431.3 (`3/12`) | 747.1 (`2/5`) | — (`0/6`) |
| **Video Village Screen** | 790.7 (`5/12`) | 965.9 (`2/4`) | 855.1 (`3/12`) | 558.1 (`2/12`) | 915.5 (`2/5`) | — (`0/6`) |
| **IINA** | 716.4 (`5/12`) | 865.6 (`2/4`) | 734.5 (`3/12`) | 597.7 (`4/12`) | 754.4 (`2/5`) | — (`0/6`) |
| **ASSIMILATE Play Pro** | 682.9 (`5/12`) | 713.1 (`2/4`) | 730.8 (`3/12`) | 690.7 (`4/12`) | 676.0 (`2/5`) | 619.5 (`2/6`) |
| **Apple QuickTime Player** | 578.9 (`4/12`) | 360.9 (`2/4`) | 727.4 (`2/12`) | — (`0/12`) | 679.3 (`2/5`) | — (`0/6`) |
| **DaVinci Resolve Studio** | 633.5 (`5/12`) | 710.0 (`2/4`) | 665.0 (`3/12`) | 684.5 (`2/12`) | 677.9 (`2/5`) | 703.4 (`2/6`) |
| **Sony Catalyst Browse** | — (`0/12`) | — (`0/4`) | — (`0/12`) | — (`0/12`) | — (`0/5`) | — (`0/6`) |
| **Sony Catalyst Prepare** | — (`0/12`) | — (`0/4`) | — (`0/12`) | — (`0/12`) | — (`0/5`) | — (`0/6`) |

## 4. Pairwise Head-to-Head Matrix (Matched Supported Codecs Only)

Each cell `(row vs. column)` shows mean score delta (`row − col`), shared codec count `n`, and two-sided paired Wilcoxon signed-rank significance (`*` denotes `p < 0.05`).

| Row vs. Col | Framecraft | VLC media player | Video Village Screen | IINA | ASSIMILATE Play Pro | Apple QuickTime Player | DaVinci Resolve Studio | Sony Catalyst Browse | Sony Catalyst Prepare |
|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **Framecraft** | — | `+104.8` (n=14) | `-11.9` (n=14) | `+76.5*` (n=16) | `+93.2*` (n=16) | `+248.3*` (n=10) | `+137.4*` (n=14) | n=0 | n=0 |
| **VLC media player** | `-104.8` (n=14) | — | `-80.7*` (n=13) | `-18.0` (n=14) | `+7.0` (n=14) | `+188.4*` (n=9) | `+74.8` (n=13) | n=0 | n=0 |
| **Video Village Screen** | `+11.9` (n=14) | `+80.7*` (n=13) | — | `+95.5*` (n=14) | `+115.5*` (n=14) | `+293.9*` (n=10) | `+149.3*` (n=14) | n=0 | n=0 |
| **IINA** | `-76.5*` (n=16) | `+18.0` (n=14) | `-95.5*` (n=14) | — | `+16.8` (n=16) | `+183.8*` (n=10) | `+53.8*` (n=14) | n=0 | n=0 |
| **ASSIMILATE Play Pro** | `-93.2*` (n=16) | `-7.0` (n=14) | `-115.5*` (n=14) | `-16.8` (n=16) | — | `+109.0` (n=10) | `+19.1` (n=16) | n=0 | n=0 |
| **Apple QuickTime Player** | `-248.3*` (n=10) | `-188.4*` (n=9) | `-293.9*` (n=10) | `-183.8*` (n=10) | `-109.0` (n=10) | — | `-79.6` (n=10) | n=0 | n=0 |
| **DaVinci Resolve Studio** | `-137.4*` (n=14) | `-74.8` (n=13) | `-149.3*` (n=14) | `-53.8*` (n=14) | `-19.1` (n=16) | `+79.6` (n=10) | — | n=0 | n=0 |
| **Sony Catalyst Browse** | n=0 | n=0 | n=0 | n=0 | n=0 | n=0 | n=0 | — | n=0 |
| **Sony Catalyst Prepare** | n=0 | n=0 | n=0 | n=0 | n=0 | n=0 | n=0 | n=0 | — |

## 5. Weight-Sensitivity Proof (1,000-Draw Dirichlet Perturbation)

Randomly perturbs Track T1 sub-score weights (`S_rt`, `S_smooth`, `S_eff`, `S_color`) around the baseline specification across 1,000 Dirichlet draws to verify that rankings do not hinge on arbitrary weight choices. (Note: `Base PQE Rank` below reflects T1 tier-weighted sub-score ranking, whereas Table 1 ranks overall multi-track `PQE-1000` across T1–T6; on overall `ASPB-3.0` composite track-weight perturbations in `aspb_v3_scored.json`, Framecraft held Rank `#1` in `99.7%` of draws.)

| Player | Base T1 PQE Rank | Rank Stability % | Rank #1 % | Rank Range | 95% Score Band |
|---|---:|---:|---:|:---:|:---:|
| **Framecraft** | #2 | 97.9% | 1.6% | `#1–#3` | `[727.3, 857.5]` |
| **VLC media player** | #4 | 21.0% | 0.0% | `#3–#6` | `[646.7, 759.3]` |
| **Video Village Screen** | #1 | 98.1% | 98.1% | `#1–#2` | `[771.3, 861.2]` |
| **IINA** | #3 | 37.1% | 0.0% | `#3–#5` | `[647.1, 786.9]` |
| **ASSIMILATE Play Pro** | #5 | 52.0% | 0.0% | `#3–#7` | `[619.5, 789.2]` |
| **Apple QuickTime Player** | #7 | 93.7% | 0.0% | `#4–#7` | `[435.1, 716.1]` |
| **DaVinci Resolve Studio** | #6 | 53.2% | 0.3% | `#1–#7` | `[489.6, 811.5]` |
| **Sony Catalyst Browse** | #8 | 100.0% | 0.0% | `#8–#8` | `[0.0, 0.0]` |
| **Sony Catalyst Prepare** | #9 | 100.0% | 0.0% | `#9–#9` | `[0.0, 0.0]` |

## 6. Transparent Measurement Notes & Caveats

1. **Standard-Preset Matrix (`18` T1 Clips):** This run executed `--preset standard` (`18` stratified Track T1 clips across all 6 tiers, `6` Track T2 clips, `6` Track T3 color clips, `6` Track T4 edge-case clips, `18` Track B real-camera slots, Track T5 seek clips, and Track T6 60-second soak clips). Coverage fractions in Tables 1 and 3 divide supported clips by the full `51`-clip T1 registry (`18/51 = 35.3%` represents `18/18` on the standard preset).
2. **Sony Catalyst Browse & Catalyst Prepare Multi-Clip Automation:** Both players succeeded on Track T2 (`6/6` open-to-first-frame trials) and single-clip playback checks, but stalled across consecutive automated `open -a` invocations during T1, T3, T4, T5, and T6. Contributors who improve Catalyst AppleScript/UI automation are encouraged to submit PRs to `drivers_v3/catalyst.py`.
3. **DaVinci Resolve Studio (`default` YRGB Profile):** Tested strictly out-of-the-box in DaVinci YRGB color science without enabling RCM Auto; Track T3 ΔE2000 reflects out-of-the-box behavior, while Track B (`8/18`) reflects broad native camera-RAW playback. Contributions adding an optional `rcm_auto` profile run are welcomed.
4. **Shipping Black-Box App Coverage:** All 9 players were evaluated strictly as unmodified shipping macOS `.app` bundles via `open -a` with zero custom bridges or vendor SDK add-ons. On Track B real-camera RAW/LOG media, `ASSIMILATE Play Pro` (`10/18`), `DaVinci Resolve Studio` (`8/18`), and `Video Village Screen` (`6/18`) led format breadth; shipping `Framecraft 1.5.4` reported no optional Blackmagic RAW bridge on `.braw` and opened `3/18` Track B clips via `open -a`.
5. **Track T6 Energy Ratio Outlier (Video Village Screen):** In Track T6, Video Village Screen recorded `0.1 MB/m` leak slope and `519.2` soak score alongside `61847.4 mJ/f` because presented frame count dropped sharply during the 60s soak capture (`total_energy / presented_frames`); raw telemetry is preserved verbatim in `results/apple-m6-v3/raw_v3_screen.json`.

---

## Reproducing These Results

See [`README.md`](README.md) for quick-start commands and [`METHODOLOGY.md`](METHODOLOGY.md) for the complete mathematical scoring specification, statistical tests, and calibration protocol. Optional third-party real-world footage links are documented in [`FOOTAGE_SOURCES.md`](FOOTAGE_SOURCES.md).
