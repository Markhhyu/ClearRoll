"""Read the old stage harness and derive a witness without editing any engine file."""

import hashlib
from pathlib import Path

STAGES_SHA256 = "81c0ff9e2e2472baad1736043886682a26485e91a68271605e08def05ddb2f6e"
CAPTURE_SHA256 = "1a7741411bc6c3e1105089d59ae2594c813bf34269d7f6945f904f98c653ca31"
PROFILE = "80f1ac75e7f9ccade3728ad659d5f67165a4040083c4b30933339e941e13961d"
CONSTANTS = "f2c06600606fa169171f58b6639d2669f372a2b39ebe9c72e3edeff5f6d7d31d"
SOURCES = {
    "profiles/kodak_vision3_50d.json": PROFILE,
    "spektrafilm_constants.bin": CONSTANTS,
    "profiles/kodak_2383.json": "d70530a7ffe0ce291d4e5d353bfbdd2ff3fb4ae1497b0d088d039c8cd3101116",
    "minilab/index.json": "36b1fc942f33b88fa1bc4fc6bb255c0ccf1f1853014cda3df07e6cfd657307be",
    "minilab/kodak_vision3_50d__kodak_2383.lut3d": "21bacee2a13584f98b9a4e13e496b380a4fefb198045f949adc7aa856a82a88e",
    "neutral_print_filters.json": "00db0ac0fba7213e9bcce9b2440f88e852e398541733df68873eed6033546a76",
}

WITNESS = r"""
    const auto& film = p.film.info;
    const auto& stock = film.base_stock.empty() ? film.stock : film.base_stock;
    const auto& spec = p.io.input_gamut_compress;
    require(film.stock == "kodak_vision3_50d" && p.print.info.stock == "kodak_2383" &&
            !film.is_bw() && film.reference_illuminant == "D55" &&
            p.film_render.fuji_fourth_layer == "auto" &&
            fuji_fourth_layer_for_stock(stock, p.film_render.fuji_fourth_layer, film.is_bw()).strength == 0 &&
            p.camera.exposure_compensation_ev == 0 && p.camera.exposure_baseline_ev == 0 &&
            p.camera.exposure_time_s == 0 && p.camera.filter.empty() &&
            p.camera.filter_uv[0] == 0 && p.camera.filter_ir[0] == 0 &&
            !p.camera.scene_latitude.active && p.camera.scene_curve.empty(), "exposure model changed");
    require(side == 192 && lut->size() == side * side * 3 && sensitivity.size() == 81 * 3 &&
            p.settings.apply_hanatos2025_adaptation_window &&
            !p.settings.apply_hanatos2025_adaptation_surface &&
            p.settings.spectral_gaussian_blur == 0 &&
            p.film.data.adaptation_window_params.size() == 4 &&
            spec.active && spec.algorithm == "xy" &&
            spec.knee[0] == 0 && spec.knee[1] == 1 && spec.knee[2] == 6, "table configuration");
    const auto& dir = p.film_render.dir_couplers;
    require(dir.active && dir.dual_radius_fp && !p.debug.deactivate_spatial_effects &&
            std::getenv("SPK_REFERENCE_COUPLERS") == nullptr, "DIR reference");
    const double diffuser[5] = {dir.diffusion_samelayer_um, dir.diffusion_interlayer_um,
                                dir.diffusion_tail_um, dir.diffusion_tail_weight, dir.amount};
    save("diffusion.f64", diffuser, sizeof(diffuser));
    Vec weights;
    require(tc_lut_weights(colour, blob, p.film, p.settings, sensitivity, weights, error) &&
            weights.size() == 81 * 3, error);
    Vec white;
    require(standard_illuminant(colour, blob, "D55", white, error) &&
            white.size() == 81 && colour.wavelengths().size() == 81, error);
    double row[9];
    row_major(matrix, row);
    save("matrix.f64", row, sizeof(row));
    Mat3 print_matrix;
    require(tc_b_matrix(colour, blob, "sRGB", film.reference_illuminant, print_matrix, error), error);
    row_major(print_matrix, row);
    save("print_matrix.f64", row, sizeof(row));
    save("light.f64", white.data(), 81 * sizeof(double));
    save("wavelengths.f64", colour.wavelengths().data(), 81 * sizeof(double));
    save("sensitivity.f64", sensitivity.data(), 81 * 3 * sizeof(double));
    save("weights.f64", weights.data(), 81 * 3 * sizeof(double));
    save("lut.f64", lut->data(), lut->size() * sizeof(double));
"""

LIVE = r"""
        const bool has_log = std::string(stages[i].name) == "film_log_and_curves";
        require(bool(next.log_e_film.buf) == has_log, "unexpected log plane lifetime");
        if (has_log) {
            const auto log_e = readback(gpu, next.log_e_film);
            save("log_e.f32", log_e.data(), next.log_e_film.bytes());
        }"""


def pinned(path, expected):
    data = Path(path).read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"source identity: {Path(path).name}")
    return data


def after(code, anchor, addition):
    if code.count(anchor) != 1:
        raise ValueError("unexpected source structure")
    return code.replace(anchor, anchor + addition)


def witness(original):
    code = pinned(original, STAGES_SHA256).decode("utf-8")
    code = after(
        code,
        '#include "pipeline/pipeline.hpp"',
        '\n#include "fuji_fourth_layer.hpp"\n#include "spectral.hpp"',
    )
    code = after(code, '    save("grey_print_gain.f64", pc.gain, sizeof(pc.gain));', WITNESS)
    code = after(code, "        const auto data = readback(gpu, next.cur);", LIVE)
    code = after(
        code,
        "    require(pipe.run_film(source, negative, nullptr, error), error);",
        r"""
    const double pitch = pipe.pixel_size_um();
    save("pitch.f64", &pitch, sizeof(pitch));""",
    )
    return code.encode("utf-8")
