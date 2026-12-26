"""Synthetic mutations. Includes deidentified summaries only. No device access."""
import math
from pathlib import Path
import unittest

import overlay27
import paths27 as p


def fixture(dims):
    out = []
    w, h = dims
    def put(*words):
        out.append("d27 " + " ".join(map(str, words)))
    for site in (2, 3, 5, 6):
        sizes = (16,) if site in (2, 5) else (30, 107.2, 304.72, 553.68)
        for part, um in enumerate(sizes):
            sigma = um * max(dims) / 35000
            small = sigma < 3
            put("active", site, part, "fir" if small else "iir", 1, 1, 1,
                w, h, round(3 * sigma) if small else 0, sigma, sigma, sigma)
            work = [("iir_h_tiled", (h + 31) // 32 * 128, 128), ("iir_df_acc", w * 3, 256)]
            if small:
                work = [("sep_fir_v_tiled", (w + 15) // 16 * ((h + 15) // 16) * 256, 256),
                        ("sep_fir_h_tiled", (w + 255) // 256 * h * 256, 256)]
            for axis, (name, threads, lanes) in enumerate(work):
                groups = math.ceil(threads / lanes)
                stamp = site * 100 + part * 10 + axis * 5
                if small and axis:
                    put("barrier", site, part, 4, 14, 7, 3, stamp, 1, 2048, 2048, 32, 64, 0, 0)
                    put("issued", site, part, 7, 3, stamp, 1, 2048, 2048)
                put("dispatch", site, part, "spk_" + name, threads, min(groups, 65535),
                    math.ceil(groups / 65535), 1, 65535, 7, 3, stamp)
    return ("\n".join(out)).encode()


class Paths(unittest.TestCase):
    def test_arms(self):
        root = Path(__file__).resolve().parents[4] / "engine/src"
        for arm in "BE":
            src = overlay27.sources(root, arm)
            gpu = src["gpu/vulkan_gpu.cpp"]
            self.assertLess(gpu.index("vkCmdDispatch(batch_cb_"), gpu.index("d27 dispatch"))
            self.assertLess(gpu.index("count, barriers.data(), 0, nullptr);"), gpu.index("d27 issued"))
            self.assertEqual("mixture_single_fir_consume" in src["pipeline/blur.cpp"], arm == "E")
        self.assertRaises(ValueError, overlay27.sources, root, "T")

    def test_paths(self):
        ident = ("isolated-B", "default", "default")
        for path, sizes in p.GRIDS.items():
            hist = []
            for i, dims in enumerate(sizes):
                events = p.parse(fixture(dims))
                actual = p.dispatch(dims, events)
                p.dependencies(events)
                self.assertEqual(actual, [[path] * 3] * 2)
                result = p.forecast(path, hist, ident)
                self.assertGreaterEqual(result["floor"], 4776)
                self.assertEqual(result["candidate"] is None, i < 2)
                values = dict.fromkeys(p.FIELDS, (i + 1) * p.M)
                hist.append((p.key(*ident, actual), dims, [values, values]))
                if i >= 2:
                    candidate = result["candidate"]
                    for name in p.FIELDS:
                        observation = dict(candidate)
                        observation[name] += 1
                        self.assertEqual(p.misses(observation, candidate), {name: 1})
                    self.assertEqual(sum(candidate[k] < result["safety"][k] for k in p.FIELDS),
                                     8 if path == "iir" else 0)
            for i in range(3):
                wrong = list(ident)
                wrong[i] = "other"
                self.assertRaises(ValueError, p.forecast, path, hist[:2], wrong)
            self.assertRaises(ValueError, p.forecast, path, hist[1:3], ident)
            self.assertRaises(ValueError, p.forecast, path, hist, ident)
            high = p.forecast(path, hist[:2], ident, [(math.prod(sizes[2]), 5000 * p.M)])
            self.assertGreaterEqual(high["floor"], 6792)
        mixed = p.key(*ident, [["fir", "iir", "off"]] * 2)
        self.assertEqual(p.limits(sizes[2], mixed), p.limits(sizes[2], p.key(*ident, None)))

    def test_binding(self):
        dims = (3456, 6562)
        raw = fixture(dims)

        def confirm(e):
            p.dispatch(dims, e)
            links = p.dependencies(e)
            p.war(e, links, 2, [204, 2, 0, 2, 4, 14, 1, 1, 7, 3],
                  [206, 2, 0, 5, 4, 14, 1, 1, 7, 3])

        confirm(p.parse(raw))
        for name, row, columns in (("active", 2, [1, 3, 6, 9, 10, 11]),
                                   ("barrier", 0, range(14)), ("issued", 0, [0, 1, 2, 3, 4, 7]),
                                   ("dispatch", 1, [0, 1, 3, 4, 5, 6, 7, 8, 9, 10])):
            for c in columns:
                with self.subTest(name=name, col=c):
                    changed = p.parse(raw)
                    changed[name][row][c] += 1
                    self.assertRaises(ValueError, confirm, changed)
        self.assertRaises(ValueError, p.dispatch, dims[::-1], p.parse(raw))
        changed = p.parse(raw)
        changed["order"][2:4] = reversed(changed["order"][2:4])
        self.assertRaises(ValueError, confirm, changed)


    def test_fence(self):
        release = [198, 2, 0, 4, 4, 7, 1, 1, 7, 3]
        alloc = [204, 2, 0, 2, 4, 14, 1, 1, 7, 3]
        write = [210, 2, 0, 5, 4, 14, 1, 1, 8, 4]
        def probe(rows):
            return p.queued_reuse({}, {}, rows, 2, release, alloc, write)
        for stamp, loan in ((199, 7), (205, 14)):
            edge = [stamp, 2, 0, 6, 4, loan, int(loan == 14), 0, 7, 3]
            self.assertEqual(probe([edge]), "fence")
            for i in (4, 5, 7, 8, 9):
                changed = edge.copy()
                changed[i] += 1
                self.assertRaises(ValueError, probe, [changed])
        self.assertRaises(ValueError, probe, [])


    def test_linear(self):
        from quality27 import exact
        for shape in ((6400, 3072), (6563, 3072)):
            n = 3 * math.prod(shape)
            flags = dict.fromkeys("finite linear uncached sameRecipe isolated orientation icc".split(), True)
            self.assertTrue(exact(shape, n, 0., 0, **flags))
            for key in flags:
                self.assertRaises(ValueError, exact, shape, n, 0., 0, **dict(flags, **{key: False}))
            for params in ((shape[::-1], n, 0., 0), (shape, n - 1, 0., 0),
                           (shape, n, 1e-10, 0), (shape, n, 0., 1)):
                self.assertRaises(ValueError, exact, *params, **flags)


    def test_non_divisible(self):
        from cost27 import workload
        for index, arms, tail, rows in ((4, ["18", "20", "host", "device"], [1, 11], 47),
                                        (3, ["20", "host"], [23, 23], 35)):
            result = workload(index)
            self.assertTrue(result["modelOnly"])
            self.assertEqual([r["arm"] for r in result["arms"]], arms)
            width, height = result["dims"]
            for row in result["arms"]:
                self.assertEqual(row["last"], tail)
                if row["arm"] not in ("18", "20"):
                    self.assertEqual(row["chunk"], rows)
                    self.assertEqual(row["waits"], 2 * math.ceil(height / rows))
                    self.assertEqual(row["commands"], 2 * row["waits"])
                if row["arm"] == "20":
                    self.assertEqual(row["payload"], width * height * 108 + 96)
                    self.assertEqual(row["unpack"], width * height * 48)


class AggregateReplay(unittest.TestCase):
    def test_stopped_batches(self):
        from contextlib import redirect_stdout
        from copy import deepcopy
        from io import StringIO
        import ladder
        import results27
        source = ladder.read(Path(__file__).with_name("results27.json"))
        with redirect_stdout(StringIO()):
            results27.replay(source)
            for path, value in (
                (("formal", 1, "order"), source["formal"][0]["order"]),
                (("stop", "valid"), 1),
                (("stop", "blockedFree"), source["stop"]["floor"]),
                (("early", "arm"), "E"),
                (("early", "comparison"), True),
                (("early", "cooldowns"), [60, 90]),
                (("early", "misses"), {}),
                (("early", "span"), 200),
                (("early", "excluded", 0, "free"), [5000, 5010]),
                (("early", "excluded", 0, "blocked", "spread"), 1),
                (("early", "excluded", 1, "blocked", "gpu"), 133),
                (("stop", "low"), 1535),
                (("target", "shortfall"), 0),
                (("target", "elapsedMs"), 599999),
                (("target", "occupied"), 1),
                (("target", "rawAccess"), True),
                (("iir", "qualification", 0, "y", "tailChanged"), 1),
                (("iir", "qualification", 0, "x", "minChangedSides"), 1),
                (("iir", "qualification", 1, "changed"), 1),
                (("iir", "physicalMax", "host"), 4 * p.M + 1),
                (("iir", "qualification", 1, "x", "tailChanged"), 0),
                (("iir", "qualification", 2, "y", "minChangedSides"), 0),
                (("iir", "qualification", 0, "changed"), 1),
                (("counterexamples", "fir", "channels", 1, 2), "iir"),
                (("counterexamples", "iir", "misses"), {}),
                (("counterexamples",), {"fir": source["counterexamples"]["fir"]}),
                (("stop", "values"), {}),
            ):
                doc = deepcopy(source)
                node = doc
                for index in path[:-1]:
                    node = node[index]
                node[path[-1]] = value
                self.assertRaises(ValueError, results27.replay, doc)
            doc = deepcopy(source)
            example = doc["counterexamples"]["iir"]
            for field in ("observed", "misses"):
                example[field]["peak"] += 1024 * p.M
            self.assertRaisesRegex(ValueError, "FIR admission pressure", results27.replay, doc)
        bound = source["formal"][0]["values"]
        self.assertEqual(p.misses(dict(bound, peak=bound["peak"] + 1), bound), {"peak": 1})
