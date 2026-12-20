"""Strict single-flight transport and stage evidence for the RAW reopen experiments."""

import itertools
import json
import math
import struct
import subprocess
from time import perf_counter_ns

import gpu_study as gpu
from raw_pairs import Reject, check

HEAP = 0xC0000374


def sequence(fresh, export):
    steps = [("hello", "hello"), ("initial", "memory_report")]

    def phase(label, method):
        steps.extend([(label, method), (label + "_snapshot", "memory_report")])

    def view(label):
        steps.append((label + "_params", "get_params"))
        phase(label, "render_view")

    steps.append(("probe", "probe"))
    phase("open", "open")
    view("warm")
    view("hit")
    phase("set", "set_params")
    view("switch")
    phase("reset", "set_params")
    view("restore")
    if export:
        steps.append(("export_params", "get_params"))
        phase("export", "export_frame")
    steps.append(("close", "close"))
    if not fresh:
        steps.append(("photo_probe", "probe"))
        phase("photo_open", "open")
        view("photo_first")
        steps.append(("photo_close", "close"))
    return [*steps, ("shutdown", "shutdown")]


def failure(audit, error):
    code = audit.get("exit_code")
    status = code & 0xFFFFFFFF if type(code) is int else None
    eof = isinstance(error, EOFError)
    timeout = audit.get("timeout", False) or isinstance(error, (TimeoutError, subprocess.TimeoutExpired))
    killed = timeout or audit.get("forced", False)
    heap = not killed and status == HEAP
    if killed:
        cause = "timeout" if timeout else "forced_cleanup"
    elif heap:
        cause = "heap_corruption"
    elif status == 3:
        cause = "device_lost"
    elif status:
        cause = "nonzero_exit"
    elif eof:
        cause = "eof"
    elif isinstance(error, (Reject, gpu.replay.ReplayError)):
        cause = "invalid_evidence"
    else:
        cause = "collector_error"
    # Fixed labels only. Never echo exception text or request arguments.
    faults = {
        "unexpected reply id": "wrong_request",
        "stale session": "stale_session",
        "stale frame": "stale_frame",
        "wrong photograph": "wrong_photo",
        "wrong first image": "wrong_photo",
        "wrong second image": "wrong_photo",
        "wrong ICC": "icc",
        "wrong TIFF or ICC": "export_mismatch",
        "control mismatch": "control_mismatch",
        "broken preview": "pixel_length",
        "failed request": "rpc_error",
    }
    if isinstance(error, (Reject, gpu.replay.ReplayError)):
        audit = {**audit, "check": faults.get(str(error), "contract")}
    return {
        **audit,
        "status": "failed",
        "reason": cause,
        "eof": eof,
        "exit_hex": f"0x{status:08X}" if status is not None else None,
        "target_signature": heap
        and eof
        and audit.get("phase") == "photo_open"
        and audit.get("method") == "open"
        and audit.get("closed_first") is True
        and audit.get("last_ok") == "photo_probe"
        and audit.get("state") == "await_reply",
    }


def read_reply(stream, rid, *, pixels=False):
    def take(n):
        data = stream.read(n)
        if len(data) != n:
            raise EOFError
        return data

    while True:
        h, n = struct.unpack("<II", take(8))
        check(0 < h <= 4 << 20 and n <= 16 << 20, "invalid frame length")
        head = json.loads(take(h), object_pairs_hook=gpu.raw.unique_fields)
        if "event" in head:
            check(n == 0 and not {"id", "ok", "result", "error"}.intersection(head), "ambiguous event")
            continue
        check(type(head.get("id")) is int and head["id"] == rid, "unexpected reply id")
        check(
            "error" not in head and head.get("ok") is True and type(head.get("result")) is dict,
            "failed request",
        )
        # A wrong or contradictory header already invalidates attribution.
        # Never turn its missing body into EOF on the expected request.
        check(bool(n) == pixels, "unexpected payload")
        return head["result"], take(n)


def end_of_stream(stream):
    # Only after a successful wait. A final queued duplicate is still a protocol error.
    check(stream.read(1) == b"", "unexpected trailing response")


def valid(x, zero=False):
    return type(x) in (int, float) and math.isfinite(x) and (x >= 0 if zero else x > 0)


def validate_open(result):
    check(
        set(result)
        == {"decode", "session", "raw_open", "raw_unpack", "raw_convert", "raw_process", "raw_total"},
        "missing RAW times",
    )
    check(all(valid(v, k == "raw_process") for k, v in result.items()), "invalid open timing")
    check(
        sum(result["raw_" + k] for k in ("open", "unpack", "process", "convert"))
        <= result["raw_total"] + 0.01,
        "RAW timing",
    )


