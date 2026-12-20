// ort_session.cpp -- dynamic ONNX Runtime loader and multi-IO session wrapper.
#include "ai/ort_session.hpp"
#include "ai/ort_compat.hpp"
#include "subject_outcome.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <thread>

#ifdef __linux__
#include <dlfcn.h>
#endif

namespace spkhost::ai {
namespace {

std::string classify_run_failure(const std::string& why) {
    if (why.find("non-finite") != std::string::npos ||
        why.find("empty tensor") != std::string::npos ||
        why.find("invalid ONNX input") != std::string::npos)
        return "invalid_output";
    return "run_failed";
}

std::string ort_error(const OrtApi* api, OrtStatus* status) {
    if (!status) return "unknown onnxruntime error";
    std::string message = api->GetErrorMessage(status);
    api->ReleaseStatus(status);
    return message;
}

#ifdef _WIN32
std::filesystem::path find_ort_dll(const std::string& resources,
                                   const std::string& runtime_dir,
                                   const std::string& model_dir) {
    namespace fs = std::filesystem;
    if (!runtime_dir.empty()) {
        const fs::path direct = detail::utf8_fs(runtime_dir) / "onnxruntime.dll";
        if (fs::is_regular_file(direct)) return direct;
    }
    if (!model_dir.empty()) {
        const fs::path in_pack = detail::utf8_fs(model_dir) / "onnxruntime.dll";
        if (fs::is_regular_file(in_pack)) return in_pack;
    }
    if (!resources.empty()) {
        const fs::path root = detail::utf8_fs(resources);
        const fs::path candidates[] = {
            root.parent_path() / "onnxruntime.dll",
            root / "onnxruntime.dll",
            root.parent_path().parent_path() / "onnxruntime.dll",
        };
        for (const auto& candidate : candidates) {
            if (fs::is_regular_file(candidate)) return candidate;
        }
    }
    wchar_t exe[32768]{};
    const DWORD got = GetModuleFileNameW(nullptr, exe, DWORD(std::size(exe)));
    if (got > 0 && got < std::size(exe)) {
        const fs::path beside = fs::path(exe).parent_path() / "onnxruntime.dll";
        if (fs::is_regular_file(beside)) return beside;
    }
    return {};
}
#endif

bool create_session_options(const OrtApi* api, int threads, OrtSessionOptions*& options, std::string& error) {
    options = nullptr;
    OrtStatus* st = api->CreateSessionOptions(&options);
    if (st) {
        error = ort_error(api, st);
        options = nullptr;
        return false;
    }
    auto ignore = [&](OrtStatus* opt) {
        if (opt) api->ReleaseStatus(opt);
    };
    ignore(api->SetIntraOpNumThreads(options, threads));
    ignore(api->SetInterOpNumThreads(options, 1));
    // Measured on BiRefNet_lite FP16 (RTX 4070 Laptop): ORT_ENABLE_BASIC cuts
    // cold DirectML session creation+run from 7.84 s to 6.57 s (-1.27 s) and
    // CPU cold start from 22.1 s to 8.2 s (-13.9 s) at IoU = 0.9988 vs ALL.
    GraphOptimizationLevel opt_level = ORT_ENABLE_BASIC;
    if (const char* env = std::getenv("CLEARROLL_ORT_OPT_LEVEL")) {
        if (std::strcmp(env, "disable") == 0) opt_level = ORT_DISABLE_ALL;
        else if (std::strcmp(env, "basic") == 0) opt_level = ORT_ENABLE_BASIC;
        else if (std::strcmp(env, "extended") == 0) opt_level = ORT_ENABLE_EXTENDED;
        else if (std::strcmp(env, "all") == 0) opt_level = ORT_ENABLE_ALL;
    }
    ignore(api->SetSessionGraphOptimizationLevel(options, opt_level));
    return true;
}

#if defined(_WIN32) || defined(__linux__)
#ifdef _WIN32
using AppendDmlFn = OrtStatus*(ORT_API_CALL*)(OrtSessionOptions*, int);

// DirectML does not implement the memory-pattern planner or parallel execution,
// and a session created without those two calls fails or falls off the GPU on the first run.
#endif
bool append_provider(const OrtApi* api,
                     void* module,
                     OrtSessionOptions* options,
                     const char* which,
                     int device_id,
                     bool explain,
                     std::string& got,
                     std::string& note) {
    if (std::strcmp(which, "dml") == 0) {
#ifdef _WIN32
        OrtStatus* st = api->DisableMemPattern(options);
        if (st) { note = ort_error(api, st); return false; }
        st = api->SetSessionExecutionMode(options, ORT_SEQUENTIAL);
        if (st) { note = ort_error(api, st); return false; }
        auto append = detail::dll_proc<AppendDmlFn>(reinterpret_cast<HMODULE>(module), "OrtSessionOptionsAppendExecutionProvider_DML");
        if (!append) {
            if (explain) {
                note = "OrtSessionOptionsAppendExecutionProvider_DML is not exported by this onnxruntime.dll";
            }
            return false;
        }
        st = append(options, device_id);
        if (st) { note = ort_error(api, st); return false; }
        got = "DirectML";
        return true;
#else
        (void)module;
        (void)explain;
        note = "DirectML is only available on Windows";
        return false;
#endif
    }
    if (std::strcmp(which, "tensorrt") == 0) {
        if (api->CreateTensorRTProviderOptions && api->UpdateTensorRTProviderOptions &&
            api->SessionOptionsAppendExecutionProvider_TensorRT_V2 && api->ReleaseTensorRTProviderOptions) {
            OrtTensorRTProviderOptionsV2* trt = nullptr;
            OrtStatus* st = api->CreateTensorRTProviderOptions(&trt);
            if (!st && trt) {
                const std::string dev_str = std::to_string(device_id);
                const char* keys[3] = {"device_id", "trt_fp16_enable", "trt_engine_cache_enable"};
                const char* vals[3] = {dev_str.c_str(), "1", "1"};
                st = api->UpdateTensorRTProviderOptions(trt, keys, vals, 3);
                if (!st) st = api->SessionOptionsAppendExecutionProvider_TensorRT_V2(options, trt);
                api->ReleaseTensorRTProviderOptions(trt);
                if (st) { note = ort_error(api, st); return false; }
                got = "TensorRT";
                return true;
            }
            if (st) { note = ort_error(api, st); return false; }
        }
        note = "TensorRT execution provider is unavailable in this ONNX Runtime library";
        return false;
    }
    if (std::strcmp(which, "cuda") == 0) {
        if (api->CreateCUDAProviderOptions && api->UpdateCUDAProviderOptions &&
            api->SessionOptionsAppendExecutionProvider_CUDA_V2 && api->ReleaseCUDAProviderOptions) {
            OrtCUDAProviderOptionsV2* cuda_v2 = nullptr;
            OrtStatus* st = api->CreateCUDAProviderOptions(&cuda_v2);
            if (!st && cuda_v2) {
                const std::string dev_str = std::to_string(device_id);
                const char* keys[3] = {"device_id", "cudnn_conv_algo_search", "arena_extend_strategy"};
                const char* vals[3] = {dev_str.c_str(), "HEURISTIC", "kSameAsRequested"};
                st = api->UpdateCUDAProviderOptions(cuda_v2, keys, vals, 3);
                if (!st) st = api->SessionOptionsAppendExecutionProvider_CUDA_V2(options, cuda_v2);
                api->ReleaseCUDAProviderOptions(cuda_v2);
                if (st) { note = ort_error(api, st); return false; }
                got = "CUDA";
                return true;
            }
            if (st) {
                api->ReleaseStatus(st);
            }
        }
        if (api->SessionOptionsAppendExecutionProvider_CUDA) {
            OrtCUDAProviderOptions cuda{};
            cuda.device_id = device_id;
            OrtStatus* st = api->SessionOptionsAppendExecutionProvider_CUDA(options, &cuda);
            if (st) { note = ort_error(api, st); return false; }
            got = "CUDA";
            return true;
        }
        note = "CUDA execution provider is unavailable in this ONNX Runtime library";
        return false;
    }
    if (std::strcmp(which, "openvino") == 0) {
        if (api->SessionOptionsAppendExecutionProvider_OpenVINO_V2) {
            const char* keys[1] = {"device_type"};
            const char* vals[1] = {"AUTO"};
            OrtStatus* st = api->SessionOptionsAppendExecutionProvider_OpenVINO_V2(options, keys, vals, 1);
            if (st) { note = ort_error(api, st); return false; }
            got = "OpenVINO";
            return true;
        }
        note = "OpenVINO execution provider is unavailable in this ONNX Runtime library";
        return false;
    }
    return false;
}
#endif

}  // namespace

OrtDllLoader& OrtDllLoader::instance() {
    static OrtDllLoader loader;
    return loader;
}

bool OrtDllLoader::ensure_loaded(const std::string& resources_dir,
                                 const std::string& runtime_dir,
                                 const std::string& model_dir,
                                 std::string& error) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (api_ != nullptr) return true;
    tried_ = true;
#if !defined(_WIN32) && !defined(__linux__)
    (void)resources_dir;
    (void)runtime_dir;
    (void)model_dir;
    last_error_ = "dynamic ONNX Runtime loading is supported on Windows and Linux";
    error = last_error_;
    return false;
#else
    std::string effective_runtime = runtime_dir;
    if (effective_runtime.empty()) {
        const char* env = std::getenv("CLEARROLL_ORT_DIR");
        if (!env || !*env) env = std::getenv("SPEKTRALAB_ORT_DIR");
        if (env && *env) effective_runtime = env;
    }

