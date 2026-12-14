// host_inpaint_worker.cpp -- unit tests for real subprocess clearroll-inpaint-worker
// IPC, streaming progress, seed variation, idle eviction, crash recovery, and AiRuntime config.

#include "ai/ai_runtime.hpp"
#include "ai/inpaint_worker_client.hpp"
#include "ai/sd_vulkan_buffers.hpp"

#include <atomic>
#include <chrono>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

#ifdef _WIN32
#include <windows.h>
#endif

namespace {

void require(bool ok, const char* msg) {
    if (!ok) throw std::runtime_error(msg);
}

void set_test_env(const char* name, const char* value) {
#ifdef _WIN32
    _putenv_s(name, value ? value : "");
#else
    if (value) setenv(name, value, 1);
    else unsetenv(name);
#endif
}

std::string find_worker_exe(int argc, char** argv) {
    namespace fs = std::filesystem;
    if (argc >= 2 && argv[1] && *argv[1]) return argv[1];
    fs::path self = argv[0] ? fs::path(argv[0]) : fs::current_path();
#ifdef _WIN32
    wchar_t exe[32768]{};
    const DWORD n = GetModuleFileNameW(nullptr, exe, DWORD(std::size(exe)));
    if (n > 0 && n < std::size(exe)) self = fs::path(exe);
    const fs::path cand = self.parent_path() / "clearroll-inpaint-worker.exe";
#else
    const fs::path cand = self.parent_path() / "clearroll-inpaint-worker";
#endif
    return cand.string();
}

}  // namespace

int main(int argc, char** argv) {
    try {
        namespace fs = std::filesystem;
        const std::string worker_exe = find_worker_exe(argc, argv);
        require(fs::is_regular_file(worker_exe), "clearroll-inpaint-worker executable missing");

        const fs::path tmp_dir = fs::temp_directory_path() / "spk_host_inpaint_worker_test";
        std::error_code ec;
        fs::remove_all(tmp_dir, ec);
        fs::create_directories(tmp_dir, ec);
        const fs::path dummy_model = tmp_dir / "powerpaint-q4.gguf";
        {
            std::ofstream os(dummy_model, std::ios::binary);
            os << "GGUF-DUMMY-TEST-WEIGHTS";
        }

        set_test_env("CLEARROLL_WORKER_TEST_DRIVER", "1");

        spkhost::ai::InpaintWorkerClient client;
        client.configure(worker_exe, dummy_model.string());
        require(client.is_configured(), "client reports configured");
        require(!client.is_running(), "lazy start before first run");

        const uint32_t w = 32;
        const uint32_t h = 32;
        std::vector<float> rgb(size_t(w) * h * 3u, 0.25f);
        std::vector<uint8_t> mask(size_t(w) * h, 0);
        for (uint32_t y = 10; y < 22; ++y) {
            for (uint32_t x = 10; x < 22; ++x) {
                const size_t i = size_t(y) * w + x;
                mask[i] = 255;
                rgb[i * 3u + 0] = 0.95f;
                rgb[i * 3u + 1] = 0.10f;
                rgb[i * 3u + 2] = 0.10f;
            }
        }

        int progress_events = 0;
        spkhost::ai::InpaintRoiRequest req1;
        req1.width = w;
        req1.height = h;
        req1.rgb_srgb = rgb;
        req1.mask = mask;
        req1.seed = 7;
        req1.on_progress = [&](float frac, const std::string&) {
            if (frac >= 0.0f && frac <= 1.0f) ++progress_events;
        };

        spkhost::ai::InpaintRoiResult res1;
        std::string err;
        require(client.run_inpaint(req1, res1, err), ("first worker inpaint failed: " + err).c_str());
        require(client.is_running(), "worker alive after run");
#ifdef _WIN32
        require(client.status_json().at("job_object").as_bool(false),
                "Windows worker must be bound to KILL_ON_JOB_CLOSE Job Object");
#endif
        require(progress_events >= 2, "received streaming progress events");
        require(res1.backend_used == "sd-worker:test", "backend_used matches test driver");
        require(res1.rgb_srgb.size() == rgb.size(), "output size matches");

        // Center masked pixel must move strongly away from red toward 0.25 surround; corner stays identical.
        const size_t center = (size_t(16) * w + 16) * 3u;
        require(res1.rgb_srgb[center + 0] < 0.45f, "masked center red replaced toward surround");
        require(res1.rgb_srgb[0] == rgb[0] && res1.rgb_srgb[1] == rgb[1] && res1.rgb_srgb[2] == rgb[2],
                "unmasked corner preserved");

        // Changing seed produces a distinct synthesis in masked pixels.
        req1.seed = 99;
        spkhost::ai::InpaintRoiResult res2;
        require(client.run_inpaint(req1, res2, err), "second seed inpaint failed");
        require(res2.rgb_srgb[center + 0] != res1.rgb_srgb[center + 0], "seed changes synthesis output");

        // A successful one-shot reply must survive worker shutdown. Only a
        // subsequent request starts a new process, with no sticky release flag.
        const auto expected = res2.rgb_srgb;
        req1.prompt = "__test_release_worker";
        require(client.run_inpaint(req1, res2, err), "one-shot inpaint failed");
        require(res2.rgb_srgb == expected, "one-shot reply pixels changed");
        require(!client.is_running() && !client.status_json().at("running").as_bool(true),
                "worker still resident after release request");
        req1.prompt.clear();
        require(client.run_inpaint(req1, res2, err), "lazy restart after one-shot request failed");
        require(client.is_running() && res2.rgb_srgb == expected, "ordinary worker not reusable after restart");

        // Idle unload stops the subprocess cleanly.
        client.unload_if_idle(std::chrono::seconds::zero());
        require(!client.is_running(), "idle unload shuts down worker");

        // Missing model errors cleanly without crashing host.
        req1.model_path = (tmp_dir / "nonexistent.gguf").string();
        err.clear();
        require(!client.run_inpaint(req1, res2, err), "missing model rejected");
        require(err.find("not found") != std::string::npos, "missing model message clear");

        // Hung worker times out promptly, terminates the worker, and auto-recovers on next call.
        {
            spkhost::ai::InpaintRoiRequest slow_req;
            slow_req.width = w;
            slow_req.height = h;
            slow_req.rgb_srgb = rgb;
            slow_req.mask = mask;
            slow_req.seed = 11;
            slow_req.prompt = "__test_sleep_ms:2500";
            slow_req.timeout_ms = 200;

            const auto t0 = std::chrono::steady_clock::now();
            err.clear();
            require(!client.run_inpaint(slow_req, res2, err), "slow worker call must time out");
            const auto elapsed_ms =
                std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now() - t0).count();
            require(err.find("timed out") != std::string::npos, ("unexpected timeout error: " + err).c_str());
            require(elapsed_ms < 1500, "timeout did not return promptly");
            require(!client.is_running(), "timed-out worker must be terminated");

            // Next normal request spawns a fresh worker and succeeds.
            spkhost::ai::InpaintRoiRequest recover_req;
            recover_req.width = w;
            recover_req.height = h;
            recover_req.rgb_srgb = rgb;
            recover_req.mask = mask;
            recover_req.seed = 12;
            err.clear();
            require(client.run_inpaint(recover_req, res2, err),
                    ("worker failed to recover after timeout: " + err).c_str());
            require(client.is_running(), "recovered worker should be running");
        }

        // Mid-flight cancellation aborts a blocked worker promptly without waiting for timeout.
        {
            std::atomic<bool> cancel{false};
            spkhost::ai::InpaintRoiRequest cancel_req;
            cancel_req.width = w;
            cancel_req.height = h;
            cancel_req.rgb_srgb = rgb;
            cancel_req.mask = mask;
            cancel_req.seed = 13;
            cancel_req.prompt = "__test_sleep_ms:2500";
            cancel_req.timeout_ms = 5000;
            cancel_req.cancel_flag = &cancel;

            std::thread canceller([&]() {
                std::this_thread::sleep_for(std::chrono::milliseconds(100));
                cancel.store(true, std::memory_order_relaxed);
            });

            const auto t0 = std::chrono::steady_clock::now();
            err.clear();
            const bool ok = client.run_inpaint(cancel_req, res2, err);
            canceller.join();
            const auto elapsed_ms =
                std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now() - t0).count();
            require(!ok, "cancelled worker call must fail");
            require(err.find("cancelled") != std::string::npos, ("unexpected cancel error: " + err).c_str());
            require(elapsed_ms < 1500, "cancellation did not abort promptly");
            require(!client.is_running(), "cancelled worker must be terminated");
        }

        fs::remove_all(tmp_dir, ec);
        // Run last, after all subprocess tests. These variables are process-local.
        constexpr auto option = "GGML_VK_DISABLE_HOST_VISIBLE_VIDMEM";
        constexpr auto host_memory = "GGML_VK_PREFER_HOST_MEMORY";
        constexpr auto gpu = "NVIDIA GeForce RTX 4070 Laptop GPU";
        set_test_env(option, nullptr);
        set_test_env(host_memory, nullptr);
        require(!spkhost::configure_inpaint_vram("") &&
                !spkhost::configure_inpaint_vram("AMD Radeon") && !std::getenv(option),
                "unrecognized and non-NVIDIA devices must keep GGML defaults");
        set_test_env(host_memory, "1");
        require(!spkhost::configure_inpaint_vram(gpu) && !std::getenv(option),
                "explicit host memory preference must win");
        set_test_env(host_memory, nullptr);
        set_test_env(option, "custom");
        require(!spkhost::configure_inpaint_vram(gpu) && std::getenv(option) &&
                std::string(std::getenv(option)) == "custom",
                "explicit Vulkan buffer option must be preserved");
        set_test_env(option, nullptr);
