"""Lightweight isolated selftest for the decay diagnostics.

Run with an explicit fresh directory outside the repository::

    python -B scripts/inference-study/isnet/decay/diagnostics/selftest.py --work <fresh-external-dir>

The test uses a tiny sleeping/failing fake probe instead of ORT/ISNet, never
compiles anything, keeps synthetic CPU work tiny (1.15 s x1 and 0.1 s x2), and
writes all logs and outputs under ``--work``.  It validates launch.py drop-in
parity, ``env.json`` telemetry/anonymization, Job nesting/inherited limits,
independent JobObjectCpuRateControlInformation(15) queries, LimitFlags names,
read-only PDH effective-frequency diagnostics, the optional ExecutionSpeed
switch semantics/refusals, budgets, direct worker argument validation, and the
bounded non-ORT CPU control with ~1 s buckets.  Cycle/throughput fields are
validated by denominator and increment (zero/unknown CPU denominator must be
null; positive denominators are recomputed from measured values), with
deterministic positive/negative mutations and no latency/performance gates.
"""

from __future__ import annotations

import ast
import ctypes as c
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import traceback

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
OBSERVE = HERE / "observe.py"
CPU_CONTROL = HERE / "cpu_control.py"
LAUNCH = HERE.parents[1] / "launch.py"

FAKE_PROBE = r'''
import ctypes as c, json, os, sys, time
model, inputs, data, order, mode = sys.argv[1:6]

def self_qos():
    try:
        k = c.WinDLL("kernel32", use_last_error=True)
        k.GetCurrentProcess.restype = c.c_void_p
        class PTS(c.Structure):
            _fields_ = [("Version", c.c_uint32), ("ControlMask", c.c_uint32), ("StateMask", c.c_uint32)]
        if not hasattr(k, "GetProcessInformation"):
            return {"ok": False, "error": "missing API"}
        fn = k.GetProcessInformation
        fn.argtypes = [c.c_void_p, c.c_int, c.c_void_p, c.c_uint32]
        fn.restype = c.c_int
        st = PTS(); st.Version = 1
        ok = fn(c.c_void_p(k.GetCurrentProcess()), 4, c.byref(st), c.sizeof(st))
        if not ok:
            return {"ok": False, "error": "WinError %d" % c.get_last_error()}
        return {"ok": True, "version": st.Version, "controlMask": st.ControlMask, "stateMask": st.StateMask}
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__}

def self_priority():
    try:
        k = c.WinDLL("kernel32", use_last_error=True)
        k.GetCurrentProcess.restype = c.c_void_p
        fn = k.GetPriorityClass
        fn.argtypes = [c.c_void_p]
        fn.restype = c.c_uint32
        c.set_last_error(0)
        value = int(fn(c.c_void_p(k.GetCurrentProcess())))
        if value == 0:
            return {"ok": False, "error": "WinError %d" % c.get_last_error()}
        return {"ok": True, "value": value, "hex": "0x%x" % value}
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__}

keys = ("CLEARROLL_ORT_EP", "CLEARROLL_ORT_THREADS", "SPEKTRALAB_ORT_THREADS",
        "CLEARROLL_ORT_OPT_LEVEL", "CLEARROLL_TEST_DATA_DIR", "APPDATA",
        "LOCALAPPDATA", "WEBVIEW2_USER_DATA_FOLDER", "TEMP", "TMP",
        "CLEARROLL_ORT_DIR", "CLEARROLL_RETOUCH_CACHE_DIR", "SPEKTRALAB_ORT_DIR",
        "CLEARROLL_SEGMENTATION_MODEL", "SPEKTRALAB_SEGMENTATION_MODEL",
        "SPEKTRALAB_ORT_EP")
report = {
    "mode": mode, "order": order, "argc": len(sys.argv), "cwd": os.getcwd(),
    "env": {k: os.environ.get(k) for k in keys},
    "dirs": {k: os.path.isdir(os.environ.get(k, "")) for k in
             ("CLEARROLL_TEST_DATA_DIR", "APPDATA", "LOCALAPPDATA",
              "WEBVIEW2_USER_DATA_FOLDER", "TEMP", "TMP")},
    "qosStart": self_qos(),
    "priorityStart": self_priority(),
    "pid": os.getpid(),
}
if mode == "hang":
    open(os.path.join(data, "fake.pid"), "w").write(str(os.getpid()))
    time.sleep(60)
    sys.exit(0)
if mode == "fail":
    report["qosEnd"] = self_qos()
    json.dump(report, open(os.path.join(data, "report.json"), "w"))
    sys.exit(7)
if mode == "fast":
    report["qosEnd"] = self_qos()
    json.dump(report, open(os.path.join(data, "report.json"), "w"))
    sys.exit(0)
time.sleep(1.1)
report["qosEnd"] = self_qos()
json.dump(report, open(os.path.join(data, "report.json"), "w"))
'''

BUDGET_HELPER = r'''
import ctypes as c, importlib.util, json, os, pathlib, sys, time
sys.dont_write_bytecode = True
obs_path, work, exe, fake, outcome_path = sys.argv[1:6]
spec = importlib.util.spec_from_file_location("observe_under_test", obs_path)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
mod.BUDGET_MS = 1200
out = pathlib.Path(work)
out.mkdir()
outcome = {"raised": False}
try:
    mod.run(exe, fake, "model.onnx", "inputs", str(out), "010101010101", "hang", "A", True)
except Exception as exc:
    outcome.update({"raised": True, "type": type(exc).__name__, "message": str(exc)})
pid_file = out / "data" / "fake.pid"
if pid_file.exists():
    pid = int(pid_file.read_text())
    k = c.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.argtypes = [c.c_uint32, c.c_int, c.c_uint32]
    k.OpenProcess.restype = c.c_void_p
    k.CloseHandle.argtypes = [c.c_void_p]
    k.CloseHandle.restype = c.c_int
    k.WaitForSingleObject.argtypes = [c.c_void_p, c.c_uint32]
    k.WaitForSingleObject.restype = c.c_uint32
    alive = False
    for _ in range(20):
        handle = k.OpenProcess(0x1000, False, pid)
        if not handle:
            break
        # WAIT_TIMEOUT (258) on a terminated process object means still running.
        if k.WaitForSingleObject(c.c_void_p(handle), 0) != 258:
            k.CloseHandle(c.c_void_p(handle))
            break
        k.CloseHandle(c.c_void_p(handle))
        alive = True
        time.sleep(0.05)
    outcome["pidAliveAfter"] = alive
else:
    outcome["pidAliveAfter"] = None
pathlib.Path(outcome_path).write_text(json.dumps(outcome) + "\n", encoding="utf-8")
'''


def checked(cond, message):
    if not cond:
        raise AssertionError(message)


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def contain_self_marker():
    k = c.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.argtypes = [c.c_void_p, c.c_wchar_p]
    k.CreateJobObjectW.restype = c.c_void_p
    k.SetInformationJobObject.argtypes = [c.c_void_p, c.c_int, c.c_void_p, c.c_uint32]
    k.SetInformationJobObject.restype = c.c_int
    k.AssignProcessToJobObject.argtypes = [c.c_void_p, c.c_void_p]
    k.AssignProcessToJobObject.restype = c.c_int
    k.GetCurrentProcess.argtypes = []
    k.GetCurrentProcess.restype = c.c_void_p
    job = k.CreateJobObjectW(None, None)
    if not job:
        raise OSError("CreateJobObjectW failed")
    info = (c.c_uint32 * 36)()
    info[4] = 0x2000 | 0x0008  # KILL_ON_JOB_CLOSE | ACTIVE_PROCESS
    info[10] = 16              # distinctive ActiveProcessLimit marker
    if not k.SetInformationJobObject(c.c_void_p(job), 9, info, c.sizeof(info)):
        raise OSError(f"SetInformationJobObject failed: {c.get_last_error()}")
    if not k.AssignProcessToJobObject(c.c_void_p(job), c.c_void_p(k.GetCurrentProcess())):
        raise OSError(f"AssignProcessToJobObject failed: {c.get_last_error()}")
    return c.c_void_p(job)


