"""Bounded anonymous observation during an admission pause."""
import time
from unittest.mock import patch
import load16
import sampler16
from ladder import check


def burst(dev, adapter, meter, safe, clocks, count=3):
    start = time.perf_counter()
    rows = []
    with patch.object(meter, "_ALL_COUNTERS", load16.COUNTERS):
        q = meter._PdhQuery(meter._load_observe())

    def read(key):
        values, error = q.read_array(key)
        check(not error, "counter")
        return load16.join(values, adapter)

    try:
        check(not q.error and not q.errors and not q.prime_error and
              set(q.counters) == set(load16.COUNTERS) and not q.collect(), "PDH")
        prev = time.perf_counter()
        old = read("ticks")
        for _ in range(count):
            safe()
            time.sleep(max(0, prev+1-time.perf_counter()))
            begin, cpu = time.perf_counter(), time.thread_time_ns()
            free, gpu, temp = sampler16.direct(dev)
            at = time.perf_counter()
            check(4507 <= free <= 8192 and 0 <= gpu <= 100 and 0 < temp < 85, "limits")
            check(not q.collect(), "PDH")
            now = time.perf_counter()
            ticks = read("ticks")
            p = load16.summarize(read("use"), ticks, old, now-prev, load16.category)
            p.update(interval=now-prev, skew=now-at)
            old, prev = ticks, now
            mhz, mw = clocks()
            sampler16.validate_read(p, mhz, mw)
            rows.append(dict(gpu=gpu, free=free, temp=temp, panel=p, mhz=mhz, mw=mw,
                             wall=(time.perf_counter()-begin)*1000,
                             cpu=(time.thread_time_ns()-cpu)/1e6))
        safe()
    finally:
        q.close()
    elapsed = time.perf_counter()-start
    check(elapsed < count+1.7, "deadline")
    return dict(elapsed=elapsed, rows=rows)