def decode(reply):
    t = reply["timings_ms"]
    raw = t["raw"]
    check(t["prefetch_hit"] is False, "unexpected prefetch")
    check(
        raw["openmp_enabled"] is True and type(raw["workers"]) is int and raw["workers"] > 0, "RAW threads"
    )
    result = {"decode": t["decode"], "session": t["open"]}
    result.update({"raw_" + k: raw[k] for k in ("open", "unpack", "process", "convert", "total")})
    validate_open(result)
    return result


class Host(gpu.Host):
    def __init__(self, build, folder, arm, log, audit):
        self.steps = sequence(audit["fresh"], audit["export"])
        self.ids = {}
        self.sessions = []
        self.opens = {}
        super().__init__(build, folder, "A" if arm == "D" else arm, log, audit)
        audit["pid"] = self.p.pid

    def finish(self):
        end_of_stream(self.p.stdout)

    def request(self, method, args=None, timings=None, key=None):
        rid = self.next_id
        phase, expected = self.steps[rid - 1]
        check(method == expected and (key is None or phase == key), "wrong request")
        self.ids[rid] = phase
        self.audit.update(phase=phase, method=method, request=rid, state="send")
        start = perf_counter_ns()
        self.send(method, args)
        self.audit["state"] = "await_reply"
        result, body = read_reply(self.p.stdout, rid, pixels=method == "render_view")
        ms = (perf_counter_ns() - start) / 1e6
        self.audit["state"] = "validate"
        if method != "memory_report":
            self.metrics[phase] = ms
        if method == "open":
            sid = result["session"]
            check(type(sid) is str and sid and sid not in self.sessions, "stale session")
            self.sessions.append(sid)
            self.opens[phase] = decode(result)
        if method in ("close", "shutdown"):
            check(result == {}, "unexpected acknowledgement")
        if phase == "close":
            self.audit["closed_first"] = True
        if method == "memory_report":
            pf = result["prefetch"]
            check(
                all(type(pf[k]) is int and pf[k] == 0 for k in ("hits", "cache_entries", "cache_bytes")),
                "prefetch drift",
            )
            check(
                type(pf["misses"]) is int and pf["misses"] == len(self.sessions), "missing foreground open"
            )
            for k in ("process_peak_rss_bytes", "peak_vram_bytes"):
                check(valid(result[k], True), "resource measurement")
        self.audit.update(state="replied", last_ok=phase)
        return result, body


def labels_for(ids):
    expected = {0: ("init",)}
    for rid, phase in ids.items():
        if phase in ("probe", "photo_probe"):
            expected[rid] = ("probe_file",)
        elif phase in ("open", "photo_open"):
            expected[rid] = (
                "prefetch",
                "warm",
                "stage",
                "trim",
                "inner_probe",
                "probe_file",
                "open_file",
                "unpack",
                "pack",
                "join",
                "session",
            )
        elif phase in ("close", "photo_close"):
            expected[rid] = ("release",)
    return expected


def stages(data, ids, audit):
    """Preserve only known labels for crash localization. Warm and stage can overlap."""
    expected = labels_for(ids)
    allowed = {(i, name) for i, names in expected.items() for name in names}
    starts, ends = {}, {}
    for line in data.splitlines():
        if not line.startswith(b"CR65 "):
            continue
        _, token, event, stamp = line.decode("ascii").split()
        i, t = int(token), int(stamp)
        key = i, event[1:]
        check(key in allowed and t > 0, "unexpected stage")
        if event.startswith("+"):
            check(key not in starts, "duplicate start")
            starts[key] = t
        else:
            check(event.startswith("-") and key not in ends and 0 < starts[key] < t, "invalid end")
            ends[key] = t
        audit.update(last_marker=event, marker_request=i)
        audit["active"] = sorted(name for _, name in starts.keys() - ends.keys())
    check(starts.keys() == ends.keys() == allowed, "incomplete host trace")
    result = {}
    previous = 0
    for i, labels in expected.items():
        check(previous <= min(starts[i, k] for k in labels), "reversed request time")
        previous = max(ends[i, k] for k in labels)
        phase = ids.get(i, "startup")
        result[phase] = {k: (ends[i, k] - starts[i, k]) / 1e6 for k in labels}
        if "stage" in labels:
            chain = (
                "prefetch",
                "trim",
                "inner_probe",
                "open_file",
                "unpack",
                "pack",
                "join",
                "session",
            )
            check(all(ends[i, a] <= starts[i, b] for a, b in itertools.pairwise(chain)), "stage order")
            check(
                ends[i, "prefetch"] <= starts[i, "stage"] <= starts[i, "trim"]
                and ends[i, "pack"] <= ends[i, "stage"] <= starts[i, "join"],
                "stage bounds",
            )
            check(
                starts[i, "inner_probe"] <= starts[i, "probe_file"]
                and ends[i, "probe_file"] <= ends[i, "inner_probe"],
                "probe bounds",
            )
            check(
                ends[i, "prefetch"] <= starts[i, "warm"] and ends[i, "warm"] <= ends[i, "join"],
                "warm bounds",
            )
    return result
