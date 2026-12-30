"""Synthetic replay receipts, without importing the producer or opening a log."""
import contextlib
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import replay


def rows(start=1):
    data = []
    for i, stage in enumerate(["idle"] * 5 + ["startup", "preview", "export"] + ["drain"] * 5):
        idle = i < 5
        used = 2500 if idle else (4000 if i < 10 else 2628)
        row = dict(seq=i + 1, ts_mono_s=start + (i + 1) * .25, elapsed_s=(i + 1) * .25,
                   gap_s=.25, stage=stage, complete=i == 12, admitted=not idle,
                   limit_pct=78, temp_limit_c=85, idle_load_limit_pct=40, idle_cpu_limit_pct=40,
                   on_ac=True, temp_c=60, sampled_peak_is_lower_bound=True,
                   timing_claims_allowed=False, campaign_kind="quality_only", breach_flags=[],
                   physical_mib=20000, commit_mib=30000, cpu_load_pct=10, gpu_load_pct=20,
                   vram_used_mib=used, vram_total_mib=8188, vram_pct=100 * used / 8188,
                   exit_code=0 if i in (8, 9) else None, budget_mib=3100 if idle else 0,
                   ceiling_mib=None if idle else (2628 if i == 12 else 5600))
        if idle:
            row.update(margin_mib=409.4, remaining_mib=377.24)
        data.append(row)
    return data


def record(pv=1, style="none"):
    zero = dict(pixels=8236816, peak=0, l1=0, changed=0, over=0, mae8=0)
    def frame():
        view = zero.copy()
        if pv == 1:
            view.update(peak=514, l1=514, changed=1, over=1, mae8=2 / 24710448)
        return dict(print_cached=[False] * 3, proof8_vs_file=zero.copy(), view16_vs_file=view)
    return dict(complete=True, pv=pv, style=style, size=[3514, 2344], half=True, gpu_bayer=True,
                icc_match=True, repeat_equal=dict(view=True, proof=True, file=True),
                first=frame(), second=frame())


class Replay(unittest.TestCase):
    def test_peak_and_other_changed_pixels(self):
        for over, peak in ((1, 65535), (0, 513)):
            m = dict(pixels=8236816, changed=2, over=over, peak=peak, l1=peak,
                     mae8=peak / (3 * 8236816 * 257))
            with self.assertRaises(ValueError):
                replay.metrics(m, False, False)
            m.update(l1=peak + 1, mae8=(peak + 1) / (3 * 8236816 * 257))
            replay.metrics(m, False, False)

    def test_batch(self):
        # Simulate the serialized records, not the cell or resource monitor.
        files = {}
        for i, (pv, style) in enumerate(replay.CELLS):
            root = Path(f"pv{pv}-{style}")
            files[root / "samples.jsonl"] = "".join(json.dumps(r) + "\n" for r in rows(start=1 + 10*i))
            files[root / "data/result.json"] = json.dumps(record(pv, style))
        with patch.object(replay, "read", side_effect=files.__getitem__), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(replay.replay(Path(".")), 0)
            key = Path("pv2-none/samples.jsonl")
            original = files.pop(key)
            self.assertEqual(replay.replay(Path(".")), 2)
            for replacement in (original[:-1], files[Path("pv1-none/samples.jsonl")],
                                original.replace('"seq": 1,', '"seq": 1, "seq": 1,', 1)):
                files[key] = replacement
                self.assertEqual(replay.replay(Path(".")), 2)
            failed = rows()[0]
            failed.update(cpu_load_pct=42, breach_flags=["cpu_load_breach"])
            files[key] = json.dumps(failed) + "\n"
            with contextlib.redirect_stdout(io.StringIO()) as captured:
                self.assertEqual(replay.replay(Path(".")), 2)
            self.assertIn("pv2-none preceding_cells 3 monitor_stop", captured.getvalue())

    def test_bad_samples(self):
        for i, changes in [(1, dict(cpu_load_pct=40)), (3, dict(gpu_load_pct=40)),
                           (0, dict(remaining_mib=0)), (2, dict(commit_mib=16384)),
                           (6, dict(physical_mib=6144)), (5, dict(temp_c=85)),
                           (7, dict(on_ac=False)), (7, dict(gap_s=1.01)), (5, dict(seq=7)),
                           (7, dict(vram_used_mib=5601, vram_pct=560100/8188)),
                           (8, dict(exit_code=2)), (9, dict(exit_code=None)),
                           (10, dict(vram_used_mib=2629, vram_pct=262900/8188)),
                           (10, dict(complete=True)), (12, dict(complete=False))]:
            data = rows()
            data[i].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replay.samples(data, -1, None)

    def test_bad_result(self):
        for sub, changes in [(None, dict(half=False)), (None, dict(pv=True)),
                             (None, dict(icc_match=False)), ("repeat_equal", dict(file=False)),
                             ("first", dict(print_cached=[False, True, False])),
                             ("second", dict(proof8_vs_file=record()["first"]["view16_vs_file"]))]:
            d = record()
            (d if sub is None else d[sub]).update(changes)
            with self.assertRaises(ValueError):
                replay.result(d, 1, "none")
        wrong = record()
        wrong["pv"] = 2
        with self.assertRaises(ValueError):
            replay.result(wrong, 2, "none")


if __name__ == "__main__":
    unittest.main()
