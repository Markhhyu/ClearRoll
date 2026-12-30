"""Read one private batch's numeric receipts only. No host, photo or process log access."""
import argparse
import json
import math
from pathlib import Path
import sys

CELLS = [(pv, style) for pv in (1, 2) for style in ("none", "2383", "2393")]
N = 3514 * 2344


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate_key")
    return obj


def number(x):
    require(type(x) in (int, float) and math.isfinite(x), "number")
    return x


def near(x, expected):
    return abs(number(x) - expected) < 1e-6


def _series(rows, previous, capacity, *, observe_cpu, timed_out):
    """Check the recorded fields. A timed-out sample has no final confirmation."""
    peak = 0
    exited = None
    for i, r in enumerate(rows):
        terminal = i == len(rows) - 1
        last = terminal and not timed_out
        idle = i < 5
        require(type(r["seq"]) is int and r["seq"] == i + 1, "sequence")
        require(r["breach_flags"] == (["drain_time"] if terminal and timed_out else []),
                "monitor_stop")
        now, gap, elapsed = map(number, (r["ts_mono_s"], r["gap_s"], r["elapsed_s"]))
        if not i:
            zero = now - gap
            require(zero > previous, "cell_order")
            previous = zero
        require(0 < gap <= 1 and now > previous and near(gap, now - previous)
                and near(elapsed, now - zero), "clock")
        previous = now
        require(r["stage"] in ("idle", "startup", "open", "source", "preview", "export", "close", "drain")
                and (r["stage"] == "idle") == idle and r["admitted"] is (not idle)
                and r["complete"] is last, "phase")
        require(r["limit_pct"] == 78 and r["temp_limit_c"] == 85
                and r["idle_cpu_limit_pct"] == (None if observe_cpu else 40)
                and r["idle_load_limit_pct"] == 40
                and r["campaign_kind"] == "quality_only" and r["timing_claims_allowed"] is False
                and r["sampled_peak_is_lower_bound"] is True, "limits")
        total, used = number(r["vram_total_mib"]), number(r["vram_used_mib"])
        if capacity is None:
            capacity = total
        require(total == capacity and 0 <= used < .78 * total
                and near(r["vram_pct"], used * 100 / total), "vram")
        require(r["on_ac"] is True and 0 <= number(r["temp_c"]) < 85
                and min(number(r["physical_mib"]), number(r["commit_mib"])) > (16384 if idle else 6144),
                "resources")
        for k in ("cpu_load_pct", "gpu_load_pct"):
            v = number(r[k])
            exempt = observe_cpu and k == "cpu_load_pct"
            require(0 <= v <= 100 and (not idle or exempt or v < 40), "load")
        code = r["exit_code"]
        if idle:
            peak = max(peak, used)
            require(r["budget_mib"] == 3100 and r["ceiling_mib"] is None and code is None
                    and near(r["margin_mib"], total * .05)
                    and near(r["remaining_mib"], total * .73 - used - 3100)
                    and used + 3100 + math.ceil(total * .05) < math.floor(total * .78), "headroom")
            start = now
        else:
            ceiling = peak + (128 if last else 3100)
            require(r["budget_mib"] == 0 and r["ceiling_mib"] == ceiling and used <= ceiling, "ceiling")
            if code is not None:
                require(type(code) is int and code == 0, "exit")
                if exited is None:
                    exited = i
                    require(now - start <= 120, "watchdog")
                else:
                    require(i == exited + 1, "exit_order")
            if exited is not None:
                require(r["stage"] == "drain" and (code is not None) == (i <= exited + 1), "exit_order")
    require(exited is not None and len(rows) >= exited + 5, "missing_drain")
    return previous, capacity, peak, exited


def timed_out_series(rows, previous, capacity):
    """For rejection diagnostics only. Require a real reading at or after five seconds."""
    now, _, peak, exited = _series(rows, previous, capacity, observe_cpu=True, timed_out=True)
    require(now - rows[exited]["ts_mono_s"] >= 5, "early_timeout")
    return peak, exited


def samples(rows, previous, capacity, *, observe_cpu=False):
    previous, capacity, peak, _ = _series(rows, previous, capacity, observe_cpu=observe_cpu,
                                         timed_out=False)
    require(all(r["vram_used_mib"] <= peak + 128 for r in rows[-3:]), "residual")
    return previous, capacity


def metrics(m, proof, strict):
    changed, over, peak, l1 = (m[k] for k in ("changed", "over", "peak", "l1"))
    require(all(type(v) is int for v in (m["pixels"], changed, over, peak, l1)), "metric_type")
    limit = 2 if proof else 514
    # Every changed pixel contributes at least one unit. Count the observed
    # maximum once, on top of the minima for the other changed pixels.
    lower = changed + over * (limit - 1)
    if changed:
        lower += peak - (limit if over else 1)
    require(m["pixels"] == N and 0 <= over <= changed <= N and 0 <= peak <= (255 if proof else 65535)
            and (peak >= limit) == bool(over) and (peak > 0) == bool(changed)
            and lower <= l1 <=
            3 * (over * peak + (changed - over) * min(peak, limit - 1))
            and near(m["mae8"], l1 / (3 * N * (1 if proof else 257))), "metrics")
    require(not strict or changed == 0, "endpoint_difference")


def result(data, pv, style):
    require(type(data["pv"]) is int and data["pv"] == pv and data["style"] == style
            and data["size"] == [3514, 2344] and all(data[k] is True for k in
                ("complete", "half", "gpu_bayer", "icc_match")), "identity")
    require(all(data["repeat_equal"][k] is True for k in ("view", "proof", "file")), "repeat")
    for name in ("first", "second"):
        frame = data[name]
        hits = frame["print_cached"]
        require(type(hits) is list and len(hits) == 3 and all(type(x) is bool for x in hits)
                and (style != "none" or not any(hits)), "cache")
        for proof, label in ((True, "proof8_vs_file"), (False, "view16_vs_file")):
            metrics(frame[label], proof, proof or pv == 2)
            require(frame[label] == data["first"][label], "unstable")


def read(path):
    for p in (path, path.parent, path.parent.parent):
        require(not p.is_symlink() and not getattr(p, "is_junction", lambda: False)(), "indirect")
    require(path.is_file() and path.stat().st_size <= 8 * 1024**2, "receipt")
    return path.read_text(encoding="ascii")


def replay(root):
    previous, capacity = -1, None
    for i, (pv, style) in enumerate(CELLS):
        name = f"pv{pv}-{style}"
        try:
            cell = root / name
            lines = read(cell / "samples.jsonl")
            require(lines.endswith("\n"), "truncated")
            rows = [json.loads(line, object_pairs_hook=unique) for line in lines.splitlines()]
            previous, capacity = samples(rows, previous, capacity)
            result(json.loads(read(cell / "data/result.json"), object_pairs_hook=unique), pv, style)
        except (ValueError, KeyError, TypeError, OSError, OverflowError, RecursionError) as error:
            reason = str(error) if type(error) is ValueError and str(error).isidentifier() else "malformed"
            print("rejected", name, "preceding_cells", i, reason)
            return 2
    print("consistent_records 6/6")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    sys.exit(replay(parser.parse_args().batch))
