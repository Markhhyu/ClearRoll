// clearroll-host: the engine child process (desktop/HOST-PROTOCOL.md).
//
// The reader answers liveness, cancellation and shutdown requests directly.
// It routes editor work to the GPU worker, probe and thumbnail requests to
// the CPU pool, and eligible jobs to the optional batch export pipeline.
// RpcTransport owns wire framing and shared-memory responses.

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
#include <exception>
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
#include <dbghelp.h>
#endif

#include "cancel_queue.hpp"
#include "image_io.hpp"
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
#include "export_handlers.hpp"
#include "local_grade.hpp"
#include "host_context.hpp"
#include "mask_handlers.hpp"
#include "retouch_handlers.hpp"
#include "view_request.hpp"
#include "rpc_common.hpp"
#include "subject_rpc.hpp"
#include "rpc_handlers.hpp"
#include "rpc_router.hpp"
#include "rpc_transport.hpp"
#include "output.hpp"
#include "platform.hpp"

#ifdef SPK_LAYER2_SPIKE
int run_layer2_spike(const std::string& shaders);
int run_layer2_linear_probe(const std::string& shaders);
#endif
#include "spektrafilm/spk_engine.h"
#include "pipeline/view.hpp"
#include "pipeline/view_process.hpp"
#include "session_handlers.hpp"

using spk::Json;
namespace fs = std::filesystem;
using namespace spkhost;

