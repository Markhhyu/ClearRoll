// Vulkan GPU Bayer demosaic parity (Malvar-He-Cutler 5x5 + 2x2 half-size box,
// 8 orientations, 4 CFA layouts, headroom vs compatible16, guard sentinels),
// end-to-end session live WB rebalancing (`open_bayer` / `rebalance_bayer`),
// suspend/resume contract, and 24 MP GPU timing.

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

uint16_t read_u16_le(const std::vector<uint8_t>& buf, size_t idx) {
    return uint16_t(buf[2 * idx]) | (uint16_t(buf[2 * idx + 1]) << 8u);
}

std::vector<uint16_t> make_synthetic_bayer(uint32_t w, uint32_t h,
                                           const std::array<uint8_t, 4>& cfa,
                                           uint32_t seed) {
    std::vector<uint16_t> out(size_t(w) * h);
    for (uint32_t y = 0; y < h; ++y) {
        for (uint32_t x = 0; x < w; ++x) {
            uint32_t slot = ((y & 1u) << 1u) | (x & 1u);
            uint8_t ch = cfa[slot];
            // Rich spatial gradients + clipped highlights for headroom testing.
            uint32_t hsh = (y * 131u + x * 977u + seed * 3571u) & 255u;
            double base = 620.0 + 4800.0 * (double(x) / std::max(1u, w - 1))
                        + 3600.0 * (double(y) / std::max(1u, h - 1))
                        + double(hsh) * 18.0;
            if (ch == 0) base *= 1.15;
            else if (ch == 2) base *= 0.85;
            // Include a few saturated cells (> 15000) and dark corners near black.
            if ((x == w / 2 || x == w / 2 + 1) && (y == h / 2 || y == h / 2 + 1)) {
                base = 16200.0;
            } else if (x < 2 && y < 2) {
                base = 490.0;
            }
            out[size_t(y) * w + x] = uint16_t(std::clamp(std::lround(base), 0L, 65535L));
        }
    }
    return out;
}

std::vector<float> cpu_bayer_oracle(const std::vector<uint16_t>& bayer,
                                    uint32_t src_w, uint32_t src_h,
                                    int flip,
                                    const std::array<uint8_t, 4>& cfa,
                                    const std::array<float, 4>& black,
                                    const std::array<float, 4>& scale,
                                    const std::array<float, 9>& mat,
                                    float exposure_restore,
                                    bool headroom,
                                    bool half_size,
                                    uint32_t& out_w, uint32_t& out_h) {
    uint32_t base_w = half_size ? ((src_w + 1u) >> 1u) : src_w;
    uint32_t base_h = half_size ? ((src_h + 1u) >> 1u) : src_h;
    out_w = (flip & 4) ? base_h : base_w;
    out_h = (flip & 4) ? base_w : base_h;

    auto sample = [&](int y, int x) -> double {
        int cy = std::clamp(y, 0, int(src_h) - 1);
        int cx = std::clamp(x, 0, int(src_w) - 1);
        uint32_t raw = bayer[size_t(cy) * src_w + size_t(cx)];
        uint32_t slot = ((uint32_t(cy) & 1u) << 1u) | (uint32_t(cx) & 1u);
        double v = std::max(double(raw) - double(black[slot]), 0.0) * double(scale[slot]);
        return headroom ? v : std::min(v, 1.0);
    };

    std::vector<float> out(size_t(out_w) * out_h * 3);
    for (uint32_t oy = 0; oy < out_h; ++oy) {
        for (uint32_t ox = 0; ox < out_w; ++ox) {
            int sy = (flip & 4) ? int(ox) : int(oy);
            int sx = (flip & 4) ? int(oy) : int(ox);
            if (flip & 2) sy = int(base_h) - 1 - sy;
            if (flip & 1) sx = int(base_w) - 1 - sx;

            double R = 0.0, G = 0.0, B = 0.0;
            if (half_size) {
                double sum[3]{0.0, 0.0, 0.0};
                double cnt[3]{0.0, 0.0, 0.0};
                int qy0 = 2 * sy;
                int qx0 = 2 * sx;
                for (int dy = 0; dy < 2; ++dy) {
                    int yy = qy0 + dy;
                    uint32_t ry = uint32_t(std::clamp(yy, 0, int(src_h) - 1));
                    for (int dx = 0; dx < 2; ++dx) {
                        int xx = qx0 + dx;
                        uint32_t rx = uint32_t(std::clamp(xx, 0, int(src_w) - 1));
                        uint32_t slot = ((ry & 1u) << 1u) | (rx & 1u);
                        uint8_t ch = cfa[slot];
                        sum[ch] += sample(yy, xx);
                        cnt[ch] += 1.0;
                    }
                }
                R = cnt[0] > 0.0 ? sum[0] / cnt[0] : 0.0;
                G = cnt[1] > 0.0 ? sum[1] / cnt[1] : 0.0;
                B = cnt[2] > 0.0 ? sum[2] / cnt[2] : 0.0;
            } else {
                uint32_t slot = ((uint32_t(sy) & 1u) << 1u) | (uint32_t(sx) & 1u);
                uint8_t ch = cfa[slot];
                double c0 = sample(sy, sx);
                double N  = sample(sy - 1, sx);
                double S  = sample(sy + 1, sx);
                double W  = sample(sy,     sx - 1);
                double E  = sample(sy,     sx + 1);
                double NN = sample(sy - 2, sx);
                double SS = sample(sy + 2, sx);
                double WW = sample(sy,     sx - 2);
                double EE = sample(sy,     sx + 2);
                double NW = sample(sy - 1, sx - 1);
                double NE = sample(sy - 1, sx + 1);
                double SW = sample(sy + 1, sx - 1);
                double SE = sample(sy + 1, sx + 1);

                double cross4 = NN + SS + WW + EE;
                double diag4 = NW + NE + SW + SE;

                if (ch == 0 || ch == 2) {
                    double g_at_rb   = (4.0 * c0 + 2.0 * (N + S + W + E) - cross4) * 0.125;
                    double opp_at_rb = (6.0 * c0 + 2.0 * diag4 - 1.5 * cross4) * 0.125;
                    if (ch == 0) { R = c0; G = g_at_rb; B = opp_at_rb; }
                    else         { R = opp_at_rb; G = g_at_rb; B = c0; }
                } else {
                    uint32_t r_row_parity = (cfa[0] == 0 || cfa[1] == 0) ? 0u : 1u;
                    bool in_r_row = (uint32_t(sy) & 1u) == r_row_parity;
                    double horiz = (5.0 * c0 + 4.0 * (W + E) - (diag4 + WW + EE) + 0.5 * (NN + SS)) * 0.125;
                    double vert  = (5.0 * c0 + 4.0 * (N + S) - (diag4 + NN + SS) + 0.5 * (WW + EE)) * 0.125;
                    G = c0;
                    R = in_r_row ? horiz : vert;
                    B = in_r_row ? vert : horiz;
                }
            }

            if (headroom) {
                R = std::max(R, 0.0);
                G = std::max(G, 0.0);
                B = std::max(B, 0.0);
            } else {
                R = std::clamp(R, 0.0, 1.0);
                G = std::clamp(G, 0.0, 1.0);
                B = std::clamp(B, 0.0, 1.0);
            }

            double o0 = (double(mat[0]) * R + double(mat[1]) * G + double(mat[2]) * B) * double(exposure_restore);
            double o1 = (double(mat[3]) * R + double(mat[4]) * G + double(mat[5]) * B) * double(exposure_restore);
            double o2 = (double(mat[6]) * R + double(mat[7]) * G + double(mat[8]) * B) * double(exposure_restore);
            if (!headroom) {
                o0 = std::clamp(o0, 0.0, 1.0);
                o1 = std::clamp(o1, 0.0, 1.0);
                o2 = std::clamp(o2, 0.0, 1.0);
            }
            size_t base = (size_t(oy) * out_w + size_t(ox)) * 3;
            out[base]     = float(o0);
            out[base + 1] = float(o1);
            out[base + 2] = float(o2);
        }
    }
    return out;
}

