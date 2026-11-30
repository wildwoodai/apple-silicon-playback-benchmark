# Apple Silicon Playback Benchmark (`ASPB v3.0`)

An open-source, MIT-licensed, strictly **black-box** benchmark suite for objectively measuring real-world video playback performance, responsiveness, colorimetric accuracy, A/V synchronization, sustained stability, and energy efficiency across macOS video players on Apple Silicon.

> **Zero Video Files Policy:** This repository contains **no video, audio, RAW, or proxy media files**. Track A synthetic clips are generated deterministically on your own machine (`generate_corpus_v3.py`), and optional Track B / Track T3 real-world clips are referenced strictly via original third-party URLs in [`FOOTAGE_SOURCES.md`](FOOTAGE_SOURCES.md) and [`footage_manifest.json`](footage_manifest.json).

---

## Why `ASPB v3.0`?

Most media-player comparisons rely on subjective visual checks, silent short clips, single-trial runs, or player-internal telemetry that cannot be verified externally. `ASPB v3.0` establishes a reproducible, vendor-neutral measurement standard:

- **Strict Black-Box Shipping-App Parity:** Every player is launched solely as its unmodified shipping macOS `.app` bundle (or standard public CLI) and measured through the **exact same external probe** — zero private libraries, zero internal player counters, and zero player-specific privileges.
- **120 Hz External Optical & Audio Verification (`ScreenCaptureKit`):** A single unified Swift probe (`macos_sck_probe_v3.swift`) captures each player's window at up to 120 Hz for both video (`.screen`, SDR `BGRA8` and HDR `RGBA16F` extended-linear EDR) and app-isolated audio (`.audio`) on the identical `CMTime` host clock.
- **Decoupled Pareto Reporting (`PQE-1000` vs. `COV-%`):** Format support coverage (`COV-%`) is reported **separately** from playback quality and efficiency (`PQE-1000`), alongside `Common-Core` intersections and an `N × N` pairwise head-to-head Wilcoxon matrix so narrow lightweight players, pro review players, and full NLEs are compared fairly.
- **6 Modular Benchmark Tracks (T1–T6):**
  1. **T1 — Steady-State Core Fluency (`6.0 s`, `N = 3` trials, audio active):** Real-time attainment (linear `S_rt`), quadrature optical frame-pacing jitter with explicit `>250 ms` freeze/stall penalties, hybrid `ri_phys_footprint` memory fairness (50% absolute + 50% incremental clip delta), and unprivileged GPU/system energy efficiency (`libIOReport` + `IOKit SystemLoad`). Synthetic open-RAW fixtures are capped at `<= 10%` of T1 weight.
  2. **T2 — Cold (`N = 2`) & Warm (`N = 3`) Open-to-First-Frame Latency:** External 120 Hz optical timing (`t_launch → t_first_nonblack` and `t_first_motion`) across a stratified multi-codec panel.
  3. **T3 — Objective Optical Color & Auto-LOG/HDR Fidelity (`ASPB-PATCH-v3`, CIE ΔE2000):** Calibrated 12-patch Macbeth-style color strip + 6-step gray ramp embedded inside the video frame, scored via CIEDE2000 (`ΔE00`), gray-axis neutrality, and transfer RMSE across Rec.709, BT.601, Full-Range, S-Log3, HDR10 PQ (with `RGBA16F` EDR headroom verification), HLG, and multi-brand real camera LOG originals.
  4. **T4 — Real-World Stress, A/V Sync & Track B Camera Originals:** Muxed AAC + 5.1/8-channel 24-bit PCM flash-beep A/V sync via `ScreenCaptureKit` `.audio`, ProRes 4444 Alpha matte, VFR (`24↔60 fps`), odd-dimension (`1918×1078`), anamorphic DAR (`1440×1080`), 360° spherical, plus first-class multi-player Track B scoring on real third-party camera originals (including Blackmagic RAW, RED R3D, Nikon N-RAW, Sony X-OCN, ARRI, Canon, and Apple ProRes RAW).
  5. **T5 — Interactive Random-Access Seek Latency:** `10.0 s` Long-GOP (`GOP = 120`) and All-Intra barcode clips measuring 5 deterministic forward-seek jumps (`keydown → first new barcode frame` in ms, landing accuracy in frames, and post-seek clean-decode verification).
  6. **T6 — 60-Second Sustained Soak, Thermal, Memory-Leak & Energy Stability:** Continuous 60-second heavy 4K60 streams sampled at 1 Hz for FPS retention, `ri_phys_footprint` memory-leak slope (`MB/min`), stall events (`>250 ms`), `ProcessInfo.thermalState`, `libIOReport` GPU Watts, and `IOKit SystemLoad` ΔWatts (`mJ/frame`).
