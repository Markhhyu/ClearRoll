#include "dng_opcodes.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <stdexcept>

// WP-3I design §5. Everything numeric below is a transcription of Adobe DNG
// SDK 1.4 (dng_lens_correction.cpp, dng_reference.cpp, dng_utils.h) unless a
// comment says otherwise; the comments name the SDK function being mirrored so
// a later reader can diff the two.

namespace spkhost {
namespace {

constexpr std::uint32_t kMaxColorPlanes = 4;   // dng_sdk_limits.h
constexpr std::uint32_t kOpcodeWarpRectilinear = 1;
constexpr std::uint32_t kOpcodeFixVignetteRadial = 3;
constexpr std::uint32_t kMaxEntriesPerList = 4096;   // defensive, not in the spec

const char* opcode_name(std::uint32_t id) {
    switch (id) {
        case 1: return "WarpRectilinear";
        case 2: return "WarpFisheye";
        case 3: return "FixVignetteRadial";
        case 4: return "FixBadPixelsConstant";
        case 5: return "FixBadPixelsList";
        case 6: return "TrimBounds";
        case 7: return "MapTable";
        case 8: return "MapPolynomial";
        case 9: return "GainMap";
        case 10: return "DeltaPerRow";
        case 11: return "DeltaPerColumn";
        case 12: return "ScalePerRow";
        case 13: return "ScalePerColumn";
        case 14: return "WarpRectilinear2";
        default: return "";
    }
}

bool known_but_unsupported(std::uint32_t id) {
    // §5.2: every listed opcode other than the two this host implements.
    return id >= 2 && id <= 14 && id != kOpcodeFixVignetteRadial;
}

// DNG opcode lists are big-endian regardless of the file's TIFF byte order
// (DNG 1.7 chapter 7; dng_opcode_list.cpp wraps the stream in TempBigEndian).
struct Cursor {
    const std::uint8_t* d = nullptr;
    std::size_t n = 0;
    std::size_t at = 0;
    bool ok = true;