double test_kernel_parity(const std::string& resources) {
    std::string e;
    std::unique_ptr<spk::gpu::Gpu> gpu(spk::gpu::Gpu::create_vulkan(resources + "/vulkan", e));
    check(bool(gpu), e);

    const std::array<std::array<uint8_t, 4>, 4> cfas{{
        {0, 1, 1, 2}, // RGGB
        {1, 0, 2, 1}, // GRBG
        {1, 2, 0, 1}, // GBRG
        {2, 1, 1, 0}, // BGGR
    }};
    const std::array<std::pair<uint32_t, uint32_t>, 2> dims{{{18, 14}, {15, 11}}};
    const std::array<float, 4> black{512.f, 513.f, 514.f, 511.f};
    const std::array<float, 4> scale{1.9f / 15000.f, 1.0f / 15000.f, 1.02f / 15000.f, 1.45f / 15000.f};
    const std::array<float, 9> mat{
        0.92f, 0.06f, 0.02f,
        0.03f, 0.94f, 0.03f,
        0.01f, 0.08f, 0.91f
    };

    double worst_abs = 0.0;
    size_t cases = 0;

    for (size_t ci = 0; ci < cfas.size(); ++ci) {
        for (size_t di = 0; di < dims.size(); ++di) {
            const uint32_t w = dims[di].first;
            const uint32_t h = dims[di].second;
            auto bayer = make_synthetic_bayer(w, h, cfas[ci], uint32_t(ci * 17 + di));
            std::vector<uint16_t> padded = bayer;
            if ((padded.size() & 1u) != 0u) padded.push_back(0u);
            auto gpu_bayer = gpu->upload(padded.data(), padded.size() * sizeof(uint16_t), e);
            check(bool(gpu_bayer), e);

            for (int flip = 0; flip < 8; ++flip) {
                for (bool half_size : {false, true}) {
                    for (bool headroom : {false, true}) {
                        const float restore = headroom ? 0.65f : 1.0f;
                        uint32_t out_w = 0, out_h = 0;
                        auto expected = cpu_bayer_oracle(
                            bayer, w, h, flip, cfas[ci], black, scale, mat,
                            restore, headroom, half_size, out_w, out_h);

                        constexpr size_t kGuardFloats = 64;
                        constexpr float kSentinel = -999.25f;
                        const size_t logical_floats = expected.size();
                        std::vector<float> init_out(logical_floats + kGuardFloats, kSentinel);
                        auto gpu_out = gpu->upload(init_out.data(), init_out.size() * sizeof(float), e);
                        check(bool(gpu_out), e);

                        std::array<float, 18> params{};
                        for (size_t i = 0; i < 4; ++i) params[i] = black[i];
                        for (size_t i = 0; i < 4; ++i) params[4 + i] = scale[i];
                        for (size_t i = 0; i < 9; ++i) params[8 + i] = mat[i];
                        params[17] = restore;
                        auto gpu_params = gpu->upload(params.data(), sizeof(params), e);

                        const uint32_t cfa_packed =
                            uint32_t(cfas[ci][0]) |
                            (uint32_t(cfas[ci][1]) << 8u) |
                            (uint32_t(cfas[ci][2]) << 16u) |
                            (uint32_t(cfas[ci][3]) << 24u);
                        const uint32_t flags = (headroom ? 1u : 0u) | (half_size ? 2u : 0u);
                        const std::array<uint32_t, 8> meta{
                            w, h, out_w, out_h, uint32_t(flip), cfa_packed, flags, 0u};
                        auto gpu_meta = gpu->upload(meta.data(), sizeof(meta), e);
                        check(gpu_params && gpu_meta, e);

                        const uint32_t threads = out_w * out_h;
                        check(gpu->dispatch("spk_bayer_demosaic",
                                            {spk::gpu::Arg::buf(gpu_bayer),
                                             spk::gpu::Arg::buf(gpu_params),
                                             spk::gpu::Arg::buf(gpu_meta),
                                             spk::gpu::Arg::buf(gpu_out)},
                                            threads, e), e);
                        check(gpu->flush(e), e);

                        std::vector<float> actual(logical_floats + kGuardFloats, 0.0f);
                        check(gpu->read(gpu_out.get(), 0, actual.data(), actual.size() * sizeof(float), e), e);

                        for (size_t i = 0; i < logical_floats; ++i) {
                            double diff = std::abs(double(actual[i]) - double(expected[i]));
                            if (diff > worst_abs) worst_abs = diff;
                            check(diff <= 2e-5,
                                  "bayer_demosaic parity error (" + std::to_string(diff) +
                                  ") cfa=" + std::to_string(ci) + " dim=" + std::to_string(di) +
                                  " flip=" + std::to_string(flip) +
                                  " half=" + std::to_string(half_size) +
                                  " headroom=" + std::to_string(headroom));
                        }
                        for (size_t i = 0; i < kGuardFloats; ++i) {
                            check(actual[logical_floats + i] == kSentinel,
                                  "bayer_demosaic wrote past logical output buffer bounds");
                        }
                        ++cases;
                    }
                }
            }
        }
    }

    const auto audit = gpu->pool_stats().audit;
    check(!audit.pending_held && !audit.over_releases &&
          !audit.reclaim_while_encoding && !audit.live_underflows,
          "bayer_demosaic kernel test violated pool ownership audit");

    std::printf("bayer_demosaic kernel parity: %zu configurations (4 CFAs, even/odd dims, 8 flips, full/half, headroom/compatible), guard sentinels clean, max_abs=%.3e\n",
                cases, worst_abs);
    return worst_abs;
}

