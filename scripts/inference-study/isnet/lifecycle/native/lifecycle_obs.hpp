// lifecycle_obs.hpp -- isolated diagnostic observer for CR-65F-DML-AB-80D7.
//
// This header is copied into an out-of-repository generated host source copy by
// build.mjs and is never part of the product tree.  It only observes real
// production calls: it never changes provider selection, fallback, thread
// configuration, protocol replies or mask/SDF results.  Events are emitted as
// protocol-compatible `{"event": "lifecycle", ...}` frames by main.cpp.  No
// filesystem paths, image contents, raw logs or error text leave the process.
#pragma once

#include <algorithm>
#include <atomic>
#include <cctype>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <limits>
#include <map>
#include <mutex>
#include <sstream>
#include <string>
#include <thread>
#include <utility>
#include <vector>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <dxgi.h>
#include <dxgi1_4.h>
#endif

namespace lifecycle_obs {

namespace detail {

inline bool env_is(const char* name, const char* value) {
    const char* v = std::getenv(name);
    return v && std::strcmp(v, value) == 0;
}

inline bool diag_enabled() noexcept {
    static const bool on = !env_is("CLEARROLL_LIFECYCLE_DIAG", "0");
    return on;
}

inline bool mem_enabled() noexcept {
    static const bool on = env_is("CLEARROLL_LIFECYCLE_MEM", "1");
    return on;
}

inline bool quality_enabled() noexcept {
    static const bool on = env_is("CLEARROLL_LIFECYCLE_QUALITY", "1");
    return on;
}

inline std::string json_quote(const std::string& text) {
    std::string out;
    out.reserve(text.size() + 8);
    for (unsigned char c : text) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) {
                    char buf[8];
                    std::snprintf(buf, sizeof(buf), "\\u%04x", unsigned(c));
                    out += buf;
                } else {
                    out += char(c);
                }
        }
    }
    return out;
}

inline std::string jb(bool v) { return v ? "true" : "false"; }
inline std::string ju(uint64_t v) { return std::to_string(v); }
inline std::string ji(int64_t v) { return std::to_string(v); }
inline std::string jd(double v) {
    if (!std::isfinite(v)) return "null";
    char buf[64];
    std::snprintf(buf, sizeof(buf), "%.9g", v);
    return buf;
}
inline std::string js(const std::string& s) { return json_quote(s); }

inline std::string provider_label(const std::string& p) {
    if (p == "CPU" || p == "DirectML" || p == "CUDA" || p == "TensorRT" || p == "OpenVINO")
        return p;
    return "other";
}

inline std::string ep_label(const std::string& p) {
    if (p == "auto" || p == "dml" || p == "cpu" || p == "cuda" || p == "tensorrt" || p == "openvino")
        return p;
    return "other";
}

inline std::string reason_label(const std::string& r) {
    if (r == "explicit" || r == "default_release" || r == "idle" || r == "memory_pressure" ||
        r == "shutdown" || r == "reconfigure" || r == "switch_model" || r == "clear_model" ||
        r == "unload_task" || r == "unload_idle" || r == "open_failed" || r == "rebuild_cpu" ||
        r == "editor_suspend" || r == "release") {
        return r;
    }
    return "release";
}

inline int64_t qpc_freq() noexcept {
#ifdef _WIN32
    static const int64_t freq = [] {
        LARGE_INTEGER f{};
        if (!QueryPerformanceFrequency(&f) || f.QuadPart <= 0) return int64_t(1);
        return int64_t(f.QuadPart);
    }();
    return freq;
#else
    return 1000000000LL;
#endif
}

inline int64_t qpc_now() noexcept {
#ifdef _WIN32
    LARGE_INTEGER c{};
    if (!QueryPerformanceCounter(&c)) return 0;
    return int64_t(c.QuadPart);
#else
    return 0;
#endif
}

inline bool model_is_isnet(const std::string& model_path) {
    std::string name = model_path;
    const size_t slash = name.find_last_of("/\\");
    if (slash != std::string::npos) name = name.substr(slash + 1);
    for (char& c : name) c = char(std::tolower(static_cast<unsigned char>(c)));
    return name.find("isnet") != std::string::npos;
}

struct MemSample {
    bool ok = false;
    uint64_t budget = 0;
    uint64_t usage = 0;
    uint64_t availReserve = 0;
    uint64_t reservation = 0;
    uint32_t luidLow = 0;
    uint32_t luidHigh = 0;
    std::string error;
};

