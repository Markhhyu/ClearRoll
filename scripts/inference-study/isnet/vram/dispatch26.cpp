// Offline recorder. Link the original blur.cpp and numeric.cpp, no GPU driver.
// Only buffer lifetimes and dispatch arguments exist. No image or pixel storage.
#include "pipeline/blur.hpp"

#include <algorithm>
#include <iostream>
#include <stdexcept>

namespace spk::gpu {
struct Buffer {
    size_t bytes;
    int refs;
};

struct Recorder final : Gpu {
    size_t plane = 0, live = 0, peak = 0, local = 0, barriers = 0;
    std::vector<std::string> calls;
    std::vector<bool> inplace;
    std::vector<size_t> heights;

    BufferRef alloc(size_t size, std::string&) override {
        if (size == plane) {
            peak = std::max(peak, ++live);
            local = std::max(local, live);
            heights.push_back(live);
        }
        return {this, new Buffer{size, 1}};
    }
    BufferRef alloc_zeroed(size_t n, std::string& e) override { return alloc(n, e); }
    BufferRef upload(const void*, size_t n, std::string& e) override { return alloc(n, e); }
    BufferRef upload_u32(const uint32_t*, size_t n, std::string& e) override { return alloc(4*n, e); }
    BufferRef upload_f32(const double*, size_t n, std::string& e) override { return alloc(4*n, e); }
    void retain(Buffer* b) override { ++b->refs; }
    void release(Buffer* b) override {
        if (--b->refs == 0) {
            if (b->bytes == plane) --live;
            delete b;
        }
    }
    bool dispatch(const char* kernel, const std::vector<Arg>& args,
                  size_t threads, std::string&) override {
        if (!threads || args.empty() || !args.front().buffer || !args.back().buffer)
            throw std::logic_error("invalid dispatch");
        calls.emplace_back(kernel);
        inplace.push_back(args.front().buffer == args.back().buffer);
        return true;
    }
    bool flush(std::string&) override { ++barriers; return true; }
    size_t size_bytes(Buffer* b) const override { return b->bytes; }
    std::string device_name() const override { return "recorder"; }
    bool check_math_mode(std::string&) override { return false; }
    void begin_frame() override {}
    void end_frame() override {}
    BufferRef alloc_persistent(size_t, std::string&) override { return {}; }
    BufferRef upload_persistent(const void*, size_t, std::string&) override { return {}; }
    BufferRef upload_persistent_f32(const double*, size_t, std::string&) override { return {}; }
    BufferRef upload_persistent_u32(const uint32_t*, size_t, std::string&) override { return {}; }
    BufferRef alloc_file_backed(size_t, std::string&) override { return {}; }
    BufferRef upload_file_backed(const void*, size_t, std::string&) override { return {}; }
    BufferRef borrow(void*, size_t, std::string&) override { return {}; }
    void* contents(Buffer*) override { return nullptr; }
    void* texture(Buffer*, uint32_t, uint32_t, uint32_t, std::string&) override { return nullptr; }
    void release_texture(void*) override {}
    uint32_t texture_row_alignment_px() const override { return 0; }
    uint32_t max_texture_dimension_2d() const override { return 0; }
    PoolStats pool_stats() const override { return {}; }
    size_t trim_pool(size_t) override { return 0; }
    bool take_critical_pressure() override { return false; }
};
}  // namespace spk::gpu

namespace spk {
static void fill3(double* dst, double value) { std::fill_n(dst, 3, value); }
#include <dual26.inc>
}  // namespace spk

int main() {
    for (const auto width : {6000u, 6240u, 6480u, 6562u, 6563u, 6594u, 6708u}) {
        for (bool rotated : {false, true}) {
            spk::gpu::Recorder gpu;
            {
                const unsigned height = (width == 6562 || width == 6563) ? 4374 : (2 * width + 1) / 3;
                spk::Image image;
                image.w = rotated ? height : width;
                image.h = rotated ? width : height;
                gpu.plane = image.bytes();
                std::string error;
                image.buf = gpu.alloc(gpu.plane, error);
                spk::Blur blur(&gpu);
                const double s = 16.0 / (35000.0 / width);
                const spk::Blur::Component component{{1, 1, 1}, {s, s, s}};
                const bool fir = 16 * width < 105000;
                spk::Blur::SweepReport report;
                blur.set_sweep_report(&report);
                spk::Image out;
                if (!blur.mixture(image, {component}, out, error) || !out.valid()
                    || gpu.live != 2 || gpu.peak != (fir ? 4u : 3u) || gpu.barriers != 1
                    || report.launches != (fir ? 0u : 2u) || gpu.calls.size() != 2
                    || gpu.inplace[0] || gpu.inplace[1] == fir
                    || gpu.calls[0] != (fir ? "spk_sep_fir_v_tiled" : "spk_iir_h_tiled")
                    || gpu.calls[1] != (fir ? "spk_sep_fir_h_tiled" : "spk_iir_df_acc"))
                    return 1;
                out.buf.reset();
                gpu.heights = {gpu.live};
                spk::Components both{};
                both.pixel_size_um_ = 35000.0 / width;
                if (!both.run(&gpu, image, out, error) || gpu.peak != (fir ? 8u : 7u)) {
                    std::cerr << width << " peak=" << gpu.peak << " local=" << gpu.local << '\n';
                    return 2;
                }
                std::cout << image.w << 'x' << image.h << ' ' << gpu.calls[0] << ' '
                          << gpu.calls[1] << " dual_planes=" << gpu.peak << '\n';
            }
            if (gpu.live) return 2;
        }
    }
}