void test_session_live_wb_and_residency(const std::string& resources) {
    using Engine = std::unique_ptr<spk_engine, decltype(&spk_engine_destroy)>;
    using Session = std::unique_ptr<spk_session, decltype(&spk_session_release)>;

    Engine engine(spk_engine_create(resources.c_str(), nullptr), spk_engine_destroy);
    check(bool(engine), spk_last_error(nullptr));

    // Invalid inputs rejected cleanly without crashing.
    {
        spk::view::BayerInput empty{};
        char* err_json = nullptr;
        check(spk::view::open_bayer(engine.get(), empty, nullptr, 0, nullptr, &err_json) == nullptr,
              "empty BayerInput should fail");
        check(!spk::view::has_bayer(nullptr), "has_bayer(nullptr) must be false");
    }

    const uint32_t w = 64, h = 48;
    const std::array<uint8_t, 4> cfa{0, 1, 1, 2};
    auto bayer = make_synthetic_bayer(w, h, cfa, 42);

    const std::array<float, 4> black{512.f, 512.f, 512.f, 512.f};
    const std::array<float, 4> neutral_scale{1.8f / 15000.f, 1.0f / 15000.f, 1.0f / 15000.f, 1.5f / 15000.f};
    const std::array<float, 4> warm_scale{2.6f / 15000.f, 1.0f / 15000.f, 1.0f / 15000.f, 0.9f / 15000.f};
    const std::array<float, 9> mat{
        0.90f, 0.07f, 0.03f,
        0.02f, 0.95f, 0.03f,
        0.01f, 0.07f, 0.92f
    };

    spk::view::BayerInput in{};
    in.bayer = bayer.data();
    in.width = w;
    in.height = h;
    in.flip = 6; // 90 deg rotation: rendered output becomes h x w (48 x 64)
    in.cfa = cfa;
    in.black = black;
    in.scale = neutral_scale;
    in.camera_to_output = mat;
    in.exposure_restore = 0.85f;
    in.headroom = true;
    in.half_size = false;

    char* open_json = nullptr;
    Session s(spk::view::open_bayer(
                  engine.get(), in, nullptr, 0,
                  "{\"grain_active\":false,\"halation_active\":false,\"glare_active\":false,\"auto_exposure\":false}",
                  &open_json),
              spk_session_release);
    check(bool(s), spk_last_error(engine.get()));
    check(open_json != nullptr && std::strlen(open_json) > 0, "open_bayer did not populate out_json");
    spk_string_free(open_json);
    check(spk::view::has_bayer(s.get()), "has_bayer must be true after open_bayer");

    spk::view::Request req{};
    req.target_space = "ProPhoto RGB";
    req.rgba16 = true;
    req.output_channels = 4;

    std::string e;
    spk::view::Result r_initial, r_warm, r_restored;
    check(spk::view::render(s.get(), req, r_initial, e), e);
    check(r_initial.width == h && r_initial.height == w,
          "flip=6 did not transpose Bayer dimensions");

    auto mean_rb_diff = [](const spk::view::Result& res) {
        const size_t n = size_t(res.width) * res.height;
        double acc = 0.0;
        for (size_t i = 0; i < n; ++i) {
            double r = double(read_u16_le(res.pixels, 4 * i + 0)) / 65535.0;
            double b = double(read_u16_le(res.pixels, 4 * i + 2)) / 65535.0;
            acc += (r - b);
        }
        return acc / double(n);
    };

    const double rb_initial = mean_rb_diff(r_initial);

    // Live GPU WB rebalance (warmer) without re-uploading Bayer or recreating session.
    check(spk::view::rebalance_bayer(s.get(), warm_scale, 0.85f, true, e), e);
    check(spk::view::render(s.get(), req, r_warm, e), e);
    const double rb_warm = mean_rb_diff(r_warm);
    check(rb_warm > rb_initial + 0.02,
          "warmer rebalance_bayer did not significantly raise R-B (" +
          std::to_string(rb_initial) + " -> " + std::to_string(rb_warm) + ")");

    // Restore original WB multipliers: output must be bit-identical to initial render.
    check(spk::view::rebalance_bayer(s.get(), neutral_scale, 0.85f, true, e), e);
    check(spk::view::render(s.get(), req, r_restored, e), e);
    check(r_restored.pixels == r_initial.pixels,
          "restoring original WB via rebalance_bayer was not bit-identical to initial render");

    // Suspending session drops GPU Bayer buffer cleanly; subsequent rebalance reports inactive.
    check(spk::view::suspend(s.get(), e), e);
    check(!spk::view::has_bayer(s.get()), "has_bayer must be false after suspend");
    std::string suspended_err;
    check(!spk::view::rebalance_bayer(s.get(), warm_scale, 0.85f, true, suspended_err),
          "rebalance_bayer must return false after suspend");

    std::printf("bayer_demosaic session live WB: initial R-B=%.4f -> warm R-B=%.4f -> restored bit-exact=%zu bytes, suspend clears GPU bayer\n",
                rb_initial, rb_warm, r_restored.pixels.size());
}

