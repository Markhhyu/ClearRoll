"""Verify monitor records and render a compact, path-free R-13 G2 receipt."""
import argparse
import json
from pathlib import Path

import numpy as np

from replay import ORDER, chart, digest, old, require, verify
from metrics import EPS, errors, rms, worse
from model import opponents
from edge_scene import generate
from edge_score import paired
import edges
from rival import inspect


def load(file):
    return json.loads(file.read_bytes(), object_pairs_hook=old.decode_unique)


def resources(root, arms):
    all_rows, peaks, spans = [], [], []
    plan = load(root/"plan.json")
    require(plan["device"]["profile"] == "quality-only" and plan["device"]["backend"] == "physical",
            "wrong profile")
    for arm in arms:
        data = [json.loads(line) for line in (root/f"{arm}.jsonl").read_bytes().splitlines()]
        idle = [r for r in data if r["stage"] == "idle"]
        source = [r for r in data if r["stage"] == "source"]
        drain = [r for r in data if r["stage"] == "drain"]
        rgb = arm.endswith("-RGB")
        require(data == idle + source + drain and source and len(drain) >= 4 and
                len(idle) >= (145 if rgb else 25) and idle[-6]["elapsed_s"] >= (35 if rgb else 5),
                "incomplete sampling")
        baseline = max(x["vram_used_mib"] for x in idle[-5:])
        require(source[-1]["exit_code"] == 0 and source[-1]["elapsed_s"]-idle[-1]["elapsed_s"] < 119
                and drain[-1]["complete"] and drain[-2]["elapsed_s"]-drain[0]["elapsed_s"] <= 5
                and all(r["vram_used_mib"] <= baseline + 128 for r in drain[-3:]), "drain")
        for j, r in enumerate(data, 1):
            before = r["stage"] == "idle"
            require(r["seq"] == j and not r["breach_flags"] and 0 < r["gap_s"] <= 1 and
                    r["on_ac"] and r["temp_c"] < 85 and 0 <= r["cpu_load_pct"] <= 100 and
                    r["timing_claims_allowed"] is False and r["complete"] == (j == len(data)) and
                    min(r["physical_mib"], r["commit_mib"]) > (16384 if before else 6144) and
                    r["vram_used_mib"] < .78*r["vram_total_mib"], "resource record")
            if before:
                require(r["gpu_load_pct"] < 40 and r["vram_used_mib"]+1024 < .73*r["vram_total_mib"],
                        "headroom")
            else:
                require(r["vram_used_mib"] <= baseline+1024, "over budget")
        spans.append(np.ptp([x["vram_used_mib"] for x in idle]))
        peaks.append(max(x["vram_used_mib"] for x in source+drain)-baseline)
        all_rows.extend(data)
    return dict(samples=len(all_rows), max_gap=max(x["gap_s"] for x in all_rows),
                max_idle_span=int(max(spans)), max_sampled_increment=max(peaks),
                max_temperature=max(x["temp_c"] for x in all_rows),
                max_used=max(x["vram_used_mib"] for x in all_rows), min_available=min(
                    min(x["physical_mib"], x["commit_mib"]) for x in all_rows))



def read(root, role, name):
    if name in ("H", "T"):
        a = (root/f"derived-{role}"/(name+".f32")).read_bytes()
    else:
        a = (root/f"atlas-{role}"/(name+".bin")).read_bytes().split(b"\n", 1)[1]
    return np.frombuffer(a, dtype="<f4").reshape(chart.SHAPE)


def support():
    select = np.zeros(chart.SHAPE[:2], bool)
    for i, (axis, *_) in enumerate(chart.EDGES):
        p = (chart.X if axis == "x" else chart.Y)[chart.ROI]
        chart.tile(select, i)[chart.ROI] = abs(p) <= 3
    for i in range(len(chart.EDGES), chart.N):
        chart.tile(select, i)[chart.ROI] = True
    for i in range(chart.N, 72):
        zone = np.s_[26:37, 16:56] if i < 66 else np.s_[16:56, 16:56]
        chart.tile(select, i)[zone] = True
    return select


def difference(a, b, mask):
    err = abs(a.astype(float)-b)
    diff = (err > 3e-6).any(axis=2)
    y, x, _ = np.unravel_index(np.argmax(err), err.shape)
    return dict(peak=float(err.max()), pixels=int(diff.sum()), roi_max=float(err[mask].max()),
                roi_pixels=int(diff[mask].sum()), peak_xy=[int(x), int(y)])


def compare(gpu, soft):
    require(load(soft/"plan.json")["device"]["backend"] == "software", "baseline")
    require((gpu/"atlas.f32").read_bytes() == (soft/"atlas.f32").read_bytes(), "same input")
    mask = support()
    out = {}
    for role in old.ORDER:
        a, b = {}, {}
        for name in ("initial", "denoise", "both", "H", "T"):
            a[name] = read(gpu, role, name)
            b[name] = read(soft, role, name)
        delta = {name: difference(a[name], b[name], mask) for name in a}
        t_diff = (abs(a["T"].astype(float)-b["T"]) > 3e-6).any(axis=2)
        gate_diff = ((a["denoise"] == a["both"]).all(axis=2) != (b["denoise"] == b["both"]).all(axis=2))
        delta["T_exact_gate_diff_pixels"] = int((t_diff & gate_diff).sum())
        out[role] = delta
    return out


