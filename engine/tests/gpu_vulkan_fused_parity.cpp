// Headless Vulkan parity & regression suite for P2-1 fused pointwise shaders.
// Exercises all 7 fused kernels directly against unfused dispatch chains
// (including out-of-bounds guard sentinels and non-multiple-of-256 pixel counts)
// and verifies end-to-end Pipeline and View parity across SPEKTRAFILM_DISABLE_FUSION.
#include "gpu/gpu.hpp"
#include "gpu_vulkan_read.hpp"
#include "pipeline/pipeline.hpp"
#include "pipeline/view_process.hpp"
#include "spektrafilm/spk_engine.h"

#include <algorithm>
#include <array>
#include <bit>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

using spk::gpu::Arg;
using spk::gpu::BufferRef;
using spk::gpu::Gpu;
using Clock = std::chrono::steady_clock;

constexpr float kGuard = -12345.25f;
constexpr size_t kGuardFloats = 12;
constexpr double kAbsTol = 1e-5;
constexpr double kRelTol = 1e-5;

void set_env_var(const char* name, const char* value) {
#ifdef _WIN32
    _putenv_s(name, value ? value : "");
#else
    if (value && *value) setenv(name, value, 1);
    else unsetenv(name);
#endif
}

struct EnvGuard {
    std::string key;
    bool had = false;
    std::string prev;
    EnvGuard(const char* k, const char* v) : key(k) {
        if (const char* cur = std::getenv(k)) {
            had = true;
            prev = cur;
        }
        set_env_var(k, v);
    }
    ~EnvGuard() { set_env_var(key.c_str(), had ? prev.c_str() : ""); }
};

void require(bool ok, const std::string& msg) {
    if (!ok) throw std::runtime_error(msg);
}

BufferRef make_guarded_output(Gpu* gpu, size_t float_count) {
    std::vector<float> buf(float_count + kGuardFloats, kGuard);
    std::string err;
    auto ref = gpu->upload(buf.data(), buf.size() * sizeof(float), err);
    require(bool(ref), err);
    return ref;
}

double compare_guarded(Gpu* gpu, const BufferRef& fused_buf, const BufferRef& ref_buf,
                       size_t logical_floats, const char* label) {
    std::string err;
    require(gpu->flush(err), err);
    std::vector<float> got, expected;
    require(read_test_buffer(gpu, fused_buf, got, err), err);
    require(read_test_buffer(gpu, ref_buf, expected, err), err);
    require(got.size() >= logical_floats + kGuardFloats &&
                expected.size() >= logical_floats,
            std::string(label) + ": buffer size mismatch");

    double max_abs = 0.0;
    for (size_t i = 0; i < logical_floats; ++i) {
        if (std::isnan(expected[i]) && std::isnan(got[i])) continue;
        if (std::isinf(expected[i]) && expected[i] == got[i]) continue;
        require(std::isfinite(got[i]) && std::isfinite(expected[i]),
                std::string(label) + ": unexpected non-finite mismatch at " + std::to_string(i));
        const double abs_err = std::fabs(double(got[i]) - double(expected[i]));
        const double tol = kAbsTol + kRelTol * std::fabs(double(expected[i]));
        if (abs_err > tol) {
            char msg[256];
            std::snprintf(msg, sizeof msg,
                          "%s index=%zu got=%.9g expected=%.9g abs=%.9g tol=%.9g",
                          label, i, double(got[i]), double(expected[i]), abs_err, tol);
            throw std::runtime_error(msg);
        }
        max_abs = std::max(max_abs, abs_err);
    }
    for (size_t i = logical_floats; i < logical_floats + kGuardFloats; ++i) {
        if (got[i] != kGuard) {
            throw std::runtime_error(std::string(label) + ": fused kernel wrote past output end");
        }
    }
    return max_abs;
}

std::vector<float> deterministic_rgb(uint32_t pixels, float lo, float hi, uint32_t salt) {
    std::vector<float> data(size_t(pixels) * 3u);
    for (uint32_t i = 0; i < pixels * 3u; ++i) {
        const uint32_t h = (i * 2654435761u + salt * 7919u) & 1023u;
        data[i] = lo + (hi - lo) * (float(h) / 1023.0f);
    }
    return data;
}

void test_upsample_expose(Gpu* gpu, double& worst_err) {
    std::string err;
    constexpr uint32_t L = 9;
    std::vector<float> matrix = {0.4124f, 0.3576f, 0.1805f,
                                 0.2126f, 0.7152f, 0.0722f,
                                 0.0193f, 0.1192f, 0.9505f};
    std::vector<float> lut(size_t(L) * L * 3u);
    for (uint32_t x = 0; x < L; ++x)
        for (uint32_t y = 0; y < L; ++y) {
            const size_t idx = (x * L + y) * 3u;
            lut[idx] = 0.05f + 0.8f * float(x) / float(L - 1);
            lut[idx + 1] = 0.08f + 0.7f * float(y) / float(L - 1);
            lut[idx + 2] = 0.1f + 0.5f * float((x + y) % L) / float(L - 1);
        }
    const float gain = 1.65f;
    const float gains3[3] = {gain, gain, gain};
    const float offsets3[3] = {0.0f, 0.0f, 0.0f};
    auto m_buf = gpu->upload(matrix.data(), matrix.size() * 4, err);
    auto lut_buf = gpu->upload(lut.data(), lut.size() * 4, err);
    auto g3_buf = gpu->upload(gains3, sizeof gains3, err);
    auto o3_buf = gpu->upload(offsets3, sizeof offsets3, err);
    require(m_buf && lut_buf && g3_buf && o3_buf, err);

    for (uint32_t n : {1u, 257u, 1027u}) {
        auto rgb = deterministic_rgb(n, 0.01f, 2.5f, 11);
        auto in_buf = gpu->upload(rgb.data(), rgb.size() * 4, err);
        auto tc_buf = gpu->alloc(size_t(n) * 8, err);
        auto b_buf = gpu->alloc(size_t(n) * 4, err);
        auto up_buf = gpu->alloc(size_t(n) * 12, err);
        auto ref_out = make_guarded_output(gpu, size_t(n) * 3u);
        auto fused_out = make_guarded_output(gpu, size_t(n) * 3u);
        require(in_buf && tc_buf && b_buf && up_buf, err);

        const uint32_t meta_lut[2] = {L, n};
        const uint32_t elem = n * 3u;
        require(gpu->dispatch("spk_tc_b",
                              {Arg::buf(in_buf), Arg::buf(m_buf), Arg::inline_bytes(&n, 1),
                               Arg::buf(tc_buf), Arg::buf(b_buf)}, n, err), err);
        require(gpu->dispatch("spk_lut2d_cubic",
                              {Arg::buf(tc_buf), Arg::buf(b_buf), Arg::buf(lut_buf),
                               Arg::inline_bytes(meta_lut, 2), Arg::buf(up_buf)}, n, err), err);
        require(gpu->dispatch("spk_affine3",
                              {Arg::buf(up_buf), Arg::buf(g3_buf), Arg::buf(o3_buf),
                               Arg::inline_bytes(&elem, 1), Arg::buf(ref_out)}, elem, err), err);

        require(gpu->dispatch("spk_upsample_expose",
                              {Arg::buf(in_buf), Arg::buf(m_buf), Arg::buf(lut_buf),
                               Arg::inline_bytes(&gain, 1), Arg::inline_bytes(meta_lut, 2),
                               Arg::buf(fused_out)}, n, err), err);
        worst_err = std::max(worst_err,
                             compare_guarded(gpu, fused_out, ref_out, size_t(n) * 3u, "spk_upsample_expose"));
    }
}