void test_rcd_strips_and_orientation(const std::string& resources) {
    using Engine = std::unique_ptr<spk_engine, decltype(&spk_engine_destroy)>;
    using Session = std::unique_ptr<spk_session, decltype(&spk_session_release)>;
    Engine engine(spk_engine_create(resources.c_str(), nullptr), spk_engine_destroy);
    check(bool(engine), spk_last_error(nullptr));

    constexpr uint32_t w = 39, h = 537;
    spk::view::BayerInput in;
    in.width = w;
    in.height = h;
    in.scale.fill(1.0f / 16384.0f);
    in.camera_to_output = {1, 0, 0, 0, 1, 0, 0, 0, 1};
    in.headroom = true;
    in.process_version = spk::view::ProcessVersion::Linear;
    std::vector<uint16_t> samples(w * h);
    in.bayer = samples.data();
    for (uint32_t y = 0; y < h; ++y) {
        for (uint32_t x = 0; x < w; ++x) {
            samples[y * w + x] = uint16_t(3000 + 400 * (y % 16) +
                                          18000 * ((x + (y % 16) / 2) % 7 < 3));
        }
    }

    std::vector<float> upright;
    std::string error;
    for (int flip = 0; flip < 8; ++flip) {
        in.flip = flip;
        Session session(spk::view::open_bayer(engine.get(), in, nullptr, 0, nullptr, nullptr),
                        spk_session_release);
        check(bool(session), spk_last_error(engine.get()));
        const uint32_t out_w = (flip & 4) ? h : w;
        const uint32_t out_h = (flip & 4) ? w : h;
        std::vector<float> actual;
        check(spk::view::read_source_roi(session.get(), 0, 0, out_w, out_h, false, actual, error), error);
        if (!flip) upright = actual;
        for (uint32_t y = 0; y < h; ++y) {
            for (uint32_t x = 0; x < w; ++x) {
                uint32_t dx = (flip & 1) ? w - 1 - x : x;
                uint32_t dy = (flip & 2) ? h - 1 - y : y;
                if (flip & 4) std::swap(dx, dy);
                const auto dst = 3u * (dy * out_w + dx);
                const auto c = in.cfa[2u * (y & 1u) + (x & 1u)];
                check(actual[dst + c] == samples[y * w + x] * in.scale[c],
                      "RCD changed a measured photosite or lost headroom");
                for (uint32_t k = 0; k < 3; ++k) {
                    check(std::isfinite(actual[dst + k]) &&
                          std::abs(actual[dst + k] - upright[3u * (y * w + x) + k]) <= 1e-6f,
                          "RCD orientation changed a pixel");
                }
            }
        }
    }

    // Identical periodic data in a strip's interior and around its seam.
    for (uint32_t y = 251; y <= 261; ++y) {
        for (uint32_t x = 0; x < 3 * w; ++x) {
            check(upright[y * 3 * w + x] == upright[(y - 128) * 3 * w + x],
                  "RCD strip boundary changed a repeated pixel");
        }
    }
    std::puts("RCD Bayer samples, headroom, strip overlap and all eight orientations passed.");
}

