// Cache the normalized probability grid, never the source image or a fallback matte.
#pragma once

#include "cache_hash.hpp"

#include <algorithm>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <mutex>
#include <random>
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
    static std::mutex mutex;
    std::lock_guard<std::mutex> lock(mutex);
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

}  // namespace spkhost::prediction_cache
