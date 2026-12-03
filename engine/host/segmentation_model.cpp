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

struct Segmenter {
    std::mutex mutex;
    bool configured = false;
    bool attempted = false;
    bool available = false;
    std::string status = "not configured";
    std::string resources;
    Module module = nullptr;
    const OrtApi* api = nullptr;
    OrtEnv* env = nullptr;
    OrtSession* session = nullptr;
    OrtMemoryInfo* memory = nullptr;
    std::string input_name;
    std::string output_name;
};

Segmenter& segmenter() {
    static Segmenter state;
    return state;
}

std::wstring widen(const std::string& text) {
#ifdef _WIN32
    if (text.empty()) return {};
    const int size = MultiByteToWideChar(CP_UTF8, 0, text.c_str(), -1, nullptr, 0);
    if (size <= 0) return {};
    std::wstring out(size_t(size - 1), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, text.c_str(), -1, out.data(), size);
    return out;
#else
    return std::wstring(text.begin(), text.end());
#endif
}

std::string narrow(const std::wstring& text) {
#ifdef _WIN32
    if (text.empty()) return {};
    const int size = WideCharToMultiByte(CP_UTF8, 0, text.c_str(), -1, nullptr, 0, nullptr, nullptr);
    if (size <= 0) return {};
    std::string out(size_t(size - 1), '\0');
    WideCharToMultiByte(CP_UTF8, 0, text.c_str(), -1, out.data(), size, nullptr, nullptr);
    return out;
#else
    return std::string(text.begin(), text.end());
#endif
}

std::filesystem::path utf8_fs(const std::string& text) {
    return std::filesystem::path(std::u8string(reinterpret_cast<const char8_t*>(text.data()), text.size()));
}

