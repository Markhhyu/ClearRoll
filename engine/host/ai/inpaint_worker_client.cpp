// inpaint_worker_client.cpp -- Tier-2 out-of-process AI worker client with
// bounded handshake/inference timeouts, mid-flight cancellation, and forced
// process-tree cleanup (Job Object on Windows, process group on POSIX).
#include "ai/inpaint_worker_client.hpp"
#include "ai/inpaint_worker_proc.hpp"
#include "ai/ort_compat.hpp"

#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <memory>

namespace spkhost::ai {
namespace {

constexpr uint32_t kDefaultHandshakeTimeoutMs = 15000u;
constexpr uint32_t kDefaultInpaintTimeoutMs = 180000u;

uint32_t read_timeout_env_ms(const char* env_name,
                             uint32_t fallback_ms,
                             uint32_t min_ms,
                             uint32_t max_ms) {
    const char* raw = std::getenv(env_name);
    if (!raw || !*raw) return fallback_ms;
    char* end = nullptr;
    const unsigned long parsed = std::strtoul(raw, &end, 10);
    if (!end || end == raw || *end != '\0') return fallback_ms;
    return uint32_t(std::clamp<unsigned long>(parsed, min_ms, max_ms));
}

}  // namespace

InpaintWorkerClient::~InpaintWorkerClient() {
    shutdown();
    delete proc_;
    proc_ = nullptr;
}

void InpaintWorkerClient::configure(const std::string& worker_exe_path, const std::string& default_model_path) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (worker_exe_path_ != worker_exe_path) {
        stop_process_locked(false);
    }
    worker_exe_path_ = worker_exe_path;
    default_model_path_ = default_model_path;
    if (worker_exe_path_.empty() && default_model_path_.empty()) {
        status_ = "not configured";
    } else if (worker_exe_path_.empty()) {
        status_ = "smart model registered; worker executable missing";
    } else if (default_model_path_.empty()) {
        status_ = "worker binary found; awaiting smart model";
    } else if (!running_) {
        status_ = "worker ready (lazy start)";
    }
}

void InpaintWorkerClient::set_default_model(const std::string& default_model_path) {
    std::lock_guard<std::mutex> lock(mutex_);
    default_model_path_ = default_model_path;
    if (worker_exe_path_.empty() && default_model_path_.empty()) {
        status_ = "not configured";
    } else if (worker_exe_path_.empty()) {
        status_ = "smart model registered; worker executable missing";
    } else if (!running_) {
        status_ = default_model_path_.empty() ? "worker binary found; awaiting smart model" : "worker ready (lazy start)";
    }
}

void InpaintWorkerClient::configure_cli(const std::string& cli_path) {
    std::lock_guard<std::mutex> lock(mutex_);
    default_cli_path_ = cli_path;
}

std::string InpaintWorkerClient::default_cli() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return default_cli_path_;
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
    return running_ && proc_ && proc_->alive();
}

void InpaintWorkerClient::stop_process_locked(bool force) {
    if (proc_) {
        if (force) proc_->terminate_now();
        else proc_->shutdown_graceful();
        delete proc_;
        proc_ = nullptr;
    }
    running_ = false;
}

bool InpaintWorkerClient::ensure_started_locked(std::string& error) {
    if (running_ && proc_ && proc_->alive()) return true;
    stop_process_locked(false);

    const char* test_env = std::getenv("CLEARROLL_WORKER_TEST_DRIVER");
    const bool use_test_driver = test_env && std::strcmp(test_env, "1") == 0;

    auto handle = std::make_unique<InpaintWorkerProcess>();
    if (!handle->spawn(worker_exe_path_, use_test_driver, error)) {
        status_ = error;
        return false;
    }

    // Handshake: send `hello` frame and verify protocol v1 within a bounded timeout.
    const uint32_t handshake_ms =
        read_timeout_env_ms("CLEARROLL_INPAINT_HANDSHAKE_TIMEOUT_MS", kDefaultHandshakeTimeoutMs, 50u, 120000u);
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(handshake_ms);

    const uint32_t hello_id = ++handle->next_id;
    spk::Json hello = spk::Json::object();
    hello.set("id", spk::Json(double(hello_id)));
    hello.set("method", spk::Json(std::string("hello")));
    hello.set("params", spk::Json::object());
    if (!handle->send_frame(hello, nullptr, 0)) {
        handle->terminate_now();
        error = "failed writing hello to smart inpaint worker";
        status_ = error;
        return false;
    }
    spk::Json reply;
    std::vector<uint8_t> reply_payload;
    const RecvStatus st = handle->recv_frame(reply, reply_payload, deadline, nullptr, error);
    if (st != RecvStatus::Ok) {
        handle->terminate_now();
        if (st == RecvStatus::TimedOut) {
            error = "smart inpaint worker handshake timed out after " + std::to_string(handshake_ms) + " ms";
        }
        status_ = error;
        return false;
    }
    if (!reply.at("ok").as_bool(false) || reply.at("result").at("protocol").as_int(0) != 1) {
        handle->terminate_now();
        error = "smart inpaint worker handshake rejected";
        status_ = error;
        return false;
    }

    proc_ = handle.release();
    running_ = true;
    status_ = use_test_driver ? "running (test driver)" : "running";
    return true;
}

