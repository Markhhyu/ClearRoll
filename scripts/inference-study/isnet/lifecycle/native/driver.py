"""Reusable Windows driver for the CR-65F-DML-AB-80D7 isolated diagnostic host.

The public surface mirrors the #359 `dml/host.py` Host where practical:
`Host(build, folder, ort, model, stop, arm, ep="auto", ...)` is a context
manager with `.open()`, `.view()`, `.subject()`, `.rpc()`, `.proc`, `.log`,
`.peak`, `.raw`, `.gpu` and `.segment_times()`.  On top of that it provides
slot requests, event readback/verification, explicit same-image-cache versus
distinct-image-Run classification, real runtime state helpers and settlement.

Only synthetic inputs and explicit out-of-repository paths are accepted.  The
driver never prints process logs, model contents, image pixels or absolute
paths.  It reuses #359 `telemetry.py`, `host.py`, `trial.py` and `quality.py`
read-only from the sibling `dml/` directory.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
DML_DIR = REPO / "scripts" / "inference-study" / "isnet" / "dml"
if str(DML_DIR) not in sys.path:
    sys.path.insert(0, str(DML_DIR))

import telemetry  # noqa: E402  (#359 telemetry: env, exclusive, launch, readings)
import host as _base_host  # noqa: E402  (#359 Host: RECIPE)
import replay as _replay  # noqa: E402  (#359 unique duplicate-key guard)

MODEL = REPO / "engine/resources_product/segmentation/isnet-general-use.onnx"
MiB = 1 << 20
MAX_HEADER_BYTES = 64 << 20
MAX_PAYLOAD_BYTES = 512 << 20
REQUIRED_PAYLOAD_METHODS = frozenset({"render_view", "mask_preview"})
OPTIONAL_PAYLOAD_METHODS = frozenset({
    "render", "render_linear_print", "prepare_linear_view", "render_proof",
    "render_source", "thumbnail", "preview_stock_lut",
})
PAYLOAD_METHODS = REQUIRED_PAYLOAD_METHODS | OPTIONAL_PAYLOAD_METHODS
ARM_A = "A"
ARM_B = "B"
ALLOWED_EPS = ("auto", "cpu", "dml")

_PIN_CACHE: dict[tuple[str, str], bool] = {}
_PIN_LOCK = threading.Lock()


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def verify_pins(ort, model):
    """Verify the three frozen SHA-256 pins via #359 trial.pins (cached)."""
    import trial  # #359 pins: onnxruntime.dll, DirectML.dll, repository model

    ort_path = Path(ort).resolve()
    model_path = Path(model).resolve()
    if model_path != Path(trial.MODEL).resolve():
        raise RuntimeError("model must be the pinned repository ISNet ONNX file")
    key = (str(ort_path), str(model_path))
    with _PIN_LOCK:
        if key in _PIN_CACHE:
            return True
        try:
            trial.pins(ort_path)
        except Exception as exc:  # never echo untrusted text or paths
            raise RuntimeError(f"pin verification failed ({type(exc).__name__})") from None
        _PIN_CACHE[key] = True
        return True


def write_slot(folder, slot, rgb, encoded=1):
    """Write a Study.prepare-format sRGB slot input into a process folder.

    `rgb` is an H x W x 3 float32 array in sRGB-encoded [0,1], or an equivalent
    array-like accepted by numpy.  Only fixed names `<slot>.f32` and
    `<slot>.txt` are written under `folder`; no path crosses the RPC boundary.
    """
    import numpy as np

    if isinstance(slot, bool) or not isinstance(slot, int) or not 0 <= slot <= 7:
        raise ValueError("slot must be an integer 0..7")
    if encoded != 1:
        raise ValueError("slot inputs are sRGB encoded (encoded=1)")
    arr = np.ascontiguousarray(rgb, dtype="<f4")
    if arr.ndim != 3 or arr.shape[2] != 3:
        raise ValueError("slot image must be H x W x 3 RGB")
    h, w, _ = arr.shape
    if not (8 <= w <= 1024 and 8 <= h <= 1024):
        raise ValueError("slot image dimensions must be within 8..1024")
    if not np.isfinite(arr).all():
        raise ValueError("slot image contains non-finite values")
    if float(arr.min()) < 0.0 or float(arr.max()) > 1.0:
        raise ValueError("slot image values must lie in [0,1]")
    root = Path(folder)
    f32 = root / f"{slot}.f32"
    txt = root / f"{slot}.txt"
    for target in (f32, txt):
        if target.is_symlink():
            raise ValueError("slot fixture must not be a symlink")
    with f32.open("wb") as stream:
        arr.tofile(stream)
    txt.write_text(f"{w} {h} 1\n", encoding="ascii")
    return {"slot": slot, "width": w, "height": h, "encoded": 1}


