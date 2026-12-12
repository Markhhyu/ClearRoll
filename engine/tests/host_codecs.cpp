// CPU-only codec regression: one source buffer, independent stb decode, and
// JPEG header checks. A different file hash is not a quality regression.
#include "output.hpp"
#include "platform.hpp"
#include "image_io.hpp"
#include "tiff_ifd.hpp"
#include "stb_image.h"
#include "stb_image_write.h"
#include <jpeglib.h>
#include <lcms2.h>
#include <zlib.h>
#include <avif/avif.h>
#include <jxl/decode.h>
#include <OpenEXR/ImfBytesAttribute.h>
#include <OpenEXR/ImfChannelList.h>
#include <OpenEXR/ImfFrameBuffer.h>
#include <OpenEXR/ImfHeader.h>
#include <OpenEXR/ImfInputFile.h>
#include <OpenEXR/ImfStandardAttributes.h>
#include <webp/decode.h>
#include <webp/mux.h>
#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdlib>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <memory>
#include <stdexcept>
#include <string_view>
#include <vector>

static void require(bool yes, const char* message) { if (!yes) throw std::runtime_error(message); }
static void stb_sink(void* p, void* d, int n) {
    auto& out = *static_cast<std::vector<uint8_t>*>(p);
    out.insert(out.end(), static_cast<uint8_t*>(d), static_cast<uint8_t*>(d) + n);
}
static std::vector<uint8_t> decode(const std::vector<uint8_t>& bytes, int w, int h) {
    int dw, dh, n;
    auto* p = stbi_load_from_memory(bytes.data(), int(bytes.size()), &dw, &dh, &n, 3);
    require(p && dw == w && dh == h, "image decode/dimensions");
    std::vector<uint8_t> out(p, p + size_t(w) * h * 3); stbi_image_free(p); return out;
}
static double psnr(const std::vector<uint8_t>& a, const std::vector<uint8_t>& b) {
    double mse = 0;
    for (size_t i = 0; i < a.size(); ++i) { const double d = double(a[i]) - b[i]; mse += d * d; }
    return mse ? 10 * std::log10(255.0 * 255 * a.size() / mse) : 100;
}
static std::vector<uint8_t> decode_jpeg(const std::vector<uint8_t>& bytes) {
    jpeg_decompress_struct c{}; jpeg_error_mgr e{}; c.err = jpeg_std_error(&e);
    jpeg_create_decompress(&c); jpeg_mem_src(&c, bytes.data(), bytes.size());
    jpeg_read_header(&c, TRUE); c.out_color_space = JCS_RGB; c.dct_method = JDCT_ISLOW;
    jpeg_start_decompress(&c); std::vector<uint8_t> out(size_t(c.output_width) * c.output_height * 3);
    while (c.output_scanline < c.output_height) {
        JSAMPROW row = out.data() + size_t(c.output_scanline) * c.output_width * 3;
        jpeg_read_scanlines(&c, &row, 1);
    }
    jpeg_finish_decompress(&c); jpeg_destroy_decompress(&c); return out;
}
// Per-channel luminance/contrast/structure over non-overlapping 8x8 windows.
static double ssim(const std::vector<uint8_t>& a, const std::vector<uint8_t>& b, int w, int h) {
    double total = 0; size_t count = 0;
    for (int y = 0; y + 8 <= h; y += 8) for (int x = 0; x + 8 <= w; x += 8) for (int c = 0; c < 3; ++c) {
        double ma = 0, mb = 0, aa = 0, bb = 0, ab = 0;
        for (int yy = 0; yy < 8; ++yy) for (int xx = 0; xx < 8; ++xx) {
            const size_t i = (size_t(y + yy) * w + x + xx) * 3 + c;
            const double av = a[i], bv = b[i]; ma += av; mb += bv; aa += av * av; bb += bv * bv; ab += av * bv;
        }
        ma /= 64; mb /= 64; aa = aa / 64 - ma * ma; bb = bb / 64 - mb * mb; ab = ab / 64 - ma * mb;
        total += ((2 * ma * mb + 6.5025) * (2 * ab + 58.5225)) /
                 ((ma * ma + mb * mb + 6.5025) * (aa + bb + 58.5225)); ++count;
    }
    return total / count;
}
struct Header { std::array<unsigned, 128> quant{}; int sample_h, sample_v; std::vector<uint8_t> icc, exif; };
static Header header(const std::vector<uint8_t>& bytes) {
    jpeg_decompress_struct c{}; jpeg_error_mgr e{}; c.err = jpeg_std_error(&e);
    jpeg_create_decompress(&c); jpeg_mem_src(&c, bytes.data(), bytes.size());
    jpeg_save_markers(&c, JPEG_APP0 + 1, 65535); jpeg_save_markers(&c, JPEG_APP0 + 2, 65535);
    jpeg_read_header(&c, TRUE); Header h;
    for (int q = 0; q < 2; ++q) for (int k = 0; k < 64; ++k) h.quant[q * 64 + k] = c.quant_tbl_ptrs[q]->quantval[k];
    h.sample_h = c.comp_info[0].h_samp_factor; h.sample_v = c.comp_info[0].v_samp_factor;
    for (auto* m = c.marker_list; m; m = m->next) {
        if (m->marker == JPEG_APP0 + 1 && m->data_length >= 6 && !std::memcmp(m->data, "Exif\0\0", 6))
            h.exif.assign(m->data + 6, m->data + m->data_length);
    }
    JOCTET* profile = nullptr; unsigned len = 0;
    if (jpeg_read_icc_profile(&c, &profile, &len)) { h.icc.assign(profile, profile + len); free(profile); }
    jpeg_destroy_decompress(&c); return h;
}
static uint32_t be(const uint8_t* p) { return uint32_t(p[0]) << 24 | uint32_t(p[1]) << 16 | uint32_t(p[2]) << 8 | p[3]; }
static void png_metadata(const std::vector<uint8_t>& bytes, const std::vector<uint8_t>& icc, const std::vector<uint8_t>& exif) {
    bool seen_i = false, seen_e = false;
    for (size_t p = 8; p + 12 <= bytes.size();) {
        const size_t n = be(bytes.data() + p); require(p + n + 12 <= bytes.size(), "PNG chunk bounds");
        const auto* data = bytes.data() + p + 8;
        if (!std::memcmp(bytes.data() + p + 4, "iCCP", 4)) {
            size_t z = 0; while (z < n && data[z]) ++z;
            require(z + 2 < n && data[z + 1] == 0, "PNG ICC compression");
            std::vector<uint8_t> restored(icc.size()); uLongf size = restored.size();
            require(uncompress(restored.data(), &size, data + z + 2, n - z - 2) == Z_OK && size == icc.size() && restored == icc, "PNG ICC exact"); seen_i = true;
        }
        if (!std::memcmp(bytes.data() + p + 4, "eXIf", 4)) { require(std::vector<uint8_t>(data, data + n) == exif, "PNG EXIF exact"); seen_e = true; }
        p += n + 12;
    }
    require(seen_i && seen_e, "PNG metadata absent");
}

