// WP-3I engine test: DNG dual-illuminant colour calibration maths.
//
// Scope: the pure setup maths in `io/dng_color_calibration.hpp` and the LibRaw
// tag capture in `io/raw_decoder.hpp`'s `RawMetadata`. There is no RAW fixture
// and no pixel path here -- the decoder's pixel functions are deliberately
// untouched (design §2.2 "default path is byte-for-byte HEAD"), and the file
// name comes from the WP-3I task scope, not from a GPU dependency.
//
// Every synthetic matrix below is a test fixture, not a measurement:
//   * `kColorMatrix1` is LibRaw 0.22.3's `adobe_coeff` entry for "ILCE-7M4"
//     (`src/tables/colordata.cpp:1776-1777`), scaled from its 1024 fixed-point
//     form. It is a published open-source table, `estimated` in the design's
//     sense -- it is NOT the vendor's ColorMatrix1 and no ΔE00 claim is made.
//   * `kColorMatrix2` is a synthetic warm-light variant; no camera has been
//     measured here.
// Reference values marked "hand" were produced with an independent float64
// implementation of the cited DNG SDK formula (see the design §11 sources) and
// are compared at 1e-12; the ICC Bradford matrix is an external cross-check at
// a looser tolerance because it rounds the D50 chromaticity.
#include "io/dng_color_calibration.hpp"
#include "io/raw_decoder.hpp"

#include <array>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

using spk::Mat3;
using spk::io::CalibrationSet;
using spk::io::ColorSpec;
using spk::io::DualCalibrationStatus;
using spk::io::DualIlluminant;
using spk::io::IlluminantWeight;
using spk::io::ProPhotoGain;
using spk::io::XyCoord;

int g_checks = 0;

void require(bool condition, const char* what) {
    ++g_checks;
    if (!condition) throw std::runtime_error(std::string("FAILED: ") + what);
}

double max_abs(const Mat3& m) {
    double worst = 0.0;
    for (int row = 0; row < 3; ++row)
        for (int col = 0; col < 3; ++col) worst = std::max(worst, std::fabs(m.m[row][col]));
    return worst;
}

void require_close(double got, double expected, double tolerance, const char* what) {
    ++g_checks;
    if (!(std::fabs(got - expected) <= tolerance)) {
        std::array<char, 256> message{};
        std::snprintf(message.data(), message.size(), "%s: got %.17g expected %.17g (tol %.3g)",
                      what, got, expected, tolerance);
        throw std::runtime_error(std::string("FAILED: ") + message.data());
    }
}

void require_matrix_close(const Mat3& got, const Mat3& expected, double tolerance,
                          const char* what) {
    for (int row = 0; row < 3; ++row)
        for (int col = 0; col < 3; ++col) {
            ++g_checks;
            if (!(std::fabs(got.m[row][col] - expected.m[row][col]) <= tolerance)) {
                std::array<char, 256> message{};
                std::snprintf(message.data(), message.size(),
                              "%s[%d][%d]: got %.17g expected %.17g (tol %.3g)", what, row,
                              col, got.m[row][col], expected.m[row][col], tolerance);
                throw std::runtime_error(std::string("FAILED: ") + message.data());
            }
        }
}

Mat3 matrix_from(const double values[9]) {
    Mat3 m;
    for (int row = 0; row < 3; ++row)
        for (int col = 0; col < 3; ++col) m.m[row][col] = values[row * 3 + col];
    return m;
}

// LibRaw's adobe_coeff "ILCE-7M4" table / 1024 (XYZ D50 -> camera).
constexpr double kColorMatrix1[9] = {
    7460.0 / 1024.0, -2365.0 / 1024.0, -588.0 / 1024.0,
    -5687.0 / 1024.0, 13442.0 / 1024.0, 2474.0 / 1024.0,
    -624.0 / 1024.0, 1156.0 / 1024.0, 6584.0 / 1024.0,
};
// Synthetic warm-light calibration (camera-axis scaling of the table above).
constexpr double kColorMatrix2[9] = {
    kColorMatrix1[0] * 1.02, kColorMatrix1[1], kColorMatrix1[2],
    kColorMatrix1[3], kColorMatrix1[4], kColorMatrix1[5],
    kColorMatrix1[6], kColorMatrix1[7], kColorMatrix1[8] * 0.97,
};

