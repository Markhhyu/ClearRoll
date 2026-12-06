// segmentation_model.cpp -- optional ISNet subject segmentation (see the header).
#include "segmentation_model.hpp"
#include "local_adjust.hpp"

#ifdef _WIN32
#include <windows.h>
#endif

// ONNX Runtime's header spells the calling convention `_stdcall`, which only
// MSVC defines. MinGW builds the same Windows host (the CI cross job), so map
// it to GCC's `__stdcall` rather than dropping the ONNX probe there.
#if defined(_WIN32) && defined(__GNUC__) && !defined(_stdcall)
#define _stdcall __stdcall
#endif

// The ONNX header takes its SAL annotations from <specstrings.h> on Windows.
// MinGW's copy is not the MSVC SDK one and leaves several of them undefined,
// so provide the empty forms the header itself uses on non-Windows builds.
#if defined(_WIN32) && defined(__GNUC__)
#ifndef _In_
#define _In_
#endif
#ifndef _In_z_
#define _In_z_
#endif
#ifndef _In_opt_
#define _In_opt_
#endif
#ifndef _In_opt_z_
#define _In_opt_z_
#endif
#ifndef _Out_
#define _Out_
#endif
#ifndef _Outptr_
#define _Outptr_
#endif
#ifndef _Out_opt_
#define _Out_opt_
#endif
#ifndef _Inout_
#define _Inout_
#endif
#ifndef _Inout_opt_
#define _Inout_opt_
#endif
#ifndef _Frees_ptr_opt_
#define _Frees_ptr_opt_
#endif
#ifndef _Ret_maybenull_
#define _Ret_maybenull_
#endif
#ifndef _Ret_notnull_
#define _Ret_notnull_
#endif
#ifndef _Check_return_
#define _Check_return_
#endif
#ifndef _Outptr_result_maybenull_
#define _Outptr_result_maybenull_
#endif
#ifndef _In_reads_
#define _In_reads_(X)
#endif
#ifndef _Inout_updates_
#define _Inout_updates_(X)
#endif
#ifndef _Out_writes_
#define _Out_writes_(X)
#endif
#ifndef _Inout_updates_all_
#define _Inout_updates_all_(X)
#endif
#ifndef _Out_writes_bytes_all_
#define _Out_writes_bytes_all_(X)
#endif
#ifndef _Out_writes_all_
#define _Out_writes_all_(X)
#endif
#ifndef _Success_
#define _Success_(X)
#endif
#ifndef _Outptr_result_buffer_maybenull_
#define _Outptr_result_buffer_maybenull_(X)
#endif
#endif

#include "onnxruntime_c_api.h"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

namespace spkhost {
namespace {

#ifdef _WIN32
using Module = HMODULE;
#else
using Module = void*;
#endif

constexpr int kModelEdge = 1024;

struct Session {
    bool attempted = false;
    bool available = false;
    bool allow_fallback = true;
    std::string status = "not configured";
    std::string resources;
    std::string runtime_dir;
    std::string provider = "CPU";
    std::string want = "auto";
    std::string dll_path;
    std::string input_name;
    std::string output_name;
    const OrtApi* api = nullptr;
    OrtEnv* env = nullptr;
    OrtSession* session = nullptr;
    OrtMemoryInfo* memory = nullptr;
    OrtValue* output_value = nullptr;
    std::vector<float> scratch_input;
    std::vector<float> scratch_output;
    std::vector<int64_t> output_dims;
    int threads = 1;
    std::string model_utf8;
#ifdef _WIN32
    std::wstring model_wide;
#endif
};

struct OrtDll {
    Module module = nullptr;
    const OrtApi* api = nullptr;
    bool tried = false;
    std::string path;
};

#ifdef _WIN32
OrtDll& ort_dll() {
    static OrtDll state;
    return state;
}

std::mutex& ort_dll_mu() {
    static std::mutex mu;
    return mu;
}
#endif

struct Segmenter {
    std::mutex mutex;
    bool configured = false;
    std::string resources;
    std::string explicit_model_path;
    Session session;
};

Segmenter& segmenter() {
    static Segmenter state;
    return state;
}

#ifdef _WIN32
std::string narrow(const std::wstring& text) {
    if (text.empty()) return {};
    const int size = WideCharToMultiByte(CP_UTF8, 0, text.c_str(), -1, nullptr, 0, nullptr, nullptr);
    if (size <= 0) return {};
    std::string out(size_t(size - 1), '\0');
    WideCharToMultiByte(CP_UTF8, 0, text.c_str(), -1, out.data(), size, nullptr, nullptr);
    return out;
}

// GetProcAddress returns FARPROC. A direct cast to a typed function pointer
// is the call we want, and MinGW's -Wcast-function-type rejects the cast.
template <typename Fn>
Fn dll_proc(HMODULE module, const char* name) {
    FARPROC raw = GetProcAddress(module, name);
    Fn fn = nullptr;
    static_assert(sizeof(fn) == sizeof(raw), "function pointer size");
    std::memcpy(&fn, &raw, sizeof(fn));
    return fn;
}
#endif

#ifdef _WIN32
std::filesystem::path utf8_fs(const std::string& text) {
    return std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(text.data()), text.size()));
}

