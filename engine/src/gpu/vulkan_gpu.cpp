// vulkan_gpu.cpp -- Vulkan compute with explicit host transfers.
//
// Compute planes remain device-local; independent reusable host buffers stage
// uploads and readbacks in bounded chunks. `dispatch` records into one
// command buffer. `flush`, a host readback, a synchronous copy or upload, and
// pool trim submit that buffer and wait on a fence. A buffer named by the
// open buffer stays out of the reuse set until that wait, which is the same
// rule the Metal backend keeps with `pending_`. The default submits every
// dispatch on its own. SPEKTRAFILM_VULKAN_SYNC_DISPATCH=0 opts into batching.
// On an RTX the film graph already flushes at every node, and holding the
// submits made the first 2048 px preview bimodal (about 270 ms or about
// 850 ms) and never faster than the sync path.
// Native texture export is still a later step.
//
// Built everywhere but Apple (Windows and Linux), and on macOS only for parity
// tests (SPEKTRALAB_VULKAN_ON_APPLE, MoltenVK). The Vulkan loader is not
// linked: volk (engine/third_party/volk) opens libvulkan.so.1 / vulkan-1.dll
// at run time, so the binary needs no SDK import library and a machine with
// no Vulkan driver gets an error message rather than a loader failure.
#if !defined(__APPLE__) || defined(SPK_VULKAN_BACKEND)
#include "gpu.hpp"
#include "file_path.hpp"

#include "volk.h"

#define VMA_IMPLEMENTATION
#define VMA_STATIC_VULKAN_FUNCTIONS 0
#define VMA_DYNAMIC_VULKAN_FUNCTIONS 1
#if defined(__GNUC__) || defined(__clang__)
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wunused-parameter"
#pragma GCC diagnostic ignored "-Wunused-variable"
#pragma GCC diagnostic ignored "-Wmissing-field-initializers"
#endif
#include "vk_mem_alloc.h"
#if defined(__GNUC__) || defined(__clang__)
#pragma GCC diagnostic pop
#endif

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <limits>
#include <memory>
#include <mutex>
#include <string>
#include <system_error>
#include <unordered_map>
#include <vector>
#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#else
#include <unistd.h>
#endif

namespace spk::gpu {

struct Buffer {
    VkBuffer handle = VK_NULL_HANDLE;
    VmaAllocation allocation = VK_NULL_HANDLE;
    void* mapped = nullptr;
    size_t bytes = 0;
    size_t requested_bytes = 0; // Current borrower size; bytes is pool capacity.
    VkDeviceSize allocation_bytes = 0;
    uint32_t memory_type = UINT32_MAX;
    VkMemoryPropertyFlags memory_flags = 0;
    int refs = 1;
    bool persistent = false;
    // Named by the open command buffer. refs == 0 is not enough to reuse or
    // free it: the GPU read has not been submitted, or has not finished.
    bool queued = false;
};

// Test-only entry point, defined at the end of this file: forces the latch so
// the fail-fast path can be exercised without provoking a real GPU reset.
bool test_latch_device_lost(Gpu* gpu, std::string& error);

namespace {

constexpr uint32_t kWorkgroup = 256;

std::string vk_error(const char* operation, VkResult result) {
    std::string text = std::string(operation) + " failed (VkResult " + std::to_string(int(result)) + ")";
    if (result == VK_ERROR_DEVICE_LOST)
        text += ": the device was lost (the GPU was reset under this process -- a Windows TDR, "
                "a driver fault, or a frame whose working set this adapter could not sustain). "
                "Vulkan still defines valid calls on a lost device -- destroying objects, "
                "freeing memory -- so this backend keeps those and refuses work instead: no "
                "further allocation, transfer or rendering until the device is recreated or "
                "the app restarts";
    return text;
}

struct KernelSpec { const char* name; uint32_t bindings; uint32_t workgroup; };
constexpr KernelSpec kKernels[] = {
    {"spk_math_probe", 2, 1},
    // The portable error-free product, in its own kernel so that neither probe
    // has to change the other's output layout. local_size_x = 1, as
    // spk_math_probe's is; the count is the dispatch's `n`.
    {"spk_split_probe", 2, 1},
    {"spk_take_rgb", 3, kWorkgroup},
    {"spk_matmul3", 4, kWorkgroup},
    {"spk_stride_sample", 3, kWorkgroup},
    {"spk_affine3", 5, kWorkgroup},
    {"spk_tc_b", 5, kWorkgroup},
    {"spk_lut2d_cubic", 5, kWorkgroup},
    {"spk_sep_fir_acc", 6, kWorkgroup},
    {"spk_sep_fir_h_tiled", 6, kWorkgroup},
    {"spk_sep_fir_v_tiled", 6, kWorkgroup},
    {"spk_iir_df_acc", 7, kWorkgroup},
    {"spk_iir_h_tiled", 7, 128},
    {"spk_lincomb3", 6, kWorkgroup},
    {"spk_log10_guarded", 4, kWorkgroup},
    {"spk_exp10", 3, kWorkgroup},
    {"spk_curves", 6, kWorkgroup},
    {"spk_couplers_correction", 7, kWorkgroup},
    {"spk_couplers_langmuir", 7, kWorkgroup},
    {"spk_couplers_receiver_sub", 5, kWorkgroup},
    {"spk_spectral_epilogue", 7, kWorkgroup},
    {"spk_print_exposure", 4, kWorkgroup},
    {"spk_cam16ucs_compress", 7, kWorkgroup},
    {"spk_cctf_encode_matrix", 4, kWorkgroup},
    {"spk_to_rgba16", 3, kWorkgroup},
    {"spk_view_grade", 5, kWorkgroup},
    {"spk_view_grade_float", 5, kWorkgroup},
    {"spk_view_grade_di", 6, kWorkgroup},
    {"spk_view_geometry", 4, kWorkgroup},
    {"spk_view_pack", 4, kWorkgroup},
    {"spk_view_cam16", 8, kWorkgroup},
    {"spk_grain_layers", 8, kWorkgroup},
    {"spk_grain_layer_one", 8, kWorkgroup},
    {"spk_grain_layer_delta", 9, kWorkgroup},
    {"spk_grain_boolean_disc", 4, kWorkgroup},
    {"spk_grain_simple", 5, kWorkgroup},
    {"spk_print_grain", 4, kWorkgroup},
    {"spk_saunderson", 4, kWorkgroup},
    {"spk_reciprocity", 5, kWorkgroup},
    {"spk_lognormal_field", 3, kWorkgroup},
    {"spk_rng_probe", 4, kWorkgroup},
    {"spk_mul", 4, kWorkgroup},
    {"spk_glare_add", 5, kWorkgroup},
    {"spk_reduce_max", 3, kWorkgroup},
    {"spk_boost", 4, kWorkgroup},
    {"spk_highlight_headroom", 5, kWorkgroup},
    {"spk_bw_correct", 4, kWorkgroup},
    {"spk_edr", 5, kWorkgroup},
    {"spk_cctf_decode", 3, kWorkgroup},
    {"spk_zoom_bilinear_mirror", 3, kWorkgroup},
    {"spk_geometry_resample_df", 4, kWorkgroup},
    {"spk_lut3d_trilinear", 6, kWorkgroup},
    {"spk_di_normalise", 5, kWorkgroup},
    {"spk_di_encode", 4, kWorkgroup},
    {"spk_scene_latitude", 4, kWorkgroup},
    {"spk_overscan_canvas", 4, kWorkgroup},
    {"spk_overscan_add_mask", 4, kWorkgroup},
    {"spk_overscan_film_present", 4, kWorkgroup},
    {"spk_overscan_light", 4, kWorkgroup},
    {"spk_view_pair", 6, kWorkgroup},
    {"spk_view_local_adjust", 4, kWorkgroup},
    // RFC-024's contrast mask (ported from the Metal core).
    {"spk_mask_reduce", 7, kWorkgroup},
    {"spk_mask_epilogue", 8, kWorkgroup},
    // The print's hue, from the negative (ported from the macOS 2.x line).
    {"spk_negative_hue", 8, kWorkgroup},
    // The pair-specific minilab print (ported from the macOS 2.x line).
    {"spk_minilab", 13, kWorkgroup},
    // The taking lens's aberrations (ported from the macOS 2.x line).
    {"spk_lens_tca", 4, kWorkgroup},
    {"spk_lens_loca_share", 4, kWorkgroup},
    {"spk_lens_loca_mix", 5, kWorkgroup},
    {"spk_lens_down2", 3, kWorkgroup},
    {"spk_lens_line", 9, kWorkgroup},
    {"spk_lens_vignette", 4, kWorkgroup},
    {"spk_lens_warp", 6, kWorkgroup},
    // Diffusion Gaussian pyramid (ported from diffusion_psf::fit_pyramid basis).
    {"spk_pyr_down_h", 3, kWorkgroup},
    {"spk_pyr_down_v", 3, kWorkgroup},
    {"spk_pyr_up_acc", 5, kWorkgroup},
    // The Decode curve (ported from the macOS 2.x line).
    {"spk_scene_curve", 5, kWorkgroup},
    // P2-1: fused pointwise kernels.
    {"spk_upsample_expose", 6, kWorkgroup},
    {"spk_log_curves", 8, kWorkgroup},
    {"spk_print_expose_develop", 10, kWorkgroup},
    {"spk_di_fused", 10, kWorkgroup},
    {"spk_xyz_to_rgb_cam16", 8, kWorkgroup},
    {"spk_edr_cctf", 6, kWorkgroup},
    {"spk_cctf_decode_matmul3", 4, kWorkgroup},
    // P2-2: GPU Bayer demosaic + white balance + matrix.
    {"spk_bayer_demosaic", 4, kWorkgroup},
    // Phase 1 Lab Scanner Backend (modeled Noritsu HS-1800 / Frontier SP-3000).
    {"spk_scanner_backend", 6, kWorkgroup},
    // Phase 1B: non-destructive pre-film retouch patch blend.
    {"spk_retouch_blend", 3, kWorkgroup},
};

const KernelSpec* find_kernel(const char* name) {
    if (!name) return nullptr;
    for (const auto& spec : kKernels) if (std::strcmp(spec.name, name) == 0) return &spec;
    return nullptr;
}

struct ComputePipeline {
    VkDescriptorSetLayout descriptors = VK_NULL_HANDLE;
    VkPipelineLayout layout = VK_NULL_HANDLE;
    VkPipeline pipeline = VK_NULL_HANDLE;
};

class VulkanGpu final : public Gpu {
public:
    explicit VulkanGpu(std::string shader_dir) : shader_dir_(std::move(shader_dir)) {
        const char* timing = std::getenv("SPEKTRAFILM_TRANSFER_TIMINGS");
        transfer_timings_ = timing && *timing && std::strcmp(timing, "0") != 0;
        // Batched dispatch is the default: inline constants stream through a
        // persistently mapped arena (`inline_arena_`) and compatible buffers are
        // reused within the open command buffer behind execution/memory
        // barriers, so an entire frame submits in a few command buffers instead
        // of one vkQueueSubmit + vkWaitForFences per kernel.
        // SPEKTRAFILM_VULKAN_SYNC_DISPATCH=1 restores one-submit-per-dispatch
        // for A/B diagnostics.
        const char* sync = std::getenv("SPEKTRAFILM_VULKAN_SYNC_DISPATCH");
        sync_dispatch_ = sync && (std::strcmp(sync, "1") == 0 || std::strcmp(sync, "true") == 0);
        // The batch budget, in dispatched threads. An explicit pixel budget
        // pins it for tests and A/B runs; otherwise it starts below the
        // maximum and is learned from measured submits (adapt_batch_budget).
        if (const char* px = std::getenv("SPEKTRAFILM_VULKAN_BATCH_BUDGET_PX"); px && *px) {
            const unsigned long long pinned = std::strtoull(px, nullptr, 10);
            pixel_budget_ = std::clamp<uint64_t>(pinned, kBatchMinPixelWork, kBatchMaxPixelWork);
            batch_pinned_ = true;
        } else if (const char* start = std::getenv("SPEKTRAFILM_VULKAN_BATCH_START_PX"); start && *start) {
            // An unpinned starting budget: adaptation still applies. Tests use
            // it to exercise the slow-adapter path on a fast card.
            const unsigned long long value = std::strtoull(start, nullptr, 10);
            pixel_budget_ = std::clamp<uint64_t>(value, kBatchMinPixelWork, kBatchMaxPixelWork);
            batch_start_overridden_ = true;
        }
        // Otherwise the starting budget is chosen once the adapter is known:
        // see the tiering after vkGetPhysicalDeviceMemoryProperties.
        if (const char* target = std::getenv("SPEKTRAFILM_VULKAN_SUBMIT_BUDGET_MS"); target && *target) {
            const double value = std::strtod(target, nullptr);
            if (value > 0) submit_target_ms_ = value;
        }
        const char* trace = std::getenv("SPEKTRAFILM_VULKAN_BATCH_TRACE");
        batch_trace_ = trace && *trace && std::strcmp(trace, "0") != 0;
    }

