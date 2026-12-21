"""Invented fixtures only. No child processes, devices or input discovery."""
import copy
import json
import math
import unittest
from unittest.mock import patch

import ladder as L
import phase as p
import replay_phase as r
from test_ladder import example, point


def events(dims):
    data = []
    for i, name in enumerate(p.STAGES):
        for tag in ("begin", "end"):
            row = dict(event=tag, stage=name, cache="miss", model="empirical-planes-v2-observe-only",
                       width=dims[0], height=dims[1], estimate_available=i < 2,
                       success=True, stage_peak_available=True)
            row.update(dict.fromkeys(p.FLAGS, False))
            row.update(dict.fromkeys(p.ENDS, 100))
            row.update(zip(p.PEAKS, (300, 320, 400, 500)))
            if i < 2:
                row["estimated_additional_live_bytes"] = math.prod(dims) * 12 * (5, 3)[i]
            elif tag == "end":
                row["output_payload_bytes"] = math.prod(dims) * 6
            data.append(row)
    return data


def log(rows):
    return b"\n".join(b"memory_estimate " + json.dumps(row).encode() for row in rows)


def group(i):
    dims = L.DIMS[i]
    floor = (4096, 4488)[i]
    data = []
    for mode in p.ORDER:
        row = example(i, (1524, 2715)[i], floor)
        trace = p.trace(log(events(dims)) if mode == "T" else b"", dims, mode)
        data.append(dict(mode=mode, row=row, trace=trace, aiMs=[1, 2, 3], shared=[420, 300, 320],
                         free=[5100]*3, after=[400, 200, 100, 100, 100]))
    return dict(batch=("phase12", "phase24")[i], required=floor, clean=True, hosts=8, rawAccess=False,
                points=[point(t, floor)+[True] for t in (0, 5000, 12000)], state="passed",
                elapsed=235, samples=data, match=True, done=4)


