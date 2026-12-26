#!/usr/bin/env python3
"""Guarded per-process DIR-26 IIR runner (coordinator gate only).

Uses the existing common19 guard/prototype; does not create locks, guess
gate ownership, override safety/ownership checks or invent fallback paths.
Persists the complete pre-start 4+40+sensors+dual
instantaneous record through the entry callback before launch, preserves
pre-first missing instance counts/times and tail sample, records measured
6 s + 1.45 s guard waits, independent monotonic start-to-wait and summary
clocks, and the original 1 ms whole-process time, rejects post-first
missing samples, missing/late first sample and missing measurements, and
does not swallow close or stderr/log errors.
"""
from __future__ import annotations

from contextlib import ExitStack
import json
from pathlib import Path
import subprocess
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

import reliable11
import verify25
import meter26

READY_WAIT_S = 6.0
DRAINED_WAIT_S = 1.45


def gate(rows, now, guard, obs):
    check = verify25.check
    check(not obs.failure and not guard.stop.exists() and now < guard.deadline
          and obs.adapters == {guard.adapter} and guard.low >= 1536 and rows
          and 0 <= now - rows[-1][0] <= 1
          and all(0 < b[0] - a[0] <= 1
                  for a, b in zip(rows, rows[1:])), "continuity")
    window = [point for point in rows if now - 1 <= point[0] <= now]
    check(len(window) >= 5 and
          window[-1][0] - window[0][0] >= .55, "window")
    return [len(window), 1000 * (window[-1][0] - window[0][0])]


def _launch_record(guard, instant_point, complete):
    extras = getattr(guard, "extras", {}) or {}
    point = dict(instant_point) if type(instant_point) is dict else None
    return {
        "regular": list(getattr(guard, "points", []) or []),
        "interim": list(extras.get("interim", []) or []),
        "sensors": list(extras.get("sensors", []) or []),
        "final_instantaneous": point,
        "pre": getattr(guard, "pre", None),
        "low": getattr(guard, "low", None),
        "complete": complete,
    }


def _validate_prelaunch(record):
    return verify25.validate_locked_prestart(
        {key: record.get(key)
         for key in ("regular", "interim", "sensors")},
        record.get("final_instantaneous"), record.get("low"))


