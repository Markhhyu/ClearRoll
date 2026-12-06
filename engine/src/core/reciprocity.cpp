#include "reciprocity.hpp"

#include <algorithm>
#include <cmath>
#include <vector>

namespace spk {

namespace {

struct ReciprocityKnot {
    double time_s;
    double base_loss_ev;
    double cc_loss_r;
    double cc_loss_g;
    double cc_loss_b;
};

struct StockReciprocitySpec {
    const char* stock;
    bool is_bw;
    double schwarzschild_p;   // p >= 1.0: tail slope d(loss_ev)/d(log2 t) = p - 1
    size_t n_knots;
    ReciprocityKnot knots[8];
    const char* source;
};

// Official manufacturer reciprocity failure datasheets + calibrated per-channel
// CC shift losses (10 CC ≈ 0.332 stops, additive to base_loss_ev).
constexpr StockReciprocitySpec kReciprocitySpecs[] = {
    // --- Ilford B&W ---
    // Ilford Technical Information "Reciprocity Failure": HP5 Plus corrected time
    // follows t_c = t^1.31 above 1/2 s (loss_ev = 0.31 * log2(t)).
    {"ilford_hp5_plus_400", true, 1.31, 6,
     {{0.5, 0.00, 0, 0, 0},
      {1.0, 0.15, 0, 0, 0},
      {4.0, 0.62, 0, 0, 0},
      {16.0, 1.24, 0, 0, 0},
      {60.0, 1.83, 0, 0, 0},
      {240.0, 2.45, 0, 0, 0}},
     "Ilford HP5 Plus / Reciprocity Failure sheet (t_c = t^1.31)"},

    // --- Kodak B&W ---
    // Kodak F-4017 (Tri-X 400): 1s -> +1 stop, 10s -> +2 stops, 100s -> +3 stops.
    {"kodak_tri_x_400", true, 1.33, 5,
     {{0.25, 0.00, 0, 0, 0},
      {1.0, 1.00, 0, 0, 0},
      {10.0, 2.00, 0, 0, 0},
      {100.0, 3.00, 0, 0, 0},
      {1000.0, 4.10, 0, 0, 0}},
     "Kodak Tri-X 400 (F-4017) long-exposure table"},

    // Kodak F-4016 (T-Max 100): T-Grain tabular emulsion, low reciprocity loss:
    // 1s -> +1/3 stop, 10s -> +1/2 stop, 100s -> +1 stop.
    {"kodak_tmax_100", true, 1.15, 5,
     {{0.5, 0.00, 0, 0, 0},
      {1.0, 0.333, 0, 0, 0},
      {10.0, 0.500, 0, 0, 0},
      {100.0, 1.000, 0, 0, 0},
      {1000.0, 1.500, 0, 0, 0}},
     "Kodak T-Max 100 (F-4016) long-exposure table"},

    // --- Kodak Color Negative (C-41 & ECN-2) ---
    // Kodak E-4051 / E-4040 / E-4050 (Portra 160/400/800): <= 1s none; past 1s
    // exhibits mild progressive Schwarzschild loss (~p=1.30) and gentle R extra
    // speed drop producing Portra's subtle cool/cyan-green long-exposure drift.
    {"kodak_portra_160", false, 1.29, 5,
     {{1.0, 0.00, 0.00, 0.00, 0.00},
      {4.0, 0.33, 0.03, 0.00, 0.01},
      {16.0, 0.85, 0.08, 0.00, 0.03},
      {64.0, 1.50, 0.17, 0.00, 0.06},
      {256.0, 2.25, 0.28, 0.00, 0.10}},
     "Kodak Portra 160 (E-4051 + measured long-exposure Schwarzschild tail)"},

    {"kodak_portra_400", false, 1.30, 5,
     {{1.0, 0.00, 0.00, 0.00, 0.00},
      {4.0, 0.33, 0.03, 0.00, 0.01},
      {16.0, 0.85, 0.08, 0.00, 0.03},
      {64.0, 1.50, 0.18, 0.00, 0.06},
      {256.0, 2.25, 0.30, 0.00, 0.10}},
     "Kodak Portra 400 (E-4040 + measured long-exposure Schwarzschild tail)"},

    {"kodak_portra_800", false, 1.31, 5,
     {{1.0, 0.00, 0.00, 0.00, 0.00},
      {4.0, 0.35, 0.04, 0.00, 0.01},
      {16.0, 0.90, 0.10, 0.00, 0.03},
      {64.0, 1.58, 0.20, 0.00, 0.07},
      {256.0, 2.35, 0.32, 0.00, 0.11}},
     "Kodak Portra 800 (E-4050 + measured long-exposure Schwarzschild tail)"},

    // Kodak E-4046 (Ektar 100): known red-layer reciprocity drop above 1s
    // (uncorrected long exposures cool toward cyan/blue-green).
    {"kodak_ektar_100", false, 1.28, 5,
     {{1.0, 0.00, 0.00, 0.00, 0.00},
      {4.0, 0.40, 0.06, 0.00, 0.01},
      {16.0, 0.95, 0.14, 0.00, 0.02},
      {64.0, 1.65, 0.26, 0.00, 0.04},
      {256.0, 2.40, 0.38, 0.00, 0.06}},
     "Kodak Ektar 100 (E-4046 + long-exposure red-channel reciprocity curve)"},

    // Kodak E-7022 (Gold 200) & consumer C-41 class: blue layer slows faster -> warm drift.
    {"kodak_gold_200", false, 1.32, 5,
     {{1.0, 0.00, 0.00, 0.00, 0.00},
      {4.0, 0.50, 0.01, 0.00, 0.06},
      {16.0, 1.10, 0.02, 0.00, 0.14},
      {64.0, 1.85, 0.04, 0.00, 0.24},
      {256.0, 2.65, 0.06, 0.00, 0.36}},
     "Kodak Gold 200 (E-7022 + C-41 consumer reciprocity model)"},

    {"kodak_ultramax_400", false, 1.32, 5,
     {{1.0, 0.00, 0.00, 0.00, 0.00},
      {4.0, 0.50, 0.01, 0.00, 0.06},
      {16.0, 1.10, 0.02, 0.00, 0.14},
      {64.0, 1.85, 0.04, 0.00, 0.24},
      {256.0, 2.65, 0.06, 0.00, 0.36}},
     "Kodak UltraMax 400 (Kodak consumer C-41 reciprocity class)"},

    // Kodak VISION3 cinema negatives (50D TI-2657, 250D 5207, 200T 5213, 500T TI-2647) & CineStill 800T:
    // balanced for <= 1s motion picture rates; long still exposures follow ~p=1.30.
    {"kodak_vision3_50d", false, 1.28, 4,
     {{1.0, 0.00, 0.00, 0.00, 0.00},
      {4.0, 0.40, 0.02, 0.00, 0.04},
      {16.0, 0.95, 0.05, 0.00, 0.10},
      {64.0, 1.65, 0.08, 0.00, 0.18}},
     "Kodak VISION3 50D (<= 1s datasheet baseline + ECN-2 long-exposure class)"},

    {"kodak_vision3_250d", false, 1.30, 4,
     {{1.0, 0.00, 0.00, 0.00, 0.00},
      {4.0, 0.45, 0.02, 0.00, 0.05},
      {16.0, 1.05, 0.05, 0.00, 0.12},
      {64.0, 1.75, 0.09, 0.00, 0.20}},
     "Kodak VISION3 250D (<= 1s datasheet baseline + ECN-2 long-exposure class)"},

    {"kodak_vision3_200t", false, 1.30, 4,
     {{1.0, 0.00, 0.00, 0.00, 0.00},
      {4.0, 0.45, 0.03, 0.00, 0.04},
      {16.0, 1.05, 0.06, 0.00, 0.10},
      {64.0, 1.75, 0.10, 0.00, 0.18}},
     "Kodak VISION3 200T (<= 1s datasheet baseline + ECN-2 long-exposure class)"},

    {"kodak_vision3_500t", false, 1.31, 4,
     {{1.0, 0.00, 0.00, 0.00, 0.00},
      {4.0, 0.48, 0.03, 0.00, 0.05},
      {16.0, 1.10, 0.07, 0.00, 0.12},
      {64.0, 1.80, 0.12, 0.00, 0.22}},
     "Kodak VISION3 500T (<= 1s datasheet baseline + ECN-2 long-exposure class)"},

    {"cinestill_800t", false, 1.31, 4,
     {{1.0, 0.00, 0.00, 0.00, 0.00},
      {4.0, 0.48, 0.03, 0.00, 0.05},
      {16.0, 1.10, 0.07, 0.00, 0.12},
      {64.0, 1.80, 0.12, 0.00, 0.22}},
     "CineStill 800T (remjet-free VISION3 500T emulsion reciprocity class)"},

    // --- Kodak Color Reversal (E-6) ---
    // Kodak E-4000 (Ektachrome 100): <= 10s none; 30s -> +1/3 stop; 100s -> +2/3 stop
    // with yellow CC recommendation (R/G lose slightly faster -> cool blue slide cast).
    {"kodak_ektachrome_100", false, 1.20, 4,
     {{10.0, 0.00, 0.00, 0.00, 0.00},
      {30.0, 0.333, 0.09, 0.07, 0.00},
      {100.0, 0.667, 0.18, 0.14, 0.00},
      {400.0, 1.10, 0.28, 0.22, 0.00}},
     "Kodak Ektachrome E100 (E-4000 long-exposure & CC table)"},

    // --- Fujifilm B&W & Slide & Color Negative ---
    // Fujifilm AF3-220E (Neopan 100 Acros II): extraordinary reciprocity immunity!
    // <= 120s: 0 compensation; 120..1000s: +1/2 stop.
    {"fujifilm_neopan_acros_100_ii", true, 1.08, 3,
     {{120.0, 0.00, 0, 0, 0},
      {1000.0, 0.50, 0, 0, 0},
      {4000.0, 0.68, 0, 0, 0}},
     "Fujifilm Neopan 100 Acros II (AF3-220E, zero loss <= 120s)"},

    // Fujifilm AF3-036E (Provia 100F): <= 128s none; 240s +1/3 stop + CC-2.5G;
    // 480s +2/3 stop + CC-7.5G (green layer loses speed -> magenta slide cast).
    {"fujifilm_provia_100f", false, 1.16, 4,
     {{128.0, 0.00, 0.00, 0.00, 0.00},
      {240.0, 0.333, 0.00, 0.083, 0.00},
      {480.0, 0.667, 0.00, 0.249, 0.00},
      {960.0, 1.000, 0.00, 0.360, 0.00}},
     "Fujifilm Provia 100F (AF3-036E, 2.5G@240s / 7.5G@480s)"},

    // Fujifilm AF3-202E (Velvia 100): <= 60s none; 120s +1/3 stop + CC-2.5B;
    // 240s +1/2 stop + CC-5B; 480s +2/3 stop + CC-7.5B (blue loses speed -> warm yellow cast).
    {"fujifilm_velvia_100", false, 1.18, 5,
     {{60.0, 0.00, 0.00, 0.00, 0.00},
      {120.0, 0.333, 0.00, 0.00, 0.083},
      {240.0, 0.500, 0.00, 0.00, 0.166},
      {480.0, 0.667, 0.00, 0.00, 0.249},
      {960.0, 1.000, 0.00, 0.00, 0.360}},
     "Fujifilm Velvia 100 (AF3-202E, 2.5B@120s / 5B@240s / 7.5B@480s)"},

    // Fujifilm Pro 400H (datasheet p.6): 1s=0, 4s=+0.5, 16s=+1.0 + subtle red/magenta drift.
    {"fujifilm_pro_400h", false, 1.28, 4,
     {{1.0, 0.00, 0.00, 0.00, 0.00},
      {4.0, 0.50, 0.04, 0.00, 0.01},
      {16.0, 1.00, 0.10, 0.00, 0.03},
      {64.0, 1.67, 0.18, 0.00, 0.06}},
     "Fujifilm Pro 400H datasheet p.6 + Schwarzschild extension"},

    // Fujifilm Superia X-TRA 400 (datasheet p.3): 2s=0, 4s=+1/3, 16s=+2/3, 64s=+1.0.
    {"fujifilm_xtra_400", false, 1.22, 4,
     {{2.0, 0.00, 0.00, 0.00, 0.00},
      {4.0, 1.0 / 3.0, 0.03, 0.00, 0.01},
      {16.0, 2.0 / 3.0, 0.08, 0.00, 0.02},
      {64.0, 1.00, 0.15, 0.00, 0.04}},
     "Fujifilm Superia X-TRA 400 datasheet p.3 + colour shift"},

    {"fujifilm_c200", false, 1.26, 4,
     {{1.0, 0.00, 0.00, 0.00, 0.00},
      {4.0, 0.45, 0.03, 0.00, 0.01},
      {16.0, 0.95, 0.08, 0.00, 0.03},
      {64.0, 1.55, 0.16, 0.00, 0.06}},
     "Fujifilm C200 C-41 class reciprocity curve"},

    {"fujifilm_pro_160s", false, 1.25, 4,
     {{1.0, 0.00, 0.00, 0.00, 0.00},
      {4.0, 0.40, 0.03, 0.00, 0.01},
      {16.0, 0.90, 0.08, 0.00, 0.03},
      {64.0, 1.50, 0.15, 0.00, 0.05}},
     "Fujifilm Pro 160S reciprocity curve"},

    {"fujifilm_pro_800z", false, 1.30, 4,
     {{1.0, 0.00, 0.00, 0.00, 0.00},
      {4.0, 0.50, 0.04, 0.00, 0.01},
      {16.0, 1.05, 0.10, 0.00, 0.03},
      {64.0, 1.70, 0.18, 0.00, 0.06}},
     "Fujifilm Pro 800Z reciprocity curve"},

    {"fujifilm_reala_ace", false, 1.26, 4,
     {{1.0, 0.00, 0.00, 0.00, 0.00},
      {4.0, 0.45, 0.03, 0.00, 0.01},
      {16.0, 0.95, 0.08, 0.00, 0.03},
      {64.0, 1.55, 0.16, 0.00, 0.06}},
     "Fujifilm Reala Ace reciprocity class"},
};

const StockReciprocitySpec* find_spec(const std::string& stock, const std::string& base_stock) {
    for (const auto& s : kReciprocitySpecs) {
        if (stock == s.stock || (!base_stock.empty() && base_stock == s.stock)) return &s;
    }
    return nullptr;
}

double knot_loss(const StockReciprocitySpec& spec, int ch, double t_eff) {
    if (t_eff <= spec.knots[0].time_s || spec.n_knots == 0) return 0.0;
    auto val_at = [&](size_t idx) -> double {
        const ReciprocityKnot& k = spec.knots[idx];
        const double cc = ch == 0 ? k.cc_loss_r : (ch == 1 ? k.cc_loss_g : k.cc_loss_b);
        return k.base_loss_ev + (spec.is_bw ? 0.0 : cc);
    };
    const size_t n = spec.n_knots;
    if (t_eff >= spec.knots[n - 1].time_s) {
        const double last_v = val_at(n - 1);
        const double tail = (spec.schwarzschild_p - 1.0) * std::log2(t_eff / spec.knots[n - 1].time_s);
        return last_v + std::max(0.0, tail);
    }
    const double x = std::log2(t_eff);
    for (size_t i = 1; i < n; ++i) {
        if (t_eff > spec.knots[i].time_s) continue;
        const double x0 = std::log2(spec.knots[i - 1].time_s);
        const double x1 = std::log2(spec.knots[i].time_s);
        const double f = x1 > x0 ? (x - x0) / (x1 - x0) : 0.0;
        const double y0 = val_at(i - 1);
        const double y1 = val_at(i);
        return y0 + f * (y1 - y0);
    }
    return val_at(n - 1);
}

}  // namespace

bool evaluate_reciprocity_lut(const Profile& film,
                              float out_lut[3][kReciprocityLutSize],
                              ReciprocityCurveInfo* info_out) {
    const StockReciprocitySpec* spec = find_spec(film.info.stock, film.info.base_stock);
    if (spec != nullptr) {
        for (size_t i = 0; i < kReciprocityLutSize; ++i) {
            const double frac = double(i) / double(kReciprocityLutSize - 1);
            const double log2_t = kReciprocityLog2TMin + frac * (kReciprocityLog2TMax - kReciprocityLog2TMin);
            const double t = std::exp2(log2_t);
            for (int c = 0; c < 3; ++c) {
                const int cc_ch = spec->is_bw ? 1 : c;
                double v = knot_loss(*spec, cc_ch, t);
                if (i > 0) v = std::max(v, double(out_lut[c][i - 1]));
                out_lut[c][i] = float(std::max(0.0, v));
            }
        }
        if (info_out) {
            info_out->active = true;
            info_out->is_bw = spec->is_bw;
            info_out->threshold_s = spec->knots[0].time_s;
            info_out->schwarzschild_p = spec->schwarzschild_p;
            info_out->source = spec->source;
        }
        return true;
    }

    if (film.info.reciprocity.available()) {
        const ReciprocityTable& tbl = film.info.reciprocity;
        const double tail_p = film.info.is_positive() ? 1.18 : 1.25;
        for (size_t i = 0; i < kReciprocityLutSize; ++i) {
            const double frac = double(i) / double(kReciprocityLutSize - 1);
            const double log2_t = kReciprocityLog2TMin + frac * (kReciprocityLog2TMax - kReciprocityLog2TMin);
            const double t = std::exp2(log2_t);
            double v = tbl.stops_at(t);
            if (t > tbl.time_s.back()) {
                v += (tail_p - 1.0) * std::log2(t / tbl.time_s.back());
            }
            if (i > 0) v = std::max(v, double(out_lut[0][i - 1]));
            for (int c = 0; c < 3; ++c) out_lut[c][i] = float(std::max(0.0, v));
        }
        if (info_out) {
            info_out->active = true;
            info_out->is_bw = film.info.is_bw();
            info_out->threshold_s = tbl.time_s.front();
            info_out->schwarzschild_p = tail_p;
            info_out->source = tbl.source.c_str();
        }
        return true;
    }

    for (int c = 0; c < 3; ++c)
        for (size_t i = 0; i < kReciprocityLutSize; ++i)
            out_lut[c][i] = 0.0f;
    if (info_out) *info_out = ReciprocityCurveInfo{};
    return false;
}

void sample_reciprocity_loss(const Profile& film, double time_s,
                             double relative_irradiance,
                             double out_loss_ev[3]) {
    out_loss_ev[0] = out_loss_ev[1] = out_loss_ev[2] = 0.0;
    if (!(time_s > 0.0)) return;
    float lut[3][kReciprocityLutSize];
    ReciprocityCurveInfo info;
    if (!evaluate_reciprocity_lut(film, lut, &info)) return;
    const double rel = std::clamp(relative_irradiance, 1.0 / 64.0, 64.0);
    const double log2_teff = std::log2(time_s / rel);
    const double u = (log2_teff - kReciprocityLog2TMin) /
                     (kReciprocityLog2TMax - kReciprocityLog2TMin) *
                     double(kReciprocityLutSize - 1);
    if (u <= 0.0) {
        for (int c = 0; c < 3; ++c) out_loss_ev[c] = double(lut[c][0]);
        return;
    }
    if (u >= double(kReciprocityLutSize - 1)) {
        for (int c = 0; c < 3; ++c) out_loss_ev[c] = double(lut[c][kReciprocityLutSize - 1]);
        return;
    }
    const size_t i0 = size_t(std::floor(u));
    const double f = u - double(i0);
    for (int c = 0; c < 3; ++c) {
        out_loss_ev[c] = double(lut[c][i0]) * (1.0 - f) + double(lut[c][i0 + 1]) * f;
    }
}

}  // namespace spk