inline MemSample query_memory() noexcept {
    MemSample m;
#ifdef _WIN32
    try {
        static HMODULE dxgi_mod = LoadLibraryW(L"dxgi.dll");
        if (!dxgi_mod) {
            m.error = "dxgi-load";
            return m;
        }
        using CreateFactoryFn = HRESULT(WINAPI*)(REFIID, void**);
        static const CreateFactoryFn create = []() -> CreateFactoryFn {
            FARPROC raw = GetProcAddress(dxgi_mod, "CreateDXGIFactory1");
            CreateFactoryFn fn = nullptr;
            static_assert(sizeof(fn) == sizeof(raw), "function-pointer-size");
            std::memcpy(&fn, &raw, sizeof(fn));
            return fn;
        }();
        if (!create) {
            m.error = "dxgi-proc";
            return m;
        }
        static const GUID factory_iid = {
            0x770aae78, 0xf26f, 0x4dba, {0xa8, 0x29, 0x25, 0x3c, 0x83, 0xd1, 0xb3, 0x87}};
        static const GUID adapter3_iid = {
            0x645967a4, 0x1392, 0x4310, {0xa7, 0x98, 0x80, 0x53, 0xce, 0x3e, 0x93, 0xfd}};
        IDXGIFactory1* factory = nullptr;
        if (FAILED(create(factory_iid, reinterpret_cast<void**>(&factory))) || !factory) {
            m.error = "dxgi-factory";
            return m;
        }
        IDXGIAdapter1* adapter1 = nullptr;
        if (FAILED(IDXGIFactory1_EnumAdapters1(factory, 0, &adapter1)) || !adapter1) {
            factory->lpVtbl->Release(factory);
            m.error = "dxgi-adapter0";
            return m;
        }
        DXGI_ADAPTER_DESC1 desc{};
        if (SUCCEEDED(IDXGIAdapter1_GetDesc1(adapter1, &desc))) {
            m.luidLow = desc.AdapterLuid.LowPart;
            m.luidHigh = desc.AdapterLuid.HighPart;
        }
        IDXGIAdapter3* adapter3 = nullptr;
        if (FAILED(IDXGIAdapter1_QueryInterface(adapter1, adapter3_iid,
                                                reinterpret_cast<void**>(&adapter3))) ||
            !adapter3) {
            adapter1->lpVtbl->Release(adapter1);
            factory->lpVtbl->Release(factory);
            m.error = "dxgi-adapter3";
            return m;
        }
        DXGI_QUERY_VIDEO_MEMORY_INFO info{};
        const HRESULT hr =
            IDXGIAdapter3_QueryVideoMemoryInfo(adapter3, 0, DXGI_MEMORY_SEGMENT_GROUP_LOCAL, &info);
        if (SUCCEEDED(hr)) {
            m.ok = true;
            m.budget = uint64_t(info.Budget);
            m.usage = uint64_t(info.CurrentUsage);
            m.availReserve = uint64_t(info.AvailableForReservation);
            m.reservation = uint64_t(info.CurrentReservation);
        } else {
            m.error = "dxgi-query";
        }
        adapter3->lpVtbl->Release(adapter3);
        adapter1->lpVtbl->Release(adapter1);
        factory->lpVtbl->Release(factory);
    } catch (...) {
        m.ok = false;
        m.error = "dxgi-exception";
    }
#else
    m.error = "unsupported";
#endif
    return m;
}

}  // namespace detail

using detail::jb;
using detail::jd;
using detail::ji;
using detail::js;
using detail::ju;
using detail::diag_enabled;
using detail::mem_enabled;
using detail::quality_enabled;

struct Capture {
    bool haveSource = false;
    uint32_t srcW = 0;
    uint32_t srcH = 0;
    int srcEncoded = 0;
    std::vector<float> source;

    bool haveProb = false;
    uint32_t probW = 0;
    uint32_t probH = 0;
    std::vector<float> prob;

    bool haveMask = false;
    uint32_t maskW = 0;
    uint32_t maskH = 0;
    std::vector<uint8_t> mask;

    bool haveSdf = false;
    uint32_t sdfW = 0;
    uint32_t sdfH = 0;
    std::vector<float> sdf;
    bool ellipseSubstituted = false;
};

struct RequestCtx {
    uint32_t req = 0;
    std::string method;
    int slot = -1;
    bool active = false;
    uint64_t ellipseStart = 0;
    int64_t beginQpc = 0;
    Capture cap;
};

inline RequestCtx& ctx() {
    static thread_local RequestCtx c;
    return c;
}

struct ReasonSlot {
    std::string current;
};

inline ReasonSlot& reasons() {
    static thread_local ReasonSlot r;
    return r;
}

struct ScopedReason {
    std::string previous;
    explicit ScopedReason(const char* reason) {
        previous = reasons().current;
        reasons().current = reason ? std::string(reason) : std::string();
    }
    ~ScopedReason() { reasons().current = previous; }
    ScopedReason(const ScopedReason&) = delete;
    ScopedReason& operator=(const ScopedReason&) = delete;
};

struct ScopedReasonIfNone {
    bool pushed = false;
    std::string previous;
    explicit ScopedReasonIfNone(const char* reason) {
        if (reasons().current.empty()) {
            previous = reasons().current;
            reasons().current = reason ? std::string(reason) : std::string();
            pushed = true;
        }
    }
    ~ScopedReasonIfNone() {
        if (pushed) reasons().current = previous;
    }
    ScopedReasonIfNone(const ScopedReasonIfNone&) = delete;
    ScopedReasonIfNone& operator=(const ScopedReasonIfNone&) = delete;
};

struct SessionInfo {
    uint64_t gen = 0;
    bool isnet = false;
    std::string provider;
};

struct Shared {
    std::mutex mu;
    uint64_t nextSeq = 0;
    std::vector<std::string> pending;
    std::map<const void*, SessionInfo> sessions;
    std::atomic<bool> vulkanLuidValid{false};
    std::atomic<uint32_t> vulkanLuidLow{0};
    std::atomic<uint32_t> vulkanLuidHigh{0};
};