- **Publication-Grade Statistics (Zero External Python Dependencies):** Pure Python 3 standard library implementation of **10,000-resample seeded Bootstrap 95% confidence intervals**, **paired Wilcoxon signed-rank tests**, and **1,000-draw Dirichlet weight-sensitivity analysis** (`rank_stability_pct`).

---

## Tested macOS Video Players

The reference Apple Silicon leaderboard evaluates 9 unmodified shipping macOS video applications (listed alphabetically):

- **Apple QuickTime Player** (`10.5`)
- **ASSIMILATE Play Pro** (`9.9.1216`)
- **DaVinci Resolve Studio** (`21.2.0`, `default` YRGB profile)
- **Framecraft** (`1.5.4`)
- **IINA** (`1.5.1`)
- **Sony Catalyst Browse** (`2026.1.1`)
- **Sony Catalyst Prepare** (`3.0.2`)
- **Video Village Screen** (`1.9.3`)
- **VLC media player** (`3.0.24`)

Community drivers for additional players (e.g., `mpv`, `Infuse`, `Elmedia Player`, `Movist Pro`) are welcomed — see [`CONTRIBUTING.md`](CONTRIBUTING.md).

---

## Reference Results — Apple M6 (`--preset standard`, 9 Players)

> **Host Hardware:** Apple M6 (12 CPU cores, eff=9.4; 12-core GPU; 32 GB RAM; 120 Hz; macOS 27.2.1)
> **Measurement Symmetry:** `strict_optical=True` · `energy_gpu_mode=symmetric_neutral` · `ac_power=True` · `thermal=fair` · Corpus read `688.3 MB/s` (storage-normalized)

![ASPB v3.0 Pareto: Playback Quality (PQE-1000) vs Format Coverage](results/apple-m6-v3/pareto_pqe_vs_coverage.svg)

### Primary Decoupled Leaderboard (Playback Quality vs. Format Coverage)

| PQE Rank | Player | Version | Profile | **PQE-1000** | 95% Bootstrap CI | T1 Coverage (vs. 51-clip registry) | ASPB-3.0 Composite | T1 PQE Rank Stability |
|---:|---|---|---|---:|:---:|---:|---:|---:|
| #1 | **Framecraft** | `1.5.4` | `default` | **798.9** | `[705.6, 861.7]` | `16/51` (31.4%) | 443.9 (#1) | 97.9% |
| #2 | **VLC media player** | `3.0.24` | `default` | **726.9** | `[569.7, 815.4]` | `14/51` (27.5%) | 401.5 (#3) | 21.0% |
| #3 | **Video Village Screen** | `1.9.3` | `default` | **725.5** | `[711.2, 889.9]` | `14/51` (27.5%) | 373.7 (#4) | 98.1% |
| #4 | **IINA** | `1.5.1` | `default` | **721.0** | `[631.2, 775.7]` | `16/51` (31.4%) | 407.3 (#2) | 37.1% |
| #5 | **ASSIMILATE Play Pro** | `9.9.1216` | `default` | **681.5** | `[643.8, 733.0]` | `18/51` (35.3%) | 361.5 (#5) | 52.0% |
| #6 | **Apple QuickTime Player** | `10.5` | `default` | **599.7** | `[476.2, 686.3]` | `10/51` (19.6%) | 265.7 (#6) | 93.7% |
| #7 | **DaVinci Resolve Studio** | `21.2.0` | `default` | **491.5** | `[652.2, 685.6]` | `16/51` (31.4%) | 187.5 (#7) | 53.2% |
| #8 | **Sony Catalyst Browse** | `2026.1.1` | `default` | **175.8** | `—` | `0/51` (0.0%) | 79.1 (#8) | 100.0% |
| #9 | **Sony Catalyst Prepare** | `3.0.2` | `default` | **174.4** | `—` | `0/51` (0.0%) | 65.4 (#9) | 100.0% |