namespace spkhost::app {

constexpr int kProtocol = 1;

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

spkhost::RpcTransport g_rpc(stdin, stdout);

using spk::view::ProcessVersion;

void respond_ok(uint32_t id, Json result, const void* payload = nullptr, size_t n = 0,
                spkhost::ShmSlotGuard* prewritten_shm = nullptr) {
    Json h = Json::object();
    h.set("id", number(id));
    h.set("ok", Json(true));
    h.set("result", std::move(result));
    g_rpc.write(std::move(h), payload, n, prewritten_shm);
}

void respond_error(uint32_t id, const std::string& code, const std::string& message,
                   const SubjectOutcome* subject = nullptr) {
    Json e = Json::object();
    e.set("code", str(code));
    e.set("message", str(message));
    if (subject && !subject->source.empty()) e.set("subject_ai", subject_result(*subject));
    Json h = Json::object();
    h.set("id", number(id));
    h.set("ok", Json(false));
    h.set("error", std::move(e));
    g_rpc.write(std::move(h));
    const int level = (code == "cancelled") ? 2 : 0;
    log_line(level, "request #" + std::to_string(id) + " failed: " + code + ": " + message);
}

void emit_event(Json event) { g_rpc.write(std::move(event)); }

// --- state ---------------------------------------------------------------------

HostContext g;

bool g_pipeline_enabled = false;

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

// Holds a spk_result and frees it.
// Pack engine pixels in the requested wire format.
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
    const OutputTransform& t = g.transform(source_space, target);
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

// --- methods -------------------------------------------------------------------

Json m_hello(const Request&) {
    Json r = Json::object();
    r.set("protocol", number(kProtocol));
    Json process_versions = Json::array();
    process_versions.push(number(int(ProcessVersion::Encoded)));
    if (g.linear_view_available) process_versions.push(number(int(ProcessVersion::Linear)));
    r.set("process_versions", std::move(process_versions));
    r.set("host_version", str(kHostVersion));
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
    caps.set("subject_ai", subject_contract());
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
    methods.push(str("mask_preview"));
    if (!g_pipeline_enabled) methods.push(str("prefetch"));
    if (g.linear_view_available) {
        methods.push(str("render_linear_print"));
        methods.push(str("sample_linear_print"));
        methods.push(str("prepare_linear_view"));
    }
    r.set("methods", std::move(methods));
    Json view_formats = Json::array(); view_formats.push(str("rgba8")); view_formats.push(str("rgba16"));
    r.set("view_formats", std::move(view_formats));
    // WP-3E: `optical_dodge_burn` advertises the print-side EV map on
    // render_view / render_linear_print / export_frame / render_proof. Absent
    // on an older host, the desktop hides the control and keeps the sidecar.
    Json view_options = Json::array(); view_options.push(str("no_film")); view_options.push(str("export_intent"));
    view_options.push(str("optical_dodge_burn"));
    r.set("view_options", std::move(view_options));
    Json frame_options = Json::array(); frame_options.push(str("no-film"));
    frame_options.push(str("instant-card"));
    frame_options.push(str("instant-paper"));
    frame_options.push(str("watermark-font"));
    r.set("frame_options", std::move(frame_options));
    Json spaces = Json::array();
    for (const auto& space : spk::param_schema::targetColorSpace) spaces.push(str(std::string(space.wire)));
    r.set("export_spaces", std::move(spaces));
    Json output_formats = Json::array();
    for (const auto& format : spk::param_schema::outputFormat) output_formats.push(str(std::string(format)));
    r.set("output_formats", std::move(output_formats));
    Json tiff_options = Json::array();
    tiff_options.push(str("lzw")); tiff_options.push(str("deflate")); tiff_options.push(str("preview-page"));
    r.set("tiff_options", std::move(tiff_options));
    r.set("export_pipeline", Json(g_pipeline_enabled));
    r.set("prefetch", Json(!g_pipeline_enabled));
    return r;
}

Json m_params_schema(const Request&) {
    g.need_engine();
    Json schema = parse_json(spk_params_schema(g.engine));
    schema.set("subject_ai", subject_contract());
    return schema;
}
Json m_print_lut_catalog(const Request&) { g.need_engine(); return parse_json(spk_print_lut_catalog(g.engine)); }

// RFC-013 §3: pay the per-stock-pair setup (tc_lut contraction, C_max
// bisection, every kernel's first pipeline state) while the user is not
// waiting for a frame. Idempotent; the desktop calls it when the chosen
// stock pair changes, and once at boot for the default pair.
Json m_warm_up(const Request& q) {
    g.need_engine();
    const std::string film = q.params.has("film_stock") ? require_string(q.params, "film_stock") : std::string();
    const std::string print = q.params.has("print_stock") ? require_string(q.params, "print_stock") : std::string();
    char* reply = nullptr;
    const spk_status st = spk_warm_up(g.engine, film.empty() ? nullptr : film.c_str(),
                                      print.empty() ? nullptr : print.c_str(), &reply);
    if (st != SPK_OK) { if (reply) spk_string_free(reply); g.engine_fail(st, "warm_up"); }
    return take_json(reply);
}


Json pair_display_info(const Session& s) {
    Json info=s.pair_info;
    char* reply=nullptr;const auto status=spk_overscan_geometry(s.handle,&reply);
    if(status!=SPK_OK){if(reply)spk_string_free(reply);g.engine_fail(status,"pair gate layout");}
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

Json m_render_linear_print(const Request& q, std::vector<uint8_t>& payload,
                           spkhost::ShmSlotGuard& prewritten_shm) {
    const auto s = g.find_session(q.params);
    auto req = view_request(g, q.params, false, s->process_version);
    if (req.process_version != ProcessVersion::Linear || req.tier != "live" || req.proof_long_edge || s->pair_source)
        throw HostError{"bad_request", "render_linear_print requires a single-frame PV2 live recipe"};
    req.capture_linear_print = true;
    req.pixel_sink = [](void* ctx, size_t bytes, size_t padded_bytes) {
        return static_cast<spkhost::ShmSlotGuard*>(ctx)->reserve(bytes, padded_bytes);
    };
    req.pixel_sink_ctx = &prewritten_shm;
    Running running(g, s->id, optional_string(q.params, "progress_id"));
    ensure_bayer_process_version(g, s, req.process_version);
    apply_snapshot(g, s, q.params, req.no_film);
    // WP-3E: the live print is the PV2 interaction path the WebGPU viewport
    // grades; the optical map still belongs to the print, so inject it here
    // before the engine renders.
    const Json* explicit_source_geometry =
        q.params.has("source_geometry") ? &q.params.at("source_geometry") : nullptr;
    const SubjectFrameLayout optical_layout =
        resolve_subject_frame_layout(*s, req, explicit_source_geometry);
    OpticalPrintExposureReport optical;
    sync_optical_print_exposure(g, *s, req, optical_layout, &optical);
    g.check_cancelled();
    spk::view::Result view;
    std::string error;
    if (!spk::view::render(s->handle, req, view, error)) {
        g.check_cancelled();
        throw HostError{"engine_error", error};
    }
    g.check_cancelled();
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
    result.set("optical_dodge_burn", optical_print_exposure_json(optical));
    return result;
}

// Layer 2's white-balance eyedropper. Returns the linear print pixel the
// viewport is already showing -- before Layer 2 and before the display
// transform -- so the front end can solve temperature/tint against the same
// image the user clicked. The sample is always the film print of the live
// tier, never a `no_film` decode, because the white-balance model inverts the
// print. It reuses the print `render_linear_print` left on the device, so a
// click after a viewport frame transfers one small patch instead of the frame.
Json m_sample_linear_print(const Request& q) {
    if (!g.linear_view_available)
        throw HostError{"unsupported", "sample_linear_print requires the PV2 linear viewport shaders"};
    std::shared_ptr<Session> s;
    try {
        s = g.find_session(q.params);
    } catch (const HostError& error) {
        // This method reports an unknown session as a bad request (its wire
        // contract); every other handler keeps `not_found` for a stale id.
        if (error.code == "not_found") throw HostError{"bad_request", error.message};
        throw;
    }
    if (s->pair_source)
        throw HostError{"unsupported", "sample_linear_print is unavailable for a half-frame pair"};
    const ProcessVersion version = g.request_process_version(q.params, s->process_version);
    if (version != ProcessVersion::Linear)
        throw HostError{"unsupported", "sample_linear_print requires a process_version 2 session"};

    const Json& xs = q.params.at("x");
    const Json& ys = q.params.at("y");
    const double x = xs.as_double(), y = ys.as_double();
    if (!xs.is_number() || !ys.is_number() || !std::isfinite(x) || !std::isfinite(y) ||
        x < 0 || x > 1 || y < 0 || y > 1)
        throw HostError{"bad_request",
                        "sample_linear_print: x and y must be normalized source coordinates between 0 and 1"};
    // A radius, not a patch size: 2 is the 5x5 mean the eyedropper solves from,
    // 0 the single nearest pixel, and 8 the 17x17 ceiling.
    uint32_t radius = 2;
    const Json& rs = q.params.at("radius");
    if (!rs.is_null()) {
        const double r = rs.as_double();
        if (!rs.is_number() || !std::isfinite(r) || r < 0 || r > 8 || r != std::trunc(r))
            throw HostError{"bad_request",
                            "sample_linear_print: radius must be a whole number of pixels between 0 and 8"};
        radius = uint32_t(r);
    }

    // Bind the sample to the requested decoded source: a PV2 request on a
    // session whose Bayer source is still PV1 re-decodes it first, the same
    // way render_view does for an explicit process_version. Refusals above
    // must leave the session untouched.
    ensure_bayer_process_version(g, s, version);

    spk::view::Request req;
    req.process_version = version;
    req.tier = "live";      // the tier the linear viewport captures, so the print is shared
    req.target_space = "sRGB";  // unused by the sample; render() still validates it
    req.sample_linear_print = true;
    req.sample_x = x;
    req.sample_y = y;
    req.sample_radius = radius;
    const auto started = Clock::now();
    Running running(g, s->id, optional_string(q.params, "progress_id"));
    g.check_cancelled();
    spk::view::Result view;
    std::string error;
    if (!spk::view::render(s->handle, req, view, error)) {
        g.check_cancelled();
        throw HostError{"engine_error", error};
    }
    g.check_cancelled();
    log_line(2, "sample_linear_print at " + std::to_string(x) + "," + std::to_string(y) + " radius " +
                    std::to_string(radius) + " of a " + std::to_string(view.width) + "x" +
                    std::to_string(view.height) + " print in " + std::to_string(ms_since(started)) + " ms");
    Json rgb = Json::array();
    for (const double value : view.sample_rgb) rgb.push(number(value));
    Json result = Json::object();
    result.set("rgb", std::move(rgb));
    result.set("width", number(view.width));
    result.set("height", number(view.height));
    result.set("radius", number(view.sample_radius));
    if (q.params.has("process_version")) result.set("process_version", number(int(version)));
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
    const auto s = g.find_session(q.params);
    auto req = view_request(g, q.params, false, s->process_version);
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
    Running running(g, s->id, optional_string(q.params, "progress_id"));
    ensure_bayer_process_version(g, s, req.process_version);
    apply_snapshot(g, s, q.params, req.no_film);
    LocalPassTiming timing;
    prepare_view_local(s, q.params, local_layers, req, timing);
    g.check_cancelled();
    // prepare_linear_view only serves PV2, whose shader strides 32 floats.
    const auto packed = spk::view::pack_local_layers(req.local_layers, true);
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
        g.engine_fail(status, "prepare linear viewport display transform");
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
        if (step.resize) obj.set("resize_filter", str("mitchell"));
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
    auto s = g.find_session(q.params);
    auto req = view_request(g, q.params, false, s->process_version);
    bind_look_lut(req, q.params, q.payload);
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
    Running running(g, s->id, optional_string(q.params, "progress_id"));
    ensure_bayer_process_version(g, s, req.process_version);
    apply_snapshot(g, s, q.params, req.no_film);
    LocalPassTiming local;
    const auto [subject_layout, subject_source, gpu_local] = prepare_view_local(s, q.params, local_layers, req, local);
    // Check cancellation after subject segmentation so a cancel that arrived
    // during BiRefNet/ISNet aborts immediately before starting Vulkan render.
    g.check_cancelled();
    // WP-3E: rasterise/inject the print-side optical map after the frame's
    // parameters and subject source are in place, before the print runs.
    OpticalPrintExposureReport optical;
    sync_optical_print_exposure(g, *s, req, subject_layout, &optical);
    if (prewritten_shm && (local_layers.empty() || gpu_local)) {
        req.pixel_sink = [](void* ctx, size_t bytes, size_t padded_bytes) -> uint8_t* {
            return static_cast<spkhost::ShmSlotGuard*>(ctx)->reserve(bytes, padded_bytes);
        };
        req.pixel_sink_ctx = prewritten_shm;
    }
    spk::view::Result v;
    std::string error;
    if (!spk::view::render(s->handle, req, v, error)) {
        g.check_cancelled(); throw HostError{"engine_error", error};
    }
    log_node_timings(s->handle);
    g.check_cancelled();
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
            grade_rgba_pixels(g.transform(output_space, output_space), local_layers, v.width, v.height,
                              req.rgba16, payload, subject_mask_cache_key(*s, subject_layout),
                              subject_source.rgb ? &subject_source : nullptr, &local);
        }
    }
    Json timings = view_timings(v, ms_since(started));
    timings.set("render", number(render_ms));
    timings.set("optical_dodge_burn", number(optical.ms));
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
    r.set("optical_dodge_burn", optical_print_exposure_json(optical));
    return r;
}

