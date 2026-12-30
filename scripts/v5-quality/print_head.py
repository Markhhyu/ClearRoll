"""R-05. Cross two print stocks with two enlarger filter packs on the CPU.

Only the engine's 0.184 grey setup probe is used. No host or GPU required.
Run explicitly from a clean checkout with Python 3.11+ and g++ (C++20).
"""
from copy import deepcopy
from functools import cache
from hashlib import sha256
import json
from math import erfc, fsum, isclose, isfinite, log2
import os
from pathlib import Path
import subprocess
import tempfile

from print_study import LEFT, RIGHT, ROOT, catalog

CORE = ROOT / "engine/src/core"
RES = ROOT / "engine/resources"
CORE_TREE = "32930d89cdb24d1065e3508583f981fdcd44c2b1"
BLOB = "f2c06600606fa169171f58b6639d2669f372a2b39ebe9c72e3edeff5f6d7d31d"
UNITS = ("blob cam16 camera_ssf colour curves fuji_fourth_layer hanatos json numeric "
         "params printing profile silver_spectra spectral").split()
# (paper, source of neutral filters). X closes the other side of the square.
CELLS = {"F": (LEFT, LEFT), "D": (RIGHT, LEFT), "E": (RIGHT, RIGHT),
         "X": (LEFT, RIGHT), "return": (LEFT, LEFT)}
VALID = range(5, 76)  # 50D's measured spectral densities on the pinned 81-point grid


def require(ok, label):
    if not ok:
        raise ValueError(label)


def vector(v, n):
    return (type(v) is list and len(v) == n
            and all(type(x) in (float, int) and isfinite(x) for x in v))


