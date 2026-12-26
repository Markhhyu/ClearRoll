// DIR-20 improved batched dynamic-tile streaming IIR Vulkan prototype.
//
// Static synthetic module only; the coordinator gate builds/runs it.  Reuses
// the protected DIR-10 anchors (IIR10IN1 wire, raw f32 output, strict
// DIR10_READY/G/DIR10_DRAINED/X handshake, required non-empty independent
// stats, exclusive new output/stats, path alias/existing rejection, dynamic
// Vulkan loader, 4 MiB cumulative actual allocation cap, 100 s total stream
// deadline) but uses a new batched dynamic tiling implementation.
//
// Build (gate only): C++20, Vulkan headers, no Vulkan import library.
//   g++ -std=c++20 -O2 -I <Vulkan-Headers/include> iir20_vulkan.cpp \
//       -o iir20_vulkan.exe
// SPIR-V: iir20_horizontal_tile.spv, iir20_vertical_tile.spv.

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

constexpr uint32_t kMaxDim = 4096u;
constexpr uint64_t kMaxPixels = 1000000ULL;
constexpr uint32_t kDir20MaxDim = 512u;
constexpr uint64_t kDir20MaxPixels = 512ULL * 512ULL;
constexpr uint32_t kNvidiaVendorId = 0x10DEu;
constexpr uint64_t kMaxInputFileBytes = 128ULL * 1024ULL * 1024ULL;
constexpr uint64_t kFenceWaitNs = 30ULL * 1000ULL * 1000ULL * 1000ULL;
constexpr uint64_t kDir20TotalStreamTimeoutNs =
    100ULL * 1000ULL * 1000ULL * 1000ULL;
constexpr uint64_t kDir20VramBudgetBytes = 4ULL * 1024ULL * 1024ULL;
constexpr uint64_t kDir20BudgetSafetyMarginBytes = 256ULL * 1024ULL;
constexpr uint32_t kDir20MaxBuffers = 7u;
constexpr uint32_t kWorkgroupSize = 64u;
constexpr uint32_t kLegacyTileX = 12u;
constexpr uint32_t kLegacyTileY = 85u;
constexpr uint32_t kMaxBatchTiles = 2u;
constexpr size_t kInputHeaderBytes = 136u;

struct HorizontalTilePC {
    uint32_t width;
    uint32_t height;
    uint32_t x0;
    uint32_t x1;
    uint32_t phase;
    uint32_t active_mask;
    uint32_t reset_x;
};
struct VerticalTilePC {
    uint32_t width;
    uint32_t height;
    uint32_t y0;
    uint32_t y1;
    uint32_t phase;
    uint32_t active_mask;
    uint32_t reset_y;
    float weight[3];
};
static_assert(sizeof(HorizontalTilePC) == 28, "HorizontalTilePC layout");
static_assert(sizeof(VerticalTilePC) == 40, "VerticalTilePC layout");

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
};

