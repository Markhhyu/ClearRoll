// Inspect the production CPU enlarger setup. No GPU, host, file exports or photo input.
// Each optical cell starts from a fresh stock load and an independent film setup.
#include "printing.hpp"

#include <cmath>
#include <fstream>
#include <iostream>
#include <sstream>
#include <stdexcept>

namespace {
using namespace spk;

Json vector_json(const auto& v) {
    Json row = Json::array();
    for (double x : v) row.push(Json(x));
    return row;
}

Json sample(const std::string& root, const Json& filters, const Blob& blob,
            const Colour& colour, const std::string& stock, const std::string& head) {
    std::string error;
    Params p;
    if (!init_params(root, "kodak_vision3_50d", stock, filters, p, error))
        throw std::runtime_error(error);
    p.camera.ssf_profile = "off";
    p.camera.auto_exposure = false;
    p.enlarger.filter_shift_scale = 40.;

    // Override *after* the last database lookup, without changing the light source,
    // stock, print exposure, compensation, grading offsets or negative.
    auto& e = p.enlarger;
    if (head != stock) {
        Vec pack;
        if (!json_to_vec(filters.at(head).at(e.illuminant).at(p.film_stock), pack)
                || pack.size() != 3)
            throw std::runtime_error("missing control pack");
        e.c_filter_neutral = pack[0];
        e.m_filter_neutral = pack[1];
        e.y_filter_neutral = pack[2];
    }
    if (p.film_stock != "kodak_vision3_50d" || p.print.info.stock != stock ||
        e.illuminant != "TH-KG3" || e.dichroics != "custom" ||
        !e.normalize_print_exposure || !e.print_exposure_compensation ||
        e.m_filter_shift != 0 || e.y_filter_shift != 0 || e.preflash_exposure != 0 ||
        p.camera.exposure_baseline_ev != 0 || p.camera.exposure_compensation_ev != 0 ||
        e.print_exposure != 1 || p.scanner.white_correction || p.scanner.black_correction)
        throw std::runtime_error("unexpected print conditions");

    Vec sensitivity, lut;
    size_t side = 0;
    PrintConstants pc;
    if (!film_sensitivity(colour, blob, p.film, p.camera, sensitivity, error) ||
        !build_tc_lut(colour, blob, p.film, p.settings, p.io.input_gamut_compress,
                      sensitivity, lut, side, error) ||
        !print_constants(colour, blob, p, lut, side, pc, error))
        throw std::runtime_error(error);
    // The JSON writer maps both NaN and infinity to null. Only genuine missing
    // samples (NaN) are allowed at the unmeasured ends of the pinned 50D grid.
    for (const auto* curve : {&pc.density_spectral_midgray, &pc.density_spectral_midgray_comp})
        for (double d : *curve)
            if (std::isinf(d)) throw std::runtime_error("invalid grey density");
    Json out = Json::object();
    out.set("paper", Json(p.print.info.stock));
    out.set("cc", vector_json(Vec{e.c_filter_neutral, e.m_filter_neutral, e.y_filter_neutral}));
    out.set("light", vector_json(pc.print_illuminant));
    out.set("sensitivity", vector_json(pc.paper_sensitivity));
    out.set("ixs", vector_json(pc.spectral.illum_x_sens));
    out.set("grey", vector_json(pc.density_spectral_midgray));
    out.set("comp", vector_json(pc.density_spectral_midgray_comp));
    out.set("gain", vector_json(pc.gain));
    out.set("offset", vector_json(pc.offset));
    return out;
}
}  // namespace

int main(int argc, char** argv) try {
    if (argc != 2) return 2;
    const std::string root = argv[1];
    std::string error;
    spk::Blob blob;
    spk::Colour colour;
    spk::Json filters;
    std::ifstream input(root + "/neutral_print_filters.json", std::ios::binary);
    std::ostringstream text;
    text << input.rdbuf();
    if (!spk::Json::parse(text.str(), filters, error) ||
        !blob.open(root + "/spektrafilm_constants.bin", error) || !colour.init(blob, error))
        throw std::runtime_error(error);
    const std::string left = "kodak_2383", right = "kodak_2393";
    auto read = [&](const auto& paper, const auto& pack) {
        return sample(root, filters, blob, colour, paper, pack);
    };
    spk::Json cells = spk::Json::object();
    cells.set("F", read(left, left));
    cells.set("D", read(right, left));
    cells.set("E", read(right, right));
    cells.set("X", read(left, right));
    cells.set("return", read(left, left));
    std::cout << cells.dump() << '\n';
} catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
}
