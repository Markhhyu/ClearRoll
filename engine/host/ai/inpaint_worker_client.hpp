// inpaint_worker_client.hpp -- Tier-2 (smart) out-of-process AI worker contract.
//
// Phase 1A establishes the clean C++ boundary for heavy diffusion/flow models
// (e.g. a stable-diffusion.cpp Vulkan/CUDA sidecar in Phase 2) so complex
// object removal runs in an isolated subprocess:
//   - Zero Python dependencies and zero impact on main ClearRoll builds
//   - Crash / VRAM-OOM isolation (never terminates clearroll-host)
//   - Immediate full VRAM reclamation on idle exit / shutdown
//
// Planned framed stdio protocol (Phase 2):
//   [4-byte LE header len][4-byte LE payload len][UTF-8 JSON header][optional RGB/mask payload]
//   Requests: hello | inpaint_roi | cancel | shutdown
//   Events:   progress { fraction, stage }
#pragma once

#include <atomic>
#include <chrono>
#include <cstdint>
#include <functional>
#include <mutex>
#include <string>
#include <vector>

#include "json.hpp"

namespace spkhost::ai {

struct InpaintRoiRequest {
    uint32_t width = 0;
    uint32_t height = 0;
    std::vector<float> rgb_srgb;    // width * height * 3, clamped to [0, 1]
    std::vector<uint8_t> mask;      // width * height, 0 = keep, 255 = remove
    uint32_t seed = 0;
    float feather = 0.25f;
    int steps = 20;
    float cfg_scale = 6.5f;
    std::string prompt;
    std::string negative_prompt;
    std::string model_path;
    std::string cli_path;
    std::string lora_path;
    std::function<void(float fraction, const std::string& stage)> on_progress;
    std::atomic<bool>* cancel_flag = nullptr;
    uint32_t timeout_ms = 0;        // 0 = default (180 s or CLEARROLL_INPAINT_TIMEOUT_MS)
};

struct InpaintRoiResult {
    std::vector<float> rgb_srgb;
    double elapsed_ms = 0.0;
    std::string backend_used;
};

class InpaintWorkerClient {
public:
    InpaintWorkerClient() = default;
    ~InpaintWorkerClient();

    InpaintWorkerClient(const InpaintWorkerClient&) = delete;
    InpaintWorkerClient& operator=(const InpaintWorkerClient&) = delete;

    void configure(const std::string& worker_exe_path, const std::string& default_model_path);
    void set_default_model(const std::string& default_model_path);
    void configure_cli(const std::string& cli_path);
    std::string default_cli() const;

    bool is_configured() const;
    bool is_running() const;

    bool run_inpaint(const InpaintRoiRequest& req, InpaintRoiResult& out, std::string& error);
    void shutdown();
    void unload_if_idle(std::chrono::seconds max_idle);

    spk::Json status_json() const;

private:
    bool ensure_started_locked(std::string& error);
    void stop_process_locked(bool force = false);

    mutable std::mutex mutex_;
    std::string worker_exe_path_;
    std::string running_model_path_;
    std::string default_model_path_;
    std::string default_cli_path_;
    std::string status_ = "not configured";
    bool running_ = false;
    std::chrono::steady_clock::time_point last_used_{};
    struct InpaintWorkerProcess* proc_ = nullptr;
};

}  // namespace spkhost::ai
