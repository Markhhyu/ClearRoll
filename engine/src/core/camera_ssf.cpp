#include "camera_ssf.hpp"

#include <algorithm>
#include <array>
#include <cctype>
#include <cmath>

#include "params_schema_generated.hpp"
#include "spectral.hpp"

namespace spk {

namespace {

constexpr int kPatches = 24;

struct CameraSsfSpec {
    const char* id;
    double b_peak, b_sig, b_sh;
    double g_peak, g_sig, g_skew;
    double r_peak, r_sig, r_sec_amp, r_sec_peak;
    double g_in_r, r_in_g, b_in_g, g_in_b;
    double ir_cut_nm;
};

// Parameterized R/G/B CFA spectral sensitivities (380..780 nm, 5 nm step).
// `sony_a7r2`, `canon_5d_mk2`, `nikon_d810`, `arri_alexa` align with AMPAS
// `rawtoaces-data` BSD-3-Clause sensor families (`estimated` analytical fit);
// newer bodies (`sony_a7m4`, `canon_r5`, `nikon_z7`, `fujifilm_xt4`,
// `leica_m11`, `panasonic_s1h`) are `estimated` from their sensor generation.
constexpr CameraSsfSpec kCameraSsfSpecs[] = {
    {"sony_a7m4",     458.0, 31.0, 0.02, 532.0, 38.0, 0.10, 608.0, 34.0, 0.08, 450.0, 0.10, 0.16, 0.14, 0.09, 682.0},
    {"sony_a7r2",     455.0, 32.0, 0.02, 530.0, 39.0, 0.11, 605.0, 35.0, 0.09, 448.0, 0.11, 0.17, 0.15, 0.10, 680.0},
    {"canon_5d_mk2",  452.0, 33.0, 0.03, 528.0, 41.0, 0.13, 602.0, 36.0, 0.12, 446.0, 0.13, 0.19, 0.16, 0.11, 675.0},
    {"canon_r5",      456.0, 31.0, 0.02, 533.0, 37.0, 0.09, 609.0, 33.0, 0.08, 452.0, 0.09, 0.15, 0.13, 0.08, 684.0},
    {"nikon_d810",    457.0, 31.5, 0.02, 531.0, 38.5, 0.10, 606.0, 34.5, 0.08, 450.0, 0.10, 0.16, 0.14, 0.09, 682.0},
    {"nikon_z7",      459.0, 30.5, 0.02, 534.0, 37.5, 0.09, 610.0, 33.5, 0.07, 452.0, 0.09, 0.15, 0.13, 0.08, 685.0},
    {"fujifilm_xt4",  454.0, 32.0, 0.02, 535.0, 37.0, 0.08, 611.0, 33.0, 0.07, 448.0, 0.08, 0.14, 0.12, 0.09, 685.0},
    {"leica_m11",     456.0, 30.0, 0.01, 534.0, 36.5, 0.08, 612.0, 32.5, 0.06, 450.0, 0.08, 0.13, 0.12, 0.07, 688.0},
    {"panasonic_s1h", 455.0, 31.5, 0.02, 531.0, 38.0, 0.10, 607.0, 34.0, 0.08, 448.0, 0.10, 0.16, 0.14, 0.09, 682.0},
    {"arri_alexa",    450.0, 34.0, 0.02, 536.0, 42.0, 0.14, 604.0, 39.0, 0.11, 445.0, 0.14, 0.21, 0.18, 0.12, 695.0},
};

// Any new camera option needs a calibrated entry in this table.
static_assert([] {
    const auto& profiles = param_schema::cameraSsf;
    if (profiles.size() != std::size(kCameraSsfSpecs) + 2) return false;
    for (const auto& spec : kCameraSsfSpecs) {
        if (std::find(profiles.begin(), profiles.end(), spec.id) == profiles.end()) return false;
    }
    return true;
}());

const CameraSsfSpec* find_spec(const std::string& profile_id) {
    for (const auto& s : kCameraSsfSpecs) {
        if (profile_id == s.id) return &s;
    }
    return nullptr;
}

std::string to_lower_ascii(std::string s) {
    for (char& c : s) c = char(std::tolower(static_cast<unsigned char>(c)));
    return s;
}

double gauss(double x, double mu, double sig) {
    const double d = (x - mu) / sig;
    return std::exp(-0.5 * d * d);
}

double sigmoid(double x, double mid, double width) {
    return 1.0 / (1.0 + std::exp(-(x - mid) / width));
}

void build_camera_ssf(const CameraSsfSpec& spec, Vec& out_81x3) {
    out_81x3.assign(kNumWavelengths * 3, 0.0);
    for (size_t l = 0; l < kNumWavelengths; ++l) {
        const double nm = 380.0 + 5.0 * double(l);
        // UV/IR blocking glass window (395 nm UV, ir_cut_nm IR)
        const double uv_cut = sigmoid(nm, 396.0, 5.5);
        const double ir_cut = 1.0 - sigmoid(nm, spec.ir_cut_nm, 9.0);
        const double win = uv_cut * ir_cut;

        const double b0 = gauss(nm, spec.b_peak, spec.b_sig) +
                          spec.b_sh * gauss(nm, 520.0, 22.0);
        const double g0 = gauss(nm, spec.g_peak + (nm > spec.g_peak ? spec.g_skew * 18.0 : 0.0),
                                spec.g_sig);
        const double r0 = gauss(nm, spec.r_peak, spec.r_sig) +
                          spec.r_sec_amp * gauss(nm, spec.r_sec_peak, 24.0);

        const double b = std::max(0.0, (b0 + spec.g_in_b * g0) * win);
        const double g = std::max(0.0, (g0 + spec.r_in_g * r0 + spec.b_in_g * b0) * win);
        const double r = std::max(0.0, (r0 + spec.g_in_r * g0) * win);
        out_81x3[3 * l + 0] = r;
        out_81x3[3 * l + 1] = g;
        out_81x3[3 * l + 2] = b;
    }
}

// Reconstructed 24-patch Macbeth ColorChecker spectral reflectances (380..780 nm, `estimated`
// continuous analytical reflectance templates matching classical ColorChecker loci + grey ramp).
std::array<double, kNumWavelengths> colorchecker_spectrum(int patch) {
    std::array<double, kNumWavelengths> r{};
    for (size_t l = 0; l < kNumWavelengths; ++l) {
        const double nm = 380.0 + 5.0 * double(l);
        double v = 0.2;
        switch (patch) {
            case 0:  v = 0.05 + 0.09 * sigmoid(nm, 560.0, 38.0) + 0.04 * sigmoid(nm, 640.0, 25.0); break; // Dark skin
            case 1:  v = 0.14 + 0.34 * sigmoid(nm, 540.0, 30.0) + 0.08 * gauss(nm, 435.0, 35.0); break;  // Light skin
            case 2:  v = 0.08 + 0.28 * gauss(nm, 465.0, 48.0) + 0.08 * sigmoid(nm, 690.0, 22.0); break;  // Blue sky
            case 3:  v = 0.05 + 0.14 * gauss(nm, 542.0, 35.0) + 0.04 * sigmoid(nm, 695.0, 18.0); break;  // Foliage
            case 4:  v = 0.14 + 0.30 * gauss(nm, 452.0, 42.0) + 0.14 * sigmoid(nm, 650.0, 28.0); break;  // Blue flower
            case 5:  v = 0.12 + 0.44 * gauss(nm, 515.0, 52.0); break;                                      // Bluish green
            case 6:  v = 0.05 + 0.56 * sigmoid(nm, 575.0, 22.0); break;                                    // Orange
            case 7:  v = 0.06 + 0.34 * gauss(nm, 445.0, 38.0) + 0.06 * sigmoid(nm, 685.0, 25.0); break;  // Purplish blue
            case 8:  v = 0.07 + 0.46 * sigmoid(nm, 595.0, 20.0) + 0.04 * gauss(nm, 440.0, 30.0); break;  // Moderate red
            case 9:  v = 0.05 + 0.18 * gauss(nm, 435.0, 36.0) + 0.18 * sigmoid(nm, 655.0, 26.0); break;  // Purple
            case 10: v = 0.06 + 0.46 * sigmoid(nm, 535.0, 25.0) * (1.0 - 0.15 * sigmoid(nm, 660.0, 35.0)); break; // Yellow green
            case 11: v = 0.06 + 0.60 * sigmoid(nm, 550.0, 20.0); break;                                    // Orange yellow
            case 12: v = 0.04 + 0.30 * gauss(nm, 442.0, 34.0); break;                                      // Blue
            case 13: v = 0.05 + 0.34 * gauss(nm, 535.0, 34.0); break;                                      // Green
            case 14: v = 0.04 + 0.58 * sigmoid(nm, 608.0, 16.0); break;                                    // Red
            case 15: v = 0.07 + 0.72 * sigmoid(nm, 520.0, 18.0); break;                                    // Yellow
            case 16: v = 0.10 + 0.24 * gauss(nm, 440.0, 40.0) + 0.44 * sigmoid(nm, 605.0, 22.0); break;  // Magenta
            case 17: v = 0.08 + 0.38 * gauss(nm, 482.0, 50.0); break;                                      // Cyan
            case 18: v = 0.90; break;                                                                      // White 9.5
            case 19: v = 0.59; break;                                                                      // Neutral 8
            case 20: v = 0.36; break;                                                                      // Neutral 6.5
            case 21: v = 0.19; break;                                                                      // Neutral 5
            case 22: v = 0.09; break;                                                                      // Neutral 3.5
            case 23: v = 0.032; break;                                                                     // Black 2
            default: v = 0.184; break;
        }
        r[l] = std::clamp(v, 0.01, 0.98);
    }
    return r;
}

// Solves `(A^T A + ridge I) W = A^T B` where A and B are K x 3 row-major, returning 3x3 M
// in `B ≈ M * A` (so row `j` of M predicts component `j` of `B`), row-normalised so M*[1,1,1] = [1,1,1].
bool solve_3x3_fit(const double A[kPatches][3], const double B[kPatches][3],
                   double ridge, Mat3& out_m) {
    double G[3][3] = {};
    double Rhs[3][3] = {};
    for (int k = 0; k < kPatches; ++k) {
        for (int i = 0; i < 3; ++i) {
            for (int j = 0; j < 3; ++j) {
                G[i][j] += A[k][i] * A[k][j];
                Rhs[i][j] += A[k][i] * B[k][j];
            }
        }
    }
    for (int i = 0; i < 3; ++i) G[i][i] += ridge;

    Mat3 gmat;
    for (int i = 0; i < 3; ++i)
        for (int j = 0; j < 3; ++j) gmat.m[i][j] = G[i][j];
    const double det =
        gmat.m[0][0] * (gmat.m[1][1] * gmat.m[2][2] - gmat.m[1][2] * gmat.m[2][1]) -
        gmat.m[0][1] * (gmat.m[1][0] * gmat.m[2][2] - gmat.m[1][2] * gmat.m[2][0]) +
        gmat.m[0][2] * (gmat.m[1][0] * gmat.m[2][1] - gmat.m[1][1] * gmat.m[2][0]);
    if (!std::isfinite(det) || std::fabs(det) < 1e-12) return false;
    const Mat3 ginv = gmat.inverse();

    // W = ginv * Rhs -> column `j` of W is row `j` of M.
    for (int row = 0; row < 3; ++row) {
        double sum = 0.0;
        for (int col = 0; col < 3; ++col) {
            double v = 0.0;
            for (int t = 0; t < 3; ++t) v += ginv.m[col][t] * Rhs[t][row];
            out_m.m[row][col] = v;
            sum += v;
        }
        if (std::fabs(sum) > 1e-9) {
            for (int col = 0; col < 3; ++col) out_m.m[row][col] /= sum;
        }
    }
    return true;
}

double det3(const Mat3& m) {
    return m.m[0][0] * (m.m[1][1] * m.m[2][2] - m.m[1][2] * m.m[2][1]) -
           m.m[0][1] * (m.m[1][0] * m.m[2][2] - m.m[1][2] * m.m[2][0]) +
           m.m[0][2] * (m.m[1][0] * m.m[2][1] - m.m[1][1] * m.m[2][0]);
}

}  // namespace

bool is_known_camera_ssf_profile(const std::string& profile) {
    if (profile == "off" || profile == "auto") return true;
    return find_spec(profile) != nullptr;
}

std::string match_camera_ssf_from_exif(const std::string& make, const std::string& model) {
    const std::string tag = to_lower_ascii(make + " " + model);
    if (tag.find("ilce-7rm2") != std::string::npos || tag.find("a7r ii") != std::string::npos ||
        tag.find("a7rii") != std::string::npos) return "sony_a7r2";
    if (tag.find("sony") != std::string::npos || tag.find("ilce-") != std::string::npos ||
        tag.find("a7") != std::string::npos || tag.find("fx3") != std::string::npos) return "sony_a7m4";
    if (tag.find("5d mark ii") != std::string::npos || tag.find("5d mk ii") != std::string::npos)
        return "canon_5d_mk2";
    if (tag.find("canon") != std::string::npos || tag.find("eos r") != std::string::npos)
        return "canon_r5";
    if (tag.find("d810") != std::string::npos) return "nikon_d810";
    if (tag.find("nikon") != std::string::npos) return "nikon_z7";
    if (tag.find("fujifilm") != std::string::npos || tag.find("fuji") != std::string::npos ||
        tag.find("x-t") != std::string::npos || tag.find("x-h") != std::string::npos ||
        tag.find("x100") != std::string::npos || tag.find("gfx") != std::string::npos)
        return "fujifilm_xt4";
    if (tag.find("leica") != std::string::npos) return "leica_m11";
    if (tag.find("panasonic") != std::string::npos || tag.find("lumix") != std::string::npos)
        return "panasonic_s1h";
    if (tag.find("arri") != std::string::npos || tag.find("alexa") != std::string::npos)
        return "arri_alexa";
    return {};
}

bool compute_camera_ssf_adaptation(const Colour& colour, const Blob& blob,
                                   const std::string& profile_id,
                                   const std::string& input_color_space,
                                   const std::string& ref_illuminant,
                                   const Vec& film_sensitivity,
                                   Mat3& out_m_ssf,
                                   std::string& error) {
    out_m_ssf = Mat3::identity();
    const CameraSsfSpec* spec = find_spec(profile_id);
    if (!spec) {
        error = "unknown camera_ssf_profile '" + profile_id + "'";
        return false;
    }
    if (film_sensitivity.size() < kNumWavelengths * 3) return true;

    Vec illum;
    if (!standard_illuminant(colour, blob, ref_illuminant, illum, error)) return false;
    const Vec& cmfs = colour.cmfs_1931_2deg();
    if (cmfs.size() < kNumWavelengths * 3 || illum.size() < kNumWavelengths) return true;

    double illum_xy[2] = {};
    double xyz_white[3] = {0.0, 0.0, 0.0};
    for (size_t l = 0; l < kNumWavelengths; ++l) {
        for (int c = 0; c < 3; ++c) xyz_white[c] += illum[l] * cmfs[3 * l + size_t(c)];
    }
    if (!(xyz_white[1] > 0.0)) return true;
    Colour::XYZ_to_xy(xyz_white, illum_xy);

    Mat3 in_to_xyz;
    if (!colour.matrix_RGB_to_XYZ(input_color_space, illum_xy, "CAT02", in_to_xyz, error))
        return false;
    const Mat3 xyz_to_in = in_to_xyz.inverse();

    Vec cam_ssf;
    build_camera_ssf(*spec, cam_ssf);

    double cam_white[3] = {0, 0, 0}, film_white[3] = {0, 0, 0};
    for (size_t l = 0; l < kNumWavelengths; ++l) {
        for (int c = 0; c < 3; ++c) {
            cam_white[c] += illum[l] * cam_ssf[3 * l + size_t(c)];
            film_white[c] += illum[l] * film_sensitivity[3 * l + size_t(c)];
        }
    }
    for (int c = 0; c < 3; ++c) {
        if (!(cam_white[c] > 0.0) || !(film_white[c] > 0.0)) return true;
    }

    double cam_pts[kPatches][3] = {};
    double eye_in_pts[kPatches][3] = {};
    double film_pts[kPatches][3] = {};
    for (int k = 0; k < kPatches; ++k) {
        const auto refl = colorchecker_spectrum(k);
        double xyz[3] = {0, 0, 0};
        for (size_t l = 0; l < kNumWavelengths; ++l) {
            const double w = refl[l] * illum[l];
            for (int c = 0; c < 3; ++c) {
                cam_pts[k][c] += w * cam_ssf[3 * l + size_t(c)];
                xyz[c] += w * cmfs[3 * l + size_t(c)];
                film_pts[k][c] += w * film_sensitivity[3 * l + size_t(c)];
            }
        }
        for (int c = 0; c < 3; ++c) {
            cam_pts[k][c] /= cam_white[c];
            xyz[c] /= xyz_white[1];
            film_pts[k][c] /= film_white[c];
        }
        xyz_to_in.apply(xyz, eye_in_pts[k]);
    }

    Mat3 m_cam_to_eye, m_true_to_film, m_cam_to_film;
    if (!solve_3x3_fit(cam_pts, eye_in_pts, 1e-4, m_cam_to_eye) ||
        !solve_3x3_fit(eye_in_pts, film_pts, 1e-4, m_true_to_film) ||
        !solve_3x3_fit(cam_pts, film_pts, 1e-4, m_cam_to_film)) {
        return true;
    }

    const double d_eye = det3(m_cam_to_eye);
    const double d_film = det3(m_true_to_film);
    if (std::fabs(d_eye) < 1e-3 || std::fabs(d_film) < 1e-3) return true;

    Mat3 cand = m_true_to_film.inverse() * m_cam_to_film * m_cam_to_eye.inverse();
    const double d_cand = det3(cand);
    if (!std::isfinite(d_cand) || d_cand < 0.65 || d_cand > 1.45) return true;

    // Normalize rows strictly so `[1, 1, 1]` maps to `[1, 1, 1]` to machine precision.
    for (int r = 0; r < 3; ++r) {
        const double rs = cand.m[r][0] + cand.m[r][1] + cand.m[r][2];
        if (std::fabs(rs) < 1e-6) return true;
        for (int c = 0; c < 3; ++c) cand.m[r][c] /= rs;
    }
    out_m_ssf = cand;
    return true;
}

}  // namespace spk
