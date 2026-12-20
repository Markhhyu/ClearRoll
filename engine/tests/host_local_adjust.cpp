// host_local_adjust.cpp -- local-adjust parsing and mask tests.
//
// Covers the linear/radial wire shape that shipped in v1.8.0 and the subject
// layer added on top: string/numeric kind parsing, clamping, the segmented
// matte's centre/corner weights, invert, determinism, resolution independence
// and the degenerate-input fallback. Self-contained: local_adjust.cpp,
// subject_mask.cpp and core/json.cpp are the only objects it needs, so the
// test runs without a Vulkan device or the engine.

#include "local_adjust.hpp"
#include "subject_mask.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdlib>
#include <cstdio>
#include <cstring>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace {

void require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

struct Image {
    uint32_t w = 0, h = 0;
    std::vector<float> rgb;
};

// A synthetic portrait: a cool graded background, a warm centred head and
// shoulders, and a vignette. It is analytic in normalised coordinates, so the
// same scene can be rendered at any output size for the resolution test.
Image make_scene(uint32_t w, uint32_t h) {
    Image img;
    img.w = w;
    img.h = h;
    img.rgb.resize(size_t(w) * h * 3);
    for (uint32_t y = 0; y < h; ++y) {
        for (uint32_t x = 0; x < w; ++x) {
            const double nx = (double(x) + 0.5) / double(w);
            const double ny = (double(y) + 0.5) / double(h);
            double r = 0.02 + 0.05 * nx + 0.03 * ny;
            double g = 0.04 + 0.06 * nx + 0.05 * ny;
            double b = 0.09 + 0.08 * (1.0 - nx) + 0.04 * ny;
            const double ex = (nx - 0.5) / 0.16;
            const double ey = (ny - 0.46) / 0.21;
            bool subject = ex * ex + ey * ey <= 1.0;
            if (ny > 0.64 && ny < 0.99 && std::abs(nx - 0.5) < 0.20 + 0.25 * (ny - 0.64)) subject = true;
            if (subject) {
                const double shade = 1.0 - 0.25 * std::max(0.0, ny - 0.35);
                r = 0.52 * shade;
                g = 0.31 * shade;
                b = 0.20 * shade;
                const double cheek = std::exp(-((nx - 0.46) * (nx - 0.46) + (ny - 0.42) * (ny - 0.42)) / 0.0025);
                r += 0.08 * cheek;
                g += 0.02 * cheek;
            }
            const double vignette = 1.0 - 0.25 * ((nx - 0.5) * (nx - 0.5) + (ny - 0.5) * (ny - 0.5));
            const size_t i = (size_t(y) * w + x) * 3;
            img.rgb[i + 0] = float(r * vignette);
            img.rgb[i + 1] = float(g * vignette);
            img.rgb[i + 2] = float(b * vignette);
        }
    }
    return img;
}

spk::Json make_layer(const std::string& kind, bool invert, double feather, double exposure) {
    spk::Json layer = spk::Json::object();
    layer.set("kind", spk::Json(kind));
    layer.set("invert", spk::Json(invert));
    layer.set("feather", spk::Json(feather));
    layer.set("exposure", spk::Json(exposure));
    return layer;
}

spk::Json make_adjustments(spk::Json layer) {
    spk::Json layers = spk::Json::array();
    layers.push(std::move(layer));
    spk::Json adjustments = spk::Json::object();
    adjustments.set("localAdjustments", std::move(layers));
    return adjustments;
}

std::vector<spkhost::LocalLayer> parse_layers(const spk::Json& adjustments) {
    std::vector<spkhost::LocalLayer> layers;
    std::string error;
    require(spkhost::parse_local_layers(adjustments, layers, error), error.c_str());
    return layers;
}

// One-point brush stroke in normalised coordinates, shared by the brush and
// refined-subject cases.
spk::Json make_stroke(double x, double y, double radius, bool erase) {
    spk::Json pt = spk::Json::array();
    pt.push(spk::Json(x));
    pt.push(spk::Json(y));
    spk::Json pts = spk::Json::array();
    pts.push(std::move(pt));
    spk::Json s = spk::Json::object();
    s.set("points", std::move(pts));
    s.set("radius", spk::Json(radius));
    s.set("feather", spk::Json(0.2));
    if (erase) s.set("erase", spk::Json(true));
    return s;
}

std::vector<float> graded(const Image& img, const std::vector<spkhost::LocalLayer>& layers) {
    std::vector<float> out = img.rgb;
    spkhost::apply_local_layers(out.data(), img.w, img.h, layers);
    return out;
}

// PV2 semantics: the same weights plus opacity, the range restrictions and the
// monochrome control, which the encoded path deliberately ignores.
std::vector<float> graded_linear(const Image& img, const std::vector<spkhost::LocalLayer>& layers) {
    std::vector<float> out = img.rgb;
    spkhost::apply_local_layers(out.data(), img.w, img.h, layers, {}, nullptr, nullptr, true);
    return out;
}

// A single +1 EV subject/background layer multiplies by 2^weight, so the
// weight can be read back out of the graded frame at any pixel.
double recovered_weight(const Image& img, const std::vector<float>& out, uint32_t x, uint32_t y, double ev) {
    const size_t i = (size_t(y) * img.w + x) * 3;
    require(img.rgb[i] > 1e-6f, "test pixel must be lit");
    return std::log2(double(out[i]) / double(img.rgb[i])) / ev;
}

double time_mask_build(const Image& img, int repetitions) {
    double sink = 0.0;
    const auto start = std::chrono::steady_clock::now();
    for (int i = 0; i < repetitions; ++i) {
        const spkhost::SubjectMask mask = spkhost::build_subject_mask(img.rgb.data(), img.w, img.h);
        sink += mask.sdf.empty() ? 0.0 : double(mask.sdf.front());
    }
    const auto end = std::chrono::steady_clock::now();
    if (sink == 123456789.0) std::fprintf(stderr, "unreachable\n");
    return std::chrono::duration<double, std::milli>(end - start).count() / double(repetitions);
}