void test_highlight_reconstruction(const std::string& resources) {
    using Engine = std::unique_ptr<spk_engine, decltype(&spk_engine_destroy)>;
    using Session = std::unique_ptr<spk_session, decltype(&spk_session_release)>;
    Engine engine(spk_engine_create(resources.c_str(), nullptr), spk_engine_destroy);
    check(bool(engine), spk_last_error(nullptr));

    constexpr uint32_t w = 57, h = 529;
    spk::view::BayerInput input;
    input.width = w;
    input.height = h;
    input.flip = 6;
    input.black = {64, 512, 1024, 256};
    input.scale = {1.f / 40000.f, 1.f / 25000.f, 1.f / 25000.f, 1.f / 40000.f};
    input.camera_to_output = {1, 0, 0, 0, 1, 0, 0, 0, 1};
    input.headroom = true;
    input.process_version = spk::view::ProcessVersion::Linear;
    const std::array<float, 4> white{60064, 20512, 21024, 60256};
    std::vector<uint16_t> reference(w * h), clipped(w * h);
    for (uint32_t y = 0; y < h; ++y) {
        for (uint32_t x = 0; x < w; ++x) {
            const auto slot = 2u * (y & 1u) + (x & 1u);
            const auto channel = input.cfa[slot];
            const float scene = 0.32f + 0.015f * x + 0.0004f * (y % 16);
            reference[y * w + x] = uint16_t(input.black[slot] +
                (scene + 0.04f * (1.0f - float(channel))) / input.scale[slot]);
            clipped[y * w + x] = std::min(reference[y * w + x], uint16_t(white[slot]));
        }
    }

    const auto run = [&](const std::vector<uint16_t>& mosaic, const std::array<float, 4>& levels,
                         spk::view::ProcessVersion process_version) {
        auto recipe = input;
        recipe.bayer = mosaic.data();
        recipe.white = levels;
        recipe.process_version = process_version;
        Session session(spk::view::open_bayer(engine.get(), recipe, nullptr, 0, nullptr, nullptr),
                        spk_session_release);
        check(bool(session), spk_last_error(engine.get()));
        std::vector<float> values;
        std::string error;
        check(spk::view::read_source_roi(session.get(), 0, 0, h, w, false, values, error), error);
        return values;
    };
    const auto pv2 = spk::view::ProcessVersion::Linear;
    const auto pv1 = spk::view::ProcessVersion::Encoded;
    const auto expected = run(reference, {}, pv2);
    check(run(reference, {60064, 50512, 51024, 60256}, pv2) == expected,
          "uncut mosaic changed when sensor whites were supplied");
    check(run(clipped, white, pv1) == run(clipped, {}, pv1),
          "sensor highlight reconstruction changed PV1");
    const auto unrecovered = run(clipped, {}, pv2);
    const auto recovered = run(clipped, white, pv2);

    double before = 0, after = 0;
    size_t count = 0;
    for (uint32_t y = 0; y < h; ++y) {
        for (uint32_t x = 0; x < w; ++x) {
            const size_t index = 3u * (x * h + (h - 1 - y));
            const auto slot = 2u * (y & 1u) + (x & 1u);
            const auto channel = input.cfa[slot];
            check(std::isfinite(recovered[index + channel]), "non-finite reconstructed photosite");
            if (clipped[y * w + x] < white[slot]) {
                check(recovered[index + channel] == unrecovered[index + channel],
                      "reconstruction changed a valid photosite");
            } else if (x >= 35 && x < w - 2) {
                before += std::abs(expected[index + channel] - unrecovered[index + channel]);
                after += std::abs(expected[index + channel] - recovered[index + channel]);
                ++count;
            }
        }
    }
    check(count > 0 && after < 0.2 * before, "opposed estimate did not recover the clipped green ramp");
    std::printf("RAW highlights: %zu recovered photosites, mean linear error %.5f -> %.5f\n",
                count, before / count, after / count);
}

