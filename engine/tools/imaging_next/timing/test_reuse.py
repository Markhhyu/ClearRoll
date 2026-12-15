"""Synthetic controls for exposure-table and coordinate replay, no host required."""

import copy
import json
from contextlib import redirect_stderr, redirect_stdout
import io
from itertools import product
import unittest
from unittest.mock import Mock, patch

import churn
import reuse


def key(text):
    return str(text) * 64


def session(letters, coords, number=1):
    events = [{"seq": i, "table": key(t), "coord": None if c == "?" else "off" if c == "-" else key(c)}
              for i, (t, c) in enumerate(zip(letters, coords, strict=True), 1)]
    return {"id": f"{number:032x}", "count": len(events), "events": events}


def report(*sessions):
    return {"format": "reuse-v1", "manifest_sha256": key("a"), "approved": True,
            "sessions": list(sessions)}


def simulate(*sessions):
    return reuse.analyze_events(report(*sessions), key("a"))


def fixture():
    # Independent reference: front of this list is most recent.
    cache = ["A"]
    counters = dict(hits=2, misses=3, setup_cam16=2, setup_tc_luts=1)
    samples = []
    for pair, arm, stock in churn.schedule(2):
        hit = stock in cache
        if hit:
            cache.remove(stock)
        cache = [stock] + cache[:3]
        after = dict(hits=counters["hits"] + 3 + hit, misses=counters["misses"] + (not hit),
                     setup_cam16=2, setup_tc_luts=len(cache))
        samples.append(dict(pair=pair, arm=arm, stock=stock, pixel_sha256=reuse.R2_PIXELS[stock],
                            setup_before=counters.copy(), setup_after=after, set_params_ms=10,
                            render_ms=2, switch_ms=12, repeat_ms=1))
        counters = after
    return dict(samples=samples, summary=churn.summary(samples, 2), pairs=2,
                scope="synthetic host B->A churn; setup counters combine CAM16 and tc_lut",
                manifest_sha256=reuse.R2_MANIFEST, fixture_sha256=reuse.R2_FIXTURE,
                device=dict(available=True, api="vulkan", render_core="native-vulkan"),
                api="1.2", process_version=2, stocks=churn.STOCKS, routes=churn.ROUTES,
                paper=churn.PAPER, target="B->A", warmup_pair=-1)