std::filesystem::path find_dll(const std::string& resources, const std::string& runtime_dir,
                               const std::string& model_dir) {
    namespace fs = std::filesystem;
    if (!runtime_dir.empty()) {
        const fs::path direct = utf8_fs(runtime_dir) / "onnxruntime.dll";
        if (fs::is_regular_file(direct)) return direct;
    }
    if (!model_dir.empty()) {
        const fs::path in_pack = utf8_fs(model_dir) / "onnxruntime.dll";
        if (fs::is_regular_file(in_pack)) return in_pack;
    }
    const fs::path root = utf8_fs(resources);
    const fs::path candidates[] = {
        root.parent_path() / "onnxruntime.dll",
        root / "onnxruntime.dll",
        root.parent_path().parent_path() / "onnxruntime.dll",
    };
    for (const auto& candidate : candidates)
        if (fs::is_regular_file(candidate)) return candidate;
#ifdef _WIN32
    wchar_t exe[32768]{};
    const DWORD got = GetModuleFileNameW(nullptr, exe, DWORD(std::size(exe)));
    if (got > 0 && got < std::size(exe)) {
        const fs::path beside = fs::path(exe).parent_path() / "onnxruntime.dll";
        if (fs::is_regular_file(beside)) return beside;
    }
#endif
    return {};
}

std::filesystem::path find_model(const std::string& resources, const std::string& explicit_model) {
    namespace fs = std::filesystem;
    if (!explicit_model.empty()) {
        const fs::path direct = utf8_fs(explicit_model);
        if (fs::is_regular_file(direct)) return direct;
    }
    const wchar_t* env = _wgetenv(L"CLEARROLL_SEGMENTATION_MODEL");
    if (!env || !*env) env = _wgetenv(L"SPEKTRALAB_SEGMENTATION_MODEL");
    if (env && *env) {
        const fs::path from_env(env);
        if (fs::is_regular_file(from_env)) return from_env;
    }
    const fs::path root = utf8_fs(resources);
    const fs::path candidates[] = {
        root / "segmentation" / "isnet-general-use-fp16.onnx",
        root / "segmentation" / "isnet-general-use.onnx",
        root.parent_path() / "segmentation" / "isnet-general-use-fp16.onnx",
        root.parent_path() / "segmentation" / "isnet-general-use.onnx",
        root.parent_path().parent_path() / "segmentation" / "isnet-general-use-fp16.onnx",
        root.parent_path().parent_path() / "segmentation" / "isnet-general-use.onnx",
    };
    for (const auto& candidate : candidates)
        if (fs::is_regular_file(candidate)) return candidate;
    return {};
}
#endif

std::string ort_error(const OrtApi* api, OrtStatus* status) {
    if (!status) return "unknown onnxruntime error";
    std::string message = api->GetErrorMessage(status);
    api->ReleaseStatus(status);
    return message;
}

std::string normalize_ep(std::string text) {
    for (char& c : text) c = char(std::tolower(static_cast<unsigned char>(c)));
    if (text == "cpu" || text == "dml" || text == "cuda" || text == "auto") return text;
    return "auto";
}

// Logical CPUs, unless SPEKTRALAB_ORT_THREADS names a count in 1..256.
// The Windows CPU package honours SetIntraOpNumThreads. A build that uses
// OpenMP ignores it and follows OMP_NUM_THREADS instead; setting it is still
// the right request for the package this host ships.
int ort_intra_threads() {
    const char* env = std::getenv("CLEARROLL_ORT_THREADS");
    if (!env || !*env) env = std::getenv("SPEKTRALAB_ORT_THREADS");
    if (env && *env) {
        char* end = nullptr;
        const unsigned long parsed = std::strtoul(env, &end, 10);
        if (end != env && *end == '\0' && parsed >= 1 && parsed <= 256) return int(parsed);
    }
    const unsigned hardware = std::thread::hardware_concurrency();
    return int(hardware == 0 ? 4u : hardware);
}

