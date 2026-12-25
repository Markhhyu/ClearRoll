#!/usr/bin/env python3
"""Verify process-version negotiation, real hello/schema contracts and fail-closed rendering."""

import argparse
import json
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
    assert hello["protocol"] == 1, hello
    assert hello["backend"]["available"] is True, hello["backend"]
    assert {"render_view", "render_source", "pick_neutral", "redecode", "sample_linear_print"} <= set(hello["methods"]), hello["methods"]
    capabilities = hello["capabilities"]
    backend = capabilities["backend"]
    assert backend["gpu_available"] is True and backend["working_precision"] == "float32", backend
    assert backend["render_core"] and backend["math_mode"], backend
    contract = capabilities["subject_ai"]
    assert contract["version"] == 1 and contract["allow_cpu_fallback"], contract
    schema, _ = good(host, "params_schema")
    assert schema["subject_ai"] == contract, schema["subject_ai"]
    fields = schema["fields"]
    assert not any("process_version" in json.dumps(field).lower() or "processversion" in json.dumps(field).lower()
                   for field in fields), "process_version is a request field, not a params_schema film parameter"
    opened, _ = good(host, "open", {**open_args, "process_version": 1})
    session = opened["session"]
    bad_params, _ = host.call("set_params", {"session": session, "delta": {"process_version": 2}})
    assert not bad_params["ok"] and bad_params["error"]["code"] == "bad_request", bad_params
    assert "unknown parameter 'process_version'" in bad_params["error"]["message"], bad_params
    view = {"session": session, "tier": "full", "display": "srgb", "format": "rgba16"}
    _, expected = good(host, "render_view", view)
    assert len(expected) == 96 * 64 * 8
    for bad in (None, False, "1", 0, 1.5, 99):
        reject(host, "render_view", {**view, "process_version": bad})
    for bad in (None, False, "1", 0, 1.5, 99):
        for method, payload in (
            ("render_source", {"display": "srgb", "long_edge": 32, "generation": 1}),
            ("pick_neutral", {"x": 0.5, "y": 0.5}),
            ("sample_linear_print", {"x": 0.5, "y": 0.5}),
        ):
            reply, pixels = host.call(method, {"session": session, **payload, "process_version": bad})
            assert not reply.get("ok") and not pixels, (method, bad, reply)
            assert reply["error"]["code"] == "bad_request", (method, bad, reply)
            assert "process_version" in reply["error"]["message"], (method, bad, reply)
    _, source_pv1 = good(host, "render_source", {"session": session, "display": "srgb", "long_edge": 32,
                                                "generation": 10, "process_version": 1})
    source_pv2, payload_pv2 = good(host, "render_source", {"session": session, "display": "srgb", "long_edge": 32,
                                                          "generation": 11, "process_version": 2})
    assert source_pv2["process_version"] == 2 and source_pv2["generation"] == 11, source_pv2
    assert payload_pv2 == source_pv1, "PNG decoded source changed with process_version"
    source_auto, _ = good(host, "render_source", {"session": session, "display": "srgb", "long_edge": 32,
                                                 "generation": 12})
    assert source_auto["process_version"] == 1, source_auto
    sample_pv2, sample_payload = good(host, "sample_linear_print", {"session": session, "x": 0.5, "y": 0.5,
                                                                   "process_version": 2})
    assert not sample_payload and sample_pv2["process_version"] == 2 and sample_pv2["radius"] == 2, sample_pv2
    for version in (1, 2):
        reply, pixels = host.call("pick_neutral", {"session": session, "x": 0.5, "y": 0.5,
                                                   "process_version": version})
        assert not reply.get("ok") and not pixels and reply["error"]["code"] == "unsupported", (version, reply)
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
