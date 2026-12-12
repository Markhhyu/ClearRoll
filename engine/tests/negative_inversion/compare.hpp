// Compare corresponding patches without fitting exposure or colour to the scan.
// The caller supplies the actual light x sensor response, sampled at 380:5:780 nm.
#pragma once
#include "inverse.hpp"
#include "delta_e.hpp"

namespace negative {
struct ImageReferences {
    std::string flat, dark, flat_dark;
};

#ifdef NEGATIVE_IMAGE_PAIRS
Json sample_images(Json manifest, const std::string& capture, const std::string& scan_path,
                   const ImageReferences& refs);
#endif

inline Json array(const Triple& v) {
    Json result = Json::array();
    for (double x : v) result.push(Json(x));
    return result;
}

inline Triple triple(const Json& j, bool capture) {
    require(j.is_array() && j.items().size() == 3, "expected a triplet");
    Triple result{};
    for (int c = 0; c < 3; ++c) {
        const double x = j.items()[c].as_double(-1);
        require(std::isfinite(x) && x >= 0 && x <= 1, "expected normalised samples");
        if (capture) require(x > 0 && x < 1, "black or clipped capture");
        result[c] = x;
    }
    return result;
}

inline Triple srgb(const Colour& colour, const Printer& p, const Triple& xyz) {
    Triple rgb;
    p.to_rgb.apply(xyz.data(), rgb.data());
    for (auto& x : rgb) x = colour.cctf_encode(std::clamp(x, 0., 1.), "sRGB");
    return rgb;
}

inline Json compare(gpu::Gpu& gpu, const Printer& p, const Colour& colour, const Json& input,
                    bool images = false) {
    const auto& source = input.at("source").as_string();
    require(source == "synthetic" || source == "paired", "expected synthetic or paired source");
    const auto& film = p.params.film;
    const auto& patches = input.at("patches").items();
    require(!patches.empty() && patches.size() <= 4096, "expected 1..4096 paired patches");
    const auto base = triple(input.at("base"), true);
    const bool flat = images && input.at("flat_field").as_bool();
    const bool dark = images && input.at("dark_frame").as_bool();
    const bool calibrated = flat || dark || (images && (input.has("opaque_rect") || input.has("opaque_grid")));
    Vec response;
    size_t rows, cols;
    require(json_to_mat(input.at("response"), response, rows, cols)
            && rows == kNumWavelengths && cols == 3, "expected 81x3 sensor response");
    for (double x : response) require(std::isfinite(x) && x >= 0, "invalid response");
    SpectralConstants sensor;
    prepare_spectral_constants(film.data.channel_density, film.data.base_density,
                               Vec(kNumWavelengths, 1.), response, 1., sensor);
    Batch dyes, reference;
    size_t greys = 0;
    for (const auto& patch : patches) {
        const auto& kind = patch.at("kind").as_string();
        require(kind == "gray" || kind == "skin", "expected gray or skin");
        if (kind == "gray") ++greys;
        reference.push_back(triple(patch.at("scan_srgb"), false));
        if (calibrated) {
            // Relative transmission has already been normalised to the border.
            // Its values are ratios, not raw codes subject to saturation at 1.
            const auto& ratio = patch.at("relative_transmission").items();
            require(ratio.size() == 3, "missing relative transmission");
            Triple signal{ratio[0].as_double(), ratio[1].as_double(), ratio[2].as_double()};
            dyes.push_back(invert(sensor, film, signal, {1., 1., 1.}));
        } else {
            dyes.push_back(invert(sensor, film, triple(patch.at("raw"), true), base));
        }
    }
    require(greys && greys < patches.size(), "both gray and skin patches are required");
    const auto xyz = print_xyz(gpu, p, dyes);
    Json results = Json::array();
    DeltaEGroup gray_de, skin_de;
    double gray_peak = 0, gray_level = 0, skin_peak = 0;
    for (size_t i = 0; i < patches.size(); ++i) {
        const auto rgb = srgb(colour, p, xyz[i]);
        Triple delta;
        for (int c = 0; c < 3; ++c) delta[c] = 255 * (rgb[c] - reference[i][c]);
        const auto& kind = patches[i].at("kind");
        const double de = delta_e00(rgb, reference[i]);
        if (kind.as_string() == "gray") {
            gray_de.add(de, i + 1);
            // A common shift in all three channels vanishes from the two
            // chromatic differences. Track its signed mean magnitude separately.
            gray_level = std::max(gray_level, std::abs((delta[0] + delta[1] + delta[2]) / 3.));
            gray_peak = std::max({gray_peak, std::abs(delta[0] - delta[1]),
                                  std::abs(delta[2] - delta[1])});
        } else {
            skin_de.add(de, i + 1);
            for (double d : delta) skin_peak = std::max(skin_peak, std::abs(d));
        }
        Json row = Json::object();
        if (images) {
            for (auto key : {"raw_rect", "scan_rect", "raw", "scan_srgb", "sampling"})
                row.set(key, patches[i].at(key));
        }
        if (calibrated) row.set("relative_transmission", patches[i].at("relative_transmission"));
        row.set("kind", kind);
        row.set("dyes", array(dyes[i]));
        row.set("print_srgb", array(rgb));
        row.set("delta_rgb_255", array(delta));
        row.set("delta_e00", Json(de));
        results.push(std::move(row));
    }
    Json report = Json::object();
    if (images) {
        report.set("patch_uniformity", input.at("patch_uniformity"));
        for (auto key : {"capture_size", "scan_size", "scan_bits", "scan_color", "base", "base_rect", "base_sampling"})
            report.set(key, input.at(key));
    }
    if (images && input.has("check_base_rect")) {
        report.set("check_base_rect", input.at("check_base_rect"));
        report.set("check_base_sampling", input.at("check_base_sampling"));
        report.set("check_base_relative", input.at("check_base_relative"));
    }
    if (flat) report.set("flat_field", Json(true));
    if (dark) report.set("dark_frame", Json(true));
    if (flat && input.at("flat_dark_frame").as_bool()) report.set("flat_dark_frame", Json(true));
    if (images && input.has("opaque_grid")) {
        report.set("opaque_grid", input.at("opaque_grid"));
        report.set("opaque_offsets", input.at("opaque_offsets"));
    }
    if (flat && input.has("flat_opaque_grid")) {
        report.set("flat_opaque_grid", input.at("flat_opaque_grid"));
        report.set("flat_opaque_offsets", input.at("flat_opaque_offsets"));
    }
    if (images && input.has("opaque_rect")) {
        report.set("opaque_rect", input.at("opaque_rect"));
        report.set("opaque_offset", input.at("opaque_offset"));
    }
    if (flat && input.has("flat_opaque_rect")) {
        report.set("flat_opaque_rect", input.at("flat_opaque_rect"));
        report.set("flat_opaque_offset", input.at("flat_opaque_offset"));
    }
    report.set("source", Json(source));
    report.set("film", Json(film.info.stock));
    report.set("paper", Json(p.params.print.info.stock));
    report.set("gray_axis_peak_255", Json(gray_peak));
    report.set("gray_level_peak_255", Json(gray_level));
    report.set("skin_channel_peak_255", Json(skin_peak));
    report.set("gray_delta_e00", gray_de.report());
    report.set("skin_delta_e00", skin_de.report());
    report.set("patches", std::move(results));
    return report;
}
} // namespace negative
