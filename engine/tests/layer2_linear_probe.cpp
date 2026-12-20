#include "gpu/gpu.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <bit>
#include <cstdint>
#include <cstdio>
#include <memory>
#include <string>
#include <vector>

namespace {

struct Frame {
    uint32_t width, height, layer_count, mask_count;
};

// Floats in one Layer 2 settings block. Must match `LAYER2_SETTINGS_FLOATS` in
// desktop/src/shared/adjustments.ts, the fixture layout in
// desktop/scripts/layer2-linear-probe.mjs and the Slang kernel: 0…31 the
// pre-WP-3D settings, 32…55 the WP-3D hue mixer (`32 + band * 3 + {0,1,2}` =
// hue, sat, lum, each divided by 100) 56 balance, 57…60 look LUT, 61…63 reserved.
constexpr size_t kLayer2SettingsFloats = 64;

template<typename T>
bool read_items(T* values, size_t count) {
    return count == 0 || std::fread(values, sizeof(T), count, stdin) == count;
}

int fail(const std::string& error) {
    std::fprintf(stderr, "Linear Layer 2 probe: %s\n", error.c_str());
    return 1;
}

// This standalone test accepts already-packed data. Check the variable-length
// records too, before the shader reads the count or advances to the next one.
bool valid_plane(const float* shape, uint32_t kind, const std::vector<float>& masks) {
    if (kind < 2) return true;
    const uint64_t offset = std::bit_cast<uint32_t>(shape[2]);
    const uint64_t width = std::bit_cast<uint32_t>(shape[3]);
    const uint64_t height = std::bit_cast<uint32_t>(shape[4]);
    uint64_t pos = offset + width * height;
    if (kind > 3 || pos > masks.size()) return false;
    if (kind == 3) return true;
    const auto count = shape[5];
    if (!(count >= 0 && count <= 128 && count == std::floor(count))) return false;
    for (uint32_t i = 0; i < uint32_t(count); ++i) {
        if (pos + 7 > masks.size()) return false;
        const auto points = masks[pos];
        if (!(points >= 1 && points <= 4096 && points == std::floor(points))) return false;
        pos += 7 + 2 * uint32_t(points);
        if (pos > masks.size()) return false;
    }
    return true;
}

}  // namespace

