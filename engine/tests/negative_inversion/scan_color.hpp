// PNG colour metadata for the offline negative probe. stb_image only
// decodes the channel values. Convert before averaging non-linear samples.
#pragma once

#include <algorithm>
#include <cstdint>
#include <memory>
#include <string_view>
#include <vector>
#include "compare.hpp"

#ifdef NEGATIVE_SCAN_ICC
#include <lcms2.h>
#include <zlib.h>
#endif

namespace negative {
inline uint32_t scan_be32(const uint8_t* p) {
    return (uint32_t(p[0]) << 24) | (uint32_t(p[1]) << 16) | (uint32_t(p[2]) << 8) | p[3];
}

#ifdef NEGATIVE_SCAN_ICC
inline void apply_scan_profile(const uint8_t* data, size_t length, uint16_t* pixels, size_t count) {
    const auto* separator = std::find(data, data + length, 0);
    const size_t name = size_t(separator - data);
    require(name > 0 && name <= 79 && name + 2 < length && data[name + 1] == 0,
            "invalid compressed scan ICC header");
    std::vector<uint8_t> bytes(16 * 1024 * 1024);
    uLongf size = bytes.size();
    const auto compressed = static_cast<uLong>(length - name - 2);
    uLong used = compressed;
    require(uncompress2(bytes.data(), &size, data + name + 2, &used) == Z_OK &&
            used == compressed, "invalid compressed scan ICC or profile over 16 MiB");
    require(size >= 132 && scan_be32(bytes.data()) == size, "invalid scan ICC size");
    using Profile = std::unique_ptr<void, decltype(&cmsCloseProfile)>;
    using Transform = std::unique_ptr<void, decltype(&cmsDeleteTransform)>;
    Profile input(cmsOpenProfileFromMem(bytes.data(), static_cast<cmsUInt32Number>(size)), cmsCloseProfile);
    require(input && cmsGetColorSpace(input.get()) == cmsSigRgbData &&
            (cmsGetDeviceClass(input.get()) == cmsSigInputClass ||
             cmsGetDeviceClass(input.get()) == cmsSigDisplayClass ||
             cmsGetDeviceClass(input.get()) == cmsSigOutputClass ||
             cmsGetDeviceClass(input.get()) == cmsSigColorSpaceClass),
            "invalid scan ICC or unsupported RGB profile");
    Profile output(cmsCreate_sRGBProfile(), cmsCloseProfile);
    require(bool(output), "cannot create sRGB profile");
    Transform transform(cmsCreateTransform(input.get(), TYPE_RGB_16, output.get(), TYPE_RGB_16,
                        INTENT_RELATIVE_COLORIMETRIC, cmsFLAGS_NOOPTIMIZE | cmsFLAGS_NOCACHE),
                        cmsDeleteTransform);
    require(bool(transform), "cannot convert scan ICC to sRGB");
    // The caller limits the image to 120 MP. Both formats are RGB16.
    cmsDoTransform(transform.get(), pixels, pixels, static_cast<cmsUInt32Number>(count));
}
#endif

inline std::string encode_linear_scan(uint16_t* pixels, size_t count) {
    // Reuse the engine's sRGB curve. Encode each RGB16 value before any area mean.
    static const auto lut = [] {
        const Colour colour;
        std::vector<uint16_t> table(65536);
        for (size_t i = 0; i < table.size(); ++i)
            table[i] = uint16_t(std::lround(65535 * colour.cctf_encode(i / 65535., "sRGB")));
        return table;
    }();
    for (size_t i = 0; i < count * 3; ++i) pixels[i] = lut[pixels[i]];
    return "linear-srgb-to-srgb";
}

inline std::string scan_color(const std::vector<uint8_t>& png, uint16_t* pixels, size_t count) {
    bool tagged = false, late = false;
    const uint8_t *icc = nullptr, *cicp = nullptr, *chrm = nullptr;
    size_t size = 0;
    uint32_t gamma = 0;
    for (size_t pos = 8; pos + 12 <= png.size();) {
        const size_t length = scan_be32(png.data() + pos);
        require(length <= png.size() - pos - 12, "truncated PNG chunk");
        const auto* type = png.data() + pos + 4;
        const std::string_view name(reinterpret_cast<const char*>(type), 4);
        if (name == "IEND") break;
        if (name == "PLTE" || name == "IDAT") late = true;
        pos += length + 12;
        if (name != "iCCP" && name != "sRGB" && name != "cICP" && name != "gAMA" && name != "cHRM")
            continue;
        const auto* data = type + 4;
        require(!late, "late PNG colour chunk");
        if (name == "cICP") {
            require(!cicp, "conflicting PNG cICP tags");
            require(length == 4, "invalid PNG cICP tag");
            cicp = data;
        } else if (name == "gAMA") {
            require(!gamma, "conflicting PNG gAMA tags");
            require(length == 4 && scan_be32(data) > 0, "invalid PNG gAMA tag");
            gamma = scan_be32(data);
        } else if (name == "cHRM") {
            require(!chrm, "conflicting PNG cHRM tags");
            require(length == 32, "invalid PNG cHRM tag");
            chrm = data;
        } else {
            require(!tagged && !icc, "conflicting PNG colour chunks");
            if (name == "sRGB") {
                require(length == 1 && data[0] < 4, "invalid PNG sRGB tag");
                tagged = true;
            } else {
                icc = data;
                size = length;
            }
        }
#ifdef NEGATIVE_SCAN_ICC
        require(crc32(0, type, static_cast<uInt>(4 + length)) == scan_be32(data + length),
                "invalid PNG colour chunk checksum");
#else
        // No zlib dependency. Check only the short tags used in this build.
        if (name == "iCCP") continue;
        uint32_t crc = 0xffffffffu;
        for (size_t i = 0; i < 4 + length; ++i) {
            crc ^= type[i];
            for (int bit = 0; bit < 8; ++bit)
                crc = (crc >> 1) ^ ((crc & 1) ? 0xedb88320u : 0u);
        }
        require(~crc == scan_be32(data + length), "invalid PNG colour chunk checksum");
#endif
    }

    // PNG 3, tables 1 and 17. Decide after parsing, independent of chunk order.
    if (cicp) {
        // Full-range RGB, BT.709 primaries, sRGB (13) or linear (8) transfer.
        require(cicp[0] == 1 && (cicp[1] == 13 || cicp[1] == 8) && cicp[2] == 0 && cicp[3] == 1,
                "unsupported PNG cICP, convert the reference to sRGB first");
        return cicp[1] == 13 ? "srgb" : encode_linear_scan(pixels, count);
    }
    if (icc) {
#ifdef NEGATIVE_SCAN_ICC
        apply_scan_profile(icc, size, pixels, count);
        return "icc-to-srgb";
#else
        (void)size;
        throw std::runtime_error("embedded scan ICC requires NEGATIVE_SCAN_ICC or an sRGB PNG without iCCP");
#endif
    }
    if (tagged) return "srgb";
    if (chrm) {
        constexpr uint32_t srgb_xy[] = {31270, 32900, 64000, 33000, 30000, 60000, 15000, 6000};
        for (size_t i = 0; i < std::size(srgb_xy); ++i)
            require(scan_be32(chrm + i * 4) == srgb_xy[i],
                    "unsupported PNG cHRM, convert the reference to sRGB first");
    }
    if (gamma == 100000) {
        require(chrm, "linear PNG gAMA requires sRGB primaries in cHRM, convert the reference to sRGB first");
        return encode_linear_scan(pixels, count);
    }
    require(!gamma || gamma == 45455, "unsupported PNG gAMA, convert the reference to sRGB first");
    return "assumed-srgb";
}
} // namespace negative
