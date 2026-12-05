// Bit-exact parity & 24MP A/B benchmark for shared-memory tiled FIR and
// coalesced horizontal IIR Vulkan kernels.
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <string>
#include <vector>

#include "gpu/gpu.hpp"
#include "gpu_vulkan_read.hpp"
#include "numeric.hpp"
#include "pipeline/blur.hpp"

namespace {

void set_disable_tiled_env(bool disable) {
#ifdef _WIN32
    _putenv_s("SPEKTRAFILM_DISABLE_TILED_BLUR", disable ? "1" : "0");
#else
    setenv("SPEKTRAFILM_DISABLE_TILED_BLUR", disable ? "1" : "0", 1);
#endif
}

std::vector<float> make_pattern(uint32_t h, uint32_t w, float bias = 0.0f) {
    std::vector<float> out(size_t(h) * w * 3);
    for (uint32_t y = 0; y < h; ++y) {
        for (uint32_t x = 0; x < w; ++x) {
            const size_t base = (size_t(y) * w + x) * 3;
            out[base + 0] = bias + 0.1f + 0.0031f * float((y * 17u + x * 13u) % 257u);
            out[base + 1] = bias + 0.2f + 0.0027f * float((y * 23u + x * 7u) % 251u);
            out[base + 2] = bias + 0.3f + 0.0019f * float((y * 11u + x * 29u) % 241u);
        }
    }
    return out;
}

bool assert_bitexact(const char* label, const std::vector<float>& ref,
                     const std::vector<float>& got, size_t count, std::string& error) {
    if (ref.size() < count || got.size() < count) {
        error = std::string(label) + ": size smaller than expected (" +
                std::to_string(ref.size()) + " vs " + std::to_string(got.size()) +
                ", need " + std::to_string(count) + ")";
        return false;
    }
    if (std::memcmp(ref.data(), got.data(), count * sizeof(float)) == 0)
        return true;
    for (size_t i = 0; i < count; ++i) {
        if (std::memcmp(&ref[i], &got[i], sizeof(float)) != 0) {
            error = std::string(label) + ": bit mismatch at index " + std::to_string(i) +
                    " (ref=" + std::to_string(ref[i]) + ", got=" + std::to_string(got[i]) + ")";
            return false;
        }
    }
    return true;
}

bool check_fir_tiled_parity(spk::gpu::Gpu* gpu, std::string& error) {
    struct Case { uint32_t h, w, radius; };
    const Case h_cases[] = {
        {1, 1, 0}, {1, 1, 4}, {3, 5, 1}, {17, 19, 9},
        {33, 257, 24}, {64, 513, 64},
    };
    const Case v_cases[] = {
        {1, 1, 0}, {1, 1, 4}, {5, 3, 1}, {17, 19, 9},
        {33, 35, 16}, {257, 65, 24},
    };
    const float mix[3] = {0.35f, 0.75f, 1.25f};
    auto wt_buf = gpu->upload(mix, sizeof mix, error);
    if (!wt_buf) return false;

    auto run_cases = [&](bool vertical, const Case* cases, size_t n_cases) -> bool {
        const char* tiled_kernel = vertical ? "spk_sep_fir_v_tiled" : "spk_sep_fir_h_tiled";
        for (size_t ci = 0; ci < n_cases; ++ci) {
            const uint32_t h = cases[ci].h, w = cases[ci].w, R = cases[ci].radius;
            const auto src_host = make_pattern(h, w);
            const auto acc_host = make_pattern(h, w, 0.5f);
            const size_t taps = size_t(2 * R + 1);
            std::vector<float> table(3 * taps);
            for (int c = 0; c < 3; ++c) {
                spk::Vec k;
                if (R > 0) {
                    const double sigma = std::max(0.2, double(R) / (3.0 + double(c) * 0.3));
                    spk::gaussian_kernel_1d(sigma, 3.0, k);
                }
                for (size_t i = 0; i < taps; ++i) {
                    if (R == 0) table[size_t(c) * taps + i] = 1.0f;
                    else if (i < k.size()) table[size_t(c) * taps + i] = float(k[i]);
                    else table[size_t(c) * taps + i] = float((i + 1) % 5) * 0.01f;
                }
            }
            auto src = gpu->upload(src_host.data(), src_host.size() * sizeof(float), error);
            auto acc = gpu->upload(acc_host.data(), acc_host.size() * sizeof(float), error);
            auto wbuf = gpu->upload(table.data(), table.size() * sizeof(float), error);
            auto out_ref = gpu->alloc(src_host.size() * sizeof(float), error);
            auto out_got = gpu->alloc(src_host.size() * sizeof(float), error);
            if (!src || !acc || !wbuf || !out_ref || !out_got) return false;

            const size_t n_tiled = vertical
                ? size_t((w + 15u) / 16u) * size_t((h + 15u) / 16u) * 256u
                : size_t((w + 255u) / 256u) * size_t(h) * 256u;

            for (uint32_t mirror : {0u, 1u}) {
                for (uint32_t accumulate : {0u, 1u}) {
                    const uint32_t meta[6] = {h, w, R, vertical ? 0u : 1u, accumulate, mirror};
                    if (!gpu->dispatch("spk_sep_fir_acc",
                                       {spk::gpu::Arg::buf(src), spk::gpu::Arg::buf(wbuf),
                                        spk::gpu::Arg::buf(acc), spk::gpu::Arg::buf(wt_buf),
                                        spk::gpu::Arg::inline_bytes(meta, 6), spk::gpu::Arg::buf(out_ref)},
                                       size_t(h) * w, error)) return false;
                    if (!gpu->dispatch(tiled_kernel,
                                       {spk::gpu::Arg::buf(src), spk::gpu::Arg::buf(wbuf),
                                        spk::gpu::Arg::buf(acc), spk::gpu::Arg::buf(wt_buf),
                                        spk::gpu::Arg::inline_bytes(meta, 6), spk::gpu::Arg::buf(out_got)},
                                       n_tiled, error)) return false;
                    std::vector<float> ref_v, got_v;
                    if (!read_test_buffer(gpu, out_ref, ref_v, error) ||
                        !read_test_buffer(gpu, out_got, got_v, error)) return false;
                    const std::string tag = std::string(tiled_kernel) + "_" + std::to_string(h) + "x" +
                                            std::to_string(w) + "_R" + std::to_string(R) +
                                            "_m" + std::to_string(mirror) + "_a" + std::to_string(accumulate);
                    if (!assert_bitexact(tag.c_str(), ref_v, got_v, src_host.size(), error)) return false;
                }
            }
        }
        return true;
    };

    if (!run_cases(false, h_cases, std::size(h_cases))) return false;
    if (!run_cases(true, v_cases, std::size(v_cases))) return false;
    std::printf("FIR tiled parity: %zu horizontal + %zu vertical shapes bit-exact\n",
                std::size(h_cases) * 4, std::size(v_cases) * 4);
    return true;
}

bool check_iir_h_tiled_parity(spk::gpu::Gpu* gpu, std::string& error) {
    struct Shape { uint32_t h, w; };
    const Shape shapes[] = {
        {1, 1}, {1, 7}, {3, 17}, {15, 33}, {32, 48}, {33, 65}, {73, 129},
    };
    const double sigma_sets[][3] = {
        {3.5, 12.0, 45.0},
        {130.0, 130.0, 130.0},
    };
    const uint32_t active_sets[][3] = {
        {1u, 1u, 1u},
        {1u, 0u, 1u},
        {0u, 0u, 0u},
    };
    const float mix[3] = {0.4f, 0.8f, 1.15f};
    auto wt_buf = gpu->upload(mix, sizeof mix, error);
    if (!wt_buf) return false;

    size_t checks = 0;
    for (const auto& shape : shapes) {
        const auto src_host = make_pattern(shape.h, shape.w);
        const auto acc_host = make_pattern(shape.h, shape.w, 0.25f);
        auto src = gpu->upload(src_host.data(), src_host.size() * sizeof(float), error);
        auto acc = gpu->upload(acc_host.data(), acc_host.size() * sizeof(float), error);
        auto out_ref = gpu->alloc(src_host.size() * sizeof(float), error);
        auto out_got = gpu->alloc(src_host.size() * sizeof(float), error);
        auto alias_ref = gpu->alloc(src_host.size() * sizeof(float), error);
        auto alias_got = gpu->alloc(src_host.size() * sizeof(float), error);
        if (!src || !acc || !out_ref || !out_got || !alias_ref || !alias_got) return false;

        for (const auto& sigmas : sigma_sets) {
            float coef[24] = {};
            for (int c = 0; c < 3; ++c) {
                double b[4];
                spk::yvv_coeffs(sigmas[c], b);
                for (int j = 0; j < 4; ++j) {
                    const float hi = float(b[j]);
                    const float lo = float(b[j] - double(hi));
                    coef[8 * c + 2 * j] = hi;
                    coef[8 * c + 2 * j + 1] = lo;
                }
            }
            auto coef_buf = gpu->upload(coef, sizeof coef, error);
            if (!coef_buf) return false;

            for (const auto& act : active_sets) {
                auto act_buf = gpu->upload_u32(act, 3, error);
                if (!act_buf) return false;
                for (uint32_t accumulate : {0u, 1u}) {
                    const uint32_t meta[4] = {shape.h, shape.w, accumulate, 1u};
                    const size_t n_tiled = size_t((shape.h + 31u) / 32u) * 128u;
                    if (!gpu->dispatch("spk_iir_df_acc",
                                       {spk::gpu::Arg::buf(src), spk::gpu::Arg::buf(coef_buf),
                                        spk::gpu::Arg::buf(act_buf), spk::gpu::Arg::buf(acc),
                                        spk::gpu::Arg::buf(wt_buf), spk::gpu::Arg::inline_bytes(meta, 4),
                                        spk::gpu::Arg::buf(out_ref)},
                                       size_t(shape.h) * 3u, error)) return false;
                    if (!gpu->dispatch("spk_iir_h_tiled",
                                       {spk::gpu::Arg::buf(src), spk::gpu::Arg::buf(coef_buf),
                                        spk::gpu::Arg::buf(act_buf), spk::gpu::Arg::buf(acc),
                                        spk::gpu::Arg::buf(wt_buf), spk::gpu::Arg::inline_bytes(meta, 4),
                                        spk::gpu::Arg::buf(out_got)},
                                       n_tiled, error)) return false;
                    std::vector<float> ref_v, got_v;
                    if (!read_test_buffer(gpu, out_ref, ref_v, error) ||
                        !read_test_buffer(gpu, out_got, got_v, error)) return false;
                    const std::string tag = "iir_h_" + std::to_string(shape.h) + "x" +
                                            std::to_string(shape.w) + "_a" + std::to_string(accumulate);
                    if (!assert_bitexact(tag.c_str(), ref_v, got_v, src_host.size(), error)) return false;
                    ++checks;

                    // Test in-place aliasing (image_data == output_data).
                    if (accumulate == 0u && act[1] == 1u) {
                        const size_t copy_bytes = src_host.size() * sizeof(float);
                        if (!gpu->copy(alias_ref.get(), 0, src.get(), 0, copy_bytes, error) ||
                            !gpu->copy(alias_got.get(), 0, src.get(), 0, copy_bytes, error)) return false;
                        if (!gpu->dispatch("spk_iir_df_acc",
                                           {spk::gpu::Arg::buf(alias_ref), spk::gpu::Arg::buf(coef_buf),
                                            spk::gpu::Arg::buf(act_buf), spk::gpu::Arg::buf(acc),
                                            spk::gpu::Arg::buf(wt_buf), spk::gpu::Arg::inline_bytes(meta, 4),
                                            spk::gpu::Arg::buf(alias_ref)},
                                           size_t(shape.h) * 3u, error)) return false;
                        if (!gpu->dispatch("spk_iir_h_tiled",
                                           {spk::gpu::Arg::buf(alias_got), spk::gpu::Arg::buf(coef_buf),
                                            spk::gpu::Arg::buf(act_buf), spk::gpu::Arg::buf(acc),
                                            spk::gpu::Arg::buf(wt_buf), spk::gpu::Arg::inline_bytes(meta, 4),
                                            spk::gpu::Arg::buf(alias_got)},
                                           n_tiled, error)) return false;
                        if (!read_test_buffer(gpu, alias_ref, ref_v, error) ||
                            !read_test_buffer(gpu, alias_got, got_v, error)) return false;
                        if (!assert_bitexact((tag + "_alias").c_str(), ref_v, got_v, src_host.size(), error)) return false;
                        ++checks;
                    }
                }
            }
        }
    }
    std::printf("IIR horizontal tiled parity: %zu cases bit-exact\n", checks);
    return true;
}

bool check_blur_api_and_vram(spk::gpu::Gpu* gpu, std::string& error) {
    const uint32_t h = 97, w = 273;
    const auto host_src = make_pattern(h, w);
    spk::Image img;
    img.h = h; img.w = w; img.c = 3;
    img.buf = gpu->upload(host_src.data(), host_src.size() * sizeof(float), error);
    if (!img.buf) return false;

    spk::Blur blur(gpu);
    const std::vector<spk::Blur::Component> comps = {
        {{0.4, 0.3, 0.2}, {1.2, 2.1, 4.5}},
        {{0.3, 0.4, 0.5}, {8.0, 12.0, 18.0}},
        {{0.3, 0.3, 0.3}, {2.8, 1.5, 0.9}},
    };

    auto run_mixture = [&](bool disable_tiled, std::vector<float>& pixels, uint64_t& peak_bytes) -> bool {
        set_disable_tiled_env(disable_tiled);
        const uint64_t obs = gpu->begin_memory_observation();
        spk::Image out;
        if (!blur.mixture(img, comps, out, error)) return false;
        if (!gpu->flush(error)) return false;
        const auto mem = gpu->end_memory_observation(obs);
        peak_bytes = mem.live_peak;
        return read_test_buffer(gpu, out.buf, pixels, error);
    };

    std::vector<float> ref_px, got_px;
    uint64_t ref_peak = 0, got_peak = 0;
    if (!run_mixture(true, ref_px, ref_peak) || !run_mixture(false, got_px, got_peak)) {
        set_disable_tiled_env(false);
        return false;
    }
    set_disable_tiled_env(false);
    if (!assert_bitexact("blur_mixture", ref_px, got_px, host_src.size(), error)) return false;
    if (got_peak > ref_peak) {
        error = "tiled blur increased peak VRAM: got " + std::to_string(got_peak) +
                " > ref " + std::to_string(ref_peak);
        return false;
    }
    std::printf("Blur::mixture API parity bit-exact; live peak %llu B <= ref %llu B\n",
                static_cast<unsigned long long>(got_peak),
                static_cast<unsigned long long>(ref_peak));
    return true;
}

template <class Fn>
double time_warm_ms(spk::gpu::Gpu* gpu, Fn&& fn, int warmup, int iters, std::string& error) {
    for (int i = 0; i < warmup; ++i) {
        if (!fn() || !gpu->flush(error)) return -1.0;
    }
    const auto t0 = std::chrono::steady_clock::now();
    for (int i = 0; i < iters; ++i) {
        if (!fn() || !gpu->flush(error)) return -1.0;
    }
    const auto t1 = std::chrono::steady_clock::now();
    return std::chrono::duration<double, std::milli>(t1 - t0).count() / double(iters);
}

bool run_24mp_bench(spk::gpu::Gpu* gpu, std::string& error) {
    const uint32_t h = 4000, w = 6000;
    const size_t n_floats = size_t(h) * w * 3;
    std::vector<float> host(n_floats, 0.25f);
    spk::Image img;
    img.h = h; img.w = w; img.c = 3;
    img.buf = gpu->upload(host.data(), n_floats * sizeof(float), error);
    auto out_buf = gpu->alloc(n_floats * sizeof(float), error);
    if (!img.buf || !out_buf) return false;

    const double sigma_fir[3] = {2.8, 2.8, 2.8};
    const double sigma_iir[3] = {25.0, 25.0, 25.0};
    spk::Vec weights;
    const size_t R = spk::gaussian_kernel_1d(2.8, 3.0, weights);
    std::vector<float> table(3 * weights.size());
    for (int c = 0; c < 3; ++c)
        for (size_t i = 0; i < weights.size(); ++i)
            table[size_t(c) * weights.size() + i] = float(weights[i]);
    auto w_buf = gpu->upload(table.data(), table.size() * sizeof(float), error);
    const float ones[3] = {1.0f, 1.0f, 1.0f};
    auto wt_buf = gpu->upload(ones, sizeof ones, error);

    float coef[24] = {};
    const uint32_t act[3] = {1u, 1u, 1u};
    for (int c = 0; c < 3; ++c) {
        double b[4];
        spk::yvv_coeffs(25.0, b);
        for (int j = 0; j < 4; ++j) {
            const float hi = float(b[j]);
            coef[8 * c + 2 * j] = hi;
            coef[8 * c + 2 * j + 1] = float(b[j] - double(hi));
        }
    }
    auto coef_buf = gpu->upload(coef, sizeof coef, error);
    auto act_buf = gpu->upload_u32(act, 3, error);
    if (!w_buf || !wt_buf || !coef_buf || !act_buf) return false;

    const uint32_t meta_fv[6] = {h, w, uint32_t(R), 0u, 0u, 0u};
    const uint32_t meta_fh[6] = {h, w, uint32_t(R), 1u, 0u, 0u};
    const uint32_t meta_ih[4] = {h, w, 0u, 1u};

    auto fir_v_untiled = time_warm_ms(gpu, [&] {
        return gpu->dispatch("spk_sep_fir_acc",
                             {spk::gpu::Arg::buf(img.buf), spk::gpu::Arg::buf(w_buf), spk::gpu::Arg::buf(img.buf),
                              spk::gpu::Arg::buf(wt_buf), spk::gpu::Arg::inline_bytes(meta_fv, 6), spk::gpu::Arg::buf(out_buf)},
                             size_t(h) * w, error);
    }, 2, 10, error);
    auto fir_v_tiled = time_warm_ms(gpu, [&] {
        return gpu->dispatch("spk_sep_fir_v_tiled",
                             {spk::gpu::Arg::buf(img.buf), spk::gpu::Arg::buf(w_buf), spk::gpu::Arg::buf(img.buf),
                              spk::gpu::Arg::buf(wt_buf), spk::gpu::Arg::inline_bytes(meta_fv, 6), spk::gpu::Arg::buf(out_buf)},
                             size_t((w + 15u) / 16u) * size_t((h + 15u) / 16u) * 256u, error);
    }, 2, 10, error);
    auto fir_h_untiled = time_warm_ms(gpu, [&] {
        return gpu->dispatch("spk_sep_fir_acc",
                             {spk::gpu::Arg::buf(img.buf), spk::gpu::Arg::buf(w_buf), spk::gpu::Arg::buf(img.buf),
                              spk::gpu::Arg::buf(wt_buf), spk::gpu::Arg::inline_bytes(meta_fh, 6), spk::gpu::Arg::buf(out_buf)},
                             size_t(h) * w, error);
    }, 2, 10, error);
    auto fir_h_tiled = time_warm_ms(gpu, [&] {
        return gpu->dispatch("spk_sep_fir_h_tiled",
                             {spk::gpu::Arg::buf(img.buf), spk::gpu::Arg::buf(w_buf), spk::gpu::Arg::buf(img.buf),
                              spk::gpu::Arg::buf(wt_buf), spk::gpu::Arg::inline_bytes(meta_fh, 6), spk::gpu::Arg::buf(out_buf)},
                             size_t((w + 255u) / 256u) * size_t(h) * 256u, error);
    }, 2, 10, error);
    auto iir_h_untiled = time_warm_ms(gpu, [&] {
        return gpu->dispatch("spk_iir_df_acc",
                             {spk::gpu::Arg::buf(img.buf), spk::gpu::Arg::buf(coef_buf), spk::gpu::Arg::buf(act_buf),
                              spk::gpu::Arg::buf(img.buf), spk::gpu::Arg::buf(wt_buf),
                              spk::gpu::Arg::inline_bytes(meta_ih, 4), spk::gpu::Arg::buf(out_buf)},
                             size_t(h) * 3u, error);
    }, 2, 5, error);
    auto iir_h_tiled = time_warm_ms(gpu, [&] {
        return gpu->dispatch("spk_iir_h_tiled",
                             {spk::gpu::Arg::buf(img.buf), spk::gpu::Arg::buf(coef_buf), spk::gpu::Arg::buf(act_buf),
                              spk::gpu::Arg::buf(img.buf), spk::gpu::Arg::buf(wt_buf),
                              spk::gpu::Arg::inline_bytes(meta_ih, 4), spk::gpu::Arg::buf(out_buf)},
                             size_t((h + 31u) / 32u) * 128u, error);
    }, 2, 5, error);

    spk::Blur blur(gpu);
    auto run_blur_iir = [&](bool disable) {
        set_disable_tiled_env(disable);
        return time_warm_ms(gpu, [&] {
            spk::Image out;
            return blur.gaussian(img, sigma_iir, out, error);
        }, 2, 5, error);
    };
    auto run_blur_fir = [&](bool disable) {
        set_disable_tiled_env(disable);
        return time_warm_ms(gpu, [&] {
            spk::Image out;
            return blur.gaussian(img, sigma_fir, out, error);
        }, 2, 5, error);
    };
    const double blur_fir_untiled = run_blur_fir(true);
    const double blur_fir_tiled = run_blur_fir(false);
    const double blur_iir_untiled = run_blur_iir(true);
    const double blur_iir_tiled = run_blur_iir(false);
    set_disable_tiled_env(false);

    if (fir_v_untiled < 0 || fir_v_tiled < 0 || fir_h_untiled < 0 || fir_h_tiled < 0 ||
        iir_h_untiled < 0 || iir_h_tiled < 0 || blur_fir_untiled < 0 || blur_fir_tiled < 0 ||
        blur_iir_untiled < 0 || blur_iir_tiled < 0)
        return false;

    std::printf("24MP (6000x4000) Bench:\n");
    std::printf("  FIR-V (R=%zu):   untiled=%.2f ms, tiled=%.2f ms (%.2fx)\n",
                R, fir_v_untiled, fir_v_tiled, fir_v_untiled / fir_v_tiled);
    std::printf("  FIR-H (R=%zu):   untiled=%.2f ms, tiled=%.2f ms (%.2fx)\n",
                R, fir_h_untiled, fir_h_tiled, fir_h_untiled / fir_h_tiled);
    std::printf("  Blur::fir (V+H): untiled=%.2f ms, tiled=%.2f ms (%.2fx)\n",
                blur_fir_untiled, blur_fir_tiled, blur_fir_untiled / blur_fir_tiled);
    std::printf("  IIR-H (s=25):    untiled=%.2f ms, tiled=%.2f ms (%.2fx)\n",
                iir_h_untiled, iir_h_tiled, iir_h_untiled / iir_h_tiled);
    std::printf("  Blur::iir (H+V): untiled=%.2f ms, tiled=%.2f ms (%.2fx)\n",
                blur_iir_untiled, blur_iir_tiled, blur_iir_untiled / blur_iir_tiled);
    return true;
}

}  // namespace

