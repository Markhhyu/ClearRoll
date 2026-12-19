// host_optical_dodge_burn.cpp -- WP-3E host gate for the print-side EV map.
//
// The engine gate (`spk_vulkan_optical_dodge_burn`) proves the node, the
// shader and the paper roll-off. This gate proves the half that runs in
// clearroll-host and must not need a GPU to reason about:
//
//  1. **Wire parsing.** `adjustments.opticalDodgeBurn` reuses the WP-3C shape
//     record; unknown kinds, more than 16 layers, a malformed component and a
//     non-finite `ev` are rejected (never silently zeroed), while a finite
//     `ev` outside +-4 is clamped. The grade-only fields are not read, so a
//     layer carrying them behaves exactly like one without.
//  2. **Coverage is the one WP-3C math.** For linear, radial, brush, subject,
//     refined-subject, invert and boolean components, the EV a cell receives is
//     `ev * mask_coverage/255` -- the same `prepared_mask_weight` the local
//     grade and `mask_preview` use (checked against `mask_coverage` itself).
//  3. **The grid is a deterministic EV plane.** Double accumulation in layer
//     order, clamped to +-4 EV, float32 once; two runs and a serial run are
//     byte-identical. Disabled and 0 EV layers contribute nothing.
//  4. **The per-tier cache never re-uploads a grid.** A cache hit does not
//     rasterise; a changed layer set uploads once; removing every contributing
//     layer clears the engine map exactly once; an active subject layer with no
//     matte fails the render instead of injecting a fallback.
//  5. **The tier sizing rule is the frozen one** (live preview edge, preview
//     3400, full source, all capped at 4096), and the session mirrors
//     `io.preview_long_edge` from both flat and nested engine snapshots.
//
// Everything here links only local_adjust.cpp, subject_mask.cpp,
// segmentation_model.cpp, optical_dodge_burn.cpp and core/json.cpp: no Vulkan
// device, engine or ONNX runtime. The engine setter and the real-host frame
// byte parity are covered by the CTest workflow and the task's smoke run.

#include "local_adjust.hpp"
#include "optical_dodge_burn.hpp"
#include "subject_mask.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#if defined(_WIN32)
#else
#include <cstdlib>
#endif

