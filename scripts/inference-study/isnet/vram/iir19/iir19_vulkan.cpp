// DIR-19 fixed-VRAM-budget tiled residency IIR Vulkan prototype.
//
// Reuses the protected host protocol/ABI shape: dynamic Vulkan loader,
// IIR10IN1 input wire, raw little-endian f32 final-output wire, strict
// DIR10_READY/G and DIR10_DRAINED/X pipe handshake, exclusive checked output
// and required stats writes, and the same modes/tiers/tile geometry as
// DIR-19: exact/reset-x/reset-y on 37x341 and 512x512, tile_x 12, tile_y 85.
//
// Budget residency: full-frame frame/old_acc/plane arrays stay in external
// host memory; six device buffers are bounded by a fixed 4 MiB VRAM budget
// (coeffs, tile_a, tile_b, carry_slot_reused, staging_upload,
// staging_readback).  Each tile is streamed through staging with explicit
// barriers, one compute dispatch and one fence wait; cross-tile carry state
// persists in the device carry buffer; no state readback is issued.
//
// Build (coordinator gate): C++20, Vulkan headers, no Vulkan import library.
//   g++ -std=c++20 -O2 -I <Vulkan-Headers/include> iir19_vulkan.cpp \
//       -o iir19_vulkan.exe
// SPIR-V: iir19_horizontal_tile.spv, iir19_vertical_tile.spv.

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
#include <cerrno>
#include <fcntl.h>
#include <dlfcn.h>
#include <unistd.h>
#endif

#include <algorithm>
#include <cctype>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <filesystem>
#include <fstream>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <string>
#include <system_error>
#include <vector>

