#!/usr/bin/env python3
"""Drive `mask_preview` on a real host: the Develop `O` overlay's coverage grid.

The overlay must show exactly the weights the grade uses, so this checks the
wire path end to end on a synthetic TIFF: `hello` advertises the method, a
radial mask is full at the centre and empty in the corner, a linear mask
saturates on both plateaus, invert complements it, a malformed request is a
`bad_request` and the session survives it.

    python3 host_mask_preview.py --host <clearroll-host[.exe]> --resources <engine dir>
"""
import argparse
import json
import os
import struct
import subprocess
import sys
import tempfile


def send(proc, rid, method, params=None):
    header = json.dumps({"id": rid, "method": method, "params": params or {}}).encode()
    proc.stdin.write(struct.pack("<II", len(header), 0) + header)
    proc.stdin.flush()


def read_exact(stream, n):
    buf = b""
    while len(buf) < n:
        chunk = stream.read(n - len(buf))
        if not chunk:
            raise EOFError("host closed stdout")
        buf += chunk
    return buf


def receive(proc, rid):
    """Return (reply header, payload bytes); skips unsolicited events."""
    while True:
        hlen, plen = struct.unpack("<II", read_exact(proc.stdout, 8))
        header = json.loads(read_exact(proc.stdout, hlen))
        payload = read_exact(proc.stdout, plen) if plen else b""
        if header.get("id") == rid:
            return header, payload


def write_tiff(path, width, height):
    """Uncompressed 8-bit RGB baseline TIFF with a two-tone test pattern."""
    entries = []
    header_size = 8
    ifd_size = 2 + 12 * 11 + 4
    bits_offset = header_size + ifd_size
    data_offset = bits_offset + 6
    pixels = bytearray()
    for y in range(height):
        for x in range(width):
            inside = (x - width / 2) ** 2 + (y - height / 2) ** 2 < (min(width, height) / 4) ** 2
            pixels += bytes((220, 180, 150)) if inside else bytes((30, 45, 60))

    def entry(tag, field_type, count, value):
        entries.append(struct.pack("<HHI4s", tag, field_type, count, value))

    entry(256, 4, 1, struct.pack("<I", width))              # ImageWidth
    entry(257, 4, 1, struct.pack("<I", height))             # ImageLength
    entry(258, 3, 3, struct.pack("<I", bits_offset))        # BitsPerSample -> [8,8,8]
    entry(259, 3, 1, struct.pack("<HH", 1, 0)[:4])          # Compression = none
    entry(262, 3, 1, struct.pack("<HH", 2, 0)[:4])          # Photometric = RGB
    entry(273, 4, 1, struct.pack("<I", data_offset))        # StripOffsets
    entry(277, 3, 1, struct.pack("<HH", 3, 0)[:4])          # SamplesPerPixel
    entry(278, 4, 1, struct.pack("<I", height))             # RowsPerStrip
    entry(279, 4, 1, struct.pack("<I", width * height * 3)) # StripByteCounts
    entry(284, 3, 1, struct.pack("<HH", 1, 0)[:4])          # PlanarConfiguration
    entry(339, 3, 3, struct.pack("<I", bits_offset + 6))    # SampleFormat -> [1,1,1]

    body = struct.pack("<H", len(entries)) + b"".join(entries) + struct.pack("<I", 0)
    with open(path, "wb") as f:
        f.write(b"II" + struct.pack("<H", 42) + struct.pack("<I", header_size))
        f.write(body)
        f.write(struct.pack("<HHH", 8, 8, 8))
        f.write(struct.pack("<HHH", 1, 1, 1))
        f.write(bytes(pixels))


def layer(kind, **patch):
    layer = {"kind": kind, "invert": False, "feather": 0.35, "exposure": 1.0}
    layer.update(patch)
    return layer


def coverage(proc, rid, session, w, h, one_layer):
    send(proc, rid, "mask_preview",
         {"session": session, "width": w, "height": h,
          "adjustments": {"localAdjustments": [one_layer]}})
    header, payload = receive(proc, rid)
    if not header.get("ok"):
        return header, None
    result = header["result"]
    if result.get("width") != w or result.get("height") != h or len(payload) != w * h:
        sys.exit(f"mask_preview shape mismatch: {result}, {len(payload)} bytes")
    return header, payload


def at(data, w, h, nx, ny):
    x = min(w - 1, int(nx * w))
    y = min(h - 1, int(ny * h))
    return data[y * w + x]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True)
    ap.add_argument("--resources", required=True)
    ap.add_argument("--wrapper")
    args = ap.parse_args()

    cmd = ([args.wrapper] if args.wrapper else []) + [args.host, "--resources", args.resources]
    with tempfile.TemporaryDirectory(prefix="clearroll-mask-preview-") as workdir:
        photo = os.path.join(workdir, "mask-preview.tiff")
        write_tiff(photo, 96, 64)
        return run_checks(cmd, photo)