void test_log_curves(Gpu* gpu, double& worst_err) {
    std::string err;
    constexpr uint32_t K = 16;
    std::vector<float> x(K * 3u), inv((K - 1) * 3u), y(K * 3u);
    for (uint32_t i = 0; i < K; ++i)
        for (uint32_t c = 0; c < 3; ++c) {
            x[i * 3u + c] = -4.0f + float(i) * 0.45f + float(c) * 0.03f;
            y[i * 3u + c] = 0.08f + float(i) * (0.14f + 0.01f * float(c));
        }
    for (uint32_t i = 0; i + 1 < K; ++i)
        for (uint32_t c = 0; c < 3; ++c)
            inv[i * 3u + c] = 1.0f / (x[(i + 1) * 3u + c] - x[i * 3u + c]);

    const float gain[3] = {1.0f, 1.0f, 1.0f};
    auto g_buf = gpu->upload(gain, sizeof gain, err);
    auto x_buf = gpu->upload(x.data(), x.size() * 4, err);
    auto inv_buf = gpu->upload(inv.data(), inv.size() * 4, err);
    auto y_buf = gpu->upload(y.data(), y.size() * 4, err);
    require(g_buf && x_buf && inv_buf && y_buf, err);

    for (uint32_t n : {1u, 257u, 1027u}) {
        auto in = deterministic_rgb(n, -0.02f, 8.0f, 22);
        auto in_buf = gpu->upload(in.data(), in.size() * 4, err);
        auto ref_log = make_guarded_output(gpu, size_t(n) * 3u);
        auto ref_cur = make_guarded_output(gpu, size_t(n) * 3u);
        require(bool(in_buf), err);
        const uint32_t elem = n * 3u;
        const uint32_t meta_c[2] = {K, n};
        require(gpu->dispatch("spk_log10_guarded",
                              {Arg::buf(in_buf), Arg::buf(g_buf), Arg::inline_bytes(&elem, 1),
                               Arg::buf(ref_log)}, elem, err), err);
        require(gpu->dispatch("spk_curves",
                              {Arg::buf(ref_log), Arg::buf(x_buf), Arg::buf(inv_buf), Arg::buf(y_buf),
                               Arg::inline_bytes(meta_c, 2), Arg::buf(ref_cur)}, n, err), err);

        for (uint32_t write_log : {1u, 0u}) {
            auto fused_log = make_guarded_output(gpu, write_log ? size_t(n) * 3u : size_t(4));
            auto fused_cur = make_guarded_output(gpu, size_t(n) * 3u);
            const uint32_t meta_f[3] = {K, n, write_log};
            require(gpu->dispatch("spk_log_curves",
                                  {Arg::buf(in_buf), Arg::buf(g_buf), Arg::buf(x_buf),
                                   Arg::buf(inv_buf), Arg::buf(y_buf), Arg::inline_bytes(meta_f, 3),
                                   Arg::buf(fused_log), Arg::buf(fused_cur)}, n, err), err);
            worst_err = std::max(worst_err,
                                 compare_guarded(gpu, fused_cur, ref_cur, size_t(n) * 3u, "spk_log_curves.cur"));
            if (write_log) {
                worst_err = std::max(worst_err,
                                     compare_guarded(gpu, fused_log, ref_log, size_t(n) * 3u, "spk_log_curves.log"));
            } else {
                std::vector<float> dummy_read;
                require(gpu->flush(err) && read_test_buffer(gpu, fused_log, dummy_read, err), err);
                require(dummy_read.size() >= 4 + kGuardFloats, "dummy log buffer unexpectedly short");
                for (size_t i = 0; i < 4 + kGuardFloats; ++i)
                    require(dummy_read[i] == kGuard, "spk_log_curves wrote OutLog when write_log == 0");
            }
        }
    }
}