inline Shared& shared() {
    static Shared s;
    return s;
}

inline std::atomic<uint64_t>& active_subject_gen() {
    static std::atomic<uint64_t> g{0};
    return g;
}

inline std::atomic<uint64_t>& next_gen_counter() {
    static std::atomic<uint64_t> g{0};
    return g;
}

inline std::atomic<uint64_t>& ellipse_counter() {
    static std::atomic<uint64_t> g{0};
    return g;
}

inline constexpr uint64_t kNoGen = std::numeric_limits<uint64_t>::max();

// Recorded once by the generated copy of vulkan_gpu.cpp for the physical
// device the engine actually selected.  Raw LUIDs remain process-local; only
// the equality boolean against DXGI adapter 0 is ever serialized.
inline void record_vulkan_luid(bool valid, uint32_t low, uint32_t high) noexcept {
    try {
        Shared& s = shared();
        s.vulkanLuidLow.store(low, std::memory_order_relaxed);
        s.vulkanLuidHigh.store(high, std::memory_order_relaxed);
        s.vulkanLuidValid.store(valid, std::memory_order_relaxed);
    } catch (...) {
    }
}

inline void record_event(const char* name, const std::string& extra = std::string(),
                         int64_t req_override = -1, uint64_t gen_override = kNoGen,
                         bool with_mem = false) noexcept {
    try {
        if (!diag_enabled()) return;
        std::string mem;
        if (with_mem && mem_enabled()) {
            const detail::MemSample ms = detail::query_memory();
            Shared& st = shared();
            const bool vk_valid = st.vulkanLuidValid.load(std::memory_order_relaxed);
            const uint32_t vk_low = st.vulkanLuidLow.load(std::memory_order_relaxed);
            const uint32_t vk_high = st.vulkanLuidHigh.load(std::memory_order_relaxed);
            const bool luid_match = ms.ok && vk_valid && ms.luidLow == vk_low &&
                                    ms.luidHigh == vk_high;
            mem = "\"memOk\":";
            mem += jb(ms.ok);
            if (ms.ok) {
                mem += ",\"memUsage\":";
                mem += ju(ms.usage);
                mem += ",\"memBudget\":";
                mem += ju(ms.budget);
                mem += ",\"memAvailReserve\":";
                mem += ju(ms.availReserve);
                mem += ",\"memReservation\":";
                mem += ju(ms.reservation);
            } else {
                mem += ",\"memError\":";
                mem += js(ms.error);
            }
            mem += ",\"luidMatch\":";
            mem += jb(luid_match);
        }
        const int64_t qpf = detail::qpc_freq();
        RequestCtx& c = ctx();
        const uint32_t req =
            req_override >= 0 ? uint32_t(req_override) : (c.active ? c.req : 0u);
        const int slot = c.active ? c.slot : -1;
        const uint64_t gen =
            gen_override != kNoGen ? gen_override : active_subject_gen().load(std::memory_order_relaxed);
        Shared& s = shared();
        std::lock_guard<std::mutex> lock(s.mu);
        const int64_t t = detail::qpc_now();
        const uint64_t seq = ++s.nextSeq;
        std::string line;
        line.reserve(192 + extra.size() + mem.size());
        line += "{\"event\":\"lifecycle\",\"schema\":1,\"seq\":";
        line += std::to_string(seq);
        line += ",\"name\":";
        line += detail::json_quote(name ? name : "");
        line += ",\"req\":";
        line += std::to_string(req);
        line += ",\"slot\":";
        line += std::to_string(slot);
        line += ",\"gen\":";
        line += std::to_string(gen);
        line += ",\"t\":";
        line += std::to_string(t);
        line += ",\"qpf\":";
        line += std::to_string(qpf > 0 ? uint64_t(qpf) : 1u);
        if (!extra.empty()) {
            line += ',';
            line += extra;
        }
        if (!mem.empty()) {
            line += ',';
            line += mem;
        }
        line += '}';
        if (s.pending.size() >= 8192) s.pending.erase(s.pending.begin());
        s.pending.push_back(std::move(line));
    } catch (...) {
    }
}

inline std::vector<std::string> take_pending_json() noexcept {
    try {
        Shared& s = shared();
        std::lock_guard<std::mutex> lock(s.mu);
        std::vector<std::string> out;
        out.swap(s.pending);
        return out;
    } catch (...) {
        return {};
    }
}

inline void mem_stage(const char* stage) noexcept {
    if (!diag_enabled() || !mem_enabled()) return;
    record_event("mem_stage", std::string("\"stage\":") + detail::js(stage ? stage : ""), -1, kNoGen, true);
}

inline uint64_t next_session_gen() noexcept {
    return next_gen_counter().fetch_add(1, std::memory_order_relaxed) + 1;
}

inline void request_begin(uint32_t id, const std::string& method) noexcept {
    try {
        RequestCtx& c = ctx();
        c = RequestCtx{};
        c.req = id;
        c.method = method;
        c.slot = -1;
        c.active = true;
        c.ellipseStart = ellipse_counter().load(std::memory_order_relaxed);
        c.beginQpc = detail::qpc_now();
        if (!diag_enabled()) return;
        std::string extra;
        extra += "\"method\":";
        extra += detail::js(method);
        extra += ",\"quality\":";
        extra += jb(quality_enabled());
        extra += ",\"mem\":";
        extra += jb(mem_enabled());
        record_event("request_begin", extra, int64_t(id), kNoGen, true);
    } catch (...) {
    }
}

