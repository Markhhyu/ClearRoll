// bake_minilab_lut.cpp -- Reproducible 65^3 Minilab LUT Baker.
//
// Generates qualified binary 65^3 `.lut3d` tables (28-byte header + 65^3 * 3 float32
// paper CMY densities = 3,295,528 bytes) mapping `di_constants(..., log_positive_only=true)`
// recovered log-positive values straight to paper CMY densities that preserve neutral
// balance to 1e-5 while matching `negative_hue` Oklab hues inside the paper's gamut.
//
// Usage:
//   spk_bake_minilab --resources <dir> --film <stock> --paper <stock> --out <file.lut3d>
//   spk_bake_minilab --resources <dir> --all-phase3
#include <algorithm>
#include <array>
#include <bit>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <string>
#include <thread>
#include <vector>

#include "blob.hpp"
#include "colour.hpp"
#include "curves.hpp"
#include "digital_intermediate.hpp"
#include "hanatos.hpp"
#include "negative_hue.hpp"
#include "numeric.hpp"
#include "params.hpp"
#include "printing.hpp"
#include "profile.hpp"
#include "spectral.hpp"

namespace {

constexpr uint32_t kSide = 65;
constexpr double kPi = 3.14159265358979323846;
constexpr double kLn10 = 2.30258509299404568402;

uint64_t fnv1a64(const void* data, size_t n) {
    const auto* b = static_cast<const unsigned char*>(data);
    uint64_t h = 14695981039346656037ULL;
    for (size_t i = 0; i < n; ++i) h = (h ^ b[i]) * 1099511628211ULL;
    return h;
}

std::string hex64(uint64_t v) {
    char buf[17];
    std::snprintf(buf, sizeof(buf), "%016llx", static_cast<unsigned long long>(v));
    return buf;
}

uint16_t float_to_half(float f) {
    const uint32_t x = std::bit_cast<uint32_t>(f);
    const uint32_t sign = (x >> 16) & 0x8000u;
    const uint32_t abs_x = x & 0x7FFFFFFFu;
    if (abs_x >= 0x7F800000u) {
        if (abs_x == 0x7F800000u) return uint16_t(sign | 0x7C00u);
        return uint16_t(sign | 0x7E00u | ((x & 0x003FFFFFu) >> 13));
    }
    if (abs_x >= 0x477FF000u) return uint16_t(sign | 0x7BFFu);
    if (abs_x < 0x38800000u) {
        const uint32_t shift = 126u - (abs_x >> 23);
        if (shift > 24u) return uint16_t(sign);
        const uint32_t mant = (abs_x & 0x007FFFFFu) | 0x00800000u;
        const uint32_t half_sub = mant >> shift;
        const uint32_t rem = mant & ((1u << shift) - 1u);
        const uint32_t mid = 1u << (shift - 1u);
        const uint32_t round_up = (rem > mid || (rem == mid && (half_sub & 1u))) ? 1u : 0u;
        return uint16_t(sign | (half_sub + round_up));
    }
    const uint32_t exp = ((abs_x >> 23) - 112u) << 10;
    const uint32_t mant = (abs_x & 0x007FFFFFu) >> 13;
    const uint32_t rem = abs_x & 0x1FFFu;
    const uint32_t biased = exp | mant;
    const uint32_t round_up = (rem > 0x1000u || (rem == 0x1000u && (biased & 1u))) ? 1u : 0u;
    return uint16_t(sign | (biased + round_up));
}

// Invert monotonic `di.curve` per channel (supports descending Y from di_constants): log_positive -> log10(T).
double invert_di_curve_x(const spk::InterpTables& curve, int ch, double y_target) {
    const size_t k = curve.k;
    auto X = [&](size_t i) { return curve.x[3 * i + size_t(ch)]; };
    auto Y = [&](size_t i) { return curve.y[3 * i + size_t(ch)]; };
    if (Y(0) > Y(k - 1)) {
        if (y_target >= Y(0)) return X(0);
        if (y_target <= Y(k - 1)) return X(k - 1);
        size_t lo = 0, hi = k - 1;
        while (hi - lo > 1) {
            const size_t mid = (lo + hi) >> 1;
            if (Y(mid) >= y_target) lo = mid;
            else hi = mid;
        }
        const double dy = Y(lo + 1) - Y(lo);
        const double t = (std::fabs(dy) > 1e-12) ? ((y_target - Y(lo)) / dy) : 0.0;
        return X(lo) + t * (X(lo + 1) - X(lo));
    }
    if (y_target <= Y(0)) return X(0);
    if (y_target >= Y(k - 1)) return X(k - 1);
    size_t lo = 0, hi = k - 1;
    while (hi - lo > 1) {
        const size_t mid = (lo + hi) >> 1;
        if (Y(mid) <= y_target) lo = mid;
        else hi = mid;
    }
    const double dy = Y(lo + 1) - Y(lo);
    const double t = (std::fabs(dy) > 1e-12) ? ((y_target - Y(lo)) / dy) : 0.0;
    return X(lo) + t * (X(lo + 1) - X(lo));
}

bool solve_3x3(const double J[3][3], const double r[3], double dx[3], double damping = 1e-4) {
    double A[3][3];
    double b[3];
    // (J^T J + damping I) dx = J^T r
    for (int i = 0; i < 3; ++i) {
        b[i] = 0.0;
        for (int k = 0; k < 3; ++k) b[i] += J[k][i] * r[k];
        for (int j = 0; j < 3; ++j) {
            double s = (i == j) ? damping : 0.0;
            for (int k = 0; k < 3; ++k) s += J[k][i] * J[k][j];
            A[i][j] = s;
        }
    }
    const spk::Mat3 m = spk::Mat3::from_row_major(&A[0][0]);
    const double det =
        m.m[0][0] * (m.m[1][1] * m.m[2][2] - m.m[1][2] * m.m[2][1]) -
        m.m[0][1] * (m.m[1][0] * m.m[2][2] - m.m[1][2] * m.m[2][0]) +
        m.m[0][2] * (m.m[1][0] * m.m[2][1] - m.m[1][1] * m.m[2][0]);
    if (!std::isfinite(det) || std::fabs(det) < 1e-18) return false;
    const spk::Mat3 inv = m.inverse();
    inv.apply(b, dx);
    return true;
}

// Host mirror of `spk_negative_hue.comp` per-pixel arithmetic.
void oklab_from_xyz(const double xyz[3], double lab[3]) {
    double l = 0.8189330101 * xyz[0] + 0.3618667424 * xyz[1] - 0.1288597137 * xyz[2];
    double m = 0.0329845436 * xyz[0] + 0.9293118715 * xyz[1] + 0.0361456387 * xyz[2];
    double s = 0.0482003018 * xyz[0] + 0.2643662691 * xyz[1] + 0.6338517070 * xyz[2];
    l = std::cbrt(std::max(l, 0.0));
    m = std::cbrt(std::max(m, 0.0));
    s = std::cbrt(std::max(s, 0.0));
    lab[0] = 0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s;
    lab[1] = 1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s;
    lab[2] = 0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s;
}

void xyz_from_oklab(const double lab[3], double xyz[3]) {
    double l = lab[0] + 0.3963377774 * lab[1] + 0.2158037573 * lab[2];
    double m = lab[0] - 0.1055613458 * lab[1] - 0.0638541728 * lab[2];
    double s = lab[0] - 0.0894841775 * lab[1] - 1.2914855480 * lab[2];
    l = l * l * l;
    m = m * m * m;
    s = s * s * s;
    xyz[0] = 1.2270138511 * l - 0.5577999807 * m + 0.2812561490 * s;
    xyz[1] = -0.0405801784 * l + 1.1122568696 * m - 0.0716766787 * s;
    xyz[2] = -0.0763812845 * l - 0.4214819784 * m + 1.5861632204 * s;
}

void negative_hue_pixel_host(const spk::NegativeHue& nh, const double neg[3],
                             const double optical[3], double out_xyz[3]) {
    auto read_layer = [&](int c, double v, double& le, double& u) {
        const uint32_t N = spk::kNegativeHueLayerSamples;
        const double f = std::clamp((v - nh.layer_lo[c]) * nh.layer_scale[c], 0.0, double(N - 1));
        const uint32_t j = std::min(uint32_t(f), N - 2);
        const double t = f - double(j);
        const size_t a = (size_t(j) * 3 + size_t(c)) * 2;
        const size_t b = a + 6;
        le = nh.layers[a] + t * (nh.layers[b] - nh.layers[a]);
        u = nh.layers[a + 1] + t * (nh.layers[b + 1] - nh.layers[a + 1]);
    };
    auto mul3 = [](const double m[9], const double v[3], double dst[3]) {
        for (int r = 0; r < 3; ++r)
            dst[r] = m[3 * r] * v[0] + m[3 * r + 1] * v[1] + m[3 * r + 2] * v[2];
    };

    double le[3], u_val[3], e[3];
    for (int c = 0; c < 3; ++c) {
        read_layer(c, neg[c], le[c], u_val[c]);
        e[c] = std::pow(10.0, le[c]) / nh.neutral[c];
    }
    const double esum = e[0] + e[1] + e[2];
    if (!(esum > 0.0)) { std::copy(optical, optical + 3, out_xyz); return; }

    double x65[3], lab_o[3];
    mul3(nh.scan_to_d65, optical, x65);
    oklab_from_xyz(x65, lab_o);

    const uint32_t S = spk::kNegativeHueMapSide;
    const double fx = std::clamp(e[0] / esum, 0.0, 1.0) * double(S - 1);
    const double fy = std::clamp(e[1] / esum, 0.0, 1.0) * double(S - 1);
    const uint32_t mx = std::min(uint32_t(fx), S - 2), my = std::min(uint32_t(fy), S - 2);
    const double tx = fx - double(mx), ty = fy - double(my);
    const size_t m00 = (size_t(mx) * S + my) * 2, m10 = (size_t(mx + 1) * S + my) * 2;
    const double qa0 = nh.map[m00] + (nh.map[m00 + 2] - nh.map[m00]) * ty;
    const double qa1 = nh.map[m00 + 1] + (nh.map[m00 + 3] - nh.map[m00 + 1]) * ty;
    const double qb0 = nh.map[m10] + (nh.map[m10 + 2] - nh.map[m10]) * ty;
    const double qb1 = nh.map[m10 + 1] + (nh.map[m10 + 3] - nh.map[m10 + 1]) * ty;
    const double lr0 = qa0 + (qb0 - qa0) * tx;
    const double lr1 = qa1 + (qb1 - qa1) * tx;

    const double c_o = std::hypot(lab_o[1], lab_o[2]);
    const double c_r = std::hypot(lr0, lr1);
    if (!(c_o > 1e-7) || !(c_r > 1e-9)) { std::copy(optical, optical + 3, out_xyz); return; }

    const double c_at_print = c_r * lab_o[0] / spk::kNegativeHueLightness;
    const double t = std::clamp((c_at_print - spk::kNegativeHueChromaLo) /
                                (spk::kNegativeHueChromaHi - spk::kNegativeHueChromaLo), 0.0, 1.0);
    const double ubar = (e[0] * u_val[0] + e[1] * u_val[1] + e[2] * u_val[2]) / esum;
    const double ku = spk::kNegativeHueUnreliability * ubar;
    const double w = (t * t * (3.0 - 2.0 * t) / (1.0 + ku * ku) - spk::kNegativeHueWeightFloor) /
                     (1.0 - spk::kNegativeHueWeightFloor);
    if (!(w > 0.0)) { std::copy(optical, optical + 3, out_xyz); return; }

    const double od0 = lab_o[1] / c_o, od1 = lab_o[2] / c_o;
    const double vd0 = od0 + w * (lr0 / c_r - od0), vd1 = od1 + w * (lr1 / c_r - od1);
    const double vlen = std::hypot(vd0, vd1);
    if (!(vlen > 1e-6)) { std::copy(optical, optical + 3, out_xyz); return; }
    double a = c_o * vd0 / vlen;
    double b = c_o * vd1 / vlen;

    const uint32_t nl = spk::kNegativeHueGamutLevels, nhues = spk::kNegativeHueGamutHues;
    const double fl = std::clamp((lab_o[0] - nh.gamut_l_lo) * double(nl - 1) /
                                 std::max(nh.gamut_l_hi - nh.gamut_l_lo, 1e-6), 0.0, double(nl - 1));
    const uint32_t l0 = std::min(uint32_t(fl), nl - 2);
    const double tl = fl - double(l0);
    double fh = std::atan2(b, a) * (double(nhues) / (2.0 * kPi));
    fh -= std::floor(fh / double(nhues)) * double(nhues);
    const uint32_t h0 = uint32_t(fh) % nhues;
    const uint32_t h1 = (h0 + 1u) % nhues;
    const double th = fh - std::floor(fh);
    const double g00 = nh.gamut[size_t(l0) * nhues + h0];
    const double g01 = nh.gamut[size_t(l0) * nhues + h1];
    const double g10 = nh.gamut[size_t(l0 + 1u) * nhues + h0];
    const double g11 = nh.gamut[size_t(l0 + 1u) * nhues + h1];
    const double ga = g00 + (g01 - g00) * th;
    const double gb = g10 + (g11 - g10) * th;
    const double cmax = std::max(ga + (gb - ga) * tl, 1e-4);
    const double un = c_o / cmax;
    const double knee = spk::kNegativeHueGamutKnee;
    if (un > knee) {
        const double x = (un - knee) / (1.0 - knee);
        const double kn = knee + (1.0 - knee) * x / std::sqrt(1.0 + x * x);
        const double scale = 1.0 - w * (1.0 - kn / un);
        a *= scale;
        b *= scale;
    }
    const double lab_out[3] = {lab_o[0], a, b};
    double d65_out[3];
    xyz_from_oklab(lab_out, d65_out);
    mul3(nh.d65_to_scan, d65_out, out_xyz);
    for (int c = 0; c < 3; ++c) out_xyz[c] = std::max(out_xyz[c], 1e-10);
}

bool bake_pair(const std::string& res_dir, const std::string& film_stock,
               const std::string& paper_stock, const std::string& out_path,
               bool use_float16 = false) {
    spk::Colour colour;
    spk::Blob blob;
    std::string err;
    if (!blob.open(res_dir + "/spektrafilm_constants.bin", err) || !colour.init(blob, err)) {
        std::fprintf(stderr, "init error: %s\n", err.c_str());
        return false;
    }

    // Load neutral print filters from resources / overlay.
    spk::Json neutral_filters = spk::Json::object();
    {
        std::ifstream nf_in(res_dir + "/neutral_print_filters.json");
        if (nf_in) {
            std::string txt((std::istreambuf_iterator<char>(nf_in)), {});
            spk::Json::parse(txt, neutral_filters, err);
        }
    }

    spk::Params params;
    const std::string overlay_profiles = res_dir + "/../resources_product/profiles";
    std::vector<std::string> roots;
    roots.push_back(overlay_profiles);
    if (!spk::init_params(res_dir, film_stock, paper_stock, neutral_filters, params, err, &roots)) {
        std::fprintf(stderr, "init_params(%s, %s) failed: %s\n",
                     film_stock.c_str(), paper_stock.c_str(), err.c_str());
        return false;
    }
    params.io.output_color_space = "ProPhoto RGB";

    // Build tc_lut + tc_b_matrix
    spk::Vec film_sens, tc_lut;
    size_t tc_side = 0;
    spk::Mat3 tc_b;
    if (!spk::film_sensitivity(colour, blob, params.film, params.camera, film_sens, err) ||
        !spk::build_tc_lut(colour, blob, params.film, params.settings, params.io.input_gamut_compress,
                           film_sens, tc_lut, tc_side, err, params.film_render.fuji_fourth_layer) ||
        !spk::tc_b_matrix(colour, blob, params.io.input_color_space,
                          params.film.info.reference_illuminant, tc_b, err)) {
        std::fprintf(stderr, "setup failed: %s\n", err.c_str());
        return false;
    }

    // Build DI constants (`log_positive_only = true` as `node_minilab` does!)
    spk::DiConstants di;
    if (!spk::di_constants(colour, blob, params, tc_lut, tc_side, tc_b, film_sens, di, err, true)) {
        std::fprintf(stderr, "di_constants failed: %s\n", err.c_str());
        return false;
    }

    // Build optical PrintConstants + paper curves
    spk::PrintConstants pc;
    if (!spk::print_constants(colour, blob, params, tc_lut, tc_side, pc, err)) {
        std::fprintf(stderr, "print_constants failed: %s\n", err.c_str());
        return false;
    }
    spk::Vec paper_curves;
    if (!spk::print_curves_morph(params.print.data.log_exposure, params.print.data.model,
                                 params.print_render.density_curves_morph,
                                 params.print.info.is_positive(), paper_curves, err)) {
        std::fprintf(stderr, "print_curves_morph failed: %s\n", err.c_str());
        return false;
    }
    const size_t pk = params.print.data.n_exposure;
    double paper_lo[3], paper_hi[3];
    for (int c = 0; c < 3; ++c) {
        const double p0 = paper_curves[c];
        const double p1 = paper_curves[(pk - 1) * 3 + size_t(c)];
        paper_lo[c] = std::min(p0, p1);
        paper_hi[c] = std::max(p0, p1);
    }

    // Build paper scanner spectral constants + negative_hue helper
    spk::Vec scan_illum;
    if (!spk::standard_illuminant(colour, blob, params.print.info.viewing_illuminant, scan_illum, err)) {
        std::fprintf(stderr, "scan illum failed: %s\n", err.c_str());
        return false;
    }
    const spk::Vec& cmfs = colour.cmfs_1931_2deg();
    double scan_norm = 0.0, scan_xyz_w[3] = {};
    for (size_t l = 0; l < spk::kNumWavelengths; ++l) {
        scan_norm += scan_illum[l] * cmfs[3 * l + 1];
        for (int c = 0; c < 3; ++c) scan_xyz_w[c] += scan_illum[l] * cmfs[3 * l + size_t(c)];
    }
    for (int c = 0; c < 3; ++c) scan_xyz_w[c] /= scan_norm;
    double scan_xy[2];
    spk::Colour::XYZ_to_xy(scan_xyz_w, scan_xy);

    spk::SpectralConstants scan_sc;
    spk::prepare_spectral_constants(params.print.data.channel_density, params.print.data.base_density,
                                    scan_illum, cmfs, scan_norm, scan_sc);

    spk::NegativeHue nh;
    if (!spk::negative_hue_constants(colour, blob, params, tc_lut, tc_side, tc_b,
                                     scan_sc, scan_xy, paper_curves, nh, err)) {
        std::fprintf(stderr, "negative_hue_constants failed: %s\n", err.c_str());
        return false;
    }

    double neg_dmax[3] = {0, 0, 0};
    for (int c = 0; c < 3; ++c) {
        neg_dmax[c] = spk::nanmax(params.film.normalized_curves.data() + c,
                                  params.film.data.n_exposure, 3);
    }

    // Domain bounds matching log-positive working range of the film (-8 .. +5.5 EV ~ [-2.2, +0.75]).
    float lo[3], hi[3];
    for (int c = 0; c < 3; ++c) {
        const double y0 = di.curve.y[c];
        const double y1 = di.curve.y[(di.curve.k - 1) * 3 + size_t(c)];
        const double ymin = std::min(y0, y1);
        const double ymax = std::max(y0, y1);
        lo[c] = float(std::max(ymin, -2.20));
        hi[c] = float(std::min(ymax, 0.72));
    }

    auto scan_xyz_and_jac = [&](const double cmy[3], double xyz[3], double J[3][3]) {
        xyz[0] = xyz[1] = xyz[2] = 0.0;
        for (int r = 0; r < 3; ++r)
            for (int c = 0; c < 3; ++c) J[r][c] = 0.0;
        for (size_t l = 0; l < spk::kNumWavelengths; ++l) {
            double d = scan_sc.base_density[l];
            for (int c = 0; c < 3; ++c) d += cmy[c] * scan_sc.channel_density[3 * l + size_t(c)];
            const double t = std::pow(10.0, -d);
            for (int r = 0; r < 3; ++r) {
                const double w = t * scan_sc.illum_x_sens[3 * l + size_t(r)];
                xyz[r] += w;
                for (int c = 0; c < 3; ++c)
                    J[r][c] -= kLn10 * w * scan_sc.channel_density[3 * l + size_t(c)];
            }
        }
    };

    auto eval_neg_logt_and_jac = [&](const double cmy[3], double lt[3], double J[3][3]) {
        double a[3] = {0, 0, 0};
        double Ja[3][3] = {};
        for (size_t l = 0; l < spk::kNumWavelengths; ++l) {
            const double d = cmy[0] * di.chd[3 * l] + cmy[1] * di.chd[3 * l + 1] + cmy[2] * di.chd[3 * l + 2];
            const double t = std::pow(10.0, -d);
            for (int r = 0; r < 3; ++r) {
                const double w = t * di.ixs[3 * l + size_t(r)];
                a[r] += w;
                for (int c = 0; c < 3; ++c) Ja[r][c] -= kLn10 * w * di.chd[3 * l + size_t(c)];
            }
        }
        for (int r = 0; r < 3; ++r) {
            const double safe_a = std::max(a[r], 1e-10);
            lt[r] = std::log10(safe_a);
            const double scale = 1.0 / (kLn10 * safe_a);
            for (int c = 0; c < 3; ++c) J[r][c] = Ja[r][c] * scale;
        }
    };

    auto paper_curve_eval = [&](int ch, double log_e) {
        std::vector<double> xs(pk), ys(pk);
        for (size_t i = 0; i < pk; ++i) {
            xs[i] = params.print.data.log_exposure[i];
            ys[i] = paper_curves[3 * i + size_t(ch)];
        }
        return spk::interp(log_e, xs.data(), ys.data(), pk);
    };

    std::vector<float> payload(size_t(kSide) * kSide * kSide * 3, 0.0f);
    const unsigned n_threads = std::max(1u, std::min(16u, std::thread::hardware_concurrency()));
    std::vector<std::thread> pool;
    for (unsigned t = 0; t < n_threads; ++t) {
        pool.emplace_back([&, t]() {
            for (uint32_t i = t; i < kSide; i += n_threads) {
                const double p0 = lo[0] + (hi[0] - lo[0]) * double(i) / double(kSide - 1);
                const double lt0_target = invert_di_curve_x(di.curve, 0, p0);
                for (uint32_t j = 0; j < kSide; ++j) {
                    const double p1 = lo[1] + (hi[1] - lo[1]) * double(j) / double(kSide - 1);
                    const double lt1_target = invert_di_curve_x(di.curve, 1, p1);
                    for (uint32_t k = 0; k < kSide; ++k) {
                        const double p2 = lo[2] + (hi[2] - lo[2]) * double(k) / double(kSide - 1);
                        const double lt_target[3] = {lt0_target, lt1_target, invert_di_curve_x(di.curve, 2, p2)};

                        // Step 1: Solve for film CMY producing target log10(T).
                        double cmy_neg[3] = {0.5 * neg_dmax[0], 0.5 * neg_dmax[1], 0.5 * neg_dmax[2]};
                        for (int it = 0; it < 6; ++it) {
                            double lt_cur[3], J[3][3];
                            eval_neg_logt_and_jac(cmy_neg, lt_cur, J);
                            const double r[3] = {lt_target[0] - lt_cur[0], lt_target[1] - lt_cur[1],
                                                 lt_target[2] - lt_cur[2]};
                            double dx[3];
                            if (!solve_3x3(J, r, dx, 1e-4)) break;
                            for (int c = 0; c < 3; ++c) {
                                cmy_neg[c] = std::clamp(cmy_neg[c] + 0.85 * dx[c], 0.0, neg_dmax[c] + 0.2);
                            }
                        }

                        // Step 2: Optical print through enlarger + paper curves + scanner XYZ.
                        double e_paper[3] = {0, 0, 0};
                        for (size_t l = 0; l < spk::kNumWavelengths; ++l) {
                            double d = pc.spectral.base_density[l];
                            for (int c = 0; c < 3; ++c) d += cmy_neg[c] * pc.spectral.channel_density[3 * l + size_t(c)];
                            const double tr = std::pow(10.0, -d);
                            for (int c = 0; c < 3; ++c) e_paper[c] += tr * pc.spectral.illum_x_sens[3 * l + size_t(c)];
                        }
                        double cmy_opt[3];
                        for (int c = 0; c < 3; ++c) {
                            const double log_e = std::log10(std::max(e_paper[c] * pc.gain[c] + pc.offset[c], 0.0) + 1e-10);
                            cmy_opt[c] = paper_curve_eval(c, log_e);
                        }
                        double xyz_opt[3], J_unused[3][3];
                        scan_xyz_and_jac(cmy_opt, xyz_opt, J_unused);

                        // Step 3: Exact `negative_hue` target XYZ.
                        double xyz_target[3];
                        negative_hue_pixel_host(nh, cmy_neg, xyz_opt, xyz_target);

                        // Step 4: Invert paper dyes via damped Newton from `cmy_opt`.
                        double cmy_out[3] = {cmy_opt[0], cmy_opt[1], cmy_opt[2]};
                        for (int it = 0; it < 6; ++it) {
                            double xyz_cur[3], J[3][3];
                            scan_xyz_and_jac(cmy_out, xyz_cur, J);
                            const double r[3] = {xyz_target[0] - xyz_cur[0], xyz_target[1] - xyz_cur[1],
                                                 xyz_target[2] - xyz_cur[2]};
                            if (r[0] * r[0] + r[1] * r[1] + r[2] * r[2] < 1e-12) break;
                            double dx[3];
                            if (!solve_3x3(J, r, dx, 1e-5)) break;
                            for (int c = 0; c < 3; ++c) {
                                cmy_out[c] = std::clamp(cmy_out[c] + dx[c], paper_lo[c], paper_hi[c]);
                            }
                        }

                        const size_t base = ((size_t(i) * kSide + j) * kSide + k) * 3;
                        payload[base + 0] = float(cmy_out[0]);
                        payload[base + 1] = float(cmy_out[1]);
                        payload[base + 2] = float(cmy_out[2]);
                    }
                }
            }
        });
    }
    for (auto& th : pool) th.join();

    // Write exact binary header (28 bytes) + float32/float16 payload.
    std::vector<char> file_bytes;
    if (use_float16) {
        file_bytes.resize(28 + payload.size() * sizeof(uint16_t));
        std::memcpy(file_bytes.data(), &kSide, 4);
        std::memcpy(file_bytes.data() + 4, lo, 12);
        std::memcpy(file_bytes.data() + 16, hi, 12);
        for (size_t idx = 0; idx < payload.size(); ++idx) {
            const uint16_t h = float_to_half(payload[idx]);
            std::memcpy(file_bytes.data() + 28 + idx * sizeof(uint16_t), &h, sizeof(uint16_t));
        }
    } else {
        file_bytes.resize(28 + payload.size() * sizeof(float));
        std::memcpy(file_bytes.data(), &kSide, 4);
        std::memcpy(file_bytes.data() + 4, lo, 12);
        std::memcpy(file_bytes.data() + 16, hi, 12);
        std::memcpy(file_bytes.data() + 28, payload.data(), payload.size() * sizeof(float));
    }

    std::ofstream out(out_path, std::ios::binary);
    if (!out) {
        std::fprintf(stderr, "cannot open output file %s\n", out_path.c_str());
        return false;
    }
    out.write(file_bytes.data(), std::streamsize(file_bytes.size()));
    if (!out) return false;
    std::printf("baked %s|%s -> %s (hash=%s, bytes=%zu)\n",
                film_stock.c_str(), paper_stock.c_str(), out_path.c_str(),
                hex64(fnv1a64(file_bytes.data(), file_bytes.size())).c_str(), file_bytes.size());
    return true;
}

}  // namespace

