// DIR-12 isolated final-output-only Vulkan prototype for one intermediate IIR
// component.  It is the DIR-11 derivative with one single-variable addition:
// mode `fused` fuses B2 forward recompute and B3 backward accumulate inside one
// same-column invocation (local f32 fstrip[167]), dropping one dispatch and
// two full-plane logical accesses per strip.  Modes:
//   full   - optional unchanged DIR-11 full-frame baseline (2 cmd)
//   stream - S: unchanged DIR-11 unfused checkpoint/recompute control (5*N)
//   fused  - F: only B2+B3 same-column fusion, 4*N cmd, same buffers as stream
// All three modes upload the same IIR10IN1 inputs, download only the same raw
// final output, and use the same DIR10 handshake, allocation order and
// submit-to-fence timing boundary.  Unchanged horizontal/vertical-full/
// vertical-stream shaders are reused from ../iir11/; only the fused B2/B3
// shader is new (iir12_vertical_fused.comp).  PLAN-DIR12 fusion-1 arms are
// SFFS = stream/fused/fused/stream.
//
// Build: see README.md.  Vulkan entry points are loaded dynamically from
// vulkan-1.dll (Windows) or libvulkan.so.1 (POSIX); no Vulkan import library is
// linked.  Only one mode runs per invocation.

#if defined(_WIN32)
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#endif

#include <vulkan/vulkan.h>

#if defined(_WIN32)
#include <windows.h>
#else
#include <dlfcn.h>
#endif

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <fstream>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

constexpr uint32_t kMaxDim = 4096u;
constexpr uint64_t kMaxPixels = 1000000ULL;
constexpr uint32_t kNvidiaVendorId = 0x10DEu;
constexpr uint64_t kMaxInputFileBytes = 128ULL * 1024ULL * 1024ULL;
constexpr uint64_t kFenceWaitNs = 30ULL * 1000ULL * 1000ULL * 1000ULL;
constexpr uint32_t kWorkgroupSize = 64u;
constexpr uint32_t kMaxFusedRows = 167u;

constexpr const char* kInputMagic = "IIR10IN1";

struct HorizontalPC {
    uint32_t width;
    uint32_t height;
    uint32_t y0;
    uint32_t rows;
    uint32_t strip_mode;
    uint32_t active_mask;
};
struct VerticalFullPC {
    uint32_t width;
    uint32_t height;
    uint32_t active_mask;
    float weight[3];
};
struct VerticalStreamPC {
    uint32_t width;
    uint32_t height;
    uint32_t strip_rows;
    uint32_t rows;
    uint32_t strip_index;
    uint32_t strip_count;
    uint32_t phase;
    uint32_t active_mask;
    float weight[3];
};
static_assert(sizeof(HorizontalPC) == 24, "HorizontalPC layout");
static_assert(sizeof(VerticalFullPC) == 24, "VerticalFullPC layout");
static_assert(sizeof(VerticalStreamPC) == 44, "VerticalStreamPC layout");

#if defined(_WIN32)
using LibHandle = HMODULE;
LibHandle load_vulkan_library() {
    return LoadLibraryA("vulkan-1.dll");
}
void unload_vulkan_library(LibHandle lib) {
    if (lib) FreeLibrary(lib);
}
#else
using LibHandle = void*;
LibHandle load_vulkan_library() {
    void* lib = dlopen("libvulkan.so.1", RTLD_NOW | RTLD_LOCAL);
    if (!lib) lib = dlopen("libvulkan.so", RTLD_NOW | RTLD_LOCAL);
    return lib;
}
void unload_vulkan_library(LibHandle lib) {
    if (lib) dlclose(lib);
}
#endif

template <typename T>
T load_vulkan_symbol(LibHandle lib, const char* name) {
#if defined(_WIN32)
    FARPROC proc = GetProcAddress(lib, name);
    T out = nullptr;
    static_assert(sizeof(out) == sizeof(proc), "pointer size");
    std::memcpy(&out, &proc, sizeof(out));
    return out;
#else
    void* proc = dlsym(lib, name);
    T out = nullptr;
    static_assert(sizeof(out) == sizeof(proc), "pointer size");
    std::memcpy(&out, &proc, sizeof(out));
    return out;
#endif
}

#define IIR10_VK_FUNCS(X) \
    X(vkEnumerateInstanceVersion) \
    X(vkCreateInstance) \
    X(vkDestroyInstance) \
    X(vkEnumeratePhysicalDevices) \
    X(vkGetPhysicalDeviceProperties) \
    X(vkGetPhysicalDeviceQueueFamilyProperties) \
    X(vkGetPhysicalDeviceMemoryProperties) \
    X(vkGetPhysicalDeviceMemoryProperties2) \
    X(vkEnumerateDeviceExtensionProperties) \
    X(vkCreateDevice) \
    X(vkDestroyDevice) \
    X(vkGetDeviceQueue) \
    X(vkCreateBuffer) \
    X(vkDestroyBuffer) \
    X(vkGetBufferMemoryRequirements) \
    X(vkAllocateMemory) \
    X(vkFreeMemory) \
    X(vkBindBufferMemory) \
    X(vkMapMemory) \
    X(vkUnmapMemory) \
    X(vkCreateShaderModule) \
    X(vkDestroyShaderModule) \
    X(vkCreateDescriptorSetLayout) \
    X(vkDestroyDescriptorSetLayout) \
    X(vkCreateDescriptorPool) \
    X(vkDestroyDescriptorPool) \
    X(vkAllocateDescriptorSets) \
    X(vkUpdateDescriptorSets) \
    X(vkCreatePipelineLayout) \
    X(vkDestroyPipelineLayout) \
    X(vkCreateComputePipelines) \
    X(vkDestroyPipeline) \
    X(vkCreateCommandPool) \
    X(vkDestroyCommandPool) \
    X(vkAllocateCommandBuffers) \
    X(vkBeginCommandBuffer) \
    X(vkEndCommandBuffer) \
    X(vkCmdBindPipeline) \
    X(vkCmdBindDescriptorSets) \
    X(vkCmdPushConstants) \
    X(vkCmdDispatch) \
    X(vkCmdCopyBuffer) \
    X(vkCmdPipelineBarrier) \
    X(vkCreateFence) \
    X(vkDestroyFence) \
    X(vkWaitForFences) \
    X(vkQueueSubmit) \
    X(vkQueueWaitIdle)