    using GetApiBase = const OrtApiBase*(ORT_API_CALL*)();
#ifdef _WIN32
    constexpr const char* library_name = "onnxruntime.dll";
    const auto found = find_ort_dll(resources_dir, effective_runtime, model_dir);
    if (found.empty()) {
        last_error_ = "onnxruntime.dll not found in the L1 model pack or beside the host resources";
        path_ = last_error_;
        error = last_error_;
        return false;
    }
    std::error_code ec;
    const std::filesystem::path full = std::filesystem::absolute(found, ec);
    const std::filesystem::path& use = ec ? found : full;
    const DWORD flags = LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS;
    HMODULE mod = nullptr;
    if (use.is_absolute()) {
        mod = LoadLibraryExW(use.c_str(), nullptr, flags);
    }
    if (!mod) mod = LoadLibraryW(use.c_str());
    if (!mod) {
        last_error_ = "could not load " + detail::narrow(use.wstring()) + " (" + detail::win32_error() +
                      "). DirectML.dll has to sit in the same directory as onnxruntime.dll.";
        path_ = last_error_;
        error = last_error_;
        return false;
    }
    const auto get_base = detail::dll_proc<GetApiBase>(mod, "OrtGetApiBase");
    const auto close = [mod] { FreeLibrary(mod); };
    const auto resolved_path = detail::narrow(use.wstring());
#else
    (void)resources_dir;
    (void)model_dir;
    constexpr const char* library_name = "libonnxruntime.so";
    // Use the system loader when no runtime directory was configured. A
    // configured directory is explicit, so report errors for that exact file.
    const auto resolved_path = effective_runtime.empty() ? std::string(library_name)
        : (detail::utf8_fs(effective_runtime) / library_name).string();
    void* mod = dlopen(resolved_path.c_str(), RTLD_NOW | RTLD_LOCAL);
    if (!mod) {
        const char* reason = dlerror();
        last_error_ = "could not load " + resolved_path + (reason ? " (" + std::string(reason) + ")" : "");
        error = last_error_;
        return false;
    }
    const auto get_base = reinterpret_cast<GetApiBase>(dlsym(mod, "OrtGetApiBase"));
    const auto close = [mod] { dlclose(mod); };
#endif
    if (!get_base) {
        close();
        last_error_ = std::string("OrtGetApiBase missing from ") + library_name;
        path_ = last_error_;
        error = last_error_;
        return false;
    }
    const OrtApiBase* base = get_base();
    const OrtApi* resolved = base ? base->GetApi(ORT_API_VERSION) : nullptr;
    if (!resolved) {
        close();
        last_error_ = "onnxruntime API version mismatch";
        path_ = last_error_;
        error = last_error_;
        return false;
    }
    module_ = reinterpret_cast<void*>(mod);
    api_ = resolved;
    path_ = resolved_path;
    if (base && base->GetVersionString) {
        const char* ver = base->GetVersionString();
        if (ver) version_ = ver;
    }
    available_providers_.clear();
    if (resolved->GetAvailableProviders && resolved->ReleaseAvailableProviders) {
        char** provs = nullptr;
        int n_provs = 0;
        OrtStatus* pst = resolved->GetAvailableProviders(&provs, &n_provs);
        if (!pst && provs && n_provs > 0) {
            for (int i = 0; i < n_provs; ++i) {
                if (provs[i]) available_providers_.emplace_back(provs[i]);
            }
            resolved->ReleaseAvailableProviders(provs, n_provs);
        } else if (pst) {
            resolved->ReleaseStatus(pst);
        }
    }
    last_error_.clear();
    return true;
#endif
}

