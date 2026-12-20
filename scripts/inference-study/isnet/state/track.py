"""Attach the extra meter to the existing guarded launchers, without a second polling loop."""
from contextlib import nullcontext
import json
import os
from pathlib import Path
import sys
from time import perf_counter, process_time


def guard(rows, ac, stop=None):
    if (stop is not None and stop.exists()) or ac != 1:
        raise RuntimeError("stop requested or AC not confirmed")
    if len(rows) >= 10 and sum(r[1] - r[2] for r in rows[-10:]) >= 400:
        raise RuntimeError("sustained background load")


def main(args):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "decay/diagnostics"))
    import cpu_control
    import observe
    from tools.meter import Meter

    cpu = args[0] == "--out"
    work = Path(args[1] if cpu else args[4])
    stop = Path(os.environ["STUDY_STOP"])
    enabled = {"on": True, "off": False}[os.environ["STUDY_METER"]]
    trace = {"enabled": enabled, "ticks": []}
    clock = perf_counter()
    cost = process_time()
    guard([], cpu_control.snapshot_power().get("acLineStatusRaw"), stop)
    with Meter() if enabled else nullcontext() as meter:
        trace["initMs"] = (perf_counter() - clock) * 1000

        def tick(begin, rows, cur):
            guard(rows, cur[6], stop)
            trace["begin"] = begin
            t = (cur[0] - begin) * 1000
            start = perf_counter()
            values = meter.sample() if enabled else None
            end = perf_counter()
            trace["ticks"].append([round(t, 3), cur[3] / 10000,
                                   round((end - begin) * 1000, 3),
                                   round((end - start) * 1000, 3), values])

        if cpu:
            cpu_control.parent_main(args, on_sample=tick)
        elif len(args) == 8 and args[5:] == ["010101010101", "measure", "B"]:
            observe.run(*args, on_sample=tick)
        else:
            raise ValueError("unexpected probe plan")
    guard([], cpu_control.snapshot_power().get("acLineStatusRaw"), stop)
    trace["launcherCpuMs"] = (process_time() - cost) * 1000
    if not trace["ticks"]:
        raise RuntimeError("missing safety samples")
    with (work / "track.json").open("x", encoding="utf8") as out:
        json.dump(trace, out, allow_nan=False)


if __name__ == "__main__":
    main(sys.argv[1:])
