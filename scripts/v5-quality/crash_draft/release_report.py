"""W17. Matched executable, delivery and WebView attachment comparisons."""
from hashlib import file_digest
from math import floor
import json
from pathlib import Path
import sys

if __package__:
    from .gap_report import distribution, gated, measure, replay
else:
    from gap_report import distribution, gated, measure, replay

# No choosing the best pair after seeing the times.
D, R, H = ("debug","full",None), ("release","full",None), ("release","reuse",None)
A, B = ("release","full","attached"), ("release","full","detached")
C = ("release","reuse","detached")
GROUPS = {"timing":[D,R,H,H,R,D], "pixels":[R,H], "window":[A,B,C,C,B,A],
          "interrupted":[A,B], "detached":[B,C,C,B], "single":[B]}


def launches(rows, expected, digest):
    assert len(rows) == len({r["pid"] for r in rows}) == 3
    assert all(r["identity"] == digest and r["profile"] == expected for r in rows)


def coverage(clocks, window, undo, end):
    # The broad interval encloses all observed Node minus WebView offsets.
    # Require driver status to cover undo through release even at both extremes.
    assert len(clocks) == 2 and all(a <= b for a,_,b in clocks)
    low = min(a-t for a,t,b in clocks)
    high = max(b-t for a,t,b in clocks)
    assert high-low < 20
    assert window["begin"] < undo+low < end+high < window["end"]
    status = window["status"]
    assert not status["errors"] and status["focus"] == [True]*3
    assert end <= status["drained"] < window["end"]-high


def route(rect, window, pointer):
    """Match the received subsequence against all 25 requested CSS positions.

    Windows rounds each client coordinate to a physical pixel. A missed move
    fails completeness even when the released value is correct.
    """
    width,height,scale = window["view"]
    assert 1 <= scale <= 3 and rect["width"] >= 32
    span = min(48,floor(rect["width"])-6)
    x = floor(rect["x"]+(rect["width"]-span)/2+.5)
    xs = [x+span-floor(i*(span-3)/22+.5) for i in range(23)]+[x,x+2]
    assert window["xs"] == xs and 0 < min(xs) < max(xs) < width
    assert window["y"] == floor(rect["y"]+rect["height"]/2) < height
    positions = [round(x*scale)/scale for x in xs]
    ids = []
    for event in pointer:
        index, = [i for i,v in enumerate(positions,1) if abs(event[1]-v) < .001]
        ids.append(index)
    assert ids == sorted(set(ids)) and ids[:1] == [1] and ids[-2:] == [24,25]
    return positions,ids


def messages(data, response):
    w, web = data["window"], data["web"]
    posts = w["calls"]
    assert len(posts) == 25 and posts[0] == 0
    intervals = [b-a for a,b in zip(posts,posts[1:])]
    assert min(intervals) >= 29 and max(intervals) < 50
    undo = data["refresh"]["undo"]
    coverage(data["clocks"],w,undo,web["moves"][1]["end"])
    ptr = web["pointer"][26:-1]
    _,ids = route(data["rect"],w,ptr)
    dispatch = [p[3]-p[2] for p in ptr]
    assert len(ptr) == len(web["moves"][1]["samples"]) and min(dispatch) >= -1
    lost = sorted(set(range(1,26))-set(ids))
    consecutive = [b[2]-a[2] for i,(a,b) in enumerate(zip(ptr,ptr[1:])) if ids[i+1]==ids[i]+1]
    return dict(posts=distribution(intervals),dispatch=distribution(dispatch),
                complete=not lost,lost=lost,continuous=distribution(consecutive),
                undrawn=[ids[i-1] for i in web["moves"][1]["missing"]],
                tail=[dict(position=ids[i+1],gap=round(b[2]-a[2],2),
                           relativeToResponse=round(b[2]-response,2))
                      for i,(a,b) in enumerate(zip(ptr,ptr[1:])) if b[2]-a[2] >= 50])


def compare(group, logs):
    schedule = GROUPS[group]
    assert len(schedule) == len(logs) and len({p.parent.resolve() for p in logs}) == 1
    test = "pixels" if group == "pixels" else "time"
    files = ("decision.cjs","refresh.cjs","gap.cjs")
    if schedule[0][2] is not None:
        files += ("window.cjs","window_drag.py")
    rows = [gated(log,rf"raw-refresh_eager_{test}-\w+",files) for log in logs]
    assert all(a["end"] < b["start"] for a,b in zip(rows,rows[1:]))
    baseline, result, binaries = None, [], {}
    for trial,(profile,policy,mode) in zip(rows,schedule):
        home = trial["home"]
        assert (home/"profile").read_text() == profile
        if profile not in binaries:
            with (home.parent/"rust"/profile/"clearroll.exe").open("rb") as f:
                binaries[profile] = file_digest(f,"sha256").hexdigest()
        launches([json.loads(s) for s in (home/"launches").read_text().splitlines()],
                 profile,binaries[profile])
        data = json.loads((home/"metrics.json").read_text(encoding="utf8"))
        assert data["gap"]["policy"] == policy
        assert ("window" in data) == (mode is not None) == (home/"window-mode").exists()
        points = None
        if mode:
            assert data["window"]["mode"] == mode == (home/"window-mode").read_text()
            path,ids = route(data["rect"],data["window"],data["web"]["pointer"][26:-1])
            points = [path[i-1] for i in ids]
        # No frame is an explicit negative. Never pass this as a successful
        # pixel match, even if the ordinary settled frame is closest.
        missing = data["web"]["moves"][1]["draws"] == 0
        main = replay(trial,negative=missing and test == "pixels",missed_release=missing,
                      window_points=points)
        summary = measure(home,data,main,window_driver=messages if mode else None)
        summary["fallback"] = missing
        reference = [(d["view"],d["exposure"],d["pixels"])
                     for d in data["refresh"]["draws"] if d["reference"]]
        positions = [v for _,v in data["web"]["moves"][1]["samples"]]
        if mode:
            positions = data["window"]["view"],path,positions[-1]
        comparison = trial["inputs"],data["rect"],positions,reference,summary["size"]
        if baseline is None:
            baseline = comparison
        assert comparison == baseline
        inside = summary["inside"]
        covered = inside["response"]+inside["bytes"]
        wait = summary["gesture"]["first"]
        undo = data["refresh"]["undo"]
        registered = summary["registered"]+undo
        release = data["web"]["moves"][1]["end"]
        assert registered < release
        summary["ordinary"] = [[tag,round(t-undo,2)] for tag,t,*_ in data["gap"]["events"]
                               if undo < t < release and tag in ("call:render_view","return:render_view","normal")]
        summary["toRelease"] = round(release-registered,2)
        summary["afterReady"] = sum(p[3] >= registered for p in data["web"]["pointer"][26:-1])
        share = round(100*covered/wait,1) if wait and wait >= 1 else None
        summary.update(profile=profile,connection=mode or "playwright",share=share,group=group,
                       entry=trial["entry"],low=trial["low"],temp=trial["temp"])
        result.append(summary)
    assert len(set(binaries.values())) == len(binaries)
    return result


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) < 3 or sys.argv[1] not in GROUPS:
        raise SystemExit(" | ".join(GROUPS)+", then gate logs in order (interrupted / single = diagnostic only)")
    for row in compare(sys.argv[1],[Path(s) for s in sys.argv[2:]]):
        print(json.dumps(row))
