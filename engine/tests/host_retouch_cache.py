#!/usr/bin/env python3
"""Check retouch cache reuse against the opened file's identity on a real host."""
import argparse
import os
from pathlib import Path
import struct
import tempfile

from host_smoke import Host, write_tiff16
from host_proof import good, tiff_pixels


def exercise(host, root):
    model = root / "test.gguf"
    model.write_bytes(b"GGUF-DUMMY-TEST-WEIGHTS")
    good(host, "configure_ai_models", {"models": {
        "inpaint-smart": {"path": str(model), "backend": "sd-worker"},
    }})
    op = {"id": "cache-revision", "enabled": True, "mode": "smart", "seed": 7,
          "strokes": [{"points": [[0.5, 0.5]], "radius": 0.15}]}

    def retouch(path, hits):
        opened, _ = good(host, "open", {"path": str(path)})
        session = opened["session"]
        info, _ = good(host, "retouch_sync", {"session": session, "ops": [op]})
        assert info["applied_count"] == 1 and info["cache_hits"] == hits, info
        _, pixels = good(host, "render_view", {"session": session, "no_film": True,
                                               "tier": "full", "display": "srgb", "generation": 1})
        good(host, "close", {"session": session})
        return pixels

    source = root / "source.tif"
    side = 128
    write_tiff16(source, side, side)
    export = {"source_path": str(source), "path": str(root / "private.tif"),
              "retouch": [op], "format": "tiff16", "color_space": "prophoto",
              "params": {}, "generation": 1, "progress_id": "private-removal"}
    good(host, "export_frame", export)
    stages = [e["stage"] for e in host.events if e.get("progress_id") == "private-removal"]
    assert stages[0] == "retouch_smart" and stages[-3:] == ["render", "encode", "done"], stages
    second = root / "second.tif"
    good(host, "export_frame", {**export, "progress_id": "repeat-removal", "path": str(second)})
    assert tiff_pixels(second) == tiff_pixels(Path(export["path"])), "repeat export must preserve pixels"
    assert len(list((root / "patches").glob("*.crrp"))) == 1, "one patch per smart removal"
    # A cold export includes worker progress in addition to the stage start.
    assert stages.count("retouch_smart") > 1, stages
    # Apply in the editor and then close it. The very first private export of
    # that file must use the disk patch, without any worker progress events.
    edited = root / "edited.tif"
    write_tiff16(edited, side, side)
    opened, _ = good(host, "open", {"path": str(edited)})
    sid = opened["session"]
    applied, _ = good(host, "retouch_apply", {"session": sid, "op": op, "ops": []})
    assert applied["applied_count"] == 1 and not applied["cache_hit"], applied
    good(host, "close", {"session": sid})
    first = root / "edited-first.tif"
    good(host, "export_frame", {**export, "source_path": str(edited), "path": str(first),
                                "progress_id": "edited-first"})
    stages = [e["stage"] for e in host.events if e.get("progress_id") == "edited-first"]
    assert stages.count("retouch_smart") == 1, stages
    assert tiff_pixels(first) == tiff_pixels(second), "editor patch changed the exported pixels"
    original = retouch(source, 1)
    logs = [line for line in host.stderr if "retouch mode=smart" in line]
    assert any("cache=0 lookup=no_match store=written" in line for line in logs), logs
    assert any("cache=1 lookup=canonical" in line for line in logs), logs
    assert retouch(source, 1) == original, "a stable file should reuse its existing patch"

    identity = source.stat()
    # Change the pixels in place with the same path, file size and mtime.
    # An external editor or a sync client can preserve all three.
    new_pixels = struct.pack("<HHH", 42000, 38000, 34000) * (side * side)
    updated = source.read_bytes()[:-len(new_pixels)] + new_pixels
    source.write_bytes(updated)
    os.utime(source, ns=(identity.st_atime_ns, identity.st_mtime_ns))
    assert source.stat().st_size == identity.st_size and source.stat().st_mtime_ns == identity.st_mtime_ns
    after = retouch(source, 0)
    control = root / "control.tif"
    control.write_bytes(updated)
    assert after != original and after == retouch(control, 0), "a new decode must get a fresh patch"
    assert retouch(source, 1) == after, "the new revision should now reuse its own patch"
    print("retouch cache: stable reuse and in-place rewrite with original mtime passed", flush=True)


