"""Executable static-audit counterexamples for CR-65F-DML-80D7 snapshot 440a1be.

Pure in-memory synthetic inputs only: zero compilation, zero GPU, zero model
loading, zero access to private data or external directories.
"""

from __future__ import annotations

import copy
import re
import sys
import unittest
from pathlib import Path

import numpy as np

ORACLE_DIR = Path(__file__).resolve().parent
DML_DIR = ORACLE_DIR.parent
REPO_ROOT = DML_DIR.parents[3]
sys.path.insert(0, str(DML_DIR))

import quality  # noqa: E402
import replay  # noqa: E402
import trial  # noqa: E402


def _make_probe_report(ep: str = "dml", mode: str = "measure", order: str = "01") -> dict:
    provider = "CPU" if ep == "cpu" else "DirectML"
    calls = []
    for i, ch in enumerate(order):
        calls.append(
            dict(
                position=i,
                imageId=int(ch),
                runSucceeded=True,
                runAttemptsDelta=1,
                runSuccessesDelta=1,
                actualRunSuccessesTotal=i + 1,
                ellipseSubstituted=False,
                midRunFallbackOccurred=False,
                fallbackAttemptsDelta=0,
                providerBefore=provider,
                providerAfterRun=provider,
                providerAfterCall=provider,
                bufferReused=i > 0,
                timing=dict(
                    preprocessMs=5.0,
                    runSyncMs=30.0,
                    normalizeMs=1.0,
                    maskSdfMs=4.0,
                    fullCallMs=41.0,
                    workingSetBytes=600 * (1 << 20),
                ),
            )
        )
    return dict(
        processId=4242,
        status="ok",
        ep=ep,
        mode=mode,
        order=order,
        hardwareConcurrency=24,
        selfChecks=dict(ok=True, failures=[]),
        runtime=dict(
            ortVersion="1.24.4",
            ortApiRequested=24,
            ortApiVersion=24,
            loadedFromOrtDir=True,
            ortModuleVerified=True,
            directmlLoaded=ep != "cpu",
            directmlFromOrtDir=ep != "cpu",
            directmlVersion="1.15.4.0",
        ),
        model=dict(kind="isnet", bytes=trial.MODEL.stat().st_size),
        env=dict(
            threadsEnvSet=False,
            epEnvSet=False,
            deviceEnvSet=False,
            retouchCacheDirSet=False,
            optLevelEnvSet=False,
        ),
        session=dict(
            opened=True,
            openMs=200.0,
            releaseMs=5.0,
            provider=provider,
            sessionFallbackOccurred=False,
            allowFallback=ep == "auto",
            epRequestConfig="" if ep == "auto" else ep,
            requestedDeviceId=0,
            effectiveIntraThreads=24,
            # Mirrors build.mjs:230-252: GPU loop records CreateSession, CPU path does not!
            sessionCreates=[] if ep == "cpu" else [dict(provider="DirectML", ok=True, error="")],
            setters=dict(
                intraOp=dict(called=True, ok=True, value=24),
                interOp=dict(called=True, ok=True, value=1),
                graphOpt=dict(called=True, ok=True, value=1),
            ),
            dmlOptions=dict(
                disableMemPattern=dict(called=True, ok=True),
                executionSequential=dict(called=True, ok=True),
                appendDml=dict(called=True, ok=True),
            ),
        ),
        timing=dict(
            profilingEnabled=mode in ("profile", "strict"),
            validForPerformance=mode == "measure",
        ),
        dxgi=dict(
            ok=True,
            requestedAdapterLuid="0x00000000-0x00012345",
            adapters=[
                dict(
                    index=0,
                    luid="0x00000000-0x00012345",
                    luidHigh=0,
                    luidLow=0x12345,
                    vendorId=0x8086,
                    deviceId=0x46A6,
                    description="Integrated Test GPU",
                    adapterClass="integrated",
                    dedicatedVideoMemoryMiB=128.0,
                    isSoftware=False,
                )
            ],
        ),
        profile=dict(
            parseOk=True,
            totalNodes=250,
            dmlNodes=1 if ep != "cpu" else 0,
            cpuNodes=249 if ep != "cpu" else 250,
            otherNodes=0,
            dmlNodeDurUs=100.0 if ep != "cpu" else 0.0,
        ),
        summary=dict(
            actualRunAttempts=len(order),
            actualRunSuccesses=len(order),
            ellipseFallbacks=0,
            fallbackAttempts=0,
        ),
        calls=calls,
    )


def _make_replay_row(ep: str, outer: float, run_ms: float, samples: list, state: str, **extra) -> dict:
    base = dict(
        n=6,
        ep=ep,
        provider="CPU" if ep == "cpu" else "DirectML",
        fallback=False,
        cached=False,
        created=200.0,
        runs=6,
        outer=outer,
        peakMiB=700.0,
        systemMiB=16000.0,
        cpuMs=250.0,
        meanMHz=None,
        offloadMax=None,
        local=512.0 if ep != "cpu" else None,
        shared=256.0 if ep != "cpu" else None,
        engine=30.0 if ep != "cpu" else None,
        ticks=180.0 if ep != "cpu" else None,
        samples=samples,
        state=state,
        deviceMatch=ep != "cpu",
        reuse=5,
        release=5.0,
        working=[600.0] * 6,
        calls=[[5.0, run_ms, 1.0, 3.0, run_ms + 10.0] for _ in range(6)],
    )
    base.update(extra)
    return base


