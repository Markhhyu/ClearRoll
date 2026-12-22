"""Run one already admitted synthetic case with DIR-10 ownership and handshake."""
from unittest.mock import patch

import component10
from iir14 import iir14_gpu as tools
from ladder import check


def metrics(raw):
    return dict(local=raw["device_local_peak_bytes"], total=raw["device_memory_peak_bytes"],
                heaps=[h["heap_usage_bytes"] for h in raw["heaps"] if h["device_local"]],
                submitMs=raw["timing"]["elapsed_ms"],
                allocations=[[a["requested_bytes"], a["allocation_bytes"], a["device_local"]]
                             for a in raw["allocs"]])


def run(exe, case, folder, basic, native, guard, arm, caps, count):
    import capture_vk10 as capture
    check(arm in tools.arm_definitions() and
          arm["required_shared_bytes"] <= caps["max_compute_shared_memory_size"], "caps")
    raw, report = {}, {}
    mode, b = arm["mode"], arm["strip_rows"]

    def stats(record, operation, height):
        check((operation, height) == (mode, b), "arm")
        result = tools.validate_arm_stats(arm, record, caps)
        check(result["ok"], "stats")
        raw.update(record)
        return metrics(raw)

    def compare(expected, actual, operation, height):
        check((operation, height) == (mode, b), "arm")
        report.update(tools.endpoint_tail_report(actual, expected, b))
        if expected != actual:
            word = next(i for i, (x, y) in enumerate(zip(expected, actual)) if x != y) // 4
            raise ValueError(f"mismatch at word {word}, row {word//111}")
        check(report["all_exact"], "mismatch")

    with patch.object(capture, "compare_stats", stats), patch.object(component10, "compare", compare):
        row, failure = capture.run_one(exe, case, folder, basic, native, guard, mode, b, count)
    check(failure is None and raw and report, "capture")
    component10.validate(row, mode, b)
    return row, raw, report