Json m_render_source(const Request& q, std::vector<uint8_t>& payload) {
    auto s = g.find_session(q.params);
    const ProcessVersion current = s->bayer_process_version.value_or(s->process_version);
    const auto req = view_request(g, q.params, false, current);
    if (s->pair_source && req.process_version != ProcessVersion::Encoded)
        throw HostError{"unsupported", "render_source is unavailable for a half-frame pair in process_version 2"};
    // An explicit version selects the decoded source just like render_view:
    // render_source must never answer with another version's decode.
    ensure_bayer_process_version(g, s, req.process_version);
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
    r.set("process_version", number(int(req.process_version)));
    payload = std::move(v.pixels); return r;
}

Json m_pick_neutral(const Request& q) {
    auto s = g.find_session(q.params);
    const Json& x = q.params.at("x"); const Json& y = q.params.at("y");
    if (!x.is_number() || !y.is_number()) throw HostError{"bad_request", "x and y must be normalized source coordinates"};
    const ProcessVersion source_version = q.params.has("process_version")
        ? g.request_process_version(q.params)
        : s->bayer_process_version.value_or(s->process_version);
    if (s->pair_source && source_version != ProcessVersion::Encoded)
        throw HostError{"unsupported", "neutral picking is unavailable for a half-frame pair in process_version 2"};
    std::string side;
    if (s->pair_source) {
        side=optional_string(q.params,"side");
        if(side!="left"&&side!="right")throw HostError{"bad_request","pair neutral picking requires left or right side"};
        const size_t i=side=="left"?0:1;
        const auto& gate=s->pair_info.at("gates").items().at(i);
        // The GPU samples a 5x5 source patch. Keep the entire patch in this
        // hole, away from the black film gap and the neighbouring exposure.
        const double px=std::floor(x.as_double()*s->width),py=std::floor(y.as_double()*s->height);
        const double gx=std::round(gate.at("x").as_double()*s->width),gy=std::round(gate.at("y").as_double()*s->height);
        const double gw=std::round(gate.at("width").as_double()*s->width),gh=std::round(gate.at("height").as_double()*s->height);
        if(!std::isfinite(px)||!std::isfinite(py)||px-2<gx||py-2<gy||px+2>=gx+gw||py+2>=gy+gh)
            throw HostError{"bad_request","neutral pick must lie inside the selected pair hole, away from its edge"};
    }
    if (q.params.has("process_version")) ensure_bayer_process_version(g, s, source_version);
    const size_t pair_index = side == "right" ? 1 : 0;
    const auto* raw = s->pair_source ? &s->pair_raw_metadata[pair_index] : &s->raw_metadata;
    const double gain = s->pair_source ? s->pair_gains[pair_index] : 1.0;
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
    r.set("process_version", number(int(source_version)));
    return r;
}

