// Synthetic shader diagnostic. Use a flat source deliberately to obtain the
// host's fallback SDF without installing a model. Never an ISNet acceptance test.
#include "gpu/gpu.hpp"
#include "local_adjust.hpp"
#include "pipeline/view_process.hpp"

#include <algorithm>
#include <bit>
#include <cmath>
#include <cstdio>
#include <memory>
#include <stdexcept>

namespace {
using spkhost::LocalLayer;
using spk::gpu::Arg;
using Image = std::vector<float>;
using Prepared = std::vector<spk::view::LocalLayer>;
constexpr auto pv2 = spk::view::ProcessVersion::Linear;
void require(bool ok, const std::string& what) {
    if (!ok) throw std::runtime_error(what);
}

struct Fixture {
    uint32_t w, h;

    Image render(spk::gpu::Gpu& gpu, const spkhost::SubjectSource& source,
                 const std::vector<LocalLayer>& layers) {
        Prepared out;
        require(spkhost::prepare_gpu_local_layers(layers, w, h, "flat", &source, out, nullptr, pv2)
                && !out.empty() && out.size() == layers.size(), "prepare");
        const auto packed = spk::view::pack_local_layers(out, true);
        require(packed.layers.size() == 128 * out.size(), "PV2 stride");
        for (size_t i = 0; i < layers.size(); ++i) {
            const auto& l = out[i];
            const auto* p = packed.layers.data() + i * 128;
            const unsigned expected = layers[i].strokes.empty() ? 2 : 3;
            require(l.kind == expected && std::bit_cast<unsigned>(p[0]) == expected &&
                    p[14] == layers[i].exposure_ev && p[23] == 1 && p[13] == 0.35f &&
                    l.mask_w && l.mask_h && l.mask_data.size() == size_t(l.mask_w) * l.mask_h &&
                    std::bit_cast<unsigned>(p[3]) == l.mask_w && std::bit_cast<unsigned>(p[4]) == l.mask_h,
                    "effective layer");
        }
        std::string error;
        Image pixels(w * h * 3, 0.18f);
        auto upload = [&](const Image& data) {
            auto result = gpu.upload(data.data(), data.size() * sizeof(float), error);
            require(bool(result), error);
            return result;
        };
        const auto image = upload(pixels), grades = upload(packed.layers);
        const auto masks = upload(packed.masks), grid = upload({0.f});
        const uint32_t meta[] = {w, h, uint32_t(out.size()), 0, 0};
        require(gpu.dispatch("spk_view_local_linear",
                             {Arg::buf(image), Arg::inline_bytes(meta, 5), Arg::buf(grades),
                              Arg::buf(masks), Arg::buf(grid)}, w * h, error) &&
                gpu.node_barrier(error) && gpu.read(image.get(), 0, pixels.data(),
                                                    pixels.size() * sizeof(float), error), error);
        for (float x : pixels) require(std::isfinite(x), "non-finite readback");
        return pixels;
    }

    struct Delta { float near_peak = 0, far_peak = 0; size_t far_count = 0; };
    Delta measure(const char* name, const Image& a, const Image& b) {
        Delta d;
        for (size_t i = 0; i < a.size(); i += 3) {
            const double x = ((i / 3) % w + .5) / w - .22;
            const double y = ((i / 3) / w + .5) / h - .28;
            const double aspect = double(h) / w, dy = .02 * aspect;
            const double t = std::clamp((.04*x + dy*y*aspect) / (.04*.04 + dy*dy), 0., 1.);
            const auto distance = std::hypot(x - .04*t, y*aspect - dy*t);
            const float delta = std::max({std::abs(a[i]-b[i]), std::abs(a[i+1]-b[i+1]),
                                          std::abs(a[i+2]-b[i+2])});
            if (distance <= .08) d.near_peak = std::max(d.near_peak, delta);
            if (distance > .12 && delta > 0) {
                d.far_peak = std::max(d.far_peak, delta);
                ++d.far_count;
            }
        }
        std::printf("%s near=%.9g far=%.9g far_pixels=%zu\n", name, d.near_peak, d.far_peak, d.far_count);
        return d;
    }
    bool run(spk::gpu::Gpu* gpu) {
        std::printf("%ux%u\n", w, h);
        Prepared out;
        LocalLayer s;
        s.kind = 2;
        s.exposure_ev = -1;
        require(spkhost::prepare_gpu_local_layers({}, w, h, "", nullptr, out, nullptr, pv2)
                && out.empty(), "empty success control");
        require(!spkhost::prepare_gpu_local_layers({s}, w, h, "", nullptr, out, nullptr, pv2),
                "missing subject source");
        auto disabled = s;
        disabled.enabled = false;
        require(spkhost::prepare_gpu_local_layers({disabled}, w, h, "", nullptr, out, nullptr, pv2)
                && out.empty(), "disabled success control");
        const Image flat(192 * 128 * 3, .5f);
        const spkhost::SubjectSource source{flat.data(), 192, 128};
        LocalLayer o;
        o.kind = 3;
        o.exposure_ev = 1.5;
        o.strokes.push_back({{{.22,.28},{.26,.30}}, .08, .35, false});
        const auto base = render(*gpu, source, {s});
        const auto [lo, hi] = std::minmax_element(base.begin(), base.end());
        require(*hi - *lo > .01f && *lo < .17f, "empty subject or neutral grade");
        const auto pair = measure("paired", render(*gpu, source, {s,o}), base);
        require(pair.near_peak > .01f && !pair.far_count, "paired control");
        const auto repeat = render(*gpu, source, {s});
        require(repeat == base, "repeat drift");
        auto r = s;
        r.strokes = o.strokes;
        const auto painted = render(*gpu, source, {r});
        const auto refined = measure("refined", painted, base);
        require(refined.near_peak > .01f, "ineffective refinement");
        r.strokes.front().points.clear();
        const auto baked = render(*gpu, source, {r});
        const auto empty = measure("empty record", baked, base);
        const auto isolated = measure("refined vs empty record", painted, baked);
        require(isolated.near_peak > .01f && !isolated.far_count, "bake isolation");
        auto inverse = s;
        inverse.invert = true;
        auto eraser = inverse;
        eraser.strokes = o.strokes;
        eraser.strokes.front().erase = true;
        const auto erased = measure("inverse erase", render(*gpu, source, {eraser}),
                                    render(*gpu, source, {inverse}));
        require(erased.near_peak > .01f, "ineffective erase");
        require(empty.near_peak < .001f, "empty stroke drew a mark");
        // Exit 2 preserves a locality failure. The CI replay expects this specific
        // counterexample on the baseline and must never accept a broken control.
        if (refined.far_count && empty.far_count && erased.far_count) return true;
        require(!refined.far_count && !empty.far_count && !erased.far_count, "inconsistent diagnostic");
        return false;
    }
};
} // namespace

int main(int argc, char** argv) try {
    require(argc == 2, "pass the directory of compiled Vulkan shaders");
    std::string error;
    std::unique_ptr<spk::gpu::Gpu> gpu(spk::gpu::Gpu::create_vulkan(argv[1], error));
    require(bool(gpu), error);
    std::printf("Vulkan %s %s\n", gpu->vulkan_api_version(), gpu->device_name().c_str());
    const bool small = Fixture{1080, 720}.run(gpu.get());
    const bool large = Fixture{1536, 1024}.run(gpu.get());
    require(small == large, "inconsistent across sizes");
    return large ? 2 : 0;
} catch (const std::exception& e) {
    std::fprintf(stderr, "probe: %s\n", e.what());
    return 1;
}