    ~VulkanGpu() override {
        // Drop recorded work without submitting it. The device is going away,
        // and a half-recorded buffer must not be left in the recording state
        // when its pool is destroyed.
        batch_inflight_.clear();
        if (device_) {
            if (batch_recording_ && batch_cb_) vkResetCommandBuffer(batch_cb_, 0);
            vkDeviceWaitIdle(device_);
            save_pipeline_cache();
            if (pipeline_cache_) vkDestroyPipelineCache(device_, pipeline_cache_, nullptr);
            destroy_buffer(&inline_arena_);
            destroy_buffer(&upload_staging_);
            destroy_buffer(&read_staging_);
            for (Buffer* b : buffers_) { destroy_buffer(b); delete b; }
            for (const auto& [name, p] : pipelines_) {
                (void)name;
                if (p.pipeline) vkDestroyPipeline(device_, p.pipeline, nullptr);
                if (p.layout) vkDestroyPipelineLayout(device_, p.layout, nullptr);
                if (p.descriptors) vkDestroyDescriptorSetLayout(device_, p.descriptors, nullptr);
            }
            if (descriptor_pool_) vkDestroyDescriptorPool(device_, descriptor_pool_, nullptr);
            if (batch_fence_) vkDestroyFence(device_, batch_fence_, nullptr);
            if (command_pool_) vkDestroyCommandPool(device_, command_pool_, nullptr);
            if (allocator_) vmaDestroyAllocator(allocator_);
            vkDestroyDevice(device_, nullptr);
        }
        if (instance_) vkDestroyInstance(instance_, nullptr);
    }

    bool initialize(std::string& error) {
        // A diagnostic override can make chunk boundaries cheap to exercise,
        // but cannot turn staging back into an unbounded full-frame allocation.
        if (const char* cap = std::getenv("SPEKTRAFILM_VULKAN_STAGING_BYTES"); cap && *cap) {
            char* end = nullptr;
            const unsigned long long value = std::strtoull(cap, &end, 10);
            if (*cap < '0' || *cap > '9' || end == cap || *end || value < 4 ||
                value > kMaxStagingBytes || value % 4) {
                error = "SPEKTRAFILM_VULKAN_STAGING_BYTES must be a multiple of four between 4 and 67108864";
                return false;
            }
            staging_chunk_bytes_ = size_t(value);
        }
        // volkInitialize is idempotent; it only resolves the loader's entry.
        VkResult loader = volkInitialize();
        if (loader != VK_SUCCESS) {
            error = "no Vulkan loader found (libvulkan.so.1 / vulkan-1.dll); install a GPU driver "
                    "with Vulkan support, or Mesa's lavapipe for a CPU fallback";
            return false;
        }
#if defined(__APPLE__)
        // MoltenVK (macOS parity builds only, SPEKTRALAB_VULKAN_ON_APPLE):
        // it compiles MSL with fast math unless told otherwise, and fast math
        // is what RFC-014 trap 1 forbids -- the Metal engine refuses it too.
        // Set before the instance exists; a caller's explicit value wins.
        setenv("MVK_CONFIG_FAST_MATH_ENABLED", "0", 0);
#endif
        VkApplicationInfo app{};
        app.sType = VK_STRUCTURE_TYPE_APPLICATION_INFO;
        app.pApplicationName = "ClearRoll headless";
        app.apiVersion = VK_API_VERSION_1_0;
        VkInstanceCreateInfo create{};
        create.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO;
        create.pApplicationInfo = &app;
        // A portability driver (MoltenVK) is enumerated only when the instance
        // asks for it. Requested only when the loader offers the extension,
        // so Windows and Linux drivers see the same instance as before.
        std::vector<const char*> instance_extensions;
        {
            uint32_t n_ext = 0;
            if (vkEnumerateInstanceExtensionProperties(nullptr, &n_ext, nullptr) == VK_SUCCESS && n_ext) {
                std::vector<VkExtensionProperties> ext(n_ext);
                if (vkEnumerateInstanceExtensionProperties(nullptr, &n_ext, ext.data()) == VK_SUCCESS)
                    for (const auto& e : ext)
                        if (std::strcmp(e.extensionName, "VK_KHR_portability_enumeration") == 0) {
                            instance_extensions.push_back("VK_KHR_portability_enumeration");
                            create.flags |= 0x00000001;   // VK_INSTANCE_CREATE_ENUMERATE_PORTABILITY_BIT_KHR
                        }
            }
        }
        create.enabledExtensionCount = uint32_t(instance_extensions.size());
        create.ppEnabledExtensionNames = instance_extensions.empty() ? nullptr : instance_extensions.data();
        VkResult result = vkCreateInstance(&create, nullptr, &instance_);
        if (result != VK_SUCCESS) { error = vk_error("vkCreateInstance", result); return false; }
        // Instance-level loading only: every device function then goes through
        // the loader's trampolines, which dispatch on the handle. That keeps
        // two engines (two VkDevices) in one process correct, which
        // volkLoadDevice's process-global table would not.
        volkLoadInstance(instance_);

        uint32_t count = 0;
        result = vkEnumeratePhysicalDevices(instance_, &count, nullptr);
        if (result != VK_SUCCESS || count == 0) {
            error = result == VK_SUCCESS ? "no Vulkan physical device" :
                                           vk_error("vkEnumeratePhysicalDevices", result);
            return false;
        }
        std::vector<VkPhysicalDevice> devices(count);
        result = vkEnumeratePhysicalDevices(instance_, &count, devices.data());
        if (result != VK_SUCCESS) { error = vk_error("vkEnumeratePhysicalDevices", result); return false; }

        // SPEKTRAFILM_VULKAN_DEVICE=<index> pins one physical device (the
        // host's --device flag sets it); otherwise a discrete GPU wins.
        int forced = -1;
        if (const char* pick = std::getenv("SPEKTRAFILM_VULKAN_DEVICE"); pick && *pick) {
            char* end = nullptr;
            const long v = std::strtol(pick, &end, 10);
            if (end == pick || *end || v < 0 || v >= long(devices.size())) {
                error = std::string("SPEKTRAFILM_VULKAN_DEVICE=") + pick + " is not a device index (0.." +
                        std::to_string(devices.size() - 1) + ")";
                return false;
            }
            forced = int(v);
        }
        int best_score = -1;
        for (size_t index = 0; index < devices.size(); ++index) {
            if (forced >= 0 && int(index) != forced) continue;
            VkPhysicalDevice candidate = devices[index];
            uint32_t families_count = 0;
            vkGetPhysicalDeviceQueueFamilyProperties(candidate, &families_count, nullptr);
            std::vector<VkQueueFamilyProperties> families(families_count);
            vkGetPhysicalDeviceQueueFamilyProperties(candidate, &families_count, families.data());
            VkPhysicalDeviceProperties properties{};
            vkGetPhysicalDeviceProperties(candidate, &properties);
            for (uint32_t i = 0; i < families_count; ++i) {
                if (!(families[i].queueFlags & VK_QUEUE_COMPUTE_BIT) || !families[i].queueCount) continue;
                const int score = properties.deviceType == VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU ? 2 : 1;
                if (score > best_score) {
                    best_score = score;
                    physical_ = candidate;
                    queue_family_ = i;
                    properties_ = properties;
                }
                break;
            }
        }
        if (!physical_) { error = "no Vulkan compute queue"; return false; }
        storage_range_limit_ = properties_.limits.maxStorageBufferRange;
        if (properties_.limits.maxComputeWorkGroupInvocations < kWorkgroup ||
            properties_.limits.maxComputeWorkGroupSize[0] < kWorkgroup ||
            properties_.limits.maxPerStageDescriptorStorageBuffers < 8 ||
            properties_.limits.maxDescriptorSetStorageBuffers < 8) {
            error = "Vulkan device limits are below the current shader layout";
            return false;
        }
        vkGetPhysicalDeviceMemoryProperties(physical_, &memory_properties_);
        // Starting batch budget. A discrete adapter that reports at least
        // 6 GiB of device-local heap is a modern GPU and keeps the original
        // 96 M-thread batches from its first submit; everything else -- a
        // 2 GB Quadro, an integrated GPU, lavapipe -- starts small and earns
        // its way up, because one oversized submission is a Windows TDR and
        // the process does not survive to learn from it. VRAM is only a
        // starting guess: measured submits correct it in either direction.
        if (!batch_pinned_ && !batch_start_overridden_) {
            uint64_t heap = 0;
            for (uint32_t i = 0; i < memory_properties_.memoryHeapCount; ++i) {
                const VkMemoryHeap& h = memory_properties_.memoryHeaps[i];
                if (h.flags & VK_MEMORY_HEAP_DEVICE_LOCAL_BIT) heap = std::max<uint64_t>(heap, h.size);
            }
            const bool modern = properties_.deviceType == VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU &&
                                heap >= (uint64_t(6) << 30);
            pixel_budget_ = modern ? kBatchMaxPixelWork : kBatchInitialPixelWork;
        }

        const float priority = 1.0f;
        VkDeviceQueueCreateInfo queue_create{};
        queue_create.sType = VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO;
        queue_create.queueFamilyIndex = queue_family_;
        queue_create.queueCount = 1;
        queue_create.pQueuePriorities = &priority;
        VkDeviceCreateInfo device_create{};
        device_create.sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO;
        device_create.queueCreateInfoCount = 1;
        device_create.pQueueCreateInfos = &queue_create;
        // The Vulkan spec requires a device that exposes
        // VK_KHR_portability_subset (MoltenVK) to have it enabled.
        const char* portability_subset = "VK_KHR_portability_subset";
        {
            uint32_t n_ext = 0;
            if (vkEnumerateDeviceExtensionProperties(physical_, nullptr, &n_ext, nullptr) == VK_SUCCESS && n_ext) {
                std::vector<VkExtensionProperties> ext(n_ext);
                if (vkEnumerateDeviceExtensionProperties(physical_, nullptr, &n_ext, ext.data()) == VK_SUCCESS)
                    for (const auto& e : ext)
                        if (std::strcmp(e.extensionName, portability_subset) == 0) {
                            device_create.enabledExtensionCount = 1;
                            device_create.ppEnabledExtensionNames = &portability_subset;
                        }
            }
        }
        result = vkCreateDevice(physical_, &device_create, nullptr, &device_);
        if (result != VK_SUCCESS) { error = vk_error("vkCreateDevice", result); return false; }
        vkGetDeviceQueue(device_, queue_family_, 0, &queue_);

        VmaVulkanFunctions vma_funcs{};
        vma_funcs.vkGetInstanceProcAddr = vkGetInstanceProcAddr;
        vma_funcs.vkGetDeviceProcAddr = vkGetDeviceProcAddr;
        VmaDeviceMemoryCallbacks memory_callbacks{};
        memory_callbacks.pfnAllocate = note_device_alloc;
        memory_callbacks.pfnFree = note_device_free;
        memory_callbacks.pUserData = this;
        VmaAllocatorCreateInfo vma_create{};
        vma_create.pDeviceMemoryCallbacks = &memory_callbacks;
        vma_create.vulkanApiVersion = VK_API_VERSION_1_0;
        vma_create.physicalDevice = physical_;
        vma_create.device = device_;
        vma_create.instance = instance_;
        vma_create.pVulkanFunctions = &vma_funcs;
        vma_create.preferredLargeHeapBlockSize = 64ull << 20;
        result = vmaCreateAllocator(&vma_create, &allocator_);
        if (result != VK_SUCCESS) { error = vk_error("vmaCreateAllocator", result); return false; }

        if (!init_pipeline_cache(error)) return false;

        VkCommandPoolCreateInfo pool_create{};
        pool_create.sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO;
        pool_create.queueFamilyIndex = queue_family_;
        pool_create.flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT;
        result = vkCreateCommandPool(device_, &pool_create, nullptr, &command_pool_);
        if (result != VK_SUCCESS) { error = vk_error("vkCreateCommandPool", result); return false; }

        VkCommandBufferAllocateInfo commands{};
        commands.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO;
        commands.commandPool = command_pool_;
        commands.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
        commands.commandBufferCount = 1;
        result = vkAllocateCommandBuffers(device_, &commands, &batch_cb_);
        if (result != VK_SUCCESS) { error = vk_error("vkAllocateCommandBuffers", result); return false; }
        VkFenceCreateInfo fence{};
        fence.sType = VK_STRUCTURE_TYPE_FENCE_CREATE_INFO;
        result = vkCreateFence(device_, &fence, nullptr, &batch_fence_);
        if (result != VK_SUCCESS) { error = vk_error("vkCreateFence", result); return false; }
        // One pool for the whole batch, reset after the fence. 16 bindings
        // covers the widest kernel (spk_minilab has 13); 64 sets covers a
        // node that dispatches more than once before flush. Past that the
        // batch is submitted and the pool reset, which is a sync point, not
        // a failed render.
        VkDescriptorPoolSize pool_size{VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, kBatchBindings};
        VkDescriptorPoolCreateInfo descriptors{};
        descriptors.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO;
        descriptors.maxSets = kBatchSets;
        descriptors.poolSizeCount = 1;
        descriptors.pPoolSizes = &pool_size;
        result = vkCreateDescriptorPool(device_, &descriptors, nullptr, &descriptor_pool_);
        if (result != VK_SUCCESS) { error = vk_error("vkCreateDescriptorPool", result); return false; }
        std::fprintf(stderr, "vulkan dispatch: %s\n", sync_dispatch_ ? "sync" : "batched");
        return true;
    }

