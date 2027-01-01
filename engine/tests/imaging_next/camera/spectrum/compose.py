"""Reuse #604, instrument a private namespace, leave the linked native solver available."""
from pathlib import Path
import sys

RESOURCE = Path(__file__).resolve().parent.parent / "resource"
sys.path.insert(0, str(RESOURCE))
from extract import extract, pinned


def once(source, old, new):
    if source.count(old) != 1:
        raise ValueError(old)
    return source.replace(old, new)


def compose(engine, out):
    setup = once(extract(engine), "compute_camera_ssf_adaptation(", "route(")
    out.write_text(setup, encoding="utf8")
    driver = pinned(RESOURCE / "resource.cpp",
                    "971ed376049b09ddf79543bcac69145d13bbd60a53bc0032a50bb20ad497a06c")
    driver = driver[:driver.index("int main(")]
    out.with_name("harness.inc").write_text(driver, encoding="utf8")
    sensor = pinned(engine / "src/core/camera_ssf.cpp",
                    "c63d4c97fcfb4cafbcc3c3526e31526277d5ba1575faa07f6c3d3cc67245a4a6")
    sensor = once(sensor, "namespace spk {", """namespace spk::study {
Vec requested, generated, used;
int visits = 0;""")
    at = "    build_camera_ssf(*spec, cam_ssf);"
    sensor = once(sensor, at, at + """
    ++visits;
    generated = cam_ssf;
    if (!requested.empty()) cam_ssf = requested;
    used = cam_ssf;""")
    out.with_name("sensor.inc").write_text(sensor, encoding="utf8")


if __name__ == "__main__":
    compose(Path(sys.argv[1]), Path(sys.argv[2]))
