"""Windows research hosts only. Single open, synthetic first, anonymous copies only."""

import math
import shutil
from pathlib import Path
from time import monotonic
from unittest.mock import patch

import gpu_study as gpu
import reopen_audit
from dir_trace import DirTimeline
from raw_pairs import SCHEDULE, check, describe
from raw_study import replay, sha

PAIRED = SCHEDULE[:32]
PLAN = [
    (group, order, label)
    for builds in ("TU", "AB")
    for group, order, arm in PAIRED
    for label in [builds[arm == "B"]]
]


class Host(reopen_audit.Host):
    def request(self, method, args=None, *more, **kw):
        if method == "open":
            check(not self.sessions, "second open forbidden")
        reply = super().request(method, args, *more, **kw)
        if method == "get_params":
            p = reply[0]["params"]
            check(
                p["dir_couplers_active"] is self.audit["active"] and p["dir_couplers_amount"] == 1,
                "DIR drift",
            )
        return reply


def capture(base, label, out, deadline, audit, source=None, digest=None, active=True):
    chart = label in "XY"
    trace = label in "TU"
    check(not chart or source is None, "synthetic taps only")
    audit.clear()
    audit.update(fresh=True, export=True, active=active)
    audit["preflight"] = gpu.raw.preflight(out, deadline)
    with gpu.raw.scratch(out) as folder:
        if source is None:
            from host_smoke import write_dng_without_preview

            photo = folder / "chart.dng"
            write_dng_without_preview(
                photo,
                1536 if chart else 7024,
                512,
                sample=lambda x, y: 5000 + ((x * 9 + y * 43 + 9000 * (x % 2) + 13000 * (y % 2)) % 53000),
            )
        else:
            photo = folder / "frame.arw"
            shutil.copyfile(source, photo)
            check(sha(photo) == digest, "input drift")

        def env(where, arm):
            result = original(where, arm)
            if chart:
                result["CR_DIR_SYNTHETIC"] = "1"
            return result

        original = gpu.capture_env
        with (
            patch.object(gpu, "capture_env", env),
            patch.dict(replay.RECIPE, dir_couplers_active=active),
            gpu.process(base / label, folder, "B" if trace else "A", deadline, audit, factory=Host) as host,
        ):
            if trace:
                host.timeline = DirTimeline(label == "U", active)
            frames, other, mode = gpu.exercise(host, [photo], fresh=True, export=True)
        check(
            len(host.sessions) == 1
            and other is None
            and audit["exit_code"] == 0
            and not audit.get("forced")
            and audit["last_ok"] == "shutdown",
            "incomplete",
        )
        metrics = {k: host.metrics[k] for k in ("switch", "heap_mib", "rss_mib")}
        outside = None
        if trace:
            check(host.timeline.measured is not None, "missing trace")
            metrics.update(host.timeline.measured)
            metrics.update(host.work["switch"])
            outside = host.timeline.outside
            n = 14 if not active else 50 - int(label == "U")
            check(
                all(metrics[k] == n for k in ("allocs", "updates", "binds", "dispatches"))
                and metrics["pushes"] == 0
                and 0 < metrics["submits"] <= n,
                "unexpected submissions",
            )
            audit["cap"] = {
                k: host.timeline.capability[k] for k in ("period_ns", "queue_valid_bits", "supported")
            }
            audit["cap"]["device"] = tuple(host.last[k] for k in gpu.DEVICE)
        if chart:
            audit["chart"] = chart_check(folder / "chart.f32")
        check(monotonic() < deadline, "batch timeout")
        return (frames, mode), metrics, outside


def chart_check(path):
    import numpy as np

    check(path.stat().st_size == 3 * 5 * 512 * 1536 * 3 * 4, "wrong chart shape")
    data = np.fromfile(path, np.float32).reshape(3, 5, 512, 1536, 3)
    check(np.isfinite(data).all() and np.array_equal(data[0], data[2]), "nonfinite or restore")
    for source, d1, flat, eff, result in data[:2]:
        truth = source + (d1 - flat)
        check(np.array_equal(eff, truth) and not np.array_equal(result, source), "incorrect residual")
        check(np.any(truth != (source + d1) - flat), "no rounding witness")
        check(
            np.abs(truth - source).max() > 3e-5
            and all(
                np.ptp(truth[..., i]) > 3e-5 and np.abs(truth[..., i] - truth[..., i - 1]).max() > 3e-5
                for i in range(3)
            ),
            "weak fixture",
        )
    check(not np.array_equal(data[0, 4], data[1, 4]), "unchanged film")
    return sha(path)


def synthetic(base, out):
    deadline = monotonic() + 2700
    ids = identity(base, charts=True)
    ref = None
    taps = None
    outside = None
    rows = {}
    for label, active in [
        ("T", True),
        ("T", False),
        ("U", True),
        ("U", False),
        ("A", True),
        ("B", True),
        ("X", True),
        ("Y", True),
    ]:
        audit = {}
        frames, m, rest = capture(base, label, out, deadline, audit, active=active)
        if rest:
            if outside is None:
                outside = rest
            check(rest == outside, "other kernels changed")
        if label in "XY":
            if taps is None:
                taps = (frames, audit["chart"])
            check(taps == (frames, audit["chart"]), "chart drift")
        elif active:
            if ref is None:
                ref = frames
            check(ref == frames, "synthetic pixels")
        else:
            check(ref[0][1] != frames[0][1], "inactive switch ineffective")
            if label == "T":
                off = frames
            check(frames == off, "off path drift")
        rows[label if active else label + "off"] = m
    check(ids == identity(base, charts=True), "synthetic build drift")
    return {**rows, "hosts": ids}


