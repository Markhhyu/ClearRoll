"""Synthetic counterexamples. These tests never open an engine or generate CPU load."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
import tifffile

from cell import Stop, digest
import cpu_pulse as p
import cpu_review as review
import cpu_run as run
import cpu_trial as trial
from cross_cell import signature
from test_replay import rows


class CPU(unittest.TestCase):
    def test_missed_or_late(self):
        work = [(.2, .4, .15, 10)] * p.THREADS
        meter = [(i / 20, i*4, i*10) for i in range(12)]
        self.assertTrue(p.exposure(work, meter, [0, .5])["hit"])
        for span in ((0, .19), (.41, .9), (.25, .5)):
            self.assertFalse(p.exposure(work, meter, span)["hit"])
        quiet = [(i / 20, i*9, i*10) for i in range(12)]
        self.assertFalse(p.exposure(work, quiet, [0, .5])["hit"])
        with self.assertRaises(Stop):
            p.exposure([(.2, .4, 0, 10)] * p.THREADS, meter, [0, .5])

    def test_unavailable_counter_is_not_zero(self):
        with patch.object(p, "cpu_times", side_effect=[(0, 0), OSError("sensor")]):
            with self.assertRaises(OSError), p.Meter() as meter:
                meter.thread.join(1)
        for bad in [(1, 1, 0), (2, 0, 1), (.1, -1, 2), (.5, 1, 0)]:
            with self.assertRaises(Stop):
                list(p.intervals([(0, 0, 0), bad]))

    def test_time_weighting(self):
        # 50% for 0.1 s, then 10% for 0.9 s. Weighted result is 14%, not 30%.
        self.assertEqual(list(p.second_bins([(0, 0, 0), (.1, 5, 10), (1, 86, 100)])), [14])

    def test_admission_distinguishes_guard_and_counter(self):
        r = rows()
        for j, row in enumerate(r):
            row.update(sensor_start=row["ts_mono_s"]-.1, sensor_end=row["ts_mono_s"]-.01)
        m = dict(device="gpu, driver")
        baseline = dict(index=1, arm="B", pid=123, device="gpu", math="v", started=2.3, ended=3,
                        request=[2.4, 2.8], work=[], meter=[(2.39, 0, 0), (2.8, 2, 5)],
                        manifest=signature(m))
        admission = dict(work=[(1.4, 1.59, .18, 10)]*16,
                         meter=[(1+i/20, i*4, i*10) for i in range(27)])
        admission["exposure"] = p.exposure(admission["work"], admission["meter"], [1.15, 2.24])
        stats = review.arm_data(1, baseline, admission, r, m)
        self.assertTrue(stats["pulse"]["hit"])
        self.assertFalse(stats["old_gate_hit"])
        r[1]["cpu_load_pct"] = 40
        self.assertTrue(review.arm_data(1, baseline, admission, r, m)["old_gate_hit"])
        r[0]["cpu_load_pct"] = 50
        early = review.arm_data(1, baseline, admission, r, m)
        self.assertFalse(early["old_gate_hit"])
        self.assertEqual(early["first_crossing"], 1)
        with self.assertRaises(Stop):
            review.arm_data(1, dict(baseline, arm="C"), admission, r, m)

    def test_inconclusive_is_not_equivalent(self):
        trials = [dict(arm=a, admission=50 if a == "B" else 20, view_peak=60 if a == "C" else 15,
                       old_gate_hit=True, pulse=dict(hit=True)) for a in "ABCCBA"]
        self.assertTrue(all(review.coverage(trials).values()))
        trials[1]["old_gate_hit"] = False
        self.assertFalse(review.coverage(trials)["entry_contrast"])
        trials[2]["pulse"]["hit"] = False
        self.assertFalse(review.coverage(trials)["request_contrast"])
        trials[1]["old_gate_hit"] = True
        trials[2]["pulse"]["hit"] = True
        self.assertTrue(all(review.coverage(trials).values()))
        trials[0]["admission"] = 40
        self.assertFalse(any(review.coverage(trials).values()))

    def test_reject_spliced_time(self):
        gate = [dict(started="2026-12-30T06:12:00+00:00"), dict(time="2026-12-30T06:12:01+00:00")]
        with self.assertRaisesRegex(Stop, "release_time"):
            review.lock_duration(gate, 61)
        meter = [(i, 9*i, 10*i) for i in range(65)]
        with self.assertRaisesRegex(Stop, "idle_coverage"):
            review.idle_stats([{"sensor_start": 33}, {"sensor_end": 64}], meter)

    def test_guarded_quality_only(self):
        data = rows(5)
        for row in data:
            row.update(tag="0", idle_cpu_limit_pct=None, sensor_start=row["ts_mono_s"]-.1,
                       sensor_end=row["ts_mono_s"]-.01)
        data[1]["cpu_load_pct"] = 50
        review.trace(data, "0", 8188, 1)
        for key, value in (("cpu_load_pct", False), ("cpu_load_pct", 101), ("temp_c", 85),
                           ("gpu_load_pct", 40), ("physical_mib", 16384), ("on_ac", False),
                           ("timing_claims_allowed", True), ("vram_used_mib", 2876)):
            with self.subTest(key=key), self.assertRaises((Stop, ValueError)):
                review.trace([dict(data[0], **{key: value}), *data[1:]], "0", 8188, 1)
        with self.assertRaises(Stop):
            review.trace(data[:-1], "0", 8188, 1)
        self.assertEqual(run.Quality.idle_cpu_limit, None)
        from guarded import Monitor
        self.assertEqual(Monitor.idle_cpu_limit, 40)

    def test_pixel_profile_and_generation(self):
        with TemporaryDirectory() as directory, patch.object(review, "SIZE", (2, 1)):
            d = Path(directory)
            frames = []
            for n in (1, 2):
                (d / f"{n}.icc").write_bytes(b"profile")
                pins = []
                for k in ("view", "proof", "file"):
                    path = d / f"{n}-{k}.bin"
                    array = np.arange(6, dtype=np.uint8)
                    if k != "proof":
                        array = array.astype("<u2") * 257 + int(k == "view")
                    array.tofile(path)
                    pins.append(digest(path))
                frames.append(dict(generation=n, cache=[n == 2, True, True], pins=pins))
            review.verify_frames(d, 0, frames, {}, b"profile")
            with self.assertRaisesRegex(Stop, "profile"):
                review.verify_frames(d, 0, frames, {}, b"profild")
            for key, value in (("generation", 1), ("cache", [False, True, True])):
                with self.assertRaisesRegex(Stop, "generation"):
                    review.verify_frames(d, 0, [frames[0], dict(frames[1], **{key: value})], {}, b"profile")
            for i, k in enumerate(("view", "proof", "file")):
                path = d / f"2-{k}.bin"
                data = path.read_bytes()
                path.write_bytes(bytes([data[0] ^ 1]) + data[1:])
                frames[1]["pins"][i] = digest(path)
                with self.assertRaisesRegex(Stop, "pixel_" + k):
                    review.verify_frames(d, 0, frames, {}, b"profile")
                path.write_bytes(data)
                frames[1]["pins"][i] = digest(path)

    def test_bayer_fixture(self):
        with TemporaryDirectory() as directory, patch.object(trial, "SIZE", (80, 64)):
            file = Path(directory) / "x.dng"
            trial.fixture(file)
            with tifffile.TiffFile(file) as image:
                page = image.pages[0]
                self.assertEqual(page.shape, (128, 160))
                self.assertEqual(page.bitspersample, 16)
                self.assertEqual(page.tags[33422].value, bytes([0, 1, 1, 2]))
                self.assertGreater(np.ptp(page.asarray()), 55000)
            with self.assertRaises(Stop):
                trial.fixture(file)


if __name__ == "__main__":
    unittest.main()
