"""Create an isolated early-return blur translation unit for the recorder."""
from pathlib import Path
import sys
import dual26
import overlay27


def prepare(temp):
    src = Path(__file__).resolve().parents[4] / "engine/src"
    files = overlay27.sources(src, "E")
    temp.mkdir()
    (temp / "pipeline").mkdir()
    for name in ("pipeline/blur.cpp", "pipeline/blur.hpp", "dir_observe.hpp"):
        (temp / name).write_text(files[name], encoding="utf8")
    recorder = Path(__file__).with_name("dispatch26.cpp").read_text(encoding="utf8")
    before, main, _ = recorder.partition("int main() {")
    if not main or before.count("struct Recorder final") != 1:
        raise ValueError("recorder drift")
    (temp / "recorder27.hpp").write_text(
        before.replace("struct Recorder final", "struct Recorder"), encoding="utf8")
    (temp / "dual26.inc").write_text(dual26.source(src), encoding="utf8")


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
