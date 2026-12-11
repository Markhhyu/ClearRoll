#include "view_request.hpp"

#include <algorithm>
#include <cmath>
#include <cstdlib>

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