class ReplayTests(unittest.TestCase):
    def test_unknown_baseline_unapproved_and_missing_events(self):
        source = session("ab", "11")
        denied = dict(report(source), approved=False)
        for bad in (denied, report(), report(source, source), dict(report(source), manifest_sha256=key("b")),
                    report(dict(source, count=3)), report(dict(source, id="photo")),
                    report(dict(source, path="extra")), {"perfMetrics": {}}):
            with self.assertRaises(ValueError):
                reuse.analyze_events(bad, key("a"))

    def test_bad_records(self):
        for update in (dict(seq=1), dict(seq=3), dict(seq=2.0), dict(table=None),
                       dict(table="a"), dict(coord="guess"), dict(filename="extra")):
            source = session("ab", "11")
            source["events"][1].update(update)
            with self.assertRaises(ValueError):
                simulate(source)
        with self.assertRaises(ValueError):
            reuse.load(Mock(read_text=Mock(return_value='{"seq":1,"seq":2}')))

    def test_host_identity_and_counter_trajectory(self):
        original = fixture()
        for field in ("manifest_sha256", "fixture_sha256", "target", "scope", "api"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                reuse.analyze_churn([dict(original, **{field: "wrong"})])
        for stocks in (dict(churn.STOCKS, E="kodak_vision3_500t"), {"A": churn.STOCKS["A"]}):
            with self.assertRaises(ValueError):
                reuse.analyze_churn([dict(original, stocks=stocks)])
        for index, side, field in ((0, "setup_before", "hits"), (1, "setup_after", "setup_tc_luts"),
                                   (3, "setup_before", "setup_cam16"), (9, "setup_after", "misses"),
                                   (20, "setup_after", "hits")):
            bad = copy.deepcopy(original)
            bad["samples"][index][side][field] += 1
            with self.assertRaises(ValueError):
                reuse.analyze_churn([bad])
        with self.assertRaises(ValueError):
            reuse.analyze_churn([original, original])
        for i in (0, -1):
            bad = copy.deepcopy(original)
            bad["samples"].pop(i)
            with self.assertRaises(ValueError):
                reuse.analyze_churn([bad])

    def test_only_independent_timing_batches_count_as_new_runs(self):
        original = fixture()
        extra = copy.deepcopy(original)
        extra["samples"][0]["junk"] = "duplicate"
        with self.assertRaises(ValueError):
            reuse.analyze_churn([extra])
        for update in (dict(set_params_ms=10.0, render_ms=2.0, repeat_ms=1.0),
                       dict(switch_ms=12.00000001)):
            duplicate = copy.deepcopy(original)
            duplicate["samples"][0].update(update)
            reuse.analyze_churn([duplicate])  # Still a valid batch on its own.
            with self.assertRaisesRegex(ValueError, "duplicate host evidence"):
                reuse.analyze_churn([original, duplicate])
        other = copy.deepcopy(original)
        other["samples"][0].update(set_params_ms=11, switch_ms=13)
        result = reuse.analyze_churn([original, other])
        self.assertEqual(result["runs"], 2)
        self.assertEqual(result["all"]["table_queries"], 60)

    def test_reject_missing_labels_relabelled_pixels_and_wrong_renderer(self):
        for field in ("stocks", "device"):
            bad = fixture()
            del bad[field]
            with self.assertRaises(ValueError):
                reuse.analyze_churn([bad])
        bad = fixture()
        for row in bad["samples"]:
            if row["stock"] == "E":
                row["pixel_sha256"] = key("3")
        with self.assertRaises(ValueError):
            reuse.analyze_churn([bad])
        for field in ("stock", "arm"):
            bad = fixture()
            bad["samples"][0][field] = "B"
            with self.assertRaises(ValueError):
                reuse.analyze_churn([bad])
        bad = fixture()
        bad["device"]["render_core"] = "other"
        with self.assertRaises(ValueError):
            reuse.analyze_churn([bad])

    def test_output_does_not_echo_keys(self):
        source = session("ab", "11")
        output = json.dumps(simulate(source))
        for token in (key("a"), key("b"), key("1"), source["id"]):
            self.assertNotIn(token, output)
        errors, out = io.StringIO(), io.StringIO()
        with patch("reuse.load", side_effect=OSError("sensitive_path")), redirect_stderr(errors), redirect_stdout(out):
            self.assertEqual(reuse.main(["--events", "sensitive_path", "--expected-manifest", key("a")]), 1)
        self.assertNotIn("sensitive_path", errors.getvalue())
        self.assertEqual(out.getvalue(), "")

    def test_no_guessing_or_skipping_warmup(self):
        result = reuse.analyze_churn([fixture()])
        self.assertEqual(result["all"]["table_misses"], 17)
        self.assertEqual(result["measured"]["table_hits"], 10)
        self.assertEqual(result["target"]["table_queries"], 4)
        self.assertEqual(result["target"]["coordinate_queries"], 2)
        self.assertEqual(result["target"]["potential_reuses"], [0, 2])
        self.assertEqual(result["target"]["if_shared_default_d55"], 2)

    def test_only_table_misses_touch_the_coordinate_slot(self):
        # A-B-A-C: the A hit must not evict B's coordinate before C.
        result = simulate(session("abac", "1212"))
        self.assertEqual(result["table_hits"], 1)
        self.assertEqual(result["coordinate_queries"], 3)
        self.assertEqual(result["potential_reuses"], [1, 1])
        self.assertEqual(result["potential_rate_per_lookup"], [1 / 3, 1 / 3])
        self.assertEqual(result["potential_rate_per_event"], [1 / 4, 1 / 4])

    def test_recency_and_eviction(self):
        # A is refreshed before E. B, rather than A, is evicted.
        result = simulate(session("abcdaeab", "11111111"))
        self.assertEqual((result["table_hits"], result["table_misses"]), (2, 6))
        self.assertEqual(result["potential_reuses"], [5, 5])

    def test_cold_sessions_and_disabled_compression(self):
        result = simulate(session("ab", "11"), session("ab", "11", 2))
        self.assertEqual((result["table_hits"], result["coordinate_queries"]), (0, 4))
        self.assertEqual(result["potential_reuses"], [2, 2])
        bypass = simulate(session("aba", "---"))
        self.assertEqual(bypass["compression_off_misses"], 2)
        self.assertIsNone(bypass["potential_rate_per_lookup"])
        self.assertEqual(simulate(session("abc", "1-1"))["potential_reuses"], [1, 1])

    def test_cold_unknown_then_known_bypass_and_repeat(self):
        # R3-02: four table misses, and three coordinate lookups: miss, uncertain, hit.
        result = simulate(session("abcd", "?a-a"))
        self.assertEqual(result["table_misses"], 4)
        self.assertEqual(result["compression_off_misses"], 1)
        self.assertEqual(result["coordinate_queries"], 3)
        self.assertEqual(result["unknown_keys_on_lookup"], 1)
        self.assertEqual(result["uncertain"], 1)
        self.assertEqual(result["potential_reuses"], [1, 2])
        self.assertEqual(result["coordinate_misses"], [1, 2])

    def test_bounds_cover_all_two_key_completions(self):
        for keys in product("12?", repeat=3):
            low, high = simulate(session("abc", keys))["potential_reuses"]
            for missing in product("12", repeat=keys.count("?")):
                replacements = iter(missing)
                resolved = [next(replacements) if key == "?" else key for key in keys]
                actual = int(resolved[0] == resolved[1]) + int(resolved[1] == resolved[2])
                self.assertTrue(low <= actual <= high, keys)

    def test_coordinate_conflict_even_on_a_table_hit(self):
        for coords in ("12", "1-", "?-"):
            with self.assertRaises(ValueError):
                simulate(session("aa", coords))
        with self.assertRaises(ValueError):
            simulate(session("a", "1"), session("a", "2", 2))

    def test_unknown_bounds_include_the_following_lookup(self):
        result = simulate(session("abcde", "1?112"))
        self.assertEqual(result["unknown_keys_on_lookup"], 1)
        self.assertEqual(result["uncertain"], 2)
        self.assertEqual(result["potential_reuses"], [1, 3])
        self.assertEqual(result["coordinate_misses"], [2, 4])
        self.assertEqual(simulate(session("a", "?"))["potential_reuses"], [0, 0])


if __name__ == "__main__":
    unittest.main()
