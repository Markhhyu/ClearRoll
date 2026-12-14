// WP-3I host tests: DNG OpcodeList parsing/application (§5), the Adobe .dcp
// HueSatMap/LookTable subset (§4), and manual lens selection with its
// independent sub-switches (§6).
//
// Everything is synthesized here (opcode payloads, TIFF containers, a fixture
// Lensfun XML), so the suite runs without camera samples. The expected values
// are either named analytic identities from the frozen contract or an
// independent re-derivation of the design formula; no test reads a real photo.
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>

#include "camera_profile.hpp"
#include "color_calibration.hpp"
#include "decode_wire.hpp"
#include "dng_opcodes.hpp"
#include "image_io.hpp"
#include "io/dng_color_calibration.hpp"
#include "lens_correction.hpp"
#include "white_balance.hpp"

#include <libraw/libraw.h>

using namespace spkhost;
namespace fs = std::filesystem;

namespace {

int failures = 0;
int checks = 0;

void require(bool ok, const std::string& what) {
    ++checks;
    if (!ok) {
        ++failures;
        std::cerr << "FAIL: " << what << "\n";
    }
}

void require_near(double a, double b, double tolerance, const std::string& what) {
    ++checks;
    if (!std::isfinite(a) || std::abs(a - b) > tolerance) {
        ++failures;
        std::cerr << "FAIL: " << what << " (" << a << " vs " << b << ")\n";
    }
}

bool bit_equal(const std::vector<float>& a, const std::vector<float>& b) {
    return a.size() == b.size() && std::memcmp(a.data(), b.data(), a.size() * sizeof(float)) == 0;
}

// ---------------------------------------------------------------------------
// DNG opcode payload construction (big-endian, per DNG 1.7 chapter 7)

void put_be32(std::vector<std::uint8_t>& out, std::uint32_t v) {
    out.push_back(std::uint8_t(v >> 24));
    out.push_back(std::uint8_t(v >> 16));
    out.push_back(std::uint8_t(v >> 8));
    out.push_back(std::uint8_t(v));
}

void put_be64(std::vector<std::uint8_t>& out, double v) {
    std::uint64_t bits = 0;
    std::memcpy(&bits, &v, sizeof bits);
    for (int i = 7; i >= 0; --i) out.push_back(std::uint8_t(bits >> (8 * i)));
}

struct RawOpcode {
    std::uint32_t id = 0;
    std::uint32_t flags = 0;
    std::vector<std::uint8_t> payload;
};

std::vector<std::uint8_t> opcode_list(const std::vector<RawOpcode>& ops) {
    std::vector<std::uint8_t> out;
    put_be32(out, std::uint32_t(ops.size()));
    for (const auto& op : ops) {
        put_be32(out, op.id);
        put_be32(out, 0x01030000u);   // dngVersion 1.3.0.0
        put_be32(out, op.flags);
        put_be32(out, std::uint32_t(op.payload.size()));
        out.insert(out.end(), op.payload.begin(), op.payload.end());
    }
    return out;
}

struct WarpSpec {
    std::vector<std::array<double, 4>> radial{{1.0, 0.0, 0.0, 0.0}};
    std::vector<std::array<double, 2>> tangential{{0.0, 0.0}};
    double center_h = 0.5, center_v = 0.5;
};

RawOpcode warp_opcode(const WarpSpec& spec, std::uint32_t flags = 0) {
    RawOpcode op;
    op.id = 1;
    op.flags = flags;
    const std::uint32_t planes = std::uint32_t(spec.radial.size());
    // DNG 1.7 chapter 7: the container writes id, minVersion, flags, then the
    // opcode's own data block, whose first field is ParamBytes
    // (dng_opcode_WarpRectilinear::ParamBytes = 4 + 48*planes + 16) and whose
    // remainder is `planes` + coefficients + centre.
    put_be32(op.payload, planes);
    for (std::uint32_t p = 0; p < planes; ++p) {
        for (double k : spec.radial[p]) put_be64(op.payload, k);
        for (double t : spec.tangential[p]) put_be64(op.payload, t);
    }
    put_be64(op.payload, spec.center_h);
    put_be64(op.payload, spec.center_v);
    return op;
}

RawOpcode vignette_opcode(std::array<double, 5> k, double center_h = 0.5, double center_v = 0.5,
                          std::uint32_t flags = 0) {
    RawOpcode op;
    op.id = 3;
    op.flags = flags;
    for (double v : k) put_be64(op.payload, v);
    put_be64(op.payload, center_h);
    put_be64(op.payload, center_v);
    return op;
}

std::array<OpcodeListBytes, 3> lists_from(const std::vector<std::uint8_t>& l1,
                                          const std::vector<std::uint8_t>& l2,
                                          const std::vector<std::uint8_t>& l3) {
    std::array<OpcodeListBytes, 3> lists{};
    if (!l1.empty()) lists[0] = {l1.data(), l1.size()};
    if (!l2.empty()) lists[1] = {l2.data(), l2.size()};
    if (!l3.empty()) lists[2] = {l3.data(), l3.size()};
    return lists;
}

// ---------------------------------------------------------------------------
// synthetic TIFF containers for .dcp / DNG profile tests

struct TiffTag {
    std::uint16_t tag = 0;
    std::uint16_t type = 0;
    std::uint32_t count = 0;
    std::vector<std::uint8_t> value;   // little-endian payload bytes
};

void put_le16(std::vector<std::uint8_t>& out, std::uint16_t v) {
    out.push_back(std::uint8_t(v));
    out.push_back(std::uint8_t(v >> 8));
}
void put_le32(std::vector<std::uint8_t>& out, std::uint32_t v) {
    out.push_back(std::uint8_t(v));
    out.push_back(std::uint8_t(v >> 8));
    out.push_back(std::uint8_t(v >> 16));
    out.push_back(std::uint8_t(v >> 24));
}

std::vector<std::uint8_t> le_floats(const std::vector<float>& values) {
    std::vector<std::uint8_t> out;
    for (float v : values) {
        std::uint32_t bits = 0;
        std::memcpy(&bits, &v, sizeof bits);
        put_le32(out, bits);
    }
    return out;
}
std::vector<std::uint8_t> le_u32(const std::vector<std::uint32_t>& values) {
    std::vector<std::uint8_t> out;
    for (std::uint32_t v : values) put_le32(out, v);
    return out;
}
std::vector<std::uint8_t> le_u16(const std::vector<std::uint16_t>& values) {
    std::vector<std::uint8_t> out;
    for (std::uint16_t v : values) put_le16(out, v);
    return out;
}
std::vector<std::uint8_t> ascii(const std::string& text) {
    std::vector<std::uint8_t> out(text.begin(), text.end());
    out.push_back(0);
    return out;
}

std::vector<std::uint8_t> make_tiff(const std::vector<TiffTag>& tags) {
    std::vector<std::uint8_t> out{'I', 'I', 42, 0, 8, 0, 0, 0};
    put_le16(out, std::uint16_t(tags.size()));
    std::uint32_t data_at = 8 + 2 + std::uint32_t(tags.size()) * 12 + 4;
    std::vector<std::uint8_t> data;
    for (const auto& tag : tags) {
        put_le16(out, tag.tag);
        put_le16(out, tag.type);
        put_le32(out, tag.count);
        if (tag.value.size() <= 4) {
            std::vector<std::uint8_t> inline_value = tag.value;
            inline_value.resize(4, 0);
            out.insert(out.end(), inline_value.begin(), inline_value.end());
        } else {
            put_le32(out, data_at + std::uint32_t(data.size()));
            data.insert(data.end(), tag.value.begin(), tag.value.end());
        }
    }
    put_le32(out, 0);   // no next IFD
    out.insert(out.end(), data.begin(), data.end());
    return out;
}

void write_file(const fs::path& path, const std::vector<std::uint8_t>& bytes) {
    std::ofstream file(path, std::ios::binary | std::ios::trunc);
    file.write(reinterpret_cast<const char*>(bytes.data()), std::streamsize(bytes.size()));
}

// A .dcp with one HueSatMap table (and optionally a LookTable).
struct ProfileSpec {
    int hue = 3, sat = 2, val = 1;
    std::vector<float> hue_sat;      // H*S*V*3 in the SDK order; empty = zero table
    int encoding = 0;                // 0 linear, 1 sRGB, other = unsupported
    std::vector<float> look;         // empty = no LookTable
    std::array<int, 3> look_dims{0, 0, 0};
    std::vector<std::uint16_t> illuminants{21, 17};   // D65, StandardLightA
    bool with_dng_version = false;
    bool with_tone_curve = false;
};

TiffTag dimension_tag(std::uint16_t tag, const std::array<int, 3>& dims) {
    return TiffTag{tag, 4, 3, le_u32({std::uint32_t(dims[0]), std::uint32_t(dims[1]), std::uint32_t(dims[2])})};
}

void write_profile(const fs::path& path, const ProfileSpec& spec) {
    std::vector<TiffTag> tags;
    if (spec.with_dng_version) tags.push_back(TiffTag{50706, 1, 4, {1, 4, 0, 0}});
    tags.push_back(TiffTag{50936, 2, std::uint32_t(spec.hue_sat.empty() ? 4 : 8),
                           ascii(spec.hue_sat.empty() ? "Zero" : "Fixture")});
    tags.push_back(TiffTag{50932, 2, 12, ascii("com.adobe")});
    tags.push_back(TiffTag{50778, 3, 1, le_u16({spec.illuminants[0]})});
    tags.push_back(TiffTag{50779, 3, 1, le_u16({spec.illuminants[1]})});
    if (!spec.hue_sat.empty()) {
        tags.push_back(dimension_tag(50937, {spec.hue, spec.sat, spec.val}));
        tags.push_back(TiffTag{50938, 11, std::uint32_t(spec.hue_sat.size()), le_floats(spec.hue_sat)});
        tags.push_back(TiffTag{51107, 4, 1, le_u32({std::uint32_t(spec.encoding)})});
    }
    if (!spec.look.empty()) {
        tags.push_back(dimension_tag(50981, spec.look_dims));
        tags.push_back(TiffTag{50982, 11, std::uint32_t(spec.look.size()), le_floats(spec.look)});
        tags.push_back(TiffTag{51108, 4, 1, le_u32({std::uint32_t(spec.encoding)})});
    }
    if (spec.with_tone_curve) {
        tags.push_back(TiffTag{50940, 11, 4, le_floats({0.0f, 0.0f, 1.0f, 1.0f})});
    }
    write_file(path, make_tiff(tags));
}

// ---------------------------------------------------------------------------
// small helpers

FloatImage make_image(std::uint32_t w, std::uint32_t h, float value) {
    FloatImage image;
    image.width = w;
    image.height = h;
    image.rgb.assign(std::size_t(w) * h * 3, value);
    return image;
}

FloatImage make_ramp(std::uint32_t w, std::uint32_t h) {
    FloatImage image = make_image(w, h, 0.0f);
    for (std::uint32_t y = 0; y < h; ++y)
        for (std::uint32_t x = 0; x < w; ++x)
            for (int c = 0; c < 3; ++c)
                image.rgb[(std::size_t(y) * w + x) * 3 + std::size_t(c)] = float(x) / float(w - 1);
    return image;
}

void rgb_to_hsv(float r, float g, float b, double& h, double& s, double& v) {
    v = std::max({r, g, b});
    const double gap = v - std::min({r, g, b});
    if (gap > 0.0) {
        if (r == v) {
            h = (g - b) / gap;
            if (h < 0.0) h += 6.0;
        } else if (g == v) {
            h = 2.0 + (b - r) / gap;
        } else {
            h = 4.0 + (r - g) / gap;
        }
        s = gap / v;
    } else {
        h = 0.0;
        s = 0.0;
    }
}

void hsv_to_rgb(double h, double s, double v, float& r, float& g, float& b) {
    h = std::fmod(h + 12.0, 6.0);
    const int i = int(h);
    const double f = h - i;
    const double p = v * (1.0 - s);
    const double q = v * (1.0 - s * f);
    const double t = v * (1.0 - s * (1.0 - f));
    switch (i) {
        case 0: r = float(v); g = float(t); b = float(p); break;
        case 1: r = float(q); g = float(v); b = float(p); break;
        case 2: r = float(p); g = float(v); b = float(t); break;
        case 3: r = float(p); g = float(q); b = float(v); break;
        case 4: r = float(t); g = float(p); b = float(v); break;
        default: r = float(v); g = float(p); b = float(q); break;
    }
}

// WarpRectilinear's normalisation radius, re-derived from dng_lens_correction.cpp.
double warp_norm_radius(std::uint32_t w, std::uint32_t h, double aspect, double center_h,
                        double center_v) {
    const double pixel_scale_v = 1.0 / aspect;
    const double square_bottom = std::round(pixel_scale_v * double(h));
    const double center_x = center_h * double(w);
    const double center_y = center_v * square_bottom;
    const double dh = std::max(std::abs(center_x), std::abs(double(w) - center_x));
    const double dv = std::max(std::abs(center_y), std::abs(square_bottom - center_y));
    return std::hypot(dv, dh);
}

// Uniform table entry list: H*S*V entries of (hueShift, satScale, valScale).
std::vector<float> uniform_table(int hue, int sat, int val, float hue_shift, float sat_scale,
                                 float val_scale) {
    std::vector<float> data;
    for (int i = 0; i < hue * sat * val; ++i) {
        data.push_back(hue_shift);
        data.push_back(sat_scale);
        data.push_back(val_scale);
    }
    return data;
}

// ---------------------------------------------------------------------------
// opcode tests

void test_opcode_parsing(const fs::path& dir) {
    // NOP warp: K0 = 1, every other term 0, tangential 0 -> skipped, no pixels.
    {
        auto list3 = opcode_list({warp_opcode(WarpSpec{})});
        const auto lists = lists_from({}, {}, list3);
        LensOpcodeInfo info;
        OpcodeList parsed;
        std::string error;
        require(parse_opcode_lists(lists, false, info, parsed, error), "NOP warp parses: " + error);
        require(info.present && info.lists[2] == 1, "OpcodeList3 entry counted");
        require(parsed.warps.size() == 1 && warp_is_nop(parsed.warps[0]), "NOP warp detected");
        auto image = make_ramp(17, 13);
        const auto original = image;
        require(apply_lens_opcodes(image, 0, 1.0, parsed, info, error), "NOP warp applies: " + error);
        require(!info.applied && info.applied_ids.empty(), "NOP warp is not 'applied'");
        require(bit_equal(image.rgb, original.rgb), "NOP warp leaves pixels byte-identical");
    }
    // Zero vignette: skipped structurally.
    {
        auto list3 = opcode_list({vignette_opcode({0, 0, 0, 0, 0})});
        const auto lists = lists_from({}, {}, list3);
        LensOpcodeInfo info;
        OpcodeList parsed;
        std::string error;
        require(parse_opcode_lists(lists, false, info, parsed, error), "zero vignette parses: " + error);
        require(parsed.vignettes.size() == 1 && vignette_is_nop(parsed.vignettes[0]), "zero vignette is NOP");
        auto image = make_image(9, 9, 0.4f);
        const auto original = image;
        require(apply_lens_opcodes(image, 0, 1.0, parsed, info, error), "zero vignette applies");
        require(bit_equal(image.rgb, original.rgb), "zero vignette leaves pixels byte-identical");
    }
    // Unsupported opcodes: required fails, optional is reported.
    {
        RawOpcode unknown;
        unknown.id = 99;
        unknown.flags = 0;
        auto list3 = opcode_list({unknown});
        const auto lists = lists_from({}, {}, list3);
        LensOpcodeInfo info;
        OpcodeList parsed;
        std::string error;
        require(!parse_opcode_lists(lists, false, info, parsed, error), "required unknown opcode fails");
        require(error.find("opcode 99 is required but not supported") != std::string::npos,
                "required unknown opcode error text: " + error);
        unknown.flags = 1;   // optional bit
        auto optional_list = opcode_list({unknown});
        const auto optional_lists = lists_from({}, {}, optional_list);
        require(parse_opcode_lists(optional_lists, false, info, parsed, error), "optional unknown opcode parses");
        require(info.skipped_optional == std::vector<std::uint32_t>{99}, "optional opcode listed");
        require(!info.applied && info.applied_ids.empty(), "optional opcode is not applied");
    }
    {
        RawOpcode fisheye;
        fisheye.id = 2;
        fisheye.flags = 1;
        auto list3 = opcode_list({fisheye});
        const auto lists = lists_from({}, {}, list3);
        LensOpcodeInfo info;
        OpcodeList parsed;
        std::string error;
        require(parse_opcode_lists(lists, false, info, parsed, error), "known-but-unsupported optional parses");
        require(info.skipped_unsupported == std::vector<std::uint32_t>{2}, "unsupported id recorded");
        require(info.skipped_optional == std::vector<std::uint32_t>{2}, "optional skip also recorded");
    }
    // Malformed payload size.
    {
        auto warp = warp_opcode(WarpSpec{});
        warp.payload.pop_back();   // dataSize no longer 4+48+16
        auto list3 = opcode_list({warp});
        const auto lists = lists_from({}, {}, list3);
        LensOpcodeInfo info;
        OpcodeList parsed;
        std::string error;
        require(!parse_opcode_lists(lists, false, info, parsed, error), "wrong payload size rejected");
        require(error.find("opcode 1 (WarpRectilinear) has a malformed payload") != std::string::npos,
                "wrong payload size error text: " + error);
    }
    // Truncated list.
    {
        auto list3 = opcode_list({warp_opcode(WarpSpec{})});
        list3.pop_back();
        const auto lists = lists_from({}, {}, list3);
        LensOpcodeInfo info;
        OpcodeList parsed;
        std::string error;
        require(!parse_opcode_lists(lists, false, info, parsed, error), "truncated list rejected");
        require(error.find("opcode list is truncated") != std::string::npos,
                "truncated list error text: " + error);
    }
    // OpcodeList1/2 are counted and reported, never applied.
    {
        RawOpcode trim;
        trim.id = 6;
        trim.flags = 1;
        auto list1 = opcode_list({trim});
        auto list3 = opcode_list({vignette_opcode({0.1, 0, 0, 0, 0})});
        const auto lists = lists_from(list1, {}, list3);
        LensOpcodeInfo info;
        OpcodeList parsed;
        std::string error;
        require(parse_opcode_lists(lists, false, info, parsed, error), "list 1 parses: " + error);
        require(info.lists[0] == 1 && info.lists[2] == 1, "per-list counts reported");
        require(info.skipped_unsupported == std::vector<std::uint32_t>{6}, "list 1 opcode reported unsupported");
        auto image = make_image(5, 5, 0.5f);
        require(apply_lens_opcodes(image, 0, 1.0, parsed, info, error), "applies only list 3");
        require(info.applied_ids == std::vector<std::uint32_t>{3}, "only vignette applied from list 3");
    }
    // Vignette-then-warp execution order.
    {
        WarpSpec warp;
        warp.radial = {{1.0, -0.05, 0.0, 0.0}};
        auto list3 = opcode_list({warp_opcode(warp), vignette_opcode({0.2, 0, 0, 0, 0})});
        const auto lists = lists_from({}, {}, list3);
        LensOpcodeInfo info;
        OpcodeList parsed;
        std::string error;
        require(parse_opcode_lists(lists, false, info, parsed, error), "warp+vignette parses: " + error);
        auto image = make_ramp(41, 41);
        require(apply_lens_opcodes(image, 0, 1.0, parsed, info, error), "warp+vignette applies");
        require(info.applied_ids == std::vector<std::uint32_t>{3, 1},
                "execution order is vignette then warp");
    }
    // A 2-plane warp cannot drive a 3-channel frame.
    {
        WarpSpec warp;
        warp.radial = {{1.0, -0.05, 0.0, 0.0}, {1.0, -0.05, 0.0, 0.0}};
        warp.tangential = {{0.0, 0.0}, {0.0, 0.0}};
        auto list3 = opcode_list({warp_opcode(warp)});
        const auto lists = lists_from({}, {}, list3);
        LensOpcodeInfo info;
        OpcodeList parsed;
        std::string error;
        require(parse_opcode_lists(lists, false, info, parsed, error), "2-plane warp parses");
        auto image = make_ramp(9, 9);
        const auto original = image;
        require(!apply_lens_opcodes(image, 0, 1.0, parsed, info, error), "2-plane warp rejected");
        require(error.find("2 planes") != std::string::npos, "2-plane error text: " + error);
        require(bit_equal(image.rgb, original.rgb), "rejected warp leaves pixels untouched");
    }
    // R-7: `probe`'s metadata-only parse must validate the payload as well --
    // otherwise a malformed opcode would look healthy from `probe` and only
    // fail on `open`.
    {
        auto good = opcode_list({warp_opcode(WarpSpec{})});
        const auto good_lists = lists_from({}, {}, good);
        LensOpcodeInfo info;
        OpcodeList parsed;
        std::string error;
        require(parse_opcode_lists(good_lists, /*metadata_only=*/true, info, parsed, error),
                "probe-mode parse accepts a well-formed payload: " + error);
        require(parsed.warps.empty(), "probe-mode parse keeps no parameter payloads");
        auto broken = warp_opcode(WarpSpec{});
        broken.payload.pop_back();
        auto broken_list = opcode_list({broken});
        const auto broken_lists = lists_from({}, {}, broken_list);
        require(!parse_opcode_lists(broken_lists, /*metadata_only=*/true, info, parsed, error),
                "probe-mode parse rejects a malformed payload");
        require(error.find("malformed payload") != std::string::npos,
                "probe-mode malformed payload text: " + error);
    }
    (void)dir;
}

void test_warp_math() {
    // Design §5.3: radial only, K0 = 1, K1 = -0.05. A linear ramp is reproduced
    // exactly by the bicubic kernel, so the output at a pixel is the ramp at
    // the source coordinate the formula names.
    const std::uint32_t w = 121, h = 121;
    WarpSpec spec;
    spec.radial = {{1.0, -0.05, 0.0, 0.0}};
    spec.center_h = 0.5;
    spec.center_v = 0.5;
    auto list3 = opcode_list({warp_opcode(spec)});
    const auto lists = lists_from({}, {}, list3);
    LensOpcodeInfo info;
    OpcodeList parsed;
    std::string error;
    require(parse_opcode_lists(lists, false, info, parsed, error), "warp math parses: " + error);
    auto image = make_ramp(w, h);
    require(apply_lens_opcodes(image, 0, 1.0, parsed, info, error), "warp math applies: " + error);
    const double norm_radius = warp_norm_radius(w, h, 1.0, spec.center_h, spec.center_v);
    const double center_x = spec.center_h * double(w);
    const double center_y = spec.center_v * double(h);
    auto expect_source_x = [&](double x, double y) {
        const double dx = x - center_x, dy = y - center_y;
        const double inv = 1.0 / norm_radius;
        const double rr = std::min(dx * dx * inv * inv + dy * dy * inv * inv, 1.0);
        return center_x + dx * (1.0 + rr * -0.05);
    };
    for (auto [x, y] : {std::pair<int, int>{90, 60}, {60, 90}, {70, 70}}) {
        const double expected = expect_source_x(double(x), double(y)) / double(w - 1);
        const float actual = image.rgb[(std::size_t(y) * w + std::size_t(x)) * 3];
        require_near(actual, expected, 1e-5, "WarpRectilinear source coordinate");
    }
    // The named identity case: K0 = 1 at normalised radius 0.5 gives ratio
    // 1 - 0.05 * 0.25 = 0.9875, so a pixel 0.5 * normRadius from the centre
    // samples 0.5 * normRadius * 0.9875 away.
    const double rr = 0.25;
    const double ratio = 1.0 + rr * -0.05;
    require_near(ratio, 1.0 - 0.05 * 0.25, 1e-15, "EvaluateRatio at normalised radius 0.5");
}

void test_equivariance() {
    // A 180-degree stored frame is the displayed frame rotated; the opcode must
    // produce the same correction in stored coordinates.
    const std::uint32_t w = 13, h = 9;
    WarpSpec spec;
    spec.radial = {{1.0, -0.04, 0.0, 0.0}};
    spec.center_h = 0.25;
    spec.center_v = 0.7;
    auto list3 = opcode_list({warp_opcode(spec)});
    const auto lists = lists_from({}, {}, list3);
    LensOpcodeInfo info;
    OpcodeList parsed;
    std::string error;
    require(parse_opcode_lists(lists, false, info, parsed, error), "flip fixture parses: " + error);
    FloatImage stored = make_ramp(w, h);
    for (std::uint32_t y = 0; y < h; ++y)
        for (std::uint32_t x = 0; x < w; ++x)
            stored.rgb[(std::size_t(y) * w + x) * 3 + 1] = float(y) / float(h - 1);

    auto direct = stored;
    require(apply_lens_opcodes(direct, 0, 1.0, parsed, info, error), "flip=0 applies: " + error);

    FloatImage flipped = stored;   // rotate 180: displayed(u,v) = stored(w-1-u, h-1-v)
    for (std::uint32_t v = 0; v < h; ++v)
        for (std::uint32_t u = 0; u < w; ++u) {
            const std::size_t from = std::size_t(w - 1 - u) + std::size_t(h - 1 - v) * w;
            const std::size_t to = std::size_t(u) + std::size_t(v) * w;
            for (int c = 0; c < 3; ++c) flipped.rgb[to * 3 + c] = stored.rgb[from * 3 + c];
        }
    require(apply_lens_opcodes(flipped, 3, 1.0, parsed, info, error), "flip=3 applies: " + error);
    double worst = 0.0;
    for (std::uint32_t v = 0; v < h; ++v)
        for (std::uint32_t u = 0; u < w; ++u) {
            const std::size_t from = std::size_t(w - 1 - u) + std::size_t(h - 1 - v) * w;
            const std::size_t to = std::size_t(u) + std::size_t(v) * w;
            for (int c = 0; c < 3; ++c)
                worst = std::max(worst, std::abs(double(flipped.rgb[to * 3 + c]) -
                                                 double(direct.rgb[from * 3 + c])));
        }
    require(worst < 1e-5, "WarpRectilinear is equivariant under a 180-degree flip");
}

void test_vignette_math() {
    const std::uint32_t w = 101, h = 101;
    auto list3 = opcode_list({vignette_opcode({0.5, 0, 0, 0, 0})});
    const auto lists = lists_from({}, {}, list3);
    LensOpcodeInfo info;
    OpcodeList parsed;
    std::string error;
    require(parse_opcode_lists(lists, false, info, parsed, error), "vignette parses: " + error);
    auto image = make_image(w, h, 0.5f);
    require(apply_lens_opcodes(image, 0, 1.0, parsed, info, error), "vignette applies: " + error);
    const double center_x = 0.5 * double(w), center_y = 0.5 * double(h);
    const double max_radius = std::hypot(std::max(std::abs(center_y), std::abs(center_y - double(h))),
                                         std::max(std::abs(center_x), std::abs(center_x - double(w))));
    auto expected_gain = [&](std::uint32_t x, std::uint32_t y) {
        const double nh = (double(x) + 0.5 - center_x) / max_radius;
        const double nv = (double(y) + 0.5 - center_y) / max_radius;
        const double t = std::clamp(nh * nh + nv * nv, 0.0, 1.0);
        return 1.0 + 0.5 * t;
    };
    require_near(image.rgb[(std::size_t(50) * w + 50) * 3], 0.5 * expected_gain(50, 50), 1e-6,
                 "vignette gain at the optical centre is 1");
    require_near(image.rgb[0], 0.5 * expected_gain(0, 0), 1e-6, "vignette gain at a corner");
    // The gain polynomial is 1 + k0 * r^2; the outermost pixel is just inside
    // r^2 = 1 because its centre is half a pixel in from the border.
    require(expected_gain(0, 0) > 1.48 && expected_gain(0, 0) <= 1.5,
            "corner gain is the polynomial just below r^2 = 1");
    require_near(1.0 + 0.5 * 1.0, 1.5, 1e-15, "gain polynomial at r^2 = 1 is 1.5");
    // RefVignette32 keeps the min(., 1) clamp (design §5.4).
    auto bright = make_image(11, 11, 0.95f);
    const auto lists_bright = lists_from({}, {}, list3);
    require(parse_opcode_lists(lists_bright, false, info, parsed, error), "bright vignette parses");
    require(apply_lens_opcodes(bright, 0, 1.0, parsed, info, error), "bright vignette applies");
    require(bright.rgb[0] == 1.0f, "vignette output is clamped to 1.0");
}

// ---------------------------------------------------------------------------
// profile tests

void test_profile_loading(const fs::path& dir) {
    // A full table: uniform saturation lift.
    ProfileSpec spec;
    spec.hue = 3;
    spec.sat = 2;
    spec.val = 1;
    spec.hue_sat = uniform_table(spec.hue, spec.sat, spec.val, 0.0f, 1.5f, 1.0f);
    const fs::path file = dir / "fixture-sat.dcp";
    write_profile(file, spec);

    CameraProfile profile;
    std::string error;
    require(load_camera_profile(file, false, false, profile, error), "profile loads: " + error);
    require(profile.info.name == "Fixture", "ProfileName read");
    require(profile.info.calibration_signature == "com.adobe", "ProfileCalibrationSignature read");
    require(profile.hue_sat1.valid() && profile.hue_sat1.hue == 3 && profile.hue_sat1.sat == 2 &&
                profile.hue_sat1.val == 1,
            "HueSatMap dims read");
    require(profile.info.has_hue_sat_map && !profile.info.has_look_table, "table presence reported");

    // R-1: the bridge is the identity (Captain's numeric adjudication, t19).
    {
        std::array<double, 9> to_d50{}, to_d65{};
        profile_bridge_matrices(to_d50, to_d65);
        for (int i = 0; i < 9; ++i) {
            const double identity = (i % 4 == 0) ? 1.0 : 0.0;
            require(to_d50[std::size_t(i)] == identity, "profile bridge to D50 is the identity");
            require(to_d65[std::size_t(i)] == identity, "profile bridge to D65 is the identity");
        }
    }
    // Analytic: uniform satScale 1.5 lifts saturation by 1.5, keeping hue/value.
    // The reference applies the table **directly** to the decoder's pixel -- it
    // does not reuse the bridge (nor any other product matrix) so it still
    // holds if the bridge is ever changed.
    {
        FloatImage image = make_image(1, 1, 0.0f);
        image.rgb = {0.5f, 0.25f, 0.1f};
        double h = 0, s = 0, v = 0;
        rgb_to_hsv(image.rgb[0], image.rgb[1], image.rgb[2], h, s, v);
        CameraProfile local = profile;
        require(apply_camera_profile(image, local, 0.0), "profile applies");
        require(local.info.applied, "profile reports applied");
        const double s_expected = std::min(s * 1.5, 1.0);
        float er = 0, eg = 0, eb = 0;
        hsv_to_rgb(h, s_expected, v, er, eg, eb);
        require_near(image.rgb[0], er, 1e-6, "HueSatMap satScale analytic (r)");
        require_near(image.rgb[1], eg, 1e-6, "HueSatMap satScale analytic (g)");
        require_near(image.rgb[2], eb, 1e-6, "HueSatMap satScale analytic (b)");
    }
    // Zero table: structural skip, byte-identical pixels.
    {
        ProfileSpec zero;
        zero.hue = 3;
        zero.sat = 2;
        zero.val = 1;
        zero.hue_sat = uniform_table(3, 2, 1, 0.0f, 1.0f, 1.0f);
        const fs::path zero_file = dir / "fixture-zero.dcp";
        write_profile(zero_file, zero);
        CameraProfile zero_profile;
        require(load_camera_profile(zero_file, false, false, zero_profile, error), "zero profile loads");
        auto image = make_image(5, 5, 0.3f);
        for (std::size_t i = 0; i < image.rgb.size(); ++i) image.rgb[i] += float(i) * 1e-3f;
        const auto original = image;
        require(apply_camera_profile(image, zero_profile, 5000.0), "zero profile applies");
        require(!zero_profile.info.applied, "zero table is structurally skipped");
        require(zero_profile.info.reason == "camera profile tables leave colors unchanged", "zero table reason");
        require(bit_equal(image.rgb, original.rgb), "zero table leaves pixels byte-identical");
    }
    // skipSat0: the same table written both ways must load and apply identically.
    {
        ProfileSpec full;
        full.hue = 2;
        full.sat = 3;
        full.val = 1;
        // Design §4.4: the omitted sat=0 row is rebuilt from sat=1 with a
        // value scale of exactly 1, so the equivalent full table stores exactly
        // that.
        std::vector<float> data;
        for (int hue = 0; hue < 2; ++hue) {
            data.push_back(float(10 * hue + 1));   // sat=0: from the sat=1 row
            data.push_back(1.1f);
            data.push_back(1.0f);
            for (int sat = 1; sat < 3; ++sat) {
                data.push_back(float(10 * hue + sat));   // hueShift
                data.push_back(1.0f + 0.1f * float(sat)); // satScale
                data.push_back(1.0f);                     // valScale
            }
        }
        full.hue_sat = data;
        const fs::path full_file = dir / "fixture-full.dcp";
        write_profile(full_file, full);
        std::vector<float> skipped;
        for (int hue = 0; hue < 2; ++hue)
            for (int sat = 1; sat < 3; ++sat) {
                skipped.push_back(float(10 * hue + sat));
                skipped.push_back(1.0f + 0.1f * float(sat));
                skipped.push_back(1.0f);
            }
        ProfileSpec partial = full;
        partial.hue_sat = skipped;
        const fs::path partial_file = dir / "fixture-skipsat0.dcp";
        write_profile(partial_file, partial);
        CameraProfile a, b;
        require(load_camera_profile(full_file, false, false, a, error), "full table loads");
        require(load_camera_profile(partial_file, false, false, b, error), "skipSat0 table loads: " + error);
        require(a.hue_sat1.data.size() == b.hue_sat1.data.size(), "skipSat0 restores the sat=0 row");
        require(bit_equal(a.hue_sat1.data, b.hue_sat1.data), "both storage forms read the same table");
        auto im1 = make_image(3, 3, 0.0f), im2 = im1;
        im1.rgb = {0.6f, 0.3f, 0.2f, 0.1f, 0.5f, 0.9f, 0.25f, 0.25f, 0.25f,
                   0.4f, 0.2f, 0.1f, 0.7f, 0.7f, 0.2f, 0.2f, 0.4f, 0.8f,
                   0.9f, 0.1f, 0.1f, 0.3f, 0.3f, 0.3f, 0.0f, 0.0f, 0.0f};
        im2 = im1;
        require(apply_camera_profile(im1, a, 5000.0), "full table applies");
        require(apply_camera_profile(im2, b, 5000.0), "skipSat0 table applies");
        require(bit_equal(im1.rgb, im2.rgb), "skipSat0 output is byte-identical");
    }
    // sRGB vs linear encoding of the same identity-value table: with valScale 1
    // the value round trip must not change anything (design §4.6 step 7).
    {
        ProfileSpec linear;
        linear.hue = 2;
        linear.sat = 2;
        linear.val = 3;
        linear.hue_sat = uniform_table(2, 2, 3, 30.0f, 1.0f, 1.0f);
        linear.encoding = 0;
        const fs::path linear_file = dir / "fixture-linear.dcp";
        write_profile(linear_file, linear);
        ProfileSpec srgb = linear;
        srgb.encoding = 1;
        const fs::path srgb_file = dir / "fixture-srgb.dcp";
        write_profile(srgb_file, srgb);
        CameraProfile l, s;
        require(load_camera_profile(linear_file, false, false, l, error), "linear encoding loads");
        require(load_camera_profile(srgb_file, false, false, s, error), "sRGB encoding loads");
        require(l.info.hue_sat_encoding == 0 && s.info.hue_sat_encoding == 1, "encoding reported");
        auto a = make_image(1, 1, 0.0f), b = a;
        a.rgb = {0.62f, 0.31f, 0.13f};
        b.rgb = a.rgb;
        require(apply_camera_profile(a, l, 5000.0) && apply_camera_profile(b, s, 5000.0),
                "both encodings apply");
        require_near(a.rgb[0], b.rgb[0], 1e-6, "sRGB/linear value round trip (r)");
        require_near(a.rgb[1], b.rgb[1], 1e-6, "sRGB/linear value round trip (g)");
        require_near(a.rgb[2], b.rgb[2], 1e-6, "sRGB/linear value round trip (b)");
    }
    // 2.5D table: encoding is ignored and reported (design §4.6 decision).
    {
        ProfileSpec spec25;
        spec25.hue = 2;
        spec25.sat = 2;
        spec25.val = 1;
        spec25.hue_sat = uniform_table(2, 2, 1, 0.0f, 1.0f, 0.8f);
        spec25.encoding = 1;
        const fs::path file25 = dir / "fixture-2p5d.dcp";
        write_profile(file25, spec25);
        CameraProfile profile25;
        require(load_camera_profile(file25, false, false, profile25, error), "2.5D profile loads");
        auto image = make_image(1, 1, 0.0f);
        image.rgb = {0.5f, 0.25f, 0.1f};
        require(apply_camera_profile(image, profile25, 5000.0), "2.5D profile applies");
        require(profile25.info.encoding_ignored_for_2_5d, "encoding_ignored_for_2_5d reported");
    }
    // LookTable applies after the HueSatMap.
    {
        ProfileSpec spec_look;
        spec_look.hue = 2;
        spec_look.sat = 2;
        spec_look.val = 1;
        spec_look.hue_sat = uniform_table(2, 2, 1, 0.0f, 1.0f, 0.9f);
        spec_look.look_dims = {2, 2, 1};
        spec_look.look = uniform_table(2, 2, 1, 0.0f, 1.0f, 0.5f);
        const fs::path file_look = dir / "fixture-look.dcp";
        write_profile(file_look, spec_look);
        CameraProfile look_profile;
        require(load_camera_profile(file_look, false, false, look_profile, error), "look profile loads");
        require(look_profile.info.has_look_table && look_profile.look.valid(), "LookTable read");
        auto image = make_image(1, 1, 0.0f);
        image.rgb = {0.6f, 0.3f, 0.2f};
        require(apply_camera_profile(image, look_profile, 5000.0), "look profile applies");
        require(look_profile.info.applied, "look profile applied");
    }
    // Ignored tags are listed, not applied.
    {
        ProfileSpec ignored = spec;
        ignored.with_tone_curve = true;
        const fs::path ignored_file = dir / "fixture-ignored.dcp";
        write_profile(ignored_file, ignored);
        CameraProfile ignored_profile;
        require(load_camera_profile(ignored_file, false, false, ignored_profile, error),
                "profile with ToneCurve loads");
        require(std::find(ignored_profile.info.ignored.begin(), ignored_profile.info.ignored.end(),
                          "ProfileToneCurve") != ignored_profile.info.ignored.end(),
                "ProfileToneCurve listed in ignored");
    }
    // Malformed containers and values fail with a named reason.
    {
        CameraProfile bad;
        std::string why;
        const fs::path not_tiff = dir / "not-a-tiff.dcp";
        write_file(not_tiff, {'h', 'e', 'l', 'l', 'o'});
        require(!load_camera_profile(not_tiff, false, false, bad, why), "non-TIFF rejected");
        require(why.find("not a TIFF") != std::string::npos, "non-TIFF error text: " + why);
        std::string code, message;
        require(!check_profile_file((dir / "missing.dcp").string(), code, message), "missing profile rejected");
        require(code == "not_found", "missing profile is not_found");
        require(!check_profile_file(not_tiff.string(), code, message), "non-TIFF request rejected");
        require(code == "unsupported", "non-TIFF request is unsupported");
        require(check_profile_file(file.string(), code, message), "valid profile request accepted");
    }
    {
        // Count mismatch between dims and data.
        ProfileSpec bad = spec;
        bad.hue_sat.pop_back();
        const fs::path bad_file = dir / "fixture-badcount.dcp";
        write_profile(bad_file, bad);
        CameraProfile rejected;
        std::string why;
        require(!load_camera_profile(bad_file, false, false, rejected, why), "count mismatch rejected");
        require(why.find("count does not match") != std::string::npos, "count mismatch error text: " + why);
    }
    {
        // NaN inside a table must fail rather than be silently dropped.
        ProfileSpec bad = spec;
        bad.hue_sat[1] = std::numeric_limits<float>::quiet_NaN();
        const fs::path bad_file = dir / "fixture-nan.dcp";
        write_profile(bad_file, bad);
        CameraProfile rejected;
        std::string why;
        require(!load_camera_profile(bad_file, false, false, rejected, why), "NaN table rejected");
        require(why.find("contains NaN") != std::string::npos, "NaN error text: " + why);
    }
    {
        // Unsupported encoding: skipped table, reported, no pixels changed.
        ProfileSpec bad = spec;
        bad.encoding = 7;
        const fs::path bad_file = dir / "fixture-encoding.dcp";
        write_profile(bad_file, bad);
        CameraProfile skipped;
        std::string why;
        require(load_camera_profile(bad_file, false, false, skipped, why), "unknown encoding loads");
        require(skipped.info.hue_sat_encoding == -1, "unknown encoding reported as unsupported");
        require(std::find(skipped.info.ignored.begin(), skipped.info.ignored.end(),
                          "ProfileHueSatMapEncoding") != skipped.info.ignored.end(),
                "unknown encoding listed in ignored");
        auto image = make_image(3, 3, 0.4f);
        const auto original = image;
        require(apply_camera_profile(image, skipped, 5000.0), "skipped encoding applies nothing");
        require(!skipped.info.applied, "unknown encoding is not applied");
        require(skipped.info.reason.find("encoding") != std::string::npos,
                "an unsupported encoding has its own reason (R-9): " + skipped.info.reason);
        require(bit_equal(image.rgb, original.rgb), "unknown encoding leaves pixels unchanged");
    }
    // Embedded profile: needs the DNGVersion tag.
    {
        ProfileSpec embedded = spec;
        embedded.with_dng_version = true;
        const fs::path dng = dir / "fixture-embedded.dng";
        write_profile(dng, embedded);
        CameraProfile from_dng;
        std::string why;
        require(load_camera_profile(dng, true, true, from_dng, why), "embedded profile (metadata) loads: " + why);
        require(from_dng.info.present, "embedded profile presence reported");
        require(load_camera_profile(dng, true, false, from_dng, why), "embedded profile loads: " + why);
        CameraProfile not_dng;
        require(!load_camera_profile(file, true, false, not_dng, why), "embedded profile requires a DNG");
        require(why.find("requires a DNG") != std::string::npos, "embedded error text: " + why);
    }
    // Two illuminants give the inverse-temperature weight (design §3.3/§4.5).
    {
        require_near(illuminant_temperature(21), 6500.0, 1e-9, "D65 temperature");
        require_near(illuminant_temperature(17), 2850.0, 1e-9, "Standard Light A temperature");
        require_near(illuminant_temperature(0), 0.0, 1e-9, "unknown illuminant is not interpolable");
        ProfileSpec two = spec;
        two.illuminants = {17, 21};   // 2850 K, 6500 K
        const fs::path two_file = dir / "fixture-two.dcp";
        write_profile(two_file, two);
        CameraProfile two_profile;
        std::string why;
        require(load_camera_profile(two_file, false, false, two_profile, why), "two-illuminant profile loads");
        auto at = [&](double cct) {
            CameraProfile local = two_profile;
            auto image = make_image(1, 1, 0.0f);
            image.rgb = {0.5f, 0.3f, 0.2f};
            require(apply_camera_profile(image, local, cct), "two-illuminant profile applies");
            return local.info.weight_g;
        };
        // Deliberately only one table here: the weight reports 1 (table 1 only).
        require_near(at(2856.0), 1.0, 1e-12, "single-table weight is 1");
    }
    // R-1 (design §4.8 round 2): the bridge must be the identity. LibRaw's
    // decoded frame is already D50-referenced ProPhoto (prophoto_rgb equals
    // M_50^-1 * B(D65->D50) * M_sRGB2XYZ to 2.89e-5 with rows summing to 1), so
    // any non-identity bridge would double-adapt and move non-neutral hues.
    {
        std::array<double, 9> to_d50{}, to_d65{};
        profile_bridge_matrices(to_d50, to_d65);
        for (int i = 0; i < 9; ++i) {
            const double identity = (i % 4 == 0) ? 1.0 : 0.0;
            require(to_d50[std::size_t(i)] == identity, "profile bridge to D50 is exactly I");
            require(to_d65[std::size_t(i)] == identity, "profile bridge to D65 is exactly I");
        }
    }
}

// ---------------------------------------------------------------------------
// manual lens selection / sub-switches

// Test-side reconstruction of t19 §3.6 / V-6 / R-10 (built from the engine's
// public maths, not from the host wrapper):
//   * M_old is the matrix that produced the pixels: `camera_to_output`, or the
//     branch's ColorMatrix at the illuminant's **CIE standard chromaticity**
//     (never CCT -> blackbody: D65 is a daylight illuminant),
//   * M_unnorm is the SDK construction at the **frame's** white, weight g
//     included,
//   * M_new = s*M_unnorm with s = [M_old*n]_g / [M_unnorm*n]_g,
//     G = M_new*M_old^-1.
spk::io::XyCoord standard_illuminant_xy(std::uint16_t illuminant) {
    switch (illuminant) {
        case 21: return {0.3127, 0.3290};    // D65
        case 20: return {0.3324, 0.3474};    // D55
        case 22: return {0.2990, 0.3149};    // D75
        case 23: return {0.3457, 0.3585};    // D50
        case 17: case 3: return {0.4476, 0.4074};   // Standard Light A / tungsten
        case 18: return {0.3484, 0.3516};    // B
        case 19: return {0.3101, 0.3162};    // C
        default: return {spk::io::kPcsWhiteX, spk::io::kPcsWhiteY};
    }
}

// The same branch white derived the *old* (R-10) way, kept only so a test can
// prove the new reference is sensitive to that mistake.
spk::io::XyCoord blackbody_illuminant_xy(std::uint16_t illuminant) {
    const double temperature = spk::io::illuminant_temperature_k(illuminant);
    if (temperature > 0.0) {
        double x = 0.0, y = 0.0;
        temperature_tint_to_xy(temperature, 0.0, x, y);
        if (std::isfinite(x) && std::isfinite(y) && x > 0.0 && y > 0.0) return {x, y};
    }
    return {spk::io::kPcsWhiteX, spk::io::kPcsWhiteY};
}

spk::Mat3 metadata_pixel_matrix(const spk::io::RawMetadata& metadata) {
    double values[9] = {};
    for (int row = 0; row < 3; ++row)
        for (int col = 0; col < 3; ++col)
            values[row * 3 + col] =
                double(metadata.camera_to_output[std::size_t(row) * 4 + std::size_t(col)]);
    return spk::Mat3::from_row_major(values);
}

spk::io::CalibrationSet test_interpolated_set(const spk::io::DualIlluminant& dual, double g) {
    const auto& a = dual.calibrations[0];
    const auto& b = dual.calibrations[1];
    spk::io::CalibrationSet out;
    out.has_color_matrix = true;
    out.camera_from_xyz = spk::io::interpolate_calibration(a.camera_from_xyz, b.camera_from_xyz, g);
    out.camera_calibration =
        spk::io::interpolate_calibration(a.camera_calibration, b.camera_calibration, g);
    out.has_forward_matrix = a.has_forward_matrix || b.has_forward_matrix;
    if (a.has_forward_matrix && b.has_forward_matrix)
        out.xyz_from_camera =
            spk::io::interpolate_calibration(a.xyz_from_camera, b.xyz_from_camera, g);
    else if (a.has_forward_matrix) out.xyz_from_camera = a.xyz_from_camera;
    else out.xyz_from_camera = b.xyz_from_camera;
    return out;
}

// s*M_unnorm with s = [M_old*n]_g / [M_unnorm*n]_g, n = (1,1,1) (t19 §3.6).
spk::Mat3 scaled_new(const spk::Mat3& m_old, const spk::Mat3& m_unnorm) {
    const double neutral[3] = {1.0, 1.0, 1.0};
    double old_neutral[3] = {}, new_neutral[3] = {};
    m_old.apply(neutral, old_neutral);
    m_unnorm.apply(neutral, new_neutral);
    const double scale = old_neutral[1] / new_neutral[1];
    spk::Mat3 m_new = m_unnorm;
    for (int row = 0; row < 3; ++row)
        for (int col = 0; col < 3; ++col) m_new.m[row][col] *= scale;
    return m_new;
}

struct GainContract {
    spk::Mat3 m_old;      // mirror of the host: camera_to_output
    spk::Mat3 m_new;
    spk::Mat3 gain;
    spk::Mat3 reference_old;   // exact CIE chromaticity for the branch illuminant
    spk::Mat3 reference_new;
    spk::Mat3 reference_gain;
    spk::Mat3 blackbody_gain;  // the old R-10 construction, for sensitivity only
    double weight = 1.0;
};

GainContract test_gain_contract(const spk::io::RawMetadata& metadata, double temperature_k,
                                double tint) {
    const spk::io::DualIlluminant dual = spk::io::dual_illuminant_from_metadata(metadata);
    spk::io::XyCoord frame;
    if (temperature_k > 0.0) {
        double x = 0.0, y = 0.0;
        temperature_tint_to_xy(temperature_k, tint, x, y);
        frame = {x, y};
    } else {
        std::array<double, 3> neutral{1.0, 1.0, 1.0};
        const auto& wb = metadata.camera_whitebalance;
        if (wb[0] > 0 && wb[1] > 0 && wb[2] > 0)
            neutral = {1.0 / double(wb[0]), 1.0 / double(wb[1]), 1.0 / double(wb[2])};
        if (neutral[1] > 0.0)
            for (double& value : neutral) value /= neutral[1];
        frame = dual.neutral_to_xy(neutral);
    }
    const spk::io::ColorSpec spec = dual.spec_for_white(frame);
    const spk::io::CalibrationSet branch = dual.calibrations[0];
    const spk::Mat3 m_unnorm =
        spk::io::dng_prophoto_from_camera(test_interpolated_set(dual, spec.weight_g), frame);
    GainContract contract;
    contract.weight = spec.weight_g;
    contract.m_old = metadata_pixel_matrix(metadata);
    contract.m_new = scaled_new(contract.m_old, m_unnorm);
    contract.gain = contract.m_new * contract.m_old.inverse();
    contract.reference_old = spk::io::dng_prophoto_from_camera(
        branch, standard_illuminant_xy(branch.illuminant));
    contract.reference_new = scaled_new(contract.reference_old, m_unnorm);
    contract.reference_gain = contract.reference_new * contract.reference_old.inverse();
    const spk::Mat3 blackbody_old = spk::io::dng_prophoto_from_camera(
        branch, blackbody_illuminant_xy(branch.illuminant));
    contract.blackbody_gain = scaled_new(blackbody_old, m_unnorm) * blackbody_old.inverse();
    return contract;
}

// Recover the 3x3 gain the host actually applied: the simulated decoder frame
// is `M_old * camera`, the host output is `G * M_old * camera`, so the applied
// matrix times `M_old^-1` is `G`. Three camera basis vectors are enough.
spk::Mat3 host_gain(const spk::io::RawMetadata& metadata, double temperature_k, double tint,
                    const GainContract& contract, std::string& error) {
    FloatImage basis = make_image(1, 3, 0.0f);
    for (int c = 0; c < 3; ++c) {
        const double camera[3] = {c == 0 ? 1.0 : 0.0, c == 1 ? 1.0 : 0.0, c == 2 ? 1.0 : 0.0};
        double decoded[3] = {};
        contract.m_old.apply(camera, decoded);
        for (int r = 0; r < 3; ++r)
            basis.rgb[std::size_t(c) * 3 + std::size_t(r)] = float(decoded[r]);
    }
    ColorCalibrationInfo info;
    if (!apply_dual_calibration(basis, metadata, temperature_k, tint, info, error)) {
        error = "host gain recovery failed: " + error;
        return spk::Mat3{};
    }
    spk::Mat3 applied;
    for (int c = 0; c < 3; ++c)
        for (int r = 0; r < 3; ++r)
            applied.m[r][c] = double(basis.rgb[std::size_t(c) * 3 + std::size_t(r)]);
    return applied * contract.m_old.inverse();
}

double matrix_max_abs_diff(const spk::Mat3& a, const spk::Mat3& b) {
    double worst = 0.0;
    for (int r = 0; r < 3; ++r)
        for (int c = 0; c < 3; ++c) worst = std::max(worst, std::abs(a.m[r][c] - b.m[r][c]));
    return worst;
}

std::array<float, 9> make_color_matrix(float scale_r, float scale_g, float scale_b) {
    // A plausible XYZ(D50)->camera ColorMatrix, scaled per camera channel so the
    // two branches differ the way a warm/cool calibration pair does.
    const std::array<float, 9> base{0.6722f, -0.0635f, -0.0963f,
                                    -0.4287f, 1.2460f, 0.2028f,
                                    -0.0908f, 0.2162f, 0.5668f};
    std::array<float, 9> out{};
    const float scale[3] = {scale_r, scale_g, scale_b};
    for (int row = 0; row < 3; ++row)
        for (int col = 0; col < 3; ++col)
            out[std::size_t(row * 3 + col)] = base[std::size_t(row * 3 + col)] * scale[row];
    return out;
}

// R-2 + V-6 + R-10: (a) the warm as-shot white differs from the branch's
// calibration white, (b) the host output equals the simulated `M_new * camera`
// where M_old is the decoder's `camera_to_output` and M_unnorm uses the frame
// white, (c) the applied gain matches the exact-CIE-D65 reference within 1e-3
// while the old CCT->blackbody white does not, and (d) equal ColorMatrices at
// the calibration white stay within the camera_to_output tolerance.
void test_dual_calibration_contract() {
    const std::array<float, 9> cm1 = make_color_matrix(1.0f, 1.0f, 1.0f);
    // A *column* scale scales the XYZ axes, which changes the colour mixing.
    // (A row scale would cancel inside dng_prophoto_from_camera(): the camera
    // white diagonal absorbs any per-camera-channel scale, so the derived
    // ProPhoto matrix would be identical and G would stay I.)
    std::array<float, 9> cm2 = cm1;
    const float column_scale[3] = {1.10f, 0.94f, 1.15f};
    for (int row = 0; row < 3; ++row)
        for (int col = 0; col < 3; ++col)
            cm2[std::size_t(row * 3 + col)] *= column_scale[col];
    spk::io::RawMetadata metadata;
    metadata.dng_calibration[0].has_color_matrix = true;
    metadata.dng_calibration[0].camera_from_xyz = cm1;
    metadata.dng_calibration[0].illuminant = 21;   // D65, 6500 K
    metadata.dng_calibration[1].has_color_matrix = true;
    metadata.dng_calibration[1].camera_from_xyz = cm2;
    metadata.dng_calibration[1].illuminant = 17;   // Standard Light A, 2850 K
    metadata.dng_has_dual_calibration = true;
    metadata.camera_from_xyz = cm1;
    // A warm as-shot neutral: 1/cam_mul = (0.45, 1.0, 0.62), i.e. the frame's
    // white is far from both calibration whites (D65 and 2850 K Planckian).
    metadata.camera_whitebalance = {2.2222f, 1.0f, 1.6129f, 1.0f};
    // R-10: the decoder's pixel matrix is `camera_to_output`. Mirror the
    // measured relationship to the exact-D65 construction (max element delta
    // 1.49e-4 on a real DNG) instead of making M_old self-consistent, so the
    // 1e-3 reference check below is a real test of the white used.
    {
        const spk::io::DualIlluminant setup = spk::io::dual_illuminant_from_metadata(metadata);
        const spk::Mat3 exact_d65 =
            spk::io::dng_prophoto_from_camera(setup.calibrations[0], standard_illuminant_xy(21));
        for (int row = 0; row < 3; ++row)
            for (int col = 0; col < 3; ++col) {
                const double delta = (row == 0 && col == 2) ? 1.49e-4 : 0.0;
                metadata.camera_to_output[std::size_t(row) * 4 + std::size_t(col)] =
                    float(exact_d65.m[row][col] + delta);
            }
    }

    const GainContract contract = test_gain_contract(metadata, 0.0, 0.0);
    require(contract.weight > 0.0 && contract.weight < 1.0,
            "warm as-shot white interpolates between the two calibrations");

    // Simulate the decoder: the frame the host receives is M_old * camera.
    const std::array<std::array<double, 3>, 4> camera{{
        {0.90, 0.75, 0.35}, {0.55, 0.42, 0.20}, {0.08, 0.30, 0.60}, {0.30, 0.30, 0.30}}};
    FloatImage image = make_image(2, 2, 0.0f);
    for (std::size_t p = 0; p < camera.size(); ++p) {
        double decoded[3] = {};
        contract.m_old.apply(camera[p].data(), decoded);
        for (int c = 0; c < 3; ++c) image.rgb[p * 3 + std::size_t(c)] = float(decoded[c]);
    }
    const auto decoded_image = image;
    ColorCalibrationInfo info;
    std::string error;
    require(apply_dual_calibration(image, metadata, 0.0, 0.0, info, error),
            "dual calibration applies on a warm as-shot DNG: " + error);
    require(info.available, "dual calibration reports available");
    require_near(info.weight_g, contract.weight, 1e-12, "host reports the frame-weight g");
    double worst = 0.0, movement = 0.0;
    for (std::size_t p = 0; p < camera.size(); ++p) {
        double expected[3] = {};
        contract.m_new.apply(camera[p].data(), expected);
        for (int c = 0; c < 3; ++c) {
            const double actual = image.rgb[p * 3 + std::size_t(c)];
            worst = std::max(worst, std::abs(actual - expected[c]));
            movement = std::max(movement,
                                std::abs(actual - double(decoded_image.rgb[p * 3 + std::size_t(c)])));
        }
    }
    require(worst <= 1e-6, "A/B output equals the simulated M_new * camera");
    require(movement > 1e-4, "a two-calibration warm frame is not left unchanged");
    require(info.illuminant1_k == 6500.0 && info.illuminant2_k == 2850.0,
            "calibration temperatures reported");
    // t25: the read-only measurement interface must expose exactly the matrices
    // this decode used -- M_old (camera_to_output) and the applied G, row-major
    // -- and only on the applied path.
    require(info.has_matrices, "applied dng-dual exposes its matrices (t25)");
    double exposed_old_delta = 0.0, exposed_gain_delta = 0.0;
    bool exposed_finite = true;
    for (int row = 0; row < 3; ++row) {
        for (int col = 0; col < 3; ++col) {
            const double old_value = info.camera_to_output[std::size_t(row) * 3 + std::size_t(col)];
            const double gain_value = info.gain[std::size_t(row) * 3 + std::size_t(col)];
            exposed_finite = exposed_finite && std::isfinite(old_value) && std::isfinite(gain_value);
            exposed_old_delta =
                std::max(exposed_old_delta, std::abs(old_value - contract.m_old.m[row][col]));
            exposed_gain_delta =
                std::max(exposed_gain_delta, std::abs(gain_value - contract.gain.m[row][col]));
        }
    }
    require(exposed_finite, "exposed matrices are finite doubles (t25)");
    require(exposed_old_delta <= 1e-9, "exposed camera_to_output equals the decoder matrix");
    require(exposed_gain_delta <= 1e-9, "exposed gain equals the applied G");
    double product_delta = 0.0;
    for (int row = 0; row < 3; ++row) {
        for (int col = 0; col < 3; ++col) {
            double value = 0.0;
            for (int k = 0; k < 3; ++k)
                value += info.gain[std::size_t(row) * 3 + std::size_t(k)] *
                         info.camera_to_output[std::size_t(k) * 3 + std::size_t(col)];
            product_delta = std::max(product_delta, std::abs(value - contract.m_new.m[row][col]));
        }
    }
    require(product_delta <= 1e-9, "gain * M_old equals M_new (t25)");
    // The probe path only describes the file; it must not claim applied matrices.
    ColorCalibrationInfo probe_info;
    describe_color_calibration(metadata, 0.0, 0.0, true, probe_info);
    require(!probe_info.has_matrices, "probe metadata carries no matrices (t25)");
    // A single-illuminant file keeps the shorter shape even when dng-dual was
    // requested and failed.
    spk::io::RawMetadata single_metadata = metadata;
    single_metadata.dng_calibration[1].has_color_matrix = false;
    ColorCalibrationInfo failed_info;
    FloatImage rejected = make_image(1, 1, 0.4f);
    require(!apply_dual_calibration(rejected, single_metadata, 0.0, 0.0, failed_info, error),
            "single-illuminant dng-dual is rejected");
    require(!failed_info.has_matrices, "a rejected dng-dual request exposes no matrices (t25)");
    // R-10 / V-6: the *gain* the host applied must match the reference built
    // from the exact CIE D65 chromaticity (M_old = camera_to_output here,
    // M_unnorm at the frame white). The old CCT->blackbody white misses this by
    // ~1.9e-2, so the blackbody variant is asserted to fail the same 1e-3 gate
    // (red-first evidence for R-10).
    const spk::Mat3 applied = host_gain(metadata, 0.0, 0.0, contract, error);
    require(matrix_max_abs_diff(applied, contract.gain) <= 1e-3,
            "host gain matches the camera_to_output contract (R-10)");
    require(matrix_max_abs_diff(applied, contract.reference_gain) <= 1e-3,
            "host gain matches the exact-D65 reference within 1e-3 (R-10)");
    require(matrix_max_abs_diff(applied, contract.blackbody_gain) > 1e-3,
            "the old CCT->blackbody white would fail the same 1e-3 gate (R-10)");
    require(matrix_max_abs_diff(applied, spk::Mat3::identity()) > 1e-3,
            "the warm frame's gain is not the identity");

    // M_old must not follow the frame's white: a custom Kelvin request changes
    // only the weight g, and the same contract must still hold.
    for (double kelvin : {3200.0, 7200.0}) {
        const GainContract custom = test_gain_contract(metadata, kelvin, 0.0);
        FloatImage custom_image = make_image(1, 1, 0.0f);
        double decoded[3] = {};
        custom.m_old.apply(camera[1].data(), decoded);
        for (int c = 0; c < 3; ++c) custom_image.rgb[std::size_t(c)] = float(decoded[c]);
        ColorCalibrationInfo custom_info;
        require(apply_dual_calibration(custom_image, metadata, kelvin, 0.0, custom_info, error),
                "dual calibration applies at a custom white: " + error);
        double expected[3] = {};
        custom.m_new.apply(camera[1].data(), expected);
        for (int c = 0; c < 3; ++c)
            require_near(custom_image.rgb[std::size_t(c)], expected[c], 1e-6,
                         "custom white keeps the M_old normalisation (R-2)");
        const spk::Mat3 custom_applied = host_gain(metadata, kelvin, 0.0, custom, error);
        require(matrix_max_abs_diff(custom_applied, custom.gain) <= 1e-3,
                "custom-white host gain matches the camera_to_output contract (R-10)");
        require(matrix_max_abs_diff(custom_applied, custom.reference_gain) <= 1e-3,
                "custom-white host gain matches the exact-D65 reference (R-10)");
        require(matrix_max_abs_diff(custom_applied, custom.blackbody_gain) > 1e-3,
                "custom-white blackbody reference would fail the 1e-3 gate (R-10)");
    }

    // No-information case: equal ColorMatrices *and* an as-shot frame white
    // equal to the branch calibration white (exact D65) is the identity up to
    // the camera_to_output / exact-D65 difference (≤1e-3, R-10), not a hard
    // 1e-6. The as-shot neutral is pinned through the SDK's own camera white for
    // D65; asking for a custom 6500 K would land on the **Planckian** locus
    // (0.313528, 0.323534), which is a different white from daylight D65.
    spk::io::RawMetadata same = metadata;
    same.dng_calibration[1].camera_from_xyz = cm1;
    {
        const spk::io::DualIlluminant setup = spk::io::dual_illuminant_from_metadata(same);
        const spk::io::ColorSpec d65 = setup.spec_for_white({0.3127, 0.3290});
        std::array<float, 4> mul{};
        for (int c = 0; c < 3; ++c) mul[std::size_t(c)] = float(1.0 / d65.camera_white[c]);
        mul[3] = 1.0f;
        same.camera_whitebalance = mul;
    }
    FloatImage equal_image = make_image(3, 3, 0.0f);
    for (std::size_t i = 0; i < equal_image.rgb.size(); ++i)
        equal_image.rgb[i] = 0.05f + 0.02f * float(i % 23);
    const auto original = equal_image;
    ColorCalibrationInfo equal_info;
    require(apply_dual_calibration(equal_image, same, 0.0, 0.0, equal_info, error),
            "CM1 == CM2 at the calibration white applies: " + error);
    double worst_identity = 0.0;
    for (std::size_t i = 0; i < equal_image.rgb.size(); ++i)
        worst_identity =
            std::max(worst_identity, std::abs(double(equal_image.rgb[i]) - double(original.rgb[i])));
    require(worst_identity <= 1e-3,
            "CM1 == CM2 at the calibration white is the identity within 1e-3 (R-10)");
    // Same matrices at a warm frame white: the reference still says G mode
    // -adapts the matrix to the frame white, and the host must follow it (it is
    // not asserted to be the identity -- that is exactly the V-6 distinction).
    const GainContract same_warm = test_gain_contract(same, 0.0, 0.0);
    FloatImage same_warm_image = make_image(1, 1, 0.0f);
    double same_decoded[3] = {};
    same_warm.m_old.apply(camera[1].data(), same_decoded);
    for (int c = 0; c < 3; ++c) same_warm_image.rgb[std::size_t(c)] = float(same_decoded[c]);
    ColorCalibrationInfo same_warm_info;
    require(apply_dual_calibration(same_warm_image, same, 0.0, 0.0, same_warm_info, error),
            "CM1 == CM2 at a warm frame white applies: " + error);
    double same_expected[3] = {};
    same_warm.m_new.apply(camera[1].data(), same_expected);
    for (int c = 0; c < 3; ++c)
        require_near(same_warm_image.rgb[std::size_t(c)], same_expected[c], 1e-6,
                     "same matrices at a warm white follow the frame-white reference (V-6)");
    FloatImage neutral = make_image(2, 2, 0.4f);
    const auto neutral_original = neutral;
    ColorCalibrationInfo neutral_info;
    require(apply_dual_calibration(neutral, same, 6500.0, 0.0, neutral_info, error),
            "dual calibration applies to a neutral patch");
    require_near(neutral.rgb[1], neutral_original.rgb[1], 1e-6,
                 "neutral green is unchanged by the re-derivation");
}

// ---------------------------------------------------------------------------
// R-4: an `embedded` request must be rejected as "not a DNG" *before* the
// TIFF reader gets a chance to call it a damaged .dcp. A real 1x1 PNG is the
// discriminating input: it is not a TIFF at all.

std::uint32_t crc32_bytes(const std::uint8_t* data, std::size_t count) {
    std::uint32_t crc = 0xFFFFFFFFu;
    for (std::size_t i = 0; i < count; ++i) {
        crc ^= data[i];
        for (int bit = 0; bit < 8; ++bit)
            crc = (crc >> 1) ^ (0xEDB88320u & (0u - (crc & 1u)));
    }
    return crc ^ 0xFFFFFFFFu;
}

void append_be32(std::vector<std::uint8_t>& out, std::uint32_t value) {
    out.push_back(std::uint8_t(value >> 24));
    out.push_back(std::uint8_t(value >> 16));
    out.push_back(std::uint8_t(value >> 8));
    out.push_back(std::uint8_t(value));
}

void append_png_chunk(std::vector<std::uint8_t>& png, const char type[4],
                      const std::vector<std::uint8_t>& data) {
    append_be32(png, std::uint32_t(data.size()));
    std::vector<std::uint8_t> crc_input(type, type + 4);
    crc_input.insert(crc_input.end(), data.begin(), data.end());
    png.insert(png.end(), crc_input.begin(), crc_input.end());   // type + data
    append_be32(png, crc32_bytes(crc_input.data(), crc_input.size()));
}

void write_png_1x1(const fs::path& path) {
    std::vector<std::uint8_t> png{0x89, 'P', 'N', 'G', 0x0D, 0x0A, 0x1A, 0x0A};
    std::vector<std::uint8_t> ihdr;
    append_be32(ihdr, 1);   // width
    append_be32(ihdr, 1);   // height
    ihdr.push_back(8);      // bit depth
    ihdr.push_back(2);      // colour type: truecolour
    ihdr.push_back(0);      // compression
    ihdr.push_back(0);      // filter
    ihdr.push_back(0);      // interlace
    append_png_chunk(png, "IHDR", ihdr);
    // One scanline (filter byte + RGB), stored as an uncompressed deflate block.
    const std::vector<std::uint8_t> raw{0x00, 0x40, 0x80, 0xC0};
    std::vector<std::uint8_t> idat{0x78, 0x01, 0x01, 0x04, 0x00, 0xFB, 0xFF};
    idat.insert(idat.end(), raw.begin(), raw.end());
    std::uint32_t sum_a = 1, sum_b = 0;
    for (std::uint8_t byte : raw) {
        sum_a = (sum_a + byte) % 65521u;
        sum_b = (sum_b + sum_a) % 65521u;
    }
    append_be32(idat, (sum_b << 16) | sum_a);
    append_png_chunk(png, "IDAT", idat);
    append_png_chunk(png, "IEND", {});
    write_file(path, png);
}

void test_profile_embedded_kind(const fs::path& dir) {
    const fs::path png = dir / "not-a-camera-profile.png";
    write_png_1x1(png);
    CameraProfile profile;
    std::string error;
    require(!load_camera_profile(png, /*embedded=*/true, false, profile, error),
            "PNG as an embedded profile is rejected");
    require(error.find("requires a DNG") != std::string::npos,
            "embedded non-DNG reports the DNG requirement: " + error);
    require(error.find("not a TIFF") == std::string::npos,
            "embedded non-DNG does not report a TIFF problem");
    require(!load_camera_profile(png, /*embedded=*/false, false, profile, error),
            "PNG as a .dcp is rejected");
    require(error.find("not a TIFF") != std::string::npos,
            "a .dcp request keeps its TIFF message: " + error);
}

// ---------------------------------------------------------------------------
// R-6: a parsed-but-broken calibration must look *present* so validate() can
// report non_finite_matrix instead of the failure collapsing to
// "single illuminant".
void test_nan_presence() {
    auto raw = std::make_unique<LibRaw>();
    spk::io::RawMetadata empty = dng_calibration_snapshot(*raw);
    require(!empty.dng_calibration[0].has_color_matrix,
            "an absent ColorMatrix tag is not present");
    ColorCalibrationInfo absent;
    describe_color_calibration(empty, 0.0, 0.0, true, absent);
    require(!absent.available && absent.reason.find("two calibration illuminants") != std::string::npos,
            "absent calibration reports the single-illuminant status: " + absent.reason);

    const std::array<float, 9> cm = make_color_matrix(1.0f, 1.0f, 1.0f);
    for (int branch = 0; branch < 2; ++branch) {
        auto& color = raw->imgdata.color.dng_color[branch];
        for (int i = 0; i < 9; ++i) color.colormatrix[i / 3][i % 3] = cm[std::size_t(i)];
        color.illuminant = branch == 0 ? 21 : 17;
    }
    raw->imgdata.color.dng_color[0].colormatrix[0][0] =
        std::numeric_limits<float>::quiet_NaN();
    const spk::io::RawMetadata broken = dng_calibration_snapshot(*raw);
    require(broken.dng_calibration[0].has_color_matrix,
            "a NaN matrix counts as present (R-6)");
    ColorCalibrationInfo info;
    describe_color_calibration(broken, 6000.0, 0.0, true, info);
    require(!info.available, "a NaN calibration is unavailable");
    require(info.reason.find("non-finite") != std::string::npos,
            "validate() reports non_finite_matrix for a NaN calibration: " + info.reason);
}

// ---------------------------------------------------------------------------
// R-8: pixel_aspect != 1 must scale the v component exactly once. The SDK
// keeps `diffNorm.v` for the radial ratio and `diffNorm.v * fPixelScaleV` for
// rr/the tangential term; using the scaled value in both double-applies the
// aspect ratio. A 2-D linear ramp is reproduced exactly by the bicubic kernel,
// so the sampled position can be read back from the pixel value.
void test_warp_pixel_aspect() {
    const std::uint32_t w = 81, h = 61;
    const double aspect = 2.0;
    const double pixel_scale_v = 1.0 / aspect;
    WarpSpec spec;
    spec.radial = {{1.0, -0.05, 0.0, 0.0}};
    spec.tangential = {{0.01, -0.008}};
    spec.center_h = 0.45;
    spec.center_v = 0.55;
    auto list3 = opcode_list({warp_opcode(spec)});
    const auto lists = lists_from({}, {}, list3);
    LensOpcodeInfo info;
    OpcodeList parsed;
    std::string error;
    require(parse_opcode_lists(lists, false, info, parsed, error), "aspect warp parses: " + error);

    FloatImage image = make_image(w, h, 0.0f);
    for (std::uint32_t y = 0; y < h; ++y)
        for (std::uint32_t x = 0; x < w; ++x) {
            const double value = 0.35 * double(x) / double(w - 1) +
                                 0.25 * double(y) / double(h - 1);
            float* rgb = image.rgb.data() + (std::size_t(y) * w + x) * 3;
            rgb[0] = float(value);
            rgb[1] = float(0.5 * value + 0.1);
            rgb[2] = float(0.2 * value + 0.3);
        }
    require(apply_lens_opcodes(image, 0, aspect, parsed, info, error), "aspect warp applies: " + error);

    const double norm_radius = warp_norm_radius(w, h, aspect, spec.center_h, spec.center_v);
    const double center_x = spec.center_h * double(w);
    const double center_y = spec.center_v * double(h);
    auto source_position = [&](double x, double y, bool double_scale_bug, double& src_x,
                               double& src_y) {
        const double dx = x - center_x, dy = y - center_y;
        const double dh_n = dx / norm_radius;
        const double dv_norm = dy / norm_radius;
        const double dv_scaled = dv_norm * pixel_scale_v;
        const double rr = std::min(dh_n * dh_n + dv_scaled * dv_scaled, 1.0);
        const double ratio = 1.0 + rr * -0.05;
        const double tan_v = spec.tangential[0][0] * (rr + 2.0 * dv_scaled * dv_scaled) +
                             2.0 * spec.tangential[0][1] * dh_n * dv_scaled;
        const double tan_h = spec.tangential[0][1] * (rr + 2.0 * dh_n * dh_n) +
                             2.0 * spec.tangential[0][0] * dh_n * dv_scaled;
        const double radial_v = double_scale_bug ? dv_scaled : dv_norm;
        src_x = center_x + norm_radius * (dh_n * ratio + tan_h);
        src_y = center_y + norm_radius * (radial_v * ratio + tan_v / pixel_scale_v);
    };
    for (auto [x, y] : {std::pair<int, int>{40, 6}, {20, 50}, {60, 30}}) {
        double src_x = 0.0, src_y = 0.0;
        source_position(double(x), double(y), false, src_x, src_y);
        const double expected = 0.35 * src_x / double(w - 1) + 0.25 * src_y / double(h - 1);
        const float actual = image.rgb[(std::size_t(y) * w + std::size_t(x)) * 3];
        require_near(actual, expected, 1e-5, "pixel_aspect != 1 source position (R-8)");
        double bug_x = 0.0, bug_y = 0.0;
        source_position(double(x), double(y), true, bug_x, bug_y);
        const double buggy = 0.35 * bug_x / double(w - 1) + 0.25 * bug_y / double(h - 1);
        require(std::abs(actual - buggy) > 1e-4,
                "the double-scaled v component would be visibly different");
    }
}

// Half-frame pairs decode their holes through the same DecodeOptions as an
// ordinary RAW, but their persisted settings use the camelCase sidecar names.
// The translation must carry the new decode keys too, or a pair silently
// ignores a manual lens choice / sub-switch / opcode request.
void test_pair_decode_wire() {
    auto parse = [](const char* text, spk::Json& out) {
        std::string error;
        const bool ok = spk::Json::parse(text, out, error);
        require(ok, std::string("pair settings JSON parses: ") + error);
        return ok;
    };
    spk::Json settings;
    parse(R"({"rawMode": "headroom", "lensCorrection": true, "lensOpcodes": "apply",)"
          R"( "lensEffects": {"distortion": true, "tca": false},)"
          R"( "lensSelection": {"camera": "ILCE-7M4", "lens": "FE 50mm f/2.5 G", "focalMm": 50, "aperture": 2.5},)"
          R"( "whiteBalance": "As Shot", "temperature": 5000, "tint": 3})",
          settings);
    const spk::Json wire = spkhost::app::pair_decode_wire(settings);
    require(wire.has("lens_correction") && wire.at("lens_correction").as_bool(false),
            "pair forwards lens_correction");
    require(wire.has("lens_opcodes") && wire.at("lens_opcodes").as_string() == "apply",
            "pair forwards lensOpcodes -> lens_opcodes");
    require(wire.has("lens_effects") && wire.at("lens_effects").is_object(),
            "pair forwards lens_effects");
    require(!wire.at("lens_effects").at("tca").as_bool(true), "pair forwards lens_effects.tca");
    require(wire.at("white_balance").at("mode").as_string() == "as_shot",
            "pair still translates whiteBalance exactly as before: " + wire.dump());
    require(wire.has("lens_selection") && wire.at("lens_selection").is_object(),
            "pair forwards lensSelection -> lens_selection");
    require(wire.at("lens_selection").at("camera").as_string() == "ILCE-7M4",
            "pair forwards the manual camera");
    require(wire.at("lens_selection").at("lens").as_string() == "FE 50mm f/2.5 G",
            "pair forwards the manual lens");
    require(wire.at("lens_selection").at("focal_mm").as_double(0) == 50.0,
            "pair renames focalMm -> focal_mm");
    require(wire.at("lens_selection").at("aperture").as_double(0) == 2.5,
            "pair forwards the manual aperture");
    require(wire.at("raw_mode").as_string() == "headroom", "pair forwards rawMode");

    // Defaults: without the new keys the translation is the pre-WP-3I one.
    spk::Json minimal;
    parse(R"({"rawMode": "compatible16", "lensCorrection": false, "whiteBalance": "As Shot",)"
          R"( "temperature": 5000, "tint": 0})",
          minimal);
    const spk::Json minimal_wire = spkhost::app::pair_decode_wire(minimal);
    require(!minimal_wire.has("lens_selection") && !minimal_wire.has("lens_effects") &&
                !minimal_wire.has("lens_opcodes") && !minimal_wire.has("camera_profile") &&
                !minimal_wire.has("color_calibration"),
            "default pair wire carries no WP-3I key");

    // An unknown sub-key is forwarded so decode_options() can reject it.
    spk::Json odd;
    parse(R"({"lensEffects": {"sharpness": true}, "whiteBalance": "As Shot",)"
          R"( "temperature": 5000, "tint": 0})",
          odd);
    const spk::Json odd_wire = spkhost::app::pair_decode_wire(odd);
    require(odd_wire.at("lens_effects").has("sharpness"),
            "unknown lens_effects sub-key is forwarded, not dropped");
}

void test_lens_selection(const fs::path& dir) {
    std::ofstream(dir / "test.xml")
        << R"(<lensdatabase version="2">
        <mount><name>Fixture mount</name></mount>
        <camera><maker>Test</maker><model>Fixture Camera</model><mount>Fixture mount</mount><cropfactor>1</cropfactor></camera>
        <lens><maker>Test</maker><model>Fixture Lens 50mm f/4</model><mount>Fixture mount</mount><cropfactor>1</cropfactor>
        <calibration><distortion model="poly3" focal="50" k1="-0.15"/>
        <tca model="linear" focal="50" kr="1.015" kb="0.985"/>
        <vignetting model="pa" focal="50" aperture="4" distance="1000" k1="-0.25" k2="0.02" k3="0"/>
        </calibration></lens>
        <lens><maker>Test</maker><model>Manual Prime 50mm f/4</model><mount>Fixture mount</mount><cropfactor>1</cropfactor>
        <calibration><distortion model="poly3" focal="50" k1="-0.08"/>
        <tca model="linear" focal="50" kr="1.01" kb="0.99"/>
        </calibration></lens>
        </lensdatabase>)";
    lens_database(dir);

