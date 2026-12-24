// DIR-24 V24 band-fused checkpoint streaming IIR Vulkan prototype.
//
// Static synthetic module only; the coordinator gate builds/runs it.  Keeps
// the protected DIR-10 anchors (IIR10IN1 wire, raw f32 output, strict
// DIR10_READY/G/DIR10_DRAINED/X handshake, required non-empty independent
// stats, exclusive new output/stats, path alias/existing rejection, dynamic
// Vulkan loader, 100 s total stream deadline) and applies a 4 MiB per actual
// allocation block cap while reporting cumulative device peak and external
// host arrays separately.
//
// Build (gate only): C++20, Vulkan headers, no Vulkan import library.
//   g++ -std=c++20 -O2 -I <Vulkan-Headers/include> iir24_vulkan.cpp \
//       -o iir24_vulkan.exe
// SPIR-V: iir24_horizontal.spv, iir24_vertical.spv.

#if defined(_WIN32)
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#else
#include <dlfcn.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
#endif

#include <vulkan/vulkan.h>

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
#include <utility>
#include <vector>

namespace {

constexpr uint32_t kDir24MaxDim = 2048u;
constexpr uint64_t kDir24MaxPixels = 2048ULL * 2048ULL;
constexpr uint32_t kNvidiaVendorId = 0x10DEu;
constexpr uint64_t kMaxInputFileBytes = 128ULL * 1024ULL * 1024ULL;
constexpr uint64_t kFenceWaitNs = 30ULL * 1000ULL * 1000ULL * 1000ULL;
constexpr uint64_t kDir24TotalStreamTimeoutNs =
    100ULL * 1000ULL * 1000ULL * 1000ULL;
constexpr uint64_t kDir24BudgetBytes = 4ULL * 1024ULL * 1024ULL;
constexpr uint64_t kDir24BudgetSafetyMarginBytes = 256ULL * 1024ULL;
constexpr uint64_t kDir24RequestedBudgetLimitBytes =
    kDir24BudgetBytes - kDir24BudgetSafetyMarginBytes;
constexpr uint32_t kDir24MaxBuffers = 8u;
constexpr uint32_t kDir24MaxChunks = 64u;
constexpr uint32_t kDir24MaxRepeats = 8u;
constexpr uint32_t kWorkgroupSize = 64u;
constexpr uint32_t kPrimaryTileX = 12u;
constexpr uint32_t kPrimaryTileY = 85u;
constexpr uint32_t kV20TileX = 105u;
constexpr uint32_t kV20TileY = 105u;
constexpr uint32_t kStripRowsRequired = 85u;
constexpr size_t kInputHeaderBytes = 136u;

struct HorizontalPC {
    uint32_t width;
    uint32_t height;
    uint32_t y0;
    uint32_t y1;
    uint32_t tile_x;
    uint32_t active_mask;
    uint32_t reset_x;
};
struct VerticalPC {
    uint32_t width;
    uint32_t height;
    uint32_t chunk_index;
    uint32_t chunk_count;
    uint32_t y0;
    uint32_t y1;
    uint32_t tile_y;
    uint32_t phase;
    uint32_t active_mask;
    uint32_t reset_y;
    uint32_t checkpoint_store_device;
    uint32_t band_offset;
    float weight[3];
};
static_assert(sizeof(HorizontalPC) == 28, "HorizontalPC layout");
static_assert(sizeof(VerticalPC) == 60, "VerticalPC layout");

uint64_t align16(uint64_t v) { return (v + 15ULL) & ~15ULL; }
bool all_finite(const std::vector<float>& v) {
    for (float x : v) {
        if (!std::isfinite(x)) return false;
    }
    return true;
}
bool version_at_least(uint32_t version, uint32_t major, uint32_t minor) {
    return VK_VERSION_MAJOR(version) > major ||
           (VK_VERSION_MAJOR(version) == major &&
            VK_VERSION_MINOR(version) >= minor);
}
uint32_t read_u32_le(const uint8_t* p) {
    return static_cast<uint32_t>(p[0]) |
           (static_cast<uint32_t>(p[1]) << 8) |
           (static_cast<uint32_t>(p[2]) << 16) |
           (static_cast<uint32_t>(p[3]) << 24);
}
float read_f32_le(const uint8_t* p) {
    uint32_t u = read_u32_le(p);
    float f = 0.0f;
    std::memcpy(&f, &u, sizeof(f));
    return f;
}
void append_f32(std::vector<uint8_t>& out, float v) {
    uint32_t u = 0;
    std::memcpy(&u, &v, sizeof(u));
    out.push_back(static_cast<uint8_t>(u & 0xFFu));
    out.push_back(static_cast<uint8_t>((u >> 8) & 0xFFu));
    out.push_back(static_cast<uint8_t>((u >> 16) & 0xFFu));
    out.push_back(static_cast<uint8_t>((u >> 24) & 0xFFu));
}
std::string json_escape(const std::string& s) {
    std::string out;
    out.reserve(s.size() + 8u);
    for (char ch : s) {
        switch (ch) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default: out.push_back(ch); break;
        }
    }
    return out;
}
void check_vk(VkResult r, const char* what) {
    if (r != VK_SUCCESS) {
        throw std::runtime_error(
            std::string(what) + " failed with VkResult " +
            std::to_string(static_cast<int>(r)));
    }
}

#if defined(_WIN32)
using LibHandle = HMODULE;
LibHandle load_vulkan_library() { return LoadLibraryA("vulkan-1.dll"); }
void unload_vulkan_library(LibHandle h) { if (h) FreeLibrary(h); }
template <typename T>
T load_vk_symbol(LibHandle h, const char* name) {
    return reinterpret_cast<T>(GetProcAddress(h, name));
}
#else
using LibHandle = void*;
LibHandle load_vulkan_library() { return dlopen("libvulkan.so.1", RTLD_NOW); }
void unload_vulkan_library(LibHandle h) { if (h) dlclose(h); }
template <typename T>
T load_vk_symbol(LibHandle h, const char* name) {
    return reinterpret_cast<T>(dlsym(h, name));
}
#endif

void precheck_stdin_pipe() {
#if defined(_WIN32)
    HANDLE input = GetStdHandle(STD_INPUT_HANDLE);
    if (input == nullptr || input == INVALID_HANDLE_VALUE) {
        throw std::runtime_error("invalid stdin handle");
    }
    if (GetFileType(input) != FILE_TYPE_PIPE) {
        throw std::runtime_error(
            "controlled stdin handshake requires stdin to be a pipe");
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
            std::string(stage) + ": stdin must be a pipe");
    }
    const auto deadline =
        std::chrono::steady_clock::now() + std::chrono::seconds(30);
    for (;;) {
        if (std::chrono::steady_clock::now() >= deadline) {
            throw std::runtime_error(
                std::string(stage) + ": timeout waiting for handshake byte");
        }
        DWORD available = 0;
        if (!PeekNamedPipe(input, nullptr, 0, nullptr, &available, nullptr)) {
            DWORD err = GetLastError();
            if (err == ERROR_BROKEN_PIPE) {
                throw std::runtime_error(std::string(stage) + ": stdin EOF");
            }
            throw std::runtime_error(
                std::string(stage) + ": PeekNamedPipe failed " +
                std::to_string(err));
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
        Sleep(1);
    }
#else
    (void)expected;
    throw std::runtime_error(std::string(stage) + ": unsupported platform");
#endif
}

std::vector<uint8_t> read_binary_file(const std::string& path, uint64_t cap) {
    std::ifstream in(path, std::ios::binary | std::ios::ate);
    if (!in) throw std::runtime_error("cannot open file: " + path);
    std::streamoff end = in.tellg();
    if (end < 0) throw std::runtime_error("cannot size file: " + path);
    uint64_t size = static_cast<uint64_t>(end);
    if (size > cap) throw std::runtime_error("file exceeds size cap: " + path);
    in.seekg(0, std::ios::beg);
    std::vector<uint8_t> bytes(static_cast<size_t>(size));
    if (size > 0 &&
        !in.read(reinterpret_cast<char*>(bytes.data()),
                 static_cast<std::streamsize>(size))) {
        throw std::runtime_error("short read: " + path);
    }
    return bytes;
}

void write_new_binary_file(const std::string& path, const uint8_t* data,
                           size_t size, const char* label) {
#if defined(_WIN32)
    HANDLE h = CreateFileA(path.c_str(), GENERIC_WRITE, 0, nullptr,
                           CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h == INVALID_HANDLE_VALUE) {
        throw std::runtime_error(
            std::string("cannot exclusively create ") + label + ": " + path);
    }
    bool ok = true;
    size_t off = 0;
    while (ok && off < size) {
        DWORD chunk = static_cast<DWORD>(
            std::min<size_t>(size - off, 1ULL << 20));
        DWORD wrote = 0;
        if (!WriteFile(h, data + off, chunk, &wrote, nullptr) ||
            wrote != chunk) {
            ok = false;
        } else {
            off += wrote;
        }
    }
    if (ok && !FlushFileBuffers(h)) ok = false;
    if (!CloseHandle(h)) ok = false;
    if (!ok) {
        DeleteFileA(path.c_str());
        throw std::runtime_error(
            std::string("failed checked write/close for ") + label + ": " +
            path);
    }
#else
    int fd = ::open(path.c_str(), O_WRONLY | O_CREAT | O_EXCL, 0644);
    if (fd < 0) {
        throw std::runtime_error(
            std::string("cannot exclusively create ") + label + ": " + path);
    }
    bool ok = true;
    size_t off = 0;
    while (ok && off < size) {
        ssize_t n = ::write(fd, data + off, size - off);
        if (n <= 0) {
            ok = false;
        } else {
            off += static_cast<size_t>(n);
        }
    }
    if (ok && ::fsync(fd) != 0) ok = false;
    if (::close(fd) != 0) ok = false;
    if (!ok) {
        ::unlink(path.c_str());
        throw std::runtime_error(
            std::string("failed checked write/close for ") + label + ": " +
            path);
    }
#endif
}

