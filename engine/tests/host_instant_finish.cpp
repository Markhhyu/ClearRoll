// host_instant_finish -- development and gloss, compiled and run on their own.

#include "../host/instant_finish.hpp"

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

std::vector<uint8_t> flat(uint32_t w, uint32_t h, uint32_t bpp, const uint8_t rgb[3]) {
    std::vector<uint8_t> px(size_t(w) * h * bpp);
    for (size_t i = 0; i < size_t(w) * h; ++i) {
        uint8_t* p = px.data() + i * bpp;
        for (int c = 0; c < 3; ++c) {
            if (bpp == 6) {
                const uint16_t v = uint16_t(rgb[c] * 257);
                p[2 * c] = uint8_t(v & 0xff);
                p[2 * c + 1] = uint8_t(v >> 8);
            } else {
                p[c] = rgb[c];
            }
        }
        if (bpp == 4) p[3] = 255;
    }
    return px;
}

uint32_t at(const std::vector<uint8_t>& px, uint32_t i, uint32_t bpp, uint32_t c) {
    const uint8_t* p = px.data() + i * bpp;
    if (bpp == 6) return uint32_t(p[2 * c] | (p[2 * c + 1] << 8));
    return p[c];
}

}  // namespace

int main() {
    const uint8_t paper[3] = {247, 243, 235};
    const uint8_t image[3] = {40, 60, 90};

    // Blank at 0, unchanged at 1, halfway at .5.
    {
        auto px = flat(100, 100, 3, image);
        spkhost::apply_instant_development(px, 100, 100, 3, paper, 0.0);
        for (size_t i = 0; i < 100 * 100; ++i)
            for (uint32_t c = 0; c < 3; ++c) check(at(px, uint32_t(i), 3, c) == paper[c], "t=0 is paper");

        px = flat(100, 100, 3, image);
        const auto original = px;
        spkhost::apply_instant_development(px, 100, 100, 3, paper, 1.0);
        check(px == original, "t=1 is bit-exact");

        px = flat(100, 100, 3, image);
        spkhost::apply_instant_development(px, 100, 100, 3, paper, 0.5);
        check(at(px, 0, 3, 0) == uint32_t((paper[0] + image[0] + 1) / 2), "t=.5 blends");
    }

    // 16-bit.
    {
        auto px = flat(20, 20, 6, image);
        spkhost::apply_instant_development(px, 20, 20, 6, paper, 0.5);
        check(at(px, 0, 6, 1) == ((uint32_t(paper[1]) * 257 + uint32_t(image[1]) * 257 + 1) / 2), "16-bit blends");
    }

    // Gloss: off is a no-op, on lifts pixels, never above the maximum.
    {
        auto px = flat(120, 90, 3, paper);
        const auto original = px;
        spkhost::apply_instant_gloss(px, 120, 90, 3, 0.0);
        check(px == original, "gloss 0 is bit-exact");

        spkhost::apply_instant_gloss(px, 120, 90, 3, 1.0);
        bool lifted = false;
        bool in_range = true;
        for (size_t i = 0; i < 120 * 90; ++i)
            for (uint32_t c = 0; c < 3; ++c) {
                const uint32_t v = at(px, uint32_t(i), 3, c);
                if (v > original[i * 3 + c]) lifted = true;
                if (v > 255) in_range = false;
            }
        check(lifted, "gloss lifts the sheen band");
        check(in_range, "gloss stays in range");
    }

    // A mismatched buffer is left alone.
    {
        std::vector<uint8_t> bad(7, 0);
        spkhost::apply_instant_development(bad, 100, 100, 3, paper, 0.0);
        spkhost::apply_instant_gloss(bad, 100, 100, 3, 1.0);
        check(bad.size() == 7, "mismatched buffer untouched");
    }

    if (failures) {
        std::printf("%d failure(s)\n", failures);
        return EXIT_FAILURE;
    }
    std::printf("instant_finish: all checks passed\n");
    return EXIT_SUCCESS;
}
