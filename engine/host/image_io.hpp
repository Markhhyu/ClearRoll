// image_io.hpp -- what the host reads: RAW (LibRaw), TIFF, JPEG, PNG.
//
// The engine develops scene-linear radiance in linear ProPhoto RGB, top row
// first (`io.input_color_space` = "ProPhoto RGB", `input_cctf_decoding`
// false -- the convention `spk_open` and the macOS app's `ImageDecoder` share).
// Everything hard about external files is at that boundary (AGENTS.md traps
// 11 and 12), so this file is where a display-encoded file is decoded:
//
//   * RAW -> LibRaw, linear ProPhoto (`spk::io::decode_raw_*`).
//   * TIFF/JPEG/PNG with an embedded matrix/TRC ICC profile -> that profile's
//     curves off, its D50 colorants to XYZ, XYZ to linear ProPhoto. This is
//     what ColorSync/Core Image do for the same file on macOS.
//   * JPEG/PNG/8-bit TIFF without a profile -> sRGB (the web's and every
//     camera's default; Core Image assumes the same).
//   * 16-bit or float TIFF without a profile -> linear ProPhoto, as the macOS
//     decoder treats it (`ImageDecoder.swift`: an untagged deep TIFF is the
//     app's own linear export).
#pragma once

#include <array>
#include <cmath>
#include <cstdint>
#include <filesystem>
#include <optional>
#include <string>
#include <vector>

#include "io/raw_decoder.hpp"
#include "dng_metadata.hpp"
#include "exif_fields.hpp"

namespace spkhost {

struct LensCorrectionInfo {
    bool available = false, applied = false;
    std::string profile, reason;
    bool distortion = false, tca = false, vignetting = false;
    double scale = 1;
    double focus_distance_m = 1000;
    bool focus_distance_assumed = true;
    // WP-3I §6.2: "auto" for the EXIF match, "manual" for decode.lens_selection.
    std::string selection = "auto";
    // What the caller asked for, echoed for the panel and for Agent inspection.
    std::string requested_camera, requested_lens;
    std::optional<double> requested_focal_mm, requested_aperture;
};

// WP-3I §6.2: a manual lens choice. `lens` is required; the other fields fall
// back to EXIF. Matching still goes through the pinned Lensfun database.
struct LensSelection {
    std::string camera, lens;
    std::optional<double> focal_mm, aperture;
};

// WP-3I §6.3: independent sub-switches for the Lensfun correction. A missing
// field means true, which is exactly the old "profile has it, so it is on".
struct LensEffects {
    bool distortion = true, tca = true, vignetting = true;
};

struct Metadata {
    std::string make, model, lens, datetime_original;
    std::optional<double> iso, shutter_s, aperture, focal_mm;
    std::optional<double> exposure_program, exposure_bias_ev, focal_35mm;
    ExifValues extra_exif;
    std::optional<LensCorrectionInfo> lens_correction;
    // WP-3I: the camera profile and the DNG opcode inventory. Both are
    // always reported for a file that could carry them, even when the decode
    // options did not ask for them (requested/applied say which).
    std::optional<ProfileInfo> profile;
    std::optional<LensOpcodeInfo> lens_opcodes;
    std::optional<ColorCalibrationInfo> color_calibration;
    int orientation = 1;   // EXIF 1..8, of the file as stored
    // RAW only: the as-shot illuminant as Temperature/Tint (white_balance.hpp).
    std::optional<double> as_shot_temperature_k, as_shot_tint;
};

enum class FileKind { Raw, Tiff, Jpeg, Png, Heic, Exr, Unknown };
const char* kind_name(FileKind kind);
FileKind sniff_kind(const std::filesystem::path& path);

struct Probe {
    FileKind kind = FileKind::Unknown;
    uint32_t width = 0, height = 0;   // as displayed (orientation applied)
    Metadata metadata;
    // WP-3I decode-side requests that also steer lens matching (`open`,
    // `redecode`, `prefetch` fill them from DecodeOptions before `inspect_lens`).
    std::optional<LensSelection> lens_selection;
    LensEffects lens_effects;
};
bool probe_file(const std::filesystem::path& path, Probe& out, std::string& error);

// Input colour profile provenance for non-RAW files.
struct InputProfileInfo {
    // "embedded-icc" | "assumed-linear-prophoto" | "assumed-srgb" | "user-override"
    std::string source;
    std::string profile_name;
};

// A 3-channel float image, top row first, tightly packed.
struct FloatImage {
    uint32_t width = 0, height = 0;
    std::vector<float> rgb;
    std::optional<spk::io::RawDecodeTimings> raw_timings;
    std::optional<spk::io::RawMetadata> raw_metadata;
    std::optional<InputProfileInfo> input_profile;
    std::vector<std::uint32_t> clipped_pixels;