void test_guided_highlight_reconstruction(const std::string& resources) {
    using Engine = std::unique_ptr<spk_engine, decltype(&spk_engine_destroy)>;
    using Session = std::unique_ptr<spk_session, decltype(&spk_session_release)>;
    Engine engine(spk_engine_create(resources.c_str(), nullptr), spk_engine_destroy);
    check(bool(engine), spk_last_error(nullptr));

    // The neutral overexposed spot crosses the RCD strip seam at row 256.
    constexpr uint32_t w = 95, h = 527;
    spk::view::BayerInput input;
    input.width = w;
    input.height = h;
    input.black = {64, 512, 1024, 256};
    input.scale.fill(1.0f / 40000.f);
    input.white = {36064, 30112, 30624, 33056};
    input.camera_to_output = {1, 0, 0, 0, 1, 0, 0, 0, 1};
    input.headroom = true;
    std::vector<uint16_t> clipped(w * h), intact(w * h);
    std::vector<uint32_t> clipping((w * h + 31) / 32);
    for (uint32_t y = 0; y < h; ++y) {
        for (uint32_t x = 0; x < w; ++x) {
            const auto slot = 2u * (y & 1u) + (x & 1u);
            const float dx = (float(x) - 47.f) / 20.f;
            const float dy = (float(y) - 256.f) / 14.f;
            const float scene = 0.44f + 0.65f * std::exp(-0.5f * (dx * dx + dy * dy));
            const auto idx = y * w + x;
            intact[idx] = uint16_t(input.black[slot] + scene / input.scale[slot]);
            clipped[idx] = std::min(intact[idx], uint16_t(input.white[slot]));
        }
    }
    for (uint32_t y = 0; y + 1 < h; y += 2) {
        for (uint32_t x = 0; x + 1 < w; x += 2) {
            const auto i = y * w + x;
            if (clipped[i] < input.white[0] || clipped[i+1] < input.white[1] ||
                clipped[i+w] < input.white[2] || clipped[i+w+1] < input.white[3]) continue;
            for (uint32_t j : {i, i + 1, i + w, i + w + 1})
                clipping[j / 32] |= 1u << (j % 32);
        }
    }

    const auto run = [&](const auto& mosaic, const uint32_t* mask, spk::view::ProcessVersion version,
                         bool calibrated = true) {
        auto recipe = input;
        recipe.process_version = version;
        recipe.bayer = mosaic.data();
        if (!calibrated) recipe.white.fill(0.0f);
        Session session(spk::view::open_bayer(engine.get(), recipe, mask,
                            mask ? uint32_t(clipping.size()) : 0u, nullptr, nullptr),
                        spk_session_release);
        check(bool(session), spk_last_error(nullptr));
        std::vector<float> values;
        std::string error;
        check(spk::view::read_source_roi(session.get(), 0, 0, w, h, false, values, error), error);
        return values;
    };
    const auto pv1 = spk::view::ProcessVersion::Encoded;
    const auto pv2 = spk::view::ProcessVersion::Linear;
    check(run(clipped, clipping.data(), pv1) == run(clipped, nullptr, pv1),
          "full sensor clipping changed PV1");
    const auto opposed = run(clipped, nullptr, pv2);
    const auto guided = run(clipped, clipping.data(), pv2);
    const auto expected = run(intact, nullptr, pv2, false);
    double before = 0.0, after = 0.0, before_chroma = 0.0, after_chroma = 0.0;
    size_t count = 0;
    for (uint32_t i = 0; i < w * h; ++i) {
        const auto slot = 2u * ((i / w) & 1u) + ((i % w) & 1u);
        const auto c = input.cfa[slot];
        check(std::isfinite(guided[3u * i + c]), "non-finite Guided Laplacian photosite");
        if (clipped[i] < input.white[slot])
            check(guided[3u * i + c] == opposed[3u * i + c], "guided solver changed a measured photosite");
        if ((clipping[i / 32] & (1u << (i % 32))) == 0) continue;
        for (uint32_t k = 0; k < 3; ++k) {
            before += std::abs(expected[3u * i + k] - opposed[3u * i + k]);
            after += std::abs(expected[3u * i + k] - guided[3u * i + k]);
        }
        before_chroma += std::abs(opposed[3u * i] - opposed[3u * i + 1]);
        after_chroma += std::abs(guided[3u * i] - guided[3u * i + 1]);
        ++count;
    }
    check(count > 100 && after < 0.85 * before && after_chroma < 0.3 * before_chroma,
          "guided solver did not reconstruct the neutral all-channel clipping spot");
    std::vector<uint16_t> saturated(w * h);
    for (uint32_t i = 0; i < w * h; ++i) {
        const auto slot = 2u * ((i / w) & 1u) + ((i % w) & 1u);
        saturated[i] = uint16_t(input.white[slot]);
    }
    std::fill(clipping.begin(), clipping.end(), ~uint32_t(0));
    check(run(saturated, clipping.data(), pv2) == run(saturated, nullptr, pv2),
          "fully clipped frame without measured support changed");
    std::printf("Guided Laplacian: %zu fully clipped pixels, mean linear error %.5f -> %.5f, red-green %.5f -> %.5f\n",
                count, before / (3 * count), after / (3 * count), before_chroma / count, after_chroma / count);
}

