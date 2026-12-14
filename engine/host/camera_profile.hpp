// camera_profile.hpp -- the Adobe camera profile (.dcp / a DNG's embedded
// profile) subset WP-3I applies (design §4).
//
// A .dcp is a TIFF container whose IFD0 carries the same profile tags a DNG
// carries, so the reader is a small file-backed TIFF IFD0 reader (the in-memory
// TiffBytes in tiff_ifd.cpp would require loading a 30-60 MB DNG whole just to
// read a 1 MB table). Only IFD0 is consulted, per design §4.1/§4.2.
//
// Supported: ProfileHueSatMapData1/2 (+Dims/Encoding) and ProfileLookTable*
// (+Dims/Encoding), including the skipSat0 storage variant. ProfileToneCurve,
// BaselineExposureOffset and DefaultBlackRender are deliberately not applied
// and are listed in `metadata.profile.ignored`.
#pragma once

#include <array>
#include <cstdint>
#include <filesystem>
#include <string>
#include <vector>

#include "dng_metadata.hpp"
#include "image_io.hpp"

namespace spkhost {

// One hue/sat/value table in the SDK's index order: value outermost, hue in the
// middle, saturation innermost, three floats per entry (hueShift in degrees,
// satScale, valScale) -- dng_hue_sat_map.cpp::SetDivisions.
struct ProfileTable {
    int hue = 0, sat = 0, val = 0;
    int encoding = 0;            // 0 = linear, 1 = sRGB, -1 = unsupported value
    std::vector<float> data;     // hue*sat*val*3
    bool valid() const { return hue >= 1 && sat >= 2 && val >= 1 && !data.empty(); }
};

struct CameraProfile {
    ProfileInfo info;
    ProfileTable hue_sat1, hue_sat2;   // data 2 shares data 1's dims (one tag)
    ProfileTable look;
    bool has_second = false;
    std::array<int, 2> illuminant{};   // CalibrationIlluminant1/2, 0 = unspecified
};

// Validates a `decode.camera_profile` file request. On failure `error_code` is
// one of HOST-PROTOCOL.md's codes and `error_message` names the problem; a
// non-TIFF payload is `unsupported`, a missing file `not_found`.
bool check_profile_file(const std::string& path_utf8, std::string& error_code, std::string& error_message);

// Reads the profile. `embedded` selects the DNG's own IFD0 (and requires the
// DNGVersion tag); otherwise `file` is a standalone .dcp. `metadata_only` skips
// the table payloads and is what `probe` uses. Returns false with a message
// (no "unsupported:" prefix; callers add the host error class).
bool load_camera_profile(const std::filesystem::path& file, bool embedded, bool metadata_only,
                         CameraProfile& out, std::string& error);

// Resolve the white-dependent tables once, before choosing the Bayer
// demosaicer. Empty tables must not switch a RAW from Vulkan to LibRaw.
struct PreparedCameraProfile {
    ProfileInfo info;
    ProfileTable hue_sat, look;
    bool changes_pixels() const { return hue_sat.valid() || look.valid(); }
};

bool prepare_decode_profile(const std::filesystem::path& path, const DecodeOptions& options,
                            const Probe& probe, PreparedCameraProfile& prepared, std::string& error);
bool apply_camera_profile(FloatImage& image, PreparedCameraProfile& prepared);

// Applies HueSatMap then LookTable to a linear ProPhoto frame (design §4.7),
// bridging the decoder's white-normalised "ProPhoto D65" values to the DNG
// PCS ProPhoto (D50) values the tables are defined on (design §4.8).
// `white_cct` is the CCT of the frame's white balance (0 = unknown, table 1).
bool apply_camera_profile(FloatImage& image, CameraProfile& profile, double white_cct);

// dng_camera_profile::IlluminantToTemperature (design §3.2); 0 = not usable.
double illuminant_temperature(unsigned illuminant);

// Test seam: the fixed 3x3 maps ProPhoto D65 -> ProPhoto D50 and back.
void profile_bridge_matrices(std::array<double, 9>& to_d50, std::array<double, 9>& to_d65);

}  // namespace spkhost