// DNG CalibrationIlluminant codes (EXIF light-source values).
constexpr std::uint16_t kIlluminantStandardLightA = 17;  // 2850 K
constexpr std::uint16_t kIlluminantD65 = 21;              // 6500 K
constexpr std::uint16_t kIlluminantD50 = 23;              // 5000 K
constexpr std::uint16_t kIlluminantOther = 255;           // not interpolatable

constexpr XyCoord kD65{0.3127, 0.3290};
constexpr XyCoord kD50{0.3457, 0.3585};

Mat3 interpolation_reference(const Mat3& a, const Mat3& b, double g) {
    Mat3 out;
    for (int row = 0; row < 3; ++row)
        for (int col = 0; col < 3; ++col)
            out.m[row][col] = a.m[row][col] * g + b.m[row][col] * (1.0 - g);
    return out;
}

// A valid pair: A (2850 K) + D65 (6500 K), identity analog balance and
// camera calibration.
DualIlluminant make_dual(const double* color1 = kColorMatrix1,
                         const double* color2 = kColorMatrix2,
                         std::uint16_t illuminant1 = kIlluminantStandardLightA,
                         std::uint16_t illuminant2 = kIlluminantD65) {
    DualIlluminant dual;
    dual.calibrations[0].has_color_matrix = true;
    dual.calibrations[0].illuminant = illuminant1;
    dual.calibrations[0].camera_from_xyz = matrix_from(color1);
    dual.calibrations[1].has_color_matrix = true;
    dual.calibrations[1].illuminant = illuminant2;
    dual.calibrations[1].camera_from_xyz = matrix_from(color2);
    return dual;
}

void test_illuminant_temperature() {
    // Adobe DNG SDK 1.4 dng_camera_profile.cpp::IlluminantToTemperature().
    require_close(spk::io::illuminant_temperature_k(0), 0.0, 0.0, "lsUnknown");
    require_close(spk::io::illuminant_temperature_k(kIlluminantOther), 0.0, 0.0, "lsOther");
    require_close(spk::io::illuminant_temperature_k(1), 5500.0, 0.0, "daylight");
    require_close(spk::io::illuminant_temperature_k(2), 4150.0, 0.0, "fluorescent");
    require_close(spk::io::illuminant_temperature_k(3), 2850.0, 0.0, "tungsten");
    require_close(spk::io::illuminant_temperature_k(4), 5500.0, 0.0, "flash");
    require_close(spk::io::illuminant_temperature_k(9), 5500.0, 0.0, "fine weather");
    require_close(spk::io::illuminant_temperature_k(10), 6500.0, 0.0, "cloudy");
    require_close(spk::io::illuminant_temperature_k(11), 7500.0, 0.0, "shade");
    require_close(spk::io::illuminant_temperature_k(12), 6400.0, 0.0, "daylight fluorescent");
    require_close(spk::io::illuminant_temperature_k(13), 5050.0, 0.0, "day white fluorescent");
    require_close(spk::io::illuminant_temperature_k(14), 4150.0, 0.0, "cool white fluorescent");
    require_close(spk::io::illuminant_temperature_k(15), 3525.0, 0.0, "white fluorescent");
    require_close(spk::io::illuminant_temperature_k(16), 2925.0, 0.0, "warm white fluorescent");
    require_close(spk::io::illuminant_temperature_k(17), 2850.0, 0.0, "standard light A");
    require_close(spk::io::illuminant_temperature_k(18), 5500.0, 0.0, "standard light B");
    require_close(spk::io::illuminant_temperature_k(19), 6500.0, 0.0, "standard light C");
    require_close(spk::io::illuminant_temperature_k(20), 5500.0, 0.0, "D55");
    require_close(spk::io::illuminant_temperature_k(21), 6500.0, 0.0, "D65");
    require_close(spk::io::illuminant_temperature_k(22), 7500.0, 0.0, "D75");
    require_close(spk::io::illuminant_temperature_k(23), 5000.0, 0.0, "D50");
    require_close(spk::io::illuminant_temperature_k(24), 3200.0, 0.0, "ISO studio tungsten");
}

