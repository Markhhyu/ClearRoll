// host_instant_caption -- compile-and-run check for the card's foot.
//
//   host_instant_caption <PatrickHand-Regular.ttf>
//
// Builds a synthetic card (paper foot under a plain image), writes two lines,
// and checks that ink landed in the foot and nowhere over the picture.

#include "../host/instant_caption.hpp"

#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <string>
#include <vector>

namespace {

int failures = 0;

void check(bool ok, const char* what) {
    if (ok) return;
    std::printf("FAIL %s\n", what);
    ++failures;
}

std::vector<uint8_t> card(uint32_t w, uint32_t h, uint32_t bpp, uint32_t foot) {
    std::vector<uint8_t> px(size_t(w) * h * bpp);
    for (uint32_t y = 0; y < h; ++y) {
        const bool is_foot = y >= h - foot;
        for (uint32_t x = 0; x < w; ++x) {
            uint8_t* p = px.data() + (size_t(y) * w + x) * bpp;
            const uint8_t v[3] = {is_foot ? uint8_t(247) : uint8_t(30), is_foot ? uint8_t(243) : uint8_t(60),
                                  is_foot ? uint8_t(235) : uint8_t(90)};
            for (int c = 0; c < 3; ++c) {
                if (bpp == 6) {
                    const uint16_t s = uint16_t(v[c] * 257);
                    p[2 * c] = uint8_t(s & 0xff);
                    p[2 * c + 1] = uint8_t(s >> 8);
                } else {
                    p[c] = v[c];
                }
            }
            if (bpp == 4) p[3] = 255;
        }
    }
    return px;
}

}  // namespace

int main(int argc, char** argv) {
    if (argc < 3) {
        std::printf("usage: host_instant_caption <latin-font.ttf> <cjk-font.ttf>\n");
        return EXIT_FAILURE;
    }
    const std::filesystem::path font = argv[1];
    const std::filesystem::path cjk = argv[2];
    const uint8_t ink[3] = {74, 68, 58};

    // 8-bit RGB.
    {
        const uint32_t w = 400, h = 400, foot = 120;
        auto px = card(w, h, 3, foot);
        check(spkhost::draw_instant_caption(px, w, h, 3, foot, "2026 11 30\nPolaroid 600  1/125  f/2.8", ink, font, cjk),
              "draws 8-bit caption");
        bool ink_in_foot = false, ink_over_picture = false;
        for (uint32_t y = 0; y < h; ++y)
            for (uint32_t x = 0; x < w; ++x) {
                const uint8_t* p = px.data() + (size_t(y) * w + x) * 3;
                if (y >= h - foot) {
                    if (!(p[0] >= 246 && p[1] >= 242 && p[2] >= 234)) ink_in_foot = true;   // paper
                } else if (p[0] != 30 || p[1] != 60 || p[2] != 90) ink_over_picture = true;  // picture
            }
        check(ink_in_foot, "ink lands in the foot");
        check(!ink_over_picture, "ink never covers the picture");
    }

    // 16-bit little-endian.
    {
        const uint32_t w = 300, h = 300, foot = 90;
        auto px = card(w, h, 6, foot);
        check(spkhost::draw_instant_caption(px, w, h, 6, foot, "26 11 30", ink, font, cjk), "draws 16-bit caption");
        bool changed = false;
        for (size_t i = 0; i < px.size(); i += 6) {
            const uint16_t r = uint16_t(px[i] | (px[i + 1] << 8));
            if (r != 247 * 257) { changed = true; break; }
        }
        check(changed, "16-bit pixels changed");
    }

    // Nothing to draw.
    {
        const uint32_t w = 100, h = 100, foot = 30;
        auto px = card(w, h, 4, foot);
        check(!spkhost::draw_instant_caption(px, w, h, 4, foot, "", ink, font, cjk), "empty text draws nothing");
        check(!spkhost::draw_instant_caption(px, w, h, 4, foot, "2026", ink, "/nonexistent/font.ttf", "/nonexistent/cjk.ttf"),
              "missing font is refused, not fatal");
    }

    // Chinese text selects the bundled CJK face and lands in the foot.
    {
        const uint32_t w = 480, h = 400, foot = 120;
        auto px = card(w, h, 3, foot);
        check(spkhost::draw_instant_caption(px, w, h, 3, foot, "2026 11 30\n中文备注", ink, font, cjk),
              "draws a Chinese caption");
        bool ink_in_foot = false;
        for (uint32_t y = h - foot; y < h && !ink_in_foot; ++y)
            for (uint32_t x = 0; x < w; ++x) {
                const uint8_t* p = px.data() + (size_t(y) * w + x) * 3;
                if (p[0] < 200 || p[1] < 200 || p[2] < 190) { ink_in_foot = true; break; }
            }
        check(ink_in_foot, "Chinese ink lands in the foot");
    }

    if (failures) {
        std::printf("%d failure(s)\n", failures);
        return EXIT_FAILURE;
    }
    std::printf("instant_caption: all checks passed\n");
    return EXIT_SUCCESS;
}
