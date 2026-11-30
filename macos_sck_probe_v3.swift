import Accelerate
import AppKit
import CoreAudio
import CoreGraphics
import CoreMedia
import CoreVideo
import Darwin
import Foundation
import IOKit
import QuartzCore
import ScreenCaptureKit

// ============================================================================
// ASPB v3.0 — Unified External 120Hz Optical, Audio & OS Telemetry Probe
//
// 100% black-box, vendor-neutral measurement tool for macOS Apple Silicon:
//   1. ScreenCaptureKit (SCStream) up to 120Hz:
//      - .screen: BGRA8 (sRGB) or RGBA16F (Extended Linear Display P3 for HDR EDR)
//      - .audio:  Native per-app audio capture on the identical CMTime host clock
//                 for audio-presence verification & flash-beep A/V sync offset
//   2. ASPB-BARCODE-v1 16-bit odd-parity optical frame-ID tracking:
//      - Strictly separates consecutive-frame cadence jitter (diff == 1) from
//        dropped frames (diff > 1) and explicitly tracks all stalls > 250ms
//        (never silently dropping >1000ms freezes!)
//   3. ASPB-PATCH-v3 calibrated 12-patch ColorChecker + 6-step gray-ramp ROI
//      extraction anchored sub-pixel-accurately to the locked barcode geometry
//   4. Unprivileged OS process-tree & Apple Silicon power/thermal telemetry:
//      - proc_pid_rusage(RUSAGE_INFO_V6): CPU%, ri_phys_footprint, RSS, disk I/O,
//        instructions, cycles, P-core instructions/cycles
//      - IOKit IOAccelerator PerformanceStatistics: GPU util%, memory
//      - libIOReport.dylib ("Energy Model"): non-sudo GPU Energy (nJ -> W & mJ/frame)
//      - IOKit AppleSmartBattery PowerTelemetryData: non-sudo SystemLoad (mW -> W)
//      - ProcessInfo.thermalState: Nominal / Fair / Serious / Critical
//
// Modes:
//   list-windows   List shareable macOS windows (JSON)
//   send-key       Activate app, optionally click relative point, send CGEvent key
//   playback       Steady-state T1/T3/T4 optical + audio + patch + telemetry capture
//   watch-open     T2 black-box cold/warm open-to-first-frame & first-motion latency
//   seek           T5 interactive forward-seek latency & post-seek clean decode
//   soak           T6 sustained 60s soak with 1Hz time-series, memory slope & energy
//   calibrate-idle Calibrate idle power/GPU baseline + CVDisplayLink optical q_cal
// ============================================================================

// MARK: - Codable Report Models

struct WindowSummary: Codable {
    var window_id: UInt32
    var pid: Int32
    var bundle_id: String
    var app_name: String
    var title: String
    var x: Double
    var y: Double
    var width: Double
    var height: Double
    var layer: Int
}

struct BarcodeLockInfo: Codable {
    var locked: Bool
    var x0: Double
    var y_top: Double
    var y_bot: Double
    var cell_width: Double
    var scale_est: Double
    var contrast_avg: Double
    var video_rect_x: Double
    var video_rect_y: Double
    var video_rect_w: Double
    var video_rect_h: Double
}

struct StallEvent: Codable {
    var pts_rel_s: Double
    var dt_ms: Double
    var prev_fid: Int?
    var cur_fid: Int?
}

struct ColorStats: Codable {
    var mean_luma: Double
    var luma_p05: Double
    var luma_p50: Double
    var luma_p95: Double
    var luma_std: Double
    var chroma_sat_mean: Double
    var chroma_sat_p95: Double
    var samples: Int
}

struct PatchSamplingReport: Codable {
    var anchored: Bool
    var samples: Int
    var pixel_format: String
    var patches_rgb: [[Double]]   // 12 x [R, G, B] in [0, 1] (or >1.0 in rgba16f EDR)
    var ramp_rgb: [[Double]]      // 6 x [R, G, B]
    var edr_peak_channel: Double
    var edr_p99_channel: Double
    var edr_active: Bool
    var alpha_roi_luma_mean: Double?
    var alpha_roi_luma_std: Double?
    var measured_dar: Double?
}

struct AudioSyncReport: Codable {
    var audio_captured: Bool
    var audio_active: Bool
    var audio_rms_dbfs: Double
    var audio_peak_dbfs: Double
    var audio_sample_rate: Double
    var audio_channels: Int
    var video_flashes_detected: Int
    var audio_pips_detected: Int
    var av_sync_pairs: Int
    var av_offset_median_ms: Double?
    var av_offset_jitter_ms: Double?
    var av_offsets_ms: [Double]
}

struct SoakBucket: Codable {
    var t_s: Double
    var fps: Double
    var p99_jitter_ms: Double?
    var stalls_gt250ms: Int
    var footprint_mb: Double
    var rss_mb: Double
    var cpu_pct: Double
    var gpu_util_pct: Double
    var gpu_power_w: Double?
    var system_power_w: Double?
    var thermal_state: Int
}

struct SeekTrialEvent: Codable {
    var seek_index: Int
    var keydown_rel_s: Double
    var pre_fid: Int?
    var post_fid: Int?
    var delta_frames: Int?
    var seek_latency_ms: Double?
    var succeeded: Bool
    var post_seek_patches_rgb: [[Double]]?
}

struct SeekReport: Codable {
    var status: String
    var error: String?
    var window: WindowSummary?
    var barcode_locked: Bool
    var seeks_attempted: Int
    var seeks_succeeded: Int
    var seek_latency_median_ms: Double?
    var seek_latency_p95_ms: Double?
    var mean_delta_frames: Double?
    var events: [SeekTrialEvent]
}

struct WatchOpenReport: Codable {
    var status: String
    var error: String?
    var mode_variant: String
    var window: WindowSummary?
    var window_appear_ms: Double?
    var first_nonblack_ms: Double?
    var first_barcode_ms: Double?
    var first_motion_ms: Double?
    var first_barcode_fid: Int?
    var barcode_locked: Bool
    var sc_capture_fps: Double
    var footprint_mb: Double
    var rss_mb: Double
}

struct IdleCalibrationReport: Codable {
    var status: String
    var duration_s: Double
    var gpu_util_idle_avg: Double
    var gpu_power_idle_w: Double?
    var system_power_idle_w: Double?
    var external_power_connected: Bool?
    var battery_temp_c: Double?
    var thermal_state: Int
    var optical_strobe_hz: Double
    var optical_sc_capture_fps: Double
    var optical_p99_jitter_ms: Double
    var optical_q_cal_ms: Double
}

struct CaptureReport: Codable {
    var schema_version: String
    var status: String
    var error: String?
    var screen_recording_granted: Bool
    var window: WindowSummary?
    var pixel_format: String
    var capture_width: Int
    var capture_height: Int
    var capture_elapsed_s: Double
    var window_appear_ms: Double
    var first_nonblack_ms: Double?
    var first_motion_ms: Double?
    var sc_frames_captured: Int
    var sc_capture_fps: Double
    var target_fps: Double

    // Optical ASPB-BARCODE-v1 metrics (fixed: consecutive pacing vs skips vs >250ms stalls)
    var barcode_enabled: Bool
    var barcode_lock: BarcodeLockInfo
    var barcode_reads_valid: Int
    var barcode_reads_invalid: Int
    var barcode_unique_frames: Int
    var barcode_min_id: Int?
    var barcode_max_id: Int?
    var barcode_transitions: Int
    var barcode_consecutive_steps: Int
    var barcode_loop_wraps: Int
    var barcode_skipped_frames: Int
    var barcode_drop_rate: Double?
    var barcode_fps: Double?
    var barcode_p50_interval_ms: Double?
    var barcode_p50_jitter_ms: Double?
    var barcode_p95_jitter_ms: Double?
    var barcode_p99_jitter_ms: Double?
    var max_stall_ms: Double
    var stalls_gt250ms_count: Int
    var stall_events: [StallEvent]

    // Visual perceptual-hash motion metrics (works on non-barcode real camera originals)
    var visual_unique_frames: Int
    var visual_transitions: Int
    var visual_fps: Double
    var visual_p50_interval_ms: Double
    var visual_p95_jitter_ms: Double
    var visual_p99_jitter_ms: Double
    var is_black_screen: Bool
    var is_frozen: Bool
    var color_stats: ColorStats

    // ASPB-PATCH-v3 & Audio Sync
    var patch_sampling: PatchSamplingReport
    var audio_sync: AudioSyncReport

    // Process + GPU + Non-Sudo Power + Thermal Telemetry (RUSAGE_INFO_V6 + IOReport + SmartBattery)
    var target_pid: Int32
    var cpu_pct_avg: Double
    var cpu_pct_peak: Double
    var rss_peak_mb: Double
    var footprint_start_mb: Double
    var footprint_end_mb: Double
    var footprint_peak_mb: Double
    var footprint_slope_mb_per_min: Double
    var disk_read_mb: Double
    var cpu_instructions: UInt64
    var cpu_cycles: UInt64
    var cpu_p_instructions: UInt64
    var cpu_p_cycles: UInt64
    var gpu_device_util_avg: Double
    var gpu_device_util_peak: Double
    var gpu_renderer_util_avg: Double
    var gpu_tiler_util_avg: Double
    var gpu_mem_peak_mb: Double
    var gpu_energy_joules: Double?
    var gpu_power_avg_w: Double?
    var gpu_mj_per_frame: Double?
    var system_power_avg_w: Double?
    var system_power_peak_w: Double?
    var system_energy_joules: Double?
    var system_mj_per_frame: Double?
    var external_power_connected: Bool?
    var battery_temp_c: Double?
    var thermal_state_start: Int
    var thermal_state_peak: Int
    var telemetry_samples: Int

    // Soak-specific summary (populated when mode == "soak")
    var fps_first_15s: Double?
    var fps_last_15s: Double?
    var fps_retention_ratio: Double?
    var soak_series: [SoakBucket]?
}

// MARK: - Math Helpers

func percentile(_ values: [Double], _ p: Double) -> Double {
    guard !values.isEmpty else { return 0.0 }
    let s = values.sorted()
    let idx = min(s.count - 1, max(0, Int(ceil(Double(s.count) * p)) - 1))
    return s[idx]
}

func computeSlopeMBPerMin(_ samples: [(t: Double, mb: Double)], minTimeS: Double = 0.0) -> Double {
    let filtered = samples.filter { $0.t >= minTimeS }
    let pts = filtered.count >= 4 ? filtered : samples
    guard pts.count >= 3 else { return 0.0 }
    let n = Double(pts.count)
    let meanT = pts.reduce(0.0) { $0 + $1.t } / n
    let meanY = pts.reduce(0.0) { $0 + $1.mb } / n
    var num = 0.0
    var den = 0.0
    for p in pts {
        let dt = p.t - meanT
        num += dt * (p.mb - meanY)
        den += dt * dt
    }
    if den < 1e-6 { return 0.0 }
    return (num / den) * 60.0
}

// Convert IEEE 754 binary16 (Float16 bit pattern) to Double (portable across Swift toolchains)
@inline(__always)
func float16BitsToDouble(_ h: UInt16) -> Double {
    let sign = (h & 0x8000) != 0 ? -1.0 : 1.0
    let exp = Int((h >> 10) & 0x1F)
    let frac = Int(h & 0x03FF)
    if exp == 0 {
        return sign * scalbn(Double(frac), -24)
    } else if exp == 31 {
        return frac == 0 ? (sign * Double.infinity) : Double.nan
    } else {
        return sign * scalbn(Double(1024 + frac), exp - 25)
    }
}

// Linear Display P3 -> Linear Rec.709/sRGB 3x3 matrix (D65)
@inline(__always)
func linearP3ToLinearSRGB(_ r: Double, _ g: Double, _ b: Double) -> (Double, Double, Double) {
    let sr =  1.2249401 * r - 0.2249401 * g + 0.0000000 * b
    let sg = -0.0420569 * r + 1.0420569 * g + 0.0000000 * b
    let sb = -0.0196376 * r - 0.0786361 * g + 1.0982737 * b
    return (sr, sg, sb)
}

@inline(__always)
func linearToSRGB(_ c: Double) -> Double {
    if c <= 0.0 { return 0.0 }
    if c <= 0.0031308 { return 12.92 * c }
    return 1.055 * pow(c, 1.0 / 2.4) - 0.055
}

// MARK: - Non-Sudo Apple Silicon Power, GPU, Thermal & RUSAGE_INFO_V6 Telemetry

struct GpuSample {
    var deviceUtil: Double = 0
    var rendererUtil: Double = 0
    var tilerUtil: Double = 0
    var inUseMemMB: Double = 0
}

func readAppleSiliconGpuStats() -> GpuSample {
    var result = GpuSample()
    var iter: io_iterator_t = 0
    guard let matching = IOServiceMatching("IOAccelerator") else { return result }
    guard IOServiceGetMatchingServices(kIOMainPortDefault, matching, &iter) == KERN_SUCCESS else { return result }
    defer { IOObjectRelease(iter) }

    var service = IOIteratorNext(iter)
    while service != 0 {
        defer { IOObjectRelease(service); service = IOIteratorNext(iter) }
        if let props = IORegistryEntryCreateCFProperty(service, "PerformanceStatistics" as CFString, kCFAllocatorDefault, 0)?.takeRetainedValue() as? [String: Any] {
            if let v = props["Device Utilization %"] as? NSNumber { result.deviceUtil = max(result.deviceUtil, v.doubleValue) }
            if let v = props["Renderer Utilization %"] as? NSNumber { result.rendererUtil = max(result.rendererUtil, v.doubleValue) }
            if let v = props["Tiler Utilization %"] as? NSNumber { result.tilerUtil = max(result.tilerUtil, v.doubleValue) }
            if let v = props["In use system memory"] as? NSNumber { result.inUseMemMB = max(result.inUseMemMB, v.doubleValue / 1_048_576.0) }
        }
    }
    return result
}

struct BatteryPowerSample {
    var systemLoadW: Double?
    var externalConnected: Bool?
    var tempC: Double?
}

func readSmartBatteryPower() -> BatteryPowerSample {
    var out = BatteryPowerSample()
    var iter: io_iterator_t = 0
    guard let matching = IOServiceMatching("AppleSmartBattery"),
          IOServiceGetMatchingServices(kIOMainPortDefault, matching, &iter) == KERN_SUCCESS else { return out }
    defer { IOObjectRelease(iter) }
    let svc = IOIteratorNext(iter)
    guard svc != 0 else { return out }
    defer { IOObjectRelease(svc) }

    if let ext = IORegistryEntryCreateCFProperty(svc, "ExternalConnected" as CFString, kCFAllocatorDefault, 0)?.takeRetainedValue() as? NSNumber {
        out.externalConnected = ext.boolValue
    }
    if let temp = IORegistryEntryCreateCFProperty(svc, "Temperature" as CFString, kCFAllocatorDefault, 0)?.takeRetainedValue() as? NSNumber {
        // AppleSmartBattery Temperature is reported in centi-degrees Celsius (e.g. 3120 -> 31.20 C)
        out.tempC = temp.doubleValue / 100.0
    }
    if let ptd = IORegistryEntryCreateCFProperty(svc, "PowerTelemetryData" as CFString, kCFAllocatorDefault, 0)?.takeRetainedValue() as? [String: Any] {
        if let loadMw = ptd["SystemLoad"] as? NSNumber, loadMw.doubleValue > 0 {
            out.systemLoadW = loadMw.doubleValue / 1000.0
        } else if let pinMw = ptd["SystemPowerIn"] as? NSNumber, pinMw.doubleValue > 0 {
            out.systemLoadW = pinMw.doubleValue / 1000.0
        }
    }
    return out
}

// Non-sudo libIOReport.dylib GPU Energy reader (nanojoules -> Joules / Watts)
final class IOReportEnergyReader {
    private typealias CopyChFn = @convention(c) (CFString?, CFString?, UInt64, UInt64, UInt64) -> Unmanaged<CFDictionary>?
    private typealias CreateSubFn = @convention(c) (UnsafeMutableRawPointer?, CFMutableDictionary, UnsafeMutablePointer<Unmanaged<CFMutableDictionary>?>?, UInt64, CFTypeRef?) -> UnsafeMutableRawPointer?
    private typealias CreateSamplesFn = @convention(c) (UnsafeMutableRawPointer, CFMutableDictionary, CFTypeRef?) -> Unmanaged<CFDictionary>?
    private typealias CreateDeltaFn = @convention(c) (CFDictionary, CFDictionary, CFTypeRef?) -> Unmanaged<CFDictionary>?
    private typealias SimpleIntFn = @convention(c) (CFDictionary, Int32) -> Int64
    private typealias GetNameFn = @convention(c) (CFDictionary) -> Unmanaged<CFString>?
    private typealias GetUnitFn = @convention(c) (CFDictionary) -> Unmanaged<CFString>?
    private typealias IterateFn = @convention(c) (CFDictionary, @convention(block) (CFDictionary) -> Int32) -> Void

