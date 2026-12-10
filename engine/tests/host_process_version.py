#!/usr/bin/env python3
"""Verify process-version negotiation and fail-closed rendering before side effects."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from host_proof import good
from host_smoke import Host, write_png


def reject(host, method, params):
    reply, pixels = host.call(method, params)
    assert not reply.get("ok") and not pixels, (method, reply)
    assert reply["error"]["code"] == "bad_request", reply
    assert "process_version" in reply["error"]["message"], reply


def exercise(host, directory):
    source = directory / "chart.png"
    write_png(str(source), 96, 64)
    open_args = {"path": str(source), "params": {
        "auto_exposure": False, "grain_active": False, "glare_active": False,
    }}
    reject(host, "open", {**open_args, "process_version": 99})
    hello, _ = good(host, "hello")
    assert hello["process_versions"] == [1, 2], hello
    opened, _ = good(host, "open", {**open_args, "process_version": 1})
    session = opened["session"]
    view = {"session": session, "tier": "full", "display": "srgb", "format": "rgba16"}
    _, expected = good(host, "render_view", view)
    assert len(expected) == 96 * 64 * 8
    for bad in (None, False, "1", 0, 1.5, 99):
        reject(host, "render_view", {**view, "process_version": bad})
    reject(host, "redecode", {"session": session, "process_version": 99})
    reject(host, "render_proof", {**view, "process_version": 99})
    for method in ("export_frame", "export_cineon"):
        destination = directory / f"{method}.tiff"
        reject(host, method, {
            "source_path": str(source), "path": str(destination), "format": "tiff16",
            "process_version": 99,
        })
        assert not destination.exists()
    _, actual = good(host, "render_view", {**view, "process_version": 1})
    assert actual == expected, "refusal or explicit version changed the PV1 session"
    good(host, "close", {"session": session})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--resources", required=True)
    args = parser.parse_args()
    for mode in ([], ["--pipeline"]):
        host = Host([args.host, "--resources", args.resources, *mode])
        try:
            with TemporaryDirectory(prefix="clearroll-process-version-") as path:
                exercise(host, Path(path))
            good(host, "shutdown")
            assert host.p.wait(timeout=15) == 0
            print(f"PV1 negotiation, rejection without writes and pixel parity: {mode or 'interactive'}")
        finally:
            if host.p.poll() is None:
                host.p.kill()
                host.p.wait(timeout=15)


if __name__ == "__main__":
    main()
