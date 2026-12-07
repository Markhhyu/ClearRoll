#include "camera_ssf.hpp"
#include "colour.hpp"
#include "curves.hpp"
#include "fuji_fourth_layer.hpp"
#include "params.hpp"
#include "profile.hpp"
#include "silver_spectra.hpp"
#include "spectral.hpp"

#include <cassert>
#include <cmath>
#include <cstdio>
#include <string>

static void check(bool cond, const char* msg) {
    if (!cond) {
        std::fprintf(stderr, "FAIL: %s\n", msg);
        std::exit(1);
    }
}

int main(int argc, char** argv) {
    if (argc < 2) {
        std::fprintf(stderr, "usage: spk_phase3_core <resources_dir>\n");
        return 2;
    }
    const std::string res_dir = argv[1];

    spk::Colour colour;
    spk::Blob blob;
    std::string err;
    check(blob.open(res_dir + "/spektrafilm_constants.bin", err), "open spektrafilm_constants.bin");
    check(colour.init(blob, err), "init colour");

    // 1. Pillar 1: dual-radius DIR split identity (`M_same + M_inter == M_total`).
    {
        spk::DirCouplersParams dc;
        dc.amount = 1.15;
        double m_tot[9], m_same[9], m_inter[9];
        spk::dir_couplers_matrix(dc, m_tot);
        spk::dir_couplers_matrices_split(dc, m_same, m_inter);
        for (int r = 0; r < 3; ++r) {
            for (int c = 0; c < 3; ++c) {
                const int i = r * 3 + c;
                check(std::fabs((m_same[i] + m_inter[i]) - m_tot[i]) < 1e-12, "M_same + M_inter == M_tot");
                if (r == c) check(m_inter[i] == 0.0, "M_inter diagonal is 0");
                else check(m_same[i] == 0.0, "M_same off-diagonal is 0");
            }
        }
    }

    // 2. Pillar 2: B&W silver absorption spectra luminance preservation + tonal direction.
    {
        spk::Profile bw_paper;
        check(spk::load_profile(res_dir, "kodak_2383", bw_paper, err), "load paper");
        spk::Vec illum;
        check(spk::standard_illuminant(colour, blob, "D50", illum, err), "D50 illum");
        const spk::Vec& cmfs = colour.cmfs_1931_2deg();
        double norm = 0.0;
        for (size_t l = 0; l < spk::kNumWavelengths; ++l) norm += illum[l] * cmfs[3 * l + 1];

        spk::Vec chd_warm(spk::kNumWavelengths * 3, 1.0), base_warm(spk::kNumWavelengths, 0.06);
        spk::Vec chd_cool = chd_warm, base_cool = base_warm;
        spk::Vec chd_sel = chd_warm, base_sel = base_warm;
        spk::Vec chd_neu = chd_warm, base_neu = base_warm;

        spk::apply_bw_silver_tone("neutral", illum, cmfs, chd_neu, base_neu);
        check(std::fabs(chd_neu[0] - 1.0) < 1e-12, "neutral silver tone is exact no-op");

        spk::apply_bw_silver_tone("warm_chlorobromide", illum, cmfs, chd_warm, base_warm);
        spk::apply_bw_silver_tone("cool_chloride", illum, cmfs, chd_cool, base_cool);
        spk::apply_bw_silver_tone("selenium_split", illum, cmfs, chd_sel, base_sel);

        // Mean luminance-weighted optical density must stay near 1.0 so mid-grey Y holds.
        auto mean_yw = [&](const spk::Vec& chd) {
            double num = 0.0;
            for (size_t l = 0; l < spk::kNumWavelengths; ++l)
                num += chd[3 * l] * illum[l] * cmfs[3 * l + 1];
            return num / norm;
        };
        check(std::fabs(mean_yw(chd_warm) - 1.0) < 1e-6, "warm silver Y-normalised");
        check(std::fabs(mean_yw(chd_cool) - 1.0) < 1e-6, "cool silver Y-normalised");
        check(std::fabs(mean_yw(chd_sel) - 1.0) < 1e-6, "selenium silver Y-normalised");
        // Warm absorbs more in short blue (~440 nm) than red (~650 nm); cool is reversed.
        check(chd_warm[3 * 12] > chd_warm[3 * 54], "warm_chlorobromide absorbs 440nm > 650nm");
        check(chd_cool[3 * 50] > chd_cool[3 * 12], "cool_chloride absorbs 630nm > 440nm");
    }

    // 3. Pillar 3B: AMPAS camera SSF matching + white-preserving spectral adaptation matrix.
    {
        check(spk::match_camera_ssf_from_exif("SONY", "ILCE-7M4") == "sony_a7m4", "match Sony A7M4");
        check(spk::match_camera_ssf_from_exif("SONY", "ILCE-7RM2") == "sony_a7r2", "match Sony A7R2");
        check(spk::match_camera_ssf_from_exif("Canon", "Canon EOS R5") == "canon_r5", "match Canon R5");
        check(spk::match_camera_ssf_from_exif("NIKON", "NIKON Z 7") == "nikon_z7", "match Nikon Z7");
        check(spk::match_camera_ssf_from_exif("FUJIFILM", "X-T4") == "fujifilm_xt4", "match Fuji X-T4");

        spk::Profile film;
        check(spk::load_profile(res_dir, "kodak_portra_400", film, err), "load Portra 400");
        spk::Vec sens(spk::kNumWavelengths * 3, 0.0);
        for (size_t i = 0; i < sens.size(); ++i) {
            const double v = film.data.log_sensitivity[i];
            sens[i] = std::isfinite(v) ? std::pow(10.0, v) : 0.0;
        }
        spk::Mat3 m_sony, m_canon;
        check(spk::compute_camera_ssf_adaptation(colour, blob, "sony_a7m4", "ProPhoto RGB",
                                                 film.info.reference_illuminant, sens, m_sony, err),
              "compute sony_a7m4 SSF matrix");
        check(spk::compute_camera_ssf_adaptation(colour, blob, "canon_5d_mk2", "ProPhoto RGB",
                                                 film.info.reference_illuminant, sens, m_canon, err),
              "compute canon_5d_mk2 SSF matrix");
        for (int r = 0; r < 3; ++r) {
            const double row_sum = m_sony.m[r][0] + m_sony.m[r][1] + m_sony.m[r][2];
            check(std::fabs(row_sum - 1.0) < 1e-9, "camera SSF matrix preserves [1,1,1] white");
        }
        double diff = 0.0;
        for (int r = 0; r < 3; ++r)
            for (int c = 0; c < 3; ++c) diff += std::fabs(m_sony.m[r][c] - m_canon.m[r][c]);
        check(diff > 1e-3, "Sony vs Canon SSF yields distinct calibration");
    }

    // 4. Pillar 4A: Fujifilm 4th cyan layer stock activation & env toggle.
    {
        check(spk::fuji_fourth_layer_for_stock("fujifilm_pro_400h", "auto", false).strength > 0.0,
              "Pro 400H auto enables 4th layer");
        check(spk::fuji_fourth_layer_for_stock("kodak_portra_400", "auto", false).strength == 0.0,
              "Portra 400 auto leaves 4th layer off");
        check(spk::fuji_fourth_layer_for_stock("kodak_portra_400", "on", false).strength > 0.0,
              "Explicit on enables 4th layer");
        check(spk::fuji_fourth_layer_for_stock("fujifilm_pro_400h", "off", false).strength == 0.0,
              "Explicit off disables 4th layer");
    }

    // 5. Wire schema presence + validation for all 5 Phase 3 fields.
    {
        const spk::Json schema = spk::transport_schema();
        const auto& fields = schema.at("fields").items();
        auto has = [&](const char* name) {
            for (const auto& f : fields) if (f.at("name").as_string() == name) return true;
            return false;
        };
        check(has("enlarger_callier_q"), "schema has enlarger_callier_q");
        check(has("bw_silver_tone"), "schema has bw_silver_tone");
        check(has("camera_ssf_profile"), "schema has camera_ssf_profile");
        check(has("fuji_fourth_layer"), "schema has fuji_fourth_layer");
        check(has("grain_model"), "schema has grain_model");
        check(has("scanner_model"), "schema has scanner_model");
        check(has("scanner_amount"), "schema has scanner_amount");

        spk::Json good = spk::Json::object();
        good.set("enlarger_callier_q", spk::Json(1.35));
        good.set("bw_silver_tone", spk::Json(std::string("warm_chlorobromide")));
        good.set("camera_ssf_profile", spk::Json(std::string("sony_a7m4")));
        good.set("fuji_fourth_layer", spk::Json(std::string("on")));
        good.set("grain_model", spk::Json(std::string("boolean_disc")));
        good.set("scanner_model", spk::Json(std::string("frontier_sp3000")));
        good.set("scanner_amount", spk::Json(0.5));
        std::string param;
        check(spk::validate_delta(good, err, param), ("valid Phase 3 delta accepted: " + err).c_str());

        spk::Json bad_sa = spk::Json::object();
        bad_sa.set("scanner_amount", spk::Json(1.5));
        check(!spk::validate_delta(bad_sa, err, param) && param == "scanner_amount",
              "out-of-range scanner_amount rejected");

        spk::Json bad_q = spk::Json::object();
        bad_q.set("enlarger_callier_q", spk::Json(2.5));
        check(!spk::validate_delta(bad_q, err, param) && param == "enlarger_callier_q",
              "out-of-range enlarger_callier_q rejected");

        spk::Json bad_g = spk::Json::object();
        bad_g.set("grain_model", spk::Json(std::string("bogus")));
        check(!spk::validate_delta(bad_g, err, param) && param == "grain_model",
              "unknown grain_model rejected");

        spk::Json bad_s = spk::Json::object();
        bad_s.set("scanner_model", spk::Json(std::string("unknown_scanner")));
        check(!spk::validate_delta(bad_s, err, param) && param == "scanner_model",
              "unknown scanner_model rejected");
        check(spk::is_known_scanner_model("off") && spk::is_known_scanner_model("noritsu_hs1800") &&
              spk::is_known_scanner_model("frontier_sp3000") && !spk::is_known_scanner_model("other"),
              "is_known_scanner_model check");
    }

    std::printf("spk_phase3_core: all checks passed\n");
    return 0;
}