void test_interpolation_weight() {
    // Endpoints and the inverse-temperature formula (design §3.3): g == 1 uses
    // ColorMatrix1, g == 0 uses ColorMatrix2.
    IlluminantWeight w = spk::io::illuminant_weight(2850.0, 6500.0, 2850.0);
    require(w.interpolatable && w.g == 1.0, "T == T1 must select calibration 1 exactly");
    w = spk::io::illuminant_weight(2850.0, 6500.0, 6500.0);
    require(w.interpolatable && w.g == 0.0, "T == T2 must select calibration 2 exactly");
    w = spk::io::illuminant_weight(2850.0, 6500.0, 6504.0);
    require(w.interpolatable && w.g == 0.0, "T > T2 must clamp to calibration 2");
    // Hand value: (1/5000 - 1/6500) / (1/2850 - 1/6500), mired linear.
    w = spk::io::illuminant_weight(2850.0, 6500.0, 5000.0);
    require(w.interpolatable, "5000 K between the calibrations must interpolate");
    require_close(w.g, 0.23424657534246582, 1e-15, "g(2850, 6500, 5000)");

    // The weight is relative to the caller's first calibration even when the
    // file lists the warm one second (the SDK swaps, then un-swaps the weight).
    const IlluminantWeight swapped = spk::io::illuminant_weight(6500.0, 2850.0, 5000.0);
    require_close(swapped.g, 1.0 - 0.23424657534246582, 1e-15,
                  "swapped g must be symmetric");

    // Degenerate inputs: the SDK falls back to calibration 1, and validate()
    // is what refuses the file for `dng-dual`.
    for (const auto& pair : {std::array<double, 2>{0.0, 6500.0},
                             std::array<double, 2>{2850.0, 0.0},
                             std::array<double, 2>{5000.0, 5000.0}}) {
        w = spk::io::illuminant_weight(pair[0], pair[1], 5000.0);
        require(!w.interpolatable && w.g == 1.0, "degenerate calibration pair must use matrix 1");
    }
    w = spk::io::illuminant_weight(2850.0, 6500.0, 0.0);
    require(!w.interpolatable && w.g == 1.0, "unknown white temperature must not interpolate");
}

void test_matrix_interpolation() {
    const Mat3 a = matrix_from(kColorMatrix1);
    const Mat3 b = matrix_from(kColorMatrix2);
    require_matrix_close(spk::io::interpolate_calibration(a, b, 1.0), a, 0.0, "g=1");
    require_matrix_close(spk::io::interpolate_calibration(a, b, 0.0), b, 0.0, "g=0");
    require_matrix_close(spk::io::interpolate_calibration(a, b, 0.25),
                         interpolation_reference(a, b, 0.25), 0.0, "g=0.25 element-wise");

    // CM1 == CM2 must interpolate to the same matrix (up to one rounding),
    // which is what makes the neutral invariant reachable.
    const Mat3 same = spk::io::interpolate_calibration(a, a, 0.37);
    require(max_abs(same) > 0.0, "identical interpolation must not be empty");
    require_matrix_close(same, a, 1e-15, "CM1==CM2 interpolation");
}

void test_row_major_helpers() {
    // Trap 20: the two named conventions. `row_major` keeps the DNG orientation
    // (ColorMatrix rows are camera channels), `transposed` is the kernel form.
    const double values[9] = {1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0};
    const Mat3 m = matrix_from(values);
    const auto row = spk::io::matrix_to_row_major(m);
    const auto transposed = spk::io::matrix_to_transposed_row_major(m);
    const std::array<float, 9> expected_row{1, 2, 3, 4, 5, 6, 7, 8, 9};
    const std::array<float, 9> expected_transposed{1, 4, 7, 2, 5, 8, 3, 6, 9};
    require(row == expected_row, "row_major must keep the row-major order");
    require(transposed == expected_transposed, "transposed must swap rows and columns");
    // The helpers are the repo's, not a second spelling: both agree with the
    // Mat3 member functions.
    double direct[9];
    m.to_row_major(direct);
    for (int i = 0; i < 9; ++i) require_close(row[size_t(i)], direct[i], 0.0, "row_major vs Mat3");
    m.transposed().to_row_major(direct);
    for (int i = 0; i < 9; ++i)
        require_close(transposed[size_t(i)], direct[i], 0.0, "transposed vs Mat3");
}

