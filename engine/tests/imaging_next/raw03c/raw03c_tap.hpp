// RAW-03C out-of-tree operator and stage tap.
//
// Copied by raw03c_instrument.py into a fresh source copy only. Never part of
// the product tree or build.  Every writer is a no-op when RAW03A_STAGE_DIR is
// unset, so the instrumented build can serve as its own control.
#pragma once

#include "gpu/gpu.hpp"
#include "image.hpp"

#include <cctype>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <iomanip>
#include <sstream>
#include <string>
#include <vector>

namespace raw03c {

inline int op_code(std::string& error) {
    const char* value = std::getenv("RAW03C_OP");
    if (!value) return 1;  // unset: A, baseline PV2 linear contrast
    const std::string text(value);
    if (text == "A") return 1;
    if (text == "C") return 2;
    if (text == "D") return 3;
    if (text == "D2") return 4;
    error = "invalid RAW03C_OP arm (expected exact A, C, D or D2; empty or other values rejected)";
    return 0;
}

inline std::string op_requested() {
    const char* value = std::getenv("RAW03C_OP");
    if (!value) return "A";
    return std::string(value);
}

inline const char* op_name(int code) {
    switch (code) {
        case 1: return "A";
        case 2: return "C";
        case 3: return "D";
        case 4: return "D2";
        default: return "invalid";
    }
}

inline std::string stage_dir() {
    const char* value = std::getenv("RAW03A_STAGE_DIR");
    return value ? std::string(value) : std::string();
}

inline std::string stage_prefix() {
    const char* value = std::getenv("RAW03A_RUN");
    if (!value || !*value) return std::string();
    std::string out;
    for (const char* p = value; *p; ++p) {
        const unsigned char c = static_cast<unsigned char>(*p);
        out.push_back((std::isalnum(c) || c == '_' || c == '-' || c == '.') ? char(c) : '_');
    }
    return out;
}

inline std::string stage_path(const char* stage, const char* ext) {
    const std::string dir = stage_dir();
    const std::string prefix = stage_prefix();
    return dir + "/" + (prefix.empty() ? std::string() : prefix + "_") + stage + "." + ext;
}

inline bool write_bytes(const char* stage, const char* ext, const void* data,
                        std::size_t bytes, std::string& error) {
    if (stage_dir().empty()) return true;
    const std::string path = stage_path(stage, ext);
    std::FILE* file = std::fopen(path.c_str(), "wb");
    if (!file) {
        error = std::string("raw03c: cannot create stage file for ") + stage;
        return false;
    }
    const bool ok = bytes == 0 || std::fwrite(data, 1, bytes, file) == bytes;
    const bool closed = std::fclose(file) == 0;
    if (!ok || !closed) {
        error = std::string("raw03c: cannot write stage file for ") + stage;
        return false;
    }
    return true;
}

inline bool write_text(const char* stage, const std::string& text, std::string& error) {
    return write_bytes(stage, "json", text.data(), text.size(), error);
}

inline bool append_receipt(const std::string& line, std::string& error) {
    const char* path = std::getenv("RAW03A_RECEIPT");
    if (!path || !*path) return true;
    std::FILE* file = std::fopen(path, "a");
    if (!file) {
        error = "raw03c: cannot open receipt log";
        return false;
    }
    const bool wrote = std::fprintf(file, "%s\n", line.c_str()) > 0;
    const bool closed = std::fclose(file) == 0;
    if (!wrote || !closed) {
        error = "raw03c: cannot append receipt log";
        return false;
    }
    return true;
}

inline bool dump_buffer(spk::gpu::Gpu* gpu, spk::gpu::Buffer* buffer, std::size_t bytes,
                        const char* stage, const char* ext, const std::string& extra,
                        std::string& error) {
    if (stage_dir().empty()) return true;
    if (!gpu || !buffer) {
        error = std::string("raw03c: null buffer for ") + stage;
        return false;
    }
    std::vector<unsigned char> host(bytes);
    if (!gpu->read(buffer, 0, host.data(), bytes, error)) return false;
    if (!write_bytes(stage, ext, host.data(), bytes, error)) return false;
    std::ostringstream meta;
    meta << "{\"stage\":\"" << stage << "\",\"bytes\":" << bytes;
    if (!extra.empty()) meta << "," << extra;
    meta << "}";
    return write_text(stage, meta.str(), error);
}

inline bool dump_image(spk::gpu::Gpu* gpu, const spk::Image& image, const char* stage,
                       const std::string& extra, std::string& error) {
    if (stage_dir().empty()) return true;
    if (!image.valid()) {
        error = std::string("raw03c: invalid image for ") + stage;
        return false;
    }
    std::ostringstream more;
    more << "\"w\":" << image.w << ",\"h\":" << image.h << ",\"c\":" << image.c;
    if (!extra.empty()) more << "," << extra;
    return dump_buffer(gpu, image.buf.get(), image.bytes(), stage, "f32", more.str(), error);
}

}  // namespace raw03c

