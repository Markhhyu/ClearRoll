"""Replay the capture formula on every parent. Preserve invalid counters.

For a binary64 sum of nonnegative four-place rates, a tiny addend can
disappear. An invalid engine cannot vote even when the capture is exact.
The original decimal check is also run and any disagreement is reported.
"""
from fractions import Fraction
from math import ulp
from struct import pack

from ladder import check
from test_dir09_oracle import number
import test_oracle19 as old


def _row(sample, detail):
    check(set(detail)=={"invalidNodes","detail","detailEngines"},"side keys")
    invalid = number(detail["invalidNodes"],0,100000,True)
    parents = old.PARENTS
    groups = range(len(old.GROUPS))
    totals = [[0,0,0] for _ in groups]
    for parent,counts in zip(parents,old._memory(detail["detail"],len(parents)),strict=True):
        for i,x in enumerate(counts):
            totals[parent][i] += x
    check(totals==old._memory(sample["memory"]),"memory")
    _,bad = old._engines(sample["engines"])
    check(type(detail["detailEngines"]) is list and len(detail["detailEngines"])==7,"coverage")
    faults = []
    for engine,(coarse,fine) in enumerate(zip(sample["engines"],detail["detailEngines"],strict=True)):
        if coarse is None:
            check(fine is None,"absent")
            continue
        check(type(fine) is list and len(fine)==len(parents),"detail")
        for x in fine:
            number(x,0,10**50)
            check(round(x,4)==x,"counter precision")
        for p in groups:
            parts = [v for v,k in zip(fine,parents,strict=True) if k==p]
            expected = round(sum(parts),4)
            observed = coarse[p]
            check(pack(">d",observed)==pack(">d",expected),"binary64 parent")
            decimal = sum(Fraction(str(x)) for x in parts)
            error = abs(decimal-Fraction(str(observed)))
            if error>Fraction(2,1000):
                check(invalid>0 and observed>100 and old.TYPES[engine] in bad and
                      error<=Fraction(ulp(observed))/2,"unexplained discrepancy")
                faults.append((engine,p))
    if not faults:
        old.details([sample],[detail])
    else:
        try:
            old.details([sample],[detail])
        except ValueError as err:
            check(str(err)=="winner accounting","unexpected legacy error")
        else:
            raise ValueError("missing legacy error")
    return invalid,faults


def audit(log):
    check(log["closed"] is True and "fault" not in log,"closed")
    samples = log["samples"]
    check(len(samples)==len(log["side"])>0,"pairs")
    invalid = 0
    errors = []
    for i,(s,d) in enumerate(zip(samples,log["side"],strict=True)):
        count,disagreements = _row(s,d)
        invalid += count
        errors.extend((i,k,p) for k,p in disagreements)
    report = old.summarize(samples,invalid)
    if invalid or report["overflow"]:
        check(report["engine"] is None and not report["votes"] and not report["peaks"],"no voting")
    return errors


def diagnostics(log,sealed=False):
    """Keep every other legacy constraint, including costs and schema."""
    import results19
    check(sealed is False,"no legacy exemption")
    if not audit(log):
        return results19.diagnostics(log)
    samples = log["samples"]
    number(log["retries"],0,4*len(samples)+1,True)
    for key in ("warmMs","closeMs"):
        number(log[key],0,2000)
    for s in samples:
        number(s["threadMs"],0,s["wallMs"]+32)
        check(set(s)==set("stage stamp interval skew free gpu temp mhz mw source wallMs threadMs memory engines missing".split()),"schema")
    return samples


def report(log):
    conflicts = audit(log)
    checked = 5*sum(row is not None for s in log["samples"] for row in s["engines"])
    invalid = sum(d["invalidNodes"] for d in log["side"])
    return dict(checked=checked,legacyConflicts=conflicts,invalid=invalid)
