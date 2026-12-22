"""Hooks for the single owner. No device work at import or command-line entry."""
from contextlib import contextmanager
import ctypes as ct
import os
import threading
from unittest.mock import patch

import capture09
import capture13
import probe14
import start09
from ladder import check


@contextmanager
def trials(role, result):
    import dir_capture as dc
    tm, host = dc.pc.tm, dc.pc.m.host.Host
    env, report = tm.env, host.segment_times
    check(role in tuple(probe14.ORDER) and probe14.FLAG not in os.environ, "role")

    def child(folder):
        values = env(folder)
        check(probe14.FLAG not in values and "CLEARROLL_ORT_OPT_LEVEL" not in values, "env")
        return dict(values, DIR14_SESSION=role)

    def collect(h, ep):
        ai = report(h, ep)
        result["trial"] = probe14.parse(bytes(h.log), role, result["stamps"])
        return ai

    with (patch.object(tm, "env", child), capture13.instrument(True, result)):
        # Chain through the 23 outer stamps before decoding the nested records.
        report = host.segment_times
        with patch.object(host, "segment_times", collect):
            yield


@contextmanager
def observation(role, result, basic):
    """Keep the original owner, both exclusivity calls and the regular cadence."""
    check(role in ("A", "B"), "arm")
    detail = result["observe"] = {}
    if role == "A":
        with capture09.timeline(detail, False):
            yield
        return
    probe = basic.probe
    ticks = detail["enumeration"] = []
    detail["hz"] = basic.hz

    def parts(pid, target):
        if not pid or threading.current_thread() is threading.main_thread():
            return probe(pid, target)
        check(target is None, "duplicate")
        row = (ct.c_longlong * 3)()
        status = probe(pid, row)
        if status == 0:
            ticks.append(list(row))
        return status

    with (start09.creation(detail.setdefault("creation", [])),
          patch.object(basic, "probe", parts), capture09.timeline(detail, True)):
        yield

def validate_observation(role, observation, record):
    import replay09
    check(role in ("A", "B"), "role")
    detailed = role == "B"
    data = dict(observation)
    n, calls = record["coverage"]
    if detailed:
        wall, cpu = data.pop("creation")[0] if len(data["creation"]) == 1 else (0, 0)
        check(type(wall) is type(cpu) is int and 0 < wall <= record["entry"]["ready"][0]*1e6
              and 0 <= cpu <= wall+32_000_000, "creation")
        hz, parts = data.pop("hz"), data.pop("enumeration")
        check(type(hz) is int and 1 <= hz <= 10**10 and len(parts) == calls-1, "enumerations")
        cursor = iter(parts)
        for stamps in data["ticks"]:
            for i in range(2, len(stamps)-4, 2):
                row = next(cursor)
                check(len(row) == 3 and all(type(v) is int and v >= 0 for v in row)
                      and sum(row)*10**9 <= (stamps[i+1][0]-stamps[i][0]+2000)*hz, "bracket")
        check(next(cursor, None) is None, "extra")
    diag = record["diagnostic"]
    replay09.trace(data, n, detailed, diag, calls, record["entry"]["sample"]["row"])
    if detailed:
        replay09.export_window(data, diag["segments"])
