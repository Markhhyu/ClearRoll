"""Independent DIR-19 fixed Vulkan allocation checks against 2c0513c.

Synthetic evidence only. Full CPU references, tier order, handshake, fresh
processes and endpoint/seam controls remain those of DIR-18. Review each
implementation separately. Never compare the single-submit interval and
the host streaming interval as though they shared timing boundaries.
"""
from copy import deepcopy
import unittest

from test_dir09_oracle import check, flags, number
import test_tile_oracle18 as first


ORDER, TIERS, MODES = first.ORDER, first.TIERS, first.MODES
verify, wire, promotion = first.verify, first.wire, first.promotion
LIMIT = 4 << 20
PURPOSES = ("coeffs", "tile_a", "tile_b", "carry_slot_reused",
            "staging_upload", "staging_readback")
REUSE = ("tile_a_tile_b_reused_across_all_sweeps", "carry_slot_reused_across_tiles_and_axes",
         "staging_reused_per_tile", "external_plane_reused_in_place", "external_old_acc_in_place")
BARRIERS = ("upload_transfer_to_compute","carry_compute_to_compute_global",
            "compute_to_transfer","transfer_to_host")
BOUNDARY = ("host steady_clock per tile from immediately before vkQueueSubmit to immediately "
            "after vkWaitForFences, summed over all tile submissions; includes the submitted "
            "upload copies, barriers, compute dispatch, readback copy and fence wait; excludes "
            "host staging map/pack/unmap, DIR10_READY/G and DIR10_DRAINED/X handshake waits, "
            "final output/stats writes, CPU finite validation and vkQueueWaitIdle drain; it "
            "is submit-to-wait elapsed time, not pure fence wait")
STREAM = ("host steady_clock from immediately before first tile staging map/pack to "
          "immediately after final tile readback copy/unmap; includes per-tile host "
          "staging map/unmap, packing, submit, fence wait and readback/unpack; excludes "
          "handshake waits, final output/stats writes, CPU finite validation and "
          "vkQueueWaitIdle drain")


def schedule(w,h):
    """Axis, backwards, half-open range, contiguous bytes, input tile count.
    Three sweeps use one input. The last also needs the old accumulator.
    Each sweep returns one tile, never the carry buffer.
    """
    first.geometry(w,h)
    records = []
    for axis,n,lines,step in (("x",w,h,12), ("y",h,w,85)):
        tiles = [(a,min(n,a+step)) for a in range(0,n,step)]
        for backward in (False,True):
            for a,b in (reversed(tiles) if backward else tiles):
                records.append((axis,backward,a,b,12*lines*(b-a),1+int(backward and axis=="y")))
    return records


def geometry(w,h):
    g = first.geometry(w,h)
    strips = schedule(w,h)
    n = len(strips)
    sizes = [r[-2] for r in strips]
    slot = max(sizes)
    aligned = (slot+15)//16*16
    requested = [96, slot, slot, 72*max(w,h), 2*aligned+96, aligned]
    upload = 96+sum(size*r[-1] for size,r in zip(sizes,strips,strict=True))
    read = sum(sizes)
    g.update(commands=n, barriers=4*n, submissions=n, fence_waits=n,
             copies=1+sum(1+r[-1] for r in strips), upload_bytes=upload,
             readback_bytes=read, total_transfer_bytes=upload+read,
             external_full_frame_bytes=36*w*h, requested=requested,
             total_requested=sum(requested))
    return g


def _fields(w,h,mode):
    g = geometry(w,h)
    r = first._fields(w,h,mode)
    for key in ("commands","barriers","submissions","fence_waits","upload_bytes",
                "readback_bytes","total_transfer_bytes","copies","external_full_frame_bytes"):
        r[key] = g[key]
    r.update(prototype="iir19_budget_v1", single_submission=False, multi_submission=True,
             barriers_per_tile=4, barrier_breakdown=dict.fromkeys(BARRIERS,g["commands"]),
             coeffs_first_upload=True, coeffs_upload_count=1,
             tile_streaming=True, full_frame_external=True, allocation_count=6,
             buffer_count=6, fixed_vram_budget=True, budget_enforced=True, budget_ok=True,
             budget_bytes=LIMIT, requested_bytes_total=g["total_requested"],
             coeffs_upload_bytes=96, tile_upload_bytes=g["upload_bytes"]-96,
             tile_readback_bytes=g["readback_bytes"], external_arrays=["frame","old_acc","plane"])
    return r