void test_white_matrix_and_xy() {
    // dng_xy_coord.cpp::XYtoXYZ clamp.
    const auto pcsw = spk::io::pcs_white_xyz();
    require_close(pcsw[0], 0.9642956764295677, 1e-15, "PCStoXYZ.X");
    require_close(pcsw[1], 1.0, 0.0, "PCStoXYZ.Y");
    require_close(pcsw[2], 0.8251046025104602, 1e-15, "PCStoXYZ.Z");
    const auto clamped = spk::io::xy_to_xyz({0.0, 0.0});
    require(clamped[0] > 0.0 && clamped[1] == 1.0 && std::isfinite(clamped[2]),
            "XYtoXYZ must clamp a degenerate white point into the real range");
    const XyCoord round_trip = spk::io::xyz_to_xy({0.95047, 1.0, 1.08883});
    require_close(round_trip.x, 0.312727, 1e-6, "XYZtoXY.x for D65");
    require_close(round_trip.y, 0.329024, 1e-6, "XYZtoXY.y for D65");

    // MapWhiteMatrix(white, white) is the identity.
    require_matrix_close(spk::io::map_white_matrix(kD50, kD50), Mat3::identity(), 1e-15,
                         "MapWhiteMatrix(D50, D50)");
    // Hand values, independent float64 implementation of the SDK formula.
    const double hand[9] = {
        0.95547342148807513, -0.023098454948764627, 0.063259243200570692,
        -0.0283697093338637, 1.0099953980813043, 0.021041441191917306,
        0.012314014864481989, -0.020507649298898974, 1.3303659262421241,
    };
    const Mat3 adaptation = spk::io::map_white_matrix(kD50, kD65);
    require_matrix_close(adaptation, matrix_from(hand), 1e-12, "MapWhiteMatrix(D50, D65)");
    // External cross-check: the ICC/colour-science Bradford D50->D65 matrix
    // (rounds the D50 chromaticity, hence the looser tolerance).
    const double icc[9] = {
        0.9555766, -0.0230393, 0.0631636,
        -0.0282895, 1.0099416, 0.0210077,
        0.0122982, -0.0204830, 1.3299098,
    };
    require_matrix_close(adaptation, matrix_from(icc), 1e-3, "MapWhiteMatrix vs ICC Bradford");

    // dng_temperature: the Robertson table brackets D65 and D50.
    require_close(spk::io::xy_temperature_k(kD65), 6503.707, 0.5, "CCT(D65 xy)");
    require_close(spk::io::xy_temperature_k(kD50), 5000.7066050705789, 0.5, "CCT(D50 xy)");
    require(spk::io::xy_temperature_k({0.0, 0.0}) == 0.0, "invalid xy must not have a CCT");
}

void test_forward_matrix_normalization() {
    // SDK NormalizeForwardMatrix: FM * (1,1,1) == PCStoXYZ.
    Mat3 forward = Mat3::diag(0.9, 1.1, 0.8);
    require(spk::io::normalize_forward_matrix(forward), "a diagonal forward matrix must normalize");
    const auto white = spk::io::pcs_white_xyz();
    for (int row = 0; row < 3; ++row) {
        const double sum = forward.m[row][0] + forward.m[row][1] + forward.m[row][2];
        require_close(sum, white[size_t(row)], 1e-15, "NormalizeForwardMatrix row target");
    }
    Mat3 zero_row = Mat3::diag(1.0, 0.0, 1.0);
    require(!spk::io::normalize_forward_matrix(zero_row), "a zero forward-matrix row must be rejected");
    Mat3 nan_row = Mat3::diag(1.0, NAN, 1.0);
    require(!spk::io::normalize_forward_matrix(nan_row), "a NaN forward matrix must be rejected");
}

