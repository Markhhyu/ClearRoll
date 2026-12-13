#include "camera_profile.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <map>
#include <utility>

#include "platform.hpp"

// WP-3I design §4. The table maths below is a transcription of Adobe DNG SDK
// 1.4: dng_camera_profile.cpp (ReadHueSatMap / HueSatMapForWhite /
// IlluminantToTemperature), dng_hue_sat_map.cpp (SetDivisions / Interpolate)
// and dng_reference.cpp::RefBaselineHueSatMap, with the two deliberate
// differences the frozen contract names: the 2.5D sRGB asymmetry is not
// copied, and the sRGB curve is evaluated directly instead of through the
// SDK's 16-bit lookup table (design §4.6 decision).

namespace spkhost {
namespace {

namespace fs = std::filesystem;

// Adobe DNG SDK dng_tag_codes.h.
constexpr std::uint16_t kTagProfileCalibrationSignature = 50932;
constexpr std::uint16_t kTagProfileName = 50936;
constexpr std::uint16_t kTagProfileHueSatMapDims = 50937;
constexpr std::uint16_t kTagProfileHueSatMapData1 = 50938;
constexpr std::uint16_t kTagProfileHueSatMapData2 = 50939;
constexpr std::uint16_t kTagProfileToneCurve = 50940;
constexpr std::uint16_t kTagProfileEmbedPolicy = 50941;
constexpr std::uint16_t kTagProfileCopyright = 50942;
constexpr std::uint16_t kTagProfileLookTableDims = 50981;
constexpr std::uint16_t kTagProfileLookTableData = 50982;
constexpr std::uint16_t kTagDNGVersion = 50706;
constexpr std::uint16_t kTagUniqueCameraModel = 50708;
constexpr std::uint16_t kTagProfileHueSatMapEncoding = 51107;
constexpr std::uint16_t kTagProfileLookTableEncoding = 51108;
constexpr std::uint16_t kTagBaselineExposureOffset = 51109;
constexpr std::uint16_t kTagDefaultBlackRender = 51110;
constexpr std::uint16_t kTagCalibrationIlluminant1 = 50778;
constexpr std::uint16_t kTagCalibrationIlluminant2 = 50779;

// Defensive bounds, design §4.2: one table is at most 48 MiB / 1M entries.
constexpr std::uint64_t kMaxTableEntries = 1u << 20;
constexpr std::uint64_t kMaxTableFloats = (48u << 20) / 4u;
constexpr std::uint16_t kMaxIfdEntries = 4096;

// ---------------------------------------------------------------------------
// file-backed TIFF IFD0 reader

std::size_t tiff_type_size(std::uint16_t type) {
    switch (type) {
        case 1: case 2: case 6: case 7: return 1;
        case 3: case 8: return 2;
        case 4: case 9: case 11: case 13: return 4;
        case 5: case 10: case 12: return 8;
        default: return 0;
    }
}

class TiffFile {
public:
    struct Entry {
        std::uint16_t type = 0;
        std::uint32_t count = 0;
        std::uint64_t at = 0;   // absolute file offset of the value bytes
        std::uint64_t bytes() const { return std::uint64_t(tiff_type_size(type)) * count; }
    };
    using Ifd = std::map<std::uint16_t, Entry>;

    TiffFile() = default;
    ~TiffFile() { if (f_) std::fclose(f_); }
    TiffFile(const TiffFile&) = delete;
    TiffFile& operator=(const TiffFile&) = delete;

    bool open(const fs::path& path, std::string& error) {
        f_ = open_file(path, "rb");
        if (!f_) { error = "camera profile cannot be opened: " + path_utf8(path); return false; }
        if (std::fseek(f_, 0, SEEK_END) != 0) { error = "camera profile cannot be read"; return false; }
        const long end = std::ftell(f_);
        if (end < 0) { error = "camera profile cannot be read"; return false; }
        size_ = std::uint64_t(end);
        return true;
    }

    static std::size_t type_size(std::uint16_t type) { return tiff_type_size(type); }

    // Classic TIFF only, matching TiffBytes::header.
    bool header(std::uint32_t& first_ifd, std::string& error) {
        std::uint8_t h[8]{};
        if (!read_at(0, h, sizeof h)) { error = "camera profile is not a TIFF"; return false; }
        if (h[0] == 'I' && h[1] == 'I') little_ = true;
        else if (h[0] == 'M' && h[1] == 'M') little_ = false;
        else { error = "camera profile is not a TIFF"; return false; }
        if (u16(h + 2) != 42) { error = "camera profile is not a TIFF"; return false; }
        first_ifd = u32(h + 4);
        return true;
    }