void test_print_expose_develop(Gpu* gpu, double& worst_err) {
    std::string err;
    constexpr uint32_t NL = 81, K = 16;
    std::vector<float> chd(NL * 3u), base(NL), ixs(NL * 3u);
    for (uint32_t l = 0; l < NL; ++l) {
        base[l] = 0.04f + 0.002f * float(l % 13);
        for (uint32_t c = 0; c < 3; ++c) {
            chd[l * 3u + c] = 0.25f + 0.05f * float((l + c) % 7);
            ixs[l * 3u + c] = 0.015f + 0.004f * float((l * 3 + c) % 11);
        }
    }
    std::vector<float> x(K * 3u), inv((K - 1) * 3u), y(K * 3u);
    for (uint32_t i = 0; i < K; ++i)
        for (uint32_t c = 0; c < 3; ++c) {
            x[i * 3u + c] = -3.5f + float(i) * 0.42f;
            y[i * 3u + c] = 0.05f + float(i) * 0.13f;
        }
    for (uint32_t i = 0; i + 1 < K; ++i)
        for (uint32_t c = 0; c < 3; ++c)
            inv[i * 3u + c] = 1.0f / (x[(i + 1) * 3u + c] - x[i * 3u + c]);

    const float ep_spec[6] = {1.12f, 0.94f, 1.05f, 0.002f, 0.001f, 0.003f};
    const float exp_gain[3] = {1.35f, 1.35f, 1.35f};
    const float ep_fused[9] = {ep_spec[0], ep_spec[1], ep_spec[2],
                               ep_spec[3], ep_spec[4], ep_spec[5],
                               exp_gain[0], exp_gain[1], exp_gain[2]};
    auto chd_b = gpu->upload(chd.data(), chd.size() * 4, err);
    auto base_b = gpu->upload(base.data(), base.size() * 4, err);
    auto ixs_b = gpu->upload(ixs.data(), ixs.size() * 4, err);
    auto ep_s_b = gpu->upload(ep_spec, sizeof ep_spec, err);
    auto eg_b = gpu->upload(exp_gain, sizeof exp_gain, err);
    auto ep_f_b = gpu->upload(ep_fused, sizeof ep_fused, err);
    auto x_b = gpu->upload(x.data(), x.size() * 4, err);
    auto inv_b = gpu->upload(inv.data(), inv.size() * 4, err);
    auto y_b = gpu->upload(y.data(), y.size() * 4, err);
    require(chd_b && base_b && ixs_b && ep_s_b && eg_b && ep_f_b && x_b && inv_b && y_b, err);

    for (uint32_t n : {1u, 257u, 1027u}) {
        auto in = deterministic_rgb(n, 0.05f, 2.2f, 33);
        auto in_b = gpu->upload(in.data(), in.size() * 4, err);
        auto s_out = gpu->alloc(size_t(n) * 12, err);
        auto p_out = gpu->alloc(size_t(n) * 12, err);
        auto ref_out = make_guarded_output(gpu, size_t(n) * 3u);
        auto fused_out = make_guarded_output(gpu, size_t(n) * 3u);
        require(in_b && s_out && p_out, err);

        const uint32_t meta_spec[3] = {n, NL, 0u};
        const uint32_t elem = n * 3u;
        const uint32_t meta_c[2] = {K, n};
        const uint32_t meta_f[3] = {n, NL, K};
        require(gpu->dispatch("spk_spectral_epilogue",
                              {Arg::buf(in_b), Arg::buf(chd_b), Arg::buf(base_b),
                               Arg::buf(ixs_b), Arg::buf(ep_s_b), Arg::inline_bytes(meta_spec, 3),
                               Arg::buf(s_out)}, n, err), err);
        require(gpu->dispatch("spk_print_exposure",
                              {Arg::buf(s_out), Arg::buf(eg_b), Arg::inline_bytes(&elem, 1),
                               Arg::buf(p_out)}, elem, err), err);
        require(gpu->dispatch("spk_curves",
                              {Arg::buf(p_out), Arg::buf(x_b), Arg::buf(inv_b), Arg::buf(y_b),
                               Arg::inline_bytes(meta_c, 2), Arg::buf(ref_out)}, n, err), err);

        require(gpu->dispatch("spk_print_expose_develop",
                              {Arg::buf(in_b), Arg::buf(chd_b), Arg::buf(base_b),
                               Arg::buf(ixs_b), Arg::buf(ep_f_b), Arg::buf(x_b),
                               Arg::buf(inv_b), Arg::buf(y_b), Arg::inline_bytes(meta_f, 3),
                               Arg::buf(fused_out)}, n, err), err);
        worst_err = std::max(worst_err,
                             compare_guarded(gpu, fused_out, ref_out, size_t(n) * 3u, "spk_print_expose_develop"));
    }
}

void test_di_fused(Gpu* gpu, double& worst_err) {
    std::string err;
    constexpr uint32_t NL = 81, K = 16;
    std::vector<float> chd(NL * 3u), zbase(NL, 0.0f), ixs(NL * 3u);
    for (uint32_t l = 0; l < NL; ++l)
        for (uint32_t c = 0; c < 3; ++c) {
            chd[l * 3u + c] = 0.2f + 0.04f * float((l + c) % 9);
            ixs[l * 3u + c] = 0.02f + 0.003f * float((l + 2 * c) % 11);
        }
    std::vector<float> x(K * 3u), inv((K - 1) * 3u), y(K * 3u);
    for (uint32_t i = 0; i < K; ++i)
        for (uint32_t c = 0; c < 3; ++c) {
            x[i * 3u + c] = -3.8f + float(i) * 0.4f;
            y[i * 3u + c] = -2.2f + float(i) * 0.35f;
        }
    for (uint32_t i = 0; i + 1 < K; ++i)
        for (uint32_t c = 0; c < 3; ++c)
            inv[i * 3u + c] = 1.0f / (x[(i + 1) * 3u + c] - x[i * 3u + c]);

    std::array<float, 42> p{};
    for (unsigned c = 0; c < 3; ++c) {
        p[3 * c + c] = 1.0f;
        p[12 + 3 * c + c] = 1.0f;
        p[21 + 3 * c + c] = 1.0f;
    }
    p[9] = 0.08f; p[10] = -0.04f; p[11] = 0.02f;
    p[30] = 1.0f; p[31] = -14.0f; p[32] = 0.8f; p[33] = 280.0f; p[34] = 55.0f;
    p[35] = 0.02f; p[36] = 0.08f; p[37] = 685.0f; p[38] = 300.0f; p[39] = 1023.0f;
    p[40] = 0.002f; p[41] = float(std::pow(10.0, (95.0 - 685.0) / 300.0));
    const float spec_ep[6] = {1, 1, 1, 0, 0, 0};

    auto chd_b = gpu->upload(chd.data(), chd.size() * 4, err);
    auto zbase_b = gpu->upload(zbase.data(), zbase.size() * 4, err);
    auto ixs_b = gpu->upload(ixs.data(), ixs.size() * 4, err);
    auto x_b = gpu->upload(x.data(), x.size() * 4, err);
    auto inv_b = gpu->upload(inv.data(), inv.size() * 4, err);
    auto y_b = gpu->upload(y.data(), y.size() * 4, err);
    auto p_b = gpu->upload(p.data(), sizeof p, err);
    auto sep_b = gpu->upload(spec_ep, sizeof spec_ep, err);
    require(chd_b && zbase_b && ixs_b && x_b && inv_b && y_b && p_b && sep_b, err);

    for (uint32_t n : {1u, 257u, 1027u}) {
        auto in = deterministic_rgb(n, 0.05f, 1.8f, 44);
        auto in_b = gpu->upload(in.data(), in.size() * 4, err);
        auto log_t = gpu->alloc(size_t(n) * 12, err);
        auto pos = gpu->alloc(size_t(n) * 12, err);
        auto ref_out = make_guarded_output(gpu, size_t(n) * 3u);
        auto fused_out = make_guarded_output(gpu, size_t(n) * 3u);
        require(in_b && log_t && pos, err);

        const uint32_t meta_spec[3] = {n, NL, 0u};
        const uint32_t meta_c[2] = {K, n};
        const uint32_t meta_f[3] = {n, NL, K};
        require(gpu->dispatch("spk_spectral_epilogue",
                              {Arg::buf(in_b), Arg::buf(chd_b), Arg::buf(zbase_b), Arg::buf(ixs_b),
                               Arg::buf(sep_b), Arg::inline_bytes(meta_spec, 3), Arg::buf(log_t)}, n, err), err);
        require(gpu->dispatch("spk_curves",
                              {Arg::buf(log_t), Arg::buf(x_b), Arg::buf(inv_b), Arg::buf(y_b),
                               Arg::inline_bytes(meta_c, 2), Arg::buf(pos)}, n, err), err);
        require(gpu->dispatch("spk_di_encode",
                              {Arg::buf(pos), Arg::buf(p_b), Arg::inline_bytes(&n, 1),
                               Arg::buf(ref_out)}, n, err), err);

        require(gpu->dispatch("spk_di_fused",
                              {Arg::buf(in_b), Arg::buf(chd_b), Arg::buf(zbase_b), Arg::buf(ixs_b),
                               Arg::buf(x_b), Arg::buf(inv_b), Arg::buf(y_b), Arg::buf(p_b),
                               Arg::inline_bytes(meta_f, 3), Arg::buf(fused_out)}, n, err), err);
        worst_err = std::max(worst_err,
                             compare_guarded(gpu, fused_out, ref_out, size_t(n) * 3u, "spk_di_fused"));
    }
}

