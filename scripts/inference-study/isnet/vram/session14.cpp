// Windows-only synthetic ORT API study. Parent owns the deadline and both locks.
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <thread>
#include <vector>
#include "ai/ort_compat.hpp"

namespace {
using Clock = std::chrono::steady_clock;
using Append = OrtStatus*(ORT_API_CALL*)(OrtSessionOptions*, int);
static_assert(ORT_API_VERSION == 24);

void require(bool ok) {
    if (!ok) std::_Exit(14);
}
void command(int c) { require(std::getchar() == c); }

struct ClockRow {
    long long wall[8]{}, cpu[8]{};
    DWORD tid = GetCurrentThreadId();
    void mark(int slot) {
        FILETIME born, end, kernel, user;
        require(GetCurrentThreadId() == tid &&
                GetThreadTimes(GetCurrentThread(), &born, &end, &kernel, &user));
        auto ns = [](FILETIME t) {
            return (static_cast<long long>(t.dwHighDateTime) * 4294967296LL + t.dwLowDateTime) * 100;
        };
        cpu[slot] = ns(kernel) + ns(user);
        wall[slot] = std::chrono::duration_cast<std::chrono::nanoseconds>(
            Clock::now().time_since_epoch()).count();
    }
    void emit(char key, int count) {
        std::printf("%c", key);
        for (int i = 0; i < count; ++i)
            std::printf(" %lld %lld", wall[i]-wall[0], cpu[i]-cpu[0]);
        std::putchar('\n');
        std::fflush(stdout);
    }
};
}

int wmain(int argc, wchar_t** argv) {
    namespace fs = std::filesystem;
    command('L');
    require(argc == 3);
    const fs::path library(argv[1]), model(argv[2]);
    require(library.is_absolute() && library.filename() == "onnxruntime.dll" &&
            model.is_absolute() && model.filename() == "isnet-general-use.onnx" &&
            fs::file_size(model) == 178648008);
    ClockRow startup;
    startup.mark(0);
    auto mod = LoadLibraryExW(library.c_str(), nullptr,
                              LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
    require(mod != nullptr);
    auto base = reinterpret_cast<decltype(&OrtGetApiBase)>(GetProcAddress(mod, "OrtGetApiBase"));
    auto append = reinterpret_cast<Append>(GetProcAddress(mod, "OrtSessionOptionsAppendExecutionProvider_DML"));
    require(base && append);
    const auto* api = base()->GetApi(ORT_API_VERSION);
    require(api != nullptr);
    auto success = [api](OrtStatus* status) {
        if (status) {
            api->ReleaseStatus(status);
            std::_Exit(15);
        }
    };
    startup.mark(1);
    OrtEnv* env = nullptr;
    success(api->CreateEnv(ORT_LOGGING_LEVEL_ERROR, "session14", &env));
    OrtAllocator* allocator = nullptr;
    success(api->GetAllocatorWithDefaultOptions(&allocator));
    startup.mark(2);
    auto options = [&]() {
        OrtSessionOptions* opts = nullptr;
        success(api->CreateSessionOptions(&opts));
        auto n = std::thread::hardware_concurrency();
        success(api->SetIntraOpNumThreads(opts, n ? static_cast<int>(n) : 4));
        success(api->SetInterOpNumThreads(opts, 1));
        success(api->SetSessionGraphOptimizationLevel(opts, ORT_ENABLE_BASIC));
        success(api->DisableMemPattern(opts));
        success(api->SetSessionExecutionMode(opts, ORT_SEQUENTIAL));
        return opts;
    };
    auto* registration = options();
    startup.mark(3);
    success(append(registration, 0));
    startup.mark(4);
    startup.emit('L', 5);

    int index = 0;
    for (char role : std::string("FMMFMFFM")) {
        command('G');
        const fs::path directory = std::to_string(index++);
        const auto prefix = directory / "ort";
        require(fs::is_empty(directory));
        ClockRow row;
        row.mark(0);
        auto* opts = options();
        success(api->EnableProfiling(opts, prefix.c_str()));
        row.mark(1);
        success(append(opts, 0));
        row.mark(2);
        {
            std::vector<char> bytes;
            if (role == 'M') {
                bytes.resize(178648008);
                std::ifstream file(model, std::ios::binary);
                require(file.read(bytes.data(), bytes.size()).good() &&
                        file.peek() == std::char_traits<char>::eof() && !file.bad());
            }
            OrtSession* session = nullptr;
            row.mark(3);
            if (role == 'M')
                success(api->CreateSessionFromArray(env, bytes.data(), bytes.size(), opts, &session));
            else
                success(api->CreateSession(env, model.c_str(), opts, &session));
            row.mark(4);
            char* path = nullptr;
            success(api->SessionEndProfiling(session, allocator, &path));
            require(path && fs::path(path).parent_path() == directory);
            success(api->AllocatorFree(allocator, path));
            row.mark(5);
            std::puts("RELEASE");
            std::fflush(stdout);
            command('R');
            row.mark(6);
            api->ReleaseSession(session);
            api->ReleaseSessionOptions(opts);
        }
        row.mark(7);
        row.emit(role, 8);
    }
    command('X');
    api->ReleaseSessionOptions(registration);
    api->ReleaseEnv(env);
    require(FreeLibrary(mod));
    return 0;
}