void test_parse() {
    std::vector<spkhost::LocalLayer> layers;
    std::string error;

    const char* kinds[3] = {"linear", "radial", "subject"};
    for (int k = 0; k < 3; ++k) {
        error.clear();
        layers.clear();
        require(spkhost::parse_local_layers(make_adjustments(make_layer(kinds[k], false, 0.35, 0.0)), layers, error),
                "string kind parses");
        require(layers.size() == 1 && layers[0].kind == k, "string kind maps to the enum");
    }
    for (int k = 0; k < 3; ++k) {
        spk::Json layer = spk::Json::object();
        layer.set("kind", spk::Json(double(k)));
        layers.clear();
        require(spkhost::parse_local_layers(make_adjustments(layer), layers, error), "numeric kind parses");
        require(layers.size() == 1 && layers[0].kind == k, "numeric kind maps to the enum");
    }

    spk::Json unknown = spk::Json::object();
    unknown.set("kind", spk::Json(std::string("luminance")));
    error.clear();
    require(!spkhost::parse_local_layers(make_adjustments(unknown), layers, error),
            "unknown string kind is rejected");
    require(error.find("kind") != std::string::npos, "unknown-kind error names the field");
    spk::Json unknown_number = spk::Json::object();
    unknown_number.set("kind", spk::Json(7.0));
    error.clear();
    require(!spkhost::parse_local_layers(make_adjustments(unknown_number), layers, error),
            "unknown numeric kind is rejected");

    spk::Json clamped = spk::Json::object();
    clamped.set("kind", spk::Json(std::string("subject")));
    clamped.set("x0", spk::Json(-2.0));
    clamped.set("y1", spk::Json(3.0));
    clamped.set("cx", spk::Json(5.0));
    clamped.set("cy", spk::Json(-9.0));
    clamped.set("radius", spk::Json(0.0));
    clamped.set("radiusY", spk::Json(0.0));
    clamped.set("angle", spk::Json(900.0));
    clamped.set("feather", spk::Json(9.0));
    clamped.set("exposure", spk::Json(-10.0));
    clamped.set("contrast", spk::Json(1000.0));
    clamped.set("invert", spk::Json(true));
    layers.clear();
    error.clear();
    require(spkhost::parse_local_layers(make_adjustments(clamped), layers, error), "clamped layer parses");
    const spkhost::LocalLayer& layer = layers.at(0);
    require(layer.kind == 2, "clamped layer stays a subject layer");
    require(layer.x0 == -1.0 && layer.y1 == 2.0, "normalised coordinates clamp");
    require(layer.cx == 2.0 && layer.cy == -1.0, "centre clamps");
    require(layer.radius == 0.01 && layer.radius_y == 0.02, "radii clamp");
    require(layer.angle == 360.0, "angle clamps");
    require(layer.feather == 2.0, "feather clamps");
    require(layer.exposure_ev == -4.0 && layer.contrast == 100.0, "grades clamp");
    require(layer.invert, "invert survives");

    spk::Json defaults = spk::Json::object();
    defaults.set("kind", spk::Json(std::string("linear")));
    layers.clear();
    error.clear();
    require(spkhost::parse_local_layers(make_adjustments(defaults), layers, error), "default layer parses");
    require(layers.at(0).x0 == 0.5 && layers.at(0).y0 == 0.0 && layers.at(0).x1 == 0.5 && layers.at(0).y1 == 1.0,
            "linear defaults unchanged");
    require(layers.at(0).radius == 0.5 && layers.at(0).radius_y == 0.0 && layers.at(0).angle == 0.0 && layers.at(0).feather == 0.35,
            "geometry defaults unchanged");

    spk::Json bad_invert = spk::Json::object();
    bad_invert.set("kind", spk::Json(std::string("subject")));
    bad_invert.set("invert", spk::Json(1.0));
    error.clear();
    require(!spkhost::parse_local_layers(make_adjustments(bad_invert), layers, error),
            "non-boolean invert is rejected");
}

void test_subject_scene() {
    const Image img = make_scene(512, 384);
    const spkhost::SubjectMask mask = spkhost::build_subject_mask(img.rgb.data(), img.w, img.h);
    require(mask.w > 0 && mask.h > 0, "subject mask has a working grid");
    require(mask.sdf.size() == size_t(mask.w) * size_t(mask.h), "subject mask covers the grid");
    require(std::max(mask.w, mask.h) <= 384u, "working long edge is at most 384");
    for (float value : mask.sdf) require(std::isfinite(value), "subject mask is finite");
    size_t covered = 0;
    for (float value : mask.sdf) covered += value >= 0.0f ? 1 : 0;
    std::cout << "subject mask grid " << mask.w << "x" << mask.h << ": centre sdf "
              << mask.sample(0.5, 0.5) << ", corner sdf " << mask.sample(0.02, 0.02) << ", coverage "
              << (100.0 * double(covered) / double(mask.sdf.size())) << "%\n";
    require(mask.sample(0.5, 0.5) > 0.08, "subject centre lies inside the matte");
    require(mask.sample(0.02, 0.02) < -0.15, "top-left corner lies outside the matte");
    require(mask.sample(0.05, 0.5) < 0.0 && mask.sample(0.5, 0.10) < 0.0, "background is outside the matte");

    const std::vector<spkhost::LocalLayer> layers =
        parse_layers(make_adjustments(make_layer("subject", false, 0.35, 1.0)));
    const std::vector<float> out = graded(img, layers);
    const double centre = recovered_weight(img, out, 256, 192, 1.0);
    const double corner = recovered_weight(img, out, 2, 2, 1.0);
    const uint32_t corners[3][2] = {{510, 2}, {2, 381}, {510, 381}};
    for (const auto& c : corners)
        require(recovered_weight(img, out, c[0], c[1], 1.0) < 0.2, "every corner is background");
    std::cout << "subject mask: centre weight " << centre << ", corner weight " << corner << "\n";
    require(centre > 0.8, "centre weight is above 0.8");
    require(corner < 0.2, "corner weight is below 0.2");
    // A portrait's shoulders reach the bottom border. If the border band were
    // allowed to teach them as background, the matte would end at the chest.
    const double shoulder = recovered_weight(img, out, 256, 326, 1.0);
    std::cout << "subject mask: shoulder weight " << shoulder << "\n";
    require(shoulder > 0.8, "subject touching the bottom edge stays in the matte");

    const std::vector<spkhost::LocalLayer> inverted =
        parse_layers(make_adjustments(make_layer("subject", true, 0.35, 1.0)));
    const std::vector<float> inverted_out = graded(img, inverted);
    const double inverted_centre = recovered_weight(img, inverted_out, 256, 192, 1.0);
    const double inverted_corner = recovered_weight(img, inverted_out, 2, 2, 1.0);
    std::cout << "subject mask inverted: centre weight " << inverted_centre << ", corner weight "
              << inverted_corner << "\n";
    require(inverted_centre < 0.2, "invert turns the centre into background");
    require(inverted_corner > 0.8, "invert turns the corner into subject");
}

// The Develop overlay draws `mask_preview`, which must be the very weights the
// grade uses -- same geometry, same matte, same feather -- quantised once to
// UNORM8 and nothing else. A second, overlay-only mask model would let the
// painted region disagree with the graded pixels.
uint8_t coverage_at(const std::vector<uint8_t>& coverage, uint32_t w, uint32_t h, double nx,
                    double ny) {
    const uint32_t x = std::min<uint32_t>(w - 1, uint32_t(nx * double(w)));
    const uint32_t y = std::min<uint32_t>(h - 1, uint32_t(ny * double(h)));
    return coverage[size_t(y) * w + x];
}

