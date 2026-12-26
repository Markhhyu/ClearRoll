"""Bounded comparison of the CLI reader with direct utilization reads."""
from statistics import median
from unittest.mock import patch
import time

import load16
from ladder import check
from test_dir09_oracle import number


def direct(dev):
    import ctypes as ct
    rates = (ct.c_uint*2)()
    temp = ct.c_uint()
    check(dev.dll.nvmlDeviceGetUtilizationRates(dev.handle,ct.byref(rates))==0,"util")
    check(dev.dll.nvmlDeviceGetTemperature(dev.handle,0,ct.byref(temp))==0,"temperature")
    return dev.free(),rates[0],temp.value


def observe(dev,adapter,root,base,tm,meter,sensors,emit):
    import adapter13
    import subprocess
    cli = subprocess.check_output
    start = time.perf_counter()

    def safe():
        check(time.perf_counter()-start<150 and not base.stop.exists()
              and not (root.parent/"STOP").exists(),"deadline")
        tm.exclusive()

    safe()
    with patch.object(meter,"_ALL_COUNTERS",load16.COUNTERS):
        q = meter._PdhQuery(meter._load_observe())
    def read(key):
        values,err = q.read_array(key)
        check(not err,"counter")
        return load16.join(values,adapter)
    try:
        check(not q.error and not q.errors and not q.prime_error
              and set(q.counters)==set(load16.COUNTERS) and not q.collect(),"PDH")
        prev = time.perf_counter()
        old = read("ticks")
        for i in range(96):
            role = load16.ORDER[i//12]
            target = time.perf_counter()+1
            safe()
            check(time.perf_counter()-start<137,"time remaining")
            time.sleep(.4)
            values = {}

            def capture(cmd,**options):
                check(cmd==adapter13.QUERY and not values,"command")
                t = time.perf_counter_ns()
                cpu = time.thread_time_ns()
                if role=="B":
                    result = adapter13.normalize(cli(cmd,**options))
                    values["cli"] = list(map(int,result.split(",")))
                    f,g,d = values["cli"]
                    check(4507<=f<=8192 and 0<=g<=100 and 0<d<85,"CLI safety")
                else:
                    values["cli"] = None
                values["cpuNs"] = time.thread_time_ns()-cpu
                values["wallNs"] = time.perf_counter_ns()-t
                f,g,d = direct(dev)
                values["at"] = time.perf_counter()
                return f"{f},{g},{d}"

            with patch.object(subprocess,"check_output",capture):
                free,gpu,temp,ac,disk,clear,cpu = base.admission.observe(dev,base.stop,tm)()
            check(ac and disk and clear and 4507<=free<=8192 and 0<=gpu<=100
                  and 0<temp<85 and 0<=cpu<=100,"safety")
            check(not q.collect(),"sample")
            now = time.perf_counter()
            ticks = read("ticks")
            panel = load16.summarize(read("use"),ticks,old,now-prev,load16.category)
            at = values.pop("at")
            panel.update(skew=now-at, interval=now-prev)
            old,prev = ticks,now
            _,mhz,mw,_ = sensors(dev,root,1)
            validate_read(panel,mhz,mw)
            safe()
            emit(dict(i=i,role=role,stamp=at-start,free=free,gpu=gpu,temp=temp,cpu=cpu,
                      mhz=mhz,mw=mw,panel=panel,**values))
            time.sleep(max(0,target-time.perf_counter()))
        safe()
    finally:
        q.close()


def validate_read(p,mhz,mw):
    for v in (mhz,mw):
        number(v,1,10**6,True)
    number(p["busy"],0,100)
    number(p["delta"],0,100)
    number(p["skew"],0,2)
    number(p["interval"],.5,2)
    check(not p["unique"] or not p["busy"] or p["byType"].count(p["busy"])==1,"hidden tie")


def replay(rows):
    from collections import Counter
    from results16 import spread
    check(len(rows)==96,"size")
    last = 0
    for i,r in enumerate(rows):
        number(r["i"],i,i,True)
        check(set(r)==set("i role stamp free gpu temp cpu mhz mw panel cli cpuNs wallNs".split())
              and r["role"]==load16.ORDER[i//12],"order")
        t = number(r["stamp"],.001,150)
        check(t>last,"stamp")
        f = number(r["free"],4507,8192,True)
        number(r["gpu"],0,100,True)
        number(r["temp"],1,84,True)
        number(r["cpu"],0,100)
        number(r["cpuNs"],0,number(r["wallNs"],1,2*10**9,True)+32*10**6,True)
        if r["role"]=="A":
            check(r["cli"] is None,"baseline")
        else:
            mem,gpu,temp = r["cli"]
            number(mem,4507,8192,True)
            number(gpu,0,100,True)
            number(temp,1,84,True)
        p = r["panel"]
        check(set(p)==set("kind busy delta largest unique group unmatched byType interval skew".split())
              and p["kind"] in load16.TYPES and p["group"] in load16.GROUPS,"anonymous")
        check(type(p["unique"]) is bool and len(p["byType"])==len(load16.TYPES),"nodes")
        for x in p["byType"]:
            number(x,0,100)
        check(p["busy"]==max(p["byType"])==p["byType"][load16.TYPES.index(p["kind"])],"peak")
        number(p["largest"],0,p["busy"])
        validate_read(p,r["mhz"],r["mw"])
        number(p["unmatched"],0,2**32-1,True)
        check(abs(p["interval"]-(t+p["skew"]-last))<.000001 or i==0,"interval")
        last = t+p["skew"]
    out = {}
    for role in "AB":
        arm = [r for r in rows if r["role"]==role]
        high = [r["panel"] for r in arm if r["gpu"]>=15]
        voters = [p for p in high if p["unique"] and not p["unmatched"] and
                  min(p["busy"],p["delta"])>=15 and abs(p["busy"]-p["delta"])<=2 and p["skew"]<=.1]
        votes = Counter(p["kind"] for p in voters)
        out[role] = dict(high=len(high), votes=dict(votes),
                         winner=next((k for k,n in votes.items() if len(high)>=6 and 2*n>len(high)),None),
                         groups=dict(Counter(p["group"] for p in voters)),
                         **{k:spread(r[k] for r in arm) for k in ("gpu","free","cpu","mhz","mw","wallNs","cpuNs")})
    out["difference"] = spread(r["cli"][1]-r["gpu"] for r in rows if r["cli"])
    blocks = [[r["gpu"] for r in rows[i:i+12]] for i in range(0,96,12)]
    out["paired"] = [[fn(blocks[j])-fn(blocks[i]) for i,j in ((0,1),(3,2),(5,4),(6,7))]
                     for fn in (median,max,lambda a:sum(x>=15 for x in a))]
    return out
