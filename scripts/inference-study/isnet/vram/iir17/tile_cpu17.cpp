// DIR-17 independent CPU tiled state-continuation prototype.
//
// Reuses iir15_ref.cpp's binary32 double-float arithmetic, wire-header
// parsing and raw-float I/O by including the relative source file with its
// main renamed.  It deliberately does not call the included full-frame
// reference routines; this translation unit implements the horizontal-first,
// vertical-second tiled passes with explicit cross-tile forward/backward
// state carries.
//
// Build (coordinator gate): C++20, little-endian host,
//   -O2 -ffp-contract=off -fno-fast-math

#if defined(__GNUC__) || defined(__clang__)
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wunused-function"
#endif
#define main iir15_ref_embedded_main
#include "../iir15/iir15_ref.cpp"
#undef main
#if defined(__GNUC__) || defined(__clang__)
#pragma GCC diagnostic pop
#endif

#include <algorithm>
#include <cerrno>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

constexpr uint32_t kCpu17TileX = 128u;
constexpr uint32_t kCpu17TileCount = 7u;
constexpr uint32_t kCpu17Tiers[kCpu17TileCount][2] = {
    {1024u, 1024u},
    {1023u, 1024u},
    {1025u, 1024u},
    {1031u, 1024u},
    {1024u, 1023u},
    {1024u, 1025u},
    {1024u, 1031u},
};

enum class Cpu17Mode {
    Exact,
    ResetX,
    ResetY,
};

void cpu17_usage() {
    std::cerr
        << "usage: tile_cpu17.exe INPUT.bin OUTPUT.bin 128|167 "
           "exact|reset-x|reset-y\n";
}

bool cpu17_is_seven_tier(uint32_t width, uint32_t height) {
    for (uint32_t i = 0; i < kCpu17TileCount; ++i) {
        if (kCpu17Tiers[i][0] == width && kCpu17Tiers[i][1] == height) {
            return true;
        }
    }
    return false;
}

void cpu17_validate_meta(const WireMeta& meta, uint32_t tile_y) {
    validate_dims(meta);
    if (meta.flags != 15u) {
        throw std::runtime_error("flags must be exactly 15");
    }
    if (meta.strip_rows != tile_y) {
        throw std::runtime_error(
            "header strip_rows must equal the requested tile_y");
    }
    if (!cpu17_is_seven_tier(meta.width, meta.height)) {
        throw std::runtime_error(
            "dimensions are not one of the single-axis seven tiers");
    }
    for (int c = 0; c < 3; ++c) {
        if (!std::isfinite(meta.weights[c])) {
            throw std::runtime_error("non-finite header weight");
        }
        for (int k = 0; k < 4; ++k) {
            if (!std::isfinite(meta.coeffs[c][k].hi)
                    || !std::isfinite(meta.coeffs[c][k].lo)) {
                throw std::runtime_error(
                    "non-finite header coefficient word");
            }
        }
    }
}

static inline DF cpu17_step(const WireMeta& meta, int c, float value,
                            const DF& w1, const DF& w2, const DF& w3,
                            bool fused) {
    const DF B = meta.coeffs[c][0];
    const DF B1 = meta.coeffs[c][1];
    const DF B2 = meta.coeffs[c][2];
    const DF B3 = meta.coeffs[c][3];
    DF v = df_mul_f(B, value, fused);
    v = df_add(v, df_mul(B1, w1, fused));
    v = df_add(v, df_mul(B2, w2, fused));
    v = df_add(v, df_mul(B3, w3, fused));
    return v;
}