void test_xyz_to_rgb_cam16(Gpu* gpu, spk::Colour& colour, spk::SetupCache& cache, double& worst_err) {
    std::string err;
    const spk::Cam16Setup* cam16 = nullptr;
    require(cache.cam16(colour, "sRGB", cam16, err), err);

    spk::Mat3 xyz_to_srgb;
    require(colour.matrix_XYZ_to_RGB("sRGB", nullptr, "CAT02", xyz_to_srgb, err), err);
    double row_x2r[9], row_m2x[9], row_m2r[9];
    spk::transposed(xyz_to_srgb, row_x2r);
    spk::row_major(cam16->m_to_xyz, row_m2x);
    spk::row_major(cam16->m_to_rgb, row_m2r);

    auto f32 = [](const double* src, size_t count) {
        std::vector<float> out(count);
        for (size_t i = 0; i < count; ++i) out[i] = float(src[i]);
        return out;
    };
    const float consts[22] = {
        float(cam16->F_L), float(cam16->N_bb), float(cam16->N_cb), float(cam16->n), float(cam16->z),
        float(cam16->A_w), float(cam16->c), float(cam16->N_c),
        float(cam16->l_grid.front()), float(cam16->l_grid.back()),
        float(cam16->h_grid.front()), float(cam16->h_grid[1] - cam16->h_grid[0]),
        0.7f, 1.0f, 3.0f, 0.8f, 1.15f, 2.0f,
        float(cam16->white_Jp), float(cam16->D_rgb[0]), float(cam16->D_rgb[1]), float(cam16->D_rgb[2])
    };
    auto x2r_f = f32(row_x2r, 9), m2x_f = f32(row_m2x, 9), m2r_f = f32(row_m2r, 9);
    auto cmax_f = f32(cam16->c_max_table.data(), cam16->c_max_table.size());

    auto x2r_b = gpu->upload(x2r_f.data(), 36, err);
    auto m2x_b = gpu->upload(m2x_f.data(), 36, err);
    auto m2r_b = gpu->upload(m2r_f.data(), 36, err);
    auto cmax_b = gpu->upload(cmax_f.data(), cmax_f.size() * 4, err);
    auto k_b = gpu->upload(consts, sizeof consts, err);
    require(x2r_b && m2x_b && m2r_b && cmax_b && k_b, err);

    for (uint32_t n : {1u, 257u, 1027u}) {
        auto in = deterministic_rgb(n, 0.01f, 1.4f, 55);
        auto in_b = gpu->upload(in.data(), in.size() * 4, err);
        auto mid_b = gpu->alloc(size_t(n) * 12, err);
        auto ref_out = make_guarded_output(gpu, size_t(n) * 3u);
        auto fused_out = make_guarded_output(gpu, size_t(n) * 3u);
        require(in_b && mid_b, err);

        const uint32_t meta[4] = {n, uint32_t(cam16->l_grid.size()), uint32_t(cam16->h_grid.size()), 1u};
        require(gpu->dispatch("spk_matmul3",
                              {Arg::buf(in_b), Arg::buf(x2r_b), Arg::inline_bytes(&n, 1), Arg::buf(mid_b)},
                              n, err), err);
        require(gpu->dispatch("spk_cam16ucs_compress",
                              {Arg::buf(mid_b), Arg::buf(m2x_b), Arg::buf(m2r_b), Arg::buf(cmax_b),
                               Arg::buf(k_b), Arg::inline_bytes(meta, 4), Arg::buf(ref_out)},
                              n, err), err);

        require(gpu->dispatch("spk_xyz_to_rgb_cam16",
                              {Arg::buf(in_b), Arg::buf(m2x_b), Arg::buf(m2r_b), Arg::buf(cmax_b),
                               Arg::buf(k_b), Arg::inline_bytes(meta, 4), Arg::buf(fused_out),
                               Arg::buf(x2r_b)},
                              n, err), err);
        worst_err = std::max(worst_err,
                             compare_guarded(gpu, fused_out, ref_out, size_t(n) * 3u, "spk_xyz_to_rgb_cam16"));
    }
}