void test_color_spec() {
    // No ForwardMatrix: the SDK's `fPCStoCamera * PCStoXYZ == fCameraWhite`
    // normalization is the invariant the whole white-point construction rests on.
    const DualIlluminant dual = make_dual();
    const ColorSpec spec = dual.spec_for_white(kD65);
    require(spec.valid, "a valid dual calibration must produce a white-point transform");
    double max_white = 0.0;
    for (double value : spec.camera_white) {
        max_white = std::max(max_white, value);
        require(value >= 0.001 && value <= 1.0, "camera white must be pinned to [0.001, 1]");
    }
    require_close(max_white, 1.0, 1e-12, "camera white maximum");
    require(!std::isnan(spec.pcs_from_camera.m[0][0]), "spec matrix must be finite");
    // The SDK identity that fixes the normalisation: CameraToPCS maps the
    // normalized camera white onto the PCS white, in both branches.
    double mapped_white[3];
    spec.pcs_from_camera.apply(spec.camera_white.data(), mapped_white);
    const auto pcs_white = spk::io::pcs_white_xyz();
    require_close(mapped_white[0], pcs_white[0], 1e-12, "CameraToPCS * camera white = X");
    require_close(mapped_white[1], pcs_white[1], 1e-12, "CameraToPCS * camera white = Y");
    require_close(mapped_white[2], pcs_white[2], 1e-12, "CameraToPCS * camera white = Z");

    // ForwardMatrix branch: CameraToPCS * camera_white == PCStoXYZ exactly.
    DualIlluminant with_fm = dual;
    Mat3 forward = Mat3::diag(0.9, 1.1, 0.8);
    require(spk::io::normalize_forward_matrix(forward), "test forward matrix must normalize");
    with_fm.calibrations[0].has_forward_matrix = true;
    with_fm.calibrations[0].xyz_from_camera = forward;
    with_fm.calibrations[1].has_forward_matrix = true;
    with_fm.calibrations[1].xyz_from_camera = forward;
    const ColorSpec fm_spec = with_fm.spec_for_white(kD65);
    require(fm_spec.valid && fm_spec.used_forward_matrix, "ForwardMatrix branch must be taken");
    double mapped[3];
    fm_spec.pcs_from_camera.apply(fm_spec.camera_white.data(), mapped);
    require_close(mapped[0], spk::io::pcs_white_xyz()[0], 1e-12, "FM branch X");
    require_close(mapped[1], spk::io::pcs_white_xyz()[1], 1e-12, "FM branch Y");
    require_close(mapped[2], spk::io::pcs_white_xyz()[2], 1e-12, "FM branch Z");

    // Interpolated weight for a white point inside the calibration window.
    const ColorSpec middle = dual.spec_for_white({0.3457, 0.3585});  // ~D50 CCT
    require(middle.valid, "interpolated white point must be valid");
    require(middle.weight_g > 0.0 && middle.weight_g < 1.0,
            "a white point between the calibrations must interpolate");
}

void test_neutral_to_xy() {
    // SDK NeutralToXY: the camera neutral of a D65 scene solves back to the
    // D65 chromaticity through the iterated ColorMatrix. The degenerate pair
    // (CM1 == CM2) isolates the iteration from the interpolation: a different
    // ColorMatrix2 legitimately moves the solved white point, because the
    // matrix itself is re-interpolated at every pass.
    const DualIlluminant dual = make_dual(kColorMatrix1, kColorMatrix1);
    const Mat3 cm1 = matrix_from(kColorMatrix1);
    double neutral[3];
    cm1.apply(spk::io::xy_to_xyz(kD65).data(), neutral);
    const XyCoord solved = dual.neutral_to_xy({neutral[0], neutral[1], neutral[2]});
    require_close(solved.x, kD65.x, 2e-4, "NeutralToXY x");
    require_close(solved.y, kD65.y, 2e-4, "NeutralToXY y");
}

void test_validation_and_errors() {
    DualIlluminant dual = make_dual();
    require(dual.validate() == DualCalibrationStatus::ok, "valid pair must validate");
    require(dual.temperature1() == 2850.0 && dual.temperature2() == 6500.0,
            "calibration temperatures come from the illuminant table");

    // Single illuminant: the design requires an explicit unsupported message,
    // never a silent fallback to the single-matrix path.
    DualIlluminant single = dual;
    single.calibrations[1].has_color_matrix = false;
    require(single.validate() == DualCalibrationStatus::single_illuminant,
            "a missing ColorMatrix2 must be reported");
    require(std::strstr(spk::io::dual_calibration_message(DualCalibrationStatus::single_illuminant),
                        "two calibration illuminants") != nullptr,
            "single-illuminant message must name the requirement");

    // Unknown / "other" illuminants cannot be interpolated.
    DualIlluminant unknown = dual;
    unknown.calibrations[1].illuminant = kIlluminantOther;
    require(unknown.validate() == DualCalibrationStatus::unknown_illuminant,
            "an unknown illuminant must be reported");
    unknown.calibrations[1].illuminant = 0;
    require(unknown.validate() == DualCalibrationStatus::unknown_illuminant,
            "an absent illuminant must be reported");

    // Two matrices calibrated at the same temperature carry no interpolation.
    DualIlluminant equal = make_dual(kColorMatrix1, kColorMatrix2, kIlluminantStandardLightA,
                                     kIlluminantStandardLightA);
    require(equal.validate() == DualCalibrationStatus::equal_illuminant_temperatures,
            "equal calibration temperatures must be reported");

    // Non-identity AnalogBalance / CameraCalibration are explicitly out.
    DualIlluminant analog = dual;
    analog.analog_balance = {1.01, 1.0, 1.0, 1.0};
    require(analog.validate() == DualCalibrationStatus::non_identity_analog_balance,
            "non-identity AnalogBalance must be reported");
    DualIlluminant calibration = dual;
    calibration.calibrations[0].camera_calibration.m[0][0] = 1.02;
    require(calibration.validate() == DualCalibrationStatus::non_identity_camera_calibration,
            "non-identity CameraCalibration must be reported");

    // Malformed matrices are user input, not an upstream bug.
    DualIlluminant nan_matrix = dual;
    nan_matrix.calibrations[1].camera_from_xyz.m[1][1] = NAN;
    require(nan_matrix.validate() == DualCalibrationStatus::non_finite_matrix,
            "a NaN ColorMatrix must be reported");
    DualIlluminant singular = dual;
    singular.calibrations[0].camera_from_xyz = Mat3::diag(1.0, 0.0, 1.0);
    require(singular.validate() == DualCalibrationStatus::singular_matrix,
            "a singular ColorMatrix must be reported");

    // prophoto_gain refuses the same cases with a message, never a half result.
    ProPhotoGain gain;
    std::string error;
    require(!spk::io::prophoto_gain(single, kD65, Mat3::identity(), gain, error) &&
                !error.empty(),
            "gain on a single-illuminant file must fail with a message");
    Mat3 singular_old;
    singular_old.m[0][0] = 1.0; singular_old.m[0][1] = 1.0; singular_old.m[0][2] = 1.0;
    singular_old.m[1][0] = 1.0; singular_old.m[1][1] = 1.0; singular_old.m[1][2] = 1.0;
    singular_old.m[2][0] = 0.0; singular_old.m[2][1] = 0.0; singular_old.m[2][2] = 1.0;
    require(!spk::io::prophoto_gain(dual, kD65, singular_old, gain, error) &&
                error.find("singular") != std::string::npos,
            "gain with a singular decoder matrix must fail with a message");
}

