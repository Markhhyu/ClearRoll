// RAW-02L. Replay independently indexed observations with the archived H
// diagnostic backend. No camera decoder, table writer, or live product host.
#include "gpu/gpu.hpp"

#include <algorithm>
#include <array>
#include <bit>
#include <cfenv>
#include <cmath>
#include <limits>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
namespace fs = std::filesystem;
using spk::gpu::Arg;
using spk::gpu::Gpu;
using Data = std::vector<float>;
constexpr uint32_t n = 768 * 512, nl = 81, knots = 561, side = 65;
constexpr size_t plane = 3*n, voxels = side*side*side;
static_assert(sizeof(float) == 4 && n >= voxels);

void check(bool ok, const std::string& what) {
    if (!ok) throw std::runtime_error(what);
}
Data load(const fs::path& file, size_t count) {
    check(fs::is_regular_file(file) && fs::file_size(file) == count*sizeof(float), "input length");
    Data result(count);
    std::ifstream stream(file, std::ios::binary);
    check(bool(stream.read(reinterpret_cast<char*>(result.data()), count*sizeof(float))), "short input");
    for (float v : result) check(std::isfinite(v), "nonfinite input");
    return result;
}
void save(const fs::path& file, const Data& data) {
    for (float v : data) check(std::isfinite(v), "nonfinite result");
    check(!fs::exists(file), "existing file");
    std::ofstream out(file, std::ios::binary);
    out.write(reinterpret_cast<const char*>(data.data()), data.size()*sizeof(float));
    out.close();
    check(bool(out), "short write");
}

// These are two fixed hypotheses for the observed FP32 evaluations.
// Use std::fma, with implicit contractions disabled when compiling this file.
void check_order(const fs::path& out, const Data& lut, size_t count, bool legacy) {
    auto paper = load(out/"paper", plane);
    auto diag = load(out/"trace_paper", plane);
    auto regs = load(out/"registers", 5*plane);
    auto mix = [](float a, float b, float t) { return std::fma(a, 1.f-t, b*t); };
    size_t changed = 0;
    for (size_t i = 0; i < count; ++i) {
        std::array<unsigned, 3> low{}, high{};
        std::array<float, 3> f{};
        for (int j = 0; j < 3; ++j) {
            float q = regs[4*plane+3*i+j];
            check(q >= 0 && q <= side-1, "grid domain");
            low[j] = unsigned(q);
            high[j] = std::min(low[j]+1, side-1);
            f[j] = q-float(low[j]);
        }
        for (unsigned ch = 0; ch < 3; ++ch) {
            auto at = [&](unsigned x, unsigned y, unsigned z) {
                return lut[3*((x*side+y)*side+z)+ch];
            };
            auto line = [&](unsigned x, unsigned y) {
                return mix(at(x,y,low[2]), at(x,y,high[2]), f[2]);
            };
            auto slab = [&](unsigned x) { return mix(line(x,low[1]), line(x,high[1]), f[1]); };
            float a = slab(low[0]), b = slab(high[0]);
            float primary = std::fma(b-a, f[0], a), historical = mix(a,b,f[0]);
            const auto bits = [](float x) { return std::bit_cast<uint32_t>(x); };
            check(bits(primary) == bits(paper[3*i+ch]), "unexplained main evaluation");
            check(bits(legacy ? historical : primary) == bits(diag[3*i+ch]),
                  "unexplained diagnostic evaluation");
            changed += bits(historical) != bits(primary);
        }
    }
    std::printf("arithmetic %zu %zu\n", 3*count, changed);
}

template <size_t size>
void record_meta(const fs::path& file, const uint32_t (&values)[size]) {
    check(!fs::exists(file), "duplicate metadata");
    std::ofstream stream(file, std::ios::binary);
    stream.write(reinterpret_cast<const char*>(values), sizeof values);
    stream.close();
    check(bool(stream), "metadata");
}

