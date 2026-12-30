"""Synthetic checks only. No PDH query, CUDA call, photo or external process."""
import unittest
from unittest.mock import patch

from cell import Stop
from vram_meter import Scope, select
from vram_review import calibrate, drain, telemetry
from replay import samples
from test_replay import rows


def role(live, value=None):
    return dict(known=True, before=live, after=live, dedicated=value,
                shared=None if value is None else 0)


def control():
    trace = []
    for i in range(52):
        t = i/4
        held = 3 <= t < 10
        a = dict(start=t, pdh=t+.03, end=t+.035, worker=role(True, 288 if held else 32),
                 target=role(2.6 <= t < 4), adapter=2300 if held else 2000)
        trace.append(dict(seq=i+1, ts_mono_s=t+.04, gap_s=.25, accounts=a,
                          vram_used_mib=2300 if held else 2000))
    stamps = dict(primed=.1, before=2.9, held=3, releasing=9.9, freed=10, unbinding=12.8)
    return trace, stamps


class Vram(unittest.TestCase):
    def test_card_identity_and_missing_values(self):
        inst = "pid_11_luid_0x00000000_0x00000abc_phys_0"
        self.assertEqual(select({inst: 0, inst.replace("abc", "def"): 130}, 0xabc, True), {11: 0})
        for values in ({}, {inst: None}, {inst: -1}, {inst: True}, {inst: float("nan")},
                       {inst + "#1": 1}, {inst[:-1]+"1": 0}, {inst.replace("abc", "111"): 0}):
            with self.subTest(values=values), self.assertRaises(Stop):
                select(values, 0xabc, True)

    def test_no_invented_zero(self):
        trace, _ = control()
        telemetry(trace)
        self.assertIsNone(trace[12]["accounts"]["target"]["dedicated"])
        trace[12]["accounts"]["target"]["shared"] = 0
        with self.assertRaisesRegex(Stop, "meter_instance"):
            telemetry(trace)

    def test_control_and_shadow(self):
        trace, stamps = control()
        self.assertTrue(calibrate(trace, stamps, 4, 2000)["shadow_reject"])
        trace[20]["vram_used_mib"] = 2128
        self.assertFalse(calibrate(trace, stamps, 4, 2000)["shadow_reject"])
        trace[20]["vram_used_mib"] = 2129
        self.assertTrue(calibrate(trace, stamps, 4, 2000)["shadow_reject"])
        trace[20]["accounts"]["worker"]["after"] = False
        with self.assertRaisesRegex(Stop, "hold_coverage"):
            calibrate(trace, stamps, 4, 2000)

    def test_absent_signal_clock_and_release(self):
        trace, stamps = control()
        with self.assertRaisesRegex(Stop, "control_order"):
            calibrate(trace, dict(stamps, releasing=9), 4, 2000)
        for r in trace:
            r["accounts"]["worker"]["dedicated"] = 32
        with self.assertRaisesRegex(Stop, "calibration_response"):
            calibrate(trace, stamps, 4, 2000)
        trace[-1]["accounts"]["end"] += 1
        with self.assertRaisesRegex(Stop, "meter_window"):
            telemetry(trace)

    def test_real_checks_require_four_final_points_and_empty_job(self):
        t = rows()
        t.insert(-1, dict(t[-2]))
        for i, r in enumerate(t, 1):
            r.update(seq=i, ts_mono_s=1+i/4, elapsed_s=i/4, idle_cpu_limit_pct=None,
                     accounts=dict(target=role(False), worker=role(False)))
        scans = [[.8, True]] + [[r["ts_mono_s"]+.01, True] for r in t[-4:-1]]
        samples(t, 0, None, observe_cpu=True)
        self.assertEqual(drain(t, scans)["tail"], [128]*4)
        t[-4]["vram_used_mib"] += 1
        with self.assertRaisesRegex(Stop, "recovery"):
            drain(t, scans)
        t[-4]["vram_used_mib"] -= 1
        scans[-2][1] = False
        with self.assertRaisesRegex(Stop, "recovery"):
            drain(t, scans)
        scans[-2][1] = True
        t[-1]["ts_mono_s"] = t[8]["ts_mono_s"] + 5
        with self.assertRaisesRegex(Stop, "recovery"):
            drain(t, scans)

    def test_background_anonymous_and_target_at_both_edges(self):
        class Data:
            def collect(self):
                return 1.01, 1.02, dict(card={0: 123}, dedicated={121: 10, 322: 50},
                                        shared={121: 0, 322: 18})
        scope = Scope(Data(), None)
        scope.target = dict(pid=121)
        scope.worker = dict(pid=199)
        with patch("vram_meter.time.monotonic", return_value=1), \
                patch("vram_meter.live", side_effect=[True, True, True, False]):
            scope.read(lambda: None)
        self.assertEqual(scope.row["other"], {"0": 50})
        self.assertFalse(scope.row["target"]["after"])
        self.assertIsNone(scope.row["worker"]["dedicated"])


if __name__ == "__main__":
    unittest.main()
