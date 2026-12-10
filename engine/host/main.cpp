// spektralab-host -- the engine as a child process (desktop/HOST-PROTOCOL.md).
//
// stdin/stdout carry length-prefixed frames (u32 header_len, u32 payload_len,
// JSON header, binary payload); stderr is a free-form log. A reader thread
// owns stdin: it answers `ping`, `cancel` and `shutdown` itself and queues
// everything else for one worker thread, which owns the engine. So requests
// run in order, a render can be cancelled while it runs, and a host that is
// busy still answers a liveness check.
//
// The engine is reached only through its C ABI (`spk_engine.h`), exactly as
// the macOS app reaches it -- the host is a client of the engine, not a
// second implementation of any of it.

#include <algorithm>
#include <fstream>
#include <iterator>
#include <atomic>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <filesystem>
#include <limits>
#include <map>
#include <memory>
#include <mutex>
#include <optional>
#include <set>
#include <string>
#include <thread>
#include <vector>
#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#endif

#include "cancel_queue.hpp"
#include "image_io.hpp"
#include "instant_caption.hpp"
#include "instant_finish.hpp"
#include "instant_mtf.hpp"
#include "watermark.hpp"
#include "lens_correction.hpp"
#include "pair_source.hpp"
#include "white_balance.hpp"
#include "io/raw_camera.hpp"
#include "json.hpp"
#include "local_adjust.hpp"
#include "params_schema_generated.hpp"
#include "segmentation_model.hpp"
#include "retouch_pipeline.hpp"
#include "ai/ai_runtime.hpp"
#include "export_pipeline.hpp"
#include "shm_ring.hpp"
#include "output.hpp"
#include "platform.hpp"

#ifdef SPK_LAYER2_SPIKE
int run_layer2_spike(const std::string& shaders);
int run_layer2_linear_probe(const std::string& shaders);
#endif
#include "spektrafilm/spk_engine.h"
#include "pipeline/view.hpp"
#include "pipeline/view_process.hpp"
#include "residency.hpp"

#ifndef CLEARROLL_HOST_VERSION
#define CLEARROLL_HOST_VERSION "0.1.0"
#endif

using spk::Json;
namespace fs = std::filesystem;
using namespace spkhost;

namespace {

constexpr int kProtocol = 1;
constexpr uint32_t kMaxHeader = 64u << 20;

using Clock = std::chrono::steady_clock;
double ms_since(Clock::time_point t) {
    return std::chrono::duration<double, std::milli>(Clock::now() - t).count();
}

// --- logging -------------------------------------------------------------------

int g_log_level = 1;   // 0 error, 1 info, 2 debug
std::mutex g_log_mutex;
void log_line(int level, const std::string& text) {
    if (level > g_log_level) return;
    std::lock_guard<std::mutex> lock(g_log_mutex);
    static const char* names[] = {"error", "info", "debug"};
    std::fprintf(stderr, "clearroll-host %s: %s\n", names[level], text.c_str());
    std::fflush(stderr);
}

// --- framing -------------------------------------------------------------------

std::mutex g_out_mutex;
spkhost::ShmWriter g_shm;

void write_frame(Json header, const void* payload = nullptr, size_t payload_len = 0,
                 spkhost::ShmSlotGuard* prewritten_shm = nullptr) {
    std::lock_guard<std::mutex> lock(g_out_mutex);
    uint32_t shm_slot = 0;
    if (prewritten_shm && prewritten_shm->valid()) {
        Json shm = Json::object();
        shm.set("slot", Json(double(prewritten_shm->slot())));
        shm.set("len", Json(double(prewritten_shm->payload_bytes())));
        header.set("_shm", std::move(shm));
        prewritten_shm->publish();
        payload = nullptr;
        payload_len = 0;
    } else if (payload && payload_len >= spkhost::ShmWriter::kMinPayloadBytes &&
               g_shm.try_write(payload, payload_len, shm_slot)) {
        Json shm = Json::object();
        shm.set("slot", Json(double(shm_slot)));
        shm.set("len", Json(double(payload_len)));
        header.set("_shm", std::move(shm));
        payload = nullptr;
        payload_len = 0;
    }
    const std::string text = header.dump();
    uint8_t prefix[8];
    const uint32_t h = uint32_t(text.size()), p = uint32_t(payload_len);
    for (int i = 0; i < 4; ++i) { prefix[i] = uint8_t(h >> (8 * i)); prefix[4 + i] = uint8_t(p >> (8 * i)); }
    std::fwrite(prefix, 1, 8, stdout);
    std::fwrite(text.data(), 1, text.size(), stdout);
    if (payload_len) std::fwrite(payload, 1, payload_len, stdout);
    std::fflush(stdout);
}

bool read_exact(void* dst, size_t n) {
    uint8_t* p = static_cast<uint8_t*>(dst);
    while (n) {
        const size_t got = std::fread(p, 1, n, stdin);
        if (got == 0) return false;
        p += got;
        n -= got;
    }
    return true;
}

struct Request {
    uint32_t id = 0;
    std::string method;
    Json params = Json::object();
    std::vector<uint8_t> payload;
};

struct HostError : std::runtime_error {
    std::string code, message;
    HostError(std::string c, std::string m)
        : std::runtime_error(m), code(std::move(c)), message(std::move(m)) {}
};

Json number(double v) { return Json(v); }
Json str(const std::string& s) { return Json(s); }

using spk::view::ProcessVersion;

void respond_ok(uint32_t id, Json result, const void* payload = nullptr, size_t n = 0,
                spkhost::ShmSlotGuard* prewritten_shm = nullptr) {
    Json h = Json::object();
    h.set("id", number(id));
    h.set("ok", Json(true));
    h.set("result", std::move(result));
    write_frame(h, payload, n, prewritten_shm);
}

void respond_error(uint32_t id, const std::string& code, const std::string& message) {
    Json e = Json::object();
    e.set("code", str(code));
    e.set("message", str(message));
    Json h = Json::object();
    h.set("id", number(id));
    h.set("ok", Json(false));
    h.set("error", std::move(e));
    write_frame(h);
    const int level = (code == "cancelled") ? 2 : 0;
    log_line(level, "request #" + std::to_string(id) + " failed: " + code + ": " + message);
}

void emit_event(Json event) { write_frame(event); }

// --- state ---------------------------------------------------------------------

struct Session {
    std::string id;
    spk_session* handle = nullptr;
    std::string path;
    uint32_t width = 0, height = 0;
    Metadata metadata;
    std::optional<spk::io::RawMetadata> raw_metadata;
    std::string output_space = "ProPhoto RGB";
    ProcessVersion process_version = ProcessVersion::Encoded;
    DecodeOptions decode;
    std::unique_ptr<PairSource> pair_source;
    Json pair, pair_info;
    std::string pair_signature;
    std::array<std::optional<spk::io::RawMetadata>, 2> pair_raw_metadata;
    std::array<double, 2> pair_gains{1., 1.};
    // A display-encoded source view in the output crop/rotation, used by the
    // optional subject model.  It is cached per geometry: sliders reuse it.
    std::mutex subject_source_mutex;
    std::string subject_source_key;
    std::vector<float> subject_source_rgb;
    uint32_t subject_source_width = 0, subject_source_height = 0;
    uint64_t source_revision = 0;
    // Increments only when decode appearance/geometry changes (WB, lens
    // correction, file revision, retouch), not on a pure half-res -> full-res
    // upgrade whose 1024 px segmentation input is unchanged.
    uint64_t subject_source_revision = 0;
    Json source_geometry = Json::object();
    std::string decoded_file_revision;
    std::vector<spkhost::RetouchOp> retouch_ops;
    std::vector<float> retouch_subject_prob;
    uint32_t retouch_subject_pw = 0, retouch_subject_ph = 0;
    uint64_t retouch_subject_rev = UINT64_MAX;
    // P2-2: retained packed Bayer metadata for zero-redecode GPU WB.
    std::array<uint8_t, 4> bayer_cfa{0, 1, 1, 2};
    float bayer_inv_span = 1.0f;
    bool bayer_half_size = false;
    std::array<float, 4> bayer_as_shot_wb{1.0f, 1.0f, 1.0f, 1.0f};
    // P0-3: LRU stamp for the host's resident-editor budget. Bumped by
    // find_session, i.e. every request that actually touches this editor.
    uint64_t last_used = 0;
};

struct State {
    fs::path resources;
    spk_engine* engine = nullptr;
    bool linear_view_available = false;
    std::string engine_error;
    std::map<std::string, std::shared_ptr<Session>> sessions;
    std::mutex sessions_mutex;   // the reader thread reads `sessions` for cancel
    uint64_t next_session = 1;
    std::map<std::string, OutputTransform> transforms;
    std::mutex transforms_mutex;
    // P0-3: monotonically increasing recency clock for the editor budget.
    uint64_t use_clock = 0;

    // cancellation
    std::mutex cancel_mutex;
    std::string running_session, running_requested_session, running_progress;
    bool running_active = false;
    spkhost::BoundedCancelSet cancelled{1024};   // (session, progress_id) not yet started
    std::atomic<bool> running_cancelled{false};
    spkhost::RetouchDiskCache retouch_cache;
} g;

struct RetouchSyncSummary;
void sync_session_retouch_ops(Session& s,
                              const std::vector<spkhost::RetouchOp>& ops,
                              RetouchSyncSummary* summary = nullptr,
                              const std::string& progress_id = {});

std::timed_mutex g_gpu_mutex;
bool g_pipeline_enabled = false;

std::shared_ptr<Session> find_session(const Json& params, bool restore_pixels = true) {
    const std::string id = params.at("session").as_string();
    std::shared_ptr<Session> session;
    {
        std::lock_guard<std::mutex> lock(g.sessions_mutex);
        auto it = g.sessions.find(id);
        if (it == g.sessions.end()) throw HostError{"not_found", "no session '" + id + "'"};
        session = it->second;
    }
    // P0-3: every request that reaches an editor makes it the most recent
    // candidate to stay resident.
    session->last_used = ++g.use_clock;
    // Only the worker changes residency. Keep the registry available to the
    // cancellation reader while restoring a potentially large cached frame.
    std::string error;
    if (restore_pixels && !spk::view::resume(session->handle, error))
        throw HostError{"io_error", "cannot restore editor cache: " + error};
    return session;
}

// P0-3: bound the resident editor caches. The policy lives in residency.hpp so
// it can be tested without a GPU; this is the part that needs the engine.
// `reserve` slots are left free for editors that are about to be opened: the
// policy runs before the new session exists, so asking it to keep the limit
// resident as-is would leave one extra cache behind on every open.
void suspend_excess_editors(std::size_t reserve = 0) {
    std::vector<std::shared_ptr<Session>> editors;
    {
        std::lock_guard<std::mutex> lock(g.sessions_mutex);
        editors.reserve(g.sessions.size());
        for (const auto& entry : g.sessions) editors.push_back(entry.second);
    }
    std::vector<spkhost::EditorResidency> residency;
    residency.reserve(editors.size());
    for (const auto& editor : editors)
        residency.push_back({editor->last_used, spk::view::suspended(editor->handle)});
    const std::size_t limit = spkhost::resident_editor_limit();
    const std::size_t keep = limit > reserve ? limit - reserve : 0;
    const std::vector<std::size_t> victims = spkhost::editors_to_suspend(residency, keep);
    if (victims.empty()) return;
    for (const std::size_t index : victims) {
        std::string why;
        if (!spk::view::suspend(editors[index]->handle, why))
            throw HostError{"io_error", "cannot suspend editor cache: " + why};
    }
    spk::view::trim_idle_memory(g.engine);
    spkhost::ai::AiRuntime::instance().unload_all();
}

[[noreturn]] void engine_fail(spk_status status, const std::string& what) {
    const std::string message = what + ": " + spk_last_error(g.engine);
    if (status == SPK_ERR_CANCELLED) throw HostError{"cancelled", message};
    if (status == SPK_ERR_UNSUPPORTED) throw HostError{"unsupported", message};
    if (status == SPK_ERR_INVALID_ARG || status == SPK_ERR_USER) throw HostError{"bad_request", message};
    if (status == SPK_ERR_IO) throw HostError{"io_error", message};
    throw HostError{"engine_error", message};
}

void need_engine() {
    if (!g.engine) throw HostError{"engine_error", "the engine did not start: " + g.engine_error};
}

ProcessVersion request_process_version(const Json& params,
                                       ProcessVersion fallback = ProcessVersion::Encoded) {
    if (!params.has("process_version")) return fallback;
    const auto& value = params.at("process_version");
    if (value.is_number()) {
        if (value.as_double() == int(ProcessVersion::Encoded)) return ProcessVersion::Encoded;
        if (g.linear_view_available && value.as_double() == int(ProcessVersion::Linear)) return ProcessVersion::Linear;
    }
    throw HostError{"bad_request", g.linear_view_available
        ? "unsupported process_version; this host supports versions 1 and 2"
        : "unsupported process_version; this host supports version 1"};
}

bool memory_pressure() {
#ifdef _WIN32
    MEMORYSTATUSEX m{};
    m.dwLength = sizeof(m);
    if (!GlobalMemoryStatusEx(&m)) return false;
    constexpr uint64_t reserve = 512ull << 20;
    return m.ullAvailPhys < std::max<uint64_t>(reserve, m.ullTotalPhys / 10) ||
           m.ullAvailPageFile < reserve;
#else
    return false;
#endif
}

Json parse_json(const char* text) {
    Json out;
    std::string error;
    if (!text || !Json::parse(text, out, error)) throw HostError{"internal", "engine returned unparsable JSON: " + error};
    return out;
}

Json take_json(char* text) {
    Json out;
    std::string error;
    const bool ok = text && Json::parse(text, out, error);
    if (text) spk_string_free(text);
    if (!ok) throw HostError{"internal", "engine returned unparsable JSON: " + error};
    return out;
}

const std::string& require_string(const Json& params, const char* key) {
    const Json& v = params.at(key);
    if (!v.is_string() || v.as_string().empty()) throw HostError{"bad_request", std::string("missing string '") + key + "'"};
    return v.as_string();
}

std::string optional_string(const Json& params, const char* key, const std::string& fallback = {}) {
    const Json& v = params.at(key);
    return v.is_string() ? v.as_string() : fallback;
}

std::string iso_datetime(const std::string& exif) {
    // "YYYY:MM:DD HH:MM:SS" -> "YYYY-MM-DDTHH:MM:SS"
    if (exif.size() >= 19 && exif[4] == ':' && exif[7] == ':') {
        std::string s = exif.substr(0, 19);
        s[4] = '-'; s[7] = '-'; s[10] = 'T';
        return s;
    }
    return exif;
}

Json metadata_json(const Metadata& m) {
    Json j = Json::object();
    if (!m.make.empty()) j.set("make", str(m.make));
    if (!m.model.empty()) j.set("model", str(m.model));
    if (!m.lens.empty()) j.set("lens", str(m.lens));
    if (m.iso) j.set("iso", number(*m.iso));
    if (m.shutter_s) j.set("shutter_s", number(*m.shutter_s));
    if (m.aperture) j.set("aperture", number(*m.aperture));
    if (m.focal_mm) j.set("focal_mm", number(*m.focal_mm));
    if(m.lens_correction) {
        const auto& lens=*m.lens_correction;Json info=Json::object();
        info.set("available",Json(lens.available));info.set("applied",Json(lens.applied));
        info.set("profile",str(lens.profile));info.set("reason",str(lens.reason));
        info.set("distortion",Json(lens.distortion));info.set("tca",Json(lens.tca));info.set("vignetting",Json(lens.vignetting));
        info.set("scale",number(lens.scale));
        info.set("focus_distance_m",number(lens.focus_distance_m));
        info.set("focus_distance_assumed",Json(lens.focus_distance_assumed));
        j.set("lens_correction",std::move(info));
    }
    if (m.exposure_program) j.set("exposure_program", number(*m.exposure_program));
    if (m.exposure_bias_ev) j.set("exposure_bias_ev", number(*m.exposure_bias_ev));
    if (m.focal_35mm) j.set("focal_35mm", number(*m.focal_35mm));
    if (!m.datetime_original.empty()) j.set("datetime_original", str(iso_datetime(m.datetime_original)));
    j.set("orientation", number(m.orientation));
    if (m.as_shot_temperature_k && m.as_shot_tint) {
        Json a = Json::object();
        a.set("temperature_k", number(std::round(*m.as_shot_temperature_k)));
        a.set("tint", number(std::round(*m.as_shot_tint * 10) / 10));
        j.set("as_shot", std::move(a));
    }
    return j;
}

Exif exif_of(const Metadata& m) {
    Exif e;
    e.make = m.make;
    e.model = m.model;
    e.lens = m.lens;
    e.datetime_original = m.datetime_original;
    e.iso = m.iso.value_or(0);
    e.shutter_s = m.shutter_s.value_or(0);
    e.aperture = m.aperture.value_or(0);
    e.focal_mm = m.focal_mm.value_or(0);
    e.exposure_program = m.exposure_program; e.exposure_bias_ev = m.exposure_bias_ev; e.focal_35mm = m.focal_35mm;
    e.extra = m.extra_exif;
    return e;
}

std::string output_space_of(const Json& params) {
    const Json& nested = params.path("io.output_color_space");
    if (nested.is_string()) return nested.as_string();
    const Json& flat = params.at("output_color_space");
    if (flat.is_string()) return flat.as_string();
    return "ProPhoto RGB";
}

const OutputTransform& transform(const std::string& src, const std::string& dst) {
    const std::string key = src + "->" + dst;
    {
        std::lock_guard<std::mutex> lock(g.transforms_mutex);
        auto it = g.transforms.find(key);
        if (it != g.transforms.end()) return it->second;
    }
    OutputTransform t;
    std::string error;
    if (!t.fetch(g.engine, src, dst, error)) throw HostError{"engine_error", "output transform " + key + ": " + error};
    std::lock_guard<std::mutex> lock(g.transforms_mutex);
    return g.transforms.emplace(key, std::move(t)).first->second;
}

// Holds a spk_result and frees it.
struct Result {
    spk_result r{};
    ~Result() { if (r.texture) spk_result_free(&r); }
};

// Engine pixels -> the requested wire format. Fills `image` and `payload`.
void package_pixels(const spk_result& r, const std::string& source_space, const Json& params, Json& image,
                    std::vector<uint8_t>& payload) {
    const std::string format = optional_string(params, "format", "rgba8");
    std::string display = optional_string(params, "display");
    if (format != "rgba8" && format != "rgba16") throw HostError{"bad_request", "format must be rgba8 or rgba16"};
    if (format == "rgba8" && display.empty()) display = "srgb";
    const uint32_t w = r.width, h = r.height, stride = r.row_stride_px ? r.row_stride_px : r.width;
    image = Json::object();
    image.set("width", number(w));
    image.set("height", number(h));
    image.set("format", str(format));
    if (format == "rgba16" && display.empty()) {
        payload.resize(size_t(w) * h * 8);
        for (uint32_t y = 0; y < h; ++y) {
            const uint16_t* row = r.rgba16 + size_t(y) * stride * 4;
            uint8_t* out = &payload[size_t(y) * w * 8];
            for (size_t i = 0; i < size_t(w) * 4; ++i) { out[2 * i] = uint8_t(row[i]); out[2 * i + 1] = uint8_t(row[i] >> 8); }
        }
        image.set("color_space", str(source_space));
        image.set("row_bytes", number(double(w) * 8));
        return;
    }
    const std::string target = engine_space_name(display);
    if (target.empty()) throw HostError{"bad_request", "display must be srgb, display-p3 or prophoto"};
    const char* cpu_env = std::getenv("SPEKTRAFILM_CPU_OUTPUT_TRANSFORM");
    const bool force_cpu = cpu_env && std::strcmp(cpu_env, "1") == 0;
    if (g.engine != nullptr && !force_cpu) {
        std::string gpu_err;
        if (spk::view::transform_rgba16(g.engine, r.rgba16, w, h, stride,
                                        source_space, target, format == "rgba16",
                                        payload, gpu_err)) {
            image.set("row_bytes", number(double(w) * (format == "rgba8" ? 4 : 8)));
            image.set("color_space", str(target));
            return;
        }
        log_line(1, "package_pixels: GPU transform fallback to CPU: " + gpu_err);
    }
    const OutputTransform& t = transform(source_space, target);
    std::vector<float> lin;
    t.to_linear(r.rgba16, w, h, stride, lin);
    if (format == "rgba8") {
        t.encode_rgba8(lin, payload);
        image.set("row_bytes", number(double(w) * 4));
    } else {
        std::vector<uint16_t> px;
        t.encode_rgba16(lin, px);
        payload.resize(px.size() * 2);
        for (size_t i = 0; i < px.size(); ++i) { payload[2 * i] = uint8_t(px[i]); payload[2 * i + 1] = uint8_t(px[i] >> 8); }
        image.set("row_bytes", number(double(w) * 8));
    }
    image.set("color_space", str(target));
}

void progress_event_id(const std::string& session_id, const std::string& progress_id, double fraction, const char* stage) {
    if (progress_id.empty()) return;
    Json e = Json::object();
    e.set("event", str("progress"));
    e.set("session", str(session_id));
    e.set("progress_id", str(progress_id));
    e.set("fraction", number(fraction));
    e.set("stage", str(stage));
    emit_event(std::move(e));
}

void progress_event(const Session& s, const std::string& progress_id, double fraction, const char* stage) {
    progress_event_id(s.id, progress_id, fraction, stage);
}

// Marks the session/progress pair as the one in flight; throws if it was
// cancelled while queued.
struct Running {
    Running(const std::string& session, const std::string& progress) {
        std::lock_guard<std::mutex> lock(g.cancel_mutex);
        if (!progress.empty() && (g.cancelled.erase({session, progress}) || g.cancelled.erase({"", progress})))
            throw HostError{"cancelled", "cancelled before it started"};
        g.running_session = session;
        g.running_requested_session = session;
        g.running_progress = progress;
        g.running_active = true;
        g.running_cancelled = false;
    }
    ~Running() {
        std::lock_guard<std::mutex> lock(g.cancel_mutex);
        g.running_session.clear();
        g.running_requested_session.clear();
        g.running_progress.clear();
        g.running_active = false;
        g.running_cancelled = false;
    }
    void bind(const std::string& session) {
        std::lock_guard<std::mutex> lock(g.cancel_mutex);
        g.running_session = session;
    }
};

void check_cancelled() {
    std::lock_guard<std::mutex> lock(g.cancel_mutex);
    if (g.running_cancelled) throw HostError{"cancelled", "operation cancelled"};
}

void check_progress_cancelled(const std::string& progress) {
    if (progress.empty()) return;
    std::lock_guard<std::mutex> lock(g.cancel_mutex);
    if (g.cancelled.contains({"", progress})) throw HostError{"cancelled", "operation cancelled"};
}

// --- methods -------------------------------------------------------------------

Json m_hello(const Request&) {
    Json r = Json::object();
    r.set("protocol", number(kProtocol));
    Json process_versions = Json::array();
    process_versions.push(number(int(ProcessVersion::Encoded)));
    if (g.linear_view_available) process_versions.push(number(int(ProcessVersion::Linear)));
    r.set("process_versions", std::move(process_versions));
    r.set("host_version", str(CLEARROLL_HOST_VERSION));
    r.set("build_info", str(spk_build_info()));
    r.set("resources_dir", str(path_utf8(g.resources)));
    Json thumbnail_options = Json::array(); thumbnail_options.push(str("embedded-only"));
    r.set("thumbnail_options", std::move(thumbnail_options));
    r.set("ai_runtime", spkhost::ai::AiRuntime::instance().capabilities_json());
    Json backend = Json::object();
    backend.set("api", str("vulkan"));
    if (!g.engine) {
        backend.set("available", Json(false));
        backend.set("error", str(g.engine_error));
        r.set("backend", std::move(backend));
        r.set("capabilities", Json());
        return r;
    }
    Json caps = parse_json(spk_capabilities(g.engine));
    const Json& b = caps.at("backend");
    backend.set("available", Json(true));
    backend.set("device_name", str(b.at("gpu").as_string()));
    backend.set("math_mode", str(b.at("math_mode").as_string()));
    backend.set("render_core", str(b.at("render_core").as_string()));
    r.set("backend", std::move(backend));
    r.set("capabilities", std::move(caps));
    Json methods = Json::array();
    for (const char* m : {"hello", "ping", "shutdown", "params_schema", "print_lut_catalog", "memory_report",
                          "probe", "thumbnail", "open", "redecode", "close", "set_params", "get_params", "solve", "render",
                          "scene_latitude", "overscan_geometry", "preview_stock_lut", "cancel", "progress", "open_pair", "update_pair",
                          "export_image", "export_cube", "export_di", "export_cineon", "write_image", "render_view", "export_frame", "render_proof", "render_source", "pick_neutral", "warm_up", "set_segmentation_model", "configure_ai_models", "configure_ai_runtime", "ai_runtime_status", "ai_unload", "retouch_apply", "retouch_sync"})
        methods.push(str(m));
    if (!g_pipeline_enabled) methods.push(str("prefetch"));
    if (g.linear_view_available) {
        methods.push(str("render_linear_print"));
        methods.push(str("prepare_linear_view"));
    }
    r.set("methods", std::move(methods));
    Json view_formats = Json::array(); view_formats.push(str("rgba8")); view_formats.push(str("rgba16"));
    r.set("view_formats", std::move(view_formats));
    Json view_options = Json::array(); view_options.push(str("no_film")); view_options.push(str("export_intent"));
    r.set("view_options", std::move(view_options));
    Json frame_options = Json::array(); frame_options.push(str("no-film"));
    frame_options.push(str("instant-card"));
    frame_options.push(str("instant-paper"));
    frame_options.push(str("watermark-font"));
    r.set("frame_options", std::move(frame_options));
    Json spaces = Json::array();
    for (const auto& space : spk::param_schema::targetColorSpace) spaces.push(str(std::string(space.wire)));
    r.set("export_spaces", std::move(spaces));
    Json tiff_options = Json::array();
    tiff_options.push(str("lzw")); tiff_options.push(str("deflate")); tiff_options.push(str("preview-page"));
    r.set("tiff_options", std::move(tiff_options));
    r.set("export_pipeline", Json(g_pipeline_enabled));
    r.set("prefetch", Json(!g_pipeline_enabled));
    return r;
}

Json m_params_schema(const Request&) { need_engine(); return parse_json(spk_params_schema(g.engine)); }
Json m_print_lut_catalog(const Request&) { need_engine(); return parse_json(spk_print_lut_catalog(g.engine)); }

// RFC-013 §3: pay the per-stock-pair setup (tc_lut contraction, C_max
// bisection, every kernel's first pipeline state) while the user is not
// waiting for a frame. Idempotent; the desktop calls it when the chosen
// stock pair changes, and once at boot for the default pair.
Json m_warm_up(const Request& q) {
    need_engine();
    const std::string film = q.params.has("film_stock") ? require_string(q.params, "film_stock") : std::string();
    const std::string print = q.params.has("print_stock") ? require_string(q.params, "print_stock") : std::string();
    char* reply = nullptr;
    const spk_status st = spk_warm_up(g.engine, film.empty() ? nullptr : film.c_str(),
                                      print.empty() ? nullptr : print.c_str(), &reply);
    if (st != SPK_OK) { if (reply) spk_string_free(reply); engine_fail(st, "warm_up"); }
    return take_json(reply);
}


bool pair_path(const fs::path& path) {
    auto ext = path.extension().wstring();
    std::transform(ext.begin(), ext.end(), ext.begin(), ::towlower);
    return ext == L".spektrapair";
}
Json read_pair(const fs::path& path) {
    std::error_code ec;
    const auto size = fs::file_size(path, ec);
    if (ec) throw HostError{"not_found", "cannot read half-frame pair: " + path_utf8(path)};
    if (size > (1u << 20)) throw HostError{"bad_request", "pair recipe exceeds 1 MiB"};
    std::vector<uint8_t> bytes; std::string error;
    if (!read_file(path, bytes, error)) throw HostError{"io_error", error};
    Json pair;
    if (!Json::parse(std::string(bytes.begin(), bytes.end()), pair, error)) throw HostError{"bad_request", "invalid pair JSON: " + error};
    return pair;
}
Json pair_info(const PairSource::Description& d, const std::array<std::optional<double>,2>& metered = {}) {
    Json info = Json::object(); const char* sides[] = {"left", "right"};
    for (size_t i = 0; i < 2; ++i) {
        const auto& probe = d.probes[i]; Json hole = Json::object();
        hole.set("width", number(probe.width)); hole.set("height", number(probe.height));
        hole.set("kind", str(kind_name(probe.kind))); hole.set("metadata", metadata_json(probe.metadata));
        hole.set("available", Json(d.available[i]));
        if (!d.errors[i].empty()) hole.set("error", str(d.errors[i]));
        if (metered[i]) { hole.set("metered_ev", number(*metered[i])); hole.set("metered_for", str(d.meter_keys[i])); }
        info.set(sides[i], std::move(hole));
    }
    info.set("gates", d.gates); return info;
}
Json pair_view_recipe(const Session& session, const Json* snapshot = nullptr) {
    Json recipe = snapshot ? *snapshot : session.pair;
    Json gates = Json::array();
    for (const auto& rect : session.pair_info.at("gates").items()) {
        Json gate = Json::array();
        const double x = rect.at("x").as_double(), y = rect.at("y").as_double();
        gate.push(number(x)); gate.push(number(y));
        gate.push(number(x + rect.at("width").as_double())); gate.push(number(y + rect.at("height").as_double()));
        gates.push(std::move(gate));
    }
    recipe.set("gates", std::move(gates)); return recipe;
}

Json m_probe(const Request& q) {
    Probe p;
    std::string error;
    const fs::path path = utf8_path(require_string(q.params, "path"));
    if (pair_path(path)) {
        const auto description = PairSource::describe(read_pair(path));
        Json r = Json::object(); r.set("kind", str("pair"));
        r.set("width", number(description.width)); r.set("height", number(description.height));
        const size_t first = description.available[0] ? 0 : 1;
        r.set("metadata", metadata_json(description.probes[first].metadata));
        r.set("pair_info", pair_info(description)); return r;
    }
    if (!probe_file(path, p, error)) {
        std::error_code ec;
        throw HostError{fs::exists(path, ec) ? "decode_failed" : "not_found", error};
    }
    Json r = Json::object();
    r.set("kind", str(kind_name(p.kind)));
    r.set("width", number(p.width));
    r.set("height", number(p.height));
    r.set("metadata", metadata_json(p.metadata));
    return r;
}

Json m_thumbnail(const Request& q, std::vector<uint8_t>& payload) {
    const fs::path path = utf8_path(require_string(q.params, "path"));
    const uint32_t long_edge = uint32_t(std::max(1, q.params.at("long_edge").as_int(256)));
    if (q.params.has("embedded_only") && !q.params.at("embedded_only").is_bool())
        throw HostError{"bad_request", "embedded_only must be boolean"};
    const bool embedded_only = q.params.at("embedded_only").as_bool(false);
    Rgba8 t;
    std::string source, error;
    std::error_code ec;
    if (!fs::exists(path, ec)) throw HostError{"not_found", "not found: " + path_utf8(path)};
    if (pair_path(path)) {
        if (embedded_only) throw HostError{"unsupported", "embedded_only thumbnails require a RAW file"};
        Json recipe=read_pair(path);
        for (const char* side : {"left","right"}) if(recipe.at(side).is_object()) {
            Json hole=recipe.at(side);hole.set("autoExposure",Json(false));hole.set("exposureEV",number(0));recipe.set(side,std::move(hole));
        }
        PairSource composer;FloatImage pixels;PairSource::Description description;std::array<std::optional<double>,2> metered;
        auto decode=[&](const fs::path& file,const Json&,FloatImage& image,Probe& probe,std::string& why) {
            Rgba8 preview;std::string origin;
            if(!spkhost::thumbnail(file,std::min(8192u,long_edge*2),preview,origin,why))return false;
            if(!probe_file(file,probe,why))return false;
            image.width=preview.width;image.height=preview.height;image.rgb.resize(size_t(image.width)*image.height*3);
            for(size_t p=0;p<size_t(image.width)*image.height;++p)for(size_t c=0;c<3;++c)image.rgb[p*3+c]=preview.rgba[p*4+c]/255.f;
            return true;
        };
        if(!composer.compose(recipe,Json::object(),pixels,description,metered,decode,[](const FloatImage&,const std::string&){return 0.;},[]{},error,std::min(4096u,long_edge)))
            throw HostError{"decode_failed",error};
        t.width=pixels.width;t.height=pixels.height;t.rgba.resize(size_t(t.width)*t.height*4);
        for(size_t p=0;p<size_t(t.width)*t.height;++p){for(size_t c=0;c<3;++c)t.rgba[p*4+c]=uint8_t(std::lround(std::clamp(pixels.rgb[p*3+c],0.f,1.f)*255));t.rgba[p*4+3]=255;}
        source="pair-previews";
    } else if (!thumbnail(path, long_edge, t, source, error, embedded_only)) {
        if (error.rfind(kUnsupportedPrefix, 0) == 0)
            throw HostError{"unsupported", error.substr(std::strlen(kUnsupportedPrefix))};
        throw HostError{"decode_failed", error};
    }
    Json image = Json::object();
    image.set("width", number(t.width));
    image.set("height", number(t.height));
    image.set("format", str("rgba8"));
    image.set("color_space", str("sRGB"));
    image.set("row_bytes", number(double(t.width) * 4));
    Json r = Json::object();
    r.set("image", std::move(image));
    r.set("source", str(source));
    r.set("orientation_applied", Json(true));
    payload = std::move(t.rgba);
    return r;
}

DecodeOptions decode_options(const Json& decode) {
    DecodeOptions options;
    if (decode.is_null()) return options;
    if (!decode.is_object()) throw HostError{"bad_request", "decode must be an object"};
    options.raw_mode = optional_string(decode, "raw_mode", "compatible16");
    if (options.raw_mode != "compatible16" && options.raw_mode != "headroom")
        throw HostError{"bad_request", "decode.raw_mode must be compatible16 or headroom"};
    for (const auto& kv : decode.fields()) {
        if (kv.first == "raw_mode") continue;
        if (kv.first == "half_size") {
            if (!kv.second.is_bool()) throw HostError{"bad_request", "half_size must be boolean"};
            options.half_size = kv.second.as_bool(false);
        } else if (kv.first == "white_balance") {
            const Json& wb = kv.second;
            const std::string mode = optional_string(wb, "mode", "as_shot");
            if (mode == "as_shot") continue;
            if (mode != "custom") throw HostError{"bad_request", "white_balance.mode must be as_shot or custom"};
            const double t = wb.at("temperature_k").as_double(0);
            if (!(t >= 2000 && t <= 50000)) throw HostError{"bad_request", "white_balance.temperature_k must be 2000..50000"};
            const double tint = wb.at("tint").as_double(0);
            if (!(tint >= -150 && tint <= 150)) throw HostError{"bad_request", "white_balance.tint must be -150..150"};
            options.temperature_k = t;
            options.tint = tint;
        } else if (kv.first == "lens_correction") {
            if(!kv.second.is_bool())throw HostError{"bad_request","lens_correction must be boolean"};
            options.lens_correction=kv.second.as_bool(false);
        } else if (kv.first == "input_color_space_override") {
            if (!kv.second.is_string()) throw HostError{"bad_request", "input_color_space_override must be string"};
            const std::string ov = kv.second.as_string();
            if (ov != "auto" && ov != "srgb" && ov != "display-p3" && ov != "adobe-rgb" && ov != "linear-prophoto") {
                throw HostError{"bad_request", "decode.input_color_space_override must be auto, srgb, display-p3, adobe-rgb, or linear-prophoto"};
            }
            options.input_color_space_override = ov;
        } else {
            throw HostError{"unsupported", "decode." + kv.first + " is not supported by this host"};
        }
    }
    return options;
}

struct Decoded {
    FloatImage frame;
    Probe probe;
    double decode_ms = 0;
};

bool gpu_demosaic_enabled() {
#if defined(SPK_VULKAN_BACKEND)
    const char* v = std::getenv("SPEKTRAFILM_GPU_DEMOSAIC");
    return !v || (std::strcmp(v, "0") != 0 && std::strcmp(v, "false") != 0);
#else
    return false;
#endif
}

struct BayerScaleResult {
    std::array<float, 4> wb_norm{};
    std::array<float, 4> scale{};
    double exposure_restore = 1.0;
};

BayerScaleResult compute_bayer_scale(const std::array<float, 4>& mul,
                                     const std::array<uint8_t, 4>& cfa,
                                     float inv_span, bool headroom) {
    double dmin = std::numeric_limits<double>::max();
    double dmax = 0.0;
    for (int c = 0; c < 4; ++c) {
        dmin = std::min(dmin, double(mul[c]));
        dmax = std::max(dmax, double(mul[c]));
    }
    const double norm_div = headroom ? dmax : dmin;
    BayerScaleResult r;
    r.exposure_restore = headroom ? (dmax / dmin) : 1.0;
    for (int c = 0; c < 4; ++c) r.wb_norm[c] = float(double(mul[c]) / norm_div);
    for (int slot = 0; slot < 4; ++slot)
        r.scale[slot] = float(double(r.wb_norm[cfa[slot]]) * double(inv_span));
    return r;
}

Decoded decode_frame_cpu(const fs::path& path, const DecodeOptions& options) {
    std::error_code ec;
    if (!fs::exists(path, ec)) throw HostError{"not_found", "not found: " + path_utf8(path)};
    const auto t0 = Clock::now();
    Decoded d;
    std::string error;
    if (!decode_linear_prophoto(path, options, d.frame, d.probe, error)) {
        const std::string prefix = kUnsupportedPrefix;
        if (error.rfind(prefix, 0) == 0) throw HostError{"unsupported", error.substr(prefix.size())};
        throw HostError{"decode_failed", error};
    }
    d.decode_ms = ms_since(t0);
    return d;
}

Decoded decode_frame(const fs::path& path, const DecodeOptions& options) {
    // Do this before LibRaw allocates, not only later in engine_open. Cached
    // session planes remain alive; only unused GPU scratch/staging is reclaimed.
    spk::view::trim_idle_memory(g.engine);
    return decode_frame_cpu(path, options);
}

bool gpu_lens_enabled() {
#if defined(SPK_VULKAN_BACKEND) && !defined(__APPLE__)
    const char* v = std::getenv("SPEKTRAFILM_GPU_LENS");
    return !v || (std::strcmp(v, "0") != 0 && std::strcmp(v, "false") != 0);
#else
    return false;
#endif
}

struct StagedDecode {
    Decoded decoded;
    std::optional<spk::io::UnpackedBayerRaw> bayer;
    std::optional<spkhost::GpuLensPlan> gpu_lens;
    std::string file_revision;
};

StagedDecode decode_frame_staged_impl(const fs::path& path, const DecodeOptions& options, bool trim_gpu) {
    std::error_code ec;
    if (!fs::exists(path, ec)) throw HostError{"not_found", "not found: " + path_utf8(path)};

    StagedDecode staged;
    const bool want_gpu_lens = options.lens_correction && gpu_lens_enabled();
    const bool try_gpu_bayer = gpu_demosaic_enabled() && (!options.lens_correction || want_gpu_lens);

    if (try_gpu_bayer) {
        if (trim_gpu) spk::view::trim_idle_memory(g.engine);
        Probe probe;
        std::string probe_err;
        if (probe_file(path, probe, probe_err) && probe.kind == FileKind::Raw) {
            if (want_gpu_lens) {
                const auto& info = probe.metadata.lens_correction;
                if (!info || !info->available) {
                    const std::string reason = info && !info->reason.empty()
                                                   ? info->reason
                                                   : "lens profile unavailable";
                    throw HostError{"unsupported", "lens correction: " + reason};
                }
            }
            const auto t_bayer = Clock::now();
            std::array<float, 4> user_mul{};
            bool have_mul = true;
            if (options.temperature_k.has_value()) {
                auto wb_raw = std::make_unique<spk::io::detail::CameraLibRaw>();
                std::string wb_err;
                if (wb_raw->open_file(path.c_str()) != 0 ||
                    !multipliers_for(*wb_raw, *options.temperature_k, options.tint.value_or(0.0), user_mul, wb_err)) {
                    throw HostError{"unsupported", wb_err.empty() ? "RAW open failed for white balance" : wb_err};
                }
            } else {
                have_mul = false;
            }
            bool supported = false;
            std::string unpack_err;
            spk::io::UnpackedBayerRaw bayer_raw;
            const bool headroom = (options.raw_mode == "headroom");
            if (spk::io::unpack_bayer_raw(path, have_mul ? &user_mul : nullptr,
                                          headroom, options.half_size, supported, bayer_raw, unpack_err)) {
                staged.decoded.frame.width = bayer_raw.output_width;
                staged.decoded.frame.height = bayer_raw.output_height;
                staged.decoded.frame.raw_timings = bayer_raw.timings;
                staged.decoded.frame.raw_metadata = bayer_raw.metadata;
                staged.decoded.probe = std::move(probe);
                staged.decoded.decode_ms = ms_since(t_bayer);
                if (want_gpu_lens) {
                    Probe lens_probe = staged.decoded.probe;
                    lens_probe.width = staged.decoded.frame.width;
                    lens_probe.height = staged.decoded.frame.height;
                    spkhost::GpuLensPlan plan;
                    std::string err;
                    if (!spkhost::prepare_lens_gpu(lens_probe, &*staged.decoded.frame.raw_metadata, plan, err)) {
                        const std::string prefix = kUnsupportedPrefix;
                        if (err.rfind(prefix, 0) == 0) throw HostError{"unsupported", err.substr(prefix.size())};
                        throw HostError{"decode_failed", err};
                    }
                    staged.gpu_lens = std::move(plan);
                }
                staged.bayer = std::move(bayer_raw);
                return staged;
            } else if (!unpack_err.empty()) {
                throw HostError{"decode_failed", unpack_err};
            }
        }
    }

    if (want_gpu_lens) {
        Probe probe;
        std::string err;
        if (probe_file(path, probe, err) && probe.kind == FileKind::Raw) {
            const auto& info = probe.metadata.lens_correction;
            if (!info || !info->available) {
                const std::string reason = info && !info->reason.empty()
                                               ? info->reason
                                               : "lens profile unavailable";
                throw HostError{"unsupported", "lens correction: " + reason};
            }
            DecodeOptions cpu_opts = options;
            cpu_opts.lens_correction = false;
            staged.decoded = trim_gpu ? decode_frame(path, cpu_opts) : decode_frame_cpu(path, cpu_opts);
            Probe lens_probe = staged.decoded.probe;
            lens_probe.width = staged.decoded.frame.width;
            lens_probe.height = staged.decoded.frame.height;
            spkhost::GpuLensPlan plan;
            const auto* raw_meta = staged.decoded.frame.raw_metadata
                                       ? &*staged.decoded.frame.raw_metadata
                                       : nullptr;
            if (!spkhost::prepare_lens_gpu(lens_probe, raw_meta, plan, err)) {
                const std::string prefix = kUnsupportedPrefix;
                if (err.rfind(prefix, 0) == 0) throw HostError{"unsupported", err.substr(prefix.size())};
                throw HostError{"decode_failed", err};
            }
            staged.gpu_lens = std::move(plan);
            return staged;
        }
    }
    staged.decoded = trim_gpu ? decode_frame(path, options) : decode_frame_cpu(path, options);
    return staged;
}

StagedDecode decode_frame_staged(const fs::path& path, const DecodeOptions& options, bool trim_gpu) {
    auto revision = spkhost::source_file_revision(path);
    auto staged = decode_frame_staged_impl(path, options, trim_gpu);
    // Bind the identity to the decoded pixels. A replacement during the read
    // must never let one revision populate the next revision's patch cache.
    if (!revision.empty() && revision == spkhost::source_file_revision(path))
        staged.file_revision = std::move(revision);
    return staged;
}

// --- adjacent-photo background pre-decode -------------------------------------

struct PrefetchKey {
    std::string path;
    std::string raw_mode = "compatible16";
    std::optional<double> temperature_k, tint;
    bool lens_correction = false;
    std::string input_color_space_override = "auto";
    std::string file_revision;

