// instant_finish.cpp -- development and surface gloss for an instant print.

#include "instant_finish.hpp"

#include <algorithm>
#include <cmath>

namespace spkhost {
namespace {

uint32_t sample(const uint8_t* p, uint32_t bpp, uint32_t c) {
    if (bpp == 6) return uint32_t(p[2 * c] | (p[2 * c + 1] << 8));
    return p[c];
}

void store(uint8_t* p, uint32_t bpp, uint32_t c, uint32_t value) {
    if (bpp == 6) {
        p[2 * c] = uint8_t(value & 0xff);
        p[2 * c + 1] = uint8_t(value >> 8);
    } else {
        p[c] = uint8_t(value);
    }
}

}  // namespace

void apply_instant_development(std::vector<uint8_t>& pixels, uint32_t width, uint32_t height,
                               uint32_t bytes_per_pixel, const uint8_t paper[3], double development) {
    if (bytes_per_pixel != 3 && bytes_per_pixel != 4 && bytes_per_pixel != 6) return;
    if (development >= 1.0) return;
    const double t = std::clamp(development, 0.0, 1.0);
    if (pixels.size() != size_t(width) * height * bytes_per_pixel) return;
    const uint32_t maximum = bytes_per_pixel == 6 ? 65535u : 255u;
    const uint32_t paper_value[3] = {
        bytes_per_pixel == 6 ? uint32_t(paper[0]) * 257u : uint32_t(paper[0]),
        bytes_per_pixel == 6 ? uint32_t(paper[1]) * 257u : uint32_t(paper[1]),
        bytes_per_pixel == 6 ? uint32_t(paper[2]) * 257u : uint32_t(paper[2]),
    };
    for (size_t i = 0; i < size_t(width) * height; ++i) {
        uint8_t* p = pixels.data() + i * bytes_per_pixel;
        for (uint32_t c = 0; c < 3; ++c) {
            const double v = sample(p, bytes_per_pixel, c);
            const double next = double(paper_value[c]) + (v - double(paper_value[c])) * t;
            store(p, bytes_per_pixel, c, uint32_t(std::clamp(std::lround(next), 0L, long(maximum))));
        }
    }
}

void apply_instant_gloss(std::vector<uint8_t>& pixels, uint32_t width, uint32_t height,
                         uint32_t bytes_per_pixel, double gloss) {
    if (bytes_per_pixel != 3 && bytes_per_pixel != 4 && bytes_per_pixel != 6) return;
    if (gloss <= 0.0 || width == 0 || height == 0) return;
    if (pixels.size() != size_t(width) * height * bytes_per_pixel) return;
    const double g = std::clamp(gloss, 0.0, 1.0);
    const uint32_t maximum = bytes_per_pixel == 6 ? 65535u : 255u;
    for (uint32_t y = 0; y < height; ++y) {
        for (uint32_t x = 0; x < width; ++x) {
            const double u = (double(x) + 0.5) / double(width);
            const double v = (double(y) + 0.5) / double(height);
            // A broad diagonal band across the upper-left third: what the
            // opalescent face does to a room light, not a mirror.
            const double band = std::cos((u * 0.95 + v * 0.35 - 0.30) * 3.2);
            double sheen = std::max(0.0, band);
            sheen *= sheen;
            const double alpha = g * 0.18 * sheen;
            if (alpha <= 0.0) continue;
            uint8_t* p = pixels.data() + (size_t(y) * width + x) * bytes_per_pixel;
            for (uint32_t c = 0; c < 3; ++c) {
                const double cur = double(sample(p, bytes_per_pixel, c));
                const double next = cur + (double(maximum) - cur) * alpha;
                store(p, bytes_per_pixel, c, uint32_t(std::clamp(std::lround(next), 0L, long(maximum))));
            }
        }
    }
}

}  // namespace spkhost
