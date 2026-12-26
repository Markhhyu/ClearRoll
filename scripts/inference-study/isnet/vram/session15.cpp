// Windows-only synthetic ORT API study. Parent owns the deadline and both locks.
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <d3d12.h>
#include <dxgi1_2.h>
#include <thread>
#include <string_view>
#include "ai/ort_compat.hpp"

namespace {
using Clock = std::chrono::steady_clock;
using Append = OrtStatus*(ORT_API_CALL*)(OrtSessionOptions*, int);
static_assert(ORT_API_VERSION == 24);

void require(bool ok) {
    if (!ok) std::_Exit(15);
}
void command(int c) { require(std::getchar() == c); }

struct ClockRow {
    long long wall[9]{}, cpu[9]{};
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
    void skip(int i) { cpu[i] = cpu[i-1]; wall[i] = wall[i-1]; }
    void emit(char key, int count) {
        std::printf("%c", key);
        for (int i = 0; i < count; ++i)
            std::printf(" %lld %lld", wall[i]-wall[0], cpu[i]-cpu[0]);
        std::putchar('\n');
        std::fflush(stdout);
    }
};
}


// DirectML.h IDMLDevice IID. Only IUnknown methods are needed by the owner.
struct IDMLDevice : IUnknown {};
constexpr GUID dml_iid{0x6dbd6437,0x96fd,0x423f,{0xa9,0x8c,0xae,0x5e,0x7c,0x2a,0x57,0x3f}};
using CreateDml = HRESULT(WINAPI*)(ID3D12Device*, UINT, REFIID, void**);
using Attach = OrtStatus*(ORT_API_CALL*)(OrtSessionOptions*, IDMLDevice*, ID3D12CommandQueue*);

struct Device {
    ID3D12Device* gpu{};
    ID3D12CommandQueue* queue{};
    IDMLDevice* dml{};

    void init(CreateDml create, uint64_t expected) {
        require(!gpu && !queue && !dml);
        IDXGIFactory1* factory{};
        IDXGIAdapter1* adapter{};
        require(SUCCEEDED(CreateDXGIFactory1(IID_PPV_ARGS(&factory))));
        require(SUCCEEDED(factory->EnumAdapters1(0, &adapter)));
        DXGI_ADAPTER_DESC1 desc{};
        require(SUCCEEDED(adapter->GetDesc1(&desc)));
        const auto luid = (static_cast<uint64_t>(desc.AdapterLuid.HighPart) << 32)
                         | desc.AdapterLuid.LowPart;
        require(desc.VendorId == 0x10de && luid == expected);
        require(SUCCEEDED(D3D12CreateDevice(adapter, D3D_FEATURE_LEVEL_11_0, IID_PPV_ARGS(&gpu))));
        adapter->Release();
        factory->Release();
        D3D12_COMMAND_QUEUE_DESC info{};
        info.Type = D3D12_COMMAND_LIST_TYPE_COMPUTE;
        require(SUCCEEDED(gpu->CreateCommandQueue(&info, IID_PPV_ARGS(&queue))));
        require(SUCCEEDED(create(gpu, 0, dml_iid, reinterpret_cast<void**>(&dml))) && dml);
    }

    void clear() {
        require(gpu && queue && dml && SUCCEEDED(gpu->GetDeviceRemovedReason()));
        dml->Release();
        queue->Release();
        gpu->Release();
        *this = {};
    }
};

