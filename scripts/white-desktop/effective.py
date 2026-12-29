"""The #421 effective-only contrast, reproduced from b2984e19/white_key/variant.py.
The unobserved result must match the earlier reviewed blob exactly.
"""
from prepare import once, require, sha

SUFFIX = """
    const auto& stock = film.info.base_stock.empty() ? film.info.stock : film.info.base_stock;
    const auto layer = fuji_fourth_layer_for_stock(stock, fuji_fourth_layer_mode, film.info.is_bw());
    const bool uses_light = compress.active || layer.strength > 0.0 ||
        (settings.apply_hanatos2025_adaptation_window && !film.data.adaptation_window_params.empty()) ||
        (settings.apply_hanatos2025_adaptation_surface && film.data.adaptation_surface_rows == 3);
    if (uses_light) {
        Vec spectrum;
        std::string detail;
        if (standard_illuminant(colour, blob, film.info.reference_illuminant, spectrum, detail)) {
            key += "|spd:" + std::to_string(spectrum.size()) + ":";
            key.append(reinterpret_cast<const char*>(spectrum.data()), spectrum.size() * sizeof(double));
        } else {
            // No valid entry uses this suffix. Keep the ordinary miss and the builder's error.
            key += "|unresolved";
        }
    } else {
        key += "|independent";
    }"""


def variant(source):
    require(sha(source) == 'c2fbd0b1af71b0f931fad2222354e5e902202a025bd5b5071564430fc071b5db', 'base')
    text = once(source.decode(), '#include "setup_cache.hpp"', '#include "setup_cache.hpp"\n#include "spectral.hpp"')
    call = '    const std::string key = tc_lut_key(film, settings, compress, sensitivity, fuji_fourth_layer_mode);'
    code = once(text, call, call.replace('const ', '') + SUFFIX).encode()
    require(sha(code) == 'ac3c8f6bf9dd174b5d5f606afb63558e6713febd796798494cffe0b02e9890db', 'effective')
    return code
