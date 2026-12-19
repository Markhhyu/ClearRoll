"""Windows x64. Local, single-owner sampling only. No sensor names in exports."""
import ctypes as c
import os
from pathlib import Path
import re
import sys
import time
import subprocess
from statistics import mean

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "state/tools"))
sys.path.insert(0, str(HERE.parent))
import group
import launch
import meter

MiB = 1 << 20
GPU = {"local": r"\GPU Process Memory(*)\Dedicated Usage",
       "shared": r"\GPU Process Memory(*)\Shared Usage",
       "engine": r"\GPU Engine(*)\Utilization Percentage",
       "ticks": r"\GPU Engine(*)\Running Time"}
INSTANCE = re.compile(r"pid_(\d+)_luid_0x([0-9a-f]+)_0x([0-9a-f]+)_", re.I)


def exclusive(*allowed):
    """Refuse concurrent study hosts. Never log process details."""
    kernel = launch.k
    kernel.CreateToolhelp32Snapshot.restype = c.c_void_p
    snap = c.c_void_p(kernel.CreateToolhelp32Snapshot(2, 0))
    launch.checked(snap.value != c.c_void_p(-1).value)
    try:
        # PROCESSENTRY32W, Windows x64. Only compare the executable basename.
        entry = c.create_string_buffer(568)
        c.c_uint32.from_buffer(entry).value = c.sizeof(entry)
        launch.checked(kernel.Process32FirstW(snap, entry))
        while True:
            pid = c.c_uint32.from_buffer(entry, 8).value
            if pid not in allowed and c.wstring_at(c.addressof(entry) + 44).lower() in {
                "clearroll-host.exe", "probe.exe", "cc1plus.exe", "spk_segment_bench.exe"
            }:
                raise RuntimeError("external-load")
            if not kernel.Process32NextW(snap, entry):
                launch.checked(c.get_last_error() == 18)
                break
    finally:
        kernel.CloseHandle(snap)


def env(root):
    clean = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC",
             "ProgramFiles", "ProgramFiles(x86)", "PROGRAMDATA", "ALLUSERSPROFILE",
             "COMMONPROGRAMFILES", "COMMONPROGRAMFILES(X86)", "PROGRAMW6432",
             "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "OS", "SESSIONNAME", "PATHEXT")
             if k in os.environ}
    clean["PATH"] = str(Path(os.environ["WINDIR"]) / "System32")
    for key in ("USERPROFILE", "HOME",
                "XDG_CACHE_HOME", "CLEARROLL_TEST_DATA_DIR", "WEBVIEW2_USER_DATA_FOLDER",
                "__GL_SHADER_DISK_CACHE_PATH"):
        clean[key] = str(root)
    # Preserve the profile hierarchy. Flattening these paths can stall D3D12 startup.
    for key, suffix in (("APPDATA", "AppData/Roaming"), ("LOCALAPPDATA", "AppData/Local"),
                        ("TEMP", "AppData/Local/Temp"), ("TMP", "AppData/Local/Temp")):
        path = root / suffix
        path.mkdir(parents=True, exist_ok=True)
        clean[key] = str(path)
    return dict(clean, SPEKTRAFILM_VULKAN_PIPELINE_CACHE="off", __GL_SHADER_DISK_CACHE="0")


