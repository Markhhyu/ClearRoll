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

void test_papers() {
    spkhost::InstantPaperStyle paper;
    check(spkhost::instant_paper_style("auto", paper), "auto paper exists");
    check(paper.auto_paper, "auto asks the family");
    check(spkhost::instant_paper_style("black", paper), "black paper exists");
    check(!paper.auto_paper && paper.pattern == spkhost::InstantPaperPattern::solid, "black is solid");
    check(!spkhost::instant_paper_style("not-a-border", paper), "unknown paper refused");

    spkhost::InstantFrameFamily family;
    check(spkhost::instant_frame_family("polaroid600", family), "family for ink");

    uint8_t ink[3];
    spkhost::instant_paper_style("black", paper);
    spkhost::instant_paper_ink(paper, family, ink);
    check(ink[0] == 214 && ink[1] == 210 && ink[2] == 202, "dark paper gets light ink");
    spkhost::instant_paper_style("classic", paper);
    spkhost::instant_paper_ink(paper, family, ink);
    check(ink[0] == 74 && ink[1] == 68 && ink[2] == 58, "light paper keeps dark ink");

    // Patterns are sampled at the card's own resolution: the frontend paints
    // the same normalised positions in CSS.
    uint8_t rgb[3];
    spkhost::instant_paper_style("rainbow", paper);
    spkhost::instant_paper_rgb(paper, family, 0, 0, 880, 1070, rgb);
    check(rgb[0] == 217 && rgb[1] == 74 && rgb[2] == 74, "rainbow starts red");
    spkhost::instant_paper_rgb(paper, family, 0, 1069, 880, 1070, rgb);
    check(rgb[0] == 62 && rgb[1] == 112 && rgb[2] == 181, "rainbow ends blue");

    spkhost::instant_paper_style("checker", paper);
    spkhost::instant_paper_rgb(paper, family, 0, 0, 880, 1070, rgb);
    check(rgb[0] == 248 && rgb[1] == 246 && rgb[2] == 241, "checker starts on the light cell");
    spkhost::instant_paper_rgb(paper, family, 55, 0, 880, 1070, rgb);
    check(rgb[0] == 38 && rgb[1] == 38 && rgb[2] == 42, "checker alternates");

    spkhost::instant_paper_style("polka", paper);
    spkhost::instant_paper_rgb(paper, family, 73, 89, 880, 1070, rgb);
    check(rgb[0] == 60 && rgb[1] == 60 && rgb[2] == 64, "a dot lands in the first tile");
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
    // Paper at the top-left, inside the deterministic mottle/vignette/jitter.
    const uint8_t* corner = px.data();
    check(corner[0] >= 240 && corner[0] <= 247 && corner[1] >= 236 && corner[1] <= 243, "paper colour");
    // The 1.8 % corner falloff must be visible in the paper, not only on paper.
    const uint8_t* paper_centre = px.data() + (size_t(2) * card_w + card_w / 2) * 3;
    check(paper_centre[0] > corner[0], "paper corner falloff");
    // The image lands at (45, 45) unchanged.
    const size_t at = (size_t(45 + 10) * card_w + 45 + 10) * 3;
    check(px[at] == 20 && px[at + 1] == 40 && px[at + 2] == 60, "image copied");
    // The hairline is the paper 6 % darker.
    const size_t ring = (size_t(44) * card_w + 44) * 3;
    check(px[ring] < corner[0], "hairline darker than paper");
}

void test_paper_card() {
    uint32_t w = 790, h = 790;
    auto px = rgb_image(w, h, 20, 40, 60, 3);
    spkhost::InstantFrameFamily f;
    spkhost::InstantPaperStyle paper;
    check(spkhost::instant_frame_family("polaroid600", f), "family");
    check(spkhost::instant_paper_style("black", paper), "black border");
    spkhost::compose_instant_frame(px, w, h, 3, f, paper);
    check(w == 880 && h == 1070, "border keeps the card size");
    // The card's corner is the black paper, inside the mottle/vignette/jitter.
    check(px[0] >= 20 && px[0] <= 27 && px[1] >= 20 && px[1] <= 27 && px[2] >= 22 && px[2] <= 29,
          "black paper drawn");
    // The picture is copied unchanged.
    const size_t at = (size_t(45 + 10) * 880 + 45 + 10) * 3;
    check(px[at] == 20 && px[at + 1] == 40 && px[at + 2] == 60, "image copied under a border");

    // The five-argument overload still means the stock's own paper.
    w = 790; h = 790;
    auto legacy = rgb_image(w, h, 20, 40, 60, 3);
    spkhost::compose_instant_frame(legacy, w, h, 3, f);
    check(legacy[0] >= 240 && legacy[0] <= 247 && legacy[1] >= 236 && legacy[1] <= 243,
          "legacy overload keeps the family paper");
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

    // A portrait image is the same card rotated: 54 x 86, not a square card.
    w = 460; h = 620;
    auto mini_portrait = rgb_image(w, h, 10, 10, 10, 3);
    spkhost::compose_instant_frame(mini_portrait, w, h, 3, f);
    check(w == 540 && h == 860, "portrait instax mini card 54 x 86");

    // Spectra is a square card with a landscape window; rotated, still square.
    w = 730; h = 920;
    auto spectra_portrait = rgb_image(w, h, 10, 10, 10, 3);
    spkhost::instant_frame_family("polaroid_spectra", f);
    spkhost::compose_instant_frame(spectra_portrait, w, h, 3, f);
    check(w == 1020 && h == 1020, "portrait spectra card stays 102 x 102");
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
    // Paper 247 as 16-bit little-endian, inside the paper texture envelope.
    const uint16_t paper = uint16_t(rgb16[0] | (rgb16[1] << 8));
    check(paper >= 236 * 257 && paper <= 247 * 257, "16-bit paper");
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

void test_round_corners() {
    spkhost::InstantFrameFamily f;
    check(spkhost::instant_frame_family("polaroid600", f), "family for corners");

    auto alpha = spkhost::instant_corner_alpha(880, 1070);
    check(alpha[0] < 64, "PNG corner alpha is transparent");
    check(alpha[size_t(535) * 880 + 440] == 255, "PNG centre is opaque");

    uint32_t w = 790, h = 790;
    auto rgba = rgb_image(w, h, 20, 40, 60, 4);
    spkhost::compose_instant_frame(rgba, w, h, 4, f);
    spkhost::round_instant_corners(rgba, w, h, 4);
    check(rgba[3] < 64, "proof corner is transparent");
    const size_t middle = (size_t(h / 2) * w + w / 2) * 4;
    check(rgba[middle + 3] == 255, "proof centre stays opaque");
}

}  // namespace

int main() {
    test_families();
    test_papers();
    test_600_card();
    test_paper_card();
    test_landscape_and_mini();
    test_alpha_and_16bit();
    test_noop();
    test_round_corners();
    if (failures) {
        std::printf("%d failure(s)\n", failures);
        return EXIT_FAILURE;
    }
    std::printf("instant_frame: all checks passed\n");
    return EXIT_SUCCESS;
}
