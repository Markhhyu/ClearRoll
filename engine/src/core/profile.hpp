// profile.hpp -- a measured film or paper profile, loaded from the same JSON
// the Python engine reads.
//
// The profiles did not need porting: `data/profiles/*.json` is already the
// wire format, and `engine/tools/bake_resources.py` copies them into the app
// bundle byte for byte. What this adds is the *shape check* that
// `ProfileData.__post_init__` performed implicitly by handing everything to
// numpy -- and it is stricter on purpose. A profile whose `density_curves`
// arrives (3, 256) instead of (256, 3) must fail at load, not silently
// produce a plausible photograph.
#pragma once
#include <string>
#include <vector>

#include "json.hpp"
#include "numeric.hpp"

namespace spk {

struct DensityCurvesModel {
    std::string model_type = "cdfs";
    size_t n_channels = 0, n_layers = 0;
    Vec centers, amplitudes, sigmas;    // (n_channels, n_layers) row-major
};

struct EdrToneMap {
    int version = 0;
    /// The film the table was measured against (the profile JSON's
    /// calibration_film).  Empty on a profile that predates the field.
    std::string calibration_film;
    double domain_log2_y[2] = {0.0, 0.0};
    double toe_y = 0.0, shoulder_y = 1.0;
    Vec target_log2_y;

    bool available() const { return version == 1 && target_log2_y.size() >= 2; }
};

/// Optional per-profile grain structure (P1 #7).  A profile that carries one
/// replaces the hard-coded row in params.cpp; a profile without one keeps the
/// old fallback.
struct ProfileGrainStructure {
    bool present = false;
    double clump_sigma_um[3] = {0.0, 0.0, 0.0};
    double amplitude_scale = 1.0;
    bool folded_poisson = false;
    bool legacy_continuous = false;
    /// measured | blue_neg_pending | no_public_data | not_applicable
    std::string status;
    std::string source;
    std::string confidence;
};

/// Long-exposure reciprocity correction from a manufacturer's table.  Times
/// are seconds and stops are the extra lens opening the sheet asks for.
struct ReciprocityTable {
    Vec time_s, stops;
    std::string source;
    bool available() const { return time_s.size() >= 2 && time_s.size() == stops.size(); }
    double stops_at(double t) const {
        if (!available() || !(t > time_s.front())) return 0.0;
        if (t >= time_s.back()) return stops.back();
        const double x = std::log2(t);
        for (size_t i = 1; i < time_s.size(); ++i) {
            if (t > time_s[i]) continue;
            const double x0 = std::log2(time_s[i - 1]), x1 = std::log2(time_s[i]);
            const double f = x1 > x0 ? (x - x0) / (x1 - x0) : 0.0;
            return stops[i - 1] + f * (stops[i] - stops[i - 1]);
        }
        return stops.back();
    }
};

struct ProfileInfo {
    std::string stock, name, type = "negative", support = "film", stage = "filming";
    std::string use = "still", antihalation = "weak", target_print;
    std::string base_material;
    double base_thickness_um = 0.0;
    std::string channel_model = "color", densitometer = "status_M";
    double log_sensitivity_density_over_min = 0.2;
    std::string reference_illuminant = "D55", viewing_illuminant = "D50";
    /// The stock's nominal ISO/EI; 0 means the profile does not declare one.
    int iso = 0;
    ProfileGrainStructure grain_structure;
    ReciprocityTable reciprocity;
    /// The stock whose data this profile reads when it is a `derived_from`
    /// alias (`load_profile`); empty for a profile that carries its own data.
    std::string base_stock;

    bool is_positive() const { return type == "positive"; }
    bool is_bw() const { return channel_model == "bw" || channel_model == "monochrome"; }
};

struct ProfileData {
    Vec wavelengths;              // (81)
    Vec log_sensitivity;          // (81, 3)
    Vec adaptation_window_params;     // (4) erf4 or (8) logiflex8, or empty
    Vec adaptation_surface_params;    // (3, 15) or empty
    size_t adaptation_surface_rows = 0, adaptation_surface_cols = 0;
    Vec channel_density;          // (81, 3), carries NaN where unmeasured
    Vec base_density;             // (81)
    Vec midscale_neutral_density; // (81)
    Vec log_exposure;             // (K)
    Vec density_curves;           // (K, 3)
    Vec density_curves_layers;    // (K, 3, 3) = [k][layer][channel]
    size_t n_exposure = 0;
    DensityCurvesModel model;
    // Optional, print profiles only. A measured neutral-axis mapping from the
    // normal print's linear output luminance to the opt-in SDR EDR master.
    EdrToneMap edr_tone_map;
};

struct Profile {
    ProfileInfo info;
    ProfileData data;

    // Derived once at load, because every stage recomputes them otherwise and
    // two of them are `nanmin`/`nanmax` over a 256-point curve:
    //   normalized  = density_curves - nanmin(density_curves, axis=0)
    //   density_max = nanmax(normalized, axis=0)
    Vec normalized_curves;        // (K, 3)
    double density_min[3] = {0, 0, 0};
    double density_max[3] = {0, 0, 0};

    void apply_trix_d76(int minutes);  // on a freshly loaded stock profile
    bool load(const std::string& path, std::string& error);
    bool from_json(const Json& root, std::string& error);
};

// `<resources>/profiles/<stock>.json`, with the stock name validated as a
// path component so a stock string off the wire cannot walk the filesystem.
bool load_profile(const std::string& resources_dir, const std::string& stock,
                  Profile& out, std::string& error,
                  const std::vector<std::string>* extra_roots = nullptr);

}  // namespace spk