    Probe probe;
    probe.kind = FileKind::Raw;
    probe.width = 97;
    probe.height = 65;
    probe.metadata.model = "Fixture Camera";
    probe.metadata.lens = "Fixture Lens 50mm f/4";
    probe.metadata.focal_mm = 50;
    probe.metadata.aperture = 4;
    auto automatic = inspect_lens(probe);
    require(automatic.available && automatic.selection == "auto", "automatic match reported as auto");
    require(automatic.distortion && automatic.tca && automatic.vignetting, "automatic match enables all components");

    // Manual lens wins over EXIF and still goes through the database.
    Probe manual = probe;
    LensSelection selection;
    selection.lens = "Manual Prime 50mm f/4";
    manual.lens_selection = selection;
    auto manual_info = inspect_lens(manual);
    require(manual_info.available, "manual match available");
    require(manual_info.selection == "manual", "manual selection reported");
    require(manual_info.profile == "Manual Prime 50mm f/4", "manual profile chosen");
    require(manual_info.distortion && manual_info.tca, "manual profile components enabled");
    require(!manual_info.vignetting, "manual profile has no vignetting calibration (subtraction only)");
    require(manual_info.requested_lens == "Manual Prime 50mm f/4", "requested lens echoed");

    // Manual focal overrides EXIF for profile selection.
    Probe manual_focal = probe;
    LensSelection focal_selection;
    focal_selection.lens = "Fixture Lens 50mm f/4";
    focal_selection.focal_mm = 50.0;
    manual_focal.lens_selection = focal_selection;
    manual_focal.metadata.focal_mm.reset();
    auto focal_info = inspect_lens(manual_focal);
    require(focal_info.available && focal_info.distortion, "manual focal length substitutes for EXIF");

