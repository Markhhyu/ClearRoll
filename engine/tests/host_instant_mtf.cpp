// host_instant_mtf -- compile-and-run check for host/instant_mtf.hpp.
//
// A 79 mm / 790 px 600 image: 8 line pairs per millimetre is 0.8 cycles per
// pixel. The Gaussian is chosen for 50 % contrast there; 2 lp/mm must stay
// essentially untouched.

#include "../host/instant_mtf.hpp"

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <vector>

namespace {

int failures = 0;

void check(bool ok, const char* what) {
    if (ok) return;
    std::printf("FAIL %s\n", what);
    ++failures;
}

constexpr double kPi = 3.14159265358979323846;

std::vector<uint8_t> sine_image(uint32_t w, uint32_t h, double cycles, uint32_t bpp, uint32_t alpha) {
    std::vector<uint8_t> pixels(size_t(w) * h * bpp);
    for (uint32_t y = 0; y < h; ++y) {
        for (uint32_t x = 0; x < w; ++x) {
            const double phase = 2.0 * kPi * cycles * (double(x) + 0.5) / double(w);
            const int value = int(std::lround(128.0 + 60.0 * std::sin(phase)));
            uint8_t* p = pixels.data() + (size_t(y) * w + x) * bpp;
            for (uint32_t c = 0; c < 3; ++c) p[c] = uint8_t(std::clamp(value, 0, 255));
            if (bpp == 4) p[3] = uint8_t(alpha);
        }
    }
    return pixels;
}

double amplitude_at(const std::vector<uint8_t>& pixels, uint32_t w, uint32_t h, uint32_t bpp, double cycles) {
    // The centre row, after the vertical pass is a no-op for a y-constant image.
    const uint32_t y = h / 2;
    double real = 0.0, imag = 0.0;
    for (uint32_t x = 0; x < w; ++x) {
        const double phase = 2.0 * kPi * cycles * (double(x) + 0.5) / double(w);
        const double value = double(pixels[(size_t(y) * w + x) * bpp]) - 128.0;
        real += value * std::cos(phase);
        imag += value * std::sin(phase);
    }
    return 2.0 * std::sqrt(real * real + imag * imag) / double(w);
}

}  // namespace

int main() {
    // 3160 px across 79 mm is 40 px/mm, so 8 lp/mm (0.2 cycles/px) is well
    // inside Nyquist; a 790 px scan (10 px/mm) cannot represent 8 lp/mm.
    const uint32_t w = 3160, h = 3160;
    const uint32_t bpp = 3;
    const double short_mm = 79.0;

    const double slow = 2.0 * 79.0;   // 2 lp/mm across the print
    const double limit = 8.0 * 79.0;  // 8 lp/mm, the chosen 50 % point

    auto low = sine_image(w, h, slow, bpp, 255);
    auto high = sine_image(w, h, limit, bpp, 255);
    const double low_before = amplitude_at(low, w, h, bpp, slow);
    const double high_before = amplitude_at(high, w, h, bpp, limit);
    spkhost::apply_instant_mtf(low, w, h, bpp, short_mm);
    spkhost::apply_instant_mtf(high, w, h, bpp, short_mm);
    const double low_after = amplitude_at(low, w, h, bpp, slow);
    const double high_after = amplitude_at(high, w, h, bpp, limit);

    const double low_ratio = low_after / low_before;
    const double high_ratio = high_after / high_before;
    std::printf("MTF: 2 lp/mm %.3f, 8 lp/mm %.3f\n", low_ratio, high_ratio);
    check(low_ratio > 0.92, "2 lp/mm stays sharp");
    check(high_ratio > 0.46 && high_ratio < 0.54, "8 lp/mm is about 50 %");
    check(spkhost::instant_mtf_sigma_px(w, short_mm) > 0.9 &&
          spkhost::instant_mtf_sigma_px(w, short_mm) < 1.0, "8 lp/mm sigma");

    // A higher-resolution print of the same physical size blurs more pixels,
    // but the physical MTF point stays at 8 lp/mm.
    check(spkhost::instant_mtf_sigma_px(1580, short_mm) >
          spkhost::instant_mtf_sigma_px(790, short_mm), "sigma scales with resolution");

    // RGBA: alpha is untouched; 16-bit: the same blur runs on the wide codes.
    {
        auto rgba = sine_image(512, 512, 256.0, 4, 200);
        spkhost::apply_instant_mtf(rgba, 512, 512, 4, short_mm);
        check(rgba[3] == 200, "RGBA alpha preserved");

        std::vector<uint8_t> rgb16(size_t(2048) * 2048 * 6);
        for (size_t i = 0; i < size_t(2048) * 2048; ++i) {
            for (int c = 0; c < 3; ++c) {
                const uint16_t value = uint16_t(32768 + ((i + c) % 2) * 1000);
                rgb16[i * 6 + 2 * c] = uint8_t(value & 0xff);
                rgb16[i * 6 + 2 * c + 1] = uint8_t(value >> 8);
            }
        }
        const auto before = rgb16;
        spkhost::apply_instant_mtf(rgb16, 2048, 2048, 6, short_mm);
        check(rgb16 != before, "RGB16 is filtered");
        check(rgb16.size() == size_t(2048) * 2048 * 6, "RGB16 size kept");
    }

    // Tiny sigma: a 100 px image over 79 mm at 8 lp/mm is already 6 px/cycle,
    // so the correction is negligible but still safe.
    {
        auto tiny = sine_image(100, 100, 40.0, 3, 255);
        const auto before = tiny;
        spkhost::apply_instant_mtf(tiny, 100, 100, 3, short_mm);
        check(tiny.size() == before.size(), "small image stays sized");
    }

    if (failures) {
        std::printf("%d failure(s)\n", failures);
        return EXIT_FAILURE;
    }
    std::printf("instant_mtf: 2 lp/mm sharp, 8 lp/mm at half contrast, alpha preserved\n");
    return EXIT_SUCCESS;
}
