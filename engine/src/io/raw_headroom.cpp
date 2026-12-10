#include "raw_headroom.hpp"

#include <algorithm>
#include <atomic>
#include <cmath>
#include <limits>
#include <utility>

namespace spk::io::detail {

bool headroom_exposure_restore(const std::array<float, 4>& applied_wb,
                               double& restore, std::string& error) {
    error.clear();
    float minimum = std::numeric_limits<float>::max();
    float maximum = 0.0f;
    for (float value : applied_wb) {
        if (!std::isfinite(value) || value <= 0.0f || value > 1.0f) {
            error = "RAW headroom: invalid max-normalised applied white balance";
            return false;
        }
        minimum = std::min(minimum, value);
        maximum = std::max(maximum, value);
    }
    if (maximum != 1.0f) {
        error = "RAW headroom: applied white balance is not max-normalised";
        return false;
    }
    restore = 1.0 / static_cast<double>(minimum);
    return true;
}

bool convert_camera_rgb_headroom(
    const std::uint16_t* camera, std::size_t camera_pixels,
    std::uint32_t width, std::uint32_t height, int flip,
    const std::array<float, 12>& matrix, double exposure_restore,
    std::vector<float>& rgb, std::uint32_t& output_width,
    std::uint32_t& output_height, std::string& error) {
    error.clear();
    const std::uint64_t pixels = std::uint64_t(width) * height;
    if (!camera || width == 0 || height == 0 || pixels != camera_pixels ||
        pixels > std::numeric_limits<std::size_t>::max() / (3 * sizeof(float)) ||
        pixels > std::numeric_limits<std::size_t>::max() / (4 * sizeof(std::uint16_t)) ||
        flip < 0 || flip > 7) {
        error = "RAW headroom: invalid camera plane bounds or orientation";
        return false;
    }
    if (!std::isfinite(exposure_restore) || exposure_restore < 1.0) {
        error = "RAW headroom: invalid white-balance exposure restoration";
        return false;
    }
    for (float value : matrix) {
        if (!std::isfinite(value)) {
            error = "RAW headroom: non-finite colour matrix";
            return false;
        }
    }
    if (matrix[3] != 0.0f || matrix[7] != 0.0f || matrix[11] != 0.0f) {
        error = "RAW headroom: a fourth colour channel is unsupported";
        return false;
    }

    const std::uint32_t out_width = (flip & 4) ? height : width;
    const std::uint32_t out_height = (flip & 4) ? width : height;
    // P1-9a: a clipped camera channel is reconstructed from the nearest
    // unclipped pixels of the same colour.  The reference is the brightest
    // unclipped channel in the target pixel; neighbours must have both that
    // reference and the clipped channel unclipped, and their median ratio is
    // propagated back.  All-clipped or reference-less pixels are left alone.
    std::vector<float> camera_f(static_cast<std::size_t>(pixels) * 4);
    const std::int64_t pixel_count = static_cast<std::int64_t>(pixels);
#if defined(_OPENMP)
    #pragma omp parallel for schedule(static) if(pixels >= 4096)
#endif
    for (std::int64_t i = 0; i < pixel_count; ++i) {
        const std::size_t idx = static_cast<std::size_t>(i) * 4;
        for (unsigned c = 0; c < 4; ++c) camera_f[idx + c] = camera[idx + c];
    }
    constexpr float kClip = 65535.0f;
    constexpr int kRadius = 2;
    const std::int64_t src_height = static_cast<std::int64_t>(height);
#if defined(_OPENMP)
    #pragma omp parallel for schedule(static) if(pixels >= 4096)
#endif
    for (std::int64_t row_i = 0; row_i < src_height; ++row_i) {
        const std::uint32_t row = static_cast<std::uint32_t>(row_i);
        for (std::uint32_t col = 0; col < width; ++col) {
            const auto* source = camera + (std::size_t(row) * width + col) * 4;
            float* target = camera_f.data() + (std::size_t(row) * width + col) * 4;
            int clipped = 0;
            int reference = -1;
            float reference_value = 0.0f;
            for (int c = 0; c < 3; ++c) {
                if (source[size_t(c)] >= kClip) {
                    ++clipped;
                } else if (source[size_t(c)] > reference_value) {
                    reference_value = source[size_t(c)];
                    reference = c;
                }
            }
            if (clipped == 0 || clipped == 3 || reference < 0 || !(reference_value > 0.0f)) continue;
            for (int c = 0; c < 3; ++c) {
                if (source[size_t(c)] < kClip) continue;
                float ratios[25];
                std::size_t count = 0;
                for (int dy = -kRadius; dy <= kRadius; ++dy) {
                    const int y = int(row) + dy;
                    if (y < 0 || y >= int(height)) continue;
                    for (int dx = -kRadius; dx <= kRadius; ++dx) {
                        if (dx == 0 && dy == 0) continue;
                        const int x = int(col) + dx;
                        if (x < 0 || x >= int(width)) continue;
                        const std::uint16_t* neighbour =
                            camera + (std::size_t(y) * width + std::size_t(x)) * 4;
                        if (neighbour[size_t(c)] >= kClip ||
                            !(neighbour[size_t(reference)] > 0.0f) ||
                            neighbour[size_t(reference)] >= kClip) continue;
                        ratios[count++] = neighbour[size_t(c)] / neighbour[size_t(reference)];
                    }
                }
                if (count == 0) continue;
                float* middle = ratios + count / 2;
                std::nth_element(ratios, middle, ratios + count);
                target[size_t(c)] = reference_value * *middle;
            }
        }
    }

    std::vector<float> converted(static_cast<std::size_t>(pixels) * 3);
    const double output_scale = exposure_restore / 65535.0;
    const std::int64_t dst_height = static_cast<std::int64_t>(out_height);
    std::atomic<bool> non_finite{false};
#if defined(_OPENMP)
    #pragma omp parallel for schedule(static) if(pixels >= 4096)
#endif
    for (std::int64_t row_i = 0; row_i < dst_height; ++row_i) {
        const std::uint32_t row = static_cast<std::uint32_t>(row_i);
        for (std::uint32_t col = 0; col < out_width; ++col) {
            std::uint32_t source_row = (flip & 4) ? col : row;
            std::uint32_t source_col = (flip & 4) ? row : col;
            if (flip & 2) source_row = height - 1 - source_row;
            if (flip & 1) source_col = width - 1 - source_col;
            const auto* pixel = camera_f.data() + (std::size_t(source_row) * width + source_col) * 4;
            auto* destination = converted.data() + (std::size_t(row) * out_width + col) * 3;
            for (unsigned channel = 0; channel < 3; ++channel) {
                const auto* coefficients = matrix.data() + channel * 4;
                // Match LibRaw's float expression before its int/CLIP stage.
                // Deliberately omit both that stage and its output curve.
                const float value = coefficients[0] * pixel[0] +
                                    coefficients[1] * pixel[1] +
                                    coefficients[2] * pixel[2];
                destination[channel] = static_cast<float>(static_cast<double>(value) * output_scale);
                if (!std::isfinite(destination[channel])) {
                    non_finite.store(true, std::memory_order_relaxed);
                }
            }
        }
    }
    if (non_finite.load(std::memory_order_relaxed)) {
        error = "RAW headroom: colour conversion produced a non-finite sample";
        return false;
    }
    rgb = std::move(converted);
    output_width = out_width;
    output_height = out_height;
    return true;
}

}  // namespace spk::io::detail