void test_mask_coverage() {
    const Image img = make_scene(512, 384);
    const uint32_t w = 256, h = 192;
    const spkhost::SubjectMask subject = spkhost::build_subject_mask(img.rgb.data(), img.w, img.h);

    // Radial: full at the centre, empty in the corner; invert is the complement.
    const std::vector<spkhost::LocalLayer> radial =
        parse_layers(make_adjustments(make_layer("radial", false, 0.35, 1.0)));
    const std::vector<uint8_t> coverage = spkhost::mask_coverage(radial[0], w, h, subject);
    require(coverage.size() == size_t(w) * h, "coverage is exactly one byte per cell");
    require(coverage_at(coverage, w, h, 0.5, 0.5) == 255, "radial coverage is full at the centre");
    require(coverage_at(coverage, w, h, 0.02, 0.02) == 0, "radial coverage is empty in the corner");
    const std::vector<spkhost::LocalLayer> radial_inverted =
        parse_layers(make_adjustments(make_layer("radial", true, 0.35, 1.0)));
    const std::vector<uint8_t> inverted = spkhost::mask_coverage(radial_inverted[0], w, h, subject);
    require(coverage_at(inverted, w, h, 0.5, 0.5) == 0, "inverted radial is empty at the centre");
    require(coverage_at(inverted, w, h, 0.02, 0.02) == 255, "inverted radial is full in the corner");

    // Coverage is geometry only: a different exposure must not move a byte.
    const std::vector<spkhost::LocalLayer> graded_layer =
        parse_layers(make_adjustments(make_layer("radial", false, 0.35, -2.5)));
    require(spkhost::mask_coverage(graded_layer[0], w, h, subject) == coverage,
            "coverage ignores the layer's colour grade");

    // Linear gradient: both plateaus are saturated, so any grid size agrees.
    spk::Json linear_layer = make_layer("linear", false, 0.35, 1.0);
    linear_layer.set("x0", spk::Json(0.2));
    linear_layer.set("y0", spk::Json(0.5));
    linear_layer.set("x1", spk::Json(0.8));
    linear_layer.set("y1", spk::Json(0.5));
    const std::vector<spkhost::LocalLayer> linear = parse_layers(make_adjustments(std::move(linear_layer)));
    const std::vector<uint8_t> gradient = spkhost::mask_coverage(linear[0], w, h, subject);
    require(coverage_at(gradient, w, h, 0.95, 0.5) == 255, "linear gradient saturates after its end");
    require(coverage_at(gradient, w, h, 0.05, 0.5) == 0, "linear gradient saturates before its start");
    const std::vector<uint8_t> coarse = spkhost::mask_coverage(linear[0], w / 2, h / 2, subject);
    require(coverage_at(coarse, w / 2, h / 2, 0.95, 0.5) == 255 &&
                coverage_at(coarse, w / 2, h / 2, 0.05, 0.5) == 0,
            "linear plateaus are grid-size independent");

    // Brush strokes are defined in normalised coordinates, so the preview and
    // the full render cover the same image region.
    spk::Json brush_layer = make_layer("brush", false, 0.35, 1.0);
    spk::Json strokes = spk::Json::array();
    strokes.push(make_stroke(0.5, 0.5, 0.1, false));
    brush_layer.set("strokes", std::move(strokes));
    const std::vector<spkhost::LocalLayer> brush = parse_layers(make_adjustments(std::move(brush_layer)));
    const std::vector<uint8_t> painted = spkhost::mask_coverage(brush[0], w, h, subject);
    require(coverage_at(painted, w, h, 0.5, 0.5) > 250, "a brush stroke covers its centre");
    require(coverage_at(painted, w, h, 0.95, 0.95) == 0, "a brush stroke leaves the corner empty");

    // Subject/background: the preview reuses the segmented matte, so the head
    // is covered and the corners are not.
    const std::vector<spkhost::LocalLayer> person =
        parse_layers(make_adjustments(make_layer("subject", false, 0.35, 1.0)));
    const std::vector<uint8_t> matte = spkhost::mask_coverage(person[0], w, h, subject);
    require(coverage_at(matte, w, h, 0.5, 0.5) > 200, "the matte covers the subject's centre");
    require(coverage_at(matte, w, h, 0.02, 0.02) < 20, "the matte leaves the corner as background");
    require(coverage_at(matte, w, h, 0.98, 0.5) < 20, "the matte leaves the side as background");
    // Background is the same matte inverted, not a second segmentation.
    const std::vector<spkhost::LocalLayer> background =
        parse_layers(make_adjustments(make_layer("subject", true, 0.35, 1.0)));
    const std::vector<uint8_t> outside = spkhost::mask_coverage(background[0], w, h, subject);
    require(coverage_at(outside, w, h, 0.5, 0.5) < 20, "inverted subject is empty at the centre");
    require(coverage_at(outside, w, h, 0.02, 0.02) > 200, "inverted subject covers the corner");

    // The preview is a read-only view: repeating it is bit-exact.
    require(spkhost::mask_coverage(person[0], w, h, subject) == matte,
            "coverage repeat is bit-exact");
    std::cout << "mask coverage: radial centre " << int(coverage_at(coverage, w, h, 0.5, 0.5))
              << ", corner " << int(coverage_at(coverage, w, h, 0.02, 0.02)) << ", subject centre "
              << int(coverage_at(matte, w, h, 0.5, 0.5)) << ", corner "
              << int(coverage_at(matte, w, h, 0.02, 0.02)) << "\n";
}

// A flat colour patch at a chosen linear value, wide enough for the "every
// pixel" linear mask below.
Image make_flat(uint32_t w, uint32_t h, double r, double g, double b) {
    Image img;
    img.w = w;
    img.h = h;
    img.rgb.resize(size_t(w) * h * 3);
    for (size_t i = 0; i < size_t(w) * h; ++i) {
        img.rgb[i * 3 + 0] = float(r);
        img.rgb[i * 3 + 1] = float(g);
        img.rgb[i * 3 + 2] = float(b);
    }
    return img;
}

// A mask that covers the whole frame: the linear gradient from (0,0) to (0,0)
// degenerates to "to the right of x0", and x0 = -1 is off the frame.
spk::Json full_frame_mask(const std::string& grade = "exposure") {
    spk::Json layer = make_layer("linear", false, 0.35, grade == "exposure" ? 1.0 : 0.0);
    layer.set("x0", spk::Json(-1.0));
    layer.set("y0", spk::Json(0.0));
    layer.set("x1", spk::Json(-1.0));
    layer.set("y1", spk::Json(0.0));
    return layer;
}

