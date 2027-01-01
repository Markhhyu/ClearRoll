"""Expose the original 24 training spectra and ridge solver privately. No sensor injection."""
from pathlib import Path
import sys

RESOURCE = Path(__file__).resolve().parent.parent / "resource"
sys.path.insert(0, str(RESOURCE))
from extract import extract, pinned

engine, out = map(Path, sys.argv[1:])
out.write_text(extract(engine), encoding="utf8")
driver = pinned(RESOURCE / "resource.cpp",
                "971ed376049b09ddf79543bcac69145d13bbd60a53bc0032a50bb20ad497a06c")
out.with_name("harness.inc").write_text(driver[:driver.index("int main(")], encoding="utf8")
sensor = pinned(engine / "src/core/camera_ssf.cpp",
                "c63d4c97fcfb4cafbcc3c3526e31526277d5ba1575faa07f6c3d3cc67245a4a6")
helpers = sensor[:sensor.index("}  // namespace")].replace("namespace spk {", "namespace spk::basis {")
out.with_name("basis.inc").write_text(helpers + "}\n}\n", encoding="utf8")