    std::string device_name() const override { return properties_.deviceName; }
    bool device_lost() const override {
        return device_lost_.load(std::memory_order_acquire);
    }
    void persist_caches() override {
        save_pipeline_cache();
    }
    uint64_t device_heap_capacity_bytes() const override {
        if (properties_.deviceType != VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU) return 0;
        uint64_t capacity = 0;
        for (uint32_t i = 0; i < memory_properties_.memoryHeapCount; ++i) {
            const auto& heap = memory_properties_.memoryHeaps[i];
            if (heap.flags & VK_MEMORY_HEAP_DEVICE_LOCAL_BIT)
                capacity = std::max<uint64_t>(capacity, heap.size);
        }
        return capacity;
    }

    bool check_math_mode(std::string& detail) override {
        if (!math_checked_) {
            math_checked_ = true;
            if (!probe_math_mode(math_detail_)) fused_fma_ = -1;
        }
        detail = math_detail_;
        return fused_fma_ >= 0;
    }

    bool probe_math_mode(std::string& detail) {
        // Normal, bounded inputs: binary64 represents every product exactly.
        // Keep the original lanes and add signs, exponent ranges and exact
        // products. This is a startup diagnostic, not proof for all inputs.
        constexpr size_t n = 256;
        float input[2 * n];
        for (size_t i = 0; i < n; ++i) {
            if (i < 64) {
                input[2 * i] = 0.1f + 0.37f * float(i);
                input[2 * i + 1] = input[2 * i] * 0.5f + 1.0f;
            } else {
                input[2 * i] = std::ldexp((i & 1 ? -1.0f : 1.0f) * (1.0f + float(i) / 1024.0f), int(i % 81) - 40);
                input[2 * i + 1] = std::ldexp((i & 2 ? -1.0f : 1.0f) * (1.0f + float(i * 13) / 4096.0f), int((i * 7) % 81) - 40);
            }
        }
        auto enabled = [](const char* name) {
            const char* value = std::getenv(name);
            return value && std::strcmp(value, "1") == 0;
        };
        const bool strict = enabled("SPEKTRAFILM_VULKAN_STRICT_FMA");
        const bool force_split = enabled("SPEKTRAFILM_VULKAN_FORCE_SPLIT") && !strict;
        std::string error, fallback_reason = "forced split for validation";
        if (!force_split) {
            BufferRef src = upload(input, sizeof input, error);
            BufferRef dst = alloc(n * sizeof(float), error);
            if (!src || !dst || !dispatch("spk_math_probe", {Arg::buf(src), Arg::buf(dst)}, n, error)) {
                detail = "Vulkan math probe failed: " + error;
                return false;
            }
            float got[n];
            if (!read(dst.get(), 0, got, sizeof got, error)) {
                detail = "Vulkan math probe readback failed: " + error;
                return false;
            }
            bool exact = true;
            for (size_t i = 0; i < n; ++i) {
                // Do not use host fmaf: legacy MinGW implementations can give
                // the wrong residual. No tolerance is applied to this gate.
                static_assert(std::numeric_limits<float>::digits == 24);
                static_assert(std::numeric_limits<double>::digits >= 48);
                const float a = input[2 * i], b = input[2 * i + 1];
                const float rounded = a * b;
                const float want = float(double(a) * double(b) - double(rounded));
                if (got[i] == want) continue;
                char values[112];
                std::snprintf(values, sizeof values, " (got %.9g, want %.9g)", double(got[i]), double(want));
                fallback_reason = "fma residual differs at index " + std::to_string(i) + values;
                exact = false;
                break;
            }
            if (exact) {
                fused_fma_ = 1;
                detail = "Vulkan probe passed (precise product + fused fma; full shader parity pending)";
                return true;
            }
            if (strict) {
                detail = fallback_reason + " (SPEKTRAFILM_VULKAN_STRICT_FMA=1)";
                return false;
            }
        }
        // GLSL.std.450 Fma need not give a single-rounded residual. Measure
        // the existing Dekker alternative on this device instead of relaxing
        // the acceptance tolerance or whitelisting a GPU vendor/type.
        BufferRef src = upload(input, sizeof input, error);
        BufferRef dst = alloc(2 * n * sizeof(float), error);
        if (!src || !dst || !dispatch("spk_split_probe", {Arg::buf(src), Arg::buf(dst)}, n, error)) {
            detail = fallback_reason + "; Vulkan split-product probe failed: " + error;
            return false;
        }
        float got[2 * n];
        if (!read(dst.get(), 0, got, sizeof got, error)) {
            detail = "Vulkan split-product probe readback failed: " + error;
            return false;
        }
        for (size_t i = 0; i < n; ++i) {
            const float a = input[2 * i], b = input[2 * i + 1];
            const float rounded = a * b;
            const float residual = float(double(a) * double(b) - double(rounded));
            // Check both words, not just their sum: consumers rely on a
            // rounded high word and its residual, not an arbitrary pair.
            if (got[2 * i] != rounded || got[2 * i + 1] != residual) {
                detail = fallback_reason + "; Vulkan split-product probe is not exact at index " + std::to_string(i);
                return false;
            }
        }
        fused_fma_ = 0;  // commit the choice only after validation succeeds
        detail = "Vulkan probe passed (exact Dekker split product; " + fallback_reason + "; full shader parity pending)";
        if (properties_.deviceType == VK_PHYSICAL_DEVICE_TYPE_CPU) probe_cpu_storage_range(detail);
        return true;
    }

    // lavapipe advertises maxStorageBufferRange = 128 MiB, which refuses any
    // frame above ~11 MP (a 3-channel float plane of 4284 x 2844 is 146 MB),
    // and the CPU device is the fallback for a machine with no GPU at all.
    // llvmpipe addresses an SSBO with 32-bit offsets, so on a CPU device only
    // the range is *measured* rather than trusted: a dispatch over a buffer
    // 16 MiB past the advertised limit must read and write distinct values on
    // both sides of it. Only then is the limit raised to 4 GiB - 4, and the
    // math_mode string says so. Any GPU keeps its advertised limit, and
    // SPEKTRAFILM_VULKAN_STRICT_LIMITS=1 keeps it here too.
    void probe_cpu_storage_range(std::string& detail) {
        if (const char* strict = std::getenv("SPEKTRAFILM_VULKAN_STRICT_LIMITS"); strict && *strict == '1') return;
        const VkDeviceSize advertised = properties_.limits.maxStorageBufferRange;
        if (advertised >= 0xFFFFFFF0ull) return;
        // spk_take_rgb over n RGBA pixels: it reads 16n bytes and writes 12n,
        // both past the advertised range, with one thread per pixel (n stays
        // under the 65535-workgroup dispatch limit).
        const size_t n = size_t(advertised / 12) + (size_t(1) << 20);
        if ((n + 255) / 256 > properties_.limits.maxComputeWorkGroupCount[0]) return;
        std::vector<float> input(n * 4);
        auto pattern = [](size_t i) { return float(uint32_t(i * 2654435761u) >> 8); };
        for (size_t i = 0; i < input.size(); ++i) input[i] = pattern(i);
        std::string error;
        bool ok = false;
        {
            BufferRef in = upload(input.data(), input.size() * 4, error);
            BufferRef out = alloc(n * 12, error);
            const uint32_t meta[2] = {uint32_t(n), 4u};
            if (in && out) {
                storage_range_limit_ = VkDeviceSize(n) * 16;   // this one dispatch only
                const bool ran = dispatch("spk_take_rgb", {Arg::buf(in), Arg::inline_bytes(meta, 2), Arg::buf(out)},
                                          n, error);
                storage_range_limit_ = advertised;
                std::vector<float> got(n * 3);
                if (ran && read(out.get(), 0, got.data(), n * 12, error)) {
                    ok = true;
                    for (size_t i = 0; ok && i < n; ++i)
                        for (size_t c = 0; c < 3; ++c)
                            if (got[3 * i + c] != pattern(4 * i + c)) { ok = false; break; }
                }
            }
        }
        // The probe's buffers would otherwise sit in the pool and be handed,
        // at their full size, to the next small allocation.
        trim_pool(0);
        if (!ok) return;
        storage_range_limit_ = 0xFFFFFFFCull;
        detail += "; storage buffers past the advertised " + std::to_string(advertised >> 20) +
                  " MiB maxStorageBufferRange verified by probe on this CPU device";
    }

    void begin_frame() override {
        std::lock_guard<std::mutex> lock(buffers_mutex_);
        frame_high_water_ = 0;
    }
    void end_frame() override {}

    BufferRef alloc(size_t bytes, std::string& error) override { return allocate(bytes, false, error); }
    BufferRef alloc_zeroed(size_t bytes, std::string& error) override {
        if (bytes % 4) { error = "Vulkan zero-fill size must be 4-byte aligned"; return {}; }
        BufferRef out = alloc(bytes, error);
        if (!out) return {};
        std::lock_guard<std::mutex> lock(dispatch_mutex_);
        if (!device_usable(error)) return {};
        const auto start = diagnostic_start();
        if (!sync_dispatch_) {
            if (!begin_batch(error)) return {};
            barrier_for(batch_cb_, VK_PIPELINE_STAGE_TRANSFER_BIT, VK_ACCESS_TRANSFER_WRITE_BIT);
            vkCmdFillBuffer(batch_cb_, out.get()->handle, 0, VkDeviceSize(bytes), 0);
            note_batch_write(VK_PIPELINE_STAGE_TRANSFER_BIT, VK_ACCESS_TRANSFER_WRITE_BIT);
            mark_queued(out.get());
            transfer_timing("fill", bytes, start);
            return out;
        }
        if (!submit_sync([&](VkCommandBuffer command) {
                device_barrier(command, VK_PIPELINE_STAGE_TRANSFER_BIT, VK_ACCESS_TRANSFER_WRITE_BIT);
                vkCmdFillBuffer(command, out.get()->handle, 0, VkDeviceSize(bytes), 0);
                transfer_written(command);
            }, "Vulkan zero fill", error)) return {};
        transfer_timing("fill", bytes, start);
        return out;
    }
    BufferRef upload(const void* data, size_t bytes, std::string& error) override {
        return upload_bytes(data, bytes, false, error);
    }
    BufferRef upload_f32(const double* data, size_t count, std::string& error) override {
        return upload_narrowed(data, count, false, error);
    }
    BufferRef upload_u32(const uint32_t* data, size_t count, std::string& error) override {
        if (count > std::numeric_limits<size_t>::max() / sizeof(uint32_t)) {
            error = "Vulkan upload count overflows byte size"; return {};
        }
        return upload(data, count * sizeof(uint32_t), error);
    }

    BufferRef alloc_persistent(size_t bytes, std::string& error) override {
        return allocate(bytes, true, error);
    }
    BufferRef upload_persistent(const void* data, size_t bytes, std::string& error) override {
        return upload_bytes(data, bytes, true, error);
    }
    BufferRef upload_persistent_f32(const double* data, size_t count, std::string& error) override {
        return upload_narrowed(data, count, true, error);
    }
    BufferRef upload_persistent_u32(const uint32_t* data, size_t count, std::string& error) override {
        if (count > std::numeric_limits<size_t>::max() / sizeof(uint32_t)) {
            error = "Vulkan upload count overflows byte size"; return {};
        }
        return upload_persistent(data, count * sizeof(uint32_t), error);
    }
    bool try_promote_persistent(Buffer* b, size_t bytes) override {
        // Same order as trim_pool: the open batch is submitted before the
        // reclamation policy changes. Membership is checked before
        // dereferencing a pointer that might belong to another backend.
        std::lock_guard<std::mutex> dispatch_lock(dispatch_mutex_);
        std::string submit_error;
        finish_batch(submit_error);
        std::lock_guard<std::mutex> lock(buffers_mutex_);
        if (!b || std::find(buffers_.begin(), buffers_.end(), b) == buffers_.end()) return false;
        if (b->persistent || b->refs != 1 || b->bytes != bytes || b->requested_bytes != bytes)
            return false;
        // Keep the allocation in buffers_ and keep its one reference. Statistics
        // partition this list by persistent, and release already destroys the
        // last persistent reference. No allocation/reuse audit event occurred.
        b->persistent = true;
        return true;
    }
    // File-backed host pages are a Metal-specific optimisation. This first
    // Vulkan path preserves ownership with ordinary persistent buffers.
    BufferRef alloc_file_backed(size_t bytes, std::string& error) override {
        return alloc_persistent(bytes, error);
    }
    BufferRef upload_file_backed(const void* data, size_t bytes, std::string& error) override {
        return upload_persistent(data, bytes, error);
    }
    BufferRef borrow(void*, size_t, std::string& error) override {
        error = "Vulkan device-buffer input is not implemented; use spk_open with host pixels";
        return {};
    }