// The three WP-3C controls share one source with the GPU shader: they must
// narrow the *mask*, not only the grade, and the encoded path must ignore them
// so an old PV1 photograph keeps its pixels.
void test_range_and_monochrome() {
    const uint32_t w = 8, h = 8;
    // log2(Y / 0.18) is -1.85 at 0.05 and +1.47 at 0.50, i.e. tone 0.415 and
    // 0.747 after the [-6, +4] stop mapping.
    const Image dark = make_flat(w, h, 0.05, 0.05, 0.05);
    const Image bright = make_flat(w, h, 0.5, 0.5, 0.5);

    spk::Json luma = full_frame_mask();
    luma.set("lumaLow", spk::Json(0.6));
    luma.set("lumaHigh", spk::Json(1.0));
    const std::vector<spkhost::LocalLayer> window = parse_layers(make_adjustments(std::move(luma)));
    const std::vector<float> lit = graded_linear(bright, window);
    const std::vector<float> kept = graded_linear(dark, window);
    require(std::abs(double(lit[0]) / 0.5 - 2.0) < 1e-5, "a luma window grades the band it selects");
    require(kept == dark.rgb, "a luma window leaves the rest of the frame untouched");

    // Colour range: a red patch is inside a 30-degree window around 0 degrees,
    // a neutral patch is not (its saturation floor fails).
    const Image red = make_flat(w, h, 0.5, 0.02, 0.02);
    const Image grey = make_flat(w, h, 0.2, 0.2, 0.2);
    spk::Json colour = full_frame_mask();
    colour.set("colorHue", spk::Json(0.0));
    colour.set("colorTolerance", spk::Json(30.0));
    colour.set("colorSaturation", spk::Json(0.25));
    const std::vector<spkhost::LocalLayer> hue = parse_layers(make_adjustments(std::move(colour)));
    const std::vector<float> red_lit = graded_linear(red, hue);
    const std::vector<float> grey_kept = graded_linear(grey, hue);
    require(std::abs(double(red_lit[0]) / 0.5 - 2.0) < 1e-5, "a hue window grades the hue it selects");
    require(grey_kept == grey.rgb, "a hue window leaves neutrals alone");

    // Opacity scales the weight: half strength on a +1 EV layer is a 1.414x
    // gain, not a 2x one.
    spk::Json half = full_frame_mask();
    half.set("opacity", spk::Json(0.5));
    const std::vector<spkhost::LocalLayer> dimmed = parse_layers(make_adjustments(std::move(half)));
    const std::vector<float> dim = graded_linear(bright, dimmed);
    require(std::abs(double(dim[0]) / 0.5 - std::sqrt(2.0)) < 1e-5, "opacity scales the grade weight");

    // Monochrome: every channel becomes the mask-weighted luma.
    spk::Json mono = full_frame_mask("none");
    mono.set("grayscale", spk::Json(100.0));
    const std::vector<spkhost::LocalLayer> photo = parse_layers(make_adjustments(std::move(mono)));
    const std::vector<float> flat = graded_linear(red, photo);
    require(flat[0] == flat[1] && flat[1] == flat[2], "100 % monochrome removes the channel difference");

    // The encoded path (PV1) ignores the three new fields: the same layer
    // grades exactly like a layer without them, so an old photograph cannot
    // drift even if a sidecar carries the fields.
    const std::vector<spkhost::LocalLayer> untouched = parse_layers(make_adjustments(full_frame_mask()));
    require(graded(bright, window) == graded(bright, untouched), "the encoded path ignores a luma window");
    require(graded(red, hue) == graded(red, untouched), "the encoded path ignores a hue window");
    require(graded(bright, dimmed) == graded(bright, untouched), "the encoded path ignores opacity");
    require(graded(red, photo) == red.rgb, "the encoded path ignores monochrome");

    // Coverage is geometry only, so the overlay and the grade cannot disagree.
    const std::vector<uint8_t> plain = spkhost::mask_coverage(window[0], w, h, {});
    for (uint8_t value : plain) require(value == 255, "a full-frame mask covers every cell");

    std::cout << "range masks: luma band " << lit[0] << ", hue band " << red_lit[0] << ", opacity "
              << dim[0] << ", monochrome " << flat[0] << "\n";
}

// The eye is an exact off switch: a hidden layer is not graded, on either
// pipeline, and its mask preview is empty so `O` cannot draw a stale mask.
void test_layer_visibility() {
    const uint32_t w = 8, h = 8;
    const Image bright = make_flat(w, h, 0.5, 0.5, 0.5);
    spk::Json hidden = full_frame_mask();
    hidden.set("enabled", spk::Json(false));
    const std::vector<spkhost::LocalLayer> hidden_layers = parse_layers(make_adjustments(std::move(hidden)));
    require(graded(bright, hidden_layers) == bright.rgb, "a hidden layer does not grade the encoded path");
    require(graded_linear(bright, hidden_layers) == bright.rgb, "a hidden layer does not grade the linear path");
    const std::vector<uint8_t> coverage = spkhost::mask_coverage(hidden_layers[0], w, h, {});
    require(coverage.size() == size_t(w) * h, "a hidden mask still reports a grid");
    for (uint8_t value : coverage) require(value == 0, "a hidden mask previews as empty");

    // The same layer, visible, is graded and previews as full coverage.
    const std::vector<spkhost::LocalLayer> shown = parse_layers(make_adjustments(full_frame_mask()));
    require(graded_linear(bright, shown) != bright.rgb, "a visible layer grades the linear path");
    const std::vector<uint8_t> visible = spkhost::mask_coverage(shown[0], w, h, {});
    for (uint8_t value : visible) require(value == 255, "a visible full-frame mask previews as full");
    std::cout << "layer visibility: hidden leaves " << bright.rgb[0] << ", visible grades to "
              << graded_linear(bright, shown)[0] << "\n";
}

// A component shape folded into one mask: union covers both shapes, intersect
// keeps only the overlap, subtract carves the second shape out. The layer keeps
// a single grade, so the numbers below are the same +1 EV everywhere.
spk::Json component(const char* kind, const char* op, double cx, double cy, double radius) {
    spk::Json c = spk::Json::object();
    c.set("kind", spk::Json(std::string(kind)));
    c.set("op", spk::Json(std::string(op)));
    c.set("cx", spk::Json(cx));
    c.set("cy", spk::Json(cy));
    c.set("radius", spk::Json(radius));
    c.set("feather", spk::Json(0.05));
    return c;
}

void test_boolean_components() {
    const uint32_t w = 32, h = 16;
    const Image flat = make_flat(w, h, 0.2, 0.2, 0.2);
    // A primary gradient covering the right half, so the second shape can add
    // to it (union), overlap it (intersect) or cut it (subtract).
    const auto build = [](const char* op) {
        spk::Json layer = make_layer("linear", false, 0.02, 1.0);
        layer.set("x0", spk::Json(0.5));
        layer.set("y0", spk::Json(0.5));
        layer.set("x1", spk::Json(0.5));
        layer.set("y1", spk::Json(0.5));
        spk::Json list = spk::Json::array();
        list.push(component("radial", op, 0.5, 0.5, 0.3));
        layer.set("components", std::move(list));
        return layer;
    };
    // Left quarter, right quarter (inside the gradient) and centre (inside the
    // radial). Values are read back as weight = log2(gain).
    const auto weight_at = [&](const std::vector<float>& out, uint32_t x) {
        return std::log2(double(out[size_t(8) * w * 3 + size_t(x) * 3]) / 0.2);
    };
    const auto checked = [&](const char* op, double left, double right, double centre) {
        const std::vector<spkhost::LocalLayer> layers = parse_layers(make_adjustments(build(op)));
        const std::vector<float> out = graded_linear(flat, layers);
        require(std::abs(weight_at(out, 2) - left) < 0.02, (std::string(op) + ": left quarter").c_str());
        require(std::abs(weight_at(out, 30) - right) < 0.02, (std::string(op) + ": right quarter").c_str());
        require(std::abs(weight_at(out, 16) - centre) < 0.02, (std::string(op) + ": centre").c_str());
        return out;
    };
    // The degenerate gradient covers x >= 0.5 at weight 1, x < 0.5 at 0.
    checked("union", 0.0, 1.0, 1.0);
    checked("intersect", 0.0, 0.0, 1.0);
    checked("subtract", 0.0, 1.0, 0.0);

    // Make the overlap visible: a radial primary covering everything plus a
    // radial component in the centre.
    const auto overlap = [](const char* op) {
        spk::Json layer = make_layer("radial", false, 0.05, 1.0);
        layer.set("cx", spk::Json(0.5));
        layer.set("cy", spk::Json(0.5));
        layer.set("radius", spk::Json(1.6));
        layer.set("radiusY", spk::Json(1.6));
        spk::Json list = spk::Json::array();
        list.push(component("radial", op, 0.5, 0.5, 0.25));
        layer.set("components", std::move(list));
        return layer;
    };
    const auto overlap_weight = [&](const char* op, uint32_t x) {
        const std::vector<spkhost::LocalLayer> layers = parse_layers(make_adjustments(overlap(op)));
        const std::vector<float> out = graded_linear(flat, layers);
        return std::log2(double(out[size_t(8) * w * 3 + size_t(x) * 3]) / 0.2);
    };
    require(std::abs(overlap_weight("subtract", 16)) < 0.02, "subtract removes the component area");
    require(overlap_weight("subtract", 1) > 0.9, "subtract keeps the rest at full weight");
    require(std::abs(overlap_weight("intersect", 16) - 1.0) < 0.05, "intersect keeps the overlap at full weight");
    require(std::abs(overlap_weight("intersect", 1)) < 0.02, "intersect drops the rest");

    // The combined mask is what `O` previews, and the component count is capped.
    const std::vector<spkhost::LocalLayer> unioned = parse_layers(make_adjustments(overlap("union")));
    const std::vector<uint8_t> coverage = spkhost::mask_coverage(unioned[0], w, h, {});
    require(coverage[size_t(8) * w + 16] == 255, "union previews the centre at full coverage");
    require(coverage[size_t(8) * w + 1] == 255, "union previews the primary area");
    spk::Json too_many = overlap("union");
    spk::Json five = spk::Json::array();
    for (int i = 0; i < 5; ++i) five.push(component("radial", "union", 0.5, 0.5, 0.2));
    too_many.set("components", std::move(five));
    std::vector<spkhost::LocalLayer> rejected;
    std::string error;
    require(!spkhost::parse_local_layers(make_adjustments(too_many), rejected, error),
            "more than four components is a bad request");
    std::cout << "boolean components: subtract centre " << overlap_weight("subtract", 16) << ", edge "
              << overlap_weight("subtract", 1) << "\n";
}

