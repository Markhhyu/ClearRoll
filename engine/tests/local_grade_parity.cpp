// local_grade_parity.cpp -- the PV2 local grade on Vulkan against its CPU
// reference.
//
// WP-3C added opacity, a luma window, a colour window and local monochrome to
// the single-source linear shader. Those controls change the *mask weight*, so
// a translation slip would quietly grade the wrong pixels; this compares the
// dispatched `spk_view_local_linear` kernel with
// spkhost::apply_local_layers(..., linear = true) on the same float pixels.
//
// The shader works in float and the reference in double, so the tolerance is
// the WP-3C acceptance gate (1e-4) rather than bit equality. Frames keep an
// odd width so the tail of the last workgroup is covered.

#include "gpu/gpu.hpp"
#include "local_adjust.hpp"
#include "pipeline/view.hpp"
#include "pipeline/view_process.hpp"

#include <cstdio>
#include <cmath>
#include <memory>
#include <string>
#include <vector>

namespace {

struct Case {
    const char* name;
    spk::Json adjustments;
};

void require(bool ok, const std::string& message) {
    if (!ok) throw std::runtime_error(message);
}

spk::Json layer(const std::string& kind, double exposure) {
    spk::Json l = spk::Json::object();
    l.set("kind", spk::Json(kind));
    l.set("exposure", spk::Json(exposure));
    // A full-frame linear gradient: x0 is off the left edge, so every pixel's
    // t is 1 and the geometric weight is 1.
    l.set("x0", spk::Json(-1.0));
    l.set("y0", spk::Json(0.0));
    l.set("x1", spk::Json(-1.0));
    l.set("y1", spk::Json(0.0));
    l.set("feather", spk::Json(0.35));
    return l;
}

std::vector<spkhost::LocalLayer> parse(const spk::Json& layer) {
    spk::Json list = spk::Json::array();
    list.push(layer);
    spk::Json adjustments = spk::Json::object();
    adjustments.set("localAdjustments", std::move(list));
    std::vector<spkhost::LocalLayer> out;
    std::string error;
    require(spkhost::parse_local_layers(adjustments, out, error), error);
    require(!out.empty(), "the fixture did not parse into a layer");
    return out;
}

// Same field copy prepare_gpu_local_layers performs, without the subject/brush
// matte machinery: these fixtures only use the analytic masks.
std::vector<spk::view::LocalLayer> to_gpu(const std::vector<spkhost::LocalLayer>& layers) {
    std::vector<spk::view::LocalLayer> out;
    for (const auto& src : layers) {
        spk::view::LocalLayer dst;
        dst.kind = uint32_t(src.kind);
        dst.x0 = float(src.x0); dst.y0 = float(src.y0); dst.x1 = float(src.x1); dst.y1 = float(src.y1);
        dst.cx = float(src.cx); dst.cy = float(src.cy);
        dst.radius = float(src.radius); dst.radius_y = float(src.radius_y);
        dst.angle = float(src.angle);
        dst.feather = float(src.feather);
        dst.invert = src.invert;
        dst.exposure_ev = float(src.exposure_ev);
        dst.contrast = float(src.contrast);
        dst.saturation = float(src.saturation);
        dst.temperature = float(src.temperature);
        dst.tint = float(src.tint);
        dst.highlights = float(src.highlights);
        dst.shadows = float(src.shadows);
        dst.opacity = float(src.opacity);
        dst.grayscale = float(src.grayscale);
        dst.luma_low = float(src.luma_low);
        dst.luma_high = float(src.luma_high);
        dst.luma_feather = float(src.luma_feather);
        dst.color_hue = float(src.color_hue);
        dst.color_tolerance = float(src.color_tolerance);
        dst.color_saturation = float(src.color_saturation);
        dst.clarity = float(src.clarity);
        for (const auto& component : src.components) {
            spk::view::LocalComponent target;
            target.combine = uint32_t(component.op);
            target.kind = uint32_t(component.kind);
            target.invert = component.invert;
            target.x0 = float(component.x0);
            target.y0 = float(component.y0);
            target.x1 = float(component.x1);
            target.y1 = float(component.y1);
            target.cx = float(component.cx);
            target.cy = float(component.cy);
            target.radius = float(component.radius);
            target.radius_y = float(component.radius_y);
            target.angle = float(component.angle);
            target.feather = float(component.feather);
            dst.components.push_back(std::move(target));
        }
        out.push_back(dst);
    }
    return out;
}

// A frame that spans tone and hue: neutral bands, saturated red/green/blue and
// a few values outside [0, 1] so the linear working space is exercised.
std::vector<float> make_pixels(uint32_t w, uint32_t h) {
    std::vector<float> pixels(size_t(w) * h * 3);
    for (uint32_t y = 0; y < h; ++y) {
        for (uint32_t x = 0; x < w; ++x) {
            float* p = &pixels[(size_t(y) * w + x) * 3];
            const double nx = (double(x) + 0.5) / double(w);
            const double ny = (double(y) + 0.5) / double(h);
            const double tone = 0.01 + 0.9 * nx;
            if (ny < 0.25) { p[0] = float(tone); p[1] = float(tone); p[2] = float(tone); }
            else if (ny < 0.5) { p[0] = float(tone); p[1] = float(tone * 0.05); p[2] = float(tone * 0.05); }
            else if (ny < 0.75) { p[0] = float(tone * 0.05); p[1] = float(tone); p[2] = float(tone * 0.1); }
            else { p[0] = float(tone * 0.1); p[1] = float(tone * 0.2); p[2] = float(tone * 1.4 - 0.2); }
        }
    }
    return pixels;
}

}  // namespace

