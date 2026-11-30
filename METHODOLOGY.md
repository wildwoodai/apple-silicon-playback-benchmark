# ASPB v3.0 — Benchmark Methodology & Mathematical Specification

This document specifies the instrumentation, corpus design, scoring mathematics, statistical validation, and reproducibility rules for **Apple Silicon Playback Benchmark (`ASPB v3.0`)**.

> **Provenance & Conflict-of-Interest Disclosure:** `ASPB v3.0` is maintained and published under the MIT license by the developers of Framecraft; to eliminate harness asymmetry, every player—including Framecraft—is measured solely as an unmodified shipping `.app` bundle through the identical external macOS `ScreenCaptureKit` and OS telemetry probe, with decoupled quality vs. coverage reporting and open community pull requests.

---

## 1. Core Invariants & Black-Box Measurement Boundary

1. **Shipping `.app` Bundles Only:** Every evaluated player is launched strictly as its unmodified, publicly distributed macOS `.app` bundle (or standard public CLI binary) via standard OS launch mechanisms (`open -a` / executable + file argument) and OS input events (`CGEvent`). No internal shared libraries, debug APIs, hidden configuration flags, or self-reported player FPS/jitter counters are ever used for scoring.
2. **Uniform External Telemetry (`macos_sck_probe_v3.swift`):** Every player is observed through one identical external instrumentation stack:
   - **120 Hz Optical Capture (`ScreenCaptureKit` `.screen`):** Captures the target player window at up to 120 Hz in `BGRA8` (SDR) or extended-linear `RGBA16F` (`kCVPixelFormatType_64RGBAHalf`) for HDR EDR verification.
   - **App-Isolated Audio Capture (`ScreenCaptureKit` `.audio`):** Captures the target application's audio output on the exact same `CMTime` host clock as `.screen`, enabling zero-driver A/V sync offset/drift measurement and audio-presence verification.
   - **Process-Tree OS Telemetry:** Samples the player and all child processes (`proc_listchildpids` + `proc_pid_rusage(RUSAGE_INFO_V6)`) for CPU%, true physical memory footprint (`ri_phys_footprint`), idle baseline delta, instruction/cycle counters, and `ProcessInfo.thermalState`.
   - **Unprivileged Power & GPU Telemetry (Zero `sudo`):** Reads Apple Silicon `libIOReport.dylib` (`Energy Model / GPU Energy` in nanojoules → GPU Watts and `mJ/frame`), `IOKit AppleSmartBattery PowerTelemetryData` (`SystemLoad` in mW → whole-system ΔWatts over calibrated idle baseline), and `IOAccelerator` GPU utilization delta over calibrated idle `SCStream` overhead.
3. **Anti-Cheat Content & Optical Barcode Verification:**
   - Every Track A synthetic frame carries full-frame high-entropy procedural motion, deterministic film grain, and an `ASPB-BARCODE-v1` top-left 24-cell (15-bit frame ID + 1-bit odd parity + sync bars) optical barcode.
   - If optical barcode lock fails on a clip lacking a barcode (such as Track B camera originals), standardized perceptual-hash frame-motion detection (`optical_visual_hash`) is used and explicitly tagged; clips that fail to display verifiable video motion are scored as `unsupported` / `unverified`.
4. **Audio Active Everywhere:** Delivery and cinema mezzanine clips include muxed 48 kHz stereo AAC or 24-bit multi-channel PCM audio. Drivers must **not** pass audio-muting or audio-disabling flags (`--no-audio`, `--mpv-mute=yes`, etc.) so CoreAudio clock pacing and audio decoding run fairly across all players.
5. **Multi-Trial Cache & Order Control:** Runs execute `N = 3` warm-cache trials (with deterministic pre-read) for steady-state and warm-open tracks, and `N = 2` cold-launch trials (full app quit + cooldown) for cold-open latency, interleaved across players to neutralize thermal drift.

---

## 2. Host Hardware & Optical Calibration (`calibrate_hardware_v3.py`)

Before running players, `calibrate_hardware_v3.py` establishes host-normalized reference baselines ($H_M$) and records environment disclosures:

- **Hardware Decode & Compute Ceilings:** Measures single- and multi-stream decode headroom (`FPS_ceil`), CPU reference cost $C_{\text{cpu}}(H_M, c)$, Metal RGBA16F shader throughput, and effective CPU core count (weighting performance and efficiency cores).
- **Optical Quantization Floor ($q_{\text{cal}}$):** Measures actual `ScreenCaptureKit` capture timestamp quantization against a `CVDisplayLink`-paced reference window (fallback $q_{\text{cal}} = 0.5 \cdot 1000 / F_{\text{capture}}$).
- **Idle Telemetry Baselines:** Records idle `SCStream` `IOAccelerator` GPU utilization (`gpu_idle_scstream`), idle `IOReport` GPU Watts, and idle `IOKit SystemLoad` mW so active deltas subtract probe overhead uniformly.
- **Environment Pre-Flight Disclosure:** Records AC power status, initial `ProcessInfo.thermalState`, display color space and EDR headroom, and sequential read speed (`MB/s`) of the corpus volume (emitting a warning if `< 1000 MB/s` could bottleneck high-bitrate mezzanine/RAW streams).

---

## 3. Benchmark Tracks (T1–T6)

### Track T1 — Steady-State Core Fluency (`6.0 s`, `N = 3`, Audio Active)

Evaluates sustained real-time decode, frame pacing, resource efficiency, and color fidelity across six balanced format tiers (synthetic open-RAW fixtures strictly capped at `<= 10%` of T1 weight so niche synthetic headers cannot dominate rankings):