void test_edr_cctf(Gpu* gpu, double& worst_err) {
    std::string err;
    constexpr uint32_t LUT_N = 17;
    const float edr_p[8] = {0.2126f, 0.7152f, 0.0722f, -4.0f, 1.0f / 8.0f, 0.08f, 0.65f, float(LUT_N)};
    std::vector<float> edr_lut(LUT_N);
    for (uint32_t i = 0; i < LUT_N; ++i) edr_lut[i] = -4.0f + float(i) * 0.52f;
    const float mat[9] = {1.02f, -0.01f, 0.0f, -0.01f, 1.01f, 0.01f, 0.0f, 0.01f, 0.99f};

    auto ep_b = gpu->upload(edr_p, sizeof edr_p, err);
    auto lut_b = gpu->upload(edr_lut.data(), edr_lut.size() * 4, err);
    auto mat_b = gpu->upload(mat, sizeof mat, err);
    require(ep_b && lut_b && mat_b, err);

    for (uint32_t mode : {0u, 1u, 2u, 3u, 4u}) {
        for (uint32_t n : {1u, 257u}) {
            auto in = deterministic_rgb(n, 0.0f, 1.8f, 66 + mode);
            auto in_b = gpu->upload(in.data(), in.size() * 4, err);
            auto mid_b = gpu->alloc(size_t(n) * 12, err);
            auto ref_out = make_guarded_output(gpu, size_t(n) * 3u);
            auto fused_out = make_guarded_output(gpu, size_t(n) * 3u);
            require(in_b && mid_b, err);

            const uint32_t meta[2] = {n, mode};
            require(gpu->dispatch("spk_edr",
                                  {Arg::buf(in_b), Arg::buf(ep_b), Arg::buf(lut_b),
                                   Arg::inline_bytes(&n, 1), Arg::buf(mid_b)}, n, err), err);
            require(gpu->dispatch("spk_cctf_encode_matrix",
                                  {Arg::buf(mid_b), Arg::buf(mat_b), Arg::inline_bytes(meta, 2),
                                   Arg::buf(ref_out)}, n, err), err);

            require(gpu->dispatch("spk_edr_cctf",
                                  {Arg::buf(in_b), Arg::buf(ep_b), Arg::buf(lut_b),
                                   Arg::buf(mat_b), Arg::inline_bytes(meta, 2),
                                   Arg::buf(fused_out)}, n, err), err);
            worst_err = std::max(worst_err,
                                 compare_guarded(gpu, fused_out, ref_out, size_t(n) * 3u, "spk_edr_cctf"));
        }
    }
}

void test_cctf_decode_matmul3(Gpu* gpu, double& worst_err) {
    std::string err;
    const float mat[9] = {0.82f, 0.14f, 0.04f, 0.06f, 0.88f, 0.06f, 0.02f, 0.08f, 0.90f};
    auto mat_b = gpu->upload(mat, sizeof mat, err);
    require(bool(mat_b), err);

    for (uint32_t mode : {0u, 1u, 2u, 3u, 4u}) {
        for (uint32_t n : {1u, 257u}) {
            auto in = deterministic_rgb(n, mode == 2u ? 0.0f : -0.1f, 1.15f, 77 + mode);
            if (n >= 4u) {
                // Exercise exact BT.709 breakpoint neighbors & negative Adobe RGB NaN.
                const float bp = std::bit_cast<float>(uint32_t(0x3da66557u));
                in[0] = std::nextafter(bp, 0.0f);
                in[1] = bp;
                in[2] = std::nextafter(bp, 1.0f);
                if (mode == 2u) in[3] = -0.05f;
            }
            auto in_b = gpu->upload(in.data(), in.size() * 4, err);
            auto mid_b = gpu->alloc(size_t(n) * 12, err);
            auto ref_out = make_guarded_output(gpu, size_t(n) * 3u);
            auto fused_out = make_guarded_output(gpu, size_t(n) * 3u);
            require(in_b && mid_b, err);

            const uint32_t decode_meta[2] = {n * 3u, mode};
            const uint32_t fused_meta[2] = {n, mode};
            require(gpu->dispatch("spk_cctf_decode",
                                  {Arg::buf(in_b), Arg::inline_bytes(decode_meta, 2), Arg::buf(mid_b)},
                                  n * 3u, err), err);
            require(gpu->dispatch("spk_matmul3",
                                  {Arg::buf(mid_b), Arg::buf(mat_b), Arg::inline_bytes(&n, 1),
                                   Arg::buf(ref_out)}, n, err), err);

            require(gpu->dispatch("spk_cctf_decode_matmul3",
                                  {Arg::buf(in_b), Arg::buf(mat_b), Arg::inline_bytes(fused_meta, 2),
                                   Arg::buf(fused_out)}, n, err), err);
            worst_err = std::max(worst_err,
                                 compare_guarded(gpu, fused_out, ref_out, size_t(n) * 3u,
                                                 "spk_cctf_decode_matmul3"));
        }
    }
}