// Local clarity adds back the detail a blurred copy removed, inside the mask
// and scaled by its weight. The plane is built from the frame, so the test uses
// a one-pixel checkerboard the Gaussian flattens.
void test_clarity() {
    const uint32_t w = 32, h = 16;
    Image img = make_flat(w, h, 0.18, 0.18, 0.18);
    // Detail only on the right half; the mask selects the same half, so the left
    // half has to stay exactly at mid grey.
    for (uint32_t y = 0; y < h; ++y)
        for (uint32_t x = w / 2; x < w; ++x) {
            const double value = ((x + y) & 1u) ? 0.30 : 0.10;
            float* p = &img.rgb[(size_t(y) * w + x) * 3];
            p[0] = p[1] = p[2] = float(value);
        }
    const auto layer = [](double clarity) {
        spk::Json l = make_layer("linear", false, 0.02, 0.0);
        l.set("x0", spk::Json(0.5));
        l.set("y0", spk::Json(0.0));
        l.set("x1", spk::Json(0.5));
        l.set("y1", spk::Json(0.0));
        l.set("clarity", spk::Json(clarity));
        return l;
    };
    // Contrast between two neighbours on the checkerboard row.
    const auto contrast = [&](const std::vector<float>& out) {
        const size_t row = size_t(8) * w;
        return std::abs(double(out[(row + 20) * 3]) - double(out[(row + 21) * 3]));
    };
    const auto left = [&](const std::vector<float>& out) {
        return double(out[(size_t(8) * w + 4) * 3]);
    };
    const double base = contrast(img.rgb);
    const std::vector<float> boosted = graded_linear(img, parse_layers(make_adjustments(layer(100.0))));
    const std::vector<float> softened = graded_linear(img, parse_layers(make_adjustments(layer(-100.0))));
    require(contrast(boosted) > base * 1.2, "positive clarity adds local contrast inside the mask");
    require(contrast(softened) < base * 0.8, "negative clarity removes local contrast inside the mask");
    require(left(boosted) == left(img.rgb) && left(softened) == left(img.rgb),
            "clarity leaves the pixels outside the mask alone");
    // The encoded path has no clarity plane; the field must not leak into PV1.
    require(graded(img, parse_layers(make_adjustments(layer(100.0)))) == img.rgb,
            "the encoded path ignores local clarity");
    std::cout << "clarity: base " << base << ", +100 " << contrast(boosted) << ", -100 " << contrast(softened)
              << "\n";
}

void test_determinism() {
    const Image img = make_scene(512, 384);
    const spkhost::SubjectMask first = spkhost::build_subject_mask(img.rgb.data(), img.w, img.h);
    const spkhost::SubjectMask second = spkhost::build_subject_mask(img.rgb.data(), img.w, img.h);
    require(first.w == second.w && first.h == second.h, "repeat grid matches");
    require(first.sdf == second.sdf, "mask repeat is bit-exact");
    const std::vector<spkhost::LocalLayer> layers =
        parse_layers(make_adjustments(make_layer("subject", false, 0.35, 0.5)));
    const std::vector<float> out_a = graded(img, layers);
    const std::vector<float> out_b = graded(img, layers);
    require(out_a.size() == out_b.size() &&
                std::memcmp(out_a.data(), out_b.data(), out_a.size() * sizeof(float)) == 0,
            "grade repeat is bit-exact");
}

void test_resolution_independence() {
    const uint32_t sizes[3][2] = {{256, 192}, {512, 384}, {1024, 768}};
    double centres[3] = {0.0, 0.0, 0.0};
    double corners[3] = {0.0, 0.0, 0.0};
    for (int i = 0; i < 3; ++i) {
        const Image img = make_scene(sizes[i][0], sizes[i][1]);
        const std::vector<spkhost::LocalLayer> layers =
            parse_layers(make_adjustments(make_layer("subject", false, 0.35, 1.0)));
        const std::vector<float> out = graded(img, layers);
        centres[i] = recovered_weight(img, out, sizes[i][0] / 2, sizes[i][1] / 2, 1.0);
        corners[i] = recovered_weight(img, out, 2, 2, 1.0);
    }
    std::cout << "subject mask by output size: 256x192 centre " << centres[0] << ", corner " << corners[0]
              << "; 512x384 centre " << centres[1] << ", corner " << corners[1]
              << "; 1024x768 centre " << centres[2] << ", corner " << corners[2] << "\n";
    for (int i = 0; i < 3; ++i) {
        for (int j = i + 1; j < 3; ++j) {
            require(std::abs(centres[i] - centres[j]) < 0.05, "centre weight is resolution independent");
            require(std::abs(corners[i] - corners[j]) < 0.05, "corner weight is resolution independent");
        }
    }
}