    void retain(Buffer* b) override {
        std::lock_guard<std::mutex> lock(buffers_mutex_);
        if (b) ++b->refs;
    }
    void release(Buffer* b) override {
        if (!b) return;
        std::lock_guard<std::mutex> lock(buffers_mutex_);
        if (b->refs <= 0) { ++audit_.over_releases; return; }
        if (--b->refs == 0 && b->persistent) {
            // The open command buffer may still name this allocation. Destroying
            // it here is a use-after-free on the next submit; flush retires it
            // once the fence has signaled.
            if (b->queued) return;
            buffers_.erase(std::remove(buffers_.begin(), buffers_.end(), b), buffers_.end());
            destroy_buffer(b);
            delete b;
        }
    }
    void* contents(Buffer* b) override { return b ? b->mapped : nullptr; }
    size_t size_bytes(Buffer* b) const override { return b ? b->bytes : 0; }

    bool copy(Buffer* dst, size_t dst_offset, Buffer* src, size_t src_offset,
              size_t bytes, std::string& error) override {
        if (!validate_copy(dst, dst_offset, src, src_offset, bytes, error)) return false;
        if (!bytes || (dst == src && dst_offset == src_offset)) return true;
        std::lock_guard<std::mutex> lock(dispatch_mutex_);
        if (!device_usable(error)) return false;
        const auto start = diagnostic_start();
        if (!submit_sync([&](VkCommandBuffer command) {
                device_barrier(command, VK_PIPELINE_STAGE_TRANSFER_BIT,
                               VK_ACCESS_TRANSFER_READ_BIT | VK_ACCESS_TRANSFER_WRITE_BIT);
                VkBufferCopy range{VkDeviceSize(src_offset), VkDeviceSize(dst_offset), VkDeviceSize(bytes)};
                vkCmdCopyBuffer(command, src->handle, dst->handle, 1, &range);
                transfer_written(command);
            }, "Vulkan device copy", error)) return false;
        transfer_timing("copy", bytes, start);
        return true;
    }

    bool read(Buffer* src, size_t src_offset, void* dst, size_t bytes,
              std::string& error) override {
        if (!validate_read(src, src_offset, dst, bytes, error)) return false;
        if (!bytes) return true;
        std::lock_guard<std::mutex> lock(dispatch_mutex_);
        // No staging growth and no transfer on a lost device. The host range
        // the caller passed stays untouched: nothing is copied into it.
        if (!device_usable(error)) return false;
        const auto start = diagnostic_start();
        if (!ensure_staging(read_staging_, std::min(bytes, staging_chunk_bytes_), true, error)) return false;
        for (size_t offset = 0; offset < bytes;) {
            const size_t chunk = std::min(bytes - offset, staging_chunk_bytes_);
            if (!submit_sync([&](VkCommandBuffer command) {
                device_barrier(command, VK_PIPELINE_STAGE_TRANSFER_BIT,
                               VK_ACCESS_TRANSFER_READ_BIT | VK_ACCESS_TRANSFER_WRITE_BIT);
                VkBufferCopy range{VkDeviceSize(src_offset + offset), 0, VkDeviceSize(chunk)};
                vkCmdCopyBuffer(command, src->handle, read_staging_.handle, 1, &range);
                VkBufferMemoryBarrier barrier{};
                barrier.sType = VK_STRUCTURE_TYPE_BUFFER_MEMORY_BARRIER;
                barrier.srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
                barrier.dstAccessMask = VK_ACCESS_HOST_READ_BIT;
                barrier.srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
                barrier.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
                barrier.buffer = read_staging_.handle;
                barrier.offset = 0;
                barrier.size = VK_WHOLE_SIZE;
                vkCmdPipelineBarrier(command, VK_PIPELINE_STAGE_TRANSFER_BIT,
                                     VK_PIPELINE_STAGE_HOST_BIT, 0, 0, nullptr, 1, &barrier, 0, nullptr);
            }, "Vulkan host readback", error) ||
                !mapped_range(read_staging_, chunk, false, error)) return false;
            std::memcpy(static_cast<unsigned char*>(dst) + offset, read_staging_.mapped, chunk);
            offset += chunk;
        }
        transfer_timing("read", bytes, start);
        return true;
    }

    bool dispatch(const char* kernel, const std::vector<Arg>& args,
                  size_t n_threads, std::string& error) override {
        if (n_threads == 0) return true;
        if (!device_usable(error)) return false;
        // Probe kernels must not recurse into the startup gate. A rejected
        // device stays rejected, including low-level callers that dispatch
        // without first calling check_math_mode themselves.
        if (kernel && std::strcmp(kernel, "spk_math_probe") != 0 &&
            std::strcmp(kernel, "spk_split_probe") != 0 && !check_math_mode(error)) return false;
        const KernelSpec* spec = find_kernel(kernel);
        if (!spec) { error = std::string("Vulkan kernel not ported: ") + (kernel ? kernel : "(null)"); return false; }
        if (args.size() != spec->bindings) {
            error = std::string(kernel) + ": wrong argument count";
            return false;
        }
        if (spec->bindings > kMaxBindings) {
            error = std::string(kernel) + ": binding count exceeds static limit";
            return false;
        }
        // One workgroup row while it fits (bit-identical to a plain 1D
        // dispatch); past maxComputeWorkGroupCount[0] -- 65535 on lavapipe and
        // Intel, the spec minimum, i.e. 16.7 M threads, less than a 24 MP
        // frame -- the groups fold into rows, and every kernel recovers the 1D
        // index with spk_global_index(). The surplus threads of the last row
        // fail the same bounds check the last partial workgroup always did.
        const size_t groups = (n_threads + spec->workgroup - 1) / spec->workgroup;
        const size_t max_x = properties_.limits.maxComputeWorkGroupCount[0];
        const size_t groups_x = std::min(groups, max_x);
        const size_t groups_y = (groups + groups_x - 1) / groups_x;
        if (groups_y > properties_.limits.maxComputeWorkGroupCount[1]) {
            error = "Vulkan dispatch exceeds maxComputeWorkGroupCount";
            return false;
        }
        std::lock_guard<std::mutex> lock(dispatch_mutex_);
        // Re-checked once the queue is ours: the check above ran before any
        // wait, and the loss may have been recorded by whoever held this lock.
        if (!device_usable(error)) return false;
        // A pipeline that has not been built yet is compiled here, on the CPU.
        // Doing that while a command buffer is still recording stalled the
        // first preview (the batched runs that landed near 850 ms). Submit
        // what is already recorded, then compile.
        if (batch_recording_ && pipelines_.find(spec->name) == pipelines_.end()) {
            if (!finish_batch(error)) return false;
        }
        ComputePipeline* pipeline = get_pipeline(*spec, error);
        if (!pipeline) return false;

        // Validate arguments and compute total inline-arena bytes needed before
        // touching the active batch state.
        const size_t ssbo_align = std::max<size_t>(
            size_t(properties_.limits.minStorageBufferOffsetAlignment), 4u);
        auto align_inline = [ssbo_align](size_t v) {
            return (v + ssbo_align - 1u) & ~(ssbo_align - 1u);
        };
        size_t total_inline = 0;
        for (size_t i = 0; i < args.size(); ++i) {
            Buffer* b = args[i].buffer;
            if (b) {
                if (b->bytes > storage_range_limit_) {
                    error = std::string(kernel) + ": buffer exceeds maxStorageBufferRange";
                    return false;
                }
            } else if (args[i].bytes && args[i].size) {
                total_inline += align_inline(args[i].size);
            } else {
                error = std::string(kernel) + ": empty argument " + std::to_string(i);
                return false;
            }
        }
        if (total_inline > 0) {
            if (!ensure_inline_arena(std::max(kInlineArenaBytes, total_inline), error)) return false;
            if (inline_bump_ > 0 && align_inline(inline_bump_) + total_inline > inline_arena_.bytes) {
                if (!finish_batch(error)) return false;
            }
        }

        if (!begin_batch(error)) return false;
        VkDescriptorSet set = VK_NULL_HANDLE;
        if (!allocate_set(*pipeline, spec->bindings, set, error)) return false;
        // allocate_set submits and restarts the batch when the pool is full.
        // Call it BEFORE writing inline constants so any flush resets
        // inline_bump_ cleanly ahead of writing this dispatch's slice.
        if (!batch_recording_ && !begin_batch(error)) return false;

        VkDescriptorBufferInfo infos[kMaxBindings]{};
        VkWriteDescriptorSet writes[kMaxBindings]{};
        Buffer* bound[kMaxBindings]{};
        size_t n_bound = 0;
        for (uint32_t i = 0; i < uint32_t(args.size()); ++i) {
            if (Buffer* b = args[i].buffer) {
                infos[i] = {b->handle, 0, VkDeviceSize(b->bytes)};
                bound[n_bound++] = b;
            } else {
                const size_t offset = align_inline(inline_bump_);
                std::memcpy(static_cast<unsigned char*>(inline_arena_.mapped) + offset,
                            args[i].bytes, args[i].size);
                inline_bump_ = offset + args[i].size;
                infos[i] = {inline_arena_.handle, VkDeviceSize(offset), VkDeviceSize(args[i].size)};
            }
            writes[i].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
            writes[i].dstSet = set;
            writes[i].dstBinding = i;
            writes[i].descriptorCount = 1;
            writes[i].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
            writes[i].pBufferInfo = &infos[i];
        }
        vkUpdateDescriptorSets(device_, uint32_t(args.size()), writes, 0, nullptr);
        barrier_for(batch_cb_, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                    VK_ACCESS_SHADER_READ_BIT | VK_ACCESS_SHADER_WRITE_BIT);
        vkCmdBindPipeline(batch_cb_, VK_PIPELINE_BIND_POINT_COMPUTE, pipeline->pipeline);
        vkCmdBindDescriptorSets(batch_cb_, VK_PIPELINE_BIND_POINT_COMPUTE, pipeline->layout,
                                0, 1, &set, 0, nullptr);
        vkCmdDispatch(batch_cb_, uint32_t(groups_x), uint32_t(groups_y), 1);
        note_batch_write(VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_ACCESS_SHADER_WRITE_BIT);
        ++batch_dispatches_;
        batch_pixel_work_ += n_threads;
        for (size_t i = 0; i < n_bound; ++i) mark_queued(bound[i]);
        // Submit immediately when diagnostic sync mode is requested; otherwise
        // keep recording until a readback, flush, or batch safety limit.
        if (sync_dispatch_) return finish_batch(error);
        // Below the default the budget was learned from a slow submit, so a
        // long node must not ride to its boundary: cut here instead. At the
        // default this is false and today's batching is exactly preserved.
        if (pixel_budget_ < kBatchMaxPixelWork && batch_pixel_work_ >= pixel_budget_)
            return finish_batch(error);
        return true;
    }

    bool node_barrier(std::string& error) override {
        std::lock_guard<std::mutex> lock(dispatch_mutex_);
        if (sync_dispatch_ || batch_dispatches_ >= kBatchMaxDispatches ||
            batch_pixel_work_ >= pixel_budget_) {
            return finish_batch(error);
        }
        return device_usable(error);
    }

    // Submit anything dispatch has recorded. A lost device keeps failing here,
    // so a caller that only flushes does not believe the frame landed.
    bool flush(std::string& error) override {
        std::lock_guard<std::mutex> lock(dispatch_mutex_);
        return finish_batch(error);
    }
    void* texture(Buffer* buffer, uint32_t width, uint32_t height,
                  uint32_t row_stride_px, std::string& error) override {
        if (!buffer || width == 0 || height == 0 || row_stride_px < width ||
            size_t(row_stride_px) * height * 4u * sizeof(uint16_t) != buffer->bytes) {
            error = "invalid Vulkan result buffer";
            return nullptr;
        }
        // A headless result is a separate CPU-owned RGBA16 copy. It remains
        // valid after the engine and VkDevice are destroyed, just as a Metal
        // texture keeps its own result alive after the render's buffers go.
        void* pixels = std::malloc(buffer->bytes);
        if (!pixels) { error = "cannot allocate Vulkan result pixels"; return nullptr; }
        if (!read(buffer, 0, pixels, buffer->bytes, error)) {
            std::free(pixels);
            return nullptr;
        }
        return pixels;
    }
    void release_texture(void* pixels) override { std::free(pixels); }
    uint32_t texture_row_alignment_px() const override { return 1; }
    uint32_t max_texture_dimension_2d() const override {
        return properties_.limits.maxImageDimension2D;
    }