    // Require evidence on both sides of a fractional sampling coordinate.
    bool clipped_at(double x, double y) const {
        if (clipped_pixels.empty() || !(x>=0 && y>=0 && x<=width-1 && y<=height-1)) return false;
        auto bit = [&](uint32_t xx, uint32_t yy) {
            const size_t i = size_t(yy)*width + xx;
            return (clipped_pixels[i/32] & (1u << (i%32))) != 0;
        };
        const auto x0=uint32_t(x), y0=uint32_t(y);
        const auto x1=uint32_t(std::ceil(x)), y1=uint32_t(std::ceil(y));
        return bit(x0,y0) && bit(x0,y1) && bit(x1,y0) && bit(x1,y1);
    }
};

struct Rgba8 {
    uint32_t width = 0, height = 0;
    std::vector<uint8_t> rgba;
};

// The frame the engine develops: linear ProPhoto, orientation applied.
struct DecodeOptions {
    std::string raw_mode = "compatible16";   // or "headroom"
    // R2: a custom white balance at decode (RAW, both decode modes).
    std::optional<double> temperature_k, tint;
    bool lens_correction = false;
    // A first, low-latency RAW look: LibRaw's fast half-resolution output (no
    // demosaic). The session is re-decoded at full resolution afterwards.
    bool half_size = false;
    // Non-RAW input colour space override: "auto" | "srgb" | "display-p3" | "adobe-rgb" | "linear-prophoto".
    std::string input_color_space_override = "auto";

    // --- WP-3I: every pixel-changing capability is opt-in (design §2.1) -----
    // decode.camera_profile: source "embedded" (a DNG's own profile) or "file".
    bool camera_profile_requested = false;
    bool camera_profile_embedded = true;
    std::string camera_profile_path;
    // decode.lens_opcodes = "apply": consume the DNG's OpcodeList3.
    bool apply_lens_opcodes = false;
    // decode.color_calibration: "decoder" (HEAD: LibRaw's single branch) or
    // "dng-dual" (interpolate ColorMatrix1/2 at the frame's white point).
    std::string color_calibration = "decoder";
    // decode.lens_selection / decode.lens_effects: honoured by every lens path.
    std::optional<LensSelection> lens_selection;
    LensEffects lens_effects;

    // CPU-only calibration and validation must run before upload. Camera
    // profiles are checked separately at the actual frame white point.
    bool requires_cpu_decode() const {
        return apply_lens_opcodes || color_calibration == "dng-dual" ||
               (!input_color_space_override.empty() && input_color_space_override != "auto");
    }
    // §6.3: the three sub-switches all off means "the master switch is on but
    // there is nothing to do", which must succeed without touching pixels.
    bool lens_effects_all_off() const {
        return !lens_effects.distortion && !lens_effects.tca && !lens_effects.vignetting;
    }
};
// Thrown as a plain error string prefixed "unsupported:" when a decode option
// cannot be honoured for this file.
constexpr const char* kUnsupportedPrefix = "unsupported: ";
struct PreparedCameraProfile;
bool decode_linear_prophoto(const std::filesystem::path& path, const DecodeOptions& options,
                            FloatImage& out, Probe& probe, std::string& error,
                            PreparedCameraProfile* prepared = nullptr);

// A display thumbnail, sRGB 8-bit, orientation applied, long edge <= long_edge.
// RAW: the embedded preview when there is one, else a half-size decode.
// embedded_only forbids that fallback and all non-RAW decoding.
bool thumbnail(const std::filesystem::path& path, uint32_t long_edge, Rgba8& out,
               std::string& source, std::string& error, bool embedded_only = false);

// libjpeg's DCT scale is 1, 1/2, 1/4 or 1/8. This is the coarsest of those
// whose long side is still at least `long_edge` (1 when the request is larger
// than half the image, or when `long_edge` is 0). The thumbnail then area-shrinks
// the rest of the way. SPEKTRALAB_THUMB_JPEG=stb keeps the stb decoder;
// `full` uses libjpeg without this scale.
int jpeg_thumbnail_scale_denom(uint32_t width, uint32_t height, uint32_t long_edge);

// --- helpers shared with the writers ---------------------------------------

// Area-average resize of an interleaved float image.
void resize_area(const float* src, uint32_t sw, uint32_t sh, uint32_t channels,
                 uint32_t dw, uint32_t dh, std::vector<float>& dst);
// Apply an EXIF orientation (1..8) to an interleaved image of `channels`.
template <typename T>
void apply_orientation(std::vector<T>& pixels, uint32_t& width, uint32_t& height,
                       uint32_t channels, int orientation);

// A matrix/TRC RGB colour space read from an ICC profile (or built in).
struct Trc {
    enum class Kind { Gamma, Table, Para } kind = Kind::Gamma;
    double gamma = 1.0;
    std::vector<double> table;   // 0..1
    int para_type = 0;
    std::array<double, 7> p{};   // g a b c d e f
    double decode(double v) const;
};
struct RgbSpace {
    std::array<double, 9> to_xyz_d50{};   // row-major, linear RGB -> PCS XYZ
    std::array<Trc, 3> trc;
    std::string description;
};
bool parse_icc(const std::vector<uint8_t>& icc, RgbSpace& out, std::string& error);
RgbSpace srgb_space();
RgbSpace display_p3_space();
RgbSpace adobe_rgb_space();
RgbSpace linear_prophoto_space();
// Encoded values (any range) -> linear ProPhoto, in place, 3 channels.
void to_linear_prophoto(const RgbSpace& space, std::vector<float>& rgb);

}  // namespace spkhost
