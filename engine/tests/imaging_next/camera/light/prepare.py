"""Use the #604 host sample. Only the bare arm changes the internal window setting."""
from pathlib import Path
import sys

RESOURCE = Path(__file__).resolve().parent.parent / "resource"
sys.path.insert(0, str(RESOURCE))
from extract import extract, pinned


def replace(text, target, new):
    if text.count(target) != 1:
        raise ValueError(target)
    return text.replace(target, new)


engine, out = map(Path, sys.argv[1:])
out.write_text(extract(engine), encoding="utf8")
driver = pinned(RESOURCE / "resource.cpp",
                "971ed376049b09ddf79543bcac69145d13bbd60a53bc0032a50bb20ad497a06c")
driver = driver[:driver.index("int main(")]
signature = "Json sample("
driver = replace(driver, signature, """
void project(Params&, Colour&, Blob&, const Trace&, const Vec&);
""" + signature)
bind = "    const auto wire = read_params(p);"
driver = replace(driver, bind, """
    require(p.settings.apply_hanatos2025_adaptation_window &&
            !p.settings.apply_hanatos2025_adaptation_surface &&
            p.settings.spectral_gaussian_blur == 0.0 && p.io.input_gamut_compress.active,
            "unsupported reference path");
    if (root == "bare") p.settings.apply_hanatos2025_adaptation_window = false;
""" + bind)
point = '    store(dir+"raw.f64", raw);'
driver = replace(driver, point, point + """
    if (root == "bare") project(p, colour, blob, t, pixels);""")
out.with_name("harness.inc").write_text(driver, encoding="utf8")
