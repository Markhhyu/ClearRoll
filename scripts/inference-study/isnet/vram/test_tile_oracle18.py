"""DIR-18 synthetic IIR witnesses on 3fbc73c. No device or file access.

Verify a distinct CPU plane for each mode. Both directions restart at
the local tile edge in a reset. A mismatch against the normal output
alone is insufficient. The slot is reused across all four sweeps, so
output comparisons cannot certify intermediate state words directly.
"""
import math
import struct
import unittest

from test_dir09_oracle import check, flags, number
import test_tile_oracle17 as tiny


TIERS = ((37, 341), (512, 512))
MODES = ("exact", "reset-x", "reset-y")
ORDER = MODES + MODES[::-1]
TX, TY = 12, 85
PURPOSES = ("coeffs", "input_frame", "old_acc_inplace", "plane_horiz_vert_inplace",
            "carry_slot_reused", "staging_upload", "staging_readback")
BOUNDARY = (
    "host steady_clock from immediately before vkQueueSubmit to immediately "
    "after vkWaitForFences; includes upload copies, all tiled compute dispatches "
    "and final-output copy; DIR10_READY/G and DIR10_DRAINED/X handshake waits, "
    "CPU map, finite validation, file writes and vkQueueWaitIdle drain are outside the timer")


def geometry(w, h):
    check(type(w) is type(h) is int and (w, h) in TIERS, "tier")
    nx, ny = (w+TX-1)//TX, (h+TY-1)//TY
    p = 12*w*h
    aligned = ((p+15)//16)*16
    buffers = [96, p, p, p, 72*max(w, h), 96+2*aligned, aligned]
    commands = 2*(nx+ny)
    return dict(width=w, height=h, tile_x=TX, tile_y=TY, x_tiles=nx, y_tiles=ny,
                tail_x=w-(nx-1)*TX, tail_y=h-(ny-1)*TY,
                x_seams=list(range(TX, w, TX)), y_seams=list(range(TY, h, TY)),
                commands=commands, barriers=commands+3, submissions=1,
                words=p//4, requested=buffers, total_requested=sum(buffers))


def small_reference():
    """Untiled and two independent CPU controls via DIR-11 column passes.
    For reset-x, transpose before cutting columns. For reset-y, use the
    unmodified horizontal plane. Each chunk has its own two endpoint seeds.
    """
    inputs = tiny.fixture()
    ref = tiny.reference(inputs)
    planes = {"exact": tiny.words(ref[0]["output"], tiny.N)}
    for axis in ("x", "y"):
        planes["reset-"+axis] = tiny.words(tiny.reset_axis(inputs, ref, axis), tiny.N)
    check(len(set(planes.values())) == 3, "degenerate controls")
    return planes


def _finite(data, words):
    check(type(data) is bytes and len(data) == 4*words, "plane size")
    check(all(math.isfinite(v) for v, in struct.iter_unpack("<f", data)), "nonfinite")


def wire(source167, actual, w, h):
    """Only the strip height may change from the locked 167-row CPU input."""
    g = geometry(w, h)
    check(type(source167) is type(actual) is bytes and
          len(source167) == len(actual) == 136+8*g["words"], "wire size")
    check(struct.unpack_from("<8s5I3f", source167) ==
          (b"IIR10IN1", 1, w, h, 167, 15, .25, .5, .75), "wire header")
    check(actual[:20] == source167[:20] and struct.unpack_from("<I", actual, 20)[0] == TY
          and memoryview(actual)[24:] == memoryview(source167)[24:], "changed input")
    _finite(actual[40:], 24+2*g["words"])


def _regions(changes, edges, line_words):
    n = len(changes)
    bounds = [(0, 1), (n-1, n), (edges[-1], n)]
    for edge in edges:
        bounds += [(edge-1, edge), (edge, edge+1)]
    return [[a, b, (b-a)*line_words, sum(changes[a:b])] for a, b in bounds]


def verify(expected, actual, width, height, mode, baseline):
    """Check against the CPU output for the same mode, then count bitwise
    differences from the normal whole-image CPU reference in each region.
    """
    g = geometry(width, height)
    n = g["words"]
    check(mode in MODES, "mode")
    _finite(baseline, n)
    _finite(expected, n)
    check(type(actual) is bytes and actual == expected, "mode reference")
    check((actual == baseline) == (mode == "exact"), "ineffective or wrong reset")
    x, y = [0]*width, [0]*height
    if mode != "exact":
        for i, ((a,), (b,)) in enumerate(zip(struct.iter_unpack("<I", actual),
                                            struct.iter_unpack("<I", baseline), strict=True)):
            if a != b:
                row, column = divmod(i//3, width)
                x[column] += 1
                y[row] += 1
        axis = mode[-1]
        changes = x if axis == "x" else y
        for s in g[axis+"_seams"]:
            check(changes[s-1]+changes[s] > 0, "missed reset boundary")
    return dict(words=n, different=sum(x), x=_regions(x, g["x_seams"], 3*height),
                y=_regions(y, g["y_seams"], 3*width))


def clocks(submit_ms, wall_ms, elapsed_sec):
    """Host submit through fence, G through drained, start through exit."""
    number(elapsed_sec, 7.45, 100)
    number(wall_ms, .000001, elapsed_sec*1000)
    number(submit_ms, .000001, wall_ms)
    return submit_ms, wall_ms, elapsed_sec


def _fields(w, h, mode):
    g = geometry(w, h)
    check(mode in MODES, "mode")
    nx, ny = g["x_tiles"], g["y_tiles"]
    gh, gv = (3*h+63)//64, (3*w+63)//64
    p = 12*w*h
    fields = {k:g[k] for k in ("width", "height", "tile_x", "tile_y", "x_tiles", "y_tiles",
                               "x_seams", "y_seams", "commands", "barriers", "submissions")}
    fields.update(result="ok", mode=mode, prototype="iir18_tiled_v1", flags=15,
                  active_mask=7, fused_fma=True, lines=3*w, strip_rows=TY, strip_count=ny,
                  output_count=3*w*h, output_bytes=p, x_tail=g["tail_x"], y_tail=g["tail_y"],
                  reset_x=mode=="reset-x", reset_y=mode=="reset-y", negative_control=mode!="exact",
                  horizontal_forward_dispatches=nx, horizontal_backward_dispatches=nx,
                  vertical_forward_dispatches=ny, vertical_backward_dispatches=ny,
                  groups_per_horizontal_dispatch=gh, groups_per_vertical_dispatch=gv,
                  total_groups=2*(nx*gh+ny*gv), upload_bytes=96+2*p, readback_bytes=p,
                  total_transfer_bytes=96+3*p, input_format="IIR10IN1", output_format="raw_f32_le",
                  handshake=["DIR10_READY","G","DIR10_DRAINED","X"], protected_entry=True,
                  single_submission=True, allocation_count=7, verification_surface="none",
                  vendor_id=0x10de, heap_usage_is_peak=False)
    return fields


def stats(raw, w, h, mode, wall_ms, elapsed_sec):
    """Recompute requested, allocated and device-local totals separately.
    Staging can be device-local. Snapshot heap usage never replaces a peak.
    """
    g = geometry(w, h)
    for key, expected in _fields(w, h, mode).items():
        check(type(raw.get(key)) is type(expected) and raw[key] == expected, key)
    for key in ("x_seams", "y_seams"):
        check(all(type(s) is int for s in raw[key]), "seams")
    flags(raw["buffer_reuse"], ("plane_horizontal_then_vertical_forward",
          "carry_slot_horizontal_vertical_forward_backward", "old_acc_inplace_final_output"))
    caps = raw["caps"]
    number(caps["max_storage_buffer_range"], max(g["requested"]), 2**32-1, True)
    number(caps["max_compute_work_group_size_x"], 64, 2**32-1, True)
    number(caps["max_compute_work_group_count_x"], (3*max(w,h)+63)//64, 2**32-1, True)
    limit = number(caps["max_memory_allocation_size"], max(g["requested"]), 2**64-1, True)
    check(len(raw["allocs"]) == 7, "allocations")
    total = local = 0
    for a, name, size in zip(raw["allocs"], PURPOSES, g["requested"], strict=True):
        check(a["purpose"] == name and type(a["device_local"]) is bool
              and (a["device_local"] or name.startswith("staging_")), "buffer")
        number(a["requested_bytes"], size, size, True)
        count = number(a["allocation_bytes"], size, min(limit, 256 << 20), True)
        total += count
        local += count if a["device_local"] else 0
        for prefix in ("active", "peak"):
            number(a[prefix+"_bytes_after"], total, total, True)
            number(a[prefix+"_local_after"], local, local, True)
    number(total, 1, 256 << 20, True)
    number(raw["device_memory_peak_bytes"], total, total, True)
    number(raw["device_local_peak_bytes"], local, local, True)
    check(raw["timing"]["boundary"] == BOUNDARY, "timing boundary")
    return clocks(raw["timing"]["elapsed_ms"], wall_ms, elapsed_sec)


def promotion(done, w, h):
    """Use after complete source, capture, adapter, timing and mode checks.
    Never promote on a partial tier, failed coverage or unevaluated warning.
    """
    geometry(w, h)
    check(len(done) == TIERS.index((w, h)), "predecessor")
    for r in done:
        check((r["width"], r["height"]) == TIERS[0], "small first")
        g = geometry(r["width"], r["height"])
        check(tuple(r["roles"]) == ORDER and len(r["matched"]) == 6, "order")
        for n in r["matched"]:
            number(n, g["words"], g["words"], True)
        flags(r, ("protected", "reviewed", "clean", "modeReferences"))
        if number(r["warnings"], 0, 6, True):
            flags(r, ("warningReview",))
    return True


class Tiles18(unittest.TestCase):
    def test_geometry(self):
        for size, table in zip(TIERS, ((4,5,1,1,18,21,37851,933180),
                                       (43,7,8,2,100,103,786432,18911424)), strict=True):
            g = geometry(*size)
            self.assertEqual(tuple(g[k] for k in ("x_tiles","y_tiles","tail_x","tail_y",
                             "commands","barriers","words","total_requested")), table)
        for size in ((37.,341), (341,37), (512,341), (1024,1024)):
            self.assertRaises(ValueError, geometry, *size)

    def test_controls(self):
        ref = small_reference()
        base = ref["exact"]
        for mode in MODES:
            report = verify(ref[mode], ref[mode], 37, 341, mode, base)
            self.assertEqual(report["different"] == 0, mode == "exact")
            self.assertEqual(report["x"][2][:3], [36,37,1023])
            self.assertEqual(report["y"][2][:3], [340,341,111])
        self.assertRaises(ValueError, verify, ref["reset-x"], ref["reset-y"],
                          37, 341, "reset-x", base)
        self.assertRaises(ValueError, verify, base, base, 37, 341, "reset-y", base)

    def test_wire(self):
        source = struct.pack("<8s5I3f", b"IIR10IN1", 1, 37, 341, 167, 15, .25, .5, .75)
        source += bytes(96+8*37851)
        changed = bytearray(source)
        struct.pack_into("<I", changed, 20, 85)
        wire(source, bytes(changed), 37, 341)
        self.assertRaises(ValueError, wire, source, source, 37, 341)
        for index in (0, 24, 40, 136, -1):
            wrong = changed.copy()
            wrong[index] ^= 1
            self.assertRaises(ValueError, wire, source, bytes(wrong), 37, 341)

    def test_allocations(self):
        g = geometry(37, 341)
        r = _fields(37, 341, "reset-y")
        r.update(allocs=[], timing=dict(boundary=BOUNDARY, elapsed_ms=1),
                 buffer_reuse=dict(plane_horizontal_then_vertical_forward=True,
                    carry_slot_horizontal_vertical_forward_backward=True, old_acc_inplace_final_output=True),
                 caps=dict(max_storage_buffer_range=1<<24, max_memory_allocation_size=1<<26,
                           max_compute_work_group_size_x=64, max_compute_work_group_count_x=16))
        total = local = 0
        for purpose, n in zip(PURPOSES, g["requested"], strict=True):
            count = (n+255)//256*256
            device = purpose != "staging_readback"
            total += count
            local += count if device else 0
            r["allocs"].append(dict(purpose=purpose, requested_bytes=n, allocation_bytes=count,
                device_local=device, active_bytes_after=total, peak_bytes_after=total,
                active_local_after=local, peak_local_after=local))
        r.update(device_local_peak_bytes=local, device_memory_peak_bytes=total)
        self.assertEqual(stats(r, 37, 341, "reset-y", 2, 9), (1,2,9))
        for key, bad in (("commands",17), ("barriers",20), ("submissions",True), ("x_tail",0),
                         ("reset_y",1), ("total_transfer_bytes",96+3*151408),
                         ("device_local_peak_bytes",total), ("device_memory_peak_bytes",total+1)):
            self.assertRaises(ValueError, stats, dict(r, **{key:bad}), 37,341,"reset-y",2,9)
        r["allocs"][4]["peak_local_after"] += 1
        self.assertRaises(ValueError, stats, r, 37,341,"reset-y",2,9)

    def test_reject_plane(self):
        clean = bytes(12*37*341)
        for bad in (clean[:-4], clean+b"\0", bytearray(clean),
                    struct.pack("<f", math.nan)+clean[4:],
                    clean[:-4]+struct.pack("<f", math.inf)):
            self.assertRaises(ValueError, verify, bad, bad, 37, 341, "exact", bad)
        for pixel in (0, 11, 12, 84*37, 85*37, 37*341-1):
            changed = bytearray(clean)
            changed[12*pixel+3] = 128
            self.assertRaises(ValueError, verify, clean, bytes(changed), 37, 341, "exact", clean)
            self.assertRaises(ValueError, verify, bytes(changed), bytes(changed),
                              37, 341, "reset-x", clean)

    def test_timing_and_order(self):
        self.assertEqual(clocks(2, 3, 8), (2, 3, 8))
        for bad in ((0,1,8), (4,3,8), (1,8001,8), (1,2,101), (1,math.nan,8)):
            self.assertRaises(ValueError, clocks, *bad)
        r = dict(width=37, height=341, roles=ORDER, matched=[37851]*6,
                 protected=True, reviewed=True, clean=True, modeReferences=True, warnings=0)
        self.assertTrue(promotion([], 37, 341))
        self.assertTrue(promotion([r], 512, 512))
        self.assertRaises(ValueError, promotion, [], 512, 512)
        for change in (dict(warnings=1, warningReview=False), dict(matched=[37851]*5),
                       dict(roles=ORDER[:3]*2), dict(clean=1), dict(reviewed=False),
                       dict(modeReferences=False), dict(protected=False)):
            self.assertRaises(ValueError, promotion, [dict(r, **change)], 512, 512)