    uint64_t begin_memory_observation() override {
        std::lock_guard<std::mutex> lock(buffers_mutex_);
        const uint64_t token = ++observation_serial_;
        observations_.emplace(token, MemoryObservation{});
        update_high_water();
        return token;
    }
    MemoryObservation end_memory_observation(uint64_t token) override {
        std::lock_guard<std::mutex> lock(buffers_mutex_);
        const auto it = observations_.find(token);
        if (it == observations_.end()) return {};
        const auto result = it->second;
        observations_.erase(it);
        return result;
    }
    PoolStats pool_stats() const override {
        std::lock_guard<std::mutex> lock(buffers_mutex_);
        PoolStats out;
        out.audit = audit_;
        out.frame_high_water_bytes = frame_high_water_;
        out.device_heap_peak_bytes = device_heap_peak_.load(std::memory_order_relaxed);
        for (const Buffer* b : buffers_) {
            if (b->persistent) {
                out.persistent_bytes += b->bytes;
                ++out.persistent_buffers;
            } else {
                out.total_bytes += b->bytes;
                ++out.buffers;
                if (b->refs) { out.live_bytes += b->bytes; ++out.live_buffers; }
                else if (b->queued) { out.pending_bytes += b->bytes; ++out.pending_buffers; }
                else { out.free_bytes += b->bytes; ++out.free_buffers; }
            }
        }
        return out;
    }
    size_t trim_pool(size_t keep_bytes) override {
        // Match transfer/dispatch lock order. Submit the open batch first so a
        // buffer named by it is not freed, and so staging is idle.
        std::lock_guard<std::mutex> dispatch_lock(dispatch_mutex_);
        std::string submit_error;
        finish_batch(submit_error);
        std::lock_guard<std::mutex> lock(buffers_mutex_);
        size_t total = 0, freed = 0;
        for (const Buffer* b : buffers_) if (!b->persistent) total += b->bytes;
        std::vector<Buffer*> free;
        for (Buffer* b : buffers_) if (!b->persistent && b->refs == 0 && !b->queued) free.push_back(b);
        std::sort(free.begin(), free.end(), [](Buffer* a, Buffer* b) { return a->bytes > b->bytes; });
        for (Buffer* b : free) {
            if (total <= keep_bytes) break;
            total -= b->bytes;
            freed += b->bytes;
            buffers_.erase(std::remove(buffers_.begin(), buffers_.end(), b), buffers_.end());
            destroy_buffer(b);
            delete b;
        }
        if (keep_bytes == 0) {
            const VkDeviceSize staging_freed = upload_staging_.allocation_bytes +
                                               read_staging_.allocation_bytes +
                                               inline_arena_.allocation_bytes;
            destroy_buffer(&inline_arena_);
            destroy_buffer(&upload_staging_);
            destroy_buffer(&read_staging_);
            if (transfer_timings_ && staging_freed)
                std::fprintf(stderr, "{\"vulkan_staging_trim\":true,\"freed_bytes\":%llu,"
                    "\"upload_staging_bytes\":0,\"read_staging_bytes\":0}\n",
                    static_cast<unsigned long long>(staging_freed));
        }
        return freed;
    }
    size_t trim_pool_incompatible(size_t bytes, size_t min_bytes) override {
        if (bytes <= min_bytes) return 0;
        // Match trim_pool's lock order. The open batch is submitted first;
        // a buffer it still names is not a candidate. Staging and persistent
        // storage stay put.
        std::lock_guard<std::mutex> dispatch_lock(dispatch_mutex_);
        std::string submit_error;
        finish_batch(submit_error);
        std::lock_guard<std::mutex> lock(buffers_mutex_);
        size_t freed = 0;
        for (auto it = buffers_.begin(); it != buffers_.end();) {
            Buffer* b = *it;
            if (!b->persistent && b->refs == 0 && !b->queued && b->bytes >= min_bytes && b->bytes < bytes) {
                freed += b->bytes;
                destroy_buffer(b);
                delete b;
                it = buffers_.erase(it);
            } else ++it;
        }
        return freed;
    }
    bool take_critical_pressure() override { return false; }

private:
    friend bool ::spk::gpu::test_latch_device_lost(Gpu* gpu, std::string& error);

    using Clock = std::chrono::steady_clock;
    static constexpr size_t kMaxStagingBytes = size_t(64) * 1024 * 1024;

    Clock::time_point diagnostic_start() const {
        return transfer_timings_ ? Clock::now() : Clock::time_point{};
    }

    void transfer_timing(const char* operation, size_t bytes, Clock::time_point start) const {
        if (!transfer_timings_) return;
        const double ms = std::chrono::duration<double, std::milli>(Clock::now() - start).count();
        // Staging is owned by this backend, outside the existing compute-pool
        // ledger. Record its actual allocations separately rather than making
        // that public ledger silently double-count host and device storage.
        std::fprintf(stderr,
            "{\"vulkan_transfer\":\"%s\",\"bytes\":%zu,\"elapsed_ms\":%.6f,"
            "\"upload_staging_bytes\":%llu,\"read_staging_bytes\":%llu}\n",
            operation, bytes, ms,
            static_cast<unsigned long long>(upload_staging_.allocation_bytes),
            static_cast<unsigned long long>(read_staging_.allocation_bytes));
    }

    // A lost device ends rendering for this backend. Vulkan still defines
    // valid calls on it -- destroying objects, freeing memory -- and those
    // keep working so a session can be torn down. What is refused is work:
    // every allocation, transfer, dispatch and flush fails fast with the one
    // latched diagnosis instead of handing an invalid device to the driver
    // node after node. The check is repeated under the queue lock, so a
    // request that waited observes a loss recorded while it waited.
    bool device_usable(std::string& error) const {
        if (!device_lost_.load(std::memory_order_acquire)) return true;
        std::lock_guard<std::mutex> lock(device_lost_mutex_);
        error = device_lost_error_;
        return false;
    }

    void latch_device_lost(VkResult result, const char* operation) {
        if (result != VK_ERROR_DEVICE_LOST) return;
        std::lock_guard<std::mutex> lock(device_lost_mutex_);
        if (!device_lost_.exchange(true, std::memory_order_acq_rel)) {
            device_lost_error_ = vk_error(operation, result);
            std::fprintf(stderr, "clearroll-host error: %s\n", device_lost_error_.c_str());
            std::fflush(stderr);
        }
    }

    // Caller holds dispatch_mutex_. Opens the reused command buffer on the
    // first recorded command and leaves it open until finish_batch.
    bool begin_batch(std::string& error) {
        if (batch_recording_) return device_usable(error);
        if (!device_usable(error)) return false;
        VkCommandBufferBeginInfo begin{};
        begin.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO;
        begin.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
        const VkResult result = vkBeginCommandBuffer(batch_cb_, &begin);
        if (result != VK_SUCCESS) {
            latch_device_lost(result, "vkBeginCommandBuffer");
            error = vk_error("vkBeginCommandBuffer", result);
            return false;
        }
        batch_recording_ = true;
        batch_has_work_ = false;
        batch_src_stage_ = VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT;
        batch_src_access_ = 0;
        batch_dispatches_ = 0;
        // Always timed: the submit measurement is what the budget learns
        // from, and two clock reads per submit are noise beside a fence wait.
        batch_started_ = Clock::now();
        return true;
    }

    // Orders this command after whatever the open buffer has already recorded.
    // The first command in a fresh buffer needs nothing: the previous submit
    // was waited on before begin.
    void barrier_for(VkCommandBuffer command, VkPipelineStageFlags dst_stage, VkAccessFlags dst_access) {
        if (!batch_has_work_) return;
        VkMemoryBarrier barrier{};
        barrier.sType = VK_STRUCTURE_TYPE_MEMORY_BARRIER;
        barrier.srcAccessMask = batch_src_access_;
        barrier.dstAccessMask = dst_access;
        vkCmdPipelineBarrier(command, batch_src_stage_, dst_stage, 0, 1, &barrier, 0, nullptr, 0, nullptr);
    }

    void note_batch_write(VkPipelineStageFlags stage, VkAccessFlags access) {
        batch_has_work_ = true;
        batch_src_stage_ = stage;
        batch_src_access_ = access;
    }

    void mark_queued(Buffer* b) {
        if (!b) return;
        std::lock_guard<std::mutex> lock(buffers_mutex_);
        b->queued = true;
    }

    // Submits the open buffer and waits on its fence. After this returns,
    // queued buffers may be reused and the descriptor pool has been reset.
    // Caller holds dispatch_mutex_ and must not hold buffers_mutex_.
    bool finish_batch(std::string& error) {
        if (!batch_recording_) return device_usable(error);
        auto abandon = [&]() {
            vkResetCommandBuffer(batch_cb_, 0);
            batch_recording_ = false;
            batch_has_work_ = false;
            upload_bump_ = 0;
            inline_bump_ = 0;
            batch_sets_ = 0;
            batch_bindings_ = 0;
            batch_dispatches_ = 0;
            batch_pixel_work_ = 0;
        };
        if (!device_usable(error)) {
            abandon();
            return false;
        }
        if (!batch_has_work_) {
            const VkResult ended = vkEndCommandBuffer(batch_cb_);
            abandon();
            if (ended != VK_SUCCESS) {
                error = vk_error("vkEndCommandBuffer", ended);
                return false;
            }
            return true;
        }
        if (upload_bump_ > 0 && !mapped_range(upload_staging_, upload_bump_, true, error)) {
            abandon();
            return false;
        }
        if (inline_bump_ > 0 && !(inline_arena_.memory_flags & VK_MEMORY_PROPERTY_HOST_COHERENT_BIT)) {
            const VkResult flush_inline =
                vmaFlushAllocation(allocator_, inline_arena_.allocation, 0, VK_WHOLE_SIZE);
            if (flush_inline != VK_SUCCESS) {
                error = vk_error("vmaFlushAllocation", flush_inline);
                abandon();
                return false;
            }
        }
        const uint32_t dispatches = batch_dispatches_;
        const auto started = batch_started_;
        VkResult result = vkEndCommandBuffer(batch_cb_);
        if (result == VK_SUCCESS) {
            VkSubmitInfo submit{};
            submit.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO;
            submit.commandBufferCount = 1;
            submit.pCommandBuffers = &batch_cb_;
            result = vkQueueSubmit(queue_, 1, &submit, batch_fence_);
            if (result == VK_SUCCESS)
                result = vkWaitForFences(device_, 1, &batch_fence_, VK_TRUE, UINT64_MAX);
            if (result == VK_SUCCESS) result = vkResetFences(device_, 1, &batch_fence_);
        }
        abandon();
        if (descriptor_pool_) vkResetDescriptorPool(device_, descriptor_pool_, 0);
        if (result != VK_SUCCESS) {
            latch_device_lost(result, "Vulkan batch submit");
            error = vk_error("Vulkan batch submit", result);
            // Keep `queued` set so a failed wait cannot hand the buffer to the
            // next alloc. Dropping the inflight refs is still safe: release
            // refuses to destroy a queued persistent allocation.
            batch_inflight_.clear();
            return false;
        }
        {
            std::lock_guard<std::mutex> lock(buffers_mutex_);
            std::vector<Buffer*> retire;
            for (Buffer* b : buffers_) {
                if (!b->queued) continue;
                b->queued = false;
                if (b->persistent && b->refs == 0) retire.push_back(b);
            }
            for (Buffer* b : retire) {
                buffers_.erase(std::remove(buffers_.begin(), buffers_.end(), b), buffers_.end());
                destroy_buffer(b);
                delete b;
            }
        }
        batch_inflight_.clear();
        // What this adapter can finish inside the TDR window, learned from
        // the submit that just completed rather than from its device name.
        const double submit_ms =
            std::chrono::duration<double, std::milli>(Clock::now() - started).count();
        adapt_batch_budget(submit_ms, dispatches);
        if (transfer_timings_ && started != Clock::time_point{}) {
            std::fprintf(stderr,
                         "{\"vulkan_batch\":\"submit\",\"dispatches\":%u,\"elapsed_ms\":%.3f}\n",
                         dispatches, submit_ms);
        }
        return true;
    }

    // Halves the budget when one submit runs past the target and doubles it
    // back while submits come back quickly. A pinned budget (tests, A/B) never
    // adapts. A single-dispatch batch is left alone: it cannot be split, so
    // shrinking on it would only slow every later batch for nothing.
    void adapt_batch_budget(double submit_ms, uint32_t dispatches) {
        if (batch_pinned_ || dispatches < 2) return;
        uint64_t next = pixel_budget_;
        if (submit_ms > submit_target_ms_) {
            next = std::max(kBatchMinPixelWork, pixel_budget_ / 2);
        } else if (submit_ms < submit_target_ms_ * 0.25) {
            next = std::min(kBatchMaxPixelWork, pixel_budget_ * 2);
        }
        if (next == pixel_budget_) return;
        const bool shrinking = next < pixel_budget_;
        pixel_budget_ = next;
        if (batch_trace_ || transfer_timings_) {
            std::fprintf(stderr,
                         "{\"vulkan_batch\":\"budget\",\"pixels\":%llu,\"submit_ms\":%.3f,"
                         "\"dispatches\":%u}\n",
                         static_cast<unsigned long long>(pixel_budget_), submit_ms, dispatches);
            std::fflush(stderr);
        } else if (shrinking) {
            const auto now = Clock::now();
            if (last_tdr_warn_ == Clock::time_point{} ||
                std::chrono::duration_cast<std::chrono::seconds>(now - last_tdr_warn_).count() >= 10) {
                last_tdr_warn_ = now;
                std::fprintf(stderr,
                             "clearroll-host warn: vulkan batch budget reduced to %llu px after %.1f ms submit (%u dispatches)\n",
                             static_cast<unsigned long long>(pixel_budget_), submit_ms, dispatches);
                std::fflush(stderr);
            }
        }
    }

