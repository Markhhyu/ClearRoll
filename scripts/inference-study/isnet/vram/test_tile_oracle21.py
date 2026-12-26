"""DIR-21 independent checks for the three instrumented 512² baselines.

Pure synthetic data only. Prior per-mode comparisons and device admission
still apply. Caller checks the locked shader/input pair, original mode bytes
and external ownership in place. A new implementation needs its own tiers.
"""
from copy import deepcopy
import unittest

from test_dir09_oracle import check, number
from test_oracle19 import coverage
import test_tile_oracle18 as resident
import test_tile_oracle19 as streaming
import test_tile_oracle20 as batched


ORDER = resident.ORDER
STAGES = ("vk512","stream512","batch512")
LEGACY = dict(zip(STAGES,(resident,streaming,batched),strict=True))
PROTOTYPE = dict(zip(STAGES,("iir18_tiled_v1","iir19_budget_v1","iir20_dynamic_batch_v1"),strict=True))
MISMATCH = (0,786432,689312)
DYNAMIC = (0,614387,613140)


def _reference(stage, mode, record, expected):
    """External CPU tables are frozen independently. Verify the correct
    geometry on both axes even for an exact plane with zero changes.
    """
    check(record==expected, "mode reference")
    g = LEGACY[stage].geometry(512,512)
    counts = DYNAMIC if stage=="batch512" else MISMATCH
    changed = counts[resident.MODES.index(mode)]
    n = number(record["words"],786432,786432,True)
    number(record["different"],changed,changed,True)
    for axis in ("x","y"):
        regions = resident._regions([0]*512,g[axis+"_seams"],1536)
        for row,ref in zip(record[axis],regions,strict=True):
            check(len(row)==4 and all(type(x) is int for x in row) and row[:3]==ref[:3],
                  "endpoints/seams/tail")
            number(row[3],max(0,changed+ref[2]-n),min(changed,ref[2]),True)
        if mode=="reset-"+axis:
            check(all(a[3]+b[3]>0 for a,b in
                      zip(record[axis][3::2],record[axis][4::2],strict=True)), "missed seam")


def batch(stage, entries, references):
    """Check all six freshly launched entries. Only the first and last
    are ordinary performance observations. Review warnings separately.
    """
    check(stage in STAGES and len(entries)==6, "whole baseline group")
    check(set(references)==set(resident.MODES), "three references")
    rows, clocks, warnings = [], [], []
    for item,mode in zip(entries,ORDER,strict=True):
        raw,row = item["stats"],item["row"]
        check(raw["prototype"]==PROTOTYPE[stage] and row["mode"]==mode and row not in rows,
              "baseline, order and uniqueness")
        _reference(stage,mode,item["proof"],references[mode])
        sample = row["sample"]
        warnings.append(coverage(row["first"],sample["gapMs"]))
        check(row["rows"]==85 and row["submitMs"]==raw["timing"]["elapsed_ms"] and
              row["local"]==raw["device_local_peak_bytes"] and
              row["total"]==raw["device_memory_peak_bytes"], "host summary")
        check(row["allocations"]==[[a["requested_bytes"],a["allocation_bytes"],a["device_local"]]
                                   for a in raw["allocs"]], "allocation details")
        clocks.append(stats(raw,512,512,mode,row["wallMs"],sample["elapsedSec"]))
        rows.append(row)
    return dict(accepted=6,normal=[clocks[0],clocks[-1]],warnings=warnings,
                processes=sum(r["sample"]["elapsedSec"] for r in rows))

# The 18 upload is before READY. The readback and queue drain are after
# the fence. Its subtotal is not a stream clock. For 19 and 20 the pack
# timers include the first coefficient copy but pack counts exclude it.
FRAME = 512*512*12
HOST = ("host_map_ms","host_unmap_ms","host_pack_ms","host_unpack_ms")
TIMES = HOST+("host_components_ms","submit_to_wait_ms","pure_wait_ms",
             "total_cost_ms","stream_wall_ms")
EPS = .000001


def _budget(stage,raw):
    streaming_stage = stage!="vk512"
    version,submits,maps,packs,unpacks = {
        "vk512":("18",1,2,1,1),
        "stream512":("19",100,200,107,100),
        "batch512":("20",14,2,25,20),
    }[stage]
    upload = (5 if streaming_stage else 2)*FRAME+96
    download = (4 if streaming_stage else 1)*FRAME
    external = 3*FRAME if streaming_stage else 0
    peak = raw["device_memory_peak_bytes"]
    return dict(version=version,submissions=submits,fence_waits=submits,
                host_map_calls=maps,host_unmap_calls=maps,host_pack_calls=packs,
                host_pack_bytes=upload-96 if streaming_stage else upload,
                host_unpack_calls=unpacks,host_unpack_bytes=download,
                write_transfer_bytes=upload,read_transfer_bytes=download,
                total_transfer_bytes=upload+download,stream_wall_available=streaming_stage,
                device_peak_bytes=peak,device_local_peak_bytes=raw["device_local_peak_bytes"],
                external_full_frame_bytes=external,external_full_frame_measured=streaming_stage,
                total_device_plus_external_peak_bytes=peak+external,
                budget_bytes=(4 if streaming_stage else 256)<<20)


