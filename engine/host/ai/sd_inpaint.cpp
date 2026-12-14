#include "sd_inpaint.hpp"
#include "sd_vulkan_buffers.hpp"
#include "platform.hpp"

#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <memory>
#include <sstream>
#include <string_view>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#else
#include <dlfcn.h>
#endif

namespace spkhost {
namespace {

// The optional model pack uses the opaque stable-diffusion.cpp C API at da1c031.
// https://github.com/leejet/stable-diffusion.cpp/blob/da1c031/include/stable-diffusion.h
// Keep all allocations and frees on the same side of the shared library boundary.
struct Options;
struct Context;
struct Tensor;
struct Result;
struct Progress {
    const char* stage;
    const char* detail;
    const char* unit;
    int64_t completed, total;
    const void* data;
};
struct ProgressOptions {
    bool console;
    struct { const char* mode; int interval; bool denoised, noisy; } preview;
};
struct Lora {
    bool high_noise;
    float multiplier;
    const char* path;
};

class Library {
public:
    explicit Library(const std::filesystem::path& path) {
        std::error_code error;
        const auto absolute = std::filesystem::absolute(path, error);
        if (error || !std::filesystem::is_regular_file(absolute, error)) return;
#ifdef _WIN32
        handle_ = LoadLibraryExW(absolute.c_str(), nullptr,
                                 LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
#else
        handle_ = dlopen(absolute.c_str(), RTLD_NOW | RTLD_LOCAL);
#endif
    }
    ~Library() {
        if (!handle_) return;
#ifdef _WIN32
        FreeLibrary(handle_);
#else
        dlclose(handle_);
#endif
    }
    Library(const Library&) = delete;
    Library& operator=(const Library&) = delete;

    template<class Function>
    bool symbol(Function& function, const char* name) const {
        if (!handle_) return false;
#ifdef _WIN32
        const auto address = GetProcAddress(handle_, name);
#else
        const auto address = dlsym(handle_, name);
#endif
        static_assert(sizeof address == sizeof function);
        std::memcpy(&function, &address, sizeof function);
        return function != nullptr;
    }

private:
#ifdef _WIN32
    HMODULE handle_ = nullptr;
#else
    void* handle_ = nullptr;
#endif
};

struct Api {
    const char* (*sd_commit)();
    const char* (*sd_get_last_error)();
    size_t (*sd_list_devices)(char*, size_t);
    Options* (*sd_ctx_opt_create)();
    Options* (*sd_img_gen_opt_create)();
    void (*sd_opt_free)(Options*);
    int (*sd_opt_set_string)(Options*, const char*, const char*);
    int (*sd_opt_set_int)(Options*, const char*, int64_t);
    int (*sd_opt_set_float)(Options*, const char*, double);
    int (*sd_opt_set_tensor)(Options*, const char*, const Tensor*);
    int (*sd_opt_set_loras)(Options*, const char*, const Lora*, size_t);
    void (*sd_set_log_callback)(void (*)(int, const char*, void*), void*, bool);
    int (*sd_ctx_set_progress_callback)(Context*, void (*)(const Progress*, void*), void*, const ProgressOptions*);
    int (*sd_ctx_create)(const Options*, Context**);
    void (*sd_ctx_free)(Context*);
    Tensor* (*sd_tensor_create)(int32_t, size_t, const int64_t*, const void*, size_t);
    void (*sd_tensor_free)(Tensor*);
    int32_t (*sd_tensor_type)(const Tensor*);
    size_t (*sd_tensor_rank)(const Tensor*);
    int64_t (*sd_tensor_dim)(const Tensor*, size_t);
    size_t (*sd_tensor_byte_size)(const Tensor*);
    const void* (*sd_tensor_data)(const Tensor*);
    int (*sd_generate_image)(Context*, const Options*, Result**);
    void (*sd_result_free)(Result*);
    const Tensor* (*sd_result_get_image)(const Result*, size_t);

