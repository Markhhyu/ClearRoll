"""Add two observation/skip points only to the R-46 path probe's build copy."""
from hashlib import sha256
from pathlib import Path
import sys


def generate(source):
    if sha256(source).hexdigest() != "cbd96c5d488c086e2ccbebf89cd6d4d2b5c260c217436dd61d5298fe9a200f00":
        raise ValueError("review the pipeline before using these controls")
    s = source.decode("utf-8")
    for condition, gate in [
        ("minilab_active_ && !dodge_burn_active_", "r46_table(minilab_table_.get())"),
        ("negative_hue_active_",
         "r46_hue(negative_hue_layers_.get(), negative_hue_gamut_.get(), negative_hue_map_.get())"),
    ]:
        old = f"if ({condition}) {{"
        if s.count(old) != 1:
            raise ValueError(condition)
        s = s.replace(old, f"if ({condition} && {gate}) {{")
    return ('extern "C" bool r46_table(void*);\n'
            'extern "C" bool r46_hue(void*, void*, void*);\n' + s)


if __name__ == "__main__":
    src, dst = map(Path, sys.argv[1:])
    if src.resolve() == dst.resolve() or dst.name != "r46_switch.cpp":
        raise ValueError("build output only")
    dst.write_text(generate(src.read_bytes()), encoding="utf-8", newline="\n")