def summarize(rows):
    check([(g, o, k) for g, o, k, _ in rows] == PLAN, "incomplete or reordered")
    result = {}
    for labels in ("TU", "AB"):
        selected = [
            {"group": g, "order": o, "arm": "AB"[labels.index(k)], "metrics": m}
            for g, o, k, m in rows
            if k in labels
        ]
        keys = ["switch", "heap_mib", "rss_mib"]
        if labels == "TU":
            keys += ["dir", "edge", "iir_and_combinations", "submits", "dispatches"]
        table = {}
        for key in keys:
            for row in selected:
                value = row["metrics"].get(key)
                check(type(value) in (int, float) and math.isfinite(value) and value > 0, "invalid metric")
            col = {a: describe([r["metrics"][key] for r in selected if r["arm"] == a]) for a in "AB"}
            if key in ("switch", "dir", "edge"):
                col["paired"] = gpu.paired(selected, key)
            table[key] = col
        result[labels] = table
    return result


def identity(base, charts=False):
    ids = {k: gpu.raw.identity(base / k) for k in ("ABTUXY" if charts else "ABTU")}
    check(len({v["host_sha256"] for v in ids.values()}) == len(ids), "duplicate hosts")
    files = {}
    for k in ids:
        root = base / k / "engine/resources"
        files[k] = {p.relative_to(root).as_posix(): sha(p) for p in root.rglob("*") if p.is_file()}
    check(files["A"] == files["T"] and files["B"] == files["U"], "trace resource drift")
    if charts:
        check(files["A"] == files["X"] and files["B"] == files["Y"], "chart resource drift")
    check(
        set(files["B"]) - set(files["A"]) == {"vulkan/spk_dir_eff.spv", "vulkan/spk_dir_eff_push.spv"}
        and files["A"].items() <= files["B"].items(),
        "changed resources",
    )
    return ids


def study(base, out, copies, audit):
    deadline = monotonic() + 2700
    ids = identity(base)
    photos = sorted(copies.iterdir())
    check(
        [p.name for p in photos] == [f"{i}.arw" for i in range(1, 9)]
        and all(p.is_file() and p.resolve() == p and p.stat().st_nlink == 1 for p in photos),
        "anonymous copies only",
    )
    hashes = [sha(p) for p in photos]
    check(len(set(hashes)) == 8, "duplicate inputs")
    refs = {}
    rows = []
    resources = []
    capabilities = None
    # First compare the same input with DIR disabled. Never use this pair for parity or speed.
    control = on = None
    for g, o, k in [(1, "on", "T"), (1, "off", "T"), *PLAN]:
        frame, m, other = capture(base, k, out, deadline, audit, photos[g - 1], hashes[g - 1], o != "off")
        resources.append(audit["preflight"])
        if other:
            if capabilities is None:
                capabilities = audit["cap"]
            check(capabilities == audit["cap"], "timing drift")
        if o == "off":
            check(frame[0][1] != control[0][1] and refs[g][1] == other, "attribution failed")
            attribution = {
                name: {key: values[key] for key in gpu.CALLS} for name, values in (("on", on), ("off", m))
            }
            continue
        if o == "on":
            control, on = frame, m
        expected, rest = refs.setdefault(g, (frame, other))
        check(expected == frame and (other is None or other == rest), "pixel or work mismatch")
        if o != "on":
            rows.append((g, o, k, m))
    check(ids == identity(base) and hashes == [sha(p) for p in photos], "identity drift")
    report = {
        "stats": summarize(rows),
        "cap": capabilities,
        "attribution": attribution,
        "hosts": ids,
        "preflight": {
            "count": len(resources),
            "min_free": min(x["free_mib"] for x in resources),
            "max_busy": max(x["busy_pct"] for x in resources),
            "max_temp": max(x["temp_c"] for x in resources),
        },
    }
    check(monotonic() < deadline, "timeout")
    return report


def main():
    parser = gpu.PrivateCLI(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--copies", type=Path)
    args = parser.parse_args()
    audit = {}
    try:
        base = args.base.resolve(strict=True)
        out = args.out.resolve()
        check(
            not args.out.exists()
            and not out.is_relative_to(gpu.raw.ROOT)
            and all(
                not p.is_symlink() and not p.is_junction() for p in (args.out, *args.out.absolute().parents)
            ),
            "fresh external output",
        )
        if args.copies:
            copies = args.copies.resolve(strict=True)
            check(
                not out.is_relative_to(copies)
                and not copies.is_relative_to(base)
                and not copies.is_relative_to(gpu.raw.ROOT),
                "separate copies",
            )
        out.mkdir()
        report = study(base, out, copies, audit) if args.copies else synthetic(base, out)
        gpu.raw.save(out / "summary.json", report)
    except Exception as exc:
        print("Stopped", type(exc).__name__, audit.get("phase"), audit.get("exit_code"))
        if not args.copies:
            raise
        raise SystemExit(1)
    print("Complete")


if __name__ == "__main__":
    main()
