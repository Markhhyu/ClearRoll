"""Run beside #536's original script copies with that lab as the sole argument."""
from pathlib import Path
import json
import sys
from hashlib import file_digest
from slide_report import gated
from release_report import launches

if not __debug__ or len(sys.argv)!=2:
    raise SystemExit("requires the #536 lab and enabled assertions")
root = Path(sys.argv[1])
with (root/"rust/release/clearroll.exe").open("rb") as f:
    digest = file_digest(f,"sha256").hexdigest()
for tag,expected in [("final4",9),("final6",15),("quiet3",1)]:
    t = gated(root/(tag+".log"),r"win-refresh_eager_time-\w+",("decision.cjs","gap.cjs","refresh.cjs","register.cjs"))
    home=t["home"]
    launches([json.loads(row) for row in (home/"launches").read_text().splitlines()],"release",digest)
    m=json.loads((home/"metrics.json").read_text(encoding="utf8"))
    w=m["web"]
    assert w==json.loads((home/"trace.json").read_text(encoding="utf8"))
    e=w["edits"][0]
    g=w["moves"][0]
    assert g["outcome"]==e["kind"]=="up" and "input" not in e
    assert len(g["samples"])==expected and e["history"][2]==g["samples"][-1][1]
    assert len(w["pointer"])==51
    first=w["pointer"][:25]
    assert [r[0] for r in first]==["pointerdown"]+["pointermove"]*24
    assert all(r[4:]==[1,1,True] for r in first)
    assert first[expected-1][3]<=g["end"]<=e["t"]<first[expected][3]
    print(tag,expected,25-expected,round(first[expected][3]-g["end"],2))