namespace {

using spkhost::LocalComponent;
using spkhost::LocalLayer;
using spkhost::PrintExposureMapState;
using spkhost::SubjectMask;

[[noreturn]] void fail(const std::string& message) { throw std::runtime_error(message); }
void require(bool ok, const std::string& message) { if (!ok) fail(message); }

spk::Json layer_json(const std::string& kind, double ev) {
    spk::Json layer = spk::Json::object();
    layer.set("kind", spk::Json(kind));
    layer.set("ev", spk::Json(ev));
    return layer;
}

spk::Json adjustments_json(spk::Json list, const char* field = "opticalDodgeBurn") {
    spk::Json adjustments = spk::Json::object();
    adjustments.set(field, std::move(list));
    return adjustments;
}

spk::Json single(spk::Json layer, const char* field = "opticalDodgeBurn") {
    spk::Json list = spk::Json::array();
    list.push(std::move(layer));
    return adjustments_json(std::move(list), field);
}

std::vector<LocalLayer> parsed(const spk::Json& adjustments) {
    std::vector<LocalLayer> layers;
    std::string error;
    if (!spkhost::parse_dodge_burn_layers(adjustments, layers, error))
        fail(error.empty() ? "parse failed without a message" : error);
    return layers;
}

void expect_reject(const spk::Json& adjustments, const std::string& needle) {
    std::vector<LocalLayer> layers;
    std::string error;
    require(!spkhost::parse_dodge_burn_layers(adjustments, layers, error), "malformed wire was accepted: " + needle);
    require(error.find(needle) != std::string::npos,
            "error '" + error + "' does not name '" + needle + "'");
}

// An analytic subject SDF: a centred ellipse in short-side fractions, positive
// inside. The exact values only need to be smooth and non-degenerate; the
// coverage comparison below is what proves the sampler and the raster agree.
SubjectMask make_subject(uint32_t w = 48, uint32_t h = 48) {
    SubjectMask mask;
    mask.w = w;
    mask.h = h;
    mask.sdf.resize(size_t(w) * h);
    for (uint32_t y = 0; y < h; ++y) {
        for (uint32_t x = 0; x < w; ++x) {
            const double nx = (double(x) + 0.5) / double(w);
            const double ny = (double(y) + 0.5) / double(h);
            const double dx = (nx - 0.46) / 0.30;
            const double dy = (ny - 0.52) / 0.36;
            mask.sdf[size_t(y) * w + x] = float(0.10 * (1.0 - std::sqrt(dx * dx + dy * dy)));
        }
    }
    return mask;
}

std::vector<float> raster(const std::vector<LocalLayer>& layers, const SubjectMask& subject,
                          uint32_t w, uint32_t h) {
    std::vector<float> grid;
    spkhost::rasterize_print_exposure_grid(layers, subject, w, h, grid);
    require(grid.size() == size_t(w) * h, "raster size is not w*h");
    for (const float value : grid) require(std::isfinite(value), "raster produced a non-finite EV");
    return grid;
}

// The raster is a linear function of each layer's coverage. Comparing the
// unquantised float against the UNORM8 coverage the O overlay draws is the
// direct proof that both read one weight evaluator: the gap is the 8-bit round
// plus one float32 ulp.
void cross_check_layer(const LocalLayer& layer, const SubjectMask& subject, uint32_t w, uint32_t h) {
    std::vector<LocalLayer> layers{layer};
    const std::vector<float> grid = raster(layers, subject, w, h);
    const std::vector<uint8_t> coverage = spkhost::mask_coverage(layer, w, h, subject);
    require(coverage.size() == grid.size(), "coverage and raster disagree on size");
    const double scale = layer.exposure_ev != 0.0 ? 1.0 / layer.exposure_ev : 0.0;
    double worst = 0.0;
    for (size_t i = 0; i < grid.size(); ++i) {
        // `ev` scales the raster but not the coverage; normalise it away.
        const double from_ev = double(grid[i]) * scale * 255.0;
        worst = std::max(worst, std::abs(from_ev - double(coverage[i])));
    }
    require(worst <= 1.0 + 1e-4, "coverage mismatch: " + std::to_string(worst) + " codes");
}

int failures = 0;
void group(const char* name, void (*body)()) {
    try {
        body();
        std::cout << "ok   " << name << "\n";
    } catch (const std::exception& e) {
        ++failures;
        std::cout << "FAIL " << name << ": " << e.what() << "\n";
    }
}

// --- 1. wire ---------------------------------------------------------------

void parse_rules() {
    std::vector<LocalLayer> layers;
    std::string error;
    // Absent, null and empty arrays are all "no dodge/burn".
    require(spkhost::parse_dodge_burn_layers(spk::Json::object(), layers, error), "missing field");
    require(layers.empty(), "missing field produced a layer");
    require(spkhost::parse_dodge_burn_layers(adjustments_json(spk::Json::array()), layers, error), "empty");
    require(layers.empty(), "empty array produced a layer");

    // Every mask field survives with the same clamps as the local grade, and the
    // optical-only `ev` lands in exposure_ev.
    spk::Json full = layer_json("radial", -1.25);
    full.set("enabled", spk::Json(false));
    full.set("invert", spk::Json(true));
    full.set("feather", spk::Json(0.4));
    full.set("cx", spk::Json(0.4));
    full.set("cy", spk::Json(0.6));
    full.set("radius", spk::Json(0.3));
    full.set("radiusY", spk::Json(0.2));
    full.set("angle", spk::Json(30.0));
    full.set("name", spk::Json(std::string("sky burn")));
    layers = parsed(single(full));
    require(layers.size() == 1, "one layer");
    require(layers[0].kind == 1 && layers[0].enabled == false && layers[0].invert == true,
            "radial identity fields");
    require(std::abs(layers[0].exposure_ev + 1.25) < 1e-12, "ev not carried");
    require(std::abs(layers[0].feather - 0.4) < 1e-12, "feather");
    require(std::abs(layers[0].radius - 0.3) < 1e-12, "radius");
    require(std::abs(layers[0].radius_y - 0.2) < 1e-12, "radiusY");
    require(std::abs(layers[0].angle - 30.0) < 1e-12, "angle");

    // `ev` is clamped to +-4 but a non-number is a bad request, not 0.
    require(std::abs(parsed(single(layer_json("linear", 9.0)))[0].exposure_ev - 4.0) < 1e-12, "ev clamp +");
    require(std::abs(parsed(single(layer_json("linear", -9.0)))[0].exposure_ev + 4.0) < 1e-12, "ev clamp -");
    expect_reject(single([] {
        spk::Json layer = spk::Json::object();
        layer.set("kind", spk::Json(std::string("linear")));
        layer.set("ev", spk::Json(std::string("2")));
        return layer;
    }()), "ev must be a number");

    // A JSON number can be non-finite (strtod accepts 1e999); the host refuses
    // it rather than paint inf into the map (design §5.5).
    spk::Json infimum;
    std::string parse_error;
    require(spk::Json::parse("{\"opticalDodgeBurn\":[{\"kind\":\"linear\",\"ev\":1e999}]}", infimum,
                             parse_error),
            "fixture JSON did not parse: " + parse_error);
    expect_reject(infimum, "finite");

    // Unknown kind, too many layers, and an unknown component operator.
    expect_reject(single(layer_json("spiral", 1.0)), "kind");
    spk::Json many = spk::Json::array();
    for (int i = 0; i < 17; ++i) many.push(layer_json("linear", 0.5));
    expect_reject(adjustments_json(std::move(many)), "16");
    spk::Json bad_component = layer_json("linear", 1.0);
    spk::Json components = spk::Json::array();
    spk::Json component = spk::Json::object();
    component.set("op", spk::Json(std::string("multiply")));
    component.set("kind", spk::Json(std::string("radial")));
    components.push(std::move(component));
    bad_component.set("components", std::move(components));
    expect_reject(single(bad_component), "op");

    // Grade-only fields are not read at all: neutral defaults come out even
    // when the wire carries them (a PV2 local layer would have applied them).
    spk::Json loud = layer_json("linear", 1.0);
    loud.set("opacity", spk::Json(0.0));
    loud.set("grayscale", spk::Json(100.0));
    loud.set("lumaLow", spk::Json(0.4));
    loud.set("lumaHigh", spk::Json(0.5));
    loud.set("lumaFeather", spk::Json(0.1));
    loud.set("colorTolerance", spk::Json(40.0));
    loud.set("clarity", spk::Json(80.0));
    layers = parsed(single(loud));
    require(layers[0].opacity == 1.0 && layers[0].grayscale == 0.0 && layers[0].clarity == 0.0,
            "grade-only fields leaked into the optical layer");
    require(layers[0].luma_low == -0.25 && layers[0].luma_high == 1.25 &&
                layers[0].luma_feather == 0.0 && layers[0].color_tolerance == 0.0,
            "range fields leaked into the optical layer");

    // Strokes are parsed for brush (and subject refinement), as in WP-3C.
    spk::Json brush = layer_json("brush", 1.5);
    spk::Json points = spk::Json::array();
    spk::Json point = spk::Json::array();
    point.push(spk::Json(0.2));
    point.push(spk::Json(0.3));
    points.push(std::move(point));
    spk::Json stroke = spk::Json::object();
    stroke.set("points", std::move(points));
    spk::Json strokes = spk::Json::array();
    strokes.push(std::move(stroke));
    brush.set("strokes", std::move(strokes));
    layers = parsed(single(brush));
    require(layers[0].kind == 3 && layers[0].strokes.size() == 1, "brush stroke not parsed");

    // A missing `ev` is a zero layer, not an error: the desktop omits it while
    // the layer is being created.
    spk::Json no_ev = spk::Json::object();
    no_ev.set("kind", spk::Json(std::string("linear")));
    require(std::abs(parsed(single(no_ev))[0].exposure_ev) < 1e-12, "missing ev was not 0");

    // The same object under the local-array name still parses through the WP-3C
    // entry point (one parser, two arrays).
    spk::Json local = single(layer_json("linear", 1.0), "localAdjustments");
    std::vector<LocalLayer> local_layers;
    require(spkhost::parse_local_layers(local, local_layers, error), "local parser broke");
    require(local_layers.size() == 1, "local parser lost the layer");
}

// --- 2. activity -----------------------------------------------------------

void activity_rules() {
    std::vector<LocalLayer> layers = parsed(single(layer_json("radial", 0.0)));
    require(!spkhost::dodge_burn_active(layers), "0 EV counted as active");
    layers = parsed(single(layer_json("radial", 2.0)));
    require(spkhost::dodge_burn_active(layers), "2 EV not active");
    spk::Json hidden = layer_json("radial", 2.0);
    hidden.set("enabled", spk::Json(false));
    require(!spkhost::dodge_burn_active(parsed(single(hidden))), "hidden layer counted as active");

    require(!spkhost::dodge_burn_has_subject(parsed(single(layer_json("linear", 1.0)))),
            "linear layer asked for a matte");
    require(spkhost::dodge_burn_has_subject(parsed(single(layer_json("subject", 1.0)))),
            "subject layer did not ask for a matte");
    // A subject component also needs the matte, but only on a contributing
    // parent layer.
    spk::Json component = layer_json("linear", 1.0);
    spk::Json components = spk::Json::array();
    spk::Json shape = spk::Json::object();
    shape.set("op", spk::Json(std::string("intersect")));
    shape.set("kind", spk::Json(std::string("subject")));
    components.push(std::move(shape));
    component.set("components", std::move(components));
    require(spkhost::dodge_burn_has_subject(parsed(single(component))), "subject component missed");
    spk::Json disabled_parent = component;
    disabled_parent.set("enabled", spk::Json(false));
    require(!spkhost::dodge_burn_has_subject(parsed(single(disabled_parent))),
            "disabled parent asked for a matte");
    spk::Json zero_parent = component;
    zero_parent.set("ev", spk::Json(0.0));
    require(!spkhost::dodge_burn_has_subject(parsed(single(zero_parent))),
            "0 EV parent asked for a matte");
}

// --- 3. sizing -------------------------------------------------------------

void sizing_rules() {
    require(spkhost::dodge_burn_tier_long_edge("live", 7028, 1600) == 1600, "live default");
    require(spkhost::dodge_burn_tier_long_edge("live", 7028, 2560) == 2560, "live session edge");
    require(spkhost::dodge_burn_tier_long_edge("live", 7028, 0) == 1600, "live fallback");
    require(spkhost::dodge_burn_tier_long_edge("preview", 7028, 1600) == 3400, "preview");
    require(spkhost::dodge_burn_tier_long_edge("full", 7028, 1600) == 4096, "full cap");
    require(spkhost::dodge_burn_tier_long_edge("full", 1200, 1600) == 1200, "full short");
    require(spkhost::dodge_burn_tier_long_edge("preview", 0, 0) == 3400, "preview unknown source");
    require(spkhost::dodge_burn_tier_long_edge("full", 0, 0) == 4096, "full unknown source");
    require(spkhost::dodge_burn_tier_long_edge("live", 0, 9999) == 4096, "live over cap");
    require(spkhost::dodge_burn_tier_index("live") == 0 && spkhost::dodge_burn_tier_index("preview") == 1 &&
                spkhost::dodge_burn_tier_index("full") == 2 && spkhost::dodge_burn_tier_index("x") == -1,
            "tier slots");

    // The session mirror reads the flat engine snapshot and the nested legacy
    // shape, and rejects nonsense.
    spk::Json flat = spk::Json::object();
    flat.set("preview_long_edge", spk::Json(2048.0));
    require(spkhost::preview_long_edge_of(flat) == 2048, "flat preview edge");
    spk::Json nested = spk::Json::object();
    spk::Json io = spk::Json::object();
    io.set("preview_long_edge", spk::Json(2400.0));
    nested.set("io", std::move(io));
    require(spkhost::preview_long_edge_of(nested) == 2400, "nested preview edge");
    spk::Json junk = spk::Json::object();
    junk.set("preview_long_edge", spk::Json(std::string("big")));
    require(spkhost::preview_long_edge_of(junk) == 0, "junk preview edge");
    spk::Json negative = spk::Json::object();
    negative.set("preview_long_edge", spk::Json(-3.0));
    require(spkhost::preview_long_edge_of(negative) == 0, "negative preview edge");
}

// --- 4. coverage -----------------------------------------------------------

// A non-dyadic EV detects premature float conversion even below the brush
// grid cap. A distant feathered contour detects a second interpolation above it.
void refinement_locality() {
    SubjectMask mask;
    mask.w = 96;
    mask.h = 64;
    for (unsigned y = 0; y < mask.h; ++y)
        for (unsigned x = 0; x < mask.w; ++x)
            mask.sdf.push_back(float((x + 0.5 - mask.w * 0.61) / mask.h));
    const auto original = mask.sdf;

    for (auto [w, h] : {std::pair{769u, 513u}, {1536u, 1024u}, {683u, 1025u}}) {
        LocalLayer base;
        base.kind = 2;
        base.exposure_ev = -1.3;
        base.feather = 0.35;
        const auto plain = raster({base}, mask, w, h);
        auto empty = base;
        empty.strokes.emplace_back();
        require(raster({empty}, mask, w, h) == plain, "empty stroke changed the subject");

        // The outer soft dab clips at the frame edge. The inner hard dab
        // overwrites its centre. Inverting the subject reverses both actions.
        for (bool invert : {false, true}) {
            base.invert = invert;
            const auto coverage = spkhost::mask_coverage(base, w, h, mask);
            const auto before = raster({base}, mask, w, h);
            spkhost::BrushStroke outer{{{0.04, 0.28}}, 0.08, 0.5, invert};
            spkhost::BrushStroke inner{{{0.04, 0.28}}, 0.02, 0.0, !invert};
            auto edited = base;
            edited.strokes = {outer, inner};
            const auto grid = raster({edited}, mask, w, h);
            const auto preview = spkhost::mask_coverage(edited, w, h, mask);

            LocalLayer composite;
            composite.kind = 3;  // empty brush union subject
            composite.exposure_ev = base.exposure_ev;
            LocalComponent c;
            c.kind = 2;
            c.op = 1;
            c.invert = invert;
            c.feather = base.feather;
            c.strokes = edited.strokes;
            composite.components = {c};
            require(raster({composite}, mask, w, h) == grid, "component refinement differs");
            require(spkhost::mask_coverage(composite, w, h, mask) == preview, "component preview differs");

            unsigned soft = 0, core = 0, ring = 0;
            for (size_t i = 0; i < grid.size(); ++i) {
                const double u = (i % w + 0.5) / w, v = (i / w + 0.5) / h;
                const double t = std::clamp(0.5 + mask.sample(u, v) / (0.5 * base.feather), 0.0, 1.0);
                const double s = t * t * (3 - 2 * t);
                if (before[i] != float(base.exposure_ev * (invert ? 1 - s : s)))
                    fail("unrefined subject no longer samples the original distance field");
                const double d = std::hypot(u - 0.04, (v - 0.28) * h / w);
                if (d >= outer.radius) {
                    if (grid[i] != before[i] || preview[i] != coverage[i])
                        fail("refinement changed a pixel outside the stroke");
                } else {
                    const double a = std::clamp((0.08 - d) / 0.04, 0.0, 1.0);
                    const double b = std::clamp((0.02 - d) / 1e-4, 0.0, 1.0);
                    const double hit = a * a * (3 - 2 * a) * (1 - b * b * (3 - 2 * b));
                    const double expected = invert ? 1 - hit : hit;
                    if (!(std::abs(grid[i] - base.exposure_ev * expected) < 1e-6) ||
                        preview[i] != std::lround(255 * expected))
                        fail("ordered dabs, feather or visible-space inversion changed");
                    core += d < 0.019;
                    ring += d > 0.021 && d < 0.04;
                    soft += d > 0.04 && d < 0.08;
                }
            }
            require(core && ring && soft, "missing stroke regions");
        }
    }
    require(mask.sdf == original, "subject distance field mutated");
}

void coverage_math() {
    const SubjectMask subject = make_subject();
    const uint32_t w = 96, h = 64;

    // Linear: 0 at the start edge, 1 at the end edge, 0.5 at the midpoint of a
    // feather-0.5 ramp. This is the design's formula, not a reimplementation.
    LocalLayer linear;
    linear.kind = 0;
    linear.x0 = 0.0; linear.y0 = 0.5; linear.x1 = 1.0; linear.y1 = 0.5;
    linear.feather = 0.5;
    linear.exposure_ev = 2.0;
    std::vector<float> grid = raster({linear}, subject, w, h);
    require(std::abs(double(grid[size_t(32) * w + 0]) - 0.0) < 1e-6, "linear start edge is not 0 EV");
    // Cell 47's centre is t=0.4948, so the 0.5-feather ramp gives
    // 2*smooth01((t-0.25)/0.5) = 0.9687 EV, not exactly 1.
    require(std::abs(double(grid[size_t(32) * w + 47]) - 0.9687) < 0.01, "linear midpoint is not 0.97 EV");
    require(std::abs(double(grid[size_t(32) * w + 95]) - 2.0) < 1e-6, "linear end edge is not 2 EV");
    cross_check_layer(linear, subject, w, h);

    // Invert is the complement, and the EV follows it.
    LocalLayer inverted = linear;
    inverted.invert = true;
    const std::vector<float> inverted_grid = raster({inverted}, subject, w, h);
    for (size_t i = 0; i < grid.size(); ++i)
        require(std::abs(double(grid[i]) + double(inverted_grid[i]) - 2.0) < 1e-4,
                "invert is not the complement");
    cross_check_layer(inverted, subject, w, h);

    // Radial: the centre receives the full EV and the far corner none; a
    // rotated ellipse still has an analytic centre.
    LocalLayer radial;
    radial.kind = 1;
    radial.cx = 0.5; radial.cy = 0.5; radial.radius = 0.3; radial.radius_y = 0.2;
    radial.angle = 27.0; radial.feather = 0.5; radial.exposure_ev = -1.5;
    grid = raster({radial}, subject, w, h);
    require(std::abs(double(grid[size_t(32) * w + 48]) + 1.5) < 0.03, "radial centre is not the full dodge");
    require(std::abs(double(grid[0])) < 1e-6, "radial corner is not 0");
    cross_check_layer(radial, subject, w, h);

    // Brush: one add stroke and one erase stroke, both normalised.
    LocalLayer brush;
    brush.kind = 3;
    brush.exposure_ev = 1.0;
    spkhost::BrushStroke add;
    add.points = {{0.30, 0.50}};
    add.radius = 0.10;
    add.feather = 0.5;
    spkhost::BrushStroke erase;
    erase.points = {{0.30, 0.50}};
    erase.radius = 0.05;
    erase.feather = 0.5;
    erase.erase = true;
    brush.strokes = {add, erase};
    grid = raster({brush}, subject, w, h);
    // Cell 35 is at nx≈0.37: inside the add stroke (radius 0.10 around 0.30)
    // but outside the erase stroke (radius 0.05), so it must keep coverage.
    require(double(grid[size_t(32) * w + 35]) > 0.5, "brush add stroke has no coverage");
    cross_check_layer(brush, subject, w, h);

    // Subject: the SDF's inside is covered, the opposite corner is not.
    LocalLayer subject_layer;
    subject_layer.kind = 2;
    subject_layer.feather = 0.5;
    subject_layer.exposure_ev = 3.0;
    grid = raster({subject_layer}, subject, w, h);
    cross_check_layer(subject_layer, subject, w, h);

    // Subject refinement uses the same target coordinates as the preview.
    LocalLayer refined = subject_layer;
    refined.strokes = {erase};
    grid = raster({refined}, subject, w, h);
    cross_check_layer(refined, subject, w, h);

    // Boolean components, in order: union, intersect, subtract.
    LocalLayer combined = linear;
    LocalComponent union_shape;
    union_shape.op = 1;
    union_shape.kind = 1;
    union_shape.cx = 0.8; union_shape.cy = 0.5; union_shape.radius = 0.4;
    union_shape.feather = 0.4;
    LocalComponent intersect_shape = union_shape;
    intersect_shape.op = 2;
    LocalComponent subtract_shape = union_shape;
    subtract_shape.op = 3;
    subtract_shape.kind = 3;
    subtract_shape.strokes = {erase};
    combined.components = {union_shape, intersect_shape, subtract_shape};
    grid = raster({combined}, subject, w, h);
    cross_check_layer(combined, subject, w, h);

    // Multi-layer sum: the combined EV is the sum of the pieces, and the total
    // clamps at +-4 (not per layer). Three near-full layers at +2 reach +4.
    LocalLayer full = radial;
    full.radius = 2.0;
    full.radius_y = 2.0;
    full.feather = 2.0;
    full.angle = 0.0;
    full.invert = false;
    full.exposure_ev = 2.0;
    grid = raster({full, full, full}, subject, w, h);
    float highest = 0.0f;
    for (const float value : grid) highest = std::max(highest, value);
    require(highest == 4.0f, "three +2 EV layers did not clamp at +4");
    const std::vector<float> single_full = raster({full}, subject, w, h);
    const std::vector<float> doubled = raster({full, full}, subject, w, h);
    for (size_t i = 0; i < grid.size(); ++i) {
        require(std::abs(double(doubled[i]) - std::min(4.0, 2.0 * double(single_full[i]))) < 1e-5,
                "two-layer sum is not 2x one layer");
    }

    // A disabled layer and a 0 EV layer leave the plane at exactly zero.
    LocalLayer hidden = full;
    hidden.enabled = false;
    LocalLayer zero = full;
    zero.exposure_ev = 0.0;
    grid = raster({hidden, zero}, subject, w, h);
    for (const float value : grid) require(value == 0.0f, "disabled/0 EV layer moved the grid");
}

// --- 5. determinism --------------------------------------------------------

void set_env(const char* name, const char* value) {
#if defined(_WIN32)
    _putenv_s(name, value ? value : "");
#else
    if (value) setenv(name, value, 1);
    else unsetenv(name);
#endif
}

void determinism() {
    const SubjectMask subject = make_subject(64, 64);
    LocalLayer radial;
    radial.kind = 1;
    radial.cx = 0.45; radial.cy = 0.55; radial.radius = 0.4; radial.feather = 0.3;
    radial.exposure_ev = 1.75;
    LocalLayer linear;
    linear.kind = 0;
    linear.x0 = 0.1; linear.y0 = 0.2; linear.x1 = 0.9; linear.y1 = 0.8;
    linear.feather = 0.6;
    linear.exposure_ev = -0.9;
    const std::vector<LocalLayer> layers{radial, linear};
    const uint32_t w = 512, h = 384;  // > 65536 px and > 32 rows: the threaded path
    const std::vector<float> first = raster(layers, subject, w, h);
    const std::vector<float> second = raster(layers, subject, w, h);
    require(first == second, "two runs are not byte-identical");

    const char* previous = std::getenv("CLEARROLL_LOCAL_THREADS");
    const std::string saved = previous ? previous : std::string();
    set_env("CLEARROLL_LOCAL_THREADS", "1");
    const std::vector<float> serial = raster(layers, subject, w, h);
    if (saved.empty()) set_env("CLEARROLL_LOCAL_THREADS", nullptr);
    else set_env("CLEARROLL_LOCAL_THREADS", saved.c_str());
    require(serial == first, "one thread does not match the parallel raster");

    // The grid also differs when a layer changes, so the equality above is not
    // a constant output.
    std::vector<LocalLayer> changed = layers;
    changed[0].exposure_ev = 0.5;
    require(raster(changed, subject, w, h) != first, "a changed EV produced the same grid");
}

// --- 6. plan and cache -----------------------------------------------------

void cache_plan() {
    const SubjectMask subject = make_subject();
    const uint32_t w = 64, h = 48;
    const std::vector<LocalLayer> none;
    const std::vector<LocalLayer> radial = parsed(single(layer_json("radial", 2.0)));
    const std::string none_json = "[]";
    const std::string radial_json = "{\"opticalDodgeBurn\":[{\"kind\":\"radial\",\"ev\":2.0}]}";

    PrintExposureMapState state;
    spkhost::DodgeBurnMapPlan plan;
    std::string error;
    // Inactive with a clean state: nothing to do, and the key is remembered.
    require(spkhost::prepare_dodge_burn_map(none, subject, 0, 0, none_json, "", state, plan, error),
            error);
    require(!plan.upload && !plan.clear && !plan.active, "inactive plan uploads");
    spkhost::commit_dodge_burn_map(plan, state);
    require(!state.active && state.key == plan.key, "inactive key not recorded");

    // First active render: rasterise and upload.
    double raster_ms = -1.0;
    require(spkhost::prepare_dodge_burn_map(radial, subject, w, h, radial_json, "", state, plan,
                                            error, &raster_ms),
            error);
    require(plan.upload && !plan.clear && plan.active, "first active plan did not upload");
    require(plan.gw == w && plan.gh == h && plan.ev.size() == size_t(w) * h, "plan grid size");
    require(raster_ms >= 0.0, "raster time missing");
    // Positive statement of the engine-visible contract: a plan that makes the
    // engine active carries a grid with a non-zero cell, and a grid with no
    // non-zero cell is never uploaded as active. The engine gate
    // (spk_vulkan_optical_dodge_burn) is what proves the timer/minilab split
    // for a catalogued pair; this is the host half of that precondition.
    bool any_cell = false;
    for (const float value : plan.ev) any_cell = any_cell || value != 0.0f;
    require(any_cell, "an active map plan uploaded an all-zero grid");
    require(plan.key != state.key, "changed layer set kept the old key");
    spkhost::commit_dodge_burn_map(plan, state);
    require(state.active, "active state not committed");

    // Same layers again: a cache hit must not rasterise or upload.
    spkhost::DodgeBurnMapPlan hit;
    raster_ms = -1.0;
    require(spkhost::prepare_dodge_burn_map(radial, subject, w, h, radial_json, "", state, hit, error,
                                            &raster_ms),
            error);
    require(!hit.upload && hit.active && hit.ev.empty(), "cache hit uploaded or rasterised");
    require(raster_ms == 0.0, "cache hit reported raster time");

    // A changed EV is a new grid.
    const std::string brighter_json = "{\"opticalDodgeBurn\":[{\"kind\":\"radial\",\"ev\":3.0}]}";
    require(spkhost::prepare_dodge_burn_map(radial, subject, w, h, brighter_json, "", state, plan,
                                            error),
            error);
    require(plan.upload && plan.active, "changed layer JSON did not upload");

    // Different dimensions are a new grid too.
    require(spkhost::prepare_dodge_burn_map(radial, subject, w / 2, h / 2, radial_json, "", state,
                                            plan, error),
            error);
    require(plan.upload, "changed grid dimensions did not upload");

    // A subject tag (the matte's identity) is part of the key.
    require(spkhost::prepare_dodge_burn_map(radial, subject, w, h, radial_json, "matte-a", state,
                                            plan, error),
            error);
    require(plan.upload, "changed subject matte did not upload");
    spkhost::commit_dodge_burn_map(plan, state);
    require(spkhost::prepare_dodge_burn_map(radial, subject, w, h, radial_json, "matte-b", state,
                                            plan, error),
            error);
    require(plan.upload, "second matte identity did not upload");

    // An active subject layer with no matte aborts: never a fallback grid.
    const auto subject_layer_json = single(layer_json("subject", 1.0));
    const std::string subject_json = subject_layer_json.dump();
    const std::vector<LocalLayer> subject_layer = parsed(subject_layer_json);
    const SubjectMask empty_subject;
    require(!spkhost::prepare_dodge_burn_map(subject_layer, empty_subject, w, h, subject_json, "", state,
                                             plan, error),
            "missing subject matte was accepted");
    require(error.find("subject mask is unavailable") != std::string::npos,
            "subject failure message: " + error);
    // ... and the same layer with a matte plans normally.
    PrintExposureMapState subject_state;
    require(spkhost::prepare_dodge_burn_map(subject_layer, subject, w, h, subject_json, "matte",
                                            subject_state, plan, error),
            error);
    require(plan.upload && plan.active && plan.ev.size() == size_t(w) * h, "subject plan");
    // Layout changes invalidate the host key even if a symmetric matte gives
    // the same EV bytes. The engine may deduplicate that upload.
    const auto original = plan.ev;
    spkhost::commit_dodge_burn_map(plan, subject_state);
    require(spkhost::prepare_dodge_burn_map(subject_layer, subject, w, h, subject_json, "flipped",
                                            subject_state, plan, error), error);
    require(plan.upload && plan.active && plan.ev == original, "subject layout refresh");

    // Removing the layer clears an existing map exactly once.
    PrintExposureMapState active_state;
    active_state.key = "held-grid";
    active_state.active = true;
    require(spkhost::prepare_dodge_burn_map(none, subject, 0, 0, none_json, "", active_state, plan,
                                            error),
            error);
    require(plan.upload && plan.clear, "removing the layers did not clear");
    spkhost::commit_dodge_burn_map(plan, active_state);
    require(!active_state.active, "clear did not deactivate the state");
    require(spkhost::prepare_dodge_burn_map(none, subject, 0, 0, none_json, "", active_state, plan,
                                            error),
            error);
    require(!plan.upload && !plan.clear, "second inactive plan cleared again");

    // A degenerate active layer with no coverage (brush with no strokes) is a
    // known no-op: clear once, remember it, never rasterise every render.
    // The desktop always sends `strokes` (an empty array while the user has not
    // drawn yet); that valid wire layer has no coverage until a stroke exists.
    spk::Json no_strokes_layer = layer_json("brush", 2.0);
    no_strokes_layer.set("strokes", spk::Json::array());
    const std::vector<LocalLayer> empty_brush = parsed(single(no_strokes_layer));
    const std::string brush_json = "{\"opticalDodgeBurn\":[{\"kind\":\"brush\",\"ev\":2.0}]}";
    PrintExposureMapState brush_state;
    require(spkhost::prepare_dodge_burn_map(empty_brush, subject, w, h, brush_json, "", brush_state,
                                            plan, error),
            error);
    require(!plan.upload && !plan.active, "all-zero grid uploaded into a clean tier");
    spkhost::commit_dodge_burn_map(plan, brush_state);
    require(!brush_state.active, "all-zero grid became active");
    require(spkhost::prepare_dodge_burn_map(empty_brush, subject, w, h, brush_json, "", brush_state,
                                            plan, error),
            error);
    require(!plan.upload, "all-zero grid was re-uploaded");
    PrintExposureMapState had_map;
    had_map.key = "held-grid";
    had_map.active = true;
    require(spkhost::prepare_dodge_burn_map(empty_brush, subject, w, h, brush_json, "", had_map, plan,
                                            error),
            error);
    require(plan.upload && plan.clear, "all-zero grid did not clear an existing map");

    // A malformed plan input is a failure, not a crash.
    require(!spkhost::prepare_dodge_burn_map(radial, subject, 0, h, radial_json, "", state, plan, error),
            "zero-width grid was accepted");
    require(!spkhost::prepare_dodge_burn_map(radial, subject, 5000, h, radial_json, "", state, plan,
                                             error),
            "oversized grid was accepted");
}

}  // namespace

int main() {
    group("wire parsing", parse_rules);
    group("activity and subject detection", activity_rules);
    group("tier sizing and session mirror", sizing_rules);
    group("coverage math", coverage_math);
    group("subject refinement locality", refinement_locality);
    group("determinism", determinism);
    group("per-tier cache plan", cache_plan);
    if (failures == 0) std::cout << "PASS host optical dodge/burn\n";
    else std::cout << failures << " group(s) failed\n";
    return failures == 0 ? 0 : 1;
}