#define IIR10_VK_MEMBER(name) PFN_##name name = nullptr;
struct VulkanApi {
    IIR10_VK_FUNCS(IIR10_VK_MEMBER)
    void load(LibHandle lib) {
#define IIR10_VK_LOAD(name) \
        name = load_vulkan_symbol<PFN_##name>(lib, #name); \
        if (!name) { \
            throw std::runtime_error( \
                std::string("missing Vulkan symbol: ") + #name); \
        }
        IIR10_VK_FUNCS(IIR10_VK_LOAD)
#undef IIR10_VK_LOAD
    }
};
#undef IIR10_VK_MEMBER
#undef IIR10_VK_FUNCS

void check_vk(VkResult result, const char* what) {
    if (result != VK_SUCCESS) {
        throw std::runtime_error(
            std::string(what) + " failed with VkResult " +
            std::to_string(static_cast<int>(result)));
    }
}

bool version_at_least(uint32_t version, uint32_t major, uint32_t minor) {
    uint32_t v_major = (version >> 22u) & 0x7Fu;
    uint32_t v_minor = (version >> 12u) & 0x3FFu;
    return v_major > major || (v_major == major && v_minor >= minor);
}

void wait_for_stdin_byte(char expected, const char* stage) {
#if defined(_WIN32)
    HANDLE input = GetStdHandle(STD_INPUT_HANDLE);
    if (input == nullptr || input == INVALID_HANDLE_VALUE) {
        throw std::runtime_error(std::string(stage) + ": invalid stdin handle");
    }
    if (GetFileType(input) != FILE_TYPE_PIPE) {
        throw std::runtime_error(
            std::string(stage) +
            ": stdin must be a pipe for controlled handshake");
    }
    const auto deadline =
        std::chrono::steady_clock::now() + std::chrono::seconds(30);
    for (;;) {
        if (std::chrono::steady_clock::now() >= deadline) {
            throw std::runtime_error(
                std::string(stage) +
                ": timeout waiting for single-byte handshake");
        }
        DWORD available = 0;
        if (!PeekNamedPipe(input, nullptr, 0, nullptr, &available, nullptr)) {
            DWORD error = GetLastError();
            if (error == ERROR_BROKEN_PIPE) {
                throw std::runtime_error(std::string(stage) + ": stdin EOF");
            }
            throw std::runtime_error(
                std::string(stage) + ": PeekNamedPipe failed with " +
                std::to_string(error));
        }
        if (available > 0) {
            char byte = 0;
            DWORD got = 0;
            if (!ReadFile(input, &byte, 1, &got, nullptr) || got == 0) {
                throw std::runtime_error(std::string(stage) + ": stdin EOF");
            }
            if (got != 1 || byte != expected) {
                throw std::runtime_error(
                    std::string(stage) + ": unexpected handshake byte");
            }
            return;
        }
        Sleep(10);
    }
#else
    (void)expected;
    throw std::runtime_error(
        std::string(stage) +
        ": controlled stdin handshake unsupported on non-Windows");
#endif
}

size_t align16(size_t value) {
    return (value + 15u) & ~size_t(15u);
}

void append_u32(std::vector<uint8_t>& out, uint32_t value) {
    out.push_back(static_cast<uint8_t>(value & 0xFFu));
    out.push_back(static_cast<uint8_t>((value >> 8u) & 0xFFu));
    out.push_back(static_cast<uint8_t>((value >> 16u) & 0xFFu));
    out.push_back(static_cast<uint8_t>((value >> 24u) & 0xFFu));
}

void append_f32(std::vector<uint8_t>& out, float value) {
    uint32_t bits = 0;
    std::memcpy(&bits, &value, sizeof(bits));
    append_u32(out, bits);
}

uint32_t read_u32_le(const uint8_t* p) {
    return static_cast<uint32_t>(p[0])
         | (static_cast<uint32_t>(p[1]) << 8u)
         | (static_cast<uint32_t>(p[2]) << 16u)
         | (static_cast<uint32_t>(p[3]) << 24u);
}

float read_f32_le(const uint8_t* p) {
    uint32_t bits = read_u32_le(p);
    float value = 0.0f;
    std::memcpy(&value, &bits, sizeof(value));
    return value;
}

std::vector<uint8_t> read_binary_file(const std::string& path, uint64_t max_bytes) {
    std::ifstream file(path, std::ios::binary | std::ios::ate);
    if (!file) {
        throw std::runtime_error("cannot open file: " + path);
    }
    std::streamoff size = file.tellg();
    if (size < 0) {
        throw std::runtime_error("cannot determine file size: " + path);
    }
    if (static_cast<uint64_t>(size) > max_bytes) {
        throw std::runtime_error("file too large: " + path);
    }
    file.seekg(0, std::ios::beg);
    std::vector<uint8_t> data(static_cast<size_t>(size));
    if (size > 0) {
        file.read(reinterpret_cast<char*>(data.data()), size);
        if (!file) {
            throw std::runtime_error("failed reading file: " + path);
        }
    }
    return data;
}

void write_binary_file(const std::string& path, const std::vector<uint8_t>& data) {
    std::ofstream file(path, std::ios::binary | std::ios::trunc);
    if (!file) {
        throw std::runtime_error("cannot open output file: " + path);
    }
    if (!data.empty()) {
        file.write(reinterpret_cast<const char*>(data.data()),
                   static_cast<std::streamsize>(data.size()));
    }
    if (!file) {
        throw std::runtime_error("failed writing file: " + path);
    }
}

std::string json_escape(const std::string& text) {
    std::string out;
    out.reserve(text.size() + 8);
    for (unsigned char ch : text) {
        switch (ch) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (ch < 0x20u) {
                    char buf[8];
                    std::snprintf(buf, sizeof(buf), "\\u%04x",
                                  static_cast<unsigned>(ch));
                    out += buf;
                } else {
                    out.push_back(static_cast<char>(ch));
                }
        }
    }
    return out;
}

struct Args {
    std::string mode;
    std::string input;
    std::string output;
    std::string spv_dir = ".";
    std::string stats;
};

void print_usage() {
    std::fprintf(
        stderr,
        "usage: iir12_vulkan <full|stream|fused> --input <in.bin> "
        "--output <out.bin> [--spv-dir <dir>] [--stats <stats.json>]\n"
        "  one mode per invocation; full = full-frame baseline, "
        "stream = unfused checkpoint/recompute control, "
        "fused = B2/B3 same-column fusion (strip_rows <= 167); "
        "aliases: S=stream, F=fused.\n");
}

Args parse_args(int argc, char** argv) {
    if (argc < 2) {
        throw std::runtime_error("missing mode; use full, stream or fused");
    }
    Args args;
    args.mode = argv[1];
    if (args.mode == "S") args.mode = "stream";
    else if (args.mode == "F") args.mode = "fused";
    if (args.mode != "full" && args.mode != "stream" &&
        args.mode != "fused") {
        throw std::runtime_error("mode must be full, stream or fused");
    }
    bool have_input = false;
    bool have_output = false;
    bool have_spv = false;
    bool have_stats = false;
    for (int i = 2; i < argc; ++i) {
        std::string flag = argv[i];
        auto value = [&](const char* name) -> std::string {
            if (i + 1 >= argc) {
                throw std::runtime_error(
                    std::string("missing value for ") + name);
            }
            ++i;
            return std::string(argv[i]);
        };
        if (flag == "--input") {
            if (have_input) throw std::runtime_error("duplicate --input");
            args.input = value("--input");
            have_input = true;
        } else if (flag == "--output") {
            if (have_output) throw std::runtime_error("duplicate --output");
            args.output = value("--output");
            have_output = true;
        } else if (flag == "--spv-dir") {
            if (have_spv) throw std::runtime_error("duplicate --spv-dir");
            args.spv_dir = value("--spv-dir");
            have_spv = true;
        } else if (flag == "--stats") {
            if (have_stats) throw std::runtime_error("duplicate --stats");
            args.stats = value("--stats");
            have_stats = true;
        } else if (flag == "-h" || flag == "--help") {
            throw std::runtime_error("help");
        } else {
            throw std::runtime_error("unknown argument: " + flag);
        }
    }
    if (!have_input || args.input.empty()) {
        throw std::runtime_error("--input is required");
    }
    if (!have_output || args.output.empty()) {
        throw std::runtime_error("--output is required");
    }
    if (args.spv_dir.empty()) {
        throw std::runtime_error("--spv-dir must not be empty");
    }
    return args;
}

struct InputData {
    uint32_t width = 0;
    uint32_t height = 0;
    uint32_t strip_rows = 0;
    uint32_t flags = 0;
    uint32_t active_mask = 0;
    bool fused_fma = false;
    float weight[3] = {0.0f, 0.0f, 0.0f};
    float coefficients[24] = {};
    std::vector<float> frame;
    std::vector<float> old_acc;
    uint32_t strip_count = 0;
    uint32_t lines = 0;
};

void require_finite(float value, const char* what) {
    if (!std::isfinite(value)) {
        throw std::runtime_error(std::string("non-finite value in ") + what);
    }
}

bool all_finite(const std::vector<float>& values) {
    for (float value : values) {
        if (!std::isfinite(value)) return false;
    }
    return true;
}

InputData load_input(const std::string& path) {
    std::vector<uint8_t> bytes = read_binary_file(path, kMaxInputFileBytes);
    if (bytes.size() < 136u) {
        throw std::runtime_error("input file truncated header");
    }
    if (std::memcmp(bytes.data(), kInputMagic, 8) != 0) {
        throw std::runtime_error("bad input magic");
    }
    size_t pos = 8u;
    auto next_u32 = [&]() -> uint32_t {
        if (bytes.size() - pos < 4u) {
            throw std::runtime_error("input file truncated");
        }
        uint32_t v = read_u32_le(bytes.data() + pos);
        pos += 4u;
        return v;
    };
    auto next_f32 = [&]() -> float {
        if (bytes.size() - pos < 4u) {
            throw std::runtime_error("input file truncated");
        }
        float v = read_f32_le(bytes.data() + pos);
        pos += 4u;
        return v;
    };
    InputData in;
    uint32_t version = next_u32();
    if (version != 1u) {
        throw std::runtime_error("unsupported input version");
    }
    in.width = next_u32();
    in.height = next_u32();
    in.strip_rows = next_u32();
    in.flags = next_u32();
    if (in.width == 0u || in.width > kMaxDim ||
        in.height == 0u || in.height > kMaxDim) {
        throw std::runtime_error("dimensions out of range");
    }
    if (in.strip_rows == 0u || in.strip_rows > in.height) {
        throw std::runtime_error("strip_rows out of range");
    }
    if ((in.flags & ~0xFu) != 0u) {
        throw std::runtime_error("unknown flags bits");
    }
    in.fused_fma = (in.flags & 1u) != 0u;
    in.active_mask = (in.flags >> 1u) & 0x7u;
    uint64_t pixels = static_cast<uint64_t>(in.width) * in.height;
    if (pixels == 0 || pixels > kMaxPixels) {
        throw std::runtime_error("pixel count out of range");
    }
    for (int i = 0; i < 3; ++i) {
        in.weight[i] = next_f32();
        require_finite(in.weight[i], "weight");
    }
    for (int i = 0; i < 24; ++i) {
        in.coefficients[i] = next_f32();
        require_finite(in.coefficients[i], "coefficient");
    }
    uint64_t n_values = pixels * 3ULL;
    uint64_t expected_size = 136ULL + n_values * 4ULL * 2ULL;
    if (static_cast<uint64_t>(bytes.size()) != expected_size) {
        throw std::runtime_error("input file size mismatch");
    }
    in.frame.resize(static_cast<size_t>(n_values));
    in.old_acc.resize(static_cast<size_t>(n_values));
    for (uint64_t i = 0; i < n_values; ++i) {
        in.frame[static_cast<size_t>(i)] = next_f32();
        require_finite(in.frame[static_cast<size_t>(i)], "frame");
    }
    for (uint64_t i = 0; i < n_values; ++i) {
        in.old_acc[static_cast<size_t>(i)] = next_f32();
        require_finite(in.old_acc[static_cast<size_t>(i)], "old_acc");
    }
    in.strip_count = (in.height + in.strip_rows - 1u) / in.strip_rows;
    in.lines = in.width * 3u;
    return in;
}