    bool allocate_set(ComputePipeline& pipeline, uint32_t bindings, VkDescriptorSet& set, std::string& error) {
        auto allocate_once = [&]() -> VkResult {
            VkDescriptorSetAllocateInfo info{};
            info.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO;
            info.descriptorPool = descriptor_pool_;
            info.descriptorSetCount = 1;
            info.pSetLayouts = &pipeline.descriptors;
            return vkAllocateDescriptorSets(device_, &info, &set);
        };
        if (batch_sets_ >= kBatchSets || batch_bindings_ + bindings > kBatchBindings) {
            if (!finish_batch(error) || !begin_batch(error)) return false;
        }
        VkResult result = allocate_once();
        if (result == VK_ERROR_OUT_OF_POOL_MEMORY || result == VK_ERROR_FRAGMENTED_POOL) {
            if (!finish_batch(error) || !begin_batch(error)) return false;
            result = allocate_once();
        }
        if (result != VK_SUCCESS) {
            latch_device_lost(result, "vkAllocateDescriptorSets");
            error = vk_error("vkAllocateDescriptorSets", result);
            return false;
        }
        ++batch_sets_;
        batch_bindings_ += bindings;
        return true;
    }

    // Appends one command the caller needs completed before return: a copy,
    // a fill, or one readback chunk. An open compute batch is part of the
    // same submit, so the transfer sees those writes, and the fence wait
    // replaces vkQueueWaitIdle.
    template <typename Record>
    bool submit_sync(Record&& record, const char* operation, std::string& error) {
        if (!begin_batch(error)) return false;
        record(batch_cb_);
        batch_has_work_ = true;
        if (!finish_batch(error)) {
            if (!error.empty()) error = std::string(operation) + ": " + error;
            return false;
        }
        return true;
    }

    static void device_barrier(VkCommandBuffer command, VkPipelineStageFlags destination_stage,
                               VkAccessFlags destination_access) {
        VkMemoryBarrier barrier{};
        barrier.sType = VK_STRUCTURE_TYPE_MEMORY_BARRIER;
        barrier.srcAccessMask = VK_ACCESS_MEMORY_READ_BIT | VK_ACCESS_MEMORY_WRITE_BIT;
        barrier.dstAccessMask = destination_access;
        vkCmdPipelineBarrier(command, VK_PIPELINE_STAGE_ALL_COMMANDS_BIT, destination_stage,
                             0, 1, &barrier, 0, nullptr, 0, nullptr);
    }

    static void transfer_written(VkCommandBuffer command) {
        VkMemoryBarrier barrier{};
        barrier.sType = VK_STRUCTURE_TYPE_MEMORY_BARRIER;
        barrier.srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
        barrier.dstAccessMask = VK_ACCESS_MEMORY_READ_BIT | VK_ACCESS_MEMORY_WRITE_BIT;
        vkCmdPipelineBarrier(command, VK_PIPELINE_STAGE_TRANSFER_BIT,
                             VK_PIPELINE_STAGE_ALL_COMMANDS_BIT, 0, 1, &barrier, 0, nullptr, 0, nullptr);
    }

    bool ensure_inline_arena(size_t bytes, std::string& error) {
        if (inline_arena_.handle && inline_arena_.bytes >= bytes) return true;
        if (inline_bump_ > 0 && !finish_batch(error)) return false;
        destroy_buffer(&inline_arena_);
        Buffer arena;
        arena.bytes = bytes;
        VkBufferCreateInfo create{};
        create.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO;
        create.size = VkDeviceSize(arena.bytes);
        create.usage = VK_BUFFER_USAGE_STORAGE_BUFFER_BIT;
        create.sharingMode = VK_SHARING_MODE_EXCLUSIVE;
        VmaAllocationCreateInfo vma_alloc{};
        vma_alloc.usage = VMA_MEMORY_USAGE_AUTO_PREFER_DEVICE;
        vma_alloc.flags = VMA_ALLOCATION_CREATE_MAPPED_BIT |
                          VMA_ALLOCATION_CREATE_HOST_ACCESS_SEQUENTIAL_WRITE_BIT;
        vma_alloc.requiredFlags = VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT;
        vma_alloc.preferredFlags = VK_MEMORY_PROPERTY_HOST_COHERENT_BIT |
                                   VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT;
        VmaAllocationInfo info{};
        const VkResult result = vmaCreateBuffer(allocator_, &create, &vma_alloc,
                                                &arena.handle, &arena.allocation, &info);
        if (result != VK_SUCCESS) {
            latch_device_lost(result, "Vulkan inline arena");
            error = vk_error("Vulkan inline arena", result);
            return false;
        }
        arena.allocation_bytes = size_t(info.size);
        arena.mapped = info.pMappedData;
        if (!arena.mapped) {
            destroy_buffer(&arena);
            error = "Vulkan inline arena is not persistently mapped";
            return false;
        }
        vmaGetAllocationMemoryProperties(allocator_, arena.allocation, &arena.memory_flags);
        inline_arena_ = arena;
        return true;
    }

    bool ensure_staging(Buffer& staging, size_t bytes, bool readback, std::string& error) {
        if (staging.handle && staging.bytes >= bytes) return true;
        // Recorded uploads name upload_staging_ until the fence. Submit them
        // before replacing the allocation they copy from.
        if (&staging == &upload_staging_ && upload_bump_ > 0) {
            if (!finish_batch(error)) return false;
        }
        // Free the previous block before growing, so growth does not
        // temporarily double staging.
        destroy_buffer(&staging);
        Buffer replacement;
        replacement.bytes = bytes;
        if (!create_buffer(replacement, error, true, readback)) return false;
        staging = replacement;
        return true;
    }

    bool mapped_range(const Buffer& staging, size_t bytes, bool flush, std::string& error) {
        if (staging.memory_flags & VK_MEMORY_PROPERTY_HOST_COHERENT_BIT) return true;
        const VkResult result = flush
            ? vmaFlushAllocation(allocator_, staging.allocation, 0, VkDeviceSize(bytes))
            : vmaInvalidateAllocation(allocator_, staging.allocation, 0, VkDeviceSize(bytes));
        if (result != VK_SUCCESS) {
            error = vk_error(flush ? "vmaFlushAllocation" : "vmaInvalidateAllocation", result);
            return false;
        }
        return true;
    }

    BufferRef upload_bytes(const void* data, size_t bytes, bool persistent, std::string& error) {
        if (!data) { error = "Vulkan upload data is null"; return {}; }
        return upload_data(data, nullptr, bytes, persistent, error);
    }

    BufferRef upload_narrowed(const double* data, size_t count, bool persistent, std::string& error) {
        if (!data) { error = "Vulkan f32 upload data is null"; return {}; }
        if (count > std::numeric_limits<size_t>::max() / sizeof(float)) {
            error = "Vulkan upload count overflows byte size"; return {};
        }
        return upload_data(nullptr, data, count * sizeof(float), persistent, error);
    }

    // Caller holds dispatch_mutex_. A payload that fits in the bump arena is
    // recorded and left unsubmitted so the next dispatch shares the submit.
    // The public upload path finishes the batch itself; dispatch's inline
    // constants do not. Anything larger is copied in completed chunks because
    // the staging allocation is reused.
    BufferRef record_upload_locked(const void* raw, const double* narrow, size_t bytes, bool persistent,
                                   std::string& error, bool count_requested = true) {
        BufferRef out = allocate(bytes, persistent, error, count_requested, /*holds_dispatch_lock=*/true);
        if (!out || !device_usable(error)) return {};
        constexpr size_t bump_bytes = size_t(1) << 20;
        if (bytes > bump_bytes || bytes > staging_chunk_bytes_) {
            if (!finish_batch(error)) return {};
            if (!ensure_staging(upload_staging_, std::min(bytes, staging_chunk_bytes_), false, error)) return {};
            for (size_t offset = 0; offset < bytes;) {
                const size_t chunk = std::min(bytes - offset, staging_chunk_bytes_);
                if (narrow) {
                    float* dst = static_cast<float*>(upload_staging_.mapped);
                    for (size_t i = 0; i < chunk / sizeof(float); ++i)
                        dst[i] = float(narrow[offset / sizeof(float) + i]);
                } else {
                    std::memcpy(upload_staging_.mapped, static_cast<const unsigned char*>(raw) + offset, chunk);
                }
                if (!mapped_range(upload_staging_, chunk, true, error)) return {};
                if (!submit_sync([&](VkCommandBuffer command) {
                        device_barrier(command, VK_PIPELINE_STAGE_TRANSFER_BIT, VK_ACCESS_TRANSFER_WRITE_BIT);
                        VkBufferMemoryBarrier host{};
                        host.sType = VK_STRUCTURE_TYPE_BUFFER_MEMORY_BARRIER;
                        host.srcAccessMask = VK_ACCESS_HOST_WRITE_BIT;
                        host.dstAccessMask = VK_ACCESS_TRANSFER_READ_BIT;
                        host.srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
                        host.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
                        host.buffer = upload_staging_.handle;
                        host.offset = 0;
                        host.size = VK_WHOLE_SIZE;
                        vkCmdPipelineBarrier(command, VK_PIPELINE_STAGE_HOST_BIT, VK_PIPELINE_STAGE_TRANSFER_BIT,
                                             0, 0, nullptr, 1, &host, 0, nullptr);
                        VkBufferCopy range{0, VkDeviceSize(offset), VkDeviceSize(chunk)};
                        vkCmdCopyBuffer(command, upload_staging_.handle, out.get()->handle, 1, &range);
                        transfer_written(command);
                    }, "Vulkan upload", error)) return {};
                offset += chunk;
            }
            return out;
        }
        const size_t atom = std::max<size_t>(size_t(properties_.limits.nonCoherentAtomSize), 4);
        auto align_up = [atom](size_t value) { return (value + atom - 1) & ~(atom - 1); };
        if (upload_bump_ > 0 && align_up(upload_bump_) + bytes > upload_staging_.bytes) {
            if (!finish_batch(error)) return {};
        }
        const size_t want = std::max(bytes, std::min(staging_chunk_bytes_, bump_bytes));
        if (!ensure_staging(upload_staging_, want, false, error)) return {};
        size_t offset = align_up(upload_bump_);
        if (offset + bytes > upload_staging_.bytes) {
            if (!finish_batch(error)) return {};
            if (!ensure_staging(upload_staging_, want, false, error)) return {};
            offset = 0;
        }
        if (narrow) {
            float* dst = reinterpret_cast<float*>(static_cast<unsigned char*>(upload_staging_.mapped) + offset);
            for (size_t i = 0; i < bytes / sizeof(float); ++i) dst[i] = float(narrow[i]);
        } else {
            std::memcpy(static_cast<unsigned char*>(upload_staging_.mapped) + offset, raw, bytes);
        }
        if (!begin_batch(error)) return {};
        barrier_for(batch_cb_, VK_PIPELINE_STAGE_TRANSFER_BIT, VK_ACCESS_TRANSFER_WRITE_BIT);
        VkBufferMemoryBarrier host{};
        host.sType = VK_STRUCTURE_TYPE_BUFFER_MEMORY_BARRIER;
        host.srcAccessMask = VK_ACCESS_HOST_WRITE_BIT;
        host.dstAccessMask = VK_ACCESS_TRANSFER_READ_BIT;
        host.srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
        host.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
        host.buffer = upload_staging_.handle;
        // The whole staging allocation: a partial host barrier has to be
        // aligned to nonCoherentAtomSize, and the copy range below is the
        // part this upload actually reads.
        host.offset = 0;
        host.size = VK_WHOLE_SIZE;
        vkCmdPipelineBarrier(batch_cb_, VK_PIPELINE_STAGE_HOST_BIT, VK_PIPELINE_STAGE_TRANSFER_BIT,
                             0, 0, nullptr, 1, &host, 0, nullptr);
        VkBufferCopy range{VkDeviceSize(offset), 0, VkDeviceSize(bytes)};
        vkCmdCopyBuffer(batch_cb_, upload_staging_.handle, out.get()->handle, 1, &range);
        note_batch_write(VK_PIPELINE_STAGE_TRANSFER_BIT, VK_ACCESS_TRANSFER_WRITE_BIT);
        upload_bump_ = offset + bytes;
        mark_queued(out.get());
        return out;
    }

    BufferRef upload_data(const void* raw, const double* narrow, size_t bytes,
                          bool persistent, std::string& error) {
        if (bytes % 4) { error = "Vulkan upload size must be 4-byte aligned"; return {}; }
        const auto start = diagnostic_start();
        std::lock_guard<std::mutex> lock(dispatch_mutex_);
        // When batched, small non-persistent uploads stay in the open command
        // buffer (`upload_staging_` -> device buffer via vkCmdCopyBuffer); the
        // host pointer was already copied into upload_staging_ and mark_queued
        // keeps the destination safe across barriers.
        BufferRef out = record_upload_locked(raw, narrow, bytes, persistent, error);
        if (!out) return {};
        const bool need_submit = sync_dispatch_ || persistent || bytes > (size_t(1) << 20);
        if (need_submit && !finish_batch(error)) return {};
        transfer_timing("upload", bytes, start);
        return out;
    }

