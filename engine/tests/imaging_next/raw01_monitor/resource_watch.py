"""Single-device Windows research monitor. Caller owns the exclusive gate and child job."""

import ctypes
import json
import math
import os
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path

STAGES = frozenset(("idle", "startup", "open", "source", "preview", "export", "close", "drain"))
LIMITS = {"desktop": 85, "host": 78}


class Stop(RuntimeError):
    """Abort the entire batch. No recovery within the batch."""


def parse(text):
    """Exactly one nvidia-smi device. Decimal temperatures are valid."""
    parts = text.strip().split(",")
    if len(parts) != 4 or any("\n" in x or "\r" in x or "_" in x for x in parts):
        raise ValueError("shape")
    temp, load, used, total = values = tuple(map(float, parts))
    if not all(map(math.isfinite, values)) or not (
        0 <= temp <= 150 and 0 <= load <= 100 and 0 < used <= total
    ):
        raise ValueError("range")
    return {"temp_c": temp, "gpu_load_pct": load, "vram_used_mib": used,
            "vram_total_mib": total, "vram_pct": used / total * 100}


def cpu_times():
    idle, kernel, user = (ctypes.c_ulonglong() for _ in range(3))
    if not ctypes.windll.kernel32.GetSystemTimes(
        ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)
    ):
        raise OSError("cpu")
    return idle.value, kernel.value + user.value


def sample_gpu():
    i, t = cpu_times()
    text = subprocess.check_output(
        ["nvidia-smi", "--query-gpu=temperature.gpu,utilization.gpu,memory.used,memory.total",
         "--format=csv,noheader,nounits"],
        stderr=subprocess.DEVNULL, timeout=1, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    idle, total = cpu_times()
    power = ctypes.create_string_buffer(12)
    if total <= t or idle < i or not ctypes.windll.kernel32.GetSystemPowerStatus(power):
        raise OSError("sensor")
    return text.decode("ascii"), power.raw[0] == 1, 100 * (1 - (idle-i)/(total-t))


def owns_gate(record_path):
    """For a direct child of experiment_gate.py, before changing the storage environment."""
    record = json.loads(Path(record_path).read_text(encoding="utf-8"))
    return bool(record.get("run") and record["run"] == os.getenv("ORCA_EXPERIMENT_ACTIVE")
                and record.get("pid") == os.getppid() and record.get("kind") == "measure")


class Watch:
    """One immutable sequence per stage budget. Flush before returning or raising."""

    idle_cpu_limit = 40

    def __init__(self, path, mode, *, read=sample_gpu, clock=time.monotonic):
        self.limit = LIMITS[mode]
        self.read, self.clock = read, clock
        self.zero = self.last = clock()
        self.total = self.ceiling = None
        self.seq = 0
        self.followed = False
        self.stopped = False
        self.log = Path(path).open("x", encoding="ascii", newline="\n")  # noqa: SIM115 - closed in __exit__

    def __enter__(self):
        return self

    def __exit__(self, kind, exc, tb):
        try:
            if not self.stopped:
                self._record("drain", ["exception" if kind else "incomplete"])
                if not kind:
                    raise Stop("incomplete")
        finally:
            self.log.close()

    def _record(self, stage, flags, **fields):
        self.seq += 1
        now = self.clock()
        if not 0 < now - self.last <= 1:
            flags.append("stale")
        if flags and "complete" in fields:
            fields["complete"] = False
        self.stopped = bool(flags) or fields.get("complete", False)
        row = dict(seq=self.seq, ts_utc=datetime.now(UTC).isoformat(),
                   ts_mono_s=now, elapsed_s=now-self.zero, gap_s=now-self.last,
                   stage=stage, limit_pct=self.limit, ceiling_mib=self.ceiling,
                   admitted=self.ceiling is not None,
                   temp_limit_c=85, idle_load_limit_pct=40, idle_cpu_limit_pct=self.idle_cpu_limit,
                   sampled_peak_is_lower_bound=True, breach_flags=flags, **fields)
        self.last = now
        self.log.write(json.dumps(row, allow_nan=False, separators=(",", ":")) + "\n")
        self.log.flush()
        os.fsync(self.log.fileno())
        if flags:
            raise Stop(",".join(flags))
        return row

    def tick(self, stage, *, exit_code=None, timeout=False, budget_mib=0, complete=False):
        if self.stopped:
            raise Stop("closed")
        if stage not in STAGES:
            self._record("drain", ["stage"])
        flags = []
        stats = {}
        try:
            text, ac, cpu = self.read()
            stats = parse(text)
            stats["on_ac"] = ac is True
            if ac is not True:
                flags.append("ac_lost")
            if type(cpu) not in (float, int) or not 0 <= cpu <= 100:
                flags.append("cpu_missing")
            else:
                stats["cpu_load_pct"] = cpu
                if stage == "idle" and self.idle_cpu_limit is not None and cpu >= self.idle_cpu_limit:
                    flags.append("cpu_load_breach")
            total = stats["vram_total_mib"]
            used = stats["vram_used_mib"]
            if self.total is None:
                self.total = total
            if self.total != total:
                flags.append("device")
            if stats["temp_c"] >= 85:
                flags.append("temp_breach")
            if used >= self.limit * total / 100:
                flags.append("vram_breach")
            if self.ceiling is not None and used > self.ceiling:
                flags.append("stage_budget")
            if stage == "idle":
                if stats["gpu_load_pct"] >= 40:
                    flags.append("gpu_load_breach")
                stats["margin_mib"] = .05 * total
                stats["remaining_mib"] = self.limit * total / 100 - used - budget_mib - .05 * total
                if stats["remaining_mib"] <= 1e-9:
                    flags.append("headroom")
        except (OSError, ValueError, TypeError, AttributeError, subprocess.SubprocessError):
            flags.append("missing")
        if timeout or exit_code == 72:
            flags.append("watchdog_timeout")
        if exit_code is not None and exit_code != 0:
            flags.append("exit")
        return self._record(stage, flags, exit_code=exit_code, budget_mib=budget_mib,
                            complete=complete and not flags, **stats)

    def admit(self, budget_mib, *, exclusive, clear):
        if self.stopped or self.ceiling is not None:
            raise Stop("reuse")
        if exclusive is not True or clear is not True:
            self._record("idle", ["ownership" if exclusive is not True else "occupancy"])
        if type(budget_mib) is not int or budget_mib <= 0:
            self._record("idle", ["budget"])
        rows = []
        for _ in range(5):
            time.sleep(.1)
            rows.append(self.tick("idle", budget_mib=budget_mib))
        self.ceiling = max(r["vram_used_mib"] for r in rows) + budget_mib
        return rows

    def follow(self, proc, stage, seconds):
        """Caller must reap the whole child job on any failure."""
        if self.stopped or self.followed:
            raise Stop("closed")
        if self.ceiling is None or type(seconds) not in (int, float) or not 0 < seconds <= 120:
            self._record("startup", ["admission"])
        self.followed = True
        start = self.clock()
        while True:
            code = proc.poll()
            self.tick(stage(), exit_code=code, timeout=self.clock() - start >= seconds)
            if code is not None:
                break
            time.sleep(.1)
        self.tick("drain", exit_code=code)

    def finish(self):
        if self.ceiling is None and not self.stopped:
            self._record("drain", ["admission"])
        self.tick("drain", complete=True)