void cpu17_horizontal(const WireMeta& meta,
                      const std::vector<float>& frame,
                      bool fused, bool reset_x,
                      std::vector<float>& out) {
    const uint32_t width = meta.width;
    const uint32_t height = meta.height;
    const bool active[3] = {
        (meta.flags & (1u << 1)) != 0u,
        (meta.flags & (1u << 2)) != 0u,
        (meta.flags & (1u << 3)) != 0u};
    const size_t row_step = static_cast<size_t>(width) * 3u;
    out.assign(frame.size(), 0.0f);
    std::vector<float> fwd(row_step);
    const uint32_t x_tiles = (width + kCpu17TileX - 1u) / kCpu17TileX;
    for (uint32_t y = 0; y < height; ++y) {
        const size_t row_base = static_cast<size_t>(y) * row_step;
        for (int c = 0; c < 3; ++c) {
            if (!active[c]) {
                for (uint32_t x = 0; x < width; ++x) {
                    const size_t idx =
                        row_base + static_cast<size_t>(x) * 3u + c;
                    out[idx] = frame[idx];
                }
                continue;
            }
            // Horizontal forward pass, x-tiled with carry across tiles.
            DF w1{frame[row_base + c], 0.0f};
            DF w2 = w1;
            DF w3 = w1;
            for (uint32_t ti = 0; ti < x_tiles; ++ti) {
                const uint32_t x0 = ti * kCpu17TileX;
                const uint32_t x1 = std::min(width, x0 + kCpu17TileX);
                if (reset_x && x0 > 0u) {
                    const size_t first =
                        row_base + static_cast<size_t>(x0) * 3u + c;
                    const DF init{frame[first], 0.0f};
                    w1 = w2 = w3 = init;
                }
                for (uint32_t x = x0; x < x1; ++x) {
                    const size_t idx =
                        row_base + static_cast<size_t>(x) * 3u + c;
                    const DF v = cpu17_step(
                        meta, c, frame[idx], w1, w2, w3, fused);
                    fwd[static_cast<size_t>(x) * 3u + c] = v.hi;
                    w3 = w2;
                    w2 = w1;
                    w1 = v;
                }
            }
            // Horizontal backward pass, x-tiled right-to-left with carry.
            DF y1{};
            DF y2{};
            DF y3{};
            bool have = false;
            for (int64_t ti = static_cast<int64_t>(x_tiles) - 1;
                 ti >= 0; --ti) {
                const uint32_t x0 =
                    static_cast<uint32_t>(ti) * kCpu17TileX;
                const uint32_t x1 = std::min(width, x0 + kCpu17TileX);
                if (!have || reset_x) {
                    const size_t last =
                        static_cast<size_t>(x1 - 1u) * 3u + c;
                    const DF init{fwd[last], 0.0f};
                    y1 = y2 = y3 = init;
                    have = true;
                }
                for (int64_t xs = static_cast<int64_t>(x1) - 1;
                     xs >= static_cast<int64_t>(x0); --xs) {
                    const size_t x = static_cast<size_t>(xs);
                    const size_t idx = row_base + x * 3u + c;
                    const DF v = cpu17_step(
                        meta, c, fwd[x * 3u + c], y1, y2, y3, fused);
                    out[idx] = v.hi;
                    y3 = y2;
                    y2 = y1;
                    y1 = v;
                }
            }
        }
    }
}

