"""Verify the single synthetic GPU batch, including the restored original."""
import argparse
from collections import defaultdict
import json
from pathlib import Path

import numpy as np
import tifffile

import raw02k_gpu as run
from raw02k_table import scope, require, chroma
from raw02k_verify import DIGEST
import diagnose


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def pair_inventory():
    pairs = set()
    for mode, _, _ in run.baseline.CASES:
        for phase in run.PHASES:
            for role in "UH":
                pairs.add((phase+mode+"X", phase+mode+role))
        for role in run.ROLES:
            pairs.add(("A"+mode+role, "R"+mode+role))
    return pairs


def check_batch(root, batch):
    completed, health = [read(batch/name) for name in ("completed.json", "health.json")]
    expected = {p+m+a for p in run.PHASES for m, _, _ in run.baseline.CASES for a in run.ROLES}
    require(health == dict(event4101=0, loss=0, count=36) and set(completed["rows"]) == expected,
            "inventory or system health")
    require(run.trust(root) == completed["bindings"], "build drift")
    pairs = pair_inventory()
    require(len(completed["pairs"]) == len(pairs) == 36 and
            set(map(tuple, completed["pairs"])) == pairs, "pairs")
    for left, right in sorted(pairs):
        run.exact(batch, left, right)
    preflight = read(batch/"preflight.json")
    require(preflight["ok"] and preflight["owns_gate"] and preflight["clear_of_known_jobs"]
            and preflight["cpu_window_ms"] == 50, "preflight")
    iccs, hardware, watches, heaps = set(), set(), [], []
    for label in sorted(expected):
        work = batch/label
        rec = read(work/"run.json")
        w = rec["watch"]
        role = "X" if label[-1] == "X" else "H"
        cfg = run.config(root, label[0], role)
        require(rec["label"] == label and rec["gate_run"] == preflight["gate_run"] and
                rec["process_version"] == 2 and not rec["no_film"] and
                rec["hello"]["backend"]["api"] == "vulkan" and
                Path(rec["hello"]["resources_dir"]).resolve() == Path(cfg["resources"]),
                "device arm")
        hardware.add(rec["hello"]["backend"]["device_name"])
        audit = run.baseline.audit(run.driver, rec, work, role == "H")
        require(dict(watch=w, heaps=audit) == completed["rows"][label] and w["complete"] and
                w["last_complete"] and w["drain_points"] >= 3 and not w["flags"] and
                rec["admission"]["cpu_window_ms"] == 50, "telemetry")
        if label == "ArX":
            require(rec["admission"]["batch_idle"] and w["idle_points"] >= 60, "idle")
        if role == "H":
            heaps.append(audit)
        watches.append(w)
        canvases = [(work/f"view_{i}.u16").read_bytes() for i in (1, 3)]
        require(canvases[0] == canvases[1] and len(canvases[0]) == 768*512*8, "repeat preview")
        raw = np.frombuffer(canvases[0], "<u2").reshape(-1, 4)[:, :3].tobytes()
        for i in (4, 5):
            pixels = run.driver.parse_tiff_rgb(work/f"export_{i}.tif")
            require(pixels["raw"] == raw and pixels["icc"], "view/export")
            iccs.add(pixels["icc"])
    require(len(hardware) == len(iccs) == 1 and all(hardware), "hardware or ICC drift")
    return dict(processes=len(expected), exact_pairs=len(pairs), requests=5*len(expected),
                view_export_channel_differences=0, health=health, distinct_devices=len(hardware),
                icc_bytes=len(next(iter(iccs))), idle_samples=completed["rows"]["ArX"]["watch"]["idle_points"],
                monitor_samples=sum(w["samples"] for w in watches),
                min_drain=min(w["drain_points"] for w in watches),
                max_temperature_c=max(w["max_temp_c"] for w in watches),
                max_vram_mib=max(w["max_vram_used_mib"] for w in watches),
                max_device_heap_mib=max(row["device_peak_mib"] for row in heaps),
                max_nonlocal_mib=max(row["nonlocal_peak_mib"] for row in heaps),
                bindings=completed["bindings"])


def same(a, b):
    return a.shape == b.shape and a.dtype == b.dtype and a.tobytes() == b.tobytes()


def metric(x):
    return float(np.median(x[:, 1].astype(float)))