int run_layer2_linear_probe(const std::string& shaders) {
    Frame frame{};
    if (!read_items(&frame, 1) || frame.width == 0 || frame.height == 0 ||
        frame.width > 128 || frame.height > 128 || frame.layer_count > 16 || frame.mask_count > 8192) {
        return fail("invalid frame header");
    }
    const uint32_t pixel_count = frame.width * frame.height;
    std::vector<float> pixels(size_t(pixel_count) * 3);
    // All 64 arrive on stdin so one fixture can drive a single band.
    std::array<float, kLayer2SettingsFloats> settings{};
    std::vector<float> curves(5 * 256);
    std::vector<float> layers(size_t(frame.layer_count) * 128);
    std::vector<float> masks(frame.mask_count);
    if (!read_items(pixels.data(), pixels.size()) || !read_items(settings.data(), settings.size()))
        return fail("truncated grade");
    if (settings[57] > 0) {
        if (settings[58] != 17 && settings[58] != 33 && settings[58] != 65) return fail("invalid LUT edge");
        const size_t n = size_t(settings[58]);
        curves.resize(curves.size() + 6 + 3 * n * n * n);
    }
    if (!read_items(curves.data(), curves.size()) || !read_items(layers.data(), layers.size()) ||
        !read_items(masks.data(), masks.size())) {
        return fail("truncated frame");
    }
    for (uint32_t i = 0; i < frame.layer_count; ++i) {
        const auto* layer = layers.data() + size_t(i) * 128;
        const uint32_t kind = std::bit_cast<uint32_t>(layer[0]);
        if (!valid_plane(layer, kind, masks)) return fail("invalid local mask plane");
        for (uint32_t c = 0; c < 4; ++c) {
            const auto* component = layer + 32 + size_t(c) * 24;
            const uint32_t code = std::bit_cast<uint32_t>(component[0]);
            if ((code >> 8) && !valid_plane(component, code & 0xFFu, masks))
                return fail("invalid local component plane");
        }
    }
    if (masks.empty()) masks.push_back(0.0f); // storage buffer binding

    using spk::gpu::Arg;
    using spk::gpu::Gpu;
    std::string error;
    std::unique_ptr<Gpu> gpu(Gpu::create_vulkan(shaders, error));
    if (!gpu) return fail(error);
    const size_t bytes = pixels.size() * sizeof(float);
    const auto source = gpu->upload(pixels.data(), bytes, error);
    if (!source) return fail(error);
    const auto uniforms = gpu->upload(settings.data(), sizeof(settings), error);
    if (!uniforms) return fail(error);
    const auto tone = gpu->upload(curves.data(), curves.size() * sizeof(float), error);
    if (!tone) return fail(error);
    const auto output = gpu->alloc(bytes, error);
    if (!output) return fail(error);
    const uint32_t grade_meta[] = {pixel_count, frame.width, frame.height};
    if (!gpu->dispatch("spk_view_grade_linear", {Arg::buf(source), Arg::buf(uniforms), Arg::buf(tone),
                       Arg::inline_bytes(grade_meta, 3), Arg::buf(output)}, pixel_count, error) ||
        !gpu->read(output.get(), 0, pixels.data(), bytes, error)) {
        return fail(error);
    }
    if (std::fwrite(pixels.data(), sizeof(float), pixels.size(), stdout) != pixels.size())
        return fail("could not write global grade");

    if (frame.layer_count != 0) {
        const auto layer_data = gpu->upload(layers.data(), layers.size() * sizeof(float), error);
        if (!layer_data) return fail(error);
        const auto mask_data = gpu->upload(masks.data(), masks.size() * sizeof(float), error);
        if (!mask_data) return fail(error);
        // Local clarity needs the blurred luma plane: three dispatches of the
        // shared clarity kernel, same constants as view_process.cpp.
        bool want_clarity = false;
        for (uint32_t i = 0; i < frame.layer_count; ++i)
            if (layers[size_t(i) * 128 + 31] != 0.0f) want_clarity = true;
        uint32_t grid_w = 0, grid_h = 0;
        spk::gpu::BufferRef grid;
        if (want_clarity) {
            const uint32_t long_edge = std::max(frame.width, frame.height);
            const uint32_t grid_long = std::min<uint32_t>(1024u, long_edge);
            const double scale = double(grid_long) / double(long_edge);
            grid_w = std::max<uint32_t>(1u, uint32_t(std::lround(double(frame.width) * scale)));
            grid_h = std::max<uint32_t>(1u, uint32_t(std::lround(double(frame.height) * scale)));
            const float sigma = std::max(0.75f, 0.0015f * float(grid_long));
            const uint32_t radius = uint32_t(std::ceil(3.0 * double(sigma)));
            const size_t plane_bytes = size_t(grid_w) * size_t(grid_h) * sizeof(float);
            auto plane_a = gpu->alloc(plane_bytes, error);
            auto plane_b = gpu->alloc(plane_bytes, error);
            if (!plane_a || !plane_b) return fail(error);
            const uint32_t sigma_bits = std::bit_cast<uint32_t>(sigma);
            const auto run_grid = [&](const spk::gpu::BufferRef& from, const spk::gpu::BufferRef& to,
                                      uint32_t src_w, uint32_t src_h, uint32_t mode) {
                uint32_t gm[] = {src_w, src_h, grid_w, grid_h, mode, radius, sigma_bits, 0u};
                return gpu->dispatch("spk_clarity_grid", {Arg::buf(from), Arg::inline_bytes(gm, 8), Arg::buf(to)},
                                     size_t(grid_w) * grid_h, error) &&
                       gpu->node_barrier(error);
            };
            if (!run_grid(output, plane_a, frame.width, frame.height, 0) ||
                !run_grid(plane_a, plane_b, grid_w, grid_h, 1) ||
                !run_grid(plane_b, plane_a, grid_w, grid_h, 2)) {
                return fail(error);
            }
            grid = plane_a;
        }
        if (!grid) {
            const float empty = 0.0f;
            grid = gpu->upload(&empty, sizeof(empty), error);
            if (!grid) return fail(error);
        }
        const uint32_t local_meta[] = {frame.width, frame.height, frame.layer_count, grid_w, grid_h};
        if (!gpu->dispatch("spk_view_local_linear", {Arg::buf(output), Arg::inline_bytes(local_meta, 5),
                           Arg::buf(layer_data), Arg::buf(mask_data), Arg::buf(grid)}, pixel_count, error) ||
            !gpu->read(output.get(), 0, pixels.data(), bytes, error)) {
            return fail(error);
        }
    }
    std::fprintf(stderr, "Linear Layer 2 on Vulkan %s (%s)\n", gpu->vulkan_api_version(), gpu->device_name().c_str());
    if (std::fwrite(pixels.data(), sizeof(float), pixels.size(), stdout) != pixels.size() ||
        std::fflush(stdout) != 0) {
        return fail("could not write local grade");
    }
    return 0;
}
