"""Replay synthetic DIR-13 measurements and deployment failures offline."""
from statistics import median
from ladder import HERE, check, number, prechecks, read
import launch09
import probe13
import replay10
import results11
import results12
import screen12
import test_oracle13 as oracle

NS = 10**9
ORDER = ("AB", "BA", "BA", "AB")
PAIRS = ((0, 1), (3, 2), (5, 4), (6, 7))
STAGES = ("prepare", "execute", "release", "maskResidual", "maskRPC", "previewRPC",
          "exportRPC", "print", "encode", "exportResidual", "wallSec", "maxGap")


def prior():
    d11 = read(HERE/"dir11.json")
    d12 = read(HERE/"dir12.json")
    check(results12.campaign(d12)["cross24-1"]["accepted"] == 8, "historical groups")
    return oracle.history(d11["sync24-1"], d12["cross24-1"])


def compiled():
    entries = read(HERE/"compiled13.json")
    expected = [(b, kind) for b in oracle.HEIGHTS for kind in ("private", "shared")]
    for (b, kind), row in zip(expected, entries, strict=True):
        check(row[:2] == [b, kind], "shader")
        storage, count = (7, b) if kind == "private" else (4, b*64)
        check(all(type(x) is int for x in row[2:4]) and row[2:4] == [storage, count], "array")
        size, = row[4:]
        number(size, 20, 2**20, True)
        check(size % 4 == 0, "SPIR-V")
    return len(entries)


def distribution(rows):
    return {k: [min(v), median(v), max(v)] for k, v in zip(STAGES, zip(*rows), strict=True)}


def differences(rows, pairs):
    return [[b-a for a, b in zip(rows[x], rows[y], strict=True)] for x, y in pairs]