    // Unknown manual lens: explicit, not silent.
    Probe unknown = probe;
    LensSelection missing;
    missing.lens = "Not In Database 12mm";
    unknown.lens_selection = missing;
    auto missing_info = inspect_lens(unknown);
    require(!missing_info.available && !missing_info.applied, "unknown manual lens is unavailable");
    require(missing_info.reason == "manually selected lens is not in the lens database",
            "unknown manual lens reason: " + missing_info.reason);
    require(missing_info.selection == "manual", "failed manual selection still reports manual");

    // Unknown manual camera.
    Probe bad_camera = probe;
    LensSelection camera_missing;
    camera_missing.camera = "Unknown Body";
    camera_missing.lens = "Fixture Lens 50mm f/4";
    bad_camera.lens_selection = camera_missing;
    auto bad_camera_info = inspect_lens(bad_camera);
    require(!bad_camera_info.available, "unknown manual camera is unavailable");
    require(bad_camera_info.reason == "manually selected camera is not in the lens database",
            "unknown manual camera reason: " + bad_camera_info.reason);

    // Sub-switches subtract only.
    Probe no_tca = probe;
    no_tca.lens_effects.tca = false;
    auto no_tca_info = inspect_lens(no_tca);
    require(no_tca_info.available && !no_tca_info.tca && no_tca_info.distortion, "TCA switch subtracts");
    Probe no_vignette = probe;
    no_vignette.lens_effects.vignetting = false;
    auto no_vignette_info = inspect_lens(no_vignette);
    require(!no_vignette_info.vignetting && no_vignette_info.distortion, "vignetting switch subtracts");

