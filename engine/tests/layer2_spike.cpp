#include "gpu/gpu.hpp"

#include <cmath>
#include <cstdint>
#include <cstdio>
#include <memory>
#include <string>
#include <vector>

namespace {

// Identical to the storage layout in layer2.slang. The binary request is
// this header, count RGBA32F pixels, then count FP32 mask weights.
struct Params {
    uint32_t count;
    float global_ev;
    float local_ev;
    float padding;
};
static_assert(sizeof(Params) == 16);

int fail(const char* error) {
    std::fprintf(stderr, "Layer 2 shader probe: %s\n", error);
    return 1;
}

}  // namespace

int run_layer2_spike(const std::string& shaders) {
    Params params{};
    if (std::fread(&params, sizeof(params), 1, stdin) != 1 ||
        params.count == 0 || params.count > 4096 ||
        !std::isfinite(params.global_ev) || !std::isfinite(params.local_ev))
        return fail("invalid fixture header");

    std::vector<float> pixels(4 * params.count);
    std::vector<float> masks(params.count);
    if (std::fread(pixels.data(), sizeof(float), pixels.size(), stdin) != pixels.size() ||
        std::fread(masks.data(), sizeof(float), masks.size(), stdin) != masks.size())
        return fail("truncated fixture");

    std::string error;
    using spk::gpu::Arg;
    using spk::gpu::Gpu;
    std::unique_ptr<Gpu> gpu(Gpu::create_vulkan(shaders, error));
    if (!gpu) return fail(error.c_str());
    if (std::string(gpu->vulkan_api_version()) != "1.2") return fail("Vulkan 1.2 required");
    const size_t pixel_bytes = pixels.size() * sizeof(float);
    const auto source = gpu->upload(pixels.data(), pixel_bytes, error);
    if (!source) return fail(error.c_str());
    const auto settings = gpu->upload(&params, sizeof(params), error);
    if (!settings) return fail(error.c_str());
    const auto mask = gpu->upload(masks.data(), masks.size() * sizeof(float), error);
    if (!mask) return fail(error.c_str());
    const auto result = gpu->alloc(pixel_bytes, error);
    if (!result ||
        !gpu->dispatch("spk_layer2_spike", {Arg::buf(source), Arg::buf(settings), Arg::buf(mask), Arg::buf(result)},
                       params.count, error) ||
        !gpu->read(result.get(), 0, pixels.data(), pixel_bytes, error))
        return fail(error.c_str());

    std::fprintf(stderr, "Vulkan %s on %s\n", gpu->vulkan_api_version(), gpu->device_name().c_str());
    if (std::fwrite(pixels.data(), sizeof(float), pixels.size(), stdout) != pixels.size() ||
        std::fflush(stdout) != 0)
        return fail("could not write output");
    return 0;
}
