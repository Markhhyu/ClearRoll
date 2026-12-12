// local_adjust.cpp -- masked local grades (see local_adjust.hpp).

#include "local_adjust.hpp"
#include "params_schema_generated.hpp"
#include "subject_mask.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <thread>

namespace spkhost {
using spk::Json;

namespace {

constexpr double kMaxLayers = 16.0;
constexpr double kMidGrey = 0.18;

double clamp01(double v) { return v < 0.0 ? 0.0 : (v > 1.0 ? 1.0 : v); }

double smooth01(double v) {
    const double t = clamp01(v);
    return t * t * (3.0 - 2.0 * t);
}

double number_field(const Json& layer, const char* key, double fallback, double lo, double hi, std::string& error,
                    const char* layer_name) {
    const Json& v = layer.at(key);
    if (v.is_null()) return fallback;
    if (!v.is_number()) {
        error = std::string("localAdjustments: '") + layer_name + "." + key + "' must be a number";
        return fallback;
    }
    return std::min(hi, std::max(lo, v.as_double()));
}

bool bool_field(const Json& layer, const char* key, bool fallback, std::string& error, const char* layer_name) {
    const Json& v = layer.at(key);
    if (v.is_null()) return fallback;
    if (!v.is_bool()) {
        error = std::string("localAdjustments: '") + layer_name + "." + key + "' must be a boolean";
        return fallback;
    }
    return v.as_bool();
}

double luminance(const float* rgb) {
    // Rec. 2020 luma weights are close enough for mask shaping; the grade itself
    // stays channel-wise in linear light.
    return 0.2627 * rgb[0] + 0.6780 * rgb[1] + 0.0593 * rgb[2];
}

template <typename Shape>
double linear_weight(const Shape& layer, double x, double y) {
    const double dx = layer.x1 - layer.x0;
    const double dy = layer.y1 - layer.y0;
    const double len2 = dx * dx + dy * dy;
    // A degenerate gradient is a hard half-frame split at x0.
    const double t = len2 < 1e-9 ? (x >= layer.x0 ? 1.0 : 0.0) : ((x - layer.x0) * dx + (y - layer.y0) * dy) / len2;
    // `feather` is the width of the transition band as a fraction of the
    // gradient; tiny values collapse it to a hard edge at the midpoint.
    const double fe = std::min(1.0, std::max(layer.feather, 0.02));
    return smooth01((t - (1.0 - fe) / 2.0) / fe);
}

template <typename Shape>
double radial_weight(const Shape& layer, double x, double y, double aspect) {
    const double safe_aspect = std::max(aspect, 1e-4);
    const double rx = std::max(layer.radius, 1e-3);
    const double eff_ry = layer.radius_y > 0.0 ? std::max(layer.radius_y, 1e-3) : rx / safe_aspect;
    const double ry = std::max(eff_ry / safe_aspect, 1e-5);
    const double vx = x - layer.cx;
    const double vy = (y - layer.cy) / safe_aspect;
    const double rad = layer.angle * (3.14159265358979323846 / 180.0);
    const double cos_a = std::cos(rad);
    const double sin_a = std::sin(rad);
    const double lx = vx * cos_a + vy * sin_a;
    const double ly = -vx * sin_a + vy * cos_a;
    const double d = std::hypot(lx / rx, ly / ry);
    const double edge = std::max(layer.feather * 0.5, 1e-3);
    return smooth01((1.0 - d) / edge);
}

// Samples the pre-built segmentation. Its signed distance is in short-side
// fractions, so the same normalised point gets the same weight whether the
// host is grading a 192 px preview or a 24 MP export -- the working grid is
// fixed by the frame, not by the output size. `feather/4` is the transition
// half-width: the default 0.35 spans 0.175 of the short side from 0 to 1.
template <typename Shape>
double subject_weight(const Shape& layer, const SubjectMask& mask, double nx, double ny) {
    const double edge = std::max(layer.feather, 1e-3) * 0.25;
    const double sdf = double(mask.sample(nx, ny));
    const double weight = smooth01(0.5 + sdf / (2.0 * edge));
    return layer.invert ? 1.0 - weight : weight;
}

struct PreparedBrushStroke {
    const BrushStroke* stroke = nullptr;
    double radius = 0.0005;
    double feather = 1e-4;
    double min_x = 0.0, max_x = 0.0, min_y = 0.0, max_y = 0.0;
};

std::vector<PreparedBrushStroke> prepare_brush_strokes(const std::vector<BrushStroke>& strokes, double inv_aspect) {
    std::vector<PreparedBrushStroke> prepared;
    prepared.reserve(strokes.size());
    const double safe_inv_aspect = std::max(inv_aspect, 1e-4);
    for (const BrushStroke& stroke : strokes) {
        if (stroke.points.empty()) continue;
        PreparedBrushStroke item;
        item.stroke = &stroke;
        item.radius = std::max(stroke.radius, 0.0005);
        item.feather = std::max(stroke.feather * item.radius, 1e-4);
        double min_x = stroke.points[0].first, max_x = min_x;
        double min_y = stroke.points[0].second, max_y = min_y;
        for (size_t i = 1; i < stroke.points.size(); ++i) {
            min_x = std::min(min_x, stroke.points[i].first);
            max_x = std::max(max_x, stroke.points[i].first);
            min_y = std::min(min_y, stroke.points[i].second);
            max_y = std::max(max_y, stroke.points[i].second);
        }
        const double pad_x = item.radius + item.feather;
        const double pad_y = pad_x / safe_inv_aspect;
        item.min_x = min_x - pad_x;
        item.max_x = max_x + pad_x;
        item.min_y = min_y - pad_y;
        item.max_y = max_y + pad_y;
        prepared.push_back(item);
    }
    return prepared;
}

double apply_prepared_brush_strokes(double base_weight,
                                    const std::vector<PreparedBrushStroke>& strokes,
                                    double x, double y, double inv_aspect) {
    double weight = base_weight;
    const double safe_inv_aspect = std::max(inv_aspect, 1e-4);
    for (const PreparedBrushStroke& item : strokes) {
        if (x < item.min_x || x > item.max_x || y < item.min_y || y > item.max_y) continue;
        const BrushStroke& stroke = *item.stroke;
        const double radius = item.radius;
        const double feather = item.feather;
        double covered = 0.0;
        for (size_t i = 0; i < stroke.points.size(); ++i) {
            const auto [px, py] = stroke.points[i];
            covered = std::max(covered,
                               smooth01((radius - std::hypot(x - px, (y - py) * safe_inv_aspect)) / feather));
            if (i == 0) continue;
            const auto [qx, qy] = stroke.points[i - 1];
            const double vx = px - qx;
            const double vy = (py - qy) * safe_inv_aspect;
            const double len2 = vx * vx + vy * vy;
            const double dx0 = x - qx;
            const double dy0 = (y - qy) * safe_inv_aspect;
            const double t = len2 < 1e-12 ? 0.0 : clamp01((dx0 * vx + dy0 * vy) / len2);
            const double dx = dx0 - t * vx;
            const double dy = dy0 - t * vy;
            covered = std::max(covered, smooth01((radius - std::hypot(dx, dy)) / feather));
        }
        if (stroke.erase) weight *= 1.0 - covered;
        else weight = std::max(weight, covered);
    }
    return weight;
}

template <typename Shape>
double brush_weight(const Shape& layer, double x, double y, double inv_aspect = 1.0) {
    const auto prepared = prepare_brush_strokes(layer.strokes, inv_aspect);
    return apply_prepared_brush_strokes(0.0, prepared, x, y, inv_aspect);
}

struct BrushMask {
    uint32_t w = 0, h = 0;
    std::vector<float> data;
    float sample(double nx, double ny) const {
        if (w == 0 || h == 0 || data.empty()) return 0.0f;
        const double x = nx * double(w) - 0.5, y = ny * double(h) - 0.5;
        const int x0 = int(std::floor(x)), y0 = int(std::floor(y));
        const double fx = x - x0, fy = y - y0;
        const auto at = [&](int px, int py) {
            px = std::clamp(px, 0, int(w) - 1);
            py = std::clamp(py, 0, int(h) - 1);
            return double(data[size_t(py) * w + size_t(px)]);
        };
        return float((at(x0, y0) * (1 - fx) + at(x0 + 1, y0) * fx) * (1 - fy) +
                     (at(x0, y0 + 1) * (1 - fx) + at(x0 + 1, y0 + 1) * fx) * fy);
    }
};

// Rows do not share writes. `requested` is already clamped to at least 1.
template <typename F>
void parallel_rows(uint32_t rows, unsigned threads, F&& body) {
    if (threads <= 1 || rows <= 1) {
        body(0u, rows);
        return;
    }
    threads = std::min<unsigned>(threads, rows);
    std::vector<std::thread> pool;
    pool.reserve(threads);
    const uint32_t step = (rows + threads - 1) / threads;
    for (unsigned t = 0; t < threads; ++t) {
        const uint32_t y0 = t * step;
        const uint32_t y1 = std::min(rows, y0 + step);
        if (y0 >= y1) break;
        pool.emplace_back([&body, y0, y1] { body(y0, y1); });
    }
    for (std::thread& th : pool) th.join();
}

// Unset: one thread on a small preview, otherwise the machine's logical CPUs.
// CLEARROLL_LOCAL_THREADS=1 is the serial path a benchmark or a diff can force;
// any other positive integer is that many workers. A zero or a non-integer
// falls back to one thread rather than failing the grade.
unsigned local_thread_count(uint32_t rows, uint32_t cols) {
    unsigned requested = 0;
    const char* env = std::getenv("CLEARROLL_LOCAL_THREADS");
    if (!env || !*env) env = std::getenv("SPEKTRALAB_LOCAL_THREADS");
    if (env && *env) {
        char* end = nullptr;
        const unsigned long parsed = std::strtoul(env, &end, 10);
        if (end != env && *end == '\0' && parsed <= 1024ul) requested = unsigned(parsed);
        if (requested == 0) return 1;
    }
    const uint64_t pixels = uint64_t(rows) * uint64_t(cols);
    if (requested == 0) {
        if (rows < 32 || pixels < 65536ull) return 1;
        requested = std::max(1u, std::thread::hardware_concurrency());
    }
    return std::max(1u, std::min<unsigned>(requested, rows));
}

// A brush layer can contain hundreds of points. Rasterise once into a mask
// grid (long edge capped at 1024 so fine 0.05%-0.2% edge-refinement strokes
// stay sharp around hair/contours) with per-stroke AABB culling, then
// bilinearly sample it on the GPU or CPU grade pass.
template <typename Shape>
BrushMask build_brush_mask(const Shape& layer, uint32_t w, uint32_t h) {
    BrushMask mask;
    if (layer.strokes.empty() || w == 0 || h == 0) return mask;
    const double scale = std::min(1.0, 1024.0 / double(std::max(w, h)));
    mask.w = std::max(1u, uint32_t(std::ceil(double(w) * scale)));
    mask.h = std::max(1u, uint32_t(std::ceil(double(h) * scale)));
    mask.data.resize(size_t(mask.w) * mask.h);
    const double inv_aspect = double(h) / double(w);
    const auto prepared = prepare_brush_strokes(layer.strokes, inv_aspect);
    const unsigned threads = local_thread_count(mask.h, mask.w);
    parallel_rows(mask.h, threads, [&](uint32_t y0, uint32_t y1) {
        for (uint32_t y = y0; y < y1; ++y) {
            const double ny = (double(y) + 0.5) / double(mask.h);
            for (uint32_t x = 0; x < mask.w; ++x)
                mask.data[size_t(y) * mask.w + x] =
                    float(apply_prepared_brush_strokes(0.0, prepared, (double(x) + 0.5) / double(mask.w), ny, inv_aspect));
        }
    });
    return mask;
}

// Rasterises a subject/background mask together with its sequential brush
// add/subtract refinement strokes onto the <= 1024 px weight grid.
// `subject_weight` already applies `feather` and `invert`, so add/erase
// strokes always act in the user's visible mask space.
template <typename Shape>
BrushMask build_refined_subject_mask(const Shape& layer, const SubjectMask& subject, uint32_t w, uint32_t h) {
    BrushMask mask;
    if (w == 0 || h == 0) return mask;
    const double scale = std::min(1.0, 1024.0 / double(std::max(w, h)));
    mask.w = std::max(1u, uint32_t(std::ceil(double(w) * scale)));
    mask.h = std::max(1u, uint32_t(std::ceil(double(h) * scale)));
    mask.data.resize(size_t(mask.w) * mask.h);
    const double inv_aspect = double(h) / double(w);
    const auto prepared = prepare_brush_strokes(layer.strokes, inv_aspect);
    const unsigned threads = local_thread_count(mask.h, mask.w);
    parallel_rows(mask.h, threads, [&](uint32_t y0, uint32_t y1) {
        for (uint32_t y = y0; y < y1; ++y) {
            const double ny = (double(y) + 0.5) / double(mask.h);
            for (uint32_t x = 0; x < mask.w; ++x) {
                const double nx = (double(x) + 0.5) / double(mask.w);
                const double base = subject_weight(layer, subject, nx, ny);
                mask.data[size_t(y) * mask.w + x] =
                    float(apply_prepared_brush_strokes(base, prepared, nx, ny, inv_aspect));
            }
        }
    });
    return mask;
}

// One shape's own weight, invert included. `baked` is the brush or refined
// subject grid when the caller prepared one; without it a brush shape is
// rasterised on the fly, which only the tests do.
template <typename Shape>
double shape_weight(const Shape& shape, int kind, const BrushMask& baked, const SubjectMask& subject,
                    uint32_t x, uint32_t y, uint32_t w, uint32_t h) {
    const double nx = (double(x) + 0.5) / double(w);
    const double ny = (double(y) + 0.5) / double(h);
    if (kind == 2) {
        // subject_weight already applies feather and invert.
        return shape.strokes.empty() ? subject_weight(shape, subject, nx, ny) : double(baked.sample(nx, ny));
    }
    double weight = 0.0;
    if (kind == 3) {
        weight = baked.w > 0 ? double(baked.sample(nx, ny))
                             : brush_weight(shape, nx, ny, double(h) / double(w));
    } else if (kind == 1) {
        weight = radial_weight(shape, nx, ny, double(w) / double(h));
    } else {
        weight = linear_weight(shape, nx, ny);
    }
    return shape.invert ? 1.0 - weight : weight;
}

// The layer's whole mask: its primary shape, then each boolean component in
// order. Mirrors maskWeight() in the single-source shader: union is the screen
// blend so feathered edges stay smooth, intersect multiplies, subtract takes the
// complement.
double prepared_mask_weight(const LocalLayer& layer, const SubjectMask& subject, const BrushMask& brush,
                            const std::vector<BrushMask>& component_masks,
                            uint32_t x, uint32_t y, uint32_t w, uint32_t h) {
    double weight = shape_weight(layer, layer.kind, brush, subject, x, y, w, h);
    for (size_t i = 0; i < layer.components.size(); ++i) {
        const LocalComponent& component = layer.components[i];
        if (component.op == 0) continue;
        static const BrushMask empty;
        const BrushMask& baked = i < component_masks.size() ? component_masks[i] : empty;
        const double other = shape_weight(component, component.kind, baked, subject, x, y, w, h);
        if (component.op == 1) weight = weight + other - weight * other;
        else if (component.op == 2) weight *= other;
        else weight *= 1.0 - other;
    }
    return clamp01(weight);
}

// The shader's `luminance()` is the D50 ProPhoto Y row, not the Rec. 2020 luma
// the tone shaping uses below. A range window has to agree with the GPU weight,
// so it gets its own function instead of redefining the grade's luma.
double prophoto_y(double r, double g, double b) {
    return 0.2880 * r + 0.7119 * g + 0.0001 * b;
}

double smoothstep01(double edge0, double edge1, double x) {
    const double t = clamp01((x - edge0) / (edge1 - edge0));
    return t * t * (3.0 - 2.0 * t);
}

// Mirrors rangeWeight() in engine/src/shaders/shared/layer2_linear.slang: the
// luma window is compared against log2(Y / midGrey) mapped over [-6, +4]
// stops, and the colour window is a circular hue band gated by a saturation
// floor. The defaults (full luma span, zero tolerance) return 1 for every
// pixel, so a layer written before WP-3C grades exactly as it did.
double range_weight(const LocalLayer& layer, const float* rgb) {
    double inside = 1.0;
    if (layer.luma_low > 0.0 || layer.luma_high < 1.0 || layer.luma_feather > 0.0) {
        const double y = prophoto_y(double(rgb[0]), double(rgb[1]), double(rgb[2]));
        const double ev = std::log2(std::max(y, 1e-6) / kMidGrey);
        const double t = clamp01((ev + 6.0) / 10.0);
        const double soft = std::max(layer.luma_feather, 1e-4);
        inside *= smoothstep01(layer.luma_low - soft, layer.luma_low + soft, t) *
                  (1.0 - smoothstep01(layer.luma_high - soft, layer.luma_high + soft, t));
    }
    if (layer.color_tolerance > 0.0) {
        const double red = double(rgb[0]), green = double(rgb[1]), blue = double(rgb[2]);
        const double top = std::max(std::max(red, green), blue);
        const double bottom = std::min(std::min(red, green), blue);
        const double delta = top - bottom;
        double hue = 0.0;
        if (delta > 1e-6) {
            if (top == red) hue = 60.0 * ((green - blue) / delta);
            else if (top == green) hue = 60.0 * ((blue - red) / delta + 2.0);
            else hue = 60.0 * ((red - green) / delta + 4.0);
            if (hue < 0.0) hue += 360.0;
        }
        const double distance = std::abs(hue - layer.color_hue);
        const double circular = std::min(distance, 360.0 - distance);
        const double edge = std::max(layer.color_tolerance * 0.5, 1e-3);
        const double soft = std::max(edge * 0.15, 1e-3);
        inside *= 1.0 - smoothstep01(edge - soft, edge + soft, circular);
        const double saturation = top > 1e-6 ? delta / top : 0.0;
        inside *= smoothstep01(layer.color_saturation - 0.02, layer.color_saturation + 0.02, saturation);
    }
    return clamp01(inside);
}

// T is double for the previous path and float for the default. The formulas
// are the same; only the colour arithmetic narrows. Mask weights stay double
// and are converted once, at the call.
template <typename T>
void grade_pixel(float* rgb, const LocalLayer& layer, T weight, bool linear) {
    if (weight <= T(1e-6)) return;
    const T w = weight;
    // The single-source shader shapes tone with the D50 ProPhoto Y row. The
    // encoded path keeps the Rec. 2020 luma it has always used, so PV1 pixels
    // stay put; the linear reference follows the shader exactly.
    const auto luma_of = [&](const float* p) -> T {
        return linear ? T(prophoto_y(double(p[0]), double(p[1]), double(p[2]))) : T(luminance(p));
    };

    if (layer.exposure_ev != 0.0) {
        const float gain = float(std::exp2(T(layer.exposure_ev) * w));
        rgb[0] *= gain; rgb[1] *= gain; rgb[2] *= gain;
    }
    if (layer.temperature != 0.0 || layer.tint != 0.0) {
        const T t = T(layer.temperature / 100.0) * w;
        const T g = T(layer.tint / 100.0) * w;
        rgb[0] = float(T(rgb[0]) * (T(1) + T(0.25) * t) * (T(1) + T(0.05) * g));
        rgb[1] = float(T(rgb[1]) * (T(1) - T(0.20) * g));
        rgb[2] = float(T(rgb[2]) * (T(1) - T(0.25) * t) * (T(1) + T(0.05) * g));
    }
    if (layer.contrast != 0.0) {
        const T factor = T(1) + T(layer.contrast / 100.0) * w;
        for (int c = 0; c < 3; ++c) rgb[c] = float(T(kMidGrey) + (T(rgb[c]) - T(kMidGrey)) * factor);
    }
    if (layer.highlights != 0.0 || layer.shadows != 0.0) {
        const T luma = luma_of(rgb);
        const T highlight = T(clamp01((double(luma) - kMidGrey) / (1.0 - kMidGrey)));
        const T shadow = T(1.0 - clamp01(double(luma) / kMidGrey));
        const T factor = (T(1) + T(layer.highlights / 100.0) * w * highlight) *
                         (T(1) + T(layer.shadows / 100.0) * w * shadow);
        for (int c = 0; c < 3; ++c) rgb[c] = float(T(rgb[c]) * factor);
    }
    if (layer.saturation != 0.0) {
        const T luma = luma_of(rgb);
        const T factor = T(1) + T(layer.saturation / 100.0) * w;
        for (int c = 0; c < 3; ++c) rgb[c] = float(luma + (T(rgb[c]) - luma) * factor);
    }
    if (linear && layer.grayscale > 0.0) {
        const T y = luma_of(rgb);
        const T amount = T(clamp01(layer.grayscale * double(w)));
        // x*(1-a) + y*a matches the shader's `mix` form, so a full-strength
        // conversion lands on exactly the luma in both implementations.
        const T keep = T(1) - amount;
        for (int c = 0; c < 3; ++c) rgb[c] = float(T(rgb[c]) * keep + y * amount);
    }
    // The encoded path grades display-referred pixels, which cannot go below
    // black. The linear (PV2) reference keeps signed values the way
    // layer2_linear.slang does: delivery owns the clip, and clamping here would
    // make the reference disagree with the GPU on out-of-gamut pixels.
    if (!linear)
        for (int c = 0; c < 3; ++c)
            if (rgb[c] < 0.0f) rgb[c] = 0.0f;
}

bool local_grade_is_double() {
    const char* env = std::getenv("CLEARROLL_LOCAL_GRADE");
    if (!env || !*env) env = std::getenv("SPEKTRALAB_LOCAL_GRADE");
    return env && std::strcmp(env, "double") == 0;
}

bool local_grade_gpu_enabled() {
    const char* env = std::getenv("CLEARROLL_LOCAL_GPU");
    if (!env || !*env) env = std::getenv("SPEKTRALAB_LOCAL_GPU");
    return !env || std::strcmp(env, "0") != 0;
}

}  // namespace

bool prepare_gpu_local_layers(const std::vector<LocalLayer>& layers,
                              uint32_t approx_w, uint32_t approx_h,
                              const std::string& mask_key,
                              const SubjectSource* source,
                              std::vector<spk::view::LocalLayer>& out,
                              double* mask_ms, spk::view::ProcessVersion version) {
    out.clear();
    if (mask_ms) *mask_ms = 0.0;
    if (layers.empty()) return true;
    if (version == spk::view::ProcessVersion::Encoded &&
        (local_grade_is_double() || !local_grade_gpu_enabled())) return false;

    const auto started = std::chrono::steady_clock::now();
    bool has_subject = false;
    for (const LocalLayer& layer : layers)
        if (layer.enabled && (layer.kind == 2 ||
                              std::any_of(layer.components.begin(), layer.components.end(),
                                          [](const LocalComponent& c) { return c.op != 0 && c.kind == 2; })))
            has_subject = true;

    SubjectMask subject;
    if (has_subject) {
        if (!source || !source->rgb || source->width == 0 || source->height == 0)
            return false;
        subject = build_subject_mask(nullptr, source->width, source->height, mask_key, source,
                                     version == spk::view::ProcessVersion::Linear);
        if (subject.w == 0 || subject.h == 0 || subject.sdf.empty())
            return false;
    }

    out.reserve(layers.size());
    const uint32_t bw = std::max(1u, approx_w);
    const uint32_t bh = std::max(1u, approx_h);
    for (const LocalLayer& src : layers) {
        if (!src.enabled) continue;  // the eye hides the layer without a cost
        spk::view::LocalLayer dst;
        dst.kind = uint32_t(src.kind);
        dst.x0 = float(src.x0);
        dst.y0 = float(src.y0);
        dst.x1 = float(src.x1);
        dst.y1 = float(src.y1);
        dst.cx = float(src.cx);
        dst.cy = float(src.cy);
        dst.radius = float(src.radius);
        dst.radius_y = float(src.radius_y);
        dst.angle = float(src.angle);
        dst.feather = float(src.feather);
        dst.invert = src.invert;
        dst.exposure_ev = float(src.exposure_ev);
        dst.contrast = float(src.contrast);
        dst.saturation = float(src.saturation);
        dst.temperature = float(src.temperature);
        dst.tint = float(src.tint);
        dst.highlights = float(src.highlights);
        dst.shadows = float(src.shadows);
        dst.opacity = float(src.opacity);
        dst.grayscale = float(src.grayscale);
        dst.luma_low = float(src.luma_low);
        dst.luma_high = float(src.luma_high);
        dst.luma_feather = float(src.luma_feather);
        dst.color_hue = float(src.color_hue);
        dst.color_tolerance = float(src.color_tolerance);
        dst.color_saturation = float(src.color_saturation);
        dst.clarity = float(src.clarity);
        if (src.kind == 2) {
            if (src.strokes.empty()) {
                dst.mask_w = subject.w;
                dst.mask_h = subject.h;
                dst.mask_data = subject.sdf;
            } else {
                // Bake SDF + feather + invert + refinement strokes into a
                // pre-resolved weight grid so GPU shader evaluates it via kind=3.
                BrushMask refined = build_refined_subject_mask(src, subject, bw, bh);
                dst.kind = 3;
                dst.invert = false;
                dst.mask_w = refined.w;
                dst.mask_h = refined.h;
                dst.mask_data = std::move(refined.data);
            }
        } else if (src.kind == 3) {
            BrushMask bm = build_brush_mask(src, bw, bh);
            dst.mask_w = bm.w;
            dst.mask_h = bm.h;
            dst.mask_data = std::move(bm.data);
        }
        // Boolean components keep their own shape record; brush and refined
        // subject shapes are baked into a grid, exactly like the primary.
        for (const LocalComponent& component : src.components) {
            if (component.op == 0) continue;
            spk::view::LocalComponent target;
            target.combine = uint32_t(component.op);
            target.kind = uint32_t(component.kind);
            target.invert = component.invert;
            target.x0 = float(component.x0);
            target.y0 = float(component.y0);
            target.x1 = float(component.x1);
            target.y1 = float(component.y1);
            target.cx = float(component.cx);
            target.cy = float(component.cy);
            target.radius = float(component.radius);
            target.radius_y = float(component.radius_y);
            target.angle = float(component.angle);
            target.feather = float(component.feather);
            if (component.kind == 2) {
                if (component.strokes.empty()) {
                    target.mask_w = subject.w;
                    target.mask_h = subject.h;
                    target.mask_data = subject.sdf;
                } else {
                    BrushMask refined = build_refined_subject_mask(component, subject, bw, bh);
                    target.kind = 3;
                    target.invert = false;
                    target.mask_w = refined.w;
                    target.mask_h = refined.h;
                    target.mask_data = std::move(refined.data);
                }
            } else if (component.kind == 3) {
                BrushMask bm = build_brush_mask(component, bw, bh);
                target.mask_w = bm.w;
                target.mask_h = bm.h;
                target.mask_data = std::move(bm.data);
            }
            dst.components.push_back(std::move(target));
        }
        out.push_back(std::move(dst));
    }
    if (mask_ms) {
        *mask_ms = std::chrono::duration<double, std::milli>(
                       std::chrono::steady_clock::now() - started).count();
    }
    return true;
}

unsigned local_worker_count(uint32_t rows, uint32_t cols) {
    return local_thread_count(rows, cols);
}

// Brush strokes are shared by brush layers, subject refinement and boolean
// components, so the wire rules live here once.
bool parse_strokes(const Json& source, std::vector<BrushStroke>& out, std::string& error,
                   const std::string& where) {
    const Json& strokes = source.at("strokes");
    if (!strokes.is_array() || strokes.items().size() > 128) {
        error = where + ".strokes must be an array of at most 128 strokes";
        return false;
    }
    for (size_t s = 0; s < strokes.items().size(); ++s) {
        const Json& entry = strokes.items()[s];
        if (!entry.is_object()) {
            error = where + ".strokes must contain objects";
            return false;
        }
        BrushStroke stroke;
        const Json& points = entry.at("points");
        if (!points.is_array() || points.items().empty() || points.items().size() > 4096) {
            error = where + ".strokes[].points must be a non-empty array of at most 4096 points";
            return false;
        }
        for (const Json& point : points.items()) {
            if (!point.is_array() || point.items().size() != 2) {
                error = where + ".strokes[].points must contain [x, y]";
                return false;
            }
            const double x = point.items()[0].as_double(-1.0);
            const double y = point.items()[1].as_double(-1.0);
            if (x < 0.0 || x > 1.0 || y < 0.0 || y > 1.0 || !std::isfinite(x) || !std::isfinite(y)) {
                error = where + ".strokes[].points must be normalised to 0..1";
                return false;
            }
            stroke.points.emplace_back(x, y);
        }
        stroke.radius = number_field(entry, "radius", 0.04, 0.0005, 0.5, error, where.c_str());
        stroke.feather = number_field(entry, "feather", 0.5, 0.01, 1.0, error, where.c_str());
        stroke.erase = bool_field(entry, "erase", false, error, where.c_str());
        out.push_back(std::move(stroke));
    }
    return true;
}

// Both wire arrays -- `localAdjustments` (WP-3C grades) and `opticalDodgeBurn`
// (WP-3E print-side exposure) -- describe a mask with the same shape record.
// One parser keeps the geometry clamp, the component fold and the stroke rules
// identical; `optical` changes only which fields are read (the exposure is the
// wire `ev`, and the grade-only fields do not exist at this stage) and how the
// error names the array.
bool parse_layer_array(const Json& adjustments, const char* field, bool optical,
                       std::vector<LocalLayer>& out, std::string& error) {
    out.clear();
    if (!adjustments.is_object()) {
        error = "adjustments must be an object";
        return false;
    }
    const Json& list = adjustments.at(field);
    if (list.is_null()) return true;
    if (!list.is_array()) {
        error = std::string(field) + " must be an array";
        return false;
    }
    if (list.items().size() > size_t(kMaxLayers)) {
        error = std::string(field) + " supports at most 16 layers";
        return false;
    }
    for (size_t i = 0; i < list.items().size(); ++i) {
        const Json& raw = list.items()[i];
        if (!raw.is_object()) {
            error = std::string(field) + "[" + std::to_string(i) + "] must be an object";
            return false;
        }
        LocalLayer layer;
        const std::string name = std::string(field) + "[" + std::to_string(i) + "]";
        const Json& kind = raw.at("kind");
        const auto& kinds = spk::param_schema::localMaskKind;
        const auto match = std::find_if(kinds.begin(), kinds.end(), [&](const auto& entry) {
            if (kind.is_string()) return entry.name == kind.as_string();
            return kind.is_number() && entry.code == kind.as_int();
        });
        if (match == kinds.end()) {
            error = name + ".kind is unsupported";
            return false;
        }
        layer.kind = match->code;
        layer.enabled = bool_field(raw, "enabled", true, error, name.c_str());
        layer.x0 = number_field(raw, "x0", 0.5, -1.0, 2.0, error, name.c_str());
        layer.y0 = number_field(raw, "y0", 0.0, -1.0, 2.0, error, name.c_str());
        layer.x1 = number_field(raw, "x1", 0.5, -1.0, 2.0, error, name.c_str());
        layer.y1 = number_field(raw, "y1", 1.0, -1.0, 2.0, error, name.c_str());
        layer.cx = number_field(raw, "cx", 0.5, -1.0, 2.0, error, name.c_str());
        layer.cy = number_field(raw, "cy", 0.5, -1.0, 2.0, error, name.c_str());
        layer.radius = number_field(raw, "radius", 0.5, 0.01, 2.0, error, name.c_str());
        if (raw.has("radiusY")) layer.radius_y = number_field(raw, "radiusY", 0.5, 0.02, 2.0, error, name.c_str());
        if (raw.has("angle")) layer.angle = number_field(raw, "angle", 0.0, -360.0, 360.0, error, name.c_str());
        layer.feather = number_field(raw, "feather", 0.35, 0.0, 2.0, error, name.c_str());
        layer.invert = bool_field(raw, "invert", false, error, name.c_str());
        if (optical) {
            // The paper's net exposure change, in stops: -4..+4. A non-number
            // or a non-finite value is a bad request, never a silent zero
            // (design §5.5); a finite value outside the range is clamped, like
            // the local grade's exposure slider.
            const Json& ev = raw.at("ev");
            if (!ev.is_null()) {
                if (!ev.is_number()) {
                    error = name + ".ev must be a number";
                    return false;
                }
                if (!std::isfinite(ev.as_double())) {
                    error = name + ".ev must be a finite number";
                    return false;
                }
                layer.exposure_ev = std::min(4.0, std::max(-4.0, ev.as_double()));
            }
        } else {
            layer.exposure_ev = number_field(raw, "exposure", 0.0, -4.0, 4.0, error, name.c_str());
            layer.contrast = number_field(raw, "contrast", 0.0, -100.0, 100.0, error, name.c_str());
            layer.saturation = number_field(raw, "saturation", 0.0, -100.0, 100.0, error, name.c_str());
            layer.temperature = number_field(raw, "temperature", 0.0, -100.0, 100.0, error, name.c_str());
            layer.tint = number_field(raw, "tint", 0.0, -100.0, 100.0, error, name.c_str());
            layer.highlights = number_field(raw, "highlights", 0.0, -100.0, 100.0, error, name.c_str());
            layer.shadows = number_field(raw, "shadows", 0.0, -100.0, 100.0, error, name.c_str());
            layer.opacity = number_field(raw, "opacity", 1.0, 0.0, 1.0, error, name.c_str());
            layer.grayscale = number_field(raw, "grayscale", 0.0, 0.0, 100.0, error, name.c_str()) / 100.0;
            // A range restriction narrows the mask to the pixels the user picked.
            // The sliders are fractions of log2(Y / midGrey) over [-6, +4] stops.
            // Omitted sliders keep the "select everything" window.
            layer.luma_low = number_field(raw, "lumaLow", -0.25, -0.5, 1.5, error, name.c_str());
            layer.luma_high = number_field(raw, "lumaHigh", 1.25, -0.5, 1.5, error, name.c_str());
            layer.luma_feather = number_field(raw, "lumaFeather", 0.0, 0.0, 0.5, error, name.c_str());
            if (layer.luma_low > layer.luma_high) std::swap(layer.luma_low, layer.luma_high);
            layer.color_hue = number_field(raw, "colorHue", 0.0, 0.0, 360.0, error, name.c_str());
            layer.color_tolerance = number_field(raw, "colorTolerance", 0.0, 0.0, 180.0, error, name.c_str());
            layer.color_saturation = number_field(raw, "colorSaturation", 0.0, 0.0, 1.0, error, name.c_str());
            layer.clarity = number_field(raw, "clarity", 0.0, -100.0, 100.0, error, name.c_str()) / 100.0;
        }
        // Boolean components: `op` folds a second shape into this mask (1
        // union, 2 intersect, 3 subtract). The layer keeps one grade.
        if (raw.has("components") && !raw.at("components").is_null()) {
            const Json& components = raw.at("components");
            if (!components.is_array() || components.items().size() > 4) {
                error = name + ".components must be an array of at most 4 shapes";
                return false;
            }
            for (size_t ci = 0; ci < components.items().size(); ++ci) {
                const Json& entry = components.items()[ci];
                const std::string where = name + ".components[" + std::to_string(ci) + "]";
                if (!entry.is_object()) {
                    error = where + " must be an object";
                    return false;
                }
                LocalComponent component;
                const std::string op = entry.at("op").is_string() ? entry.at("op").as_string() : std::string();
                const int op_code = entry.at("op").is_number() ? entry.at("op").as_int(0) : 0;
                if (op == "union" || op_code == 1) component.op = 1;
                else if (op == "intersect" || op_code == 2) component.op = 2;
                else if (op == "subtract" || op_code == 3) component.op = 3;
                else {
                    error = where + ".op must be \"union\", \"intersect\" or \"subtract\"";
                    return false;
                }
                const Json& component_kind = entry.at("kind");
                const auto& known = spk::param_schema::localMaskKind;
                const auto found = std::find_if(known.begin(), known.end(), [&](const auto& candidate) {
                    if (component_kind.is_string()) return candidate.name == component_kind.as_string();
                    return component_kind.is_number() && candidate.code == component_kind.as_int();
                });
                if (found == known.end()) {
                    error = where + ".kind is unsupported";
                    return false;
                }
                component.kind = found->code;
                component.invert = bool_field(entry, "invert", false, error, where.c_str());
                component.x0 = number_field(entry, "x0", 0.5, -1.0, 2.0, error, where.c_str());
                component.y0 = number_field(entry, "y0", 0.0, -1.0, 2.0, error, where.c_str());
                component.x1 = number_field(entry, "x1", 0.5, -1.0, 2.0, error, where.c_str());
                component.y1 = number_field(entry, "y1", 1.0, -1.0, 2.0, error, where.c_str());
                component.cx = number_field(entry, "cx", 0.5, -1.0, 2.0, error, where.c_str());
                component.cy = number_field(entry, "cy", 0.5, -1.0, 2.0, error, where.c_str());
                component.radius = number_field(entry, "radius", 0.5, 0.01, 2.0, error, where.c_str());
                if (entry.has("radiusY")) component.radius_y = number_field(entry, "radiusY", 0.5, 0.02, 2.0, error, where.c_str());
                if (entry.has("angle")) component.angle = number_field(entry, "angle", 0.0, -360.0, 360.0, error, where.c_str());
                component.feather = number_field(entry, "feather", 0.35, 0.0, 2.0, error, where.c_str());
                if (component.kind == 3 || (component.kind == 2 && entry.has("strokes"))) {
                    if (!parse_strokes(entry, component.strokes, error, where)) return false;
                }
                layer.components.push_back(std::move(component));
            }
        }
        if (layer.kind == 3 || (layer.kind == 2 && raw.has("strokes") && !raw.at("strokes").is_null())) {
            if (!parse_strokes(raw, layer.strokes, error, name)) return false;
        }
        if (!error.empty()) return false;
        out.push_back(layer);
    }
    return true;
}

bool parse_local_layers(const Json& adjustments, std::vector<LocalLayer>& out, std::string& error) {
    return parse_layer_array(adjustments, "localAdjustments", false, out, error);
}

bool parse_dodge_burn_layers(const Json& adjustments, std::vector<LocalLayer>& out,
                             std::string& error) {
    return parse_layer_array(adjustments, "opticalDodgeBurn", true, out, error);
}

std::vector<uint8_t> mask_coverage(const LocalLayer& layer, uint32_t w, uint32_t h,
                                   const SubjectMask& subject) {
    // A hidden mask draws nothing, and skipping the matte build keeps the eye
    // cheap on subject layers.
    if (!layer.enabled) return std::vector<uint8_t>(size_t(w) * h, 0);
    BrushMask brush;
    if (layer.kind == 3) brush = build_brush_mask(layer, w, h);
    else if (layer.kind == 2 && !layer.strokes.empty()) brush = build_refined_subject_mask(layer, subject, w, h);
    std::vector<BrushMask> component_masks(layer.components.size());
    for (size_t i = 0; i < layer.components.size(); ++i) {
        const LocalComponent& component = layer.components[i];
        if (component.op == 0) continue;
        if (component.kind == 3) component_masks[i] = build_brush_mask(component, w, h);
        else if (component.kind == 2 && !component.strokes.empty())
            component_masks[i] = build_refined_subject_mask(component, subject, w, h);
    }
    std::vector<uint8_t> coverage(size_t(w) * h);
    parallel_rows(h, local_thread_count(h, w), [&](uint32_t y0, uint32_t y1) {
        for (uint32_t y = y0; y < y1; ++y) {
            for (uint32_t x = 0; x < w; ++x) {
                const double weight = prepared_mask_weight(layer, subject, brush, component_masks, x, y, w, h);
                coverage[size_t(y) * w + x] = uint8_t(std::lround(clamp01(weight) * 255.0));
            }
        }
    });
    return coverage;
}

void rasterize_print_exposure_grid(const std::vector<LocalLayer>& layers,
                                   const SubjectMask& subject, uint32_t gw, uint32_t gh,
                                   std::vector<float>& out) {
    out.clear();
    if (gw == 0 || gh == 0) return;
    out.assign(size_t(gw) * size_t(gh), 0.0f);
    // Bake the per-layer masks once per grid. Brush and refined-subject masks
    // are weight grids (`build_brush_mask` caps their long edge at 1024 px, as
    // in the local grade), linear and radial shapes stay analytic; every layer
    // then reads the same weight record `mask_coverage` uses.
    std::vector<BrushMask> brush_masks(layers.size());
    std::vector<std::vector<BrushMask>> component_masks(layers.size());
    std::vector<bool> contributes(layers.size(), false);
    bool any = false;
    for (size_t li = 0; li < layers.size(); ++li) {
        const LocalLayer& layer = layers[li];
        if (!layer.enabled || layer.exposure_ev == 0.0) continue;
        contributes[li] = true;
        any = true;
        if (layer.kind == 3) {
            brush_masks[li] = build_brush_mask(layer, gw, gh);
        } else if (layer.kind == 2 && !layer.strokes.empty()) {
            brush_masks[li] = build_refined_subject_mask(layer, subject, gw, gh);
        }
        component_masks[li].resize(layer.components.size());
        for (size_t ci = 0; ci < layer.components.size(); ++ci) {
            const LocalComponent& component = layer.components[ci];
            if (component.op == 0) continue;
            if (component.kind == 3) component_masks[li][ci] = build_brush_mask(component, gw, gh);
            else if (component.kind == 2 && !component.strokes.empty())
                component_masks[li][ci] = build_refined_subject_mask(component, subject, gw, gh);
        }
    }
    if (!any) return;
    // The design fixes the accumulation order and precision: double in array
    // order, clamp, then one round to float32. Cells are independent, so a
    // parallel run is byte-identical to `SPEKTRALAB_LOCAL_THREADS=1`.
    std::vector<double> accumulated(size_t(gw) * size_t(gh), 0.0);
    parallel_rows(gh, local_thread_count(gh, gw), [&](uint32_t y0, uint32_t y1) {
        for (uint32_t y = y0; y < y1; ++y) {
            for (uint32_t x = 0; x < gw; ++x) {
                double sum = 0.0;
                for (size_t li = 0; li < layers.size(); ++li) {
                    if (!contributes[li]) continue;
                    const LocalLayer& layer = layers[li];
                    sum += layer.exposure_ev *
                           prepared_mask_weight(layer, subject, brush_masks[li], component_masks[li],
                                                x, y, gw, gh);
                }
                accumulated[size_t(y) * gw + x] = std::min(4.0, std::max(-4.0, sum));
            }
        }
    });
    for (size_t i = 0; i < accumulated.size(); ++i) out[i] = float(accumulated[i]);
}

// Mirrors spk_clarity_grid in the single-source shader: a box downsample of the
// linear print into a grid at most 1024 px on the long edge, then a separable
// Gaussian whose sigma is a fraction of the *grid* (0.15 % of its long edge), so
// a preview and a full export see the same neighbourhood.
struct ClarityGrid {
    uint32_t w = 0, h = 0;
    std::vector<float> data;