std::string normalized_path_key(const std::string& path) {
    std::error_code ec;
    std::filesystem::path p(path);
    std::filesystem::path abs = std::filesystem::absolute(p, ec);
    if (ec) abs = p;
    std::filesystem::path canon = std::filesystem::weakly_canonical(abs, ec);
    if (ec) canon = abs.lexically_normal();
    std::string key = canon.generic_string();
#if defined(_WIN32)
    std::transform(key.begin(), key.end(), key.begin(),
                   [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
#endif
    return key;
}

struct Args {
    std::string mode;
    bool reset_x = false;
    bool reset_y = false;
    std::string input;
    std::string output;
    std::string stats;
    std::string spv_dir;
    std::string variant = "auto";
    uint32_t repeat = 1u;
};

void print_usage() {
    std::printf(
        "usage: iir24_vulkan <exact|reset-x|reset-y> --input <in.bin> "
        "--output <out.bin> [--spv-dir <dir>] --stats <stats.json> "
        "[--variant auto|device|host] [--repeat 1..8]\n");
}

Args parse_args(int argc, char** argv) {
    if (argc < 2) throw std::runtime_error("missing mode");
    Args args;
    args.mode = argv[1];
    if (args.mode != "exact" && args.mode != "reset-x" &&
        args.mode != "reset-y") {
        throw std::runtime_error("mode must be exact, reset-x or reset-y");
    }
    args.reset_x = args.mode == "reset-x";
    args.reset_y = args.mode == "reset-y";
    bool have_input = false, have_output = false, have_stats = false;
    bool have_repeat = false;
    for (int i = 2; i < argc; ++i) {
        std::string flag = argv[i];
        if (flag == "--help" || flag == "-h") {
            print_usage();
            std::exit(0);
        }
        if (i + 1 >= argc) {
            throw std::runtime_error("missing value for " + flag);
        }
        std::string value = argv[++i];
        if (flag == "--input") {
            if (have_input) throw std::runtime_error("duplicate --input");
            args.input = value;
            have_input = true;
        } else if (flag == "--output") {
            if (have_output) throw std::runtime_error("duplicate --output");
            args.output = value;
            have_output = true;
        } else if (flag == "--stats") {
            if (have_stats) throw std::runtime_error("duplicate --stats");
            args.stats = value;
            have_stats = true;
        } else if (flag == "--spv-dir") {
            args.spv_dir = value;
        } else if (flag == "--variant") {
            if (value != "auto" && value != "device" && value != "host") {
                throw std::runtime_error(
                    "--variant must be auto, device or host");
            }
            args.variant = value;
        } else if (flag == "--repeat") {
            if (have_repeat) throw std::runtime_error("duplicate --repeat");
            if (value.empty() ||
                value.find_first_not_of("0123456789") != std::string::npos) {
                throw std::runtime_error(
                    "--repeat must be an integer in 1..8");
            }
            const unsigned long parsed = std::strtoul(value.c_str(),
                                                      nullptr, 10);
            if (parsed < 1UL || parsed > kDir24MaxRepeats) {
                throw std::runtime_error(
                    "--repeat must be an integer in 1..8");
            }
            args.repeat = static_cast<uint32_t>(parsed);
            have_repeat = true;
        } else {
            throw std::runtime_error("unknown flag: " + flag);
        }
    }
    if (!have_input || args.input.empty()) {
        throw std::runtime_error("--input is required");
    }
    if (!have_output || args.output.empty()) {
        throw std::runtime_error("--output is required");
    }
    if (!have_stats) throw std::runtime_error("--stats is required");
    if (args.stats.empty()) {
        throw std::runtime_error("--stats must not be empty");
    }
    return args;
}

void validate_io_paths(const Args& args) {
    if (args.stats.empty()) {
        throw std::runtime_error(
            "--stats path is required and must not be empty");
    }
    std::error_code ec;
    if (!std::filesystem::exists(args.input, ec) ||
        !std::filesystem::is_regular_file(args.input, ec)) {
        throw std::runtime_error("input must be an existing regular file");
    }
    for (const auto& pair : {std::make_pair(args.output, "output"),
                             std::make_pair(args.stats, "stats")}) {
        const std::string& path = pair.first;
        const char* label = pair.second;
        if (path.empty()) {
            throw std::runtime_error(std::string(label) + " path is empty");
        }
        if (std::filesystem::exists(path, ec)) {
            throw std::runtime_error(
                std::string("refusing to overwrite existing ") + label +
                " path: " + path);
        }
        std::filesystem::path parent = std::filesystem::path(path).parent_path();
        if (parent.empty()) parent = ".";
        if (!std::filesystem::exists(parent, ec) ||
            !std::filesystem::is_directory(parent, ec)) {
            throw std::runtime_error(
                std::string(label) + " parent directory does not exist");
        }
    }
    const std::string input_key = normalized_path_key(args.input);
    const std::string output_key = normalized_path_key(args.output);
    const std::string stats_key = normalized_path_key(args.stats);
    if (output_key == input_key || stats_key == input_key ||
        output_key == stats_key) {
        throw std::runtime_error("input/output/stats paths alias");
    }
}

struct InputData {
    uint32_t width = 0;
    uint32_t height = 0;
    uint32_t strip_rows = 0;
    uint32_t strip_count = 0;
    uint32_t flags = 0;
    uint32_t active_mask = 0;
    uint32_t lines = 0;
    float weight[3] = {0.0f, 0.0f, 0.0f};
    float coefficients[24] = {};
    std::vector<float> frame;
    std::vector<float> old_acc;
    bool fused_fma = true;
};

InputData load_input(const std::string& path) {
    std::vector<uint8_t> bytes =
        read_binary_file(path, kMaxInputFileBytes);
    if (bytes.size() < kInputHeaderBytes) {
        throw std::runtime_error("input shorter than IIR10IN1 header");
    }
    if (std::memcmp(bytes.data(), "IIR10IN1", 8) != 0) {
        throw std::runtime_error("bad IIR10IN1 magic");
    }
    InputData in;
    if (read_u32_le(bytes.data() + 8) != 1u) {
        throw std::runtime_error("unsupported IIR10IN1 version");
    }
    in.width = read_u32_le(bytes.data() + 12);
    in.height = read_u32_le(bytes.data() + 16);
    in.strip_rows = read_u32_le(bytes.data() + 20);
    in.flags = read_u32_le(bytes.data() + 24);
    if (in.width == 0u || in.height == 0u ||
        in.width > kDir24MaxDim || in.height > kDir24MaxDim ||
        static_cast<uint64_t>(in.width) * in.height > kDir24MaxPixels) {
        throw std::runtime_error(
            "DIR-24 supports dimensions up to 2048x2048");
    }
    if (in.strip_rows != kStripRowsRequired) {
        throw std::runtime_error("DIR-24 requires header strip_rows == 85");
    }
    if (in.flags != 15u) {
        throw std::runtime_error("DIR-24 requires header flags == 15");
    }
    for (uint32_t i = 0; i < 3u; ++i) {
        in.weight[i] = read_f32_le(bytes.data() + 28 + 4u * i);
        if (!std::isfinite(in.weight[i])) {
            throw std::runtime_error("non-finite weight in input");
        }
    }
    for (uint32_t i = 0; i < 24u; ++i) {
        in.coefficients[i] = read_f32_le(bytes.data() + 40 + 4u * i);
        if (!std::isfinite(in.coefficients[i])) {
            throw std::runtime_error("non-finite coefficient in input");
        }
    }
    const size_t n_values = static_cast<size_t>(in.width) * in.height * 3u;
    const size_t payload_bytes = n_values * sizeof(float);
    if (bytes.size() != kInputHeaderBytes + 2u * payload_bytes) {
        throw std::runtime_error("IIR10IN1 payload size mismatch");
    }
    in.frame.resize(n_values);
    in.old_acc.resize(n_values);
    for (size_t i = 0; i < n_values; ++i) {
        in.frame[i] = read_f32_le(bytes.data() + kInputHeaderBytes + 4u * i);
        in.old_acc[i] = read_f32_le(
            bytes.data() + kInputHeaderBytes + payload_bytes + 4u * i);
    }
    if (!all_finite(in.frame) || !all_finite(in.old_acc)) {
        throw std::runtime_error("non-finite input payload");
    }
    in.active_mask = 7u;
    in.lines = in.width * 3u;
    in.strip_count = (in.height + in.strip_rows - 1u) / in.strip_rows;
    in.fused_fma = true;
    return in;
}

void write_final_output(const std::string& path, const InputData& in) {
    const size_t n = in.frame.size();
    if (in.old_acc.size() != n) {
        throw std::runtime_error("internal output size mismatch");
    }
    // Serialization uses a separate P-byte vector while frame/old_acc
    // remain in scope; excluded from the 2P external arrays scope.
    std::vector<uint8_t> bytes;
    bytes.reserve(n * sizeof(float));
    for (float v : in.old_acc) append_f32(bytes, v);
    if (bytes.size() != n * sizeof(float)) {
        throw std::runtime_error("internal output serialization size mismatch");
    }
    write_new_binary_file(path, bytes.data(), bytes.size(), "output");
}

struct PlanChunk {
    uint32_t index = 0;
    uint32_t y0 = 0;
    uint32_t y1 = 0;
    uint32_t rows = 0;
    uint64_t bytes = 0;
};
struct PlanEntry {
    std::string purpose;
    uint64_t requested = 0;
    bool device_local = false;
};
struct TilePlan {
    uint32_t width = 0, height = 0, strip_rows = 0;
    std::string variant;
    std::string checkpoint_store;
    uint32_t tile_x = 0, tile_y = 0;
    bool dynamic = false;
    std::string mode;
    uint32_t x_tiles = 0, y_tiles = 0, x_tail = 0, y_tail = 0;
    std::vector<std::pair<uint32_t, uint32_t>> x_ranges;
    std::vector<std::pair<uint32_t, uint32_t>> y_ranges;
    std::vector<uint32_t> x_seams, y_seams;
    uint32_t chunk_rows = 0, chunk_count = 0;
    std::vector<PlanChunk> chunks;
    uint64_t max_chunk_bytes = 0;
    uint64_t checkpoint_state_bytes = 0;
    uint64_t checkpoints_total_bytes = 0;
    uint64_t checkpoints_device_bytes = 0;
    uint64_t checkpoints_host_bytes = 0;
    uint64_t fwd_state_bytes = 0, staging_ckpt_bytes = 0;
    uint64_t n_values = 0, n_bytes = 0;
    uint32_t lines = 0, row_lines = 0;
    uint32_t hgroups_max = 0, vgroups_max = 0;
    uint64_t total_groups = 0;
    uint32_t commands = 0, submissions = 0, fence_waits = 0;
    uint32_t barriers = 0;
    uint32_t upload_barriers = 0, compute_global_barriers = 0;
    uint32_t compute_to_transfer_barriers = 0, transfer_to_host_barriers = 0;
    uint32_t copies = 0, coeffs_copy_count = 1;
    uint32_t phase_a_frame_upload = 0;
    uint32_t phase_b_frame_old_upload = 0;
    uint32_t phase_b_readback = 0;
    uint32_t checkpoint_readback = 0, checkpoint_upload = 0;
    uint64_t upload_bytes = 0, readback_bytes = 0;
    uint64_t total_transfer_bytes = 0;
    uint64_t tile_upload_bytes = 0, tile_readback_bytes = 0;
    uint64_t host_pack_calls = 0, host_pack_bytes = 0;
    uint64_t host_unpack_calls = 0, host_unpack_bytes = 0;
    uint32_t map_calls = 0, unmap_calls = 0, staging_blocks = 0;
    std::vector<PlanEntry> entries;
    uint32_t allocation_count = 0, buffer_count = 0;
    uint64_t device_requested_bytes = 0, staging_requested_bytes = 0;
    uint64_t requested_total_bytes = 0, max_requested_block_bytes = 0;
    uint64_t requested_headroom_bytes = 0;
    uint64_t external_arrays_bytes = 0;
    uint64_t external_frame_bytes = 0, external_old_bytes = 0;
    uint64_t external_ckpt_bytes = 0;
    uint64_t write_final_output_serialization_bytes = 0;
    uint64_t total_device_plus_external_requested_bytes = 0;
};

TilePlan make_plan(uint32_t width, uint32_t height, uint32_t strip_rows,
                   const std::string& variant) {
    TilePlan p;
    p.width = width;
    p.height = height;
    p.strip_rows = strip_rows;
    p.variant = variant;
    if (variant != "auto" && variant != "device" && variant != "host") {
        throw std::runtime_error("variant must be auto, device or host");
    }
    if (width == 0u || height == 0u || width > kDir24MaxDim ||
        height > kDir24MaxDim ||
        static_cast<uint64_t>(width) * height > kDir24MaxPixels) {
        throw std::runtime_error(
            "DIR-24 supports dimensions up to 2048x2048");
    }
    if (strip_rows != kStripRowsRequired) {
        throw std::runtime_error("DIR-24 requires strip_rows == 85");
    }
    if (width == 37u && height == 341u) {
        p.tile_x = kPrimaryTileX;
        p.tile_y = kPrimaryTileY;
        p.dynamic = false;
        p.mode = "dir24_qualification_anchor";
    } else if (width == 512u && height == 512u) {
        p.tile_x = kV20TileX;
        p.tile_y = kV20TileY;
        p.dynamic = false;
        p.mode = "v20_comparison_anchor";
    } else {
        uint32_t t_hi = std::min(width, height);
        if (width > 1u && height > 1u) {
            t_hi = std::min(width - 1u, height - 1u);
        }
        if (t_hi == 0u) t_hi = 1u;
        const uint64_t carry = static_cast<uint64_t>(
            std::max(width, height)) * 72ULL;
        bool found = false;
        for (uint32_t t = t_hi; t > 0u; --t) {
            const uint64_t max_tile = std::max(
                static_cast<uint64_t>(t) * height * 12ULL,
                static_cast<uint64_t>(t) * width * 12ULL);
            const uint64_t slot = align16(max_tile);
            const uint64_t upload = 2ULL * slot + 96ULL;
            const uint64_t readback = 2ULL * slot;
            const uint64_t total = 96ULL + 2ULL * max_tile + carry +
                upload + readback;
            if (total + kDir24BudgetSafetyMarginBytes <=
                kDir24BudgetBytes) {
                p.tile_x = t;
                p.tile_y = t;
                found = true;
                break;
            }
        }
        if (!found) {
            throw std::runtime_error(
                "cannot fit dynamic tile plan under 4 MiB budget");
        }
        p.dynamic = true;
        p.mode = "v20_budget_maximized_dynamic";
    }
    p.x_ranges.clear();
    for (uint32_t x = 0u; x < width; x += p.tile_x) {
        p.x_ranges.emplace_back(x, std::min(width, x + p.tile_x));
    }
    p.y_ranges.clear();
    for (uint32_t y = 0u; y < height; y += p.tile_y) {
        p.y_ranges.emplace_back(y, std::min(height, y + p.tile_y));
    }
    p.x_tiles = static_cast<uint32_t>(p.x_ranges.size());
    p.y_tiles = static_cast<uint32_t>(p.y_ranges.size());
    p.x_tail = p.x_ranges.back().second - p.x_ranges.back().first;
    p.y_tail = p.y_ranges.back().second - p.y_ranges.back().first;
    p.x_seams.clear();
    for (size_t i = 1; i < p.x_ranges.size(); ++i) {
        p.x_seams.push_back(p.x_ranges[i].first);
    }
    p.y_seams.clear();
    for (size_t i = 1; i < p.y_ranges.size(); ++i) {
        p.y_seams.push_back(p.y_ranges[i].first);
    }
    const uint64_t vc = static_cast<uint64_t>(width) * 72ULL;
    const uint64_t w12 = static_cast<uint64_t>(width) * 12ULL;
    const uint64_t budget = kDir24RequestedBudgetLimitBytes;
    auto total_for = [&](const std::string& store, uint32_t rows,
                         uint32_t& k_out, uint64_t& total_out) -> bool {
        const uint32_t k = (height + rows - 1u) / rows;
        if (k > kDir24MaxChunks) return false;
        const uint64_t c = static_cast<uint64_t>(rows) * w12;
        uint64_t total = 0;
        if (store == "device") {
            const uint64_t ck_alloc = std::max<uint64_t>(
                16ULL, static_cast<uint64_t>(k - 1u) * vc);
            total = 4ULL * c + ck_alloc + vc + 192ULL;
        } else {
            total = 4ULL * c + 3ULL * vc + 192ULL;
        }
        k_out = k;
        total_out = total;
        return total <= budget;
    };
    auto fill_chunks = [&](uint32_t rows, uint32_t k) {
        std::vector<PlanChunk> chunks;
        chunks.reserve(k);
        for (uint32_t index = 0u; index < k; ++index) {
            PlanChunk chunk;
            chunk.index = index;
            chunk.y0 = index * rows;
            chunk.y1 = std::min(height, chunk.y0 + rows);
            chunk.rows = chunk.y1 - chunk.y0;
            chunk.bytes = static_cast<uint64_t>(chunk.rows) * w12;
            chunks.push_back(chunk);
        }
        return chunks;
    };
    // Common maximum rows: largest rows for which both checkpoint
    // placements fit the cumulative 4 MiB requested budget.  This keeps
    // host and device chunking identical whenever device is feasible.
    uint32_t common_rows = 0u, common_k = 0u;
    uint64_t common_device_total = 0ULL, common_host_total = 0ULL;
    for (uint32_t rows = height; rows > 0u; --rows) {
        uint32_t kd = 0u, kh = 0u;
        uint64_t td = 0ULL, th = 0ULL;
        if (!total_for("device", rows, kd, td)) continue;
        if (!total_for("host", rows, kh, th)) continue;
        common_rows = rows;
        common_k = kd;
        common_device_total = td;
        common_host_total = th;
        break;
    }
    auto host_only_plan = [&](uint32_t& rows_out, uint32_t& k_out,
                              uint64_t& total_out) -> bool {
        for (uint32_t rows = height; rows > 0u; --rows) {
            uint32_t k = 0u;
            uint64_t total = 0ULL;
            if (!total_for("host", rows, k, total)) continue;
            rows_out = rows;
            k_out = k;
            total_out = total;
            return true;
        }
        return false;
    };
    std::vector<PlanChunk> chunks;
    uint32_t chunk_rows = 0u;
    uint64_t plan_total = 0ULL;
    std::string store;
    if (variant == "device") {
        if (common_rows == 0u) {
            throw std::runtime_error(
                "cannot fit device-resident checkpoints under common "
                "cumulative 4 MiB budget");
        }
        store = "device";
        chunk_rows = common_rows;
        chunks = fill_chunks(common_rows, common_k);
        plan_total = common_device_total;
    } else if (variant == "host") {
        store = "host";
        if (common_rows != 0u) {
            chunk_rows = common_rows;
            chunks = fill_chunks(common_rows, common_k);
            plan_total = common_host_total;
        } else if (!host_only_plan(chunk_rows, common_k, plan_total)) {
            throw std::runtime_error(
                "cannot fit host-checkpoint plan under cumulative 4 MiB "
                "budget");
        } else {
            chunks = fill_chunks(chunk_rows, common_k);
        }
    } else {
        if (common_rows != 0u) {
            store = "device";
            chunk_rows = common_rows;
            chunks = fill_chunks(common_rows, common_k);
            plan_total = common_device_total;
        } else {
            store = "host";
            if (!host_only_plan(chunk_rows, common_k, plan_total)) {
                throw std::runtime_error(
                    "cannot fit checkpoint plan under cumulative 4 MiB "
                    "budget");
            }
            chunks = fill_chunks(chunk_rows, common_k);
        }
    }
    p.checkpoint_store = store;
    p.chunk_rows = chunk_rows;
    p.chunks = chunks;
    p.chunk_count = static_cast<uint32_t>(chunks.size());
    p.max_chunk_bytes = 0;
    for (const PlanChunk& c : chunks) {
        p.max_chunk_bytes = std::max(p.max_chunk_bytes, c.bytes);
    }
    p.checkpoint_state_bytes = vc;
    p.checkpoints_total_bytes =
        (p.chunk_count > 0u ? static_cast<uint64_t>(p.chunk_count - 1u)
                            : 0ULL) * vc;
    if (store == "device") {
        p.checkpoints_device_bytes = std::max<uint64_t>(
            16ULL, p.checkpoints_total_bytes);
        p.checkpoints_host_bytes = 0;
        p.fwd_state_bytes = 0;
        p.staging_ckpt_bytes = 0;
    } else {
        p.checkpoints_device_bytes = 0;
        p.checkpoints_host_bytes = p.checkpoints_total_bytes;
        p.fwd_state_bytes = vc;
        p.staging_ckpt_bytes = vc;
    }
    p.n_values = static_cast<uint64_t>(width) * height * 3ULL;
    p.n_bytes = p.n_values * sizeof(float);
    p.lines = width * 3u;
    p.row_lines = height * 3u;
    p.entries.clear();
    p.entries.push_back({"coeffs", 96ULL, true});
    p.entries.push_back({"band_acc", 2ULL * p.max_chunk_bytes, true});
    if (store == "device") {
        p.entries.push_back({
            "checkpoints", p.checkpoints_device_bytes, true});
        p.entries.push_back({"vcarry_backward", vc, true});
        p.entries.push_back({"staging_upload",
                             2ULL * p.max_chunk_bytes, false});
        p.entries.push_back({"staging_coeffs", 96ULL, false});
        p.staging_blocks = 2u;
        p.map_calls = 2u;
    } else {
        p.entries.push_back({"fwd_state", p.fwd_state_bytes, true});
        p.entries.push_back({"vcarry_backward", vc, true});
        p.entries.push_back({"staging_upload",
                             2ULL * p.max_chunk_bytes, false});
        p.entries.push_back({"staging_ckpt", p.staging_ckpt_bytes, false});
        p.entries.push_back({"staging_coeffs", 96ULL, false});
        p.staging_blocks = 3u;
        p.map_calls = 3u;
    }
    p.unmap_calls = p.map_calls;
    p.device_requested_bytes = 0;
    p.staging_requested_bytes = 0;
    p.max_requested_block_bytes = 0;
    for (const PlanEntry& e : p.entries) {
        if (e.device_local) {
            p.device_requested_bytes += e.requested;
        } else {
            p.staging_requested_bytes += e.requested;
        }
        p.max_requested_block_bytes = std::max(
            p.max_requested_block_bytes, e.requested);
    }
    p.requested_total_bytes =
        p.device_requested_bytes + p.staging_requested_bytes;
    if (p.requested_total_bytes > kDir24RequestedBudgetLimitBytes) {
        throw std::runtime_error(
            "requested plan exceeds cumulative 4 MiB budget");
    }
    p.allocation_count = static_cast<uint32_t>(p.entries.size());
    p.buffer_count = p.allocation_count;
    p.requested_headroom_bytes =
        kDir24RequestedBudgetLimitBytes - p.requested_total_bytes;
    p.external_frame_bytes = p.n_bytes;
    p.external_old_bytes = p.n_bytes;
    p.external_ckpt_bytes =
        (store == "host") ? p.checkpoints_host_bytes : 0ULL;
    p.external_arrays_bytes =
        p.external_frame_bytes + p.external_old_bytes + p.external_ckpt_bytes;
    p.write_final_output_serialization_bytes = p.n_bytes;
    p.total_device_plus_external_requested_bytes =
        p.requested_total_bytes + p.external_arrays_bytes;
    p.commands = 4u * p.chunk_count;
    p.submissions = 2u * p.chunk_count;
    p.fence_waits = p.submissions;
    p.upload_barriers = 2u * p.chunk_count;
    p.compute_global_barriers = 4u * p.chunk_count;
    if (store == "device") {
        p.compute_to_transfer_barriers = p.chunk_count;
        p.transfer_to_host_barriers = p.chunk_count;
    } else {
        p.compute_to_transfer_barriers = 2u * p.chunk_count - 1u;
        p.transfer_to_host_barriers = 2u * p.chunk_count - 1u;
    }
    p.barriers = p.upload_barriers + p.compute_global_barriers +
        p.compute_to_transfer_barriers + p.transfer_to_host_barriers;
    p.coeffs_copy_count = 1u;
    p.phase_a_frame_upload = p.chunk_count;
    p.phase_b_frame_old_upload = p.chunk_count;
    p.phase_b_readback = p.chunk_count;
    p.checkpoint_readback =
        (store == "host") ? p.chunk_count - 1u : 0u;
    p.checkpoint_upload =
        (store == "host") ? p.chunk_count - 1u : 0u;
    p.copies = p.coeffs_copy_count + p.phase_a_frame_upload +
        p.phase_b_frame_old_upload + p.phase_b_readback +
        p.checkpoint_readback + p.checkpoint_upload;
    p.upload_bytes = 96ULL + 3ULL * p.n_bytes +
        ((store == "host") ? p.checkpoints_host_bytes : 0ULL);
    p.readback_bytes = p.n_bytes +
        ((store == "host") ? p.checkpoints_host_bytes : 0ULL);
    p.total_transfer_bytes = p.upload_bytes + p.readback_bytes;
    p.tile_upload_bytes = p.upload_bytes - 96ULL;
    p.tile_readback_bytes = p.readback_bytes;
    p.host_pack_calls = 3ULL * p.chunk_count + p.checkpoint_upload;
    p.host_pack_bytes = 3ULL * p.n_bytes +
        ((store == "host") ? p.checkpoints_host_bytes : 0ULL);
    p.host_unpack_calls = p.chunk_count + p.checkpoint_readback;
    p.host_unpack_bytes = p.n_bytes +
        ((store == "host") ? p.checkpoints_host_bytes : 0ULL);
    p.hgroups_max = 0;
    p.total_groups = 0;
    for (const PlanChunk& c : p.chunks) {
        const uint32_t groups =
            (c.rows * 3u + kWorkgroupSize - 1u) / kWorkgroupSize;
        p.hgroups_max = std::max(p.hgroups_max, groups);
        p.total_groups += 2ULL * groups;
    }
    p.vgroups_max = (width * 3u + kWorkgroupSize - 1u) / kWorkgroupSize;
    p.total_groups +=
        2ULL * p.chunk_count * static_cast<uint64_t>(p.vgroups_max);
    (void)plan_total;
    return p;
}
#define IIR24_VK_FUNCS(X) \
    X(vkGetInstanceProcAddr) \
    X(vkCreateInstance) \
    X(vkDestroyInstance) \
    X(vkEnumeratePhysicalDevices) \
    X(vkGetPhysicalDeviceProperties) \
    X(vkGetPhysicalDeviceMemoryProperties) \
    X(vkGetPhysicalDeviceMemoryProperties2) \
    X(vkGetPhysicalDeviceProperties2) \
    X(vkGetPhysicalDeviceQueueFamilyProperties) \
    X(vkEnumerateDeviceExtensionProperties) \
    X(vkCreateDevice) \
    X(vkDestroyDevice) \
    X(vkGetDeviceQueue) \
    X(vkCreateCommandPool) \
    X(vkDestroyCommandPool) \
    X(vkAllocateCommandBuffers) \
    X(vkFreeCommandBuffers) \
    X(vkCreateFence) \
    X(vkDestroyFence) \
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
    X(vkCreatePipelineLayout) \
    X(vkDestroyPipelineLayout) \
    X(vkCreateComputePipelines) \
    X(vkDestroyPipeline) \
    X(vkCreateDescriptorPool) \
    X(vkDestroyDescriptorPool) \
    X(vkAllocateDescriptorSets) \
    X(vkUpdateDescriptorSets) \
    X(vkCmdBindPipeline) \
    X(vkCmdBindDescriptorSets) \
    X(vkCmdPushConstants) \
    X(vkCmdDispatch) \
    X(vkCmdCopyBuffer) \
    X(vkCmdPipelineBarrier) \
    X(vkBeginCommandBuffer) \
    X(vkEndCommandBuffer) \
    X(vkResetCommandBuffer) \
    X(vkResetFences) \
    X(vkWaitForFences) \
    X(vkQueueSubmit) \
    X(vkQueueWaitIdle) \
    X(vkDeviceWaitIdle)

struct VulkanApi {
#define IIR24_VK_MEMBER(name) PFN_##name name = nullptr;
    IIR24_VK_FUNCS(IIR24_VK_MEMBER)
    void load(LibHandle lib) {
#define IIR24_VK_LOAD(name) \
        name = load_vk_symbol<PFN_##name>(lib, #name); \
        if (!name) throw std::runtime_error("missing Vulkan symbol: " #name);
        IIR24_VK_FUNCS(IIR24_VK_LOAD)
#undef IIR24_VK_LOAD
    }
};
#undef IIR24_VK_MEMBER
#undef IIR24_VK_FUNCS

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
    struct RepeatRecord {
        uint32_t index = 0;
        double phase_a_ms = 0.0;
        double phase_b_ms = 0.0;
        double repeat_wall_ms = 0.0;
        double restore_ms = 0.0;
        double pack_ms = 0.0;
        double unpack_ms = 0.0;
        double elapsed_ms = 0.0;
        double fence_wait_ms = 0.0;
        uint32_t commands = 0;
        uint32_t submissions = 0;
        uint32_t fence_waits = 0;
        uint32_t barriers = 0;
        uint32_t copies = 0;
        uint64_t upload_bytes = 0;
        uint64_t readback_bytes = 0;
        uint64_t host_pack_calls = 0;
        uint64_t host_pack_bytes = 0;
        uint64_t host_unpack_calls = 0;
        uint64_t host_unpack_bytes = 0;
        uint32_t mismatch_words = 0;
        bool identical_to_first = true;
    };
    void load_api_and_device(const TilePlan& plan, const InputData& in);
    void create_command_resources();
    uint32_t find_memory_type(uint32_t bits, VkMemoryPropertyFlags flags) const;
    size_t create_buffer(uint64_t requested, VkBufferUsageFlags usage,
                         VkMemoryPropertyFlags mem_flags,
                         const std::string& purpose);
    std::vector<uint32_t> load_spirv(const std::string& path) const;
    size_t create_pipeline(const std::string& spv_path,
                           const std::vector<uint32_t>& binding_counts,
                           uint32_t push_size, bool fused_fma);
    void create_descriptor_pool();
    void allocate_descriptor_set(size_t index);
    void bind_descriptors_vertical(size_t index,
                                   const std::vector<size_t>& buffers);
    void bind_descriptors_horizontal(size_t index, size_t coeffs,
                                     size_t band_acc);
    void collect_heaps();
    void write_stats(const Args& args, const InputData& in,
                     const TilePlan& plan) const;
    void cmd_barrier(VkPipelineStageFlags src_stage, VkAccessFlags src_access,
                     VkPipelineStageFlags dst_stage, VkAccessFlags dst_access);
    void cmd_dispatch(size_t index, const void* push, uint32_t push_size,
                      uint32_t invocations);

    LibHandle lib_ = nullptr;
    VulkanApi api_;
    bool api_loaded_ = false;
    VkInstance instance_ = VK_NULL_HANDLE;
    VkPhysicalDevice physical_ = VK_NULL_HANDLE;
    VkPhysicalDeviceProperties props_{};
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
    uint64_t active_bytes_ = 0, peak_bytes_ = 0;
    uint64_t active_local_bytes_ = 0, peak_local_bytes_ = 0;
    bool memory_budget_enabled_ = false;
    bool heap_usage_supported_ = false;
    std::vector<HeapInfo> heaps_;
    uint32_t memory_type_device_local_ = 0xFFFFFFFFu;
    uint32_t memory_type_staging_ = 0xFFFFFFFFu;
    VkDeviceSize max_memory_allocation_size_ = 0;
    double elapsed_ms_ = 0.0;
    double fence_wait_ms_total_ = 0.0;
    double stream_wall_ms_ = 0.0;
    double drain_ms_ = 0.0;
    double map_ms_total_ = 0.0;
    double unmap_ms_total_ = 0.0;
    double host_pack_ms_total_ = 0.0;
    double host_unpack_ms_total_ = 0.0;
    uint32_t command_count_ = 0, barrier_count_ = 0;
    uint32_t upload_barrier_count_ = 0, compute_global_barrier_count_ = 0;
    uint32_t compute_to_transfer_barrier_count_ = 0;
    uint32_t transfer_to_host_barrier_count_ = 0;
    uint32_t copy_count_ = 0, coeffs_upload_count_ = 0;
    uint32_t phase_a_frame_upload_count_ = 0;
    uint32_t phase_b_frame_old_upload_count_ = 0;
    uint32_t phase_b_readback_count_ = 0;
    uint32_t checkpoint_readback_count_ = 0;
    uint32_t checkpoint_upload_count_ = 0;
    uint32_t submission_count_ = 0, fence_wait_count_ = 0;
    uint32_t map_count_ = 0, unmap_count_ = 0;
    uint64_t host_pack_calls_ = 0, host_pack_bytes_ = 0;
    uint64_t host_unpack_calls_ = 0, host_unpack_bytes_ = 0;
    bool gpu_wait_failed_ = false;
    size_t buf_coeffs_ = 0, buf_band_acc_ = 0, buf_checkpoints_ = 0;
    size_t buf_fwd_state_ = 0, buf_vcarry_ = 0;
    size_t buf_staging_upload_ = 0, buf_staging_ckpt_ = 0;
    size_t buf_staging_coeffs_ = 0;
    size_t h_pipe_ = 0, v_pipe_ = 0;
    uint64_t upload_bytes_ = 0, readback_bytes_ = 0;
    uint64_t total_transfer_bytes_ = 0;
    uint64_t external_arrays_bytes_ = 0;
    uint64_t external_frame_bytes_ = 0, external_old_bytes_ = 0;
    uint64_t external_ckpt_bytes_ = 0;
    bool reset_x_ = false, reset_y_ = false;
    bool checkpoint_store_device_ = true;
    uint32_t repeat_count_ = 1u;
    double phase_a_ms_total_ = 0.0;
    double phase_b_ms_total_ = 0.0;
    double repeat_restore_ms_total_ = 0.0;
    double repeat_compare_ms_total_ = 0.0;
    uint64_t repeat_restore_array_bytes_ = 0;
    uint64_t repeat_reference_array_bytes_ = 0;
    bool repeat_identical_ = true;
    uint64_t repeat_mismatch_words_ = 0;
    std::vector<RepeatRecord> repeats_;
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
            if (p.dsl) api_.vkDestroyDescriptorSetLayout(device_, p.dsl, nullptr);
        }
        if (desc_pool_) api_.vkDestroyDescriptorPool(device_, desc_pool_, nullptr);
        if (fence_) api_.vkDestroyFence(device_, fence_, nullptr);
        if (cmd_pool_) api_.vkDestroyCommandPool(device_, cmd_pool_, nullptr);
        for (GpuBuffer& b : buffers_) {
            if (b.buffer) api_.vkDestroyBuffer(device_, b.buffer, nullptr);
            if (b.memory) api_.vkFreeMemory(device_, b.memory, nullptr);
        }
        api_.vkDestroyDevice(device_, nullptr);
    }
    if (instance_ && api_loaded_) {
        api_.vkDestroyInstance(instance_, nullptr);
    }
    if (lib_) unload_vulkan_library(lib_);
}

