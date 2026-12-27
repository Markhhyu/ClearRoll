"""Produce a single pinned CPU experiment variant. Never patch a checkout in place."""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

BASE_SHA = "c2fbd0b1af71b0f931fad2222354e5e902202a025bd5b5071564430fc071b5db"
ARMS = ("base", "name", "effective", "fields")
CALL = "    const std::string key = tc_lut_key(film, settings, compress, sensitivity, fuji_fourth_layer_mode);"
NAME = """
    const auto& light = film.info.reference_illuminant;
    key += "|name:" + std::to_string(light.size()) + ":" + light;"""
EFFECTIVE = """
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


def replace(text: str, old: str, new: str) -> str:
    if text.count(old) != 1:
        raise ValueError("source anchor drift")
    return text.replace(old, new)


def render(source: bytes, variant: str) -> bytes:
    """Pure transform. Only the fixed M blob, optionally with consistent CRLF."""
    if variant not in ARMS:
        raise ValueError("unknown variant")
    raw = source.replace(b"\r\n", b"\n")
    if (hashlib.sha256(raw).hexdigest() != BASE_SHA or
            source not in (raw, raw.replace(b"\n", b"\r\n"))):
        raise ValueError("not the pinned setup_cache.cpp")
    if variant == "base":
        return source
    text = raw.decode("utf-8")
    if variant != "name":
        text = replace(text, '#include "setup_cache.hpp"',
                       '#include "setup_cache.hpp"\n#include "spectral.hpp"')
    text = replace(text, CALL, CALL.replace("const ", "") + (NAME if variant == "name" else EFFECTIVE))
    if variant == "fields":
        text = replace(text, 'key += "|" + digest(film.data.adaptation_window_params.data(),',
                       'key += "|window:" + std::to_string(film.data.adaptation_window_params.size()) +\n'
                       '               ":" + digest(film.data.adaptation_window_params.data(),')
        text = replace(text, 'key += "|" + digest(film.data.adaptation_surface_params.data(),',
                       'key += "|surface:" + std::to_string(film.data.adaptation_surface_params.size()) +\n'
                       '               ":" + std::to_string(film.data.adaptation_surface_rows) +\n'
                       '               ":" + std::to_string(film.data.adaptation_surface_cols) +\n'
                       '               ":" + digest(film.data.adaptation_surface_params.data(),')
    return text.replace("\n", "\r\n" if raw != source else "\n").encode("utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--variant", choices=ARMS, required=True)
    args = parser.parse_args()
    for path in (args.source, args.out):
        if str(path).startswith(("//", "\\\\")) or ".." in path.parts:
            raise ValueError("local paths only")
        for p in (*reversed(path.absolute().parents), path.absolute()):
            if p.is_symlink() or p.is_junction():
                raise ValueError("link")
    if (args.source.name != "setup_cache.cpp" or args.source.stat().st_size > 32_768 or
            any((p / ".git").exists() for p in args.out.absolute().parents)):
        raise ValueError("expected pinned source and a new file outside Git")
    data = render(args.source.read_bytes(), args.variant)
    with args.out.open("xb") as out:
        out.write(data)
    print(hashlib.sha256(data).hexdigest())


if __name__ == "__main__":
    main()
