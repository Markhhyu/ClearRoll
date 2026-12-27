"""Make the single-input intervention in memory, never in the source checkout."""

from __future__ import annotations

import hashlib

EXPECTED = "c2fbd0b1af71b0f931fad2222354e5e902202a025bd5b5071564430fc071b5db"
SPLICE = b"    std::string key = film.info.stock;\n"
LINE = (
    b'    key += "|ill" + std::to_string(film.info.reference_illuminant.size()) + ":" +\n'
    b"           film.info.reference_illuminant;\n"
)


def intervention(data: bytes) -> bytes:
    if hashlib.sha256(data).hexdigest() != EXPECTED or data.count(SPLICE) != 1:
        raise ValueError("unregistered setup cache")
    trial = data.replace(SPLICE, SPLICE + LINE)
    if trial.count(LINE) != 1 or trial.replace(LINE, b"") != data:
        raise ValueError("unexpected intervention")
    return trial
