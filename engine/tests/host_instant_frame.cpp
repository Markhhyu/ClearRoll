// host_instant_frame -- compile-and-run check for host/instant_frame.hpp.
//
// The host's card compositor is header-only precisely so it can be tested
// without the engine build (LibRaw, Vulkan, ONNX). This harness is the same
// code the export path includes.
//
//   g++ -std=c++20 -Wall -Wextra -O1 -o instant_frame_test host_instant_frame.cpp
//   ./host_instant_frame

#include "../host/instant_frame.hpp"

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

std::vector<uint8_t> rgb_image(uint32_t w, uint32_t h, uint8_t r, uint8_t g, uint8_t b, uint32_t bpp) {
    std::vector<uint8_t> px(size_t(w) * h * bpp);
    for (size_t i = 0; i < size_t(w) * h; ++i) {
        px[i * bpp + 0] = r;
        px[i * bpp + 1] = g;
        px[i * bpp + 2] = b;
        if (bpp == 4) px[i * bpp + 3] = 255;
    }
    return px;
}

void test_families() {
    spkhost::InstantFrameFamily f;
    for (const char* id : {"polaroid600", "polaroid_spectra", "instax_mini", "instax_square", "instax_wide"}) {
        check(spkhost::instant_frame_family(id, f), id);
        check(f.side > 0 && f.top > 0 && f.bottom > 0, "positive ratios");
    }
    check(!spkhost::instant_frame_family("kodak_portra_400", f), "unknown family refused");
}

void test_600_card() {
    uint32_t w = 790, h = 790;
    auto px = rgb_image(w, h, 20, 40, 60, 3);
    spkhost::InstantFrameFamily f;
    check(spkhost::instant_frame_family("polaroid600", f), "family");
    spkhost::compose_instant_frame(px, w, h, 3, f);
    // 4.5 / 79 * 790 = 45.0 exactly; 23.5 / 79 * 790 = 235.0.
    check(w == 880, "600 card width");
    check(h == 1070, "600 card height");
    const size_t card_w = w;
    // Paper at the top-left, inside the one-LSB deterministic jitter.
    const uint8_t* corner = px.data();
    check(corner[0] >= 246 && corner[0] <= 247 && corner[1] >= 242 && corner[1] <= 243, "paper colour");
    // The image lands at (45, 45) unchanged.
    const size_t at = (size_t(45 + 10) * card_w + 45 + 10) * 3;
    check(px[at] == 20 && px[at + 1] == 40 && px[at + 2] == 60, "image copied");
    // The hairline is the paper 6 % darker.
    const size_t ring = (size_t(44) * card_w + 44) * 3;
    check(px[ring] < corner[0], "hairline darker than paper");
}

void test_landscape_and_mini() {
    uint32_t w = 1500, h = 1000;
    auto px = rgb_image(w, h, 10, 10, 10, 3);
    spkhost::InstantFrameFamily f;
    spkhost::instant_frame_family("polaroid600", f);
    spkhost::compose_instant_frame(px, w, h, 3, f);
    check(w == 1500 + 2 * 57, "landscape side uses short side");
    check(h == 1000 + 57 + 297, "landscape foot");

    w = 620; h = 460;
    auto mini = rgb_image(w, h, 10, 10, 10, 3);
    spkhost::instant_frame_family("instax_mini", f);
    spkhost::compose_instant_frame(mini, w, h, 3, f);
    check(w == 860 && h == 540, "instax mini card 86 x 54 at 10 px/mm");
}

void test_alpha_and_16bit() {
    uint32_t w = 100, h = 100;
    auto rgba = rgb_image(w, h, 1, 2, 3, 4);
    spkhost::InstantFrameFamily f;
    spkhost::instant_frame_family("polaroid600", f);
    spkhost::compose_instant_frame(rgba, w, h, 4, f);
    check(rgba[3] == 255, "alpha stays opaque");

    w = 100; h = 100;
    auto rgb16 = rgb_image(w, h, 1, 2, 3, 6);
    spkhost::compose_instant_frame(rgb16, w, h, 6, f);
    // Paper 247 as 16-bit little-endian, minus at most one LSB of jitter.
    const uint16_t paper = uint16_t(rgb16[0] | (rgb16[1] << 8));
    check(paper == 247 * 257 || paper == 246 * 257, "16-bit paper");
    check(rgb16.size() == size_t(w) * h * 6, "16-bit buffer size");
}

void test_noop() {
    uint32_t w = 100, h = 100;
    auto bad = std::vector<uint8_t>(7, 0);
    spkhost::InstantFrameFamily f;
    spkhost::instant_frame_family("polaroid600", f);
    spkhost::compose_instant_frame(bad, w, h, 3, f);  // size mismatch: no-op
    check(w == 100 && h == 100 && bad.size() == 7, "mismatched buffer is left alone");
}

}  // namespace

int main() {
    test_families();
    test_600_card();
    test_landscape_and_mini();
    test_alpha_and_16bit();
    test_noop();
    if (failures) {
        std::printf("%d failure(s)\n", failures);
        return EXIT_FAILURE;
    }
    std::printf("instant_frame: all checks passed\n");
    return EXIT_SUCCESS;
}


