// inpaint_fast_ort.hpp -- Tier-1 (fast) feed-forward ONNX inpainting adapter (Big-LaMa).
#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace spkhost::ai {

struct FastInpaintInput {
    uint32_t width = 0;
    uint32_t height = 0;
    // Tightly packed w * h * 3 sRGB encoded RGB floats in [0, 1].
    std::vector<float> rgb_srgb;
    // Tightly packed w * h mask bytes: 0 = keep, non-zero = erase/inpaint.
    std::vector<uint8_t> mask;
    // Working resolution for the feed-forward ONNX network (multiple of 8).
    uint32_t model_edge = 512;
};

struct FastInpaintOutput {
    std::vector<float> rgb_srgb;  // w * h * 3 in [0, 1]
    std::string provider;
    double infer_ms = 0.0;
};

/// Scope GPU reuse to a single ordered replay. No session is acquired on cache hits.
class FastInpaintBatch {
public:
    FastInpaintBatch() = default;
    FastInpaintBatch(const FastInpaintBatch&) = delete;
    FastInpaintBatch& operator=(const FastInpaintBatch&) = delete;
    ~FastInpaintBatch() { release(); }
    void release();
    void mark_gpu_used() { pending_ = true; }
private:
    bool pending_ = false;
};

/// Runs feed-forward ONNX inpainting via `AiRuntime` for `task` (`"inpaint-fast"` or `"inpaint-smart"`).
bool run_onnx_inpaint(const std::string& task,
                      const FastInpaintInput& input,
                      FastInpaintOutput& out,
                      std::string& error);

/// Runs Tier-1 fast inpainting via `AiRuntime` task `"inpaint-fast"`.
/// Returns false (with a clear user-facing error) when no model pack is installed.
bool run_fast_inpaint(const FastInpaintInput& input, FastInpaintOutput& out, std::string& error,
                      FastInpaintBatch* batch = nullptr);

/// Runs fast inpainting against a caller-supplied ONNX model path (used by tests/tools).
bool run_fast_inpaint_with_model(const std::string& model_path,
                                 const FastInpaintInput& input,
                                 FastInpaintOutput& out,
                                 std::string& error);

}  // namespace spkhost::ai
