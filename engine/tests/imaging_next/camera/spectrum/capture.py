"""One capture, no fitting to the holdouts. Analyze the immutable directory separately."""
import os
from pathlib import Path
import subprocess
import sys

from spectra import files
from fixtures import canon, digest, need, put


def capture(build, external, root):
    exe = build / ("r49v.exe" if os.name == "nt" else "r49v")
    key = digest(exe.read_bytes())
    payload = files(external)
    root.mkdir()
    for rel, data in payload.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        put(path, data)
    put(root / "pins.json", canon({"exe": key, "input": {k: digest(v) for k, v in payload.items()}}))
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("SPK_")}
    with (root / "trace.ndjson").open("xb") as out, (root / "trace.err").open("xb") as err:
        subprocess.run([exe], cwd=root, stdout=out, stderr=err, env=env, timeout=30, check=True)
    need(key == digest(exe.read_bytes()) and files(external) == payload, "source changed")
    need(not (root / "trace.err").read_bytes(), "diagnostics")
    for rel, data in payload.items():
        need((root / rel).read_bytes() == data, "input changed " + rel)
    print(len((root / "trace.ndjson").read_bytes().splitlines()), "observations")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("capture.py BUILD EXTERNAL UNUSED_OUTPUT")
    capture(*(Path(p).resolve() for p in sys.argv[1:]))
