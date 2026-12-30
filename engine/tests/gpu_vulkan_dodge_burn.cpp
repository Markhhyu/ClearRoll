// WP-3E: optical dodge/burn (`OpticalDodgeBurnNode`, kernel
// `spk_optical_dodge_burn`). The node is the enlarger's local exposure change,
// applied to `log10(H)` between `spk_print_exposure` and `spk_curves`. This
// gate pins the six promises the design freezes, at the kernel boundary and
// through the real print chain:
//
//  1. **It sits between the exposure and the curves, in both enlarger
//     branches.** `Pipeline::node_count()` does not move, a print without a map
//     fires no such node, a print with one fires exactly one more, and the
//     `printing.expose.optical_dodge_burn` timer only exists in the second.
//  2. **Zero is bit-identical.** No map, an all-zero grid, a mask hole and a
//     pixel outside the visible frame all leave the three input floats
//     untouched -- compared with `memcmp`, not a tolerance. `-0.0f` is in the
//     fixture exactly because `x + 0.0f` would flip its sign bit.
//  3. **Coverage is a fraction of the exposure, and the paper rolls it off.**
//     The grid is an EV field; the kernel applies `dEV * log10(2)` to all three
//     channels alike. On a 32-step ramp a +2 EV burn, taken through the paper's
//     own baked curve, equals `print_curve(logE + 2 log10 2)` to better than
//     1e-4 density and compresses on the shoulder instead of brightening
//     linearly.
//  4. **The visible-frame mapping is the inverse of `spk_view_geometry`.** A
//     mask drawn on the cropped, rotated picture lands on that picture's
//     content: round trips stay under 1e-4 print pixels and the GPU's forward
//     geometry agrees with the inverse the node uses.
//  5. **The engine API is internal and the legacy paths refuse an active map.**
//     `spk::view::set_print_exposure_map` validates its grid (tier, size,
//     finiteness) and is a no-op for an identical grid; `spk_render`,
//     `spk_reprint`, `spk_preview_stock_lut` and both Digital Intermediates
//     return `SPK_ERR_USER` rather than silently drop the local exposure; and a
//     PV1 render neither parses nor applies the map.
//  6. **A catalogued minilab pair cannot swallow the map.** Its qualified 3-D
//     table maps the recovered log-positive straight to paper CMY and has no
//     place for an exposure change before the paper's curves, so an active map
//     makes that print take the physical enlarger chain instead -- with its own
//     timers and a progress count that matches what ran -- while no map, and an
//     all-zero grid, still print the table byte for byte.
//
// The CPU reference is written from the design's formulas, not from the
// kernel: the bilinear read reproduces the shader's clamp convention in double
// precision, and the paper curve is rebuilt here with the same public functions
// `Pipeline::build` uses (`print_curves_morph` + `build_interp_tables`).

#include "gpu/gpu.hpp"
#include "pipeline/pipeline.hpp"
#include "pipeline/view.hpp"

#include "core/curves.hpp"

#include <algorithm>
#include <array>
#include <bit>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <limits>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

using spk::gpu::Arg;
using spk::gpu::Gpu;

constexpr double kLog10Two = 0.30102999566398119521;
// The design's parity target across the whole chain; the kernel's own float32
// arithmetic is two orders tighter and the print-curve comparison uses it too.
constexpr double kParity = 1e-4;

[[noreturn]] void fail(const std::string& message) { throw std::runtime_error(message); }
void check(bool ok, const std::string& message) { if (!ok) fail(message); }

// Every byte comparison in this gate is between two renders, and the fused
// exposure+develop kernel rounds differently from the three separate nodes it
// replaces (measured below: ~1e-6 on the print). So the gate runs the unfused
// chain -- a supported diagnostic switch -- and one measurement at the end pins
// the give-up the design makes on purpose (§2.2). The fused no-map path itself
// is not touched by this node: `spk_vulkan_fused_parity` and the task's fixture
// A/B cover it.
void set_env(const char* name, const char* value) {
#if defined(_WIN32)
    _putenv_s(name, value);
#else
    if (value && *value) setenv(name, value, 1);
    else unsetenv(name);
#endif
}

void fusion_enabled(bool enabled) {
    set_env("SPEKTRAFILM_DISABLE_FUSION", enabled ? "" : "1");
}

std::string describe(double value) {
    char text[64];
    std::snprintf(text, sizeof text, "%.9g", value);
    return text;
}

uint64_t hash_bytes(const void* data, size_t bytes) {
    const auto* p = static_cast<const unsigned char*>(data);
    uint64_t hash = 0xcbf29ce484222325ull;
    for (size_t i = 0; i < bytes; ++i) { hash ^= p[i]; hash *= 0x100000001b3ull; }
    return hash;
}

// --- the view geometry, both directions ------------------------------------
//
// `forward` is `spk_view_geometry.comp`'s mapping, line for line: a visible
// frame point -> a print-plane point. `inverse` is what the new kernel applies.
// They are kept apart on purpose -- the round-trip check is only meaningful if
// the reference is the forward formula, not its algebraically rearranged twin.
struct Geometry {
    float cx = 0.5f, cy = 0.5f, cw = 1.0f, ch = 1.0f;
    float cos = 1.0f, sin = 0.0f, aspect = 1.0f;
    uint32_t turns = 0, flips = 0;
    bool identity = true;
};

std::array<double, 2> forward_point(const Geometry& g, double sx, double sy) {
    double x = sx, y = sy;
    if (g.flips & 1u) x = 1.0 - x;
    if (g.flips & 2u) y = 1.0 - y;
    double px = x, py = y;
    if (g.turns == 1u) { px = y; py = 1.0 - x; }
    else if (g.turns == 2u) { px = 1.0 - x; py = 1.0 - y; }
    else if (g.turns == 3u) { px = 1.0 - y; py = x; }
    const double qx = (px - 0.5) * double(g.cw);
    const double qy = (py - 0.5) * double(g.ch) * double(g.aspect);
    return {double(g.cx) + qx * double(g.cos) - qy * double(g.sin),
            double(g.cy) + (qx * double(g.sin) + qy * double(g.cos)) / double(g.aspect)};
}

std::array<double, 2> inverse_point(const Geometry& g, double ux, double uy) {
    if (g.identity) return {ux, uy};
    const double aspect = double(g.aspect);
    const double qx = ux - double(g.cx);
    const double qy = (uy - double(g.cy)) * aspect;
    const double px = qx * double(g.cos) + qy * double(g.sin);
    const double py = -qx * double(g.sin) + qy * double(g.cos);
    double x = px / double(g.cw) + 0.5;
    double y = py / (double(g.ch) * aspect) + 0.5;
    if (g.turns == 1u) { const double t = x; x = 1.0 - y; y = t; }
    else if (g.turns == 2u) { x = 1.0 - x; y = 1.0 - y; }
    else if (g.turns == 3u) { const double t = x; x = y; y = 1.0 - t; }
    if (g.flips & 1u) x = 1.0 - x;
    if (g.flips & 2u) y = 1.0 - y;
    return {x, y};
}

// The grid read, exactly as `sample_ev` in the kernel: clamp to the cell
// centres, then bilinear. In double, because it is the reference.
double sample_ev(const std::vector<float>& grid, uint32_t gw, uint32_t gh, double u, double v) {
    const double high_x = double(gw - 1u), high_y = double(gh - 1u);
    const double coord_x = std::clamp(u * double(gw) - 0.5, 0.0, high_x);
    const double coord_y = std::clamp(v * double(gh) - 0.5, 0.0, high_y);
    const uint32_t low_x = uint32_t(coord_x), low_y = uint32_t(coord_y);
    const uint32_t next_x = std::min(low_x + 1u, uint32_t(high_x));
    const uint32_t next_y = std::min(low_y + 1u, uint32_t(high_y));
    const double tx = coord_x - double(low_x), ty = coord_y - double(low_y);
    const double top = double(grid[size_t(low_y) * gw + low_x]) * (1.0 - tx) +
                       double(grid[size_t(low_y) * gw + next_x]) * tx;
    const double bottom = double(grid[size_t(next_y) * gw + low_x]) * (1.0 - tx) +
                          double(grid[size_t(next_y) * gw + next_x]) * tx;
    return top * (1.0 - ty) + bottom * ty;
}

// One print pixel's EV: 0 outside the visible frame, else the grid read.
double reference_ev(const Geometry& g, const std::vector<float>& grid, uint32_t gw,
                    uint32_t gh, uint32_t print_w, uint32_t print_h, uint32_t row0,
                    uint32_t x, uint32_t y) {
    const auto point = inverse_point(g, (double(x) + 0.5) / double(print_w),
                                     (double(row0 + y) + 0.5) / double(print_h));
    if (point[0] < 0.0 || point[0] > 1.0 || point[1] < 0.0 || point[1] > 1.0) return 0.0;
    return sample_ev(grid, gw, gh, point[0], point[1]);
}

// --- the kernel under test --------------------------------------------------
struct Block {
    float u[16];
    uint32_t meta[4];
};

bool run_node(Gpu& gpu, uint32_t print_w, uint32_t print_h, uint32_t row0,
              const std::vector<float>& in, const std::vector<float>& grid, uint32_t gw,
              uint32_t gh, const Geometry& geometry, std::vector<float>& out,
              std::string& error) {
    const size_t bytes = in.size() * sizeof(float);
    auto input = gpu.upload(in.data(), bytes, error);
    auto coverage = gpu.upload(grid.data(), grid.size() * sizeof(float), error);
    auto output = gpu.alloc(bytes, error);
    if (!input || !coverage || !output) return false;
    Block block{};
    block.u[0] = float(gw);
    block.u[1] = float(gh);
    block.u[2] = float(print_w);
    block.u[3] = float(print_h);
    block.u[4] = float(row0);
    block.u[5] = float(print_h);
    block.u[6] = geometry.cx;
    block.u[7] = geometry.cy;
    block.u[8] = geometry.cw;
    block.u[9] = geometry.ch;
    block.u[10] = geometry.cos;
    block.u[11] = geometry.sin;
    block.u[12] = geometry.aspect;
    block.u[13] = geometry.identity ? 1.0f : 0.0f;
    block.meta[0] = uint32_t(in.size() / 3);
    block.meta[1] = geometry.turns;
    block.meta[2] = geometry.flips;
    if (!gpu.dispatch("spk_optical_dodge_burn",
                      {Arg::buf(input), Arg::buf(coverage), Arg::inline_bytes(&block, 1),
                       Arg::buf(output)},
                      in.size() / 3, error)) return false;
    if (!gpu.flush(error)) return false;
    out.resize(in.size());
    return gpu.read(output.get(), 0, out.data(), bytes, error);
}