def grey_stops(row):
    """Integrate from spectral samples and check the production gain independently."""
    for key, n in (("light", 81), ("sensitivity", 243), ("ixs", 243), ("gain", 3),
                   ("offset", 3), ("cc", 3)):
        require(vector(row[key], n), key)
    grey = row["grey"]
    require(len(grey) == 81 and grey == row["comp"] and vector(grey[5:76], 71)
            and all(grey[i] is None for i in range(81) if i not in VALID), "density")
    require(row["offset"] == [0] * 3, "preflash")
    for k, x in enumerate(row["ixs"]):
        expected = row["light"][k // 3] * row["sensitivity"][k] if k // 3 in VALID else 0
        require(x == expected, "spectral product")
    values = [fsum(10 ** -grey[i] * row["ixs"][3*i+c] for i in VALID) for c in range(3)]
    require(all(x > 0 for x in values), "response")
    gain = 1 / (values[0] * values[1] * values[2]) ** (1/3)
    require(all(isclose(g, gain, rel_tol=1e-12) for g in row["gain"]), "grey balance")
    return [log2(x * g) for x, g in zip(values, row["gain"], strict=True)]


@cache
def sensitivity(paper):
    data = json.loads((RES / f"profiles/{paper}.json").read_text(encoding="utf-8"))["data"]
    require(data["wavelengths"] == list(range(380, 781, 5)), "wavelengths")
    return [0.0 if x is None else 10 ** x for row in data["log_sensitivity"] for x in row]


def transmission(cc, wavelength):
    """Independent M/Y filter ratio for the pinned custom head (cyan is zero)."""
    c, m, y = cc
    require(c == 0, "cyan")
    magenta = (500 - wavelength if wavelength <= 550 else wavelength - 610) / 8
    yellow = (wavelength - 516) / 12
    # Use blocked fractions, without calling the production filtering code.
    return ((1 - 0.5 * erfc(magenta) * (1 - 10 ** (-m / 100))) *
            (1 - 0.5 * erfc(yellow) * (1 - 10 ** (-y / 100))))


def check_lights(f, e):
    # Same lamp and KG3. Compare the two effective spectra by cross multiplication
    # so wavelengths with zero source power need no special division rule.
    for wl, left, right in zip(range(380, 781, 5), f["light"], e["light"], strict=True):
        require(isclose(left * transmission(e["cc"], wl),
                        right * transmission(f["cc"], wl), rel_tol=1e-12), "filter transfer")


def compare(rows, assets):
    require(rows.keys() == CELLS.keys() and rows["F"] == rows["return"], "return")
    for label, (paper, head) in CELLS.items():
        row = rows[label]
        require(row["paper"] == paper and tuple(row["cc"]) == assets[head]["neutral_cc"],
                "stock or neutral")
        require(row["grey"] == rows["F"]["grey"], "negative")
    for label, (paper, head) in CELLS.items():
        row = rows[label]
        for other, (p, h) in CELLS.items():
            require((row["light"] == rows[other]["light"]) == (head == h), "effective light")
            require((row["sensitivity"] == rows[other]["sensitivity"]) == (paper == p),
                    "effective stock")
    values = {key: grey_stops(row) for key, row in rows.items()}
    check_lights(rows["F"], rows["E"])
    for label, (paper, _) in CELLS.items():
        require(all(isclose(a, b, rel_tol=1e-12) for a, b in
                    zip(rows[label]["sensitivity"], sensitivity(paper), strict=True)), "profile")
    diffs = {a + b: [y-x for x, y in zip(values[a], values[b], strict=True)]
             for a, b in ("FD", "DE", "FE", "FX", "XE")}
    diffs["interaction"] = [x-y for x, y in zip(diffs["XE"], diffs["FD"], strict=True)]
    return diffs


def counterexamples(rows, assets):
    def rejected(name, edit, expected):
        bad = deepcopy(rows)
        edit(bad)
        try:
            compare(bad, assets)
        except ValueError as e:
            if str(e) == expected:
                return name
            raise
        raise AssertionError(name)

    def swap_profiles(r):
        # Even a coherent relabelling of both material pairs must be detected.
        for a, b in (("D", "F"), ("E", "X")):
            r[a], r[b] = r[b], r[a]
            r[a]["paper"], r[b]["paper"] = RIGHT, LEFT
        r["return"] = deepcopy(r["F"])

    def swap_lights(r):
        # Swap the whole response at each stock while retaining plausible labels.
        for a, b in (("D", "E"), ("F", "X")):
            r[a], r[b] = r[b], r[a]
            r[a]["cc"], r[b]["cc"] = r[b]["cc"], r[a]["cc"]
        r["return"] = deepcopy(r["F"])

    return [
        rejected("stock labels swapped", swap_profiles, "profile"),
        rejected("whole light responses swapped", swap_lights, "filter transfer"),
        rejected("both changed", lambda r: r.update(D=r["E"]), "stock or neutral"),
        rejected("wrong light", lambda r: r["D"].update(light=r["E"]["light"]), "effective light"),
        rejected("stale sensitivity", lambda r: r["D"].update(sensitivity=r["F"]["sensitivity"]),
                 "effective stock"),
        rejected("negative drift", lambda r: r["E"]["grey"].__setitem__(27, 0), "negative"),
        rejected("invalid wavelength", lambda r: r["X"]["ixs"].__setitem__(0, 1), "spectral product"),
        rejected("wrong gain", lambda r: r["X"].update(gain=[1]*3), "grey balance"),
        rejected("no return", lambda r: r.pop("return"), "return"),
    ]


def measure():
    def git(*args):
        return subprocess.check_output(["git", "--no-optional-locks", *args], cwd=ROOT,
                                       timeout=30).strip()
    require(git("rev-parse", "HEAD:engine/src/core").decode() == CORE_TREE
            and not git("status", "--porcelain", "--ignored", "--", "engine/src/core"), "core")
    require(sha256((RES / "spektrafilm_constants.bin").read_bytes()).hexdigest() == BLOB,
            "constants")
    assets = catalog()
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("SPK_")}
    with tempfile.TemporaryDirectory(prefix="print-head-") as work:
        exe = Path(work) / ("head.exe" if os.name == "nt" else "head")
        subprocess.run(["g++", "-std=c++20", "-O1", "-ffp-contract=off", "-I", CORE,
                        Path(__file__).resolve().with_suffix(".cpp"),
                        *(CORE / (unit+".cpp") for unit in UNITS), "-o", exe],
                       check=True, cwd=work, env=env, timeout=180)
        first, second = [subprocess.check_output([exe, RES], cwd=work, env=env, timeout=30)
                         for _ in range(2)]
    require(first == second, "cold repeat")
    rows = json.loads(first)
    result = compare(rows, assets)
    return rows, {"optical_cpu_grey_stops": result,
                  "rejected": counterexamples(rows, assets)}


if __name__ == "__main__":
    print(json.dumps(measure()[1], indent=2))