def check_subject_contract(proc, hello, session, photo):
    """PV2 preserves usable coverage. Neither fallback nor config success proves AI."""
    def rpc(rid, method, **params):
        send(proc, rid, method, params)
        return receive(proc, rid)

    contract = hello["result"]["capabilities"]["subject_ai"]
    schema, _ = rpc(21, "params_schema")
    assert schema["result"]["subject_ai"] == contract
    assert contract["version"] == 1 and contract["allow_cpu_fallback"]
    unsupported, _ = rpc(22, "capabilities")
    assert unsupported["error"]["code"] == "unsupported"  # nested in hello on this host
    before, _ = rpc(23, "ai_runtime_status")
    for rid, patch in enumerate([
        {"device_id": 65535}, {"device_id": -2}, {"device_id": 0.5}, {"device_id": "1"},
        {"device_id": False}, {"ep_preference": "invalid"},
        {"idle_timeout_secs": -1}, {"smart_worker_path": 5}, {"intra_threads": 257},
    ], 101):
        rejected, data = rpc(rid, "configure_ai_runtime", **{"idle_timeout_secs": 21, **patch})
        assert not data and not rejected["ok"] and rejected["error"]["code"] == "bad_request"
    after, _ = rpc(30, "ai_runtime_status")
    for key in ("device_id", "ep_preference", "idle_timeout_secs"):
        assert before["result"][key] == after["result"][key]

    for rid, filename in [(31, photo + ".absent"), (41, photo + ".invalid")]:
        if rid == 41:
            with open(filename, "xb") as f:
                f.write(b"malformed synthetic model")
        configured, _ = rpc(rid, "set_segmentation_model", path=filename)
        assert configured["ok"]
        args = dict(session=session, width=48, height=32, no_film=True,
                    adjustments={"localAdjustments": [layer("subject")]})
        for offset in (1, 2):
            reply, data = rpc(rid + offset, "mask_preview", process_version=2, **args)
            assert reply["ok"] and len(data) == 48 * 32
            outcome = reply["result"]["subject_ai"]
            assert outcome["source"] in ("colour", "ellipse") and not outcome["inferred"]
            assert outcome["cache"] == "none" and outcome["reason"] not in ("", "none")
        status, _ = rpc(rid + 5, "ai_runtime_status")
        task = status["result"]["tasks"]["subject-segmentation"]
        assert not task["loaded"] and task["provider"] == "none"
        legacy, data = rpc(rid + 3, "mask_preview", process_version=1, **args)
        assert not data and not legacy["ok"] and legacy["error"]["code"] == "engine_error"
        plain, _ = coverage(proc, rid + 4, session, 48, 32, layer("radial"))
        assert plain["ok"] and "subject_ai" not in plain["result"]


def run_checks(cmd, photo):
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        send(proc, 1, "hello")
        hello, _ = receive(proc, 1)
        if not hello.get("ok"):
            sys.exit(f"hello failed: {hello}")
        methods = hello["result"].get("methods", [])
        if "mask_preview" not in methods:
            sys.exit("hello does not advertise mask_preview")
        if not hello["result"].get("backend", {}).get("available", False):
            print("no Vulkan device: mask_preview needs a decoded session")
            return 2

        send(proc, 2, "open", {"path": photo})
        opened, _ = receive(proc, 2)
        if not opened.get("ok"):
            sys.exit(f"open failed: {opened}")
        session = opened["result"]["session"]

        w, h = 48, 32
        _, radial = coverage(proc, 3, session, w, h, layer("radial"))
        centre, corner = at(radial, w, h, 0.5, 0.5), at(radial, w, h, 0.02, 0.02)
        print(f"radial: centre {centre}, corner {corner}")
        if centre != 255 or corner != 0:
            sys.exit("radial coverage must be full at the centre and empty in the corner")

        _, inverted = coverage(proc, 4, session, w, h, layer("radial", invert=True))
        print(f"inverted radial: centre {at(inverted, w, h, 0.5, 0.5)}, "
              f"corner {at(inverted, w, h, 0.02, 0.02)}")
        if at(inverted, w, h, 0.5, 0.5) != 0 or at(inverted, w, h, 0.02, 0.02) != 255:
            sys.exit("invert must complement the radial coverage")

        linear = layer("linear", x0=0.2, y0=0.5, x1=0.8, y1=0.5)
        _, gradient = coverage(proc, 5, session, w, h, linear)
        before, after = at(gradient, w, h, 0.05, 0.5), at(gradient, w, h, 0.95, 0.5)
        print(f"linear: before {before}, after {after}")
        if before != 0 or after != 255:
            sys.exit("linear coverage must saturate on both plateaus")

        # The grade never moves coverage: a darker exposure must be byte-identical.
        _, again = coverage(proc, 6, session, w, h, layer("radial", exposure=-2.5))
        if again != radial:
            sys.exit("coverage must not depend on the layer's grade")

        # Malformed requests are rejected without losing the session.
        send(proc, 7, "mask_preview",
             {"session": session, "width": 0, "height": 8,
              "adjustments": {"localAdjustments": [layer("radial")]}})
        bad, _ = receive(proc, 7)
        if bad.get("ok") or bad.get("error", {}).get("code") != "bad_request":
            sys.exit(f"a zero-sized grid must be bad_request: {bad}")
        send(proc, 8, "mask_preview",
             {"session": session, "width": 8, "height": 8,
              "adjustments": {"localAdjustments": [layer("radial"), layer("linear")]}})
        bad, _ = receive(proc, 8)
        if bad.get("ok") or bad.get("error", {}).get("code") != "bad_request":
            sys.exit(f"two layers must be bad_request: {bad}")
        _, recovered = coverage(proc, 9, session, w, h, layer("radial"))
        if recovered != radial:
            sys.exit("the session must still render coverage after a rejected request")

        check_subject_contract(proc, hello, session, photo)
        send(proc, 10, "close", {"session": session})
        receive(proc, 10)
        send(proc, 11, "shutdown")
        receive(proc, 11)
        code = proc.wait(timeout=30)
        if code != 0:
            sys.exit(f"host exited {code}")
        print("PASS")
        return 0
    finally:
        if proc.poll() is None:
            proc.kill()


if __name__ == "__main__":
    sys.exit(main())