    private var handle: UnsafeMutableRawPointer?
    private var sub: UnsafeMutableRawPointer?
    private var subCh: CFMutableDictionary?
    private var fnCreateSamples: CreateSamplesFn?
    private var fnCreateDelta: CreateDeltaFn?
    private var fnSimpleInt: SimpleIntFn?
    private var fnGetName: GetNameFn?
    private var fnGetUnit: GetUnitFn?
    private var fnIterate: IterateFn?

    private var prevSample: CFDictionary?
    private var prevTime: Double = 0
    private(set) var available: Bool = false

    init() {
        guard let h = dlopen("/usr/lib/libIOReport.dylib", RTLD_NOW) else { return }
        guard let sCopy = dlsym(h, "IOReportCopyChannelsInGroup"),
              let sSub = dlsym(h, "IOReportCreateSubscription"),
              let sSamp = dlsym(h, "IOReportCreateSamples"),
              let sDelta = dlsym(h, "IOReportCreateSamplesDelta"),
              let sInt = dlsym(h, "IOReportSimpleGetIntegerValue"),
              let sName = dlsym(h, "IOReportChannelGetChannelName"),
              let sUnit = dlsym(h, "IOReportChannelGetUnitLabel"),
              let sIter = dlsym(h, "IOReportIterate") else {
            dlclose(h)
            return
        }
        let copyCh = unsafeBitCast(sCopy, to: CopyChFn.self)
        let createSub = unsafeBitCast(sSub, to: CreateSubFn.self)
        guard let ch = copyCh("Energy Model" as CFString, nil, 0, 0, 0)?.takeRetainedValue(),
              let mut = CFDictionaryCreateMutableCopy(kCFAllocatorDefault, 0, ch) else {
            dlclose(h)
            return
        }
        var outCh: Unmanaged<CFMutableDictionary>? = nil
        guard let subscription = createSub(nil, mut, &outCh, 0, nil),
              let subscribedCh = outCh?.takeRetainedValue() else {
            dlclose(h)
            return
        }
        self.handle = h
        self.sub = subscription
        self.subCh = subscribedCh
        self.fnCreateSamples = unsafeBitCast(sSamp, to: CreateSamplesFn.self)
        self.fnCreateDelta = unsafeBitCast(sDelta, to: CreateDeltaFn.self)
        self.fnSimpleInt = unsafeBitCast(sInt, to: SimpleIntFn.self)
        self.fnGetName = unsafeBitCast(sName, to: GetNameFn.self)
        self.fnGetUnit = unsafeBitCast(sUnit, to: GetUnitFn.self)
        self.fnIterate = unsafeBitCast(sIter, to: IterateFn.self)
        self.available = true
        self.prevSample = self.fnCreateSamples?(subscription, subscribedCh, nil)?.takeRetainedValue()
        self.prevTime = CACurrentMediaTime()
    }

    // Returns (deltaGpuJoules, deltaSec) since previous poll
    func pollDelta() -> (gpuJoules: Double, dtSec: Double)? {
        guard available, let sub, let subCh,
              let createSamples = fnCreateSamples,
              let createDelta = fnCreateDelta,
              let simpleInt = fnSimpleInt,
              let getName = fnGetName,
              let getUnit = fnGetUnit,
              let iterate = fnIterate else { return nil }
        let now = CACurrentMediaTime()
        guard let cur = createSamples(sub, subCh, nil)?.takeRetainedValue() else { return nil }
        defer {
            prevSample = cur
            prevTime = now
        }
        guard let prev = prevSample else { return nil }
        let dt = now - prevTime
        guard dt > 0.01, let delta = createDelta(prev, cur, nil)?.takeRetainedValue() else { return nil }

        var gpuJ = 0.0
        var sawGpu = false
        iterate(delta) { item in
            let name = (getName(item)?.takeUnretainedValue() as String? ?? "").lowercased()
            if name.contains("gpu") && name.contains("energy") {
                let unit = (getUnit(item)?.takeUnretainedValue() as String? ?? "nj").trimmingCharacters(in: .whitespaces).lowercased()
                let raw = Double(max(0, simpleInt(item, 0)))
                let scale: Double
                if unit == "nj" { scale = 1e-9 }
                else if unit == "uj" { scale = 1e-6 }
                else if unit == "mj" { scale = 1e-3 }
                else { scale = 1.0 }
                gpuJ += raw * scale
                sawGpu = true
            }
            return 0
        }
        return sawGpu ? (gpuJ, dt) : nil
    }
}

// MARK: - libproc Process-Tree Telemetry (RUSAGE_INFO_V6)

struct ProcSnapshot {
    var cpuSeconds: Double = 0
    var rssMB: Double = 0
    var footprintMB: Double = 0
    var diskReadBytes: UInt64 = 0
    var instructions: UInt64 = 0
    var cycles: UInt64 = 0
    var pInstructions: UInt64 = 0
    var pCycles: UInt64 = 0
    var alive: Bool = false
}

func machTicksToSeconds(_ ticks: UInt64) -> Double {
    var tb = mach_timebase_info_data_t()
    mach_timebase_info(&tb)
    if tb.denom == 0 { return 0 }
    return (Double(ticks) * Double(tb.numer) / Double(tb.denom)) / 1_000_000_000.0
}

func collectProcessTreePids(rootPid: Int32) -> [Int32] {
    var visited = Set<Int32>()
    var queue: [Int32] = [rootPid]
    var all: [Int32] = []
    var buf = [Int32](repeating: 0, count: 256)
    while !queue.isEmpty {
        let p = queue.removeFirst()
        if p <= 0 || visited.contains(p) { continue }
        visited.insert(p)
        all.append(p)
        let bytes = proc_listchildpids(p, &buf, Int32(buf.count * MemoryLayout<Int32>.stride))
        if bytes > 0 {
            let count = Int(bytes) / MemoryLayout<Int32>.stride
            for i in 0..<count {
                if buf[i] > 0 && !visited.contains(buf[i]) {
                    queue.append(buf[i])
                }
            }
        }
    }
    return all
}

func sampleProcessTree(rootPid: Int32) -> ProcSnapshot {
    var snap = ProcSnapshot()
    guard rootPid > 0 else { return snap }
    let pids = collectProcessTreePids(rootPid: rootPid)
    for pid in pids {
        var ru = rusage_info_v6()
        let rc = withUnsafeMutablePointer(to: &ru) { ptr -> Int32 in
            ptr.withMemoryRebound(to: rusage_info_t?.self, capacity: 1) { _ in
                proc_pid_rusage(pid, RUSAGE_INFO_V6, UnsafeMutablePointer<rusage_info_t?>(OpaquePointer(ptr)))
            }
        }
        if rc == 0 {
            snap.alive = true
            snap.cpuSeconds += machTicksToSeconds(ru.ri_user_time &+ ru.ri_system_time)
            snap.footprintMB += Double(ru.ri_phys_footprint) / 1_048_576.0
            snap.diskReadBytes &+= ru.ri_diskio_bytesread
            snap.instructions &+= ru.ri_instructions
            snap.cycles &+= ru.ri_cycles
            snap.pInstructions &+= ru.ri_pinstructions
            snap.pCycles &+= ru.ri_pcycles
            var taskInfo = proc_taskinfo()
            let tSize = Int32(MemoryLayout<proc_taskinfo>.stride)
            let got = proc_pidinfo(pid, PROC_PIDTASKINFO, 0, &taskInfo, tSize)
            if got == tSize {
                snap.rssMB += Double(taskInfo.pti_resident_size) / 1_048_576.0
            } else {
                snap.rssMB += Double(ru.ri_phys_footprint) / 1_048_576.0
            }
        }
    }
    return snap
}

struct TelemetrySamplePoint {
    var tRel: Double
    var cpuPct: Double
    var rssMB: Double
    var footprintMB: Double
    var gpuUtil: Double
    var gpuPowerW: Double?
    var sysPowerW: Double?
    var thermalState: Int
}

final class ProcessGpuPowerMonitor: @unchecked Sendable {
    let rootPid: Int32
    private var timer: DispatchSourceTimer?
    private let q = DispatchQueue(label: "aspb.v3.monitor")
    private var lock = os_unfair_lock_s()
    private let ioReport = IOReportEnergyReader()

    private var startMono: Double = 0
    private var firstWall: Double = 0
    private var lastWall: Double = 0
    private var firstCpu: Double = 0
    private var lastCpu: Double = 0
    private var firstDisk: UInt64 = 0
    private var lastDisk: UInt64 = 0
    private var firstInst: UInt64 = 0
    private var lastInst: UInt64 = 0
    private var firstCyc: UInt64 = 0
    private var lastCyc: UInt64 = 0
    private var firstPInst: UInt64 = 0
    private var lastPInst: UInt64 = 0
    private var firstPCyc: UInt64 = 0
    private var lastPCyc: UInt64 = 0
    private var hasFirst = false

    private var cpuIntervals: [Double] = []
    private var rssPeakMB: Double = 0
    private var footprintStartMB: Double = 0
    private var footprintEndMB: Double = 0
    private var footprintPeakMB: Double = 0
    private var footprintSeries: [(t: Double, mb: Double)] = []
    private var gpuDevSamples: [Double] = []
    private var gpuRenSamples: [Double] = []
    private var gpuTilSamples: [Double] = []
    private var gpuMemPeakMB: Double = 0
    private var gpuEnergyTotalJ: Double = 0
    private var gpuEnergyTimeS: Double = 0
    private var sysPowerSamplesW: [Double] = []
    private var externalPower: Bool? = nil
    private var batteryTempC: Double? = nil
    private var thermalStart: Int = 0
    private var thermalPeak: Int = 0
    private var targetExited = false
    private(set) var timeline: [TelemetrySamplePoint] = []
    private var sampleCounter: Int = 0

    init(rootPid: Int32) {
        self.rootPid = rootPid
    }

    var isTargetExited: Bool {
        os_unfair_lock_lock(&lock); defer { os_unfair_lock_unlock(&lock) }
        return targetExited
    }

    func start() {
        startMono = CACurrentMediaTime()
        thermalStart = ProcessInfo.processInfo.thermalState.rawValue
        thermalPeak = thermalStart
        sampleOnce()
        let t = DispatchSource.makeTimerSource(queue: q)
        t.schedule(deadline: .now() + 0.2, repeating: 0.2)
        t.setEventHandler { [weak self] in self?.sampleOnce() }
        timer = t
        t.resume()
    }

    func stop() {
        timer?.cancel()
        timer = nil
        q.sync { self.sampleOnce() }
    }

    private func sampleOnce() {
        let now = CACurrentMediaTime()
        let tRel = max(0.0, now - startMono)
        let proc = sampleProcessTree(rootPid: rootPid)
        let gpu = readAppleSiliconGpuStats()
        let therm = ProcessInfo.processInfo.thermalState.rawValue
        let ioDelta = ioReport.pollDelta()
        sampleCounter += 1
        // Poll SmartBattery every 0.4s (every 2nd tick) to keep IOKit overhead negligible
        let bat: BatteryPowerSample? = (sampleCounter % 2 == 1) ? readSmartBatteryPower() : nil

        os_unfair_lock_lock(&lock)
        defer { os_unfair_lock_unlock(&lock) }

        if therm > thermalPeak { thermalPeak = therm }
        if rootPid > 0 && !proc.alive {
            if hasFirst { targetExited = true }
        }
        var instCpuPct = 0.0
        if proc.alive {
            if !hasFirst {
                hasFirst = true
                firstWall = now
                firstCpu = proc.cpuSeconds
                firstDisk = proc.diskReadBytes
                firstInst = proc.instructions
                firstCyc = proc.cycles
                firstPInst = proc.pInstructions
                firstPCyc = proc.pCycles
                footprintStartMB = proc.footprintMB
            } else {
                let dt = now - lastWall
                if dt > 0.02 && proc.cpuSeconds >= lastCpu {
                    instCpuPct = ((proc.cpuSeconds - lastCpu) / dt) * 100.0
                    cpuIntervals.append(instCpuPct)
                }
            }
            lastWall = now
            lastCpu = proc.cpuSeconds
            lastDisk = proc.diskReadBytes
            lastInst = proc.instructions
            lastCyc = proc.cycles
            lastPInst = proc.pInstructions
            lastPCyc = proc.pCycles
            footprintEndMB = proc.footprintMB
            if proc.rssMB > rssPeakMB { rssPeakMB = proc.rssMB }
            if proc.footprintMB > footprintPeakMB { footprintPeakMB = proc.footprintMB }
            footprintSeries.append((tRel, proc.footprintMB))
        }
        gpuDevSamples.append(gpu.deviceUtil)
        gpuRenSamples.append(gpu.rendererUtil)
        gpuTilSamples.append(gpu.tilerUtil)
        if gpu.inUseMemMB > gpuMemPeakMB { gpuMemPeakMB = gpu.inUseMemMB }

        var gpuW: Double? = nil
        if let d = ioDelta, d.dtSec > 0.01 {
            gpuEnergyTotalJ += d.gpuJoules
            gpuEnergyTimeS += d.dtSec
            gpuW = d.gpuJoules / d.dtSec
        }
        var sysW: Double? = nil
        if let b = bat {
            if let lw = b.systemLoadW {
                sysPowerSamplesW.append(lw)
                sysW = lw
            }
            if let ext = b.externalConnected { externalPower = ext }
            if let tc = b.tempC { batteryTempC = tc }
        }
        timeline.append(TelemetrySamplePoint(
            tRel: tRel,
            cpuPct: instCpuPct,
            rssMB: proc.rssMB,
            footprintMB: proc.footprintMB,
            gpuUtil: gpu.deviceUtil,
            gpuPowerW: gpuW,
            sysPowerW: sysW,
            thermalState: therm
        ))
    }

    struct Summary {
        var cpuAvg: Double
        var cpuPeak: Double
        var rssPeak: Double
        var footStart: Double
        var footEnd: Double
        var footPeak: Double
        var footSlopeMBPerMin: Double
        var diskReadMB: Double
        var instDelta: UInt64
        var cycDelta: UInt64
        var pInstDelta: UInt64
        var pCycDelta: UInt64
        var gpuDevAvg: Double
        var gpuDevPeak: Double
        var gpuRenAvg: Double
        var gpuTilAvg: Double
        var gpuMemPeak: Double
        var gpuEnergyJ: Double?
        var gpuPowerAvgW: Double?
        var sysPowerAvgW: Double?
        var sysPowerPeakW: Double?
        var sysEnergyJ: Double?
        var externalPower: Bool?
        var batteryTempC: Double?
        var thermalStart: Int
        var thermalPeak: Int
        var samples: Int
        var timeline: [TelemetrySamplePoint]
    }

    func summary(slopeMinTimeS: Double = 0.0, captureElapsedS: Double = 0.0) -> Summary {
        os_unfair_lock_lock(&lock); defer { os_unfair_lock_unlock(&lock) }
        let totalWall = max(lastWall - firstWall, 1e-6)
        let totalCpu = max(0, lastCpu - firstCpu)
        let cpuAvg = hasFirst && (lastWall > firstWall + 0.05) ? (totalCpu / totalWall) * 100.0 : (cpuIntervals.isEmpty ? 0 : cpuIntervals.reduce(0, +) / Double(cpuIntervals.count))
        let cpuPeak = max(cpuAvg, cpuIntervals.max() ?? 0)
        let diskMB = lastDisk >= firstDisk ? Double(lastDisk - firstDisk) / 1_048_576.0 : 0
        let avg: ([Double]) -> Double = { $0.isEmpty ? 0 : $0.reduce(0, +) / Double($0.count) }
        let gpuJ: Double? = gpuEnergyTimeS > 0.1 ? gpuEnergyTotalJ : nil
        let gpuW: Double? = gpuEnergyTimeS > 0.1 ? (gpuEnergyTotalJ / gpuEnergyTimeS) : nil
        let sysAvgW: Double? = sysPowerSamplesW.isEmpty ? nil : avg(sysPowerSamplesW)
        let sysPeakW: Double? = sysPowerSamplesW.max()
        let effDur = captureElapsedS > 0.1 ? captureElapsedS : totalWall
        let sysJ: Double? = sysAvgW.map { $0 * effDur }
        return Summary(
            cpuAvg: cpuAvg,
            cpuPeak: cpuPeak,
            rssPeak: rssPeakMB,
            footStart: footprintStartMB,
            footEnd: footprintEndMB,
            footPeak: footprintPeakMB,
            footSlopeMBPerMin: computeSlopeMBPerMin(footprintSeries, minTimeS: slopeMinTimeS),
            diskReadMB: diskMB,
            instDelta: lastInst >= firstInst ? (lastInst - firstInst) : 0,
            cycDelta: lastCyc >= firstCyc ? (lastCyc - firstCyc) : 0,
            pInstDelta: lastPInst >= firstPInst ? (lastPInst - firstPInst) : 0,
            pCycDelta: lastPCyc >= firstPCyc ? (lastPCyc - firstPCyc) : 0,
            gpuDevAvg: avg(gpuDevSamples),
            gpuDevPeak: gpuDevSamples.max() ?? 0,
            gpuRenAvg: avg(gpuRenSamples),
            gpuTilAvg: avg(gpuTilSamples),
            gpuMemPeak: gpuMemPeakMB,
            gpuEnergyJ: gpuJ,
            gpuPowerAvgW: gpuW,
            sysPowerAvgW: sysAvgW,
            sysPowerPeakW: sysPeakW,
            sysEnergyJ: sysJ,
            externalPower: externalPower,
            batteryTempC: batteryTempC,
            thermalStart: thermalStart,
            thermalPeak: thermalPeak,
            samples: gpuDevSamples.count,
            timeline: timeline
        )
    }
}

