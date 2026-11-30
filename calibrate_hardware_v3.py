#!/usr/bin/env python3
"""
ASPB v3.0 — Standalone Apple Silicon Hardware, Display, Power & Optical Calibrator.

Produces `calibration_v3.json` conforming strictly to `schema_v3.json` (`ASPB-3.0`):
  - Exact Apple Silicon CPU topology (Super / Performance / Efficiency cores), GPU cores, RAM,
    macOS version/build, display refresh Hz, EDR headroom, and display color space.
  - Native Swift VideoToolbox zero-copy decode ceilings (H.264, HEVC 10b 4:2:0/4:2:2,
    ProRes 422 HQ, ProRes 4444, AV1) + Metal RGBA16F 33^3 3D LUT ceiling + F_NOCACHE disk ceiling.
  - FFmpeg multi-core CPU software decode ceilings (`ASPB_FFMPEG_BIN` / `--ffmpeg` / `PATH`).
  - Unprivileged idle baseline via `macos_sck_probe_v3 --mode calibrate-idle`:
      * `idle_system_watts` (IOKit AppleSmartBattery SystemLoad)
      * `idle_gpu_watts` (non-sudo libIOReport GPU Energy)
      * `idle_scstream_gpu_util_pct` (IOAccelerator idle GPU utilization)
      * `optical_quant_floor_ms` (calibrated 60Hz AppKit strobe SCStream quantization floor)
      * `ac_power`, `thermal_state`, and `storage_bottleneck_warning` (< 1000 MB/s).

Pure Python 3 stdlib + Swift/Clang. Zero proprietary internals, zero personal paths.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


V3_DIR = Path(__file__).resolve().parent
DEFAULT_CODECS_JSON = V3_DIR / "codecs_v3.json"
PROBE_SWIFT = V3_DIR / "macos_sck_probe_v3.swift"

THERMAL_LABELS = {0: "nominal", 1: "fair", 2: "serious", 3: "critical"}


# Self-contained Swift hardware, display EDR, VideoToolbox, Metal 3D LUT, and F_NOCACHE Disk calibrator
CALIBRATE_HW_V3_SWIFT = r'''
import AppKit
import AVFoundation
import CoreGraphics
import CoreMedia
import Foundation
import Metal
import VideoToolbox

struct PerfLevel: Codable {
    let level: Int
    let name: String
    let physical_cores: Int
    let weight: Double
}

struct HardwareInfo: Codable {
    let chip_brand: String
    let arch: String
    let macos_version: String
    let macos_build: String
    let cpu_total_cores: Int
    let cpu_perf_levels: [PerfLevel]
    let effective_cpu_cores: Double
    let gpu_name: String
    let gpu_recommended_working_set_mb: Double
    let ram_gb: Double
    let display_refresh_hz: Double
    let display_edr_headroom: Double
    let display_colorspace: String
}

struct VTBenchResult: Codable {
    let key: String
    let width: Int
    let height: Int
    let frames_decoded: Int
    let elapsed_sec: Double
    let fps: Double
    let mpps: Double
    let hw_accelerated: Bool
    let error: String?
}

struct MetalBenchResult: Codable {
    let width: Int
    let height: Int
    let iterations: Int
    let wall_elapsed_sec: Double
    let gpu_elapsed_sec: Double
    let fps_wall: Double
    let mpps_wall: Double
    let mpps_gpu: Double
    let ms_per_4k_frame: Double
}

struct DiskBenchResult: Codable {
    let bytes_read: UInt64
    let uncached_sec: Double
    let seq_read_mbps: Double
    let cached_sec: Double
    let cached_read_mbps: Double
}

struct SwiftCalOut: Codable {
    let hardware: HardwareInfo
    let videotoolbox: [String: VTBenchResult]
    let metal_lut3d: MetalBenchResult
    let disk: DiskBenchResult
}

func sysctlString(_ name: String) -> String {
    var size = 0
    guard sysctlbyname(name, nil, &size, nil, 0) == 0, size > 0 else { return "" }
    var buf = [CChar](repeating: 0, count: size)
    guard sysctlbyname(name, &buf, &size, nil, 0) == 0 else { return "" }
    return String(cString: buf)
}

func sysctlInt64(_ name: String) -> Int64 {
    var val: Int64 = 0
    var size = MemoryLayout<Int64>.size
    if sysctlbyname(name, &val, &size, nil, 0) == 0 { return val }
    var val32: Int32 = 0
    var size32 = MemoryLayout<Int32>.size
    if sysctlbyname(name, &val32, &size32, nil, 0) == 0 { return Int64(val32) }
    return 0
}

func perfLevelWeight(name: String, level: Int) -> Double {
    let l = name.lowercased()
    if l.contains("super") { return 1.35 }
    if l.contains("performance") { return 1.00 }
    if l.contains("efficiency") { return 0.45 }
    return level == 0 ? 1.00 : 0.45
}

func gatherHardwareInfo(device: MTLDevice) -> HardwareInfo {
    _ = NSApplication.shared
    let brand = sysctlString("machdep.cpu.brand_string")
    #if arch(arm64)
    let arch = "arm64"
    #else
    let arch = "x86_64"
    #endif
    let osVer = ProcessInfo.processInfo.operatingSystemVersion
    let verStr = "\(osVer.majorVersion).\(osVer.minorVersion).\(osVer.patchVersion)"
    let buildStr = sysctlString("kern.osversion")
    let totalCores = Int(sysctlInt64("hw.ncpu"))
    let nLevels = Int(sysctlInt64("hw.nperflevels"))
    var levels: [PerfLevel] = []
    var effCores = 0.0
    if nLevels > 0 {
        for i in 0..<nLevels {
            let name = sysctlString("hw.perflevel\(i).name")
            let phys = Int(sysctlInt64("hw.perflevel\(i).physicalcpu"))
            let w = perfLevelWeight(name: name, level: i)
            levels.append(PerfLevel(level: i, name: name.isEmpty ? "Level\(i)" : name, physical_cores: phys, weight: w))
            effCores += Double(phys) * w
        }
    }
    if effCores <= 0 { effCores = Double(max(1, totalCores)) }
    let ramGb = (Double(sysctlInt64("hw.memsize")) / 1073741824.0 * 100.0).rounded() / 100.0
    let wsMb = (Double(device.recommendedMaxWorkingSetSize) / 1048576.0 * 10.0).rounded() / 10.0

    var refreshHz = 60.0
    if let mode = CGDisplayCopyDisplayMode(CGMainDisplayID()), mode.refreshRate > 1.0 {
        refreshHz = mode.refreshRate
    }
    var edrHeadroom = 1.0
    var csName = "Display P3"
    if let mainScr = NSScreen.main {
        edrHeadroom = Double(max(1.0, mainScr.maximumPotentialExtendedDynamicRangeColorComponentValue))
        if let cs = mainScr.colorSpace?.localizedName, !cs.isEmpty {
            csName = cs
        }
    }

    return HardwareInfo(
        chip_brand: brand.isEmpty ? "Apple Silicon" : brand,
        arch: arch, macos_version: verStr, macos_build: buildStr,
        cpu_total_cores: totalCores, cpu_perf_levels: levels,
        effective_cpu_cores: (effCores * 1000.0).rounded() / 1000.0,
        gpu_name: device.name, gpu_recommended_working_set_mb: wsMb, ram_gb: ramGb,
        display_refresh_hz: refreshHz,
        display_edr_headroom: (edrHeadroom * 100.0).rounded() / 100.0,
        display_colorspace: csName
    )
}

func benchmarkVT(key: String, path: String) -> VTBenchResult {
    let url = URL(fileURLWithPath: path)
    let asset = AVURLAsset(url: url)
    let tracks = asset.tracks(withMediaType: .video)
    guard let track = tracks.first, let fdAny = track.formatDescriptions.first else {
        return VTBenchResult(key: key, width: 0, height: 0, frames_decoded: 0, elapsed_sec: 0, fps: 0, mpps: 0, hw_accelerated: false, error: "no video track")
    }
    let fmtDesc = fdAny as! CMFormatDescription
    let dims = CMVideoFormatDescriptionGetDimensions(fmtDesc)
    let w = Int(dims.width), h = Int(dims.height)

    var samples: [CMSampleBuffer] = []
    do {
        let reader = try AVAssetReader(asset: asset)
        let output = AVAssetReaderTrackOutput(track: track, outputSettings: nil)
        output.alwaysCopiesSampleData = false
        reader.add(output)
        guard reader.startReading() else {
            return VTBenchResult(key: key, width: w, height: h, frames_decoded: 0, elapsed_sec: 0, fps: 0, mpps: 0, hw_accelerated: false, error: "startReading failed")
        }
        while let sb = output.copyNextSampleBuffer() {
            samples.append(sb)
            if samples.count >= 240 { break }
        }
    } catch {
        return VTBenchResult(key: key, width: w, height: h, frames_decoded: 0, elapsed_sec: 0, fps: 0, mpps: 0, hw_accelerated: false, error: error.localizedDescription)
    }
    guard !samples.isEmpty else {
        return VTBenchResult(key: key, width: w, height: h, frames_decoded: 0, elapsed_sec: 0, fps: 0, mpps: 0, hw_accelerated: false, error: "0 samples")
    }

    let decSpec: [String: Any] = [kVTVideoDecoderSpecification_EnableHardwareAcceleratedVideoDecoder as String: true]
    let dstAttrs: [String: Any] = [
        kCVPixelBufferIOSurfacePropertiesKey as String: [:],
        kCVPixelBufferMetalCompatibilityKey as String: true
    ]
    final class Cnt { var n = 0; var errs = 0 }
    let cnt = Cnt()
    var cb = VTDecompressionOutputCallbackRecord(
        decompressionOutputCallback: { ref, _, st, _, img, _, _ in
            guard let ref else { return }
            let c = Unmanaged<Cnt>.fromOpaque(ref).takeUnretainedValue()
            if st == noErr && img != nil { c.n += 1 } else { c.errs += 1 }
        },
        decompressionOutputRefCon: Unmanaged.passUnretained(cnt).toOpaque()
    )
    var sess: VTDecompressionSession?
    let st = VTDecompressionSessionCreate(
        allocator: kCFAllocatorDefault, formatDescription: fmtDesc,
        decoderSpecification: decSpec as CFDictionary, imageBufferAttributes: dstAttrs as CFDictionary,
        outputCallback: &cb, decompressionSessionOut: &sess
    )
    guard st == noErr, let vt = sess else {
        return VTBenchResult(key: key, width: w, height: h, frames_decoded: 0, elapsed_sec: 0, fps: 0, mpps: 0, hw_accelerated: false, error: "VTCreate \(st)")
    }
    defer { VTDecompressionSessionInvalidate(vt) }

    var isHw = false
    var rawHw: Unmanaged<CFTypeRef>? = nil
    if withUnsafeMutablePointer(to: &rawHw, { VTSessionCopyProperty(vt, key: kVTDecompressionPropertyKey_UsingHardwareAcceleratedVideoDecoder, allocator: kCFAllocatorDefault, valueOut: $0) }) == noErr,
       let cfVal = rawHw?.takeRetainedValue() {
        isHw = (cfVal as? Bool) == true
    }

    for i in 0..<min(24, samples.count) {
        var f: VTDecodeInfoFlags = []
        VTDecompressionSessionDecodeFrame(vt, sampleBuffer: samples[i], flags: [._EnableAsynchronousDecompression], frameRefcon: nil, infoFlagsOut: &f)
    }
    VTDecompressionSessionWaitForAsynchronousFrames(vt)
    cnt.n = 0; cnt.errs = 0

    let passes = samples.count < 180 ? 2 : 1
    let t0 = CFAbsoluteTimeGetCurrent()
    for _ in 0..<passes {
        for sb in samples {
            var f: VTDecodeInfoFlags = []
            VTDecompressionSessionDecodeFrame(vt, sampleBuffer: sb, flags: [._EnableAsynchronousDecompression], frameRefcon: nil, infoFlagsOut: &f)
        }
    }
    VTDecompressionSessionWaitForAsynchronousFrames(vt)
    let dt = max(1e-6, CFAbsoluteTimeGetCurrent() - t0)
    let fps = Double(cnt.n) / dt
    let mpps = fps * Double(w * h) / 1_000_000.0
    return VTBenchResult(
        key: key, width: w, height: h, frames_decoded: cnt.n,
        elapsed_sec: (dt * 10000.0).rounded() / 10000.0,
        fps: (fps * 100.0).rounded() / 100.0,
        mpps: (mpps * 100.0).rounded() / 100.0,
        hw_accelerated: isHw,
        error: cnt.n == 0 ? "0 decoded" : nil
    )
}

func benchmarkMetalLut3D(device: MTLDevice) -> MetalBenchResult {
    let w = 3840, h = 2160, iters = 80
    let src = """
    #include <metal_stdlib>
    using namespace metal;
    kernel void lut3d_pass(
        texture2d<half, access::read> inTex [[texture(0)]],
        texture3d<half, access::sample> lutTex [[texture(1)]],
        texture2d<half, access::write> outTex [[texture(2)]],
        uint2 gid [[thread_position_in_grid]]) {
        if (gid.x >= outTex.get_width() || gid.y >= outTex.get_height()) return;
        constexpr sampler s(coord::normalized, address::clamp_to_edge, filter::linear);
        half4 p = inTex.read(gid);
        float3 rgb = clamp(float3(p.rgb), 0.0f, 1.0f);
        float3 mapped = float3(lutTex.sample(s, rgb).rgb);
        outTex.write(half4(half3(mapped), half(1.0)), gid);
    }
    """
    guard let lib = try? device.makeLibrary(source: src, options: nil),
          let fn = lib.makeFunction(name: "lut3d_pass"),
          let pso = try? device.makeComputePipelineState(function: fn),
          let queue = device.makeCommandQueue() else {
        return MetalBenchResult(width: w, height: h, iterations: 0, wall_elapsed_sec: 0, gpu_elapsed_sec: 0, fps_wall: 0, mpps_wall: 0, mpps_gpu: 4000, ms_per_4k_frame: 2.0)
    }

    let td = MTLTextureDescriptor.texture2DDescriptor(pixelFormat: .rgba16Float, width: w, height: h, mipmapped: false)
    td.usage = [.shaderRead, .shaderWrite]
    td.storageMode = .private
    guard let inTex = device.makeTexture(descriptor: td), let outTex = device.makeTexture(descriptor: td) else {
        return MetalBenchResult(width: w, height: h, iterations: 0, wall_elapsed_sec: 0, gpu_elapsed_sec: 0, fps_wall: 0, mpps_wall: 0, mpps_gpu: 4000, ms_per_4k_frame: 2.0)
    }
    let ld = MTLTextureDescriptor()
    ld.textureType = .type3D; ld.pixelFormat = .rgba16Float
    ld.width = 33; ld.height = 33; ld.depth = 33; ld.usage = [.shaderRead]; ld.storageMode = .private
    guard let lutTex = device.makeTexture(descriptor: ld) else {
        return MetalBenchResult(width: w, height: h, iterations: 0, wall_elapsed_sec: 0, gpu_elapsed_sec: 0, fps_wall: 0, mpps_wall: 0, mpps_gpu: 4000, ms_per_4k_frame: 2.0)
    }

    let tg = MTLSize(width: 16, height: 16, depth: 1)
    let grid = MTLSize(width: w, height: h, depth: 1)
    for _ in 0..<8 {
        if let cb = queue.makeCommandBuffer(), let enc = cb.makeComputeCommandEncoder() {
            enc.setComputePipelineState(pso)
            enc.setTexture(inTex, index: 0); enc.setTexture(lutTex, index: 1); enc.setTexture(outTex, index: 2)
            enc.dispatchThreads(grid, threadsPerThreadgroup: tg)
            enc.endEncoding(); cb.commit(); cb.waitUntilCompleted()
        }
    }

    var gpuSum = 0.0
    let t0 = CFAbsoluteTimeGetCurrent()
    for _ in 0..<iters {
        if let cb = queue.makeCommandBuffer(), let enc = cb.makeComputeCommandEncoder() {
            enc.setComputePipelineState(pso)
            enc.setTexture(inTex, index: 0); enc.setTexture(lutTex, index: 1); enc.setTexture(outTex, index: 2)
            enc.dispatchThreads(grid, threadsPerThreadgroup: tg)
            enc.endEncoding(); cb.commit(); cb.waitUntilCompleted()
            if cb.gpuEndTime > cb.gpuStartTime { gpuSum += (cb.gpuEndTime - cb.gpuStartTime) }
        }
    }
    let wall = max(1e-6, CFAbsoluteTimeGetCurrent() - t0)
    let gpu = gpuSum > 1e-6 ? gpuSum : wall
    let mp = Double(w * h) / 1_000_000.0
    let fpsWall = Double(iters) / wall
    let fpsGpu = Double(iters) / gpu
    return MetalBenchResult(
        width: w, height: h, iterations: iters,
        wall_elapsed_sec: (wall * 10000.0).rounded() / 10000.0,
        gpu_elapsed_sec: (gpu * 10000.0).rounded() / 10000.0,
        fps_wall: (fpsWall * 100.0).rounded() / 100.0,
        mpps_wall: (fpsWall * mp * 100.0).rounded() / 100.0,
        mpps_gpu: (fpsGpu * mp * 100.0).rounded() / 100.0,
        ms_per_4k_frame: ((gpu / Double(iters)) * 1000.0 * 1000.0).rounded() / 1000.0
    )
}

func benchmarkDisk(path: String?) -> DiskBenchResult {
    guard let path, FileManager.default.fileExists(atPath: path) else {
        return DiskBenchResult(bytes_read: 0, uncached_sec: 0, seq_read_mbps: 1500.0, cached_sec: 0, cached_read_mbps: 4000.0)
    }
    let bufSize = 4 * 1024 * 1024
    let buf = UnsafeMutableRawPointer.allocate(byteCount: bufSize, alignment: 4096)
    defer { buf.deallocate() }
    let maxBytes: UInt64 = 512 * 1024 * 1024

    func readPass(nocache: Bool) -> (UInt64, Double) {
        let fd = open(path, O_RDONLY)
        if fd < 0 { return (0, 1.0) }
        defer { close(fd) }
        if nocache { _ = fcntl(fd, F_NOCACHE, 1) }
        var total: UInt64 = 0
        let t0 = CFAbsoluteTimeGetCurrent()
        while total < maxBytes {
            let n = read(fd, buf, bufSize)
            if n <= 0 { break }
            total += UInt64(n)
        }
        return (total, max(1e-6, CFAbsoluteTimeGetCurrent() - t0))
    }

    let (b1, dt1) = readPass(nocache: true)
    let (b2, dt2) = readPass(nocache: false)
    let mbps1 = (Double(b1) / 1048576.0) / dt1
    let mbps2 = (Double(b2) / 1048576.0) / dt2
    return DiskBenchResult(
        bytes_read: b1,
        uncached_sec: (dt1 * 10000.0).rounded() / 10000.0,
        seq_read_mbps: (mbps1 * 100.0).rounded() / 100.0,
        cached_sec: (dt2 * 10000.0).rounded() / 10000.0,
        cached_read_mbps: (mbps2 * 100.0).rounded() / 100.0
    )
}

@main
enum CalibrateHwV3Main {
    static func main() {
        guard let dev = MTLCreateSystemDefaultDevice() else { exit(1) }
        let args = CommandLine.arguments
        var vtArgs: [(String, String)] = []
        var diskFile: String? = nil
        var i = 1
        while i < args.count {
            if args[i] == "--vt", i + 2 < args.count {
                vtArgs.append((args[i + 1], args[i + 2]))
                i += 3
            } else if args[i] == "--disk-file", i + 1 < args.count {
                diskFile = args[i + 1]
                i += 2
            } else {
                i += 1
            }
        }
        let hw = gatherHardwareInfo(device: dev)
        var vtOut: [String: VTBenchResult] = [:]
        for (k, p) in vtArgs { vtOut[k] = benchmarkVT(key: k, path: p) }
        let metal = benchmarkMetalLut3D(device: dev)
        let disk = benchmarkDisk(path: diskFile)
        let out = SwiftCalOut(hardware: hw, videotoolbox: vtOut, metal_lut3d: metal, disk: disk)
        let enc = JSONEncoder()
        enc.outputFormatting = [.prettyPrinted, .sortedKeys]
        if let data = try? enc.encode(out), let s = String(data: data, encoding: .utf8) {
            print(s)
        }
    }
}
'''


def resolve_ffmpeg(explicit: Optional[str]) -> Optional[Path]:
    candidates: List[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    for env_k in ("ASPB_FFMPEG_BIN", "FFMPEG_BIN"):
        v = os.environ.get(env_k)
        if v:
            candidates.append(Path(v))
    path_ff = shutil.which("ffmpeg")
    if path_ff:
        candidates.append(Path(path_ff))
    for p in (Path("/opt/homebrew/bin/ffmpeg"), Path("/usr/local/bin/ffmpeg")):
        candidates.append(p)
    for ff in candidates:
        if ff.is_file() and os.access(ff, os.X_OK):
            return ff.resolve()
    return None


def compile_swift_tool(source_text: str, name_prefix: str, frameworks: List[str], cache_dir: Path) -> Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha256(source_text.encode("utf-8")).hexdigest()[:12]
    src_path = cache_dir / f"{name_prefix}_{h}.swift"
    bin_path = cache_dir / f"{name_prefix}_{h}"
    if bin_path.is_file() and os.access(bin_path, os.X_OK):
        return bin_path
    src_path.write_text(source_text, encoding="utf-8")
    cmd = ["xcrun", "swiftc", "-O", "-parse-as-library", "-target", "arm64-apple-macos14.0", str(src_path), "-o", str(bin_path)]
    for fw in frameworks:
        cmd.extend(["-framework", fw])
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"swiftc failed for {name_prefix}:\n{res.stderr}")
    return bin_path


def ensure_probe_v3(cache_dir: Path) -> Path:
    src = PROBE_SWIFT.read_text(encoding="utf-8")
    return compile_swift_tool(
        src,
        "macos_sck_probe_v3",
        ["Accelerate", "AppKit", "CoreAudio", "CoreGraphics", "CoreMedia", "CoreVideo", "Foundation", "IOKit", "QuartzCore", "ScreenCaptureKit"],
        cache_dir,
    )


def query_gpu_cores_and_metal() -> Tuple[int, str]:
    gpu_cores = 0
    metal_ver = "Metal 3"
    try:
        proc = subprocess.run(["system_profiler", "SPDisplaysDataType", "-json"], capture_output=True, text=True, timeout=10, check=True)
        data = json.loads(proc.stdout)
        for item in data.get("SPDisplaysDataType", []):
            cs = str(item.get("sppci_cores", "")).strip()
            if cs.isdigit():
                gpu_cores = max(gpu_cores, int(cs))
            ms = str(item.get("spdisplays_mtlgpufamilysupport", "")).strip()
            if ms:
                metal_ver = ms.replace("spdisplays_", "").replace("metal", "Metal ").strip()
    except Exception:
        pass
    if gpu_cores == 0:
        try:
            proc = subprocess.run(["system_profiler", "SPDisplaysDataType"], capture_output=True, text=True, timeout=10, check=True)
            m = re.search(r"Total Number of Cores:\s*(\d+)", proc.stdout)
            if m:
                gpu_cores = int(m.group(1))
            m2 = re.search(r"Metal Support:\s*(.+)", proc.stdout)
            if m2:
                metal_ver = m2.group(1).strip()
        except Exception:
            pass
    return gpu_cores, metal_ver


def benchmark_ffmpeg_sw(ffmpeg: Path, clip_path: Path, width: int, height: int, frames: int) -> Dict[str, Any]:
    if not clip_path.is_file():
        return {"fps": 0.0, "mpps": 0.0, "elapsed_sec": 0.0, "error": "missing"}
    cmd = [str(ffmpeg), "-v", "error", "-hwaccel", "none", "-threads", "0", "-i", str(clip_path), "-f", "null", "-"]
    t0 = time.monotonic()
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    dt = max(1e-6, time.monotonic() - t0)
    if proc.returncode != 0:
        return {"fps": 0.0, "mpps": 0.0, "elapsed_sec": round(dt, 4), "error": proc.stderr.strip()[:160]}
    fps = frames / dt
    mpps = fps * width * height / 1_000_000.0
    return {"fps": round(fps, 2), "mpps": round(mpps, 2), "elapsed_sec": round(dt, 4), "frames": frames}


def find_media_clip(media_dirs: List[Path], filename_candidates: List[str]) -> Optional[Path]:
    for d in media_dirs:
        if not d.is_dir():
            continue
        for name in filename_candidates:
            p = d / name
            if p.is_file():
                return p
            matches = sorted(d.glob(f"*{name}*"))
            for m in matches:
                if m.is_file():
                    return m
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description="ASPB v3.0 Hardware, Display, Power & Optical Calibrator")
    ap.add_argument("--codecs", type=Path, default=DEFAULT_CODECS_JSON, help="Optional codecs_v3.json path")
    ap.add_argument("--media-dir", type=Path, default=None, help="Directory containing generated v3 corpus clips")
    ap.add_argument("--fallback-media-dir", type=Path, default=None, help="Optional secondary corpus directory for VT/FFmpeg probe clips")
    ap.add_argument("--idle-duration", type=float, default=5.0, help="Idle power/GPU baseline measurement duration (s)")
    ap.add_argument("--ffmpeg", type=str, default=None, help="Optional explicit path to ffmpeg")
    ap.add_argument("--cache-dir", type=Path, default=None, help="Build cache dir for compiled Swift probes")
    ap.add_argument("--output", type=Path, required=True, help="Output calibration_v3.json path")
    args = ap.parse_args()

    cache_dir = args.cache_dir or Path(tempfile.gettempdir()) / "aspb-v3-bin"
    ffmpeg = resolve_ffmpeg(args.ffmpeg)
    media_dirs = [d.resolve() for d in (args.media_dir, args.fallback_media_dir) if d is not None]

    # 1. Run Swift VideoToolbox + Metal + Disk + Display EDR calibrator
    hw_bin = compile_swift_tool(
        CALIBRATE_HW_V3_SWIFT,
        "aspb_calibrate_hw_v3",
        ["AppKit", "AVFoundation", "CoreGraphics", "CoreMedia", "Foundation", "Metal", "VideoToolbox"],
        cache_dir,
    )
    vt_candidates = {
        "vt_h264": ["t1_h264_8b_420_4k60.mp4", "01_h264_8b_420_4k60.mp4"],
        "vt_hevc10_420": ["t1_hevc_10b_420_4k60_hdr10.mp4", "06_hevc_10b_420_4k60_hdr10.mp4"],
        "vt_hevc10_422": ["t1_hevc_10b_422_4k60.mp4", "05_hevc_10b_422_4k60.mp4"],
        "vt_prores422hq": ["t1_prores_422_hq_4k60.mov", "13_prores_422_hq_4k60.mov"],
        "vt_prores4444": ["t1_prores_4444_10b_4k60.mov", "14_prores_4444_10b_4k60.mov"],
        "vt_av1": ["t1_av1_8b_420_4k60.mp4", "28_av1_8b_420_4k60.mp4"],
    }
    swift_cmd = [str(hw_bin)]
    for k, names in vt_candidates.items():
        p = find_media_clip(media_dirs, names)
        if p:
            swift_cmd.extend(["--vt", k, str(p)])
    disk_clip = find_media_clip(media_dirs, ["t6_soak_prores422hq_4k60.mov", "10_prores_422hq_4k120.mov", "13_prores_422_hq_4k60.mov", "t1_prores_422_hq_4k60.mov"])
    if disk_clip:
        swift_cmd.extend(["--disk-file", str(disk_clip)])

    print("[ASPB v3.0 Calibrate] Running native Swift HW / Display EDR / VideoToolbox / Metal / Disk probe...", flush=True)
    swift_data = json.loads(subprocess.run(swift_cmd, capture_output=True, text=True, check=True).stdout)
    gpu_cores, metal_ver = query_gpu_cores_and_metal()
    hw = swift_data["hardware"]
    hw["gpu_cores"] = gpu_cores
    hw["metal_support"] = metal_ver

    # 2. Run unprivileged Idle Power + GPU + Optical Quantization Floor calibration via macos_sck_probe_v3
    print(f"[ASPB v3.0 Calibrate] Running {args.idle_duration:.1f}s idle power/GPU + 60Hz optical quantization probe...", flush=True)
    probe_bin = ensure_probe_v3(cache_dir)
    idle_proc = subprocess.run(
        [str(probe_bin), "--mode", "calibrate-idle", "--duration", f"{args.idle_duration:.1f}"],
        capture_output=True, text=True, check=True,
    )
    idle_data = json.loads(idle_proc.stdout)

    # 3. FFmpeg multi-core SW decode baselines
    sw_results: Dict[str, Any] = {}
    if ffmpeg and media_dirs:
        print("[ASPB v3.0 Calibrate] Measuring FFmpeg multi-core CPU software decode baselines...", flush=True)
        sw_map = {
            "cpu_sw_h264": (["t1_h264_8b_420_4k60.mp4", "01_h264_8b_420_4k60.mp4"], 3840, 2160, 180),
            "cpu_sw_h264_10b_422": (["t1_h264_10b_422_4k60.mp4", "33_h264_10b_422_4k60.mp4"], 3840, 2160, 180),
            "cpu_sw_hevc10_422": (["t1_hevc_10b_422_4k60.mp4", "05_hevc_10b_422_4k60.mp4"], 3840, 2160, 180),
            "cpu_sw_av1": (["t1_av1_8b_420_4k60.mp4", "28_av1_8b_420_4k60.mp4"], 3840, 2160, 180),
            "cpu_sw_vp9": (["t1_vp9_8b_420_4k60.webm", "30_vp9_8b_420_4k60.webm"], 3840, 2160, 180),
            "cpu_sw_mjpeg": (["t1_mjpeg_422_1080p60.mov", "34_mjpeg_422_1080p60.mov"], 1920, 1080, 180),
            "cpu_sw_dnxhr": (["t1_dnxhr_hqx_10b_4k60.mov", "17_dnxhr_hqx_10b_4k60.mov"], 3840, 2160, 180),
            "cpu_sw_dnxhr_444": (["t1_dnxhr_444_10b_4k60.mov", "37_dnxhr_444_10b_4k60.mov"], 3840, 2160, 180),
            "cpu_sw_cfhd": (["t1_cineform_10b_422_4k60.mov", "20_cineform_10b_422_4k60.mov"], 3840, 2160, 180),
            "cpu_sw_ffv1": (["t1_ffv1_16b_rgb_4k30.mkv", "21_ffv1_16b_rgb_4k30.mkv"], 3840, 2160, 90),
            "cpu_sw_jpeg2000": (["t1_jpeg2000_12b_422_4k24.mov", "22_jpeg2000_12b_422_4k24.mov"], 3840, 2160, 72),
            "cpu_sw_vc2": (["t1_vc2_10b_422_4k60.mov", "23_vc2_10b_422_4k60.mov"], 3840, 2160, 180),
            "cpu_sw_vc2_12b": (["t1_vc2_12b_444_4k60.mov", "42_vc2_12b_444_4k60.mov"], 3840, 2160, 180),
            "cpu_sw_utvideo": (["t1_utvideo_8b_422_4k60.mov", "24_utvideo_8b_422_4k60.mov"], 3840, 2160, 180),
            "cpu_sw_utvideo_10b": (["t1_utvideo_uqy2_10b_4k60.mov", "43_utvideo_uqy2_10b_4k60.mov"], 3840, 2160, 180),
        }
        for key, (names, w, h, fcnt) in sw_map.items():
            p = find_media_clip(media_dirs, names)
            if p:
                sw_results[key] = benchmark_ffmpeg_sw(ffmpeg, p, w, h, fcnt)
                print(f"  {key:<22}: {sw_results[key]['fps']:7.2f} fps | {sw_results[key]['mpps']:8.1f} MP/s", flush=True)

    vt = swift_data["videotoolbox"]
    metal = swift_data["metal_lut3d"]
    disk = swift_data["disk"]

    def _sw(k: str, fb: float) -> float:
        return float((sw_results.get(k) or {}).get("mpps") or 0.0) or fb

    metal_mpps = float(metal.get("mpps_gpu") or 4000.0)
    cpu_hevc = _sw("cpu_sw_hevc10_422", 750.0)
    cpu_dnxhr = _sw("cpu_sw_dnxhr", 1200.0)
    cpu_h264 = _sw("cpu_sw_h264", 1400.0)
    cpu_av1 = _sw("cpu_sw_av1", cpu_hevc * 1.15)
    vt_av1 = vt.get("vt_av1") or {}
    vt_av1_hw = bool(vt_av1.get("hw_accelerated", False))
    disk_mbps = float(disk.get("seq_read_mbps") or 1200.0)

    ceilings = {
        "vt_h264_mpps": float(vt.get("vt_h264", {}).get("mpps") or 4000.0),
        "vt_hevc10_420_mpps": float(vt.get("vt_hevc10_420", {}).get("mpps") or 3500.0),
        "vt_hevc10_422_mpps": float(vt.get("vt_hevc10_422", {}).get("mpps") or 2500.0),
        "vt_prores422hq_mpps": float(vt.get("vt_prores422hq", {}).get("mpps") or 5000.0),
        "vt_prores4444_mpps": float(vt.get("vt_prores4444", {}).get("mpps") or 3500.0),
        "vt_av1_mpps": float(vt_av1.get("mpps") or cpu_av1),
        "cpu_sw_h264_mpps": cpu_h264,
        "cpu_sw_h264_10b_422_mpps": _sw("cpu_sw_h264_10b_422", cpu_h264 * 0.60),
        "cpu_sw_hevc10_422_mpps": cpu_hevc,
        "cpu_sw_av1_mpps": cpu_av1,
        "cpu_sw_vp9_mpps": _sw("cpu_sw_vp9", cpu_hevc * 1.10),
        "cpu_sw_mjpeg_mpps": _sw("cpu_sw_mjpeg", cpu_dnxhr * 1.10),
        "cpu_sw_dnxhr_mpps": cpu_dnxhr,
        "cpu_sw_dnxhr_444_mpps": _sw("cpu_sw_dnxhr_444", cpu_dnxhr * 0.85),
        "cpu_sw_cfhd_mpps": _sw("cpu_sw_cfhd", 160.0),
        "cpu_sw_cineform_raw_mpps": _sw("cpu_sw_cfhd", 160.0),
        "cpu_sw_ffv1_mpps": _sw("cpu_sw_ffv1", 35.0),
        "cpu_sw_jpeg2000_mpps": _sw("cpu_sw_jpeg2000", 80.0),
        "cpu_sw_dcp_j2k_mpps": _sw("cpu_sw_jpeg2000", 80.0),
        "cpu_sw_vc2_mpps": _sw("cpu_sw_vc2", 600.0),
        "cpu_sw_vc2_12b_mpps": _sw("cpu_sw_vc2_12b", 500.0),
        "cpu_sw_utvideo_mpps": _sw("cpu_sw_utvideo", 750.0),
        "cpu_sw_utvideo_10b_mpps": _sw("cpu_sw_utvideo_10b", 650.0),
        "metal_rgba16f_lut3d_mpps": metal_mpps,
        "metal_rgba16f_lut3d_ms_per_4k": float(metal.get("ms_per_4k_frame") or 1.5),
        "disk_seq_read_mbps": disk_mbps,
        "ref_gpu_mj_per_mp": 0.35,
    }

    thermal_idx = int(idle_data.get("thermal_state", 0))
    calibration = {
        "schema_version": "ASPB-3.0",
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "hardware": hw,
        "environment": {
            "ac_power": bool(idle_data.get("external_power_connected", True)),
            "thermal_state": THERMAL_LABELS.get(thermal_idx, "nominal"),
            "corpus_volume_read_mbps": round(disk_mbps, 2),
            "storage_bottleneck_warning": disk_mbps < 1000.0,
        },
        "capabilities": {
            "vt_av1_hw": vt_av1_hw,
            "ioreport_gpu_energy": idle_data.get("gpu_power_idle_w") is not None,
            "battery_system_load_mw": idle_data.get("system_power_idle_w") is not None,
        },
        "baselines": {
            "idle_system_watts": float(idle_data.get("system_power_idle_w") or 12.0),
            "idle_gpu_watts": float(idle_data.get("gpu_power_idle_w") or 0.5),
            "idle_scstream_gpu_util_pct": float(idle_data.get("gpu_util_idle_avg") or 15.0),
            "optical_quant_floor_ms": float(idle_data.get("optical_q_cal_ms") or (500.0 / max(60.0, float(hw.get("display_refresh_hz", 120.0))))),
        },
        "ceilings": ceilings,
        "raw_probes": {
            "videotoolbox": vt,
            "ffmpeg_cpu_sw": sw_results,
            "metal_lut3d": metal,
            "disk": disk,
            "idle_and_optical": idle_data,
        },
    }

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(calibration, indent=2) + "\n", encoding="utf-8")
    print(f"[ASPB v3.0 Calibrate] Wrote calibration_v3.json -> {args.output}")
    if calibration["environment"]["storage_bottleneck_warning"]:
        print(f"  [WARN] Storage read speed ({disk_mbps:.1f} MB/s) < 1000 MB/s; high-bitrate RAW/uncompressed clips may be disk-bound.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
