// inpaint_worker_client.cpp -- Tier-2 out-of-process AI worker subprocess client
// using framed binary stdio IPC ([u32 hlen][u32 plen][json][payload]).
#include "ai/inpaint_worker_client.hpp"
#include "ai/ort_compat.hpp"

#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <memory>
#include <thread>

#ifndef _WIN32
#include <cerrno>
#include <csignal>
#include <fcntl.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>
#endif

namespace spkhost::ai {
namespace {

constexpr uint32_t kMaxHeaderBytes = 1024u * 1024u;
constexpr uint32_t kMaxPayloadBytes = 256u * 1024u * 1024u;

#ifdef _WIN32
std::wstring utf8_to_wide(const std::string& utf8) {
    if (utf8.empty()) return {};
    const int n = MultiByteToWideChar(CP_UTF8, 0, utf8.data(), int(utf8.size()), nullptr, 0);
    if (n <= 0) return {};
    std::wstring out(size_t(n), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, utf8.data(), int(utf8.size()), out.data(), n);
    return out;
}

std::wstring quote_win_arg(const std::wstring& arg) {
    std::wstring q = L"\"";
    for (wchar_t c : arg) {
        if (c == L'"') q.push_back(L'\\');
        q.push_back(c);
    }
    q.push_back(L'"');
    return q;
}
#endif

}  // namespace

struct InpaintWorkerClient::ProcessHandle {
#ifdef _WIN32
    HANDLE process = nullptr;
    HANDLE stdin_wr = nullptr;
    HANDLE stdout_rd = nullptr;
#else
    pid_t pid = -1;
    int stdin_fd = -1;
    int stdout_fd = -1;
#endif
    uint32_t next_id = 0;

    bool alive() const {
#ifdef _WIN32
        if (!process) return false;
        DWORD code = 0;
        return GetExitCodeProcess(process, &code) && code == STILL_ACTIVE;
#else
        return pid > 0;
#endif
    }

    bool write_all(const void* data, size_t n) {
        const auto* p = static_cast<const uint8_t*>(data);
        while (n > 0) {
#ifdef _WIN32
            DWORD wrote = 0;
            const DWORD chunk = DWORD(std::min<size_t>(n, 1u << 20));
            if (!WriteFile(stdin_wr, p, chunk, &wrote, nullptr) || wrote == 0) return false;
            p += wrote;
            n -= wrote;
#else
            const ssize_t wrote = ::write(stdin_fd, p, n);
            if (wrote < 0) {
                if (errno == EINTR) continue;
                return false;
            }
            if (wrote == 0) return false;
            p += size_t(wrote);
            n -= size_t(wrote);
#endif
        }
        return true;
    }

    bool read_exact(void* dst, size_t n) {
        auto* p = static_cast<uint8_t*>(dst);
        while (n > 0) {
#ifdef _WIN32
            DWORD got = 0;
            const DWORD chunk = DWORD(std::min<size_t>(n, 1u << 20));
            if (!ReadFile(stdout_rd, p, chunk, &got, nullptr) || got == 0) return false;
            p += got;
            n -= got;
#else
            const ssize_t got = ::read(stdout_fd, p, n);
            if (got < 0) {
                if (errno == EINTR) continue;
                return false;
            }
            if (got == 0) return false;
            p += size_t(got);
            n -= size_t(got);
#endif
        }
        return true;
    }

    bool send_frame(const spk::Json& header, const void* payload, size_t payload_len) {
        const std::string text = header.dump();
        if (text.size() > kMaxHeaderBytes || payload_len > kMaxPayloadBytes) return false;
        const uint32_t h = uint32_t(text.size());
        const uint32_t p = uint32_t(payload_len);
        uint8_t prefix[8];
        for (int i = 0; i < 4; ++i) {
            prefix[i] = uint8_t(h >> (8 * i));
            prefix[4 + i] = uint8_t(p >> (8 * i));
        }
        if (!write_all(prefix, sizeof(prefix))) return false;
        if (h && !write_all(text.data(), h)) return false;
        if (p && !write_all(payload, p)) return false;
        return true;
    }

    bool recv_frame(spk::Json& header, std::vector<uint8_t>& payload, std::string& error) {
        uint8_t prefix[8]{};
        if (!read_exact(prefix, sizeof(prefix))) {
            error = "smart inpaint worker pipe closed unexpectedly";
            return false;
        }
        uint32_t h = 0, p = 0;
        for (int i = 0; i < 4; ++i) {
            h |= uint32_t(prefix[i]) << (8 * i);
            p |= uint32_t(prefix[4 + i]) << (8 * i);
        }
        if (h == 0 || h > kMaxHeaderBytes || p > kMaxPayloadBytes) {
            error = "smart inpaint worker sent invalid frame size";
            return false;
        }
        std::string text(h, '\0');
        if (!read_exact(text.data(), h)) {
            error = "truncated header from smart inpaint worker";
            return false;
        }
        payload.resize(p);
        if (p && !read_exact(payload.data(), p)) {
            error = "truncated payload from smart inpaint worker";
            return false;
        }
        std::string parse_error;
        if (!spk::Json::parse(text, header, parse_error) || !header.is_object()) {
            error = parse_error.empty() ? "smart inpaint worker returned malformed JSON header" : parse_error;
            return false;
        }
        return true;
    }

