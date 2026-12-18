"""Require selective PV2 print refresh on a verified #349 capture."""

import argparse
import json
from pathlib import Path

import composition as probe


def check_surface(surface):
    # replay() verifies all cold starts, request order, dimensions, repeat,
    # no-brush pixels and negative controls. Check reuse even on matching pixels.
    probe.require(surface["consistent"], "warm/cold mismatch")
    for arm, expected in (("brush", [False, True, False, False, False]), ("blank", [False, True, True, True, True])):
        warm = [row for row in surface["rows"] if row["arm"] == arm and row["run"] == "warm"]
        probe.require([row["state"] for row in warm] == [0, 0, 1, 2, 3], (arm, "sequence"))
        probe.require([row["print_cached"] for row in warm] == expected, (arm, "print reuse"))
        uploads = [row["optical"]["uploaded"] for row in warm]
        probe.require(uploads == [arm == "brush", False, False, False, False], (arm, "grid reuse"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    report = probe.replay(args.directory.resolve(), args.manifest)
    probe.require(report["run"]["probe"] == probe.digest(Path(probe.__file__).read_bytes()), "probe drift")
    for name, surface in report["surfaces"].items():
        check_surface(surface)
        print(json.dumps({"surface": name, "max": [p["comparison"]["max"] for p in surface["pairs"]]}))


if __name__ == "__main__":
    main()
