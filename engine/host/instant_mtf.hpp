// instant_mtf.hpp -- the instant print's 7-10 lp/mm resolution limit.
//
// A real integral print is a dye image read through a plastic cover sheet and
// a paper support; the published Polaroid data sheets put the 1000:1
// resolution of the 600/SX-70 family at 7-10 lp/mm. The engine's positive-film
// path otherwise carries the source's full detail, which is sharper than the
// physical print.
//
// A Gaussian is not the measured MTF; it is the one-parameter approximation we
// can defend. The sigma is chosen for 50 % contrast at 8 lp/mm (the middle of
// the published band) on the print's own short side:
//
//   MTF(f) = exp(-2*pi^2 * sigma^2 * f^2)
//   sigma_px = sqrt(ln 2) / (sqrt(2) * pi * f_px) = 0.1874 / f_px
//   f_px     = lpmm * short_side_mm / short_side_px
//
// Header-only, like instant_frame.hpp, so the line-pair check compiles without
// the engine. The same formula is in desktop/src/shared/instantFrame.ts.
#pragma once

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <vector>

namespace spkhost {

/** 0.1874 / f_px, with f_px the requested line frequency in cycles/pixel. */
inline double instant_mtf_sigma_px(uint32_t short_px, double short_mm, double lpmm = 8.0) {
    if (short_px == 0 || short_mm <= 0.0 || lpmm <= 0.0) return 0.0;
    const double f_px = lpmm * short_mm / double(short_px);
    return f_px > 0.0 ? 0.1874 / f_px : 0.0;
}

namespace instant_mtf_detail {

inline uint32_t read_channel(const uint8_t* p, uint32_t bpp, uint32_t c) {
    if (bpp == 6) return uint32_t(p[2 * c] | (p[2 * c + 1] << 8));
    return p[c];
}

inline void write_channel(uint8_t* p, uint32_t bpp, uint32_t c, uint32_t value) {
    if (bpp == 6) {
        p[2 * c] = uint8_t(value & 0xffu);
        p[2 * c + 1] = uint8_t(value >> 8);
    } else {
        p[c] = uint8_t(value);
    }
}

}  // namespace instant_mtf_detail

/**
 * Separable Gaussian on the finished image, before the card is composed.
 * RGB8, RGBA8 and RGB16 little-endian; alpha is copied untouched. A sigma
 * below 0.05 px is a no-op.
 */
inline void apply_instant_mtf(std::vector<uint8_t>& pixels, uint32_t width, uint32_t height,
                              uint32_t bytes_per_pixel, double short_mm, double lpmm = 8.0) {
    using instant_mtf_detail::read_channel;
    using instant_mtf_detail::write_channel;
    if (bytes_per_pixel != 3 && bytes_per_pixel != 4 && bytes_per_pixel != 6) return;
    if (width == 0 || height == 0) return;
    if (pixels.size() != size_t(width) * height * bytes_per_pixel) return;
    const double sigma = instant_mtf_sigma_px(std::min(width, height), short_mm, lpmm);
    if (!(sigma >= 0.05)) return;

    const int radius = std::max(1, int(std::ceil(3.0 * sigma)));
    std::vector<double> kernel(size_t(2 * radius + 1));
    double sum = 0.0;
    for (int k = -radius; k <= radius; ++k) {
        const double weight = std::exp(-double(k * k) / (2.0 * sigma * sigma));
        kernel[size_t(k + radius)] = weight;
        sum += weight;
    }
    for (double& weight : kernel) weight /= sum;

    const uint32_t maximum = bytes_per_pixel == 6 ? 65535u : 255u;
    const bool has_alpha = bytes_per_pixel == 4;
    std::vector<uint8_t> temporary(pixels.size());

    // Horizontal pass: pixels -> temporary.
    for (uint32_t y = 0; y < height; ++y) {
        const uint8_t* src_row = pixels.data() + size_t(y) * width * bytes_per_pixel;
        uint8_t* dst_row = temporary.data() + size_t(y) * width * bytes_per_pixel;
        for (uint32_t x = 0; x < width; ++x) {
            uint8_t* dst = dst_row + size_t(x) * bytes_per_pixel;
            for (uint32_t c = 0; c < 3; ++c) {
                double value = 0.0;
                for (int k = -radius; k <= radius; ++k) {
                    const int sample_x = std::clamp(int(x) + k, 0, int(width) - 1);
                    value += double(read_channel(src_row + size_t(sample_x) * bytes_per_pixel, bytes_per_pixel, c)) *
                             kernel[size_t(k + radius)];
                }
                write_channel(dst, bytes_per_pixel, c,
                              uint32_t(std::clamp(std::lround(value), 0L, long(maximum))));
            }
            if (has_alpha) dst[3] = src_row[size_t(x) * bytes_per_pixel + 3];
        }
    }

    // Vertical pass: temporary -> pixels.
    for (uint32_t y = 0; y < height; ++y) {
        uint8_t* dst_row = pixels.data() + size_t(y) * width * bytes_per_pixel;
        for (uint32_t x = 0; x < width; ++x) {
            uint8_t* dst = dst_row + size_t(x) * bytes_per_pixel;
            for (uint32_t c = 0; c < 3; ++c) {
                double value = 0.0;
                for (int k = -radius; k <= radius; ++k) {
                    const int sample_y = std::clamp(int(y) + k, 0, int(height) - 1);
                    const uint8_t* sample = temporary.data() +
                        (size_t(sample_y) * width + x) * bytes_per_pixel;
                    value += double(read_channel(sample, bytes_per_pixel, c)) * kernel[size_t(k + radius)];
                }
                write_channel(dst, bytes_per_pixel, c,
                              uint32_t(std::clamp(std::lround(value), 0L, long(maximum))));
            }
            if (has_alpha) dst[3] = temporary[(size_t(y) * width + x) * bytes_per_pixel + 3];
        }
    }
}

}  // namespace spkhost
