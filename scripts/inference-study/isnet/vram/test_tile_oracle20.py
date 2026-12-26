"""DIR-20 independent synthetic batched-stream controls against 3d53288.

Reuse DIR-18 wire and exact CPU input. Regenerate BOTH 512 reset planes
at the new 105-pixel boundaries. The header retains legacy 85-row strips.
No device access. Comparisons across implementations are descriptive.
"""
from copy import deepcopy
import struct
import unittest

from test_dir09_oracle import check, flags, number
import test_tile_oracle19 as prev


first = prev.first
ORDER, TIERS, MODES = prev.ORDER, prev.TIERS, prev.MODES
wire, LIMIT = prev.wire, prev.LIMIT
MARGIN = 256 << 10
REUSE = ("tile_a_tile_b_reused_across_batches", "carry_slot_reused_across_tiles_and_axes",
         "staging_slots_reused_across_batches", "external_plane_reused_in_place",
         "external_old_acc_in_place")
BOUNDARY = ("host steady_clock per submission from immediately before vkQueueSubmit to immediately "
            "after vkWaitForFences, summed over all batched submissions; includes the submitted "
            "upload copies, barriers, compute dispatches, readback copies and fence wait; excludes "
            "host persistent map/unmap, staging packing/unpacking, DIR10_READY/G and DIR10_DRAINED/X "
            "handshake waits, final output/stats writes, CPU finite validation and vkQueueWaitIdle "
            "drain; it is submit-to-wait elapsed time, not pure fence wait")
STREAM = ("host steady_clock from immediately before persistent staging map to immediately after "
          "final readback unmap; includes persistent staging map/unmap, per-batch host staging "
          "packing/unpacking, vkQueueSubmit, vkWaitForFences, submitted copies/barriers/dispatches; "
          "excludes handshake waits, final output/stats writes, CPU finite validation and "
          "vkQueueWaitIdle drain")