    bool operator==(const PrefetchKey& o) const {
        return path == o.path && raw_mode == o.raw_mode &&
               temperature_k == o.temperature_k && tint == o.tint &&
               lens_correction == o.lens_correction &&
               input_color_space_override == o.input_color_space_override &&
               file_revision == o.file_revision;
    }
};

bool make_prefetch_key(const fs::path& path, const DecodeOptions& opts, PrefetchKey& out) {
    out.file_revision = spkhost::source_file_revision(path);
    if (out.file_revision.empty()) return false;
    out.path = path_utf8(path);
    out.raw_mode = opts.raw_mode;
    out.temperature_k = opts.temperature_k;
    out.tint = opts.tint;
    out.lens_correction = opts.lens_correction;
    out.input_color_space_override = opts.input_color_space_override;
    return true;
}

class PrefetchManager {
public:
    static constexpr size_t kMaxEntries = 2;
    static constexpr size_t kMaxBytes = 220ull << 20;

    struct Target {
        fs::path path;
        DecodeOptions decode;
    };

    void start() {
        std::lock_guard<std::mutex> lock(mu_);
        if (started_) return;
        enabled_ = true;
        started_ = true;
        std::thread([this] { worker_loop(); }).detach();
    }

    size_t set_targets(std::vector<Target> targets) {
        std::lock_guard<std::mutex> lock(mu_);
        if (!enabled_) return 0;
        ++generation_;
        pending_.clear();
        if (targets.empty()) {
            clear_cache_locked();
            return 0;
        }
        if (memory_pressure()) {
            clear_cache_locked();
            return 0;
        }
        for (auto& t : targets) {
            if (pending_.size() >= kMaxEntries) break;
            if (pair_path(t.path)) continue;
            t.decode.half_size = false;
            PrefetchKey key;
            if (!make_prefetch_key(t.path, t.decode, key)) continue;
            // Already resident? Promote to MRU back and skip re-decoding.
            bool resident = false;
            for (auto it = cache_.begin(); it != cache_.end(); ++it) {
                if (it->key == key) {
                    Entry hit = std::move(*it);
                    cache_.erase(it);
                    cache_.push_back(std::move(hit));
                    resident = true;
                    break;
                }
            }
            if (resident) continue;
            if (has_in_flight_ && in_flight_key_ == key) continue;
            pending_.push_back(std::move(t));
        }
        const size_t queued = pending_.size();
        if (queued > 0) cv_.notify_one();
        return queued;
    }

    void clear_if_pressure() {
        std::lock_guard<std::mutex> lock(mu_);
        if (!cache_.empty()) {
            clear_cache_locked();
            log_line(2, "prefetch cache cleared on memory pressure");
        }
    }

    struct TakeResult {
        bool hit = false;
        StagedDecode staged;
    };

    struct ForegroundGuard {
        PrefetchManager* mgr = nullptr;
        ~ForegroundGuard() {
            if (mgr) mgr->end_foreground();
        }
    };

    TakeResult begin_open(const fs::path& path, const DecodeOptions& options, ForegroundGuard& guard) {
        std::unique_lock<std::mutex> lock(mu_);
        if (!enabled_) return {};
        PrefetchKey key;
        const bool have_key = make_prefetch_key(path, options, key);
        if (have_key) {
            if (auto hit = pop_cache_locked(key)) {
                ++hits_;
                return {true, std::move(*hit)};
            }
            if (has_in_flight_ && in_flight_key_ == key) {
                // Join the in-flight background decode rather than starting a duplicate LibRaw unpack.
                const uint64_t wait_gen = generation_;
                done_cv_.wait(lock, [&] {
                    return !has_in_flight_ || !(in_flight_key_ == key) || generation_ != wait_gen;
                });
                if (auto hit = pop_cache_locked(key)) {
                    ++hits_;
                    return {true, std::move(*hit)};
                }
            }
        }
        ++misses_;
        ++generation_;
        pending_.clear();
        foreground_active_ = true;
        guard.mgr = this;
        return {};
    }

    struct Stats {
        size_t bytes = 0;
        size_t entries = 0;
        uint64_t hits = 0;
        uint64_t misses = 0;
    };

    Stats stats() const {
        std::lock_guard<std::mutex> lock(mu_);
        return {total_bytes_, cache_.size(), hits_, misses_};
    }

private:
    struct Entry {
        PrefetchKey key;
        StagedDecode staged;
        size_t bytes = 0;
    };

    static size_t estimate_bytes(const StagedDecode& s) {
        size_t n = s.decoded.frame.rgb.size() * sizeof(float);
        if (s.bayer) {
            n += s.bayer->bayer.size() * sizeof(uint16_t);
            n += s.bayer->clipped_pixels.size() * sizeof(uint32_t);
        }
        return n;
    }

    void end_foreground() {
        std::lock_guard<std::mutex> lock(mu_);
        foreground_active_ = false;
        cv_.notify_one();
    }

    void clear_cache_locked() {
        cache_.clear();
        total_bytes_ = 0;
    }

    std::optional<StagedDecode> pop_cache_locked(const PrefetchKey& key) {
        for (auto it = cache_.begin(); it != cache_.end(); ++it) {
            if (it->key == key) {
                total_bytes_ -= it->bytes;
                StagedDecode staged = std::move(it->staged);
                cache_.erase(it);
                return staged;
            }
        }
        return std::nullopt;
    }

    void worker_loop() {
        for (;;) {
            Target target;
            PrefetchKey key;
            uint64_t job_gen = 0;
            {
                std::unique_lock<std::mutex> lock(mu_);
                cv_.wait(lock, [&] { return !foreground_active_ && !pending_.empty(); });
                target = std::move(pending_.front());
                pending_.pop_front();
                if (memory_pressure()) {
                    clear_cache_locked();
                    pending_.clear();
                    continue;
                }
                if (!make_prefetch_key(target.path, target.decode, key)) continue;
                bool already = false;
                for (const auto& e : cache_) {
                    if (e.key == key) { already = true; break; }
                }
                if (already) continue;
                has_in_flight_ = true;
                in_flight_key_ = key;
                job_gen = generation_;
            }

            StagedDecode staged;
            bool ok = false;
            try {
                staged = decode_frame_staged(target.path, target.decode, false);
                ok = staged.file_revision == key.file_revision;
            } catch (const std::exception& e) {
                log_line(2, "prefetch skipped for " + key.path + ": " + e.what());
            } catch (...) {
            }

            const size_t bytes = ok ? estimate_bytes(staged) : 0;
            {
                std::lock_guard<std::mutex> lock(mu_);
                if (ok && job_gen == generation_ && !memory_pressure() && bytes > 0 && bytes <= kMaxBytes) {
                    // Remove any duplicate before inserting as MRU back.
                    (void)pop_cache_locked(key);
                    while (!cache_.empty() &&
                           (cache_.size() >= kMaxEntries || total_bytes_ + bytes > kMaxBytes)) {
                        total_bytes_ -= cache_.front().bytes;
                        cache_.pop_front();
                    }
                    cache_.push_back(Entry{key, std::move(staged), bytes});
                    total_bytes_ += bytes;
                    log_line(2, "prefetch cached " + key.path + " (" +
                                    std::to_string(bytes >> 20) + " MiB)");
                }
                has_in_flight_ = false;
                done_cv_.notify_all();
            }
        }
    }

