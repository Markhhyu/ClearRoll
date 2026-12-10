// subject_mask.hpp -- subject/background matte for host-side local adjustments.
//
// The local-adjust pass runs on the finished linear-light frame (see
// local_adjust.hpp). A `subject` layer first asks the optional ONNX ISNet model
// for a probability map on a small source view; when that runtime is absent it
// falls back to the colour segmentation that was here before. Either path ends
// in a signed distance field on a small working grid.
// The host pass samples that field at output coordinates: the grid is built
// from the frame, not from the preview or export size, so the same normalised
// point gets the same weight at 192 px and at 24 MP.
//
// No exceptions: a null frame, a NaN-only frame, a flat field or a mask whose
// area is implausible falls back to a centred ellipse, so a grade always has a
// mask to work with.

#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace spkhost {

// Optional display-encoded sRGB source (not the film print) for the semantic
// model.  The host builds it in the current crop/rotation, so its coordinates
// are already those of the finished frame.
struct SubjectSource {
    const float* rgb = nullptr;  // row-major RGB, 0..1, sRGB encoded
    uint32_t width = 0, height = 0;
};

struct SubjectMask {
    uint32_t w = 0, h = 0;  // working-grid dimensions (long edge <= 384)
    // Signed distance to the mask edge in fractions of the short side:
    // positive inside the subject, negative in the background, zero on the
    // edge. The unit is what lets `feather` be a distance rather than a blur,
    // and it is independent of the frame's pixel count.
    std::vector<float> sdf;

    // Bilinear sample at normalised frame coordinates (0 = left/top edge,
    // 1 = right/bottom edge). Returns 0 for an empty mask.
    float sample(double nx, double ny) const noexcept;
};

// Builds a subject mask from a w*h*3 linear-light RGB frame. Never throws;
// every degenerate input returns the centred-ellipse fallback.  A non-empty
// `cache_key` lets the host reuse the matte across preview renders of the same
// frame and crop; slider changes must not rerun the model. PV2 may build the
// colour matte from the sRGB source before any post-develop grading.
SubjectMask build_subject_mask(const float* rgb, uint32_t w, uint32_t h,
                               const std::string& cache_key = {},
                               const SubjectSource* source = nullptr,
                               bool allow_source_matte = false);

// Evicts all cached subject masks (called when the active segmentation model changes).
void clear_subject_mask_cache();

// Converts a semantic model probability map (pw x ph, values in 0..1) into the
// normalised signed-distance working grid (mw x mh). Exposed for unit testing.
SubjectMask subject_mask_from_probability(const std::vector<float>& probability,
                                          uint32_t pw, uint32_t ph,
                                          uint32_t mw, uint32_t mh);

}  // namespace spkhost
