// Standalone B2 probe. Each call reopens caller-owned objects, preserving core statics only.
#include "hanatos.hpp"
#include "negative_hue.hpp"
#include "setup_cache.hpp"

#include <bit>
#include <cmath>
#include <cstdio>
#include <fstream>
#include <iostream>
#include <iterator>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using namespace spk;
static_assert(sizeof(double) == 8 && std::numeric_limits<double>::is_iec559);
static_assert(std::endian::native == std::endian::little);

void need(bool ok, const char* cause) {
    if (!ok) throw std::runtime_error(cause);
}

struct Result {
    Vec data;
    void add(const Vec& fields, size_t n) {
        need(fields.size() == n, "dimensions");
        for (double value : fields) need(std::isfinite(value), "nonfinite");
        data.insert(data.end(), fields.begin(), fields.end());
    }
    template <size_t N>
    void raw(const double (&fields)[N]) {
        add(Vec(std::begin(fields), std::end(fields)), N);
    }
    void finish(size_t index) const {
        need(data.size() == 178150, "count");
        const std::string dest = std::to_string(index) + ".bin";
        std::FILE* f = std::fopen(dest.c_str(), "wbx");
        need(f != nullptr, "create");
        bool ok = std::fwrite(data.data(), sizeof(double), data.size(), f) == data.size();
        need(std::fclose(f) == 0 && ok, "write");
    }
};

void visit(const std::string& res, const std::string& dir, char mode, size_t index) {
    Blob blob;
    Colour colour;
    Json filters;
    SetupCache setup;
    std::string error;
    need(blob.open(res + "/spektrafilm_constants.bin", error), "constants");
    need(colour.init(blob, error), "colour");
    std::ifstream f(res + "/neutral_print_filters.json", std::ios::binary);
    const std::string raw((std::istreambuf_iterator<char>(f)), {});
    need(!f.bad() && !raw.empty() && Json::parse(raw, filters, error), "filters");
    need(setup.set_resources_dir(res, error), "catalog");

    auto material = [&](bool is_b, Params& p) {
        const std::vector<std::string> paths{dir + (is_b ? "/B" : "/A")};
        need(init_params(res, "cache_trial", "kodak_2383", filters, p, error, &paths), "load");
        p.camera.ssf_profile = "off";
        need(p.film.info.stock == "cache_trial" && p.print.info.stock == "kodak_2383" &&
             p.film.info.reference_illuminant == (is_b ? "D65" : "D55") &&
             p.print.info.viewing_illuminant == "K75P" &&
             !p.io.scan_film && !p.io.digital_intermediate && p.io.scan_illuminant.empty() &&
             p.io.input_color_space == "ProPhoto RGB" && !p.io.input_cctf_decoding &&
             !p.film.info.is_positive() && !p.print.info.is_positive() &&
             p.film.info.channel_model == "color" && p.print.info.channel_model == "color" &&
             p.film.data.n_exposure == 256 && p.print.data.n_exposure == 256, "eligibility");
    };
    const bool current_b = mode == 'B' || mode == 'X';
    const bool table_b = mode == 'B' || mode == 'Y';
    Params p, source;
    material(current_b, p);
    material(table_b, source);
    MinilabTable table;
    need(setup.minilab().load(p.film_stock, p.print_stock, p.io.output_color_space, table, error) &&
         table.side == 0, "unlisted pair");
    p.film_render.density_curve_gamma = mode == 'G' ? 1.1 : 1.0;
    if (mode == 'P') p.io.scan_illuminant = "D50";
    Vec sensitivity, lut;
    Mat3 matrix;
    size_t side = 0;
    need(film_sensitivity(colour, blob, source.film, source.camera, sensitivity, error), "sensitivity");
    need(build_tc_lut(colour, blob, source.film, source.settings, source.io.input_gamut_compress,
                      sensitivity, lut, side, error, source.film_render.fuji_fourth_layer) && side == 192, "table");
    need(tc_b_matrix(colour, blob, p.io.input_color_space, p.film.info.reference_illuminant,
                     matrix, error), "matrix");

    const Profile& paper = p.print;
    Vec curves, illum;
    need(print_curves_morph(paper.data.log_exposure, paper.data.model, p.print_render.density_curves_morph,
                            paper.info.is_positive(), curves, error), "print curves");
    const std::string scan = p.io.scan_illuminant.empty() ? paper.info.viewing_illuminant : p.io.scan_illuminant;
    need(standard_illuminant(colour, blob, scan, illum, error), "light");
    const Vec& cmfs = colour.cmfs_1931_2deg();
    need(illum.size() == 81 && cmfs.size() == 243, "grid");
    double norm = 0.0;
    for (size_t i = 0; i < illum.size(); ++i) norm += illum[i] * cmfs[3 * i + 1];
    need(norm > 0.0, "normalizer");
    SpectralConstants sc;
    prepare_spectral_constants(paper.data.channel_density, paper.data.base_density, illum, cmfs, norm, sc);
    double xyz[3] = {}, xy[2];
    for (size_t i = 0; i < illum.size(); ++i)
        for (int c = 0; c < 3; ++c) xyz[c] += illum[i] * cmfs[3 * i + size_t(c)];
    for (double& v : xyz) v /= norm;
    Colour::XYZ_to_xy(xyz, xy);

    NegativeHue h;
    need(negative_hue_constants(colour, blob, p, lut, side, matrix, sc, xy, curves, h, error), "hue");
    need(h.inverse.k == 256 && h.map_samples > 0 && h.map_filled < 160 * 160, "map coverage");
    Result r;
    r.add({double(mode), double(index), p.film_render.density_curve_gamma}, 3);
    r.add(lut, 110592);
    for (const auto& row : matrix.m) r.raw(row);
    r.add(sc.channel_density, 243);
    r.add(sc.base_density, 81);
    r.add(sc.illum_x_sens, 243);
    r.raw(xy);
    r.add(curves, 768);
    r.add(h.inverse.x, 768);
    r.add(h.inverse.inv, 765);
    r.add(h.inverse.y, 768);
    r.add(h.unreliability, 768);
    r.add(h.layers, 6144);
    r.raw(h.layer_lo);
    r.raw(h.layer_scale);
    r.raw(h.gamma_ref);
    r.raw(h.neutral);
    r.add(h.map, 51200);
    r.add({double(h.map_samples), double(h.map_filled), h.map_hue_rms_deg, h.map_hue_max_deg}, 4);
    r.raw(h.scan_to_d65);
    r.raw(h.d65_to_scan);
    r.add(h.gamut, 5760);
    r.add({h.gamut_l_lo, h.gamut_l_hi}, 2);
    r.finish(index);
}
} // namespace

int main(int argc, char** argv) {
    if (argc != 4) return 2;
    try {
        const std::string ids = argv[3];
        need((ids.size() == 1 && ids.find_first_not_of("ABXYGP") == std::string::npos) ||
             ids == "AABBA" || ids == "AXBYAGAPA" || ids == "BYAXBPGB", "order");
        for (size_t i = 0; i < ids.size(); ++i) visit(argv[1], argv[2], ids[i], i);
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "hue probe: " << error.what() << '\n';
        return 1;
    }
}
