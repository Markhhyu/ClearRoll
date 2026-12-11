#include "view_resize.hpp"

#include <algorithm>
#include <cmath>
#include <numbers>

namespace spk::view {
namespace {

// Mitchell–Netravali B=C=1/3, or a sinc window with Lanczos3 support.
double weight(double x, ResizeFilter filter) {
    x = std::abs(x);
    if (filter == ResizeFilter::Mitchell) {
        if (x < 1.0) return ((21.0 * x - 36.0) * x * x + 16.0) / 18.0;
        if (x < 2.0) return (((-7.0 * x + 36.0) * x - 60.0) * x + 32.0) / 18.0;
        return 0.0;
    }
    if (x >= 3.0) return 0.0;
    if (x == 0.0) return 1.0;
    const double angle = x * std::numbers::pi;
    return (std::sin(angle) / angle) * (std::sin(angle / 3.0) / (angle / 3.0));
}

struct TapRange {
    uint32_t source, offset, count;
};
static_assert(sizeof(TapRange) == 3 * sizeof(uint32_t));

bool resize_axis(gpu::Gpu* gpu, Image& image, uint32_t width, uint32_t height,
                 bool horizontal, ResizeFilter filter, std::string& error) {
    const uint32_t source_size = horizontal ? image.w : image.h;
    const uint32_t target_size = horizontal ? width : height;
    if (source_size == target_size) return true;
    const double ratio = double(source_size) / target_size;
    const double radius = ratio * (filter == ResizeFilter::Mitchell ? 2.0 : 3.0);
    std::vector<TapRange> spans;
    std::vector<float> weights;
    spans.reserve(target_size);
    for (uint32_t target = 0; target < target_size; ++target) {
        const double center = (target + 0.5) * ratio - 0.5;
        const auto first = uint32_t(std::max(0.0, std::ceil(center - radius)));
        const auto end = uint32_t(std::min(double(source_size), std::floor(center + radius) + 1.0));
        const auto offset = uint32_t(weights.size());
        double sum = 0.0;
        for (uint32_t source = first; source < end; ++source) {
            const double sample = weight((source - center) / ratio, filter);
            weights.push_back(float(sample));
            sum += sample;
        }
        // Renormalize the clipped footprint so a flat field stays flat at its edges.
        for (size_t i = offset; i < weights.size(); ++i) weights[i] = float(weights[i] / sum);
        spans.push_back({first, offset, end - first});
    }
    auto ranges = gpu->upload(spans.data(), spans.size() * sizeof(TapRange), error);
    if (!ranges) return false;
    auto samples = gpu->upload(weights.data(), weights.size() * sizeof(float), error);
    if (!samples) return false;
    Image next;
    next.w = width;
    next.h = height;
    next.buf = gpu->alloc(next.bytes(), error);
    if (!next.valid()) return false;
    const uint32_t meta[] = {image.w, width, height, horizontal ? 1u : 0u};
    using gpu::Arg;
    if (!gpu->dispatch("spk_view_resize", {Arg::buf(image.buf), Arg::inline_bytes(meta, 4),
            Arg::buf(ranges), Arg::buf(samples), Arg::buf(next.buf)}, next.pixels(), error) ||
        !gpu->node_barrier(error)) return false;
    image = std::move(next);
    return true;
}

} // namespace

bool resize_view(gpu::Gpu* gpu, Image& image, uint32_t width, uint32_t height,
                 ResizeFilter filter, std::string& error) {
    return resize_axis(gpu, image, width, image.h, true, filter, error) &&
           resize_axis(gpu, image, width, height, false, filter, error);
}

} // namespace spk::view
