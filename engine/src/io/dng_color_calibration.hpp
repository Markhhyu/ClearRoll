// dng_color_calibration.hpp -- the DNG dual-illuminant colour maths (WP-3I).
//
// Everything here is host-side float64 over 3x3 matrices and two white points:
// it reads the calibration LibRaw parsed out of a DNG (`io/raw_decoder.hpp`'s
// `RawMetadata::dng_calibration`) and reproduces what the Adobe DNG SDK does
// between "this file has ColorMatrix1/2" and "here is the camera-to-XYZ and
// camera-to-ProPhoto matrix for this white point". No pixel is touched here;
// the decode path stays byte-for-byte what it was (design §2.2).
//
// Sources, one per formula (design §11):
//   * DNG 1.7.0.0 §Camera Profiles -- "If two or three sets of color
//     calibration tags are included, then the raw converter should interpolate
//     between the calibrations based on the white balance selected by the user."
//   * Adobe DNG SDK 1.4 `dng_camera_profile.cpp::IlluminantToTemperature()`.
//   * Adobe DNG SDK 1.4 `dng_color_spec.cpp::FindXYZtoCamera()` (weight g,
//     element-wise interpolation of ColorMatrix / ForwardMatrix /
//     CameraCalibration).
//   * Adobe DNG SDK 1.4 `dng_color_spec.cpp::SetWhiteXY()` (camera white,
//     `normalize1`, ForwardMatrix branch, `CameraToPCS`).
//   * Adobe DNG SDK 1.4 `dng_color_spec.cpp::MapWhiteMatrix()` (linearised
//     Bradford adaptation with the 0.1..10 scale limit).
//   * Adobe DNG SDK 1.4 `dng_color_spec.cpp::NeutralToXY()` (30 passes,
//     |dx|+|dy| < 1e-7, average of the last two estimates on oscillation).
//   * Adobe DNG SDK 1.4 `dng_xy_coord.cpp` (`XYtoXYZ` clamp, D50 PCS white).
//   * Adobe DNG SDK 1.4 `dng_camera_profile.cpp::NormalizeForwardMatrix()`.
//
// LibRaw itself never interpolates: `metadata/identify.cpp` picks one branch
// (D65 first, see `LibRaw::identify`) for `cam_xyz`/`rgb_cam`. So when the
// interpolated matrix equals the branch LibRaw used, the whole construction
// must reduce to the identity -- that is the invariant this file is tested
// against (`CM1 == CM2` => `|G - I| <= 1e-12` in float64 and `<= 1e-6` after
// the float32 marshalling, design §3.6 / §15-Errata-1).
//
// Matrix convention: `spk::Mat3` is row-major, exactly as DNG stores
// ColorMatrix ("XYZ (D50) -> camera", rows are camera channels) and
// ForwardMatrix ("camera -> XYZ (D50)", rows are XYZ channels). Marshalling to
// the kernels goes through `spk::row_major()` / `spk::transposed()` from
// `core/numeric.hpp` (AGENTS.md Trap 20) -- never through a hand-written
// multiplication order.
#pragma once

#include <array>
#include <cstdint>
#include <string>

#include "core/numeric.hpp"

