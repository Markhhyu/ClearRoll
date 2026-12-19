"""Real synthetic self-test for the lifecycle diagnostic host (device required).

Runs one fresh release host per phase with the repository's locked DirectML
model and DLLs:
  - Arm B (CLEARROLL_AI_KEEP_SEGMENTER=1) continuous slots, mask cache hit,
    isolated disk prediction-cache hit, distinct-image Run, resident session,
    default idle status (90 s), configure 120 s, explicit unload/rebuild,
    invalid slot failure recovery, module provenance check, memory diagnostics.
  - In-process production quality export under the process-private cwd, read
    back through #359 quality.read.
  - Arm A default immediate release with two distinct slots.
  - Explicit CPU reference arm.

Only synthetic inputs (the two #359 public scenes plus deterministic synthetic
derivatives) are used.  A fresh caller-supplied work directory outside the
repository is required; nothing is written into the repository.
"""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import driver  # noqa: E402

REPO = driver.REPO
INPUTS_MJS = REPO / "scripts/inference-study/isnet/inputs.mjs"
DML_DEFAULT_MODEL = REPO / "engine/resources_product/segmentation/isnet-general-use.onnx"


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def srgb_encode(linear):
    a = np.clip(linear, 0.0, 1.0).astype(np.float64)
    out = np.where(a <= 0.0031308, 12.92 * a, 1.055 * np.power(a, 1.0 / 2.4) - 0.055)
    return np.clip(out, 0.0, 1.0).astype(np.float32)


def generate_scenes(work):
    scenes = work / "scenes"
    res = subprocess.run(["node", str(INPUTS_MJS), str(scenes)],
                         capture_output=True, text=True, timeout=120)
    require(res.returncode == 0, "scene-generation-failed")
    lin0 = np.fromfile(scenes / "0.f32", dtype="<f4").reshape(1024, 1024, 3)
    lin1 = np.fromfile(scenes / "1.f32", dtype="<f4").reshape(1024, 1024, 3)
    require(bool(np.isfinite(lin0).all() and np.isfinite(lin1).all()),
            "scene-not-finite")
    s0 = srgb_encode(lin0)
    s1 = srgb_encode(lin1)
    assets = work / "assets"
    assets.mkdir()
    base = (s0 * 255.0 + 0.5).astype(np.uint8)
    base_photo = assets / "synthetic-base.png"
    Image.fromarray(base, mode="RGB").save(base_photo)
    # Deterministic synthetic derivative distinct from both public scenes.
    s_mirror = np.ascontiguousarray(s1[:, ::-1, :])
    return {"scene0": s0, "scene1": s1, "mirror1": s_mirror}, base_photo


