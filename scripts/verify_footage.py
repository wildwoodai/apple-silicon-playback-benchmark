#!/usr/bin/env python3
"""Verify user-downloaded third-party real-world footage against footage_manifest.json.

This tool NEVER hosts, bundles, or downloads restricted third-party media.
It inspects a user-supplied local directory (`--footage-dir`), matches files
against `footage_manifest.json`, optionally checks streams with `ffprobe` and
SHA-256 digests (for exact complete originals), reports Track T3 / Track B
readiness, and prints original third-party owner URLs for missing clips.

Zero third-party Python dependencies (Python 3 standard library only).
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MANIFEST = REPO_ROOT / "footage_manifest.json"

GROUP_LABELS = {
    "log_and_camera_originals": "LOG & Camera Originals (Track T3 / Track B)",
    "raw_and_camera_proxies": "RAW Originals & Camera Proxies (Track B / T4)",
    "public_open_downloads": "Open-Archive & Multi-Codec Samples (Track B / Edge Cases)",
}


def find_ffprobe(explicit: str | None = None) -> str | None:
    if explicit:
        return explicit if os.path.isfile(explicit) else None
    env_probe = os.environ.get("ASPB_FFPROBE_BIN")
    if env_probe and os.path.isfile(env_probe):
        return env_probe
    env_ffmpeg = os.environ.get("ASPB_FFMPEG_BIN")
    if env_ffmpeg:
        cand = str(Path(env_ffmpeg).with_name("ffprobe"))
        if os.path.isfile(cand):
            return cand
    return shutil.which("ffprobe")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def probe_media(ffprobe_bin: str, path: Path) -> dict[str, Any] | None:
    target = path
    if path.is_dir():
        dngs = sorted(path.glob("*.dng")) + sorted(path.glob("*.DNG"))
        if dngs:
            target = dngs[0]
        else:
            mxfs = sorted(path.glob("*.mxf")) + sorted(path.glob("*.MXF"))
            if mxfs:
                target = mxfs[0]
            else:
                return {"dir_file_count": sum(1 for _ in path.iterdir())}
    cmd = [
        ffprobe_bin,
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(target),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        data = json.loads(proc.stdout)
        vstream = next(
            (s for s in data.get("streams", []) if s.get("codec_type") == "video"),
            None,
        )
        fmt = data.get("format", {})
        return {
            "format_name": fmt.get("format_name"),
            "duration_sec": float(fmt["duration"]) if fmt.get("duration") else None,
            "size_bytes": int(fmt["size"]) if fmt.get("size") else path.stat().st_size,
            "video_codec": vstream.get("codec_name") if vstream else None,
            "codec_tag": vstream.get("codec_tag_string") if vstream else None,
            "width": vstream.get("width") if vstream else None,
            "height": vstream.get("height") if vstream else None,
            "pix_fmt": vstream.get("pix_fmt") if vstream else None,
            "r_frame_rate": vstream.get("r_frame_rate") if vstream else None,
        }
    except Exception:
        return None


def index_footage_dir(root: Path) -> tuple[list[Path], list[Path]]:
    files: list[Path] = []
    dirs: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        dp = Path(dirpath)
        if dp != root:
            dirs.append(dp)
        for fn in sorted(filenames):
            if fn.startswith("."):
                continue
            files.append(dp / fn)
    return files, dirs


def match_entry(
    entry: dict[str, Any],
    root: Path,
    files: list[Path],
    dirs: list[Path],
) -> Path | None:
    patterns = entry.get("expected_filename_patterns") or []
    kind = (entry.get("media_metadata") or {}).get("kind", "file")

    # 1. Match exact filenames or glob patterns against files (case-insensitive)
    if kind in ("file", "partial_file", "prefix_file", "nraw_pair"):
        for pat in patterns:
            pat_l = pat.lower()
            for fp in files:
                rel = str(fp.relative_to(root)).replace("\\", "/")
                if fnmatch.fnmatch(fp.name.lower(), pat_l) or fnmatch.fnmatch(rel.lower(), pat_l):
                    return fp
        # Fallback: match member basename if archive_member_path is an exact relative path
        member = (entry.get("public_source_urls") or {}).get("archive_member_path")
        if member and "(" not in member:
            base = Path(member).name.lower()
            for fp in files:
                if fp.name.lower() == base:
                    return fp

    # 2. Match sequence / DCP directories OR single files inside them
    if kind in ("sequence", "dcp"):
        for pat in patterns:
            pat_l = pat.lower()
            for dp in dirs:
                rel = str(dp.relative_to(root)).replace("\\", "/")
                if fnmatch.fnmatch(dp.name.lower(), pat_l) or fnmatch.fnmatch(rel.lower(), pat_l):
                    return dp
            for fp in files:
                rel = str(fp.relative_to(root)).replace("\\", "/")
                if fnmatch.fnmatch(fp.name.lower(), pat_l) or fnmatch.fnmatch(rel.lower(), pat_l):
                    return fp
    return None


def best_url(entry: dict[str, Any]) -> str:
    urls = entry.get("public_source_urls") or {}
    return urls.get("direct_download_url") or urls.get("source_page_url") or "(see source page)"


def print_urls_mode(entries: list[dict[str, Any]], mode: str, missing_ids: set[str] | None) -> None:
    print(f"# Third-party source URLs (mode={mode})")
    print("# NOTE: Download directly from original owners and comply with each publisher's license/terms.")
    for e in entries:
        if mode == "missing" and missing_ids is not None and e["id"] not in missing_ids:
            continue
        la = e.get("link_audit") or {}
        if mode == "direct" and not la.get("access_type", "").startswith("direct_http"):
            continue
        urls = e.get("public_source_urls") or {}
        primary = best_url(e)
        page = urls.get("source_page_url")
        member = urls.get("archive_member_path")
        status = la.get("access_type", "unknown")
        line = f"{e['id']}\t{status}\t{primary}"
        if page and page != primary:
            line += f"\tpage={page}"
        if member:
            line += f"\tmember={member}"
        print(line)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate user-downloaded third-party footage against footage_manifest.json."
    )
    parser.add_argument(
        "--footage-dir",
        type=Path,
        default=None,
        help="Path to local directory containing user-downloaded third-party footage.",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=DEFAULT_MANIFEST,
        help="Path to footage_manifest.json (default: repository root).",
    )
    parser.add_argument(
        "--group",
        choices=["all", "log_and_camera_originals", "raw_and_camera_proxies", "public_open_downloads"],
        default="all",
        help="Filter entries to a specific footage group.",
    )
    parser.add_argument(
        "--track",
        choices=["all", "T3_log_color", "T4_track_b_raw", "T4_track_b_multi_codec", "T4_360_spherical"],
        default="all",
        help="Filter entries to a specific benchmark track role.",
    )
    parser.add_argument(
        "--check-sha256",
        action="store_true",
        help="Compute SHA-256 digests for matched complete-original files (slower on multi-GB RAW files).",
    )
    parser.add_argument(
        "--skip-ffprobe",
        action="store_true",
        help="Skip ffprobe stream inspection (filename matching only).",
    )
    parser.add_argument(
        "--ffprobe",
        type=str,
        default=None,
        help="Explicit path to ffprobe executable (defaults to ASPB_FFPROBE_BIN / PATH).",
    )
    parser.add_argument(
        "--print-urls",
        choices=["all", "missing", "direct"],
        default=None,
        help="Print original third-party source URLs (tab-separated) for manual download.",
    )
    parser.add_argument(
        "--json",
        dest="json_out",
        action="store_true",
        help="Emit machine-readable JSON verification report to stdout.",
    )
    args = parser.parse_args(argv)

    if not args.manifest.is_file():
        print(f"ERROR: Manifest not found: {args.manifest}", file=sys.stderr)
        return 2

    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    entries: list[dict[str, Any]] = manifest.get("entries", [])

    if args.group != "all":
        entries = [e for e in entries if e.get("group") == args.group]
    if args.track != "all":
        entries = [e for e in entries if args.track in (e.get("track_roles") or [])]

    if args.footage_dir is None:
        if args.print_urls:
            print_urls_mode(entries, args.print_urls, None)
            return 0
        print("Manifest summary (no --footage-dir supplied; dry manifest check):")
        print(f"  Schema:        {manifest.get('schema_version')}")
        print(f"  Total entries: {len(entries)}")
        by_group: dict[str, int] = {}
        by_track: dict[str, int] = {}
        for e in entries:
            by_group[e["group"]] = by_group.get(e["group"], 0) + 1
            for t in e.get("track_roles") or []:
                by_track[t] = by_track.get(t, 0) + 1
        for g, n in sorted(by_group.items()):
            print(f"    {GROUP_LABELS.get(g, g)}: {n}")
        print("  Track roles:")
        for t, n in sorted(by_track.items()):
            print(f"    {t}: {n}")
        print("\nRun with --footage-dir <dir> to scan downloaded clips, or --print-urls direct|all.")
        return 0

    footage_dir = args.footage_dir.expanduser().resolve()
    if not footage_dir.is_dir():
        print(f"ERROR: --footage-dir does not exist or is not a directory: {args.footage_dir}", file=sys.stderr)
        return 2

    ffprobe_bin = None if args.skip_ffprobe else find_ffprobe(args.ffprobe)
    files, dirs = index_footage_dir(footage_dir)

    results: list[dict[str, Any]] = []
    missing_ids: set[str] = set()
    matched_count = 0
    sha_ok = 0
    sha_mismatch = 0

    for e in entries:
        match = match_entry(e, footage_dir, files, dirs)
        if match is None:
            missing_ids.add(e["id"])
            results.append(
                {
                    "id": e["id"],
                    "title": e["title"],
                    "group": e["group"],
                    "track_roles": e.get("track_roles", []),
                    "status": "missing",
                    "matched_rel_path": None,
                    "probe": None,
                    "sha256_status": None,
                    "source_url": best_url(e),
                    "source_page_url": (e.get("public_source_urls") or {}).get("source_page_url"),
                    "access_type": (e.get("link_audit") or {}).get("access_type"),
                }
            )
            continue

        matched_count += 1
        rel_match = str(match.relative_to(footage_dir)).replace("\\", "/")
        probe_info = probe_media(ffprobe_bin, match) if ffprobe_bin else None
        meta = e.get("media_metadata") or {}
        sha_status = "skipped"
        expected_sha = meta.get("sha256")
        sha_scope = meta.get("sha256_scope")

        if args.check_sha256 and match.is_file():
            if expected_sha and sha_scope == "exact_original":
                actual = sha256_file(match)
                if actual.lower() == expected_sha.lower():
                    sha_status = "match"
                    sha_ok += 1
                else:
                    sha_status = "mismatch"
                    sha_mismatch += 1
            elif expected_sha:
                sha_status = f"not_enforced ({sha_scope})"
            else:
                sha_status = "no_reference_hash"

        results.append(
            {
                "id": e["id"],
                "title": e["title"],
                "group": e["group"],
                "track_roles": e.get("track_roles", []),
                "status": "present",
                "matched_rel_path": rel_match,
                "probe": probe_info,
                "sha256_status": sha_status,
                "source_url": best_url(e),
                "access_type": (e.get("link_audit") or {}).get("access_type"),
            }
        )

    if args.print_urls:
        print_urls_mode(entries, args.print_urls, missing_ids)
        return 0

    track_summary: dict[str, dict[str, int]] = {}
    group_summary: dict[str, dict[str, int]] = {}
    for r in results:
        g = r["group"]
        group_summary.setdefault(g, {"present": 0, "total": 0})
        group_summary[g]["total"] += 1
        if r["status"] == "present":
            group_summary[g]["present"] += 1
        for t in r["track_roles"]:
            track_summary.setdefault(t, {"present": 0, "total": 0})
            track_summary[t]["total"] += 1
            if r["status"] == "present":
                track_summary[t]["present"] += 1

    payload = {
        "manifest_schema": manifest.get("schema_version"),
        "ffprobe_used": bool(ffprobe_bin),
        "total_entries": len(entries),
        "present_count": matched_count,
        "missing_count": len(missing_ids),
        "sha256_verified": sha_ok,
        "sha256_mismatches": sha_mismatch,
        "by_group": group_summary,
        "by_track": track_summary,
        "results": results,
    }

    if args.json_out:
        print(json.dumps(payload, indent=2))
        return 0

    print("=== ASPB v3.0 Third-Party Real-World Footage Coverage Report ===")
    print(f"Manifest entries checked: {len(entries)}")
    print(f"Ready locally:            {matched_count} / {len(entries)}")
    print(f"Missing:                  {len(missing_ids)}")
    if args.check_sha256:
        print(f"SHA-256 exact matches:    {sha_ok} (mismatches: {sha_mismatch})")
    if not ffprobe_bin and not args.skip_ffprobe:
        print("Note: ffprobe not found in PATH or ASPB_FFPROBE_BIN; filename matching only.")

    print("\nCoverage by Track Role:")
    for t, counts in sorted(track_summary.items()):
        print(f"  {t:26s}: {counts['present']:2d} / {counts['total']:2d} ready")

    print("\nCoverage by Footage Group:")
    for g, counts in sorted(group_summary.items()):
        print(f"  {GROUP_LABELS.get(g, g):58s}: {counts['present']:2d} / {counts['total']:2d} ready")

    present_items = [r for r in results if r["status"] == "present"]
    if present_items:
        print(f"\nReady Clips ({len(present_items)}):")
        for r in present_items:
            p = r["probe"] or {}
            res = f"{p.get('width')}x{p.get('height')}" if p.get("width") else "n/a"
            codec = p.get("video_codec") or p.get("codec_tag") or "raw/unprobed"
            sha_tag = f" sha256={r['sha256_status']}" if args.check_sha256 else ""
            print(f"  [OK]   {r['id']:38s} -> {r['matched_rel_path']} ({codec}, {res}{sha_tag})")

    missing_items = [r for r in results if r["status"] == "missing"]
    if missing_items:
        print(f"\nMissing Clips ({len(missing_items)}) — Download directly from original third-party owners:")
        for r in missing_items:
            print(f"  [MISS] {r['id']:38s} [{r['access_type']}]")
            print(f"         URL: {r['source_url']}")
            if r.get("source_page_url") and r["source_page_url"] != r["source_url"]:
                print(f"         Ref: {r['source_page_url']}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
