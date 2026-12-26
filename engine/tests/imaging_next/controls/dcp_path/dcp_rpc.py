"""Single-process, serial RPC for the RAW-04 synthetic path controls."""
from __future__ import annotations

import hashlib
import math
import os
import re
import struct
import subprocess
import threading

from dcp_fixture import canonical, digest, fresh, inputs_at, local, parse, require

ARMS = {
    "G0": ("",), "C0": ("",), "Cplus": ("active.dcp",), "Gplus": ("active.dcp",),
    "Gz": ("identity.dcp",), "Gw": ("wrong.dcp",),
    "R": ("", "active.dcp", "missing.dcp", "identity.dcp", ""),
}
OUTPUTS = {"render_linear_print": "linear.f32", "render_view": "view.u16",
           "render_source": "source.u8"}
PARAMS = {"camera_ssf_profile": "off", "auto_exposure": False, "grain_active": False,
          "halation_active": False, "glare_active": False, "preview_long_edge": 1600}
GPU_ERROR = re.compile(r"VK_ERROR|device[\s_-]*lost|out[\s_-]*of[\s_-]*memory|"
                       r"vkresult[\s:=()'\"\\]*-4\b", re.IGNORECASE)


def gpu_allowed(arm):
    return arm not in ("C0", "Cplus")


def faulty(value):
    if isinstance(value, dict):
        return any(faulty(k) or faulty(v) or
                   (k.lower() == "vkresult" and (v == -4 or str(v).strip() == "-4"))
                   for k, v in value.items())
    if isinstance(value, list):
        return any(map(faulty, value))
    return isinstance(value, str) and bool(GPU_ERROR.search(value))


def requests(arm, inputs, session):
    """Each entry has a complete wire request, step ordinal, optional pixel filename."""
    rows = []

    def add(method, params, step=None):
        filename = f"{step}.{OUTPUTS[method]}" if method in OUTPUTS else None
        req = {"method": method, "id": len(rows) + 1, "params": params}
        rows.append((req, step, filename))

    add("hello", {})
    for step, profile in enumerate(ARMS[arm]):
        decode = {"raw_mode": "compatible16", "half_size": False,
                  "white_balance": {"mode": "as_shot"}, "lens_correction": False,
                  "lens_opcodes": "ignore", "color_calibration": "decoder",
                  "input_color_space_override": "auto"}
        if profile:
            decode["camera_profile"] = {"source": "file", "path": str(inputs / profile)}
        common = {"session": session, "process_version": 2}
        if not step:
            add("open", {"path": str(inputs / "source.dng"), "decode": decode,
                         "process_version": 2, "params": dict(PARAMS)}, step)
        else:
            add("redecode", {**common, "decode": decode}, step)
        add("get_params", {"session": session}, step)
        for i, method in enumerate(OUTPUTS):
            params = {**common, "tier": "live" if i == 0 else "full",
                      "long_edge": 0, "display": "srgb", "no_film": True,
                      "adjustments": {"enabled": False}, "export_intent": False,
                      "generation": 3 * step + i + 1}
            if method == "render_view":
                params["format"] = "rgba16"
            add(method, params, step)
    add("close", {"session": session})
    add("memory_report", {})
    add("shutdown", {})
    return rows


def validate_reply(request, reply, expected_failure):
    require(type(reply["id"]) is int and reply["id"] == request["id"], "reply id")
    require(not faulty(reply), "device fault")
    if expected_failure:
        path = request["params"]["decode"]["camera_profile"]["path"]
        require(reply == {"id": request["id"], "ok": False,
                          "error": {"code": "not_found",
                                    "message": "camera profile not found: " + path}}
                and reply["ok"] is False, "missing file was not refused before decode")
        return None
    require(reply["ok"] is True and set(reply) == {"id", "ok", "result"}
            and isinstance(reply["result"], dict), "RPC " + request["method"])
    return reply["result"]


def frame_from(stream):
    header = stream.read(8)
    if not header:
        return None
    require(len(header) == 8, "partial RPC prefix")
    n, m = struct.unpack("<II", header)
    require(0 < n <= 8 << 20 and m <= 1 << 20, "RPC length")
    raw = stream.read(n)
    payload = stream.read(m)
    require((len(raw), len(payload)) == (n, m), "partial RPC")
    return parse(raw), payload


