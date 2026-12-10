#include "gpu/gpu.hpp"

#include <array>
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

template<typename T>
bool read_items(T* values, size_t count) {
    return count == 0 || std::fread(values, sizeof(T), count, stdin) == count;
}

int fail(const std::string& error) {
    std::fprintf(stderr, "Linear Layer 2 probe: %s\n", error.c_str());
    return 1;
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
    std::array<float, 32> settings{};
    std::array<float, 5 * 256> curves{};
    std::vector<float> layers(size_t(frame.layer_count) * 24);
    std::vector<float> masks(frame.mask_count);
    if (!read_items(pixels.data(), pixels.size()) || !read_items(settings.data(), settings.size()) ||
        !read_items(curves.data(), curves.size()) || !read_items(layers.data(), layers.size()) ||
        !read_items(masks.data(), masks.size())) {
        return fail("truncated frame");
    }
    for (uint32_t i = 0; i < frame.layer_count; ++i) {
        const auto* layer = layers.data() + size_t(i) * 24;
        const uint32_t kind = std::bit_cast<uint32_t>(layer[0]);
        const uint32_t offset = std::bit_cast<uint32_t>(layer[2]);
        const uint32_t width = std::bit_cast<uint32_t>(layer[3]);
        const uint32_t height = std::bit_cast<uint32_t>(layer[4]);
        if (kind > 3 || (kind >= 2 && uint64_t(offset) + uint64_t(width) * height > frame.mask_count))
            return fail("invalid local mask plane");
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
    const auto tone = gpu->upload(curves.data(), sizeof(curves), error);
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
        const uint32_t local_meta[] = {frame.width, frame.height, frame.layer_count};
        if (!gpu->dispatch("spk_view_local_linear", {Arg::buf(output), Arg::inline_bytes(local_meta, 3),
                           Arg::buf(layer_data), Arg::buf(mask_data)}, pixel_count, error) ||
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
