// WP-3I independent verification suite (t5).
//
// This file is deliberately *not* a copy of the implementation's own tests:
// it re-derives every expected value from the frozen contract (design doc
// §3.3–§3.6, §4.3–§4.8, §5.3–§5.6, §15-Errata) with an independent float64
// reference built from the same published constants, and compares that against
// what the engine/host actually returns. Fixtures are written by
// `engine/tests/wp3i_fixtures.py`; see that file for the fixture specification
// and the `estimated` sources of the two synthetic color matrices.
//
// Compiled by `engine/tests/wp3i_verify.py` against the current build tree, so
// it also runs without touching engine/CMakeLists.txt (out of this task's
// write scope). It still links the product's own static libraries and host
// sources: nothing here calls a helper that produced the values under test,
// except the function named by each check itself.
//
// Usage: wp3i_math_verify <fixture-dir>
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "camera_profile.hpp"
#include "decode_wire.hpp"
#include "dng_opcodes.hpp"
#include "image_io.hpp"
#include "io/dng_color_calibration.hpp"
#include "io/raw_decoder.hpp"
#include "rpc_common.hpp"

namespace fs = std::filesystem;
using spkhost::CameraProfile;
using spkhost::FloatImage;
using spkhost::LensOpcodeInfo;
using spkhost::OpcodeList;
using spkhost::OpcodeListBytes;
using spkhost::WarpRectilinear;
using spkhost::FixVignetteRadial;