static void png16_roundtrip(const std::filesystem::path& dir, const std::vector<uint8_t>& icc,
                            const spkhost::Exif& exif) {
    const int w = 17, h = 11;
    std::vector<uint8_t> rgb(size_t(w) * h * 6), alpha(size_t(w) * h);
    for (size_t i = 0; i < rgb.size() / 2; ++i) {
        const uint16_t code = uint16_t(i * 1193 + 7);
        rgb[2 * i] = uint8_t(code);
        rgb[2 * i + 1] = uint8_t(code >> 8);
    }
    for (size_t i = 0; i < alpha.size(); ++i) alpha[i] = uint8_t(i * 29);
    for (bool transparent : {false, true}) {
        std::vector<uint8_t> png, streamed;
        std::string error;
        const uint8_t* coverage = transparent ? alpha.data() : nullptr;
        require(spkhost::encode_png16(rgb.data(), w, h, icc, png, error, &exif, coverage), error.c_str());
        require(png.size() > 26 && !std::memcmp(png.data(), "\x89PNG\r\n\x1a\n", 8) &&
                    png[24] == 16 && png[25] == (transparent ? 6 : 2), "PNG16 magic/depth/channels");
        png_metadata(png, icc, spkhost::exif_block(exif, w, h));
        const auto path = dir / "stream16.png";
        auto* f = spkhost::open_file(path, "wb");
        require(f, "open PNG16 fixture");
        const bool encoded = spkhost::encode_png16_file(f, rgb.data(), w, h, icc, error, &exif, coverage);
        require(std::fclose(f) == 0 && encoded, "stream PNG16");
        require(spkhost::read_file(path, streamed, error) && streamed == png, "PNG16 streaming differs");

        int width = 0, height = 0, channels = 0;
        std::unique_ptr<stbi_us, decltype(&stbi_image_free)> decoded(
            stbi_load_16_from_memory(png.data(), int(png.size()), &width, &height, &channels, 0), stbi_image_free);
        require(decoded && width == w && height == h && channels == (transparent ? 4 : 3), "PNG16 decode/dimensions");
        for (size_t p = 0; p < alpha.size(); ++p) {
            for (size_t c = 0; c < 3; ++c) {
                const size_t i = 2 * (p * 3 + c);
                require(decoded.get()[p * channels + c] == uint16_t(rgb[i] | (rgb[i + 1] << 8)), "PNG16 RGB code changed");
            }
            if (transparent) require(decoded.get()[p * 4 + 3] == uint16_t(alpha[p]) * 257, "PNG16 alpha code changed");
        }
    }
}

static void exr_roundtrip(const std::filesystem::path& dir, const std::filesystem::path& resources,
                          const std::string& space, const spkhost::Exif& exif) {
    const uint32_t w = 13, h = 11;
    std::vector<float> rgb(size_t(w) * h * 3), restored(rgb.size());
    for (size_t i = 0; i < rgb.size(); ++i) rgb[i] = float(int(i % 193) - 45) / 17.0f;
    spkhost::ExrColor color;
    std::string error;
    require(spkhost::exr_color_for(space, resources, color, error), "OpenEXR color encoding");
    const auto path = dir / "linear.exr";
    auto* file = spkhost::open_file(path, "wb");
    require(file, "OpenEXR output file");
    const bool encoded = spkhost::encode_exr_file(file, rgb.data(), w, h, color, error, &exif);
    require(std::fclose(file) == 0 && encoded, "OpenEXR write failed");

    std::vector<uint8_t> bytes;
    require(spkhost::read_file(path, bytes, error) && bytes.size() > 8 &&
            !std::memcmp(bytes.data(), "\x76\x2f\x31\x01", 4), "OpenEXR magic");
    Imf::InputFile decoder(spkhost::path_utf8(path).c_str());
    const auto& header = decoder.header();
    const auto& range = header.dataWindow();
    require(range.min.x == 0 && range.min.y == 0 && range.max.x == int(w - 1) && range.max.y == int(h - 1),
            "OpenEXR dimensions");
    require(Imf::hasChromaticities(header) && header.compression() == Imf::ZIP_COMPRESSION, "OpenEXR color metadata or compression");
    const auto& xy = Imf::chromaticities(header);
    require(xy.red.x == color.xy[0] && xy.green.y == color.xy[3] && xy.blue.x == color.xy[4] &&
            xy.white.x == color.xy[6] && xy.white.y == color.xy[7], "OpenEXR chromaticities drift");
    const auto* icc = header.findTypedAttribute<Imf::BytesAttribute>("iccProfile");
    const auto* camera = header.findTypedAttribute<Imf::BytesAttribute>("exif");
    require(icc && icc->size() == color.icc.size() && std::equal(color.icc.begin(), color.icc.end(), &icc->data()[0]),
            "OpenEXR ICC changed");
    auto profile = cmsOpenProfileFromMem(color.icc.data(), cmsUInt32Number(color.icc.size()));
    require(profile, "OpenEXR ICC unreadable");
    const auto* trc = static_cast<const cmsToneCurve*>(cmsReadTag(profile, cmsSigRedTRCTag));
    const bool linear_icc = trc && cmsIsToneCurveLinear(trc);
    cmsCloseProfile(profile);
    require(linear_icc, "OpenEXR ICC transfer must be linear");
    const auto expected_exif = spkhost::exif_block(exif, w, h);
    require(camera && camera->size() == expected_exif.size() &&
            std::equal(expected_exif.begin(), expected_exif.end(), &camera->data()[0]), "OpenEXR EXIF changed");
    Imf::FrameBuffer frame;
    const char* names[] = {"R", "G", "B"};
    for (size_t c = 0; c < 3; ++c) {
        const auto* channel = header.channels().findChannel(names[c]);
        require(channel && channel->type == Imf::FLOAT, "OpenEXR must have 32-bit float RGB channels");
        frame.insert(names[c], Imf::Slice(Imf::FLOAT, reinterpret_cast<char*>(restored.data() + c),
                                          3 * sizeof(float), size_t(w) * 3 * sizeof(float)));
    }
    decoder.setFrameBuffer(frame);
    decoder.readPixels(0, int(h) - 1);
    require(restored == rgb, "OpenEXR roundtrip clipped or quantized signed and over-white float samples");
}