struct OutputData {
    uint32_t mode = 0;
    std::vector<float> output;
};

void write_output_file(const std::string& path, const InputData& in,
                       const OutputData& out) {
    const size_t n = in.frame.size();
    if (out.output.size() != n) {
        throw std::runtime_error("internal output size mismatch");
    }
    // F/S/fused identical minimal final-output wire: raw little-endian f32[n].
    std::vector<uint8_t> bytes;
    bytes.reserve(n * sizeof(float));
    for (float v : out.output) append_f32(bytes, v);
    write_binary_file(path, bytes);
}

class Prototype {
public:
    ~Prototype();
    void execute(const Args& args, const InputData& in);

private:
    struct GpuBuffer {
        VkBuffer buffer = VK_NULL_HANDLE;
        VkDeviceMemory memory = VK_NULL_HANDLE;
        uint64_t requested = 0;
        uint64_t allocated = 0;
        uint32_t memory_type = 0;
        uint32_t heap_index = 0;
        bool device_local = false;
        std::string purpose;
    };
    struct AllocRecord {
        std::string purpose;
        uint64_t requested = 0;
        uint64_t allocated = 0;
        uint32_t memory_type = 0;
        uint32_t heap_index = 0;
        bool device_local = false;
        uint64_t active_bytes_after = 0;
        uint64_t peak_bytes_after = 0;
        uint64_t active_local_after = 0;
        uint64_t peak_local_after = 0;
    };
    struct Pipeline {
        VkDescriptorSetLayout dsl = VK_NULL_HANDLE;
        VkPipelineLayout layout = VK_NULL_HANDLE;
        VkPipeline pipeline = VK_NULL_HANDLE;
        VkDescriptorSet set = VK_NULL_HANDLE;
    };
    struct HeapInfo {
        uint64_t size = 0;
        bool device_local = false;
        bool has_usage = false;
        uint64_t usage = 0;
        uint64_t budget = 0;
    };

    void load_api_and_device(const InputData& in);
    void create_command_resources();
    uint32_t find_memory_type(uint32_t type_bits,
                              VkMemoryPropertyFlags required) const;
    size_t create_buffer(uint64_t requested_bytes, VkBufferUsageFlags usage,
                         VkMemoryPropertyFlags memory_flags,
                         const std::string& purpose);
    void map_upload_staging(size_t buffer_index, size_t total, size_t off_coeffs,
                            size_t off_frame, size_t off_oldacc,
                            const InputData& in);
    std::vector<uint32_t> load_spirv(const std::string& path) const;
    size_t create_pipeline(const std::string& spv_path, uint32_t binding_count,
                           uint32_t push_size, bool fused_fma);
    void create_descriptor_pool();
    void allocate_descriptor_set(size_t pipeline_index);
    void bind_descriptors(size_t pipeline_index,
                          const std::vector<size_t>& buffer_indices);
    void collect_heaps();
    void write_stats(const Args& args, const InputData& in) const;
    void cmd_barrier(VkPipelineStageFlags src_stage, VkAccessFlags src_access,
                     VkPipelineStageFlags dst_stage, VkAccessFlags dst_access);
    void cmd_dispatch(size_t pipeline_index, const void* push_data,
                      uint32_t push_size, uint32_t invocations);

    LibHandle lib_ = nullptr;
    VulkanApi api_;
    bool api_loaded_ = false;
    VkInstance instance_ = VK_NULL_HANDLE;
    VkPhysicalDevice physical_ = VK_NULL_HANDLE;
    VkPhysicalDeviceProperties phys_props_{};
    VkPhysicalDeviceMemoryProperties mem_props_{};
    uint32_t queue_family_ = 0xFFFFFFFFu;
    VkDevice device_ = VK_NULL_HANDLE;
    VkQueue queue_ = VK_NULL_HANDLE;
    VkCommandPool cmd_pool_ = VK_NULL_HANDLE;
    VkCommandBuffer cmd_ = VK_NULL_HANDLE;
    VkFence fence_ = VK_NULL_HANDLE;
    VkDescriptorPool desc_pool_ = VK_NULL_HANDLE;
    std::vector<Pipeline> pipelines_;
    std::deque<GpuBuffer> buffers_;
    std::vector<AllocRecord> allocations_;
    uint64_t active_bytes_ = 0;
    uint64_t peak_bytes_ = 0;
    uint64_t active_local_bytes_ = 0;
    uint64_t peak_local_bytes_ = 0;
    bool memory_budget_enabled_ = false;
    bool heap_usage_supported_ = false;
    std::vector<HeapInfo> heaps_;
    uint32_t memory_type_device_local_ = 0xFFFFFFFFu;
    uint32_t memory_type_staging_ = 0xFFFFFFFFu;
    double elapsed_ms_ = 0.0;
    uint32_t command_count_ = 0;
    uint32_t barrier_count_ = 0;
    uint32_t submission_count_ = 0;
    bool gpu_wait_failed_ = false;
    size_t buf_coeffs_ = 0;
    size_t buf_frame_ = 0;
    size_t buf_oldacc_ = 0;
    size_t buf_horizontal_ = 0;
    size_t buf_output_ = 0;
    size_t buf_strip_ = 0;
    size_t buf_checkpoints_ = 0;
    size_t buf_bottom_ = 0;
    size_t buf_carry_slot_ = 0;
    size_t buf_upload_ = 0;
    size_t buf_readback_ = 0;
    size_t h_pipe_ = 0;
    size_t v_pipe_ = 0;
    size_t f_pipe_ = 0;
};

Prototype::~Prototype() {
    if (gpu_wait_failed_) {
        // Bounded-failure path: do not block in driver teardown after a fence
        // timeout.  Process exit reclaims the loader/device objects.
        return;
    }
    if (device_ != VK_NULL_HANDLE && api_loaded_) {
        if (!gpu_wait_failed_ && queue_ != VK_NULL_HANDLE &&
            api_.vkQueueWaitIdle) {
            (void)api_.vkQueueWaitIdle(queue_);
        }
        for (Pipeline& p : pipelines_) {
            if (p.pipeline) api_.vkDestroyPipeline(device_, p.pipeline, nullptr);
            if (p.layout) api_.vkDestroyPipelineLayout(device_, p.layout, nullptr);
        }
        if (desc_pool_) {
            api_.vkDestroyDescriptorPool(device_, desc_pool_, nullptr);
        }
        for (Pipeline& p : pipelines_) {
            if (p.dsl) {
                api_.vkDestroyDescriptorSetLayout(device_, p.dsl, nullptr);
            }
        }
        if (fence_) api_.vkDestroyFence(device_, fence_, nullptr);
        if (cmd_pool_) {
            api_.vkDestroyCommandPool(device_, cmd_pool_, nullptr);
        }
        for (GpuBuffer& b : buffers_) {
            if (b.buffer) api_.vkDestroyBuffer(device_, b.buffer, nullptr);
            if (b.memory) {
                api_.vkFreeMemory(device_, b.memory, nullptr);
                if (active_bytes_ >= b.allocated) {
                    active_bytes_ -= b.allocated;
                }
                if (b.device_local && active_local_bytes_ >= b.allocated) {
                    active_local_bytes_ -= b.allocated;
                }
            }
        }
        api_.vkDestroyDevice(device_, nullptr);
    }
    if (instance_ != VK_NULL_HANDLE && api_loaded_) {
        api_.vkDestroyInstance(instance_, nullptr);
    }
    if (lib_) unload_vulkan_library(lib_);
}

