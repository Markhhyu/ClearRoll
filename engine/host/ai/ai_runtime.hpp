// ai_runtime.hpp -- centralized ONNX Runtime session pool, idle VRAM eviction,
// and Tier-2 worker coordination for ClearRoll's host.
#pragma once

#include <array>
#include <chrono>
#include <cstddef>
#include <functional>
#include <map>
#include <memory>
#include <mutex>
#include <string>
#include <vector>

#include "ai/inpaint_worker_client.hpp"
#include "ai/ort_session.hpp"
#include "json.hpp"

namespace spkhost::ai {

struct AiModelSpec {
    std::string task;        // subject-segmentation | inpaint-fast | inpaint-smart
    std::string model_path;
    std::string backend = "onnx";  // onnx | sd-worker
    std::string precision;   // fp16 | fp32 | q4 | q5 | q8 | fp8
    std::string pack_id;
    std::string runtime_dir;
    std::string cli_path;    // optional sd-cli binary inside/alongside smart pack
    // Optional segmentation pre/post-processing overrides (from model.json).
    // Defaults match IS-Net (1024, mean=0.5, std=1.0, minmax); BiRefNet sets
    // ImageNet mean/std and activation="sigmoid".
    int input_size = 0;
    bool has_norm = false;
    std::array<float, 3> mean = {0.5f, 0.5f, 0.5f};
    std::array<float, 3> std = {1.0f, 1.0f, 1.0f};
    std::string activation;  // "" (auto) | "minmax" | "sigmoid"
};

struct AiRuntimeConfig {
    std::string ep_preference;       // empty = unchanged; auto | dml | cuda | tensorrt | openvino | cpu
    int idle_timeout_secs = -1;      // < 0 = unchanged; 0 = never auto-evict; 1..86400 = seconds
    int device_id = -1;              // < 0 = unchanged / auto
    int intra_threads = -1;          // < 0 = unchanged; 0 = auto; > 0 = explicit thread count
    std::string smart_worker_path;   // non-empty sets smart worker executable path
    bool update_smart_cli = false;
    std::string smart_cli_path;      // when update_smart_cli is true, sets (or clears) sd-cli path
    bool update_smart_model = false;
    std::string smart_model_path;    // when update_smart_model is true, sets (or clears) custom GGUF/safetensors path
};

class AiRuntime {
public:
    static AiRuntime& instance();

    void configure_resources(const std::string& resources_dir);
    void configure_runtime_dir(const std::string& runtime_dir);
    void configure_smart_worker(const std::string& worker_path);
    void configure_runtime(const AiRuntimeConfig& cfg);

    void set_task_model(const AiModelSpec& spec);
    void clear_task_model(const std::string& task);

    /// Atomically replaces all configured task models; tasks omitted from `specs`
    /// are cleared and their cached sessions are released.
    void apply_models_config(const std::vector<AiModelSpec>& specs,
                             const std::string& runtime_dir = {},
                             const std::string& worker_path = {});

    bool has_task_model(const std::string& task) const;
    bool task_model_spec(const std::string& task, AiModelSpec& out) const;
    std::string task_model_path(const std::string& task) const;
    std::string task_backend(const std::string& task) const;
    std::string task_status(const std::string& task) const;
    std::string resources_dir() const;
    std::string effective_ep_preference() const;
    int effective_device_id() const;
    int effective_intra_threads() const;
    /// Last stable failure reason reported by the task session (if any).
    std::string task_failure_reason(const std::string& task) const;

    /// Ensures the ONNX session for `task` is open (using `fallback_resolver` if no
    /// explicit model path was registered) and invokes `fn` while holding only that
    /// task's inference mutex so concurrent unrelated host work stays unblocked.
    using FallbackResolver = std::function<std::string(const std::string& resources_dir)>;
    bool with_ort_session(const std::string& task,
                          const FallbackResolver& fallback_resolver,
                          const std::function<bool(OrtSessionWrapper&, std::string& error)>& fn,
                          std::string& error);

    bool ensure_ort_session(const std::string& task,
                            const FallbackResolver& fallback_resolver,
                            std::string& error);

    bool unload_task(const std::string& task);
    size_t unload_idle();
    size_t unload_idle(std::chrono::seconds max_idle);
    size_t unload_all();

    std::chrono::seconds default_idle_timeout() const;

    spk::Json status_json() const;
    spk::Json capabilities_json() const;

    InpaintWorkerClient& smart_worker() { return smart_worker_; }
    const InpaintWorkerClient& smart_worker() const { return smart_worker_; }

private:
    struct TaskEntry {
        AiModelSpec spec;
        bool has_spec = false;
        std::string last_status = "not configured";
        std::mutex run_mutex;
        std::unique_ptr<OrtSessionWrapper> session;
    };

    AiRuntime() = default;
    std::shared_ptr<TaskEntry> get_or_create_entry_locked(const std::string& task);
    bool ensure_entry_open_locked(const std::string& task,
                                  TaskEntry& entry,
                                  const std::string& resources,
                                  const std::string& global_runtime_dir,
                                  const FallbackResolver& fallback_resolver,
                                  std::string& error);

    mutable std::mutex mutex_;
    std::string resources_dir_;
    std::string runtime_dir_;
    std::string smart_worker_path_;
    std::string smart_pack_cli_path_;
    std::string smart_pack_model_path_;
    std::string smart_override_cli_path_;
    std::string smart_override_model_path_;
    std::string ep_preference_;
    int idle_timeout_secs_ = -1;
    int device_id_ = -1;
    int intra_threads_ = -1;
    std::map<std::string, std::shared_ptr<TaskEntry>> tasks_;
    InpaintWorkerClient smart_worker_;
};

}  // namespace spkhost::ai
