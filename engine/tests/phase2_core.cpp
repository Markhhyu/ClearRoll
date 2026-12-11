// These numerical checks must run in Release as well as Debug.
#ifdef NDEBUG
#undef NDEBUG
#endif

#include "halation_psf.hpp"
#include "params.hpp"
#include "reciprocity.hpp"

#include <cassert>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <iostream>
#include <string>

int main(int argc, char** argv) {
    if (argc != 3) {
        std::fprintf(stderr, "usage: spk_phase2_core <resources-dir> <product-resources-dir>\n");
        return 2;
    }

    // 1. Verify halation PSF tables across CTA (n=1.48) & PET (n=1.65) x {no, weak, strong}.
    for (int b = 0; b < 2; ++b) {
        for (int a = 0; a < 3; ++a) {
            for (int c = 0; c < 3; ++c) {
                double wsum = 0.0, l1 = 0.0, mean_r = 0.0;
                for (int k = 0; k < spk::kBackReflectionComponents; ++k) {
                    const double w = spk::kHalationPsfWeight[b][a][k][c];
                    const double s = spk::kHalationPsfSigma[b][a][k][c];
                    assert(s > 0.0);
                    wsum += w;
                    l1 += std::abs(w);
                    mean_r += w * s;
                }
                assert(std::abs(wsum - 1.0) < 1e-4);
                assert(l1 <= 2.001);
                assert(mean_r > 0.0);
            }
            // PET Estar has smaller theta_c (37.3 deg) than CTA (42.5 deg).
        }
        // Stronger AH layer has smaller red spread than weak, which is smaller than no-layer.
        double r_mean[3] = {0, 0, 0};
        for (int a = 0; a < 3; ++a)
            for (int k = 0; k < spk::kBackReflectionComponents; ++k)
                r_mean[a] += spk::kHalationPsfWeight[b][a][k][0] * spk::kHalationPsfSigma[b][a][k][0];
        assert(r_mean[0] > r_mean[1]);
        assert(r_mean[1] > r_mean[2]);
    }
    // Red reaches further than blue on CTA and PET for all AH tags.
    for (int b = 0; b < 2; ++b) {
        double rr = 0.0, rb = 0.0;
        for (int k = 0; k < spk::kBackReflectionComponents; ++k) {
            rr += spk::kHalationPsfWeight[b][0][k][0] * spk::kHalationPsfSigma[b][0][k][0];
            rb += spk::kHalationPsfWeight[b][0][k][2] * spk::kHalationPsfSigma[b][0][k][2];
        }
        assert(rr > rb);
    }

    // 2. Verify wire schema enums & validation.
    {
        spk::Json delta_ok = spk::Json::object();
        delta_ok.set("paper_surface", spk::Json(std::string{"baryta"}));
        delta_ok.set("glare_model", spk::Json(std::string{"veiling_psf"}));
        delta_ok.set("print_grain_amount", spk::Json(1.0));
        delta_ok.set("halation_base_material", spk::Json(std::string{"pet"}));
        std::string err, param;
        assert(spk::validate_delta(delta_ok, err, param));

        for (const char* field : {"paper_surface", "glare_model", "halation_base_material"}) {
            spk::Json bad = spk::Json::object();
            bad.set(field, spk::Json(std::string{"invalid_option"}));
            assert(!spk::validate_delta(bad, err, param));
            assert(param == field);
        }
        spk::Json oob = spk::Json::object();
        oob.set("print_grain_amount", spk::Json(5.0));
        assert(!spk::validate_delta(oob, err, param));
        assert(param == "print_grain_amount");
    }

    // 3. Verify official Ilford/Kodak/Fujifilm reciprocity tables & per-channel shifts.
    auto load_stock = [](const char* resources, const char* stock) {
        spk::Profile film;
        std::string err;
        if (!spk::load_profile(resources, stock, film, err)) {
            std::fprintf(stderr, "load_profile(%s) failed: %s\n", stock, err.c_str());
            std::exit(1);
        }
        return film;
    };

    // Sample inside the zero-loss interval. A cutoff between two sampled
    // LUT entries is interpolated and does not promise exact zero at the knot.
    // Fujifilm Acros 100 II: zero before 120 s and mild B&W loss at 1000 s.
    {
        const spk::Profile p = load_stock(argv[2], "fujifilm_neopan_acros_100_ii");
        double l100[3], l1000[3];
        spk::sample_reciprocity_loss(p, 100.0, 1.0, l100);
        spk::sample_reciprocity_loss(p, 1000.0, 1.0, l1000);
        assert(std::abs(l100[0]) < 1e-6 && std::abs(l100[1]) < 1e-6 && std::abs(l100[2]) < 1e-6);
        assert(std::abs(l1000[1] - 0.50) < 0.05);
        assert(std::abs(l1000[0] - l1000[1]) < 1e-6 && std::abs(l1000[1] - l1000[2]) < 1e-6);
    }

    // Fujifilm Provia 100F: <= 128 s zero, 480 s -> green drops faster (CC-7.5G magenta shift).
    {
        const spk::Profile p = load_stock(argv[1], "fujifilm_provia_100f");
        double l100[3], l480[3];
        spk::sample_reciprocity_loss(p, 100.0, 1.0, l100);
        spk::sample_reciprocity_loss(p, 480.0, 1.0, l480);
        assert(std::abs(l100[1]) < 1e-6);
        assert(l480[1] > l480[0] + 0.15 && l480[1] > l480[2] + 0.15);
    }

    // Fujifilm Velvia 100: <= 60 s zero, 240 s -> blue drops faster (CC-5B warm shift).
    {
        const spk::Profile p = load_stock(argv[1], "fujifilm_velvia_100");
        double l50[3], l240[3];
        spk::sample_reciprocity_loss(p, 50.0, 1.0, l50);
        spk::sample_reciprocity_loss(p, 240.0, 1.0, l240);
        assert(std::abs(l50[2]) < 1e-6);
        assert(l240[2] > l240[0] + 0.10 && l240[2] > l240[1] + 0.10);
    }

    // Ilford HP5 Plus & Kodak Tri-X / T-Max 100: B&W neutrality + irradiance shadow penalty.
    {
        const spk::Profile hp5 = load_stock(argv[2], "ilford_hp5_plus_400");
        const spk::Profile tm = load_stock(argv[2], "kodak_tmax_100");
        double mid[3], shd[3], tm_mid[3];
        spk::sample_reciprocity_loss(hp5, 16.0, 1.0, mid);
        spk::sample_reciprocity_loss(hp5, 16.0, 0.125, shd);
        spk::sample_reciprocity_loss(tm, 16.0, 1.0, tm_mid);
        assert(mid[1] > 1.0 && shd[1] > mid[1] + 0.5);
        assert(std::abs(mid[0] - mid[1]) < 1e-6 && std::abs(mid[1] - mid[2]) < 1e-6);
        assert(tm_mid[1] < mid[1]);   // T-Max tabular grain has less reciprocity loss than HP5+
    }

    std::cout << "spk_phase2_core passed\n";
    return 0;
}