void cpu17_vertical(const WireMeta& meta,
                    std::vector<float>& plane,
                    const std::vector<float>& old_acc,
                    bool fused, bool reset_y, uint32_t tile_y,
                    std::vector<float>& out) {
    const uint32_t width = meta.width;
    const uint32_t height = meta.height;
    const bool active[3] = {
        (meta.flags & (1u << 1)) != 0u,
        (meta.flags & (1u << 2)) != 0u,
        (meta.flags & (1u << 3)) != 0u};
    const size_t stride = static_cast<size_t>(width) * 3u;
    const size_t lines = stride;
    const uint32_t y_tiles = (height + tile_y - 1u) / tile_y;
    std::vector<DF> s1(lines);
    std::vector<DF> s2(lines);
    std::vector<DF> s3(lines);

    // Vertical forward pass in explicit y bands of tile_y.  Each band rolls
    // rows through s1/s2/s3; only the first band initializes in exact mode,
    // and reset_y reinitializes at every band start.  Each horizontal plane
    // row is overwritten in-place by the vertical forward output row.
    {
        std::vector<float> vrow(stride);
        for (uint32_t yt = 0; yt < y_tiles; ++yt) {
            const uint32_t y0 = yt * tile_y;
            const uint32_t y1 = std::min(height, y0 + tile_y);
            const bool band_restart = (yt == 0u) || reset_y;
            for (uint32_t y = y0; y < y1; ++y) {
                const size_t row_base = static_cast<size_t>(y) * stride;
                if (band_restart && y == y0) {
                    for (size_t line = 0; line < lines; ++line) {
                        const int c = static_cast<int>(line % 3u);
                        if (!active[c]) {
                            vrow[line] = plane[row_base + line];
                            continue;
                        }
                        const DF init{plane[row_base + line], 0.0f};
                        const DF v = cpu17_step(
                            meta, c, plane[row_base + line],
                            init, init, init, fused);
                        vrow[line] = v.hi;
                        s1[line] = v;
                        s2[line] = init;
                        s3[line] = init;
                    }
                } else {
                    for (size_t line = 0; line < lines; ++line) {
                        const int c = static_cast<int>(line % 3u);
                        if (!active[c]) {
                            vrow[line] = plane[row_base + line];
                            continue;
                        }
                        const DF v = cpu17_step(
                            meta, c, plane[row_base + line],
                            s1[line], s2[line], s3[line], fused);
                        vrow[line] = v.hi;
                        s3[line] = s2[line];
                        s2[line] = s1[line];
                        s1[line] = v;
                    }
                }
                for (size_t line = 0; line < lines; ++line) {
                    plane[row_base + line] = vrow[line];
                }
            }
        }
        for (float value : plane) {
            if (!std::isfinite(value)) {
                throw std::runtime_error("non-finite vertical plane");
            }
        }
    }

    // Vertical backward pass, y-tiled bottom-to-top with carry.
    out.assign(plane.size(), 0.0f);
    bool have = false;
    for (int64_t ti = static_cast<int64_t>(y_tiles) - 1;
         ti >= 0; --ti) {
        const uint32_t y0 = static_cast<uint32_t>(ti) * tile_y;
        const uint32_t y1 = std::min(height, y0 + tile_y);
        if (!have || reset_y) {
            const size_t bottom_base =
                static_cast<size_t>(y1 - 1u) * stride;
            for (size_t line = 0; line < lines; ++line) {
                const int c = static_cast<int>(line % 3u);
                if (!active[c]) continue;
                const DF init{plane[bottom_base + line], 0.0f};
                s1[line] = init;
                s2[line] = init;
                s3[line] = init;
            }
            have = true;
        }
        for (int64_t ys = static_cast<int64_t>(y1) - 1;
             ys >= static_cast<int64_t>(y0); --ys) {
            const size_t y = static_cast<size_t>(ys);
            const size_t row_base = y * stride;
            for (size_t line = 0; line < lines; ++line) {
                const int c = static_cast<int>(line % 3u);
                const size_t idx = row_base + line;
                if (!active[c]) {
                    out[idx] = mix_accumulate(
                        old_acc[idx], meta.weights[c], plane[idx]);
                    continue;
                }
                const DF v = cpu17_step(
                    meta, c, plane[idx], s1[line], s2[line], s3[line],
                    fused);
                out[idx] = mix_accumulate(
                    old_acc[idx], meta.weights[c], v.hi);
                s3[line] = s2[line];
                s2[line] = s1[line];
                s1[line] = v;
            }
        }
    }
}

uint64_t cpu17_model_working_bytes(uint32_t width, uint32_t height) {
    const uint64_t words = 3ULL * width * height;
    const uint64_t plane_bytes = words * 4ULL;
    const uint64_t row_bytes = 3ULL * width * 4ULL;
    const uint64_t state_bytes = 3ULL * width * 3ULL * 8ULL;
    return plane_bytes + row_bytes + state_bytes;
}

uint64_t cpu17_model_external_bytes(uint32_t width, uint32_t height) {
    const uint64_t words = 3ULL * width * height;
    return 3ULL * words * 4ULL;
}

void cpu17_write_new_raw_floats(const std::string& path,
                                const std::vector<float>& values) {
    // C11 exclusive create: never truncate an existing file, including the
    // input path or an old output path reached through an equivalent path.
    std::FILE* file = std::fopen(path.c_str(), "wbx");
    if (file == nullptr) {
        const int err = errno;
        throw std::runtime_error(
            "cannot exclusively create output '" + path + "': "
            + std::strerror(err));
    }
    bool ok = true;
    std::string reason;
    if (!values.empty()) {
        const size_t written = std::fwrite(
            values.data(), sizeof(float), values.size(), file);
        if (written != values.size()) {
            ok = false;
            reason = "short output write";
        }
    }
    if (ok && std::fflush(file) != 0) {
        ok = false;
        reason = "output flush failed";
    }
    if (std::fclose(file) != 0) {
        ok = false;
        if (reason.empty()) reason = "output close failed";
    }
    if (!ok) {
        std::remove(path.c_str());
        throw std::runtime_error(reason + ": " + path);
    }
}