// The log-exposure fixture: the paper's own range, with exact zeros, negative
// zero and values that make `x + dEV*log10(2)` non-representable, so a kernel
// that "adds zero" is caught on more than the sign bit.
std::vector<float> exposure_fixture(uint32_t width, uint32_t height) {
    std::vector<float> plane(size_t(width) * height * 3);
    for (uint32_t y = 0; y < height; ++y) {
        for (uint32_t x = 0; x < width; ++x) {
            const double u = (double(x) + 0.5) / double(width);
            const double v = (double(y) + 0.5) / double(height);
            const float values[3] = {
                float(-1.6 + 3.4 * u + 0.35 * std::sin(7.0 * v)),
                float(-0.4 + 1.9 * v - 0.2 * std::cos(5.0 * u)),
                float(-2.2 + 2.7 * u * v)};
            for (int c = 0; c < 3; ++c) plane[3 * (size_t(y) * width + x) + c] = values[c];
        }
    }
    plane[0] = 0.0f;
    plane[1] = -0.0f;
    plane[2] = -1e-30f;
    plane[3] = std::numeric_limits<float>::min();
    plane[4] = -std::numeric_limits<float>::min();
    plane[5] = 1.25f;
    return plane;
}

struct Counter {
    size_t cases = 0;
    double worst = 0.0;
    void add(double error) { ++cases; worst = std::max(worst, error); }
};

// Case 1: identity geometry, a constant EV grid -- every pixel must move by
// exactly that many stops, on all three channels. Also the bit-exact zero.
void kernel_offsets(Gpu& gpu, Counter& parity) {
    constexpr uint32_t w = 45, h = 31;
    const std::vector<float> input = exposure_fixture(w, h);
    const Geometry identity{0.5f, 0.5f, 1.0f, 1.0f, 1.0f, 0.0f, float(h) / float(w), 0, 0, true};
    for (const float ev : {0.0f, 0.5f, -1.0f, 4.0f, -4.0f}) {
        const std::vector<float> grid(size_t(7) * 5, ev);
        std::vector<float> out;
        std::string error;
        check(run_node(gpu, w, h, 0, input, grid, 7, 5, identity, out, error), error);
        if (ev == 0.0f) {
            check(std::memcmp(out.data(), input.data(), input.size() * sizeof(float)) == 0,
                  "an all-zero EV grid did not copy the exposure bit for bit");
            continue;
        }
        double worst = 0.0;
        for (size_t i = 0; i < input.size(); ++i) {
            const double expected = double(input[i]) + double(ev) * kLog10Two;
            worst = std::max(worst, std::abs(double(out[i]) - expected));
        }
        parity.add(worst);
        check(worst < 1e-5, "constant EV " + describe(ev) + " missed its offset by " +
                                describe(worst) + " log10 units");
        std::printf("  constant EV %+.1f stops: %ux%u plane, max deviation %s\n",
                    double(ev), w, h, describe(worst).c_str());
    }
}

// Case 2: a non-trivial geometry and a spatially varying grid -- the CPU
// reference and the kernel must agree to the design's 1e-4, and every pixel the
// reference says has no coverage must be bit-identical.
void kernel_grid_parity(Gpu& gpu, Counter& parity) {
    constexpr uint32_t w = 61, h = 47;
    const std::vector<float> input = exposure_fixture(w, h);
    constexpr uint32_t gw = 23, gh = 17;
    std::vector<float> grid(size_t(gw) * gh);
    for (uint32_t y = 0; y < gh; ++y)
        for (uint32_t x = 0; x < gw; ++x) {
            const double u = (double(x) + 0.5) / double(gw);
            const double v = (double(y) + 0.5) / double(gh);
            grid[size_t(y) * gw + x] = float(std::clamp(4.0 * std::sin(9.0 * u + 1.3 * v) *
                                                            std::cos(11.0 * v),
                                                        0.0, 1.0) *
                                                4.0 - 1.5);
        }
    // A grid with real zeros: the mask's own holes, not just the outside.
    for (uint32_t y = 6; y < 11; ++y)
        for (uint32_t x = 8; x < 14; ++x) grid[size_t(y) * gw + x] = 0.0f;
    const double radians = 7.0 * 3.14159265358979323846 / 180.0;
    const Geometry geometry{0.5f, 0.47f, 0.72f, 0.78f, float(std::cos(radians)),
                            float(std::sin(radians)), float(h) / float(w), 1, 1, false};
    std::vector<float> out;
    std::string error;
    check(run_node(gpu, w, h, 0, input, grid, gw, gh, geometry, out, error), error);
    double worst = 0.0;
    size_t zeros = 0;
    for (uint32_t y = 0; y < h; ++y)
        for (uint32_t x = 0; x < w; ++x) {
            const double ev = reference_ev(geometry, grid, gw, gh, w, h, 0, x, y);
            for (int c = 0; c < 3; ++c) {
                const size_t i = 3 * (size_t(y) * w + x) + size_t(c);
                if (ev == 0.0) {
                    ++zeros;
                    check(std::bit_cast<uint32_t>(out[i]) == std::bit_cast<uint32_t>(input[i]),
                          "a zero-coverage pixel changed: (" + std::to_string(x) + "," +
                              std::to_string(y) + ")");
                    continue;
                }
                const double expected = double(input[i]) + ev * kLog10Two;
                worst = std::max(worst, std::abs(double(out[i]) - expected));
            }
        }
    parity.add(worst);
    check(zeros > 0, "the parity fixture did not contain any zero-coverage pixel");
    check(worst < kParity, "grid parity exceeded 1e-4: " + describe(worst));
    std::printf("  varying grid, crop+7deg+turns=1+flipH: max deviation %s, "
                "%zu zero-coverage channels bit-identical\n", describe(worst).c_str(), zeros);
}

// Case 3: the two ways a pixel can be "outside" the change -- a mask hole and
// the visible frame's edge -- both leave the exposure untouched.
void kernel_outside_and_holes(Gpu& gpu) {
    constexpr uint32_t w = 48, h = 32;
    const std::vector<float> input = exposure_fixture(w, h);
    const Geometry identity{0.5f, 0.5f, 1.0f, 1.0f, 1.0f, 0.0f, float(h) / float(w), 0, 0, true};
    const std::vector<float> zero(4 * 3, 0.0f);
    std::vector<float> out;
    std::string error;
    check(run_node(gpu, w, h, 0, input, zero, 4, 3, identity, out, error), error);
    check(std::memcmp(out.data(), input.data(), input.size() * sizeof(float)) == 0,
          "an empty grid (every cell zero) did not copy the exposure bit for bit");

    // Crop half the frame horizontally; a +3 EV grid then must not touch the
    // print plane outside the crop. This is the "mask follows the picture"
    // edge: the user did not draw outside the visible frame.
    const std::vector<float> covered(size_t(5) * 4, 3.0f);
    const Geometry cropped{0.5f, 0.5f, 0.5f, 1.0f, 1.0f, 0.0f, float(h) / float(w), 0, 0, false};
    check(run_node(gpu, w, h, 0, input, covered, 5, 4, cropped, out, error), error);
    size_t inside = 0, outside = 0;
    for (uint32_t y = 0; y < h; ++y)
        for (uint32_t x = 0; x < w; ++x)
            for (int c = 0; c < 3; ++c) {
                const size_t i = 3 * (size_t(y) * w + x) + size_t(c);
                const double s = (double(x) + 0.5) / double(w);
                const bool in_view = s >= 0.25 && s <= 0.75;
                const bool same =
                    std::bit_cast<uint32_t>(out[i]) == std::bit_cast<uint32_t>(input[i]);
                if (in_view) { ++inside; check(!same, "an in-frame pixel ignored its burn"); }
                else { ++outside; check(same, "an out-of-frame pixel was burned"); }
            }
    std::printf("  half-crop: %zu in-frame channels offset, %zu out-of-frame channels "
                "bit-identical\n", inside, outside);
}