std::string ort_ep_request() {
    const char* env = std::getenv("CLEARROLL_ORT_EP");
    if (!env || !*env) env = std::getenv("SPEKTRALAB_ORT_EP");
    if (!env || !*env) return "auto";
    return normalize_ep(env);
}

#ifdef _WIN32
int ort_device_id() {
    const char* env = std::getenv("CLEARROLL_ORT_DEVICE");
    if (!env || !*env) env = std::getenv("SPEKTRALAB_ORT_DEVICE");
    if (!env || !*env) return 0;
    char* end = nullptr;
    const long parsed = std::strtol(env, &end, 10);
    if (end == env || *end != '\0' || parsed < 0 || parsed > 15) return 0;
    return int(parsed);
}
#endif

void release_session(Session& s) {
    if (s.api) {
        if (s.output_value) s.api->ReleaseValue(s.output_value);
        if (s.session) s.api->ReleaseSession(s.session);
        if (s.memory) s.api->ReleaseMemoryInfo(s.memory);
        if (s.env) s.api->ReleaseEnv(s.env);
    }
    s.output_value = nullptr;
    s.session = nullptr;
    s.memory = nullptr;
    s.env = nullptr;
    s.output_dims.clear();
    std::vector<float>().swap(s.scratch_input);
    std::vector<float>().swap(s.scratch_output);
}

bool fail_session(Session& s, const std::string& status, std::string& error) {
    s.status = status;
    s.available = false;
    error = status;
    release_session(s);
    return false;
}

#ifdef _WIN32
#ifndef LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR
#define LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR 0x00000100
#endif
#ifndef LOAD_LIBRARY_SEARCH_DEFAULT_DIRS
#define LOAD_LIBRARY_SEARCH_DEFAULT_DIRS 0x00001000
#endif

std::string win32_error() {
    const DWORD code = GetLastError();
    wchar_t* buf = nullptr;
    const DWORD n = FormatMessageW(
        FORMAT_MESSAGE_ALLOCATE_BUFFER | FORMAT_MESSAGE_FROM_SYSTEM | FORMAT_MESSAGE_IGNORE_INSERTS,
        nullptr, code, 0, reinterpret_cast<wchar_t*>(&buf), 0, nullptr);
    std::string text;
    if (n && buf) text = narrow(std::wstring(buf, buf + n));
    if (buf) LocalFree(buf);
    while (!text.empty() && (text.back() == '\n' || text.back() == '\r' || text.back() == ' ')) text.pop_back();
    return "win32 " + std::to_string(code) + (text.empty() ? "" : ": " + text);
}

// DirectML.dll is an import of the DirectML onnxruntime.dll, so it has to be
// found in that DLL's directory. The VC++ runtime is beside the host exe, and
// d3d12/dxgi/dxcore are in System32. LOAD_WITH_ALTERED_SEARCH_PATH would skip
// the exe directory and then fail to load msvcp140.
bool ensure_dll(const std::string& resources, const std::string& runtime_dir,
                const std::string& model_dir, std::string& error) {
    std::lock_guard<std::mutex> lock(ort_dll_mu());
    OrtDll& dll = ort_dll();
    if (dll.api != nullptr) return true;
    dll.tried = true;
    const auto found = find_dll(resources, runtime_dir, model_dir);
    if (found.empty()) {
        dll.path = "onnxruntime.dll not found in the L1 model pack or beside the host resources";
        error = dll.path;
        return false;
    }
    std::error_code ec;
    const std::filesystem::path full = std::filesystem::absolute(found, ec);
    const std::filesystem::path& use = ec ? found : full;
    const DWORD flags = LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS;
    if (use.is_absolute())
        dll.module = LoadLibraryExW(use.c_str(), nullptr, flags);
    if (!dll.module) dll.module = LoadLibraryW(use.c_str());
    if (!dll.module) {
        dll.path = "could not load " + narrow(use.wstring()) + " (" + win32_error() +
                   "). DirectML.dll has to sit in the same directory as onnxruntime.dll.";
        error = dll.path;
        return false;
    }
    using GetApiBase = const OrtApiBase*(ORT_API_CALL*)();
    auto get_base = dll_proc<GetApiBase>(dll.module, "OrtGetApiBase");
    if (!get_base) {
        FreeLibrary(dll.module);
        dll.module = nullptr;
        dll.path = "OrtGetApiBase missing from onnxruntime.dll";
        error = dll.path;
        return false;
    }
    const OrtApiBase* base = get_base();
    dll.api = base ? base->GetApi(ORT_API_VERSION) : nullptr;
    if (!dll.api) {
        FreeLibrary(dll.module);
        dll.module = nullptr;
        dll.path = "onnxruntime API version mismatch";
        error = dll.path;
        return false;
    }
    dll.path = narrow(use.wstring());
    return true;
}
#endif