inline void set_request_slot(int slot) noexcept {
    RequestCtx& c = ctx();
    if (c.active) c.slot = slot;
}

inline bool write_bytes(const std::filesystem::path& path, const void* data, size_t bytes) noexcept {
    try {
        std::ofstream out(path, std::ios::binary | std::ios::trunc);
        if (!out) return false;
        if (bytes) out.write(reinterpret_cast<const char*>(data), std::streamsize(bytes));
        out.flush();
        return bool(out);
    } catch (...) {
        return false;
    }
}

inline void flush_quality(RequestCtx& c) noexcept {
    try {
        if (!diag_enabled() || !quality_enabled()) return;
        Capture& cap = c.cap;
        if (!cap.haveSource && !cap.haveProb && !cap.haveMask && !cap.haveSdf) return;
        namespace fs = std::filesystem;
        std::error_code ec;
        const fs::path root("quality");
        const auto root_status = fs::symlink_status(root, ec);
        if (root_status.type() != fs::file_type::not_found &&
            (!fs::is_directory(root_status) || fs::is_symlink(root_status))) {
            record_event("quality_export",
                         "\"success\":false,\"reason\":\"quality-root-not-directory\"");
            return;
        }
        const fs::path dir = root / std::to_string(c.req);
        const auto dir_status = fs::symlink_status(dir, ec);
        if (dir_status.type() != fs::file_type::not_found &&
            (!fs::is_directory(dir_status) || fs::is_symlink(dir_status))) {
            record_event("quality_export", "\"success\":false,\"reason\":\"quality-dir-not-directory\"");
            return;
        }
        fs::create_directories(dir, ec);
        if (ec) {
            record_event("quality_export", "\"success\":false,\"reason\":\"quality-mkdir\"");
            return;
        }
        const int64_t started = detail::qpc_now();
        const bool core = cap.haveProb && cap.haveMask && cap.haveSdf;
        size_t bytes = 0;
        bool ok = core;
        std::string reason = core ? std::string() : std::string("incomplete-capture");
        if (core) {
            const fs::path prob_path = dir / "0.prob";
            const fs::path mask_path = dir / "0.mask";
            const fs::path sdf_path = dir / "0.sdf";
            ok = write_bytes(prob_path, cap.prob.data(), cap.prob.size() * sizeof(float));
            bytes += cap.prob.size() * sizeof(float);
            if (ok) {
                ok = write_bytes(mask_path, cap.mask.data(), cap.mask.size());
                bytes += cap.mask.size();
            }
            if (ok) {
                ok = write_bytes(sdf_path, cap.sdf.data(), cap.sdf.size() * sizeof(float));
                bytes += cap.sdf.size() * sizeof(float);
            }
            if (!ok) reason = "write-failed";
        }
        if (cap.haveSource) {
            const fs::path src_path = dir / "0.f32";
            const fs::path txt_path = dir / "0.txt";
            const bool wrote = write_bytes(src_path, cap.source.data(), cap.source.size() * sizeof(float));
            const std::string sidecar =
                std::to_string(cap.srcW) + " " + std::to_string(cap.srcH) + " " +
                std::to_string(cap.srcEncoded) + "\n";
            const bool wrote_txt = write_bytes(txt_path, sidecar.data(), sidecar.size());
            if (wrote) bytes += cap.source.size() * sizeof(float);
            if (wrote_txt) bytes += sidecar.size();
            if (!wrote || !wrote_txt) {
                ok = false;
                if (reason.empty()) reason = "source-write-failed";
            }
        }
        const double ms = double(detail::qpc_now() - started) * 1000.0 /
                          double(std::max<int64_t>(1, detail::qpc_freq()));
        std::string extra;
        extra += "\"success\":";
        extra += jb(ok);
        extra += ",\"reason\":";
        extra += detail::js(reason);
        extra += ",\"bytes\":";
        extra += ju(bytes);
        extra += ",\"exportMs\":";
        extra += jd(ms);
        extra += ",\"srcW\":";
        extra += ju(cap.srcW);
        extra += ",\"srcH\":";
        extra += ju(cap.srcH);
        extra += ",\"srcEncoded\":";
        extra += ju(uint64_t(cap.srcEncoded));
        extra += ",\"probW\":";
        extra += ju(cap.probW);
        extra += ",\"probH\":";
        extra += ju(cap.probH);
        extra += ",\"maskW\":";
        extra += ju(cap.maskW);
        extra += ",\"maskH\":";
        extra += ju(cap.maskH);
        extra += ",\"sdfW\":";
        extra += ju(cap.sdfW);
        extra += ",\"sdfH\":";
        extra += ju(cap.sdfH);
        extra += ",\"ellipseSubstituted\":";
        extra += jb(cap.ellipseSubstituted);
        record_event("quality_export", extra);
    } catch (...) {
        try {
            record_event("quality_export", "\"success\":false,\"reason\":\"quality-exception\"");
        } catch (...) {
        }
    }
}