void test_prophoto_gain() {
    const ColorSpec spec = make_dual().spec_for_white(kD65);
    require(spec.valid, "spec must be valid");
    // The design §3.6 invariant: no information => no pixel change. Building
    // the old matrix with the same construction as the new one isolates the
    // dual path itself; mixing LibRaw's normalisation is a host-wiring concern
    // documented in the header.
    DualIlluminant degenerate = make_dual(kColorMatrix1, kColorMatrix1);
    const Mat3 m_old = spk::io::dng_prophoto_from_camera(degenerate.calibrations[0], kD65);
    require(max_abs(m_old) > 0.0, "the camera-to-ProPhoto construction must not be empty");
    ProPhotoGain gain;
    std::string error;
    require(spk::io::prophoto_gain(degenerate, kD65, m_old, gain, error), error.c_str());
    require_matrix_close(gain.prophoto_from_prophoto, Mat3::identity(), 1e-12,
                         "CM1==CM2 gain");
    // Float32 output tolerance from the design: two 16-bit codes.
    const auto float_gain = spk::io::matrix_to_row_major(gain.prophoto_from_prophoto);
    const double identity_float[9] = {1, 0, 0, 0, 1, 0, 0, 0, 1};
    for (int i = 0; i < 9; ++i)
        require_close(float_gain[size_t(i)], identity_float[i], 1e-6, "float32 gain identity");

    // With two different matrices, grey keeps its HEAD green level and the
    // transform is a genuine colour re-mix (not the identity).
    const Mat3 m_old2 = spk::io::dng_prophoto_from_camera(make_dual().calibrations[0], kD65);
    ProPhotoGain mixed;
    require(spk::io::prophoto_gain(make_dual(), kD65, m_old2, mixed, error), error.c_str());
    double old_neutral[3], new_neutral[3];
    m_old2.apply(std::array<double, 3>{1.0, 1.0, 1.0}.data(), old_neutral);
    mixed.prophoto_from_prophoto.apply(old_neutral, new_neutral);
    require_close(new_neutral[1], old_neutral[1], 1e-12, "neutral green parity");
    require(max_abs(mixed.prophoto_from_prophoto) > 0.0, "mixed gain must not be empty");
    const auto float_mixed = spk::io::matrix_to_row_major(mixed.prophoto_from_prophoto);
    for (float value : float_mixed) require(std::isfinite(value), "gain must marshal as finite floats");
    require(mixed.weight_g >= 0.0 && mixed.weight_g <= 1.0, "gain weight must be a fraction");

    // The ProPhoto matrix itself: the PCS white maps to a neutral, and the
    // repo's decoded-frame framing puts a neutral camera pixel at (1,1,1)
    // (LibRaw row-normalises rgb_cam).
    double prophoto_pcs[3];
    spk::io::prophoto_from_xyz().apply(spk::io::pcs_white_xyz().data(), prophoto_pcs);
    require_close(prophoto_pcs[0], 1.0, 1e-12, "ProPhoto PCS white R");
    require_close(prophoto_pcs[1], 1.0, 1e-12, "ProPhoto PCS white G");
    require_close(prophoto_pcs[2], 1.0, 1e-12, "ProPhoto PCS white B");
    double prophoto_neutral[3];
    m_old2.apply(std::array<double, 3>{1.0, 1.0, 1.0}.data(), prophoto_neutral);
    require_close(prophoto_neutral[0], 1.0, 5e-4, "decoded neutral R");
    require_close(prophoto_neutral[1], 1.0, 1e-12, "decoded neutral G");
    require_close(prophoto_neutral[2], 1.0, 5e-4, "decoded neutral B");
}

