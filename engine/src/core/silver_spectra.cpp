#include "silver_spectra.hpp"

#include <algorithm>
#include <cmath>

#include "spectral.hpp"

namespace spk {

bool is_known_bw_silver_tone(const std::string& tone) {
    return tone == "neutral" || tone == "warm_chlorobromide" ||
           tone == "cool_chloride" || tone == "selenium_split";
}

void apply_bw_silver_tone(const std::string& tone, const Vec& illuminant, const Vec& cmfs,
                          Vec& channel_density, Vec& base_density) {
    if (tone.empty() || tone == "neutral") return;
    if (!is_known_bw_silver_tone(tone)) return;
    if (channel_density.size() < kNumWavelengths * 3 || base_density.size() < kNumWavelengths) return;

    auto gauss = [](double nm, double center, double sigma) {
        const double d = (nm - center) / sigma;
        return std::exp(-0.5 * d * d);
    };

    // Estimated smooth silver absorption weight curves on 380..780 nm (5 nm step).
    // Luminance-weighted normalisation below guarantees 18% neutral Y is preserved.
    double raw_w[kNumWavelengths];
    double base_delta[kNumWavelengths];
    double y_num = 0.0;
    double y_den = 0.0;
    for (size_t l = 0; l < kNumWavelengths; ++l) {
        const double nm = 380.0 + 5.0 * double(l);
        double w = 1.0;
        double db = 0.0;
        if (tone == "warm_chlorobromide") {
            // Chlorobromide warm-black silver (`estimated`): higher 420-480 nm extinction,
            // slightly lower 620-700 nm extinction, plus gentle cream fiber base warmth.
            w = 1.0 + 0.16 * gauss(nm, 440.0, 62.0) - 0.09 * gauss(nm, 650.0, 75.0);
            db = 0.012 * gauss(nm, 430.0, 55.0);
        } else if (tone == "cool_chloride") {
            // Benzotriazole-restrained cold chloride silver (`estimated`): stronger red
            // extinction -> clean blue-black image tone + subtle OBA cool base.
            w = 1.0 - 0.11 * gauss(nm, 445.0, 60.0) + 0.14 * gauss(nm, 620.0, 75.0);
            db = 0.007 * gauss(nm, 615.0, 68.0);
        } else if (tone == "selenium_split") {
            // Silver selenide archival toning (`estimated`): boosted mid-green extinction
            // creating characteristic cool eggplant / violet-black shadow cast.
            w = 1.0 + 0.12 * gauss(nm, 555.0, 60.0) - 0.07 * gauss(nm, 450.0, 50.0)
                    - 0.06 * gauss(nm, 670.0, 55.0);
            db = 0.005 * gauss(nm, 560.0, 60.0);
        }
        w = std::clamp(w, 0.72, 1.35);
        raw_w[l] = w;
        base_delta[l] = db;

        if (l < illuminant.size() && (3 * l + 1) < cmfs.size()) {
            const double yw = illuminant[l] * cmfs[3 * l + 1];
            if (std::isfinite(yw) && yw > 0.0) {
                y_num += w * yw;
                y_den += yw;
            }
        }
    }

    const double scale = (y_den > 0.0 && y_num > 0.0) ? (y_den / y_num) : 1.0;
    for (size_t l = 0; l < kNumWavelengths; ++l) {
        const double w = raw_w[l] * scale;
        for (int c = 0; c < 3; ++c) {
            double& d = channel_density[3 * l + size_t(c)];
            if (std::isfinite(d)) d *= w;
        }
        if (std::isfinite(base_density[l])) base_density[l] += base_delta[l];
    }
}

}  // namespace spk
