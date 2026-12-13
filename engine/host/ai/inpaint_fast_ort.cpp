// inpaint_fast_ort.cpp -- Tier-1 (fast) Big-LaMa ONNX Runtime adapter.
#include "ai/inpaint_fast_ort.hpp"
#include "ai/ai_runtime.hpp"
#include "ai/ort_session.hpp"

#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cmath>
#include <cctype>
#include <string>
#include <vector>

namespace spkhost::ai {
namespace {

std::string lower_ascii(std::string s) {
    for (char& c : s) c = char(std::tolower(static_cast<unsigned char>(c)));
    return s;
}

uint32_t normalize_model_edge(uint32_t edge) {
    if (edge == 0) edge = 512;
    edge = std::clamp<uint32_t>(edge, 256u, 1024u);
    return (edge + 7u) & ~7u;
}

// Bilinear resample for tightly packed HWC float32 RGB [0, 1] -> NCHW [1, 3, dh, dw].
void rgb_hwc_to_nchw_resized(const float* src, uint32_t sw, uint32_t sh,
                             float* dst_nchw, uint32_t dw, uint32_t dh) {
    const size_t plane = size_t(dw) * size_t(dh);
    const double sx = double(sw) / double(dw);
    const double sy = double(sh) / double(dh);
    for (uint32_t y = 0; y < dh; ++y) {
        const double fy = (double(y) + 0.5) * sy - 0.5;
        int y0 = int(std::floor(fy));
        double wy = fy - double(y0);
        if (y0 < 0) { y0 = 0; wy = 0.0; }
        const int y1 = std::min<int>(int(sh) - 1, y0 + 1);
        for (uint32_t x = 0; x < dw; ++x) {
            const double fx = (double(x) + 0.5) * sx - 0.5;
            int x0 = int(std::floor(fx));
            double wx = fx - double(x0);
            if (x0 < 0) { x0 = 0; wx = 0.0; }
            const int x1 = std::min<int>(int(sw) - 1, x0 + 1);
            const float* p00 = src + (size_t(y0) * sw + x0) * 3;
            const float* p10 = src + (size_t(y0) * sw + x1) * 3;
            const float* p01 = src + (size_t(y1) * sw + x0) * 3;
            const float* p11 = src + (size_t(y1) * sw + x1) * 3;
            const size_t at = size_t(y) * dw + x;
            for (int c = 0; c < 3; ++c) {
                const double top = double(p00[c]) * (1.0 - wx) + double(p10[c]) * wx;
                const double bot = double(p01[c]) * (1.0 - wx) + double(p11[c]) * wx;
                const float v = float(top * (1.0 - wy) + bot * wy);
                dst_nchw[size_t(c) * plane + at] = std::clamp(v, 0.0f, 1.0f);
            }
        }
    }
}

// Conservative max-coverage mask downsample so thin strokes are never dropped.
void mask_to_nchw_resized(const uint8_t* src, uint32_t sw, uint32_t sh,
                          float* dst_nchw, uint32_t dw, uint32_t dh) {
    const double sx = double(sw) / double(dw);
    const double sy = double(sh) / double(dh);
    for (uint32_t y = 0; y < dh; ++y) {
        const uint32_t sy0 = uint32_t(std::max<int>(0, int(std::floor(double(y) * sy))));
        const uint32_t sy1 = uint32_t(std::min<int>(int(sh), std::max<int>(int(sy0) + 1, int(std::ceil(double(y + 1) * sy)))));
        for (uint32_t x = 0; x < dw; ++x) {
            const uint32_t sx0 = uint32_t(std::max<int>(0, int(std::floor(double(x) * sx))));
            const uint32_t sx1 = uint32_t(std::min<int>(int(sw), std::max<int>(int(sx0) + 1, int(std::ceil(double(x + 1) * sx)))));
            uint8_t hit = 0;
            for (uint32_t yy = sy0; yy < sy1 && !hit; ++yy) {
                const uint8_t* row = src + size_t(yy) * sw;
                for (uint32_t xx = sx0; xx < sx1; ++xx) {
                    if (row[xx] > 0) { hit = 1; break; }
                }
            }
            dst_nchw[size_t(y) * dw + x] = hit ? 1.0f : 0.0f;
        }
    }
}

// Bilinear NCHW [1, 3, sh, sw] -> HWC [dh, dw, 3], normalized into [0, 1].
void nchw_to_rgb_hwc_resized(const float* src_nchw, uint32_t sw, uint32_t sh, float scale,
                             float* dst_hwc, uint32_t dw, uint32_t dh) {
    const size_t plane = size_t(sw) * size_t(sh);
    const double sx = double(sw) / double(dw);
    const double sy = double(sh) / double(dh);
    for (uint32_t y = 0; y < dh; ++y) {
        const double fy = (double(y) + 0.5) * sy - 0.5;
        int y0 = int(std::floor(fy));
        double wy = fy - double(y0);
        if (y0 < 0) { y0 = 0; wy = 0.0; }
        const int y1 = std::min<int>(int(sh) - 1, y0 + 1);
        for (uint32_t x = 0; x < dw; ++x) {
            const double fx = (double(x) + 0.5) * sx - 0.5;
            int x0 = int(std::floor(fx));
            double wx = fx - double(x0);
            if (x0 < 0) { x0 = 0; wx = 0.0; }
            const int x1 = std::min<int>(int(sw) - 1, x0 + 1);
            const size_t i00 = size_t(y0) * sw + x0;
            const size_t i10 = size_t(y0) * sw + x1;
            const size_t i01 = size_t(y1) * sw + x0;
            const size_t i11 = size_t(y1) * sw + x1;
            float* dst = dst_hwc + (size_t(y) * dw + x) * 3u;
            for (int c = 0; c < 3; ++c) {
                const float* ch = src_nchw + size_t(c) * plane;
                const double top = double(ch[i00]) * (1.0 - wx) + double(ch[i10]) * wx;
                const double bot = double(ch[i01]) * (1.0 - wx) + double(ch[i11]) * wx;
                const float v = float(top * (1.0 - wy) + bot * wy) * scale;
                dst[c] = std::clamp(v, 0.0f, 1.0f);
            }
        }
    }
}

bool execute_lama_session(OrtSessionWrapper& session,
                          const FastInpaintInput& input,
                          FastInpaintOutput& out,
                          std::string& error) {
    const auto& in_names = session.input_names();
    if (in_names.size() < 2) {
        error = "inpaint-fast model must declare at least 2 inputs (image, mask)";
        return false;
    }

    const uint32_t edge = normalize_model_edge(input.model_edge);
    const size_t model_pixels = size_t(edge) * size_t(edge);
    std::vector<float> img_nchw(model_pixels * 3u);
    std::vector<float> mask_nchw(model_pixels);

    rgb_hwc_to_nchw_resized(input.rgb_srgb.data(), input.width, input.height,
                            img_nchw.data(), edge, edge);
    mask_to_nchw_resized(input.mask.data(), input.width, input.height,
                         mask_nchw.data(), edge, edge);

    std::vector<FloatTensorView> views(in_names.size());
    int image_slot = -1;
    int mask_slot = -1;
    for (size_t i = 0; i < in_names.size(); ++i) {
        const std::string low = lower_ascii(in_names[i]);
        if (mask_slot < 0 && low.find("mask") != std::string::npos) mask_slot = int(i);
        else if (image_slot < 0 && (low.find("image") != std::string::npos || low.find("img") != std::string::npos)) {
            image_slot = int(i);
        }
    }
    if (image_slot < 0) image_slot = (mask_slot == 0) ? 1 : 0;
    if (mask_slot < 0) mask_slot = (image_slot == 0) ? 1 : 0;

    views[size_t(image_slot)] = FloatTensorView{
        in_names[size_t(image_slot)], img_nchw.data(), img_nchw.size(),
        {1, 3, int64_t(edge), int64_t(edge)},
    };
    views[size_t(mask_slot)] = FloatTensorView{
        in_names[size_t(mask_slot)], mask_nchw.data(), mask_nchw.size(),
        {1, 1, int64_t(edge), int64_t(edge)},
    };

    const auto t0 = std::chrono::steady_clock::now();
    std::vector<FloatTensorOutput> outputs;
    if (!session.run_multi_float(views, outputs, error)) return false;
    out.infer_ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count();
    out.provider = session.provider();

    if (outputs.empty() || outputs[0].data.size() < model_pixels * 3u) {
        error = "inpaint-fast model returned an unexpected output tensor";
        return false;
    }

    const std::vector<float>& raw = outputs[0].data;
    float max_val = 0.0f;
    double unmasked_in_sum = 0.0;
    double unmasked_out_sum = 0.0;
    size_t unmasked_count = 0;
    for (size_t i = 0; i < model_pixels; ++i) {
        if (mask_nchw[i] < 0.5f) {
            unmasked_in_sum += double(img_nchw[i]) + double(img_nchw[model_pixels + i]) + double(img_nchw[2u * model_pixels + i]);
            unmasked_out_sum += double(raw[i]) + double(raw[model_pixels + i]) + double(raw[2u * model_pixels + i]);
            ++unmasked_count;
        }
    }
    for (size_t i = 0; i < model_pixels * 3u; ++i) {
        max_val = std::max(max_val, raw[i]);
    }

    // Carve/LaMa-ONNX exports output [0, 255]; PyTorch exports sometimes output [0, 1].
    float scale = 1.0f;
    if (max_val > 2.0f) {
        scale = 1.0f / 255.0f;
    } else if (unmasked_count > 16) {
        const double mean_in = unmasked_in_sum / double(unmasked_count * 3u);
        const double mean_out = unmasked_out_sum / double(unmasked_count * 3u);
        if (mean_in > 0.02 && mean_out > mean_in * 16.0) {
            scale = 1.0f / 255.0f;
        }
    }

    out.rgb_srgb.resize(size_t(input.width) * size_t(input.height) * 3u);
    nchw_to_rgb_hwc_resized(raw.data(), edge, edge, scale,
                            out.rgb_srgb.data(), input.width, input.height);
    return true;
}

bool validate_input(const FastInpaintInput& input, std::string& error) {
    if (input.width == 0 || input.height == 0) {
        error = "invalid inpaint ROI dimensions";
        return false;
    }
    const size_t pixels = size_t(input.width) * size_t(input.height);
    if (input.rgb_srgb.size() != pixels * 3u || input.mask.size() != pixels) {
        error = "inpaint ROI buffer size mismatch";
        return false;
    }
    return true;
}

}  // namespace

void FastInpaintBatch::release() {
    if (pending_) AiRuntime::instance().unload_task("inpaint-fast");
    pending_ = false;
}

static bool run_inpaint(const std::string& task, const FastInpaintInput& input,
                        FastInpaintOutput& out, std::string& error, FastInpaintBatch* batch) {
    if (!validate_input(input, error)) return false;
    auto& rt = AiRuntime::instance();
    if (!rt.has_task_model(task)) {
        error = task + " model pack is not installed";
        return false;
    }
    bool gpu = false;
    using Clock = std::chrono::steady_clock;
    const auto started = Clock::now();
    auto ready = started;
    const bool ok = rt.with_ort_session(
        task,
        {},
        [&](OrtSessionWrapper& session, std::string& run_error) {
            ready = Clock::now();
            gpu = !session.provider().empty() && session.provider() != "CPU";
            if (gpu && batch) batch->mark_gpu_used();
            return execute_lama_session(session, input, out, run_error);
        },
        error);
    // Unload outside the session mutex. A replay releases its GPU arena
    // before Vulkan renders the frame, including on error or cancellation.
    if (gpu && !batch) rt.unload_task(task);
    if (ok && Clock::now() - started >= std::chrono::milliseconds(250)) {
        std::fprintf(stderr, "clearroll-host info: %s provider=%s prepare_ms=%.1f inference_ms=%.1f\n",
                     task.c_str(), out.provider.c_str(),
                     std::chrono::duration<double, std::milli>(ready - started).count(), out.infer_ms);
    }
    return ok;
}

bool run_onnx_inpaint(const std::string& task, const FastInpaintInput& input,
                      FastInpaintOutput& out, std::string& error) {
    return run_inpaint(task, input, out, error, nullptr);
}

bool run_fast_inpaint(const FastInpaintInput& input, FastInpaintOutput& out, std::string& error,
                      FastInpaintBatch* batch) {
    return run_inpaint("inpaint-fast", input, out, error, batch);
}

bool run_fast_inpaint_with_model(const std::string& model_path,
                                 const FastInpaintInput& input,
                                 FastInpaintOutput& out,
                                 std::string& error) {
    if (!validate_input(input, error)) return false;
    OrtSessionWrapper session;
    OrtSessionConfig cfg;
    cfg.model_path = model_path;
    cfg.ep_request = OrtSessionWrapper::default_ep_request();
    cfg.allow_fallback = true;
    cfg.log_tag = "clearroll-inpaint-fast-standalone";
    if (!session.open(cfg, error)) return false;
    return execute_lama_session(session, input, out, error);
}

}  // namespace spkhost::ai
