// Cache the normalized probability grid, never the source image or a fallback matte.
#pragma once

#include "cache_hash.hpp"
#include "subject_outcome.hpp"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <memory>
#include <mutex>
#include <random>
#include <string>
#include <vector>

namespace spkhost::prediction_cache {
namespace fs = std::filesystem;

constexpr uint64_t max_bytes = 128ull << 20;
constexpr size_t max_entries = 32;
constexpr uint64_t basis = 14695981039346656037ull;

// Read the actual weights. A pack replaced at the same path with the same
// length must not inherit the previous network's predictions.
inline std::string key(const fs::path& model, uint64_t config, const std::vector<float>& input) {
    std::ifstream stream(model, std::ios::binary);
    if (!stream) return {};
    std::vector<char> chunk(256 * 1024);
    uint64_t weights = config;
    size_t bytes = 0;
    while (stream.read(chunk.data(), chunk.size()) || stream.gcount()) {
        const auto count = size_t(stream.gcount());
        cache_hash::fnv1a_update(weights, chunk.data(), count);
        bytes += count;
    }
    if (!stream.eof() || stream.bad() || bytes == 0) return {};
    uint64_t pixels = basis;
    cache_hash::fnv1a_update(pixels, input.data(), input.size() * sizeof(float));
    return cache_hash::hex_u64(weights) + cache_hash::hex_u64(pixels);
}

inline bool valid(const std::vector<float>& grid) {
    return !grid.empty() && std::all_of(grid.begin(), grid.end(),
        [](float p) { return p >= 0.0f && p <= 1.0f; });
}

inline uint64_t checksum(const std::string& id, const std::vector<float>& grid) {
    uint64_t value = basis;
    cache_hash::fnv1a_str(value, id);
    cache_hash::fnv1a_update(value, grid.data(), grid.size() * sizeof(float));
    return value;
}

inline std::mutex& store_mutex() {
    static std::mutex mutex;
    return mutex;
}

inline bool load(const fs::path& dir, const std::string& id, size_t count, std::vector<float>& out) {
    if (id.empty() || !count || count > (max_bytes - sizeof(uint64_t)) / sizeof(float)) return false;
    const auto path = dir / (id + ".crsp");
    std::error_code ec;
    if (!fs::is_regular_file(fs::symlink_status(path, ec)) ||
        fs::file_size(path, ec) != sizeof(uint64_t) + count * sizeof(float)) return false;
    std::ifstream file(path, std::ios::binary);
    uint64_t expected = 0;
    std::vector<float> grid(count);
    if (!file.read(reinterpret_cast<char*>(&expected), sizeof(expected)) ||
        !file.read(reinterpret_cast<char*>(grid.data()), count * sizeof(float)) ||
        !valid(grid) || checksum(id, grid) != expected) return false;
    out.swap(grid);
    file.close();
    fs::last_write_time(path, fs::file_time_type::clock::now(), ec);
    return true;
}

inline bool make_room(const fs::path& dir, uint64_t incoming, uint64_t budget) {
    struct Entry { fs::path path; fs::file_time_type time; uint64_t bytes; };
    std::vector<Entry> entries;
    uint64_t total = incoming;
    for (const auto& item : fs::directory_iterator(dir)) {
        if (!fs::is_regular_file(item.symlink_status()) || item.path().extension() != ".crsp") continue;
        const auto name = item.path().stem().string();
        if (name.size() != 32 || name.find_first_not_of("0123456789abcdef") != std::string::npos) continue;
        entries.push_back({item.path(), item.last_write_time(), item.file_size()});
        total += entries.back().bytes;
    }
    std::sort(entries.begin(), entries.end(), [](const Entry& a, const Entry& b) { return a.time < b.time; });
    size_t left = entries.size();
    for (const auto& item : entries) {
        if (total <= budget && left < max_entries) break;
        std::error_code ec;
        if (fs::remove(item.path, ec)) {
            total -= item.bytes;
            --left;
        }
    }
    return total <= budget && left < max_entries;
}

inline bool store(const fs::path& dir, const std::string& id, const std::vector<float>& grid,
                  uint64_t budget = max_bytes) {
    const uint64_t bytes = sizeof(uint64_t) + grid.size() * sizeof(float);
    if (id.empty() || bytes > budget || !valid(grid)) return false;
    std::lock_guard<std::mutex> lock(store_mutex());
    fs::create_directories(dir);
    if (fs::is_symlink(dir) || !make_room(dir, bytes, budget)) return false;
    const auto path = dir / (id + ".crsp");
    const auto temp = dir / (id + "." + std::to_string(std::random_device{}()) + ".tmp");
    const auto digest = checksum(id, grid);
    std::ofstream file(temp, std::ios::binary | std::ios::trunc);
    file.write(reinterpret_cast<const char*>(&digest), sizeof(digest));
    file.write(reinterpret_cast<const char*>(grid.data()), grid.size() * sizeof(float));
    file.close();
    std::error_code ec;
    if (file) {
        fs::rename(temp, path, ec);
        if (!ec) return true;
    }
    fs::remove(temp, ec);
    return false;
}

// ---------------------------------------------------------------------------
// Provenance-bearing prediction entries (v2).
//
// The legacy 8-byte-header format has no source metadata.  New neural
// predictions carry a fixed header with their origin (model kind, provider,
// requested EP/device, actual device, CPU fallback reason) and checksums for
// both header and payload.  Old files are reported as Legacy and deliberately
// missed/recomputed; corrupt or truncated files are reported as Corrupt and
// never served.
// ---------------------------------------------------------------------------

constexpr uint32_t meta_version = 2;
constexpr size_t meta_header_bytes = 192;
constexpr char meta_magic[8] = {'C', 'R', 'S', 'P', 'V', '2', '\0', '\0'};

constexpr size_t off_version = 8;
constexpr size_t off_header_size = 12;
constexpr size_t off_count = 16;
constexpr size_t off_flags = 20;
constexpr size_t off_requested_device = 24;
constexpr size_t off_device = 28;
constexpr size_t off_payload_checksum = 32;
constexpr size_t off_header_checksum = 40;
constexpr size_t off_id_hash = 48;
constexpr size_t off_source = 60;
constexpr size_t off_cache = 76;
constexpr size_t off_model = 92;
constexpr size_t off_provider = 108;
constexpr size_t off_requested_ep = 132;
constexpr size_t off_reason = 156;
constexpr size_t field_source = 16;
constexpr size_t field_cache = 16;
constexpr size_t field_model = 16;
constexpr size_t field_provider = 24;
constexpr size_t field_requested_ep = 24;
constexpr size_t field_reason = 36;
static_assert(off_reason + field_reason == meta_header_bytes, "meta header layout");

enum class LoadStatus { Miss, Hit, Legacy, Corrupt };

inline void put_u32(char* base, size_t offset, uint32_t value) {
    const uint32_t le = value;
    std::memcpy(base + offset, &le, sizeof(le));
}

inline uint32_t get_u32(const char* base, size_t offset) {
    uint32_t le = 0;
    std::memcpy(&le, base + offset, sizeof(le));
    return le;
}

inline void put_u64(char* base, size_t offset, uint64_t value) {
    std::memcpy(base + offset, &value, sizeof(value));
}

inline uint64_t get_u64(const char* base, size_t offset) {
    uint64_t value = 0;
    std::memcpy(&value, base + offset, sizeof(value));
    return value;
}

inline void put_i32(char* base, size_t offset, int value) {
    int32_t v = static_cast<int32_t>(value);
    std::memcpy(base + offset, &v, sizeof(v));
}

inline int get_i32(const char* base, size_t offset) {
    int32_t v = 0;
    std::memcpy(&v, base + offset, sizeof(v));
    return static_cast<int>(v);
}

inline void put_field(char* base, size_t offset, size_t size, const std::string& text) {
    std::memset(base + offset, 0, size);
    const size_t copy = std::min(text.size(), size - 1);
    if (copy) std::memcpy(base + offset, text.data(), copy);
}

inline bool get_field(const char* base, size_t offset, size_t size, std::string& out) {
    size_t length = 0;
    while (length < size && base[offset + length] != '\0') ++length;
    if (length == size) return false;  // not NUL terminated within the field
    out.assign(base + offset, length);
    return true;
}

inline bool valid_meta_id(const std::string& id) {
    return id.size() == 32 && id.find_first_not_of("0123456789abcdef") == std::string::npos;
}

inline uint64_t id_digest(const std::string& id) {
    uint64_t value = basis;
    cache_hash::fnv1a_update(value, id.data(), id.size());
    return value;
}

inline uint64_t header_digest(const char* header) {
    std::array<char, meta_header_bytes> copy{};
    std::memcpy(copy.data(), header, meta_header_bytes);
    std::memset(copy.data() + off_header_checksum, 0, sizeof(uint64_t));
    uint64_t value = basis;
    cache_hash::fnv1a_update(value, copy.data(), copy.size());
    return value;
}

inline bool safe_token(const std::string& text, size_t max_size, bool allow_underscore = true) {
    if (text.empty() || text.size() + 1 > max_size) return false;
    for (char c : text) {
        const bool alpha = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z');
        const bool digit = c >= '0' && c <= '9';
        const bool under = allow_underscore && c == '_';
        const bool hyphen = allow_underscore && c == '-';
        if (!alpha && !digit && !under && !hyphen) return false;
    }
    return true;
}

inline bool known_provider(const std::string& provider) {
    return provider == "CPU" || provider == "DirectML" || provider == "CUDA" ||
           provider == "TensorRT" || provider == "OpenVINO";
}

inline bool known_requested_ep(const std::string& ep) {
    return ep == "auto" || ep == "cpu" || ep == "dml" || ep == "cuda" ||
           ep == "tensorrt" || ep == "openvino";
}

inline bool known_model_kind(const std::string& model) {
    return model == "isnet" || model == "birefnet" || model == "custom" || model == "unknown";
}

inline bool known_cache_kind(const std::string& cache) {
    return cache == "none" || cache == "prediction" || cache == "mask";
}

inline bool origin_fields_valid(const SubjectOutcome& origin) {
    if (origin.source != "ai") return false;
    if (origin.cpu_fallback || origin.reason != "none") return false;
    if (!known_cache_kind(origin.cache)) return false;
    if (!known_model_kind(origin.model)) return false;
    if (!known_provider(origin.provider)) return false;
    if (!known_requested_ep(origin.requested_ep)) return false;
    if (!safe_token(origin.reason, field_reason)) return false;
    if (origin.requested_device < -1 || origin.requested_device > 15) return false;
    if (origin.provider == "CPU") {
        if (origin.device != -1) return false;
    } else if (origin.provider == "OpenVINO") {
        if (origin.device != -1) return false;
    } else if (origin.device < 0 || origin.device > 15) {
        return false;
    }
    return origin.inferred;
}

inline void encode_meta_header(const std::string& id, size_t count, const SubjectOutcome& origin,
                               std::array<char, meta_header_bytes>& header) {
    header.fill(0);
    std::memcpy(header.data(), meta_magic, sizeof(meta_magic));
    put_u32(header.data(), off_version, meta_version);
    put_u32(header.data(), off_header_size, static_cast<uint32_t>(meta_header_bytes));
    put_u32(header.data(), off_count, static_cast<uint32_t>(count));
    uint32_t flags = 0;
    if (origin.inferred) flags |= 1u;
    if (origin.cpu_fallback) flags |= 2u;
    put_u32(header.data(), off_flags, flags);
    put_i32(header.data(), off_requested_device, origin.requested_device);
    put_i32(header.data(), off_device, origin.device);
    put_u64(header.data(), off_id_hash, id_digest(id));
    put_field(header.data(), off_source, field_source, origin.source);
    put_field(header.data(), off_cache, field_cache, origin.cache);
    put_field(header.data(), off_model, field_model, origin.model);
    put_field(header.data(), off_provider, field_provider, origin.provider);
    put_field(header.data(), off_requested_ep, field_requested_ep, origin.requested_ep);
    put_field(header.data(), off_reason, field_reason, origin.reason);
    put_u64(header.data(), off_header_checksum, header_digest(header.data()));
}

inline bool decode_meta_header(const std::string& id, size_t count, const char* header,
                               SubjectOutcome& origin) {
    if (std::memcmp(header, meta_magic, sizeof(meta_magic)) != 0) return false;
    if (get_u32(header, off_version) != meta_version) return false;
    if (get_u32(header, off_header_size) != meta_header_bytes) return false;
    if (get_u32(header, off_count) != count) return false;
    if (get_u64(header, off_header_checksum) != header_digest(header)) return false;
    if (get_u64(header, off_id_hash) != id_digest(id)) return false;
    const uint32_t flags = get_u32(header, off_flags);
    if ((flags & ~3u) != 0) return false;
    SubjectOutcome parsed;
    if (!get_field(header, off_source, field_source, parsed.source)) return false;
    if (!get_field(header, off_cache, field_cache, parsed.cache)) return false;
    if (!get_field(header, off_model, field_model, parsed.model)) return false;
    if (!get_field(header, off_provider, field_provider, parsed.provider)) return false;
    if (!get_field(header, off_requested_ep, field_requested_ep, parsed.requested_ep)) return false;
    if (!get_field(header, off_reason, field_reason, parsed.reason)) return false;
    parsed.requested_device = get_i32(header, off_requested_device);
    parsed.device = get_i32(header, off_device);
    parsed.cpu_fallback = (flags & 2u) != 0;
    parsed.inferred = (flags & 1u) != 0;
    if (!origin_fields_valid(parsed)) return false;
    origin = std::move(parsed);
    return true;
}

inline bool store_with_origin(const fs::path& dir, const std::string& id, const std::vector<float>& grid,
                              const SubjectOutcome& origin, uint64_t budget = max_bytes) {
    if (!valid_meta_id(id) || !valid(grid) || !origin_fields_valid(origin)) return false;
    if (grid.size() > (max_bytes - meta_header_bytes) / sizeof(float)) return false;
    const uint64_t bytes = meta_header_bytes + grid.size() * sizeof(float);
    if (bytes > budget) return false;
    std::array<char, meta_header_bytes> header{};
    encode_meta_header(id, grid.size(), origin, header);
    const uint64_t payload_digest = checksum(id, grid);
    put_u64(header.data(), off_payload_checksum, payload_digest);
    // header checksum covers the payload checksum field as well
    put_u64(header.data(), off_header_checksum, header_digest(header.data()));
    std::lock_guard<std::mutex> lock(store_mutex());
    fs::create_directories(dir);
    if (fs::is_symlink(dir) || !make_room(dir, bytes, budget)) return false;
    const auto path = dir / (id + ".crsp");
    const auto temp = dir / (id + "." + std::to_string(std::random_device{}()) + ".tmp");
    std::ofstream file(temp, std::ios::binary | std::ios::trunc);
    file.write(header.data(), header.size());
    file.write(reinterpret_cast<const char*>(grid.data()), grid.size() * sizeof(float));
    file.close();
    std::error_code ec;
    if (file) {
        fs::rename(temp, path, ec);
        if (!ec) return true;
    }
    fs::remove(temp, ec);
    return false;
}

inline bool load_with_origin(const fs::path& dir, const std::string& id, size_t count,
                             std::vector<float>& out, SubjectOutcome& origin,
                             LoadStatus* status = nullptr) {
    auto report = [&](LoadStatus value) {
        if (status) *status = value;
        return false;
    };
    if (!valid_meta_id(id) || !count || count > (max_bytes - meta_header_bytes) / sizeof(float))
        return report(LoadStatus::Miss);
    const auto path = dir / (id + ".crsp");
    std::error_code ec;
    if (!fs::is_regular_file(fs::symlink_status(path, ec))) return report(LoadStatus::Miss);
    const uint64_t legacy_size = sizeof(uint64_t) + uint64_t(count) * sizeof(float);
    const uint64_t meta_size = meta_header_bytes + uint64_t(count) * sizeof(float);
    const uint64_t size = fs::file_size(path, ec);
    if (ec) return report(LoadStatus::Miss);
    if (size == legacy_size) return report(LoadStatus::Legacy);
    if (size != meta_size) return report(LoadStatus::Corrupt);
    std::ifstream file(path, std::ios::binary);
    if (!file) return report(LoadStatus::Miss);
    std::array<char, meta_header_bytes> header{};
    if (!file.read(header.data(), static_cast<std::streamsize>(header.size())))
        return report(LoadStatus::Corrupt);
    SubjectOutcome parsed;
    if (!decode_meta_header(id, count, header.data(), parsed)) return report(LoadStatus::Corrupt);
    std::vector<float> grid(count);
    if (!file.read(reinterpret_cast<char*>(grid.data()),
                   static_cast<std::streamsize>(count * sizeof(float))) ||
        !valid(grid)) {
        return report(LoadStatus::Corrupt);
    }
    if (checksum(id, grid) != get_u64(header.data(), off_payload_checksum))
        return report(LoadStatus::Corrupt);
    out.swap(grid);
    origin = std::move(parsed);
    file.close();
    fs::last_write_time(path, fs::file_time_type::clock::now(), ec);
    if (status) *status = LoadStatus::Hit;
    return true;
}

}  // namespace spkhost::prediction_cache