// MARK: - Unified Pixel Accessor (BGRA8 sRGB + RGBA16F Extended Linear Display P3)

enum CapturePixelFormat: String {
    case bgra8
    case rgba16f
}

@inline(__always)
func sampleRGBNorm(base: UnsafePointer<UInt8>, bpr: Int, x: Int, y: Int, fmt: CapturePixelFormat) -> (r: Double, g: Double, b: Double) {
    if fmt == .bgra8 {
        let o = y * bpr + x * 4
        return (Double(base[o + 2]) / 255.0, Double(base[o + 1]) / 255.0, Double(base[o]) / 255.0)
    } else {
        // 64RGBAHalf: 4 x UInt16 (R, G, B, A) in Extended Linear Display P3
        let o = y * bpr + x * 8
        let rBits = UInt16(base[o]) | (UInt16(base[o + 1]) << 8)
        let gBits = UInt16(base[o + 2]) | (UInt16(base[o + 3]) << 8)
        let bBits = UInt16(base[o + 4]) | (UInt16(base[o + 5]) << 8)
        let rLin = max(0.0, float16BitsToDouble(rBits))
        let gLin = max(0.0, float16BitsToDouble(gBits))
        let bLin = max(0.0, float16BitsToDouble(bBits))
        let (srLin, sgLin, sbLin) = linearP3ToLinearSRGB(rLin, gLin, bLin)
        // Keep HDR extended values > 1.0 intact (gamma-encode <= 1.0 as sRGB, preserve linear ratio above 1.0)
        func enc(_ v: Double) -> Double {
            if v <= 1.0 { return linearToSRGB(max(0.0, v)) }
            return v
        }
        return (enc(srLin), enc(sgLin), enc(sbLin))
    }
}

@inline(__always)
func sampleRGBLinearMax(base: UnsafePointer<UInt8>, bpr: Int, x: Int, y: Int, fmt: CapturePixelFormat) -> Double {
    if fmt == .bgra8 {
        let (r, g, b) = sampleRGBNorm(base: base, bpr: bpr, x: x, y: y, fmt: .bgra8)
        return max(r, max(g, b))
    } else {
        let o = y * bpr + x * 8
        let rBits = UInt16(base[o]) | (UInt16(base[o + 1]) << 8)
        let gBits = UInt16(base[o + 2]) | (UInt16(base[o + 3]) << 8)
        let bBits = UInt16(base[o + 4]) | (UInt16(base[o + 5]) << 8)
        return max(float16BitsToDouble(rBits), max(float16BitsToDouble(gBits), float16BitsToDouble(bBits)))
    }
}

@inline(__always)
func luma255(_ base: UnsafePointer<UInt8>, bpr: Int, x: Int, y: Int, fmt: CapturePixelFormat) -> Double {
    let (r, g, b) = sampleRGBNorm(base: base, bpr: bpr, x: x, y: y, fmt: fmt)
    return min(255.0, max(0.0, (0.2126 * min(1.0, r) + 0.7152 * min(1.0, g) + 0.0722 * min(1.0, b)) * 255.0))
}

@inline(__always)
func chromaSpread255(_ base: UnsafePointer<UInt8>, bpr: Int, x: Int, y: Int, fmt: CapturePixelFormat) -> Double {
    let (r, g, b) = sampleRGBNorm(base: base, bpr: bpr, x: x, y: y, fmt: fmt)
    let rc = min(1.0, max(0.0, r)) * 255.0
    let gc = min(1.0, max(0.0, g)) * 255.0
    let bc = min(1.0, max(0.0, b)) * 255.0
    return max(rc, max(gc, bc)) - min(rc, min(gc, bc))
}

// MARK: - ASPB-BARCODE-v1 Auto-Locator & Decoder

struct BarcodeRegion {
    var x0: Double
    var yTop: Double
    var yBot: Double
    var cellW: Double
}

func decodeBarcodeAt(base: UnsafePointer<UInt8>, w: Int, h: Int, bpr: Int, fmt: CapturePixelFormat, reg: BarcodeRegion) -> (frameId: Int, contrast: Double)? {
    let totalW = reg.cellW * 24.0
    if reg.x0 < -reg.cellW * 0.45 || reg.x0 + totalW > Double(w) + reg.cellW * 0.45 { return nil }
    let bandH = reg.yBot - reg.yTop
    if bandH < 2.0 || reg.yTop < 0 || reg.yBot > Double(h) { return nil }

    let vy0 = max(0, Int((reg.yTop + bandH * 0.25).rounded(.down)))
    let vy1 = min(h - 1, Int((reg.yTop + bandH * 0.75).rounded(.up)))
    guard vy1 >= vy0 else { return nil }
    let yStep = max(1, (vy1 - vy0) / 4)

    var cells = [Double](repeating: 0, count: 24)
    var syncChromaSum = 0.0
    var syncChromaN = 0
    let margin = reg.cellW < 3.5 ? 0.35 : 0.25
    for col in 0..<24 {
        let cx0 = reg.x0 + (Double(col) + margin) * reg.cellW
        let cx1 = reg.x0 + (Double(col) + (1.0 - margin)) * reg.cellW
        let ix0 = max(0, min(w - 1, Int(cx0.rounded(.down))))
        let ix1 = max(ix0, min(w - 1, Int(cx1.rounded(.up))))
        let xStep = max(1, (ix1 - ix0) / 3)
        var sum = 0.0
        var n = 0
        let isSyncCol = (col < 4 || col >= 20)
        var y = vy0
        while y <= vy1 {
            var x = ix0
            while x <= ix1 {
                sum += luma255(base, bpr: bpr, x: x, y: y, fmt: fmt)
                if isSyncCol {
                    syncChromaSum += chromaSpread255(base, bpr: bpr, x: x, y: y, fmt: fmt)
                    syncChromaN += 1
                }
                n += 1
                x += xStep
            }
            y += yStep
        }
        if n == 0 { return nil }
        cells[col] = sum / Double(n)
    }

    if syncChromaN > 0 && (syncChromaSum / Double(syncChromaN)) > 52.0 { return nil }

    let wRef = (cells[0] + cells[2] + cells[21] + cells[22]) * 0.25
    let bRef = (cells[1] + cells[3] + cells[20] + cells[23]) * 0.25
    let contrast = wRef - bRef
    if contrast < 35.0 { return nil }
    let thresh = (wRef + bRef) * 0.5

    let leftExpected: [Bool] = [true, false, true, false]
    for i in 0..<4 { if (cells[i] > thresh) != leftExpected[i] { return nil } }
    let rightExpected: [Bool] = [false, true, true, false]
    for i in 0..<4 { if (cells[20 + i] > thresh) != rightExpected[i] { return nil } }

    let syncMargin = contrast * 0.22
    if cells[0] < thresh + syncMargin || cells[2] < thresh + syncMargin ||
       cells[21] < thresh + syncMargin || cells[22] < thresh + syncMargin { return nil }
    if cells[1] > thresh - syncMargin || cells[3] > thresh - syncMargin ||
       cells[20] > thresh - syncMargin || cells[23] > thresh - syncMargin { return nil }

    var bits: UInt16 = 0
    var ones = 0
    for i in 0..<16 {
        if cells[4 + i] > thresh {
            bits |= UInt16(1 << (15 - i))
            ones += 1
        }
    }
    if (ones & 1) != 1 { return nil }
    return (Int(bits >> 1), contrast)
}

func locateBarcode(base: UnsafePointer<UInt8>, w: Int, h: Int, bpr: Int, fmt: CapturePixelFormat, roi: CGRect?) -> (BarcodeRegion, Int, Double)? {
    let rx0 = roi != nil ? max(0, Int(roi!.origin.x * Double(w))) : 0
    let ry0 = roi != nil ? max(0, Int(roi!.origin.y * Double(h))) : 0
    let rx1 = roi != nil ? min(w, Int((roi!.origin.x + roi!.size.width) * Double(w))) : min(w, Int(Double(w) * 0.78))
    let ry1 = roi != nil ? min(h, Int((roi!.origin.y + roi!.size.height) * Double(h))) : min(h, Int(Double(h) * 0.62))
    guard rx1 - rx0 >= 64, ry1 - ry0 >= 12 else { return nil }

    var line = [Double](repeating: 0, count: rx1 - rx0)
    var y = ry0 + 2
    while y < ry1 - 4 {
        let yStep = (y - ry0 < 200) ? 1 : 2
        let len = rx1 - rx0
        for i in 0..<len {
            line[i] = luma255(base, bpr: bpr, x: rx0 + i, y: y, fmt: fmt)
        }
        var i = 0
        while i < len - 36 {
            let vPrev = i > 0 ? line[i - 1] : 0.0
            let vCur = line[i]
            let isFlushEdge = (i <= 2 && vCur >= 70.0)
            if !isFlushEdge && (vCur < 70.0 || (vCur - vPrev) < 18.0) { i += 1; continue }

            let start0 = i
            var peak0 = vCur
            var j = i + 1
            while j < len && j - start0 < 52 {
                if line[j] > peak0 { peak0 = line[j] }
                if line[j] < peak0 - 30.0 { break }
                j += 1
            }
            let w0 = j - start0
            if w0 < 1 || w0 > 48 || j >= len - 28 { i += 1; continue }

            let start1 = j
            var min1 = line[j]
            while j < len && j - start1 < 52 {
                if line[j] < min1 { min1 = line[j] }
                if line[j] > min1 + 30.0 { break }
                j += 1
            }
            let w1 = j - start1
            if w1 < 1 || abs(w1 - w0) > max(2, Int(Double(w0) * 0.55)) || j >= len - 24 { i += max(1, w0 / 2); continue }

            let start2 = j
            var peak2 = line[j]
            while j < len && j - start2 < 52 {
                if line[j] > peak2 { peak2 = line[j] }
                if line[j] < peak2 - 30.0 { break }
                j += 1
            }
            let w2 = j - start2
            if w2 < 1 || abs(w2 - w0) > max(2, Int(Double(w0) * 0.55)) || j >= len - 18 { i += max(1, w0 / 2); continue }

            let maxCellW = max(12.0, min(28.0, Double(w) * 0.16 / 24.0))
            let estCellW = Double(start2 + w2 - start0) / 3.0
            if estCellW < 1.5 || estCellW > maxCellW { i += 1; continue }
            let x0Abs = Double(rx0 + start0)
            if x0Abs + estCellW * 24.0 > Double(w) { break }

            let c20x = Int((x0Abs + 20.5 * estCellW).rounded())
            let c21x = Int((x0Abs + 21.5 * estCellW).rounded())
            let c22x = Int((x0Abs + 22.5 * estCellW).rounded())
            let c23x = Int((x0Abs + 23.5 * estCellW).rounded())
            if c23x >= w { break }
            let y20 = luma255(base, bpr: bpr, x: c20x, y: y, fmt: fmt)
            let y21 = luma255(base, bpr: bpr, x: c21x, y: y, fmt: fmt)
            let y22 = luma255(base, bpr: bpr, x: c22x, y: y, fmt: fmt)
            let y23 = luma255(base, bpr: bpr, x: c23x, y: y, fmt: fmt)
            let wEst = (peak0 + peak2 + y21 + y22) * 0.25
            let bEst = (min1 + y20 + y23) / 3.0
            let tEst = (wEst + bEst) * 0.5
            if (wEst - bEst) >= 35.0 && y20 < tEst && y21 > tEst && y22 > tEst && y23 < tEst {
                var refinedCellW = estCellW
                var refinedX0 = x0Abs
                let searchL = max(0, Int((x0Abs + 20.2 * estCellW).rounded()))
                let searchR = min(w - 2, Int((x0Abs + 21.8 * estCellW).rounded()))
                var edge21 = -1.0
                for sx in searchL..<searchR {
                    let a = luma255(base, bpr: bpr, x: sx, y: y, fmt: fmt)
                    let b = luma255(base, bpr: bpr, x: sx + 1, y: y, fmt: fmt)
                    if a <= tEst && b > tEst {
                        edge21 = Double(sx) + (tEst - a) / max(1e-3, b - a)
                        break
                    }
                }
                let s0L = max(0, Int((x0Abs + 0.3 * estCellW).rounded()))
                let s0R = min(w - 2, Int((x0Abs + 1.7 * estCellW).rounded()))
                var edge1 = -1.0
                for sx in s0L..<s0R {
                    let a = luma255(base, bpr: bpr, x: sx, y: y, fmt: fmt)
                    let b = luma255(base, bpr: bpr, x: sx + 1, y: y, fmt: fmt)
                    if a >= tEst && b < tEst {
                        edge1 = Double(sx) + (a - tEst) / max(1e-3, a - b)
                        break
                    }
                }
                if edge1 > 0 && edge21 > edge1 {
                    refinedCellW = (edge21 - edge1) / 20.0
                    refinedX0 = max(0.0, edge1 - refinedCellW)
                }

                let c0x = min(w - 1, max(0, Int((refinedX0 + 0.5 * refinedCellW).rounded())))
                var yTop = y
                while yTop > 0 && luma255(base, bpr: bpr, x: c0x, y: yTop - 1, fmt: fmt) > tEst && (y - yTop) < Int(refinedCellW * 4.0) { yTop -= 1 }
                var yBot = y
                while yBot < h - 1 && luma255(base, bpr: bpr, x: c0x, y: yBot + 1, fmt: fmt) > tEst && (yBot - y) < Int(refinedCellW * 4.0) { yBot += 1 }
                let bandH = Double(yBot - yTop + 1)
                let botY = min(h - 1, yBot + 1)
                let c2x = min(w - 1, max(0, Int((refinedX0 + 2.5 * refinedCellW).rounded())))
                let c21x = min(w - 1, max(0, Int((refinedX0 + 21.5 * refinedCellW).rounded())))
                let botDark = luma255(base, bpr: bpr, x: c2x, y: botY, fmt: fmt) < tEst + 15.0 && luma255(base, bpr: bpr, x: c21x, y: botY, fmt: fmt) < tEst + 15.0
                if botDark && bandH >= refinedCellW * 0.7 && bandH <= refinedCellW * 3.5 {
                    let reg = BarcodeRegion(x0: refinedX0, yTop: Double(yTop), yBot: Double(yBot + 1), cellW: refinedCellW)
                    if let decoded = decodeBarcodeAt(base: base, w: w, h: h, bpr: bpr, fmt: fmt, reg: reg) {
                        return (reg, decoded.frameId, decoded.contrast)
                    }
                }
            }
            i += max(1, w0 / 2)
        }
        y += yStep
    }
    return nil
}

// MARK: - ASPB-PATCH-v3 Video Viewport Anchoring & Patch Sampling

struct BandSpec {
    var v0: Double
    var v1: Double
    var count: Int
}

func computeVideoRect(reg: BarcodeRegion?, srcW: Int, srcH: Int, barcodeScale: Int, capW: Int, capH: Int, roi: CGRect?) -> (rect: CGRect, anchored: Bool) {
    if let r = reg, srcW > 0, srcH > 0 {
        let bScale = Double(max(1, barcodeScale))
        let pxPerSrc = r.cellW / (8.0 * bScale)
        let vx = r.x0
        let vy = max(0.0, r.yTop - 4.0 * bScale * pxPerSrc)
        let vw = Double(srcW) * pxPerSrc
        let vh = Double(srcH) * pxPerSrc
        if vw >= 64 && vh >= 48 && vx + vw <= Double(capW) + r.cellW * 4.0 && vy + vh <= Double(capH) + r.cellW * 4.0 {
            return (CGRect(x: max(0.0, vx), y: max(0.0, vy), width: min(Double(capW) - max(0.0, vx), vw), height: min(Double(capH) - max(0.0, vy), vh)), true)
        }
    }
    if let roi {
        return (CGRect(x: roi.origin.x * Double(capW), y: roi.origin.y * Double(capH), width: roi.size.width * Double(capW), height: roi.size.height * Double(capH)), false)
    }
    return (CGRect(x: 0, y: 0, width: Double(capW), height: Double(capH)), false)
}