int main(int argc, char** argv) {
    try {
        const std::string shaders = argc > 1 ? argv[1] : "resources/vulkan";
        const uint32_t w = 45, h = 31;
        const auto pixels_in = make_pixels(w, h);

        std::vector<Case> cases;
        {
            spk::Json l = layer("linear", 1.0);
            l.set("opacity", spk::Json(0.5));
            cases.push_back({"opacity", l});
        }
        {
            spk::Json l = layer("linear", 1.5);
            l.set("lumaLow", spk::Json(0.55));
            l.set("lumaHigh", spk::Json(0.8));
            l.set("lumaFeather", spk::Json(0.12));
            cases.push_back({"luma window", l});
        }
        {
            spk::Json l = layer("linear", -1.0);
            l.set("colorHue", spk::Json(120.0));
            l.set("colorTolerance", spk::Json(60.0));
            l.set("colorSaturation", spk::Json(0.3));
            l.set("contrast", spk::Json(40.0));
            cases.push_back({"colour window", l});
        }
        {
            spk::Json l = layer("linear", 0.35);
            l.set("grayscale", spk::Json(100.0));
            l.set("saturation", spk::Json(-40.0));
            cases.push_back({"monochrome", l});
        }
        {
            // Everything at once, plus a radial mask, so the restriction and
            // the geometry share the same weight.
            spk::Json l = layer("radial", 0.8);
            l.set("cx", spk::Json(0.45));
            l.set("cy", spk::Json(0.5));
            l.set("radius", spk::Json(0.4));
            l.set("radiusY", spk::Json(0.3));
            l.set("angle", spk::Json(25.0));
            l.set("opacity", spk::Json(0.75));
            l.set("lumaLow", spk::Json(0.3));
            l.set("lumaHigh", spk::Json(0.95));
            l.set("lumaFeather", spk::Json(0.2));
            l.set("colorHue", spk::Json(20.0));
            l.set("colorTolerance", spk::Json(90.0));
            l.set("colorSaturation", spk::Json(0.1));
            l.set("grayscale", spk::Json(40.0));
            l.set("temperature", spk::Json(15.0));
            cases.push_back({"combined", l});
        }
        {
            // Boolean components: one radial primary, then a union, an
            // intersect and a subtract, so every operator runs on the same
            // mask and the single grade applies to the combined weight.
            spk::Json l = layer("radial", 0.8);
            l.set("cx", spk::Json(0.4));
            l.set("cy", spk::Json(0.5));
            l.set("radius", spk::Json(0.45));
            l.set("radiusY", spk::Json(0.35));
            l.set("feather", spk::Json(0.2));
            spk::Json components = spk::Json::array();
            const struct { const char* op; const char* kind; double cx, cy, radius, feather; } shapes[] = {
                {"union", "radial", 0.75, 0.35, 0.3, 0.25},
                {"intersect", "linear", 0.0, 0.0, 0.0, 0.3},
                {"subtract", "radial", 0.35, 0.7, 0.25, 0.1},
            };
            for (const auto& shape : shapes) {
                spk::Json c = spk::Json::object();
                c.set("kind", spk::Json(std::string(shape.kind)));
                c.set("op", spk::Json(std::string(shape.op)));
                c.set("cx", spk::Json(shape.cx));
                c.set("cy", spk::Json(shape.cy));
                c.set("radius", spk::Json(shape.radius));
                c.set("feather", spk::Json(shape.feather));
                // The linear component's half-frame split: everything to the
                // right of x = 0.2 is inside it.
                c.set("x0", spk::Json(0.2));
                c.set("y0", spk::Json(0.5));
                c.set("x1", spk::Json(0.2));
                c.set("y1", spk::Json(0.5));
                components.push(std::move(c));
            }
            l.set("components", std::move(components));
            cases.push_back({"components", l});
        }
        {
            // Local clarity needs the blurred luma plane the renderer builds
            // next to the layer buffer; the fixture exercises both signs.
            spk::Json l = layer("linear", 0.0);
            l.set("clarity", spk::Json(70.0));
            cases.push_back({"clarity +", l});
            spk::Json negative = layer("radial", 0.0);
            negative.set("cx", spk::Json(0.5));
            negative.set("cy", spk::Json(0.5));
            negative.set("radius", spk::Json(0.6));
            negative.set("clarity", spk::Json(-45.0));
            cases.push_back({"clarity -", negative});
        }

        std::string error;
        std::unique_ptr<spk::gpu::Gpu> gpu(spk::gpu::Gpu::create_vulkan(shaders, error));
        if (!gpu) require(false, error);
        std::printf("local grade parity on Vulkan %s (%s), %ux%u\n", gpu->vulkan_api_version(),
                    gpu->device_name().c_str(), w, h);

        double worst = 0.0;
        for (const Case& c : cases) {
            const auto layers = parse(c.adjustments);
            const auto gpu_layers = to_gpu(layers);
            const auto packed = spk::view::pack_local_layers(gpu_layers, true);
            const size_t bytes = pixels_in.size() * sizeof(float);
            const auto image = gpu->upload(pixels_in.data(), bytes, error);
            require(bool(image), error);
            const auto layer_buf = gpu->upload(packed.layers.data(), packed.layers.size() * sizeof(float), error);
            require(bool(layer_buf), error);
            const auto mask_buf = gpu->upload(packed.masks.data(), packed.masks.size() * sizeof(float), error);
            require(bool(mask_buf), error);
            // Local clarity: replicate the renderer's three clarity dispatches
            // (downsample, horizontal, vertical). Same constants as
            // view_process.cpp, so the fixture exercises the real plane.
            bool want_clarity = false;
            for (const auto& layer : gpu_layers)
                if (layer.clarity != 0.0f) want_clarity = true;
            uint32_t grid_w = 0, grid_h = 0;
            spk::gpu::BufferRef grid_buf;
            if (want_clarity) {
                const uint32_t long_edge = std::max(w, h);
                const uint32_t grid_long = std::min<uint32_t>(1024u, long_edge);
                const double grid_scale = double(grid_long) / double(long_edge);
                grid_w = std::max<uint32_t>(1u, uint32_t(std::lround(double(w) * grid_scale)));
                grid_h = std::max<uint32_t>(1u, uint32_t(std::lround(double(h) * grid_scale)));
                const float sigma = std::max(0.75f, 0.0015f * float(grid_long));
                const uint32_t radius = uint32_t(std::ceil(3.0 * double(sigma)));
                const size_t plane_bytes = size_t(grid_w) * size_t(grid_h) * sizeof(float);
                auto plane_a = gpu->alloc(plane_bytes, error);
                auto plane_b = gpu->alloc(plane_bytes, error);
                require(bool(plane_a) && bool(plane_b), error);
                const uint32_t sigma_bits = std::bit_cast<uint32_t>(sigma);
                const auto run_grid = [&](const spk::gpu::BufferRef& source, const spk::gpu::BufferRef& target,
                                          uint32_t src_w, uint32_t src_h, uint32_t mode) {
                    uint32_t gm[] = {src_w, src_h, grid_w, grid_h, mode, radius, sigma_bits, 0u};
                    require(gpu->dispatch("spk_clarity_grid",
                                          {spk::gpu::Arg::buf(source), spk::gpu::Arg::inline_bytes(gm, 8),
                                           spk::gpu::Arg::buf(target)},
                                          size_t(grid_w) * grid_h, error) &&
                                gpu->node_barrier(error), error);
                };
                run_grid(image, plane_a, w, h, 0);
                run_grid(plane_a, plane_b, grid_w, grid_h, 1);
                run_grid(plane_b, plane_a, grid_w, grid_h, 2);
                grid_buf = plane_a;
            }
            if (!grid_buf) {
                const float empty = 0.0f;
                grid_buf = gpu->upload(&empty, sizeof(empty), error);
                require(bool(grid_buf), error);
            }
            const uint32_t meta[] = {w, h, uint32_t(layers.size()), grid_w, grid_h};
            require(gpu->dispatch("spk_view_local_linear",
                                  {spk::gpu::Arg::buf(image), spk::gpu::Arg::inline_bytes(meta, 5),
                                   spk::gpu::Arg::buf(layer_buf), spk::gpu::Arg::buf(mask_buf),
                                   spk::gpu::Arg::buf(grid_buf)},
                                  size_t(w) * h, error) &&
                        gpu->node_barrier(error), error);
            std::vector<float> from_gpu(pixels_in.size());
            require(gpu->read(image.get(), 0, from_gpu.data(), bytes, error), error);

            std::vector<float> from_cpu = pixels_in;
            spkhost::apply_local_layers(from_cpu.data(), w, h, layers, {}, nullptr, nullptr, true);

            double peak = 0.0;
            for (size_t i = 0; i < from_gpu.size(); ++i) {
                require(std::isfinite(from_gpu[i]), "shader produced a non-finite channel");
                peak = std::max(peak, std::fabs(double(from_gpu[i]) - double(from_cpu[i])));
            }
            std::printf("  %-14s layers=%zu max|gpu-cpu|=%.3e\n", c.name, layers.size(), peak);
            require(peak < 1e-4, std::string(c.name) + " exceeded the 1e-4 parity gate: " + std::to_string(peak));
            worst = std::max(worst, peak);
        }
        std::printf("local grade parity passed, worst %.3e\n", worst);
        return 0;
    } catch (const std::exception& e) {
        std::fprintf(stderr, "local grade parity: %s\n", e.what());
        return 1;
    }
}
