"""Descriptive only. No fitted acceptance threshold or pooling of sessions."""
from fractions import Fraction
from statistics import median
from ladder import check
from test_dir09_oracle import number
import results17
import results19
import test_oracle19

ORDER = "ABBABAAB"


def distribution(values, order):
    check(order in (ORDER,"ARRA") and len(values)==len(order),"order")
    pairs = []
    for i in range(0,len(order),2):
        first,second = (Fraction(str(number(v,.000001,10**7))) for v in values[i:i+2])
        ref,other = (first,second) if order[i]=="A" else (second,first)
        pairs.append((order[i:i+2],other-ref,100*(other-ref)/ref))
    d = [float(x[1]) for x in pairs]
    pct = [float(x[2]) for x in pairs]
    effective = sum(x!=0 for x in d)
    return dict(deltaMs=d,deltaPct=pct,medianMs=median(d),
                byOrder={k:[float(v) for tag,v,_ in pairs if tag==k] for k,_,_ in pairs},
                sampleRange=[min(d),max(d)],maxAbsPct=max(map(abs,pct)),
                # Conditional on independent continuous differences and a common median.
                medianRangeCoverage=1-2**(1-len(d)),
                minimumTwoSidedP=min(1.,2**(1-effective)),ties=len(d)-effective,
                exampleFivePercentMs=float(median(values)*.05))


def history(records,refs):
    verified = results19.campaign(records,refs)
    out = {}
    for label in ("aa24-1","aa24-3"):
        check(verified[label]["accepted"]==8,"complete")
        values = results17.clocks(records[label]["data"])
        calibration = test_oracle19.calibration(values)
        check(calibration==verified[label]["phases"],"old criteria")
        out[label] = {}
        for field,column in zip(calibration,zip(*(v[:5] for v in values),strict=True),strict=True):
            report = distribution(column,ORDER)
            check(abs(max(map(abs,report["deltaMs"]))-calibration[field]["limits"][0])<1e-6,
                  "pair orientation")
            out[label][field] = report
    return out