func samplePatchStrip(base: UnsafePointer<UInt8>, w: Int, h: Int, bpr: Int, fmt: CapturePixelFormat, videoRect: CGRect, band: BandSpec) -> [[Double]] {
    var out = [[Double]](repeating: [0.0, 0.0, 0.0], count: band.count)
    guard band.count > 0, videoRect.width >= 24, videoRect.height >= 24 else { return out }

    let by0 = videoRect.origin.y + videoRect.height * band.v0
    let by1 = videoRect.origin.y + videoRect.height * band.v1
    let bh = by1 - by0
    let sy0 = max(0, min(h - 1, Int((by0 + bh * 0.25).rounded(.down))))
    let sy1 = max(sy0, min(h - 1, Int((by0 + bh * 0.75).rounded(.up))))
    let yStep = max(1, (sy1 - sy0) / 5)

    for idx in 0..<band.count {
        let u0 = Double(idx) / Double(band.count)
        let u1 = Double(idx + 1) / Double(band.count)
        let pw = (u1 - u0) * videoRect.width
        let px0 = videoRect.origin.x + u0 * videoRect.width + pw * 0.25
        let px1 = videoRect.origin.x + u0 * videoRect.width + pw * 0.75
        let sx0 = max(0, min(w - 1, Int(px0.rounded(.down))))
        let sx1 = max(sx0, min(w - 1, Int(px1.rounded(.up))))
        let xStep = max(1, (sx1 - sx0) / 5)
        var sr = 0.0, sg = 0.0, sb = 0.0
        var n = 0
        var y = sy0
        while y <= sy1 {
            var x = sx0
            while x <= sx1 {
                let (r, g, b) = sampleRGBNorm(base: base, bpr: bpr, x: x, y: y, fmt: fmt)
                sr += r; sg += g; sb += b
                n += 1
                x += xStep
            }
            y += yStep
        }
        if n > 0 {
            out[idx] = [sr / Double(n), sg / Double(n), sb / Double(n)]
        }
    }
    return out
}

func measureActiveDAR(base: UnsafePointer<UInt8>, w: Int, h: Int, bpr: Int, fmt: CapturePixelFormat, roi: CGRect?) -> Double? {
    let rx0 = roi != nil ? max(0, Int(roi!.origin.x * Double(w))) : 0
    let ry0 = roi != nil ? max(0, Int(roi!.origin.y * Double(h))) : Int(Double(h) * 0.06)
    let rx1 = roi != nil ? min(w - 1, Int((roi!.origin.x + roi!.size.width) * Double(w))) : (w - 1)
    let ry1 = roi != nil ? min(h - 1, Int((roi!.origin.y + roi!.size.height) * Double(h))) : (h - 1)
    guard rx1 - rx0 > 64, ry1 - ry0 > 64 else { return nil }

    let thresh = 14.0
    var minX = rx1, maxX = rx0, minY = ry1, maxY = ry0
    let xStep = max(1, (rx1 - rx0) / 80)
    let yStep = max(1, (ry1 - ry0) / 60)
    var y = ry0
    while y <= ry1 {
        var x = rx0
        while x <= rx1 {
            if luma255(base, bpr: bpr, x: x, y: y, fmt: fmt) > thresh {
                if x < minX { minX = x }
                if x > maxX { maxX = x }
                if y < minY { minY = y }
                if y > maxY { maxY = y }
            }
            x += xStep
        }
        y += yStep
    }
    let aw = maxX - minX
    let ah = maxY - minY
    guard aw > 64, ah > 64 else { return nil }
    return Double(aw) / Double(ah)
}

// MARK: - Unified 120Hz Screen + Audio Collector

final class OpticalAudioCollector: NSObject, SCStreamOutput, @unchecked Sendable {
    let barcodeEnabled: Bool
    let pixelFormat: CapturePixelFormat
    let srcW: Int
    let srcH: Int
    let barcodeScale: Int
    let patchBand: BandSpec
    let rampBand: BandSpec
    let roi: CGRect?
    let snapshotPath: String?
    let startMonotonic: Double
    let baselineHashForWarm: UInt64?

    private var lock = os_unfair_lock_s()
    var captureWidth: Int = 0
    var captureHeight: Int = 0
    var framesCaptured: Int = 0
    var firstFramePts: Double?
    var lastFramePts: Double?
    var firstNonBlackMs: Double?
    var firstBarcodeMs: Double?
    var firstBarcodeFid: Int?
    var firstMotionMs: Double?

    // Barcode tracking
    var lockedRegion: BarcodeRegion?
    var barcodeReadsValid: Int = 0
    var barcodeReadsInvalid: Int = 0
    var contrastSum: Double = 0
    var barcodeEvents: [(pts: Double, fid: Int)] = []
    var consecutiveMisses: Int = 0

    // Visual perceptual hash tracking
    var lastVisualHash: UInt64 = 0
    var hasLastVisualHash = false
    var visualChangePts: [Double] = []
    var visualHashes = Set<UInt64>()

    // Color stats & ASPB-PATCH-v3 accumulators
    var lumaMeanSum: Double = 0
    var lumaStdSum: Double = 0
    var lumaP05Sum: Double = 0
    var lumaP50Sum: Double = 0
    var lumaP95Sum: Double = 0
    var satMeanSum: Double = 0
    var satP95Sum: Double = 0
    var colorSamples: Int = 0
    var snapshotSaved = false

    var patchSum: [[Double]]
    var rampSum: [[Double]]
    var patchSamples: Int = 0
    var patchAnchored: Bool = false
    var lastVideoRect: CGRect = .zero
    var edrPeakChannel: Double = 0
    var edrSamples: [Double] = []
    var alphaLumaMean: Double? = nil
    var alphaLumaStd: Double? = nil
    var measuredDAR: Double? = nil
    var lastPatchSnapshot: [[Double]]? = nil

    // Video sync flash detector (top-right box u=[0.92,0.99], v=[0.02,0.12])
    var prevFlashBright = false
    var videoFlashPts: [Double] = []

    // Audio stream metrics (.audio)
    var audioBuffersReceived: Int = 0
    var audioSampleRate: Double = 0
    var audioChannels: Int = 0
    var audioSqSum: Double = 0
    var audioSampleCount: Int = 0
    var audioPeakAbs: Float = 0
    var prevAudioPipHigh = false
    var lastAudioPipPts: Double = -10.0
    var audioPipPts: [Double] = []

    init(
        barcodeEnabled: Bool,
        pixelFormat: CapturePixelFormat,
        srcW: Int,
        srcH: Int,
        barcodeScale: Int,
        patchBand: BandSpec,
        rampBand: BandSpec,
        roi: CGRect?,
        snapshotPath: String?,
        startMonotonic: Double,
        baselineHashForWarm: UInt64? = nil
    ) {
        self.barcodeEnabled = barcodeEnabled
        self.pixelFormat = pixelFormat
        self.srcW = srcW
        self.srcH = srcH
        self.barcodeScale = barcodeScale
        self.patchBand = patchBand
        self.rampBand = rampBand
        self.roi = roi
        self.snapshotPath = snapshotPath
        self.startMonotonic = startMonotonic
        self.baselineHashForWarm = baselineHashForWarm
        self.patchSum = [[Double]](repeating: [0.0, 0.0, 0.0], count: patchBand.count)
        self.rampSum = [[Double]](repeating: [0.0, 0.0, 0.0], count: rampBand.count)
    }

    func snapshotCurrentState() -> (fid: Int?, hashes: Int, firstNonBlack: Double?, firstMotion: Double?, lastPatches: [[Double]]?, eventsCount: Int) {
        os_unfair_lock_lock(&lock); defer { os_unfair_lock_unlock(&lock) }
        return (barcodeEvents.last?.fid, visualHashes.count, firstNonBlackMs, firstMotionMs, lastPatchSnapshot, barcodeEvents.count)
    }

    func snapshotBarcodeEvents() -> [(pts: Double, fid: Int)] {
        os_unfair_lock_lock(&lock); defer { os_unfair_lock_unlock(&lock) }
        return barcodeEvents
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sb: CMSampleBuffer, of type: SCStreamOutputType) {
        if type == .audio {
            handleAudioBuffer(sb)
            return
        }
        guard type == .screen, let pb = CMSampleBufferGetImageBuffer(sb) else { return }
        let ptsCM = CMSampleBufferGetPresentationTimeStamp(sb)
        let pts = ptsCM.isNumeric ? ptsCM.seconds : CACurrentMediaTime()
        let nowMono = CACurrentMediaTime()

        CVPixelBufferLockBaseAddress(pb, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(pb, .readOnly) }

        let w = CVPixelBufferGetWidth(pb)
        let h = CVPixelBufferGetHeight(pb)
        let bpr = CVPixelBufferGetBytesPerRow(pb)
        guard w > 32, h > 32, let rawBase = CVPixelBufferGetBaseAddress(pb) else { return }
        let base = rawBase.assumingMemoryBound(to: UInt8.self)

        // Optional mid-run PNG snapshot (BGRA8 mode)
        if pixelFormat == .bgra8, let snapPath = snapshotPath, !snapshotSaved, framesCaptured == 20 {
            saveBGRAAsPNG(base: base, w: w, h: h, bpr: bpr, path: snapPath)
            snapshotSaved = true
        }

        // 1. Barcode decoding
        var decodedFid: Int? = nil
        var decodedContrast: Double = 0
        if barcodeEnabled {
            if let reg = lockedRegion {
                if let res = decodeBarcodeAt(base: base, w: w, h: h, bpr: bpr, fmt: pixelFormat, reg: reg) {
                    decodedFid = res.frameId
                    decodedContrast = res.contrast
                    consecutiveMisses = 0
                } else {
                    consecutiveMisses += 1
                    if consecutiveMisses == 4 || consecutiveMisses % 20 == 0 {
                        if let found = locateBarcode(base: base, w: w, h: h, bpr: bpr, fmt: pixelFormat, roi: roi) {
                            lockedRegion = found.0
                            decodedFid = found.1
                            decodedContrast = found.2
                            consecutiveMisses = 0
                        }
                    }
                }
            } else if framesCaptured < 90 || framesCaptured % 10 == 0 {
                if let found = locateBarcode(base: base, w: w, h: h, bpr: bpr, fmt: pixelFormat, roi: roi) {
                    lockedRegion = found.0
                    decodedFid = found.1
                    decodedContrast = found.2
                    consecutiveMisses = 0
                }
            }
        }

        // 2. Compute anchored video viewport rectangle
        let (vRect, anchored) = computeVideoRect(
            reg: lockedRegion, srcW: srcW, srcH: srcH, barcodeScale: barcodeScale,
            capW: w, capH: h, roi: roi
        )

        // 3. Perceptual hash across central 60% of video viewport
        let vx0 = max(0, min(w - 1, Int((vRect.origin.x + vRect.width * 0.20).rounded())))
        let vx1 = max(vx0 + 1, min(w, Int((vRect.origin.x + vRect.width * 0.80).rounded())))
        let vy0 = max(0, min(h - 1, Int((vRect.origin.y + vRect.height * 0.22).rounded())))
        let vy1 = max(vy0 + 1, min(h, Int((vRect.origin.y + vRect.height * 0.80).rounded())))
        let gxStep = max(1, (vx1 - vx0) / 16)
        let gyStep = max(1, (vy1 - vy0) / 9)

        var hash: UInt64 = 1469598103934665603
        let doColor = (framesCaptured % 12 == 5)
        var lumaVals: [Double] = []
        var satVals: [Double] = []
        if doColor { lumaVals.reserveCapacity(160); satVals.reserveCapacity(160) }
        var frameLumaSum = 0.0
        var frameLumaN = 0
        var frameMaxLin = 0.0

        var gy = vy0
        while gy < vy1 {
            var gx = vx0
            while gx < vx1 {
                let (rn, gn, bn) = sampleRGBNorm(base: base, bpr: bpr, x: gx, y: gy, fmt: pixelFormat)
                let r8 = UInt8(min(255.0, max(0.0, rn * 255.0)))
                let g8 = UInt8(min(255.0, max(0.0, gn * 255.0)))
                let b8 = UInt8(min(255.0, max(0.0, bn * 255.0)))
                hash = (hash ^ UInt64(r8 & 0xFC)) &* 1099511628211
                hash = (hash ^ UInt64(g8 & 0xFC)) &* 1099511628211
                hash = (hash ^ UInt64(b8 & 0xFC)) &* 1099511628211
                let yv = 0.2126 * Double(r8) + 0.7152 * Double(g8) + 0.0722 * Double(b8)
                frameLumaSum += yv
                frameLumaN += 1
                if pixelFormat == .rgba16f {
                    let lm = sampleRGBLinearMax(base: base, bpr: bpr, x: gx, y: gy, fmt: .rgba16f)
                    if lm > frameMaxLin { frameMaxLin = lm }
                }
                if doColor {
                    let rf = Double(r8), gf = Double(g8), bf = Double(b8)
                    let mx = max(rf, max(gf, bf)), mn = min(rf, min(gf, bf))
                    let sat = mx > 1.0 ? ((mx - mn) / mx) : 0.0
                    lumaVals.append(yv)
                    satVals.append(sat)
                }
                gx += gxStep
            }
            gy += gyStep
        }
        let frameMeanLuma = frameLumaN > 0 ? (frameLumaSum / Double(frameLumaN)) : 0.0

        // 4. Video A/V Sync Flash Detector (top-right box u=[0.93,0.98], v=[0.03,0.10])
        let fx0 = max(0, min(w - 1, Int((vRect.origin.x + vRect.width * 0.935).rounded())))
        let fx1 = max(fx0, min(w - 1, Int((vRect.origin.x + vRect.width * 0.985).rounded())))
        let fy0 = max(0, min(h - 1, Int((vRect.origin.y + vRect.height * 0.030).rounded())))
        let fy1 = max(fy0, min(h - 1, Int((vRect.origin.y + vRect.height * 0.095).rounded())))
        var flashLumaSum = 0.0
        var flashN = 0
        for fy in stride(from: fy0, through: fy1, by: max(1, (fy1 - fy0) / 3)) {
            for fx in stride(from: fx0, through: fx1, by: max(1, (fx1 - fx0) / 3)) {
                flashLumaSum += luma255(base, bpr: bpr, x: fx, y: fy, fmt: pixelFormat)
                flashN += 1
            }
        }
        let flashLuma = flashN > 0 ? (flashLumaSum / Double(flashN)) : 0.0
        let isFlashBright = flashLuma > 185.0

        // 5. Periodic ASPB-PATCH-v3 ColorChecker + 6-step Gray Ramp Sampling
        var sampledPatches: [[Double]]? = nil
        var sampledRamp: [[Double]]? = nil
        var darNow: Double? = nil
        var alphaStatsNow: (Double, Double)? = nil
        let shouldSamplePatches = (framesCaptured >= 12 && framesCaptured % 10 == 2) || (framesCaptured == 6)
        if shouldSamplePatches {
            sampledPatches = samplePatchStrip(base: base, w: w, h: h, bpr: bpr, fmt: pixelFormat, videoRect: vRect, band: patchBand)
            sampledRamp = samplePatchStrip(base: base, w: w, h: h, bpr: bpr, fmt: pixelFormat, videoRect: vRect, band: rampBand)
            if pixelFormat == .rgba16f {
                // Also inspect patch #11 (HDR specular) linear peak
                let hx = max(0, min(w - 1, Int((vRect.origin.x + vRect.width * 0.958).rounded())))
                let hy = max(0, min(h - 1, Int((vRect.origin.y + vRect.height * ((patchBand.v0 + patchBand.v1) * 0.5)).rounded())))
                let lm = sampleRGBLinearMax(base: base, bpr: bpr, x: hx, y: hy, fmt: .rgba16f)
                if lm > frameMaxLin { frameMaxLin = lm }
            }
        }
        if framesCaptured == 20 {
            darNow = measureActiveDAR(base: base, w: w, h: h, bpr: bpr, fmt: pixelFormat, roi: roi)
            // Alpha matte inspection ROI (u=[0.05,0.22], v=[0.30,0.55])
            let ax0 = max(0, min(w - 1, Int((vRect.origin.x + vRect.width * 0.05).rounded())))
            let ax1 = max(ax0, min(w - 1, Int((vRect.origin.x + vRect.width * 0.22).rounded())))
            let ay0 = max(0, min(h - 1, Int((vRect.origin.y + vRect.height * 0.30).rounded())))
            let ay1 = max(ay0, min(h - 1, Int((vRect.origin.y + vRect.height * 0.55).rounded())))
            var aVals: [Double] = []
            for ay in stride(from: ay0, through: ay1, by: max(1, (ay1 - ay0) / 8)) {
                for ax in stride(from: ax0, through: ax1, by: max(1, (ax1 - ax0) / 8)) {
                    aVals.append(luma255(base, bpr: bpr, x: ax, y: ay, fmt: pixelFormat))
                }
            }
            if !aVals.isEmpty {
                let m = aVals.reduce(0, +) / Double(aVals.count)
                let v = aVals.reduce(0) { $0 + ($1 - m) * ($1 - m) } / Double(aVals.count)
                alphaStatsNow = (m, sqrt(v))
            }
        }

        os_unfair_lock_lock(&lock)
        captureWidth = w
        captureHeight = h
        lastVideoRect = vRect
        if firstFramePts == nil { firstFramePts = pts }
        lastFramePts = pts
        framesCaptured += 1

        if firstNonBlackMs == nil {
            let changedFromWarm = (baselineHashForWarm == nil) || (hash != baselineHashForWarm!)
            if (decodedFid != nil || frameMeanLuma >= 6.0) && changedFromWarm {
                firstNonBlackMs = (nowMono - startMonotonic) * 1000.0
            }
        }

        if let fid = decodedFid {
            barcodeReadsValid += 1
            contrastSum += decodedContrast
            if firstBarcodeMs == nil {
                firstBarcodeMs = (nowMono - startMonotonic) * 1000.0
                firstBarcodeFid = fid
            }
            if barcodeEvents.last?.fid != fid {
                barcodeEvents.append((pts, fid))
                if firstMotionMs == nil && barcodeEvents.count >= 2 {
                    firstMotionMs = (nowMono - startMonotonic) * 1000.0
                }
            }
        } else if barcodeEnabled {
            barcodeReadsInvalid += 1
        }

        visualHashes.insert(hash)
        if !hasLastVisualHash || hash != lastVisualHash {
            hasLastVisualHash = true
            lastVisualHash = hash
            visualChangePts.append(pts)
            if firstMotionMs == nil && visualChangePts.count >= 2 {
                if baselineHashForWarm == nil || hash != baselineHashForWarm! {
                    firstMotionMs = (nowMono - startMonotonic) * 1000.0
                }
            }
        }

        if isFlashBright && !prevFlashBright {
            videoFlashPts.append(pts)
        }
        prevFlashBright = isFlashBright

        if let sp = sampledPatches, let sr = sampledRamp {
            if sp.count == patchSum.count {
                for i in 0..<sp.count {
                    patchSum[i][0] += sp[i][0]
                    patchSum[i][1] += sp[i][1]
                    patchSum[i][2] += sp[i][2]
                }
            }
            if sr.count == rampSum.count {
                for i in 0..<sr.count {
                    rampSum[i][0] += sr[i][0]
                    rampSum[i][1] += sr[i][1]
                    rampSum[i][2] += sr[i][2]
                }
            }
            patchSamples += 1
            if anchored { patchAnchored = true }
            lastPatchSnapshot = sp
        }
        if pixelFormat == .rgba16f && frameMaxLin > 0 {
            if frameMaxLin > edrPeakChannel { edrPeakChannel = frameMaxLin }
            edrSamples.append(frameMaxLin)
        }
        if let darNow { measuredDAR = darNow }
        if let a = alphaStatsNow {
            alphaLumaMean = a.0
            alphaLumaStd = a.1
        }

        if doColor && !lumaVals.isEmpty {
            let meanL = lumaVals.reduce(0, +) / Double(lumaVals.count)
            let varL = lumaVals.reduce(0) { $0 + ($1 - meanL) * ($1 - meanL) } / Double(lumaVals.count)
            lumaMeanSum += meanL
            lumaStdSum += sqrt(varL)
            lumaP05Sum += percentile(lumaVals, 0.05)
            lumaP50Sum += percentile(lumaVals, 0.50)
            lumaP95Sum += percentile(lumaVals, 0.95)
            satMeanSum += satVals.reduce(0, +) / Double(satVals.count)
            satP95Sum += percentile(satVals, 0.95)
            colorSamples += 1
        }
        os_unfair_lock_unlock(&lock)
    }