inline void request_end(bool ok, const char* error_code = nullptr) noexcept {
    try {
        RequestCtx& c = ctx();
        if (!c.active) return;
        const int64_t end = detail::qpc_now();
        const double dur_ms = double(end - c.beginQpc) * 1000.0 /
                              double(std::max<int64_t>(1, detail::qpc_freq()));
        flush_quality(c);
        std::string extra;
        extra += "\"method\":";
        extra += detail::js(c.method);
        extra += ",\"success\":";
        extra += jb(ok);
        extra += ",\"durationMs\":";
        extra += jd(dur_ms);
        if (!ok) {
            extra += ",\"errorCode\":";
            extra += detail::js(error_code ? error_code : "error");
        }
        record_event("request_end", extra, int64_t(c.req), kNoGen, true);
        c.active = false;
        c.slot = -1;
        c.method.clear();
        c.req = 0;
        c.cap = Capture{};
    } catch (...) {
        try {
            RequestCtx& c = ctx();
            c.active = false;
            c.cap = Capture{};
        } catch (...) {
        }
    }
}

struct QueueScope {
    uint32_t id = 0;
    std::string method;
    explicit QueueScope(uint32_t request_id, const std::string& method_name = std::string())
        : id(request_id), method(method_name) {
        std::string extra = "\"method\":";
        extra += detail::js(method);
        record_event("queue_begin", extra, int64_t(id));
    }
    ~QueueScope() {
        std::string extra = "\"method\":";
        extra += detail::js(method);
        record_event("queue_end", extra, int64_t(id));
    }
    QueueScope(const QueueScope&) = delete;
    QueueScope& operator=(const QueueScope&) = delete;
};

inline bool load_slot_rgb(int slot, std::vector<float>& rgb, uint32_t& w, uint32_t& h,
                          std::string& error) noexcept {
    try {
        namespace fs = std::filesystem;
        if (slot < 0 || slot > 7) {
            error = "slot-range";
            return false;
        }
        const std::string base = std::to_string(slot);
        const fs::path txt(base + ".txt");
        const fs::path f32(base + ".f32");
        std::error_code ec;
        if (!fs::is_regular_file(fs::symlink_status(txt, ec))) {
            error = "sidecar-missing";
            return false;
        }
        if (!fs::is_regular_file(fs::symlink_status(f32, ec))) {
            error = "input-missing";
            return false;
        }
        const uintmax_t txt_bytes = fs::file_size(txt, ec);
        if (ec || txt_bytes > 256) {
            error = "sidecar-size";
            return false;
        }
        std::ifstream sidecar(txt, std::ios::binary);
        if (!sidecar) {
            error = "sidecar-open";
            return false;
        }
        std::string text((std::istreambuf_iterator<char>(sidecar)),
                         std::istreambuf_iterator<char>());
        std::istringstream iss(text);
        long long pw = 0, ph = 0, pe = 0;
        if (!(iss >> pw >> ph >> pe)) {
            error = "sidecar-format";
            return false;
        }
        std::string extra;
        if (iss >> extra) {
            error = "sidecar-extra";
            return false;
        }
        if (pw < 8 || pw > 1024 || ph < 8 || ph > 1024) {
            error = "sidecar-shape";
            return false;
        }
        if (pe != 1) {
            error = "sidecar-not-srgb";
            return false;
        }
        const uintmax_t floats = uintmax_t(pw) * uintmax_t(ph) * 3u;
        const auto bytes = fs::file_size(f32, ec);
        if (ec || bytes != floats * sizeof(float)) {
            error = "input-size";
            return false;
        }
        rgb.resize(size_t(floats));
        std::ifstream input(f32, std::ios::binary);
        if (!input) {
            error = "input-open";
            return false;
        }
        input.read(reinterpret_cast<char*>(rgb.data()), std::streamsize(bytes));
        if (!input || size_t(input.gcount()) != size_t(bytes)) {
            error = "input-read";
            return false;
        }
        for (float v : rgb) {
            if (!std::isfinite(v)) {
                error = "input-nonfinite";
                return false;
            }
            if (v < 0.0f || v > 1.0f) {
                error = "input-range";
                return false;
            }
        }
        w = uint32_t(pw);
        h = uint32_t(ph);
        return true;
    } catch (...) {
        error = "input-error";
        return false;
    }
}

inline void record_slot_loaded(int slot, uint32_t w, uint32_t h) noexcept {
    std::string extra = "\"slotId\":";
    extra += ju(uint64_t(slot));
    extra += ",\"width\":";
    extra += ju(w);
    extra += ",\"height\":";
    extra += ju(h);
    extra += ",\"encoded\":1";
    record_event("slot_loaded", extra);
}

inline void record_slot_rejected(int slot, const std::string& reason) noexcept {
    std::string extra = "\"slotId\":";
    extra += ju(uint64_t(slot));
    extra += ",\"reason\":";
    extra += detail::js(reason);
    record_event("slot_rejected", extra);
}