    bool need(std::size_t k) const { return ok && at <= n && k <= n - at; }
    std::uint32_t u32() {
        if (!need(4)) { ok = false; return 0; }
        const std::uint32_t v = (std::uint32_t(d[at]) << 24) | (std::uint32_t(d[at + 1]) << 16) |
                                (std::uint32_t(d[at + 2]) << 8) | std::uint32_t(d[at + 3]);
        at += 4;
        return v;
    }
    double f64() {
        if (!need(8)) { ok = false; return 0.0; }
        std::uint64_t bits = 0;
        for (int i = 0; i < 8; ++i) bits = (bits << 8) | std::uint64_t(d[at + i]);
        at += 8;
        double v = 0.0;
        std::memcpy(&v, &bits, sizeof v);
        return v;
    }
};

std::string malformed(std::uint32_t id) {
    const char* name = opcode_name(id);
    std::string why = "opcode " + std::to_string(id);
    if (*name) why += std::string(" (") + name + ")";
    return why + " has a malformed payload";
}

bool finite(double v) { return std::isfinite(v); }

bool parse_warp(const std::uint8_t* payload, std::uint32_t data_size, std::uint32_t flags,
                WarpRectilinear& out, std::string& error) {
    Cursor p{payload, data_size};
    const std::uint32_t planes = p.u32();
    if (!p.ok) { error = malformed(kOpcodeWarpRectilinear); return false; }
    if (planes < 1 || planes > kMaxColorPlanes) {
        error = "opcode 1 (WarpRectilinear) has an invalid plane count";
        return false;
    }
    // dng_opcode_WarpRectilinear::ParamBytes: 4 + 48*planes + 16.
    if (std::uint64_t(data_size) != 4ull + 48ull * planes + 16ull) {
        error = malformed(kOpcodeWarpRectilinear);
        return false;
    }
    out.flags = flags;
    out.radial.assign(planes, {1.0, 0.0, 0.0, 0.0});
    out.tangential.assign(planes, {0.0, 0.0});
    for (std::uint32_t plane = 0; plane < planes; ++plane) {
        for (int i = 0; i < 4; ++i) out.radial[plane][i] = p.f64();
        for (int i = 0; i < 2; ++i) out.tangential[plane][i] = p.f64();
    }
    out.center_h = p.f64();
    out.center_v = p.f64();
    if (!p.ok || p.at != data_size) { error = malformed(kOpcodeWarpRectilinear); return false; }
    for (std::uint32_t plane = 0; plane < planes; ++plane) {
        for (double v : out.radial[plane]) if (!finite(v)) { error = malformed(kOpcodeWarpRectilinear); return false; }
        for (double v : out.tangential[plane]) if (!finite(v)) { error = malformed(kOpcodeWarpRectilinear); return false; }
    }
    if (!finite(out.center_h) || !finite(out.center_v) ||
        !(out.center_h >= 0.0 && out.center_h <= 1.0) ||
        !(out.center_v >= 0.0 && out.center_v <= 1.0)) {
        // dng_warp_params::IsValid
        error = "opcode 1 (WarpRectilinear) has an optical center outside [0,1]";
        return false;
    }
    return true;
}

bool parse_vignette(const std::uint8_t* payload, std::uint32_t data_size, std::uint32_t flags,
                    FixVignetteRadial& out, std::string& error) {
    // dng_opcode_FixVignetteRadial::ParamBytes: 5*8 + 2*8 = 56.
    if (data_size != 56) { error = malformed(kOpcodeFixVignetteRadial); return false; }
    Cursor p{payload, data_size};
    out.flags = flags;
    for (double& v : out.k) v = p.f64();
    out.center_h = p.f64();
    out.center_v = p.f64();
    if (!p.ok || p.at != data_size) { error = malformed(kOpcodeFixVignetteRadial); return false; }
    for (double v : out.k) if (!finite(v)) { error = malformed(kOpcodeFixVignetteRadial); return false; }
    if (!finite(out.center_h) || !finite(out.center_v) ||
        !(out.center_h >= 0.0 && out.center_h <= 1.0) ||
        !(out.center_v >= 0.0 && out.center_v <= 1.0)) {
        error = "opcode 3 (FixVignetteRadial) has an optical center outside [0,1]";
        return false;
    }
    return true;
}

bool parse_one_list(const OpcodeListBytes& bytes, std::size_t list_index, bool metadata_only,
                    LensOpcodeInfo& info, OpcodeList& out, std::string& error) {
    if (!bytes.data || bytes.size == 0) return true;
    info.present = true;

    Cursor c{bytes.data, bytes.size};
    const std::uint32_t count = c.u32();
    if (!c.ok) { error = "opcode list is truncated"; return false; }
    if (count > kMaxEntriesPerList) { error = "opcode list has too many entries"; return false; }
    info.lists[list_index] = int(count);

    for (std::uint32_t index = 0; index < count; ++index) {
        const std::uint32_t id = c.u32();
        c.u32();   // dngVersion of the opcode; the SDK does not gate on it
        const std::uint32_t flags = c.u32();
        const std::uint32_t data_size = c.u32();
        if (!c.ok) { error = "opcode list is truncated"; return false; }
        if (!c.need(data_size)) { error = "opcode list is truncated"; return false; }
        const std::uint8_t* payload = bytes.data + c.at;
        c.at += data_size;

        if (list_index != 2) {
            // §5.1: lists 1 and 2 are reported, never applied. Still name the
            // entries so a user can see what this decode stage could not do.
            if (known_but_unsupported(id)) {
                info.skipped_unsupported.push_back(id);
                if (const char* name = opcode_name(id); *name) info.unsupported_names.push_back(name);
            }
            continue;
        }

        // R-7: `metadata_only` only means "keep no parameter payloads"; the
        // payload is still validated, so `probe` and `open` report the same
        // inventory and a malformed opcode cannot look healthy from `probe`.
        if (id == kOpcodeWarpRectilinear) {
            WarpRectilinear warp;
            if (!parse_warp(payload, data_size, flags, warp, error)) return false;
            if (!metadata_only) out.warps.push_back(std::move(warp));
        } else if (id == kOpcodeFixVignetteRadial) {
            FixVignetteRadial op;
            if (!parse_vignette(payload, data_size, flags, op, error)) return false;
            if (!metadata_only) out.vignettes.push_back(op);
        } else {
            const bool optional = (flags & 1u) != 0;
            if (known_but_unsupported(id)) {
                info.skipped_unsupported.push_back(id);
                if (const char* name = opcode_name(id); *name) info.unsupported_names.push_back(name);
            }
            if (optional) {
                info.skipped_optional.push_back(id);
            } else {
                error = "opcode " + std::to_string(id) + " is required but not supported";
                return false;
            }
        }
    }
    if (c.at != bytes.size) { error = "opcode list has trailing bytes"; return false; }
    return true;
}

// ---------------------------------------------------------------------------
// application

// LibRaw's decoded frame is in displayed orientation (copy_mem_image applies
// sizes.flip); DNG opcode coordinates are in the stored raster. These two map
// between the stored raster index and the displayed buffer index. They mirror
// LibRaw::flip_index exactly, including the post-transpose mirror axes.
struct FrameMapping {
    int flip = 0;
    std::uint32_t sw = 0, sh = 0;   // stored (DNG active area) dimensions
    std::uint32_t dw = 0, dh = 0;   // decoded frame dimensions

