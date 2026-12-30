"""Synthetic, offline cold endpoints. No photos, product subprocess, GPU or gate."""

from contextlib import ExitStack
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import numpy as np
import tifffile

import cell
import cross_cell as c
import cross_review as review
import cross_run as run
from guarded import Monitor
from test_replay import rows

ICC = b" " * 36 + b"acsp" + b" " * 88
ONE = 1065353216
# Independent order from the six frozen rows. Two pixels, one exactly at 514.
TARGET = "VFVFVVFFFVVF"
MODE = [None] * 4 + ["off", "off", "on", "on", "on", "off", None, None]
IMAGES = {key: np.array([[[1, 2, 3], [4, 5, 6 + delta]]], "<u2")
          for key, delta in (("V", 0), ("F", 514))}


class Fake:
    def __init__(self, cmd, env, i, fault):
        self.i, self.env, self.fault = i, env, fault
        self.resources = cmd[-1]
        self.outputs = 0
        self.p = SimpleNamespace(pid=i + 1, poll=lambda: 0, kill=lambda: None,
                                 stdout=io.BytesIO(), wait=lambda timeout: int(fault == "exit"))
        self.early = {}
        self.stderr = ["open session 3514x2344 gpu-bayer unpack "]
        if env.get("R05_ARM") != MODE[i] or ("R05_SEED" in env) != (i == 2):
            raise AssertionError("arm")
        if any(k.startswith("RAW01") or (i < 2 and k.startswith("R05_")) for k in env):
            raise AssertionError("inherited")

    def call(self, method, args):
        def result(**kw):
            return {"ok": True, "result": kw}, b""

        if method == "hello":
            return result(backend=dict(available=True, api="vulkan", render_core="native-vulkan",
                                       device_name="card", math_mode="test"),
                          resources_dir=self.resources, process_versions=[1],
                          methods=["render_view", "export_frame", "get_params"])
        if method == "open":
            self.params = args["params"]
            return result(kind="raw", session="session", params=self.params, width=2, height=1,
                          full_resolution=False, timings_ms={"prefetch_hit": False}, process_version=1,
                          metadata={"orientation": 1, "model": "ILCE-7M4"})
        if method == "get_params":
            return result(params=self.params)
        if method in ("close", "shutdown"):
            return result()
        i = self.i
        export = i % 2
        self.outputs += 1
        seq = self.outputs
        if (method != ("export_frame" if export else "render_view")
                or args["generation"] != i * 2 + seq or args["process_version"] != 1):
            raise AssertionError("request")
        cached = (seq == 2 and self.fault != "recompute") or self.fault == "cold"
        cam = TARGET[i] == "F"
        rgb = IMAGES[TARGET[i]].copy()
        if self.fault == "one_code" and seq == 2:
            rgb[0, 0, 0] += 1
        if self.fault == "wrong_direction":
            rgb = IMAGES["V" if cam else "F"]
        if i >= 2:
            probe = dict(tag=self.env["R05_TAG"], seq=seq, arm=MODE[i] or "native",
                         export=export, w=2, h=1, channels=4 - export, bits=16,
                         cached=int(cached), origin=1 if cached else seq,
                         kernel="spk_minilab", table=c.TABLE, side=65,
                         variant="spk_minilab", matrix_variant="spk_cctf_decode_matmul3",
                         decode_variant="", pack_variant="spk_view_pack",
                         cam_variant="spk_cam16ucs_compress" if cam else "",
                         matrix=[ONE] * 9, src=1, dst=0, cam=int(cam), shoulder=0,
                         k=[ONE] * 12 + [0, ONE, 1086324736, 0] + [ONE] * 6 if cam else [],
                         cam_table="f" * 16 if cam else "", linear="equal")
            if i == 2 and seq == 1:
                probe["linear"] = "seed"
                Path(self.env["R05_REFERENCE"]).write_bytes(bytes(24))
            if isinstance(self.fault, dict) and seq == 2:
                probe.update(self.fault)
            with Path(self.env["R05_RECEIPT"]).open("a") as f:
                print(json.dumps(probe), file=f)
        info = dict(print_cached=cached, generation=args["generation"] + int(self.fault == "generation"),
                    timings_ms={"source": {}} if self.fault == "redecode" else {})
        if export:
            path = Path(args["path"])
            tifffile.imwrite(path, rgb, photometric="rgb", extratags=[(34675, 7, len(ICC), ICC, False)])
            return result(**info, path=str(path), width=2, height=1, color_space="sRGB",
                          bytes=path.stat().st_size, content_sha256=c.digest(path))
        image = dict(width=2, height=1, source_width=2, source_height=1, color_space="sRGB",
                     format="rgba16", geometry={}, row_bytes=16)
        rgba = np.full((1, 2, 4), 65535, "<u2")
        rgba[:, :, :3] = rgb
        return result(**info, tier="full", image=image, process_version=1)[0], rgba.tobytes()


