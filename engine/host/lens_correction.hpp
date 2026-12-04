#pragma once
#include "image_io.hpp"
#include <array>
#include <cstdint>

namespace spkhost {
// Configure once before decoding. Only the shipped database is loaded.
void lens_database(const std::filesystem::path& directory);
LensCorrectionInfo inspect_lens(const Probe& probe);
// Operates before upload, in sensor coordinates even on oriented images.
// At most one extra float RGB image, plus bounded row buffers per worker.
bool correct_lens(FloatImage& image, Probe& probe, std::string& error);

// Dependency-free GPU lens correction parameter payload populated from the
// native lens database + EXIF/RAW metadata without pulling lens_db.hpp into main.cpp.
struct GpuLensParams {
    int orientation = 1;
    uint32_t dist_model = 0;
    uint32_t tca_model = 0;
    uint32_t vig_model = 0;
    float norm_scale = 1.0f;
    float norm_unscale = 1.0f;
    float center_x = 0.0f;
    float center_y = 0.0f;
    float inv_scale = 1.0f;
    std::array<float, 5> dist_terms{};
    std::array<float, 12> tca_terms{};
    std::array<float, 3> vig_terms{};
    std::array<float, 9> to_camera{1, 0, 0, 0, 1, 0, 0, 0, 1};
    std::array<float, 9> to_working{1, 0, 0, 0, 1, 0, 0, 0, 1};
};

struct GpuLensPlan {
    GpuLensParams params;
    LensCorrectionInfo info;
};

bool prepare_lens_gpu(const Probe& probe, const spk::io::RawMetadata* raw_meta,
                      GpuLensPlan& out, std::string& error);
}
