// dng_metadata.hpp -- the two additive metadata blocks WP-3I reports for a
// decoded frame: the camera profile (Adobe .dcp / a DNG's embedded profile)
// and the DNG OpcodeList1/2/3 inventory.
//
// Both are *reports*, not requests. `probe` fills them from the file alone
// (requested == false, applied == false); `open`/`redecode` fill them after
// the decode options have been applied, so the same keys are present in both
// replies and a client can tell "not asked for" from "asked for, nothing to
// do" from "asked for, applied". Absent keys in a reply mean the host predates
// WP-3I: clients must treat that as "not enabled" (HOST-PROTOCOL.md).
#pragma once

#include <array>
#include <cstdint>
#include <string>
#include <vector>

namespace spkhost {

// One `metadata.profile` block (design §7.1). Dimensions/encoding describe the
// dtype-1 map that would be used; `weight_g` is the inverse-temperature weight
// between the two calibration tables (1 = table 1 only, 0 = table 2 only).
struct ProfileInfo {
    bool requested = false;   // decode.camera_profile was present
    bool applied = false;     // the tables actually changed pixels
    std::string source;       // "embedded" | "file"
    std::string path;         // source == "file": the caller's .dcp path
    std::string name;         // ProfileName (50936)
    std::string copyright;    // ProfileCopyright (50942)
    std::string calibration_signature;   // ProfileCalibrationSignature (50932)
    std::string unique_camera_model;     // UniqueCameraModel (50708)
    bool present = false;     // the container carries a HueSatMap or LookTable
    bool has_hue_sat_map = false;
    bool has_second_hue_sat_map = false;
    bool has_look_table = false;
    std::array<int, 3> hue_sat_dims{};    // ProfileHueSatMapDims (50937)
    std::array<int, 3> hue_sat_dims2{};   // the data-2 table's dims, when present
    std::array<int, 3> look_dims{};       // ProfileLookTableDims (50981)
    int hue_sat_encoding = 0;   // 0 = linear, 1 = sRGB, -1 = unsupported value
    int look_encoding = 0;
    bool encoding_ignored_for_2_5d = false;   // design §4.6 decision
    double weight_g = 1.0;
    double white_point_k = 0.0;   // CCT the weight was evaluated at (0 = unknown)
    // Tags that were present but are deliberately not applied (design §4.2).
    std::vector<std::string> ignored;
    std::string reason;   // why nothing was applied, when that needs saying
};

// One `metadata.lens_opcodes` block (design §5.6/§7.1). Entry order is the
// execution order: FixVignetteRadial (3) first, then WarpRectilinear (1).
struct LensOpcodeInfo {
    std::string requested = "ignore";   // "ignore" | "apply"
    bool present = false;               // any OpcodeList tag carries bytes
    bool applied = false;
    std::array<int, 3> lists{};         // entry counts for OpcodeList1/2/3
    std::vector<std::uint32_t> applied_ids;
    std::vector<std::uint32_t> skipped_optional;
    std::vector<std::uint32_t> skipped_unsupported;
    std::vector<std::string> unsupported_names;
    bool deferred_full_size = false;    // half_size decode: needs redecode
    std::string reason;
};

// One `metadata.color_calibration` block (design §3/§7.1). Reported for every
// RAW so a panel can tell "this file could be interpolated" from "it has a
// single calibration"; `requested` echoes decode.color_calibration.
struct ColorCalibrationInfo {
    std::string requested = "decoder";   // "decoder" | "dng-dual"
    bool available = false;
    double illuminant1_k = 0.0;
    double illuminant2_k = 0.0;
    double weight_g = 1.0;
    double white_temperature_k = 0.0;
    double white_tint = 0.0;
    std::string reason;
    // Read-only matrices for the real-IPC gain measurement (t24). Present only
    // when `decode.color_calibration == "dng-dual"` was applied to this frame:
    // `camera_to_output` is the decoder matrix that produced the pixels (M_old)
    // and `gain` is the G this decode actually applied (M_new * M_old^-1), both
    // row-major with row i = output channel i. Absent otherwise, so the
    // default metadata shape does not change.
    bool has_matrices = false;
    std::array<double, 9> camera_to_output{};
    std::array<double, 9> gain{};
};

}  // namespace spkhost
