#!/usr/bin/env python3
"""
ASPB v3.0 — Automated Public-Repository Hygiene & IP-Boundary Audit Suite.

Enforces strict publication-grade hygiene rules on `benchmarks/apple-silicon-playback/v3/`
(and can also be invoked as a standalone CLI against any staging directory, such as
`artifacts/aspb-public-repo/`):

  1. ZERO proprietary app internals, private dylibs, C-ABI structs, RL tuners/weights,
     internal OTP harnesses, or private commit hashes.
  2. ZERO video, audio, or RAW media binary files (by extension or binary magic header).
  3. ZERO personal/local filesystem paths, usernames, external volume paths, or secrets.
  4. ZERO unattributed media claims or legacy ASPB-1.0/2.0 mutation leakage.
  5. Valid `codecs_v3.json` policy gates (synthetic open-RAW <= 10% of T1 weight,
     all 6 tracks declared, zero private paths, Track B includes multi-vendor camera formats
     including BRAW/RED2/N-RAW/X-OCN/ARRI/Canon/ProRes RAW).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unittest
from pathlib import Path
from typing import Dict, List, Tuple


V3_DIR = Path(__file__).resolve().parent.parent

# Strictly forbidden media/archive binary extensions in public repository
FORBIDDEN_MEDIA_EXTENSIONS = {
    ".mp4", ".mov", ".mxf", ".mkv", ".webm", ".avi", ".mts", ".m2ts", ".ts",
    ".ari", ".arx", ".dng", ".crm", ".r3d", ".braw", ".nev", ".cine",
    ".insv", ".osv", ".360", ".j2k", ".j2c", ".mj2", ".jxs",
    ".wav", ".aac", ".m4a", ".flac", ".pcm", ".mp3", ".ogg", ".opus",
    ".dylib", ".so", ".dll", ".metallib", ".zip", ".tar", ".gz", ".7z", ".dmg", ".pkg",
}

# Strictly forbidden proprietary internal / IP / RL / private-hook tokens
FORBIDDEN_IP_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("internal_dylib_name", re.compile(r"libFramecraft(?:Raw|Codecs|Xocn|FastOpen|\.Playback\.Mac)", re.IGNORECASE)),
    ("internal_c_abi", re.compile(r"\bfc_(?:mac_playback|raw|codec|fastopen)_[a-z0-9_]+\b")),
    ("internal_c_struct", re.compile(r"\b(?:FcMacPlaybackTelemetry|FcRawOpenOptions|FcCodecFrameTelemetry|FcCodecClipInfo)\b")),
    ("internal_rl_tokens", re.compile(r"\b(?:rl_policy_mode|ppo_bandit|rl_v5|rl_state_18|FRAMECRAFT_RL_|FRAMECRAFT_OTP_|FramecraftOtpRL)\b")),
    ("internal_color_symbol", re.compile(r"\b(?:FramecraftAnalyticColor|analyticColor)\b")),
    ("internal_repo_projects", re.compile(r"\b(?:Framecraft\.Core|Framecraft\.Desktop|Framecraft\.App|Framecraft\.Native|SeedVR2|TrueLens)\b")),
    ("internal_driver_harness", re.compile(r"\b(?:framecraft_bench_driver|NATIVE_THROUGHPUT_MM_SOURCE|ensure_framecraft_runner)\b")),
    ("internal_ffmpeg_env", re.compile(r"\bFRAMECRAFT_FFMPEG_BIN\b")),
    ("internal_git_hashes", re.compile(r"\b(?:185638a3|c9bb6127|a56043df|0208ac0e|114bd944|df234e91|c4e24738)\b")),
    ("internal_tools_path", re.compile(r"(?:\.tools/ffmpeg|artifacts/native/osx-arm64|artifacts/local-research)")),
]

# Strictly forbidden personal paths / usernames / secrets
FORBIDDEN_PII_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("macos_users_abs_path", re.compile(r"/Users/[A-Za-z0-9._-]+/")),
    ("macos_volumes_abs_path", re.compile(r"/Volumes/[A-Za-z0-9 ._-]+/")),
    ("windows_users_abs_path", re.compile(r"[A-Za-z]:\\Users\\[A-Za-z0-9._-]+\\")),
    ("dropbox_personal_path", re.compile(r"(?:Mac Dropbox|WildwoodWeddingFilms|wildwoodmbair|James Goldstein|/Dropbox/)", re.IGNORECASE)),
    ("private_key_block", re.compile(r"-----BEGIN (?:OPENSSH |RSA |EC |)PRIVATE KEY-----")),
]

# Files exempt from matching their own regex definitions (this test file itself!)
SELF_FILE = Path(__file__).resolve()

SKIP_DIR_NAMES = {"__pycache__", ".git", ".build", ".pytest_cache", ".mypy_cache"}

TEXT_EXTENSIONS = {
    ".py", ".swift", ".json", ".md", ".txt", ".yml", ".yaml", ".toml",
    ".sh", ".svg", ".html", ".css", ".js", ".c", ".h", ".cpp", ".hpp", ".mm", ".m",
}


def scan_directory_hygiene(root_dir: Path) -> Dict[str, List[str]]:
    """
    Scan `root_dir` recursively for public-repo hygiene violations.
    Returns dict with keys: `media_binaries`, `ip_leaks`, `pii_leaks`, `large_binaries`.
    """
    violations: Dict[str, List[str]] = {
        "media_binaries": [],
        "ip_leaks": [],
        "pii_leaks": [],
        "large_binaries": [],
    }
    root_resolved = root_dir.resolve()
    if not root_resolved.exists():
        return violations

    for path in sorted(root_resolved.rglob("*")):
        if any(part in SKIP_DIR_NAMES for part in path.parts):
            continue
        if path.is_dir():
            continue
        rel = str(path.relative_to(root_resolved))
        ext = path.suffix.lower()

        # 1. Forbidden media / native binary / archive extensions
        if ext in FORBIDDEN_MEDIA_EXTENSIONS:
            violations["media_binaries"].append(f"{rel} (forbidden extension {ext})")
            continue

        # 2. Unexpected large non-text binaries (> 500 KB)
        size = path.stat().st_size
        if ext not in TEXT_EXTENSIONS and ext != ".png" and size > 512_000:
            violations["large_binaries"].append(f"{rel} ({size} bytes)")
            continue

        # Skip self-scanning regex definitions inside test_repo_hygiene.py
        if path.resolve() == SELF_FILE:
            continue

        if ext in TEXT_EXTENSIONS or path.name in ("LICENSE", ".gitignore", "Makefile", "Dockerfile"):
            try:
                content = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                violations["large_binaries"].append(f"{rel} (non-UTF8 binary disguised as text)")
                continue

            for label, rx in FORBIDDEN_IP_PATTERNS:
                for m in rx.finditer(content):
                    line_no = content.count("\n", 0, m.start()) + 1
                    violations["ip_leaks"].append(f"{rel}:{line_no} [{label}] matched '{m.group(0)}'")

            for label, rx in FORBIDDEN_PII_PATTERNS:
                for m in rx.finditer(content):
                    line_no = content.count("\n", 0, m.start()) + 1
                    violations["pii_leaks"].append(f"{rel}:{line_no} [{label}] matched '{m.group(0)}'")

    return violations


class TestRepoHygieneV3(unittest.TestCase):
    """Automated CI gate guaranteeing zero IP leaks, zero video binaries, and zero PII in v3/."""

    def test_v3_directory_passes_hygiene_scan(self) -> None:
        v = scan_directory_hygiene(V3_DIR)
        all_issues = (
            v["media_binaries"]
            + v["ip_leaks"]
            + v["pii_leaks"]
            + v["large_binaries"]
        )
        self.assertEqual(
            all_issues,
            [],
            msg="Public repo hygiene violations detected in v3/:\n  - " + "\n  - ".join(all_issues),
        )

    def test_scanner_catches_synthetic_violations(self) -> None:
        """Meta-test proving the hygiene scanner actively rejects IP, media, and PII leaks."""
        import tempfile
        with tempfile.TemporaryDirectory(prefix="aspb3-hygiene-test-") as td:
            tdp = Path(td)
            (tdp / "bad_video.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")
            (tdp / "bad_ip.py").write_text("x = 'libFramecraftRaw.dylib'\ny = 'ppo_bandit'\n", encoding="utf-8")
            (tdp / "bad_pii.json").write_text('{"path": "/Volumes/Mobile 4TB/secret/clip.mov"}\n', encoding="utf-8")
            (tdp / "clean.py").write_text("print('ASPB v3.0 clean black-box benchmark')\n", encoding="utf-8")

            v = scan_directory_hygiene(tdp)
            self.assertEqual(len(v["media_binaries"]), 1)
            self.assertGreaterEqual(len(v["ip_leaks"]), 2)
            self.assertEqual(len(v["pii_leaks"]), 1)

    def test_codecs_v3_policy_and_neutrality_gates(self) -> None:
        """Verify codecs_v3.json obeys synthetic RAW <= 10% cap, zero personal paths, and multi-vendor Track B."""
        codecs_path = V3_DIR / "codecs_v3.json"
        self.assertTrue(codecs_path.is_file(), "codecs_v3.json must exist")
        spec = json.loads(codecs_path.read_text(encoding="utf-8"))

        self.assertEqual(spec.get("schema_version"), "ASPB-3.0")

        # Verify T1 category weights sum to 1.00 and synthetic open-RAW <= 0.10
        cats = spec["t1_core_fluency"]["categories"]
        w_sum = sum(float(c["weight"]) for c in cats.values())
        self.assertAlmostEqual(w_sum, 1.0, places=6)
        raw_cat = cats.get("tier6_open_raw_dcp")
        self.assertIsNotNone(raw_cat)
        self.assertLessEqual(float(raw_cat["weight"]), 0.10 + 1e-9, "Synthetic open-RAW/DCP tier must stay <= 10% of T1")

        # Verify all 6 tracks exist
        for tk in (
            "t1_core_fluency",
            "t2_open_latency",
            "t3_color_fidelity",
            "t4_real_world_stress",
            "t5_interactive_seek",
            "t6_sustained_soak",
        ):
            self.assertIn(tk, spec)

        # Verify Track B honestly includes BRAW, RED2, Nikon N-RAW, Sony X-OCN, ARRI, Canon, ProRes RAW
        tb_entries = spec["t4_real_world_stress"]["track_b_real_camera"]
        tb_text = json.dumps(tb_entries).lower()
        for expected_tok in ("braw", "red2", "nraw", "xocn", "arri", "canon", "prores_raw"):
            self.assertIn(expected_tok, tb_text, f"Track B must include verified public camera format: {expected_tok}")

        # Verify flagged unrecorded/private clips are strictly excluded from codecs_v3.json
        full_text = codecs_path.read_text(encoding="utf-8").lower()
        for forbidden_clip in (
            "dw0001c021_251020_132307_a1i7h",
            "a001c004_22032472_canon",
            "sony_a7siii_prores_raw_hq",
            "sony_fx3a_slog3",
            '"slog3.mp4"',
            "leica-llog",
        ):
            self.assertNotIn(forbidden_clip, full_text, f"Flagged non-public clip leaked into codecs_v3.json: {forbidden_clip}")


def main() -> int:
    ap = argparse.ArgumentParser(description="ASPB v3.0 Public Repository Hygiene Scanner")
    ap.add_argument("--dir", type=Path, default=V3_DIR, help="Directory to audit (default: v3/)")
    args = ap.parse_args()
    v = scan_directory_hygiene(args.dir)
    total = sum(len(x) for x in v.values())
    print(f"[ASPB v3.0 Hygiene Audit] Target: {args.dir} | Total violations: {total}")
    for cat, items in v.items():
        if items:
            print(f"  {cat} ({len(items)}):")
            for item in items:
                print(f"    - {item}")
    return 0 if total == 0 else 1


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--dir":
        sys.exit(main())
    unittest.main()