inline void record_open(uint32_t width, uint32_t height, bool is_raw, bool bayer,
                        bool full_resolution, bool prefetch_hit, int process_version) noexcept {
    std::string extra;
    extra += "\"width\":";
    extra += ju(width);
    extra += ",\"height\":";
    extra += ju(height);
    extra += ",\"isRaw\":";
    extra += jb(is_raw);
    extra += ",\"bayer\":";
    extra += jb(bayer);
    extra += ",\"fullResolution\":";
    extra += jb(full_resolution);
    extra += ",\"prefetchHit\":";
    extra += jb(prefetch_hit);
    extra += ",\"processVersion\":";
    extra += ju(uint64_t(process_version));
    record_event("open_session", extra);
}

inline void session_open_begin(const void* wrapper, const std::string& want,
                               const std::string& ep_request, bool allow_fallback, int threads,
                               int device, const std::string& model_path) noexcept {
    (void)wrapper;
    std::string extra;
    extra += "\"isnet\":";
    extra += jb(detail::model_is_isnet(model_path));
    extra += ",\"want\":";
    extra += detail::js(detail::ep_label(want));
    extra += ",\"epRequest\":";
    extra += detail::js(ep_request.empty() ? "empty" : detail::ep_label(ep_request));
    extra += ",\"allowFallback\":";
    extra += jb(allow_fallback);
    extra += ",\"threads\":";
    extra += ju(uint64_t(std::max(0, threads)));
    extra += ",\"device\":";
    extra += ji(device);
    record_event("session_open_begin", extra);
}

inline void session_open_end(const void* wrapper, bool ok, const std::string& model_path) noexcept {
    std::string provider = "none";
    uint64_t gen = 0;
    bool have = false;
    {
        Shared& s = shared();
        std::lock_guard<std::mutex> lock(s.mu);
        auto it = s.sessions.find(wrapper);
        if (it != s.sessions.end()) {
            provider = it->second.provider;
            gen = it->second.gen;
            have = true;
        }
    }
    (void)have;
    std::string extra;
    extra += "\"isnet\":";
    extra += jb(detail::model_is_isnet(model_path));
    extra += ",\"success\":";
    extra += jb(ok);
    extra += ",\"provider\":";
    extra += detail::js(detail::provider_label(provider));
    record_event("session_open", extra, -1, gen, true);
}

inline void session_create(const void* wrapper, uint64_t gen, const std::string& provider,
                           bool ok, const std::string& model_path, const char* reason) noexcept {
    try {
        const bool isnet = detail::model_is_isnet(model_path);
        const std::string label = detail::provider_label(provider);
        {
            Shared& s = shared();
            std::lock_guard<std::mutex> lock(s.mu);
            if (ok) {
                SessionInfo info;
                info.gen = gen;
                info.isnet = isnet;
                info.provider = label;
                s.sessions[wrapper] = info;
                if (isnet) active_subject_gen().store(gen, std::memory_order_relaxed);
            }
        }
        std::string extra;
        extra += "\"success\":";
        extra += jb(ok);
        extra += ",\"provider\":";
        extra += detail::js(label);
        extra += ",\"isnet\":";
        extra += jb(isnet);
        extra += ",\"reason\":";
        extra += detail::js(reason ? reason : "open");
        record_event("session_create", extra, -1, gen, true);
    } catch (...) {
    }
}

inline void session_open_failed(const std::string& model_path) noexcept {
    // No CreateSession happened (missing file, DLL or options failure).
    std::string extra;
    extra += "\"isnet\":";
    extra += jb(detail::model_is_isnet(model_path));
    extra += ",\"success\":false,\"provider\":\"none\"";
    record_event("session_open", extra, -1, uint64_t(0), true);
}

inline void session_release(const void* wrapper) noexcept {
    try {
        SessionInfo info;
        bool found = false;
        {
            Shared& s = shared();
            std::lock_guard<std::mutex> lock(s.mu);
            auto it = s.sessions.find(wrapper);
            if (it != s.sessions.end()) {
                info = it->second;
                s.sessions.erase(it);
                found = true;
                if (info.isnet) {
                    uint64_t expected = info.gen;
                    active_subject_gen().compare_exchange_strong(expected, 0, std::memory_order_relaxed);
                }
            }
        }
        if (!found) return;
        const std::string raw_reason = reasons().current;
        const std::string reason = detail::reason_label(raw_reason.empty() ? "release" : raw_reason);
        std::string extra;
        extra += "\"provider\":";
        extra += detail::js(detail::provider_label(info.provider));
        extra += ",\"isnet\":";
        extra += jb(info.isnet);
        extra += ",\"reason\":";
        extra += detail::js(reason);
        record_event("session_release", extra, -1, info.gen, true);
    } catch (...) {
    }
}

inline void session_rebuild(const void* wrapper) noexcept {
    try {
        SessionInfo info;
        bool found = false;
        {
            Shared& s = shared();
            std::lock_guard<std::mutex> lock(s.mu);
            auto it = s.sessions.find(wrapper);
            if (it != s.sessions.end()) {
                info = it->second;
                s.sessions.erase(it);
                found = true;
                if (info.isnet) {
                    uint64_t expected = info.gen;
                    active_subject_gen().compare_exchange_strong(expected, 0, std::memory_order_relaxed);
                }
            }
        }
        if (!found) return;
        std::string extra;
        extra += "\"provider\":";
        extra += detail::js(detail::provider_label(info.provider));
        extra += ",\"isnet\":";
        extra += jb(info.isnet);
        extra += ",\"reason\":\"rebuild_cpu\"";
        record_event("session_rebuild", extra, -1, info.gen, true);
    } catch (...) {
    }
}

