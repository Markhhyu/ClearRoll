"""Two independent, predeclared training prefixes. All bounds are in bytes."""
from math import ceil, prod

import budget26 as old
import dir_nodes
import lifetime25
import phase
from ladder import check

M = 1 << 20
GRIDS = {
    "fir": ((6400, 3072), (6528, 3328), (6562, 3456), (3456, 6562)),
    "iir": ((6563, 3072), (6720, 3328), (6563, 3456), (3456, 6563)),
}
FIELDS = set(old.base.old.KEYS)


def vector(row):
    check(set(row) == FIELDS and all(type(v) is int and v >= 0 for v in row.values()), "bytes")


def envelope(arms):
    check(len(arms) == 2, "replicates")
    for arm in arms:
        vector(arm)
    return {k: max(a[k] for a in arms) for k in FIELDS}


def values(sample, dims, floor):
    phase.validate(sample, "T", dims, floor)
    # A multi-sample trace merge would overwrite stage peaks from the first arm.
    return old.base.envelope([sample])


def key(version, recipe, mode, observed):
    check(all(type(s) is str and s for s in (version, recipe, mode)), "identity")
    if observed is None:
        return version, recipe, mode, ()
    check(len(observed) == 2 and all(len(row) == 3 and
          all(x in ("fir", "iir", "off") for x in row) for row in observed), "kernel")
    return version, recipe, mode, tuple(tuple(row) for row in observed)


def limits(dims, route, fit=(), conservative=False):
    check(len(dims) == 2 and all(type(x) is int and x > 0 for x in dims), "shape")
    check(len(fit) in (0, 2), "training")
    if fit:
        check(route[-1] and fit[0][0] == fit[1][0] == route
              and 0 < prod(fit[0][1]) < prod(fit[1][1]) < prod(dims), "isolation")
        for _, _, obs in fit:
            vector(obs)
    reduced = not conservative and route[-1] == (("iir",) * 3,) * 2
    caps = {}
    for name, (n, offset) in old.slopes(dims, "iir" if reduced else "unknown").items():
        cap = 12 * prod(dims) * n + offset * M
        for _, shape, obs in fit:
            slack = (64 if name in old.base.old.ENGINE else 128) * M
            cap = max(cap, obs[name] + 12 * n * (prod(dims) - prod(shape)) + slack)
        caps[name] = cap
    return caps


