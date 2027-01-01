"""Capture in a fresh lab. replay checks the committed planes without launching the binary."""
import json
import os
from pathlib import Path
import subprocess
import sys

import numpy as np

from fixtures import (BAD, CASES, FILM, HERE, MODES, PINS, canon, digest, inputs, need,
                      prepare, profile, put, source, unchanged)


def peak(a):
    return float(np.max(np.abs(a)))


def finite(plane, size):
    return plane.shape == (size, 3) and np.isfinite(plane).all()


def check_row(row, name, mode, original):
    need([row["root"], row["mode"]] == [name, mode], "order")
    active = mode == MODES[1]
    if name in BAD:
        expected = "cannot open" if name == "absent" else "log_sensitivity"
        need(expected in row["rejected"] and len(row) == 3, name)
        return
    need("rejected" not in row, name)
    need([row["selected"], row["calls"], row["products"]] ==
         ([mode, 1, 1] if active else ["", 0, 0]), "binding")
    need(row["grid"] == json.loads(profile(name, original))["data"]["wavelengths"], "grid readback")
    need((row["grid"] == list(range(380, 781, 5))) == (name != "grid"), "grid integrity")
    need(row["window"] and row["side"] > 1, "window or shape")
    miss = int(not active and name in ("original", "gain", "singular", "band", "empty"))
    need([row["miss"], row["hit"]] == [miss, 1-miss], "cache")
    b, a, m = (np.array(row[k]).reshape(3, 3) for k in ("base", "adapt", "effective"))
    need(peak(b @ a - m) < 1e-12 and peak((m-b) @ np.ones(3)) < 1e-10, "matrix orientation")
    if active and name not in ("singular", "empty"):
        need(peak(m-b) > 1e-8, "no applied response")
    else:
        need(np.array_equal(a, np.eye(3)) and np.array_equal(b, m), "identity")
    for tag, size in (("weights", 81), ("lut", row["side"]**2)):
        need(row["invalid_"+tag] == ([size,0,0] if name == "empty" else [0,0,0]), tag)


def observe(root, row, original, bank):
    name = row["root"]
    path = root / name / row["mode"]
    if name in BAD:
        need(not path.exists(), "pixels after reject")
        return
    wire = row.pop("wire")
    need(wire["camera_ssf_profile"] == row["mode"] and wire["auto_exposure"] is False
         and wire["exposure_compensation_ev"] == 0 and wire["film_stock"] == "kodak_vision3_50d"
         and wire["print_stock"] == "kodak_2393", "recipe")
    del wire["camera_ssf_profile"]
    row["fixed"] = digest(canon(wire))

    def read(key):
        buf = (path / (key + ".f64")).read_bytes()
        row[key] = digest(buf)
        return np.frombuffer(buf, dtype="<f8").reshape(-1, 3)

    expected = np.array(json.loads(profile(name, original))["data"]["log_sensitivity"], dtype=float)
    need(np.array_equal(read("log"), expected, equal_nan=True), "profile binding")
    sensitivity = read("sensitivity")
    need(finite(sensitivity, 81) and np.allclose(sensitivity, np.nan_to_num(10**expected),
         atol=0, rtol=1e-12), "sensitivity binding")
    for key, size in (("weights", 81), ("lut", row["side"]**2)):
        v = read(key)
        need(len(v) == size and (~np.isfinite(v)).sum(axis=0).tolist() == row["invalid_"+key], key)
    if name == "empty":
        need(not any((path / (k + ".f64")).exists() for k in ("raw", "cmy")), "unsafe use")
        return
    for key in ("raw", "cmy"):
        v = read(key)
        need(finite(v, 68), key)
        bank[row[key]] = v.tolist()