bool InpaintWorkerClient::run_inpaint(const InpaintRoiRequest& req, InpaintRoiResult& out, std::string& error) {
    out = InpaintRoiResult{};
    if (req.width == 0 || req.height == 0) {
        error = "invalid inpaint ROI dimensions";
        return false;
    }
    const size_t pixels = size_t(req.width) * size_t(req.height);
    if (req.rgb_srgb.size() != pixels * 3u || req.mask.size() != pixels) {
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
    const std::string& effective_cli = req.cli_path.empty() ? default_cli_path_ : req.cli_path;
    if (worker_exe_path_.empty() || effective_model.empty()) {
        error = "smart inpaint worker is not installed or configured";
        return false;
    }
    std::error_code ec;
    if (!std::filesystem::is_regular_file(detail::utf8_fs(worker_exe_path_), ec)) {
        error = "smart inpaint worker executable not found: " + worker_exe_path_;
        return false;
    }
    if (!std::filesystem::is_regular_file(detail::utf8_fs(effective_model), ec)) {
        error = "smart inpaint model file not found: " + effective_model;
        return false;
    }

    if (running_ && running_model_path_ != effective_model) stop_process_locked(false);
    const auto prepare = std::chrono::steady_clock::now();
    if (!ensure_started_locked(error)) {
        std::fprintf(stderr, "clearroll-host error: smart inpaint worker start failed: %s\n", error.c_str());
        std::fflush(stderr);
        return false;
    }

    running_model_path_ = effective_model;
    const auto started = std::chrono::steady_clock::now();
    std::fprintf(stderr, "clearroll-host info: smart worker handshake_ms=%.1f\n",
                 std::chrono::duration<double, std::milli>(started - prepare).count());
    const uint32_t timeout_ms = req.timeout_ms > 0
        ? req.timeout_ms
        : read_timeout_env_ms("CLEARROLL_INPAINT_TIMEOUT_MS", kDefaultInpaintTimeoutMs, 100u, 600000u);
    const auto deadline = started + std::chrono::milliseconds(timeout_ms);

    const uint32_t req_id = ++proc_->next_id;
    spk::Json params = spk::Json::object();
    params.set("width", spk::Json(double(req.width)));
    params.set("height", spk::Json(double(req.height)));
    params.set("seed", spk::Json(double(req.seed)));
    params.set("feather", spk::Json(double(req.feather)));
    params.set("steps", spk::Json(double(req.steps)));
    params.set("cfg_scale", spk::Json(double(req.cfg_scale)));
    params.set("model_path", spk::Json(effective_model));
    if (!effective_cli.empty()) params.set("cli_path", spk::Json(effective_cli));
    if (!req.prompt.empty()) params.set("prompt", spk::Json(req.prompt));
    if (!req.negative_prompt.empty()) params.set("negative_prompt", spk::Json(req.negative_prompt));
    if (!req.lora_path.empty()) params.set("lora_path", spk::Json(req.lora_path));

    spk::Json q = spk::Json::object();
    q.set("id", spk::Json(double(req_id)));
    q.set("method", spk::Json(std::string("inpaint_roi")));
    q.set("params", std::move(params));

    const size_t rgb_bytes = pixels * 3u * sizeof(float);
    const size_t mask_bytes = pixels;
    std::vector<uint8_t> payload(rgb_bytes + mask_bytes);
    std::memcpy(payload.data(), req.rgb_srgb.data(), rgb_bytes);
    std::memcpy(payload.data() + rgb_bytes, req.mask.data(), mask_bytes);

    if (!proc_->send_frame(q, payload.data(), payload.size())) {
        stop_process_locked(true);
        error = "failed sending inpaint request to smart worker";
        status_ = error;
        return false;
    }

    while (true) {
        if (req.cancel_flag && req.cancel_flag->load(std::memory_order_relaxed)) {
            stop_process_locked(true);
            error = "inpaint request cancelled";
            status_ = "cancelled";
            return false;
        }
        spk::Json resp;
        std::vector<uint8_t> resp_payload;
        const RecvStatus st = proc_->recv_frame(resp, resp_payload, deadline, req.cancel_flag, error);
        if (st == RecvStatus::TimedOut) {
            stop_process_locked(true);
            error = "smart inpaint worker timed out after " + std::to_string(timeout_ms) + " ms";
            status_ = error;
            std::fprintf(stderr, "clearroll-host error: %s (worker terminated)\n", error.c_str());
            std::fflush(stderr);
            return false;
        }
        if (st == RecvStatus::Cancelled) {
            stop_process_locked(true);
            error = "inpaint request cancelled";
            status_ = "cancelled";
            std::fprintf(stderr, "clearroll-host info: smart inpaint cancelled; worker terminated\n");
            std::fflush(stderr);
            return false;
        }
        if (st != RecvStatus::Ok) {
            stop_process_locked(true);
            status_ = error;
            std::fprintf(stderr, "clearroll-host error: smart inpaint IPC error: %s\n", error.c_str());
            std::fflush(stderr);
            return false;
        }

        const std::string ev = resp.at("event").as_string();
        if (ev == "progress") {
            if (req.on_progress) {
                const float frac = float(resp.at("fraction").as_double(0.0));
                const std::string stage = resp.at("stage").as_string();
                req.on_progress(frac, stage);
            }
            continue;
        }
        if (uint32_t(resp.at("id").as_int(0)) != req_id) {
            continue;
        }
        if (!resp.at("ok").as_bool(false)) {
            const std::string msg = resp.at("error").at("message").as_string();
            error = msg.empty() ? "smart worker inpaint failed" : msg;
            status_ = error;
            std::fprintf(stderr, "clearroll-host error: smart inpaint failed: %s\n", error.c_str());
            std::fflush(stderr);
            if (!proc_->alive()) stop_process_locked(true);
            return false;
        }
        if (resp_payload.size() != rgb_bytes) {
            error = "smart worker returned unexpected pixel payload size";
            status_ = error;
            std::fprintf(stderr, "clearroll-host error: %s\n", error.c_str());
            std::fflush(stderr);
            return false;
        }
        out.rgb_srgb.resize(pixels * 3u);
        std::memcpy(out.rgb_srgb.data(), resp_payload.data(), rgb_bytes);
        out.backend_used = resp.at("result").at("backend_used").as_string();
        if (out.backend_used.empty()) out.backend_used = "sd-worker";
        // The worker waits for shutdown like any other request. Only retire
        // it after validating and copying the full reply, under the same lock.
        if (resp.at("result").at("release_worker").as_bool(false)) {
            stop_process_locked(false);
            status_ = "stopped (after large inpaint)";
            std::fprintf(stderr, "clearroll-host info: smart worker released after large inpaint\n");
        } else {
            status_ = "ready (" + out.backend_used + ")";
        }
        last_used_ = std::chrono::steady_clock::now();
        out.elapsed_ms = std::chrono::duration<double, std::milli>(last_used_ - started).count();
        std::fprintf(stderr, "clearroll-host info: smart inpaint %ux%u via %s in %.0f ms\n",
                     req.width, req.height, out.backend_used.c_str(), out.elapsed_ms);
        std::fflush(stderr);
        return true;
    }
}

void InpaintWorkerClient::shutdown() {
    std::lock_guard<std::mutex> lock(mutex_);
    stop_process_locked(false);
    if (!worker_exe_path_.empty() && !default_model_path_.empty()) {
        status_ = "stopped";
    }
}

void InpaintWorkerClient::unload_if_idle(std::chrono::seconds max_idle) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (!running_) return;
    if (max_idle <= std::chrono::seconds::zero() ||
        (last_used_ != std::chrono::steady_clock::time_point{} &&
         std::chrono::steady_clock::now() - last_used_ >= max_idle)) {
        stop_process_locked(false);
        status_ = "stopped (idle)";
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
    const bool alive = running_ && proc_ && proc_->alive();
    j.set("configured", spk::Json(configured));
    j.set("running", spk::Json(alive));
    j.set("job_object", spk::Json(alive && proc_->has_job_object()));
    j.set("worker_path", spk::Json(worker_exe_path_));
    j.set("cli_path", spk::Json(default_cli_path_));
    j.set("model_path", spk::Json(default_model_path_));
    j.set("status", spk::Json(status_));
    return j;
}

}  // namespace spkhost::ai
