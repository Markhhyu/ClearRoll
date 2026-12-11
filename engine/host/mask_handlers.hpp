#pragma once

#include <cstdint>
#include <string>
#include <vector>

#include "json.hpp"
#include "local_adjust.hpp"
#include "pipeline/view.hpp"
#include "subject_mask.hpp"

namespace spkhost::app {

using spk::Json;
struct Session;

struct SubjectFrameLayout {
    Json effective_geometry = Json::object();
    Json view_geometry = Json::object();
    bool has_overscan = false;
    uint32_t overscan_w = 0, overscan_h = 0;
    double gate_x0 = 0.0, gate_y0 = 0.0, gate_x1 = 1.0, gate_y1 = 1.0;
    std::string cache_tag;
};

std::vector<LocalLayer> local_layers_or_throw(const Json& params);
SubjectFrameLayout resolve_subject_frame_layout(const Session& session, const spk::view::Request& req,
                                                const Json* explicit_source_geom = nullptr);
std::string subject_mask_cache_key(const Session& session, const SubjectFrameLayout& layout);
bool ensure_subject_source(Session& session, const spk::view::Request& req, std::string& error,
                           bool* built_new = nullptr, const SubjectFrameLayout* explicit_layout = nullptr);
void approx_view_dimensions(const Session& session, const SubjectFrameLayout& layout,
                            const SubjectSource* subject_source,
                            uint32_t approx_long_edge, uint32_t& out_w, uint32_t& out_h);
SubjectSource subject_source_of(Session& session);

} // namespace spkhost::app