int main(int argc, char** argv) {
    if (argc < 2) {
        std::fprintf(stderr, "usage: %s <vulkan-shader-dir> [--bench]\n", argv[0]);
        return 2;
    }
    const bool bench = (argc >= 3 && std::strcmp(argv[2], "--bench") == 0);
    const std::string shader_dir = std::string(argv[1]) + "/vulkan";
    std::string error;
    std::unique_ptr<spk::gpu::Gpu> gpu(spk::gpu::Gpu::create_vulkan(shader_dir, error));
    if (!gpu) {
        std::fprintf(stderr, "create_vulkan: %s\n", error.c_str());
        return 1;
    }
    std::string math_detail;
    if (!gpu->check_math_mode(math_detail)) {
        std::fprintf(stderr, "check_math_mode: %s\n", math_detail.c_str());
        return 1;
    }

    if (!check_fir_tiled_parity(gpu.get(), error) ||
        !check_iir_h_tiled_parity(gpu.get(), error) ||
        !check_blur_api_and_vram(gpu.get(), error)) {
        std::fprintf(stderr, "FAILED: %s\n", error.c_str());
        return 1;
    }
    if (bench && !run_24mp_bench(gpu.get(), error)) {
        std::fprintf(stderr, "BENCH FAILED: %s\n", error.c_str());
        return 1;
    }
    return 0;
}
