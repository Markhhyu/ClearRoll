"""Bounded Windows background observation. Only anonymous per-node aggregates leave memory."""
from collections import defaultdict
import math
import os
import re
import time
from statistics import median
from unittest.mock import patch

from ladder import check

ENGINE = re.compile(r"pid_(\d+)_luid_0x([\da-f]+)_0x([\da-f]+)_phys_(\d+)_eng_(\d+)_engtype_(\w+)", re.I)
TYPES = ("3d","compute","copy","videodecode","videoencode","videoprocessing","other")
GROUPS = ("desktop","browser","shell","study","other")
COUNTERS = {"use": r"\GPU Engine(*)\Utilization Percentage", "ticks": r"\GPU Engine(*)\Running Time"}
ORDER = "ABBABAAB"


def category(pid):
    """Classify in memory only, without inspecting command lines or opening process handles."""
    import ctypes as c
    from ctypes import wintypes
    k = c.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    h = c.c_void_p(k.CreateToolhelp32Snapshot(2,0))
    check(h.value != c.c_void_p(-1).value and c.sizeof(h)==8, "snapshot")
    try:
        entry = c.create_string_buffer(568)
        c.c_uint32.from_buffer(entry).value = 568
        check(k.Process32FirstW(h, entry), "first")
        while True:
            if c.c_uint32.from_buffer(entry, 8).value == pid:
                name = c.wstring_at(c.addressof(entry)+44).lower()
                if pid == os.getpid() or name == "nvidia-smi.exe":
                    return "study"
                if name == "dwm.exe":
                    return "desktop"
                if name in ("chrome.exe","msedge.exe","firefox.exe","msedgewebview2.exe"):
                    return "browser"
                if name in ("explorer.exe","shellexperiencehost.exe"):
                    return "shell"
                return "other"
            if not k.Process32NextW(h, entry):
                check(c.get_last_error()==18, "enumerate")
                return "other"
    finally:
        check(k.CloseHandle(h), "close")


def join(values, adapter):
    out = {}
    for key, value in values.items():
        m = ENGINE.fullmatch(key)
        check(m is not None, "engine format")
        if (int(m[2],16)<<32 | int(m[3],16)) != adapter:
            continue
        kind = m[6].lower()
        kind = next((t for t in TYPES[:-1] if kind.startswith(t)), "other")
        ident = (int(m[4]), int(m[5]), kind, int(m[1]))
        check(ident not in out and ident[0]==0, "node")
        check(value is None or math.isfinite(value) and value>=0, "reading")
        out[ident] = value
    check(out, "adapter")
    return out


def summarize(use, ticks, previous, seconds, classify):
    check(.5 <= seconds <= 2, "window")
    nodes, rates = defaultdict(float), defaultdict(float)
    kinds, missing = {}, 0
    for key in use.keys() | ticks.keys() | previous.keys():
        phys, node, kind, pid = key
        check(kinds.setdefault(node,kind)==kind, "alias")
        u,t,p = use.get(key),ticks.get(key),previous.get(key)
        check(t is None or p is None or t >= p, "negative delta")
        if u is None or t is None or p is None:
            missing += 1
            continue
        nodes[node] += u
        rates[node] += (t-p)/100000/seconds
    check(nodes, "no pairs")
    top = max(nodes, key=lambda n:(nodes[n],-n))
    eligible = [(u,k[3]) for k,u in use.items() if k[1]==top and u is not None and
                ticks.get(k) is not None and previous.get(k) is not None and ticks[k]>=previous[k]]
    peak, pid = max(eligible)
    return dict(kind=kinds[top], busy=nodes[top], delta=rates[top], largest=peak,
                unique=sum(nodes[n]==nodes[top] for n in nodes)==1,
                group=classify(pid) if peak else "other", unmatched=missing,
                byType=[max((nodes[n] for n in nodes if kinds[n]==t),default=0) for t in TYPES])


def observe(dev, adapter, root, base, tm, meter, sensors, emit):
    start = time.perf_counter()
    for block, role in enumerate(ORDER):
        setup = time.perf_counter()
        tm.exclusive()
        q = None
        if role=="B":
            with patch.object(meter,"_ALL_COUNTERS",COUNTERS):
                q = meter._PdhQuery(meter._load_observe())
        def sample(key):
            data,err = q.read_array(key)
            check(not err, "pdh array")
            return join(data, adapter)
        try:
            if q:
                check(not q.error and not q.errors and not q.prime_error and set(q.counters)==set(COUNTERS) and not q.collect(), "pdh setup")
                prev = time.perf_counter()
                old = sample("ticks")
            warm = time.perf_counter()-setup
            for i in range(6):
                target = time.perf_counter()+1
                check(target-start < 120 and not base.stop.exists() and not (root.parent/"STOP").exists(), "deadline")
                time.sleep(.40)
                begin = time.perf_counter()
                cpu = time.thread_time_ns()
                free,busy,temp,ac,disk,clear,host = base.admission.observe(dev,base.stop,tm)()
                at = time.perf_counter()
                check(4507<=free<=8192 and 0<=busy<=100 and 0<=host<=100 and 0<temp<85 and ac and disk and clear, "safety")
                _,mhz,mw,_ = sensors(dev,root,1)
                extra = None
                if q:
                    check(not q.collect(),"pdh")
                    now = time.perf_counter()
                    ticks = sample("ticks")
                    extra = summarize(sample("use"),ticks,old,now-prev,category)
                    extra.update(interval=now-prev, skew=now-at)
                    old,prev = ticks,now
                end = time.perf_counter()
                check(end-start < 120 and not base.stop.exists() and not (root.parent/"STOP").exists(), "limit")
                emit(dict(block=block, index=i, role=role, free=free, gpu=busy, cpu=host,
                          temp=temp, mhz=mhz, mw=mw, stamp=at-start, panel=extra, warm=warm,
                          wall=(end-begin)*1000, thread=(time.thread_time_ns()-cpu)/1e6))
                time.sleep(max(0,target-end))
        finally:
            if q:
                q.close()
