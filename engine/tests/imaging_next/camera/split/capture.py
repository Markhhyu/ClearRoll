"""One isolated capture. No sampling in the replay test."""
import os
from pathlib import Path
import subprocess
import sys

from inputs import binary, scene, sources
from fixtures import canon, digest, need, put


def capture(build, external, previous, root):
    exe = build / ("r49w.exe" if os.name == "nt" else "r49w")
    key = digest(exe.read_bytes())
    payload = sources(external, previous)
    root.mkdir()
    for rel, data in payload.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        put(path, data)
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("SPK_")}

    def native(stage):
        with (root / (stage+".ndjson")).open("xb") as out, (root / (stage+".err")).open("xb") as err:
            subprocess.run([exe, stage], cwd=root, stdout=out, stderr=err, env=env, timeout=30, check=True)
        need(not (root / (stage+".err")).read_bytes(), "diagnostics")
        need(digest(exe.read_bytes()) == key, "exe changed")

    native("fit")
    work, _, pair, _ = scene(root)
    print("work range", work.min(), work.max(), flush=True)
    put(root / "pair.f64", binary(pair))
    put(root / "work.f64", binary(work))
    put(root / "pins.json", canon({"exe": key, "input": {k: digest(v) for k, v in payload.items()}}))
    native("render")
    need(sources(external, previous) == payload, "sources changed")
    for rel, data in payload.items():
        need((root / rel).read_bytes() == data, "input changed " + rel)
    need((root / "accepted.f64").read_bytes() == binary(work), "readback")
    print(len((root / "render.ndjson").read_bytes().splitlines()), "observations")


if __name__ == "__main__":
    if len(sys.argv) != 5:
        raise SystemExit("capture.py BUILD CIE PREVIOUS UNUSED_OUTPUT")
    capture(*(Path(p).resolve() for p in sys.argv[1:]))