    private func handleAudioBuffer(_ sb: CMSampleBuffer) {
        let ptsCM = CMSampleBufferGetPresentationTimeStamp(sb)
        let pts = ptsCM.isNumeric ? ptsCM.seconds : CACurrentMediaTime()
        guard let fmtDesc = CMSampleBufferGetFormatDescription(sb),
              let asbdPtr = CMAudioFormatDescriptionGetStreamBasicDescription(fmtDesc) else { return }
        let asbd = asbdPtr.pointee
        let sr = asbd.mSampleRate
        let ch = Int(asbd.mChannelsPerFrame)

        // Extract AudioBufferList safely
        var neededSize: Int = 0
        CMSampleBufferGetAudioBufferListWithRetainedBlockBuffer(
            sb, bufferListSizeNeededOut: &neededSize, bufferListOut: nil,
            bufferListSize: 0, blockBufferAllocator: nil, blockBufferMemoryAllocator: nil,
            flags: 0, blockBufferOut: nil
        )
        guard neededSize > 0 else { return }
        let rawMem = UnsafeMutableRawPointer.allocate(byteCount: neededSize, alignment: MemoryLayout<AudioBufferList>.alignment)
        defer { rawMem.deallocate() }
        let ablPtr = rawMem.assumingMemoryBound(to: AudioBufferList.self)
        var blockBuf: CMBlockBuffer?
        let status = CMSampleBufferGetAudioBufferListWithRetainedBlockBuffer(
            sb, bufferListSizeNeededOut: nil, bufferListOut: ablPtr,
            bufferListSize: neededSize, blockBufferAllocator: kCFAllocatorDefault,
            blockBufferMemoryAllocator: kCFAllocatorDefault,
            flags: kCMSampleBufferFlag_AudioBufferList_Assure16ByteAlignment,
            blockBufferOut: &blockBuf
        )
        guard status == noErr else { return }

        let abl = UnsafeMutableAudioBufferListPointer(ablPtr)
        var blockSq = 0.0
        var blockN = 0
        var blockPeak: Float = 0
        let isFloat = (asbd.mFormatFlags & kAudioFormatFlagIsFloat) != 0
        for buf in abl {
            guard let mData = buf.mData, buf.mDataByteSize > 0 else { continue }
            if isFloat && asbd.mBitsPerChannel == 32 {
                let count = Int(buf.mDataByteSize) / MemoryLayout<Float>.size
                let fptr = mData.assumingMemoryBound(to: Float.self)
                for i in 0..<count {
                    let s = fptr[i]
                    let a = abs(s)
                    if a > blockPeak { blockPeak = a }
                    blockSq += Double(s) * Double(s)
                }
                blockN += count
            } else if asbd.mBitsPerChannel == 16 {
                let count = Int(buf.mDataByteSize) / MemoryLayout<Int16>.size
                let iptr = mData.assumingMemoryBound(to: Int16.self)
                for i in 0..<count {
                    let s = Float(iptr[i]) / 32768.0
                    let a = abs(s)
                    if a > blockPeak { blockPeak = a }
                    blockSq += Double(s) * Double(s)
                }
                blockN += count
            }
        }
        guard blockN > 0 else { return }
        let blockRms = sqrt(blockSq / Double(blockN))
        let blockDb = blockRms > 1e-7 ? (20.0 * log10(blockRms)) : -140.0

        os_unfair_lock_lock(&lock)
        audioBuffersReceived += 1
        if sr > 0 { audioSampleRate = sr }
        if ch > 0 { audioChannels = ch }
        audioSqSum += blockSq
        audioSampleCount += blockN
        if blockPeak > audioPeakAbs { audioPeakAbs = blockPeak }

        // Detect 1kHz sync pip onset (rising edge > -22 dBFS with 400ms refractory)
        let isPipHigh = blockDb > -22.0
        if isPipHigh && !prevAudioPipHigh && (pts - lastAudioPipPts) >= 0.40 {
            audioPipPts.append(pts)
            lastAudioPipPts = pts
        }
        prevAudioPipHigh = isPipHigh
        os_unfair_lock_unlock(&lock)
    }

    func buildPatchReport() -> PatchSamplingReport {
        os_unfair_lock_lock(&lock); defer { os_unfair_lock_unlock(&lock) }
        let div = Double(max(1, patchSamples))
        let patches = patchSamples > 0 ? patchSum.map { $0.map { ($0 / div * 10000.0).rounded() / 10000.0 } } : []
        let ramp = patchSamples > 0 ? rampSum.map { $0.map { ($0 / div * 10000.0).rounded() / 10000.0 } } : []
        let edrP99 = edrSamples.isEmpty ? 0.0 : percentile(edrSamples, 0.99)
        return PatchSamplingReport(
            anchored: patchAnchored,
            samples: patchSamples,
            pixel_format: pixelFormat.rawValue,
            patches_rgb: patches,
            ramp_rgb: ramp,
            edr_peak_channel: (edrPeakChannel * 1000.0).rounded() / 1000.0,
            edr_p99_channel: (edrP99 * 1000.0).rounded() / 1000.0,
            edr_active: pixelFormat == .rgba16f && edrPeakChannel > 1.05,
            alpha_roi_luma_mean: alphaLumaMean.map { ($0 * 100.0).rounded() / 100.0 },
            alpha_roi_luma_std: alphaLumaStd.map { ($0 * 100.0).rounded() / 100.0 },
            measured_dar: measuredDAR.map { ($0 * 1000.0).rounded() / 1000.0 }
        )
    }

    func buildAudioSyncReport() -> AudioSyncReport {
        os_unfair_lock_lock(&lock); defer { os_unfair_lock_unlock(&lock) }
        let rms = audioSampleCount > 0 ? sqrt(audioSqSum / Double(audioSampleCount)) : 0.0
        let rmsDb = rms > 1e-7 ? (20.0 * log10(rms)) : -140.0
        let peakDb = audioPeakAbs > 1e-7 ? (20.0 * log10(Double(audioPeakAbs))) : -140.0

        // Match each audio pip to nearest video flash within [-250ms, +250ms]
        var offsets: [Double] = []
        for aPts in audioPipPts {
            var bestDt: Double? = nil
            for vPts in videoFlashPts {
                let dtMs = (aPts - vPts) * 1000.0
                if abs(dtMs) <= 250.0 {
                    if bestDt == nil || abs(dtMs) < abs(bestDt!) {
                        bestDt = dtMs
                    }
                }
            }
            if let dt = bestDt {
                offsets.append((dt * 100.0).rounded() / 100.0)
            }
        }
        let med: Double? = offsets.isEmpty ? nil : percentile(offsets, 0.50)
        var jit: Double? = nil
        if offsets.count >= 2 {
            let p75 = percentile(offsets, 0.75)
            let p25 = percentile(offsets, 0.25)
            jit = ((p75 - p25) / 1.349 * 100.0).rounded() / 100.0
        }
        return AudioSyncReport(
            audio_captured: audioBuffersReceived > 0,
            audio_active: rmsDb > -60.0,
            audio_rms_dbfs: (rmsDb * 100.0).rounded() / 100.0,
            audio_peak_dbfs: (peakDb * 100.0).rounded() / 100.0,
            audio_sample_rate: audioSampleRate,
            audio_channels: audioChannels,
            video_flashes_detected: videoFlashPts.count,
            audio_pips_detected: audioPipPts.count,
            av_sync_pairs: offsets.count,
            av_offset_median_ms: med,
            av_offset_jitter_ms: jit,
            av_offsets_ms: offsets
        )
    }

    private func saveBGRAAsPNG(base: UnsafePointer<UInt8>, w: Int, h: Int, bpr: Int, path: String) {
        let cs = CGColorSpaceCreateDeviceRGB()
        let bitmapInfo = CGBitmapInfo(rawValue: CGImageAlphaInfo.premultipliedFirst.rawValue | CGBitmapInfo.byteOrder32Little.rawValue)
        guard let provider = CGDataProvider(data: Data(bytes: base, count: bpr * h) as CFData),
              let cg = CGImage(width: w, height: h, bitsPerComponent: 8, bitsPerPixel: 32, bytesPerRow: bpr,
                               space: cs, bitmapInfo: bitmapInfo, provider: provider, decode: nil,
                               shouldInterpolate: false, intent: .defaultIntent) else { return }
        let rep = NSBitmapImageRep(cgImage: cg)
        if let png = rep.representation(using: .png, properties: [:]) {
            try? png.write(to: URL(fileURLWithPath: path))
        }
    }
}

// MARK: - Window Discovery, Key Events & Stream Helpers

func fetchShareableWindows() -> [SCWindow] {
    let sem = DispatchSemaphore(value: 0)
    var wins: [SCWindow] = []
    SCShareableContent.getExcludingDesktopWindows(false, onScreenWindowsOnly: true) { content, _ in
        wins = content?.windows ?? []
        sem.signal()
    }
    _ = sem.wait(timeout: .now() + 4)
    return wins
}

func toSummary(_ w: SCWindow) -> WindowSummary {
    WindowSummary(
        window_id: w.windowID,
        pid: w.owningApplication?.processID ?? 0,
        bundle_id: w.owningApplication?.bundleIdentifier ?? "",
        app_name: w.owningApplication?.applicationName ?? "",
        title: w.title ?? "",
        x: Double(w.frame.origin.x),
        y: Double(w.frame.origin.y),
        width: Double(w.frame.width),
        height: Double(w.frame.height),
        layer: w.windowLayer
    )
}

func emitJSON<T: Encodable>(_ value: T, outPath: String?) {
    let enc = JSONEncoder()
    enc.outputFormatting = [.prettyPrinted, .sortedKeys]
    guard let data = try? enc.encode(value) else { exit(2) }
    if let outPath {
        try? data.write(to: URL(fileURLWithPath: outPath))
    } else if let str = String(data: data, encoding: .utf8) {
        print(str)
    }
}

func parseModifierFlags(_ modStr: String?) -> CGEventFlags {
    guard let modStr else { return [] }
    var flags: CGEventFlags = []
    for tok in modStr.lowercased().split(separator: ",") {
        switch tok.trimmingCharacters(in: .whitespaces) {
        case "shift": flags.insert(.maskShift)
        case "cmd", "command": flags.insert(.maskCommand)
        case "opt", "option", "alt": flags.insert(.maskAlternate)
        case "ctrl", "control": flags.insert(.maskControl)
        default: break
        }
    }
    return flags
}

func postKeyEvent(bundleId: String, keyCode: CGKeyCode, modifiers: CGEventFlags, clickRel: String?) -> Bool {
    var activated = false
    if !bundleId.isEmpty,
       let app = NSRunningApplication.runningApplications(withBundleIdentifier: bundleId).first {
        activated = app.activate(options: [.activateAllWindows])
        usleep(120_000)
    }
    if let clickRel {
        let parts = clickRel.split(separator: ",").compactMap { Double($0) }
        if parts.count == 2 {
            let wins = fetchShareableWindows().filter { ($0.owningApplication?.bundleIdentifier ?? "") == bundleId && $0.windowLayer == 0 }
            if let win = wins.max(by: { ($0.frame.width * $0.frame.height) < ($1.frame.width * $1.frame.height) }) {
                let pt = CGPoint(x: win.frame.origin.x + win.frame.width * parts[0],
                                 y: win.frame.origin.y + win.frame.height * parts[1])
                if let md = CGEvent(mouseEventSource: nil, mouseType: .leftMouseDown, mouseCursorPosition: pt, mouseButton: .left),
                   let mu = CGEvent(mouseEventSource: nil, mouseType: .leftMouseUp, mouseCursorPosition: pt, mouseButton: .left) {
                    md.post(tap: .cghidEventTap)
                    usleep(30_000)
                    mu.post(tap: .cghidEventTap)
                    usleep(90_000)
                }
            }
        }
    }
    if let kd = CGEvent(keyboardEventSource: nil, virtualKey: keyCode, keyDown: true),
       let ku = CGEvent(keyboardEventSource: nil, virtualKey: keyCode, keyDown: false) {
        if !modifiers.isEmpty {
            kd.flags = modifiers
            ku.flags = modifiers
        }
        kd.post(tap: .cghidEventTap)
        usleep(35_000)
        ku.post(tap: .cghidEventTap)
    }
    return activated
}