std::filesystem::path find_dll(const std::string& resources) {
    namespace fs = std::filesystem;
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

std::filesystem::path find_model(const std::string& resources) {
    namespace fs = std::filesystem;
    const fs::path root = utf8_fs(resources);
    const fs::path candidates[] = {
        root / "segmentation" / "isnet-general-use.onnx",
        root.parent_path() / "segmentation" / "isnet-general-use.onnx",
        root.parent_path().parent_path() / "segmentation" / "isnet-general-use.onnx",
    };
    for (const auto& candidate : candidates)
        if (fs::is_regular_file(candidate)) return candidate;
    return {};
}

std::string ort_error(const OrtApi* api, OrtStatus* status) {
    if (!status) return "unknown onnxruntime error";
    std::string message = api->GetErrorMessage(status);
    api->ReleaseStatus(status);
    return message;
}

// Logical CPUs, unless SPEKTRALAB_ORT_THREADS names a count in 1..256.
// The Windows CPU package honours SetIntraOpNumThreads. A build that uses
// OpenMP ignores it and follows OMP_NUM_THREADS instead; setting it is still
// the right request for the package this host ships.
int ort_intra_threads() {
    if (const char* env = std::getenv("SPEKTRALAB_ORT_THREADS")) {
        char* end = nullptr;
        const unsigned long parsed = std::strtoul(env, &end, 10);
        if (end != env && *end == '\0' && parsed >= 1 && parsed <= 256) return int(parsed);
    }
    const unsigned hardware = std::thread::hardware_concurrency();
    return int(hardware == 0 ? 4u : hardware);
}

std::string ort_ep_request() {
    const char* env = std::getenv("SPEKTRALAB_ORT_EP");
    if (!env || !*env) return "auto";
    std::string text = env;
    for (char& c : text) c = char(std::tolower(static_cast<unsigned char>(c)));
    if (text == "cpu" || text == "dml" || text == "cuda" || text == "auto") return text;
    return "auto";
}

int ort_device_id() {
    const char* env = std::getenv("SPEKTRALAB_ORT_DEVICE");
    if (!env || !*env) return 0;
    char* end = nullptr;
    const long parsed = std::strtol(env, &end, 10);
    if (end == env || *end != '\0' || parsed < 0 || parsed > 15) return 0;
    return int(parsed);
}

#ifdef _WIN32
using AppendDmlFn = OrtStatus*(ORT_API_CALL*)(OrtSessionOptions*, int);

// True when `options` now prefers `which` ("dml" or "cuda"). On failure the
// options may have been modified; the caller discards them. `explain` is set
// for an explicit SPEKTRALAB_ORT_EP request so a missing entry point is visible.
bool append_one_provider(Segmenter& s, OrtSessionOptions* options, const char* which, bool explain,
                         std::string& provider, std::string& note) {
    const int device = ort_device_id();
    if (std::strcmp(which, "dml") == 0) {
        auto append = reinterpret_cast<AppendDmlFn>(
            GetProcAddress(s.module, "OrtSessionOptionsAppendExecutionProvider_DML"));
        if (!append) {
            if (explain)
                note = "OrtSessionOptionsAppendExecutionProvider_DML is not exported by this onnxruntime.dll";
            return false;
        }
        OrtStatus* st = append(options, device);
        if (st) { note = ort_error(s.api, st); return false; }
        provider = "DirectML";
        return true;
    }
    if (std::strcmp(which, "cuda") == 0) {
        OrtCUDAProviderOptions cuda;
        cuda.device_id = device;
        OrtStatus* st = s.api->SessionOptionsAppendExecutionProvider_CUDA(options, &cuda);
        if (st) { note = ort_error(s.api, st); return false; }
        provider = "CUDA";
        return true;
    }
    return false;
}
#endif

bool load_locked(Segmenter& s, std::string& error) {
    if (s.attempted) {
        if (!s.available) error = s.status;
        return s.available;
    }
    s.attempted = true;
#ifdef _WIN32
    const auto dll = find_dll(s.resources);
    if (dll.empty()) { s.status = "onnxruntime.dll not found beside the host resources"; error = s.status; return false; }
    // Search the DLL's own directory first so a DirectML build can find
    // DirectML.dll beside onnxruntime.dll. The CPU build has no such dependency.
    s.module = dll.is_absolute()
        ? LoadLibraryExW(dll.wstring().c_str(), nullptr, LOAD_WITH_ALTERED_SEARCH_PATH)
        : LoadLibraryW(dll.wstring().c_str());
    if (!s.module) { s.status = "could not load " + narrow(dll.wstring()); error = s.status; return false; }
    using GetApiBase = const OrtApiBase*(ORT_API_CALL*)();
    auto get_base = reinterpret_cast<GetApiBase>(GetProcAddress(s.module, "OrtGetApiBase"));
    if (!get_base) { s.status = "OrtGetApiBase missing from onnxruntime.dll"; error = s.status; return false; }
    const OrtApiBase* base = get_base();
    s.api = base ? base->GetApi(ORT_API_VERSION) : nullptr;
#else
    s.status = "the subject model is only enabled on Windows";
    error = s.status;
    return false;
#endif
    if (!s.api) { s.status = "onnxruntime API version mismatch"; error = s.status; return false; }
    const auto model = find_model(s.resources);
    if (model.empty()) { s.status = "segmentation/isnet-general-use.onnx not found"; error = s.status; return false; }
    OrtStatus* st = nullptr;
    st = s.api->CreateEnv(ORT_LOGGING_LEVEL_WARNING, "spektralab-subject", &s.env);
    if (st) { s.status = ort_error(s.api, st); error = s.status; return false; }
    const int threads = ort_intra_threads();
    const std::string want = ort_ep_request();
    auto make_options = [&](OrtSessionOptions*& options) -> bool {
        st = s.api->CreateSessionOptions(&options);
        if (st) { s.status = ort_error(s.api, st); error = s.status; return false; }
        OrtStatus* opt = s.api->SetIntraOpNumThreads(options, threads);
        if (opt) s.api->ReleaseStatus(opt);
        opt = s.api->SetInterOpNumThreads(options, 1);
        if (opt) s.api->ReleaseStatus(opt);
        opt = s.api->SetSessionGraphOptimizationLevel(options, ORT_ENABLE_ALL);
        if (opt) s.api->ReleaseStatus(opt);
        return true;
    };
    OrtSessionOptions* options = nullptr;
    if (!make_options(options)) return false;
    std::string provider = "CPU";
    std::string provider_note;
#ifdef _WIN32
    // auto: DirectML when this DLL exports it (the DirectML package), else CUDA
    // when this DLL has that provider, else the CPU provider in the stock
    // Microsoft.ML.OnnxRuntime package. SPEKTRALAB_ORT_EP is cpu, dml, cuda or
    // auto. Each attempt gets a fresh options object, and a GPU session that
    // fails to load is retried on CPU so a missing driver never disables the mask.
    const char* tries[2] = {};
    int ntries = 0;
    if (want == "dml" || want == "auto") tries[ntries++] = "dml";
    if (want == "cuda" || want == "auto") tries[ntries++] = "cuda";
    const std::wstring model_path = model.wstring();
    for (int i = 0; i < ntries && !s.session; ++i) {
        std::string got, why;
        const bool explain = want != "auto";
        if (!append_one_provider(s, options, tries[i], explain, got, why)) {
            if (!why.empty()) provider_note = why;
            s.api->ReleaseSessionOptions(options);
            options = nullptr;
            if (!make_options(options)) return false;
            continue;
        }
        st = s.api->CreateSession(s.env, model_path.c_str(), options, &s.session);
        if (!st) { provider = got; break; }
        provider_note = got + " session failed (" + ort_error(s.api, st) + ")";
        st = nullptr;
        provider = "CPU";
        s.api->ReleaseSessionOptions(options);
        options = nullptr;
        if (!make_options(options)) return false;
    }
    if (!s.session)
        st = s.api->CreateSession(s.env, model_path.c_str(), options, &s.session);
#else
    st = s.api->CreateSession(s.env, model.string().c_str(), options, &s.session);
#endif
    s.api->ReleaseSessionOptions(options);
    if (st) { s.status = ort_error(s.api, st); error = s.status; return false; }
    OrtAllocator* allocator = nullptr;
    st = s.api->GetAllocatorWithDefaultOptions(&allocator);
    if (st) { s.status = ort_error(s.api, st); error = s.status; return false; }
    char* name = nullptr;
    st = s.api->SessionGetInputName(s.session, 0, allocator, &name);
    if (st) { s.status = ort_error(s.api, st); error = s.status; return false; }
    s.input_name = name ? name : "";
    if (name) allocator->Free(allocator, name);
    st = s.api->SessionGetOutputName(s.session, 0, allocator, &name);
    if (st) { s.status = ort_error(s.api, st); error = s.status; return false; }
    s.output_name = name ? name : "";
    if (name) allocator->Free(allocator, name);
    st = s.api->CreateCpuMemoryInfo(OrtArenaAllocator, OrtMemTypeDefault, &s.memory);
    if (st) { s.status = ort_error(s.api, st); error = s.status; return false; }
    s.available = true;
    s.status = "isnet-general-use ready (" + provider + ", " + std::to_string(threads) + " intra-op threads)";
    // An explicit dml/cuda request that fell back names the reason. auto stays
    // quiet when the DLL simply has no GPU provider, and speaks up when a
    // provider was present but its session did not load.
    if (!provider_note.empty() && provider == "CPU" && (want != "auto" || provider_note.find("session failed") != std::string::npos))
        s.status += "; " + provider_note;
    std::fprintf(stderr, "subject segmenter: %s\n", s.status.c_str());
    return true;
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

void configure_subject_segmenter(const std::string& resources_dir) {
    Segmenter& s = segmenter();
    std::lock_guard<std::mutex> lock(s.mutex);
    if (!s.configured) {
        s.resources = resources_dir;
        s.configured = true;
    }
}

bool subject_segmenter_available() {
    Segmenter& s = segmenter();
    std::lock_guard<std::mutex> lock(s.mutex);
    std::string error;
    return load_locked(s, error);
}

const std::string& subject_segmenter_status() {
    return segmenter().status;
}

bool predict_subject_probability(const float* linear_rgb, uint32_t width, uint32_t height,
                                 std::vector<float>& probability, uint32_t& pw, uint32_t& ph,
                                 std::string& error, bool encoded_srgb) {
    Segmenter& s = segmenter();
    std::lock_guard<std::mutex> lock(s.mutex);
    if (!load_locked(s, error)) return false;
    std::vector<float> input;
    if (!to_square_input(linear_rgb, width, height, encoded_srgb, input)) {
        error = "invalid frame for subject segmentation";
        return false;
    }
    const int64_t dims[4] = {1, 3, kModelEdge, kModelEdge};
    OrtValue* input_value = nullptr;
    OrtStatus* st = s.api->CreateTensorWithDataAsOrtValue(
        s.memory, input.data(), input.size() * sizeof(float), dims, 4,
        ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &input_value);
    if (st) { error = ort_error(s.api, st); return false; }
    const char* input_names[1] = {s.input_name.c_str()};
    const char* output_names[1] = {s.output_name.c_str()};
    OrtValue* output_value = nullptr;
    st = s.api->Run(s.session, nullptr, input_names, &input_value, 1, output_names, 1, &output_value);
    s.api->ReleaseValue(input_value);
    if (st) { error = ort_error(s.api, st); return false; }
    OrtTensorTypeAndShapeInfo* info = nullptr;
    st = s.api->GetTensorTypeAndShape(output_value, &info);
    if (st) { s.api->ReleaseValue(output_value); error = ort_error(s.api, st); return false; }
    size_t count = 0;
    st = s.api->GetTensorShapeElementCount(info, &count);
    if (st) { s.api->ReleaseTensorTypeAndShapeInfo(info); s.api->ReleaseValue(output_value); error = ort_error(s.api, st); return false; }
    s.api->ReleaseTensorTypeAndShapeInfo(info);
    if (count < size_t(kModelEdge) * kModelEdge) {
        s.api->ReleaseValue(output_value);
        error = "subject model returned an unexpected tensor size";
        return false;
    }
    float* values = nullptr;
    st = s.api->GetTensorMutableData(output_value, reinterpret_cast<void**>(&values));
    if (st) { s.api->ReleaseValue(output_value); error = ort_error(s.api, st); return false; }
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
    s.api->ReleaseValue(output_value);
    pw = kModelEdge; ph = kModelEdge;
    return true;
}

}  // namespace spkhost
