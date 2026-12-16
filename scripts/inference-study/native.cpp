// Isolated exerciser of the unmodified Windows host loader. One DLL family per process.
#include "ai/ort_compat.hpp"
#include "ai/ort_session.hpp"
#include <WinMLEpCatalog.h>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <psapi.h>
#include <stdexcept>

using namespace spkhost::ai;
namespace fs = std::filesystem;
using Clock = std::chrono::steady_clock;

void require(bool ok, const std::string& reason) {
    if (!ok) throw std::runtime_error(reason);
}

double ms(Clock::time_point start) {
    return std::chrono::duration<double, std::milli>(Clock::now() - start).count();
}

BOOL CALLBACK provider(WinMLEpHandle, const WinMLEpInfo* info, void* context) {
    if ((*static_cast<unsigned*>(context))++) std::cout << ',';
    std::cout << "{\"name\":" << std::quoted(info->name) << ",\"state\":" << info->readyState << "}";
    return TRUE;
}

// Enumerate only. Never provision, update, download or register a provider.
void catalog(const fs::path& dir) {
    require(SUCCEEDED(CoInitializeEx(nullptr, COINIT_MULTITHREADED)), "COM init");
    auto dll = LoadLibraryExW((dir / "Microsoft.Windows.AI.MachineLearning.dll").c_str(), nullptr,
                              LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
    require(dll != nullptr, "Windows ML catalog load failed");
    auto create = detail::dll_proc<decltype(&WinMLEpCatalogCreate)>(dll, "WinMLEpCatalogCreate");
    auto list = detail::dll_proc<decltype(&WinMLEpCatalogEnumProviders)>(dll, "WinMLEpCatalogEnumProviders");
    auto release = detail::dll_proc<decltype(&WinMLEpCatalogRelease)>(dll, "WinMLEpCatalogRelease");
    require(create && list && release, "missing catalog API");
    WinMLEpCatalogHandle c{};
    HRESULT status = create(&c);
    unsigned n = 0;
    std::cout << "{\"providers\":[";
    if (SUCCEEDED(status)) {
        status = list(c, provider, &n);
        release(c);
    }
    std::cout << "],\"hresult\":" << status << "}\n";
    CoUninitialize();
    require(SUCCEEDED(status), "catalog enumeration failed");
}

int main(int argc, char** argv) try {
    require(argc == 3 || argc == 6, "usage: probe DLL_DIR catalog | DLL_DIR MODE MODEL INPUT OUTPUT");
    const fs::path runtime = fs::absolute(argv[1]);
    const std::string mode = argv[2];
    if (argc == 3 && mode == "catalog") {
        catalog(runtime);
        return 0;
    }
    require(argc == 6 && (mode == "cpu" || mode == "dml" || mode == "auto" || mode == "bad-device" ||
                          mode == "strict" || mode == "bad-shape"),
            "unknown experiment");
    OrtSessionConfig config;
    config.model_path = argv[3];
    config.runtime_dir = runtime.string();
    config.ep_request = mode == "cpu" || mode == "auto" ? mode : "dml";
    config.device_id = mode == "bad-device" || mode == "strict" ? 65535 : 0;
    config.intra_threads = 4;
    config.allow_fallback = mode == "bad-device" || mode == "bad-shape" || mode == "auto";
    OrtSessionWrapper session;
    std::string error;
    auto start = Clock::now();
    bool opened = session.open(config, error);
    auto init = ms(start);
    const auto loaded = OrtDllLoader::instance().info();
    require(loaded.loaded && fs::equivalent(loaded.path, runtime / "onnxruntime.dll"), "unexpected ORT");
    if (mode == "strict") {
        require(!opened && !error.empty(), "strict device request should fail");
        std::cout << "{\"rejected\":true}\n";
        return 0;
    }
    require(opened, error);
    std::string initial = session.provider();
    if (initial == "DirectML") {
        wchar_t actual[32768]{};
        auto module = GetModuleHandleW(L"DirectML.dll");
        require(module && GetModuleFileNameW(module, actual, 32768) &&
                    fs::equivalent(actual, runtime / "DirectML.dll"),
                "unexpected DirectML runtime");
    }
    bool failedInput = false;
    constexpr size_t area = 1024 * 1024;
    std::vector<float> input(3 * area);
    std::ifstream source(argv[4], std::ios::binary);
    require(source.read(reinterpret_cast<char*>(input.data()), input.size() * 4) && source.peek() == EOF,
            "input size");
    std::vector<float> output;
    std::vector<int64_t> dims;
    int64_t shape[] = {1, 3, 1024, 1024};
    auto run = [&] {
        return session.run_single_float(input.data(), input.size(), shape, 4, output, &dims, error);
    };
    if (mode == "bad-shape") {
        // The first Run should fail on BOTH providers, then a valid input must work on the rebuilt CPU
        // session.
        require(initial == "DirectML", "missing initial DirectML session");
        shape[1] = 2;
        failedInput = !run() && session.provider() == "CPU" && !error.empty();
        require(failedInput, "invalid shape did not exercise a failed retry");
        shape[1] = 3;
        error.clear();
    }
    std::ofstream dest(argv[5], std::ios::binary);
    std::cout << "{\"version\":" << std::quoted(loaded.version) << ",\"initial\":" << std::quoted(initial)
              << ",\"initMs\":" << init << ",\"rejectedShape\":" << (failedInput ? "true" : "false")
              << ",\"runs\":[";
    for (int i = 0; i < 2; ++i) {
        start = Clock::now();
        bool ok = run();
        auto elapsed = ms(start);
        require(ok, error);
        require(output.size() == area && dims == std::vector<int64_t>{1, 1, 1024, 1024},
                "unexpected ISNet shape");
        if (i) std::cout << ',';
        std::cout << "{\"ms\":" << elapsed << ",\"provider\":" << std::quoted(session.provider()) << "}";
        dest.write(reinterpret_cast<char*>(output.data()), output.size() * 4);
    }
    dest.close();
    require(bool(dest), "mask write failed");
    PROCESS_MEMORY_COUNTERS mem{};
    require(GetProcessMemoryInfo(GetCurrentProcess(), &mem, sizeof(mem)), "missing working set");
    std::cout << "],\"peakWorkingSet\":" << mem.PeakWorkingSetSize << "}\n";
    return 0;
} catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
}
