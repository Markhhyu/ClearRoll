"""Windows-only owner of a fresh test process. No system-wide process control."""
import ctypes as ct
from ctypes import wintypes as w
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import psutil


def own_job():
    # Assign this helper first, so its descendants enter the same kill-on-close job.
    k = ct.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = w.HANDLE
    job = k.CreateJobObjectW(None, None)
    if not job:
        raise ct.WinError(ct.get_last_error())
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION on Windows x64. LimitFlags is at 16.
    info = ct.create_string_buffer(144)
    w.DWORD.from_buffer(info, 16).value = 0x2000
    if ct.sizeof(w.HANDLE) != 8 or not k.SetInformationJobObject(
            w.HANDLE(job), 9, ct.byref(info), len(info)):
        raise ct.WinError(ct.get_last_error())
    if not k.AssignProcessToJobObject(w.HANDLE(job), w.HANDLE(-1)):
        raise ct.WinError(ct.get_last_error())


def members(app):
    return [app, *app.children(recursive=True)]


def require_quiet(owned=()):
    conflict = {"rustc.exe", "ninja.exe", "cc1plus.exe", "cc1.exe", "cmake.exe",
                "cl.exe", "cargo.exe", "clearroll.exe", "clearroll-host.exe"}
    others = {p.info["name"].lower() for p in psutil.process_iter(["name"])
              if p.pid not in owned and p.info["name"] and p.info["name"].lower() in conflict}
    if others:
        raise RuntimeError(f"busy desktop or compiler {sorted(others)}")


def snapshots(app):
    rows = {}
    for p in members(app):
        try:
            with p.oneshot():
                cpu, mem, io = p.cpu_times(), p.memory_info(), p.io_counters()
                name = p.name().lower()
                role = "app" if p.pid == app.pid else "host" if "clearroll-host" in name else "other"
                if "msedgewebview2" in name:
                    role = "renderer" if "--type=renderer" in p.cmdline() else "webview"
                rows[str(p.pid)] = dict(role=role, cpuMs=1000 * (cpu.user + cpu.system),
                                        rss=mem.rss, private=mem.private, readBytes=io.read_bytes)
        except psutil.NoSuchProcess:
            continue
    return rows


def launch():
    exe, profile, port = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
    if not (profile / ".synthetic").is_file() or not profile.is_absolute():
        raise ValueError("missing test profile")
    env = os.environ.copy()
    for key in list(env):
        if key.startswith(("CLEARROLL_", "SPEKTRALAB_", "WEBVIEW2_", "SPEKTRAFILM_")):
            del env[key]
    for key, leaf in dict(APPDATA="roaming", LOCALAPPDATA="local", CLEARROLL_TEST_DATA_DIR="app",
                          WEBVIEW2_USER_DATA_FOLDER="webview", TEMP="tmp", TMP="tmp").items():
        sub = profile / leaf
        sub.mkdir(exist_ok=True)
        env[key] = str(sub)
    env.update(CLEARROLL_HOST_DIR=str(Path(sys.argv[4]).resolve()), CLEARROLL_TEST_BRIDGE="1",
               WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=f"--remote-debugging-port={port} "
               "--disable-background-timer-throttling --disable-renderer-backgrounding "
               '--disable-backgrounding-occluded-windows --host-resolver-rules="MAP api.github.com ~NOTFOUND"')
    require_quiet()
    own_job()
    timeout = threading.Timer(900, os._exit, [124])
    timeout.daemon = True
    timeout.start()
    with (profile / "native.log").open("wb") as log:
        child = subprocess.Popen([str(exe)], cwd=exe.parent, env=env, stdin=subprocess.DEVNULL,
                                 stdout=log, stderr=log)
        app = psutil.Process(child.pid)
        deadline = time.monotonic() + 90
        while child.poll() is None and time.monotonic() < deadline:
            # Only expose the debugging endpoint if it belongs to this app's own WebView.
            for p in app.children(recursive=True):
                try:
                    if "msedgewebview2" not in p.name().lower():
                        continue
                    if any(c.status == "LISTEN" and c.laddr.port == port and c.laddr.ip == "127.0.0.1"
                           for c in p.net_connections(kind="tcp4")):
                        return serve(child, app)
                except psutil.NoSuchProcess:
                    continue
            time.sleep(.15)
        raise RuntimeError(f"owned WebView did not start, exit {child.poll()}")


def serve(child, app):
    print('{"owned":true}', flush=True)
    for line in sys.stdin:
        if line.strip() == "exit":
            code = child.wait(timeout=20)
            require_quiet({p.pid for p in psutil.Process().children(recursive=True)})
            print(json.dumps(dict(code=code)), flush=True)
            return
        if line.strip() != "sample":
            raise ValueError("bad request")
        print(json.dumps(snapshots(app)), flush=True)


if __name__ == "__main__":
    launch()
