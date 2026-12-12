// optical_dodge_burn.cpp -- WP-3E print-side dodge/burn grid (see the header).

#include "optical_dodge_burn.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstring>

namespace spkhost {

bool dodge_burn_active(const std::vector<LocalLayer>& layers) {
    for (const LocalLayer& layer : layers)
        if (layer.enabled && layer.exposure_ev != 0.0) return true;
    return false;
}

bool dodge_burn_has_subject(const std::vector<LocalLayer>& layers) {
    for (const LocalLayer& layer : layers) {
        if (!layer.enabled || layer.exposure_ev == 0.0) continue;
        if (layer.kind == 2) return true;
        for (const LocalComponent& component : layer.components)
            if (component.op != 0 && component.kind == 2) return true;
    }
    return false;
}

uint32_t dodge_burn_tier_long_edge(const char* tier, uint32_t source_long_edge,
                                   uint32_t preview_long_edge) {
    uint32_t edge = 0;
    if (tier && std::strcmp(tier, "live") == 0) {
        edge = preview_long_edge > 0 ? preview_long_edge : kDodgeBurnDefaultPreviewEdge;
    } else if (tier && std::strcmp(tier, "preview") == 0) {
        edge = 3400;
    } else if (tier && std::strcmp(tier, "full") == 0) {
        edge = source_long_edge;
    }
    if (edge == 0) edge = kDodgeBurnMaxGridEdge;
    return std::min(edge, kDodgeBurnMaxGridEdge);
}

int dodge_burn_tier_index(const char* tier) {
    if (tier && std::strcmp(tier, "live") == 0) return 0;
    if (tier && std::strcmp(tier, "preview") == 0) return 1;
    if (tier && std::strcmp(tier, "full") == 0) return 2;
    return -1;
}

std::string dodge_burn_grid_key(const std::string& layers_json, const std::string& subject_tag,
                                uint32_t gw, uint32_t gh) {
    std::string key;
    key.reserve(layers_json.size() + subject_tag.size() + 32);
    key += layers_json;
    key += '\x1f';
    key += subject_tag;
    key += '\x1f';
    key += std::to_string(gw);
    key += 'x';
    key += std::to_string(gh);
    return key;
}

bool prepare_dodge_burn_map(const std::vector<LocalLayer>& layers, const SubjectMask& subject,
                            uint32_t gw, uint32_t gh, const std::string& layers_json,
                            const std::string& subject_tag, const PrintExposureMapState& state,
                            DodgeBurnMapPlan& plan, std::string& error, double* raster_ms) {
    plan = DodgeBurnMapPlan{};
    if (raster_ms) *raster_ms = 0.0;
    const bool active = dodge_burn_active(layers);
    if (!active) {
        // No contribution: clear once if the engine still holds a grid, then
        // stay on the fused exposure path (bit-identical to no dodge/burn).
        plan.key = dodge_burn_grid_key(layers_json, subject_tag, 0, 0);
        plan.upload = state.active;
        plan.clear = state.active;
        plan.active = false;
        return true;
    }
    if (dodge_burn_has_subject(layers) &&
        (subject.sdf.empty() || subject.w == 0 || subject.h == 0)) {
        // A missing matte is a failed render, not a silent full-frame or
        // zero-coverage dodge (design §4.3 step 3).
        error = "subject mask is unavailable";
        return false;
    }
    if (gw == 0 || gh == 0) {
        error = "optical dodge/burn requires a positive grid";
        return false;
    }
    if (gw > kDodgeBurnMaxGridEdge || gh > kDodgeBurnMaxGridEdge) {
        error = "optical dodge/burn grid sides must be 1..4096";
        return false;
    }
    plan.key = dodge_burn_grid_key(layers_json, subject_tag, gw, gh);
    if (state.key == plan.key) {
        // The engine already holds exactly this grid (or already knows this
        // layer set has no coverage); do not re-rasterise or re-upload.
        plan.active = state.active;
        return true;
    }
    plan.gw = gw;
    plan.gh = gh;
    const auto started = std::chrono::steady_clock::now();
    rasterize_print_exposure_grid(layers, subject, gw, gh, plan.ev);
    if (raster_ms) {
        *raster_ms = std::chrono::duration<double, std::milli>(
                         std::chrono::steady_clock::now() - started).count();
    }
    bool any = false;
    for (const float value : plan.ev) {
        if (value != 0.0f) { any = true; break; }
    }
    if (!any) {
        // The engine treats an all-zero grid as a clear, so sending it would
        // spend the upload only to drop the cached print. Clear directly, and
        // remember the key so this degenerate layer set does not rasterise on
        // every render.
        plan.ev.clear();
        plan.gw = plan.gh = 0;
        plan.upload = state.active;
        plan.clear = state.active;
        plan.active = false;
        return true;
    }
    plan.upload = true;
    plan.clear = false;
    plan.active = true;
    return true;
}

void commit_dodge_burn_map(const DodgeBurnMapPlan& plan, PrintExposureMapState& state) {
    state.key = plan.key;
    state.active = plan.active;
}

uint32_t preview_long_edge_of(const spk::Json& params) {
    const auto read = [](const spk::Json& value) -> uint32_t {
        if (!value.is_number()) return 0;
        const double edge = value.as_double();
        if (!std::isfinite(edge) || edge < 1.0 || edge > 8192.0) return 0;
        return uint32_t(edge);
    };
    const uint32_t nested = read(params.path("io.preview_long_edge"));
    if (nested > 0) return nested;
    return read(params.at("preview_long_edge"));
}

}  // namespace spkhost