void test_fallbacks() {
    Image flat;
    flat.w = 512;
    flat.h = 384;
    flat.rgb.assign(size_t(flat.w) * flat.h * 3, 0.18f);
    const spkhost::SubjectMask fallback = spkhost::build_subject_mask(flat.rgb.data(), flat.w, flat.h);
    require(fallback.w > 0 && fallback.h > 0, "flat frame still has a mask");
    require(fallback.sample(0.5, 0.5) > 0.2, "flat frame falls back to the centre ellipse");
    require(fallback.sample(0.02, 0.02) < -0.1, "fallback ellipse has background corners");
    const std::vector<spkhost::LocalLayer> layers =
        parse_layers(make_adjustments(make_layer("subject", false, 0.35, 1.0)));
    const std::vector<float> out = graded(flat, layers);
    require(recovered_weight(flat, out, 256, 192, 1.0) > 0.8, "fallback centre is weighted");
    require(recovered_weight(flat, out, 2, 2, 1.0) < 0.2, "fallback corner is not weighted");

    const spkhost::SubjectMask null_mask = spkhost::build_subject_mask(nullptr, 512, 384);
    require(null_mask.sample(0.5, 0.5) > 0.2 && null_mask.sample(0.02, 0.02) < -0.1,
            "null frame falls back to the centre ellipse");

    Image noisy = make_scene(192, 144);
    for (size_t i = 0; i < noisy.rgb.size(); i += 17) noisy.rgb[i] = std::numeric_limits<float>::quiet_NaN();
    for (size_t i = 3; i < noisy.rgb.size(); i += 29) noisy.rgb[i] = -1.0f;
    for (size_t i = 5; i < noisy.rgb.size(); i += 31) noisy.rgb[i] = std::numeric_limits<float>::infinity();
    const spkhost::SubjectMask masked = spkhost::build_subject_mask(noisy.rgb.data(), noisy.w, noisy.h);
    require(masked.w > 0 && masked.h > 0, "NaN frame still has a mask");
    for (float value : masked.sdf) require(std::isfinite(value), "NaN frame produces a finite mask");

    Image tiny;
    tiny.w = 4;
    tiny.h = 3;
    tiny.rgb.assign(size_t(tiny.w) * tiny.h * 3, 0.1f);
    const spkhost::SubjectMask small = spkhost::build_subject_mask(tiny.rgb.data(), tiny.w, tiny.h);
    require(small.w == 4 && small.h == 3, "tiny frame keeps its grid");
    require(std::isfinite(small.sample(0.5, 0.5)), "tiny frame mask is finite");

    const spkhost::SubjectMask empty = spkhost::build_subject_mask(nullptr, 0, 0);
    require(empty.w == 0 && empty.h == 0 && empty.sample(0.5, 0.5) == 0.0f, "zero frame is empty");
}

void test_timing() {
    const Image small = make_scene(512, 384);
    const Image large = make_scene(1024, 768);
    const double small_ms = time_mask_build(small, 5);
    const double large_ms = time_mask_build(large, 3);
    std::cout << "subject mask build: " << small_ms << " ms at 512x384, " << large_ms
              << " ms at 1024x768\n";
    require(small_ms >= 0.0 && large_ms >= 0.0, "timing is finite");
}

void set_local_threads(const char* value) {
#ifdef _WIN32
    _putenv_s("SPEKTRALAB_LOCAL_THREADS", value ? value : "");
#else
    if (value) setenv("SPEKTRALAB_LOCAL_THREADS", value, 1);
    else unsetenv("SPEKTRALAB_LOCAL_THREADS");
#endif
}

void setenv_grade(const char* value) {
#ifdef _WIN32
    _putenv_s("SPEKTRALAB_LOCAL_GRADE", value ? value : "");
#else
    if (value) setenv("SPEKTRALAB_LOCAL_GRADE", value, 1);
    else unsetenv("SPEKTRALAB_LOCAL_GRADE");
#endif
}

// Every grade branch, on every mask kind, must match the one-thread result
// bit for bit. The parallel path is a row split of the same arithmetic.
int srgb8(float linear) {
    if (!(linear > 0.0f)) return 0;
    if (linear >= 1.0f) return 255;
    const float e = linear <= 0.0031308f ? 12.92f * linear : 1.055f * std::pow(linear, 1.0f / 2.4f) - 0.055f;
    return int(std::lround(std::clamp(e, 0.0f, 1.0f) * 255.0f));
}

// Float colour math is the default. It has to stay within one 8-bit code of
// the double path on a grade that exercises every knob, and the two thread
// counts of one precision stay bit-exact.
void test_float_grade_tolerance() {
    const Image img = make_scene(256, 192);
    spk::Json layers = spk::Json::array();
    spk::Json radial = make_layer("radial", false, 0.4, 0.8);
    radial.set("contrast", spk::Json(40.0));
    radial.set("saturation", spk::Json(-30.0));
    radial.set("temperature", spk::Json(25.0));
    radial.set("tint", spk::Json(-15.0));
    radial.set("highlights", spk::Json(20.0));
    radial.set("shadows", spk::Json(-25.0));
    layers.push(std::move(radial));
    layers.push(make_layer("linear", true, 0.5, -0.6));
    spk::Json adjustments = spk::Json::object();
    adjustments.set("localAdjustments", std::move(layers));
    const std::vector<spkhost::LocalLayer> parsed = parse_layers(adjustments);
    set_local_threads("1");
    setenv_grade("double");
    const std::vector<float> precise = graded(img, parsed);
    setenv_grade("float");
    const std::vector<float> narrow = graded(img, parsed);
    setenv_grade(nullptr);
    int max_code = 0;
    double max_linear = 0.0;
    for (size_t i = 0; i < precise.size(); ++i) {
        max_linear = std::max(max_linear, std::abs(double(precise[i]) - double(narrow[i])));
        max_code = std::max(max_code, std::abs(srgb8(precise[i]) - srgb8(narrow[i])));
    }
    std::cout << "local grade float vs double: max linear " << max_linear << ", max 8-bit code " << max_code
              << "\n";
    require(max_code <= 1, "float local grade moves an 8-bit code by more than 1");
    set_local_threads(nullptr);
}

void test_threads_bit_exact() {
    const Image img = make_scene(512, 384);
    spk::Json layers = spk::Json::array();
    layers.push(make_layer("linear", false, 0.35, 0.7));
    spk::Json radial = make_layer("radial", true, 0.2, -0.4);
    radial.set("contrast", spk::Json(25.0));
    radial.set("saturation", spk::Json(-15.0));
    radial.set("temperature", spk::Json(20.0));
    radial.set("tint", spk::Json(-10.0));
    radial.set("highlights", spk::Json(30.0));
    radial.set("shadows", spk::Json(-20.0));
    radial.set("cx", spk::Json(0.4));
    radial.set("cy", spk::Json(0.45));
    radial.set("radius", spk::Json(0.35));
    layers.push(std::move(radial));
    spk::Json stroke = spk::Json::object();
    spk::Json points = spk::Json::array();
    for (int i = 0; i < 8; ++i) {
        spk::Json point = spk::Json::array();
        point.push(spk::Json(0.2 + 0.08 * i));
        point.push(spk::Json(0.3 + 0.05 * (i % 3)));
        points.push(std::move(point));
    }
    stroke.set("points", std::move(points));
    stroke.set("radius", spk::Json(0.08));
    stroke.set("feather", spk::Json(0.4));
    spk::Json strokes = spk::Json::array();
    strokes.push(std::move(stroke));
    spk::Json brush = spk::Json::object();
    brush.set("kind", spk::Json(std::string("brush")));
    brush.set("exposure", spk::Json(0.6));
    brush.set("contrast", spk::Json(-12.0));
    brush.set("strokes", std::move(strokes));
    layers.push(std::move(brush));
    layers.push(make_layer("subject", false, 0.5, 0.35));
    spk::Json adjustments = spk::Json::object();
    adjustments.set("localAdjustments", std::move(layers));
    const std::vector<spkhost::LocalLayer> parsed = parse_layers(adjustments);

    set_local_threads("1");
    const auto serial_start = std::chrono::steady_clock::now();
    const std::vector<float> serial = graded(img, parsed);
    const double serial_ms =
        std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - serial_start).count();
    set_local_threads("4");
    const auto parallel_start = std::chrono::steady_clock::now();
    const std::vector<float> parallel = graded(img, parsed);
    const double parallel_ms =
        std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - parallel_start).count();
    const std::vector<float> again = graded(img, parsed);
    set_local_threads(nullptr);
    std::cout << "local grade threads: serial " << serial_ms << " ms, 4 workers " << parallel_ms
              << " ms at 512x384\n";
    require(serial.size() == parallel.size() &&
                std::memcmp(serial.data(), parallel.data(), serial.size() * sizeof(float)) == 0,
            "parallel local grade differs from the one-thread result");
    require(std::memcmp(parallel.data(), again.data(), parallel.size() * sizeof(float)) == 0,
            "parallel local grade is not repeatable");
}