    mutable std::mutex mu_;
    std::condition_variable cv_, done_cv_;
    bool enabled_ = false;
    bool started_ = false;
    bool foreground_active_ = false;
    bool has_in_flight_ = false;
    PrefetchKey in_flight_key_;
    uint64_t generation_ = 0;
    std::deque<Target> pending_;
    std::deque<Entry> cache_;
    size_t total_bytes_ = 0;
    uint64_t hits_ = 0;
    uint64_t misses_ = 0;
} g_prefetch;

Json m_memory_report(const Request&) {
    need_engine();
    Json r = parse_json(spk_memory_report(g.engine));
    const auto st = g_prefetch.stats();
    Json pf = Json::object();
    pf.set("cache_bytes", number(double(st.bytes)));
    pf.set("cache_entries", number(double(st.entries)));
    pf.set("hits", number(double(st.hits)));
    pf.set("misses", number(double(st.misses)));
    r.set("prefetch", std::move(pf));
    r.set("ai", spkhost::ai::AiRuntime::instance().status_json());
    return r;
}

bool apply_gpu_lens_if_requested(spk_session* handle, const spkhost::GpuLensParams& p, std::string& error) {
    spk::view::LensCorrectParams gp;
    gp.orientation = p.orientation;
    gp.dist_model = p.dist_model;
    gp.tca_model = p.tca_model;
    gp.vig_model = p.vig_model;
    gp.norm_scale = p.norm_scale;
    gp.norm_unscale = p.norm_unscale;
    gp.center_x = p.center_x;
    gp.center_y = p.center_y;
    gp.inv_scale = p.inv_scale;
    gp.dist_terms = p.dist_terms;
    gp.tca_terms = p.tca_terms;
    gp.vig_terms = p.vig_terms;
    gp.to_camera = p.to_camera;
    gp.to_working = p.to_working;
    return spk::view::correct_lens_gpu(handle, gp, error);
}

spk_session* engine_open(const FloatImage& frame, const std::string& delta, Json& opened, double& open_ms) {
    const auto t1 = Clock::now();
    spk_image image{frame.rgb.data(), frame.width, frame.height, 3};
    char* reply = nullptr;
    spk_session* handle = spk_open_raw(g.engine, &image,
        frame.clipped_pixels.empty() ? nullptr : frame.clipped_pixels.data(),
        uint32_t(frame.clipped_pixels.size()), delta.empty() ? nullptr : delta.c_str(), &reply);
    if (!handle) {
        if (reply) spk_string_free(reply);
        throw HostError{"engine_error", std::string("open: ") + spk_last_error(g.engine)};
    }
    opened = take_json(reply);
    open_ms = ms_since(t1);
    return handle;
}

spk_session* engine_open_staged(StagedDecode& staged, const std::string& delta, Json& opened, double& open_ms) {
    const auto t0 = Clock::now();
    spk_session* handle = nullptr;
    if (staged.bayer) {
        const auto& bayer_raw = *staged.bayer;
        spk::view::BayerInput input;
        input.bayer = bayer_raw.bayer.data();
        input.width = bayer_raw.width;
        input.height = bayer_raw.height;
        input.flip = bayer_raw.flip;
        input.cfa = bayer_raw.cfa;
        input.black = bayer_raw.black;
        input.scale = bayer_raw.scale;
        input.camera_to_output = bayer_raw.camera_to_output;
        input.exposure_restore = float(bayer_raw.exposure_restore);
        input.headroom = bayer_raw.headroom;
        input.half_size = bayer_raw.half_size;
        char* reply = nullptr;
        handle = spk::view::open_bayer(
            g.engine, input,
            bayer_raw.clipped_pixels.empty() ? nullptr : bayer_raw.clipped_pixels.data(),
            uint32_t(bayer_raw.clipped_pixels.size()),
            delta.empty() ? nullptr : delta.c_str(), &reply);
        if (!handle) {
            if (reply) spk_string_free(reply);
            throw HostError{"engine_error", std::string("open: ") + spk_last_error(g.engine)};
        }
        opened = take_json(reply);
    } else {
        double raw_open_ms = 0;
        handle = engine_open(staged.decoded.frame, delta, opened, raw_open_ms);
    }
    if (staged.gpu_lens) {
        std::string lens_err;
        if (!apply_gpu_lens_if_requested(handle, staged.gpu_lens->params, lens_err)) {
            spk_session_release(handle);
            throw HostError{"engine_error", "gpu lens: " + lens_err};
        }
        staged.decoded.probe.metadata.lens_correction = staged.gpu_lens->info;
    }
    open_ms = ms_since(t0);
    return handle;
}

Json open_reply(const Session& s, const Decoded& d, const Json& opened, double open_ms,
                bool prefetch_hit = false, bool full_resolution = true) {
    Json r = Json::object();
    r.set("session", str(s.id));
    r.set("process_version", number(int(s.process_version)));
    r.set("width", number(d.frame.width));
    r.set("height", number(d.frame.height));
    r.set("kind", str(kind_name(d.probe.kind)));
    r.set("metadata", metadata_json(d.probe.metadata));
    r.set("params", opened.at("params"));
    r.set("detected_input", opened.at("detected_input"));
    if (d.frame.input_profile) {
        Json ip = Json::object();
        ip.set("source", str(d.frame.input_profile->source));
        if (!d.frame.input_profile->profile_name.empty()) {
            ip.set("profile_name", str(d.frame.input_profile->profile_name));
        }
        r.set("input_profile", std::move(ip));
    }
    r.set("output_color_space", str(s.output_space));
    r.set("full_resolution", Json(full_resolution));
    // Additive (protocol 1): the DIR amount the engine's build applied, as a
    // fraction of the requested value. Absent from a host that predates it.
    if (opened.has("coupler_monotone_scale"))
        r.set("coupler_scale", opened.at("coupler_monotone_scale"));
    Json timings = Json::object();
    timings.set("decode", number(d.decode_ms));
    timings.set("open", number(open_ms));
    timings.set("prefetch_hit", Json(prefetch_hit));
    if (d.frame.raw_timings) {
        const auto& t = *d.frame.raw_timings;
        Json raw = Json::object();
        raw.set("open", number(t.open_ms)); raw.set("unpack", number(t.unpack_ms));
        raw.set("process", number(t.process_ms)); raw.set("convert", number(t.convert_ms));
        raw.set("fused_pack", Json(t.fused_pack));
        raw.set("total", number(t.total_ms));
        raw.set("openmp_enabled", Json(t.openmp_enabled)); raw.set("workers", number(t.workers));
        timings.set("raw", std::move(raw));
    }
    r.set("timings_ms", std::move(timings));
    return r;
}

Json m_open(const Request& q) {
    need_engine();
    const auto process_version = request_process_version(q.params);
    // P0-3: make room before the decoder and the engine allocate the new
    // editor's device cache.
    suspend_excess_editors(1);
    const fs::path path = utf8_path(require_string(q.params, "path"));
    const DecodeOptions options = decode_options(q.params.at("decode"));
    const Json& params = q.params.at("params");
    PrefetchManager::ForegroundGuard fg_guard;
    auto pre = g_prefetch.begin_open(path, options, fg_guard);
    const bool prefetch_hit = pre.hit;
    DecodeOptions effective_options = options;

    std::string delta;
    if (params.is_object()) delta = params.dump();

    StagedDecode staged;
    if (prefetch_hit) {
        staged = std::move(pre.staged);
        staged.decoded.decode_ms = 0.0;
        effective_options.half_size = false;
        // Clear any pending/idle scratch before creating the new GPU session.
        spk::view::trim_idle_memory(g.engine);
    } else {
        // P1-3': decoding is about a second of CPU work that leaves the GPU idle,
        // so the user's first render pays the GPU's boost-clock wake-up (measured
        // ~180 ms cold against ~20 ms warm). Overlap a single warm-up with decode
        // instead of busy-looping and competing with LibRaw OpenMP threads.
        std::string warm_film, warm_print;
        if (params.is_object()) {
            warm_film = optional_string(params, "film_stock");
            warm_print = optional_string(params, "print_stock");
        }
        std::thread warmer([&]() {
            char* reply = nullptr;
            spk_warm_up(g.engine, warm_film.empty() ? nullptr : warm_film.c_str(),
                        warm_print.empty() ? nullptr : warm_print.c_str(), &reply);
            if (reply) spk_string_free(reply);
        });
        struct JoinWarmer {
            std::thread& th;
            void finish() {
                if (th.joinable()) th.join();
            }
            ~JoinWarmer() { finish(); }
        } join_warmer{warmer};
        staged = decode_frame_staged(path, options, true);
        join_warmer.finish();
    }
    Json opened;
    double open_ms = 0;
    std::string delta_with_hint = delta;
    {
        const std::string& mk = staged.decoded.probe.metadata.make;
        const std::string& md = staged.decoded.probe.metadata.model;
        if (!mk.empty() || !md.empty()) {
            Json dj = Json::object();
            if (!delta.empty()) {
                std::string perr;
                if (!Json::parse(delta, dj, perr) || !dj.is_object()) dj = Json::object();
            }
            dj.set("camera_model_hint", str(mk + " " + md));
            delta_with_hint = dj.dump();
        }
    }
    spk_session* handle = engine_open_staged(staged, delta_with_hint, opened, open_ms);
    Decoded& d = staged.decoded;

    auto s = std::make_shared<Session>();
    s->handle = handle;
    s->process_version = process_version;
    s->path = path_utf8(path);
    s->decoded_file_revision = std::move(staged.file_revision);
    s->width = d.frame.width;
    s->height = d.frame.height;
    s->metadata = d.probe.metadata;
    s->raw_metadata = std::move(d.frame.raw_metadata);
    s->decode = effective_options;
    s->output_space = output_space_of(opened.at("params"));
    if (staged.bayer) {
        s->bayer_cfa = staged.bayer->cfa;
        s->bayer_inv_span = staged.bayer->inv_span;
        s->bayer_half_size = staged.bayer->half_size;
        s->bayer_as_shot_wb = staged.bayer->as_shot_wb;
    }
    {
        std::lock_guard<std::mutex> lock(g.sessions_mutex);
        s->id = "s" + std::to_string(g.next_session++);
        g.sessions[s->id] = s;
    }
    std::string raw_threads;
    if (!staged.bayer && d.frame.raw_timings)
        raw_threads = " openmp " + std::string(d.frame.raw_timings->openmp_enabled ? "on" : "off") +
                      " workers " + std::to_string(d.frame.raw_timings->workers);
    const char* mode_label = staged.bayer
                                 ? (staged.gpu_lens ? " gpu-bayer+gpu-lens unpack " : " gpu-bayer unpack ")
                                 : " decode ";
    log_line(1, "open " + s->id + " " + s->path + " " + std::to_string(d.frame.width) + "x" +
                    std::to_string(d.frame.height) + mode_label + std::to_string(int(d.decode_ms)) +
                    " ms, open " + std::to_string(int(open_ms)) + " ms" +
                    (prefetch_hit ? " (prefetch hit)" : "") + raw_threads);
    const bool full_resolution = staged.bayer ? !staged.bayer->half_size : !effective_options.half_size;
    return open_reply(*s, d, opened, open_ms, prefetch_hit, full_resolution);
}


// Hole settings are the persisted pair schema, not the flat host decode wire.
// Translate once, then use the same validation and decoder as an ordinary RAW.
Json pair_decode_wire(const Json& settings) {
    Json wire = Json::object();
    if (settings.has("rawMode")) wire.set("raw_mode", settings.at("rawMode"));
    if (settings.has("lensCorrection")) wire.set("lens_correction", settings.at("lensCorrection"));
    if (settings.has("inputColorSpaceOverride") && settings.at("inputColorSpaceOverride").is_string()) {
        wire.set("input_color_space_override", settings.at("inputColorSpaceOverride"));
    }
    const std::string mode = optional_string(settings, "whiteBalance", "As Shot");
    Json wb = Json::object(); wb.set("mode", str(mode == "As Shot" ? "as_shot" : "custom"));
    if (mode != "As Shot") {
        wb.set("temperature_k", settings.at("temperature")); wb.set("tint", settings.at("tint"));
    }
    wire.set("white_balance", std::move(wb)); return wire;
}
void apply_snapshot(const std::shared_ptr<Session>& s, const Json& p, bool ignore_source_geometry = false);
Json m_pair(const Request& q, bool updating, bool parent_running = false) {
    need_engine();
    // P0-3: a new pair builds its own session; keep the resident budget.
    if (!updating) suspend_excess_editors(1);
    auto s = updating ? find_session(q.params, false) : std::make_shared<Session>();
    if (!updating) s->process_version = request_process_version(q.params);
    if (updating && !s->pair_source) throw HostError{"bad_request", "update_pair requires a pair session"};
    const std::string path = updating ? s->path : require_string(q.params,"path");
    Json recipe = q.params.has("pair") ? q.params.at("pair") : read_pair(utf8_path(path));
    Json params = q.params.at("params");
    if (!params.is_object()) params = Json::object();
    // Exposure is measured/applied per hole. Film compensation still applies
    // to the entire piece in the normal pipeline, including its unexposed gap.
    params.set("auto_exposure", Json(false));
    params.set("exposure_baseline_ev", number(0));
    recipe=PairSource::carry_meter_readings(recipe,params,s->pair);
    const auto signature = PairSource::signature(recipe, params);
    if (updating && signature == s->pair_signature) {
        Json snapshot = Json::object(); snapshot.set("params", params);
        apply_snapshot(s, snapshot);
        s->pair=recipe;
        Json r=Json::object(); r.set("session",str(s->id));r.set("width",number(s->width));r.set("height",number(s->height));
        r.set("kind",str("pair"));r.set("metadata",metadata_json(s->metadata));r.set("pair_info",s->pair_info);
        char* current=nullptr;if(spk_get_params(s->handle,&current)!=SPK_OK)engine_fail(SPK_ERR_INTERNAL,"pair parameters");
        r.set("params",take_json(current));return r;
    }
    std::unique_ptr<Running> running;
    if (!parent_running) running=std::make_unique<Running>(updating?s->id:std::string{},optional_string(q.params,"progress_id"));
    check_cancelled();
    const auto started=Clock::now();
    if(!s->pair_source)s->pair_source=std::make_unique<PairSource>();
    Decoded decoded;PairSource::Description description;std::array<std::optional<double>,2> metered;
    std::string error;
    auto decode=[&](const fs::path& file,const Json& settings,FloatImage& image,Probe& probe,std::string& why) {
        check_cancelled();spk::view::trim_idle_memory(g.engine);
        const auto options=decode_options(pair_decode_wire(settings));
        return decode_linear_prophoto(file,options,image,probe,why);
    };
    auto meter=[&](const FloatImage& image,const std::string& method) {
        Json probe=params;probe.set("auto_exposure",Json(true));probe.set("auto_exposure_method",str(method));
        probe.set("exposure_compensation_ev",number(0));probe.set("overscan_active",Json(false));probe.set("date_imprint_active",Json(false));
        probe.set("film_format_mm",number(24));
        Json opened;double ms=0;spk_session* temporary=engine_open(image,probe.dump(),opened,ms);
        struct Release{spk_session* value;~Release(){spk_session_release(value);}}release{temporary};
        char* text=nullptr;const auto status=spk_solve(temporary,"exposure",&text);
        if(status!=SPK_OK){if(text)spk_string_free(text);engine_fail(status,"pair exposure meter");}
        const auto value=take_json(text).at("solved_params").at("exposure_compensation_ev");
        if(!value.is_number())throw HostError{"engine_error","pair meter returned no exposure"};
        return value.as_double();
    };
    if(!s->pair_source->compose(recipe,params,decoded.frame,description,metered,decode,meter,check_cancelled,error))
        throw HostError{"decode_failed",error};
    decoded.decode_ms=ms_since(started);const size_t first=description.available[0]?0:1;
    decoded.probe.width=decoded.frame.width;decoded.probe.height=decoded.frame.height;decoded.probe.metadata=description.probes[first].metadata;
    decoded.probe.metadata.as_shot_temperature_k.reset();decoded.probe.metadata.as_shot_tint.reset();
    check_cancelled();Json opened;double open_ms=0;spk_session* handle=engine_open(decoded.frame,params.dump(),opened,open_ms);
    spk_session* old=nullptr;
    {
        std::lock_guard<std::mutex> lock(g.sessions_mutex);old=s->handle;s->handle=handle;
        if(!updating){s->id="s"+std::to_string(g.next_session++);g.sessions[s->id]=s;}
    }
    if(old)spk_session_release(old);
    s->path=path;s->width=decoded.frame.width;s->height=decoded.frame.height;s->metadata=decoded.probe.metadata;s->raw_metadata.reset();
    // Canonical source signature includes the actual applied readings now, so
    // receiving these computed fields back from the UI does not redevelop grain.
    for (size_t i=0;i<2;++i) if(metered[i]) {
        const char* side=i?"right":"left";auto hole=recipe.at(side);
        hole.set("meteredEV",number(*metered[i]));hole.set("meteredFor",str(description.meter_keys[i]));recipe.set(side,std::move(hole));
    }
    s->output_space=output_space_of(opened.at("params"));s->pair=recipe;s->pair_signature=PairSource::signature(recipe,params);s->pair_info=pair_info(description,metered);
    s->pair_raw_metadata=description.raw_metadata;s->pair_gains=description.gains;
    Json r=open_reply(*s,decoded,opened,open_ms);r.set("kind",str("pair"));r.set("pair_info",s->pair_info);return r;
}

// R2: decode the session's file again with other decode settings, keeping its
// id and its params. The engine session is replaced (a new source means a new
// negative); on any failure the old one is untouched.
Json m_redecode(const Request& q) {
    auto s = find_session(q.params, false);
    const DecodeOptions options = decode_options(q.params.at("decode"));
    // P2-2 + P3-1: Real-time GPU white balance / raw_mode / lens-correction switch
    // directly on the resident Bayer buffer without reopening LibRaw or CPU decode.
    if (spk::view::has_bayer(s->handle) && !spk::view::suspended(s->handle) &&
        s->raw_metadata && (!options.lens_correction || gpu_lens_enabled()) &&
        options.half_size == s->bayer_half_size && gpu_demosaic_enabled()) {
        std::error_code ec;
        if (!fs::exists(utf8_path(s->path), ec))
            throw HostError{"not_found", "not found: " + s->path};

        std::optional<spkhost::GpuLensPlan> lens_plan;
        if (options.lens_correction) {
            const auto& info = s->metadata.lens_correction;
            if (!info || !info->available) {
                const std::string reason = info && !info->reason.empty()
                                               ? info->reason
                                               : "lens profile unavailable";
                throw HostError{"unsupported", "lens correction: " + reason};
            }
            Probe lens_probe;
            lens_probe.kind = FileKind::Raw;
            lens_probe.width = s->width;
            lens_probe.height = s->height;
            lens_probe.metadata = s->metadata;
            spkhost::GpuLensPlan plan;
            std::string lens_err;
            if (!spkhost::prepare_lens_gpu(lens_probe, &*s->raw_metadata, plan, lens_err)) {
                const std::string prefix = kUnsupportedPrefix;
                if (lens_err.rfind(prefix, 0) == 0)
                    throw HostError{"unsupported", lens_err.substr(prefix.size())};
                throw HostError{"decode_failed", lens_err};
            }
            lens_plan = std::move(plan);
        }

        std::array<float, 4> mul = s->bayer_as_shot_wb;
        if (options.temperature_k.has_value()) {
            std::string wb_err;
            if (!multipliers_for_matrix(s->raw_metadata->camera_from_xyz,
                                        *options.temperature_k, options.tint.value_or(0.0),
                                        mul, wb_err)) {
                throw HostError{"unsupported", wb_err};
            }
        }
        const bool headroom = (options.raw_mode == "headroom");
        const auto bs = compute_bayer_scale(mul, s->bayer_cfa, s->bayer_inv_span, headroom);

        const auto t1 = Clock::now();
        std::string reb_err;
        if (!spk::view::rebalance_bayer(s->handle, bs.scale, float(bs.exposure_restore),
                                        headroom, reb_err)) {
            throw HostError{"engine_error", reb_err};
        }
        if (lens_plan) {
            std::string lens_err;
            if (!apply_gpu_lens_if_requested(s->handle, lens_plan->params, lens_err)) {
                throw HostError{"engine_error", "gpu lens: " + lens_err};
            }
            s->metadata.lens_correction = lens_plan->info;
        } else if (s->metadata.lens_correction) {
            s->metadata.lens_correction->applied = false;
        }
        const double rebalance_ms = ms_since(t1);

        char* current = nullptr;
        const spk_status st = spk_get_params(s->handle, &current);
        if (st != SPK_OK) engine_fail(st, "get_params");
        Json params = take_json(current);
        Json opened = Json::object();
        opened.set("params", std::move(params));
        Json det = Json::object();
        det.set("input_color_space", str("ProPhoto RGB"));
        det.set("input_cctf_decoding", Json(false));
        det.set("input_color_space_source", str("caller"));
        opened.set("detected_input", std::move(det));

        s->raw_metadata->post_scale_pre_mul = bs.wb_norm;
        s->raw_metadata->headroom_enabled = headroom;
        s->raw_metadata->white_balance_exposure_restore = bs.exposure_restore;
        s->decode = options;
        ++s->source_revision;
        ++s->subject_source_revision;
        {
            std::lock_guard<std::mutex> lock(s->subject_source_mutex);
            s->subject_source_key.clear();
            s->subject_source_rgb.clear();
            s->subject_source_width = s->subject_source_height = 0;
        }
        s->retouch_subject_prob.clear();
        s->retouch_subject_rev = UINT64_MAX;
        if (!s->retouch_ops.empty()) {
            const auto existing_ops = s->retouch_ops;
            try { sync_session_retouch_ops(*s, existing_ops); }
            catch (const std::exception& e) {
                log_line(1, std::string("redecode retouch resync skipped: ") + e.what());
            }
        }

        Decoded d;
        d.frame.width = s->width;
        d.frame.height = s->height;
        d.frame.raw_metadata = s->raw_metadata;
        d.probe.kind = FileKind::Raw;
        d.probe.width = s->width;
        d.probe.height = s->height;
        d.probe.metadata = s->metadata;
        d.decode_ms = 0.0;
        log_line(1, "redecode " + s->id +
                        (lens_plan ? " gpu-bayer rebalance+gpu-lens " : " gpu-bayer rebalance ") +
                        std::to_string(rebalance_ms) + " ms");
        return open_reply(*s, d, opened, rebalance_ms, false, !options.half_size);
    }

    StagedDecode staged = decode_frame_staged(utf8_path(s->path), options, true);
    char* current = nullptr;
    const spk_status st = spk_get_params(s->handle, &current);
    if (st != SPK_OK) engine_fail(st, "get_params");
    Json params = take_json(current);
    Json opened;
    double open_ms = 0;
    spk_session* handle = engine_open_staged(staged, params.dump(), opened, open_ms);
    Decoded& d = staged.decoded;
    spk_session* old = nullptr;
    {
        std::lock_guard<std::mutex> lock(g.sessions_mutex);
        old = s->handle;
        s->handle = handle;
    }
    spk_session_release(old);
    const bool same_appearance =
        s->decoded_file_revision == staged.file_revision &&
        s->decode.raw_mode == options.raw_mode &&
        s->decode.temperature_k == options.temperature_k &&
        s->decode.tint == options.tint &&
        s->decode.lens_correction == options.lens_correction &&
        s->decode.input_color_space_override == options.input_color_space_override;
    // Upgrading a half-size RAW preview (>= 1024 px long edge) to full
    // resolution feeds the same 1024 px sRGB input into subject segmentation;
    // keep the cached subject matte so opening a RAW with a subject mask does
    // not run BiRefNet / ISNet a second time.
    const bool resolution_only_upgrade =
        same_appearance && s->decode.half_size && !options.half_size &&
        std::max(s->width, s->height) >= 1024;
    s->width = d.frame.width;
    s->height = d.frame.height;
    s->metadata = d.probe.metadata;
    s->raw_metadata = std::move(d.frame.raw_metadata);
    s->decode = options;
    s->output_space = output_space_of(opened.at("params"));
    s->decoded_file_revision = std::move(staged.file_revision);
    if (staged.bayer) {
        s->bayer_cfa = staged.bayer->cfa;
        s->bayer_inv_span = staged.bayer->inv_span;
        s->bayer_half_size = staged.bayer->half_size;
        s->bayer_as_shot_wb = staged.bayer->as_shot_wb;
    }
    ++s->source_revision;
    if (!resolution_only_upgrade) {
        ++s->subject_source_revision;
        {
            std::lock_guard<std::mutex> lock(s->subject_source_mutex);
            s->subject_source_key.clear();
            s->subject_source_rgb.clear();
            s->subject_source_width = s->subject_source_height = 0;
        }
        s->retouch_subject_prob.clear();
        s->retouch_subject_rev = UINT64_MAX;
    }
    if (!s->retouch_ops.empty()) {
        const auto existing_ops = s->retouch_ops;
        try { sync_session_retouch_ops(*s, existing_ops); }
        catch (const std::exception& e) {
            log_line(1, std::string("redecode retouch resync skipped: ") + e.what());
        }
    }
    return open_reply(*s, d, opened, open_ms, false, !options.half_size);
}

Json m_close(const Request& q) {
    std::shared_ptr<Session> s;
    {
        std::lock_guard<std::mutex> lock(g.sessions_mutex);
        const std::string id = q.params.at("session").as_string();
        auto it = g.sessions.find(id);
        if (it == g.sessions.end()) throw HostError{"not_found", "no session '" + id + "'"};
        s = it->second;
        g.sessions.erase(it);
    }
    spk_session_release(s->handle);
    s->handle = nullptr;
    return Json::object();
}

Json m_set_params(const Request& q) {
    auto s = find_session(q.params);
    const Json& delta = q.params.at("delta");
    if (!delta.is_object()) throw HostError{"bad_request", "delta must be an object"};
    char* reply = nullptr;
    const spk_status st = spk_set_params(s->handle, delta.dump().c_str(), &reply);
    if (st != SPK_OK) { if (reply) spk_string_free(reply); engine_fail(st, "set_params"); }
    Json out = take_json(reply);
    s->output_space = output_space_of(out.at("params"));
    Json r = Json::object();
    r.set("params", out.at("params"));
    if (out.has("invalidated")) r.set("invalidated", out.at("invalidated"));
    if (out.has("coupler_monotone_scale")) r.set("coupler_scale", out.at("coupler_monotone_scale"));
    return r;
}

Json m_get_params(const Request& q) {
    auto s = find_session(q.params, false);
    char* reply = nullptr;
    const spk_status st = spk_get_params(s->handle, &reply);
    if (st != SPK_OK) engine_fail(st, "get_params");
    Json r = Json::object();
    r.set("params", take_json(reply));
    return r;
}

Json view_timings(const spk::view::Result& v, double total) {
    Json t = Json::object();
    t.set("print", number(v.print_ms)); t.set("post", number(v.post_ms));
    t.set("readback", number(v.readback_ms)); t.set("total", number(total));
    return t;
}

// Local adjustments: a masked grade on the finished pixels. The engine's
// Layer 2 already ran on the GPU inside spk::view::render, so this pass keeps
// the engine ABI, the parameter schema and the macOS behaviour untouched. An
// empty or absent list is an exact bypass (no decode/re-encode round trip).
std::vector<spkhost::LocalLayer> local_layers_or_throw(const Json& params) {
    std::vector<spkhost::LocalLayer> layers;
    const Json& adjustments = params.at("adjustments");
    if (!adjustments.is_object()) return layers;
    std::string error;
    if (!spkhost::parse_local_layers(adjustments, layers, error)) throw HostError{"bad_request", error};
    return layers;
}

bool geometry_is_identity(const Json& g) {
    if (!g.is_object()) return true;
    const Json& crop = g.at("crop");
    if (crop.is_object()) {
        if (std::abs(crop.at("x").as_double(0.0)) > 1e-6) return false;
        if (std::abs(crop.at("y").as_double(0.0)) > 1e-6) return false;
        if (std::abs(crop.at("width").as_double(1.0) - 1.0) > 1e-6) return false;
        if (std::abs(crop.at("height").as_double(1.0) - 1.0) > 1e-6) return false;
    }
    if (std::abs(g.at("angle").as_double(0.0)) > 1e-6) return false;
    const int turns = int(std::llround(g.at("quarterTurns").as_double(0.0)));
    if (((turns % 4) + 4) % 4 != 0) return false;
    if (g.at("flipH").as_bool(false) || g.at("flipV").as_bool(false)) return false;
    return true;
}

struct SubjectFrameLayout {
    Json effective_geometry = Json::object();
    Json view_geometry = Json::object();
    bool has_overscan = false;
    uint32_t overscan_w = 0, overscan_h = 0;
    double gate_x0 = 0.0, gate_y0 = 0.0, gate_x1 = 1.0, gate_y1 = 1.0;
    std::string cache_tag;
};

SubjectFrameLayout resolve_subject_frame_layout(const Session& session, const spk::view::Request& req,
                                                const Json* explicit_source_geom = nullptr) {
    SubjectFrameLayout out;
    out.view_geometry = req.geometry.is_object() ? req.geometry : Json::object();
    const Json src_geom = (!req.no_film && explicit_source_geom && explicit_source_geom->is_object())
        ? *explicit_source_geom
        : (!req.no_film && session.source_geometry.is_object() ? session.source_geometry : Json::object());
    const bool req_id = geometry_is_identity(out.view_geometry);
    const bool src_id = geometry_is_identity(src_geom);
    out.effective_geometry = (req_id && !src_id) ? src_geom : out.view_geometry;

    if (!req.no_film && session.handle && !session.pair_source) {
        char* reply = nullptr;
        if (spk_overscan_geometry(session.handle, &reply) == SPK_OK && reply) {
            Json layout;
            std::string perr;
            const bool parsed = Json::parse(reply, layout, perr);
            spk_string_free(reply);
            if (parsed && layout.is_object() && layout.at("valid").as_bool(false)) {
                const uint32_t cw = uint32_t(std::max(0.0, layout.at("canvas_w").as_double(0.0)));
                const uint32_t ch = uint32_t(std::max(0.0, layout.at("canvas_h").as_double(0.0)));
                const Json& gates = layout.at("gates");
                if (cw > 0 && ch > 0 && gates.is_array() && gates.items().size() == 1) {
                    const Json& gate = gates.items()[0];
                    if (gate.is_array() && gate.items().size() >= 4 && gate.items().size() % 2 == 0) {
                        double x0 = 1.0, y0 = 1.0, x1 = 0.0, y1 = 0.0;
                        for (size_t i = 0; i + 1 < gate.items().size(); i += 2) {
                            const double gx = gate.items()[i].as_double(0.0);
                            const double gy = gate.items()[i + 1].as_double(0.0);
                            x0 = std::min(x0, gx); x1 = std::max(x1, gx);
                            y0 = std::min(y0, gy); y1 = std::max(y1, gy);
                        }
                        if (x0 >= 0.0 && y0 >= 0.0 && x1 <= 1.0 && y1 <= 1.0 && x1 > x0 && y1 > y0 &&
                            (x0 > 1e-4 || y0 > 1e-4 || x1 < 1.0 - 1e-4 || y1 < 1.0 - 1e-4)) {
                            out.has_overscan = true;
                            out.overscan_w = cw;
                            out.overscan_h = ch;
                            out.gate_x0 = x0; out.gate_y0 = y0;
                            out.gate_x1 = x1; out.gate_y1 = y1;
                        }
                    }
                }
            }
        } else if (reply) {
            spk_string_free(reply);
        }
    }

    out.cache_tag = out.view_geometry.dump() + "|" + src_geom.dump();
    if (out.has_overscan) {
        char buf[160];
        std::snprintf(buf, sizeof(buf), "|os:%ux%u:%.6f,%.6f,%.6f,%.6f",
                      out.overscan_w, out.overscan_h, out.gate_x0, out.gate_y0, out.gate_x1, out.gate_y1);
        out.cache_tag += buf;
    }
    return out;
}

// Render-view frames are RGBA (8- or 16-bit) in the target space.
// A subject matte depends on the frame, source/view geometry and film-edge
// overscan layout, not on the local grade being dragged.
std::string subject_mask_cache_key(const Session& session, const SubjectFrameLayout& layout) {
    const std::string model = spkhost::ai::AiRuntime::instance().task_model_path("subject-segmentation");
    return session.id + "|" + std::to_string(session.subject_source_revision) + "|" + model + "|" + layout.cache_tag;
}

// Render a small, display-encoded source view in the same crop/rotation/overscan
// layout as the finished frame.  The semantic model was trained on ordinary sRGB
// pictures; handing it the film print's colour cast loses the subject.  Cached
// per layout so moving a local-grade slider does not re-render the source.
bool ensure_subject_source(Session& session, const spk::view::Request& req, std::string& error,
                           bool* built_new = nullptr, const SubjectFrameLayout* explicit_layout = nullptr) {
    if (built_new) *built_new = false;
    if (session.pair_source || !session.handle) return false;
    const SubjectFrameLayout layout = explicit_layout ? *explicit_layout : resolve_subject_frame_layout(session, req);
    const std::string key = std::to_string(session.subject_source_revision) + "|" + layout.cache_tag;
    {
        std::lock_guard<std::mutex> lock(session.subject_source_mutex);
        if (session.subject_source_key == key && !session.subject_source_rgb.empty())
            return true;
    }
    spk::view::Request source;
    source.tier = "preview";
    source.adjustments = Json::object();
    source.geometry = layout.effective_geometry;
    source.long_edge = 1024;
    source.target_space = "sRGB";
    source.export_intent = false;
    source.rgba16 = false;
    source.output_channels = 4;
    source.no_film = true;
    spk::view::Result view;
    if (!spk::view::render(session.handle, source, view, error)) return false;
    if (view.width == 0 || view.height == 0 || view.pixels.size() != size_t(view.width) * view.height * 4) {
        error = "subject source returned an invalid image";
        return false;
    }
    std::vector<float> rgb;
    uint32_t out_w = view.width;
    uint32_t out_h = view.height;
    if (layout.has_overscan && layout.overscan_w > 0 && layout.overscan_h > 0) {
        // Embed the cropped/rotated sRGB gate into the exact overscan canvas
        // aspect ratio so BiRefNet/ISNet produces a matte aligned to the film
        // edge frame rather than stretched across the sprocket border.
        const double scale = 1024.0 / double(std::max(layout.overscan_w, layout.overscan_h));
        out_w = std::max(1u, uint32_t(std::lround(double(layout.overscan_w) * scale)));
        out_h = std::max(1u, uint32_t(std::lround(double(layout.overscan_h) * scale)));
        rgb.assign(size_t(out_w) * size_t(out_h) * 3u, 0.0f);
        const double gw = std::max(1e-6, layout.gate_x1 - layout.gate_x0);
        const double gh = std::max(1e-6, layout.gate_y1 - layout.gate_y0);
        for (uint32_t y = 0; y < out_h; ++y) {
            const double ny = (double(y) + 0.5) / double(out_h);
            if (ny < layout.gate_y0 || ny > layout.gate_y1) continue;
            const double gy = std::clamp((ny - layout.gate_y0) / gh, 0.0, 1.0);
            const double fy = gy * double(view.height) - 0.5;
            int y0 = int(std::floor(fy));
            double wy = fy - double(y0);
            if (y0 < 0) { y0 = 0; wy = 0.0; }
            const int y1 = std::min<int>(int(view.height) - 1, y0 + 1);
            for (uint32_t x = 0; x < out_w; ++x) {
                const double nx = (double(x) + 0.5) / double(out_w);
                if (nx < layout.gate_x0 || nx > layout.gate_x1) continue;
                const double gx = std::clamp((nx - layout.gate_x0) / gw, 0.0, 1.0);
                const double fx = gx * double(view.width) - 0.5;
                int x0 = int(std::floor(fx));
                double wx = fx - double(x0);
                if (x0 < 0) { x0 = 0; wx = 0.0; }
                const int x1 = std::min<int>(int(view.width) - 1, x0 + 1);
                const uint8_t* p00 = view.pixels.data() + (size_t(y0) * view.width + x0) * 4u;
                const uint8_t* p10 = view.pixels.data() + (size_t(y0) * view.width + x1) * 4u;
                const uint8_t* p01 = view.pixels.data() + (size_t(y1) * view.width + x0) * 4u;
                const uint8_t* p11 = view.pixels.data() + (size_t(y1) * view.width + x1) * 4u;
                const size_t dst = (size_t(y) * out_w + x) * 3u;
                for (int c = 0; c < 3; ++c) {
                    const double top = double(p00[c]) * (1.0 - wx) + double(p10[c]) * wx;
                    const double bot = double(p01[c]) * (1.0 - wx) + double(p11[c]) * wx;
                    rgb[dst + size_t(c)] = float((top * (1.0 - wy) + bot * wy) / 255.0);
                }
            }
        }
    } else {
        rgb.resize(size_t(view.width) * view.height * 3u);
        for (size_t i = 0, n = size_t(view.width) * view.height; i < n; ++i) {
            rgb[i * 3 + 0] = float(view.pixels[i * 4 + 0]) / 255.0f;
            rgb[i * 3 + 1] = float(view.pixels[i * 4 + 1]) / 255.0f;
            rgb[i * 3 + 2] = float(view.pixels[i * 4 + 2]) / 255.0f;
        }
    }
    {
        std::lock_guard<std::mutex> lock(session.subject_source_mutex);
        session.subject_source_key = key;
        session.subject_source_rgb = std::move(rgb);
        session.subject_source_width = out_w;
        session.subject_source_height = out_h;
    }
    if (built_new) *built_new = true;
    return true;
}

void approx_view_dimensions(const Session& session, const SubjectFrameLayout& layout,
                            const spkhost::SubjectSource* subject_source,
                            uint32_t approx_long_edge, uint32_t& out_w, uint32_t& out_h) {
    double w = 0.0, h = 0.0;
    if (subject_source && subject_source->width > 0 && subject_source->height > 0) {
        w = double(subject_source->width);
        h = double(subject_source->height);
    } else if (layout.has_overscan && layout.overscan_w > 0 && layout.overscan_h > 0) {
        w = double(layout.overscan_w);
        h = double(layout.overscan_h);
    } else {
        w = double(session.width);
        h = double(session.height);
        const Json& geometry = layout.effective_geometry;
        if (geometry.is_object() && w > 0 && h > 0) {
            const Json& crop = geometry.at("crop");
            if (crop.is_object()) {
                const double cw = std::clamp(crop.at("width").as_double(1.0), 1e-4, 1.0);
                const double ch = std::clamp(crop.at("height").as_double(1.0), 1e-4, 1.0);
                w *= cw;
                h *= ch;
            }
            const int turns = int(geometry.at("quarterTurns").as_double(0.0));
            if (((turns % 4) + 4) % 2 == 1) std::swap(w, h);
        }
    }
    if (w <= 0 || h <= 0) {
        out_w = out_h = std::max(1u, approx_long_edge);
        return;
    }
    const double scale = double(std::max(1u, approx_long_edge)) / std::max(w, h);
    out_w = std::max(1u, uint32_t(std::lround(w * scale)));
    out_h = std::max(1u, uint32_t(std::lround(h * scale)));
}

spkhost::SubjectSource subject_source_of(Session& session) {
    std::lock_guard<std::mutex> lock(session.subject_source_mutex);
    spkhost::SubjectSource source;
    source.rgb = session.subject_source_rgb.data();
    source.width = session.subject_source_width;
    source.height = session.subject_source_height;
    return source;
}

struct LocalPassTiming {
    double unpack_ms = 0, linear_ms = 0, mask_ms = 0, grade_ms = 0, encode_ms = 0, pack_ms = 0;
};

// Same worker rule as the grade itself, so SPEKTRALAB_LOCAL_THREADS=1 is a
// serial baseline for the whole host pass and not only the per-pixel math.
template <typename Fn>
void parallel_span(size_t n, Fn&& fn) {
    const unsigned workers = n == 0 ? 1u
        : spkhost::local_worker_count(uint32_t(std::min<size_t>(n, 0xffffffffu)), 1);
    if (workers <= 1) {
        fn(size_t(0), n);
        return;
    }
    std::vector<std::thread> pool;
    pool.reserve(workers);
    for (unsigned t = 0; t < workers; ++t) {
        const size_t a = n * t / workers;
        const size_t b = n * (t + 1) / workers;
        if (a >= b) continue;
        pool.emplace_back([&fn, a, b] { fn(a, b); });
    }
    for (std::thread& th : pool) th.join();
}

void note_local_timings(Json& timings, const LocalPassTiming& p) {
    const double local = p.unpack_ms + p.linear_ms + p.mask_ms + p.grade_ms + p.encode_ms + p.pack_ms;
    if (!(local > 0.0)) return;
    timings.set("local_unpack", number(p.unpack_ms));
    timings.set("local_linear", number(p.linear_ms));
    timings.set("local_mask", number(p.mask_ms));
    timings.set("local_grade", number(p.grade_ms));
    timings.set("local_encode", number(p.encode_ms));
    timings.set("local_pack", number(p.pack_ms));
    timings.set("local", number(local));
}

void grade_rgba_pixels(const OutputTransform& t, const std::vector<spkhost::LocalLayer>& layers,
                       uint32_t w, uint32_t h, bool rgba16, std::vector<uint8_t>& payload,
                       const std::string& mask_key, const spkhost::SubjectSource* source,
                       LocalPassTiming* timing = nullptr) {
    const size_t count = size_t(w) * h;
    if (layers.empty()) return;
    auto stamp = Clock::now();
    std::vector<uint16_t> rgba(count * 4);
    if (rgba16) {
        if (payload.size() != count * 8) throw HostError{"internal", "invalid rgba16 frame buffer"};
        parallel_span(count, [&](size_t a, size_t b) {
            for (size_t p = a; p < b; ++p)
                for (int c = 0; c < 4; ++c)
                    rgba[p * 4 + c] = uint16_t(payload[p * 8 + 2 * c] | (payload[p * 8 + 2 * c + 1] << 8));
        });
    } else {
        if (payload.size() != count * 4) throw HostError{"internal", "invalid rgba8 frame buffer"};
        parallel_span(count, [&](size_t a, size_t b) {
            for (size_t i = a * 4; i < b * 4; ++i) rgba[i] = uint16_t(uint16_t(payload[i]) * 257);
        });
    }
    if (timing) timing->unpack_ms = ms_since(stamp);
    stamp = Clock::now();
    std::vector<float> lin;
    t.to_linear(rgba.data(), w, h, w, lin);
    if (timing) timing->linear_ms = ms_since(stamp);
    spkhost::LocalGradeTiming grade;
    spkhost::apply_local_layers(lin.data(), w, h, layers, mask_key, source, &grade);
    if (timing) { timing->mask_ms = grade.mask_ms; timing->grade_ms = grade.grade_ms; }
    stamp = Clock::now();
    if (rgba16) {
        std::vector<uint16_t> out;
        t.encode_rgba16(lin, out);
        if (timing) timing->encode_ms = ms_since(stamp);
        stamp = Clock::now();
        payload.resize(out.size() * 2);
        parallel_span(out.size(), [&](size_t a, size_t b) {
            for (size_t i = a; i < b; ++i) {
                payload[2 * i] = uint8_t(out[i]);
                payload[2 * i + 1] = uint8_t(out[i] >> 8);
            }
        });
        if (timing) timing->pack_ms = ms_since(stamp);
    } else {
        std::vector<uint8_t> out;
        t.encode_rgba8(lin, out);
        if (timing) timing->encode_ms = ms_since(stamp);
        payload = std::move(out);
    }
}

// Export frames are RGB (3 or 6 bytes per pixel) in the target space.
void grade_rgb_pixels(const OutputTransform& t, const std::vector<spkhost::LocalLayer>& layers,
                      uint32_t w, uint32_t h, bool rgba16, std::vector<uint8_t>& pixels,
                      const std::string& mask_key, const spkhost::SubjectSource* source,
                      LocalPassTiming* timing = nullptr) {
    if (layers.empty()) return;
    auto stamp = Clock::now();
    const size_t count = size_t(w) * h;
    std::vector<uint16_t> rgba(count * 4);
    if (rgba16) {
        if (pixels.size() != count * 6) throw HostError{"internal", "invalid rgba16 export buffer"};
        parallel_span(count, [&](size_t a, size_t b) {
            for (size_t p = a; p < b; ++p)
                for (int c = 0; c < 3; ++c)
                    rgba[p * 4 + c] = uint16_t(pixels[p * 6 + 2 * c] | (pixels[p * 6 + 2 * c + 1] << 8));
        });
    } else {
        if (pixels.size() != count * 3) throw HostError{"internal", "invalid rgba8 export buffer"};
        parallel_span(count, [&](size_t a, size_t b) {
            for (size_t p = a; p < b; ++p)
                for (int c = 0; c < 3; ++c) rgba[p * 4 + c] = uint16_t(uint16_t(pixels[p * 3 + c]) * 257);
        });
    }
    parallel_span(count, [&](size_t a, size_t b) {
        for (size_t p = a; p < b; ++p) rgba[p * 4 + 3] = 65535;
    });
    if (timing) timing->unpack_ms = ms_since(stamp);
    stamp = Clock::now();
    std::vector<float> lin;
    t.to_linear(rgba.data(), w, h, w, lin);
    if (timing) timing->linear_ms = ms_since(stamp);
    spkhost::LocalGradeTiming grade;
    spkhost::apply_local_layers(lin.data(), w, h, layers, mask_key, source, &grade);
    if (timing) { timing->mask_ms = grade.mask_ms; timing->grade_ms = grade.grade_ms; }
    stamp = Clock::now();
    if (rgba16) {
        std::vector<uint16_t> out;
        t.encode_rgba16(lin, out);
        if (timing) timing->encode_ms = ms_since(stamp);
        stamp = Clock::now();
        pixels.resize(count * 6);
        parallel_span(count, [&](size_t a, size_t b) {
            for (size_t p = a; p < b; ++p)
                for (int c = 0; c < 3; ++c) {
                    pixels[p * 6 + 2 * c] = uint8_t(out[p * 4 + c]);
                    pixels[p * 6 + 2 * c + 1] = uint8_t(out[p * 4 + c] >> 8);
                }
        });
        if (timing) timing->pack_ms = ms_since(stamp);
    } else {
        std::vector<uint8_t> out;
        t.encode_rgba8(lin, out);
        if (timing) timing->encode_ms = ms_since(stamp);
        stamp = Clock::now();
        pixels.resize(count * 3);
        parallel_span(count, [&](size_t a, size_t b) {
            for (size_t p = a; p < b; ++p)
                for (int c = 0; c < 3; ++c) pixels[p * 3 + c] = out[p * 4 + c];
        });
        if (timing) timing->pack_ms = ms_since(stamp);
    }
}

spk::view::Request view_request(const Json& p, bool exporting,
                                ProcessVersion fallback = ProcessVersion::Encoded) {
    spk::view::Request r;
    r.process_version = request_process_version(p, fallback);
    r.tier = exporting ? "full" : optional_string(p, "tier", "live");
    if (r.tier != "live" && r.tier != "preview" && r.tier != "full")
        throw HostError{"bad_request", "tier must be live, preview or full"};
    if (p.has("adjustments") && !p.at("adjustments").is_object()) throw HostError{"bad_request", "adjustments must be an object"};
    if (p.has("geometry") && !p.at("geometry").is_object()) throw HostError{"bad_request", "geometry must be an object"};
    if (p.has("adjustments")) r.adjustments = p.at("adjustments");
    if (p.has("geometry")) r.geometry = p.at("geometry");
    if (p.has("no_film") && !p.at("no_film").is_bool()) throw HostError{"bad_request", "no_film must be a boolean"};
    r.no_film = p.at("no_film").as_bool(false);
    const int edge = p.at("long_edge").as_int(0);
    if (edge < 0 || edge > 65536) throw HostError{"bad_request", "long_edge must be between 0 and 65536"};
    r.long_edge = uint32_t(edge);
    if (!exporting && p.has("export_intent") && !p.at("export_intent").is_bool())
        throw HostError{"bad_request", "export_intent must be a boolean"};
    const bool soft_proof = !exporting && p.at("export_intent").as_bool(false);
    if (soft_proof) {
        const std::string display_space = engine_space_name(optional_string(p, "display", "srgb"));
        if (display_space != "sRGB" && display_space != "Display P3")
            throw HostError{"bad_request", "unsupported output colour space"};
        r.target_space = engine_space_name(optional_string(p, "color_space", optional_string(p, "display", "srgb")));
        if (r.target_space.empty())
            throw HostError{"bad_request", "unsupported target colour space"};
        r.export_intent = true;
        r.rgba16 = false;
        r.proof_display = display_space;
        // Reuse the same CAM16-UCS gamut compression, target 8-bit quantisation,
        // proof stats, and target->display conversion as render_proof while keeping
        // the live view's requested long_edge sizing.
        r.proof_long_edge = r.long_edge ? r.long_edge : 65535u;
        return r;
    }
    r.target_space = engine_space_name(optional_string(p, exporting ? "color_space" : "display", "srgb"));
    if (r.target_space.empty() || (!exporting && r.target_space != "sRGB" && r.target_space != "Display P3"))
        throw HostError{"bad_request", "unsupported output colour space"};
    r.export_intent = exporting; r.rgba16 = exporting;
    return r;
}

void apply_snapshot(const std::shared_ptr<Session>& s, const Json& p, bool ignore_source_geometry) {
    if (!p.has("params") && (ignore_source_geometry || !p.has("source_geometry"))) return;
    if (p.has("params") && !p.at("params").is_object()) throw HostError{"bad_request", "params must be an object"};
    Json requested = p.has("params") ? p.at("params") : Json::object();
    if (!ignore_source_geometry && p.has("source_geometry")) {
        const Json& g = p.at("source_geometry");
        if (!g.is_object() || (g.has("crop") && !g.at("crop").is_object()))
            throw HostError{"bad_request", "source_geometry must contain a geometry object"};
        const Json& crop = g.at("crop");
        auto coordinate = [&](const Json& obj, const char* key, double fallback) {
            if (!obj.has(key)) return fallback;
            const auto& v = obj.at(key);
            if (!v.is_number() || !std::isfinite(v.as_double()))
                throw HostError{"bad_request", std::string("invalid source_geometry ") + key};
            return v.as_double();
        };
        requested.set("geometry_crop_x", number(coordinate(crop, "x", 0)));
        requested.set("geometry_crop_y", number(coordinate(crop, "y", 0)));
        requested.set("geometry_crop_w", number(coordinate(crop, "width", 1)));
        requested.set("geometry_crop_h", number(coordinate(crop, "height", 1)));
        requested.set("geometry_rotation_deg", number(coordinate(g, "angle", 0)));
        const double turns = coordinate(g, "quarterTurns", 0);
        if (turns != std::trunc(turns) || turns < -1000 || turns > 1000)
            throw HostError{"bad_request", "invalid source_geometry quarterTurns"};
        requested.set("geometry_quarter_turns", number((int(turns) % 4 + 4) % 4));
        for (const auto& pair : {std::pair{"flipH", "geometry_flip_h"}, std::pair{"flipV", "geometry_flip_v"}}) {
            if (g.has(pair.first) && !g.at(pair.first).is_bool())
                throw HostError{"bad_request", std::string("invalid source_geometry ") + pair.first};
            requested.set(pair.second, Json(g.at(pair.first).as_bool()));
        }
        s->source_geometry = g;
    }
    char* reply = nullptr;
    auto st = spk_get_params(s->handle, &reply);
    if (st != SPK_OK) { if (reply) spk_string_free(reply); engine_fail(st, "read frame snapshot"); }
    const Json current = take_json(reply);
    Json delta = Json::object();
    // A frozen full snapshot is common during export. Resending unchanged
    // stock keys would rebuild the film and regenerate stochastic grain.
    // Unknown keys still reach engine validation instead of being discarded.
    for (const auto& kv : requested.fields())
        if (!current.has(kv.first) || current.at(kv.first).dump() != kv.second.dump())
            delta.set(kv.first, kv.second);
    if (delta.fields().empty()) return;
    reply = nullptr;
    st = spk_set_params(s->handle, delta.dump().c_str(), &reply);
    if (st != SPK_OK) { if (reply) spk_string_free(reply); engine_fail(st, "apply frame snapshot"); }
    s->output_space = output_space_of(take_json(reply).at("params"));
}

Json pair_display_info(const Session& s) {
    Json info=s.pair_info;
    char* reply=nullptr;const auto status=spk_overscan_geometry(s.handle,&reply);
    if(status!=SPK_OK){if(reply)spk_string_free(reply);engine_fail(status,"pair gate layout");}
    const auto layout=take_json(reply);
    if(layout.at("valid").as_bool()&&layout.at("gates").items().size()==2) {
        std::vector<Json> rectangles;
        for(const auto& gate:layout.at("gates").items()) {
            double x0=1,y0=1,x1=0,y1=0;
            for(size_t i=0;i+1<gate.items().size();i+=2){const double x=gate.items()[i].as_double(),y=gate.items()[i+1].as_double();x0=std::min(x0,x);y0=std::min(y0,y);x1=std::max(x1,x);y1=std::max(y1,y);}
            Json r=Json::object();r.set("x",number(x0));r.set("y",number(y0));r.set("width",number(x1-x0));r.set("height",number(y1-y0));rectangles.push_back(std::move(r));
        }
        const char* axis=s.pair.at("turned").as_bool()?"y":"x";
        if(rectangles[1].at(axis).as_double()<rectangles[0].at(axis).as_double())std::swap(rectangles[0],rectangles[1]);
        Json gates=Json::array();for(auto& r:rectangles)gates.push(std::move(r));info.set("gates",std::move(gates));
    }
    return info;
}

void log_node_timings(spk_session* session) {
    if (!std::getenv("SPEKTRAFILM_NODE_TIMINGS")) return;
    char* reply = nullptr;
    if (spk_progress(session, nullptr, &reply) == SPK_OK && reply)
        log_line(1, "detailed engine progress: " + std::string(reply));
    if (reply) spk_string_free(reply);
}

struct RetouchSyncSummary {
    size_t applied_count = 0;
    size_t cache_hits = 0;
    double elapsed_ms = 0.0;
    std::string last_backend;
    spk::view::RetouchPatch last_patch;
};

void ensure_retouch_subject_prob(Session& s) {
    if (s.retouch_subject_rev == s.subject_source_revision && !s.retouch_subject_prob.empty()) return;
    spk::view::Request src_req;
    src_req.geometry = Json::object();
    src_req.no_film = true;
    std::string why;
    bool built_new = false;
    if (!ensure_subject_source(s, src_req, why, &built_new)) return;
    if (built_new && g.engine) spk::view::trim_idle_memory(g.engine);
    const auto src = subject_source_of(s);
    if (!src.rgb || src.width == 0 || src.height == 0) return;
    std::vector<float> prob;
    uint32_t pw = 0, ph = 0;
    if (spkhost::predict_subject_probability(src.rgb, src.width, src.height, prob, pw, ph, why, true)) {
        s.retouch_subject_prob = std::move(prob);
        s.retouch_subject_pw = pw;
        s.retouch_subject_ph = ph;
        s.retouch_subject_rev = s.subject_source_revision;
    }
}

uint64_t decode_fingerprint(const spkhost::DecodeOptions& d) {
    uint64_t h = 14695981039346656037ull;
    auto mix = [&](const void* data, size_t n) {
        const auto* b = static_cast<const uint8_t*>(data);
        for (size_t i = 0; i < n; ++i) {
            h ^= b[i];
            h *= 1099511628211ull;
        }
    };
    const uint32_t mode_len = uint32_t(d.raw_mode.size());
    mix(&mode_len, sizeof(mode_len));
    if (mode_len) mix(d.raw_mode.data(), mode_len);
    const uint8_t has_temp = d.temperature_k.has_value() ? 1u : 0u;
    mix(&has_temp, 1);
    if (has_temp) {
        const int64_t k = llround(*d.temperature_k * 100.0);
        mix(&k, sizeof(k));
    }
    const uint8_t has_tint = d.tint.has_value() ? 1u : 0u;
    mix(&has_tint, 1);
    if (has_tint) {
        const int64_t t = llround(*d.tint * 100.0);
        mix(&t, sizeof(t));
    }
    const uint8_t lens = d.lens_correction ? 1u : 0u;
    mix(&lens, 1);
    const uint32_t ov_len = uint32_t(d.input_color_space_override.size());
    mix(&ov_len, sizeof(ov_len));
    if (ov_len) mix(d.input_color_space_override.data(), ov_len);
    return h;
}

void sync_session_retouch_ops(Session& s,
                              const std::vector<spkhost::RetouchOp>& ops,
                              RetouchSyncSummary* summary,
                              const std::string& progress_id) {
    if (s.pair_source || !s.handle) {
        if (!ops.empty()) throw HostError{"bad_request", "retouch is only supported on single-photo sessions"};
        return;
    }
    const auto t0 = Clock::now();
    std::vector<spk::view::RetouchPatch> patches;
    std::string chain_hash;
    size_t cache_hits = 0;
    std::string last_backend;
    spk::view::RetouchPatch last_patch;
    bool gpu_dirty = !s.retouch_ops.empty();

    auto invalidate_subject_caches = [&]() {
        ++s.subject_source_revision;
        {
            std::lock_guard<std::mutex> lock(s.subject_source_mutex);
            s.subject_source_key.clear();
            s.subject_source_rgb.clear();
            s.subject_source_width = s.subject_source_height = 0;
        }
        s.retouch_subject_prob.clear();
        s.retouch_subject_rev = UINT64_MAX;
    };

    std::string error;
    if (ops.empty()) {
        const bool had_ops = !s.retouch_ops.empty();
        if (!spk::view::set_retouch_patches(s.handle, patches, error)) throw HostError{"engine_error", error};
        s.retouch_ops.clear();
        if (had_ops) invalidate_subject_caches();
        if (summary) summary->elapsed_ms = ms_since(t0);
        return;
    }

    auto read_roi = [&](uint32_t x, uint32_t y, uint32_t w, uint32_t h,
                        std::vector<float>& out_rgb, std::string& err) -> bool {
        if (gpu_dirty) {
            if (!spk::view::set_retouch_patches(s.handle, patches, err)) return false;
            gpu_dirty = false;
        }
        return spk::view::read_source_roi(s.handle, x, y, w, h, !patches.empty(), out_rgb, err);
    };
    auto subject_reader = [&](uint32_t rx, uint32_t ry, uint32_t rw, uint32_t rh,
                              std::vector<float>& prob_out) -> bool {
        ensure_retouch_subject_prob(s);
        if (s.retouch_subject_prob.empty() || s.retouch_subject_pw == 0 || s.retouch_subject_ph == 0 ||
            s.width == 0 || s.height == 0) {
            return false;
        }
        prob_out.resize(size_t(rw) * size_t(rh));
        for (uint32_t py = 0; py < rh; ++py) {
            const double ny = (double(ry + py) + 0.5) / double(s.height);
            const uint32_t sy = std::min<uint32_t>(s.retouch_subject_ph - 1,
                uint32_t(std::clamp(ny * double(s.retouch_subject_ph), 0.0, double(s.retouch_subject_ph - 1))));
            for (uint32_t px = 0; px < rw; ++px) {
                const double nx = (double(rx + px) + 0.5) / double(s.width);
                const uint32_t sx = std::min<uint32_t>(s.retouch_subject_pw - 1,
                    uint32_t(std::clamp(nx * double(s.retouch_subject_pw), 0.0, double(s.retouch_subject_pw - 1))));
                prob_out[size_t(py) * rw + px] = s.retouch_subject_prob[size_t(sy) * s.retouch_subject_pw + sx];
            }
        }
        return true;
    };

    const auto& rt = spkhost::ai::AiRuntime::instance();
    const uint64_t decode_fp = decode_fingerprint(s.decode);
    const std::string cache_source = s.decoded_file_revision + "|" + s.path;
    const auto* disk_cache = s.decoded_file_revision.empty() ? nullptr : &g.retouch_cache;
    for (const auto& op : ops) {
        if (!op.enabled) continue;
        check_cancelled();
        const std::string task = op.mode == "smart" ? std::string("inpaint-smart") : std::string("inpaint-fast");
        std::string model_id = rt.task_model_path(task);
        if (op.protect_subject) {
            model_id += "|seg:" + rt.task_model_path("subject-segmentation");
        }
        auto inpainter = [&](const spkhost::RetouchOp& cur, uint32_t w, uint32_t h,
                             const std::vector<float>& srgb_in, const std::vector<uint8_t>& hard_mask,
                             std::vector<float>& srgb_out, std::string& backend_used, std::string& err) -> bool {
            // Reclaim idle Vulkan scratch before DirectML/SD inpainting loads model weights.
            if (g.engine) spk::view::trim_idle_memory(g.engine);
            return spkhost::default_retouch_inpainter(
                cur, w, h, srgb_in, hard_mask, srgb_out, backend_used, err,
                [&](float frac, const std::string& stage) {
                    if (!progress_id.empty()) progress_event(s, progress_id, frac, stage.c_str());
                },
                &g.running_cancelled);
        };
        spkhost::RetouchEvalOutcome outcome;
        if (!spkhost::evaluate_retouch_op(op, cache_source, decode_fp, s.width, s.height,
                                          chain_hash, model_id, disk_cache,
                                          read_roi, inpainter, subject_reader, outcome, error)) {
            check_cancelled();
            throw HostError{"engine_error", error};
        }
        chain_hash = outcome.chain_hash;
        if (outcome.cache_hit) ++cache_hits;
        else gpu_dirty = true;
        last_backend = outcome.backend_used;
        last_patch = outcome.patch;
        patches.push_back(std::move(outcome.patch));
    }

    if (!spk::view::set_retouch_patches(s.handle, patches, error)) {
        throw HostError{"engine_error", error};
    }
    s.retouch_ops = ops;
    invalidate_subject_caches();
    if (summary) {
        summary->applied_count = patches.size();
        summary->cache_hits = cache_hits;
        summary->elapsed_ms = ms_since(t0);
        summary->last_backend = std::move(last_backend);
        summary->last_patch = std::move(last_patch);
    }
}

Json m_retouch_apply(const Request& q) {
    auto s = find_session(q.params);
    if (s->pair_source) throw HostError{"bad_request", "retouch is only supported on single-photo sessions"};
    Running running(s->id, optional_string(q.params, "progress_id"));
    spkhost::RetouchOp op;
    std::string error;
    if (!spkhost::parse_retouch_op(q.params.at("op"), op, error)) throw HostError{"bad_request", error};

    std::vector<spkhost::RetouchOp> ops;
    if (q.params.has("ops")) {
        if (!spkhost::parse_retouch_ops(q.params.at("ops"), ops, error)) throw HostError{"bad_request", error};
    } else {
        ops = s->retouch_ops;
    }
    ops.push_back(op);

    RetouchSyncSummary summary;
    sync_session_retouch_ops(*s, ops, &summary, optional_string(q.params, "progress_id"));

    Json bbox = Json::object();
    bbox.set("x", number(double(summary.last_patch.x)));
    bbox.set("y", number(double(summary.last_patch.y)));
    bbox.set("w", number(double(summary.last_patch.w)));
    bbox.set("h", number(double(summary.last_patch.h)));

    Json r = Json::object();
    r.set("op_id", str(op.id));
    r.set("bbox", std::move(bbox));
    r.set("backend_used", str(summary.last_backend));
    r.set("elapsed_ms", number(summary.elapsed_ms));
    r.set("cache_hit", Json(summary.cache_hits == summary.applied_count && summary.applied_count > 0));
    r.set("applied_count", number(double(summary.applied_count)));
    return r;
}

Json m_retouch_sync(const Request& q) {
    auto s = find_session(q.params);
    if (s->pair_source) throw HostError{"bad_request", "retouch is only supported on single-photo sessions"};
    const std::string progress_id = optional_string(q.params, "progress_id");
    Running running(s->id, progress_id);
    std::vector<spkhost::RetouchOp> ops;
    std::string error;
    if (!spkhost::parse_retouch_ops(q.params.at("ops"), ops, error)) throw HostError{"bad_request", error};

    RetouchSyncSummary summary;
    sync_session_retouch_ops(*s, ops, &summary, progress_id);

    Json r = Json::object();
    r.set("applied_count", number(double(summary.applied_count)));
    r.set("cache_hits", number(double(summary.cache_hits)));
    r.set("elapsed_ms", number(summary.elapsed_ms));
    return r;
}

Json m_render_linear_print(const Request& q, std::vector<uint8_t>& payload,
                           spkhost::ShmSlotGuard& prewritten_shm) {
    const auto s = find_session(q.params);
    auto req = view_request(q.params, false, s->process_version);
    if (req.process_version != ProcessVersion::Linear || req.tier != "live" || req.proof_long_edge || s->pair_source)
        throw HostError{"bad_request", "render_linear_print requires a single-frame PV2 live recipe"};
    req.capture_linear_print = true;
    req.pixel_sink = [](void* ctx, size_t bytes, size_t padded_bytes) {
        return static_cast<spkhost::ShmSlotGuard*>(ctx)->reserve(bytes, padded_bytes);
    };
    req.pixel_sink_ctx = &prewritten_shm;
    Running running(s->id, optional_string(q.params, "progress_id"));
    apply_snapshot(s, q.params, req.no_film);
    check_cancelled();
    spk::view::Result view;
    std::string error;
    if (!spk::view::render(s->handle, req, view, error)) {
        check_cancelled();
        throw HostError{"engine_error", error};
    }
    check_cancelled();
    if (!view.used_pixel_sink) prewritten_shm.abort();
    payload = std::move(view.pixels);

    Json image = Json::object();
    image.set("width", number(view.width));
    image.set("height", number(view.height));
    image.set("source_width", number(view.source_width));
    image.set("source_height", number(view.source_height));
    image.set("row_bytes", number(double(view.width) * 3 * sizeof(float)));
    image.set("format", str("rgb32f"));
    image.set("color_space", str("ProPhoto RGB"));
    image.set("linear", Json(true));
    Json result = Json::object();
    result.set("image", std::move(image));
    result.set("print_cached", Json(view.print_cached));
    result.set("process_version", number(int(req.process_version)));
    result.set("generation", q.params.at("generation"));
    return result;
}

struct PreparedViewLocal {
    SubjectFrameLayout layout;
    spkhost::SubjectSource source;
    bool gpu = false;
};

PreparedViewLocal prepare_view_local(const std::shared_ptr<Session>& s, const Json& params,
                                     const std::vector<spkhost::LocalLayer>& local_layers,
                                     spk::view::Request& req, LocalPassTiming& timing) {
    const Json* explicit_src_geom = params.has("source_geometry") ? &params.at("source_geometry") : nullptr;
    const SubjectFrameLayout subject_layout = resolve_subject_frame_layout(*s, req, explicit_src_geom);
    spkhost::SubjectSource subject_source;
    if (local_layers.empty()) return {subject_layout, subject_source, false};
    bool want_subject_source = false;
    bool fresh_subject_source = false;
    for (const auto& layer : local_layers) if (layer.kind == 2) want_subject_source = true;
    if (want_subject_source) {
        std::string source_error;
        if (ensure_subject_source(*s, req, source_error, &fresh_subject_source, &subject_layout))
            subject_source = subject_source_of(*s);
        // Reclaim idle Vulkan scratch before cold DirectML segmentation loads
        // large model weights (~2.5 GB for BiRefNet) on 8 GB GPUs.
        if (fresh_subject_source && g.engine) spk::view::trim_idle_memory(g.engine);
    }
    uint32_t approx_w = 0, approx_h = 0;
    approx_view_dimensions(*s, subject_layout, subject_source.rgb ? &subject_source : nullptr,
                           req.long_edge ? req.long_edge : 2048u, approx_w, approx_h);
    const bool gpu_local = spkhost::prepare_gpu_local_layers(
        local_layers, approx_w, approx_h, subject_mask_cache_key(*s, subject_layout),
        subject_source.rgb ? &subject_source : nullptr, req.local_layers, &timing.mask_ms, req.process_version);
    if (!gpu_local && req.process_version == ProcessVersion::Linear)
        throw HostError{"engine_error", "could not prepare local masks for process_version 2"};
    return {subject_layout, subject_source, gpu_local};
}

Json m_prepare_linear_view(const Request& q, std::vector<uint8_t>& payload) {
    const auto s = find_session(q.params);
    auto req = view_request(q.params, false, s->process_version);
    if (req.process_version != ProcessVersion::Linear || req.tier != "live" || req.proof_long_edge || s->pair_source)
        throw HostError{"bad_request", "prepare_linear_view requires a single-frame PV2 live recipe"};
    const int width = q.params.at("print_width").as_int(0), height = q.params.at("print_height").as_int(0);
    constexpr size_t binding_limit = 128u * 1024u * 1024u;
    if (width <= 0 || height <= 0 || uint64_t(width) * height > binding_limit / (3 * sizeof(float)))
        throw HostError{"bad_request", "invalid linear print size"};

    spk::view::GeometryPlan geometry;
    try {
        geometry = spk::view::prepare_geometry(uint32_t(width), uint32_t(height), req);
    } catch (const std::exception& error) {
        throw HostError{"bad_request", error.what()};
    }
    const auto local_layers = local_layers_or_throw(q.params);
    Running running(s->id, optional_string(q.params, "progress_id"));
    apply_snapshot(s, q.params, req.no_film);
    LocalPassTiming timing;
    prepare_view_local(s, q.params, local_layers, req, timing);
    check_cancelled();
    const auto packed = spk::view::pack_local_layers(req.local_layers);
    const size_t layer_bytes = packed.layers.size() * sizeof(float);
    const size_t mask_bytes = packed.masks.size() * sizeof(float);
    if (mask_bytes > binding_limit) throw HostError{"bad_request", "viewport masks exceed the WebGPU binding limit"};

    char* text = nullptr;
    const float* cmax = nullptr;
    uint32_t cmax_count = 0;
    const auto status = spk_output_transform(g.engine, "ProPhoto RGB", req.target_space.c_str(), nullptr,
                                             &text, &cmax, &cmax_count);
    if (status != SPK_OK) {
        if (text) spk_string_free(text);
        engine_fail(status, "prepare linear viewport display transform");
    }
    const Json transform = take_json(text);
    if (!cmax || !cmax_count || transform.at("target_cctf_mode").as_int() != 0)
        throw HostError{"engine_error", "missing SDR viewport output transform"};
    const size_t cmax_bytes = cmax_count * sizeof(float);
    const bool has_layers = !packed.layers.empty();
    payload.resize(cmax_bytes + layer_bytes + (has_layers ? mask_bytes : 0));
    std::memcpy(payload.data(), cmax, cmax_bytes);
    if (has_layers) {
        std::memcpy(payload.data() + cmax_bytes, packed.layers.data(), layer_bytes);
        std::memcpy(payload.data() + cmax_bytes + layer_bytes, packed.masks.data(), mask_bytes);
    }

    Json steps = Json::array();
    for (const auto& step : geometry.steps) {
        Json obj = Json::object(), parameters = Json::array();
        for (const auto value : step.parameters) parameters.push(number(value));
        obj.set("width", number(step.width));
        obj.set("height", number(step.height));
        obj.set("turns", number(step.turns));
        obj.set("flips", number(step.flips));
        obj.set("parameters", std::move(parameters));
        steps.push(std::move(obj));
    }
    Json result = Json::object();
    result.set("generation", q.params.at("generation"));
    result.set("width", number(geometry.width));
    result.set("height", number(geometry.height));
    result.set("geometry", std::move(steps));
    result.set("transform", transform);
    result.set("cmax_bytes", number(double(cmax_bytes)));
    result.set("layer_count", number(double(req.local_layers.size())));
    result.set("layer_bytes", number(double(layer_bytes)));
    result.set("mask_bytes", number(has_layers ? double(mask_bytes) : 0.0));
    return result;
}

Json m_render_view(const Request& q, std::vector<uint8_t>& payload,
                   spkhost::ShmSlotGuard* prewritten_shm = nullptr) {
    const auto started = Clock::now();
    auto s = find_session(q.params);
    auto req = view_request(q.params, false, s->process_version);
    const std::string requested_format = optional_string(q.params, "format", "rgba8");
    if (requested_format != "rgba8" && requested_format != "rgba16") throw HostError{"bad_request", "view format must be rgba8 or rgba16"};
    // Live soft-proofing runs the 8-bit proof quantisation & display transform,
    // which always produces RGBA8 in `req.proof_display`.
    const std::string format = req.proof_long_edge ? "rgba8" : requested_format;
    req.rgba16 = format == "rgba16";
    const std::vector<spkhost::LocalLayer> local_layers = local_layers_or_throw(q.params);
    if (req.no_film && (s->pair_source || q.params.has("pair") || q.params.at("params").at("overscan_pair").as_bool()))
        throw HostError{"bad_request", "no_film is unavailable for a half-frame pair"};
    if (s->pair_source) {
        const auto& recipe = q.params.has("pair") ? q.params.at("pair") : s->pair;
        if (q.params.has("pair") && PairSource::signature(recipe, q.params.at("params"),s->pair) != s->pair_signature)
            throw HostError{"bad_request", "update_pair must install the requested pair source before rendering"};
        req.pair = pair_view_recipe(*s, &recipe);
    }
    Running running(s->id, optional_string(q.params, "progress_id"));
    apply_snapshot(s, q.params, req.no_film);
    LocalPassTiming local;
    const auto [subject_layout, subject_source, gpu_local] = prepare_view_local(s, q.params, local_layers, req, local);
    // Check cancellation after subject segmentation so a cancel that arrived
    // during BiRefNet/ISNet aborts immediately before starting Vulkan render.
    check_cancelled();
    if (prewritten_shm && (local_layers.empty() || gpu_local)) {
        req.pixel_sink = [](void* ctx, size_t bytes, size_t padded_bytes) -> uint8_t* {
            return static_cast<spkhost::ShmSlotGuard*>(ctx)->reserve(bytes, padded_bytes);
        };
        req.pixel_sink_ctx = prewritten_shm;
    }
    spk::view::Result v;
    std::string error;
    if (!spk::view::render(s->handle, req, v, error)) {
        check_cancelled(); throw HostError{"engine_error", error};
    }
    log_node_timings(s->handle);
    check_cancelled();
    if (!v.used_pixel_sink && prewritten_shm) prewritten_shm->abort();
    Json img = Json::object();
    img.set("width", number(v.width)); img.set("height", number(v.height));
    img.set("source_width", number(v.source_width)); img.set("source_height", number(v.source_height));
    const std::string output_space = req.proof_long_edge ? req.proof_display : req.target_space;
    img.set("row_bytes", number(double(v.width) * (req.rgba16 ? 8 : 4))); img.set("format", str(format));
    img.set("color_space", str(output_space)); img.set("processed", Json(true));
    img.set("geometry", req.geometry);
    Json r = Json::object(); r.set("image", std::move(img));
    r.set("tier", str(req.tier)); r.set("print_cached", Json(v.print_cached));
    r.set("process_version", number(int(req.process_version)));
    r.set("generation", q.params.at("generation"));
    if (req.proof_long_edge) {
        const double total_px = std::max(1.0, double(v.file_width) * double(v.file_height));
        Json proof_stats = Json::object();
        proof_stats.set("pixels", number(double(v.file_width) * double(v.file_height)));
        proof_stats.set("moved_fraction", number(double(v.moved_pixels) / total_px));
        proof_stats.set("clipped_fraction", number(double(v.clipped_pixels) / total_px));
        proof_stats.set("outside_fraction", number(double(v.outside_pixels) / total_px));
        r.set("proof_stats", std::move(proof_stats));
        r.set("proof_color_space", str(req.target_space));
    }
    if (s->pair_source) r.set("pair_info", pair_display_info(*s));
    const double render_ms = ms_since(started);
    payload = std::move(v.pixels);
    if (!local_layers.empty()) {
        if (gpu_local) {
            local.grade_ms = v.local_ms;
        } else {
            grade_rgba_pixels(transform(output_space, output_space), local_layers, v.width, v.height,
                              req.rgba16, payload, subject_mask_cache_key(*s, subject_layout),
                              subject_source.rgb ? &subject_source : nullptr, &local);
        }
    }
    Json timings = view_timings(v, ms_since(started));
    timings.set("render", number(render_ms));
    const auto trace_id = optional_string(q.params, "trace_id", "");
    if (!trace_id.empty() && trace_id.size() <= 64) {
        r.set("trace_id", str(trace_id));
        Json stages = Json::object();
        stages.set("film", number(v.film_ms));
        stages.set("print", number(v.print_stage_ms));
        stages.set("view", number(v.view_ms));
        stages.set("pack", number(v.pack_ms));
        stages.set("readback", number(v.readback_ms));
        r.set("trace_stages_ms", std::move(stages));
    }
    note_local_timings(timings, local);
    r.set("timings_ms", std::move(timings));
    return r;
}

Json m_render_source(const Request& q, std::vector<uint8_t>& payload) {
    auto s = find_session(q.params);
    const auto req = view_request(q.params, false);
    spk::view::Result v;
    std::string error;
    if (!spk::view::render_source(s->handle, req.long_edge, req.target_space, v, error))
        throw HostError{"engine_error", error};
    Json image = Json::object();
    image.set("width", number(v.width)); image.set("height", number(v.height));
    image.set("row_bytes", number(double(v.width) * 4)); image.set("format", str("rgba8"));
    image.set("color_space", str(req.target_space));
    Json r = Json::object(); r.set("image", std::move(image));
    r.set("generation", q.params.at("generation"));
    r.set("source", str("decoded"));
    payload = std::move(v.pixels); return r;
}

Json m_pick_neutral(const Request& q) {
    auto s = find_session(q.params);
    const Json& x = q.params.at("x"); const Json& y = q.params.at("y");
    if (!x.is_number() || !y.is_number()) throw HostError{"bad_request", "x and y must be normalized source coordinates"};
    const auto* raw=&s->raw_metadata;
    double gain=1;
    if (s->pair_source) {
        const auto side=optional_string(q.params,"side");
        if(side!="left"&&side!="right")throw HostError{"bad_request","pair neutral picking requires left or right side"};
        const size_t i=side=="left"?0:1;
        raw=&s->pair_raw_metadata[i];gain=s->pair_gains[i];
        const auto& gate=s->pair_info.at("gates").items().at(i);
        // The GPU samples a 5x5 source patch. Keep the entire patch in this
        // hole, away from the black film gap and the neighbouring exposure.
        const double px=std::floor(x.as_double()*s->width),py=std::floor(y.as_double()*s->height);
        const double gx=std::round(gate.at("x").as_double()*s->width),gy=std::round(gate.at("y").as_double()*s->height);
        const double gw=std::round(gate.at("width").as_double()*s->width),gh=std::round(gate.at("height").as_double()*s->height);
        if(!std::isfinite(px)||!std::isfinite(py)||px-2<gx||py-2<gy||px+2>=gx+gw||py+2>=gy+gh)
            throw HostError{"bad_request","neutral pick must lie inside the selected pair hole, away from its edge"};
    }
    if (!*raw) throw HostError{"unsupported", "neutral picking requires a RAW source"};
    spk::view::SourceSample sample; std::string error;
    if (!spk::view::sample_source(s->handle, x.as_double(), y.as_double(), sample, error))
        throw HostError{"bad_request", error};
    for(unsigned c=0;c<3;++c){sample.mean[c]/=gain;sample.minimum[c]/=gain;sample.maximum[c]/=gain;}
    if (!(*raw)->headroom_enabled)
        for (unsigned c = 0; c < 3; ++c)
            if (sample.minimum[c] <= .0001 || sample.maximum[c] >= .999)
                throw HostError{"bad_request", "neutral pick: choose an unclipped patch away from deep shadows"};
    double temperature = 0, tint = 0;
    if (!neutral_temperature_tint(**raw, sample.mean, temperature, tint, error))
        throw HostError{"bad_request", error};
    Json r = Json::object(); r.set("temperature_k", number(temperature)); r.set("tint", number(tint));
    return r;
}

Json m_solve(const Request& q) {
    auto s = find_session(q.params);
    std::string target = optional_string(q.params, "target", "both");
    if (s->pair_source) {
        // The pair source already contains each hole's own meter/exposure.
        // Never meter the gap and feed a second global exposure back to it.
        if (target == "exposure") {
            Json result=Json::object();result.set("solved_params",Json::object());result.set("pair_info",s->pair_info);return result;
        }
        if (target == "both") target="filter_pack";
    }
    char* reply = nullptr;
    const spk_status st = spk_solve(s->handle, target.c_str(), &reply);
    if (st != SPK_OK) engine_fail(st, "solve");
    return take_json(reply);
}

std::string tier_of(const Json& params, const char* fallback) {
    const std::string tier = optional_string(params, "tier", fallback);
    if (tier != "live" && tier != "preview" && tier != "full") throw HostError{"bad_request", "tier must be live, preview or full"};
    return tier;
}

Json m_render(const Request& q, std::vector<uint8_t>& payload) {
    auto s = find_session(q.params);
    const std::string tier = tier_of(q.params, "preview");
    const bool want_reprint = q.params.at("reprint").as_bool(false);
    const std::string progress_id = optional_string(q.params, "progress_id");
    Running running(s->id, progress_id);
    progress_event(*s, progress_id, 0.0, "render");
    const auto t0 = Clock::now();
    Result result;
    bool reprinted = false;
    spk_status st = SPK_ERR_USER;
    if (want_reprint) {
        st = spk_reprint(s->handle, tier.c_str(), &result.r);
        reprinted = st == SPK_OK;
        if (st == SPK_ERR_CANCELLED) engine_fail(st, "reprint");
    }
    if (!reprinted) {
        result.r = spk_result{};
        st = spk_render(s->handle, tier.c_str(), &result.r);
        if (st != SPK_OK) engine_fail(st, "render");
    }
    const double render_ms = ms_since(t0);
    progress_event(*s, progress_id, 0.9, "transform");
    const auto t1 = Clock::now();
    Json image;
    package_pixels(result.r, s->output_space, q.params, image, payload);
    Json r = Json::object();
    r.set("image", std::move(image));
    r.set("tier", str(tier));
    r.set("reprinted", Json(reprinted));
    r.set("negative_was_cached", Json(result.r.negative_was_cached != 0));
    r.set("engine_progress_id", str(result.r.progress_id));
    Json timings = Json::object();
    timings.set("engine", number(result.r.elapsed_ms));
    timings.set("render", number(render_ms));
    timings.set("transform", number(ms_since(t1)));
    r.set("timings_ms", std::move(timings));
    progress_event(*s, progress_id, 1.0, "done");
    return r;
}

Json m_scene_latitude(const Request& q) {
    auto s = find_session(q.params);
    apply_snapshot(s, q.params);
    const Json& request = q.params.at("request");
    const std::string text = request.is_object() ? request.dump() : std::string();
    char* reply = nullptr;
    const spk_status st = spk_scene_latitude(s->handle, text.empty() ? nullptr : text.c_str(), &reply);
    if (st != SPK_OK) engine_fail(st, "scene_latitude");
    return take_json(reply);
}

Json m_overscan_geometry(const Request& q) {
    auto s = find_session(q.params, false);
    char* reply = nullptr;
    const spk_status st = spk_overscan_geometry(s->handle, &reply);
    if (st != SPK_OK) engine_fail(st, "overscan_geometry");
    return take_json(reply);
}

std::string lut_output_space(const std::string& stock) {
    Json catalog = parse_json(spk_print_lut_catalog(g.engine));
    const Json& entry = catalog.at(stock);
    if (!entry.is_object()) throw HostError{"not_found", "no print LUT for '" + stock + "'"};
    const std::string space = entry.at("output_color_space").as_string();
    return space.empty() ? "Display P3" : space;
}

Json m_preview_stock_lut(const Request& q, std::vector<uint8_t>& payload) {
    auto s = find_session(q.params);
    const std::string stock = require_string(q.params, "print_stock");
    const std::string tier = tier_of(q.params, "preview");
    const std::string space = lut_output_space(stock);
    Result result;
    char* reply = nullptr;
    const spk_status st = spk_preview_stock_lut(s->handle, stock.c_str(), tier.c_str(), &result.r, &reply);
    if (st != SPK_OK) { if (reply) spk_string_free(reply); engine_fail(st, "preview_stock_lut"); }
    Json info = take_json(reply);
    Json image;
    package_pixels(result.r, space, q.params, image, payload);
    Json r = Json::object();
    r.set("image", std::move(image));
    r.set("lut", std::move(info));
    return r;
}

Json m_progress(const Request& q) {
    auto s = find_session(q.params, false);
    const std::string id = optional_string(q.params, "engine_progress_id");
    char* reply = nullptr;
    const spk_status st = spk_progress(s->handle, id.empty() ? nullptr : id.c_str(), &reply);
    if (st != SPK_OK) engine_fail(st, "progress");
    return take_json(reply);
}

// --- export ---------------------------------------------------------------------

struct Encoded {
    std::vector<uint8_t> bytes;
};

// Linear target RGB -> file bytes in `format`.
void encode_file(const OutputTransform& t, std::vector<float>& lin, uint32_t w, uint32_t h,
                 const std::string& format, int quality, const std::vector<uint8_t>& icc, std::vector<uint8_t>& out,
                 const Exif* exif) {
    std::string error;
    if (format == "tiff16") {
        std::vector<uint16_t> rgba;
        t.encode_rgba16(lin, rgba);
        std::vector<uint16_t> rgb(size_t(w) * h * 3);
        for (size_t p = 0; p < size_t(w) * h; ++p) for (int c = 0; c < 3; ++c) rgb[p * 3 + c] = rgba[p * 4 + c];
        if (!encode_tiff(rgb.data(), w, h, 16, icc, out, error, exif)) throw HostError{"io_error", error};
        return;
    }
    std::vector<uint8_t> rgba;
    t.encode_rgba8(lin, rgba);
    std::vector<uint8_t> rgb(size_t(w) * h * 3);
    for (size_t p = 0; p < size_t(w) * h; ++p) for (int c = 0; c < 3; ++c) rgb[p * 3 + c] = rgba[p * 4 + c];
    bool ok = false;
    if (format == "tiff8") ok = encode_tiff(rgb.data(), w, h, 8, icc, out, error, exif);
    else if (format == "png") ok = encode_png8(rgb.data(), w, h, icc, out, error, exif);
    else if (format == "jpeg") ok = encode_jpeg(rgb.data(), w, h, quality, icc, out, error, exif);
    else throw HostError{"bad_request", "format must be tiff16, tiff8, jpeg or png"};
    if (!ok) throw HostError{"io_error", error};
}

void check_format(const std::string& format) {
    const auto& formats = spk::param_schema::outputFormat;
    if (std::find(formats.begin(), formats.end(), format) == formats.end())
        throw HostError{"bad_request", "format must be tiff16, tiff8, jpeg or png"};
}

void shrink_to(std::vector<float>& lin, uint32_t& w, uint32_t& h, uint32_t long_edge) {
    const uint32_t l = std::max(w, h);
    if (!long_edge || l <= long_edge) return;
    const double scale = double(long_edge) / l;
    const uint32_t dw = std::max(1u, uint32_t(std::lround(w * scale)));
    const uint32_t dh = std::max(1u, uint32_t(std::lround(h * scale)));
    std::vector<float> out;
    resize_area(lin.data(), w, h, 3, dw, dh, out);
    lin.swap(out);
    w = dw; h = dh;
}

Json written(const fs::path& path, uint32_t w, uint32_t h, size_t bytes, const std::string& space) {
    Json r = Json::object();
    r.set("path", str(path_utf8(path)));
    r.set("width", number(w));
    r.set("height", number(h));
    r.set("bytes", number(double(bytes)));
    if (!space.empty()) r.set("color_space", str(space));
    return r;
}

struct ExportPrepared {
    fs::path path;
    std::string format;
    bool cineon = false;
    TiffOptions tiff_options;
    spkhost::InstantFrameFamily instant_frame;
    bool instant_frame_active = false;
    spkhost::InstantPaperStyle instant_paper;
    std::string instant_caption;
    double instant_development = 1.0;
    double instant_gloss = 0.0;
    spkhost::WatermarkSpec watermark;
    const char* watermark_font = nullptr;
    bool watermark_active = false;
    spk::view::Request req;
    std::vector<spkhost::LocalLayer> local_layers;
    bool overwrite = false;
    int quality = 92;
    bool has_generation = false;
    Json generation;
    std::string progress;
    std::string source_path;
};

struct ExportRendered {
    uint32_t id = 0;
    std::string method;
    std::chrono::steady_clock::time_point started;
    ExportPrepared prep;
    std::string session_id;
    bool private_session = false;
    Json open_timings;
    Metadata metadata;
    spk::view::Result v;
    bool gpu_local = false;
    LocalPassTiming pre_local;
    OutputTransform local_transform;
    std::string mask_key;
    std::vector<float> subject_source_rgb;
    uint32_t subject_source_w = 0;
    uint32_t subject_source_h = 0;
};

ExportPrepared parse_export_request(const Request& q, bool has_proof, bool cineon) {
    ExportPrepared prep;
    if (!q.payload.empty()) throw HostError{"bad_request", "export_frame accepts no image payload"};
    prep.path = has_proof ? fs::path{} : utf8_path(require_string(q.params, "path"));
    prep.format = optional_string(q.params, "format", "tiff16");
    prep.cineon = cineon || (has_proof && prep.format == "di");
    if (!prep.cineon) check_format(prep.format);
    const auto compression = optional_string(q.params, "tiff_compression", "none");
    if (compression != "none" && compression != "lzw" && compression != "deflate")
        throw HostError{"bad_request", "tiff_compression must be none, lzw or deflate"};
    if (!q.params.at("embed_preview").is_null() && !q.params.at("embed_preview").is_bool())
        throw HostError{"bad_request", "embed_preview must be a boolean"};
    prep.tiff_options = TiffOptions{compression == "lzw", q.params.at("embed_preview").as_bool(false), compression == "deflate"};
    if (!prep.cineon && prep.format != "tiff8" && prep.format != "tiff16" &&
        (prep.tiff_options.lzw || prep.tiff_options.deflate || prep.tiff_options.embed_preview))
        throw HostError{"bad_request", "TIFF options require a TIFF format"};
    prep.instant_paper.auto_paper = true;
    {
        const Json& spec = q.params.at("instant_frame");
        if (!spec.is_null()) {
            if (!spec.is_object()) throw HostError{"bad_request", "instant_frame must be an object"};
            if (!spkhost::instant_frame_family(require_string(spec, "family"), prep.instant_frame))
                throw HostError{"bad_request", "unknown instant_frame family"};
            const Json& paper = spec.at("paper");
            if (!paper.is_null()) {
                if (!paper.is_string()) throw HostError{"bad_request", "instant_frame.paper must be a string"};
                if (!spkhost::instant_paper_style(paper.as_string(), prep.instant_paper))
                    throw HostError{"bad_request", "unknown instant_frame paper"};
            }
            const Json& custom = spec.at("paper_style");
            if (!custom.is_null()) {
                if (!custom.is_object()) throw HostError{"bad_request", "instant_frame.paper_style must be an object"};
                const auto colour = [&](const char* key, uint8_t out[3]) {
                    const Json& a = custom.at(key);
                    if (!a.is_array() || a.items().size() != 3)
                        throw HostError{"bad_request", std::string("instant_frame.paper_style.") + key + " must be three numbers"};
                    const auto items = a.items();
                    for (int c = 0; c < 3; ++c) {
                        const Json& n = items.at(size_t(c));
                        if (!n.is_number()) throw HostError{"bad_request", "instant_frame.paper_style colours must be numbers"};
                        out[c] = static_cast<uint8_t>(std::clamp(n.as_double(), 0.0, 255.0));
                    }
                };
                colour("base", prep.instant_paper.base);
                colour("accent", prep.instant_paper.accent);
                colour("ink", prep.instant_paper.ink);
                const std::string pattern = require_string(custom, "pattern");
                static const char* const kPatterns[] = {"solid", "gradient", "stripes", "rainbow", "dots", "checker", "pinstripe"};
                bool known = false;
                for (size_t i = 0; i < sizeof(kPatterns) / sizeof(kPatterns[0]); ++i) {
                    if (pattern == kPatterns[i]) {
                        prep.instant_paper.pattern = static_cast<spkhost::InstantPaperPattern>(i);
                        known = true;
                        break;
                    }
                }
                if (!known) throw HostError{"bad_request", "instant_frame.paper_style.pattern is unknown"};
                const Json& frequency = custom.at("frequency");
                const Json& duty = custom.at("duty");
                if (!frequency.is_null()) {
                    if (!frequency.is_number()) throw HostError{"bad_request", "instant_frame.paper_style.frequency must be a number"};
                    prep.instant_paper.frequency = frequency.as_double();
                }
                if (!duty.is_null()) {
                    if (!duty.is_number()) throw HostError{"bad_request", "instant_frame.paper_style.duty must be a number"};
                    prep.instant_paper.duty = duty.as_double();
                }
                prep.instant_paper.auto_paper = false;
            }
            const Json& caption = spec.at("caption");
            if (!caption.is_null()) {
                if (!caption.is_string()) throw HostError{"bad_request", "instant_frame.caption must be a string"};
                prep.instant_caption = caption.as_string();
                if (prep.instant_caption.size() > 200)
                    throw HostError{"bad_request", "instant_frame.caption is too long"};
            }
            const Json& development = spec.at("development");
            if (!development.is_null()) {
                if (!development.is_number() || development.as_double() < 0 || development.as_double() > 1)
                    throw HostError{"bad_request", "instant_frame.development must be a number in 0..1"};
                prep.instant_development = development.as_double();
            }
            const Json& gloss = spec.at("gloss");
            if (!gloss.is_null()) {
                if (!gloss.is_number() || gloss.as_double() < 0 || gloss.as_double() > 1)
                    throw HostError{"bad_request", "instant_frame.gloss must be a number in 0..1"};
                prep.instant_gloss = gloss.as_double();
            }
            prep.instant_frame_active = true;
        }
    }
    if (prep.cineon && prep.instant_frame_active)
        throw HostError{"bad_request", "instant_frame cannot be written into a Digital Intermediate"};
    prep.watermark_font = spkhost::watermark_font_file("sans");
    {
        const Json& spec = q.params.at("watermark");
        if (!spec.is_null()) {
            if (!spec.is_object()) throw HostError{"bad_request", "watermark must be an object"};
            if (!spec.at("text").is_string()) throw HostError{"bad_request", "watermark.text must be a string"};
            prep.watermark.text = spec.at("text").as_string();
            if (prep.watermark.text.empty() || prep.watermark.text.size() > 800)
                throw HostError{"bad_request", "watermark.text must be nonempty UTF-8 (up to 200 characters)"};
            if (spec.has("font")) {
                if (!spec.at("font").is_string()) throw HostError{"bad_request", "watermark.font must be a string"};
                prep.watermark_font = spkhost::watermark_font_file(spec.at("font").as_string());
                if (!prep.watermark_font) throw HostError{"bad_request", "unknown watermark.font"};
            }
            if (spec.has("position")) {
                if (!spec.at("position").is_string()) throw HostError{"bad_request", "watermark.position must be a string"};
                prep.watermark.position = spec.at("position").as_string();
                if (prep.watermark.position != "bottom-right" && prep.watermark.position != "bottom-left" &&
                    prep.watermark.position != "top-right" && prep.watermark.position != "top-left" &&
                    prep.watermark.position != "center")
                    throw HostError{"bad_request", "unknown watermark.position"};
            }
            if (!spec.at("opacity").is_null()) {
                if (!spec.at("opacity").is_number()) throw HostError{"bad_request", "watermark.opacity must be a number"};
                prep.watermark.opacity = spec.at("opacity").as_double();
                if (prep.watermark.opacity < 0.05 || prep.watermark.opacity > 1.0)
                    throw HostError{"bad_request", "watermark.opacity must be 0.05..1"};
            }
            if (!spec.at("size").is_null()) {
                if (!spec.at("size").is_number()) throw HostError{"bad_request", "watermark.size must be a number"};
                prep.watermark.size = spec.at("size").as_double();
                if (prep.watermark.size < 0.01 || prep.watermark.size > 0.20)
                    throw HostError{"bad_request", "watermark.size must be 0.01..0.20"};
            }
            prep.watermark_active = true;
        }
    }
    if (prep.cineon && prep.watermark_active)
        throw HostError{"bad_request", "watermark cannot be written into a Digital Intermediate"};
    Json view_params = q.params;
    if (prep.cineon) { view_params.set("color_space", str("prophoto")); view_params.set("long_edge", number(0)); }
    prep.req = view_request(view_params, true);
    prep.req.cineon = prep.cineon;
    if (prep.cineon && prep.req.no_film) throw HostError{"bad_request", "no_film cannot write a Digital Intermediate"};
    if (prep.req.no_film && (q.params.has("pair") || q.params.at("params").at("overscan_pair").as_bool()))
        throw HostError{"bad_request", "no_film is unavailable for a half-frame pair"};
    prep.req.output_channels = 3;
    prep.req.rgba16 = prep.cineon || prep.format == "tiff16";
    prep.local_layers = local_layers_or_throw(q.params);
    if (prep.cineon && !prep.local_layers.empty())
        throw HostError{"bad_request", "local adjustments are unavailable for a Digital Intermediate export"};
    if (has_proof) {
        const auto& edge = q.params.at("proof_long_edge");
        if (!edge.is_number() || edge.as_double() < 1 || edge.as_double() > 4096 || edge.as_double() != edge.as_int())
            throw HostError{"bad_request", "proof_long_edge must be an integer between 1 and 4096"};
        prep.req.proof_long_edge = uint32_t(edge.as_int());
        prep.req.proof_display = engine_space_name(optional_string(q.params, "display", "srgb"));
        if (prep.req.proof_display != "sRGB" && prep.req.proof_display != "Display P3")
            throw HostError{"bad_request", "proof display must be srgb or display-p3"};
    }
    prep.overwrite = q.params.at("overwrite").as_bool(false);
    prep.quality = q.params.at("quality").as_int(92);
    if (q.params.has("generation")) {
        prep.has_generation = true;
        prep.generation = q.params.at("generation");
    }
    std::error_code ec;
    if (!has_proof && !prep.overwrite && fs::exists(prep.path, ec))
        throw HostError{"destination_exists", "destination exists: " + path_utf8(prep.path)};
    prep.progress = optional_string(q.params, "progress_id");
    return prep;
}

Json finish_export_write(ExportRendered& job, bool pipelined) {
    auto cancel_check = [&]() {
        if (pipelined) check_progress_cancelled(job.prep.progress);
        else check_cancelled();
    };
    cancel_check();
    const auto& prep = job.prep;
    auto& v = job.v;
    std::string error;
    std::vector<uint8_t> icc;
    if (!icc_for(prep.cineon ? "sRGB" : prep.req.target_space, g.resources, icc, error))
        throw HostError{"io_error", error};
    const auto exif = exif_of(job.metadata);
    if (v.pixels.size() != size_t(v.width) * v.height * (prep.req.rgba16 ? 6 : 3))
        throw HostError{"internal", "GPU export returned invalid RGB size"};
    LocalPassTiming export_local;
    if (!prep.local_layers.empty()) {
        if (job.gpu_local) {
            export_local.mask_ms = job.pre_local.mask_ms;
            export_local.grade_ms = v.local_ms;
        } else {
            spkhost::SubjectSource src;
            if (!job.subject_source_rgb.empty()) {
                src.rgb = job.subject_source_rgb.data();
                src.width = job.subject_source_w;
                src.height = job.subject_source_h;
            }
            grade_rgb_pixels(job.local_transform, prep.local_layers, v.width, v.height,
                             prep.req.rgba16, v.pixels, job.mask_key,
                             src.rgb ? &src : nullptr, &export_local);
        }
    }
    if (prep.instant_frame_active) {
        const uint32_t foot = spkhost::instant_frame_foot(v.width, v.height, prep.instant_frame);
        uint8_t paper_rgb[3], ink[3];
        spkhost::apply_instant_mtf(v.pixels, v.width, v.height, prep.req.rgba16 ? 6 : 3, prep.instant_frame.short_mm);
        spkhost::instant_paper_base(prep.instant_paper, prep.instant_frame, paper_rgb);
        spkhost::instant_paper_ink(prep.instant_paper, prep.instant_frame, ink);
        spkhost::apply_instant_development(v.pixels, v.width, v.height, prep.req.rgba16 ? 6 : 3, paper_rgb, prep.instant_development);
        spkhost::compose_instant_frame(v.pixels, v.width, v.height, prep.req.rgba16 ? 6 : 3, prep.instant_frame, prep.instant_paper);
        if (!prep.instant_caption.empty())
            spkhost::draw_instant_caption(v.pixels, v.width, v.height, prep.req.rgba16 ? 6 : 3, foot, prep.instant_caption,
                                          ink, g.resources / "fonts" / "PatrickHand-Regular.ttf",
                                          g.resources / "fonts" / "MaShanZheng-Regular.ttf");
        spkhost::apply_instant_gloss(v.pixels, v.width, v.height, prep.req.rgba16 ? 6 : 3, prep.instant_gloss);
    }
    // PNG is the one lossless RGB format here that also carries an alpha
    // channel through libpng; JPEG and TIFF stay square rather than showing a
    // white fake corner.
    std::vector<uint8_t> corner_alpha;
    if (prep.instant_frame_active && prep.format == "png")
        corner_alpha = spkhost::instant_corner_alpha(v.width, v.height);
    if (prep.watermark_active && !spkhost::draw_watermark(v.pixels, v.width, v.height, prep.req.rgba16 ? 6 : 3, prep.watermark,
                                                          g.resources / "fonts" / prep.watermark_font))
        throw HostError{"watermark_error", "watermark text cannot be drawn with the selected font"};
    Json lut_paths = Json::array();
    std::error_code ec;
    if (prep.cineon) {
        if (v.preview_rgb.size() != size_t(v.preview_width) * v.preview_height * 3)
            throw HostError{"internal", "Cineon preview returned invalid RGB size"};
        for (const char* name : {"SpektraLab DI view, Cineon to ProPhoto RGB.cube", "SpektraLab DI view, Cineon to Rec709.cube"}) {
            cancel_check();
            const auto source = g.resources / "DI" / name, target = prep.path.parent_path() / name;
            std::ifstream input(source, std::ios::binary);
            if (!input) throw HostError{"io_error", "missing DI view LUT: " + path_utf8(source)};
            std::vector<uint8_t> bytes((std::istreambuf_iterator<char>(input)), {});
            bool check_existing = fs::exists(target, ec);
            if (!check_existing && !write_file_atomic(target, bytes, false, error, &check_existing) && !check_existing)
                throw HostError{"io_error", error};
            if (check_existing) {
                std::ifstream existing(target, std::ios::binary);
                if (fs::file_size(target, ec) != bytes.size() || ec || !existing ||
                    std::vector<uint8_t>((std::istreambuf_iterator<char>(existing)), {}) != bytes)
                    throw HostError{"io_error", "existing DI view LUT differs; choose another export folder: " + path_utf8(target)};
            }
            lut_paths.push(str(path_utf8(target)));
        }
    }
    const auto encode_start = Clock::now();
    progress_event_id(job.session_id, prep.progress, 0.8, "encode");
    bool destination_exists = false;
    const bool ok = write_file_atomic(prep.path, [&](std::FILE* file, std::string& why) {
        cancel_check();
        bool encoded = false;
        if (prep.cineon) encoded = encode_cineon_file(file, v.pixels.data(), v.width, v.height,
            v.preview_rgb.data(), v.preview_width, v.preview_height, icc, why, &exif, prep.tiff_options.lzw, prep.tiff_options.deflate);
        else if (prep.format == "jpeg") encoded = encode_jpeg_file(file, v.pixels.data(), v.width, v.height,
            prep.quality, icc, why, &exif);
        else if (prep.format == "png") encoded = encode_png8_file(file, v.pixels.data(), v.width, v.height, icc, why, &exif,
            corner_alpha.empty() ? nullptr : corner_alpha.data());
        else encoded = encode_tiff_file(file, v.pixels.data(),
            v.width, v.height, prep.format == "tiff16" ? 16 : 8, icc, prep.tiff_options, why, &exif);
        cancel_check(); // cancellation during compression never commits a partial file
        return encoded;
    }, prep.overwrite, error, &destination_exists);
    if (!ok) throw HostError{destination_exists ? "destination_exists" : "io_error", error};
    const auto bytes = fs::file_size(prep.path, ec);
    if (ec) throw HostError{"io_error", "cannot stat written file: " + path_utf8(prep.path)};
    Json r = written(prep.path, v.width, v.height, size_t(bytes), prep.req.target_space);
    auto timings = view_timings(v, ms_since(job.started));
    note_local_timings(timings, export_local);
    timings.set("encode_write", number(ms_since(encode_start)));
    if (job.private_session) timings.set("source", std::move(job.open_timings));
    r.set("timings_ms", std::move(timings)); r.set("print_cached", Json(v.print_cached));
    if (prep.has_generation) r.set("generation", prep.generation);
    r.set("exif_copied", Json(true));
    if (prep.cineon) {
        r.set("encoding", str("cineon")); r.set("primaries", str("ProPhoto RGB"));
        r.set("color_space", str("untagged Cineon")); r.set("view_luts", std::move(lut_paths));
    }
    progress_event_id(job.session_id, prep.progress, 1, "done");
    return r;
}

// A batch frame can open a private session without changing the editor's
// selection or producing a preview. Its immutable snapshot is the export.
Json m_export_frame(const Request& q, std::vector<uint8_t>* proof_payload = nullptr, bool cineon = false) {
    const auto started = Clock::now();
    ExportPrepared prep = parse_export_request(q, proof_payload != nullptr, cineon);
    auto& req = prep.req;
    const auto& format = prep.format;
    const auto& local_layers = prep.local_layers;
    const auto& instant_frame = prep.instant_frame;
    const bool instant_frame_active = prep.instant_frame_active;
    const auto& instant_paper = prep.instant_paper;
    const auto& instant_caption = prep.instant_caption;
    const double instant_development = prep.instant_development;
    const double instant_gloss = prep.instant_gloss;
    const auto& watermark = prep.watermark;
    const char* watermark_font = prep.watermark_font;
    const bool watermark_active = prep.watermark_active;
    const auto& progress = prep.progress;
    cineon = prep.cineon;
    Running running(optional_string(q.params, "session"), progress);
    std::shared_ptr<Session> s;
    bool private_session = false;
    std::string source_path;
    if (!optional_string(q.params, "session").empty()) {
        // A different decode snapshot needs a private source. Inspect only
        // metadata first, so an already suspended editor stays on disk.
        s = find_session(q.params, false);
        req.process_version = request_process_version(q.params, s->process_version);
        if (req.no_film && s->pair_source)
            throw HostError{"bad_request", "no_film is unavailable for a half-frame pair"};
        if (q.params.has("decode")) {
            const auto requested = decode_options(q.params.at("decode"));
            if (requested.raw_mode != s->decode.raw_mode || requested.temperature_k != s->decode.temperature_k ||
                requested.tint != s->decode.tint || requested.lens_correction != s->decode.lens_correction ||
                requested.input_color_space_override != s->decode.input_color_space_override) {
                // A pending UI redecode must not silently export older white balance.
                // Keep the editor's session intact and render the frozen decode privately.
                source_path = s->path;
                s.reset();
            }
        }
        if (s && (s->pair_source || q.params.has("pair"))) {
            if (!q.params.at("pair").is_object()) throw HostError{"bad_request", "pair export requires an immutable pair snapshot"};
            if (!s->pair_source || PairSource::signature(q.params.at("pair"), q.params.at("params"),s->pair) != s->pair_signature) {
                source_path = s->path; s.reset();
            }
        }
    } else source_path = require_string(q.params, "source_path");
    if (req.no_film && !s && pair_path(utf8_path(source_path)))
        throw HostError{"bad_request", "no_film is unavailable for a half-frame pair"};
    if (!s && pair_path(utf8_path(source_path)) && !q.params.at("pair").is_object())
        throw HostError{"bad_request", "pair export requires an immutable pair snapshot"};
    Json open_timings;
    if (!s) {
        std::vector<std::shared_ptr<Session>> editors;
        {
            std::lock_guard<std::mutex> lock(g.sessions_mutex);
            for (const auto& entry : g.sessions) editors.push_back(entry.second);
        }
        // Preserve the exact random film result. Re-decoding/re-rendering an
        // editor to save memory would change its grain after batch export.
        for (const auto& editor : editors) {
            check_cancelled();
            std::string why;
            if (!spk::view::suspend(editor->handle, why))
                throw HostError{"io_error", "cannot suspend editor cache: " + why};
        }
        spk::view::trim_idle_memory(g.engine);
        check_cancelled();
        Request open = q;
        open.params.set("path", str(source_path));
        open.params.set("process_version", number(int(req.process_version)));
        const auto opened = q.params.has("pair") ? m_pair(open, false, true) : m_open(open);
        open_timings = opened.at("timings_ms");
        Json identity = Json::object(); identity.set("session", opened.at("session"));
        s = find_session(identity); private_session = true;
    }
    struct ClosePrivate {
        std::shared_ptr<Session> s; bool owned;
        ~ClosePrivate() {
            if (!owned) return;
            std::lock_guard<std::mutex> lock(g.sessions_mutex);
            if (s->handle) spk_session_release(s->handle);
            s->handle = nullptr; g.sessions.erase(s->id);
        }
    } close{s, private_session};
    running.bind(s->id);
    check_cancelled();
    std::string error;
    if (!spk::view::resume(s->handle, error))
        throw HostError{"io_error", "cannot restore editor cache: " + error};
    check_cancelled();
    // Bypass exports must not apply dormant film params to a resident editor.
    if (!req.no_film) apply_snapshot(s, q.params);
    if (private_session && q.params.has("retouch")) {
        std::vector<spkhost::RetouchOp> retouch_ops;
        std::string rerr;
        if (!spkhost::parse_retouch_ops(q.params.at("retouch"), retouch_ops, rerr))
            throw HostError{"bad_request", rerr};
        if (!retouch_ops.empty()) sync_session_retouch_ops(*s, retouch_ops);
    }
    const Json* explicit_src_geom = q.params.has("source_geometry") ? &q.params.at("source_geometry") : nullptr;
    const SubjectFrameLayout subject_layout = resolve_subject_frame_layout(*s, req, explicit_src_geom);
    spkhost::SubjectSource subject_source;
    bool want_subject_source = false;
    bool fresh_subject_source = false;
    for (const auto& layer : local_layers) if (layer.kind == 2) want_subject_source = true;
    if (want_subject_source) {
        std::string source_error;
        if (ensure_subject_source(*s, req, source_error, &fresh_subject_source, &subject_layout))
            subject_source = subject_source_of(*s);
        if (fresh_subject_source && g.engine) spk::view::trim_idle_memory(g.engine);
    }
    if (s->pair_source) {
        if (!s->pair_info.at("left").at("available").as_bool() || !s->pair_info.at("right").at("available").as_bool())
            throw HostError{"bad_request", "fill both half-frame holes with readable photographs before exporting"};
        req.pair = pair_view_recipe(*s, &q.params.at("pair"));
    }
    progress_event(*s, progress, 0, "render");
    if (!req.no_film && q.params.has("scene_placement")) {
        const auto& intent = q.params.at("scene_placement");
        if (!intent.is_object()) throw HostError{"bad_request", "scene_placement must be an object"};
        char* text = nullptr;
        const auto status = spk_scene_latitude(s->handle, intent.dump().c_str(), &text);
        if (status != SPK_OK) { if (text) spk_string_free(text); engine_fail(status, "fit export scene placement"); }
        const Json fit = take_json(text).at("fit");
        const Json& delta = fit.at("params_delta");
        if (!fit.at("valid").as_bool() || !delta.is_object())
            throw HostError{"bad_request", "scene placement cannot be fitted to this photograph: " + fit.at("issues").dump()};
        if (!delta.at("scene_latitude_active").is_bool() || !delta.at("scene_latitude_norm").is_string())
            throw HostError{"engine_error", "incomplete scene placement fit"};
        for (const char* key : {"scene_latitude_highlight_knee", "scene_latitude_highlight_room", "scene_latitude_shadow_knee",
                               "scene_latitude_shadow_room", "scene_latitude_rolloff", "scene_latitude_max_lift"})
            if (!delta.at(key).is_number() || !std::isfinite(delta.at(key).as_double()))
                throw HostError{"engine_error", "incomplete scene placement fit"};
        Json fitted = delta;
        if (q.params.has("scene_placement_side")) {
            if (!s->pair_source || optional_string(q.params, "scene_placement_side") != "right")
                throw HostError{"bad_request", "scene_placement_side must be right on a half-frame pair"};
            fitted = Json::object();
            for (const auto& kv : delta.fields()) {
                std::string key = kv.first;
                for (const char* suffix : {"active", "highlight_knee", "highlight_room", "shadow_knee", "shadow_room"})
                    if (key == std::string("scene_latitude_") + suffix) { key = std::string("scene_latitude_b_") + suffix; break; }
                fitted.set(key, kv.second);
            }
        }
        Json snapshot = Json::object(); snapshot.set("params", fitted); apply_snapshot(s, snapshot);
    }
    LocalPassTiming pre_local;
    LocalPassTiming proof_local;
    bool gpu_local = false;
    if (!local_layers.empty() && !cineon) {
        uint32_t approx_w = 0, approx_h = 0;
        approx_view_dimensions(*s, subject_layout, subject_source.rgb ? &subject_source : nullptr,
                               req.long_edge ? req.long_edge : 4096u, approx_w, approx_h);
        gpu_local = spkhost::prepare_gpu_local_layers(
            local_layers, approx_w, approx_h, subject_mask_cache_key(*s, subject_layout),
            subject_source.rgb ? &subject_source : nullptr, req.local_layers, &pre_local.mask_ms, req.process_version);
        if (!gpu_local && req.process_version == ProcessVersion::Linear)
            throw HostError{"engine_error", "could not prepare local masks for process_version 2"};
        if (proof_payload && !gpu_local) {
            req.proof_local_fallback = [&](float* linear, uint32_t width, uint32_t height) {
                spkhost::LocalGradeTiming timing;
                spkhost::apply_local_layers(linear, width, height, local_layers,
                    subject_mask_cache_key(*s, subject_layout), subject_source.rgb ? &subject_source : nullptr, &timing);
                proof_local.mask_ms = timing.mask_ms;
                proof_local.grade_ms = timing.grade_ms;
            };
        }
    }
    check_cancelled();
    spk::view::Result v;
    if (!spk::view::render(s->handle, req, v, error)) {
        check_cancelled(); throw HostError{"engine_error", error};
    }
    log_node_timings(s->handle);
    check_cancelled();
    if (proof_payload) {
        *proof_payload = std::move(v.pixels);
        if (gpu_local) {
            proof_local.mask_ms = pre_local.mask_ms;
            proof_local.grade_ms = v.local_ms;
        }
        // The proof is the export's own pixels, so the card shown here is the
        // card the file gets.
        if (instant_frame_active) {
            const uint32_t foot = spkhost::instant_frame_foot(v.width, v.height, instant_frame);
            uint8_t paper_rgb[3], ink[3];
            spkhost::apply_instant_mtf(*proof_payload, v.width, v.height, 4, instant_frame.short_mm);
            spkhost::instant_paper_base(instant_paper, instant_frame, paper_rgb);
            spkhost::instant_paper_ink(instant_paper, instant_frame, ink);
            spkhost::apply_instant_development(*proof_payload, v.width, v.height, 4, paper_rgb, instant_development);
            spkhost::compose_instant_frame(*proof_payload, v.width, v.height, 4, instant_frame, instant_paper);
            if (!instant_caption.empty())
                spkhost::draw_instant_caption(*proof_payload, v.width, v.height, 4, foot, instant_caption,
                                              ink, g.resources / "fonts" / "PatrickHand-Regular.ttf",
                                              g.resources / "fonts" / "MaShanZheng-Regular.ttf");
            spkhost::apply_instant_gloss(*proof_payload, v.width, v.height, 4, instant_gloss);
            spkhost::round_instant_corners(*proof_payload, v.width, v.height, 4);
        }
        if (watermark_active && !spkhost::draw_watermark(*proof_payload, v.width, v.height, 4, watermark,
                                                        g.resources / "fonts" / watermark_font))
            throw HostError{"watermark_error", "watermark text cannot be drawn with the selected font"};
        Json image = Json::object();
        image.set("width", number(v.width)); image.set("height", number(v.height));
        image.set("row_bytes", number(double(v.width) * 4)); image.set("format", str("rgba8"));
        image.set("color_space", str(req.proof_display));
        Json stats = Json::object();
        const double count = double(v.file_width) * v.file_height;
        stats.set("pixels", number(count));
        stats.set("moved_fraction", number(v.moved_pixels / count));
        stats.set("clipped_fraction", number(v.clipped_pixels / count));
        stats.set("outside_fraction", number(v.outside_pixels / count));
        Json r = Json::object(); r.set("image", std::move(image)); r.set("stats", std::move(stats));
        r.set("file_width", number(v.file_width)); r.set("file_height", number(v.file_height));
        r.set("color_space", str(req.target_space)); r.set("bit_depth", number(req.rgba16 ? 16 : 8));
        r.set("compression_simulated", Json(false)); r.set("print_cached", Json(v.print_cached));
        if (cineon) r.set("encoding", str("cineon"));
        r.set("generation", q.params.at("generation"));
        Json proof_timings = view_timings(v, ms_since(started));
        note_local_timings(proof_timings, proof_local);
        r.set("timings_ms", std::move(proof_timings));
        return r;
    }
    ExportRendered rendered;
    rendered.id = q.id;
    rendered.method = q.method;
    rendered.started = started;
    rendered.prep = std::move(prep);
    rendered.session_id = s->id;
    rendered.private_session = private_session;
    rendered.open_timings = std::move(open_timings);
    rendered.metadata = s->metadata;
    rendered.v = std::move(v);
    rendered.gpu_local = gpu_local;
    rendered.pre_local = pre_local;
    if (!rendered.prep.local_layers.empty() && !gpu_local) {
        rendered.local_transform = transform(rendered.prep.req.target_space, rendered.prep.req.target_space);
        rendered.mask_key = subject_mask_cache_key(*s, subject_layout);
        if (subject_source.rgb) {
            std::lock_guard<std::mutex> lock(s->subject_source_mutex);
            rendered.subject_source_rgb = s->subject_source_rgb;
            rendered.subject_source_w = s->subject_source_width;
            rendered.subject_source_h = s->subject_source_height;
        }
    }
    return finish_export_write(rendered, false);
}

// P1-6: export_image now shares the one GPU render+encode path with
// export_frame. The old implementation re-rendered through spk_render and ran
// the OutputTransform on the CPU (full frame: ~2.1 s vs ~0.3 s, and a second
// colour path that could disagree with render_view). Long-edge shrinking and
// the requested target space are handled by the view request, so the pixels
// arrive already transformed and no redundant copy is made.
Json m_export_image(const Request& q) {
    const std::string format = optional_string(q.params, "format", "tiff16");
    check_format(format);
    const std::string space = engine_space_name(optional_string(q.params, "color_space", "sRGB"));
    if (space != "sRGB" && space != "Display P3" && space != "ProPhoto RGB")
        throw HostError{"bad_request", "color_space must be sRGB, display-p3 or prophoto"};
    if (!q.params.at("quality").is_null() && !q.params.at("quality").is_number())
        throw HostError{"bad_request", "quality must be a number"};
    Json params = q.params;
    params.set("format", str(format));
    params.set("color_space", str(space));
    params.set("long_edge", number(double(std::max(0, q.params.at("long_edge").as_int(0)))));
    Request frame = q;
    frame.method = "export_frame";
    frame.params = std::move(params);
    try {
        return m_export_frame(frame);
    } catch (const HostError& error) {
        // Legacy clients use io_error for output conflicts. Only the complete
        // frame endpoints expose the retryable destination_exists code.
        if (error.code == "destination_exists") throw HostError{"io_error", error.message};
        throw;
    }
}

// R1: the app renders, applies geometry and Layer 2, and hands the host the
// finished pixels (rgba16 LE, top row first, encoded in `color_space`).
Json m_write_image(const Request& q) {
    const fs::path path = utf8_path(require_string(q.params, "path"));
    const std::string format = optional_string(q.params, "format", "tiff16");
    check_format(format);
    const std::string space = engine_space_name(require_string(q.params, "color_space"));
    if (space.empty()) throw HostError{"bad_request", "color_space must be sRGB, display-p3 or prophoto"};
    const int w = q.params.at("width").as_int(0), h = q.params.at("height").as_int(0);
    if (w <= 0 || h <= 0) throw HostError{"bad_request", "width and height are required"};
    if (q.payload.size() != size_t(w) * size_t(h) * 8)
        throw HostError{"bad_request", "payload must be width*height*8 bytes of rgba16"};
    const bool overwrite = q.params.at("overwrite").as_bool(false);
    const int quality = q.params.at("quality").as_int(92);
    std::vector<uint8_t> icc, bytes;
    std::string error;
    if (!icc_for(space, g.resources, icc, error)) throw HostError{"io_error", error};
    // R1: the shooting data of the photograph the pixels came from.
    std::optional<Exif> exif;
    const std::string source = optional_string(q.params, "source_path");
    if (!source.empty()) {
        Probe probe;
        std::string why;
        if (probe_file(utf8_path(source), probe, why)) exif = exif_of(probe.metadata);
        else log_line(1, "write_image: no EXIF from " + source + ": " + why);
    }
    const Exif* ex = exif ? &*exif : nullptr;
    const size_t pixels = size_t(w) * h;
    auto sample = [&](size_t i) { return uint16_t(q.payload[2 * i] | (q.payload[2 * i + 1] << 8)); };
    bool ok;
    if (format == "tiff16") {
        std::vector<uint16_t> rgb(pixels * 3);
        for (size_t p = 0; p < pixels; ++p) for (int c = 0; c < 3; ++c) rgb[p * 3 + c] = sample(p * 4 + c);
        ok = encode_tiff(rgb.data(), uint32_t(w), uint32_t(h), 16, icc, bytes, error, ex);
    } else {
        std::vector<uint8_t> rgb(pixels * 3);
        for (size_t p = 0; p < pixels; ++p)
            for (int c = 0; c < 3; ++c) rgb[p * 3 + c] = uint8_t((uint32_t(sample(p * 4 + c)) * 255 + 32767) / 65535);
        if (format == "tiff8") ok = encode_tiff(rgb.data(), uint32_t(w), uint32_t(h), 8, icc, bytes, error, ex);
        else if (format == "png") ok = encode_png8(rgb.data(), uint32_t(w), uint32_t(h), icc, bytes, error, ex);
        else ok = encode_jpeg(rgb.data(), uint32_t(w), uint32_t(h), quality, icc, bytes, error, ex);
    }
    if (!ok) throw HostError{"io_error", error};
    if (!write_file_atomic(path, bytes, overwrite, error)) throw HostError{"io_error", error};
    Json r = written(path, uint32_t(w), uint32_t(h), bytes.size(), space);
    r.set("exif_copied", Json(ex != nullptr));
    return r;
}

std::string fnv1a_hex(const void* data, size_t count) {
    const auto* bytes = static_cast<const unsigned char*>(data);
    uint64_t h = 14695981039346656037ULL;
    for (size_t i = 0; i < count; ++i) h = (h ^ bytes[i]) * 1099511628211ULL;
    char out[17];
    std::snprintf(out, sizeof(out), "%016llx", static_cast<unsigned long long>(h));
    return out;
}

Json m_export_cube(const Request& q) {
    need_engine();
    const std::string stock = require_string(q.params, "print_stock");
    const fs::path path = utf8_path(require_string(q.params, "path"));
    const float* table = nullptr;
    uint32_t size = 0;
    const spk_status st = spk_print_lut_table(g.engine, stock.c_str(), &table, &size);
    if (st != SPK_OK) engine_fail(st, "print_lut_table");
    const std::string text = cube_text(table, size, "ClearRoll print LUT " + stock);
    std::string error;
    if (!write_file_atomic(path, std::vector<uint8_t>(text.begin(), text.end()), q.params.at("overwrite").as_bool(false), error))
        throw HostError{"io_error", error};
    // P1-11a: a cube without its identity is not deliverable data.  Record the
    // print profile bytes and the exact LUT payload with the same FNV-1a 64
    // the minilab catalog uses; do not invent an OCIO interpretation here.
    fs::path manifest_path = path;
    manifest_path.replace_extension(".manifest.json");
    fs::path ocio_path = path;
    ocio_path.replace_extension(".ocio");
    std::vector<char> profile_bytes;
    const fs::path profile_path = g.resources / "profiles" / (stock + ".json");
    {
        std::ifstream profile(profile_path, std::ios::binary | std::ios::ate);
        if (profile && profile.tellg() >= 0) {
            profile_bytes.resize(size_t(profile.tellg()));
            profile.seekg(0);
            profile.read(profile_bytes.data(), std::streamsize(profile_bytes.size()));
        }
    }
    Json manifest = Json::object();
    manifest.set("schema", number(1));
    manifest.set("host_version", str(CLEARROLL_HOST_VERSION));
    manifest.set("print_stock", str(stock));
    manifest.set("lut_size", number(size));
    manifest.set("lut_format", str("cube"));
    manifest.set("lut_fnv1a64", str(fnv1a_hex(text.data(), text.size())));
    manifest.set("profile", str(path_utf8(profile_path.lexically_relative(g.resources))));
    manifest.set("profile_fnv1a64", str(profile_bytes.empty()
        ? "unavailable" : fnv1a_hex(profile_bytes.data(), profile_bytes.size())));
    std::string output_space = "Display P3";
    bool output_cctf = true;
    {
        const char* catalog_text = spk_print_lut_catalog(g.engine);
        Json catalog;
        std::string parse_error;
        if (catalog_text && Json::parse(catalog_text, catalog, parse_error)) {
            const Json& entry = catalog.at(stock);
            if (entry.is_object()) {
                if (entry.at("output_color_space").is_string())
                    output_space = entry.at("output_color_space").as_string();
                if (entry.at("output_cctf_encoding").is_bool())
                    output_cctf = entry.at("output_cctf_encoding").as_bool();
            }
        }
    }
    manifest.set("output_color_space", str(output_space));
    manifest.set("output_cctf_encoding", Json(output_cctf));
    manifest.set("ocio", str(path_utf8(ocio_path.filename())));
    manifest.set("input_domain", str("normalised negative density 0..1"));
    manifest.set("note", str("FNV-1a 64-bit identity; OCIO is a NamedTransform over normalised density, not a scene-linear RGB space"));
    const std::string manifest_text = manifest.dump();
    if (!write_file_atomic(manifest_path, std::vector<uint8_t>(manifest_text.begin(), manifest_text.end()),
                           q.params.at("overwrite").as_bool(false), error))
        throw HostError{"io_error", error};
    // P1-11b: a utility OCIO named transform, not a scene-linear colour space.
    // The LUT's input is normalised negative density; its output is the
    // catalog's encoded display space.  Keep this a NamedTransform so OCIO
    // never claims the density axes are RGB.
    const std::string output_name = output_space + (output_cctf ? " (encoded)" : " (linear)");
    const std::string cube_name = path_utf8(path.filename());
    const std::string transform_name = "ClearRoll Print " + stock;
    std::string ocio =
        "ocio_profile_version: 2\n"
        "name: ClearRoll Print LUT " + stock + "\n"
        "description: Normalised negative density to " + output_name + "; see the sibling manifest.\n"
        "roles:\n"
        "  default: ClearRoll Negative Density\n"
        "  data: ClearRoll Negative Density\n"
        "colorspaces:\n"
        "  - !<ColorSpace>\n"
        "    name: ClearRoll Negative Density\n"
        "    family: ClearRoll\n"
        "    isdata: true\n"
        "    bitdepth: 32f\n"
        "  - !<ColorSpace>\n"
        "    name: " + output_name + "\n"
        "    family: ClearRoll\n"
        "    isdata: false\n"
        "    bitdepth: 10\n"
        "named_transforms:\n"
        "  - !<NamedTransform>\n"
        "    name: " + transform_name + "\n"
        "    family: ClearRoll\n"
        "    description: Normalised negative density to " + output_name + ".\n"
        "    transform: !<FileTransform> {src: \"" + cube_name + "\", interpolation: tetrahedral}\n";
    if (!write_file_atomic(ocio_path, std::vector<uint8_t>(ocio.begin(), ocio.end()),
                           q.params.at("overwrite").as_bool(false), error))
        throw HostError{"io_error", error};
    Json r = Json::object();
    r.set("path", str(path_utf8(path)));
    r.set("manifest_path", str(path_utf8(manifest_path)));
    r.set("ocio_path", str(path_utf8(ocio_path)));
    r.set("size", number(size));
    return r;
}

Json m_export_di(const Request& q) {
    auto s = find_session(q.params);
    const fs::path path = utf8_path(require_string(q.params, "path"));
    const std::string stock = optional_string(q.params, "print_stock");
    Result result;
    char* reply = nullptr;
    const spk_status st = spk_export_di(s->handle, stock.empty() ? nullptr : stock.c_str(), &result.r, &reply);
    if (st != SPK_OK) { if (reply) spk_string_free(reply); engine_fail(st, "export_di"); }
    Json info = take_json(reply);
    const uint32_t w = result.r.width, h = result.r.height, stride = result.r.row_stride_px ? result.r.row_stride_px : w;
    std::vector<uint16_t> rgb(size_t(w) * h * 3);
    for (uint32_t y = 0; y < h; ++y)
        for (uint32_t x = 0; x < w; ++x)
            for (int c = 0; c < 3; ++c) rgb[(size_t(y) * w + x) * 3 + c] = result.r.rgba16[(size_t(y) * stride + x) * 4 + c];
    std::vector<uint8_t> bytes;
    std::string error;
    // Normalised negative density, not a colour space: no ICC profile.
    if (!encode_tiff(rgb.data(), w, h, 16, {}, bytes, error)) throw HostError{"io_error", error};
    if (!write_file_atomic(path, bytes, q.params.at("overwrite").as_bool(false), error)) throw HostError{"io_error", error};
    Json r = written(path, w, h, bytes.size(), "");
    r.set("di", std::move(info));
    return r;
}

void dispatch(const Request& q) {
    std::vector<uint8_t> payload;
    spkhost::ShmSlotGuard prewritten_shm(&g_shm);
    Json result;
    const std::string& m = q.method;
    const auto dispatch_started = Clock::now();
    log_line(2, "request #" + std::to_string(q.id) + " " + m + " start");
    if (m == "hello") result = m_hello(q);
    else if (m == "params_schema") result = m_params_schema(q);
    else if (m == "print_lut_catalog") result = m_print_lut_catalog(q);
    else if (m == "memory_report") result = m_memory_report(q);
    else if (m == "warm_up") result = m_warm_up(q);
    else if (m == "probe") result = m_probe(q);
    else if (m == "thumbnail") result = m_thumbnail(q, payload);
    else if (m == "open") result = pair_path(utf8_path(q.params.at("path").as_string())) ? m_pair(q, false) : m_open(q);
    else if (m == "open_pair") result = m_pair(q, false);
    else if (m == "update_pair") result = m_pair(q, true);
    else if (m == "close") result = m_close(q);
    else if (m == "redecode") result = m_redecode(q);
    else if (m == "set_params") result = m_set_params(q);
    else if (m == "get_params") result = m_get_params(q);
    else if (m == "solve") result = m_solve(q);
    else if (m == "render") result = m_render(q, payload);
    else if (m == "render_linear_print") result = m_render_linear_print(q, payload, prewritten_shm);
    else if (m == "prepare_linear_view") result = m_prepare_linear_view(q, payload);
    else if (m == "render_view") result = m_render_view(q, payload, &prewritten_shm);
    else if (m == "render_source") result = m_render_source(q, payload);
    else if (m == "pick_neutral") result = m_pick_neutral(q);
    else if (m == "export_frame") result = m_export_frame(q);
    else if (m == "export_cineon") result = m_export_frame(q, nullptr, true);
    else if (m == "render_proof") result = m_export_frame(q, &payload);
    else if (m == "scene_latitude") result = m_scene_latitude(q);
    else if (m == "overscan_geometry") result = m_overscan_geometry(q);
    else if (m == "preview_stock_lut") result = m_preview_stock_lut(q, payload);
    else if (m == "progress") result = m_progress(q);
    else if (m == "export_image") result = m_export_image(q);
    else if (m == "write_image") result = m_write_image(q);
    else if (m == "export_cube") result = m_export_cube(q);
    else if (m == "export_di") result = m_export_di(q);
    else if (m == "set_segmentation_model") {
        const std::string model_path = optional_string(q.params, "path", "");
        spkhost::configure_subject_segmenter_model(model_path);
        spkhost::clear_subject_mask_cache();
        {
            std::lock_guard<std::mutex> lock(g.sessions_mutex);
            for (auto& [_, sess] : g.sessions) {
                sess->retouch_subject_prob.clear();
                sess->retouch_subject_rev = UINT64_MAX;
            }
        }
        result = Json::object();
    }
    else if (m == "configure_ai_models") {
        std::vector<spkhost::ai::AiModelSpec> specs;
        const Json& models = q.params.at("models");
        if (models.is_object()) {
            for (const auto& [task, val] : models.fields()) {
                spkhost::ai::AiModelSpec spec;
                spec.task = task;
                if (val.is_string()) {
                    spec.model_path = val.as_string();
                } else if (val.is_object()) {
                    spec.model_path = optional_string(val, "path", "");
                    spec.backend = optional_string(val, "backend", "onnx");
                    spec.precision = optional_string(val, "precision", "");
                    spec.pack_id = optional_string(val, "pack_id", "");
                    spec.runtime_dir = optional_string(val, "runtime_dir", "");
                    spec.cli_path = optional_string(val, "cli_path", "");
                    if (val.has("input_size") && val.at("input_size").is_number()) {
                        spec.input_size = std::clamp(val.at("input_size").as_int(1024), 64, 4096);
                    } else if (val.has("inputSize") && val.at("inputSize").is_number()) {
                        spec.input_size = std::clamp(val.at("inputSize").as_int(1024), 64, 4096);
                    }
                    const auto read_triple = [&](const char* key, std::array<float, 3>& dst, bool positive) -> bool {
                        if (!val.has(key) || !val.at(key).is_array() || val.at(key).items().size() != 3) return false;
                        std::array<float, 3> tmp{};
                        for (size_t i = 0; i < 3; ++i) {
                            if (!val.at(key).items()[i].is_number()) return false;
                            const double v = val.at(key).items()[i].as_double(0.0);
                            if (!std::isfinite(v) || (positive && !(v > 1e-6))) return false;
                            tmp[i] = float(v);
                        }
                        dst = tmp;
                        return true;
                    };
                    std::array<float, 3> mean_v{}, std_v{};
                    const bool got_mean = read_triple("mean", mean_v, false);
                    const bool got_std = read_triple("std", std_v, true);
                    if (got_mean || got_std) {
                        spec.has_norm = true;
                        if (got_mean) spec.mean = mean_v;
                        if (got_std) spec.std = std_v;
                    }
                    const std::string act = optional_string(val, "activation", "");
                    if (act == "minmax" || act == "sigmoid") spec.activation = act;
                }
                if (!spec.model_path.empty()) specs.push_back(std::move(spec));
            }
        } else if (!models.is_null()) {
            throw HostError{"bad_request", "models must be an object"};
        }
        const std::string runtime_dir = optional_string(q.params, "runtime_dir", "");
        const std::string worker_path = optional_string(q.params, "worker_path", "");
        const std::string prev_seg_model = spkhost::ai::AiRuntime::instance().task_model_path("subject-segmentation");
        spkhost::ai::AiRuntime::instance().apply_models_config(specs, runtime_dir, worker_path);
        const std::string next_seg_model = spkhost::ai::AiRuntime::instance().task_model_path("subject-segmentation");
        if (prev_seg_model != next_seg_model) {
            spkhost::clear_subject_mask_cache();
            std::lock_guard<std::mutex> lock(g.sessions_mutex);
            for (auto& [_, sess] : g.sessions) {
                sess->retouch_subject_prob.clear();
                sess->retouch_subject_rev = UINT64_MAX;
            }
        }
        const Json caps = spkhost::ai::AiRuntime::instance().capabilities_json();
        log_line(1, "configure_ai_models: configured=" + std::to_string(specs.size()) +
                        " smart_worker=" + std::string(caps.at("smart_worker_configured").as_bool(false) ? "ready" : "none"));
        result = Json::object();
        result.set("ai_runtime", caps);
    }
    else if (m == "configure_ai_runtime") {
        spkhost::ai::AiRuntimeConfig cfg;
        cfg.ep_preference = optional_string(q.params, "ep_preference", "");
        if (q.params.has("idle_timeout_secs") && q.params.at("idle_timeout_secs").is_number()) {
            cfg.idle_timeout_secs = q.params.at("idle_timeout_secs").as_int(-1);
        }
        if (q.params.has("device_id") && q.params.at("device_id").is_number()) {
            cfg.device_id = q.params.at("device_id").as_int(-1);
        }
        if (q.params.has("intra_threads") && q.params.at("intra_threads").is_number()) {
            cfg.intra_threads = q.params.at("intra_threads").as_int(-1);
        }
        cfg.smart_worker_path = optional_string(q.params, "smart_worker_path", "");
        if (q.params.has("smart_cli_path") && q.params.at("smart_cli_path").is_string()) {
            cfg.update_smart_cli = true;
            cfg.smart_cli_path = q.params.at("smart_cli_path").as_string();
        }
        if (q.params.has("smart_model_path") && q.params.at("smart_model_path").is_string()) {
            cfg.update_smart_model = true;
            cfg.smart_model_path = q.params.at("smart_model_path").as_string();
        }
        spkhost::ai::AiRuntime::instance().configure_runtime(cfg);
        result = Json::object();
        result.set("ai", spkhost::ai::AiRuntime::instance().status_json());
        result.set("ai_runtime", spkhost::ai::AiRuntime::instance().capabilities_json());
    }
    else if (m == "ai_runtime_status") {
        result = spkhost::ai::AiRuntime::instance().status_json();
    }
    else if (m == "ai_unload") {
        const std::string task = optional_string(q.params, "task", "");
        size_t count = 0;
        if (task.empty()) count = spkhost::ai::AiRuntime::instance().unload_all();
        else if (spkhost::ai::AiRuntime::instance().unload_task(task)) count = 1;
        result = Json::object();
        result.set("unloaded", number(double(count)));
        result.set("ai", spkhost::ai::AiRuntime::instance().status_json());
    }
    else if (m == "retouch_apply") result = m_retouch_apply(q);
    else if (m == "retouch_sync") result = m_retouch_sync(q);
    else throw HostError{"unsupported", "unknown method '" + m + "'"};
    respond_ok(q.id, std::move(result), payload.data(), payload.size(), &prewritten_shm);
    log_line(2, "request #" + std::to_string(q.id) + " " + m + " " + std::to_string(ms_since(dispatch_started)) + " ms");
}

// --- threads ---------------------------------------------------------------------

std::mutex g_queue_mutex;
std::condition_variable g_queue_cv;
std::deque<Request> g_queue;
bool g_queue_closed = false;

// Profile roots are part of a render request, not the reader thread's
// shared state. Missing or empty roots mean bundled profiles only.
void apply_profile_roots(const Json& params) {
    if (!g.engine) return;
    std::vector<std::string> owned;
    for (const auto& item : params.at("profile_roots").items()) {
        if (item.is_string()) owned.push_back(item.as_string());
    }
    std::vector<const char*> raw;
    raw.reserve(owned.size());
    for (const auto& s : owned) raw.push_back(s.c_str());
    spk_engine_set_profile_roots(g.engine, raw.data(), raw.size());
}

// --- device loss ---------------------------------------------------------------
// A lost Vulkan device is terminal for this process: the engine latches it and
// refuses every later allocation, transfer and render. Exiting is how the app
// recovers -- the desktop already supervises this sidecar, restarts it (three
// times within two minutes) and re-opens the frame once a new host is ready.
// Staying alive would answer every request with the same engine_error until the
// user restarted the engine by hand.
constexpr int kExitDeviceLost = 3;

[[noreturn]] void exit_device_lost() {
    const char* diagnosis = spk_last_error(g.engine);
    std::fprintf(stderr,
                 "clearroll-host error: the GPU device was lost (%s); exiting so the app can restart the engine\n",
                 diagnosis && *diagnosis ? diagnosis : "no diagnosis");
    std::fflush(stderr);
    std::fflush(stdout);
    std::_Exit(kExitDeviceLost);
}

void exit_if_device_lost() {
    if (g.engine && spk_device_lost(g.engine)) exit_device_lost();
}

void dispatch_error(uint32_t id, std::exception_ptr ep) {
    try {
        std::rethrow_exception(ep);
    } catch (const HostError& e) {
        respond_error(id, e.code, e.message);
    } catch (const std::invalid_argument& e) {
        respond_error(id, "bad_request", e.what());
    } catch (const std::bad_alloc&) {
        respond_error(id, "internal", "out of memory");
    } catch (const std::exception& e) {
        respond_error(id, "internal", e.what());
    }
    // Written after the reply, so the desktop sees the failure and the exit.
    exit_if_device_lost();
}

struct ExportStage2Item {
    Request q;
    ExportPrepared prep;
    StagedDecode staged;
    std::chrono::steady_clock::time_point started;
};

using BatchExportPipeline = spkhost::ExportPipeline<Request, ExportStage2Item, ExportRendered>;
std::unique_ptr<BatchExportPipeline> g_export_pipeline;
std::unique_ptr<spkhost::CpuWorkPool<Request>> g_cpu_pool;

ExportStage2Item pipeline_decode_export(Request& q) {
    const auto started = Clock::now();
    ExportPrepared prep = parse_export_request(q, false, q.method == "export_cineon");
    prep.source_path = require_string(q.params, "source_path");
    check_progress_cancelled(prep.progress);
    const DecodeOptions opts = decode_options(q.params.at("decode"));
    StagedDecode staged = decode_frame_staged(utf8_path(prep.source_path), opts, false);
    return ExportStage2Item{std::move(q), std::move(prep), std::move(staged), started};
}

ExportRendered pipeline_gpu_export(ExportStage2Item& item) {
    std::lock_guard<std::timed_mutex> gpu_lock(g_gpu_mutex);
    need_engine();
    apply_profile_roots(item.q.params);
    Running running("", item.prep.progress);

    std::vector<std::shared_ptr<Session>> editors;
    {
        std::lock_guard<std::mutex> lock(g.sessions_mutex);
        for (const auto& entry : g.sessions) editors.push_back(entry.second);
    }
    for (const auto& editor : editors) {
        check_cancelled();
        std::string why;
        if (!spk::view::suspend(editor->handle, why))
            throw HostError{"io_error", "cannot suspend editor cache: " + why};
    }
    spk::view::trim_idle_memory(g.engine);
    check_cancelled();

    const Json& params = item.q.params.at("params");
    const std::string delta = params.is_object() ? params.dump() : std::string{};
    Json opened;
    double open_ms = 0;
    spk_session* handle = engine_open_staged(item.staged, delta, opened, open_ms);
    Decoded& decoded_ref = item.staged.decoded;
    std::vector<float>().swap(decoded_ref.frame.rgb);
    item.staged.bayer.reset();

    auto s = std::make_shared<Session>();
    s->handle = handle;
    s->process_version = item.prep.req.process_version;
    s->path = item.prep.source_path;
    s->decoded_file_revision = std::move(item.staged.file_revision);
    s->decode = decode_options(item.q.params.at("decode"));
    s->width = decoded_ref.frame.width;
    s->height = decoded_ref.frame.height;
    s->metadata = decoded_ref.probe.metadata;
    s->raw_metadata = std::move(decoded_ref.frame.raw_metadata);
    s->output_space = output_space_of(opened.at("params"));
    {
        std::lock_guard<std::mutex> lock(g.sessions_mutex);
        s->id = "s" + std::to_string(g.next_session++);
        g.sessions[s->id] = s;
    }
    struct ClosePrivate {
        std::shared_ptr<Session> s;
        ~ClosePrivate() {
            std::lock_guard<std::mutex> lock(g.sessions_mutex);
            if (s->handle) spk_session_release(s->handle);
            s->handle = nullptr;
            g.sessions.erase(s->id);
        }
    } close{s};
    running.bind(s->id);
    check_cancelled();

    if (!item.prep.req.no_film) apply_snapshot(s, item.q.params);
    if (item.q.params.has("retouch")) {
        std::vector<spkhost::RetouchOp> retouch_ops;
        std::string rerr;
        if (!spkhost::parse_retouch_ops(item.q.params.at("retouch"), retouch_ops, rerr))
            throw HostError{"bad_request", rerr};
        if (!retouch_ops.empty()) sync_session_retouch_ops(*s, retouch_ops);
    }
    const Json* explicit_src_geom = item.q.params.has("source_geometry") ? &item.q.params.at("source_geometry") : nullptr;
    const SubjectFrameLayout subject_layout = resolve_subject_frame_layout(*s, item.prep.req, explicit_src_geom);
    spkhost::SubjectSource subject_source;
    bool want_subject_source = false;
    bool fresh_subject_source = false;
    for (const auto& layer : item.prep.local_layers) if (layer.kind == 2) want_subject_source = true;
    if (want_subject_source) {
        std::string source_error;
        if (ensure_subject_source(*s, item.prep.req, source_error, &fresh_subject_source, &subject_layout))
            subject_source = subject_source_of(*s);
        if (fresh_subject_source && g.engine) spk::view::trim_idle_memory(g.engine);
    }
    progress_event(*s, item.prep.progress, 0, "render");
    if (!item.prep.req.no_film && item.q.params.has("scene_placement")) {
        const auto& intent = item.q.params.at("scene_placement");
        if (!intent.is_object()) throw HostError{"bad_request", "scene_placement must be an object"};
        char* text = nullptr;
        const auto status = spk_scene_latitude(s->handle, intent.dump().c_str(), &text);
        if (status != SPK_OK) { if (text) spk_string_free(text); engine_fail(status, "fit export scene placement"); }
        const Json fit = take_json(text).at("fit");
        const Json& delta_fit = fit.at("params_delta");
        if (!fit.at("valid").as_bool() || !delta_fit.is_object())
            throw HostError{"bad_request", "scene placement cannot be fitted to this photograph: " + fit.at("issues").dump()};
        if (!delta_fit.at("scene_latitude_active").is_bool() || !delta_fit.at("scene_latitude_norm").is_string())
            throw HostError{"engine_error", "incomplete scene placement fit"};
        for (const char* key : {"scene_latitude_highlight_knee", "scene_latitude_highlight_room", "scene_latitude_shadow_knee",
                               "scene_latitude_shadow_room", "scene_latitude_rolloff", "scene_latitude_max_lift"})
            if (!delta_fit.at(key).is_number() || !std::isfinite(delta_fit.at(key).as_double()))
                throw HostError{"engine_error", "incomplete scene placement fit"};
        Json snapshot = Json::object();
        snapshot.set("params", delta_fit);
        apply_snapshot(s, snapshot);
    }

    ExportRendered rendered;
    rendered.id = item.q.id;
    rendered.method = item.q.method;
    rendered.started = item.started;
    rendered.prep = std::move(item.prep);
    rendered.session_id = s->id;
    rendered.private_session = true;
    rendered.open_timings = open_reply(*s, decoded_ref, opened, open_ms).at("timings_ms");
    rendered.metadata = s->metadata;

    if (!rendered.prep.local_layers.empty() && !rendered.prep.cineon) {
        uint32_t approx_w = 0, approx_h = 0;
        approx_view_dimensions(*s, subject_layout, subject_source.rgb ? &subject_source : nullptr,
                               rendered.prep.req.long_edge ? rendered.prep.req.long_edge : 4096u, approx_w, approx_h);
        rendered.gpu_local = spkhost::prepare_gpu_local_layers(
            rendered.prep.local_layers, approx_w, approx_h, subject_mask_cache_key(*s, subject_layout),
            subject_source.rgb ? &subject_source : nullptr, rendered.prep.req.local_layers,
            &rendered.pre_local.mask_ms, rendered.prep.req.process_version);
        if (!rendered.gpu_local && rendered.prep.req.process_version == ProcessVersion::Linear)
            throw HostError{"engine_error", "could not prepare local masks for process_version 2"};
    }
    check_cancelled();
    std::string error;
    if (!spk::view::render(s->handle, rendered.prep.req, rendered.v, error)) {
        check_cancelled();
        throw HostError{"engine_error", error};
    }
    log_node_timings(s->handle);
    check_cancelled();

    if (!rendered.prep.local_layers.empty() && !rendered.gpu_local) {
        rendered.local_transform = transform(rendered.prep.req.target_space, rendered.prep.req.target_space);
        rendered.mask_key = subject_mask_cache_key(*s, subject_layout);
        if (subject_source.rgb) {
            std::lock_guard<std::mutex> lock(s->subject_source_mutex);
            rendered.subject_source_rgb = std::move(s->subject_source_rgb);
            rendered.subject_source_w = s->subject_source_width;
            rendered.subject_source_h = s->subject_source_height;
        }
    }
    return rendered;
}

void pipeline_encode_export(ExportRendered& rendered) {
    Json r = finish_export_write(rendered, true);
    respond_ok(rendered.id, std::move(r));
    log_line(2, "request #" + std::to_string(rendered.id) + " " + rendered.method + " " +
                    std::to_string(ms_since(rendered.started)) + " ms (pipelined)");
}

bool is_pipelined_export(const Request& q) {
    if (!g_export_pipeline) return false;
    if (q.method != "export_frame" && q.method != "export_cineon") return false;
    if (!optional_string(q.params, "session").empty()) return false;
    const std::string src = optional_string(q.params, "source_path");
    if (src.empty() || q.params.has("pair")) return false;
    return !pair_path(utf8_path(src));
}

bool is_cpu_pool_request(const Request& q) {
    if (!g_cpu_pool) return false;
    if (q.method == "probe") return true;
    if (q.method == "thumbnail") {
        const std::string path = optional_string(q.params, "path");
        return !path.empty() && !pair_path(utf8_path(path));
    }
    return false;
}

void worker() {
    auto last_active = Clock::now();
    bool idle_trimmed = false;
    auto trim_if_idle = [&] {
        std::lock_guard<std::timed_mutex> gpu_lock(g_gpu_mutex);
        if (!idle_trimmed && (Clock::now() - last_active >= std::chrono::seconds(5) || memory_pressure())) {
            const auto freed = spk::view::trim_idle_memory(g.engine);
            log_line(2, "idle memory trim: " + std::to_string(freed) + " device scratch bytes");
            if (g.engine && !spk_device_lost(g.engine)) spk_engine_persist_caches(g.engine);
            idle_trimmed = true;
        }
        const size_t ai_freed = memory_pressure()
            ? spkhost::ai::AiRuntime::instance().unload_all()
            : spkhost::ai::AiRuntime::instance().unload_idle();
        if (ai_freed > 0) {
            log_line(1, "idle AI unload: released " + std::to_string(ai_freed) + " session(s)");
        }
    };
    for (;;) {
        Request q;
        {
            std::unique_lock<std::mutex> lock(g_queue_mutex);
            if (!g_queue_cv.wait_for(lock, std::chrono::seconds(1), [] { return g_queue_closed || !g_queue.empty(); })) {
                lock.unlock();
                try { trim_if_idle(); }
                catch (const std::exception& e) { log_line(1, std::string("idle memory trim failed: ") + e.what()); }
                continue;
            }
            if (g_queue.empty()) return;
            q = std::move(g_queue.front());
            g_queue.pop_front();
        }
        const auto t0 = Clock::now();
        try {
            std::lock_guard<std::timed_mutex> gpu_lock(g_gpu_mutex);
            if (!idle_trimmed && (Clock::now() - last_active >= std::chrono::seconds(5) || memory_pressure())) {
                const auto freed = spk::view::trim_idle_memory(g.engine);
                log_line(2, "idle memory trim: " + std::to_string(freed) + " device scratch bytes");
                idle_trimmed = true;
            }
            if (memory_pressure()) {
                spk::view::trim_idle_memory(g.engine);
                g_prefetch.clear_if_pressure();
                spkhost::ai::AiRuntime::instance().unload_all();
            }
            apply_profile_roots(q.params);
            dispatch(q);
        } catch (...) {
            dispatch_error(q.id, std::current_exception());
        }
        // A successful request cannot latch a loss, but a loss recorded while
        // this one waited must end the process rather than the next request.
        exit_if_device_lost();
        // Diagnostics polling must not keep a frame-sized pool alive forever.
        const bool metadata_only = q.method == "memory_report" || q.method == "hello" ||
            q.method == "capabilities" || q.method == "params_schema" || q.method == "print_lut_catalog" ||
            q.method == "get_params" || q.method == "progress" || q.method == "overscan_geometry";
        if (!metadata_only) {
            last_active = Clock::now();
            idle_trimmed = false;
        }
    }
}

void handle_cancel(const Request& q) {
    const std::string session = q.params.at("session").as_string();
    const std::string progress = q.params.at("progress_id").as_string();
    bool running = false;
    {
        std::lock_guard<std::mutex> lock(g.cancel_mutex);
        running = g.running_active &&
            ((!session.empty() && (g.running_session == session || g.running_requested_session == session)) ||
             (session.empty() && !progress.empty())) &&
            (progress.empty() || g.running_progress == progress);
        if (running) g.running_cancelled = true;
        if (!running && !progress.empty()) {
            // Bounded FIFO (capacity 1024) evicts only the oldest stale entry.
            g.cancelled.insert({session, progress});
        }
        if (running) {
            // Keep the running identity stable until its actual engine session
            // receives cancellation, including exports using a private decode.
            std::lock_guard<std::mutex> sessions_lock(g.sessions_mutex);
            auto it = g.sessions.find(g.running_session);
            if (it != g.sessions.end() && it->second->handle) spk_cancel(it->second->handle, nullptr);
        }
    }
    Json r = Json::object();
    r.set("was_running", Json(running));
    respond_ok(q.id, std::move(r));
}

void persist_caches_before_exit() {
    std::unique_lock<std::timed_mutex> gpu_lock(g_gpu_mutex, std::chrono::seconds(2));
    if (!gpu_lock.owns_lock()) return;
    if (g.engine && !spk_device_lost(g.engine)) {
        spk_engine_persist_caches(g.engine);
    }
}

[[noreturn]] void quit(int code) {
    std::fflush(stdout);
    std::fflush(stderr);
    // The worker may be inside a render; the GPU driver and the OS reclaim
    // everything. Destroying the engine under a live render would race it.
    std::_Exit(code);
}

void reader() {
    for (;;) {
        uint8_t prefix[8];
        if (!read_exact(prefix, 8)) {
            log_line(1, "stdin closed; exiting");
            persist_caches_before_exit();
            quit(0);
        }
        uint32_t h = 0, p = 0;
        for (int i = 0; i < 4; ++i) { h |= uint32_t(prefix[i]) << (8 * i); p |= uint32_t(prefix[4 + i]) << (8 * i); }
        constexpr uint32_t kMaxPayload = 512u << 20;
        if (h > kMaxHeader) { log_line(0, "header length " + std::to_string(h) + " exceeds bound; exiting"); quit(2); }
        if (p > kMaxPayload) { log_line(0, "payload length " + std::to_string(p) + " exceeds bound; exiting"); quit(2); }
        std::string text(h, '\0');
        Request q;
        q.payload.resize(p);
        if (!read_exact(text.data(), h) || (p && !read_exact(q.payload.data(), p))) {
            log_line(0, "stdin closed inside a frame; exiting");
            quit(2);
        }
        Json header;
        std::string error;
        if (!Json::parse(text, header, error) || !header.is_object()) {
            const std::string detail = error.empty()
                ? "unparsable request header"
                : "unparsable request header: " + error;
            log_line(0, detail);
            respond_error(0, "bad_request", detail);
            continue;
        }
        q.id = uint32_t(header.at("id").as_double(0));
        q.method = header.at("method").as_string();
        if (header.at("params").is_object()) q.params = header.at("params");
        if (q.method.empty()) { respond_error(q.id, "bad_request", "missing method"); continue; }
        // Validate before either the interactive or pipelined dispatcher can
        // open a source, mutate a session, or write an export destination.
        if (q.params.has("process_version")) {
            try {
                (void)request_process_version(q.params);
            } catch (const HostError& error) {
                respond_error(q.id, error.code, error.message);
                continue;
            }
        }
        if (q.method == "ping") { respond_ok(q.id, Json::object()); continue; }
        if (q.method == "cancel") {
            try { handle_cancel(q); } catch (const std::exception& e) { respond_error(q.id, "internal", e.what()); }
            continue;
        }
        if (q.method == "prefetch") {
            if (g_pipeline_enabled) {
                respond_error(q.id, "unsupported", "prefetch is unavailable on pipeline worker hosts");
                continue;
            }
            try {
                const Json& items = q.params.at("items");
                if (!items.is_array()) throw HostError{"bad_request", "items must be an array"};
                std::vector<PrefetchManager::Target> targets;
                for (const Json& item : items.items()) {
                    if (!item.is_object()) throw HostError{"bad_request", "prefetch item must be an object"};
                    const fs::path path = utf8_path(require_string(item, "path"));
                    const DecodeOptions opts = decode_options(item.at("decode"));
                    targets.push_back({path, opts});
                }
                const size_t queued = g_prefetch.set_targets(std::move(targets));
                Json res = Json::object();
                res.set("queued", number(double(queued)));
                respond_ok(q.id, std::move(res));
            } catch (const HostError& e) {
                respond_error(q.id, e.code, e.message);
            } catch (const std::exception& e) {
                respond_error(q.id, "internal", e.what());
            }
            continue;
        }
        if (q.method == "shutdown") {
            persist_caches_before_exit();
            respond_ok(q.id, Json::object());
            log_line(1, "shutdown requested");
            quit(0);
        }
        if (is_pipelined_export(q)) {
            const uint32_t id = q.id;
            g_export_pipeline->submit(id, std::move(q));
            continue;
        }
        if (is_cpu_pool_request(q)) {
            const uint32_t id = q.id;
            g_cpu_pool->submit(id, std::move(q));
            continue;
        }
        {
            std::lock_guard<std::mutex> lock(g_queue_mutex);
            g_queue.push_back(std::move(q));
        }
        g_queue_cv.notify_one();
    }
}


void usage() {
    std::fprintf(stderr,
                 "usage: clearroll-host --resources <engine-resources-dir> [--device <index>] "
                 "[--log-level error|info|debug] [--pipeline]\n"
                 "Speaks desktop/HOST-PROTOCOL.md on stdin/stdout.\n");
}

}  // namespace