    bool bind(const Library& library) {
#define SD_SYMBOL(name) library.symbol(name, #name)
        return SD_SYMBOL(sd_commit) && SD_SYMBOL(sd_get_last_error) && SD_SYMBOL(sd_list_devices) &&
               SD_SYMBOL(sd_ctx_opt_create) && SD_SYMBOL(sd_img_gen_opt_create) && SD_SYMBOL(sd_opt_free) &&
               SD_SYMBOL(sd_opt_set_string) && SD_SYMBOL(sd_opt_set_int) && SD_SYMBOL(sd_opt_set_float) &&
               SD_SYMBOL(sd_opt_set_tensor) && SD_SYMBOL(sd_opt_set_loras) &&
               SD_SYMBOL(sd_set_log_callback) && SD_SYMBOL(sd_ctx_set_progress_callback) &&
               SD_SYMBOL(sd_ctx_create) && SD_SYMBOL(sd_ctx_free) &&
               SD_SYMBOL(sd_tensor_create) && SD_SYMBOL(sd_tensor_free) &&
               SD_SYMBOL(sd_tensor_type) && SD_SYMBOL(sd_tensor_rank) && SD_SYMBOL(sd_tensor_dim) &&
               SD_SYMBOL(sd_tensor_byte_size) && SD_SYMBOL(sd_tensor_data) &&
               SD_SYMBOL(sd_generate_image) && SD_SYMBOL(sd_result_free) && SD_SYMBOL(sd_result_get_image);
#undef SD_SYMBOL
    }
};

void log_to_stderr(int level, const char* message, void*) {
    if (level >= 2 && message) std::fprintf(stderr, "%s", message);
}

using Clock = std::chrono::steady_clock;

struct InferenceProgress {
    SdInpaintProgress report;
    Clock::time_point started;
};

void report_progress(const Progress* event, void* data) {
    if (!event || !event->stage || std::string_view(event->stage) != "sampling" || event->total <= 0)
        return;
    const auto& state = *static_cast<const InferenceProgress*>(data);
    // Record milestones even if the parent has to kill a stalled worker.
    if (event->completed == 0 || event->completed == 1 ||
        event->completed == event->total / 2 || event->completed == event->total) {
        std::fprintf(stderr, "clearroll-host info: smart Vulkan sampling step=%lld/%lld elapsed_ms=%.1f\n",
                     static_cast<long long>(event->completed), static_cast<long long>(event->total),
                     std::chrono::duration<double, std::milli>(Clock::now() - state.started).count());
    }
    const auto fraction = std::clamp(float(event->completed) / float(event->total), 0.0f, 1.0f);
    if (state.report) state.report(0.2f + 0.75f * fraction, "smart_worker: Vulkan sampling");
}

struct VulkanDevice {
    std::string name;
    std::string device_local_gpu;
};

VulkanDevice vulkan_device(const Api& api, const std::filesystem::path& directory) {
#ifdef _WIN32
    const Library ggml(directory / "ggml.dll");
#else
    const Library ggml(directory / "libggml.so");
#endif
    // GGML also uses CPU kernels for operations the Vulkan plugin cannot run.
    void (*load_backends)(const char*) = nullptr;
    if (ggml.symbol(load_backends, "ggml_backend_load_all_from_path"))
        load_backends(path_utf8(directory).c_str());

    const size_t length = api.sd_list_devices(nullptr, 0);
    if (length == 0 || length > 64 * 1024) return {};
    std::string devices(length + 1, '\0');
    api.sd_list_devices(devices.data(), devices.size());
    std::istringstream lines(devices);
    std::string line;
    while (std::getline(lines, line)) {
        if (!line.starts_with("Vulkan")) continue;
        const auto tab = line.find('\t');
        VulkanDevice device{line.substr(0, tab), {}};
        if (tab != std::string::npos) {
            const auto description = std::string_view(line).substr(tab + 1);
            if (configure_inpaint_vram(description)) {
                device.device_local_gpu = description;
                std::fprintf(stderr, "clearroll-host info: smart Vulkan requested device-local buffers\n");
            }
        }
        return device;
    }
    return {};
}

// GGML's backend registry is process-wide. Register the pack once and keep
// its modules mapped across requests. The host restarts the worker on a
// model change so a different pack never inherits these native modules.
struct Runtime {
    explicit Runtime(const std::filesystem::path& dir) : directory(dir),
#ifdef _WIN32
        library(dir / "stable-diffusion.dll") {
#else
        library(dir / "libstable-diffusion.so") {
#endif
        if (!api.bind(library)) return;
        const char* commit = api.sd_commit();
        if (!commit || !std::string_view(commit).starts_with("da1c031")) return;
        api.sd_set_log_callback(log_to_stderr, nullptr, false);
        device = vulkan_device(api, directory);
    }

    std::filesystem::path directory;
    Library library;
    Api api{};
    VulkanDevice device;
};

} // namespace

SdInpaintResult sd_inpaint_vulkan(const SdInpaintRequest& request,
                                SdInpaintProgress progress,
                                std::vector<uint8_t>& output,
                                std::string& error) {
    std::error_code directory_error;
    const auto directory = std::filesystem::absolute(request.model, directory_error).parent_path();
    if (directory_error) return SdInpaintResult::unavailable;
    static std::unique_ptr<Runtime> runtime;
    if (!runtime) runtime = std::make_unique<Runtime>(directory);
    if (runtime->directory != directory || runtime->device.name.empty()) return SdInpaintResult::unavailable;
    const auto& api = runtime->api;
    const auto& device = runtime->device;

    auto failure = [&](const char* action) {
        const char* detail = api.sd_get_last_error();
        error = std::string("Smart removal Vulkan: ") + action;
        if (detail && *detail) error += std::string(": ") + detail;
        return SdInpaintResult::failed;
    };

    std::unique_ptr<Options, decltype(api.sd_opt_free)> setup(api.sd_ctx_opt_create(), api.sd_opt_free);
    std::unique_ptr<Options, decltype(api.sd_opt_free)> options(api.sd_img_gen_opt_create(), api.sd_opt_free);
    if (!setup || !options) return failure("could not allocate inference options");
    const auto set_path = [&](const char* key, const std::filesystem::path& path) {
        return path.empty() || api.sd_opt_set_string(setup.get(), key, path_utf8(path).c_str()) == 0;
    };
    if (api.sd_opt_set_string(setup.get(), "backend", device.name.c_str()) != 0 ||
        !set_path(request.vae.empty() ? "model_path" : "diffusion_model_path", request.model) ||
        !set_path("vae_path", request.vae) || !set_path("clip_l_path", request.clip) ||
        !set_path("t5xxl_path", request.t5))
        return failure("could not configure the model");

    bool direct = false;
    if (prefer_direct_inpaint_conv(device.device_local_gpu, request)) {
        direct = api.sd_opt_set_string(setup.get(), "conv_direct_mode", "on") == 0;
        std::fprintf(stderr, "clearroll-host info: smart Vulkan convolution=%s\n", direct ? "direct" : "auto");
    }

    constexpr int32_t tensor_u8 = 1;
    const auto set_image = [&](const char* key, int64_t channels, std::span<const uint8_t> bytes) {
        const int64_t shape[] = { channels, request.width, request.height };
        std::unique_ptr<Tensor, decltype(api.sd_tensor_free)> tensor(
            api.sd_tensor_create(tensor_u8, 3, shape, bytes.data(), bytes.size()), api.sd_tensor_free);
        return tensor && api.sd_opt_set_tensor(options.get(), key, tensor.get()) == 0;
    };
    if (!set_image("init_image", 3, request.rgb) || !set_image("mask_image", 1, request.mask) ||
        api.sd_opt_set_string(options.get(), "prompt", request.prompt.c_str()) != 0 ||
        api.sd_opt_set_string(options.get(), "negative_prompt", request.negative_prompt.c_str()) != 0 ||
        api.sd_opt_set_int(options.get(), "width", request.width) != 0 ||
        api.sd_opt_set_int(options.get(), "height", request.height) != 0 ||
        api.sd_opt_set_int(options.get(), "seed", request.seed) != 0 ||
        api.sd_opt_set_int(options.get(), "sample.steps", request.steps) != 0 ||
        api.sd_opt_set_float(options.get(), "sample.guidance.txt_cfg", request.cfg) != 0 ||
        api.sd_opt_set_float(options.get(), "strength", 1.0) != 0)
        return failure("could not configure the ROI");
    if (!request.lora.empty()) {
        const std::string path = path_utf8(request.lora);
        const Lora lora{false, 1.0f, path.c_str()};
        if (api.sd_opt_set_loras(options.get(), "loras", &lora, 1) != 0)
            return failure("could not configure the LoRA");
    }

    if (progress) progress(0.15f, "smart_worker: starting Vulkan inference");
    std::fprintf(stderr, "clearroll-host info: smart Vulkan start input=%ux%u steps=%d\n",
                 request.width, request.height, request.steps);
    const auto preparing = Clock::now();
    InferenceProgress trace{progress, preparing};
    Context* raw_context = nullptr;
    const int context_status = api.sd_ctx_create(setup.get(), &raw_context);
    std::unique_ptr<Context, decltype(api.sd_ctx_free)> context(raw_context, api.sd_ctx_free);
    if (context_status || !context) return failure("could not create the context");
    const ProgressOptions progress_options{};
    if (api.sd_ctx_set_progress_callback(context.get(), report_progress, &trace, &progress_options) != 0)
        return failure("could not configure progress");

    Result* raw_result = nullptr;
    const auto ready = Clock::now();
    const int result_status = api.sd_generate_image(context.get(), options.get(), &raw_result);
    std::fprintf(stderr, "clearroll-host info: smart Vulkan input=%ux%u steps=%d prepare_ms=%.1f inference_ms=%.1f status=%d\n",
                 request.width, request.height, int(request.steps),
                 std::chrono::duration<double, std::milli>(ready - preparing).count(),
                 std::chrono::duration<double, std::milli>(Clock::now() - ready).count(), result_status);
    std::unique_ptr<Result, decltype(api.sd_result_free)> result(raw_result, api.sd_result_free);
    if (result_status || !result) return failure("inference failed");
    const auto* image = api.sd_result_get_image(result.get(), 0);
    if (!image || api.sd_tensor_type(image) != tensor_u8 || api.sd_tensor_rank(image) != 3 ||
        api.sd_tensor_dim(image, 0) != 3 || api.sd_tensor_dim(image, 1) != request.width ||
        api.sd_tensor_dim(image, 2) != request.height || api.sd_tensor_byte_size(image) != request.rgb.size())
        return failure("returned an invalid RGB tensor");
    const auto* data = static_cast<const uint8_t*>(api.sd_tensor_data(image));
    if (!data) return failure("returned empty image data");
    output.assign(data, data + request.rgb.size());
    // On Windows GeForce RTX, consecutive full-size SD 1.5 Q8 requests
    // stall mid-sampling even with fresh contexts in the same GGML process.
    // Ask the host to retire this worker only after it has received the pixels.
    return direct ? SdInpaintResult::complete_release_worker : SdInpaintResult::complete;
}

} // namespace spkhost