bool make_options(Session& s, OrtSessionOptions*& options, std::string& error) {
    options = nullptr;
    OrtStatus* st = s.api->CreateSessionOptions(&options);
    if (st) { error = ort_error(s.api, st); options = nullptr; return false; }
    auto ignore = [&](OrtStatus* opt) { if (opt) s.api->ReleaseStatus(opt); };
    ignore(s.api->SetIntraOpNumThreads(options, s.threads));
    ignore(s.api->SetInterOpNumThreads(options, 1));
    ignore(s.api->SetSessionGraphOptimizationLevel(options, ORT_ENABLE_ALL));
    return true;
}

bool bind_io(Session& s, std::string& error) {
    OrtAllocator* allocator = nullptr;
    OrtStatus* st = s.api->GetAllocatorWithDefaultOptions(&allocator);
    if (st) { error = ort_error(s.api, st); return false; }
    char* name = nullptr;
    st = s.api->SessionGetInputName(s.session, 0, allocator, &name);
    if (st) { error = ort_error(s.api, st); return false; }
    s.input_name = name ? name : "";
    if (name) allocator->Free(allocator, name);
    name = nullptr;
    st = s.api->SessionGetOutputName(s.session, 0, allocator, &name);
    if (st) { error = ort_error(s.api, st); return false; }
    s.output_name = name ? name : "";
    if (name) allocator->Free(allocator, name);
    if (!s.memory) {
        st = s.api->CreateCpuMemoryInfo(OrtArenaAllocator, OrtMemTypeDefault, &s.memory);
        if (st) { error = ort_error(s.api, st); return false; }
    }
    return true;
}

OrtStatus* create_model_session(Session& s, OrtSessionOptions* options) {
    s.session = nullptr;
#ifdef _WIN32
    return s.api->CreateSession(s.env, s.model_wide.c_str(), options, &s.session);
#else
    return s.api->CreateSession(s.env, s.model_utf8.c_str(), options, &s.session);
#endif
}

#ifdef _WIN32
using AppendDmlFn = OrtStatus*(ORT_API_CALL*)(OrtSessionOptions*, int);

// True when `options` now prefers `which` ("dml" or "cuda"). On failure the
// options may have been modified; the caller discards them. DirectML does not
// implement the memory-pattern planner or parallel execution, and a session
// created without those two calls fails or falls off the GPU at the first run.
bool append_provider(Session& s, OrtSessionOptions* options, const char* which, bool explain,
                     std::string& got, std::string& note) {
    const int device = ort_device_id();
    if (std::strcmp(which, "dml") == 0) {
        OrtStatus* st = s.api->DisableMemPattern(options);
        if (st) { note = ort_error(s.api, st); return false; }
        st = s.api->SetSessionExecutionMode(options, ORT_SEQUENTIAL);
        if (st) { note = ort_error(s.api, st); return false; }
        auto append = dll_proc<AppendDmlFn>(ort_dll().module, "OrtSessionOptionsAppendExecutionProvider_DML");
        if (!append) {
            if (explain)
                note = "OrtSessionOptionsAppendExecutionProvider_DML is not exported by this onnxruntime.dll";
            return false;
        }
        st = append(options, device);
        if (st) { note = ort_error(s.api, st); return false; }
        got = "DirectML";
        return true;
    }
    if (std::strcmp(which, "cuda") == 0) {
        OrtCUDAProviderOptions cuda;
        cuda.device_id = device;
        OrtStatus* st = s.api->SessionOptionsAppendExecutionProvider_CUDA(options, &cuda);
        if (st) { note = ort_error(s.api, st); return false; }
        got = "CUDA";
        return true;
    }
    return false;
}
#endif

