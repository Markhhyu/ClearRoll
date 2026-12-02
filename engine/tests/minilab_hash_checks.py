#!/usr/bin/env python3
"""The minilab hash rebake tool: check a real catalog and prove a rebake."""
from __future__ import annotations
import argparse, json, shutil, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "rebake_minilab_hashes.py"

def run(resources: Path, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(TOOL), "--resources", str(resources), *extra],
                          text=True, capture_output=True)

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--resources", type=Path, required=True,
                    help="staged engine resources (minilab + profiles)")
    args = ap.parse_args()
    resources = args.resources.resolve()
    result = run(resources)
    assert result.returncode == 0, result.stderr
    assert "already current" in result.stdout, result.stdout
    print("  ok    real catalog hashes are current")

    index_path = resources / "minilab" / "index.json"
    index = json.loads(index_path.read_text(encoding="utf-8"))
    pair = next(iter(index["pairs"]))
    film, paper = pair.split("|", 1)
    entry = next(iter(index["pairs"][pair].values()))
    with tempfile.TemporaryDirectory() as tmp:
        temp = Path(tmp)
        (temp / "minilab").mkdir(); (temp / "profiles").mkdir()
        shutil.copy2(index_path, temp / "minilab" / "index.json")
        for space_entry in index["pairs"][pair].values():
            shutil.copy2(resources / "minilab" / space_entry["file"], temp / "minilab" / space_entry["file"])
        shutil.copy2(resources / "profiles" / f"{film}.json", temp / "profiles" / f"{film}.json")
        shutil.copy2(resources / "profiles" / f"{paper}.json", temp / "profiles" / f"{paper}.json")
        profile = temp / "profiles" / f"{film}.json"
        profile.write_bytes(profile.read_bytes() + b"\n")
        stale = run(temp)
        assert stale.returncode == 1 and "stale" in stale.stdout, stale.stdout + stale.stderr
        print("  ok    an edited profile is reported stale")
        wrote = run(temp, "--write")
        assert wrote.returncode == 0, wrote.stderr
        current = run(temp)
        assert current.returncode == 0, current.stderr
        print("  ok    rebake updates the index")
    print("all checks passed")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())