func buildStreamConfig(win: SCWindow, pixelFormat: CapturePixelFormat, captureAudio: Bool) -> SCStreamConfiguration {
    let cfg = SCStreamConfiguration()
    let scale = win.frame.width <= 1520 ? 2.0 : 1.0
    cfg.width = max(64, min(2560, Int((win.frame.width * scale).rounded())))
    cfg.height = max(64, min(1600, Int((win.frame.height * scale).rounded())))
    cfg.minimumFrameInterval = CMTime(value: 1, timescale: 120)
    if pixelFormat == .rgba16f {
        cfg.pixelFormat = kCVPixelFormatType_64RGBAHalf
        cfg.colorSpaceName = CGColorSpace.extendedLinearDisplayP3
    } else {
        cfg.pixelFormat = kCVPixelFormatType_32BGRA
        cfg.colorSpaceName = CGColorSpace.sRGB
    }
    cfg.showsCursor = false
    cfg.queueDepth = 4
    if captureAudio {
        cfg.capturesAudio = true
        cfg.sampleRate = 48000
        cfg.channelCount = 2
    }
    return cfg
}

func findTargetWindow(
    windowIdFilter: UInt32?,
    pidFilter: Int32?,
    bundleFilter: String?,
    appNameFilter: String?,
    titleContains: String?,
    excludeTitles: [String],
    minWidth: Double,
    minHeight: Double,
    waitWindowSec: Double
) -> SCWindow? {
    let deadline = Date().addingTimeInterval(waitWindowSec)
    while Date() < deadline {
        let all = fetchShareableWindows()
        let matches = all.filter { w in
            if let wid = windowIdFilter, w.windowID != wid { return false }
            if let pid = pidFilter, (w.owningApplication?.processID ?? 0) != pid { return false }
            if let bid = bundleFilter, (w.owningApplication?.bundleIdentifier ?? "") != bid { return false }
            if let an = appNameFilter, (w.owningApplication?.applicationName ?? "").lowercased() != an.lowercased() { return false }
            let title = (w.title ?? "").lowercased()
            if let tc = titleContains, !title.contains(tc.lowercased()) { return false }
            for ex in excludeTitles where !ex.isEmpty {
                if title.contains(ex.lowercased()) { return false }
            }
            if w.windowLayer != 0 && windowIdFilter == nil { return false }
            if w.frame.width < minWidth || w.frame.height < minHeight { return false }
            return true
        }
        if let best = matches.max(by: { ($0.frame.width * $0.frame.height) < ($1.frame.width * $1.frame.height) }) {
            return best
        }
        if let pid = pidFilter, kill(pid, 0) != 0 { break }
        Thread.sleep(forTimeInterval: 0.03)
    }
    return nil
}

// MARK: - Cadence & Stall Analyzer (Fixes ASPB-2.0 Bugs 1 & 2)

struct CadenceAnalysis {
    var bcUnique: Int
    var bcMinId: Int?
    var bcMaxId: Int?
    var bcTransitions: Int
    var bcConsecutiveSteps: Int
    var bcLoopWraps: Int
    var bcSkipped: Int
    var bcDropRate: Double?
    var bcFps: Double?
    var bcP50IntervalMs: Double?
    var bcP50JitterMs: Double?
    var bcP95JitterMs: Double?
    var bcP99JitterMs: Double?
    var maxStallMs: Double
    var stalls: [StallEvent]
}

func analyzeBarcodeEvents(_ events: [(pts: Double, fid: Int)], targetFps: Double, originPts: Double) -> CadenceAnalysis {
    let idealMs = targetFps > 0 ? (1000.0 / targetFps) : 16.6667
    var unique = Set<Int>()
    for ev in events { unique.insert(ev.fid) }

    var intervals: [Double] = []
    var jitters: [Double] = []
    var consecutiveSteps = 0
    var skips = 0
    var monotonicTotal = 0
    var loopWraps = 0
    var maxStallMs = 0.0
    var stalls: [StallEvent] = []
    var bcFps: Double? = nil
    var bcDropRate: Double? = nil

    if events.count >= 2 {
        let span = events.last!.pts - events.first!.pts
        if span > 0.1 {
            bcFps = Double(events.count - 1) / span
        }
        for i in 1..<events.count {
            let prev = events[i - 1]
            let cur = events[i]
            let dtMs = (cur.pts - prev.pts) * 1000.0
            if dtMs <= 0 { continue }
            // NEVER silently discard >1000ms freezes! Record every stall > 250ms explicitly.
            if dtMs > maxStallMs { maxStallMs = dtMs }
            if dtMs > 250.0 {
                stalls.append(StallEvent(
                    pts_rel_s: ((cur.pts - originPts) * 1000.0).rounded() / 1000.0,
                    dt_ms: (dtMs * 100.0).rounded() / 100.0,
                    prev_fid: prev.fid,
                    cur_fid: cur.fid
                ))
            }
            let diff = cur.fid - prev.fid
            if diff == 1 {
                // Strictly consecutive steps ONLY for frame-pacing jitter (fixes double-counting drops!)
                consecutiveSteps += 1
                monotonicTotal += 1
                if dtMs <= 250.0 {
                    intervals.append(dtMs)
                    jitters.append(abs(dtMs - idealMs))
                }
            } else if diff > 1 && diff < 60 {
                monotonicTotal += 1
                skips += (diff - 1)
            } else if diff < -10 {
                loopWraps += 1
            }
        }
        if monotonicTotal > 0 {
            let expected = monotonicTotal + skips
            bcDropRate = Double(skips) / Double(max(1, expected))
        }
    }

    return CadenceAnalysis(
        bcUnique: unique.count,
        bcMinId: unique.min(),
        bcMaxId: unique.max(),
        bcTransitions: events.count,
        bcConsecutiveSteps: consecutiveSteps,
        bcLoopWraps: loopWraps,
        bcSkipped: skips,
        bcDropRate: bcDropRate,
        bcFps: bcFps,
        bcP50IntervalMs: intervals.isEmpty ? nil : percentile(intervals, 0.50),
        bcP50JitterMs: jitters.isEmpty ? nil : percentile(jitters, 0.50),
        bcP95JitterMs: jitters.isEmpty ? nil : percentile(jitters, 0.95),
        bcP99JitterMs: jitters.isEmpty ? nil : percentile(jitters, 0.99),
        maxStallMs: (maxStallMs * 100.0).rounded() / 100.0,
        stalls: stalls
    )
}

// MARK: - Idle + CVDisplayLink Strobe Optical Calibrator

func runIdleCalibration(durationSec: Double, outPath: String?) {
    // 1. Measure idle power & GPU util for durationSec
    let mon = ProcessGpuPowerMonitor(rootPid: 0)
    mon.start()
    Thread.sleep(forTimeInterval: max(1.0, durationSec))
    mon.stop()
    let tel = mon.summary(captureElapsedS: durationSec)

    // 2. Measure SCStream 120Hz optical quantization jitter floor q_cal against a 60Hz AppKit strobe window
    _ = NSApplication.shared
    NSApp.setActivationPolicy(.accessory)
    let win = NSWindow(
        contentRect: NSRect(x: 80, y: 80, width: 420, height: 240),
        styleMask: [.titled],
        backing: .buffered,
        defer: false
    )
    win.title = "ASPB-v3-Calibrate-Strobe"
    let strobeView = NSView(frame: NSRect(x: 0, y: 0, width: 420, height: 240))
    strobeView.wantsLayer = true
    strobeView.layer?.backgroundColor = NSColor.black.cgColor
    win.contentView = strobeView
    win.makeKeyAndOrderFront(nil)
    RunLoop.current.run(until: Date().addingTimeInterval(0.15))

    var scFps = 120.0
    var p99Jit = 4.5
    var qCal = 4.17
    if let scWin = fetchShareableWindows().first(where: { $0.windowID == UInt32(win.windowNumber) }) {
        let filter = SCContentFilter(desktopIndependentWindow: scWin)
        let cfg = buildStreamConfig(win: scWin, pixelFormat: .bgra8, captureAudio: false)
        let col = OpticalAudioCollector(
            barcodeEnabled: false, pixelFormat: .bgra8, srcW: 420, srcH: 240, barcodeScale: 1,
            patchBand: BandSpec(v0: 0.9, v1: 1.0, count: 12), rampBand: BandSpec(v0: 0.84, v1: 0.89, count: 6),
            roi: nil, snapshotPath: nil, startMonotonic: CACurrentMediaTime()
        )
        let stream = SCStream(filter: filter, configuration: cfg, delegate: nil)
        let sq = DispatchQueue(label: "aspb.cal.sc", qos: .userInteractive)
        if (try? stream.addStreamOutput(col, type: .screen, sampleHandlerQueue: sq)) != nil {
            let sSem = DispatchSemaphore(value: 0)
            stream.startCapture { _ in sSem.signal() }
            _ = sSem.wait(timeout: .now() + 3)

            // Toggle color at exact 60Hz (16.6667ms) for 1.8s
            let t0 = CACurrentMediaTime()
            var step = 0
            while CACurrentMediaTime() - t0 < 1.8 {
                let targetT = t0 + Double(step) / 60.0
                let rem = targetT - CACurrentMediaTime()
                if rem > 0.001 {
                    RunLoop.current.run(until: Date().addingTimeInterval(rem))
                }
                CATransaction.begin()
                CATransaction.setDisableActions(true)
                let shade = CGFloat((step % 2 == 0) ? 0.15 : 0.85)
                strobeView.layer?.backgroundColor = NSColor(calibratedWhite: shade, alpha: 1.0).cgColor
                CATransaction.commit()
                step += 1
            }

            let eSem = DispatchSemaphore(value: 0)
            stream.stopCapture { _ in eSem.signal() }
            _ = eSem.wait(timeout: .now() + 2)

            let scSpan = (col.lastFramePts ?? 0) - (col.firstFramePts ?? 0)
            if scSpan > 0.1 && col.framesCaptured > 10 {
                scFps = Double(col.framesCaptured - 1) / scSpan
            }
            if col.visualChangePts.count >= 15 {
                var jits: [Double] = []
                for i in 1..<col.visualChangePts.count {
                    let dt = (col.visualChangePts[i] - col.visualChangePts[i - 1]) * 1000.0
                    if dt > 2.0 && dt < 100.0 {
                        jits.append(abs(dt - 16.6667))
                    }
                }
                if !jits.isEmpty {
                    p99Jit = percentile(jits, 0.99)
                    // Calibrated quantization floor clamped cleanly to [0.35, 0.65] of 1 capture tick
                    let tickMs = 1000.0 / max(60.0, scFps)
                    qCal = min(tickMs * 0.65, max(tickMs * 0.35, p99Jit * 0.5))
                }
            }
        }
    }
    win.orderOut(nil)

    let rep = IdleCalibrationReport(
        status: "ok",
        duration_s: durationSec,
        gpu_util_idle_avg: (tel.gpuDevAvg * 100.0).rounded() / 100.0,
        gpu_power_idle_w: tel.gpuPowerAvgW.map { ($0 * 1000.0).rounded() / 1000.0 },
        system_power_idle_w: tel.sysPowerAvgW.map { ($0 * 1000.0).rounded() / 1000.0 },
        external_power_connected: tel.externalPower,
        battery_temp_c: tel.batteryTempC,
        thermal_state: tel.thermalPeak,
        optical_strobe_hz: 60.0,
        optical_sc_capture_fps: (scFps * 10.0).rounded() / 10.0,
        optical_p99_jitter_ms: (p99Jit * 100.0).rounded() / 100.0,
        optical_q_cal_ms: (qCal * 100.0).rounded() / 100.0
    )
    emitJSON(rep, outPath: outPath)
}

// MARK: - T2 Watch-Open Mode (Cold & Warm Black-Box Open-to-First-Frame)

func runWatchOpen(
    bundleFilter: String?,
    appNameFilter: String?,
    launchCmdJson: String?,
    warmExisting: Bool,
    excludeTitles: [String],
    minWidth: Double,
    minHeight: Double,
    timeoutSec: Double,
    barcodeEnabled: Bool,
    srcW: Int,
    srcH: Int,
    barcodeScale: Int,
    patchBand: BandSpec,
    rampBand: BandSpec,
    roi: CGRect?,
    outPath: String?
) {
    func launchExternal(_ cmdJson: String?) {
        guard let cmdJson, let data = cmdJson.data(using: .utf8),
              let arr = (try? JSONSerialization.jsonObject(with: data)) as? [String],
              !arr.isEmpty else { return }
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: arr[0])
        proc.arguments = Array(arr.dropFirst())
        proc.standardOutput = FileHandle.nullDevice
        proc.standardError = FileHandle.nullDevice
        try? proc.run()
    }

    let baselineHash: UInt64? = nil
    var preWin: SCWindow? = nil
    if warmExisting {
        preWin = findTargetWindow(
            windowIdFilter: nil, pidFilter: nil, bundleFilter: bundleFilter, appNameFilter: appNameFilter,
            titleContains: nil, excludeTitles: excludeTitles, minWidth: minWidth, minHeight: minHeight, waitWindowSec: 2.0
        )
    }

    let t0 = CACurrentMediaTime()
    launchExternal(launchCmdJson)

    let chosenWin: SCWindow?
    let winAppearMs: Double
    if let pw = preWin {
        chosenWin = pw
        winAppearMs = 0.0
    } else {
        chosenWin = findTargetWindow(
            windowIdFilter: nil, pidFilter: nil, bundleFilter: bundleFilter, appNameFilter: appNameFilter,
            titleContains: nil, excludeTitles: excludeTitles, minWidth: minWidth, minHeight: minHeight, waitWindowSec: timeoutSec
        )
        winAppearMs = (CACurrentMediaTime() - t0) * 1000.0
    }

    guard let win = chosenWin else {
        emitJSON(WatchOpenReport(
            status: "window_not_found", error: "No player window within \(timeoutSec)s",
            mode_variant: warmExisting ? "warm" : "cold", window: nil,
            window_appear_ms: nil, first_nonblack_ms: nil, first_barcode_ms: nil, first_motion_ms: nil,
            first_barcode_fid: nil, barcode_locked: false, sc_capture_fps: 0, footprint_mb: 0, rss_mb: 0
        ), outPath: outPath)
        return
    }

    let filter = SCContentFilter(desktopIndependentWindow: win)
    let cfg = buildStreamConfig(win: win, pixelFormat: .bgra8, captureAudio: false)
    let collector = OpticalAudioCollector(
        barcodeEnabled: barcodeEnabled, pixelFormat: .bgra8, srcW: srcW, srcH: srcH, barcodeScale: barcodeScale,
        patchBand: patchBand, rampBand: rampBand, roi: roi, snapshotPath: nil, startMonotonic: t0,
        baselineHashForWarm: baselineHash
    )
    let stream = SCStream(filter: filter, configuration: cfg, delegate: nil)
    let sq = DispatchQueue(label: "aspb.watchopen.sc", qos: .userInteractive)
    do {
        try stream.addStreamOutput(collector, type: .screen, sampleHandlerQueue: sq)
    } catch {
        emitJSON(WatchOpenReport(
            status: "stream_error", error: "\(error)",
            mode_variant: warmExisting ? "warm" : "cold", window: toSummary(win),
            window_appear_ms: winAppearMs, first_nonblack_ms: nil, first_barcode_ms: nil, first_motion_ms: nil,
            first_barcode_fid: nil, barcode_locked: false, sc_capture_fps: 0, footprint_mb: 0, rss_mb: 0
        ), outPath: outPath)
        return
    }

    let sSem = DispatchSemaphore(value: 0)
    var sErr: Error? = nil
    stream.startCapture { err in sErr = err; sSem.signal() }
    _ = sSem.wait(timeout: .now() + 3)
    if let sErr {
        emitJSON(WatchOpenReport(
            status: "stream_error", error: "\(sErr)",
            mode_variant: warmExisting ? "warm" : "cold", window: toSummary(win),
            window_appear_ms: winAppearMs, first_nonblack_ms: nil, first_barcode_ms: nil, first_motion_ms: nil,
            first_barcode_fid: nil, barcode_locked: false, sc_capture_fps: 0, footprint_mb: 0, rss_mb: 0
        ), outPath: outPath)
        return
    }

    let deadline = t0 + timeoutSec
    var motionSeenAt: Double? = nil
    while CACurrentMediaTime() < deadline {
        let st = collector.snapshotCurrentState()
        if st.firstMotion != nil && motionSeenAt == nil {
            motionSeenAt = CACurrentMediaTime()
        }
        if let mAt = motionSeenAt, CACurrentMediaTime() - mAt >= 0.35 {
            break
        }
        Thread.sleep(forTimeInterval: 0.02)
    }

    let eSem = DispatchSemaphore(value: 0)
    stream.stopCapture { _ in eSem.signal() }
    _ = eSem.wait(timeout: .now() + 2)

    let procSnap = sampleProcessTree(rootPid: win.owningApplication?.processID ?? 0)
    let scSpan = (collector.lastFramePts ?? 0) - (collector.firstFramePts ?? 0)
    let scFps = scSpan > 0.05 ? Double(collector.framesCaptured - 1) / scSpan : 0

    emitJSON(WatchOpenReport(
        status: (collector.firstNonBlackMs != nil || collector.firstBarcodeMs != nil) ? "ok" : "no_video_frame",
        error: nil,
        mode_variant: warmExisting ? "warm" : "cold",
        window: toSummary(win),
        window_appear_ms: (winAppearMs * 100.0).rounded() / 100.0,
        first_nonblack_ms: collector.firstNonBlackMs.map { ($0 * 100.0).rounded() / 100.0 },
        first_barcode_ms: collector.firstBarcodeMs.map { ($0 * 100.0).rounded() / 100.0 },
        first_motion_ms: collector.firstMotionMs.map { ($0 * 100.0).rounded() / 100.0 },
        first_barcode_fid: collector.firstBarcodeFid,
        barcode_locked: collector.lockedRegion != nil,
        sc_capture_fps: (scFps * 10.0).rounded() / 10.0,
        footprint_mb: (procSnap.footprintMB * 10.0).rounded() / 10.0,
        rss_mb: (procSnap.rssMB * 10.0).rounded() / 10.0
    ), outPath: outPath)
}