bool rebuild_cpu(Session& s, std::string& error) {
    if (s.output_value && s.api) {
        s.api->ReleaseValue(s.output_value);
        s.output_value = nullptr;
    }
    s.output_dims.clear();
    s.scratch_output.clear();
    if (s.session) {
        s.api->ReleaseSession(s.session);
        s.session = nullptr;
    }
    OrtSessionOptions* options = nullptr;
    if (!make_options(s, options, error)) return false;
    OrtStatus* st = create_model_session(s, options);
    s.api->ReleaseSessionOptions(options);
    if (st) { error = ort_error(s.api, st); s.session = nullptr; return false; }
    if (!bind_io(s, error)) return false;
    s.provider = "CPU";
    return true;
}

bool open_session(Session& s, std::string& error) {
    s.attempted = true;
    s.threads = ort_intra_threads();
    if (s.want.empty()) s.want = "auto";
#ifndef _WIN32
    return fail_session(s, "the subject model is only enabled on Windows", error);
#else
    const auto model = find_model(s.resources, s.model_utf8);
    if (model.empty()) return fail_session(s, "segmentation/isnet-general-use.onnx not found", error);
    const std::string model_dir = narrow(model.parent_path().wstring());
    std::string runtime_dir = s.runtime_dir;
    if (runtime_dir.empty()) {
        const char* env = std::getenv("CLEARROLL_ORT_DIR");
        if (!env || !*env) env = std::getenv("SPEKTRALAB_ORT_DIR");
        if (env && *env) runtime_dir = env;
    }
    if (!ensure_dll(s.resources, runtime_dir, model_dir, error)) {
        s.status = error;
        s.available = false;
        return false;
    }
    s.api = ort_dll().api;
    s.dll_path = ort_dll().path;
    s.model_wide = model.wstring();
    OrtStatus* st = s.api->CreateEnv(ORT_LOGGING_LEVEL_WARNING, "clearroll-subject", &s.env);
    if (st) return fail_session(s, ort_error(s.api, st), error);

    const std::string want = s.want;
    OrtSessionOptions* options = nullptr;
    if (!make_options(s, options, error)) return fail_session(s, error, error);
    std::string provider = "CPU";
    std::string provider_note;
    // auto: DirectML when this DLL exports it, else CUDA when this DLL has that
    // provider, else the CPU provider. Each attempt gets a fresh options object.
    // A named provider with fallback disabled does not continue to CPU: the
    // benchmark needs a failed DirectML run to stay a failure.
    const char* tries[2] = {};
    int ntries = 0;
    if (want == "dml" || want == "auto") tries[ntries++] = "dml";
    if (want == "cuda" || want == "auto") tries[ntries++] = "cuda";
    for (int i = 0; i < ntries && !s.session; ++i) {
        std::string got, why;
        const bool explain = want != "auto";
        if (!append_provider(s, options, tries[i], explain, got, why)) {
            if (!why.empty()) provider_note = why;
            s.api->ReleaseSessionOptions(options);
            options = nullptr;
            if (!s.allow_fallback && want != "auto" && want != "cpu") {
                const std::string message = provider_note.empty()
                    ? std::string("the requested execution provider did not load")
                    : provider_note;
                return fail_session(s, message, error);
            }
            if (!make_options(s, options, error)) return fail_session(s, error, error);
            continue;
        }
        st = create_model_session(s, options);
        if (!st) { provider = got; break; }
        provider_note = got + " session failed (" + ort_error(s.api, st) + ")";
        st = nullptr;
        s.session = nullptr;
        provider = "CPU";
        s.api->ReleaseSessionOptions(options);
        options = nullptr;
        if (!s.allow_fallback) break;
        if (!make_options(s, options, error)) return fail_session(s, error, error);
    }
    if (!s.session) {
        const bool stop = !s.allow_fallback && want != "cpu" && want != "auto";
        if (stop || !options) {
            if (options) s.api->ReleaseSessionOptions(options);
            const std::string message = provider_note.empty()
                ? std::string("the requested execution provider did not load")
                : provider_note;
            return fail_session(s, message, error);
        }
        st = create_model_session(s, options);
        if (st) {
            const std::string message = ort_error(s.api, st);
            s.api->ReleaseSessionOptions(options);
            return fail_session(s, message, error);
        }
        provider = "CPU";
    }
    s.api->ReleaseSessionOptions(options);
    if (!bind_io(s, error)) return fail_session(s, error, error);
    s.provider = provider;
    s.available = true;
    s.status = "isnet-general-use ready (" + provider + ", " + std::to_string(s.threads) + " intra-op threads)";
    // An explicit dml/cuda request that fell back names the reason. auto stays
    // quiet when the DLL simply has no GPU provider, and speaks up when a
    // provider was present but its session did not load.
    if (!provider_note.empty() && provider == "CPU" &&
        (want != "auto" || provider_note.find("session failed") != std::string::npos))
        s.status += "; " + provider_note;
    std::fprintf(stderr, "subject segmenter: %s\n", s.status.c_str());
    std::fflush(stderr);
    return true;
#endif
}

