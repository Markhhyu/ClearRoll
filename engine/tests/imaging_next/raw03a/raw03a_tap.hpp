// RAW-03A out-of-tree stage tap (CPU part).
//
// Copied by raw03a/instrument.py into a fresh source copy only. Never part of
// the product tree or build. Every writer is a no-op when RAW03A_STAGE_DIR is
// unset, so the instrumented build can be used as its own control.
#pragma once

#include <cctype>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <iomanip>
#include <sstream>
#include <string>
#include <vector>

namespace raw03a {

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
        error = std::string("raw03a: cannot create stage file for ") + stage;
        return false;
    }
    const bool ok = bytes == 0 || std::fwrite(data, 1, bytes, file) == bytes;
    const bool closed = std::fclose(file) == 0;
    if (!ok || !closed) {
        error = std::string("raw03a: cannot write stage file for ") + stage;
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
        error = "raw03a: cannot open receipt log";
        return false;
    }
    const bool wrote = std::fprintf(file, "%s\n", line.c_str()) > 0;
    const bool closed = std::fclose(file) == 0;
    if (!wrote || !closed) {
        error = "raw03a: cannot append receipt log";
        return false;
    }
    return true;
}

struct RawInfo {
    uint32_t w = 0, h = 0;                 // active crop, sensor order
    uint32_t out_w = 0, out_h = 0;         // oriented output size
    uint32_t raw_w = 0, raw_h = 0;         // full sensor readout before crop
    uint32_t left_margin = 0, top_margin = 0, raw_pitch = 0;
    int flip = 0;
    uint8_t cfa[4] = {0, 1, 1, 2};
    float black[4] = {};
    float white[4] = {};
    float inv_span = 1.0f;
    float wb_norm[4] = {};
    float as_shot_wb[4] = {};
    float camera_to_output[9] = {};
    double exposure_restore = 1.0;
    bool headroom = false;
    bool half_size = false;
    uint32_t white_level = 0, black_level = 0;
    uint32_t clipped_words = 0, clipped_bits = 0;
    uint32_t process_warnings = 0;
    std::string decoder_name;
};

inline bool write_raw(const RawInfo& info, const std::uint16_t* bayer, std::string& error) {
    if (stage_dir().empty()) return true;
    if (!bayer || info.w == 0 || info.h == 0) {
        error = "raw03a: empty RAW stage input";
        return false;
    }
    if (!write_bytes("raw_bayer", "u16", bayer,
                     std::size_t(info.w) * info.h * sizeof(std::uint16_t), error)) return false;
    std::ostringstream j;
    j << std::setprecision(17);
    j << "{\"stage\":\"raw\",\"w\":" << info.w << ",\"h\":" << info.h
      << ",\"out_w\":" << info.out_w << ",\"out_h\":" << info.out_h
      << ",\"raw_w\":" << info.raw_w << ",\"raw_h\":" << info.raw_h
      << ",\"left_margin\":" << info.left_margin << ",\"top_margin\":" << info.top_margin
      << ",\"right_margin\":" << (info.raw_w >= info.left_margin + info.w
              ? info.raw_w - info.left_margin - info.w : 0u)
      << ",\"bottom_margin\":" << (info.raw_h >= info.top_margin + info.h
              ? info.raw_h - info.top_margin - info.h : 0u)
      << ",\"raw_pitch\":" << info.raw_pitch
      << ",\"border_pixels\":" << (std::uint64_t(info.raw_w) * info.raw_h >=
              std::uint64_t(info.w) * info.h
              ? std::uint64_t(info.raw_w) * info.raw_h - std::uint64_t(info.w) * info.h : 0ull)
      << ",\"flip\":" << info.flip << ",\"cfa\":[";
    for (int i = 0; i < 4; ++i) j << (i ? "," : "") << unsigned(info.cfa[i]);
    j << "],\"black\":[";
    for (int i = 0; i < 4; ++i) j << (i ? "," : "") << info.black[i];
    j << "],\"white\":[";
    for (int i = 0; i < 4; ++i) j << (i ? "," : "") << info.white[i];
    j << "],\"wb_norm\":[";
    for (int i = 0; i < 4; ++i) j << (i ? "," : "") << info.wb_norm[i];
    j << "],\"as_shot_wb\":[";
    for (int i = 0; i < 4; ++i) j << (i ? "," : "") << info.as_shot_wb[i];
    j << "],\"camera_to_output\":[";
    for (int i = 0; i < 9; ++i) j << (i ? "," : "") << info.camera_to_output[i];
    j << "],\"inv_span\":" << info.inv_span
      << ",\"exposure_restore\":" << info.exposure_restore
      << ",\"headroom\":" << (info.headroom ? "true" : "false")
      << ",\"half_size\":" << (info.half_size ? "true" : "false")
      << ",\"white_level\":" << info.white_level
      << ",\"black_level\":" << info.black_level
      << ",\"clipped_words\":" << info.clipped_words
      << ",\"clipped_bits\":" << info.clipped_bits
      << ",\"process_warnings\":" << info.process_warnings
      << ",\"decoder\":\"" << info.decoder_name << "\"}";
    return write_text("raw", j.str(), error);
}

}  // namespace raw03a