void Prototype::load_api_and_device(const InputData& /*in*/) {
    lib_ = load_vulkan_library();
    if (!lib_) {
        throw std::runtime_error("cannot load Vulkan loader (vulkan-1.dll / libvulkan.so.1)");
    }
    api_.load(lib_);
    api_loaded_ = true;
    uint32_t loader_version = 0;
    check_vk(api_.vkEnumerateInstanceVersion(&loader_version),
             "vkEnumerateInstanceVersion");
    if (!version_at_least(loader_version, 1u, 1u)) {
        throw std::runtime_error("Vulkan 1.1 loader required");
    }
    VkApplicationInfo app{};
    app.sType = VK_STRUCTURE_TYPE_APPLICATION_INFO;
    app.pApplicationName = "iir12_vulkan";
    app.applicationVersion = 1u;
    app.pEngineName = "iir12_standalone";
    app.engineVersion = 1u;
    app.apiVersion = VK_API_VERSION_1_1;
    VkInstanceCreateInfo ici{};
    ici.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO;
    ici.pApplicationInfo = &app;
    check_vk(api_.vkCreateInstance(&ici, nullptr, &instance_),
             "vkCreateInstance");
    uint32_t dev_count = 0;
    check_vk(api_.vkEnumeratePhysicalDevices(instance_, &dev_count, nullptr),
             "vkEnumeratePhysicalDevices");
    if (dev_count == 0u) {
        throw std::runtime_error("no Vulkan physical device");
    }
    std::vector<VkPhysicalDevice> devices(dev_count);
    check_vk(api_.vkEnumeratePhysicalDevices(instance_, &dev_count,
                                             devices.data()),
             "vkEnumeratePhysicalDevices");
    int selected = -1;
    int candidates = 0;
    VkPhysicalDeviceProperties selected_props{};
    uint32_t selected_family = 0xFFFFFFFFu;
    for (uint32_t i = 0; i < dev_count; ++i) {
        VkPhysicalDeviceProperties props{};
        api_.vkGetPhysicalDeviceProperties(devices[i], &props);
        if (props.vendorID != kNvidiaVendorId) continue;
        if (!version_at_least(props.apiVersion, 1u, 1u)) continue;
        uint32_t qcount = 0;
        api_.vkGetPhysicalDeviceQueueFamilyProperties(devices[i], &qcount,
                                                       nullptr);
        if (qcount == 0u) continue;
        std::vector<VkQueueFamilyProperties> qprops(qcount);
        api_.vkGetPhysicalDeviceQueueFamilyProperties(devices[i], &qcount,
                                                       qprops.data());
        uint32_t family = 0xFFFFFFFFu;
        for (uint32_t q = 0; q < qcount; ++q) {
            if (qprops[q].queueCount > 0u &&
                (qprops[q].queueFlags & VK_QUEUE_COMPUTE_BIT) != 0u) {
                family = q;
                break;
            }
        }
        if (family == 0xFFFFFFFFu) continue;
        ++candidates;
        selected = static_cast<int>(i);
        selected_props = props;
        selected_family = family;
        if (candidates > 1) {
            throw std::runtime_error(
                "expected exactly one NVIDIA compute adapter, found multiple");
        }
    }
    if (candidates == 0) {
        throw std::runtime_error(
            "no compatible Vulkan 1.1 NVIDIA compute adapter found");
    }
    (void)selected;
    physical_ = devices[static_cast<size_t>(selected)];
    phys_props_ = selected_props;
    queue_family_ = selected_family;

    uint32_t ext_count = 0;
    VkResult er = api_.vkEnumerateDeviceExtensionProperties(
        physical_, nullptr, &ext_count, nullptr);
    if (er != VK_SUCCESS && er != VK_INCOMPLETE) {
        check_vk(er, "vkEnumerateDeviceExtensionProperties");
    }
    bool has_memory_budget = false;
    if (ext_count > 0u) {
        std::vector<VkExtensionProperties> exts(ext_count);
        for (int attempt = 0; attempt < 4; ++attempt) {
            er = api_.vkEnumerateDeviceExtensionProperties(
                physical_, nullptr, &ext_count, exts.data());
            if (er == VK_SUCCESS) break;
            if (er != VK_INCOMPLETE) {
                check_vk(er, "vkEnumerateDeviceExtensionProperties");
            }
            exts.resize(ext_count);
        }
        if (er != VK_SUCCESS) {
            check_vk(er, "vkEnumerateDeviceExtensionProperties");
        }
        for (const auto& ext : exts) {
            if (std::strcmp(ext.extensionName, "VK_EXT_memory_budget") == 0) {
                has_memory_budget = true;
                break;
            }
        }
    }
    bool can_query_budget = false;
#ifdef VK_EXT_memory_budget
    can_query_budget = true;
#endif
    memory_budget_enabled_ = has_memory_budget && can_query_budget;
    const char* ext_name = "VK_EXT_memory_budget";
    float priority = 1.0f;
    VkDeviceQueueCreateInfo qci{};
    qci.sType = VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO;
    qci.queueFamilyIndex = queue_family_;
    qci.queueCount = 1u;
    qci.pQueuePriorities = &priority;
    VkDeviceCreateInfo dci{};
    dci.sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO;
    dci.queueCreateInfoCount = 1u;
    dci.pQueueCreateInfos = &qci;
    if (memory_budget_enabled_) {
        dci.enabledExtensionCount = 1u;
        dci.ppEnabledExtensionNames = &ext_name;
    }
    check_vk(api_.vkCreateDevice(physical_, &dci, nullptr, &device_),
             "vkCreateDevice");
    api_.vkGetDeviceQueue(device_, queue_family_, 0u, &queue_);
    if (queue_ == VK_NULL_HANDLE) {
        throw std::runtime_error("failed to get compute queue");
    }
    api_.vkGetPhysicalDeviceMemoryProperties(physical_, &mem_props_);
    uint32_t all_bits = (mem_props_.memoryTypeCount >= 32u)
        ? 0xFFFFFFFFu : ((1u << mem_props_.memoryTypeCount) - 1u);
    memory_type_device_local_ = find_memory_type(
        all_bits, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT);
    memory_type_staging_ = find_memory_type(
        all_bits,
        VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT |
        VK_MEMORY_PROPERTY_HOST_COHERENT_BIT);
}

uint32_t Prototype::find_memory_type(
    uint32_t type_bits, VkMemoryPropertyFlags required) const {
    for (uint32_t i = 0; i < mem_props_.memoryTypeCount; ++i) {
        if ((type_bits & (1u << i)) == 0u) continue;
        if ((mem_props_.memoryTypes[i].propertyFlags & required) == required) {
            return i;
        }
    }
    throw std::runtime_error("no suitable Vulkan memory type");
}

void Prototype::create_command_resources() {
    VkCommandPoolCreateInfo cpci{};
    cpci.sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO;
    cpci.queueFamilyIndex = queue_family_;
    cpci.flags = 0u;
    check_vk(api_.vkCreateCommandPool(device_, &cpci, nullptr, &cmd_pool_),
             "vkCreateCommandPool");
    VkCommandBufferAllocateInfo cbai{};
    cbai.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO;
    cbai.commandPool = cmd_pool_;
    cbai.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
    cbai.commandBufferCount = 1u;
    check_vk(api_.vkAllocateCommandBuffers(device_, &cbai, &cmd_),
             "vkAllocateCommandBuffers");
    VkFenceCreateInfo fci{};
    fci.sType = VK_STRUCTURE_TYPE_FENCE_CREATE_INFO;
    fci.flags = 0u;
    check_vk(api_.vkCreateFence(device_, &fci, nullptr, &fence_),
             "vkCreateFence");
}

size_t Prototype::create_buffer(uint64_t requested_bytes,
                                VkBufferUsageFlags usage,
                                VkMemoryPropertyFlags memory_flags,
                                const std::string& purpose) {
    VkDeviceSize size = static_cast<VkDeviceSize>(
        std::max<uint64_t>(requested_bytes, 16ULL));
    VkBufferCreateInfo bci{};
    bci.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO;
    bci.size = size;
    bci.usage = usage;
    bci.sharingMode = VK_SHARING_MODE_EXCLUSIVE;
    GpuBuffer gpu;
    gpu.requested = requested_bytes;
    gpu.purpose = purpose;
    check_vk(api_.vkCreateBuffer(device_, &bci, nullptr, &gpu.buffer),
             "vkCreateBuffer");
    VkMemoryRequirements req{};
    api_.vkGetBufferMemoryRequirements(device_, gpu.buffer, &req);
    uint32_t type_index = find_memory_type(req.memoryTypeBits, memory_flags);
    VkMemoryAllocateInfo mai{};
    mai.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO;
    mai.allocationSize = req.size;
    mai.memoryTypeIndex = type_index;
    VkResult alloc_result =
        api_.vkAllocateMemory(device_, &mai, nullptr, &gpu.memory);
    if (alloc_result != VK_SUCCESS) {
        api_.vkDestroyBuffer(device_, gpu.buffer, nullptr);
        check_vk(alloc_result, "vkAllocateMemory");
    }
    gpu.allocated = static_cast<uint64_t>(req.size);
    gpu.memory_type = type_index;
    gpu.heap_index = mem_props_.memoryTypes[type_index].heapIndex;
    gpu.device_local =
        (mem_props_.memoryTypes[type_index].propertyFlags &
         VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT) != 0u;
    active_bytes_ += gpu.allocated;
    if (active_bytes_ > peak_bytes_) peak_bytes_ = active_bytes_;
    if (gpu.device_local) {
        active_local_bytes_ += gpu.allocated;
        if (active_local_bytes_ > peak_local_bytes_) {
            peak_local_bytes_ = active_local_bytes_;
        }
    }
    AllocRecord rec;
    rec.purpose = purpose;
    rec.requested = requested_bytes;
    rec.allocated = gpu.allocated;
    rec.memory_type = type_index;
    rec.heap_index = gpu.heap_index;
    rec.device_local = gpu.device_local;
    rec.active_bytes_after = active_bytes_;
    rec.peak_bytes_after = peak_bytes_;
    rec.active_local_after = active_local_bytes_;
    rec.peak_local_after = peak_local_bytes_;
    allocations_.push_back(rec);
    size_t index = buffers_.size();
    buffers_.push_back(gpu);
    check_vk(api_.vkBindBufferMemory(device_, buffers_.back().buffer,
                                     buffers_.back().memory, 0u),
             "vkBindBufferMemory");
    return index;
}

