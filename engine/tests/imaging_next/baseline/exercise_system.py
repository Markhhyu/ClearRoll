"""Win64 local-only telemetry. Keep process identifiers and names in memory."""

import ctypes as c
import subprocess
import time
from ctypes import wintypes as w

from raw_checks import Reject, check


class Entry(c.Structure):
    _fields_ = [
        ("size", w.DWORD),
        ("use", w.DWORD),
        ("pid", w.DWORD),
        ("heap", c.c_size_t),
        ("module", w.DWORD),
        ("threads", w.DWORD),
        ("parent", w.DWORD),
        ("priority", w.LONG),
        ("flags", w.DWORD),
        ("name", w.WCHAR * 260),
    ]


class Memory(c.Structure):
    _fields_ = [
        ("size", w.DWORD),
        ("faults", w.DWORD),
        ("peak", c.c_size_t),
        ("rss", c.c_size_t),
        ("pool", c.c_size_t * 6),
        ("private", c.c_size_t),
    ]


def tree(root):
    k = c.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = w.HANDLE
    handle = w.HANDLE(k.CreateToolhelp32Snapshot(2, 0))
    check(handle.value != w.HANDLE(-1).value, "snapshot")
    entries = {}
    try:
        e = Entry(size=c.sizeof(Entry))
        ok = k.Process32FirstW(handle, c.byref(e))
        check(ok, "process list")
        while ok:
            entries[e.pid] = (e.parent, e.name.lower())
            ok = k.Process32NextW(handle, c.byref(e))
    finally:
        k.CloseHandle(handle)
    pids = {root}
    while extra := {i for i, (p, _) in entries.items() if p in pids} - pids:
        pids.update(extra)
    return {pid: entries[pid][1] for pid in pids if pid in entries}


def counters(pid):
    k = c.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = w.HANDLE
    h = w.HANDLE(k.OpenProcess(0x410, False, pid))
    check(h.value, "process gone")
    try:
        memory = Memory(size=c.sizeof(Memory))
        count = w.DWORD()
        check(
            k.K32GetProcessMemoryInfo(h, c.byref(memory), memory.size), "private bytes"
        )
        check(k.GetProcessHandleCount(h, c.byref(count)), "handle count")
        gui = c.WinDLL("user32").GetGuiResources
        return memory.private, memory.rss, count.value, gui(h, 0) + gui(h, 1)
    finally:
        k.CloseHandle(h)


class Value(c.Structure):
    _fields_ = [("status", w.DWORD), ("bytes", c.c_int64)]


class Item(c.Structure):
    _fields_ = [("instance", w.LPWSTR), ("value", Value)]


def dedicated(pid):
    # WDDM dedicated usage is per process and adapter. nvidia-smi only
    # provides the adapter total on this configuration.
    pdh = c.WinDLL("pdh")
    query, handle = w.HANDLE(), w.HANDLE()
    check(not pdh.PdhOpenQueryW(None, 0, c.byref(query)), "PDH open")
    try:
        name = r"\GPU Process Memory(*)\Dedicated Usage"
        check(not pdh.PdhAddEnglishCounterW(query, name, 0, c.byref(handle)), "PDH add")
        check(not pdh.PdhCollectQueryData(query), "PDH collect")
        size, n = w.DWORD(), w.DWORD()
        read = pdh.PdhGetFormattedCounterArrayW
        read(handle, 0x400, c.byref(size), c.byref(n), None)
        check(0 < size.value < 16 * 1024**2, "PDH bytes")
        buf = c.create_string_buffer(size.value)
        check(not read(handle, 0x400, c.byref(size), c.byref(n), buf), "PDH read")
        rows = c.cast(buf, c.POINTER(Item))
        used = sum(
            rows[i].value.bytes
            for i in range(n.value)
            if rows[i].instance.startswith(f"pid_{pid}_")
            and rows[i].value.status in (0, 1)
        )
        check(used > 0, "PDH host")
        return used / 1048576
    finally:
        pdh.PdhCloseQuery(query)