class Client:
    def __init__(self, command, env, timeout, receipt, output):
        self.stderr = output / "stderr.bin"
        self.p = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, env=env)
        self.status = receipt["process"] = {
            "timeout": False, "exit": None, "stdout_drained": False, "stderr_drained": False,
            "stderr_lines": 0, "stderr_faults": 0, "stdout_faults": 0, "events": 0}
        self.watch = threading.Timer(timeout, self._expire)
        self.drain = threading.Thread(target=self._drain)
        self.watch.start()
        self.drain.start()

    def _expire(self):
        if self.p.poll() is None:
            self.status["timeout"] = True
            self.p.kill()

    def _drain(self):
        h = hashlib.sha256()
        with self.stderr.open("xb") as log:
            for line in self.p.stderr:
                log.write(line)
                h.update(line)
                self.status["stderr_lines"] += 1
                if faulty(line.decode("utf-8", "replace")):
                    self.status["stderr_faults"] += 1
        self.status["stderr_sha256"] = h.hexdigest()
        self.status["stderr_drained"] = True

    def receive(self):
        frame = frame_from(self.p.stdout)
        if frame is None:
            self.status["stdout_drained"] = True
            return None
        header, _ = frame
        if faulty(header):
            self.status["stdout_faults"] += 1
            raise ValueError("device fault in response or event")
        # main.cpp emits progress only for a nonempty progress_id. No request
        # in this batch includes one, including the calls immediately before EOF.
        if "event" in header:
            self.status["events"] += 1
            raise ValueError("unexpected host event")
        return frame

    def ask(self, request):
        require(not self.status["stderr_faults"], "device fault on stderr")
        body = canonical(request)
        self.p.stdin.write(struct.pack("<II", len(body), 0) + body)
        self.p.stdin.flush()
        frame = self.receive()
        require(frame is not None, "unexpected EOF")
        return frame

    def finish(self, success):
        try:
            if not success and self.p.poll() is None:
                self.p.kill()
            self.p.stdin.close()
            require(self.receive() is None, "unsolicited reply at EOF")
        finally:
            if not self.status["stdout_drained"] and self.p.poll() is None:
                self.p.kill()
            self.status["exit"] = self.p.wait()
            self.drain.join()
            self.watch.cancel()
            self.watch.join()
            self.p.stdout.close()
            self.p.stderr.close()


def command_for(host, resources):
    return [str(host), "--resources", str(resources), "--log-level", "error"]


def capture(mode, arm, host, resources, inputs, output, timeout=90):
    require(mode in ("X", "T") and arm in ARMS and math.isfinite(timeout)
            and 0 < timeout <= 110, "invalid capture arguments")
    host, resources = host.resolve(strict=True), resources.resolve(strict=True)
    require(host.is_file() and resources.is_dir(), "host or resources")
    inputs = local(inputs)
    inventory = inputs_at(inputs)
    output = fresh(output)
    env = dict(os.environ)
    env["SPEKTRAFILM_GPU_DEMOSAIC"] = "1" if gpu_allowed(arm) else "0"
    env.pop("CR_RAW04_TRACE", None)
    if mode == "T":
        env["CR_RAW04_TRACE"] = str(fresh(output / "T"))
    command = command_for(host, resources)
    receipt = {"mode": mode, "arm": arm, "inputs": inventory, "command": command,
               "gpu_allowed": gpu_allowed(arm), "rpc": []}
    stage = output / "stage"
    stage.write_text("start", encoding="ascii")
    success = False
    client = None
    try:
        client = Client(command, env, timeout, receipt, output)
        plan = requests(arm, inputs, "")
        for i in range(len(plan)):
            req, step, name = plan[i]
            stage.write_text("rpc%02d" % req["id"], encoding="ascii")
            reply, payload = client.ask(req)
            receipt["rpc"].append({"request": req, "reply": reply, "payload": digest(payload)})
            result = validate_reply(req, reply, req["method"] == "redecode" and step == 2)
            require(bool(name) == bool(payload), "missing or unexpected payload")
            if name:
                with (output / name).open("xb") as stream:
                    stream.write(payload)
            if req["method"] == "open":
                session = result["session"]
                require(isinstance(session, str) and session, "missing session")
                plan = requests(arm, inputs, session)
        success = True
    finally:
        try:
            if client:
                client.finish(success)
        finally:
            with (output / "receipt.json").open("xb") as stream:
                stream.write(canonical(receipt))
    require(inventory == inputs_at(inputs), "unstable inputs")
    stage.write_text("drained", encoding="ascii")