void Prototype::map_upload_staging(size_t buffer_index, size_t total,
                                   size_t off_coeffs, size_t off_frame,
                                   size_t off_oldacc, const InputData& in) {
    void* mapped = nullptr;
    check_vk(api_.vkMapMemory(device_, buffers_[buffer_index].memory, 0u,
                              buffers_[buffer_index].allocated, 0u, &mapped),
             "vkMapMemory(upload)");
    uint8_t* base = static_cast<uint8_t*>(mapped);
    std::memcpy(base + off_coeffs, in.coefficients,
                sizeof(in.coefficients));
    std::memcpy(base + off_frame, in.frame.data(),
                in.frame.size() * sizeof(float));
    std::memcpy(base + off_oldacc, in.old_acc.data(),
                in.old_acc.size() * sizeof(float));
    (void)total;
    api_.vkUnmapMemory(device_, buffers_[buffer_index].memory);
}

std::vector<uint32_t> Prototype::load_spirv(const std::string& path) const {
    std::vector<uint8_t> bytes = read_binary_file(path, 16ULL * 1024ULL * 1024ULL);
    if (bytes.empty() || (bytes.size() % 4u) != 0u) {
        throw std::runtime_error("invalid SPIR-V file: " + path);
    }
    if (read_u32_le(bytes.data()) != 0x07230203u) {
        throw std::runtime_error("bad SPIR-V magic: " + path);
    }
    std::vector<uint32_t> words(bytes.size() / 4u);
    for (size_t i = 0; i < words.size(); ++i) {
        words[i] = read_u32_le(bytes.data() + i * 4u);
    }
    return words;
}

size_t Prototype::create_pipeline(const std::string& spv_path,
                                  uint32_t binding_count, uint32_t push_size,
                                  bool fused_fma) {
    pipelines_.push_back(Pipeline{});
    size_t index = pipelines_.size() - 1u;
    Pipeline& p = pipelines_[index];
    std::vector<VkDescriptorSetLayoutBinding> bindings(binding_count);
    for (uint32_t i = 0; i < binding_count; ++i) {
        bindings[i].binding = i;
        bindings[i].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
        bindings[i].descriptorCount = 1u;
        bindings[i].stageFlags = VK_SHADER_STAGE_COMPUTE_BIT;
        bindings[i].pImmutableSamplers = nullptr;
    }
    VkDescriptorSetLayoutCreateInfo dslci{};
    dslci.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO;
    dslci.bindingCount = binding_count;
    dslci.pBindings = bindings.data();
    check_vk(api_.vkCreateDescriptorSetLayout(device_, &dslci, nullptr,
                                              &p.dsl),
             "vkCreateDescriptorSetLayout");
    VkPushConstantRange range{};
    range.stageFlags = VK_SHADER_STAGE_COMPUTE_BIT;
    range.offset = 0u;
    range.size = push_size;
    VkPipelineLayoutCreateInfo plci{};
    plci.sType = VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO;
    plci.setLayoutCount = 1u;
    plci.pSetLayouts = &p.dsl;
    plci.pushConstantRangeCount = 1u;
    plci.pPushConstantRanges = &range;
    check_vk(api_.vkCreatePipelineLayout(device_, &plci, nullptr, &p.layout),
             "vkCreatePipelineLayout");
    std::vector<uint32_t> words = load_spirv(spv_path);
    VkShaderModuleCreateInfo smci{};
    smci.sType = VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO;
    smci.codeSize = words.size() * sizeof(uint32_t);
    smci.pCode = words.data();
    VkShaderModule module = VK_NULL_HANDLE;
    check_vk(api_.vkCreateShaderModule(device_, &smci, nullptr, &module),
             "vkCreateShaderModule");
    const VkBool32 fused = fused_fma ? VK_TRUE : VK_FALSE;
    VkSpecializationMapEntry spec_entry{};
    spec_entry.constantID = 0u;
    spec_entry.offset = 0u;
    spec_entry.size = sizeof(VkBool32);
    VkSpecializationInfo spec{};
    spec.mapEntryCount = 1u;
    spec.pMapEntries = &spec_entry;
    spec.dataSize = sizeof(VkBool32);
    spec.pData = &fused;
    VkPipelineShaderStageCreateInfo stage{};
    stage.sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
    stage.stage = VK_SHADER_STAGE_COMPUTE_BIT;
    stage.module = module;
    stage.pName = "main";
    stage.pSpecializationInfo = &spec;
    VkComputePipelineCreateInfo pci{};
    pci.sType = VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO;
    pci.stage = stage;
    pci.layout = p.layout;
    VkPipeline pipeline = VK_NULL_HANDLE;
    VkResult pr = api_.vkCreateComputePipelines(
        device_, VK_NULL_HANDLE, 1u, &pci, nullptr, &pipeline);
    api_.vkDestroyShaderModule(device_, module, nullptr);
    check_vk(pr, "vkCreateComputePipelines");
    p.pipeline = pipeline;
    return index;
}

void Prototype::create_descriptor_pool() {
    VkDescriptorPoolSize pool_size{};
    pool_size.type = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
    pool_size.descriptorCount = 32u;
    VkDescriptorPoolCreateInfo dpci{};
    dpci.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO;
    dpci.maxSets = 4u;
    dpci.poolSizeCount = 1u;
    dpci.pPoolSizes = &pool_size;
    check_vk(api_.vkCreateDescriptorPool(device_, &dpci, nullptr, &desc_pool_),
             "vkCreateDescriptorPool");
}

void Prototype::allocate_descriptor_set(size_t pipeline_index) {
    Pipeline& p = pipelines_[pipeline_index];
    VkDescriptorSetAllocateInfo ai{};
    ai.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO;
    ai.descriptorPool = desc_pool_;
    ai.descriptorSetCount = 1u;
    ai.pSetLayouts = &p.dsl;
    check_vk(api_.vkAllocateDescriptorSets(device_, &ai, &p.set),
             "vkAllocateDescriptorSets");
}

void Prototype::bind_descriptors(size_t pipeline_index,
                                 const std::vector<size_t>& buffer_indices) {
    Pipeline& p = pipelines_[pipeline_index];
    std::vector<VkDescriptorBufferInfo> infos(buffer_indices.size());
    std::vector<VkWriteDescriptorSet> writes(buffer_indices.size());
    for (size_t i = 0; i < buffer_indices.size(); ++i) {
        infos[i].buffer = buffers_[buffer_indices[i]].buffer;
        infos[i].offset = 0u;
        infos[i].range = VK_WHOLE_SIZE;
        writes[i].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
        writes[i].dstSet = p.set;
        writes[i].dstBinding = static_cast<uint32_t>(i);
        writes[i].dstArrayElement = 0u;
        writes[i].descriptorCount = 1u;
        writes[i].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
        writes[i].pImageInfo = nullptr;
        writes[i].pBufferInfo = &infos[i];
        writes[i].pTexelBufferView = nullptr;
    }
    api_.vkUpdateDescriptorSets(device_, static_cast<uint32_t>(writes.size()),
                                writes.data(), 0u, nullptr);
}

void Prototype::cmd_barrier(VkPipelineStageFlags src_stage,
                            VkAccessFlags src_access,
                            VkPipelineStageFlags dst_stage,
                            VkAccessFlags dst_access) {
    VkMemoryBarrier mb{};
    mb.sType = VK_STRUCTURE_TYPE_MEMORY_BARRIER;
    mb.srcAccessMask = src_access;
    mb.dstAccessMask = dst_access;
    api_.vkCmdPipelineBarrier(cmd_, src_stage, dst_stage, 0u,
                              1u, &mb, 0u, nullptr, 0u, nullptr);
    ++barrier_count_;
}