void test_brush() {
    const Image img = make_scene(256, 192);
    spk::Json stroke = spk::Json::object();
    spk::Json points = spk::Json::array();
    spk::Json point = spk::Json::array();
    point.push(spk::Json(0.5));
    point.push(spk::Json(0.5));
    points.push(std::move(point));
    stroke.set("points", std::move(points));
    stroke.set("radius", spk::Json(0.2));
    stroke.set("feather", spk::Json(0.5));
    spk::Json strokes = spk::Json::array();
    strokes.push(std::move(stroke));
    spk::Json layer = spk::Json::object();
    layer.set("kind", spk::Json(std::string("brush")));
    layer.set("exposure", spk::Json(1.0));
    layer.set("strokes", std::move(strokes));
    const std::vector<spkhost::LocalLayer> layers = parse_layers(make_adjustments(std::move(layer)));
    require(layers.size() == 1 && layers[0].kind == 3, "brush parses as kind 3");
    require(layers[0].strokes.size() == 1, "brush stroke parses");
    const std::vector<float> out = graded(img, layers);
    const double centre = recovered_weight(img, out, 128, 96, 1.0);
    const double corner = recovered_weight(img, out, 2, 2, 1.0);
    std::cout << "brush mask: centre weight " << centre << ", corner weight " << corner << "\n";
    require(centre > 0.8, "brush centre is graded");
    require(corner < 0.2, "brush corner is untouched");

    // A just-created brush layer has no stroke yet. It must parse as a no-op,
    // not reject the whole local-adjustment delta.
    spk::Json empty = spk::Json::object();
    empty.set("kind", spk::Json(std::string("brush")));
    empty.set("exposure", spk::Json(1.0));
    empty.set("strokes", spk::Json::array());
    const std::vector<spkhost::LocalLayer> empty_layers = parse_layers(make_adjustments(std::move(empty)));
    require(empty_layers.size() == 1 && empty_layers[0].strokes.empty(), "empty brush parses");
    const std::vector<float> untouched = graded(img, empty_layers);
    require(std::memcmp(untouched.data(), img.rgb.data(), img.rgb.size() * sizeof(float)) == 0,
            "empty brush is a no-op");
}

void test_rotated_radial() {
    const Image img = make_scene(180, 120);
    spk::Json layer = spk::Json::object();
    layer.set("kind", spk::Json(std::string("radial")));
    layer.set("cx", spk::Json(0.5));
    layer.set("cy", spk::Json(0.5));
    layer.set("radius", spk::Json(0.25));
    layer.set("radiusY", spk::Json(0.08));
    layer.set("angle", spk::Json(90.0));
    layer.set("feather", spk::Json(0.2));
    layer.set("exposure", spk::Json(1.0));
    const std::vector<spkhost::LocalLayer> layers = parse_layers(make_adjustments(std::move(layer)));
    require(layers.size() == 1 && layers[0].angle == 90.0, "radial angle parses");
    const std::vector<float> out = graded(img, layers);
    // Rotated 90 deg: major axis is vertical (pixel distance 0.25*180 = 45px -> dvy = 45/120 = 0.375; take 0.2 of height = 24px -> inside 45px!)
    // Along horizontal axis (radiusY * H = 0.08 * 120 = 9.6px): 0.2 * W = 36px is far outside.
    const double vertical = recovered_weight(img, out, 90, 60 + 24, 1.0);
    const double horizontal = recovered_weight(img, out, 90 + 36, 60, 1.0);
    require(vertical > 0.9, "90-deg rotated radial major axis runs vertically");
    require(horizontal < 0.05, "90-deg rotated radial minor axis runs horizontally");

    // 45 deg diagonal ellipse: major axis lies along dx == dy in pixel space.
    spk::Json diag = spk::Json::object();
    diag.set("kind", spk::Json(std::string("radial")));
    diag.set("cx", spk::Json(0.5));
    diag.set("cy", spk::Json(0.5));
    diag.set("radius", spk::Json(0.25));
    diag.set("radiusY", spk::Json(0.06));
    diag.set("angle", spk::Json(45.0));
    diag.set("feather", spk::Json(0.2));
    diag.set("exposure", spk::Json(1.0));
    const std::vector<float> out_diag = graded(img, parse_layers(make_adjustments(std::move(diag))));
    const double on_major = recovered_weight(img, out_diag, 90 + 20, 60 + 20, 1.0);
    const double on_minor = recovered_weight(img, out_diag, 90 + 20, 60 - 20, 1.0);
    require(on_major > 0.9, "45-deg rotated radial major axis includes (+dx, +dy)");
    require(on_minor < 0.05, "45-deg rotated radial minor axis excludes (+dx, -dy)");
}

void test_model_probability_small_and_multi_subjects() {
    // Regression: a distant portrait (~1.3% of frame area, off-centre) must keep
    // its exact neural segmentation rather than falling back to the 60%x76% ellipse.
    constexpr uint32_t pw = 256, ph = 170;
    std::vector<float> prob(size_t(pw) * ph, 0.0f);
    for (uint32_t y = 58; y < 86; ++y) {
        for (uint32_t x = 152; x < 172; ++x) {
            prob[size_t(y) * pw + x] = 0.95f;
        }
    }
    const spkhost::SubjectMask small = spkhost::subject_mask_from_probability(prob, pw, ph, 384, 256);
    require(small.sample(162.0 / pw, 72.0 / ph) > 0.02f, "small distant subject stays foreground");
    require(small.sample(0.30, 0.50) < -0.05f, "background left of centre is not promoted by ellipse fallback");
    require(small.sample(0.50, 0.72) < -0.05f, "background below subject is not promoted by ellipse fallback");

    // Multi-person portrait: two substantial components stay, tiny stray wisp drops.
    std::fill(prob.begin(), prob.end(), 0.0f);
    for (uint32_t y = 50; y < 120; ++y) {
        for (uint32_t x = 50; x < 90; ++x) prob[size_t(y) * pw + x] = 0.95f;
        for (uint32_t x = 160; x < 192; ++x) prob[size_t(y) * pw + x] = 0.95f;
    }
    for (uint32_t y = 10; y < 15; ++y) {
        for (uint32_t x = 10; x < 15; ++x) prob[size_t(y) * pw + x] = 0.95f;
    }
    const spkhost::SubjectMask multi = spkhost::subject_mask_from_probability(prob, pw, ph, 384, 256);
    require(multi.sample(70.0 / pw, 85.0 / ph) > 0.02f, "primary subject stays foreground");
    require(multi.sample(176.0 / pw, 85.0 / ph) > 0.02f, "secondary subject stays foreground");
    require(multi.sample(12.0 / pw, 12.0 / ph) < -0.02f, "tiny disconnected wisp is removed");

    // Empty probability map still falls back safely to the centre ellipse.
    const std::vector<float> empty_prob(size_t(pw) * ph, 0.0f);
    const spkhost::SubjectMask fallback = spkhost::subject_mask_from_probability(empty_prob, pw, ph, 384, 256);
    require(fallback.sample(0.5, 0.5) > 0.2f && fallback.sample(0.02, 0.02) < -0.1f,
            "empty neural probability map falls back to centre ellipse");
}

