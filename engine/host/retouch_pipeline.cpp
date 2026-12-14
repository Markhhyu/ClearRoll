// retouch_pipeline.cpp -- non-destructive pre-film object removal pipeline.
#include "retouch_pipeline.hpp"
#include "cache_hash.hpp"

#include "ai/ai_runtime.hpp"
#include "ai/inpaint_fast_ort.hpp"
#include "ai/inpaint_worker_client.hpp"
#include "ai/ort_compat.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <limits>
#include <sstream>

namespace spkhost {
namespace {

constexpr float kKnee = 0.85f;
constexpr float kKneeScale = 1.0f - kKnee;  // 0.15f
constexpr char kCacheMagic[4] = {'C', 'R', 'R', 'P'};
constexpr uint32_t kCacheVersion = 1;
constexpr uint32_t kCacheVersionWithSource = 2;

using cache_hash::fnv1a_str;
using cache_hash::fnv1a_update;
using cache_hash::hex_u64;

inline float soft_compress(float x) {
    if (x <= 0.0f) return 0.0f;
    if (x <= kKnee) return x;
    const float d = x - kKnee;
    return kKnee + kKneeScale * (d / (d + kKneeScale));
}

inline float soft_expand(float y) {
    if (y <= 0.0f) return 0.0f;
    if (y <= kKnee) return y;
    const float clamped = std::min(y, 0.9995f);
    const float num = (clamped - kKnee) * kKneeScale;
    const float den = std::max(1e-4f, 1.0f - clamped);
    return kKnee + num / den;
}

inline float linear_to_srgb_scalar(float u) {
    const float c = soft_compress(u);
    return c <= 0.0031308f ? 12.92f * c : 1.055f * std::pow(c, 1.0f / 2.4f) - 0.055f;
}

inline float srgb_to_linear_scalar(float v) {
    const float c = std::clamp(v, 0.0f, 1.0f);
    const float lin = c <= 0.04045f ? c / 12.92f : std::pow((c + 0.055f) / 1.055f, 2.4f);
    return soft_expand(lin);
}

double dist_sq_point_to_segment(double px, double py, double ax, double ay, double bx, double by) {
    const double vx = bx - ax;
    const double vy = by - ay;
    const double wx = px - ax;
    const double wy = py - ay;
    const double vv = vx * vx + vy * vy;
    double t = vv > 1e-12 ? (wx * vx + wy * vy) / vv : 0.0;
    t = std::clamp(t, 0.0, 1.0);
    const double dx = px - (ax + t * vx);
    const double dy = py - (ay + t * vy);
    return dx * dx + dy * dy;
}

void box_blur_separable(const std::vector<float>& src, uint32_t w, uint32_t h, int radius, std::vector<float>& dst) {
    dst.resize(src.size());
    if (radius <= 0) {
        dst = src;
        return;
    }
    std::vector<float> tmp(src.size(), 0.0f);
    const float inv = 1.0f / float(2 * radius + 1);

    // Horizontal pass
    for (uint32_t y = 0; y < h; ++y) {
        const float* row = src.data() + size_t(y) * w;
        float* out = tmp.data() + size_t(y) * w;
        double acc = 0.0;
        for (int dx = -radius; dx <= radius; ++dx) {
            const int sx = std::clamp(dx, 0, int(w) - 1);
            acc += row[sx];
        }
        out[0] = float(acc) * inv;
        for (uint32_t x = 1; x < w; ++x) {
            const int rem = std::clamp(int(x) - radius - 1, 0, int(w) - 1);
            const int add = std::clamp(int(x) + radius, 0, int(w) - 1);
            acc += double(row[add]) - double(row[rem]);
            out[x] = float(acc) * inv;
        }
    }

    // Vertical pass
    for (uint32_t x = 0; x < w; ++x) {
        double acc = 0.0;
        for (int dy = -radius; dy <= radius; ++dy) {
            const int sy = std::clamp(dy, 0, int(h) - 1);
            acc += tmp[size_t(sy) * w + x];
        }
        dst[x] = std::clamp(float(acc) * inv, 0.0f, 1.0f);
        for (uint32_t y = 1; y < h; ++y) {
            const int rem = std::clamp(int(y) - radius - 1, 0, int(h) - 1);
            const int add = std::clamp(int(y) + radius, 0, int(h) - 1);
            acc += double(tmp[size_t(add) * w + x]) - double(tmp[size_t(rem) * w + x]);
            dst[size_t(y) * w + x] = std::clamp(float(acc) * inv, 0.0f, 1.0f);
        }
    }
}

void dilate_binary_mask(const std::vector<uint8_t>& src, uint32_t w, uint32_t h, int radius, std::vector<uint8_t>& dst) {
    if (radius <= 0) {
        dst = src;
        return;
    }
    // A window contains a painted pixel iff the last hit up to its right
    // edge has not left its left edge. Scan rows in memory order in both passes.
    std::vector<uint8_t> tmp(src.size(), 0);
    for (int y = 0; y < int(h); ++y) {
        int last = -radius - 1;
        for (int x = 0; x < int(w) + radius; ++x) {
            if (x < int(w) && src[size_t(y) * w + x]) last = x;
            if (x >= radius && last >= x - 2 * radius) tmp[size_t(y) * w + (x - radius)] = 255;
        }
    }
    dst.assign(src.size(), 0);
    std::vector<int> last(w, -radius - 1);
    for (int y = 0; y < int(h) + radius; ++y) {
        for (uint32_t x = 0; x < w; ++x) {
            if (y < int(h) && tmp[size_t(y) * w + x]) last[x] = y;
            if (y >= radius && last[x] >= y - 2 * radius) dst[size_t(y - radius) * w + x] = 255;
        }
    }
}

}  // namespace

void prophoto_linear_to_srgb(const float* linear_rgb, size_t pixel_count, float* srgb_out) {
    // ROMM/ProPhoto D50 -> Bradford D65 -> sRGB D65
    static constexpr double kM[9] = {
        2.03407576, -0.72733405, -0.30674175,
        -0.22881313, 1.23173007, -0.00291686,
        -0.00856977, -0.15328662, 1.16185641,
    };
    for (size_t i = 0; i < pixel_count; ++i) {
        const double r = linear_rgb[i * 3 + 0];
        const double g = linear_rgb[i * 3 + 1];
        const double b = linear_rgb[i * 3 + 2];
        const float sr = float(kM[0] * r + kM[1] * g + kM[2] * b);
        const float sg = float(kM[3] * r + kM[4] * g + kM[5] * b);
        const float sb = float(kM[6] * r + kM[7] * g + kM[8] * b);
        srgb_out[i * 3 + 0] = std::clamp(linear_to_srgb_scalar(sr), 0.0f, 1.0f);
        srgb_out[i * 3 + 1] = std::clamp(linear_to_srgb_scalar(sg), 0.0f, 1.0f);
        srgb_out[i * 3 + 2] = std::clamp(linear_to_srgb_scalar(sb), 0.0f, 1.0f);
    }
}

void srgb_to_prophoto_linear(const float* srgb_rgb, size_t pixel_count, float* linear_out) {
    static constexpr double kInv[9] = {
        0.52934593, 0.33007277, 0.14058129,
        0.09837427, 0.87346103, 0.02816463,
        0.01688318, 0.11767249, 0.86544430,
    };
    for (size_t i = 0; i < pixel_count; ++i) {
        const double r = srgb_to_linear_scalar(srgb_rgb[i * 3 + 0]);
        const double g = srgb_to_linear_scalar(srgb_rgb[i * 3 + 1]);
        const double b = srgb_to_linear_scalar(srgb_rgb[i * 3 + 2]);
        linear_out[i * 3 + 0] = std::max(0.0f, float(kInv[0] * r + kInv[1] * g + kInv[2] * b));
        linear_out[i * 3 + 1] = std::max(0.0f, float(kInv[3] * r + kInv[4] * g + kInv[5] * b));
        linear_out[i * 3 + 2] = std::max(0.0f, float(kInv[6] * r + kInv[7] * g + kInv[8] * b));
    }
}

bool parse_retouch_op(const spk::Json& obj, RetouchOp& out, std::string& error) {
    if (!obj.is_object()) {
        error = "retouch op must be an object";
        return false;
    }
    out = RetouchOp{};
    out.id = obj.at("id").is_string() ? obj.at("id").as_string() : std::string{};
    if (out.id.empty()) {
        error = "retouch op is missing id";
        return false;
    }
    if (obj.has("enabled")) {
        if (!obj.at("enabled").is_bool()) { error = "retouch op enabled must be boolean"; return false; }
        out.enabled = obj.at("enabled").as_bool(true);
    }
    if (obj.has("mode")) {
        if (!obj.at("mode").is_string()) { error = "retouch op mode must be a string"; return false; }
        const std::string mode = obj.at("mode").as_string();
        if (mode != "fast" && mode != "smart" && mode != "clone" && mode != "heal") {
            error = "retouch op mode must be 'fast', 'smart', 'clone', or 'heal'";
            return false;
        }
        out.mode = mode;
    }
    if (out.mode == "clone" || out.mode == "heal") {
        const auto& source = obj.at("source");
        if (!source.is_array() || source.items().size() != 2 ||
            !source.items()[0].is_number() || !source.items()[1].is_number()) {
            error = "sampled retouch requires a normalized source point";
            return false;
        }
        const double x = source.items()[0].as_double();
        const double y = source.items()[1].as_double();
        if (!(x >= 0.0 && x <= 1.0 && y >= 0.0 && y <= 1.0)) {
            error = "retouch source point is outside the frame";
            return false;
        }
        out.source.emplace(x, y);
    }
    if (obj.has("seed") && obj.at("seed").is_number()) {
        out.seed = uint32_t(std::max(0.0, obj.at("seed").as_double(0)));
    }
    if (obj.has("feather") && obj.at("feather").is_number()) {
        out.feather = std::clamp(obj.at("feather").as_double(0.25), 0.0, 1.0);
    }
    if (obj.has("protectSubject") && obj.at("protectSubject").is_bool()) {
        out.protect_subject = obj.at("protectSubject").as_bool(false);
    } else if (obj.has("protect_subject") && obj.at("protect_subject").is_bool()) {
        out.protect_subject = obj.at("protect_subject").as_bool(false);
    }

    const spk::Json& strokes = obj.at("strokes");
    if (!strokes.is_array() || strokes.items().empty()) {
        error = "retouch op requires at least one stroke";
        return false;
    }
    const size_t max_strokes = std::min<size_t>(strokes.items().size(), 128);
    out.strokes.reserve(max_strokes);
    for (size_t i = 0; i < max_strokes; ++i) {
        const spk::Json& st = strokes.items()[i];
        if (!st.is_object()) { error = "retouch stroke must be an object"; return false; }
        const spk::Json& pts = st.at("points");
        if (!pts.is_array() || pts.items().empty()) { error = "retouch stroke points must be non-empty"; return false; }
        RetouchStroke stroke;
        stroke.radius = std::clamp(st.at("radius").as_double(0.03), 0.002, 0.35);
        stroke.erase = st.at("erase").as_bool(false);
        const size_t max_pts = std::min<size_t>(pts.items().size(), 4096);
        stroke.points.reserve(max_pts);
        for (size_t p = 0; p < max_pts; ++p) {
            const spk::Json& pt = pts.items()[p];
            if (!pt.is_array() || pt.items().size() < 2) continue;
            const double x = std::clamp(pt.items()[0].as_double(0.0), 0.0, 1.0);
            const double y = std::clamp(pt.items()[1].as_double(0.0), 0.0, 1.0);
            stroke.points.emplace_back(x, y);
        }
        if (stroke.points.empty()) { error = "retouch stroke contains no valid points"; return false; }
        out.strokes.push_back(std::move(stroke));
    }
    return true;
}

bool parse_retouch_ops(const spk::Json& arr, std::vector<RetouchOp>& out, std::string& error) {
    out.clear();
    if (arr.is_null()) return true;
    if (!arr.is_array()) {
        error = "retouch ops must be an array";
        return false;
    }
    const size_t count = std::min<size_t>(arr.items().size(), 64);
    out.reserve(count);
    for (size_t i = 0; i < count; ++i) {
        RetouchOp op;
        if (!parse_retouch_op(arr.items()[i], op, error)) return false;
        out.push_back(std::move(op));
    }
    return true;
}

std::string retouch_op_cache_key(const std::string& source_key,
                                 uint64_t source_revision,
                                 uint32_t src_w,
                                 uint32_t src_h,
                                 const std::string& prev_chain_hash,
                                 const RetouchOp& op,
                                 const std::string& model_identity) {
    uint64_t h1 = 14695981039346656037ull;
    fnv1a_str(h1, source_key);
    fnv1a_update(h1, &source_revision, sizeof(source_revision));
    fnv1a_update(h1, &src_w, sizeof(src_w));
    fnv1a_update(h1, &src_h, sizeof(src_h));
    fnv1a_str(h1, prev_chain_hash);
    fnv1a_str(h1, op.mode);
    if (op.source) {
        fnv1a_update(h1, &op.source->first, sizeof(op.source->first));
        fnv1a_update(h1, &op.source->second, sizeof(op.source->second));
    }
    fnv1a_update(h1, &op.seed, sizeof(op.seed));
    fnv1a_update(h1, &op.feather, sizeof(op.feather));
    const uint8_t prot = op.protect_subject ? 1 : 0;
    fnv1a_update(h1, &prot, 1);
    fnv1a_str(h1, model_identity);
    for (const auto& s : op.strokes) {
        fnv1a_update(h1, &s.radius, sizeof(s.radius));
        const uint8_t er = s.erase ? 1 : 0;
        fnv1a_update(h1, &er, 1);
        const uint32_t n = uint32_t(s.points.size());
        fnv1a_update(h1, &n, sizeof(n));
        for (const auto& pt : s.points) {
            fnv1a_update(h1, &pt.first, sizeof(pt.first));
            fnv1a_update(h1, &pt.second, sizeof(pt.second));
        }
    }
    uint64_t h2 = h1 ^ 0x9e3779b97f4a7c15ull;
    fnv1a_str(h2, op.id);
    fnv1a_update(h2, &h1, sizeof(h1));
    return hex_u64(h1) + hex_u64(h2);
}

bool compute_retouch_roi(const RetouchOp& op,
                         uint32_t src_w,
                         uint32_t src_h,
                         uint32_t& rx,
                         uint32_t& ry,
                         uint32_t& rw,
                         uint32_t& rh,
                         std::vector<uint8_t>& hard_mask,
                         std::vector<float>& soft_alpha,
                         std::string& error,
                         const std::atomic<bool>* cancel_flag) {
    if (src_w == 0 || src_h == 0) {
        error = "retouch: empty source frame";
        return false;
    }
    if (op.strokes.empty()) {
        error = "retouch: no strokes supplied";
        return false;
    }

    const double base_dim = double(std::min(src_w, src_h));
    double min_x = double(src_w), min_y = double(src_h);
    double max_x = 0.0, max_y = 0.0;
    bool has_positive = false;
    double avg_radius_px = 0.0;
    size_t pos_count = 0;

    for (const auto& s : op.strokes) {
        if (s.erase || s.points.empty()) continue;
        has_positive = true;
        const double rpx = std::max(2.0, s.radius * base_dim);
        avg_radius_px += rpx;
        ++pos_count;
        for (const auto& pt : s.points) {
            const double px = pt.first * double(src_w);
            const double py = pt.second * double(src_h);
            min_x = std::min(min_x, px - rpx);
            min_y = std::min(min_y, py - rpx);
            max_x = std::max(max_x, px + rpx);
            max_y = std::max(max_y, py + rpx);
        }
    }
    if (!has_positive) {
        error = "retouch: mask has no positive paint strokes";
        return false;
    }
    avg_radius_px /= double(std::max<size_t>(1, pos_count));
    const int feather_px = std::clamp<int>(int(std::round(op.feather * avg_radius_px * 0.65)), 2, 48);

    const double mask_x0 = std::floor(std::max(0.0, min_x - double(feather_px + 4)));
    const double mask_y0 = std::floor(std::max(0.0, min_y - double(feather_px + 4)));
    const double mask_x1 = std::ceil(std::min(double(src_w), max_x + double(feather_px + 4)));
    const double mask_y1 = std::ceil(std::min(double(src_h), max_y + double(feather_px + 4)));
    const double bw = std::max(1.0, mask_x1 - mask_x0);
    const double bh = std::max(1.0, mask_y1 - mask_y0);

    if (op.source) {
        rx = uint32_t(mask_x0);
        ry = uint32_t(mask_y0);
        rw = uint32_t(bw);
        rh = uint32_t(bh);
    } else {
        // Context padding around the stroke bbox (Crop-and-Stitch context window).
        const double target_side = std::max({512.0, bw * 2.2, bh * 2.2});
        const double cx = 0.5 * (mask_x0 + mask_x1);
        const double cy = 0.5 * (mask_y0 + mask_y1);
        rw = std::min<uint32_t>(src_w, uint32_t(std::ceil(std::max(target_side, bw + 128.0))));
        rh = std::min<uint32_t>(src_h, uint32_t(std::ceil(std::max(target_side, bh + 128.0))));

        const int x0 = int(std::round(cx - 0.5 * double(rw)));
        const int y0 = int(std::round(cy - 0.5 * double(rh)));
        rx = uint32_t(std::clamp(x0, 0, int(src_w) - int(rw)));
        ry = uint32_t(std::clamp(y0, 0, int(src_h) - int(rh)));
    }

    const size_t pixels = size_t(rw) * size_t(rh);
    std::vector<uint8_t> binary(pixels, 0);
    for (const auto& s : op.strokes) {
        if (s.points.empty()) continue;
        const double rpx = std::max(2.0, s.radius * base_dim);
        const double r2 = rpx * rpx;
        const uint8_t fill = s.erase ? 0 : 255;
        // A stroke is the union of its round-ended segments. Visit only
        // each segment's footprint and preserve the order of paint/erase.
        double ax = s.points.front().first * double(src_w);
        double ay = s.points.front().second * double(src_h);
        for (size_t i = s.points.size() == 1 ? 0 : 1; i < s.points.size(); ++i) {
            if (cancel_flag && cancel_flag->load(std::memory_order_relaxed)) {
                error = "retouch: mask replay cancelled";
                return false;
            }
            const double bx = s.points[i].first * double(src_w);
            const double by = s.points[i].second * double(src_h);
            const int left = std::max(0, int(std::floor(std::min(ax, bx) - rx - rpx)));
            const int top = std::max(0, int(std::floor(std::min(ay, by) - ry - rpx)));
            const int right = std::min(int(rw), int(std::ceil(std::max(ax, bx) - rx + rpx)));
            const int bottom = std::min(int(rh), int(std::ceil(std::max(ay, by) - ry + rpx)));
            for (int y = top; y < bottom; ++y) {
                auto* row = binary.data() + size_t(y) * rw;
                for (int x = left; x < right; ++x) {
                    if (row[x] != fill &&
                        dist_sq_point_to_segment(x + 0.5 + rx, y + 0.5 + ry, ax, ay, bx, by) <= r2)
                        row[x] = fill;
                }
            }
            ax = bx;
            ay = by;
        }
    }

    size_t covered = 0;
    for (uint8_t v : binary) {
        if (v) ++covered;
    }
    if (covered == 0) {
        error = "retouch: brush mask is empty after applying erase strokes";
        return false;
    }

    // Dilate hard_mask slightly for model coverage so feathered rim stays artifact-free.
    const int model_dilate = std::clamp(feather_px / 2, 2, 12);
    dilate_binary_mask(binary, rw, rh, model_dilate, hard_mask);

    // Strictly limit soft_alpha to the dilated halo (strictly 0.0f outside!).
    std::vector<uint8_t> alpha_domain;
    dilate_binary_mask(binary, rw, rh, feather_px, alpha_domain);
    std::vector<float> raw_alpha(pixels, 0.0f);
    for (size_t i = 0; i < pixels; ++i) {
        raw_alpha[i] = alpha_domain[i] ? 1.0f : 0.0f;
    }
    box_blur_separable(raw_alpha, rw, rh, feather_px, soft_alpha);
    for (size_t i = 0; i < pixels; ++i) {
        if (binary[i]) {
            soft_alpha[i] = 1.0f;
        } else if (!alpha_domain[i]) {
            soft_alpha[i] = 0.0f;
        }
    }
    return true;
}

bool RetouchDiskCache::load(const std::string& key, spk::view::RetouchPatch& out) const {
    uint32_t sw = 0, sh = 0;
    return load_with_source(key, out, sw, sh);
}

bool RetouchDiskCache::peek_source_dims(const std::string& key, uint32_t& src_w, uint32_t& src_h) const {
    src_w = src_h = 0;
    if (root_dir_.empty() || key.empty()) return false;
    namespace fs = std::filesystem;
    const fs::path file = ai::detail::utf8_fs(root_dir_) / (key + ".crrp");
    std::ifstream in(file, std::ios::binary);
    if (!in) return false;
    struct HeaderV1 {
        char magic[4];
        uint32_t version;
        uint32_t x, y, w, h;
    } hdr{};
    if (!in.read(reinterpret_cast<char*>(&hdr), sizeof(hdr))) return false;
    if (std::memcmp(hdr.magic, kCacheMagic, 4) != 0) return false;
    if (hdr.version == kCacheVersionWithSource) {
        uint32_t dims[2]{};
        if (!in.read(reinterpret_cast<char*>(dims), sizeof(dims))) return false;
        src_w = dims[0];
        src_h = dims[1];
        return true;
    }
    return hdr.version == kCacheVersion;
}

bool RetouchDiskCache::load_with_source(const std::string& key, spk::view::RetouchPatch& out,
                                        uint32_t& src_w, uint32_t& src_h) const {
    src_w = src_h = 0;
    if (root_dir_.empty() || key.empty()) return false;
    namespace fs = std::filesystem;
    const fs::path file = ai::detail::utf8_fs(root_dir_) / (key + ".crrp");
    std::ifstream in(file, std::ios::binary);
    if (!in) return false;
    struct Header {
        char magic[4];
        uint32_t version;
        uint32_t x, y, w, h;
    } hdr{};
    if (!in.read(reinterpret_cast<char*>(&hdr), sizeof(hdr))) return false;
    if (std::memcmp(hdr.magic, kCacheMagic, 4) != 0 ||
        (hdr.version != kCacheVersion && hdr.version != kCacheVersionWithSource)) {
        return false;
    }
    if (hdr.version == kCacheVersionWithSource) {
        uint32_t dims[2]{};
        if (!in.read(reinterpret_cast<char*>(dims), sizeof(dims))) return false;
        src_w = dims[0];
        src_h = dims[1];
    }
    if (hdr.w == 0 || hdr.h == 0 || uint64_t(hdr.w) * hdr.h > 256u * 1024u * 1024u / (4u * sizeof(float))) {
        return false;
    }
    if (hdr.version == kCacheVersionWithSource &&
        (uint64_t(hdr.x) + hdr.w > src_w || uint64_t(hdr.y) + hdr.h > src_h)) return false;
    const size_t count = size_t(hdr.w) * size_t(hdr.h) * 4u;
    out.x = hdr.x;
    out.y = hdr.y;
    out.w = hdr.w;
    out.h = hdr.h;
    out.rgba.resize(count);
    if (!in.read(reinterpret_cast<char*>(out.rgba.data()), std::streamsize(count * sizeof(float)))) {
        out = spk::view::RetouchPatch{};
        src_w = src_h = 0;
        return false;
    }
    // Eviction uses mtime. Only successful payload reads count as use, not header probes.
    in.close();
    std::error_code ec;
    fs::last_write_time(file, fs::file_time_type::clock::now(), ec);
    return true;
}

bool RetouchDiskCache::store(const std::string& key, const spk::view::RetouchPatch& patch) const {
    return store_with_source(key, patch, 0, 0);
}

bool RetouchDiskCache::store_with_source(const std::string& key, const spk::view::RetouchPatch& patch,
                                         uint32_t src_w, uint32_t src_h) const {
    if (root_dir_.empty() || key.empty() || patch.w == 0 || patch.h == 0) return false;
    if (patch.rgba.size() != size_t(patch.w) * size_t(patch.h) * 4u) return false;
    namespace fs = std::filesystem;
    std::error_code ec;
    const fs::path root = ai::detail::utf8_fs(root_dir_);
    fs::create_directories(root, ec);
    if (ec) return false;

    const fs::path tmp = root / (key + ".tmp");
    const fs::path dst = root / (key + ".crrp");
    {
        std::ofstream out(tmp, std::ios::binary | std::ios::trunc);
        if (!out) return false;
        if (src_w > 0 && src_h > 0) {
            struct HeaderV2 {
                char magic[4];
                uint32_t version;
                uint32_t x, y, w, h;
                uint32_t src_w, src_h;
            } hdr{{'C', 'R', 'R', 'P'}, kCacheVersionWithSource, patch.x, patch.y, patch.w, patch.h, src_w, src_h};
            out.write(reinterpret_cast<const char*>(&hdr), sizeof(hdr));
        } else {
            struct Header {
                char magic[4];
                uint32_t version;
                uint32_t x, y, w, h;
            } hdr{{'C', 'R', 'R', 'P'}, kCacheVersion, patch.x, patch.y, patch.w, patch.h};
            out.write(reinterpret_cast<const char*>(&hdr), sizeof(hdr));
        }
        out.write(reinterpret_cast<const char*>(patch.rgba.data()),
                  std::streamsize(patch.rgba.size() * sizeof(float)));
        out.flush();
        if (!out) {
            fs::remove(tmp, ec);
            return false;
        }
    }
    fs::rename(tmp, dst, ec);
    if (ec) {
        fs::remove(dst, ec);
        ec.clear();
        fs::rename(tmp, dst, ec);
    }
    if (ec) {
        fs::remove(tmp, ec);
        return false;
    }
    prune_if_needed(key + ".crrp");
    return true;
}

void RetouchDiskCache::prune_if_needed(const std::string& keep_filename) const {
    if (root_dir_.empty()) return;
    uint64_t limit = max_bytes_;
    if (const char* env = std::getenv("CLEARROLL_RETOUCH_CACHE_MAX_MB"); env && *env) {
        char* end = nullptr;
        const unsigned long long mb = std::strtoull(env, &end, 10);
        if (end != env && mb >= 16ull && mb <= 65536ull) {
            limit = mb << 20;
        }
    }
    if (limit == 0) return;

    namespace fs = std::filesystem;
    std::error_code ec;
    const fs::path root = ai::detail::utf8_fs(root_dir_);
    if (!fs::is_directory(root, ec)) return;

    struct Entry {
        fs::path path;
        uint64_t size = 0;
        fs::file_time_type mtime{};
    };
    std::vector<Entry> entries;
    uint64_t total_bytes = 0;
    const auto now = fs::file_time_type::clock::now();
    for (const auto& de : fs::directory_iterator(root, ec)) {
        if (ec) break;
        std::error_code sec;
        if (!de.is_regular_file(sec) || sec) continue;
        const fs::path p = de.path();
        const std::string ext = p.extension().string();
        if (ext == ".tmp") {
            const auto mt = de.last_write_time(sec);
            if (!sec && (now - mt) > std::chrono::minutes(10)) {
                fs::remove(p, sec);
            }
            continue;
        }
        if (ext != ".crrp") continue;
        const uint64_t sz = de.file_size(sec);
        if (sec) continue;
        const auto mt = de.last_write_time(sec);
        total_bytes += sz;
        entries.push_back(Entry{p, sz, sec ? fs::file_time_type{} : mt});
    }
    if (total_bytes <= limit) return;
    std::sort(entries.begin(), entries.end(), [](const Entry& a, const Entry& b) {
        return a.mtime < b.mtime;
    });
    for (const auto& e : entries) {
        if (total_bytes <= limit) break;
        if (!keep_filename.empty() && e.path.filename().string() == keep_filename) continue;
        std::error_code rec;
        if (fs::remove(e.path, rec) && !rec) {
            total_bytes = total_bytes > e.size ? total_bytes - e.size : 0;
        }
    }
}

bool resample_retouch_patch(const spk::view::RetouchPatch& src_patch,
                            uint32_t cached_src_w,
                            uint32_t cached_src_h,
                            uint32_t target_src_w,
                            uint32_t target_src_h,
                            spk::view::RetouchPatch& dst_patch) {
    if (src_patch.w == 0 || src_patch.h == 0 || cached_src_w == 0 || cached_src_h == 0 ||
        target_src_w == 0 || target_src_h == 0 ||
        cached_src_w < target_src_w || cached_src_h < target_src_h) {
        return false;
    }
    if (src_patch.rgba.size() != size_t(src_patch.w) * size_t(src_patch.h) * 4u) return false;

    const double sx = double(target_src_w) / double(cached_src_w);
    const double sy = double(target_src_h) / double(cached_src_h);
    const uint32_t dx0 = std::min<uint32_t>(target_src_w - 1, uint32_t(std::floor(double(src_patch.x) * sx)));
    const uint32_t dy0 = std::min<uint32_t>(target_src_h - 1, uint32_t(std::floor(double(src_patch.y) * sy)));
    const uint32_t dx1 = std::min<uint32_t>(
        target_src_w, std::max<uint32_t>(dx0 + 1, uint32_t(std::ceil(double(src_patch.x + src_patch.w) * sx))));
    const uint32_t dy1 = std::min<uint32_t>(
        target_src_h, std::max<uint32_t>(dy0 + 1, uint32_t(std::ceil(double(src_patch.y + src_patch.h) * sy))));
    const uint32_t dw = dx1 - dx0;
    const uint32_t dh = dy1 - dy0;
    if (dw == 0 || dh == 0) return false;

    dst_patch.x = dx0;
    dst_patch.y = dy0;
    dst_patch.w = dw;
    dst_patch.h = dh;
    dst_patch.rgba.assign(size_t(dw) * size_t(dh) * 4u, 0.0f);

    const uint32_t hw = src_patch.w;
    const uint32_t hh = src_patch.h;
    for (uint32_t oy = 0; oy < dh; ++oy) {
        const double ny = (double(dy0 + oy) + 0.5) / double(target_src_h);
        const double fy = ny * double(cached_src_h) - 0.5 - double(src_patch.y);
        if (fy < -0.5 || fy > double(hh) - 0.5) continue;
        const double cfy = std::clamp(fy, 0.0, double(hh - 1));
        const uint32_t y0 = uint32_t(std::floor(cfy));
        const uint32_t y1 = std::min<uint32_t>(hh - 1, y0 + 1);
        const float ty = float(cfy - double(y0));
        for (uint32_t ox = 0; ox < dw; ++ox) {
            const double nx = (double(dx0 + ox) + 0.5) / double(target_src_w);
            const double fx = nx * double(cached_src_w) - 0.5 - double(src_patch.x);
            if (fx < -0.5 || fx > double(hw) - 0.5) continue;
            const double cfx = std::clamp(fx, 0.0, double(hw - 1));
            const uint32_t x0 = uint32_t(std::floor(cfx));
            const uint32_t x1 = std::min<uint32_t>(hw - 1, x0 + 1);
            const float tx = float(cfx - double(x0));

            const float* p00 = &src_patch.rgba[(size_t(y0) * hw + x0) * 4u];
            const float* p10 = &src_patch.rgba[(size_t(y0) * hw + x1) * 4u];
            const float* p01 = &src_patch.rgba[(size_t(y1) * hw + x0) * 4u];
            const float* p11 = &src_patch.rgba[(size_t(y1) * hw + x1) * 4u];
            float* dst = &dst_patch.rgba[(size_t(oy) * dw + ox) * 4u];
            for (int c = 0; c < 4; ++c) {
                const float top = p00[c] * (1.0f - tx) + p10[c] * tx;
                const float bot = p01[c] * (1.0f - tx) + p11[c] * tx;
                dst[c] = top * (1.0f - ty) + bot * ty;
            }
            dst[3] = std::clamp(dst[3], 0.0f, 1.0f);
            if ((ox == 0 || ox + 1 == dw || oy == 0 || oy + 1 == dh) && dst[3] < 1e-4f) {
                dst[3] = 0.0f;
            }
        }
    }
    return true;
}

namespace {

struct PoissonGrid {
    uint32_t w, h;
    std::vector<uint8_t> unknown;
    std::vector<float> correction;
};

PoissonGrid coarsen_poisson_grid(const PoissonGrid& fine) {
    const uint32_t w = (fine.w + 1) / 2, h = (fine.h + 1) / 2;
    const size_t pixels = size_t(w) * h;
    PoissonGrid coarse{w, h, std::vector<uint8_t>(pixels), std::vector<float>(pixels * 3u)};
    for (uint32_t y = 0; y < h; ++y) {
        for (uint32_t x = 0; x < w; ++x) {
            const size_t i = size_t(y) * w + x;
            int count = 0;
            for (uint32_t py = 2 * y; py < std::min(2 * y + 2, fine.h); ++py) {
                for (uint32_t px = 2 * x; px < std::min(2 * x + 2, fine.w); ++px) {
                    const size_t p = size_t(py) * fine.w + px;
                    if (fine.unknown[p]) continue;
                    ++count;
                    for (size_t c = 0; c < 3; ++c) coarse.correction[i * 3u + c] += fine.correction[p * 3u + c];
                }
            }
            coarse.unknown[i] = count == 0;
            if (count > 1) {
                for (size_t c = 0; c < 3; ++c) coarse.correction[i * 3u + c] /= float(count);
            }
        }
    }
    return coarse;
}

void seed_poisson_grid(PoissonGrid& fine, const PoissonGrid& coarse) {
    for (uint32_t y = 1; y + 1 < fine.h; ++y) {
        const float sy = std::clamp(float(y) * 0.5f - 0.25f, 0.0f, float(coarse.h - 1));
        const auto y0 = uint32_t(sy), y1 = std::min(y0 + 1, coarse.h - 1);
        for (uint32_t x = 1; x + 1 < fine.w; ++x) {
            const size_t i = size_t(y) * fine.w + x;
            if (!fine.unknown[i]) continue;
            const float sx = std::clamp(float(x) * 0.5f - 0.25f, 0.0f, float(coarse.w - 1));
            const auto x0 = uint32_t(sx), x1 = std::min(x0 + 1, coarse.w - 1);
            for (size_t c = 0; c < 3; ++c) {
                const auto at = [&](uint32_t px, uint32_t py) {
                    return coarse.correction[(size_t(py) * coarse.w + px) * 3u + c];
                };
                const float top = std::lerp(at(x0, y0), at(x1, y0), sx - float(x0));
                const float bottom = std::lerp(at(x0, y1), at(x1, y1), sx - float(x0));
                fine.correction[i * 3u + c] = std::lerp(top, bottom, sy - float(y0));
            }
        }
    }
}

bool relax_poisson_grid(PoissonGrid& grid, const std::atomic<bool>* cancel_flag) {
    const size_t stride = size_t(grid.w) * 3u;
    auto& values = grid.correction;
    for (int sweep = 0; sweep < 64; ++sweep) {
        if (cancel_flag && cancel_flag->load(std::memory_order_relaxed)) return false;
        float max_update = 0.0f;
        for (uint32_t parity = 0; parity < 2; ++parity) {
            for (uint32_t y = 1; y + 1 < grid.h; ++y) {
                for (uint32_t x = 1 + ((y + 1 + parity) & 1u); x + 1 < grid.w; x += 2) {
                    const size_t i = size_t(y) * grid.w + x;
                    if (!grid.unknown[i]) continue;
                    for (size_t c = 0; c < 3; ++c) {
                        const size_t n = i * 3u + c;
                        const float mean = 0.25f * (values[n - stride] + values[n + stride] +
                                                    values[n - 3u] + values[n + 3u]);
                        const float delta = 1.5f * (mean - values[n]);
                        values[n] += delta;
                        max_update = std::max(max_update, std::abs(delta));
                    }
                }
            }
        }
        if (max_update <= 1e-6f) break;
    }
    return true;
}

bool poisson_heal(spk::view::RetouchPatch& patch, std::vector<float> target,
                  const std::atomic<bool>* cancel_flag, std::string& error) {
    // The unknown is target minus donor. It is harmonic inside the brush, with
    // the measured target minus donor as its Dirichlet boundary. Adding the
    // solution to the donor keeps donor gradients and matches destination tone.
    const uint32_t w = patch.w, h = patch.h;
    PoissonGrid fine{w, h, std::vector<uint8_t>(size_t(w) * h), std::move(target)};
    for (uint32_t y = 0; y < h; ++y) {
        for (uint32_t x = 0; x < w; ++x) {
            const size_t i = size_t(y) * w + x;
            const bool interior = x > 0 && y > 0 && x + 1 < w && y + 1 < h && patch.rgba[i * 4u + 3u] > 0.0f;
            fine.unknown[i] = interior;
            if (!interior) patch.rgba[i * 4u + 3u] = 0.0f;
            for (size_t c = 0; c < 3; ++c) {
                fine.correction[i * 3u + c] = interior ? 0.0f : fine.correction[i * 3u + c] - patch.rgba[i * 4u + c];
            }
        }
    }

    // Coarse levels seed the long-wavelength correction before fine relaxation.
    std::vector<PoissonGrid> levels;
    levels.push_back(std::move(fine));
    while (std::min(levels.back().w, levels.back().h) > 12) {
        levels.push_back(coarsen_poisson_grid(levels.back()));
    }
    for (size_t level = levels.size(); level-- > 0;) {
        if (level + 1 < levels.size()) seed_poisson_grid(levels[level], levels[level + 1]);
        if (!relax_poisson_grid(levels[level], cancel_flag)) {
            error = "retouch: healing cancelled";
            return false;
        }
    }
    const auto& solved = levels.front();
    for (size_t i = 0; i < solved.unknown.size(); ++i) {
        if (!solved.unknown[i]) continue;
        for (size_t c = 0; c < 3; ++c) patch.rgba[i * 4u + c] += solved.correction[i * 3u + c];
    }
    return true;
}

bool evaluate_sampled_patch(const RetouchOp& op,
                            uint32_t src_w, uint32_t src_h,
                            uint32_t rx, uint32_t ry, uint32_t rw, uint32_t rh,
                            const std::vector<float>& alpha, const RetouchRoiReader& read_roi,
                            spk::view::RetouchPatch& patch, std::string& error,
                            const std::atomic<bool>* cancel_flag) {
    const auto first = std::find_if(op.strokes.begin(), op.strokes.end(),
                                    [](const auto& stroke) { return !stroke.erase && !stroke.points.empty(); });
    if (!op.source || first == op.strokes.end()) {
        error = "sampled retouch requires a source point and a paint stroke";
        return false;
    }
    const auto pixel = [](double normalized, uint32_t length) {
        return std::min(int(normalized * length), int(length) - 1);
    };
    const auto [tx, ty] = first->points.front();
    const int dx = pixel(op.source->first, src_w) - pixel(tx, src_w);
    const int dy = pixel(op.source->second, src_h) - pixel(ty, src_h);

    // Clip the destination rather than replicating missing donor pixels at image edges.
    const int x0 = std::max(int(rx), -dx);
    const int y0 = std::max(int(ry), -dy);
    const int x1 = std::min(int(rx + rw), int(src_w) - dx);
    const int y1 = std::min(int(ry + rh), int(src_h) - dy);
    if (x0 >= x1 || y0 >= y1) {
        error = "retouch source and brush do not overlap";
        return false;
    }
    const uint32_t w = uint32_t(x1 - x0), h = uint32_t(y1 - y0);
    const size_t pixels = size_t(w) * h;
    std::vector<float> donor;
    if (!read_roi || !read_roi(uint32_t(x0 + dx), uint32_t(y0 + dy), w, h, donor, error)) return false;
    if (donor.size() != pixels * 3u) {
        error = "retouch: donor ROI pixel count mismatch";
        return false;
    }

    patch.x = uint32_t(x0);
    patch.y = uint32_t(y0);
    patch.w = w;
    patch.h = h;
    patch.rgba.resize(pixels * 4u);
    for (uint32_t y = 0; y < h; ++y) {
        const size_t mask_row = (size_t(y) + patch.y - ry) * rw + patch.x - rx;
        for (uint32_t x = 0; x < w; ++x) {
            const size_t i = size_t(y) * w + x;
            std::copy_n(&donor[i * 3u], 3, &patch.rgba[i * 4u]);
            patch.rgba[i * 4u + 3u] = alpha[mask_row + x];
        }
    }
    if (op.mode == "heal") {
        std::vector<float> target;
        if (!read_roi(patch.x, patch.y, w, h, target, error)) return false;
        if (target.size() != pixels * 3u) {
            error = "retouch: target ROI pixel count mismatch";
            return false;
        }
        return poisson_heal(patch, std::move(target), cancel_flag, error);
    }
    return true;
}

} // namespace

bool evaluate_retouch_op(const RetouchOp& op,
                         const std::string& source_key,
                         uint64_t source_revision,
                         uint32_t src_w,
                         uint32_t src_h,
                         const std::string& prev_chain_hash,
                         const std::string& model_identity,
                         const RetouchDiskCache* cache,
                         const RetouchRoiReader& read_roi,
                         const RetouchInpainter& inpainter,
                         const RetouchSubjectReader& subject_reader,
                         RetouchEvalOutcome& out,
                         std::string& error,
                         const std::atomic<bool>* cancel_flag) {
    const auto t0 = std::chrono::steady_clock::now();
    out = RetouchEvalOutcome{};
    const auto cancelled = [&] {
        if (!cancel_flag || !cancel_flag->load(std::memory_order_relaxed)) return false;
        error = "retouch: replay cancelled";
        return true;
    };
    if (cancelled()) return false;
    const std::string exact_key = retouch_op_cache_key(
        source_key, source_revision, src_w, src_h, prev_chain_hash, op, model_identity);
    const std::string canonical_key = retouch_op_cache_key(
        source_key, source_revision, 0, 0, prev_chain_hash, op, model_identity);
    out.chain_hash = canonical_key;

    const bool scalable = !op.source && src_w > 0 && src_h > 0;
    if (cache && !cache->root_dir().empty()) {
        out.cache_lookup = "no_match";
        const auto hit = [&](const char* kind, const char* backend) {
            out.cache_lookup = kind;
            out.cache_hit = true;
            out.backend_used = backend;
            out.elapsed_ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count();
            return true;
        };
        // Keep reading the exact key for clone/heal and older caches.
        if (cache->load(exact_key, out.patch)) return hit("exact", "cache");

        uint32_t hi_w = 0, hi_h = 0;
        if (scalable && cache->peek_source_dims(canonical_key, hi_w, hi_h)) {
            // Do not read a preview for a larger export. Recheck dimensions after loading
            // because another session may have replaced the file since the header probe.
            out.cache_lookup = "smaller";
            if (hi_w >= src_w && hi_h >= src_h) {
                spk::view::RetouchPatch hi_patch;
                out.cache_lookup = "read_failed";
                if (cache->load_with_source(canonical_key, hi_patch, hi_w, hi_h)) {
                    if (hi_w == src_w && hi_h == src_h) {
                        out.patch = std::move(hi_patch);
                        return hit("canonical", "cache");
                    }
                    if (hi_w >= src_w && hi_h >= src_h &&
                        resample_retouch_patch(hi_patch, hi_w, hi_h, src_w, src_h, out.patch)) {
                        return hit("scaled", "cache-scaled");
                    }
                }
            }
        }
    }

    uint32_t rx = 0, ry = 0, rw = 0, rh = 0;
    auto phase = std::chrono::steady_clock::now();
    auto lap = [&]() {
        const auto now = std::chrono::steady_clock::now();
        const double ms = std::chrono::duration<double, std::milli>(now - phase).count();
        phase = now;
        return ms;
    };
    std::vector<uint8_t> hard_mask;
    std::vector<float> soft_alpha;
    if (!compute_retouch_roi(op, src_w, src_h, rx, ry, rw, rh, hard_mask, soft_alpha, error, cancel_flag)) {
        return false;
    }

    if (cancelled()) return false;
    bool protect_degraded = false;
    if (op.protect_subject) {
        std::vector<float> prob;
        if (subject_reader && subject_reader(rx, ry, rw, rh, prob) && prob.size() == size_t(rw) * rh) {
            for (size_t i = 0; i < prob.size(); ++i) {
                if (prob[i] > 0.6f) {
                    const float keep = std::clamp((1.0f - prob[i]) / 0.4f, 0.0f, 1.0f);
                    soft_alpha[i] *= keep;
                    if (keep < 0.15f) hard_mask[i] = 0;
                }
            }
        } else {
            // Do not poison the persistent disk cache with an unprotected
            // fallback when subject protection was requested but unavailable.
            protect_degraded = true;
        }
    }

    out.mask_ms = lap();
    if (op.mode == "clone" || op.mode == "heal") {
        if (!evaluate_sampled_patch(op, src_w, src_h, rx, ry, rw, rh, soft_alpha, read_roi,
                                     out.patch, error, cancel_flag)) {
            return false;
        }
        out.composite_ms = lap();
        if (cache && !protect_degraded) cache->store_with_source(exact_key, out.patch, src_w, src_h);
        out.backend_used = op.mode == "heal" ? "heal-poisson" : "clone";
        out.elapsed_ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count();
        return true;
    }

    std::vector<float> orig_linear;
    if (!read_roi || !read_roi(rx, ry, rw, rh, orig_linear, error)) return false;
    const size_t pixels = size_t(rw) * size_t(rh);
    if (orig_linear.size() != pixels * 3u) {
        error = "retouch: ROI pixel count mismatch";
        return false;
    }

    std::vector<float> srgb_in(pixels * 3u);
    prophoto_linear_to_srgb(orig_linear.data(), pixels, srgb_in.data());
    out.source_ms = lap();

    std::vector<float> srgb_out;
    if (cancelled()) return false;
    if (!inpainter || !inpainter(op, rw, rh, srgb_in, hard_mask, srgb_out, out.backend_used, error)) {
        return false;
    }
    if (cancelled()) return false;
    if (srgb_out.size() != pixels * 3u) {
        error = "retouch: inpainter output size mismatch";
        return false;
    }

    out.inpaint_ms = lap();
    // The input is dead after inference. Reuse its allocation and drop the
    // other large temporaries before allocating the four-channel patch.
    auto patch_linear = std::move(srgb_in);
    std::vector<uint8_t>().swap(hard_mask);
    srgb_to_prophoto_linear(srgb_out.data(), pixels, patch_linear.data());
    std::vector<float>().swap(srgb_out);
    if (cancelled()) return false;

    // Seamless boundary color alignment over the feather transition / near-unmasked ring.
    double delta_sum[3] = {0.0, 0.0, 0.0};
    double weight_sum = 0.0;
    for (size_t i = 0; i < pixels; ++i) {
        const float a = soft_alpha[i];
        if (a > 0.01f && a < 0.65f) {
            const double w = double(1.0f - a);
            for (int c = 0; c < 3; ++c) {
                delta_sum[c] += w * (double(orig_linear[i * 3u + c]) - double(patch_linear[i * 3u + c]));
            }
            weight_sum += w;
        }
    }
    float bias[3] = {0.0f, 0.0f, 0.0f};
    if (weight_sum > 16.0) {
        for (int c = 0; c < 3; ++c) {
            bias[c] = std::clamp(float(delta_sum[c] / weight_sum), -0.08f, 0.08f);
        }
    }

    // The model needs context outside the stroke, but the edit and its disk
    // cache only need nonzero coverage. Keep transparent neighbors for bilinear
    // preview sampling, without discarding even the faintest feather values.
    uint32_t left = rw, top = rh, right = 0, bottom = 0;
    for (uint32_t y = 0; y < rh; ++y) {
        for (uint32_t x = 0; x < rw; ++x) {
            if (soft_alpha[size_t(y) * rw + x] <= 0.0f) continue;
            left = std::min(left, x);
            right = std::max(right, x + 1);
            top = std::min(top, y);
            bottom = std::max(bottom, y + 1);
        }
    }
    if (!right) {
        // Fully protected stroke. Keep a valid, transparent patch for replay.
        left = top = 0;
        right = bottom = 1;
    } else {
        constexpr uint32_t border = 2;
        left -= std::min(left, border);
        top -= std::min(top, border);
        right += std::min(rw - right, border);
        bottom += std::min(rh - bottom, border);
    }

    auto& patch = out.patch;
    patch.x = rx + left;
    patch.y = ry + top;
    patch.w = right - left;
    patch.h = bottom - top;
    patch.rgba.resize(size_t(patch.w) * patch.h * 4u);
    for (uint32_t y = top; y < bottom; ++y) {
        for (uint32_t x = left; x < right; ++x) {
            const size_t i = size_t(y) * rw + x;
            const size_t dst = (size_t(y - top) * patch.w + x - left) * 4u;
            const float a = std::clamp(soft_alpha[i], 0.0f, 1.0f);
            for (size_t c = 0; c < 3; ++c) {
                patch.rgba[dst + c] = a <= 0.0f ? orig_linear[i * 3u + c]
                    : std::max(0.0f, patch_linear[i * 3u + c] + bias[c]);
            }
            patch.rgba[dst + 3] = a;
        }
    }

    out.composite_ms = lap();
    if (cancelled()) return false;
    if (cache && !cache->root_dir().empty() && !protect_degraded) {
        // Store one payload. A smaller render must not displace a full-size result
        // that finished in another session while inference was running.
        uint32_t prev_w = 0, prev_h = 0;
        if (scalable && cache->peek_source_dims(canonical_key, prev_w, prev_h) &&
            (prev_w > src_w || prev_h > src_h)) {
            out.cache_store = "kept_larger";
        } else {
            const auto& key = scalable ? canonical_key : exact_key;
            out.cache_store = cache->store_with_source(key, out.patch, src_w, src_h) ? "written" : "failed";
        }
    }
    out.elapsed_ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count();
    return true;
}

bool default_retouch_inpainter(const RetouchOp& op,
                               uint32_t w,
                               uint32_t h,
                               const std::vector<float>& srgb_in,
                               const std::vector<uint8_t>& hard_mask,
                               std::vector<float>& srgb_out,
                               std::string& backend_used,
                               std::string& error,
                               const std::function<void(float, const std::string&)>& on_progress,
                               std::atomic<bool>* cancel_flag,
                               ai::FastInpaintBatch* batch) {
    if (op.mode == "smart") {
        auto& rt = ai::AiRuntime::instance();
        if (rt.has_task_model("inpaint-smart") && rt.task_backend("inpaint-smart") == "onnx") {
            ai::FastInpaintInput in;
            in.width = w;
            in.height = h;
            in.rgb_srgb = srgb_in;
            in.mask = hard_mask;
            ai::FastInpaintOutput onnx_out;
            if (!ai::run_onnx_inpaint("inpaint-smart", in, onnx_out, error)) return false;
            srgb_out = std::move(onnx_out.rgb_srgb);
            backend_used = "onnx:" + onnx_out.provider;
            return true;
        }
        ai::InpaintRoiRequest req;
        req.width = w;
        req.height = h;
        req.rgb_srgb = srgb_in;
        req.mask = hard_mask;
        req.seed = op.seed;
        req.feather = float(op.feather);
        req.on_progress = on_progress;
        req.cancel_flag = cancel_flag;
        ai::InpaintRoiResult res;
        if (!rt.smart_worker().run_inpaint(req, res, error)) {
            return false;
        }
        srgb_out = std::move(res.rgb_srgb);
        backend_used = res.backend_used.empty() ? std::string("sd-worker") : res.backend_used;
        return true;
    }

    ai::FastInpaintInput in;
    in.width = w;
    in.height = h;
    in.rgb_srgb = srgb_in;
    in.mask = hard_mask;
    ai::FastInpaintOutput fast_out;
    if (!ai::run_fast_inpaint(in, fast_out, error, batch)) return false;
    srgb_out = std::move(fast_out.rgb_srgb);
    backend_used = "onnx:" + fast_out.provider;
    return true;
}

}  // namespace spkhost
