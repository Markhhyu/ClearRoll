"""RAW-02K public evidence, exact sparse patch and continuous coverage certificate."""

import csv
from hashlib import sha256
import io
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "raw02j"))
import raw02j_review as review
import raw02j_chroma as chroma
import raw02j_scope as scope
from synthetic_grid import require

HEADER = "i,j,k,old_hex,new_hex"
MAX_POINTS = 226
MAX_BOXES = 400
MAX_SHIFT = .45
CONFLICT = np.array([8, 8, 7])
SOURCE = "b62650ec01430f17755467b602f6cf10fb887666dbf358f386e7586bb2225d26"


def digest(payload):
    return sha256(payload).hexdigest()


def evidence():
    """The two *old* failure lists define the search envelope, not the solution."""
    e = review.sources()
    require(digest(e["source"]) == SOURCE, "base LUT")
    failed = [review.failures(e, tag)[1] for tag in ("old", "new")]
    require([len(rows) for rows in failed] == [2747, 728], "J preflight failures")
    pool = np.array(sorted({p for rows in failed for item in rows for p in item["active"]
                            if max(p) <= 12}), dtype=np.int32)
    require(digest(pool.astype("<i4").tobytes()) ==
            "e6c5feae8da5439a40c2aa2e1e95e95b7e2312587de4eb3ebbaaa7b7dbe463bd", "pool pin")
    cells = chroma.neighbors(pool)
    require(len(pool) == MAX_POINTS and len(cells) == MAX_BOXES and
            int(incident(pool).sum()) == 8, "J endpoint closure")
    return e, pool


def incident(points):
    return ((points >= CONFLICT) & (points <= CONFLICT + 1)).all(axis=1)


def validate(a, b, pool):
    require(digest(a) == SOURCE and a[:28] == b[:28], "LUT base/header")
    before, after = map(scope.d.volume, (a, b))
    require(after.min() >= 0 and after.max() <= 5, "density")
    points = np.argwhere((before.view("<u4") != after.view("<u4")).any(axis=-1))
    require(0 < len(points) <= MAX_POINTS and
            set(map(tuple, points)) <= set(map(tuple, pool)), "outside pool or empty")
    require(incident(points).sum() >= 2, "single corner in 887")
    delta = after[tuple(points.T)].astype(float) - before[tuple(points.T)]
    require(np.max(abs(delta)) <= MAX_SHIFT, "density shift")
    return points


def encode(a, b, pool):
    points = validate(a, b, pool)
    x, y = map(scope.d.volume, (a, b))
    rows = [HEADER] + [",".join([*(str(i) for i in p),
                                 x[tuple(p)].tobytes().hex(), y[tuple(p)].tobytes().hex()])
                       for p in points]
    return ("\n".join(rows) + "\n").encode("ascii")


def apply(data, delta, expected, pool, *, reverse=False):
    """Never writes a resource. Both ends are pinned, even for the inverse."""
    src, dst = (expected, SOURCE) if reverse else (SOURCE, expected)
    require(digest(data) == src, "unexpected input LUT")
    out = bytearray(data)
    volume = scope.d.volume(out)
    allowed = set(map(tuple, pool))
    rows = csv.reader(io.StringIO(delta.decode("ascii")), strict=True)
    require(next(rows, None) == HEADER.split(","), "bad delta header")
    last = (-1, -1, -1)
    for row in rows:
        require(len(row) == 5, "bad row")
        point = tuple(map(int, row[:3]))
        require(point > last and point in allowed, "order, duplicate or coordinate")
        last = point
        old, new = [bytes.fromhex(x) for x in row[3:]]
        if reverse:
            old, new = new, old
        require(volume[point].tobytes() == old and len(new) == 12 and old != new, "vertex")
        volume[point] = np.frombuffer(new, "<f4")
    result = bytes(out)
    require(digest(result) == dst, "output identity")
    a, b = (result, data) if reverse else (data, result)
    require(encode(a, b, pool) == delta, "noncanonical patch")
    return result


def rounding_margin(cells, vol, k):
    """Absolute D50 C* roundoff allowance on stored FP32 vertices at a fixed q.

    Positive trilinear path: three complements, multiplies and adds. Each
    spectral argument uses at most seven further roundings (including log2(10)).
    The integrated reference is bounded by summing absolute scanner weights.
    The nonnegative clamp and the Euclidean norm are 1-Lipschitz.
    """
    def gamma(n):
        nu = n * 2.**-24
        return nu / (1 - nu)

    require(np.array_equal(k["scan_ep"], [1, 1, 1, 0, 0, 0]), "scanner")
    corners = vol[tuple((cells[:, None] + chroma.BITS).transpose(2, 0, 1))].astype(float)
    dyes = k["scan_chd"].reshape(81, 3).astype(float)
    base = k["scan_base"].astype(float)
    weights = abs(k["scan_ixs"].reshape(81, 3).astype(float))
    d = corners @ dyes.T + base
    require(d.min() > -30 and d.max() < 30, "exponent input range")
    bound = np.max(abs(corners) @ abs(dyes.T), axis=1)
    arg = gamma(9)*bound + gamma(7)*((1 + gamma(9))*bound + abs(base))
    rel = np.exp(np.log(10.)*arg)*(1 + 2.**-20)*(1 + gamma(85)) - 1.
    xyz = (10.**(-d.min(axis=1))*rel) @ weights + gamma(85)*1e-10 + 1.e-14
    f = xyz / (3*chroma.DELTA**2*chroma.WHITE)
    return float(np.hypot(500*(f[:, 0]+f[:, 1]), 200*(f[:, 1]+f[:, 2])).max()) + 1.e-9


def certificate(points, vol, k):
    """Discrete absence alone never excludes high-chroma inputs."""
    cells = chroma.neighbors(points)
    margin = rounding_margin(cells, vol, k)
    # Keep the older Jensen bound and the FP32 allowance separate.
    box = chroma.enclose(cells, vol, k, limit=min(2.95, 3.-margin), depth=5)
    total = box["upper"] + margin
    return dict(cells=len(cells), real=box, fp32=margin, total=total,
                excludes_high=bool(box["enclosed"] and total < 3.))


def dense_grid(points):
    """Deduplicate all 9^3 samples incident on changed vertices with positive weight."""
    cells = chroma.neighbors(points)
    offsets = np.indices((9, 9, 9), dtype=np.int32).reshape(3, -1).T
    q = (cells[:, None]*8 + offsets).reshape(-1, 3)
    radix = 105
    require(q.min() >= 0 and q.max() < radix, "grid")
    keys = np.unique(q @ np.array([radix**2, radix, 1]))
    grid = np.stack(np.unravel_index(keys, (radix,)*3), axis=1)
    mask = np.zeros((15, 15, 15), bool)
    mask[tuple(points.T)] = True
    lower, upper = grid//8, (grid+7)//8
    keep = np.zeros(len(grid), bool)
    for corner in chroma.BITS:
        keep |= mask[tuple(np.where(corner, upper, lower).T)]
    return grid[keep].astype(np.float32) / 8