def _equal(record,key,value):
    check(type(record.get(key)) is type(value) and record[key]==value, key)


def stats(raw,w,h,mode,wall_ms,elapsed_sec):
    """Raw stats of one completed, drained, byte-verified child. Include
    nonlocal staging in the 4 MiB bound. Host arrays are logical payloads,
    never estimates of committed memory, process peaks or free card memory.
    """
    g = geometry(w,h)
    for key,value in _fields(w,h,mode).items():
        _equal(raw,key,value)
    for key in ("x_seams","y_seams"):
        check(all(type(s) is int for s in raw[key]),"seam indices")
    for key in BARRIERS:
        _equal(raw["barrier_breakdown"],key,g["commands"])
    flags(raw["buffer_reuse"], REUSE)
    number(raw["max_buffers"],6,7,True)
    caps = raw["caps"]
    number(caps["max_storage_buffer_range"], max(g["requested"]), 2**32-1, True)
    number(caps["max_compute_work_group_size_x"],64,2**32-1,True)
    number(caps["max_compute_work_group_count_x"],(3*max(w,h)+63)//64,2**32-1,True)
    ceiling = number(caps["max_memory_allocation_size"], max(g["requested"]),2**64-1,True)
    check(len(raw["allocs"]) == 6, "six allocations")
    total = local = 0
    for item,name,size in zip(raw["allocs"], PURPOSES, g["requested"], strict=True):
        check(item["purpose"] == name and type(item["device_local"]) is bool, "buffer")
        check(item["device_local"] or name.startswith("staging_"), "storage")
        _equal(item,"requested_bytes",size)
        count = number(item["allocation_bytes"],size,min(ceiling,LIMIT-total),True)
        total += count
        if item["device_local"]:
            local += count
        for prefix in ("active","peak"):
            _equal(item,prefix+"_bytes_after",total)
            _equal(item,prefix+"_local_after",local)
    _equal(raw,"device_memory_peak_bytes",total)
    _equal(raw,"device_local_peak_bytes",local)
    _equal(raw,"budget_headroom_bytes",LIMIT-total)
    _equal(raw,"total_device_plus_external_peak_bytes",total+g["external_full_frame_bytes"])
    t = raw["timing"]
    _equal(t,"boundary",BOUNDARY)
    _equal(t,"stream_wall_boundary",STREAM)
    _equal(t,"timing_is_pure_wait",False)
    _equal(t,"submit_count",g["submissions"])
    _equal(t,"fence_wait_count",g["fence_waits"])
    times = first.clocks(t["stream_wall_ms"],wall_ms,elapsed_sec)
    submit_wait = number(t["elapsed_ms"],.000001,times[0])
    number(t["fence_wait_ms_total"],.000001,submit_wait)
    return times


def _sample(w,h,mode,extra=0):
    g = geometry(w,h)
    r = _fields(w,h,mode)
    r.update(max_buffers=7,buffer_reuse=dict.fromkeys(REUSE,True),allocs=[],
             caps=dict(max_storage_buffer_range=1<<24,max_memory_allocation_size=1<<24,
                       max_compute_work_group_size_x=64,max_compute_work_group_count_x=128),
             timing=dict(boundary=BOUNDARY,elapsed_ms=17,fence_wait_ms_total=10,
                         stream_wall_ms=20,stream_wall_boundary=STREAM,timing_is_pure_wait=False,
                         submit_count=g["submissions"],fence_wait_count=g["fence_waits"]))
    total = local = 0
    for name,n in zip(PURPOSES,g["requested"],strict=True):
        device = name!="staging_readback"
        size = n if device else n+extra
        total += size
        if device:
            local += size
        r["allocs"].append(dict(purpose=name, requested_bytes=n, allocation_bytes=size,
            device_local=device, active_bytes_after=total, peak_bytes_after=total,
            active_local_after=local, peak_local_after=local))
    r.update(device_memory_peak_bytes=total,device_local_peak_bytes=local,
             budget_headroom_bytes=LIMIT-total,
             total_device_plus_external_peak_bytes=total+g["external_full_frame_bytes"])
    return r


class Streaming19(unittest.TestCase):
    def test_two_tiers(self):
        for (w,h), expected in zip(TIERS, (
                (18,72,42,270264,1362732,454212),
                (100,400,208,2648256,28311648,9437184)), strict=True):
            g = geometry(w,h)
            self.assertEqual(tuple(g[k] for k in ("commands","barriers","copies",
                             "total_requested","total_transfer_bytes","external_full_frame_bytes")),
                             expected)
            for mode in MODES:
                self.assertEqual(stats(_sample(w,h,mode),w,h,mode,30,9),(20,30,9))
            seq = schedule(w,h)
            for axis,limit,tail in (("x",w,g["tail_x"]),("y",h,g["tail_y"])):
                a = [r[2:4] for r in seq if r[0]==axis and not r[1]]
                b = [r[2:4] for r in seq if r[0]==axis and r[1]]
                self.assertEqual(a[-1],(limit-tail,limit))
                self.assertEqual(a,b[::-1])
                self.assertEqual([i for x,y in a for i in range(x,y)],list(range(limit)))
        self.assertRaises(ValueError,geometry,512,341)

    def test_actual_budget(self):
        extra = LIMIT-2648256
        r = _sample(512,512,"exact",extra)
        self.assertEqual(stats(r,512,512,"exact",50,9),(20,50,9))
        # The overage is exclusively on nonlocal staging. All totals agree.
        self.assertRaises(ValueError,stats,_sample(512,512,"exact",extra+1),512,512,"exact",50,9)
        for key,value in (("allocation_count",7),("budget_headroom_bytes",1),
                          ("allocs",r["allocs"][:-1]),("device_local_peak_bytes",LIMIT),
                          ("budget_ok",1),("external_full_frame_bytes",0)):
            self.assertRaises(ValueError,stats,dict(r,**{key:value}),512,512,"exact",50,9)
        for key in ("allocation_bytes","requested_bytes","active_bytes_after","peak_local_after"):
            bad = deepcopy(r)
            bad["allocs"][3][key] -= 1
            self.assertRaises(ValueError,stats,bad,512,512,"exact",50,9)

    def test_time_and_transfer(self):
        r = _sample(37,341,"reset-y")
        for key,value in (("commands",17),("barriers",54),("copies",41),("submissions",1),
                          ("barrier_breakdown",dict.fromkeys(BARRIERS,17)),
                          ("coeffs_first_upload",1),("coeffs_upload_count",True),
                          ("fence_waits",17),("total_transfer_bytes",454308),
                          ("upload_bytes",96+4*151404),("tile_readback_bytes",0),
                          ("single_submission",True),("reset_y",1),("x_tail",0)):
            self.assertRaises(ValueError,stats,dict(r,**{key:value}),37,341,"reset-y",30,9)
        for key,value in (("boundary",first.BOUNDARY),("elapsed_ms",21),
                          ("stream_wall_ms",31),("timing_is_pure_wait",True),
                          ("stream_wall_boundary",BOUNDARY),("fence_wait_ms_total",18),
                          ("submit_count",17),("fence_wait_count",19),
                          ("fence_wait_ms_total",20.1),("elapsed_ms",float("nan"))):
            t = dict(r["timing"],**{key:value})
            self.assertRaises(ValueError,stats,dict(r,timing=t),37,341,"reset-y",30,9)
        self.assertRaises(ValueError,stats,r,37,341,"exact",30,9)
        self.assertRaises(ValueError,stats,r,37,341,"reset-y",30,101)
