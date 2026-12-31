"""Extract anonymous event offsets only. Run beside #535's release_report.py."""
import json
from pathlib import Path
import sys

from release_report import compare, gated


def extract(logs):
    assert len(logs) == 9
    reports = compare("timing",logs[:6])+compare("interrupted",logs[6:8])+compare("single",logs[8:])
    out = []
    for log,row in zip(logs,reports,strict=True):
        trial = gated(log,r"raw-refresh_eager_time-\w+")
        data = json.loads((trial["home"]/"metrics.json").read_text(encoding="utf8"))
        start,stop = data["refresh"]["undo"],data["web"]["moves"][1]["end"]
        live = next(t for name,t,*_ in data["gap"]["events"] if name=="return:render_view" and start<t<stop)
        points = [round(p[3]-live,1) for p in data["web"]["pointer"][26:-1]]
        ready, = [t for name,t,*_ in data["gap"]["events"] if name=="register" and start<t<stop]
        lost = row["gesture"]["missing"]
        assert lost == list(range(1,len(lost)+1))
        assert all(0 < t < stop-live+1 for t in points)
        out.append(dict(live=round(live-start,1),ready=round(ready-live,1),points=points,missed=len(lost)))
    return out


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("assertions required")
    print(json.dumps(extract([Path(v) for v in sys.argv[1:]])))