const OrtApi* OrtDllLoader::api() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return api_;
}

void* OrtDllLoader::native_handle() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return module_;
}

OrtDllInfo OrtDllLoader::info() const {
    std::lock_guard<std::mutex> lock(mutex_);
    OrtDllInfo out;
    out.loaded = api_ != nullptr;
    out.tried = tried_;
    out.path = (api_ != nullptr) ? path_ : std::string{};
    out.version = version_;
    out.last_error = last_error_;
    out.available_providers = available_providers_;
    return out;
}

OrtSessionWrapper::~OrtSessionWrapper() {
    release();
}

bool OrtSessionWrapper::skip_constant_folding(const std::string& provider, const std::string& path,
                                             const char* override_level) {
    if (provider != "DirectML" || (override_level && *override_level)) return false;
    return path.substr(path.find_last_of("/\\") + 1) == "birefnet-lite-fp16.onnx";
}

std::string OrtSessionWrapper::normalize_ep(std::string text) {
    for (char& c : text) c = char(std::tolower(static_cast<unsigned char>(c)));
    if (text == "directml") return "dml";
    if (text == "trt") return "tensorrt";
    if (text == "ov") return "openvino";
    if (text == "cpu" || text == "dml" || text == "cuda" || text == "tensorrt" || text == "openvino" || text == "auto") {
        return text;
    }
    return "auto";
}