def _privacy_scan_value(value):
    if isinstance(value, str):
        if re.search(r"[A-Za-z]:[\\/]", value):
            raise RuntimeError("event leaked drive path")
        if re.search(r"\\\\[^\s]", value):
            raise RuntimeError("event leaked UNC path")
        if re.search(r"\b[0-9a-f]{64}\b", value, re.I):
            raise RuntimeError("event leaked 64-hex digest")
        if re.search(r"file://", value, re.I):
            raise RuntimeError("event leaked file URI")
        if re.search(r"AGENTS\.local\.md", value, re.I):
            raise RuntimeError("event leaked local config name")
        if re.search(r"\.(?:ARW|CR2|CR3|NEF|RAF|DNG|ORF|RW2)\b", value, re.I):
            raise RuntimeError("event leaked RAW extension")
    elif isinstance(value, list):
        for item in value:
            _privacy_scan_value(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            _privacy_scan_value(key)
            _privacy_scan_value(item)


class Host:
    """One isolated diagnostic host process with one open per process."""

    def __init__(self, build, folder, ort, model, stop, arm=ARM_A, ep="auto", *,
                 cache_dir=None, mem=False, quality=False, exclusive=True,
                 verify=True, diagnostics=True, timeout_s=240,
                 max_payload=MAX_PAYLOAD_BYTES):
        # Legacy #359 positional compatibility: Host(..., stop, "cpu")
        if arm in ALLOWED_EPS and ep == "auto":
            ep = arm
            arm = ARM_A
        if arm not in (ARM_A, ARM_B):
            raise ValueError("arm must be 'A' or 'B'")
        if ep not in ALLOWED_EPS:
            raise ValueError("ep must be 'auto', 'cpu' or 'dml'")
        self.build = Path(build).resolve()
        self.folder = Path(folder).resolve()
        self.ort = Path(ort).resolve()
        self.model = Path(model).resolve()
        self.stop = Path(stop)
        self.arm = arm
        self.ep = ep
        self.resources = self.build / "engine/resources"
        self.exe = self.build / "engine/host/clearroll-host.exe"
        self.cache_dir = None
        self.mem = bool(mem)
        self.quality = bool(quality)
        self.diagnostics = bool(diagnostics)
        self.timeout_s = float(timeout_s)
        self.max_payload = int(max_payload)
        self.max_header = MAX_HEADER_BYTES
        self.exclusive = bool(exclusive)

        require(self.exe.is_file(), "host executable missing")
        require(self.resources.is_dir(), "host resources missing")
        require(self.folder.is_dir() and not self.folder.is_symlink(),
                "folder must be an existing non-symlink directory")

        if verify:
            verify_pins(self.ort, self.model)
        if self.exclusive:
            telemetry.exclusive()

        env = telemetry.env(self.folder)
        env.update({
            "CLEARROLL_ORT_DIR": str(self.ort),
            "CLEARROLL_SEGMENTATION_MODEL": str(self.model),
            "OMP_NUM_THREADS": "4",
        })
        if ep != "auto":
            env["CLEARROLL_ORT_EP"] = ep
        if arm == ARM_B:
            env["CLEARROLL_AI_KEEP_SEGMENTER"] = "1"
        if cache_dir:
            if cache_dir is True:
                cpath = self.folder / "prediction-cache"
            else:
                cpath = Path(cache_dir).resolve()
            require(cpath != self.folder and self.folder in cpath.parents,
                    "cache_dir must be a fresh directory inside the process folder")
            if cpath.exists():
                require(cpath.is_dir() and not cpath.is_symlink(),
                        "cache_dir must be a non-symlink directory")
            else:
                cpath.mkdir()
            self.cache_dir = cpath
            env["CLEARROLL_RETOUCH_CACHE_DIR"] = str(cpath)
        if self.mem:
            env["CLEARROLL_LIFECYCLE_MEM"] = "1"
        if self.quality:
            env["CLEARROLL_LIFECYCLE_QUALITY"] = "1"
        if not self.diagnostics:
            env["CLEARROLL_LIFECYCLE_DIAG"] = "0"
        self.env = env

        self.seq = 0
        self.sid = None
        self.raw = None
        self.gpu = None
        self.open_elapsed_ms = None
        self.open_count = 0
        self.log = bytearray()
        self.events = []
        self.calls = []
        self.peak = 0
        self.guard_error = None
        self.last_error = None
        self._samples_busy = []
        self._rpc_lock = threading.Lock()
        self._event_lock = threading.Lock()
        self._finished = False
        self._closing = False
        self._teardown_error = None
        self.accounting_result = None
        self.start = time.perf_counter()
        self.start_ns = time.perf_counter_ns()
        self.proc = subprocess.Popen(
            [str(self.exe), "--resources", str(self.resources)],
            cwd=str(self.folder), env=env, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW)
        self.pid = self.proc.pid
        self.watch = threading.Thread(target=self._watch, daemon=True)
        self.watch.start()
        self.reader = threading.Thread(target=self._drain, daemon=True)
        self.reader.start()

    # ------------------------------------------------------------------
    # Watchers (same resource/protocol/timeout guards as #359 host.py)
    # ------------------------------------------------------------------
    def _watch(self):
        try:
            previous = None
            busy = []
            while self.proc.poll() is None:
                sample = telemetry.launch.sample(self.proc)
                self.peak = max(self.peak, sample[4])
                if previous is None:
                    previous = sample
                if sample[0] - previous[0] >= .49:
                    dt = sample[1] - previous[1]
                    if dt > 0:
                        idle = sample[2] - previous[2]
                        own = sample[3] - previous[3]
                        busy.append(max(0, 100 * (dt - idle - own) / dt))
                    previous = sample
                reason = None
                if sample[0] - self.start > self.timeout_s:
                    reason = "host-timeout"
                elif self.stop.exists():
                    reason = "stop-file"
                elif len(busy) >= 10 and sum(busy[-10:]) >= 400:
                    reason = "external-load"
                elif sample[-1] != 1:
                    reason = "power-state"
                elif sample[4] > 6144 * MiB:
                    reason = "working-set-budget"
                if reason is not None:
                    self.guard_error = self.guard_error or reason
                    self.proc.kill()
                    return
                try:
                    self.proc.wait(timeout=.25)
                except subprocess.TimeoutExpired:
                    pass
        except Exception as exc:
            self.guard_error = self.guard_error or f"watchdog-{type(exc).__name__}"
            try:
                self.proc.kill()
            except Exception:
                pass

    def _drain(self):
        try:
            while chunk := self.proc.stderr.read1(8192):
                if len(self.log) + len(chunk) > 4 << 20:
                    self.guard_error = self.guard_error or "log-limit"
                    self.proc.kill()
                    return
                self.log.extend(chunk)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Framed RPC with event capture and relaxed full-size payload bound
    # ------------------------------------------------------------------
    def _read_exact(self, size):
        chunks = []
        remaining = int(size)
        while remaining > 0:
            part = self.proc.stdout.read(remaining)
            if not part:
                raise RuntimeError("truncated-host-stream")
            chunks.append(part)
            remaining -= len(part)
        return b"".join(chunks)

    def _record_event(self, event):
        with self._event_lock:
            self.events.append(event)

    def request(self, method, params=None, *, allow_error=False):
        """Send one request, capturing event frames; never logs payloads."""
        if self._finished:
            raise RuntimeError("host-closed")
        body = {} if params is None else params
        if not isinstance(body, dict):
            raise ValueError("params must be a dict")
        with self._rpc_lock:
            if self.proc.poll() is not None:
                raise RuntimeError("host-exited")
            self.seq += 1
            rid = self.seq
            header = json.dumps(dict(id=rid, method=method, params=body),
                                allow_nan=False, separators=(",", ":")).encode()
            frame = struct.pack("<II", len(header), 0) + header
            t_start_ns = time.perf_counter_ns()
            start = time.perf_counter()
            try:
                self.proc.stdin.write(frame)
                self.proc.stdin.flush()
                for _ in range(16384):
                    prefix = self._read_exact(8)
                    hlen, plen = struct.unpack("<II", prefix)
                    require(0 < hlen <= self.max_header, "frame-header-limit")
                    require(plen <= self.max_payload, "frame-payload-limit")
                    raw = self._read_exact(hlen)
                    try:
                        reply = json.loads(raw, object_pairs_hook=_replay.unique)
                    except Exception:
                        raise RuntimeError("frame-json-invalid") from None
                    require(isinstance(reply, dict), "frame-json-object")
                    if "event" in reply:
                        require(not ({"id", "ok", "result", "error"} & reply.keys())
                                and plen == 0 and isinstance(reply.get("event"), str),
                                "event-frame-invalid")
                        _privacy_scan_value(reply)
                        self._record_event(reply)
                        continue
                    require(type(reply.get("id")) is int and reply["id"] == rid,
                            "response-id-mismatch")
                    ok = reply.get("ok")
                    require(type(ok) is bool, "response-ok-missing")
                    if ok:
                        require("error" not in reply
                                and isinstance(reply.get("result"), dict),
                                "response-result-invalid")
                        if method in REQUIRED_PAYLOAD_METHODS:
                            require(plen > 0, "response-payload-missing")
                        elif method not in OPTIONAL_PAYLOAD_METHODS:
                            require(plen == 0, "response-payload-unexpected")
                        payload = self._read_exact(plen) if plen else b""
                        elapsed_ms = (time.perf_counter() - start) * 1000.0
                        t_end_ns = time.perf_counter_ns()
                        record = dict(id=rid, method=method, ok=True, error=None,
                                      elapsed_ms=elapsed_ms, payload_bytes=plen,
                                      t_start_ns=t_start_ns, t_end_ns=t_end_ns)
                        self.calls.append(record)
                        return dict(ok=True, result=reply["result"], payload=payload,
                                    elapsed_ms=elapsed_ms, request_id=rid,
                                    error=None, t_start_ns=t_start_ns,
                                    t_end_ns=t_end_ns)
                    require("result" not in reply and isinstance(reply.get("error"), dict)
                            and plen == 0, "response-error-invalid")
                    err = reply["error"]
                    require(isinstance(err.get("code"), str) and err["code"],
                            "response-error-code")
                    elapsed_ms = (time.perf_counter() - start) * 1000.0
                    t_end_ns = time.perf_counter_ns()
                    code = err["code"]
                    self.last_error = {"code": code, "request_id": rid,
                                       "method": method}
                    self.calls.append(dict(id=rid, method=method, ok=False,
                                           error=code, elapsed_ms=elapsed_ms,
                                           payload_bytes=0, t_start_ns=t_start_ns,
                                           t_end_ns=t_end_ns))
                    if allow_error:
                        return dict(ok=False, result=None, payload=b"",
                                    elapsed_ms=elapsed_ms, request_id=rid,
                                    error=code,
                                    t_start_ns=t_start_ns, t_end_ns=t_end_ns)
                    raise HostRpcError(method, code)
                raise RuntimeError("event-frame-limit")
            except HostRpcError:
                raise
            except (BrokenPipeError, OSError):
                raise RuntimeError("host-io-error") from None

    def rpc(self, method, **params):
        """#359-compatible call returning (result, payload, elapsed_ms)."""
        response = self.request(method, params)
        return response["result"], response["payload"], response["elapsed_ms"]

    def rpc_allow_error(self, method, **params):
        return self.request(method, params, allow_error=True)

    # ------------------------------------------------------------------
    # Lifecycle requests
    # ------------------------------------------------------------------
    def open(self, photo):
        require(self.sid is None, "second-open")
        hello, _, _ = self.rpc("hello")
        b = hello.get("backend", {})
        require(hello.get("protocol") == 1
                and b.get("api") == "vulkan" and b.get("render_core") == "native-vulkan"
                and b.get("available") is True, "backend")
        require(Path(hello["resources_dir"]).resolve() == self.resources.resolve(),
                "resources-mismatch")
        require("mask_preview" in hello.get("methods", []), "methods")
        self.gpu = b.get("device_name")
        data, _, elapsed = self.rpc("open", path=str(photo),
                                    params=dict(_base_host.RECIPE), process_version=2)
        require(data.get("process_version") == 2 and data.get("full_resolution") is True,
                "decode")
        self.sid = data["session"]
        self.raw = data.get("kind") == "raw"
        self.open_elapsed_ms = elapsed
        self.open_count += 1
        return elapsed

    def view(self, generation, source=False, *, require_uncached=True, **overrides):
        """#359-compatible render_view returning (w, h, payload, elapsed, stages).

        Full-size frames are supported by passing `tier="full", long_edge=0`;
        the payload bound is relaxed to 512 MiB and validation happens after
        the response header, before reading the payload bytes.
        """
        params = dict(
            session=self.sid,
            tier="preview" if source else "full",
            long_edge=1024 if source else 1536,
            format="rgba8",
            display="srgb",
            no_film=bool(source),
            generation=generation,
        )
        tag = f"lc-{generation}"
        overrides = dict(overrides)
        if "trace_id" in overrides:
            tag = overrides.pop("trace_id")
        params.update(overrides)
        params["session"] = self.sid
        params["generation"] = generation
        params["trace_id"] = tag
        frame, payload, elapsed = self.rpc("render_view", **params)
        image = frame.get("image", {})
        w, h = image.get("width"), image.get("height")
        require(type(w) is int and type(h) is int and w > 0 and h > 0, "view-dimensions")
        fmt = params.get("format", "rgba8")
        bpp = 8 if fmt == "rgba16" else 4
        require(frame.get("generation") == generation and frame.get("trace_id") == tag,
                "view-identity")
        if require_uncached:
            require(frame.get("print_cached") is False, "view-cached")
        require(image.get("format") == fmt and len(payload) == w * h * bpp,
                "view-payload")
        require(min(w, h) >= 8, "view-size")
        long_edge = params.get("long_edge") or 0
        if long_edge:
            require(max(w, h) <= int(long_edge), "view-long-edge")
        return w, h, payload, elapsed, frame.get("trace_stages_ms", {})

    def subject(self, slot=None, *, width=256, height=256, return_payload=False):
        """#359-compatible mask_preview subject request (optionally with slot)."""
        require(self.sid is not None, "session-not-open")
        params = dict(
            session=self.sid, width=int(width), height=int(height), no_film=True,
            adjustments=dict(localAdjustments=[dict(
                kind="subject", invert=False, feather=0.35, exposure=1.0)]),
        )
        if slot is not None:
            params["slot"] = slot
        result, payload, elapsed = self.rpc("mask_preview", **params)
        require(len(payload) == int(width) * int(height)
                and min(payload) < max(payload), "coverage")
        if return_payload:
            return elapsed, payload, result
        return elapsed

    def slot_subject(self, slot, **kwargs):
        return self.subject(slot=slot, **kwargs)

    # ------------------------------------------------------------------
    # Real runtime state and helpers
    # ------------------------------------------------------------------
    def ai_status(self):
        result, _, _ = self.rpc("ai_runtime_status")
        return result

    def configure_runtime(self, **params):
        result, _, _ = self.rpc("configure_ai_runtime", **params)
        return result

    def ai_unload(self, task=None):
        params = {}
        if task:
            params["task"] = task
        result, _, _ = self.rpc("ai_unload", **params)
        return result

    def configure_ai_models(self, models, runtime_dir=None, worker_path=None):
        params = {"models": models}
        if runtime_dir is not None:
            params["runtime_dir"] = runtime_dir
        if worker_path is not None:
            params["worker_path"] = worker_path
        result, _, _ = self.rpc("configure_ai_models", **params)
        return result

    def set_segmentation_model(self, path):
        result, _, _ = self.rpc("set_segmentation_model", path=str(path))
        return result

    def put_slot(self, slot, rgb):
        return write_slot(self.folder, slot, rgb)

    def write_slot(self, slot, rgb):
        return write_slot(self.folder, slot, rgb)

    def quality_dir(self, request_id):
        return self.folder / "quality" / str(int(request_id))

    def module_check(self, dml=None):
        """Check mapped DLL paths in the live process via #359 telemetry."""
        if dml is None:
            dml = self.ep != "cpu"
        telemetry.check_modules(self.proc, self.ort, bool(dml))
        return True

    def alive(self):
        return self.proc.poll() is None

    def check_alive(self):
        if self.guard_error is not None:
            raise RuntimeError(f"host-guard:{self.guard_error}")
        if self.proc.poll() is not None:
            raise RuntimeError("host-not-running")
        return True

    def segment_times(self, ep):
        """#359-compatible single subject provider timing line check."""
        matches = re.findall(
            rb"subject provider=(\w+) prepare_ms=([\d.]+) inference_ms=([\d.]+) release_ms=([\d.]+)",
            self.log)
        require(len(matches) == 1 and matches[0][0] ==
                (b"CPU" if ep == "cpu" else b"DirectML"), "host-provider")
        require(self.log.count(b"subject segmenter: isnet-general-use.onnx ") == 1
                and b"prediction cache hit" not in self.log
                and b"retrying on CPU" not in self.log
                and b"falling back" not in self.log, "host-identity")
        return list(map(float, matches[0][1:]))

    def segment_times_all(self, ep=None):
        matches = re.findall(
            rb"subject provider=(\w+) prepare_ms=([\d.]+) inference_ms=([\d.]+) release_ms=([\d.]+)",
            self.log)
        rows = []
        for provider, prepare, inference, release in matches:
            if ep is not None:
                expected = b"CPU" if ep == "cpu" else b"DirectML"
                if provider != expected:
                    continue
            rows.append([provider.decode("ascii", "replace"),
                         float(prepare), float(inference), float(release)])
        return rows

    # ------------------------------------------------------------------
    # Diagnostics readback / verification / settlement
    # ------------------------------------------------------------------
    def event_mark(self):
        with self._event_lock:
            return len(self.events)

    def events_since(self, mark=0):
        with self._event_lock:
            return [dict(e) for e in self.events[int(mark):]]

    def events_for(self, request_id):
        with self._event_lock:
            return [dict(e) for e in self.events if e.get("req") == int(request_id)]

    def events_named(self, name, since=0):
        with self._event_lock:
            return [dict(e) for e in self.events[int(since):]
                    if e.get("name") == name]

    def last_request_id(self):
        return self.calls[-1]["id"] if self.calls else 0

    def classify_slot_outcome(self, slot, since_mark):
        """Explicitly classify a slot call as mask-cache hit, prediction-cache
        hit, or real distinct-image Run from observed events."""
        evs = self.events_since(since_mark)
        names = [e.get("name") for e in evs]
        runs = names.count("run_begin")
        mask_hits = sum(1 for e in evs if e.get("name") == "mask_cache" and e.get("hit"))
        mask_misses = sum(1 for e in evs if e.get("name") == "mask_cache" and not e.get("hit"))
        pred_hits = names.count("prediction_cache_hit")
        if mask_hits and runs == 0:
            return "same_image_mask_cache_hit"
        if mask_misses and pred_hits and runs == 0:
            return "same_image_prediction_cache_hit"
        if runs == 1:
            return "real_run"
        raise RuntimeError("unclassified-slot-outcome")

    def verify_events(self, allow_empty=False):
        """Structural, ordering and privacy verification of all host events."""
        with self._event_lock:
            events = [dict(e) for e in self.events]
        if not events:
            if allow_empty:
                return {"count": 0, "ok": True}
            raise RuntimeError("no-lifecycle-events")
        qpf = None
        previous_seq = 0
        previous_t = -1
        request_open = set()
        request_done = set()
        queue_stack = []
        active_gens = set()
        seen_gens = set()
        run_open = []
        names = {}
        allowed_reasons = {"explicit", "default_release", "idle", "memory_pressure",
                           "shutdown", "reconfigure", "switch_model", "clear_model",
                           "unload_task", "unload_idle", "open_failed", "rebuild_cpu",
                           "editor_suspend", "release"}
        for ev in events:
            _privacy_scan_value(ev)
            require(ev.get("event") == "lifecycle" and ev.get("schema") == 1,
                    "event-schema")
            seq = ev.get("seq")
            require(type(seq) is int and seq == previous_seq + 1, "event-sequence")
            previous_seq = seq
            t = ev.get("t")
            require(type(t) is int and t >= previous_t, "event-clock-order")
            previous_t = t
            cur_qpf = ev.get("qpf")
            require(type(cur_qpf) is int and cur_qpf > 0, "event-qpf")
            if qpf is None:
                qpf = cur_qpf
            require(cur_qpf == qpf, "event-qpf-change")
            name = ev.get("name")
            require(isinstance(name, str) and name, "event-name")
            names[name] = names.get(name, 0) + 1
            req = ev.get("req")
            require(type(req) is int and req >= 0, "event-req")
            slot = ev.get("slot")
            require(type(slot) is int and -1 <= slot <= 7, "event-slot")
            gen = ev.get("gen")
            require(type(gen) is int and gen >= 0, "event-gen")
            require("luidLow" not in ev and "luidHigh" not in ev,
                    "event-raw-luid")

            if name == "queue_begin":
                require(not queue_stack, "queue-overlap")
                queue_stack.append((req, t))
            elif name == "queue_end":
                require(len(queue_stack) == 1 and queue_stack[0][0] == req,
                        "queue-unbalanced")
                require(t >= queue_stack[0][1], "queue-clock")
                queue_stack.pop()
            elif name == "request_begin":
                require(req > 0 and req not in request_open and req not in request_done,
                        "request-begin")
                require(isinstance(ev.get("method"), str), "request-method")
                request_open.add(req)
            elif name == "request_end":
                require(req in request_open, "request-end")
                request_open.remove(req)
                request_done.add(req)
                require(isinstance(ev.get("success"), bool), "request-ok")
                if not ev.get("success"):
                    require(isinstance(ev.get("errorCode"), str) and ev["errorCode"],
                            "request-error")
            elif name == "session_create":
                require(type(ev.get("success")) is bool, "session-create-ok")
                require(ev.get("provider") in
                        ("CPU", "DirectML", "CUDA", "TensorRT", "OpenVINO", "other"),
                        "session-provider")
                require(gen > 0 and gen not in seen_gens, "session-gen-unique")
                seen_gens.add(gen)
                if ev.get("success"):
                    active_gens.add(gen)
            elif name == "session_release":
                require(gen in active_gens, "session-release-unknown")
                require(ev.get("reason") in allowed_reasons, "session-release-reason")
                active_gens.discard(gen)
            elif name == "session_rebuild":
                require(gen in active_gens, "session-rebuild-unknown")
                active_gens.discard(gen)
            elif name == "run_begin":
                require(gen in active_gens, "run-without-session")
                require(ev.get("gen") in seen_gens, "run-gen")
                run_open.append((gen, req, t))
            elif name == "run_end":
                require(run_open, "run-end-unmatched")
                old_gen, old_req, old_t = run_open.pop()
                require(old_gen == gen and old_req == req and t >= old_t, "run-pair")
                require(isinstance(ev.get("success"), bool), "run-end-ok")
            elif name in ("mask_cache", "prediction_cache_hit", "prediction_cache_store",
                          "slot_loaded", "slot_rejected", "quality_export", "sdf_result",
                          "ellipse_fallback", "infer_done", "ai_configure", "idle_trim",
                          "render_view_done", "export_done", "open_session", "mem_stage",
                          "threshold_mask", "run_fallback", "mask_cache_clear"):
                pass
            # Unknown event names are tolerated for forward-compatible additions.
        require(not request_open, "request-unbalanced")
        require(not queue_stack, "queue-unclosed")
        require(not run_open, "run-unbalanced")
        return {
            "count": len(events),
            "names": names,
            "requests": len(request_done),
            "sessionCreates": names.get("session_create", 0),
            "runBegins": names.get("run_begin", 0),
            "ok": True,
        }

    def _compute_accounting(self):
        now = time.perf_counter()
        return {
            "arm": self.arm,
            "ep": self.ep,
            "diagnostics": self.diagnostics,
            "mem": self.mem,
            "quality": self.quality,
            "cache_isolated": self.cache_dir is not None,
            "returncode": self.proc.returncode,
            "outer_ms": (now - self.start) * 1000.0,
            "open_ms": self.open_elapsed_ms,
            "call_count": len(self.calls),
            "rpc_ms_sum": sum(c["elapsed_ms"] for c in self.calls),
            "payload_bytes_sum": sum(c["payload_bytes"] for c in self.calls),
            "event_count": len(self.events),
            "peak_working_set_mib": self.peak / MiB,
            "guard_error": self.guard_error,
            "teardown_error": self._teardown_error,
        }

    def accounting(self):
        if self.accounting_result is not None:
            return dict(self.accounting_result)
        snapshot = self._compute_accounting()
        snapshot["calls"] = [dict(c) for c in self.calls]
        return snapshot

    def close(self):
        """Graceful close/shutdown, watcher join, and settlement returned."""
        if self._finished:
            return self.accounting()
        if self._closing:
            raise RuntimeError("close-in-progress")
        self._closing = True
        strict_error = None
        try:
            if self.sid is not None:
                try:
                    self.rpc("close", session=self.sid)
                except Exception as exc:
                    strict_error = strict_error or f"close:{type(exc).__name__}"
            try:
                self.rpc("shutdown")
            except Exception as exc:
                strict_error = strict_error or f"shutdown:{type(exc).__name__}"
            try:
                code = self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                strict_error = strict_error or "shutdown-timeout"
                code = None
            if code is not None:
                if code != 0:
                    strict_error = strict_error or f"shutdown-exit-{code}"
                leftover = self.proc.stdout.read()
                if leftover:
                    strict_error = strict_error or "trailing-stdout"
        finally:
            if self.proc.poll() is None:
                self.proc.kill()
                try:
                    self.proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
            self.reader.join(2)
            self.watch.join(2)
            for stream in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
                try:
                    stream.close()
                except Exception:
                    pass
            self._teardown_error = strict_error
            self._finished = True
            self._closing = False
            self.accounting_result = self._compute_accounting()
        if strict_error is not None:
            raise RuntimeError(strict_error)
        return self.accounting()

    def __enter__(self):
        return self

    def __exit__(self, typ, value, tb):
        if typ is None:
            self.close()
        else:
            # Cleanup only; keep the original exception.
            try:
                if not self._finished:
                    self._closing = True
                    if self.proc.poll() is None:
                        self.proc.kill()
                    self.proc.wait(timeout=5)
                    self.reader.join(2)
                    self.watch.join(2)
                    for stream in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
                        try:
                            stream.close()
                        except Exception:
                            pass
                    self._finished = True
                    self._closing = False
                    self._teardown_error = "exception-cleanup"
                    self.accounting_result = self._compute_accounting()
            except Exception:
                pass
        return False


class HostRpcError(RuntimeError):
    """RPC error with only a fixed method name and error code."""

    def __init__(self, method, code):
        self.method = method
        self.code = code
        super().__init__(f"rpc {method} failed: {code}")