class ReviewCounterexamples(unittest.TestCase):
    def test_f01_cpu_session_creates_crash(self):
        """F-01: build.mjs only hooks GPU CreateSession, so ep=cpu has sessionCreates=[] and crashes trial.identity()."""
        build_js = (DML_DIR / "native/build.mjs").read_text(encoding="utf-8")
        ort_cpp = (REPO_ROOT / "engine/host/ai/ort_session.cpp").read_text(encoding="utf-8")
        self.assertEqual(build_js.count("probe_obs::record_session_create"), 2)
        self.assertGreaterEqual(ort_cpp.count("api_->CreateSession("), 2)

        cpu_report = _make_probe_report(ep="cpu", mode="measure", order="01")
        self.assertEqual(cpu_report["session"]["sessionCreates"], [])
        with self.assertRaises(ValueError):
            trial.identity(cpu_report, 4242, "cpu", "measure", "01")

    def test_f02_igpu_accepted_as_dml_adapter(self):
        """F-02: trial.adapter() accepts an integrated GPU on index 0 because adapterClass/target LUID is unchecked."""
        igpu_report = _make_probe_report(ep="dml", mode="measure", order="01")
        self.assertEqual(igpu_report["dxgi"]["adapters"][0]["adapterClass"], "integrated")
        # Bug demonstrated: trial.adapter() silently succeeds on integrated GPU!
        luid_key = trial.adapter(igpu_report)
        self.assertEqual(luid_key, 0x12345)

    def test_f03_node_placement_collision_and_cpu_offload_pass(self):
        """F-03: 1/250 DML node (0.4%) passes trial.identity(); DmlFused key overwrite collapses distinct nodes."""
        offload_report = _make_probe_report(ep="dml", mode="profile", order="01")
        # 1 DML node vs 249 CPU nodes (0.4% DML!) passes trial.identity() cleanly.
        trial.identity(offload_report, 4242, "dml", "profile", "01")

        # Reproduce probe.cpp:1027-1029 key overwrite bug on 50 fused DML nodes + 10 CPU nodes.
        probe_cpp = (DML_DIR / "native/probe.cpp").read_text(encoding="utf-8")
        self.assertIn('if (op_name.empty() || op_name.rfind("DmlFused", 0) == 0) node_key = op_name;', probe_cpp)
        events = [
            dict(name=f"DmlFusedNode_{i}", op_name="DmlFusedNode", node_index=str(i), provider="DmlExecutionProvider")
            for i in range(50)
        ] + [
            dict(name=f"Cast_{i}", op_name="Cast", node_index=str(50 + i), provider="CPUExecutionProvider")
            for i in range(10)
        ]
        placements = {}
        for ev in events:
            node_key = ev["name"]
            if ev["node_index"] and (not ev["op_name"] or ev["op_name"].startswith("DmlFused")):
                node_key = ev["op_name"]
            placements.setdefault(node_key, ev["provider"])
        dml_nodes = sum(1 for p in placements.values() if "Dml" in p)
        # True ratio is 50/60 = 83.3%, but collision collapses it to 1/11 = 9.1%!
        self.assertEqual(len(placements), 11)
        self.assertEqual(dml_nodes, 1)

    def test_f04_replay_pools_mixed_357_and_direction_disagreement(self):
        """F-04: replay.summary() pools abnormal/normal mixed pairs and accepts AB/BA direction disagreement."""
        normal_samples = [[t * 500, 170.0] for t in range(1, 7)]  # 500..3000ms -> "normal"
        abnormal_samples = [[t * 500, 60.0] for t in range(1, 7)]  # 500..3000ms -> "abnormal"
        rows = []
        for idx, ep in enumerate(replay.plan(False)):
            if ep == "cpu":
                # Throttled abnormal CPU (20W slow regime) paired with normal DML!
                rows.append(_make_replay_row("cpu", outer=65000.0, run_ms=9000.0, samples=abnormal_samples, state="abnormal"))
            else:
                rows.append(_make_replay_row(ep, outer=3500.0, run_ms=60.0, samples=normal_samples, state="normal"))
        res = replay.summary(rows, False)
        self.assertEqual(res["warm"]["states"], {"abnormal/normal": 8})
        # No active or coldFirst paired metrics exist in replay.summary().
        self.assertNotIn("active", res)
        self.assertNotIn("coldFirst", res)

        # Also demonstrate direction disagreement (AB faster, BA slower) passes replay.summary().
        dir_rows = copy.deepcopy(rows)
        for j in range(1, len(dir_rows) - 1, 2):
            if dir_rows[j]["ep"] == "dml":  # BA pair: make DML slower than CPU
                dir_rows[j]["calls"] = [[5.0, 10000.0, 1.0, 3.0, 10010.0] for _ in range(6)]
                dir_rows[j]["outer"] = 70000.0
        dir_res = replay.summary(dir_rows, False)
        self.assertLess(dir_res["warm"]["order"][0], 0)
        self.assertGreater(dir_res["warm"]["order"][1], 0)

    def test_f05_async_vram_drift_and_overlap_rounding(self):
        """F-05: replay.validate() accepts 500x async undercount + VRAM/WS leaks; overlap_floor crashes on 0.001ms rounding."""
        # 1) 500x async undercount (ticks=5000ms vs sum(runSyncMs)=6ms) + 7500 MiB VRAM + 700 MiB WS leak passes!
        bad_row = _make_replay_row(
            "dml",
            outer=2000.0,
            run_ms=1.0,
            samples=[[500, 170.0], [1000, 170.0]],
            state="uncertain",
            local=7500.0,
            ticks=5000.0,
            working=[600.0, 600.0, 600.0, 900.0, 1100.0, 1300.0],
        )
        replay.validate(bad_row, "dml", 6)

        # 2) overlap_floor crashes when %.3f formatting makes call[1].left = call[0].right - 0.001 ms!
        c0_end = round(100.0004, 3)  # 100.000
        # Suppose call 1 started at 100.0004 and ended at 150.0004 (fullCallMs=50.0004->50.000, or 50.0006->50.001)
        c1_end = round(150.0004, 3)  # 150.000
        c1_full = round(50.0006, 3)  # 50.001 -> left = 150.000 - 50.001 = 99.999 < 100.000!
        windows = [[50.0, c0_end], [c1_end - c1_full, c1_end]]
        with self.assertRaises(ValueError):
            replay.overlap_floor([[0.0, 200.0]], windows, slack=5.0)

    def test_f06_recovery_trap16_and_auto_dml_guard(self):
        """F-06: probe.cpp rejects bad inputs before session.open (Trap 16), and skips DirectML.dll check on ep=auto."""
        probe_cpp = (DML_DIR / "native/probe.cpp").read_text(encoding="utf-8")
        load_pos = probe_cpp.index("load_input(id, inputDir")
        open_pos = probe_cpp.index("session.open(cfg, openError)")
        self.assertLess(load_pos, open_pos)
        self.assertIn('rep.allowFallback == false && epArg == "dml" && !rep.directmlLoaded', probe_cpp)
        self.assertIn('if (c.midRunFallbackOccurred && modeArg != "auto")', probe_cpp)

    def test_f07_redactor_space_path_leak(self):
        """F-07: probe.cpp Redactor::apply() stops at whitespace, leaking spaces/tails & RAW filenames."""
        probe_cpp = (DML_DIR / "native/probe.cpp").read_text(encoding="utf-8")
        self.assertIn("!std::isspace(static_cast<unsigned char>(text[end]))", probe_cpp)

        # Faithful mirror of probe.cpp:365-390 drive-letter scrubber on a spaced Windows path
        raw_name = "".join(["DSC", "04821.", "ARW"])
        spaced = "failed to open " + "\\".join(["D:", "Private Shoot", "Client Name", raw_name])
        scrubbed = re.sub(r'[A-Za-z]:[\\/][^\s"\'<>),;]+', "<path>", spaced)
        # Only "D:\Private" was replaced; the rest leaked verbatim!
        self.assertIn("Shoot\\Client Name\\" + raw_name, scrubbed)

    def test_f08_short_dml_always_uncertain(self):
        """F-08: A 1.5s DML arm sampled every 0.49s has only 3 points (<5, <2000ms) -> structurally 'uncertain'."""
        short_samples = [[490.0, 170.0], [980.0, 170.0], [1470.0, 170.0]]
        self.assertEqual(replay.classify(short_samples), "uncertain")

    def test_f09_quality_secondary_boundary_and_selftest_bugs(self):
        """F-09: quality.components() flips lost=1 on 1-px jitter at 20%; selftest.mjs computes areaRel from pre-morph mask."""
        p = np.zeros((1024, 1024), np.float32)
        p[100:400, 100:400] = 0.95
        p[100, 100:200] = 0.50001
        colors = np.zeros((100, 100, 3), np.float32)
        m = np.zeros((100, 100), np.uint8)
        m[10:42, 10:42] = 1  # primary ~1024 px
        # Primary: 25x40 = 1000 px; Secondary: 10x20 = 200 px (exact 20% of 1000)
        a_mask = np.zeros((100, 100), dtype=bool)
        a_mask[10:35, 10:50] = True
        a_mask[60:70, 60:80] = True
        b_mask = a_mask.copy()
        b_mask[60, 60] = False  # 1 single pixel jitter: 199/1000 = 19.9%
        self.assertEqual(quality.components(a_mask), 2)
        self.assertEqual(quality.components(b_mask), 1)

        selftest_js = (DML_DIR / "native/selftest.mjs").read_text(encoding="utf-8")
        self.assertIn("const areaA = a.mask.reduce(", selftest_js)
        self.assertIn("`image{imageId}: sdf_mean_abs_diff", selftest_js)


if __name__ == "__main__":
    unittest.main()
