#!/usr/bin/env python3
"""
ASPB v3.0 — Deterministic Synthetic Media Corpus Generator (Tracks T1–T6).

Builds clean, deterministic, high-entropy synthetic test clips into a user-specified
output directory (never committed to git). Uses only Python 3 stdlib, Clang++ (C++17),
and LGPL FFmpeg (`ASPB_FFMPEG_BIN` / `--ffmpeg` / `PATH`).

Every generated video frame embeds:
  1. `ASPB-BARCODE-v1` (top-left 24-cell 16-bit odd-parity optical frame-ID barcode)
  2. `ASPB-PATCH-v3` (bottom v in [0.90, 1.00]: 12 calibrated Macbeth-style patches with
     ZERO film grain inside the sampling interior, matching `color_delta_e.py` verbatim)
  3. 6-step neutral gray ramp (v in [0.84, 0.89]: linear [0.02..0.95], ZERO grain interior)
  4. Optional top-right 1-frame A/V sync white flash box (u in [0.93, 0.99], v in [0.025, 0.10])
     aligned to a 1-frame 1 kHz -6 dBFS sine pip every 1.000s in the muxed 48 kHz audio track!

Zero proprietary libraries, zero GPL dependencies, zero personal paths.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import wave
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


V3_DIR = Path(__file__).resolve().parent
DEFAULT_CODECS_JSON = V3_DIR / "codecs_v3.json"

# Standard Sony NonRealTimeMeta UUID for S-Log3 container metadata signaling (SMPTE/ISO BMFF uuid box)
SONY_NRT_UUID = bytes.fromhex("50524f4621d24fcebb88695cfac9c740")
SONY_SLOG3_XML = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<NonRealTimeMeta xmlns="urn:schemas-professionalDisc:nonRealTimeMeta:ver.2.00" lastUpdate="2026-01-01T00:00:00Z">\n'
    '  <TargetMaterial umidRef="060A2B340101010501010D431300000000000000000000000000000000000001"/>\n'
    '  <Device manufacturer="Sony" modelName="ILME-FX3" serialNo="0000000"/>\n'
    '  <AcquisitionRecord>\n'
    '    <Group name="CameraUnitMetadataSet">\n'
    '      <Item name="CaptureGammaEquation" value="s-log3-cine"/>\n'
    '      <Item name="CaptureColorPrimaries" value="s-gamut3-cine"/>\n'
    '      <Item name="CodingEquations" value="rec709"/>\n'
    '    </Group>\n'
    '  </AcquisitionRecord>\n'
    '</NonRealTimeMeta>\n'
).encode("utf-8")


# ============================================================================
# Multi-Threaded C++17 ASPB v3.0 Frame Synthesizer
# Generates raw rgb24, rgb48le, or rgba frames directly to stdout for zero-disk-temp
# piping into FFmpeg, with exact ASPB-BARCODE-v1 + ASPB-PATCH-v3 + 6-step gray ramp!
# ============================================================================
SYNTH_V3_CPP = r'''
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <thread>
#include <vector>

namespace {

static inline uint32_t hash_u32(uint32_t x) {
    x ^= x >> 16; x *= 0x7feb352du;
    x ^= x >> 15; x *= 0x846ca68bu;
    x ^= x >> 16;
    return x;
}

enum class TransferMode { BT709, SRGB, SLOG3, PQ, HLG };

static inline float encode_bt709(float l) {
    l = std::clamp(l, 0.0f, 1.0f);
    return (l < 0.018f) ? (4.5f * l) : (1.099f * std::pow(l, 0.45f) - 0.099f);
}

static inline float encode_srgb(float l) {
    l = std::clamp(l, 0.0f, 1.0f);
    return (l <= 0.0031308f) ? (12.92f * l) : (1.055f * std::pow(l, 1.0f / 2.4f) - 0.055f);
}

static inline float encode_slog3(float l) {
    l = std::max(0.0f, l);
    if (l >= 0.01125f) {
        return std::clamp((420.0f + std::log10((l + 0.01f) / 0.19f) * 261.5f) / 1023.0f, 0.0f, 1.0f);
    }
    return std::clamp((l * (171.2102946929f - 95.0f) / 0.01125f + 95.0f) / 1023.0f, 0.0f, 1.0f);
}

static inline float encode_pq(float nits_norm) {
    float y = std::clamp(nits_norm, 0.0f, 1.0f);
    constexpr float m1 = 2610.0f / 16384.0f;
    constexpr float m2 = 2523.0f / 32.0f;
    constexpr float c1 = 3424.0f / 4096.0f;
    constexpr float c2 = 2413.0f / 128.0f;
    constexpr float c3 = 2392.0f / 128.0f;
    float ym1 = std::pow(y, m1);
    return std::pow((c1 + c2 * ym1) / (1.0f + c3 * ym1), m2);
}

static inline float encode_hlg(float e) {
    e = std::clamp(e, 0.0f, 1.0f);
    constexpr float a = 0.17883277f;
    constexpr float b = 0.28466892f;
    constexpr float c = 0.55991073f;
    if (e <= (1.0f / 12.0f)) return std::sqrt(3.0f * e);
    return std::clamp(a * std::log(12.0f * e - b) + c, 0.0f, 1.0f);
}

static inline float encode_ch(float lin, TransferMode tm, bool is_hdr_spec) {
    switch (tm) {
        case TransferMode::BT709: return encode_bt709(lin);
        case TransferMode::SRGB:  return encode_srgb(lin);
        case TransferMode::SLOG3: return encode_slog3(lin);
        case TransferMode::HLG:   return encode_hlg(lin * (is_hdr_spec ? 0.95f : 0.75f));
        case TransferMode::PQ:    return encode_pq(lin * (is_hdr_spec ? 0.080f : 0.0203f)); // 203 nits diffuse white, 800 nits specular
    }
    return encode_bt709(lin);
}

static void build_barcode_cells(int frame_idx, uint8_t cells[24]) {
    cells[0] = 1; cells[1] = 0; cells[2] = 1; cells[3] = 0;
    uint32_t v = static_cast<uint32_t>(frame_idx) & 0x7FFFu;
    int ones = 0;
    for (int i = 0; i < 15; ++i) {
        uint8_t b = static_cast<uint8_t>((v >> (14 - i)) & 1u);
        cells[4 + i] = b;
        ones += b;
    }
    cells[19] = static_cast<uint8_t>(1 ^ (ones & 1));
    cells[20] = 0; cells[21] = 1; cells[22] = 1; cells[23] = 0;
}

static inline int sample_barcode(int x, int y, int scale, const uint8_t cells[24]) {
    int bw = 192 * scale;
    int bh = 24 * scale;
    if (x >= bw || y >= bh) return -1;
    int tb = 4 * scale;
    int bb = 20 * scale;
    if (y < tb || y >= bb) return 0;
    int col = x / (8 * scale);
    return (col >= 0 && col < 24) ? cells[col] : 0;
}

// Exact ASPB-PATCH-v3 12-patch linear RGB targets matching color_delta_e.py verbatim!
static constexpr float kPatchesV3[12][3] = {
    {0.020f, 0.020f, 0.020f}, // 0: Near Black (2%)
    {0.180f, 0.180f, 0.180f}, // 1: 18% Middle Gray
    {0.500f, 0.500f, 0.500f}, // 2: 50% Neutral Gray
    {0.900f, 0.900f, 0.900f}, // 3: 90% Diffuse White
    {0.650f, 0.060f, 0.050f}, // 4: Rec.709 Red
    {0.070f, 0.560f, 0.090f}, // 5: Rec.709 Green
    {0.050f, 0.110f, 0.640f}, // 6: Rec.709 Blue
    {0.540f, 0.305f, 0.215f}, // 7: Light Skin
    {0.165f, 0.085f, 0.058f}, // 8: Dark Skin
    {0.115f, 0.175f, 0.065f}, // 9: Foliage
    {0.125f, 0.215f, 0.370f}, // 10: Blue Sky
    {0.820f, 0.480f, 0.060f}, // 11: Amber / Specular
};

// Exact 6-step neutral gray ramp matching color_delta_e.py verbatim!
static constexpr float kGrayRampV3[6] = {0.02f, 0.08f, 0.18f, 0.36f, 0.64f, 0.95f};

} // namespace

int main(int argc, char** argv) {
    if (argc < 7) {
        std::fprintf(stderr, "Usage: synth_v3 <w> <h> <frames> <fps> <transfer> <pixfmt:rgb24|rgb48le|rgba> [flash_beep:0|1] [alpha_matte:0|1]\n");
        return 2;
    }
    int w = std::atoi(argv[1]);
    int h = std::atoi(argv[2]);
    int frames = std::atoi(argv[3]);
    float fps = std::atof(argv[4]);
    std::string tr = argv[5];
    std::string pfmt = argv[6];
    bool flash_beep = (argc >= 8) && (std::atoi(argv[7]) != 0);
    bool alpha_matte = (argc >= 9) && (std::atoi(argv[8]) != 0);

    TransferMode tm = TransferMode::BT709;
    if (tr == "srgb") tm = TransferMode::SRGB;
    else if (tr == "slog3") tm = TransferMode::SLOG3;
    else if (tr == "pq" || tr == "smpte2084") tm = TransferMode::PQ;
    else if (tr == "hlg") tm = TransferMode::HLG;

    int bpp = (pfmt == "rgb48le") ? 6 : ((pfmt == "rgba") ? 4 : 3);
    int bscale = std::max(1, w / 1920);
    int flash_period = std::max(1, int(std::round(fps)));

    std::vector<uint8_t> buf(size_t(w) * size_t(h) * size_t(bpp));
    int n_threads = std::max(1, std::min(8, int(std::thread::hardware_concurrency())));

    for (int f = 0; f < frames; ++f) {
        uint8_t cells[24];
        build_barcode_cells(f, cells);
        bool is_flash_frame = flash_beep && ((f % flash_period) == 0);
        float t = float(f) / std::max(1.0f, fps);
        float bar_x = std::fmod(t * 0.65f, 1.0f);

        auto worker = [&](int y0, int y1) {
            for (int y = y0; y < y1; ++y) {
                float v = float(y) / float(h);
                bool in_patch_band = (v >= 0.90f);
                bool in_ramp_band = (v >= 0.84f && v < 0.89f);
                bool in_flash_y = flash_beep && (v >= 0.025f && v <= 0.100f);
                bool in_alpha_y = alpha_matte && (v >= 0.25f && v <= 0.60f);

                uint8_t* row = buf.data() + size_t(y) * size_t(w) * size_t(bpp);
                for (int x = 0; x < w; ++x) {
                    float u = float(x) / float(w);
                    float er = 0.0f, eg = 0.0f, eb = 0.0f;
                    uint8_t alpha = 255;

                    int bc = sample_barcode(x, y, bscale, cells);
                    if (bc >= 0) {
                        float bv = bc ? 0.94f : 0.03f;
                        er = eg = eb = bv;
                    } else if (in_flash_y && u >= 0.930f && u <= 0.990f) {
                        float fv = is_flash_frame ? 0.98f : 0.02f;
                        er = eg = eb = fv;
                    } else if (in_patch_band) {
                        int idx = std::clamp(int(u * 12.0f), 0, 11);
                        bool spec = (idx == 11);
                        er = encode_ch(kPatchesV3[idx][0], tm, spec);
                        eg = encode_ch(kPatchesV3[idx][1], tm, spec);
                        eb = encode_ch(kPatchesV3[idx][2], tm, spec);
                    } else if (in_ramp_band) {
                        int idx = std::clamp(int(u * 6.0f), 0, 5);
                        float lv = kGrayRampV3[idx];
                        er = eg = eb = encode_ch(lv, tm, false);
                    } else {
                        // High-entropy anti-cheat moving zoneplate + cross-waves + film grain
                        float dx = u - (0.5f + 0.24f * std::sin(t * 2.3f));
                        float dy = v - (0.45f + 0.18f * std::cos(t * 1.9f));
                        float r2 = dx * dx + dy * dy;
                        float zp = 0.5f + 0.5f * std::sin(170.0f * r2 - t * 13.0f);
                        float w1 = 0.5f + 0.5f * std::sin((u * 17.0f + v * 11.0f) * 6.28318f + t * 8.5f);
                        float w2 = 0.5f + 0.5f * std::cos((u * 13.0f - v * 19.0f) * 6.28318f - t * 10.5f);
                        float ang = std::atan2(dy, dx) + t * 2.1f + u * 3.14159f;
                        float cr = 0.5f + 0.45f * std::sin(ang);
                        float cg = 0.5f + 0.45f * std::sin(ang + 2.094395f);
                        float cb = 0.5f + 0.45f * std::sin(ang + 4.18879f);
                        float bar = (v > 0.74f && v < 0.82f && std::fabs(u - bar_x) < 0.03f) ? 0.90f : 0.0f;
                        float mix = 0.45f * zp + 0.30f * w1 + 0.25f * w2;

                        float lr = std::clamp(0.06f + 0.72f * cr * mix + bar, 0.0f, 0.98f);
                        float lg = std::clamp(0.06f + 0.72f * cg * mix + bar, 0.0f, 0.98f);
                        float lb = std::clamp(0.06f + 0.72f * cb * mix + bar, 0.0f, 0.98f);

                        uint32_t h1 = hash_u32(static_cast<uint32_t>(x) * 374761393u ^
                                               static_cast<uint32_t>(y) * 668265263u ^
                                               static_cast<uint32_t>(f + 1) * 2147483647u);
                        float grain = (float(int32_t(h1 & 0xFFFFu) - 32768) / 32768.0f) * 0.045f;
                        lr = std::clamp(lr + grain, 0.0f, 1.0f);
                        lg = std::clamp(lg + grain * 0.93f, 0.0f, 1.0f);
                        lb = std::clamp(lb + grain * 1.04f, 0.0f, 1.0f);

                        er = encode_ch(lr, tm, bar > 0.5f);
                        eg = encode_ch(lg, tm, bar > 0.5f);
                        eb = encode_ch(lb, tm, bar > 0.5f);

                        if (in_alpha_y && u >= 0.04f && u <= 0.28f) {
                            // Checkerboard transparent cutout for ProRes 4444 Alpha verification
                            bool chk = (((x / 32) + (y / 32) + (f / 4)) & 1) != 0;
                            alpha = chk ? 0 : 255;
                            if (chk) { er = eg = eb = 0.0f; }
                        }
                    }

                    if (bpp == 6) {
                        uint16_t* dst = reinterpret_cast<uint16_t*>(row + size_t(x) * 6);
                        dst[0] = uint16_t(std::clamp(er, 0.0f, 1.0f) * 65535.0f + 0.5f);
                        dst[1] = uint16_t(std::clamp(eg, 0.0f, 1.0f) * 65535.0f + 0.5f);
                        dst[2] = uint16_t(std::clamp(eb, 0.0f, 1.0f) * 65535.0f + 0.5f);
                    } else if (bpp == 4) {
                        uint8_t* dst = row + size_t(x) * 4;
                        dst[0] = uint8_t(std::clamp(er, 0.0f, 1.0f) * 255.0f + 0.5f);
                        dst[1] = uint8_t(std::clamp(eg, 0.0f, 1.0f) * 255.0f + 0.5f);
                        dst[2] = uint8_t(std::clamp(eb, 0.0f, 1.0f) * 255.0f + 0.5f);
                        dst[3] = alpha;
                    } else {
                        uint8_t* dst = row + size_t(x) * 3;
                        dst[0] = uint8_t(std::clamp(er, 0.0f, 1.0f) * 255.0f + 0.5f);
                        dst[1] = uint8_t(std::clamp(eg, 0.0f, 1.0f) * 255.0f + 0.5f);
                        dst[2] = uint8_t(std::clamp(eb, 0.0f, 1.0f) * 255.0f + 0.5f);
                    }
                }
            }
        };

        std::vector<std::thread> pool;
        int chunk = (h + n_threads - 1) / n_threads;
        for (int ti = 0; ti < n_threads; ++ti) {
            int y0 = ti * chunk;
            int y1 = std::min(h, y0 + chunk);
            if (y0 < y1) pool.emplace_back(worker, y0, y1);
        }
        for (auto& th : pool) th.join();

        if (std::fwrite(buf.data(), 1, buf.size(), stdout) != buf.size()) {
            return 1;
        }
    }
    return 0;
}
'''


def resolve_ffmpeg(explicit: Optional[str]) -> Path:
    cands: List[Path] = []
    if explicit:
        cands.append(Path(explicit))
    for k in ("ASPB_FFMPEG_BIN", "FFMPEG_BIN"):
        v = os.environ.get(k)
        if v:
            cands.append(Path(v))
    w = shutil.which("ffmpeg")
    if w:
        cands.append(Path(w))
    for p in (Path("/opt/homebrew/bin/ffmpeg"), Path("/usr/local/bin/ffmpeg")):
        cands.append(p)
    for c in cands:
        if c.is_file() and os.access(c, os.X_OK):
            return c.resolve()
    raise FileNotFoundError("ffmpeg not found. Set ASPB_FFMPEG_BIN or pass --ffmpeg.")


def probe_available_encoders(ffmpeg: Path) -> set[str]:
    res = subprocess.run([str(ffmpeg), "-hide_banner", "-encoders"], capture_output=True, text=True, check=True)
    out: set[str] = set()
    for line in res.stdout.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and len(parts[0]) == 6 and parts[0][0] in ("V", "A"):
            out.add(parts[1])
    return out


def ensure_synth_binary(cache_dir: Path) -> Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha256(SYNTH_V3_CPP.encode("utf-8")).hexdigest()[:12]
    src = cache_dir / f"aspb_synth_v3_{h}.cpp"
    bin_p = cache_dir / f"aspb_synth_v3_{h}"
    if bin_p.is_file() and os.access(bin_p, os.X_OK):
        return bin_p
    src.write_text(SYNTH_V3_CPP, encoding="utf-8")
    compiler = shutil.which("clang++") or "/usr/bin/clang++"
    subprocess.run([compiler, "-O3", "-std=c++17", "-pthread", str(src), "-o", str(bin_p)], check=True)
    return bin_p


def generate_wav_track(out_wav: Path, duration_s: float, channels: int = 2, sample_rate: int = 48000, flash_beep: bool = False, fps: float = 60.0) -> None:
    """Generate deterministic 48kHz PCM audio with optional 1-frame 1kHz -6dBFS flash-sync pips every 1.000s."""
    n_samples = int(round(duration_s * sample_rate))
    pip_len = max(400, int(round(sample_rate / max(10.0, fps))))
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)  # 16-bit source (encoded to AAC or 24-bit PCM by ffmpeg)
        wf.setframerate(sample_rate)
        chunk_frames = 4096
        for start in range(0, n_samples, chunk_frames):
            end = min(n_samples, start + chunk_frames)
            raw = bytearray()
            for i in range(start, end):
                t = i / sample_rate
                sec_pos = i % sample_rate
                if flash_beep and sec_pos < pip_len:
                    # -6 dBFS 1 kHz sync pip aligned cleanly to frame 0, 60, 120, ...
                    amp = 0.50 * math.sin(2.0 * math.pi * 1000.0 * t)
                else:
                    # Quiet continuous -28 dBFS 220 Hz + 330 Hz bed so audio_active is always verifiable
                    amp = 0.04 * (0.6 * math.sin(2.0 * math.pi * 220.0 * t) + 0.4 * math.sin(2.0 * math.pi * 330.0 * t))
                s16 = max(-32767, min(32767, int(round(amp * 32767.0))))
                frame_bytes = struct.pack("<h", s16) * channels
                raw.extend(frame_bytes)
            wf.writeframes(bytes(raw))


def inject_sony_slog3_uuid(mp4_path: Path) -> None:
    """Append a standard ISO BMFF `uuid` NonRealTimeMeta box so S-Log3 metadata is container-signaled."""
    payload = SONY_NRT_UUID + SONY_SLOG3_XML
    box = struct.pack(">I4s", 8 + len(payload), b"uuid") + payload
    with mp4_path.open("ab") as fh:
        fh.write(box)


def encode_synth_clip(
    *,
    synth_bin: Path,
    ffmpeg: Path,
    encoders: set[str],
    out_path: Path,
    width: int,
    height: int,
    fps: float,
    duration_s: float,
    codec_name: str,
    bit_depth: int = 8,
    chroma: str = "4:2:0",
    transfer: str = "bt709",
    color_matrix: str = "bt709",
    color_range: str = "tv",
    audio_spec: str = "",
    flash_beep: bool = False,
    alpha_matte: bool = False,
    gop_size: Optional[int] = None,
    prores_profile: Optional[int] = None,
    dnx_profile: Optional[str] = None,
    expected_dar: Optional[float] = None,
    target_bitrate_mbps: float = 50.0,
) -> bool:
    """Synthesize frames in C++17 and pipe directly into FFmpeg with zero raw disk intermediates."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    frames = max(12, int(round(duration_s * fps)))
    in_pix = "rgba" if alpha_matte else ("rgb48le" if bit_depth >= 10 else "rgb24")

    # Select available video encoder & flags (strictly LGPL/macOS VideoToolbox compatible)
    v_args: List[str] = []
    if codec_name == "h264":
        if bit_depth >= 10 and "libx264" not in encoders:
            return False  # Needs 10-bit H.264 encoder or fallback reuse
        if "h264_videotoolbox" in encoders and bit_depth == 8:
            v_args = ["-c:v", "h264_videotoolbox", "-b:v", f"{int(max(20, target_bitrate_mbps))}M", "-pix_fmt", "nv12"]
            if gop_size:
                v_args += ["-g", str(gop_size)]
        elif "libx264" in encoders:
            pf = "yuv422p10le" if (bit_depth >= 10 and chroma == "4:2:2") else ("yuv420p10le" if bit_depth >= 10 else "yuv420p")
            v_args = ["-c:v", "libx264", "-preset", "fast", "-crf", "16", "-pix_fmt", pf]
            if gop_size:
                v_args += ["-g", str(gop_size), "-keyint_min", str(gop_size), "-sc_threshold", "0"]
        else:
            return False
    elif codec_name == "hevc":
        if "hevc_videotoolbox" in encoders and chroma != "4:2:2":
            pf = "p010le" if bit_depth >= 10 else "nv12"
            v_args = ["-c:v", "hevc_videotoolbox", "-b:v", f"{int(max(25, target_bitrate_mbps))}M", "-pix_fmt", pf, "-tag:v", "hvc1"]
            if gop_size:
                v_args += ["-g", str(gop_size)]
        elif "hevc_videotoolbox" in encoders and chroma == "4:2:2":
            # VideoToolbox 10-bit 4:2:2 HEVC on Apple Silicon
            v_args = ["-c:v", "hevc_videotoolbox", "-b:v", f"{int(max(60, target_bitrate_mbps))}M", "-pix_fmt", "p210le", "-tag:v", "hvc1"]
            if gop_size:
                v_args += ["-g", str(gop_size)]
        elif "libx265" in encoders:
            pf = "yuv422p10le" if chroma == "4:2:2" else ("yuv420p10le" if bit_depth >= 10 else "yuv420p")
            v_args = ["-c:v", "libx265", "-preset", "fast", "-crf", "17", "-pix_fmt", pf, "-tag:v", "hvc1"]
            if gop_size:
                v_args += ["-x265-params", f"keyint={gop_size}:min-keyint={gop_size}:scenecut=0"]
        else:
            return False
    elif codec_name == "prores":
        prof = prores_profile if prores_profile is not None else (4 if alpha_matte or "4:4:4" in chroma else 3)
        if alpha_matte:
            v_args = ["-c:v", "prores_ks", "-profile:v", "4", "-pix_fmt", "yuva444p10le", "-alpha_bits", "16"]
        elif prof >= 4:
            pf = "yuv444p12le" if bit_depth >= 12 else "yuv444p10le"
            v_args = ["-c:v", "prores_ks", "-profile:v", str(prof), "-pix_fmt", pf]
        elif "prores_videotoolbox" in encoders:
            v_args = ["-c:v", "prores_videotoolbox", "-profile:v", str(prof), "-pix_fmt", "p210le"]
        else:
            v_args = ["-c:v", "prores_ks", "-profile:v", str(prof), "-pix_fmt", "yuv422p10le"]
    elif codec_name == "dnxhd":
        if width == 1440 and height == 1080:
            v_args = ["-c:v", "dnxhd", "-b:v", "110M", "-pix_fmt", "yuv422p"]
        elif width == 1920 and height == 1080:
            v_args = ["-c:v", "dnxhd", "-b:v", "120M", "-pix_fmt", "yuv422p"]
        else:
            dp = dnx_profile or ("dnxhr_444" if chroma == "4:4:4" else ("dnxhr_hqx" if bit_depth >= 10 else "dnxhr_hq"))
            pf = "yuv444p10le" if dp == "dnxhr_444" else ("yuv422p10le" if dp == "dnxhr_hqx" else "yuv422p")
            v_args = ["-c:v", "dnxhd", "-profile:v", dp, "-pix_fmt", pf]
    elif codec_name == "ffv1":
        pf = "gbrp16le" if bit_depth >= 16 else ("yuv422p10le" if chroma == "4:2:2" else "gbrp12le")
        v_args = ["-c:v", "ffv1", "-level", "3", "-slices", "16", "-slicecrc", "1", "-pix_fmt", pf]
    elif codec_name == "jpeg2000":
        pf = "yuv422p12le" if bit_depth >= 12 else "yuv422p10le"
        v_args = ["-c:v", "jpeg2000", "-pix_fmt", pf]
    elif codec_name == "dirac":
        pf = "yuv444p12le" if bit_depth >= 12 else "yuv422p10le"
        v_args = ["-c:v", "vc2", "-pix_fmt", pf]
    elif codec_name == "utvideo":
        if bit_depth >= 10:
            return False  # UQY2 10-bit uses specialized encoder or reuse
        v_args = ["-c:v", "utvideo", "-pix_fmt", "yuv422p"]
    elif codec_name == "mjpeg":
        v_args = ["-c:v", "mjpeg", "-q:v", "3", "-pix_fmt", "yuvj422p"]
    elif codec_name == "av1":
        if "libsvtav1" in encoders:
            pf = "yuv420p10le" if bit_depth >= 10 else "yuv420p"
            v_args = ["-c:v", "libsvtav1", "-preset", "8", "-crf", "26", "-pix_fmt", pf]
        elif "libaom-av1" in encoders:
            pf = "yuv420p10le" if bit_depth >= 10 else "yuv420p"
            v_args = ["-c:v", "libaom-av1", "-cpu-used", "6", "-crf", "26", "-pix_fmt", pf]
        else:
            return False
    elif codec_name == "vp9":
        if "libvpx-vp9" in encoders:
            pf = "yuv420p10le" if bit_depth >= 10 else "yuv420p"
            v_args = ["-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "6", "-crf", "28", "-b:v", "0", "-pix_fmt", pf]
        else:
            return False
    else:
        return False

    # Color signaling flags
    tr_map = {"bt709": "bt709", "slog3": "bt709", "pq": "smpte2084", "hlg": "arib-std-b67"}
    pr_map = {"bt709": "bt709", "smpte170m": "smpte170m", "bt2020": "bt2020"}
    cs_map = {"bt709": "bt709", "smpte170m": "smpte170m", "bt2020nc": "bt2020nc"}
    prim = "bt2020" if transfer in ("pq", "hlg") else ("smpte170m" if color_matrix == "smpte170m" else "bt709")
    cspace = "bt2020nc" if transfer in ("pq", "hlg") else cs_map.get(color_matrix, "bt709")
    trc = tr_map.get(transfer, "bt709")
    crange = "pc" if color_range == "pc" else "tv"

    color_args = [
        "-color_primaries", pr_map.get(prim, "bt709"),
        "-color_trc", trc,
        "-colorspace", cspace,
        "-color_range", crange,
    ]
    vf_parts: List[str] = []
    if expected_dar and abs(expected_dar - (width / height)) > 0.05:
        vf_parts.append("setsar=4/3")
    vf_args = ["-vf", ",".join(vf_parts)] if vf_parts else []
    aspect_args = ["-aspect", f"{expected_dar:.4f}"] if expected_dar else []

    # Optional muxed audio track (WAV -> AAC or 24-bit PCM)
    wav_tmp: Optional[Path] = None
    audio_in_args: List[str] = []
    audio_out_args: List[str] = ["-an"]
    if audio_spec or flash_beep:
        ch = 6 if ("51" in audio_spec or "6ch" in audio_spec) else 2
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            wav_tmp = Path(tf.name)
        generate_wav_track(wav_tmp, duration_s=duration_s, channels=ch, sample_rate=48000, flash_beep=flash_beep, fps=fps)
        audio_in_args = ["-i", str(wav_tmp)]
        if "pcm" in audio_spec:
            audio_out_args = ["-c:a", "pcm_s24le", "-ar", "48000", "-ac", str(ch)]
        else:
            audio_out_args = ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", str(ch)]

    ff_cmd = [
        str(ffmpeg), "-y", "-v", "error",
        "-f", "rawvideo", "-pix_fmt", in_pix, "-s", f"{width}x{height}", "-r", f"{fps:.3f}",
        "-i", "pipe:0",
        *audio_in_args,
        *vf_args, *v_args, *color_args, *aspect_args, *audio_out_args,
    ]
    if out_path.suffix.lower() in (".mp4", ".mov"):
        ff_cmd += ["-movflags", "+faststart"]
    ff_cmd.append(str(out_path))

    synth_cmd = [
        str(synth_bin), str(width), str(height), str(frames), f"{fps:.3f}",
        transfer, in_pix, "1" if flash_beep else "0", "1" if alpha_matte else "0",
    ]

    try:
        p_synth = subprocess.Popen(synth_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        p_ff = subprocess.Popen(ff_cmd, stdin=p_synth.stdout, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if p_synth.stdout:
            p_synth.stdout.close()
        _, ff_err = p_ff.communicate(timeout=300)
        p_synth.wait(timeout=30)
        if p_ff.returncode != 0 or not out_path.is_file() or out_path.stat().st_size < 1024:
            print(f"  [WARN] ffmpeg failed for {out_path.name}: {ff_err.decode('utf-8', 'replace')[:220]}", flush=True)
            return False
        if transfer == "slog3" and out_path.suffix.lower() in (".mp4", ".mov"):
            inject_sony_slog3_uuid(out_path)
        return True
    finally:
        if wav_tmp and wav_tmp.exists():
            try:
                wav_tmp.unlink()
            except Exception:
                pass


def generate_vfr_clip(synth_bin: Path, ffmpeg: Path, encoders: set[str], out_path: Path) -> bool:
    """Generate a genuine Variable Frame Rate (24 -> 60 -> 30 -> 48 fps) 4K H.264 MP4 clip."""
    tmp_dir = Path(tempfile.mkdtemp(prefix="aspb-v3-vfr-"))
    try:
        segs = [
            (24.0, 1.5, tmp_dir / "seg0.mp4"),
            (60.0, 1.5, tmp_dir / "seg1.mp4"),
            (30.0, 1.5, tmp_dir / "seg2.mp4"),
            (48.0, 1.5, tmp_dir / "seg3.mp4"),
        ]
        for fps_s, dur_s, sp in segs:
            ok = encode_synth_clip(
                synth_bin=synth_bin, ffmpeg=ffmpeg, encoders=encoders, out_path=sp,
                width=3840, height=2160, fps=fps_s, duration_s=dur_s,
                codec_name="h264", bit_depth=8, chroma="4:2:0", transfer="bt709",
                target_bitrate_mbps=45.0,
            )
            if not ok:
                return False
        concat_txt = tmp_dir / "list.txt"
        concat_txt.write_text("\n".join(f"file '{sp}'" for _, _, sp in segs) + "\n", encoding="utf-8")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        res = subprocess.run(
            [str(ffmpeg), "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(concat_txt),
             "-c", "copy", "-vsync", "vfr", "-movflags", "+faststart", str(out_path)],
            capture_output=True, text=True,
        )
        return res.returncode == 0 and out_path.is_file()
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def generate_soak_clip(
    synth_bin: Path, ffmpeg: Path, encoders: set[str], out_path: Path,
    codec_name: str, bit_depth: int, chroma: str, audio_spec: str,
) -> bool:
    """Generate a continuous 60.0s 4K60 clip (fast 10s synthesis stream-copied 6x for rapid generation)."""
    tmp_seg = out_path.with_suffix(".seg10s" + out_path.suffix)
    try:
        ok = encode_synth_clip(
            synth_bin=synth_bin, ffmpeg=ffmpeg, encoders=encoders, out_path=tmp_seg,
            width=3840, height=2160, fps=60.0, duration_s=10.0,
            codec_name=codec_name, bit_depth=bit_depth, chroma=chroma, transfer="bt709",
            audio_spec=audio_spec, target_bitrate_mbps=75.0,
        )
        if not ok:
            return False
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as tf:
            for _ in range(6):
                tf.write(f"file '{tmp_seg.resolve()}'\n")
            lst_path = Path(tf.name)
        try:
            res = subprocess.run(
                [str(ffmpeg), "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst_path),
                 "-c", "copy", str(out_path)],
                capture_output=True, text=True,
            )
            return res.returncode == 0 and out_path.is_file()
        finally:
            lst_path.unlink(missing_ok=True)
    finally:
        tmp_seg.unlink(missing_ok=True)


def try_reuse_from_dir(reuse_dir: Optional[Path], cid: str, target_rel: str, out_dir: Path) -> bool:
    """Optionally symlink/copy an existing deterministic clip when an optional encoder (AV1/VP9/RAW) is absent."""
    if not reuse_dir or not reuse_dir.is_dir():
        return False
    dst = out_dir / target_rel
    if dst.exists():
        return True
    # Match by codec id substring inside reuse_dir
    for entry in sorted(reuse_dir.iterdir()):
        if cid in entry.name:
            if entry.is_dir():
                target_dir = dst.parent if dst.name in ("ASSETMAP.xml", "frame_000001.dng", "frame_000001.ari", "ASPB_RED1_001.R3D") else dst
                if target_dir.is_dir() and not target_dir.is_symlink() and not any(target_dir.iterdir()):
                    target_dir.rmdir()
                target_dir.parent.mkdir(parents=True, exist_ok=True)
                if not target_dir.exists():
                    os.symlink(entry.resolve(), target_dir)
                return target_dir.exists()
            elif entry.is_file():
                dst.parent.mkdir(parents=True, exist_ok=True)
                os.symlink(entry.resolve(), dst)
                return True
    return False


def main() -> int:
    ap = argparse.ArgumentParser(description="ASPB v3.0 Deterministic Synthetic Corpus Generator (Tracks T1–T6)")
    ap.add_argument("--codecs", type=Path, default=DEFAULT_CODECS_JSON)
    ap.add_argument("--output-dir", type=Path, required=True, help="Output directory for generated corpus")
    ap.add_argument("--tracks", type=str, default="T1,T3,T4,T5,T6", help="Comma-separated tracks to generate")
    ap.add_argument("--only", type=str, default=None, help="Optional comma-separated clip IDs to generate")
    ap.add_argument("--reuse-existing-dir", type=Path, default=None, help="Optional directory to reuse optional-encoder clips (AV1/VP9/RAW)")
    ap.add_argument("--ffmpeg", type=str, default=None, help="Optional explicit path to ffmpeg")
    ap.add_argument("--overwrite", action="store_true")
    args = ap.parse_args()

    spec = json.loads(args.codecs.read_text(encoding="utf-8"))
    ffmpeg = resolve_ffmpeg(args.ffmpeg)
    encoders = probe_available_encoders(ffmpeg)
    cache_dir = Path(tempfile.gettempdir()) / "aspb-v3-bin"
    synth_bin = ensure_synth_binary(cache_dir)
    out_dir = args.output_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    tracks = {t.strip().upper() for t in args.tracks.split(",") if t.strip()}
    only_ids = {s.strip() for s in args.only.split(",") if s.strip()} if args.only else None

    generated: List[str] = []
    reused: List[str] = []
    skipped: List[str] = []

    def _want(cid: str) -> bool:
        return only_ids is None or cid in only_ids

    # Track T3: Synthetic Objective Color Suite (7 clips)
    if "T3" in tracks:
        for c in spec.get("t3_color_fidelity") or []:
            if c.get("is_real_camera"):
                continue
            cid = c["id"]
            if not _want(cid):
                continue
            fn = c["filename"]
            dst = out_dir / fn
            if dst.is_file() and not args.overwrite:
                generated.append(cid)
                continue
            tr = str(c.get("transfer") or "bt709")
            bdepth = int(c.get("bit_depth") or (10 if tr in ("slog3", "pq", "hlg") else 8))
            mat = "smpte170m" if "bt601" in cid else ("bt2020nc" if tr in ("pq", "hlg") else "bt709")
            rng = "pc" if "full_range" in cid or c.get("color_range") == "pc" else "tv"
            cname = "prores" if fn.endswith(".mov") else ("hevc" if bdepth >= 10 else "h264")
            print(f"[Gen T3] {cid} -> {fn} (tr={tr}, {bdepth}b, mat={mat}, rng={rng}) ...", flush=True)
            ok = encode_synth_clip(
                synth_bin=synth_bin, ffmpeg=ffmpeg, encoders=encoders, out_path=dst,
                width=int(c.get("width") or 3840), height=int(c.get("height") or 2160),
                fps=float(c.get("fps") or 30.0), duration_s=float(c.get("duration_sec") or 6.0),
                codec_name=cname, bit_depth=bdepth, chroma="4:2:2" if cname == "prores" else "4:2:0",
                transfer=tr, color_matrix=mat, color_range=rng, audio_spec="aac_2ch_48k",
            )
            (generated if ok else skipped).append(cid)

    # Track T4: Synthetic Edge Cases (6 clips: A/V sync, Alpha, VFR, Odd-Res, Anamorphic)
    if "T4" in tracks:
        for c in (spec.get("t4_real_world_stress") or {}).get("synthetic_edge_cases") or []:
            cid = c["id"]
            if not _want(cid):
                continue
            fn = c["filename"]
            dst = out_dir / fn
            if dst.is_file() and not args.overwrite:
                generated.append(cid)
                continue
            print(f"[Gen T4] {cid} -> {fn} ...", flush=True)
            if c.get("is_vfr"):
                ok = generate_vfr_clip(synth_bin, ffmpeg, encoders, dst)
            else:
                ok = encode_synth_clip(
                    synth_bin=synth_bin, ffmpeg=ffmpeg, encoders=encoders, out_path=dst,
                    width=int(c.get("width") or 3840), height=int(c.get("height") or 2160),
                    fps=float(c.get("fps") or 60.0), duration_s=float(c.get("duration_sec") or 6.0),
                    codec_name=str(c.get("codec_name") or "h264"),
                    bit_depth=int(c.get("bit_depth") or 8),
                    chroma=str(c.get("chroma") or "4:2:0"),
                    transfer=str(c.get("transfer") or "bt709"),
                    audio_spec=str(c.get("audio") or ("pcm_s24le_6ch_48k" if "pcm51" in cid else ("aac_2ch_48k" if c.get("has_av_sync") else ""))),
                    flash_beep=bool(c.get("has_av_sync")),
                    alpha_matte=bool(c.get("requires_alpha")),
                    expected_dar=c.get("expected_dar"),
                )
            (generated if ok else skipped).append(cid)

    # Track T5: Interactive Seek Clips (10s Long-GOP GOP=120 + All-Intra)
    if "T5" in tracks:
        for c in spec.get("t5_interactive_seek") or []:
            cid = c["id"]
            if not _want(cid):
                continue
            fn = c["filename"]
            dst = out_dir / fn
            if dst.is_file() and not args.overwrite:
                generated.append(cid)
                continue
            print(f"[Gen T5] {cid} -> {fn} ...", flush=True)
            cname = str(c.get("codec_name") or "h264")
            ok = encode_synth_clip(
                synth_bin=synth_bin, ffmpeg=ffmpeg, encoders=encoders, out_path=dst,
                width=int(c.get("width") or 3840), height=int(c.get("height") or 2160),
                fps=float(c.get("fps") or 60.0), duration_s=float(c.get("duration_sec") or 10.0),
                codec_name=cname, bit_depth=int(c.get("bit_depth") or (10 if cname != "h264" else 8)),
                chroma=str(c.get("chroma") or ("4:2:2" if cname in ("prores", "hevc") and "422" in cid else "4:2:0")),
                gop_size=120 if "gop120" in cid else None,
                audio_spec="pcm_s24le_2ch_48k" if cname == "prores" else "aac_2ch_48k",
            )
            (generated if ok else skipped).append(cid)

    # Track T6: 60-Second Sustained Soak Clips
    if "T6" in tracks:
        for c in spec.get("t6_sustained_soak") or []:
            cid = c["id"]
            if not _want(cid):
                continue
            fn = c["filename"]
            dst = out_dir / fn
            if dst.is_file() and not args.overwrite:
                generated.append(cid)
                continue
            print(f"[Gen T6] {cid} -> {fn} (60s) ...", flush=True)
            cname = str(c.get("codec_name") or "hevc")
            ok = generate_soak_clip(
                synth_bin, ffmpeg, encoders, dst,
                codec_name=cname,
                bit_depth=int(c.get("bit_depth") or 10),
                chroma=str(c.get("chroma") or "4:2:2"),
                audio_spec=str(c.get("audio") or ("pcm_s24le_2ch_48k" if cname == "prores" else "aac_2ch_48k")),
            )
            (generated if ok else skipped).append(cid)

    # Track T1: Core Fluency 51-codec corpus (6s + audio ON + ASPB-PATCH-v3)
    if "T1" in tracks:
        for c in (spec.get("t1_core_fluency") or {}).get("codecs") or []:
            cid = c["id"]
            if not _want(cid):
                continue
            fn = c["filename"]
            dst = out_dir / fn
            if dst.exists() and not args.overwrite:
                generated.append(cid)
                continue
            cname = str(c.get("codec_name") or "")
            prof_map = {
                "prores_422_proxy_4k60": 0, "prores_422_lt_4k60": 1, "prores_422_std_4k60": 2,
                "prores_422_hq_4k60": 3, "prores_422hq_4k120": 3,
                "prores_4444_10b_4k60": 4, "prores_4444_xq_12b_4k60": 5,
            }
            dnx_map = {
                "dnxhr_lb_8b_4k60": "dnxhr_lb", "dnxhr_sq_8b_4k60": "dnxhr_sq",
                "dnxhr_hq_8b_4k60": "dnxhr_hq", "dnxhr_hqx_10b_4k60": "dnxhr_hqx",
                "dnxhr_444_10b_4k60": "dnxhr_444",
            }
            print(f"[Gen T1] {cid} -> {fn} ...", flush=True)
            ok = encode_synth_clip(
                synth_bin=synth_bin, ffmpeg=ffmpeg, encoders=encoders, out_path=dst,
                width=int(c.get("width") or 3840), height=int(c.get("height") or 2160),
                fps=float(c.get("fps") or 60.0), duration_s=float(c.get("duration_sec") or 6.0),
                codec_name=cname, bit_depth=int(c.get("bit_depth") or 8),
                chroma=str(c.get("chroma") or "4:2:0"), transfer=str(c.get("transfer") or "bt709"),
                audio_spec=str(c.get("audio") or ""),
                flash_beep="flashbeep" in str(c.get("audio") or ""),
                alpha_matte=bool(c.get("requires_alpha")),
                gop_size=1 if "intra" in cid else None,
                prores_profile=prof_map.get(cid),
                dnx_profile=dnx_map.get(cid),
                expected_dar=c.get("expected_dar"),
                target_bitrate_mbps=float(c.get("target_bitrate_mbps") or 60.0),
            )
            if ok:
                generated.append(cid)
            elif try_reuse_from_dir(args.reuse_existing_dir, cid, fn, out_dir):
                print(f"  -> reused existing clip for {cid}", flush=True)
                reused.append(cid)
            else:
                skipped.append(cid)

    manifest = {
        "schema_version": "ASPB-3.0",
        "generated_count": len(generated),
        "reused_count": len(reused),
        "skipped_count": len(skipped),
        "generated_ids": generated,
        "reused_ids": reused,
        "skipped_ids": skipped,
    }
    (out_dir / "manifest_v3.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"\n[ASPB v3.0 Corpus] Complete: generated={len(generated)}, reused={len(reused)}, skipped={len(skipped)} -> {out_dir}")
    if skipped:
        print(f"  Skipped (optional encoder unavailable & no --reuse-existing-dir match): {', '.join(skipped)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
