// inpaint_worker_proc.hpp -- OS subprocess handle, Windows Job Object orphan guard,
// and deadline/cancellation-aware framed binary stdio IPC for clearroll-inpaint-worker.
#pragma once

#include <atomic>
#include <chrono>
#include <cstdint>
#include <string>
#include <vector>

#include "json.hpp"

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#else
#include <sys/types.h>
#endif

namespace spkhost::ai {

enum class RecvStatus {
    Ok,
    TimedOut,
    Cancelled,
    Error,
};

struct InpaintWorkerProcess {
#ifdef _WIN32
    HANDLE process = nullptr;
    HANDLE job = nullptr;
    HANDLE stdin_wr = nullptr;
    HANDLE stdout_rd = nullptr;
#else
    pid_t pid = -1;
    int stdin_fd = -1;
    int stdout_fd = -1;
#endif
    uint32_t next_id = 0;

    InpaintWorkerProcess() = default;
    ~InpaintWorkerProcess();

    InpaintWorkerProcess(const InpaintWorkerProcess&) = delete;
    InpaintWorkerProcess& operator=(const InpaintWorkerProcess&) = delete;

    bool spawn(const std::string& worker_exe_path, bool use_test_driver, std::string& error);
    bool alive() const;
    bool has_job_object() const;

    bool send_frame(const spk::Json& header, const void* payload, size_t payload_len);
    RecvStatus recv_frame(spk::Json& header,
                          std::vector<uint8_t>& payload,
                          std::chrono::steady_clock::time_point deadline,
                          const std::atomic<bool>* cancel_flag,
                          std::string& error);

    void shutdown_graceful();
    void terminate_now();

private:
    bool write_all(const void* data, size_t n);
    RecvStatus read_exact_until(void* dst,
                                size_t n,
                                std::chrono::steady_clock::time_point deadline,
                                const std::atomic<bool>* cancel_flag);
    void close_pipes();
    void release_handles();
};

}  // namespace spkhost::ai