def analyze(root, batch):
    verified = check_batch(root, batch)
    e, _, data, _ = run.verified.published()
    masks = (e["old"].view("<u4") != scope.d.volume(data).view("<u4")).any(axis=3)
    rows, errors, strict, identities = [], [], defaultdict(list), {}
    failures, counts = defaultdict(int), defaultdict(int)
    maxima, surface, extra = defaultdict(float), {}, {}
    guard_n = 0
    for mode, fixture, ev in run.baseline.CASES:
        captures = {}
        for phase in run.PHASES:
            work = batch/(phase+mode+"H")
            volume, k, gpu, proof = run.read_capture(work, root, phase, mode, ev)
            require(proof["file_sha256"] == (DIGEST if phase == "K" else run.ID["file_sha256"]),
                    "actual table")
            for key in ("file_sha256", "device_sha256", "catalog_pin", "bytes_uploaded"):
                require(identities.setdefault(phase, {}).setdefault(key, proof[key]) == proof[key], "device")
            captures[phase] = gpu
        a, b = captures["A"], captures["K"]
        require(all(same(a[tag], captures["R"][tag]) for tag in a), "restored GPU")
        require(all(same(a[tag], b[tag]) for tag in a if tag not in ("paper", "xyz", "trace_paper")),
                "upstream change")
        original, derivative = [tifffile.imread(batch/(phase+mode+"H")/"export_4.tif")
                                for phase in ("A", "K")]
        diff = abs(derivative.astype(int)-original.astype(int))
        surface[mode] = dict(pixels=int((diff != 0).any(axis=2).sum()), max_codes=int(diff.max()))
        kvol = scope.d.volume(data)
        cpu = diagnose.evaluate(b, k, kvol)
        hist = diagnose.evaluate(a, k, e["old"])
        for (m, name), sample in e["grids"].items():
            if m != mode:
                continue
            ix = sample["indices"]
            tag = m+"/"+name
            core = (m, name) in scope.d.CORE
            part = "core" if core else "extra"
            counts[part] += len(ix)
            for before, saved in (("negative", "negative"), ("q", "trace_q"), ("positive", "trace_positive"),
                                  ("xyz", "xyz"), ("paper", "paper")):
                require(same(a[before][ix], sample[saved]), f"H history {tag} {saved}")
            for key in ("a", "v", "positive", "raw", "clamped", "q", "paper", "xyz"):
                err = diagnose.error(cpu[key][ix], b[key][ix])
                maxima[key] = max(maxima[key], err)
                if key != "q" and err > (1e-6 if key == "xyz" else 1e-5):
                    errors.append(f"{tag} {key}")
            require(same(cpu["cell"][ix], b["cell"][ix]) and
                    same(cpu["outside"][ix], b["outside"][ix]), "grid")
            old_bad, bad = [(abs(c["q"][ix].astype(float)-g["q"][ix]) > 1e-5).any(axis=1)
                            for c, g in ((hist, a), (cpu, b))]
            require(same(old_bad, bad), "new q exception")
            failures[part] += int(bad.sum())
            for flag, ref, live in (("A", hist, a), ("K", cpu, b)):
                if diagnose.error(ref["paper"][ix], live["paper"][ix]) > 2.e-6:
                    strict[flag+"_"+part].append(tag)
            for key, ref, target, limit in (("sampling_only", cpu["sampling_only"], b["paper"], 1e-5),
                                            ("trace", b["trace_paper"], b["paper"], 1e-5),
                                            ("scan_only", cpu["scan_only"], b["xyz"], 1e-6)):
                error = diagnose.error(ref[ix], target[ix])
                maxima[key] = max(maxima[key], error)
                if error > limit:
                    errors.append(tag+" "+key)
            if core:
                select = np.zeros(len(b["q"]), bool)
                select[ix] = True
                selected, _ = diagnose.select(b, cpu, None, mode, name, select)
                selected.update(diagnose.deviations(b, cpu, k, kvol, select))
                diagnose.check_stages(selected)
            if core and m != "u":
                la, lb = [np.median(chroma.prior.lab(g["xyz"][ix]), axis=0) for g in (a, b)]
                c = float(np.linalg.norm(lb[1:]))
                de = float(np.linalg.norm(la-lb))
                if c > 2.2 or de > 2.5:
                    errors.append("gray color "+tag)
                rows.append(dict(mode=m, patch=name, old_y=metric(a["xyz"][ix]),
                                 new_y=metric(b["xyz"][ix]), optical_y=metric(sample["optical"]),
                                 c=c, de=de))
            protected = (m == "u" or name == "white" or name.startswith(("gray_+", "colour_")))
            coords = b["q"][ix]
            cell = np.minimum(coords.astype(int), 63)
            frac = coords - cell
            active = np.zeros(len(ix), bool)
            for bits in chroma.BITS:
                active |= masks[tuple((cell+bits).T)] & (np.where(bits, frac, 1-frac) > 0).all(axis=1)
            if protected:
                guard_n += len(ix)
            frozen = ix[~active] if not protected else ix
            if (not all(same(a[key][frozen], b[key][frozen]) for key in ("paper", "xyz")) or
                    diff[8::16, 8::16].reshape(-1, 3)[frozen].any()):
                errors.append("unaffected "+tag)
            if not core and not protected:
                extra[tag] = dict(affected=int(active.sum()),
                                  max_xyz=diagnose.error(a["xyz"][ix], b["xyz"][ix]))
    require(counts == {"core": 1920, "extra": 2052} and failures == {"core": 7, "extra": 65}
            and guard_n == 3000 and len(rows) == 15, "grid or exception count")
    require(strict["A_core"] == run.ID["strict_paper_exceptions"], "historical exceptions")
    for part in ("core", "extra"):
        if set(strict["K_"+part]) - set(strict["A_"+part]):
            errors.append("new strict paper "+part)
    require(identities["A"] == identities["R"], "restored identity")
    gray = chroma.prior.check_gray(rows, errors)
    return dict(batch=verified, identity=identities, points=dict(counts), q_failures=dict(failures),
                strict=dict(strict), maxima=dict(maxima), protected=guard_n, gray=gray, blocks=rows,
                extra=extra, surface=surface, errors=errors)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("prepared", "batch", "report"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    receipt = analyze(args.prepared.resolve(), args.batch.resolve())
    with args.report.open("x", encoding="utf-8", newline="\n") as file:
        json.dump(receipt, file, indent=2, sort_keys=True, allow_nan=False)
        file.write("\n")
    for key in ("maxima", "q_failures", "strict", "surface", "errors"):
        print(key, receipt[key])
    raise SystemExit(2 if receipt["errors"] else 0)
