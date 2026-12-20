"""Private-by-default, single open per host. Consume stderr in memory only."""
import json
from pathlib import Path
import re
import struct
import subprocess
import threading
import time

from replay import unique

RECIPE = dict(film_stock="kodak_vision3_50d", print_stock="kodak_2383", auto_exposure=False,
              grain_active=False, halation_active=False, glare_active=False)


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


class Host:
    def __init__(self, build, folder, ort, model, stop, ep="auto"):
        import telemetry
        env = telemetry.env(folder)
        env.update(CLEARROLL_ORT_DIR=str(ort), CLEARROLL_SEGMENTATION_MODEL=str(model),
                   OMP_NUM_THREADS="4")
        if ep != "auto":
            env["CLEARROLL_ORT_EP"] = ep
        self.resources = build / "engine/resources"
        self.seq = 0
        self.sid = None
        self.log = bytearray()
        self.start = time.perf_counter()
        self.proc = subprocess.Popen(
            [build / "engine/host/clearroll-host.exe", "--resources", self.resources],
            cwd=folder, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)
        self.stop = stop
        self.watch = threading.Thread(target=self._watch, daemon=True)
        self.watch.start()
        self.reader = threading.Thread(target=self._drain, daemon=True)
        self.reader.start()

    def _watch(self):
        import telemetry
        try:
            self.peak = 0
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
                if (sample[0] - self.start > 240 or self.stop.exists()
                        or (len(busy) >= 10 and sum(busy[-10:]) >= 400)
                        or sample[-1] != 1 or sample[4] > 6144 * telemetry.MiB):
                    self.proc.kill()
                    return
                try:
                    self.proc.wait(timeout=.25)
                except subprocess.TimeoutExpired:
                    pass
        except Exception:
            self.proc.kill()

    def _drain(self):
        while chunk := self.proc.stderr.read1(8192):
            if len(self.log) + len(chunk) > 4 << 20:
                self.proc.kill()
                return
            self.log.extend(chunk)

    def rpc(self, method, **params):
        self.seq += 1
        start = time.perf_counter()
        header = json.dumps(dict(id=self.seq, method=method, params=params)).encode()
        self.proc.stdin.write(struct.pack("<II", len(header), 0) + header)
        self.proc.stdin.flush()
        for _ in range(128):
            h, n = struct.unpack("<II", self.proc.stdout.read(8))
            require(0 < h <= 4 << 20 and n <= 64 << 20, "frame")
            raw = self.proc.stdout.read(h)
            require(len(raw) == h, "truncated-header")
            reply = json.loads(raw, object_pairs_hook=unique)
            if "event" in reply:
                require(not {"id", "ok", "result", "error"}.intersection(reply) and not n, "event")
                continue
            require(type(reply.get("id")) is int and reply["id"] == self.seq
                    and reply.get("ok") is True and "error" not in reply
                    and type(reply.get("result")) is dict, method)
            require(bool(n) == (method in ("render_view", "mask_preview")), "payload")
            payload = self.proc.stdout.read(n)
            require(len(payload) == n, "truncated")
            return reply["result"], payload, 1000 * (time.perf_counter() - start)
        raise RuntimeError("event-limit")

    def open(self, photo):
        require(self.sid is None, "second-open")
        hello, _, _ = self.rpc("hello")
        b = hello["backend"]
        require(b["api"] == "vulkan" and b["render_core"] == "native-vulkan" and b["available"]
                and Path(hello["resources_dir"]).resolve() == self.resources.resolve()
                and "mask_preview" in hello["methods"], "backend")
        self.gpu = b["device_name"]
        data, _, elapsed = self.rpc("open", path=str(photo), params=RECIPE, process_version=2)
        require(data["process_version"] == 2 and data["full_resolution"], "decode")
        self.sid = data["session"]
        self.raw = data["kind"] == "raw"
        return elapsed

    def view(self, generation, source=False):
        tag = "dml-" + str(generation)
        frame, payload, elapsed = self.rpc(
            "render_view", session=self.sid, tier="preview" if source else "full",
            long_edge=1024 if source else 1536, format="rgba8", display="srgb",
            no_film=source, generation=generation, trace_id=tag)
        im = frame["image"]
        w, h = im["width"], im["height"]
        require(frame["generation"] == generation and frame["trace_id"] == tag
                and (source or frame["print_cached"] is False)
                and im["format"] == "rgba8" and len(payload) == w * h * 4
                and 8 <= min(w, h) <= max(w, h) <= (1024 if source else 1536), "view")
        return w, h, payload, elapsed, frame.get("trace_stages_ms", {})

    def subject(self):
        _, mask, elapsed = self.rpc(
            "mask_preview", session=self.sid, width=256, height=256, no_film=True,
            adjustments=dict(localAdjustments=[dict(kind="subject", invert=False,
                                                    feather=0.35, exposure=1.0)]))
        require(len(mask) == 65536 and min(mask) < max(mask), "coverage")
        return elapsed

    def segment_times(self, ep):
        matches = re.findall(rb"subject provider=(\w+) prepare_ms=([\d.]+) "
                             rb"inference_ms=([\d.]+) release_ms=([\d.]+)", self.log)
        require(len(matches) == 1 and matches[0][0] == (b"CPU" if ep == "cpu" else b"DirectML")
                and self.log.count(b"subject segmenter: isnet-general-use.onnx ") == 1
                and b"prediction cache hit" not in self.log and b"retrying on CPU" not in self.log
                and b"falling back" not in self.log, "host-provider")
        return list(map(float, matches[0][1:]))

    def __enter__(self):
        return self

    def __exit__(self, typ, *args):
        try:
            if typ is None:
                if self.sid is not None:
                    self.rpc("close", session=self.sid)
                self.rpc("shutdown")
                require(self.proc.wait(timeout=10) == 0 and not self.proc.stdout.read(1), "shutdown")
        finally:
            if self.proc.poll() is None:
                self.proc.kill()
                self.proc.wait(timeout=5)
            self.reader.join(2)
            self.watch.join(2)
            for stream in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
                stream.close()
