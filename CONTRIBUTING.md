# Contributing to Apple Silicon Playback Benchmark (`ASPB v3.0`)

Contributions that make `ASPB v3.0` broader, fairer, and more reproducible across players and Apple Silicon generations are warmly welcomed.

---

## Non-Negotiable Repository Rules

Before opening a pull request, every contribution must satisfy all four invariants (enforced by automated hygiene tests):

1. **Zero Media Binaries:** Never commit video, audio, RAW, or archive files (`.mp4`, `.mov`, `.mxf`, `.mkv`, `.webm`, `.braw`, `.r3d`, `.nev`, `.crm`, `.dng`, `.cine`, `.mts`, `.zip`, etc.). Synthetic clips must be generated deterministically by code; third-party clips must be referenced strictly by public owner URL in `footage_manifest.json` and `FOOTAGE_SOURCES.md`.
2. **Strict Black-Box Parity:** Player drivers must launch unmodified shipping `.app` bundles (or standard public CLI tools like `mpv`) and use only the shared external `ScreenCaptureKit` + OS telemetry probe. Never load private/internal player libraries, read internal telemetry counters, or inspect `codecs_v3.json` inside a driver.
3. **Zero Personal Paths or Secrets:** Never commit local filesystem paths (absolute home-directory paths, external-volume mount paths, personal cloud-drive paths, usernames, or machine-specific credentials). Use CLI flags and portable relative paths.
4. **Honest Third-Party Attribution:** Any new real-world sample added to `footage_manifest.json` must cite its original third-party URL, creator/vendor attribution, license/access caveats (excerpts, partial files, browser-gated portals, non-commercial terms), and never imply ownership or mirroring by this repository.

---

## Ways to Contribute

### 1. Add or Improve a Player Driver

Drivers live under `drivers_v3/` and inherit from `PlayerDriver`:

- Launch the shipping `.app` or standard CLI with default out-of-the-box playback settings.
- Document any first-run/OSD suppression flags verbatim in `drivers_v3/PLAYER_CONFIGS.md`.
- **Keep audio active** — do not pass `--no-audio`, mute flags, or decoder-bypass options that disable audio clock pacing.
- If a player offers an optional color-managed mode (e.g., an NLE color-management preset), submit it as an explicitly named secondary profile (`profile: "<name>"`) alongside `"default"` rather than replacing the default out-of-the-box run.
- Verify that the driver cleanly opens, plays, seeks (Track T5), and quits the application between trials without leaving background processes behind.

### 2. Submit Reproducible Hardware Runs

We welcome verified runs across all Apple Silicon families (M1, M2, M3, M4, M5, M6 — Base, Pro, Max, Ultra):

1. Run `calibrate_hardware_v3.py` on AC power in a nominal thermal state.
2. Run `run_benchmark_v3.py --trials 3` on internal NVMe storage (or clearly disclose external storage speed from calibration).
3. Include both the calibration JSON and raw trial JSON under `results/<chip-slug>/` with zero personal paths.
4. Run `python3 -m unittest discover -s tests -v` to confirm schema validity and hygiene compliance.

### 3. Add Public Third-Party Footage Sources

To propose a real-world clip for Track T3 (LOG color) or Track B / T4 (RAW / edge cases):

1. Verify the URL points to the original publisher (camera vendor, review site, CC0 archive, or open test suite) and respects its terms of use.
2. Add the entry to `footage_manifest.json` with complete `public_source_urls`, `link_audit`, `expected_filename_patterns`, `media_metadata`, `attribution`, and `caveats`.
3. Update `FOOTAGE_SOURCES.md` and validate with `python3 scripts/verify_footage.py`.

### 4. Dispute or Improve Methodology

If you spot a measurement bias, colorimetry edge case, unfair default setting for any player, or statistical flaw:

- Open an issue describing the exact track, metric, player version, and observed behavior.
- Provide reproducible command output or minimal unit tests (`tests/test_scoring_v3.py`) demonstrating the issue.

---

## Pull Request Checklist

- [ ] `python3 -m unittest discover -s tests -v` passes 100%.
- [ ] `python3 scripts/verify_footage.py` validates `footage_manifest.json` cleanly.
- [ ] Zero video/audio/RAW/archive files added (`git status` verified).
- [ ] Zero local or personal paths (absolute home directories, mounted external volumes, usernames) in any modified file.
- [ ] All contributions are licensed under the repository's [MIT License](LICENSE).
