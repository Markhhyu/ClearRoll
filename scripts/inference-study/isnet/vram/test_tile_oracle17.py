"""DIR-17 CPU tiling preregistration. No device or file access.

Use the frozen untiled DIR-11 FP32 arithmetic on the 37x341 synthetic
mixed-2026 case. Require all 37851 output words, including seam neighbors,
corners and the last pixel. Compare both axes' six-word recurrence states
at every internal edge when available. Tile-local restarts on either axis
must be distinguishable. No inference about a high-resolution GPU budget.
"""
import hashlib
import math
import struct
import unittest

import iir11
from test_dir09_oracle import check


W, H = 37, 341
N = 3*W*H
TILES = ((12, 85), (16, 128), (W, H))
SIGMA, ACTIVE, WEIGHT = (3.2, 6., 10.), (True, True, True), (.25, .5, .75)


def geometry(tw, th):
    check(type(tw) is type(th) is int and (tw, th) in TILES, "tile")
    x, y = tuple(range(tw, W, tw)), tuple(range(th, H, th))
    return dict(count=(len(x)+1)*(len(y)+1), x=x, y=y,
                tail=(W-len(x)*tw, H-len(y)*th),
                seam_pixels=2*H*len(x)+2*W*len(y)-4*len(x)*len(y),
                state_words=36*(H*len(x)+W*len(y)))


def words(values, n):
    check(len(values) == n, "word count")
    check(all(type(x) in (float, int) and math.isfinite(x) and
              abs(x) <= 3.4028234663852886e38 for x in values), "finite FP32")
    return struct.pack(f"<{n}f", *values)


def exact(expected, actual, tw, th):
    proof = geometry(tw, th)
    check(words(expected, N) == words(actual, N), "output mismatch")
    return proof


def transpose(values, w, h):
    return [values[3*(y*w+x)+c] for x in range(w) for y in range(h) for c in range(3)]


def columns(values, w, h, old=None, trace=False):
    coeffs, active = iir11._prepare_coefficients(SIGMA, ACTIVE)
    return iir11._vertical_plane(values, w, h, coeffs, active, WEIGHT, True,
                                 accumulator=old, capture_states=trace)


def fixture():
    return iir11.input_arrays(W, H, 167, sigmas=SIGMA, active=ACTIVE, weight=WEIGHT,
                              pattern="mixed", seed=2026, fused_fma=True)["frames"]


def reference(inputs):
    """Recover x states by transposing into the old column pass."""
    frame, old = inputs["input"], inputs["old_acc"]
    check(frame is not old, "aliased input")
    result = iir11._run_full_component(frame, W, H, SIGMA, ACTIVE, WEIGHT, old,
                                       fused_fma=True, trace_states=True)
    horiz = columns(transpose(frame, W, H), H, W, trace=True)
    check(words(transpose(horiz["output"], H, W), N) ==
          words(result["horizontal_plane"], N), "transposed reference")
    return result, horiz


def carries(ref, tw, th):
    """Seam s separates s-1/s. Backward carry is taken AFTER processing s."""
    full, horizontal = ref
    g = geometry(tw, th)
    state = {}
    for axis, data, prefix in (("x", horizontal, ""), ("y", full, "vertical_")):
        for s in g[axis]:
            state[axis, "+", s] = data[prefix+"forward_state_rows"][s-1]
            state[axis, "-", s] = data[prefix+"backward_state_rows"][s]
    return state


def verify_carries(ref, actual, tw, th):
    expected = carries(ref, tw, th)
    check(type(actual) is dict and set(actual) == set(expected), "carry coverage")
    total = 0
    for key, values in expected.items():
        n = 18*(H if key[0] == "x" else W)
        check(words(values, n) == words(actual[key], n), "carry mismatch")
        total += n
    check(total == geometry(tw, th)["state_words"], "carry words")
    return total


def verify_report(ref, report, tw, th):
    """Reconstruct every recorder input from the two untiled column traces.

    The horizontal recorder interleaves seams per channel of each row. The
    vertical recorder emits an entire row of column states per seam.
    """
    g = geometry(tw, th)
    states = carries(ref, tw, th)
    check(report["words"] == N and report["fault"] is None, "scope")
    check(report["model_only"] is True and report["measured"] is False and
          report["large_image_authorized"] is False, "measurement claim")
    payload = report["cross_tile_carries"]
    check(payload["total_state_words"] == g["state_words"], "state volume")
    for axis, label in (("x", "horizontal"), ("y", "vertical")):
        for sign, direction in (("+", "forward"), ("-", "backward")):
            row = payload[label+"_"+direction]
            edges = g[axis] if sign == "+" else g[axis][::-1]
            if axis == "x":
                values = [v for j in range(0, 18*H, 6) for s in edges
                          for v in states[axis, sign, s][j:j+6]]
                expected_count = len(edges)*H*3
            else:
                values = [v for s in edges for v in states[axis, sign, s]]
                expected_count = len(edges)
            check(row["state_count"] == expected_count and row["state_words"] == len(values)
                  and row["nonzero_state_words"] == sum(v != 0 for v in values), "state count")
            check(row["sha256"] == hashlib.sha256(words(values, len(values))).hexdigest(),
                  "carried state mismatch")
    tiling = report["tiling"]
    check((tiling["tail_width"], tiling["tail_height"]) == g["tail"] and
          tuple(tiling["x_seams"]) == g["x"] and tuple(tiling["y_seams"]) == g["y"] and
          tiling["tile_count"] == g["count"], "seam geometry")
    arena, temp = report["working_set"], report["temporary_storage"]
    check(arena["allocated_bytes"] == arena["reclaimed_bytes"] and arena["live_bytes"] == 0
          and arena["allocations"] == arena["reclamations"] and not arena["live_buffers"],
          "unreclaimed arena")
    check(temp["bytes"] == 4*N and temp["reclaimed"] is True and temp["closed"] is True,
          "temporary store")


