// inpaint_worker_proc.cpp -- OS subprocess transport with Windows Job Object
// cleanup (JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE) and deadline/cancel-aware pipe reads.
#include "ai/inpaint_worker_proc.hpp"
#include "ai/ort_compat.hpp"

#include <algorithm>
#include <cstdio>
#include <cstring>
#include <thread>

#ifndef _WIN32
#include <cerrno>
#include <csignal>
#include <fcntl.h>
#include <poll.h>
#include <sys/wait.h>
#include <unistd.h>
#endif

namespace spkhost::ai {
namespace {

constexpr uint32_t kMaxHeaderBytes = 1024u * 1024u;
constexpr uint32_t kMaxPayloadBytes = 256u * 1024u * 1024u;

#ifdef _WIN32
std::wstring quote_win_arg(const std::wstring& arg) {
    std::wstring q = L"\"";
    for (wchar_t c : arg) {
        if (c == L'"') q.push_back(L'\\');
        q.push_back(c);
    }
    q.push_back(L'"');
    return q;
}

HANDLE create_kill_on_close_job() {
    HANDLE job = CreateJobObjectW(nullptr, nullptr);
    if (!job) return nullptr;
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION info{};
    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if (!SetInformationJobObject(job, JobObjectExtendedLimitInformation, &info, sizeof(info))) {
        CloseHandle(job);
        return nullptr;
    }
    return job;
}
#endif

}  // namespace

InpaintWorkerProcess::~InpaintWorkerProcess() {
    shutdown_graceful();
}

bool InpaintWorkerProcess::alive() const {
#ifdef _WIN32
    if (!process) return false;
    DWORD code = 0;
    return GetExitCodeProcess(process, &code) && code == STILL_ACTIVE;
#else
    if (pid <= 0) return false;
    int status = 0;
    const pid_t w = ::waitpid(pid, &status, WNOHANG);
    return w == 0;
#endif
}

bool InpaintWorkerProcess::has_job_object() const {
#ifdef _WIN32
    return job != nullptr;
#else
    return false;
#endif
}

bool InpaintWorkerProcess::spawn(const std::string& worker_exe_path,
                                 bool use_test_driver,
                                 std::string& error) {
    terminate_now();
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

    std::wstring cmd = quote_win_arg(detail::utf8_fs(worker_exe_path).wstring());
    if (use_test_driver) cmd += L" --test-driver";
    PROCESS_INFORMATION pi{};
    // Spawn suspended so the worker (and any sd-cli grandchildren) is bound to
    // our KILL_ON_JOB_CLOSE Job Object before executing its first instruction.
    const BOOL ok = CreateProcessW(
        detail::utf8_fs(worker_exe_path).c_str(),
        cmd.data(),
        nullptr,
        nullptr,
        TRUE,
        CREATE_NO_WINDOW | CREATE_SUSPENDED,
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
        return false;
    }

    HANDLE job_handle = create_kill_on_close_job();
    if (job_handle) {
        if (!AssignProcessToJobObject(job_handle, pi.hProcess)) {
            std::fprintf(stderr,
                         "clearroll-host warn: AssignProcessToJobObject failed for smart worker (%s)\n",
                         detail::win32_error().c_str());
            std::fflush(stderr);
            CloseHandle(job_handle);
            job_handle = nullptr;
        }
    }
    ResumeThread(pi.hThread);
    CloseHandle(pi.hThread);

    process = pi.hProcess;
    job = job_handle;
    stdin_wr = child_stdin_wr;
    stdout_rd = child_stdout_rd;
    return true;
#else
    int in_pipe[2] = {-1, -1};
    int out_pipe[2] = {-1, -1};
    if (::pipe(in_pipe) != 0 || ::pipe(out_pipe) != 0) {
        if (in_pipe[0] >= 0) { ::close(in_pipe[0]); ::close(in_pipe[1]); }
        if (out_pipe[0] >= 0) { ::close(out_pipe[0]); ::close(out_pipe[1]); }
        error = "failed to create smart worker pipes";
        return false;
    }
    const pid_t child = ::fork();
    if (child < 0) {
        ::close(in_pipe[0]); ::close(in_pipe[1]);
        ::close(out_pipe[0]); ::close(out_pipe[1]);
        error = "failed to fork smart inpaint worker";
        return false;
    }
    if (child == 0) {
        ::setpgid(0, 0);
        ::dup2(in_pipe[0], STDIN_FILENO);
        ::dup2(out_pipe[1], STDOUT_FILENO);
        ::close(in_pipe[0]); ::close(in_pipe[1]);
        ::close(out_pipe[0]); ::close(out_pipe[1]);
        if (use_test_driver) {
            char* argv[] = {const_cast<char*>(worker_exe_path.c_str()), const_cast<char*>("--test-driver"), nullptr};
            ::execv(worker_exe_path.c_str(), argv);
        } else {
            char* argv[] = {const_cast<char*>(worker_exe_path.c_str()), nullptr};
            ::execv(worker_exe_path.c_str(), argv);
        }
        ::_exit(127);
    }
    ::close(in_pipe[0]);
    ::close(out_pipe[1]);
    pid = child;
    stdin_fd = in_pipe[1];
    stdout_fd = out_pipe[0];
    return true;
#endif
}

bool InpaintWorkerProcess::write_all(const void* data, size_t n) {
    const auto* p = static_cast<const uint8_t*>(data);
    while (n > 0) {
#ifdef _WIN32
        if (!stdin_wr) return false;
        DWORD wrote = 0;
        const DWORD chunk = DWORD(std::min<size_t>(n, 1u << 20));
        if (!WriteFile(stdin_wr, p, chunk, &wrote, nullptr) || wrote == 0) return false;
        p += wrote;
        n -= wrote;
#else
        if (stdin_fd < 0) return false;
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

RecvStatus InpaintWorkerProcess::read_exact_until(void* dst,
                                                  size_t n,
                                                  std::chrono::steady_clock::time_point deadline,
                                                  const std::atomic<bool>* cancel_flag) {
    auto* p = static_cast<uint8_t*>(dst);
    while (n > 0) {
        if (cancel_flag && cancel_flag->load(std::memory_order_relaxed)) {
            return RecvStatus::Cancelled;
        }
        const auto now = std::chrono::steady_clock::now();
        if (now >= deadline) {
            return RecvStatus::TimedOut;
        }
#ifdef _WIN32
        if (!stdout_rd) return RecvStatus::Error;
        DWORD avail = 0;
        if (!PeekNamedPipe(stdout_rd, nullptr, 0, nullptr, &avail, nullptr)) {
            return RecvStatus::Error;
        }
        if (avail > 0) {
            DWORD got = 0;
            const DWORD want = DWORD(std::min<size_t>({n, size_t(avail), size_t(1u << 20)}));
            if (!ReadFile(stdout_rd, p, want, &got, nullptr) || got == 0) {
                return RecvStatus::Error;
            }
            p += got;
            n -= got;
            continue;
        }
        if (!alive()) {
            // Re-check once in case the worker wrote its final bytes just before exiting.
            if (PeekNamedPipe(stdout_rd, nullptr, 0, nullptr, &avail, nullptr) && avail > 0) {
                continue;
            }
            return RecvStatus::Error;
        }
        const auto rem_ms = std::chrono::duration_cast<std::chrono::milliseconds>(deadline - now).count();
        const DWORD sleep_ms = DWORD(std::clamp<long long>(rem_ms, 1, 10));
        Sleep(sleep_ms);
#else
        if (stdout_fd < 0) return RecvStatus::Error;
        const auto rem_ms = std::chrono::duration_cast<std::chrono::milliseconds>(deadline - now).count();
        const int wait_ms = int(std::clamp<long long>(rem_ms, 1, 20));
        struct pollfd pfd{};
        pfd.fd = stdout_fd;
        pfd.events = POLLIN;
        const int pr = ::poll(&pfd, 1, wait_ms);
        if (pr < 0) {
            if (errno == EINTR) continue;
            return RecvStatus::Error;
        }
        if (pr == 0) continue;
        if (pfd.revents & (POLLIN | POLLHUP)) {
            const ssize_t got = ::read(stdout_fd, p, n);
            if (got < 0) {
                if (errno == EINTR) continue;
                return RecvStatus::Error;
            }
            if (got == 0) return RecvStatus::Error;
            p += size_t(got);
            n -= size_t(got);
        } else if (pfd.revents & (POLLERR | POLLNVAL)) {
            return RecvStatus::Error;
        }
#endif
    }
    return RecvStatus::Ok;
}

bool InpaintWorkerProcess::send_frame(const spk::Json& header, const void* payload, size_t payload_len) {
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

RecvStatus InpaintWorkerProcess::recv_frame(spk::Json& header,
                                            std::vector<uint8_t>& payload,
                                            std::chrono::steady_clock::time_point deadline,
                                            const std::atomic<bool>* cancel_flag,
                                            std::string& error) {
    uint8_t prefix[8]{};
    RecvStatus st = read_exact_until(prefix, sizeof(prefix), deadline, cancel_flag);
    if (st != RecvStatus::Ok) {
        if (st == RecvStatus::Error) error = "smart inpaint worker pipe closed unexpectedly";
        return st;
    }
    uint32_t h = 0, p = 0;
    for (int i = 0; i < 4; ++i) {
        h |= uint32_t(prefix[i]) << (8 * i);
        p |= uint32_t(prefix[4 + i]) << (8 * i);
    }
    if (h == 0 || h > kMaxHeaderBytes || p > kMaxPayloadBytes) {
        error = "smart inpaint worker sent invalid frame size";
        return RecvStatus::Error;
    }
    std::string text(h, '\0');
    st = read_exact_until(text.data(), h, deadline, cancel_flag);
    if (st != RecvStatus::Ok) {
        if (st == RecvStatus::Error) error = "truncated header from smart inpaint worker";
        return st;
    }
    payload.resize(p);
    if (p) {
        st = read_exact_until(payload.data(), p, deadline, cancel_flag);
        if (st != RecvStatus::Ok) {
            if (st == RecvStatus::Error) error = "truncated payload from smart inpaint worker";
            return st;
        }
    }
    std::string parse_error;
    if (!spk::Json::parse(text, header, parse_error) || !header.is_object()) {
        error = parse_error.empty() ? "smart inpaint worker returned malformed JSON header" : parse_error;
        return RecvStatus::Error;
    }
    return RecvStatus::Ok;
}

void InpaintWorkerProcess::close_pipes() {
#ifdef _WIN32
    if (stdin_wr) { CloseHandle(stdin_wr); stdin_wr = nullptr; }
    if (stdout_rd) { CloseHandle(stdout_rd); stdout_rd = nullptr; }
#else
    if (stdin_fd >= 0) { ::close(stdin_fd); stdin_fd = -1; }
    if (stdout_fd >= 0) { ::close(stdout_fd); stdout_fd = -1; }
#endif
}

void InpaintWorkerProcess::release_handles() {
#ifdef _WIN32
    if (process) { CloseHandle(process); process = nullptr; }
    if (job) { CloseHandle(job); job = nullptr; }
#else
    pid = -1;
#endif
}

void InpaintWorkerProcess::terminate_now() {
    close_pipes();
#ifdef _WIN32
    if (job) {
        TerminateJobObject(job, 1);
    }
    if (process) {
        if (WaitForSingleObject(process, 300) != WAIT_OBJECT_0) {
            TerminateProcess(process, 1);
            WaitForSingleObject(process, 500);
        }
    }
#else
    if (pid > 0) {
        ::kill(-pid, SIGKILL);
        ::kill(pid, SIGKILL);
        int status = 0;
        while (::waitpid(pid, &status, 0) < 0 && errno == EINTR) {}
    }
#endif
    release_handles();
}

void InpaintWorkerProcess::shutdown_graceful() {
    if (alive()) {
        spk::Json q = spk::Json::object();
        q.set("id", spk::Json(double(++next_id)));
        q.set("method", spk::Json(std::string("shutdown")));
        q.set("params", spk::Json::object());
        send_frame(q, nullptr, 0);
        close_pipes();
#ifdef _WIN32
        if (WaitForSingleObject(process, 1200) != WAIT_OBJECT_0) {
            if (job) TerminateJobObject(job, 0);
            TerminateProcess(process, 0);
            WaitForSingleObject(process, 500);
        }
#else
        int status = 0;
        bool exited = false;
        for (int i = 0; i < 15; ++i) {
            const pid_t w = ::waitpid(pid, &status, WNOHANG);
            if (w == pid || (w < 0 && errno != EINTR)) { exited = true; break; }
            std::this_thread::sleep_for(std::chrono::milliseconds(50));
        }
        if (!exited && pid > 0) {
            ::kill(-pid, SIGKILL);
            ::kill(pid, SIGKILL);
            while (::waitpid(pid, &status, 0) < 0 && errno == EINTR) {}
        }
#endif
    } else {
        close_pipes();
    }
    release_handles();
}

}  // namespace spkhost::ai
