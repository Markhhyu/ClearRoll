"""RAW-03D out-of-tree host driver, build binding and synthetic batch runner.

One host process performs one ``open`` and then the requested sequence of
``render_view`` / ``render_proof`` / ``export_frame`` calls (default: one
``render_view``), like the RAW03A convention.  The driver checks the
experiment-gate owner, disk/load/GPU/memory admission, process snapshot and
the build binding (exe + SPIR-V shader + resources hashes) before any run,
then records private outputs under ``--out``.  It never reads real photos.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import queue
import shutil
import struct
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
FORBIDDEN_PROCESSES = ("clearroll-host.exe", "spk_raw_render.exe", "ctest.exe")
CPU_WINDOW_MS = 50
SYNC_SCHEDULE = "synchronous-1M"
STAGES_DEFAULT = ("linear_in", "grade", "convert", "out16")
SYNC_DISPATCH_ENV = "1"
BATCH_BUDGET_PX = "1000000"
ADJUSTMENT_KEYS = (
    "enabled", "exposure", "contrast", "brightness", "highlights", "shadows",
    "blackPoint", "whitePoint", "saturation", "temperature", "tint",
)
DEFAULT_ADJUSTMENTS = {
    "enabled": True, "exposure": 0.0, "contrast": 0.0, "brightness": 0.0,
    "highlights": 0.0, "shadows": 0.0, "blackPoint": 0.0, "whitePoint": 0.0,
    "saturation": 0.0, "temperature": 0.0, "tint": 0.0,
}
DEFAULT_OPEN_PARAMS = {
    "auto_exposure": False, "grain_active": False, "halation_active": False,
    "glare_active": False, "digital_intermediate": False,
}


def _monitor_modules():
    """Load the Windows admission monitors only on the dynamic host path."""
    for extra in (HERE.parent / "raw01_monitor", HERE.parent / "raw01d_probe"):
        if str(extra) not in sys.path:
            sys.path.insert(0, str(extra))
    from memory_guard import with_memory
    from quality_watch import QualityWatch
    from resource_watch import Stop, owns_gate
    import guard
    return with_memory, QualityWatch, Stop, owns_gate, guard


def _sample_gpu_50ms():
    """RAW02B device sample with an explicit 50 ms CPU-load window."""
    for extra in (HERE.parent / "raw01_monitor", HERE.parent / "raw01d_probe"):
        if str(extra) not in sys.path:
            sys.path.insert(0, str(extra))
    import resource_watch as rw
    idle0, total0 = rw.cpu_times()
    time.sleep(CPU_WINDOW_MS / 1000.0)
    idle1, total1 = rw.cpu_times()
    if total1 <= total0 or idle1 < idle0:
        raise OSError("cpu sensor")
    text = subprocess.check_output(
        ["nvidia-smi", "--query-gpu=temperature.gpu,utilization.gpu,memory.used,memory.total",
         "--format=csv,noheader,nounits"],
        stderr=subprocess.DEVNULL, timeout=1, creationflags=CREATE_NO_WINDOW)
    power = ctypes.create_string_buffer(12)
    if not ctypes.windll.kernel32.GetSystemPowerStatus(power):
        raise OSError("sensor")
    cpu = 100.0 * (1.0 - (idle1 - idle0) / (total1 - total0))
    return text.decode("ascii"), power.raw[0] == 1, cpu


def _cpu_load_window() -> float:
    for extra in (HERE.parent / "raw01_monitor", HERE.parent / "raw01d_probe"):
        if str(extra) not in sys.path:
            sys.path.insert(0, str(extra))
    import resource_watch as rw
    idle0, total0 = rw.cpu_times()
    time.sleep(CPU_WINDOW_MS / 1000.0)
    idle1, total1 = rw.cpu_times()
    if total1 <= total0 or idle1 < idle0:
        raise OSError("cpu sensor")
    return 100.0 * (1.0 - (idle1 - idle0) / (total1 - total0))


def has_sync_dispatch_marker(stderr) -> bool:
    data = stderr.encode("utf-8", "replace") if isinstance(stderr, str) else bytes(stderr)
    return b"vulkan dispatch: sync" in data


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def resources_manifest(root: Path) -> tuple[int, str]:
    root = root.resolve()
    entries = []
    for path in sorted((p for p in root.rglob("*") if p.is_file()),
                       key=lambda p: p.relative_to(root).as_posix()):
        entries.append(f"{path.relative_to(root).as_posix()}\0{sha256_file(path)}\n")
    return len(entries), hashlib.sha256("".join(entries).encode("utf-8")).hexdigest()


def compute_binding(exe: Path, resources: Path, source_tree: Path | None) -> dict:
    exe = exe.resolve()
    resources = resources.resolve()
    shader = resources / "vulkan" / "spk_view_grade_linear.spv"
    if not exe.is_file():
        raise FileNotFoundError(f"missing host executable: {exe}")
    if not shader.is_file():
        raise FileNotFoundError(f"missing shader: {shader}")
    count, manifest = resources_manifest(resources)
    binding = {
        "schema": "raw03d-binding-v1",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "exe": {"path": str(exe), "sha256": sha256_file(exe)},
        "shader": {"path": str(shader), "sha256": sha256_file(shader)},
        "resources": {"root": str(resources), "files": count,
                      "manifest_sha256": manifest},
        "source": None,
    }
    if source_tree is not None:
        tree = Path(source_tree).resolve()
        files = {}
        for rel in ("engine/src/pipeline/view_process.cpp",
                    "engine/src/pipeline/raw03d_tap.hpp",
                    "engine/src/shaders/shared/layer2_linear.slang",
                    "engine/src/shaders/vulkan/spk_view_grade_linear.comp",
                    "engine/src/gpu/vulkan_gpu.cpp",
                    "engine/src/pipeline/engine.cpp"):
            path = tree / rel
            if not path.is_file():
                raise FileNotFoundError(f"missing source file for binding: {rel}")
            files[rel] = sha256_file(path)
        binding["source"] = {"tree": str(tree), "files": files}
    return binding


def verify_binding(config: dict) -> dict:
    binding_path = Path(config["binding"])
    binding = json.loads(binding_path.read_text(encoding="utf-8"))
    exe = Path(config["exe"]).resolve()
    resources = Path(config["resources"]).resolve()
    shader = resources / "vulkan" / "spk_view_grade_linear.spv"
    actual_exe = sha256_file(exe)
    actual_shader = sha256_file(shader)
    count, manifest = resources_manifest(resources)
    checks = {
        "exe": actual_exe == binding["exe"]["sha256"],
        "shader": actual_shader == binding["shader"]["sha256"],
        "resources_manifest": manifest == binding["resources"]["manifest_sha256"],
        "resources_files": count == binding["resources"]["files"],
    }
    if not all(checks.values()):
        raise RuntimeError(f"build binding mismatch for {config['name']}: {checks}")
    return {
        "binding": str(binding_path), "exe_sha256": actual_exe,
        "shader_sha256": actual_shader,
        "resources_files": count, "resources_manifest_sha256": manifest,
        "source": binding.get("source"), "checks": checks,
    }


# ---------------------------------------------------------------------------
# Admission checks (inside the experiment gate; never real photos).
# ---------------------------------------------------------------------------

def _memory_status() -> dict:
    if os.name != "nt" or not hasattr(ctypes, "windll"):
        raise OSError("Windows-only admission path")
    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]
    status = MEMORYSTATUSEX()
    status.dwLength = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise OSError("GlobalMemoryStatusEx failed")
    mib = 1024 * 1024
    return {
        "available_physical_mib": int(status.ullAvailPhys // mib),
        "available_commit_mib": int(status.ullAvailPageFile // mib),
    }


def _powershell_json(script: str, timeout: int = 20):
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, creationflags=CREATE_NO_WINDOW)
    if proc.returncode != 0:
        raise RuntimeError(f"powershell failed: {proc.stderr.strip()[:200]}")
    text = proc.stdout.strip()
    return json.loads(text) if text else None


def _process_snapshot() -> list[dict]:
    proc = subprocess.run(
        ["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=20, creationflags=CREATE_NO_WINDOW)
    if proc.returncode != 0:
        raise RuntimeError("tasklist failed")
    rows = []
    for line in proc.stdout.splitlines():
        if not line.strip():
            continue
        fields = [part.strip('"') for part in line.split('","')]
        if len(fields) >= 2:
            rows.append({"image": fields[0].strip('"'), "pid": fields[1].strip('"')})
    return rows


_WIN_API = None


def _win_api():
    """Resolve kernel32/job APIs lazily on Windows only."""
    global _WIN_API
    if _WIN_API is not None:
        return _WIN_API
    if os.name != "nt" or not hasattr(ctypes, "WinDLL"):
        raise OSError("Windows-only host driver path")
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    query = k32.QueryInformationJobObject
    query.restype = ctypes.c_int
    query.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p,
                      ctypes.c_uint32, ctypes.c_void_p]
    snap = k32.CreateToolhelp32Snapshot
    snap.restype = ctypes.c_void_p
    snap.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
    first = k32.Process32FirstW
    first.restype = ctypes.c_int
    first.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    next_ = k32.Process32NextW
    next_.restype = ctypes.c_int
    next_.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    close = k32.CloseHandle
    close.restype = ctypes.c_int
    close.argtypes = [ctypes.c_void_p]
    _WIN_API = {"query": query, "snap": snap, "first": first,
                "next": next_, "close": close}
    return _WIN_API


class _JobAccounting(ctypes.Structure):
    _fields_ = [
        ("times", ctypes.c_int64 * 4), ("faults", ctypes.c_uint32),
        ("total", ctypes.c_uint32), ("active", ctypes.c_uint32),
        ("terminated", ctypes.c_uint32),
    ]


def job_active_count(handle) -> int:
    api = _win_api()
    info = _JobAccounting()
    if not api["query"](handle, 1, ctypes.byref(info), ctypes.sizeof(info), None):
        raise OSError("job query failed")
    return int(info.active)


class _JobPidList(ctypes.Structure):
    _fields_ = [("assigned", ctypes.c_uint32), ("listed", ctypes.c_uint32),
                ("pids", ctypes.c_size_t * 256)]


def job_process_ids(handle) -> list[int]:
    api = _win_api()
    info = _JobPidList()
    if not api["query"](handle, 3, ctypes.byref(info), ctypes.sizeof(info), None):
        return []
    return [int(pid) for pid in info.pids[:info.listed]]


class _ProcessEntry32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.c_uint32), ("cntUsage", ctypes.c_uint32),
        ("th32ProcessID", ctypes.c_uint32), ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", ctypes.c_uint32), ("cntThreads", ctypes.c_uint32),
        ("th32ParentProcessID", ctypes.c_uint32), ("pcPriClassBase", ctypes.c_int32),
        ("dwFlags", ctypes.c_uint32), ("szExeFile", ctypes.c_wchar * 260),
    ]


def _native_processes() -> list[dict]:
    api = _win_api()
    snap = api["snap"](2, 0)
    if not snap or snap == ctypes.c_void_p(-1).value:
        raise OSError("snapshot failed")
    rows = []
    try:
        entry = _ProcessEntry32W()
        entry.dwSize = ctypes.sizeof(entry)
        ok = api["first"](snap, ctypes.byref(entry))
        while ok:
            rows.append({"image": entry.szExeFile, "pid": str(entry.th32ProcessID)})
            ok = api["next"](snap, ctypes.byref(entry))
    finally:
        api["close"](snap)
    return rows


def make_empty_checker(host_ref: dict, job_handle, debug: dict | None = None):
    def empty() -> bool:
        host = host_ref.get("host")
        if host is None or host.proc.poll() is None:
            if debug is not None:
                debug.update({"reason": "host_alive", "job_active": None, "hosts": None})
            return False
        try:
            active = job_active_count(job_handle)
            if active > 1:
                pids = job_process_ids(job_handle)
                if debug is not None:
                    debug.update({"reason": "job_active", "job_active": active,
                                  "job_pids": pids, "host_pid": host.proc.pid,
                                  "self_pid": os.getpid(), "hosts": None})
                return False
        except OSError:
            if debug is not None:
                debug.update({"reason": "job_query_failed", "job_active": None, "hosts": None})
            return False
        rows = _native_processes()
        hosts = [row for row in rows if row["image"].lower() == "clearroll-host.exe"]
        if debug is not None:
            debug.update({"reason": "ok" if not hosts else "host_snapshot",
                          "job_active": active,
                          "hosts": [{"pid": row["pid"]} for row in hosts]})
        return not hosts

    return empty


def parse_watch_log(path: Path) -> dict:
    if not path.is_file():
        return {"present": False, "ok": False, "samples": 0, "flags": ["missing"]}
    rows = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.strip():
            try:
                rows.append(json.loads(line))
            except ValueError:
                rows.append({"breach_flags": ["unreadable"]})
    flags = [flag for row in rows for flag in row.get("breach_flags", [])]
    stages = {}
    for row in rows:
        stage = row.get("stage", "?")
        stages[stage] = stages.get(stage, 0) + 1
    complete = bool(rows) and rows[-1].get("complete") is True and not flags
    temps = [row["temp_c"] for row in rows if isinstance(row.get("temp_c"), (int, float))]
    vrams = [row["vram_used_mib"] for row in rows if isinstance(row.get("vram_used_mib"), (int, float))]
    phys = [row["physical_mib"] for row in rows if isinstance(row.get("physical_mib"), (int, float))]
    commit = [row["commit_mib"] for row in rows if isinstance(row.get("commit_mib"), (int, float))]
    return {
        "present": True, "samples": len(rows), "flags": flags,
        "complete": complete, "last_complete": rows[-1].get("complete") if rows else None,
        "idle_points": stages.get("idle", 0), "drain_points": stages.get("drain", 0),
        "stage_counts": stages,
        "max_temp_c": max(temps) if temps else None,
        "max_vram_used_mib": max(vrams) if vrams else None,
        "min_physical_mib": min(phys) if phys else None,
        "min_commit_mib": min(commit) if commit else None,
        "ok": complete,
    }


def _gpu_status():
    if not shutil.which("nvidia-smi"):
        return None
    proc = subprocess.run(
        ["nvidia-smi", "--query-gpu=name,memory.total,memory.used,temperature.gpu,utilization.gpu",
         "--format=csv,noheader,nounits"], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=20, creationflags=CREATE_NO_WINDOW)
    if proc.returncode != 0:
        return None
    rows = []
    for line in proc.stdout.strip().splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) >= 5:
            rows.append({
                "name": parts[0], "total_mib": int(float(parts[1])),
                "used_mib": int(float(parts[2])), "temperature_c": float(parts[3]),
                "utilization_pct": float(parts[4]),
                "free_mib": int(float(parts[1]) - float(parts[2])),
            })
    return rows


def preflight(out_dir: Path, config: dict) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    gate_run = os.environ.get("ORCA_EXPERIMENT_ACTIVE")
    active_path = Path.home() / ".agents" / "orca-experiments" / "active.json"
    active = None
    if active_path.is_file():
        try:
            active = json.loads(active_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            active = "unreadable"
    if not gate_run:
        raise RuntimeError("ORCA_EXPERIMENT_ACTIVE is not set; run only inside experiment_gate.py")
    if not isinstance(active, dict) or active.get("run") != gate_run:
        raise RuntimeError(f"gate active record mismatch: {active!r} vs {gate_run!r}")
    _, _, _, owns_gate, guard = _monitor_modules()
    exclusive = bool(owns_gate(active_path))
    clear = bool(guard.clear_of_known_jobs())
    memory = _memory_status()
    cpu = _powershell_json(
        "$b=@(Get-CimInstance Win32_Battery | ForEach-Object { $_.BatteryStatus });"
        "@{battery=$b}|ConvertTo-Json -Compress")
    try:
        cpu_value = _cpu_load_window()
    except Exception:
        cpu_value = None
    if cpu is not None:
        cpu["cpu"] = cpu_value
        cpu["cpu_window_ms"] = CPU_WINDOW_MS
    gpu = _gpu_status()
    processes = _process_snapshot()
    forbidden = [row for row in processes
                 if row["image"].lower() in {name.lower() for name in FORBIDDEN_PROCESSES}]
    usage = shutil.disk_usage(out_dir)
    free_gib = usage.free / (1024 ** 3)
    reasons = []
    if not exclusive:
        reasons.append("experiment-gate ownership check failed (direct measure child required)")
    if not clear:
        reasons.append("known task processes present (clear_of_known_jobs false)")
    if free_gib < config.get("min_free_gib", 2.0):
        reasons.append(f"disk free {free_gib:.2f} GiB below limit")
    if memory["available_physical_mib"] < 6 * 1024:
        reasons.append("available physical memory below 6 GiB")
    if memory["available_commit_mib"] < 6 * 1024:
        reasons.append("available commit below 6 GiB")
    if cpu is None or cpu_value is None or float(cpu.get("cpu", 100.0)) > 85.0:
        reasons.append(f"CPU load too high or unreadable: {cpu!r}")
    batteries = [] if not cpu else list(cpu.get("battery") or [])
    if batteries and 1 in [int(v) for v in batteries]:
        reasons.append("battery discharging; AC power required")
    if gpu:
        for row in gpu:
            if row["temperature_c"] >= 85.0:
                reasons.append(f"GPU temperature {row['temperature_c']} C")
            if row["free_mib"] < 1500:
                reasons.append(f"GPU free memory {row['free_mib']} MiB")
    else:
        reasons.append("GPU status unavailable")
    if forbidden:
        reasons.append(f"old task processes present: {forbidden[:5]}")
    record = {
        "gate_run": gate_run, "active": active, "disk_free_gib": round(free_gib, 3),
        "owns_gate": exclusive, "clear_of_known_jobs": clear,
        "memory": memory, "cpu": cpu, "gpu": gpu,
        "forbidden_processes": forbidden, "process_count": len(processes),
        "reasons": reasons, "ok": not reasons,
        "raw02b_admission": {
            "policy": "synthetic small images; RAW02B quality ceilings applied to "
                      "AC power, <85 C, free memory/commit >= 6 GiB, GPU free >= 1500 MiB, "
                      "no old task process, gate owner verified; no stop marker present",
            "stop_batch": bool(reasons),
        },
        "cpu_window_ms": CPU_WINDOW_MS,
        "schedule": SYNC_SCHEDULE,
        "time_utc": datetime.now(timezone.utc).isoformat(),
    }
    (out_dir / "preflight.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
    if reasons:
        raise RuntimeError("preflight refused: " + "; ".join(reasons))
    return record


# ---------------------------------------------------------------------------
# Minimal framed host client.
# ---------------------------------------------------------------------------

class HostProcess:
    def __init__(self, exe: Path, resources: Path, env: dict, cwd: Path, timeout: float):
        self.timeout = timeout
        self.seq = 0
        self.stderr = bytearray()
        self.q = queue.Queue()
        self.proc = subprocess.Popen(
            [str(exe), "--resources", str(resources)],
            cwd=str(cwd), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, creationflags=CREATE_NO_WINDOW)
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._err = threading.Thread(target=self._err_loop, daemon=True)
        self._reader.start()
        self._err.start()

    def _err_loop(self):
        while True:
            chunk = self.proc.stderr.read(8192)
            if not chunk:
                return
            if len(self.stderr) < 65536:
                self.stderr.extend(chunk[:65536 - len(self.stderr)])

    def _read_loop(self):
        try:
            while True:
                pre = self.proc.stdout.read(8)
                if len(pre) < 8:
                    self.q.put(("eof", None))
                    return
                h, n = struct.unpack("<II", pre)
                if h == 0 or h > (4 << 20) or n > (64 << 20):
                    self.q.put(("bad", (h, n)))
                    return
                raw = self.proc.stdout.read(h)
                if len(raw) != h:
                    self.q.put(("eof", None))
                    return
                payload = self.proc.stdout.read(n) if n else b""
                if len(payload) != n:
                    self.q.put(("eof", None))
                    return
                self.q.put(("frame", (json.loads(raw), payload)))
        except Exception as exc:  # pragma: no cover - defensive
            self.q.put(("error", repr(exc)))

    def call(self, method: str, params: dict | None = None, timeout: float | None = None):
        self.seq += 1
        rid = self.seq
        head = json.dumps({"id": rid, "method": method, "params": params or {}}).encode()
        self.proc.stdin.write(struct.pack("<II", len(head), 0) + head)
        self.proc.stdin.flush()
        deadline = time.monotonic() + (timeout or self.timeout)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"host call {method} timed out")
            try:
                kind, data = self.q.get(timeout=min(remaining, 0.5))
            except queue.Empty:
                if self.proc.poll() is not None:
                    raise RuntimeError(f"host exited with {self.proc.returncode}")
                continue
            if kind == "eof":
                raise RuntimeError("host closed stdout")
            if kind == "bad":
                raise RuntimeError(f"invalid host frame header {data}")
            if kind == "error":
                raise RuntimeError(f"host reader error {data}")
            header, payload = data
            if "event" in header and "id" not in header:
                continue
            if header.get("id") == rid:
                return header, payload

    def close(self, session: str | None):
        try:
            if session:
                self.call("close", {"session": session}, timeout=10)
            self.call("shutdown", {}, timeout=10)
        except Exception:
            pass
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
        self._err.join(timeout=2)
        self._reader.join(timeout=2)

    def kill(self):
        if self.proc.poll() is None:
            self.proc.kill()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass


def child_env(work: Path, *, gate_run: str, op: str | None, stage: Path | None,
              receipt: Path | None, heaps: Path | None, stages_log: Path | None,
              first_only: bool = False, stages: list[str] | None = None,
              chunk_rows: int | None = None, run_label: str | None = None,
              extra_env: dict | None = None) -> dict:
    tmp = work / "tmp"
    appdata = work / "appdata"
    localappdata = work / "localappdata"
    testdata = work / "testdata"
    for folder in (tmp, appdata, localappdata, testdata):
        folder.mkdir(parents=True, exist_ok=True)
    keep = ("SYSTEMROOT", "WINDIR", "PATH", "PATHEXT", "COMSPEC", "SYSTEMDRIVE",
            "OS", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "PROGRAMDATA",
            "PROGRAMFILES", "PROGRAMFILES(X86)", "USERPROFILE", "HOMEDRIVE", "HOMEPATH")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    env.update({
        "TEMP": str(tmp), "TMP": str(tmp), "APPDATA": str(appdata),
        "LOCALAPPDATA": str(localappdata),
        "CLEARROLL_TEST_DATA_DIR": str(testdata),
        "SPEKTRAFILM_VULKAN_SYNC_DISPATCH": SYNC_DISPATCH_ENV,
        "SPEKTRAFILM_VULKAN_BATCH_BUDGET_PX": BATCH_BUDGET_PX,
    })
    if op is not None:
        env["RAW03D_OP"] = op
    if stage is not None:
        env["RAW03D_DUMP_DIR"] = str(stage)
        if run_label:
            env["RAW03D_RUN"] = str(run_label)
        if first_only:
            env["RAW03D_FIRST_ONLY"] = "1"
    # Invalid stage/chunk env must reach the host even for stage=False error
    # cases; validation happens before any dump directory is used.
    if stages is not None:
        env["RAW03D_STAGES"] = ",".join(str(s) for s in stages)
    if chunk_rows is not None:
        env["RAW03D_CHUNK_ROWS"] = str(chunk_rows)
    if receipt is not None:
        env["RAW03A_RECEIPT"] = str(receipt)
    if heaps is not None:
        env["RAW01D_HEAPS"] = str(heaps)
    if stages_log is not None:
        env["RAW01D_STAGES"] = str(stages_log)
        env["SPEKTRAFILM_MEMORY_ESTIMATE"] = "1"
    if extra_env:
        for key, value in extra_env.items():
            env[str(key)] = str(value)
    return env


def parse_tiff_rgb(path: Path) -> dict:
    """Minimal uncompressed little-endian RGB TIFF reader for host exports."""
    data = path.read_bytes()
    if data[:4] != b"II*\0":
        raise ValueError("not little-endian TIFF")
    ifd = struct.unpack_from("<I", data, 4)[0]
    count = struct.unpack_from("<H", data, ifd)[0]
    tags = {}
    for i in range(count):
        tag, kind, n, value = struct.unpack_from("<HHII", data, ifd + 2 + 12 * i)
        tags[tag] = (kind, n, value)

    def values(tag):
        kind, n, value = tags[tag]
        if n == 1:
            return [value]
        if kind == 3:
            return list(struct.unpack_from("<" + "H" * n, data, value))
        return list(struct.unpack_from("<" + "I" * n, data, value))

    width = values(256)[0]
    height = values(257)[0]
    bits = values(258)
    compression = values(259)[0]
    photometric = values(262)[0]
    samples = values(277)[0]
    offsets = values(273)
    counts = values(279)
    raw = b"".join(data[off:off + cnt] for off, cnt in zip(offsets, counts))
    icc = b""
    if 34675 in tags:
        kind, n, value = tags[34675]
        icc = data[value:value + n] if n > 4 else struct.pack("<I", value)[:n]
    return {
        "width": width, "height": height, "bits": bits, "compression": compression,
        "photometric": photometric, "samples": samples, "raw": raw, "icc": icc,
    }


def parse_heap_log(path: Path) -> dict:
    out = {"present": False, "lines": 0, "nonlocal_peak_mib": None,
           "nonlocal_compute": None, "device_peak_mib": None,
           "other_block_mib": None, "other_alloc_mib": None}
    if not path.is_file():
        return out
    lines = [line.strip() for line in path.read_text(encoding="utf-8", errors="replace").splitlines()
             if line.strip()]
    out["present"] = True
    out["lines"] = len(lines)
    nonlocal_peaks = []
    device_peaks = []
    other_block = []
    other_alloc = []
    for line in lines:
        parts = line.split()
        if parts[0] == "nonlocal" and len(parts) >= 3:
            nonlocal_peaks.append(int(parts[1]))
            out["nonlocal_compute"] = int(parts[2])
        elif parts[0] == "heap_d" and len(parts) >= 5:
            local = parts[1] == "1"
            block = int(parts[2])
            alloc = int(parts[3])
            peak = int(parts[4])
            if local:
                device_peaks.append(max(block, alloc, peak))
            else:
                other_block.append(block)
                other_alloc.append(alloc)
    mib = 1024 * 1024
    if nonlocal_peaks:
        out["nonlocal_peak_mib"] = round(max(nonlocal_peaks) / mib, 3)
    if device_peaks:
        out["device_peak_mib"] = round(max(device_peaks) / mib, 3)
    if other_block:
        out["other_block_mib"] = round(max(other_block) / mib, 3)
        out["other_alloc_mib"] = round(max(other_alloc) / mib, 3)
    return out


def normalize_sequence(run: dict) -> list[dict]:
    seq = run.get("sequence") or ["view"]
    out = []
    for item in seq:
        if isinstance(item, str):
            item = {"method": item}
        method = item.get("method", "view")
        if method in ("view", "preview"):
            method = "render_view"
        elif method == "proof":
            method = "render_proof"
        elif method == "export":
            method = "export_frame"
        if method not in ("render_view", "render_proof", "export_frame"):
            raise ValueError(f"unsupported sequence method: {method}")
        out.append(dict(item, method=method))
    return out


def expected_readback_flags(sequence: list[dict], first_only: bool) -> list[bool]:
    """Which calls read back stages when the dump dir is active."""
    if not first_only:
        return [True] * len(sequence)
    out = []
    claimed = False
    for item in sequence:
        normal_preview = item["method"] == "render_view"
        if normal_preview and not claimed:
            claimed = True
            out.append(True)
        else:
            out.append(False)
    return out


def validate_stage_files(stage_dir: Path, stages: list[str], width: int,
                         height: int, chunk_rows: int) -> dict:
    """Validate chunked stage metadata/data files; no paths or hashes emitted."""
    stage_dir = Path(stage_dir)
    if not stages:
        raise RuntimeError("no stages requested")
    json_files = sorted(stage_dir.glob("*.json"))
    found = set()
    details = {}
    for path in json_files:
        meta = json.loads(path.read_text(encoding="utf-8"))
        stage = meta.get("stage")
        if stage not in stages:
            raise RuntimeError(f"unexpected stage metadata: {stage}")
        if stage in found:
            raise RuntimeError(f"duplicate stage metadata: {stage}")
        found.add(stage)
        for key in ("stage", "width", "height", "channels", "dtype", "chunk_rows", "chunks", "bytes"):
            if key not in meta:
                raise RuntimeError(f"{stage}: missing metadata {key}")
        if (int(meta["width"]), int(meta["height"])) != (int(width), int(height)):
            raise RuntimeError(f"{stage}: shape mismatch")
        expected_rows = min(int(chunk_rows), int(height))
        if stage == "out16":
            row_bytes = int(width) * int(meta["channels"]) * 2
            if row_bytes % 4 != 0 and expected_rows % 2 != 0 and expected_rows < int(height):
                expected_rows += 1
        if int(meta["chunk_rows"]) != expected_rows:
            raise RuntimeError(f"{stage}: chunk_rows mismatch")
        expected_chunks = (int(height) + expected_rows - 1) // expected_rows
        if int(meta["chunks"]) != expected_chunks:
            raise RuntimeError(f"{stage}: chunk count mismatch")
        if stage == "out16":
            if meta["dtype"] != "uint16" or int(meta.get("bits", 0)) != 16:
                raise RuntimeError("out16: dtype/bits mismatch")
            if int(meta["channels"]) not in (3, 4):
                raise RuntimeError("out16: channels mismatch")
            ext = "u16"
        else:
            if meta["dtype"] != "float32" or int(meta["channels"]) != 3:
                raise RuntimeError(f"{stage}: dtype/channels mismatch")
            ext = "f32"
        data = path.with_suffix("." + ext)
        if not data.is_file():
            raise RuntimeError(f"{stage}: data file missing")
        if data.stat().st_size != int(meta["bytes"]):
            raise RuntimeError(f"{stage}: data size mismatch")
        expected_bytes = int(width) * int(height) * int(meta["channels"]) * (2 if ext == "u16" else 4)
        if int(meta["bytes"]) != expected_bytes:
            raise RuntimeError(f"{stage}: expected byte count mismatch")
        if any(tok in json.dumps(meta).lower() for tok in ("sha256", "digest", "path")):
            raise RuntimeError(f"{stage}: metadata contains forbidden field")
        details[stage] = {
            "width": int(meta["width"]), "height": int(meta["height"]),
            "channels": int(meta["channels"]), "dtype": meta["dtype"],
            "chunk_rows": int(meta["chunk_rows"]), "chunks": int(meta["chunks"]),
            "bytes": int(meta["bytes"]),
        }
    missing = [s for s in stages if s not in found]
    if missing:
        raise RuntimeError("missing stage metadata: " + ", ".join(missing))
    return {"stages": details, "stage_count": len(details)}


def validate_receipt_lines(lines: list[dict], *, expected_op: str, sequence: list[dict],
                           process_version: int, adjustments: dict, first_view: dict,
                           stage_enabled: bool, first_only: bool, stages: list[str],
                           chunk_rows: int, expected_print: dict | None = None) -> list[str]:
    """Check every receipt line is compatible; later calls keep full receipts."""
    problems = []
    expected_kernel = "spk_view_grade_linear" if process_version == 2 else "spk_view_grade_float"
    readbacks = expected_readback_flags(sequence, first_only) if stage_enabled else [False] * len(sequence)
    first_previews = []
    claimed = False
    for item in sequence:
        if stage_enabled and first_only and item["method"] == "render_view" and not claimed:
            claimed = True
            first_previews.append(True)
        else:
            first_previews.append(False)
    expected_first_only = bool(first_only and stage_enabled)
    expected_stages = list(stages) if stage_enabled else list(STAGES_DEFAULT)
    expected_chunk = int(chunk_rows)
    print_dims = expected_print or first_view
    for line_no, path_meta in enumerate(lines, 1):
        if path_meta.get("probe") != "raw03d":
            problems.append(f"line {line_no}: probe marker missing")
        if path_meta.get("host_kind") != "probe":
            problems.append(f"line {line_no}: host_kind missing")
        if path_meta.get("arm_requested") != expected_op:
            problems.append(f"line {line_no}: requested {path_meta.get('arm_requested')} != {expected_op}")
        if path_meta.get("arm_effective") != expected_op:
            problems.append(f"line {line_no}: effective {path_meta.get('arm_effective')} != {expected_op}")
        if path_meta.get("raw03d_op") != expected_op:
            problems.append(f"line {line_no}: op {path_meta.get('raw03d_op')} != {expected_op}")
        if path_meta.get("campaign_kind") != "quality_only":
            problems.append(f"line {line_no}: campaign_kind")
        if path_meta.get("timing_claims_allowed") is not False:
            problems.append(f"line {line_no}: timing_claims_allowed")
        if path_meta.get("grade_kernel") != expected_kernel:
            problems.append(f"line {line_no}: kernel {path_meta.get('grade_kernel')}")
        if path_meta.get("process_version") != process_version:
            problems.append(f"line {line_no}: process_version mismatch")
        if bool(path_meta.get("working_linear")) != (process_version == 2):
            problems.append(f"line {line_no}: working_linear mismatch")
        for key in ("exposure", "contrast", "brightness", "highlights",
                    "shadows", "blackPoint", "whitePoint", "saturation",
                    "temperature", "tint"):
            if abs(float(path_meta.get("adjustments", {}).get(key, 0.0))
                   - float(adjustments[key])) > 1e-6:
                problems.append(f"line {line_no}: adjustment {key} mismatch")
        if path_meta.get("print_w") != print_dims["width"] or path_meta.get("print_h") != print_dims["height"]:
            problems.append(f"line {line_no}: print size mismatch")
        if bool(path_meta.get("stage_dump")) != bool(stage_enabled):
            problems.append(f"line {line_no}: stage_dump mismatch")
        if bool(path_meta.get("first_only")) != expected_first_only:
            problems.append(f"line {line_no}: first_only mismatch")
        if list(path_meta.get("stages") or []) != expected_stages:
            problems.append(f"line {line_no}: stages mismatch")
        if int(path_meta.get("chunk_rows", 0)) != expected_chunk:
            problems.append(f"line {line_no}: chunk_rows mismatch")
        idx = line_no - 1
        if idx < len(sequence):
            method = sequence[idx]["method"]
            expected_rb = readbacks[idx]
            if bool(path_meta.get("stage_readback")) != expected_rb:
                problems.append(f"line {line_no}: stage_readback {path_meta.get('stage_readback')} != {expected_rb}")
            if bool(path_meta.get("first_preview")) != first_previews[idx]:
                problems.append(f"line {line_no}: first_preview mismatch")
            proof_edge = int(path_meta.get("proof_long_edge", 0))
            if method == "render_proof" and proof_edge <= 0:
                problems.append(f"line {line_no}: proof receipt missing proof_long_edge")
            if method != "render_proof" and proof_edge != 0:
                problems.append(f"line {line_no}: non-proof receipt has proof_long_edge")
        else:
            problems.append(f"line {line_no}: extra receipt line")
    return problems


def run_one(run: dict, hosts: dict, out_dir: Path, gate_run: str, timeout: float, *,
            exclusive: bool, clear: bool, job_handle, batch_idle: bool) -> dict:
    label = run["label"]
    if "/" in label or "\\" in label or label in ("", ".", ".."):
        raise ValueError(f"invalid run label: {label}")
    host_cfg = hosts[run["host"]]
    probe = host_cfg["name"] == "probe"
    op = run.get("op", "orig" if not probe else "A")
    if not probe and op != "orig":
        raise ValueError(f"baseline host only accepts op=orig, got {op}")
    process_version = int(run.get("process_version", 2))
    if process_version not in (1, 2):
        raise ValueError(f"invalid process_version {process_version}")
    no_film = bool(run.get("no_film", True))
    stage_enabled = bool(run.get("stage", True)) and probe
    first_only = bool(run.get("first_only", False))
    stages = list(run.get("stages") or [])
    chunk_rows = int(run.get("chunk_rows", 256))
    extra_env = dict(run.get("extra_env") or {})
    sequence = normalize_sequence(run)
    work = out_dir / label
    if work.exists():
        raise FileExistsError(f"output already exists: {work}")
    work.mkdir(parents=True)
    stage = work / "stage"
    receipt = work / "receipt.jsonl"
    if stage_enabled:
        stage.mkdir()
    heaps = work / "heaps.log" if probe else None
    stages_log = work / "stages.log" if probe else None
    env = child_env(work, gate_run=gate_run,
                    op=(None if (not probe or op == "default") else op),
                    stage=(stage if stage_enabled else None),
                    receipt=(receipt if probe else None),
                    heaps=heaps, stages_log=stages_log,
                    first_only=first_only, stages=stages,
                    chunk_rows=chunk_rows, run_label=label,
                    extra_env=extra_env)
    dng = Path(run["dng"]).resolve()
    adjustments = dict(DEFAULT_ADJUSTMENTS)
    adjustments.update(run.get("adjustments") or {})
    adjustments = {k: adjustments[k] for k in ADJUSTMENT_KEYS}
    open_params = dict(DEFAULT_OPEN_PARAMS)
    open_params.update(run.get("open_params") or {})
    expect_error = bool(run.get("expect_error", False))
    expect_error_contains = run.get("expect_error_contains")
    record = {
        "label": label, "host": host_cfg["name"], "op": op, "dng": dng.name,
        "case": run.get("case"), "recipe": run.get("recipe"),
        "process_version": process_version, "no_film": no_film,
        "sequence": [item["method"] for item in sequence],
        "stage": stage_enabled, "open_params": open_params,
        "first_only": first_only, "stages": stages, "chunk_rows": chunk_rows,
        "adjustments": adjustments, "format": run.get("format", "rgba16"),
        "gate_run": gate_run, "expect_error": expect_error,
        "started_utc": datetime.now(timezone.utc).isoformat(),
    }
    state = {"stage": "startup", "error": None}
    host_ref = {"host": None}
    calls = []

    def rpc_session():
        host = host_ref.get("host")
        session = None
        first_view = None
        started = time.monotonic()
        try:
            state["stage"] = "startup"
            header, _ = host.call("hello", {}, timeout=timeout)
            if not header.get("ok"):
                raise RuntimeError(f"hello failed: {header.get('error')}")
            hello = header["result"]
            record["hello"] = {
                "backend": hello.get("backend"),
                "resources_dir": hello.get("resources_dir"),
                "methods": hello.get("methods"),
            }
            if hello.get("resources_dir") and Path(hello["resources_dir"]).resolve() != Path(host_cfg["resources"]).resolve():
                raise RuntimeError("host resources_dir differs from requested resources")
            state["stage"] = "open"
            header, _ = host.call("open", {
                "path": str(dng), "process_version": process_version,
                "decode": {"raw_mode": "compatible16"}, "params": open_params,
            }, timeout=timeout)
            if not header.get("ok"):
                raise RuntimeError(f"open failed: {header.get('error')}")
            opened = header["result"]
            session = opened["session"]
            record["open"] = {k: opened.get(k) for k in (
                "process_version", "full_resolution", "kind", "width", "height",
                "source_width", "source_height") if k in opened}
            if opened.get("process_version") != process_version:
                raise RuntimeError(f"unexpected process_version: {opened.get('process_version')}")
            full_print = None
            if opened.get("width") and opened.get("height"):
                full_print = {"width": int(opened["width"]), "height": int(opened["height"])}
            record["first_request_full"] = None
            record["surface_checks"] = []
            generation = 0
            for index, item in enumerate(sequence, 1):
                generation += 1
                method = item["method"]
                request = {
                    "session": session, "tier": "full", "display": "srgb",
                    "generation": generation, "geometry": {},
                    "adjustments": adjustments, "no_film": no_film,
                }
                call_record = {"index": index, "method": method, "generation": generation}
                if method == "render_view":
                    state["stage"] = "preview"
                    if first_view is None and int(item.get("long_edge", 0)) != 0:
                        raise RuntimeError("first preview must use full frame (long_edge=0)")
                    request.update({"format": item.get("format", "rgba16"), "long_edge": item.get("long_edge", 0)})
                    header, payload = host.call("render_view", request, timeout=timeout)
                    if expect_error:
                        call_record["ok"] = bool(header.get("ok"))
                        call_record["error"] = header.get("error")
                        calls.append(call_record)
                        continue
                    if not header.get("ok"):
                        raise RuntimeError(f"render_view failed: {header.get('error')}")
                    result = header["result"]
                    image = result["image"]
                    w, h = int(image["width"]), int(image["height"])
                    if first_view is None:
                        if full_print is None:
                            full_print = {"width": w, "height": h}
                        if (w, h) != (full_print["width"], full_print["height"]):
                            raise RuntimeError("first preview is not full frame")
                        record["first_request_full"] = {
                            "tier": "full", "long_edge": 0,
                            "width": w, "height": h,
                            "open_width": full_print["width"],
                            "open_height": full_print["height"],
                            "matches_open": True,
                        }
                    record["surface_checks"].append({
                        "index": index, "method": method, "width": w, "height": h,
                        "full": bool(full_print and (w, h) == (full_print["width"], full_print["height"])),
                    })
                    call_record.update({
                        "width": w, "height": h, "format": image.get("format"),
                        "color_space": image.get("color_space"),
                        "processed": image.get("processed"),
                        "print_cached": result.get("print_cached"),
                        "timings_ms": result.get("timings_ms"),
                        "payload_bytes": len(payload),
                    })
                    if image.get("format") == "rgba16":
                        if len(payload) != w * h * 8:
                            raise RuntimeError(f"unexpected rgba16 payload length {len(payload)}")
                        (work / f"view_{index}.u16").write_bytes(payload)
                        if first_view is None:
                            (work / "view.u16").write_bytes(payload)
                            first_view = {"width": w, "height": h, "bytes": payload,
                                          "format": image.get("format")}
                            record["view"] = {
                                "width": w, "height": h, "format": image.get("format"),
                                "color_space": image.get("color_space"),
                                "processed": image.get("processed"),
                                "print_cached": result.get("print_cached"),
                                "generation": result.get("generation"),
                                "timings_ms": result.get("timings_ms"),
                                "payload_bytes": len(payload),
                                "payload_sha256": hashlib.sha256(payload).hexdigest(),
                            }
                        else:
                            call_record["identical_to_first"] = payload == first_view["bytes"]
                    calls.append(call_record)
                elif method == "render_proof":
                    state["stage"] = "export"
                    if first_view is None:
                        raise RuntimeError("render_proof requires a preceding render_view")
                    proof_edge = int(item.get("proof_long_edge") or max(first_view["width"], first_view["height"]))
                    fmt = item.get("format", "tiff8")
                    request.update({
                        "format": fmt, "color_space": item.get("color_space", "sRGB"),
                        "proof_long_edge": proof_edge,
                    })
                    header, payload = host.call("render_proof", request, timeout=timeout)
                    if not header.get("ok"):
                        raise RuntimeError(f"render_proof failed: {header.get('error')}")
                    result = header["result"]
                    fw, fh = int(result.get("file_width", 0)), int(result.get("file_height", 0))
                    expected = fw * fh * (4 if fmt == "tiff8" else 8)
                    if len(payload) != expected:
                        raise RuntimeError(f"render_proof payload {len(payload)} != {expected}")
                    (work / f"proof_{index}.bin").write_bytes(payload)
                    (work / f"proof_{index}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
                    call_record.update({
                        "width": fw, "height": fh, "format": fmt,
                        "color_space": result.get("color_space"),
                        "proof_long_edge": proof_edge, "stats": result.get("stats"),
                        "payload_bytes": len(payload),
                        "payload_sha256": hashlib.sha256(payload).hexdigest(),
                    })
                    record["surface_checks"].append({
                        "index": index, "method": method, "width": fw, "height": fh,
                        "proof_long_edge": proof_edge,
                        "print_width": full_print["width"] if full_print else None,
                        "print_height": full_print["height"] if full_print else None,
                    })
                    calls.append(call_record)
                else:  # export_frame
                    state["stage"] = "export"
                    fmt = item.get("format", "tiff16")
                    target = work / f"export_{index}.tif"
                    request.update({
                        "path": str(target), "format": fmt,
                        "color_space": item.get("color_space", "sRGB"),
                        "long_edge": item.get("long_edge", 0),
                    })
                    header, payload = host.call("export_frame", request, timeout=timeout)
                    if not header.get("ok"):
                        raise RuntimeError(f"export_frame failed: {header.get('error')}")
                    result = header["result"]
                    if not target.is_file() or target.stat().st_size != result.get("bytes"):
                        raise RuntimeError("export_frame file missing or wrong size")
                    info = parse_tiff_rgb(target)
                    expected_bits = 16 if fmt == "tiff16" else 8
                    tiff_ok = (info["compression"] == 1 and info["photometric"] == 2
                               and info["samples"] == 3 and info["bits"] == [expected_bits] * 3
                               and info["width"] == result.get("width")
                               and info["height"] == result.get("height"))
                    call_record.update({
                        "width": result.get("width"), "height": result.get("height"),
                        "bytes": result.get("bytes"), "format": fmt,
                        "color_space": result.get("color_space"),
                        "print_cached": result.get("print_cached"),
                        "tiff_ok": tiff_ok,
                        "icc_sha256": hashlib.sha256(info["icc"]).hexdigest(),
                        "icc_bytes": len(info["icc"]),
                        "rgb_sha256": hashlib.sha256(info["raw"]).hexdigest(),
                    })
                    record["surface_checks"].append({
                        "index": index, "method": method,
                        "width": result.get("width"), "height": result.get("height"),
                        "long_edge": item.get("long_edge", 0),
                        "full": bool(full_print and (result.get("width"), result.get("height"))
                                     == (full_print["width"], full_print["height"])),
                    })
                    if (tiff_ok and fmt == "tiff16" and first_view is not None
                            and first_view["width"] == info["width"]
                            and first_view["height"] == info["height"]):
                        rgba = first_view["bytes"]
                        rgb = bytes(v for i, v in enumerate(rgba) if i % 8 not in (6, 7))
                        call_record["matches_first_view_rgb16"] = rgb == info["raw"]
                        if rgb != info["raw"]:
                            a = memoryview(rgb).cast("H")
                            b = memoryview(info["raw"]).cast("H")
                            diff = sum(1 for x, y in zip(a, b) if x != y)
                            call_record["view_export_diff_channels"] = diff
                    calls.append(call_record)
            state["stage"] = "close"
            if expect_error:
                errors = [c.get("error") for c in calls if c.get("error")]
                if errors:
                    message = json.dumps(errors[0])
                    record["status"] = "expected_error"
                    record["error"] = errors[0]
                    if expect_error_contains and expect_error_contains not in message:
                        record["status"] = "unexpected_error"
                else:
                    record["status"] = "unexpected_success"
                    record["error"] = None
            else:
                record["status"] = "ok"
                record["calls"] = calls
                if first_view is None:
                    raise RuntimeError("sequence produced no render_view")
                proof_calls = [c for c in calls if c.get("method") == "render_proof"]
                export_calls = [c for c in calls if c.get("method") == "export_frame"]
                if proof_calls and export_calls:
                    pc, ec = proof_calls[-1], export_calls[-1]
                    if (pc.get("format") == "tiff8" and ec.get("format") == "tiff16"
                            and pc.get("width") == ec.get("width")
                            and pc.get("height") == ec.get("height")):
                        proof_bytes = (work / f"proof_{pc['index']}.bin").read_bytes()
                        proof_rgb = bytes(v for i, v in enumerate(proof_bytes) if i % 4 != 3)
                        info = parse_tiff_rgb(work / f"export_{ec['index']}.tif")
                        quantized = bytes((v * 255 + 32767) // 65535
                                          for (v,) in struct.iter_unpack("<H", info["raw"]))
                        matches = proof_rgb == quantized
                        pc["matches_export_rgb8"] = matches
                        ec["proof_matches_export"] = matches
                        if not matches:
                            diff = sum(1 for a, b in zip(proof_rgb, quantized) if a != b)
                            pc["proof_export_diff_channels"] = diff
                consistency_problems = []
                for call in calls:
                    if call.get("method") == "render_view" and call.get("identical_to_first") is False:
                        consistency_problems.append("repeated preview differs from first preview")
                    # PV1 preview and export use different encoded paths by
                    # design; only PV2 requires export RGB16 == first preview.
                    if (process_version == 2 and call.get("method") == "export_frame"
                            and call.get("matches_first_view_rgb16") is False):
                        consistency_problems.append("export RGB16 differs from first preview")
                    if call.get("method") == "render_proof" and call.get("matches_export_rgb8") is False:
                        consistency_problems.append("proof RGB8 differs from export")
                record["pixel_consistency"] = {
                    "ok": not consistency_problems,
                    "problems": consistency_problems,
                }
                if consistency_problems:
                    raise RuntimeError("pixel consistency failed: " + "; ".join(consistency_problems))
                try:
                    mh, _ = host.call("memory_report", {}, timeout=timeout)
                    if mh.get("ok"):
                        mr = mh["result"]
                        pool = mr.get("pool") or {}
                        audit = pool.get("audit") or {}
                        faults = mr.get("audit_faults")
                        if faults is None:
                            faults = sum(float(audit.get(k, 0.0)) for k in (
                                "pending_held", "over_releases",
                                "reclaim_while_encoding", "live_underflows"))
                        pending = mr.get("pending_bytes")
                        if pending is None:
                            pending = pool.get("pending_bytes")
                        live = mr.get("pool_live_bytes")
                        if live is None:
                            live = pool.get("live_bytes")
                        record["memory_report"] = {
                            "audit_faults": faults,
                            "pending_bytes": pending,
                            "pool_live_bytes": live,
                            "pool_audit": audit,
                            "peak_vram_bytes": mr.get("peak_vram_bytes"),
                            "device_heap_capacity_bytes": mr.get("device_heap_capacity_bytes"),
                        }
                    else:
                        record["memory_report"] = {"error": mh.get("error")}
                except Exception as exc:
                    record["memory_report"] = {"error": repr(exc)}
                if probe:
                    record["heaps"] = parse_heap_log(heaps)
                    if stages_log and stages_log.is_file():
                        lines = [line for line in stages_log.read_text(encoding="utf-8", errors="replace").splitlines() if line.strip()]
                        record["stages_log_lines"] = len(lines)
                        record["stages_log_present"] = True
                        stage_events = []
                        for line in lines:
                            try:
                                stage_events.append(json.loads(line))
                            except ValueError:
                                pass
                        record["stages_end_ok"] = bool(stage_events) and all(
                            e.get("success") is True for e in stage_events if e.get("event") == "end")
                        record["stages_audit_faults"] = max(
                            [float(e.get("audit_faults", 0.0)) for e in stage_events] or [0.0])
                        record["stages_pending_bytes"] = max(
                            [float(e.get("pending_bytes", 0.0)) for e in stage_events] or [0.0])
                    else:
                        record["stages_log_present"] = False
                if probe and not expect_error:
                    expected_op = "A" if op == "default" else op
                    lines = []
                    if receipt.is_file():
                        lines = [json.loads(line) for line in receipt.read_text(encoding="utf-8").splitlines() if line.strip()]
                    record["receipt_lines"] = len(lines)
                    if len(lines) != len(sequence):
                        raise RuntimeError(f"probe receipt lines {len(lines)} != sequence {len(sequence)}")
                    problems = validate_receipt_lines(
                        lines, expected_op=expected_op, sequence=sequence,
                        process_version=process_version, adjustments=adjustments,
                        first_view=first_view, stage_enabled=stage_enabled,
                        first_only=first_only, stages=stages, chunk_rows=chunk_rows,
                        expected_print=full_print)
                    if problems:
                        raise RuntimeError("probe receipt check failed: " + "; ".join(problems))
                    record["receipt_ok"] = True
                    record["receipt_last"] = lines[-1]
                    (work / "path.json").write_text(json.dumps(lines[-1], indent=2), encoding="utf-8")
                    if stage_enabled:
                        readbacks = expected_readback_flags(sequence, first_only)
                        expected_stages = list(stages)
                        if "out16" in expected_stages:
                            has16 = any(rb and item["method"] in ("render_view", "export_frame")
                                        for rb, item in zip(readbacks, sequence))
                            if not has16:
                                expected_stages.remove("out16")
                        record["stage_files"] = validate_stage_files(
                            stage, expected_stages, first_view["width"],
                            first_view["height"], chunk_rows)
                    if record.get("heaps", {}).get("present") is False and process_version == 2:
                        record["heaps_missing"] = True
                    mr = record.get("memory_report", {})
                    if mr.get("audit_faults") not in (0, 0.0) or mr.get("pending_bytes") not in (0, 0.0):
                        raise RuntimeError(f"R-HEAP audit not clean: {mr}")
        except Exception as exc:
            state["error"] = f"{type(exc).__name__}: {exc}"
            if record.get("status") not in ("expected_error", "unexpected_success", "unexpected_error"):
                record["status"] = "error"
                record["error"] = state["error"]
        finally:
            state["stage"] = "close"
            if host is not None:
                host.close(session)
                record["host_exit"] = host.proc.returncode
                record["vulkan_dispatch_sync"] = has_sync_dispatch_marker(host.stderr)
                record["stderr_tail"] = host.stderr.decode("utf-8", "replace")[-4000:]
            else:
                record["vulkan_dispatch_sync"] = False
            record["elapsed_s"] = round(time.monotonic() - started, 3)
            if calls and "calls" not in record:
                record["calls"] = calls

    with_memory, QualityWatch, Stop, _, _ = _monitor_modules()
    watch_log = work / "watch.jsonl"
    MemoryWatch = with_memory(QualityWatch)
    watch = MemoryWatch(watch_log, "host", read=_sample_gpu_50ms)
    watch_ok = False
    worker = None
    try:
        with watch:
            rows = watch.admit(2560, exclusive=exclusive, clear=clear)
            idle_ticks = 0
            if batch_idle:
                idle_start = time.monotonic()
                while time.monotonic() - idle_start < 10.0 or idle_ticks < 60:
                    time.sleep(0.1)
                    watch.tick("idle", budget_mib=2560)
                    idle_ticks += 1
            record["admission"] = {
                "budget_mib": 2560, "exclusive": exclusive, "clear": clear,
                "admit_points": len(rows), "idle_points": len(rows) + idle_ticks,
                "idle_peak_mib": watch.idle_peak, "ceiling_mib": watch.ceiling,
                "batch_idle": batch_idle, "cpu_window_ms": CPU_WINDOW_MS,
            }
            state["stage"] = "startup"
            host_box = {}

            def _create_host():
                try:
                    host_box["host"] = HostProcess(
                        Path(host_cfg["exe"]), Path(host_cfg["resources"]),
                        env, work, timeout)
                except Exception as exc:  # surfaced on the main thread
                    host_box["error"] = exc

            creator = threading.Thread(target=_create_host, daemon=True)
            creator.start()
            while creator.is_alive():
                watch.tick("startup")
                time.sleep(0.05)
            creator.join(timeout=2)
            if "error" in host_box:
                raise host_box["error"]
            host = host_box["host"]
            host_ref["host"] = host
            worker = threading.Thread(target=rpc_session, daemon=True)
            worker.start()
            empty_debug = {}
            empty = make_empty_checker(host_ref, job_handle, empty_debug)
            try:
                watch.follow(host.proc, lambda: state["stage"], 89)
            finally:
                if host.proc.poll() is None:
                    host.kill()
            worker.join(timeout=10)
            if worker.is_alive():
                host.kill()
                worker.join(timeout=2)
                raise RuntimeError("RPC worker did not finish")
            watch.drain(empty)
            watch.finish(empty)
        watch_ok = True
    except Stop as exc:
        record["watch_error"] = f"Stop: {exc}"
    except Exception as exc:
        record["watch_error"] = f"{type(exc).__name__}: {exc}"
    finally:
        if host_ref.get("host") is not None and host_ref["host"].proc.poll() is None:
            host_ref["host"].kill()
        if worker is not None:
            worker.join(timeout=3)
    watch_summary = parse_watch_log(watch_log)
    record["watch"] = watch_summary
    record["empty_debug"] = empty_debug if "empty_debug" in locals() else None
    if not watch_ok or not watch_summary.get("ok"):
        record["status"] = "error"
        record["error"] = record.get("watch_error") or f"QualityWatch not complete: {watch_summary}"
    if not record.get("vulkan_dispatch_sync"):
        record["status"] = "error"
        record["error"] = "missing vulkan dispatch: sync in host stderr"
    # Stage analysis runs only after the host is closed and watch.finish()
    # completed, so it never consumes the 89 s host watchdog budget.
    if probe and not expect_error and stage_enabled and record.get("status") == "ok":
        import raw03d_analyze as analyze
        analysis_started = time.monotonic()
        try:
            analysis = analyze.trace_run(stage)
            (work / "stage_analysis.json").write_text(
                json.dumps(analysis, indent=2), encoding="utf-8")
            record["stage_analysis"] = {
                "schema": analysis.get("schema"),
                "mode": analysis.get("mode"),
                "width": analysis.get("width"),
                "height": analysis.get("height"),
                "out16": analysis.get("out16"),
                "out16_per_channel": analysis.get("out16_per_channel"),
                "zero_origins": analysis.get("zero_origins"),
                "per_channel_origins": analysis.get("per_channel_origins"),
                "first_zero_stage": analysis.get("first_zero_stage"),
                "reversals": analysis.get("reversals"),
                "reversal_by_channel": analysis.get("reversal_by_channel"),
                "threshold": analysis.get("threshold"),
                "min_positive_linear_in_nonzero_out16": analysis.get("min_positive_linear_in_nonzero_out16"),
                "min_positive_convert_nonzero_out16": analysis.get("min_positive_convert_nonzero_out16"),
                "analytical_min_resolvable_input": analysis.get("analytical_min_resolvable_input"),
            }
            record["stage_analysis_ms"] = round((time.monotonic() - analysis_started) * 1000.0, 2)
        except Exception as exc:
            record["status"] = "error"
            record["error"] = f"stage analysis failed: {type(exc).__name__}: {exc}"
    (work / "run.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
    return record


def compare_plan_pairs(plan: dict, out_dir: Path) -> dict:
    """Compare control/probe zero arms and exact pixel pairs by pixel."""
    import raw03d_analyze as analyze
    out_dir = Path(out_dir)
    pairs = []
    for entry in list(plan.get("zero_pairs") or []) + list(plan.get("exact_pairs") or []):
        left_label = entry.get("control") or entry.get("left")
        right_label = entry.get("probe") or entry.get("right")
        kind = entry.get("kind", "zero_arm")
        result = analyze.compare_work_outputs(out_dir / left_label, out_dir / right_label)
        pairs.append({
            "kind": kind, "control": left_label, "probe": right_label,
            "fixture": entry.get("fixture"), "recipe": entry.get("recipe"),
            "expect_exact": bool(entry.get("expect_exact", True)),
            "exact": bool(result["exact"]),
            "files_compared": result["files_compared"],
            "total_differing_pixels": result["total_differing_pixels"],
            "total_differing_channels": result["total_differing_channels"],
            "surfaces": result["surfaces"],
        })
    ok = all((not p["expect_exact"]) or p["exact"] for p in pairs)
    return {"schema": "raw03d-pairs-v1", "ok": ok, "pairs": pairs}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--exe", type=Path)
    parser.add_argument("--resources", type=Path)
    parser.add_argument("--binding", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--label")
    parser.add_argument("--dng", type=Path)
    parser.add_argument("--op", default="orig")
    parser.add_argument("--adjustments", type=Path)
    parser.add_argument("--format", default="rgba16")
    parser.add_argument("--expect-error", action="store_true")
    parser.add_argument("--sequence", default="view",
                        help="comma-separated preview,proof,export sequence")
    parser.add_argument("--first-only", action="store_true")
    parser.add_argument("--stages", default=None)
    parser.add_argument("--chunk-rows", type=int, default=256)
    parser.add_argument("--film", action="store_true")
    parser.add_argument("--open-params", type=Path)
    parser.add_argument("--process-version", type=int, default=2)
    parser.add_argument("--bind-out", type=Path,
                        help="compute and write a build binding, then exit")
    parser.add_argument("--source-tree", type=Path)
    parser.add_argument("--timeout", type=float, default=90.0)
    args = parser.parse_args()
    if args.bind_out:
        if not args.exe or not args.resources:
            parser.error("--bind-out requires --exe and --resources")
        binding = compute_binding(args.exe, args.resources, args.source_tree)
        args.bind_out.parent.mkdir(parents=True, exist_ok=True)
        args.bind_out.write_text(json.dumps(binding, indent=2), encoding="utf-8")
        print(json.dumps({"binding": str(args.bind_out), "exe_sha256": binding["exe"]["sha256"],
                          "shader_sha256": binding["shader"]["sha256"],
                          "resources_files": binding["resources"]["files"]}))
        return 0
    if args.plan:
        plan = json.loads(args.plan.read_text(encoding="utf-8"))
        out_dir = Path(plan["out"])
        hosts = {}
        for name, cfg in plan["hosts"].items():
            hosts[name] = dict(cfg, name=name)
        gate_run = os.environ.get("ORCA_EXPERIMENT_ACTIVE", "")
        if not plan.get("skip_preflight"):
            preflight(out_dir, plan.get("preflight", {}))
        _, _, _, owns_gate, guard = _monitor_modules()
        active_path = Path.home() / ".agents" / "orca-experiments" / "active.json"
        if not owns_gate(active_path):
            raise RuntimeError("not a direct measure child of experiment_gate.py")
        job_handle = guard.attach_private_job()
        bindings = {}
        for name, cfg in hosts.items():
            bindings[name] = verify_binding(cfg)
        results = []
        aborted = False
        for index, run in enumerate(plan["runs"]):
            if not owns_gate(active_path):
                raise RuntimeError("gate ownership lost before run")
            clear = bool(guard.clear_of_known_jobs())
            if not clear:
                raise RuntimeError("known task process present before admission")
            record = run_one(run, hosts, out_dir, gate_run, args.timeout,
                             exclusive=True, clear=clear, job_handle=job_handle,
                             batch_idle=(index == 0))
            results.append(record)
            if (record.get("status") not in ("ok", "expected_error")
                    or not (record.get("watch") or {}).get("ok")):
                aborted = True
                break
        after = {name: verify_binding(cfg) for name, cfg in hosts.items()}
        if aborted:
            pairs = {"schema": "raw03d-pairs-v1", "ok": False, "pairs": [],
                     "skipped": "aborted"}
        else:
            pairs = compare_plan_pairs(plan, out_dir)
        summary = {
            "schema": "raw03d-batch-v1",
            "gate_run": gate_run,
            "finished_utc": datetime.now(timezone.utc).isoformat(),
            "schedule": SYNC_SCHEDULE, "cpu_window_ms": CPU_WINDOW_MS,
            "bindings": bindings, "bindings_after": after,
            "aborted": aborted,
            "runs": [{"label": r["label"], "status": r["status"], "host": r["host"],
                      "op": r["op"], "first_only": r.get("first_only"),
                      "stage": r.get("stage"), "error": r.get("error"),
                      "watch_ok": (r.get("watch") or {}).get("ok"),
                      "watch_flags": (r.get("watch") or {}).get("flags"),
                      "idle_points": (r.get("admission") or {}).get("idle_points"),
                      "vulkan_dispatch_sync": r.get("vulkan_dispatch_sync"),
                      "first_request_full": r.get("first_request_full"),
                      "stage_analysis_ms": r.get("stage_analysis_ms"),
                      "stage_analysis": r.get("stage_analysis"),
                      "stage_files": r.get("stage_files")}
                     for r in results],
            "pairs": pairs,
            "zero_arm_exact": pairs["ok"],
            "vulkan_dispatch_sync_all": all(r.get("vulkan_dispatch_sync") is True for r in results),
            "ok": (not aborted) and pairs["ok"] and
                  all(r.get("vulkan_dispatch_sync") is True for r in results) and all(
                r["status"] in ("ok", "expected_error") for r in results),
        }
        (out_dir / "batch.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print(json.dumps({"out": str(out_dir), "ok": summary["ok"],
                          "runs": len(results), "aborted": aborted,
                          "statuses": summary["runs"]}, ensure_ascii=True))
        return 0 if summary["ok"] else 1
    if not (args.exe and args.resources and args.binding and args.out and args.label and args.dng):
        parser.error("provide --plan or --exe/--resources/--binding/--out/--label/--dng")
    out_dir = args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    gate_run = os.environ.get("ORCA_EXPERIMENT_ACTIVE", "")
    preflight(out_dir, {})
    _, _, _, owns_gate, guard = _monitor_modules()
    active_path = Path.home() / ".agents" / "orca-experiments" / "active.json"
    if not owns_gate(active_path):
        raise RuntimeError("not a direct measure child of experiment_gate.py")
    job_handle = guard.attach_private_job()
    cfg = {"name": "probe" if args.op != "orig" else "baseline", "exe": str(args.exe),
           "resources": str(args.resources), "binding": str(args.binding)}
    verify_binding(cfg)
    adjustments = {}
    if args.adjustments:
        adjustments = json.loads(args.adjustments.read_text(encoding="utf-8"))
    if args.stages is not None:
        stages = [s.strip() for s in args.stages.split(",") if s.strip()]
    elif args.film:
        stages = ["film_in", "film_negative", "linear_in", "grade", "convert", "out16"]
    else:
        stages = ["linear_in", "grade", "convert", "out16"]
    open_params = {}
    if args.open_params:
        open_params = json.loads(args.open_params.read_text(encoding="utf-8"))
    run = {"label": args.label, "host": cfg["name"], "op": args.op,
           "dng": str(args.dng), "adjustments": adjustments,
           "format": args.format, "expect_error": args.expect_error,
           "sequence": [s.strip() for s in args.sequence.split(",") if s.strip()],
           "first_only": bool(args.first_only), "stages": stages,
           "chunk_rows": int(args.chunk_rows), "no_film": not bool(args.film),
           "open_params": open_params, "process_version": int(args.process_version)}
    record = run_one(run, {cfg["name"]: cfg}, out_dir, gate_run, args.timeout,
                     exclusive=True, clear=bool(guard.clear_of_known_jobs()),
                     job_handle=job_handle, batch_idle=True)
    verify_binding(cfg)
    print(json.dumps({"label": record["label"], "status": record["status"],
                      "error": record.get("error")}, ensure_ascii=True))
    return 0 if record["status"] in ("ok", "expected_error") else 1


if __name__ == "__main__":
    sys.exit(main())