// Case 4: `print -> visible -> print`, with the GPU's own forward geometry as
// the reference. The ramp image carries the print plane's normalised
// coordinate in each pixel, so resampling it through `spk_view_geometry_linear`
// reads back the forward mapping the node has to invert.
void geometry_round_trip(Gpu& gpu, Counter& parity) {
    constexpr uint32_t w = 720, h = 480;
    struct Case { Geometry geometry; const char* name; };
    const double radians = 12.0 * 3.14159265358979323846 / 180.0;
    const Case cases[] = {
        {{0.5f, 0.5f, 1.0f, 1.0f, 1.0f, 0.0f, float(h) / float(w), 0, 0, true}, "identity"},
        {{0.5f, 0.5f, 0.8f, 0.9f, float(std::cos(radians)), float(std::sin(radians)),
          float(h) / float(w), 0, 0, false}, "crop+12deg"},
        {{0.5f, 0.5f, 0.7f, 0.75f, 1.0f, 0.0f, float(h) / float(w), 1, 1, false},
         "crop+turns=1+flipH"},
        {{0.5f, 0.5f, 0.6f, 0.85f, 1.0f, 0.0f, float(h) / float(w), 3, 2, false},
         "crop+turns=3+flipV"},
    };
    // A print-plane ramp: channel 0 carries u, channel 1 v, channel 2 a marker.
    std::vector<float> ramp(size_t(w) * h * 3);
    for (uint32_t y = 0; y < h; ++y)
        for (uint32_t x = 0; x < w; ++x) {
            ramp[3 * (size_t(y) * w + x)] = float((double(x) + 0.5) / double(w));
            ramp[3 * (size_t(y) * w + x) + 1] = float((double(y) + 0.5) / double(h));
            ramp[3 * (size_t(y) * w + x) + 2] = 0.5f;
        }
    for (const Case& item : cases) {
        // Round trip in double first: the inverse really is the forward map's
        // inverse, independent of any GPU rounding.
        double worst_px = 0.0;
        for (int j = 0; j <= 8; ++j)
            for (int i = 0; i <= 12; ++i) {
                const double s = 0.04 + 0.92 * double(i) / 12.0;
                const double t = 0.04 + 0.92 * double(j) / 8.0;
                const auto uv = forward_point(item.geometry, s, t);
                const auto back = inverse_point(item.geometry, uv[0], uv[1]);
                worst_px = std::max({worst_px, std::abs(back[0] - s) * double(w),
                                     std::abs(back[1] - t) * double(h)});
            }
        check(worst_px < 1e-4, std::string(item.name) + " round trip exceeded 1e-4 print pixels: " +
                                   describe(worst_px));
        parity.add(worst_px);

        // Now the GPU's forward mapping, through the real resample kernel.
        uint32_t dest_w = std::max(1u, uint32_t(std::lround(double(item.geometry.cw) * w)));
        uint32_t dest_h = std::max(1u, uint32_t(std::lround(double(item.geometry.ch) * h)));
        if (item.geometry.turns % 2u) std::swap(dest_w, dest_h);
        std::string error;
        auto src = gpu.upload(ramp.data(), ramp.size() * sizeof(float), error);
        auto dst = gpu.alloc(size_t(dest_w) * dest_h * 3 * sizeof(float), error);
        check(bool(src) && bool(dst), error);
        const float parameters[7] = {item.geometry.cx, item.geometry.cy, item.geometry.cw,
                                     item.geometry.ch, item.geometry.cos, item.geometry.sin,
                                     item.geometry.aspect};
        const uint32_t meta[6] = {w, h, dest_w, dest_h, item.geometry.turns, item.geometry.flips};
        check(gpu.dispatch("spk_view_geometry_linear",
                           {Arg::buf(src), Arg::inline_bytes(parameters, 7),
                            Arg::inline_bytes(meta, 6), Arg::buf(dst)},
                           size_t(dest_w) * dest_h, error) &&
                  gpu.flush(error), error);
        std::vector<float> resampled(size_t(dest_w) * dest_h * 3);
        check(gpu.read(dst.get(), 0, resampled.data(), resampled.size() * sizeof(float), error),
              error);
        double worst_uv = 0.0;
        size_t compared = 0, clamped = 0;
        for (uint32_t y = 0; y < dest_h; ++y)
            for (uint32_t x = 0; x < dest_w; ++x) {
                const auto expected = forward_point(
                    item.geometry, (double(x) + 0.5) / double(dest_w),
                    (double(y) + 0.5) / double(dest_h));
                // A rotated crop's corners map outside the print plane; the
                // resample kernel clamps those to the edge sample, so they say
                // nothing about the mapping. Compare only points safely inside.
                if (expected[0] < 0.01 || expected[0] > 0.99 || expected[1] < 0.01 ||
                    expected[1] > 0.99) {
                    ++clamped;
                    continue;
                }
                const size_t i = 3 * (size_t(y) * dest_w + x);
                worst_uv = std::max({worst_uv, std::abs(double(resampled[i]) - expected[0]),
                                     std::abs(double(resampled[i + 1]) - expected[1])});
                ++compared;
            }
        check(compared > size_t(dest_w) * dest_h / 2,
              std::string(item.name) + " compared too few unclamped pixels");
        const double worst_print_px = worst_uv * double(w);
        check(worst_print_px < 1e-3, std::string(item.name) + " GPU forward vs node inverse: " +
                                         describe(worst_print_px) + " print pixels");
        std::printf("  %-22s round trip %s px, GPU forward vs inverse %s print px\n",
                    item.name, describe(worst_px).c_str(), describe(worst_print_px).c_str());
    }
}

// --- the paper's own curve --------------------------------------------------
struct PaperCurve {
    std::vector<float> x, inv, y;
    size_t k = 0;
};

// The same table `Pipeline::build` bakes: the fitted/morphed density curve on
// the profile's log-exposure axis, narrowed to float32 exactly as the upload
// does. Rebuilt from the public core functions, not read out of the pipeline.
PaperCurve build_paper_curve(const spk::Profile& paper,
                             const spk::PrintCurvesMorphParams& morph, std::string& error) {
    spk::Vec morphed;
    check(spk::print_curves_morph(paper.data.log_exposure, paper.data.model,
                                  morph, paper.info.is_positive(), morphed, error),
          error);
    double one[3] = {1.0, 1.0, 1.0};
    spk::InterpTables tables;
    spk::build_interp_tables(paper.data.log_exposure, one, morphed, tables);
    PaperCurve curve;
    curve.k = tables.k;
    curve.x.resize(tables.x.size());
    curve.inv.resize(tables.inv.size());
    curve.y.resize(tables.y.size());
    for (size_t i = 0; i < tables.x.size(); ++i) curve.x[i] = float(tables.x[i]);
    for (size_t i = 0; i < tables.inv.size(); ++i) curve.inv[i] = float(tables.inv[i]);
    for (size_t i = 0; i < tables.y.size(); ++i) curve.y[i] = float(tables.y[i]);
    return curve;
}

// `spk_curves.comp`'s interpolation, including its right-biased search and
// float32 arithmetic at the same points.
double curve_density(const PaperCurve& curve, size_t channel, double value) {
    const float v = float(value);
    const size_t k = curve.k;
    if (v <= curve.x[channel]) return curve.y[channel];
    if (v >= curve.x[(k - 1) * 3 + channel]) return curve.y[(k - 1) * 3 + channel];
    size_t lo = 0, hi = k;
    while (lo < hi) {
        const size_t mid = lo + ((hi - lo) >> 1u);
        if (curve.x[mid * 3 + channel] <= v) lo = mid + 1;
        else hi = mid;
    }
    const size_t low = lo - 1;
    const float fraction = (v - curve.x[low * 3 + channel]) * curve.inv[low * 3 + channel];
    const float y0 = curve.y[low * 3 + channel], y1 = curve.y[(low + 1) * 3 + channel];
    return double(y0) + double(fraction) * double(y1 - y0);
}

bool run_curves(Gpu& gpu, const PaperCurve& curve, const std::vector<float>& log_exposure,
                std::vector<float>& density, std::string& error) {
    auto input = gpu.upload(log_exposure.data(), log_exposure.size() * sizeof(float), error);
    auto xa = gpu.upload(curve.x.data(), curve.x.size() * sizeof(float), error);
    auto inv = gpu.upload(curve.inv.data(), curve.inv.size() * sizeof(float), error);
    auto ya = gpu.upload(curve.y.data(), curve.y.size() * sizeof(float), error);
    auto output = gpu.alloc(log_exposure.size() * sizeof(float), error);
    if (!input || !xa || !inv || !ya || !output) return false;
    const uint32_t meta[2] = {uint32_t(curve.k), uint32_t(log_exposure.size() / 3)};
    if (!gpu.dispatch("spk_curves",
                      {Arg::buf(input), Arg::buf(xa), Arg::buf(inv), Arg::buf(ya),
                       Arg::inline_bytes(meta, 2), Arg::buf(output)},
                      log_exposure.size() / 3, error)) return false;
    if (!gpu.flush(error)) return false;
    density.resize(log_exposure.size());
    return gpu.read(output.get(), 0, density.data(), density.size() * sizeof(float), error);
}

