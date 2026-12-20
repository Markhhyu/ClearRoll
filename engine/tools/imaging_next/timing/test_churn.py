"""CPU-only controls for churn.py. No process, GPU or input file."""

import copy
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import churn


class Fixture:
    """Minimal in-memory host using a four-entry recency list."""

    def __init__(self):
        self.p = Mock()
        self.p.wait.return_value = 0
        self.cache = []
        self.sequence = ""
        self.hits = self.misses = 0

    def call(self, method, params=None):
        result, pixels = {}, b""
        if method == "hello":
            counters = dict(hits=self.hits, misses=self.misses, setup_cam16=1, setup_tc_luts=len(self.cache))
            result = dict(backend=dict(available=True, api="vulkan", render_core="native-vulkan"),
                          capabilities={"backend": dict(vulkan_api_version="1.2", session_cache=counters)},
                          resources_dir=".")
        elif method in ("open", "set_params"):
            if method == "open":
                self.params = params["params"]
            else:
                self.params = {**self.params, **params["delta"]}
            code = next(k for k, name in churn.STOCKS.items() if self.params["film_stock"] == name)
            self.sequence += code
            if code in self.cache:
                self.cache.remove(code)
                self.hits += 1
            else:
                self.misses += 1
            self.cache = (self.cache + [code])[-4:]
            self.cached = False
            result = dict(process_version=2, session="s", invalidated="shoot", params=self.params)
        elif method == "render_view":
            image = dict(width=2, height=1, row_bytes=16, processed=True, format="rgba16", color_space="sRGB")
            result = dict(print_cached=self.cached, tier="full", process_version=2, image=image)
            self.cached = True
            pixels = self.sequence[-1].encode() * 16
        elif method == "memory_report":
            result = {"pool": {"frame_high_water_bytes": 0}}
        elif method not in ("close", "shutdown"):
            raise AssertionError(method)
        return {"ok": True, "result": result}, pixels


class ChurnTests(unittest.TestCase):
    @patch.multiple(churn, WIDTH=2, HEIGHT=1)
    def setUp(self):
        self.host = Fixture()
        self.rows = churn.pilot(self.host, Path("fake.png"), Path.cwd(), "1.2", 2)["samples"]

    def test_pairing_and_timings(self):
        hot, cold = "BCDBA", "CDEBA"
        self.assertEqual(self.host.sequence, "A" + cold + hot + hot + cold + cold + hot)
        for row in self.rows:
            row["set_params_ms"] = 999 if row["pair"] < 0 or row["stock"] != "A" else (
                10 + row["pair"] * 2 if row["arm"] == "resident" else 15)
        result = churn.summary(self.rows, 2)["set_params_ms"]
        self.assertEqual(result["resident"], {"p50": 11, "p95": 12})
        self.assertEqual(result["paired_evicted_minus_resident"], {"p50": 4, "p95": 5})

    def test_bad_sequences_and_pixel_drift(self):
        for rows in (self.rows[:-1], self.rows[::-1], self.rows[10:]):
            with self.assertRaisesRegex(ValueError, "incomplete"):
                churn.summary(rows, 2)
        self.rows[-1]["pixel_sha256"] = "different"
        with self.assertRaisesRegex(ValueError, "drift"):
            churn.summary(self.rows, 2)

    def test_combined_counters(self):
        for index, field in ((-1, "misses"), (-6, "misses"), (-1, "hits"),
                             (-1, "setup_cam16"), (-1, "setup_tc_luts")):
            rows = copy.deepcopy(self.rows)
            rows[index]["setup_after"][field] += 1
            with self.subTest(index=index, field=field), self.assertRaisesRegex(ValueError, "setup"):
                churn.summary(rows, 2)

    def test_bad_frame(self):
        frame, pixels = self.host.call("render_view")
        for change in (dict(print_cached=False), dict(process_version=1), dict(tier="live")):
            with self.assertRaises(ValueError):
                churn.check_frame({**frame["result"], **change}, pixels, True)
        with self.assertRaises(ValueError):
            churn.check_frame(frame["result"], pixels[:-1], True)


if __name__ == "__main__":
    unittest.main()