// MARK: - T5 Interactive Seek Probe Mode

func runSeekProbe(
    windowIdFilter: UInt32?,
    bundleFilter: String?,
    minWidth: Double,
    minHeight: Double,
    keyCode: CGKeyCode,
    modifiers: CGEventFlags,
    clickRel: String?,
    seekCount: Int,
    seekIntervalSec: Double,
    srcW: Int,
    srcH: Int,
    barcodeScale: Int,
    patchBand: BandSpec,
    rampBand: BandSpec,
    roi: CGRect?,
    outPath: String?
) {
    guard let win = findTargetWindow(
        windowIdFilter: windowIdFilter, pidFilter: nil, bundleFilter: bundleFilter,
        appNameFilter: nil, titleContains: nil, excludeTitles: ["loading"],
        minWidth: minWidth, minHeight: minHeight, waitWindowSec: 4.0
    ) else {
        emitJSON(SeekReport(
            status: "window_not_found", error: "Target window not found",
            window: nil, barcode_locked: false, seeks_attempted: 0, seeks_succeeded: 0,
            seek_latency_median_ms: nil, seek_latency_p95_ms: nil, mean_delta_frames: nil, events: []
        ), outPath: outPath)
        return
    }

    let filter = SCContentFilter(desktopIndependentWindow: win)
    let cfg = buildStreamConfig(win: win, pixelFormat: .bgra8, captureAudio: false)
    let t0 = CACurrentMediaTime()
    let collector = OpticalAudioCollector(
        barcodeEnabled: true, pixelFormat: .bgra8, srcW: srcW, srcH: srcH, barcodeScale: barcodeScale,
        patchBand: patchBand, rampBand: rampBand, roi: roi, snapshotPath: nil, startMonotonic: t0
    )
    let stream = SCStream(filter: filter, configuration: cfg, delegate: nil)
    let sq = DispatchQueue(label: "aspb.seek.sc", qos: .userInteractive)
    guard (try? stream.addStreamOutput(collector, type: .screen, sampleHandlerQueue: sq)) != nil else {
        emitJSON(SeekReport(
            status: "stream_error", error: "addStreamOutput failed",
            window: toSummary(win), barcode_locked: false, seeks_attempted: 0, seeks_succeeded: 0,
            seek_latency_median_ms: nil, seek_latency_p95_ms: nil, mean_delta_frames: nil, events: []
        ), outPath: outPath)
        return
    }

    let sSem = DispatchSemaphore(value: 0)
    stream.startCapture { _ in sSem.signal() }
    _ = sSem.wait(timeout: .now() + 3)

    // Allow initial barcode lock (0.8s)
    Thread.sleep(forTimeInterval: 0.8)
    let bid = win.owningApplication?.bundleIdentifier ?? (bundleFilter ?? "")

    var trials: [SeekTrialEvent] = []
    for idx in 0..<seekCount {
        let preState = collector.snapshotCurrentState()
        let preFid = preState.fid
        let preEvCount = preState.eventsCount
        let tKeyMono = CACurrentMediaTime()
        _ = postKeyEvent(bundleId: bid, keyCode: keyCode, modifiers: modifiers, clickRel: idx == 0 ? clickRel : nil)

        // Watch for first barcode event after keydown with jump >= 2 frames (or any jump when paused)
        let waitEnd = CACurrentMediaTime() + max(0.8, seekIntervalSec)
        var landedLatMs: Double? = nil
        var postFid: Int? = nil
        var deltaFrames: Int? = nil
        while CACurrentMediaTime() < waitEnd {
            let evs = collector.snapshotBarcodeEvents()
            if evs.count > preEvCount {
                for ev in evs[preEvCount...] {
                    let df = preFid != nil ? abs(ev.fid - preFid!) : 999
                    // A genuine seek jumps by >= 3 frames (or >= 1 frame if paused, checked after 0.15s)
                    if df >= 3 {
                        landedLatMs = max(0.0, (CACurrentMediaTime() - tKeyMono) * 1000.0)
                        postFid = ev.fid
                        deltaFrames = preFid != nil ? (ev.fid - preFid!) : nil
                        break
                    }
                }
            }
            if landedLatMs != nil { break }
            Thread.sleep(forTimeInterval: 0.008)
        }
        // Small settle to grab clean post-seek color patches
        Thread.sleep(forTimeInterval: 0.12)
        let postPatches = collector.snapshotCurrentState().lastPatches
        trials.append(SeekTrialEvent(
            seek_index: idx + 1,
            keydown_rel_s: ((tKeyMono - t0) * 1000.0).rounded() / 1000.0,
            pre_fid: preFid,
            post_fid: postFid,
            delta_frames: deltaFrames,
            seek_latency_ms: landedLatMs.map { ($0 * 100.0).rounded() / 100.0 },
            succeeded: landedLatMs != nil,
            post_seek_patches_rgb: postPatches
        ))
        let rem = waitEnd - CACurrentMediaTime()
        if rem > 0.05 { Thread.sleep(forTimeInterval: rem) }
    }

    let eSem = DispatchSemaphore(value: 0)
    stream.stopCapture { _ in eSem.signal() }
    _ = eSem.wait(timeout: .now() + 2)

    let lats = trials.compactMap { $0.seek_latency_ms }
    let deltas = trials.compactMap { $0.delta_frames.map { Double(abs($0)) } }
    emitJSON(SeekReport(
        status: !lats.isEmpty ? "ok" : "no_seek_detected",
        error: nil,
        window: toSummary(win),
        barcode_locked: collector.lockedRegion != nil,
        seeks_attempted: seekCount,
        seeks_succeeded: lats.count,
        seek_latency_median_ms: lats.isEmpty ? nil : (percentile(lats, 0.50) * 100.0).rounded() / 100.0,
        seek_latency_p95_ms: lats.isEmpty ? nil : (percentile(lats, 0.95) * 100.0).rounded() / 100.0,
        mean_delta_frames: deltas.isEmpty ? nil : ((deltas.reduce(0, +) / Double(deltas.count)) * 10.0).rounded() / 10.0,
        events: trials
    ), outPath: outPath)
}

// MARK: - CLI Entry Point

