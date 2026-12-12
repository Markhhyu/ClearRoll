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
struct HostContext;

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

// WP-3E: host glue for the print-side optical dodge/burn map. Parses
// `adjustments.opticalDodgeBurn` from the request, ensures the subject matte
// when an active layer needs one (reusing the local grade's segmentation
// source and cache), rasterises the tier-sized EV grid in the visible frame,
// and injects it through `spk::view::set_print_exposure_map` before the print.
//
// PV1 and `no_film` are structural no-ops (design §6.1/§2.7). An active map on
// a half-frame pair or a Digital Intermediate is a bad request: those paths
// have no paper curve to modulate. A failed subject matte is an engine_error
// ("subject mask is unavailable") and aborts the render -- never a silent
// full-frame or zero-coverage dodge.
struct OpticalPrintExposureReport {
    bool active = false;    // the request carries a contributing layer set
    bool uploaded = false;  // the engine's per-tier grid changed this render
    uint32_t width = 0;     // float32 EV grid dimensions in the visible frame
    uint32_t height = 0;
    uint64_t bytes = 0;
    double ms = 0.0;        // rasterisation (0 on a cache hit)
};

Json optical_print_exposure_json(const OpticalPrintExposureReport& report);

void sync_optical_print_exposure(HostContext& host, Session& session,
                                 const spk::view::Request& req,
                                 const SubjectFrameLayout& layout,
                                 OpticalPrintExposureReport* report = nullptr);

} // namespace spkhost::app
