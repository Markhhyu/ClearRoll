"""RAW-02J structural audit. Reads exactly the public H and rejected I tables.

No synthesis of new densities. A contact means nonzero interpolation weight
at an endpoint. It says nothing about the magnitude or sign of a repair.
"""
import argparse
from collections import Counter
from functools import lru_cache
import json
from pathlib import Path

import numpy as np

import raw02j_chroma as color
from raw02j_chroma import original as d, prior, require, scan, sample

BITS = d.BITS


def triplet(x):
    return tuple(map(int, x))


def corners(base):
    return tuple(tuple(a+b for a, b in zip(base, delta)) for delta in BITS)


def endpoints(q):
    """All cells use floor + 000..111. Exclude zero weights even on a seam."""
    cell = np.floor(q).astype(int)
    frac = np.asarray(q) - cell
    require(cell.shape == (3,) and cell.min() >= 0 and cell.max() < 64, "invalid endpoint")
    w = np.where(color.BITS, frac, 1-frac).prod(axis=1)
    return {p: float(x) for p, x in zip(corners(triplet(cell)), w) if x > 0}


def cover(edges, cap):
    """Exact minimum cardinality for structural incidence only.

    Remove duplicate and superset constraints. Branch on one still uncovered
    edge: every cover must select one of its vertices. A vertex hitting a subset
    of another vertex's remaining edges is dominated. Return one witness.
    """
    clipped = {frozenset(p for p in e if max(p) <= cap) for e in edges}
    if not clipped or frozenset() in clipped:
        return None
    families = [e for e in clipped if not any(f < e for f in clipped)]
    families.sort(key=lambda a: (len(a), sorted(a)))
    hits = {}
    for i, e in enumerate(families):
        for v in e:
            hits[v] = hits.get(v, 0) | (1 << i)

    @lru_cache(None)
    def visit(mask):
        if not mask:
            return ()
        idx = (mask & -mask).bit_length()-1
        choices = {mask & ~hits[v]: v for v in sorted(families[idx])}
        return min(((v,) + visit(m) for m, v in choices.items()
                    if not any((m & n) == n and n != m for n in choices)),
                   key=lambda sol: (len(sol), sol))

    return sorted(visit((1 << len(families))-1))


def sources():
    import raw02j_scope as scope
    e = scope.load_evidence()
    data = e["result"]
    require(d.digest(e["source"]) == d.IDENTITY["file_sha256"] == data["source"] and
            d.digest(e["data"]) == data["derived"] and data["constants"] == d.IDENTITY["constants"]
            and d.digest(prior.GRID.read_bytes().replace(b"\r\n", b"\n")) == data["inputs"] == prior.GRID_PIN, "identity")
    require(d.region(e["source"], e["data"]) == (e["changed"], e["cells"]), "locality")
    return e


