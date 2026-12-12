#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <string>
#include <vector>

namespace spk::io {

// The limit applies to one decode; callers still serialize full-size RAW jobs.
// SPEKTRALAB_RAW_THREADS overrides the default min(8, logical CPUs), clamped to
// the available logical CPUs. An invalid override is a configuration error.
bool raw_openmp_enabled() noexcept;
unsigned raw_worker_limit();

// OpenMP settings belong to the thread making the call. Restore them on every
// exit, including failed decodes, so embedding applications keep their policy.
class RawDecodeThreadScope {
public:
    RawDecodeThreadScope();
    ~RawDecodeThreadScope();
    RawDecodeThreadScope(const RawDecodeThreadScope&) = delete;
    RawDecodeThreadScope& operator=(const RawDecodeThreadScope&) = delete;
    unsigned workers() const noexcept { return workers_; }
private:
    unsigned workers_ = 1;
    int previous_threads_ = 1, previous_dynamic_ = 0, previous_levels_ = 1;
};

struct RawDecodeTimings {
    double open_ms = 0.0;
    double unpack_ms = 0.0;
    double process_ms = 0.0;
    double convert_ms = 0.0;
    double total_ms = 0.0;
    bool openmp_enabled = false;
    // Configured upper bound, not a claim every LibRaw stage uses this many.
    unsigned workers = 1;
    // compatible16 only: decoded.rgb was packed straight from LibRaw's
    // four-channel image under an identity output curve, so the legacy
    // dcraw_make_mem_image 16-bit round trip did not run.
    bool fused_pack = false;
};

struct RawSourceSizes {
    std::uint32_t raw_width = 0, raw_height = 0;
    std::uint32_t width = 0, height = 0;
    std::uint32_t iwidth = 0, iheight = 0;
    std::uint32_t top_margin = 0, left_margin = 0;
    double pixel_aspect = 1.0;
};

// One DNG calibration set (ColorMatrix1/2 and the optional companions) exactly
// as LibRaw parsed it from IFD0. Values are float because that is the precision
// LibRaw stores (`libraw_dng_color_t`); every consumer converts to double once
// (AGENTS.md Trap 6 keeps the render path float32, the setup maths is float64).
struct RawDngCalibration {
    bool has_color_matrix = false;
    bool has_forward_matrix = false;
    bool has_camera_calibration = false;
    // CalibrationIlluminant1/2: an EXIF light-source code (DNG's
    // `dng_illuminant`), 0 = unknown/absent. LibRaw inits the field to 0xffff
    // when the tag is missing; that is normalised to 0 here.
    std::uint16_t illuminant = 0;
    // ColorMatrix: XYZ (D50 PCS) -> camera, row-major (DNG 1.7 tag 50721/50722).
    std::array<float, 9> camera_from_xyz{};
    // ForwardMatrix: camera -> XYZ (D50 PCS), row-major, first three columns of
    // LibRaw's 3 x 4 storage (tag 50964/50965). Only meaningful when
    // `has_forward_matrix`.
    std::array<float, 9> xyz_from_camera{};
    // CameraCalibration (tag 50723/50724), row-major; identity when absent.
    std::array<float, 9> camera_calibration{1, 0, 0, 0, 1, 0, 0, 0, 1};
};

struct RawMetadata {
    std::string libraw_version;
    std::uint32_t libraw_capabilities = 0;
    std::string make, model, decoder_name;
    RawSourceSizes sizes_before_postprocess;
    int raw_flip = 0;
    std::array<float, 4> camera_whitebalance{};
    // scale_colors() replaces daylight pre_mul with the selected WB and
    // normalises it. These are the multipliers after that processing step.
    std::array<float, 4> post_scale_pre_mul{};
    bool as_shot_wb_applied = false;
    std::uint32_t black = 0;
    // Includes common black; a repeated spatial black pattern, if present,
    // remains separate because it cannot be represented by four scalars.
    std::array<std::uint32_t, 4> black_level_per_channel{};
    std::uint32_t black_pattern_rows = 0, black_pattern_cols = 0;
    std::vector<std::uint32_t> black_pattern;
    std::uint32_t white_level = 0;
    // All zero means the camera did not supply per-channel white levels.
    std::array<std::uint32_t, 4> camera_white_level_per_channel{};
    std::uint32_t postprocess_black = 0, postprocess_maximum = 0;
    std::uint32_t process_warnings = 0;
    // Row-major 3 x 4 camera-to-linear-sRGB matrix used by LibRaw.
    std::array<float, 12> rgb_cam{};
    int colour_channels = 0;
    // XYZ -> camera, the same D65 calibration used for host Kelvin/tint.
    std::array<float, 9> camera_from_xyz{};
    // DNG dual-illuminant calibration (tags 50721/50722/50723/50724/50778/
    // 50779/50964/50965). LibRaw never interpolates these: `identify()` picks
    // one branch (D65 first) for `cam_xyz` and `rgb_cam`, so the only consumer
    // is `io/dng_color_calibration.hpp`. `dng_has_dual_calibration` is the
    // structural "both ColorMatrix1 and ColorMatrix2 were parsed" flag; it does
    // NOT mean the illuminants are usable for interpolation (see
    // `DualIlluminant::validate()`).
    std::array<RawDngCalibration, 2> dng_calibration{};
    bool dng_has_dual_calibration = false;
    // AnalogBalance tag 50727 (DNG default is all ones). Non-identity values are
    // not supported by the dual-illuminant path and must be reported, never
    // silently folded in.
    std::array<float, 4> dng_analog_balance{1, 1, 1, 1};
    // OpcodeList1/2/3 (tags 51008/51009/51022) raw payload bytes, indexed by
    // stage. Empty when the tag is absent. Copied out of LibRaw because its
    // pointers are freed with the LibRaw instance; LibRaw caps one list at
    // 4 MiB, so a larger tag is not visible here (report zero bytes).
    std::array<std::vector<std::uint8_t>, 3> dng_opcode_lists{};
    // The matrix is LibRaw's actual camera-to-
    // ProPhoto matrix, captured at its float conversion boundary. The scale
    // restores the min-WB exposure convention after max-WB normalisation
    // only in headroom mode. Captured in both modes for source-neutral picking.
    bool headroom_enabled = false;
    double white_balance_exposure_restore = 1.0;
    std::array<float, 12> camera_to_output{};
};

struct DecodedRaw {
    std::uint32_t width = 0, height = 0;
    // Packed top-down RGB, with RAW orientation already applied by LibRaw.
    // Linear LibRaw ProPhoto (output_color=4). Compatible16 is in [0,1] and
    // comes from a clipped/quantised uint16 result. Opt-in headroom retains
    // negative RGB from the colour matrix and values above one. Both policies
    // still use LibRaw's integer black subtraction and uint16 demosaicing;
    // neither recovers clipped sensor samples or below-black sensor values.
    std::vector<float> rgb;
    // One bit per oriented output pixel. Empty if no supported Bayer cell
    // reached the camera's white levels in every CFA component.
    std::vector<std::uint32_t> clipped_pixels;
    RawMetadata metadata;
    RawDecodeTimings timings;
};

namespace detail {

// DNG tag-presence rule, shared with the host's mirror
// (`engine/host/color_calibration.cpp::floats_present`) and exposed here so the
// tests can pin it and the host has one definition to copy.
//
// LibRaw leaves an absent numeric DNG tag (ColorMatrix1/2, ForwardMatrix1/2,
// CameraCalibration1/2) as all zeros and marks a missing CalibrationIlluminant
// with 0xffff, so "present" has to be inferred from the values: any non-zero
// entry means the tag was parsed. NaN (and +/-Inf) counts as present -- a
// broken calibration must reach `DualIlluminant::validate()` as
// `non_finite_matrix`, never be mistaken for an absent tag and silently
// degrade a dual-illuminant DNG to `single_illuminant` (review finding R-6).
bool dng_floats_present(const float* values, std::size_t count) noexcept;

// Fused compatible16 pack: read LibRaw's four-channel uint16 camera-RGB
// plane at the oriented coordinates of sizes.flip (0..7, the same mapping
// as LibRaw::copy_mem_image) and write packed top-down float RGB. The caller
// must have installed the exact 16-bit curve dcraw_make_mem_image would
// install and proved every one of its 65536 entries is an identity; the
// sample conversion is then the legacy path's double division by 65535.0.
// image holds width * height interleaved RGBA samples; the fourth channel
// is ignored. Returns false with error set for an unsupported flip or a
// geometry that cannot be indexed, leaving rgb and the output sizes alone.
bool pack_identity_curve_rgb16(const std::uint16_t* image,
                               std::uint32_t width,
                               std::uint32_t height,
                               int flip,
                               unsigned workers,
                               std::vector<float>& rgb,
                               std::uint32_t& output_width,
                               std::uint32_t& output_height,
                               std::string& error);

}  // namespace detail

// Fixed compatibility policy matching tools/rawpy_to_f32.py: full-size AHD,
// valid camera/as-shot WB, ProPhoto, gamma=(1,1), output_bps=16, bright=1,
// no automatic brightening or maximum adjustment, highlight clipping, and
// default RAW orientation. scale_colors() remains enabled for WB and scaling.
// No user black/white overrides, exposure adjustment, ICC profile or resize.
// On failure, out is unchanged and error describes the failed stage.
bool decode_raw_compatible(const std::filesystem::path& source,
                           DecodedRaw& out, std::string& error, bool half_size = false);

// The same policy with caller-chosen white-balance multipliers (R, G, B, G2;
// LibRaw's user_mul) in place of the as-shot ones. nullptr is the overload
// above. Used by spektralab-host for Temperature/Tint at decode.
// half_size asks LibRaw for its fast half-resolution output (no demosaic), used
// for the first, low-latency look before the full decode replaces it.
bool decode_raw_compatible(const std::filesystem::path& source, const std::array<float, 4>* user_mul,
                           DecodedRaw& out, std::string& error, bool half_size = false);

// Experimental expanded-output policy for conventional three-colour Bayer
// RAW only. As-shot WB is normalised by its largest multiplier (highlight=1)
// before uint16 AHD demosaicing. LibRaw's actual ProPhoto matrix is evaluated
// without output clipping, then exposure is restored by 1/min(applied WB).
// This is not an all-float RAW decoder. AHD can change with scaling, so even
// non-clipped pixels need not equal the compatibility policy byte for byte.
// Unsupported sensor/layout/WB cases fail explicitly; compatible16 is never
// substituted. On failure, out is unchanged.
bool decode_raw_headroom(const std::filesystem::path& source,
                         DecodedRaw& out, std::string& error, bool half_size = false);

// The same expanded-output policy with caller-selected RAW white balance.
// The applied multipliers are still max-normalised before AHD and exposure
// restoration uses that actual selected WB, not the camera's as-shot value.
bool decode_raw_headroom(const std::filesystem::path& source, const std::array<float, 4>* user_mul,
                         DecodedRaw& out, std::string& error, bool half_size = false);

// P2-2: Unpack-only Bayer RAW path for Vulkan GPU demosaicing and real-time
// GPU white-balance adjustment. Returns true on success; if the file is an
// unsupported sensor/layout (e.g. X-Trans, Foveon, floating-point DNG, white
// patch WB override, or already-demosaiced DNG), sets `supported = false` and
// returns false so callers fall back to CPU `decode_raw_*`.
struct UnpackedBayerRaw {
    std::uint32_t width = 0, height = 0;               // active crop before flip
    std::uint32_t output_width = 0, output_height = 0; // oriented final dimensions
    int flip = 0;                                      // LibRaw orientation 0..7
    std::array<std::uint8_t, 4> cfa{0, 1, 1, 2};       // 0=R, 1=G, 2=B per 2x2 slot
    std::array<float, 4> black{};                      // per 2x2 slot black level
    std::array<float, 4> white{};                      // per 2x2 slot saturation before white balance
    float inv_span = 1.0f;                             // 1 / (maximum - black)
    std::array<float, 4> scale{};                      // per 2x2 slot: wb_norm * inv_span
    std::array<float, 4> wb_norm{};                    // normalized R, G, B, G2 multipliers
    std::array<float, 4> as_shot_wb{};                 // unnormalized R, G, B, G2 cam_mul
    std::array<float, 9> camera_to_output{};           // row-major 3x3 camera -> linear ProPhoto
    double exposure_restore = 1.0;
    bool headroom = false;
    bool half_size = false;
    std::vector<std::uint16_t> bayer;                  // tight active crop width * height
    std::vector<std::uint32_t> clipped_pixels;         // oriented clipping mask
    RawMetadata metadata;
    RawDecodeTimings timings;
};
bool unpack_bayer_raw(const std::filesystem::path& source,
                      const std::array<float, 4>* user_mul,
                      bool headroom, bool half_size,
                      bool& supported, UnpackedBayerRaw& out, std::string& error);

}  // namespace spk::io