def verify(data):
    original = source()[FILM]
    need(data["pins"] == PINS and data["linear"] == digest(inputs().tobytes()), "inputs")
    bank = data["planes"]
    for key, v in bank.items():
        plane = np.array(v, dtype="<f8")
        need(finite(plane, 68) and digest(plane.tobytes()) == key, "linear plane")
    rows = data["rows"]
    need(len(rows) == len(CASES)*2, "coverage")
    first = rows[:2]
    need(first[0]["lut"] != rows[2]["lut"] and rows[2]["sensitivity"] != first[0]["sensitivity"], "stale gain")
    need(digest(profile("reformat", original)) != digest(original), "serialization")
    metrics = {}
    for i, name in enumerate(CASES):
        off, on = rows[2*i:2*i+2]
        for row, mode in zip((off, on), MODES, strict=True):
            check_row(row, name, mode, original)
        if name in BAD:
            continue
        for key in ("fixed","log","sensitivity","weights","lut","base"):
            need(off[key] == on[key], "paired " + key)
        need(off["fixed"] == first[0]["fixed"] and off["base"] == first[0]["base"], "fixed")
        if name == "empty":
            need(not any(key in x for x in (off, on) for key in ("raw", "cmy")), "blocked")
            continue
        a = np.array(on["adapt"])
        metrics[name] = {"matrix": peak(np.array(on["effective"]) - off["effective"])}
        if name in ("restore", "reformat", "grid"):
            for x, y in zip((off, on), first, strict=True):
                for key in ("log","sensitivity","weights","lut","effective","raw","cmy"):
                    need(x[key] == y[key], name + " " + key)
        if name == "gain":
            raw = np.array(bank[off["raw"]])
            anchor = np.array(bank[first[0]["raw"]]) * [2, 1, 1]
            need(peak(a - first[1]["adapt"]) <= 1e-10 and
                 np.allclose(raw, anchor, atol=1e-12, rtol=1e-10), "gain counterexample")
            metrics[name]["gain_residual"] = peak(raw - anchor)
            metrics[name]["adapt_change"] = peak(a - first[1]["adapt"])
        if name == "band":
            need(off["lut"] != first[0]["lut"] and peak(a - first[1]["adapt"]) > 1e-8, "band")
        for key in ("raw", "cmy"):
            delta = np.array(bank[on[key]]) - bank[off[key]]
            distance = peak(delta[:65])
            need(peak(delta[65:]) <= 1e-10, "grey")
            need(distance == 0 if name == "singular" else distance > 1e-8, "non-grey")
            metrics[name][key] = [distance, peak(delta[65:])]
    return metrics


def controls(data):
    # Mutate a genuine receipt. No second execution or copy of the selector.
    import copy
    for i, key, value in [(1, "products", 0), (0, "calls", 1), (2, "lut", data["rows"][0]["lut"]),
                          (1, "raw", data["rows"][0]["raw"]), (1, "effective", data["rows"][0]["base"]),
                          (20, "grid", []), (24, "invalid_lut", [0,0,0]),
                          (2*CASES.index("grid"), "grid", data["rows"][0]["grid"])]:
        altered = copy.deepcopy(data)
        altered["rows"][i][key] = value
        try:
            verify(altered)
        except ValueError:
            continue
        raise ValueError(f"missed corruption {i} {key}")


def collect(build, root):
    exe = build / ("r49u.exe" if os.name == "nt" else "r49u")
    prepare(root)
    result = {"linear": digest(inputs().tobytes()), "pins": PINS, "exe": digest(exe.read_bytes()),
              "rows": [], "planes": {}}
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("SPK_")}
    for tag, cases in (("ordinary", CASES[:-1]), ("empty", CASES[-1:])):
        # Quarantine all-null channel in its own process and cache.
        with (root / (tag+".ndjson")).open("xb") as out, (root / (tag+".err")).open("xb") as err:
            subprocess.run([exe, *cases], cwd=root, stdout=out, stderr=err, env=env, timeout=25, check=True)
        need(not (root / (tag+".err")).read_bytes(), "native diagnostic")
        unchanged(root)
        rows = [json.loads(line) for line in (root / (tag+".ndjson")).read_bytes().splitlines()]
        need(len(rows) == 2*len(cases), "native row count")
        original = source()[FILM]
        for i, row in enumerate(rows):
            check_row(row, cases[i//2], MODES[i%2], original)
            observe(root, row, original, result["planes"])
            result["rows"].append(row)
    need(result["exe"] == digest(exe.read_bytes()), "binary changed")
    return result


if __name__ == "__main__":
    if sys.argv[1:] == ["replay"]:
        receipt = json.loads((HERE / "evidence.json").read_bytes())
    elif len(sys.argv) == 4 and sys.argv[1] == "capture":
        receipt = collect(Path(sys.argv[2]).resolve(), Path(sys.argv[3]).resolve())
    else:
        raise SystemExit("replay | capture BUILD UNUSED_OUTPUT")
    print(json.dumps(verify(receipt), indent=2))
    controls(receipt)
    if sys.argv[1] == "capture":
        put(Path(sys.argv[3]) / "evidence.json", canon(receipt)+b"\n")
    print("26 rows, 8 negative checks passed")
