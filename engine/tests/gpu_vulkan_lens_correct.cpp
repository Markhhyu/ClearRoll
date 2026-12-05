// Vulkan GPU optical lens correction parity (all 8 EXIF orientations,
// distortion poly3/poly5/ptlens/acm, TCA linear/poly3(c=0 & c!=0)/acm,
// PA vignetting, camera/working transform, negative/highlight headroom,
// clipped_pixels bitmask, guard sentinels, pool audit), end-to-end
// session integration (`spk_open_raw` + `spk::view::correct_lens_gpu` + `render`),
// and 24 MP timing benchmark.

#include "pipeline/view.hpp"
#include "gpu/gpu.hpp"
#include "spektrafilm/spk_engine.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

void check(bool ok, const std::string& why) {
    if (!ok) throw std::runtime_error(why);
}

std::array<double, 2> displayed_d(double x, double y, uint32_t w, uint32_t h, int orientation) {
    switch (orientation) {
        case 2: return {double(w - 1) - x, y};
        case 3: return {double(w - 1) - x, double(h - 1) - y};
        case 4: return {x, double(h - 1) - y};
        case 5: return {y, x};
        case 6: return {double(h - 1) - y, x};
        case 7: return {double(h - 1) - y, double(w - 1) - x};
        case 8: return {y, double(w - 1) - x};
        default: return {x, y};
    }
}

double cubic_d(double x) {
    x = std::abs(x);
    if (x < 1.0) return ((1.5 * x - 2.5) * x) * x + 1.0;
    if (x < 2.0) return ((-0.5 * x + 2.5) * x - 4.0) * x + 2.0;
    return 0.0;
}

double sample_bicubic_d(const std::vector<float>& src, uint32_t w, uint32_t h,
                        double x, double y, int ch) {
    x = std::clamp(x, 0.0, double(w - 1));
    y = std::clamp(y, 0.0, double(h - 1));
    const int ix = int(std::floor(x));
    const int iy = int(std::floor(y));
    double val = 0.0;
    for (int j = -1; j <= 2; ++j) {
        const double wy = cubic_d(y - double(iy + j));
        const uint32_t yy = uint32_t(std::clamp(iy + j, 0, int(h) - 1));
        for (int i = -1; i <= 2; ++i) {
            const uint32_t xx = uint32_t(std::clamp(ix + i, 0, int(w) - 1));
            val += double(src[(size_t(yy) * w + xx) * 3 + ch]) * (wy * cubic_d(x - double(ix + i)));
        }
    }
    return val;
}

bool clipped_at_d(const std::vector<uint32_t>& words, uint32_t w, uint32_t h, double x, double y) {
    if (words.empty() || !(x >= 0.0 && y >= 0.0 && x <= double(w - 1) && y <= double(h - 1))) {
        return false;
    }
    auto bit = [&](uint32_t xx, uint32_t yy) {
        const size_t i = size_t(yy) * w + xx;
        return (words[i >> 5u] & (1u << (i & 31u))) != 0u;
    };
    const auto x0 = uint32_t(x), y0 = uint32_t(y);
    const auto x1 = uint32_t(std::ceil(x)), y1 = uint32_t(std::ceil(y));
    return bit(x0, y0) && bit(x0, y1) && bit(x1, y0) && bit(x1, y1);
}

