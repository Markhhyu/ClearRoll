#include "color_calibration.hpp"

#include <algorithm>
#include <cmath>

#include <libraw/libraw.h>

#include "io/dng_color_calibration.hpp"
#include "white_balance.hpp"

namespace spkhost {
namespace {

using spk::Mat3;
using spk::io::ColorSpec;
using spk::io::DualCalibrationStatus;
using spk::io::DualIlluminant;
using spk::io::XyCoord;

// Presence rule (R-6, shared with engine/src/io/raw_decoder.cpp): a tag LibRaw
// did not parse leaves the array zeroed, so any non-zero value marks the tag as
// present. A NaN also counts as present -- the tag *was* parsed and its content
// is broken, which `DualIlluminant::validate()` reports as `non_finite_matrix`;
// treating NaN as absent would silently turn a broken calibration into
// `single_illuminant`.
bool floats_present(const float* values, int count) {
    for (int i = 0; i < count; ++i) {
        if (std::isnan(values[i])) return true;
        if (values[i] != 0.0f) return true;
    }
    return false;
}

// R-10: M_old is the matrix that **actually produced the decoded pixels**, so
// it is read straight from `RawMetadata::camera_to_output` (the 3x4
// camera->ProPhoto matrix LibRaw captured at its float conversion boundary; the
// first three columns are the 3x3). Re-deriving it from the branch's
// ColorMatrix plus a white point is only an approximation and the wrong white
// is not a small error: D65 is a daylight illuminant, not on the Planckian
// locus (blackbody 6500 K = (0.313528, 0.323534) against sRGB/D65 =
// (0.3127, 0.3290)), which made `max|G_host - G_t19|` 1.9e-2 and left the warm
// proxy at median dE00 0.258 instead of 0.0054. No white-point substitute is
// accepted here; a missing matrix is an explicit failure (the decoder always
// exposes it for a RAW decode).
bool pixel_matrix(const spk::io::RawMetadata& metadata, Mat3& out) {
    double values[9] = {};
    double magnitude = 0.0;
    for (int row = 0; row < 3; ++row) {
        for (int col = 0; col < 3; ++col) {
            const double value =
                double(metadata.camera_to_output[std::size_t(row) * 4 + std::size_t(col)]);
            values[row * 3 + col] = value;
            magnitude = std::max(magnitude, std::abs(value));
        }
    }
    if (!std::isfinite(magnitude) || !(magnitude > 0.0)) return false;
    out = Mat3::from_row_major(values);
    return true;
}

bool finite_matrix(const Mat3& matrix) {
    for (int row = 0; row < 3; ++row)
        for (int col = 0; col < 3; ++col)
            if (!std::isfinite(matrix.m[row][col])) return false;
    return true;
}

// The white point this frame was decoded at. A custom white balance is the
// requested Temperature/Tint; As Shot iterates the camera neutral through the
// SDK's NeutralToXY (design §3.7), which is the one place the dual path is
// allowed to be slower than the single-matrix inverse.
XyCoord frame_white(const DualIlluminant& dual, const spk::io::RawMetadata& metadata,
                    double temperature_k, double tint, double& resolved_k, double& resolved_tint) {
    if (temperature_k > 0.0) {
        double x = 0.0, y = 0.0;
        temperature_tint_to_xy(temperature_k, tint, x, y);
        resolved_k = temperature_k;
        resolved_tint = tint;
        return {x, y};
    }
    std::array<double, 3> neutral{1.0, 1.0, 1.0};
    const auto& wb = metadata.camera_whitebalance;
    if (wb[0] > 0.0f && wb[1] > 0.0f && wb[2] > 0.0f)
        neutral = {1.0 / double(wb[0]), 1.0 / double(wb[1]), 1.0 / double(wb[2])};
    if (neutral[1] > 0.0)
        for (double& value : neutral) value /= neutral[1];
    const XyCoord white = dual.neutral_to_xy(neutral);
    double k = 0.0, t = 0.0;
    xy_to_temperature_tint(white.x, white.y, k, t);
    resolved_k = k;
    resolved_tint = t;
    return white;
}

}  // namespace

spk::io::RawMetadata dng_calibration_snapshot(const LibRaw& raw) {
    spk::io::RawMetadata metadata;
    for (unsigned i = 0; i < 2; ++i) {
        const libraw_dng_color_t& source = raw.imgdata.color.dng_color[i];
        spk::io::RawDngCalibration& target = metadata.dng_calibration[i];
        target.illuminant = source.illuminant == 0xffff ? 0 : source.illuminant;
        target.has_color_matrix = floats_present(&source.colormatrix[0][0], 12);
        target.has_forward_matrix = floats_present(&source.forwardmatrix[0][0], 12);
        target.has_camera_calibration = floats_present(&source.calibration[0][0], 16);
        for (unsigned row = 0; row < 3; ++row) {
            for (unsigned col = 0; col < 3; ++col) {
                target.camera_from_xyz[row * 3 + col] = source.colormatrix[row][col];
                target.xyz_from_camera[row * 3 + col] = source.forwardmatrix[row][col];
                target.camera_calibration[row * 3 + col] = source.calibration[row][col];
            }
        }
    }
    metadata.dng_has_dual_calibration = metadata.dng_calibration[0].has_color_matrix &&
                                        metadata.dng_calibration[1].has_color_matrix;
    for (unsigned c = 0; c < 4; ++c) {
        const float balance = raw.imgdata.color.dng_levels.analogbalance[c];
        metadata.dng_analog_balance[c] = (std::isfinite(balance) && balance != 0.0f) ? balance : 1.0f;
    }
    // The matrix the decoder actually used (`cam_xyz`, already multiplied by
    // CameraCalibration when the file has one). Kept for consumers that compare
    // the two calibration branches; the dual path's M_old no longer derives
    // from it but from `camera_to_output` (R-10).
    for (unsigned row = 0; row < 3; ++row)
        for (unsigned col = 0; col < 3; ++col)
            metadata.camera_from_xyz[row * 3 + col] = raw.imgdata.color.cam_xyz[row][col];
    return metadata;
}

void describe_color_calibration(const spk::io::RawMetadata& metadata,
                                double white_temperature_k, double tint, bool requested_dual,
                                ColorCalibrationInfo& info) {
    info = ColorCalibrationInfo{};
    info.requested = requested_dual ? "dng-dual" : "decoder";
    const DualIlluminant dual = spk::io::dual_illuminant_from_metadata(metadata);
    const DualCalibrationStatus status = dual.validate();
    info.illuminant1_k = dual.temperature1();
    info.illuminant2_k = dual.temperature2();
    info.available = status == DualCalibrationStatus::ok;
    if (!info.available) {
        info.reason = spk::io::dual_calibration_message(status);
        return;
    }
    if (white_temperature_k > 0.0) {
        const auto weight = spk::io::illuminant_weight(dual.temperature1(), dual.temperature2(),
                                                       white_temperature_k);
        info.weight_g = weight.g;
    }
    info.white_temperature_k = white_temperature_k > 0.0 ? white_temperature_k : 0.0;
    info.white_tint = white_temperature_k > 0.0 ? tint : 0.0;
}

bool dual_white_balance(const spk::io::RawMetadata& metadata, double temperature_k, double tint,
                        std::array<float, 4>& mul, std::string& error) {
    const DualIlluminant dual = spk::io::dual_illuminant_from_metadata(metadata);
    const DualCalibrationStatus status = dual.validate();
    if (status != DualCalibrationStatus::ok) {
        error = spk::io::dual_calibration_message(status);
        return false;
    }
    double x = 0.0, y = 0.0;
    temperature_tint_to_xy(temperature_k, tint, x, y);
    const ColorSpec spec = dual.spec_for_white({x, y});
    if (!spec.valid) {
        error = "DNG color calibration produced a singular white-point transform";
        return false;
    }
    // Design §3.5: the interpolated ColorMatrix replaces the single D65 branch
    // in the existing multiplier maths; nothing else about the WB changes.
    const std::array<float, 9> matrix = spk::io::matrix_to_row_major(spec.camera_from_xyz);
    return multipliers_for_matrix(matrix, temperature_k, tint, mul, error);
}

bool apply_dual_calibration(FloatImage& image, const spk::io::RawMetadata& metadata,
                            double white_temperature_k, double tint, ColorCalibrationInfo& info,
                            std::string& error) {
    info = ColorCalibrationInfo{};
    info.requested = "dng-dual";
    const DualIlluminant dual = spk::io::dual_illuminant_from_metadata(metadata);
    const DualCalibrationStatus status = dual.validate();
    info.illuminant1_k = dual.temperature1();
    info.illuminant2_k = dual.temperature2();
    if (status != DualCalibrationStatus::ok) {
        // Design §3.5: never fall back to the single matrix silently.
        info.reason = spk::io::dual_calibration_message(status);
        error = info.reason;
        return false;
    }
    info.available = true;

    double resolved_k = 0.0, resolved_tint = 0.0;
    const XyCoord white = frame_white(dual, metadata, white_temperature_k, tint, resolved_k,
                                      resolved_tint);
    // t19 §3.6 / V-6 / R-10: M_old is the decoder's own pixel matrix
    // (`camera_to_output`, the branch LibRaw selected, no white-point
    // substitute); M_unnorm is the SDK construction at the **frame's** white
    // (Q * PCSfromCamera(frame_white) * diag(camera_white), weight g included,
    // no s). `prophoto_gain()` applies s = [M_old*n]_g / [M_unnorm*n]_g and
    // returns G = M_new * M_old^-1; the frame white belongs only to M_unnorm.
    Mat3 m_old;
    if (!pixel_matrix(metadata, m_old) || !finite_matrix(m_old)) {
        error = "the decoder camera-to-ProPhoto matrix is missing or singular";
        info.reason = error;
        return false;
    }
    spk::io::ProPhotoGain gain;
    if (!spk::io::prophoto_gain(dual, white, m_old, gain, error)) {
        info.reason = error;
        return false;
    }
    const Mat3& matrix = gain.prophoto_from_prophoto;
    if (image.width == 0 || image.height == 0 ||
        image.rgb.size() != std::size_t(image.width) * image.height * 3) {
        error = "invalid dual-calibration frame dimensions";
        return false;
    }
    const std::size_t pixels = std::size_t(image.width) * image.height;
    for (std::size_t p = 0; p < pixels; ++p) {
        float* pixel = image.rgb.data() + p * 3;
        const double in[3] = {pixel[0], pixel[1], pixel[2]};
        double out[3];
        matrix.apply(in, out);
        pixel[0] = float(out[0]);
        pixel[1] = float(out[1]);
        pixel[2] = float(out[2]);
    }
    // t25: read-only measurement interface. These are the matrices this decode
    // actually used -- `m_old` (the decoder's camera_to_output) and the final G
    // applied above -- not a re-derivation. `has_matrices` gates their presence
    // in metadata so default/unsupported paths keep their shape.
    for (int row = 0; row < 3; ++row) {
        for (int col = 0; col < 3; ++col) {
            info.camera_to_output[std::size_t(row) * 3 + std::size_t(col)] = m_old.m[row][col];
            info.gain[std::size_t(row) * 3 + std::size_t(col)] = matrix.m[row][col];
        }
    }
    info.has_matrices = true;
    info.weight_g = gain.weight_g;
    info.white_temperature_k = resolved_k;
    info.white_tint = resolved_tint;
    return true;
}

}  // namespace spkhost