class Monitor:
    def __init__(self, app):
        self.app, self.host = app, None
        self.seen = set()
        self.start = time.monotonic()

    def sample(self, checkpoint=False):
        processes = tree(self.app)
        check(processes.get(self.app) == "clearroll.exe", "app")
        hosts = [p for p, name in processes.items() if name == "clearroll-host.exe"]
        check(len(hosts) == 1 and self.host in (None, hosts[0]), "host continuity")
        self.host = hosts[0]
        self.seen.update(processes)
        web = [p for p, name in processes.items() if name == "msedgewebview2.exe"]
        check(len(web) >= 2, "WebView tree")
        row = {
            "wall_s": round(time.monotonic() - self.start, 3),
            "webview_count": len(web),
        }
        for key, group in (("desktop", [self.app]), ("host", hosts), ("webview2", web)):
            mem, rss, handles, gui = map(
                sum, zip(*(counters(p) for p in group), strict=True)
            )
            row.update(
                {
                    key + "_private_mib": mem / 1048576,
                    key + "_rss_mib": rss / 1048576,
                    key + "_handles": handles,
                    key + "_gdi_user": gui,
                }
            )
        if checkpoint:
            try:
                row["host_vram_mib"] = dedicated(self.host)
            except (OSError, ValueError):
                raise Reject("host counter query", partial_sample=dict(
                    row, through=time.monotonic() - self.start
                )) from None
        try:
            return self.adapter(row)
        except Reject:
            raise
        except (OSError, subprocess.SubprocessError, ValueError):
            raise Reject("adapter query", partial_sample=dict(
                row, through=time.monotonic() - self.start
            )) from None

    def adapter(self, row):
        values = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=memory.used,memory.total,temperature.gpu,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=4,
        )
        used, total, temp, load = map(int, values.split(b","))
        if not (total > 0 and 0 <= used <= total and 0 <= temp <= 150 and 0 <= load <= 100):
            raise ValueError("adapter counters")
        row.update(
            adapter_vram_pct=100 * used / total, gpu_temp_max_c=temp, gpu_load=load
        )
        check(
            100 * used <= 85 * total and temp < 85,
            "adapter",
            used=used,
            total=total,
            temp=temp,
            failed_sample=dict(row, through=time.monotonic() - self.start),
        )
        return row


def pointer(data):
    """A trusted down, reversed drag and release on this app's WebView only."""
    ui = c.WinDLL("user32", use_last_error=True)
    ui.SetThreadDpiAwarenessContext(w.HANDLE(-4))
    targets = []
    callback = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)

    @callback
    def child(hwnd, _):
        name = c.create_unicode_buffer(128)
        ui.GetClassNameW(w.HWND(hwnd), name, 128)
        if name.value == "Chrome_RenderWidgetHostHWND" and ui.IsWindowVisible(
            w.HWND(hwnd)
        ):
            targets.append(hwnd)
        return True

    @callback
    def top(hwnd, _):
        pid = w.DWORD()
        ui.GetWindowThreadProcessId(w.HWND(hwnd), c.byref(pid))
        if pid.value == data["pid"]:
            ui.EnumChildWindows(w.HWND(hwnd), child, 0)
        return True

    ui.EnumWindows(top, 0)
    check(len(targets) == 1, "render child", count=len(targets))
    target, area = w.HWND(targets[0]), w.RECT()
    check(ui.GetClientRect(target, c.byref(area)), "client")
    r = data["rect"]
    start = time.perf_counter()
    for i in range(81):
        t = max(0, min(1, (i - 1) / 78))
        x = (0.23 + 1.2 * t) if t < 0.5 else (0.83 - (t - 0.5) * 0.38)
        if data["reverse"]:
            x = 1 - x
        px = round((r["x"] + r["width"] * x) * area.right / data["width"])
        py = round((r["y"] + r["height"] / 2) * area.bottom / data["height"])
        check(0 < px < area.right and 0 < py < area.bottom, "pointer bounds")
        msg = {1: 0x201, 80: 0x202}.get(i, 0x200)
        check(ui.PostMessageW(target, msg, int(0 < i < 80), px | (py << 16)), "mouse")
        time.sleep(max(0, start + (i + 1) * 0.012 - time.perf_counter()))
