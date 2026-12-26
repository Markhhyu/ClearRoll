"""Public evidence: accounting for the exact isolated verification layouts."""
import component10 as m
import ladder as L
from ladder import check


def align16(value):
    return (value+15)//16*16


def memory(rec):
    b = rec["rows"]
    s = rec["mode"] == "stream"
    costs = m.costs(b)
    p, n, r = costs["planes"], costs["strips"], m.WIDTH*12
    transfers = (n-1)*6*r
    debug = [transfers] if s else [p,p]
    core = [96,p,p]+([b*r,transfers,r,6*r] if s else [p,p])
    upload = 96 + 2*align16(p)
    download = sum(map(align16, [p,transfers,r,transfers] if s else [p]*4))
    req = core+debug+[upload,download]
    data = rec["allocations"]
    check([row[0] for row in data] == req, "buffer accounting")
    check(all(x[2] for x in data[:-2]), "device buffers")
    values = [x[1] for x in data]
    check(sum(values) == rec["total"], "allocation total")
    # Counters below are derived from the successful, fixed command recording loops.
    dispatches = 5*n if s else 2
    return dict(core=sum(values[:len(core)]), debug=sum(values[len(core):-2]),
                staging=sum(values[-2:]), local=rec["local"], total=rec["total"],
                commands=dispatches, barriers=dispatches+3, submissions=1,
                coreTraffic=costs["streamLogic" if s else "fullLogic"],
                state=costs["extraStateTraffic"] if s else 0, debugWrites=sum(debug))


def summary(g):
    check(m.replay(g)["accepted"]==8, "incomplete")
    entries = g["entries"]
    for i in (0,4):
        group = entries[i:i+4]
        measurements = [memory(x) for x in group]
        check(measurements[0] == measurements[3] and measurements[1] == measurements[2], "drift")
        yield dict(rows=group[0]["rows"], full=measurements[0], stream=measurements[1],
                   submitMs=[x["submitMs"] for x in group], wallMs=[x["wallMs"] for x in group],
                   resident=[x["heaps"] for x in group],
                   samples=[x["sample"] for x in group])


if __name__ == "__main__":
    for row in summary(L.read(L.HERE/"dir10.json")["vkSmall-1"]["data"]):
        samples = row.pop("samples")
        print(row, {k:[r[k] for r in samples] for k in ("gapMs","peak","shared","free","samples")})