void cpu_lens_oracle(const std::vector<float>& in_rgb,
                     const std::vector<uint32_t>& in_clip,
                     uint32_t src_w, uint32_t src_h,
                     const spk::view::LensCorrectParams& lp,
                     std::vector<float>& out_rgb,
                     std::vector<uint32_t>& out_clip) {
    const uint32_t disp_w = lp.orientation >= 5 ? src_h : src_w;
    const uint32_t disp_h = lp.orientation >= 5 ? src_w : src_h;
    const bool need_vig = (lp.vig_model != 0 || lp.tca_model != 0);
    const bool need_warp = (lp.dist_model != 0 || lp.tca_model != 0 || lp.inv_scale != 1.0f);

    std::vector<float> inter = in_rgb;
    if (need_vig) {
        for (uint32_t dy = 0; dy < disp_h; ++dy) {
            for (uint32_t dx = 0; dx < disp_w; ++dx) {
                const auto sp = displayed_d(dx, dy, disp_w, disp_h, lp.orientation);
                const size_t idx = (size_t(uint32_t(sp[1] + 0.5)) * src_w + uint32_t(sp[0] + 0.5)) * 3;
                double cam[3]{};
                for (int r = 0; r < 3; ++r) {
                    cam[r] = double(lp.to_camera[r * 3 + 0]) * in_rgb[idx + 0] +
                             double(lp.to_camera[r * 3 + 1]) * in_rgb[idx + 1] +
                             double(lp.to_camera[r * 3 + 2]) * in_rgb[idx + 2];
                }
                double g = 1.0;
                if (lp.vig_model != 0) {
                    const double x = double(dx) * lp.norm_scale - lp.center_x;
                    const double y = double(dy) * lp.norm_scale - lp.center_y;
                    const double r2 = x * x + y * y;
                    const double r4 = r2 * r2, r6 = r4 * r2;
                    const double c = 1.0 + lp.vig_terms[0] * r2 + lp.vig_terms[1] * r4 + lp.vig_terms[2] * r6;
                    g = std::max(0.0, 1.0 / c);
                }
                for (int r = 0; r < 3; ++r) inter[idx + r] = float(cam[r] * g);
            }
        }
    }

    if (!need_warp) {
        out_rgb = std::move(inter);
        out_clip = in_clip;
        return;
    }

    out_rgb.assign(inter.size(), 0.0f);
    out_clip.assign(in_clip.size(), 0u);
    for (uint32_t dy = 0; dy < disp_h; ++dy) {
        for (uint32_t dx = 0; dx < disp_w; ++dx) {
            double gx = (double(dx) * lp.norm_scale - lp.center_x) * lp.inv_scale;
            double gy = (double(dy) * lp.norm_scale - lp.center_y) * lp.inv_scale;
            if (lp.dist_model == 1) {
                const double p2 = lp.dist_terms[0] * (gx * gx + gy * gy) + 1.0;
                gx *= p2; gy *= p2;
            } else if (lp.dist_model == 2) {
                const double r2 = gx * gx + gy * gy;
                const double p4 = 1.0 + lp.dist_terms[0] * r2 + lp.dist_terms[1] * r2 * r2;
                gx *= p4; gy *= p4;
            } else if (lp.dist_model == 3) {
                const double r2 = gx * gx + gy * gy;
                const double r = std::sqrt(r2);
                const double p3 = lp.dist_terms[0] * r2 * r + lp.dist_terms[1] * r2 + lp.dist_terms[2] * r + 1.0;
                gx *= p3; gy *= p3;
            } else if (lp.dist_model == 4) {
                const double r2 = gx * gx + gy * gy, r4 = r2 * r2;
                const double com = 1.0 + lp.dist_terms[0] * r2 + lp.dist_terms[1] * r4 +
                                   lp.dist_terms[2] * r4 * r2 +
                                   2.0 * (lp.dist_terms[3] * gy + lp.dist_terms[4] * gx);
                const double nx = gx * com + lp.dist_terms[4] * r2;
                const double ny = gy * com + lp.dist_terms[3] * r2;
                gx = nx; gy = ny;
            }

            double rx = gx, ry = gy, bx = gx, by = gy;
            if (lp.tca_model == 1) {
                rx *= lp.tca_terms[0]; ry *= lp.tca_terms[0];
                bx *= lp.tca_terms[1]; by *= lp.tca_terms[1];
            } else if (lp.tca_model == 2) {
                const double r2 = gx * gx + gy * gy;
                const double r = (lp.tca_terms[2] == 0.0f && lp.tca_terms[3] == 0.0f) ? 0.0 : std::sqrt(r2);
                const double pr = lp.tca_terms[4] * r2 + lp.tca_terms[2] * r + lp.tca_terms[0];
                const double pb = lp.tca_terms[5] * r2 + lp.tca_terms[3] * r + lp.tca_terms[1];
                rx *= pr; ry *= pr;
                bx *= pb; by *= pb;
            } else if (lp.tca_model == 3) {
                const double r2 = gx * gx + gy * gy, r4 = r2 * r2;
                const double comr = 1.0 + lp.tca_terms[2] * r2 + lp.tca_terms[4] * r4 +
                                    lp.tca_terms[6] * r4 * r2 +
                                    2.0 * (lp.tca_terms[8] * gy + lp.tca_terms[10] * gx);
                rx = lp.tca_terms[0] * (gx * comr + lp.tca_terms[10] * r2);
                ry = lp.tca_terms[0] * (gy * comr + lp.tca_terms[8] * r2);
                const double comb = 1.0 + lp.tca_terms[3] * r2 + lp.tca_terms[5] * r4 +
                                    lp.tca_terms[7] * r4 * r2 +
                                    2.0 * (lp.tca_terms[9] * gy + lp.tca_terms[11] * gx);
                bx = lp.tca_terms[1] * (gx * comb + lp.tca_terms[11] * r2);
                by = lp.tca_terms[1] * (gy * comb + lp.tca_terms[9] * r2);
            }

            const std::array<std::array<double, 2>, 3> ch_coords{{
                displayed_d((rx + lp.center_x) * lp.norm_unscale, (ry + lp.center_y) * lp.norm_unscale, disp_w, disp_h, lp.orientation),
                displayed_d((gx + lp.center_x) * lp.norm_unscale, (gy + lp.center_y) * lp.norm_unscale, disp_w, disp_h, lp.orientation),
                displayed_d((bx + lp.center_x) * lp.norm_unscale, (by + lp.center_y) * lp.norm_unscale, disp_w, disp_h, lp.orientation),
            }};

            double samp[3]{};
            bool sat = !in_clip.empty();
            for (int c = 0; c < 3; ++c) {
                samp[c] = sample_bicubic_d(inter, src_w, src_h, ch_coords[c][0], ch_coords[c][1], c);
                sat = sat && clipped_at_d(in_clip, src_w, src_h, ch_coords[c][0], ch_coords[c][1]);
            }

            const auto sp = displayed_d(dx, dy, disp_w, disp_h, lp.orientation);
            const size_t out_pix = size_t(uint32_t(sp[1] + 0.5)) * src_w + uint32_t(sp[0] + 0.5);
            if (sat) out_clip[out_pix >> 5u] |= (1u << (out_pix & 31u));
            for (int r = 0; r < 3; ++r) {
                out_rgb[out_pix * 3 + r] = float(
                    double(lp.to_working[r * 3 + 0]) * samp[0] +
                    double(lp.to_working[r * 3 + 1]) * samp[1] +
                    double(lp.to_working[r * 3 + 2]) * samp[2]);
            }
        }
    }
}