class Phase(unittest.TestCase):
    def test_endpoint_bounds(self):
        dims = L.DIMS[0]
        for key in ("begin", "end"):
            data = p.trace(log(events(dims)), dims, "T")
            data[0][key] = [400, 50, 50, 999]
            p.validate_trace(data, dims)
            for invalid in ([401, 49, 50, 999], [400, 51, 50, 999], [0, 0, 501, 999]):
                data[0][key] = invalid
                self.assertRaisesRegex(ValueError, "stage endpoint", p.validate_trace, data, dims)

    def test_rpc_single_rounding(self):
        g = group(0)
        for s in g["samples"]:
            s["row"]["rpcMs"]["mask_preview"] = 2288.27499994
        result = r.group(g, 0, 4096)[1]
        self.assertEqual(result["rpcMedianMs"]["D"]["mask_preview"], 2288.27)

    def test_prior_screen_changed(self):
        previous = L.read(L.HERE / "target.json")
        previous["points"][0][1] -= 1
        # A one-MiB edit can preserve the decision and still change history.
        self.assertEqual(r.target.replay(previous)["state"], "unadmitted")
        with patch.object(L, "read", return_value=previous):
            self.assertRaisesRegex(ValueError, "previous screen changed", r.replay, {})

    def test_filtered(self):
        dims = L.DIMS[0]
        rows = events((3400, 2550))[:4] + events(dims)
        self.assertEqual(p.trace(log(rows), dims, "T")[0]["peaks"], [300, 320, 400, 500])
        for bad, mode in (([], "T"), (rows, "D"), (rows[:-1], "T"), (rows + rows[-2:], "T")):
            self.assertRaises(ValueError, p.trace, log(bad), dims, mode)

    def test_event_guards(self):
        dims = L.DIMS[1]
        for i, key, value in ((1, "stage_peak_available", False), (1, "success", 1),
                              (2, "width", 3400), (3, "cache", "hit"), (4, "grain", True),
                              (5, "estimate_available", True), (5, "output_payload_bytes", 1),
                              (1, "estimated_additional_live_bytes", 0), (0, "event", "end"),
                              (5, "stage", "output-view"), (1, p.PEAKS[0], 0),
                              (1, p.PEAKS[1], 299), (3, p.PEAKS[2], 319), (5, p.PEAKS[3], 399)):
            rows = events(dims)
            rows[i][key] = value
            with self.subTest(i=i, key=key):
                self.assertRaises(ValueError, p.trace, log(rows), dims, "T")

    def test_order_and_thresholds(self):
        g = group(0)
        g["samples"][1]["row"].update(peak=1652, heapPeak=1578, gapMs=250.001)
        _, result = r.group(g, 0, 4096)
        self.assertEqual(result["warnings"], 1)
        self.assertEqual(result["delta"]["peak"], [128, 0, 0, 0])
        for key, value in (("peak", 1652.001), ("heapPeak", 1578.001),
                           ("gapMs", 1000.001), ("free", 1535), ("cpuFallbacks", 1)):
            bad = copy.deepcopy(g)
            bad["samples"][1]["row"][key] = value
            self.assertRaises(ValueError, r.group, bad, 0, 4096)

    def test_rejections(self):
        for change in (lambda g: g.update(match=False), lambda g: g.update(elapsed=900),
                       lambda g: g.update(done=3), lambda g: g["samples"].pop(),
                       lambda g: g["samples"].insert(0, g["samples"].pop()),
                       lambda g: g["samples"][1].update(mode="D"),
                       lambda g: g["samples"][0].update(trace=g["samples"][1]["trace"]),
                       lambda g: g["samples"][0].update(shared=[421]*3),
                       lambda g: g["samples"][0].update(after=[401, 200, 100, 100, 100]),
                       lambda g: g["samples"][0].update(path="x"),
                       lambda g: g["samples"][1]["trace"][0].update(ok=1)):
            g = group(0)
            change(g)
            self.assertRaises(ValueError, r.group, g, 0, 4096)

    def test_dynamic_screen(self):
        self.assertEqual(p.floor24(2696.01), 4489)
        self.assertEqual(p.target_floor(1524, 2715), 5496)
        self.assertGreater(p.target_floor(1524, 2800), 5496)
        high = dict(batch="png-a-03", required=5496, clean=True, rawAccess=False, hosts=0, done=0,
                    points=[point(t, 5495)+[True] for t in range(0, 600001, 5000)], state="unadmitted")
        data = dict(baseline=r.BASE, low=[group(0), group(1)], screen=high)
        self.assertEqual(r.replay(data)["screen"]["eligible"], 0)
        for key, value in (("required", 5495), ("rawAccess", True), ("state", "eligible"), ("hosts", 1)):
            self.assertRaises(ValueError, r.replay, dict(data, screen=dict(high, **{key: value})))

    def test_stop(self):
        g = {k: v for k, v in group(1).items() if k in r.COMMON}
        checks = [point(t, 4745) for t in (0, 5000, 10000, 10500)]
        g.update(state="stopped", reason="jitter", done=0, pre=4488, checks=checks, hosts=3)
        self.assertEqual(r.group(g, 1, 4488)[1]["pairs"], 0)
        for bad in (dict(pre=4489), dict(low=2000), dict(done=1), dict(samples=[]), dict(clean=False),
                    dict(pre=4487), dict(hosts=8), dict(reason="other"), dict(reason="free-memory"),
                    dict(checks=checks[:3])):
            self.assertRaises(ValueError, r.group, dict(g, **bad), 1, 4488)
        blocked = [point(t, 4095)+[True] for t in range(0, 180001, 5000)]
        self.assertFalse(r.screen(blocked, 4096))
        self.assertRaises(ValueError, r.screen, blocked[:-1], 4096)

    def test_coefficients(self):
        for dims, predicted in zip(L.DIMS[:3], (144, 216, None)):
            self.assertEqual(r.fir_coefficients(r.allocation_model.frame(*dims)), predicted)
        # A mismatch is a research result, not a reason to drop a measurement.
        self.assertLess(r.group(group(0), 0, 4096)[1]["filmMinusModelBytes"][0], 0)


if __name__ == "__main__":
    unittest.main()
