// Native streaming writers. Codec state belongs to each call, so a bounded
// encoder worker may run while the engine renders the next frame.
#include "output.hpp"

#include <algorithm>
#include <array>
#include <csetjmp>
#include <cstring>
#include <limits>
#include <memory>

#include <jpeglib.h>
#include <jerror.h>
#include <png.h>
#include <avif/avif.h>
#include <jxl/encode.h>
#include <webp/encode.h>
#include <webp/mux.h>
#include "stb_image_write.h"

namespace spkhost {
namespace {
struct Sink {
    std::FILE* file = nullptr;
    std::vector<uint8_t>* bytes = nullptr;
    bool write(const void* data, size_t n) noexcept {
        if (file) return std::fwrite(data, 1, n, file) == n;
        try {
            const auto* p = static_cast<const uint8_t*>(data);
            bytes->insert(bytes->end(), p, p + n);
            return true;
        } catch (...) { return false; }
    }
};

// At Q96--100 the old float RGB->YCbCr path preserves fraction bits which
// the native 8-bit JPEG path rounds before its DCT. The measured Q98/Q100
// error exceeded our non-regression gate, so preserve those pixels. Buffer
// stb's tiny entropy writes; this still streams without a full encoded copy.
struct LegacyJpegSink {
    Sink sink; uint8_t buffer[65536]; size_t used = 0, skip = 2; bool failed = false;
    void flush() { if (used && !sink.write(buffer, used)) failed = true; used = 0; }
};
void legacy_jpeg_write(void* context, void* data, int count) {
    auto& s = *static_cast<LegacyJpegSink*>(context);
    if (count == 1 && !s.skip && !s.failed) {
        s.buffer[s.used++] = *static_cast<const uint8_t*>(data);
        if (s.used == sizeof s.buffer) s.flush();
        return;
    }
    const auto* p = static_cast<const uint8_t*>(data);
    size_t n = size_t(count), skip = std::min(s.skip, n); s.skip -= skip; p += skip; n -= skip;
    while (n && !s.failed) {
        const size_t take = std::min(n, sizeof s.buffer - s.used);
        std::memcpy(s.buffer + s.used, p, take); s.used += take; p += take; n -= take;
        if (s.used == sizeof s.buffer) s.flush();
    }
}
bool jpeg_marker(Sink sink, uint8_t marker, const uint8_t* data, size_t size) {
    const uint8_t header[] = {255, marker, uint8_t((size + 2) >> 8), uint8_t(size + 2)};
    return sink.write(header, sizeof header) && sink.write(data, size);
}
bool legacy_jpeg_to(Sink sink, const uint8_t* rgb, uint32_t w, uint32_t h, int quality,
                    const std::vector<uint8_t>& icc, const std::vector<uint8_t>& exif, std::string& error) {
    auto buffered = std::make_unique<LegacyJpegSink>(); buffered->sink = sink;
    const uint8_t soi[] = {255, 216};
    bool ok = sink.write(soi, 2);
    if (!exif.empty() && exif.size() <= 65533) ok = ok && jpeg_marker(sink, 225, exif.data(), exif.size());
    constexpr size_t chunk_size = 65519;
    const size_t chunks = (icc.size() + chunk_size - 1) / chunk_size;
    for (size_t part = 0; part < chunks && ok; ++part) {
        const size_t at = part * chunk_size, n = std::min(chunk_size, icc.size() - at);
        std::vector<uint8_t> chunk{'I','C','C','_','P','R','O','F','I','L','E',0,uint8_t(part + 1),uint8_t(chunks)};
        chunk.insert(chunk.end(), icc.begin() + at, icc.begin() + at + n);
        ok = jpeg_marker(sink, 226, chunk.data(), chunk.size());
    }
    if (!ok) { error = "JPEG output write failed"; return false; }
    ok = stbi_write_jpg_to_func(legacy_jpeg_write, buffered.get(), int(w), int(h), 3, rgb, quality) != 0;
    buffered->flush();
    if (!ok || buffered->failed) { error = "JPEG output write failed"; return false; }
    return true;
}

struct PngState { Sink sink; char error[256]{}; };
void png_failure(png_structp png, png_const_charp message) {
    auto* s = static_cast<PngState*>(png_get_error_ptr(png));
    std::snprintf(s->error, sizeof s->error, "%s", message);
    png_longjmp(png, 1);
}
void png_warning_ignored(png_structp, png_const_charp) {}
void png_write(png_structp png, png_bytep p, png_size_t n) {
    auto* s = static_cast<PngState*>(png_get_io_ptr(png));
    if (!s->sink.write(p, n)) png_error(png, "PNG output write failed");
}
void png_flush(png_structp) {}

bool png_to(Sink sink, const uint8_t* rgb, uint32_t w, uint32_t h, unsigned depth,
            const std::vector<uint8_t>& icc, std::string& error, const Exif* exif,
            const uint8_t* alpha) {
    const size_t sample_bytes = depth / 8;
    const size_t pixel_bytes = sample_bytes * (alpha ? 4 : 3);
    if (!rgb || !w || !h || w > PNG_UINT_31_MAX || h > PNG_UINT_31_MAX ||
        uint64_t(w) * h > std::numeric_limits<size_t>::max() / pixel_bytes ||
        icc.size() > PNG_UINT_31_MAX) {
        error = "invalid PNG image dimensions or profile"; return false;
    }
    // C libraries report errors with longjmp. All C++ owned objects are made
    // before setjmp; callbacks cannot throw through the C codec.
    const auto block = exif ? exif_block(*exif, w, h) : std::vector<uint8_t>{};
    const bool pack_row = alpha || depth == 16;
    std::vector<uint8_t> row(pack_row ? size_t(w) * pixel_bytes : 0);
    auto state = std::make_unique<PngState>();
    state->sink = sink;
    png_structp png = png_create_write_struct(PNG_LIBPNG_VER_STRING, state.get(), png_failure, png_warning_ignored);
    if (!png) { error = "PNG allocation failed"; return false; }
    png_infop info = png_create_info_struct(png);
    if (!info) { png_destroy_write_struct(&png, nullptr); error = "PNG allocation failed"; return false; }
    if (setjmp(png_jmpbuf(png))) {
        error = state->error;
        png_destroy_write_struct(&png, &info);
        return false;
    }
    png_set_write_fn(png, state.get(), png_write, png_flush);
    png_set_IHDR(png, info, w, h, depth, alpha ? PNG_COLOR_TYPE_RGBA : PNG_COLOR_TYPE_RGB, PNG_INTERLACE_NONE,
                 PNG_COMPRESSION_TYPE_DEFAULT, PNG_FILTER_TYPE_DEFAULT);
    png_set_compression_level(png, 3); // lossless, favour interactive export speed
    if (!icc.empty()) png_set_iCCP(png, info, "ICC Profile", PNG_COMPRESSION_TYPE_BASE,
                                   icc.data(), png_uint_32(icc.size()));
    if (!block.empty()) png_set_eXIf_1(png, info, png_uint_32(block.size()), const_cast<png_bytep>(block.data()));
    png_write_info(png, info);
    if (pack_row) {
        for (uint32_t y = 0; y < h; ++y) {
            const uint8_t* src = rgb + size_t(y) * w * 3 * sample_bytes;
            const uint8_t* a = alpha ? alpha + size_t(y) * w : nullptr;
            for (uint32_t x = 0; x < w; ++x) {
                auto* pixel = row.data() + size_t(x) * pixel_bytes;
                const auto* in = src + size_t(x) * 3 * sample_bytes;
                for (size_t c = 0; c < 3; ++c) {
                    for (size_t b = 0; b < sample_bytes; ++b)
                        pixel[c * sample_bytes + b] = in[c * sample_bytes + sample_bytes - 1 - b];
                }
                if (a) std::fill_n(pixel + 3 * sample_bytes, sample_bytes, a[x]);
            }
            png_write_row(png, row.data());
        }
    } else {
        for (uint32_t y = 0; y < h; ++y)
            png_write_row(png, const_cast<png_bytep>(rgb + size_t(y) * w * 3));
    }
    png_write_end(png, info);
    png_destroy_write_struct(&png, &info);
    return true;
}

bool jxl_to(Sink sink, const uint8_t* rgb, uint32_t w, uint32_t h,
            const std::vector<uint8_t>& icc, std::string& error, const Exif* exif,
            const uint8_t* alpha) {
    const size_t stride = alpha ? 8 : 6;
    if (!rgb || !w || !h || uint64_t(w) * h > std::numeric_limits<size_t>::max() / stride) {
        error = "invalid JPEG XL image dimensions";
        return false;
    }
    const auto encoder = std::unique_ptr<JxlEncoder, decltype(&JxlEncoderDestroy)>(
        JxlEncoderCreate(nullptr), JxlEncoderDestroy);
    if (!encoder) { error = "JPEG XL allocation failed"; return false; }
    const auto check = [&](JxlEncoderStatus status) {
        if (status == JXL_ENC_SUCCESS) return true;
        error = "JPEG XL encoding failed (code " + std::to_string(JxlEncoderGetError(encoder.get())) + ")";
        return false;
    };
    JxlBasicInfo image;
    JxlEncoderInitBasicInfo(&image);
    image.xsize = w;
    image.ysize = h;
    image.bits_per_sample = 16;
    image.uses_original_profile = JXL_TRUE;
    if (alpha) {
        image.num_extra_channels = 1;
        image.alpha_bits = 16;
    }
    if (!check(JxlEncoderUseContainer(encoder.get(), JXL_TRUE)) ||
        !check(JxlEncoderSetBasicInfo(encoder.get(), &image))) return false;
    if (icc.empty()) {
        JxlColorEncoding color;
        JxlColorEncodingSetToSRGB(&color, JXL_FALSE);
        if (!check(JxlEncoderSetColorEncoding(encoder.get(), &color))) return false;
    } else if (!check(JxlEncoderSetICCProfile(encoder.get(), icc.data(), icc.size()))) return false;
    const int level = JxlEncoderGetRequiredCodestreamLevel(encoder.get());
    if (level < 0 || !check(JxlEncoderSetCodestreamLevel(encoder.get(), level))) {
        if (level < 0) error = "image exceeds JPEG XL codestream limits";
        return false;
    }
    if (exif) {
        const auto tiff = exif_block(*exif, w, h);
        if (!tiff.empty()) {
            // Exif box starts with the relative TIFF header offset (zero).
            std::vector<uint8_t> box(4, 0);
            box.insert(box.end(), tiff.begin(), tiff.end());
            if (!check(JxlEncoderUseBoxes(encoder.get())) ||
                !check(JxlEncoderAddBox(encoder.get(), "Exif", box.data(), box.size(), JXL_FALSE))) return false;
        }
    }
    auto* frame = JxlEncoderFrameSettingsCreate(encoder.get(), nullptr);
    if (!frame || !check(JxlEncoderSetFrameLossless(frame, JXL_TRUE)) ||
        !check(JxlEncoderFrameSettingsSetOption(frame, JXL_ENC_FRAME_SETTING_EFFORT, 3))) {
        if (!frame) error = "JPEG XL frame allocation failed";
        return false;
    }
    if (alpha && !check(JxlEncoderFrameSettingsSetOption(frame, JXL_ENC_FRAME_SETTING_KEEP_INVISIBLE, 1))) return false;
    const size_t count = size_t(w) * h;
    std::vector<uint8_t> rgba;
    if (alpha) {
        rgba.resize(count * stride);
        for (size_t i = 0; i < count; ++i) {
            std::copy_n(rgb + i * 6, 6, rgba.data() + i * stride);
            rgba[i * stride + 6] = rgba[i * stride + 7] = alpha[i];
        }
    }
    const JxlPixelFormat format{alpha ? 4u : 3u, JXL_TYPE_UINT16, JXL_LITTLE_ENDIAN, 0};
    if (!check(JxlEncoderAddImageFrame(frame, &format, alpha ? rgba.data() : rgb, count * stride))) return false;
    JxlEncoderCloseInput(encoder.get());
    std::array<uint8_t, 65536> chunk{};
    JxlEncoderStatus status;
    do {
        uint8_t* next = chunk.data();
        size_t available = chunk.size();
        status = JxlEncoderProcessOutput(encoder.get(), &next, &available);
        if (status != JXL_ENC_NEED_MORE_OUTPUT && !check(status)) return false;
        if (!sink.write(chunk.data(), chunk.size() - available)) { error = "JPEG XL output write failed"; return false; }
    } while (status == JXL_ENC_NEED_MORE_OUTPUT);
    return true;
}

bool avif_to(Sink sink, const uint8_t* rgb, uint32_t w, uint32_t h,
             const std::vector<uint8_t>& icc, std::string& error, const Exif* exif,
             const uint8_t* alpha) {
    if (!rgb || !w || !h || w > 16384u || h > 16384u) {
        error = "AVIF requires image dimensions from 1 to 16384 pixels";
        return false;
    }
    const auto image = std::unique_ptr<avifImage, decltype(&avifImageDestroy)>(
        avifImageCreate(w, h, 12, AVIF_PIXEL_FORMAT_YUV444), avifImageDestroy);
    const auto encoder = std::unique_ptr<avifEncoder, decltype(&avifEncoderDestroy)>(
        avifEncoderCreate(), avifEncoderDestroy);
    if (!image || !encoder) { error = "AVIF allocation failed"; return false; }
    auto check = [&](avifResult result) {
        if (result == AVIF_RESULT_OK) return true;
        error = std::string("AVIF: ") + avifResultToString(result);
        if (encoder->diag.error[0]) error += std::string(": ") + encoder->diag.error;
        return false;
    };

    // Identity matrix and full range store straight RGB in the AV1 GBR
    // plane order. ICC owns the target-space primaries and transfer function.
    image->yuvRange = AVIF_RANGE_FULL;
    image->matrixCoefficients = AVIF_MATRIX_COEFFICIENTS_IDENTITY;
    const auto block = exif ? exif_block(*exif, w, h) : std::vector<uint8_t>{};
    if ((!icc.empty() && !check(avifImageSetProfileICC(image.get(), icc.data(), icc.size()))) ||
        (!block.empty() && !check(avifImageSetMetadataExif(image.get(), block.data(), block.size()))) ||
        !check(avifImageAllocatePlanes(image.get(), alpha ? AVIF_PLANES_ALL : AVIF_PLANES_YUV))) return false;

    for (uint32_t y = 0; y < h; ++y) {
        auto* g = reinterpret_cast<uint16_t*>(image->yuvPlanes[0] + size_t(y) * image->yuvRowBytes[0]);
        auto* b = reinterpret_cast<uint16_t*>(image->yuvPlanes[1] + size_t(y) * image->yuvRowBytes[1]);
        auto* r = reinterpret_cast<uint16_t*>(image->yuvPlanes[2] + size_t(y) * image->yuvRowBytes[2]);
        auto sample = [](const uint8_t* p) {
            const uint32_t code = uint32_t(p[0]) | (uint32_t(p[1]) << 8);
            return uint16_t((code * 4095u + 32767u) / 65535u);
        };
        for (uint32_t x = 0; x < w; ++x) {
            const auto* pixel = rgb + (size_t(y) * w + x) * 6;
            r[x] = sample(pixel);
            g[x] = sample(pixel + 2);
            b[x] = sample(pixel + 4);
        }
        if (alpha) {
            auto* a = reinterpret_cast<uint16_t*>(image->alphaPlane + size_t(y) * image->alphaRowBytes);
            for (uint32_t x = 0; x < w; ++x)
                a[x] = uint16_t((uint32_t(alpha[size_t(y) * w + x]) * 4095u + 127u) / 255u);
        }
    }
    encoder->codecChoice = AVIF_CODEC_CHOICE_AOM;
    encoder->quality = AVIF_QUALITY_LOSSLESS;
    encoder->qualityAlpha = AVIF_QUALITY_LOSSLESS;
    encoder->speed = 8;
    encoder->maxThreads = 2;
    encoder->autoTiling = AVIF_TRUE;
    avifRWData bytes = AVIF_DATA_EMPTY;
    const auto release = std::unique_ptr<avifRWData, decltype(&avifRWDataFree)>(&bytes, avifRWDataFree);
    if (!check(avifEncoderWrite(encoder.get(), image.get(), &bytes))) return false;
    if (sink.write(bytes.data, bytes.size)) return true;
    error = "AVIF output write failed";
    return false;
}

bool webp_to(Sink sink, const uint8_t* rgb, uint32_t w, uint32_t h,
             const std::vector<uint8_t>& icc, std::string& error, const Exif* exif,
             const uint8_t* alpha) {
    if (!rgb || !w || !h || w > WEBP_MAX_DIMENSION || h > WEBP_MAX_DIMENSION) {
        error = "WebP requires image dimensions from 1 to 16383 pixels";
        return false;
    }
    WebPConfig config{};
    WebPPicture picture{};
    if (!WebPConfigInit(&config) || !WebPConfigLosslessPreset(&config, 4) ||
        !WebPPictureInit(&picture)) {
        error = "WebP codec initialization failed";
        return false;
    }
    config.exact = 1; // Preserve RGB even below fully transparent instant-frame corners.
    picture.use_argb = 1;
    picture.width = int(w);
    picture.height = int(h);
    const auto release_picture = std::unique_ptr<WebPPicture, decltype(&WebPPictureFree)>(&picture, WebPPictureFree);
    if (!WebPPictureAlloc(&picture)) {
        error = "WebP pixel allocation failed";
        return false;
    }
    for (uint32_t y = 0; y < h; ++y) {
        auto* dst = picture.argb + size_t(y) * picture.argb_stride;
        for (uint32_t x = 0; x < w; ++x) {
            const size_t p = size_t(y) * w + x;
            const auto* src = rgb + p * 3;
            dst[x] = (uint32_t(alpha ? alpha[p] : 255) << 24) |
                     (uint32_t(src[0]) << 16) | (uint32_t(src[1]) << 8) | uint32_t(src[2]);
        }
    }
    WebPMemoryWriter writer{};
    WebPMemoryWriterInit(&writer);
    const auto release_writer = std::unique_ptr<WebPMemoryWriter, decltype(&WebPMemoryWriterClear)>(&writer, WebPMemoryWriterClear);
    picture.writer = WebPMemoryWrite;
    picture.custom_ptr = &writer;
    if (!WebPEncode(&config, &picture)) {
        error = "WebP compression failed (code " + std::to_string(picture.error_code) + ")";
        return false;
    }

    const WebPData image{writer.mem, writer.size};
    const auto block = exif ? exif_block(*exif, w, h) : std::vector<uint8_t>{};
    if (icc.empty() && block.empty()) {
        if (sink.write(image.bytes, image.size)) return true;
        error = "WebP output write failed";
        return false;
    }
    auto mux = std::unique_ptr<WebPMux, decltype(&WebPMuxDelete)>(WebPMuxNew(), WebPMuxDelete);
    const WebPData profile{icc.data(), icc.size()};
    const WebPData metadata{block.data(), block.size()};
    if (!mux || WebPMuxSetImage(mux.get(), &image, 0) != WEBP_MUX_OK ||
        (!icc.empty() && WebPMuxSetChunk(mux.get(), "ICCP", &profile, 0) != WEBP_MUX_OK) ||
        (!block.empty() && WebPMuxSetChunk(mux.get(), "EXIF", &metadata, 0) != WEBP_MUX_OK)) {
        error = "WebP metadata multiplexing failed";
        return false;
    }
    WebPData file{};
    const auto release_file = std::unique_ptr<WebPData, decltype(&WebPDataClear)>(&file, WebPDataClear);
    if (WebPMuxAssemble(mux.get(), &file) != WEBP_MUX_OK) {
        error = "WebP container assembly failed";
        return false;
    }
    if (sink.write(file.bytes, file.size)) return true;
    error = "WebP output write failed";
    return false;
}

struct JpegError { jpeg_error_mgr base; std::jmp_buf jump; char message[JMSG_LENGTH_MAX]{}; };
void jpeg_failure(j_common_ptr codec) {
    auto* e = reinterpret_cast<JpegError*>(codec->err);
    (*codec->err->format_message)(codec, e->message);
    std::longjmp(e->jump, 1);
}
struct JpegSink { jpeg_destination_mgr base; Sink sink; JOCTET buffer[65536]; };
void jpeg_init(j_compress_ptr c) {
    auto* d = reinterpret_cast<JpegSink*>(c->dest);
    d->base.next_output_byte = d->buffer;
    d->base.free_in_buffer = sizeof d->buffer;
}
boolean jpeg_flush(j_compress_ptr c) {
    auto* d = reinterpret_cast<JpegSink*>(c->dest);
    if (!d->sink.write(d->buffer, sizeof d->buffer)) ERREXIT(c, JERR_FILE_WRITE);
    jpeg_init(c); return TRUE;
}
void jpeg_finish(j_compress_ptr c) {
    auto* d = reinterpret_cast<JpegSink*>(c->dest);
    if (!d->sink.write(d->buffer, sizeof d->buffer - d->base.free_in_buffer)) ERREXIT(c, JERR_FILE_WRITE);
}

bool jpeg_to(Sink sink, const uint8_t* rgb, uint32_t w, uint32_t h, int quality,
             const std::vector<uint8_t>& icc, std::string& error, const Exif* exif) {
    if (!rgb || !w || !h || w > JPEG_MAX_DIMENSION || h > JPEG_MAX_DIMENSION ||
        uint64_t(w) * h * 3 > std::numeric_limits<size_t>::max() || icc.size() > 255u * 65519u) {
        error = "invalid JPEG image dimensions or profile"; return false;
    }
    auto block = exif ? exif_block(*exif, w, h) : std::vector<uint8_t>{};
    if (!block.empty()) block.insert(block.begin(), {'E','x','i','f',0,0});
    quality = std::clamp(quality, 1, 100);
    if (quality >= 96) return legacy_jpeg_to(sink, rgb, w, h, quality, icc, block, error);
    auto codec = std::make_unique<jpeg_compress_struct>();
    auto failures = std::make_unique<JpegError>();
    auto destination = std::make_unique<JpegSink>();
    codec->err = jpeg_std_error(&failures->base);
    failures->base.error_exit = jpeg_failure;
    destination->sink = sink;
    destination->base.init_destination = jpeg_init;
    destination->base.empty_output_buffer = jpeg_flush;
    destination->base.term_destination = jpeg_finish;
    if (setjmp(failures->jump)) {
        error = failures->message;
        jpeg_destroy_compress(codec.get());
        return false;
    }
    jpeg_create_compress(codec.get());
    codec->dest = &destination->base;
    codec->image_width = w; codec->image_height = h;
    codec->input_components = 3; codec->in_color_space = JCS_RGB;
    jpeg_set_defaults(codec.get());
    jpeg_set_quality(codec.get(), quality, TRUE);
    // Match the existing stb quality split; preserving the number alone would
    // silently reduce chroma resolution for the default Q92 and Q100 exports.
    codec->comp_info[0].h_samp_factor = quality <= 90 ? 2 : 1;
    codec->comp_info[0].v_samp_factor = quality <= 90 ? 2 : 1;
    codec->dct_method = JDCT_ISLOW;
    codec->optimize_coding = FALSE;
    jpeg_start_compress(codec.get(), TRUE);
    if (!block.empty() && block.size() <= 65533)
        jpeg_write_marker(codec.get(), JPEG_APP0 + 1, block.data(), unsigned(block.size()));
    if (!icc.empty()) jpeg_write_icc_profile(codec.get(), icc.data(), unsigned(icc.size()));
    while (codec->next_scanline < h) {
        JSAMPROW row = const_cast<JSAMPROW>(rgb + size_t(codec->next_scanline) * w * 3);
        jpeg_write_scanlines(codec.get(), &row, 1);
    }
    jpeg_finish_compress(codec.get());
    jpeg_destroy_compress(codec.get());
    return true;
}
} // namespace

bool encode_png8(const uint8_t* rgb, uint32_t w, uint32_t h, const std::vector<uint8_t>& icc,
                 std::vector<uint8_t>& out, std::string& error, const Exif* exif, const uint8_t* alpha) {
    out.clear(); return png_to({nullptr, &out}, rgb, w, h, 8, icc, error, exif, alpha);
}
bool encode_png16(const uint8_t* rgb, uint32_t w, uint32_t h, const std::vector<uint8_t>& icc,
                  std::vector<uint8_t>& out, std::string& error, const Exif* exif, const uint8_t* alpha) {
    out.clear(); return png_to({nullptr, &out}, rgb, w, h, 16, icc, error, exif, alpha);
}
bool encode_jxl(const uint8_t* rgb, uint32_t w, uint32_t h, const std::vector<uint8_t>& icc,
                std::vector<uint8_t>& out, std::string& error, const Exif* exif, const uint8_t* alpha) {
    out.clear(); return jxl_to({nullptr, &out}, rgb, w, h, icc, error, exif, alpha);
}
bool encode_avif(const uint8_t* rgb, uint32_t w, uint32_t h, const std::vector<uint8_t>& icc,
                 std::vector<uint8_t>& out, std::string& error, const Exif* exif, const uint8_t* alpha) {
    out.clear(); return avif_to({nullptr, &out}, rgb, w, h, icc, error, exif, alpha);
}
bool encode_webp(const uint8_t* rgb, uint32_t w, uint32_t h, const std::vector<uint8_t>& icc,
                 std::vector<uint8_t>& out, std::string& error, const Exif* exif, const uint8_t* alpha) {
    out.clear(); return webp_to({nullptr, &out}, rgb, w, h, icc, error, exif, alpha);
}
bool encode_jpeg(const uint8_t* rgb, uint32_t w, uint32_t h, int quality, const std::vector<uint8_t>& icc,
                 std::vector<uint8_t>& out, std::string& error, const Exif* exif) {
    out.clear(); return jpeg_to({nullptr, &out}, rgb, w, h, quality, icc, error, exif);
}
bool encode_png8_file(std::FILE* f, const uint8_t* rgb, uint32_t w, uint32_t h,
                      const std::vector<uint8_t>& icc, std::string& error, const Exif* exif,
                      const uint8_t* alpha) {
    if (!f) { error = "PNG output file is null"; return false; }
    return png_to({f, nullptr}, rgb, w, h, 8, icc, error, exif, alpha);
}
bool encode_png16_file(std::FILE* f, const uint8_t* rgb, uint32_t w, uint32_t h,
                       const std::vector<uint8_t>& icc, std::string& error, const Exif* exif,
                       const uint8_t* alpha) {
    if (!f) { error = "PNG output file is null"; return false; }
    return png_to({f, nullptr}, rgb, w, h, 16, icc, error, exif, alpha);
}
bool encode_jxl_file(std::FILE* f, const uint8_t* rgb, uint32_t w, uint32_t h,
                     const std::vector<uint8_t>& icc, std::string& error, const Exif* exif,
                     const uint8_t* alpha) {
    if (!f) { error = "JPEG XL output file is null"; return false; }
    return jxl_to({f, nullptr}, rgb, w, h, icc, error, exif, alpha);
}
bool encode_avif_file(std::FILE* f, const uint8_t* rgb, uint32_t w, uint32_t h,
                      const std::vector<uint8_t>& icc, std::string& error, const Exif* exif,
                      const uint8_t* alpha) {
    if (!f) { error = "AVIF output file is null"; return false; }
    return avif_to({f, nullptr}, rgb, w, h, icc, error, exif, alpha);
}
bool encode_webp_file(std::FILE* f, const uint8_t* rgb, uint32_t w, uint32_t h,
                      const std::vector<uint8_t>& icc, std::string& error, const Exif* exif,
                      const uint8_t* alpha) {
    if (!f) { error = "WebP output file is null"; return false; }
    return webp_to({f, nullptr}, rgb, w, h, icc, error, exif, alpha);
}
bool encode_jpeg_file(std::FILE* f, const uint8_t* rgb, uint32_t w, uint32_t h, int quality,
                      const std::vector<uint8_t>& icc, std::string& error, const Exif* exif) {
    if (!f) { error = "JPEG output file is null"; return false; }
    return jpeg_to({f, nullptr}, rgb, w, h, quality, icc, error, exif);
}
} // namespace spkhost