static void jxl_roundtrip(const std::vector<uint8_t>& icc, const spkhost::Exif& exif) {
    const uint32_t w = 27, h = 15;
    std::vector<uint8_t> rgb(size_t(w) * h * 6), alpha(size_t(w) * h);
    for (size_t i = 0; i < rgb.size() / 2; ++i) {
        const uint16_t code = uint16_t(i * 1939 + 5);
        rgb[i * 2] = uint8_t(code);
        rgb[i * 2 + 1] = uint8_t(code >> 8);
    }
    for (size_t i = 0; i < alpha.size(); ++i) alpha[i] = uint8_t(i * 23);
    const auto expected_exif = spkhost::exif_block(exif, w, h);
    for (bool transparent : {false, true}) {
        std::vector<uint8_t> bytes;
        std::string error;
        const bool encoded = spkhost::encode_jxl(rgb.data(), w, h, icc, bytes, error, &exif,
                transparent ? alpha.data() : nullptr);
        require(encoded, error.c_str());
        require(JxlSignatureCheck(bytes.data(), bytes.size()) == JXL_SIG_CONTAINER, "JPEG XL box signature");
        bool exif_found = false;
        auto be32 = [](const uint8_t* p) {
            return (uint32_t(p[0]) << 24) | (uint32_t(p[1]) << 16) | (uint32_t(p[2]) << 8) | p[3];
        };
        for (size_t p = 0; p + 8 <= bytes.size();) {
            const uint32_t n = be32(bytes.data() + p);
            if (n == 0) break;
            require(n >= 8 && n <= bytes.size() - p, "JPEG XL invalid box size");
            if (std::memcmp(bytes.data() + p + 4, "Exif", 4) == 0) {
                require(n == 12 + expected_exif.size() && be32(bytes.data() + p + 8) == 0 &&
                        std::equal(expected_exif.begin(), expected_exif.end(), bytes.data() + p + 12),
                        "JPEG XL raw EXIF changed");
                exif_found = true;
            }
            p += n;
        }
        require(exif_found, "JPEG XL EXIF box absent");
        const auto decoder = std::unique_ptr<JxlDecoder, decltype(&JxlDecoderDestroy)>(
            JxlDecoderCreate(nullptr), JxlDecoderDestroy);
        require(bool(decoder), "JPEG XL decoder allocation");
        const int events = JXL_DEC_BASIC_INFO | JXL_DEC_COLOR_ENCODING | JXL_DEC_FULL_IMAGE;
        require(JxlDecoderSubscribeEvents(decoder.get(), events) == JXL_DEC_SUCCESS &&
                JxlDecoderSetInput(decoder.get(), bytes.data(), bytes.size()) == JXL_DEC_SUCCESS, "JPEG XL reader setup");
        JxlDecoderCloseInput(decoder.get());
        require(JxlDecoderProcessInput(decoder.get()) == JXL_DEC_BASIC_INFO, "JPEG XL basic info missing");
        JxlBasicInfo info{};
        require(JxlDecoderGetBasicInfo(decoder.get(), &info) == JXL_DEC_SUCCESS &&
                info.xsize == w && info.ysize == h && info.bits_per_sample == 16 &&
                info.exponent_bits_per_sample == 0 && info.alpha_bits == (transparent ? 16u : 0u),
                "JPEG XL bit depth, size or alpha changed");
        require(JxlDecoderProcessInput(decoder.get()) == JXL_DEC_COLOR_ENCODING, "JPEG XL ICC missing");
        size_t n = 0;
        require(JxlDecoderGetICCProfileSize(decoder.get(), JXL_COLOR_PROFILE_TARGET_DATA, &n) == JXL_DEC_SUCCESS && n == icc.size(),
                "JPEG XL ICC length changed");
        std::vector<uint8_t> profile(n);
        require(JxlDecoderGetColorAsICCProfile(decoder.get(), JXL_COLOR_PROFILE_TARGET_DATA, profile.data(), profile.size())
                == JXL_DEC_SUCCESS && profile == icc, "JPEG XL ICC changed");
        const JxlPixelFormat format{transparent ? 4u : 3u, JXL_TYPE_UINT16, JXL_LITTLE_ENDIAN, 0};
        require(JxlDecoderProcessInput(decoder.get()) == JXL_DEC_NEED_IMAGE_OUT_BUFFER &&
                JxlDecoderImageOutBufferSize(decoder.get(), &format, &n) == JXL_DEC_SUCCESS, "JPEG XL reader output size");
        std::vector<uint8_t> pixels(n);
        require(JxlDecoderSetImageOutBuffer(decoder.get(), &format, pixels.data(), pixels.size()) == JXL_DEC_SUCCESS &&
                JxlDecoderProcessInput(decoder.get()) == JXL_DEC_FULL_IMAGE, "JPEG XL readback failed");
        const size_t stride = transparent ? 8 : 6;
        require(n == size_t(w)*h*stride, "JPEG XL output dimensions");
        for (size_t i = 0; i < alpha.size(); ++i) {
            require(std::equal(rgb.data() + i * 6, rgb.data() + i * 6 + 6, pixels.data() + i * stride), "JPEG XL RGB changed");
            if (transparent)
                require(pixels[i * stride + 6] == alpha[i] && pixels[i * stride + 7] == alpha[i], "JPEG XL alpha changed");
        }
    }
}

static void avif_roundtrip(const std::vector<uint8_t>& icc, const spkhost::Exif& exif) {
    const int w = 29, h = 19;
    std::vector<uint8_t> rgb(size_t(w) * h * 6), alpha(size_t(w) * h);
    for (size_t i = 0; i < rgb.size() / 2; ++i) {
        const uint16_t code = uint16_t(i * 1939 + 5);
        rgb[i * 2] = uint8_t(code);
        rgb[i * 2 + 1] = uint8_t(code >> 8);
    }
    for (size_t i = 0; i < alpha.size(); ++i) alpha[i] = uint8_t(i * 23);
    const auto expected_exif = spkhost::exif_block(exif, w, h);
    for (bool transparent : {false, true}) {
        std::vector<uint8_t> bytes;
        std::string error;
        require(spkhost::encode_avif(rgb.data(), w, h, icc, bytes, error, &exif,
                transparent ? alpha.data() : nullptr), "AVIF encode");
        require(bytes.size() >= 12 && std::memcmp(bytes.data() + 4, "ftypavif", 8) == 0, "AVIF file type box");
        const auto decoder = std::unique_ptr<avifDecoder, decltype(&avifDecoderDestroy)>(
            avifDecoderCreate(), avifDecoderDestroy);
        const auto image = std::unique_ptr<avifImage, decltype(&avifImageDestroy)>(
            avifImageCreateEmpty(), avifImageDestroy);
        require(decoder && image && avifDecoderReadMemory(decoder.get(), image.get(), bytes.data(), bytes.size()) == AVIF_RESULT_OK,
                "AVIF decode");
        require(image->width == w && image->height == h && image->depth == 12 &&
                image->yuvFormat == AVIF_PIXEL_FORMAT_YUV444 && image->yuvRange == AVIF_RANGE_FULL &&
                image->matrixCoefficients == AVIF_MATRIX_COEFFICIENTS_IDENTITY &&
                bool(image->alphaPlane) == transparent, "AVIF depth, matrix, range or alpha changed");
        require(image->icc.size == icc.size() && std::equal(icc.begin(), icc.end(), image->icc.data), "AVIF ICC changed");
        require(image->exif.size == expected_exif.size() &&
                std::equal(expected_exif.begin(), expected_exif.end(), image->exif.data), "AVIF EXIF changed");
        for (uint32_t y = 0; y < h; ++y) {
            const auto* g = reinterpret_cast<const uint16_t*>(image->yuvPlanes[0] + size_t(y) * image->yuvRowBytes[0]);
            const auto* b = reinterpret_cast<const uint16_t*>(image->yuvPlanes[1] + size_t(y) * image->yuvRowBytes[1]);
            const auto* r = reinterpret_cast<const uint16_t*>(image->yuvPlanes[2] + size_t(y) * image->yuvRowBytes[2]);
            for (uint32_t x = 0; x < w; ++x) {
                const size_t p = size_t(y) * w + x;
                const auto expected = [&](size_t c) {
                    const size_t i = p * 6 + c * 2;
                    const uint32_t code = rgb[i] | (uint32_t(rgb[i + 1]) << 8);
                    return (4095u * code + 32767u) / 65535u;
                };
                require(r[x] == expected(0) && g[x] == expected(1) && b[x] == expected(2), "AVIF lossless RGB changed");
                if (transparent) {
                    const auto* a = reinterpret_cast<const uint16_t*>(image->alphaPlane + size_t(y) * image->alphaRowBytes);
                    require(a[x] == (4095u * alpha[p] + 127u) / 255u, "AVIF alpha changed");
                }
            }
        }
    }
}

