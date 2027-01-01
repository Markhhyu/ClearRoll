"""Keep GPU observation cadence, use a longer window for Windows CPU accounting."""
import ctypes
from collections import deque
from contextlib import contextmanager
import subprocess
import time

from resource_watch import cpu_times


def percent(start, end):
    idle, total = (y-x for x, y in zip(start, end, strict=True))
    if not 0 <= idle <= total or total <= 0:
        raise OSError("invalid CPU interval")
    return 100 * (1 - idle/total)


@contextmanager
def sensor():
    # GetSystemTimes can regress over a single nvidia-smi call on this host.
    # Define each CPU sample on a >=300 ms window before collection. Always
    # take the most recent eligible start, never choose by the counter values.
    history = deque([(time.monotonic(), cpu_times())])
    time.sleep(.31)

    def read():
        raw = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=temperature.gpu,utilization.gpu,memory.used,memory.total",
             "--format=csv,noheader,nounits"],
            stderr=subprocess.DEVNULL, timeout=1, creationflags=subprocess.CREATE_NO_WINDOW)
        now = time.monotonic()
        end = cpu_times()
        history.append((now, end))
        while len(history) > 1 and now - history[1][0] >= .3:
            history.popleft()
        power = ctypes.create_string_buffer(12)
        if not .3 <= now - history[0][0] <= 1 or not ctypes.windll.kernel32.GetSystemPowerStatus(power):
            raise OSError("sensor")
        return raw.decode("ascii"), power.raw[0] == 1, percent(history[0][1], end)

    yield read
