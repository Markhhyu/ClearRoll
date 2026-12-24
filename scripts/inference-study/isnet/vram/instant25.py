"""Retain both readings of the existing final check without resampling."""
import time
from unittest.mock import patch

from ladder import check


def validate(locked, final, low, floor):
    main = locked["regular"]
    interim = locked["interim"]
    check(len(main) == 4 and len(interim) == 40, "coverage")
    check(set(final) == {"smi", "nvml", "smiNs", "nvmlNs"}, "instant")
    check(interim[-1][2] < final["smiNs"] <= final["nvmlNs"], "clock")
    values = [row[1] for row in main]
    for idx, (pair, seq, stamp, free, error) in enumerate(interim):
        check((pair, seq) == (1 + idx // 20, 1 + idx % 20) and error is None, "interim")
        values.append(free)
    instant = min(final["smi"], final["nvml"])
    check(all(type(x) is int and floor <= x <= 8192 for x in
              [*values, final["smi"], final["nvml"]]), "free")
    values.append(instant)
    check(max(values) - min(values) <= 256, "jitter")
    check(low == min(main[-1][1], instant), "low")
    return max(values) - min(values)


def guarded(parent, capture, trace, oracle):
    class Guard(parent):
        def admit(self, floor):
            point = {}
            trace.setdefault("instant", []).append(point)
            original = capture.Guard.admit
            query = capture.subprocess.check_output
            owner = self

            class Reader:
                def free(self):
                    value = device.free()
                    point.update(nvml=value, nvmlNs=time.perf_counter_ns() - owner.origin_ns)
                    return value

            def record(command, **kwargs):
                result = query(command, **kwargs)
                if command[0] == "nvidia-smi" and "memory.free" in command[1]:
                    point.update(smi=int(result.split(",")[0]),
                                 smiNs=time.perf_counter_ns() - owner.origin_ns)
                return result

            device = self.device

            def wrapped(instance, limit):
                check(instance is owner, "identity")
                with patch.object(capture.subprocess, "check_output", record), \
                        patch.object(instance, "device", Reader()):
                    original(instance, limit)

            with patch.object(capture.Guard, "admit", wrapped):
                super().admit(floor)
            locked = dict(regular=self.points, **self.extras)
            oracle(locked, floor)
            validate(locked, point, self.pre, floor)
    return Guard