def failures(e, tag):
    """G3 including every cumulative drawdown, even while recovering."""
    k, volume = e["constants"], e[tag]
    rows, trajectory = d.patch_report(e["grids"], k, e["old"], volume)
    counts = {}
    items = []

    def add(name, x, delta, a, b):
        # Gray endpoints are medians of 36 values: all are potential voters.
        pts = [np.unique(np.atleast_2d(q), axis=0) for q in (a, b)]
        edge = set().union(*(endpoints(q).keys() for arr in pts for q in arr))
        items.append(dict(family=name, index=int(x), dy=float(delta),
                          q0=pts[0].tolist(), q1=pts[1].tolist(), active=sorted(edge)))

    for mode in d.START:
        seq = range(-8, -3)
        values = [next(r["new_y"] for r in rows if r["mode"] == mode and
                       r["patch"] == f"gray_{i}") for i in seq]
        counts[mode] = 4
        for i, delta in zip(seq, np.diff(values)):
            if delta < 1e-6:
                add(mode, i, delta, trajectory[mode, i], trajectory[mode, i+1])

    def line(name, q, step, fall):
        y = scan(sample(q, d.UNITS, volume)["paper"], k)[:, 1].astype(float)
        counts[name] = len(q)-1
        for i in np.flatnonzero(np.diff(y) < -step):
            add(name+"/step", i, y[i+1]-y[i], q[i], q[i+1])
        for i in np.flatnonzero(np.maximum.accumulate(y)-y > fall):
            peak = np.argmax(y[:i+1])
            add(name+"/fall", i, y[i]-y[peak], q[peak], q[i])

    def positive(rate):
        return k["lo"][0]+np.arange(14*rate+1, dtype="f")[:, None]/(rate*64*k["inv_span"][0])

    def grid(p):
        return (p-k["lo"])*k["inv_span"]*64

    line("equal", grid(positive(32)), 1e-6, 2e-6)
    line("index", np.repeat((np.arange(449, dtype="f")/32)[:, None], 3, 1), 1e-6, 2e-6)
    for j, off in enumerate(prior.OFFSETS, 1):
        for s in (1, -1):
            p = positive(16)+s*np.array(off, "f")
            line(f"offset{s*j:+}", grid(p[(p >= k["lo"]).all(axis=1)]), 5e-6, 1e-5)

    bases = [p for p in d.product(range(13), repeat=3) if max(p)-min(p) <= 1]
    fractions = np.array(list(d.product([.25, .5, .75], repeat=3)), "f")
    q = (np.array(bases, "f")[:, None]+fractions).reshape(-1, 3)
    p = q/(64*k["inv_span"])+k["lo"]
    a, b = [sample(t, k, volume) for t in (p, p+.005)]
    delta = scan(b["paper"], k)[:, 1]-scan(a["paper"], k)[:, 1]
    require(np.array_equal(a["cell"], b["cell"]) and np.array_equal(a["cell"], np.floor(q)),
            "local probe crossed a cell")
    counts["local"] = len(q)
    for i in np.flatnonzero(delta < -5e-6):
        add("local", i, delta[i], a["q"][i], b["q"][i])
    return counts, items, bases, delta.reshape(-1, 27), rows


def structural(items):
    edges = {frozenset(r["active"]) for r in items}
    radius = max(min(map(max, edge)) for edge in edges)
    witness = cover(edges, 12)
    require(witness and all(edge.intersection(witness) for edge in edges), "unreachable")
    return dict(violations=len(items), by_family=dict(sorted(Counter(
        r["family"] for r in items).items())), distinct_edges=len(edges),
        min_radius=radius, min_size=len(witness), witness=witness,
        at_min_radius=cover(edges, radius))


def footprints(e, items):
    old = {p for p in d.REGION if len(set(p)) > 1}
    active = {v for row in items for v in row['active'] if max(v) <= 12}
    untouched = [row for row in items if old.isdisjoint(row["active"])]
    cells = color.neighbors(sorted(active))
    return dict(unreachable_in_I=len(untouched),
                unreachable_by_family=dict(sorted(Counter(r["family"] for r in untouched).items())),
                vertices=len(active), radius=max(map(max, active)), cells=len(cells),
                max_spread=max(max(p)-min(p) for p in active),
                chroma=color.coverage(cells, sorted(active), e["old"], e["constants"]),
                bound=color.enclose(cells, e["old"], e["constants"], limit=2.95))


# Historical peak-only preflight and final all-prefix preflight. These are
# index lists, not fitted values. No model was developed on either support.
PEAK_ONLY = [(1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 1, 2), (1, 2, 1), (1, 2, 2), (2, 2, 1), (3, 2, 2),
             (3, 2, 3), (3, 3, 2), (3, 4, 3), (3, 4, 4), (4, 4, 4), (5, 3, 3), (5, 4, 3), (5, 5, 5),
             (5, 5, 6), (5, 6, 5), (5, 6, 6), (6, 6, 6), (7, 7, 7), (7, 8, 7), (7, 8, 8), (8, 8, 8)]
PROPOSED = [(1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 1, 2), (1, 2, 2), (2, 1, 2), (2, 2, 1), (2, 2, 2),
            (3, 1, 1), (3, 3, 3), (3, 3, 4), (3, 4, 3), (3, 4, 4), (4, 3, 3), (4, 4, 4), (5, 3, 3),
            (5, 4, 3), (5, 5, 5), (5, 5, 6), (5, 6, 5), (5, 6, 6), (6, 6, 6), (7, 7, 7), (7, 8, 7),
            (7, 8, 8), (8, 8, 8)]