int main(int argc, char** argv) {
    set_binary_stdio();
    const std::vector<std::string> args = utf8_args(argc, argv);
#ifdef SPK_LAYER2_SPIKE
    if (args.size() == 3 && args[1] == "--layer2-spike")
        return run_layer2_spike(args[2]);
    if (args.size() == 3 && args[1] == "--layer2-linear-probe")
        return run_layer2_linear_probe(args[2]);
#endif
    std::string resources;
    for (size_t i = 1; i < args.size(); ++i) {
        const std::string& a = args[i];
        const bool has_value = i + 1 < args.size();
        if (a == "--resources" && has_value) resources = args[++i];
        else if (a == "--device" && has_value) set_env("SPEKTRAFILM_VULKAN_DEVICE", args[++i]);
        else if (a == "--pipeline") g_pipeline_enabled = true;
        else if (a == "--log-level" && has_value) {
            const std::string& v = args[++i];
            g_log_level = v == "error" ? 0 : v == "debug" ? 2 : 1;
        } else if (a == "--version") {
            std::printf("clearroll-host %s (%s)\n", CLEARROLL_HOST_VERSION, spk_build_info());
            return 0;
        } else if (a == "--help" || a == "-h") {
            usage();
            return 0;
        } else {
            usage();
            return 2;
        }
    }
    // Default: beside the executable, as build/host-<os>-x64/ stages it.
    if (resources.empty()) resources = path_utf8(executable_dir(argv[0]) / "engine");
    g.resources = utf8_path(resources);
    spkhost::configure_subject_segmenter(path_utf8(g.resources));
    {
#ifdef _WIN32
        constexpr const char* kWorkerName = "clearroll-inpaint-worker.exe";
#else
        constexpr const char* kWorkerName = "clearroll-inpaint-worker";
#endif
        std::error_code ec;
        const fs::path beside_exe = executable_dir(argv[0]) / kWorkerName;
        const fs::path beside_res = g.resources.parent_path() / kWorkerName;
        if (fs::is_regular_file(beside_exe, ec)) {
            spkhost::ai::AiRuntime::instance().configure_smart_worker(path_utf8(beside_exe));
        } else if (fs::is_regular_file(beside_res, ec)) {
            spkhost::ai::AiRuntime::instance().configure_smart_worker(path_utf8(beside_res));
        }
    }
    if (const char* cache_env = std::getenv("CLEARROLL_RETOUCH_CACHE_DIR")) {
        if (*cache_env) g.retouch_cache.set_root_dir(cache_env);
    }
    lens_database(g.resources / "lensfun" / "version_2");
    const auto t0 = Clock::now();
    g.engine = spk_engine_create(resources.c_str(), nullptr);
    if (!g.engine) {
        g.engine_error = spk_last_error(nullptr);
        log_line(0, "engine did not start: " + g.engine_error);
    } else {
        std::error_code ec;
        const auto shader_dir = g.resources / "vulkan";
        g.linear_view_available = fs::is_regular_file(shader_dir / "spk_view_grade_linear.spv", ec) &&
                                  fs::is_regular_file(shader_dir / "spk_view_local_linear.spv", ec);
        Json caps = parse_json(spk_capabilities(g.engine));
        log_line(1, "engine up in " + std::to_string(int(ms_since(t0))) + " ms on " +
                        caps.at("backend").at("gpu").as_string() + " (" +
                        caps.at("backend").at("math_mode").as_string() + ")");
    }
    g_shm.open_from_env();
    const size_t cpu_workers = g_pipeline_enabled
        ? 2u
        : std::clamp<size_t>(std::thread::hardware_concurrency() / 4, 2u, 4u);
    g_cpu_pool = std::make_unique<spkhost::CpuWorkPool<Request>>(
        cpu_workers,
        [](Request& req) {
            std::vector<uint8_t> payload;
            Json r = req.method == "probe" ? m_probe(req) : m_thumbnail(req, payload);
            respond_ok(req.id, std::move(r), payload.data(), payload.size());
        },
        dispatch_error);
    if (g_pipeline_enabled) {
        g_export_pipeline = std::make_unique<BatchExportPipeline>(
            2, 2, 2,
            pipeline_decode_export,
            pipeline_gpu_export,
            pipeline_encode_export,
            dispatch_error);
        log_line(1, "pipelined batch mode enabled (2 decode, 1 GPU, 2 encode, " +
                        std::to_string(cpu_workers) + " cpu pool)");
    } else {
        g_prefetch.start();
        log_line(1, "interactive cpu pool enabled (" + std::to_string(cpu_workers) + " workers)");
    }
    std::thread work(worker);
    reader();   // never returns: exits through quit()
    work.join();
    return 0;
}