// Case 5: a 32-step ramp, whole-frame +2 EV burn through the node and the
// paper's own curve. The density must equal `paper(logE + 2 log10 2)` -- the
// hard physical evidence -- and the shoulder must compress rather than the
// print brightening linearly.
void print_curve_rolloff(Gpu& gpu, const spk::Params& params, Counter& parity) {
    std::string error;
    const PaperCurve curve =
        build_paper_curve(params.print, params.print_render.density_curves_morph, error);
    constexpr uint32_t steps = 32;
    constexpr double ramp_span = 3.5;   // log10 exposure, -1.5 .. +2.0
    const double step_log_e = ramp_span / double(steps - 1);
    std::vector<float> log_exposure(size_t(steps) * 3);
    for (uint32_t i = 0; i < steps; ++i) {
        const float value = float(-1.5 + ramp_span * double(i) / double(steps - 1));
        log_exposure[3 * size_t(i) + 0] = value;
        log_exposure[3 * size_t(i) + 1] = value;
        log_exposure[3 * size_t(i) + 2] = value;
    }
    // The burn itself: a 1x1 grid holding +2 EV. A grid of one cell is a
    // legitimate map (a fully covered frame) and samples to the same value
    // everywhere, so the composition below is the whole-frame burn.
    const std::vector<float> grid{2.0f};
    const Geometry identity{0.5f, 0.5f, 1.0f, 1.0f, 1.0f, 0.0f, 1.0f, 0, 0, true};
    std::vector<float> burned;
    check(run_node(gpu, steps, 1, 0, log_exposure, grid, 1, 1, identity, burned, error), error);

    double offset_error = 0.0;
    for (size_t i = 0; i < log_exposure.size(); ++i) {
        const double expected = double(log_exposure[i]) + 2.0 * kLog10Two;
        offset_error = std::max(offset_error, std::abs(double(burned[i]) - expected));
    }
    check(offset_error < 1e-5, "the +2 EV burn left the node at " + describe(offset_error) +
                                   " log10 units from logE + 2 log10 2");
    parity.add(offset_error);

    std::vector<float> density;
    check(run_curves(gpu, curve, burned, density, error), error);
    double worst = 0.0;
    std::array<double, 3> shoulder_slope{}, midtone_slope{};
    std::array<double, 3> total_rise{}, shoulder_rise{};
    for (int channel = 0; channel < 3; ++channel) {
        double previous = -std::numeric_limits<double>::infinity();
        double first = 0.0, last = 0.0, shoulder_start = 0.0;
        for (uint32_t i = 0; i < steps; ++i) {
            const double burned_log_e = double(log_exposure[3 * size_t(i) + channel]) +
                                        2.0 * kLog10Two;
            const double expected = curve_density(curve, size_t(channel), burned_log_e);
            const double actual = double(density[3 * size_t(i) + size_t(channel)]);
            worst = std::max(worst, std::abs(actual - expected));
            if (!(actual >= previous - 0.01))
                fail("the burned ramp reversed direction at step " + std::to_string(i));
            if (i == 0) first = actual;
            if (burned_log_e >= 1.1 && shoulder_start == 0.0) shoulder_start = actual;
            last = actual;
            previous = actual;
            // Bands in *burned* exposure: midtone around the curve's steep
            // centre, shoulder where it flattens out.
            if (i > 0) {
                const double slope = (actual - double(density[3 * size_t(i - 1) + size_t(channel)])) /
                                     step_log_e;
                const double band = burned_log_e;
                if (band > 0.05 && band < 0.65)
                    midtone_slope[size_t(channel)] = std::max(midtone_slope[size_t(channel)], slope);
                if (band > 1.1 && band < 2.7)
                    shoulder_slope[size_t(channel)] =
                        std::max(shoulder_slope[size_t(channel)], slope);
            }
        }
        total_rise[size_t(channel)] = last - first;
        shoulder_rise[size_t(channel)] = last - shoulder_start;
    }
    parity.add(worst);
    check(worst < kParity, "the burned ramp's density missed the paper curve by " +
                               describe(worst) + " (>1e-4)");
    for (int channel = 0; channel < 3; ++channel) {
        check(midtone_slope[size_t(channel)] > 0.5,
              "the ramp's midtone is not steep enough to measure a shoulder");
        check(shoulder_slope[size_t(channel)] < 0.25 * midtone_slope[size_t(channel)],
              "the shoulder did not compress: slope " +
                  describe(shoulder_slope[size_t(channel)]) + " vs midtone " +
                  describe(midtone_slope[size_t(channel)]));
        check(shoulder_rise[size_t(channel)] < 0.1 * total_rise[size_t(channel)],
              "the burned print brightened linearly instead of rolling off: shoulder rise " +
                  describe(shoulder_rise[size_t(channel)]) + " of " +
                  describe(total_rise[size_t(channel)]));
    }
    std::printf("  +2 EV on %u ramp steps: max density deviation %s; shoulder/midtone slope "
                "R %.3f/%.3f G %.3f/%.3f B %.3f/%.3f\n",
                steps, describe(worst).c_str(), shoulder_slope[0], midtone_slope[0],
                shoulder_slope[1], midtone_slope[1], shoulder_slope[2], midtone_slope[2]);
}

// A film run whose negative outlives the frame arena: the engine's own
// `negative_for` promotes it the same way, because every reprint reads it.
spk::Image develop_negative(Gpu& gpu, spk::Pipeline& pipe, const std::vector<float>& scene,
                            uint32_t w, uint32_t h, std::string& error) {
    gpu.begin_frame();
    spk::Image source{};
    source.w = w;
    source.h = h;
    source.c = 3;
    source.buf = gpu.upload(scene.data(), scene.size() * sizeof(float), error);
    check(bool(source.buf), error);
    pipe.set_source_shape(w, h, w, h);
    spk::Image raw{};
    check(pipe.run_film(source, raw, nullptr, error), error);
    check(gpu.flush(error), error);
    spk::Image negative{};
    negative.w = raw.w;
    negative.h = raw.h;
    negative.c = 3;
    if (gpu.try_promote_persistent(raw.buf.get(), raw.bytes())) {
        negative = std::move(raw);
    } else {
        negative.buf = gpu.alloc_persistent(raw.bytes(), error);
        check(bool(negative.buf), error);
        check(gpu.copy(negative.buf.get(), 0, raw.buf.get(), 0, raw.bytes(), error), error);
    }
    gpu.end_frame();
    return negative;
}

// One whole-frame print with its own progress record; the nodes the map adds
// are runtime, so the caller seeds `total_nodes` with `node_count` exactly as
// `run_film` does and lets `run_print` add its delta.
std::vector<float> print_with_progress(Gpu& gpu, spk::Pipeline& pipe, const spk::Image& negative,
                                       spk::Progress& progress, int node_count,
                                       std::string& error) {
    gpu.begin_frame();
    progress.reset();
    progress.detailed = true;
    progress.total_nodes = node_count;
    spk::Image out;
    check(pipe.run_print(negative, out, &progress, error), error);
    check(gpu.flush(error), error);
    std::vector<float> bytes(out.elements());
    check(gpu.read(out.buf.get(), 0, bytes.data(), bytes.size() * sizeof(float), error), error);
    gpu.end_frame();
    return bytes;
}