def wait_log(host, needle, minimum=1, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if host.log.count(needle) >= minimum:
            return True
        time.sleep(0.01)
    return host.log.count(needle) >= minimum


def require_ok_events(host, label):
    summary = host.verify_events()
    require(summary.get("ok") is True, f"events-{label}")
    return summary


def run_arm_b(build, work, ort, model, scenes, base_photo, stop):
    folder = work / "host-b"
    folder.mkdir()
    checks = {}
    with driver.Host(build, folder, ort, model, stop, "B", "auto",
                     cache_dir=True, mem=True, verify=False) as h:
        h.write_slot(0, scenes["scene0"])
        h.write_slot(1, scenes["scene0"])
        h.write_slot(2, scenes["scene1"])
        h.write_slot(3, scenes["mirror1"])
        h.write_slot(4, np.ascontiguousarray(scenes["scene0"][::-1, :, :]))

        h.open(base_photo)
        require(h.raw is False, "synthetic-base-not-raster")

        # 1. First slot: cold session + real Run.
        mark = h.event_mark()
        elapsed0, cov0, _ = h.subject(slot=0, return_payload=True)
        require(elapsed0 > 0 and len(cov0) == 256 * 256, "coverage-shape")
        require(h.classify_slot_outcome(0, mark) == "real_run", "b-first-run")
        creates = [e for e in h.events_named("session_create") if e.get("success")]
        require(len(creates) == 1 and creates[0]["provider"] == "DirectML"
                and creates[0]["isnet"] is True, "b-session-create")
        first_gen = creates[0]["gen"]
        runs = h.events_named("run_begin")
        require(len(runs) == 1 and runs[0]["gen"] == first_gen, "b-run-gen")
        require(len(h.events_named("session_release")) == 0, "b-premature-release")
        h.module_check(dml=True)

        # 2. Same slot again: in-memory mask cache hit, no new Run.
        mark = h.event_mark()
        h.subject(slot=0)
        require(h.classify_slot_outcome(0, mark) == "same_image_mask_cache_hit",
                "b-mask-cache")
        require(len(h.events_named("run_begin")) == 1, "b-no-run-on-mask-hit")

        # 3. Different slot with identical input: isolated disk prediction cache.
        mark = h.event_mark()
        h.subject(slot=1)
        require(h.classify_slot_outcome(1, mark) == "same_image_prediction_cache_hit",
                "b-prediction-cache")
        require(len(h.events_named("run_begin")) == 1, "b-no-run-on-pred-hit")
        require(len(list(h.cache_dir.rglob("*.crsp"))) >= 1, "b-cache-file-missing")

        # 4. Different slot with distinct input: real Run, same resident session.
        mark = h.event_mark()
        _, cov2, _ = h.subject(slot=2, return_payload=True)
        require(h.classify_slot_outcome(2, mark) == "real_run", "b-distinct-run")
        require(cov0 != cov2, "b-distinct-output")
        runs = [e for e in h.events_named("run_begin") if e["gen"] == first_gen]
        require(len(runs) == 2 and runs[1]["bufferReused"] is True, "b-buffer-reuse")
        require(len([e for e in h.events_named("session_create")
                     if e.get("success")]) == 1, "b-session-not-reused")
        require(len(h.events_named("session_release")) == 0, "b-released-despite-keep")
        checks["distinct_outputs_differ"] = True

        # 5. Real status: bare host default idle is 90 s; configure 120 s.
        st = h.ai_status()
        task = st["tasks"]["subject-segmentation"]
        require(task["loaded"] is True and task["provider"] == "DirectML",
                "b-status-loaded")
        require(st["idle_timeout_secs"] == 90, "default-idle-90")
        cfg = h.configure_runtime(idle_timeout_secs=120)
        require(cfg["ai"]["idle_timeout_secs"] == 120, "configure-120")
        require(h.ai_status()["idle_timeout_secs"] == 120, "status-120")
        require(any(e["name"] == "ai_configure" and e.get("idleTimeoutSecs") == 120
                    for e in h.events), "ai-configure-event")
        checks["default_idle_90"] = True
        checks["configure_120"] = True

        # 6. Explicit unload, then rebuild with a fresh distinct image.
        un = h.ai_unload(task="subject-segmentation")
        require(un["unloaded"] == 1, "explicit-unload-count")
        require(h.ai_status()["tasks"]["subject-segmentation"]["loaded"] is False,
                "explicit-unload-status")
        require(any(e["name"] == "session_release" and e.get("reason") == "explicit"
                    for e in h.events), "explicit-unload-event")
        mark = h.event_mark()
        h.subject(slot=3)
        require(h.classify_slot_outcome(3, mark) == "real_run", "rebuild-run")
        creates = [e for e in h.events_named("session_create") if e.get("success")]
        require(len(creates) == 2 and creates[1]["gen"] > creates[0]["gen"],
                "rebuild-new-generation")
        checks["explicit_unload_rebuild"] = True

        # 7. Failure recovery: missing/bad slot inputs rejected, session survives.
        bad_params = dict(
            session=h.sid, width=256, height=256, no_film=True,
            adjustments=dict(localAdjustments=[dict(
                kind="subject", invert=False, feather=0.35, exposure=1.0)]),
        )
        mark = h.event_mark()
        for bad_slot in (7, -1, 8, "0"):
            r = h.rpc_allow_error("mask_preview", **dict(bad_params, slot=bad_slot))
            require(r["ok"] is False and r["error"] == "bad_request",
                    "bad-slot-not-rejected")
        require(h.alive(), "host-died-after-bad-slot")
        require(any(e["name"] == "slot_rejected" for e in h.events_since(mark)),
                "slot-rejected-event")
        ended = [e for e in h.events_since(mark)
                 if e["name"] == "request_end" and e.get("success") is False]
        require(len(ended) == 4 and all(e.get("errorCode") == "bad_request"
                                        for e in ended), "failure-events")
        mark = h.event_mark()
        h.subject(slot=4)
        require(h.classify_slot_outcome(4, mark) == "real_run", "post-failure-run")
        # Session was still resident, so no third CreateSession.
        require(len([e for e in h.events_named("session_create")
                     if e.get("success")]) == 2, "failure-poisoned-session")
        checks["failure_recovery"] = True

        # 8. Memory diagnostic events carry local usage/budget and LUID.
        mem_events = [e for e in h.events
                      if e.get("name") in ("request_begin", "request_end", "run_begin",
                                           "run_end", "mem_stage")
                      and e.get("memOk") is True]
        require(len(mem_events) > 0, "memory-diagnostic-missing")
        require(all(e.get("memBudget", 0) > 0 for e in mem_events[:4]),
                "memory-budget-zero")
        require(all(e.get("luidMatch") is True for e in mem_events),
                "dxgi-vulkan-luid-mismatch")
        require(any(e["name"] == "mem_stage" for e in mem_events),
                "memory-stage-missing")
        require(any(e["name"] == "mem_stage" and e.get("stage") == "S1"
                    for e in mem_events), "s1-stage-missing")
        checks["memory_diagnostic"] = True
        checks["mem_budget_positive"] = True
        checks["luid_match"] = True

        # 9. Log provider line present and no CPU retry/fallback.
        require(wait_log(h, b"subject provider=DirectML", minimum=4),
                "provider-log-missing")
        rows = h.segment_times_all("dml")
        require(len(rows) >= 4 and all(r[0] == "DirectML" for r in rows),
                "provider-log-count")
        require(b"retrying on CPU" not in h.log and b"falling back" not in h.log,
                "silent-cpu-fallback")
        checks["provider_log"] = True

        # 10. Event readback verified after close.
    summary = require_ok_events(h, "b")
    checks["events_verified"] = summary["ok"]
    checks["event_count"] = summary["count"]
    checks["run_begins"] = summary["runBegins"]
    checks["session_creates"] = summary["sessionCreates"]
    checks["arms"] = ["B"]
    return checks


def run_quality_arm(build, work, ort, model, scenes, base_photo, stop):
    from quality import read as quality_read

    folder = work / "host-quality"
    folder.mkdir()
    checks = {}
    with driver.Host(build, folder, ort, model, stop, "B", "auto",
                     quality=True, verify=False) as h:
        h.write_slot(0, scenes["scene1"])
        h.open(base_photo)
        mark = h.event_mark()
        h.subject(slot=0)
        events = h.events_since(mark)
        exports = [e for e in events if e["name"] == "quality_export"]
        require(len(exports) == 1 and exports[0].get("success") is True,
                "quality-export-event")
        exp = exports[0]
        require(exp.get("srcW") == 1024 and exp.get("srcH") == 1024
                and exp.get("srcEncoded") == 1, "quality-source-shape")
        require(exp.get("probW") == 1024 and exp.get("probH") == 1024,
                "quality-prob-shape")
        require(exp.get("maskW") == 384 and exp.get("maskH") == 384
                and exp.get("sdfW") == 384 and exp.get("sdfH") == 384,
                "quality-grid-shape")
        require(exp.get("ellipseSubstituted") is False, "quality-ellipse")
        req_id = h.last_request_id()
        qdir = h.quality_dir(req_id)
        prob, mask, sdf = quality_read(qdir, 0, (384, 384))
        require(prob.shape == (1024, 1024) and mask.shape == (384, 384)
                and sdf.shape == (384, 384), "quality-read-shapes")
        require(float(prob.min()) >= 0.0 and float(prob.max()) <= 1.0,
                "quality-prob-range")
        require(int(mask.min()) == 0 and int(mask.max()) == 1, "quality-mask-binary")
        require(float(sdf.min()) < 0.0 < float(sdf.max()), "quality-sdf-signs")
        src = np.fromfile(qdir / "0.f32", dtype="<f4")
        require(src.size == 1024 * 1024 * 3 and bool(np.isfinite(src).all()),
                "quality-source-file")
        require((qdir / "0.txt").read_text(encoding="ascii").strip() == "1024 1024 1",
                "quality-source-sidecar")
        checks["quality_read_compatible"] = True
        checks["quality_ellipse_free"] = True
    summary = require_ok_events(h, "quality")
    checks["events_verified"] = summary["ok"]
    return checks


def run_arm_a(build, work, ort, model, scenes, base_photo, stop):
    folder = work / "host-a"
    folder.mkdir()
    checks = {}
    with driver.Host(build, folder, ort, model, stop, "A", "auto",
                     verify=False) as h:
        require(h.cache_dir is None, "default-cache-not-disabled")
        h.write_slot(0, scenes["scene0"])
        h.write_slot(1, scenes["scene1"])
        h.open(base_photo)
        mark = h.event_mark()
        _, cov0, _ = h.subject(slot=0, return_payload=True)
        require(h.classify_slot_outcome(0, mark) == "real_run", "a-first-run")
        st = h.ai_status()
        require(st["tasks"]["subject-segmentation"]["loaded"] is False,
                "a-not-released")
        releases = h.events_named("session_release")
        require(len(releases) == 1 and releases[0]["reason"] == "default_release",
                "a-release-reason")
        mark = h.event_mark()
        _, cov1, _ = h.subject(slot=1, return_payload=True)
        require(h.classify_slot_outcome(1, mark) == "real_run", "a-second-run")
        require(cov0 != cov1, "a-distinct-output")
        creates = [e for e in h.events_named("session_create") if e.get("success")]
        require(len(creates) == 2 and creates[0]["gen"] < creates[1]["gen"],
                "a-rebuild-count")
        require(len(h.events_named("session_release")) == 2, "a-release-count")
        mark = h.event_mark()
        h.subject(slot=0)
        require(h.classify_slot_outcome(0, mark) == "same_image_mask_cache_hit",
                "a-mask-cache")
        require(len(h.events_named("run_begin")) == 2, "a-run-count")
        checks["default_release_observed"] = True
        checks["distinct_runs"] = 2
        checks["no_cache_hit_default"] = True
    summary = require_ok_events(h, "a")
    checks["events_verified"] = summary["ok"]
    checks["event_count"] = summary["count"]
    return checks


def run_cpu_reference(build, work, ort, model, scenes, base_photo, stop):
    folder = work / "host-cpu"
    folder.mkdir()
    checks = {}
    with driver.Host(build, folder, ort, model, stop, "A", "cpu",
                     verify=False) as h:
        h.write_slot(0, scenes["scene0"])
        h.open(base_photo)
        mark = h.event_mark()
        h.subject(slot=0)
        require(h.classify_slot_outcome(0, mark) == "real_run", "cpu-run")
        evs = h.events_since(mark)
        creates = [e for e in evs if e["name"] == "session_create" and e.get("success")]
        require(len(creates) == 1 and creates[0]["provider"] == "CPU",
                "cpu-provider-event")
        st = h.ai_status()
        require(st["tasks"]["subject-segmentation"]["provider"] == "CPU",
                "cpu-status")
        require(wait_log(h, b"subject provider=CPU", minimum=1),
                "cpu-provider-log")
        times = h.segment_times("cpu")
        require(len(times) == 3 and all(t >= 0 for t in times), "cpu-segment-times")
        require(b"retrying on CPU" not in h.log and b"falling back" not in h.log,
                "cpu-fallback-log")
        checks["cpu_reference"] = True
    summary = require_ok_events(h, "cpu")
    checks["events_verified"] = summary["ok"]
    return checks


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--build", required=True, type=Path,
                        help="host build root containing engine/host/clearroll-host.exe")
    parser.add_argument("--work", required=True, type=Path,
                        help="fresh out-of-repository work directory")
    parser.add_argument("--ort", required=True, type=Path,
                        help="pinned runtime directory containing onnxruntime.dll and DirectML.dll")
    parser.add_argument("--model", type=Path, default=DML_DEFAULT_MODEL)
    args = parser.parse_args()

    build = args.build.resolve()
    work = args.work.resolve()
    ort = args.ort.resolve()
    model = args.model.resolve()
    if work.exists():
        print("selftest failed: work directory already exists", file=sys.stderr)
        return 2
    if work == REPO or REPO in work.parents:
        print("selftest failed: work directory must be outside the repository", file=sys.stderr)
        return 2
    if not work.parent.is_dir():
        print("selftest failed: work parent directory missing", file=sys.stderr)
        return 2
    work.mkdir()
    try:
        driver.verify_pins(ort, model)
        scenes, base_photo = generate_scenes(work)
        stop = work / "STOP"
        report = {"schema": "lifecycle-native-selftest/1", "pinsVerified": True}
        report["armB"] = run_arm_b(build, work, ort, model, scenes, base_photo, stop)
        report["quality"] = run_quality_arm(build, work, ort, model, scenes, base_photo, stop)
        report["armA"] = run_arm_a(build, work, ort, model, scenes, base_photo, stop)
        report["cpu"] = run_cpu_reference(build, work, ort, model, scenes, base_photo, stop)
        report["ok"] = True
        (work / "selftest-report.json").write_text(
            json.dumps(report, allow_nan=False, indent=2) + "\n", encoding="utf-8")
        print("selftest ok")
        return 0
    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"
        # Fixed driver/selftest labels only; never echo logs, pixels or paths.
        if "\\" in message or ":" in message.split(":", 1)[1]:
            message = type(exc).__name__
        print(f"selftest failed: {message}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
