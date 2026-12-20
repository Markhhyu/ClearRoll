// Synthetic shader diagnostic. Use a flat source deliberately to obtain the
// host's fallback SDF without installing a model. Never an ISNet acceptance test.
#include "gpu/gpu.hpp"
#include "local_adjust.hpp"
#include "pipeline/view_process.hpp"

#include <algorithm>
#include <bit>
#include <cmath>
#include <cstdio>
#include <limits>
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

void packing_limits() {
    Prepared layers(1);
    auto& s = layers.front();
    s.kind = 2;
    s.mask_w = s.mask_h = 1;
    s.mask_data = {.125f};
    s.refinements.resize(128);
    for (auto& stroke : s.refinements) stroke.points.resize(4096, {.5, .5});
    const auto packed = spk::view::pack_local_layers(layers, true);
    require(packed.layers.size() == 128 && packed.layers[5] == 128 &&
            packed.masks.front() == .125f && packed.masks.size() == 1 + 128 * (7 + 4096 * 2),
            "stroke packing limits");
    auto rejected = [&] {
        try {
            spk::view::pack_local_layers(layers, true);
        } catch (const std::runtime_error&) {
            return true;
        }
        return false;
    };
    s.refinements.back().points.push_back({0., 0.});
    require(rejected(), "too many points");
    s.refinements.back().points.pop_back();
    auto& stroke = s.refinements.back();
    stroke.points.back().second = std::numeric_limits<double>::quiet_NaN();
    require(rejected(), "nonfinite point");
    stroke.points.back().second = .5;
    stroke.radius = std::numeric_limits<double>::infinity();
    require(rejected(), "nonfinite radius");
    stroke.radius = .04;
    s.refinements.emplace_back();
    require(rejected(), "too many strokes");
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
            const unsigned expected = layers[i].kind;
            if (expected == 2) {
                const auto count = std::count_if(layers[i].strokes.begin(), layers[i].strokes.end(),
                                                 [](const auto& stroke) { return !stroke.points.empty(); });
                require(p[5] == float(count) && l.invert == layers[i].invert, "subject record");
            }
            require(l.kind == expected && std::bit_cast<unsigned>(p[0]) == expected &&
                    p[14] == layers[i].exposure_ev && p[23] == 1 && p[13] == float(layers[i].feather) &&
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

    struct Delta { float near_peak = 0, far_peak = 0; size_t far_count = 0, outside = 0; };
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
            if (distance > .08 && delta > 0) ++d.outside;
            if (distance > .12 && delta > 0) {
                d.far_peak = std::max(d.far_peak, delta);
                ++d.far_count;
            }
        }
        std::printf("%s near=%.9g far=%.9g far_pixels=%zu\n", name, d.near_peak, d.far_peak, d.far_count);
        return d;
    }
    void run(spk::gpu::Gpu* gpu) {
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
        const auto untouched = render(*gpu, source, {r});
        const auto empty = measure("empty record", untouched, base);
        const auto isolated = measure("refined vs empty record", painted, untouched);
        require(isolated.near_peak > .01f && !isolated.far_count, "bake isolation");
        auto inverse = s;
        inverse.invert = true;
        auto eraser = inverse;
        eraser.strokes = o.strokes;
        eraser.strokes.front().erase = true;
        const auto inverse_base = render(*gpu, source, {inverse});
        const auto inverse_erased = render(*gpu, source, {eraser});
        const auto erased = measure("inverse erase", inverse_erased, inverse_base);
        require(erased.near_peak > .01f, "ineffective erase");
        require(untouched == base && !empty.far_count, "empty record changed the subject");
        require(!refined.far_count && !erased.far_count && !refined.outside && !erased.outside,
                "stroke changed pixels outside its support");

        const auto core = 3 * (size_t(.29 * h) * w + size_t(.24 * w));
        // The segment midpoint can lie in the feathered SDF transition.
        // Check the signed peak over the whole support, not just that point.
        float add_peak = 0, erase_peak = 0;
        for (size_t i = 0; i < base.size(); i += 3) {
            add_peak = std::max(add_peak, base[i] - painted[i]);
            erase_peak = std::max(erase_peak, inverse_erased[i] - inverse_base[i]);
        }
        require(add_peak > .05f && erase_peak > .05f, "visible-space stroke sign");
        const auto& add = o.strokes.front();
        const auto& erase = eraser.strokes.front();
        r.strokes = {add, erase};
        const auto removed = render(*gpu, source, {r});
        r.strokes = {erase, add};
        const auto restored = render(*gpu, source, {r});
        require(removed[core] - restored[core] > .05f && restored[core] == painted[core],
                "stroke order");
        require(!measure("ordered erase", removed, base).outside &&
                !measure("ordered add", restored, base).outside, "ordered locality");

        // A transparent brush union the subject must equal the subject alone.
        // This exercises a nonzero SDF offset and the component invert flag.
        auto combined = o;
        combined.exposure_ev = -1;
        combined.strokes = {erase};
        auto& component = combined.components.emplace_back();
        component.op = 1;
        component.kind = 2;
        component.invert = true;
        component.feather = inverse.feather;
        component.strokes = {erase};
        require(render(*gpu, source, {combined}) == inverse_erased, "component erase");
        component.strokes.front().points.clear();
        require(render(*gpu, source, {combined}) == inverse_base, "component empty");

        r.feather = 1;
        s.feather = 1;
        r.strokes = {add};
        const auto wide = measure("wide feather", render(*gpu, source, {r}), render(*gpu, source, {s}));
        require(wide.near_peak > .01f && !wide.outside, "wide feather locality");
    }
};
} // namespace

int main(int argc, char** argv) try {
    require(argc == 2, "pass the directory of compiled Vulkan shaders");
    std::string error;
    std::unique_ptr<spk::gpu::Gpu> gpu(spk::gpu::Gpu::create_vulkan(argv[1], error));
    require(bool(gpu), error);
    std::printf("Vulkan %s %s\n", gpu->vulkan_api_version(), gpu->device_name().c_str());
    packing_limits();
    Fixture{768, 512}.run(gpu.get());
    Fixture{683, 1025}.run(gpu.get());
    Fixture{1080, 720}.run(gpu.get());
    Fixture{1536, 1024}.run(gpu.get());
    std::puts("PV2 subject locality: 4 sizes passed");
    return 0;
} catch (const std::exception& e) {
    std::fprintf(stderr, "probe: %s\n", e.what());
    return 1;
}
