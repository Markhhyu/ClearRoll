"""Stricter lead-in for the new S group. No pooling with the blocked attempt."""
from ladder import check, number


def _window(points, count, minimum, maximum, deadline):
    check(type(points) is list and 1 <= len(points) <= 1 + deadline // minimum, "length")
    last = 0
    window = []
    state = "pending"
    for i, row in enumerate(points):
        check(state == "pending" and type(row) is list and len(row) == 9, "late point")
        ts, free, gpu, temp, ac, disk, clear, cpu, locks = row
        number(ts, last+minimum if i else 0, last+maximum, True)
        last = ts
        number(free, 0, 8192, True)
        number(gpu, 0, 100, True)
        number(temp, 0, 150, True)
        number(cpu, 0, 100)
        check(all(type(x) is bool for x in (ac, disk, clear, locks)), "status")
        if free >= 4096 and gpu < 15 and 0 < temp < 85 and ac and disk and clear and cpu < 30 and locks:
            window = (window+[free])[-count:]
        else:
            window = []
        if len(window) == count and max(window)-min(window) <= 256:
            state = "unadmitted" if count == 12 and ts > deadline else "eligible"
        elif ts >= deadline:
            state = "unadmitted"
    return state


def quiet(points):
    return _window(points, 6, 5000, 7000, 180000)


def dense(points):
    return _window(points, 12, 10**9, 2*10**9, 180*10**9)


def observe(base, device, *, frequent=False):
    import time

    started = time.monotonic_ns()
    points = []
    while True:
        base.must(not (base.here/"STOP").exists() and base.budget(base.target)[0] > 0, "stop")
        readings = [*base.admission.observe(device, base.stop, base.c.tm)(), base.locks()]
        ns = time.monotonic_ns()-started
        points.append([ns if frequent else ns//1_000_000, *readings])
        result = dense(points) if frequent else quiet(points)
        if result != "pending":
            return points, result
        time.sleep(.55 if frequent else 5)
