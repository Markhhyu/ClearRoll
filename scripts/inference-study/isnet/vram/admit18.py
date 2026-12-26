"""Additional DIR-18 timing window and bounded, anonymous, same-adapter probes."""
from collections import defaultdict
from contextlib import contextmanager
import math
import re
import time
from unittest.mock import patch

from ladder import check
import load16
from test_dir09_oracle import number


NS = 10**9
MEMORY = re.compile(r"pid_(\d+)_luid_0x([\da-f]+)_0x([\da-f]+)_phys_(\d+)", re.I)
COUNTERS = dict(load16.COUNTERS, dedicated=r"\GPU Process Memory(*)\Dedicated Usage",
                shared=r"\GPU Process Memory(*)\Shared Usage")


def window(points, floor):
    number(floor, 4507, 8192, True)
    check(type(points) is list and 1 <= len(points) <= 181, "count")
    prev = None
    levels = []
    state = "pending"
    for row in points:
        check(type(row) is list and len(row)==9 and state=="pending", "record")
        stamp, free, gpu, temp, ac, disk, clear, cpu, held = row
        number(stamp,0 if prev is None else prev+NS,(prev or 0)+2*NS,True)
        prev = stamp
        number(free,0,8192,True)
        number(gpu,0,100,True)
        number(cpu,0,100)
        number(temp,0,150,True)
        check(all(type(x) is bool for x in (ac,disk,clear,held)), "status")
        if not (0 < temp < 85 and ac and disk and clear and held):
            state = "stopped"
            continue
        if free >= floor and gpu < 15 and cpu < 30:
            levels = (levels+[free])[-24:]
        else:
            levels = []
        if len(levels)==24 and stamp<=180*NS and max(levels)-min(levels)<=128:
            state = "eligible"
        elif stamp>=180*NS:
            state = "unadmitted"
    return state


def memory(items, adapter):
    out = {}
    for label,value in items.items():
        m = MEMORY.fullmatch(label)
        check(m is not None,"memory counter")
        if (int(m[2],16)<<32 | int(m[3],16)) != adapter:
            continue
        pid = int(m[1])
        check(pid not in out and int(m[4])==0,"duplicate")
        check(value is None or type(value) in (int,float) and math.isfinite(value)
              and 0 <= value <= 2**50 and int(value)==value,"bytes")
        out[pid] = value
    check(out,"mapping")
    return out


def panel(dedicated, shared, use, ticks, old, seconds, classify):
    """Sum process instances on each physical engine, then take maxima."""
    check(.01 <= seconds <= 10, "paired interval")
    names = load16.GROUPS
    size = len(names)
    groups = {p:names.index(classify(p)) for p in
              dedicated.keys() | shared.keys() | {k[3] for k in use}}
    memory_rows = [[0,0,0] for _ in names]
    missing = 0
    for p in dedicated.keys() | shared.keys():
        a,b = dedicated.get(p),shared.get(p)
        if a is None or b is None:
            missing += 1
            continue
        if a or b:
            slot = memory_rows[groups[p]]
            slot[0] += int(a)
            slot[1] += int(b)
            slot[2] += 1
    rates = defaultdict(lambda: [0.]*size)
    kinds = {}
    deltas = defaultdict(float)
    for key in use.keys() | ticks.keys() | old.keys():
        _,node,kind,p = key
        check(kinds.setdefault(node,kind)==kind,"alias")
        u,t,v = use.get(key),ticks.get(key),old.get(key)
        if u is None or t is None or v is None or t<v:
            missing += 1
            continue
        rates[node][groups[p]] += u
        deltas[node] += (t-v)/100000/seconds
    check(rates,"no engine")
    # Rates for each type and each group refer to the same winning physical node.
    engines = []
    for kind in load16.TYPES:
        nodes = [n for n in rates if kinds[n]==kind]
        if not nodes:
            engines.append(None)
            continue
        winner = max(nodes,key=lambda n:(sum(rates[n]),-n))
        engines.append([*[round(x,4) for x in rates[winner]],round(deltas[winner],4),
                        sum(sum(rates[n])==sum(rates[winner]) for n in nodes)])
    return dict(memory=memory_rows, engines=engines, missing=missing)


def categories(pids):
    """Take one transient snapshot per observation. Return only group codes."""
    import ctypes as c
    import os
    k = c.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = c.c_void_p
    h = c.c_void_p(k.CreateToolhelp32Snapshot(2,0))
    check(h.value != c.c_void_p(-1).value and c.sizeof(h)==8, "snapshot")
    groups = {}
    try:
        entry = c.create_string_buffer(568)
        c.c_uint32.from_buffer(entry).value = len(entry)
        check(k.Process32FirstW(h,entry),"enumerate")
        while True:
            pid = c.c_uint32.from_buffer(entry,8).value
            if pid in pids:
                name = c.wstring_at(c.addressof(entry)+44).lower()
                if pid==os.getpid() or name=="nvidia-smi.exe":
                    category = "study"
                elif name=="dwm.exe":
                    category = "desktop"
                elif name in ("chrome.exe","msedge.exe","firefox.exe","msedgewebview2.exe"):
                    category = "browser"
                elif name in ("explorer.exe","shellexperiencehost.exe"):
                    category = "shell"
                else:
                    category = "other"
                groups[pid] = category
            if not k.Process32NextW(h,entry):
                check(c.get_last_error()==18,"enumeration")
                return groups
    finally:
        check(k.CloseHandle(h),"snapshot close")