def mask(base, support):
    return "".join("1" if p in support else "0" for p in corners(base))


def ledger(e, support, cells, before, after):
    """Row-level decomposition of the original 810 plus extended controls."""
    paired, failures_i, summaries = [], [], []
    fractions = list(d.product((.25, .5, .75), repeat=3))
    for base, a, b in zip(cells, before, after):
        counts = Counter()
        for frac, ya, yb in zip(fractions, a, b):
            state = (("pass", "introduced"), ("resolved", "persistent"))[
                int(ya < -5e-6)][int(yb < -5e-6)]
            counts[state] += 1
            if base in e["cells"]:
                paired.append(state)
            if state in ("introduced", "persistent") and base in e["cells"]:
                failures_i.append(dict(i=base[0], j=base[1], k=base[2],
                                       fx=frac[0], fy=frac[1], fz=frac[2], status=state,
                                       H_dY=float(ya), I_dY=float(yb),
                                       I_bits="b"+mask(base, e["changed"]),
                                       J_bits="b"+mask(base, support)))
        summaries.append(dict(i=base[0], j=base[1], k=base[2],
                              I_nominated=int(base in d.CELLS), I_active=int(base in e["cells"]),
                              J_active=int("1" in mask(base, support)),
                              H_worst=float(a.min()), I_worst=float(b.min()),
                              **{k: counts[k] for k in ("introduced", "persistent", "resolved", "pass")}))
    require(Counter(paired) == {"introduced": 89, "persistent": 92, "resolved": 321, "pass": 308}
            and all((r["i"], r["j"], r["k"]) not in d.CELLS for r in failures_i), "I pairing")
    return summaries, failures_i


def links(support):
    """All incident cells and face neighbors. Exclude the volume's outer walls."""
    out = []
    active = {triplet(c) for c in color.neighbors(support)}
    for base in sorted(active):
        def code(v):
            return ".".join(map(str, v))
        adjacent = [triplet(base+s*step) for step in np.eye(3, dtype=int) for s in (-1, 1)]
        shared = sorted(active.intersection(adjacent))
        exterior = [c for c in adjacent if min(c) >= 0 and c not in active]
        other = set().union(*(set(corners(p)) for p in exterior))
        require(not other.intersection(support), "missing incident cell")
        out.append(dict(cell=code(base), corners=" ".join(map(code, corners(base))),
                        active="b"+mask(base, support), dof=3*mask(base, support).count("1"),
                        shared=" ".join(map(code, shared)), exterior=" ".join(map(code, exterior)),
                        walls=6-len(exterior)-len(shared)))
    return out


def segments(e):
    result = []
    for i in range(4, 8):
        q = np.repeat((np.arange(i*32, (i+1)*32+1, dtype="f")/32)[:, None], 3, 1)
        old, new = [d.curve_stats(q, e["constants"], e[k]) for k in ("old", "new")]
        active = endpoints(np.full(3, new["peak_q0"]))
        result.append(dict(start=i, end=i+1, peak=new["peak_q0"], H_drop=old["fall"],
                           I_drop=new["fall"], I_min_step=new["min_step"],
                           I_weight=sum(w for v, w in active.items() if v in e["changed"]),
                           I_mutable="b"+mask((i,)*3, {v for v in d.REGION if len(set(v)) > 1}),
                           J_support="b"+mask((i,)*3, PROPOSED)))
    return result


def write_details(out, a, b):
    """Lossless endpoint graph. Coordinates, even zero-weight corners, are recoverable."""
    keys = [{(r["family"], r["index"]) for r in rows} for rows in (a, b)]
    require(len(keys[0]) == len(a) and len(keys[1]) == len(b), "duplicate row")
    shared = keys[0] & keys[1]
    with (out/"prefix-and-step.jsonl").open("x", encoding="utf8", newline="\n") as f:
        for tag, rr in (("H", a), ("I", b)):
            for row in rr:
                common = (row["family"], row["index"]) in shared
                hit = sorted(set(PROPOSED).intersection(row["active"]))
                f.write(json.dumps(dict(row, table=tag, both=common, support=hit,
                                        dof=3*len(hit)), allow_nan=False)+"\n")
    return dict(both=len(keys[0] & keys[1]), H_only=len(keys[0]-keys[1]),
                I_only=len(keys[1]-keys[0]))


