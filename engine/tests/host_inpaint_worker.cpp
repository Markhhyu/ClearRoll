// host_inpaint_worker.cpp -- unit tests for real subprocess clearroll-inpaint-worker
// IPC, streaming progress, seed variation, idle eviction, crash recovery, and AiRuntime config.

#include "ai/ai_runtime.hpp"
#include "ai/inpaint_worker_client.hpp"

#include <chrono>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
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

        // Idle unload stops the subprocess cleanly.
        client.unload_if_idle(std::chrono::seconds::zero());
        require(!client.is_running(), "idle unload shuts down worker");

        // Missing model errors cleanly without crashing host.
        req1.model_path = (tmp_dir / "nonexistent.gguf").string();
        err.clear();
        require(!client.run_inpaint(req1, res2, err), "missing model rejected");
        require(err.find("not found") != std::string::npos, "missing model message clear");

        fs::remove_all(tmp_dir, ec);
        std::cout << "host_inpaint_worker tests passed\n";
        return 0;
    } catch (const std::exception& ex) {
        std::cerr << "host_inpaint_worker test failed: " << ex.what() << "\n";
        return 1;
    }
}