    bool read_ifd(std::uint32_t at, Ifd& out) {
        out.clear();
        std::uint8_t count_bytes[2]{};
        if (!read_at(at, count_bytes, sizeof count_bytes)) return false;
        const std::uint16_t count = u16(count_bytes);
        if (count > kMaxIfdEntries) return false;
        std::vector<std::uint8_t> block(std::size_t(count) * 12 + 4);
        if (!read_at(std::uint64_t(at) + 2, block.data(), block.size())) return false;
        for (std::uint16_t i = 0; i < count; ++i) {
            const std::uint8_t* e = block.data() + std::size_t(i) * 12;
            Entry entry;
            const std::uint16_t tag = u16(e);
            entry.type = u16(e + 2);
            entry.count = u32(e + 4);
            const std::size_t unit = type_size(entry.type);
            if (!unit) continue;
            const std::uint64_t total = std::uint64_t(unit) * entry.count;
            if (total <= 4) entry.at = std::uint64_t(at) + 2 + std::uint64_t(i) * 12 + 8;
            else entry.at = u32(e + 8);
            if (!total || entry.at > size_ || total > size_ - entry.at) continue;
            out[tag] = entry;
        }
        return true;
    }

    bool read_bytes(const Entry& entry, std::vector<std::uint8_t>& out) const {
        const std::uint64_t total = entry.bytes();
        if (!total || total > size_ || entry.at > size_ - total) return false;
        out.resize(std::size_t(total));
        return read_at(entry.at, out.data(), out.size());
    }

    bool read_numbers(const Entry& entry, std::vector<double>& out) const {
        std::vector<std::uint8_t> raw;
        if (!read_bytes(entry, raw)) return false;
        const std::size_t unit = type_size(entry.type);
        if (!unit) return false;
        out.clear();
        out.reserve(entry.count);
        for (std::uint32_t i = 0; i < entry.count; ++i) {
            const std::uint8_t* p = raw.data() + std::size_t(i) * unit;
            switch (entry.type) {
                case 1: case 7: out.push_back(*p); break;
                case 6: out.push_back(std::int8_t(*p)); break;
                case 3: out.push_back(u16(p)); break;
                case 8: out.push_back(std::int16_t(u16(p))); break;
                case 4: case 13: out.push_back(u32(p)); break;
                case 9: out.push_back(std::int32_t(u32(p))); break;
                case 5: out.push_back(double(u32(p)) / double(u32(p + 4))); break;
                case 10: out.push_back(double(std::int32_t(u32(p))) / double(std::int32_t(u32(p + 4)))); break;
                case 11: { std::uint32_t bits = u32(p); float v; std::memcpy(&v, &bits, 4); out.push_back(v); break; }
                case 12: {
                    const std::uint64_t lo = u32(p), hi = u32(p + 4);
                    const std::uint64_t bits = little_ ? (lo | (hi << 32)) : ((lo << 32) | hi);
                    double v; std::memcpy(&v, &bits, 8); out.push_back(v);
                    break;
                }
                default: return false;
            }
        }
        return !out.empty();
    }

    bool read_text(const Entry& entry, std::string& out) const {
        std::vector<std::uint8_t> raw;
        if (!read_bytes(entry, raw)) return false;
        const char* s = reinterpret_cast<const char*>(raw.data());
        std::size_t len = 0;
        while (len < raw.size() && s[len]) ++len;
        out.assign(s, len);
        while (!out.empty() && out.back() == ' ') out.pop_back();
        return !out.empty();
    }

    bool read_floats(const Entry& entry, std::vector<float>& out) const {
        std::vector<double> numbers;
        if (!read_numbers(entry, numbers)) return false;
        out.resize(numbers.size());
        for (std::size_t i = 0; i < numbers.size(); ++i) out[i] = float(numbers[i]);
        return true;
    }

    bool little() const { return little_; }

private:
    bool read_at(std::uint64_t at, void* dst, std::size_t n) const {
        if (!f_ || at > size_ || n > size_ - at) return false;
        if (std::fseek(f_, long(at), SEEK_SET) != 0) return false;
        return std::fread(dst, 1, n, f_) == n;
    }
    std::uint16_t u16(const std::uint8_t* p) const {
        return little_ ? std::uint16_t(p[0] | (p[1] << 8)) : std::uint16_t((p[0] << 8) | p[1]);
    }
    std::uint32_t u32(const std::uint8_t* p) const {
        return little_ ? (std::uint32_t(p[0]) | (std::uint32_t(p[1]) << 8) |
                          (std::uint32_t(p[2]) << 16) | (std::uint32_t(p[3]) << 24))
                       : ((std::uint32_t(p[0]) << 24) | (std::uint32_t(p[1]) << 16) |
                          (std::uint32_t(p[2]) << 8) | std::uint32_t(p[3]));
    }

