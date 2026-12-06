#include "curves.hpp"

#include <algorithm>
#include <functional>
#include <cmath>

namespace spk {

namespace {
constexpr double kSqrt1_2 = 0.70710678118654752440;
constexpr double kSigmaFloor = 0.05;   // morph_curves.SIGMA_FLOOR

// scipy.stats.norm.cdf is `ndtr`, i.e. `0.5 * erfc(-x / sqrt(2))`.
double norm_cdf(double z) { return 0.5 * std::erfc(-z * kSqrt1_2); }

const double kGumbelLocation = -std::log(std::log(2.0));
const double kGumbelWidth = 0.5 * std::log(2.0) * std::sqrt(2.0 * 3.14159265358979323846);

double gumbel_matched_cdf(double z) {
    return std::exp(-std::exp(-(z / kGumbelWidth + kGumbelLocation)));
}

double layer_cdf(double z, bool positive, double gumbel_mix) {
    const double sz = positive ? -z : z;
    double cdf = norm_cdf(sz);
    if (gumbel_mix > 0.0) cdf = (1.0 - gumbel_mix) * cdf + gumbel_mix * gumbel_matched_cdf(sz);
    return cdf;
}

void evaluate_channel_density(const double* x, size_t nx, const double* centers,
                              const double* amplitudes, const double* sigmas, size_t n_layers,
                              bool positive, const double* gumbel_mix, double* out, size_t stride) {
    for (size_t i = 0; i < nx; ++i) out[i * stride] = 0.0;
    for (size_t l = 0; l < n_layers; ++l) {
        const double mix = gumbel_mix ? gumbel_mix[l] : 0.0;
        for (size_t i = 0; i < nx; ++i) {
            const double z = (x[i] - centers[l]) / sigmas[l];
            out[i * stride] += amplitudes[l] * layer_cdf(z, positive, mix);
        }
    }
}

// Brent's method (Brent 1973), to the reference's `xtol = 1e-10`. Inverse
// quadratic interpolation where it is well behaved, secant where it is not,
// bisection whenever either would step outside the bracket -- which is the
// property that makes it robust and the reason a bare secant loop is not
// substituted for it.
//
// `scipy.optimize.brentq` converges to a root of a continuous function; at
// 1e-10 on this smooth, monotone residual the two implementations agree far
// past the point where the answer depends on which one ran. The path is
// unreachable at the shipped defaults: `developer_exhaustion = 0` returns
// before it.
double brent(double a, double b, double fa, double fb,
             const std::function<double(double)>& f, double xtol) {
    double c = a, fc = fa, d = b - a, e = d;
    for (int iter = 0; iter < 200; ++iter) {
        if (fb * fc > 0.0) { c = a; fc = fa; d = e = b - a; }
        if (std::fabs(fc) < std::fabs(fb)) {
            a = b; b = c; c = a;
            fa = fb; fb = fc; fc = fa;
        }
        const double tol = 2.0 * 2.220446049250313e-16 * std::fabs(b) + 0.5 * xtol;
        const double m = 0.5 * (c - b);
        if (std::fabs(m) <= tol || fb == 0.0) return b;

        if (std::fabs(e) < tol || std::fabs(fa) <= std::fabs(fb)) {
            d = e = m;                       // bisect
        } else {
            const double s = fb / fa;
            double p, q;
            if (a == c) {                     // secant
                p = 2.0 * m * s;
                q = 1.0 - s;
            } else {                          // inverse quadratic
                const double qq = fa / fc, r = fb / fc;
                p = s * (2.0 * m * qq * (qq - r) - (b - a) * (r - 1.0));
                q = (qq - 1.0) * (r - 1.0) * (s - 1.0);
            }
            if (p > 0.0) q = -q; else p = -p;
            if (2.0 * p < std::min(3.0 * m * q - std::fabs(tol * q), std::fabs(e * q))) {
                e = d;
                d = p / q;
            } else {
                d = e = m;                    // the step left the bracket
            }
        }
        a = b;
        fa = fb;
        b += std::fabs(d) > tol ? d : (m > 0.0 ? tol : -tol);
        fb = f(b);
    }
    return b;
}

}  // namespace

void build_interp_tables(const Vec& log_exposure, const double gamma[3],
                         const Vec& curves, InterpTables& out) {
    const size_t k = log_exposure.size();
    out.k = k;
    out.x.assign(k * 3, 0.0);
    out.y = curves;
    for (size_t i = 0; i < k; ++i)
        for (int c = 0; c < 3; ++c) out.x[3 * i + size_t(c)] = log_exposure[i] / gamma[c];
    out.inv.assign((k - 1) * 3, 0.0);
    for (size_t i = 0; i + 1 < k; ++i)
        for (int c = 0; c < 3; ++c) {
            const double dx = out.x[3 * (i + 1) + size_t(c)] - out.x[3 * i + size_t(c)];
            out.inv[3 * i + size_t(c)] = dx != 0.0 ? 1.0 / dx : 0.0;
        }
}

void development_morph(const DevelopmentParams& p, DevelopmentMorph& out) {
    out = DevelopmentMorph{};
    if (!p.active) return;
    // Warm developer is more active, so it reads as a push; 1 degree is about
    // a sixth of a stop (C-41's rule of thumb). Cold is a pull.
    const double push = std::min(3.0, std::max(-3.0, p.push_stops + (p.temperature_c - 20.0) / 6.0));
    // Pulls are gentler than pushes: no measured pull profile exists, so the
    // same calibrated form is used at 35 % of the magnitude.
    const double e = push >= 0.0 ? push : (push * 0.35);
    // Fitted to Portra 800: `D_push = a * D_base(g * logE + s)`, per channel,
    // with a quadratic in the push stops through the measured push 1 and push
    // 2 points (and the identity at 0). Coefficients are the fit's; see
    // `bench/` for the calibration script that produced them.
    static const double kAmpB[3] = {0.2619, 0.1593, 0.0971};
    static const double kAmpC[3] = {-0.0557, -0.0484, 0.0027};
    static const double kScaleB[3] = {0.0052, 0.0143, 0.1728};
    static const double kScaleC[3] = {0.0052, 0.0203, -0.0593};
    static const double kShiftB[3] = {-0.3416, -0.2683, -0.1460};
    static const double kShiftC[3] = {0.0856, 0.0838, 0.0115};
    // ECN-2 push: Kodak publishes less than a third of a stop of speed per
    // push stop for the cinema negatives, and the cyan/magenta (green/blue)
    // layers gain the most contrast while yellow (red) gains the least.  The
    // C-41 fit above does the opposite on 50D (red +0.88 stop at push+1, green
    // +7 % contrast, push+3 non-monotonic), so the cinema stocks take this
    // separate linear family.  It is constrained by the published response
    // and fitted to 50D's print response (push+1 measures +0.29 stop, with
    // green/blue contrast ahead of red); it is not a measured ECN-2 push
    // curve (none is public), and the other VISION3 stocks share it until
    // per-stock push data exists.  The form is linear so push stays monotonic
    // over the whole -3..+3 wire range.
    static const double kEcn2Amp[3] = {0.06, 0.13, 0.11};
    static const double kEcn2Scale[3] = {0.002, 0.005, 0.004};
    // Calibrated so ECN-2 push+1 lands ~+0.29 stop (< 1/3 stop published) with
    // exact morphed DIR coupler inversion while preserving green/blue contrast lead.
    static const double kEcn2Shift[3] = {-0.167, -0.049, -0.101};
    out.active = true;
    out.effective_push_stops = push;
    if (p.process == 2) {
        // B&W silver negative (anchored to Kodak F-4017 Tri-X D-76 6..12 min):
        // neutral across R/G/B, higher Dmax/contrast + slight speed gain & base+fog
        // growth on push, lower contrast & Dmax on pull.
        const double x = push >= 0.0 ? push : (push * 0.5);
        const double amp = std::min(2.0, std::max(0.5, 1.0 + 0.28 * x));
        const double sc = std::min(1.4, std::max(0.7, 1.0 + 0.05 * x));
        const double sh = std::min(0.9, std::max(-0.3, 0.09 * x));
        const double fog = push > 0.0 ? std::min(0.15, 0.035 * push) : 0.0;
        for (int c = 0; c < 3; ++c) {
            out.amplitude[c] = amp;
            out.exposure_scale[c] = sc;
            out.shift[c] = sh;
            out.base_fog_delta[c] = fog;
        }
    } else if (p.process == 3) {
        // E-6 colour reversal (anchored to Kodak E-6 / Ektachrome E100 push/pull):
        // extended 1st dev lowers reversal density (shifts curve right -> brighter
        // transparency, ~+0.8 stop speed gain per push stop), slightly steeper slope
        // and slightly reduced Dmax; pull darkens and lowers contrast. Neutral across R/G/B.
        const double x = push >= 0.0 ? push : (push * 0.6);
        const double amp = std::min(1.25, std::max(0.75, 1.0 - 0.06 * x));
        const double sc = std::min(1.35, std::max(0.75, 1.0 + 0.05 * x));
        const double sh = std::min(0.75, std::max(-0.75, 0.24 * x));
        for (int c = 0; c < 3; ++c) {
            out.amplitude[c] = amp;
            out.exposure_scale[c] = sc;
            out.shift[c] = sh;
            out.base_fog_delta[c] = 0.0;
        }
    } else {
        const bool ecn2 = p.process == 1;
        const double fog = push > 0.0 ? std::min(0.10, (ecn2 ? 0.010 : 0.012) * push) : 0.0;
        for (int c = 0; c < 3; ++c) {
            const double x = e;
            if (ecn2) {
                out.amplitude[c] = std::min(2.0, std::max(0.5, 1.0 + kEcn2Amp[c] * x));
                out.exposure_scale[c] = std::min(1.4, std::max(0.7, 1.0 + kEcn2Scale[c] * x));
                out.shift[c] = std::min(0.3, std::max(-0.9, kEcn2Shift[c] * x));
            } else {
                out.amplitude[c] = std::min(2.0, std::max(0.5, 1.0 + kAmpB[c] * x + kAmpC[c] * x * x));
                out.exposure_scale[c] =
                    std::min(1.4, std::max(0.7, 1.0 + kScaleB[c] * x + kScaleC[c] * x * x));
                out.shift[c] = std::min(0.3, std::max(-0.9, kShiftB[c] * x + kShiftC[c] * x * x));
            }
            out.base_fog_delta[c] = fog;
        }
    }
    // Push processing coarsens the grain (more development of the same
    // particles); a pull smooths it. **One coupling, and temperature is
    // already inside `push`** (`push_stops + (T - 20)/6` above, C-41's
    // "1 °C ≈ 1/6 stop"): the old second term `+ 0.03 (T - 20)` was the same
    // 1/6-stop rule again through the 0.18/stop coefficient, so a warm
    // developer counted twice (the audit's C-11: push 0.5 at 20 °C and
    // push 0 at 23 °C are one development, and grain read 1.090 against
    // 1.180). Measured on developed density at matched net density
    // (`bench/realism_push_compare.py`, VISION3 50D, 48 um aperture), the
    // curve morph moves sigma-D by under 5%: it changes where a pixel lands,
    // not how coarse that density is. Do not grow this coefficient without
    // re-measuring the fixed-density response.
    const double grain = 1.0 + 0.18 * push;
    out.grain_scale = std::min(2.0, std::max(0.5, grain));
}

void build_interp_tables_development(const Vec& log_exposure, const double gamma[3],
                                     const Vec& curves, const DevelopmentMorph& morph,
                                     InterpTables& out) {
    if (!morph.active) {
        build_interp_tables(log_exposure, gamma, curves, out);
        return;
    }
    const size_t k = log_exposure.size();
    out.k = k;
    out.x.assign(k * 3, 0.0);
    out.y = curves;
    for (size_t i = 0; i < k; ++i)
        for (int c = 0; c < 3; ++c) {
            const double scale = morph.exposure_scale[c] * gamma[c];
            out.x[3 * i + size_t(c)] = (log_exposure[i] - morph.shift[c]) / scale;
            out.y[3 * i + size_t(c)] = morph.amplitude[c] * curves[3 * i + size_t(c)];
        }
    out.inv.assign((k - 1) * 3, 0.0);
    for (size_t i = 0; i + 1 < k; ++i)
        for (int c = 0; c < 3; ++c) {
            const double dx = out.x[3 * (i + 1) + size_t(c)] - out.x[3 * i + size_t(c)];
            out.inv[3 * i + size_t(c)] = dx != 0.0 ? 1.0 / dx : 0.0;
        }
}

void dir_couplers_matrix_unit(const DirCouplersParams& p, double out[9]) {
    for (int i = 0; i < 9; ++i) out[i] = 0.0;
    for (int i = 0; i < 3; ++i) out[3 * i + i] = p.gamma_samelayer_rgb[i] * p.inhibition_samelayer;
    double inter[9] = {0, 0, 0, 0, 0, 0, 0, 0, 0};
    inter[0 * 3 + 1] = p.gamma_interlayer_r_to_gb[0];
    inter[0 * 3 + 2] = p.gamma_interlayer_r_to_gb[1];
    inter[1 * 3 + 0] = p.gamma_interlayer_g_to_rb[0];
    inter[1 * 3 + 2] = p.gamma_interlayer_g_to_rb[1];
    inter[2 * 3 + 0] = p.gamma_interlayer_b_to_rg[0];
    inter[2 * 3 + 1] = p.gamma_interlayer_b_to_rg[1];
    for (int i = 0; i < 9; ++i) out[i] += inter[i] * p.inhibition_interlayer;
}

void dir_couplers_matrix(const DirCouplersParams& p, double out[9]) {
    dir_couplers_matrix_unit(p, out);
    const double amount = std::clamp(p.amount, 0.0, kMaxDirCouplersAmount);
    for (int i = 0; i < 9; ++i) out[i] *= amount;
}

void dir_couplers_matrices_split(const DirCouplersParams& p, double out_same[9],
                                 double out_inter[9]) {
    double total[9];
    dir_couplers_matrix(p, total);
    for (int r = 0; r < 3; ++r) {
        for (int c = 0; c < 3; ++c) {
            const size_t idx = size_t(r * 3 + c);
            if (r == c) {
                out_same[idx] = total[idx];
                out_inter[idx] = 0.0;
            } else {
                out_same[idx] = 0.0;
                out_inter[idx] = total[idx];
            }
        }
    }
}

void compute_dir_langmuir_params(const Vec& curves, const DirCouplersParams& p,
                                 bool positive, DirLangmuirParams& out) {
    out = DirLangmuirParams{};
    const size_t k = curves.size() / 3;
    if (k == 0) return;
    double d_max[3], d_ref[3];
    for (int c = 0; c < 3; ++c) {
        d_max[c] = std::max(0.0, nanmax(curves.data() + c, k, 3));
        d_ref[c] = 0.5 * d_max[c];
    }
    if (!positive) {
        for (int c = 0; c < 3; ++c) {
            out.donor_d_ref[c] = d_ref[c];
            if (p.langmuir_donor_k_rgb[c] > 0.0 && std::isfinite(p.langmuir_donor_k_rgb[c])) {
                out.donor_k[c] = p.langmuir_donor_k_rgb[c] * d_max[c];
                if (out.donor_k[c] > 0.0) out.donor_active = true;
            }
        }
    } else {
        double m_unit[9];
        dir_couplers_matrix_unit(p, m_unit);
        for (int m = 0; m < 3; ++m) {
            double cref = 0.0;
            for (int kk = 0; kk < 3; ++kk) cref += d_ref[kk] * m_unit[3 * kk + m];
            out.receiver_c_ref[m] = cref;
            const double cmax = 2.0 * cref;
            if (p.langmuir_receiver_k_rgb[m] > 0.0 && std::isfinite(p.langmuir_receiver_k_rgb[m])) {
                out.receiver_kr[m] = p.langmuir_receiver_k_rgb[m] * cmax;
                if (out.receiver_kr[m] > 0.0) out.receiver_active = true;
            }
        }
    }
}

double dir_couplers_monotone_scale(const Vec& curves, const Vec& log_exposure,
                                   const double matrix[9], bool positive,
                                   const DirLangmuirParams* langmuir,
                                   double min_slope) {
    const size_t k = log_exposure.size();
    if (k < 2 || curves.size() < k * 3) return 1.0;

    Vec silver(k * 3, 0.0);
    double dmax[3];
    for (int c = 0; c < 3; ++c) dmax[c] = nanmax(curves.data() + c, k, 3);
    for (size_t i = 0; i < k; ++i)
        for (int c = 0; c < 3; ++c) {
            double s = positive ? dmax[c] - curves[3 * i + size_t(c)]
                                : curves[3 * i + size_t(c)];
            if (langmuir && langmuir->donor_active && langmuir->donor_k[c] > 0.0) {
                const double kd = langmuir->donor_k[c];
                s = s * (kd + langmuir->donor_d_ref[c]) / std::max(kd + s, 1e-6);
            }
            silver[3 * i + size_t(c)] = s;
        }

    Vec raw_corr(k * 3, 0.0);
    for (size_t i = 0; i < k; ++i)
        for (int m = 0; m < 3; ++m) {
            double amount = 0.0;
            for (int kk = 0; kk < 3; ++kk) amount += silver[3 * i + size_t(kk)] * matrix[3 * kk + m];
            raw_corr[3 * i + size_t(m)] = amount;
        }

    auto is_monotone = [&](double scale) {
        for (size_t i = 0; i + 1 < k; ++i) {
            const double dx = log_exposure[i + 1] - log_exposure[i];
            if (!(dx > 0.0)) continue;
            for (int m = 0; m < 3; ++m) {
                double c0 = scale * raw_corr[3 * i + size_t(m)];
                double c1 = scale * raw_corr[3 * (i + 1) + size_t(m)];
                if (!std::isfinite(c0) || !std::isfinite(c1)) continue;
                if (langmuir && langmuir->receiver_active && langmuir->receiver_kr[m] > 0.0) {
                    const double kr = langmuir->receiver_kr[m];
                    const double cr = langmuir->receiver_c_ref[m];
                    c0 = c0 * (kr + cr) / std::max(kr + c0, 1e-6);
                    c1 = c1 * (kr + cr) / std::max(kr + c1, 1e-6);
                }
                if ((dx - (c1 - c0)) < min_slope * dx) return false;
            }
        }
        return true;
    };

    if (is_monotone(1.0)) return 1.0;
    double lo = 0.0, hi = 1.0;
    for (int iter = 0; iter < 24; ++iter) {
        const double mid = 0.5 * (lo + hi);
        if (is_monotone(mid)) lo = mid; else hi = mid;
    }
    return lo;
}

void density_curves_before_dir_couplers(const Vec& curves, const Vec& log_exposure,
                                        const double matrix[9], bool positive, Vec& out,
                                        const DirLangmuirParams* langmuir) {
    const size_t k = log_exposure.size();
    // Positive film: interimage effects act in the silver development stage,
    // and silver density is taken as d_max - d.
    Vec silver(k * 3, 0.0);
    double dmax[3];
    for (int c = 0; c < 3; ++c) dmax[c] = nanmax(curves.data() + c, k, 3);
    for (size_t i = 0; i < k; ++i)
        for (int c = 0; c < 3; ++c) {
            double s = positive ? dmax[c] - curves[3 * i + size_t(c)]
                                : curves[3 * i + size_t(c)];
            if (langmuir && langmuir->donor_active && langmuir->donor_k[c] > 0.0) {
                const double kd = langmuir->donor_k[c];
                s = s * (kd + langmuir->donor_d_ref[c]) / std::max(kd + s, 1e-6);
            }
            silver[3 * i + size_t(c)] = s;
        }

    // log_exposure_0[:, m] = log_exposure - receiver(sum_k donor[:, k] * matrix[k, m])
    Vec le0(k * 3, 0.0);
    for (size_t i = 0; i < k; ++i)
        for (int m = 0; m < 3; ++m) {
            double amount = 0.0;
            for (int kk = 0; kk < 3; ++kk) amount += silver[3 * i + size_t(kk)] * matrix[3 * kk + m];
            if (langmuir && langmuir->receiver_active && langmuir->receiver_kr[m] > 0.0) {
                const double kr = langmuir->receiver_kr[m];
                amount = amount * (kr + langmuir->receiver_c_ref[m]) / std::max(kr + amount, 1e-6);
            }
            le0[3 * i + size_t(m)] = log_exposure[i] - amount;
        }

    out.assign(k * 3, 0.0);
    Vec xs(k), ys(k);
    for (int c = 0; c < 3; ++c) {
        // `np.interp` needs an increasing x. For a positive profile the
        // reference negates both the curve and the result to keep it so, which
        // is not the same as interpolating the un-negated pair.
        for (size_t i = 0; i < k; ++i) {
            xs[i] = le0[3 * i + size_t(c)];
            ys[i] = positive ? -curves[3 * i + size_t(c)] : curves[3 * i + size_t(c)];
        }
        for (size_t i = 0; i < k; ++i) {
            const double v = interp(log_exposure[i], xs.data(), ys.data(), k);
            out[3 * i + size_t(c)] = positive ? -v : v;
        }
    }
}

bool print_curves_morph(const Vec& log_exposure, const DensityCurvesModel& model,
                        const PrintCurvesMorphParams& morph, bool positive,
                        Vec& out, std::string& error) {
    const size_t nx = log_exposure.size();
    const size_t nc = model.n_channels, nl = model.n_layers;
    if (nc == 0 || nl == 0) { error = "the print profile carries no fitted density_curves_model"; return false; }
    out.assign(nx * nc, 0.0);

    if (!morph.active) {
        for (size_t c = 0; c < nc; ++c)
            evaluate_channel_density(log_exposure.data(), nx, &model.centers[c * nl],
                                     &model.amplitudes[c * nl], &model.sigmas[c * nl], nl,
                                     positive, nullptr, out.data() + c, nc);
        return true;
    }

    const double gammas[6] = {morph.gamma_factor, morph.gamma_factor_fast, morph.gamma_factor_slow,
                              morph.gamma_factor_red, morph.gamma_factor_green, morph.gamma_factor_blue};
    for (double g : gammas)
        if (!(g > 0.0)) { error = "every print-curve gamma factor must be strictly positive"; return false; }
    if (!(morph.developer_exhaustion >= 0.0 && morph.developer_exhaustion <= 1.0)) {
        error = "developer_exhaustion must be in [0, 1]";
        return false;
    }

    for (size_t c = 0; c < nc; ++c) {
        std::vector<double> centers(&model.centers[c * nl], &model.centers[c * nl] + nl);
        std::vector<double> amplitudes(&model.amplitudes[c * nl], &model.amplitudes[c * nl] + nl);
        std::vector<double> sigmas(&model.sigmas[c * nl], &model.sigmas[c * nl] + nl);

        // Layers are mapped by grain *speed* -- the sensitivity threshold,
        // i.e. ascending centre -- not by position on the D-logE curve.
        std::vector<size_t> order(nl);
        for (size_t i = 0; i < nl; ++i) order[i] = i;
        std::sort(order.begin(), order.end(),
                  [&](size_t a, size_t b) { return centers[a] < centers[b]; });
        const size_t i_fast = order.front(), i_mid = order[nl / 2], i_slow = order.back();

        const double channel_gamma = c == 0 ? morph.gamma_factor_red
                                   : c == 1 ? morph.gamma_factor_green
                                            : morph.gamma_factor_blue;
        const double g_fast = morph.gamma_factor * channel_gamma * morph.gamma_factor_fast;
        const double g_mid = morph.gamma_factor * channel_gamma * morph.gamma_factor_slow;
        const double g_slow = g_mid;

        auto scale = [&](size_t idx, double g) {
            sigmas[idx] = std::max(sigmas[idx] / g, kSigmaFloor);
            centers[idx] = centers[idx] / g;
        };
        scale(i_fast, g_fast);
        scale(i_mid, g_mid);
        scale(i_slow, g_slow);

        std::vector<double> mix(nl, morph.developer_exhaustion);
        double offset = 0.0;
        if (morph.developer_exhaustion != 0.0) {
            // A common horizontal offset per channel, so developer exhaustion
            // does not move midgray: solve for the shift that restores D(0).
            const double zero = 0.0;
            double target = 0.0;
            std::vector<double> none(nl, 0.0);
            evaluate_channel_density(&zero, 1, centers.data(), amplitudes.data(), sigmas.data(),
                                     nl, positive, none.data(), &target, 1);
            auto residual = [&](double shift) {
                std::vector<double> shifted(nl);
                for (size_t i = 0; i < nl; ++i) shifted[i] = centers[i] + shift;
                double d0 = 0.0;
                evaluate_channel_density(&zero, 1, shifted.data(), amplitudes.data(), sigmas.data(),
                                         nl, positive, mix.data(), &d0, 1);
                return d0 - target;
            };
            const double r0 = residual(0.0);
            if (std::fabs(r0) > 1e-12) {
                double lo = -0.25, hi = 0.25;
                for (int i = 0; i < 12; ++i) {
                    const double r_lo = residual(lo), r_hi = residual(hi);
                    if (r_lo == 0.0) { offset = lo; break; }
                    if (r_hi == 0.0) { offset = hi; break; }
                    if (r_lo * r_hi < 0.0) { offset = brent(lo, hi, r_lo, r_hi, residual, 1e-10); break; }
                    lo *= 2.0;
                    hi *= 2.0;
                }
            }
        }
        for (size_t i = 0; i < nl; ++i) centers[i] += offset;

        evaluate_channel_density(log_exposure.data(), nx, centers.data(), amplitudes.data(),
                                 sigmas.data(), nl, positive, mix.data(), out.data() + c, nc);
    }
    return true;
}

}  // namespace spk