    BufferRef allocate(size_t bytes, bool persistent, std::string& error,
                       bool count_requested = true, bool holds_dispatch_lock = false) {
        if (bytes == 0 || bytes > std::numeric_limits<VkDeviceSize>::max()) {
            error = "invalid Vulkan buffer size";
            return {};
        }
        std::unique_lock<std::mutex> lock(buffers_mutex_);
        // Checked under the lock, so a request queued behind another one sees
        // a loss that request recorded before it allocates or reuses anything.
        // Only work is refused: release() and trim_pool() keep freeing.
        if (!device_usable(error)) return {};
        if (!persistent) {
            // Do not retain a full-resolution plane for a small preview or
            // constant request. A zero-ref block is idle only once the command
            // buffer that named it has been waited on. `queued` is that bit.
            for (auto it = buffers_.begin(); it != buffers_.end();) {
                Buffer* b = *it;
                if (bytes >= (size_t(1) << 20) && !b->persistent && b->refs == 0 && !b->queued &&
                    b->bytes > bytes && b->bytes - bytes > std::max(bytes, size_t(64) << 20)) {
                    destroy_buffer(b); delete b; it = buffers_.erase(it);
                } else ++it;
            }
            Buffer* best = nullptr;
            for (Buffer* b : buffers_)
                if (!b->persistent && b->refs == 0 && (!b->queued || !sync_dispatch_) &&
                    b->bytes >= bytes && b->bytes - bytes <= std::max(bytes, size_t(64) << 20) &&
                    (!best || b->bytes < best->bytes)) best = b;
            if (best) {
                best->refs = 1;
                // Scratch for an inline kernel argument is not a plane the
                // caller asked for. Pool capacity (`bytes`) is unchanged.
                best->requested_bytes = count_requested ? bytes : 0;
                ++audit_.reuses;
                audit_.reuse_bytes_requested += bytes;
                audit_.reuse_bytes_taken += best->bytes;
                if (best->bytes > audit_.reuse_max_taken) {
                    audit_.reuse_max_taken = best->bytes;
                    audit_.reuse_max_taken_for_request = bytes;
                }
                update_high_water();
                return BufferRef(this, best);
            }
        }
        auto b = std::make_unique<Buffer>();
        b->bytes = bytes;
        b->requested_bytes = count_requested ? bytes : 0;
        b->persistent = persistent;
        bool memory_pressure = false;
        if (!create_buffer(*b, error, false, false, &memory_pressure)) {
            if (!memory_pressure) return {};
            auto sweep_idle = [&]() -> size_t {
                size_t sum = 0;
                for (auto it = buffers_.begin(); it != buffers_.end();) {
                    Buffer* idle = *it;
                    if (!idle->persistent && idle->refs == 0 && !idle->queued) {
                        sum += idle->allocation_bytes;
                        destroy_buffer(idle);
                        delete idle;
                        it = buffers_.erase(it);
                    } else ++it;
                }
                return sum;
            };
            // Already under buffers_mutex_. Reclaim unqueued zero-ref blocks first;
            // if queued dead temporaries remain in an open batch, flush the batch
            // outside buffers_mutex_ (respecting dispatch_mutex_ -> buffers_mutex_)
            // so their allocations can be freed before giving up on OOM.
            size_t freed = sweep_idle();
            bool has_queued_idle = false;
            for (const Buffer* idle : buffers_) {
                if (!idle->persistent && idle->refs == 0 && idle->queued) {
                    has_queued_idle = true;
                    break;
                }
            }
            if (has_queued_idle) {
                lock.unlock();
                std::string flush_err;
                if (holds_dispatch_lock) {
                    (void)finish_batch(flush_err);
                } else {
                    std::lock_guard<std::mutex> dispatch_lock(dispatch_mutex_);
                    (void)finish_batch(flush_err);
                }
                lock.lock();
                if (!device_usable(error)) return {};
                freed += sweep_idle();
            }
            if (!freed) return {};
            if (std::getenv("SPEKTRAFILM_NODE_MEMORY"))
                std::fprintf(stderr, "allocation_reclaim requested=%zu freed=%zu\n", bytes, freed);
            error.clear();
            // One retry only; a genuine live working-set shortage still fails.
            if (!create_buffer(*b, error)) return {};
        }
        Buffer* raw = b.release();
        buffers_.push_back(raw);
        if (persistent) ++audit_.persistent_allocations;
        else ++audit_.allocations;
        update_high_water();
        return BufferRef(this, raw);
    }

    void update_high_water() {
        size_t live = 0, resident = 0, requested = 0;
        for (const Buffer* b : buffers_) {
            if (!b->persistent && b->refs) {
                live += b->bytes;
                requested += b->requested_bytes;
            }
            resident += b->allocation_bytes;
        }
        frame_high_water_ = std::max(frame_high_water_, live);
        for (auto& item : observations_) {
            if (live > item.second.live_peak) item.second.requested_at_live_peak = requested;
            item.second.requested_live_peak = std::max(item.second.requested_live_peak, requested);
            item.second.live_peak = std::max(item.second.live_peak, live);
            item.second.resident_peak = std::max(item.second.resident_peak, resident);
        }
    }

    bool create_buffer(Buffer& b, std::string& error, bool staging = false, bool readback = false,
                       bool* memory_pressure = nullptr) {
        if (memory_pressure) *memory_pressure = false;
        // How much of a user-visible first frame is driver allocation rather
        // than compute: SPEKTRAFILM_TRANSFER_TIMINGS prints it per buffer.
        const auto allocate_started = std::chrono::steady_clock::now();
#ifdef _WIN32
        // Device allocations can also consume Windows commit. Leave room for
        // the editor and for error recovery; physical RAM alone is insufficient.
        MEMORYSTATUSEX status{}; status.dwLength = sizeof(status);
        uint64_t reserve = 3ull << 30;
        // Diagnostic override can only increase protection. Allows recovery
        // testing without actually exhausting the machine's memory.
        if (const char* value = std::getenv("SPEKTRAFILM_TEST_COMMIT_RESERVE_GIB")) {
            if (std::strlen(value) <= 2 && *value >= '0' && *value <= '9') {
                char* end = nullptr;
                const unsigned long gib = std::strtoul(value, &end, 10);
                if (end && !*end && gib >= 3 && gib <= 64) reserve = uint64_t(gib) << 30;
            }
        }
        if (GlobalMemoryStatusEx(&status) &&
            (status.ullAvailPageFile <= reserve ||
             b.bytes > status.ullAvailPageFile - reserve)) {
            error = "Insufficient system commit budget for Vulkan allocation; retain preview and retry after freeing resources";
            if (memory_pressure) *memory_pressure = true;
            destroy_buffer(&b);
            return false;
        }
#endif
        VkBufferCreateInfo create{};
        create.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO;
        create.size = VkDeviceSize(b.bytes);
        create.usage = staging ? (readback ? VK_BUFFER_USAGE_TRANSFER_DST_BIT : VK_BUFFER_USAGE_TRANSFER_SRC_BIT)
                               : (VK_BUFFER_USAGE_STORAGE_BUFFER_BIT | VK_BUFFER_USAGE_TRANSFER_SRC_BIT |
                                  VK_BUFFER_USAGE_TRANSFER_DST_BIT);
        create.sharingMode = VK_SHARING_MODE_EXCLUSIVE;

        VmaAllocationCreateInfo vma_alloc{};
        if (staging) {
            vma_alloc.usage = VMA_MEMORY_USAGE_AUTO_PREFER_HOST;
            vma_alloc.flags = VMA_ALLOCATION_CREATE_MAPPED_BIT |
                              (readback ? VMA_ALLOCATION_CREATE_HOST_ACCESS_RANDOM_BIT
                                        : VMA_ALLOCATION_CREATE_HOST_ACCESS_SEQUENTIAL_WRITE_BIT);
            vma_alloc.requiredFlags = VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT;
            vma_alloc.preferredFlags = readback
                ? (VK_MEMORY_PROPERTY_HOST_CACHED_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT)
                : VK_MEMORY_PROPERTY_HOST_COHERENT_BIT;
        } else {
            vma_alloc.usage = VMA_MEMORY_USAGE_AUTO_PREFER_DEVICE;
            vma_alloc.requiredFlags = VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT;
        }

        VmaAllocationInfo alloc_info{};
        VkResult result = vmaCreateBuffer(allocator_, &create, &vma_alloc, &b.handle, &b.allocation, &alloc_info);
        if (result != VK_SUCCESS) {
            latch_device_lost(result, "vmaCreateBuffer");
            error = vk_error("Vulkan buffer memory", result);
            if (memory_pressure) *memory_pressure =
                result == VK_ERROR_OUT_OF_HOST_MEMORY || result == VK_ERROR_OUT_OF_DEVICE_MEMORY;
            destroy_buffer(&b);
            return false;
        }
        b.allocation_bytes = alloc_info.size;
        b.memory_type = alloc_info.memoryType;
        b.memory_flags = alloc_info.memoryType < memory_properties_.memoryTypeCount
            ? memory_properties_.memoryTypes[alloc_info.memoryType].propertyFlags
            : 0;
        b.mapped = staging ? alloc_info.pMappedData : nullptr;
        if (transfer_timings_) {
            const double allocate_ms = std::chrono::duration<double, std::milli>(
                std::chrono::steady_clock::now() - allocate_started).count();
            const uint32_t heap_index = alloc_info.memoryType < memory_properties_.memoryTypeCount
                ? memory_properties_.memoryTypes[alloc_info.memoryType].heapIndex
                : 0;
            std::fprintf(stderr,
                "{\"vulkan_allocation\":\"%s\",\"bytes\":%zu,\"allocation_bytes\":%llu,"
                "\"memory_type\":%u,\"memory_flags\":%u,\"heap\":%u,\"allocate_ms\":%.2f}\n",
                staging ? (readback ? "read_staging" : "upload_staging") : "compute",
                b.bytes, static_cast<unsigned long long>(b.allocation_bytes), b.memory_type,
                uint32_t(b.memory_flags), heap_index, allocate_ms);
        }
        return true;
    }

    void destroy_buffer(Buffer* b) {
        if ((b->handle || b->allocation) && allocator_)
            vmaDestroyBuffer(allocator_, b->handle, b->allocation);
        b->mapped = nullptr;
        b->handle = VK_NULL_HANDLE;
        b->allocation = VK_NULL_HANDLE;
        b->allocation_bytes = 0;
        b->memory_type = UINT32_MAX;
        b->memory_flags = 0;
    }

    std::filesystem::path resolve_pipeline_cache_path() const {
        if (const char* override_path = std::getenv("SPEKTRAFILM_VULKAN_PIPELINE_CACHE")) {
            if (!*override_path || std::strcmp(override_path, "0") == 0 ||
                std::strcmp(override_path, "off") == 0 || std::strcmp(override_path, "none") == 0)
                return {};
            return std::filesystem::path(spk::file_path(override_path));
        }
        std::filesystem::path dir;
#ifdef _WIN32
        if (const wchar_t* local = _wgetenv(L"LOCALAPPDATA"); local && *local)
            dir = std::filesystem::path(local) / L"ClearRoll";
        else if (const wchar_t* tmp = _wgetenv(L"TEMP"); tmp && *tmp)
            dir = std::filesystem::path(tmp) / L"ClearRoll";
#else
        if (const char* xdg = std::getenv("XDG_CACHE_HOME"); xdg && *xdg)
            dir = std::filesystem::path(xdg) / "ClearRoll";
        else if (const char* home = std::getenv("HOME"); home && *home)
            dir = std::filesystem::path(home) / ".cache" / "ClearRoll";
#endif
        if (dir.empty()) return {};
        char name[96];
        std::snprintf(name, sizeof(name), "vulkan-pipeline-cache-%04x-%04x-%08x.bin",
                      properties_.vendorID, properties_.deviceID, properties_.driverVersion);
        return dir / name;
    }

    bool init_pipeline_cache(std::string& error) {
        pipeline_cache_path_ = resolve_pipeline_cache_path();
        std::vector<uint8_t> initial;
        if (!pipeline_cache_path_.empty()) {
            std::error_code ec;
            const auto file_size = std::filesystem::file_size(pipeline_cache_path_, ec);
            constexpr uintmax_t kMaxCacheBytes = 64ull << 20;
            if (!ec && file_size > 0 && file_size <= kMaxCacheBytes) {
                std::ifstream in(pipeline_cache_path_, std::ios::binary);
                if (in) {
                    initial.resize(size_t(file_size));
                    if (!in.read(reinterpret_cast<char*>(initial.data()), std::streamsize(file_size)))
                        initial.clear();
                }
            }
        }
        VkPipelineCacheCreateInfo cache_info{};
        cache_info.sType = VK_STRUCTURE_TYPE_PIPELINE_CACHE_CREATE_INFO;
        cache_info.initialDataSize = initial.size();
        cache_info.pInitialData = initial.empty() ? nullptr : initial.data();
        VkResult result = vkCreatePipelineCache(device_, &cache_info, nullptr, &pipeline_cache_);
        if (result != VK_SUCCESS && !initial.empty()) {
            initial.clear();
            cache_info.initialDataSize = 0;
            cache_info.pInitialData = nullptr;
            result = vkCreatePipelineCache(device_, &cache_info, nullptr, &pipeline_cache_);
        }
        if (result != VK_SUCCESS) {
            error = vk_error("vkCreatePipelineCache", result);
            return false;
        }
        pipeline_cache_loaded_bytes_ = initial.size();
        return true;
    }

