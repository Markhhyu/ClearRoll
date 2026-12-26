"""Independent DIR-14 witnesses, frozen against 98a1dab.

Run from vram with python -B -m unittest iir14.test_oracle14 under the gate.
Only offline tool functions are exercised. The owner supplies the
locked CPU wire and plane. These tests neither authorize a device nor infer
shader identity, memory barriers or process isolation from equal counters.
"""
from copy import deepcopy
from fractions import Fraction
from statistics import median
import struct
import unittest

from test_dir09_oracle import check, number
from test_oracle11 import exact_plane
import test_oracle13 as previous


LINE = 37 * 3 * 4
PLANE = 341 * LINE
SIZES = {64: (6, 21), 96: (4, 53), 128: (3, 85), 167: (3, 7)}
ARMS = ((128, "stream"), (128, "private"), (128, "shared"), (167, "private"),
        (64, "shared"), (96, "shared"))
ORDER = "ABBABAAB"
NS = 10**9


def wire(source, actual, b):
    """Only strip_rows may change from the independently locked B=167 wire."""
    check(type(b) is int and b in SIZES, "strip")
    check(type(source) is bytes and type(actual) is bytes and
          len(source) == 136 + 2*PLANE, "size")
    check(struct.unpack_from("<8s5I3f", source) ==
          (b"IIR10IN1", 1, 37, 341, 167, 15, .25, .5, .75), "header")
    check(actual == source[:20] + struct.pack("<I", b) + source[24:], "wire")