static void webp_roundtrip(const std::filesystem::path& dir, const std::vector<uint8_t>& icc,
                           const spkhost::Exif& exif) {
    const int w = 23, h = 13;
    std::vector<uint8_t> rgb(size_t(w) * h * 3), alpha(size_t(w) * h);
    for (size_t i = 0; i < rgb.size(); ++i) rgb[i] = uint8_t(i * 113 + 19);
    for (size_t i = 0; i < alpha.size(); ++i) alpha[i] = uint8_t(i * 23);
    for (bool transparent : {false, true}) {
        std::vector<uint8_t> bytes, streamed;
        std::string error;
        const uint8_t* coverage = transparent ? alpha.data() : nullptr;
        require(spkhost::encode_webp(rgb.data(), w, h, icc, bytes, error, &exif, coverage), "WebP encode");
        require(bytes.size() > 12 && !std::memcmp(bytes.data(), "RIFF", 4) &&
                !std::memcmp(bytes.data() + 8, "WEBP", 4), "WebP RIFF signature");
        WebPBitstreamFeatures info{};
        require(WebPGetFeatures(bytes.data(), bytes.size(), &info) == VP8_STATUS_OK &&
                info.width == w && info.height == h && info.format == 2 && bool(info.has_alpha) == transparent,
                "WebP must be 8-bit VP8L with the requested alpha");
        const WebPData data{bytes.data(), bytes.size()};
        const auto mux = std::unique_ptr<WebPMux, decltype(&WebPMuxDelete)>(WebPMuxCreate(&data, 0), WebPMuxDelete);
        require(bool(mux), "WebP container unreadable");
        const auto expected_exif = spkhost::exif_block(exif, w, h);
        for (const auto& [tag, expected] : {std::pair{"ICCP", &icc}, std::pair{"EXIF", &expected_exif}}) {
            WebPData chunk{};
            require(WebPMuxGetChunk(mux.get(), tag, &chunk) == WEBP_MUX_OK &&
                    chunk.size == expected->size() && std::equal(expected->begin(), expected->end(), chunk.bytes),
                    "WebP metadata changed");
        }
        int width = 0, height = 0;
        const auto pixels = std::unique_ptr<uint8_t, decltype(&WebPFree)>(
            WebPDecodeRGBA(bytes.data(), bytes.size(), &width, &height), WebPFree);
        require(pixels && width == w && height == h, "WebP pixel readback failed");
        for (size_t i = 0; i < alpha.size(); ++i) {
            require(std::equal(rgb.data() + i * 3, rgb.data() + i * 3 + 3, pixels.get() + i * 4), "WebP RGB changed");
            require(pixels.get()[i * 4 + 3] == (transparent ? alpha[i] : 255), "WebP alpha changed");
        }
        const auto path = dir / "lossless.webp";
        auto* file = spkhost::open_file(path, "wb");
        require(file, "open WebP regression fixture");
        const bool written = spkhost::encode_webp_file(file, rgb.data(), w, h, icc, error, &exif, coverage);
        require(std::fclose(file) == 0 && written, "WebP file output failed");
        require(spkhost::read_file(path, streamed, error) && streamed == bytes, "WebP file and buffer encodings differ");
    }
    std::vector<uint8_t> invalid;
    std::string error;
    require(!spkhost::encode_webp(rgb.data(), 16384, h, icc, invalid, error), "oversized WebP accepted");
}

static void tiff_contents(const std::vector<uint8_t>& bytes, uint32_t w, uint32_t h, uint32_t bits,
                          const std::vector<uint8_t>& pixels, const std::vector<uint8_t>& icc,
                          const spkhost::Exif& exif) {
    spkhost::TiffBytes t(bytes.data(), bytes.size());
    uint32_t first = 0; spkhost::TiffBytes::Ifd ifd;
    require(t.header(first) && t.little() && t.read_ifd(first, ifd), "TIFF header/IFD unreadable");
    double value = 0;
    require(t.number(ifd, 256, value) && value == w && t.number(ifd, 257, value) && value == h,
            "TIFF dimensions changed");
    require(t.number(ifd, 259, value) && value == 1 && t.number(ifd, 274, value) && value == 1,
            "TIFF compression/orientation changed");
    std::vector<double> depth, offsets, counts;
    require(t.numbers(ifd, 258, depth) && depth == std::vector<double>({double(bits), double(bits), double(bits)}),
            "TIFF sample depths changed");
    require(t.numbers(ifd, 273, offsets) && t.numbers(ifd, 279, counts) && offsets.size() == counts.size(),
            "TIFF strips unreadable");
    require(!offsets.empty() && (pixels.size() <= (1u << 20) || offsets.size() > 1), "TIFF strip coverage");
    std::vector<uint8_t> restored;
    for (size_t strip = 0; strip < offsets.size(); ++strip) {
        const size_t at = size_t(offsets[strip]), count = size_t(counts[strip]);
        require(t.in_range(at, count), "TIFF strip bounds");
        restored.insert(restored.end(), bytes.begin() + at, bytes.begin() + at + count);
    }
    require(restored == pixels, "TIFF decoded sample bytes differ");
    std::vector<uint8_t> embedded;
    require(t.bytes(ifd, 34675, embedded) && embedded == icc, "TIFF ICC changed");
    std::string text;
    require(t.text(ifd, 271, text) && text == exif.make && t.text(ifd, 272, text) && text == exif.model,
            "TIFF camera metadata changed");
    require(t.number(ifd, 34665, value), "TIFF EXIF absent");
    spkhost::TiffBytes::Ifd e;
    require(t.read_ifd(uint32_t(value), e), "TIFF EXIF unreadable");
    require(t.number(e, 0xA002, value) && value == w && t.number(e, 0xA003, value) && value == h,
            "TIFF EXIF dimensions changed");
    require(t.text(e, 0x9003, text) && text == exif.datetime_original, "TIFF timestamp changed");
}

static void tiff_streaming(const std::filesystem::path& dir, const std::vector<uint8_t>& icc,
                           const spkhost::Exif& exif) {
    // Includes a single pixel, odd row widths and several 1 MiB strips. Vary
    // both bytes of 16-bit samples so a byte-order bug cannot look correct.
    for (const auto dims : {std::array<uint32_t, 2>{1, 1}, {17, 9}, {1025, 513}}) {
        const auto w = dims[0], h = dims[1];
        std::vector<uint16_t> rgb16(size_t(w) * h * 3);
        std::vector<uint8_t> rgb8(rgb16.size()), little16(rgb16.size() * 2);
        for (size_t i = 0; i < rgb16.size(); ++i) {
            rgb16[i] = uint16_t(i * 257 + (i >> 5) * 997);
            rgb8[i] = uint8_t(rgb16[i] >> 8);
            little16[i * 2] = uint8_t(rgb16[i]); little16[i * 2 + 1] = uint8_t(rgb16[i] >> 8);
        }
        for (uint32_t bits : {8, 16}) {
            const void* rgb = bits == 8 ? static_cast<const void*>(rgb8.data()) : rgb16.data();
            std::vector<uint8_t> expected, streamed;
            std::string error;
            require(spkhost::encode_tiff(rgb, w, h, bits, icc, expected, error, &exif), error.c_str());
            const auto path = dir / "stream.tiff";
            auto* f = spkhost::open_file(path, "wb"); require(f, "open TIFF fixture");
            const bool ok = spkhost::encode_tiff_file(f, rgb, w, h, bits, icc, error, &exif);
            const bool closed = !std::fclose(f);
            require(ok && closed, "TIFF streaming write/close");
            require(spkhost::read_file(path, streamed, error) && streamed == expected, "TIFF streaming bytes differ");
            tiff_contents(streamed, w, h, bits, bits == 8 ? rgb8 : little16, icc, exif);
        }
    }
    uint16_t pixel[] = {1, 32768, 65535};
    std::string error;
    std::vector<uint8_t> out;
    require(!spkhost::encode_tiff(nullptr, 1, 1, 16, {}, out, error), "null TIFF pixels accepted");
    require(!spkhost::encode_tiff(pixel, 0, 1, 16, {}, out, error), "zero-width TIFF accepted");
    require(!spkhost::encode_tiff(pixel, UINT32_MAX, UINT32_MAX, 16, {}, out, error), "overflow TIFF accepted");
    require(!spkhost::encode_tiff_file(nullptr, pixel, 1, 1, 16, {}, error), "null TIFF file accepted");
    auto* readonly = spkhost::open_file(dir / "stream.tiff", "rb"); require(readonly, "readonly TIFF fixture");
    const bool wrote = spkhost::encode_tiff_file(readonly, pixel, 1, 1, 16, {}, error);
    std::fclose(readonly);
    require(!wrote && !error.empty(), "TIFF write failure hidden");

    const auto failed = dir / "failed-stream.tiff";
    require(!spkhost::write_file_atomic(failed, [&](std::FILE* f, std::string& why) {
        if (!spkhost::encode_tiff_file(f, pixel, 1, 1, 16, {}, why)) return false;
        why = "injected failure before commit";
        return false;
    }, false, error), "failed TIFF committed");
    require(!std::filesystem::exists(failed), "failed TIFF destination exists");
    for (const auto& entry : std::filesystem::directory_iterator(dir))
        require(entry.path().filename().string().find(".failed-stream.tiff.partial-") != 0,
                "failed TIFF temporary file leaked");
}