### Multi-Track Performance Profile (Tracks T1–T6 + Track B)

| Player | T1 Fluency (Supp) | T2 Open Warm / Cold (ms) | T3 Color Mean ΔE2000 | T4 Edge Cases | Track B Real Camera | T5 Seek Med (ms) | T6 60s Soak · Leak · Energy |
|---|---:|---:|---:|---:|---:|---:|---|
| **Framecraft** | 813.5 (`16/18`) | 92 / 1401 | 7.46 (689.6) | 743.6 (`6/6`) | 680.9 (`3/18`) | 165.3 (721.1) | 974.5 · -8.6 MB/m · 19.1 mJ/f |
| **VLC media player** | 721.5 (`14/18`) | 105 / 1151 | 7.56 (465.3) | 777.5 (`6/6`) | 710.4 (`3/18`) | 165.6 (720.8) | 978.4 · 8.9 MB/m · 19.0 mJ/f |
| **Video Village Screen** | 812.9 (`14/18`) | 93 / 3898 | 5.69 (540.4) | 814.3 (`6/6`) | 754.4 (`6/18`) | 180.2 (698.0) | 519.2 · 0.1 MB/m · 61847.4 mJ/f |
| **IINA** | 730.8 (`16/18`) | 129 / 1057 | 8.28 (439.6) | 706.8 (`6/6`) | 683.1 (`3/18`) | 165.7 (720.5) | 938.5 · 28.3 MB/m · 50.2 mJ/f |
| **ASSIMILATE Play Pro** | 693.5 (`18/18`) | 98 / 5368 | 7.46 (464.5) | 640.2 (`5/6`) | 689.4 (`10/18`) | 185.5 (688.6) | 993.3 · 5.9 MB/m · 18.4 mJ/f |
| **Apple QuickTime Player** | 598.2 (`10/18`) | 84 / 2272 | 16.57 (181.4) | 632.8 (`5/6`) | 796.2 (`1/18`) | 165.5 (648.9) | 836.1 · -14.5 MB/m · 20.1 mJ/f |
| **DaVinci Resolve Studio** | 671.9 (`16/18`) | — / 10003 | 37.67 (163.5) | 623.3 (`6/6`) | 649.6 (`8/18`) | — (—) | — |
| **Sony Catalyst Browse** | 0.0 (`0/18`) | 135 / 3717 | — (—) | — (`0/6`) | — (`0/18`) | — (—) | — |
| **Sony Catalyst Prepare** | 0.0 (`0/18`) | 111 / 3961 | — (—) | — (`0/6`) | — (`0/18`) | — (—) | — |

**Key Measurement Caveats:**
- **Standard preset (`18` stratified T1 clips):** T1 Coverage percentages divide supported clips against the full `51`-clip T1 registry; out of the `18` evaluated `--preset standard` T1 clips, ASSIMILATE Play Pro decoded `18/18`, Framecraft / IINA / DaVinci Resolve decoded `16/18`, VLC / Video Village Screen decoded `14/18`, and QuickTime Player decoded `10/18`.
- **Sony Catalyst Browse & Catalyst Prepare:** Both completed Track T2 (`6/6` clips, `111–135 ms` warm / `3.7–4.0 s` cold) and single-clip live tests, but stalled under consecutive automated multi-clip `open -a` invocations in T1/T3/T4/T5/T6. See the Pairwise Head-to-Head Matrix in [`RESULTS-Apple-M6.md`](RESULTS-Apple-M6.md) for matched-codec comparisons across all 7 active players.
- **DaVinci Resolve Studio (`default` profile):** Evaluated out-of-the-box in default DaVinci YRGB color management rather than RCM Auto; Track T3 color scores reflect out-of-the-box behavior, while Track B reflects broad native RAW coverage (`8/18`).
- **Shipping `.app` black-box coverage:** Every player was launched strictly as its unmodified shipping macOS bundle (`open -a`). On Track B real-camera RAW/LOG originals, `ASSIMILATE Play Pro` (`10/18`), `DaVinci Resolve Studio` (`8/18`), and `Video Village Screen` (`6/18`) achieved the broadest black-box coverage; shipping `Framecraft 1.5.4` reported no optional Blackmagic RAW bridge on `.braw` and opened `3/18` Track B clips via `open -a`.

