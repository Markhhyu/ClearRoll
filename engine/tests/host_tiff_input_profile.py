#!/usr/bin/env python3
"""Verify non-RAW input_profile provenance and untagged 16-bit TIFF
input_color_space_override (WP-1E):
  - Untagged 16-bit gray TIFF (code 32768) under auto -> assumed-linear-prophoto,
    no_film sRGB proof = ~(187, 188, 188).
  - Overridden to srgb -> user-override ("sRGB"), no_film sRGB proof = ~(127, 128, 127).
"""

import argparse
import json
import os
import struct
import subprocess
import tempfile
import threading


def write_untagged_tiff16_gray(path, w=8, h=8, code=32768):
    pix = struct.pack("<HHH", code, code, code) * (w * h)
    entries = [
        (256, 4, 1, w),
        (257, 4, 1, h),
        (258, 3, 3, None),
        (259, 3, 1, 1),
        (262, 3, 1, 2),
        (273, 4, 1, None),
        (277, 3, 1, 3),
        (278, 4, 1, h),
        (279, 4, 1, len(pix)),
    ]
    ifd_at = 8
    bps_at = ifd_at + 2 + 12 * len(entries) + 4
    pix_at = bps_at + 6
    out = b"II*\x00" + struct.pack("<I", ifd_at) + struct.pack("<H", len(entries))
    for tag, typ, cnt, val in entries:
        if tag == 258:
            out += struct.pack("<HHII", tag, typ, cnt, bps_at)
        elif tag == 273:
            out += struct.pack("<HHII", tag, typ, cnt, pix_at)
        elif typ == 3:
            out += struct.pack("<HHIHH", tag, typ, cnt, val, 0)
        else:
            out += struct.pack("<HHII", tag, typ, cnt, val)
    out += struct.pack("<I", 0) + struct.pack("<HHH", 16, 16, 16) + pix
    with open(path, "wb") as f:
        f.write(out)


class HostProc:
    def __init__(self, cmd):
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.next_id = 1
        self.stderr = []
        threading.Thread(target=self._drain, daemon=True).start()

    def _drain(self):
        for line in self.p.stderr:
            self.stderr.append(line.decode("utf-8", "replace").rstrip())

    def call(self, method, params=None):
        rid = self.next_id
        self.next_id += 1
        head = json.dumps({"id": rid, "method": method, "params": params or {}}).encode()
        self.p.stdin.write(struct.pack("<II", len(head), 0) + head)
        self.p.stdin.flush()
        while True:
            pre = self.p.stdout.read(8)
            if len(pre) < 8:
                raise EOFError("host closed stdout; stderr:\n" + "\n".join(self.stderr[-20:]))
            h, n = struct.unpack("<II", pre)
            header = json.loads(self.p.stdout.read(h))
            payload = self.p.stdout.read(n) if n else b""
            if "event" in header:
                continue
            if header.get("id") == rid:
                return header, payload


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True)
    ap.add_argument("--resources", required=True)
    args = ap.parse_args()

    with tempfile.TemporaryDirectory(prefix="clearroll-tiff-input-") as td:
        tiff = os.path.join(td, "gray16.tif")
        write_untagged_tiff16_gray(tiff, 8, 8, 32768)

        proc = HostProc([args.host, "--resources", args.resources])
        try:
            hello, _ = proc.call("hello")
            assert hello.get("ok"), f"hello failed: {hello}"

            # 1. Open with default auto -> assumed-linear-prophoto -> no_film sRGB proof ~(187,188,188)
            opened, _ = proc.call("open", {"path": tiff})
            assert opened.get("ok"), f"open failed: {opened}"
            ip = opened["result"].get("input_profile")
            assert ip == {"source": "assumed-linear-prophoto", "profile_name": "Linear ProPhoto RGB"}, f"unexpected input_profile: {ip}"
            sid = opened["result"]["session"]

            proof_auto, px_auto = proc.call(
                "render_proof",
                {"session": sid, "no_film": True, "color_space": "sRGB", "proof_long_edge": 8},
            )
            assert proof_auto.get("ok") and len(px_auto) >= 4, f"render_proof auto failed: {proof_auto}"
            rgb_auto = tuple(px_auto[0:3])
            for ch, expected in zip(rgb_auto, (187, 188, 188)):
                assert abs(ch - expected) <= 1, f"auto untagged 16-bit TIFF expected ~(187,188,188), got {rgb_auto}"

            # 2. Redecode with input_color_space_override = "srgb" -> user-override -> ~(127,128,127)
            redec, _ = proc.call(
                "redecode",
                {"session": sid, "decode": {"input_color_space_override": "srgb"}},
            )
            assert redec.get("ok"), f"redecode srgb failed: {redec}"
            ip_ov = redec["result"].get("input_profile")
            assert ip_ov == {"source": "user-override", "profile_name": "sRGB"}, f"unexpected override input_profile: {ip_ov}"

            proof_srgb, px_srgb = proc.call(
                "render_proof",
                {"session": sid, "no_film": True, "color_space": "sRGB", "proof_long_edge": 8},
            )
            assert proof_srgb.get("ok") and len(px_srgb) >= 4, f"render_proof srgb failed: {proof_srgb}"
            rgb_srgb = tuple(px_srgb[0:3])
            for ch, expected in zip(rgb_srgb, (127, 128, 127)):
                assert abs(ch - expected) <= 1, f"srgb override untagged 16-bit TIFF expected ~(127,128,127), got {rgb_srgb}"

            # 3. Redecode back to auto -> restored to assumed-linear-prophoto -> ~(187,188,188)
            redec_auto, _ = proc.call(
                "redecode",
                {"session": sid, "decode": {"input_color_space_override": "auto"}},
            )
            assert redec_auto.get("ok"), f"redecode auto failed: {redec_auto}"
            assert redec_auto["result"].get("input_profile", {}).get("source") == "assumed-linear-prophoto"

            proc.call("shutdown")
            proc.p.wait(timeout=15)
            print(f"ok   untagged 16-bit TIFF (32768): auto={rgb_auto} -> srgb={rgb_srgb}", flush=True)
        finally:
            if proc.p.poll() is None:
                proc.p.kill()
                proc.p.wait(timeout=5)


if __name__ == "__main__":
    main()