void test_linear_print(Gpu* gpu, const spk::Colour& colour, const spk::Blob& blob,
                       spk::SetupCache& cache, const std::string& resources) {
    EnvGuard force_opt("SPK_V2_REFERENCE_OPTICAL", "1");
    std::string err;
    spk::Params params;
    require(spk::init_params(resources, "kodak_portra_400", "kodak_portra_endura",
                             spk::Json::object(), params, err), err);
    params.film_render.grain.active = false;
    params.film_render.halation.active = false;
    params.print_render.print_grain.amount = 0.0;
    params.print_render.glare.active = false;
    params.print_render.edr_enabled = true;
    params.camera.auto_exposure = false;
    params.settings.strip_rows = 17;

    spk::Pipeline view(gpu, &colour, &blob, &cache);
    spk::Pipeline reference(gpu, &colour, &blob, &cache);
    require(view.build(params, err), err);
    params.io.output_gamut_compress.algorithm = "off";
    params.io.output_cctf_encoding = false;
    require(reference.build(params, err), err);

    spk::Image input, negative;
    input.w = 89;
    input.h = 67;
    std::vector<float> pixels(input.elements());
    for (uint32_t y = 0; y < input.h; ++y) {
        for (uint32_t x = 0; x < input.w; ++x) {
            const size_t i = (size_t(y) * input.w + x) * 3;
            pixels[i] = 0.002f + 4.0f * x / input.w;
            pixels[i + 1] = 0.002f + 3.0f * y / input.h;
            pixels[i + 2] = 0.002f + 2.0f * ((x + y) % input.w) / input.w;
        }
    }
    input.buf = gpu->upload(pixels.data(), input.bytes(), err);
    require(input.valid(), err);
    view.set_source_shape(input.w, input.h, input.w, input.h);
    reference.set_source_shape(input.w, input.h, input.w, input.h);
    require(view.run_film(input, negative, nullptr, err), err);
    auto read_print = [&](spk::Pipeline& pipeline, bool striped,
                          spk::PrintOutput output = spk::PrintOutput::Configured) {
        spk::Image result;
        if (striped) {
            require(pipeline.run_print_striped(negative, result, nullptr, err, output), err);
        } else {
            require(pipeline.run_print(negative, result, nullptr, err, output), err);
        }
        require(result.w == input.w && result.h == input.h && result.c == 3, "unexpected print shape");
        std::vector<float> values(result.elements());
        require(gpu->read(result.buf.get(), 0, values.data(), result.bytes(), err), err);
        return values;
    };
    const auto legacy = read_print(view, false);
    for (const bool striped : {false, true}) {
        const auto expected = read_print(reference, striped);
        const auto actual = read_print(view, striped, spk::PrintOutput::WorkingLinear);
        require(actual != legacy, "linear print returned configured output codes");
        float max_error = 0.0f;
        for (size_t i = 0; i < actual.size(); ++i) {
            require(std::isfinite(actual[i]) && std::isfinite(expected[i]), "non-finite linear print sample");
            max_error = std::max(max_error, std::abs(actual[i] - expected[i]));
        }
        require(max_error <= 1e-5f, "linear print deviates from the unencoded reference");
        const auto [min, max] = std::minmax_element(actual.begin(), actual.end());
        require(*min < 0.0f && *max > 1.0f, "linear print lost intermediate gamut or highlight range");
        std::printf("  linear print %-7s range=[%.6f, %.6f] max_abs_delta=%.3e\n",
                    striped ? "striped" : "whole", *min, *max, max_error);
    }
    require(read_print(view, false) == legacy, "linear print changed the next configured output");
}

void test_linear_geometry(Gpu* gpu) {
    std::string err;
    spk::Image print;
    print.w = 2;
    print.h = 3;
    const std::array<float, 18> rgb = {-0.25f, 1.75f, 0.5f, -0.25f, 1.75f, 0.5f,
                                      -0.25f, 1.75f, 0.5f, -0.25f, 1.75f, 0.5f,
                                      -0.25f, 1.75f, 0.5f, -0.25f, 1.75f, 0.5f};
    print.buf = gpu->upload(rgb.data(), print.bytes(), err);
    require(print.valid(), err);
    spk::Json transform;
    require(spk::Json::parse(
        R"({"source_color_space":"ProPhoto RGB","target_color_space":"ProPhoto RGB","target_cctf_mode":1})",
        transform, err), err);
    spk::view::Request q;
    q.process_version = spk::view::ProcessVersion::Linear;
    q.rgba16 = true;
    q.target_space = "ProPhoto RGB";
    spk::view::LocalLayer layer;
    layer.kind = 3;
    layer.mask_w = 1;
    layer.mask_h = 1;
    layer.mask_data = {1.0f};
    layer.exposure_ev = -1.0f;
    layer.saturation = -100.0f;
    q.local_layers = {layer};
    auto render = [&] {
        spk::view::Result result;
        require(spk::view::process(gpu, print, q, transform, nullptr, 0, result, err), err);
        return result;
    };
    const auto straight = render();
    q.geometry.set("quarterTurns", spk::Json(1.0));
    const auto rotated = render();
    require(rotated.width == 3 && rotated.height == 2 && rotated.pixels == straight.pixels,
            "PV2 rotation altered signed or above-white values before local grading");
    q.long_edge = 1;
    const auto reduced = render();
    require(reduced.width == 1 && reduced.height == 1 && reduced.pixels.size() == 8 &&
                std::equal(reduced.pixels.begin(), reduced.pixels.end(), straight.pixels.begin()),
            "PV2 resizing altered signed or above-white values before local grading");
}

