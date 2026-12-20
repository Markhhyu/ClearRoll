// subject_mask.cpp -- colour-based subject segmentation (see subject_mask.hpp).
//
// The algorithm is deliberately classical: there is no learned segmentation in
// this tree, and a local grade still needs to find a portrait's subject. Work
// at <= 384 px on the long edge, model the border ring as background colours
// and the centre as foreground colours, score every pixel by how much closer
// it is to one model than the other, clean the binary mask up, and turn it
// into a signed distance field so `feather` can be a distance instead of a
// blur.
//
// The mask reads the ungraded pixels (local_adjust.cpp builds it before the
// first layer runs), so it describes the frame the user saw, not a partially
// graded one.

#include "subject_mask.hpp"
#include "subject_outcome.hpp"

#include "local_adjust.hpp"
#include "segmentation_model.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdio>
#include <limits>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <unordered_map>
#include <utility>

namespace spkhost {
namespace {

constexpr uint32_t kWorkingLongEdge = 384;
constexpr int kClusters = 3;
constexpr int kClusterIterations = 5;
// Background is learned from the outer 7% of the short side (the protocol's
// 6-8% band). Pixels nearer the edge than this are also penalised later, so a
// subject that touches the frame edge does not silently redefine the background.
constexpr double kBorderBand = 0.07;
// Foreground seeds: the middle 34% x 40% of the frame.
constexpr double kSeedHalfWidth = 0.17;
constexpr double kSeedHalfHeight = 0.20;
// The centre prior is much wider than the seed ellipse -- 80% x 92% -- because
// a half-body portrait is longer than the seed region and must not be cut off
// by the prior alone.
constexpr double kPriorHalfWidth = 0.40;
constexpr double kPriorHalfHeight = 0.46;
constexpr double kPriorSlope = 0.35;
constexpr double kBorderPenalty = 0.18;
constexpr double kBorderPenaltyBand = 0.05;
constexpr double kColourWeight = 0.72;
constexpr double kPriorWeight = 0.28;
// Colour distances are in Oklab units. 0.035 makes a clear colour difference
// decisive while leaving a soft transition between the two models.
constexpr double kColourSigma = 0.035;
// Border pixels within this Oklab distance of the foreground model are
// treated as subject while the background model is refined: a portrait's
// shoulders or hand often sit inside the border band and must not teach the
// segmentation that skin is background.
constexpr double kSubjectColourRadius = 0.08;
// The fallback is a centred 60% x 76% ellipse: a typical portrait subject.
constexpr double kFallbackHalfWidth = 0.30;
constexpr double kFallbackHalfHeight = 0.38;
// Area outside this range is not a subject for the classical colour matte: it
// is a failed segmentation (or a frame that really is all subject), so fall
// back to the ellipse.
constexpr double kMinAreaFraction = 0.02;
constexpr double kMaxAreaFraction = 0.88;
// Semantic neural segmentation (ISNet) can accurately isolate small distant
// subjects (e.g. an environmental portrait where the person covers ~1% of the
// frame) as well as tight close-up portraits up to ~95%. Using the colour
// matte's 2% floor here discarded valid distant subjects and substituted the
// giant 60% x 76% fallback ellipse.
constexpr double kModelMinAreaFraction = 0.001;
constexpr int64_t kModelMinAreaPixels = 16;
constexpr double kModelMaxAreaFraction = 0.95;
// Retain secondary connected components that are at least 15% of the primary
// component so multi-person portraits survive while tiny stray wisps are dropped.
constexpr double kModelSecondaryComponentFraction = 0.15;
constexpr float kDistanceInf = 1.0e20f;

struct Lab { float L, a, b; };
struct Cluster { double L, a, b; };

double clamp01(double v) { return v < 0.0 ? 0.0 : (v > 1.0 ? 1.0 : v); }

Lab to_oklab(double r, double g, double b) {
    const double l = 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b;
    const double m = 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b;
    const double s = 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b;
    const double l_ = std::cbrt(l);
    const double m_ = std::cbrt(m);
    const double s_ = std::cbrt(s);
    Lab out;
    out.L = float(0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_);
    out.a = float(1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_);
    out.b = float(0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_);
    return out;
}

double distance2(const Lab& p, const Cluster& c) {
    const double dL = double(p.L) - c.L;
    const double da = double(p.a) - c.a;
    const double db = double(p.b) - c.b;
    return dL * dL + da * da + db * db;
}

// Deterministic k-means: seeds are luminance quantiles of the candidate set, so
// the same frame always produces the same clusters without an RNG.
void kmeans(const std::vector<Lab>& lab, const std::vector<uint32_t>& points, std::vector<Cluster>& centers) {
    centers.clear();
    if (points.empty()) return;
    const size_t k = std::min<size_t>(size_t(kClusters), points.size());
    std::vector<uint32_t> order(points);
    std::sort(order.begin(), order.end(), [&](uint32_t lhs, uint32_t rhs) {
        const Lab& a = lab[lhs];
        const Lab& b = lab[rhs];
        if (a.L != b.L) return a.L < b.L;
        if (a.a != b.a) return a.a < b.a;
        return a.b < b.b;
    });
    centers.resize(k);
    for (size_t c = 0; c < k; ++c) {
        const size_t pos = std::min(order.size() - 1, (2 * c + 1) * order.size() / (2 * k));
        const Lab& p = lab[order[pos]];
        centers[c] = Cluster{double(p.L), double(p.a), double(p.b)};
    }
    std::vector<double> sum_l(k), sum_a(k), sum_b(k);
    std::vector<uint32_t> count(k);
    for (int iteration = 0; iteration < kClusterIterations; ++iteration) {
        std::fill(sum_l.begin(), sum_l.end(), 0.0);
        std::fill(sum_a.begin(), sum_a.end(), 0.0);
        std::fill(sum_b.begin(), sum_b.end(), 0.0);
        std::fill(count.begin(), count.end(), 0u);
        for (uint32_t index : points) {
            const Lab& p = lab[index];
            size_t best = 0;
            double best_d = distance2(p, centers[0]);
            for (size_t c = 1; c < k; ++c) {
                const double d = distance2(p, centers[c]);
                if (d < best_d) { best_d = d; best = c; }
            }
            sum_l[best] += double(p.L);
            sum_a[best] += double(p.a);
            sum_b[best] += double(p.b);
            ++count[best];
        }
        for (size_t c = 0; c < k; ++c) {
            if (count[c] == 0) continue;  // keep the previous centre
            const double inv = 1.0 / double(count[c]);
            centers[c] = Cluster{sum_l[c] * inv, sum_a[c] * inv, sum_b[c] * inv};
        }
    }
}

double nearest_distance2(const Lab& p, const std::vector<Cluster>& centers) {
    double best = std::numeric_limits<double>::infinity();
    for (const Cluster& c : centers) best = std::min(best, distance2(p, c));
    return best;
}

SubjectMask ellipse_mask(uint32_t w, uint32_t h) {
    SubjectMask mask;
    mask.w = w;
    mask.h = h;
    if (w == 0 || h == 0) return mask;
    mask.sdf.assign(size_t(w) * size_t(h), 0.0f);
    const double ax = kFallbackHalfWidth * double(w);
    const double ay = kFallbackHalfHeight * double(h);
    const double min_axis = std::min(ax, ay);
    const double normalise = 1.0 / double(std::min(w, h));
    for (uint32_t y = 0; y < h; ++y) {
        for (uint32_t x = 0; x < w; ++x) {
            const double nx = (double(x) + 0.5) / double(w);
            const double ny = (double(y) + 0.5) / double(h);
            const double qx = (nx - 0.5) * double(w) / ax;
            const double qy = (ny - 0.5) * double(h) / ay;
            const double r = std::sqrt(qx * qx + qy * qy);
            // Exact on the axes and smooth between them: the fallback only has
            // to keep a grade on the subject, not to be a metric distance.
            mask.sdf[size_t(y) * w + x] = float((1.0 - r) * min_axis * normalise);
        }
    }
    return mask;
}

void morph3x3(const std::vector<uint8_t>& in, std::vector<uint8_t>& out, uint32_t w, uint32_t h, bool dilate) {
    out.resize(in.size());
    for (uint32_t y = 0; y < h; ++y) {
        for (uint32_t x = 0; x < w; ++x) {
            uint8_t value = dilate ? 0 : 1;
            for (int dy = -1; dy <= 1; ++dy) {
                const int yy = std::min<int>(int(h) - 1, std::max<int>(0, int(y) + dy));
                for (int dx = -1; dx <= 1; ++dx) {
                    const int xx = std::min<int>(int(w) - 1, std::max<int>(0, int(x) + dx));
                    const uint8_t v = in[size_t(yy) * w + size_t(xx)];
                    value = dilate ? std::max(value, v) : std::min(value, v);
                }
            }
            out[size_t(y) * w + x] = value;
        }
    }
}

// Two-pass 3-4 Chamfer distance transform. `dist` holds 0 at the nearest set
// member and infinity elsewhere; on return every cell holds an approximate
// distance in pixels.
void chamfer(std::vector<float>& dist, uint32_t w, uint32_t h) {
    constexpr float kOrth = 3.0f;
    constexpr float kDiag = 4.0f;
    for (uint32_t y = 0; y < h; ++y) {
        for (uint32_t x = 0; x < w; ++x) {
            const size_t i = size_t(y) * w + x;
            float d = dist[i];
            if (x > 0) d = std::min(d, dist[i - 1] + kOrth);
            if (y > 0) {
                d = std::min(d, dist[i - w] + kOrth);
                if (x > 0) d = std::min(d, dist[i - w - 1] + kDiag);
                if (x + 1 < w) d = std::min(d, dist[i - w + 1] + kDiag);
            }
            dist[i] = d;
        }
    }
    for (uint32_t y = h; y-- > 0;) {
        for (uint32_t x = w; x-- > 0;) {
            const size_t i = size_t(y) * w + x;
            float d = dist[i];
            if (x + 1 < w) d = std::min(d, dist[i + 1] + kOrth);
            if (y + 1 < h) {
                d = std::min(d, dist[i + w] + kOrth);
                if (x > 0) d = std::min(d, dist[i + w - 1] + kDiag);
                if (x + 1 < w) d = std::min(d, dist[i + w + 1] + kDiag);
            }
            dist[i] = d;
        }
    }
    for (float& d : dist) d /= 3.0f;
}

// Turns a model probability map (pw x ph) into the same SDF representation the
// colour matte produced.  The network already has semantic evidence; this pass
// removes thin disconnected wisps while preserving small distant subjects and
// multi-subject scenes.
SubjectMask mask_from_probability(const std::vector<float>& probability, uint32_t pw, uint32_t ph,
                                  uint32_t mw, uint32_t mh, bool* ellipse_fallback = nullptr) {
    if (ellipse_fallback) *ellipse_fallback = false;
    auto ellipse = [&]() {
        if (ellipse_fallback) *ellipse_fallback = true;
        return ellipse_mask(mw, mh);
    };
    if (pw == 0 || ph == 0 || probability.size() < size_t(pw) * size_t(ph) ||
        mw < 8 || mh < 8)
        return ellipse();
    const size_t n = size_t(mw) * size_t(mh);

    // Bilinear resample of the network output onto the matte's working grid.
    std::vector<float> score(n, 0.0f);
    for (uint32_t y = 0; y < mh; ++y) {
        const double fy = (double(y) + 0.5) * double(ph) / double(mh) - 0.5;
        const int y0 = std::max(0, std::min<int>(int(ph) - 1, int(std::floor(fy))));
        const int y1 = std::min<int>(int(ph) - 1, y0 + 1);
        const double wy = std::max(0.0, std::min(1.0, fy - double(y0)));
        for (uint32_t x = 0; x < mw; ++x) {
            const double fx = (double(x) + 0.5) * double(pw) / double(mw) - 0.5;
            const int x0 = std::max(0, std::min<int>(int(pw) - 1, int(std::floor(fx))));
            const int x1 = std::min<int>(int(pw) - 1, x0 + 1);
            const double wx = std::max(0.0, std::min(1.0, fx - double(x0)));
            const auto at = [&](int xx, int yy) {
                return double(probability[size_t(yy) * pw + size_t(xx)]);
            };
            const double top = at(x0, y0) * (1.0 - wx) + at(x1, y0) * wx;
            const double bottom = at(x0, y1) * (1.0 - wx) + at(x1, y1) * wx;
            score[size_t(y) * mw + x] = float(top * (1.0 - wy) + bottom * wy);
        }
    }

    // A small box smooth decides the 0.5 boundary on soft model edges.
    std::vector<float> smooth(n, 0.0f);
    for (uint32_t y = 0; y < mh; ++y) {
        for (uint32_t x = 0; x < mw; ++x) {
            double sum = 0.0;
            for (int dy = -1; dy <= 1; ++dy) {
                const uint32_t yy = uint32_t(std::min<int>(int(mh) - 1, std::max<int>(0, int(y) + dy)));
                for (int dx = -1; dx <= 1; ++dx) {
                    const uint32_t xx = uint32_t(std::min<int>(int(mw) - 1, std::max<int>(0, int(x) + dx)));
                    sum += double(score[size_t(yy) * mw + xx]);
                }
            }
            smooth[size_t(y) * mw + x] = float(sum / 9.0);
        }
    }
    std::vector<uint8_t> mask(n, 0);
    int64_t raw_area = 0;
    for (size_t i = 0; i < n; ++i) {
        mask[i] = smooth[i] >= 0.5f ? 1 : 0;
        raw_area += mask[i];
    }

    // A single 3x3 open/close removes isolated 1-px wisps and closes pinholes.
    // Skip the opening pass on small subjects (< 2% of frame) so thin heads and
    // limbs on distant portraits are not eroded away.
    std::vector<uint8_t> tmp;
    if (double(raw_area) >= kMinAreaFraction * double(n)) {
        morph3x3(mask, tmp, mw, mh, false);
        morph3x3(tmp, mask, mw, mh, true);
    }
    morph3x3(mask, tmp, mw, mh, true);
    morph3x3(tmp, mask, mw, mh, false);

    // Label connected components and retain the primary subject plus any
    // substantial secondary subjects (e.g. multi-person portraits), dropping
    // tiny disconnected wisps.
    std::vector<int32_t> labels(n, -1);
    std::vector<int64_t> comp_areas;
    std::vector<uint32_t> stack;
    int32_t largest = -1;
    int64_t largest_area = 0;
    int32_t next_label = 0;
    for (uint32_t start = 0; start < uint32_t(n); ++start) {
        if (!mask[start] || labels[start] >= 0) continue;
        int64_t area = 0;
        labels[start] = next_label;
        stack.push_back(start);
        while (!stack.empty()) {
            const uint32_t p = stack.back();
            stack.pop_back();
            ++area;
            const uint32_t px = p % mw, py = p / mw;
            for (int dy = -1; dy <= 1; ++dy) {
                for (int dx = -1; dx <= 1; ++dx) {
                    if (dx == 0 && dy == 0) continue;
                    const int qx = int(px) + dx, qy = int(py) + dy;
                    if (qx < 0 || qy < 0 || qx >= int(mw) || qy >= int(mh)) continue;
                    const uint32_t q = uint32_t(qy) * mw + uint32_t(qx);
                    if (mask[q] && labels[q] < 0) { labels[q] = next_label; stack.push_back(q); }
                }
            }
        }
        comp_areas.push_back(area);
        if (area > largest_area) { largest_area = area; largest = next_label; }
        ++next_label;
    }
    if (largest < 0) {
        std::fprintf(stderr, "clearroll-host warn: subject model mask empty after cleanup; falling back to centre ellipse\n");
        std::fflush(stderr);
        return ellipse();
    }
    const int64_t min_keep_area = std::max<int64_t>(
        kModelMinAreaPixels,
        int64_t(std::llround(double(largest_area) * kModelSecondaryComponentFraction)));
    for (size_t i = 0; i < n; ++i) {
        const int32_t lbl = labels[i];
        const bool keep = lbl >= 0 && (lbl == largest || comp_areas[size_t(lbl)] >= min_keep_area);
        mask[i] = keep ? 1 : 0;
    }

    // Fill holes that cannot reach the frame edge.
    std::vector<uint8_t> outside(n, 0);
    stack.clear();
    for (uint32_t x = 0; x < mw; ++x) {
        const uint32_t candidates[2] = {x, (mh - 1) * mw + x};
        for (uint32_t i : candidates)
            if (!mask[i] && !outside[i]) { outside[i] = 1; stack.push_back(i); }
    }
    for (uint32_t y = 0; y < mh; ++y) {
        const uint32_t candidates[2] = {y * mw, y * mw + (mw - 1)};
        for (uint32_t i : candidates)
            if (!mask[i] && !outside[i]) { outside[i] = 1; stack.push_back(i); }
    }
    const int neighbours[4][2] = {{-1, 0}, {1, 0}, {0, -1}, {0, 1}};
    while (!stack.empty()) {
        const uint32_t p = stack.back(); stack.pop_back();
        const uint32_t px = p % mw, py = p / mw;
        for (const auto& offset : neighbours) {
            const int qx = int(px) + offset[0], qy = int(py) + offset[1];
            if (qx < 0 || qy < 0 || qx >= int(mw) || qy >= int(mh)) continue;
            const uint32_t q = uint32_t(qy) * mw + uint32_t(qx);
            if (!mask[q] && !outside[q]) { outside[q] = 1; stack.push_back(q); }
        }
    }
    for (size_t i = 0; i < n; ++i) if (!mask[i] && !outside[i]) mask[i] = 1;

    int64_t area = 0;
    for (uint8_t v : mask) area += v;
    const double area_fraction = double(area) / double(n);
    if (area < kModelMinAreaPixels || area_fraction < kModelMinAreaFraction ||
        area_fraction > kModelMaxAreaFraction) {
        std::fprintf(stderr,
                     "clearroll-host warn: subject model mask area %.3f%% (%lld/%zu px) outside bounds; falling back to centre ellipse\n",
                     area_fraction * 100.0, static_cast<long long>(area), n);
        std::fflush(stderr);
        return ellipse();
    }

    std::vector<float> to_background(n, kDistanceInf), to_foreground(n, kDistanceInf);
    for (size_t i = 0; i < n; ++i) {
        // `to_foreground` is zero on the subject, so chamfer gives a subject
        // pixel its distance to the background; the reverse holds outside.
        if (mask[i]) to_foreground[i] = 0.0f;
        else to_background[i] = 0.0f;
    }
    chamfer(to_background, mw, mh);
    chamfer(to_foreground, mw, mh);
    SubjectMask result;
    result.w = mw;
    result.h = mh;
    result.sdf.resize(n);
    const double normalise = 1.0 / double(std::min(mw, mh));
    for (size_t i = 0; i < n; ++i) {
        const float d = mask[i] ? to_background[i] : -to_foreground[i];
        if (!std::isfinite(d)) return ellipse();
        result.sdf[i] = float(double(d) * normalise);
    }
    return result;
}

}  // namespace

float SubjectMask::sample(double nx, double ny) const noexcept {
    if (w == 0 || h == 0 || sdf.size() < size_t(w) * size_t(h)) return 0.0f;
    double px = nx * double(w) - 0.5;
    double py = ny * double(h) - 0.5;
    if (!std::isfinite(px)) px = 0.0;
    if (!std::isfinite(py)) py = 0.0;
    px = std::min(double(w - 1), std::max(0.0, px));
    py = std::min(double(h - 1), std::max(0.0, py));
    const uint32_t x0 = uint32_t(px);
    const uint32_t y0 = uint32_t(py);
    const uint32_t x1 = x0 + 1 < w ? x0 + 1 : x0;
    const uint32_t y1 = y0 + 1 < h ? y0 + 1 : y0;
    const double fx = px - double(x0);
    const double fy = py - double(y0);
    const double s00 = sdf[size_t(y0) * w + x0];
    const double s10 = sdf[size_t(y0) * w + x1];
    const double s01 = sdf[size_t(y1) * w + x0];
    const double s11 = sdf[size_t(y1) * w + x1];
    const double top = s00 + (s10 - s00) * fx;
    const double bottom = s01 + (s11 - s01) * fx;
    return float(top + (bottom - top) * fy);
}

SubjectMask build_subject_mask_uncached(const float* rgb, uint32_t w, uint32_t h,
                                        const SubjectSource* source, bool allow_source_matte,
                                        SubjectOutcome& call_obs, bool& cacheable) {
    cacheable = false;
    call_obs = SubjectOutcome{};
    call_obs.cache = "none";
    call_obs.model = "unknown";
    if (allow_source_matte && !rgb && source && source->rgb) {
        w = source->width;
        h = source->height;
    }
    if (w == 0 || h == 0) {
        call_obs.source = "failed";
        call_obs.reason = "unknown";
        subject_detail::record_observation(call_obs);
        return SubjectMask{};
    }
    const double scale = std::min(1.0, double(kWorkingLongEdge) / double(std::max(w, h)));
    const uint32_t mw = std::max(1u, uint32_t(std::lround(double(w) * scale)));
    const uint32_t mh = std::max(1u, uint32_t(std::lround(double(h) * scale)));
    const bool source_ready = source && source->rgb && source->width >= 8 && source->height >= 8;
    // Prefer the optional semantic model.  It is the difference between a
    // person and a tree trunk, and it keeps working when subject and
    // background share colours.  A missing runtime/model falls through to the
    // original colour matte.
    SubjectOutcome pending_model_obs;
    bool model_failed = false;
    {
        std::vector<float> probability;
        uint32_t pw = 0, ph = 0;
        std::string model_error;
        const float* model_rgb = source_ready ? source->rgb : rgb;
        const uint32_t model_w = source_ready ? source->width : w;
        const uint32_t model_h = source_ready ? source->height : h;
        static std::mutex log_mu;
        static std::string last_logged_error;
        SubjectOutcome model_obs;
        const uint64_t mark = subject_detail::staged_mark();
        bool predicted = false;
        if (model_rgb) {
            predicted = predict_subject_probability_with_outcome(
                model_rgb, model_w, model_h, probability, pw, ph, model_error,
                source_ready, model_obs);
        } else {
            model_obs.source = "failed";
            model_obs.cache = "none";
            model_obs.model = "unknown";
            model_obs.reason = "model_missing";
        }
        if (predicted) {
            {
                std::lock_guard<std::mutex> lock(log_mu);
                last_logged_error.clear();
            }
            bool ellipse_fallback = false;
            SubjectMask mask = mask_from_probability(probability, pw, ph, mw, mh, &ellipse_fallback);
            if (!ellipse_fallback) {
                call_obs = model_obs;
                call_obs.cache = model_obs.cache;
                call_obs.inferred = model_obs.inferred;
                cacheable = !model_obs.cpu_fallback;
                subject_detail::record_observation(call_obs);
                return mask;
            }
            // Post-neural centre ellipse: a successful Run happened, but the
            // degraded mask must never be stored in either cache.
            subject_detail::discard_staged_since(mark, "prediction");
            call_obs = model_obs;
            call_obs.source = "ellipse";
            call_obs.cache = model_obs.cache;
            call_obs.inferred = model_obs.inferred;
            call_obs.reason = "degenerate_mask";
            cacheable = false;
            subject_detail::record_observation(call_obs);
            return mask;
        }
        if (!model_error.empty()) {
            std::lock_guard<std::mutex> lock(log_mu);
            if (last_logged_error != model_error) {
                std::fprintf(stderr,
                             "clearroll-host warn: subject model unavailable: %s (falling back to colour matte)\n",
                             model_error.c_str());
                std::fflush(stderr);
                last_logged_error = model_error;
            }
        }
        pending_model_obs = model_obs;
        model_failed = true;
    }

    // PV1's pre-pass leaves the colour matte to its target-linear CPU
    // fallback. PV2 builds that matte from the stable source before grading.
    const bool encoded_source = !rgb && source_ready;
    if (encoded_source) {
        if (!allow_source_matte) {
            SubjectOutcome obs = model_failed ? pending_model_obs : SubjectOutcome{};
            if (obs.model.empty()) obs.model = "unknown";
            obs.source = "failed";
            obs.cache = "none";
            obs.inferred = false;
            obs.provider.clear();
            obs.device = -1;
            obs.cpu_fallback = false;
            if (obs.reason.empty() || obs.reason == "none") obs.reason = "unknown";
            call_obs = obs;
            cacheable = false;
            subject_detail::record_observation(call_obs);
            return SubjectMask{};
        }
        rgb = source->rgb;
    }
    auto colour_obs = [&]() -> SubjectOutcome {
        SubjectOutcome obs = model_failed ? pending_model_obs : SubjectOutcome{};
        if (obs.model.empty()) obs.model = "unknown";
        obs.source = "colour";
        obs.cache = "none";
        obs.inferred = false;
        obs.provider.clear();
        obs.device = -1;
        obs.cpu_fallback = false;
        if (obs.reason.empty() || obs.reason == "none") obs.reason = "unknown";
        return obs;
    };
    auto ellipse_return = [&]() -> SubjectMask {
        SubjectOutcome obs = model_failed ? pending_model_obs : SubjectOutcome{};
        if (obs.model.empty()) obs.model = "unknown";
        obs.source = "ellipse";
        obs.cache = "none";
        obs.inferred = false;
        obs.provider.clear();
        obs.device = -1;
        obs.cpu_fallback = false;
        if (obs.reason.empty() || obs.reason == "none") obs.reason = "degenerate_mask";
        call_obs = obs;
        cacheable = false;
        subject_detail::record_observation(call_obs);
        return ellipse_mask(mw, mh);
    };
    auto colour_return = [&](SubjectMask mask) -> SubjectMask {
        call_obs = colour_obs();
        cacheable = false;
        subject_detail::record_observation(call_obs);
        return mask;
    };
    if (rgb == nullptr || mw < 8 || mh < 8) return ellipse_return();

    const size_t n = size_t(mw) * size_t(mh);
    // Box downscale in linear light. Each working pixel is the mean of the
    // source rectangle it covers, with negative and non-finite samples
    // dropped: upstream conversions can leave those in a linear buffer and
    // they are not a colour.
    std::vector<float> small(n * 3);
    // Each output row reads a disjoint source band and writes its own pixels,
    // in the same order as the single-threaded loop.
    const unsigned threads = local_worker_count(mh, mw);
    auto fill_rows = [&](uint32_t y_begin, uint32_t y_end) {
    for (uint32_t y = y_begin; y < y_end; ++y) {
        const uint32_t y0 = uint32_t((uint64_t(y) * h) / mh);
        uint32_t y1 = uint32_t((uint64_t(y + 1) * h) / mh);
        if (y1 <= y0) y1 = std::min(h, y0 + 1);
        for (uint32_t x = 0; x < mw; ++x) {
            const uint32_t x0 = uint32_t((uint64_t(x) * w) / mw);
            uint32_t x1 = uint32_t((uint64_t(x + 1) * w) / mw);
            if (x1 <= x0) x1 = std::min(w, x0 + 1);
            double sum[3] = {0.0, 0.0, 0.0};
            for (uint32_t sy = y0; sy < y1; ++sy) {
                const float* row = rgb + (size_t(sy) * w + x0) * 3;
                for (uint32_t sx = x0; sx < x1; ++sx, row += 3) {
                    for (int c = 0; c < 3; ++c) {
                        const double v = double(row[c]);
                        if (std::isfinite(v) && v > 0.0) {
                            sum[c] += encoded_source
                                ? (v <= 0.04045 ? v / 12.92 : std::pow((v + 0.055) / 1.055, 2.4))
                                : std::min(v, 1.0e6);
                        }
                    }
                }
            }
            const double inv = 1.0 / double((x1 - x0) * (y1 - y0));
            float* dst = small.data() + (size_t(y) * mw + x) * 3;
            dst[0] = float(sum[0] * inv);
            dst[1] = float(sum[1] * inv);
            dst[2] = float(sum[2] * inv);
        }
    }
    };
    if (threads <= 1) fill_rows(0, mh);
    else {
        std::vector<std::thread> pool;
        const uint32_t step = (mh + threads - 1) / threads;
        for (unsigned t = 0; t < threads; ++t) {
            const uint32_t y0 = t * step, y1 = std::min(mh, y0 + step);
            if (y0 >= y1) break;
            pool.emplace_back(fill_rows, y0, y1);
        }
        for (std::thread& th : pool) th.join();
    }

    std::vector<Lab> lab(n);
    double sum_l = 0.0, sum_l2 = 0.0;
    for (size_t i = 0; i < n; ++i) {
        lab[i] = to_oklab(small[i * 3], small[i * 3 + 1], small[i * 3 + 2]);
        const double light = double(lab[i].L);
        sum_l += light;
        sum_l2 += light * light;
    }
    const double mean_l = sum_l / double(n);
    const double variance = sum_l2 / double(n) - mean_l * mean_l;
    // A flat frame has no subject to separate; an all-zero frame lands here
    // too, which is the intended fallback for a black preview.
    if (!(variance > 1.0e-8)) return ellipse_return();

    std::vector<uint32_t> border;
    const uint32_t band = std::max(1u, uint32_t(std::lround(kBorderBand * double(std::min(mw, mh)))));
    for (uint32_t y = 0; y < mh; ++y) {
        for (uint32_t x = 0; x < mw; ++x) {
            if (x < band || y < band || x + band >= mw || y + band >= mh)
                border.push_back(uint32_t(size_t(y) * mw + x));
        }
    }
    if (border.size() < 3) return ellipse_return();
    std::vector<Cluster> background;
    kmeans(lab, border, background);
    if (background.empty()) return ellipse_return();

    // Seed pixels: inside the centre ellipse and clearly unlike the border
    // colours. The 60th percentile keeps a busy border from supplying
    // foreground seeds while a plain frame still yields most of the ellipse.
    auto pick_foreground = [&](const std::vector<Cluster>& background_model,
                               std::vector<uint32_t>& seeds,
                               std::vector<Cluster>& foreground_model) {
        seeds.clear();
        std::vector<double> inside_distance;
        for (uint32_t y = 0; y < mh; ++y) {
            for (uint32_t x = 0; x < mw; ++x) {
                const double nx = (double(x) + 0.5) / double(mw);
                const double ny = (double(y) + 0.5) / double(mh);
                const double ex = (nx - 0.5) / kSeedHalfWidth;
                const double ey = (ny - 0.5) / kSeedHalfHeight;
                if (ex * ex + ey * ey > 1.0) continue;
                const size_t i = size_t(y) * mw + x;
                seeds.push_back(uint32_t(i));
                inside_distance.push_back(std::sqrt(nearest_distance2(lab[i], background_model)));
            }
        }
        if (seeds.size() < 3) return false;
        std::vector<double> sorted_distance(inside_distance);
        const size_t percentile = sorted_distance.size() * 3 / 5;
        std::nth_element(sorted_distance.begin(),
                         sorted_distance.begin() + std::ptrdiff_t(percentile),
                         sorted_distance.end());
        const double threshold = std::max(0.05, sorted_distance[percentile]);
        std::vector<uint32_t> chosen;
        for (size_t i = 0; i < seeds.size(); ++i)
            if (inside_distance[i] >= threshold) chosen.push_back(seeds[i]);
        if (chosen.size() < 3) return false;
        seeds.swap(chosen);
        kmeans(lab, seeds, foreground_model);
        return !foreground_model.empty();
    };

    std::vector<uint32_t> seeds;
    std::vector<Cluster> foreground;
    if (!pick_foreground(background, seeds, foreground)) return ellipse_return();

    // A border band also contains the subject when a portrait touches the
    // frame edge (shoulders at the bottom, a hand at the side). Keeping those
    // pixels in the background model calls the subject background exactly
    // where the centre prior is weakest, so once a foreground model exists,
    // re-learn the background from the ring pixels that are unlike it. Only
    // when most of the ring survives: a background that genuinely shares the
    // subject's colour must not be thrown away entirely.
    std::vector<uint32_t> clean_border;
    clean_border.reserve(border.size());
    for (uint32_t index : border) {
        if (std::sqrt(nearest_distance2(lab[index], foreground)) > kSubjectColourRadius)
            clean_border.push_back(index);
    }
    if (clean_border.size() != border.size() && clean_border.size() >= border.size() / 2 &&
        clean_border.size() >= 3) {
        std::vector<Cluster> refined_background;
        std::vector<uint32_t> refined_seeds;
        std::vector<Cluster> refined_foreground;
        kmeans(lab, clean_border, refined_background);
        if (!refined_background.empty() &&
            pick_foreground(refined_background, refined_seeds, refined_foreground)) {
            background = refined_background;
            foreground = refined_foreground;
        }
    }
    // Per-pixel soft score: colour evidence, a wide centre prior, and a light
    // border penalty. The penalty is what stops a background that shares the
    // subject's colour from winning the corners outright.
    const double min_side = double(std::min(mw, mh));
    std::vector<float> score(n);
    for (uint32_t y = 0; y < mh; ++y) {
        for (uint32_t x = 0; x < mw; ++x) {
            const size_t i = size_t(y) * mw + x;
            const double d_bg = std::sqrt(nearest_distance2(lab[i], background));
            const double d_fg = std::sqrt(nearest_distance2(lab[i], foreground));
            // Logistic between the two nearest-model distances, in Oklab units.
            double t = (d_fg - d_bg) / kColourSigma;
            t = std::min(60.0, std::max(-60.0, t));
            const double colour = 1.0 / (1.0 + std::exp(t));
            const double nx = (double(x) + 0.5) / double(mw);
            const double ny = (double(y) + 0.5) / double(mh);
            const double rx = (nx - 0.5) / kPriorHalfWidth;
            const double ry = (ny - 0.5) / kPriorHalfHeight;
            const double prior = clamp01(1.0 - kPriorSlope * std::sqrt(rx * rx + ry * ry));
            const double dx = std::min(nx, 1.0 - nx) * double(mw) / min_side;
            const double dy = std::min(ny, 1.0 - ny) * double(mh) / min_side;
            const double edge_distance = std::min(dx, dy);
            const double penalty =
                kBorderPenalty * clamp01((kBorderPenaltyBand - edge_distance) / kBorderPenaltyBand);
            score[i] = float(kColourWeight * colour + kPriorWeight * prior - penalty);
        }
    }

    // 3x3 box smooth, then threshold. The box keeps the score's scale, unlike
    // a Gaussian, so 0.5 stays the meaningful midpoint.
    std::vector<uint8_t> mask(n);
    for (uint32_t y = 0; y < mh; ++y) {
        for (uint32_t x = 0; x < mw; ++x) {
            double sum = 0.0;
            for (int dy = -1; dy <= 1; ++dy) {
                const uint32_t yy = uint32_t(std::min<int>(int(mh) - 1, std::max<int>(0, int(y) + dy)));
                for (int dx = -1; dx <= 1; ++dx) {
                    const uint32_t xx = uint32_t(std::min<int>(int(mw) - 1, std::max<int>(0, int(x) + dx)));
                    sum += double(score[size_t(yy) * mw + xx]);
                }
            }
            mask[size_t(y) * mw + x] = (sum / 9.0) >= 0.5 ? 1 : 0;
        }
    }

    std::vector<uint8_t> opened, tmp;
    morph3x3(mask, tmp, mw, mh, false);  // erode
    morph3x3(tmp, opened, mw, mh, true);  // dilate -> open
    morph3x3(opened, tmp, mw, mh, true);  // dilate
    morph3x3(tmp, mask, mw, mh, false);   // erode -> close

    // Keep the largest connected component and the one nearest the centre.
    std::vector<int32_t> labels(n, -1);
    std::vector<uint32_t> stack;
    int32_t largest = -1;
    int64_t largest_area = 0;
    int32_t next_label = 0;
    for (uint32_t start = 0; start < uint32_t(n); ++start) {
        if (!mask[start] || labels[start] >= 0) continue;
        int64_t area = 0;
        labels[start] = next_label;
        stack.push_back(start);
        while (!stack.empty()) {
            const uint32_t p = stack.back();
            stack.pop_back();
            ++area;
            const uint32_t px = p % mw;
            const uint32_t py = p / mw;
            for (int dy = -1; dy <= 1; ++dy) {
                for (int dx = -1; dx <= 1; ++dx) {
                    if (dx == 0 && dy == 0) continue;
                    const int qx = int(px) + dx;
                    const int qy = int(py) + dy;
                    if (qx < 0 || qy < 0 || qx >= int(mw) || qy >= int(mh)) continue;
                    const uint32_t q = uint32_t(qy) * mw + uint32_t(qx);
                    if (mask[q] && labels[q] < 0) {
                        labels[q] = next_label;
                        stack.push_back(q);
                    }
                }
            }
        }
        if (area > largest_area) {
            largest_area = area;
            largest = next_label;
        }
        ++next_label;
    }
    if (largest < 0) return ellipse_return();
    // The centre is not always on the subject (a face above the middle of a
    // tall frame, an off-centre subject), so use the foreground pixel nearest
    // the centre rather than the centre pixel itself.
    const double centre_x = double(mw) * 0.5;
    const double centre_y = double(mh) * 0.5;
    double best_centre_d2 = std::numeric_limits<double>::infinity();
    int32_t centre_label = -1;
    for (uint32_t y = 0; y < mh; ++y) {
        for (uint32_t x = 0; x < mw; ++x) {
            const size_t i = size_t(y) * mw + x;
            if (!mask[i]) continue;
            const double dx = (double(x) + 0.5) - centre_x;
            const double dy = (double(y) + 0.5) - centre_y;
            const double d2 = dx * dx + dy * dy;
            if (d2 < best_centre_d2) {
                best_centre_d2 = d2;
                centre_label = labels[i];
            }
        }
    }
    for (size_t i = 0; i < n; ++i) {
        const bool keep = labels[i] == largest || (centre_label >= 0 && labels[i] == centre_label);
        mask[i] = keep ? 1 : 0;
    }

    // Fill holes: background pixels that cannot reach the frame edge through
    // background are enclosed by the subject.
    std::vector<uint8_t> outside(n, 0);
    stack.clear();
    for (uint32_t x = 0; x < mw; ++x) {
        const uint32_t candidates[2] = {x, (mh - 1) * mw + x};
        for (uint32_t i : candidates) {
            if (!mask[i] && !outside[i]) {
                outside[i] = 1;
                stack.push_back(i);
            }
        }
    }
    for (uint32_t y = 0; y < mh; ++y) {
        const uint32_t candidates[2] = {y * mw, y * mw + (mw - 1)};
        for (uint32_t i : candidates) {
            if (!mask[i] && !outside[i]) {
                outside[i] = 1;
                stack.push_back(i);
            }
        }
    }
    const int kNeighbours[4][2] = {{-1, 0}, {1, 0}, {0, -1}, {0, 1}};
    while (!stack.empty()) {
        const uint32_t p = stack.back();
        stack.pop_back();
        const uint32_t px = p % mw;
        const uint32_t py = p / mw;
        for (const auto& offset : kNeighbours) {
            const int qx = int(px) + offset[0];
            const int qy = int(py) + offset[1];
            if (qx < 0 || qy < 0 || qx >= int(mw) || qy >= int(mh)) continue;
            const uint32_t q = uint32_t(qy) * mw + uint32_t(qx);
            if (!mask[q] && !outside[q]) {
                outside[q] = 1;
                stack.push_back(q);
            }
        }
    }
    for (size_t i = 0; i < n; ++i)
        if (!mask[i] && !outside[i]) mask[i] = 1;

    int64_t area = 0;
    for (uint8_t v : mask) area += v;
    if (area <= 0 || double(area) < kMinAreaFraction * double(n) ||
        double(area) > kMaxAreaFraction * double(n))
        return ellipse_return();

    // Signed distance from the final binary mask. Inside distances come from
    // the background pixels, outside distances from the foreground pixels;
    // the sign says which side of the matte a sample is on.
    std::vector<float> to_foreground(n, kDistanceInf), to_background(n, kDistanceInf);
    for (size_t i = 0; i < n; ++i) {
        if (mask[i]) to_foreground[i] = 0.0f;
        else to_background[i] = 0.0f;
    }
    chamfer(to_foreground, mw, mh);
    chamfer(to_background, mw, mh);
    SubjectMask result;
    result.w = mw;
    result.h = mh;
    result.sdf.resize(n);
    const double normalise = 1.0 / double(std::min(mw, mh));
    for (size_t i = 0; i < n; ++i) {
        // Positive inside: distance to the nearest background pixel. Negative
        // outside: distance to the nearest foreground pixel.
        const float d = mask[i] ? to_background[i] : -to_foreground[i];
        if (!std::isfinite(d)) return ellipse_return();
        result.sdf[i] = float(double(d) * normalise);
    }
    return colour_return(result);
}

namespace {
struct MaskCacheEntry {
    SubjectMask mask;
    SubjectOutcome origin;
    uint64_t generation = 0;
};
struct StagedMaskPayload {
    SubjectMask mask;
    SubjectOutcome origin;
};
std::mutex g_mask_cache_mutex;
std::unordered_map<std::string, MaskCacheEntry> g_mask_cache;
constexpr size_t kMaskCacheEntries = 6;
}  // namespace

SubjectMask subject_mask_from_probability(const std::vector<float>& probability,
                                          uint32_t pw, uint32_t ph,
                                          uint32_t mw, uint32_t mh) {
    bool ellipse_fallback = false;
    SubjectMask mask = mask_from_probability(probability, pw, ph, mw, mh, &ellipse_fallback);
    if (ellipse_fallback && subject_detail::trace().active) {
        SubjectOutcome obs;
        obs.source = "ellipse";
        obs.cache = "none";
        obs.model = "unknown";
        obs.reason = "degenerate_mask";
        obs.inferred = false;
        subject_detail::record_observation(obs);
    }
    return mask;
}

void clear_subject_mask_cache() {
    {
        std::lock_guard<std::mutex> lock(g_mask_cache_mutex);
        g_mask_cache.clear();
    }
    subject_detail::bump_generation();
}

SubjectMask build_subject_mask(const float* rgb, uint32_t w, uint32_t h,
                               const std::string& cache_key, const SubjectSource* source,
                               bool allow_source_matte) {
    subject_detail::LegacyBatch batch;
    if (cache_key.empty()) {
        SubjectOutcome obs;
        bool cacheable = false;
        SubjectMask mask = build_subject_mask_uncached(rgb, w, h, source, allow_source_matte,
                                                       obs, cacheable);
        subject_detail::finish_legacy(obs.source == "ai" && cacheable && !mask.sdf.empty());
        return mask;
    }
    const std::string key = allow_source_matte ? cache_key + "|source-matte" : cache_key;
    const uint64_t generation = subject_detail::current_generation();
    if (auto staged = subject_detail::find_staged("mask", key, generation)) {
        auto payload = std::static_pointer_cast<StagedMaskPayload>(staged);
        if (payload && !payload->origin.cpu_fallback && payload->origin.reason == "none") {
            SubjectOutcome obs = payload->origin;
            obs.cache = "mask";
            obs.inferred = false;
            subject_detail::record_observation(obs);
            subject_detail::finish_legacy(false);
            return payload->mask;
        }
    }
    {
        SubjectMask hit_mask;
        SubjectOutcome hit_origin;
        bool hit = false;
        {
            std::lock_guard<std::mutex> lock(g_mask_cache_mutex);
            const auto found = g_mask_cache.find(key);
            if (found != g_mask_cache.end()) {
                if (found->second.generation == generation &&
                    !found->second.origin.cpu_fallback &&
                    found->second.origin.reason == "none") {
                    hit_mask = found->second.mask;
                    hit_origin = found->second.origin;
                    hit = true;
                } else {
                    g_mask_cache.erase(found);
                }
            }
        }
        if (hit) {
            hit_origin.cache = "mask";
            hit_origin.inferred = false;
            subject_detail::record_observation(hit_origin);
            subject_detail::finish_legacy(false);
            return hit_mask;
        }
    }
    SubjectOutcome obs;
    bool cacheable = false;
    SubjectMask mask = build_subject_mask_uncached(rgb, w, h, source, allow_source_matte, obs,
                                                   cacheable);
    const bool cache_allowed = cacheable && obs.source == "ai" && !obs.cpu_fallback &&
                               !mask.sdf.empty();
    if (cache_allowed) {
        try {
            auto payload = std::make_shared<StagedMaskPayload>();
            payload->mask = mask;
            payload->origin = obs;
            const uint64_t gen = generation;
            subject_detail::stage_write(
                "mask", key, payload,
                [key, payload, gen]() {
                    if (subject_detail::current_generation() != gen) return;
                    std::lock_guard<std::mutex> lock(g_mask_cache_mutex);
                    if (g_mask_cache.size() >= kMaskCacheEntries) g_mask_cache.clear();
                    g_mask_cache[key] = MaskCacheEntry{payload->mask, payload->origin, gen};
                });
        } catch (const std::exception&) {
        }
    }
    subject_detail::finish_legacy(cache_allowed);
    return mask;
}

}  // namespace spkhost