def stats(raw,w,h,mode,wall_ms,elapsed_sec):
    check(type(w) is type(h) is int and w==h==512, "baseline dimensions")
    stages = [key for key,value in PROTOTYPE.items() if value==raw["prototype"]]
    check(len(stages)==1, "prototype")
    stage = stages[0]
    LEGACY[stage].stats(raw,w,h,mode,wall_ms,elapsed_sec)
    check(not {"device_name","input_file","output_file"}.intersection(raw),"metadata")
    init = raw["startup_ms"]
    check(type(init) is list and len(init)==4, "start sequence")
    previous = EPS
    for stamp in init:
        previous = number(stamp,previous,elapsed_sec*1000)
    check(previous+7450+wall_ms<=elapsed_sec*1000+1, "ready, observation holds and drain")
    b,t = raw["dir21_breakdown"],raw["timing"]
    expected = _budget(stage,raw)
    check(type(b) is dict and set(b)==set(expected).union(TIMES), "breakdown fields")
    for name,value in expected.items():
        check(type(b[name]) is type(value) and b[name]==value, name)
    for key in TIMES:
        number(b[key],EPS,1000*elapsed_sec)
    submit = b["submit_to_wait_ms"]
    wait = b["pure_wait_ms"]
    check(wait<=submit==t["elapsed_ms"],"nested fence")
    parts = [b[key] for key in HOST]
    host = sum(parts)
    cost = host+submit
    check(abs(b["host_components_ms"]-host)<=EPS and
          abs(b["total_cost_ms"]-cost)<=EPS, "non-overlapping subtotals")
    stream = None
    if stage=="vk512":
        check(b["stream_wall_ms"]==b["total_cost_ms"] and "stream_wall_ms" not in t,
              "unavailable stream clock")
        # Map/unmap cover both sides of G. Only the pack is known to
        # precede READY. Only the unpack and submit are known to follow G.
        check(parts[2]<=init[-1]-init[2]+EPS and submit+parts[3]<=wall_ms+EPS and
              cost<=init[-1]-init[2]+wall_ms+EPS, "resident windows")
    else:
        stream = b["stream_wall_ms"]
        check(stream==t["stream_wall_ms"] and wait==t["fence_wait_ms_total"] and
              cost<=stream+EPS and b["total_cost_ms"]<=stream+EPS,"stream window")
        if stage=="batch512":
            keys = ("map_ms_total","unmap_ms_total","host_pack_ms_total","host_unpack_ms_total")
            check(t["host_pack_includes_first_coeff_load"] is True, "coefficient copy")
            for key,value in zip(keys,parts,strict=True):
                check(number(t[key],EPS,stream)==value, key)
    return dict(mode=mode,initialization=init,submitWait=submit,wait=wait,
                mappingAndPacking=parts,subtotal=cost,stream=stream,
                toDrained=wall_ms,seconds=elapsed_sec)


def _sample(stage,mode="exact"):
    module = LEGACY[stage]
    if stage=="vk512":
        r = resident._fields(512,512,mode)
        g = resident.geometry(512,512)
        reuse = ("plane_horizontal_then_vertical_forward",
                 "carry_slot_horizontal_vertical_forward_backward","old_acc_inplace_final_output")
        r.update(allocs=[],buffer_reuse=dict.fromkeys(reuse,True),
                 caps=dict(max_storage_buffer_range=1<<24,max_memory_allocation_size=1<<24,
                           max_compute_work_group_size_x=64,max_compute_work_group_count_x=128),
                 timing=dict(boundary=resident.BOUNDARY,elapsed_ms=17))
        total = local = 0
        for name,n in zip(resident.PURPOSES,g["requested"],strict=True):
            device = not name.startswith("staging_")
            total += n
            local += n if device else 0
            r["allocs"].append(dict(purpose=name,requested_bytes=n,allocation_bytes=n,
                device_local=device,active_bytes_after=total,peak_bytes_after=total,
                active_local_after=local,peak_local_after=local))
        r.update(device_memory_peak_bytes=total,device_local_peak_bytes=local)
    else:
        r = module._sample(512,512,mode)
        if stage=="batch512":
            r["timing"].update(map_ms_total=.2,unmap_ms_total=.3,host_pack_ms_total=1,
                               host_unpack_ms_total=.5,host_pack_includes_first_coeff_load=True)
    r["startup_ms"] = [1,2,3,10]
    r["dir21_breakdown"] = dict(_budget(stage,r),submit_to_wait_ms=17,pure_wait_ms=10,
        host_map_ms=.2,host_unmap_ms=.3,host_pack_ms=1,host_unpack_ms=.5,
        host_components_ms=2,total_cost_ms=19,stream_wall_ms=19 if stage=="vk512" else 20)
    return r