def exercise_clone(host, root):
    side = 128
    source = root / "clone.tif"
    write_tiff16(source, side, side)
    opened, _ = good(host, "open", {"path": str(source)})
    session = opened["session"]

    def render(generation):
        info, data = good(host, "render_view", {
            "session": session, "no_film": True, "tier": "full",
            "display": "srgb", "generation": generation,
        })
        assert len(data) % (side * side) == 0, info
        return data

    def pixel(data, x, y):
        stride = len(data) // (side * side)
        start = (y * side + x) * stride
        return data[start:start + stride]

    first = {"id": "clone-a", "mode": "clone", "source": [0.25, 0.25],
             "strokes": [{"points": [[0.5, 0.5]], "radius": 0.05}]}
    second = {"id": "clone-b", "mode": "clone", "source": [0.5, 0.5],
              "strokes": [{"points": [[0.75, 0.75]], "radius": 0.05}]}
    baseline = render(1)
    result, _ = good(host, "retouch_apply", {"session": session, "op": first, "ops": []})
    assert result["backend_used"] == "clone", result
    cloned = render(2)
    assert pixel(cloned, 64, 64) == pixel(baseline, 32, 32) != pixel(baseline, 64, 64)
    assert pixel(cloned, 12, 12) == pixel(baseline, 12, 12)
    result, _ = good(host, "retouch_apply", {"session": session, "op": second, "ops": [first]})
    assert result["backend_used"] == "clone", result
    stacked = render(3)
    assert pixel(stacked, 96, 96) == pixel(baseline, 32, 32) != pixel(baseline, 96, 96)
    result, _ = good(host, "retouch_sync", {"session": session, "ops": [first, second]})
    assert result["cache_hits"] == 2 and render(4) == stacked, result
    good(host, "retouch_sync", {"session": session, "ops": [
        dict(first, enabled=False), dict(second, enabled=False),
    ]})
    assert render(5) == baseline
    good(host, "close", {"session": session})
    print("clone: exact donor, prior patch sampling, cache and baseline restoration passed", flush=True)


def exercise_heal(host, root):
    side = 128
    source = root / "heal.tif"
    write_tiff16(source, side, side)
    # Two different flat tones and a bright defect at the destination.
    rgb = bytearray()
    for y in range(side):
        for x in range(side):
            level = 8192 if x < 64 else 16384
            if abs(x - 96) <= 2 and abs(y - 64) <= 2:
                level = 60000
            rgb.extend(struct.pack("<HHH", level, level, level))
    source.write_bytes(source.read_bytes()[:-len(rgb)] + rgb)
    opened, _ = good(host, "open", {"path": str(source)})
    session = opened["session"]
    view = {"session": session, "no_film": True, "tier": "full", "display": "srgb"}
    op = {"id": "heal-a", "mode": "heal", "source": [0.25, 0.5],
          "strokes": [{"points": [[0.75, 0.5]], "radius": 0.07}]}
    _, before = good(host, "render_view", {**view, "generation": 1})
    result, _ = good(host, "retouch_apply", {"session": session, "op": op, "ops": []})
    assert result["backend_used"] == "heal-poisson", result
    _, healed = good(host, "render_view", {**view, "generation": 2})
    stride = len(before) // (side * side)
    assert stride in (4, 8)
    center = (64 * side + 96) * stride
    neighbor = center + 20 * stride
    assert healed[center:center + stride] != before[center:center + stride]
    assert healed[center:center + stride] == before[neighbor:neighbor + stride]
    assert healed[:32 * side * stride] == before[:32 * side * stride]
    result, _ = good(host, "retouch_sync", {"session": session, "ops": [op]})
    assert result["cache_hits"] == 1
    good(host, "retouch_sync", {"session": session, "ops": []})
    _, restored = good(host, "render_view", {**view, "generation": 3})
    assert restored == before
    good(host, "close", {"session": session})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True)
    parser.add_argument("--resources", required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="clearroll-retouch-cache-") as directory:
        root = Path(directory)
        os.environ["CLEARROLL_WORKER_TEST_DRIVER"] = "1"
        os.environ["CLEARROLL_RETOUCH_CACHE_DIR"] = str(root / "patches")
        host = Host([args.host, "--resources", args.resources])
        try:
            exercise(host, root)
            exercise_clone(host, root)
            exercise_heal(host, root)
        finally:
            if host.p.poll() is None:
                good(host, "shutdown")
                host.p.wait(timeout=20)


if __name__ == "__main__":
    main()