void test_end_to_end_pipeline(const std::string& resources, double& worst_e2e_err) {
    // Force the optical print path so spk_print_expose_develop, spk_upsample_expose,
    // spk_log_curves, spk_xyz_to_rgb_cam16, and spk_edr_cctf all execute end-to-end.
    EnvGuard force_opt("SPK_V2_REFERENCE_OPTICAL", "1");

    const uint32_t w = 64, h = 48;
    std::vector<float> pixels(size_t(w) * h * 3u);
    for (uint32_t y = 0; y < h; ++y)
        for (uint32_t x = 0; x < w; ++x) {
            const size_t p = (size_t(y) * w + x) * 3u;
            pixels[p] = 0.02f + 0.9f * float(x) / float(w - 1);
            pixels[p + 1] = 0.03f + 0.8f * float(y) / float(h - 1);
            pixels[p + 2] = 0.04f + 0.7f * float((x + y) % w) / float(w - 1);
        }
    spk_image img{pixels.data(), w, h, 3};

    auto run_config = [&](const char* label, const char* json_cfg) {
        auto render_once = [&](const char* disable_val, double& pct) {
            EnvGuard g("SPEKTRAFILM_DISABLE_FUSION", disable_val);
            using Engine = std::unique_ptr<spk_engine, decltype(&spk_engine_destroy)>;
            using Session = std::unique_ptr<spk_session, decltype(&spk_session_release)>;
            Engine engine(spk_engine_create(resources.c_str(), nullptr), spk_engine_destroy);
            require(bool(engine), std::string(label) + ": engine create: " + spk_last_error(nullptr));
            Session sess(spk_open(engine.get(), &img, json_cfg, nullptr), spk_session_release);
            require(bool(sess), std::string(label) + ": open: " + spk_last_error(engine.get()));

            spk_result res{};
            require(spk_render(sess.get(), "full", &res) == SPK_OK,
                    std::string(label) + ": render: " + spk_last_error(engine.get()));
            char* prog_json = nullptr;
            require(spk_progress(sess.get(), nullptr, &prog_json) == SPK_OK && prog_json,
                    "spk_progress failed");
            spk::Json pj;
            std::string perr;
            require(spk::Json::parse(prog_json, pj, perr), perr);
            pct = pj.at("pct").as_double(-1.0);
            spk_string_free(prog_json);
            std::vector<uint16_t> out(res.rgba16, res.rgba16 + size_t(res.width) * res.height * 4u);
            spk_result_free(&res);
            return out;
        };

        double pct_unfused = -1.0, pct_fused = -1.0;
        const auto ref = render_once("1", pct_unfused);
        const auto got = render_once("0", pct_fused);
        require(ref.size() == got.size(), std::string(label) + ": size mismatch");
        require(pct_unfused == 100.0 && pct_fused == 100.0,
                std::string(label) + ": unexpected progress pct (" +
                    std::to_string(pct_fused) + " vs " + std::to_string(pct_unfused) + ")");

        int max_code_diff = 0;
        for (size_t i = 0; i < ref.size(); ++i) {
            const int d = std::abs(int(got[i]) - int(ref[i]));
            max_code_diff = std::max(max_code_diff, d);
        }
        const double max_norm = double(max_code_diff) / 65535.0;
        worst_e2e_err = std::max(worst_e2e_err, max_norm);
        require(max_code_diff <= 1,
                std::string(label) + ": UNORM16 delta=" + std::to_string(max_code_diff));
        std::printf("  e2e %-22s max_unorm16_delta=%d (%.3e) pct=%.0f\n",
                    label, max_code_diff, max_norm, pct_fused);
    };

    run_config("optical_couplers_on",
               R"({"film_stock":"kodak_portra_400","print_stock":"kodak_portra_endura","grain_active":false,"halation_active":false,"glare_active":false,"dir_couplers_active":true,"auto_exposure":false,"input_cctf_decoding":true,"output_cctf_encoding":true,"extended_dynamic_range":false})");
    run_config("optical_edr_on",
               R"({"film_stock":"kodak_portra_400","print_stock":"kodak_portra_endura","grain_active":false,"halation_active":false,"glare_active":false,"dir_couplers_active":false,"auto_exposure":false,"input_cctf_decoding":true,"output_cctf_encoding":true,"extended_dynamic_range":true})");
    run_config("optical_couplers_off",
               R"({"film_stock":"kodak_portra_400","print_stock":"kodak_portra_endura","grain_active":false,"halation_active":false,"glare_active":false,"dir_couplers_active":false,"auto_exposure":false,"input_cctf_decoding":true,"output_cctf_encoding":true,"extended_dynamic_range":false})");
    run_config("digital_intermediate",
               R"({"film_stock":"kodak_vision3_250d","print_stock":"kodak_2383","digital_intermediate":true,"grain_active":false,"halation_active":false,"glare_active":false,"dir_couplers_active":true,"auto_exposure":false})");

    // Also test spk::view::process non-identity transform (exercises spk_cctf_decode_matmul3).
    std::string err;
    std::unique_ptr<Gpu> gpu(Gpu::create_vulkan(resources + "/vulkan", err));
    require(bool(gpu), err);
    spk::Image packed;
    packed.w = w; packed.h = h; packed.c = 2;
    std::vector<uint16_t> rgba(size_t(w) * h * 4u);
    for (uint32_t i = 0; i < w * h; ++i) {
        rgba[4 * i] = uint16_t((i * 97u) & 65535u);
        rgba[4 * i + 1] = uint16_t((i * 193u) & 65535u);
        rgba[4 * i + 2] = uint16_t((i * 389u) & 65535u);
        rgba[4 * i + 3] = 65535u;
    }
    packed.buf = gpu->upload_persistent(rgba.data(), rgba.size() * 2u, err);
    require(bool(packed.buf), err);

    spk::Json tf;
    require(spk::Json::parse(
        R"({"source_color_space":"ProPhoto RGB","target_color_space":"sRGB","source_cctf_mode":1,"target_cctf_mode":0,"matrix":[2.034193,-0.727420,-0.306766,-0.228811,1.231729,-0.002922,-0.008565,-0.153273,1.161839],"gamut_compress":{"algorithm":"off"}})",
        tf, err), err);
    spk::view::Request q;
    q.rgba16 = true;
    q.target_space = "sRGB";
    spk::view::Result vr_ref, vr_got;
    {
        EnvGuard g("SPEKTRAFILM_DISABLE_FUSION", "1");
        require(spk::view::process(gpu.get(), packed, q, tf, nullptr, 0, vr_ref, err), err);
    }
    {
        EnvGuard g("SPEKTRAFILM_DISABLE_FUSION", "0");
        require(spk::view::process(gpu.get(), packed, q, tf, nullptr, 0, vr_got, err), err);
    }
    int max_view_diff = 0;
    for (size_t i = 0; i + 1 < vr_ref.pixels.size(); i += 2) {
        const uint16_t a = uint16_t(vr_ref.pixels[i]) | (uint16_t(vr_ref.pixels[i + 1]) << 8);
        const uint16_t b = uint16_t(vr_got.pixels[i]) | (uint16_t(vr_got.pixels[i + 1]) << 8);
        max_view_diff = std::max(max_view_diff, std::abs(int(a) - int(b)));
    }
    require(max_view_diff <= 1, "view::process fused decode+matmul3 UNORM16 delta=" + std::to_string(max_view_diff));
    const auto audit = gpu->pool_stats().audit;
    require(!audit.pending_held && !audit.over_releases &&
                !audit.reclaim_while_encoding && !audit.live_underflows,
            "pool ownership audit unclean after fused view::process");
    std::printf("  e2e %-22s max_unorm16_delta=%d\n", "view_process_convert", max_view_diff);
}

