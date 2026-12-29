"""Allow only the registered pre-capture M/U build discrepancy, never sample reuse."""
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

from prepare import M, R, digest, require

PREVIOUS = "af4341a3db6a9af4bf177270d95b61b6c92df616"


def inspect(root):
    batch = (root / "batch.txt").read_text().splitlines()
    require(batch[:6] == ["52470080348", "1", R, PREVIOUS,
                          "3a65f0ef99e4420fb4c60ea4a2b0658d40ec3343", M], "wrong stopped run")
    expected = {"batch.txt", "device.txt", "versions.txt"}
    expected.update(f"{arm}.{suffix}" for arm in "MCGU" for suffix in ("build.json", "commands", "xml"))
    require({p.name for p in root.iterdir()} == expected, "unexpected capture")
    arms = {}
    for arm in "MCGU":
        tests = list(ET.parse(root / (arm + ".xml")).iter("testcase"))
        require(sorted(t.get("name") for t in tests) ==
                ["spk_host_cancel_queue", "spk_host_optical_dodge_burn"]
                and all(t.get("status") == "run" and not any(t.find(k) is not None
                        for k in ("error", "skipped", "failure")) for t in tests), "CTest")
        build = json.loads((root / (arm + ".build.json")).read_bytes())
        arms[arm] = build
        for key in ("resources", "commands"):
            require(build[key] == arms["M"][key], key)
        require(digest((root / (arm + ".commands")).read_bytes()) == build["commands"], "commands")
    a, b = arms["M"], arms["U"]
    require(a["host"] == "51a661a01638ae47a88315eb2411a15d00c498d816da44825b1a6a428a0f2e31"
            and b["host"] == "f836f36974dfcba6e745bae7318d93771021a985d2490d9766a00ecc2085cf5f", "old binaries")
    require(a["sources"] == b["sources"] and len(a["sources"]) == 697
            and a["objects"].keys() == b["objects"].keys() and a["host"] != b["host"], "rollback")
    diff = [p for p, sha in a["objects"].items() if sha != b["objects"][p]]
    require(diff == ["engine/CMakeFiles/spektralab_pipeline.dir/src/pipeline/engine.cpp.o"], diff)
    print("Stopped before sampling. Equal inputs and resources. M/U changed objects:", diff)


if __name__ == "__main__":
    inspect(Path(sys.argv[1]))
