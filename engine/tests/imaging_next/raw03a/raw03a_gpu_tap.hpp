// RAW-03A out-of-tree stage tap (GPU readback part).
//
// Copied by raw03a/instrument.py into a fresh source copy only. The probe
// never changes arithmetic: it only reads existing buffers after their
// dispatch and writes private local files when RAW03A_STAGE_DIR is set.
#pragma once

#include "../io/raw03a_tap.hpp"

#include "gpu/gpu.hpp"
#include "image.hpp"

#include <sstream>
#include <string>
#include <vector>

namespace raw03a {

inline bool dump_buffer(spk::gpu::Gpu* gpu, spk::gpu::Buffer* buffer, std::size_t bytes,
                        const char* stage, const char* ext, const std::string& extra,
                        std::string& error) {
    if (stage_dir().empty()) return true;
    if (!gpu || !buffer) {
        error = std::string("raw03a: null buffer for ") + stage;
        return false;
    }
    std::vector<unsigned char> host(bytes);
    if (!gpu->read(buffer, 0, host.data(), bytes, error)) return false;
    if (!write_bytes(stage, ext, host.data(), bytes, error)) return false;
    std::ostringstream meta;
    meta << "{\"stage\":\"" << stage << "\",\"bytes\":" << bytes;
    if (!extra.empty()) meta << "," << extra;
    meta << "}";
    return write_text(stage, meta.str(), error);
}

inline bool dump_image(spk::gpu::Gpu* gpu, const spk::Image& image, const char* stage,
                       const std::string& extra, std::string& error) {
    if (stage_dir().empty()) return true;
    if (!image.valid()) {
        error = std::string("raw03a: invalid image for ") + stage;
        return false;
    }
    std::ostringstream more;
    more << "\"w\":" << image.w << ",\"h\":" << image.h << ",\"c\":" << image.c;
    if (!extra.empty()) more << "," << extra;
    return dump_buffer(gpu, image.buf.get(), image.bytes(), stage, "f32", more.str(), error);
}

inline bool dump_packed(spk::gpu::Gpu* gpu, spk::gpu::Buffer* packed, std::size_t bytes,
                        uint32_t w, uint32_t h, uint32_t channels, uint32_t bits,
                        uint32_t encode_mode, const std::string& target,
                        const std::string& prepack_stage,
                        std::string& error) {
    if (stage_dir().empty()) return true;
    if (!gpu || !packed) {
        error = "raw03a: null packed buffer";
        return false;
    }
    std::vector<unsigned char> host(bytes);
    if (!gpu->read(packed, 0, host.data(), bytes, error)) return false;
    const char* ext = bits == 16 ? "u16" : bits == 8 ? "u8" : "f32";
    if (!write_bytes("packed", ext, host.data(), bytes, error)) return false;
    std::ostringstream meta;
    meta << "{\"stage\":\"packed\",\"w\":" << w << ",\"h\":" << h
         << ",\"channels\":" << channels << ",\"bits\":" << bits
         << ",\"encode_mode\":" << encode_mode << ",\"target\":\"" << target
         << "\",\"prepack_stage\":\"" << prepack_stage
         << "\",\"bytes\":" << bytes << "}";
    return write_text("pack", meta.str(), error);
}

inline bool dump_demosaic(spk::gpu::Gpu* gpu, const spk::Image& rgb,
                          const spk::gpu::BufferRef& flags, uint32_t src_w, uint32_t src_h,
                          int flip, uint32_t cfa_packed, bool headroom, bool rcd,
                          bool half_size, std::string& error) {
    if (stage_dir().empty()) return true;
    if (!rgb.valid() || !flags) {
        error = "raw03a: invalid demosaic stage buffers";
        return false;
    }
    const std::size_t flag_bytes = std::size_t(rgb.w) * rgb.h * sizeof(uint32_t);
    std::ostringstream flag_meta;
    flag_meta << "\"w\":" << rgb.w << ",\"h\":" << rgb.h << ",\"format\":\"u32\"";
    if (!dump_buffer(gpu, flags.get(), flag_bytes, "demosaic_flags", "u32",
                     flag_meta.str(), error)) return false;
    std::ostringstream extra;
    extra << "\"kernel\":\"" << (rcd ? "rcd" : "malvar") << "\""
          << ",\"rcd\":" << (rcd ? "true" : "false")
          << ",\"headroom\":" << (headroom ? "true" : "false")
          << ",\"half_size\":" << (half_size ? "true" : "false")
          << ",\"src_w\":" << src_w << ",\"src_h\":" << src_h
          << ",\"flip\":" << flip << ",\"cfa_packed\":" << cfa_packed;
    return dump_image(gpu, rgb, "demosaic", extra.str(), error);
}

// Sequential CFA recovery tap for RCD's highlight reconstruction strip.
struct HighlightTap {
    std::FILE* file = nullptr;
    bool active = false;
    uint32_t w = 0, h = 0;
    bool headroom = false, can_recover = false, guided = false, has_recovered = false;
    uint32_t rows_written = 0;

