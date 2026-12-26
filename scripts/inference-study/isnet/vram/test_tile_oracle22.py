"""DIR-22 fair 512² comparison, frozen against the three legacy versions.

Only full replay and independent in-place input, output and device checks
can establish qualification. These checks consume anonymous summaries.
"""
from copy import deepcopy
import unittest

from test_dir09_oracle import check, number
import test_tile_oracle21 as prior


STAGES, ORDER = prior.STAGES, prior.ORDER
VERSIONS = ("18","19","20")
stats = prior.stats


def qualification(reports19, reports20):
    """Use fully replayed DIR-19 and DIR-20 reports, not static estimates."""
    eligible = []
    for stage,key,reports in zip(STAGES,("vk37-1","stream37-1","batch37-1"),
                                 (reports19,reports19,reports20),strict=True):
        check(key in reports and reports[key]["accepted"]==6,"small tier")
        rows = reports[key]["rows"]
        check(len(rows)==6 and tuple(r["mode"] for r in rows)==ORDER,"qualification order")
        for r in rows:
            prior.coverage(r["first"],r["gap"])
            limit = 256 if stage=="vk512" else 4
            number(r["allocated"],prior.LEGACY[stage].geometry(37,341)["total_requested"],
                   limit<<20,True)
            if stage=="vk512":
                check(r["stream"] is None and r["wait"] is None,"resident timing")
            else:
                number(r["wait"],prior.EPS,r["submitWait"])
                number(r["stream"],r["submitWait"],r["toDrained"]+prior.EPS)
                check(("mappingAndPacking" in r)==(stage=="batch512"),"stream version")
        eligible.append(stage)
    return tuple(eligible)


def _account(raw, clock):
    b = raw["dir21_breakdown"]
    version = b["version"]
    check(raw["mode"]==clock["mode"]=="exact" and raw["negative_control"] is False,
          "normal observations only")
    size = b["host_unpack_bytes"]
    calls = b["host_unpack_calls"]
    unpack = b["host_unpack_ms"]
    check(size==raw["readback_bytes"] and size==(3 if version=="18" else 12)<<20,
          "unpack denominator")
    return dict(version=version,unpackMs=unpack,unpackCalls=calls,unpackBytes=size,
                msPerMiB=unpack*(1<<20)/size,callsPerMiB=calls*(1<<20)/size,
                bytesPerCall=size/calls,shareOfHost=unpack/b["host_components_ms"],
                shareOfSubtotal=unpack/b["total_cost_ms"],mapPack=b["host_components_ms"],
                subtotal=b["total_cost_ms"],submit=b["submit_to_wait_ms"],
                nestedWait=b["pure_wait_ms"],stream=clock["stream"],
                gToDrained=clock["toDrained"],processMs=clock["seconds"]*1000,
                transfer=b["total_transfer_bytes"],submits=b["submissions"],
                commands=raw["commands"],barriers=raw["barriers"],copies=raw.get("copies"),
                allocated=b["device_peak_bytes"],local=b["device_local_peak_bytes"],
                external=b["external_full_frame_bytes"] if version!="18" else None)


def batch(stage, entries, references):
    """A qualified stage stands alone. Do not pool failures or older runs."""
    report = prior.batch(stage,entries,references)
    report["exact"] = [_account(e["stats"],t) for e,t in
                       zip(entries[::5],report["normal"],strict=True)]
    return report


def compare(groups, references):
    """Complete reviewed groups, keyed by stage, and their CPU reference tables.
    Preserve the two exact positions separately. Versions run as blocks.
    No speed estimate from six arms or from a single selected position.
    """
    check(set(groups)==set(references)==set(STAGES), "three fresh groups")
    result = {k:batch(k,groups[k],references[k])["exact"] for k in STAGES}
    return dict(first=[result[k][0] for k in STAGES],last=[result[k][1] for k in STAGES],
                conclusive=False)