    // Bilinear sample in normalised frame coordinates, matching sampleMask().
    double sample(double nx, double ny) const {
        if (w == 0 || h == 0 || data.empty()) return 0.0;
        const double bx = double(w - 1), by = double(h - 1);
        const double cx = std::clamp(nx * double(w) - 0.5, 0.0, bx);
        const double cy = std::clamp(ny * double(h) - 0.5, 0.0, by);
        const uint32_t x0 = uint32_t(cx), y0 = uint32_t(cy);
        const uint32_t x1 = std::min<uint32_t>(x0 + 1, w - 1), y1 = std::min<uint32_t>(y0 + 1, h - 1);
        const double fx = cx - double(x0), fy = cy - double(y0);
        const auto at = [&](uint32_t x, uint32_t y) { return double(data[size_t(y) * w + x]); };
        return (at(x0, y0) * (1 - fx) + at(x1, y0) * fx) * (1 - fy) +
               (at(x0, y1) * (1 - fx) + at(x1, y1) * fx) * fy;
    }
};

ClarityGrid build_clarity_grid(const float* rgb, uint32_t w, uint32_t h) {
    ClarityGrid grid;
    if (rgb == nullptr || w == 0 || h == 0) return grid;
    const uint32_t long_edge = std::max(w, h);
    const uint32_t grid_long = std::min<uint32_t>(1024u, long_edge);
    const double scale = double(grid_long) / double(long_edge);
    grid.w = std::max(1u, uint32_t(std::lround(double(w) * scale)));
    grid.h = std::max(1u, uint32_t(std::lround(double(h) * scale)));
    const double sigma = std::max(0.75, 0.0015 * double(grid_long));
    const uint32_t radius = uint32_t(std::ceil(3.0 * sigma));
    // Pass 0: stratified 4x4 box of the source window each grid cell covers.
    constexpr uint32_t taps = 4;
    const double span_x = double(w) / double(grid.w);
    const double span_y = double(h) / double(grid.h);
    std::vector<float> plane(size_t(grid.w) * grid.h);
    for (uint32_t y = 0; y < grid.h; ++y) {
        for (uint32_t x = 0; x < grid.w; ++x) {
            double total = 0.0;
            for (uint32_t sy = 0; sy < taps; ++sy) {
                const uint32_t py = std::min(h - 1, uint32_t((double(y) + (double(sy) + 0.5) / taps) * span_y));
                for (uint32_t sx = 0; sx < taps; ++sx) {
                    const uint32_t px = std::min(w - 1, uint32_t((double(x) + (double(sx) + 0.5) / taps) * span_x));
                    const float* p = rgb + (size_t(py) * w + px) * 3;
                    total += prophoto_y(double(p[0]), double(p[1]), double(p[2]));
                }
            }
            plane[size_t(y) * grid.w + x] = float(total / double(taps * taps));
        }
    }
    // Passes 1 and 2: separable Gaussian with edge clamping and a normalised
    // weight sum, exactly like the shader.
    std::vector<double> weights(size_t(radius) * 2 + 1);
    double sum = 0.0;
    for (uint32_t i = 0; i <= radius * 2; ++i) {
        const double offset = double(int(i) - int(radius));
        weights[i] = std::exp(-0.5 * (offset / sigma) * (offset / sigma));
        sum += weights[i];
    }
    for (double& weight : weights) weight /= sum;
    std::vector<float> horizontal(plane.size());
    for (uint32_t y = 0; y < grid.h; ++y) {
        for (uint32_t x = 0; x < grid.w; ++x) {
            double acc = 0.0;
            for (uint32_t i = 0; i <= radius * 2; ++i) {
                const int tx = std::clamp(int(x) + int(i) - int(radius), 0, int(grid.w) - 1);
                acc += double(plane[size_t(y) * grid.w + uint32_t(tx)]) * weights[i];
            }
            horizontal[size_t(y) * grid.w + x] = float(acc);
        }
    }
    grid.data.resize(plane.size());
    for (uint32_t y = 0; y < grid.h; ++y) {
        for (uint32_t x = 0; x < grid.w; ++x) {
            double acc = 0.0;
            for (uint32_t i = 0; i <= radius * 2; ++i) {
                const int ty = std::clamp(int(y) + int(i) - int(radius), 0, int(grid.h) - 1);
                acc += double(horizontal[size_t(uint32_t(ty)) * grid.w + x]) * weights[i];
            }
            grid.data[size_t(y) * grid.w + x] = float(acc);
        }
    }
    return grid;
}

// The shader's applyClarity: add the detail the blur removed, scaled by the
// layer's clarity and its mask weight, keeping the pixel's chroma by scaling all
// channels with the luminance ratio (an additive fallback near black).
void apply_clarity(float* rgb, double clarity, double weight, double base_luma, bool linear) {
    if (!linear || clarity == 0.0) return;
    const double y = prophoto_y(double(rgb[0]), double(rgb[1]), double(rgb[2]));
    const double target = y + (y - base_luma) * clarity * weight;
    if (y > 1e-4) {
        const double ratio = target / y;
        for (int c = 0; c < 3; ++c) rgb[c] = float(double(rgb[c]) * ratio);
    } else {
        const double add = (target - y) / 3.0;
        for (int c = 0; c < 3; ++c) rgb[c] = float(double(rgb[c]) + add);
    }
}

void apply_local_layers(float* rgb, uint32_t w, uint32_t h, const std::vector<LocalLayer>& layers,
                        const std::string& mask_key, const SubjectSource* source, LocalGradeTiming* timing,
                        bool linear) {
    if (layers.empty() || w == 0 || h == 0) return;
    const auto started = std::chrono::steady_clock::now();
    bool has_subject = false;
    for (const LocalLayer& layer : layers)
        if (layer.enabled && layer.kind == 2) has_subject = true;
    // A subject mask must see the ungraded frame, so it is built once, before
    // the first layer touches a pixel. Building it inside the loop would make
    // one layer's weight depend on the layers before it.
    SubjectMask subject;
    if (has_subject) subject = build_subject_mask(rgb, w, h, mask_key, source);
    std::vector<BrushMask> brush_masks(layers.size());
    // One baked grid per boolean component that needs one (brush, or a subject
    // component with refinement strokes). Linear and radial components are
    // evaluated analytically.
    std::vector<std::vector<BrushMask>> component_masks(layers.size());
    for (size_t li = 0; li < layers.size(); ++li) {
        if (layers[li].kind == 3) brush_masks[li] = build_brush_mask(layers[li], w, h);
        else if (layers[li].kind == 2 && !layers[li].strokes.empty())
            brush_masks[li] = build_refined_subject_mask(layers[li], subject, w, h);
        const auto& components = layers[li].components;
        component_masks[li].resize(components.size());
        for (size_t ci = 0; ci < components.size(); ++ci) {
            const LocalComponent& component = components[ci];
            if (component.op == 0) continue;
            if (component.kind == 3) component_masks[li][ci] = build_brush_mask(component, w, h);
            else if (component.kind == 2 && !component.strokes.empty())
                component_masks[li][ci] = build_refined_subject_mask(component, subject, w, h);
        }
    }
    const auto graded = std::chrono::steady_clock::now();
    if (timing) timing->mask_ms = std::chrono::duration<double, std::milli>(graded - started).count();
    const bool precise = local_grade_is_double();
    // One blurred luma plane per frame, built from the ungraded pixels the way
    // the engine's spk_clarity_grid pass does.
    ClarityGrid clarity;
    if (linear) {
        for (const LocalLayer& layer : layers)
            if (layer.enabled && layer.clarity != 0.0) {
                clarity = build_clarity_grid(rgb, w, h);
                break;
            }
    }
    // One row range per thread. Pixels do not read their neighbours, and each
    // layer still runs in order on its own pixel, so the bytes match the
    // single-threaded loop. The mask grids above are finished before any grade
    // thread starts.
    const unsigned threads = local_thread_count(h, w);
    parallel_rows(h, threads, [&](uint32_t y0, uint32_t y1) {
        for (uint32_t y = y0; y < y1; ++y) {
            float* row = rgb + size_t(y) * w * 3;
            for (uint32_t x = 0; x < w; ++x) {
                float* pixel = row + size_t(x) * 3;
                for (size_t li = 0; li < layers.size(); ++li) {
                    const LocalLayer& layer = layers[li];
                    if (!layer.enabled) continue;
                    // Restrictions narrow the visible mask and opacity only
                    // scales the grade, exactly as the single-source shader
                    // does; both read the pixel before this layer's grade.
                    const double strength = linear ? range_weight(layer, pixel) * layer.opacity : 1.0;
                    const double weight = prepared_mask_weight(layer, subject, brush_masks[li], component_masks[li], x, y, w, h) * strength;
                    if (precise) grade_pixel<double>(pixel, layer, weight, linear);
                    else grade_pixel<float>(pixel, layer, float(weight), linear);
                    if (layer.clarity != 0.0 && clarity.w > 0) {
                        const double nx = (double(x) + 0.5) / double(w);
                        const double ny = (double(y) + 0.5) / double(h);
                        apply_clarity(pixel, layer.clarity, weight, clarity.sample(nx, ny), linear);
                    }
                }
            }
        }
    });
    if (timing)
        timing->grade_ms = std::chrono::duration<double, std::milli>(
                               std::chrono::steady_clock::now() - graded).count();
}

}  // namespace spkhost