def run_one25(exe, case, folder, basic, native, guard, mode, strip, count,
              variant=None, repeat_count=1, on_admit=None, on_error=None,
              instant_trace=None):
    import host_cont1 as owner
    import ladder_capture as cap
    c, tm = cap.c, cap.tm
    folder = Path(folder)
    exe = Path(exe)
    monitor = tm.Monitor()
    primary = None
    errors = []
    missing_events = []
    post_missing_events = []
    partial = {
        "stage": "init",
        "pre_first_missing": {
            "no-instance": 0, "no-positive-local": 0, "events": []},
        "post_first_missing": {
            "no-instance": 0, "no-positive-local": 0, "events": []},
        "first": None, "gapMs": None, "tailMs": None,
        "ready_wait_ms": None, "drained_wait_ms": None,
        "wallMs": None, "process_ms": None, "g_start_ms": None,
        "start_to_wait_ms": None, "x_send_ms": None,
        "sampler_stop_ms": None, "handoff_verify_ms": None,
        "proc_wait_return_ms": None, "summary_clock_ms": None,
        "ownerFailure": None,
    }
    stderr_path = folder / "stderr"
    try:
        q = monitor.query
        verify25.check(
            not q.error and not q.prime_error and not q.errors and
            tuple(q.counters) == tuple(tm.GPU) == ("local", "shared"),
            "initialization")
        verify25.check(exe.name == "probe.exe" and not exe.is_symlink(),
                       "probe")
        output, stats = folder / "out.bin", folder / "stats.json"
        args = [str(exe), mode, "--input", str(case / "input.bin"),
                "--output", str(output), "--spv-dir", str(exe.parent),
                "--stats", str(stats)]
        if variant in ("host", "device"):
            args += ["--variant", variant]
        if repeat_count != 1:
            verify25.check(1 <= repeat_count <= 8, "repeat count")
            args += ["--repeat", str(repeat_count)]
        token = meter26.Owner(basic, tm.exclusive, exe)
        env = tm.env(folder)
        with ExitStack() as stack:
            stack.enter_context(owner.checked_close(tm.launch.k))
            stack.enter_context(patch.object(tm, "exclusive", token.guard))
            stack.enter_context(patch.object(
                monitor, "query",
                meter26.StrictQuery(
                    owner.CheckedQuery(q), token, guard.adapter,
                    tm.INSTANCE)))
            stack.enter_context(patch.object(c.m, "current_ws",
                                             cap.f.checked_working_set))
            native()
            instant_before = (
                len(instant_trace) if type(instant_trace) is list else 0)
            guard.stable()
            try:
                guard.admit(4096)
            except BaseException as exc:
                point = verify25.new_instant(instant_trace, instant_before)
                record = _launch_record(guard, point, False)
                if on_error is not None:
                    on_error(record, exc)
                raise
            point = verify25.new_instant(instant_trace, instant_before)
            verify25.check(type(point) is dict, "missing-instantaneous")
            launch_checks = _launch_record(guard, point, True)
            _validate_prelaunch(launch_checks)
            partial["stage"] = "admitted"
            verify25.check(guard.deadline - c.clock() > 100.0,
                           "insufficient remaining time before Popen")
            if on_admit is not None:
                on_admit(launch_checks, point)
            stderr_stream = stack.enter_context(stderr_path.open("xb"))
            h = SimpleNamespace(start=c.clock())
            proc = token.child = h.proc = stack.enter_context(
                subprocess.Popen(
                    args, cwd=folder, stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=stderr_stream, env=env,
                    creationflags=subprocess.CREATE_NO_WINDOW))
            count()

            def kill():
                if proc.poll() is None:
                    proc.kill()

            stack.callback(kill)
            limit = min(100, guard.deadline - c.clock())
            alarm = threading.Timer(limit, kill)
            alarm.start()

            def disarm():
                alarm.cancel()
                alarm.join(4)
                verify25.check(not alarm.is_alive(), "timer")

            stack.callback(disarm)
            first_seen = [False]
            last_positive = [None]
            original_readings = c.m.tm.readings

            def readings(query, pids):
                result = original_readings(query, pids)
                if pids:
                    values = result.get(pids[0], {})
                    try:
                        value = meter26.reading(
                            values, guard.adapter, first_seen[0])
                    except BaseException as exc:
                        if (first_seen[0] and
                                str(exc) == "missing-after-first"):
                            reason = ("no-instance" if not values
                                      else "no-positive-local")
                            when = 1000 * (c.clock() - h.start)
                            post_missing_events.append([when, reason])
                            partial["post_first_missing"][reason] += 1
                            partial["post_first_missing"][
                                "events"].append([when, reason])
                        raise
                    if not isinstance(value, str):
                        now = 1000 * (c.clock() - h.start)
                        if last_positive[0] is None:
                            if now > 1000:
                                partial["first"] = now
                                raise ValueError("late-first-sample")
                        elif now - last_positive[0] > 1000:
                            partial["gapMs"] = now - last_positive[0]
                            raise ValueError(
                                "missing-measurement: gapMs late")
                        first_seen[0] = True
                        last_positive[0] = now
                    else:
                        when = 1000 * (c.clock() - h.start)
                        missing_events.append([when, value])
                        partial["pre_first_missing"][value] += 1
                        partial["pre_first_missing"]["events"].append(
                            [when, value])
                        if when > 1000:
                            raise ValueError("late-first-sample")
                return result

            class Observed(cap.Samples):
                def summary(self):
                    now = c.clock()
                    self.summary_clock_ms = 1000 * (now - self.h.start)
                    tail_end = getattr(self, "tail_end", now)
                    self.tail_ms = (
                        1000 * (tail_end - self.rows[-1][0])
                        if self.rows else None)
                    return super().summary()

            with patch.object(c.m.tm, "readings", readings), \
                    patch.object(cap, "Samples", Observed):
                with cap.Samples(monitor, guard, h) as obs:
                    partial["stage"] = "child"

                    def wait_checked(seconds):
                        end = c.clock() + seconds
                        while True:
                            if obs.failure is not None:
                                raise obs.failure
                            if proc.poll() is not None:
                                raise ValueError("premature-exit")
                            remaining = end - c.clock()
                            if remaining <= 0:
                                return
                            time.sleep(min(0.05, remaining))

                    verify25.check(
                        proc.stdout.readline().strip() == b"DIR10_READY",
                        "load")
                    ready_start = c.clock()
                    wait_checked(READY_WAIT_S)
                    ready_wait_ms = 1000 * (c.clock() - ready_start)
                    partial["ready_wait_ms"] = ready_wait_ms
                    verify25.check(obs.rows, "missing-first-sample")
                    first = 1000 * (obs.rows[0][0] - h.start)
                    partial["first"] = first
                    verify25.check(first > 0, "missing-first-sample")
                    if first > 1000:
                        raise ValueError("late-first-sample")
                    verify25.check(
                        obs.adapters == {guard.adapter} and
                        guard.low >= 1536 and not obs.failure, "registration")
                    token.verify(proc.pid)
                    ready_cutoff = c.clock()
                    before = gate(obs.rows.copy(), ready_cutoff, guard, obs)
                    start = c.clock()
                    g_start_ms = 1000 * (start - h.start)
                    partial["g_start_ms"] = g_start_ms
                    proc.stdin.write(b"G")
                    proc.stdin.flush()
                    verify25.check(
                        proc.stdout.readline().strip() ==
                        b"DIR10_DRAINED", "drain")
                    wait_end = c.clock()
                    wall = 1000 * (wait_end - start)
                    start_to_wait_ms = 1000 * (wait_end - h.start)
                    partial["wallMs"] = wall
                    partial["start_to_wait_ms"] = start_to_wait_ms
                    drained_start = c.clock()
                    wait_checked(DRAINED_WAIT_S)
                    drained_wait_ms = 1000 * (c.clock() - drained_start)
                    partial["drained_wait_ms"] = drained_wait_ms
                    token.verify(proc.pid)
                    drained_cutoff = c.clock()
                    after = gate(obs.rows.copy(), drained_cutoff, guard, obs)
                # Stop sampling first: __exit__ sets done and joins the
                # in-flight query/thread before any exit request.  Ownership
                # is verified while the child is still alive, then X is sent.
                verify25.check(proc.poll() is None, "premature-exit")
                sampler_stop_ms = 1000 * (c.clock() - h.start)
                partial["sampler_stop_ms"] = sampler_stop_ms
                token.verify(proc.pid)
                handoff_verify_ms = 1000 * (c.clock() - h.start)
                partial["handoff_verify_ms"] = handoff_verify_ms
                proc.stdin.write(b"X")
                proc.stdin.flush()
                x_send_ms = 1000 * (c.clock() - h.start)
                partial["x_send_ms"] = x_send_ms
                verify25.check(proc.wait(timeout=10) == 0, "exit")
                proc_wait_return_ms = 1000 * (c.clock() - h.start)
                partial["proc_wait_return_ms"] = proc_wait_return_ms
                obs.tail_end = h.start + proc_wait_return_ms / 1000.0
                verify25.check(
                    proc_wait_return_ms >= x_send_ms,
                    "proc.wait return before X send")
            verify25.check(stderr_stream.tell() == 0, "child-stderr")
            token.guard()
            native()
            post_exit = guard.free()
            verify25.check(token.failure is None, "owner failure")
            sample = obs.summary()
            for key in ("preflightFree", "free", "samples", "peak",
                        "gapMs", "elapsedSec", "extCpuBusyPct", "shared",
                        "working", "acPower", "adapters"):
                verify25.check(key in sample and sample[key] is not None,
                               "missing-measurement: %s" % key)
            ticks = len(obs.device_rows) - 1
            verify25.check(ticks >= 0, "negative ticks")
            sample_times_ms = [
                1000 * (r[0] - h.start) for r in obs.rows]
            window_cutoff_ms = [
                1000 * (ready_cutoff - h.start),
                1000 * (drained_cutoff - h.start)]
            first = 1000 * (obs.rows[0][0] - h.start)
            gap = sample["gapMs"]
            tail = obs.tail_ms
            summary_clock_ms = obs.summary_clock_ms
            process_ms = 1000.0 * sample["elapsedSec"]
            partial.update({
                "stage": "measured", "first": first, "gapMs": gap,
                "tailMs": tail, "ready_wait_ms": ready_wait_ms,
                "drained_wait_ms": drained_wait_ms, "wallMs": wall,
                "process_ms": process_ms, "g_start_ms": g_start_ms,
                "start_to_wait_ms": start_to_wait_ms,
                "x_send_ms": x_send_ms,
                "sampler_stop_ms": sampler_stop_ms,
                "handoff_verify_ms": handoff_verify_ms,
                "proc_wait_return_ms": proc_wait_return_ms,
                "summary_clock_ms": summary_clock_ms,
            })
            verify25.check(type(tail) in (int, float) and tail > 0,
                           "missing-tail-sample")
            if gap > 1000:
                raise ValueError("missing-measurement: gapMs late")
            if tail > 1000:
                raise ValueError("late-tail-sample")
            counts = {"no-instance": 0, "no-positive-local": 0}
            for _, reason in missing_events:
                counts[reason] += 1
            post_counts = {"no-instance": 0, "no-positive-local": 0}
            for _, reason in post_missing_events:
                post_counts[reason] += 1
            verify25.check(
                post_counts["no-instance"] == 0 and
                post_counts["no-positive-local"] == 0 and
                not post_missing_events, "post-first-missing")
            pre_total = counts["no-instance"] + counts["no-positive-local"]
            verify25.check(
                ticks == sample["samples"] + pre_total,
                "ticks != samples + pre-first missing")
            verify25.check(
                ticks + 2 <= token.count <= 2 * ticks + 1, "coverage")
            guard_ms = {
                "ready_after_ms": ready_wait_ms,
                "drained_after_ms": drained_wait_ms,
                "total_ms": ready_wait_ms + drained_wait_ms,
                "measured_in_host": False,
                "owner": "coordinator_external_measurement",
            }
            warnings = {
                "first": first > 250,
                "gap": gap > 250,
                "tail": tail > 250,
                "count": int(first > 250) + int(gap > 250) +
                int(tail > 250),
            }
            row = {
                "mode": mode,
                "rows": strip,
                "checks": guard.points,
                "first": first,
                "first_late": first > 250,
                "gapMs": gap,
                "gap_late": gap > 250,
                "tailMs": tail,
                "tail_late": tail > 250,
                "pre_first_missing": {
                    "no-instance": counts["no-instance"],
                    "no-positive-local": counts["no-positive-local"],
                    "events": missing_events,
                },
                "post_first_missing": {
                    "no-instance": post_counts["no-instance"],
                    "no-positive-local": post_counts["no-positive-local"],
                    "events": post_missing_events,
                },
                "sample": sample,
                "coverage": [ticks, token.count],
                "windows": [before, after],
                "sample_times_ms": sample_times_ms,
                "window_cutoff_ms": window_cutoff_ms,
                "wallMs": wall,
                "g_start_ms": g_start_ms,
                "start_to_wait_ms": start_to_wait_ms,
                "start_to_wait_scope": verify25.START_TO_WAIT_SCOPE,
                "x_send_ms": x_send_ms,
                "sampler_stop_ms": sampler_stop_ms,
                "handoff_verify_ms": handoff_verify_ms,
                "proc_wait_return_ms": proc_wait_return_ms,
                "summary_clock_ms": summary_clock_ms,
                "postExit": post_exit,
                "ready_wait_ms": ready_wait_ms,
                "drained_wait_ms": drained_wait_ms,
                "guard_windows_ms": guard_ms,
                "process_ms": process_ms,
                "warnings": warnings,
                "instant": point,
                "ownerFailure": token.failure,
            }
            stats_data = json.loads(stats.read_text(encoding="utf-8-sig"))
            return row, launch_checks, stats_data, output
    except BaseException as exc:
        primary = exc
        if "token" in locals() and getattr(token, "failure", None) is not None:
            partial["ownerFailure"] = token.failure
        try:
            exc.partial = partial
        except Exception:
            pass
        raise
    finally:
        reliable11.attempt(errors, monitor.close)
        if stderr_path.is_file():
            try:
                size = stderr_path.stat().st_size
            except OSError as exc:
                errors.append(exc)
            else:
                if size > 0:
                    errors.append(RuntimeError("child-stderr"))
        reliable11.finish(primary, errors)