bool load_locked(Segmenter& host, std::string& error) {
    Session& s = host.session;
    if (s.attempted) {
        if (!s.available) error = s.status;
        return s.available;
    }
    s.resources = host.resources;
    s.model_utf8 = host.explicit_model_path;
    s.want = ort_ep_request();
    s.allow_fallback = true;
    return open_session(s, error);
}

bool run_once(Session& s, std::vector<float>& input, std::vector<float>& probability, std::string& why) {
    if (input.size() != size_t(kModelEdge) * kModelEdge * 3) {
        why = "subject model input has the wrong size";
        return false;
    }
    const int64_t dims[4] = {1, 3, kModelEdge, kModelEdge};
    OrtValue* input_value = nullptr;
    OrtStatus* st = s.api->CreateTensorWithDataAsOrtValue(
        s.memory, input.data(), input.size() * sizeof(float), dims, 4,
        ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &input_value);
    if (st) { why = ort_error(s.api, st); return false; }
    const char* input_names[1] = {s.input_name.c_str()};
    const char* output_names[1] = {s.output_name.c_str()};
    const bool reused_output = s.output_value != nullptr;
    OrtValue* output_value = s.output_value;
    st = s.api->Run(s.session, nullptr, input_names, &input_value, 1, output_names, 1, &output_value);
    s.api->ReleaseValue(input_value);
    if (st) {
        why = ort_error(s.api, st);
        if (reused_output) {
            s.api->ReleaseValue(s.output_value);
            s.output_value = nullptr;
            s.output_dims.clear();
            s.scratch_output.clear();
        } else if (output_value) {
            s.api->ReleaseValue(output_value);
        }
        return false;
    }
    size_t count = 0;
    const float* values = nullptr;
    std::vector<int64_t> queried_dims;
    if (reused_output) {
        count = s.scratch_output.size();
        values = s.scratch_output.data();
    } else {
        OrtTensorTypeAndShapeInfo* info = nullptr;
        st = s.api->GetTensorTypeAndShape(output_value, &info);
        if (st) { s.api->ReleaseValue(output_value); why = ort_error(s.api, st); return false; }
        st = s.api->GetTensorShapeElementCount(info, &count);
        if (st) {
            s.api->ReleaseTensorTypeAndShapeInfo(info);
            s.api->ReleaseValue(output_value);
            why = ort_error(s.api, st);
            return false;
        }
        size_t dim_count = 0;
        if (s.api->GetDimensionsCount && s.api->GetDimensions &&
            s.api->GetDimensionsCount(info, &dim_count) == nullptr &&
            dim_count > 0 && dim_count <= 8) {
            queried_dims.resize(dim_count);
            OrtStatus* dim_st = s.api->GetDimensions(info, queried_dims.data(), dim_count);
            if (dim_st) {
                s.api->ReleaseStatus(dim_st);
                queried_dims.clear();
            }
        }
        s.api->ReleaseTensorTypeAndShapeInfo(info);
        if (count < size_t(kModelEdge) * kModelEdge) {
            s.api->ReleaseValue(output_value);
            why = "subject model returned an unexpected tensor size";
            return false;
        }
        float* mutable_values = nullptr;
        st = s.api->GetTensorMutableData(output_value, reinterpret_cast<void**>(&mutable_values));
        if (st) { s.api->ReleaseValue(output_value); why = ort_error(s.api, st); return false; }
        values = mutable_values;
    }
    if (count < size_t(kModelEdge) * kModelEdge || !values) {
        if (!reused_output && output_value) s.api->ReleaseValue(output_value);
        why = "subject model returned an unexpected tensor size";
        return false;
    }
    for (size_t i = 0; i < count; ++i) {
        if (!std::isfinite(values[i])) {
            if (!reused_output) s.api->ReleaseValue(output_value);
            why = "non-finite output";
            return false;
        }
    }
    const size_t pixels = count;
    float low = values[0], high = values[0];
    for (size_t i = 1; i < pixels; ++i) { low = std::min(low, values[i]); high = std::max(high, values[i]); }
    const float span = high - low;
    probability.resize(pixels);
    if (span > 1e-6f) {
        const float inv = 1.0f / span;
        for (size_t i = 0; i < pixels; ++i) probability[i] = std::clamp((values[i] - low) * inv, 0.0f, 1.0f);
    } else {
        std::fill(probability.begin(), probability.end(), 0.0f);
    }
    if (!reused_output) {
        s.api->ReleaseValue(output_value);
        // Cache a persistent CPU output tensor for subsequent runs to avoid per-run allocations.
        if (!queried_dims.empty() && s.memory) {
            s.output_dims = std::move(queried_dims);
            s.scratch_output.resize(count);
            OrtValue* persistent = nullptr;
            OrtStatus* cache_st = s.api->CreateTensorWithDataAsOrtValue(
                s.memory, s.scratch_output.data(), s.scratch_output.size() * sizeof(float),
                s.output_dims.data(), s.output_dims.size(),
                ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &persistent);
            if (cache_st) {
                s.api->ReleaseStatus(cache_st);
                s.output_dims.clear();
                s.scratch_output.clear();
            } else {
                s.output_value = persistent;
            }
        }
    }
    return true;
}