int wmain(int argc, wchar_t** argv) {
    namespace fs = std::filesystem;
    command('L');
    require(argc == 5 && std::wstring_view(argv[3]).size() == 1);
    const auto role = argv[3][0];
    require(std::wstring_view(L"FENK").find(role) != std::wstring_view::npos);
    const auto luid = std::stoull(argv[4]);
    const fs::path library(argv[1]), model(argv[2]);
    require(library.is_absolute() && library.filename() == "onnxruntime.dll" &&
            model.is_absolute() && model.filename() == "isnet-general-use.onnx" &&
            fs::file_size(model) == 178648008);
    ClockRow startup;
    startup.mark(0);
    const auto load = [](const fs::path& p) {
        auto h = LoadLibraryExW(p.c_str(), nullptr,
                                LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
        require(h != nullptr);
        return h;
    };
    auto mod = load(library);
    auto dm = load(library.parent_path() / "DirectML.dll");
    auto base = reinterpret_cast<decltype(&OrtGetApiBase)>(GetProcAddress(mod, "OrtGetApiBase"));
    auto append = reinterpret_cast<Append>(GetProcAddress(mod, "OrtSessionOptionsAppendExecutionProvider_DML"));
    auto attach = reinterpret_cast<Attach>(GetProcAddress(mod, "OrtSessionOptionsAppendExecutionProviderEx_DML"));
    auto create = reinterpret_cast<CreateDml>(GetProcAddress(dm, "DMLCreateDevice"));
    require(base && append && attach && create);
    const auto* api = base()->GetApi(ORT_API_VERSION);
    require(api);
    auto ok = [&](OrtStatus* error) {
        if (error) {
            api->ReleaseStatus(error);
            std::_Exit(16);
        }
    };
    OrtEnv* env{};
    auto init = [&] {
        require(!env);
        ok(api->CreateEnv(ORT_LOGGING_LEVEL_ERROR, "session15", &env));
        require(env);
    };
    auto release = [&] {
        api->ReleaseEnv(env);
        env = nullptr;
    };
    auto options = [&] {
        OrtSessionOptions* opts{};
        ok(api->CreateSessionOptions(&opts));
        auto n = std::thread::hardware_concurrency();
        ok(api->SetIntraOpNumThreads(opts, n ? static_cast<int>(n) : 4));
        ok(api->SetInterOpNumThreads(opts, 1));
        ok(api->SetSessionGraphOptimizationLevel(opts, ORT_ENABLE_BASIC));
        ok(api->DisableMemPattern(opts));
        ok(api->SetSessionExecutionMode(opts, ORT_SEQUENTIAL));
        return opts;
    };
    startup.mark(1);
    init();
    startup.mark(2);
    auto registration = options();
    startup.mark(3);
    ok(append(registration, 0));
    startup.mark(4);
    release();
    startup.mark(5);
    startup.emit('L', 6);

    Device device;
    OrtAllocator* allocator{};
    ok(api->GetAllocatorWithDefaultOptions(&allocator));
    const bool supplied = role == 'N' || role == 'K';
    for (int step = 0; step != 3; ++step) {
        command('G');
        const fs::path directory = std::to_string(step);
        require(fs::is_empty(directory));
        const auto prefix = directory / "ort";
        const bool warm = step == 1;
        require((env != nullptr) == (warm && role != 'F'));
        require((device.dml != nullptr) == (warm && role == 'K'));
        ClockRow row;
        row.mark(0);
        if (!env) { init(); row.mark(1); }
        else row.skip(1);
        auto opts = options();
        ok(api->EnableProfiling(opts, prefix.c_str()));
        row.mark(2);
        if (supplied && !device.dml) { device.init(create, luid); row.mark(3); }
        else row.skip(3);
        ok(supplied ? attach(opts, device.dml, device.queue) : append(opts, 0));
        row.mark(4);
        OrtSession* session{};
        ok(api->CreateSession(env, model.c_str(), opts, &session));
        require(session);
        row.mark(5);
        char* path{};
        ok(api->SessionEndProfiling(session, allocator, &path));
        require(path && fs::path(path).parent_path() == directory);
        ok(api->AllocatorFree(allocator, path));
        row.mark(6);
        std::puts("RELEASE");
        std::fflush(stdout);
        command('R');
        row.mark(7);
        api->ReleaseSession(session);
        api->ReleaseSessionOptions(opts);
        if (supplied && !(step == 0 && role == 'K')) device.clear();
        if (step != 0 || role == 'F') release();
        row.mark(8);
        row.emit(static_cast<char>(role), 9);
    }
    require(!env && !device.dml);
    command('X');
    api->ReleaseSessionOptions(registration);
    require(FreeLibrary(dm) && FreeLibrary(mod));
    return 0;
}
