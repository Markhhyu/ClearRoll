"""R-05 Windows x64 counters. Keep instance names and unrelated PIDs out of logs."""
import ctypes as c
from pathlib import Path
import re
import sys
import time
from uuid import UUID

from cell import check
from cross_cell import load, save

ISNET = Path(__file__).resolve().parents[1] / "inference-study/isnet"
sys.path.insert(0, str(ISNET / "state/tools"))
import meter
sys.path.pop(0)

MIB = 1 << 20
COUNTERS = {"dedicated": r"\GPU Process Memory(*)\Dedicated Usage",
            "shared": r"\GPU Process Memory(*)\Shared Usage",
            "card": r"\GPU Adapter Memory(*)\Dedicated Usage"}
INSTANCE = re.compile(r"(?:pid_(\d+)_)?luid_0x([a-f0-9]+)_0x([a-f0-9]+)_phys_(\d+)", re.I)


def process_key(handle):
    times = (c.c_uint64 * 4)()
    check(c.windll.kernel32.GetProcessTimes(c.c_void_p(int(handle)),
          *(c.byref(times, n * 8) for n in range(4))), "process_clock")
    return times[0]


def identify(here, proc):
    target = dict(pid=proc.pid, birth=process_key(proc._handle), ready=time.monotonic())
    save(here / "target.tmp", target)
    (here / "target.tmp").rename(here / "target.json")
    return target


def cuda(device):
    """Join the sole NVIDIA UUID to a single Windows node. Never guess an index."""
    driver = c.WinDLL("nvcuda.dll")

    def call(name, *args):
        check(getattr(driver, "cu" + name)(*args) == 0, "cuda_" + name)

    call("Init", 0)
    count, dev, mask = c.c_int(), c.c_int(), c.c_uint()
    call("DeviceGetCount", c.byref(count))
    check(count.value == 1, "adapter_count")
    call("DeviceGet", c.byref(dev), 0)
    luid, uuid = c.c_uint64(), (c.c_ubyte * 16)()
    call("DeviceGetUuid", uuid, dev)
    call("DeviceGetLuid", c.byref(luid), c.byref(mask), dev)
    check(device.split(",")[-1].strip().lower() == "gpu-" + str(UUID(bytes=bytes(uuid))),
          "adapter_uuid")
    check(luid.value and mask.value == 1, "node")
    return call, dev, luid.value


def select(values, luid, processes):
    result = {}
    for name, value in values.items():
        m = INSTANCE.fullmatch(name)
        check(m and bool(m[1]) == processes, "counter_layout")
        if (int(m[2], 16) << 32 | int(m[3], 16)) != luid:
            continue
        key = int(m[1]) if processes else 0
        check(int(m[4]) == 0 and key not in result, "counter_node")
        check(type(value) in (float, int) and 0 <= value < 2**53, "counter_value")
        result[key] = value / MIB
    check(result, "counter_empty")
    return result


class Accounts:
    def __init__(self, luid):
        self.luid = luid
        # Use the repository's existing reader in this dedicated, single-threaded setup.
        original = meter._ALL_COUNTERS
        try:
            meter._ALL_COUNTERS = COUNTERS
            self.query = meter._PdhQuery(meter._load_observe())
        finally:
            meter._ALL_COUNTERS = original
        check(set(self.query.counters) == set(COUNTERS), "pdh_counters")

    def collect(self):
        start = time.monotonic()
        check(self.query.collect() is None, "pdh_sample")
        result = {}
        for key in COUNTERS:
            values, error = self.query.read_array(key)
            check(not error, "pdh_" + key)
            result[key] = select(values, self.luid, key != "card")
        check(result["dedicated"].keys() == result["shared"].keys(), "pdh_pid_sets")
        return start, time.monotonic(), result

    def close(self):
        self.query.close()


def live(identity):
    if not identity:
        return False
    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = c.c_void_p
    # Query only the two processes created for this trial.
    handle = kernel.OpenProcess(0x101000, False, identity["pid"])
    if not handle:
        check(c.get_last_error() == 87, "process_unavailable")
        return False
    try:
        check(process_key(handle) == identity["birth"], "pid_reuse")
        result = kernel.WaitForSingleObject(c.c_void_p(handle), 0)
        check(result in (0, 258), "process_state")
        return result == 258
    finally:
        kernel.CloseHandle(c.c_void_p(handle))


class Scope:
    """Bracket the two sequential sensors. Anonymous background series are not additive."""
    def __init__(self, accounts, folder):
        self.accounts, self.folder = accounts, folder
        self.worker = self.target = None
        self.slots = {}

    def read(self, sensor):
        if not self.target and (self.folder / "target.json").exists():
            self.target = load(self.folder / "target.json")
        roles = dict(worker=self.worker, target=self.target)
        before = {k: live(v) for k, v in roles.items()}
        start = time.monotonic()
        result = sensor()
        pdh, end, data = self.accounts.collect()
        check(0 <= end - start < 1, "sensor_window")
        row = dict(start=start, pdh=pdh, end=end, adapter=data["card"][0])
        local, shared = data["dedicated"], data["shared"]
        for name, key in roles.items():
            pid = key["pid"] if key else None
            row[name] = dict(before=before[name], after=live(key), known=key is not None,
                             dedicated=local.get(pid), shared=shared.get(pid))
        # Never persist arbitrary process names or PIDs. A slot is only a within-trial
        # observation, not a lifetime identity, and may refer to shared allocations.
        omit = {key["pid"] for key in roles.values() if key}
        row["other"] = {str(self.slots.setdefault(pid, len(self.slots))): value
                        for pid, value in local.items() if pid not in omit}
        self.row = row
        return result