bool execute_session(Session& s, std::vector<float>& input, std::vector<float>& probability, std::string& error) {
    std::string why;
    if (run_once(s, input, probability, why)) return true;
    if (s.provider == "CPU" || !s.allow_fallback) {
        error = why;
        return false;
    }
    const std::string failed = s.provider;
    std::fprintf(stderr, "subject segmenter: %s inference failed (%s); retrying on CPU\n", failed.c_str(), why.c_str());
    std::fflush(stderr);
    std::string rebuild_error;
    if (!rebuild_cpu(s, rebuild_error)) {
        error = rebuild_error.empty() ? why : rebuild_error;
        s.available = false;
        s.status = error;
        std::fprintf(stderr, "subject segmenter: CPU fallback failed (%s)\n", error.c_str());
        std::fflush(stderr);
        return false;
    }
    s.status = "isnet-general-use ready (CPU, " + std::to_string(s.threads) + " intra-op threads); " +
               failed + " inference failed (" + why + ")";
    std::fprintf(stderr, "subject segmenter: %s\n", s.status.c_str());
    std::fflush(stderr);
    if (run_once(s, input, probability, why)) return true;
    error = why;
    return false;
}


float srgb(float linear) {
    if (!(linear > 0.0f)) return 0.0f;
    if (linear >= 1.0f) return 1.0f;
    return linear <= 0.0031308f ? 12.92f * linear : 1.055f * std::pow(linear, 1.0f / 2.4f) - 0.055f;
}

bool to_square_input(const float* rgb, uint32_t width, uint32_t height, bool encoded, std::vector<float>& input) {
    if (!rgb || width == 0 || height == 0) return false;
    constexpr uint32_t edge = uint32_t(kModelEdge);
    input.resize(size_t(edge) * edge * 3);
    const double sx = double(width) / edge;
    const double sy = double(height) / edge;
    // Each output pixel samples the source independently, so a row split
    // matches the single-threaded resample bit for bit. SPEKTRALAB_LOCAL_THREADS
    // still forces one thread, which is the serial baseline.
    const unsigned threads = local_worker_count(edge, edge);
    auto fill = [&](uint32_t y_begin, uint32_t y_end) {
    for (uint32_t y = y_begin; y < y_end; ++y) {
        double fy = (double(y) + 0.5) * sy - 0.5;
        int y0 = int(std::floor(fy));
        const double wy = fy - double(y0);
        if (y0 < 0) { y0 = 0; }
        const int y1 = std::min<int>(int(height) - 1, y0 + 1);
        for (uint32_t x = 0; x < edge; ++x) {
            double fx = (double(x) + 0.5) * sx - 0.5;
            int x0 = int(std::floor(fx));
            const double wx = fx - double(x0);
            if (x0 < 0) { x0 = 0; }
            const int x1 = std::min<int>(int(width) - 1, x0 + 1);
            const float* p00 = rgb + (size_t(y0) * width + x0) * 3;
            const float* p10 = rgb + (size_t(y0) * width + x1) * 3;
            const float* p01 = rgb + (size_t(y1) * width + x0) * 3;
            const float* p11 = rgb + (size_t(y1) * width + x1) * 3;
            float channels[3];
            for (int c = 0; c < 3; ++c) {
                const double top = double(p00[c]) * (1.0 - wx) + double(p10[c]) * wx;
                const double bottom = double(p01[c]) * (1.0 - wx) + double(p11[c]) * wx;
                const double linear = top * (1.0 - wy) + bottom * wy;
                channels[c] = encoded ? std::clamp(float(linear), 0.0f, 1.0f) : srgb(float(linear));
            }
            const size_t at = size_t(y) * edge + x;
            input[at] = channels[0] - 0.5f;
            input[size_t(edge) * edge + at] = channels[1] - 0.5f;
            input[size_t(edge) * edge * 2 + at] = channels[2] - 0.5f;
        }
    }
    };
    if (threads <= 1) fill(0, edge);
    else {
        std::vector<std::thread> pool;
        const uint32_t step = (edge + threads - 1) / threads;
        for (unsigned t = 0; t < threads; ++t) {
            const uint32_t y0 = t * step, y1 = std::min(edge, y0 + step);
            if (y0 >= y1) break;
            pool.emplace_back(fill, y0, y1);
        }
        for (std::thread& th : pool) th.join();
    }
    return true;
}

}  // namespace