#ifdef _WIN32
        require(spkhost::configure_inpaint_vram(gpu) && std::getenv(option) &&
                std::string(std::getenv(option)) == "1", "Windows NVIDIA buffer preference missing");
#else
        require(!spkhost::configure_inpaint_vram(gpu) && !std::getenv(option),
                "non-Windows workers must keep GGML defaults");
#endif
        spkhost::SdInpaintRequest large{};
        large.width = large.height = 1024;
        large.model = "pack/stable-diffusion-v1-5-inpainting-Q8_0.gguf";
        require(spkhost::prefer_direct_inpaint_conv(gpu, large), "large SD 1.5 RTX convolution");
        require(!spkhost::prefer_direct_inpaint_conv("", large) &&
                !spkhost::prefer_direct_inpaint_conv("NVIDIA GeForce GTX 1080", large),
                "other device policies must retain convolution auto probing");
        large.height = 512;
        require(!spkhost::prefer_direct_inpaint_conv(gpu, large), "preserve smaller request defaults");
        large.height = 1024;
        large.lora = "custom.safetensors";
        require(!spkhost::prefer_direct_inpaint_conv(gpu, large), "preserve LoRA defaults");
        large.lora.clear();
        large.model = "custom.gguf";
        require(!spkhost::prefer_direct_inpaint_conv(gpu, large), "preserve other model defaults");
        std::cout << "host_inpaint_worker tests passed\n";
        return 0;
    } catch (const std::exception& ex) {
        std::cerr << "host_inpaint_worker test failed: " << ex.what() << "\n";
        return 1;
    }
}
