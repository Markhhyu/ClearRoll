// A small batch of patches through the actual enlarger and paper scan shaders.
// No scene upsampling, second film development, minilab LUT or display grading.
#pragma once

#include <array>
#include <cmath>
#include <fstream>
#include <sstream>
#include <stdexcept>

#include "curves.hpp"
#include "gpu/gpu.hpp"
#include "file_path.hpp"
#include "hanatos.hpp"
#include "printing.hpp"

namespace negative {
using namespace spk;
using Triple = std::array<double, 3>;
using Batch = std::vector<Triple>;

inline void require(bool ok, const std::string& message) {
    if (!ok) throw std::runtime_error(message);
}

inline Json read_json(const std::string& path) {
    std::ifstream input(file_path(path), std::ios::binary);
    require(input.good(), "cannot open " + path);
    std::ostringstream text;
    text << input.rdbuf();
    Json result;
    std::string err;
    require(Json::parse(text.str(), result, err), err);
    return result;
}

struct Printer {
    PrintConstants printer;
    SpectralConstants scan;
    InterpTables curves;
    Mat3 to_rgb;
    Params params;
    Vec lut;
    size_t side = 0;

    Printer(const std::string& res, const Colour& colour, const Blob& blob,
            const std::string& film, const std::string& paper) {
        std::string err;
        const auto filters = read_json(res + "/neutral_print_filters.json");
        require(init_params(res, film, paper, filters, params, err), err);
        const auto& stock = params.film;
        require(filters.at(paper).at(params.enlarger.illuminant).at(film).items().size() == 3,
                "missing neutral filter pack");
        // The engine balances its enlarger using a stock-specific midgrey probe.
        Vec sensitivity;
        require(film_sensitivity(colour, blob, stock, params.camera, sensitivity, err), err);
        require(build_tc_lut(colour, blob, stock, params.settings, params.io.input_gamut_compress,
                             sensitivity, lut, side, err), err);
        require(print_constants(colour, blob, params, lut, side, printer, err), err);
        const auto& print = params.print;
        Vec morphed;
        require(print_curves_morph(print.data.log_exposure, print.data.model,
                                   params.print_render.density_curves_morph,
                                   print.info.is_positive(), morphed, err), err);
        const double one[3] = {1, 1, 1};
        build_interp_tables(print.data.log_exposure, one, morphed, curves);

        Vec light;
        require(standard_illuminant(colour, blob, print.info.viewing_illuminant, light, err), err);
        const auto& cmf = colour.cmfs_1931_2deg();
        double norm = 0;
        for (size_t i = 0; i < light.size(); ++i) norm += light[i] * cmf[3*i + 1];
        prepare_spectral_constants(print.data.channel_density, print.data.base_density,
                                   light, cmf, norm, scan);
        double xy[2];
        illuminant_to_xy(colour, light, xy);
        require(colour.matrix_XYZ_to_RGB("sRGB", xy, "CAT02", to_rgb, err), err);
    }
};

// Same argument layout as Pipeline::node_print_expose_develop and Pipeline::spectral.
// Readback between stages keeps the reference observable for these tiny batches.
inline Batch expose(gpu::Gpu& gpu, const SpectralConstants& sc, const Batch& in,
                    const Printer* enlarger = nullptr) {
    using gpu::Arg;
    std::string err;
    auto upload = [&](const Vec& v) {
        auto b = gpu.upload_f32(v.data(), v.size(), err);
        require(bool(b), err);
        return b;
    };
    Vec flat;
    for (const auto& p : in) flat.insert(flat.end(), p.begin(), p.end());
    auto src = upload(flat), chd = upload(sc.channel_density), base = upload(sc.base_density);
    auto ixs = upload(sc.illum_x_sens);
    auto dst = gpu.alloc(flat.size() * sizeof(float), err);
    require(bool(dst), err);
    const auto n = uint32_t(in.size());
    if (enlarger) {
        const auto& t = enlarger->curves;
        const auto& pc = enlarger->printer;
        const double gain = enlarger->params.enlarger.print_exposure;
        auto ep = upload({pc.gain[0], pc.gain[1], pc.gain[2], pc.offset[0], pc.offset[1],
                          pc.offset[2], gain, gain, gain});
        auto x = upload(t.x), inv = upload(t.inv), y = upload(t.y);
        const uint32_t meta[] = {n, kNumWavelengths, uint32_t(t.k)};
        require(gpu.dispatch("spk_print_expose_develop",
            {Arg::buf(src), Arg::buf(chd), Arg::buf(base), Arg::buf(ixs), Arg::buf(ep),
             Arg::buf(x), Arg::buf(inv), Arg::buf(y), Arg::inline_bytes(meta, 3), Arg::buf(dst)},
            n, err) && gpu.flush(err), err);
    } else {
        auto ep = upload({1, 1, 1, 0, 0, 0});
        const uint32_t meta[] = {n, kNumWavelengths, 1};
        require(gpu.dispatch("spk_spectral_epilogue",
            {Arg::buf(src), Arg::buf(chd), Arg::buf(base), Arg::buf(ixs), Arg::buf(ep),
             Arg::inline_bytes(meta, 3), Arg::buf(dst)}, n, err) && gpu.flush(err), err);
    }
    // Pool allocations can exceed the requested size when a smaller batch follows.
    std::vector<float> data(flat.size());
    require(gpu.read(dst.get(), 0, data.data(), data.size() * sizeof(float), err), err);
    Batch out(n);
    for (size_t i = 0; i < data.size(); ++i) {
        require(std::isfinite(data[i]), "non-finite GPU output");
        out[i/3][i%3] = data[i];
    }
    return out;
}

inline Batch print_xyz(gpu::Gpu& gpu, const Printer& p, const Batch& dyes) {
    return expose(gpu, p.scan, expose(gpu, p.printer.spectral, dyes, &p));
}
} // namespace negative
