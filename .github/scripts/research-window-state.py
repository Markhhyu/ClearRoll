"""Run only in the research job's private Xvfb session, with the real Tauri plugin."""

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def running(command, env):
    process = subprocess.Popen(command, env=env, start_new_session=True)
    try:
        yield process
    finally:
        # Also stop WebKit children on startup failures and timeouts.
        try:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=5)
        except ProcessLookupError:
            pass
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=5)


def wm(*args):
    return subprocess.check_output(["wmctrl", *args], text=True, timeout=5)


def manager_ready():
    # The X server can be ready before Openbox publishes its root properties.
    try:
        return "Openbox" in wm("-m")
    except subprocess.CalledProcessError:
        return False


def window_list():
    # Openbox can identify itself before it publishes _NET_CLIENT_LIST.
    # Let wait_for retry the read, never resize or close commands.
    try:
        return wm("-lpG")
    except subprocess.CalledProcessError as exc:
        if exc.returncode != 1:
            raise
        return ""


def wait_for(process, probe, label):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"process exited before {label}: {process.returncode}")
        if result := probe():
            return result
        time.sleep(0.2)
    raise TimeoutError(f"{label}: {window_list() or 'no X11 clients listed'}")


def window(pid, size=None):
    for line in window_list().splitlines():
        fields = line.split()
        if len(fields) < 7 or fields[2] != str(pid):
            continue
        actual = tuple(map(int, fields[5:7]))
        if actual == size or (size is None and actual[0] >= 1100 and actual[1] >= 680):
            return fields[0], actual


def close(app, handle):
    wm("-ic", handle)
    if app.wait(timeout=20) != 0:
        raise RuntimeError("desktop did not exit cleanly")


def check(exe, home):
    env = dict(os.environ, HOME=str(home), GDK_BACKEND="x11", GTK_CSD="0")
    for folder in ("CONFIG", "DATA", "CACHE", "STATE"):
        env[f"XDG_{folder}_HOME"] = str(home / folder)
    # The bridge intentionally disables the plugin we need to exercise.
    env.pop("CLEARROLL_TEST_BRIDGE", None)
    state = home / "CONFIG" / "app.clearroll.desktop" / ".window-state.json"
    with running(["openbox", "--sm-disable"], env) as manager:
        wait_for(manager, manager_ready, "window manager")
        with running([exe], env) as app:
            handle, initial = wait_for(app, lambda: window(app.pid), "first launch")
            target = (1280, 800) if initial != (1280, 800) else (1440, 900)
            wm("-ir", handle, "-e", f"0,-1,-1,{target[0]},{target[1]}")
            wait_for(app, lambda: window(app.pid, target), "resize")
            close(app, handle)

        saved = json.loads(state.read_text(encoding="utf8"))["main"]
        if (saved["width"], saved["height"]) != target:
            raise RuntimeError(f"unexpected persisted size: {saved}")
        with running([exe], env) as app:
            handle, restored = wait_for(app, lambda: window(app.pid, target), "restored window")
            close(app, handle)
        print(f"X11 main window: initial={initial}, saved={target}, restored={restored}")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="clearroll-window-") as root:
        check(Path(sys.argv[1]).resolve(strict=True), Path(root))
