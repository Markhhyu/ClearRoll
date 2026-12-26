"""Strict synthetic Run extension to the single-owner API-24 probe."""
import math
import struct

import api14
from ladder import check, read
from test_dir09_oracle import number

ORDER = "FSSF"


def source(native, block):
    start = "    Device device;"
    end = "    command('X');"
    check(native.count(start) == native.count(end) == native.count('L"FENK"') == 1, "source")
    head = native[:native.index(start)].replace('L"FENK"', 'L"FS"')
    return "#include <vector>\n#include <fstream>\n" + head + block + "\n" + native[native.index(end):]


def intervals(clocks, role, step):
    check(role in ("F", "S") and type(step) is int and 0 <= step < 3, "step")
    wall, cpu = api14.durations(clocks, 8)
    skipped = {0, 1} if role == "S" and step == 1 else {6} if role == "S" and step == 0 else set()
    for index, elapsed in enumerate(wall):
        if index in skipped:
            check(elapsed == cpu[index] == 0, "session reuse")
        else:
            check(elapsed > 0, "missing duration")
    return wall, cpu


def profile(events, pid, create, runs):
    """Keep every execution, including repeated identical fused node names."""
    number(pid, 1, 2**32-1, True)
    check(type(events) is list and 1 <= len(runs) <= 2, "events")
    sessions, calls, kernels = [], [], []
    identities = {}
    for ev in events:
        check(ev["pid"] == pid and type(ev["pid"]) is int and ev["ph"] == "X", "event")
        name = ev["name"]
        if ev["cat"] == "Node":
            args = ev["args"]
            op = args["op_name"]
            key = name, args.get("node_index"), op
            check(args["provider"].lower() == "dmlexecutionprovider"
                  and name.endswith("_kernel_time")
                  and op.lower().startswith("dmlfusednode"), "placement")
            kernels.append([ev["ts"], ev["dur"], identities.setdefault(key, len(identities))])
        elif ev["cat"] == "Session" and name == "model_run":
            calls.append([ev["ts"], ev["dur"]])
        elif ev["cat"] == "Session" and name in ("model_loading_uri","session_initialization"):
            sessions.append(ev)
        else:
            check(ev["cat"] == "Session" and name == "SequentialExecutor::Execute", "unexpected event")
    init = api14.events(sessions, "F", pid, create)
    result = dict(init=init, calls=calls, dml=kernels)
    validate_profile(result, create, runs)
    return result


def validate_profile(record, create, runs):
    check(set(record) == {"init", "calls", "dml"}, "profile")
    api14.validate_profile(record["init"], create)
    end = sum(record["init"][-1])
    check(len(record["calls"]) == len(runs) == len(record["dml"]), "kernel count")
    for (t, dt), (at, length, node), elapsed in zip(record["calls"], record["dml"], runs, strict=True):
        number(t, end, 100_000_000, True)
        number(dt, 1, elapsed//1000+2, True)
        number(at, t, t+dt, True)
        number(length, 1, t+dt-at+1, True)
        number(node, 0, 0, True)
        end = t+dt


def check_plane(data):
    check(len(data) == 4*1024**2, "mask shape")
    low = high = struct.unpack_from("<f", data)[0]
    for v, in struct.iter_unpack("<f", data):
        check(math.isfinite(v), "nonfinite")
        if v < low:
            low = v
        if v > high:
            high = v
    check(low < high, "constant mask")


def collect(work, pid, role, step, clocks, arms, reference):
    elapsed = intervals(clocks, role, step)[0]
    path = work/f"{step}.bin"
    check(path.is_file() and not path.is_symlink() and path.stat().st_size == 4*1024**2, "output")
    data = path.read_bytes()
    check_plane(data)
    check(reference.setdefault(step, data) == data and len(set(reference.values())) == len(reference), "stale")
    if role == "S" and step == 0:
        # Profiling stays open until the second Run has returned.
        return None
    retained = role == "S" and step == 1
    start = 0 if retained else step
    if retained:
        check(not list((work/"1").iterdir()), "unexpected session")
    file, = (work/str(start)).iterdir()
    check(file.is_file() and not file.is_symlink() and file.name.startswith("ort_")
          and file.suffix == ".json" and file.stat().st_size < 8 << 20, "profile file")
    first = intervals(arms[0]["clocks"], role, 0)[0] if retained else elapsed
    return profile(read(file), pid, first[1], ([first[3]] if retained else [])+[elapsed[3]])
