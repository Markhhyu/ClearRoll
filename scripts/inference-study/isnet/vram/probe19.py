"""Bounded same-adapter admission observation. Keep only anonymous categories."""
from collections import defaultdict
from contextlib import contextmanager
import time
from unittest.mock import patch
import re

import admit18
import load16
from ladder import check

COUNTERS = admit18.COUNTERS
NAMES = ("desktop","browser","webview","shell","study","workspace","development",
         "communication","media","imaging","games","graphics","system","application","unknown")
PARENTS = (0,1,1,2,3,4,4,4,4,4,4,4,4,4,4)


def group(name, own=False):
    if own or name=="nvidia-smi.exe":
        return 4
    base = name.removesuffix(".exe")
    for idx, choices in enumerate((
        "dwm", "chrome msedge firefox", "msedgewebview2",
        "explorer shellexperiencehost", "", "orca",
        "code code-insiders devenv idea64 pycharm64 codex cursor windowsterminal",
        "wechat weixin weixinapp wechatapp teams ms-teams discord qq telegram slack lark feishu",
        "vlc mpv spotify cloudmusic bilibili douyin obs64 obs32 potplayermini64",
        "clearroll clearroll-host photoshop lightroom lightroomclassic captureone resolve",
        "steam steamwebhelper epicgameslauncher gamebar xboxpcapp",
        "nvcontainer nvidiaoverlay nvsphelper64 nvidiaoverlay64",
        "system lockapp searchhost startmenuexperiencehost textinputhost widgetservice widgets svchost"
    )):
        if base in choices.split() or (idx==11 and base.startswith("nvidia ")):
            return idx
    return 13


def array(query,key,log):
    """Reuse the collected snapshot. Never call collect() in a retry."""
    values,error = query.read_array(key)
    if error and ("buffer resize limit" in error or "empty buffer" in error):
        log["retries"] += 1
        values,error = query.read_array(key)
    if error:
        code = re.search(r"PDH_STATUS (0x[0-9a-fA-F]{8})",error)
        log["fault"] = [key, code[1] if code else
                        ("resize" if "buffer" in error else "unavailable")]
        raise ValueError("counter array")
    return values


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
                groups[pid] = group(name, pid==os.getpid())
            if not k.Process32NextW(h,entry):
                check(c.get_last_error()==18,"enumeration")
                return groups
    finally:
        check(k.CloseHandle(h),"snapshot close")


def panel(dedicated, shared, use, ticks, old, seconds, classify):
    """Sum process instances on each physical engine, then take maxima."""
    check(.01 <= seconds <= 10, "paired interval")
    names = NAMES
    size = len(names)
    groups = {p:classify(p) for p in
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
    invalid = sum(max(sum(rates[n]),deltas[n])>100 for n in rates)
    detail = dict(detail=memory_rows,detailEngines=[row[:size] if row else None for row in engines],
                  invalidNodes=invalid)
    parents = [[0,0,0] for _ in load16.GROUPS]
    for j,row in zip(PARENTS,memory_rows,strict=True):
        for k,x in enumerate(row):
            parents[j][k] += x
    out = []
    for row in engines:
        if row is None:
            out.append(None)
            continue
        out.append([round(sum(row[i] for i,p in enumerate(PARENTS) if p==j),4)
                    for j in range(5)] + row[size:])
    return dict(memory=parents,engines=out,missing=missing), detail


@contextmanager
def monitor(device, adapter, meter, sensors, log):
    """One query per bounded admission interval. Do not keep it across a launch."""
    import sampler16
    clock = time.perf_counter
    start = clock()
    with patch.object(meter,"_ALL_COUNTERS",COUNTERS):
        q = meter._PdhQuery(meter._load_observe())

    log.update(side=[], retries=0)

    def read(key):
        values = array(q,key,log)
        if key in ("ticks","use"):
            return load16.join(values,adapter)
        return admit18.memory(values,adapter)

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
            result, detail = panel(a,b,use,ticks,old,now-prev,lambda pid:groups.get(pid,14))
            result["missing"] += len(targets-groups.keys())
            mhz,mw = sensors()
            result.update(stage=stage, stamp=at-start, interval=now-prev, skew=now-at,
                          free=free, gpu=busy, temp=temp, mhz=mhz, mw=mw,
                          source=list(observation),wallMs=1000*(clock()-begin),
                          threadMs=(time.thread_time_ns()-thread)/1e6)
            log["samples"].append(result)
            log["side"].append(detail)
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



def observe24(read,log):
    """read() returns the original safety tuple and asserts ownership."""
    import test_oracle19 as oracle
    start = time.perf_counter()
    for i in range(24):
        if i:
            time.sleep(max(0,deadline-time.perf_counter()))
        deadline = time.perf_counter()+1
        read()
        check(time.perf_counter()-start < 50,"probe deadline")
    return len(log["samples"])


def review(log,control=False):
    import test_oracle19 as oracle
    check(log["closed"] is True and "fault" not in log,"closed")
    samples = log["samples"]
    invalid = oracle.details(samples,log["side"])
    return (oracle.probe if control else oracle.summarize)(samples,invalid)