void run_gpu_passes(spk::gpu::Gpu* gpu,
                    const std::vector<float>& in_rgb,
                    const std::vector<uint32_t>& in_clip,
                    uint32_t src_w, uint32_t src_h,
                    const spk::view::LensCorrectParams& lp,
                    std::vector<float>& out_rgb,
                    std::vector<uint32_t>& out_clip) {
    std::string e;
    const uint32_t disp_w = lp.orientation >= 5 ? src_h : src_w;
    const uint32_t disp_h = lp.orientation >= 5 ? src_w : src_h;
    const bool need_vig = (lp.vig_model != 0 || lp.tca_model != 0);
    const bool need_warp = (lp.dist_model != 0 || lp.tca_model != 0 || lp.inv_scale != 1.0f);

    float p[43]{};
    p[0] = lp.norm_scale; p[1] = lp.norm_unscale; p[2] = lp.center_x; p[3] = lp.center_y; p[4] = lp.inv_scale;
    for (size_t i = 0; i < 5; ++i) p[5 + i] = lp.dist_terms[i];
    for (size_t i = 0; i < 12; ++i) p[10 + i] = lp.tca_terms[i];
    for (size_t i = 0; i < 3; ++i) p[22 + i] = lp.vig_terms[i];
    for (size_t i = 0; i < 9; ++i) p[25 + i] = lp.to_camera[i];
    for (size_t i = 0; i < 9; ++i) p[34 + i] = lp.to_working[i];

    const uint32_t meta[8] = {
        src_w, src_h, disp_w, disp_h,
        uint32_t(lp.orientation), lp.dist_model, lp.tca_model,
        (lp.vig_model != 0 ? 1u : 0u) | (in_clip.empty() ? 0u : 2u)
    };

    constexpr size_t kGuardFloats = 64;
    constexpr float kSentinel = -777.5f;
    constexpr size_t kGuardWords = 16;
    constexpr uint32_t kClipSentinel = 0xDEADBEEFu;

    auto gpu_p = gpu->upload(p, sizeof p, e);
    auto gpu_in = gpu->upload(in_rgb.data(), in_rgb.size() * sizeof(float), e);
    check(gpu_p && gpu_in, e);

    spk::gpu::BufferRef cur = gpu_in;
    if (need_vig) {
        std::vector<float> init1(in_rgb.size() + kGuardFloats, kSentinel);
        auto out1 = gpu->upload(init1.data(), init1.size() * sizeof(float), e);
        check(bool(out1), e);
        check(gpu->dispatch("spk_lens_vignette",
                            {spk::gpu::Arg::buf(cur), spk::gpu::Arg::buf(gpu_p),
                             spk::gpu::Arg::inline_bytes(meta, 8), spk::gpu::Arg::buf(out1)},
                            size_t(disp_w) * disp_h, e), e);
        cur = std::move(out1);
    }

    if (need_warp) {
        std::vector<float> init2(in_rgb.size() + kGuardFloats, kSentinel);
        auto out2 = gpu->upload(init2.data(), init2.size() * sizeof(float), e);
        const size_t cw = std::max<size_t>(1, in_clip.size());
        std::vector<uint32_t> clip_in_v = in_clip.empty() ? std::vector<uint32_t>{0u} : in_clip;
        std::vector<uint32_t> clip_init(cw + kGuardWords, 0u);
        for (size_t i = 0; i < kGuardWords; ++i) clip_init[cw + i] = kClipSentinel;

        auto gpu_ci = gpu->upload(clip_in_v.data(), clip_in_v.size() * sizeof(uint32_t), e);
        auto gpu_co = gpu->upload(clip_init.data(), clip_init.size() * sizeof(uint32_t), e);
        check(out2 && gpu_ci && gpu_co, e);

        check(gpu->dispatch("spk_lens_warp",
                            {spk::gpu::Arg::buf(cur), spk::gpu::Arg::buf(gpu_p),
                             spk::gpu::Arg::inline_bytes(meta, 8), spk::gpu::Arg::buf(gpu_ci),
                             spk::gpu::Arg::buf(out2), spk::gpu::Arg::buf(gpu_co)},
                            size_t(disp_w) * disp_h, e), e);
        check(gpu->flush(e), e);

        std::vector<float> buf2(init2.size());
        check(gpu->read(out2.get(), 0, buf2.data(), buf2.size() * sizeof(float), e), e);
        for (size_t i = 0; i < kGuardFloats; ++i) {
            check(buf2[in_rgb.size() + i] == kSentinel, "spk_lens_warp overwrote float guard sentinel");
        }
        out_rgb.assign(buf2.begin(), buf2.begin() + ptrdiff_t(in_rgb.size()));

        std::vector<uint32_t> cb(clip_init.size());
        check(gpu->read(gpu_co.get(), 0, cb.data(), cb.size() * sizeof(uint32_t), e), e);
        for (size_t i = 0; i < kGuardWords; ++i) {
            check(cb[cw + i] == kClipSentinel, "spk_lens_warp overwrote clip guard sentinel");
        }
        out_clip.assign(cb.begin(), cb.begin() + ptrdiff_t(in_clip.size()));
    } else {
        check(gpu->flush(e), e);
        std::vector<float> buf1(in_rgb.size() + kGuardFloats);
        check(gpu->read(cur.get(), 0, buf1.data(), buf1.size() * sizeof(float), e), e);
        for (size_t i = 0; i < kGuardFloats; ++i) {
            check(buf1[in_rgb.size() + i] == kSentinel, "spk_lens_vignette overwrote float guard sentinel");
        }
        out_rgb.assign(buf1.begin(), buf1.begin() + ptrdiff_t(in_rgb.size()));
        out_clip = in_clip;
    }
}

