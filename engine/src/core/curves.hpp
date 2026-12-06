// curves.hpp -- density curves, DIR couplers, and the print-curve morph.
//
// Ports of `model/density_curves.py`, `model/couplers.py` and
// `utils/morph_curves.py`. All of it is small-array work over measured data,
// run once per stock pair; the per-pixel side is a 1-D LUT lookup on the GPU,
// and what these produce is that LUT's contents.
#pragma once
#include <vector>

#include "numeric.hpp"
#include "params.hpp"
#include "profile.hpp"

namespace spk {

// The three tables the GPU's `interp_channel` reads: the per-channel x axis,
// the reciprocal of each step (0 where the axis repeats, as `fast_interp`
// does), and the values. All (K, 3) / (K-1, 3) row-major float64; the caller
// narrows to float32 on upload.
struct InterpTables {
    Vec x;      // (K, 3)
    Vec inv;    // (K-1, 3)
    Vec y;      // (K, 3)
    size_t k = 0;
};

// `x_axis / gamma` per channel, as `interpolate_exposure_to_density` builds it.
// `gamma` is one value per channel.
void build_interp_tables(const Vec& log_exposure, const double gamma[3],
                         const Vec& curves, InterpTables& out);

// P1-7: the development morph. Push/pull processing and developer temperature
// bend the measured density curve without a per-stock profile: the calibrated
// form is `D_push(E) = amplitude * D(E * exposure_scale + shift)`, fitted to
// Portra 800's measured push 1 and push 2 profiles (per channel, quadratic in
// the push stops). Temperature is folded into an effective push -- C-41's rule
// of thumb, one degree is about a sixth of a stop of development -- and the
// grain is scaled with it. `p.active = false` is the exact bypass.
struct DevelopmentMorph {
    bool active = false;
    double amplitude[3] = {1.0, 1.0, 1.0};
    double exposure_scale[3] = {1.0, 1.0, 1.0};
    double shift[3] = {0.0, 0.0, 0.0};   // log10 exposure units
    double base_fog_delta[3] = {0.0, 0.0, 0.0};  // push-induced Dmin / base+fog increase
    double grain_scale = 1.0;
    double effective_push_stops = 0.0;
};

void development_morph(const DevelopmentParams& p, DevelopmentMorph& out);

// The same table, with the development morph baked in. At
// `morph.active = false` this is exactly `build_interp_tables`.
void build_interp_tables_development(const Vec& log_exposure, const double gamma[3],
                                     const Vec& curves, const DevelopmentMorph& morph,
                                     InterpTables& out);

// Unit coupler matrix before `params.amount` scaling.
void dir_couplers_matrix_unit(const DirCouplersParams& p, double out[9]);

// `couplers.compute_dir_couplers_matrix(params) * params.amount`. Row is the
// donor layer that releases inhibitor, column the receiver whose exposure is
// reduced -- and the convention is the same on both sides of the diagonal.
void dir_couplers_matrix(const DirCouplersParams& p, double out[9]);

// Split `dir_couplers_matrix(p, ...)` into diagonal same-layer terms (Eberhard /
// intralayer acutance) and off-diagonal inter-layer terms (timed DIAR diffusion)
// such that `out_same[i] + out_inter[i] == out[i]` for every entry.
void dir_couplers_matrices_split(const DirCouplersParams& p, double out_same[9],
                                 double out_inter[9]);

// Saturating Langmuir inhibitor release (negatives: donor-side exhaustion) and
// receiver saturation (positives: Shuto et al. 1997 reversal interimage).
struct DirLangmuirParams {
    bool donor_active = false;
    bool receiver_active = false;
    double donor_k[3] = {0.0, 0.0, 0.0};
    double donor_d_ref[3] = {0.0, 0.0, 0.0};
    double receiver_kr[3] = {0.0, 0.0, 0.0};
    double receiver_c_ref[3] = {0.0, 0.0, 0.0};
};

void compute_dir_langmuir_params(const Vec& curves, const DirCouplersParams& p,
                                 bool positive, DirLangmuirParams& out);

// Largest uniform scale in [0, 1] keeping `log_exposure - corr(curves, s * matrix)`
// strictly increasing with slope >= `min_slope` across all channels. Returns 1.0
// immediately whenever `matrix` is already inside the monotone domain.
double dir_couplers_monotone_scale(const Vec& curves, const Vec& log_exposure,
                                   const double matrix[9], bool positive,
                                   const DirLangmuirParams* langmuir = nullptr,
                                   double min_slope = 0.05);

// `couplers.compute_density_curves_before_dir_couplers`.
//
// DIR couplers raise same-layer contrast, and a film is designed so the
// *finished* curves are the measured ones. To reproduce a measured grey ramp
// the pipeline therefore needs the curves as they were *before* the couplers
// acted, which is this inverse.
void density_curves_before_dir_couplers(const Vec& curves, const Vec& log_exposure,
                                        const double matrix[9], bool positive, Vec& out,
                                        const DirLangmuirParams* langmuir = nullptr);

// `morph_curves.apply_print_curves_morph`.
//
// At the shipped defaults (`active = False`) this is the fitted density
// evaluated straight from the profile's model -- a sum of normal CDFs -- and
// nothing else runs. The morph itself is implemented too, because a parameter
// that is unreachable today is a parameter that will be wrong the first time
// it is wired up.
bool print_curves_morph(const Vec& log_exposure, const DensityCurvesModel& model,
                        const PrintCurvesMorphParams& morph, bool positive,
                        Vec& out, std::string& error);

}  // namespace spk
