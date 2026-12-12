// color_calibration.hpp -- the host side of decode.color_calibration (WP-3I
// §3). The maths lives in engine/src/io/dng_color_calibration.{hpp,cpp} (the
// engine member's PR-1/PR-2); this file only decides which white point the
// frame used, converts LibRaw's per-file calibration into that interface, and
// applies the resulting camera->ProPhoto change to the decoded float frame.
//
// Both use sites from the frozen contract are here:
//   A. white-balance multipliers (design §3.5) -- the interpolated ColorMatrix
//      replaces LibRaw's single D65 branch, for a custom decode white balance;
//   B. the camera->ProPhoto re-derivation (design §3.6) -- one 3x3 gain
//      G = M_new * M_old^-1 over the decoded frame, with the design's neutral
//      scale `s` (see dng_color_calibration.hpp's prophoto_gain).
#pragma once

#include <array>
#include <string>

#include "dng_metadata.hpp"
#include "image_io.hpp"
#include "io/raw_decoder.hpp"

class LibRaw;

namespace spkhost {

// The DNG calibration fields of an opened LibRaw, in the shape
// `dng_color_calibration.hpp` consumes. Mirrors
// engine/src/io/raw_decoder.cpp::capture_dng_calibration because the custom
// white-balance path runs before a decoded RawMetadata exists.
spk::io::RawMetadata dng_calibration_snapshot(const LibRaw& raw);

// `metadata.color_calibration` without touching pixels (probe and the
// "decoder" path). `requested_dual` only sets the echoed `requested` value.
void describe_color_calibration(const spk::io::RawMetadata& metadata,
                                double white_temperature_k, double tint, bool requested_dual,
                                ColorCalibrationInfo& info);

// Design §3.5: multipliers from the interpolated ColorMatrix at the requested
// temperature, with the same Robertson tint maths as HEAD. Only called for
// decode.color_calibration = "dng-dual"; returns false with the contract's
// message when the file cannot be interpolated.
bool dual_white_balance(const spk::io::RawMetadata& metadata, double temperature_k, double tint,
                        std::array<float, 4>& mul, std::string& error);

// Design §3.6: apply G = M_new * M_old^-1 to every pixel and fill `info`.
// `white_temperature_k <= 0` means "As Shot": the white point comes from
// DualIlluminant::neutral_to_xy(1/cam_mul). Returns false (pixels untouched)
// for a file that cannot be interpolated -- never a silent single-matrix
// fallback.
bool apply_dual_calibration(FloatImage& image, const spk::io::RawMetadata& metadata,
                            double white_temperature_k, double tint, ColorCalibrationInfo& info,
                            std::string& error);

}  // namespace spkhost