def run(out):
    import raw02j_joint as joint
    import raw02j_witness as proof

    require(not out.exists(), "output already exists")
    e = sources()
    k, vol = e["constants"], e["old"]
    report = joint.joint_analysis()
    s = report["original_support"]
    require(sorted(map(triplet, s["capacity_support"])) == PROPOSED and
            s["capacity_inclusion_minimal"] and s["capacity_fail"] == 0, "support drift")
    cells = color.neighbors(PROPOSED)
    require(set(map(triplet, cells)) == set(map(triplet, s["affected_cells"])), "closure")
    counts, a, bases, before, h_rows = failures(e, "old")
    _, b, _, after, i_rows = failures(e, "new")
    require(len(a) == 2747 and len(b) == 728, "G3 count")
    summary, paired = ledger(e, PROPOSED, bases, before, after)
    optical = {}
    for label, rr in (("H", h_rows), ("I", i_rows)):
        issues = []
        optical[label] = dict(prior.check_gray(rr, issues), flags=issues)
    prior_core = {r["mode"]+"/"+r["patch"]: r["q_failed"] for r in i_rows
                  if r["core"] and r["q_failed"]}
    extra = sum(r["q_failed"] for r in i_rows if not r["core"])
    strict = [r["mode"]+"/"+r["patch"] for r in i_rows
              if r["core"] and r["old_cpu_gpu_paper"] > 2e-6]
    require(prior_core == d.IDENTITY["coordinate_exceptions"] and extra == 65 and
            strict == d.IDENTITY["strict_paper_exceptions"], "precision drift")
    early = proof.single(k, vol, a, PEAK_ONLY)
    final = proof.single(k, vol, a, PROPOSED)
    certificate = proof.pair(k, vol, PROPOSED)
    require(certificate["conflict"] and len(early) == 6 and not final, "capacity witnesses")
    untouched = [dict(family=t["family"], index=t["index"])
                 for t in b if set(PROPOSED).isdisjoint(t["active"])]
    require(len(untouched) == 2 and all(set(PROPOSED).intersection(t["active"]) for t in a),
            "support verification")
    evidence = dict(decision="STOP_BEFORE_GENERATION", candidate_generated=False,
                    gpu_measured=False, real_measured=False, product_eligible=False,
                    steps=counts, lines_and_gray=structural([t for t in a if t["family"] != "local"]),
                    H=structural(a), I=structural(b), union=structural(a+b),
                    union_footprint=footprints(e, a+b), untouchable_I_only=untouched,
                    optical=optical, prior_core=prior_core, prior_extra=extra, prior_strict=strict,
                    peak_only_conflicts=early, single_row_conflicts=final, certificate=certificate,
                    support=PROPOSED, seams=d.seams(list(map(triplet, cells)), vol, vol),
                    capacity_witnesses=s["capacity_witnesses"],
                    tiers=color.tiers(e, PROPOSED), I_color=color.tiers(e, e["changed"], True),
                    panel=color.panel(vol, k, PROPOSED),
                    interior=color.coverage(cells, PROPOSED, vol, k),
                    bound=color.enclose(cells, vol, k, limit=2.4))
    require(evidence["bound"]["enclosed"] and not evidence["interior"]["c3"], "C3 coverage")
    out.mkdir()
    evidence["row_pairs"] = write_details(out, a, b)
    for label, rr in (("CELLS", summary), ("PAIRED", paired), ("FACES", links(PROPOSED)),
                      ("INDEX", segments(e))):
        prior.save_csv(out/f"RAW02J-{label}.csv", rr)
    (out/"RAW02J-RESULT.json").write_text(
        json.dumps(evidence, indent=2, allow_nan=False)+"\n", encoding="utf8", newline="\n")
    return evidence


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    report = run(parser.parse_args().out)
    print(report["decision"], report["certificate"]["conditional_upper"])
    raise SystemExit(2)