    std::FILE* f_ = nullptr;
    std::uint64_t size_ = 0;
    bool little_ = true;
};

// ---------------------------------------------------------------------------
// profile tags

void list_ignored(const TiffFile::Ifd& ifd, ProfileInfo& info) {
    auto add = [&](std::uint16_t tag, const char* name) {
        if (ifd.count(tag)) info.ignored.emplace_back(name);
    };
    add(kTagProfileToneCurve, "ProfileToneCurve");
    add(kTagBaselineExposureOffset, "BaselineExposureOffset");
    add(kTagDefaultBlackRender, "DefaultBlackRender");
}

bool valid_divisions(int hue, int sat, int val, std::string& error) {
    if (hue < 1 || sat < 2 || val < 1) {
        error = "camera profile table has unsupported divisions (hue >= 1, saturation >= 2, value >= 1)";
        return false;
    }
    const std::uint64_t entries = std::uint64_t(hue) * std::uint64_t(sat) * std::uint64_t(val);
    if (entries > kMaxTableEntries || entries * 3 > kMaxTableFloats) {
        error = "camera profile table is too large";
        return false;
    }
    return true;
}

// dng_camera_profile.cpp::ReadHueSatMap, including the skipSat0 variant
// (design §4.3/§4.4).
bool read_table(const TiffFile& tiff, const TiffFile::Entry& entry, int hue, int sat, int val,
                ProfileTable& table, std::string& error) {
    if (entry.type != 11) {
        error = "camera profile table data is not FLOAT";
        return false;
    }
    const std::uint64_t per_entry = 3;
    const std::uint64_t expected = std::uint64_t(hue) * std::uint64_t(sat) * std::uint64_t(val) * per_entry;
    const std::uint64_t skipped = std::uint64_t(hue) * std::uint64_t(sat - 1) * std::uint64_t(val) * per_entry;
    bool skip_sat0 = false;
    if (entry.count == expected) skip_sat0 = false;
    else if (entry.count == skipped) skip_sat0 = true;
    else {
        error = "camera profile table count does not match its dimensions";
        return false;
    }
    if (entry.count > kMaxTableFloats) { error = "camera profile table is too large"; return false; }
    std::vector<float> raw;
    if (!tiff.read_floats(entry, raw) || raw.size() != entry.count) {
        error = "camera profile table cannot be read";
        return false;
    }
    for (float v : raw) {
        if (!std::isfinite(v)) { error = "camera profile table contains NaN"; return false; }
    }
    table = ProfileTable{};
    table.hue = hue;
    table.sat = sat;
    table.val = val;
    table.data.assign(std::size_t(expected), 0.0f);
    std::size_t at = 0;
    auto copy_entry = [&](float* dst) {
        dst[0] = raw[at];
        dst[1] = raw[at + 1];
        dst[2] = raw[at + 2];
        at += 3;
    };
    for (int v = 0; v < val; ++v) {
        for (int h = 0; h < hue; ++h) {
            float* row = table.data.data() + (std::size_t(v) * std::size_t(hue) + std::size_t(h)) *
                                                 std::size_t(sat) * 3;
            if (skip_sat0) {
                // The sat=0 row is omitted on disk; it is rebuilt from sat=1
                // with a value scale of exactly 1 (SDK SetDeltaKnownWriteable).
                copy_entry(row + 3);
                row[0] = row[3];
                row[1] = row[4];
                row[2] = 1.0f;
                for (int s = 2; s < sat; ++s) copy_entry(row + std::size_t(s) * 3);
            } else {
                for (int s = 0; s < sat; ++s) copy_entry(row + std::size_t(s) * 3);
            }
        }
    }
    return true;
}

int read_encoding(const TiffFile& tiff, const TiffFile::Ifd& ifd, std::uint16_t tag, int fallback,
                  ProfileInfo& info, const char* name) {
    auto it = ifd.find(tag);
    if (it == ifd.end()) return fallback;
    std::vector<double> v;
    if (it->second.type != 4 || it->second.count != 1 || !tiff.read_numbers(it->second, v) || v.size() != 1) {
        info.ignored.emplace_back(std::string(name) + " (malformed)");
        return -1;
    }
    const int encoding = int(v[0]);
    if (encoding != 0 && encoding != 1) {
        // design §4.9: an unknown encoding skips the table but does not fail.
        info.ignored.emplace_back(name);
        return -1;
    }
    return encoding;
}

bool read_hue_sat(const TiffFile& tiff, const TiffFile::Ifd& ifd, bool metadata_only,
                  CameraProfile& out, std::string& error) {
    auto dims_entry = ifd.find(kTagProfileHueSatMapDims);
    auto data1_entry = ifd.find(kTagProfileHueSatMapData1);
    auto data2_entry = ifd.find(kTagProfileHueSatMapData2);
    if (dims_entry == ifd.end() && data1_entry == ifd.end()) return true;
    if (dims_entry == ifd.end()) {
        error = "camera profile has ProfileHueSatMapData1 without ProfileHueSatMapDims";
        return false;
    }
    if (dims_entry->second.type != 4 || dims_entry->second.count != 3) {
        error = "camera profile hue/sat dimensions are not three LONG values";
        return false;
    }
    std::vector<double> dims;
    if (!tiff.read_numbers(dims_entry->second, dims) || dims.size() != 3) {
        error = "camera profile hue/sat dimensions cannot be read";
        return false;
    }
    const int hue = int(dims[0]), sat = int(dims[1]), val = int(dims[2]);
    if (!valid_divisions(hue, sat, val, error)) return false;
    out.info.has_hue_sat_map = true;
    out.info.hue_sat_dims = {hue, sat, val};
    out.info.hue_sat_encoding = read_encoding(tiff, ifd, kTagProfileHueSatMapEncoding, 0, out.info,
                                              "ProfileHueSatMapEncoding");
    if (data1_entry == ifd.end()) {
        if (metadata_only) {
            out.info.has_hue_sat_map = false;
            out.info.reason = "camera profile has hue/sat dimensions without table data";
            return true;
        }
        error = "camera profile has ProfileHueSatMapDims without ProfileHueSatMapData1";
        return false;
    }
    if (metadata_only) {
        out.info.has_second_hue_sat_map = data2_entry != ifd.end();
        out.info.hue_sat_dims2 = out.info.hue_sat_dims;
        return true;
    }
    if (!read_table(tiff, data1_entry->second, hue, sat, val, out.hue_sat1, error)) return false;
    out.hue_sat1.encoding = out.info.hue_sat_encoding;
    if (data2_entry != ifd.end()) {
        if (!read_table(tiff, data2_entry->second, hue, sat, val, out.hue_sat2, error)) return false;
        out.hue_sat2.encoding = out.info.hue_sat_encoding;
        out.has_second = true;
        out.info.has_second_hue_sat_map = true;
        out.info.hue_sat_dims2 = out.info.hue_sat_dims;
    }
    return true;
}

bool read_look(const TiffFile& tiff, const TiffFile::Ifd& ifd, bool metadata_only,
               CameraProfile& out, std::string& error) {
    auto dims_entry = ifd.find(kTagProfileLookTableDims);
    auto data_entry = ifd.find(kTagProfileLookTableData);
    if (dims_entry == ifd.end() && data_entry == ifd.end()) return true;
    if (dims_entry == ifd.end()) {
        error = "camera profile has ProfileLookTableData without ProfileLookTableDims";
        return false;
    }
    if (dims_entry->second.type != 4 || dims_entry->second.count != 3) {
        error = "camera profile look table dimensions are not three LONG values";
        return false;
    }
    std::vector<double> dims;
    if (!tiff.read_numbers(dims_entry->second, dims) || dims.size() != 3) {
        error = "camera profile look table dimensions cannot be read";
        return false;
    }
    const int hue = int(dims[0]), sat = int(dims[1]), val = int(dims[2]);
    if (!valid_divisions(hue, sat, val, error)) return false;
    out.info.has_look_table = true;
    out.info.look_dims = {hue, sat, val};
    out.info.look_encoding = read_encoding(tiff, ifd, kTagProfileLookTableEncoding, 0, out.info,
                                           "ProfileLookTableEncoding");
    if (data_entry == ifd.end()) {
        if (metadata_only) {
            out.info.has_look_table = false;
            out.info.reason = "camera profile has look-table dimensions without table data";
            return true;
        }
        error = "camera profile has ProfileLookTableDims without ProfileLookTableData";
        return false;
    }
    if (metadata_only) return true;
    if (!read_table(tiff, data_entry->second, hue, sat, val, out.look, error)) return false;
    out.look.encoding = out.info.look_encoding;
    return true;
}

// ---------------------------------------------------------------------------
// pixel maths

// dng_utils.h::DNG_RGBtoHSV / DNG_HSVtoRGB, verbatim.
void rgb_to_hsv(float r, float g, float b, float& h, float& s, float& v) {
    v = std::max(r, std::max(g, b));
    const float gap = v - std::min(r, std::min(g, b));
    if (gap > 0.0f) {
        if (r == v) {
            h = (g - b) / gap;
            if (h < 0.0f) h += 6.0f;
        } else if (g == v) {
            h = 2.0f + (b - r) / gap;
        } else {
            h = 4.0f + (r - g) / gap;
        }
        s = gap / v;
    } else {
        h = 0.0f;
        s = 0.0f;
    }
}

void hsv_to_rgb(float h, float s, float v, float& r, float& g, float& b) {
    if (s > 0.0f) {
        if (!std::isfinite(h)) h = 0.0f;
        h = std::fmod(h, 6.0f);
        if (h < 0.0f) h += 6.0f;
        const int i = int(h);
        const float f = h - float(i);
        const float p = v * (1.0f - s);
        const float q = v * (1.0f - s * f);
        const float t = v * (1.0f - s * (1.0f - f));
        switch (i) {
            case 0: r = v; g = t; b = p; break;
            case 1: r = q; g = v; b = p; break;
            case 2: r = p; g = v; b = t; break;
            case 3: r = p; g = q; b = v; break;
            case 4: r = t; g = p; b = v; break;
            default: r = v; g = p; b = q; break;
        }
    } else {
        r = g = b = v;
    }
}

// dng_function_GammaEncode_sRGB and its inverse. The SDK evaluates them
// through a 65536-entry table; the closed forms are the same curve (design
// §4.6 allows the direct evaluation).
float srgb_encode(float v) {
    v = std::clamp(v, 0.0f, 1.0f);
    return v <= 0.0031308f ? 12.92f * v : 1.055f * std::pow(v, 1.0f / 2.4f) - 0.055f;
}
float srgb_decode(float v) {
    v = std::clamp(v, 0.0f, 1.0f);
    return v <= 0.04045f ? v / 12.92f : std::pow((v + 0.055f) / 1.055f, 2.4f);
}

struct TableView {
    const float* data = nullptr;
    int hue = 0, sat = 0, val = 0;
    int encoding = 0;
};

// dng_reference.cpp::RefBaselineHueSatMap. The 2.5D branch deliberately does
// not copy the SDK's decode-only asymmetry (design §4.6 step 5 `decision`).
void apply_table(float& r, float& g, float& b, const TableView& view) {
    // `int(NaN)` is undefined; a non-finite sample (headroom decode, a broken
    // upstream stage) must not become a table index. Leave the pixel alone --
    // this is a lookup, not a correction of broken values.
    if (!std::isfinite(r) || !std::isfinite(g) || !std::isfinite(b)) return;
    float h = 0.0f, s = 0.0f, v = 0.0f;
    rgb_to_hsv(r, g, b, h, s, v);

    const float h_scale = (view.hue < 2) ? 0.0f : float(view.hue) * (1.0f / 6.0f);
    const float s_scale = float(view.sat - 1);
    const float v_scale = float(view.val - 1);
    const int max_hue0 = view.hue - 1;
    const int max_sat0 = view.sat - 2;
    const int max_val0 = view.val - 2;
    const int hue_step = view.sat;
    const int val_step = view.hue * view.sat;
    (void)val_step;

    float hue_shift = 0.0f, sat_scale = 0.0f, val_scale = 1.0f;
    if (view.val < 2) {
        const float h_scaled = h * h_scale;
        const float s_scaled = s * s_scale;
        // The SDK relies on HSV's ranges for these casts; clamp them anyway so
        // a roundoff/out-of-range sample can never index before the table.
        int h_index0 = std::clamp(int(h_scaled), 0, max_hue0);
        const int s_index0 = std::clamp(int(s_scaled), 0, max_sat0);
        const int h_index1 = (h_index0 >= max_hue0) ? 0 : h_index0 + 1;
        const float h_fract1 = h_scaled - float(h_index0);
        const float s_fract1 = s_scaled - float(s_index0);
        const float h_fract0 = 1.0f - h_fract1;
        const float s_fract0 = 1.0f - s_fract1;
        auto entry = [&](int hue_index, int sat_index) {
            return view.data + (std::size_t(hue_index) * std::size_t(hue_step) +
                                std::size_t(sat_index)) * 3;
        };
        const float* e00 = entry(h_index0, s_index0);
        const float* e01 = entry(h_index1, s_index0);
        const float* e10 = entry(h_index0, s_index0 + 1);
        const float* e11 = entry(h_index1, s_index0 + 1);
        auto blend = [&](int channel) {
            const float hue0 = h_fract0 * e00[channel] + h_fract1 * e01[channel];
            const float hue1 = h_fract0 * e10[channel] + h_fract1 * e11[channel];
            return s_fract0 * hue0 + s_fract1 * hue1;
        };
        hue_shift = blend(0);
        sat_scale = blend(1);
        val_scale = blend(2);
        hue_shift *= (6.0f / 360.0f);
        h += hue_shift;
        s = std::min(s * sat_scale, 1.0f);
        // design §4.6 decision: value stays linear for a 2.5D table.
        v = std::clamp(v * val_scale, 0.0f, 1.0f);
    } else {
        float v_encoded = v;
        if (view.encoding == 1) v_encoded = srgb_encode(std::clamp(v, 0.0f, 1.0f));
        const float h_scaled = h * h_scale;
        const float s_scaled = s * s_scale;
        const float v_scaled = v_encoded * v_scale;
        const int h_index0 = std::clamp(int(h_scaled), 0, max_hue0);
        const int s_index0 = std::clamp(int(s_scaled), 0, max_sat0);
        const int v_index0 = std::clamp(int(v_scaled), 0, max_val0);
        const int h_index1 = (h_index0 >= max_hue0) ? 0 : h_index0 + 1;
        const float h_fract1 = h_scaled - float(h_index0);
        const float s_fract1 = s_scaled - float(s_index0);
        const float v_fract1 = v_scaled - float(v_index0);
        const float h_fract0 = 1.0f - h_fract1;
        const float s_fract0 = 1.0f - s_fract1;
        const float v_fract0 = 1.0f - v_fract1;
        auto entry = [&](int hue_index, int sat_index, int val_index) {
            return view.data + (std::size_t(val_index) * std::size_t(view.hue) * std::size_t(view.sat) +
                                std::size_t(hue_index) * std::size_t(hue_step) +
                                std::size_t(sat_index)) * 3;
        };
        auto blend = [&](int channel) {
            const float v0 = v_fract0 * (h_fract0 * entry(h_index0, s_index0, v_index0)[channel] +
                                         h_fract1 * entry(h_index1, s_index0, v_index0)[channel]) +
                            v_fract1 * (h_fract0 * entry(h_index0, s_index0, v_index0 + 1)[channel] +
                                        h_fract1 * entry(h_index1, s_index0, v_index0 + 1)[channel]);
            const float v1 = v_fract0 * (h_fract0 * entry(h_index0, s_index0 + 1, v_index0)[channel] +
                                         h_fract1 * entry(h_index1, s_index0 + 1, v_index0)[channel]) +
                            v_fract1 * (h_fract0 * entry(h_index0, s_index0 + 1, v_index0 + 1)[channel] +
                                        h_fract1 * entry(h_index1, s_index0 + 1, v_index0 + 1)[channel]);
            return s_fract0 * v0 + s_fract1 * v1;
        };
        hue_shift = blend(0);
        sat_scale = blend(1);
        val_scale = blend(2);
        hue_shift *= (6.0f / 360.0f);
        h += hue_shift;
        s = std::min(s * sat_scale, 1.0f);
        v_encoded = std::clamp(v_encoded * val_scale, 0.0f, 1.0f);
        v = view.encoding == 1 ? srgb_decode(v_encoded) : v_encoded;
    }
    hsv_to_rgb(h, s, v, r, g, b);
}

bool table_is_identity(const std::vector<float>& data) {
    for (std::size_t i = 0; i + 2 < data.size(); i += 3) {
        if (data[i] != 0.0f || data[i + 1] != 1.0f || data[i + 2] != 1.0f) return false;
    }
    return true;
}

// Design §4.8, round-2 adjudication (t6 R-1 / t19): the bridge is the
// **identity**. LibRaw's decoded frame is already D50-referenced ProPhoto --
// its `colorconst.cpp` prophoto_rgb output matrix equals
// `M_50^-1 * B(D65->D50) * M_sRGB2XYZ` with a maximum element residual of
// 2.89e-5 and rows summing to 1.000000 (the Captain's numeric ruling). A
// neutral therefore decodes to (1,1,1) exactly as the DNG PCS expects, and a
// second chromatic adaptation would move every non-neutral hue. The tables are
// applied directly to the decoder's values; `A == I` is asserted by the host
// test so this cannot silently regress.
struct Bridge {
    std::array<double, 9> to_d50{1, 0, 0, 0, 1, 0, 0, 0, 1};
    std::array<double, 9> to_d65{1, 0, 0, 0, 1, 0, 0, 0, 1};
};

Bridge build_bridge() { return Bridge{}; }

const Bridge& bridge() {
    static const Bridge instance = build_bridge();
    return instance;
}

}  // namespace

double illuminant_temperature(unsigned illuminant) {
    // dng_camera_profile.cpp::IlluminantToTemperature; the numbers are the
    // enum values of dng_tag_values.h (the EXIF LightSource scale).
    switch (illuminant) {
        case 17: case 3: return 2850.0;   // StandardLightA / Tungsten
        case 24: return 3200.0;           // ISOStudioTungsten
        case 23: return 5000.0;           // D50
        case 20: case 1: case 9: case 4: case 18: return 5500.0;   // D55/Daylight/FineWeather/Flash/B
        case 21: case 19: case 10: return 6500.0;                  // D65/C/CloudyWeather
        case 22: case 11: return 7500.0;                           // D75/Shade
        case 12: return (5700.0 + 7100.0) * 0.5;                   // DaylightFluorescent
        case 13: return (4600.0 + 5500.0) * 0.5;                   // DayWhiteFluorescent
        case 14: case 2: return (3800.0 + 4500.0) * 0.5;           // CoolWhiteFluorescent/Fluorescent
        case 15: return (3250.0 + 3800.0) * 0.5;                   // WhiteFluorescent
        case 16: return (2600.0 + 3250.0) * 0.5;                   // WarmWhiteFluorescent
        default: return 0.0;                                       // lsUnknown and the rest
    }
}

bool check_profile_file(const std::string& utf8, std::string& error_code,
                        std::string& error_message) {
    error_code.clear();
    error_message.clear();
    if (utf8.empty()) {
        error_code = "bad_request";
        error_message = "decode.camera_profile.path must be a non-empty string";
        return false;
    }
    const auto path = utf8_path(utf8);
    std::error_code ec;
    if (!fs::exists(path, ec) || !fs::is_regular_file(path, ec)) {
        error_code = "not_found";
        error_message = "camera profile not found: " + utf8;
        return false;
    }
    TiffFile tiff;
    std::string error;
    if (!tiff.open(path, error)) {
        error_code = "io_error";
        error_message = error;
        return false;
    }
    std::uint32_t ifd0 = 0;
    if (!tiff.header(ifd0, error)) {
        error_code = "unsupported";
        error_message = error;
        return false;
    }
    return true;
}

bool load_camera_profile(const fs::path& file, bool embedded, bool metadata_only,
                         CameraProfile& out, std::string& error) {
    out = CameraProfile{};
    out.info.source = embedded ? "embedded" : "file";
    if (!embedded) out.info.path = path_utf8(file);
    TiffFile tiff;
    if (!tiff.open(file, error)) return false;
    std::uint32_t ifd0 = 0;
    if (!tiff.header(ifd0, error)) {
        // R-4: decide "is this a DNG at all" before reporting a TIFF problem.
        // A PNG/JPEG passed as an embedded profile is a wrong *file kind*, not
        // a damaged .dcp, so the contract's message is the DNG requirement.
        if (embedded) error = "decode.camera_profile=embedded requires a DNG";
        return false;
    }
    TiffFile::Ifd ifd;
    if (!tiff.read_ifd(ifd0, ifd)) {
        error = "camera profile IFD0 cannot be read";
        return false;
    }
    if (embedded && ifd.find(kTagDNGVersion) == ifd.end()) {
        error = "decode.camera_profile=embedded requires a DNG";
        return false;
    }
    auto entry = [&](std::uint16_t tag) -> const TiffFile::Entry* {
        auto it = ifd.find(tag);
        return it == ifd.end() ? nullptr : &it->second;
    };
    if (const auto* e = entry(kTagProfileName)) {
        std::string name;
        if (tiff.read_text(*e, name)) out.info.name = name;
    }
    if (const auto* e = entry(kTagProfileCopyright)) {
        std::string text;
        if (tiff.read_text(*e, text)) out.info.copyright = text;
    }
    if (const auto* e = entry(kTagProfileCalibrationSignature)) {
        std::string text;
        if (tiff.read_text(*e, text)) out.info.calibration_signature = text;
    }
    if (const auto* e = entry(kTagUniqueCameraModel)) {
        std::string text;
        if (tiff.read_text(*e, text)) out.info.unique_camera_model = text;
    }
    for (int i = 0; i < 2; ++i) {
        const auto* e = entry(i == 0 ? kTagCalibrationIlluminant1 : kTagCalibrationIlluminant2);
        if (!e || e->type != 3 || e->count != 1) continue;
        std::vector<double> v;
        if (tiff.read_numbers(*e, v) && v.size() == 1) out.illuminant[std::size_t(i)] = int(v[0]);
    }
    list_ignored(ifd, out.info);
    if (!read_hue_sat(tiff, ifd, metadata_only, out, error)) return false;
    if (!read_look(tiff, ifd, metadata_only, out, error)) return false;
    out.info.present = out.info.has_hue_sat_map || out.info.has_look_table;
    return true;
}

void profile_bridge_matrices(std::array<double, 9>& to_d50, std::array<double, 9>& to_d65) {
    to_d50 = bridge().to_d50;
    to_d65 = bridge().to_d65;
}

static PreparedCameraProfile prepare_tables(CameraProfile profile, double white_cct) {
    PreparedCameraProfile prepared;
    ProfileInfo& info = prepared.info;
    info = std::move(profile.info);
    info.applied = false;
    info.encoding_ignored_for_2_5d = false;

    const bool hue_enabled = profile.hue_sat1.valid() && info.hue_sat_encoding >= 0;
    const bool look_enabled = profile.look.valid() && info.look_encoding >= 0;

    // Design §4.5: the same inverse-temperature weight as the camera matrices.
    double weight = 1.0;
    const double t1 = illuminant_temperature(unsigned(profile.illuminant[0]));
    const double t2 = illuminant_temperature(unsigned(profile.illuminant[1]));
    if (hue_enabled && profile.has_second && t1 > 0.0 && t2 > 0.0 && t1 != t2) {
        double low = t1, high = t2;
        const bool reverse = t1 > t2;
        if (reverse) std::swap(low, high);
        if (!(white_cct > low)) weight = 1.0;
        else if (white_cct >= high) weight = 0.0;
        else {
            const double inv = 1.0 / white_cct;
            weight = (inv - 1.0 / high) / (1.0 / low - 1.0 / high);
        }
        if (reverse) weight = 1.0 - weight;
    }
    info.weight_g = weight;
    info.white_point_k = white_cct > 0.0 ? white_cct : 0.0;

    if (hue_enabled) {
        auto& combined = profile.hue_sat1.data;
        if (profile.has_second && profile.hue_sat2.data.size() == combined.size()) {
            for (std::size_t i = 0; i < combined.size(); ++i)
                combined[i] = float(weight * double(combined[i]) +
                                    (1.0 - weight) * double(profile.hue_sat2.data[i]));
            info.has_second_hue_sat_map = true;
        }
        if (!table_is_identity(combined)) prepared.hue_sat = std::move(profile.hue_sat1);
    }
    if (look_enabled && !table_is_identity(profile.look.data))
        prepared.look = std::move(profile.look);
    if (!prepared.changes_pixels() && info.reason.empty()) {
        if ((profile.hue_sat1.valid() && info.hue_sat_encoding < 0) ||
            (profile.look.valid() && info.look_encoding < 0))
            info.reason = "camera profile table encoding is not supported";
        else if (hue_enabled || look_enabled)
            info.reason = "camera profile tables leave colors unchanged";
        else
            info.reason = "no hue/sat or look table";
    }
    return prepared;
}

bool prepare_decode_profile(const fs::path& path, const DecodeOptions& options, const Probe& probe,
                            PreparedCameraProfile& prepared, std::string& error) {
    CameraProfile profile;
    const bool embedded = options.camera_profile_embedded;
    const fs::path source = embedded ? path : utf8_path(options.camera_profile_path);
    if (!load_camera_profile(source, embedded, /*metadata_only=*/false, profile, error)) return false;
    profile.info.requested = true;
    profile.info.source = embedded ? "embedded" : "file";
    if (!embedded) profile.info.path = options.camera_profile_path;
    const double cct = options.temperature_k.value_or(probe.metadata.as_shot_temperature_k.value_or(0.0));
    prepared = prepare_tables(std::move(profile), cct);
    return true;
}

bool apply_camera_profile(FloatImage& image, CameraProfile& profile, double white_cct) {
    auto prepared = prepare_tables(profile, white_cct);
    const bool ok = apply_camera_profile(image, prepared);
    profile.info = std::move(prepared.info);
    return ok;
}

bool apply_camera_profile(FloatImage& image, PreparedCameraProfile& prepared) {
    if (image.width == 0 || image.height == 0 ||
        image.rgb.size() != std::size_t(image.width) * image.height * 3) return false;
    if (!prepared.changes_pixels()) return true;

    auto& info = prepared.info;
    auto view = [](const ProfileTable& table, int encoding) {
        return table.valid() ? TableView{table.data.data(), table.hue, table.sat, table.val, encoding}
                             : TableView{};
    };
    const auto hue_view = view(prepared.hue_sat, info.hue_sat_encoding);
    const auto look_view = view(prepared.look, info.look_encoding);
    if ((hue_view.data && hue_view.val < 2 && hue_view.encoding == 1) ||
        (look_view.data && look_view.val < 2 && look_view.encoding == 1))
        info.encoding_ignored_for_2_5d = true;

    const auto& matrices = bridge();
    const size_t pixels = std::size_t(image.width) * image.height;
    for (size_t p = 0; p < pixels; ++p) {
        float* pixel = image.rgb.data() + p * 3;
        double v[3] = {pixel[0], pixel[1], pixel[2]};
        double d50[3];
        for (int i = 0; i < 3; ++i)
            d50[i] = matrices.to_d50[std::size_t(i) * 3] * v[0] +
                     matrices.to_d50[std::size_t(i) * 3 + 1] * v[1] +
                     matrices.to_d50[std::size_t(i) * 3 + 2] * v[2];
        float r = float(d50[0]), g = float(d50[1]), b = float(d50[2]);
        if (hue_view.data) apply_table(r, g, b, hue_view);
        if (look_view.data) apply_table(r, g, b, look_view);
        const double worked[3] = {r, g, b};
        for (int i = 0; i < 3; ++i)
            pixel[i] = float(matrices.to_d65[std::size_t(i) * 3] * worked[0] +
                             matrices.to_d65[std::size_t(i) * 3 + 1] * worked[1] +
                             matrices.to_d65[std::size_t(i) * 3 + 2] * worked[2]);
    }
    info.applied = true;
    info.reason.clear();
    return true;
}

}  // namespace spkhost