// Independent string-table TIFF LZW reader, deliberately unlike the encoder's
// prefix/byte hash. Reads through EOI, including width changes at the last code.
static std::vector<uint8_t> unlzw(const uint8_t* data, size_t bytes) {
    std::vector<std::vector<uint8_t>> table(4096);
    size_t bit = 0; unsigned width = 9, next = 258; int previous = -1;
    std::vector<uint8_t> result;
    auto clear = [&] { for (unsigned i = 0; i < 256; ++i) table[i] = {uint8_t(i)}; width = 9; next = 258; previous = -1; };
    clear(); bool ended = false;
    while (bit + width <= bytes * 8) {
        unsigned code = 0;
        for (unsigned i = 0; i < width; ++i, ++bit) code = (code << 1) | ((data[bit / 8] >> (7 - bit % 8)) & 1);
        if (code == 256) { clear(); continue; }
        if (code == 257) { ended = true; break; }
        std::vector<uint8_t> word;
        if (code < next) word = table[code];
        else if (code == next && previous >= 0) { word = table[previous]; word.push_back(word.front()); }
        else throw std::runtime_error("invalid TIFF LZW code");
        require(!word.empty(), "empty LZW word");
        result.insert(result.end(), word.begin(), word.end());
        if (previous >= 0 && next < 4096) { table[next] = table[previous]; table[next++].push_back(word.front()); }
        previous = int(code);
        if (next == (1u << width) - 1 && width < 12) ++width;
    }
    require(ended, "TIFF LZW EOI missing"); return result;
}
static std::vector<uint8_t> page_pixels(spkhost::TiffBytes& t, const spkhost::TiffBytes::Ifd& page,
                                         const std::vector<uint8_t>& bytes) {
    double compression = 0; std::vector<double> offsets, counts;
    require(t.number(page, 259, compression) && t.numbers(page, 273, offsets) && t.numbers(page, 279, counts) && offsets.size() == counts.size(), "TIFF strip layout");
    std::vector<uint8_t> out;
    for (size_t i = 0; i < offsets.size(); ++i) {
        const size_t at = size_t(offsets[i]), n = size_t(counts[i]);
        require(at <= bytes.size() && n <= bytes.size() - at, "TIFF strip bounds");
        auto strip = compression == 5 ? unlzw(bytes.data() + at, n) : std::vector<uint8_t>(bytes.begin() + at, bytes.begin() + at + n);
        out.insert(out.end(), strip.begin(), strip.end());
    }
    return out;
}
static void tiff_options(const std::filesystem::path& dir, const std::vector<uint8_t>& icc, const spkhost::Exif& exif) {
    std::vector<std::array<uint32_t,2>> sizes;
    for (uint32_t w = 1; w < 180; ++w) sizes.push_back({w,1});
    sizes.push_back({1025,513}); sizes.push_back({2051,17});
    uint32_t state = 0x52a8e921;
    for (const auto size : sizes) for (uint32_t bits : {8,16}) {
        const auto w = size[0], h = size[1];
        std::vector<uint16_t> rgb16(size_t(w)*h*3); std::vector<uint8_t> rgb8(rgb16.size()), expected(rgb16.size()*(bits/8));
        for (size_t i = 0; i < rgb16.size(); ++i) {
            state ^= state << 13; state ^= state >> 17; state ^= state << 5;
            rgb16[i] = uint16_t(state); rgb8[i] = uint8_t(state);
            if (bits == 8) expected[i] = rgb8[i];
            else { expected[2*i] = uint8_t(rgb16[i]); expected[2*i+1] = uint8_t(rgb16[i] >> 8); }
        }
        const bool preview = w == 1 || h > 1;
        auto* file = spkhost::open_file(dir/"options.tif", "wb"); require(file, "TIFF option fixture open"); std::string error;
        require(spkhost::encode_tiff_file(file,bits == 8 ? static_cast<const void*>(rgb8.data()) : rgb16.data(),w,h,bits,icc,{true,preview},error,&exif),error.c_str());
        require(!fclose(file), "TIFF option close");
        std::vector<uint8_t> bytes; require(spkhost::read_file(dir/"options.tif",bytes,error),error.c_str());
        spkhost::TiffBytes t(bytes.data(),bytes.size()); uint32_t first=0,next=0; spkhost::TiffBytes::Ifd page;
        require(t.header(first)&&t.read_ifd(first,page,&next),"LZW TIFF IFD");
        require(page_pixels(t,page,bytes)==expected,"LZW decoded pixels changed");
        require(bool(next)==preview,"TIFF preview policy");
        if (preview) {
            require(!(next&1)&&t.read_ifd(next,page),"TIFF preview IFD alignment"); double pw=0,ph=0,reduced=0;
            require(t.number(page,256,pw)&&t.number(page,257,ph)&&t.number(page,254,reduced)&&reduced==1,"TIFF preview tags");
            require(std::max(pw,ph)==std::min(2048u,std::max(w,h)),"TIFF preview dimensions");
            const auto small=page_pixels(t,page,bytes); require(small.size()==size_t(pw*ph)*3,"TIFF preview byte count");
            if(w<=2048) for(size_t i=0;i<small.size();++i) require(small[i] == (bits==8 ? rgb8[i] : uint8_t(std::lround(rgb16[i]/257.))),"TIFF same-size preview quantization");
            std::vector<uint8_t> profile;require(t.bytes(page,34675,profile)&&profile==icc,"TIFF preview ICC differs from file");
        }
    }
    auto* readonly=spkhost::open_file(dir/"options.tif","rb");require(readonly,"LZW readonly fixture");
    const uint8_t pixel[]={0,128,255};std::string error;
    require(!spkhost::encode_tiff_file(readonly,pixel,1,1,8,icc,{true,true},error),"LZW write failure hidden");fclose(readonly);
    std::puts("TIFF LZW: code-width boundaries, resets, odd widths, multiple strips, exact 8/16-bit pixels and preview pages passed");
}
static void extra_exif(spkhost::Exif& output) {
    spkhost::Metadata meta;
    const uint8_t program[]={0,3}, focal[]={0,85}, bias[]={255,255,255,253,0,0,0,2}, zero[]={0,0,0,0,0,0,0,1};
    spkhost::capture_exif_value(meta,0x8822,3,1,false,program,sizeof(program));
    spkhost::capture_exif_value(meta,0xA405,3,1,false,focal,sizeof(focal));
    spkhost::capture_exif_value(meta,0x9204,10,1,false,zero,sizeof(zero));
    require(meta.exposure_bias_ev && *meta.exposure_bias_ev==0,"zero exposure compensation lost");
    spkhost::capture_exif_value(meta,0x9204,10,1,false,bias,sizeof(bias));
    const uint8_t shutter[]={0,0,0,1,0,0,0,125};
    spkhost::capture_exif_value(meta,0x829A,5,1,false,shutter,sizeof(shutter));
    const uint8_t date[]="2026:10:18 12:34:56";
    spkhost::capture_exif_value(meta,0x9004,2,sizeof(date),true,date,sizeof(date));
    require(meta.exposure_program==3&&meta.focal_35mm==85&&meta.exposure_bias_ev==-1.5,"extra EXIF values/endian");
    const auto count=meta.extra_exif.size();
    spkhost::capture_exif_value(meta,0x927C,7,sizeof(date),true,date,sizeof(date));
    spkhost::capture_exif_value(meta,0x9204,10,UINT32_MAX,true,bias,sizeof(bias));
    require(meta.extra_exif.size()==count,"unsafe/malformed EXIF retained");
    output.extra=meta.extra_exif;output.exposure_program=meta.exposure_program;output.focal_35mm=meta.focal_35mm;output.exposure_bias_ev=meta.exposure_bias_ev;
    const auto block=spkhost::exif_block(output,17,9);spkhost::TiffBytes t(block.data(),block.size());uint32_t first=0;
    spkhost::Metadata restored;require(t.header(first),"EXIF block header");spkhost::read_exif_metadata(t,first,restored);
    require(restored.extra_exif.size()>=meta.extra_exif.size(),"EXIF fields missing after serialization");
    for(const auto& [tag,value]:meta.extra_exif) {const auto& actual=restored.extra_exif.at(tag);require(actual.type==value.type&&actual.count==value.count&&actual.bytes==value.bytes,"EXIF exact type/count/bytes changed");}
    require(restored.exposure_bias_ev==-1.5&&restored.focal_35mm==85&&restored.exposure_program==3,"EXIF public fields changed");
}
static void cineon_tiff(const std::filesystem::path& dir) {
    std::string error;const spkhost::Exif exif{};
    const uint16_t raw[]={0,95,65535,1234,4567,8910,32768,51700,32000,64,128,256,32,16,8,65000,0,42};
    const uint8_t preview[]={12,34,56,78,90,123};const std::vector<uint8_t> icc={1,2,3,4,5};
    auto* file=spkhost::open_file(dir/"cineon.tif","wb");require(file,"Cineon fixture open");
    require(spkhost::encode_cineon_file(file,raw,3,2,preview,2,1,icc,error,&exif),error.c_str());require(!fclose(file),"Cineon fixture close");
    std::vector<uint8_t> bytes;require(spkhost::read_file(dir/"cineon.tif",bytes,error),error.c_str());
    spkhost::TiffBytes tiff(bytes.data(),bytes.size());uint32_t first=0,next=0;spkhost::TiffBytes::Ifd a,b,metadata;
    require(tiff.header(first)&&tiff.read_ifd(first,a,&next)&&next&&tiff.read_ifd(next,b),"Cineon second IFD missing");
    require(!a.contains(34675)&&b.contains(34675),"Cineon primary must be untagged; preview must carry its own ICC");
    double pos=0,count=0,tag=0;tiff.number(a,273,pos);tiff.number(a,279,count);
    require(count==sizeof(raw)&&std::memcmp(bytes.data()+size_t(pos),raw,sizeof(raw))==0,"Cineon codes changed");
    require(tiff.number(a,34665,pos)&&tiff.read_ifd(uint32_t(pos),metadata)&&tiff.number(metadata,0xA001,tag)&&tag==65535,"Cineon EXIF is not uncalibrated");
    require(tiff.number(b,254,tag)&&tag==1,"Cineon second page is not reduced image");
    tiff.number(b,273,pos);tiff.number(b,279,count);require(count==sizeof(preview)&&std::memcmp(bytes.data()+size_t(pos),preview,sizeof(preview))==0,"Cineon preview pixels changed");
    std::vector<uint8_t> profile;require(tiff.bytes(b,34675,profile)&&profile==icc,"Cineon preview ICC changed");
    file=spkhost::open_file(dir/"cineon.tif","rb");require(file,"Cineon read-only fixture");
    require(!spkhost::encode_cineon_file(file,raw,3,2,preview,2,1,icc,error,&exif),"Cineon write failure hidden");fclose(file);
    require(!spkhost::encode_cineon_file(nullptr,raw,3,2,preview,2,1,icc,error),"Cineon null file accepted");
}