double test_kernel_parity(const std::string& resources) {
    std::string e;
    std::unique_ptr<spk::gpu::Gpu> gpu(spk::gpu::Gpu::create_vulkan(resources + "/vulkan", e));
    check(bool(gpu), e);

    const uint32_t W = 47, H = 31;
    std::vector<float> img(size_t(W) * H * 3);
    const size_t clip_words = (size_t(W) * H + 31u) / 32u;
    std::vector<uint32_t> clip(clip_words, 0u);
    for (uint32_t y = 0; y < H; ++y) {
        for (uint32_t x = 0; x < W; ++x) {
            const double a = double(x) / (W - 1);
            const double b = double(y) / (H - 1);
            const size_t idx = (size_t(y) * W + x) * 3;
            img[idx + 0] = float(2.2 * a - 0.25); // negative & >1 HDR values
            img[idx + 1] = float(1.7 * b - 0.15);
            img[idx + 2] = float(1.8 * a * b + 0.05);
            if (x >= W / 4 && x <= W / 2 && y >= H / 4 && y <= H / 2) {
                const size_t p = size_t(y) * W + x;
                clip[p >> 5u] |= (1u << (p & 31u));
            }
        }
    }

    const std::array<float, 9> mat_cam{
        1.25f, -0.15f, -0.10f,
        -0.08f, 1.18f, -0.10f,
        -0.05f, -0.12f, 1.17f
    };
    const std::array<float, 9> mat_work{
        0.82f, 0.11f, 0.08f,
        0.06f, 0.87f, 0.08f,
        0.04f, 0.10f, 0.87f
    };

    double worst = 0.0;
    size_t cases = 0;

    auto verify_case = [&](const spk::view::LensCorrectParams& lp, const char* tag) {
        std::vector<float> exp_rgb, act_rgb;
        std::vector<uint32_t> exp_clip, act_clip;
        cpu_lens_oracle(img, clip, W, H, lp, exp_rgb, exp_clip);
        run_gpu_passes(gpu.get(), img, clip, W, H, lp, act_rgb, act_clip);
        for (size_t i = 0; i < exp_rgb.size(); ++i) {
            double d = std::abs(double(act_rgb[i]) - double(exp_rgb[i]));
            if (d > worst) worst = d;
            check(d <= 2e-5, std::string(tag) + " pixel diff=" + std::to_string(d));
        }
        check(act_clip == exp_clip, std::string(tag) + " clipped_pixels bitmask mismatch");
        ++cases;
    };

    // Base template helper
    auto make_params = [&](int orientation) {
        const uint32_t dw = orientation >= 5 ? H : W;
        const uint32_t dh = orientation >= 5 ? W : H;
        const float ns = float(std::hypot(36.0, 24.0) / 1.0 / std::hypot(double(dw), double(dh)) / 35.0);
        spk::view::LensCorrectParams p{};
        p.orientation = orientation;
        p.norm_scale = ns;
        p.norm_unscale = 1.0f / ns;
        p.center_x = float(dw - 1) * 0.5f * ns;
        p.center_y = float(dh - 1) * 0.5f * ns;
        p.inv_scale = 1.0f / 1.02f;
        p.to_camera = mat_cam;
        p.to_working = mat_work;
        return p;
    };

    // 1. All 8 EXIF orientations with ptlens + poly3(c!=0) + PA vignetting
    for (int o = 1; o <= 8; ++o) {
        auto p = make_params(o);
        p.dist_model = 3; // PtLens
        p.dist_terms = {0.01f, -0.04f, 0.015f, 0.f, 0.f};
        p.tca_model = 2; // Poly3 with c != 0
        p.tca_terms = {1.003f, 0.997f, 0.004f, -0.003f, 0.008f, -0.006f};
        p.vig_model = 1;
        p.vig_terms = {-0.28f, 0.04f, -0.005f};
        verify_case(p, ("ori_" + std::to_string(o)).c_str());
    }

    // 2. Remaining distortion & TCA modes + vig-only + warp-only on non-trivial orientations
    {
        // Poly3 distortion + Linear TCA
        auto p = make_params(6);
        p.dist_model = 1; p.dist_terms[0] = -0.06f;
        p.tca_model = 1; p.tca_terms = {1.012f, 0.989f};
        p.vig_model = 1; p.vig_terms = {-0.20f, 0.02f, 0.0f};
        verify_case(p, "poly3_linear_o6");
    }
    {
        // Poly5 distortion + Poly3 TCA (c == 0 fast branch)
        auto p = make_params(3);
        p.dist_model = 2; p.dist_terms = {-0.05f, 0.015f};
        p.tca_model = 2; p.tca_terms = {1.004f, 0.996f, 0.0f, 0.0f, 0.006f, -0.005f};
        verify_case(p, "poly5_poly3c0_o3");
    }
    {
        // ACM distortion + ACM TCA
        auto p = make_params(5);
        p.dist_model = 4; p.dist_terms = {-0.03f, 0.008f, -0.001f, 0.0005f, -0.0004f};
        p.tca_model = 3;
        p.tca_terms = {1.002f, 0.998f, 0.004f, -0.004f, 0.001f, -0.001f, 0.0f, 0.0f,
                       0.0003f, -0.0002f, -0.0002f, 0.0003f};
        p.vig_model = 1; p.vig_terms = {-0.15f, 0.01f, 0.0f};
        verify_case(p, "acm_dist_tca_o5");
    }
    {
        // Vignetting only (Pass 1 directly -> Output)
        auto p = make_params(7);
        p.inv_scale = 1.0f;
        p.vig_model = 1; p.vig_terms = {-0.32f, 0.05f, -0.01f};
        p.to_camera = {1,0,0, 0,1,0, 0,0,1};
        p.to_working = {1,0,0, 0,1,0, 0,0,1};
        verify_case(p, "vig_only_o7");
    }
    {
        // Warp only (Pass 2 directly -> Output, no Pass 1)
        auto p = make_params(8);
        p.dist_model = 3; p.dist_terms = {0.008f, -0.03f, 0.01f};
        p.to_camera = {1,0,0, 0,1,0, 0,0,1};
        p.to_working = {1,0,0, 0,1,0, 0,0,1};
        verify_case(p, "warp_only_o8");
    }

    const auto audit = gpu->pool_stats().audit;
    check(!audit.pending_held && !audit.over_releases &&
          !audit.reclaim_while_encoding && !audit.live_underflows,
          "lens_correct violated pool ownership audit");

    std::printf("lens_correct kernel parity: %zu configurations (8 orientations, poly3/poly5/ptlens/acm, linear/poly3/acm TCA, vig-only, warp-only), guard sentinels & clip bits exact, max_abs=%.3e\n",
                cases, worst);
    return worst;
}

