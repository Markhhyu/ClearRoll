#pragma once
#include "raw_camera.hpp"

#include <algorithm>
#include <array>
#include <cstdint>
#include <stdexcept>
#include <string_view>

namespace raw_origin {
using Levels = std::array<unsigned, 11>;  // common, four channels, rows, cols, four spatial values

struct Source {
    std::array<int, 4> active, landed;  // top, left, width, height
    std::array<long long, 7> selection;
    std::array<long long, 10> layout;
    Levels ifd_black, parsed_black, unpack_black;
    unsigned ifd_filters;
    std::array<int, 16> fc;
    bool direct;
};

// This is a one-shot observation, never a source for determining the displacement.
inline Source receipt{};
inline std::array<int, 2> delta{};
inline bool observed = false;

inline bool eligible(const Source& v) {
    const auto [ifds, frames, selected, shot, offset, data_offset, bytes] = v.selection;
    if (!v.direct || ifds != 1 || frames != 1 || selected || shot ||
        offset <= 0 || data_offset != offset || bytes != 48 * 40 * 2)
        return false;
    if (v.layout != std::array<long long, 10>{0x01040000, 0, 48, 40, 16, 1, 32803, 1, 0, 40})
        return false;

    const auto [y, x, w, h] = v.active;
    const auto [top, left, width, height] = v.landed;
    if (y < 0 || y > 2 || x < 0 || x > 2 || !((w == 40 && h == 32) || (w == 39 && h == 31)) ||
        top != y + y % 2 || left != x + x % 2 || width != w - x % 2 || height != h - y % 2)
        return false;
    const auto& b = v.ifd_black;
    if (v.parsed_black != b || v.unpack_black != b || b[5] != b[6] || (b[5] != 1 && b[5] != 2))
        return false;

    // The directory stores both greens as 1. No use of FC to reconstruct a missing origin.
    if (!v.ifd_filters) return false;
    for (int i = 0; i < 16; ++i) {
        const int j = ((i / 2 + top - y) % 8) * 2 + (i % 2 + left - x) % 2;
        const int declared = int((v.ifd_filters >> (2 * j)) & 3);
        if (declared != (v.fc[i] == 3 ? 1 : v.fc[i])) return false;
    }
    return true;
}

// Exercise the actual predicate on copies. None of these controls alter the decoder.
inline void check_rejections(const Source& valid) {
    const auto reject = [&](auto change) {
        Source bad = valid;
        change(bad);
        if (eligible(bad)) throw std::runtime_error("origin control accepted");
    };
    reject([](auto& x) { x.selection[0] = 2; });
    reject([](auto& x) { x.selection[1] = 2; });
    reject([](auto& x) { x.selection[2] = 0x100; });
    reject([](auto& x) { x.selection[3] = 1; });
    reject([](auto& x) { x.selection[5]++; });
    reject([](auto& x) { x.direct = false; });
    reject([](auto& x) { x.layout[8] = 1; });
    reject([](auto& x) { x.layout[5] = 7; });
    reject([](auto& x) { x.layout[7] = 3; });
    reject([](auto& x) { x.active = {}; });
    reject([](auto& x) { x.landed[0] += 2; x.landed[3] -= 2; });
    reject([](auto& x) { x.landed[1] += 2; x.landed[2] -= 2; });
    reject([](auto& x) { x.landed[2]--; });
    reject([](auto& x) { x.landed[3]--; });
    reject([](auto& x) { x.ifd_filters = 0; });
    reject([](auto& x) { x.ifd_filters ^= 1; });
    reject([](auto& x) { x.parsed_black[7]++; });
    reject([](auto& x) { x.unpack_black[7]++; });
    for (unsigned cols : {0u, 2u}) {
        reject([cols](auto& x) {
            x.ifd_black[5] = cols == 0 ? 0 : 1;
            x.ifd_black[6] = cols;
            x.parsed_black = x.unpack_black = x.ifd_black;
        });
    }
    if (valid.ifd_black[5] == 2) {
        reject([](auto& x) {
            std::rotate(x.unpack_black.begin() + 7, x.unpack_black.begin() + 9, x.unpack_black.end());
        });
    }
}

class Camera final : public spk::io::detail::CameraLibRaw {
public:
    std::array<int, 2> origin() {
        const auto& s = imgdata.sizes;
        const auto& u = libraw_internal_data.unpacker_data;
        const auto& t = tiff_ifd[0];
        const auto& c = imgdata.rawdata.color;
        const auto levels = [](unsigned common, const unsigned* cb) {
            Levels result{common};
            std::copy_n(cb, 10, result.begin() + 1);
            return result;
        };
        const auto& tag = t.dng_levels;
        const auto& dng = c.dng_levels;
        const unsigned required = LIBRAW_DNGFM_BLACK | LIBRAW_DNGFM_WHITE |
                                  LIBRAW_DNGFM_CROPORIGIN | LIBRAW_DNGFM_CROPSIZE;
        const auto* name = unpack_function_name();
        Source v{};
        v.active = {t.t_tm, t.t_lm, t.t_vwidth, t.t_vheight};
        v.landed = {s.top_margin, s.left_margin, s.width, s.height};
        v.selection = {libraw_internal_data.identify_data.tiff_nifds, imgdata.idata.raw_count,
                       u.dng_frames[0], imgdata.rawparams.shot_select, t.offset, u.data_offset, t.bytes};
        v.layout = {imgdata.idata.dng_version, t.newsubfiletype, t.t_width, t.t_height, t.bps,
                    t.comp, t.phint, t.samples, t.t_flip, t.rows_per_strip};
        v.ifd_black = levels(tag.dng_black, tag.dng_cblack);
        v.parsed_black = levels(dng.dng_black, dng.dng_cblack);
        v.unpack_black = levels(c.black, c.cblack);
        v.ifd_filters = t.t_filters;
        for (int i = 0; i < 16; ++i) v.fc[i] = FC(i / 2, i % 2);
        v.direct = name && std::string_view(name) == "packed_dng_load_raw()" &&
            s.flip == 0 && s.raw_width == 48 && s.raw_height == 40 && !imgdata.params.half_size &&
            !t.extrasamples && !t.strip_offsets_count && !t.strip_byte_counts_count &&
            (tag.parsedfields & required) == required && tag.dng_whitelevel[0] == c.maximum &&
            !tag.default_crop[0] && !tag.default_crop[1] &&
            tag.default_crop[2] == t.t_vwidth && tag.default_crop[3] == t.t_vheight;
        receipt = v;
        observed = true;
        if (!eligible(v)) throw std::runtime_error("unverified single-IFD DNG origin");
        check_rejections(v);
        delta = {int(s.top_margin) - t.t_tm, int(s.left_margin) - t.t_lm};
        return delta;
    }
};
}  // namespace raw_origin