def constant_weight(root, role, rows, entries):
    """Necessary bounds only. V development tiles, no holdout. All three arms chose D."""
    d = read(root, role, "denoise")
    f = read(root, role, "both")
    limits, changes, baseline = [], [], []
    for i in range(0, 48, 6):
        require(all(rows[k]["choice"]["label"] == "V" for k in (i, i+1, i+2)), "not a fixed switch")
        mask = abs(entries[i][-1][chart.ROI]) <= 3.5

        def patch(frame, k):
            return chart.tile(frame, k)[chart.ROI][mask].astype(float)

        def noise(frame):
            return opponents(patch(frame, i+1)-patch(frame, i+2))/2

        start = noise(f)
        step = noise(d)-start
        require(abs(rms(start)-rows[i]["pairF"]["noise"]) <= 1e-12 and
                abs(rms(start+step)-rows[i]["pairK"]["noise"]) <= 1e-12, "noise replay")
        # The allowable interval contains zero by construction. Find its right end.
        a = float(np.mean(step**2))
        b = float(np.mean(start*step))
        c = float(np.mean(start**2))-(rms(start)+EPS)**2
        limit = min(1., (-b+np.sqrt(b*b-a*c))/a) if a else 1.
        require(rms(start+limit*step) <= rms(start)+EPS+1e-12, "endpoint")
        limits.append((float(limit), i))
        changes.append(float(abs(patch(d, i)-patch(f, i)).mean()))
        baseline.append(rows[i]["F"]["mae"])
    # The triangle inequality caps the mean error decrease at weight * mean |D-F|.
    weight, index = min(limits)
    ratio = float(np.mean(changes)/np.mean(baseline))
    return dict(max_weight_noise=weight, limiting_tile=index,
                min_weight_clean=.1/ratio, clean_gain_cap=weight*ratio)


def halfway(root, role, rows, entries, veto):
    """One exploratory midpoint, limited to the 64 development cells."""
    f = read(root, role, "both")
    d = read(root, role, "denoise")
    out = f.copy()
    fails = []
    gains = [[], [], []]
    for i, row in enumerate(rows):
        if row["choice"]["label"] == "V" and i not in veto:
            chart.tile(out, i)[:] = (chart.tile(f, i).astype(float)+chart.tile(d, i))/2
    for i, row in enumerate(rows):
        mask = abs(entries[i][-1][chart.ROI]) <= 3.5
        patch = chart.tile(out, i)[chart.ROI][mask].astype(float)
        target = entries[i][4][chart.ROI][mask]
        cur = errors(patch, target)
        if worse(cur, row["F"], ("mae", "peak", "chroma")):
            fails.append([i, "signal"])
        if row["kind"] == "ambiguous":
            require(np.array_equal(chart.tile(out, i), chart.tile(f, i)), "ambiguous fallback")
        if i < 48 and row["kind"] == "V":
            gains[i % 3].append([row["F"]["mae"], cur["mae"]])
        if i < 48 and i % 3 == 0 and worse(paired(out, i, mask), row["pairF"], ("noise", "bias")):
            fails.append([i, "pair"])
    require([len(g) for g in gains] == [8, 8, 8], "primary coverage")
    return dict(mean_mae_F_midpoint=np.mean(gains, axis=1).tolist(), failures=fails)


def signals(root, results):
    _, entries = generate(edges.HELD)
    rows = {}
    for role in old.LAYOUTS:
        r = results[role]
        choices = "".join(x["choice"]["label"] for x in r["rows"])
        mosaic = np.fromfile(root/f"atlas-{role}"/"mosaic.u16", dtype="<u2").reshape(chart.SHAPE[:2])
        dev = [chart.tile(mosaic, i)[chart.ROI] for i in range(64)]
        alerts = inspect(dev, old.LAYOUTS[role], r["rows"][:64])
        cases = []
        for i, problem in r["failures"]:
            row = r["rows"][i]
            pair = problem == "pair"
            cases.append([i, problem, row["pairF" if pair else "F"], row["pairK" if pair else "K"]])
        rows[role] = dict(classifier=r["classifier"], choices=choices, switch_pass=r["switch_pass"],
                          mean_mae_D_F_K=r["primary"], failures=cases, independent_shift_vetoes=alerts,
                          constant_weight=constant_weight(root, role, r["rows"][:48], entries[:48]),
                          exploratory=halfway(root, role, r["rows"][:64], entries[:64], {v[0] for v in alerts}))
    return rows


def summarize(gpu, soft, study):
    verify(gpu)
    verify(soft)
    edges.run(study, None)
    a, b = load(gpu/"plan.json"), load(study/"plan.json")
    require(a["gpu"] == b["gpu"] and a["device"] == b["device"], "device changed")
    g, s, e = (load(p/"report.json") for p in (gpu, soft, study))
    require(g["control"][0]["observed"] == e["RGB"]["mode"], "different precision")
    regressions = {}
    for role in old.ORDER:
        regressions[role] = {}
        for key in ("H", "T"):
            def verdict(report):
                row = report["atlas"][role]["decisions"][key]
                return {k: v for k, v in row.items() if k != "primary"}
            regressions[role][key] = verdict(g) == verdict(s)
    values = list(g["atlas"].values()) + list(e.values())
    return dict(sources=[a["source"], b["source"]], backend=a["device"]["backend"],
                receipts={k: digest(p/"complete.json") for k, p in zip(("gpu", "software", "edges"),
                                                                       (gpu, soft, study), strict=True)},
                sample_max=max((v.get("sample", v.get("sample_error")) or 0.) for v in values),
                reference_max=max(max(v["drift"]) for v in values),
                first=resources(gpu, ORDER), second=resources(study, ["atlas-"+r for r in old.ORDER]),
                old_counts=g["old"]["counts"], advance=g["advance"], same_decisions=regressions,
                software_difference=compare(gpu, soft), classification=signals(study, e))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("gpu", "software", "edges", "output"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    report = summarize(args.gpu.resolve(), args.software.resolve(), args.edges.resolve())
    with args.output.open("x", encoding="utf-8", newline="\n") as fp:
        json.dump(report, fp, indent=2, allow_nan=False)
        fp.write("\n")
