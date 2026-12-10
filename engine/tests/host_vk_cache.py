#!/usr/bin/env python3
"""Verify Vulkan VkPipelineCache persistence on clearroll-host shutdown and EOF,
plus explicit error reply on malformed JSON request headers (WP-1A)."""

import argparse
import glob
import json
import os
import struct
import subprocess
import sys
import tempfile
import threading
import zlib


def write_png(path, w=64, h=48):
    rows = b""
    for y in range(h):
        rows += b"\x00" + bytes(
            v for x in range(w) for v in (int(255 * x / max(1, w - 1)), int(255 * y / max(1, h - 1)), 128)
        )

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    data = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )
    with open(path, "wb") as f:
        f.write(data)


class HostProc:
    def __init__(self, cmd, env):
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        self.next_id = 1
        self.stderr = []
        threading.Thread(target=self._drain, daemon=True).start()

    def _drain(self):
        for line in self.p.stderr:
            self.stderr.append(line.decode("utf-8", "replace").rstrip())

    def send_raw(self, head_bytes, payload=b""):
        self.p.stdin.write(struct.pack("<II", len(head_bytes), len(payload)) + head_bytes + payload)
        self.p.stdin.flush()

    def call(self, method, params=None):
        rid = self.next_id
        self.next_id += 1
        head = json.dumps({"id": rid, "method": method, "params": params or {}}).encode()
        self.send_raw(head)
        while True:
            header, payload = self.read_frame()
            if "event" in header:
                continue
            if header.get("id") == rid:
                return header, payload

    def read_frame(self):
        pre = self.p.stdout.read(8)
        if len(pre) < 8:
            raise EOFError("host closed stdout; stderr:\n" + "\n".join(self.stderr[-20:]))
        h, n = struct.unpack("<II", pre)
        header = json.loads(self.p.stdout.read(h))
        payload = self.p.stdout.read(n) if n else b""
        return header, payload


def find_cache_files(cache_root):
    pattern = os.path.join(cache_root, "ClearRoll", "vulkan-pipeline-cache-*.bin")
    return sorted(glob.glob(pattern))


def run_case(host_bin, resources, png_path, mode):
    with tempfile.TemporaryDirectory(prefix=f"clearroll-vk-cache-{mode}-") as cache_root:
        env = os.environ.copy()
        env.pop("SPEKTRAFILM_VULKAN_PIPELINE_CACHE", None)
        if os.name == "nt":
            env["LOCALAPPDATA"] = cache_root
        else:
            env["XDG_CACHE_HOME"] = cache_root

        proc = HostProc([host_bin, "--resources", resources], env)
        try:
            hello, _ = proc.call("hello")
            assert hello.get("ok"), f"hello failed: {hello}"
            backend_api = hello["result"].get("backend", {}).get("api")
            assert backend_api == "vulkan", f"expected vulkan backend, got {backend_api}"

            opened, _ = proc.call("open", {"path": png_path, "decode": {"raw_mode": "compatible16"}})
            assert opened.get("ok"), f"open failed: {opened}"
            sid = opened["result"]["session"]

            rendered, payload = proc.call(
                "render_view",
                {"session": sid, "tier": "live", "max_long_edge": 64, "format": "rgba8"},
            )
            assert rendered.get("ok") and len(payload) > 0, f"render_view failed: {rendered}"

            if mode == "shutdown":
                # Verify malformed JSON header replies with an explicit error frame instead of hanging.
                proc.send_raw(b"{not-json")
                bad_reply, _ = proc.read_frame()
                assert bad_reply.get("ok") is False, f"expected error reply for bad JSON: {bad_reply}"
                assert bad_reply.get("error", {}).get("code") == "bad_request", f"unexpected error code: {bad_reply}"

                shut, _ = proc.call("shutdown")
                assert shut.get("ok"), f"shutdown failed: {shut}"
            else:
                proc.p.stdin.close()

            rc = proc.p.wait(timeout=15)
            assert rc == 0, f"{mode}: expected exit 0, got {rc}; stderr:\n" + "\n".join(proc.stderr[-20:])

            caches = find_cache_files(cache_root)
            assert caches, f"{mode}: no vulkan-pipeline-cache-*.bin written under {cache_root}"
            sizes = [os.path.getsize(c) for c in caches]
            assert any(s > 0 for s in sizes), f"{mode}: cache files are empty: {list(zip(caches, sizes))}"
            print(f"ok   {mode}: exit=0, cache={os.path.basename(caches[0])} ({sizes[0]} B)", flush=True)
        finally:
            if proc.p.poll() is None:
                proc.p.kill()
                proc.p.wait(timeout=5)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True)
    ap.add_argument("--resources", required=True)
    args = ap.parse_args()

    with tempfile.TemporaryDirectory(prefix="clearroll-vk-cache-img-") as td:
        png = os.path.join(td, "sample.png")
        write_png(png)
        run_case(args.host, args.resources, png, "shutdown")
        run_case(args.host, args.resources, png, "eof")


if __name__ == "__main__":
    main()