inline int64_t run_begin(const void* wrapper, bool reused_output, size_t input_count) noexcept {
    try {
        uint64_t gen = 0;
        std::string provider = "none";
        bool isnet = false;
        {
            Shared& s = shared();
            std::lock_guard<std::mutex> lock(s.mu);
            auto it = s.sessions.find(wrapper);
            if (it != s.sessions.end()) {
                gen = it->second.gen;
                provider = it->second.provider;
                isnet = it->second.isnet;
            }
        }
        std::string extra;
        extra += "\"provider\":";
        extra += detail::js(detail::provider_label(provider));
        extra += ",\"isnet\":";
        extra += jb(isnet);
        extra += ",\"bufferReused\":";
        extra += jb(reused_output);
        extra += ",\"inputCount\":";
        extra += ju(uint64_t(input_count));
        record_event("run_begin", extra, -1, gen, true);
        return detail::qpc_now();
    } catch (...) {
        return 0;
    }
}

inline void run_end(const void* wrapper, int64_t started_qpc, bool ok) noexcept {
    try {
        uint64_t gen = 0;
        std::string provider = "none";
        bool isnet = false;
        {
            Shared& s = shared();
            std::lock_guard<std::mutex> lock(s.mu);
            auto it = s.sessions.find(wrapper);
            if (it != s.sessions.end()) {
                gen = it->second.gen;
                provider = it->second.provider;
                isnet = it->second.isnet;
            }
        }
        const double ms = double(detail::qpc_now() - started_qpc) * 1000.0 /
                          double(std::max<int64_t>(1, detail::qpc_freq()));
        std::string extra;
        extra += "\"provider\":";
        extra += detail::js(detail::provider_label(provider));
        extra += ",\"isnet\":";
        extra += jb(isnet);
        extra += ",\"success\":";
        extra += jb(ok);
        extra += ",\"durMs\":";
        extra += jd(ms);
        record_event("run_end", extra, -1, gen, true);
    } catch (...) {
    }
}

inline void run_fallback(const void* wrapper, const std::string& provider) noexcept {
    try {
        uint64_t gen = 0;
        bool isnet = false;
        {
            Shared& s = shared();
            std::lock_guard<std::mutex> lock(s.mu);
            auto it = s.sessions.find(wrapper);
            if (it != s.sessions.end()) {
                gen = it->second.gen;
                isnet = it->second.isnet;
            }
        }
        std::string extra;
        extra += "\"provider\":";
        extra += detail::js(detail::provider_label(provider));
        extra += ",\"isnet\":";
        extra += jb(isnet);
        extra += ",\"reason\":\"mid_run_retry\"";
        record_event("run_fallback", extra, -1, gen);
    } catch (...) {
    }
}

inline void record_infer_done(const std::string& provider, double prepare_ms, double inference_ms,
                              double release_ms, bool keep_resident) noexcept {
    std::string extra;
    extra += "\"provider\":";
    extra += detail::js(detail::provider_label(provider));
    extra += ",\"prepareMs\":";
    extra += jd(prepare_ms);
    extra += ",\"inferenceMs\":";
    extra += jd(inference_ms);
    extra += ",\"releaseMs\":";
    extra += jd(release_ms);
    extra += ",\"keepResident\":";
    extra += jb(keep_resident);
    record_event("infer_done", extra);
}

inline void record_prediction_cache_hit() noexcept {
    record_event("prediction_cache_hit");
}

inline void record_prediction_cache_store(bool stored) noexcept {
    std::string extra = "\"stored\":";
    extra += jb(stored);
    record_event("prediction_cache_store", extra);
}

inline void record_mask_cache(bool hit, bool source_matte) noexcept {
    std::string extra;
    extra += "\"hit\":";
    extra += jb(hit);
    extra += ",\"sourceMatte\":";
    extra += jb(source_matte);
    record_event("mask_cache", extra);
}

inline void record_mask_cache_clear(size_t entries) noexcept {
    std::string extra = "\"entries\":";
    extra += ju(uint64_t(entries));
    record_event("mask_cache_clear", extra);
}

inline void record_ellipse_fallback() noexcept {
    try {
        ellipse_counter().fetch_add(1, std::memory_order_relaxed);
        record_event("ellipse_fallback");
    } catch (...) {
    }
}

inline void capture_source(const float* rgb, uint32_t w, uint32_t h, bool encoded) noexcept {
    try {
        if (!diag_enabled() || !quality_enabled()) return;
        RequestCtx& c = ctx();
        if (!c.active || !rgb || w == 0 || h == 0 || w > 4096 || h > 4096) return;
        const size_t count = size_t(w) * size_t(h) * 3u;
        if (count > (64u << 20) / sizeof(float)) return;
        c.cap.source.assign(rgb, rgb + count);
        c.cap.srcW = w;
        c.cap.srcH = h;
        c.cap.srcEncoded = encoded ? 1 : 0;
        c.cap.haveSource = true;
    } catch (...) {
    }
}

