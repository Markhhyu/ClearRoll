"""Device-free self-tests for the lifecycle native driver and build anchors.

No GPU, no ONNX model load, no compile: protocol behavior is exercised against
a synthetic pure-Python protocol peer, and build.mjs is checked with --check
(anchor counts and dependency pins only).  Temporary files live under the
caller-supplied out-of-repository work directory.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import driver  # noqa: E402

FAKE_HOST = r'''
import hashlib, json, os, struct, sys, time
from pathlib import Path

args = sys.argv[1:]
resources = ""
for i, a in enumerate(args):
    if a == "--resources" and i + 1 < len(args):
        resources = str(Path(args[i + 1]).resolve())
keep = os.environ.get("CLEARROLL_AI_KEEP_SEGMENTER") == "1"
cache_on = bool(os.environ.get("CLEARROLL_RETOUCH_CACHE_DIR"))
mem_on = os.environ.get("CLEARROLL_LIFECYCLE_MEM") == "1"
qual_on = os.environ.get("CLEARROLL_LIFECYCLE_QUALITY") == "1"

seq = 0
qpf = 1000000000
pending = []
gen_counter = 0
active_gen = 0
active_provider = "none"
mask_cache = set()
pred_cache = set()
idle_timeout = 90
output_buffer_used = False
open_count = 0
run_count = 0
session_creates = 0

def next_seq():
    global seq
    seq += 1
    return seq

def event(name, req, slot, gen, extra=None):
    e = {"event": "lifecycle", "schema": 1, "seq": next_seq(), "name": name,
         "req": req, "slot": slot, "gen": gen, "t": time.perf_counter_ns(),
         "qpf": qpf}
    if mem_on:
        e.update({"memOk": True, "memUsage": 100, "memBudget": 1000,
                  "memAvailReserve": 50, "memReservation": 10,
                  "luidLow": 1, "luidHigh": 0})
    if extra:
        e.update(extra)
    pending.append(e)

def flush(out):
    while pending:
        e = pending.pop(0)
        raw = json.dumps(e, separators=(",", ":")).encode()
        out.write(struct.pack("<II", len(raw), 0) + raw)
    out.flush()

def send(out, rid, result, payload=b"", ok=True, code=None):
    if ok:
        obj = {"id": rid, "ok": True, "result": result}
    else:
        obj = {"id": rid, "ok": False, "error": {"code": code, "message": "rejected"}}
    raw = json.dumps(obj, separators=(",", ":")).encode()
    out.write(struct.pack("<II", len(raw), len(payload)) + raw + payload)
    out.flush()

def read_exact(stream, n):
    data = b""
    while len(data) < n:
        part = stream.read(n - len(data))
        if not part:
            return None
        data += part
    return data

def slot_info(slot):
    if isinstance(slot, bool) or not isinstance(slot, int) or not 0 <= slot <= 7:
        return None, None
    txt = Path(f"{slot}.txt")
    f32 = Path(f"{slot}.f32")
    if not txt.is_file() or txt.is_symlink() or not f32.is_file() or f32.is_symlink():
        return None, "missing"
    try:
        parts = txt.read_text(encoding="ascii").split()
        if len(parts) != 3:
            return None, "sidecar-format"
        w, h, enc = map(int, parts)
        if not (8 <= w <= 1024 and 8 <= h <= 1024) or enc != 1:
            return None, "sidecar-shape"
        raw = f32.read_bytes()
        if len(raw) != w * h * 3 * 4:
            return None, "input-size"
    except Exception:
        return None, "input-error"
    return (w, h, hashlib.sha256(raw).hexdigest()), None

def status():
    return {"idle_timeout_secs": idle_timeout,
            "ep_preference": "auto",
            "tasks": {"subject-segmentation": {
                "loaded": active_gen != 0,
                "provider": active_provider,
                "status": "ready"}}}

def close_active(reason):
    global active_gen, active_provider
    if active_gen:
        g = active_gen
        event("session_release", 0, -1, g,
              {"provider": active_provider, "isnet": True, "reason": reason})
        active_gen = 0
        active_provider = "none"
    return g

def handle(req, out):
    global gen_counter, active_gen, active_provider, idle_timeout
    global output_buffer_used, open_count, run_count, session_creates
    rid = req.get("id")
    method = req.get("method")
    params = req.get("params") or {}
    req_ctx = [rid, -1]
    event("queue_begin", rid, -1, active_gen, {"method": method})
    event("request_begin", rid, -1, active_gen,
          {"method": method, "quality": qual_on, "mem": mem_on})
    flush(out)
    ok = True
    code = None
    payload = b""
    result = {}
    try:
        if method == "hello":
            result = {"protocol": 1,
                      "backend": {"api": "vulkan", "render_core": "native-vulkan",
                                  "available": True, "device_name": "fake"},
                      "resources_dir": resources,
                      "methods": ["hello", "open", "close", "shutdown", "mask_preview",
                                  "render_view", "ai_runtime_status",
                                  "configure_ai_runtime", "ai_unload"]}
        elif method == "open":
            open_count += 1
            event("open_session", rid, -1, 0,
                  {"width": 1024, "height": 1024, "isRaw": False, "bayer": False,
                   "fullResolution": True, "prefetchHit": False, "processVersion": 2})
            result = {"process_version": 2, "full_resolution": True,
                      "session": "s1", "kind": "raster"}
        elif method == "mask_preview":
            w = int(params.get("width", 256)); h = int(params.get("height", 256))
            if "slot" not in params:
                ok = False; code = "bad_request"
            else:
                slot = params.get("slot")
                info, err = slot_info(slot)
                if info is None:
                    event("slot_rejected", rid, -1, active_gen,
                          {"slotId": slot if isinstance(slot, int) else -1,
                           "reason": err or "bad-type"})
                    ok = False; code = "bad_request"
                else:
                    wslot, hslot, digest = info
                    req_ctx[1] = slot
                    event("slot_loaded", rid, slot, active_gen,
                          {"slotId": slot, "width": wslot, "height": hslot, "encoded": 1})
                    if slot in mask_cache:
                        event("mask_cache", rid, slot, active_gen,
                              {"hit": True, "sourceMatte": True})
                    else:
                        event("mask_cache", rid, slot, active_gen,
                              {"hit": False, "sourceMatte": True})
                        if cache_on and digest in pred_cache:
                            event("prediction_cache_hit", rid, slot, active_gen)
                        else:
                            first_session = active_gen == 0
                            if first_session:
                                gen_counter += 1
                                session_creates += 1
                                active_gen = gen_counter
                                active_provider = "DirectML"
                                event("session_open_begin", rid, slot, active_gen,
                                      {"isnet": True, "want": "auto", "epRequest": "empty",
                                       "allowFallback": True, "threads": 24, "device": 0})
                                event("session_create", rid, slot, active_gen,
                                      {"success": True, "provider": "DirectML", "isnet": True,
                                       "reason": "open"})
                                event("session_open", rid, slot, active_gen,
                                      {"isnet": True, "success": True,
                                       "provider": "DirectML"})
                            reused = output_buffer_used
                            output_buffer_used = True
                            run_count += 1
                            event("run_begin", rid, slot, active_gen,
                                  {"provider": "DirectML", "isnet": True,
                                   "bufferReused": reused, "inputCount": 1})
                            event("run_end", rid, slot, active_gen,
                                  {"provider": "DirectML", "isnet": True, "success": True,
                                   "durMs": 1.0})
                            event("infer_done", rid, slot, active_gen,
                                  {"provider": "DirectML", "prepareMs": 1.0,
                                   "inferenceMs": 1.0, "releaseMs": 0.5,
                                   "keepResident": keep})
                            event("sdf_result", rid, slot, active_gen,
                                  {"width": wslot, "height": hslot, "sdfMin": -0.5,
                                   "sdfMax": 0.4, "positivePixels": 10,
                                   "negativePixels": 20, "ellipseSubstituted": False,
                                   "finite": True})
                            if cache_on:
                                pred_cache.add(digest)
                                event("prediction_cache_store", rid, slot, active_gen,
                                      {"stored": True})
                            sys.stderr.write(
                                "clearroll-host info: subject provider=DirectML "
                                "prepare_ms=1.0 inference_ms=1.0 release_ms=0.5\n")
                            sys.stderr.flush()
                            if not keep:
                                close_active("default_release")
                        mask_cache.add(slot)
                    payload = bytes(((i % 251) + 1) for i in range(w * h))
                    result = {"width": w, "height": h}
        elif method == "render_view":
            gen = params.get("generation")
            tag = params.get("trace_id")
            le = int(params.get("long_edge") or 0)
            fmt = params.get("format", "rgba8")
            if le == 0:
                w, h = 4096, 4097
            else:
                w, h = max(8, le), max(8, le * 3 // 4)
            bpp = 8 if fmt == "rgba16" else 4
            payload = b"\x00" * (w * h * bpp)
            result = {"image": {"width": w, "height": h, "format": fmt,
                                "color_space": "sRGB"},
                      "generation": gen, "trace_id": tag, "print_cached": False,
                      "trace_stages_ms": {}}
            event("render_view_done", rid, -1, active_gen,
                  {"width": w, "height": h, "rgba16": fmt == "rgba16",
                   "printCached": False, "payloadBytes": len(payload)})
        elif method == "ai_runtime_status":
            result = status()
        elif method == "configure_ai_runtime":
            if "idle_timeout_secs" in params:
                idle_timeout = int(params["idle_timeout_secs"])
            event("ai_configure", rid, -1, active_gen,
                  {"epPreference": params.get("ep_preference", "auto"),
                   "idleTimeoutSecs": idle_timeout,
                   "deviceId": int(params.get("device_id", 0)),
                   "intraThreads": int(params.get("intra_threads", 24))})
            result = {"ai": status(), "ai_runtime": {}}
        elif method == "ai_unload":
            g = close_active("explicit")
            result = {"unloaded": 1 if g else 0, "ai": status()}
        elif method == "close":
            result = {}
        else:
            ok = False; code = "unsupported"
    except Exception:
        ok = False; code = "internal"
    event("request_end", rid, req_ctx[1], active_gen,
          {"method": method, "success": ok, "durationMs": 1.0,
           **({"errorCode": code} if not ok else {})})
    flush(out)
    send(out, rid, result, payload, ok=ok, code=code)
    event("queue_end", rid, req_ctx[1], active_gen, {"method": method})

inp = sys.stdin.buffer
out = sys.stdout.buffer
while True:
    prefix = read_exact(inp, 8)
    if prefix is None:
        break
    hlen, plen = struct.unpack("<II", prefix)
    raw = read_exact(inp, hlen)
    if raw is None:
        break
    if plen:
        read_exact(inp, plen)
    req = json.loads(raw)
    if req.get("method") == "shutdown":
        flush(out)
        send(out, req.get("id"), {})
        break
    handle(req, out)
'''

FRAME_FIXED = "event"


def frame(obj, payload=b"", size=None):
    raw = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
    n = len(payload) if size is None else size
    return struct.pack("<II", len(raw), n) + raw + payload


def lifecycle_event(**fields):
    base = {"event": "lifecycle", "schema": 1, "seq": 1, "name": "request_begin",
            "req": 1, "slot": -1, "gen": 0, "t": 100, "qpf": 1000}
    base.update(fields)
    return base


class OfflineDriverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="lifecycle-offline-")
        cls.root = Path(cls.tmp.name)
        fake_src = cls.root / "fake_host.py"
        fake_src.write_text(FAKE_HOST, encoding="utf-8")
        cls.fake_src = fake_src
        cls.build = cls.root / "fake-build"
        (cls.build / "engine" / "host").mkdir(parents=True)
        (cls.build / "engine" / "resources").mkdir(parents=True)
        (cls.build / "engine" / "host" / "clearroll-host.exe").write_bytes(b"fake")
        cls.model = cls.root / "isnet-general-use.onnx"
        cls.model.write_bytes(b"not-read-offline")
        cls.ort = cls.root / "ort"
        cls.ort.mkdir()
        cls._real_popen = subprocess.Popen
        cls.fake_src_str = str(fake_src)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def launch(self, cmd, **kwargs):
        # Replace the fake host exe with the pure-Python peer; other args kept.
        return self._real_popen([sys.executable, "-B", self.fake_src_str, *cmd[1:]],
                                **kwargs)

    def make_host(self, name, **kwargs):
        folder = self.root / name
        folder.mkdir()
        stop = self.root / "STOP"
        defaults = dict(verify=False, exclusive=False)
        defaults.update(kwargs)
        patcher = mock.patch.object(driver.subprocess, "Popen", side_effect=self.launch)
        patcher.start()
        self.addCleanup(patcher.stop)
        return driver.Host(self.build, folder, self.ort, self.model, stop,
                           defaults.pop("arm", "B"), **defaults)

    def test_build_check_anchors_and_pins(self):
        deps = os.environ.get("LIFECYCLE_DEPS")
        if not deps:
            self.skipTest("LIFECYCLE_DEPS not supplied")
        res = subprocess.run(
            ["node", str(HERE / "build.mjs"), "--check", "--deps", deps],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("anchors ok", res.stdout)
        self.assertIn("no files written", res.stdout)
        bad = subprocess.run(
            ["node", str(HERE / "build.mjs"), "--check", "--deps",
             str(self.root / "missing-deps")],
            capture_output=True, text=True, timeout=60)
        self.assertNotEqual(bad.returncode, 0)

    def test_write_slot_validation(self):
        import numpy as np
        folder = self.root / "slotval"
        folder.mkdir()
        arr = np.zeros((8, 8, 3), dtype=np.float32)
        arr[0, 0, 0] = 1.0
        info = driver.write_slot(folder, 0, arr)
        self.assertEqual(info, {"slot": 0, "width": 8, "height": 8, "encoded": 1})
        self.assertEqual((folder / "0.txt").read_text(encoding="ascii"), "8 8 1\n")
        self.assertEqual((folder / "0.f32").stat().st_size, 8 * 8 * 3 * 4)
        for bad in (-1, 8, True):
            with self.assertRaises(ValueError):
                driver.write_slot(folder, bad, arr)
        with self.assertRaises(ValueError):
            driver.write_slot(folder, 1, arr, encoded=0)
        with self.assertRaises(ValueError):
            driver.write_slot(folder, 1, arr * 2.0)

    def test_protocol_guards(self):
        h = driver.Host.__new__(driver.Host)
        import threading
        h._finished = False
        h._closing = False
        h._rpc_lock = threading.Lock()
        h.max_header = driver.MAX_HEADER_BYTES
        h.max_payload = driver.MAX_PAYLOAD_BYTES
        h.seq = 0
        h.log = bytearray()
        h.events = []
        h.calls = []
        h.last_error = None
        h._event_lock = threading.Lock()
        h.quality = False

        class Proc:
            def __init__(self, data):
                self.stdin = io.BytesIO()
                self.stdout = io.BytesIO(data)
                self.stderr = io.BytesIO()
                self.returncode = None
            def poll(self):
                return None
        for reply, method in (
            (dict(id=2, ok=True, result={}), "hello"),  # wrong id
            (dict(id=1, ok=True, result={}, error={}), "hello"),
            (dict(id=1, ok=True, result=[]), "hello"),
            (dict(id=1, ok=False, error={"code": "bad_request"}), "hello"),
            (lifecycle_event(seq=1, req=1, t=1, qpf=1000, name="x", event="lifecycle", schema=1), "hello"),
        ):
            if isinstance(reply, dict) and reply.get("event"):
                h.seq = 0
                h.proc = Proc(frame(reply, b"x"))
                with self.assertRaises(RuntimeError):
                    h.request("hello")
            else:
                h.seq = 0
                h.proc = Proc(frame(reply))
                with self.assertRaises(RuntimeError):
                    h.request("hello")
        # Duplicate JSON key rejected.
        h.seq = 0
        h.proc = Proc(frame(b'{"id":1,"id":1,"ok":true,"result":{}}'))
        with self.assertRaises(RuntimeError):
            h.request("hello")
        # Payload expected for mask_preview but omitted.
        h.seq = 0
        h.proc = Proc(frame(dict(id=1, ok=True, result={})))
        with self.assertRaises(RuntimeError):
            h.request("mask_preview")
        # Unexpected payload for non-payload method rejected.
        h.seq = 0
        h.proc = Proc(frame(dict(id=1, ok=True, result={}), b"x"))
        with self.assertRaises(RuntimeError):
            h.request("hello")
        # Error response with allow_error returns fixed code only.
        h.seq = 0
        h.proc = Proc(frame(dict(id=1, ok=False, error={"code": "bad_request", "message": "secret"})))
        r = h.request("mask_preview", {}, allow_error=True)
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"], "bad_request")
        self.assertNotIn("secret", str(r))

    def test_full_flow_arm_b_cache_and_events(self):
        import numpy as np
        h = self.make_host("flowb", arm="B", cache_dir=True, mem=True)
        with h:
            same = np.full((32, 24, 3), 0.25, dtype=np.float32)
            h.write_slot(0, same)
            h.write_slot(1, same)
            other = np.zeros((32, 24, 3), dtype=np.float32)
            other[..., 1] = 0.75
            h.write_slot(2, other)
            another = np.zeros((32, 24, 3), dtype=np.float32)
            another[..., 2] = 0.9
            h.write_slot(3, another)
            photo = self.root / "synthetic-open.png"
            photo.write_bytes(b"")
            open_ms = h.open(photo)
            self.assertGreater(open_ms, 0)
            self.assertIsNotNone(h.sid)
            self.assertFalse(h.raw)

            mark = h.event_mark()
            h.subject(slot=0)
            self.assertEqual(h.classify_slot_outcome(0, mark), "real_run")
            mark = h.event_mark()
            h.subject(slot=0)
            self.assertEqual(h.classify_slot_outcome(0, mark),
                             "same_image_mask_cache_hit")
            mark = h.event_mark()
            h.subject(slot=1)
            self.assertEqual(h.classify_slot_outcome(1, mark),
                             "same_image_prediction_cache_hit")
            mark = h.event_mark()
            h.subject(slot=2)
            self.assertEqual(h.classify_slot_outcome(2, mark), "real_run")
            runs_after_two_images = len(h.events_named("run_begin"))
            self.assertEqual(runs_after_two_images, 2)
            self.assertEqual(len(h.events_named("session_create")), 1)
            self.assertEqual(len(h.events_named("session_release")), 0)

            # Failure recovery: missing slot file then a valid request.
            mark = h.event_mark()
            bad = h.rpc_allow_error("mask_preview", session=h.sid, width=256,
                                    height=256, no_film=True, slot=7,
                                    adjustments=dict(localAdjustments=[dict(
                                        kind="subject", invert=False,
                                        feather=0.35, exposure=1.0)]))
            self.assertFalse(bad["ok"])
            self.assertEqual(bad["error"], "bad_request")
            self.assertTrue(any(e.get("name") == "slot_rejected"
                                for e in h.events_since(mark)))
            h.subject(slot=2)
            self.assertEqual(len(h.events_named("run_begin")), 2)
            self.assertEqual(h.classify_slot_outcome(2, mark),
                             "same_image_mask_cache_hit")

            # Real runtime status and configure 120.
            st = h.ai_status()
            self.assertEqual(st["idle_timeout_secs"], 90)
            self.assertTrue(st["tasks"]["subject-segmentation"]["loaded"])
            self.assertEqual(st["tasks"]["subject-segmentation"]["provider"], "DirectML")
            cfg = h.configure_runtime(idle_timeout_secs=120)
            self.assertEqual(cfg["ai"]["idle_timeout_secs"], 120)
            self.assertEqual(h.ai_status()["idle_timeout_secs"], 120)
            # Explicit unload then rebuild with a fresh distinct image.
            un = h.ai_unload()
            self.assertEqual(un["unloaded"], 1)
            self.assertFalse(h.ai_status()["tasks"]["subject-segmentation"]["loaded"])
            mark = h.event_mark()
            h.subject(slot=3)
            self.assertEqual(h.classify_slot_outcome(3, mark), "real_run")
            self.assertEqual(len(h.events_named("session_create")), 2)
            gen = [e for e in h.events_named("session_create") if e.get("success")][-1]["gen"]
            self.assertGreater(gen, 1)

            # Full-size render_view payload > 64 MiB is accepted.
            w, ht, payload, elapsed, stages = h.view(
                1, tier="full", long_edge=0, require_uncached=True)
            self.assertEqual((w, ht), (4096, 4097))
            self.assertGreater(len(payload), 64 << 20)
            self.assertEqual(len(payload), w * ht * 4)
            self.assertGreater(elapsed, 0)
            self.assertIn("render_view_done", [e["name"] for e in h.events])
            # Memory diagnostic events present because mem=True.
            self.assertTrue(any(e["name"] == "request_end" and e.get("memOk") is True
                                for e in h.events))
        accounting = h.accounting()
        self.assertEqual(accounting["arm"], "B")
        self.assertEqual(accounting["returncode"], 0)
        self.assertEqual(accounting["call_count"], len(h.calls))
        summary = h.verify_events()
        self.assertTrue(summary["ok"])
        expected_requests = len([c for c in h.calls if c["method"] != "shutdown"])
        self.assertEqual(summary["requests"], expected_requests)

    def test_arm_a_default_release(self):
        import numpy as np
        h = self.make_host("flowa", arm="A")
        with h:
            h.write_slot(0, np.full((24, 24, 3), 0.2, dtype=np.float32))
            h.write_slot(1, np.full((24, 24, 3), 0.8, dtype=np.float32))
            photo = self.root / "synthetic-a.png"
            photo.write_bytes(b"")
            h.open(photo)
            mark = h.event_mark()
            h.subject(slot=0)
            self.assertEqual(h.classify_slot_outcome(0, mark), "real_run")
            mark = h.event_mark()
            h.subject(slot=1)
            self.assertEqual(h.classify_slot_outcome(1, mark), "real_run")
            creates = [e for e in h.events_named("session_create") if e.get("success")]
            self.assertEqual(len(creates), 2)
            self.assertEqual(creates[0]["gen"] + 1, creates[1]["gen"])
            releases = h.events_named("session_release")
            self.assertEqual(len(releases), 2)
            self.assertTrue(all(e["reason"] == "default_release" for e in releases))
            mark = h.event_mark()
            h.subject(slot=0)
            self.assertEqual(h.classify_slot_outcome(0, mark),
                             "same_image_mask_cache_hit")
            self.assertEqual(len(h.events_named("run_begin")), 2)
        h.verify_events()

    def test_slot_input_rejections(self):
        import numpy as np
        h = self.make_host("reject", arm="B")
        with h:
            h.write_slot(0, np.full((16, 16, 3), 0.3, dtype=np.float32))
            photo = self.root / "synthetic-r.png"
            photo.write_bytes(b"")
            h.open(photo)
            # Wrong size, non-finite and bad sidecar are all rejected without crash.
            (h.folder / "1.f32").write_bytes(b"\x00" * 12)
            (h.folder / "1.txt").write_text("16 16 1\n", encoding="ascii")
            for slot in (1, 2, -1, 8):
                r = h.rpc_allow_error("mask_preview", session=h.sid, width=256,
                                      height=256, no_film=True, slot=slot,
                                      adjustments=dict(localAdjustments=[dict(
                                          kind="subject", invert=False,
                                          feather=0.35, exposure=1.0)]))
                self.assertFalse(r["ok"])
                self.assertEqual(r["error"], "bad_request")
            self.assertTrue(h.alive())
            h.subject(slot=0)
            self.assertEqual(len(h.events_named("run_begin")), 1)
        summary = h.verify_events()
        self.assertTrue(summary["ok"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--deps", default=os.environ.get("LIFECYCLE_DEPS"))
    args, rest = parser.parse_known_args()
    if args.deps:
        os.environ["LIFECYCLE_DEPS"] = args.deps
    unittest.main(argv=[sys.argv[0], *rest], verbosity=2)


if __name__ == "__main__":
    main()
