"""Stage the fixed core and two public resources in a new, out-of-tree build."""
from __future__ import annotations

import hashlib
import io
from pathlib import Path
import subprocess
import sys
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
CORE = "32930d89cdb24d1065e3508583f981fdcd44c2b1"
RESOURCES = {
    "profiles/kodak_vision3_50d.json": "ab17406f2e49a1e33d39ba0777d40c9108d34a1a",
    "spektrafilm_constants.bin": "147b6d3a99c9b213a1e6adab590740084e488217",
}
ARMS = {
    "fields": "b6eddab0d54c3ce5f74d8df556210d9a96431c385292761f19c71f1719bc95f3",
    "precise": "8b79b6ef5d6642c2d8dcf219b313517027333e33f02fb556f55a3275ac7c44dc",
}


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args], cwd=ROOT, timeout=20)


def stage(folder: Path) -> None:
    sys.path.insert(0, str(HERE.parent / "white_precision"))
    from precision_variant import render

    folder = folder.absolute()
    if (str(folder).startswith(("//", "\\\\")) or ".." in folder.parts or
            any(p.is_symlink() or p.is_junction() or (p / ".git").exists()
                for p in (*reversed(folder.parents), folder))):
        raise ValueError("use a new build directory outside version control")
    pins = {"engine/src/core": CORE, **{"engine/resources/" + k: v for k, v in RESOURCES.items()}}
    for name, oid in pins.items():
        if git("rev-parse", "HEAD:" + name).decode().strip() != oid:
            raise ValueError("unexpected " + name)
    with zipfile.ZipFile(io.BytesIO(git("archive", "--format=zip", CORE))) as archive:
        names = archive.namelist()
        if (len(names) != 50 or len(set(names)) != 50 or
                any(Path(n).name != n or not n.endswith((".cpp", ".hpp")) for n in names)):
            raise ValueError("unexpected core")
        sources = {n: archive.read(n) for n in names}
    original = sources.pop("setup_cache.cpp")
    outputs = {"core/" + name: data for name, data in sources.items()}
    for arm, expected in ARMS.items():
        data = render(original, arm)
        if hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest() != expected:
            raise ValueError("unexpected " + arm)
        outputs[arm + "/setup_cache.cpp"] = data
    for name, oid in RESOURCES.items():
        outputs["resources/" + name] = git("cat-file", "blob", oid)
    folder.mkdir()
    for name, data in outputs.items():
        target = folder / name
        target.parent.mkdir(exist_ok=True, parents=True)
        with target.open("xb") as file:
            file.write(data)
    print(f"core {CORE}, {len(sources)} common files, {len(ARMS)} arms, {len(RESOURCES)} resources")


if __name__ == "__main__":
    stage(Path(sys.argv[1]))
