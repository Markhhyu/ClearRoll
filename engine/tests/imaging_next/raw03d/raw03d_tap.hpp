// RAW-03D out-of-tree low-light stage tap and chunked writer.
//
// Copied by raw03d_instrument.py into a fresh source copy only.  Never part of
// the product tree or build.  No stage file is written when RAW03D_DUMP_DIR is
// unset; receipts and op checks remain no-ops/valid when RAW03A_RECEIPT unset.
// Chunked output reads rows in bounded chunks and never allocates a full-frame
// CPU plane, so it is reusable for C real shots outside the repo.
#pragma once

#include "gpu/gpu.hpp"
#include "image.hpp"

#include <algorithm>
#include <cctype>
#include <cerrno>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <sstream>
#include <string>
#include <system_error>
#include <vector>

namespace raw03d {

inline int op_code(std::string& error) {
    const char* value = std::getenv("RAW03D_OP");
    if (!value) return 1;  // unset: A baseline
    const std::string text(value);
    if (text == "A") return 1;
    if (text == "D2") return 2;
    error = "invalid RAW03D_OP arm (expected exact A or D2; empty or other values rejected)";
    return 0;
}

inline std::string op_requested() {
    const char* value = std::getenv("RAW03D_OP");
    return value ? std::string(value) : std::string("A");
}

inline const char* op_name(int code) {
    switch (code) {
        case 1: return "A";
        case 2: return "D2";
        default: return "invalid";
    }
}

inline std::string dump_dir() {
    const char* value = std::getenv("RAW03D_DUMP_DIR");
    return value ? std::string(value) : std::string();
}

inline std::string run_prefix() {
    const char* value = std::getenv("RAW03D_RUN");
    if (!value || !*value) value = std::getenv("RAW03A_RUN");
    if (!value || !*value) return std::string();
    std::string out;
    for (const char* p = value; *p; ++p) {
        const unsigned char c = static_cast<unsigned char>(*p);
        out.push_back((std::isalnum(c) || c == '_' || c == '-' || c == '.') ? char(c) : '_');
    }
    return out;
}

inline std::string raw_stages() {
    const char* value = std::getenv("RAW03D_STAGES");
    if (!value) return "linear_in,grade,convert,out16";
    return std::string(value);
}

inline bool first_only_enabled(bool& enabled, std::string& error) {
    const char* value = std::getenv("RAW03D_FIRST_ONLY");
    if (!value || !*value || std::string(value) == "0") {
        enabled = false;
        return true;
    }
    if (std::string(value) == "1") {
        enabled = true;
        return true;
    }
    error = "RAW03D_FIRST_ONLY must be unset, 0 or 1";
    return false;
}

inline bool first_only_enabled() {
    bool enabled = false;
    std::string error;
    if (!first_only_enabled(enabled, error)) return false;
    return enabled;
}

// Per-render-call context shared by engine.cpp (film stage hooks) and
// view_process.cpp (grade/color/output hooks).  With RAW03D_FIRST_ONLY=1 only
// the first ordinary PV2 preview reads back stages; every later call (proof,
// preview, export) still writes a compatible receipt with stage_readback=false.
inline bool g_call_readback = true;
inline bool g_call_first_only = false;
inline bool g_call_normal_preview = false;
inline bool g_call_first_preview = false;
inline bool g_first_preview_claimed = false;

inline bool begin_call(bool normal_preview, std::string& error) {
    bool first_only = false;
    if (!first_only_enabled(first_only, error)) return false;
    g_call_first_only = first_only;
    g_call_normal_preview = normal_preview;
    g_call_first_preview = false;
    g_call_readback = true;
    if (dump_dir().empty()) return true;
    if (!first_only) return true;
    if (normal_preview && !g_first_preview_claimed) {
        g_first_preview_claimed = true;
        g_call_first_preview = true;
        g_call_readback = true;
    } else {
        g_call_readback = false;
    }
    return true;
}

inline bool call_readback() { return g_call_readback; }

inline bool call_first_preview() { return g_call_first_preview; }

inline std::vector<std::string> stage_tokens(std::string& error) {
    const std::string text = raw_stages();
    if (text.empty()) {
        error = "RAW03D_STAGES must not be empty";
        return {};
    }
    std::vector<std::string> out;
    std::string token;
    std::stringstream ss(text);
    while (std::getline(ss, token, ',')) {
        const auto a = token.find_first_not_of(" \t");
        const auto b = token.find_last_not_of(" \t");
        if (a == std::string::npos) continue;
        token = token.substr(a, b - a + 1);
        if (token == "linear_in" || token == "grade" || token == "convert" ||
            token == "out16" || token == "film_in" || token == "film_negative") {
            if (std::find(out.begin(), out.end(), token) == out.end())
                out.push_back(token);
        } else {
            error = "invalid RAW03D_STAGES entry: " + token;
            return {};
        }
    }
    if (out.empty()) {
        error = "RAW03D_STAGES has no valid stages";
    }
    return out;
}

inline int chunk_rows_env(std::string& error) {
    const char* value = std::getenv("RAW03D_CHUNK_ROWS");
    if (!value || !*value) return 256;
    char* end = nullptr;
    errno = 0;
    const long parsed = std::strtol(value, &end, 10);
    if (errno != 0 || !end || *end != '\0' || parsed <= 0 || parsed > 1000000) {
        error = "RAW03D_CHUNK_ROWS must be a positive integer";
        return 0;
    }
    return int(parsed);
}

inline bool validate_env(std::string& error) {
    std::string e;
    (void)stage_tokens(e);
    if (!e.empty()) {
        error = e;
        return false;
    }
    if (chunk_rows_env(e) == 0 || !e.empty()) {
        error = e.empty() ? "invalid RAW03D_CHUNK_ROWS" : e;
        return false;
    }
    bool first_only = false;
    if (!first_only_enabled(first_only, e)) {
        error = e;
        return false;
    }
    return true;
}

inline bool stage_enabled(const char* stage) {
    if (dump_dir().empty()) return false;
    if (!call_readback()) return false;
    std::string error;
    const auto tokens = stage_tokens(error);
    if (!error.empty()) return false;
    return std::find(tokens.begin(), tokens.end(), std::string(stage)) != tokens.end();
}

inline std::string stage_config_json() {
    std::string error;
    const auto tokens = stage_tokens(error);
    const bool dump_on = !dump_dir().empty();
    std::ostringstream out;
    out << "\"stage_dump\":" << (dump_on ? "true" : "false")
        << ",\"stages\":[";
    for (size_t i = 0; i < tokens.size(); ++i) {
        if (i) out << ",";
        out << "\"" << tokens[i] << "\"";
    }
    bool first_only = false;
    (void)first_only_enabled(first_only, error);
    out << "],\"chunk_rows\":" << chunk_rows_env(error)
        << ",\"first_only\":" << (first_only ? "true" : "false")
        << ",\"stage_readback\":" << ((dump_on && call_readback()) ? "true" : "false")
        << ",\"first_preview\":" << ((dump_on && call_first_preview()) ? "true" : "false");
    return out.str();
}

inline std::string file_path(const char* stage, const char* ext) {
    const std::string prefix = run_prefix();
    const std::string dir = dump_dir();
    return dir + "/" + (prefix.empty() ? std::string() : prefix + "_") + stage + "." + ext;
}

inline bool write_text_file(const std::string& path, const std::string& text,
                            std::string& error) {
    std::FILE* file = std::fopen(path.c_str(), "wb");
    if (!file) {
        error = "raw03d: cannot create metadata file";
        return false;
    }
    const bool ok = text.empty() || std::fwrite(text.data(), 1, text.size(), file) == text.size();
    const bool closed = std::fclose(file) == 0;
    if (!ok || !closed) {
        error = "raw03d: cannot write metadata file";
        return false;
    }
    return true;
}

inline bool ensure_dump_dir(std::string& error) {
    const std::string dir = dump_dir();
    if (dir.empty()) return true;
    std::error_code ec;
    std::filesystem::create_directories(std::filesystem::path(dir), ec);
    if (ec) {
        error = "raw03d: cannot create RAW03D_DUMP_DIR";
        return false;
    }
    return true;
}

inline bool write_meta(const char* stage, const std::string& meta, std::string& error) {
    return write_text_file(file_path(stage, "json"), meta, error);
}

inline bool append_receipt(const std::string& line, std::string& error) {
    const char* path = std::getenv("RAW03A_RECEIPT");
    if (!path || !*path) return true;
    std::FILE* file = std::fopen(path, "a");
    if (!file) {
        error = "raw03d: cannot open receipt log";
        return false;
    }
    const bool wrote = std::fprintf(file, "%s\n", line.c_str()) > 0;
    const bool closed = std::fclose(file) == 0;
    if (!wrote || !closed) {
        error = "raw03d: cannot append receipt log";
        return false;
    }
    return true;
}

inline bool dump_f32_image(spk::gpu::Gpu* gpu, const spk::Image& image,
                           const char* stage, const std::string& extra,
                           std::string& error) {
    if (!stage_enabled(stage)) return true;
    if (!gpu || !image.valid() || image.c != 3) {
        error = std::string("raw03d: invalid image for ") + stage;
        return false;
    }
    if (!ensure_dump_dir(error)) return false;
    std::string e;
    const int requested = chunk_rows_env(e);
    if (requested <= 0 || !e.empty()) {
        error = e.empty() ? "invalid RAW03D_CHUNK_ROWS" : e;
        return false;
    }
    const int rows_per = std::min(requested, int(image.h));
    const std::size_t row_bytes = std::size_t(image.w) * 3u * sizeof(float);
    const std::string path = file_path(stage, "f32");
    std::FILE* file = std::fopen(path.c_str(), "wb");
    if (!file) {
        error = std::string("raw03d: cannot create stage file for ") + stage;
        return false;
    }
    std::vector<unsigned char> host;
    std::size_t chunks = 0;
    std::size_t total = 0;
    bool ok = true;
    for (uint32_t row = 0; row < image.h; row += uint32_t(rows_per)) {
        const uint32_t rows = std::min<uint32_t>(uint32_t(rows_per), image.h - row);
        const std::size_t bytes = std::size_t(rows) * row_bytes;
        host.resize(bytes);
        const std::size_t offset = std::size_t(row) * row_bytes;
        if (!gpu->read(image.buf.get(), offset, host.data(), bytes, error)) {
            ok = false;
            break;
        }
        if (std::fwrite(host.data(), 1, bytes, file) != bytes) {
            error = std::string("raw03d: cannot write stage file for ") + stage;
            ok = false;
            break;
        }
        ++chunks;
        total += bytes;
    }
    const bool closed = std::fclose(file) == 0;
    if (!ok || !closed) {
        if (error.empty()) error = std::string("raw03d: cannot write stage file for ") + stage;
        return false;
    }
    std::ostringstream meta;
    meta << "{\"stage\":\"" << stage << "\",\"width\":" << image.w
         << ",\"height\":" << image.h << ",\"channels\":3,\"dtype\":\"float32\""
         << ",\"chunk_rows\":" << rows_per << ",\"chunks\":" << chunks
         << ",\"bytes\":" << total;
    if (!extra.empty()) meta << "," << extra;
    meta << "}";
    return write_meta(stage, meta.str(), error);
}

inline bool dump_packed16(spk::gpu::Gpu* gpu, spk::gpu::Buffer* buffer,
                          std::size_t bytes, uint32_t width, uint32_t height,
                          uint32_t channels, uint32_t bits, const char* stage,
                          const std::string& extra, std::string& error) {
    if (!stage_enabled(stage)) return true;
    if (!gpu || !buffer) {
        error = std::string("raw03d: null buffer for ") + stage;
        return false;
    }
    if (bits != 16u) return true;  // 8-bit proof/32-bit linear: skip out16, no error
    if (!ensure_dump_dir(error)) return false;
    std::string e;
    int requested = chunk_rows_env(e);
    if (requested <= 0 || !e.empty()) {
        error = e.empty() ? "invalid RAW03D_CHUNK_ROWS" : e;
        return false;
    }
    const std::size_t row_bytes = std::size_t(width) * channels * 2u;
    const std::size_t total_bytes = bytes;
    const std::size_t padded_total = (total_bytes + 3u) & ~std::size_t(3u);
    if (row_bytes == 0 || total_bytes < row_bytes) {
        error = "raw03d: invalid out16 shape";
        return false;
    }
    int rows_per = std::min(requested, int(height));
    if ((row_bytes % 4u) != 0u && (rows_per % 2) != 0 && rows_per < int(height)) rows_per += 1;
    const std::string path = file_path(stage, "u16");
    std::FILE* file = std::fopen(path.c_str(), "wb");
    if (!file) {
        error = std::string("raw03d: cannot create stage file for ") + stage;
        return false;
    }
    std::vector<unsigned char> host;
    std::size_t chunks = 0;
    std::size_t written = 0;
    bool ok = true;
    for (uint32_t row = 0; row < height; row += uint32_t(rows_per)) {
        const uint32_t rows = std::min<uint32_t>(uint32_t(rows_per), height - row);
        const std::size_t chunk_bytes = std::size_t(rows) * row_bytes;
        const std::size_t offset = std::size_t(row) * row_bytes;
        if (offset + chunk_bytes > total_bytes) {
            error = "raw03d: out16 chunk exceeds output bytes";
            ok = false;
            break;
        }
        std::size_t read_bytes = (chunk_bytes + 3u) & ~std::size_t(3u);
        if (offset + read_bytes > padded_total) read_bytes = padded_total - offset;
        if (read_bytes < chunk_bytes) {
            error = "raw03d: out16 padded read too small";
            ok = false;
            break;
        }
        host.resize(read_bytes);
        if (!gpu->read(buffer, offset, host.data(), read_bytes, error)) {
            ok = false;
            break;
        }
        if (std::fwrite(host.data(), 1, chunk_bytes, file) != chunk_bytes) {
            error = std::string("raw03d: cannot write stage file for ") + stage;
            ok = false;
            break;
        }
        ++chunks;
        written += chunk_bytes;
    }
    const bool closed = std::fclose(file) == 0;
    if (!ok || !closed) {
        if (error.empty()) error = std::string("raw03d: cannot write stage file for ") + stage;
        return false;
    }
    std::ostringstream meta;
    meta << "{\"stage\":\"" << stage << "\",\"width\":" << width
         << ",\"height\":" << height << ",\"channels\":" << channels
         << ",\"bits\":" << bits << ",\"dtype\":\"uint16\""
         << ",\"chunk_rows\":" << rows_per << ",\"chunks\":" << chunks
         << ",\"bytes\":" << written;
    if (!extra.empty()) meta << "," << extra;
    meta << "}";
    return write_meta(stage, meta.str(), error);
}

}  // namespace raw03d
