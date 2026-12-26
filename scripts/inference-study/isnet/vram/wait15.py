"""Isolated wait-only timing control. No model, image, provider or device."""
import os
from pathlib import Path
from statistics import median
import threading
import time

from ladder import check
from screen12 import publish
from test_dir09_oracle import number

NS = 10**9


def validate(rows):
    check(len(rows) == 8, "blocks")
    values = []
    last = last_cpu = 0
    for begin, block, finish, totals in rows:
        number(begin, last, 60*NS, True)
        check(len(block) == 16 and len(totals) == 3, "count")
        previous, waits, gaps = begin, 0, 0
        for i, (start, end, u, v, signal) in enumerate(block):
            check(signal is False, "signal")
            number(start, previous, 60*NS, True)
            number(end, start+1, previous+NS, True)
            number(u, last_cpu, 60*NS, True)
            number(v, u, u+end-start+32_000_000, True)
            waits += end-start
            gaps += start-previous
            values.append((end-previous, end-start, start-previous, v-u))
            previous, last_cpu = end, v
        number(finish, previous, 60*NS, True)
        for x in totals:
            number(x, 0, 60*NS, True)
        check(totals == [waits, gaps, finish-previous] and sum(totals) == finish-begin, "closure")
        last = finish
    def summary(col):
        return dict(ms=[f(col)/1e6 for f in (min, median, max)],
                    early=sum(t < 79_000_000 for t in col),
                    over250=sum(t > 250_000_000 for t in col))
    cycle, wait, gap, cpu = zip(*values)
    return dict(count=len(values), cycle=summary(cycle), wait=summary(wait),
                cpuMs=[f(cpu)/1e6 for f in (min, median, max)],
                shortestNs=min(values), shortestWaitNs=min(values, key=lambda v:v[1]))


def observe(root):
    check(os.name == "nt" and os.environ.get("ORCA_EXPERIMENT_ACTIVE") == "D15-wait", "gate")
    out = root/"wait.json"
    check(not out.exists(), "existing record")
    origin = time.perf_counter_ns()
    stop = threading.Event()
    rows, errors = [], []

    def sample():
        try:
            for _ in range(8):
                block = []
                begin = previous = time.perf_counter_ns()-origin
                waits = gaps = 0
                rows.append([begin, block])
                for _ in range(16):
                    check(not (root/"STOP").exists() and not (root.parent/"STOP").exists(), "stop")
                    start = time.perf_counter_ns()-origin
                    u = time.thread_time_ns()
                    interrupted = stop.wait(.08)
                    end = time.perf_counter_ns()-origin
                    block.append([start,end,u,time.thread_time_ns(),interrupted])
                    check(not interrupted and 0 < end-previous <= NS, "wait")
                    waits += end-start
                    gaps += start-previous
                    previous = end
                finish = time.perf_counter_ns()-origin
                rows[-1].extend([finish,[waits,gaps,finish-previous]])
        except Exception as error:
            errors.append(error)

    worker = threading.Thread(target=sample, daemon=True)
    worker.start()
    worker.join(45)
    if worker.is_alive():
        stop.set()
        worker.join(2)
        raise TimeoutError("sampling")
    publish(out, rows)
    if errors:
        raise errors[0]
    return validate(rows)


if __name__ == "__main__":
    import sys
    print(observe(Path(sys.argv[1]).resolve(strict=True)))
