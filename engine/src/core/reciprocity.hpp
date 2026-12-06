// reciprocity.hpp -- Per-pixel irradiance-dependent and per-channel
// reciprocity failure curves from official Ilford, Kodak, and Fujifilm
// datasheets.
//
// Legacy ClearRoll/spektrafilm applied `profile.info.reciprocity.stops_at(t)`
// as a scalar positive boost across the whole frame. Physical reciprocity
// failure (Schwarzschild / Kron-Halm law) reduces effective exposure more
// strongly in low-irradiance shadows than in bright highlights, and shifts R/G/B
// channel speeds independently on multi-layer colour emulsions.
#pragma once

#include "profile.hpp"

namespace spk {

constexpr size_t kReciprocityLutSize = 128;
constexpr double kReciprocityLog2TMin = -4.0;   // 1/16 s
constexpr double kReciprocityLog2TMax = 16.0;   // 65536 s

struct ReciprocityCurveInfo {
    bool active = false;
    bool is_bw = false;
    double threshold_s = 0.0;
    double schwarzschild_p = 1.0;
    const char* source = "";
};

// Populates a 3 x kReciprocityLutSize table of sensitivity losses in stops
// (>= 0, monotone non-decreasing in log2(t_eff)) over [kReciprocityLog2TMin,
// kReciprocityLog2TMax]. Returns false if the stock has no reciprocity curve.
bool evaluate_reciprocity_lut(const Profile& film,
                              float out_lut[3][kReciprocityLutSize],
                              ReciprocityCurveInfo* info_out = nullptr);

// Host-side query at a specific (time_s, relative_irradiance) for unit tests.
void sample_reciprocity_loss(const Profile& film, double time_s,
                             double relative_irradiance,
                             double out_loss_ev[3]);

}  // namespace spk