    void save_pipeline_cache() {
        if (!pipeline_cache_ || pipeline_cache_path_.empty() || !pipeline_cache_dirty_ ||
            device_lost_.load(std::memory_order_acquire))
            return;
        size_t size = 0;
        if (vkGetPipelineCacheData(device_, pipeline_cache_, &size, nullptr) != VK_SUCCESS || size == 0)
            return;
        std::vector<uint8_t> data(size);
        if (vkGetPipelineCacheData(device_, pipeline_cache_, &size, data.data()) != VK_SUCCESS || size == 0)
            return;
        data.resize(size);
        std::error_code ec;
        if (!pipeline_cache_path_.parent_path().empty())
            std::filesystem::create_directories(pipeline_cache_path_.parent_path(), ec);
#ifdef _WIN32
        const unsigned long pid = GetCurrentProcessId();
        std::filesystem::path tmp = pipeline_cache_path_;
        tmp += L".tmp." + std::to_wstring(pid);
#else
        const long pid = long(getpid());
        std::filesystem::path tmp = pipeline_cache_path_;
        tmp += ".tmp." + std::to_string(pid);
#endif
        {
            std::ofstream out(tmp, std::ios::binary | std::ios::trunc);
            if (!out || !out.write(reinterpret_cast<const char*>(data.data()), std::streamsize(data.size()))) {
                std::filesystem::remove(tmp, ec);
                return;
            }
            out.flush();
            if (!out) {
                std::filesystem::remove(tmp, ec);
                return;
            }
        }
#ifdef _WIN32
        if (!MoveFileExW(tmp.c_str(), pipeline_cache_path_.c_str(), MOVEFILE_REPLACE_EXISTING)) {
            std::filesystem::remove(tmp, ec);
            return;
        }
#else
        std::filesystem::rename(tmp, pipeline_cache_path_, ec);
        if (ec) {
            std::filesystem::remove(tmp, ec);
            return;
        }
#endif
        pipeline_cache_dirty_ = false;
    }

    ComputePipeline* get_pipeline(const KernelSpec& spec, std::string& error) {
        auto found = pipelines_.find(spec.name);
        if (found != pipelines_.end()) return &found->second;
        // First dispatch of a kernel pays the driver's pipeline compile here,
        // on the CPU, while no GPU work is outstanding. It never shows up in a
        // node's GPU timestamp, so time it separately for the first-frame
        // budget (P1-3').
        const Clock::time_point pipeline_started = diagnostic_start();
        const std::string path = shader_dir_ + "/" + spec.name + ".spv";
        std::ifstream in(file_path(path), std::ios::binary | std::ios::ate);
        if (!in) { error = "cannot open Vulkan shader " + path; return nullptr; }
        const std::streamsize size = in.tellg();
        if (size <= 0 || size % 4) { error = "invalid SPIR-V file " + path; return nullptr; }
        std::vector<uint32_t> code(size_t(size) / 4);
        in.seekg(0);
        if (!in.read(reinterpret_cast<char*>(code.data()), size)) {
            error = "cannot read Vulkan shader " + path;
            return nullptr;
        }
        VkShaderModuleCreateInfo shader_create{};
        shader_create.sType = VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO;
        shader_create.codeSize = size_t(size);
        shader_create.pCode = code.data();
        VkShaderModule shader = VK_NULL_HANDLE;
        VkResult result = vkCreateShaderModule(device_, &shader_create, nullptr, &shader);
        if (result != VK_SUCCESS) { error = vk_error("vkCreateShaderModule", result); return nullptr; }

        ComputePipeline p;
        std::vector<VkDescriptorSetLayoutBinding> bindings(spec.bindings);
        for (uint32_t i = 0; i < spec.bindings; ++i) {
            bindings[i].binding = i;
            bindings[i].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
            bindings[i].descriptorCount = 1;
            bindings[i].stageFlags = VK_SHADER_STAGE_COMPUTE_BIT;
        }
        VkDescriptorSetLayoutCreateInfo desc_create{};
        desc_create.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO;
        desc_create.bindingCount = spec.bindings;
        desc_create.pBindings = bindings.data();
        result = vkCreateDescriptorSetLayout(device_, &desc_create, nullptr, &p.descriptors);
        if (result == VK_SUCCESS) {
            VkPipelineLayoutCreateInfo layout_create{};
            layout_create.sType = VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO;
            layout_create.setLayoutCount = 1;
            layout_create.pSetLayouts = &p.descriptors;
            result = vkCreatePipelineLayout(device_, &layout_create, nullptr, &p.layout);
        }
        if (result == VK_SUCCESS) {
            VkPipelineShaderStageCreateInfo stage{};
            stage.sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
            stage.stage = VK_SHADER_STAGE_COMPUTE_BIT;
            stage.module = shader;
            stage.pName = "main";
            // constant_id 0: SPK_FUSED_FMA. Kernels that do not declare it
            // ignore the entry (Vulkan spec, VkSpecializationMapEntry).
            const VkBool32 fused = fused_fma_ != 0;
            const VkSpecializationMapEntry entry{0, 0, sizeof(VkBool32)};
            VkSpecializationInfo special{1, &entry, sizeof fused, &fused};
            stage.pSpecializationInfo = &special;
            VkComputePipelineCreateInfo pipeline_create{};
            pipeline_create.sType = VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO;
            pipeline_create.stage = stage;
            pipeline_create.layout = p.layout;
            result = vkCreateComputePipelines(device_, pipeline_cache_, 1, &pipeline_create,
                                              nullptr, &p.pipeline);
        }
        vkDestroyShaderModule(device_, shader, nullptr);
        if (result != VK_SUCCESS) {
            error = vk_error("Vulkan compute pipeline", result);
            if (p.pipeline) vkDestroyPipeline(device_, p.pipeline, nullptr);
            if (p.layout) vkDestroyPipelineLayout(device_, p.layout, nullptr);
            if (p.descriptors) vkDestroyDescriptorSetLayout(device_, p.descriptors, nullptr);
            return nullptr;
        }
        pipeline_cache_dirty_ = true;
        if (transfer_timings_ && pipeline_started != Clock::time_point{}) {
            const double create_ms =
                std::chrono::duration<double, std::milli>(Clock::now() - pipeline_started).count();
            std::fprintf(stderr,
                "{\"vulkan_pipeline\":\"%s\",\"bindings\":%u,\"create_ms\":%.2f}\n",
                spec.name, spec.bindings, create_ms);
        }
        return &pipelines_.emplace(spec.name, p).first->second;
    }

    bool is_device_heap(uint32_t type) const {
        const uint32_t heap = memory_properties_.memoryTypes[type].heapIndex;
        return (memory_properties_.memoryHeaps[heap].flags & VK_MEMORY_HEAP_DEVICE_LOCAL_BIT) != 0;
    }

    static void VKAPI_CALL note_device_alloc(VmaAllocator, uint32_t type, VkDeviceMemory,
                                              VkDeviceSize bytes, void* user) {
        auto& gpu = *static_cast<VulkanGpu*>(user);
        if (!gpu.is_device_heap(type)) return;
        const uint64_t allocated = gpu.device_heap_bytes_.fetch_add(bytes, std::memory_order_relaxed) + bytes;
        auto peak = gpu.device_heap_peak_.load(std::memory_order_relaxed);
        while (allocated > peak && !gpu.device_heap_peak_.compare_exchange_weak(
                   peak, allocated, std::memory_order_relaxed)) {}
    }

    static void VKAPI_CALL note_device_free(VmaAllocator, uint32_t type, VkDeviceMemory,
                                             VkDeviceSize bytes, void* user) {
        auto& gpu = *static_cast<VulkanGpu*>(user);
        if (gpu.is_device_heap(type)) gpu.device_heap_bytes_.fetch_sub(bytes, std::memory_order_relaxed);
    }

    std::atomic<uint64_t> device_heap_bytes_{0};
    std::atomic<uint64_t> device_heap_peak_{0};
    std::string shader_dir_;
    VkInstance instance_ = VK_NULL_HANDLE;
    VkPhysicalDevice physical_ = VK_NULL_HANDLE;
    VkPhysicalDeviceProperties properties_{};
    // maxStorageBufferRange, unless probe_cpu_storage_range measured more.
    VkDeviceSize storage_range_limit_ = 0;
    // -1 unvalidated/rejected, 1 validated fused fma, 0 validated split.
    int fused_fma_ = -1;
    bool math_checked_ = false;
    std::string math_detail_;
    VkPhysicalDeviceMemoryProperties memory_properties_{};
    VkDevice device_ = VK_NULL_HANDLE;
    VkQueue queue_ = VK_NULL_HANDLE;
    uint32_t queue_family_ = 0;
    VmaAllocator allocator_ = VK_NULL_HANDLE;
    VkPipelineCache pipeline_cache_ = VK_NULL_HANDLE;
    std::filesystem::path pipeline_cache_path_;
    size_t pipeline_cache_loaded_bytes_ = 0;
    bool pipeline_cache_dirty_ = false;
    VkCommandPool command_pool_ = VK_NULL_HANDLE;
    VkCommandBuffer batch_cb_ = VK_NULL_HANDLE;
    VkFence batch_fence_ = VK_NULL_HANDLE;
    VkDescriptorPool descriptor_pool_ = VK_NULL_HANDLE;
    bool batch_recording_ = false;
    bool batch_has_work_ = false;
    bool sync_dispatch_ = false;
    VkPipelineStageFlags batch_src_stage_ = VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT;
    VkAccessFlags batch_src_access_ = 0;
    uint32_t batch_sets_ = 0;
    uint32_t batch_bindings_ = 0;
    uint32_t batch_dispatches_ = 0;
    uint64_t batch_pixel_work_ = 0;
    size_t upload_bump_ = 0;
    size_t inline_bump_ = 0;
    Clock::time_point batch_started_{};
    std::vector<BufferRef> batch_inflight_;
    static constexpr uint32_t kBatchSets = 128;
    static constexpr uint32_t kBatchBindings = 128 * 16;
    static constexpr uint32_t kBatchMaxDispatches = 96;
    static constexpr uint64_t kBatchMaxPixelWork = 96'000'000ull;
    // One batch is one vkQueueSubmit plus one fence wait. Windows resets the
    // GPU (TDR) when a submission holds it for ~2 s (AGENTS.md Trap 36), and
    // the resulting
    // VK_ERROR_DEVICE_LOST ends rendering for the process. The budget is
    // learned from measured submits: it starts below the maximum, halves when
    // a submit runs long and doubles back while submits stay quick, so a fast
    // adapter converges on kBatchMaxPixelWork within its first frames and
    // keeps today's batching, while a slow one submits shorter batches
    // instead of being reset.
    static constexpr uint64_t kBatchInitialPixelWork = 8'000'000ull;
    static constexpr uint64_t kBatchMinPixelWork = 1'000'000ull;
    static constexpr double kSubmitTargetMs = 1000.0;
    uint64_t pixel_budget_ = kBatchInitialPixelWork;
    double submit_target_ms_ = kSubmitTargetMs;
    bool batch_pinned_ = false;
    bool batch_start_overridden_ = false;
    bool batch_trace_ = false;
    static constexpr size_t kInlineArenaBytes = size_t(1) << 20;
    static constexpr size_t kMaxBindings = 16;
    std::unordered_map<std::string, ComputePipeline> pipelines_;
    mutable std::mutex buffers_mutex_;
    std::mutex dispatch_mutex_;
    Buffer inline_arena_;
    Buffer upload_staging_;
    Buffer read_staging_;
    size_t staging_chunk_bytes_ = kMaxStagingBytes;
    bool transfer_timings_ = false;
    // First VK_ERROR_DEVICE_LOST seen, latched: rendering work is refused from
    // here until the device is recreated. Mutable state guarded by its own
    // mutex, so a check outside the dispatch lock still sees the diagnosis.
    std::atomic<bool> device_lost_{false};
    mutable std::mutex device_lost_mutex_;
    std::string device_lost_error_;
    Clock::time_point last_tdr_warn_{};
    std::vector<Buffer*> buffers_;
    PoolAudit audit_;
    size_t frame_high_water_ = 0;
    uint64_t observation_serial_ = 0;
    std::unordered_map<uint64_t, MemoryObservation> observations_;
};

}  // namespace

bool test_latch_device_lost(Gpu* gpu, std::string& error) {
    auto* vulkan = dynamic_cast<VulkanGpu*>(gpu);
    if (!vulkan) { error = "not a Vulkan backend"; return false; }
    vulkan->latch_device_lost(VK_ERROR_DEVICE_LOST, "injected device loss");
    return true;
}

Gpu* Gpu::create_vulkan(const std::string& shader_dir, std::string& error) {
    auto gpu = std::make_unique<VulkanGpu>(shader_dir);
    if (!gpu->initialize(error)) return nullptr;
    return gpu.release();
}

void Gpu::release_texture_static(void* pixels) { std::free(pixels); }

}  // namespace spk::gpu
#endif  // !__APPLE__