void test_bayer_chroma_denoise(const std::string& resources) {
    using Engine = std::unique_ptr<spk_engine, decltype(&spk_engine_destroy)>;
    using Session = std::unique_ptr<spk_session, decltype(&spk_session_release)>;
    Engine engine(spk_engine_create(resources.c_str(), nullptr), spk_engine_destroy);
    check(bool(engine), spk_last_error(nullptr));

    // A noisy two-tone color chart exercises flat color, the hard vertical
    // edge and RCD seams at rows 256 and 512 (also after rotation).
    constexpr uint32_t w = 63, h = 533;
    const std::array<float, 3> left{0.191f, 0.160f, 0.214f}, right{0.631f, 0.466f, 0.442f};
    spk::view::BayerInput input;
    input.width = w;
    input.height = h;
    input.scale.fill(1.f / 32768.f);
    input.camera_to_output = {1, 0, 0, 0, 1, 0, 0, 0, 1};
    input.headroom = true;
    std::vector<uint16_t> clean(w * h), noisy(w * h);
    uint32_t rng = 37;
    for (uint32_t y = 0; y < h; ++y) {
        for (uint32_t x = 0; x < w; ++x) {
            const uint32_t color = input.cfa[2u * (y & 1u) + (x & 1u)];
            const auto level = (x < w / 2 ? left : right)[color];
            rng = 1664525u * rng + 1013904223u;
            const float perturb = color == 1 ? 0.f : (float(rng >> 16u) / 65535.f - 0.5f) * 0.020f;
            clean[y * w + x] = uint16_t(level / input.scale[color]);
            noisy[y * w + x] = uint16_t((level + perturb) / input.scale[color]);
        }
    }

    using ChromaMode = spk::view::BayerChromaMode;
    const auto run = [&](const auto& mosaic, ChromaMode mode, int flip, spk::view::ProcessVersion version) {
        auto recipe = input;
        recipe.bayer = mosaic.data();
        recipe.chroma_mode = mode;
        recipe.flip = flip;
        recipe.process_version = version;
        Session session(spk::view::open_bayer(engine.get(), recipe, nullptr, 0, nullptr, nullptr),
                        spk_session_release);
        check(bool(session), spk_last_error(nullptr));
        std::vector<float> pixels;
        std::string error;
        check(spk::view::read_source_roi(session.get(), 0, 0, flip & 4 ? h : w, flip & 4 ? w : h,
                                         false, pixels, error), error);
        return pixels;
    };
    const auto pv1 = spk::view::ProcessVersion::Encoded;
    const auto pv2 = spk::view::ProcessVersion::Linear;
    check(run(noisy, ChromaMode::Off, 0, pv1) == run(noisy, ChromaMode::DenoiseAndDefringe, 0, pv1),
          "chroma cleanup changed PV1");
    const auto expected = run(clean, ChromaMode::Off, 0, pv2);
    const auto raw = run(noisy, ChromaMode::Off, 0, pv2);
    const auto filtered = run(noisy, ChromaMode::Denoise, 0, pv2);
    const auto rotated = run(noisy, ChromaMode::Denoise, 6, pv2);
    const auto both = run(noisy, ChromaMode::DenoiseAndDefringe, 0, pv2);
    const auto both_rotated = run(noisy, ChromaMode::DenoiseAndDefringe, 6, pv2);
    const auto luma = [](const float* p) { return 0.2880f * p[0] + 0.7119f * p[1] + 0.0001f * p[2]; };
    double before = 0.0, after = 0.0, max_luma_error = 0.0;
    for (uint32_t y = 0; y < h; ++y) {
        for (uint32_t x = 0; x < w; ++x) {
            const size_t i = 3u * (y * w + x);
            const size_t j = 3u * (x * h + (h - 1 - y));
            for (uint32_t k = 0; k < 3; ++k) {
                check(std::abs(filtered[i+k] - rotated[j+k]) <= 1e-6f, "color strip orientation changed pixels");
                check(std::abs(both[i+k] - both_rotated[j+k]) <= 1e-6f, "defringe strip orientation changed pixels");
            }
            max_luma_error = std::max(max_luma_error, double(std::abs(luma(&raw[i]) - luma(&filtered[i]))));
            if (std::abs(int(x) - int(w / 2)) < 6 || x < 4 || x + 4 >= w) continue;
            for (uint32_t k : {0u, 2u}) {
                const double ideal = expected[i+k] - expected[i+1];
                const double a = (raw[i+k] - raw[i+1]) - ideal;
                const double b = (filtered[i+k] - filtered[i+1]) - ideal;
                before += a * a;
                after += b * b;
            }
        }
    }
    check(max_luma_error < 2e-6, "chroma filter changed scene luminance");
    check(after < 0.8 * before, "chroma filter did not reduce opponent variance against clean Bayer");
    std::printf("RAW chroma: opponent squared error ratio %.5f, maximum linear Y difference %.3e\n",
                after / before, max_luma_error);
}

