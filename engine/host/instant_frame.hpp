// instant_frame.hpp -- the instant-print card drawn around finished pixels.
//
// An integral instant photograph is a dye image on a white card: the 600
// family is 88 x 107 mm with a 79 x 79 mm image (4.5 mm at the sides and top,
// 23.5 mm at the foot); Instax mini is 86 x 54 mm with a 62 x 46 mm image.
// The engine has no such format (its `overscan` knows film strips), so the
// host draws the card around the finished pixels at export.
//
// Header-only and free of project dependencies so the card maths can be
// compiled and run on its own (polaroid/cpp/instant_frame_test.cpp).
#pragma once

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <string>
#include <vector>

namespace spkhost {

struct InstantFrameFamily {
    const char* id = "";
    double side = 0.0;    // left and right
    double top = 0.0;
    double bottom = 0.0;  // the wide foot on the Polaroid card
    uint8_t paper[3] = {247, 243, 235};
};

namespace instant_frame_detail {

struct FamilyRow {
    const char* id;
    double side, top, bottom;
    uint8_t r, g, b;
};

// Fractions of the image's short side, from the physical cards:
//   600 / SX-70 / i-Type  88 x 107 mm, image 79 x 79  -> 4.5 / 4.5 / 23.5
//   Spectra              102 x 102 mm, image 92 x 73  -> 5 / 14.5 / 14.5
//   Instax mini           86 x 54 mm,  image 62 x 46  -> 12 / 4 / 4
//   Instax SQUARE         86 x 72 mm,  image 62 x 62  -> 12 / 5 / 5
//   Instax WIDE          108 x 86 mm,  image 99 x 62  -> 4.5 / 12 / 12
inline constexpr FamilyRow kFamilies[] = {
    {"polaroid600", 4.5 / 79.0, 4.5 / 79.0, 23.5 / 79.0, 247, 243, 235},
    {"polaroid_spectra", 5.0 / 73.0, 14.5 / 73.0, 14.5 / 73.0, 247, 243, 235},
    {"instax_mini", 12.0 / 46.0, 4.0 / 46.0, 4.0 / 46.0, 250, 250, 249},
    {"instax_square", 12.0 / 62.0, 5.0 / 62.0, 5.0 / 62.0, 250, 250, 249},
    {"instax_wide", 4.5 / 62.0, 12.0 / 62.0, 12.0 / 62.0, 250, 250, 249},
};

inline uint32_t paper_hash(uint32_t x, uint32_t y) {
    uint32_t h = x * 374761393u + y * 668265263u;
    h = (h ^ (h >> 13)) * 1274126177u;
    return h ^ (h >> 16);
}

}  // namespace instant_frame_detail

// "polaroid600", "polaroid_spectra", "instax_mini", "instax_square",
// "instax_wide". False on an unknown id.
inline bool instant_frame_family(const std::string& id, InstantFrameFamily& out) {
    for (const auto& row : instant_frame_detail::kFamilies) {
        if (id != row.id) continue;
        out.id = row.id;
        out.side = row.side;
        out.top = row.top;
        out.bottom = row.bottom;
        out.paper[0] = row.r;
        out.paper[1] = row.g;
        out.paper[2] = row.b;
        return true;
    }
    return false;
}

// The foot's height for an image of this size, in the image's own pixels.
inline uint32_t instant_frame_foot(uint32_t width, uint32_t height, const InstantFrameFamily& family) {
    const double short_side = double(std::min(width, height));
    return uint32_t(std::max(1.0, std::round(short_side * family.bottom)));
}

// Replaces `pixels` (interleaved RGB8, RGBA8, or RGB16 little-endian) with the
// card: paper, the image at its own resolution, and a 1 px hairline. Updates
// `width`/`height`. A no-op for an empty image or a byte depth that is not
// 3, 4 or 6.
inline void compose_instant_frame(std::vector<uint8_t>& pixels, uint32_t& width, uint32_t& height,
                                  uint32_t bytes_per_pixel, const InstantFrameFamily& family) {
    using instant_frame_detail::paper_hash;
    if (bytes_per_pixel != 3 && bytes_per_pixel != 4 && bytes_per_pixel != 6) return;
    if (width == 0 || height == 0) return;
    const uint64_t expected = uint64_t(width) * height * bytes_per_pixel;
    if (uint64_t(pixels.size()) != expected) return;

    const double short_side = double(std::min(width, height));
    const uint32_t side = uint32_t(std::max(1.0, std::round(short_side * family.side)));
    const uint32_t top = uint32_t(std::max(1.0, std::round(short_side * family.top)));
    const uint32_t bottom = uint32_t(std::max(1.0, std::round(short_side * family.bottom)));
    const uint64_t card_w = uint64_t(width) + 2u * side;
    const uint64_t card_h = uint64_t(height) + top + bottom;
    if (card_w > 200000 || card_h > 200000 || card_w * card_h * bytes_per_pixel > (uint64_t(1) << 34))
        return;

    std::vector<uint8_t> card(size_t(card_w * card_h * bytes_per_pixel), 0);
    const bool wide = bytes_per_pixel == 6;
    const uint32_t samples = 3u + (bytes_per_pixel == 4 ? 1u : 0u);

    for (uint32_t y = 0; y < uint32_t(card_h); ++y) {
        uint8_t* row = card.data() + size_t(y) * card_w * bytes_per_pixel;
        for (uint32_t x = 0; x < uint32_t(card_w); ++x) {
            uint8_t* px = row + size_t(x) * bytes_per_pixel;
            const int jitter = (paper_hash(x, y) & 1u) ? -1 : 0;
            for (uint32_t c = 0; c < samples; ++c) {
                const bool alpha = c == 3;
                const int base = int(alpha ? 255 : family.paper[c]);
                const int value = std::clamp(base + (alpha ? 0 : jitter), 0, 255);
                if (wide) {
                    const uint16_t v16 = uint16_t(value * 257);
                    px[2 * c] = uint8_t(v16 & 0xff);
                    px[2 * c + 1] = uint8_t(v16 >> 8);
                } else {
                    px[c] = uint8_t(value);
                }
            }
        }
    }

    for (uint32_t y = 0; y < height; ++y) {
        const uint8_t* src = pixels.data() + size_t(y) * width * bytes_per_pixel;
        uint8_t* dst = card.data() + (size_t(y + top) * card_w + side) * bytes_per_pixel;
        std::memcpy(dst, src, size_t(width) * bytes_per_pixel);
    }

    // A hairline where the emulsion meets the card: one pixel, 6 % darker.
    auto darken = [&](uint8_t* px) {
        for (uint32_t c = 0; c < 3; ++c) {
            const int value = std::clamp(int(family.paper[c] * 0.94f), 0, 255);
            if (wide) {
                const uint16_t v16 = uint16_t(value * 257);
                px[2 * c] = uint8_t(v16 & 0xff);
                px[2 * c + 1] = uint8_t(v16 >> 8);
            } else {
                px[c] = uint8_t(value);
            }
        }
    };
    const uint32_t ring_left = side - 1, ring_top = top - 1;
    for (uint32_t x = 0; x <= width + 1; ++x) {
        darken(card.data() + (size_t(ring_top) * card_w + ring_left + x) * bytes_per_pixel);
        darken(card.data() + (size_t(top + height) * card_w + ring_left + x) * bytes_per_pixel);
    }
    for (uint32_t y = 0; y <= height + 1; ++y) {
        darken(card.data() + (size_t(ring_top + y) * card_w + ring_left) * bytes_per_pixel);
        darken(card.data() + (size_t(ring_top + y) * card_w + side + width) * bytes_per_pixel);
    }

    pixels = std::move(card);
    width = uint32_t(card_w);
    height = uint32_t(card_h);
}

}  // namespace spkhost
