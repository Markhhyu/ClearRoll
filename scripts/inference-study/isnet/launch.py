"""One isolated Windows process. No ORT bindings or external Python packages."""
import ctypes as c
import json
import os
from pathlib import Path
import subprocess
import sys
import time

k = c.WinDLL("kernel32", use_last_error=True)
k.CreateJobObjectW.restype = c.c_void_p
k.GetCurrentProcess.restype = c.c_void_p
MiB = 1 << 20


def checked(ok):
    if not ok:
        raise c.WinError(c.get_last_error())


def contain():
    # Put this launcher in a non-inheritable, kill-on-close job before spawning.
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION on Windows x64, LimitFlags at byte 16.
    if c.sizeof(c.c_void_p) != 8:
        raise RuntimeError("requires x64 Python")
    job = c.c_void_p(k.CreateJobObjectW(None, None))
    checked(job.value)
    info = (c.c_uint32 * 36)()
    info[4] = 0x2000
    checked(k.SetInformationJobObject(job, 9, info, c.sizeof(info)))
    checked(k.AssignProcessToJobObject(job, c.c_void_p(k.GetCurrentProcess())))
    # The OS closes the last handle on launcher exit, including abnormal exit.


def sample(process):
    handle = c.c_void_p(process._handle)
    idle, kernel, user = [c.c_uint64() for _ in range(3)]
    checked(k.GetSystemTimes(c.byref(idle), c.byref(kernel), c.byref(user)))
    times = (c.c_uint64 * 4)()
    checked(k.GetProcessTimes(handle, *(c.byref(times, i * 8) for i in range(4))))
    memory = (c.c_uint64 * 10)()  # PROCESS_MEMORY_COUNTERS x64
    checked(c.windll.psapi.GetProcessMemoryInfo(handle, memory, c.sizeof(memory)))
    power = (c.c_ubyte * 12)()
    ac = power[0] if k.GetSystemPowerStatus(power) else 255
    freq = (c.c_uint32 * (6 * os.cpu_count()))()
    mhz = None
    if c.windll.powrprof.CallNtPowerInformation(11, None, 0, freq, c.sizeof(freq)) == 0:
        mhz = round(sum(freq[2::6]) / os.cpu_count())
    return (time.perf_counter(), kernel.value + user.value, idle.value,
            times[2] + times[3], memory[1], mhz, ac)


def run(exe, ort, model, inputs, output, order, mode, arm):
    contain()
    work = Path(output)
    data = work / "data"
    data.mkdir()
    env = os.environ.copy()
    for key in ("CLEARROLL_TEST_DATA_DIR", "APPDATA", "LOCALAPPDATA",
                "WEBVIEW2_USER_DATA_FOLDER", "TEMP", "TMP"):
        dest = work / key
        dest.mkdir()
        env[key] = str(dest)
    for key in ("CLEARROLL_RETOUCH_CACHE_DIR", "CLEARROLL_ORT_DIR", "SPEKTRALAB_ORT_DIR",
                "CLEARROLL_SEGMENTATION_MODEL", "SPEKTRALAB_SEGMENTATION_MODEL",
                "CLEARROLL_ORT_EP", "SPEKTRALAB_ORT_EP"):
        env.pop(key, None)
    if env.get("CLEARROLL_ORT_OPT_LEVEL") not in (None, "", "basic"):
        raise RuntimeError("requires production BASIC")
    env["CLEARROLL_ORT_EP"] = "cpu"
    if arm != "A":
        env["CLEARROLL_ORT_THREADS"] = {"A24": "24", "B": "12"}[arm]
    rows = []
    with (work / "native.log").open("xb") as log:
        started = time.time_ns() // 1_000_000
        begin = time.perf_counter()
        child = subprocess.Popen([exe, ort, model, inputs, str(data), order, mode],
                                 cwd=work, env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            prev = sample(child)
            while child.poll() is None:
                try:
                    child.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    pass
                cur = sample(child)
                ms = round((cur[0] - begin) * 1000, 3)
                dt = cur[1] - prev[1]
                if dt > 0:
                    busy = 100 * (1 - (cur[2] - prev[2]) / dt)
                    own = 100 * (cur[3] - prev[3]) / dt
                    rows.append([ms, round(busy, 2), round(own, 2), cur[4], cur[5], cur[6]])
                if ms > 240000 or cur[4] > 6144 * MiB or log.tell() > 2 * MiB:
                    raise RuntimeError("process budget exceeded")
                if prev[6] == 0 or cur[6] == 0:
                    raise RuntimeError("AC lost")
                prev = cur
            if child.returncode:
                raise RuntimeError(f"probe exit {child.returncode}, see native.log")
        finally:
            elapsed = (time.perf_counter() - begin) * 1000
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)
            record = dict(startedAtMs=started, outerWallMs=elapsed, exitCode=child.returncode,
                          cpuMs=prev[3] / 10000 if rows else None, samples=rows)
            (work / "launch.json").write_text(json.dumps(record), encoding="utf-8")


if __name__ == "__main__":
    run(*sys.argv[1:])