struct SubjectEpSession {
    Session session;
};

void configure_subject_segmenter(const std::string& resources_dir) {
    Segmenter& host = segmenter();
    std::lock_guard<std::mutex> lock(host.mutex);
    if (!host.configured) {
        host.resources = resources_dir;
        host.configured = true;
    }
}

void configure_subject_segmenter_model(const std::string& model_path) {
    Segmenter& host = segmenter();
    std::lock_guard<std::mutex> lock(host.mutex);
    if (host.explicit_model_path == model_path && !host.session.attempted) return;
    host.explicit_model_path = model_path;
    host.session.attempted = false;
    host.session.available = false;
    host.session.status = model_path.empty() ? "segmentation model cleared" : "segmentation model updated";
    host.session.model_utf8 = model_path;
    release_session(host.session);
}

bool subject_segmenter_available() {
    Segmenter& host = segmenter();
    std::lock_guard<std::mutex> lock(host.mutex);
    std::string error;
    return load_locked(host, error);
}

const std::string& subject_segmenter_status() {
    return segmenter().session.status;
}

bool predict_subject_probability(const float* linear_rgb, uint32_t width, uint32_t height,
                                 std::vector<float>& probability, uint32_t& pw, uint32_t& ph,
                                 std::string& error, bool encoded_srgb) {
    Segmenter& host = segmenter();
    std::lock_guard<std::mutex> lock(host.mutex);
    if (!load_locked(host, error)) return false;
    if (!to_square_input(linear_rgb, width, height, encoded_srgb, host.session.scratch_input)) {
        error = "invalid frame for subject segmentation";
        return false;
    }
    if (!execute_session(host.session, host.session.scratch_input, probability, error)) return false;
    pw = kModelEdge;
    ph = kModelEdge;
    return true;
}

bool subject_ep_open(SubjectEpSession** session, const std::string& resources_dir,
                     const std::string& runtime_dir, const std::string& ep, bool fallback,
                     std::string& error) {
    if (!session) {
        error = "no session";
        return false;
    }
    *session = nullptr;
    auto* box = new SubjectEpSession();
    box->session.resources = resources_dir;
    box->session.runtime_dir = runtime_dir;
    box->session.want = normalize_ep(ep.empty() ? std::string("auto") : ep);
    box->session.allow_fallback = fallback;
    if (!open_session(box->session, error)) {
        if (error.empty()) error = box->session.status;
        delete box;
        return false;
    }
    *session = box;
    return true;
}

void subject_ep_close(SubjectEpSession* session) {
    if (!session) return;
    release_session(session->session);
    delete session;
}

const char* subject_ep_provider(const SubjectEpSession* session) {
    return session ? session->session.provider.c_str() : "";
}

const char* subject_ep_status(const SubjectEpSession* session) {
    return session ? session->session.status.c_str() : "";
}

const char* subject_ep_runtime(const SubjectEpSession* session) {
    return session ? session->session.dll_path.c_str() : "";
}

bool subject_ep_prepare(const float* rgb, uint32_t width, uint32_t height, bool encoded_srgb,
                        std::vector<float>& prepared, std::string& error) {
    if (!to_square_input(rgb, width, height, encoded_srgb, prepared)) {
        error = "invalid frame for subject segmentation";
        return false;
    }
    return true;
}

bool subject_ep_execute(SubjectEpSession* session, std::vector<float>& prepared,
                        std::vector<float>& probability, std::string& error) {
    if (!session || !session->session.available) {
        error = session ? session->session.status : "no session";
        return false;
    }
    return execute_session(session->session, prepared, probability, error);
}

}  // namespace spkhost
