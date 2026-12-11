#pragma once

#include "local_adjust.hpp"
#include "output.hpp"
#include "subject_mask.hpp"

namespace spkhost::app {

struct LocalPassTiming {
    double unpack_ms = 0, linear_ms = 0, mask_ms = 0, grade_ms = 0, encode_ms = 0, pack_ms = 0;
};

// Same worker rule as the grade itself, so SPEKTRALAB_LOCAL_THREADS=1 is a
// serial baseline for the whole host pass and not only the per-pixel math.
void note_local_timings(spk::Json& timings, const LocalPassTiming& timing);
void grade_rgba_pixels(const OutputTransform& t, const std::vector<LocalLayer>& layers,
                       uint32_t w, uint32_t h, bool rgba16, std::vector<uint8_t>& payload,
                       const std::string& mask_key, const SubjectSource* source,
                       LocalPassTiming* timing);
void grade_rgb_pixels(const OutputTransform& t, const std::vector<LocalLayer>& layers,
                      uint32_t w, uint32_t h, bool rgba16, std::vector<uint8_t>& pixels,
                      const std::string& mask_key, const SubjectSource* source,
                      LocalPassTiming* timing);

} // namespace spkhost::app