void test_session_integration(const std::string& resources) {
    using Engine = std::unique_ptr<spk_engine, decltype(&spk_engine_destroy)>;
    using Session = std::unique_ptr<spk_session, decltype(&spk_session_release)>;

    Engine engine(spk_engine_create(resources.c_str(), nullptr), spk_engine_destroy);
    check(bool(engine), spk_last_error(nullptr));

    const uint32_t W = 64, H = 48;
    std::vector<float> pixels(size_t(W) * H * 3);
    std::vector<uint32_t> clipped((size_t(W) * H + 31u) / 32u, 0u);
    for (uint32_t y = 0; y < H; ++y) {
        for (uint32_t x = 0; x < W; ++x) {
            const size_t i = (size_t(y) * W + x) * 3;
            pixels[i + 0] = 0.05f + 0.6f * float(x) / float(W - 1);
            pixels[i + 1] = 0.05f + 0.5f * float(y) / float(H - 1);
            pixels[i + 2] = 0.10f + 0.4f * float((x + y) % 17) / 16.0f;
            if (x > 20 && x < 40 && y > 16 && y < 32) {
                const size_t p = size_t(y) * W + x;
                clipped[p >> 5u] |= (1u << (p & 31u));
            }
        }
    }

    spk_image img{pixels.data(), W, H, 3};
    Session s(spk_open_raw(engine.get(), &img, clipped.data(), uint32_t(clipped.size()),
                           "{\"grain_active\":false,\"halation_active\":false,\"glare_active\":false,\"auto_exposure\":false}",
                           nullptr),
              spk_session_release);
    check(bool(s), spk_last_error(engine.get()));

    spk::view::Request req{};
    req.target_space = "ProPhoto RGB";
    req.rgba16 = true;
    req.output_channels = 4;

    std::string e;
    spk::view::Result before, after;
    check(spk::view::render(s.get(), req, before, e), e);

    // Reject bad orientation cleanly without mutating session.
    spk::view::LensCorrectParams bad{};
    bad.orientation = 9;
    std::string bad_err;
    check(!spk::view::correct_lens_gpu(s.get(), bad, bad_err), "bad orientation must fail");

    spk::view::LensCorrectParams lp{};
    lp.orientation = 1;
    lp.dist_model = 1; // Poly3
    lp.dist_terms[0] = -0.12f;
    lp.tca_model = 1; // Linear
    lp.tca_terms[0] = 1.015f;
    lp.tca_terms[1] = 0.985f;
    lp.vig_model = 1;
    lp.vig_terms = {-0.25f, 0.02f, 0.0f};
    const float ns = float(std::hypot(36.0, 24.0) / 1.0 / std::hypot(double(W), double(H)) / 50.0);
    lp.norm_scale = ns;
    lp.norm_unscale = 1.0f / ns;
    lp.center_x = float(W - 1) * 0.5f * ns;
    lp.center_y = float(H - 1) * 0.5f * ns;
    lp.inv_scale = 1.0f / 1.03f;

    check(spk::view::correct_lens_gpu(s.get(), lp, e), e);
    check(spk::view::render(s.get(), req, after, e), e);
    check(before.pixels != after.pixels, "correct_lens_gpu must update rendered pixels");

    std::printf("lens_correct session integration: rendered %ux%u before/after updated cleanly\n",
                after.width, after.height);
}