Full Track T1 category tables, `N × N` pairwise Wilcoxon significance matrix, 1,000-draw Dirichlet weight-sensitivity diagnostics, and raw per-player JSON telemetry are published in [`RESULTS-Apple-M6.md`](RESULTS-Apple-M6.md) and [`results/apple-m6-v3/`](results/apple-m6-v3/).

---

## Quick Start

### Prerequisites

- macOS 13+ on Apple Silicon (M1 / M2 / M3 / M4 / M5 / M6 family)
- Xcode Command Line Tools (`swiftc`, `clang++`)
- Python 3.10+ (standard library only — **zero `pip install` required**)
- FFmpeg / ffprobe (`brew install ffmpeg`, or set `ASPB_FFMPEG_BIN=/path/to/ffmpeg`)
- macOS Privacy permissions granted to your terminal app:
  - **Screen & System Audio Recording** (`ScreenCaptureKit`)
  - **Accessibility** (`CGEvent` transport/seek input)

### 1. Generate Deterministic Track A Synthetic Corpus

```bash
python3 generate_corpus_v3.py --output-dir ./corpus/v3 --tracks T1,T2,T3,T4,T5,T6
```

Generates all deterministic Track A clips with embedded `ASPB-BARCODE-v1` frame IDs, `ASPB-PATCH-v3` color strips, and active audio tracks (48 kHz AAC / 24-bit PCM).

### 2. Calibrate Host Hardware

```bash
python3 calibrate_hardware_v3.py --media-dir ./corpus/v3 --output ./work/calibration_v3.json
```

Measures host CPU decode throughput, Metal pipeline baseline, `ScreenCaptureKit` capture quantization floor (`q_cal`), idle GPU utilization, idle system power (`SystemLoad`), display EDR headroom, and corpus storage throughput.

### 3. (Optional) Verify User-Downloaded Track B / T3 Third-Party Footage

Download third-party camera originals directly from the original publishers listed in [`FOOTAGE_SOURCES.md`](FOOTAGE_SOURCES.md), then verify coverage locally:

```bash
python3 scripts/verify_footage.py --footage-dir ~/aspb-real-footage
python3 scripts/verify_footage.py --footage-dir ~/aspb-real-footage --check-sha256
```

### 4. Run the Benchmark, Score & Generate Report

```bash
python3 run_benchmark_v3.py \
  --preset standard \
  --tracks T1,T2,T3,T4,T5,T6 \
  --players framecraft,iina,screen,vlc,assimilate,quicktime,resolve,catalyst_browse,catalyst_prepare \
  --corpus-dir ./corpus/v3 \
  --real-footage-dir ~/aspb-real-footage \
  --footage-manifest ./footage_manifest.json \
  --calibration ./work/calibration_v3.json \
  --trials 3 \
  --output-dir ./work/results_v3

python3 scoring_v3.py \
  --calibration ./work/calibration_v3.json \
  --inputs ./work/results_v3/raw_v3_*.json \
  --output ./work/results_v3/aspb_v3_scored.json

python3 report_v3.py \
  --input ./work/results_v3/aspb_v3_scored.json \
  --md-out ./work/results_v3/REPORT-ASPB-v3.md \
  --summary-json ./work/results_v3/summary_v3.json \
  --svg-out ./work/results_v3/pareto_pqe_vs_coverage.svg
```

### 5. Run Unit & Repository Hygiene Tests

```bash
python3 -m unittest discover -s tests -v
python3 tests/test_repo_hygiene.py --dir .
```

---

## Documentation

- [`RESULTS-Apple-M6.md`](RESULTS-Apple-M6.md) — Complete Apple M6 9-player report, pairwise Wilcoxon matrix, and Dirichlet sensitivity analysis.
- [`METHODOLOGY.md`](METHODOLOGY.md) — Complete mathematical specification, probe design, scoring formulas, statistical tests, and cross-platform roadmap.
- [`FOOTAGE_SOURCES.md`](FOOTAGE_SOURCES.md) — Third-party public URLs, attributions, link verification status, and caveats (zero hosted media).
- [`footage_manifest.json`](footage_manifest.json) — Machine-readable manifest for `scripts/verify_footage.py`.
- [`CONTRIBUTING.md`](CONTRIBUTING.md) — How to add player drivers, submit hardware results, and maintain strict benchmark hygiene.
- [`LICENSE`](LICENSE) — MIT License.
