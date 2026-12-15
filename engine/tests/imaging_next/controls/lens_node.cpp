// B2 diagnostic only. Access to the private lens node is local to this test
// translation unit. Link the unmodified engine and use its own Vulkan kernels.
#include "gpu/gpu.hpp"
#include "pipeline/pipeline.hpp"

#include <algorithm>
#include <array>
#include <bit>
#include <cmath>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <vector>

namespace {
using namespace spk;
using gpu::Gpu;
using Pixels = std::vector<float>;
constexpr int w = 768, h = 512, spot_x = int(w * 0.88), spot_y = h / 2;
constexpr double film_mm = 12.0;
std::string error;

void require(bool ok, const std::string& message) {
    if (!ok) throw std::runtime_error(message);
}

// Same 3x3 point and 49x49 local, pedestal-subtracted centroid as
// lens_aberrations_engine_checks.py, before the film/print colour coupling.
double red_center(const Pixels& image) {
    constexpr int radius = 24, side = 2 * radius + 1;
    std::array<float, side * side> window;
    size_t i = 0;
    for (int y = spot_y - radius; y <= spot_y + radius; ++y)
        for (int x = spot_x - radius; x <= spot_x + radius; ++x)
            window[i++] = image[3 * (y * w + x)];
    auto sorted = window;
    auto middle = sorted.begin() + sorted.size() / 2;
    std::nth_element(sorted.begin(), middle, sorted.end());
    double weight = 0.0, moment = 0.0;
    for (size_t j = 0; j < window.size(); ++j) {
        const double value = std::max(0.0, double(window[j]) - *middle);
        weight += value;
        moment += (spot_x - radius + int(j % side)) * value;
    }
    require(weight > 0.0, "empty red channel in spot window");
    return moment / weight;
}

Pixels measure(Gpu& gpu, Pipeline& pipe, const Pixels& input) {
    Image src, dst;
    src.w = w;
    src.h = h;
    src.buf = gpu.upload(input.data(), src.bytes(), error);
    require(bool(src.buf), error);
    require(pipe.node_lens_aberrations(src, 1000.0 * film_mm / w, dst, error), error);
    require(dst.valid() && dst.w == w && dst.h == h && dst.c == 3, "wrong lens output shape");
    Pixels result(dst.elements());
    require(gpu.flush(error) && gpu.read(dst.buf.get(), 0, result.data(), dst.bytes(), error), error);
    for (float value : result)
        if (!std::isfinite(value)) throw std::runtime_error("nonfinite lens output");
    return result;
}

std::array<int, 3> differences(const Pixels& a, const Pixels& b) {
    std::array<int, 3> counts{};
    for (size_t i = 0; i < a.size(); ++i)
        counts[i % 3] += std::bit_cast<uint32_t>(a[i]) != std::bit_cast<uint32_t>(b[i]);
    return counts;
}
}  // namespace

int main(int argc, char** argv) try {
    require(argc == 3, "lens_node <resources> <expected Vulkan API, e.g. 1.2>");
    const std::string resources = argv[1];
    std::unique_ptr<Gpu> gpu(Gpu::create_vulkan(resources + "/vulkan", error));
    require(bool(gpu), error);
    const char* api = gpu->vulkan_api_version();
    require(api && std::string(api) == argv[2], "unexpected Vulkan API");
    Blob blob;
    Colour colour;
    SetupCache cache;
    require(blob.open(resources + "/spektrafilm_constants.bin", error) && colour.init(blob, error)
            && cache.set_resources_dir(resources, error), error);
    std::ifstream file(resources + "/neutral_print_filters.json", std::ios::binary);
    require(bool(file), "missing neutral_print_filters.json");
    const std::string text((std::istreambuf_iterator<char>(file)), {});
    Json filters;
    require(Json::parse(text, filters, error), error);

    Pixels spot(w * h * 3, 0.0f);
    for (int y = spot_y - 1; y <= spot_y + 1; ++y)
        for (int x = spot_x - 1; x <= spot_x + 1; ++x)
            for (int c = 0; c < 3; ++c) spot[3 * (y * w + x) + c] = 8.0f;

    auto run = [&](double red) {
        Params p;
        require(init_params(resources, "kodak_portra_400", "kodak_supra_endura", filters, p, error), error);
        p.camera.auto_exposure = false;
        p.camera.film_format_mm = film_mm;
        p.camera.lens_aberrations = LensAberrationParams{};
        p.camera.lens_aberrations.active = true;
        p.camera.lens_aberrations.lateral_ca_r = red;
        require(digest(p, filters, error), error);
        Pipeline pipe(gpu.get(), &colour, &blob, &cache);
        require(pipe.build(p, error), error);
        pipe.set_source_shape(w, h, w, h);
        gpu->begin_frame();
        auto result = measure(*gpu, pipe, spot);
        gpu->end_frame();
        return result;
    };
    const auto base = run(0.0);
    const auto active = run(2.0);
    const bool identity = differences(spot, base) == std::array<int, 3>{};
    const auto changed = differences(base, active);
    const double dx = red_center(active) - red_center(base);
    const bool pass = identity && changed[0] > 0 && changed[1] == 0 && changed[2] == 0 && dx > 0.2;

    Json report = Json::object();
    report.set("api", Json(std::string(api)));
    report.set("gpu", Json(gpu->device_name()));
    report.set("zero_exact", Json(identity));
    report.set("red_changed", Json(double(changed[0])));
    report.set("green_changed", Json(double(changed[1])));
    report.set("blue_changed", Json(double(changed[2])));
    report.set("red_dx_px", Json(dx));
    report.set("pass", Json(pass));
    std::cout << report.dump() << '\n';
    return pass ? 0 : 1;
} catch (const std::exception& ex) {
    std::cerr << "lens node control failed: " << ex.what() << '\n';
    return 2;
}