void test_bayer_lens_chain(const std::string& resources) {
    using Engine = std::unique_ptr<spk_engine, decltype(&spk_engine_destroy)>;
    using Session = std::unique_ptr<spk_session, decltype(&spk_session_release)>;

    Engine engine(spk_engine_create(resources.c_str(), nullptr), spk_engine_destroy);
    check(bool(engine), spk_last_error(nullptr));

    const uint32_t W = 128, H = 96;
    std::vector<uint16_t> bayer(size_t(W) * H);
    std::vector<uint32_t> clipped((size_t(W) * H + 31u) / 32u, 0u);
    for (uint32_t y = 0; y < H; ++y) {
        for (uint32_t x = 0; x < W; ++x) {
            const uint32_t c = ((y & 1u) << 1u) | (x & 1u);
            double v = 0.08 + 0.35 * double(x) / double(W - 1) + 0.25 * double(y) / double(H - 1);
            if (c == 0u) v *= 1.15;
            if (c == 3u) v *= 0.88;
            if (x >= 44 && x < 76 && y >= 28 && y < 60) {
                v = 1.0;
                const size_t p = size_t(y) * W + x;
                clipped[p >> 5u] |= (1u << (p & 31u));
            }
            bayer[size_t(y) * W + x] = uint16_t(std::clamp(512.0 + v * 15000.0, 0.0, 65535.0));
        }
    }

    const std::array<float, 4> scale_a{1.7f / 15000.f, 1.0f / 15000.f, 1.0f / 15000.f, 1.4f / 15000.f};
    const std::array<float, 4> scale_b{2.4f / 15000.f, 1.0f / 15000.f, 1.0f / 15000.f, 0.95f / 15000.f};
    spk::view::BayerInput in{};
    in.bayer = bayer.data();
    in.width = W;
    in.height = H;
    in.flip = 0;
    in.cfa = {0, 1, 1, 2};
    in.black = {512.f, 512.f, 512.f, 512.f};
    in.scale = scale_a;
    in.camera_to_output = {
        0.90f, 0.07f, 0.03f,
        0.02f, 0.95f, 0.03f,
        0.01f, 0.07f, 0.92f
    };
    in.exposure_restore = 1.1f;
    in.headroom = true;
    in.half_size = false;

    spk::view::LensCorrectParams lp{};
    lp.orientation = 1;
    lp.dist_model = 1;
    lp.dist_terms[0] = -0.14f;
    lp.tca_model = 1;
    lp.tca_terms[0] = 1.018f;
    lp.tca_terms[1] = 0.982f;
    lp.vig_model = 1;
    lp.vig_terms = {-0.28f, 0.02f, 0.0f};
    const float ns = float(std::hypot(36.0, 24.0) / std::hypot(double(W), double(H)) / 40.0);
    lp.norm_scale = ns;
    lp.norm_unscale = 1.0f / ns;
    lp.center_x = float(W - 1) * 0.5f * ns;
    lp.center_y = float(H - 1) * 0.5f * ns;
    lp.inv_scale = 1.0f / 1.04f;

    const char* delta = "{\"grain_active\":false,\"halation_active\":true,\"glare_active\":false,\"auto_exposure\":false}";
    spk::view::Request req{};
    req.target_space = "ProPhoto RGB";
    req.rgba16 = true;
    req.output_channels = 4;

    char* reply = nullptr;
    Session s1(spk::view::open_bayer(engine.get(), in, clipped.data(), uint32_t(clipped.size()),
                                     delta, &reply),
               spk_session_release);
    if (reply) spk_string_free(reply);
    check(bool(s1), spk_last_error(engine.get()));

    std::string e;
    spk::view::Result r_chained, r_fresh, r_toggled_off, r_fresh_unwarped;
    check(spk::view::correct_lens_gpu(s1.get(), lp, e), e);
    check(spk::view::rebalance_bayer(s1.get(), scale_b, 1.35f, true, e), e);
    check(spk::view::correct_lens_gpu(s1.get(), lp, e), e);
    check(spk::view::render(s1.get(), req, r_chained, e), e);

    in.scale = scale_b;
    in.exposure_restore = 1.35f;
    reply = nullptr;
    Session s2(spk::view::open_bayer(engine.get(), in, clipped.data(), uint32_t(clipped.size()),
                                     delta, &reply),
               spk_session_release);
    if (reply) spk_string_free(reply);
    check(bool(s2), spk_last_error(engine.get()));
    check(spk::view::correct_lens_gpu(s2.get(), lp, e), e);
    check(spk::view::render(s2.get(), req, r_fresh, e), e);
    check(r_chained.pixels == r_fresh.pixels,
          "chained rebalance_bayer + correct_lens_gpu diverged from fresh open_bayer + correct_lens_gpu");

    // Toggling lens correction OFF via rebalance_bayer must restore both unwarped source and unwarped clip mask.
    check(spk::view::rebalance_bayer(s1.get(), scale_b, 1.35f, true, e), e);
    check(spk::view::render(s1.get(), req, r_toggled_off, e), e);
    reply = nullptr;
    Session s3(spk::view::open_bayer(engine.get(), in, clipped.data(), uint32_t(clipped.size()),
                                     delta, &reply),
               spk_session_release);
    if (reply) spk_string_free(reply);
    check(bool(s3), spk_last_error(engine.get()));
    check(spk::view::render(s3.get(), req, r_fresh_unwarped, e), e);
    check(r_toggled_off.pixels == r_fresh_unwarped.pixels,
          "rebalance_bayer without correct_lens_gpu diverged from fresh unwarped session");
    check(r_toggled_off.pixels != r_chained.pixels,
          "toggling lens correction off must produce different pixels from lens-corrected session");

    std::printf("lens_correct bayer+lens chain: bit-exact parity across open, rebalance, clip-mask restore, and lens toggle-off\n");
}