class Ctx:
    def __init__(self, work):
        self.work = work
        self.logs = work / "logs"
        self.logs.mkdir(parents=True)
        self.fake = work / "fake_probe.py"
        self.fake.write_text(FAKE_PROBE, encoding="utf-8")
        self.budget_helper = work / "budget_helper.py"
        self.budget_helper.write_text(BUDGET_HELPER, encoding="utf-8")
        self.py = sys.executable
        self.results = []
        self.log_counter = 0
        self.observe = load_module("observe_under_test", OBSERVE)
        self.cpu_control = load_module("cpu_control_under_test", CPU_CONTROL)

    def clean_env(self, **overrides):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("CLEARROLL_") and not k.startswith("SPEKTRALAB_")
               and k != "WEBVIEW2_USER_DATA_FOLDER"}
        env.update(overrides)
        return env

    def run_logged(self, name, cmd, env=None, timeout=40):
        self.log_counter += 1
        log_path = self.logs / f"{self.log_counter:02d}-{name}.log"
        with log_path.open("xb") as log:
            completed = subprocess.run(
                cmd, cwd=str(self.work), env=env, stdout=log, stderr=subprocess.STDOUT,
                timeout=timeout)
        return completed.returncode, log_path

    def log_tail(self, log_path, lines=6):
        try:
            text = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
            return " | ".join(text[-lines:])
        except Exception:
            return ""

    def observe_args(self, out_dir, mode="measure", arm="A", extra=()):
        out_dir.mkdir()
        return [self.py, "-B", str(OBSERVE), *extra, self.py, str(self.fake),
                "model.onnx", "inputs", str(out_dir), "010101010101", mode, arm]

    def run_observe(self, name, out_dir, mode="measure", arm="A", extra=(), env=None):
        cmd = self.observe_args(out_dir, mode, arm, extra)
        return self.run_logged(name, cmd, env=self.clean_env() if env is None else env)

    def check(self, name, fn):
        started = time.perf_counter()
        try:
            detail = fn()
            elapsed = round((time.perf_counter() - started) * 1000, 1)
            self.results.append({"name": name, "ok": True, "detail": detail, "ms": elapsed})
            print(f"[PASS] {name} ({elapsed} ms)" + (f" - {detail}" if detail else ""))
            return True
        except Exception as exc:
            elapsed = round((time.perf_counter() - started) * 1000, 1)
            tb = traceback.format_exc(limit=3).strip().splitlines()[-1]
            self.results.append({"name": name, "ok": False,
                                 "error": f"{type(exc).__name__}: {exc}", "tb": tb, "ms": elapsed})
            print(f"[FAIL] {name} ({elapsed} ms): {type(exc).__name__}: {exc}")
            return False


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def stdlib_only(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    roots = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            roots.add(node.module.split(".")[0])
    bad = sorted(root for root in roots if root not in sys.stdlib_module_names)
    return roots, bad


def expected_cycle_rate_from_100ns(delta, raw_cpu_100ns):
    """Contract mirror: zero/unknown CPU denominator or invalid delta -> None."""
    if delta is None or raw_cpu_100ns is None:
        return None
    if isinstance(delta, bool) or isinstance(raw_cpu_100ns, bool):
        return None
    if not isinstance(delta, int) or delta < 0:
        return None
    if not isinstance(raw_cpu_100ns, int) or raw_cpu_100ns <= 0:
        return None
    return int(round(delta / (raw_cpu_100ns / 10_000_000.0)))


def _raw_cpu_delta_100ns(start_snapshot, end_snapshot):
    try:
        if not isinstance(start_snapshot, dict) or not isinstance(end_snapshot, dict):
            return None
        if not start_snapshot.get("available") or not end_snapshot.get("available"):
            return None
        st = start_snapshot.get("times")
        et = end_snapshot.get("times")
        if not isinstance(st, dict) or not isinstance(et, dict):
            return None
        if not all(k in st and k in et for k in ("kernelTime100ns", "userTime100ns")):
            return None
        return int((et["kernelTime100ns"] + et["userTime100ns"])
                   - (st["kernelTime100ns"] + st["userTime100ns"]))
    except Exception:
        return None


def _validate_rounded_cpu_rate(delta, cpu_ms, rate, context):
    """Validate rate against stored rounded ms denominator and cycle delta."""
    if cpu_ms <= 0:
        checked(rate is None,
                f"{context}: zero/unknown CPU denominator must yield null rate, got {rate!r}")
        return
    checked(isinstance(rate, int) and not isinstance(rate, bool) and rate >= 0,
            f"{context}: positive CPU denominator requires non-negative integer rate, got {rate!r}")
    if delta == 0:
        checked(rate == 0,
                f"{context}: zero cycle delta with positive denominator must yield 0, got {rate}")
        return
    raw_lo = max(1, int(round((cpu_ms - 0.0005) * 10000)))
    raw_hi = int(round((cpu_ms + 0.0005) * 10000))
    expected_min = int(round(delta / (raw_hi / 10_000_000.0)))
    expected_max = int(round(delta / (raw_lo / 10_000_000.0)))
    checked(expected_min - 1 <= rate <= expected_max + 1,
            f"{context}: rate {rate} outside recompute interval [{expected_min}, {expected_max}] "
            f"for delta={delta}, cpuMs={cpu_ms}")


def validate_child_cycles(cycles, start_snapshot=None, end_snapshot=None, context="cycles"):
    """Validate child.cycles against denominator, measured snapshots and cycle delta."""
    checked(isinstance(cycles, dict), f"{context}: cycles block missing")
    checked(cycles.get("kind") == "cycleCounterProxy"
            and cycles.get("isEffectiveFrequency") is False,
            f"{context}: cycle proxy not clearly separated from effective frequency")
    checked("NOT an effective frequency" in (cycles.get("interpretation") or ""),
            f"{context}: cycle interpretation warning missing")
    if not cycles.get("available"):
        checked(bool(cycles.get("error")), f"{context}: unavailable cycle proxy needs error")
        return "unavailable"
    start = cycles.get("start")
    end = cycles.get("end")
    delta = cycles.get("delta")
    checked(isinstance(start, int) and not isinstance(start, bool) and start >= 0,
            f"{context}: start cycle counter invalid: {start!r}")
    checked(isinstance(end, int) and not isinstance(end, bool) and end >= 0,
            f"{context}: end cycle counter invalid: {end!r}")
    checked(delta == end - start, f"{context}: delta {delta!r} != end-start {end - start}")
    checked(isinstance(delta, int) and not isinstance(delta, bool) and delta >= 0,
            f"{context}: cycle delta invalid: {delta!r}")
    stored = cycles.get("cpuDeltaMs")
    rate = cycles.get("cyclesPerCpuSecond")
    raw = _raw_cpu_delta_100ns(start_snapshot, end_snapshot)
    if raw is not None:
        checked(raw >= 0, f"{context}: raw CPU delta negative: {raw}")
        expected_ms = round(raw / 10000.0, 3)
        checked(isinstance(stored, (int, float)) and not isinstance(stored, bool)
                and abs(stored - expected_ms) <= 1e-9,
                f"{context}: cpuDeltaMs {stored!r} != recomputed {expected_ms} from raw {raw} (100ns)")
        if raw == 0:
            checked(rate is None,
                    f"{context}: zero raw CPU denominator must yield null cyclesPerCpuSecond, "
                    f"got {rate!r}")
        else:
            expected = expected_cycle_rate_from_100ns(delta, raw)
            checked(isinstance(rate, int) and not isinstance(rate, bool) and rate == expected,
                    f"{context}: cyclesPerCpuSecond {rate!r} != recomputed {expected} "
                    f"from delta={delta}, rawCpu={raw} (100ns)")
        return f"rate={rate} (raw={raw}100ns)"
    checked(stored is None or (isinstance(stored, (int, float))
                               and not isinstance(stored, bool)
                               and math.isfinite(stored) and stored >= 0),
            f"{context}: cpuDeltaMs invalid: {stored!r}")
    if stored is None:
        checked(rate is None,
                f"{context}: unknown CPU denominator must yield null cyclesPerCpuSecond, got {rate!r}")
    else:
        _validate_rounded_cpu_rate(delta, float(stored), rate, context)
    return f"rate={rate} (stored={stored}ms)"


def validate_cycle_sample_row(row, context="cycleRow"):
    checked(isinstance(row, list) and len(row) == 5,
            f"{context}: expected 5 columns, got {len(row) if isinstance(row, list) else type(row)}")
    ms, delta, cpu_ms, rate, peak = row
    checked(isinstance(ms, (int, float)) and not isinstance(ms, bool)
            and math.isfinite(ms) and ms >= 0, f"{context}: ms invalid: {ms!r}")
    checked(isinstance(peak, int) and not isinstance(peak, bool) and peak >= 0,
            f"{context}: peak working set invalid: {peak!r}")
    if delta is not None:
        checked(isinstance(delta, int) and not isinstance(delta, bool) and delta >= 0,
                f"{context}: cycle delta invalid: {delta!r}")
    if cpu_ms is not None:
        checked(isinstance(cpu_ms, (int, float)) and not isinstance(cpu_ms, bool)
                and math.isfinite(cpu_ms) and cpu_ms >= 0,
                f"{context}: cpuDeltaMs invalid: {cpu_ms!r}")
    if delta is None or cpu_ms is None:
        checked(rate is None,
                f"{context}: missing cycle delta or CPU denominator must yield null rate, got {rate!r}")
        return
    _validate_rounded_cpu_rate(delta, float(cpu_ms), rate, context)


def validate_cpu_control_cycle_proxy(report, context="cpuControl"):
    proxy = report.get("cycleProxy")
    checked(isinstance(proxy, dict), f"{context}: cycleProxy block missing")
    checked(proxy.get("kind") == "cycleCounterProxy"
            and proxy.get("isEffectiveFrequency") is False
            and "NOT an effective frequency" in (proxy.get("interpretation") or ""),
            f"{context}: cycleProxy separation/interpretation wrong")
    agg = report.get("aggregate") or {}
    total_cycles = agg.get("totalCyclesDelta")
    total_cpu = agg.get("totalProcessCpuMs")
    rate = proxy.get("cyclesPerCpuSecondAggregate")
    if total_cycles is None or total_cpu is None:
        checked(rate is None, f"{context}: missing aggregate denominator/cycles requires null rate, got {rate!r}")
    else:
        checked(isinstance(total_cpu, (int, float)) and not isinstance(total_cpu, bool)
                and math.isfinite(total_cpu) and total_cpu >= 0,
                f"{context}: totalProcessCpuMs invalid: {total_cpu!r}")
        checked(isinstance(total_cycles, int) and not isinstance(total_cycles, bool)
                and total_cycles >= 0, f"{context}: totalCyclesDelta invalid: {total_cycles!r}")
        if total_cpu == 0:
            checked(rate is None,
                    f"{context}: zero aggregate CPU denominator must yield null rate, got {rate!r}")
        else:
            expected = int(round(total_cycles / (total_cpu / 1000.0)))
            checked(isinstance(rate, int) and not isinstance(rate, bool) and rate == expected,
                    f"{context}: aggregate rate {rate!r} != recomputed {expected} "
                    f"from cycles={total_cycles}, cpuMs={total_cpu}")
    ok_workers = []
    for worker in report.get("workers", []):
        result = worker.get("result")
        if not isinstance(result, dict) or result.get("status") != "ok":
            continue
        ok_workers.append(result)
        cycles_delta = result.get("cyclesDelta")
        cpu_ms = result.get("processCpuMs")
        worker_rate = result.get("cyclesPerCpuSecond")
        if cycles_delta is not None:
            checked(isinstance(cycles_delta, int) and not isinstance(cycles_delta, bool)
                    and cycles_delta >= 0, f"{context}: worker cyclesDelta invalid: {cycles_delta!r}")
        if cycles_delta is None or cpu_ms is None:
            checked(worker_rate is None,
                    f"{context} worker {worker.get('index')}: missing cycles/CPU must yield null rate")
        else:
            checked(isinstance(cpu_ms, (int, float)) and not isinstance(cpu_ms, bool)
                    and math.isfinite(cpu_ms) and cpu_ms >= 0,
                    f"{context}: worker processCpuMs invalid: {cpu_ms!r}")
            _validate_rounded_cpu_rate(cycles_delta, float(cpu_ms), worker_rate,
                                       f"{context} worker {worker.get('index')}")
    proxy_workers = proxy.get("perWorker")
    if proxy_workers is not None:
        checked(isinstance(proxy_workers, list) and len(proxy_workers) == len(ok_workers),
                f"{context}: perWorker length mismatch")
    if ok_workers and not proxy.get("available"):
        checked(bool(proxy.get("error")), f"{context}: unavailable cycleProxy needs error")
    return f"aggregateRate={rate}"


BUCKET_COLUMNS = ["bucket", "targetMs", "elapsedMs", "processCpuMs", "iterations",
                  "deltaElapsedMs", "deltaCpuMs", "deltaIterations",
                  "iterationsPerCpuSecond", "partial"]


def validate_worker_buckets(result, context="worker"):
    checked(isinstance(result, dict) and result.get("status") == "ok",
            f"{context}: worker result not ok")
    checked(result.get("bucketIntervalMs") == 1000, f"{context}: bucket interval wrong")
    checked(result.get("bucketColumns") == BUCKET_COLUMNS,
            f"{context}: bucket columns wrong: {result.get('bucketColumns')}")
    buckets = result.get("buckets")
    checked(isinstance(buckets, list) and result.get("bucketCount") == len(buckets),
            f"{context}: bucket count mismatch")
    requested = result.get("requestedSeconds")
    max_buckets = int(math.ceil(requested)) + 2 if isinstance(requested, (int, float)) else 4
    checked(1 <= len(buckets) <= max_buckets,
            f"{context}: bucket count {len(buckets)} outside [1, {max_buckets}]")
    for index, row in enumerate(buckets):
        checked(isinstance(row, list) and len(row) == 10,
                f"{context}: bucket row arity invalid")
        bucket, target_ms, elapsed_ms, cpu_ms, iterations = row[:5]
        delta_elapsed, delta_cpu, delta_iter, rate, partial = row[5:]
        checked(isinstance(bucket, int) and not isinstance(bucket, bool) and bucket >= 1,
                f"{context}: bucket index invalid: {bucket!r}")
        checked(target_ms == bucket * 1000, f"{context}: bucket target mismatch")
        for label, value in (("elapsedMs", elapsed_ms), ("processCpuMs", cpu_ms),
                             ("deltaElapsedMs", delta_elapsed), ("deltaCpuMs", delta_cpu)):
            checked(isinstance(value, (int, float)) and not isinstance(value, bool)
                    and math.isfinite(value) and value >= 0,
                    f"{context}: bucket {label} invalid: {value!r}")
        checked(isinstance(iterations, int) and not isinstance(iterations, bool)
                and iterations >= 0, f"{context}: bucket iterations invalid")
        checked(isinstance(delta_iter, int) and not isinstance(delta_iter, bool)
                and delta_iter >= 0, f"{context}: bucket deltaIterations invalid")
        checked(isinstance(partial, bool), f"{context}: bucket partial flag invalid")
        if delta_cpu <= 0:
            checked(rate is None,
                    f"{context}: zero/negative bucket CPU denominator must yield null rate, got {rate!r}")
        else:
            checked(isinstance(rate, (int, float)) and not isinstance(rate, bool)
                    and math.isfinite(rate) and rate >= 0,
                    f"{context}: positive bucket CPU denominator requires non-negative rate, got {rate!r}")
            if delta_iter == 0:
                checked(rate == 0, f"{context}: zero deltaIterations with positive CPU must yield 0")
            else:
                raw_lo_ms = delta_cpu - 0.0005
                raw_hi_ms = delta_cpu + 0.0005
                expected_min = delta_iter * 1000.0 / raw_hi_ms
                expected_max = (delta_iter * 1000.0 / raw_lo_ms
                                if raw_lo_ms > 0 else float("inf"))
                checked(expected_min - 0.15 <= rate <= expected_max + 0.15,
                        f"{context}: bucket rate {rate} outside recompute interval "
                        f"[{expected_min:.3f}, {expected_max:.3f}] for deltaIter={delta_iter}, "
                        f"deltaCpuMs={delta_cpu}")
        if partial:
            checked(index == len(buckets) - 1, f"{context}: partial bucket must be last")
            checked(elapsed_ms < target_ms,
                    f"{context}: partial bucket elapsed {elapsed_ms} must be below target {target_ms}")
        else:
            checked(elapsed_ms >= target_ms,
                    f"{context}: full bucket elapsed {elapsed_ms} must be at least target {target_ms}")
    for prev_row, next_row in zip(buckets, buckets[1:]):
        checked(next_row[2] >= prev_row[2] and next_row[3] >= prev_row[3]
                and next_row[4] >= prev_row[4], f"{context}: bucket cumulative not monotonic")
    last = buckets[-1]
    checked(last[4] == result.get("iterations"),
            f"{context}: last bucket iterations != worker iterations")
    checked(isinstance(result.get("elapsedMs"), (int, float))
            and isinstance(result.get("processCpuMs"), (int, float)),
            f"{context}: worker timing totals missing")
    if last[9]:
        checked(abs(last[2] - result["elapsedMs"]) <= 0.01,
                f"{context}: partial bucket elapsed != worker elapsed")
        checked(abs(last[3] - result["processCpuMs"]) <= 0.01,
                f"{context}: partial bucket CPU != worker CPU")
    else:
        checked(result["elapsedMs"] >= last[2] and result["elapsedMs"] - last[2] < 1.0,
                f"{context}: worker elapsed not consistent with last full bucket")
        checked(abs(last[3] - result["processCpuMs"]) <= 0.05,
                f"{context}: worker CPU not consistent with last full bucket")
    checked(sum(row[7] for row in buckets) == last[4],
            f"{context}: bucket iteration deltas do not sum")
    checked(abs(sum(row[6] for row in buckets) - last[3]) <= 0.05,
            f"{context}: bucket CPU deltas do not sum")
    checked(abs(sum(row[5] for row in buckets) - last[2]) <= 0.05,
            f"{context}: bucket elapsed deltas do not sum")
    return buckets


PRIORITY_CLASS_NAMES = {
    0x40: "idle",
    0x4000: "below_normal",
    0x20: "normal",
    0x8000: "above_normal",
    0x80: "high",
    0x100: "realtime",
}


def validate_priority_consistency(external, self_read, context="priority"):
    """External sampled priority value/name must match child self-read and mapping."""
    checked(isinstance(external, dict), f"{context}: external priority snapshot missing")
    checked(isinstance(self_read, dict) and self_read.get("ok") is True,
            f"{context}: fake child GetPriorityClass self-read failed: {self_read}")
    self_value = self_read.get("value")
    checked(isinstance(self_value, int) and not isinstance(self_value, bool)
            and self_value > 0, f"{context}: child self-read value invalid: {self_value!r}")
    if "hex" in self_read:
        checked(self_read["hex"] == f"0x{self_value:x}",
                f"{context}: child self-read hex invalid: {self_read.get('hex')!r}")
    value = external.get("value")
    checked(isinstance(value, int) and not isinstance(value, bool) and value > 0,
            f"{context}: external priority value invalid: {value!r}")
    checked(value == self_value,
            f"{context}: external value 0x{value:x} != child self-read 0x{self_value:x}")
    checked(external.get("hex") == f"0x{value:x}",
            f"{context}: external hex {external.get('hex')!r} != 0x{value:x}")
    expected_name = PRIORITY_CLASS_NAMES.get(value)
    checked(external.get("name") == expected_name,
            f"{context}: external name {external.get('name')!r} != mapping {expected_name!r} "
            f"for 0x{value:x}")
    checked(external.get("recognized") is (expected_name is not None),
            f"{context}: external recognized flag {external.get('recognized')!r} mismatches "
            f"mapping for 0x{value:x}")
    return f"0x{value:x}/{expected_name}"


def t_static(ctx):
    for path in (OBSERVE, CPU_CONTROL, Path(__file__)):
        checked(path.is_file(), f"missing {path.name}")
    obs_roots, obs_bad = stdlib_only(OBSERVE)
    cc_roots, cc_bad = stdlib_only(CPU_CONTROL)
    checked(not obs_bad, f"observe.py non-stdlib imports: {obs_bad}")
    checked(not cc_bad, f"cpu_control.py non-stdlib imports: {cc_bad}")
    for root in ("onnxruntime", "numpy", "torch", "psutil"):
        checked(root not in obs_roots and root not in cc_roots, f"forbidden import {root}")
    obs_src = OBSERVE.read_text(encoding="utf-8")
    cc_src = CPU_CONTROL.read_text(encoding="utf-8")
    readme_src = (HERE / "README.md").read_text(encoding="utf-8")
    checked("E/" not in readme_src and "/evidence" not in readme_src,
            "local evidence/task path leaked into README")
    checked("CREATE_BREAKAWAY_FROM_JOB" not in obs_src + cc_src, "breakaway flag present")
    checked("--disable-execution-speed" in obs_src, "switch missing")
    checked("launch.json" in obs_src and "env.json" in obs_src, "outputs missing")
    checked("cpu_control.json" in cc_src, "cpu control output missing")
    checked("JobObjectCpuRateControlInformation" in obs_src
            and "JobObjectCpuRateControlInformation" in cc_src, "class 15 query missing")
    checked("CPU_RATE_CONTROL_HARD_CAP" not in obs_src + cc_src, "old wrong limit name remains")
    checked("PdhAddEnglishCounterW" in obs_src and "PdhAddEnglishCounterW" in cc_src,
            "PDH English counter diagnostic missing")
    checked("% Processor Performance" in obs_src and "% Processor Performance" in cc_src,
            "PDH counter name missing")
    expected_names = ["JOB_MEMORY_LOW", "JOB_READ_BYTES", "JOB_WRITE_BYTES",
                      "CPU_RATE_CONTROL", "IO_RATE_CONTROL", "NET_RATE_CONTROL"]
    for label, mod in (("observe", ctx.observe), ("cpu_control", ctx.cpu_control)):
        names = mod._limit_flag_names(0x8000 | 0x10000 | 0x20000 | 0x40000 | 0x80000 | 0x100000)
        checked(names == expected_names, f"{label} high LimitFlags mapping wrong: {names}")
        unknown = mod._limit_flag_names(0x80000 | 0x200000)
        checked(unknown == ["IO_RATE_CONTROL", "UNKNOWN_0x200000"],
                f"{label} unknown LimitFlags not preserved: {unknown}")
    return f"observe imports={len(obs_roots)} cpu_control imports={len(cc_roots)} stdlib-only"


def assert_launch_schema(launch, expect_exit=0):
    checked(list(launch.keys()) == ["startedAtMs", "outerWallMs", "exitCode", "cpuMs", "samples"],
            f"launch.json keys changed: {list(launch.keys())}")
    checked(launch["exitCode"] == expect_exit, f"exitCode={launch['exitCode']} expected {expect_exit}")
    checked(isinstance(launch["outerWallMs"], (int, float)) and launch["outerWallMs"] >= 0,
            "outerWallMs invalid")
    checked(isinstance(launch["startedAtMs"], int), "startedAtMs invalid")
    checked(launch["samples"] == [] or launch["cpuMs"] is not None, "cpuMs must be null iff no rows")
    if launch["samples"]:
        checked(isinstance(launch["cpuMs"], (int, float)) and launch["cpuMs"] >= 0,
                "cpuMs not non-negative")
    for row in launch["samples"]:
        checked(isinstance(row, list) and len(row) == 6, f"sample row arity {len(row) if isinstance(row, list) else type(row)}")
        checked(isinstance(row[0], (int, float)) and row[0] >= 0, "sample ms invalid")
        checked(isinstance(row[1], (int, float)) and isinstance(row[2], (int, float)), "busy/own invalid")
        checked(isinstance(row[3], int) and row[3] >= 0, "peak working set invalid")
        checked(row[4] is None or isinstance(row[4], int), "mhz invalid")
        checked(isinstance(row[5], int), "ac invalid")
    return True


def t_observe_default(ctx):
    out = ctx.work / "out-default"
    rc, log = ctx.run_observe("observe-default", out, "measure", "A")
    checked(rc == 0, f"observe rc={rc} {ctx.log_tail(log)}")
    fake = read_json(out / "data" / "report.json")
    checked(Path(fake["cwd"]).resolve() == out.resolve(), "child cwd mismatch")
    checked(fake["argc"] == 6, f"fake argc={fake['argc']} (script + 5 args expected)")
    checked(fake["env"]["CLEARROLL_ORT_EP"] == "cpu", "ORT_EP not cpu")
    checked(fake["env"]["CLEARROLL_ORT_THREADS"] is None, "arm A should not set threads")
    for key in ("CLEARROLL_TEST_DATA_DIR", "APPDATA", "LOCALAPPDATA",
                "WEBVIEW2_USER_DATA_FOLDER", "TEMP", "TMP"):
        checked(fake["dirs"][key] is True, f"{key} dir not isolated/created")
        checked(Path(fake["env"][key]).resolve().is_relative_to(out.resolve()),
                f"{key} points outside output dir")
    for key in ("CLEARROLL_RETOUCH_CACHE_DIR", "CLEARROLL_ORT_DIR", "SPEKTRALAB_ORT_DIR",
                "CLEARROLL_SEGMENTATION_MODEL", "SPEKTRALAB_SEGMENTATION_MODEL",
                "CLEARROLL_ORT_EP", "SPEKTRALAB_ORT_EP"):
        if key != "CLEARROLL_ORT_EP":
            checked(fake["env"][key] is None, f"{key} not scrubbed")
    checked(fake["env"]["SPEKTRALAB_ORT_EP"] is None, "SPEKTRALAB_ORT_EP not scrubbed")
    launch = read_json(out / "launch.json")
    assert_launch_schema(launch)
    checked(launch["samples"] and len(launch["samples"]) >= 2, "too few samples")
    checked(launch["outerWallMs"] >= 1000, f"fixture sleep not reflected: {launch['outerWallMs']}")
    env = read_json(out / "env.json")
    checked(env["schema"] == "clearroll-isnet-decay-env/1", "env schema")
    checked(env["status"] == "ok" and env["error"] is None, "env status not ok")
    checked(env["result"]["launchJsonWritten"] is True, "launchJsonWritten false")
    for section in ("machine", "launcher", "processChain", "jobs", "interventions",
                    "child", "power", "effectiveFrequency", "backgroundLoad",
                    "systemMemory", "result"):
        checked(section in env, f"env.json missing {section}")
    life = env["lifecycle"]
    for marker in ("inherited_job_queried_before_inner_job",
                   "inner_job_created_and_launcher_assigned", "environment_isolated",
                   "child_spawned", "child_membership_checked", "process_chain_collected",
                   "execution_speed_disable_not_requested", "samples_collected",
                   "launch_json_written", "telemetry_finalized"):
        checked(marker in life, f"lifecycle missing {marker}")
    checked(life.index("inherited_job_queried_before_inner_job")
            < life.index("inner_job_created_and_launcher_assigned")
            < life.index("child_spawned"), "lifecycle order wrong")
    inherited = env["jobs"]["inherited"]
    checked(inherited.get("queriedBeforeInnerJob") is True, "inherited query not marked pre-inner")
    checked(inherited.get("available") is True and inherited.get("applicable") is True,
            f"inherited job unavailable: {inherited.get('error')}")
    limits = inherited["limits"]
    checked(limits["killOnJobClose"] is True, "inherited killOnJOBClose not seen")
    checked(limits["activeProcessLimit"] == 16, f"inherited marker limit={limits['activeProcessLimit']}")
    checked(limits["limitFlags"] & 0x0008, "inherited ACTIVE_PROCESS flag missing")
    checked(limits["limitFlagNames"] == ["ACTIVE_PROCESS", "KILL_ON_JOB_CLOSE"],
            f"inherited names wrong: {limits['limitFlagNames']}")
    checked(limits["unknownLimitFlagsHex"] == "0x0", "inherited unknown limit bits wrong")
    checked("not encoded here" in limits["note"], "LimitFlags CPU-cap disclaimer missing")
    inherited_rate = inherited["cpuRateControl"]
    checked(inherited_rate["available"] is True and inherited_rate["enabled"] is False
            and inherited_rate["mode"] == "disabled",
            f"inherited cpuRateControl wrong: {inherited_rate}")
    checked("JobObjectCpuRateControlInformation=15" in inherited_rate["queriedWith"],
            "cpuRateControl query class missing")
    checked(env["jobs"]["visibilityNote"].find("outer nested") >= 0,
            "outer nested visibility note missing")
    checked("outer nested" in inherited.get("scopeNote", ""),
            "inherited scope note missing outer visibility caveat")
    inner = env["jobs"]["inner"]
    checked(inner["start"]["limits"]["limitFlagsHex"] == "0x2000", "inner limit flags not 0x2000")
    checked(inner["start"]["limits"]["killOnJobClose"] is True, "inner kill-on-close missing")
    checked(inner["start"]["limits"]["unknownLimitFlags"] == 0, "inner unknown limit bits")
    for side in ("start", "end"):
        rate = inner[side]["cpuRateControl"]
        checked(rate["available"] is True and rate["enabled"] is False
                and rate["mode"] == "disabled" and rate["controlFlags"] == 0,
                f"inner {side} cpuRateControl should be disabled: {rate}")
    checked(inner["end"]["available"] is True, "inner end query unavailable")
    checked(inner["end"]["accounting"]["totalProcesses"] >= 1, "inner accounting missing")
    membership = env["jobs"]["childMembership"]
    checked(membership.get("available") is True and membership.get("inInnerJob") is True,
            "child not verified in inner Job")
    chain = env["processChain"]
    checked(chain["available"] is True and chain["entryCount"] >= 2, "process chain too short")
    entries = chain["entries"]
    checked(entries[0]["token"] == "p0" and entries[0]["relation"] == "child"
            and entries[0]["parentToken"] == "p1", "child chain entry wrong")
    checked(entries[1]["token"] == "p1" and entries[1]["relation"] == "launcher",
            "launcher chain entry wrong")
    for entry in entries:
        checked(re.fullmatch(r"p\d+", entry["token"]) is not None, "bad token")
        checked(entry["parentToken"] is None or re.fullmatch(r"p\d+", entry["parentToken"]),
                "bad parent token")
        for forbidden in ("pid", "ppid", "exe", "exeName", "path", "cmdline", "commandLine"):
            checked(forbidden not in entry, f"raw process field {forbidden} leaked")
        if entry.get("category") is not None:
            checked(entry["category"] in ("python", "node", "dsh", "orca", "antigravity",
                                          "shell", "terminal", "explorer", "editor",
                                          "browser", "webview", "system", "other"),
                    f"category not allowlisted: {entry['category']}")
    child = env["child"]
    checked(child["start"].get("available") is True, "child start snapshot unavailable")
    checked(child["start"].get("powerThrottling", {}).get("available") is True,
            "child QoS not read")
    checked(child["start"]["powerThrottling"]["executionSpeed"] == "systemManaged",
            "child default QoS not systemManaged")
    priority_detail = validate_priority_consistency(
        child["start"].get("priorityClass"), fake.get("priorityStart"), "observe-default priority")
    checked(child["start"].get("affinity", {}).get("processorCount", 0) > 0, "affinity missing")
    checked(child["start"].get("memory", {}).get("peakWorkingSetBytes", 0) > 0, "memory missing")
    checked(child["end"].get("available") is True, "child end snapshot unavailable")
    cycles = child["cycles"]
    cycle_detail = validate_child_cycles(cycles, child["start"], child["end"], "observe-default")
    if cycles["available"]:
        series = child["cycleSamples"]
        if series["errors"]:
            checked(series["rowCount"] <= len(launch["samples"]),
                    "cycle rows exceed launch samples")
        else:
            checked(series["rowCount"] == len(launch["samples"]),
                    f"cycle rows {series['rowCount']} != samples {len(launch['samples'])}")
        for row in series["rows"]:
            validate_cycle_sample_row(row, "observe-default cycle row")
    else:
        checked(bool(cycles.get("error")), "cycle unavailable without error mark")
    effective = env["effectiveFrequency"]
    checked(effective["kind"] == "systemPdhProcessorPerformance"
            and effective["source"].find("PdhAddEnglishCounterW") >= 0,
            "effectiveFrequency PDH source missing")
    checked(effective["counterNames"]["performance"]
            == r"\Processor Information(_Total)\% Processor Performance",
            "PDH English counter name wrong")
    checked(effective["samples"]["columns"][1] == "percentPerformance"
            and effective["samples"]["rowCount"] <= len(launch["samples"]),
            "PDH sample series structure wrong")
    for row in effective["samples"]["rows"]:
        checked(len(row) == 6, "PDH sample row arity")
    if effective["available"]:
        checked(effective["summary"]["percentPerformance"]["count"] >= 1,
                "PDH summary has no valid samples")
        median_percent = effective["summary"]["percentPerformance"]["median"]
        checked(isinstance(median_percent, (int, float)) and not isinstance(median_percent, bool)
                and math.isfinite(median_percent) and median_percent >= 0,
                f"PDH percent performance invalid: {median_percent!r}")
        checked(effective["error"] is None, "PDH available with error")
    else:
        checked(bool(effective.get("error")), "PDH unavailable without error mark")
    intervention = env["interventions"]["executionSpeedThrottleDisable"]
    checked(intervention["requested"] is False, "default switch requested")
    checked(intervention["applied"] is False, "default switch applied")
    checked(intervention["refused"] is False, "default switch refused")
    checked(intervention["reason"] == "not_requested", "default reason not not_requested")
    checked(intervention["applyCall"] is None and intervention["restore"] is None,
            "default switch touched write/restore")
    checked(fake["qosEnd"]["ok"] is True and fake["qosEnd"]["controlMask"] == 0
            and fake["qosEnd"]["stateMask"] == 0, f"fake QoS modified by default: {fake['qosEnd']}")
    power = env["power"]
    power_start = power["start"]
    if power_start.get("available") is True:
        checked(power_start.get("acLineStatusRaw") in (0, 1, 255), "AC raw invalid")
    else:
        checked(power_start.get("available") is False and bool(power_start.get("error")),
                f"power start must be valid or marked unavailable with error: {power_start}")
    checked(power["temperature"]["available"] is False and power["temperature"]["reason"],
            "temperature must be marked unavailable with reason")
    checked(power["packagePower"]["available"] is False and power["packagePower"]["reason"],
            "package power must be marked unavailable with reason")
    freq_start = power["frequencyLimitProxy"]["start"]
    if freq_start.get("available") is True:
        checked(isinstance(freq_start.get("avgCurrentMhz"), (int, float)),
                "frequency proxy available without MHz values")
    else:
        checked(freq_start.get("available") is False and bool(freq_start.get("error")),
                f"frequency proxy must be valid or marked unavailable with error: {freq_start}")
    checked(env["systemMemory"]["start"].get("available") is True, "system memory unavailable")
    bg = env["backgroundLoad"]
    checked(bg["sampleCount"] == len(launch["samples"]) and bg["columns"][0] == "ms",
            "backgroundLoad sample mismatch")
    checked(bg["processCountStart"] is not None, "process count start missing")
    checked(bg["competingLoadRule"]["windowSamples"] == 10
            and bg["competingLoadRule"]["thresholdPp"] == 40.0, "load rule mismatch")
    env_text = (out / "env.json").read_text(encoding="utf-8")
    checked(str(ctx.work) not in env_text, "work path leaked")
    checked(str(out) not in env_text, "output path leaked")
    checked("fake_probe" not in env_text.lower(), "fake probe name leaked")
    checked(".exe" not in env_text.lower(), "executable name leaked")
    checked("\\Users\\" not in env_text, "user path leaked")
    user = os.environ.get("USERNAME")
    if user:
        checked(user not in env_text, "username leaked")
    pdh_text = (f"pdh={effective['summary']['percentPerformance']['median']}%"
                if effective["available"] else "pdh=marked-unknown")
    return (f"samples={len(launch['samples'])} chain={chain['entryCount']} "
            f"cycles={'on ' + cycle_detail if cycles['available'] else 'marked-unknown'} {pdh_text} "
            f"priority={priority_detail} cpuRate=class15-disabled inheritedFlags={limits['limitFlagsHex']}")


def t_arms_and_fast(ctx):
    out24 = ctx.work / "out-a24-fast"
    rc, log = ctx.run_observe("observe-a24-fast", out24, "fast", "A24")
    checked(rc == 0, f"arm A24 fast rc={rc} {ctx.log_tail(log)}")
    fake = read_json(out24 / "data" / "report.json")
    checked(fake["env"]["CLEARROLL_ORT_THREADS"] == "24", "arm A24 thread mapping")
    launch = read_json(out24 / "launch.json")
    assert_launch_schema(launch)
    checked((launch["samples"] == []) == (launch["cpuMs"] is None),
            "fast-child edge must keep null cpuMs iff no rows")
    env = read_json(out24 / "env.json")
    checked(env["status"] == "ok" and env["result"]["launchJsonWritten"] is True,
            "fast edge env status")
    validate_child_cycles(env["child"]["cycles"], env["child"]["start"], env["child"]["end"],
                          "observe-a24-fast")
    outa = ctx.work / "out-a-inherit"
    env_in = ctx.clean_env(CLEARROLL_ORT_THREADS="99", CLEARROLL_ORT_OPT_LEVEL="basic",
                           CLEARROLL_RETOUCH_CACHE_DIR="C:\\decay-secret-marker",
                           APPDATA="X:\\outer-appdata", TEMP="X:\\outer-temp")
    rc, log = ctx.run_observe("observe-a-inherit", outa, "fast", "A", env=env_in)
    checked(rc == 0, f"arm A inherit rc={rc} {ctx.log_tail(log)}")
    fake = read_json(outa / "data" / "report.json")
    checked(fake["env"]["CLEARROLL_ORT_THREADS"] == "99",
            "arm A must preserve inherited thread knob like launch.py")
    checked(fake["env"]["CLEARROLL_ORT_OPT_LEVEL"] == "basic", "basic opt level not preserved")
    checked(fake["env"]["CLEARROLL_RETOUCH_CACHE_DIR"] is None, "cache dir not scrubbed")
    checked(Path(fake["env"]["APPDATA"]).resolve().is_relative_to(outa.resolve()),
            "APPDATA not overridden")
    checked(Path(fake["env"]["TEMP"]).resolve().is_relative_to(outa.resolve()),
            "TEMP not overridden")
    env = read_json(outa / "env.json")
    env_text = (outa / "env.json").read_text(encoding="utf-8")
    checked("decay-secret-marker" not in env_text, "scrubbed env value leaked into env.json")
    checked(env["launcher"]["env"]["childAppliedOrtKnobs"]["CLEARROLL_ORT_THREADS"] == "99",
            "env.json applied knobs wrong")
    checked(env["launcher"]["env"]["inheritedOrtKnobs"]["CLEARROLL_ORT_THREADS"] == "99",
            "env.json inherited knobs wrong")
    validate_child_cycles(env["child"]["cycles"], env["child"]["start"], env["child"]["end"],
                          "observe-a-inherit")
    out_badargs = ctx.work / "out-badargs"
    rc, log = ctx.run_logged(
        "observe-badargs",
        [ctx.py, "-B", str(OBSERVE), "only", "seven", "args", "here", "x", "y", "z"],
        env=ctx.clean_env())
    checked(rc != 0, "argparse should reject 7 args")
    checked(not out_badargs.exists(), "bad args should not create output")
    return "A24=24, inherited A=99 preserved, fast edge invariant, 7-arg rejection"


def t_invalid_basic_and_failure(ctx):
    out = ctx.work / "out-basic"
    env = ctx.clean_env(CLEARROLL_ORT_OPT_LEVEL="extended")
    rc, log = ctx.run_observe("observe-bad-basic", out, "measure", "A", env=env)
    checked(rc != 0, "invalid BASIC should fail")
    checked(not (out / "launch.json").exists(), "launch.json must not exist on BASIC failure")
    checked(not (out / "native.log").exists(), "native.log must not exist on BASIC failure")
    checked(not (out / "data" / "report.json").exists(), "probe must not run on BASIC failure")
    env_doc = read_json(out / "env.json")
    checked(env_doc["status"] == "error", "env status should be error")
    checked("requires production BASIC" in (env_doc["error"] or ""), "BASIC error text missing")
    checked(env_doc["result"]["launchJsonWritten"] is False, "launchJsonWritten should be false")
    checked(env_doc["effectiveFrequency"]["available"] is False
            and bool(env_doc["effectiveFrequency"].get("error")),
            "uninitialized PDH block must be marked unavailable with reason")
    validate_child_cycles(env_doc["child"]["cycles"], env_doc["child"]["start"],
                          env_doc["child"]["end"], "observe-basic-failure")
    out2 = ctx.work / "out-probe-fail"
    rc, log = ctx.run_observe("observe-probe-fail", out2, "fail", "A")
    checked(rc != 0, "probe exit 7 should fail launcher")
    launch = read_json(out2 / "launch.json")
    assert_launch_schema(launch, expect_exit=7)
    env_doc = read_json(out2 / "env.json")
    checked(env_doc["status"] == "error" and "probe exit 7" in (env_doc["error"] or ""),
            "probe exit error not recorded")
    checked(env_doc["result"]["launchJsonWritten"] is True, "launch.json should be written")
    validate_child_cycles(env_doc["child"]["cycles"], env_doc["child"]["start"],
                          env_doc["child"]["end"], "observe-probe-fail")
    return "BASIC reject before spawn; probe exit 7 recorded in launch/env"


def t_budget_kill(ctx):
    out = ctx.work / "out-budget"
    outcome_path = ctx.work / "budget-outcome.json"
    rc, log = ctx.run_logged(
        "budget-helper",
        [ctx.py, "-B", str(ctx.budget_helper), str(OBSERVE), str(out),
         ctx.py, str(ctx.fake), str(outcome_path)],
        env=ctx.clean_env(), timeout=30)
    checked(rc == 0, f"budget helper rc={rc} {ctx.log_tail(log)}")
    outcome = read_json(outcome_path)
    checked(outcome.get("raised") is True, "budget exceed did not raise")
    checked(outcome.get("message") == "process budget exceeded", f"message={outcome.get('message')}")
    checked(outcome.get("pidAliveAfter") is False, "probe still alive after budget kill")
    launch = read_json(out / "launch.json")
    assert_launch_schema(launch, expect_exit=launch["exitCode"])
    checked(launch["exitCode"] not in (0, None), "killed child exit code invalid")
    checked(not (out / "data" / "report.json").exists(), "hung probe should not have finished")
    checked(launch["samples"] and len(launch["samples"]) >= 2, "budget run should have samples")
    env_doc = read_json(out / "env.json")
    checked(env_doc["status"] == "error" and env_doc["error"] == "process budget exceeded",
            f"env budget error wrong: {env_doc.get('error')}")
    checked(env_doc["result"]["budgetExceeded"] is True, "budgetExceeded flag missing")
    checked(env_doc["result"]["launchJsonWritten"] is True, "launch.json written flag missing")
    checked("child_killed_by_launcher" in env_doc["lifecycle"], "kill lifecycle missing")
    checked(launch["outerWallMs"] >= 1000, f"budget wall {launch['outerWallMs']}")
    validate_child_cycles(env_doc["child"]["cycles"], env_doc["child"]["start"],
                          env_doc["child"]["end"], "observe-budget")
    iv = env_doc["interventions"]["executionSpeedThrottleDisable"]
    checked(iv["requested"] is True and iv["semantics"]["appliesAfterPopen"] is True
            and iv["semantics"]["clearedOnProcessExit"] is True,
            "switch semantics block missing")
    if iv["applied"]:
        restore = iv["restore"]
        checked(restore["childAliveAtRestore"] is True
                and restore["restoreMode"] == "live",
                "budget finally should restore while child is alive")
        checked(restore["stateBeforeRestore"]["available"] is True
                and restore["stateBeforeRestore"]["controlMask"] == 1
                and restore["stateBeforeRestore"]["stateMask"] == 0,
                f"live pre-restore state wrong: {restore['stateBeforeRestore']}")
        checked(restore["call"]["ok"] is True and restore["matchesBefore"] is True
                and restore["stateAfter"]["controlMask"] == 0
                and restore["stateAfter"]["stateMask"] == 0,
                "live restore readback wrong")
        checked(iv["reversible"] is True and iv["childAliveAtApply"] is True,
                "live restore not reversible or applied when child dead")
        live_note = "live restore verified"
    else:
        checked(iv["refused"] is True and bool(iv["reason"]),
                "budget switch neither applied nor refused")
        live_note = f"live switch refused: {iv['reason']}"
    return (f"killed at {round(launch['outerWallMs'])} ms; pid dead; env marked budgetExceeded; "
            f"{live_note}")


def t_launch_parity(ctx):
    observed_out = ctx.work / "out-default"
    launch_out = ctx.work / "out-launch-parity"
    launch_out.mkdir()
    cmd = [ctx.py, "-B", str(LAUNCH), ctx.py, str(ctx.fake), "model.onnx", "inputs",
           str(launch_out), "010101010101", "measure", "A"]
    rc, log = ctx.run_logged("launch-parity", cmd, env=ctx.clean_env())
    checked(rc == 0, f"launch.py rc={rc} {ctx.log_tail(log)}")
    observed = read_json(observed_out / "launch.json")
    launch = read_json(launch_out / "launch.json")
    assert_launch_schema(launch)
    checked(list(observed.keys()) == list(launch.keys()), "launch.json key order differs")
    checked(len(observed["samples"]) >= 2 and len(launch["samples"]) >= 2,
            "parity run needs samples")
    obs_fake = read_json(observed_out / "data" / "report.json")
    launch_fake = read_json(launch_out / "data" / "report.json")
    for key in ("CLEARROLL_ORT_EP", "CLEARROLL_ORT_THREADS", "SPEKTRALAB_ORT_THREADS",
                "CLEARROLL_ORT_OPT_LEVEL", "CLEARROLL_ORT_DIR", "CLEARROLL_RETOUCH_CACHE_DIR",
                "SPEKTRALAB_ORT_DIR", "CLEARROLL_SEGMENTATION_MODEL",
                "SPEKTRALAB_SEGMENTATION_MODEL", "SPEKTRALAB_ORT_EP"):
        checked(obs_fake["env"][key] == launch_fake["env"][key], f"env parity mismatch {key}")
    for key in ("CLEARROLL_TEST_DATA_DIR", "APPDATA", "LOCALAPPDATA",
                "WEBVIEW2_USER_DATA_FOLDER", "TEMP", "TMP"):
        checked(obs_fake["dirs"][key] is True and launch_fake["dirs"][key] is True,
                f"dir parity mismatch {key}")
        checked(Path(obs_fake["env"][key]).name == key and Path(launch_fake["env"][key]).name == key,
                f"dir naming parity mismatch {key}")
    checked(not (launch_out / "env.json").exists(), "launch.py unexpectedly wrote env.json")
    # Fast edge parity.
    obs_fast = read_json(ctx.work / "out-a24-fast" / "launch.json")
    launch_fast_out = ctx.work / "out-launch-fast"
    launch_fast_out.mkdir()
    cmd = [ctx.py, "-B", str(LAUNCH), ctx.py, str(ctx.fake), "model.onnx", "inputs",
           str(launch_fast_out), "010101010101", "fast", "A"]
    rc, log = ctx.run_logged("launch-fast-parity", cmd, env=ctx.clean_env())
    checked(rc == 0, f"launch.py fast rc={rc} {ctx.log_tail(log)}")
    launch_fast = read_json(launch_fast_out / "launch.json")
    assert_launch_schema(launch_fast)
    checked(list(obs_fast.keys()) == list(launch_fast.keys()), "fast key parity mismatch")
    checked((obs_fast["samples"] == []) == (obs_fast["cpuMs"] is None),
            "observed fast edge null cpuMs iff no rows")
    checked(launch_fast["samples"] == [] or launch_fast["cpuMs"] is not None,
            "launch.py fast edge invariant")
    return "launch.json keys/types/rows match launch.py for measured and fast children"


def t_switch_and_refusals(ctx):
    out = ctx.work / "out-switch"
    rc, log = ctx.run_observe("observe-switch", out, "measure", "B",
                              extra=("--disable-execution-speed",))
    checked(rc == 0, f"switch run rc={rc} {ctx.log_tail(log)}")
    fake = read_json(out / "data" / "report.json")
    checked(fake["env"]["CLEARROLL_ORT_THREADS"] == "12", "arm B thread mapping")
    env = read_json(out / "env.json")
    iv = env["interventions"]["executionSpeedThrottleDisable"]
    checked(env["status"] == "ok", "switch run env status not ok")
    validate_child_cycles(env["child"]["cycles"], env["child"]["start"], env["child"]["end"],
                          "observe-switch")
    checked(iv["requested"] is True, "switch not marked requested")
    checked(iv["before"].get("available") is True, "switch pre-state unavailable")
    if iv["applied"]:
        checked(iv["refused"] is False, "applied and refused both set")
        checked(iv["applyCall"]["ok"] is True, "applyCall not ok")
        checked(iv["afterApply"]["available"] is True, "afterApply unavailable")
        checked(iv["afterApply"]["executionSpeed"] == "disabled", "afterApply not disabled")
        checked(iv["verified"] is True, "switch not verified by readback")
        checked(isinstance(iv["savedState"], dict)
                and "controlMask" in iv["savedState"] and "stateMask" in iv["savedState"],
                "savedState missing")
        restore = iv["restore"]
        checked(restore and restore["attempted"] is True, "restore not attempted")
        checked(restore["childAliveAtRestore"] is False
                and restore["restoreMode"] == "post_exit",
                "natural exit restore should be marked post_exit")
        checked(restore["stateBeforeRestore"]["available"] is True
                and restore["stateBeforeRestore"]["controlMask"] == 0
                and restore["stateBeforeRestore"]["stateMask"] == 0
                and restore["exitClearedStateObserved"] is True,
                f"exit-clear state not observed: {restore.get('stateBeforeRestore')}")
        checked(restore["call"]["ok"] is True, "restore call failed")
        checked(restore["matchesBefore"] is True, "restore did not match pre-state")
        checked(iv["reversible"] is True, "reversible not true")
        checked(iv["semantics"]["appliesAfterPopen"] is True
                and iv["semantics"]["preSpawnNotAffected"] is True
                and iv["semantics"]["clearedOnProcessExit"] is True
                and iv["childAliveAtApply"] is True,
                "switch timing semantics missing")
        checked("execution_speed_disable_applied" in env["lifecycle"]
                and "execution_speed_restore_attempted" in env["lifecycle"],
                "switch lifecycle missing")
        checked(fake["qosEnd"]["ok"] is True and fake["qosEnd"]["controlMask"] == 1
                and fake["qosEnd"]["stateMask"] == 0,
                f"child did not observe disabled ExecutionSpeed: {fake['qosEnd']}")
        detail = "applied, child readback disabled, restored"
    else:
        checked(iv["refused"] is True and bool(iv["reason"]),
                "switch neither applied nor refused with reason")
        checked(fake["qosEnd"]["ok"] is True and fake["qosEnd"]["controlMask"] == 0
                and fake["qosEnd"]["stateMask"] == 0,
                "refused switch changed child state")
        detail = f"OS refused and recorded: {iv['reason']}"
    obs = ctx.observe
    original_write = obs.write_power_throttling
    original_read = obs.process_power_throttling
    try:
        def forbidden_write(*args, **kwargs):
            raise AssertionError("write must not be called")
        obs.write_power_throttling = forbidden_write
        rec = obs.base_intervention_record(False)
        obs.apply_intervention(rec, obs._pseudo_current(), True, time.perf_counter())
        checked(rec["requested"] is False and rec["applied"] is False and rec["refused"] is False
                and rec["reason"] == "not_requested", "default no-touch logic failed")
        rec = obs.base_intervention_record(True)
        obs.apply_intervention(rec, obs._pseudo_current(), False, time.perf_counter())
        checked(rec["refused"] is True and rec["applied"] is False
                and "membership" in rec["reason"], "membership refusal not recorded")
        def broken_read(handle):
            raise RuntimeError("simulated pre-state read failure")
        obs.process_power_throttling = broken_read
        rec = obs.base_intervention_record(True)
        obs.apply_intervention(rec, obs._pseudo_current(), True, time.perf_counter())
        checked(rec["refused"] is True and rec["applied"] is False
                and "pre_state_unavailable" in rec["reason"], "pre-state refusal not recorded")
        obs.process_power_throttling = original_read
        obs.write_power_throttling = lambda *a, **k: {
            "ok": False, "error": "WinError 5: simulated refusal"}
        rec = obs.base_intervention_record(True)
        obs.apply_intervention(rec, obs._pseudo_current(), True, time.perf_counter())
        checked(rec["refused"] is True and rec["applied"] is False
                and "OS rejected" in rec["reason"] and rec["applyCall"]["ok"] is False,
                "write refusal not recorded")
    finally:
        obs.write_power_throttling = original_write
        obs.process_power_throttling = original_read
    bad = obs.write_power_throttling(c.c_void_p(0), 1, 1, 0)
    checked(bad["ok"] is False and bool(bad.get("error")), "invalid-handle write failure not recorded")
    plan = obs.plan_execution_speed_disable(True, {"available": False, "error": "x"})
    checked(plan["apply"] is False and "pre_state_unavailable" in plan["reason"],
            "plan refusal wrong")
    return detail + "; refusal paths (default/membership/pre-state/OS/invalid handle) recorded"


def t_cpu_control(ctx):
    out = ctx.work / "cpu-normal"
    rc, log = ctx.run_logged(
        "cpu-control-normal",
        [ctx.py, "-B", str(CPU_CONTROL), "--out", str(out), "--seconds", "1.15", "--workers", "1"],
        env=ctx.clean_env(), timeout=30)
    checked(rc == 0, f"cpu_control rc={rc} {ctx.log_tail(log)}")
    report = read_json(out / "cpu_control.json")
    checked(report["schema"] == "clearroll-isnet-decay-cpu-control/1", "schema wrong")
    checked(report["status"] == "ok" and report["error"] is None, "status not ok")
    checked(report["params"] == {"seconds": 1.15, "workers": 1, "sampleIntervalMs": 500.0,
                                 "batchIterations": 2048, "bucketIntervalMs": 1000},
            f"params {report['params']}")
    life = report["lifecycle"]
    checked(life[0] == "inherited_job_queried_before_inner_job"
            and life[1] == "inner_job_created_and_launcher_assigned"
            and "workers_spawned" in life and "samples_collected" in life, "cpu lifecycle wrong")
    inherited = report["jobs"]["inherited"]
    checked(inherited.get("available") is True and inherited.get("queriedBeforeInnerJob") is True,
            "cpu inherited job unavailable")
    checked(inherited["limits"]["activeProcessLimit"] == 16,
            f"cpu inherited marker {inherited['limits'].get('activeProcessLimit')}")
    checked(inherited["cpuRateControl"]["available"] is True
            and inherited["cpuRateControl"]["mode"] == "disabled",
            "cpu inherited cpuRateControl wrong")
    checked(inherited["limits"]["unknownLimitFlags"] == 0
            and "not encoded here" in inherited["limits"]["note"],
            "cpu inherited limits note/unknown fields wrong")
    inner = report["jobs"]["inner"]
    checked(inner["start"]["limits"]["limitFlagsHex"] == "0x2000"
            and inner["start"]["limits"]["killOnJobClose"] is True, "cpu inner job flags wrong")
    for side in ("start", "end"):
        rate = inner[side]["cpuRateControl"]
        checked(rate["available"] is True and rate["enabled"] is False
                and rate["mode"] == "disabled",
                f"cpu inner {side} cpuRateControl wrong: {rate}")
    checked(inner["end"]["available"] is True, "cpu inner end unavailable")
    checked("outer nested" in report["jobs"]["visibilityNote"], "cpu jobs visibility note missing")
    checked(len(report["workers"]) == 1, "worker count")
    worker = report["workers"][0]
    checked(worker["exitCode"] == 0 and worker["innerJobMember"] is True
            and worker["killedByLauncher"] is False and worker["resultError"] is None,
            "worker record wrong")
    wr = worker["result"]
    checked(wr["status"] == "ok", "worker result not ok")
    checked(wr["containedInOwnKillOnCloseJob"] is True and wr["inAnyJob"] is True,
            "worker own Job containment missing")
    checked(wr["iterations"] > 0, "worker completed no iterations")
    checked(wr["elapsedMs"] >= 1000, f"worker elapsed {wr['elapsedMs']}")
    checked(wr["maxLoopCheckGapMs"] >= 0, "max gap missing")
    # F1-3: bounded ~1 s buckets with actual cumulative elapsed/CPU/iterations.
    buckets = validate_worker_buckets(wr, "cpu-control worker 0")
    checked(any(not row[9] for row in buckets),
            "1.15 s run should include a full ~1 s bucket")
    agg = report["aggregate"]
    checked(agg["completedWorkers"] == 1 and agg["totalIterations"] == wr["iterations"]
            and abs(agg["totalProcessCpuMs"] - wr["processCpuMs"]) < 1e-6, "aggregate mismatch")
    proxy_detail = validate_cpu_control_cycle_proxy(report, "cpu-control")
    effective = report["effectiveFrequency"]
    checked(effective["kind"] == "systemPdhProcessorPerformance"
            and effective["counterNames"]["performance"]
            == r"\Processor Information(_Total)\% Processor Performance",
            "cpu effectiveFrequency PDH block wrong")
    if effective["available"]:
        median_percent = effective["summary"]["percentPerformance"]["median"]
        checked(effective["summary"]["percentPerformance"]["count"] >= 1
                and isinstance(median_percent, (int, float))
                and not isinstance(median_percent, bool)
                and math.isfinite(median_percent) and median_percent >= 0,
                f"cpu PDH summary invalid: {median_percent!r}")
        pdh_note = f"pdh={median_percent}%"
    else:
        checked(bool(effective.get("error")), "cpu PDH unavailable without error")
        pdh_note = "pdh=marked-unknown"
    bg = report["backgroundLoad"]
    checked(bg["sampleCount"] >= 1 and bg["columns"][0] == "ms", "cpu samples missing")
    for row in bg["samples"]:
        checked(len(row) == 6, "cpu sample arity")
    checked(report["result"]["allWorkersExitedCleanly"] is True, "clean exit flag")
    checked(report["result"]["killedByLauncher"] == [], "unexpected kill")
    checked(report["power"]["temperature"]["available"] is False
            and bool(report["power"]["temperature"]["reason"]), "cpu control temp marking")
    for name in ("cpu_control.json", "worker-0.json", "worker-0.log"):
        checked((out / name).exists(), f"missing {name}")
    # Short multi-worker run, capped by runner logical CPU count.
    short_workers = min(2, max(1, os.cpu_count() or 1))
    out2 = ctx.work / "cpu-two"
    rc, log = ctx.run_logged(
        "cpu-control-two",
        [ctx.py, "-B", str(CPU_CONTROL), "--out", str(out2), "--seconds", "0.1",
         "--workers", str(short_workers)],
        env=ctx.clean_env(), timeout=30)
    checked(rc == 0, f"cpu {short_workers} workers rc={rc} {ctx.log_tail(log)}")
    report2 = read_json(out2 / "cpu_control.json")
    checked(report2["status"] == "ok"
            and report2["aggregate"]["completedWorkers"] == short_workers,
            f"{short_workers}-worker completion")
    checked(all(w["innerJobMember"] is True and w["exitCode"] == 0 for w in report2["workers"]),
            "2-worker Job membership")
    checked("cycleProxy" in report2 and "effectiveFrequency" in report2,
            "2-worker report diagnostic blocks missing")
    validate_cpu_control_cycle_proxy(report2, "cpu-control-two")
    for w in report2["workers"]:
        validate_worker_buckets(w["result"], f"cpu-control-two worker {w['index']}")
    total_iter = sum(w["result"]["iterations"] for w in report2["workers"])
    checked(report2["aggregate"]["totalIterations"] == total_iter,
            f"{short_workers}-worker aggregate")
    # Parent argument validation and fresh-directory refusal.
    bad_out = ctx.work / "cpu-bad-seconds"
    rc, log = ctx.run_logged(
        "cpu-bad-seconds",
        [ctx.py, "-B", str(CPU_CONTROL), "--out", str(bad_out), "--seconds", "0", "--workers", "1"],
        env=ctx.clean_env())
    checked(rc != 0 and not bad_out.exists(), "seconds validation failed")
    bad_workers = ctx.work / "cpu-bad-workers"
    rc, log = ctx.run_logged(
        "cpu-bad-workers",
        [ctx.py, "-B", str(CPU_CONTROL), "--out", str(bad_workers), "--seconds", "0.1",
         "--workers", "99999"], env=ctx.clean_env())
    checked(rc != 0 and not bad_workers.exists(), "workers validation failed")
    missing_parent_out = ctx.work / "no-such-parent" / "cpu-out"
    rc, log = ctx.run_logged(
        "cpu-missing-parent",
        [ctx.py, "-B", str(CPU_CONTROL), "--out", str(missing_parent_out),
         "--seconds", "0.1", "--workers", "1"], env=ctx.clean_env())
    checked(rc != 0 and not missing_parent_out.exists(), "missing output parent must be rejected")
    rc, log = ctx.run_logged(
        "cpu-existing-out",
        [ctx.py, "-B", str(CPU_CONTROL), "--out", str(out), "--seconds", "0.1", "--workers", "1"],
        env=ctx.clean_env())
    checked(rc != 0, "existing output dir must be refused")
    checked((out / "cpu_control.json").exists(), "existing report touched")
    # F1-2: direct --worker entry validation before any Job/CPU work and exclusive target.
    sentinel = ctx.work / "worker-sentinel.json"
    sentinel.write_text("SENTINEL-DO-NOT-OVERWRITE\n", encoding="utf-8")
    sentinel_before = sentinel.read_bytes()
    worker_cases = [
        ("worker-existing", ["--worker", "--index", "0", "--seconds", "0.1",
                             "--result", str(sentinel)]),
        ("worker-seconds-high", ["--worker", "--index", "0", "--seconds", "241",
                                 "--result", str(ctx.work / "worker-high.json")]),
        ("worker-seconds-nan", ["--worker", "--index", "0", "--seconds", "nan",
                                "--result", str(ctx.work / "worker-nan.json")]),
        ("worker-index-neg", ["--worker", "--index", "-1", "--seconds", "0.1",
                              "--result", str(ctx.work / "worker-neg.json")]),
        ("worker-index-high", ["--worker", "--index", "99999", "--seconds", "0.1",
                               "--result", str(ctx.work / "worker-idx.json")]),
        ("worker-result-dir", ["--worker", "--index", "0", "--seconds", "0.1",
                               "--result", str(ctx.work / "worker-target-dir")]),
        ("worker-missing-parent", ["--worker", "--index", "0", "--seconds", "0.1",
                                   "--result", str(ctx.work / "worker-missing" / "r.json")]),
    ]
    target_dir = ctx.work / "worker-target-dir"
    target_dir.mkdir()
    for name, extra_args in worker_cases:
        rc, log = ctx.run_logged(name, [ctx.py, "-B", str(CPU_CONTROL), *extra_args],
                                 env=ctx.clean_env(), timeout=10)
        checked(rc != 0, f"{name} should be rejected")
        if name != "worker-existing" and name != "worker-result-dir":
            target = Path(extra_args[-1])
            checked(not target.exists(), f"{name} created a result target")
    checked(sentinel.read_bytes() == sentinel_before, "existing sentinel was modified")
    checked(target_dir.is_dir() and not any(target_dir.iterdir()),
            "directory target was modified")
    checked(not (ctx.work / "worker-missing").exists(), "missing parent was created")
    return (f"1x1.15s ok buckets={len(buckets)} {proxy_detail} {pdh_note}; "
            f"{short_workers}x0.1s ok; "
            f"{len(worker_cases)} direct-worker negatives rejected before work")


def t_cpu_rate_synthetic(ctx):
    obs = ctx.observe
    cc = ctx.cpu_control
    raw_job = obs.CreateJobObjectW(None, None)
    checked(bool(raw_job), "CreateJobObjectW failed for synthetic Job")
    job = c.c_void_p(raw_job)

    def set_rate(flags, value):
        info = obs.JOBOBJECT_CPU_RATE_CONTROL_INFORMATION()
        info.ControlFlags = flags
        info.u.CpuRate = value
        c.set_last_error(0)
        ok = obs.SetInformationJobObject(job, 15, c.byref(info), c.sizeof(info))
        return bool(ok), c.get_last_error()

    try:
        fresh = obs.query_cpu_rate_control(job)
        checked(fresh["available"] is True and fresh["enabled"] is False
                and fresh["mode"] == "disabled" and fresh["controlFlags"] == 0,
                f"fresh synthetic Job rate wrong: {fresh}")
        checked(cc.query_cpu_rate_control(job)["mode"] == "disabled",
                "cpu_control fresh synthetic rate wrong")
        ok, err = set_rate(0x5, 5000)  # ENABLE | HARD_CAP, 50.00%
        checked(ok, f"set rate hardcap failed: {err}")
        rate = obs.query_cpu_rate_control(job)
        checked(rate["available"] is True and rate["enabled"] is True
                and rate["hardCap"] is True and rate["weightBased"] is False
                and rate["mode"] == "rate" and rate["controlFlags"] == 0x5
                and rate["controlFlagNames"] == ["ENABLE", "HARD_CAP"]
                and rate["cpuRateRaw"] == 5000 and rate["cpuRatePercent"] == 50.0
                and rate["rawUnionValue"] == 5000, f"rate hardcap query wrong: {rate}")
        rate_cc = cc.query_cpu_rate_control(job)
        checked(rate_cc["mode"] == "rate" and rate_cc["cpuRatePercent"] == 50.0
                and rate_cc["hardCap"] is True, f"cpu_control rate hardcap wrong: {rate_cc}")
        jh = obs.query_job_handle(job, "synthetic", time.perf_counter())
        checked(jh["available"] is True and jh["limits"]["limitFlags"] == 0
                and jh["limits"]["limitFlagNames"] == [],
                f"synthetic LimitFlags changed unexpectedly: {jh['limits']}")
        for forbidden in ("cpuRatePercent", "cpuRateRaw", "weight", "minRatePercent",
                          "maxRatePercent", "hardCap"):
            checked(forbidden not in jh["limits"],
                    f"CPU cap {forbidden} inferred into LimitFlags block")
        checked(jh["cpuRateControl"]["mode"] == "rate"
                and jh["cpuRateControl"]["cpuRatePercent"] == 50.0,
                "query_job_handle did not carry independent class-15 reading")
        checked(obs._limit_flag_names(0x40000) == ["CPU_RATE_CONTROL"],
                "0x40000 mapping wrong")
        ok, err = set_rate(0x3, 5)  # ENABLE | WEIGHT_BASED, weight 5
        checked(ok, f"set weight failed: {err}")
        rate = obs.query_cpu_rate_control(job)
        checked(rate["mode"] == "weight" and rate["weightBased"] is True
                and rate["weight"] == 5 and rate["cpuRatePercent"] is None
                and rate["cpuRateRaw"] is None, f"weight query wrong: {rate}")
        ok, err = set_rate(0x11, 20 | (80 << 16))  # ENABLE | MIN_MAX_RATE 20..80%
        checked(ok, f"set min_max failed: {err}")
        rate = obs.query_cpu_rate_control(job)
        checked(rate["mode"] == "min_max_rate" and rate["minMaxRate"] is True
                and rate["minRatePercent"] == 20 and rate["maxRatePercent"] == 80
                and rate["cpuRatePercent"] is None, f"min_max query wrong: {rate}")
        ok, err = set_rate(0, 0)
        checked(ok and obs.query_cpu_rate_control(job)["mode"] == "disabled",
                "reset synthetic Job rate failed")
        for label, mod in (("observe", obs), ("cpu_control", cc)):
            bad = mod.query_cpu_rate_control(c.c_void_p(0x7FFFFFF0))
            checked(bad["available"] is False and bool(bad.get("error")),
                    f"{label} invalid-handle CPU rate query not marked unavailable with error")
        return ("fresh disabled; rate hardcap 50% and weight 5 and min_max 20..80 read via "
                "class 15 while LimitFlags stayed 0; cpu_control query matches")
    finally:
        obs.CloseHandle(job)


def t_cycle_contract_mutations(ctx):
    """Deterministic positive/negative mutations for cycle/throughput contracts."""
    rejected = 0

    def expect_invalid(fn, label):
        nonlocal rejected
        failed = False
        try:
            fn()
        except AssertionError:
            failed = True
        checked(failed, f"mutation not rejected: {label}")
        rejected += 1

    zero_start = {"available": True, "times": {"kernelTime100ns": 0, "userTime100ns": 0}}
    zero_end = {"available": True, "times": {"kernelTime100ns": 0, "userTime100ns": 0}}
    base_zero = {
        "kind": "cycleCounterProxy", "isEffectiveFrequency": False,
        "interpretation": "NOT an effective frequency",
        "available": True, "start": 566530, "end": 95009859, "delta": 94443329,
        "cpuDeltaMs": 0.0, "cyclesPerCpuSecond": None, "error": None,
    }
    validate_child_cycles(base_zero, zero_start, zero_end, "mutation-zero-valid")
    expect_invalid(
        lambda: validate_child_cycles(dict(base_zero, cyclesPerCpuSecond=94443329),
                                      zero_start, zero_end),
        "zero denominator with non-null cyclesPerCpuSecond")
    expect_invalid(
        lambda: validate_child_cycles(dict(base_zero, cpuDeltaMs=15.625),
                                      zero_start, zero_end),
        "stored cpuDeltaMs disagrees with raw zero denominator")
    validate_child_cycles(dict(base_zero, cyclesPerCpuSecond=None),
                          {"available": False}, {"available": False}, "mutation-fallback-zero")
    expect_invalid(
        lambda: validate_child_cycles(dict(base_zero, cyclesPerCpuSecond=1),
                                      {"available": False}, {"available": False}),
        "fallback zero denominator with non-null rate")

    start_pos = {"available": True,
                 "times": {"kernelTime100ns": 156250, "userTime100ns": 156250}}
    end_pos = {"available": True,
               "times": {"kernelTime100ns": 500000, "userTime100ns": 500000}}
    raw_pos = (500000 + 500000) - (156250 + 156250)  # 687500 * 100ns = 68.75 ms
    delta_pos = 98765432
    expected_pos = expected_cycle_rate_from_100ns(delta_pos, raw_pos)
    checked(expected_pos == int(round(delta_pos / (raw_pos / 10_000_000.0))),
            "deterministic expected rate helper mismatch")
    base_pos = {
        "kind": "cycleCounterProxy", "isEffectiveFrequency": False,
        "interpretation": "NOT an effective frequency",
        "available": True, "start": 1000, "end": 1000 + delta_pos, "delta": delta_pos,
        "cpuDeltaMs": round(raw_pos / 10000.0, 3),
        "cyclesPerCpuSecond": expected_pos, "error": None,
    }
    validate_child_cycles(base_pos, start_pos, end_pos, "mutation-positive-valid")
    validate_child_cycles(base_pos, {"available": False}, {"available": False},
                          "mutation-fallback-positive")
    for label, mutation in (
        ("positive denominator with null rate", {"cyclesPerCpuSecond": None}),
        ("positive denominator with rate off by one", {"cyclesPerCpuSecond": expected_pos + 1}),
        ("positive denominator with doubled rate", {"cyclesPerCpuSecond": expected_pos * 2}),
        ("stored cpuDeltaMs disagrees with raw nonzero denominator", {"cpuDeltaMs": 0.0}),
        ("delta disagrees with end-start", {"delta": delta_pos - 1}),
        ("negative stored denominator", {"cpuDeltaMs": -15.625}),
        ("negative cycle delta", {"start": 2000, "end": 1000, "delta": -1}),
    ):
        mutated = dict(base_pos, **mutation)
        expect_invalid(
            lambda m=mutated: validate_child_cycles(m, start_pos, end_pos),
            label)
    expect_invalid(
        lambda: validate_child_cycles(dict(base_pos, cyclesPerCpuSecond=expected_pos),
                                      {"available": True,
                                       "times": {"kernelTime100ns": 600000, "userTime100ns": 600000}},
                                      end_pos),
        "raw CPU delta goes negative")
    # Cycle-sample row mutations (rounded per-row CPU ms denominator contract).
    validate_cycle_sample_row([500.0, 0, 0.0, None, 1024], "mutation-row-zero")
    row_positive = [500.0, 10_000_000, 15.625, 640_000_000, 1024]
    validate_cycle_sample_row(row_positive, "mutation-row-positive-valid")
    validate_cycle_sample_row([500.0, None, None, None, 1024], "mutation-row-missing")
    for label, row in (
        ("row zero denominator with rate", [500.0, 10_000_000, 0.0, 640_000_000, 1024]),
        ("row positive denominator with null rate", [500.0, 10_000_000, 15.625, None, 1024]),
        ("row positive denominator with wrong rate", [500.0, 10_000_000, 15.625, 1, 1024]),
        ("row negative CPU delta", [500.0, 10_000_000, -1.0, 1, 1024]),
        ("row negative cycle delta", [500.0, -1, 15.625, None, 1024]),
        ("row missing delta with rate", [500.0, None, 15.625, 1, 1024]),
    ):
        expect_invalid(lambda r=row: validate_cycle_sample_row(r), label)
    # CPU control aggregate/per-worker cycle proxy mutations.
    base_report = {
        "cycleProxy": {
            "kind": "cycleCounterProxy", "isEffectiveFrequency": False,
            "interpretation": "NOT an effective frequency", "available": True,
            "cyclesPerCpuSecondAggregate": None, "perWorker": [],
        },
        "aggregate": {"totalCyclesDelta": 1000, "totalProcessCpuMs": 0.0},
        "workers": [],
    }
    validate_cpu_control_cycle_proxy(base_report, "mutation-agg-zero-valid")
    expect_invalid(
        lambda: validate_cpu_control_cycle_proxy(
            {**base_report, "cycleProxy": {**base_report["cycleProxy"],
                                           "cyclesPerCpuSecondAggregate": 999}},
            "mutation-agg-zero"),
        "aggregate zero denominator with non-null rate")
    pos_report = {
        "cycleProxy": {
            "kind": "cycleCounterProxy", "isEffectiveFrequency": False,
            "interpretation": "NOT an effective frequency", "available": True,
            "cyclesPerCpuSecondAggregate": 32_000_000, "perWorker": [{}],
        },
        "aggregate": {"totalCyclesDelta": 1_000_000, "totalProcessCpuMs": 31.25},
        "workers": [{"index": 0, "result": {
            "status": "ok", "cyclesDelta": 1_000_000, "processCpuMs": 31.25,
            "cyclesPerCpuSecond": 32_000_000}}],
    }
    validate_cpu_control_cycle_proxy(pos_report, "mutation-agg-positive-valid")
    for label, mutated in (
        ("aggregate positive denominator with null rate",
         {**pos_report, "cycleProxy": {**pos_report["cycleProxy"],
                                       "cyclesPerCpuSecondAggregate": None}}),
        ("aggregate positive denominator with wrong rate",
         {**pos_report, "cycleProxy": {**pos_report["cycleProxy"],
                                       "cyclesPerCpuSecondAggregate": 31_999_999}}),
        ("aggregate negative CPU denominator",
         {**pos_report, "aggregate": {**pos_report["aggregate"], "totalProcessCpuMs": -1.0}}),
        ("worker zero denominator with non-null rate",
         {**pos_report, "workers": [{"index": 0, "result": {
             "status": "ok", "cyclesDelta": 1000, "processCpuMs": 0.0,
             "cyclesPerCpuSecond": 123}}]}),
    ):
        expect_invalid(lambda m=mutated: validate_cpu_control_cycle_proxy(m), label)
    # CPU control ~1 s bucket denominator mutations.
    bucket_zero = {
        "status": "ok", "requestedSeconds": 0.1, "elapsedMs": 300.0, "processCpuMs": 0.0,
        "iterations": 1000, "bucketIntervalMs": 1000, "bucketColumns": BUCKET_COLUMNS,
        "bucketCount": 1,
        "buckets": [[1, 1000, 300.0, 0.0, 1000, 300.0, 0.0, 1000, None, True]],
    }
    validate_worker_buckets(bucket_zero, "mutation-bucket-zero-valid")
    expect_invalid(
        lambda: validate_worker_buckets(
            {**bucket_zero,
             "buckets": [[1, 1000, 300.0, 0.0, 1000, 300.0, 0.0, 1000, 123.0, True]]}),
        "bucket zero denominator with non-null rate")
    bucket_pos = {
        "status": "ok", "requestedSeconds": 1.15, "elapsedMs": 1150.0,
        "processCpuMs": 31.25, "iterations": 20_000_000, "bucketIntervalMs": 1000,
        "bucketColumns": BUCKET_COLUMNS, "bucketCount": 2,
        "buckets": [
            [1, 1000, 1000.0, 15.625, 10_000_000, 1000.0, 15.625, 10_000_000,
             640_000_000.0, False],
            [2, 2000, 1150.0, 31.25, 20_000_000, 150.0, 15.625, 10_000_000,
             640_000_000.0, True],
        ],
    }
    validate_worker_buckets(bucket_pos, "mutation-bucket-positive-valid")
    for label, buckets in (
        ("bucket positive denominator with null rate",
         [[1, 1000, 1000.0, 15.625, 10_000_000, 1000.0, 15.625, 10_000_000, None, False],
          [2, 2000, 1150.0, 31.25, 20_000_000, 150.0, 15.625, 10_000_000, None, True]]),
        ("bucket positive denominator with wrong rate",
         [[1, 1000, 1000.0, 15.625, 10_000_000, 1000.0, 15.625, 10_000_000, 1.0, False],
          [2, 2000, 1150.0, 31.25, 20_000_000, 150.0, 15.625, 10_000_000, 1.0, True]]),
        ("bucket partial row not last",
         [[1, 1000, 1000.0, 15.625, 10_000_000, 1000.0, 15.625, 10_000_000,
           640_000_000.0, True],
          [2, 2000, 1150.0, 31.25, 20_000_000, 150.0, 15.625, 10_000_000,
           640_000_000.0, True]]),
        ("bucket elapsed below target not marked partial",
         [[1, 1000, 1000.0, 15.625, 10_000_000, 1000.0, 15.625, 10_000_000,
           640_000_000.0, False],
          [2, 2000, 1150.0, 31.25, 20_000_000, 150.0, 15.625, 10_000_000,
           640_000_000.0, False]]),
    ):
        expect_invalid(lambda b=buckets: validate_worker_buckets(
            {**bucket_pos, "buckets": b, "bucketCount": len(b)}), label)
    # Priority self-read consistency: deterministic non-normal positives and bad readbacks.
    rejected_before_priority = rejected
    for value, name in ((0x20, "normal"), (0x4000, "below_normal"), (0x80, "high")):
        external = {"value": value, "hex": f"0x{value:x}", "name": name, "recognized": True}
        self_read = {"ok": True, "value": value, "hex": f"0x{value:x}"}
        validate_priority_consistency(external, self_read, f"priority-positive-{name}")
    validate_priority_consistency(
        {"value": 0x1234, "hex": "0x1234", "name": None, "recognized": False},
        {"ok": True, "value": 0x1234, "hex": "0x1234"}, "priority-positive-unknown")
    base_external = {"value": 0x4000, "hex": "0x4000", "name": "below_normal",
                     "recognized": True}
    base_self = {"ok": True, "value": 0x4000, "hex": "0x4000"}
    for label, external, self_read in (
        ("priority self-read failed", base_external,
         {"ok": False, "error": "WinError 5"}),
        ("priority self-read value mismatch", base_external,
         {"ok": True, "value": 0x20, "hex": "0x20"}),
        ("priority self-read hex mismatch", base_external,
         {"ok": True, "value": 0x4000, "hex": "0x20"}),
        ("priority external name mismatch", {**base_external, "name": "normal"}, base_self),
        ("priority external hex mismatch", {**base_external, "hex": "0x20"}, base_self),
        ("priority external recognized false for known",
         {**base_external, "recognized": False}, base_self),
        ("priority external value zero", {**base_external, "value": 0}, base_self),
        ("priority external missing", None, base_self),
    ):
        expect_invalid(
            lambda e=external, s=self_read: validate_priority_consistency(e, s),
            label)
    priority_rejected = rejected - rejected_before_priority
    return (f"deterministic fixtures: zero/positive denominators and non-normal priority accepted; "
            f"{rejected} invalid mutations rejected (priority={priority_rejected})")


def t_clean_and_qos(ctx, qos_before):
    diagnostics_entries = sorted(p.name for p in HERE.iterdir())
    expected = {"README.md", "cpu_control.py", "observe.py", "selftest.py"}
    extra = [name for name in diagnostics_entries if name not in expected]
    checked(not extra, f"unexpected diagnostics entries: {extra}")
    checked(not (HERE / "__pycache__").exists(), "__pycache__ written into repo")
    qos_after = ctx.observe.process_power_throttling(ctx.observe._pseudo_current())
    checked(qos_after["controlMask"] == qos_before["controlMask"]
            and qos_after["stateMask"] == qos_before["stateMask"],
            "selftest launcher QoS state changed")
    return "diagnostics dir clean; launcher QoS unchanged"


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--work" not in argv:
        print("usage: selftest.py --work <fresh-directory-outside-repo>", file=sys.stderr)
        return 2
    idx = argv.index("--work")
    if idx + 1 >= len(argv):
        print("--work needs a path", file=sys.stderr)
        return 2
    work = Path(argv[idx + 1]).resolve()
    try:
        work.relative_to(REPO)
        print(f"refusing work dir inside repo: {work}", file=sys.stderr)
        return 2
    except ValueError:
        pass
    if work.exists():
        print(f"refusing existing work dir (use a fresh path): {work}", file=sys.stderr)
        return 2
    if c.sizeof(c.c_void_p) != 8:
        print("requires x64 Windows Python", file=sys.stderr)
        return 2
    work.mkdir(parents=True)
    marker_job = contain_self_marker()
    ctx = Ctx(work)
    qos_before = ctx.observe.process_power_throttling(ctx.observe._pseudo_current())
    checks = [
        ("T01 static contract", lambda: t_static(ctx)),
        ("T02 observe default telemetry/anonymity", lambda: t_observe_default(ctx)),
        ("T03 arm mapping, env isolation, fast edge", lambda: t_arms_and_fast(ctx)),
        ("T04 invalid BASIC and probe failure", lambda: t_invalid_basic_and_failure(ctx)),
        ("T05 wall budget kill", lambda: t_budget_kill(ctx)),
        ("T06 launch.py drop-in parity", lambda: t_launch_parity(ctx)),
        ("T07 ExecutionSpeed switch and refusals", lambda: t_switch_and_refusals(ctx)),
        ("T08 bounded non-ORT CPU control", lambda: t_cpu_control(ctx)),
        ("T09 synthetic Job limit/CPU-rate separation", lambda: t_cpu_rate_synthetic(ctx)),
        ("T10 deterministic cycle/bucket/priority contract mutations", lambda: t_cycle_contract_mutations(ctx)),
        ("T11 repo cleanliness and launcher QoS", lambda: t_clean_and_qos(ctx, qos_before)),
    ]
    for name, fn in checks:
        ctx.check(name, fn)
    passed = sum(1 for r in ctx.results if r["ok"])
    failed = len(ctx.results) - passed
    summary = {
        "schema": "clearroll-isnet-decay-selftest/1",
        "workDir": str(work),
        "passed": passed,
        "failed": failed,
        "total": len(ctx.results),
        "checks": ctx.results,
    }
    (work / "selftest-summary.json").write_text(
        json.dumps(summary, ensure_ascii=True, indent=1) + "\n", encoding="utf-8")
    print(f"SUMMARY passed={passed} failed={failed} total={len(ctx.results)} work={work}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