def check_modules(process, ort, dml):
    """Check mapped files in a live x64 child after the host RPC returns."""
    psapi = c.windll.psapi
    h = c.c_void_p(process._handle)
    modules = (c.c_void_p * 2048)()
    needed = c.c_uint32()
    launch.checked(psapi.EnumProcessModules(h, modules, c.sizeof(modules), c.byref(needed)))
    if needed.value > c.sizeof(modules):
        raise RuntimeError("module-overflow")
    expected = {"onnxruntime.dll", "directml.dll"} if dml else {"onnxruntime.dll"}
    buf = c.create_unicode_buffer(32768)
    found = set()
    for address in modules[:needed.value // c.sizeof(c.c_void_p)]:
        size = psapi.GetModuleFileNameExW(h, c.c_void_p(address), buf, len(buf))
        launch.checked(0 < size < len(buf))
        path = Path(buf.value)
        name = path.name.lower()
        if name in ("onnxruntime.dll", "directml.dll"):
            if name in found or path.resolve(strict=True) != (ort / name).resolve(strict=True):
                raise RuntimeError("module-mismatch")
            found.add(name)
    if not expected.issubset(found):
        raise RuntimeError("missing-module")


def system_used():
    # MEMORYSTATUSEX. This is total physical usage including unrelated processes.
    data = (c.c_uint64 * 8)()
    data[0] = c.sizeof(data)
    launch.checked(c.windll.kernel32.GlobalMemoryStatusEx(data))
    return (data[1] - data[2]) // MiB


def readings(query, pids):
    """Keep raw LUID only long enough to join to a DXGI adapter locally."""
    result = {pid: {} for pid in pids}
    query.collect()
    for key in GPU:
        values, error = query.read_array(key)
        if error:
            continue
        for name, value in values.items():
            m = INSTANCE.match(name)
            if not m or int(m[1]) not in result or value is None or value < 0:
                continue
            adapter = (int(m[2], 16) << 32) | int(m[3], 16)
            record = result[int(m[1])].setdefault(adapter, {})
            if key in ("local", "shared"):
                value /= MiB
            if key == "ticks":
                value /= 10000  # GPU Engine running time, 100 ns units
            record[key] = record.get(key, 0) + value
    return result


class Monitor:
    def __init__(self):
        observe = meter._load_observe()
        self.perf = observe.PdhProcessorPerformance()
        old = meter._ALL_COUNTERS
        try:
            meter._ALL_COUNTERS = GPU
            self.query = meter._PdhQuery(observe)
        finally:
            meter._ALL_COUNTERS = old

    def close(self):
        self.perf.close()
        self.query.close()

    def wait(self, proc, started, stop, other=None, cancel=None):
        """Single foreground process plus an optional Vulkan competitor."""
        procs = [proc] if other is None else [proc, other]
        gpu = {p.pid: {} for p in procs}
        samples, busy, speeds = [], [], []
        peak = system_used()
        last = [launch.sample(p) for p in procs]
        self.perf.collect()
        interrupted = None
        while proc.poll() is None:
            now = time.perf_counter()
            if stop.exists() or now - started > 240:
                raise RuntimeError("stop-or-deadline")
            for pid, devices in readings(self.query, gpu).items():
                for adapter, values in devices.items():
                    stats = gpu[pid].setdefault(adapter, {})
                    for key, value in values.items():
                        stats[key] = max(stats.get(key, 0), value)
            if cancel and cancel() and proc.poll() is None:
                interrupted = time.perf_counter()
                proc.kill()
                proc.wait(timeout=5)
                break
            if now - last[0][0] >= 0.49:
                exclusive(*gpu)
                current = [launch.sample(p) for p in procs]
                _, total, idle, _, _, freq, ac = current[0]
                if ac != 1 or any(row[4] > 6144 * MiB for row in current):
                    raise RuntimeError("power-or-working-set")
                work = sum(a[3] - b[3] for a, b in zip(current, last))
                dt = total - last[0][1]
                if dt > 0:
                    busy.append(max(0, 100 * (dt - idle + last[0][2] - work) / dt))
                if len(busy) >= 10 and mean(busy[-10:]) >= 40:
                    raise RuntimeError("external-load")
                samples.append([(now - started) * 1000, self.perf.collect()["percentPerformance"]])
                if freq is not None:
                    speeds.append(freq)
                peak = max(peak, system_used())
                last = current
            try:
                proc.wait(timeout=0.083)
            except subprocess.TimeoutExpired:
                pass
        end = time.perf_counter()
        final = launch.sample(proc)
        if final[4] > 6144 * MiB or final[-1] != 1:
            raise RuntimeError("power-or-working-set")
        return dict(outer=(end - started) * 1000, peakMiB=final[4] / MiB,
                    cpuMs=final[3] / 10000, systemMiB=peak, gpu=list(gpu.values()),
                    state=group.classify(samples), samples=samples,
                    offloadMax=max((mean(busy[i:i + 10]) for i in range(len(busy) - 9)),
                                   default=None),
                    meanMHz=mean(speeds) if speeds else None,
                    cancelMs=None if interrupted is None else 1000 * (end - interrupted))
