"""W16. Separate the visible wait from preparation that predated the drag."""
import json
from pathlib import Path
import sys

if __package__:
    from .refresh_report import distribution, gated, replay
else:
    from refresh_report import distribution, gated, replay


def overlap(start, end, left, right):
    return max(0, min(end,right)-max(start,left))


def partition(stamps, drag):
    """Non-overlapping intervals on the WebView clock, clipped to the second drag."""
    keys = list(stamps)
    first = stamps[keys[-1]]
    assert stamps[keys[0]] <= drag <= first
    spans, inside = {}, {}
    for a,b in zip(keys,keys[1:]):
        x,y = stamps[a],stamps[b]
        assert x <= y
        spans[b] = round(y-x,2)
        inside[b] = round(overlap(x,y,drag,first),2)
    assert abs(sum(inside.values())-(first-drag)) < .1
    return spans,inside


def one(items):
    item, = items
    return item


def inputs(web, calls, undo, tasks, clocks, response):
    # Pointer and DOM timestamps share the performance origin. The Node driver
    # uses the envelope of two ping brackets to estimate send-to-event lag.
    moves = web["moves"][1]
    ptr = web["pointer"][26:51]
    assert len(calls) == len(ptr) == len(moves["samples"]) == 25
    assert all(a <= b for a,b in calls)
    assert all(a[1] <= b[0] for a,b in zip(calls,calls[1:]))
    durations = [b-a for a,b in calls]
    sleeps = [b[0]-a[1] for a,b in zip(calls,calls[1:])]
    dispatch = [p[3]-p[2] for p in ptr]
    assert min(dispatch) >= -1
    gaps = [b[2]-a[2] for a,b in zip(ptr,ptr[1:])]
    assert len(clocks) == 2 and all(t0 <= t1 for t0,_,t1 in clocks)
    lower = min(t-t1 for t0,t,t1 in clocks)
    upper = max(t-t0 for t0,t,t1 in clocks)
    assert upper-lower < 20
    tail = []
    for i,gap in enumerate(gaps):
        if gap < 50:
            continue
        a,b = ptr[i][2],ptr[i+1][2]
        busy = sum(overlap(a,b,t,t+duration) for t,duration in tasks)
        sent = calls[i+1][0]
        tail.append(dict(position=i+2,at=round(b-undo,2),gap=round(gap,2),
                         command=round(durations[i+1],2),between=round(sleeps[i],2),
                         sentToStamp=[round(b-sent-upper,2),round(b-sent-lower,2)],
                         relativeToResponse=round(b-response,2),
                         dispatch=round(dispatch[i+1],2),task=round(busy,2)))
    return dict(command=distribution(durations),between=distribution(sleeps),
                dispatch=distribution(dispatch),tail=tail)

def identify(events, undo, start, end, count):
    """Only use a registration preceding a draw of its own request."""
    assert all(a[1] <= b[1] for a,b in zip(events,events[1:]))
    hits = [i for i,e in enumerate(events) if e[0]=="linear" and start <= e[1] <= end]
    assert len(hits) == count
    # Zero frames is a negative result. Report the sole registration if
    # observed, never pretend that its timestamp was a canvas update.
    cut = hits[0] if hits else len(events)
    reg = one(i for i,e in enumerate(events[:cut]) if e[0]=="register" and undo < e[1] < end)
    generation = events[reg][2]
    assert type(generation) is int and all(events[i][2] == generation for i in hits)
    prep = one(i for i,e in enumerate(events[:reg]) if e[0]=="prepare" and
               e[1] > undo and e[2] == generation)
    return events[prep:reg+1], events[hits[0]][1] if hits else None


def native(lines, frame, gen, prior, size, sent, reuse):
    # Each cold start resets the counters. Only parse the first process.
    starts = [i for i,l in enumerate(lines) if l.startswith("W16body 1 ")]
    assert len(starts) >= 3
    rows = [l.split() for l in lines[starts[0]:starts[1]] if l.startswith("W16")]
    def find(tag, key):
        return one(row[2:] for row in rows if row[:2] == [tag,str(key)])
    rid, = find("W16id",frame)
    length,body_us,shm = find("W16body",rid)
    assert shm == "true" and int(length) == 0
    rpc = one(r for r in rows if r[:4] == ["W16rpc","render_linear_print",str(gen),rid])
    assert int(rpc[4]) == size and 0 < int(rpc[5]) <= int(rpc[6])
    take, handler, key, same, wire = find("W16take",frame)
    assert int(key) == prior and same == "true" and 0 < prior < frame
    assert int(find("W16take",prior)[-1]) == size
    assert int(wire) == sent == (1 if reuse else size)
    assert 0 <= int(take) <= int(handler)
    return dict(request=int(rpc[5])/1000, take=int(take)/1000, handler=int(handler)/1000)

