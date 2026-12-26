"""Failure-only diagnostics for a future, separately locked study.

Reproduce the original predicates without changing the sampling loop. The
caller keeps this information locally. Never reconstruct missing measurements.
"""
from ladder import check, number


def settled_window(rows, end):
    window = [row[0] for row in rows if end - 1 <= row[0] <= end]
    span = window[-1] - window[0] if window else 0
    check(span >= 0, "clock")
    return dict(count=len(window), spanMs=span * 1000,
                insufficientCount=len(window) < 5, insufficientSpan=span < .55)


def calibration(gap_ms, pre_open_max, open_settled):
    for value in (gap_ms, pre_open_max, open_settled):
        number(value, 0, 8192)
        check(value > 0, "missing")
    return dict(gapMs=gap_ms, preOpenMax=pre_open_max, openSettled=open_settled,
                gapExceeded=gap_ms > 250, preOpenNotLower=pre_open_max >= open_settled)


def one_diagnostic(context, guard, image, dims, variant, execution="default", timing=True):
    """Opt-in on a future owner-controlled run. Keep partials out of the public bundle."""
    import statistics
    import time
    from unittest.mock import patch

    import dir_ready

    pc = dir_ready.capture.pc
    guard.windows = []
    guard.calibration = None

    class Detailed(pc.cap.Samples):
        def settled(self):
            # Same 1.45 s and one last-second window as full_export.Observation.
            time.sleep(1.45)
            now = pc.c.clock()
            rows = self.rows.copy()
            detail = settled_window(rows, now)
            guard.windows.append(detail)
            pc.c.require(not detail["insufficientCount"] and not detail["insufficientSpan"],
                         "short-window")
            detail["settledMiB"] = statistics.median(row[1] for row in rows if now - 1 <= row[0] <= now)
            return detail["settledMiB"]

        def summary(self):
            summary = super().summary()
            if dims == (2400, 1668):
                guard.calibration = calibration(summary["gapMs"], guard.registration[3],
                                                guard.windows[0]["settledMiB"])
            return summary

    with patch.object(pc.cap, "Samples", Detailed):
        return dir_ready.one(context, guard, image, dims, variant, execution, timing)