// --- the real print chain ---------------------------------------------------
// Case 6: two enlarger branches, node count, progress and the timer label.
void pipeline_insertion(const std::string& resources, Gpu& gpu, spk::Blob& blob,
                        spk::Colour& colour, spk::SetupCache& cache) {
    std::string error;
    fusion_enabled(false);
    spk::Params params;
    // A film/paper pair with no qualified minilab table: this test is about the
    // optical enlarger, and the catalogued pair would replace it with its own
    // print table (which has no place for a mask).
    check(spk::init_params(resources, "kodak_portra_400", "kodak_ultra_endura",
                           spk::Json::object(), params, error), error);
    params.debug.deactivate_spatial_effects = true;
    params.debug.deactivate_stochastic_effects = true;
    params.camera.auto_exposure = false;
    params.camera.exposure_baseline_ev = 0.0;
    params.camera.lens_blur_um = 0.0;
    params.enlarger.lens_blur = 0.0;
    params.io.input_cctf_decoding = false;
    params.io.input_color_space = "ProPhoto RGB";
    params.io.output_color_space = "ProPhoto RGB";
    params.io.output_cctf_encoding = false;
    params.film_render.grain.active = false;
    params.print_render.glare.active = false;
    params.print_render.print_grain.amount = 0.0;
    check(spk::digest(params, spk::Json::object(), error), error);

    spk::Pipeline pipe(&gpu, &colour, &blob, &cache);
    check(pipe.build(params, error), error);
    const int node_count = pipe.node_count();
    check(!pipe.dodge_burn_active(), "a freshly built pipeline already had a dodge/burn map");

    constexpr uint32_t w = 48, h = 32;
    std::vector<float> scene(size_t(w) * h * 3);
    for (size_t i = 0; i < scene.size(); ++i)
        scene[i] = float(0.003 + 1.7 * double((i * 37) % 251) / 251.0);
    const spk::Image negative = develop_negative(gpu, pipe, scene, w, h, error);

    // `run_print` continues the count `run_film` establishes (`total_nodes =
    // node_count`), so seed it the same way instead of running the film once
    // per print. The film ran above and its negative is what every print here
    // reprints.
    auto print_once = [&](spk::Progress& progress, std::vector<float>& bytes) {
        bytes = print_with_progress(gpu, pipe, negative, progress, node_count, error);
    };
    spk::Progress baseline_progress;
    std::vector<float> baseline;
    print_once(baseline_progress, baseline);
    check(baseline_progress.total_nodes == node_count,
          "an inactive print changed the node count: " + std::to_string(baseline_progress.total_nodes) +
              " vs " + std::to_string(node_count));
    check(baseline_progress.node_ms.find("printing.expose.optical_dodge_burn") ==
              baseline_progress.node_ms.end(),
          "the dodge/burn timer fired with no map attached");
    check(pipe.node_count() == node_count, "the node count moved when a map was attached later");
    check(!baseline.empty(), "the baseline print is empty");
    {
        // A reprint of the same negative must be byte-identical, or every
        // byte comparison below would be measuring the pipeline's own noise.
        spk::Progress repeat_progress;
        std::vector<float> repeat;
        print_once(repeat_progress, repeat);
        check(repeat.size() == baseline.size() &&
                  std::memcmp(repeat.data(), baseline.data(), repeat.size() * sizeof(float)) == 0,
              "two prints of the same negative disagreed with no map attached");
    }

    // A 1x1 grid of zeroes: the node is in the graph now, and must still be an
    // exact identity. The timer proves it actually ran.
    const std::vector<float> zero_grid{0.0f};
    const float identity_geometry[7] = {0.5f, 0.5f, 1.0f, 1.0f, 1.0f, 0.0f, 1.0f};
    std::vector<spk::gpu::BufferRef> attached;
    auto attach = [&](const std::vector<float>& grid, uint32_t gw, uint32_t gh) {
        auto buffer = gpu.upload_persistent(grid.data(), grid.size() * sizeof(float), error);
        check(bool(buffer), error);
        pipe.set_print_exposure_map(buffer, gw, gh, 0, 0, identity_geometry, w, h);
        attached.push_back(std::move(buffer));
    };
    attach(zero_grid, 1, 1);
    check(pipe.dodge_burn_active(), "attaching a map did not activate the node");
    check(pipe.node_count() == node_count, "attaching a map changed the static node count");
    spk::Progress zero_progress;
    std::vector<float> zero_print;
    print_once(zero_progress, zero_print);
    check(zero_progress.total_nodes == node_count + 1,
          "an active map did not add exactly one node to the print: " +
              std::to_string(zero_progress.total_nodes) + " vs " + std::to_string(node_count + 1));
    check(zero_progress.node_ms.find("printing.expose.optical_dodge_burn") !=
              zero_progress.node_ms.end(),
          "the printing.expose.optical_dodge_burn timer never fired");
    check(zero_print.size() == baseline.size() &&
              std::memcmp(zero_print.data(), baseline.data(), zero_print.size() * sizeof(float)) == 0,
          "an all-zero map changed the print: the node is not bypassed at ev == 0");

    // +2 EV across the frame: the print must move, and the node's timer still
    // accounts for exactly one extra node.
    const std::vector<float> burn_grid{2.0f};
    attach(burn_grid, 1, 1);
    spk::Progress burn_progress;
    std::vector<float> burn;
    print_once(burn_progress, burn);
    check(burn.size() == baseline.size() &&
              std::memcmp(burn.data(), baseline.data(), burn.size() * sizeof(float)) != 0,
          "a +2 EV burn did not change the print");
    // Scanner RGB is the print's transmittance: more paper density reads
    // *darker*, so a burn lowers it. The direction is the physics check -- a
    // burn that brightened the scan would be an exposure sign error.
    double baseline_sum = 0.0, burn_sum = 0.0;
    for (size_t i = 0; i < burn.size(); ++i) {
        baseline_sum += double(baseline[i]);
        burn_sum += double(burn[i]);
    }
    check(burn_sum < baseline_sum, "the +2 EV burn raised the print's scanner RGB");
    std::printf("  print chain: %d nodes inactive, %d active, +2 EV moved the mean scanner RGB "
                "from %.6f to %.6f (more density reads darker)\n", node_count,
                zero_progress.total_nodes,
                baseline_sum / double(burn.size()), burn_sum / double(burn.size()));

    // The striped executor cuts the print plane into bands. The node recovers a
    // pixel's plane row from `band_row0_`/`strip_plane_h_`, so a band would
    // sample the grid as if it were the top of the picture if it read the band
    // instead. The grid here varies vertically, and the same burn through both
    // executors must be the same bytes.
    {
        std::vector<float> ramp_grid(16);
        for (size_t i = 0; i < ramp_grid.size(); ++i)
            ramp_grid[i] = -1.0f + 2.0f * float(i) / float(ramp_grid.size() - 1);
        auto ramp_buffer =
            gpu.upload_persistent(ramp_grid.data(), ramp_grid.size() * sizeof(float), error);
        check(bool(ramp_buffer), error);
        attach(ramp_grid, 1, uint32_t(ramp_grid.size()));
        spk::Progress ramp_progress;
        std::vector<float> ramp_print;
        print_once(ramp_progress, ramp_print);

        spk::Params strip_params = params;
        strip_params.settings.striped = true;
        strip_params.settings.strip_rows = 8;
        spk::Pipeline striped(&gpu, &colour, &blob, &cache);
        check(striped.build(strip_params, error), error);
        gpu.begin_frame();
        spk::Image source{};
        source.w = w;
        source.h = h;
        source.c = 3;
        source.buf = gpu.upload(scene.data(), scene.size() * sizeof(float), error);
        check(bool(source.buf), error);
        striped.set_source_shape(w, h, w, h);
        spk::Image raw_negative{}, strip_negative{};
        check(striped.run_film(source, raw_negative, nullptr, error), error);
        check(gpu.flush(error), error);
        strip_negative.w = raw_negative.w;
        strip_negative.h = raw_negative.h;
        strip_negative.c = 3;
        if (gpu.try_promote_persistent(raw_negative.buf.get(), raw_negative.bytes())) {
            strip_negative = std::move(raw_negative);
        } else {
            strip_negative.buf = gpu.alloc_persistent(raw_negative.bytes(), error);
            check(bool(strip_negative.buf), error);
            check(gpu.copy(strip_negative.buf.get(), 0, raw_negative.buf.get(), 0,
                           raw_negative.bytes(), error),
                  error);
        }
        gpu.end_frame();
        striped.set_print_exposure_map(ramp_buffer, 1, uint32_t(ramp_grid.size()), 0, 0,
                                       identity_geometry, w, h);
        gpu.begin_frame();
        spk::Progress strip_progress;
        strip_progress.total_nodes = striped.node_count();
        spk::Image striped_print;
        check(striped.run_print_striped(strip_negative, striped_print, &strip_progress, error),
              error);
        check(gpu.flush(error), error);
        std::vector<float> striped_bytes(striped_print.elements());
        check(gpu.read(striped_print.buf.get(), 0, striped_bytes.data(),
                       striped_bytes.size() * sizeof(float), error),
              error);
        gpu.end_frame();
        check(!strip_progress.strips.empty() && strip_progress.strips.back().plan.size() > 1,
              "the striped print did not actually split into bands");
        check(strip_progress.total_nodes == striped.node_count() + 1,
              "the striped print's progress did not count the node");
        check(striped_bytes.size() == ramp_print.size() &&
                  std::memcmp(striped_bytes.data(), ramp_print.data(),
                              striped_bytes.size() * sizeof(float)) == 0,
              "the same burn through the striped print executor differs from the whole-frame one");
        std::printf("  striped print: %zu bands, same bytes as the whole-frame burn\n",
                    strip_progress.strips.back().plan.size());
    }

    // §2.2's give-up, measured: with a map attached the fused exposure+develop
    // dispatch is replaced by the three-node chain, so an all-zero (identity)
    // map on the *fused* path can differ from a fused render by float rounding
    // -- nothing else. The shipping no-op path never gets here: the host clears
    // an all-zero grid (§3.5) and the engine's setter clears one too.
    pipe.clear_print_exposure_map();
    fusion_enabled(true);
    {
        spk::Progress fused_progress;
        std::vector<float> fused;
        print_once(fused_progress, fused);
        attach(zero_grid, 1, 1);
        spk::Progress fused_zero_progress;
        std::vector<float> fused_zero;
        print_once(fused_zero_progress, fused_zero);
        double worst = 0.0;
        for (size_t i = 0; i < std::min(fused.size(), fused_zero.size()); ++i)
            worst = std::max(worst, std::abs(double(fused[i]) - double(fused_zero[i])));
        check(fused.size() == fused_zero.size() && worst < 2e-5,
              "giving up the fusion moved the print by more than float rounding: " +
                  describe(worst));
        std::printf("  fusion give-up (fused vs three-node chain, identity map): max delta %s\n",
                    describe(worst).c_str());
    }
    fusion_enabled(false);
}

// --- the session-facing API -------------------------------------------------
struct Session {
    std::unique_ptr<spk_engine, decltype(&spk_engine_destroy)> engine{nullptr, &spk_engine_destroy};
    std::unique_ptr<spk_session, decltype(&spk_session_release)> session{nullptr,
                                                                       &spk_session_release};
};

Session open_session(const std::string& resources, const std::vector<float>& scene, uint32_t w,
                     uint32_t h, const char* film = "kodak_ektar_100",
                     const char* print = "kodak_portra_endura") {
    Session out;
    out.engine.reset(spk_engine_create(resources.c_str(), nullptr));
    check(bool(out.engine), spk_last_error(nullptr));
    // The default pair has no qualified minilab table: the optical enlarger is
    // the path this node lives in. The minilab test passes the catalogued pair
    // explicitly. Grain and glare are off so two sessions with the same source
    // are byte-identical, and the scanner's unsharp mask is off because it is
    // the print chain's one spatial node -- with it on, a local burn legitimately
    // bleeds a pixel or two past the mask edge and the "outside the mask is
    // byte-identical" assertion would be measuring the sharpener, not the node.
    const std::string delta =
        std::string("{\"film_stock\":\"") + film + "\",\"print_stock\":\"" + print + "\","
        "\"input_color_space\":\"ProPhoto RGB\",\"input_cctf_decoding\":false,"
        "\"output_color_space\":\"ProPhoto RGB\",\"output_cctf_encoding\":true,"
        "\"grain_active\":false,\"halation_active\":false,\"glare_active\":false,"
        "\"print_grain_amount\":0.0,\"scanner_unsharp_sigma\":0.0,"
        "\"scanner_unsharp_amount\":0.0,\"auto_exposure\":false}";
    spk_image image{scene.data(), w, h, 3};
    out.session.reset(spk_open(out.engine.get(), &image, delta.c_str(), nullptr));
    check(bool(out.session), spk_last_error(out.engine.get()));
    return out;
}

spk::view::Request pv2_request() {
    spk::view::Request request;
    request.process_version = spk::view::ProcessVersion::Linear;
    request.tier = "live";
    request.rgba16 = true;
    request.target_space = "ProPhoto RGB";
    request.adjustments = spk::Json::object();
    request.geometry = spk::Json::object();
    return request;
}

// A grid whose centre block is `ev` and whose border is zero.
std::vector<float> block_grid(uint32_t gw, uint32_t gh, uint32_t x0, uint32_t x1, uint32_t y0,
                              uint32_t y1, float ev) {
    std::vector<float> grid(size_t(gw) * gh, 0.0f);
    for (uint32_t y = y0; y <= y1; ++y)
        for (uint32_t x = x0; x <= x1; ++x) grid[size_t(y) * gw + x] = ev;
    return grid;
}