class Tile21(unittest.TestCase):
    def test_boundaries(self):
        for stage,requested,transfer,submits in (
                ("vk512",18911424,9437280,1),("stream512",2648256,28311648,100),
                ("batch512",3907776,28311648,14)):
            for mode in resident.MODES:
                r = _sample(stage,mode)
                self.assertEqual((r["device_memory_peak_bytes"],r["total_transfer_bytes"],
                                  r["submissions"]),(requested,transfer,submits))
                result = stats(r,512,512,mode,30,9)
                self.assertEqual(result["stream"],None if stage=="vk512" else 20)
                self.assertEqual(result["subtotal"],19)
                self.assertRaises(ValueError,stats,r,512,512,mode,30,7.48)
                self.assertRaises(ValueError,stats,r,37,341,mode,30,9)
                self.assertRaises(ValueError,stats,dict(r,startup_ms=[1,5,4,6]),512,512,mode,30,9)

    def test_no_double_count_or_missing_fields(self):
        for stage in STAGES:
            r = _sample(stage)
            for key in r["dir21_breakdown"]:
                changed = deepcopy(r)
                del changed["dir21_breakdown"][key]
                self.assertRaises(ValueError,stats,changed,512,512,"exact",30,9)
            b = r["dir21_breakdown"]
            for key,value in (("pure_wait_ms",17.0001),("submit_to_wait_ms",16),
                              ("host_pack_calls",True),("total_cost_ms",29),
                              ("host_map_ms",float("nan")),("host_components_ms",2.001),
                              ("host_pack_bytes",b["host_pack_bytes"]+96),
                              ("external_full_frame_measured",int(b["external_full_frame_measured"])),
                              ("version",int(b["version"])),("stream_wall_available",1),
                              ("device_peak_bytes",b["device_local_peak_bytes"]),
                              ("total_device_plus_external_peak_bytes",b["device_peak_bytes"]+1)):
                changed = dict(r,dir21_breakdown=dict(b,**{key:value}))
                self.assertRaises(ValueError,stats,changed,512,512,"exact",30,9)

    def test_resident_pack_before_ready(self):
        r = _sample("vk512")
        # Upload precedes G. The subtotal can exceed G to DRAINED.
        self.assertEqual(stats(r,512,512,"exact",18,9)["subtotal"],19)
        self.assertRaises(ValueError,stats,r,512,512,"exact",17.4,9)
        r["startup_ms"][-1] = 3.5
        self.assertRaises(ValueError,stats,r,512,512,"exact",30,9)

    def test_stream_timing(self):
        for stage in STAGES[1:]:
            r = _sample(stage)
            r["timing"]["stream_wall_ms"] = 18.999
            r["dir21_breakdown"]["stream_wall_ms"] = 18.999
            self.assertRaises(ValueError,stats,r,512,512,"exact",30,9)
        r = _sample("batch512")
        r["timing"].update(map_ms_total=.3,unmap_ms_total=.2)
        self.assertRaises(ValueError,stats,r,512,512,"exact",30,9)

    def test_complete_order(self):
        for stage in STAGES:
            g = LEGACY[stage].geometry(512,512)
            counts = DYNAMIC if stage=="batch512" else MISMATCH
            # Synthetic summary only. The caller checks all actual words in place.
            refs = {}
            for mode,n in zip(resident.MODES,counts,strict=True):
                lines = [n//512+int(i<n%512) for i in range(512)]
                refs[mode] = dict(words=786432,different=n,
                    x=resident._regions(lines,g["x_seams"],1536),
                    y=resident._regions(lines,g["y_seams"],1536))
            entries = []
            for i,mode in enumerate(ORDER):
                r = _sample(stage,mode)
                row = dict(mode=mode,first=250+i,rows=85,submitMs=17,wallMs=30+i,
                           total=r["device_memory_peak_bytes"],local=r["device_local_peak_bytes"],
                           sample=dict(elapsedSec=9,gapMs=110),
                           allocations=[[a["requested_bytes"],a["allocation_bytes"],a["device_local"]]
                                        for a in r["allocs"]])
                entries.append(dict(stats=r,row=row,proof=refs[mode]))
            result = batch(stage,entries,refs)
            self.assertEqual([item["toDrained"] for item in result["normal"]],[30,35])
            self.assertEqual(result["warnings"],[(False,False)]+[(True,False)]*5)
            self.assertRaises(ValueError,batch,stage,entries[:-1],refs)
            self.assertRaises(ValueError,batch,stage,entries[:-1]+entries[:1],refs)
            changed = deepcopy(entries)
            changed[2]["proof"]["y"][3][-1] -= 1
            self.assertRaises(ValueError,batch,stage,changed,refs)