@contextmanager
def monitor(device, adapter, meter, sensors, log):
    """One query per bounded admission interval. Do not keep it across a launch."""
    import sampler16
    clock = time.perf_counter
    start = clock()
    with patch.object(meter,"_ALL_COUNTERS",COUNTERS):
        q = meter._PdhQuery(meter._load_observe())

    def read(key):
        values,error = q.read_array(key)
        check(not error,"array")
        if key in ("ticks","use"):
            return load16.join(values,adapter)
        return memory(values,adapter)

    try:
        check(not q.error and not q.errors and not q.prime_error and
              set(q.counters)==set(COUNTERS) and not q.collect(),"PDH")
        prev = clock()
        old = read("ticks")
        log.update(warmMs=1000*(clock()-start),samples=[])

        def sample(stage, observation):
            nonlocal prev, old
            begin,thread = clock(),time.thread_time_ns()
            free,busy,temp = sampler16.direct(device)
            at = clock()
            check(not q.collect(),"collect")
            now = clock()
            ticks = read("ticks")
            a,b,use = read("dedicated"),read("shared"),read("use")
            targets = a.keys() | b.keys() | {k[3] for k in use}
            groups = categories(targets)
            result = panel(a,b,use,ticks,old,now-prev,lambda pid:groups.get(pid,"other"))
            result["missing"] += len(targets-groups.keys())
            mhz,mw = sensors()
            result.update(stage=stage, stamp=at-start, interval=now-prev, skew=now-at,
                          free=free, gpu=busy, temp=temp, mhz=mhz, mw=mw,
                          source=list(observation),wallMs=1000*(clock()-begin),
                          threadMs=(time.thread_time_ns()-thread)/1e6)
            log["samples"].append(result)
            check(0 < temp < 85 and 1536<=free<=8192 and 0<=busy<=100,"hardware")
            check(mhz and mw and now-at<=.1 and result["wallMs"]<250,"probe")
            prev,old = now,ticks

        yield sample
    finally:
        before = clock()
        if q.query is not None and not q.closed:
            status = q.observe.PdhCloseQuery(q.query)
            q.query = None
            check(status==0,"query close")
        q.close()
        log.update(closeMs=1000*(clock()-before),closed=q.closed)


def compare(history, floor):
    """Replay a recorded axis without resampling or inventing extra points."""
    import test_oracle18 as oracle
    for n in range(1,len(history)+1):
        current = history[:n]
        state = window(current,floor)
        check(state==oracle.quiet(current,floor),"independent")
        if state!="pending":
            return state,n
    return "incomplete",len(history)


def screen(floor, collect, record, *, prefix=True):
    """Observe an uninterrupted quiet prefix, then fresh DIR-12 protection."""
    import screen12
    if prefix:
        rows = record["quiet"] = []
        start = time.monotonic_ns()
        while True:
            value = collect("quiet")
            rows.append([time.monotonic_ns()-start,*value])
            state = window(rows,floor)
            if state!="pending":
                break
            time.sleep(.55)
        if state!="eligible":
            return "quiet",state
    for phase in ("dense","handoff"):
        rows = record[phase] = []
        start = time.monotonic_ns()
        while True:
            value = collect(phase)
            rows.append([time.monotonic_ns()-start,*value])
            state = (screen12.quiet_cont1.dense(rows) if phase=="dense"
                     else screen12.transition(rows,floor)[0])
            if state!="pending":
                break
            time.sleep(.55 if phase=="dense" else 5)
        if state!="eligible":
            return phase,state
    return "handoff","eligible"


def instrument(parent, sampling, logs, safety):
    """Construct a guard which closes its extra query before starting the child."""
    import capture13

    class Guard(parent):
        def check(self):
            safety()
            super().check()
            self.record("regular", self.points[-1][1:])

        def stable(self):
            # Keep the two original 20-point loops intact. Close on any failure.
            log = {}
            logs.append(log)
            original = capture13.poll

            def poll(*args):
                original(*args)
                pair,seq,_,free,_ = self.extras["interim"][-1]
                safety()
                if seq%4==0 or abs(self.last-free)>128:
                    self.record("interim",[free])
                self.last = free

            self.session = sampling(self.device,log)
            self.record = self.session.__enter__()
            try:
                self.last = self.device.free()
                with patch.object(capture13,"poll",poll):
                    super().stable()
            except BaseException:
                self.close()
                raise

        def close(self):
            ctx = getattr(self,"session",None)
            if ctx is not None:
                self.session = None
                ctx.__exit__(None,None,None)

        def admit(self, floor):
            try:
                super().admit(floor)
            finally:
                self.close()
    return Guard