Json m_solve(const Request& q) {
    auto s = g.find_session(q.params);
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
    if (st != SPK_OK) g.engine_fail(st, "solve");
    return take_json(reply);
}

std::string tier_of(const Json& params, const char* fallback) {
    const std::string tier = optional_string(params, "tier", fallback);
    if (tier != "live" && tier != "preview" && tier != "full") throw HostError{"bad_request", "tier must be live, preview or full"};
    return tier;
}

Json m_render(const Request& q, std::vector<uint8_t>& payload) {
    auto s = g.find_session(q.params);
    const std::string tier = tier_of(q.params, "preview");
    const bool want_reprint = q.params.at("reprint").as_bool(false);
    const std::string progress_id = optional_string(q.params, "progress_id");
    Running running(g, s->id, progress_id);
    ensure_bayer_process_version(g, s, s->process_version);
    progress_event(*s, progress_id, 0.0, "render");
    const auto t0 = Clock::now();
    EngineRenderResult result;
    bool reprinted = false;
    spk_status st = SPK_ERR_USER;
    if (want_reprint) {
        st = spk_reprint(s->handle, tier.c_str(), &result.r);
        reprinted = st == SPK_OK;
        if (st == SPK_ERR_CANCELLED) g.engine_fail(st, "reprint");
    }
    if (!reprinted) {
        result.r = spk_result{};
        st = spk_render(s->handle, tier.c_str(), &result.r);
        if (st != SPK_OK) g.engine_fail(st, "render");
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
    auto s = g.find_session(q.params);
    apply_snapshot(g, s, q.params);
    const Json& request = q.params.at("request");
    const std::string text = request.is_object() ? request.dump() : std::string();
    char* reply = nullptr;
    const spk_status st = spk_scene_latitude(s->handle, text.empty() ? nullptr : text.c_str(), &reply);
    if (st != SPK_OK) g.engine_fail(st, "scene_latitude");
    return take_json(reply);
}

Json m_overscan_geometry(const Request& q) {
    auto s = g.find_session(q.params, false);
    char* reply = nullptr;
    const spk_status st = spk_overscan_geometry(s->handle, &reply);
    if (st != SPK_OK) g.engine_fail(st, "overscan_geometry");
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
    auto s = g.find_session(q.params);
    const std::string stock = require_string(q.params, "print_stock");
    const std::string tier = tier_of(q.params, "preview");
    const std::string space = lut_output_space(stock);
    EngineRenderResult result;
    char* reply = nullptr;
    const spk_status st = spk_preview_stock_lut(s->handle, stock.c_str(), tier.c_str(), &result.r, &reply);
    if (st != SPK_OK) { if (reply) spk_string_free(reply); g.engine_fail(st, "preview_stock_lut"); }
    Json info = take_json(reply);
    Json image;
    package_pixels(result.r, space, q.params, image, payload);
    Json r = Json::object();
    r.set("image", std::move(image));
    r.set("lut", std::move(info));
    return r;
}

Json m_progress(const Request& q) {
    auto s = g.find_session(q.params, false);
    const std::string id = optional_string(q.params, "engine_progress_id");
    char* reply = nullptr;
    const spk_status st = spk_progress(s->handle, id.empty() ? nullptr : id.c_str(), &reply);
    if (st != SPK_OK) g.engine_fail(st, "progress");
    return take_json(reply);
}

void dispatch(const Request& q, const RpcMethod& method) {
    RpcOutput output(&g_rpc.shared_memory());
    const auto started = Clock::now();
    log_line(2, "request #" + std::to_string(q.id) + " " + q.method + " start");
    SubjectRequest subject;
    Json result;
    try {
        result = method.invoke(g, q, output);
    } catch (const HostError& error) {
        respond_error(q.id, error.code, error.message, &subject.outcome());
        return;
    }
    if (!subject.outcome().source.empty() && result.is_object())
        result.set("subject_ai", subject_result(subject.outcome()));
    subject.commit();
    respond_ok(q.id, std::move(result), output.payload.data(), output.payload.size(), &output.prewritten);
    log_line(2, "request #" + std::to_string(q.id) + " " + q.method + " " + std::to_string(ms_since(started)) + " ms");
}

// --- threads ---------------------------------------------------------------------

std::mutex g_queue_mutex;
std::condition_variable g_queue_cv;
std::deque<Request> g_queue;
bool g_queue_closed = false;

// Profile roots are part of a render request, not the reader thread's
// shared state. Missing or empty roots mean bundled profiles only.
// --- device loss ---------------------------------------------------------------
// A lost Vulkan device is terminal for this process: the engine latches it and
// refuses every later allocation, transfer and render. Exiting is how the app
// recovers -- the desktop already supervises this sidecar, restarts it (three
// times within two minutes) and re-opens the frame once a new host is ready.
// Staying alive would answer every request with the same engine_error until the
// user restarted the engine by hand.
constexpr int kExitDeviceLost = 3;
constexpr int kExitTerminate = 5;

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

// --- fatal-error reporting -----------------------------------------------------
// A process that dies without a word is indistinguishable from "the host closed
// the pipe" for a client: the desktop supervises this sidecar, and the Python
// harnesses read stdout and classify a short read as EOF. Report the exception
// code and faulting address (Windows) and the active C++ exception on stderr
// before the process dies, so a death leaves evidence instead of a bare EOF.
// The existing exit codes stay distinct: 0/2/3 unchanged; a terminate is 5.
// A hardware fault keeps the OS/WER handling (EXCEPTION_CONTINUE_SEARCH), so a
// configured crash dump still lands; the exit code is the exception code.
[[noreturn]] void report_terminate() {
    std::string message = "no active exception";
    if (const std::exception_ptr active = std::current_exception()) {
        try {
            std::rethrow_exception(active);
        } catch (const std::exception& e) {
            message = e.what();
        } catch (...) {
            message = "non-standard exception";
        }
    }
    std::fprintf(stderr, "clearroll-host fatal: std::terminate (%s); exiting\n", message.c_str());
    std::fflush(stderr);
    std::fflush(stdout);
    std::_Exit(kExitTerminate);
}

#ifdef _WIN32
// Best-effort minidump entry for the next occurrence: only when the caller asks
// for one (CLEARROLL_HOST_CRASH_DUMP_DIR), so a crash loop cannot fill a disk.
// dbghelp is loaded at crash time instead of being imported: the desktop
// package's DLL allow-list (build-windows.ps1) admits only system DLLs, and a
// static import would put dbghelp.dll in the import table of every launch.
void write_crash_dump(EXCEPTION_POINTERS* info) {
    wchar_t directory[1024] = {};
    const DWORD length =
        GetEnvironmentVariableW(L"CLEARROLL_HOST_CRASH_DUMP_DIR", directory, 1024);
    if (length == 0 || length >= 1024) return;
    SYSTEMTIME now{};
    GetLocalTime(&now);
    wchar_t path[1400] = {};
    _snwprintf(path, 1400,
               L"%ls\\clearroll-host-%lu-%04u%02u%02u-%02u%02u%02u.dmp", directory,
               GetCurrentProcessId(), now.wYear, now.wMonth, now.wDay, now.wHour,
               now.wMinute, now.wSecond);
    HANDLE file = CreateFileW(path, GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS,
                              FILE_ATTRIBUTE_NORMAL, nullptr);
    if (file == INVALID_HANDLE_VALUE) return;
    using mini_dump_write_dump = BOOL(WINAPI*)(HANDLE, DWORD, HANDLE, MINIDUMP_TYPE,
                                                PMINIDUMP_EXCEPTION_INFORMATION,
                                                PMINIDUMP_USER_STREAM_INFORMATION,
                                                PMINIDUMP_CALLBACK_INFORMATION);
    HMODULE dbghelp = LoadLibraryW(L"dbghelp.dll");
    if (!dbghelp) {
        CloseHandle(file);
        return;
    }
    const auto write_dump = reinterpret_cast<mini_dump_write_dump>(
        reinterpret_cast<void*>(GetProcAddress(dbghelp, "MiniDumpWriteDump")));
    if (!write_dump) {
        FreeLibrary(dbghelp);
        CloseHandle(file);
        return;
    }
    MINIDUMP_EXCEPTION_INFORMATION exception{};
    exception.ThreadId = GetCurrentThreadId();
    exception.ExceptionPointers = info;
    exception.ClientPointers = FALSE;
    write_dump(GetCurrentProcess(), GetCurrentProcessId(), file, MiniDumpNormal,
               info ? &exception : nullptr, nullptr, nullptr);
    FreeLibrary(dbghelp);
    CloseHandle(file);
}

LONG WINAPI report_unhandled_exception(EXCEPTION_POINTERS* info) {
    const unsigned long code =
        info && info->ExceptionRecord ? info->ExceptionRecord->ExceptionCode : 0ul;
    const void* address = info && info->ExceptionRecord ? info->ExceptionRecord->ExceptionAddress
                                                        : nullptr;
    std::fprintf(stderr,
                 "clearroll-host fatal: unhandled exception 0x%08lx at %p; "
                 "handing to the system crash handler\n",
                 code, address);
    std::fflush(stderr);
    std::fflush(stdout);
    write_crash_dump(info);
    return EXCEPTION_CONTINUE_SEARCH;
}
#endif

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

std::unique_ptr<spkhost::CpuWorkPool<Request>> g_cpu_pool;

void worker() {
    auto last_active = Clock::now();
    bool idle_trimmed = false;
    auto trim_if_idle = [&] {
        std::lock_guard<std::timed_mutex> gpu_lock(g.gpu_mutex);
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
        const auto& method = find_rpc_method(q.method);
        try {
            std::lock_guard<std::timed_mutex> gpu_lock(g.gpu_mutex);
            if (!idle_trimmed && (Clock::now() - last_active >= std::chrono::seconds(5) || memory_pressure())) {
                const auto freed = spk::view::trim_idle_memory(g.engine);
                log_line(2, "idle memory trim: " + std::to_string(freed) + " device scratch bytes");
                idle_trimmed = true;
            }
            if (memory_pressure()) {
                spk::view::trim_idle_memory(g.engine);
                trim_session_prefetch();
                spkhost::ai::AiRuntime::instance().unload_all();
            }
            g.apply_profile_roots(q.params);
            dispatch(q, method);
        } catch (...) {
            dispatch_error(q.id, std::current_exception());
        }
        // A successful request cannot latch a loss, but a loss recorded while
        // this one waited must end the process rather than the next request.
        exit_if_device_lost();
        // Diagnostics polling must not keep a frame-sized pool alive forever.
        if (method.lane != RpcLane::Metadata) {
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
    std::unique_lock<std::timed_mutex> gpu_lock(g.gpu_mutex, std::chrono::seconds(2));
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
        Request q;
        std::string error;
        switch (g_rpc.read(q, error)) {
        case RequestStatus::Eof:
            log_line(1, "stdin closed; exiting");
            persist_caches_before_exit();
            quit(0);
        case RequestStatus::Fatal:
            log_line(0, error);
            quit(2);
        case RequestStatus::BadHeader:
            log_line(0, error);
            respond_error(0, "bad_request", error);
            continue;
        case RequestStatus::Ready:
            break;
        }
        if (q.method.empty()) { respond_error(q.id, "bad_request", "missing method"); continue; }
        // Validate before either the interactive or pipelined dispatcher can
        // open a source, mutate a session, or write an export destination.
        if (q.params.has("process_version")) {
            try {
                (void)g.request_process_version(q.params);
            } catch (const HostError& error) {
                respond_error(q.id, error.code, error.message);
                continue;
            }
        }
        const auto lane = select_rpc_lane(find_rpc_method(q.method), q, bool(g_cpu_pool), batch_export_available());
        if (lane == RpcLane::Ping) { respond_ok(q.id, Json::object()); continue; }
        if (lane == RpcLane::Cancel) {
            try { handle_cancel(q); } catch (const std::exception& e) { respond_error(q.id, "internal", e.what()); }
            continue;
        }
        if (lane == RpcLane::Prefetch) {
            if (g_pipeline_enabled) {
                respond_error(q.id, "unsupported", "prefetch is unavailable on pipeline worker hosts");
                continue;
            }
            try {
                respond_ok(q.id, request_session_prefetch(q));
            } catch (const HostError& e) {
                respond_error(q.id, e.code, e.message);
            } catch (const std::exception& e) {
                respond_error(q.id, "internal", e.what());
            }
            continue;
        }
        if (lane == RpcLane::Shutdown) {
            persist_caches_before_exit();
            respond_ok(q.id, Json::object());
            log_line(1, "shutdown requested");
            quit(0);
        }
        if (lane == RpcLane::ExportFrame || lane == RpcLane::ExportCineon) {
            submit_batch_export(std::move(q));
            continue;
        }
        if (lane == RpcLane::Probe || lane == RpcLane::Thumbnail) {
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

} // namespace spkhost::app

int main(int argc, char** argv) {
    using namespace spkhost::app;
    set_binary_stdio();
    // WP-3I t16: make a fatal death diagnosable (see report_terminate()).
    std::set_terminate(report_terminate);
#ifdef _WIN32
    SetUnhandledExceptionFilter(report_unhandled_exception);
#endif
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
            std::printf("clearroll-host %s (%s)\n", kHostVersion, spk_build_info());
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
    g_rpc.shared_memory().open_from_env();
    const size_t cpu_workers = g_pipeline_enabled
        ? 2u
        : std::clamp<size_t>(std::thread::hardware_concurrency() / 4, 2u, 4u);
    g_cpu_pool = std::make_unique<spkhost::CpuWorkPool<Request>>(
        cpu_workers,
        [](Request& req) {
            RpcOutput output;
            Json result = find_rpc_method(req.method).invoke(g, req, output);
            respond_ok(req.id, std::move(result), output.payload.data(), output.payload.size());
        },
        dispatch_error);
    if (g_pipeline_enabled) {
        start_batch_export(g, [](uint32_t id, Json result) { respond_ok(id, std::move(result)); }, dispatch_error);
        log_line(1, "pipelined batch mode enabled (2 decode, 1 GPU, 2 encode, " +
                        std::to_string(cpu_workers) + " cpu pool)");
    } else {
        start_session_prefetch();
        log_line(1, "interactive cpu pool enabled (" + std::to_string(cpu_workers) + " workers)");
    }
    std::thread work(worker);
    reader();   // never returns: exits through quit()
    work.join();
    return 0;
}