// The parse result `capture_dng_calibration` produces for a normal DNG: two
// ColorMatrices at 2850 K / 6500 K, identity companions, no opcodes.
spk::io::RawMetadata make_dual_metadata() {
    spk::io::RawMetadata metadata;
    const Mat3 cm1 = matrix_from(kColorMatrix1);
    const Mat3 cm2 = matrix_from(kColorMatrix2);
    for (unsigned i = 0; i < 2; ++i) {
        const Mat3& source = i == 0 ? cm1 : cm2;
        metadata.dng_calibration[i].has_color_matrix = true;
        metadata.dng_calibration[i].illuminant = i == 0 ? kIlluminantStandardLightA : kIlluminantD65;
        for (int row = 0; row < 3; ++row)
            for (int col = 0; col < 3; ++col)
                metadata.dng_calibration[i].camera_from_xyz[size_t(row) * 3u + size_t(col)] =
                    float(source.m[row][col]);
    }
    metadata.dng_has_dual_calibration = true;
    metadata.dng_analog_balance = {1.0f, 1.0f, 1.0f, 1.0f};
    return metadata;
}

void test_metadata_bridge() {
    spk::io::RawMetadata metadata = make_dual_metadata();
    // Opcode bytes are captured by the decoder (a real DNG fixture exercises
    // that in the host workflow); the struct is plain storage and must round
    // trip untouched through the metadata copy.
    metadata.dng_opcode_lists[2] = {0x03, 0x01, 0x00, 0x00};
    const DualIlluminant dual = spk::io::dual_illuminant_from_metadata(metadata);
    require(dual.validate() == DualCalibrationStatus::ok, "metadata bridge must validate");
    require(dual.temperature1() == 2850.0 && dual.temperature2() == 6500.0,
            "metadata bridge must keep the calibration temperatures");
    require_close(dual.calibrations[1].camera_from_xyz.m[0][0],
                  matrix_from(kColorMatrix2).m[0][0], 1e-6,
                  "metadata bridge must keep the matrix orientation");
    require(metadata.dng_opcode_lists[2].size() == 4, "opcode payload storage must be intact");

    // A file with a single ColorMatrix is the default path, not a dual file:
    // the bridge must expose that so the host can report unsupported instead of
    // silently keeping the single-matrix rendering.
    spk::io::RawMetadata single = metadata;
    single.dng_calibration[1] = spk::io::RawDngCalibration{};
    single.dng_has_dual_calibration = false;
    require(spk::io::dual_illuminant_from_metadata(single).validate() ==
                DualCalibrationStatus::single_illuminant,
            "a single-illuminant DNG must not become a dual calibration");

    // Verify V-1: DNG's CameraCalibration1/2 is optional and defaults to the
    // identity; LibRaw leaves a missing tag as a zero array. The bridge must
    // keep the identity default (zero array + has_* false), otherwise a legal
    // DNG without the tag is rejected as "non-identity CameraCalibration".
    spk::io::RawMetadata absent_calibration = metadata;
    for (unsigned i = 0; i < 2; ++i) {
        spk::io::RawDngCalibration& set = absent_calibration.dng_calibration[i];
        set.has_camera_calibration = false;
        set.has_forward_matrix = false;
        set.camera_calibration = {};
        set.xyz_from_camera = {};
    }
    const DualIlluminant without_calibration =
        spk::io::dual_illuminant_from_metadata(absent_calibration);
    require(without_calibration.validate() == DualCalibrationStatus::ok,
            "absent CameraCalibration must default to the identity (DNG default)");
    for (int row = 0; row < 3; ++row)
        for (int col = 0; col < 3; ++col)
            require_close(without_calibration.calibrations[0].camera_calibration.m[row][col],
                          row == col ? 1.0 : 0.0, 0.0,
                          "absent CameraCalibration must be exactly the identity");

    // A present, genuinely non-identity calibration stays unsupported.
    spk::io::RawMetadata non_identity = metadata;
    non_identity.dng_calibration[0].has_camera_calibration = true;
    non_identity.dng_calibration[0].camera_calibration[0] = 1.02f;
    require(spk::io::dual_illuminant_from_metadata(non_identity).validate() ==
                DualCalibrationStatus::non_identity_camera_calibration,
            "a present non-identity CameraCalibration must still be reported");
}

