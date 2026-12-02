// instant_caption.hpp -- handwritten date / film / exposure on the card's foot.
//
// The card is composed by `instant_frame.hpp`; this puts the one thing a
// Polaroid has that a plain border does not: a line written in the wide white
// foot. The font is Patrick Hand (OFL), shipped beside the product fonts and
// loaded at run time; the caption itself is ASCII (the host ships no CJK
// handwriting face), built by the frontend and frozen with the export job.
#pragma once

#include <cstdint>
#include <filesystem>
#include <string>
#include <vector>

namespace spkhost {

// Draws `text` (lines separated by '\n') centred in the card's foot, which is
// the bottom `foot_px` of an image `width` x `height`, in `ink` (3 sRGB code
// values, so a dark card gets light handwriting). ASCII-only text uses
// `font_path` (Patrick Hand); text containing Chinese uses `cjk_font_path`
// (Ma Shan Zheng) when that face loads. Works on interleaved RGB8, RGBA8 and
// RGB16 little-endian. Returns false when neither face can be read or nothing
// drawable remains; callers treat that as "no caption".
bool draw_instant_caption(std::vector<uint8_t>& pixels, uint32_t width, uint32_t height,
                          uint32_t bytes_per_pixel, uint32_t foot_px, const std::string& text,
                          const uint8_t ink[3],
                          const std::filesystem::path& font_path,
                          const std::filesystem::path& cjk_font_path = {});

}  // namespace spkhost
