// inpaint_worker_client.cpp -- Tier-2 out-of-process AI worker stub & validation.
#include "ai/inpaint_worker_client.hpp"
#include "ai/ort_compat.hpp"

#include <filesystem>

namespace spkhost::ai {

InpaintWorkerClient::~InpaintWorkerClient() {
    shutdown();
}

void InpaintWorkerClient::configure(const std::string& worker_exe_path, const std::string& default_model_path) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (worker_exe_path_ != worker_exe_path) {
        running_ = false;
    }
    worker_exe_path_ = worker_exe_path;
    default_model_path_ = default_model_path;
    if (worker_exe_path_.empty() && default_model_path_.empty()) {
        status_ = "not configured";
    } else if (worker_exe_path_.empty()) {
        status_ = "smart model registered; worker binary pending Phase 2";
    } else {
        status_ = "worker configured";
    }
}

void InpaintWorkerClient::set_default_model(const std::string& default_model_path) {
    std::lock_guard<std::mutex> lock(mutex_);
    default_model_path_ = default_model_path;
    if (worker_exe_path_.empty() && default_model_path_.empty()) {
        status_ = "not configured";
    } else if (worker_exe_path_.empty()) {
        status_ = "smart model registered; worker binary pending Phase 2";
    }
}

bool InpaintWorkerClient::is_configured() const {
    std::lock_guard<std::mutex> lock(mutex_);
    if (worker_exe_path_.empty() || default_model_path_.empty()) return false;
    std::error_code ec;
    return std::filesystem::is_regular_file(detail::utf8_fs(worker_exe_path_), ec) &&
           std::filesystem::is_regular_file(detail::utf8_fs(default_model_path_), ec);
}

bool InpaintWorkerClient::is_running() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return running_;
}

bool InpaintWorkerClient::run_inpaint(const InpaintRoiRequest& req, InpaintRoiResult& out, std::string& error) {
    out = InpaintRoiResult{};
    if (req.width == 0 || req.height == 0) {
        error = "invalid inpaint ROI dimensions";
        return false;
    }
    const size_t pixels = size_t(req.width) * size_t(req.height);
    if (req.rgb_srgb.size() != pixels * 3 || req.mask.size() != pixels) {
        error = "inpaint ROI tensor buffer size mismatch";
        return false;
    }
    if (req.cancel_flag && req.cancel_flag->load(std::memory_order_relaxed)) {
        error = "inpaint request cancelled";
        return false;
    }

    std::lock_guard<std::mutex> lock(mutex_);
    last_used_ = std::chrono::steady_clock::now();
    const std::string& effective_model = req.model_path.empty() ? default_model_path_ : req.model_path;
    if (worker_exe_path_.empty() || effective_model.empty()) {
        error = "smart inpaint worker is not installed";
        return false;
    }
    std::error_code ec;
    if (!std::filesystem::is_regular_file(detail::utf8_fs(worker_exe_path_), ec)) {
        error = "smart inpaint worker is not installed: " + worker_exe_path_;
        return false;
    }
    if (!std::filesystem::is_regular_file(detail::utf8_fs(effective_model), ec)) {
        error = "smart inpaint model file not found: " + effective_model;
        return false;
    }
    error = "smart inpaint worker protocol execution is not enabled in this build (Phase 2)";
    return false;
}

void InpaintWorkerClient::shutdown() {
    std::lock_guard<std::mutex> lock(mutex_);
    running_ = false;
}

void InpaintWorkerClient::unload_if_idle(std::chrono::seconds max_idle) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (!running_) return;
    if (max_idle <= std::chrono::seconds::zero() ||
        (last_used_ != std::chrono::steady_clock::time_point{} &&
         std::chrono::steady_clock::now() - last_used_ >= max_idle)) {
        running_ = false;
    }
}

spk::Json InpaintWorkerClient::status_json() const {
    std::lock_guard<std::mutex> lock(mutex_);
    spk::Json j = spk::Json::object();
    bool configured = false;
    if (!worker_exe_path_.empty() && !default_model_path_.empty()) {
        std::error_code ec;
        configured = std::filesystem::is_regular_file(detail::utf8_fs(worker_exe_path_), ec) &&
                     std::filesystem::is_regular_file(detail::utf8_fs(default_model_path_), ec);
    }
    j.set("configured", spk::Json(configured));
    j.set("running", spk::Json(running_));
    j.set("worker_path", spk::Json(worker_exe_path_));
    j.set("model_path", spk::Json(default_model_path_));
    j.set("status", spk::Json(status_));
    return j;
}

}  // namespace spkhost::ai