    std::size_t index(std::uint32_t x, std::uint32_t y) const {
        std::uint32_t u = 0, v = 0;
        if (flip & 4) {
            u = (flip & 2) ? sh - 1u - y : y;
            v = (flip & 1) ? sw - 1u - x : x;
        } else {
            v = (flip & 2) ? sh - 1u - y : y;
            u = (flip & 1) ? sw - 1u - x : x;
        }
        return std::size_t(v) * dw + u;
    }
};

// dng_resample_bicubic::Evaluate (dng_resample.cpp); the same kernel the
// Lensfun path in lens_correction.cpp uses.
double cubic(double x) {
    x = std::abs(x);
    if (x < 1.0) return ((1.5 * x - 2.5) * x) * x + 1.0;
    if (x < 2.0) return ((-0.5 * x + 2.5) * x - 4.0) * x + 2.0;
    return 0.0;
}

// Samples one plane at a stored-raster coordinate, clamping the kernel to the
// image edges (dng_filter_warp clips to the source area and zeroes the
// fractional part, which is edge replication).
float sample_stored(const FloatImage& image, const FrameMapping& map, double x, double y,
                    int channel) {
    // A non-finite coordinate would make `int(floor(.))` undefined and could
    // index outside the frame. The opcode parameters are validated finite, so
    // this is a cheap last line of defence rather than a reachable path.
    if (!std::isfinite(x) || !std::isfinite(y))
        throw std::runtime_error("non-finite DNG opcode sample coordinate");
    x = std::clamp(x, 0.0, double(map.sw - 1));
    y = std::clamp(y, 0.0, double(map.sh - 1));
    const int ix = int(std::floor(x)), iy = int(std::floor(y));
    float total = 0.0f;
    for (int j = -1; j <= 2; ++j) {
        const double wy = cubic(y - double(iy + j));
        const auto yy = std::uint32_t(std::clamp(iy + j, 0, int(map.sh) - 1));
        for (int i = -1; i <= 2; ++i) {
            const auto xx = std::uint32_t(std::clamp(ix + i, 0, int(map.sw) - 1));
            total += image.rgb[map.index(xx, yy) * 3 + channel] * float(wy * cubic(x - double(ix + i)));
        }
    }
    return total;
}

// FloatImage::clipped_at, but for a stored-raster coordinate.
bool clipped_stored(const FloatImage& image, const FrameMapping& map, double x, double y) {
    if (!std::isfinite(x) || !std::isfinite(y) || image.clipped_pixels.empty() ||
        !(x >= 0 && y >= 0 && x <= map.sw - 1 && y <= map.sh - 1))
        return false;
    auto bit = [&](std::uint32_t xx, std::uint32_t yy) {
        const std::size_t i = map.index(xx, yy);
        return (image.clipped_pixels[i / 32] & (1u << (i % 32))) != 0;
    };
    const auto x0 = std::uint32_t(x), y0 = std::uint32_t(y);
    const auto x1 = std::uint32_t(std::ceil(x)), y1 = std::uint32_t(std::ceil(y));
    return bit(x0, y0) && bit(x0, y1) && bit(x1, y0) && bit(x1, y1);
}

// dng_warp_params_rectilinear::EvaluateTangential, in (v, h) order like the SDK,
// returned as {h, v}.
std::array<double, 2> evaluate_tangential(const std::array<double, 2>& kt, double rr,
                                          double dh, double dv, double dhdh, double dvdv) {
    const double v = kt[0] * (rr + 2.0 * dvdv) + (2.0 * kt[1] * dh * dv);
    const double h = kt[1] * (rr + 2.0 * dhdh) + (2.0 * kt[0] * dh * dv);
    return {h, v};
}

double evaluate_ratio(const std::array<double, 4>& k, double rr) {
    return k[0] + rr * (k[1] + rr * (k[2] + rr * k[3]));
}

bool apply_warp(FloatImage& image, const FrameMapping& map, const WarpRectilinear& warp,
                double pixel_aspect, std::string& error) {
    const std::size_t planes = warp.radial.size();
    if (planes != 1 && planes != 3) {
        error = "opcode 1 (WarpRectilinear) has " + std::to_string(planes) +
                " planes but the decoded frame has 3 channels";
        return false;
    }
    const double pixel_scale_v = 1.0 / (pixel_aspect > 0.0 && std::isfinite(pixel_aspect) ? pixel_aspect : 1.0);
    const double center_h = warp.center_h * double(map.sw);
    const double center_v = warp.center_v * double(map.sh);
    // dng_filter_warp::dng_filter_warp: square the active area vertically, then
    // take the farthest corner of that square from the optical centre.
    const double square_bottom = std::round(pixel_scale_v * double(map.sh));
    const double square_center_h = warp.center_h * double(map.sw);
    const double square_center_v = warp.center_v * square_bottom;
    const double dh = std::max(std::abs(square_center_h), std::abs(double(map.sw) - square_center_h));
    const double dv = std::max(std::abs(square_center_v), std::abs(square_bottom - square_center_v));
    const double norm_radius = std::hypot(dv, dh);
    if (!std::isfinite(norm_radius) || !(norm_radius > 0.0)) {
        error = "opcode 1 (WarpRectilinear) has a zero normalization radius";
        return false;
    }
    const double inv_norm = 1.0 / norm_radius;

    std::vector<float> output(image.rgb.size());
    std::vector<std::uint32_t> clipped(image.clipped_pixels.size(), 0);
    const bool carry_clip = !image.clipped_pixels.empty();
    for (std::uint32_t y = 0; y < map.sh; ++y) {
        for (std::uint32_t x = 0; x < map.sw; ++x) {
            const double dx = double(x) - center_h;
            const double dy = double(y) - center_v;
            const double dh_n = dx * inv_norm;
            // dng_filter_warp::GetSrcPixelPosition keeps two v values: the
            // unscaled `diffNorm.v` that enters the radial ratio, and the
            // aspect-scaled `diffNormScaled.v` used for rr and the tangential
            // term. Conflating them double-applies pixel_aspect in the
            // radial+tangential branch (R-8).
            const double dv_norm = dy * inv_norm;
            const double dv_n = dv_norm * pixel_scale_v;
            const double dhdh = dh_n * dh_n;
            const double dvdv = dv_n * dv_n;
            const double rr = std::min(dhdh + dvdv, 1.0);
            const std::size_t at = map.index(x, y);
            double first_src_h = 0.0, first_src_v = 0.0;
            for (int channel = 0; channel < 3; ++channel) {
                const std::size_t plane = planes == 1 ? 0 : std::size_t(channel);
                const auto& radial = warp.radial[plane];
                const auto& tangential = warp.tangential[plane];
                const bool radial_nop = radial[0] == 1.0 && radial[1] == 0.0 && radial[2] == 0.0 && radial[3] == 0.0;
                const bool tangential_nop = tangential[0] == 0.0 && tangential[1] == 0.0;
                double src_h = 0.0, src_v = 0.0;
                if (tangential_nop) {
                    // Radial only (dng_filter_warp::GetSrcPixelPosition).
                    const double ratio = evaluate_ratio(radial, rr);
                    src_h = dx * ratio;
                    src_v = dy * ratio;
                } else if (radial_nop) {
                    const auto tan = evaluate_tangential(tangential, rr, dh_n, dv_n, dhdh, dvdv);
                    src_h = dx + norm_radius * tan[0];
                    src_v = dy + norm_radius * tan[1] / pixel_scale_v;
                } else {
                    const double ratio = evaluate_ratio(radial, rr);
                    const auto tan = evaluate_tangential(tangential, rr, dh_n, dv_n, dhdh, dvdv);
                    src_h = norm_radius * (dh_n * ratio + tan[0]);
                    src_v = norm_radius * (dv_norm * ratio + tan[1] / pixel_scale_v);
                }
                if (channel == 0) { first_src_h = center_h + src_h; first_src_v = center_v + src_v; }
                // dng_filter_warp::ProcessArea pins each resampled sample.
                output[at * 3 + channel] = std::clamp(
                    sample_stored(image, map, center_h + src_h, center_v + src_v, channel), 0.0f, 1.0f);
            }
            // The sensor-clip evidence cannot be resampled per plane; carry it
            // through the first plane's source footprint with the same
            // both-sides rule FloatImage::clipped_at uses.
            if (carry_clip && clipped_stored(image, map, first_src_h, first_src_v))
                clipped[at / 32] |= 1u << (at % 32);
        }
    }
    image.rgb = std::move(output);
    image.clipped_pixels = std::move(clipped);
    return true;
}

bool apply_vignette(FloatImage& image, const FrameMapping& map, const FixVignetteRadial& op,
                    double pixel_aspect, std::string& error) {
    const double pixel_scale_v = 1.0 / (pixel_aspect > 0.0 && std::isfinite(pixel_aspect) ? pixel_aspect : 1.0);
    const double center_h = op.center_h * double(map.sw);
    const double center_v = op.center_v * double(map.sh);
    // dng_opcode_FixVignetteRadial::Prepare.
    const double max_radius = std::hypot(
        std::max(std::abs(center_v), std::abs(center_v - double(map.sh))) * pixel_scale_v,
        std::max(std::abs(center_h), std::abs(center_h - double(map.sw))));
    if (!std::isfinite(max_radius) || !(max_radius > 0.0)) {
        error = "opcode 3 (FixVignetteRadial) has a zero normalization radius";
        return false;
    }
    for (std::uint32_t y = 0; y < map.sh; ++y) {
        for (std::uint32_t x = 0; x < map.sw; ++x) {
            // The SDK samples the gain table at pixel centres (fSrcOrigin
            // carries the +half-pixel step); design §5.4 freezes the direct
            // float evaluation of the same polynomial.
            const double nh = (double(x) + 0.5 - center_h) / max_radius;
            const double nv = ((double(y) + 0.5 - center_v) * pixel_scale_v) / max_radius;
            const double t = std::clamp(nh * nh + nv * nv, 0.0, 1.0);
            double sum = 0.0;
            for (int i = 4; i >= 0; --i) sum = t * (op.k[std::size_t(i)] + sum);
            const float gain = float(1.0 + sum);
            float* pixel = image.rgb.data() + map.index(x, y) * 3;
            for (int channel = 0; channel < 3; ++channel) {
                // dng_reference.cpp::RefVignette32: multiply then min(., 1).
                pixel[channel] = std::min(pixel[channel] * gain, 1.0f);
            }
        }
    }
    return true;
}

}  // namespace

bool warp_is_nop(const WarpRectilinear& warp) {
    for (std::size_t plane = 0; plane < warp.radial.size(); ++plane) {
        const auto& k = warp.radial[plane];
        if (!(k[0] == 1.0 && k[1] == 0.0 && k[2] == 0.0 && k[3] == 0.0)) return false;
        const auto& t = warp.tangential[plane];
        if (!(t[0] == 0.0 && t[1] == 0.0)) return false;
    }
    return true;
}

bool vignette_is_nop(const FixVignetteRadial& op) {
    for (double k : op.k) if (k != 0.0) return false;
    return true;
}

bool parse_opcode_lists(const std::array<OpcodeListBytes, 3>& lists, bool metadata_only,
                        LensOpcodeInfo& info, OpcodeList& out, std::string& error) {
    info = LensOpcodeInfo{};
    out = OpcodeList{};
    error.clear();
    for (std::size_t i = 0; i < lists.size(); ++i) {
        if (!parse_one_list(lists[i], i, metadata_only, info, out, error)) return false;
    }
    return true;
}

bool apply_lens_opcodes(FloatImage& image, int flip, double pixel_aspect,
                        const OpcodeList& list, LensOpcodeInfo& info, std::string& error) {
    error.clear();
    info.applied_ids.clear();
    if (list.warps.empty() && list.vignettes.empty()) {
        info.applied = false;
        return true;
    }
    if (image.width < 2 || image.height < 2 || image.rgb.size() != std::size_t(image.width) * image.height * 3) {
        error = "invalid lens opcode input dimensions";
        return false;
    }
    FrameMapping map;
    map.flip = (flip >= 0 && flip <= 7) ? flip : 0;
    map.dw = image.width;
    map.dh = image.height;
    map.sw = (map.flip & 4) ? map.dh : map.dw;
    map.sh = (map.flip & 4) ? map.dw : map.dh;

    // §5.4 decision: gains are applied at the un-corrected (source) coordinate
    // first, then the geometric resample moves pixels. Doing it the other way
    // would carry the gain centre through the warp.
    for (const auto& op : list.vignettes) {
        if (vignette_is_nop(op)) continue;
        if (!apply_vignette(image, map, op, pixel_aspect, error)) return false;
        info.applied_ids.push_back(kOpcodeFixVignetteRadial);
    }
    for (const auto& warp : list.warps) {
        if (warp_is_nop(warp)) continue;
        if (!apply_warp(image, map, warp, pixel_aspect, error)) return false;
        info.applied_ids.push_back(kOpcodeWarpRectilinear);
    }
    info.applied = !info.applied_ids.empty();
    return true;
}

}  // namespace spkhost