    ~HighlightTap() {
        if (file) std::fclose(file);
    }

    bool begin(uint32_t width, uint32_t height, bool hr, bool can, bool guide,
               bool has, std::string& error) {
        w = width;
        h = height;
        headroom = hr;
        can_recover = can;
        guided = guide;
        has_recovered = has;
        if (stage_dir().empty()) return true;
        if (w == 0 || h == 0) {
            error = "raw03a: empty highlight dimensions";
            return false;
        }
        if (has && can) {
            const std::string path = stage_path("highlight", "f32");
            file = std::fopen(path.c_str(), "wb");
            if (!file) {
                error = "raw03a: cannot create highlight stage file";
                return false;
            }
            active = true;
        }
        return true;
    }

    bool rows(spk::gpu::Gpu* gpu, const spk::gpu::BufferRef& recovered,
              uint32_t recovered_start_plus_one, uint32_t start, uint32_t end,
              std::string& error) {
        if (!active || !recovered) return true;
        if (recovered_start_plus_one == 0 || end <= start) return true;
        const uint32_t first = recovered_start_plus_one - 1u;
        if (first >= h || start < first || end > h) {
            error = "raw03a: highlight rows out of range";
            return false;
        }
        const uint64_t samples64 = uint64_t(end - start) * w;
        const uint64_t offset_bytes = uint64_t(start - first) * w * sizeof(float);
        if (samples64 > std::size_t(-1) / sizeof(float) ||
            offset_bytes + samples64 * sizeof(float) > uint64_t(w) * h * sizeof(float)) {
            error = "raw03a: highlight read out of bounds";
            return false;
        }
        if (rows_written + (end - start) > h) {
            error = "raw03a: highlight rows overlap";
            return false;
        }
        const std::size_t samples = std::size_t(samples64);
        std::vector<float> host(samples);
        const std::size_t offset = std::size_t(offset_bytes);
        if (!gpu->read(recovered.get(), offset, host.data(), samples * sizeof(float), error))
            return false;
        if (std::fwrite(host.data(), sizeof(float), samples, file) != samples) {
            error = "raw03a: highlight stage write failed";
            return false;
        }
        rows_written += end - start;
        return true;
    }

    bool finish(std::string& error) {
        if (stage_dir().empty()) return true;
        if (file) {
            const bool closed = std::fclose(file) == 0;
            file = nullptr;
            if (!closed) {
                error = "raw03a: highlight stage close failed";
                return false;
            }
        }
        if (active && rows_written != h) {
            error = "raw03a: highlight rows incomplete";
            return false;
        }
        std::ostringstream meta;
        meta << "{\"stage\":\"highlight\",\"applied\":" << (active ? "true" : "false")
             << ",\"w\":" << w << ",\"h\":" << h
             << ",\"headroom\":" << (headroom ? "true" : "false")
             << ",\"can_recover\":" << (can_recover ? "true" : "false")
             << ",\"guided\":" << (guided ? "true" : "false")
             << ",\"recovered_buffer\":" << (has_recovered ? "true" : "false")
             << ",\"rows_written\":" << rows_written
             << ",\"bytes\":" << (active ? std::size_t(w) * h * sizeof(float) : 0u) << "}";
        return write_text("highlight", meta.str(), error);
    }
};

}  // namespace raw03a
