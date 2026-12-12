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

inline std::string scan_color(const std::vector<uint8_t>& png, uint16_t* pixels, size_t count) {
    bool tagged = false, image_data = false;
    const uint8_t* icc = nullptr;
    size_t size = 0;
    for (size_t pos = 8; pos + 12 <= png.size();) {
        const size_t length = scan_be32(png.data() + pos);
        require(length <= png.size() - pos - 12, "truncated PNG chunk");
        const auto* type = png.data() + pos + 4;
        const std::string_view name(reinterpret_cast<const char*>(type), 4);
        if (name == "IEND") break;
        if (name == "IDAT") image_data = true;
        if (name == "iCCP" || name == "sRGB") {
            require(!tagged && !icc && !image_data, "conflicting PNG colour chunks or late profile");
#ifdef NEGATIVE_SCAN_ICC
            require(crc32(0, type, static_cast<uInt>(4 + length)) == scan_be32(type + 4 + length),
                    "invalid PNG colour chunk checksum");
#endif
            if (name == "sRGB") {
                require(length == 1 && type[4] < 4, "invalid PNG sRGB tag");
                tagged = true;
            } else {
                icc = type + 4;
                size = length;
            }
        }
        pos += length + 12;
    }
    if (!icc) return tagged ? "srgb" : "assumed-srgb";
#ifdef NEGATIVE_SCAN_ICC
    apply_scan_profile(icc, size, pixels, count);
    return "icc-to-srgb";
#else
    (void)size;
    (void)pixels;
    (void)count;
    throw std::runtime_error("embedded scan ICC requires NEGATIVE_SCAN_ICC or an sRGB PNG without iCCP");
#endif
}
} // namespace negative