// Review finding R-6: the engine and the host must share one "is the DNG tag
// present?" rule. LibRaw leaves an absent tag as zeros, so any non-zero value
// is present -- and NaN/Inf must count as present too, otherwise a malformed
// dual-illuminant file is reported as `single_illuminant` (silently dropping
// ColorMatrix2) instead of `non_finite_matrix`.
void test_nan_presence_rule() {
    const float zeros[9] = {};
    require(!spk::io::detail::dng_floats_present(zeros, 9), "all-zero tag must be absent");
    float non_zero[9] = {};
    non_zero[4] = 1.0f;
    require(spk::io::detail::dng_floats_present(non_zero, 9), "non-zero tag must be present");
    float nan_value[9] = {};
    nan_value[3] = NAN;
    require(spk::io::detail::dng_floats_present(nan_value, 9),
            "NaN must count as present (never silently absent)");
    float inf_value[9] = {};
    inf_value[0] = INFINITY;
    require(spk::io::detail::dng_floats_present(inf_value, 9), "Inf must count as present");

    // A dual set whose second ColorMatrix carries NaN stays a dual calibration
    // (both sets were parsed) and validate() names the broken matrix.
    spk::io::RawMetadata metadata = make_dual_metadata();
    metadata.dng_calibration[1].camera_from_xyz[4] = NAN;
    const DualIlluminant nan_matrix = spk::io::dual_illuminant_from_metadata(metadata);
    require(nan_matrix.validate() == DualCalibrationStatus::non_finite_matrix,
            "NaN ColorMatrix2 must be non_finite_matrix, not single_illuminant");
    require(std::strstr(spk::io::dual_calibration_message(DualCalibrationStatus::non_finite_matrix),
                        "non-finite") != nullptr,
            "non-finite message must name the matrix");
    require(std::strstr(spk::io::dual_calibration_message(nan_matrix.validate()),
                        "two calibration illuminants") == nullptr,
            "the error must not claim the second illuminant is missing");

    // The NaN rule is not specific to ColorMatrix: a NaN ForwardMatrix keeps
    // `has_forward_matrix` true and is rejected by the matrix-finiteness check.
    spk::io::RawMetadata nan_forward = make_dual_metadata();
    nan_forward.dng_calibration[0].has_forward_matrix = true;
    nan_forward.dng_calibration[0].xyz_from_camera[8] = NAN;
    require(spk::io::dual_illuminant_from_metadata(nan_forward).validate() ==
                DualCalibrationStatus::non_finite_matrix,
            "NaN ForwardMatrix must be non_finite_matrix");

    // Control: an all-zero (absent) companion is not a NaN and keeps the DNG
    // defaults (identity calibration / no forward matrix).
    spk::io::RawMetadata absent = make_dual_metadata();
    absent.dng_calibration[0].has_forward_matrix = false;
    absent.dng_calibration[0].xyz_from_camera = {};
    absent.dng_calibration[0].has_camera_calibration = false;
    absent.dng_calibration[0].camera_calibration = {};
    require(spk::io::dual_illuminant_from_metadata(absent).validate() ==
                DualCalibrationStatus::ok,
            "an absent companion must not become a NaN matrix");
}

}  // namespace

int main() {
    try {
        test_illuminant_temperature();
        test_interpolation_weight();
        test_matrix_interpolation();
        test_row_major_helpers();
        test_white_matrix_and_xy();
        test_forward_matrix_normalization();
        test_color_spec();
        test_neutral_to_xy();
        test_validation_and_errors();
        test_prophoto_gain();
        test_metadata_bridge();
        test_nan_presence_rule();
        std::printf("DNG dual-illuminant calibration: %d checks passed\n", g_checks);
        return 0;
    } catch (const std::exception& exception) {
        std::fprintf(stderr, "%s\n", exception.what());
        return 1;
    }
}