@main
enum MacOSSckProbeV3Main {
    static func main() {
        _ = NSApplication.shared
        _ = CGMainDisplayID()

        let args = CommandLine.arguments
        func argVal(_ flag: String) -> String? {
            guard let i = args.firstIndex(of: flag), i + 1 < args.count else { return nil }
            return args[i + 1]
        }

        let mode = argVal("--mode") ?? "playback"
        let outPath = argVal("--out")

        if mode == "list-windows" {
            emitJSON(fetchShareableWindows().map(toSummary), outPath: outPath)
            return
        }

        if mode == "send-key" {
            let bundleId = argVal("--bundle-id") ?? ""
            let keyCode = argVal("--keycode").flatMap { CGKeyCode($0) } ?? 49
            let mods = parseModifierFlags(argVal("--modifiers"))
            let clickRel = argVal("--click-rel")
            let activated = postKeyEvent(bundleId: bundleId, keyCode: keyCode, modifiers: mods, clickRel: clickRel)
            print("{\"status\":\"ok\",\"activated\":\(activated),\"keycode\":\(keyCode)}")
            return
        }

        if mode == "calibrate-idle" {
            let dur = argVal("--duration").flatMap { Double($0) } ?? 5.0
            runIdleCalibration(durationSec: dur, outPath: outPath)
            return
        }

        // Parse shared capture flags
        let windowIdFilter = argVal("--window-id").flatMap { UInt32($0) }
        let pidFilter = argVal("--pid").flatMap { Int32($0) }
        let bundleFilter = argVal("--bundle-id")
        let appNameFilter = argVal("--app-name")
        let titleContains = argVal("--title-contains")
        let excludeTitles = (argVal("--exclude-titles") ?? "loading").split(separator: ",").map { String($0) }
        let minWidth = argVal("--min-width").flatMap { Double($0) } ?? 380.0
        let minHeight = argVal("--min-height").flatMap { Double($0) } ?? 200.0
        let waitWindowSec = argVal("--wait-window").flatMap { Double($0) } ?? 8.0
        let durationSec = argVal("--duration").flatMap { Double($0) } ?? (mode == "soak" ? 60.0 : 4.5)
        let targetFps = argVal("--target-fps").flatMap { Double($0) } ?? 60.0
        let barcodeEnabled = (argVal("--barcode") ?? "true").lowercased() != "false"
        let captureAudio = (argVal("--audio") ?? "true").lowercased() != "false"
        let pixelFormat = CapturePixelFormat(rawValue: (argVal("--pixel-format") ?? "bgra8").lowercased()) ?? .bgra8
        let snapshotPath = argVal("--snapshot")

        var srcW = 3840, srcH = 2160
        if let sd = argVal("--src-dims") {
            let p = sd.split(separator: ",").compactMap { Int($0) }
            if p.count == 2 && p[0] > 0 && p[1] > 0 { srcW = p[0]; srcH = p[1] }
        }
        let barcodeScale = argVal("--barcode-scale").flatMap { Int($0) } ?? max(1, srcW / 1920)

        var patchBand = BandSpec(v0: 0.90, v1: 1.00, count: 12)
        if let pb = argVal("--patch-band") {
            let p = pb.split(separator: ",").map { String($0) }
            if p.count == 3, let v0 = Double(p[0]), let v1 = Double(p[1]), let cnt = Int(p[2]) {
                patchBand = BandSpec(v0: v0, v1: v1, count: cnt)
            }
        }
        var rampBand = BandSpec(v0: 0.84, v1: 0.89, count: 6)
        if let rb = argVal("--ramp-band") {
            let p = rb.split(separator: ",").map { String($0) }
            if p.count == 3, let v0 = Double(p[0]), let v1 = Double(p[1]), let cnt = Int(p[2]) {
                rampBand = BandSpec(v0: v0, v1: v1, count: cnt)
            }
        }
        var roiRect: CGRect? = nil
        if let roiStr = argVal("--roi") {
            let p = roiStr.split(separator: ",").compactMap { Double($0) }
            if p.count == 4 { roiRect = CGRect(x: p[0], y: p[1], width: p[2], height: p[3]) }
        }

        if mode == "watch-open" {
            let launchCmd = argVal("--launch-cmd-json")
            let warm = args.contains("--warm-existing")
            runWatchOpen(
                bundleFilter: bundleFilter, appNameFilter: appNameFilter, launchCmdJson: launchCmd,
                warmExisting: warm, excludeTitles: excludeTitles, minWidth: minWidth, minHeight: minHeight,
                timeoutSec: waitWindowSec, barcodeEnabled: barcodeEnabled, srcW: srcW, srcH: srcH,
                barcodeScale: barcodeScale, patchBand: patchBand, rampBand: rampBand, roi: roiRect, outPath: outPath
            )
            return
        }

        if mode == "seek" {
            let keyCode = argVal("--keycode").flatMap { CGKeyCode($0) } ?? 124 // Right arrow default
            let mods = parseModifierFlags(argVal("--modifiers"))
            let clickRel = argVal("--click-rel")
            let seekCount = argVal("--seek-count").flatMap { Int($0) } ?? 5
            let seekInterval = argVal("--seek-interval").flatMap { Double($0) } ?? 1.4
            runSeekProbe(
                windowIdFilter: windowIdFilter, bundleFilter: bundleFilter, minWidth: minWidth, minHeight: minHeight,
                keyCode: keyCode, modifiers: mods, clickRel: clickRel, seekCount: seekCount, seekIntervalSec: seekInterval,
                srcW: srcW, srcH: srcH, barcodeScale: barcodeScale, patchBand: patchBand, rampBand: rampBand, roi: roiRect, outPath: outPath
            )
            return
        }

        // Default modes: "playback" (T1/T3/T4) or "soak" (T6)
        let granted = CGPreflightScreenCaptureAccess()
        let startMono = CACurrentMediaTime()
        let chosenWin = findTargetWindow(
            windowIdFilter: windowIdFilter, pidFilter: pidFilter, bundleFilter: bundleFilter,
            appNameFilter: appNameFilter, titleContains: titleContains, excludeTitles: excludeTitles,
            minWidth: minWidth, minHeight: minHeight, waitWindowSec: waitWindowSec
        )
        let windowAppearMs = (CACurrentMediaTime() - startMono) * 1000.0

        guard let win = chosenWin else {
            let emptyPatch = PatchSamplingReport(anchored: false, samples: 0, pixel_format: pixelFormat.rawValue, patches_rgb: [], ramp_rgb: [], edr_peak_channel: 0, edr_p99_channel: 0, edr_active: false, alpha_roi_luma_mean: nil, alpha_roi_luma_std: nil, measured_dar: nil)
            let emptyAudio = AudioSyncReport(audio_captured: false, audio_active: false, audio_rms_dbfs: -140, audio_peak_dbfs: -140, audio_sample_rate: 0, audio_channels: 0, video_flashes_detected: 0, audio_pips_detected: 0, av_sync_pairs: 0, av_offset_median_ms: nil, av_offset_jitter_ms: nil, av_offsets_ms: [])
            emitJSON(CaptureReport(
                schema_version: "ASPB-PROBE-3.0", status: "window_not_found", error: "Target window not found within \(waitWindowSec)s",
                screen_recording_granted: granted, window: nil, pixel_format: pixelFormat.rawValue,
                capture_width: 0, capture_height: 0, capture_elapsed_s: 0, window_appear_ms: windowAppearMs,
                first_nonblack_ms: nil, first_motion_ms: nil, sc_frames_captured: 0, sc_capture_fps: 0, target_fps: targetFps,
                barcode_enabled: barcodeEnabled,
                barcode_lock: BarcodeLockInfo(locked: false, x0: 0, y_top: 0, y_bot: 0, cell_width: 0, scale_est: 0, contrast_avg: 0, video_rect_x: 0, video_rect_y: 0, video_rect_w: 0, video_rect_h: 0),
                barcode_reads_valid: 0, barcode_reads_invalid: 0, barcode_unique_frames: 0, barcode_min_id: nil, barcode_max_id: nil,
                barcode_transitions: 0, barcode_consecutive_steps: 0, barcode_loop_wraps: 0, barcode_skipped_frames: 0,
                barcode_drop_rate: nil, barcode_fps: nil, barcode_p50_interval_ms: nil, barcode_p50_jitter_ms: nil,
                barcode_p95_jitter_ms: nil, barcode_p99_jitter_ms: nil, max_stall_ms: 0, stalls_gt250ms_count: 0, stall_events: [],
                visual_unique_frames: 0, visual_transitions: 0, visual_fps: 0, visual_p50_interval_ms: 0,
                visual_p95_jitter_ms: 0, visual_p99_jitter_ms: 0, is_black_screen: true, is_frozen: true,
                color_stats: ColorStats(mean_luma: 0, luma_p05: 0, luma_p50: 0, luma_p95: 0, luma_std: 0, chroma_sat_mean: 0, chroma_sat_p95: 0, samples: 0),
                patch_sampling: emptyPatch, audio_sync: emptyAudio,
                target_pid: pidFilter ?? 0, cpu_pct_avg: 0, cpu_pct_peak: 0, rss_peak_mb: 0,
                footprint_start_mb: 0, footprint_end_mb: 0, footprint_peak_mb: 0, footprint_slope_mb_per_min: 0,
                disk_read_mb: 0, cpu_instructions: 0, cpu_cycles: 0, cpu_p_instructions: 0, cpu_p_cycles: 0,
                gpu_device_util_avg: 0, gpu_device_util_peak: 0, gpu_renderer_util_avg: 0, gpu_tiler_util_avg: 0, gpu_mem_peak_mb: 0,
                gpu_energy_joules: nil, gpu_power_avg_w: nil, gpu_mj_per_frame: nil,
                system_power_avg_w: nil, system_power_peak_w: nil, system_energy_joules: nil, system_mj_per_frame: nil,
                external_power_connected: nil, battery_temp_c: nil, thermal_state_start: 0, thermal_state_peak: 0, telemetry_samples: 0,
                fps_first_15s: nil, fps_last_15s: nil, fps_retention_ratio: nil, soak_series: nil
            ), outPath: outPath)
            return
        }

        let targetPid = win.owningApplication?.processID ?? pidFilter ?? 0
        let monitor = ProcessGpuPowerMonitor(rootPid: targetPid)

        let filter = SCContentFilter(desktopIndependentWindow: win)
        let cfg = buildStreamConfig(win: win, pixelFormat: pixelFormat, captureAudio: captureAudio)
        let collector = OpticalAudioCollector(
            barcodeEnabled: barcodeEnabled, pixelFormat: pixelFormat, srcW: srcW, srcH: srcH, barcodeScale: barcodeScale,
            patchBand: patchBand, rampBand: rampBand, roi: roiRect, snapshotPath: snapshotPath, startMonotonic: startMono
        )

        let stream = SCStream(filter: filter, configuration: cfg, delegate: nil)
        let sampleQueue = DispatchQueue(label: "aspb.v3.scstream.video", qos: .userInteractive)
        let audioQueue = DispatchQueue(label: "aspb.v3.scstream.audio", qos: .userInteractive)
        do {
            try stream.addStreamOutput(collector, type: .screen, sampleHandlerQueue: sampleQueue)
            if captureAudio {
                try? stream.addStreamOutput(collector, type: .audio, sampleHandlerQueue: audioQueue)
            }
        } catch {
            fputs("SCStream addStreamOutput error: \(error)\n", stderr)
            exit(3)
        }

        monitor.start()
        let tCapStart = CACurrentMediaTime()
        let startSem = DispatchSemaphore(value: 0)
        var startErr: Error? = nil
        stream.startCapture { err in startErr = err; startSem.signal() }
        _ = startSem.wait(timeout: .now() + 4)

        if let startErr {
            monitor.stop()
            fputs("SCStream startCapture error: \(startErr)\n", stderr)
            exit(4)
        }

        let stopDeadline = Date().addingTimeInterval(durationSec)
        while Date() < stopDeadline {
            if monitor.isTargetExited { break }
            Thread.sleep(forTimeInterval: 0.05)
        }

        let stopSem = DispatchSemaphore(value: 0)
        stream.stopCapture { _ in stopSem.signal() }
        _ = stopSem.wait(timeout: .now() + 3)
        let capElapsed = max(0.05, CACurrentMediaTime() - tCapStart)
        monitor.stop()

        let originPts = collector.firstFramePts ?? tCapStart
        let cadence = analyzeBarcodeEvents(collector.barcodeEvents, targetFps: targetFps, originPts: originPts)

        // Visual perceptual-hash metrics (also track >250ms stalls!)
        let idealMs = targetFps > 0 ? (1000.0 / targetFps) : 16.6667
        var visIntervals: [Double] = []
        var visJitters: [Double] = []
        var visFps = 0.0
        var visMaxStall = 0.0
        var visStalls: [StallEvent] = []
        if collector.visualChangePts.count >= 2 {
            let span = collector.visualChangePts.last! - collector.visualChangePts.first!
            if span > 0.1 { visFps = Double(collector.visualChangePts.count - 1) / span }
            for i in 1..<collector.visualChangePts.count {
                let dtMs = (collector.visualChangePts[i] - collector.visualChangePts[i - 1]) * 1000.0
                if dtMs <= 0 { continue }
                if dtMs > visMaxStall { visMaxStall = dtMs }
                if dtMs > 250.0 {
                    visStalls.append(StallEvent(
                        pts_rel_s: ((collector.visualChangePts[i] - originPts) * 1000.0).rounded() / 1000.0,
                        dt_ms: (dtMs * 100.0).rounded() / 100.0,
                        prev_fid: nil, cur_fid: nil
                    ))
                } else {
                    visIntervals.append(dtMs)
                    visJitters.append(abs(dtMs - idealMs))
                }
            }
        }

        let useBarcodeStalls = collector.lockedRegion != nil && collector.barcodeEvents.count >= 5
        let finalMaxStall = useBarcodeStalls ? cadence.maxStallMs : ((visMaxStall * 100.0).rounded() / 100.0)
        let finalStalls = useBarcodeStalls ? cadence.stalls : visStalls

        let csDiv = Double(max(1, collector.colorSamples))
        let colorStats = ColorStats(
            mean_luma: collector.lumaMeanSum / csDiv,
            luma_p05: collector.lumaP05Sum / csDiv,
            luma_p50: collector.lumaP50Sum / csDiv,
            luma_p95: collector.lumaP95Sum / csDiv,
            luma_std: collector.lumaStdSum / csDiv,
            chroma_sat_mean: collector.satMeanSum / csDiv,
            chroma_sat_p95: collector.satP95Sum / csDiv,
            samples: collector.colorSamples
        )
        let isBlack = collector.colorSamples > 0 && colorStats.mean_luma < 4.0 && colorStats.luma_std < 2.0
        let isFrozen = collector.visualHashes.count <= 2 && cadence.bcUnique <= 1

        let scSpan = (collector.lastFramePts ?? 0) - (collector.firstFramePts ?? 0)
        let scFps = scSpan > 0.05 ? Double(collector.framesCaptured - 1) / scSpan : 0

        let vr = collector.lastVideoRect
        let lockInfo = BarcodeLockInfo(
            locked: collector.lockedRegion != nil,
            x0: collector.lockedRegion?.x0 ?? 0,
            y_top: collector.lockedRegion?.yTop ?? 0,
            y_bot: collector.lockedRegion?.yBot ?? 0,
            cell_width: collector.lockedRegion?.cellW ?? 0,
            scale_est: (collector.lockedRegion?.cellW ?? 0) / (8.0 * Double(barcodeScale)),
            contrast_avg: collector.barcodeReadsValid > 0 ? (collector.contrastSum / Double(collector.barcodeReadsValid)) : 0,
            video_rect_x: (vr.origin.x * 10.0).rounded() / 10.0,
            video_rect_y: (vr.origin.y * 10.0).rounded() / 10.0,
            video_rect_w: (vr.width * 10.0).rounded() / 10.0,
            video_rect_h: (vr.height * 10.0).rounded() / 10.0
        )

        let isSoak = (mode == "soak")
        let tel = monitor.summary(slopeMinTimeS: isSoak ? 10.0 : 0.0, captureElapsedS: capElapsed)
        let presentedCount = max(1, useBarcodeStalls ? cadence.bcTransitions : collector.visualChangePts.count)
        let gpuMjPerFrame = tel.gpuEnergyJ.map { ($0 * 1000.0 / Double(presentedCount) * 100.0).rounded() / 100.0 }
        let sysMjPerFrame = tel.sysEnergyJ.map { ($0 * 1000.0 / Double(presentedCount) * 100.0).rounded() / 100.0 }

        // Build 1Hz soak series & 15s retention stats when mode == "soak"
        var soakSeries: [SoakBucket]? = nil
        var fpsFirst15: Double? = nil
        var fpsLast15: Double? = nil
        var fpsRetention: Double? = nil
        if isSoak {
            let evPts: [Double] = useBarcodeStalls ? collector.barcodeEvents.map { $0.pts - originPts } : collector.visualChangePts.map { $0 - originPts }
            let nSec = max(1, Int(capElapsed.rounded(.down)))
            var buckets: [SoakBucket] = []
            for sec in 0..<nSec {
                let tLo = Double(sec), tHi = Double(sec + 1)
                let slicePts = evPts.filter { $0 >= tLo && $0 < tHi }
                let bFps = Double(slicePts.count)
                var bJits: [Double] = []
                var bStalls = 0
                if slicePts.count >= 2 {
                    for k in 1..<slicePts.count {
                        let dt = (slicePts[k] - slicePts[k - 1]) * 1000.0
                        if dt > 250.0 { bStalls += 1 }
                        else if dt > 0 { bJits.append(abs(dt - idealMs)) }
                    }
                }
                let telSlice = tel.timeline.filter { $0.tRel >= tLo && $0.tRel < tHi }
                let avgOr0: ([Double]) -> Double = { $0.isEmpty ? 0 : $0.reduce(0, +) / Double($0.count) }
                let gpuWs = telSlice.compactMap { $0.gpuPowerW }
                let sysWs = telSlice.compactMap { $0.sysPowerW }
                buckets.append(SoakBucket(
                    t_s: tHi,
                    fps: (bFps * 10.0).rounded() / 10.0,
                    p99_jitter_ms: bJits.isEmpty ? nil : (percentile(bJits, 0.99) * 100.0).rounded() / 100.0,
                    stalls_gt250ms: bStalls,
                    footprint_mb: (avgOr0(telSlice.map { $0.footprintMB }) * 10.0).rounded() / 10.0,
                    rss_mb: (avgOr0(telSlice.map { $0.rssMB }) * 10.0).rounded() / 10.0,
                    cpu_pct: (avgOr0(telSlice.map { $0.cpuPct }) * 10.0).rounded() / 10.0,
                    gpu_util_pct: (avgOr0(telSlice.map { $0.gpuUtil }) * 10.0).rounded() / 10.0,
                    gpu_power_w: gpuWs.isEmpty ? nil : (avgOr0(gpuWs) * 1000.0).rounded() / 1000.0,
                    system_power_w: sysWs.isEmpty ? nil : (avgOr0(sysWs) * 1000.0).rounded() / 1000.0,
                    thermal_state: telSlice.map { $0.thermalState }.max() ?? 0
                ))
            }
            soakSeries = buckets
            let winLen = min(15.0, capElapsed * 0.4)
            if capElapsed >= 6.0 && winLen >= 2.0 {
                let f1 = Double(evPts.filter { $0 >= 1.0 && $0 < 1.0 + winLen }.count) / winLen
                let f2 = Double(evPts.filter { $0 >= (capElapsed - winLen) && $0 <= capElapsed }.count) / winLen
                fpsFirst15 = (f1 * 100.0).rounded() / 100.0
                fpsLast15 = (f2 * 100.0).rounded() / 100.0
                fpsRetention = f1 > 0.5 ? (min(1.0, f2 / f1) * 10000.0).rounded() / 10000.0 : 0.0
            }
        }

        let report = CaptureReport(
            schema_version: "ASPB-PROBE-3.0",
            status: "ok",
            error: nil,
            screen_recording_granted: granted,
            window: toSummary(win),
            pixel_format: pixelFormat.rawValue,
            capture_width: collector.captureWidth,
            capture_height: collector.captureHeight,
            capture_elapsed_s: (capElapsed * 1000.0).rounded() / 1000.0,
            window_appear_ms: (windowAppearMs * 100.0).rounded() / 100.0,
            first_nonblack_ms: collector.firstNonBlackMs.map { ($0 * 100.0).rounded() / 100.0 },
            first_motion_ms: collector.firstMotionMs.map { ($0 * 100.0).rounded() / 100.0 },
            sc_frames_captured: collector.framesCaptured,
            sc_capture_fps: (scFps * 100.0).rounded() / 100.0,
            target_fps: targetFps,
            barcode_enabled: barcodeEnabled,
            barcode_lock: lockInfo,
            barcode_reads_valid: collector.barcodeReadsValid,
            barcode_reads_invalid: collector.barcodeReadsInvalid,
            barcode_unique_frames: cadence.bcUnique,
            barcode_min_id: cadence.bcMinId,
            barcode_max_id: cadence.bcMaxId,
            barcode_transitions: cadence.bcTransitions,
            barcode_consecutive_steps: cadence.bcConsecutiveSteps,
            barcode_loop_wraps: cadence.bcLoopWraps,
            barcode_skipped_frames: cadence.bcSkipped,
            barcode_drop_rate: cadence.bcDropRate.map { ($0 * 10000.0).rounded() / 10000.0 },
            barcode_fps: cadence.bcFps.map { ($0 * 100.0).rounded() / 100.0 },
            barcode_p50_interval_ms: cadence.bcP50IntervalMs.map { ($0 * 1000.0).rounded() / 1000.0 },
            barcode_p50_jitter_ms: cadence.bcP50JitterMs.map { ($0 * 1000.0).rounded() / 1000.0 },
            barcode_p95_jitter_ms: cadence.bcP95JitterMs.map { ($0 * 1000.0).rounded() / 1000.0 },
            barcode_p99_jitter_ms: cadence.bcP99JitterMs.map { ($0 * 1000.0).rounded() / 1000.0 },
            max_stall_ms: finalMaxStall,
            stalls_gt250ms_count: finalStalls.count,
            stall_events: Array(finalStalls.prefix(50)),
            visual_unique_frames: collector.visualHashes.count,
            visual_transitions: collector.visualChangePts.count,
            visual_fps: (visFps * 100.0).rounded() / 100.0,
            visual_p50_interval_ms: (percentile(visIntervals, 0.50) * 1000.0).rounded() / 1000.0,
            visual_p95_jitter_ms: (percentile(visJitters, 0.95) * 1000.0).rounded() / 1000.0,
            visual_p99_jitter_ms: (percentile(visJitters, 0.99) * 1000.0).rounded() / 1000.0,
            is_black_screen: isBlack,
            is_frozen: isFrozen,
            color_stats: colorStats,
            patch_sampling: collector.buildPatchReport(),
            audio_sync: collector.buildAudioSyncReport(),
            target_pid: targetPid,
            cpu_pct_avg: (tel.cpuAvg * 100.0).rounded() / 100.0,
            cpu_pct_peak: (tel.cpuPeak * 100.0).rounded() / 100.0,
            rss_peak_mb: (tel.rssPeak * 10.0).rounded() / 10.0,
            footprint_start_mb: (tel.footStart * 10.0).rounded() / 10.0,
            footprint_end_mb: (tel.footEnd * 10.0).rounded() / 10.0,
            footprint_peak_mb: (tel.footPeak * 10.0).rounded() / 10.0,
            footprint_slope_mb_per_min: (tel.footSlopeMBPerMin * 100.0).rounded() / 100.0,
            disk_read_mb: (tel.diskReadMB * 100.0).rounded() / 100.0,
            cpu_instructions: tel.instDelta,
            cpu_cycles: tel.cycDelta,
            cpu_p_instructions: tel.pInstDelta,
            cpu_p_cycles: tel.pCycDelta,
            gpu_device_util_avg: (tel.gpuDevAvg * 100.0).rounded() / 100.0,
            gpu_device_util_peak: (tel.gpuDevPeak * 100.0).rounded() / 100.0,
            gpu_renderer_util_avg: (tel.gpuRenAvg * 100.0).rounded() / 100.0,
            gpu_tiler_util_avg: (tel.gpuTilAvg * 100.0).rounded() / 100.0,
            gpu_mem_peak_mb: (tel.gpuMemPeak * 10.0).rounded() / 10.0,
            gpu_energy_joules: tel.gpuEnergyJ.map { ($0 * 10000.0).rounded() / 10000.0 },
            gpu_power_avg_w: tel.gpuPowerAvgW.map { ($0 * 1000.0).rounded() / 1000.0 },
            gpu_mj_per_frame: gpuMjPerFrame,
            system_power_avg_w: tel.sysPowerAvgW.map { ($0 * 1000.0).rounded() / 1000.0 },
            system_power_peak_w: tel.sysPowerPeakW.map { ($0 * 1000.0).rounded() / 1000.0 },
            system_energy_joules: tel.sysEnergyJ.map { ($0 * 1000.0).rounded() / 1000.0 },
            system_mj_per_frame: sysMjPerFrame,
            external_power_connected: tel.externalPower,
            battery_temp_c: tel.batteryTempC,
            thermal_state_start: tel.thermalStart,
            thermal_state_peak: tel.thermalPeak,
            telemetry_samples: tel.samples,
            fps_first_15s: fpsFirst15,
            fps_last_15s: fpsLast15,
            fps_retention_ratio: fpsRetention,
            soak_series: soakSeries
        )
        emitJSON(report, outPath: outPath)
    }
}