static void jpeg_thumbnail_scale(const std::filesystem::path& dir) {
    require(spkhost::jpeg_thumbnail_scale_denom(7008, 4672, 320) == 8, "embedded preview uses 1/8");
    require(spkhost::jpeg_thumbnail_scale_denom(7008, 4672, 900) == 4, "1/8 is too small, so 1/4");
    require(spkhost::jpeg_thumbnail_scale_denom(7008, 4672, 2000) == 2, "half scale");
    require(spkhost::jpeg_thumbnail_scale_denom(7008, 4672, 4000) == 1, "half would undershoot");
    require(spkhost::jpeg_thumbnail_scale_denom(640, 480, 0) == 1, "no target keeps full resolution");

    constexpr int w = 640, h = 480;
    std::vector<uint8_t> rgb(size_t(w) * h * 3);
    for (int y = 0; y < h; ++y) for (int x = 0; x < w; ++x) for (int c = 0; c < 3; ++c)
        rgb[(size_t(y) * w + x) * 3 + c] = uint8_t(std::clamp(int(30 + 180.0 * x / (w - 1) + 20.0 * y / (h - 1) + 8 * c), 0, 255));
    std::string error;
    std::vector<uint8_t> encoded;
    require(spkhost::encode_jpeg(rgb.data(), w, h, 90, {}, encoded, error), error.c_str());
    const auto path = dir / "thumb-scale.jpg";
    require(spkhost::write_file_atomic(path, encoded, true, error), error.c_str());
    auto draw = [&](const char* mode) {
        spkhost::set_env("SPEKTRALAB_THUMB_JPEG", mode);
        spkhost::Rgba8 out;
        std::string source;
        require(spkhost::thumbnail(path, 40, out, source, error), error.c_str());
        require(out.width == 40 && out.height == 30, "thumbnail is fitted to the long edge");
        require(source == "decode", "jpeg thumbnail source");
        return out;
    };
    const auto scaled = draw("scaled");
    const auto full = draw("full");
    const auto stb = draw("stb");
    spkhost::set_env("SPEKTRALAB_THUMB_JPEG", "scaled");
    double scaled_full = 0, scaled_stb = 0;
    for (size_t i = 0; i < scaled.rgba.size(); ++i) {
        scaled_full += std::abs(int(scaled.rgba[i]) - int(full.rgba[i]));
        scaled_stb += std::abs(int(scaled.rgba[i]) - int(stb.rgba[i]));
    }
    scaled_full /= double(scaled.rgba.size());
    scaled_stb /= double(stb.rgba.size());
    std::printf("jpeg thumbnail MAD scaled-vs-full %.3f, scaled-vs-stb %.3f\n", scaled_full, scaled_stb);
    require(scaled_full < 6.0, "scaled libjpeg thumbnail diverged from a full libjpeg decode");
    require(scaled_stb < 12.0, "scaled libjpeg thumbnail diverged from stb");
}