namespace {

constexpr uint32_t kMaxDim = 4096u;
constexpr uint64_t kMaxPixels = 1000000ULL;
constexpr uint32_t kDir19MaxDim = 512u;
constexpr uint64_t kDir19MaxPixels = 512ULL * 512ULL;
constexpr uint32_t kNvidiaVendorId = 0x10DEu;
constexpr uint64_t kMaxInputFileBytes = 128ULL * 1024ULL * 1024ULL;
constexpr uint64_t kFenceWaitNs = 30ULL * 1000ULL * 1000ULL * 1000ULL;
constexpr uint64_t kDir19TotalStreamTimeoutNs =
    100ULL * 1000ULL * 1000ULL * 1000ULL;
constexpr uint64_t kDir19VramBudgetBytes = 4ULL * 1024ULL * 1024ULL;
constexpr uint32_t kDir19MaxBuffers = 7u;
constexpr uint32_t kWorkgroupSize = 64u;
constexpr uint32_t kTileX = 12u;
constexpr uint32_t kTileY = 85u;
constexpr const char* kInputMagic = "IIR10IN1";

struct HorizontalTilePC {
    uint32_t width;
    uint32_t height;
    uint32_t x0;
    uint32_t x1;
    uint32_t phase;       // 0 forward, 1 backward
    uint32_t active_mask;
    uint32_t reset_x;
};
struct VerticalTilePC {
    uint32_t width;
    uint32_t height;
    uint32_t y0;
    uint32_t y1;
    uint32_t phase;       // 0 forward, 1 backward
    uint32_t active_mask;
    uint32_t reset_y;
    float weight[3];
};
static_assert(sizeof(HorizontalTilePC) == 28, "HorizontalTilePC layout");
static_assert(sizeof(VerticalTilePC) == 40, "VerticalTilePC layout");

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

#define IIR19_VK_FUNCS(X) \
    X(vkEnumerateInstanceVersion) \
    X(vkCreateInstance) \
    X(vkDestroyInstance) \
    X(vkEnumeratePhysicalDevices) \
    X(vkGetPhysicalDeviceProperties) \
    X(vkGetPhysicalDeviceProperties2) \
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
    X(vkResetFences) \
    X(vkResetCommandBuffer) \
    X(vkQueueSubmit) \
    X(vkQueueWaitIdle)

#define IIR19_VK_MEMBER(name) PFN_##name name = nullptr;
struct VulkanApi {
    IIR19_VK_FUNCS(IIR19_VK_MEMBER)
    void load(LibHandle lib) {
#define IIR19_VK_LOAD(name) \
        name = load_vulkan_symbol<PFN_##name>(lib, #name); \
        if (!name) { \
            throw std::runtime_error( \
                std::string("missing Vulkan symbol: ") + #name); \
        }
        IIR19_VK_FUNCS(IIR19_VK_LOAD)
#undef IIR19_VK_LOAD
    }
};
#undef IIR19_VK_MEMBER
#undef IIR19_VK_FUNCS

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

void precheck_stdin_pipe() {
#if defined(_WIN32)
    HANDLE input = GetStdHandle(STD_INPUT_HANDLE);
    if (input == nullptr || input == INVALID_HANDLE_VALUE) {
        throw std::runtime_error("stdin precheck: invalid stdin handle");
    }
    if (GetFileType(input) != FILE_TYPE_PIPE) {
        throw std::runtime_error(
            "stdin precheck: stdin must be a pipe for controlled handshake");
    }
#else
    throw std::runtime_error(
        "controlled stdin handshake unsupported on non-Windows");
#endif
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

void write_new_binary_file(const std::string& path,
                           const uint8_t* data, size_t size,
                           const char* what) {
    const std::string label = std::string(what) + " file: " + path;
#if defined(_WIN32)
    HANDLE handle = CreateFileA(path.c_str(), GENERIC_WRITE, 0, nullptr,
                                CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (handle == INVALID_HANDLE_VALUE) {
        throw std::runtime_error(
            "cannot exclusively create " + label +
            " (exists, aliases an existing file, or inaccessible)");
    }
    bool ok = true;
    std::string failure;
    size_t offset = 0;
    while (offset < size) {
        const size_t remaining = size - offset;
        const DWORD chunk = static_cast<DWORD>(
            std::min<size_t>(remaining, 0x7FFFFFFFu));
        DWORD wrote = 0;
        if (!WriteFile(handle, data + offset, chunk, &wrote, nullptr) ||
            wrote != chunk) {
            ok = false;
            failure = "WriteFile failed for " + label;
            break;
        }
        offset += wrote;
    }
    if (ok && !FlushFileBuffers(handle)) {
        ok = false;
        failure = "FlushFileBuffers failed for " + label;
    }
    if (!CloseHandle(handle)) {
        ok = false;
        if (failure.empty()) failure = "CloseHandle failed for " + label;
    }
    if (!ok) {
        (void)DeleteFileA(path.c_str());
        throw std::runtime_error(failure);
    }
#else
    const int fd = ::open(path.c_str(), O_WRONLY | O_CREAT | O_EXCL, 0600);
    if (fd < 0) {
        throw std::runtime_error(
            "cannot exclusively create " + label +
            " (exists, aliases an existing file, or inaccessible)");
    }
    bool ok = true;
    std::string failure;
    size_t offset = 0;
    while (offset < size) {
        const ssize_t wrote = ::write(fd, data + offset, size - offset);
        if (wrote < 0) {
            if (errno == EINTR) continue;
            ok = false;
            failure = "write failed for " + label;
            break;
        }
        if (wrote == 0) {
            ok = false;
            failure = "short write for " + label;
            break;
        }
        offset += static_cast<size_t>(wrote);
    }
    if (ok && ::fsync(fd) != 0) {
        ok = false;
        failure = "fsync failed for " + label;
    }
    if (::close(fd) != 0) {
        ok = false;
        if (failure.empty()) failure = "close failed for " + label;
    }
    if (!ok) {
        (void)::unlink(path.c_str());
        throw std::runtime_error(failure);
    }
#endif
}

std::string normalized_path_key(const std::string& path) {
    std::error_code ec;
    std::filesystem::path p(path);
    std::filesystem::path normalized = std::filesystem::absolute(p, ec);
    if (ec) {
        normalized = p;
    } else {
        std::filesystem::path canonical =
            std::filesystem::weakly_canonical(normalized, ec);
        if (!ec) normalized = canonical;
    }
    std::string key = normalized.lexically_normal().generic_string();
#if defined(_WIN32)
    std::transform(
        key.begin(), key.end(), key.begin(),
        [](unsigned char ch) { return static_cast<char>(std::tolower(ch)); });
#endif
    return key;
}

bool paths_alias(const std::string& a, const std::string& b) {
    if (a.empty() || b.empty()) return false;
    if (normalized_path_key(a) == normalized_path_key(b)) return true;
    const std::filesystem::path pa(a);
    const std::filesystem::path pb(b);
    std::error_code ec;
    const bool a_exists = std::filesystem::exists(pa, ec);
    if (!ec && a_exists) {
        ec.clear();
        const bool b_exists = std::filesystem::exists(pb, ec);
        if (!ec && b_exists) {
            ec.clear();
            if (std::filesystem::equivalent(pa, pb, ec) && !ec) return true;
        }
    }
    return false;
}

bool path_exists(const std::string& path) {
    std::error_code ec;
    const bool exists =
        std::filesystem::exists(std::filesystem::path(path), ec);
    if (ec) {
        throw std::runtime_error("cannot inspect path: " + path);
    }
    return exists;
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
    bool reset_x = false;
    bool reset_y = false;
};

void validate_io_paths(const Args& args) {
    if (args.stats.empty()) {
        throw std::runtime_error(
            "--stats path is required and must not be empty");
    }
    if (paths_alias(args.output, args.input)) {
        throw std::runtime_error("output path aliases input path");
    }
    if (paths_alias(args.stats, args.input)) {
        throw std::runtime_error("stats path aliases input path");
    }
    if (paths_alias(args.stats, args.output)) {
        throw std::runtime_error("stats path aliases output path");
    }
    if (path_exists(args.output)) {
        throw std::runtime_error(
            "output path already exists; refusing to overwrite");
    }
    if (path_exists(args.stats)) {
        throw std::runtime_error(
            "stats path already exists; refusing to overwrite");
    }
}

void print_usage() {
    std::fprintf(
        stderr,
        "usage: iir19_vulkan <exact|reset-x|reset-y> --input <in.bin> "
        "--output <out.bin> [--spv-dir <dir>] --stats <stats.json>\n"
        "  protected DIR-12-compatible handshake; exact is the only "
        "reference-equality mode; reset-x/reset-y are negative controls.\n");
}

Args parse_args(int argc, char** argv) {
    if (argc < 2) {
        throw std::runtime_error(
            "missing mode; use exact, reset-x or reset-y");
    }
    Args args;
    args.mode = argv[1];
    if (args.mode == "exact") {
        args.reset_x = false;
        args.reset_y = false;
    } else if (args.mode == "reset-x") {
        args.reset_x = true;
        args.reset_y = false;
    } else if (args.mode == "reset-y") {
        args.reset_x = false;
        args.reset_y = true;
    } else {
        throw std::runtime_error("mode must be exact, reset-x or reset-y");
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
    if (!have_stats) {
        throw std::runtime_error("--stats is required");
    }
    if (args.stats.empty()) {
        throw std::runtime_error("--stats must not be empty");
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
        throw std::runtime_error("dimensions out of original range");
    }
    uint64_t pixels = static_cast<uint64_t>(in.width) * in.height;
    if (pixels == 0 || pixels > kMaxPixels) {
        throw std::runtime_error("pixel count out of original range");
    }
    const bool is_tier =
        (in.width == 37u && in.height == 341u) ||
        (in.width == 512u && in.height == 512u);
    if (!is_tier) {
        throw std::runtime_error(
            "DIR-19 supports only the 37x341 and 512x512 tiers");
    }
    if (in.width > kDir19MaxDim || in.height > kDir19MaxDim ||
        pixels > kDir19MaxPixels) {
        throw std::runtime_error(
            "DIR-19 prototype supports dimensions up to 512x512");
    }
    if (in.strip_rows != kTileY) {
        throw std::runtime_error(
            "DIR-19 requires header strip_rows == 85");
    }
    if (in.flags != 15u) {
        throw std::runtime_error(
            "flags must be exactly 15 (fused FMA and three active channels)");
    }
    in.fused_fma = true;
    in.active_mask = 7u;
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

void write_final_output(const std::string& path, const InputData& in) {
    const size_t n = in.frame.size();
    if (in.old_acc.size() != n) {
        throw std::runtime_error("internal output size mismatch");
    }
    // Output serialization builds a separate P-byte vector (P = n*4) while
    // frame/old_acc/plane remain in scope; it is excluded from the 3P
    // streaming logical external-arrays scope.
    std::vector<uint8_t> bytes;
    bytes.reserve(n * sizeof(float));
    for (float v : in.old_acc) append_f32(bytes, v);
    if (bytes.size() != n * sizeof(float)) {
        throw std::runtime_error("internal output serialization size mismatch");
    }
    write_new_binary_file(path, bytes.data(), bytes.size(), "output");
}

class Prototype {
public:
    ~Prototype();
    void execute(const Args& args, InputData& in);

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
    VkDeviceSize max_memory_allocation_size_ = 0;
    double elapsed_ms_ = 0.0;
    uint32_t command_count_ = 0;
    uint32_t barrier_count_ = 0;
    uint32_t upload_barrier_count_ = 0;
    uint32_t carry_barrier_count_ = 0;
    uint32_t compute_to_transfer_barrier_count_ = 0;
    uint32_t transfer_to_host_barrier_count_ = 0;
    uint32_t copy_count_ = 0;
    uint32_t coeffs_upload_count_ = 0;
    uint32_t submission_count_ = 0;
    uint32_t fence_wait_count_ = 0;
    double fence_wait_ms_total_ = 0.0;
    double stream_wall_ms_ = 0.0;
    bool gpu_wait_failed_ = false;
    size_t buf_coeffs_ = 0;
    size_t buf_tile_a_ = 0;
    size_t buf_tile_b_ = 0;
    size_t buf_carry_ = 0;
    size_t buf_upload_ = 0;
    size_t buf_readback_ = 0;
    size_t h_pipe_ = 0;
    size_t v_pipe_ = 0;
    uint32_t x_tiles_ = 0;
    uint32_t y_tiles_ = 0;
    uint32_t x_tail_ = 0;
    uint32_t y_tail_ = 0;
    uint32_t hgroups_ = 0;
    uint32_t vgroups_ = 0;
    size_t n_values_ = 0;
    size_t n_bytes_ = 0;
    size_t carry_bytes_ = 0;
    size_t max_tile_bytes_ = 0;
    size_t slot_stride_ = 0;
    size_t coeff_offset_ = 0;
    size_t external_full_frame_bytes_ = 0;
    size_t up_total_ = 0;
    size_t rb_total_ = 0;
    uint64_t upload_bytes_ = 0;
    uint64_t readback_bytes_ = 0;
    uint64_t total_transfer_bytes_ = 0;
    bool reset_x_ = false;
    bool reset_y_ = false;
};

Prototype::~Prototype() {
    if (gpu_wait_failed_) {
        return;
    }
    if (device_ != VK_NULL_HANDLE && api_loaded_) {
        if (queue_ != VK_NULL_HANDLE && api_.vkQueueWaitIdle) {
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
        throw std::runtime_error(
            "cannot load Vulkan loader (vulkan-1.dll / libvulkan.so.1)");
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
    app.pApplicationName = "iir19_vulkan";
    app.applicationVersion = 1u;
    app.pEngineName = "iir19_budget_resident";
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
    physical_ = devices[static_cast<size_t>(selected)];
    phys_props_ = selected_props;
    queue_family_ = selected_family;
    VkPhysicalDeviceMaintenance3Properties maintenance3{};
    maintenance3.sType =
        VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MAINTENANCE_3_PROPERTIES;
    VkPhysicalDeviceProperties2 props2{};
    props2.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PROPERTIES_2;
    props2.pNext = &maintenance3;
    api_.vkGetPhysicalDeviceProperties2(physical_, &props2);
    max_memory_allocation_size_ = maintenance3.maxMemoryAllocationSize;
    if (max_memory_allocation_size_ == 0) {
        throw std::runtime_error(
            "device reports maxMemoryAllocationSize == 0");
    }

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
    cpci.flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT;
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
    if (requested_bytes > static_cast<uint64_t>(
            phys_props_.limits.maxStorageBufferRange)) {
        throw std::runtime_error(
            "requested buffer exceeds device maxStorageBufferRange: " +
            purpose);
    }
    if (requested_bytes > kDir19VramBudgetBytes) {
        throw std::runtime_error(
            "requested buffer exceeds fixed 4 MiB VRAM budget: " + purpose);
    }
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
    const uint64_t req_bytes = static_cast<uint64_t>(req.size);
    if (req_bytes > static_cast<uint64_t>(max_memory_allocation_size_)) {
        api_.vkDestroyBuffer(device_, gpu.buffer, nullptr);
        throw std::runtime_error(
            "buffer memory requirement exceeds maxMemoryAllocationSize: " +
            purpose);
    }
    if (req_bytes > kDir19VramBudgetBytes) {
        api_.vkDestroyBuffer(device_, gpu.buffer, nullptr);
        throw std::runtime_error(
            "single actual allocation exceeds fixed 4 MiB VRAM budget: " +
            purpose);
    }
    if (active_bytes_ > kDir19VramBudgetBytes ||
        req_bytes > kDir19VramBudgetBytes - active_bytes_) {
        api_.vkDestroyBuffer(device_, gpu.buffer, nullptr);
        throw std::runtime_error(
            "cumulative actual allocations exceed fixed 4 MiB VRAM budget: " +
            purpose);
    }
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

std::vector<uint32_t> Prototype::load_spirv(const std::string& path) const {
    std::vector<uint8_t> bytes = read_binary_file(
        path, 16ULL * 1024ULL * 1024ULL);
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
        props2.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MEMORY_PROPERTIES_2;
        VkPhysicalDeviceMemoryBudgetPropertiesEXT budget{};
        budget.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MEMORY_BUDGET_PROPERTIES_EXT;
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
    if (args.stats.empty()) {
        throw std::runtime_error(
            "--stats path is required and must not be empty");
    }
    std::ostringstream out;
    out << "{\n";
    out << "  \"result\": \"ok\",\n";
    out << "  \"mode\": \"" << args.mode << "\",\n";
    out << "  \"prototype\": \"iir19_budget_v1\",\n";
    out << "  \"width\": " << in.width << ",\n";
    out << "  \"height\": " << in.height << ",\n";
    out << "  \"strip_rows\": " << in.strip_rows << ",\n";
    out << "  \"strip_count\": " << y_tiles_ << ",\n";
    out << "  \"lines\": " << in.lines << ",\n";
    out << "  \"flags\": " << in.flags << ",\n";
    out << "  \"active_mask\": " << in.active_mask << ",\n";
    out << "  \"fused_fma\": " << (in.fused_fma ? "true" : "false") << ",\n";
    out << "  \"input_format\": \"IIR10IN1\",\n";
    out << "  \"output_format\": \"raw_f32_le\",\n";
    out << "  \"output_count\": " << in.old_acc.size() << ",\n";
    out << "  \"output_bytes\": "
        << (in.old_acc.size() * sizeof(float)) << ",\n";
    out << "  \"tile_x\": " << kTileX << ",\n";
    out << "  \"tile_y\": " << in.strip_rows << ",\n";
    out << "  \"x_tiles\": " << x_tiles_ << ",\n";
    out << "  \"y_tiles\": " << y_tiles_ << ",\n";
    out << "  \"x_tail\": " << x_tail_ << ",\n";
    out << "  \"y_tail\": " << y_tail_ << ",\n";
    out << "  \"x_seams\": [";
    for (uint32_t i = 1u; i < x_tiles_; ++i) {
        if (i > 1u) out << ", ";
        out << (i * kTileX);
    }
    out << "],\n";
    out << "  \"y_seams\": [";
    for (uint32_t i = 1u; i < y_tiles_; ++i) {
        if (i > 1u) out << ", ";
        out << (i * in.strip_rows);
    }
    out << "],\n";
    out << "  \"horizontal_forward_dispatches\": " << x_tiles_ << ",\n";
    out << "  \"horizontal_backward_dispatches\": " << x_tiles_ << ",\n";
    out << "  \"vertical_forward_dispatches\": " << y_tiles_ << ",\n";
    out << "  \"vertical_backward_dispatches\": " << y_tiles_ << ",\n";
    out << "  \"reset_x\": " << (reset_x_ ? "true" : "false") << ",\n";
    out << "  \"reset_y\": " << (reset_y_ ? "true" : "false") << ",\n";
    out << "  \"negative_control\": "
        << ((reset_x_ || reset_y_) ? "true" : "false") << ",\n";
    out << "  \"groups_per_horizontal_dispatch\": " << hgroups_ << ",\n";
    out << "  \"groups_per_vertical_dispatch\": " << vgroups_ << ",\n";
    out << "  \"total_groups\": "
        << (2ULL * x_tiles_ * hgroups_ + 2ULL * y_tiles_ * vgroups_)
        << ",\n";
    out << "  \"commands\": " << command_count_ << ",\n";
    out << "  \"barriers\": " << barrier_count_ << ",\n";
    out << "  \"barriers_per_tile\": 4,\n";
    out << "  \"barrier_breakdown\": {\"upload_transfer_to_compute\": "
        << upload_barrier_count_
        << ", \"carry_compute_to_compute_global\": " << carry_barrier_count_
        << ", \"compute_to_transfer\": " << compute_to_transfer_barrier_count_
        << ", \"transfer_to_host\": " << transfer_to_host_barrier_count_
        << "},\n";
    out << "  \"copies\": " << copy_count_ << ",\n";
    out << "  \"submissions\": " << submission_count_ << ",\n";
    out << "  \"fence_waits\": " << fence_wait_count_ << ",\n";
    out << "  \"upload_bytes\": " << upload_bytes_ << ",\n";
    out << "  \"readback_bytes\": " << readback_bytes_ << ",\n";
    out << "  \"total_transfer_bytes\": "
        << (upload_bytes_ + readback_bytes_) << ",\n";
    out << "  \"coeffs_upload_bytes\": " << (24ULL * sizeof(float)) << ",\n";
    out << "  \"coeffs_upload_count\": " << coeffs_upload_count_ << ",\n";
    out << "  \"coeffs_first_upload\": "
        << (coeffs_upload_count_ == 1u ? "true" : "false") << ",\n";
    out << "  \"tile_upload_bytes\": "
        << (upload_bytes_ >= 24ULL * sizeof(float)
                ? upload_bytes_ - 24ULL * sizeof(float) : 0ULL) << ",\n";
    out << "  \"tile_readback_bytes\": " << readback_bytes_ << ",\n";
    out << "  \"handshake\": [\"DIR10_READY\", \"G\", "
           "\"DIR10_DRAINED\", \"X\"],\n";
    out << "  \"protected_entry\": true,\n";
    out << "  \"single_submission\": false,\n";
    out << "  \"multi_submission\": true,\n";
    out << "  \"tile_streaming\": true,\n";
    out << "  \"full_frame_external\": true,\n";
    out << "  \"buffer_reuse\": {"
           "\"tile_a_tile_b_reused_across_all_sweeps\": true, "
           "\"carry_slot_reused_across_tiles_and_axes\": true, "
           "\"staging_reused_per_tile\": true, "
           "\"external_plane_reused_in_place\": true, "
           "\"external_old_acc_in_place\": true},\n";
    out << "  \"fixed_vram_budget\": true,\n";
    out << "  \"budget_bytes\": " << kDir19VramBudgetBytes << ",\n";
    out << "  \"budget_enforced\": true,\n";
    const bool budget_ok = peak_bytes_ <= kDir19VramBudgetBytes;
    out << "  \"budget_ok\": " << (budget_ok ? "true" : "false") << ",\n";
    out << "  \"budget_headroom_bytes\": "
        << (budget_ok ? kDir19VramBudgetBytes - peak_bytes_ : 0ULL) << ",\n";
    out << "  \"buffer_count\": " << allocations_.size() << ",\n";
    out << "  \"max_buffers\": " << kDir19MaxBuffers << ",\n";
    out << "  \"allocation_count\": " << allocations_.size() << ",\n";
    uint64_t requested_total = 0;
    for (const AllocRecord& a : allocations_) {
        requested_total += a.requested;
    }
    out << "  \"requested_bytes_total\": " << requested_total << ",\n";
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
    out << "  \"device_memory_peak_bytes\": " << peak_bytes_ << ",\n";
    out << "  \"device_local_peak_bytes\": " << peak_local_bytes_ << ",\n";
    out << "  \"external_full_frame_bytes\": "
        << external_full_frame_bytes_ << ",\n";
    out << "  \"external_streaming_logical_bytes\": "
        << external_full_frame_bytes_ << ",\n";
    out << "  \"external_full_frame_is_process_peak\": false,\n";
    out << "  \"external_arrays\": [\"frame\", \"old_acc\", \"plane\"],\n";
    out << "  \"write_final_output_serialization_bytes\": "
        << n_bytes_ << ",\n";
    out << "  \"write_final_output_serialization_excluded\": true,\n";
    out << "  \"plane_alive_during_write_final_output\": true,\n";
    out << "  \"external_excludes\": [\"write_final_output P-byte "
           "serialization vector\", \"input parsing temporaries\", \"Vulkan "
           "driver/runtime/allocator overhead\", \"heap fragmentation/"
           "metadata\", \"other process memory\"],\n";
    out << "  \"external_scope_note\": \"external_full_frame_bytes/"
           "external_streaming_logical_bytes are the 3P streaming logical "
           "arrays frame+old_acc+plane; this is not a full-process host peak "
           "and excludes write_final_output's separate P-byte serialization "
           "vector, input parsing temporaries, Vulkan driver/runtime/allocator "
           "overhead, heap fragmentation/metadata and other process memory\",\n";
    out << "  \"total_device_plus_external_peak_bytes\": "
        << (peak_bytes_ + external_full_frame_bytes_) << ",\n";
    out << "  \"total_device_plus_external_is_process_peak\": false,\n";
    out << "  \"total_device_plus_external_scope_note\": "
           "\"total_device_plus_external_peak_bytes is measured device peak "
           "plus the 3P streaming logical external arrays; it is not a "
           "full-process host peak and excludes write_final_output's separate "
           "P-byte serialization vector, input parsing temporaries, Vulkan "
           "driver/runtime/allocator overhead, heap fragmentation/metadata "
           "and other process memory\",\n";
    out << "  \"heap_usage_supported\": "
        << (heap_usage_supported_ ? "true" : "false") << ",\n";
    out << "  \"heap_usage_is_peak\": false,\n";
    out << "  \"heap_usage_snapshot_note\": \"VK_EXT_memory_budget heapUsage "
           "is sampled after queue drain/readback and before resource "
           "destruction; it is a snapshot, not a heap peak\",\n";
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
    out << "  \"caps\": {\"max_storage_buffer_range\": "
        << phys_props_.limits.maxStorageBufferRange
        << ", \"max_compute_work_group_count_x\": "
        << phys_props_.limits.maxComputeWorkGroupCount[0]
        << ", \"max_compute_work_group_size_x\": "
        << phys_props_.limits.maxComputeWorkGroupSize[0]
        << ", \"max_compute_shared_memory_size\": "
        << phys_props_.limits.maxComputeSharedMemorySize
        << ", \"max_memory_allocation_size\": "
        << static_cast<unsigned long long>(max_memory_allocation_size_)
        << "},\n";
    out << "  \"timeouts\": {\"handshake_seconds\": 30, "
           "\"fence_seconds\": 30, \"total_stream_seconds\": 100},\n";
    out << "  \"timing\": {\n";
    out << "    \"boundary\": \"host steady_clock per tile from immediately "
           "before vkQueueSubmit to immediately after vkWaitForFences, summed "
           "over all tile submissions; includes the submitted upload copies, "
           "barriers, compute dispatch, readback copy and fence wait; excludes "
           "host staging map/pack/unmap, DIR10_READY/G and DIR10_DRAINED/X "
           "handshake waits, final output/stats writes, CPU finite validation "
           "and vkQueueWaitIdle drain; it is submit-to-wait elapsed time, not "
           "pure fence wait\",\n";
    out << "    \"elapsed_ms\": " << elapsed_ms_ << ",\n";
    out << "    \"fence_wait_ms_total\": " << fence_wait_ms_total_ << ",\n";
    out << "    \"submit_count\": " << submission_count_ << ",\n";
    out << "    \"fence_wait_count\": " << fence_wait_count_ << ",\n";
    out << "    \"stream_wall_ms\": " << stream_wall_ms_ << ",\n";
    out << "    \"stream_wall_boundary\": \"host steady_clock from "
           "immediately before first tile staging map/pack to immediately "
           "after final tile readback copy/unmap; includes per-tile host "
           "staging map/unmap, packing, submit, fence wait and readback/"
           "unpack; excludes handshake waits, final output/stats writes, CPU "
           "finite validation and vkQueueWaitIdle drain\",\n";
    out << "    \"timing_is_pure_wait\": false,\n";
    out << "    \"elapsed_scope\": \"sum of per-tile host steady_clock from "
           "immediately before vkQueueSubmit to immediately after "
           "vkWaitForFences\",\n";
    out << "    \"fence_wait_scope\": \"sum of pure host vkWaitForFences "
           "durations\"\n";
    out << "  },\n";
    out << "  \"verification_surface\": \"none\",\n";
    out << "  \"vendor_id\": " << phys_props_.vendorID << ",\n";
    out << "  \"api_version\": " << phys_props_.apiVersion << ",\n";
    out << "  \"queue_family_index\": " << queue_family_ << ",\n";
    out << "  \"memory_type_device_local\": "
        << memory_type_device_local_ << ",\n";
    out << "  \"memory_type_staging\": " << memory_type_staging_ << ",\n";
    out << "  \"model_vs_measured\": {"
           "\"device_allocations\": \"measured\", "
           "\"transfer_bytes\": \"measured_from_recorded_copy_payload_bytes\", "
           "\"sync_counts\": \"measured_from_recorded_vk_commands\", "
           "\"elapsed_ms\": \"measured_host_submit_to_wait_elapsed\", "
           "\"fence_wait_ms_total\": \"measured_pure_host_vkWaitForFences\", "
           "\"stream_wall_ms\": \"measured_host_stream_wall\", "
           "\"external_full_frame_bytes\": \"host_allocation_not_vram\", "
           "\"logical_traffic\": \"model_only_in_iir19_py\", "
           "\"cost_model\": \"model_only_in_iir19_py\"},\n";
    out << "  \"measurement_surface\": \"device allocations, copy payload bytes, "
           "sync counts, submit-to-wait elapsed, stream wall and pure fence-"
           "wait time are host-measured; logical traffic and cost estimates "
           "are model-only in iir19.py\",\n";
    out << "  \"model_only\": false,\n";
    out << "  \"measured\": true\n";
    out << "}\n";
    const std::string text = out.str();
    write_new_binary_file(
        args.stats, reinterpret_cast<const uint8_t*>(text.data()),
        text.size(), "stats");
}

void Prototype::execute(const Args& args, InputData& in) {
#if !defined(_WIN32)
    throw std::runtime_error(
        "controlled stdin handshake unsupported on non-Windows");
#endif
    precheck_stdin_pipe();
    reset_x_ = args.reset_x;
    reset_y_ = args.reset_y;
    command_count_ = 0u;
    barrier_count_ = 0u;
    upload_barrier_count_ = 0u;
    carry_barrier_count_ = 0u;
    compute_to_transfer_barrier_count_ = 0u;
    transfer_to_host_barrier_count_ = 0u;
    copy_count_ = 0u;
    coeffs_upload_count_ = 0u;
    submission_count_ = 0u;
    fence_wait_count_ = 0u;
    fence_wait_ms_total_ = 0.0;
    stream_wall_ms_ = 0.0;
    upload_bytes_ = 0u;
    readback_bytes_ = 0u;
    total_transfer_bytes_ = 0u;
    gpu_wait_failed_ = false;
    n_values_ = in.frame.size();
    n_bytes_ = n_values_ * sizeof(float);
    x_tiles_ = (in.width + kTileX - 1u) / kTileX;
    y_tiles_ = (in.height + in.strip_rows - 1u) / in.strip_rows;
    x_tail_ = in.width - (x_tiles_ - 1u) * kTileX;
    y_tail_ = in.height - (y_tiles_ - 1u) * in.strip_rows;
    hgroups_ = (in.height * 3u + kWorkgroupSize - 1u) / kWorkgroupSize;
    vgroups_ = (in.width * 3u + kWorkgroupSize - 1u) / kWorkgroupSize;
    const size_t carry_lines =
        static_cast<size_t>(std::max(in.width, in.height)) * 3u;
    carry_bytes_ = carry_lines * 6u * sizeof(float);
    const size_t horizontal_tile_bytes =
        static_cast<size_t>(kTileX) * in.height * 3u * sizeof(float);
    const size_t vertical_tile_bytes =
        static_cast<size_t>(in.strip_rows) * in.width * 3u * sizeof(float);
    max_tile_bytes_ = std::max(horizontal_tile_bytes, vertical_tile_bytes);
    slot_stride_ = align16(max_tile_bytes_);
    coeff_offset_ = 2u * slot_stride_;
    up_total_ = coeff_offset_ + 24u * sizeof(float);
    rb_total_ = std::max<size_t>(align16(max_tile_bytes_), 16u);
    external_full_frame_bytes_ = 3ULL * n_bytes_;
    const uint64_t requested_total =
        24ULL * sizeof(float) + 2ULL * max_tile_bytes_ + carry_bytes_ +
        up_total_ + rb_total_;
    if (requested_total > kDir19VramBudgetBytes) {
        throw std::runtime_error(
            "requested buffers exceed fixed 4 MiB VRAM budget");
    }
    load_api_and_device(in);
    if (phys_props_.limits.maxComputeWorkGroupSize[0] < kWorkgroupSize) {
        throw std::runtime_error(
            "device maxComputeWorkGroupSize.x below 64");
    }
    const uint32_t max_groups = std::max(hgroups_, vgroups_);
    if (phys_props_.limits.maxComputeWorkGroupCount[0] < max_groups) {
        throw std::runtime_error(
            "device maxComputeWorkGroupCount.x below required groups");
    }
    uint64_t max_buffer = static_cast<uint64_t>(max_tile_bytes_);
    max_buffer = std::max<uint64_t>(
        max_buffer, static_cast<uint64_t>(up_total_));
    max_buffer = std::max<uint64_t>(
        max_buffer, static_cast<uint64_t>(rb_total_));
    max_buffer = std::max<uint64_t>(
        max_buffer, static_cast<uint64_t>(carry_bytes_));
    max_buffer = std::max<uint64_t>(
        max_buffer, static_cast<uint64_t>(24u * sizeof(float)));
    if (static_cast<uint64_t>(phys_props_.limits.maxStorageBufferRange)
            < max_buffer) {
        throw std::runtime_error(
            "required buffer exceeds device maxStorageBufferRange");
    }
    create_command_resources();
    const VkBufferUsageFlags device_usage =
        VK_BUFFER_USAGE_STORAGE_BUFFER_BIT |
        VK_BUFFER_USAGE_TRANSFER_SRC_BIT |
        VK_BUFFER_USAGE_TRANSFER_DST_BIT;
    const VkMemoryPropertyFlags device_mem =
        VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT;
    const VkMemoryPropertyFlags staging_mem =
        VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT |
        VK_MEMORY_PROPERTY_HOST_COHERENT_BIT;
    buf_coeffs_ = create_buffer(24u * sizeof(float), device_usage, device_mem,
                                "coeffs");
    buf_tile_a_ = create_buffer(max_tile_bytes_, device_usage, device_mem,
                                "tile_a");
    buf_tile_b_ = create_buffer(max_tile_bytes_, device_usage, device_mem,
                                "tile_b");
    buf_carry_ = create_buffer(carry_bytes_, device_usage, device_mem,
                               "carry_slot_reused");
    buf_upload_ = create_buffer(up_total_, VK_BUFFER_USAGE_TRANSFER_SRC_BIT,
                                staging_mem, "staging_upload");
    buf_readback_ = create_buffer(rb_total_, VK_BUFFER_USAGE_TRANSFER_DST_BIT,
                                  staging_mem, "staging_readback");
    if (allocations_.size() != 6u ||
        allocations_.size() > kDir19MaxBuffers) {
        throw std::runtime_error(
            "DIR-19 budget prototype requires exactly six buffers <= 7");
    }
    if (peak_bytes_ > kDir19VramBudgetBytes) {
        throw std::runtime_error(
            "measured allocations exceed fixed 4 MiB VRAM budget");
    }
    std::string spv_dir = args.spv_dir;
    if (!spv_dir.empty() && spv_dir.back() != '/' && spv_dir.back() != '\\') {
        spv_dir.push_back('/');
    }
    h_pipe_ = create_pipeline(spv_dir + "iir19_horizontal_tile.spv", 4u,
                              sizeof(HorizontalTilePC), in.fused_fma);
    v_pipe_ = create_pipeline(spv_dir + "iir19_vertical_tile.spv", 4u,
                              sizeof(VerticalTilePC), in.fused_fma);
    create_descriptor_pool();
    allocate_descriptor_set(h_pipe_);
    allocate_descriptor_set(v_pipe_);
    bind_descriptors(h_pipe_, std::vector<size_t>{
        buf_coeffs_, buf_tile_a_, buf_tile_b_, buf_carry_});
    bind_descriptors(v_pipe_, std::vector<size_t>{
        buf_coeffs_, buf_tile_a_, buf_tile_b_, buf_carry_});
    std::vector<float> plane(n_values_, 0.0f);
    auto pack_horizontal = [&](const std::vector<float>& src,
                               uint32_t x0, uint32_t x1, float* dst) {
        const size_t tw = static_cast<size_t>(x1 - x0);
        for (uint32_t y = 0u; y < in.height; ++y) {
            std::memcpy(
                dst + static_cast<size_t>(y) * tw * 3u,
                src.data() + (static_cast<size_t>(y) * in.width + x0) * 3u,
                tw * 3u * sizeof(float));
        }
    };
    auto unpack_horizontal = [&](const float* src, uint32_t x0, uint32_t x1,
                                 std::vector<float>& dst) {
        const size_t tw = static_cast<size_t>(x1 - x0);
        for (uint32_t y = 0u; y < in.height; ++y) {
            std::memcpy(
                dst.data() + (static_cast<size_t>(y) * in.width + x0) * 3u,
                src + static_cast<size_t>(y) * tw * 3u,
                tw * 3u * sizeof(float));
        }
    };
    auto pack_vertical = [&](const std::vector<float>& src,
                             uint32_t y0, uint32_t y1, float* dst) {
        const size_t rows = static_cast<size_t>(y1 - y0);
        for (size_t ly = 0u; ly < rows; ++ly) {
            std::memcpy(
                dst + ly * static_cast<size_t>(in.width) * 3u,
                src.data() + (static_cast<size_t>(y0) + ly) *
                    in.width * 3u,
                static_cast<size_t>(in.width) * 3u * sizeof(float));
        }
    };
    auto unpack_vertical = [&](const float* src, uint32_t y0, uint32_t y1,
                               std::vector<float>& dst) {
        const size_t rows = static_cast<size_t>(y1 - y0);
        for (size_t ly = 0u; ly < rows; ++ly) {
            std::memcpy(
                dst.data() + (static_cast<size_t>(y0) + ly) *
                    in.width * 3u,
                src + ly * static_cast<size_t>(in.width) * 3u,
                static_cast<size_t>(in.width) * 3u * sizeof(float));
        }
    };
    auto copy_buffer = [&](size_t src_index, size_t src_offset,
                           size_t dst_index, size_t dst_offset, size_t bytes,
                           bool is_upload) {
        if (bytes == 0u) return;
        VkBufferCopy copy{};
        copy.srcOffset = static_cast<VkDeviceSize>(src_offset);
        copy.dstOffset = static_cast<VkDeviceSize>(dst_offset);
        copy.size = static_cast<VkDeviceSize>(bytes);
        api_.vkCmdCopyBuffer(cmd_, buffers_[src_index].buffer,
                             buffers_[dst_index].buffer, 1u, &copy);
        ++copy_count_;
        if (is_upload) {
            upload_bytes_ += bytes;
        } else {
            readback_bytes_ += bytes;
        }
    };
    std::chrono::steady_clock::time_point stream_start{};
    bool stream_started = false;
    bool first_submit = true;
    auto remaining_stream_ns = [&]() -> uint64_t {
        if (!stream_started) {
            return kDir19TotalStreamTimeoutNs;
        }
        const auto now = std::chrono::steady_clock::now();
        const auto deadline = stream_start +
            std::chrono::nanoseconds(kDir19TotalStreamTimeoutNs);
        if (now >= deadline) {
            return 0ULL;
        }
        return static_cast<uint64_t>(
            std::chrono::duration_cast<std::chrono::nanoseconds>(
                deadline - now).count());
    };
    auto run_tile = [&](bool horizontal, bool backward, uint32_t start,
                        uint32_t end, bool reset_flag, bool has_second,
                        const std::vector<float>& src1,
                        const std::vector<float>* src2,
                        std::vector<float>& dst) {
        if (stream_started && remaining_stream_ns() == 0u) {
            throw std::runtime_error(
                "total tile streaming exceeded 100 s host deadline");
        }
        const uint32_t tile_w = horizontal ? (end - start) : in.width;
        const uint32_t tile_h = horizontal ? in.height : (end - start);
        const size_t tile_bytes =
            static_cast<size_t>(tile_w) * tile_h * 3u * sizeof(float);
        void* upload_map = nullptr;
        check_vk(api_.vkMapMemory(device_, buffers_[buf_upload_].memory, 0u,
                                  buffers_[buf_upload_].allocated, 0u,
                                  &upload_map),
                 "vkMapMemory(upload)");
        uint8_t* upload_base = static_cast<uint8_t*>(upload_map);
        if (first_submit) {
            std::memcpy(upload_base + coeff_offset_, in.coefficients,
                        sizeof(in.coefficients));
        }
        if (horizontal) {
            pack_horizontal(src1, start, end,
                            reinterpret_cast<float*>(upload_base));
        } else {
            pack_vertical(src1, start, end,
                          reinterpret_cast<float*>(upload_base));
            if (has_second && src2 != nullptr) {
                pack_vertical(*src2, start, end,
                              reinterpret_cast<float*>(
                                  upload_base + slot_stride_));
            }
        }
        api_.vkUnmapMemory(device_, buffers_[buf_upload_].memory);
        check_vk(api_.vkResetCommandBuffer(cmd_, 0u),
                 "vkResetCommandBuffer");
        VkCommandBufferBeginInfo begin_info{};
        begin_info.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO;
        begin_info.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
        check_vk(api_.vkBeginCommandBuffer(cmd_, &begin_info),
                 "vkBeginCommandBuffer");
        if (first_submit) {
            copy_buffer(buf_upload_, coeff_offset_, buf_coeffs_, 0u,
                        24u * sizeof(float), true);
            ++coeffs_upload_count_;
        }
        copy_buffer(buf_upload_, 0u, buf_tile_a_, 0u, tile_bytes, true);
        if (!horizontal && has_second) {
            copy_buffer(buf_upload_, slot_stride_, buf_tile_b_, 0u,
                        tile_bytes, true);
        }
        cmd_barrier(VK_PIPELINE_STAGE_TRANSFER_BIT,
                    VK_ACCESS_TRANSFER_WRITE_BIT,
                    VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                    VK_ACCESS_SHADER_READ_BIT | VK_ACCESS_SHADER_WRITE_BIT);
        ++upload_barrier_count_;
        cmd_barrier(VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                    VK_ACCESS_SHADER_WRITE_BIT,
                    VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                    VK_ACCESS_SHADER_READ_BIT | VK_ACCESS_SHADER_WRITE_BIT);
        ++carry_barrier_count_;
        if (horizontal) {
            HorizontalTilePC pc{in.width, in.height, start, end,
                                backward ? 1u : 0u, in.active_mask,
                                reset_flag ? 1u : 0u};
            cmd_dispatch(h_pipe_, &pc, sizeof(pc), in.height * 3u);
        } else {
            VerticalTilePC pc{};
            pc.width = in.width;
            pc.height = in.height;
            pc.y0 = start;
            pc.y1 = end;
            pc.phase = backward ? 1u : 0u;
            pc.active_mask = in.active_mask;
            pc.reset_y = reset_flag ? 1u : 0u;
            pc.weight[0] = in.weight[0];
            pc.weight[1] = in.weight[1];
            pc.weight[2] = in.weight[2];
            cmd_dispatch(v_pipe_, &pc, sizeof(pc), in.width * 3u);
        }
        cmd_barrier(VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                    VK_ACCESS_SHADER_WRITE_BIT,
                    VK_PIPELINE_STAGE_TRANSFER_BIT,
                    VK_ACCESS_TRANSFER_READ_BIT);
        ++compute_to_transfer_barrier_count_;
        copy_buffer(buf_tile_b_, 0u, buf_readback_, 0u, tile_bytes, false);
        cmd_barrier(VK_PIPELINE_STAGE_TRANSFER_BIT,
                    VK_ACCESS_TRANSFER_WRITE_BIT,
                    VK_PIPELINE_STAGE_HOST_BIT,
                    VK_ACCESS_HOST_READ_BIT);
        ++transfer_to_host_barrier_count_;
        check_vk(api_.vkEndCommandBuffer(cmd_), "vkEndCommandBuffer");
        check_vk(api_.vkResetFences(device_, 1u, &fence_), "vkResetFences");
        VkSubmitInfo submit{};
        submit.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO;
        submit.commandBufferCount = 1u;
        submit.pCommandBuffers = &cmd_;
        const uint64_t remaining_ns = remaining_stream_ns();
        if (remaining_ns == 0u) {
            throw std::runtime_error(
                "total tile streaming exceeded 100 s host deadline");
        }
        const uint64_t fence_timeout_ns =
            std::min<uint64_t>(kFenceWaitNs, remaining_ns);
        const auto submit_start = std::chrono::steady_clock::now();
        check_vk(api_.vkQueueSubmit(queue_, 1u, &submit, fence_),
                 "vkQueueSubmit");
        ++submission_count_;
        const auto wait_start = std::chrono::steady_clock::now();
        VkResult wait_result = api_.vkWaitForFences(
            device_, 1u, &fence_, VK_TRUE, fence_timeout_ns);
        const auto wait_end = std::chrono::steady_clock::now();
        elapsed_ms_ +=
            std::chrono::duration<double, std::milli>(
                wait_end - submit_start).count();
        fence_wait_ms_total_ +=
            std::chrono::duration<double, std::milli>(
                wait_end - wait_start).count();
        ++fence_wait_count_;
        if (wait_result != VK_SUCCESS) {
            gpu_wait_failed_ = true;
        }
        check_vk(wait_result, "vkWaitForFences");
        void* readback_map = nullptr;
        check_vk(api_.vkMapMemory(device_, buffers_[buf_readback_].memory, 0u,
                                  buffers_[buf_readback_].allocated, 0u,
                                  &readback_map),
                 "vkMapMemory(readback)");
        const float* readback_ptr = static_cast<const float*>(readback_map);
        if (horizontal) {
            unpack_horizontal(readback_ptr, start, end, dst);
        } else {
            unpack_vertical(readback_ptr, start, end, dst);
        }
        api_.vkUnmapMemory(device_, buffers_[buf_readback_].memory);
        if (stream_started) {
            const auto now = std::chrono::steady_clock::now();
            const auto deadline = stream_start +
                std::chrono::nanoseconds(kDir19TotalStreamTimeoutNs);
            if (now > deadline) {
                // Fence already completed: ordinary total-deadline timeout;
                // keep gpu_wait_failed_ false for normal destructor cleanup.
                throw std::runtime_error(
                    "total tile streaming exceeded 100 s host deadline");
            }
        }
        first_submit = false;
    };
    std::fprintf(stdout, "DIR10_READY\n");
    std::fflush(stdout);
    wait_for_stdin_byte('G', "DIR10_READY");
    stream_start = std::chrono::steady_clock::now();
    stream_started = true;
    for (uint32_t ti = 0u; ti < x_tiles_; ++ti) {
        const uint32_t x0 = ti * kTileX;
        const uint32_t x1 = std::min(in.width, x0 + kTileX);
        run_tile(true, false, x0, x1, reset_x_, false, in.frame, nullptr,
                 plane);
    }
    for (int64_t ti = static_cast<int64_t>(x_tiles_) - 1; ti >= 0; --ti) {
        const uint32_t x0 = static_cast<uint32_t>(ti) * kTileX;
        const uint32_t x1 = std::min(in.width, x0 + kTileX);
        run_tile(true, true, x0, x1, reset_x_, false, plane, nullptr, plane);
    }
    for (uint32_t ti = 0u; ti < y_tiles_; ++ti) {
        const uint32_t y0 = ti * in.strip_rows;
        const uint32_t y1 = std::min(in.height, y0 + in.strip_rows);
        run_tile(false, false, y0, y1, reset_y_, false, plane, nullptr,
                 plane);
    }
    for (int64_t ti = static_cast<int64_t>(y_tiles_) - 1; ti >= 0; --ti) {
        const uint32_t y0 = static_cast<uint32_t>(ti) * in.strip_rows;
        const uint32_t y1 = std::min(in.height, y0 + in.strip_rows);
        run_tile(false, true, y0, y1, reset_y_, true, plane, &in.old_acc,
                 in.old_acc);
    }
    const auto stream_end = std::chrono::steady_clock::now();
    stream_wall_ms_ =
        std::chrono::duration<double, std::milli>(
            stream_end - stream_start).count();
    if (stream_started &&
        stream_end > stream_start +
            std::chrono::nanoseconds(kDir19TotalStreamTimeoutNs)) {
        // Fences completed: ordinary total-deadline timeout, normal cleanup.
        throw std::runtime_error(
            "total tile streaming exceeded 100 s host deadline");
    }
    check_vk(api_.vkQueueWaitIdle(queue_), "vkQueueWaitIdle");
    const uint32_t expected_commands = 2u * (x_tiles_ + y_tiles_);
    const uint32_t expected_barriers = 4u * expected_commands;
    const uint32_t expected_copies =
        2u * expected_commands + y_tiles_ + 1u;
    const uint32_t expected_submissions = expected_commands;
    const uint64_t expected_upload =
        24ULL * sizeof(float) + 5ULL * n_bytes_;
    const uint64_t expected_readback = 4ULL * n_bytes_;
    if (command_count_ != expected_commands ||
        barrier_count_ != expected_barriers ||
        upload_barrier_count_ != expected_commands ||
        carry_barrier_count_ != expected_commands ||
        compute_to_transfer_barrier_count_ != expected_commands ||
        transfer_to_host_barrier_count_ != expected_commands ||
        coeffs_upload_count_ != 1u ||
        copy_count_ != expected_copies ||
        submission_count_ != expected_submissions ||
        fence_wait_count_ != expected_submissions ||
        upload_bytes_ != expected_upload ||
        readback_bytes_ != expected_readback) {
        throw std::runtime_error(
            "recorded command/barrier/copy/submission/transfer accounting "
            "mismatch");
    }
    total_transfer_bytes_ = upload_bytes_ + readback_bytes_;
    if (allocations_.size() > kDir19MaxBuffers ||
        peak_bytes_ > kDir19VramBudgetBytes) {
        throw std::runtime_error(
            "measured allocations violate fixed VRAM budget/buffer cap");
    }
    if (!all_finite(in.old_acc)) {
        throw std::runtime_error(
            "non-finite result from GPU (overflow or invalid arithmetic)");
    }
    // plane remains in scope here; external_full_frame_bytes is the 3P
    // streaming logical arrays, not a full-process host peak.
    write_final_output(args.output, in);
    collect_heaps();
    write_stats(args, in);
    std::fprintf(stdout, "DIR10_DRAINED\n");
    std::fflush(stdout);
    wait_for_stdin_byte('X', "DIR10_DRAINED");
    std::printf(
        "iir19_vulkan mode=%s width=%u height=%u tile_x=%u tile_y=%u "
        "x_tiles=%u y_tiles=%u budget_bytes=%llu peak_bytes=%llu "
        "local_peak_bytes=%llu submissions=%u copies=%u elapsed_ms=%.3f\n",
        args.mode.c_str(), in.width, in.height, kTileX, in.strip_rows,
        x_tiles_, y_tiles_,
        static_cast<unsigned long long>(kDir19VramBudgetBytes),
        static_cast<unsigned long long>(peak_bytes_),
        static_cast<unsigned long long>(peak_local_bytes_),
        submission_count_, copy_count_, elapsed_ms_);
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
        validate_io_paths(args);
        InputData in = load_input(args.input);
        Prototype proto;
        proto.execute(args, in);
        return 0;
    } catch (const std::exception& e) {
        std::fprintf(stderr, "iir19_vulkan: error: %s\n", e.what());
        return 1;
    }
}