def geometry(w,h):
    first.geometry(w,h)
    # At 512 each additional pixel per strip costs six aligned 6144-byte
    # slices. Allocation padding must still fit the hard 4 MiB ceiling.
    carry = 72*max(w,h)
    side = (LIMIT-MARGIN-192-carry)//(6*12*max(w,h))
    tx,ty = (12,85) if w==37 else (side,side)
    x,y = list(range(tx,w,tx)),list(range(ty,h,ty))
    nx,ny = len(x)+1,len(y)+1
    slot = 12*max(tx*h,ty*w)
    step = (slot+15)//16*16
    req = [96,slot,slot,carry,2*step+96,2*step]
    check(sum(req)+MARGIN<=LIMIT,"requested headroom")
    # Each horizontal sweep and forward vertical sweep can pair two
    # tiles. Reverse vertical needs both upload slots for one tile.
    c = 2*(nx+ny)
    pairs = 2*(nx//2)+ny//2
    submits = c-pairs
    p = 12*w*h
    return dict(width=w,height=h,tile_x=tx,tile_y=ty,x_tiles=nx,y_tiles=ny,
                tail_x=w-x[-1],tail_y=h-y[-1],x_seams=x,y_seams=y,
                words=p//4,requested=req,total_requested=sum(req),pairs=pairs,
                commands=c,barriers=4*c,submissions=submits,fence_waits=submits,
                copies=1+2*c+ny,upload_bytes=96+5*p,readback_bytes=4*p,
                total_transfer_bytes=96+9*p,external_full_frame_bytes=3*p)


def verify(expected,actual,width,height,mode,baseline):
    g = geometry(width,height)
    if width==37:
        return first.verify(expected,actual,width,height,mode,baseline)
    check(mode in MODES,"mode")
    n = g["words"]
    first._finite(baseline,n)
    first._finite(expected,n)
    check(type(actual) is bytes and actual==expected and (actual==baseline)==(mode=="exact"),
          "wrong reference or ineffective reset")
    x,y = [0]*width,[0]*height
    if mode!="exact":
        for i,(a,b) in enumerate(zip(struct.iter_unpack("<I",actual),
                                     struct.iter_unpack("<I",baseline),strict=True)):
            if a!=b:
                row,col = divmod(i//3,width)
                x[col] += 1
                y[row] += 1
        axis = mode[-1]
        counts = x if axis=="x" else y
        check(all(counts[s]+counts[s-1] for s in g[axis+"_seams"]),"missed reset")
    return dict(words=n,different=sum(x),x=first._regions(x,g["x_seams"],3*height),
                y=first._regions(y,g["y_seams"],3*width))


def _fields(w,h,mode):
    # Keep strip_rows=85 from the input. strip_count follows
    # the dispatch grid. Recalculate all geometry-dependent properties.
    g = geometry(w,h)
    r = prev._fields(w,h,mode)
    for k in g.keys() & r.keys():
        r[k] = g[k]
    _,tile,_,carry,up,down = g["requested"]
    nx,ny,c = g["x_tiles"],g["y_tiles"],g["commands"]
    p = 12*w*h
    packing = dict(map_calls=2,unmap_calls=2,host_pack_calls=c+ny,host_pack_bytes=5*p,
                   host_unpack_calls=c,host_unpack_bytes=4*p)
    dynamic = dict(mode="dir19_qualification_anchor" if w==37 else "budget_maximized_dynamic",
                   dynamic=w==512,budget_bytes=LIMIT,budget_safety_margin_bytes=MARGIN,
                   max_tile_bytes=tile,slot_stride=down//2,carry_bytes=carry,
                   staging_upload_bytes=up,staging_readback_bytes=down,
                   requested_total_bytes=g["total_requested"],
                   requested_headroom_bytes=LIMIT-g["total_requested"],
                   x_tiles=nx,y_tiles=ny,x_tail=g["tail_x"],y_tail=g["tail_y"])
    batches = dict(max_batch_tiles=2,batched_submissions=g["pairs"],
                   single_tile_submissions=c-2*g["pairs"],
                   submissions_formula="2*ceil(x_tiles/2)+ceil(y_tiles/2)+y_tiles",
                   vertical_backward_batch_size=1,persistent_staging_mapping=True,
                   staging_upload_slots=2,staging_readback_slots=2,**packing)
    r.update(strip_count=ny,prototype="iir20_dynamic_batch_v1",dynamic_tiling=dynamic,batching=batches,
             max_buffers=7,persistent_mapping=True,**packing,
             x_tail=g["tail_x"],y_tail=g["tail_y"],horizontal_forward_dispatches=nx,
             horizontal_backward_dispatches=nx,vertical_forward_dispatches=ny,
             vertical_backward_dispatches=ny,requested_bytes_total=g["total_requested"],
             total_groups=2*(nx*r["groups_per_horizontal_dispatch"]+ny*r["groups_per_vertical_dispatch"]),
             barrier_breakdown=dict.fromkeys(prev.BARRIERS,c),
             external_streaming_logical_bytes=3*p,external_full_frame_is_process_peak=False,
             write_final_output_serialization_bytes=p,write_final_output_serialization_excluded=True,
             total_device_plus_external_is_process_peak=False,plane_alive_during_write_final_output=True,
             timeouts=dict(handshake_seconds=30,fence_seconds=30,total_stream_seconds=100))
    return r


def _expect(raw,values):
    for k,v in values.items():
        prev._equal(raw,k,v)
        if type(v) is dict:
            _expect(raw[k],v)
        if type(v) is list:
            check(all(type(a) is type(b) for a,b in zip(raw[k],v,strict=True)),k)


def stats(raw,w,h,mode,wall_ms,elapsed_sec):
    g = geometry(w,h)
    _expect(raw,_fields(w,h,mode))
    flags(raw["buffer_reuse"],REUSE)
    cap = raw["caps"]
    number(cap["max_storage_buffer_range"],max(g["requested"]),2**32-1,True)
    number(cap["max_compute_work_group_count_x"],(3*max(w,h)+63)//64,2**32-1,True)
    number(cap["max_compute_work_group_size_x"],64,2**32-1,True)
    maximum = number(cap["max_memory_allocation_size"],max(g["requested"]),2**64-1,True)
    total = local = 0
    check(len(raw["allocs"])==6,"allocation count")
    for i,(a,name,n) in enumerate(zip(raw["allocs"],prev.PURPOSES,g["requested"],strict=True)):
        _expect(a,dict(purpose=name,requested_bytes=n))
        check(type(a["device_local"]) is bool and (i>=4 or a["device_local"]),"storage")
        count = number(a["allocation_bytes"],n,min(maximum,LIMIT-total),True)
        total += count
        local += count if a["device_local"] else 0
        _expect(a,dict(active_bytes_after=total,peak_bytes_after=total,
                       active_local_after=local,peak_local_after=local))
    _expect(raw,dict(device_memory_peak_bytes=total,device_local_peak_bytes=local,
                     budget_headroom_bytes=LIMIT-total,
                     total_device_plus_external_peak_bytes=total+g["external_full_frame_bytes"]))
    t = raw["timing"]
    _expect(t,dict(boundary=BOUNDARY,stream_wall_boundary=STREAM,timing_is_pure_wait=False,
                   submit_count=g["submissions"],fence_wait_count=g["fence_waits"]))
    clocks = first.clocks(t["stream_wall_ms"],wall_ms,elapsed_sec)
    elapsed = number(t["elapsed_ms"],.000001,clocks[0])
    number(t["fence_wait_ms_total"],.000001,elapsed)
    return clocks


def _sample(w,h,mode,extra=0):
    g = geometry(w,h)
    r = prev._sample(w,h,mode)
    r.update(_fields(w,h,mode))
    r["buffer_reuse"] = dict.fromkeys(REUSE,True)
    r["timing"].update(boundary=BOUNDARY,stream_wall_boundary=STREAM,
                       submit_count=g["submissions"],fence_wait_count=g["submissions"])
    total = local = 0
    for a,n in zip(r["allocs"],g["requested"],strict=True):
        actual = n if a["device_local"] else n+extra
        total += actual
        local += actual if a["device_local"] else 0
        a.update(requested_bytes=n,allocation_bytes=actual,active_bytes_after=total,
                 peak_bytes_after=total,active_local_after=local,peak_local_after=local)
    r.update(device_memory_peak_bytes=total,device_local_peak_bytes=local,
             budget_headroom_bytes=LIMIT-total,
             total_device_plus_external_peak_bytes=total+g["external_full_frame_bytes"])
    return r


class Batched20(unittest.TestCase):
    def test_two_tiers(self):
        for (w,h),expected in zip(TIERS,(
                (12,85,1,1,18,72,12,42,319368,1362732,454212),
                (105,105,92,92,20,80,14,46,3907776,28311648,9437184)),strict=True):
            g = geometry(w,h)
            self.assertEqual(tuple(g[k] for k in (
                "tile_x","tile_y","tail_x","tail_y","commands","barriers","submissions",
                "copies","total_requested","total_transfer_bytes","external_full_frame_bytes")),
                expected)
            self.assertEqual(g["pairs"],6)
            for mode in MODES:
                self.assertEqual(stats(_sample(w,h,mode),w,h,mode,30,9),(20,30,9))
        self.assertGreater(3907776+6*6144+MARGIN,LIMIT)
        self.assertRaises(ValueError,geometry,341,37)

    def test_budget_and_counts(self):
        extra = LIMIT-3907776
        r = _sample(512,512,"exact",extra)
        def run(row):
            stats(row,512,512,"exact",30,9)
        run(r)
        self.assertRaises(ValueError,run,_sample(512,512,"exact",extra+1))
        self.assertRaises(ValueError,run,prev._sample(512,512,"exact"))
        for key,value in (("strip_count",7),("strip_rows",105),("map_calls",20),
                          ("budget_headroom_bytes",1),("host_pack_calls",20),
                          ("commands",100),("copies",45),("submissions",13),
                          ("y_seams",[105,210,315]),("x_tail",105),
                          ("external_full_frame_is_process_peak",True),
                          ("total_transfer_bytes",9437280),("allocation_count",7)):
            self.assertRaises(ValueError,run,dict(r,**{key:value}))
        for section,key,value in (("batching","vertical_backward_batch_size",True),
                                  ("batching","single_tile_submissions",7),
                                  ("dynamic_tiling","budget_safety_margin_bytes",0),
                                  ("barrier_breakdown","carry_compute_to_compute_global",19),
                                  ("timing","fence_wait_ms_total",18),
                                  ("timing","stream_wall_ms",31),
                                  ("timing","elapsed_ms",21),
                                  ("timing","submit_count",20)):
            bad = deepcopy(r)
            bad[section][key] = value
            self.assertRaises(ValueError,run,bad)

    def test_new_seams(self):
        # Sparse bit differences test region accounting alone.
        blank = bytes(12*512*512)
        for axis in ("x","y"):
            plane = bytearray(blank)
            mode = "reset-"+axis
            for s in (105,210,315,420):
                plane[12*s*(512 if axis=="y" else 1)] = 1
            bits = bytes(plane)
            result = verify(bits,bits,512,512,mode,blank)
            self.assertEqual(result["different"],4)
            self.assertEqual(result[axis][2],[420,512,92*1536,1])
            self.assertRaises(ValueError,verify,bits,bits,512,512,"exact",blank)
            self.assertRaises(ValueError,verify,bits,blank,512,512,mode,blank)
            plane[12*210*(512 if axis=="y" else 1)] = 0
            self.assertRaises(ValueError,verify,bytes(plane),bytes(plane),512,512,mode,blank)