def _small(stage):
    resident = stage=="vk512"
    rows = [dict(mode=m,first=300+i,gap=120,allocated=1200000,toDrained=30,
                 stream=None if resident else 20,wait=None if resident else 10,
                 submitWait=17) for i,m in enumerate(ORDER)]
    if stage=="batch512":
        for row in rows:
            row["mappingAndPacking"] = [.2,.3,1,.5]
    return dict(accepted=6,rows=rows)


def _case(stage):
    geometry = prior.LEGACY[stage].geometry(512,512)
    counts = prior.DYNAMIC if stage=="batch512" else prior.MISMATCH
    refs,entries = {},[]
    for mode,n in zip(prior.resident.MODES,counts,strict=True):
        lines = [n//512+int(i<n%512) for i in range(512)]
        refs[mode] = dict(words=786432,different=n,
            x=prior.resident._regions(lines,geometry["x_seams"],1536),
            y=prior.resident._regions(lines,geometry["y_seams"],1536))
    for i,mode in enumerate(ORDER):
        r = prior._sample(stage,mode)
        row = dict(mode=mode,first=250+i,rows=85,submitMs=17,wallMs=30+i,
                   total=r["device_memory_peak_bytes"],local=r["device_local_peak_bytes"],
                   sample=dict(elapsedSec=9+i/100,gapMs=110),
                   allocations=[[a["requested_bytes"],a["allocation_bytes"],a["device_local"]]
                                for a in r["allocs"]])
        entries.append(dict(stats=r,row=row,proof=deepcopy(refs[mode])))
    return entries,refs


class Fair22(unittest.TestCase):
    def test_previous(self):
        a = {"vk37-1":_small("vk512"),"stream37-1":_small("stream512")}
        b = {"batch37-1":_small("batch512")}
        self.assertEqual(qualification(a,b),STAGES)
        self.assertRaises(ValueError,qualification,a,{})
        self.assertRaises(ValueError,qualification,a,{"batch37-1":a["stream37-1"]})
        b["batch37-1"]["rows"][0]["allocated"] = (4<<20)+1
        self.assertRaises(ValueError,qualification,a,b)

    def test_both_exact_positions(self):
        groups,refs = {},{}
        for stage in STAGES:
            groups[stage],refs[stage] = _case(stage)
        d = compare(groups,refs)
        self.assertEqual([x["version"] for x in d["first"]],list(VERSIONS))
        self.assertEqual([x["gToDrained"] for x in d["last"]],[35]*3)
        self.assertEqual([x["unpackCalls"] for x in d["first"]],[1,100,20])
        self.assertEqual([x["copies"] for x in d["first"]],[None,208,46])
        self.assertEqual([x["stream"] for x in d["first"]],[None,20,20])
        self.assertEqual([x["external"] for x in d["first"]],[None,9<<20,9<<20])
        self.assertEqual([x["msPerMiB"] for x in d["last"]],[.5/3,.5/12,.5/12])
        self.assertFalse(d["conclusive"])
        self.assertRaises(ValueError,compare,dict(groups,stream512=groups["batch512"]),refs)
        self.assertRaises(ValueError,compare,dict(groups,extra=[]),refs)
        del groups["vk512"]
        self.assertRaises(ValueError,compare,groups,refs)

    def test_exclusion(self):
        for k in STAGES:
            entries,refs = _case(k)
            self.assertRaises(ValueError,batch,k,entries[:-1],refs)
            self.assertRaises(ValueError,batch,k,entries[:-1]+entries[:1],refs)
            for idx,field,value in [(0,"flags",7),(5,"output_bytes",3145727),
                                    (1,"reset_x",False),(3,"active_mask",6)]:
                bad = deepcopy(entries)
                bad[idx]["stats"][field] = value
                self.assertRaises(ValueError,batch,k,bad,refs)
            for key,value in (("host_unpack_bytes",3),("host_unpack_calls",True),
                              ("total_cost_ms",29),("pure_wait_ms",18)):
                bad = deepcopy(entries)
                bad[5]["stats"]["dir21_breakdown"][key] = value
                self.assertRaises(ValueError,batch,k,bad,refs)
            entries[2]["proof"]["y"][3][-1] -= 1
            self.assertRaises(ValueError,batch,k,entries,refs)