def dispatches(b, storage):
    """(phase, first row, rows, workgroups) in command-buffer order."""
    check(type(b) is int and b in SIZES and storage in ("stream", "private", "shared"),
          "geometry")
    n, tail = SIZES[b]
    strips = [(b*i, b if i < n-1 else tail) for i in range(n)]
    phases = ("B1", "B2", "B3") if storage == "stream" else ("B1", "B23")
    return [(phase, y, rows, (3*rows + 63)//64 if phase in ("A1", "B1") else 2)
            for order, operations in ((strips, ("A1", "A2")), (reversed(strips), phases))
            for y, rows in order for phase in operations]


def declaration(b, storage, *, limit, stride, spirv):
    """spirv = (storage class, array length) from the selected module.

    Shared arrays require 64 disjoint slices even for the partial last group.
    """
    number(limit, 16384, 2**32-1, True)
    check(type(b) is int and b in SIZES, "height")
    if storage == "stream":
        check(spirv is stride is None, "unexpected B23")
        return
    if storage == "private":
        check(spirv == (7, b) and stride is None, "private capacity")
        return
    check(storage == "shared" and spirv == (4, 64*b), "shared capacity")
    check(256*b <= limit and type(stride) is int and stride == b, "shared slices")


def allocation_sizes(b):
    n, _ = SIZES[b]
    aligned = (PLANE+15)//16*16
    return dict(coeffs=96, input_frame=PLANE, old_acc_inplace=PLANE,
                strip_buffer=b*LINE, forward_checkpoints=6*(n-1)*LINE,
                bottom_forward=LINE, backward_carry_slot=6*LINE,
                staging_upload=96+2*aligned, staging_readback=aligned)


def stats(raw, b, storage, wall_ms, elapsed_sec):
    """Raw Vulkan child counters. The heap usage sample is never a peak."""
    count = len(dispatches(b, storage))
    expected = dict(result="ok", mode="stream" if storage == "stream" else "fused",
                    width=37, height=341, lines=111, active_mask=7, fused_fma=True,
                    strip_rows=b, strip_count=SIZES[b][0], commands=count,
                    barriers=count+3, submissions=1, output_count=37851,
                    input_format="IIR10IN1", output_format="raw_f32_le",
                    output_bytes=PLANE, verification_surface="none",
                    heap_usage_is_peak=False, allocation_count=9)
    for k, v in expected.items():
        check(type(raw.get(k)) is type(v) and raw[k] == v, k)
    number(elapsed_sec, .000001, 240)
    number(wall_ms, .000001, 1000*elapsed_sec)
    submit = number(raw["timing"]["elapsed_ms"], .000001, wall_ms)
    check(raw["timing"]["boundary"] == (
        "host steady_clock from immediately before vkQueueSubmit to immediately "
        "after vkWaitForFences; includes GPU upload copies, all compute "
        "dispatches and final-output result copy; DIR10_READY/G and "
        "DIR10_DRAINED/X handshake waits, CPU map, finite validation, file "
        "writes and vkQueueWaitIdle drain are outside the timer"), "fence boundary")
    total = local = 0
    for (name, size), row in zip(allocation_sizes(b).items(), raw["allocs"], strict=True):
        check(row["purpose"] == name and row["requested_bytes"] == size, "allocation")
        actual = number(row["allocation_bytes"], size, 2**32, True)
        total += actual
        check(type(row["device_local"]) is bool and
              (name.startswith("staging_") or row["device_local"]), "memory type")
        if row["device_local"]:
            local += actual
        for k in ("active_bytes_after", "peak_bytes_after"):
            number(row[k], total, total, True)
        for k in ("active_local_after", "peak_local_after"):
            number(row[k], local, local, True)
    number(raw["device_memory_peak_bytes"], total, total, True)
    number(raw["device_local_peak_bytes"], local, local, True)
    return submit, wall_ms, elapsed_sec


def aa(packet):
    """Recompute the original-host A/A deltas from a completed DIR-13 style packet.

    Independent of the results parser. Receipt, admission, sensor and cleanup
    checks remain mandatory before using this arithmetic.
    """
    group = packet["data"]
    check(group["batch"] in ("aa24-1", "aa24-2") and group["state"] == "passed"
          and group["hosts"] == group["done"] == len(group["entries"]) == 8
          and group["clean"] is group["match"] is True and group["raw"] is False
          and group["float"] is None and group["floor"] >= 4507, "incomplete A/A")
    data = []
    for rec, note in zip(group["entries"], packet["notes"], strict=True):
        e = rec["entry"]
        s = e["sample"]
        r = s["row"]
        check(note == dict(stamps=None, repeat=None) and rec["detail"] == {}
              and e["variant"] == "D" and e["execution"] == "sync"
              and e["nodes"] is None and e["batches"] == s["trace"] == [], "probe")
        check(r["dims"] == [6000, 4000] and r["opens"] == r["directmlInferences"] == 1
              and r["exitCode"] == r["cacheHits"] == r["cpuFallbacks"] == r["restarts"] == 0
              and r["verified"] is True and r["printCached"] is False, "fresh")
        rpc = r["rpcMs"]
        check(set(rpc) == {"open", "mask_preview", "render_view", "export_frame"}, "RPCs")
        wall = number(r["elapsedSec"], .001, 240)
        check(sum(rpc.values()) <= 1000*wall+1, "elapsed")
        clock = previous.segment_ms(s["aiMs"], rpc["mask_preview"])
        data.append((*clock, rpc["render_view"], rpc["export_frame"], r["printMs"],
                     r["encodeMs"], wall, number(r["gapMs"], .000001, 1000)))
    check(sum(r[-2] for r in data) - .008 <= group["elapsed"] < 900, "group clock")
    keys = ("prepare", "execute", "release", "maskResidual", "maskRPC", "previewRPC",
            "exportRPC", "print", "encode", "wallSec", "maxGap")
    summary = {}
    for key, values in zip(keys, zip(*data), strict=True):
        delta = [b-a for a, b in zip(values[::2], values[1::2])]
        summary[key] = dict(median=median(values), maximum=max(values),
                            differences=delta, medianDelta=median(delta))
    return dict(clocks=summary, warnings=sum(r[-1] > 250 for r in data), causal=False)


def disturbance(order, times, gaps, *, samples):
    """Per-arm integer ns. Gaps are maximum intervals in ns per process.

    For the separate 16-call sensor cost control, use the worst call per arm.
    """
    check(order == ORDER and len(times) == len(gaps) == 8 and samples in (1, 16), "order")
    for row, gap in zip(times, gaps):
        check(len(row) == samples, "incomplete arm")
        for duration in row:
            number(duration, 1, 240*NS, True)
        number(gap, 1, NS, True)
        check(samples != 16 or gap == max(row), "wrong cost window")
    sign = [1 if role == "B" else -1 for role in order]
    # Twice the median preserves the exact half-nanosecond boundary.
    mids = [int(median([t*2 for t in row])) for row in times]
    differences = [sign[i]*(mids[i]-mids[i+1]) for i in range(0, 8, 2)]
    peaks = [max(max(t) for t, r in zip(times, order) if r == role) for role in "AB"]
    warnings = [sum(g > NS//4 for g, r in zip(gaps, order) if r == role) for role in "AB"]
    stable = (max(map(abs, differences)) <= 10_000_000 and
              abs(peaks[0]-peaks[1]) <= 25_000_000 and warnings[0] == warnings[1])
    return dict(deltasNs=[d/2 for d in differences], peaksNs=peaks,
                warnings=warnings, stable=stable)


def dml(stamps, ai_ms, mask_ms):
    """Durations from the unmodified 23-point protocol only."""
    slices = previous.sessions(stamps, ai_ms, mask_ms)
    provider, create, run, unload = [slices[i] for i in (11, 13, 17, 20)]
    check(min(provider, create, run, unload) > 0, "missing interval")
    return dict(providerNs=provider, createNs=create, runNs=run, unloadNs=unload,
                prepareFraction=Fraction(create, stamps[16]))


def trials(role, pairs, outer):
    """Two trials inside the old optionsAndSelect interval, with no Run.

    Each CPU clock starts at zero. A zero increment is admissible for coarse
    GetThreadTimes counters. CPU here is only the ORT caller's own thread.
    """
    check(role in ("F", "M", "X", "C") and len(pairs) == 2 and len(outer) == 23,
          "trial identity")
    previous_end = outer[10]
    output = []
    for pair in pairs:
        check(len(pair) == 12, "trial clocks")
        for x in pair:
            number(x, 0, 240*NS, True)
        wall, cpu = pair[::2], pair[1::2]
        check(previous_end <= wall[0] and wall[5] <= outer[11], "outside probe")
        check(cpu[0] == 0 and all(t % 100 == 0 for t in cpu), "thread ticks")
        result = {}
        for label, clock in (("wallNs", wall), ("threadNs", cpu)):
            spans = [b-a for a, b in zip(clock, clock[1:])]
            check(min(spans) >= 0, "clock reversed")
            if label == "wallNs":
                check(spans[0] and spans[3] and spans[4] and
                      (role == "C" or spans[1]) and (role != "M" or spans[2]), "empty interval")
            result[label] = dict(zip(("options", "append", "input", "create", "release"), spans))
            result[label].update(total=clock[5]-clock[0], inputCreate=clock[4]-clock[2])
        output.append(result)
        previous_end = wall[5]
    return output


def contrasts(rows):
    """Triples of (role, two pairs, outer stamps) in FMXCCXMF order."""
    check([r[0] for r in rows] == list("FMXCCXMF"), "trial order")
    observations = [trials(*row) for row in rows]

    def diff(a, b):
        return {unit: {k: b[unit][k] - x for k, x in values.items()}
                for unit, values in a.items()}

    return dict(secondMinusFirst=[diff(a, b) for a, b in observations],
                minusF={role: [[diff(observations[base][slot], observations[i][slot])
                                for slot in range(2)] for base, i in ((0, j), (7, 7-j))]
                        for j, role in enumerate("MXC", 1)}, causal=False)


class Frozen14(unittest.TestCase):
    def test_campaign_requires_real_attempts_and_original_labels(self):
        import results14
        from ladder import HERE, read
        bundle = read(HERE/"dir14.json")
        self.assertRaises(ValueError, results14.replay, {})
        self.assertRaises(ValueError, results14.replay,
                          {k: v for k, v in bundle.items() if k != "bind14-1"})
        for original, alternate in (("reg14-1", "other-1"), ("vk14-1", "vk14-9")):
            bad = deepcopy(bundle)
            bad[original]["data"]["batch"] = alternate
            relabeled = {alternate if k == original else k: v for k, v in bad.items()}
            self.assertRaises(ValueError, results14.replay, relabeled)

    def test_reversed_run_needs_independent_evidence(self):
        import results14
        from ladder import HERE, read
        bundle = read(HERE/"dir14.json")
        original = bundle["vk14-1"]
        self.assertEqual(results14.small(original)["accepted"], 12)
        bad = deepcopy(original)
        # Replaying a forward process as its reverse passes shape, word-count,
        # declaration, per-arm timing and preflight checks considered alone.
        bad["data"]["entries"][-1] = deepcopy(bad["data"]["entries"][0])
        bad["checks"][-1] = deepcopy(bad["checks"][0])
        self.assertRaises(ValueError, results14.replay, dict(bundle, **{"vk14-1": bad}))
        with_fault = dict(original, fault=dict(primary="RuntimeError"))
        self.assertRaises(ValueError, results14.replay, dict(bundle, **{"vk14-1": with_fault}))
        self.assertRaises(ValueError, results14.small,
                          dict(original, data=dict(original["data"], elapsed=900)))

    def test_nested_trials_and_mirrored_order(self):
        import probe14
        outer = [i*1_000_000 for i in range(23)]

        def pair(i, offset):
            return [v for j in range(6) for v in
                    (outer[10]+offset+1000*j+(i if j >= 4 else 0), j*100)]
        rows = [(r, [pair(i, 0), pair(i+2, 6000)], outer)
                for i, r in enumerate("FMXCCXMF")]
        self.assertEqual(probe14.ORDER, "FMXCCXMF")
        for r, stages, timeline in rows:
            log = b"".join(("dir14 %s %d " % (r, i) + " ".join(map(str, ts)) + "\n").encode()
                           for i, ts in enumerate(stages, 1))
            self.assertEqual(probe14.parse(log, r, timeline), stages)
            self.assertRaises(ValueError, probe14.parse, log+log, r, timeline)
        effects = contrasts(rows)
        self.assertEqual([v["wallNs"]["inputCreate"] for v in effects["secondMinusFirst"]],
                         [2]*8)
        for index, role in enumerate("MXC", 1):
            self.assertEqual([block[0]["wallNs"]["create"] for block in effects["minusF"][role]],
                             [index, -index])
        self.assertRaises(ValueError, contrasts, rows[:-1])
        for index, value in ((1, 1), (3, 99), (5, 0), (4, outer[10]+1000),
                             (6, outer[10]+2000), (10, outer[11]+1), (10, outer[10]+6001)):
            bad = deepcopy(rows)
            bad[1][1][0][index] = value
            self.assertRaises(ValueError, contrasts, bad)
            self.assertRaises(ValueError, probe14.validate, bad[1][1], outer, "M")
    def test_locked_tool_contract(self):
        import iir11
        from iir14 import iir14_gpu as target
        baseline = iir11.input_arrays(37, 341, 167, sigmas=(3.2, 6, 10),
                                      active=(True, True, True), weight=(.25, .5, .75),
                                      pattern="mixed", seed=2026, fused_fma=True)
        source = iir11.encode_input(baseline)
        for b in SIZES:
            wire(source, target.encode_input_for_strip_rows(b), b)
        arms = target.arm_definitions()
        self.assertEqual(len(arms), len(ARMS))
        for arm, (b, storage) in zip(arms, ARMS):
            mode = "stream" if storage == "stream" else "fused"
            self.assertEqual((arm["mode"], arm["strip_rows"]), (mode, b))
            if mode == "fused":
                self.assertEqual(arm["storage"], storage)
            self.assertEqual(arm["required_shared_bytes"], 256*b if storage == "shared" else 0)
            sched = arm["schedule"]
            count = len(dispatches(b, storage))
            self.assertEqual((sched["commands"], sched["barriers"], sched["submissions"]),
                             (count, count+3, 1))
            self.assertEqual((sched["strip_count"], sched["last_strip_rows"]), SIZES[b])
            self.assertEqual(sched["lines"], 111)

    def test_stats_require_fence_and_nested_clocks(self):
        from iir14 import iir14_gpu as target
        from iir14.test_iir14 import _fake_stats
        for arm, (b, storage) in zip(target.arm_definitions(), ARMS, strict=True):
            raw = _fake_stats(arm)
            submit = raw["timing"]["elapsed_ms"]
            stats(raw, b, storage, submit, 20)
            for delta in (dict(submissions=True), dict(barriers=raw["barriers"]-1),
                          dict(commands=raw["commands"]+1), dict(heap_usage_is_peak=True),
                          dict(timing=dict(raw["timing"], boundary="compute only")),
                          dict(device_local_peak_bytes=raw["device_local_peak_bytes"]+1)):
                self.assertRaises(ValueError, stats, dict(raw, **delta), b, storage, 10, 20)
            self.assertRaises(ValueError, stats, raw, b, storage, submit*.999, 20)
            self.assertRaises(ValueError, stats, raw, b, storage, 1001, 1)
            raw["allocs"][3]["active_bytes_after"] -= 1
            self.assertRaises(ValueError, stats, raw, b, storage, 10, 20)

    def test_tool_detects_tail_and_edges(self):
        from iir14 import iir14_gpu as target
        plane = bytes(PLANE)
        for b, (n, tail) in SIZES.items():
            idx = (341-tail)*LINE + 4
            bad = plane[:idx] + b"\x01" + plane[idx+1:-1] + b"\x80"
            report = target.endpoint_tail_report(bad, plane, b)
            self.assertFalse(report["all_exact"])
            self.assertEqual(report["tail_word_count"], tail*111)
            self.assertEqual(report["tail_start_y"], (n-1)*b)
            self.assertEqual(report["tail_strip"]["mismatch_words"], 2)
            self.assertEqual(report["last_column"]["mismatch_words"], 1)
            self.assertEqual(report["last_row"]["mismatch_words"], 1)

    def test_aa_requires_a_full_new_uncached_group(self):
        r = dict(dims=[6000,4000], opens=1, directmlInferences=1, exitCode=0,
                 cacheHits=0, cpuFallbacks=0, restarts=0, verified=True, printCached=False,
                 elapsedSec=21, gapMs=250, printMs=100, encodeMs=400,
                 rpcMs=dict(open=1, mask_preview=2100, render_view=1, export_frame=600))
        entries = [dict(entry=dict(sample=dict(row=deepcopy(r), trace=[], aiMs=[1800+i, 50, 10]),
                                   variant="D", execution="sync", nodes=None, batches=[]),
                        detail={}) for i in range(8)]
        packet = dict(data=dict(batch="aa24-1", state="passed", hosts=8, done=8, match=True,
                                raw=False, clean=True, floor=4507, float=None, elapsed=300,
                                entries=entries),
                      notes=[dict(stamps=None, repeat=None) for _ in entries])
        self.assertEqual(aa(packet)["clocks"]["prepare"]["differences"], [1]*4)
        for change in (dict(cacheHits=1), dict(printCached=True), dict(cpuFallbacks=1),
                       dict(directmlInferences=2), dict(restarts=1), dict(gapMs=1000.01)):
            entries[6]["entry"]["sample"]["row"] = dict(r, **change)
            self.assertRaises(ValueError, aa, packet)
        entries[6]["entry"]["sample"]["row"] = r
        entries.pop()
        self.assertRaises(ValueError, aa, packet)

    def test_wire_only_height_changes(self):
        header = struct.pack("<8s5I3f", b"IIR10IN1", 1, 37, 341, 167, 15, .25, .5, .75)
        source = header + bytes(96 + 2*PLANE)
        for b in SIZES:
            actual = source[:20] + struct.pack("<I", b) + source[24:]
            wire(source, actual, b)
            for i in (20, 24, 32, 40, 135, 136, 136+PLANE, len(actual)-1):
                bad = actual[:i] + bytes([actual[i] ^ 1]) + actual[i+1:]
                self.assertRaises(ValueError, wire, source, bad, b)

    def test_exact_endpoints_tail_seams_and_sign(self):
        source = bytes(PLANE)
        exact_plane(source, source)
        for b, (n, tail) in SIZES.items():
            trace = dispatches(b, "shared")
            self.assertEqual(trace[2*n+1], ("B23", 341-tail, tail, 2))
            self.assertEqual(trace, dispatches(b, "private"))
            self.assertEqual(len(dispatches(b, "stream")), 5*n)
            for y in [0, 340] + [j for i in range(1, n) for j in (i*b-1, i*b)]:
                for offset in (0, LINE-4):
                    idx = y*LINE + offset
                    bad = source[:idx] + struct.pack("<I", 1) + source[idx+4:]
                    self.assertRaises(ValueError, exact_plane, source, bad)
        self.assertRaises(ValueError, exact_plane, source, source[:-1] + b"\x80")
        for value in (float("nan"), float("inf")):
            bad = source[:-4] + struct.pack("<f", value)
            self.assertRaises(ValueError, exact_plane, bad, bad)

    def test_storage_boundaries(self):
        for b in SIZES:
            declaration(b, "private", limit=16384, stride=None, spirv=(7, b))
            options = dict(limit=b*256, stride=b, spirv=(4, 64*b))
            declaration(b, "shared", **options)
            for change in (dict(limit=b*256-1), dict(stride=b-1), dict(stride=b+1),
                           dict(spirv=(7, b)), dict(spirv=(4, 64*b-1))):
                self.assertRaises(ValueError, declaration, b, "shared", **dict(options, **change))
        self.assertRaises(ValueError, declaration, 128, "private", limit=32768,
                          stride=None, spirv=(7, 167))

    def test_observation_cost_boundaries(self):
        times = [[100_000_000]*16 for _ in ORDER]
        times[1] = [105_000_000]*15 + [125_000_000]

        def stable():
            return disturbance(ORDER, times, list(map(max, times)), samples=16)["stable"]
        self.assertTrue(stable())
        times[1][-1] += 1
        self.assertFalse(stable())
        times[1][-1] -= 1
        times[1][8:15] = [105_000_001]*7
        self.assertFalse(stable())
        gaps = [250_000_000]*8
        gaps[3] += 1
        self.assertFalse(disturbance(ORDER, [[1]]*8, gaps, samples=1)["stable"])
        gaps[3] = NS + 1
        self.assertRaises(ValueError, disturbance, ORDER, [[1]]*8, gaps, samples=1)

    def test_session_boundaries(self):
        stamps = [i*1_000_000 for i in range(23)]
        ai = [16, 3, 3]
        self.assertEqual(dml(stamps, ai, 23)["prepareFraction"], Fraction(1, 16))
        for index in (12, 14, 18, 21):
            bad = stamps.copy()
            bad[index] = bad[index-1]
            self.assertRaises(ValueError, dml, bad, ai, 23)
        stamps[16] += 50_000
        dml(stamps, ai, 23)
        stamps[16] += 1
        self.assertRaises(ValueError, dml, stamps, ai, 23)