namespace {

int g_checks = 0;
int g_failures = 0;

void check(bool ok, const std::string& what) {
    ++g_checks;
    if (!ok) {
        ++g_failures;
        std::cerr << "FAIL: " << what << "\n";
    }
}

void check_close(double got, double expected, double tolerance, const std::string& what) {
    ++g_checks;
    if (!std::isfinite(got) || std::fabs(got - expected) > tolerance) {
        ++g_failures;
        std::cerr << "FAIL: " << what << ": got " << got << " expected " << expected
                  << " (tol " << tolerance << ")\n";
    }
}

void check_relative(double got, double expected, double tolerance, const std::string& what) {
    const double scale = std::max(1e-9, std::fabs(expected));
    check_close(got, expected, tolerance * scale, what);
}

// ---------------------------------------------------------------------------
// Independent 3x3 reference maths (`Ref` prefix everywhere).

struct RefM {
    double m[3][3]{};
};

RefM ref_prophoto_from_xyz();
RefM ref_prophoto_from_xyz_dng();
RefM ref_bridge();
RefM ref_bridge_literal();

RefM ref_identity() {
    RefM r;
    r.m[0][0] = r.m[1][1] = r.m[2][2] = 1.0;
    return r;
}

RefM ref_diag(double a, double b, double c) {
    RefM r;
    r.m[0][0] = a;
    r.m[1][1] = b;
    r.m[2][2] = c;
    return r;
}

RefM ref_mul(const RefM& a, const RefM& b) {
    RefM r;
    for (int i = 0; i < 3; ++i)
        for (int j = 0; j < 3; ++j)
            r.m[i][j] = a.m[i][0] * b.m[0][j] + a.m[i][1] * b.m[1][j] + a.m[i][2] * b.m[2][j];
    return r;
}

RefM ref_inv(const RefM& a) {
    const double det = a.m[0][0] * (a.m[1][1] * a.m[2][2] - a.m[1][2] * a.m[2][1]) -
                       a.m[0][1] * (a.m[1][0] * a.m[2][2] - a.m[1][2] * a.m[2][0]) +
                       a.m[0][2] * (a.m[1][0] * a.m[2][1] - a.m[1][1] * a.m[2][0]);
    RefM r;
    r.m[0][0] = (a.m[1][1] * a.m[2][2] - a.m[1][2] * a.m[2][1]) / det;
    r.m[0][1] = (a.m[0][2] * a.m[2][1] - a.m[0][1] * a.m[2][2]) / det;
    r.m[0][2] = (a.m[0][1] * a.m[1][2] - a.m[0][2] * a.m[1][1]) / det;
    r.m[1][0] = (a.m[1][2] * a.m[2][0] - a.m[1][0] * a.m[2][2]) / det;
    r.m[1][1] = (a.m[0][0] * a.m[2][2] - a.m[0][2] * a.m[2][0]) / det;
    r.m[1][2] = (a.m[0][2] * a.m[1][0] - a.m[0][0] * a.m[1][2]) / det;
    r.m[2][0] = (a.m[1][0] * a.m[2][1] - a.m[1][1] * a.m[2][0]) / det;
    r.m[2][1] = (a.m[0][1] * a.m[2][0] - a.m[0][0] * a.m[2][1]) / det;
    r.m[2][2] = (a.m[0][0] * a.m[1][1] - a.m[0][1] * a.m[1][0]) / det;
    return r;
}

std::array<double, 3> ref_apply(const RefM& a, const std::array<double, 3>& v) {
    return {a.m[0][0] * v[0] + a.m[0][1] * v[1] + a.m[0][2] * v[2],
            a.m[1][0] * v[0] + a.m[1][1] * v[1] + a.m[1][2] * v[2],
            a.m[2][0] * v[0] + a.m[2][1] * v[1] + a.m[2][2] * v[2]};
}

RefM ref_from_product(const spk::Mat3& m) {
    RefM r;
    for (int i = 0; i < 3; ++i)
        for (int j = 0; j < 3; ++j) r.m[i][j] = m.m[i][j];
    return r;
}

RefM ref_from_float(const std::array<float, 9>& values) {
    RefM r;
    for (int i = 0; i < 3; ++i)
        for (int j = 0; j < 3; ++j) r.m[i][j] = double(values[std::size_t(i) * 3 + std::size_t(j)]);
    return r;
}

RefM ref_from_double(const std::array<double, 9>& values) {
    RefM r;
    for (int i = 0; i < 3; ++i)
        for (int j = 0; j < 3; ++j) r.m[i][j] = values[std::size_t(i) * 3 + std::size_t(j)];
    return r;
}

double ref_max_abs_diff(const RefM& a, const RefM& b) {
    double worst = 0.0;
    for (int i = 0; i < 3; ++i)
        for (int j = 0; j < 3; ++j) worst = std::max(worst, std::fabs(a.m[i][j] - b.m[i][j]));
    return worst;
}

std::array<double, 3> ref_xy_to_xyz(double x, double y) {
    x = std::min(std::max(x, 1e-6), 0.999999);
    y = std::min(std::max(y, 1e-6), 0.999999);
    if (x + y > 0.999999) {
        const double s = 0.999999 / (x + y);
        x *= s;
        y *= s;
    }
    return {x / y, 1.0, (1.0 - x - y) / y};
}

constexpr double kPcsX = 0.3457;
constexpr double kPcsY = 0.3585;

RefM ref_bradford() {
    RefM m;
    m.m[0][0] = 0.8951; m.m[0][1] = 0.2664; m.m[0][2] = -0.1614;
    m.m[1][0] = -0.7502; m.m[1][1] = 1.7135; m.m[1][2] = 0.0367;
    m.m[2][0] = 0.0389; m.m[2][1] = -0.0685; m.m[2][2] = 1.0296;
    return m;
}

// SDK `MapWhiteMatrix` from chromaticities (dual-illuminant path).
RefM ref_map_white(double x1, double y1, double x2, double y2) {
    const RefM b = ref_bradford();
    const auto w1 = ref_apply(b, ref_xy_to_xyz(x1, y1));
    const auto w2 = ref_apply(b, ref_xy_to_xyz(x2, y2));
    std::array<double, 3> ratio{};
    for (int i = 0; i < 3; ++i) {
        const double v1 = std::max(0.0, w1[std::size_t(i)]);
        const double v2 = std::max(0.0, w2[std::size_t(i)]);
        ratio[std::size_t(i)] = std::min(std::max(0.1, v1 > 0.0 ? v2 / v1 : 10.0), 10.0);
    }
    return ref_mul(ref_mul(ref_inv(b), ref_diag(ratio[0], ratio[1], ratio[2])), b);
}

// The §4.8 bridge as frozen by t10/Errata-3: it is built from the absolute XYZ
// constants (`diag(XYZ_D65)`), not from the chromaticity-based MapWhiteMatrix.
RefM ref_bridge() {
    const RefM b = ref_bradford();
    const std::array<double, 3> d65{0.95047, 1.0, 1.08883};
    const std::array<double, 3> d50{0.96422, 1.0, 0.82521};
    const auto w1 = ref_apply(b, d65);
    const auto w2 = ref_apply(b, d50);
    RefM ratio = ref_diag(w2[0] / w1[0], w2[1] / w1[1], w2[2] / w1[2]);
    const RefM bradford_d50 = ref_mul(ref_mul(ref_inv(b), ratio), b);
    const RefM prophoto_from_xyz = ref_prophoto_from_xyz();
    // LibRaw colorconst.cpp `prophoto_rgb`, exactly as the decoder sees it.
    RefM libraw;
    libraw.m[0][0] = 0.529317; libraw.m[0][1] = 0.330092; libraw.m[0][2] = 0.140588;
    libraw.m[1][0] = 0.098368; libraw.m[1][1] = 0.873465; libraw.m[1][2] = 0.028169;
    libraw.m[2][0] = 0.016879; libraw.m[2][1] = 0.117663; libraw.m[2][2] = 0.865457;
    RefM normalised = libraw;
    for (int row = 0; row < 3; ++row) {
        const double sum = libraw.m[row][0] + libraw.m[row][1] + libraw.m[row][2];
        for (int col = 0; col < 3; ++col) normalised.m[row][col] /= sum;
    }
    return ref_mul(ref_mul(prophoto_from_xyz, bradford_d50),
                   ref_mul(ref_diag(d65[0], d65[1], d65[2]), normalised));
}

// The literal (pre-Errata-3) form, kept only to reproduce t10's counterexample.
RefM ref_bridge_literal() {
    const RefM b = ref_bradford();
    const auto w1 = ref_apply(b, std::array<double, 3>{0.95047, 1.0, 1.08883});
    const auto w2 = ref_apply(b, std::array<double, 3>{0.96422, 1.0, 0.82521});
    const RefM ratio = ref_diag(w2[0] / w1[0], w2[1] / w1[1], w2[2] / w1[2]);
    const RefM bradford_d50 = ref_mul(ref_mul(ref_inv(b), ratio), b);
    RefM libraw;
    libraw.m[0][0] = 0.529317; libraw.m[0][1] = 0.330092; libraw.m[0][2] = 0.140588;
    libraw.m[1][0] = 0.098368; libraw.m[1][1] = 0.873465; libraw.m[1][2] = 0.028169;
    libraw.m[2][0] = 0.016879; libraw.m[2][1] = 0.117663; libraw.m[2][2] = 0.865457;
    return ref_mul(ref_mul(ref_prophoto_from_xyz(), bradford_d50), libraw);
}

RefM ref_prophoto_from_xyz() {
    // ROMM primaries, D50 PCS white. Same published matrix the SDK uses.
    RefM pp;
    pp.m[0][0] = 0.7976749; pp.m[0][1] = 0.1351917; pp.m[0][2] = 0.0313534;
    pp.m[1][0] = 0.2880402; pp.m[1][1] = 0.7118741; pp.m[1][2] = 0.0000857;
    pp.m[2][0] = 0.0;       pp.m[2][1] = 0.0;       pp.m[2][2] = 0.8252100;
    return ref_inv(pp);
}

// `io/dng_color_calibration.cpp::prophoto_from_xyz()` builds the matrix from
// the ROMM primaries and the PCS white instead of using the SDK's rounded
// constant above; the two differ by ~4e-5, so the dual-illuminant reference
// must use this construction to judge `prophoto_gain()` at 1e-12.
RefM ref_prophoto_from_xyz_dng() {
    const double primaries[3][2] = {{0.7347, 0.2653}, {0.1596, 0.8404}, {0.0366, 0.0001}};
    RefM columns;
    for (int channel = 0; channel < 3; ++channel) {
        const double x = primaries[channel][0];
        const double y = primaries[channel][1];
        columns.m[0][channel] = x / y;
        columns.m[1][channel] = 1.0;
        columns.m[2][channel] = (1.0 - x - y) / y;
    }
    const auto white = ref_xy_to_xyz(kPcsX, kPcsY);
    const auto scale = ref_apply(ref_inv(columns), white);
    RefM rgb_to_xyz = ref_mul(columns, ref_diag(scale[0], scale[1], scale[2]));
    return ref_inv(rgb_to_xyz);
}

constexpr double kPi = 3.14159265358979323846;

double ref_illuminant_temperature(unsigned code) {
    switch (code) {
        case 17: case 3: return 2850.0;
        case 24: return 3200.0;
        case 23: return 5000.0;
        case 20: case 1: case 9: case 4: case 18: return 5500.0;
        case 21: case 19: case 10: return 6500.0;
        case 22: case 11: return 7500.0;
        case 12: return (5700.0 + 7100.0) * 0.5;
        case 13: return (4600.0 + 5500.0) * 0.5;
        case 14: case 2: return (3800.0 + 4500.0) * 0.5;
        case 15: return (3250.0 + 3800.0) * 0.5;
        case 16: return (2600.0 + 3250.0) * 0.5;
        default: return 0.0;
    }
}

struct RefWeight {
    double g = 1.0;
    bool interpolatable = false;
};

RefWeight ref_weight(double t1, double t2, double white) {
    RefWeight w;
    if (!(t1 > 0.0) || !(t2 > 0.0) || t1 == t2 || !std::isfinite(white) || !(white > 0.0)) {
        return w;
    }
    w.interpolatable = true;
    bool reversed = false;
    if (t1 > t2) {
        std::swap(t1, t2);
        reversed = true;
    }
    if (white <= t1) w.g = 1.0;
    else if (white >= t2) w.g = 0.0;
    else w.g = (1.0 / white - 1.0 / t2) / (1.0 / t1 - 1.0 / t2);
    if (reversed) w.g = 1.0 - w.g;
    return w;
}

struct RefSpec {
    bool valid = true;
    RefM cm;
    RefM fm;
    RefM cal;
    RefM pcs;
    std::array<double, 3> camera_white{};
    bool used_fm = false;
};

RefM ref_normalize_forward(const RefM& fm) {
    RefM out = fm;
    std::array<double, 3> sums{};
    for (int row = 0; row < 3; ++row)
        sums[std::size_t(row)] = fm.m[row][0] + fm.m[row][1] + fm.m[row][2];
    // NormalizeForwardMatrix: FM <- diag(PCStoXYZ) * diag(1/rowsum) * FM, where
    // PCStoXYZ is pp_inv's inverse's row sums, i.e. the D50 white.
    const auto pcs_white = ref_xy_to_xyz(kPcsX, kPcsY);
    RefM scale = ref_diag(pcs_white[0] / sums[0], pcs_white[1] / sums[1], pcs_white[2] / sums[2]);
    return ref_mul(scale, fm);
}

RefSpec ref_spec(const RefM& cm, const RefM& fm, bool has_fm, bool fm_prenormalized,
                 double white_x, double white_y) {
    RefSpec out;
    out.cm = cm;
    out.fm = has_fm ? (fm_prenormalized ? fm : ref_normalize_forward(fm)) : ref_identity();
    out.cal = ref_identity();
    out.used_fm = has_fm;
    const auto white_xyz = ref_xy_to_xyz(white_x, white_y);
    std::array<double, 3> cam_white = ref_apply(cm, white_xyz);
    const double max_entry = std::max({cam_white[0], cam_white[1], cam_white[2]});
    if (!(max_entry > 0.0) || !std::isfinite(max_entry)) {
        out.valid = false;
        return out;
    }
    for (int i = 0; i < 3; ++i)
        out.camera_white[std::size_t(i)] =
            std::min(std::max(0.001, cam_white[std::size_t(i)] / max_entry), 1.0);

    const RefM pcs_to_camera = ref_mul(cm, ref_map_white(kPcsX, kPcsY, white_x, white_y));
    const auto pcs_reach = ref_apply(pcs_to_camera, ref_xy_to_xyz(kPcsX, kPcsY));
    const double scale = std::max({pcs_reach[0], pcs_reach[1], pcs_reach[2]});
    if (!(std::fabs(scale) > 0.0) || !std::isfinite(scale)) {
        out.valid = false;
        return out;
    }
    const RefM normalized = ref_mul(pcs_to_camera, ref_diag(1.0 / scale, 1.0 / scale, 1.0 / scale));
    if (has_fm) {
        // CameraToPCS = FM * invert(diag(refCameraWhite)) (identity AB/Cal).
        const double inv_white[3] = {1.0 / out.camera_white[0], 1.0 / out.camera_white[1],
                                     1.0 / out.camera_white[2]};
        out.pcs = ref_mul(out.fm, ref_diag(inv_white[0], inv_white[1], inv_white[2]));
    } else {
        out.pcs = ref_inv(normalized);
    }
    return out;
}

RefM ref_prophoto_from_camera(const RefM& cm, const RefM& fm, bool has_fm, double wx, double wy) {
    const RefSpec spec = ref_spec(cm, fm, has_fm, true, wx, wy);
    RefM m = ref_mul(ref_mul(ref_prophoto_from_xyz_dng(), spec.pcs),
                     ref_diag(spec.camera_white[0], spec.camera_white[1], spec.camera_white[2]));
    const double green = m.m[1][0] + m.m[1][1] + m.m[1][2];
    for (int row = 0; row < 3; ++row)
        for (int col = 0; col < 3; ++col) m.m[row][col] /= green;
    return m;
}

// ---------------------------------------------------------------------------
// Fixture constants (must match `engine/tests/wp3i_fixtures.py::SPEC`).
constexpr double kCm1[9] = {
    7460.0 / 1024.0, -2365.0 / 1024.0, -588.0 / 1024.0,
    -5687.0 / 1024.0, 13442.0 / 1024.0, 2474.0 / 1024.0,
    -624.0 / 1024.0, 1156.0 / 1024.0, 6584.0 / 1024.0,
};
constexpr double kCm2[9] = {
    7609.0 / 1024.0, -2365.0 / 1024.0, -588.0 / 1024.0,
    -5687.0 / 1024.0, 13442.0 / 1024.0, 2474.0 / 1024.0,
    -624.0 / 1024.0, 1156.0 / 1024.0, 6386.0 / 1024.0,
};
constexpr double kFm1[9] = {0.600, 0.300, 0.100,
                            0.200, 0.700, 0.100,
                            0.050, 0.150, 0.800};
constexpr double kFm2[9] = {0.590, 0.300, 0.110,
                            0.210, 0.690, 0.100,
                            0.060, 0.140, 0.800};

constexpr int kHsDims[3] = {6, 4, 1};
constexpr int kLookDims[3] = {5, 3, 1};
constexpr int kSrgbDims[3] = {4, 3, 2};
constexpr int kSkipDims[3] = {3, 3, 1};
constexpr int kZeroDims[3] = {3, 2, 1};

RefM ref_matrix9(const double values[9]) {
    RefM m;
    for (int i = 0; i < 3; ++i)
        for (int j = 0; j < 3; ++j) m.m[i][j] = values[i * 3 + j];
    return m;
}

double ref_fixture_table_value(int h, int s, int v, int kind, int channel) {
    const double hh = double(h), ss = double(s), vv = double(v);
    switch (kind) {
        case 0:  // hs1
            if (channel == 0) return 8.0 * std::sin((hh + 1.0) * 0.7 + ss * 0.3);
            if (channel == 1) return 0.85 + 0.05 * ss + 0.02 * hh;
            return 1.0;
        case 1:  // hs2
            if (channel == 0) return 3.0 * std::cos((hh + 1.0) * 0.9 - ss * 0.4);
            if (channel == 1) return 0.95 + 0.02 * ss;
            return 1.0;
        case 2:  // look
            if (channel == 0) return -6.0 + 3.0 * hh;
            if (channel == 1) return 1.0 + 0.02 * ss;
            return 1.0;
        case 3:  // srgb 3D
            if (channel == 0) return 10.0 * (hh - 1.5);
            if (channel == 1) return 0.9 + 0.05 * ss;
            return 0.95 + 0.05 * vv;
        case 4:  // skip
            if (channel == 0) return 5.0 * hh;
            if (channel == 1) return 1.0;
            return 1.0 + 0.1 * ss;
        default:  // zero
            if (channel == 0) return 0.0;
            if (channel == 1) return 1.0;
            return 1.0;
    }
}

// ---------------------------------------------------------------------------
// Independent HSV-table reference (design §4.6).

void ref_rgb_to_hsv(double r, double g, double b, double& h, double& s, double& v) {
    v = std::max({r, g, b});
    const double gap = v - std::min({r, g, b});
    if (gap > 0.0) {
        if (r == v) {
            h = (g - b) / gap;
            if (h < 0.0) h += 6.0;
        } else if (g == v) {
            h = 2.0 + (b - r) / gap;
        } else {
            h = 4.0 + (r - g) / gap;
        }
        s = gap / v;
    } else {
        h = 0.0;
        s = 0.0;
    }
}

void ref_hsv_to_rgb(double h, double s, double v, double& r, double& g, double& b) {
    h = std::fmod(h + 12.0, 6.0);
    const int i = int(h);
    const double f = h - i;
    const double p = v * (1.0 - s);
    const double q = v * (1.0 - s * f);
    const double t = v * (1.0 - s * (1.0 - f));
    switch (i) {
        case 0: r = v; g = t; b = p; break;
        case 1: r = q; g = v; b = p; break;
        case 2: r = p; g = v; b = t; break;
        case 3: r = p; g = q; b = v; break;
        case 4: r = t; g = p; b = v; break;
        default: r = v; g = p; b = q; break;
    }
}

double ref_srgb_encode(double v) {
    v = std::clamp(v, 0.0, 1.0);
    return v <= 0.0031308 ? 12.92 * v : 1.055 * std::pow(v, 1.0 / 2.4) - 0.055;
}

double ref_srgb_decode(double v) {
    v = std::clamp(v, 0.0, 1.0);
    return v <= 0.04045 ? v / 12.92 : std::pow((v + 0.055) / 1.055, 2.4);
}

void ref_apply_table(double& r, double& g, double& b, const std::vector<float>& data, int H,
                     int S, int V, int encoding) {
    double h = 0.0, s = 0.0, v = 0.0;
    ref_rgb_to_hsv(r, g, b, h, s, v);
    const double h_scale = H < 2 ? 0.0 : double(H) / 6.0;
    const double s_scale = double(S - 1);
    const double v_scale = double(V - 1);
    const int max_hue0 = H - 1;
    const int max_sat0 = S - 2;
    const int max_val0 = V - 2;
    const int hue_step = S;
    auto at = [&](int hi, int si, int vi) -> const float* {
        return data.data() + (std::size_t(vi) * std::size_t(H) * std::size_t(S) +
                              std::size_t(hi) * std::size_t(hue_step) + std::size_t(si)) * 3;
    };
    double hue_shift = 0.0, sat_scale = 1.0, val_scale = 1.0;
    if (V < 2) {
        const double h_scaled = h * h_scale;
        const double s_scaled = s * s_scale;
        int h0 = int(h_scaled);
        int s0 = std::min(int(s_scaled), max_sat0);
        const int h1 = (h0 >= max_hue0) ? 0 : h0 + 1;
        if (h0 >= max_hue0) h0 = max_hue0;
        const double hf1 = h_scaled - double(h0);
        const double sf1 = s_scaled - double(s0);
        const double hf0 = 1.0 - hf1;
        const double sf0 = 1.0 - sf1;
        auto blend = [&](int channel) {
            const double a = hf0 * at(h0, s0, 0)[channel] + hf1 * at(h1, s0, 0)[channel];
            const double c = hf0 * at(h0, s0 + 1, 0)[channel] + hf1 * at(h1, s0 + 1, 0)[channel];
            return sf0 * a + sf1 * c;
        };
        hue_shift = blend(0);
        sat_scale = blend(1);
        val_scale = blend(2);
        h += hue_shift * (6.0 / 360.0);
        s = std::min(s * sat_scale, 1.0);
        v = std::clamp(v * val_scale, 0.0, 1.0);
    } else {
        double v_encoded = v;
        if (encoding == 1) v_encoded = ref_srgb_encode(std::clamp(v, 0.0, 1.0));
        const double h_scaled = h * h_scale;
        const double s_scaled = s * s_scale;
        const double v_scaled = v_encoded * v_scale;
        int h0 = int(h_scaled);
        int s0 = std::min(int(s_scaled), max_sat0);
        int v0 = std::min(int(v_scaled), max_val0);
        const int h1 = (h0 >= max_hue0) ? 0 : h0 + 1;
        if (h0 >= max_hue0) h0 = max_hue0;
        const double hf1 = h_scaled - double(h0);
        const double sf1 = s_scaled - double(s0);
        const double vf1 = v_scaled - double(v0);
        const double hf0 = 1.0 - hf1;
        const double sf0 = 1.0 - sf1;
        const double vf0 = 1.0 - vf1;
        auto blend = [&](int channel) {
            const double v0v = vf0 * (hf0 * at(h0, s0, v0)[channel] + hf1 * at(h1, s0, v0)[channel]) +
                              vf1 * (hf0 * at(h0, s0, v0 + 1)[channel] +
                                     hf1 * at(h1, s0, v0 + 1)[channel]);
            const double v1v = vf0 * (hf0 * at(h0, s0 + 1, v0)[channel] +
                                      hf1 * at(h1, s0 + 1, v0)[channel]) +
                              vf1 * (hf0 * at(h0, s0 + 1, v0 + 1)[channel] +
                                     hf1 * at(h1, s0 + 1, v0 + 1)[channel]);
            return sf0 * v0v + sf1 * v1v;
        };
        hue_shift = blend(0);
        sat_scale = blend(1);
        val_scale = blend(2);
        h += hue_shift * (6.0 / 360.0);
        s = std::min(s * sat_scale, 1.0);
        v_encoded = std::clamp(v_encoded * val_scale, 0.0, 1.0);
        v = encoding == 1 ? ref_srgb_decode(v_encoded) : v_encoded;
    }
    ref_hsv_to_rgb(h, s, v, r, g, b);
}

// Applies a loaded table directly to a ProPhoto-D50 frame (t19/R-1: the
// decoder frame is already D50-referenced; no D65<->D50 bridge belongs here).
void ref_profile_pixel(double& r, double& g, double& b, const CameraProfile& profile,
                       double white_cct) {
    double rr = r, gg = g, bb = b;
    const double weight = [&] {
        const double t1 = ref_illuminant_temperature(unsigned(profile.illuminant[0]));
        const double t2 = ref_illuminant_temperature(unsigned(profile.illuminant[1]));
        if (!(t1 > 0.0) || !(t2 > 0.0) || t1 == t2 || !(white_cct > 0.0)) return 1.0;
        double low = t1, high = t2;
        const bool reverse = t1 > t2;
        if (reverse) std::swap(low, high);
        double w = 1.0;
        if (!(white_cct > low)) w = 1.0;
        else if (white_cct >= high) w = 0.0;
        else w = (1.0 / white_cct - 1.0 / high) / (1.0 / low - 1.0 / high);
        return reverse ? 1.0 - w : w;
    }();
    if (profile.hue_sat1.valid() && profile.info.hue_sat_encoding >= 0) {
        std::vector<float> table = profile.hue_sat1.data;
        if (profile.has_second && profile.hue_sat2.data.size() == table.size()) {
            for (std::size_t i = 0; i < table.size(); ++i)
                table[i] = float(weight * double(profile.hue_sat1.data[i]) +
                                 (1.0 - weight) * double(profile.hue_sat2.data[i]));
        }
        bool identity = true;
        for (std::size_t i = 0; i + 2 < table.size(); i += 3)
            if (table[i] != 0.0f || table[i + 1] != 1.0f || table[i + 2] != 1.0f) identity = false;
        if (!identity)
            ref_apply_table(rr, gg, bb, table, profile.hue_sat1.hue, profile.hue_sat1.sat,
                            profile.hue_sat1.val, profile.info.hue_sat_encoding);
    }
    if (profile.look.valid() && profile.info.look_encoding >= 0) {
        bool identity = true;
        for (std::size_t i = 0; i + 2 < profile.look.data.size(); i += 3)
            if (profile.look.data[i] != 0.0f || profile.look.data[i + 1] != 1.0f ||
                profile.look.data[i + 2] != 1.0f)
                identity = false;
        if (!identity)
            ref_apply_table(rr, gg, bb, profile.look.data, profile.look.hue, profile.look.sat,
                            profile.look.val, profile.info.look_encoding);
    }
    r = rr;
    g = gg;
    b = bb;
}

// ---------------------------------------------------------------------------
// DNG metadata checks.

spk::io::DualIlluminant dual_from(const fs::path& dir, const char* name,
                                  spk::io::RawMetadata& metadata) {
    spk::io::DecodedRaw decoded;
    std::string error;
    const auto path = dir / name;
    if (!spk::io::decode_raw_compatible(path, decoded, error)) {
        throw std::runtime_error(std::string("decode failed for ") + name + ": " + error);
    }
    metadata = std::move(decoded.metadata);
    return spk::io::dual_illuminant_from_metadata(metadata);
}

void test_dng_metadata(const fs::path& dir, spk::io::RawMetadata& dual_meta,
                       spk::io::DualIlluminant& dual) {
    dual = dual_from(dir, "dual.dng", dual_meta);
    check(dual_meta.dng_has_dual_calibration, "dual.dng: both ColorMatrix tags parsed");
    check(dual_meta.dng_calibration[0].has_color_matrix &&
              dual_meta.dng_calibration[1].has_color_matrix,
          "dual.dng: per-set has_color_matrix");
    check(dual_meta.dng_calibration[0].illuminant == 17 &&
              dual_meta.dng_calibration[1].illuminant == 21,
          "dual.dng: CalibrationIlluminant1/2 = 17/21");
    for (int i = 0; i < 9; ++i) {
        check_close(double(dual_meta.dng_calibration[0].camera_from_xyz[std::size_t(i)]),
                    kCm1[i], 1e-6, "dual.dng: CM1 element " + std::to_string(i));
        check_close(double(dual_meta.dng_calibration[1].camera_from_xyz[std::size_t(i)]),
                    kCm2[i], 1e-6, "dual.dng: CM2 element " + std::to_string(i));
    }
    check(dual.validate() == spk::io::DualCalibrationStatus::ok, "dual.dng: validate() == ok");
    check_close(dual.temperature1(), 2850.0, 0.0, "dual.dng: T1 = 2850 K");
    check_close(dual.temperature2(), 6500.0, 0.0, "dual.dng: T2 = 6500 K");

    spk::io::RawMetadata single_meta;
    const auto single = dual_from(dir, "single.dng", single_meta);
    check(!single_meta.dng_has_dual_calibration, "single.dng: no dual calibration flag");
    check(single.validate() == spk::io::DualCalibrationStatus::single_illuminant,
          "single.dng: validate() reports single_illuminant");

    spk::io::RawMetadata missing_meta;
    spk::io::DualIlluminant missing;
    bool missing_decoded = false;
    try {
        missing = dual_from(dir, "missing.dng", missing_meta);
        missing_decoded = true;
    } catch (const std::exception& e) {
        // A DNG with no ColorMatrix at all cannot even be converted by LibRaw;
        // that must be an explicit decode error, never a silent identity.
        check(std::string(e.what()).find("three-channel camera-to-ProPhoto") !=
                  std::string::npos,
              "missing.dng: decode fails explicitly (no silent identity path)");
    }
    if (missing_decoded) {
        check(!missing_meta.dng_calibration[0].has_color_matrix &&
                  !missing_meta.dng_calibration[1].has_color_matrix,
              "missing.dng: both ColorMatrix tags absent");
    }
    check(missing.validate() == spk::io::DualCalibrationStatus::single_illuminant,
          "missing.dng: explicit single_illuminant result");

    spk::io::RawMetadata equal_meta;
    const auto equal = dual_from(dir, "equal.dng", equal_meta);
    check(equal.validate() == spk::io::DualCalibrationStatus::equal_illuminant_temperatures,
          "equal.dng: equal illuminant temperatures rejected explicitly");

    spk::io::RawMetadata unknown_meta;
    const auto unknown = dual_from(dir, "unknown.dng", unknown_meta);
    check(unknown.validate() == spk::io::DualCalibrationStatus::unknown_illuminant,
          "unknown.dng: unknown illuminant rejected explicitly");

    spk::io::RawMetadata singular_meta;
    const auto singular = dual_from(dir, "singular.dng", singular_meta);
    check(singular.validate() == spk::io::DualCalibrationStatus::singular_matrix,
          "singular.dng: singular ColorMatrix rejected explicitly");

    spk::io::RawMetadata cal_meta;
    const auto cal = dual_from(dir, "cal_nonidentity.dng", cal_meta);
    check(cal.validate() == spk::io::DualCalibrationStatus::non_identity_camera_calibration,
          "cal_nonidentity.dng: non-identity CameraCalibration rejected");

    spk::io::RawMetadata ab_meta;
    const auto ab = dual_from(dir, "ab_nonidentity.dng", ab_meta);
    check(ab.validate() == spk::io::DualCalibrationStatus::non_identity_analog_balance,
          "ab_nonidentity.dng: non-identity AnalogBalance rejected");

    // A DNG that omits the optional CameraCalibration tags (the DNG default is
    // identity). During decode LibRaw fills the identity, so the dual path is
    // usable; the probe-time snapshot (pre-unpack) reports otherwise, which the
    // host IPC script records as finding V-1.
    spk::io::RawMetadata no_cal_meta;
    const auto no_cal = dual_from(dir, "no_calibration.dng", no_cal_meta);
    const auto no_cal_status = no_cal.validate();
    check(!no_cal_meta.dng_calibration[0].has_camera_calibration,
          "no_calibration.dng: CameraCalibration tag absent");
    check(no_cal_status == spk::io::DualCalibrationStatus::ok,
          "no_calibration.dng: decoded metadata defaults the optional "
          "CameraCalibration to identity");
    std::cout << "note: no_calibration.dng validate() = " << int(no_cal_status) << "\n";
}

void test_weight(const spk::io::DualIlluminant& dual) {
    struct Case {
        double t1, t2, white, expected;
        bool interpolatable;
    } cases[] = {
        {2850.0, 6500.0, 2850.0, 1.0, true},
        {2850.0, 6500.0, 6500.0, 0.0, true},
        {2850.0, 6500.0, 5000.0, -1.0, true},   // computed below
        {6500.0, 2850.0, 2850.0, 0.0, true},
        {6500.0, 2850.0, 6500.0, 1.0, true},
        {2850.0, 2850.0, 5000.0, 1.0, false},
        {0.0, 6500.0, 5000.0, 1.0, false},
    };
    for (auto c : cases) {
        const auto ref = ref_weight(c.t1, c.t2, c.white);
        const auto got = spk::io::illuminant_weight(c.t1, c.t2, c.white);
        check_close(got.g, ref.g, 1e-15,
                    "illuminant_weight g at " + std::to_string(int(c.white)));
        check(got.interpolatable == ref.interpolatable,
              "illuminant_weight interpolatable at " + std::to_string(int(c.white)));
    }
    // The 5000 K hand value from the reciprocal-temperature formula.
    const double hand = (1.0 / 5000.0 - 1.0 / 6500.0) / (1.0 / 2850.0 - 1.0 / 6500.0);
    check_close(spk::io::illuminant_weight(2850.0, 6500.0, 5000.0).g, hand, 1e-15,
                "illuminant_weight g at 5000 K equals the hand value");
    (void)dual;
}

void test_spec_and_gain(const fs::path& dir, const spk::io::DualIlluminant& dual,
                        const spk::io::RawMetadata& dual_meta) {
    // The reference must start from exactly the float values LibRaw stored.
    const RefM cm1 = ref_from_float(dual_meta.dng_calibration[0].camera_from_xyz);
    const RefM cm2 = ref_from_float(dual_meta.dng_calibration[1].camera_from_xyz);
    for (const auto& white : {std::array<double, 2>{kPcsX, kPcsY},
                              std::array<double, 2>{0.3127, 0.3290},
                              std::array<double, 2>{0.4000, 0.4000}}) {
        const spk::io::XyCoord xy{white[0], white[1]};
        const auto got = dual.spec_for_white(xy);
        const auto w = ref_weight(2850.0, 6500.0, spk::io::xy_temperature_k(xy));
        RefM interpolated;
        for (int i = 0; i < 3; ++i)
            for (int j = 0; j < 3; ++j)
                interpolated.m[i][j] = w.g * cm1.m[i][j] + (1.0 - w.g) * cm2.m[i][j];
        const RefSpec ref = ref_spec(interpolated, ref_identity(), false, true, xy.x, xy.y);
        check(got.valid && ref.valid, "spec_for_white valid");
        check_close(got.weight_g, w.g, 1e-15, "spec_for_white weight_g");
        check_close(ref_max_abs_diff(ref_from_product(got.camera_from_xyz), interpolated), 0.0,
                    1e-15, "spec camera_from_xyz is the independent interpolation");
        check_close(ref_max_abs_diff(ref_from_product(got.pcs_from_camera), ref.pcs), 0.0,
                    1e-12, "spec pcs_from_camera matches the reference SetWhiteXY");
        for (int c = 0; c < 3; ++c)
            check_close(got.camera_white[std::size_t(c)], ref.camera_white[std::size_t(c)],
                        1e-12, "spec camera_white channel " + std::to_string(c));
    }

    // ForwardMatrix branch: parsed fixture must reduce to the reference.
    spk::io::RawMetadata forward_meta;
    const auto forward = dual_from(dir, "forward.dng", forward_meta);
    const spk::io::XyCoord d65{0.3127, 0.3290};
    const auto got = forward.spec_for_white(d65);
    const RefM fm1 = ref_from_float(forward_meta.dng_calibration[0].xyz_from_camera);
    const RefM fm2 = ref_from_float(forward_meta.dng_calibration[1].xyz_from_camera);
    const auto w = ref_weight(2850.0, 6500.0, spk::io::xy_temperature_k(d65));
    RefM fm_interpolated;
    for (int i = 0; i < 3; ++i)
        for (int j = 0; j < 3; ++j)
            fm_interpolated.m[i][j] = w.g * fm1.m[i][j] + (1.0 - w.g) * fm2.m[i][j];
    const RefM cm_interpolated = [&] {
        RefM out;
        for (int i = 0; i < 3; ++i)
            for (int j = 0; j < 3; ++j)
                out.m[i][j] = w.g * cm1.m[i][j] + (1.0 - w.g) * cm2.m[i][j];
        return out;
    }();
    const RefSpec ref = ref_spec(cm_interpolated, fm_interpolated, true, false, d65.x, d65.y);
    check(got.valid && got.used_forward_matrix, "forward.dng: FM branch selected");
    check_close(ref_max_abs_diff(ref_from_product(got.pcs_from_camera), ref.pcs), 0.0, 1e-12,
                "forward.dng: CameraToPCS matches the reference FM construction");

    // G = identity when both calibrations are equal (the same-matrix fixture).
    spk::io::RawMetadata same_meta;
    const auto same = dual_from(dir, "same_matrix.dng", same_meta);
    check(same.validate() == spk::io::DualCalibrationStatus::ok,
          "same_matrix.dng: two distinct illuminants, equal matrices -> ok");
    const spk::io::CalibrationSet cal1 = same.calibrations[0];
    const spk::Mat3 m_old = spk::io::dng_prophoto_from_camera(cal1, d65);
    spk::io::ProPhotoGain gain;
    std::string error;
    const bool ok = spk::io::prophoto_gain(same, d65, m_old, gain, error);
    check(ok, "same_matrix.dng: prophoto_gain succeeds: " + error);
    const RefM gmat = ref_from_product(gain.prophoto_from_prophoto);
    check_close(ref_max_abs_diff(gmat, ref_identity()), 0.0, 1e-12,
                "CM1==CM2 (same_matrix): float64 |G - I| <= 1e-12");
    // Float32 marshalling.
    const auto floats = spk::io::matrix_to_row_major(gain.prophoto_from_prophoto);
    for (int i = 0; i < 3; ++i)
        for (int j = 0; j < 3; ++j) {
            const double expected = i == j ? 1.0 : 0.0;
            check_close(double(floats[std::size_t(i) * 3 + std::size_t(j)]), expected, 1e-6,
                        "CM1==CM2: float32 marshalled G element " + std::to_string(i) + "," +
                            std::to_string(j));
        }
    const auto neutral_old = ref_apply(ref_from_product(m_old), {1.0, 1.0, 1.0});
    const auto neutral_new = ref_apply(gmat, neutral_old);
    check_close(neutral_new[1], neutral_old[1], 1e-12,
                "CM1==CM2: neutral green level unchanged by G");

    // s direction and same normalisation, with the genuinely dual fixture.
    // At the D65 calibration endpoint the interpolated matrix is ColorMatrix2,
    // i.e. exactly the branch LibRaw selected, so a same-construction M_old
    // must make G the identity.
    const spk::io::CalibrationSet cc2 = dual.calibrations[1];
    const spk::Mat3 old_dual = spk::io::dng_prophoto_from_camera(cc2, d65);
    spk::io::ProPhotoGain dual_gain;
    check(spk::io::prophoto_gain(dual, d65, old_dual, dual_gain, error),
          "dual.dng: prophoto_gain succeeds: " + error);
    const RefM old_ref = ref_from_product(old_dual);
    const RefM new_unnorm = [&] {
        const RefSpec ref = ref_spec(cm2, ref_identity(), false, true, d65.x, d65.y);
        return ref_mul(ref_mul(ref_prophoto_from_xyz_dng(), ref.pcs),
                       ref_diag(ref.camera_white[0], ref.camera_white[1], ref.camera_white[2]));
    }();
    const auto new_neutral = ref_apply(new_unnorm, {1.0, 1.0, 1.0});
    const auto old_neutral = ref_apply(old_ref, {1.0, 1.0, 1.0});
    const double s_ref = old_neutral[1] / new_neutral[1];
    check_close(dual_gain.scale, s_ref, 1e-12,
                "s = [M_old*n]_g / [M_unnorm*n]_g (the fixed direction)");
    const RefM m_new_ref = ref_mul(ref_diag(s_ref, s_ref, s_ref), new_unnorm);
    check_close(ref_max_abs_diff(ref_from_product(dual_gain.camera_to_prophoto), m_new_ref),
                0.0, 1e-12, "M_new = s * M_unnorm matches the reference");
    check_close(ref_max_abs_diff(ref_from_product(dual_gain.prophoto_from_prophoto),
                                 ref_mul(m_new_ref, ref_inv(old_ref))),
                0.0, 1e-12, "G = M_new * M_old^-1 matches the reference");
    const auto g_neutral = ref_apply(ref_from_product(dual_gain.prophoto_from_prophoto),
                                     old_neutral);
    check_close(g_neutral[1], old_neutral[1], 1e-12,
                "dual.dng: neutral green invariant [G*M_old*n]_g == [M_old*n]_g");

    // t19 §3.6/R-2: a warm as-shot white (A) differs from the branch's
    // calibration white (D65). M_old stays at D65; M_unnorm uses the frame
    // white; the gain must be a genuine white-point correction, not I.
    spk::io::RawMetadata warm_meta;
    const auto warm = dual_from(dir, "dual_warm.dng", warm_meta);
    check(warm.validate() == spk::io::DualCalibrationStatus::ok,
          "dual_warm.dng: validate() == ok");
    const spk::io::XyCoord white_a{0.44757, 0.40745};
    const spk::Mat3 warm_old = spk::io::dng_prophoto_from_camera(warm.calibrations[1], d65);
    spk::io::ProPhotoGain warm_gain;
    check(spk::io::prophoto_gain(warm, white_a, warm_old, warm_gain, error),
          "dual_warm.dng: prophoto_gain at the frame white succeeds: " + error);
    const RefM warm_old_ref = ref_from_product(warm_old);
    const RefM warm_unnorm = [&] {
        // CM(g) at the warm frame white, then Q * PCSfromCamera(A) * diag(cw).
        const auto weight = ref_weight(2850.0, 6500.0, spk::io::xy_temperature_k(white_a));
        RefM cm = cm1;
        for (int i = 0; i < 3; ++i)
            for (int j = 0; j < 3; ++j)
                cm.m[i][j] = weight.g * cm1.m[i][j] + (1.0 - weight.g) * cm2.m[i][j];
        const RefSpec ref = ref_spec(cm, ref_identity(), false, true, white_a.x, white_a.y);
        return ref_mul(ref_mul(ref_prophoto_from_xyz_dng(), ref.pcs),
                       ref_diag(ref.camera_white[0], ref.camera_white[1], ref.camera_white[2]));
    }();
    const auto warm_new_neutral = ref_apply(warm_unnorm, {1.0, 1.0, 1.0});
    const auto warm_old_neutral = ref_apply(warm_old_ref, {1.0, 1.0, 1.0});
    const double warm_s = warm_old_neutral[1] / warm_new_neutral[1];
    check_close(warm_gain.scale, warm_s, 1e-12,
                "dual_warm: s uses the frame white in M_unnorm and the branch white in M_old");
    const RefM warm_new = ref_mul(ref_diag(warm_s, warm_s, warm_s), warm_unnorm);
    check_close(ref_max_abs_diff(ref_from_product(warm_gain.camera_to_prophoto), warm_new),
                0.0, 1e-12, "dual_warm: M_new matches the frame-white reference");
    const RefM warm_g = ref_mul(warm_new, ref_inv(warm_old_ref));
    check_close(ref_max_abs_diff(ref_from_product(warm_gain.prophoto_from_prophoto), warm_g),
                0.0, 1e-12, "dual_warm: G matches the independent reference");
    check(ref_max_abs_diff(warm_g, ref_identity()) > 1e-3,
          "dual_warm: frame white != calibration white => G is not the identity");
    const auto warm_out_neutral = ref_apply(warm_g, warm_old_neutral);
    check_close(warm_out_neutral[1], warm_old_neutral[1], 1e-12,
                "dual_warm: neutral green invariant still holds");
}

// ---------------------------------------------------------------------------
// t19/R-1: the bridge is the identity, and the decoder frame domain is the
// D50-referenced ProPhoto that LibRaw's `prophoto_rgb` produces.
void test_bridge() {
    std::array<double, 9> to_d50{}, to_d65{};
    spkhost::profile_bridge_matrices(to_d50, to_d65);
    const RefM bridge_d50 = ref_from_double(to_d50);
    const RefM bridge_d65 = ref_from_double(to_d65);
    check_close(ref_max_abs_diff(bridge_d50, ref_identity()), 0.0, 1e-12,
                "profile_bridge_matrices(to_d50) is the identity (t19)");
    check_close(ref_max_abs_diff(bridge_d65, ref_identity()), 0.0, 1e-12,
                "profile_bridge_matrices(to_d65) is the identity (t19)");

    // Frame-domain identity (design §4.8/§9.1 ⑥): prophoto_rgb must equal
    // M_50^-1 * B(D65->D50) * M_sRGB within 3e-5.
    RefM libraw;
    libraw.m[0][0] = 0.529317; libraw.m[0][1] = 0.330092; libraw.m[0][2] = 0.140588;
    libraw.m[1][0] = 0.098368; libraw.m[1][1] = 0.873465; libraw.m[1][2] = 0.028169;
    libraw.m[2][0] = 0.016879; libraw.m[2][1] = 0.117663; libraw.m[2][2] = 0.865457;
    for (int row = 0; row < 3; ++row) {
        const double sum = libraw.m[row][0] + libraw.m[row][1] + libraw.m[row][2];
        check_close(sum, 1.0, 1e-5,
                    "prophoto_rgb row " + std::to_string(row) + " sums to 1");
    }
    const RefM bradford = ref_bradford();
    const auto w1 = ref_apply(bradford, {0.95047, 1.0, 1.08883});
    const auto w2 = ref_apply(bradford, {0.96422, 1.0, 0.82521});
    const RefM b = ref_mul(ref_mul(ref_inv(bradford),
                                   ref_diag(w2[0] / w1[0], w2[1] / w1[1], w2[2] / w1[2])),
                           bradford);
    const RefM m_srgb = [] {
        RefM m;
        m.m[0][0] = 0.4124564; m.m[0][1] = 0.3575761; m.m[0][2] = 0.1804375;
        m.m[1][0] = 0.2126729; m.m[1][1] = 0.7151522; m.m[1][2] = 0.0721750;
        m.m[2][0] = 0.0193339; m.m[2][1] = 0.1191920; m.m[2][2] = 0.9503041;
        return m;
    }();
    const RefM frame_domain = ref_mul(ref_mul(ref_prophoto_from_xyz(), b), m_srgb);
    check_close(ref_max_abs_diff(frame_domain, libraw), 0.0, 3e-5,
                "frame domain: prophoto_rgb == M50^-1 * B(D65->D50) * M_sRGB (<=3e-5)");
}

// ---------------------------------------------------------------------------
// Adobe camera profile (.dcp) checks.

FloatImage make_image(const std::vector<std::array<float, 3>>& pixels) {
    FloatImage image;
    image.width = std::uint32_t(pixels.size());
    image.height = 1;
    image.rgb.clear();
    for (const auto& p : pixels) {
        image.rgb.push_back(p[0]);
        image.rgb.push_back(p[1]);
        image.rgb.push_back(p[2]);
    }
    return image;
}

std::vector<std::array<float, 3>> sample_pixels() {
    return {{{0.30f, 0.20f, 0.10f}}, {{0.80f, 0.40f, 0.20f}}, {{0.10f, 0.50f, 0.30f}},
            {{0.20f, 0.30f, 0.70f}}, {{0.95f, 0.85f, 0.70f}}, {{0.05f, 0.05f, 0.05f}},
            {{1.00f, 1.00f, 1.00f}}, {{0.50f, 0.50f, 0.50f}}};
}

bool load(const fs::path& dir, const char* name, CameraProfile& profile, std::string& error) {
    profile = CameraProfile{};
    return spkhost::load_camera_profile(dir / name, /*embedded=*/false,
                                        /*metadata_only=*/false, profile, error);
}

void test_profile_application(const fs::path& dir, const char* name, double white_cct,
                              bool expect_applied) {
    CameraProfile profile;
    std::string error;
    check(load(dir, name, profile, error), std::string(name) + " loads: " + error);
    auto image = make_image(sample_pixels());
    auto reference = image;
    for (std::size_t p = 0; p < reference.rgb.size(); p += 3) {
        double r = reference.rgb[p], g = reference.rgb[p + 1], b = reference.rgb[p + 2];
        ref_profile_pixel(r, g, b, profile, white_cct);
        reference.rgb[p] = float(r);
        reference.rgb[p + 1] = float(g);
        reference.rgb[p + 2] = float(b);
    }
    const bool ok = spkhost::apply_camera_profile(image, profile, white_cct);
    check(ok, std::string(name) + " applies");
    check(profile.info.applied == expect_applied,
          std::string(name) + " applied flag matches the reference expectation");
    if (expect_applied) {
        for (std::size_t i = 0; i < image.rgb.size(); ++i) {
            check_close(image.rgb[i], reference.rgb[i], 1e-4,
                        std::string(name) + " pixel " + std::to_string(i) +
                            " matches the independent reference");
        }
    }
}

void test_profiles(const fs::path& dir) {
    test_profile_application(dir, "hs.dcp", 5000.0, true);
    test_profile_application(dir, "look.dcp", 5000.0, true);
    test_profile_application(dir, "srgb3d.dcp", 5000.0, true);

    // t19 §4.8/§9.1 ⑦: a saturated pixel must match the direct §4.6 table
    // reference to 1e-6. This is the check the neutral-only invariants missed:
    // a residual D65->D50 bridge moves (0.6, 0.2, 0.1) by far more than 1e-6.
    {
        CameraProfile profile;
        std::string error;
        check(load(dir, "hs.dcp", profile, error), "saturated: hs.dcp loads: " + error);
        auto image = make_image({{0.6f, 0.2f, 0.1f}});
        auto direct = image;
        for (std::size_t p = 0; p < direct.rgb.size(); p += 3) {
            double r = direct.rgb[p], g = direct.rgb[p + 1], b = direct.rgb[p + 2];
            ref_profile_pixel(r, g, b, profile, 5000.0);
            direct.rgb[p] = float(r);
            direct.rgb[p + 1] = float(g);
            direct.rgb[p + 2] = float(b);
        }
        check(spkhost::apply_camera_profile(image, profile, 5000.0),
              "saturated: apply_camera_profile succeeds");
        double worst = 0.0;
        for (std::size_t i = 0; i < image.rgb.size(); ++i)
            worst = std::max(worst, std::fabs(double(image.rgb[i] - direct.rgb[i])));
        check_close(worst, 0.0, 1e-6,
                    "saturated (0.6,0.2,0.1): host == direct §4.6 table reference");
        // Sensitivity proof: the obsolete bridge reference moves that pixel by
        // a lot, so this check is not a tautology.
        const RefM old_bridge = ref_bridge();
        const auto bridged = ref_apply(old_bridge, {0.6, 0.2, 0.1});
        double rr = bridged[0], gg = bridged[1], bb = bridged[2];
        ref_apply_table(rr, gg, bb, profile.hue_sat1.data, profile.hue_sat1.hue,
                        profile.hue_sat1.sat, profile.hue_sat1.val,
                        profile.info.hue_sat_encoding);
        const auto via_old = ref_apply(ref_inv(old_bridge), {rr, gg, bb});
        double separation = 0.0;
        for (int c = 0; c < 3; ++c)
            separation = std::max(separation,
                                  std::fabs(via_old[std::size_t(c)] - double(direct.rgb[std::size_t(c)])));
        check(separation > 1e-3,
              "saturated check would go red if the old 3x3 bridge returned "
              "(separation " + std::to_string(separation) + ")");
        std::cout << "note: saturated dcp direct-reference max delta = " << worst
                  << ", old-bridge separation = " << separation << "\n";
    }

    // Two-table interpolation: same g as the camera matrices.
    {
        CameraProfile profile;
        std::string error;
        check(load(dir, "hs2.dcp", profile, error), "hs2.dcp loads: " + error);
        check(profile.has_second && profile.hue_sat2.data.size() == profile.hue_sat1.data.size(),
              "hs2.dcp: second HueSatMap table read");
        auto image = make_image({{0.8f, 0.4f, 0.2f}});
        auto reference = image;
        for (std::size_t p = 0; p < reference.rgb.size(); p += 3) {
            double r = reference.rgb[p], g = reference.rgb[p + 1], b = reference.rgb[p + 2];
            ref_profile_pixel(r, g, b, profile, 5000.0);
            reference.rgb[p] = float(r);
            reference.rgb[p + 1] = float(g);
            reference.rgb[p + 2] = float(b);
        }
        check(spkhost::apply_camera_profile(image, profile, 5000.0), "hs2.dcp applies");
        check_close(profile.info.weight_g,
                    ref_weight(6500.0, 2850.0, 5000.0).g, 1e-12,
                    "hs2.dcp: weight g uses the inverse-temperature formula");
        for (std::size_t i = 0; i < image.rgb.size(); ++i)
            check_close(image.rgb[i], reference.rgb[i], 1e-4,
                        "hs2.dcp: interpolated table pixel " + std::to_string(i));
    }

    // skipSat0: the file omits the sat=0 row; loader must synthesise it.
    {
        CameraProfile profile;
        std::string error;
        check(load(dir, "skipsat0.dcp", profile, error), "skipsat0.dcp loads: " + error);
        check(profile.hue_sat1.valid() && profile.hue_sat1.hue == kSkipDims[0] &&
                  profile.hue_sat1.sat == kSkipDims[1] && profile.hue_sat1.val == kSkipDims[2],
              "skipsat0.dcp: dims restored");
        check(profile.hue_sat1.data.size() ==
                  std::size_t(kSkipDims[0] * kSkipDims[1] * kSkipDims[2] * 3),
              "skipsat0.dcp: sat=0 row synthesised to H*S*V*3");
        for (int v = 0; v < kSkipDims[2]; ++v)
            for (int h = 0; h < kSkipDims[0]; ++h)
                for (int s = 0; s < kSkipDims[1]; ++s)
                    for (int c = 0; c < 3; ++c) {
                        const double expected = s == 0 && c == 2
                                                    ? 1.0
                                                    : ref_fixture_table_value(h, s == 0 ? 1 : s, v,
                                                                              4, c);
                        const std::size_t at = ((std::size_t(v) * kSkipDims[0] + h) *
                                                   kSkipDims[1] + s) * 3 + c;
                        check_close(profile.hue_sat1.data[at], expected, 1e-6,
                                    "skipsat0.dcp: reconstructed entry");
                    }
        test_profile_application(dir, "skipsat0.dcp", 5000.0, true);
    }

    // Identity table: structural skip, byte-identical pixels.
    {
        CameraProfile profile;
        std::string error;
        check(load(dir, "zero.dcp", profile, error), "zero.dcp loads: " + error);
        auto image = make_image(sample_pixels());
        const auto original = image;
        check(spkhost::apply_camera_profile(image, profile, 5000.0), "zero.dcp applies");
        check(!profile.info.applied, "zero.dcp: all-identity table is structurally skipped");
        check(std::memcmp(image.rgb.data(), original.rgb.data(),
                          image.rgb.size() * sizeof(float)) == 0,
              "zero.dcp: skipped table leaves pixels byte-identical");
    }

    // A value-only table on a neutral pixel: the bridge must keep s = 0.
    {
        CameraProfile profile;
        std::string error;
        check(load(dir, "val_only.dcp", profile, error), "val_only.dcp loads: " + error);
        auto image = make_image({{{1.0f, 1.0f, 1.0f}}});
        check(spkhost::apply_camera_profile(image, profile, 5000.0), "val_only.dcp applies");
        check(profile.info.applied, "val_only.dcp: value scale changes the pixel");
        double h = 0.0, s = 0.0, v = 0.0;
        ref_rgb_to_hsv(image.rgb[0], image.rgb[1], image.rgb[2], h, s, v);
        check_close(s, 0.0, 1e-6,
                    "A neutral pixel stays neutral through the D65->D50 bridge + table");
        check_close(image.rgb[0], image.rgb[1], 1e-6, "val_only neutral R == G");
        check_close(image.rgb[1], image.rgb[2], 1e-6, "val_only neutral G == B");
    }

    // Failures and explicit degradation.
    {
        CameraProfile profile;
        std::string error;
        check(!load(dir, "bad_dims.dcp", profile, error),
              "bad_dims.dcp: count/dims mismatch is rejected");
        check(!error.empty(), "bad_dims.dcp: error message is not empty");
        check(!load(dir, "nan.dcp", profile, error), "nan.dcp: NaN table is rejected");
        std::string code, message;
        check(!spkhost::check_profile_file((dir / "not_tiff.dcp").string(), code, message),
              "not_tiff.dcp: non-TIFF rejected");
        std::cout << "note: non-TIFF camera profile error_code = " << code << "\n";
        check(!spkhost::load_camera_profile(dir / "plain_tiff_no_dng.dcp",
                                             /*embedded=*/true, /*metadata_only=*/false, profile,
                                             error),
              "plain_tiff_no_dng.dcp: embedded profile requires a DNG");
        check(load(dir, "tone_only.dcp", profile, error), "tone_only.dcp loads");
        auto image = make_image(sample_pixels());
        check(spkhost::apply_camera_profile(image, profile, 5000.0), "tone_only.dcp applies");
        check(!profile.info.applied, "tone_only.dcp: unsupported tags are not applied");
        check(profile.info.reason == "no hue/sat or look table",
              "tone_only.dcp: explicit 'no hue/sat or look table' reason");
        bool lists_ignored = false;
        for (const auto& name : profile.info.ignored)
            if (name == "ProfileToneCurve") lists_ignored = true;
        check(lists_ignored, "tone_only.dcp: ProfileToneCurve listed in ignored[]");
    }
}

// ---------------------------------------------------------------------------
// DNG opcode checks.

std::vector<std::uint8_t> list_bytes(const std::vector<std::pair<std::uint32_t, std::vector<std::uint8_t>>>& ops,
                                     const std::vector<std::uint32_t>& flags = {}) {
    std::vector<std::uint8_t> out;
    auto put32 = [&](std::uint32_t v) {
        out.push_back(std::uint8_t(v >> 24));
        out.push_back(std::uint8_t(v >> 16));
        out.push_back(std::uint8_t(v >> 8));
        out.push_back(std::uint8_t(v));
    };
    put32(std::uint32_t(ops.size()));
    for (std::size_t i = 0; i < ops.size(); ++i) {
        put32(ops[i].first);
        put32(0x01030000u);
        put32(i < flags.size() ? flags[i] : 0u);
        put32(std::uint32_t(ops[i].second.size()));
        out.insert(out.end(), ops[i].second.begin(), ops[i].second.end());
    }
    return out;
}

std::vector<std::uint8_t> warp_bytes() {
    std::vector<std::uint8_t> out;
    auto put32 = [&](std::uint32_t v) {
        out.push_back(std::uint8_t(v >> 24));
        out.push_back(std::uint8_t(v >> 16));
        out.push_back(std::uint8_t(v >> 8));
        out.push_back(std::uint8_t(v));
    };
    auto put64 = [&](double d) {
        std::uint64_t bits = 0;
        std::memcpy(&bits, &d, sizeof bits);
        for (int i = 7; i >= 0; --i) out.push_back(std::uint8_t(bits >> (8 * i)));
    };
    put32(1);                       // planes
    for (double k : {1.0, -0.08, 0.02, 0.0}) put64(k);
    put64(0.0);
    put64(0.0);                     // tangential
    put64(0.5);
    put64(0.5);
    return out;
}

std::vector<std::uint8_t> vignette_bytes(double k0 = 0.35, double k1 = -0.08) {
    std::vector<std::uint8_t> out;
    auto put64 = [&](double d) {
        std::uint64_t bits = 0;
        std::memcpy(&bits, &d, sizeof bits);
        for (int i = 7; i >= 0; --i) out.push_back(std::uint8_t(bits >> (8 * i)));
    };
    for (double k : {k0, k1, 0.02, 0.0, 0.0}) put64(k);
    put64(0.5);
    put64(0.5);
    return out;
}

OpcodeList parse_list(const std::vector<std::uint8_t>& bytes, LensOpcodeInfo& info,
                      bool metadata_only = false) {
    OpcodeListBytes lists[3]{};
    lists[2] = {bytes.data(), bytes.size()};
    OpcodeList parsed;
    std::string error;
    const bool ok = spkhost::parse_opcode_lists({lists[0], lists[1], lists[2]}, metadata_only,
                                                 info, parsed, error);
    check(ok, "opcode list parses" + (error.empty() ? "" : (": " + error)));
    return parsed;
}

FloatImage warp_image() {
    // A linear RGB ramp: a bicubic resample reproduces an affine field exactly,
    // so the expected warped image is available without re-implementing the
    // resampling kernel.
    FloatImage image;
    image.width = 41;
    image.height = 37;
    image.rgb.resize(std::size_t(image.width) * image.height * 3);
    for (std::uint32_t y = 0; y < image.height; ++y)
        for (std::uint32_t x = 0; x < image.width; ++x)
            for (int c = 0; c < 3; ++c)
                image.rgb[(std::size_t(y) * image.width + x) * 3 + std::size_t(c)] =
                    float(0.10 + 0.003 * double(x) + 0.002 * double(y) + 0.01 * double(c));
    return image;
}

void test_opcodes(const fs::path& dir) {
    // Parse the opcode lists that LibRaw captured from the DNG itself.
    spk::io::RawMetadata meta;
    spk::io::DualIlluminant dual;
    dual = dual_from(dir, "opcodes.dng", meta);
    (void)dual;
    std::array<OpcodeListBytes, 3> lists{};
    for (int i = 0; i < 3; ++i)
        lists[std::size_t(i)] = {meta.dng_opcode_lists[std::size_t(i)].data(),
                                 meta.dng_opcode_lists[std::size_t(i)].size()};
    LensOpcodeInfo info;
    OpcodeList parsed;
    std::string error;
    check(spkhost::parse_opcode_lists(lists, false, info, parsed, error),
          "opcodes.dng: lists parse: " + error);
    check(info.present, "opcodes.dng: present = true");
    check(info.lists[0] == 1 && info.lists[1] == 0 && info.lists[2] == 3,
          "opcodes.dng: list entry counts {1:1, 2:0, 3:3}");
    check(parsed.warps.size() == 1 && parsed.vignettes.size() == 1,
          "opcodes.dng: one warp + one vignette retained");
    check(parsed.warps[0].radial[0][0] == 1.0 && parsed.warps[0].radial[0][1] == -0.08 &&
              parsed.warps[0].radial[0][2] == 0.02 && parsed.warps[0].radial[0][3] == 0.0,
          "opcodes.dng: warp radial coefficients");
    check(parsed.vignettes[0].k[0] == 0.35 && parsed.vignettes[0].k[1] == -0.08,
          "opcodes.dng: vignette coefficients");
    check(info.skipped_optional == std::vector<std::uint32_t>{9},
          "opcodes.dng: optional GainMap(9) is skipped and reported");
    check(!info.applied, "opcodes.dng: parsing does not claim application");

    // OpcodeList1 is reported but never applied.
    {
        LensOpcodeInfo one_info;
        OpcodeList one;
        OpcodeListBytes one_lists[3]{};
        one_lists[0] = {lists[0].data, lists[0].size};
        check(spkhost::parse_opcode_lists({one_lists[0], one_lists[1], one_lists[2]}, false,
                                          one_info, one, error),
              "OpcodeList1-only file parses");
        check(one_info.present && one_info.lists[0] == 1 && one.warps.empty(),
              "OpcodeList1 reported, payload not applied");
    }

    // Vignette: independent analytic gain, including the min(., 1) clamp.
    {
        const auto bytes = list_bytes({{3, vignette_bytes()}});
        LensOpcodeInfo vinfo;
        const OpcodeList vlist = parse_list(bytes, vinfo);
        FloatImage image;
        image.width = 9;
        image.height = 7;
        image.rgb.assign(std::size_t(image.width) * image.height * 3, 0.4f);
        const double aspect = 1.0;
        const double psv = 1.0 / aspect;
        const double ch = 0.5 * double(image.width);
        const double cv = 0.5 * double(image.height);
        const double max_radius =
            std::hypot(std::max(std::fabs(cv), std::fabs(cv - double(image.height))) * psv,
                       std::max(std::fabs(ch), std::fabs(ch - double(image.width))));
        check(spkhost::apply_lens_opcodes(image, 0, aspect, vlist, vinfo, error),
              "vignette-only list applies: " + error);
        check(vinfo.applied_ids == std::vector<std::uint32_t>{3},
              "vignette-only: applied_ids = [3]");
        for (std::uint32_t y = 0; y < image.height; ++y)
            for (std::uint32_t x = 0; x < image.width; ++x) {
                const double nh = (double(x) + 0.5 - ch) / max_radius;
                const double nv = ((double(y) + 0.5 - cv) * psv) / max_radius;
                double t = std::clamp(nh * nh + nv * nv, 0.0, 1.0);
                double sum = 0.0;
                const double k[5] = {0.35, -0.08, 0.02, 0.0, 0.0};
                for (int i = 4; i >= 0; --i) sum = t * (k[i] + sum);
                const double expected = std::min(0.4 * (1.0 + sum), 1.0);
                const std::size_t at = (std::size_t(y) * image.width + x) * 3;
                for (int c = 0; c < 3; ++c)
                    check_close(image.rgb[at + std::size_t(c)], expected, 1e-4,
                                "vignette analytic gain at " + std::to_string(x) + "," +
                                    std::to_string(y));
            }
        // Corner r^2 == 1 (by construction), centre gain == 1.
        FloatImage centre;
        centre.width = 9;
        centre.height = 7;
        centre.rgb = image.rgb;   // only used for a shape sanity check below
    }

    // Warp: analytic source coordinate on an affine image.
    {
        const auto bytes = list_bytes({{1, warp_bytes()}});
        LensOpcodeInfo winfo;
        const OpcodeList wlist = parse_list(bytes, winfo);
        FloatImage image = warp_image();
        const FloatImage original = image;
        check(spkhost::apply_lens_opcodes(image, 0, 1.0, wlist, winfo, error),
              "warp-only list applies: " + error);
        check(winfo.applied_ids == std::vector<std::uint32_t>{1},
              "warp-only: applied_ids = [1]");
        const double ch = 0.5 * double(image.width);
        const double cv = 0.5 * double(image.height);
        const double psv = 1.0;
        const double norm_radius =
            std::hypot(std::max(std::fabs(cv), std::fabs(cv - double(image.height))) * psv,
                       std::max(std::fabs(ch), std::fabs(ch - double(image.width))));
        int checked = 0;
        for (std::uint32_t y = 0; y < image.height; ++y)
            for (std::uint32_t x = 0; x < image.width; ++x) {
                const double dx = double(x) - ch;
                const double dy = double(y) - cv;
                const double dh = dx / norm_radius;
                const double dv = dy / norm_radius * psv;
                const double rr = std::min(dh * dh + dv * dv, 1.0);
                const double ratio = 1.0 + rr * (-0.08 + rr * 0.02);
                const double src_h = ch + dx * ratio;
                const double src_v = cv + dy * ratio;
                if (src_h < 2.0 || src_h > double(image.width) - 3.0 || src_v < 2.0 ||
                    src_v > double(image.height) - 3.0)
                    continue;
                for (int c = 0; c < 3; ++c) {
                    const double expected = 0.10 + 0.003 * src_h + 0.002 * src_v + 0.01 * c;
                    const std::size_t at = (std::size_t(y) * image.width + x) * 3;
                    check_close(image.rgb[at + std::size_t(c)], expected, 1e-4,
                                "warp analytic sample at " + std::to_string(x) + "," +
                                    std::to_string(y));
                }
                ++checked;
            }
        check(checked > 200, "warp: enough interior samples checked (" +
                                 std::to_string(checked) + ")");
        check(std::memcmp(image.rgb.data(), original.rgb.data(),
                          image.rgb.size() * sizeof(float)) != 0,
              "warp: non-identity warp changes pixels");
    }

    // Combined list: vignette first, then warp (frozen §5.4 order).
    {
        const auto bytes = list_bytes({{1, warp_bytes()}, {3, vignette_bytes()}});
        LensOpcodeInfo cinfo;
        const OpcodeList clist = parse_list(bytes, cinfo);
        FloatImage image = warp_image();
        check(spkhost::apply_lens_opcodes(image, 0, 1.0, clist, cinfo, error),
              "combined list applies: " + error);
        check(cinfo.applied_ids == std::vector<std::uint32_t>({3, 1}),
              "combined list: applied_ids = [3, 1] (vignette before warp)");
        check(cinfo.applied, "combined list: applied = true");
    }

    // Unsupported opcodes: optional is skipped + reported, required fails.
    {
        const auto optional = list_bytes({{9, {}}}, {1});
        LensOpcodeInfo oinfo;
        std::string oerror;
        OpcodeListBytes olists[3]{};
        olists[2] = {optional.data(), optional.size()};
        OpcodeList parsed_opt;
        check(spkhost::parse_opcode_lists({olists[0], olists[1], olists[2]}, false, oinfo,
                                          parsed_opt, oerror),
              "optional unknown opcode parses");
        check(oinfo.skipped_optional == std::vector<std::uint32_t>{9},
              "optional unknown opcode is listed in skipped_optional");
        check(!oinfo.applied && oinfo.applied_ids.empty(),
              "optional unknown opcode is not applied");
        const auto required = list_bytes({{9, {}}}, {0});
        LensOpcodeInfo rinfo;
        std::string rerror;
        OpcodeListBytes rlists[3]{};
        rlists[2] = {required.data(), required.size()};
        OpcodeList parsed_req;
        check(!spkhost::parse_opcode_lists({rlists[0], rlists[1], rlists[2]}, false, rinfo,
                                           parsed_req, rerror),
              "required unknown opcode fails the decode");
        check(rerror.find("opcode 9 is required but not supported") != std::string::npos,
              "required unknown opcode error is explicit: " + rerror);
    }
    // Malformed payload size and truncated list.
    {
        auto bad = warp_bytes();
        bad.pop_back();
        const auto bytes = list_bytes({{1, bad}});
        LensOpcodeInfo binfo;
        OpcodeList bparsed;
        std::string berror;
        OpcodeListBytes blists[3]{};
        blists[2] = {bytes.data(), bytes.size()};
        check(!spkhost::parse_opcode_lists({blists[0], blists[1], blists[2]}, false, binfo,
                                           bparsed, berror),
              "malformed WarpRectilinear payload fails");
        check(berror.find("malformed payload") != std::string::npos,
              "malformed payload error is explicit: " + berror);
    }
    {
        auto truncated = list_bytes({{3, vignette_bytes()}});
        truncated.resize(truncated.size() - 5);
        LensOpcodeInfo tinfo;
        OpcodeList tparsed;
        std::string terror;
        OpcodeListBytes tlists[3]{};
        tlists[2] = {truncated.data(), truncated.size()};
        check(!spkhost::parse_opcode_lists({tlists[0], tlists[1], tlists[2]}, false, tinfo,
                                           tparsed, terror),
              "truncated opcode list fails");
    }
    // Explicit failure fixtures captured from a DNG file (not synthetic bytes).
    {
        spk::io::RawMetadata bad_meta;
        spk::io::DualIlluminant ignored = dual_from(dir, "opcodes_required.dng", bad_meta);
        (void)ignored;
        std::array<OpcodeListBytes, 3> bad_lists{};
        for (int i = 0; i < 3; ++i)
            bad_lists[std::size_t(i)] = {bad_meta.dng_opcode_lists[std::size_t(i)].data(),
                                         bad_meta.dng_opcode_lists[std::size_t(i)].size()};
        LensOpcodeInfo rinfo;
        OpcodeList rparsed;
        std::string rerror;
        check(!spkhost::parse_opcode_lists(bad_lists, false, rinfo, rparsed, rerror),
              "opcodes_required.dng: required unsupported opcode fails");
        check(rerror.find("opcode 8 is required but not supported") != std::string::npos,
              "opcodes_required.dng: explicit error: " + rerror);
    }
    {
        spk::io::RawMetadata bad_meta;
        spk::io::DualIlluminant ignored = dual_from(dir, "opcodes_bad_payload.dng", bad_meta);
        (void)ignored;
        std::array<OpcodeListBytes, 3> bad_lists{};
        for (int i = 0; i < 3; ++i)
            bad_lists[std::size_t(i)] = {bad_meta.dng_opcode_lists[std::size_t(i)].data(),
                                         bad_meta.dng_opcode_lists[std::size_t(i)].size()};
        LensOpcodeInfo binfo;
        OpcodeList bparsed;
        std::string berror;
        check(!spkhost::parse_opcode_lists(bad_lists, false, binfo, bparsed, berror),
              "opcodes_bad_payload.dng: DataSize mismatch fails");
    }
}

// ---------------------------------------------------------------------------
// Pair decode translation (manual selection / sub-switches / opcodes must not
// be silently dropped for a half-frame hole).

void test_pair_wire() {
    spk::Json settings;
    std::string parse_error;
    check(spk::Json::parse(
              R"({"rawMode":"headroom","lensCorrection":true,"lensOpcodes":"apply",)"
              R"("lensEffects":{"distortion":true,"tca":false},)"
              R"("lensSelection":{"camera":"ILCE-7M4","lens":"FE 50mm f/2.5 G","focalMm":50,"aperture":2.5},)"
              R"("cameraProfile":{"source":"embedded"},"colorCalibration":"dng-dual"})",
              settings, parse_error),
          "pair settings JSON parses: " + parse_error);
    const spk::Json wire = spkhost::app::pair_decode_wire(settings);
    check(wire.has("lens_opcodes") && wire.at("lens_opcodes").as_string() == "apply",
          "pair forwards lensOpcodes -> lens_opcodes");
    check(wire.has("lens_effects") && wire.at("lens_effects").is_object(),
          "pair forwards lens_effects");
    check(!wire.at("lens_effects").at("tca").as_bool(true),
          "pair forwards lens_effects.tca = false");
    check(wire.has("lens_selection") &&
              wire.at("lens_selection").at("focal_mm").as_double(0.0) == 50.0,
          "pair forwards lensSelection.focalMm -> focal_mm");
    check(wire.at("lens_selection").at("camera").as_string() == "ILCE-7M4",
          "pair forwards lensSelection.camera");
    check(wire.has("camera_profile") && wire.has("color_calibration"),
          "pair forwards cameraProfile + colorCalibration");
    spk::Json minimal;
    check(spk::Json::parse(R"({"rawMode":"compatible16","lensCorrection":false,)"
                          R"("whiteBalance":"As Shot","temperature":5000,"tint":0})",
                           minimal, parse_error),
          "minimal pair settings JSON parses");
    const spk::Json minimal_wire = spkhost::app::pair_decode_wire(minimal);
    check(!minimal_wire.has("lens_selection") && !minimal_wire.has("lens_effects") &&
              !minimal_wire.has("lens_opcodes") && !minimal_wire.has("camera_profile") &&
              !minimal_wire.has("color_calibration"),
          "default pair wire carries no WP-3I key (HEAD shape)");
    spk::Json odd;
    check(spk::Json::parse(R"({"lensEffects":{"sharpness":true},"whiteBalance":"As Shot",)"
                           R"("temperature":5000,"tint":0})",
                           odd, parse_error),
          "unknown-subkey pair settings JSON parses");
    const spk::Json odd_wire = spkhost::app::pair_decode_wire(odd);
    check(odd_wire.at("lens_effects").has("sharpness"),
          "unknown lens_effects sub-key is forwarded for decode_options() to reject");
}

}  // namespace

int main(int argc, char** argv) {
    if (argc != 2) {
        std::cerr << "usage: wp3i_math_verify <fixture-dir>\n";
        return 2;
    }
    const fs::path dir = argv[1];
    try {
        spk::io::RawMetadata dual_meta;
        spk::io::DualIlluminant dual;
        test_dng_metadata(dir, dual_meta, dual);
        test_weight(dual);
        test_spec_and_gain(dir, dual, dual_meta);
        test_bridge();
        test_profiles(dir);
        test_opcodes(dir);
        test_pair_wire();
    } catch (const std::exception& e) {
        std::cerr << "FATAL: " << e.what() << "\n";
        return 1;
    }
    std::cout << (g_failures == 0 ? "OK" : "FAILED") << ": " << (g_checks - g_failures) << "/"
              << g_checks << " independent checks\n";
    return g_failures == 0 ? 0 : 1;
}