static void monitor_icc_reference(const std::filesystem::path& resources) {
    using Pixel = std::array<float, 3>;
    using Profile = std::unique_ptr<void, decltype(&cmsCloseProfile)>;
    std::vector<uint8_t> srgb, p3;
    std::string error;
    require(spkhost::icc_for("sRGB", resources, srgb, error), error.c_str());
    require(spkhost::icc_for("Display P3", resources, p3, error), error.c_str());
    Profile source(cmsOpenProfileFromMem(srgb.data(), cmsUInt32Number(srgb.size())), cmsCloseProfile);
    Profile monitor(cmsOpenProfileFromMem(p3.data(), cmsUInt32Number(p3.size())), cmsCloseProfile);
    require(source && monitor, "Cannot open the reference ICC profiles");
    std::unique_ptr<void, decltype(&cmsDeleteTransform)> transform(
        cmsCreateTransform(source.get(), TYPE_RGB_FLT, monitor.get(), TYPE_RGB_FLT, INTENT_RELATIVE_COLORIMETRIC,
                           cmsFLAGS_NOOPTIMIZE), cmsDeleteTransform);
    require(bool(transform), "Cannot build the reference display ICC transform");

    constexpr int edge = 33;
    std::vector<Pixel> input(edge * edge * edge), lut(input.size());
    const auto index = [](int r, int g, int b) { return (r * edge + g) * edge + b; };
    for (int r = 0; r < edge; ++r) for (int g = 0; g < edge; ++g) for (int b = 0; b < edge; ++b) {
        input[index(r, g, b)] = {float(r) / (edge - 1), float(g) / (edge - 1), float(b) / (edge - 1)};
    }
    cmsDoTransform(transform.get(), input.data(), lut.data(), cmsUInt32Number(input.size()));
    // Independent reference: IEC sRGB EOTF, D65 sRGB -> Display P3
    // primary matrix, then the shared IEC transfer curve.
    constexpr double matrix[3][3] = {{.8224619687,.1775380313,0}, {.0331941989,.9668058011,0},
                                   {.0170826307,.0723974407,.9105199286}};
    const auto linear = [](float x) { return x <= .04045 ? double(x) / 12.92 : std::pow((x + .055) / 1.055, 2.4); };
    const auto encode = [](double x) { return x <= .0031308 ? 12.92 * x : 1.055 * std::pow(x, 1 / 2.4) - .055; };
    double max_analytic = 0;
    for (size_t i = 0; i < input.size(); ++i) {
        const auto [r, g, b] = input[i];
        for (int c = 0; c < 3; ++c) {
            const double expected = encode(matrix[c][0] * linear(r) + matrix[c][1] * linear(g) + matrix[c][2] * linear(b));
            max_analytic = std::max(max_analytic, std::fabs(lut[i][c] - expected));
        }
    }
    double max_interpolation = 0;
    std::vector<Pixel> samples(input.size()), direct(input.size());
    for (size_t i = 0; i < input.size(); ++i) for (int c = 0; c < 3; ++c) {
        samples[i][c] = std::min(1.f, input[i][c] + (0.19f + 0.23f * c) / (edge - 1));
    }
    cmsDoTransform(transform.get(), samples.data(), direct.data(), cmsUInt32Number(samples.size()));
    for (size_t i = 0; i < samples.size(); ++i) {
        std::array<int, 3> base{};
        Pixel weight{};
        for (int c = 0; c < 3; ++c) {
            const float coordinate = samples[i][c] * (edge - 1);
            base[c] = std::min(edge - 2, int(coordinate));
            weight[c] = coordinate - base[c];
        }
        Pixel mixed{};
        for (int r = 0; r < 2; ++r) for (int g = 0; g < 2; ++g) for (int b = 0; b < 2; ++b) {
            const auto& cell = lut[index(base[0] + r, base[1] + g, base[2] + b)];
            const float w = (r ? weight[0] : 1.f - weight[0]) * (g ? weight[1] : 1.f - weight[1]) *
                            (b ? weight[2] : 1.f - weight[2]);
            for (int c = 0; c < 3; ++c) mixed[c] += w * cell[c];
        }
        for (int c = 0; c < 3; ++c) max_interpolation = std::max(max_interpolation, double(std::fabs(mixed[c] - direct[i][c])));
    }
    const auto red = lut[index(edge - 1, 0, 0)];
    std::printf("sRGB -> Display P3 ICC red %.7f %.7f %.7f, max analytic %.7f, max 33^3 interpolation %.7f\n",
                red[0], red[1], red[2], max_analytic, max_interpolation);
    require(max_analytic < 0.0003 && max_interpolation < 0.0025, "Display ICC reference exceeds the sample tolerance");
}