int main(int argc, char** argv) {
    std::string res_dir, film, paper, out;
    bool all_phase3 = false;
    bool use_float16 = false;
    for (int i = 1; i < argc; ++i) {
        const std::string a = argv[i];
        if (a == "--resources" && i + 1 < argc) res_dir = argv[++i];
        else if (a == "--film" && i + 1 < argc) film = argv[++i];
        else if (a == "--paper" && i + 1 < argc) paper = argv[++i];
        else if (a == "--out" && i + 1 < argc) out = argv[++i];
        else if (a == "--all-phase3") all_phase3 = true;
        else if (a == "--float16") use_float16 = true;
    }
    if (res_dir.empty()) {
        std::fprintf(stderr, "usage: spk_bake_minilab --resources <dir> [--float16] [--all-phase3 | --film F --paper P --out FILE]\n");
        return 2;
    }
    if (all_phase3) {
        struct Pair { const char* film; const char* paper; const char* file; };
        const Pair kPairs[] = {
            {"kodak_portra_400",  "kodak_endura_premier",             "kodak_portra_400__kodak_endura_premier.lut3d"},
            {"kodak_portra_160",  "kodak_portra_endura",              "kodak_portra_160__kodak_portra_endura.lut3d"},
            {"kodak_portra_800",  "kodak_endura_premier",             "kodak_portra_800__kodak_endura_premier.lut3d"},
            {"kodak_gold_200",    "kodak_portra_endura",              "kodak_gold_200__kodak_portra_endura.lut3d"},
            {"kodak_ektar_100",   "kodak_endura_premier",             "kodak_ektar_100__kodak_endura_premier.lut3d"},
            {"fujifilm_c200",     "fujifilm_crystal_archive_typeii",  "fujifilm_c200__fujifilm_crystal_archive_typeii.lut3d"},
            {"kodak_vision3_500t","kodak_2383",                       "kodak_vision3_500t__kodak_2383.lut3d"},
            {"fujifilm_pro_400h", "fujifilm_crystal_archive_typeii",  "fujifilm_pro_400h__fujifilm_crystal_archive_typeii.lut3d"},
            {"kodak_vision3_250d","kodak_2383",                       "kodak_vision3_250d__kodak_2383.lut3d"},
            {"kodak_vision3_50d", "kodak_2383",                       "kodak_vision3_50d__kodak_2383.lut3d"},
        };
        for (const Pair& p : kPairs) {
            const std::string dst = res_dir + "/minilab/" + p.file;
            if (!bake_pair(res_dir, p.film, p.paper, dst, use_float16)) return 1;
        }
        return 0;
    }
    if (film.empty() || paper.empty() || out.empty()) {
        std::fprintf(stderr, "missing --film/--paper/--out\n");
        return 2;
    }
    return bake_pair(res_dir, film, paper, out, use_float16) ? 0 : 1;
}