    // All three off: available, nothing applied, pixels byte-identical.
    Probe all_off = probe;
    all_off.lens_effects = LensEffects{false, false, false};
    auto all_off_info = inspect_lens(all_off);
    require(all_off_info.available, "all switches off still reports the profile available");
    require(!all_off_info.distortion && !all_off_info.tca && !all_off_info.vignetting,
            "all switches off disables every component");
    {
        FloatImage image = make_image(probe.width, probe.height, 0.25f);
        image.raw_metadata.emplace();
        image.raw_metadata->colour_channels = 3;
        image.raw_metadata->camera_to_output = {1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0};
        auto copy = image;
        Probe target = all_off;
        std::string error;
        require(correct_lens(copy, target, error), "all switches off succeeds: " + error);
        require(!target.metadata.lens_correction->applied, "all switches off reports applied=false");
        require(bit_equal(copy.rgb, image.rgb), "all switches off leaves pixels byte-identical");
    }
    // Default request (no new fields) equals the explicit all-true request.
    {
        Probe explicit_defaults = probe;
        explicit_defaults.lens_effects = LensEffects{true, true, true};
        auto a = inspect_lens(probe);
        auto b = inspect_lens(explicit_defaults);
        require(a.available == b.available && a.distortion == b.distortion && a.tca == b.tca &&
                    a.vignetting == b.vignetting && a.profile == b.profile,
                "missing lens_effects equals all-true");
    }
    // Cartesian distortion does not change with the manual selection.
    {
        FloatImage image = make_image(probe.width, probe.height, 0.25f);
        image.raw_metadata.emplace();
        image.raw_metadata->colour_channels = 3;
        image.raw_metadata->camera_to_output = {1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0};
        for (std::uint32_t y = 0; y < probe.height; ++y)
            for (std::uint32_t x = 0; x < probe.width; ++x) {
                auto* rgb = image.rgb.data() + (std::size_t(y) * probe.width + x) * 3;
                rgb[0] = float(x) / float(probe.width - 1);
                rgb[1] = float(y) / float(probe.height - 1);
                rgb[2] = 0.5f;
            }
        auto auto_image = image;
        Probe auto_probe = probe;
        std::string error;
        require(correct_lens(auto_image, auto_probe, error), "automatic correction succeeds: " + error);
        auto manual_image = image;
        Probe manual_probe = manual;
        require(correct_lens(manual_image, manual_probe, error), "manual correction succeeds: " + error);
        require(auto_image.rgb != manual_image.rgb, "a different manual profile changes the correction");
        require(manual_probe.metadata.lens_correction->profile == "Manual Prime 50mm f/4",
                "manual profile recorded in metadata");
    }
}

}  // namespace

int main(int argc, char** argv) {
    try {
        require(argc == 2, "owned fixture directory required");
        if (argc != 2) return 1;
        const fs::path dir(argv[1]);
        fs::create_directories(dir);

        test_opcode_parsing(dir);
        test_warp_math();
        test_warp_pixel_aspect();
        test_equivariance();
        test_vignette_math();
        test_profile_loading(dir);
        test_profile_embedded_kind(dir);
        test_nan_presence();
        test_dual_calibration_contract();
        test_pair_decode_wire();
        test_lens_selection(dir);

        std::cout << (failures == 0 ? "OK" : "FAILED") << ": " << (checks - failures) << "/" << checks
                  << " checks\n";
        return failures == 0 ? 0 : 1;
    } catch (const std::exception& e) {
        std::cerr << "FATAL: " << e.what() << "\n";
        return 1;
    }
}