// The grid stays in visible-frame coordinates while the print is cached in
// source coordinates. Hold the grid fixed while editing the composition.
void composition_cache(const std::string& resources) {
    constexpr uint32_t w = 96, h = 64;
    const std::vector<float> grey(size_t(w) * h * 3, 0.18f);
    const auto grid = block_grid(16, 12, 2, 5, 2, 4, 1.5f);
    auto warm = open_session(resources, grey, w, h);
    auto reference = open_session(resources, grey, w, h);
    std::string error;
    auto map = [&](Session& target, uint32_t gw, uint32_t gh) {
        check(spk::view::set_print_exposure_map(target.session.get(), "live",
                                                gw ? grid.data() : nullptr, gw, gh, error), error);
    };
    auto draw = [&](Session& target, const char* geometry, bool cached, uint32_t edge = 0) {
        auto req = pv2_request();
        req.long_edge = edge;
        check(spk::Json::parse(geometry, req.geometry, error), error);
        spk::view::Result result;
        check(spk::view::render(target.session.get(), req, result, error), error);
        check(!result.pixels.empty(), "empty composition");
        check(result.print_cached == cached,
              std::string(cached ? "lost print reuse: " : "stale print: ") + geometry);
        return result.pixels;
    };
    // The eyedropper supplies a source position but no view geometry. The
    // upper-left patch is covered at identity and uncovered after a flip.
    auto sample = [&]() {
        auto req = pv2_request();
        req.sample_linear_print = true;
        req.sample_x = req.sample_y = 0.25;
        spk::view::Result patch;
        check(spk::view::render(warm.session.get(), req, patch, error), error);
        check(patch.print_cached, "the eyedropper replaced the current print");
        return patch.sample_rgb;
    };
    constexpr auto flip = R"({"flipH":true})";
    draw(warm, "{}", false);
    const auto uncovered = sample();
    draw(warm, flip, true); // No grid: composition only changes the view.
    map(warm, 16, 12);
    const auto initial = draw(warm, "{}", false);
    check(sample() != uncovered, "the control patch missed the burn");

    auto compare = [&](const char* geometry) {
        // Clearing and restoring the grid forces a fresh reference print.
        map(reference, 0, 0);
        const auto blank = draw(reference, geometry, false);
        map(reference, 16, 12);
        const auto expected = draw(reference, geometry, false);
        check(expected != blank, std::string("missing burn: ") + geometry);
        check(draw(warm, geometry, false) == expected, std::string("wrong mapping: ") + geometry);
        map(warm, 16, 12);
        check(draw(warm, geometry, true) == expected, std::string("wrong repeat: ") + geometry);
    };
    compare(flip);
    check(sample() == uncovered, "the eyedropper read the unflipped burn");
    auto invalid = pv2_request();
    check(spk::Json::parse(R"({"crop":{"x":0.5,"width":1}})", invalid.geometry, error), error);
    spk::view::Result rejected;
    std::string reason;
    check(!spk::view::render(warm.session.get(), invalid, rejected, reason) &&
              reason.find("crop extends outside source") != std::string::npos,
          "expected rejection for a crop outside the source");
    draw(warm, flip, true); // Neither sampling nor a rejected crop evicts the print.
    for (const char* geometry : {
             R"({"flipH":true,"flipV":true})", R"({"quarterTurns":1})", R"({"quarterTurns":2})",
             R"({"angle":5})", R"({"angle":-5})",
             R"({"crop":{"x":0.1,"y":0.1,"width":0.6,"height":0.6}})",
             R"({"crop":{"x":0.3,"y":0.1,"width":0.6,"height":0.6}})",
             R"({"crop":{"x":0.3,"y":0.3,"width":0.6,"height":0.6}})",
             R"({"crop":{"x":0.2,"y":0.3,"width":0.8,"height":0.6}})",
             R"({"crop":{"x":0.2,"y":0.2,"width":0.8,"height":0.8}})", "{}"})
        compare(geometry);
    check(draw(warm, R"({"quarterTurns":4})", true) == initial, "wrong restored print");
    draw(warm, "{}", true, 48); // Resizing the output does not move the grid.
    map(warm, 12, 16);          // Same bytes, different grid dimensions.
    check(draw(warm, "{}", false) != initial, "reshaped grid did not move the burn");
    draw(warm, "{}", true);
}

void session_surface(const std::string& resources) {
    constexpr uint32_t w = 96, h = 64;
    std::vector<float> scene(size_t(w) * h * 3);
    for (size_t i = 0; i < scene.size(); ++i)
        scene[i] = float(0.002 + 2.1 * double((i * 53) % 251) / 251.0);
    std::string error;
    Session first = open_session(resources, scene, w, h);
    spk_session* session = first.session.get();

    // PV1 without a map: the byte-identical baseline every later PV1 render is
    // held to.
    spk::view::Request pv1 = pv2_request();
    pv1.process_version = spk::view::ProcessVersion::Encoded;
    spk::view::Result pv1_baseline;
    check(spk::view::render(session, pv1, pv1_baseline, error), error);

    spk::view::Request request = pv2_request();
    spk::view::Result baseline;
    check(spk::view::render(session, request, baseline, error), error);
    check(!baseline.print_cached, "the first PV2 view came from the cache");
    check(!baseline.pixels.empty(), "the PV2 view produced no pixels");

    // The last render's progress, as the engine reports it. `node_times` is
    // only filled with SPEKTRAFILM_NODE_TIMINGS (set in main), and the node's
    // label in it is what proves the node actually ran -- a print that merely
    // looked the same would not.
    auto node_timings = [&]() {
        char* text = nullptr;
        check(spk_progress(session, nullptr, &text) == SPK_OK, spk_last_error(nullptr));
        std::string reported = text ? text : "";
        spk_string_free(text);
        return reported;
    };

    // Clearing a map that was never set is legal and must not perturb a pixel.
    check(spk::view::set_print_exposure_map(session, "live", nullptr, 0, 0, error), error);
    spk::view::Result cleared;
    check(spk::view::render(session, request, cleared, error), error);
    check(cleared.pixels == baseline.pixels, "clearing an empty map changed the print");
    const uint64_t baseline_hash = hash_bytes(baseline.pixels.data(), baseline.pixels.size());

    // An all-zero grid asks the paper for no change at all. The engine treats
    // it as a clear (§3.5's no-op at the render, not only in the kernel), so
    // the print is not even dirtied and not one byte moves.
    const std::vector<float> zero(size_t(16) * 11, 0.0f);
    check(spk::view::set_print_exposure_map(session, "live", zero.data(), 16, 11, error), error);
    spk::view::Result zeroed;
    check(spk::view::render(session, request, zeroed, error), error);
    check(zeroed.print_cached, "an all-zero grid dirtied a print that needs no node");
    check(zeroed.pixels == baseline.pixels,
          "an all-zero EV grid changed the print: " + std::to_string(baseline_hash));
    check(node_timings().find("optical_dodge_burn") == std::string::npos,
          "the node ran for an all-zero grid");

    // A centred +2 EV block. Everything the reference says has zero coverage
    // must be byte-identical; the covered centre must move.
    const std::vector<float> burn = block_grid(16, 11, 5, 10, 3, 7, 2.0f);
    check(spk::view::set_print_exposure_map(session, "live", burn.data(), 16, 11, error), error);
    spk::view::Result burned;
    check(spk::view::render(session, request, burned, error), error);
    check(burned.pixels.size() == baseline.pixels.size(), "the burned print changed size");
    const Geometry identity{0.5f, 0.5f, 1.0f, 1.0f, 1.0f, 0.0f, float(h) / float(w), 0, 0, true};
    size_t changed = 0, outside_changed = 0, outside = 0;
    for (uint32_t y = 0; y < h; ++y)
        for (uint32_t x = 0; x < w; ++x) {
            const double ev = reference_ev(identity, burn, 16, 11, w, h, 0, x, y);
            const size_t at = (size_t(y) * w + x) * 8;
            const bool same = std::memcmp(burned.pixels.data() + at, baseline.pixels.data() + at, 8) == 0;
            if (!same) ++changed;
            if (ev == 0.0) {
                ++outside;
                if (!same) ++outside_changed;
            }
        }
    check(outside_changed == 0, std::to_string(outside_changed) + " pixels outside the mask moved");
    check(changed > 0, "the +2 EV block did not change any pixel");
    check(changed < size_t(w) * h, "the +2 EV block changed every pixel despite a zero border");
    check(node_timings().find("optical_dodge_burn") != std::string::npos,
          "the node did not run for an active +2 EV grid");
    std::printf("  session: %zu of %zu pixels moved inside the block, %zu zero-coverage pixels "
                "stayed byte-identical\n", changed, size_t(w) * h, outside);

    // An identical grid is a no-op: the print cache must survive.
    check(spk::view::set_print_exposure_map(session, "live", burn.data(), 16, 11, error), error);
    spk::view::Result repeated;
    check(spk::view::render(session, request, repeated, error), error);
    check(repeated.print_cached, "re-sending an identical grid dropped the cached print");
    check(repeated.pixels == burned.pixels, "the cached print differs from the re-rendered one");

    // One changed cell is a new grid: the print must be redone.
    std::vector<float> edited = burn;
    edited[size_t(2) * 16 + 2] = -1.0f;
    check(spk::view::set_print_exposure_map(session, "live", edited.data(), 16, 11, error), error);
    spk::view::Result changed_print;
    check(spk::view::render(session, request, changed_print, error), error);
    check(!changed_print.print_cached, "an edited grid left the print cached");
    check(changed_print.pixels != burned.pixels, "an edited grid produced the same print");

    // Validation: a bad tier, an oversized grid and a non-finite value all
    // fail and leave the stored grid alone.
    check(!spk::view::set_print_exposure_map(session, "bogus", burn.data(), 16, 11, error),
          "an unknown tier was accepted");
    std::vector<float> oversized(size_t(8193) * 1, 0.0f);
    check(!spk::view::set_print_exposure_map(session, "live", oversized.data(), 8193, 1, error),
          "a 8193-cell grid side was accepted");
    std::vector<float> nan_grid = burn;
    nan_grid[7] = std::numeric_limits<float>::quiet_NaN();
    check(!spk::view::set_print_exposure_map(session, "live", nan_grid.data(), 16, 11, error),
          "a NaN cell was accepted");
    std::vector<float> inf_grid = burn;
    inf_grid[9] = std::numeric_limits<float>::infinity();
    check(!spk::view::set_print_exposure_map(session, "live", inf_grid.data(), 16, 11, error),
          "an infinite cell was accepted");
    spk::view::Result untouched;
    check(spk::view::render(session, request, untouched, error), error);
    check(untouched.print_cached, "a rejected grid dropped the cached print anyway");
    check(untouched.pixels == changed_print.pixels, "a rejected grid changed the stored map");

    // Deleting the last layer: the map goes away and the print returns to the
    // unburned baseline, byte for byte -- the delete is a real reprint.
    check(spk::view::set_print_exposure_map(session, "live", nullptr, 0, 0, error), error);
    spk::view::Result unburned;
    check(spk::view::render(session, request, unburned, error), error);
    check(!unburned.print_cached, "clearing an active map left the burned print cached");
    check(unburned.pixels == baseline.pixels, "clearing an active map did not restore the baseline");
    check(node_timings().find("optical_dodge_burn") == std::string::npos,
          "the node ran after its map was cleared");

    // §5.2/§5.5: `render_source` is the developed negative, before the paper's
    // exposure and curves, so an active grid has nowhere to apply. It must
    // refuse (the host's error mapping turns this into `engine_error`) instead
    // of handing back a picture the panel says is burned; clearing the maps
    // restores it, and the PV1 view render is untouched by the guard.
    {
        spk::view::Result source_clear;
        check(spk::view::render_source(session, 0, "sRGB", source_clear, error), error);
        check(!source_clear.pixels.empty(), "render_source returned no pixels without a map");
        check(spk::view::set_print_exposure_map(session, "live", burn.data(), 16, 11, error), error);
        spk::view::Result source_refused;
        error.clear();
        check(!spk::view::render_source(session, 0, "sRGB", source_refused, error),
              "render_source accepted an active dodge/burn map");
        check(error.find("dodge") != std::string::npos,
              "render_source's refusal did not name the dodge/burn map: " + error);
        // PV1 is a view render, not this path: with the same grid active it
        // still matches its no-map baseline byte for byte.
        spk::view::Result pv1_with_map;
        check(spk::view::render(session, pv1, pv1_with_map, error), error);
        check(pv1_with_map.pixels == pv1_baseline.pixels,
              "PV1 moved while render_source was guarding the source path");
        check(spk::view::set_print_exposure_map(session, "live", nullptr, 0, 0, error), error);
        spk::view::Result source_restored;
        check(spk::view::render_source(session, 0, "sRGB", source_restored, error), error);
        check(source_restored.pixels == source_clear.pixels,
              "render_source changed after the maps were cleared");
        std::printf("  render_source: refused while a grid was active, restored after clearing, "
                    "PV1 unaffected\n");
    }

    // PV1 is protected structurally: with the +2 EV grid still active, an
    // encoded render must equal the PV1 baseline down to the byte.
    check(spk::view::set_print_exposure_map(session, "live", burn.data(), 16, 11, error), error);
    spk::view::Result pv1_after;
    check(spk::view::render(session, pv1, pv1_after, error), error);
    check(pv1_after.pixels == pv1_baseline.pixels,
          "PV1 moved a pixel while a dodge/burn grid was active");

    // The legacy and DI entry points refuse rather than silently drop it.
    spk_result legacy{};
    check(spk_render(session, "live", &legacy) == SPK_ERR_USER,
          "legacy spk_render accepted an active dodge/burn map");
    check(spk_reprint(session, "live", &legacy) == SPK_ERR_USER,
          "legacy spk_reprint accepted an active dodge/burn map");
    check(spk_preview_stock_lut(session, "kodak_portra_endura", "live", &legacy, nullptr) ==
              SPK_ERR_USER,
          "spk_preview_stock_lut accepted an active dodge/burn map");
    check(spk_export_di(session, "kodak_portra_endura", &legacy, nullptr) == SPK_ERR_USER,
          "spk_export_di accepted an active dodge/burn map");
    check(spk_render_digital_intermediate(session, &legacy, nullptr) == SPK_ERR_USER,
          "spk_render_digital_intermediate accepted an active dodge/burn map");

    // A second, independent session: the same source with the same grid must
    // produce the same bytes as the first one did, which is the A/B record.
    Session second = open_session(resources, scene, w, h);
    check(spk::view::set_print_exposure_map(second.session.get(), "live", burn.data(), 16, 11,
                                            error), error);
    spk::view::Result second_burn;
    check(spk::view::render(second.session.get(), request, second_burn, error), error);
    check(second_burn.pixels == burned.pixels,
          "two sessions with the same grid disagreed; the node is not deterministic");
    std::printf("  session A/B: baseline %016llx, all-zero grid identical, +2 EV block %016llx\n",
                static_cast<unsigned long long>(baseline_hash),
                static_cast<unsigned long long>(hash_bytes(burned.pixels.data(),
                                                           burned.pixels.size())));

    // Releasing a session that still holds a grid must not leak its handle;
    // ASan/UBSan builds of this test are the check, and the result lifetime is
    // asserted here so a released session cannot free the caller's pixels.
    second.session.reset();
    second.engine.reset();
    // The grid is a persistent GPU allocation held by its tier. The engine's
    // own memory report must give it back when the session goes away -- the
    // countable half of "no handle leak" (the ASan/UBSan CI job is the other).
    {
        Session held = open_session(resources, scene, w, h);
        std::vector<float> large(size_t(512) * 512, 1.0f);
        check(spk::view::set_print_exposure_map(held.session.get(), "live", large.data(), 512,
                                                512, error), error);
        auto map_bytes = [](spk_engine* engine, std::string& parse_error) {
            const std::string text = spk_memory_report(engine);
            spk::Json report;
            if (!spk::Json::parse(text, report, parse_error)) return size_t(0);
            return size_t(report.at("persistent").at("print_exposure_map_bytes").as_double(0.0));
        };
        const size_t with_map = map_bytes(held.engine.get(), error);
        check(with_map == large.size() * sizeof(float),
              "the memory report does not account for the grid: " + std::to_string(with_map));
        held.session.reset();
        const size_t released = map_bytes(held.engine.get(), error);
        check(released == 0, "releasing a session did not give back its grid: " +
                                 std::to_string(with_map) + " -> " + std::to_string(released));
        std::printf("  release: grid %zu bytes held, %zu after the session is released\n", with_map,
                    released);
    }
    Session third = open_session(resources, scene, w, h);
    check(spk::view::set_print_exposure_map(third.session.get(), "live", nullptr, 0, 0, error),
          error);
    third.session.reset();
    third.engine.reset();
    check(!burned.pixels.empty(), "the rendered pixels died with their session");
}