namespace spk::io {

struct RawMetadata;

// A CIE 1931 chromaticity. `y` must be positive for every conversion below.
struct XyCoord {
    double x = 0.0;
    double y = 0.0;
};

// CalibrationIlluminant1/2 -> colour temperature in kelvin, exactly the table
// in Adobe DNG SDK 1.4 `dng_camera_profile.cpp::IlluminantToTemperature()`.
// `illuminant` is an EXIF light-source code (DNG tag value `dng_illuminant`),
// 0 = lsUnknown. Returns 0 when the code cannot be interpolated (unknown,
// `lsOther`, or any code the SDK leaves out of the table) -- callers must treat
// 0 as "no usable calibration temperature", never substitute one.
double illuminant_temperature_k(std::uint16_t illuminant) noexcept;

// The inverse-temperature weight from `FindXYZtoCamera()`.
struct IlluminantWeight {
    // Weight of calibration 1: 1 = use ColorMatrix1, 0 = use ColorMatrix2
    // (the SDK spells it the same way around; writing it backwards is the
    // easiest bug to make here).
    double g = 1.0;
    double temperature1 = 0.0;
    double temperature2 = 0.0;
    // False when the SDK degrades to "calibration 1 only": a calibration
    // temperature is missing, both are equal, or the white temperature could
    // not be evaluated. `g` is then 1 by construction.
    bool interpolatable = false;
};

// `white_temperature` is the CCT of the white point the user selected (or the
// as-shot CCT), not the file's calibration temperature.
IlluminantWeight illuminant_weight(double temperature1, double temperature2,
                                   double white_temperature) noexcept;

// Element-wise calibration interpolation (`g * a + (1 - g) * b`), as
// `FindXYZtoCamera()` does for ColorMatrix / ForwardMatrix / CameraCalibration.
// No clamping: a bad g is a caller bug, not a value to hide.
spk::Mat3 interpolate_calibration(const spk::Mat3& a, const spk::Mat3& b, double g) noexcept;

// `dng_xy_coord.cpp::XYtoXYZ`: clamps both coordinates into (1e-6, 0.999999),
// rescales when x + y is too close to 1, and returns XYZ with Y = 1.
std::array<double, 3> xy_to_xyz(XyCoord white) noexcept;
// `dng_xy_coord.cpp::XYZtoXY`: falls back to the D50 PCS chromaticity when the
// sum is non-positive, as the SDK does.
XyCoord xyz_to_xy(const std::array<double, 3>& xyz) noexcept;

// The DNG/ICC profile connection space white (`dng_xy_coord.cpp` PCStoXY).
constexpr double kPcsWhiteX = 0.3457;
constexpr double kPcsWhiteY = 0.3585;
constexpr XyCoord kPcsWhite{kPcsWhiteX, kPcsWhiteY};
// `PCStoXYZ()`: the D50 PCS white in XYZ, Y = 1.
std::array<double, 3> pcs_white_xyz() noexcept;

// `dng_color_spec.cpp::MapWhiteMatrix`: linearised Bradford adaptation from
// white1 to white2. `MapWhiteMatrix(w, w)` is the identity to within
// floating-point noise; `MapWhiteMatrix(D50, D65)` matches the ICC Bradford
// D50->D65 matrix to ~1e-4 (the published matrix rounds the chromaticities).
spk::Mat3 map_white_matrix(XyCoord white1, XyCoord white2) noexcept;

// `dng_camera_profile.cpp::NormalizeForwardMatrix`: rescales the rows so that
// `forward * (1,1,1) == PCStoXYZ`. Returns false (and leaves `forward` alone)
// when a row sums to zero or a value is not finite, so the caller reports the
// file instead of rendering an infinite matrix.
bool normalize_forward_matrix(spk::Mat3& forward) noexcept;

// One calibration set: ColorMatrix1/2 plus the optional companions. `forward`
// in its normalized form (the DNG SDK normalizes both matrices when the colour
// spec is built).
struct CalibrationSet {
    bool has_color_matrix = false;
    bool has_forward_matrix = false;
    std::uint16_t illuminant = 0;
    spk::Mat3 camera_from_xyz;            // ColorMatrix, XYZ (D50) -> camera
    spk::Mat3 xyz_from_camera;            // ForwardMatrix, camera -> XYZ (D50)
    spk::Mat3 camera_calibration = spk::Mat3::identity();
};

// Everything `dng_color_spec::SetWhiteXY()` derives for one white point.
struct ColorSpec {
    // False when the white point or a matrix makes the SDK construction
    // impossible (zero camera white, singular matrix, non-finite values). The
    // callers must report this; they must not fall back to `decoder`.
    bool valid = true;
    double white_temperature_k = 0.0;
    double weight_g = 1.0;
    bool used_forward_matrix = false;
    spk::Mat3 camera_from_xyz;       // interpolated ColorMatrix
    spk::Mat3 xyz_from_camera;       // interpolated normalized ForwardMatrix
    spk::Mat3 camera_calibration;    // interpolated CameraCalibration
    spk::Mat3 pcs_from_camera;       // camera -> XYZ (D50 PCS) == CameraToPCS()
    // `colorMatrix * XYZ(white)`, divided by its maximum and pinned per channel
    // to [0.001, 1]: the SDK's camera white.
    std::array<double, 3> camera_white{};
};

// Why a file may not be used for `decode.color_calibration = 'dng-dual'`.
// Every value has a fixed, translatable message; none of them may be handled
// by silently falling back to the single-matrix path (design §3.5).
enum class DualCalibrationStatus {
    ok,
    single_illuminant,
    unknown_illuminant,
    equal_illuminant_temperatures,
    non_finite_matrix,
    singular_matrix,
    non_identity_analog_balance,
    non_identity_camera_calibration,
};

const char* dual_calibration_message(DualCalibrationStatus status) noexcept;

// The pair of calibration sets plus the file's analog balance, validated for
// dual-illuminant interpolation.
class DualIlluminant {
public:
    std::array<CalibrationSet, 2> calibrations{};
    std::array<double, 4> analog_balance{1.0, 1.0, 1.0, 1.0};

