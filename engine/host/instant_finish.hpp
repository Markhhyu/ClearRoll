// instant_finish.hpp -- the two things that happen after an instant exposure:
// the print develops, and its surface catches the light.
//
// Both are host-side finishing passes on the card's pixels, applied after the
// engine render and the card composition:
//   development  blends the picture towards the paper (t=0 blank, t=1 final)
//   gloss        adds the broad surface sheen of the print's opalescent face
//
// The canvas mirrors both approximately (a paper veil and a screen-blended
// sheen), and the export proof carries the host's exact result.
#pragma once

#include <cstdint>
#include <vector>

namespace spkhost {

// `paper` is the card's paper in the same encoded space as `pixels`.
void apply_instant_development(std::vector<uint8_t>& pixels, uint32_t width, uint32_t height,
                               uint32_t bytes_per_pixel, const uint8_t paper[3], double development);

// A broad diagonal sheen, strongest through the upper-left third of the card.
void apply_instant_gloss(std::vector<uint8_t>& pixels, uint32_t width, uint32_t height,
                         uint32_t bytes_per_pixel, double gloss);

}  // namespace spkhost
