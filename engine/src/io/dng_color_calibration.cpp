// dng_color_calibration.cpp -- see the header for sources and conventions.
#include "dng_color_calibration.hpp"

#include "io/raw_decoder.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>

namespace spk::io {
namespace {

constexpr double kIdentityTolerance = 1e-6;   // "is the matrix the identity?"
constexpr double kSingularTolerance = 1e-12;  // cofactor determinant floor

bool finite(double v) { return std::isfinite(v); }

bool matrix_finite(const spk::Mat3& m) {
    for (int row = 0; row < 3; ++row)
        for (int col = 0; col < 3; ++col)
            if (!finite(m.m[row][col])) return false;
    return true;
}

double determinant(const spk::Mat3& m) {
    return m.m[0][0] * (m.m[1][1] * m.m[2][2] - m.m[1][2] * m.m[2][1]) -
           m.m[0][1] * (m.m[1][0] * m.m[2][2] - m.m[1][2] * m.m[2][0]) +
           m.m[0][2] * (m.m[1][0] * m.m[2][1] - m.m[1][1] * m.m[2][0]);
}

// Mat3::inverse() divides by det and documents a singular input as an upstream
// bug, so check here before calling it: a malformed DNG is user input.
bool invert_checked(const spk::Mat3& m, spk::Mat3& out) {
    if (!matrix_finite(m)) return false;
    const double det = determinant(m);
    if (!finite(det) || std::fabs(det) < kSingularTolerance) return false;
    out = m.inverse();
    return matrix_finite(out);
}

bool near_identity(const spk::Mat3& m) {
    for (int row = 0; row < 3; ++row)
        for (int col = 0; col < 3; ++col) {
            const double expected = row == col ? 1.0 : 0.0;
            if (std::fabs(m.m[row][col] - expected) > kIdentityTolerance) return false;
        }
    return true;
}

std::array<double, 3> row_sums(const spk::Mat3& m) {
    std::array<double, 3> sums{};
    for (int row = 0; row < 3; ++row)
        sums[size_t(row)] = m.m[row][0] + m.m[row][1] + m.m[row][2];
    return sums;
}

spk::Mat3 diag_from(const std::array<double, 3>& values) {
    spk::Mat3 d;
    d.m[0][1] = d.m[0][2] = d.m[1][0] = d.m[1][2] = d.m[2][0] = d.m[2][1] = 0.0;
    d.m[0][0] = values[0];
    d.m[1][1] = values[1];
    d.m[2][2] = values[2];
    return d;
}

// Robertson (1968) isotemperature table as tabulated in the DNG SDK
// (`dng_temperature.cpp`) and mirrored by `engine/host/white_balance.cpp`, which
// the engine cannot include (host is a different layer). mired, u, v, slope.
struct Ruvt { double r, u, v, t; };
constexpr Ruvt kRobertson[31] = {
    {0, 0.18006, 0.26352, -0.24341},   {10, 0.18066, 0.26589, -0.25479},
    {20, 0.18133, 0.26846, -0.26876},  {30, 0.18208, 0.27119, -0.28539},
    {40, 0.18293, 0.27407, -0.30470},  {50, 0.18388, 0.27709, -0.32675},
    {60, 0.18494, 0.28021, -0.35156},  {70, 0.18611, 0.28342, -0.37915},
    {80, 0.18740, 0.28668, -0.40955},  {90, 0.18880, 0.28997, -0.44278},
    {100, 0.19032, 0.29326, -0.47888}, {125, 0.19462, 0.30141, -0.58204},
    {150, 0.19962, 0.30921, -0.70471}, {175, 0.20525, 0.31647, -0.84901},
    {200, 0.21142, 0.32312, -1.0182},  {225, 0.21807, 0.32909, -1.2168},
    {250, 0.22511, 0.33439, -1.4512},  {275, 0.23247, 0.33904, -1.7298},
    {300, 0.24010, 0.34308, -2.0637},  {325, 0.24702, 0.34655, -2.4681},
    {350, 0.25591, 0.34951, -2.9641},  {375, 0.26400, 0.35200, -3.5814},
    {400, 0.27218, 0.35407, -4.3633},  {425, 0.28039, 0.35577, -5.3762},
    {450, 0.28863, 0.35714, -6.7262},  {475, 0.29685, 0.35823, -8.5955},
    {500, 0.30505, 0.35907, -11.324},  {525, 0.31320, 0.35968, -15.628},
    {550, 0.32129, 0.36011, -23.325},  {575, 0.32931, 0.36038, -40.770},
    {600, 0.33724, 0.36051, -116.45},
};

// `dng_temperature.cpp::dng_temperature::dng_temperature(white)`: the same
// u/v walk as `engine/host/white_balance.cpp::xy_to_temperature_tint`, which
// returns the temperature and tint; only the temperature is needed here.
double temperature_from_xy_impl(XyCoord white) noexcept {
    const double denominator = 1.5 - white.x + 6.0 * white.y;
    if (!(std::fabs(denominator) > 0.0)) return 0.0;
    const double u = 2.0 * white.x / denominator;
    const double v = 3.0 * white.y / denominator;
    double last_dt = 0.0;
    for (int i = 1; i <= 30; ++i) {
        double du = 1.0, dv = kRobertson[i].t;
        const double length = std::sqrt(1.0 + dv * dv);
        du /= length;
        dv /= length;
        double uu = u - kRobertson[i].u;
        double vv = v - kRobertson[i].v;
        double dt = -uu * dv + vv * du;
        if (dt <= 0.0 || i == 30) {
            if (dt > 0.0) dt = 0.0;
            dt = -dt;
            const double f = i == 1 ? 0.0 : dt / (last_dt + dt);
            return 1.0e6 / (kRobertson[i - 1].r * f + kRobertson[i].r * (1.0 - f));
        }
        last_dt = dt;
    }
    return 0.0;
}

// `dng_space_ProPhoto`: ROMM primaries (DNG SDK `dng_space_ProPhoto.cpp`) with
// the DNG PCS white, converted to a linear RGB->XYZ matrix by scaling the
// primary columns so the white maps to PCStoXYZ.
spk::Mat3 prophoto_rgb_to_xyz() {
    // Primaries: R (0.7347, 0.2653), G (0.1596, 0.8404), B (0.0366, 0.0001).
    static constexpr double primary[3][2] = {
        {0.7347, 0.2653}, {0.1596, 0.8404}, {0.0366, 0.0001},
    };
    spk::Mat3 columns;
    for (int channel = 0; channel < 3; ++channel) {
        const double x = primary[channel][0];
        const double y = primary[channel][1];
        columns.m[0][channel] = x / y;
        columns.m[1][channel] = 1.0;
        columns.m[2][channel] = (1.0 - x - y) / y;
    }
    const std::array<double, 3> white = pcs_white_xyz();
    spk::Mat3 inverse_columns;
    if (!invert_checked(columns, inverse_columns)) return spk::Mat3::identity();
    double scale[3];
    inverse_columns.apply(white.data(), scale);
    spk::Mat3 matrix;
    for (int row = 0; row < 3; ++row)
        for (int channel = 0; channel < 3; ++channel)
            matrix.m[row][channel] = columns.m[row][channel] * scale[channel];
    return matrix;
}

}  // namespace

double illuminant_temperature_k(std::uint16_t illuminant) noexcept {
    // EXIF light-source codes as `dng_tag_values.h` defines them. The cases and
    // the constants are the SDK's `IlluminantToTemperature()` verbatim.
    enum : std::uint16_t {
        kDaylight = 1,
        kFluorescent = 2,
        kTungsten = 3,
        kFlash = 4,
        kFineWeather = 9,
        kCloudyWeather = 10,
        kShade = 11,
        kDaylightFluorescent = 12,
        kDayWhiteFluorescent = 13,
        kCoolWhiteFluorescent = 14,
        kWhiteFluorescent = 15,
        kWarmWhiteFluorescent = 16,
        kStandardLightA = 17,
        kStandardLightB = 18,
        kStandardLightC = 19,
        kD55 = 20,
        kD65 = 21,
        kD75 = 22,
        kD50 = 23,
        kIsoStudioTungsten = 24,
    };
    switch (illuminant) {
    case kStandardLightA:
    case kTungsten:
        return 2850.0;
    case kIsoStudioTungsten:
        return 3200.0;
    case kD50:
        return 5000.0;
    case kDaylight:
    case kD55:
    case kFineWeather:
    case kFlash:
    case kStandardLightB:
        return 5500.0;
    case kD65:
    case kCloudyWeather:
    case kStandardLightC:
        return 6500.0;
    case kD75:
    case kShade:
        return 7500.0;
    case kDaylightFluorescent:
        return (5700.0 + 7100.0) * 0.5;
    case kDayWhiteFluorescent:
        return (4600.0 + 5500.0) * 0.5;
    case kCoolWhiteFluorescent:
    case kFluorescent:
        return (3800.0 + 4500.0) * 0.5;
    case kWhiteFluorescent:
        return (3250.0 + 3800.0) * 0.5;
    case kWarmWhiteFluorescent:
        return (2600.0 + 3250.0) * 0.5;
    default:
        // lsUnknown (0), lsOther (255) and every code the SDK table omits.
        return 0.0;
    }
}

IlluminantWeight illuminant_weight(double temperature1, double temperature2,
                                   double white_temperature) noexcept {
    IlluminantWeight weight;
    weight.temperature1 = temperature1;
    weight.temperature2 = temperature2;
    // The SDK's constructor collapses a missing/equal calibration temperature
    // to "use calibration 1" before `FindXYZtoCamera()` runs; `g` stays 1.
    if (!(temperature1 > 0.0) || !(temperature2 > 0.0) || temperature1 == temperature2 ||
        !std::isfinite(white_temperature) || !(white_temperature > 0.0)) {
        weight.g = 1.0;
        weight.interpolatable = false;
        return weight;
    }
    // Swap so temperature1 is the cooler calibration, exactly as the SDK
    // constructor reorders its matrices. `g` must stay relative to the caller's
    // first argument, so undo the swap on the weight (the SDK's
    // `reverseOrder` handling, design §4.5).
    bool reversed = false;
    if (temperature1 > temperature2) {
        std::swap(temperature1, temperature2);
        reversed = true;
    }
    weight.interpolatable = true;
    if (white_temperature <= temperature1) {
        weight.g = 1.0;
    } else if (white_temperature >= temperature2) {
        weight.g = 0.0;
    } else {
        const double inverse = 1.0 / white_temperature;
        weight.g = (inverse - 1.0 / temperature2) / (1.0 / temperature1 - 1.0 / temperature2);
    }
    if (reversed) weight.g = 1.0 - weight.g;
    return weight;
}

spk::Mat3 interpolate_calibration(const spk::Mat3& a, const spk::Mat3& b, double g) noexcept {
    spk::Mat3 out;
    for (int row = 0; row < 3; ++row)
        for (int col = 0; col < 3; ++col)
            out.m[row][col] = g * a.m[row][col] + (1.0 - g) * b.m[row][col];
    return out;
}

std::array<double, 3> xy_to_xyz(XyCoord white) noexcept {
    // `dng_xy_coord.cpp::XYtoXYZ`: keep the point inside the real chromaticity
    // range, then normalise to Y = 1.
    double x = std::min(std::max(white.x, 0.000001), 0.999999);
    double y = std::min(std::max(white.y, 0.000001), 0.999999);
    if (x + y > 0.999999) {
        const double scale = 0.999999 / (x + y);
        x *= scale;
        y *= scale;
    }
    return {x / y, 1.0, (1.0 - x - y) / y};
}

XyCoord xyz_to_xy(const std::array<double, 3>& xyz) noexcept {
    const double total = xyz[0] + xyz[1] + xyz[2];
    if (total > 0.0) return {xyz[0] / total, xyz[1] / total};
    return kPcsWhite;
}

std::array<double, 3> pcs_white_xyz() noexcept { return xy_to_xyz(kPcsWhite); }

spk::Mat3 map_white_matrix(XyCoord white1, XyCoord white2) noexcept {
    // `dng_color_spec.cpp::MapWhiteMatrix`, including the negative-coordinate
    // clamp and the 0.1..10 scale limit. Those constants are the SDK's; they
    // keep a bogus white point from producing an extreme adaptation.
    static const spk::Mat3 bradford = [] {
        spk::Mat3 m;
        m.m[0][0] = 0.8951; m.m[0][1] = 0.2664; m.m[0][2] = -0.1614;
        m.m[1][0] = -0.7502; m.m[1][1] = 1.7135; m.m[1][2] = 0.0367;
        m.m[2][0] = 0.0389; m.m[2][1] = -0.0685; m.m[2][2] = 1.0296;
        return m;
    }();
    double w1[3], w2[3];
    bradford.apply(xy_to_xyz(white1).data(), w1);
    bradford.apply(xy_to_xyz(white2).data(), w2);
    for (int i = 0; i < 3; ++i) {
        w1[i] = std::max(w1[i], 0.0);
        w2[i] = std::max(w2[i], 0.0);
    }
    std::array<double, 3> ratios{};
    for (int i = 0; i < 3; ++i) {
        const double ratio = w1[i] > 0.0 ? w2[i] / w1[i] : 10.0;
        ratios[size_t(i)] = std::min(std::max(0.1, ratio), 10.0);
    }
    spk::Mat3 inverse_bradford;
    if (!invert_checked(bradford, inverse_bradford)) return spk::Mat3::identity();
    return inverse_bradford * diag_from(ratios) * bradford;
}

bool normalize_forward_matrix(spk::Mat3& forward) noexcept {
    if (!matrix_finite(forward)) return false;
    const std::array<double, 3> sums = row_sums(forward);
    for (double sum : sums)
        if (!(std::fabs(sum) > 0.0)) return false;
    std::array<double, 3> inverse_sums{};
    for (size_t i = 0; i < 3; ++i) inverse_sums[i] = 1.0 / sums[i];
    const std::array<double, 3> white = pcs_white_xyz();
    spk::Mat3 result = diag_from(white) * diag_from(inverse_sums) * forward;
    if (!matrix_finite(result)) return false;
    forward = result;
    return true;
}

double xy_temperature_k(XyCoord white) noexcept {
    if (!(white.x > 0.0) || !(white.y > 0.0)) return 0.0;
    return temperature_from_xy_impl(white);
}

const spk::Mat3& prophoto_from_xyz() noexcept {
    static const spk::Mat3 inverse = [] {
        spk::Mat3 out;
        // The ROMM primaries and the D50 PCS white are fixed constants, so this
        // inverse always exists; the identity is a never-taken sentinel and a
        // failure here would be a programming error, not user input.
        if (!invert_checked(prophoto_rgb_to_xyz(), out)) return spk::Mat3::identity();
        return out;
    }();
    return inverse;
}

double DualIlluminant::temperature1() const noexcept {
    return illuminant_temperature_k(calibrations[0].illuminant);
}

double DualIlluminant::temperature2() const noexcept {
    return illuminant_temperature_k(calibrations[1].illuminant);
}

DualCalibrationStatus DualIlluminant::validate() const noexcept {
    for (const CalibrationSet& set : calibrations) {
        if (!set.has_color_matrix) return DualCalibrationStatus::single_illuminant;
        if (!matrix_finite(set.camera_from_xyz) ||
            (set.has_forward_matrix && !matrix_finite(set.xyz_from_camera)))
            return DualCalibrationStatus::non_finite_matrix;
    }
    for (const CalibrationSet& set : calibrations) {
        spk::Mat3 inverse;
        if (!invert_checked(set.camera_from_xyz, inverse))
            return DualCalibrationStatus::singular_matrix;
        if (set.has_forward_matrix) {
            // The SDK normalises ForwardMatrix once, at construction; a file
            // whose rows cannot be normalised is malformed.
            spk::Mat3 normalized = set.xyz_from_camera;
            if (!normalize_forward_matrix(normalized))
                return DualCalibrationStatus::non_finite_matrix;
            // Accept either the raw tag or the normalised matrix, so callers
            // cannot get this wrong by forgetting the normalisation.
        }
    }
    for (unsigned c = 0; c < 3; ++c)
        if (!finite(analog_balance[c]) ||
            std::fabs(analog_balance[c] - 1.0) > kIdentityTolerance)
            return DualCalibrationStatus::non_identity_analog_balance;
    for (const CalibrationSet& set : calibrations)
        if (!near_identity(set.camera_calibration))
            return DualCalibrationStatus::non_identity_camera_calibration;
    if (!(temperature1() > 0.0) || !(temperature2() > 0.0))
        return DualCalibrationStatus::unknown_illuminant;
    if (temperature1() == temperature2())
        return DualCalibrationStatus::equal_illuminant_temperatures;
    return DualCalibrationStatus::ok;
}

const char* dual_calibration_message(DualCalibrationStatus status) noexcept {
    switch (status) {
    case DualCalibrationStatus::ok:
        return "DNG has two usable calibration illuminants";
    case DualCalibrationStatus::single_illuminant:
        return "decode.color_calibration=dng-dual requires a DNG with two calibration illuminants";
    case DualCalibrationStatus::unknown_illuminant:
        return "decode.color_calibration=dng-dual requires known CalibrationIlluminant1/2 temperatures";
    case DualCalibrationStatus::equal_illuminant_temperatures:
        return "decode.color_calibration=dng-dual requires two different calibration illuminants";
    case DualCalibrationStatus::non_finite_matrix:
        return "DNG color calibration contains a non-finite or malformed matrix";
    case DualCalibrationStatus::singular_matrix:
        return "DNG color calibration matrix is singular";
    case DualCalibrationStatus::non_identity_analog_balance:
        return "decode.color_calibration=dng-dual with a non-identity AnalogBalance is not supported";
    case DualCalibrationStatus::non_identity_camera_calibration:
        return "decode.color_calibration=dng-dual with a non-identity CameraCalibration is not supported";
    }
    return "decode.color_calibration=dng-dual is not supported for this file";
}

CalibrationSet DualIlluminant::interpolated_set(double g) const noexcept {
    CalibrationSet out;
    const CalibrationSet& a = calibrations[0];
    const CalibrationSet& b = calibrations[1];
    out.has_color_matrix = true;
    out.camera_from_xyz = interpolate_calibration(a.camera_from_xyz, b.camera_from_xyz, g);
    out.camera_calibration =
        interpolate_calibration(a.camera_calibration, b.camera_calibration, g);
    out.has_forward_matrix = a.has_forward_matrix || b.has_forward_matrix;
    if (a.has_forward_matrix && b.has_forward_matrix) {
        out.xyz_from_camera = interpolate_calibration(a.xyz_from_camera, b.xyz_from_camera, g);
    } else if (a.has_forward_matrix) {
        out.xyz_from_camera = a.xyz_from_camera;
    } else {
        out.xyz_from_camera = b.xyz_from_camera;
    }
    return out;
}

ColorSpec DualIlluminant::spec_for_calibration(const CalibrationSet& set, XyCoord white) const noexcept {
    ColorSpec spec;
    spec.white_temperature_k = xy_temperature_k(white);
    spec.camera_from_xyz = set.camera_from_xyz;
    spec.xyz_from_camera = set.xyz_from_camera;
    spec.camera_calibration = set.camera_calibration;
    spec.used_forward_matrix = set.has_forward_matrix;
    if (!spec.valid || !matrix_finite(set.camera_from_xyz)) {
        spec.valid = false;
        return spec;
    }

    // `Find the camera white values.` (SetWhiteXY)
    const std::array<double, 3> white_xyz = xy_to_xyz(white);
    double camera_white[3];
    set.camera_from_xyz.apply(white_xyz.data(), camera_white);
    double camera_white_max = 0.0;
    for (double value : camera_white) camera_white_max = std::max(camera_white_max, value);
    if (!(camera_white_max > 0.0) || !finite(camera_white_max)) {
        spec.valid = false;
        return spec;
    }
    for (unsigned c = 0; c < 3; ++c)
        spec.camera_white[c] = std::min(std::max(0.001, camera_white[c] / camera_white_max), 1.0);

    // `fPCStoCamera = colorMatrix * MapWhiteMatrix(PCStoXY(), fWhiteXY)` then
    // scale so the PCS white is just reached when the first camera channel
    // saturates.
    const spk::Mat3 pcs_to_camera =
        set.camera_from_xyz * map_white_matrix(kPcsWhite, white);
    double pcs_reach[3];
    pcs_to_camera.apply(pcs_white_xyz().data(), pcs_reach);
    const double scale = *std::max_element(pcs_reach, pcs_reach + 3);
    if (!(std::fabs(scale) > 0.0) || !finite(scale)) {
        spec.valid = false;
        return spec;
    }
    const spk::Mat3 normalized_pcs_to_camera = pcs_to_camera * spk::Mat3::diag(1.0 / scale, 1.0 / scale, 1.0 / scale);

    if (set.has_forward_matrix) {
        // `CameraToPCS = FM * invert(diag(refCameraWhite)) *
        // invert(AnalogBalance * CameraCalibration)`.
        spk::Mat3 analog_calibration =
            diag_from({analog_balance[0], analog_balance[1], analog_balance[2]}) *
            set.camera_calibration;
        spk::Mat3 individual_to_reference;
        if (!invert_checked(analog_calibration, individual_to_reference)) {
            spec.valid = false;
            return spec;
        }
        // The ForwardMatrix used here must be normalised (`FM * 1 = PCStoXYZ`).
        spk::Mat3 forward = set.xyz_from_camera;
        if (!normalize_forward_matrix(forward)) {
            spec.valid = false;
            return spec;
        }
        double ref_white[3];
        individual_to_reference.apply(spec.camera_white.data(), ref_white);
        double inverse_white[3];
        for (unsigned c = 0; c < 3; ++c) {
            if (!(std::fabs(ref_white[c]) > 0.0) || !finite(ref_white[c])) {
                spec.valid = false;
                return spec;
            }
            inverse_white[c] = 1.0 / ref_white[c];
        }
        spec.pcs_from_camera =
            forward * diag_from({inverse_white[0], inverse_white[1], inverse_white[2]}) *
            individual_to_reference;
    } else {
        if (!invert_checked(normalized_pcs_to_camera, spec.pcs_from_camera)) {
            spec.valid = false;
            return spec;
        }
    }
    spec.valid = matrix_finite(spec.pcs_from_camera);
    return spec;
}

ColorSpec DualIlluminant::spec_for_white(XyCoord white) const noexcept {
    const IlluminantWeight weight = illuminant_weight(temperature1(), temperature2(),
                                                      xy_temperature_k(white));
    ColorSpec spec = spec_for_calibration(interpolated_set(weight.g), white);
    spec.weight_g = weight.g;
    return spec;
}

XyCoord DualIlluminant::neutral_to_xy(const std::array<double, 3>& neutral) const noexcept {
    // `dng_color_spec.cpp::NeutralToXY`. Note the matrix is re-interpolated at
    // every pass: the weight depends on the white point being solved for.
    XyCoord last = kPcsWhite;
    for (int pass = 0; pass < 30; ++pass) {
        const IlluminantWeight weight = illuminant_weight(temperature1(), temperature2(),
                                                          xy_temperature_k(last));
        spk::Mat3 xyz_from_camera;
        if (!invert_checked(interpolated_set(weight.g).camera_from_xyz, xyz_from_camera))
            return kPcsWhite;
        double xyz[3];
        const double camera[3] = {neutral[0], neutral[1], neutral[2]};
        xyz_from_camera.apply(camera, xyz);
        XyCoord next = xyz_to_xy({xyz[0], xyz[1], xyz[2]});
        if (std::fabs(next.x - last.x) + std::fabs(next.y - last.y) < 1e-7) return next;
        // A two-value oscillation is the SDK's documented failure mode; average
        // the last two estimates and stop.
        if (pass == 29) {
            next.x = (last.x + next.x) * 0.5;
            next.y = (last.y + next.y) * 0.5;
        }
        last = next;
    }
    return last;
}

DualIlluminant dual_illuminant_from_metadata(const RawMetadata& metadata) noexcept {
    DualIlluminant dual;
    for (unsigned i = 0; i < 2; ++i) {
        const RawDngCalibration& source = metadata.dng_calibration[i];
        CalibrationSet& target = dual.calibrations[i];
        target.has_color_matrix = source.has_color_matrix;
        target.has_forward_matrix = source.has_forward_matrix;
        target.illuminant = source.illuminant;
        for (unsigned row = 0; row < 3; ++row) {
            for (unsigned col = 0; col < 3; ++col) {
                const size_t index = size_t(row) * 3u + size_t(col);
                target.camera_from_xyz.m[row][col] = double(source.camera_from_xyz[index]);
                // Absent optional companions keep their defaults: CameraCalibration
                // is the identity (DNG default, design §3.1/§3.6) and the
                // ForwardMatrix is unused. A `RawMetadata` built by an older
                // capture may carry LibRaw's zero array with `has_*` false.
                if (source.has_forward_matrix)
                    target.xyz_from_camera.m[row][col] = double(source.xyz_from_camera[index]);
                if (source.has_camera_calibration)
                    target.camera_calibration.m[row][col] =
                        double(source.camera_calibration[index]);
            }
        }
        if (target.has_forward_matrix) {
            spk::Mat3 normalized = target.xyz_from_camera;
            if (normalize_forward_matrix(normalized)) target.xyz_from_camera = normalized;
        }
    }
    for (unsigned c = 0; c < 4; ++c) dual.analog_balance[c] = double(metadata.dng_analog_balance[c]);
    return dual;
}

spk::Mat3 dng_prophoto_from_camera(const CalibrationSet& calibration, XyCoord white) noexcept {
    // `SetWhiteXY` for one calibration set, then the PCS -> ProPhoto matrix.
    DualIlluminant single;
    const ColorSpec spec = single.spec_for_calibration(calibration, white);
    if (!spec.valid) return spk::Mat3::diag(0.0, 0.0, 0.0);
    // The SDK's CameraToPCS expects its white-balanced input to carry the
    // camera white's chroma (`camera_white`); the repo's decoder hands over
    // values whose neutral is (1,1,1) (LibRaw row-normalises rgb_cam and
    // scale_colors() divides by the as-shot neutral). Bridging the two is the
    // diagonal, so `M * (1,1,1) == 1` and grey stays grey.
    spk::Mat3 matrix =
        prophoto_from_xyz() * spec.pcs_from_camera *
        spk::Mat3::diag(spec.camera_white[0], spec.camera_white[1], spec.camera_white[2]);
    const double green = matrix.m[1][0] + matrix.m[1][1] + matrix.m[1][2];
    if (!(std::fabs(green) > 0.0) || !finite(green)) return spk::Mat3::diag(0.0, 0.0, 0.0);
    const double scale = 1.0 / green;
    for (int row = 0; row < 3; ++row)
        for (int col = 0; col < 3; ++col) matrix.m[row][col] *= scale;
    return matrix;
}

bool prophoto_gain(const DualIlluminant& dual, XyCoord white, const spk::Mat3& m_old,
                   ProPhotoGain& out, std::string& error) noexcept {
    error.clear();
    const DualCalibrationStatus status = dual.validate();
    if (status != DualCalibrationStatus::ok) {
        error = dual_calibration_message(status);
        return false;
    }
    const ColorSpec spec = dual.spec_for_white(white);
    if (!spec.valid) {
        error = "DNG color calibration produced a singular white-point transform";
        return false;
    }
    spk::Mat3 m_new = prophoto_from_xyz() * spec.pcs_from_camera *
                      spk::Mat3::diag(spec.camera_white[0], spec.camera_white[1],
                                      spec.camera_white[2]);
    const double neutral[3] = {1.0, 1.0, 1.0};
    double m_new_neutral[3], m_old_neutral[3];
    m_new.apply(neutral, m_new_neutral);
    m_old.apply(neutral, m_old_neutral);
    const double scale = m_old_neutral[1] / m_new_neutral[1];
    if (!finite(scale) || !(std::fabs(scale) > 0.0)) {
        error = "DNG color calibration cannot preserve the neutral green level";
        return false;
    }
    for (int row = 0; row < 3; ++row)
        for (int col = 0; col < 3; ++col) m_new.m[row][col] *= scale;
    spk::Mat3 inverse_old;
    if (!invert_checked(m_old, inverse_old)) {
        error = "the decoder camera-to-ProPhoto matrix is singular";
        return false;
    }
    const spk::Mat3 gain = m_new * inverse_old;
    if (!matrix_finite(gain)) {
        error = "DNG color calibration produced a non-finite gain";
        return false;
    }
    out.camera_to_prophoto = m_new;
    out.prophoto_from_prophoto = gain;
    out.m_old = m_old;
    out.scale = scale;
    out.weight_g = spec.weight_g;
    return true;
}

std::array<float, 9> matrix_to_row_major(const spk::Mat3& matrix) noexcept {
    double values[9];
    spk::row_major(matrix, values);   // core/numeric.hpp, Trap 20
    std::array<float, 9> out{};
    for (size_t i = 0; i < out.size(); ++i) out[i] = float(values[i]);
    return out;
}

std::array<float, 9> matrix_to_transposed_row_major(const spk::Mat3& matrix) noexcept {
    double values[9];
    spk::transposed(matrix, values);   // core/numeric.hpp, Trap 20
    std::array<float, 9> out{};
    for (size_t i = 0; i < out.size(); ++i) out[i] = float(values[i]);
    return out;
}

}  // namespace spk::io
