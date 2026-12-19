"""Windows-only. All inputs generated from the two public CPU-study scenes."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

import numpy as np
from PIL import Image

import host
from replay import check, overlap_floor, regression, stats, summary
import telemetry
from trial import Study, MODEL, adapter, extract


def make(study, generated):
    rgb, photos = [], []
    for i in (0, 1):
        f = f"{i}.f32"
        shutil.copyfile(generated / f, study.inputs / f)
        a = np.fromfile(study.inputs / f, dtype="<f4").reshape(1024, 1024, 3)
        check(np.isfinite(a).all() and a.min() >= 0 and a.max() <= 1)
        rgb.append(a)
        photo = study.root / f"{i}.png"
        Image.fromarray(np.uint8(255 * a ** (1 / 2.2))).save(photo)
        photos.append(photo)
    return rgb, photos


def diagnostics(study):
    result = {}
    for ep in ("auto", "dml", "cpu"):
        r, data, _ = study.run(ep, ep, "01", "profile")
        row = extract(r, data)
        profile, session = r["profile"], r["session"]
        result[ep] = dict(nodes={k: profile[k] for k in (
            "totalNodes", "dmlNodes", "cpuNodes", "otherNodes", "dmlComputeNodes", "computeNodes",
            "literalComputeOpNodes", "dmlFusedNodes", "dmlNodeEvents", "dmlNodeDurMs")},
            threads=session["effectiveIntraThreads"], options=[v["value"] for v in session["setters"].values()],
            local=row["local"], ticks=row["ticks"], engine=row["engine"],
            devices=[a["adapterClass"] for a in r["dxgi"]["adapters"]])
    return result


def digest(out):
    return [hashlib.sha256((out / ("0." + ext)).read_bytes()).digest()
            for ext in ("prob", "mask", "sdf")]


def recovery(study):
    _, _, baseline = study.run("good", "dml", "0")
    _, _, cpu = study.run("cpu", "cpu", "0")
    _, _, invalid = study.run("invalid", "dml", "0", "invalid")
    check(digest(cpu) == digest(invalid))
    broken = study.root / "broken"
    broken.mkdir()
    answers = {}
    for key, args in (("missing", dict(model=broken / "missing.onnx")),
                      ("channels", dict(inputs=broken)), ("nan", dict(inputs=broken)),
                      ("inf", dict(inputs=broken)), ("noRuntime", dict(ort=broken))):
        if key in ("channels", "nan", "inf"):
            a = np.zeros((1024, 1024, 2 if key == "channels" else 3), dtype="<f4")
            if key != "channels":
                a[0, 0, 0] = float(key)
            a.tofile(broken / "0.f32")
        answers[key] = study.run(key, "dml", "0", reject=True, **args)
    started = time.monotonic()
    interrupted = study.run("cancel", "dml", "01" * 12,
                            cancel=lambda: time.monotonic() - started >= .8)
    check(not list((study.root / "cancel").rglob("*.prob")))
    _, _, after = study.run("after", "dml", "0")
    check(digest(after) == digest(baseline))
    return dict(preflightRejected=answers, cpuFallbackIdentical=True,
                recovered=True, cancelMs=interrupted["cancelMs"])


def compete(study, photo, count):
    reference, rows = {}, []
    for i, together in enumerate([False, True, True, False, False, True, True, False]):
        work = study.root / f"render{i}"
        work.mkdir()
        with host.Host(study.build, work, study.ort, MODEL, study.stop) as h:
            h.open(photo)
            def render(j):
                delta = {"exposure_compensation_ev": .5 if j % 2 else -.5}
                h.rpc("set_params", session=h.sid, delta=delta)
                params, _, _ = h.rpc("get_params", session=h.sid)
                check(params["params"]["exposure_compensation_ev"] == next(iter(delta.values())))
                begin = time.perf_counter()
                _, _, image, ms, _ = h.view(j + 1)
                end = time.perf_counter()
                fingerprint = hashlib.sha256(image).digest()
                check(reference.setdefault(j % 2, fingerprint) == fingerprint)
                check(len(set(reference.values())) == len(reference))
                return begin, end, ms

            render(0)
            render(1)
            luid_before = telemetry.readings(study.monitor.query, [h.proc.pid])[h.proc.pid]
            pre = [render(j) for j in range(2, 6)]
            def run():
                measured = study.run(f"infer{i}", "dml", "01" * 6, other=h.proc)
                return *measured, (time.perf_counter() - begin) * 1000
            begin = time.perf_counter()
            if together:
                with ThreadPoolExecutor(max_workers=1) as pool:
                    job = pool.submit(run)
                    frames = [render(j) for j in range(6, 6 + count)]
                    r, data, out, upper = job.result(timeout=240)
            else:
                r, data, out, upper = run()
                frames = [render(j) for j in range(6, 6 + count)]
            post = [render(j) for j in range(6 + count, 10 + count)]
            device = adapter(r)
            check(device in luid_before and luid_before[device].get("local", 0) > 0)
            row = extract(r, data)
            vk = data["gpu"][1].get(device, {})
            if together:
                check(vk.get("ticks", 0) > luid_before[device].get("ticks", 0))
            end = time.perf_counter()
            # An open cannot precede submission, and all calls must finish
            # before run() returns. Bound overlap without assuming aligned clocks.
            windows = []
            for c in r["calls"]:
                t = c["timing"]
                left = t["elapsedSinceSessionOpenMs"] - t["fullCallMs"]
                windows.append([left, t["elapsedSinceSessionOpenMs"]])
            spans = [[1000 * (a - begin), 1000 * (b - begin)] for a, b, _ in frames]
            slack = upper - windows[-1][1]
            overlap = overlap_floor(spans, windows, slack)
            if not together:
                check(overlap == 0)
        before, after = stats([v[2] for v in pre]), stats([v[2] for v in post])
        rows.append(dict(together=together, inference=row, vkPeak=h.peak / telemetry.MiB,
                         regression=regression(before[1], after[1]),
                         windows=windows, slack=slack, overlapMs=overlap,
                         vkLocal=vk.get("local"), vkShared=vk.get("shared"),
                         before=before, after=after,
                         frames=[[1000 * (a - begin), 1000 * (b - begin), ms] for a, b, ms in frames],
                         blockMs=1000 * (end - begin)))
    serial, concurrent = [stats([f[2] for r in rows if r["together"] == flag
                                 for f in r["frames"]]) for flag in (False, True)]
    return dict(rows=rows, serial=serial, concurrent=concurrent,
                regression=regression(serial[1], concurrent[1]),
                provenOverlap=all(r["overlapMs"] > 0 for r in rows if r["together"]))


def save(result, target):
    data = json.dumps(result, allow_nan=False).encode("ascii")
    subprocess.run(["node", Path(__file__).with_name("privacy.mjs")], input=data,
                   check=True, timeout=15)
    with target.open("xb") as f:
        f.write(data)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("task", choices=["profile", "recovery", "host", "paired", "competition",
                                         "extended", "strict"])
    for key in ("build", "exe", "ort", "scenes", "output"):
        parser.add_argument(key, type=lambda p: Path(p).resolve())
    args = parser.parse_args()
    telemetry.launch.contain()
    check(not args.output.exists())
    with tempfile.TemporaryDirectory(dir=args.output.parent) as root:
        s = Study(Path(root), args.build, args.exe, args.ort, args.output.parent / "STOP")
        try:
            rgb, photos = make(s, args.scenes)
            if args.task == "profile":
                result = diagnostics(s)
            elif args.task == "recovery":
                result = recovery(s)
            elif args.task == "strict":
                r, data, _ = s.run("strict", "dml", "01", "strict")
                check(r["session"]["strict"]["nodeCpuFallbackDisabled"])
                result = extract(r, data)
            elif args.task == "host":
                r, data, _ = s.run("anchor", "dml", "01", "profile")
                extract(r, data)
                result = dict(source=s.prepare(photos, False, False)[1], singles=s.singles(photos))
            elif args.task == "paired":
                controls = [s.run(f"aa{i}", "cpu", "01") for i in range(2)]
                check(digest(controls[0][2]) == digest(controls[1][2]))
                rows, metrics, jitter = s.paired(rgb, False)
                result = dict(rows=rows, quality=metrics, jitter=jitter, summary=summary(rows, False),
                              controls=[extract(r, data) for r, data, _ in controls])
            else:
                result = compete(s, photos[0], 128 if args.task == "extended" else 16)
        finally:
            s.monitor.close()
    save(result, args.output)


if __name__ == "__main__":
    main()