void test_bayer_defringe(const std::string& resources) {
    std::string error;
    std::unique_ptr<spk::gpu::Gpu> gpu(spk::gpu::Gpu::create_vulkan(resources + "/vulkan", error));
    check(bool(gpu), error);
    constexpr uint32_t w = 47, h = 29, edge = 23;
    constexpr std::array<float, 3> y_weights{0.2880f, 0.7119f, 0.0001f};
    std::vector<float> strip(3 * w * h);
    for (uint32_t y = 0; y < h; ++y) {
        for (uint32_t x = 0; x < w; ++x) {
            const float level = x < edge ? 0.18f : 0.62f;
            const bool halo = x == edge - 1 && y >= 5 && y < 24;
            const bool purple_subject = x >= 4 && x < 15 && y >= 6 && y < 21;
            const float purple = halo || purple_subject ? 0.12f : 0.0f;
            const float base = level - purple * (y_weights[0] + y_weights[2]);
            const size_t i = 3u * (y * w + x);
            strip[i] = base + purple;
            strip[i + 1] = base;
            strip[i + 2] = base + purple;
        }
    }
    gpu->begin_frame();
    const auto input = gpu->upload(strip.data(), strip.size() * sizeof(float), error);
    check(bool(input), error);
    const auto buffer = gpu->alloc(strip.size() * sizeof(float), error);
    check(bool(buffer), error);
    const uint32_t meta[] = {w, h, w, 0, 1, 0, 0, h};
    const auto run = [&](const char* kernel) {
        std::vector<float> output(strip.size());
        check(gpu->dispatch(kernel, {spk::gpu::Arg::buf(input), spk::gpu::Arg::inline_bytes(meta, 8),
                                     spk::gpu::Arg::buf(buffer)}, size_t(w) * h, error), error);
        check(gpu->read(buffer.get(), 0, output.data(), output.size() * sizeof(float), error), error);
        return output;
    };
    const auto before = run("spk_bayer_chroma_denoise");
    const auto after = run("spk_bayer_chroma_defringe");
    gpu->end_frame();

    const auto luma = [&](const float* v) { return v[0]*y_weights[0] + v[1]*y_weights[1] + v[2]*y_weights[2]; };
    for (size_t i = 0; i < before.size(); i += 3)
        check(std::abs(luma(&after[i]) - luma(&before[i])) < 2e-6f, "defringe changed linear luminance");
    const auto purple = [](const float* v) { return std::min(v[0], v[2]) - v[1]; };
    const size_t subject = 3u * (14 * w + 10);
    const size_t normal_edge = 3u * (2 * w + edge - 1);
    const size_t fringe = 3u * (14 * w + edge - 1);
    for (uint32_t k = 0; k < 3; ++k) {
        check(before[subject+k] == after[subject+k], "defringe desaturated a flat purple subject");
        check(before[normal_edge+k] == after[normal_edge+k], "defringe colored a neutral luminance edge");
    }
    const float baseline = purple(&before[fringe]);
    const float corrected = purple(&after[fringe]);
    check(baseline > 0.10f && std::abs(corrected) < 0.13f * baseline,
          "defringe did not suppress the narrow purple halo");
    std::printf("RAW defringe: narrow purple halo %.5f -> %.5f, flat purple and neutral edge exact\n",
                baseline, corrected);
}

void benchmark_24mp_bayer(const std::string& resources) {
    using Engine = std::unique_ptr<spk_engine, decltype(&spk_engine_destroy)>;
    using Session = std::unique_ptr<spk_session, decltype(&spk_session_release)>;

    Engine engine(spk_engine_create(resources.c_str(), nullptr), spk_engine_destroy);
    check(bool(engine), spk_last_error(nullptr));

    const uint32_t w = 6000, h = 4000;
    const std::array<uint8_t, 4> cfa{0, 1, 1, 2};
    std::vector<uint16_t> bayer(size_t(w) * h, 4200u);

    spk::view::BayerInput in{};
    in.bayer = bayer.data();
    in.width = w;
    in.height = h;
    in.flip = 0;
    in.cfa = cfa;
    in.black = {512.f, 512.f, 512.f, 512.f};
    in.scale = {1.8f / 15000.f, 1.0f / 15000.f, 1.0f / 15000.f, 1.4f / 15000.f};
    in.camera_to_output = {
        0.92f, 0.05f, 0.03f,
        0.02f, 0.94f, 0.04f,
        0.01f, 0.08f, 0.91f
    };
    in.exposure_restore = 1.0f;
    in.headroom = true;
    in.half_size = false;

    auto t0 = std::chrono::steady_clock::now();
    Session s(spk::view::open_bayer(
                  engine.get(), in, nullptr, 0,
                  "{\"grain_active\":false,\"halation_active\":false,\"glare_active\":false}",
                  nullptr),
              spk_session_release);
    auto t1 = std::chrono::steady_clock::now();
    check(bool(s), spk_last_error(engine.get()));

    const std::array<float, 4> warm_scale{2.3f / 15000.f, 1.0f / 15000.f, 1.0f / 15000.f, 1.1f / 15000.f};
    std::string e;
    auto t2 = std::chrono::steady_clock::now();
    check(spk::view::rebalance_bayer(s.get(), warm_scale, 1.0f, true, e), e);
    auto t3 = std::chrono::steady_clock::now();

    double open_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
    double rebal_ms = std::chrono::duration<double, std::milli>(t3 - t2).count();
    std::printf("bayer_demosaic 24MP (6000x4000): open_bayer=%.2f ms, rebalance_bayer=%.2f ms\n",
                open_ms, rebal_ms);
}

} // namespace

int main(int argc, char** argv) {
    if (argc < 2) {
        std::fprintf(stderr, "usage: %s <resources_dir>\n", argc > 0 ? argv[0] : "spk_vulkan_bayer_demosaic");
        return 2;
    }
    try {
        const std::string resources = argv[1];
        test_kernel_parity(resources);
        test_session_live_wb_and_residency(resources);
        test_rcd_strips_and_orientation(resources);
        test_highlight_reconstruction(resources);
        test_guided_highlight_reconstruction(resources);
        test_bayer_chroma_denoise(resources);
        test_bayer_defringe(resources);
        benchmark_24mp_bayer(resources);
        return 0;
    } catch (const std::exception& ex) {
        std::fprintf(stderr, "FAIL: %s\n", ex.what());
        return 1;
    }
}