void measure(Gpu& gpu, const fs::path& input, const fs::path& out, bool trace) {
    std::string err;
    auto upload = [&](const char* name, size_t count) {
        auto data = load(input / name, count);
        auto ref = gpu.upload(data.data(), count*sizeof(float), err);
        check(bool(ref), err);
        return ref;
    };
    auto read = [&](const auto& ref, const char* name, size_t count, size_t start = 0) {
        Data v(count);
        check(gpu.read(ref.get(), start*sizeof(float), v.data(), count*sizeof(float), err), err);
        save(out/name, v);
    };
    const auto lut = load(input/"lut", 3*voxels);
    auto image = gpu.upload_lut_3d(lut.data(), lut.size(), side, err);
    check(image && gpu.is_sampled_lut(image.get()), "binding 9 must be an image");
    const auto negative = upload("negative", plane), chd = upload("chd", 3*nl),
               base = upload("base_di", nl), ixs = upload("ixs", 3*nl),
               x = upload("x", 3*knots), inv = upload("inv", 3*(knots-1)), y = upload("y", 3*knots);
    const auto ep = load(input/"ep", 6), lo = load(input/"lo", 3), span = load(input/"inv_span", 3);
    const uint32_t meta[4] = {n, nl, knots, side};
    record_meta(out/"h_meta", meta);
    const auto paper = gpu.alloc(plane*sizeof(float), err);
    check(bool(paper), err);
    std::vector<Arg> args = {Arg::buf(negative), Arg::buf(chd), Arg::buf(base), Arg::buf(ixs),
        Arg::inline_bytes(ep.data(), 6), Arg::inline_bytes(meta, 4), Arg::buf(x), Arg::buf(inv),
        Arg::buf(y), Arg::buf(image), Arg::inline_bytes(lo.data(), 3),
        Arg::inline_bytes(span.data(), 3), Arg::buf(paper)};
    check(gpu.dispatch("spk_minilab_image", args, n, err) && gpu.node_barrier(err), err);
    read(paper, "paper", plane);
    if (trace) {
        auto diagnostic = gpu.alloc((6*plane+4*voxels)*sizeof(float), err);
        check(bool(diagnostic), err);
        args[12] = Arg::buf(diagnostic);
        check(gpu.dispatch("spk_minilab_trace_image", args, n, err) && gpu.node_barrier(err), err);
        read(diagnostic, "trace_paper", plane);
        read(diagnostic, "registers", 5*plane, plane);
        read(diagnostic, "device", 4*voxels, 6*plane);
    }
    const auto scan_chd = upload("scan_chd", 3*nl), scan_base = upload("scan_base", nl),
               scan_ixs = upload("scan_ixs", 3*nl), scan_ep = upload("scan_ep", 6);
    const auto xyz = gpu.alloc(plane*sizeof(float), err);
    check(bool(xyz), err);
    const uint32_t scan_meta[3] = {n, nl, 1};
    record_meta(out/"scan_meta", scan_meta);
    check(gpu.dispatch("spk_spectral_epilogue", {Arg::buf(paper), Arg::buf(scan_chd),
            Arg::buf(scan_base), Arg::buf(scan_ixs), Arg::buf(scan_ep),
            Arg::inline_bytes(scan_meta, 3), Arg::buf(xyz)}, n, err) && gpu.node_barrier(err), err);
    read(xyz, "xyz", plane);
    check(gpu.flush(err) && !gpu.device_lost(), err);
}
} // namespace

int main(int argc, char** argv) try {
    check(argc == 5, "pass shader directory, input directory, mode and registered count");
    static_assert(std::numeric_limits<float>::is_iec559);
#ifdef __FAST_MATH__
#error "RAW-02L requires strict FP32"
#endif
    check(std::fegetround() == FE_TONEAREST, "rounding mode");
    volatile float a = 1.f + 0x1p-23f, b = 1.f - 0x1p-23f;
    check(a*b-1.f == 0.f && std::fma(float(a), float(b), -1.f) == -0x1p-46f, "FP contract");
    const std::string mode(argv[3]);
    const char* destination = std::getenv("RAW02E_OUT");
    check(destination && std::getenv("ORCA_EXPERIMENT_ACTIVE") &&
          (mode == "trace" || mode == "legacy" || mode == "control"), "missing isolated measurement environment");
    const auto count = std::stoul(argv[4]);
    check(count && count <= n, "bad point count");
    const fs::path out(destination);
    check(fs::is_directory(out) && fs::is_empty(out), "a new empty output directory is required");
    std::string err;
    std::unique_ptr<Gpu> gpu(Gpu::create_vulkan(argv[1], err));
    check(bool(gpu), err);
    check(gpu->check_math_mode(err), err);
    gpu->begin_frame();
    measure(*gpu, argv[2], out, mode != "control");
    gpu->end_frame();
    const auto p = gpu->pool_stats();
    check(!p.pending_bytes && !p.pending_buffers && !p.audit.pending_held &&
          !p.audit.reclaim_while_encoding && !p.audit.over_releases && !p.audit.live_underflows &&
          !gpu->device_lost(), "unsettled GPU state");
    if (mode != "control") check_order(out, load(fs::path(argv[2])/"lut", 3*voxels), count, mode == "legacy");
    std::printf("Vulkan %s %s\n", gpu->vulkan_api_version(), gpu->device_name().c_str());
    std::printf("RAW02L %s %u %zu 0\n", mode.c_str(), n, p.frame_high_water_bytes);
    return 0;
} catch (const std::exception& e) {
    std::fprintf(stderr, "RAW02L: %s\n", e.what());
    return 1;
}
