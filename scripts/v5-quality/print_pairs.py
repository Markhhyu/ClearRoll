"""Connect CPU-derived constants to the recording double, never a live GPU receipt.

This checks which controls changed in the synthetic fixture. Neither matching
kernel labels nor a fingerprint establishes equality of negative image pixels.
"""
import json
from pathlib import Path
import struct
import tempfile

from print_head import measure, require
from print_study import LEFT, RIGHT, fnv1a64
from replay import unique
from test_print_path import replay

# Independent expectation for the expanded FP32 payload in the routing double.
TABLE = "18961f7e6acb3522"

# (paper, optical setup used to refresh constants, dispatch, actual hue node).
# A can refresh print constants without sampling the optical path.
ARMS = {"A": (LEFT, "F", "table", 0), "F": (LEFT, "F", "fused", 0),
        "S": (LEFT, "F", "split", 0), "D": (RIGHT, "D", "fused", 0),
        "E": (RIGHT, "E", "fused", 0), "H": (RIGHT, "E", "fused", 1)}


def setup_code(rows):
    """Let the actual CC calculation select a measured spectrum, not the arm name."""
    def literals(data):
        return ",".join(float(x).hex() for x in data)

    cases = []
    for key in "FDE":
        row = rows[key]
        cc = " && ".join(f"cc[{i}]=={float(v).hex()}" for i, v in enumerate(row["cc"]))
        cases.append(f"""if (stock2383=={str(key == 'F').lower()} && {cc}) {{
            light={{{literals(row['light'])}}};
            ixs={{{literals(row['ixs'])}}};
            fill3(print_gain_, {float(row['gain'][0]).hex()});
        }}""")
    return " else ".join(cases) + " else return false;"


def bits(values):
    return [struct.pack(">d", x).hex() for x in values]


def expected(arm, rows):
    paper, ref, route, hue = ARMS[arm]
    row = rows[ref]
    scan = "spk_spectral_epilogue"
    kernels = {"table": ["spk_minilab_image", scan],
               "split": [scan, "spk_print_exposure", "spk_curves", scan],
               "fused": ["spk_print_expose_develop", scan]}[route]
    if hue:
        kernels.append("spk_negative_hue")
    variants = [k + ("_linear_push" if k == "spk_minilab_image" else "_push") for k in kernels]
    return dict(arm=arm, paper=paper, pv=2, w=2, h=1, seq=1, origin=1, cached=0,
                negative_cached=0, route=route, map=0, kernels=",".join(kernels),
                variants=",".join(variants), table=TABLE if arm == "A" else "",
                hue_ready=int(paper == RIGHT), hue=hue,
                native_cc=bits(rows["F" if paper == LEFT else "E"]["cc"]), cc=bits(row["cc"]),
                light=fnv1a64(struct.pack("<81d", *row["light"])),
                ixs=fnv1a64(struct.pack("<243f", *row["ixs"])), gain=bits(row["gain"]),
                offset=bits(row["offset"]), exposure=bits([1]*3))


def matches(pair, want):
    # JSON canonicalization also distinguishes false from 0 and 1.0 from 1.
    full = [want, dict(want, seq=2, cached=1)]
    return json.dumps(pair, sort_keys=True, allow_nan=False) == json.dumps(full, sort_keys=True)


def check(directory, rows):
    first = {}
    rejected = 0
    references = {arm: expected(arm, rows) for arm in ARMS}
    for arm, want in references.items():
        lines = (directory / f"{arm}-hit.jsonl").read_text(encoding="utf-8").splitlines()
        pair = [json.loads(line, object_pairs_hook=unique) for line in lines]
        require(matches(pair, want), f"unexpected {arm} trace")
        first[arm] = pair[0]
        for bad in (pair[::-1], pair[:1], [dict(pair[0], cached=False), pair[1]],
                    [pair[0], dict(pair[1], origin=2)], [pair[0], dict(pair[1], negative_cached=1)]):
            require(not matches(bad, want), "accepted invalid generation")
            rejected += 1
        # A consistently wrong pack/dispatch in both generations must still fail.
        for k in ("table", "cc", "light", "ixs", "gain", "hue", "variants"):
            other = next(r[k] for r in references.values() if r[k] != want[k])
            require(not matches([dict(row, **{k: other}) for row in pair], want), "accepted " + k)
            rejected += 1

    changes = {}
    for a, b in ("AF", "FD", "DE", "EH", "FS", "FE", "AH"):
        # The filter pack and the resulting light must move together.
        changed = {key for key in first[a] if first[a][key] != first[b][key]}
        require(("cc" in changed) == ("light" in changed), "effective filters")
        changes[a+b] = [k for k in ("paper", "route", "light", "hue") if k in changed]
    require(changes == {"AF": ["route"], "FD": ["paper"], "DE": ["light"], "EH": ["hue"],
                        "FS": ["route"], "FE": ["paper", "light"],
                        "AH": ["paper", "route", "light", "hue"]}, "contrast")
    return {"synthetic_changes": changes, "mutations_rejected": rejected}


if __name__ == "__main__":
    rows, result = measure()
    with tempfile.TemporaryDirectory(prefix="print-pairs-") as tmp:
        path = Path(tmp) / "receipts"
        replay(path, setup=setup_code(rows))
        print(json.dumps({**result, **check(path, rows)}, indent=2))