    // Checks presence, finiteness, invertibility, the illuminant table and the
    // identity of AnalogBalance / CameraCalibration. `ok` means both matrices
    // exist and have two distinct, known calibration temperatures.
    DualCalibrationStatus validate() const noexcept;

    // CCTs of calibration 1 and 2; 0 when the illuminant is not in the table.
    double temperature1() const noexcept;
    double temperature2() const noexcept;

    // Camera neutral -> white chromaticity, exactly `NeutralToXY()`: iterate
    // from the D50 PCS white, re-interpolating ColorMatrix at the current
    // estimate on every pass (max 30, convergence 1e-7, the average of the last
    // two estimates when the iteration oscillates).
    XyCoord neutral_to_xy(const std::array<double, 3>& neutral) const noexcept;

    // `FindXYZtoCamera()` + `SetWhiteXY()` for one white chromaticity.
    ColorSpec spec_for_white(XyCoord white) const noexcept;
    // The same construction for one explicit calibration set (weight already
    // applied). Used by the host to build the matrix it compares against and
    // by `dng_prophoto_from_camera()`; not part of the dual path itself.
    ColorSpec spec_for_calibration(const CalibrationSet& calibration, XyCoord white) const noexcept;

private:
    CalibrationSet interpolated_set(double g) const noexcept;
};

// Converts the LibRaw-parsed tags captured in `RawMetadata` into the pair above.
// Matrices stay float until here because LibRaw stores them as float.
DualIlluminant dual_illuminant_from_metadata(const RawMetadata& metadata) noexcept;

// The ProPhoto side of the re-derivation.
//
// The DNG PCS is XYZ D50 and the camera profile's `CameraToPCS()` maps the
// camera onto it. The repo's decoded frames are LibRaw "ProPhoto D65", i.e. the
// ROMM/ProPhoto primaries with the PCS white (LibRaw `convert_to_rgb()`
// composes `prophoto_rgb` over a row-normalised `rgb_cam`, so a neutral decodes
// to (1,1,1)). `dng_prophoto_from_camera()` is therefore
//
//     Q * CameraToPCS * diag(camera_white)
//
// where `Q` is the ROMM ProPhoto RGB<-XYZ matrix for the D50 PCS white and
// `diag(camera_white)` bridges the DNG's white-balanced camera coordinates (a
// neutral carries the camera white's chroma, `CameraToPCS * camera_white ==
// PCStoXYZ`) to the decoder's (a neutral is (1,1,1), because `scale_colors()`
// divides by the as-shot neutral and LibRaw row-normalises `rgb_cam`). With
// that diagonal `M * (1,1,1) == (1,1,1)` up to rounding, so grey stays grey.
// This is the `M_old` construction of §3.6 (design §15-Errata-2): the caller
// must build the current matrix with this function for the calibration LibRaw
// selected, not pass LibRaw's `camera_to_output` directly, because the two
// normalisations differ (see `prophoto_gain()` below).
spk::Mat3 dng_prophoto_from_camera(const CalibrationSet& calibration, XyCoord white) noexcept;

struct ProPhotoGain {
    spk::Mat3 camera_to_prophoto;   // M_new = s * M_unnorm: interpolated camera->ProPhoto
    spk::Mat3 prophoto_from_prophoto;  // G = M_new * M_old^-1, applied to decoded pixels
    spk::Mat3 m_old;                // caller-supplied current matrix
    double scale = 1.0;             // s
    double weight_g = 1.0;
};

// Design §3.6 (round 2, §15-Errata-1/2), the frozen composition for one frame:
//
//     n        = (1,1,1)
//     M_unnorm = Q * PCSfromCamera(white) * diag(camera_white)   // no green scaling
//     s        = [M_old*n]_g / [M_unnorm*n]_g                    // M_old is the numerator
//     M_new    = s * M_unnorm
//     G        = M_new * M_old^-1
//
// `m_old` must be the matrix that produced the pixels `G` is applied to, built
// with `dng_prophoto_from_camera()` for the calibration LibRaw selected
// (`RawMetadata::camera_from_xyz`) and the frame white. The two normalisations
// are not interchangeable (§15-Errata-2): LibRaw normalises `rgb_cam` rows by
// the D65 camera response, while the SDK normalises `PCStoCamera` by
// `max(PCStoCamera * PCStoXYZ)` and then inverts it. On the A7 IV DNG colour
// matrix they differ by roughly `diag(0.38, 1.00, 0.72)` in ProPhoto channels;
// mixing them leaves `G` with a fixed colour cast even when `CM1 == CM2`, so
// `|G - I| <= 1e-12` is unreachable. "Same construction" means the same
// normalisation convention: `dng_prophoto_from_camera()` returns
// `Q * CameraToPCS * diag(camera_white)` divided by its green row sum, so
// `[M_old*n]_g == 1`; `prophoto_gain()` keeps `M_unnorm` unscaled and lets `s`
// carry that normalisation, which is why the formula above is the general form
// (a consumer that drops the scaling is still covered by it).
//
// Why `M_old` is the numerator (§15-Errata-1): the invariant is
// `[G * M_old * n]_g == [M_old * n]_g` (a grey pixel keeps the HEAD green
// level), and `G * M_old = M_new = s * M_unnorm`, hence
// `s = [M_old*n]_g / [M_unnorm*n]_g`. The round-1 contract wrote
// `s = [M_new*n]_g/[M_old*n]_g`; because `M_new` already contains `s` that is
// the self-referential `s = s*u/o` (`u = [M_unnorm*n]_g`, `o = [M_old*n]_g`),
// which has only the degenerate readings `s = 0` (a black frame) or `u == o`
// (no scaling needed), and reading it as an assignment applies the ratio twice
// (`s*u^2/o`). Neither holds the neutral level, which is why this file uses the
// corrected direction.
//
// `n = (1,1,1)` is the neutral camera pixel of this repo's decoded frames:
// LibRaw row-normalises `rgb_cam` by the D65 camera response and
// `scale_colors()` divides by the as-shot neutral, so a neutral lands on
// `(1,1,1)` and `M_unnorm * n` is the neutral after the ProPhoto mapping.
//
// Returns false with a message when `m_old` is singular or the white point
// produces a non-finite matrix; never returns a half-built gain.
bool prophoto_gain(const DualIlluminant& dual, XyCoord white, const spk::Mat3& m_old,
                   ProPhotoGain& out, std::string& error) noexcept;

// Row-major float marshalling for the host/engine boundary. `to_row_major`
// keeps the DNG orientation; `to_transposed_row_major` is only for consumers
// whose kernel documents the transposed convention (Trap 20). Both go through
// the repo helpers so a future convention change is one edit.
std::array<float, 9> matrix_to_row_major(const spk::Mat3& matrix) noexcept;
std::array<float, 9> matrix_to_transposed_row_major(const spk::Mat3& matrix) noexcept;

// CCT of a chromaticity along the Robertson (1968) isotemperature table, as
// `dng_temperature` / `engine/host/white_balance.cpp` compute it. Exposed
// because `neutral_to_xy()` needs it internally and the tests compare both
// against hand-computed values. Returns 0 when the table cannot bracket the
// point (the SDK returns a clamped temperature instead; both are "not
// interpolatable" for this file).
double xy_temperature_k(XyCoord white) noexcept;

// Linear ProPhoto (ROMM, D50) RGB <- XYZ, used as `Q` above. Exposed so the
// host can bridge an XYZ frame and so the tests can prove the orientation.
const spk::Mat3& prophoto_from_xyz() noexcept;

}  // namespace spk::io