void test_linear_view(const std::string& resources) {
    using Engine = std::unique_ptr<spk_engine, decltype(&spk_engine_destroy)>;
    using Session = std::unique_ptr<spk_session, decltype(&spk_session_release)>;
    Engine engine(spk_engine_create(resources.c_str(), nullptr), spk_engine_destroy);
    require(bool(engine), spk_last_error(nullptr));
    constexpr uint32_t width = 97, height = 71;
    std::vector<float> data(size_t(width) * height * 3);
    for (size_t i = 0; i < data.size(); ++i) data[i] = 0.002f + float(i % 97) / 27.0f;
    spk_image input{data.data(), width, height, 3};
    const char* config = R"({"grain_active":false,"halation_active":false,"glare_active":false,"auto_exposure":false})";
    Session session(spk_open(engine.get(), &input, config, nullptr), spk_session_release);
    require(bool(session), spk_last_error(engine.get()));

    spk::view::Request req;
    req.target_space = "Display P3";
    req.adjustments.set("enabled", spk::Json(true));
    req.adjustments.set("exposure", spk::Json(-0.5));
    auto render = [&] {
        std::string err;
        spk::view::Result result;
        require(spk::view::render(session.get(), req, result, err), err);
        require(result.width == width && result.height == height, "unexpected PV output shape");
        return result;
    };

    const auto legacy = render();
    req.process_version = spk::view::ProcessVersion::Linear;
    const auto unmasked = render();
    require(!unmasked.print_cached && unmasked.pixels != legacy.pixels, "PV2 reused the PV1 print");

    spk::view::LocalLayer mask;
    mask.kind = 0;
    mask.exposure_ev = 0.75f;
    req.local_layers.push_back(mask);
    const auto preview = render();
    require(preview.print_cached && preview.pixels != unmasked.pixels, "PV2 mask did not reuse and grade the print");
    req.export_intent = true;
    const auto file = render();
    require(file.pixels == preview.pixels, "PV2 file and matching preview differ");
    req.proof_display = req.target_space;
    req.proof_long_edge = width;
    require(render().pixels == file.pixels, "PV2 file and matching soft proof differ");

    req.process_version = spk::view::ProcessVersion::Encoded;
    req.export_intent = false;
    req.proof_long_edge = 0;
    req.local_layers.clear();
    const auto restored = render();
    require(!restored.print_cached && restored.pixels == legacy.pixels, "PV1 reused the PV2 print");

    req.process_version = spk::view::ProcessVersion::Linear;
    req.no_film = true;
    const auto linear_source = render();
    require(!linear_source.print_cached && linear_source.pixels != unmasked.pixels, "PV2 No Film did not use the decode");
    std::printf("  linear view and file match at %ux%u; both process versions have independent print reuse\n", width, height);
}

void benchmark_pointwise_1mp(const std::string& resources) {
    EnvGuard force_opt("SPK_V2_REFERENCE_OPTICAL", "1");
    constexpr uint32_t w = 1024, h = 1024;
    std::vector<float> pixels(size_t(w) * h * 3u, 0.184f);
    for (size_t i = 0; i < pixels.size(); ++i) pixels[i] = 0.05f + 0.5f * float((i * 17u) % 256u) / 255.0f;
    spk_image img{pixels.data(), w, h, 3};
    const char* cfg =
        R"({"film_stock":"kodak_portra_400","print_stock":"kodak_portra_endura","grain_active":false,"halation_active":false,"glare_active":false,"dir_couplers_active":false,"auto_exposure":false,"input_cctf_decoding":true,"output_cctf_encoding":true})";

    auto time_mode = [&](const char* disable_val) {
        EnvGuard g("SPEKTRAFILM_DISABLE_FUSION", disable_val);
        using Engine = std::unique_ptr<spk_engine, decltype(&spk_engine_destroy)>;
        using Session = std::unique_ptr<spk_session, decltype(&spk_session_release)>;
        Engine engine(spk_engine_create(resources.c_str(), nullptr), spk_engine_destroy);
        require(bool(engine), spk_last_error(nullptr));
        Session sess(spk_open(engine.get(), &img, cfg, nullptr), spk_session_release);
        require(bool(sess), spk_last_error(engine.get()));
        // Warm up shader pipeline caches once, then time 3 renders.
        spk_result warm{};
        require(spk_render(sess.get(), "full", &warm) == SPK_OK, spk_last_error(engine.get()));
        spk_result_free(&warm);
        const auto t0 = Clock::now();
        for (int r = 0; r < 3; ++r) {
            spk_result res{};
            require(spk_render(sess.get(), "full", &res) == SPK_OK, spk_last_error(engine.get()));
            spk_result_free(&res);
        }
        return std::chrono::duration<double, std::milli>(Clock::now() - t0).count() / 3.0;
    };
    const double ms_unfused = time_mode("1");
    const double ms_fused = time_mode("0");
    std::printf("  timing 1024x1024 optical (avg 3 runs): unfused=%.2f ms, fused=%.2f ms (%.2fx)\n",
                ms_unfused, ms_fused, ms_fused > 0.0 ? ms_unfused / ms_fused : 0.0);
}

}  // namespace

int main(int argc, char** argv) {
    try {
        if (argc != 2) {
            std::fprintf(stderr, "usage: spk_vulkan_fused_parity resources_dir\n");
            return 2;
        }
        const std::string resources = argv[1];
        std::string err;
        std::unique_ptr<Gpu> gpu(Gpu::create_vulkan(resources + "/vulkan", err));
        require(bool(gpu), "create_vulkan: " + err);

        spk::Blob blob;
        spk::Colour colour;
        spk::SetupCache cache;
        require(blob.open(resources + "/spektrafilm_constants.bin", err), err);
        require(colour.init(blob, err), err);

        double worst_kernel_err = 0.0;
        test_upsample_expose(gpu.get(), worst_kernel_err);
        test_log_curves(gpu.get(), worst_kernel_err);
        test_print_expose_develop(gpu.get(), worst_kernel_err);
        test_di_fused(gpu.get(), worst_kernel_err);
        test_xyz_to_rgb_cam16(gpu.get(), colour, cache, worst_kernel_err);
        test_edr_cctf(gpu.get(), worst_kernel_err);
        test_cctf_decode_matmul3(gpu.get(), worst_kernel_err);
        test_linear_print(gpu.get(), colour, blob, cache, resources);
        test_linear_geometry(gpu.get());
        const auto audit = gpu->pool_stats().audit;
        require(!audit.pending_held && !audit.over_releases &&
                    !audit.reclaim_while_encoding && !audit.live_underflows,
                "pool ownership audit unclean after kernel parity tests");
        gpu.reset();

        double worst_e2e_err = 0.0;
        test_end_to_end_pipeline(resources, worst_e2e_err);
        test_linear_view(resources);
        benchmark_pointwise_1mp(resources);

        std::printf("vulkan_fused_parity: all 7 kernels + e2e OK (max_kernel_err=%.3e, max_e2e_err=%.3e)\n",
                    worst_kernel_err, worst_e2e_err);
        return 0;
    } catch (const std::exception& e) {
        std::fprintf(stderr, "vulkan_fused_parity: %s\n", e.what());
        return 1;
    }
}
