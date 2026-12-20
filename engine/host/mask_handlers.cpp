#include "mask_handlers.hpp"
#include "subject_rpc.hpp"
#include "session_handlers.hpp"
#include "rpc_handlers.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>

#include "ai/ai_runtime.hpp"
#include "host_context.hpp"
#include "optical_dodge_burn.hpp"
#include "rpc_common.hpp"
#include "view_request.hpp"

namespace spkhost::app {

std::vector<spkhost::LocalLayer> local_layers_or_throw(const Json& params) {
    std::vector<spkhost::LocalLayer> layers;
    const Json& adjustments = params.at("adjustments");
    if (!adjustments.is_object()) return layers;
    std::string error;
    if (!spkhost::parse_local_layers(adjustments, layers, error)) throw HostError{"bad_request", error};
    return layers;
}

static bool geometry_is_identity(const Json& g) {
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

SubjectFrameLayout resolve_subject_frame_layout(const Session& session, const spk::view::Request& req,
                                                const Json* explicit_source_geom) {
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
                           bool* built_new, const SubjectFrameLayout* explicit_layout) {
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

Json m_mask_preview(HostContext& host, const Request& q, std::vector<uint8_t>& payload) {
    const auto s = host.find_session(q.params);
    const auto layers = local_layers_or_throw(q.params);
    const int w = q.params.at("width").as_int(0), h = q.params.at("height").as_int(0);
    if (layers.size() != 1 || w < 1 || h < 1 || w > 1024 || h > 1024)
        throw HostError{"bad_request", "mask_preview requires one layer and dimensions within 1..1024"};
    Running running(host, s->id, optional_string(q.params, "progress_id"));
    spkhost::SubjectMask subject;
    if (layers.front().kind == 2) {
        const auto req = view_request(host, q.params, false, s->process_version);
        ensure_bayer_process_version(host, s, req.process_version);
        const auto layout = resolve_subject_frame_layout(*s, req, &q.params.at("source_geometry"));
        std::string error;
        if (!ensure_subject_source(*s, req, error, nullptr, &layout))
            throw HostError{"engine_error", error.empty() ? "subject mask source is unavailable" : error};
        const auto source = subject_source_of(*s);
        subject = spkhost::build_subject_mask(nullptr, source.width, source.height,
            subject_mask_cache_key(*s, layout), &source, req.process_version == ProcessVersion::Linear);
        if (subject.sdf.empty()) throw HostError{"engine_error", "subject mask is unavailable"};
    }
    host.check_cancelled();
    payload = spkhost::mask_coverage(layers.front(), uint32_t(w), uint32_t(h), subject);
    host.check_cancelled();
    Json result = Json::object();
    result.set("width", number(w));
    result.set("height", number(h));
    return result;
}

Json optical_print_exposure_json(const OpticalPrintExposureReport& report) {
    Json r = Json::object();
    r.set("active", Json(report.active));
    r.set("width", number(double(report.width)));
    r.set("height", number(double(report.height)));
    r.set("bytes", number(double(report.bytes)));
    r.set("uploaded", Json(report.uploaded));
    r.set("ms", number(report.ms));
    return r;
}

void sync_optical_print_exposure(HostContext& host, Session& session,
                                 const spk::view::Request& req,
                                 const SubjectFrameLayout& layout,
                                 OpticalPrintExposureReport* report) {
    if (report) *report = OpticalPrintExposureReport{};
    // PV1 must not parse this field or touch the engine (design §6.1); a
    // no_film render has no print to modulate.
    if (req.process_version != ProcessVersion::Linear) return;
    if (req.no_film) return;

    std::vector<spkhost::LocalLayer> layers;
    std::string error;
    if (!spkhost::parse_dodge_burn_layers(req.adjustments, layers, error))
        throw HostError{"bad_request", error};
    const bool active = spkhost::dodge_burn_active(layers);
    if (active && session.pair_source)
        throw HostError{"bad_request", "optical dodge/burn is unavailable for a half-frame pair"};
    if (active && req.cineon)
        throw HostError{"bad_request",
                        "optical dodge/burn is a print-side effect; a Digital Intermediate has no paper curve"};
    const int tier = spkhost::dodge_burn_tier_index(req.tier.c_str());
    if (tier < 0) return;

    const auto started = Clock::now();
    spkhost::SubjectSource subject_source;
    spkhost::SubjectMask subject;
    std::string subject_tag;
    if (active && spkhost::dodge_burn_has_subject(layers)) {
        bool built_new = false;
        std::string source_error;
        const bool have_source =
            ensure_subject_source(session, req, source_error, &built_new, &layout);
        if (built_new && host.engine) spk::view::trim_idle_memory(host.engine);
        if (!have_source)
            throw HostError{"engine_error", source_error.empty()
                                ? "subject mask is unavailable"
                                : "subject mask is unavailable: " + source_error};
        subject_source = subject_source_of(session);
        if (!subject_source.rgb || subject_source.width == 0 || subject_source.height == 0)
            throw HostError{"engine_error", "subject mask is unavailable"};
        const std::string mask_key = subject_mask_cache_key(session, layout);
        subject = spkhost::build_subject_mask(nullptr, subject_source.width, subject_source.height,
                                              mask_key, &subject_source, true);
        if (subject.sdf.empty() || subject.w == 0 || subject.h == 0)
            throw HostError{"engine_error", "subject mask is unavailable"};
        subject_tag = mask_key;
    }

    uint32_t gw = 0, gh = 0;
    if (active) {
        // The print cannot resolve more samples than the visible frame has
        // pixels, and the tier's own long edge bounds it further (§4.3): a
        // 96 px chart does not upsample to a 1600 px grid.
        const spkhost::SubjectSource* source = subject_source.rgb ? &subject_source : nullptr;
        // spk_overscan_geometry describes the *last* render, which can be
        // absent or from another tier. Size ordinary grids against the current
        // recipe even on cold open. Subject grids follow their own raster.
        SubjectFrameLayout grid_layout;
        if (!source) {
            if (!spk::view::print_map_canvas(session.handle, grid_layout.overscan_w,
                                             grid_layout.overscan_h, error))
                throw HostError{"engine_error", error};
            grid_layout.has_overscan = grid_layout.overscan_w && grid_layout.overscan_h;
            if (!grid_layout.has_overscan) grid_layout.effective_geometry = layout.effective_geometry;
        }
        uint32_t visible_w = 0, visible_h = 0;
        const uint32_t frame_edge = std::max<uint32_t>({session.width, session.height, 1u});
        approx_view_dimensions(session, grid_layout, source, frame_edge, visible_w, visible_h);
        // Never oversample the visible frame: the design asks for the print's
        // own density, so a 96 px chart gets a 96 px grid even on the live
        // tier whose nominal edge is 1600.
        const uint32_t visible_edge = std::max<uint32_t>({visible_w, visible_h, 1u});
        const uint32_t tier_edge = std::min(
            visible_edge,
            spkhost::dodge_burn_tier_long_edge(req.tier.c_str(), visible_edge,
                                               session.preview_long_edge));
        approx_view_dimensions(session, grid_layout, source, tier_edge, gw, gh);
    }

    spkhost::PrintExposureMapState state;
    state.key = session.print_exposure_map_key[size_t(tier)];
    state.active = session.print_exposure_map_active[size_t(tier)];
    // A heuristic grid is displayable, but cannot stand in for a later inference.
    const bool transient = !subject_tag.empty() && !reusable_subject(SubjectRequest::current());
    if (transient) state.key.clear();
    spkhost::DodgeBurnMapPlan plan;
    double raster_ms = 0.0;
    if (!spkhost::prepare_dodge_burn_map(layers, subject, gw, gh,
                                         req.adjustments.at("opticalDodgeBurn").dump(), subject_tag,
                                         state, plan, error, &raster_ms))
        throw HostError{"engine_error", error};
    if (plan.upload) {
        std::string set_error;
        const float* ev = plan.clear ? nullptr : plan.ev.data();
        const uint32_t map_w = plan.clear ? 0u : plan.gw;
        const uint32_t map_h = plan.clear ? 0u : plan.gh;
        if (!spk::view::set_print_exposure_map(session.handle, req.tier.c_str(), ev, map_w, map_h,
                                               set_error))
            throw HostError{"engine_error", set_error};
    }
    spkhost::commit_dodge_burn_map(plan, state);
    session.print_exposure_map_key[size_t(tier)] = transient ? std::string{} : std::move(state.key);
    session.print_exposure_map_active[size_t(tier)] = state.active;
    if (report) {
        report->active = plan.active;
        report->uploaded = plan.upload;
        report->width = plan.active ? gw : 0;
        report->height = plan.active ? gh : 0;
        report->bytes = plan.active ? uint64_t(gw) * uint64_t(gh) * sizeof(float) : 0;
        report->ms = raster_ms;
        if (plan.upload) {
            const double total = std::chrono::duration<double, std::milli>(Clock::now() - started).count();
            if (report->ms <= 0.0) report->ms = total;
        }
    }
}

} // namespace spkhost::app