def measure(home, data, main, *, window_driver=None):
    gap, info, web = data["gap"],data["refresh"],data["web"]
    assert gap["policy"] == (home/"gap-mode").read_text(encoding="ascii")
    assert gap["policy"] in ("full","reuse") and info["adapter"] == "nvidia"
    undo = info["undo"]
    move = web["moves"][1]
    start,end = move["start"],move["end"]
    events, first = identify(gap["events"],undo,start,end,move["draws"])
    if first is not None:
        assert abs(main["screen"]["first"]-(first-start)) < 1
    assert min(abs(events[-1][1]-undo-t) for t in main["screen"]["ready"]) < 1
    def row(tag):
        return one(e for e in events if e[0]==tag)
    gen = events[-1][2]
    methods = ("render_linear_print","prepare_linear_view")
    for method in methods:
        for tag in ("call","header","return"):
            assert row(tag+":"+method)[2] == gen
    fetch,response,body = (row(k+":"+methods[0]) for k in ("fetch","response","bytes"))
    assert fetch[2] == body[2] == response[2]
    sent,size = body[3],row("return:"+methods[0])[3]
    seeds = [e for e in gap["events"] if e[0] == "bytes:render_linear_print" and e[1] < undo]
    prior = seeds[-1][2]
    assert seeds[-1][3] == size and size > 0
    reuse = gap["policy"] == "reuse"
    hits = [e for e in events if e[0]=="reused"]
    assert [e[2:] for e in hits] == ([[prior,size]] if reuse else [])
    log = (home/"app.log").read_text(encoding="utf8",errors="replace")
    rust = native(log.splitlines(),fetch[2],gen,prior,size,sent,reuse)
    stamps = dict(undo=undo, prepare=events[0][1], request=row("call:"+methods[0])[1],
                  header=row("header:"+methods[0])[1], fetch=fetch[1], response=response[1], bytes=body[1],
                  materialize=row("return:"+methods[0])[1], plan=row("call:"+methods[1])[1],
                  planned=row("return:"+methods[1])[1], gpu=row("gpu")[1], allocated=row("allocated")[1],
                  validated=row("validated")[1], registered=events[-1][1])
    if first is not None:
        stamps["encode"] = first
    full,inside = partition(stamps,start)
    assert rust["handler"] <= full["response"]+1 and rust["request"] <= full["header"]+1
    if window_driver is None:
        active = inputs(web,data["calls"][1],undo,gap["tasks"],data["clocks"],response[1])
    else:
        active = window_driver(data, response[1])
    return dict(policy=gap["policy"],size=size,sent=sent,full=full,inside=inside,native=rust,
                registered=round(events[-1][1]-undo,2),first=None if first is None else round(first-undo,2),
                gesture=main["screen"],driver=active,receipt=main["receipt"][-1],drain=main["drain"])


def batch(logs):
    trials = [gated(log,r"raw-refresh_eager_(time|pixels)-\w+",
                    ("decision.cjs","refresh.cjs","gap.cjs")) for log in logs]
    mode = trials[0]["mode"]
    assert all(t["mode"] == mode and t["inputs"] == trials[0]["inputs"] for t in trials)
    assert all(a["end"] < b["start"] for a,b in zip(trials,trials[1:]))
    result = []
    baseline = None
    for trial in trials:
        home = trial["home"]
        data = json.loads((home/"metrics.json").read_text(encoding="utf8"))
        summary = measure(home,data,replay(trial))
        # Require the same rail, unrounded positions, and (for the diagnostic
        # pair) a full-transfer oracle independent of the second process.
        reference = [(d["view"],d["exposure"],d["pixels"])
                     for d in data["refresh"]["draws"] if d["reference"]]
        positions = [v for _,v in data["web"]["moves"][1]["samples"]]
        comparison = data["rect"],positions,reference
        if baseline is None:
            baseline = comparison
        assert comparison == baseline
        result.append(summary)
    expected = ["full","reuse"] if mode.endswith("pixels") else ["full","reuse","reuse","full"]
    assert [m["policy"] for m in result] == expected and len({m["size"] for m in result}) == 1
    return result


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) not in (3,5):
        raise SystemExit("pass the complete pixel pair or timed ABBA gate logs")
    for summary in batch([Path(name) for name in sys.argv[1:]]):
        print(json.dumps(summary))