// Case 9: a catalogued minilab pair. Its qualified 3-D table replaces the
// enlarger, the print exposure and the paper's curves with one mapping, so it
// has no place for an exposure change *before* those curves. An active map must
// therefore fall back to the physical enlarger chain -- visibly (its own timer,
// no `printing.minilab`) and with a progress count that matches what ran --
// while no map, and an all-zero grid (which the engine treats as no map), still
// prints the table byte for byte.
void minilab_fallback(const std::string& resources, Gpu& gpu, spk::Blob& blob,
                      spk::Colour& colour, spk::SetupCache& cache) {
    std::string error;
    fusion_enabled(false);
    spk::Params params;
    // The default pair: `engine/resources/minilab/index.json` carries a
    // qualified table for exactly this film and paper.
    check(spk::init_params(resources, "kodak_portra_400", "kodak_portra_endura",
                           spk::Json::object(), params, error), error);
    params.debug.deactivate_spatial_effects = true;
    params.debug.deactivate_stochastic_effects = true;
    params.camera.auto_exposure = false;
    params.camera.exposure_baseline_ev = 0.0;
    params.camera.lens_blur_um = 0.0;
    params.enlarger.lens_blur = 0.0;
    params.io.input_cctf_decoding = false;
    params.io.input_color_space = "ProPhoto RGB";
    params.io.output_color_space = "ProPhoto RGB";
    params.io.output_cctf_encoding = false;
    params.film_render.grain.active = false;
    params.print_render.glare.active = false;
    params.print_render.print_grain.amount = 0.0;
    check(spk::digest(params, spk::Json::object(), error), error);

    spk::Pipeline pipe(&gpu, &colour, &blob, &cache);
    check(pipe.build(params, error), error);
    check(pipe.minilab_active(),
          "kodak_portra_400 + kodak_portra_endura no longer has a catalogued minilab table");
    const int node_count = pipe.node_count();
    constexpr uint32_t w = 48, h = 32;
    std::vector<float> scene(size_t(w) * h * 3);
    for (size_t i = 0; i < scene.size(); ++i)
        scene[i] = float(0.003 + 1.7 * double((i * 53) % 251) / 251.0);
    const spk::Image negative = develop_negative(gpu, pipe, scene, w, h, error);
    const float identity_geometry[7] = {0.5f, 0.5f, 1.0f, 1.0f, 1.0f, 0.0f, 1.0f};
    const std::vector<float> burn_grid{2.0f};

    // (1) No map: the table prints, and the timers say which path ran.
    spk::Progress table_progress;
    const std::vector<float> table =
        print_with_progress(gpu, pipe, negative, table_progress, node_count, error);
    check(table_progress.node_ms.count("printing.minilab") == 1,
          "a catalogued pair did not print through its minilab table");
    check(table_progress.node_ms.count("printing.expose.optical_dodge_burn") == 0,
          "the dodge/burn node ran with no map attached");
    check(table_progress.total_nodes == node_count,
          "a table print changed the node count: " + std::to_string(table_progress.total_nodes) +
              " vs " + std::to_string(node_count));

    // (2) An active map: the physical enlarger chain, counted honestly.
    auto burn_buffer =
        gpu.upload_persistent(burn_grid.data(), burn_grid.size() * sizeof(float), error);
    check(bool(burn_buffer), error);
    pipe.set_print_exposure_map(burn_buffer, 1, 1, 0, 0, identity_geometry, w, h);
    check(pipe.dodge_burn_active(), "attaching a map did not activate the node");
    check(pipe.minilab_active(), "attaching a map changed the pair's catalogued state");
    spk::Progress optical_progress;
    const std::vector<float> optical =
        print_with_progress(gpu, pipe, negative, optical_progress, node_count, error);
    check(optical_progress.node_ms.count("printing.expose.optical_dodge_burn") == 1,
          "the map did not reach the optical chain: the dodge/burn node never ran");
    check(optical_progress.node_ms.count("printing.minilab") == 0,
          "the minilab table printed while an optical dodge/burn map was active");
    // The table counted as one node; the optical chain runs three plus the map's
    // own node, so the static count is three short.
    check(optical_progress.total_nodes == node_count + 3,
          "progress did not account for the optical chain: " +
              std::to_string(optical_progress.total_nodes) + " vs " +
              std::to_string(node_count + 3));
    check(optical_progress.fired == table_progress.fired + 3,
          "the nodes that actually fired did not match the three-node chain: " +
              std::to_string(optical_progress.fired) + " vs " +
              std::to_string(table_progress.fired));
    check(optical.size() == table.size() &&
              std::memcmp(optical.data(), table.data(), optical.size() * sizeof(float)) != 0,
          "an active map printed the same picture as the table");
    double table_sum = 0.0, optical_sum = 0.0;
    for (size_t i = 0; i < table.size(); ++i) {
        table_sum += double(table[i]);
        optical_sum += double(optical[i]);
    }
    check(optical_sum < table_sum, "the +2 EV burn brightened the print");
    std::printf("  minilab pair: table %d nodes, forced optical chain %d nodes, mean scanner RGB "
                "%.6f -> %.6f\n", table_progress.total_nodes, optical_progress.total_nodes,
                table_sum / double(table.size()), optical_sum / double(optical.size()));

    // (3) Clearing the map returns to the table, byte for byte.
    pipe.clear_print_exposure_map();
    spk::Progress cleared_progress;
    const std::vector<float> cleared =
        print_with_progress(gpu, pipe, negative, cleared_progress, node_count, error);
    check(cleared_progress.node_ms.count("printing.minilab") == 1 &&
              cleared_progress.node_ms.count("printing.expose.optical_dodge_burn") == 0,
          "clearing the map did not return to the catalogued table");
    check(cleared.size() == table.size() &&
              std::memcmp(cleared.data(), table.data(), cleared.size() * sizeof(float)) == 0,
          "clearing the map did not restore the table's pixels");
    std::printf("  minilab pair: map cleared -> table again, %zu floats identical\n",
                cleared.size());

    // (4) The striped executor takes the same fallback, band by band.
    {
        spk::Params strip_params = params;
        strip_params.settings.striped = true;
        strip_params.settings.strip_rows = 8;
        spk::Pipeline striped(&gpu, &colour, &blob, &cache);
        check(striped.build(strip_params, error), error);
        check(striped.minilab_active(), "the striped build lost the catalogued pair");
        const spk::Image strip_negative = develop_negative(gpu, striped, scene, w, h, error);
        auto strip_buffer =
            gpu.upload_persistent(burn_grid.data(), burn_grid.size() * sizeof(float), error);
        check(bool(strip_buffer), error);
        striped.set_print_exposure_map(strip_buffer, 1, 1, 0, 0, identity_geometry, w, h);
        gpu.begin_frame();
        spk::Progress strip_progress;
        strip_progress.reset();
        strip_progress.detailed = true;
        strip_progress.total_nodes = striped.node_count();
        spk::Image out;
        check(striped.run_print_striped(strip_negative, out, &strip_progress, error), error);
        check(gpu.flush(error), error);
        std::vector<float> bytes(out.elements());
        check(gpu.read(out.buf.get(), 0, bytes.data(), bytes.size() * sizeof(float), error), error);
        gpu.end_frame();
        check(strip_progress.total_nodes == striped.node_count() + 3,
              "the striped print's progress did not account for the optical chain");
        check(strip_progress.node_ms.count("printing.minilab") == 0 &&
                  strip_progress.node_ms.count("printing.expose.optical_dodge_burn") == 1,
              "the striped print did not take the optical fallback");
        check(!strip_progress.strips.empty() && strip_progress.strips.back().plan.size() > 1,
              "the striped fallback print did not split into bands");
        check(bytes.size() == optical.size() &&
                  std::memcmp(bytes.data(), optical.data(), bytes.size() * sizeof(float)) == 0,
              "the striped fallback differs from the whole-frame fallback");
        std::printf("  minilab pair: striped fallback %zu bands, %d nodes, same bytes\n",
                    strip_progress.strips.back().plan.size(), strip_progress.total_nodes);
    }

    // (5) The session path: a real grid must leave the table, and an all-zero
    // grid (no contribution) must go back to it byte for byte.
    {
        Session session = open_session(resources, scene, w, h, "kodak_portra_400",
                                       "kodak_portra_endura");
        const spk::view::Request request = pv2_request();
        auto node_timings = [&]() {
            char* text = nullptr;
            check(spk_progress(session.session.get(), nullptr, &text) == SPK_OK,
                  spk_last_error(nullptr));
            std::string reported = text ? text : "";
            spk_string_free(text);
            return reported;
        };
        spk::view::Result baseline;
        check(spk::view::render(session.session.get(), request, baseline, error), error);
        check(node_timings().find("printing.minilab") != std::string::npos,
              "the session's catalogued pair did not print through its table");
        check(node_timings().find("optical_dodge_burn") == std::string::npos,
              "the session's dodge/burn node ran with no map");

        // PV1 never parses or injects the map (the engine clears it for an
        // encoded render), so the table's print is untouched even while a live
        // grid is attached.
        spk::view::Request pv1 = request;
        pv1.process_version = spk::view::ProcessVersion::Encoded;
        spk::view::Result pv1_baseline;
        check(spk::view::render(session.session.get(), pv1, pv1_baseline, error), error);

        const std::vector<float> block = block_grid(16, 11, 5, 10, 3, 7, 2.0f);
        check(spk::view::set_print_exposure_map(session.session.get(), "live", block.data(), 16, 11,
                                                error),
              error);
        spk::view::Result burned;
        check(spk::view::render(session.session.get(), request, burned, error), error);
        check(node_timings().find("optical_dodge_burn") != std::string::npos,
              "the session's active map did not reach the optical chain");
        check(node_timings().find("printing.minilab") == std::string::npos,
              "the session printed the table while a map was active");
        check(burned.pixels != baseline.pixels,
              "the session's active map printed the same picture as the table");
        spk::view::Result pv1_after;
        check(spk::view::render(session.session.get(), pv1, pv1_after, error), error);
        check(pv1_after.pixels == pv1_baseline.pixels,
              "PV1 moved while a map was active on a catalogued pair");

        const std::vector<float> zero(size_t(16) * 11, 0.0f);
        check(spk::view::set_print_exposure_map(session.session.get(), "live", zero.data(), 16, 11,
                                                error),
              error);
        spk::view::Result zeroed;
        check(spk::view::render(session.session.get(), request, zeroed, error), error);
        check(!zeroed.print_cached, "the all-zero grid did not reprint after an active map");
        check(zeroed.pixels == baseline.pixels,
              "the all-zero grid did not restore the table's pixels");
        check(node_timings().find("printing.minilab") != std::string::npos &&
                  node_timings().find("optical_dodge_burn") == std::string::npos,
              "the all-zero grid did not return to the catalogued table");
        std::printf("  minilab session: table baseline, active map -> optical chain, all-zero grid "
                    "-> table again (byte-identical)\n");
    }
}

}  // namespace

