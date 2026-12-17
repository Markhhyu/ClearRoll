#include "view_request.hpp"

#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <bit>
#include <cstring>

#include "pipeline/look_lut.hpp"

#include "host_context.hpp"
#include "rpc_common.hpp"

namespace spkhost::app {

spk::view::Request view_request(const HostContext& host, const Json& p, bool exporting,
                                ProcessVersion fallback) {
    spk::view::Request r;
    r.process_version = host.request_process_version(p, fallback);
    r.tier = exporting ? "full" : optional_string(p, "tier", "live");
    if (exporting) r.resize_filter = spk::view::ResizeFilter::Lanczos3;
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

// The desktop resolves an exact repository pin before dispatch. Only the
// resolved descriptor and little-endian RGB bytes cross the host boundary.
void bind_viewport(spk::view::Request& view, const Json& params, bool pair) {
    if (!params.has("viewport_roi")) return;
    const auto& roi = params.at("viewport_roi");
    if (view.tier != "full" || view.long_edge || view.export_intent || pair || !roi.is_object())
        throw HostError{"bad_request", "viewport_roi requires a native full display view"};
    auto coord = [&](const char* key, int lo) {
        const auto& v = roi.at(key);
        if (!v.is_number() || !(v.as_double() >= lo && v.as_double() <= 65536) ||
            v.as_double() != std::floor(v.as_double()))
            throw HostError{"bad_request", "invalid viewport_roi coordinate"};
        return uint32_t(v.as_double());
    };
    view.viewport = {coord("x",0),coord("y",0),coord("width",1),coord("height",1)};
}

void bind_look_lut(spk::view::Request& view, const Json& params,
                   const std::vector<uint8_t>& payload) {
    if (!params.has("look_lut")) {
        if (!payload.empty()) throw HostError{"bad_request", "unexpected image payload"};
        return;
    }
    const auto& meta = params.at("look_lut");
    const double edge = meta.at("size").as_double();
    const double strength = meta.at("strength").as_double(-1);
    if (view.process_version != ProcessVersion::Linear || view.cineon ||
        !(strength > 0 && strength <= 100) || float(strength) == 0 ||
        (edge != 17 && edge != 33 && edge != 65))
        throw HostError{"bad_request", "a resolved LUT requires PV2, a supported size and strength in (0,100]"};
    const auto n = static_cast<unsigned>(edge);
    if (payload.size() != 12u * n * n * n)
        throw HostError{"bad_request", "incorrect LUT payload length"};
    auto node = std::make_shared<spk::view::Lut3DNode>();
    node->size = n;
    node->strength = float(strength);
    node->input = require_string(meta, "input");
    node->output = require_string(meta, "output");
    try {
        node->encoding(node->input);
        node->encoding(node->output);
    } catch (const std::runtime_error& e) {
        throw HostError{"bad_request", e.what()};
    }
    const auto& lo = meta.at("domainMin").items();
    const auto& hi = meta.at("domainMax").items();
    if (lo.size() != 3 || hi.size() != 3) throw HostError{"bad_request", "missing LUT domain"};
    for (size_t i = 0; i < 3; ++i) {
        node->domain_min[i] = float(lo[i].as_double());
        node->domain_max[i] = float(hi[i].as_double());
        const float width = node->domain_max[i] - node->domain_min[i];
        if (!lo[i].is_number() || !hi[i].is_number() || !std::isfinite(width) || width <= 0)
            throw HostError{"bad_request", "invalid LUT domain"};
    }
    static_assert(sizeof(float) == 4 && std::endian::native == std::endian::little);
    node->rgb.resize(payload.size() / sizeof(float));
    std::memcpy(node->rgb.data(), payload.data(), payload.size());
    if (!std::all_of(node->rgb.begin(), node->rgb.end(), [](float v) { return std::isfinite(v); }))
        throw HostError{"bad_request", "non-finite LUT sample"};
    view.look = std::move(node);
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
void log_node_timings(spk_session* session) {
    if (!std::getenv("SPEKTRAFILM_NODE_TIMINGS")) return;
    char* reply = nullptr;
    if (spk_progress(session, nullptr, &reply) == SPK_OK && reply)
        log_line(1, "detailed engine progress: " + std::string(reply));
    if (reply) spk_string_free(reply);
}

} // namespace spkhost::app