std::string OrtSessionWrapper::default_ep_request() {
    const char* env = std::getenv("CLEARROLL_ORT_EP");
    if (!env || !*env) env = std::getenv("SPEKTRALAB_ORT_EP");
    if (!env || !*env) return "auto";
    return normalize_ep(env);
}

int OrtSessionWrapper::default_intra_threads() {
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

int OrtSessionWrapper::default_device_id() {
    const char* env = std::getenv("CLEARROLL_ORT_DEVICE");
    if (!env || !*env) env = std::getenv("SPEKTRALAB_ORT_DEVICE");
    if (!env || !*env) return 0;
    char* end = nullptr;
    const long parsed = std::strtol(env, &end, 10);
    if (end == env || *end != '\0' || parsed < 0 || parsed > 15) return 0;
    return int(parsed);
}

void OrtSessionWrapper::release() {
    if (api_) {
        if (persistent_output_) api_->ReleaseValue(persistent_output_);
        if (session_) api_->ReleaseSession(session_);
        if (memory_) api_->ReleaseMemoryInfo(memory_);
        if (env_) api_->ReleaseEnv(env_);
    }
    persistent_output_ = nullptr;
    session_ = nullptr;
    memory_ = nullptr;
    env_ = nullptr;
    available_ = false;
    attempted_ = false;
    input_names_.clear();
    output_names_.clear();
    persistent_output_dims_.clear();
    std::vector<float>().swap(scratch_output_);
}

bool OrtSessionWrapper::bind_io(std::string& error) {
    input_names_.clear();
    output_names_.clear();
    OrtAllocator* allocator = nullptr;
    OrtStatus* st = api_->GetAllocatorWithDefaultOptions(&allocator);
    if (st) { error = ort_error(api_, st); return false; }

    size_t n_inputs = 0;
    st = api_->SessionGetInputCount(session_, &n_inputs);
    if (st) { error = ort_error(api_, st); return false; }
    if (n_inputs == 0) { error = "ONNX model declares 0 inputs"; return false; }
    for (size_t i = 0; i < n_inputs; ++i) {
        char* name = nullptr;
        st = api_->SessionGetInputName(session_, i, allocator, &name);
        if (st) { error = ort_error(api_, st); return false; }
        input_names_.emplace_back(name ? name : "");
        if (name) allocator->Free(allocator, name);
    }

    size_t n_outputs = 0;
    st = api_->SessionGetOutputCount(session_, &n_outputs);
    if (st) { error = ort_error(api_, st); return false; }
    if (n_outputs == 0) { error = "ONNX model declares 0 outputs"; return false; }
    for (size_t i = 0; i < n_outputs; ++i) {
        char* name = nullptr;
        st = api_->SessionGetOutputName(session_, i, allocator, &name);
        if (st) { error = ort_error(api_, st); return false; }
        output_names_.emplace_back(name ? name : "");
        if (name) allocator->Free(allocator, name);
    }

    if (!memory_) {
        st = api_->CreateCpuMemoryInfo(OrtArenaAllocator, OrtMemTypeDefault, &memory_);
        if (st) { error = ort_error(api_, st); return false; }
    }
    return true;
}

bool OrtSessionWrapper::rebuild_cpu(std::string& error) {
    if (persistent_output_ && api_) {
        api_->ReleaseValue(persistent_output_);
        persistent_output_ = nullptr;
    }
    persistent_output_dims_.clear();
    scratch_output_.clear();
    if (session_ && api_) {
        api_->ReleaseSession(session_);
        session_ = nullptr;
    }
    OrtSessionOptions* options = nullptr;
    if (!create_session_options(api_, threads_, options, error)) return false;
    const auto model = detail::utf8_fs(model_utf8_);
    OrtStatus* st = api_->CreateSession(env_, model.c_str(), options, &session_);
    api_->ReleaseSessionOptions(options);
    if (st) {
        error = ort_error(api_, st);
        session_ = nullptr;
        return false;
    }
    if (!bind_io(error)) return false;
    provider_ = "CPU";
    actual_device_ = -1;
    return true;
}

bool OrtSessionWrapper::open(const OrtSessionConfig& config, std::string& error) {
    release();
    model_utf8_ = config.model_path;
    resources_ = config.resources_dir;
    runtime_dir_ = config.runtime_dir;
    want_ = normalize_ep(config.ep_request.empty() ? default_ep_request() : config.ep_request);
    allow_fallback_ = config.allow_fallback;
    threads_ = config.intra_threads > 0 ? config.intra_threads : default_intra_threads();
    device_id_ = config.device_id >= 0 ? config.device_id : default_device_id();
    log_tag_ = config.log_tag.empty() ? std::string("clearroll-ai") : config.log_tag;
    requested_device_ = device_id_;
    actual_device_ = -1;
    cpu_fallback_ = false;
    fallback_reason_ = "none";
    failure_reason_ = "none";
    last_run_succeeded_ = false;
    model_kind_ = subject_detail::model_kind_from_path(model_utf8_);
    return open_impl(error);
}

bool OrtSessionWrapper::open_impl(std::string& error) {
    attempted_ = true;
#if !defined(_WIN32) && !defined(__linux__)
    status_ = "ONNX Runtime host integration is supported on Windows and Linux";
    available_ = false;
    failure_reason_ = "runtime_unavailable";
    error = status_;
    return false;
#else
    if (model_utf8_.empty()) {
        status_ = "ONNX model path is empty";
        available_ = false;
        failure_reason_ = "model_missing";
        error = status_;
        return false;
    }
    const std::filesystem::path model_fs = detail::utf8_fs(model_utf8_);
    std::error_code ec;
    if (!std::filesystem::is_regular_file(model_fs, ec)) {
        status_ = "ONNX model not found: " + model_utf8_;
        available_ = false;
        failure_reason_ = "model_missing";
        error = status_;
        return false;
    }
#ifdef _WIN32
    const auto model_dir = detail::narrow(model_fs.parent_path().wstring());
#else
    const auto model_dir = model_fs.parent_path().string();
#endif
    if (!OrtDllLoader::instance().ensure_loaded(resources_, runtime_dir_, model_dir, error)) {
        status_ = error;
        available_ = false;
        failure_reason_ = "runtime_unavailable";
        return false;
    }
    api_ = OrtDllLoader::instance().api();
    const OrtDllInfo dll = OrtDllLoader::instance().info();
    dll_path_ = dll.path;
    ort_version_ = dll.version;

    OrtStatus* st = api_->CreateEnv(ORT_LOGGING_LEVEL_ERROR, log_tag_.c_str(), &env_);
    if (st) {
        status_ = ort_error(api_, st);
        available_ = false;
        failure_reason_ = "runtime_unavailable";
        error = status_;
        release();
        return false;
    }

    OrtSessionOptions* options = nullptr;
    if (!create_session_options(api_, threads_, options, error)) {
        status_ = error;
        available_ = false;
        failure_reason_ = "model_load_failed";
        release();
        return false;
    }

    std::string provider = "CPU";
    std::string provider_note;
    const char* tries[4] = {};
    int ntries = 0;
    auto has_prov = [&](const char* needle) {
        if (dll.available_providers.empty()) return false;
        for (const auto& p : dll.available_providers) {
            if (p == needle) return true;
        }
        return false;
    };
    if (want_ == "auto") {
        if (!dll.available_providers.empty()) {
            if (has_prov("TensorrtExecutionProvider")) tries[ntries++] = "tensorrt";
            if (has_prov("CUDAExecutionProvider")) tries[ntries++] = "cuda";
            if (has_prov("DmlExecutionProvider")) tries[ntries++] = "dml";
            if (has_prov("OpenVINOExecutionProvider")) tries[ntries++] = "openvino";
        }
#ifdef _WIN32
        if (ntries == 0) {
            tries[ntries++] = "dml";
            tries[ntries++] = "cuda";
        }
#endif
    } else if (want_ == "tensorrt") {
        tries[ntries++] = "tensorrt";
    } else if (want_ == "cuda") {
        tries[ntries++] = "cuda";
    } else if (want_ == "dml") {
        tries[ntries++] = "dml";
    } else if (want_ == "openvino") {
        tries[ntries++] = "openvino";
    }

    void* mod = OrtDllLoader::instance().native_handle();
    bool gpu_attempted = false;
    bool gpu_failed = false;
    std::string gpu_fail_reason = "none";
    for (int i = 0; i < ntries && !session_; ++i) {
        std::string got, why;
        const bool explain = want_ != "auto";
        gpu_attempted = true;
        if (!append_provider(api_, mod, options, tries[i], device_id_, explain, got, why)) {
            gpu_failed = true;
            gpu_fail_reason = "provider_unavailable";
            if (!why.empty()) provider_note = why;
            api_->ReleaseSessionOptions(options);
            options = nullptr;
            if (!allow_fallback_ && want_ != "auto" && want_ != "cpu") {
                const std::string message = provider_note.empty()
                    ? std::string("the requested execution provider did not load")
                    : provider_note;
                release();
                attempted_ = true;
                status_ = message;
                error = message;
                failure_reason_ = "provider_unavailable";
                return false;
            }
            if (!create_session_options(api_, threads_, options, error)) {
                release();
                attempted_ = true;
                status_ = error;
                failure_reason_ = "model_load_failed";
                return false;
            }
            continue;
        }
        // Folding this FP16 graph on DirectML adds ~3.5 GiB to the first
        // inference peak. Keep the rest of BASIC, and leave CPU fallback alone.
        if (skip_constant_folding(got, model_utf8_, std::getenv("CLEARROLL_ORT_OPT_LEVEL"))) {
            if (auto* opt = api_->AddSessionConfigEntry(options, "optimization.disable_specified_optimizers",
                                                       "ConstantFolding")) {
                api_->ReleaseStatus(opt); // Older runtimes can still run the original graph.
            }
        }
        st = api_->CreateSession(env_, model_fs.c_str(), options, &session_);
        if (!st) {
            provider = got;
            break;
        }
        gpu_failed = true;
        gpu_fail_reason = "provider_unavailable";
        provider_note = got + " session failed (" + ort_error(api_, st) + ")";
        st = nullptr;
        session_ = nullptr;
        provider = "CPU";
        api_->ReleaseSessionOptions(options);
        options = nullptr;
        if (!allow_fallback_) break;
        if (!create_session_options(api_, threads_, options, error)) {
            release();
            attempted_ = true;
            status_ = error;
            failure_reason_ = "model_load_failed";
            return false;
        }
    }

    if (!session_) {
        const bool stop = !allow_fallback_ && want_ != "cpu" && want_ != "auto";
        if (stop || !options) {
            if (options) api_->ReleaseSessionOptions(options);
            const std::string message = provider_note.empty()
                ? std::string("the requested execution provider did not load")
                : provider_note;
            release();
            attempted_ = true;
            status_ = message;
            error = message;
            failure_reason_ = gpu_failed ? "provider_unavailable" : "model_load_failed";
            return false;
        }
        st = api_->CreateSession(env_, model_fs.c_str(), options, &session_);
        if (st) {
            const std::string message = ort_error(api_, st);
            api_->ReleaseSessionOptions(options);
            release();
            attempted_ = true;
            status_ = message;
            error = message;
            failure_reason_ = "model_load_failed";
            return false;
        }
        provider = "CPU";
    }
    api_->ReleaseSessionOptions(options);

    if (!bind_io(error)) {
        release();
        attempted_ = true;
        status_ = error;
        failure_reason_ = "model_load_failed";
        return false;
    }

    provider_ = provider;
    if (provider_ == "CPU") {
        actual_device_ = -1;
        if (gpu_attempted && gpu_failed) {
            cpu_fallback_ = true;
            fallback_reason_ = gpu_fail_reason == "none" ? "provider_unavailable" : gpu_fail_reason;
        } else {
            cpu_fallback_ = false;
            fallback_reason_ = "none";
        }
    } else {
        actual_device_ = provider_ == "OpenVINO" ? -1 : device_id_;
        cpu_fallback_ = false;
        fallback_reason_ = "none";
    }
    failure_reason_ = "none";
    available_ = true;
    touch();
    status_ = "ready (" + provider_ + ", " + std::to_string(threads_) + " intra-op threads)";
    if (!provider_note.empty() && provider_ == "CPU" &&
        (want_ != "auto" || provider_note.find("session failed") != std::string::npos)) {
        status_ += "; " + provider_note;
    }
    return true;
#endif
}

bool OrtSessionWrapper::run_single_once(const float* input_data,
                                        size_t input_count,
                                        const int64_t* dims,
                                        size_t dim_count,
                                        std::vector<float>& out,
                                        std::vector<int64_t>* out_dims,
                                        std::string& why) {
    if (!available_ || !session_ || !api_ || input_names_.empty() || output_names_.empty()) {
        why = status_.empty() ? "ONNX session is not open" : status_;
        return false;
    }
    if (!input_data || input_count == 0 || !dims || dim_count == 0) {
        why = "invalid ONNX input tensor";
        return false;
    }
    OrtValue* input_value = nullptr;
    OrtStatus* st = api_->CreateTensorWithDataAsOrtValue(
        memory_, const_cast<float*>(input_data), input_count * sizeof(float), dims, dim_count,
        ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &input_value);
    if (st) {
        why = ort_error(api_, st);
        return false;
    }

    const char* input_names[1] = {input_names_[0].c_str()};
    const char* output_names[1] = {output_names_[0].c_str()};
    const bool reused_output = persistent_output_ != nullptr;
    OrtValue* output_value = persistent_output_;
    st = api_->Run(session_, nullptr, input_names, &input_value, 1, output_names, 1, &output_value);
    api_->ReleaseValue(input_value);
    if (st) {
        why = ort_error(api_, st);
        if (reused_output) {
            api_->ReleaseValue(persistent_output_);
            persistent_output_ = nullptr;
            persistent_output_dims_.clear();
            scratch_output_.clear();
        } else if (output_value) {
            api_->ReleaseValue(output_value);
        }
        return false;
    }

    size_t count = 0;
    const float* values = nullptr;
    std::vector<int64_t> queried_dims;
    if (reused_output) {
        count = scratch_output_.size();
        values = scratch_output_.data();
        queried_dims = persistent_output_dims_;
    } else {
        OrtTensorTypeAndShapeInfo* info = nullptr;
        st = api_->GetTensorTypeAndShape(output_value, &info);
        if (st) {
            api_->ReleaseValue(output_value);
            why = ort_error(api_, st);
            return false;
        }
        st = api_->GetTensorShapeElementCount(info, &count);
        if (st) {
            api_->ReleaseTensorTypeAndShapeInfo(info);
            api_->ReleaseValue(output_value);
            why = ort_error(api_, st);
            return false;
        }
        size_t out_rank = 0;
        if (api_->GetDimensionsCount && api_->GetDimensions &&
            api_->GetDimensionsCount(info, &out_rank) == nullptr &&
            out_rank > 0 && out_rank <= 8) {
            queried_dims.resize(out_rank);
            OrtStatus* dim_st = api_->GetDimensions(info, queried_dims.data(), out_rank);
            if (dim_st) {
                api_->ReleaseStatus(dim_st);
                queried_dims.clear();
            }
        }
        api_->ReleaseTensorTypeAndShapeInfo(info);
        if (count == 0) {
            api_->ReleaseValue(output_value);
            why = "ONNX model returned an empty tensor";
            return false;
        }
        float* mutable_values = nullptr;
        st = api_->GetTensorMutableData(output_value, reinterpret_cast<void**>(&mutable_values));
        if (st) {
            api_->ReleaseValue(output_value);
            why = ort_error(api_, st);
            return false;
        }
        values = mutable_values;
    }

    if (count == 0 || !values) {
        if (!reused_output && output_value) api_->ReleaseValue(output_value);
        why = "ONNX model returned an empty tensor";
        return false;
    }
    for (size_t i = 0; i < count; ++i) {
        if (!std::isfinite(values[i])) {
            if (!reused_output) api_->ReleaseValue(output_value);
            why = "non-finite output";
            return false;
        }
    }

    out.assign(values, values + count);
    if (out_dims) *out_dims = queried_dims;

    if (!reused_output) {
        api_->ReleaseValue(output_value);
        if (!queried_dims.empty() && memory_) {
            persistent_output_dims_ = std::move(queried_dims);
            scratch_output_.resize(count);
            OrtValue* persistent = nullptr;
            OrtStatus* cache_st = api_->CreateTensorWithDataAsOrtValue(
                memory_, scratch_output_.data(), scratch_output_.size() * sizeof(float),
                persistent_output_dims_.data(), persistent_output_dims_.size(),
                ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &persistent);
            if (cache_st) {
                api_->ReleaseStatus(cache_st);
                persistent_output_dims_.clear();
                scratch_output_.clear();
            } else {
                persistent_output_ = persistent;
            }
        }
    }
    touch();
    return true;
}

bool OrtSessionWrapper::run_single_float(const float* input_data,
                                         size_t input_count,
                                         const int64_t* dims,
                                         size_t dim_count,
                                         std::vector<float>& out,
                                         std::vector<int64_t>* out_dims,
                                         std::string& error) {
    std::string why;
    if (run_single_once(input_data, input_count, dims, dim_count, out, out_dims, why)) {
        last_run_succeeded_ = true;
        failure_reason_ = "none";
        return true;
    }
    last_run_succeeded_ = false;
    const std::string run_reason = classify_run_failure(why);
    if (provider_ == "CPU" || !allow_fallback_) {
        failure_reason_ = run_reason;
        error = why;
        return false;
    }
    const std::string failed = provider_;
    std::fprintf(stderr, "clearroll-host warn: ai_runtime (%s): %s inference failed (%s); retrying on CPU\n",
                 log_tag_.c_str(), failed.c_str(), why.c_str());
    std::fflush(stderr);
    std::string rebuild_error;
    if (!rebuild_cpu(rebuild_error)) {
        failure_reason_ = "model_load_failed";
        error = rebuild_error.empty() ? why : rebuild_error;
        available_ = false;
        status_ = error;
        return false;
    }
    provider_ = "CPU";
    actual_device_ = -1;
    cpu_fallback_ = true;
    fallback_reason_ = run_reason;
    status_ = "ready (CPU, " + std::to_string(threads_) + " intra-op threads); " +
              failed + " inference failed (" + why + ")";
    if (run_single_once(input_data, input_count, dims, dim_count, out, out_dims, why)) {
        last_run_succeeded_ = true;
        failure_reason_ = "none";
        return true;
    }
    last_run_succeeded_ = false;
    failure_reason_ = classify_run_failure(why);
    error = why;
    return false;
}

bool OrtSessionWrapper::run_multi_once(const std::vector<FloatTensorView>& inputs,
                                       std::vector<FloatTensorOutput>& outputs,
                                       std::string& why) {
    if (!available_ || !session_ || !api_) {
        why = status_.empty() ? "ONNX session is not open" : status_;
        return false;
    }
    if (inputs.empty() || inputs.size() != input_names_.size()) {
        why = "ONNX input count mismatch";
        return false;
    }

    std::vector<OrtValue*> ort_inputs(inputs.size(), nullptr);
    std::vector<const char*> in_names(inputs.size(), nullptr);
    auto free_inputs = [&] {
        for (OrtValue* v : ort_inputs) {
            if (v) api_->ReleaseValue(v);
        }
    };

    for (size_t i = 0; i < inputs.size(); ++i) {
        const FloatTensorView& view = inputs[i];
        if (!view.data || view.count == 0 || view.dims.empty()) {
            free_inputs();
            why = "invalid multi-tensor ONNX input";
            return false;
        }
        in_names[i] = view.name.empty() ? input_names_[i].c_str() : view.name.c_str();
        OrtStatus* st = api_->CreateTensorWithDataAsOrtValue(
            memory_, const_cast<float*>(view.data), view.count * sizeof(float),
            view.dims.data(), view.dims.size(),
            ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &ort_inputs[i]);
        if (st) {
            why = ort_error(api_, st);
            free_inputs();
            return false;
        }
    }

    std::vector<const char*> out_names(output_names_.size(), nullptr);
    for (size_t i = 0; i < output_names_.size(); ++i) out_names[i] = output_names_[i].c_str();
    std::vector<OrtValue*> ort_outputs(output_names_.size(), nullptr);

    OrtStatus* st = api_->Run(
        session_, nullptr, in_names.data(), ort_inputs.data(), ort_inputs.size(),
        out_names.data(), out_names.size(), ort_outputs.data());
    free_inputs();

    auto free_outputs = [&] {
        for (OrtValue* v : ort_outputs) {
            if (v) api_->ReleaseValue(v);
        }
    };

    if (st) {
        why = ort_error(api_, st);
        free_outputs();
        return false;
    }

    outputs.clear();
    outputs.resize(output_names_.size());
    for (size_t i = 0; i < ort_outputs.size(); ++i) {
        OrtValue* ov = ort_outputs[i];
        if (!ov) {
            free_outputs();
            why = "ONNX returned null output tensor";
            return false;
        }
        OrtTensorTypeAndShapeInfo* info = nullptr;
        st = api_->GetTensorTypeAndShape(ov, &info);
        if (st) {
            why = ort_error(api_, st);
            free_outputs();
            return false;
        }
        size_t count = 0;
        st = api_->GetTensorShapeElementCount(info, &count);
        if (st) {
            api_->ReleaseTensorTypeAndShapeInfo(info);
            why = ort_error(api_, st);
            free_outputs();
            return false;
        }
        size_t out_rank = 0;
        if (api_->GetDimensionsCount && api_->GetDimensions &&
            api_->GetDimensionsCount(info, &out_rank) == nullptr &&
            out_rank > 0 && out_rank <= 8) {
            outputs[i].dims.resize(out_rank);
            OrtStatus* dim_st = api_->GetDimensions(info, outputs[i].dims.data(), out_rank);
            if (dim_st) {
                api_->ReleaseStatus(dim_st);
                outputs[i].dims.clear();
            }
        }
        api_->ReleaseTensorTypeAndShapeInfo(info);
        float* raw = nullptr;
        st = api_->GetTensorMutableData(ov, reinterpret_cast<void**>(&raw));
        if (st || !raw) {
            why = st ? ort_error(api_, st) : "ONNX output tensor pointer null";
            free_outputs();
            return false;
        }
        for (size_t k = 0; k < count; ++k) {
            if (!std::isfinite(raw[k])) {
                free_outputs();
                why = "non-finite output";
                return false;
            }
        }
        outputs[i].name = output_names_[i];
        outputs[i].data.assign(raw, raw + count);
    }

    free_outputs();
    touch();
    return true;
}

bool OrtSessionWrapper::run_multi_float(const std::vector<FloatTensorView>& inputs,
                                        std::vector<FloatTensorOutput>& outputs,
                                        std::string& error) {
    std::string why;
    if (run_multi_once(inputs, outputs, why)) {
        last_run_succeeded_ = true;
        failure_reason_ = "none";
        return true;
    }
    last_run_succeeded_ = false;
    const std::string run_reason = classify_run_failure(why);
    if (provider_ == "CPU" || !allow_fallback_) {
        failure_reason_ = run_reason;
        error = why;
        return false;
    }
    const std::string failed = provider_;
    std::fprintf(stderr, "clearroll-host warn: ai_runtime (%s): %s inference failed (%s); retrying on CPU\n",
                 log_tag_.c_str(), failed.c_str(), why.c_str());
    std::fflush(stderr);
    std::string rebuild_error;
    if (!rebuild_cpu(rebuild_error)) {
        failure_reason_ = "model_load_failed";
        error = rebuild_error.empty() ? why : rebuild_error;
        available_ = false;
        status_ = error;
        return false;
    }
    provider_ = "CPU";
    actual_device_ = -1;
    cpu_fallback_ = true;
    fallback_reason_ = run_reason;
    status_ = "ready (CPU, " + std::to_string(threads_) + " intra-op threads); " +
              failed + " inference failed (" + why + ")";
    if (run_multi_once(inputs, outputs, why)) {
        last_run_succeeded_ = true;
        failure_reason_ = "none";
        return true;
    }
    last_run_succeeded_ = false;
    failure_reason_ = classify_run_failure(why);
    error = why;
    return false;
}

}  // namespace spkhost::ai