int main(int argc, char** argv) {
    try {
        require(argc >= 3 && argc <= 5, "usage: spk_host_codecs resources output-directory [benchmark PNG [quality|0=PNG]]");
        if (argc == 3 && std::string_view(argv[2]) == "--monitor-icc") {
            monitor_icc_reference(spkhost::utf8_path(argv[1]));
            return 0;
        }
        const auto dir = spkhost::utf8_path(argv[2]); std::filesystem::create_directories(dir);
        if (argc >= 4) {
            std::string error; std::vector<uint8_t> input, icc;
            require(spkhost::read_file(spkhost::utf8_path(argv[3]), input, error), error.c_str());
            int w, h, channels; auto* pixels = stbi_load_from_memory(input.data(), int(input.size()), &w, &h, &channels, 3);
            require(pixels, "benchmark input decode");
            const std::vector<uint8_t> rgb(pixels, pixels + size_t(w) * h * 3); stbi_image_free(pixels);
            require(spkhost::icc_for("sRGB", spkhost::utf8_path(argv[1]), icc, error), error.c_str());
            using Clock = std::chrono::steady_clock;
            for (int quality : {0, 92, 100}) for (int repeat = 0; repeat < 3; ++repeat) {
                if (argc == 5 && quality != std::atoi(argv[4])) continue;
                std::vector<uint8_t> old, now; double times[2]{};
                for (int step = 0; step < 2; ++step) {
                    const int variant = (step + repeat) % 2; const auto started = Clock::now();
                    if (!variant) {
                        if (!quality) require(stbi_write_png_to_func(stb_sink, &old, w, h, 3, rgb.data(), w * 3), "baseline PNG");
                        else require(stbi_write_jpg_to_func(stb_sink, &old, w, h, 3, rgb.data(), quality), "baseline JPEG");
                    } else {
                        if (!quality) require(spkhost::encode_png8(rgb.data(), w, h, icc, now, error), error.c_str());
                        else require(spkhost::encode_jpeg(rgb.data(), w, h, quality, icc, now, error), error.c_str());
                    }
                    times[variant] = std::chrono::duration<double, std::milli>(Clock::now() - started).count();
                }
                if (!quality) require(decode(now, w, h) == rgb, "full-size PNG pixels differ");
                std::printf("BENCH %dx%d Q%d repeat%d old_ms=%.3f new_ms=%.3f old_bytes=%zu new_bytes=%zu\n", w, h, quality, repeat, times[0], times[1], old.size(), now.size());
                if (quality && repeat == 0) {
                    const auto a = decode(old, w, h), b = decode(now, w, h);
                    std::printf("QUALITY Q%d PSNR %.6f -> %.6f SSIM %.7f -> %.7f\n", quality, psnr(rgb, a), psnr(rgb, b), ssim(rgb, a, w, h), ssim(rgb, b, w, h));
                }
            }
            return 0;
        }
        require(spkhost::output_encode_lut_self_check(), "encode LUT disagrees with lround(cctf_encode)");
        cineon_tiff(dir);
        jpeg_thumbnail_scale(dir);
        constexpr int w = 513, h = 259;
        std::vector<uint8_t> rgb(size_t(w) * h * 3);
        uint32_t rng = 71;
        for (int y = 0; y < h; ++y) for (int x = 0; x < w; ++x) for (int c = 0; c < 3; ++c) {
            rng = rng * 1664525 + 1013904223;
            const int noise = int(rng >> 27) - 16;
            const double v = 25 + 170.0 * x / (w - 1) + 30 * std::sin(double(y + c * 25) / 25) + noise;
            rgb[(size_t(y) * w + x) * 3 + c] = uint8_t(std::clamp(int(v), 0, 255));
        }
        spkhost::Exif exif; exif.make = "Codec regression"; exif.model = "Owned fixture"; exif.iso = 100; exif.shutter_s = 0.01;
        exif.datetime_original = "2026:10:12 12:00:00";
        extra_exif(exif);
        const auto expected_exif = spkhost::exif_block(exif, w, h);
        std::string error;
        for (const std::string space : {"sRGB", "Display P3", "ProPhoto RGB", "Adobe RGB (1998)", "ITU-R BT.2020"}) {
            std::vector<uint8_t> icc, png;
            require(spkhost::icc_for(space, spkhost::utf8_path(argv[1]), icc, error), error.c_str());
            if (space == "Adobe RGB (1998)" || space == "ITU-R BT.2020") {
                spkhost::RgbSpace decoded;
                require(spkhost::parse_icc(icc, decoded, error), error.c_str());
                const double white[] = {0.3457 / 0.3585, 1, (1 - 0.3457 - 0.3585) / 0.3585};
                for (int c = 0; c < 3; ++c) {
                    require(std::fabs(decoded.to_xyz_d50[c*3] + decoded.to_xyz_d50[c*3+1] + decoded.to_xyz_d50[c*3+2] - white[c]) < 5e-5, "ICC D50 whitepoint mismatch");
                    for (int k = 0; k <= 512; ++k) {
                        const double code = double(k) / 512;
                        const double expected = space == "Adobe RGB (1998)" ? std::pow(code, 563.0/256)
                            : code < 1.099*std::pow(.018,.45)-.099 ? code/4.5 : std::pow((code+.099)/1.099,1/.45);
                        require(std::fabs(decoded.trc[c].decode(code)-expected) < 3e-5, "ICC curve differs from file encoding");
                    }
                }
            }
            require(spkhost::encode_png8(rgb.data(), w, h, icc, png, error, &exif), error.c_str());
            require(decode(png, w, h) == rgb, "PNG decoded pixels differ"); png_metadata(png, icc, expected_exif);
            auto* f = spkhost::open_file(dir / "stream.png", "wb"); require(f, "open PNG fixture");
            require(spkhost::encode_png8_file(f, rgb.data(), w, h, icc, error, &exif), error.c_str()); require(!fclose(f), "PNG close");
            std::vector<uint8_t> streamed; require(spkhost::read_file(dir / "stream.png", streamed, error) && streamed == png, "PNG streaming differs");
            png16_roundtrip(dir, icc, exif);
            webp_roundtrip(dir, icc, exif);
            avif_roundtrip(icc, exif);
            jxl_roundtrip(icc, exif);
            exr_roundtrip(dir, spkhost::utf8_path(argv[1]), space, exif);
            tiff_streaming(dir, icc, exif);
            tiff_options(dir, icc, exif);
            for (int q : {50, 80, 90, 91, 95, 96, 97, 98, 99, 100}) {
                std::vector<uint8_t> old, now;
                require(stbi_write_jpg_to_func(stb_sink, &old, w, h, 3, rgb.data(), q), "baseline JPEG");
                require(spkhost::encode_jpeg(rgb.data(), w, h, q, icc, now, error, &exif), error.c_str());
                const auto a = header(old), b = header(now);
                require(a.quant == b.quant && a.sample_h == b.sample_h && a.sample_v == b.sample_v, "JPEG quantization/subsampling changed");
                require(b.icc == icc && b.exif == expected_exif, "JPEG metadata changed");
                const auto d0 = decode(old, w, h), d1 = decode(now, w, h);
                const double p0 = psnr(rgb, d0), p1 = psnr(rgb, d1), s0 = ssim(rgb, d0, w, h), s1 = ssim(rgb, d1, w, h);
                std::printf("%s Q%d PSNR %.5f -> %.5f SSIM %.6f -> %.6f\n", space.c_str(), q, p0, p1, s0, s1);
                const auto j0 = decode_jpeg(old), j1 = decode_jpeg(now);
                std::printf("libjpeg decoder PSNR %.5f -> %.5f SSIM %.6f -> %.6f\n", psnr(rgb, j0), psnr(rgb, j1), ssim(rgb, j0, w, h), ssim(rgb, j1, w, h));
                require(p1 >= p0 - 0.1 && s1 >= s0 - 0.001, "JPEG quality regression");
                if (q >= 96) require(d0 == d1, "high-quality JPEG pixels changed");
                f = spkhost::open_file(dir / "stream.jpg", "wb"); require(f, "open JPEG fixture");
                require(spkhost::encode_jpeg_file(f, rgb.data(), w, h, q, icc, error, &exif), error.c_str()); require(!fclose(f), "JPEG close");
                require(spkhost::read_file(dir / "stream.jpg", streamed, error) && streamed == now, "JPEG streaming differs");
            }
        }
        std::vector<uint8_t> out;
        require(!spkhost::encode_png8(nullptr, 0, h, {}, out, error), "invalid PNG accepted");
        require(!spkhost::encode_jpeg(rgb.data(), 100000, h, 90, {}, out, error), "invalid JPEG accepted");
        auto* readonly = spkhost::open_file(dir / "stream.png", "rb"); require(readonly, "readonly fixture");
        require(!spkhost::encode_png8_file(readonly, rgb.data(), w, h, {}, error), "PNG write failure hidden");
        fclose(readonly);
        for (int q : {95, 100}) {
            readonly = spkhost::open_file(dir / "stream.jpg", "rb"); require(readonly, "readonly fixture");
            require(!spkhost::encode_jpeg_file(readonly, rgb.data(), w, h, q, {}, error), "JPEG write failure hidden");
            fclose(readonly);
        }
        std::puts("Codec pixel/metadata/quality/streaming/error tests passed"); return 0;
    } catch (const std::exception& e) { std::fprintf(stderr, "%s\n", e.what()); return 1; }
}