void Prototype::load_api_and_device(const TilePlan& plan,
                                    const InputData& in) {
    (void)in;
    lib_ = load_vulkan_library();
    if (!lib_) throw std::runtime_error("cannot load Vulkan loader library");
    api_.load(lib_);
    api_loaded_ = true;
    VkApplicationInfo app{};
    app.sType = VK_STRUCTURE_TYPE_APPLICATION_INFO;
    app.pApplicationName = "iir24_vulkan";
    app.applicationVersion = 1u;
    app.pEngineName = "iir24_band_fused_streaming";
    app.engineVersion = 1u;
    app.apiVersion = VK_API_VERSION_1_1;
    VkInstanceCreateInfo ici{};
    ici.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO;
    ici.pApplicationInfo = &app;
    check_vk(api_.vkCreateInstance(&ici, nullptr, &instance_),
             "vkCreateInstance");
    uint32_t count = 0;
    check_vk(api_.vkEnumeratePhysicalDevices(instance_, &count, nullptr),
             "vkEnumeratePhysicalDevices(count)");
    if (count == 0u) throw std::runtime_error("no Vulkan physical devices");
    std::vector<VkPhysicalDevice> devices(count);
    check_vk(api_.vkEnumeratePhysicalDevices(instance_, &count, devices.data()),
             "vkEnumeratePhysicalDevices(list)");
    int selected = -1;
    int candidates = 0;
    VkPhysicalDeviceProperties selected_props{};
    uint32_t selected_family = 0xFFFFFFFFu;
    for (uint32_t i = 0; i < count; ++i) {
        VkPhysicalDeviceProperties p{};
        api_.vkGetPhysicalDeviceProperties(devices[i], &p);
        if (p.vendorID != kNvidiaVendorId) continue;
        if (!version_at_least(p.apiVersion, 1u, 1u)) continue;
        uint32_t qcount = 0;
        api_.vkGetPhysicalDeviceQueueFamilyProperties(
            devices[i], &qcount, nullptr);
        if (qcount == 0u) continue;
        std::vector<VkQueueFamilyProperties> qprops(qcount);
        api_.vkGetPhysicalDeviceQueueFamilyProperties(
            devices[i], &qcount, qprops.data());
        uint32_t family = 0xFFFFFFFFu;
        for (uint32_t qi = 0; qi < qcount; ++qi) {
            if (qprops[qi].queueCount > 0u &&
                (qprops[qi].queueFlags & VK_QUEUE_COMPUTE_BIT) != 0u) {
                family = qi;
                break;
            }
        }
        if (family == 0xFFFFFFFFu) continue;
        ++candidates;
        selected = static_cast<int>(i);
        selected_props = p;
        selected_family = family;
        if (candidates > 1) {
            throw std::runtime_error(
                "expected exactly one NVIDIA Vulkan 1.1 compute adapter, found multiple");
        }
    }
    if (candidates == 0) {
        throw std::runtime_error(
            "no compatible Vulkan 1.1 NVIDIA compute adapter found");
    }
    physical_ = devices[static_cast<size_t>(selected)];
    props_ = selected_props;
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
    api_.vkGetPhysicalDeviceMemoryProperties(physical_, &mem_props_);
    if (props_.limits.maxStorageBufferRange < plan.max_requested_block_bytes) {
        throw std::runtime_error(
            "required buffer exceeds maxStorageBufferRange");
    }
    if (props_.limits.maxComputeWorkGroupSize[0] < kWorkgroupSize) {
        throw std::runtime_error(
            "maxComputeWorkGroupSize.x below 64");
    }
    if (props_.limits.maxComputeWorkGroupCount[0] <
        std::max(plan.hgroups_max, plan.vgroups_max)) {
        throw std::runtime_error(
            "maxComputeWorkGroupCount.x below required groups");
    }
    uint32_t ext_count = 0;
    check_vk(api_.vkEnumerateDeviceExtensionProperties(
                 physical_, nullptr, &ext_count, nullptr),
             "vkEnumerateDeviceExtensionProperties(count)");
    std::vector<VkExtensionProperties> exts(ext_count);
    if (ext_count > 0u) {
        check_vk(api_.vkEnumerateDeviceExtensionProperties(
                     physical_, nullptr, &ext_count, exts.data()),
                 "vkEnumerateDeviceExtensionProperties(list)");
    }
    bool has_budget_ext = false;
    for (const VkExtensionProperties& e : exts) {
        if (std::strcmp(e.extensionName,
                        VK_EXT_MEMORY_BUDGET_EXTENSION_NAME) == 0) {
            has_budget_ext = true;
        }
    }
    std::vector<const char*> enabled_exts;
    if (has_budget_ext) enabled_exts.push_back(VK_EXT_MEMORY_BUDGET_EXTENSION_NAME);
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
    dci.enabledExtensionCount = static_cast<uint32_t>(enabled_exts.size());
    dci.ppEnabledExtensionNames =
        enabled_exts.empty() ? nullptr : enabled_exts.data();
    check_vk(api_.vkCreateDevice(physical_, &dci, nullptr, &device_),
             "vkCreateDevice");
    memory_budget_enabled_ = has_budget_ext;
    api_.vkGetDeviceQueue(device_, queue_family_, 0u, &queue_);
    memory_type_device_local_ = 0xFFFFFFFFu;
    memory_type_staging_ = 0xFFFFFFFFu;
    for (uint32_t i = 0; i < mem_props_.memoryTypeCount; ++i) {
        const VkMemoryPropertyFlags flags =
            mem_props_.memoryTypes[i].propertyFlags;
        if (memory_type_device_local_ == 0xFFFFFFFFu &&
            (flags & VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT) != 0u) {
            memory_type_device_local_ = i;
        }
        if (memory_type_staging_ == 0xFFFFFFFFu &&
            (flags & VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT) != 0u &&
            (flags & VK_MEMORY_PROPERTY_HOST_COHERENT_BIT) != 0u) {
            memory_type_staging_ = i;
        }
    }
    if (memory_type_device_local_ == 0xFFFFFFFFu ||
        memory_type_staging_ == 0xFFFFFFFFu) {
        throw std::runtime_error(
            "required device-local/staging memory types unavailable");
    }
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

uint32_t Prototype::find_memory_type(
    uint32_t bits, VkMemoryPropertyFlags required) const {
    for (uint32_t i = 0; i < mem_props_.memoryTypeCount; ++i) {
        if ((bits & (1u << i)) == 0u) continue;
        if ((mem_props_.memoryTypes[i].propertyFlags & required) == required) {
            return i;
        }
    }
    throw std::runtime_error("no matching Vulkan memory type");
}

size_t Prototype::create_buffer(uint64_t requested_bytes,
                                VkBufferUsageFlags usage,
                                VkMemoryPropertyFlags memory_flags,
                                const std::string& purpose) {
    if (requested_bytes == 0u) {
        throw std::runtime_error("zero-sized buffer requested: " + purpose);
    }
    if (requested_bytes >
        static_cast<uint64_t>(props_.limits.maxStorageBufferRange)) {
        throw std::runtime_error(
            "requested buffer exceeds maxStorageBufferRange: " + purpose);
    }
    if (requested_bytes > kDir24RequestedBudgetLimitBytes) {
        throw std::runtime_error(
            "requested buffer exceeds cumulative 4 MiB budget limit: " +
            purpose);
    }
    VkBuffer buffer = VK_NULL_HANDLE;
    VkDeviceMemory memory = VK_NULL_HANDLE;
    uint32_t mtype = 0;
    uint64_t allocated = 0;
    try {
        VkBufferCreateInfo bci{};
        bci.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO;
        bci.size = static_cast<VkDeviceSize>(requested_bytes);
        bci.usage = usage;
        bci.sharingMode = VK_SHARING_MODE_EXCLUSIVE;
        check_vk(api_.vkCreateBuffer(device_, &bci, nullptr, &buffer),
                 "vkCreateBuffer");
        VkMemoryRequirements req{};
        api_.vkGetBufferMemoryRequirements(device_, buffer, &req);
        allocated = static_cast<uint64_t>(req.size);
        if (allocated > static_cast<uint64_t>(max_memory_allocation_size_)) {
            throw std::runtime_error(
                "single actual allocation exceeds maxMemoryAllocationSize: " +
                purpose);
        }
        if (allocated > kDir24BudgetBytes) {
            throw std::runtime_error(
                "single actual allocation exceeds fixed 4 MiB VRAM budget: " +
                purpose);
        }
        if (active_bytes_ + allocated > kDir24BudgetBytes) {
            throw std::runtime_error(
                "cumulative actual allocations exceed fixed 4 MiB VRAM "
                "budget: " + purpose);
        }
        mtype = find_memory_type(req.memoryTypeBits, memory_flags);
        VkMemoryAllocateInfo mai{};
        mai.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO;
        mai.allocationSize = req.size;
        mai.memoryTypeIndex = mtype;
        check_vk(api_.vkAllocateMemory(device_, &mai, nullptr, &memory),
                 "vkAllocateMemory");
        check_vk(api_.vkBindBufferMemory(device_, buffer, memory, 0u),
                 "vkBindBufferMemory");
    } catch (...) {
        if (memory) api_.vkFreeMemory(device_, memory, nullptr);
        if (buffer) api_.vkDestroyBuffer(device_, buffer, nullptr);
        throw;
    }
    const bool device_local =
        (mem_props_.memoryTypes[mtype].propertyFlags &
         VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT) != 0u;
    const uint32_t heap_index = mem_props_.memoryTypes[mtype].heapIndex;
    GpuBuffer gpu;
    gpu.buffer = buffer;
    gpu.memory = memory;
    gpu.requested = requested_bytes;
    gpu.allocated = allocated;
    gpu.memory_type = mtype;
    gpu.heap_index = heap_index;
    gpu.device_local = device_local;
    gpu.purpose = purpose;
    buffers_.push_back(gpu);
    active_bytes_ += allocated;
    peak_bytes_ = std::max(peak_bytes_, active_bytes_);
    if (device_local) {
        active_local_bytes_ += allocated;
        peak_local_bytes_ = std::max(peak_local_bytes_, active_local_bytes_);
    }
    AllocRecord rec;
    rec.purpose = purpose;
    rec.requested = requested_bytes;
    rec.allocated = allocated;
    rec.memory_type = mtype;
    rec.heap_index = heap_index;
    rec.device_local = device_local;
    rec.active_bytes_after = active_bytes_;
    rec.peak_bytes_after = peak_bytes_;
    rec.active_local_after = active_local_bytes_;
    rec.peak_local_after = peak_local_bytes_;
    allocations_.push_back(rec);
    return buffers_.size() - 1u;
}

std::vector<uint32_t> Prototype::load_spirv(const std::string& path) const {
    std::vector<uint8_t> bytes =
        read_binary_file(path, 16ULL * 1024ULL * 1024ULL);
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
                                  const std::vector<uint32_t>& binding_counts,
                                  uint32_t push_size, bool fused_fma) {
    std::vector<uint32_t> words = load_spirv(spv_path);
    VkShaderModule module = VK_NULL_HANDLE;
    VkDescriptorSetLayout dsl = VK_NULL_HANDLE;
    VkPipelineLayout layout = VK_NULL_HANDLE;
    VkPipeline pipeline = VK_NULL_HANDLE;
    try {
        VkShaderModuleCreateInfo smci{};
        smci.sType = VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO;
        smci.codeSize = words.size() * sizeof(uint32_t);
        smci.pCode = words.data();
        check_vk(api_.vkCreateShaderModule(device_, &smci, nullptr, &module),
                 "vkCreateShaderModule");
        std::vector<VkDescriptorSetLayoutBinding> bindings(
            binding_counts.size());
        for (uint32_t i = 0; i < binding_counts.size(); ++i) {
            bindings[i].binding = i;
            bindings[i].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
            bindings[i].descriptorCount = binding_counts[i];
            bindings[i].stageFlags = VK_SHADER_STAGE_COMPUTE_BIT;
        }
        VkDescriptorSetLayoutCreateInfo dslci{};
        dslci.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO;
        dslci.bindingCount = static_cast<uint32_t>(binding_counts.size());
        dslci.pBindings = bindings.data();
        check_vk(api_.vkCreateDescriptorSetLayout(device_, &dslci, nullptr, &dsl),
                 "vkCreateDescriptorSetLayout");
        VkPushConstantRange pcr{};
        pcr.stageFlags = VK_SHADER_STAGE_COMPUTE_BIT;
        pcr.offset = 0u;
        pcr.size = push_size;
        VkPipelineLayoutCreateInfo plci{};
        plci.sType = VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO;
        plci.setLayoutCount = 1u;
        plci.pSetLayouts = &dsl;
        plci.pushConstantRangeCount = 1u;
        plci.pPushConstantRanges = &pcr;
        check_vk(api_.vkCreatePipelineLayout(device_, &plci, nullptr, &layout),
                 "vkCreatePipelineLayout");
        VkBool32 fused = fused_fma ? VK_TRUE : VK_FALSE;
        VkSpecializationMapEntry entry{};
        entry.constantID = 0u;
        entry.offset = 0u;
        entry.size = sizeof(fused);
        VkSpecializationInfo spec{};
        spec.mapEntryCount = 1u;
        spec.pMapEntries = &entry;
        spec.dataSize = sizeof(fused);
        spec.pData = &fused;
        VkComputePipelineCreateInfo cpci{};
        cpci.sType = VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO;
        cpci.stage.sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
        cpci.stage.stage = VK_SHADER_STAGE_COMPUTE_BIT;
        cpci.stage.module = module;
        cpci.stage.pName = "main";
        cpci.layout = layout;
        cpci.stage.pSpecializationInfo = &spec;
        check_vk(api_.vkCreateComputePipelines(
                     device_, VK_NULL_HANDLE, 1u, &cpci, nullptr, &pipeline),
                 "vkCreateComputePipelines");
        api_.vkDestroyShaderModule(device_, module, nullptr);
    } catch (...) {
        if (pipeline) api_.vkDestroyPipeline(device_, pipeline, nullptr);
        if (layout) api_.vkDestroyPipelineLayout(device_, layout, nullptr);
        if (dsl) api_.vkDestroyDescriptorSetLayout(device_, dsl, nullptr);
        if (module) api_.vkDestroyShaderModule(device_, module, nullptr);
        throw;
    }
    Pipeline p;
    p.dsl = dsl;
    p.layout = layout;
    p.pipeline = pipeline;
    pipelines_.push_back(p);
    return pipelines_.size() - 1u;
}

void Prototype::create_descriptor_pool() {
    VkDescriptorPoolSize size{};
    size.type = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
    size.descriptorCount = 64u;
    VkDescriptorPoolCreateInfo pci{};
    pci.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO;
    pci.maxSets = 2u;
    pci.poolSizeCount = 1u;
    pci.pPoolSizes = &size;
    check_vk(api_.vkCreateDescriptorPool(device_, &pci, nullptr, &desc_pool_),
             "vkCreateDescriptorPool");
}

void Prototype::allocate_descriptor_set(size_t index) {
    VkDescriptorSetLayout dsl = pipelines_[index].dsl;
    VkDescriptorSetAllocateInfo ai{};
    ai.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO;
    ai.descriptorPool = desc_pool_;
    ai.descriptorSetCount = 1u;
    ai.pSetLayouts = &dsl;
    check_vk(api_.vkAllocateDescriptorSets(device_, &ai,
                                           &pipelines_[index].set),
             "vkAllocateDescriptorSets");
}

void Prototype::bind_descriptors_vertical(
        size_t index, const std::vector<size_t>& buffer_indices) {
    if (buffer_indices.size() != 4u) {
        throw std::runtime_error("vertical descriptor binding count mismatch");
    }
    VkDescriptorBufferInfo infos[4]{};
    VkWriteDescriptorSet writes[4]{};
    for (uint32_t i = 0; i < 4u; ++i) {
        infos[i].buffer = buffers_[buffer_indices[i]].buffer;
        infos[i].offset = 0u;
        infos[i].range = VK_WHOLE_SIZE;
        writes[i].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
        writes[i].dstSet = pipelines_[index].set;
        writes[i].dstBinding = i;
        writes[i].descriptorCount = 1u;
        writes[i].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
        writes[i].pBufferInfo = &infos[i];
    }
    api_.vkUpdateDescriptorSets(device_, 4u, writes, 0u, nullptr);
}

void Prototype::bind_descriptors_horizontal(
        size_t index, size_t coeffs, size_t band_acc) {
    VkDescriptorBufferInfo scalar_infos[2]{};
    VkWriteDescriptorSet writes[2]{};
    scalar_infos[0].buffer = buffers_[coeffs].buffer;
    scalar_infos[0].offset = 0u;
    scalar_infos[0].range = VK_WHOLE_SIZE;
    scalar_infos[1].buffer = buffers_[band_acc].buffer;
    scalar_infos[1].offset = 0u;
    scalar_infos[1].range = VK_WHOLE_SIZE;
    for (uint32_t i = 0; i < 2u; ++i) {
        writes[i].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
        writes[i].dstSet = pipelines_[index].set;
        writes[i].dstBinding = i;
        writes[i].descriptorCount = 1u;
        writes[i].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
        writes[i].pBufferInfo = &scalar_infos[i];
    }
    api_.vkUpdateDescriptorSets(device_, 2u, writes, 0u, nullptr);
}

void Prototype::collect_heaps() {
    heaps_.clear();
    heap_usage_supported_ = false;
    VkPhysicalDeviceMemoryBudgetPropertiesEXT budget{};
    VkPhysicalDeviceMemoryProperties2 mp2{};
    bool have_budget = false;
    if (memory_budget_enabled_) {
        budget.sType =
            VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MEMORY_BUDGET_PROPERTIES_EXT;
        mp2.sType =
            VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MEMORY_PROPERTIES_2;
        mp2.pNext = &budget;
        api_.vkGetPhysicalDeviceMemoryProperties2(physical_, &mp2);
        have_budget = true;
        heap_usage_supported_ = true;
    }
    const VkPhysicalDeviceMemoryProperties& mp =
        have_budget ? mp2.memoryProperties : mem_props_;
    for (uint32_t i = 0; i < mp.memoryHeapCount; ++i) {
        HeapInfo h;
        h.size = mp.memoryHeaps[i].size;
        h.device_local =
            (mp.memoryHeaps[i].flags & VK_MEMORY_HEAP_DEVICE_LOCAL_BIT) != 0u;
        if (have_budget) {
            h.has_usage = true;
            h.usage = budget.heapUsage[i];
            h.budget = budget.heapBudget[i];
        }
        heaps_.push_back(h);
    }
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

void Prototype::cmd_dispatch(size_t index, const void* push_data,
                             uint32_t push_size, uint32_t invocations) {
    Pipeline& p = pipelines_[index];
    uint32_t groups =
        (invocations + kWorkgroupSize - 1u) / kWorkgroupSize;
    api_.vkCmdBindPipeline(cmd_, VK_PIPELINE_BIND_POINT_COMPUTE, p.pipeline);
    api_.vkCmdBindDescriptorSets(cmd_, VK_PIPELINE_BIND_POINT_COMPUTE,
                                 p.layout, 0u, 1u, &p.set, 0u, nullptr);
    api_.vkCmdPushConstants(cmd_, p.layout, VK_SHADER_STAGE_COMPUTE_BIT,
                            0u, push_size, push_data);
    api_.vkCmdDispatch(cmd_, groups, 1u, 1u);
    ++command_count_;
}

void Prototype::write_stats(const Args& args, const InputData& in,
                            const TilePlan& plan) const {
    if (args.stats.empty()) {
        throw std::runtime_error(
            "--stats path is required and must not be empty");
    }
    uint64_t requested_total = 0;
    for (const AllocRecord& a : allocations_) {
        requested_total += a.requested;
    }
    const uint64_t budget_headroom =
        (peak_bytes_ <= kDir24BudgetBytes)
            ? (kDir24BudgetBytes - peak_bytes_) : 0ULL;
    const bool store_device = plan.checkpoint_store == "device";
    std::ostringstream out;
    out.precision(std::numeric_limits<double>::max_digits10);
    out << "{\n";
    out << "  \"result\": \"ok\",\n";
    out << "  \"prototype\": \"iir24_band_fused_v1\",\n";
    out << "  \"module\": \"iir24\",\n";
    out << "  \"variant\": \"" << json_escape(plan.variant) << "\",\n";
    out << "  \"checkpoint_store\": \""
        << json_escape(plan.checkpoint_store) << "\",\n";
    out << "  \"mode\": \"" << json_escape(args.mode) << "\",\n";
    out << "  \"width\": " << in.width << ",\n";
    out << "  \"height\": " << in.height << ",\n";
    out << "  \"strip_rows\": " << in.strip_rows << ",\n";
    out << "  \"strip_count\": " << plan.y_tiles << ",\n";
    out << "  \"lines\": " << plan.lines << ",\n";
    out << "  \"row_lines\": " << plan.row_lines << ",\n";
    out << "  \"flags\": " << in.flags << ",\n";
    out << "  \"active_mask\": " << in.active_mask << ",\n";
    out << "  \"fused_fma\": " << (in.fused_fma ? "true" : "false") << ",\n";
    out << "  \"input_format\": \"IIR10IN1\",\n";
    out << "  \"output_format\": \"raw_f32_le\",\n";
    out << "  \"output_count\": " << plan.n_values << ",\n";
    out << "  \"output_bytes\": " << plan.n_bytes << ",\n";
    out << "  \"tile_x\": " << plan.tile_x << ",\n";
    out << "  \"tile_y\": " << plan.tile_y << ",\n";
    out << "  \"dynamic_tiling\": {"
           "\"mode\": \"" << plan.mode << "\", "
           "\"dynamic\": " << (plan.dynamic ? "true" : "false") << ", "
           "\"budget_bytes\": " << kDir24BudgetBytes << ", "
           "\"budget_safety_margin_bytes\": "
        << kDir24BudgetSafetyMarginBytes << ", "
           "\"requested_budget_limit_bytes\": "
        << kDir24RequestedBudgetLimitBytes << ", "
           "\"tile_x\": " << plan.tile_x << ", "
           "\"tile_y\": " << plan.tile_y << ", "
           "\"x_tiles\": " << plan.x_tiles << ", "
           "\"y_tiles\": " << plan.y_tiles << ", "
           "\"x_tail\": " << plan.x_tail << ", "
           "\"y_tail\": " << plan.y_tail << ", "
           "\"checkpoint_store\": \"" << plan.checkpoint_store << "\", "
           "\"chunk_rows\": " << plan.chunk_rows << ", "
           "\"chunk_count\": " << plan.chunk_count << ", "
           "\"max_chunk_bytes\": " << plan.max_chunk_bytes << ", "
           "\"checkpoint_state_bytes\": " << plan.checkpoint_state_bytes
        << ", "
           "\"checkpoints_total_bytes\": " << plan.checkpoints_total_bytes
        << ", "
           "\"checkpoints_device_bytes\": " << plan.checkpoints_device_bytes
        << ", "
           "\"checkpoints_host_bytes\": " << plan.checkpoints_host_bytes
        << ", "
           "\"external_arrays_bytes\": " << external_arrays_bytes_ << "},\n";
    out << "  \"x_tiles\": " << plan.x_tiles << ",\n";
    out << "  \"y_tiles\": " << plan.y_tiles << ",\n";
    out << "  \"x_tail\": " << plan.x_tail << ",\n";
    out << "  \"y_tail\": " << plan.y_tail << ",\n";
    out << "  \"x_seams\": [";
    for (size_t i = 0; i < plan.x_seams.size(); ++i) {
        if (i) out << ", ";
        out << plan.x_seams[i];
    }
    out << "],\n";
    out << "  \"y_seams\": [";
    for (size_t i = 0; i < plan.y_seams.size(); ++i) {
        if (i) out << ", ";
        out << plan.y_seams[i];
    }
    out << "],\n";
    out << "  \"reset_x\": " << (reset_x_ ? "true" : "false") << ",\n";
    out << "  \"reset_y\": " << (reset_y_ ? "true" : "false") << ",\n";
    out << "  \"negative_control\": "
        << ((reset_x_ || reset_y_) ? "true" : "false") << ",\n";
    out << "  \"protected_entry\": true,\n";
    out << "  \"bare_execution_entry\": false,\n";
    out << "  \"transfer\": {"
           "\"upload_bytes\": " << upload_bytes_ << ", "
           "\"readback_bytes\": " << readback_bytes_ << ", "
           "\"total_transfer_bytes\": "
        << (upload_bytes_ + readback_bytes_) << ", "
           "\"copies\": " << copy_count_ << ", "
           "\"copy_breakdown\": {"
           "\"coeffs\": " << coeffs_upload_count_ << ", "
           "\"phase_a_frame_upload\": " << phase_a_frame_upload_count_ << ", "
           "\"phase_b_frame_old_upload\": "
        << phase_b_frame_old_upload_count_ << ", "
           "\"phase_b_readback\": " << phase_b_readback_count_ << ", "
           "\"checkpoint_readback\": " << checkpoint_readback_count_ << ", "
           "\"checkpoint_upload\": " << checkpoint_upload_count_ << "}, "
           "\"coeffs_copy_count\": " << coeffs_upload_count_ << ", "
           "\"tile_upload_bytes\": "
        << (upload_bytes_ >= 96ULL * repeat_count_
                ? upload_bytes_ - 96ULL * repeat_count_ : 0ULL) << ", "
           "\"tile_readback_bytes\": " << readback_bytes_ << "},\n";
    out << "  \"unpack\": {"
           "\"map_calls\": " << map_count_ << ", "
           "\"unmap_calls\": " << unmap_count_ << ", "
           "\"host_map_calls\": " << map_count_ << ", "
           "\"host_unmap_calls\": " << unmap_count_ << ", "
           "\"host_pack_calls\": " << host_pack_calls_ << ", "
           "\"host_pack_bytes\": " << host_pack_bytes_ << ", "
           "\"host_unpack_calls\": " << host_unpack_calls_ << ", "
           "\"host_unpack_bytes\": " << host_unpack_bytes_ << ", "
           "\"host_pack_includes_first_coeff_load\": true, "
           "\"persistent_mapping\": true, "
           "\"staging_blocks\": " << plan.staging_blocks << "},\n";
    out << "  \"sync\": {"
           "\"commands\": " << command_count_ << ", "
           "\"submissions\": " << submission_count_ << ", "
           "\"fence_waits\": " << fence_wait_count_ << ", "
           "\"barriers\": " << barrier_count_ << ", "
           "\"barrier_breakdown\": {"
           "\"upload_transfer_to_compute\": " << upload_barrier_count_ << ", "
           "\"compute_global\": " << compute_global_barrier_count_ << ", "
           "\"compute_to_transfer\": "
        << compute_to_transfer_barrier_count_ << ", "
           "\"transfer_to_host\": " << transfer_to_host_barrier_count_ << "}, "
           "\"chunk_count\": " << plan.chunk_count << ", "
           "\"chunk_rows\": " << plan.chunk_rows << ", "
           "\"submissions_formula\": \"2*chunk_count\", "
           "\"commands_formula\": \"4*chunk_count\", "
           "\"barriers_formula\": \""
        << (store_device ? "8*chunk_count" : "10*chunk_count - 2") << "\", "
           "\"protected_handshake\": [\"DIR10_READY\", \"G\", "
           "\"DIR10_DRAINED\", \"X\"]},\n";
    out << "  \"batching\": {"
           "\"chunk_count\": " << plan.chunk_count << ", "
           "\"chunk_rows\": " << plan.chunk_rows << ", "
           "\"max_chunk_bytes\": " << plan.max_chunk_bytes << ", "
           "\"checkpoint_store\": \"" << plan.checkpoint_store << "\", "
           "\"submissions_formula\": \"2*chunk_count\", "
           "\"persistent_staging_mapping\": true, "
           "\"staging_blocks\": " << plan.staging_blocks << ", "
           "\"chunked_staging\": true, "
           "\"map_calls\": " << map_count_ << ", "
           "\"unmap_calls\": " << unmap_count_ << ", "
           "\"host_pack_calls\": " << host_pack_calls_ << ", "
           "\"host_pack_bytes\": " << host_pack_bytes_ << ", "
           "\"host_unpack_calls\": " << host_unpack_calls_ << ", "
           "\"host_unpack_bytes\": " << host_unpack_bytes_ << "},\n";
    out << "  \"buffer_reuse\": {"
           "\"band_acc_reused_across_chunks_and_phases\": true, "
           "\"checkpoints_gpu_resident\": "
        << (store_device ? "true" : "false") << ", "
           "\"backward_carry_gpu_resident\": true, "
           "\"staging_reused_across_chunks\": true, "
           "\"external_old_acc_in_place\": true},\n";
    out << "  \"drain\": {\"drain_ms\": " << drain_ms_
        << ", \"drain_scope\": "
        << "\"host steady_clock of vkQueueWaitIdle after stream_wall end; "
           "drain is outside stream_wall_ms and outside the submit-to-wait "
           "elapsed sum; full process timing is measured externally by the "
           "coordinator\"},\n";
    out << "  \"full_process\": {"
           "\"stream_wall_ms\": " << stream_wall_ms_ << ", "
           "\"stream_wall_boundary\": "
        << "\"host steady_clock from immediately before persistent staging map "
           "to immediately after final readback unmap; includes persistent "
           "staging map/unmap, per-chunk host staging packing/unpacking, "
           "vkQueueSubmit, vkWaitForFences, submitted copies/barriers/"
           "dispatches; excludes handshake waits, final output/stats writes, "
           "CPU finite validation and vkQueueWaitIdle drain\", "
           "\"stream_plus_drain_ms\": "
        << (stream_wall_ms_ + drain_ms_) << ", "
           "\"full_process_measured_in_host\": false, "
           "\"full_process_owner\": \"coordinator_external_measurement\", "
           "\"full_process_note\": "
        << "\"stream_plus_drain_ms is only the host stream wall plus "
           "queue-idle drain subtotal; full process time includes startup, "
           "admission, handshake waits, final output/stats writes and "
           "teardown and is measured externally by the coordinator; host "
           "stats do not claim a full-process measurement\"},\n";
    out << "  \"correctness\": {"
           "\"verification_surface\": \"none\", "
           "\"host_output_finite_checked\": true, "
           "\"reference_comparison_owner\": \"offline_coordinator_qa\", "
           "\"correctness_separate_from_timing\": true, "
           "\"correctness_note\": "
        << "\"host stats verify output finiteness only (verification_surface "
           "none); bitwise FP32 reference comparison, seam/tail checks and "
           "disconnected reset controls are performed offline by the "
           "coordinator/QA and are kept separate from timing and resource "
           "metrics\"},\n";
    out << "  \"timing\": {\n";
    out << "    \"boundary\": \"host steady_clock per submission from "
           "immediately before vkQueueSubmit to immediately after "
           "vkWaitForFences, summed over all chunk submissions; includes the "
           "submitted upload copies, barriers, compute dispatches, readback "
           "copies and fence wait; excludes host persistent map/unmap, "
           "staging packing/unpacking, DIR10_READY/G and DIR10_DRAINED/X "
           "handshake waits, final output/stats writes, CPU finite validation "
           "and vkQueueWaitIdle drain; it is submit-to-wait elapsed time, not "
           "pure fence wait\",\n";
    out << "    \"stream_wall_boundary\": \"host steady_clock from immediately "
           "before persistent staging map to immediately after final readback "
           "unmap; includes persistent staging map/unmap, per-chunk host "
           "staging packing/unpacking, vkQueueSubmit, vkWaitForFences, "
           "submitted copies/barriers/dispatches; excludes handshake waits, "
           "final output/stats writes, CPU finite validation and "
           "vkQueueWaitIdle drain\",\n";
    out << "    \"timing_is_pure_wait\": false,\n";
    out << "    \"elapsed_scope\": \"sum over chunk submissions of "
           "per-submission host steady_clock from immediately before "
           "vkQueueSubmit to immediately after vkWaitForFences\",\n";
    out << "    \"fence_wait_scope\": \"sum of pure host vkWaitForFences "
           "durations\",\n";
    out << "    \"stream_wall_scope\": \"host steady_clock from immediately "
           "before persistent staging map to immediately after final readback "
           "unmap\",\n";
    out << "    \"elapsed_ms\": " << elapsed_ms_ << ",\n";
    out << "    \"fence_wait_ms_total\": " << fence_wait_ms_total_ << ",\n";
    out << "    \"submit_count\": " << submission_count_ << ",\n";
    out << "    \"fence_wait_count\": " << fence_wait_count_ << ",\n";
    out << "    \"map_ms_total\": " << map_ms_total_ << ",\n";
    out << "    \"unmap_ms_total\": " << unmap_ms_total_ << ",\n";
    out << "    \"host_pack_ms_total\": " << host_pack_ms_total_ << ",\n";
    out << "    \"host_unpack_ms_total\": " << host_unpack_ms_total_ << ",\n";
    out << "    \"host_pack_includes_first_coeff_load\": true,\n";
    out << "    \"timing_components_note\": \"map/unmap and host pack/unpack "
           "durations are separately measured actual host steady_clock "
           "milliseconds; host_pack includes first-chunk coefficient loading; "
           "map+unmap+pack+unpack+elapsed must not exceed stream_wall_ms "
           "(1e-6 ms precision tolerance)\",\n";
    out << "    \"stream_wall_ms\": " << stream_wall_ms_ << ",\n";
    out << "    \"timing_components_precision_ms\": 1e-06\n";
    out << "  },\n";
    out << "  \"repeat_verification\": {"
           "\"repeat_count\": " << repeat_count_ << ", "
           "\"same_process\": true, "
           "\"fixed_workload\": true, "
           "\"input_restored_each_repeat\": "
        << (repeat_count_ > 1u ? "true" : "false") << ", "
           "\"coeffs_uploaded_each_repeat\": true, "
           "\"repeat_identical\": "
        << (repeat_identical_ ? "true" : "false") << ", "
           "\"repeat_mismatch_words_total\": "
        << repeat_mismatch_words_ << ", "
           "\"phase_a_b_include_transfer_and_wait\": true, "
           "\"phase_a_b_scope_note\": \"per-repeat phase_a_ms and "
           "phase_b_ms are host steady_clock wall windows that include host "
           "pack, upload copies, barriers, dispatches, fence wait, readback "
           "and host unpack; they are not pure compute times\", "
           "\"restore_ms_total\": " << repeat_restore_ms_total_ << ", "
           "\"compare_ms_total\": " << repeat_compare_ms_total_ << ", "
           "\"restore_array_bytes\": " << repeat_restore_array_bytes_ << ", "
           "\"reference_array_bytes\": " << repeat_reference_array_bytes_
        << ", "
           "\"verification_only_host_arrays_note\": \"restore and reference "
           "arrays are allocated only when repeat_count > 1 for same-process "
           "fixed-workload determinism checks; they are host verification "
           "arrays excluded from the cumulative device 4 MiB budget and from "
           "external_arrays_bytes, and are reported here separately\", "
           "\"repeats\": [";
    for (size_t i = 0; i < repeats_.size(); ++i) {
        const RepeatRecord& r = repeats_[i];
        out << (i ? ", " : "")
            << "{\"index\": " << r.index
            << ", \"phase_a_ms\": " << r.phase_a_ms
            << ", \"phase_b_ms\": " << r.phase_b_ms
            << ", \"repeat_wall_ms\": " << r.repeat_wall_ms
            << ", \"restore_ms\": " << r.restore_ms
            << ", \"pack_ms\": " << r.pack_ms
            << ", \"unpack_ms\": " << r.unpack_ms
            << ", \"elapsed_ms\": " << r.elapsed_ms
            << ", \"fence_wait_ms\": " << r.fence_wait_ms
            << ", \"commands\": " << r.commands
            << ", \"submissions\": " << r.submissions
            << ", \"fence_waits\": " << r.fence_waits
            << ", \"barriers\": " << r.barriers
            << ", \"copies\": " << r.copies
            << ", \"upload_bytes\": " << r.upload_bytes
            << ", \"readback_bytes\": " << r.readback_bytes
            << ", \"host_pack_calls\": " << r.host_pack_calls
            << ", \"host_pack_bytes\": " << r.host_pack_bytes
            << ", \"host_unpack_calls\": " << r.host_unpack_calls
            << ", \"host_unpack_bytes\": " << r.host_unpack_bytes
            << ", \"mismatch_words\": " << r.mismatch_words
            << ", \"identical_to_first\": "
            << (r.identical_to_first ? "true" : "false") << "}";
    }
    out << "]},\n";
    out << "  \"timing_breakdown\": {"
           "\"phase_a_wall_ms\": " << phase_a_ms_total_ << ", "
           "\"phase_b_wall_ms\": " << phase_b_ms_total_ << ", "
           "\"phase_a_scope\": \"sum over repeats of the Phase A top-down "
           "forward/checkpoint pass host wall window; includes host pack, "
           "upload copies, barriers, dispatches, fence wait and host unpack, "
           "not a pure compute time\", "
           "\"phase_b_scope\": \"sum over repeats of the Phase B bottom-up "
           "horizontal recompute plus vertical forward recompute/backward/mix "
           "pass host wall window; includes host pack, upload copies, "
           "barriers, dispatches, fence wait, readback and host unpack, not a "
           "pure compute time\", "
           "\"transfer_unpack\": {"
           "\"upload_bytes\": " << upload_bytes_ << ", "
           "\"readback_bytes\": " << readback_bytes_ << ", "
           "\"total_transfer_bytes\": "
        << (upload_bytes_ + readback_bytes_) << ", "
           "\"copies\": " << copy_count_ << ", "
           "\"map_ms_total\": " << map_ms_total_ << ", "
           "\"unmap_ms_total\": " << unmap_ms_total_ << ", "
           "\"pack_ms_total\": " << host_pack_ms_total_ << ", "
           "\"unpack_ms_total\": " << host_unpack_ms_total_ << ", "
           "\"note\": \"copy payload bytes are measured; GPU copy time is "
           "inside elapsed_ms and is not separable from compute on this "
           "queue; host pack/unpack/map/unmap milliseconds are separate\"}, "
           "\"sync\": {"
           "\"elapsed_ms\": " << elapsed_ms_ << ", "
           "\"fence_wait_ms_total\": " << fence_wait_ms_total_ << ", "
           "\"submissions\": " << submission_count_ << ", "
           "\"fence_waits\": " << fence_wait_count_ << ", "
           "\"barriers\": " << barrier_count_ << ", "
           "\"note\": \"submit-to-wait elapsed includes submitted copies, "
           "barriers, dispatches and fence wait; pure fence wait is "
           "separate\"}, "
           "\"drain\": {\"drain_ms\": " << drain_ms_ << "}, "
           "\"stream_wall_ms\": " << stream_wall_ms_ << ", "
           "\"stream_plus_drain_ms\": "
        << (stream_wall_ms_ + drain_ms_) << ", "
           "\"guard_windows_ms\": {\"ready_after_ms\": 6000, "
           "\"drained_after_ms\": 1450, \"total_ms\": 7450, "
           "\"measured_in_host\": false, "
           "\"owner\": \"coordinator_external_measurement\"}, "
           "\"process_whole\": {\"full_process_ms\": null, "
           "\"measured_in_host\": false, "
           "\"owner\": \"coordinator_external_measurement\", "
           "\"includes_guard_windows\": true}, "
           "\"original_screening_5pct\": {\"policy\": \"per-pair full-process "
           "reduction >= 5% reported separately\", "
           "\"reported_separately\": true, \"measured_here\": false, "
           "\"owner\": \"coordinator_qa\"}, "
           "\"note\": \"Phase A/Phase B wall windows (including transfer and "
           "wait), transfer/unpack, sync, drain, 6 s + 1.45 s guard windows "
           "and whole-process time are reported separately and are not added "
           "together; V18/V20 have no recompute phase and no separate "
           "queue-idle drain; the original 5% full-process screening is "
           "reported separately\"},\n";
    out << "  \"fixed_vram_budget\": true,\n";
    out << "  \"budget_bytes\": " << kDir24BudgetBytes << ",\n";
    out << "  \"budget_safety_margin_bytes\": "
        << kDir24BudgetSafetyMarginBytes << ",\n";
    out << "  \"requested_budget_limit_bytes\": "
        << kDir24RequestedBudgetLimitBytes << ",\n";
    out << "  \"budget_ok\": true,\n";
    out << "  \"budget_headroom_bytes\": " << budget_headroom << ",\n";
    out << "  \"requested_headroom_bytes\": "
        << plan.requested_headroom_bytes << ",\n";
    out << "  \"cumulative_budget_scope\": \"cumulative actual Vulkan "
           "allocations across all device and staging blocks must stay within "
           "the 4 MiB budget with a 256 KiB safety margin; each block is also "
           "capped at 4 MiB; external host arrays and the sampled process peak "
           "are reported separately\",\n";
    out << "  \"buffer_count\": " << allocations_.size() << ",\n";
    out << "  \"max_buffers\": " << kDir24MaxBuffers << ",\n";
    out << "  \"allocation_count\": " << allocations_.size() << ",\n";
    out << "  \"requested_bytes_total\": " << requested_total << ",\n";
    out << "  \"device_memory_peak_bytes\": " << peak_bytes_ << ",\n";
    out << "  \"device_local_peak_bytes\": " << peak_local_bytes_ << ",\n";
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
    out << "  \"external_arrays\": [";
    out << "\"frame\", \"old_acc\"";
    if (!store_device) out << ", \"checkpoints\"";
    out << "],\n";
    out << "  \"external_arrays_bytes\": " << external_arrays_bytes_ << ",\n";
    out << "  \"external_arrays_breakdown\": {"
           "\"frame\": " << external_frame_bytes_ << ", "
           "\"old_acc\": " << external_old_bytes_ << ", "
           "\"checkpoints\": " << external_ckpt_bytes_ << "},\n";
    out << "  \"external_full_frame_is_process_peak\": false,\n";
    out << "  \"write_final_output_serialization_bytes\": "
        << (in.old_acc.size() * sizeof(float)) << ",\n";
    out << "  \"write_final_output_serialization_excluded\": true,\n";
    out << "  \"frame_and_old_acc_alive_during_write_final_output\": true,\n";
    out << "  \"external_excludes\": [\"write_final_output P-byte "
           "serialization vector\", \"input parsing temporaries\", \"Vulkan "
           "driver/runtime/allocator overhead\", \"heap fragmentation/"
           "metadata\", \"other process memory\"],\n";
    out << "  \"external_scope_note\": \"external_arrays_bytes is the sum of "
           "the host external arrays listed in external_arrays_breakdown "
           "(frame+old_acc, plus checkpoints when checkpoint_store=host); this "
           "is not a full-process host peak and excludes write_final_output's "
           "separate P-byte serialization vector, input parsing temporaries, "
           "Vulkan driver/runtime/allocator overhead, heap fragmentation/"
           "metadata and other process memory\",\n";
    out << "  \"total_device_plus_external_peak_bytes\": "
        << (peak_bytes_ + external_arrays_bytes_) << ",\n";
    out << "  \"total_device_plus_external_is_process_peak\": false,\n";
    out << "  \"total_device_plus_external_scope_note\": "
           "\"total_device_plus_external_peak_bytes is measured cumulative "
           "device peak plus the external host arrays; it is not a full-process "
           "host peak and excludes write_final_output's separate P-byte "
           "serialization vector, input parsing temporaries, Vulkan driver/"
           "runtime/allocator overhead, heap fragmentation/metadata and other "
           "process memory\",\n";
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
        << props_.limits.maxStorageBufferRange
        << ", \"max_compute_work_group_count_x\": "
        << props_.limits.maxComputeWorkGroupCount[0]
        << ", \"max_compute_work_group_size_x\": "
        << props_.limits.maxComputeWorkGroupSize[0]
        << ", \"max_compute_shared_memory_size\": "
        << props_.limits.maxComputeSharedMemorySize
        << ", \"max_memory_allocation_size\": "
        << static_cast<unsigned long long>(max_memory_allocation_size_)
        << "},\n";
    out << "  \"timeouts\": {\"handshake_seconds\": 30, "
           "\"fence_seconds\": 30, \"total_stream_seconds\": 100},\n";
    out << "  \"verification_surface\": \"none\",\n";
    out << "  \"vendor_id\": " << props_.vendorID << ",\n";
    out << "  \"api_version\": " << props_.apiVersion << ",\n";
    out << "  \"queue_family_index\": " << queue_family_ << ",\n";
    out << "  \"memory_type_candidates\": {"
           "\"device_local_first_flags_match\": "
        << memory_type_device_local_
        << ", \"staging_first_flags_match\": " << memory_type_staging_
        << ", \"authoritative_source\": \"allocs[].memory_type_index\", "
           "\"note\": \"top-level indices are only first memory types matching "
           "required property flags; actual per-buffer memory_type_index is in "
           "allocs and authoritative\"},\n";
    out << "  \"model_vs_measured\": {"
           "\"device_allocations\": \"measured\", "
           "\"transfer_bytes\": \"measured_from_recorded_copy_payload_bytes\", "
           "\"sync_counts\": \"measured_from_recorded_vk_commands\", "
           "\"map_unmap_counts\": \"measured_from_recorded_host_calls\", "
           "\"pack_unpack_counts\": \"measured_from_recorded_host_calls\", "
           "\"map_unmap_ms\": \"measured_host_map_unmap_elapsed\", "
           "\"pack_unpack_ms\": \"measured_host_pack_unpack_elapsed\", "
           "\"elapsed_ms\": \"measured_host_submit_to_wait_elapsed\", "
           "\"fence_wait_ms_total\": \"measured_pure_host_vkWaitForFences\", "
           "\"stream_wall_ms\": \"measured_host_stream_wall\", "
           "\"drain_ms\": \"measured_host_queue_idle_drain\", "
           "\"phase_a_wall_ms\": \"measured_host_phase_a_wall_including_"
           "transfer_and_wait\", "
           "\"phase_b_wall_ms\": \"measured_host_phase_b_wall_including_"
           "transfer_and_wait\", "
           "\"repeat_verification\": "
           "\"measured_host_same_process_repeat_identity\", "
           "\"external_arrays_bytes\": \"host_allocation_not_vram\", "
           "\"logical_traffic\": \"model_only_in_iir24_py\", "
           "\"cost_model\": \"model_only_in_iir24_py\", "
           "\"correctness\": \"offline_coordinator_qa_not_host\"},\n";
    out << "  \"measurement_surface\": \"device allocations, copy payload "
           "bytes, sync counts, map/unmap and pack/unpack counts and actual "
           "ms, submit-to-wait elapsed, stream wall, pure fence-wait time and "
           "queue-idle drain, Phase A/Phase B wall (including transfer and "
           "wait) and same-process fixed-workload repeat determinism are "
           "host-measured; logical traffic "
           "and cost estimates are model-only in iir24.py; correctness is "
           "verified offline and kept separate\",\n";
    out << "  \"model_only\": false,\n";
    out << "  \"measured\": true\n";
    out << "}\n";
    const std::string text = out.str();
    write_new_binary_file(
        args.stats, reinterpret_cast<const uint8_t*>(text.data()),
        text.size(), "stats");
}

void Prototype::execute(const Args& args, InputData& in) {
    precheck_stdin_pipe();
    reset_x_ = args.reset_x;
    reset_y_ = args.reset_y;
    command_count_ = 0u;
    barrier_count_ = 0u;
    upload_barrier_count_ = 0u;
    compute_global_barrier_count_ = 0u;
    compute_to_transfer_barrier_count_ = 0u;
    transfer_to_host_barrier_count_ = 0u;
    copy_count_ = 0u;
    coeffs_upload_count_ = 0u;
    phase_a_frame_upload_count_ = 0u;
    phase_b_frame_old_upload_count_ = 0u;
    phase_b_readback_count_ = 0u;
    checkpoint_readback_count_ = 0u;
    checkpoint_upload_count_ = 0u;
    submission_count_ = 0u;
    fence_wait_count_ = 0u;
    map_count_ = 0u;
    unmap_count_ = 0u;
    host_pack_calls_ = 0u;
    host_pack_bytes_ = 0u;
    host_unpack_calls_ = 0u;
    host_unpack_bytes_ = 0u;
    elapsed_ms_ = 0.0;
    fence_wait_ms_total_ = 0.0;
    stream_wall_ms_ = 0.0;
    drain_ms_ = 0.0;
    map_ms_total_ = 0.0;
    unmap_ms_total_ = 0.0;
    host_pack_ms_total_ = 0.0;
    host_unpack_ms_total_ = 0.0;
    upload_bytes_ = 0u;
    readback_bytes_ = 0u;
    total_transfer_bytes_ = 0u;
    gpu_wait_failed_ = false;
    repeat_count_ = args.repeat;
    phase_a_ms_total_ = 0.0;
    phase_b_ms_total_ = 0.0;
    repeat_restore_ms_total_ = 0.0;
    repeat_compare_ms_total_ = 0.0;
    repeat_restore_array_bytes_ = 0u;
    repeat_reference_array_bytes_ = 0u;
    repeat_identical_ = true;
    repeat_mismatch_words_ = 0u;
    repeats_.clear();
    const TilePlan plan = make_plan(in.width, in.height, in.strip_rows,
                                    args.variant);
    checkpoint_store_device_ = plan.checkpoint_store == "device";
    external_frame_bytes_ = plan.external_frame_bytes;
    external_old_bytes_ = plan.external_old_bytes;
    external_ckpt_bytes_ = plan.external_ckpt_bytes;
    external_arrays_bytes_ = plan.external_arrays_bytes;
    const size_t state_floats =
        static_cast<size_t>(in.width) * 3u * 6u;
    const size_t ckpt_bytes = static_cast<size_t>(plan.checkpoint_state_bytes);
    std::vector<float> host_checkpoints;
    if (!checkpoint_store_device_) {
        host_checkpoints.assign(
            static_cast<size_t>(plan.chunk_count > 0u
                ? plan.chunk_count - 1u : 0u) * state_floats, 0.0f);
    }
    load_api_and_device(plan, in);
    create_command_resources();
    const VkBufferUsageFlags device_usage =
        VK_BUFFER_USAGE_STORAGE_BUFFER_BIT |
        VK_BUFFER_USAGE_TRANSFER_SRC_BIT |
        VK_BUFFER_USAGE_TRANSFER_DST_BIT;
    const VkBufferUsageFlags staging_usage =
        VK_BUFFER_USAGE_TRANSFER_SRC_BIT |
        VK_BUFFER_USAGE_TRANSFER_DST_BIT;
    const VkMemoryPropertyFlags device_mem =
        VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT;
    const VkMemoryPropertyFlags staging_mem =
        VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT |
        VK_MEMORY_PROPERTY_HOST_COHERENT_BIT;
    buf_coeffs_ = create_buffer(96ULL, device_usage, device_mem, "coeffs");
    buf_band_acc_ = create_buffer(2ULL * plan.max_chunk_bytes, device_usage,
                                  device_mem, "band_acc");
    if (checkpoint_store_device_) {
        buf_checkpoints_ = create_buffer(
            plan.checkpoints_device_bytes, device_usage, device_mem,
            "checkpoints");
        buf_vcarry_ = create_buffer(plan.checkpoint_state_bytes, device_usage,
                                    device_mem, "vcarry_backward");
        buf_staging_upload_ = create_buffer(
            2ULL * plan.max_chunk_bytes, staging_usage, staging_mem,
            "staging_upload");
        buf_staging_coeffs_ = create_buffer(
            96ULL, staging_usage, staging_mem, "staging_coeffs");
    } else {
        buf_fwd_state_ = create_buffer(plan.fwd_state_bytes, device_usage,
                                       device_mem, "fwd_state");
        buf_vcarry_ = create_buffer(plan.checkpoint_state_bytes, device_usage,
                                    device_mem, "vcarry_backward");
        buf_staging_upload_ = create_buffer(
            2ULL * plan.max_chunk_bytes, staging_usage, staging_mem,
            "staging_upload");
        buf_staging_ckpt_ = create_buffer(plan.staging_ckpt_bytes,
                                          staging_usage, staging_mem,
                                          "staging_ckpt");
        buf_staging_coeffs_ = create_buffer(
            96ULL, staging_usage, staging_mem, "staging_coeffs");
    }
    if (allocations_.size() != plan.entries.size() ||
        allocations_.size() > kDir24MaxBuffers) {
        throw std::runtime_error(
            "DIR-24 buffer count mismatch or exceeds max_buffers");
    }
    for (size_t i = 0; i < plan.entries.size(); ++i) {
        const AllocRecord& a = allocations_[i];
        const PlanEntry& e = plan.entries[i];
        if (a.purpose != e.purpose || a.requested != e.requested ||
            (e.device_local && !a.device_local)) {
            throw std::runtime_error(
                "DIR-24 allocation order/requested mismatch: " + e.purpose);
        }
        if (a.allocated > kDir24BudgetBytes) {
            throw std::runtime_error(
                "DIR-24 single actual allocation exceeds 4 MiB budget: " +
                a.purpose);
        }
    }
    if (peak_bytes_ > kDir24BudgetBytes) {
        throw std::runtime_error(
            "DIR-24 cumulative actual allocations exceed 4 MiB budget");
    }
    std::string spv_dir = args.spv_dir;
    if (!spv_dir.empty() && spv_dir.back() != '/' && spv_dir.back() != '\\') {
        spv_dir.push_back('/');
    }
    h_pipe_ = create_pipeline(
        spv_dir + "iir24_horizontal.spv",
        std::vector<uint32_t>{1u, 1u},
        sizeof(HorizontalPC), in.fused_fma);
    v_pipe_ = create_pipeline(
        spv_dir + "iir24_vertical.spv",
        std::vector<uint32_t>{1u, 1u, 1u, 1u},
        sizeof(VerticalPC), in.fused_fma);
    create_descriptor_pool();
    allocate_descriptor_set(h_pipe_);
    allocate_descriptor_set(v_pipe_);
    bind_descriptors_horizontal(h_pipe_, buf_coeffs_, buf_band_acc_);
    const size_t state_fwd_buf =
        checkpoint_store_device_ ? buf_checkpoints_ : buf_fwd_state_;
    bind_descriptors_vertical(v_pipe_, std::vector<size_t>{
        buf_coeffs_, buf_band_acc_, state_fwd_buf, buf_vcarry_});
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
    auto remaining_stream_ns = [&]() -> uint64_t {
        if (!stream_started) return kDir24TotalStreamTimeoutNs;
        const auto now = std::chrono::steady_clock::now();
        const auto deadline = stream_start +
            std::chrono::nanoseconds(kDir24TotalStreamTimeoutNs);
        if (now >= deadline) return 0ULL;
        return static_cast<uint64_t>(
            std::chrono::duration_cast<std::chrono::nanoseconds>(
                deadline - now).count());
    };
    auto pack_rows = [&](const std::vector<float>& src, uint32_t y0,
                         uint32_t y1, float* dst) {
        const size_t rows = static_cast<size_t>(y1 - y0);
        const size_t row_values = static_cast<size_t>(in.width) * 3u;
        std::memcpy(dst,
                    src.data() + static_cast<size_t>(y0) * row_values,
                    rows * row_values * sizeof(float));
        ++host_pack_calls_;
        host_pack_bytes_ += rows * row_values * sizeof(float);
    };
    auto unpack_rows = [&](const float* src, uint32_t y0, uint32_t y1,
                           std::vector<float>& dst) {
        const size_t rows = static_cast<size_t>(y1 - y0);
        const size_t row_values = static_cast<size_t>(in.width) * 3u;
        std::memcpy(dst.data() + static_cast<size_t>(y0) * row_values,
                    src, rows * row_values * sizeof(float));
        ++host_unpack_calls_;
        host_unpack_bytes_ += rows * row_values * sizeof(float);
    };
    void* upload_map = nullptr;
    void* ckpt_map = nullptr;
    void* coeffs_map = nullptr;
    bool upload_mapped = false;
    bool ckpt_mapped = false;
    bool coeffs_mapped = false;
    uint8_t* upload_base = nullptr;
    uint8_t* ckpt_base = nullptr;
    uint8_t* coeffs_base = nullptr;
    bool first_submit = true;
    auto submit_and_wait = [&]() {
        check_vk(api_.vkEndCommandBuffer(cmd_), "vkEndCommandBuffer");
        check_vk(api_.vkResetFences(device_, 1u, &fence_), "vkResetFences");
        const uint64_t remaining_ns = remaining_stream_ns();
        if (remaining_ns == 0u) {
            throw std::runtime_error(
                "total chunk streaming exceeded 100 s host deadline");
        }
        VkSubmitInfo submit{};
        submit.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO;
        submit.commandBufferCount = 1u;
        submit.pCommandBuffers = &cmd_;
        const auto submit_start = std::chrono::steady_clock::now();
        check_vk(api_.vkQueueSubmit(queue_, 1u, &submit, fence_),
                 "vkQueueSubmit");
        ++submission_count_;
        const uint64_t wait_remaining_ns = remaining_stream_ns();
        uint64_t fence_timeout_ns = 0u;
        if (wait_remaining_ns > 0u) {
            fence_timeout_ns =
                std::min<uint64_t>(kFenceWaitNs, wait_remaining_ns);
        }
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
    };
    auto reset_and_begin = [&]() {
        check_vk(api_.vkResetCommandBuffer(cmd_, 0u),
                 "vkResetCommandBuffer");
        VkCommandBufferBeginInfo bi{};
        bi.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO;
        bi.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
        check_vk(api_.vkBeginCommandBuffer(cmd_, &bi),
                 "vkBeginCommandBuffer");
    };
    auto map_stage = [&](size_t index, void** ptr, bool& mapped) {
        const auto map_start = std::chrono::steady_clock::now();
        check_vk(api_.vkMapMemory(device_, buffers_[index].memory, 0u,
                                  buffers_[index].allocated, 0u, ptr),
                 "vkMapMemory(staging)");
        const auto map_end = std::chrono::steady_clock::now();
        map_ms_total_ +=
            std::chrono::duration<double, std::milli>(
                map_end - map_start).count();
        ++map_count_;
        mapped = true;
    };
    auto unmap_stage = [&](size_t index, bool& mapped) {
        if (!mapped) return;
        const auto unmap_start = std::chrono::steady_clock::now();
        api_.vkUnmapMemory(device_, buffers_[index].memory);
        const auto unmap_end = std::chrono::steady_clock::now();
        unmap_ms_total_ +=
            std::chrono::duration<double, std::milli>(
                unmap_end - unmap_start).count();
        ++unmap_count_;
        mapped = false;
    };
    std::vector<float> initial_old_acc;
    std::vector<float> reference_output;
    if (repeat_count_ > 1u) {
        initial_old_acc = in.old_acc;
        repeat_restore_array_bytes_ =
            static_cast<uint64_t>(initial_old_acc.size()) * sizeof(float);
        reference_output.resize(in.old_acc.size());
        repeat_reference_array_bytes_ =
            static_cast<uint64_t>(reference_output.size()) * sizeof(float);
    }
    std::fprintf(stdout, "DIR10_READY\n");
    std::fflush(stdout);
    wait_for_stdin_byte('G', "DIR10_READY");
    stream_start = std::chrono::steady_clock::now();
    stream_started = true;
    try {
        map_stage(buf_staging_upload_, &upload_map, upload_mapped);
        if (!checkpoint_store_device_) {
            map_stage(buf_staging_ckpt_, &ckpt_map, ckpt_mapped);
        }
        map_stage(buf_staging_coeffs_, &coeffs_map, coeffs_mapped);
        upload_base = static_cast<uint8_t*>(upload_map);
        ckpt_base = static_cast<uint8_t*>(ckpt_map);
        coeffs_base = static_cast<uint8_t*>(coeffs_map);
        const size_t n_floats = in.old_acc.size();
        for (uint32_t rep = 0u; rep < repeat_count_; ++rep) {
            if (stream_started && remaining_stream_ns() == 0u) {
                throw std::runtime_error(
                    "total chunk streaming exceeded 100 s host deadline");
            }
            double restore_ms = 0.0;
            if (repeat_count_ > 1u) {
                const auto restore_start = std::chrono::steady_clock::now();
                if (rep > 0u) {
                    std::copy(initial_old_acc.begin(), initial_old_acc.end(),
                              in.old_acc.begin());
                }
                const auto restore_end = std::chrono::steady_clock::now();
                restore_ms = std::chrono::duration<double, std::milli>(
                    restore_end - restore_start).count();
                repeat_restore_ms_total_ += restore_ms;
            }
            first_submit = true;
            const double prev_pack_ms = host_pack_ms_total_;
            const double prev_unpack_ms = host_unpack_ms_total_;
            const double prev_elapsed_ms = elapsed_ms_;
            const double prev_fence_ms = fence_wait_ms_total_;
            const uint32_t prev_commands = command_count_;
            const uint32_t prev_submissions = submission_count_;
            const uint32_t prev_fence_waits = fence_wait_count_;
            const uint32_t prev_barriers = barrier_count_;
            const uint32_t prev_copies = copy_count_;
            const uint64_t prev_upload = upload_bytes_;
            const uint64_t prev_readback = readback_bytes_;
            const uint64_t prev_pack_calls = host_pack_calls_;
            const uint64_t prev_pack_bytes = host_pack_bytes_;
            const uint64_t prev_unpack_calls = host_unpack_calls_;
            const uint64_t prev_unpack_bytes = host_unpack_bytes_;
            const auto repeat_start = std::chrono::steady_clock::now();
            const auto phase_a_start = repeat_start;
        // Phase A: top-down chunks, horizontal fused + vertical checkpoint.
        for (const PlanChunk& chunk : plan.chunks) {
            if (stream_started && remaining_stream_ns() == 0u) {
                throw std::runtime_error(
                    "total chunk streaming exceeded 100 s host deadline");
            }
            const auto pack_start = std::chrono::steady_clock::now();
            if (first_submit) {
                std::memcpy(coeffs_base, in.coefficients,
                            sizeof(in.coefficients));
            }
            pack_rows(in.frame, chunk.y0, chunk.y1,
                      reinterpret_cast<float*>(upload_base));
            const auto pack_end = std::chrono::steady_clock::now();
            host_pack_ms_total_ +=
                std::chrono::duration<double, std::milli>(
                    pack_end - pack_start).count();
            reset_and_begin();
            if (first_submit) {
                copy_buffer(buf_staging_coeffs_, 0u, buf_coeffs_, 0u,
                            96ULL, true);
                ++coeffs_upload_count_;
                first_submit = false;
            }
            copy_buffer(buf_staging_upload_, 0u, buf_band_acc_, 0u,
                        static_cast<size_t>(chunk.bytes), true);
            ++phase_a_frame_upload_count_;
            cmd_barrier(VK_PIPELINE_STAGE_TRANSFER_BIT,
                        VK_ACCESS_TRANSFER_READ_BIT |
                            VK_ACCESS_TRANSFER_WRITE_BIT,
                        VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                        VK_ACCESS_SHADER_READ_BIT |
                            VK_ACCESS_SHADER_WRITE_BIT);
            ++upload_barrier_count_;
            cmd_barrier(VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                        VK_ACCESS_SHADER_WRITE_BIT,
                        VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                        VK_ACCESS_SHADER_READ_BIT |
                            VK_ACCESS_SHADER_WRITE_BIT);
            ++compute_global_barrier_count_;
            HorizontalPC hpc{};
            hpc.width = in.width;
            hpc.height = in.height;
            hpc.y0 = chunk.y0;
            hpc.y1 = chunk.y1;
            hpc.tile_x = plan.tile_x;
            hpc.active_mask = in.active_mask;
            hpc.reset_x = reset_x_ ? 1u : 0u;
            cmd_dispatch(h_pipe_, &hpc, sizeof(hpc), chunk.rows * 3u);
            cmd_barrier(VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                        VK_ACCESS_SHADER_WRITE_BIT,
                        VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                        VK_ACCESS_SHADER_READ_BIT |
                            VK_ACCESS_SHADER_WRITE_BIT);
            ++compute_global_barrier_count_;
            VerticalPC vpc{};
            vpc.width = in.width;
            vpc.height = in.height;
            vpc.chunk_index = chunk.index;
            vpc.chunk_count = plan.chunk_count;
            vpc.y0 = chunk.y0;
            vpc.y1 = chunk.y1;
            vpc.tile_y = plan.tile_y;
            vpc.phase = 0u;
            vpc.active_mask = in.active_mask;
            vpc.reset_y = reset_y_ ? 1u : 0u;
            vpc.checkpoint_store_device = checkpoint_store_device_ ? 1u : 0u;
            vpc.band_offset = chunk.rows * in.width * 3u;
            vpc.weight[0] = in.weight[0];
            vpc.weight[1] = in.weight[1];
            vpc.weight[2] = in.weight[2];
            cmd_dispatch(v_pipe_, &vpc, sizeof(vpc), in.width * 3u);
            const bool need_ckpt =
                !checkpoint_store_device_ &&
                (chunk.index + 1u < plan.chunk_count);
            if (need_ckpt) {
                cmd_barrier(VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                            VK_ACCESS_SHADER_WRITE_BIT,
                            VK_PIPELINE_STAGE_TRANSFER_BIT,
                            VK_ACCESS_TRANSFER_READ_BIT |
                                VK_ACCESS_TRANSFER_WRITE_BIT);
                ++compute_to_transfer_barrier_count_;
                copy_buffer(buf_fwd_state_, 0u, buf_staging_ckpt_, 0u,
                            ckpt_bytes, false);
                ++checkpoint_readback_count_;
                cmd_barrier(VK_PIPELINE_STAGE_TRANSFER_BIT,
                            VK_ACCESS_TRANSFER_WRITE_BIT,
                            VK_PIPELINE_STAGE_HOST_BIT,
                            VK_ACCESS_HOST_READ_BIT);
                ++transfer_to_host_barrier_count_;
            }
            submit_and_wait();
            if (need_ckpt) {
                const auto unpack_start = std::chrono::steady_clock::now();
                std::memcpy(
                    host_checkpoints.data() +
                        static_cast<size_t>(chunk.index) * state_floats,
                    ckpt_base, ckpt_bytes);
                ++host_unpack_calls_;
                host_unpack_bytes_ += ckpt_bytes;
                const auto unpack_end = std::chrono::steady_clock::now();
                host_unpack_ms_total_ +=
                    std::chrono::duration<double, std::milli>(
                        unpack_end - unpack_start).count();
            }
        }
            const auto phase_a_end = std::chrono::steady_clock::now();
            const auto phase_b_start = phase_a_end;
        // Phase B: bottom-up chunks, horizontal recompute + vertical fused
        // forward/backward/mix + final readback.
        for (size_t ci = plan.chunks.size(); ci > 0u; --ci) {
            const PlanChunk& chunk = plan.chunks[ci - 1u];
            if (stream_started && remaining_stream_ns() == 0u) {
                throw std::runtime_error(
                    "total chunk streaming exceeded 100 s host deadline");
            }
            const auto pack_start = std::chrono::steady_clock::now();
            pack_rows(in.frame, chunk.y0, chunk.y1,
                      reinterpret_cast<float*>(upload_base));
            pack_rows(in.old_acc, chunk.y0, chunk.y1,
                      reinterpret_cast<float*>(
                          upload_base + static_cast<size_t>(chunk.bytes)));
            const bool need_ckpt_up =
                !checkpoint_store_device_ && (chunk.index > 0u);
            if (need_ckpt_up) {
                std::memcpy(
                    ckpt_base,
                    host_checkpoints.data() +
                        static_cast<size_t>(chunk.index - 1u) * state_floats,
                    ckpt_bytes);
                ++host_pack_calls_;
                host_pack_bytes_ += ckpt_bytes;
            }
            const auto pack_end = std::chrono::steady_clock::now();
            host_pack_ms_total_ +=
                std::chrono::duration<double, std::milli>(
                    pack_end - pack_start).count();
            reset_and_begin();
            copy_buffer(buf_staging_upload_, 0u, buf_band_acc_, 0u,
                        static_cast<size_t>(2ULL * chunk.bytes), true);
            ++phase_b_frame_old_upload_count_;
            if (need_ckpt_up) {
                copy_buffer(buf_staging_ckpt_, 0u, buf_fwd_state_, 0u,
                            ckpt_bytes, true);
                ++checkpoint_upload_count_;
            }
            cmd_barrier(VK_PIPELINE_STAGE_TRANSFER_BIT,
                        VK_ACCESS_TRANSFER_READ_BIT |
                            VK_ACCESS_TRANSFER_WRITE_BIT,
                        VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                        VK_ACCESS_SHADER_READ_BIT |
                            VK_ACCESS_SHADER_WRITE_BIT);
            ++upload_barrier_count_;
            cmd_barrier(VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                        VK_ACCESS_SHADER_WRITE_BIT,
                        VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                        VK_ACCESS_SHADER_READ_BIT |
                            VK_ACCESS_SHADER_WRITE_BIT);
            ++compute_global_barrier_count_;
            HorizontalPC hpc{};
            hpc.width = in.width;
            hpc.height = in.height;
            hpc.y0 = chunk.y0;
            hpc.y1 = chunk.y1;
            hpc.tile_x = plan.tile_x;
            hpc.active_mask = in.active_mask;
            hpc.reset_x = reset_x_ ? 1u : 0u;
            cmd_dispatch(h_pipe_, &hpc, sizeof(hpc), chunk.rows * 3u);
            cmd_barrier(VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                        VK_ACCESS_SHADER_WRITE_BIT,
                        VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                        VK_ACCESS_SHADER_READ_BIT |
                            VK_ACCESS_SHADER_WRITE_BIT);
            ++compute_global_barrier_count_;
            VerticalPC vpc{};
            vpc.width = in.width;
            vpc.height = in.height;
            vpc.chunk_index = chunk.index;
            vpc.chunk_count = plan.chunk_count;
            vpc.y0 = chunk.y0;
            vpc.y1 = chunk.y1;
            vpc.tile_y = plan.tile_y;
            vpc.phase = 1u;
            vpc.active_mask = in.active_mask;
            vpc.reset_y = reset_y_ ? 1u : 0u;
            vpc.checkpoint_store_device = checkpoint_store_device_ ? 1u : 0u;
            vpc.band_offset = chunk.rows * in.width * 3u;
            vpc.weight[0] = in.weight[0];
            vpc.weight[1] = in.weight[1];
            vpc.weight[2] = in.weight[2];
            cmd_dispatch(v_pipe_, &vpc, sizeof(vpc), in.width * 3u);
            cmd_barrier(VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                        VK_ACCESS_SHADER_WRITE_BIT,
                        VK_PIPELINE_STAGE_TRANSFER_BIT,
                        VK_ACCESS_TRANSFER_READ_BIT |
                            VK_ACCESS_TRANSFER_WRITE_BIT);
            ++compute_to_transfer_barrier_count_;
            copy_buffer(buf_band_acc_, 0u, buf_staging_upload_, 0u,
                        static_cast<size_t>(chunk.bytes), false);
            ++phase_b_readback_count_;
            cmd_barrier(VK_PIPELINE_STAGE_TRANSFER_BIT,
                        VK_ACCESS_TRANSFER_WRITE_BIT,
                        VK_PIPELINE_STAGE_HOST_BIT,
                        VK_ACCESS_HOST_READ_BIT);
            ++transfer_to_host_barrier_count_;
            submit_and_wait();
            const auto unpack_start = std::chrono::steady_clock::now();
            unpack_rows(reinterpret_cast<const float*>(upload_base),
                        chunk.y0, chunk.y1, in.old_acc);
            const auto unpack_end = std::chrono::steady_clock::now();
            host_unpack_ms_total_ +=
                std::chrono::duration<double, std::milli>(
                    unpack_end - unpack_start).count();
            if (stream_started) {
                const auto now = std::chrono::steady_clock::now();
                const auto deadline = stream_start +
                    std::chrono::nanoseconds(kDir24TotalStreamTimeoutNs);
                if (now > deadline) {
                    throw std::runtime_error(
                        "total chunk streaming exceeded 100 s host deadline");
                }
            }
        }
            const auto phase_b_end = std::chrono::steady_clock::now();
            const auto repeat_end = phase_b_end;
            RepeatRecord rec;
            rec.index = rep;
            rec.phase_a_ms = std::chrono::duration<double, std::milli>(
                phase_a_end - phase_a_start).count();
            rec.phase_b_ms = std::chrono::duration<double, std::milli>(
                phase_b_end - phase_b_start).count();
            rec.repeat_wall_ms = std::chrono::duration<double, std::milli>(
                repeat_end - repeat_start).count();
            rec.restore_ms = restore_ms;
            rec.pack_ms = host_pack_ms_total_ - prev_pack_ms;
            rec.unpack_ms = host_unpack_ms_total_ - prev_unpack_ms;
            rec.elapsed_ms = elapsed_ms_ - prev_elapsed_ms;
            rec.fence_wait_ms = fence_wait_ms_total_ - prev_fence_ms;
            rec.commands = command_count_ - prev_commands;
            rec.submissions = submission_count_ - prev_submissions;
            rec.fence_waits = fence_wait_count_ - prev_fence_waits;
            rec.barriers = barrier_count_ - prev_barriers;
            rec.copies = copy_count_ - prev_copies;
            rec.upload_bytes = upload_bytes_ - prev_upload;
            rec.readback_bytes = readback_bytes_ - prev_readback;
            rec.host_pack_calls = host_pack_calls_ - prev_pack_calls;
            rec.host_pack_bytes = host_pack_bytes_ - prev_pack_bytes;
            rec.host_unpack_calls = host_unpack_calls_ - prev_unpack_calls;
            rec.host_unpack_bytes = host_unpack_bytes_ - prev_unpack_bytes;
            if (repeat_count_ > 1u) {
                const auto compare_start = std::chrono::steady_clock::now();
                if (rep == 0u) {
                    std::copy(in.old_acc.begin(), in.old_acc.end(),
                              reference_output.begin());
                } else {
                    uint32_t mismatch = 0u;
                    const float* reference = reference_output.data();
                    const float* actual = in.old_acc.data();
                    for (size_t i = 0; i < n_floats; ++i) {
                        uint32_t ua = 0u, ub = 0u;
                        std::memcpy(&ua, reference + i, sizeof(ua));
                        std::memcpy(&ub, actual + i, sizeof(ub));
                        if (ua != ub) ++mismatch;
                    }
                    rec.mismatch_words = mismatch;
                    rec.identical_to_first = (mismatch == 0u);
                    if (!rec.identical_to_first) repeat_identical_ = false;
                    repeat_mismatch_words_ += mismatch;
                }
                const auto compare_end = std::chrono::steady_clock::now();
                repeat_compare_ms_total_ +=
                    std::chrono::duration<double, std::milli>(
                        compare_end - compare_start).count();
            }
            phase_a_ms_total_ += rec.phase_a_ms;
            phase_b_ms_total_ += rec.phase_b_ms;
            repeats_.push_back(rec);
            if (stream_started) {
                const auto now = std::chrono::steady_clock::now();
                const auto deadline = stream_start +
                    std::chrono::nanoseconds(kDir24TotalStreamTimeoutNs);
                if (now > deadline) {
                    throw std::runtime_error(
                        "total chunk streaming exceeded 100 s host deadline");
                }
            }
        }
        unmap_stage(buf_staging_upload_, upload_mapped);
        if (!checkpoint_store_device_) {
            unmap_stage(buf_staging_ckpt_, ckpt_mapped);
        }
        unmap_stage(buf_staging_coeffs_, coeffs_mapped);
    } catch (...) {
        unmap_stage(buf_staging_upload_, upload_mapped);
        if (!checkpoint_store_device_) {
            unmap_stage(buf_staging_ckpt_, ckpt_mapped);
        }
        unmap_stage(buf_staging_coeffs_, coeffs_mapped);
        throw;
    }
    const auto stream_end = std::chrono::steady_clock::now();
    stream_wall_ms_ =
        std::chrono::duration<double, std::milli>(
            stream_end - stream_start).count();
    if (stream_end > stream_start +
        std::chrono::nanoseconds(kDir24TotalStreamTimeoutNs)) {
        throw std::runtime_error(
            "total chunk streaming exceeded 100 s host deadline");
    }
    const auto drain_start = std::chrono::steady_clock::now();
    check_vk(api_.vkQueueWaitIdle(queue_), "vkQueueWaitIdle");
    const auto drain_end = std::chrono::steady_clock::now();
    drain_ms_ = std::chrono::duration<double, std::milli>(
        drain_end - drain_start).count();
    const uint64_t repeat_scale = repeat_count_;
    if (repeats_.size() != repeat_count_ ||
        command_count_ != plan.commands * repeat_scale ||
        submission_count_ != plan.submissions * repeat_scale ||
        fence_wait_count_ != plan.fence_waits * repeat_scale ||
        barrier_count_ != plan.barriers * repeat_scale ||
        upload_barrier_count_ != plan.upload_barriers * repeat_scale ||
        compute_global_barrier_count_ !=
            plan.compute_global_barriers * repeat_scale ||
        compute_to_transfer_barrier_count_ !=
            plan.compute_to_transfer_barriers * repeat_scale ||
        transfer_to_host_barrier_count_ !=
            plan.transfer_to_host_barriers * repeat_scale ||
        copy_count_ != plan.copies * repeat_scale ||
        coeffs_upload_count_ != plan.coeffs_copy_count * repeat_scale ||
        phase_a_frame_upload_count_ !=
            plan.phase_a_frame_upload * repeat_scale ||
        phase_b_frame_old_upload_count_ !=
            plan.phase_b_frame_old_upload * repeat_scale ||
        phase_b_readback_count_ != plan.phase_b_readback * repeat_scale ||
        checkpoint_readback_count_ !=
            plan.checkpoint_readback * repeat_scale ||
        checkpoint_upload_count_ != plan.checkpoint_upload * repeat_scale ||
        map_count_ != plan.map_calls || unmap_count_ != plan.unmap_calls ||
        host_pack_calls_ != plan.host_pack_calls * repeat_scale ||
        host_pack_bytes_ != plan.host_pack_bytes * repeat_scale ||
        host_unpack_calls_ != plan.host_unpack_calls * repeat_scale ||
        host_unpack_bytes_ != plan.host_unpack_bytes * repeat_scale ||
        upload_bytes_ != plan.upload_bytes * repeat_scale ||
        readback_bytes_ != plan.readback_bytes * repeat_scale) {
        throw std::runtime_error(
            "recorded DIR-24 accounting mismatch against plan");
    }
    if (phase_a_ms_total_ + phase_b_ms_total_ >
        stream_wall_ms_ + 1e-6) {
        throw std::runtime_error(
            "DIR-24 phase timing exceeds stream wall");
    }
    total_transfer_bytes_ = upload_bytes_ + readback_bytes_;
    if (allocations_.size() != plan.entries.size() ||
        allocations_.size() > kDir24MaxBuffers) {
        throw std::runtime_error("DIR-24 allocation count mismatch");
    }
    for (const AllocRecord& a : allocations_) {
        if (a.allocated > kDir24BudgetBytes) {
            throw std::runtime_error(
                "DIR-24 single actual allocation exceeds 4 MiB budget");
        }
    }
    if (peak_bytes_ > kDir24BudgetBytes) {
        throw std::runtime_error(
            "DIR-24 cumulative actual allocations exceed 4 MiB budget");
    }
    if (!all_finite(in.old_acc)) {
        throw std::runtime_error(
            "non-finite result from GPU (overflow or invalid arithmetic)");
    }
    // frame and old_acc remain in scope here; external_arrays_bytes is the
    // external host arrays total, not a full-process host peak.
    write_final_output(args.output, in);
    collect_heaps();
    write_stats(args, in, plan);
    std::fprintf(stdout, "DIR10_DRAINED\n");
    std::fflush(stdout);
    wait_for_stdin_byte('X', "DIR10_DRAINED");
    std::printf(
        "iir24_vulkan mode=%s variant=%s store=%s width=%u height=%u "
        "tile_x=%u tile_y=%u x_tiles=%u y_tiles=%u chunks=%u commands=%u "
        "submissions=%u barriers=%u copies=%u maps=%u budget_bytes=%llu "
        "peak_bytes=%llu elapsed_ms=%.3f stream_wall_ms=%.3f drain_ms=%.3f\n",
        args.mode.c_str(), args.variant.c_str(),
        plan.checkpoint_store.c_str(), in.width, in.height,
        plan.tile_x, plan.tile_y, plan.x_tiles, plan.y_tiles,
        plan.chunk_count, command_count_, submission_count_, barrier_count_,
        copy_count_, map_count_,
        static_cast<unsigned long long>(kDir24BudgetBytes),
        static_cast<unsigned long long>(peak_bytes_), elapsed_ms_,
        stream_wall_ms_, drain_ms_);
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
        std::fprintf(stderr, "iir24_vulkan: error: %s\n", e.what());
        return 1;
    }
}