inline void capture_probability(const std::vector<float>& probability, uint32_t w,
                                uint32_t h) noexcept {
    try {
        if (!diag_enabled() || !quality_enabled()) return;
        RequestCtx& c = ctx();
        if (!c.active || w == 0 || h == 0 || probability.size() != size_t(w) * size_t(h)) return;
        c.cap.prob = probability;
        c.cap.probW = w;
        c.cap.probH = h;
        c.cap.haveProb = true;
    } catch (...) {
    }
}

inline void capture_threshold_mask(const std::vector<uint8_t>& mask, uint32_t w,
                                   uint32_t h) noexcept {
    try {
        if (!diag_enabled() || !quality_enabled()) return;
        RequestCtx& c = ctx();
        if (!c.active || w == 0 || h == 0 || mask.size() != size_t(w) * size_t(h)) return;
        c.cap.mask = mask;
        c.cap.maskW = w;
        c.cap.maskH = h;
        c.cap.haveMask = true;
        size_t fg = 0;
        for (uint8_t v : mask) fg += v ? 1u : 0u;
        std::string extra;
        extra += "\"width\":";
        extra += ju(w);
        extra += ",\"height\":";
        extra += ju(h);
        extra += ",\"foregroundPixels\":";
        extra += ju(uint64_t(fg));
        record_event("threshold_mask", extra);
    } catch (...) {
    }
}

inline void capture_final_mask(const std::vector<float>& sdf, uint32_t w, uint32_t h) noexcept {
    try {
        if (!diag_enabled()) return;
        RequestCtx& c = ctx();
        if (!c.active) return;
        uint64_t positive = 0, negative = 0;
        double min_v = 0.0, max_v = 0.0;
        bool any = false;
        bool finite = true;
        for (float v : sdf) {
            const double d = double(v);
            if (!std::isfinite(d)) {
                finite = false;
                continue;
            }
            if (!any) {
                min_v = max_v = d;
                any = true;
            } else {
                min_v = std::min(min_v, d);
                max_v = std::max(max_v, d);
            }
            if (d > 0.0) ++positive;
            else if (d < 0.0) ++negative;
        }
        const bool ellipse = ellipse_counter().load(std::memory_order_relaxed) != c.ellipseStart;
        if (quality_enabled() && w > 0 && h > 0 && sdf.size() == size_t(w) * size_t(h)) {
            c.cap.sdf = sdf;
            c.cap.sdfW = w;
            c.cap.sdfH = h;
            c.cap.haveSdf = true;
            c.cap.ellipseSubstituted = ellipse;
        }
        std::string extra;
        extra += "\"width\":";
        extra += ju(w);
        extra += ",\"height\":";
        extra += ju(h);
        extra += ",\"sdfMin\":";
        extra += any && finite ? jd(min_v) : "null";
        extra += ",\"sdfMax\":";
        extra += any && finite ? jd(max_v) : "null";
        extra += ",\"positivePixels\":";
        extra += ju(positive);
        extra += ",\"negativePixels\":";
        extra += ju(negative);
        extra += ",\"ellipseSubstituted\":";
        extra += jb(ellipse);
        extra += ",\"finite\":";
        extra += jb(finite);
        record_event("sdf_result", extra);
    } catch (...) {
    }
}

inline void record_render_view(uint32_t width, uint32_t height, bool rgba16, bool print_cached,
                               size_t payload_bytes) noexcept {
    std::string extra;
    extra += "\"width\":";
    extra += ju(width);
    extra += ",\"height\":";
    extra += ju(height);
    extra += ",\"rgba16\":";
    extra += jb(rgba16);
    extra += ",\"printCached\":";
    extra += jb(print_cached);
    extra += ",\"payloadBytes\":";
    extra += ju(uint64_t(payload_bytes));
    record_event("render_view_done", extra, -1, kNoGen, true);
}

inline void record_export_done(uint32_t width, uint32_t height, bool rgba16, bool print_cached,
                               size_t bytes) noexcept {
    std::string extra;
    extra += "\"width\":";
    extra += ju(width);
    extra += ",\"height\":";
    extra += ju(height);
    extra += ",\"rgba16\":";
    extra += jb(rgba16);
    extra += ",\"printCached\":";
    extra += jb(print_cached);
    extra += ",\"bytes\":";
    extra += ju(uint64_t(bytes));
    record_event("export_done", extra, -1, kNoGen, true);
}

inline void record_ai_configure(const std::string& ep_preference, int idle_timeout_secs,
                                int device_id, int intra_threads) noexcept {
    std::string extra;
    extra += "\"epPreference\":";
    extra += detail::js(detail::ep_label(ep_preference));
    extra += ",\"idleTimeoutSecs\":";
    extra += ji(idle_timeout_secs);
    extra += ",\"deviceId\":";
    extra += ji(device_id);
    extra += ",\"intraThreads\":";
    extra += ji(intra_threads);
    record_event("ai_configure", extra);
}

inline void record_idle_trim(size_t freed_scratch, size_t ai_freed, bool memory_pressure) noexcept {
    std::string extra;
    extra += "\"freedScratchBytes\":";
    extra += ju(uint64_t(freed_scratch));
    extra += ",\"aiFreed\":";
    extra += ju(uint64_t(ai_freed));
    extra += ",\"memoryPressure\":";
    extra += jb(memory_pressure);
    record_event("idle_trim", extra, 0, kNoGen, true);
}

}  // namespace lifecycle_obs