def reset_axis(inputs, ref, axis):
    """Deliberately seed each chunk as if it were an image boundary."""
    check(axis in ("x", "y"), "axis")
    frame, old = inputs["input"], inputs["old_acc"]
    horizontal = axis == "x"
    w, h, step = (H, W, 12) if horizontal else (W, H, 85)
    source = transpose(frame, W, H) if horizontal else ref[0]["horizontal_plane"]
    data = []
    for start in range(0, h, step):
        rows = min(step, h-start)
        segment = slice(3*w*start, 3*w*(start+rows))
        acc = None if horizontal else old[segment]
        data.extend(columns(source[segment], w, rows, acc)["output"])
    return columns(transpose(data, H, W), W, H, old)["output"] if horizontal else data


class TileOracle17(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inputs = fixture()
        cls.ref = reference(cls.inputs)

    def test_prototype(self):
        from iir17 import tiled17
        case = tiled17.synthetic_case()
        original = words(self.inputs["input"], N), words(self.inputs["old_acc"], N)
        self.assertEqual((case["width"], case["height"]), (W, H))
        self.assertEqual((case["sigmas"], case["active"], case["weight"]), (SIGMA, ACTIVE, WEIGHT))
        self.assertIs(case["fused_fma"], True)
        for tw, th in TILES:
            self.assertEqual((words(case["frame"], N), words(case["accumulator"], N)), original)
            result = tiled17.run_tiled(**case, tile_width=tw, tile_height=th,
                                       collect_carry_states=True)
            exact(self.ref[0]["output"], result["output"], tw, th)
            verify_report(self.ref, result["report"], tw, th)
            report = result["report"]
            self.assertIs(report["carry_states_collected"], True)
            count = verify_carries(self.ref, report["carry_states"], tw, th)
            self.assertEqual(report["carry_state_report_bytes"], count*4)
        for axis, fault in enumerate(("reset_x_carry", "reset_y_carry")):
            result = tiled17.run_tiled(**case, tile_width=12, tile_height=85, fault=fault)
            expected = self.ref[0]["output"]
            out = result["output"]
            self.assertRaises(ValueError, exact, expected, out, 12, 85)
            wanted, got = words(expected, N), words(out, N)
            seams = geometry(12, 85)["xy"[axis]]
            neighbors = {q for s in seams for q in (s-1, s)}
            self.assertTrue(any(wanted[i:i+12] != got[i:i+12] for i in range(0, 4*N, 12)
                                if (i//12 % W, i//(12*W))[axis] in neighbors))
        self.assertEqual((words(case["frame"], N), words(case["accumulator"], N)), original)

    def test_prototype_rejects_invalid_parity(self):
        from iir17 import tiled17
        for bad in ([], [0.]*(N-1), [0.]*(N+1), [math.nan]*N, [math.inf]*N,
                    [True]*N, [1e40]*N):
            try:
                result = tiled17.endpoint_tail_seam_report(bad, bad, W, H, 12, 85)
            except ValueError:
                continue
            self.assertIs(result["all_exact"], False)

    def test_controls(self):
        full = self.ref[0]
        for tile, count, tail in zip(TILES, (20, 9, 1), ((1, 1), (5, 85), (37, 341)),
                                     strict=True):
            proof = exact(full["output"], list(full["output"]), *tile)
            self.assertEqual((proof["count"], proof["tail"]), (count, tail))
            self.assertEqual(verify_carries(self.ref, carries(self.ref, *tile), *tile),
                             proof["state_words"])
        for axis in ("x", "y"):
            bad = reset_axis(self.inputs, self.ref, axis)
            self.assertRaises(ValueError, exact, full["output"], bad, 12, 85)
        self.assertRaises(ValueError, exact, full["output"], full["vertical_backward_plane"], 12, 85)

    def test_carry_neighbors_and_low_words(self):
        states = carries(self.ref, 12, 85)
        for axis, s in (("x", 12), ("y", 85)):
            for direction in ("+", "-"):
                key = (axis, direction, s)
                broken = states.copy()
                broken[key] = list(broken[key])
                broken[key][1::2] = [0.0]*(len(broken[key])//2)
                self.assertRaises(ValueError, verify_carries, self.ref, broken, 12, 85)
                del broken[key]
                self.assertRaises(ValueError, verify_carries, self.ref, broken, 12, 85)
        self.assertRaises(ValueError, verify_carries, self.ref, states, 16, 128)

    def test_edges_and_nonfinite(self):
        out = self.ref[0]["output"]
        for x, y in ((0, 0), (11, 84), (12, 85), (35, 339), (36, 340)):
            corrupt = list(out)
            index = 3*(W*y+x)+2
            corrupt[index] = -1 if out[index] != -1 else 1
            self.assertRaises(ValueError, exact, out, corrupt, 12, 85)
        self.assertRaises(ValueError, exact, out, out[:-3], 12, 85)
        self.assertRaises(ValueError, exact, out, out, 12., 85)
        self.assertRaises(ValueError, exact, [0.]*N, [-0.]+[0.]*(N-1), 12, 85)
        for x in (math.nan, math.inf, 1e40, True):
            bad = [*out[:-1], x]
            self.assertRaises(ValueError, exact, bad, bad, 12, 85)