void test_subject_brush_refinement() {
    const Image img = make_scene(256, 192);
    // Subject mask: add stroke on top-left background (0.08, 0.08), erase stroke on subject centre (0.5, 0.5).
    spk::Json layer = make_layer("subject", false, 0.05, 1.0);
    spk::Json strokes = spk::Json::array();
    strokes.push(make_stroke(0.08, 0.08, 0.06, false));
    strokes.push(make_stroke(0.50, 0.50, 0.06, true));
    layer.set("strokes", std::move(strokes));

    const std::vector<spkhost::LocalLayer> parsed = parse_layers(make_adjustments(std::move(layer)));
    require(parsed.size() == 1 && parsed[0].kind == 2 && parsed[0].strokes.size() == 2,
            "subject layer parses optional refinement strokes");
    const std::vector<float> out = graded(img, parsed);
    const double added_bg = recovered_weight(img, out, 20, 15, 1.0);      // (0.08, 0.08)
    const double erased_center = recovered_weight(img, out, 128, 96, 1.0); // (0.50, 0.50)
    const double untouched_shoulder = recovered_weight(img, out, 128, 160, 1.0); // (0.50, 0.83)
    const double untouched_corner = recovered_weight(img, out, 245, 15, 1.0);    // (0.96, 0.08)
    require(added_bg > 0.85, "subject add stroke raises background corner weight");
    require(erased_center < 0.10, "subject erase stroke clears subject centre weight");
    require(untouched_shoulder > 0.85, "untouched subject pixel remains selected");
    require(untouched_corner < 0.10, "untouched background corner remains excluded");

    // Background mask (invert=true): erase stroke removes from background, add stroke extends onto subject.
    spk::Json bg_layer = make_layer("subject", true, 0.05, 1.0);
    spk::Json bg_strokes = spk::Json::array();
    bg_strokes.push(make_stroke(0.08, 0.08, 0.06, true));  // erase from background
    bg_strokes.push(make_stroke(0.50, 0.50, 0.06, false)); // add onto subject
    bg_layer.set("strokes", std::move(bg_strokes));
    const std::vector<spkhost::LocalLayer> bg_parsed = parse_layers(make_adjustments(std::move(bg_layer)));
    const std::vector<float> bg_out = graded(img, bg_parsed);
    require(recovered_weight(img, bg_out, 20, 15, 1.0) < 0.10,
            "background mask erase stroke removes background corner");
    require(recovered_weight(img, bg_out, 128, 96, 1.0) > 0.85,
            "background mask add stroke includes subject centre");
    require(recovered_weight(img, bg_out, 245, 15, 1.0) > 0.85,
            "background mask untouched corner stays selected");

    // Ultra-fine brush radius (0.0005..0.005) and exact circular aspect ratio on a 3:2 frame.
    const Image rect = make_scene(600, 400);
    spk::Json fine = make_layer("brush", false, 0.2, 1.0);
    spk::Json fine_strokes = spk::Json::array();
    fine_strokes.push(make_stroke(0.5, 0.5, 0.01, false));  // 0.01 * 600 = 6 px circle in both X and Y
    fine.set("strokes", std::move(fine_strokes));
    const std::vector<spkhost::LocalLayer> fine_parsed = parse_layers(make_adjustments(std::move(fine)));
    require(fine_parsed[0].strokes[0].radius == 0.01, "fine radius parses");
    const std::vector<float> fine_out = graded(rect, fine_parsed);
    // 4 px from centre in X (304, 200) and 4 px in Y (300, 204) must both be inside the 6 px circle;
    // 8 px from centre in both X (308, 200) and Y (300, 208) must both be outside.
    require(recovered_weight(rect, fine_out, 304, 200, 1.0) > 0.85, "fine brush covers 4px horizontally");
    require(recovered_weight(rect, fine_out, 300, 204, 1.0) > 0.85, "fine brush covers 4px vertically (circular)");
    require(recovered_weight(rect, fine_out, 308, 200, 1.0) < 0.05, "fine brush stops outside 6px horizontally");
    require(recovered_weight(rect, fine_out, 300, 208, 1.0) < 0.05, "fine brush stops outside 6px vertically");

    // Minimum 0.0005 radius parses without clamping up to 0.002.
    spk::Json hair = make_layer("brush", false, 0.2, 1.0);
    spk::Json hair_strokes = spk::Json::array();
    hair_strokes.push(make_stroke(0.5, 0.5, 0.0005, false));
    hair.set("strokes", std::move(hair_strokes));
    const std::vector<spkhost::LocalLayer> hair_parsed = parse_layers(make_adjustments(std::move(hair)));
    require(std::abs(hair_parsed[0].strokes[0].radius - 0.0005) < 1e-9, "0.0005 minimum stroke radius is preserved");

    // No model in this fixture. A successful heuristic must not poison the
    // next lookup even if the caller reuses its key before invalidation.
    Image flat;
    flat.w = 64;
    flat.h = 48;
    flat.rgb.assign(size_t(flat.w) * flat.h * 3, 0.18f);
    const spkhost::SubjectMask first = spkhost::build_subject_mask(img.rgb.data(), img.w, img.h, "hot-swap-key");
    const spkhost::SubjectMask second = spkhost::build_subject_mask(flat.rgb.data(), flat.w, flat.h, "hot-swap-key");
    const auto expected = spkhost::build_subject_mask(flat.rgb.data(), flat.w, flat.h);
    require(!first.sdf.empty() && !expected.sdf.empty() && first.sdf != expected.sdf,
            "fallback fixtures must produce distinguishable masks");
    require(second.sdf == expected.sdf, "fallback must not seed the shared mask cache");
    spkhost::clear_subject_mask_cache();
    const spkhost::SubjectMask after_clear = spkhost::build_subject_mask(flat.rgb.data(), flat.w, flat.h, "hot-swap-key");
    require(after_clear.sdf == expected.sdf, "clearing cached AI masks preserves fallback coverage");
}

}  // namespace

int main() {
    try {
        test_parse();
        test_subject_scene();
        test_model_probability_small_and_multi_subjects();
        test_subject_brush_refinement();
        test_mask_coverage();
        test_range_and_monochrome();
        test_layer_visibility();
        test_boolean_components();
        test_clarity();
        test_determinism();
        test_resolution_independence();
        test_fallbacks();
        test_brush();
        test_rotated_radial();
        test_threads_bit_exact();
        test_float_grade_tolerance();
        test_timing();
        std::cout << "host local adjust: subject mask, parsing and clamping passed\n";
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "host local adjust: " << e.what() << "\n";
        return 1;
    }
}