def forecast(path, history, identity, high_water=()):
    """history contains measured identity, geometry and both vectors in order.

    Predict using the assigned path before launch. The observed path must be
    checked independently for both runs before accepting a calibration point.
    """
    check(path in GRIDS and len(history) < 4 and len(identity) == 3, "prefix")
    route = key(*identity, [[path] * 3] * 2)
    shapes = GRIDS[path]
    size = shapes[len(history)]
    prior = [(24000000, 2871 * M), *high_water]
    training = []
    for i, (actual, dims, arms) in enumerate(history):
        check(tuple(dims) == shapes[i] and actual == route, "wrong key or order")
        obs = envelope(arms)
        prior.append((prod(dims), max(obs["peak"], obs["drop"])))
        if i < 2:
            training.append((actual, dims, obs))
    fit = training if len(training) == 2 else ()
    safe = limits(size, route, fit, True)
    model = limits(size, route, fit) if fit else None
    check(not model or all(model[k] <= safe[k] for k in FIELDS), "safety")
    check(all(type(n) is type(p) is int and min(n, p) > 0 for n, p in prior), "prior")
    required = max(*safe.values(), *((p * prod(size) + n - 1) // n for n, p in prior))
    return dict(dims=list(size), floor=max(4776, 1792 + (required + M - 1) // M),
                safety=safe, candidate=model)


def misses(obs, bound):
    vector(obs)
    vector(bound)
    return {name: value - bound[name] for name, value in obs.items() if value > bound[name]}


def parse(log):
    """Numeric dispatch metadata only. Keep kernel names, never host log lines."""
    result = dict(active=[], dispatch=[], barrier=[], issued=[], order=[])
    for line in log.splitlines():
        if line.startswith(b"d27 "):
            _, event, *words = line.decode("ascii").split()
            check(event in result, "event")
            result["order"].append([event, len(result[event])])
            text = 2 if event in ("active", "dispatch") else -1
            result[event].append([w if i == text else float(w) if event == "active" and i >= 9
                                  else int(w) for i, w in enumerate(words)])
    return result


def dispatch(dims, events, same_um=16):
    """Bind successful traces to the actual shader names and dispatch geometry."""
    w, h = dims
    check(len(events["active"]) == 10 and len(events["dispatch"]) == 20, "two passes")
    result = []
    maximum, backend = events["dispatch"][0][7], events["dispatch"][0][6]
    check(type(maximum) is int and maximum >= 65535 and backend in (0, 1), "adapter")
    index = 0
    for site in (2, 3, 5, 6):
        inter = site in (3, 6)
        for part in range(4 if inter else 1):
            a = events["active"][index]
            size = (30, 200 * .5360, 200 * 1.5236, 200 * 2.7684)[part] if inter else same_um
            sigma = size * max(w, h) / 35000
            expected = "fir" if sigma < 3 else "iir"
            check(len(a) == 12 and a[:8] == [site, part, expected, 1, 1, 1, w, h], "active")
            check(all(abs(s - sigma) < 1e-8 and (0 < s < 3) == (expected == "fir")
                      for s in a[9:]), "recipe")
            if not inter:
                result.append([expected] * 3)
            if expected == "fir":
                check(a[8] == int(3 * sigma + .5), "radius")
                work = (("spk_sep_fir_v_tiled", ceil(w / 16) * ceil(h / 16) * 256, 256),
                        ("spk_sep_fir_h_tiled", ceil(w / 256) * h * 256, 256))
            else:
                check(a[8] == 0, "radius")
                work = (("spk_iir_h_tiled", ceil(h / 32) * 128, 128),
                        ("spk_iir_df_acc", w * 3, 256))
            for axis, (name, count, lanes) in enumerate(work):
                cmd = events["dispatch"][2 * index + axis]
                check(len(cmd) == 11 and cmd[:4] == [site, part, name, count], "shader")
                groups = ceil(count / lanes)
                x = min(maximum, groups)
                check(cmd[4:8] == [x, ceil(groups / x), backend, maximum], "stripes")
                check(all(type(z) is int and z >= 0 for z in cmd[8:]) and cmd[8], "batch")
            index += 1
    return result


def dependencies(events):
    """Match each buffer dependency to its recorded command. WAR is execution-only."""
    pending, issued, matched = [], None, {}
    counts = dict.fromkeys(("active", "dispatch", "barrier", "issued"), 0)
    newest = (0, 0, 0)
    for kind, idx in events["order"]:
        check(counts[kind] == idx, "event index")
        counts[kind] += 1
        r = events[kind][idx]
        if kind == "barrier":
            check(issued is None and len(r) == 14, "scope")
            pending.append(r)
        elif kind == "issued":
            check(issued is None and len(r) == 8 and r[5] > 0, "duplicate barrier")
            issued = r
        elif kind == "dispatch":
            tag = r[:2] + r[8:]
            check(counts["active"] == idx // 2 + 1 and r[8] >= newest[0]
                  and r[9] >= newest[1] and r[10] > newest[2], "order")
            newest = tuple(r[8:])
            check(not pending or issued, "unissued")
            if issued:
                check(r[6] and issued[:5] == tag and issued[7] == 2048, "command")
                ordinal = 0
                for b in pending:
                    check(b[:2] + b[4:7] == tag and ordinal < b[7] <= issued[5], "dependency")
                    ordinal = b[7]
                    src, dst, prev, use, src_mask, dst_mask = b[8:]
                    check(src and src & issued[6] == src and dst == issued[7], "stages")
                    check(src_mask == prev & (64 | 4096) and
                          dst_mask == (use if src_mask else 0), "masks")
                matched[idx] = pending
            pending, issued = [], None
        else:
            check(not pending and not issued and counts["dispatch"] == 2 * idx, "axis order")
    check(not pending and not issued and all(counts[k] == len(events[k]) for k in counts), "tail")
    return matched


def war(events, links, site, alloc, write):
    idx = 1 if site == 2 else 11
    cmd = events["dispatch"][idx]
    check(cmd[6] == 1 and cmd[8:10] == alloc[8:10] == write[8:10]
          and alloc[0] <= cmd[10] < write[0], "batch")
    row, = [b for b in links.get(idx, []) if b[:4] == [site, 0, *alloc[4:6]]]
    check(row[8:] == [2048, 2048, 32, 64, 0, 0], "WAR scope")


def queued_reuse(events, links, edges, site, release, alloc, write):
    if release[8:10] == write[8:10]:
        war(events, links, site, alloc, write)
        return "execution"
    fence, = [e for e in edges if release[0] < e[0] < write[0] and e[3] == 6
              and e[4] == alloc[4] and e[8:10] == release[8:10]]
    check(fence[5] == (alloc if fence[0] > alloc[0] else release)[5] and
          fence[8] < write[8] and fence[9] < write[9] and not fence[7], "completion")
    return "fence"


def nodes(dims, record, sample, arm):
    data = record["nodes"]
    old_nodes, _ = lifetime25.split(data)
    index = dir_nodes.records(old_nodes, dims, sample["trace"])
    channels = dispatch(dims, record["events"])
    links = dependencies(record["events"])
    commands = record["events"]["dispatch"]
    writes = [e for e in old_nodes["edge"] if e[1] in (2, 3, 5, 6) and e[3] == 5]
    for i, (cmd, write) in enumerate(zip(commands, writes, strict=True)):
        check(cmd[:2] == write[1:3] and cmd[8:10] == write[8:10] and cmd[10] < write[0]
              and (i == 19 or write[0] <= commands[i + 1][10]), "dispatch write")
    fir = channels == [["fir"] * 3] * 2
    early = fir and arm == "E"
    status = lifetime25.physical_events(data["edge"], data["frame"][0][2], arm)
    peaks = {}
    for k, col in zip(("req", "cap", "reg", "heap"),
                      ("request", "capacity", "registered", "heap"), strict=True):
        values_at = {j: item[col] for j, item in index[k].items()}
        peak = max(values_at.values())
        peaks[k] = [peak, sorted(j for j in values_at if values_at[j] == peak)]
    loans = []
    for site in (2, 5):
        row = dir_nodes.lifetime(old_nodes, site)
        writes = [e for e in old_nodes["edge"] if e[1] == site and e[3] == 5]
        check(len(writes) == 2 and (writes[0][4] != writes[1][4]) == fir, "axis alias")
        check(row["reused"] == early, "physical reuse")
        if early:
            check(row["lastRead"] < row["release"] < row["nextAlloc"] < writes[1][0],
                  "last reader")
            alloc, = [e for e in old_nodes["edge"] if e[0] == row["nextAlloc"]]
            check(alloc[3] == 2 and alloc[4:6] == writes[1][4:6], "loan")
            if row["queued"]:
                release, = [e for e in old_nodes["edge"] if e[0] == row["release"]]
                row["protection"] = queued_reuse(record["events"], links, data["edge"],
                                                  site, release, alloc, writes[1])
        else:
            check(row["release"] > writes[1][0], "late release")
        loans.append(row)
    return dict(channels=channels, peaks=peaks, loans=loans, **status)