void Prototype::cmd_dispatch(size_t pipeline_index, const void* push_data,
                             uint32_t push_size, uint32_t invocations) {
    Pipeline& p = pipelines_[pipeline_index];
    uint32_t groups = (invocations + kWorkgroupSize - 1u) / kWorkgroupSize;
    api_.vkCmdBindPipeline(cmd_, VK_PIPELINE_BIND_POINT_COMPUTE, p.pipeline);
    api_.vkCmdBindDescriptorSets(cmd_, VK_PIPELINE_BIND_POINT_COMPUTE, p.layout,
                                 0u, 1u, &p.set, 0u, nullptr);
    api_.vkCmdPushConstants(cmd_, p.layout, VK_SHADER_STAGE_COMPUTE_BIT,
                            0u, push_size, push_data);
    api_.vkCmdDispatch(cmd_, groups, 1u, 1u);
    ++command_count_;
}

void Prototype::collect_heaps() {
    // Snapshot read point: called after queue drain/readback and before
    // resource destruction.  heapUsage is instantaneous, not a peak value.
    heaps_.clear();
    heap_usage_supported_ = false;
    uint32_t count = std::min<uint32_t>(
        mem_props_.memoryHeapCount, static_cast<uint32_t>(VK_MAX_MEMORY_HEAPS));
    for (uint32_t i = 0; i < count; ++i) {
        HeapInfo info;
        info.size = static_cast<uint64_t>(mem_props_.memoryHeaps[i].size);
        info.device_local =
            (mem_props_.memoryHeaps[i].flags &
             VK_MEMORY_HEAP_DEVICE_LOCAL_BIT) != 0u;
        heaps_.push_back(info);
    }
#ifdef VK_EXT_memory_budget
    if (memory_budget_enabled_ && api_.vkGetPhysicalDeviceMemoryProperties2) {
        VkPhysicalDeviceMemoryProperties2 props2{};
        props2.sType =
            VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MEMORY_PROPERTIES_2;
        VkPhysicalDeviceMemoryBudgetPropertiesEXT budget{};
        budget.sType =
            VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MEMORY_BUDGET_PROPERTIES_EXT;
        props2.pNext = &budget;
        api_.vkGetPhysicalDeviceMemoryProperties2(physical_, &props2);
        heap_usage_supported_ = true;
        for (uint32_t i = 0; i < heaps_.size(); ++i) {
            heaps_[i].has_usage = true;
            heaps_[i].usage = budget.heapUsage[i];
            heaps_[i].budget = budget.heapBudget[i];
        }
    }
#endif
}

void Prototype::write_stats(const Args& args, const InputData& in) const {
    if (args.stats.empty()) return;
    std::ofstream out(args.stats, std::ios::binary | std::ios::trunc);
    if (!out) {
        throw std::runtime_error("cannot open stats file: " + args.stats);
    }
    out << "{\n";
    out << "  \"result\": \"ok\",\n";
    out << "  \"mode\": \"" << args.mode << "\",\n";
    out << "  \"input_file\": \"" << json_escape(args.input) << "\",\n";
    out << "  \"output_file\": \"" << json_escape(args.output) << "\",\n";
    out << "  \"width\": " << in.width << ",\n";
    out << "  \"height\": " << in.height << ",\n";
    out << "  \"strip_rows\": " << in.strip_rows << ",\n";
    out << "  \"strip_count\": " << in.strip_count << ",\n";
    out << "  \"lines\": " << in.lines << ",\n";
    out << "  \"active_mask\": " << in.active_mask << ",\n";
    out << "  \"fused_fma\": " << (in.fused_fma ? "true" : "false") << ",\n";
    out << "  \"input_format\": \"IIR10IN1\",\n";
    out << "  \"output_format\": \"raw_f32_le\",\n";
    out << "  \"output_count\": " << in.frame.size() << ",\n";
    out << "  \"output_bytes\": "
        << (in.frame.size() * sizeof(float)) << ",\n";
    out << "  \"commands\": " << command_count_ << ",\n";
    out << "  \"barriers\": " << barrier_count_ << ",\n";
    out << "  \"submissions\": " << submission_count_ << ",\n";
    out << "  \"verification_surface\": \"none\",\n";
    out << "  \"device_name\": \"" << json_escape(phys_props_.deviceName)
        << "\",\n";
    out << "  \"vendor_id\": " << phys_props_.vendorID << ",\n";
    out << "  \"api_version\": " << phys_props_.apiVersion << ",\n";
    out << "  \"queue_family_index\": " << queue_family_ << ",\n";
    out << "  \"memory_type_device_local\": "
        << memory_type_device_local_ << ",\n";
    out << "  \"memory_type_staging\": " << memory_type_staging_ << ",\n";
    out << "  \"device_memory_peak_bytes\": " << peak_bytes_ << ",\n";
    out << "  \"device_local_peak_bytes\": " << peak_local_bytes_ << ",\n";
    out << "  \"allocation_count\": " << allocations_.size() << ",\n";
    out << "  \"allocs\": [\n";
    for (size_t i = 0; i < allocations_.size(); ++i) {
        const AllocRecord& a = allocations_[i];
        out << "    {\"purpose\": \"" << json_escape(a.purpose)
            << "\", \"requested_bytes\": " << a.requested
            << ", \"allocation_bytes\": " << a.allocated
            << ", \"memory_type_index\": " << a.memory_type
            << ", \"heap_index\": " << a.heap_index
            << ", \"device_local\": " << (a.device_local ? "true" : "false")
            << ", \"active_bytes_after\": " << a.active_bytes_after
            << ", \"peak_bytes_after\": " << a.peak_bytes_after
            << ", \"active_local_after\": " << a.active_local_after
            << ", \"peak_local_after\": " << a.peak_local_after << "}"
            << (i + 1u < allocations_.size() ? "," : "") << "\n";
    }
    out << "  ],\n";
    out << "  \"heap_usage_supported\": "
        << (heap_usage_supported_ ? "true" : "false") << ",\n";
    out << "  \"heap_usage_is_peak\": false,\n";
    out << "  \"heap_usage_snapshot_note\": \"VK_EXT_memory_budget "
           "heapUsage is sampled in collect_heaps() after queue drain and "
           "readback and before resource destruction; it is a snapshot at "
           "that time, not a heap peak\",\n";
    out << "  \"memory_budget_extension_enabled\": "
        << (memory_budget_enabled_ ? "true" : "false") << ",\n";
    out << "  \"heaps\": [\n";
    for (size_t i = 0; i < heaps_.size(); ++i) {
        const HeapInfo& h = heaps_[i];
        out << "    {\"heap_index\": " << i
            << ", \"size_bytes\": " << h.size
            << ", \"device_local\": " << (h.device_local ? "true" : "false");
        if (h.has_usage) {
            out << ", \"heap_usage_bytes\": " << h.usage
                << ", \"heap_budget_bytes\": " << h.budget;
        } else {
            out << ", \"heap_usage_bytes\": null"
                << ", \"heap_budget_bytes\": null";
        }
        out << "}" << (i + 1u < heaps_.size() ? "," : "") << "\n";
    }
    out << "  ],\n";
    out << "  \"timing\": {\n";
    out << "    \"boundary\": \"host steady_clock from immediately before "
           "vkQueueSubmit to immediately after vkWaitForFences; "
           "includes GPU upload copies, all compute dispatches and final-"
           "output result copy; DIR10_READY/G and DIR10_DRAINED/X handshake "
           "waits, CPU map, finite validation, file writes and "
           "vkQueueWaitIdle drain are outside the timer\",\n";
    out << "    \"elapsed_ms\": " << elapsed_ms_ << "\n";
    out << "  }\n";
    out << "}\n";
    if (!out) {
        throw std::runtime_error("failed writing stats file: " + args.stats);
    }
}