void benchmark_24mp(const std::string& resources) {
    using Engine = std::unique_ptr<spk_engine, decltype(&spk_engine_destroy)>;
    using Session = std::unique_ptr<spk_session, decltype(&spk_session_release)>;

    Engine engine(spk_engine_create(resources.c_str(), nullptr), spk_engine_destroy);
    check(bool(engine), spk_last_error(nullptr));

    const uint32_t W = 6000, H = 4000;
    std::vector<float> pixels(size_t(W) * H * 3, 0.25f);
    std::vector<uint32_t> clipped((size_t(W) * H + 31u) / 32u, 0u);
    spk_image img{pixels.data(), W, H, 3};
    Session s(spk_open_raw(engine.get(), &img, clipped.data(), uint32_t(clipped.size()),
                           nullptr, nullptr),
              spk_session_release);
    check(bool(s), spk_last_error(engine.get()));

    spk::view::LensCorrectParams lp{};
    lp.orientation = 1;
    lp.dist_model = 3; lp.dist_terms = {0.01f, -0.04f, 0.01f};
    lp.tca_model = 2; lp.tca_terms = {1.002f, 0.998f, 0.0f, 0.0f, 0.005f, -0.005f};
    lp.vig_model = 1; lp.vig_terms = {-0.25f, 0.03f, 0.0f};
    const float ns = float(std::hypot(36.0, 24.0) / 1.0 / std::hypot(double(W), double(H)) / 35.0);
    lp.norm_scale = ns;
    lp.norm_unscale = 1.0f / ns;
    lp.center_x = float(W - 1) * 0.5f * ns;
    lp.center_y = float(H - 1) * 0.5f * ns;
    lp.inv_scale = 1.0f / 1.02f;

    std::string e;
    const auto t0 = std::chrono::steady_clock::now();
    check(spk::view::correct_lens_gpu(s.get(), lp, e), e);
    const auto t1 = std::chrono::steady_clock::now();
    const double ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
    std::printf("lens_correct 24MP (6000x4000) full vig+dist+TCA+clip: %.2f ms\n", ms);
}

} // namespace

int main(int argc, char** argv) {
    if (argc < 2) {
        std::fprintf(stderr, "usage: %s <resources_dir>\n", argc > 0 ? argv[0] : "spk_vulkan_lens_correct");
        return 2;
    }
    try {
        const std::string resources = argv[1];
        test_kernel_parity(resources);
        test_session_integration(resources);
        test_bayer_lens_chain(resources);
        benchmark_24mp(resources);
        return 0;
    } catch (const std::exception& ex) {
        std::fprintf(stderr, "FAIL: %s\n", ex.what());
        return 1;
    }
}
