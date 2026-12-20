// ort_session.hpp -- dynamic ONNX Runtime loader and multi-IO session wrapper.
#pragma once

#include <chrono>
#include <cstddef>
#include <cstdint>
#include <mutex>
#include <string>
#include <vector>

struct OrtApi;
struct OrtEnv;
struct OrtMemoryInfo;
struct OrtSession;
struct OrtValue;

namespace spkhost::ai {

struct OrtDllInfo {
    bool loaded = false;
    bool tried = false;
    std::string path;
    std::string version;
    std::string last_error;
    std::vector<std::string> available_providers;
};

/// Process-wide dynamic loader for onnxruntime.dll (Windows) or libonnxruntime.so (Linux).
class OrtDllLoader {
public:
    static OrtDllLoader& instance();

    bool ensure_loaded(const std::string& resources_dir,
                       const std::string& runtime_dir,
                       const std::string& model_dir,
                       std::string& error);

    const OrtApi* api() const;
    void* native_handle() const;
    OrtDllInfo info() const;

private:
    OrtDllLoader() = default;
    mutable std::mutex mutex_;
    void* module_ = nullptr;
    const OrtApi* api_ = nullptr;
    bool tried_ = false;
    std::string path_;
    std::string version_;
    std::string last_error_;
    std::vector<std::string> available_providers_;
};

struct OrtSessionConfig {
    std::string model_path;
    std::string resources_dir;
    std::string runtime_dir;
    std::string ep_request = "auto";  // auto | dml | cuda | tensorrt | openvino | cpu
    bool allow_fallback = true;
    int intra_threads = 0;            // 0 => auto from env / hardware concurrency
    int device_id = -1;               // < 0 => auto from env / 0
    std::string log_tag = "clearroll-ai";
};

struct FloatTensorView {
    std::string name;
    const float* data = nullptr;
    size_t count = 0;
    std::vector<int64_t> dims;
};

struct FloatTensorOutput {
    std::string name;
    std::vector<float> data;
    std::vector<int64_t> dims;
};

/// Manages one ONNX Runtime session (single or multiple float tensor inputs/outputs),
/// with DirectML / CUDA / CPU provider selection, GPU->CPU fallback on first/failed run,
/// and last-used timestamps for idle VRAM eviction.
class OrtSessionWrapper {
public:
    using Clock = std::chrono::steady_clock;

    OrtSessionWrapper() = default;
    ~OrtSessionWrapper();

    OrtSessionWrapper(const OrtSessionWrapper&) = delete;
    OrtSessionWrapper& operator=(const OrtSessionWrapper&) = delete;

    bool open(const OrtSessionConfig& config, std::string& error);
    void release();

    bool is_open() const { return available_ && session_ != nullptr; }
    bool attempted() const { return attempted_; }
    const std::string& provider() const { return provider_; }
    const std::string& requested_ep() const { return want_; }
    int requested_device() const { return requested_device_; }
    int actual_device() const { return actual_device_; }
    bool cpu_fallback() const { return cpu_fallback_; }
    const std::string& fallback_reason() const { return fallback_reason_; }
    const std::string& failure_reason() const { return failure_reason_; }
    const std::string& model_kind() const { return model_kind_; }
    bool last_run_succeeded() const { return last_run_succeeded_; }
    const std::string& status() const { return status_; }
    void set_status(std::string status) { status_ = std::move(status); }
    const std::string& dll_path() const { return dll_path_; }
    const std::string& ort_version() const { return ort_version_; }
    const std::string& model_path() const { return model_utf8_; }
    int threads() const { return threads_; }
    const std::vector<std::string>& input_names() const { return input_names_; }
    const std::vector<std::string>& output_names() const { return output_names_; }

    Clock::time_point last_used() const { return last_used_; }
    void touch() { last_used_ = Clock::now(); }

    /// Single-input, single-output fast path that reuses a persistent CPU output buffer
    /// once the output shape is known (used by ISNet 1024x1024 segmentation).
    bool run_single_float(const float* input_data,
                          size_t input_count,
                          const int64_t* dims,
                          size_t dim_count,
                          std::vector<float>& out,
                          std::vector<int64_t>* out_dims,
                          std::string& error);

    /// General multi-input, multi-output float tensor execution (used by e.g. Big-LaMa
    /// `image` + `mask` models). Retries on CPU once when `allow_fallback` is true.
    bool run_multi_float(const std::vector<FloatTensorView>& inputs,
                         std::vector<FloatTensorOutput>& outputs,
                         std::string& error);

    static std::string normalize_ep(std::string text);
    static std::string default_ep_request();
    static bool skip_constant_folding(const std::string& provider, const std::string& path, const char* override_level);
    static int default_intra_threads();
    static int default_device_id();

private:
    bool open_impl(std::string& error);
    bool bind_io(std::string& error);
    bool rebuild_cpu(std::string& error);
    bool run_single_once(const float* input_data,
                         size_t input_count,
                         const int64_t* dims,
                         size_t dim_count,
                         std::vector<float>& out,
                         std::vector<int64_t>* out_dims,
                         std::string& why);
    bool run_multi_once(const std::vector<FloatTensorView>& inputs,
                        std::vector<FloatTensorOutput>& outputs,
                        std::string& why);

    bool attempted_ = false;
    bool available_ = false;
    bool allow_fallback_ = true;
    std::string status_ = "not configured";
    std::string resources_;
    std::string runtime_dir_;
    std::string provider_ = "CPU";
    std::string want_ = "auto";
    std::string dll_path_;
    std::string ort_version_;
    std::string log_tag_ = "clearroll-ai";
    std::vector<std::string> input_names_;
    std::vector<std::string> output_names_;
    const OrtApi* api_ = nullptr;
    OrtEnv* env_ = nullptr;
    OrtSession* session_ = nullptr;
    OrtMemoryInfo* memory_ = nullptr;
    OrtValue* persistent_output_ = nullptr;
    std::vector<float> scratch_output_;
    std::vector<int64_t> persistent_output_dims_;
    int threads_ = 1;
    int device_id_ = 0;
    int requested_device_ = -1;
    int actual_device_ = -1;
    bool cpu_fallback_ = false;
    bool last_run_succeeded_ = false;
    std::string fallback_reason_ = "none";
    std::string failure_reason_ = "none";
    std::string model_kind_ = "unknown";
    std::string model_utf8_;
    Clock::time_point last_used_{};
};

}  // namespace spkhost::ai