void Prototype::execute(const Args& args, const InputData& in) {
    const bool full = (args.mode == "full");
    const bool stream = (args.mode == "stream");
    const bool fused = (args.mode == "fused");
    const bool strip_mode = stream || fused;
#if !defined(_WIN32)
    throw std::runtime_error(
        "controlled stdin handshake unsupported on non-Windows");
#endif
    if (fused && in.strip_rows > kMaxFusedRows) {
        throw std::runtime_error(
            "fused mode supports strip_rows <= 167 (local fstrip array)");
    }
    command_count_ = 0u;
    barrier_count_ = 0u;
    submission_count_ = 0u;
    load_api_and_device(in);
    create_command_resources();
    const size_t n_values = in.frame.size();
    const size_t lines = in.lines;
    const size_t state_floats = lines * 6u;
    const size_t state_count = strip_mode
        ? static_cast<size_t>(in.strip_count - 1u) * state_floats : 0u;
    const size_t n_bytes = n_values * sizeof(float);
    const size_t state_bytes = state_count * sizeof(float);
    const size_t bottom_bytes = lines * sizeof(float);
    const size_t strip_bytes =
        static_cast<size_t>(in.strip_rows) * in.width * 3u * sizeof(float);
    const VkBufferUsageFlags device_usage =
        VK_BUFFER_USAGE_STORAGE_BUFFER_BIT |
        VK_BUFFER_USAGE_TRANSFER_SRC_BIT |
        VK_BUFFER_USAGE_TRANSFER_DST_BIT;
    const VkMemoryPropertyFlags device_mem =
        VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT;
    const VkMemoryPropertyFlags staging_mem =
        VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT |
        VK_MEMORY_PROPERTY_HOST_COHERENT_BIT;

    const size_t up_off_coeffs = 0u;
    const size_t up_off_frame = align16(24u * sizeof(float));
    const size_t up_off_oldacc = align16(up_off_frame + n_bytes);
    const size_t up_total = align16(up_off_oldacc + n_bytes);

    const size_t rb_off_output = 0u;
    // F, S and fused download exactly the same final-output array only.
    const size_t rb_total = std::max<size_t>(align16(n_bytes), 16u);

    buf_coeffs_ = create_buffer(24u * sizeof(float), device_usage, device_mem,
                                "coeffs");
    buf_frame_ = create_buffer(n_bytes, device_usage, device_mem,
                               "input_frame");
    buf_oldacc_ = create_buffer(n_bytes, device_usage, device_mem,
                                "old_acc_inplace");
    if (full) {
        buf_horizontal_ = create_buffer(n_bytes, device_usage, device_mem,
                                        "horizontal_plane");
        buf_output_ = create_buffer(n_bytes, device_usage, device_mem,
                                    "output_plane");
    } else {
        buf_strip_ = create_buffer(strip_bytes, device_usage, device_mem,
                                   "strip_buffer");
        buf_checkpoints_ = create_buffer(state_bytes, device_usage, device_mem,
                                         "forward_checkpoints");
        buf_bottom_ = create_buffer(bottom_bytes, device_usage, device_mem,
                                    "bottom_forward");
        buf_carry_slot_ = create_buffer(lines * 6u * sizeof(float),
                                        device_usage, device_mem,
                                        "backward_carry_slot");
    }
    buf_upload_ = create_buffer(up_total, VK_BUFFER_USAGE_TRANSFER_SRC_BIT,
                                staging_mem, "staging_upload");
    buf_readback_ = create_buffer(rb_total, VK_BUFFER_USAGE_TRANSFER_DST_BIT,
                                  staging_mem, "staging_readback");

    std::string spv_dir = args.spv_dir;
    if (!spv_dir.empty() && spv_dir.back() != '/' && spv_dir.back() != '\\') {
        spv_dir.push_back('/');
    }
    if (full) {
        h_pipe_ = create_pipeline(spv_dir + "iir11_horizontal.spv", 3u,
                                  sizeof(HorizontalPC), in.fused_fma);
        v_pipe_ = create_pipeline(spv_dir + "iir11_vertical_full.spv", 4u,
                                  sizeof(VerticalFullPC), in.fused_fma);
    } else if (stream) {
        h_pipe_ = create_pipeline(spv_dir + "iir11_horizontal.spv", 3u,
                                  sizeof(HorizontalPC), in.fused_fma);
        v_pipe_ = create_pipeline(spv_dir + "iir11_vertical_stream.spv", 6u,
                                  sizeof(VerticalStreamPC), in.fused_fma);
    } else {
        // A2 phase 0 still uses the unchanged iir11 stream shader; B23 uses
        // the new same-column fused shader.
        h_pipe_ = create_pipeline(spv_dir + "iir11_horizontal.spv", 3u,
                                  sizeof(HorizontalPC), in.fused_fma);
        v_pipe_ = create_pipeline(spv_dir + "iir11_vertical_stream.spv", 6u,
                                  sizeof(VerticalStreamPC), in.fused_fma);
        f_pipe_ = create_pipeline(spv_dir + "iir12_vertical_fused.spv", 6u,
                                  sizeof(VerticalStreamPC), in.fused_fma);
    }
    create_descriptor_pool();
    allocate_descriptor_set(h_pipe_);
    allocate_descriptor_set(v_pipe_);
    if (fused) {
        allocate_descriptor_set(f_pipe_);
    }
    if (full) {
        bind_descriptors(h_pipe_, std::vector<size_t>{
            buf_coeffs_, buf_frame_, buf_horizontal_});
        bind_descriptors(v_pipe_, std::vector<size_t>{
            buf_coeffs_, buf_horizontal_, buf_output_, buf_oldacc_});
    } else {
        bind_descriptors(h_pipe_, std::vector<size_t>{
            buf_coeffs_, buf_frame_, buf_strip_});
        const std::vector<size_t> strip_bindings{
            buf_coeffs_, buf_strip_, buf_checkpoints_, buf_bottom_,
            buf_carry_slot_, buf_oldacc_};
        bind_descriptors(v_pipe_, strip_bindings);
        if (fused) {
            bind_descriptors(f_pipe_, strip_bindings);
        }
    }
    map_upload_staging(buf_upload_, up_total, up_off_coeffs, up_off_frame,
                       up_off_oldacc, in);

    VkCommandBufferBeginInfo begin_info{};
    begin_info.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO;
    begin_info.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
    check_vk(api_.vkBeginCommandBuffer(cmd_, &begin_info),
             "vkBeginCommandBuffer");
    auto copy_buffer = [&](size_t src_index, size_t src_offset,
                           size_t dst_index, size_t dst_offset, size_t bytes) {
        if (bytes == 0u) return;
        VkBufferCopy copy{};
        copy.srcOffset = static_cast<VkDeviceSize>(src_offset);
        copy.dstOffset = static_cast<VkDeviceSize>(dst_offset);
        copy.size = static_cast<VkDeviceSize>(bytes);
        api_.vkCmdCopyBuffer(cmd_, buffers_[src_index].buffer,
                             buffers_[dst_index].buffer, 1u, &copy);
    };
    copy_buffer(buf_upload_, up_off_coeffs, buf_coeffs_, 0u,
                24u * sizeof(float));
    copy_buffer(buf_upload_, up_off_frame, buf_frame_, 0u, n_bytes);
    copy_buffer(buf_upload_, up_off_oldacc, buf_oldacc_, 0u, n_bytes);
    cmd_barrier(VK_PIPELINE_STAGE_TRANSFER_BIT,
                VK_ACCESS_TRANSFER_WRITE_BIT,
                VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                VK_ACCESS_SHADER_READ_BIT | VK_ACCESS_SHADER_WRITE_BIT);
    const VkPipelineStageFlags compute_stage =
        VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT;
    const VkAccessFlags compute_access =
        VK_ACCESS_SHADER_READ_BIT | VK_ACCESS_SHADER_WRITE_BIT;
    if (full) {
        HorizontalPC hpc{in.width, in.height, 0u, in.height, 0u,
                         in.active_mask};
        cmd_dispatch(h_pipe_, &hpc, sizeof(hpc), in.height * 3u);
        cmd_barrier(compute_stage, compute_access,
                    compute_stage, compute_access);
        VerticalFullPC vpc{};
        vpc.width = in.width;
        vpc.height = in.height;
        vpc.active_mask = in.active_mask;
        vpc.weight[0] = in.weight[0];
        vpc.weight[1] = in.weight[1];
        vpc.weight[2] = in.weight[2];
        cmd_dispatch(v_pipe_, &vpc, sizeof(vpc), in.width * 3u);
        cmd_barrier(compute_stage, compute_access,
                    compute_stage, compute_access);
    } else if (stream) {
        const uint32_t strips = in.strip_count;
        for (uint32_t strip = 0u; strip < strips; ++strip) {
            uint32_t y0 = strip * in.strip_rows;
            uint32_t rows = std::min(in.strip_rows, in.height - y0);
            HorizontalPC hpc{in.width, in.height, y0, rows, 1u,
                             in.active_mask};
            cmd_dispatch(h_pipe_, &hpc, sizeof(hpc), rows * 3u);
            cmd_barrier(compute_stage, compute_access,
                        compute_stage, compute_access);
            VerticalStreamPC vpc{};
            vpc.width = in.width;
            vpc.height = in.height;
            vpc.strip_rows = in.strip_rows;
            vpc.rows = rows;
            vpc.strip_index = strip;
            vpc.strip_count = strips;
            vpc.phase = 0u;
            vpc.active_mask = in.active_mask;
            vpc.weight[0] = in.weight[0];
            vpc.weight[1] = in.weight[1];
            vpc.weight[2] = in.weight[2];
            cmd_dispatch(v_pipe_, &vpc, sizeof(vpc), in.width * 3u);
            cmd_barrier(compute_stage, compute_access,
                        compute_stage, compute_access);
        }
        for (int strip_i = static_cast<int>(strips) - 1; strip_i >= 0;
             --strip_i) {
            uint32_t strip = static_cast<uint32_t>(strip_i);
            uint32_t y0 = strip * in.strip_rows;
            uint32_t rows = std::min(in.strip_rows, in.height - y0);
            HorizontalPC hpc{in.width, in.height, y0, rows, 1u,
                             in.active_mask};
            cmd_dispatch(h_pipe_, &hpc, sizeof(hpc), rows * 3u);
            cmd_barrier(compute_stage, compute_access,
                        compute_stage, compute_access);
            VerticalStreamPC vpc{};
            vpc.width = in.width;
            vpc.height = in.height;
            vpc.strip_rows = in.strip_rows;
            vpc.rows = rows;
            vpc.strip_index = strip;
            vpc.strip_count = strips;
            vpc.active_mask = in.active_mask;
            vpc.weight[0] = in.weight[0];
            vpc.weight[1] = in.weight[1];
            vpc.weight[2] = in.weight[2];
            vpc.phase = 1u;
            cmd_dispatch(v_pipe_, &vpc, sizeof(vpc), in.width * 3u);
            cmd_barrier(compute_stage, compute_access,
                        compute_stage, compute_access);
            vpc.phase = 2u;
            cmd_dispatch(v_pipe_, &vpc, sizeof(vpc), in.width * 3u);
            cmd_barrier(compute_stage, compute_access,
                        compute_stage, compute_access);
        }
    } else {
        // Fused B2/B3 same-column plan: 4*N dispatches.
        // Top-down: A1 horizontal strip, A2 vertical forward checkpoint.
        // Bottom-up: B1 horizontal recompute, B23 fused forward+backward.
        const uint32_t strips = in.strip_count;
        for (uint32_t strip = 0u; strip < strips; ++strip) {
            uint32_t y0 = strip * in.strip_rows;
            uint32_t rows = std::min(in.strip_rows, in.height - y0);
            HorizontalPC hpc{in.width, in.height, y0, rows, 1u,
                             in.active_mask};
            cmd_dispatch(h_pipe_, &hpc, sizeof(hpc), rows * 3u);
            cmd_barrier(compute_stage, compute_access,
                        compute_stage, compute_access);
            VerticalStreamPC vpc{};
            vpc.width = in.width;
            vpc.height = in.height;
            vpc.strip_rows = in.strip_rows;
            vpc.rows = rows;
            vpc.strip_index = strip;
            vpc.strip_count = strips;
            vpc.phase = 0u;  // A2 checkpoint pass
            vpc.active_mask = in.active_mask;
            vpc.weight[0] = in.weight[0];
            vpc.weight[1] = in.weight[1];
            vpc.weight[2] = in.weight[2];
            cmd_dispatch(v_pipe_, &vpc, sizeof(vpc), in.width * 3u);
            cmd_barrier(compute_stage, compute_access,
                        compute_stage, compute_access);
        }
        for (int strip_i = static_cast<int>(strips) - 1; strip_i >= 0;
             --strip_i) {
            uint32_t strip = static_cast<uint32_t>(strip_i);
            uint32_t y0 = strip * in.strip_rows;
            uint32_t rows = std::min(in.strip_rows, in.height - y0);
            HorizontalPC hpc{in.width, in.height, y0, rows, 1u,
                             in.active_mask};
            cmd_dispatch(h_pipe_, &hpc, sizeof(hpc), rows * 3u);
            cmd_barrier(compute_stage, compute_access,
                        compute_stage, compute_access);
            VerticalStreamPC vpc{};
            vpc.width = in.width;
            vpc.height = in.height;
            vpc.strip_rows = in.strip_rows;
            vpc.rows = rows;
            vpc.strip_index = strip;
            vpc.strip_count = strips;
            vpc.phase = 0u;  // unused by iir12_vertical_fused.comp
            vpc.active_mask = in.active_mask;
            vpc.weight[0] = in.weight[0];
            vpc.weight[1] = in.weight[1];
            vpc.weight[2] = in.weight[2];
            cmd_dispatch(f_pipe_, &vpc, sizeof(vpc), in.width * 3u);
            cmd_barrier(compute_stage, compute_access,
                        compute_stage, compute_access);
        }
    }
    cmd_barrier(VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                VK_ACCESS_SHADER_WRITE_BIT,
                VK_PIPELINE_STAGE_TRANSFER_BIT,
                VK_ACCESS_TRANSFER_READ_BIT);
    copy_buffer(full ? buf_output_ : buf_oldacc_, 0u, buf_readback_,
                rb_off_output, n_bytes);
    cmd_barrier(VK_PIPELINE_STAGE_TRANSFER_BIT,
                VK_ACCESS_TRANSFER_WRITE_BIT,
                VK_PIPELINE_STAGE_HOST_BIT,
                VK_ACCESS_HOST_READ_BIT);
    check_vk(api_.vkEndCommandBuffer(cmd_), "vkEndCommandBuffer");
    const uint32_t expected_commands = full
        ? 2u
        : (stream ? 5u * in.strip_count : 4u * in.strip_count);
    const uint32_t expected_barriers = expected_commands + 3u;
    if (command_count_ != expected_commands ||
        barrier_count_ != expected_barriers ||
        submission_count_ != 0u) {
        throw std::runtime_error(
            "recorded command/barrier/submission accounting mismatch");
    }

    VkSubmitInfo submit{};
    submit.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO;
    submit.commandBufferCount = 1u;
    submit.pCommandBuffers = &cmd_;
    // Parent registration: resources are allocated and the command buffer is
    // recorded, but no GPU submission has happened yet.  Wait (bounded 30 s)
    // for the parent's single-byte 'G' before submitting.
    std::fprintf(stdout, "DIR10_READY\n");
    std::fflush(stdout);
    wait_for_stdin_byte('G', "DIR10_READY");
    const auto t0 = std::chrono::steady_clock::now();
    check_vk(api_.vkQueueSubmit(queue_, 1u, &submit, fence_),
             "vkQueueSubmit");
    ++submission_count_;
    if (submission_count_ != 1u ||
        command_count_ != expected_commands ||
        barrier_count_ != expected_barriers) {
        throw std::runtime_error("submission accounting mismatch");
    }
    VkResult wait_result = api_.vkWaitForFences(
        device_, 1u, &fence_, VK_TRUE, kFenceWaitNs);
    if (wait_result != VK_SUCCESS) {
        gpu_wait_failed_ = true;
    }
    check_vk(wait_result, "vkWaitForFences");
    const auto t1 = std::chrono::steady_clock::now();
    elapsed_ms_ =
        std::chrono::duration<double, std::milli>(t1 - t0).count();
    check_vk(api_.vkQueueWaitIdle(queue_), "vkQueueWaitIdle");

    void* mapped = nullptr;
    check_vk(api_.vkMapMemory(device_, buffers_[buf_readback_].memory, 0u,
                              buffers_[buf_readback_].allocated, 0u, &mapped),
             "vkMapMemory(readback)");
    const uint8_t* rb = static_cast<const uint8_t*>(mapped);
    auto read_floats = [&](size_t offset, size_t count) {
        std::vector<float> values(count);
        if (count > 0u) {
            std::memcpy(values.data(), rb + offset,
                        count * sizeof(float));
        }
        return values;
    };
    OutputData out;
    out.mode = full ? 0u : (stream ? 1u : 2u);
    out.output = read_floats(rb_off_output, n_values);
    api_.vkUnmapMemory(device_, buffers_[buf_readback_].memory);
    if (!all_finite(out.output)) {
        throw std::runtime_error(
            "non-finite result from GPU (overflow or invalid arithmetic)");
    }
    write_output_file(args.output, in, out);
    collect_heaps();
    write_stats(args, in);
    // Submission, drain, readback and stats are complete, but all Vulkan
    // resources are still alive.  Wait (bounded 30 s) for the parent's 'X'
    // before returning, which is what triggers resource destruction.
    std::fprintf(stdout, "DIR10_DRAINED\n");
    std::fflush(stdout);
    wait_for_stdin_byte('X', "DIR10_DRAINED");
    std::printf(
        "iir12_vulkan mode=%s width=%u height=%u strips=%u "
        "peak_bytes=%llu local_peak_bytes=%llu heap_usage_supported=%s "
        "elapsed_ms=%.3f\n",
        args.mode.c_str(), in.width, in.height, in.strip_count,
        static_cast<unsigned long long>(peak_bytes_),
        static_cast<unsigned long long>(peak_local_bytes_),
        heap_usage_supported_ ? "true" : "false", elapsed_ms_);
}

}  // namespace

int main(int argc, char** argv) {
    if (argc == 2 && (std::strcmp(argv[1], "-h") == 0 ||
                      std::strcmp(argv[1], "--help") == 0)) {
        print_usage();
        return 0;
    }
    try {
        Args args = parse_args(argc, argv);
        InputData in = load_input(args.input);
        Prototype proto;
        proto.execute(args, in);
        return 0;
    } catch (const std::exception& e) {
        std::fprintf(stderr, "iir12_vulkan: error: %s\n", e.what());
        return 1;
    }
}