int main(int argc, char** argv) {
    if (argc != 2) {
        std::fprintf(stderr, "usage: spk_vulkan_optical_dodge_burn <resources>\n");
        return 2;
    }
    try {
        const std::string resources = argv[1];
        std::string error;
        // Every assertion in this gate is a byte comparison between two
        // renders, and the fused exposure+develop kernel rounds differently
        // from the three separate nodes it replaces. Run the unfused chain (a
        // supported diagnostic switch); `pipeline_insertion` measures that one
        // deliberate give-up with the fusion back on. Node timings are what
        // proves the node ran at all, so they are on for the whole gate.
        fusion_enabled(false);
        set_env("SPEKTRAFILM_NODE_TIMINGS", "1");
        std::unique_ptr<Gpu> gpu(Gpu::create_vulkan(resources + "/vulkan", error));
        if (!gpu) fail("Vulkan device: " + error);
        std::printf("optical dodge/burn gate on Vulkan %s (%s)\n", gpu->vulkan_api_version(),
                    gpu->device_name().c_str());

        spk::Blob blob;
        spk::Colour colour;
        spk::SetupCache cache;
        check(blob.open(resources + "/spektrafilm_constants.bin", error) &&
                  colour.init(blob, error),
              error);
        // The engine does this in `spk_engine_create`; the Pipeline-level tests
        // build their own cache, and a catalogued pair is only catalogued when
        // the minilab index has been read.
        check(cache.set_resources_dir(resources, error), error);

        Counter parity;
        std::printf("kernel: constant offsets, a varying grid, zero coverage\n");
        kernel_offsets(*gpu, parity);
        kernel_grid_parity(*gpu, parity);
        kernel_outside_and_holes(*gpu);
        std::printf("geometry: inverse of spk_view_geometry\n");
        geometry_round_trip(*gpu, parity);

        spk::Params params;
        check(spk::init_params(resources, "kodak_portra_400", "kodak_ultra_endura",
                               spk::Json::object(), params, error), error);
        std::printf("paper: print curve after a +2 EV burn\n");
        print_curve_rolloff(*gpu, params, parity);
        std::printf("pipeline: insertion point, node count, progress\n");
        pipeline_insertion(resources, *gpu, blob, colour, cache);
        std::printf("minilab pair: a catalogued table cannot express the map\n");
        minilab_fallback(resources, *gpu, blob, colour, cache);
        std::printf("session: view render, cache, validation, legacy refusal\n");
        session_surface(resources);
        std::printf("session: optical print reuse across composition changes\n");
        composition_cache(resources);

        std::printf("optical dodge/burn gate passed: %zu parity cases, worst absolute deviation "
                    "%s across kernel/geometry/print-curve\n", parity.cases,
                    describe(parity.worst).c_str());
        return 0;
    } catch (const std::exception& e) {
        std::fprintf(stderr, "optical dodge/burn gate failed: %s\n", e.what());
        return 1;
    }
}