void print_usage() {
    std::printf(
        "usage: iir20_vulkan <exact|reset-x|reset-y> --input <in.bin> "
        "--output <out.bin> [--spv-dir <dir>] --stats <stats.json>\n");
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
    if (!((in.width == 37 && in.height == 341) ||
          (in.width == 512 && in.height == 512))) {
        throw std::runtime_error(
            "DIR-20 supports only the 37x341 and 512x512 tiers");
    }
    if (in.width > kDir20MaxDim || in.height > kDir20MaxDim ||
        static_cast<uint64_t>(in.width) * in.height > kDir20MaxPixels) {
        throw std::runtime_error("DIR-20 supports dimensions up to 512x512");
    }
    if (in.strip_rows != kLegacyTileY) {
        throw std::runtime_error("DIR-20 requires header strip_rows == 85");
    }
    if (in.flags != 15u) {
        throw std::runtime_error("DIR-20 requires header flags == 15");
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
    // Serialization uses a separate P-byte vector while frame/old_acc/plane
    // remain in scope; excluded from the 3P streaming logical arrays scope.
    std::vector<uint8_t> bytes;
    bytes.reserve(n * sizeof(float));
    for (float v : in.old_acc) append_f32(bytes, v);
    if (bytes.size() != n * sizeof(float)) {
        throw std::runtime_error("internal output serialization size mismatch");
    }
    write_new_binary_file(path, bytes.data(), bytes.size(), "output");
}

struct TilePlan {
    uint32_t width = 0, height = 0, strip_rows = 0;
    uint32_t tile_x = 0, tile_y = 0;
    uint32_t x_tiles = 0, y_tiles = 0, x_tail = 0, y_tail = 0;
    bool dynamic = false;
    std::string mode;
    std::vector<std::pair<uint32_t, uint32_t>> x_ranges;
    std::vector<std::pair<uint32_t, uint32_t>> y_ranges;
    std::vector<uint32_t> x_seams, y_seams;
    uint32_t hgroups = 0, vgroups = 0;
    uint64_t total_groups = 0;
    uint32_t commands = 0, submissions = 0, fence_waits = 0;
    uint32_t barriers = 0, copies = 0;
    uint32_t batched_submissions = 0, single_tile_submissions = 0;
    uint64_t max_tile_bytes = 0, slot_stride = 0, carry_bytes = 0;
    uint64_t staging_upload_bytes = 0, staging_readback_bytes = 0;
    uint64_t requested_total = 0, requested_headroom = 0;
    uint64_t external_full_frame_bytes = 0;
    uint64_t total_device_plus_external_requested = 0;
    uint64_t upload_transfer_bytes = 0, readback_transfer_bytes = 0;
    uint64_t total_transfer_bytes = 0;
    uint64_t host_pack_calls = 0, host_pack_bytes = 0;
    uint64_t host_unpack_calls = 0, host_unpack_bytes = 0;
};

TilePlan make_plan(uint32_t width, uint32_t height, uint32_t strip_rows) {
    TilePlan p;
    p.width = width;
    p.height = height;
    p.strip_rows = strip_rows;
    if (!((width == 37 && height == 341) ||
          (width == 512 && height == 512))) {
        throw std::runtime_error("invalid DIR-20 tier");
    }
    if (strip_rows != kLegacyTileY) {
        throw std::runtime_error("DIR-20 requires strip_rows == 85");
    }
    const uint64_t n_values = static_cast<uint64_t>(width) * height * 3ULL;
    const uint64_t n_bytes = n_values * sizeof(float);
    const uint64_t carry_bytes =
        static_cast<uint64_t>(std::max(width, height)) * 3ULL * 6ULL *
        sizeof(float);
    if (width == 37 && height == 341) {
        p.tile_x = kLegacyTileX;
        p.tile_y = kLegacyTileY;
        p.dynamic = false;
        p.mode = "dir19_qualification_anchor";
    } else {
        bool found = false;
        const uint32_t max_t =
            std::min(width - 1u, height - 1u);
        for (uint32_t t = max_t; t > 0u; --t) {
            const uint64_t htile =
                static_cast<uint64_t>(t) * height * 3ULL * sizeof(float);
            const uint64_t vtile =
                static_cast<uint64_t>(t) * width * 3ULL * sizeof(float);
            const uint64_t max_tile = std::max(htile, vtile);
            const uint64_t slot = align16(max_tile);
            const uint64_t upload = 2ULL * slot + 24ULL * sizeof(float);
            const uint64_t readback = 2ULL * slot;
            const uint64_t total =
                24ULL * sizeof(float) + 2ULL * max_tile + carry_bytes +
                upload + readback;
            if (total + kDir20BudgetSafetyMarginBytes <=
                kDir20VramBudgetBytes) {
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
        p.mode = "budget_maximized_dynamic";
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
    p.hgroups = (height * 3u + kWorkgroupSize - 1u) / kWorkgroupSize;
    p.vgroups = (width * 3u + kWorkgroupSize - 1u) / kWorkgroupSize;
    p.total_groups =
        2ULL * p.x_tiles * p.hgroups + 2ULL * p.y_tiles * p.vgroups;
    const uint64_t htile =
        static_cast<uint64_t>(p.tile_x) * height * 3ULL * sizeof(float);
    const uint64_t vtile =
        static_cast<uint64_t>(p.tile_y) * width * 3ULL * sizeof(float);
    p.max_tile_bytes = std::max(htile, vtile);
    p.slot_stride = align16(p.max_tile_bytes);
    p.carry_bytes = carry_bytes;
    p.staging_upload_bytes = 2ULL * p.slot_stride + 24ULL * sizeof(float);
    p.staging_readback_bytes = 2ULL * p.slot_stride;
    p.requested_total =
        24ULL * sizeof(float) + 2ULL * p.max_tile_bytes + p.carry_bytes +
        p.staging_upload_bytes + p.staging_readback_bytes;
    p.requested_headroom = kDir20VramBudgetBytes - p.requested_total;
    p.external_full_frame_bytes = 3ULL * n_bytes;
    p.total_device_plus_external_requested =
        p.requested_total + p.external_full_frame_bytes;
    p.commands = 2u * (p.x_tiles + p.y_tiles);
    p.barriers = 4u * p.commands;
    p.copies = 2u * p.commands + p.y_tiles + 1u;
    p.submissions =
        2u * ((p.x_tiles + 1u) / 2u) + (p.y_tiles + 1u) / 2u + p.y_tiles;
    p.fence_waits = p.submissions;
    p.batched_submissions =
        2u * (p.x_tiles / 2u) + (p.y_tiles / 2u);
    p.single_tile_submissions =
        2u * (p.x_tiles % 2u) + (p.y_tiles % 2u) + p.y_tiles;
    if (p.batched_submissions + p.single_tile_submissions != p.submissions) {
        throw std::runtime_error("internal batching plan mismatch");
    }
    p.upload_transfer_bytes = 24ULL * sizeof(float) + 5ULL * n_bytes;
    p.readback_transfer_bytes = 4ULL * n_bytes;
    p.total_transfer_bytes =
        p.upload_transfer_bytes + p.readback_transfer_bytes;
    p.host_pack_calls = p.commands + p.y_tiles;
    p.host_pack_bytes = 5ULL * n_bytes;
    p.host_unpack_calls = p.commands;
    p.host_unpack_bytes = 4ULL * n_bytes;
    return p;
}

#define IIR20_VK_FUNCS(X) \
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
#define IIR20_VK_MEMBER(name) PFN_##name name = nullptr;
    IIR20_VK_FUNCS(IIR20_VK_MEMBER)
    void load(LibHandle lib) {
#define IIR20_VK_LOAD(name) \
        name = load_vk_symbol<PFN_##name>(lib, #name); \
        if (!name) throw std::runtime_error("missing Vulkan symbol: " #name);
        IIR20_VK_FUNCS(IIR20_VK_LOAD)
#undef IIR20_VK_LOAD
    }
};
#undef IIR20_VK_MEMBER
#undef IIR20_VK_FUNCS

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
    struct TileOp {
        bool horizontal = false;
        bool backward = false;
        uint32_t start = 0;
        uint32_t end = 0;
        bool reset_flag = false;
        bool has_second = false;
        const std::vector<float>* src1 = nullptr;
        const std::vector<float>* src2 = nullptr;
        std::vector<float>* dst = nullptr;
        uint32_t upload_slot = 0;
        uint32_t readback_slot = 0;
    };

    void load_api_and_device(const TilePlan& plan, const InputData& in);
    void create_command_resources();
    uint32_t find_memory_type(uint32_t bits, VkMemoryPropertyFlags flags) const;
    size_t create_buffer(uint64_t requested, VkBufferUsageFlags usage,
                         VkMemoryPropertyFlags mem_flags,
                         const std::string& purpose);
    std::vector<uint32_t> load_spirv(const std::string& path) const;
    size_t create_pipeline(const std::string& spv_path, uint32_t binding_count,
                           uint32_t push_size, bool fused_fma);
    void create_descriptor_pool();
    void allocate_descriptor_set(size_t index);
    void bind_descriptors(size_t index, const std::vector<size_t>& buffers);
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
    double map_ms_total_ = 0.0;
    double unmap_ms_total_ = 0.0;
    double host_pack_ms_total_ = 0.0;
    double host_unpack_ms_total_ = 0.0;
    uint32_t command_count_ = 0, barrier_count_ = 0;
    uint32_t upload_barrier_count_ = 0, carry_barrier_count_ = 0;
    uint32_t compute_to_transfer_barrier_count_ = 0;
    uint32_t transfer_to_host_barrier_count_ = 0;
    uint32_t copy_count_ = 0, coeffs_upload_count_ = 0;
    uint32_t submission_count_ = 0, fence_wait_count_ = 0;
    uint32_t batched_submission_count_ = 0;
    uint32_t single_tile_submission_count_ = 0;
    uint32_t map_count_ = 0, unmap_count_ = 0;
    uint64_t host_pack_calls_ = 0, host_pack_bytes_ = 0;
    uint64_t host_unpack_calls_ = 0, host_unpack_bytes_ = 0;
    bool gpu_wait_failed_ = false;
    size_t buf_coeffs_ = 0, buf_tile_a_ = 0, buf_tile_b_ = 0;
    size_t buf_carry_ = 0, buf_upload_ = 0, buf_readback_ = 0;
    size_t h_pipe_ = 0, v_pipe_ = 0;
    uint64_t upload_bytes_ = 0, readback_bytes_ = 0;
    uint64_t total_transfer_bytes_ = 0;
    uint64_t external_full_frame_bytes_ = 0;
    uint64_t slot_stride_ = 0, coeff_offset_ = 0;
    bool reset_x_ = false, reset_y_ = false;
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
    app.pApplicationName = "iir20_vulkan";
    app.applicationVersion = 1u;
    app.pEngineName = "iir20_batched_streaming";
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
    if (props_.limits.maxStorageBufferRange < plan.max_tile_bytes ||
        props_.limits.maxStorageBufferRange < plan.staging_upload_bytes ||
        props_.limits.maxStorageBufferRange < plan.staging_readback_bytes ||
        props_.limits.maxStorageBufferRange < plan.carry_bytes) {
        throw std::runtime_error(
            "required buffer exceeds maxStorageBufferRange");
    }
    if (props_.limits.maxComputeWorkGroupSize[0] < kWorkgroupSize) {
        throw std::runtime_error(
            "maxComputeWorkGroupSize.x below 64");
    }
    if (props_.limits.maxComputeWorkGroupCount[0] <
        std::max(plan.hgroups, plan.vgroups)) {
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
    if (requested_bytes > kDir20VramBudgetBytes) {
        throw std::runtime_error(
            "requested buffer exceeds fixed 4 MiB VRAM budget: " + purpose);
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
        if (allocated > kDir20VramBudgetBytes) {
            throw std::runtime_error(
                "single actual allocation exceeds fixed 4 MiB VRAM budget: " +
                purpose);
        }
        if (active_bytes_ > kDir20VramBudgetBytes ||
            allocated > kDir20VramBudgetBytes - active_bytes_) {
            throw std::runtime_error(
                "cumulative actual allocations exceed fixed 4 MiB VRAM budget: " +
                purpose);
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
                                  uint32_t binding_count,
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
        std::vector<VkDescriptorSetLayoutBinding> bindings(binding_count);
        for (uint32_t i = 0; i < binding_count; ++i) {
            bindings[i].binding = i;
            bindings[i].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
            bindings[i].descriptorCount = 1u;
            bindings[i].stageFlags = VK_SHADER_STAGE_COMPUTE_BIT;
        }
        VkDescriptorSetLayoutCreateInfo dslci{};
        dslci.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO;
        dslci.bindingCount = binding_count;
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
    size.descriptorCount = 8u;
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

void Prototype::bind_descriptors(size_t index,
                                 const std::vector<size_t>& buffer_indices) {
    if (buffer_indices.size() != 4u) {
        throw std::runtime_error("descriptor binding count mismatch");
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
    std::ostringstream out;
    out.precision(std::numeric_limits<double>::max_digits10);
    out << "{\n";
    out << "  \"result\": \"ok\",\n";
    out << "  \"mode\": \"" << args.mode << "\",\n";
    out << "  \"prototype\": \"iir20_dynamic_batch_v1\",\n";
    out << "  \"width\": " << in.width << ",\n";
    out << "  \"height\": " << in.height << ",\n";
    out << "  \"strip_rows\": " << in.strip_rows << ",\n";
    out << "  \"strip_count\": " << plan.y_tiles << ",\n";
    out << "  \"lines\": " << in.lines << ",\n";
    out << "  \"flags\": " << in.flags << ",\n";
    out << "  \"active_mask\": " << in.active_mask << ",\n";
    out << "  \"fused_fma\": " << (in.fused_fma ? "true" : "false") << ",\n";
    out << "  \"input_format\": \"IIR10IN1\",\n";
    out << "  \"output_format\": \"raw_f32_le\",\n";
    out << "  \"output_count\": " << in.old_acc.size() << ",\n";
    out << "  \"output_bytes\": "
        << (in.old_acc.size() * sizeof(float)) << ",\n";
    out << "  \"tile_x\": " << plan.tile_x << ",\n";
    out << "  \"tile_y\": " << plan.tile_y << ",\n";
    out << "  \"dynamic_tiling\": {"
           "\"mode\": \"" << plan.mode << "\", "
           "\"dynamic\": " << (plan.dynamic ? "true" : "false") << ", "
           "\"budget_bytes\": " << kDir20VramBudgetBytes << ", "
           "\"budget_safety_margin_bytes\": "
        << kDir20BudgetSafetyMarginBytes << ", "
           "\"max_tile_bytes\": " << plan.max_tile_bytes << ", "
           "\"slot_stride\": " << plan.slot_stride << ", "
           "\"carry_bytes\": " << plan.carry_bytes << ", "
           "\"staging_upload_bytes\": " << plan.staging_upload_bytes << ", "
           "\"staging_readback_bytes\": " << plan.staging_readback_bytes << ", "
           "\"requested_total_bytes\": " << plan.requested_total << ", "
           "\"requested_headroom_bytes\": " << plan.requested_headroom << ", "
           "\"x_tiles\": " << plan.x_tiles << ", "
           "\"y_tiles\": " << plan.y_tiles << ", "
           "\"x_tail\": " << plan.x_tail << ", "
           "\"y_tail\": " << plan.y_tail << "},\n";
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
    out << "  \"horizontal_forward_dispatches\": " << plan.x_tiles << ",\n";
    out << "  \"horizontal_backward_dispatches\": " << plan.x_tiles << ",\n";
    out << "  \"vertical_forward_dispatches\": " << plan.y_tiles << ",\n";
    out << "  \"vertical_backward_dispatches\": " << plan.y_tiles << ",\n";
    out << "  \"reset_x\": " << (reset_x_ ? "true" : "false") << ",\n";
    out << "  \"reset_y\": " << (reset_y_ ? "true" : "false") << ",\n";
    out << "  \"negative_control\": "
        << ((reset_x_ || reset_y_) ? "true" : "false") << ",\n";
    out << "  \"groups_per_horizontal_dispatch\": " << plan.hgroups << ",\n";
    out << "  \"groups_per_vertical_dispatch\": " << plan.vgroups << ",\n";
    out << "  \"total_groups\": " << plan.total_groups << ",\n";
    out << "  \"commands\": " << command_count_ << ",\n";
    out << "  \"submissions\": " << submission_count_ << ",\n";
    out << "  \"fence_waits\": " << fence_wait_count_ << ",\n";
    out << "  \"barriers\": " << barrier_count_ << ",\n";
    out << "  \"barriers_per_tile\": 4,\n";
    out << "  \"barrier_breakdown\": {\"upload_transfer_to_compute\": "
        << upload_barrier_count_
        << ", \"carry_compute_to_compute_global\": " << carry_barrier_count_
        << ", \"compute_to_transfer\": " << compute_to_transfer_barrier_count_
        << ", \"transfer_to_host\": " << transfer_to_host_barrier_count_
        << "},\n";
    out << "  \"copies\": " << copy_count_ << ",\n";
    out << "  \"batching\": {"
           "\"max_batch_tiles\": " << kMaxBatchTiles << ", "
           "\"batched_submissions\": " << batched_submission_count_ << ", "
           "\"single_tile_submissions\": "
        << single_tile_submission_count_ << ", "
           "\"submissions_formula\": "
           "\"2*ceil(x_tiles/2)+ceil(y_tiles/2)+y_tiles\", "
           "\"vertical_backward_batch_size\": 1, "
           "\"persistent_staging_mapping\": true, "
           "\"staging_upload_slots\": 2, "
           "\"staging_readback_slots\": 2, "
           "\"map_calls\": " << map_count_ << ", "
           "\"unmap_calls\": " << unmap_count_ << ", "
           "\"host_pack_calls\": " << host_pack_calls_ << ", "
           "\"host_pack_bytes\": " << host_pack_bytes_ << ", "
           "\"host_unpack_calls\": " << host_unpack_calls_ << ", "
           "\"host_unpack_bytes\": " << host_unpack_bytes_ << "},\n";
    out << "  \"persistent_mapping\": true,\n";
    out << "  \"map_calls\": " << map_count_ << ",\n";
    out << "  \"unmap_calls\": " << unmap_count_ << ",\n";
    out << "  \"host_pack_calls\": " << host_pack_calls_ << ",\n";
    out << "  \"host_pack_bytes\": " << host_pack_bytes_ << ",\n";
    out << "  \"host_unpack_calls\": " << host_unpack_calls_ << ",\n";
    out << "  \"host_unpack_bytes\": " << host_unpack_bytes_ << ",\n";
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
           "\"tile_a_tile_b_reused_across_batches\": true, "
           "\"carry_slot_reused_across_tiles_and_axes\": true, "
           "\"staging_slots_reused_across_batches\": true, "
           "\"external_plane_reused_in_place\": true, "
           "\"external_old_acc_in_place\": true},\n";
    out << "  \"fixed_vram_budget\": true,\n";
    out << "  \"budget_bytes\": " << kDir20VramBudgetBytes << ",\n";
    out << "  \"budget_enforced\": true,\n";
    const bool budget_ok = peak_bytes_ <= kDir20VramBudgetBytes;
    out << "  \"budget_ok\": " << (budget_ok ? "true" : "false") << ",\n";
    out << "  \"budget_headroom_bytes\": "
        << (budget_ok ? kDir20VramBudgetBytes - peak_bytes_ : 0ULL) << ",\n";
    out << "  \"buffer_count\": " << allocations_.size() << ",\n";
    out << "  \"max_buffers\": " << kDir20MaxBuffers << ",\n";
    out << "  \"allocation_count\": " << allocations_.size() << ",\n";
    uint64_t requested_total = 0;
    for (const AllocRecord& a : allocations_) requested_total += a.requested;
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
        << (in.old_acc.size() * sizeof(float)) << ",\n";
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
    out << "  \"timing\": {\n";
    out << "    \"boundary\": \"host steady_clock per submission from "
           "immediately before vkQueueSubmit to immediately after "
           "vkWaitForFences, summed over all batched submissions; includes "
           "the submitted upload copies, barriers, compute dispatches, "
           "readback copies and fence wait; excludes host persistent map/"
           "unmap, staging packing/unpacking, DIR10_READY/G and "
           "DIR10_DRAINED/X handshake waits, final output/stats writes, CPU "
           "finite validation and vkQueueWaitIdle drain; it is submit-to-wait "
           "elapsed time, not pure fence wait\",\n";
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
           "milliseconds; host_pack includes first-batch coefficient loading; "
           "map+unmap+pack+unpack+elapsed must not exceed stream_wall_ms "
           "(1e-6 ms precision tolerance)\",\n";
    out << "    \"stream_wall_ms\": " << stream_wall_ms_ << ",\n";
    out << "    \"stream_wall_boundary\": \"host steady_clock from "
           "immediately before persistent staging map to immediately after "
           "final readback unmap; includes persistent staging map/unmap, "
           "per-batch host staging packing/unpacking, vkQueueSubmit, "
           "vkWaitForFences, submitted copies/barriers/dispatches; excludes "
           "handshake waits, final output/stats writes, CPU finite validation "
           "and vkQueueWaitIdle drain\",\n";
    out << "    \"timing_is_pure_wait\": false,\n";
    out << "    \"elapsed_scope\": \"sum over batched submissions of "
           "per-submission host steady_clock from immediately before "
           "vkQueueSubmit to immediately after vkWaitForFences\",\n";
    out << "    \"fence_wait_scope\": \"sum of pure host vkWaitForFences "
           "durations\",\n";
    out << "    \"stream_wall_scope\": \"host steady_clock from immediately "
           "before persistent staging map to immediately after final readback "
           "unmap\"\n";
    out << "  },\n";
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
           "\"external_full_frame_bytes\": \"host_allocation_not_vram\", "
           "\"logical_traffic\": \"model_only_in_iir20_py\", "
           "\"cost_model\": \"model_only_in_iir20_py\"},\n";
    out << "  \"measurement_surface\": \"device allocations, copy payload "
           "bytes, sync counts, map/unmap and pack/unpack counts and actual "
           "ms, submit-to-wait elapsed, stream wall and pure fence-wait time "
           "are host-measured; logical traffic and cost estimates are "
           "model-only in iir20.py\",\n";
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
    carry_barrier_count_ = 0u;
    compute_to_transfer_barrier_count_ = 0u;
    transfer_to_host_barrier_count_ = 0u;
    copy_count_ = 0u;
    coeffs_upload_count_ = 0u;
    submission_count_ = 0u;
    fence_wait_count_ = 0u;
    batched_submission_count_ = 0u;
    single_tile_submission_count_ = 0u;
    map_count_ = 0u;
    unmap_count_ = 0u;
    host_pack_calls_ = 0u;
    host_pack_bytes_ = 0u;
    host_unpack_calls_ = 0u;
    host_unpack_bytes_ = 0u;
    elapsed_ms_ = 0.0;
    fence_wait_ms_total_ = 0.0;
    stream_wall_ms_ = 0.0;
    map_ms_total_ = 0.0;
    unmap_ms_total_ = 0.0;
    host_pack_ms_total_ = 0.0;
    host_unpack_ms_total_ = 0.0;
    upload_bytes_ = 0u;
    readback_bytes_ = 0u;
    total_transfer_bytes_ = 0u;
    gpu_wait_failed_ = false;
    const TilePlan plan = make_plan(in.width, in.height, in.strip_rows);
    const size_t n_values = in.frame.size();
    external_full_frame_bytes_ = plan.external_full_frame_bytes;
    if (plan.requested_total > kDir20VramBudgetBytes) {
        throw std::runtime_error(
            "requested buffers exceed fixed 4 MiB VRAM budget");
    }
    load_api_and_device(plan, in);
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
    buf_tile_a_ = create_buffer(plan.max_tile_bytes, device_usage, device_mem,
                                "tile_a");
    buf_tile_b_ = create_buffer(plan.max_tile_bytes, device_usage, device_mem,
                                "tile_b");
    buf_carry_ = create_buffer(plan.carry_bytes, device_usage, device_mem,
                               "carry_slot_reused");
    buf_upload_ = create_buffer(plan.staging_upload_bytes,
                                VK_BUFFER_USAGE_TRANSFER_SRC_BIT, staging_mem,
                                "staging_upload");
    buf_readback_ = create_buffer(plan.staging_readback_bytes,
                                  VK_BUFFER_USAGE_TRANSFER_DST_BIT,
                                  staging_mem, "staging_readback");
    if (allocations_.size() != 6u ||
        allocations_.size() > kDir20MaxBuffers) {
        throw std::runtime_error(
            "DIR-20 requires exactly six buffers <= 7");
    }
    if (peak_bytes_ > kDir20VramBudgetBytes) {
        throw std::runtime_error(
            "measured allocations exceed fixed 4 MiB VRAM budget");
    }
    slot_stride_ = plan.slot_stride;
    coeff_offset_ = 2ULL * slot_stride_;
    std::string spv_dir = args.spv_dir;
    if (!spv_dir.empty() && spv_dir.back() != '/' && spv_dir.back() != '\\') {
        spv_dir.push_back('/');
    }
    h_pipe_ = create_pipeline(spv_dir + "iir20_horizontal_tile.spv", 4u,
                              sizeof(HorizontalTilePC), in.fused_fma);
    v_pipe_ = create_pipeline(spv_dir + "iir20_vertical_tile.spv", 4u,
                              sizeof(VerticalTilePC), in.fused_fma);
    create_descriptor_pool();
    allocate_descriptor_set(h_pipe_);
    allocate_descriptor_set(v_pipe_);
    bind_descriptors(h_pipe_, std::vector<size_t>{
        buf_coeffs_, buf_tile_a_, buf_tile_b_, buf_carry_});
    bind_descriptors(v_pipe_, std::vector<size_t>{
        buf_coeffs_, buf_tile_a_, buf_tile_b_, buf_carry_});
    std::vector<float> plane(n_values, 0.0f);
    auto pack_horizontal = [&](const std::vector<float>& src, uint32_t x0,
                               uint32_t x1, float* dst) {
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
    auto pack_vertical = [&](const std::vector<float>& src, uint32_t y0,
                             uint32_t y1, float* dst) {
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
    auto remaining_stream_ns = [&]() -> uint64_t {
        if (!stream_started) return kDir20TotalStreamTimeoutNs;
        const auto now = std::chrono::steady_clock::now();
        const auto deadline = stream_start +
            std::chrono::nanoseconds(kDir20TotalStreamTimeoutNs);
        if (now >= deadline) return 0ULL;
        return static_cast<uint64_t>(
            std::chrono::duration_cast<std::chrono::nanoseconds>(
                deadline - now).count());
    };
    void* upload_map = nullptr;
    void* readback_map = nullptr;
    bool upload_mapped = false;
    bool readback_mapped = false;
    uint8_t* upload_base = nullptr;
    uint8_t* readback_base = nullptr;
    bool first_submit = true;
    auto run_batch = [&](std::vector<TileOp> ops) {
        if (ops.empty()) return;
        if (ops.size() > kMaxBatchTiles) {
            throw std::runtime_error("batch exceeds max tiles");
        }
        if (stream_started && remaining_stream_ns() == 0u) {
            throw std::runtime_error(
                "total tile streaming exceeded 100 s host deadline");
        }
        const auto pack_start = std::chrono::steady_clock::now();
        if (first_submit) {
            std::memcpy(upload_base + coeff_offset_, in.coefficients,
                        sizeof(in.coefficients));
        }
        for (size_t i = 0; i < ops.size(); ++i) {
            TileOp& op = ops[i];
            const uint32_t tile_w =
                op.horizontal ? (op.end - op.start) : in.width;
            const uint32_t tile_h =
                op.horizontal ? in.height : (op.end - op.start);
            const size_t tile_bytes =
                static_cast<size_t>(tile_w) * tile_h * 3u * sizeof(float);
            op.upload_slot = op.has_second ? 0u : static_cast<uint32_t>(i);
            float* slot_ptr = reinterpret_cast<float*>(
                upload_base + static_cast<uint64_t>(op.upload_slot) *
                    slot_stride_);
            if (op.horizontal) {
                pack_horizontal(*op.src1, op.start, op.end, slot_ptr);
            } else {
                pack_vertical(*op.src1, op.start, op.end, slot_ptr);
            }
            ++host_pack_calls_;
            host_pack_bytes_ += tile_bytes;
            if (op.has_second) {
                if (op.src2 == nullptr) {
                    throw std::runtime_error("missing second tile input");
                }
                float* slot1 = reinterpret_cast<float*>(
                    upload_base + slot_stride_);
                if (op.horizontal) {
                    pack_horizontal(*op.src2, op.start, op.end, slot1);
                } else {
                    pack_vertical(*op.src2, op.start, op.end, slot1);
                }
                ++host_pack_calls_;
                host_pack_bytes_ += tile_bytes;
            }
            op.readback_slot = op.has_second ? 0u : static_cast<uint32_t>(i);
        }
        const auto pack_end = std::chrono::steady_clock::now();
        host_pack_ms_total_ +=
            std::chrono::duration<double, std::milli>(
                pack_end - pack_start).count();
        check_vk(api_.vkResetCommandBuffer(cmd_, 0u),
                 "vkResetCommandBuffer");
        VkCommandBufferBeginInfo bi{};
        bi.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO;
        bi.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
        check_vk(api_.vkBeginCommandBuffer(cmd_, &bi),
                 "vkBeginCommandBuffer");
        for (size_t i = 0; i < ops.size(); ++i) {
            TileOp& op = ops[i];
            const uint32_t tile_w =
                op.horizontal ? (op.end - op.start) : in.width;
            const uint32_t tile_h =
                op.horizontal ? in.height : (op.end - op.start);
            const size_t tile_bytes =
                static_cast<size_t>(tile_w) * tile_h * 3u * sizeof(float);
            if (first_submit && i == 0u) {
                copy_buffer(buf_upload_, coeff_offset_, buf_coeffs_, 0u,
                            24u * sizeof(float), true);
                ++coeffs_upload_count_;
                first_submit = false;
            }
            copy_buffer(buf_upload_,
                        static_cast<size_t>(op.upload_slot) * slot_stride_,
                        buf_tile_a_, 0u, tile_bytes, true);
            if (op.has_second) {
                copy_buffer(buf_upload_, static_cast<size_t>(slot_stride_),
                            buf_tile_b_, 0u, tile_bytes, true);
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
                        VK_ACCESS_SHADER_READ_BIT | VK_ACCESS_SHADER_WRITE_BIT);
            ++carry_barrier_count_;
            if (op.horizontal) {
                HorizontalTilePC pc{in.width, in.height, op.start, op.end,
                                    op.backward ? 1u : 0u, in.active_mask,
                                    op.reset_flag ? 1u : 0u};
                cmd_dispatch(h_pipe_, &pc, sizeof(pc), in.height * 3u);
            } else {
                VerticalTilePC pc{};
                pc.width = in.width;
                pc.height = in.height;
                pc.y0 = op.start;
                pc.y1 = op.end;
                pc.phase = op.backward ? 1u : 0u;
                pc.active_mask = in.active_mask;
                pc.reset_y = op.reset_flag ? 1u : 0u;
                pc.weight[0] = in.weight[0];
                pc.weight[1] = in.weight[1];
                pc.weight[2] = in.weight[2];
                cmd_dispatch(v_pipe_, &pc, sizeof(pc), in.width * 3u);
            }
            cmd_barrier(VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                        VK_ACCESS_SHADER_WRITE_BIT,
                        VK_PIPELINE_STAGE_TRANSFER_BIT,
                        VK_ACCESS_TRANSFER_READ_BIT |
                            VK_ACCESS_TRANSFER_WRITE_BIT);
            ++compute_to_transfer_barrier_count_;
            copy_buffer(buf_tile_b_, 0u,
                        buf_readback_,
                        static_cast<size_t>(op.readback_slot) * slot_stride_,
                        tile_bytes, false);
            cmd_barrier(VK_PIPELINE_STAGE_TRANSFER_BIT,
                        VK_ACCESS_TRANSFER_WRITE_BIT,
                        VK_PIPELINE_STAGE_HOST_BIT,
                        VK_ACCESS_HOST_READ_BIT);
            ++transfer_to_host_barrier_count_;
        }
        check_vk(api_.vkEndCommandBuffer(cmd_), "vkEndCommandBuffer");
        check_vk(api_.vkResetFences(device_, 1u, &fence_), "vkResetFences");
        const uint64_t remaining_ns = remaining_stream_ns();
        if (remaining_ns == 0u) {
            throw std::runtime_error(
                "total tile streaming exceeded 100 s host deadline");
        }
        VkSubmitInfo submit{};
        submit.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO;
        submit.commandBufferCount = 1u;
        submit.pCommandBuffers = &cmd_;
        const auto submit_start = std::chrono::steady_clock::now();
        check_vk(api_.vkQueueSubmit(queue_, 1u, &submit, fence_),
                 "vkQueueSubmit");
        ++submission_count_;
        if (ops.size() > 1u) {
            ++batched_submission_count_;
        } else {
            ++single_tile_submission_count_;
        }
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
        const auto unpack_start = std::chrono::steady_clock::now();
        for (size_t i = 0; i < ops.size(); ++i) {
            TileOp& op = ops[i];
            const uint32_t tile_w =
                op.horizontal ? (op.end - op.start) : in.width;
            const uint32_t tile_h =
                op.horizontal ? in.height : (op.end - op.start);
            const size_t tile_bytes =
                static_cast<size_t>(tile_w) * tile_h * 3u * sizeof(float);
            const float* rb = reinterpret_cast<const float*>(
                readback_base + static_cast<uint64_t>(op.readback_slot) *
                    slot_stride_);
            if (op.horizontal) {
                unpack_horizontal(rb, op.start, op.end, *op.dst);
            } else {
                unpack_vertical(rb, op.start, op.end, *op.dst);
            }
            ++host_unpack_calls_;
            host_unpack_bytes_ += tile_bytes;
        }
        const auto unpack_end = std::chrono::steady_clock::now();
        host_unpack_ms_total_ +=
            std::chrono::duration<double, std::milli>(
                unpack_end - unpack_start).count();
        if (stream_started) {
            const auto now = std::chrono::steady_clock::now();
            const auto deadline = stream_start +
                std::chrono::nanoseconds(kDir20TotalStreamTimeoutNs);
            if (now > deadline) {
                // Fence completed: ordinary total-deadline timeout, normal
                // destructor cleanup (gpu_wait_failed_ stays false).
                throw std::runtime_error(
                    "total tile streaming exceeded 100 s host deadline");
            }
        }
    };
    std::fprintf(stdout, "DIR10_READY\n");
    std::fflush(stdout);
    wait_for_stdin_byte('G', "DIR10_READY");
    stream_start = std::chrono::steady_clock::now();
    stream_started = true;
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
    try {
        const auto upload_map_start = std::chrono::steady_clock::now();
        check_vk(api_.vkMapMemory(device_, buffers_[buf_upload_].memory, 0u,
                                  buffers_[buf_upload_].allocated, 0u,
                                  &upload_map),
                 "vkMapMemory(upload)");
        const auto upload_map_end = std::chrono::steady_clock::now();
        map_ms_total_ +=
            std::chrono::duration<double, std::milli>(
                upload_map_end - upload_map_start).count();
        ++map_count_;
        upload_mapped = true;
        upload_base = static_cast<uint8_t*>(upload_map);
        const auto readback_map_start = std::chrono::steady_clock::now();
        check_vk(api_.vkMapMemory(device_, buffers_[buf_readback_].memory, 0u,
                                  buffers_[buf_readback_].allocated, 0u,
                                  &readback_map),
                 "vkMapMemory(readback)");
        const auto readback_map_end = std::chrono::steady_clock::now();
        map_ms_total_ +=
            std::chrono::duration<double, std::milli>(
                readback_map_end - readback_map_start).count();
        ++map_count_;
        readback_mapped = true;
        readback_base = static_cast<uint8_t*>(readback_map);
        for (size_t i = 0; i < plan.x_ranges.size();) {
            std::vector<TileOp> batch;
            for (uint32_t k = 0u;
                 k < kMaxBatchTiles && i < plan.x_ranges.size();
                 ++k, ++i) {
                TileOp op;
                op.horizontal = true;
                op.backward = false;
                op.start = plan.x_ranges[i].first;
                op.end = plan.x_ranges[i].second;
                op.reset_flag = reset_x_;
                op.has_second = false;
                op.src1 = &in.frame;
                op.src2 = nullptr;
                op.dst = &plane;
                batch.push_back(op);
            }
            run_batch(batch);
        }
        for (size_t idx = plan.x_ranges.size(); idx > 0u;) {
            std::vector<TileOp> batch;
            for (uint32_t k = 0u; k < kMaxBatchTiles && idx > 0u;
                 ++k, --idx) {
                TileOp op;
                op.horizontal = true;
                op.backward = true;
                op.start = plan.x_ranges[idx - 1u].first;
                op.end = plan.x_ranges[idx - 1u].second;
                op.reset_flag = reset_x_;
                op.has_second = false;
                op.src1 = &plane;
                op.src2 = nullptr;
                op.dst = &plane;
                batch.push_back(op);
            }
            run_batch(batch);
        }
        for (size_t i = 0; i < plan.y_ranges.size();) {
            std::vector<TileOp> batch;
            for (uint32_t k = 0u;
                 k < kMaxBatchTiles && i < plan.y_ranges.size();
                 ++k, ++i) {
                TileOp op;
                op.horizontal = false;
                op.backward = false;
                op.start = plan.y_ranges[i].first;
                op.end = plan.y_ranges[i].second;
                op.reset_flag = reset_y_;
                op.has_second = false;
                op.src1 = &plane;
                op.src2 = nullptr;
                op.dst = &plane;
                batch.push_back(op);
            }
            run_batch(batch);
        }
        for (size_t idx = plan.y_ranges.size(); idx > 0u;) {
            std::vector<TileOp> batch;
            for (uint32_t k = 0u; k < 1u && idx > 0u; ++k, --idx) {
                TileOp op;
                op.horizontal = false;
                op.backward = true;
                op.start = plan.y_ranges[idx - 1u].first;
                op.end = plan.y_ranges[idx - 1u].second;
                op.reset_flag = reset_y_;
                op.has_second = true;
                op.src1 = &plane;
                op.src2 = &in.old_acc;
                op.dst = &in.old_acc;
                batch.push_back(op);
            }
            run_batch(batch);
        }
        unmap_stage(buf_upload_, upload_mapped);
        unmap_stage(buf_readback_, readback_mapped);
    } catch (...) {
        unmap_stage(buf_upload_, upload_mapped);
        unmap_stage(buf_readback_, readback_mapped);
        throw;
    }
    const auto stream_end = std::chrono::steady_clock::now();
    stream_wall_ms_ =
        std::chrono::duration<double, std::milli>(
            stream_end - stream_start).count();
    if (stream_end > stream_start +
        std::chrono::nanoseconds(kDir20TotalStreamTimeoutNs)) {
        // Fences completed: ordinary total-deadline timeout, normal cleanup.
        throw std::runtime_error(
            "total tile streaming exceeded 100 s host deadline");
    }
    check_vk(api_.vkQueueWaitIdle(queue_), "vkQueueWaitIdle");
    if (command_count_ != plan.commands ||
        submission_count_ != plan.submissions ||
        fence_wait_count_ != plan.fence_waits ||
        barrier_count_ != plan.barriers ||
        upload_barrier_count_ != plan.commands ||
        carry_barrier_count_ != plan.commands ||
        compute_to_transfer_barrier_count_ != plan.commands ||
        transfer_to_host_barrier_count_ != plan.commands ||
        copy_count_ != plan.copies ||
        coeffs_upload_count_ != 1u ||
        map_count_ != 2u || unmap_count_ != 2u ||
        batched_submission_count_ != plan.batched_submissions ||
        single_tile_submission_count_ != plan.single_tile_submissions ||
        host_pack_calls_ != plan.host_pack_calls ||
        host_pack_bytes_ != plan.host_pack_bytes ||
        host_unpack_calls_ != plan.host_unpack_calls ||
        host_unpack_bytes_ != plan.host_unpack_bytes ||
        upload_bytes_ != plan.upload_transfer_bytes ||
        readback_bytes_ != plan.readback_transfer_bytes) {
        throw std::runtime_error(
            "recorded DIR-20 accounting mismatch against dynamic plan");
    }
    total_transfer_bytes_ = upload_bytes_ + readback_bytes_;
    if (allocations_.size() > kDir20MaxBuffers ||
        peak_bytes_ > kDir20VramBudgetBytes) {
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
    write_stats(args, in, plan);
    std::fprintf(stdout, "DIR10_DRAINED\n");
    std::fflush(stdout);
    wait_for_stdin_byte('X', "DIR10_DRAINED");
    std::printf(
        "iir20_vulkan mode=%s width=%u height=%u tile_x=%u tile_y=%u "
        "x_tiles=%u y_tiles=%u commands=%u submissions=%u barriers=%u "
        "maps=%u budget_bytes=%llu peak_bytes=%llu elapsed_ms=%.3f "
        "stream_wall_ms=%.3f\n",
        args.mode.c_str(), in.width, in.height, plan.tile_x, plan.tile_y,
        plan.x_tiles, plan.y_tiles, command_count_, submission_count_,
        barrier_count_, map_count_,
        static_cast<unsigned long long>(kDir20VramBudgetBytes),
        static_cast<unsigned long long>(peak_bytes_), elapsed_ms_,
        stream_wall_ms_);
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
        std::fprintf(stderr, "iir20_vulkan: error: %s\n", e.what());
        return 1;
    }
}