int cpu17_run(const std::string& input_path,
              const std::string& output_path,
              uint32_t tile_y, Cpu17Mode mode) {
    std::vector<uint8_t> header = read_header_file(input_path);
    WireMeta meta = parse_wire_header(header.data());
    cpu17_validate_meta(meta, tile_y);
    const uint64_t pixels =
        static_cast<uint64_t>(meta.width) * meta.height;
    const size_t words = static_cast<size_t>(pixels) * 3ULL;
    const uint64_t expected_size =
        kWireHeaderBytes + 2ULL * static_cast<uint64_t>(words) * 4ULL;
    const uint64_t actual_size =
        static_cast<uint64_t>(std::filesystem::file_size(input_path));
    if (actual_size != expected_size) {
        throw std::runtime_error("input file size mismatch");
    }
    std::ifstream in(input_path, std::ios::binary);
    if (!in) throw std::runtime_error("cannot open input: " + input_path);
    in.seekg(static_cast<std::streamoff>(kWireHeaderBytes),
             std::ios::beg);
    std::vector<float> frame(words);
    std::vector<float> old_acc(words);
    in.read(reinterpret_cast<char*>(frame.data()),
            static_cast<std::streamsize>(words * sizeof(float)));
    if (static_cast<size_t>(in.gcount()) != words * sizeof(float)) {
        throw std::runtime_error("short input frame");
    }
    in.read(reinterpret_cast<char*>(old_acc.data()),
            static_cast<std::streamsize>(words * sizeof(float)));
    if (static_cast<size_t>(in.gcount()) != words * sizeof(float)) {
        throw std::runtime_error("short input old_acc");
    }
    for (float value : frame) {
        if (!std::isfinite(value)) {
            throw std::runtime_error("non-finite input frame");
        }
    }
    for (float value : old_acc) {
        if (!std::isfinite(value)) {
            throw std::runtime_error("non-finite input old_acc");
        }
    }
    const bool fused = (meta.flags & 1u) != 0u;
    const bool reset_x = mode == Cpu17Mode::ResetX;
    const bool reset_y = mode == Cpu17Mode::ResetY;
    std::vector<float> plane;
    cpu17_horizontal(meta, frame, fused, reset_x, plane);
    if (plane.size() != words) {
        throw std::runtime_error("internal horizontal plane word count mismatch");
    }
    for (float value : plane) {
        if (!std::isfinite(value)) {
            throw std::runtime_error("non-finite horizontal plane");
        }
    }
    std::vector<float> out;
    cpu17_vertical(meta, plane, old_acc, fused, reset_y, tile_y, out);
    if (out.size() != words) {
        throw std::runtime_error("internal output word count mismatch");
    }
    for (float value : out) {
        if (!std::isfinite(value)) {
            throw std::runtime_error("non-finite final output");
        }
    }
    cpu17_write_new_raw_floats(output_path, out);
    const uint64_t working = cpu17_model_working_bytes(
        meta.width, meta.height);
    const uint64_t external = cpu17_model_external_bytes(
        meta.width, meta.height);
    const char* mode_text = mode == Cpu17Mode::Exact ? "exact"
                            : mode == Cpu17Mode::ResetX ? "reset-x"
                            : "reset-y";
    std::cout << "{\"result\": \"ok\", \"tool\": \"tile_cpu17\", "
              << "\"mode\": \"" << mode_text << "\", "
              << "\"width\": " << meta.width << ", "
              << "\"height\": " << meta.height << ", "
              << "\"tile_x\": " << kCpu17TileX << ", "
              << "\"tile_y\": " << tile_y << ", "
              << "\"words\": " << words << ", "
              << "\"working_set_model_bytes\": " << working << ", "
              << "\"external_array_model_bytes\": " << external << ", "
              << "\"total_model_bytes\": " << (working + external) << ", "
              << "\"model_only\": true, \"measured_vram\": false, "
              << "\"large_image_authorized\": false}\n";
    return 0;
}

}  // namespace

int main(int argc, char** argv) {
    try {
        if (argc != 5) {
            cpu17_usage();
            return 2;
        }
        const std::string input_path = argv[1];
        const std::string output_path = argv[2];
        const std::string tile_arg = argv[3];
        const std::string mode_arg = argv[4];
        if (input_path.empty() || output_path.empty()) {
            throw std::runtime_error("empty input or output path");
        }
        uint32_t tile_y = 0u;
        if (tile_arg == "128") {
            tile_y = 128u;
        } else if (tile_arg == "167") {
            tile_y = 167u;
        } else {
            cpu17_usage();
            return 2;
        }
        Cpu17Mode mode = Cpu17Mode::Exact;
        if (mode_arg == "exact") {
            mode = Cpu17Mode::Exact;
        } else if (mode_arg == "reset-x") {
            mode = Cpu17Mode::ResetX;
        } else if (mode_arg == "reset-y") {
            mode = Cpu17Mode::ResetY;
        } else {
            cpu17_usage();
            return 2;
        }
        return cpu17_run(input_path, output_path, tile_y, mode);
    } catch (const std::exception& exc) {
        std::cerr << "tile_cpu17: error: " << exc.what() << "\n";
        return 1;
    }
}