class Cold(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        for module in (c, review, cell):
            stack.enter_context(patch.object(module, "SIZE", (2, 1)))
        stack.enter_context(patch.dict(os.environ, RAW01D_ARM="on", R05_ARM="on", R05_SEED="1"))
        stack.enter_context(patch.object(cell, "stage"))
        self.root = Path(stack.enter_context(TemporaryDirectory())).resolve()
        (self.root / "io").mkdir()
        (self.root / "io/sRGB.icc").write_bytes(ICC)

    def simulate(self, batch, fault=None, index=3, *, quality=False, tracked=False, late=False,
                 quiet=False, stop=None):
        tracked = tracked or quiet
        quality = quality or tracked
        out = self.root / batch
        out.mkdir()
        cfg = SimpleNamespace(out=out, resources=self.root, host="fake", source="synthetic")
        manifest = dict(batch=batch, start=1, product=c.PRODUCT, device="card, 1, uuid")
        if quality:
            manifest.update(admission="quality_only_cpu_observed_v1", run="test", gate_pid=123,
                            acquired_utc="2026-12-30T06:00:00+00:00")
            events = [dict(event="acquired", run="test", kind="measure", pid=123,
                           started=manifest["acquired_utc"]),
                      dict(event="released", run="test", exit=0, time="2026-12-30T06:03:00+00:00")]
            if late or stop:
                events[-1]["exit"] = 2
            (out.parent / "measure.log").write_text("".join(json.dumps(r) + "\n" for r in events))
        if tracked:
            manifest.update(admission="quality_only_process_vram_v2", luid=71)
        if quiet:
            manifest.update(admission=c.QUIET, files={"source": "synthetic"})
            c.save(out.parent / "preflight.json", dict(files=manifest["files"], luid=71,
                                                       device=manifest["device"]))
        c.save(out / "manifest.json", manifest)
        now = 1
        for n in (1, 2):
            tag = f"{batch}_idle{n}"
            with (out / (tag + ".jsonl")).open("w") as log:
                for j in range(61):
                    row = dict(rows()[0], tag=tag, seq=j + 1, ts_mono_s=now + 1.5 + j / 2,
                               gap_s=.5, elapsed_s=.5 + j / 2, complete=j == 60)
                    if quality:
                        row.update(idle_cpu_limit_pct=None, cpu_load_pct=50 if j == 5 else 10)
                    if quiet and n == 1:
                        used = 2371 if stop == "idle" else 2372
                        row.update(vram_used_mib=used, vram_pct=used*100/8188,
                                   remaining_mib=8188*.73-used-3100)
                    print(json.dumps(row), file=log)
            now += 31.5
        if stop == "idle":
            return out
        state, pids, pairs = {}, set(), []
        for i in range(12):
            desc = c.describe(manifest, i)
            here = out / desc["tag"]
            here.mkdir()
            c.save(here / "expected.json", state)
            with (here / "samples.jsonl").open("w") as log:
                trace = rows(now + 4)
                if stop == "entry":
                    trace[4].update(vram_used_mib=2501, vram_pct=2501*100/8188,
                                    remaining_mib=8188*.73-2501-3100)
                if quality:
                    trace.insert(-1, dict(trace[-2]))
                    for j, r in enumerate(trace, 1):
                        r.update(seq=j, idle_cpu_limit_pct=None, cpu_load_pct=40 if j == 2 else 10,
                                 ts_mono_s=now + 4 + j / 4, elapsed_s=j / 4)
                if not tracked:
                    for r in trace:
                        print(json.dumps(dict(r, tag=desc["tag"])), file=log)
            if stop == "entry":
                with (here / "samples.jsonl").open("w") as log:
                    for row in trace[:5]:
                        t = row["ts_mono_s"]
                        role = dict(known=False, before=False, after=False, dedicated=None, shared=None)
                        a = dict(start=t-.12, pdh=t-.04, end=t-.03, adapter=2456, worker=role,
                                 target=role, other={})
                        print(json.dumps(dict(row, tag=desc["tag"], accounts=a,
                                              binding=c.signature([desc, 71, None, None]))), file=log)
                    print(json.dumps(dict(tag=desc["tag"], seq=6, stage="idle", complete=False,
                                          gap_s=.01, ts_mono_s=t+.01,
                                          breach_flags=["startup_span"])), file=log)
                (here / "stage").write_text("startup")
                (here / "worker.log").touch()
                c.save(here / "scans.json", [[now+3.9, True]])
                return out
            now += 7.25
            with TemporaryDirectory(dir=here) as tmp:
                def host(cmd, env):
                    return Fake(cmd, env, i, fault if index == i else None)

                result = c.run(cfg, manifest, desc, state.copy(), Path(tmp), host)
            result.update(started=now - 1.75, seconds=.25)
            if tracked:
                result.update(started=now - 1.95, seconds=.77)
                if late:
                    trace = trace[:10]
                    first = trace[8]["ts_mono_s"]
                    for j in range(10):
                        used = 2551 if j == 9 else 2656
                        when = first + .5 + j * .52
                        trace.append(dict(trace[-1], seq=11+j, ts_mono_s=when,
                                          gap_s=.52 if j else .25, elapsed_s=2.75+j*.52,
                                          exit_code=None, vram_used_mib=used,
                                          vram_pct=used*100/8188,
                                          breach_flags=["drain_time"] if j == 9 else []))
                self.tracked_fixture(here, desc, result, trace)
            c.save(here / "result.json", result)
            if late:
                return out
            review.verify_process(out, manifest, i, state, pids)
            if i % 2:
                pairs.append(review.pair(out, manifest, i))
        c.save(out / "complete.json", dict(end=now + 1, manifest=c.signature(manifest),
                                          pairs=pairs, processes=12))
        return out

    def tracked_fixture(self, here, desc, result, trace):
        target = dict(pid=result["pid"], birth=456, ready=result["started"]+.01)
        worker = dict(pid=9999, birth=123)
        c.save(here / "worker.json", worker)
        c.save(here / "target.json", target)
        scans = [[trace[0]["ts_mono_s"]-.3, True]]
        scans.extend([r["ts_mono_s"]+.01, True] for r in trace[10:-1])
        c.save(here / "scans.json", scans)
        with (here / "samples.jsonl").open("w") as log:
            for i, r in enumerate(trace):
                t = r["ts_mono_s"]
                live = 5 <= i < 8
                role = dict(known=i >= 5, before=live, after=live, dedicated=None, shared=None)
                host = dict(role, dedicated=900, shared=10) if live else role
                a = dict(start=t-.12, pdh=t-.04, end=t-.03, adapter=2480, target=host,
                         worker=role, other={"0": 32})
                keys = [worker, target] if i >= 5 else [None, None]
                print(json.dumps(dict(r, tag=desc["tag"], accounts=a,
                                      binding=c.signature([desc, 71, *keys]))), file=log)

    def test_quiet_both_windows_and_first_five_at_boundary(self):
        out = self.simulate("quiet", quiet=True)
        self.assertEqual(len(review.review(out)), 6)
        path = out.parent / "preflight.json"
        path.write_text(json.dumps(dict(c.load(path), luid=72)))
        with self.assertRaisesRegex(cell.Stop, "preflight"):
            review.review(out)

    def test_quiet_cross_window_jump_must_stop_before_entry(self):
        out = self.simulate("jump", quiet=True, stop="idle")
        with self.assertRaisesRegex(cell.Stop, "idle_span points=122 .*span_mib=129"):
            review.review(out)
        (out / "jump_00").mkdir()
        with self.assertRaisesRegex(cell.Stop, "after_stop"):
            review.review(out)

    def test_startup_screen_precedes_popen(self):
        here = self.root / "precheck"
        here.mkdir()
        args = SimpleNamespace(job=1, active="test", accounts=None)
        watch = MagicMock()
        watch.admit.return_value = rows()[:5]
        watch._record.side_effect = run.GuardStop("startup_span")
        with patch.object(run, "alone", return_value=True), patch.object(run.time, "sleep"), \
                patch.object(run, "owns_gate", return_value=True), \
                patch.object(run.subprocess, "Popen") as spawn:
            factory = MagicMock()
            factory.return_value.__enter__.return_value = watch
            with self.assertRaisesRegex(run.GuardStop, "startup_span"):
                run.guarded_process(args, here, dict(tag="a"), 8188, [], here / "stage", factory,
                                    idle=[dict(vram_used_mib=2371)])
            watch._record.assert_called_once_with("idle", ["startup_span"])
            spawn.assert_not_called()

    def test_quiet_last_admission_point_must_stop_before_worker(self):
        out = self.simulate("rise", quiet=True, stop="entry")
        with self.assertRaisesRegex(cell.Stop, "entry_span points=127 .*span_mib=129"):
            review.review(out)
        c.save(out / "rise_00/worker.json", {})
        with self.assertRaisesRegex(cell.Stop, "startup_worker"):
            review.review(out)

    def test_tracked_crossover(self):
        out = self.simulate("tracked", tracked=True)
        self.assertEqual([r["peak"] for r in review.review(out)], [514, 514, 0, 0, 514, 514])
        for name, field, value, reason in (
                ("tracked_01/target", "pid", 9999, "process_keys"),
                ("tracked_00/target", "birth", 999, "process_binding"),
                ("tracked_00/worker", "birth", 456, "process_binding"),
                ("manifest", "luid", 72, "process_binding"),
                ("manifest", "admission", review.QUALITY, "device_binding")):
            path = out / (name + ".json")
            old = path.read_bytes()
            path.write_text(json.dumps(dict(c.load(path), **{field: value})))
            with self.subTest(name=name, field=field), self.assertRaisesRegex(cell.Stop, reason):
                review.review(out)
            path.write_bytes(old)

        log = out / "tracked_00/samples.jsonl"
        old = log.read_bytes()
        for mode in ("single", "gap", "cross_exit", "missing", "overrun", "stale", "no_binding"):
            trace = c.readings(log)
            for j in ([5, 7] if mode == "single" else [6]):
                a = trace[j]["accounts"]
                if mode in ("single", "gap"):
                    a["target"].update(dedicated=None, shared=None)
                    a["worker"].update(dedicated=999, shared=10)
                elif mode == "cross_exit":
                    a["target"]["after"] = False
                elif mode == "missing":
                    del trace[j]["accounts"]
                elif mode == "overrun":
                    a["end"] += 1
                elif mode == "stale":
                    trace[-1]["accounts"]["target"]["before"] = True
                else:
                    del trace[j]["binding"]
            log.write_text("".join(json.dumps(r) + "\n" for r in trace))
            with self.subTest(mode=mode), self.assertRaises((cell.Stop, KeyError)):
                review.review(out)
            log.write_bytes(old)

    def test_tail_agreement_requires_both_decreases_in_one_continuous_slot(self):
        trace = [dict(accounts=dict(adapter=a, other={"x": x, "y": y, "z": z}))
                 for a, x, y, z in [(700, 70, 200, 170), (700, 100, 200, 170),
                                     (650, 50, 100, 120), (630, 40, 80, 100)]]
        self.assertEqual(review.tail_agreement(trace), (3, 1, (50, 20)))
        for invalid in (None, True, -1, float("nan"), float("inf")):
            trace[0]["accounts"]["other"]["z"] = invalid
            with self.subTest(invalid=invalid), self.assertRaises((ValueError, cell.Stop)):
                review.tail_agreement(trace)
        del trace[0]["accounts"]["other"]["z"]
        self.assertEqual(review.tail_agreement(trace), (2, 0, (50, 20)))
        trace[-1]["accounts"]["adapter"] = 650
        trace[-1]["accounts"]["other"]["x"] = 50
        self.assertEqual(review.tail_agreement(trace), (2, 0, (50, 0)))

    def test_real_sample_after_deadline_is_only_a_diagnosis(self):
        out = self.simulate("late", tracked=True, late=True)
        with self.assertRaisesRegex(cell.Stop, "drain_late limit_mib=2628 in_time=9 "
                                    "min_excess_mib=28 late_mib=2551 late_s=5.180000"):
            review.review(out)
        log = out / "late_00/samples.jsonl"
        old = log.read_bytes()
        for mode in ("early", "mixed", "extra", "card", "clock", "process", "forged_pass"):
            trace = c.readings(log)
            if mode == "early":
                trace[-1]["accounts"]["start"] -= .12
            elif mode == "mixed":
                trace[-2].update(vram_used_mib=2628, vram_pct=2628*100/8188)
            elif mode == "extra":
                trace[-1]["breach_flags"].append("stale")
            elif mode == "card":
                trace[-1]["vram_total_mib"] += 1
            elif mode == "clock":
                trace[-1]["gap_s"] += .01
            elif mode == "process":
                trace[-1]["accounts"]["target"]["after"] = True
            else:
                trace[-1].update(breach_flags=[], complete=True, ceiling_mib=2628)
            log.write_text("".join(json.dumps(r) + "\n" for r in trace))
            with self.subTest(mode=mode), self.assertRaises((cell.Stop, ValueError)) as raised:
                review.review(out)
            self.assertNotIn("process_1_drain_late", str(raised.exception))
            log.write_bytes(old)

    def test_all_and_recompute(self):
        for name in ("normal", "recompute"):
            results = review.review(self.simulate(name, name))
            self.assertEqual([r["peak"] for r in results], [514, 514, 0, 0, 514, 514])

    def test_observed_cpu_full_batch_and_policy_binding(self):
        out = self.simulate("fresh", quality=True)
        self.assertEqual([r["peak"] for r in review.review(out)], [514, 514, 0, 0, 514, 514])
        acquire, release = c.readings(out.parent / "measure.log")
        for change in (dict(exit=False), dict(run="other"), dict(time="2026-12-30T06:00:01+00:00"),
                       dict(time="2026-12-30T06:30:01+00:00")):
            with self.subTest(change=change), self.assertRaises(cell.Stop):
                review.verify_lock([acquire, {**release, **change}], c.load(out / "manifest.json"), 150)
        log = out / "fresh_00/samples.jsonl"
        original = review.readings(log)
        for index, field, value in ((0, "idle_cpu_limit_pct", 40), (1, "cpu_load_pct", True),
                                    (5, "cpu_load_pct", -1), (1, "gpu_load_pct", 40),
                                    (2, "timing_claims_allowed", True), (3, "gap_s", 1.01),
                                    (-4, "vram_used_mib", 2629)):
            changed = [r.copy() for r in original]
            changed[index][field] = value
            if field == "vram_used_mib":
                changed[index]["vram_pct"] = value * 100 / 8188
            log.write_text("".join(json.dumps(r) + "\n" for r in changed))
            with self.subTest(field=field), self.assertRaises((ValueError, cell.Stop)):
                review.review(out)
        path = out / "manifest.json"
        manifest = c.load(path)
        for unknown in (None, "timing"):
            path.write_text(json.dumps(dict(manifest, admission=unknown)))
            with self.assertRaisesRegex(cell.Stop, "admission"):
                review.review(out)
        del manifest["admission"]
        path.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(cell.Stop, "idle_policy"):
            review.review(out)

    def test_drain_timeout_is_a_rejection_even_for_small_excess(self):
        path = self.root / "samples.jsonl"
        trace = [dict(r, tag="x", idle_cpu_limit_pct=None) for r in rows(4)[:10]]
        for j in range(8):
            trace.append(dict(trace[-1], seq=11+j, ts_mono_s=7+j/2, elapsed_s=3+j/2,
                              gap_s=.5, exit_code=None, vram_used_mib=2634,
                              vram_pct=2634 * 100 / 8188))
        trace.append(dict(tag="x", stage="drain", seq=19, ts_mono_s=11.5, gap_s=1,
                          complete=False, breach_flags=["residual", "drain_time"]))

        def replay_stop():
            path.write_text("".join(json.dumps(row) + "\n" for row in trace))
            review.monitor(self.root, 0, None, dict(tag="x", index=0), observe_cpu=True)

        with self.assertRaisesRegex(cell.Stop, "limit_mib=2628 fresh=8 min_excess_mib=6"):
            replay_stop()
        trace[-2].update(vram_used_mib=2628, vram_pct=2628 * 100 / 8188)
        with self.assertRaisesRegex(cell.Stop, "drain_unconfirmed"):
            replay_stop()
        trace[0]["breach_flags"] = ["occupancy"]
        with self.assertRaisesRegex(ValueError, "monitor_stop"):
            replay_stop()

    def test_cpu_is_observed_only_for_quality(self):
        self.assertIsNone(run.Guard.idle_cpu_limit)
        self.assertEqual(Monitor.idle_cpu_limit, 40)
        idle = [dict(rows()[0], tag="x", seq=j, ts_mono_s=2+j/2, gap_s=.5,
                     elapsed_s=j/2, complete=j == 61, idle_cpu_limit_pct=None)
                for j in range(1, 62)]

        def first(**fields):
            return review.window([dict(idle[0], **fields), *idle[1:]], 1, None, "x", observe_cpu=True)

        for cpu in (40, 50, 100):
            self.assertEqual(first(cpu_load_pct=cpu)[1], 8188)
        for key, value in (("cpu_load_pct", False), ("cpu_load_pct", None),
                           ("cpu_load_pct", 101), ("cpu_load_pct", float("nan")),
                           ("gpu_load_pct", 40), ("temp_c", 85), ("vram_used_mib", 2876),
                           ("commit_mib", 16384), ("idle_cpu_limit_pct", 40),
                           ("on_ac", False), ("timing_claims_allowed", True)):
            with self.subTest(key=key, value=value), self.assertRaises((cell.Stop, ValueError)):
                first(**{key: value})
        del idle[0]["cpu_load_pct"]
        with self.assertRaises(KeyError):
            first()

    def test_stop(self):
        for i, fault in enumerate(("exit", "generation", "cold", "redecode", "one_code",
                                   {"tag": "foreign"}, {"seq": 1}, {"origin": 2},
                                   {"matrix": [0] * 9}, {"cam": 0}, {"k": [ONE] * 22},
                                   {"shoulder": 1}, {"table": "0" * 16}, {"linear": "seed"},
                                   {"variant": "spk_minilab_image_linear"}, {"cam_variant": ""})):
            with self.subTest(fault=fault), self.assertRaises(cell.Stop):
                self.simulate(str(i), fault)
        with self.assertRaisesRegex(cell.Stop, "endpoint_changed"):
            self.simulate("reverse", "wrong_direction", 8)

    def test_reject_permissive_json(self):
        for line in ('{"seq":1,"seq":2}', '[1e5000]', '[NaN]', '[Infinity]'):
            with self.assertRaises(ValueError):
                c.decode(line)
        self.assertFalse(review.aligned({"generation": True}, {"generation": 1}))
        path = self.root / "broken"
        path.write_text('{"seq":1}')
        with self.assertRaises(cell.Stop):
            c.readings(path)

    def test_other_batch_same_shape_and_same_pixels(self):
        root = self.simulate("a")
        other = self.simulate("b")
        (root / "a_04/result.json").write_bytes((other / "b_04/result.json").read_bytes())
        with self.assertRaisesRegex(cell.Stop, "process"):
            review.review(root)

    def test_stop_sample_and_threshold(self):
        # No gate, timer or monitor here. Replay the short prefix including the failed point.
        for n, load in ((1, 50), (2, 40)):
            tag = f"example_idle{n}"
            prefix = [dict(rows()[0], seq=j, tag=tag, ts_mono_s=2 + j / 2,
                           gap_s=.5, elapsed_s=j / 2, complete=False) for j in range(1, 7)]
            prefix[-1].update(cpu_load_pct=load, breach_flags=["cpu_load_breach"])
            with self.assertRaisesRegex(cell.Stop, f"idle_{n}_sample_6_cpu_load_breach"):
                review.window(prefix, 1, None, tag)
            prefix[-1].update(cpu_load_pct=39)
            with self.assertRaisesRegex(cell.Stop, "idle_sequence"):
                review.window(prefix, 1, None, tag)

    def test_changed_linear_and_idle(self):
        root = self.simulate("changed")
        (root / "linear.bin").write_bytes(bytes(23) + b"\x80")
        with self.assertRaises(cell.Stop):
            review.review(root)
        idle = review.readings(root / "changed_idle1.jsonl")
        with self.assertRaises(ValueError):
            review.window([dict(idle[0], cpu_load_pct=False), *idle[1:]], 1, None, "changed_idle1")
        for key, value in (("cpu_load_pct", 40), ("gpu_load_pct", 40), ("vram_used_mib", 2876),
                           ("physical_mib", 16384), ("temp_c", 85), ("on_ac", False)):
            with self.subTest(key=key), self.assertRaises(cell.Stop):
                review.window([dict(idle[0], **{key: value}), *idle[1:]], 1, None, "changed_idle1")


if __name__ == "__main__":
    unittest.main()