| Tier | Representative Formats | Weight |
|---|---|---:|
| `tier1_core_delivery` | H.264 (8b 4:2:0 Long-GOP & All-Intra, 10b 4:2:2), HEVC (8b, 10b 4:2:2, S-Log3, HDR10 PQ, HLG), AV1 (8b, 10b HDR10), VP9 (8b, 10b) — 4K60, audio muxed | `0.25` |
| `tier2_hfr_120fps` | 4K120 ProMotion stress across H.264 8b, HEVC 10b HDR10, HEVC 10b 4:2:2 S-Log3, ProRes 422 HQ | `0.15` |
| `tier3_cinema_mezzanine` | ProRes 422 Proxy/LT/Std/HQ/4444/4444 XQ 4K60, DNxHR LB/SQ/HQ/HQX/444 4K60, DNxHD 1080p25 MXF (24-bit PCM) | `0.25` |
| `tier4_broadcast_archival_lossless` | HEVC 10b 8K30, CineForm (10b 4:2:2, 12b RGBA), FFV1 v3 (10b, 16b RGB), JPEG 2000 (MOV/MXF), SMPTE VC-2 (10b 4:2:2, 12b 4:4:4), Ut Video (8b, 10b `UQY2`), MJPEG | `0.15` |
| `tier5_real_world_edge_cases` | VFR MP4 (`24↔60 fps`), Interlaced `1080i59.94`, Anamorphic `1440×1080` (`DAR 16:9`), ProRes 4444 Alpha matte, 360° equirectangular | `0.10` |
| `tier6_open_raw_dcp` | Unencrypted SMPTE DCP (2K/4K 12b X'Y'Z' + 5.1 PCM), CinemaDNG (Uncompressed & LJPEG), open-spec RAW fixtures | `0.10` |

### Track T2 — Cold & Warm Open-to-First-Frame Latency

Uses `macos_sck_probe_v3 --mode watch-open` at 120 Hz across a stratified multi-codec panel:
- **`t_first_frame_ms`:** Elapsed ms from `t_launch` (immediately before issuing file open) to the first decoded non-black video frame inside the player viewport.
- **`t_first_motion_ms`:** Elapsed ms to the second distinct video frame (confirming active playback start rather than a frozen poster frame).
- **Two regimes:** Warm app / warm cache (`N = 3`) and Cold app launch after clean quit (`N = 2`).
- **Score ($S_{\text{open}} \in [0, 1]$):**
  $$S_{\text{open}} = \exp\!\left(-0.65 \cdot \max\!\left(0,\; \ln\frac{t_{\text{med}}}{t_{\text{ref}}}\right)\right)$$
  with calibrated references $t_{\text{ref,warm}} = 150\text{ ms}$ (delivery) / $300\text{ ms}$ (heavy mezzanine/RAW) and $t_{\text{ref,cold}} = 600\text{ ms}$.

### Track T3 — Objective Optical Color & Auto-LOG/HDR Fidelity (`ASPB-PATCH-v3`)

Replaces coarse luma-span heuristics with objective optical colorimetry:
- **Embedded 12-Patch ColorChecker + 6-Step Gray Ramp (`ASPB-PATCH-v3`):** Anchored cleanly relative to the locked `ASPB-BARCODE-v1` viewport geometry (grain-free patch interiors, immune to window chrome/letterboxing). Patches verify black/white levels, limited-vs-full range (`tv` vs `pc`), BT.601-vs-BT.709 matrix accuracy, R/B channel order, Macbeth primaries/skin tones, and HDR specular headroom (`RGBA16F` EDR `> 1.0` on XDR displays).
- **Synthetic Suite:** Rec.709 SDR (8-bit & 10-bit), BT.601 matrix, Full-Range vs. Limited-Range, S-Log3 (`NonRealTimeMeta`), HDR10 PQ (BT.2020), and BT.2100 HLG.
- **Multi-Brand Real Camera LOG Track (Track B):** Evaluates genuine third-party camera originals (linked in [`FOOTAGE_SOURCES.md`](FOOTAGE_SOURCES.md)) spanning Sony S-Log3, Canon Log 2 & 3, Fujifilm F-Log & F-Log2, Panasonic V-Log, Nikon N-Log, DJI D-Log, Apple Log, ARRI LogC3 & LogC4, RED Log3G10, and Blackmagic Film Gen 5 against reference Rec.709 transforms.
- **Continuous CIEDE2000 Score ($S_{\text{color}} \in [0, 1]$):**
  $$S_{\text{color}} = \exp\!\left(-0.08 \cdot \max\!\left(0,\; \overline{\Delta E}_{00} - 2.0\right)\right) \cdot \exp\!\left(-0.12 \cdot \max\!\left(0,\; \Delta E_{\text{gray,max}} - 3.0\right)\right)$$
  Catches channel swaps, Bayer color casts, matrix errors, range shifts, and unconverted LOG/PQ streams directly from rendered pixels.

### Track T4 — Real-World Stress, A/V Sync & Track B Camera Originals

- **A/V Sync & Multi-Channel Audio (`ASPB-AVSYNC-v1`):** Uses `ScreenCaptureKit` simultaneous `.screen` + `.audio` capture on flash-beep clips (4K60 + 2ch AAC, 4K60 + 8ch 24-bit PCM, 4K24 + 5.1 surround) to verify non-silent audio output, median A/V sync offset (`av_offset_median_ms`), and sync jitter (`av_offset_jitter_ms`):
  $$S_{\text{av}} = \begin{cases} 0.0 & \text{if audio silent/dropped} \\ \exp\!\left(-0.025 \cdot \max(0,\; |\text{av\_offset\_ms}| - 16.7)\right) \cdot \exp\!\left(-0.04 \cdot \max(0,\; \text{av\_jitter\_ms} - 8.3)\right) & \text{otherwise} \end{cases}$$
- **Edge-Case Stress Workloads:** ProRes 4444 Alpha channel transparency verification, VFR (`24↔60 fps`), odd-dimension (`1918×1078`), anamorphic DAR (`1440×1080` → `16:9`), and 360° spherical media.
- **Track B — Real-World Camera Originals (First-Class Multi-Player Track):** Evaluates all players symmetrically over user-downloaded third-party originals from `footage_manifest.json` — explicitly including proprietary camera RAW formats (Blackmagic RAW, RED R3D, Nikon N-RAW, Sony X-OCN, ARRI, Canon, Apple ProRes RAW) so real-world format coverage is measured honestly without synthetic-header bias.

### Track T5 — Interactive Random-Access Seek Latency

- **Workloads:** `10.0 s` barcode clips with `GOP = 120` (Long-GOP H.264, HEVC 10-bit 4:2:2, AV1) and All-Intra ProRes 422 HQ.
- **Protocol (`--mode seek`):** Executes 5 deterministic forward-seek `CGEvent` jumps and measures optically at 120 Hz:
  - `seek_latency_ms`: elapsed ms from keydown event to first newly landed barcode frame.
  - `seek_accuracy_frames`: `|fid_landed - fid_expected|` (distinguishes frame-accurate mid-GOP seek vs. keyframe-only snap).
  - `seek_clean_decode`: post-seek `ASPB-PATCH-v3` check guarding against macroblock/reference-frame corruption.
- **Shuttle Capability:** Variable-speed (`2×`) and reverse (`-1×`) shuttle are reported separately as optional player capabilities rather than penalized where player keybindings diverge or reverse playback is unsupported.
- **Score ($S_{\text{seek}} \in [0, 1]$):**
  $$S_{\text{seek}} = 0.65 \cdot \exp\!\left(-0.70 \cdot \max\!\left(0,\; \ln\frac{\text{lat\_ms}}{80.0}\right)\right) + 0.25 \cdot S_{\text{accuracy}} + 0.10 \cdot S_{\text{clean}}$$

### Track T6 — 60-Second Sustained Soak, Thermal, Memory-Leak & Energy Stability

- **Workloads:** Continuous 60-second active-audio playback on 2 demanding 4K60 streams (HEVC 10-bit 4:2:2 + AAC; ProRes 422 HQ + 8ch PCM), sampled at 1 Hz.
- **Metrics:**
  - **FPS Retention ($R_{\text{fps}}$):** $\min(1.0,\; \text{FPS}_{\text{last 15s}} / \max(1, \text{FPS}_{\text{first 15s}}))$.
  - **Memory-Leak Slope (`leak_mb_per_min`):** Ordinary least-squares slope of `ri_phys_footprint` over $t \in [10\text{ s}, 60\text{ s}]$ (ignoring initial cache fill; penalizes leaks and unbounded clip preloading).
  - **Stall Count ($N_{\text{stalls}>250\text{ms}}$):** Total frame-presentation freezes exceeding `250 ms` (never silently dropped, even for multi-second freezes).
  - **Thermal & Energy Profile:** Start/peak `ProcessInfo.thermalState`, `libIOReport` GPU Watts, `IOKit SystemLoad` ΔWatts, and energy per decoded frame (`mJ/frame`).
- **Score ($S_{\text{soak}} \in [0, 1]$):**
  $$S_{\text{soak}} = 0.40 \cdot R_{\text{fps}} + 0.30 \cdot \exp\!\left(-0.02 \cdot \max(0,\; \text{leak\_mb\_per\_min} - 5.0)\right) + 0.30 \cdot \exp\!\left(-0.35 \cdot N_{\text{stalls}>250\text{ms}}\right)$$

---

## 4. Per-Clip Scoring Mathematics (Track T1)

For each supported clip $c$, the per-clip quality score $S_{\text{clip}}(c) \in [0, 1000]$ is:

$$S_{\text{clip}} = 1000 \cdot \left(0.30 \cdot S_{\text{rt}} + 0.25 \cdot S_{\text{smooth}} + 0.25 \cdot S_{\text{eff}} + 0.20 \cdot S_{\text{color}}\right)$$

1. **Linear Real-Time Attainment ($S_{\text{rt}}$, 30%):**
   $$\text{rt\_ratio} = \operatorname{clamp}\!\left(\frac{F_{\text{measured}}}{F_{\text{ach,eff}}},\; 0,\; 1\right), \qquad \text{excess\_skip} = \operatorname{clamp}\!\left(\text{drop\_rate}_{\text{barcode}} - \text{drop}_{\text{floor}},\; 0,\; 1\right)$$
   $$S_{\text{rt}} = \min\!\left(\text{rt\_ratio},\; 1 - \text{excess\_skip}\right)$$

2. **Quadrature Optical Pacing Smoothness & Freeze Guard ($S_{\text{smooth}}$, 25%):**
   Jitter is computed strictly over consecutive monotonic barcode transitions (`diff == 1`, preventing double-counting of skipped frames), deconvolved in quadrature against the calibrated optical capture floor $q_{\text{cal}}$, and paired with an explicit stall guard over `max_stall_ms` (including freezes `> 1000 ms`):
   $$\text{jitter}_{\text{eff}} = \sqrt{\max\!\left(0,\; \text{jitter}_{p99,\text{raw}}^2 - q_{\text{cal}}^2\right)}$$
   $$P_{\text{stall}} = \exp\!\left(-1.2 \cdot \max\!\left(0,\; \frac{\text{max\_stall\_ms}}{\Delta t_{\text{ideal}}} - 3.0\right)\right)$$
   $$S_{\text{smooth}} = \exp\!\left(-1.5 \cdot \max\!\left(0,\; \frac{\text{jitter}_{\text{eff}}}{\Delta t_{\text{ideal}}} - 0.15\right)\right) \cdot P_{\text{stall}}$$
   *(Slideshow guard: if `frames_presented < 5` or `rt_ratio < 0.75`, $S_{\text{smooth}} \le \text{rt\_ratio}$.)*

3. **Hardware-Normalized Resource & Energy Efficiency ($S_{\text{eff}}$, 25%):**
   $$S_{\text{eff}} = 0.45 \cdot E_{\text{cpu}} + 0.30 \cdot E_{\text{energy/gpu}} + 0.25 \cdot E_{\text{mem}}$$
   - **$E_{\text{cpu}}$:** Normalized CPU work ratio against calibrated $C_{\text{cpu}}(H_M, c)$ and host effective cores.
   - **$E_{\text{energy/gpu}}$:** Normalized energy per megapixel (`mJ/MP`) from `libIOReport` / `IOKit SystemLoad` ΔWatts when present across all players, or calibrated net `IOAccelerator` GPU utilization delta (`gpu_playing - gpu_idle_scstream`). Zero guessed hardware-acceleration booleans.
   - **$E_{\text{mem}}$ (Hybrid Absolute + Clip Delta):** Uses true macOS `ri_phys_footprint`:
     $$E_{\text{mem}} = 0.50 \cdot \exp\!\left(-0.35 \cdot \max\!\left(0,\; \frac{\text{foot}_{\text{peak}} - M_{\text{ref}}}{M_{\text{ref}}}\right)\right) + 0.50 \cdot \exp\!\left(-0.40 \cdot \max\!\left(0,\; \frac{\Delta\text{foot}_{\text{clip}} - M_{\text{ref}}}{M_{\text{ref}}}\right)\right)$$
     where $\Delta\text{foot}_{\text{clip}} = \max(0,\; \text{foot}_{\text{peak}} - \text{foot}_{\text{idle}})$, ensuring full NLE workspaces are not unfairly penalized solely for idle UI footprint while still rewarding lean total memory use.

4. **Objective Optical Color Fidelity ($S_{\text{color}}$, 20%):** Continuous CIEDE2000 score from Track T3.

---

## 5. Decoupled Multi-Lens Reporting & Statistical Rigor

Every `ASPB v3.0` report separates **playback quality** from **format coverage** and quantifies uncertainty:

1. **Decoupled Pareto View (`PQE-1000` vs. `COV-%`):**
   - **`PQE-1000` (Playback Quality & Efficiency):** Weighted mean playback score strictly across formats the player supports, answering *"How smoothly, accurately, and efficiently does this player play what it supports?"*
   - **`COV-%` (Format Coverage):** Percentage of Track A and Track B formats played cleanly, answering *"How broad is this player's format support?"*
   - **`ASPB-3.0` Composite:** Reported transparently alongside (never in place of) `PQE-1000` and `COV-%`.
2. **Tiered Common-Codec Intersections & `N × N` Pairwise Head-to-Head Matrix:**
   - Reports `Common-Core-Delivery` (standard H.264/HEVC/ProRes/AV1/VP9) and `Common-All`.
   - For every player pair $(A, B)$, computes head-to-head scores strictly over their shared supported clip intersection plus a **two-sided paired Wilcoxon signed-rank $p$-value**.
3. **10,000-Resample Seeded Bootstrap 95% Confidence Intervals:** Every aggregate score reports `[CI_low, CI_high]` across trials and clips using a fixed deterministic PRNG seed in `stats_v3.py`.
4. **1,000-Draw Dirichlet Weight-Sensitivity Analysis (`rank_stability_pct`):** Perturbs sub-score and tier weights across 1,000 Dirichlet draws (`±25%`) and publishes the percentage of weightings in which each player holds its rank, verifying that leaderboard positions are not artifacts of weight tuning.

---

## 6. Cross-Platform Schema Extensibility

The `ASPB v3.0` JSON schemas decouple the platform probe (`macos_sck_120hz`) from `CorpusSpec`, `CalibrationProfile`, `MeasurementRecord`, and `ScoringEngine`, enabling drop-in future probes on Windows (`Windows.Graphics.Capture` + DXGI + WASAPI loopback + ETW) and Linux (`PipeWire` + DRM/KMS + `/proc`) without altering the scoring or reporting pipeline.
