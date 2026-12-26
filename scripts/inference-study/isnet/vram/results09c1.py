"""Replay independent attempts. Gate offsets refer to receipts, not RPC time."""
from statistics import median

import ladder as L
from ladder import check, number
import replay09c1 as study

GROUPS = (*study.oracle.CHAIN, "diagnostic12")


def check_bundle(bundle):
    check(type(bundle) is dict, "bundle")
    reports = {}
    demand = [study.baseline()]
    end = 0
    proceed = True
    for label in GROUPS:
        if not proceed and label != "diagnostic12":
            continue
        for attempt in (1, 2):
            key = f"{label}-{attempt}"
            check(key in bundle, "missing batch")
            packet = bundle[key]
            check(set(packet) == {"data", "receipt"}, "packet")
            g = packet["data"]
            check(type(packet["receipt"]) is list and len(packet["receipt"]) == 3, "receipt")
            start, stop, rc = packet["receipt"]
            check(reports or start == 0, "origin")
            number(start, end + (60*10**9 if attempt == 2 else 0), 10**16, True)
            number(stop, start+1, 10**16, True)
            end = stop
            number(rc, 0, 1, True)
            check((rc == 0) == (g["state"] == "passed"), "gate exit")
            result = reports[key] = study.report(g, key, demand)
            receipt = (stop-start)/10**9
            previous = g["dense"][-1][0]/10**9
            if "points" in g:
                previous += g["points"][-1][0]/1000
            check(previous+g.get("elapsed", 0) <= receipt+.002, "receipt")
            if not result.get("offset") or label+"-2" not in bundle:
                break
        proceed = bool(result["accepted"] and result.get("deviceBenefit", True))
        if proceed and label.endswith("12") and label != "diagnostic12":
            demand.append(result["demand"])
    check(set(reports) == set(bundle), "unexpected batch")
    return reports


def describe(records):
    rows = [x["sample"]["row"] for x in records]
    def med(col):
        return round(median(col), 4)
    return dict(n=len(rows), elapsed=med(x["elapsedSec"] for x in rows),
                free=min(x["free"] for x in rows), gap=max(x["gapMs"] for x in rows),
                cpu=med(x["extCpuBusyPct"] for x in rows),
                rpc=[med(x["rpcMs"][k] for x in rows) for k in
                     ("open","mask_preview","render_view","export_frame")],
                ai=[med(col) for col in zip(*(x["sample"]["aiMs"] for x in records))])


def history(bundle):
    earlier = L.read(L.HERE/"host_cont1.json")
    last = L.read(L.HERE/"dir09.json")
    for size in ("12","24"):
        k = "C1-dt12b" if size == "12" else "C1-dt24"
        yield k, [e for e in earlier[k]["entries"] if e["variant"]=="D"]
    for src, k in ((last, "diagnostic24"), (bundle, "diagnostic12"),
                   (bundle, "plain12"), (bundle, "plain24")):
        if k == "diagnostic24":
            g = src[k]
        else:
            packets = [src[name]["data"] for name in sorted(src) if name.startswith(k+"-")]
            if not packets or packets[-1]["state"] != "passed":
                continue
            g = packets[-1]
        order = study.prior.ORDERS[k[:-2]]
        for tag in sorted(set(order)):
            yield k+"-"+tag, [e["entry"] for e,t in zip(g["entries"],order,strict=True) if t == tag]


def diagnostic_summary(g):
    """Descriptive clocks only. Do not fill in unsupported or unsampled values."""
    def stats(values):
        values = [v for v in values if v is not None]
        if not values:
            return None
        return [len(values), *(round(f(values), 4) for f in (min, median, max))]

    markers = ["beforeMask", "maskRpc", "between", "exportRpc", "verify", "after"]
    probes = {k: [] for k in markers}
    intervals = []
    for rec in g["entries"]:
        d = rec["detail"]
        if "ticks" not in d:
            continue
        times = (*d["infer"], *d["export"], *d["verified"])
        intervals.append((times[-1] - times[-2])/1e6)
        for _, t, clock, power in d["telemetry"]:
            section = markers[sum(t >= boundary for boundary in times)]
            probes[section].append((clock, power))
    windows = study.results09.clock_parts(g["entries"])
    overlap = [sample for arm in windows for sample in arm]
    all_cycles = study.results09.clock_parts(g["entries"], overlapping=False)
    worst = max((sample for arm in all_cycles for sample in arm), key=lambda r: r["cycle"])
    return dict(afterReplyMs=intervals, worst=worst,
                export={k: stats(s[k] for s in overlap)
                        for k in ("cycle", "wait", "cpu", "extra", "exclusive", "free", "pdh")},
                observed={k: [stats(p[i] for p in records) for i in (0, 1)]
                          for k, records in probes.items()})


if __name__ == "__main__":
    source = L.read(L.HERE/"dir09c1.json")
    for label, report in check_bundle(source).items():
        print(label, {k:v for k,v in report.items() if k not in ("pairs","frames")})
        for i, pair in enumerate(report.get("pairs", [])):
            print(i+1, pair)
    for label, records in history(source):
        print(label, describe(records))
    for label, packet in source.items():
        if label.startswith("diagnostic12-") and packet["data"]["state"] == "passed":
            print("diagnostic clocks", diagnostic_summary(packet["data"]))
