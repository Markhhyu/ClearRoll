// dng_opcodes.hpp -- the subset of DNG lens opcodes WP-3I applies (design §5).
//
// Only OpcodeList3 is consumed: it is the list the DNG specification defines
// *after* demosaicing, which is the stage of this host's float RGB frame. The
// lists 1 and 2 are parsed only to report their entry counts, because this
// decoder has no pre-demosaic pixel buffer to apply them to (design §5.1).
//
// Two opcodes are supported, and both are read from the DNG 1.7 chapter 7
// container, whose integers and doubles are always big-endian even when the
// surrounding TIFF is little-endian:
//   * ID 1 WarpRectilinear      (dng_lens_correction.cpp, DNG 1.3.0.0)
//   * ID 3 FixVignetteRadial    (dng_lens_correction.cpp, DNG 1.3.0.0)
// Every other ID is reported, never silently skipped: an optional opcode
// (header flag bit 0) is skipped and listed, a required one fails the decode
// (design §5.6, Trap 16).
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

#include "dng_metadata.hpp"
#include "image_io.hpp"

namespace spkhost {

// One OpcodeList tag's bytes. LibRaw hands them over already copied out of the
// file (libraw_dng_levels_t::rawopcodes), so nothing here touches the disk.
struct OpcodeListBytes {
    const std::uint8_t* data = nullptr;
    std::size_t size = 0;
};

// dng_warp_params_rectilinear, restricted to what a 3-plane RGB frame uses.
struct WarpRectilinear {
    std::uint32_t flags = 0;
    std::vector<std::array<double, 4>> radial;      // per plane K0..K3
    std::vector<std::array<double, 2>> tangential;  // per plane kt0,kt1
    double center_h = 0.5, center_v = 0.5;           // normalized [0,1]
};

// dng_vignette_radial_params.
struct FixVignetteRadial {
    std::uint32_t flags = 0;
    std::array<double, 5> k{};                       // k0..k4
    double center_h = 0.5, center_v = 0.5;           // normalized [0,1]
};

struct OpcodeList {
    std::vector<WarpRectilinear> warps;       // OpcodeList3 entries, file order
    std::vector<FixVignetteRadial> vignettes; // OpcodeList3 entries, file order
};

// Parses the three lists and fills info.present/lists/skipped_*. `metadata_only`
// validates the container **and every supported payload** (warp/vignette
// parameters included) but keeps no parameter payloads, so `probe` and `open`
// report the same inventory and a malformed opcode cannot look healthy from
// `probe`. Returns false with `error` for a truncated/malformed list and for a
// required unsupported opcode.
bool parse_opcode_lists(const std::array<OpcodeListBytes, 3>& lists, bool metadata_only,
                        LensOpcodeInfo& info, OpcodeList& out, std::string& error);

// Applies the parsed list to a decoded frame: vignette gains at the source
// pixel first, then one bicubic resample per warp (design §5.4). `flip` is
// LibRaw's `sizes.flip` (RawMetadata::raw_flip); `pixel_aspect` its
// `sizes.pixel_aspect`. The FloatImage is in displayed orientation, the
// opcode coordinates are in stored orientation, so every access goes through
// the flip mapping. Returns false with `error` and leaves the pixels untouched.
bool apply_lens_opcodes(FloatImage& image, int flip, double pixel_aspect,
                        const OpcodeList& list, LensOpcodeInfo& info, std::string& error);

// True when the parameters do nothing (K0=1, other terms 0; or all k=0).
bool warp_is_nop(const WarpRectilinear& warp);
bool vignette_is_nop(const FixVignetteRadial& op);

}  // namespace spkhost