    void close_pipes() {
#ifdef _WIN32
        if (stdin_wr) { CloseHandle(stdin_wr); stdin_wr = nullptr; }
        if (stdout_rd) { CloseHandle(stdout_rd); stdout_rd = nullptr; }
#else
        if (stdin_fd >= 0) { ::close(stdin_fd); stdin_fd = -1; }
        if (stdout_fd >= 0) { ::close(stdout_fd); stdout_fd = -1; }
#endif
    }

    void shutdown_graceful() {
        if (alive()) {
#ifdef _WIN32
            if (stdin_wr) {
                spk::Json q = spk::Json::object();
                q.set("id", spk::Json(double(++next_id)));
                q.set("method", spk::Json(std::string("shutdown")));
                q.set("params", spk::Json::object());
                send_frame(q, nullptr, 0);
            }
            close_pipes();
            if (WaitForSingleObject(process, 1200) != WAIT_OBJECT_0) {
                TerminateProcess(process, 0);
                WaitForSingleObject(process, 500);
            }
#else
            if (stdin_fd >= 0) {
                spk::Json q = spk::Json::object();
                q.set("id", spk::Json(double(++next_id)));
                q.set("method", spk::Json(std::string("shutdown")));
                q.set("params", spk::Json::object());
                send_frame(q, nullptr, 0);
            }
            close_pipes();
            int status = 0;
            bool exited = false;
            for (int i = 0; i < 15; ++i) {
                const pid_t w = ::waitpid(pid, &status, WNOHANG);
                if (w == pid || (w < 0 && errno != EINTR)) { exited = true; break; }
                std::this_thread::sleep_for(std::chrono::milliseconds(50));
            }
            if (!exited && pid > 0) {
                ::kill(pid, SIGKILL);
                while (::waitpid(pid, &status, 0) < 0 && errno == EINTR) {}
            }
            pid = -1;
#endif
        } else {
            close_pipes();
        }
#ifdef _WIN32
        if (process) { CloseHandle(process); process = nullptr; }
#else
        pid = -1;
#endif
    }
};

InpaintWorkerClient::~InpaintWorkerClient() {
    shutdown();
    delete proc_;
    proc_ = nullptr;
}

void InpaintWorkerClient::configure(const std::string& worker_exe_path, const std::string& default_model_path) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (worker_exe_path_ != worker_exe_path) {
        stop_process_locked();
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

void InpaintWorkerClient::stop_process_locked() {
    if (proc_) {
        proc_->shutdown_graceful();
        delete proc_;
        proc_ = nullptr;
    }
    running_ = false;
}

bool InpaintWorkerClient::ensure_started_locked(std::string& error) {
    if (running_ && proc_ && proc_->alive()) return true;
    stop_process_locked();

    const char* test_env = std::getenv("CLEARROLL_WORKER_TEST_DRIVER");
    const bool use_test_driver = test_env && std::strcmp(test_env, "1") == 0;

    auto handle = std::make_unique<ProcessHandle>();
#ifdef _WIN32
    SECURITY_ATTRIBUTES sa{};
    sa.nLength = sizeof(sa);
    sa.bInheritHandle = TRUE;

    HANDLE child_stdin_rd = nullptr, child_stdin_wr = nullptr;
    HANDLE child_stdout_rd = nullptr, child_stdout_wr = nullptr;
    if (!CreatePipe(&child_stdin_rd, &child_stdin_wr, &sa, 0) ||
        !CreatePipe(&child_stdout_rd, &child_stdout_wr, &sa, 0)) {
        if (child_stdin_rd) CloseHandle(child_stdin_rd);
        if (child_stdin_wr) CloseHandle(child_stdin_wr);
        if (child_stdout_rd) CloseHandle(child_stdout_rd);
        if (child_stdout_wr) CloseHandle(child_stdout_wr);
        error = "failed to create smart worker pipes (" + detail::win32_error() + ")";
        status_ = error;
        return false;
    }
    SetHandleInformation(child_stdin_wr, HANDLE_FLAG_INHERIT, 0);
    SetHandleInformation(child_stdout_rd, HANDLE_FLAG_INHERIT, 0);

    STARTUPINFOW si{};
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESTDHANDLES;
    si.hStdInput = child_stdin_rd;
    si.hStdOutput = child_stdout_wr;
    si.hStdError = GetStdHandle(STD_ERROR_HANDLE);

    std::wstring cmd = quote_win_arg(detail::utf8_fs(worker_exe_path_).wstring());
    if (use_test_driver) cmd += L" --test-driver";
    PROCESS_INFORMATION pi{};
    const BOOL ok = CreateProcessW(
        detail::utf8_fs(worker_exe_path_).c_str(),
        cmd.data(),
        nullptr,
        nullptr,
        TRUE,
        CREATE_NO_WINDOW,
        nullptr,
        nullptr,
        &si,
        &pi);
    CloseHandle(child_stdin_rd);
    CloseHandle(child_stdout_wr);
    if (!ok) {
        CloseHandle(child_stdin_wr);
        CloseHandle(child_stdout_rd);
        error = "failed to start smart inpaint worker (" + detail::win32_error() + ")";
        status_ = error;
        return false;
    }
    CloseHandle(pi.hThread);
    handle->process = pi.hProcess;
    handle->stdin_wr = child_stdin_wr;
    handle->stdout_rd = child_stdout_rd;
#else
    int in_pipe[2] = {-1, -1};
    int out_pipe[2] = {-1, -1};
    if (::pipe(in_pipe) != 0 || ::pipe(out_pipe) != 0) {
        if (in_pipe[0] >= 0) { ::close(in_pipe[0]); ::close(in_pipe[1]); }
        if (out_pipe[0] >= 0) { ::close(out_pipe[0]); ::close(out_pipe[1]); }
        error = "failed to create smart worker pipes";
        status_ = error;
        return false;
    }
    const pid_t child = ::fork();
    if (child < 0) {
        ::close(in_pipe[0]); ::close(in_pipe[1]);
        ::close(out_pipe[0]); ::close(out_pipe[1]);
        error = "failed to fork smart inpaint worker";
        status_ = error;
        return false;
    }
    if (child == 0) {
        ::dup2(in_pipe[0], STDIN_FILENO);
        ::dup2(out_pipe[1], STDOUT_FILENO);
        ::close(in_pipe[0]); ::close(in_pipe[1]);
        ::close(out_pipe[0]); ::close(out_pipe[1]);
        if (use_test_driver) {
            char* argv[] = {const_cast<char*>(worker_exe_path_.c_str()), const_cast<char*>("--test-driver"), nullptr};
            ::execv(worker_exe_path_.c_str(), argv);
        } else {
            char* argv[] = {const_cast<char*>(worker_exe_path_.c_str()), nullptr};
            ::execv(worker_exe_path_.c_str(), argv);
        }
        ::_exit(127);
    }
    ::close(in_pipe[0]);
    ::close(out_pipe[1]);
    handle->pid = child;
    handle->stdin_fd = in_pipe[1];
    handle->stdout_fd = out_pipe[0];
#endif

    // Handshake: send `hello` frame and verify protocol v1.
    const uint32_t hello_id = ++handle->next_id;
    spk::Json hello = spk::Json::object();
    hello.set("id", spk::Json(double(hello_id)));
    hello.set("method", spk::Json(std::string("hello")));
    hello.set("params", spk::Json::object());
    if (!handle->send_frame(hello, nullptr, 0)) {
        handle->shutdown_graceful();
        error = "failed writing hello to smart inpaint worker";
        status_ = error;
        return false;
    }
    spk::Json reply;
    std::vector<uint8_t> reply_payload;
    if (!handle->recv_frame(reply, reply_payload, error)) {
        handle->shutdown_graceful();
        status_ = error;
        return false;
    }
    if (!reply.at("ok").as_bool(false) || reply.at("result").at("protocol").as_int(0) != 1) {
        handle->shutdown_graceful();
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

    if (!ensure_started_locked(error)) {
        std::fprintf(stderr, "clearroll-host error: smart inpaint worker start failed: %s\n", error.c_str());
        std::fflush(stderr);
        return false;
    }

    const auto started = std::chrono::steady_clock::now();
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
        stop_process_locked();
        error = "failed sending inpaint request to smart worker";
        status_ = error;
        return false;
    }

    while (true) {
        if (req.cancel_flag && req.cancel_flag->load(std::memory_order_relaxed)) {
            stop_process_locked();
            error = "inpaint request cancelled";
            status_ = "cancelled";
            return false;
        }
        spk::Json resp;
        std::vector<uint8_t> resp_payload;
        if (!proc_->recv_frame(resp, resp_payload, error)) {
            stop_process_locked();
            status_ = error;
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
            if (!proc_->alive()) stop_process_locked();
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
        out.elapsed_ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - started).count();
        last_used_ = std::chrono::steady_clock::now();
        status_ = "ready (" + out.backend_used + ")";
        std::fprintf(stderr, "clearroll-host info: smart inpaint %ux%u via %s in %.0f ms\n",
                     req.width, req.height, out.backend_used.c_str(), out.elapsed_ms);
        std::fflush(stderr);
        return true;
    }
}

void InpaintWorkerClient::shutdown() {
    std::lock_guard<std::mutex> lock(mutex_);
    stop_process_locked();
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
        stop_process_locked();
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
    j.set("worker_path", spk::Json(worker_exe_path_));
    j.set("cli_path", spk::Json(default_cli_path_));
    j.set("model_path", spk::Json(default_model_path_));
    j.set("status", spk::Json(status_));
    return j;
}

}  // namespace spkhost::ai
