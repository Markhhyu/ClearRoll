"""Only consume snapshots after the #337 query, submit and queue checks."""

import math
from collections import defaultdict

from gpu_timeline import Timeline, union
from raw_pairs import check

H = "spk_iir_h_tiled_push"
V = "spk_iir_df_acc_push"
L = "spk_lincomb3_push"
F = "spk_dir_eff_push"
D = "spk_couplers_langmuir_push"
C = "spk_curves_push"


def expected(candidate):
    def blur(i):
        return [(f"{r}_{i}", k) for r, n in (("same", 1), ("inter", 4)) for k in [H, V] * n]

    def dual(*names):
        return [("dual", name) for name in names]

    edge = [F] if candidate else [L, L]
    return dual(D, D, L, L, C) + blur(0) + dual(L, L, C, *edge, D, D) + blur(1) + dual(L, L, C, L)


def classify(names, candidate, active):
    prefix = ["film__spk_upsample_expose_image_push", "film__spk_log_curves_push"]
    target = [f"film__{s}__{k}" for s, k in expected(candidate)] if active else []
    check([name for name in names if name.startswith("film__")] == prefix + target, "unexpected DIR path")
    check(names[: len(prefix + target)] == prefix + target, "interleaved DIR scope")
    # In this recipe there is also a print-stage lincomb. It is not part of DIR.
    tail = names[len(prefix + target) :]
    check(all(name.count("__") == 1 for name in tail), "unexpected nested scope")
    check(
        [name for name in tail if name.split("__")[-1] in (L, F, H, V)] == ["print__" + L],
        "outside blur drift",
    )
    return target


def windows(kernels, parents, cap, candidate, active):
    bits, period = cap["queue_valid_bits"], cap["period_ns"]
    check(
        cap["supported"] is True
        and type(bits) is int
        and 36 <= bits <= 64
        and type(period) in (int, float)
        and math.isfinite(period)
        and period > 0,
        "invalid timestamp capability",
    )
    mask = (1 << cap["queue_valid_bits"]) - 1
    target = classify([k["name"] for k in kernels], candidate, active)
    spans = defaultdict(lambda: defaultdict(list))
    for index, event in enumerate(kernels[2 : 2 + len(target)]):
        bid = event["bid"]
        stamp, base = event["gpu"], parents[bid]["gpu"]
        check(stamp and base and parents[bid]["queue"] == "compute", "missing device interval")
        for window in (stamp, base):
            for field in ("start_tick", "end_tick"):
                tick = window.get(field)
                check(type(tick) is int and 0 <= tick <= mask, "invalid tick")
        start = base["start_tick"]
        a, b = ((stamp[k] - start) & mask for k in ("start_tick", "end_tick"))
        check(a < b <= ((base["end_tick"] - start) & mask), "outside submission")
        key = event["name"].split("__")[-1]
        spans["dir"][bid].append((a, b))
        spans[key][bid].append((a, b))
        if index in ([18] if candidate else [18, 19]):
            check(key == (F if candidate else L), "wrong residual")
            spans["edge"][bid].append((a, b))
        if key in (H, V, L, F):
            spans["iir_and_combinations"][bid].append((a, b))
    # Timeline has already rejected overlapping compute submits. Never sum medians.
    return {k: sum(union(v) for v in bids.values()) * cap["period_ns"] / 1e6 for k, bids in spans.items()}


class DirTimeline(Timeline):
    def __init__(self, candidate, active):
        super().__init__()
        self.candidate = candidate
        self.active = active
        self.measured = None
        self.outside = None

    def read(self, events, counters, previous, phase, clock, reads=()):
        trace = super().read(events, counters, previous, phase, clock, reads)
        kernels = [k for k in events if k["t"] == "ker"]
        # Open has its own small probe and warm includes first-frame preparation.
        # Neither has the switch workload. Timeline still checks all timestamps.
        if phase == "switch":
            parents = {k["bid"]: k for k in events if k["t"] == "sub"}
            self.measured = windows(kernels, parents, self.capability, self.candidate, self.active)
            self.outside = [
                (k["name"], k["threads"], k["groups"]) for k in kernels if k["name"].count("__") == 1
            ]
        elif phase in ("hit", "export", "set", "reset"):
            check(not any(k["name"].count("__") > 1 for k in kernels), "unexpected DIR work")
        return trace