def analyze(packet, kind, demand):
    group = packet["data"]
    notes = packet["notes"]
    dual = kind == "dual24"
    probe = kind == "ab24"
    roles = "ABBABAAB" if probe else ("DDDD" if dual else "DDDDDDDD")
    count = len(roles)
    check(group["float"] is None and group["match"] is True, "qualification")
    check(set(group) == {"batch", "state", "floor", "raw", "hosts", "done", "clean", "dense",
                         "points", "entries", "elapsed", "match", "float"}, "scope")
    for n in (group["hosts"], group["done"], len(notes), len(group["entries"])):
        number(n, count, count, True)
    rows, exports, detail = [], [], []
    duration = 0
    dims, _, floor = replay10.settings(kind, demand)
    for i, (role, rec, note) in enumerate(zip(roles, group["entries"], notes, strict=True)):
        replay10.source.arm(rec, "D", dims, "sync", floor)
        sample = rec["entry"]["sample"]
        r = sample["row"]
        duration += r["elapsedSec"] + r["checks"][-1][0]/1000
        ai, rpc = sample["aiMs"], r["rpcMs"]
        clocks = oracle.segment_ms(ai, rpc["mask_preview"])
        check(set(note) == {"stamps", "repeat"}, "notes")
        stamps = note["stamps"]
        if role == "B":
            oracle.sessions(stamps, ai, rpc["mask_preview"])
            detail.append(probe13.split(stamps, ai))
        else:
            check(stamps is None, "unexpected instrument")
        first = results12.clocks(r)
        check(first[3] >= -.1, "overlap")
        rows.append([*clocks, rpc["render_view"], *first, r["elapsedSec"], r["gapMs"]])
        # Host.start precedes registration. These four RPCs all start after
        # the pre-open cutoff. Do not add nested ORT, print or encoding times.
        check(set(rpc) == {"open", "mask_preview", "render_view", "export_frame"}, "RPCs")
        remaining = (1000*r["elapsedSec"] + 1 - rec["diagnostic"]["preOpenSec"]*1000
                     - sum(rpc.values()))
        check(remaining >= 0, "host duration")
        extra = note["repeat"]
        if dual:
            check(set(extra) == {"order", "uncached", "distinct", "rpc", "print", "encode"}
                  and extra["order"] == ORDER[i] and extra["uncached"] is extra["distinct"] is True,
                  "distinct repeat")
            t = oracle.number(extra["rpc"], .001, remaining)
            render = oracle.number(extra["print"], 0, t)
            encode = oracle.number(extra["encode"], 0, t)
            check(render+encode <= t+.1, "overlap")
            exports.extend([first, [t, render, encode, t-render-encode]])
        else:
            check(extra is None, "extra export")
    check(duration-.001*count <= group["elapsed"] < 900, "duration")
    samples = exports if dual else rows
    output = dict(accepted=count, clocks=distribution(rows), causal=False,
                  secondMinusFirst=differences(samples, [(i,i+1) for i in range(0,8,2)]))
    if probe:
        output["bySwitch"] = {tag: distribution([row for role, row in zip(roles, rows) if role == tag])
                              for tag in "AB"}
        output.update(sensorEffect=oracle.perturbation(roles, [[round(r[0]*10**6)] for r in rows],
                                                     [r[-1] > 250 for r in rows]),
                      onMinusOff=differences(rows, PAIRS), slicesMs=detail)
    if dual:
        output["secondExport"] = [[min(v), median(v), max(v)] for v in zip(*exports[1::2])]
        output.update(exposureDelta=differences(exports, PAIRS),
                      byExposure={role: [median(second)-median(first) for first, second in
                                         zip(zip(*[exports[i] for i in range(0,8,2) if ORDER[i//2][0] == role]),
                                             zip(*[exports[i] for i in range(1,8,2) if ORDER[i//2][1] == role]))]
                                  for role in "AB"})
    return output


def monitors(packet, hello):
    """Link raw monotonic offsets to the original rounded admission clock."""
    group = packet["data"]
    logs = packet["checks"]
    floor = group["floor"]
    check(type(logs) is list and len(logs) == group["hosts"], "coverage")
    for i, log in enumerate(logs):
        check(set(log) == {"regular", "interim", "sensors"}, "environment")
        points, ticks = log["regular"], log["interim"]
        expected = group["checks"] if hello else group["entries"][i]["entry"]["sample"]["row"]["checks"]
        check(points == expected, "mismatched checks")
        prechecks(points, floor)
        oracle.sensors(log["sensors"])
        oracle.interim(ticks, floor, stop=None, launches=0, done=0, retry=False,
                       complete=True, drained=True)
        for pair, _, stamp, _, _ in ticks:
            check(points[pair-1][0]-.5 <= stamp/10**6 <= points[pair][0]+.5,
                  "checks outside admission")
    source = packet["handoff"]["rows"][-1]
    return [logs[0]["regular"][0][k]-source[k] for k in (1, 7)]


def first_stop(p):
    check(set(p) == {"data", "site", "checks", "fault", "lead", "receipt"}
          and p["site"] == [["<module>",52],["screen",137],["record",59],
                           ["read",134],["budget",26]] and p["checks"] == [], "site")
    g, lead = p["data"], p["lead"]
    for key in ("done", "hosts", "opens"):
        number(g[key], 0, 0, True)
    check(g == dict(batch="cold13-1", state="stopped", floor=4096, done=0, hosts=0, raw=False,
                    opens=0, timing={}, reason="other", checks=[], pre=None, low=None,
                    diagnostic=None, clean=True) and g["raw"] is False and g["clean"] is True,
          "no cold launch")
    check(p["fault"] == dict(primary="RuntimeError", secondary=[], quarantine=False, first=None)
          and lead == dict(rows=[], state="failed", stage="query", error="RuntimeError",
                           ns=lead["ns"]), "budget")
    number(lead["ns"], 1, NS*240, True)
    return dict(accepted=0, reason="budget-query"), lead["ns"]


def evaluate(p, key, demand):
    if key == "cold13":
        return first_stop(p)
    check(p["binding"] == dict(physical=True, logical=True, stable=True, thermal="ceil")
          and all(p["binding"][k] is True for k in ("physical","logical","stable")), "adapter")
    g = p["data"]
    hello = key == "bind13"
    floor = 4096 if hello else replay10.settings(key, demand)[2]
    number(g["floor"], floor, floor, True)
    duration, state = results12.verify_screen(p, floor)
    if hello:
        number(g["hosts"], 1, 1, True)
        check(set(p) == {"data", "lead", "handoff", "checks", "receipt", "binding"}
              and state == "eligible" and g["hosts"] == 1, "hello")
        data = {k:v for k,v in g.items() if k not in ("hosts", "floor")}
        result = launch09.history.diagnosis(data, "bind13-1")
        duration += int((g["checks"][-1][0]+g["timing"]["marks"]["exit"])*10**6)
    else:
        launch = {k:v for k,v in p.items()
                  if k not in ("binding", "lead", "checks", "handoff", "notes")}
        results11.evidence(launch, key)
        check(("notes" in p) == (g["state"] == "passed"), "notes")
        early = replay10.screen(g, key, demand)
        check(early is None, "not admitted")
        if state == "transition":
            for key in ("hosts", "done"):
                number(g[key], 0, 0, True)
            check(g["reason"] == "transition" and g["state"] == "stopped"
                  and g["hosts"] == g["done"] == 0 and p["checks"] == g["checks"] == []
                  and g["pre"] is g["low"] is g["diagnostic"] is None
                  and set(g) == {"batch","state","floor","done","hosts","raw","clean","dense",
                                 "points","checks","reason","pre","low","diagnostic"}, "handoff")
            return dict(accepted=0, reason=state), duration
        check(g["state"] == "passed", "state")
        result = analyze(p, key, demand)
        duration += round(g["elapsed"]*NS)
    if not hello:
        result["exportWarnings"] = sum(e["diagnostic"]["segments"]["export"]["gapMs"] > 250
                                       for e in g["entries"])
    result["handoffDelta"] = monitors(p, hello)
    return result, duration


def replay(bundle):
    expected = {"cold13-1": "stopped", "bind13-1": "passed", "aa24-1": "stopped",
                "ab24-1": "passed", "dual24-1": "passed"}
    check(tuple(bundle) == tuple(expected), "batches")
    demand = replay10.baseline()
    last = 0
    report = {}
    for label, packet in bundle.items():
        name = label.split("-")[0]
        g = packet["data"]
        check(g["batch"] == label and g["state"] == expected[label], "identity")
        request, start, end, rc = packet["receipt"]
        number(request, last, 10**16, True)
        number(start, request, 10**16, True)
        number(end, start+1, 10**16, True)
        number(rc, 0, 1, True)
        check(rc == int(g["state"] != "passed"), "exit")
        report[label], minimum = evaluate(packet, name, demand)
        check(end-start >= minimum, "coverage")
        last = end
    return report


if __name__ == "__main__":
    print("Historical D", prior())
    print("Environment", screen12.cost(read(HERE/"env13.json")))
    print("Offline SPIR-V declarations", compiled())
    for label, result in replay(read(HERE/"dir13.json")).items():
        print(label, result)
