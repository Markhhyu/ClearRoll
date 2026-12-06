// camera_ssf.hpp -- Phase 3 AMPAS rawtoaces-data Camera Spectral Sensitivity Function
// (SSF) frontend spectral calibration.
//
// Fits a white-preserving 3x3 spectral adaptation matrix `M_ssf` between a sensor's
// generic ColorMatrix/IDT linear output and its true spectral sensitivity integrated
// against the active film stock's spectral sensitivity over 24 ColorChecker patches.
//
// Attribution (`AGENTS.md` §1.1):
//   - Reference SSF benchmarks inspired by AMPAS `rawtoaces-data` (BSD-3-Clause)
//     and Jiang et al. (CVPR 2013) camera sensitivity measurements (`sony_a7r2`,
//     `canon_5d_mk2`, `nikon_d810`, `arri_alexa` reference families; modern body
//     profiles `sony_a7m4`, `canon_r5`, `nikon_z7`, `fujifilm_xt4`, `leica_m11`,
//     `panasonic_s1h` are marked `estimated` sensor-family models).
//   - 24-patch ColorChecker 380-780 nm spectral basis reconstructed from ISO 17321 /
//     BabelColor spectrophotometric anchors (`estimated` smooth Gaussian/sigmoid
//     basis for self-contained header-free binary embedding).
#pragma once
#include <string>

#include "blob.hpp"
#include "colour.hpp"
#include "numeric.hpp"

namespace spk {

bool is_known_camera_ssf_profile(const std::string& profile);

// Case-insensitive substring matcher from EXIF Make/Model (e.g. "SONY" + "ILCE-7M4" -> "sony_a7m4").
// Returns empty string when no curated camera family matches.
std::string match_camera_ssf_from_exif(const std::string& make, const std::string& model);

// Computes a white-point-invariant 3x3 spectral adaptation matrix `out_m_ssf` (applied right
// before `tc_b` in linear `input_color_space`) reducing camera-vs-CIE metameric bias along the
// target film's `film_sensitivity` curves (81 x 3 row-major on 380..780 nm).
bool compute_camera_ssf_adaptation(const Colour& colour, const Blob& blob,
                                   const std::string& profile_id,
                                   const std::string& input_color_space,
                                   const std::string& ref_illuminant,
                                   const Vec& film_sensitivity,
                                   Mat3& out_m_ssf,
                                   std::string& error);

}  // namespace spk
