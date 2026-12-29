"""Check the two retained R2 receipts offline. No host, build, network or device."""
import copy
import hashlib
from pathlib import Path
import re

from independent import ARMS, PAYLOADS, PRODUCT, RESEARCH, Invalid, compare, exact, need, read

ROOT = Path(__file__).resolve().parents[2] / "docs/imaging-next"
CAPTURE = "0be88c1df112e9431e0c6bb72591e9cfec77158b"
RUN = "52471640727"


def receipt(extension, oid):
    path = ROOT / ("M-COMPOSITION-R4" + extension)
    data = path.read_bytes().replace(b"\r\n", b"\n")
    header = b"blob %d\0" % len(data)
    need(hashlib.sha1(header + data, usedforsecurity=False).hexdigest() == oid, "receipt drift")
    return read(path)


def validate(summary, audit):
    exact([summary[k] for k in ("main", "research", "capture", "run", "attempt")],
          [PRODUCT, RESEARCH, CAPTURE, RUN, 1], "batch")
    exact([audit["head"], audit["run"]], [CAPTURE, RUN], "independent batch")
    need(set(summary["arms"]) == set(audit["arms"]) == set(ARMS), "arms")
    need(len(audit["rejected"]) == len(set(audit["rejected"])) == 15, "counterexamples")
    original = summary["arms"]["M"]["hashes"]
    need(audit["arms"]["U"]["host"] == audit["arms"]["M"]["host"]
         and len({v["host"] for v in audit["arms"].values()}) == 3, "rollback build")
    for arm in ARMS:
        result, check = summary["arms"][arm], audit["arms"][arm]
        exact([result["device"], result["math"]], audit["backend"], "device")
        hashes = result["hashes"]
        need(check["frames"] == len(PAYLOADS) and hashes.keys() == PAYLOADS
             and all(re.fullmatch("[0-9a-f]{64}", v) for v in hashes.values()), "frame inventory")
        exact(compare(arm, original, hashes), check["changed"], "changed frames")
        for key, target in [("flip2", "coldF"), ("pan2", "coldP"), ("grid0", "gridRef")]:
            grid = key == "grid0"
            clean = arm == ("G" if grid else "C")
            need((hashes[key] == hashes[target]) == clean, "same target")
            delta = result["results"]["grid"] if grid else result["results"][key]["delta"]
            raw = check["grid"] if grid else check[key]["delta"]
            exact([delta["pixels"], delta["components"], delta["max"]],
                  [raw["pixels"], raw["components"], raw["peak"]], "independent difference")
            need(all((value == 0 if clean else value > 0)
                     for value in (delta["pixels"], delta["components"], delta["max"])), "signature")
        for action in ("flip", "pan"):
            need(all(hashes[action + i] == hashes["coldA"] for i in "013"), "restore")
        need(hashes["grid1"] == hashes["grid2"] == hashes["gridRef"], "stable grid")
        switch = result["switch"]
        need(switch["old"]["code"] == "cancelled" and switch["running"] is False
             and hashes["newB"] == hashes["repeatB"] == hashes["coldB"] != hashes["coldA"], "switch")
        exact({k: switch[k] for k in ("running", "received")}, check["cancel"], "cancel receipt")


def main():
    summary = receipt(".json", "323408a742a1f28ccd06f243076912f56ff3c0c0")
    audit = receipt(".audit.json", "3666dc5412c934b70db7221bbf95af3d8c31888f")
    validate(summary, audit)
    arms = summary["arms"]
    cases = [
        (["capture"], RESEARCH, "batch"),
        (["arms", "C", "hashes", "flip2"], arms["M"]["hashes"]["flip2"], "intervention"),
        (["arms", "G", "hashes", "grid0"], arms["M"]["hashes"]["grid0"], "intervention"),
        (["arms", "U", "hashes", "pan2"], arms["C"]["hashes"]["pan2"], "intervention"),
        (["arms", "M", "switch", "old", "code"], "completed", "switch"),
        (["arms", "M", "results", "grid", "pixels"], 0, "independent difference"),
    ]
    for keys, value, reason in cases:
        bad = cursor = copy.deepcopy(summary)
        for key in keys[:-1]:
            cursor = cursor[key]
        cursor[keys[-1]] = value
        try:
            validate(bad, audit)
        except Invalid as exc:
            need(str(exc) == reason, "wrong rejection")
            continue
        raise ValueError(keys)
    print(f"Receipt replay {RUN} / {CAPTURE}: 88 frame digests, 4 cancellations, {len(cases)} substitutions rejected")


if __name__ == "__main__":
    main()
