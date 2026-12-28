#!/usr/bin/env python3
"""Compare the migrated Rust tools to the packaged reference in isolated app data."""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from smoke import Lines, png


TOOLS = {"schema": "get_schema", "stocks": "list_stocks", "recipes": "list_recipes"}
MIGRATED = {*TOOLS.values(), "describe_image", "get_edit", "preview_image", "analyze_image", "compare_preview",
            "edit_image", "reset_edit", "process_image", "measure_latitude", "place_scene", "export_image",
            *(t["name"] for t in json.loads(Path(__file__).with_name("project-tools.json").read_text(encoding="utf8")))}


def save_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def equal_fields(native, baseline, at="edit"):
    if isinstance(native, dict) and isinstance(baseline, dict):
        assert native.keys() == baseline.keys(), (at, native.keys() ^ baseline.keys())
        for key in native:
            equal_fields(native[key], baseline[key], f"{at}.{key}")
    elif isinstance(native, list) and isinstance(baseline, list):
        assert len(native) == len(baseline), (at, len(native), len(baseline))
        for i, (left, right) in enumerate(zip(native, baseline)):
            equal_fields(left, right, f"{at}[{i}]")
    else:
        assert native == baseline, (at, native, baseline)


def export_digest(payload):
    # The host generates a fresh ICC creation date for Display P3 and ProPhoto.
    # Check the entire file after clearing only that date in each ICC header.
    data = bytearray(payload)
    signature = bytes.fromhex("6d6e74725247422058595a20")  # display RGB, XYZ PCS
    offset = 36
    while (offset := data.find(b"acsp", offset)) != -1:
        start = offset - 36
        length = int.from_bytes(data[start:start + 4], "big")
        if length >= 132 and start + length <= len(data) and data[start + 12:start + 24] == signature:
            data[start + 24:offset] = bytes(12)
        offset += 4
    return hashlib.sha256(data).hexdigest()


def stock_pack(data, resources):
    pack_id, version, stock = "org.example.agent-parity", "1.0.0", "parity_film"
    packs = data / "Packs"
    installed = packs / pack_id / version
    file = f"files/{stock}.json"
    profile = json.loads((resources / "profiles" / "kodak_portra_400.json").read_text(encoding="utf-8"))
    profile["info"].update({"stock": stock, "name": "Parity film"})
    save_json(installed / file, profile)
    save_json(installed / "manifest.json", {
        "id": pack_id, "version": version, "app": ">=3.5.0", "kind": "profile",
        "files": [{"path": file}],
    })
    save_json(packs / "index.json", {"schemaVersion": 1, "packs": {
        pack_id: {"active": version, "installed": [{"version": version}]},
    }})
    return stock, {"id": pack_id, "version": version}


def lut_pack(data):
    # Simulate two already-installed repository records in the disposable registry.
    packs = data / "Packs"
    index = json.loads((packs / "index.json").read_bytes())
    pack_id = "org.example.agent-lut"
    records = []
    for version, sample in (("1.0.0", b"1 0 0\n"), ("2.0.0", b"0 0 1\n")):
        target = packs / pack_id / version
        save_json(target / "files/lut.json", {
            "schemaVersion": 1, "kind": "lut", "title": "Test", "input": "srgb", "output": "srgb",
            "domainMin": [0, 0, 0], "domainMax": [1, 1, 1],
        })
        (target / "files/test.cube").write_bytes(b"LUT_3D_SIZE 17\n" + sample * 17**3)
        files = [{"path": f"files/{path.name}", "size": path.stat().st_size,
                  "sha256": hashlib.sha256(path.read_bytes()).hexdigest()} for path in (target / "files").iterdir()]
        manifest = target / "manifest.json"
        save_json(manifest, {
            "schemaVersion": 1, "kind": "lut", "name": "Test LUT", "id": pack_id, "version": version,
            "app": ">=3 <5", "license": "CC0-1.0", "author": {"name": "Tests"}, "files": files,
            "description": "Synthetic LUT fixture.",
            "provenance": {"source": "fixture", "status": "estimated", "method": "fixture"},
        })
        records.append({"version": version, "kind": "lut", "source": {"kind": "repository"},
                        "manifestSha256": hashlib.sha256(manifest.read_bytes()).hexdigest()})
    index["packs"][pack_id] = {"active": "2.0.0", "installed": records}
    save_json(packs / "index.json", index)
    return pack_id


def check_native_lut(data, image, saved_path, cli, native, server):
    pack_id = lut_pack(data)
    raw = json.loads(saved_path.read_bytes())
    raw["processVersion"] = 2
    raw["adjustments"] = {"enabled": True}
    settings = raw["adjustments"]

    def analyze():
        save_json(saved_path, raw)
        reply = server.send("tools/call", {"name": "analyze_image", "arguments": {"path": str(image)}}, True)
        assert not reply["result"]["isError"], reply
        return json.loads(reply["result"]["content"][0]["text"])["analytics"]["checksum"]

    checksums = [analyze()]
    previews, exports = [], []
    for version, strength in (("9.0.0", 0), ("1.0.0", 100), ("2.0.0", 100), ("1.0.0", 37)):
        pin = {"id": pack_id, "version": version, "strength": strength}
        settings["lookLut"] = pin
        checksum = analyze()
        if strength == 0:
            assert checksum == checksums[0]
        else:
            assert checksum not in checksums, (pin, checksum, checksums)
            checksums.append(checksum)
        dest = image.parent / f"look-{version}-{strength}"
        jpeg = Path(f"{dest}.jpg")
        cli(native, "preview", str(image), "-o", str(jpeg))
        previews.append(export_digest(jpeg.read_bytes()))
        result = cli(native, "export", str(image), "--to", str(dest))
        exports.append(export_digest(Path(result["files"][0]).read_bytes()))
    assert len(set(previews)) == len(set(exports)) == 4, (previews, exports)
    print("Native LUT checksums (off, retained, active, retained 37%):", checksums)
    patch = json.dumps({"adjustments": {"exposure": 0.5}})
    cli(native, "edit", str(image), "--patch", patch)
    assert cli(native, "get", str(image))["adjustments"]["lookLut"] == pin
    assert json.loads(saved_path.read_bytes())["packs"]["lut"] == {"id": pack_id, "version": "1.0.0"}
    pin["version"] = "9.0.0"
    save_json(saved_path, raw)
    before = saved_path.read_bytes()
    error = cli(native, "edit", str(image), "--patch", patch, code=2)
    assert "not installed" in str(error) and saved_path.read_bytes() == before, error
    missing = image.parent / "missing.jpg"
    cli(native, "preview", str(image), "-o", str(missing), code=2)
    assert not missing.exists()
    blocked = image.parent / "blocked"
    cli(native, "export", str(image), "--to", str(blocked), code=2)
    assert not blocked.exists() or not list(blocked.iterdir())
    args = {"name": "analyze_image", "arguments": {"path": str(image)}}
    rejected = server.send("tools/call", args, True)
    assert rejected["result"]["isError"] and "not installed" in str(rejected)
    assert saved_path.read_bytes() == before
    pin["version"] = "1.0.0"
    assert analyze() == checksums[-1]
    cli(native, "reset", str(image))
    reset = json.loads(saved_path.read_bytes())
    assert "lookLut" not in reset["adjustments"] and "lut" not in reset.get("packs", {})


def run(exe, reference, host, resources, node, raw=None):
    with tempfile.TemporaryDirectory(prefix="clearroll-agent-ab-") as directory:
        root = Path(directory)
        data = root / "app.clearroll.desktop"
        access = data / "Agents" / "access.json"
        env = dict(os.environ, APPDATA=str(root), XDG_DATA_HOME=str(root),
                   LOCALAPPDATA=str(root / "local"), CLEARROLL_AGENT_APP=str(exe),
                   CLEARROLL_AGENT_HOST=str(host), CLEARROLL_AGENT_RESOURCES=str(resources))
        native = [str(exe), "--agent-native"]
        baseline = [str(node), str(reference)]

        def cli(runtime, command, *args, code=0):
            result = subprocess.run(runtime + [command, *args], env=env, timeout=90,
                                    text=True, encoding="utf-8", capture_output=True)
            assert result.returncode == code, (command, result.returncode, result.stdout, result.stderr)
            return json.loads(result.stdout)

        assert cli(native, "schema", code=2) == cli(baseline, "schema", code=2)
        for command in TOOLS:
            save_json(access, {"enabled": True})
            assert cli(native, command) == cli(baseline, command), command

        stock, stock_pin = stock_pack(data, resources)
        save_json(data / "Export" / "recipes.json", [
            {"id": "tiff-prophoto", "name": "Old TIFF", "tiffCompression": "unexpected"},
            {"id": "custom-png", "format": "png", "bitDepth": 16,
             "naming": {"order": ["date", "invalid"], "tokens": ["date"], "separator": "-"}},
        ])
        image = root / "照片.png"
        png(image)
        pair = root / "半格.spektrapair"
        save_json(pair, {"schemaVersion": 1, "folder": str(root), "left": {"path": str(image)}, "right": None})
        photos = [image, pair]
        if raw:
            source = root / raw.name
            shutil.copyfile(raw, source)
            photos.append(source)
        hashes = {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in photos}
        for path in photos:
            assert cli(native, "info", str(path)) == cli(baseline, "info", str(path)), path
            equal_fields(cli(native, "get", str(path)), cli(baseline, "get", str(path)))
        missing = str(root / "missing.png")
        assert cli(native, "info", missing, code=2) == cli(baseline, "info", missing, code=2)
        assert not list((data / "Sidecars").glob("*.spektra.json"))

        def compare_preview(path, name):
            rendered = []
            for runtime, suffix in ((baseline, "node"), (native, "rust")):
                dest = root / f"{name}-{suffix}.jpg"
                result = cli(runtime, "preview", str(path), "-o", str(dest), "--long-edge", "64")
                assert Path(result["preview"]) == dest
                jpeg = dest.read_bytes()
                assert jpeg[:2] == b"\xff\xd8"
                rendered.append(hashlib.sha256(jpeg).hexdigest())
            assert rendered[0] == rendered[1], (name, rendered)
            return rendered[0]

        def check_raw_compare(path, both):
            args = {"path": str(path), "long_edge": 512}

            def analyze():
                replies = both("tools/call", {"name": "analyze_image", "arguments": args})
                assert all(not r["result"]["isError"] for r in replies), replies
                stats = [json.loads(r["result"]["content"][0]["text"])["analytics"] for r in replies]
                equal_fields(*stats, at="raw/analysis")
                return stats[0]

            original = analyze()
            candidate = {**args, "patch": {"decode": {"temperature": 4700}}, "preview": True}
            replies = both("tools/call", {"name": "compare_preview", "arguments": candidate})
            equal_fields(analyze(), original, at="raw/restored")
            if any(r["result"]["isError"] for r in replies):
                # The generated Bayer DNG has no camera matrix for a custom white balance.
                assert replies[0] == replies[1], replies
                assert "no three-colour XYZ matrix in LibRaw" in replies[0]["result"]["content"][0]["text"], replies
                print("RAW compare refused missing camera matrix and restored original", flush=True)
                return
            contents = [r["result"]["content"] for r in replies]
            reports = [json.loads(c[0]["text"]) for c in contents]
            for report in reports:
                equal_fields(report["baseline"]["analytics"], original, at="raw/baseline")
            equal_fields(*[r["candidate"]["analytics"] for r in reports], at="raw/candidate")
            assert contents[0][1]["data"] == contents[1][1]["data"]
            assert contents[0][1]["mimeType"] == "image/jpeg"
            assert contents[0][2]["mimeType"] == "image/jpeg"
            assert contents[0][2]["data"] == contents[1][2]["data"]
            print("RAW compare checksums:", [reports[0][s]["analytics"]["checksum"]
                                             for s in ("baseline", "candidate")], flush=True)

        def check_masks(saved_path, both):
            original = saved_path.read_bytes()
            fixture = json.loads(original)
            fixture["processVersion"] = 2
            fixture["params"].update(grainActive=False, halationActive=False, glareActive=False)
            # Old documents can omit coordinates. Unknown optical shapes must
            # not replace a valid shape, send unbounded EV or affect a save.
            shape = {"kind": "radial", "id": "center", "radius": 0.4,
                     "components": [{"kind": "radial", "op": "subtract", "radius": 0.1}]}
            local = {"local": [{**shape, "exposure": 1}]}
            optical = {"dodgeBurn": [{"kind": "future", "ev": 1}, {**shape, "ev": 8}]}
            checksums, previews = [], []
            for label, fields in (("off", {}), ("local", local), ("optical", optical),
                                  ("both", {**local, **optical})):
                fixture["adjustments"] = {"enabled": True, **fields}
                save_json(saved_path, fixture)
                before = saved_path.read_bytes()
                args = {"path": str(image), "long_edge": 64}
                replies = both("tools/call", {"name": "analyze_image", "arguments": args})
                assert all(not r["result"]["isError"] for r in replies), replies
                stats = [json.loads(r["result"]["content"][0]["text"])["analytics"] for r in replies]
                equal_fields(*stats, at=f"masks/{label}")
                checksums.append(stats[0]["checksum"])
                previews.append(compare_preview(image, f"masks-{label}"))
                assert saved_path.read_bytes() == before
            assert len(set(checksums)) == len(set(previews)) == 4, (checksums, previews)
            cli(native, "edit", str(image), "--patch", json.dumps({"adjustments": {"exposure": 0.25}}))
            assert json.loads(saved_path.read_bytes())["adjustments"]["dodgeBurn"] == optical["dodgeBurn"]
            saved_path.write_bytes(original)
            print("Mask checksums (off, local, optical, both):", checksums, flush=True)

        def check_retouch(saved_path, both):
            # The donor crosses the blue discontinuity in the synthetic ramp,
            # so even a gradient-domain heal has a measurable effect.
            original = saved_path.read_bytes()
            fixture = json.loads(original)
            fixture.update(processVersion=2, adjustments={"enabled": True})
            fixture["params"].update(grainActive=False, halationActive=False, glareActive=False)
            checksums, previews = [], []
            for mode in ("off", "clone", "heal", "clear"):
                fixture["retouch"] = [] if mode in ("off", "clear") else [{
                    "id": "sample", "mode": mode, "source": [0.6, 0.45], "seed": 17,
                    "strokes": [{"points": [[0.32, 0.46]], "radius": 0.13}],
                }]
                save_json(saved_path, fixture)
                before = saved_path.read_bytes()
                args = {"path": str(image), "long_edge": 64}
                replies = both("tools/call", {"name": "analyze_image", "arguments": args})
                assert all(not r["result"]["isError"] for r in replies), replies
                stats = [json.loads(r["result"]["content"][0]["text"])["analytics"] for r in replies]
                equal_fields(*stats, at=f"retouch/{mode}")
                checksums.append(stats[0]["checksum"])
                if mode != "clear":
                    previews.append(compare_preview(image, f"retouch-{mode}"))
                if mode in ("clone", "heal"):
                    patch = json.dumps({"adjustments": {"exposure": 0.5}})
                    report = cli(native, "compare", str(image), "--patch", patch, "--long-edge", "64")
                    assert report["baseline"]["analytics"]["checksum"] == checksums[-1]
                    assert report["diff"]["changedPixelFraction"] > 0
                assert saved_path.read_bytes() == before
            assert len(set(checksums[:3])) == len(set(previews)) == 3, (checksums, previews)
            assert checksums[-1] == checksums[0], checksums
            saved_path.write_bytes(original)
            print("Retouch checksums (off, clone, heal, clear):", checksums, flush=True)

        with (root / "agent.log").open("w", encoding="utf-8") as log:
            left, right = (Lines(command + ["mcp"], env, log) for command in (baseline, native))
            try:
                def both(method, params=None):
                    a, b = (server.send(method, params, True) for server in (left, right))
                    return a, b

                for method in ("initialize", "ping", "prompts/list"):
                    a, b = both(method)
                    assert a == b, method
                a, b = both("prompts/get", {"name": "edit_photo", "arguments": {"path": "相片.ARW"}})
                assert a == b
                a, b = both("tools/list")
                expected = [tool for tool in a["result"]["tools"] if tool["name"] in MIGRATED]
                assert b["result"]["tools"] == expected
                for name in TOOLS.values():
                    a, b = both("tools/call", {"name": name})
                    assert not a["result"]["isError"] and not b["result"]["isError"], (a, b)
                    a, b = (json.loads(response["result"]["content"][0]["text"]) for response in (a, b))
                    assert a == b, name
                    if name == "list_stocks":
                        assert any(film["id"] == stock for film in b["films"])
                for path in photos:
                    a, b = both("tools/call", {"name": "describe_image", "arguments": {"path": str(path)}})
                    assert not a["result"]["isError"] and not b["result"]["isError"], (a, b)
                    a, b = (json.loads(response["result"]["content"][0]["text"]) for response in (a, b))
                    assert a == b, path
                report = cli(native, "info", str(pair))
                assert report["pair_info"]["left"]["available"]

                sidecar_service = Lines([str(exe), "--agent-files"], env, log)
                try:
                    assert sidecar_service.send("begin")["ok"]
                    saved = sidecar_service.send("sidecar_save", {
                        "path": str(image),
                        "value": {
                            "schemaVersion": 1,
                            "crop": {"x": 0.1, "y": 0.2, "width": 0.7, "height": 0.6},
                            "params": {"filmStock": "kodak_portra_400", "filmSeed": 17, "cameraFilter": "old",
                                       "filmEdge": {"frameSeed": 9},
                                       "lensCharacter": {"sphericalUm": 290, "sharpRadius": 2}},
                            "decode": {"temperature": 5100, "inputColorSpaceOverride": "display-p3"},
                            "adjustments": {"curves": {"rgb": {}, "red": {"points": [
                                {"x": 0, "y": 0.1}, [1, 1],
                            ]}}, "local": [{"kind": "radial", "id": "local-4", "radius": 99}]},
                            "state": {"stale": {}}, "futureOption": {"keep": True},
                        },
                    })
                    assert saved["ok"], saved
                    saved_result = saved["result"]
                    saved_path = Path(saved_result["path"] if isinstance(saved_result, dict) else saved_result)
                finally:
                    sidecar_service.stop()
                raw_sidecar = saved_path.read_bytes()
                check_masks(saved_path, both)
                check_retouch(saved_path, both)
                a, b = both("tools/call", {"name": "get_edit", "arguments": {"path": str(image)}})
                assert not a["result"]["isError"] and not b["result"]["isError"], (a, b)
                a, b = (json.loads(reply["result"]["content"][0]["text"]) for reply in (a, b))
                equal_fields(b, a)
                assert b["geometry"]["crop"]["width"] == 0.7 and b["params"]["autoExposureMethod"] is None
                equal_fields(cli(native, "get", str(image)), cli(baseline, "get", str(image)))
                assert saved_path.read_bytes() == raw_sidecar

                # A slider-only patch must change pixels before saving. Reopening
                # the recipe must reproduce every TypeScript sample, even if
                # an older writer left a stale identity curve in the file.
                fixture = json.loads(raw_sidecar)
                fixture["processVersion"] = 2
                fixture["params"].update(grainActive=False, halationActive=False, glareActive=False)
                fixture["adjustments"] = {}
                save_json(saved_path, fixture)
                sliders = {"shadows": 30, "darks": 80, "lights": -12.5, "highlights": -15}
                patch = json.dumps({"adjustments": {"curves": {"parametric": sliders}}})
                report = cli(native, "compare", str(image), "--patch", patch, "--long-edge", "64")
                assert report["diff"]["changedPixelFraction"] > 0
                cli(native, "edit", str(image), "--patch", patch)
                persisted = json.loads(saved_path.read_bytes())["adjustments"]["curves"]["luma"]["points"]
                assert len(persisted) == 256
                compare_preview(image, "parametric")
                fixture["adjustments"] = {"curves": {"parametric": sliders, "luma": {"points": [[0, 0], [1, 1]]}}}
                save_json(saved_path, fixture)
                for runtime in (baseline, native):
                    curves = cli(runtime, "get", str(image))["adjustments"]["curves"]
                    equal_fields(curves["luma"]["points"], persisted, "parametric")
                saved_path.write_bytes(raw_sidecar)

                # Keep the paired MCP clients' request IDs aligned for subsequent comparisons.
                lut_server = Lines(native + ["mcp"], env, log)
                try:
                    check_native_lut(data, image, saved_path, cli, native, lut_server)
                finally:
                    lut_server.stop()
                saved_path.write_bytes(raw_sidecar)
                complete_pair = root / "双孔.spektrapair"
                save_json(complete_pair, {"schemaVersion": 1, "folder": str(root),
                                         "left": {"path": str(image)}, "right": {"path": str(image)}})
                # A zero seed intentionally gives each stochastic render fresh grain.
                fixture_service = Lines([str(exe), "--agent-files"], env, log)
                try:
                    assert fixture_service.send("begin")["ok"]
                    for path in [complete_pair] + ([source] if raw else []):
                        params = {"filmSeed": 17}
                        if path != complete_pair:
                            params.update(grainActive=False, glareActive=False)
                        reply = fixture_service.send("sidecar_save", {
                            "path": str(path),
                            "value": {"processVersion": 1 if path == complete_pair else 2, "params": params},
                        })
                        assert reply["ok"], reply
                finally:
                    fixture_service.stop()
                compare_preview(image, "legacy")
                compare_preview(complete_pair, "pair")
                if raw:
                    compare_preview(source, "raw")
                    check_raw_compare(source, both)
                pinned = json.loads(raw_sidecar)
                pinned["params"]["filmStock"] = stock
                pinned["packs"] = {"film": stock_pin}
                save_json(saved_path, pinned)
                compare_preview(image, "pinned")
                for target in [image, complete_pair] + ([source] if raw else []):
                    arguments = {"path": str(target), "long_edge": 128}
                    left_result, right_result = both("tools/call", {"name": "analyze_image", "arguments": arguments})
                    analytics = []
                    for reply in (left_result, right_result):
                        assert not reply["result"]["isError"], reply
                        body = json.loads(reply["result"]["content"][0]["text"])
                        assert body["tier"] == "preview" and body["analytics"]["sampleCount"] > 100
                        analytics.append(body["analytics"])
                    equal_fields(*analytics, at=f"analytics/{target.name}")
                    equal_fields(cli(native, "analyze", str(target), "--long-edge", "128")["analytics"], analytics[0])
                before = saved_path.read_bytes()
                patch = {"adjustments": {"saturation": -30, "exposure": 0.8},
                         "geometry": {"crop": {"x": 0.15, "width": 0.6}}}
                arguments = {"path": str(image), "patch": patch, "long_edge": 128, "preview": False}
                a, b = both("tools/call", {"name": "compare_preview", "arguments": arguments})
                results = []
                for reply in (a, b):
                    assert not reply["result"]["isError"], reply
                    body = json.loads(reply["result"]["content"][0]["text"])
                    for name in ("baseline", "candidate"):
                        body[name].pop("timings_ms")
                    results.append(body)
                equal_fields(*results)
                assert results[1]["candidateLeaves"] == [
                    "adjustments.saturation", "adjustments.exposure", "geometry.crop.x", "geometry.crop.width",
                ]
                assert results[1]["baseline"]["analytics"]["checksum"] != results[1]["candidate"]["analytics"]["checksum"]
                patch_file = root / "comparison.json"
                save_json(patch_file, {"adjustments": {"exposure": 0.8}})
                reports = [cli(runtime, "compare", str(image), "--patch", f"@{patch_file}", "--long-edge", "128")
                           for runtime in (baseline, native)]
                for report in reports:
                    for name in ("baseline", "candidate"):
                        report[name].pop("timings_ms")
                    assert report["diff"]["sameDimensions"] and report["diff"]["changedPixelFraction"] > 0.2
                equal_fields(*reports)
                for invalid in ({"params": {"filmFormatMM": 24}}, {"adjustments": {"exposure": 30}},
                                {"adjustments": {"curves": {"red": {"points": [[0, 0], [0, 1]]}}}}):
                    a, b = both("tools/call", {"name": "compare_preview", "arguments": {**arguments, "patch": invalid}})
                    assert a == b and b["result"]["isError"], (a, b)
                assert saved_path.read_bytes() == before
                # Isolate the mixer from all other edits and exercise the PV2 pixel path.
                mixer = json.loads(raw_sidecar)
                mixer["processVersion"] = 2
                mixer["adjustments"]["hsl"] = {"hue": [0, 12.5], "lum": [0] * 7 + [-15]}
                save_json(saved_path, mixer)
                mixer_bytes = saved_path.read_bytes()
                sat = [-100, -70, -40, 28.5, 0, 30, 75, 100]
                hsl_patch = {"adjustments": {"hsl": {"sat": sat}}}
                comparison = {"path": str(image), "long_edge": 128, "preview": False, "patch": hsl_patch}
                checksums = []
                for reply in both("tools/call", {"name": "compare_preview", "arguments": comparison}):
                    assert not reply["result"]["isError"], reply
                    report = json.loads(reply["result"]["content"][0]["text"])
                    assert report["candidateLeaves"] == ["adjustments.hsl.sat"]
                    checksums.append([report[k]["analytics"]["checksum"] for k in ("baseline", "candidate")])
                assert checksums[0] == checksums[1] and checksums[0][0] != checksums[0][1], checksums
                for bad in (sat[:7], sat + [0], sat[:7] + [101], sat[:7] + ["5"]):
                    rejected = {"path": str(image), "preview": False,
                                "patch": {"adjustments": {"exposure": 1, "hsl": {"sat": bad}}}}
                    a, b = both("tools/call", {"name": "edit_image", "arguments": rejected})
                    assert a == b and b["result"]["isError"], (a, b)
                    assert saved_path.read_bytes() == mixer_bytes
                for runtime in (baseline, native):
                    saved_path.write_bytes(mixer_bytes)
                    cli(runtime, "edit", str(image), "--patch", json.dumps(hsl_patch))
                    restored = cli(runtime, "get", str(image))["adjustments"]["hsl"]
                    assert restored == {"sat": sat, "hue": [0, 12.5] + [0] * 6, "lum": [0] * 7 + [-15]}, restored
                print("HSL-only PV2 checksums (baseline, edited):", checksums[0])
                saved_path.write_bytes(before)
                patch_file = root / "edit.json"
                save_json(patch_file, {"adjustments": {"exposure": 0.75}, "params": {"filmStock": stock}})
                style_pins = {kind: {"id": f"org.example.{kind}", "version": "1.2.0"}
                              for kind in ("preset", "border", "watermark", "lut")}
                styled = {**json.loads(raw_sidecar), "border": "custom", "packs": style_pins}
                for operation, arguments in (("edit", ("--patch", f"@{patch_file}")), ("reset", ())):
                    answers, recipes = [], []
                    for runtime in (baseline, native):
                        save_json(saved_path, styled)
                        answers.append(cli(runtime, operation, str(image), *arguments))
                        recipes.append(json.loads(saved_path.read_bytes()))
                    equal_fields(*answers)
                    equal_fields(*recipes, at=f"persisted/{operation}")
                    assert recipes[1]["futureOption"] == {"keep": True}
                    if operation == "edit":
                        assert recipes[1]["packs"] == {**style_pins, "film": stock_pin}
                        assert "lookLut" not in recipes[1]["adjustments"]
                        assert recipes[1]["adjustments"]["exposure"] == 0.75
                    else:
                        assert "packs" not in recipes[1]
                future = json.loads(raw_sidecar)
                future["schemaVersion"] = 999
                save_json(saved_path, future)
                future_bytes = saved_path.read_bytes()
                a, b = both("tools/call", {"name": "edit_image", "arguments": {
                    "path": str(image), "patch": {"adjustments": {"exposure": 0.5}}, "preview": False,
                }})
                assert a == b and a["result"]["isError"], (a, b)
                assert saved_path.read_bytes() == future_bytes
                for operation, flags in (
                    ("process", ()),
                    ("latitude", ()),
                    ("place", ("--highlight", "0", "--shadow", "0")),
                ):
                    answers, recipes = [], []
                    for runtime in (baseline, native):
                        saved_path.write_bytes(raw_sidecar)
                        answers.append(cli(runtime, operation, str(image), *flags))
                        recipes.append(json.loads(saved_path.read_bytes()))
                        if operation == "latitude":
                            assert saved_path.read_bytes() == raw_sidecar
                    equal_fields(*answers, at=operation)
                    equal_fields(*recipes, at=f"persisted/{operation}")
                    if operation == "process":
                        assert recipes[1]["state"] == {"processed": {}}
                        assert isinstance(recipes[1]["solvedEV"], (int, float))
                    if operation == "place":
                        assert answers[1]["fit"]["valid"]
                saved_path.write_bytes(raw_sidecar)
                before_refusal = saved_path.read_bytes()
                args = {"path": str(image), "highlight": 0, "shadow": 6, "preview": False}
                a, b = both("tools/call", {"name": "place_scene", "arguments": args})
                assert a == b and a["result"]["isError"], (a, b)
                assert saved_path.read_bytes() == before_refusal
                with_variants = json.loads(raw_sidecar)
                with_variants["activeVariantId"] = "active"
                with_variants["variants"] = [
                    {"id": "active", "name": "Active", "recipe": {"schemaVersion": 3}},
                    {"id": "other", "name": "Other", "recipe": {"schemaVersion": 3, "noFilm": True}},
                ]
                with_variants["snapshots"] = [{"id": "saved", "variantId": "active",
                                               "createdAt": "2026-12-11T00:00:00Z", "recipe": {"schemaVersion": 3}}]
                save_json(saved_path, with_variants)
                _, revision = both("tools/call", {"name": "get_edit", "arguments": {"path": str(image)}})
                assert not revision["result"]["isError"]
                cli(native, "edit", str(image), "--patch", f"@{patch_file}")
                updated = json.loads(saved_path.read_bytes())
                assert updated["variants"][0]["recipe"]["adjustments"]["exposure"] == 0.75
                assert updated["variants"][1] == with_variants["variants"][1]
                assert updated["snapshots"] == with_variants["snapshots"]
                changes = json.loads((data / "Agents" / "changed.json").read_bytes())
                assert str(image) in changes["paths"]
                saved_path.write_bytes(before)
                a, b = both("tools/call", {"name": "preview_image", "arguments": {"path": str(image), "long_edge": 64}})
                assert not a["result"]["isError"] and not b["result"]["isError"], (a, b)
                assert a["result"]["content"][1] == b["result"]["content"][1]
                for response in (a, b):
                    preview = Path(json.loads(response["result"]["content"][0]["text"])["preview"])
                    assert not preview.exists(), preview
                assert cli(native, "preview", str(image), "-o", str(image), code=2) == cli(
                    baseline, "preview", str(image), "-o", str(image), code=2,
                )
                occupied = root / "pinned-node.jpg"
                original_jpeg = occupied.read_bytes()
                assert cli(native, "preview", str(image), "-o", str(occupied), code=1) == cli(
                    baseline, "preview", str(image), "-o", str(occupied), code=1,
                )
                assert occupied.read_bytes() == original_jpeg
                saved_path.write_bytes(raw_sidecar)

                saved_recipes = data / "Export" / "recipes.json"
                export_fixture = json.loads(raw_sidecar)
                export_fixture["retouch"] = [{
                    "id": "dust", "mode": "fast", "seed": 149, "feather": 0.25,
                    "strokes": [{"points": [[0.45, 0.37]], "radius": 0.06}],
                }]
                # No inpainting models in this profile. Silently rendering the
                # unmodified source used to make both clients appear to agree.
                save_json(saved_path, export_fixture)
                untouched = saved_path.read_bytes()
                for runtime in (baseline, native):
                    dest = root / "missing-model"
                    failure = cli(runtime, "export", str(image), "--to", str(dest), code=1)
                    assert "inpaint-fast" in failure["error"], failure
                    assert not list(dest.glob("*")) and saved_path.read_bytes() == untouched
                export_fixture["retouch"][0]["enabled"] = False
                export_fixture["retouch"].extend([{
                    "id": "sample", "mode": "clone", "source": [0.6, 0.45],
                    "strokes": [{"points": [[0.32, 0.46]], "radius": 0.13}],
                }, {
                    "id": "repair", "mode": "heal", "source": [0.32, 0.46],
                    "strokes": [{"points": [[0.68, 0.55]], "radius": 0.1}],
                }])
                save_json(saved_path, export_fixture)
                export_bytes = saved_path.read_bytes()
                configs = [
                    {"name": "JPEG", "format": "jpeg", "quality": 92, "existing": "addSuffix",
                     "watermark": {"text": "ClearRoll", "opacity": 0.5, "size": 0.18}},
                    {"name": "PNG 16", "format": "png", "bitDepth": 16, "existing": "skip"},
                    {"name": "TIFF", "format": "tiff", "bitDepth": 8,
                     "tiffCompression": "deflate", "embedsPreview": True, "existing": "overwrite"},
                    {"name": "DI", "format": "di", "tiffCompression": "lzw", "existing": "addSuffix"},
                ]
                save_json(saved_recipes, configs)
                for recipe in configs:
                    name = recipe["name"]
                    if name == "DI":
                        # Cineon carries the exposed negative with no print-stage adjustments.
                        clean = json.loads(raw_sidecar)
                        clean.pop("adjustments")
                        save_json(saved_path, clean)
                        export_bytes = saved_path.read_bytes()
                    results = []
                    for runtime, label in ((baseline, "node"), (native, "rust")):
                        dest = root / f"export-{name}-{label}"
                        flags = ("--recipe", name, "--to", str(dest))
                        first = cli(runtime, "export", str(image), *flags)
                        written = Path(first["files"][0])
                        assert written.parent == dest and first["outcome"]["kind"] == "written"
                        payload = written.read_bytes()
                        if name == "PNG 16":
                            assert payload[24:26] == bytes([16, 2])
                        second = cli(runtime, "export", str(image), *flags)
                        if recipe["existing"] == "skip":
                            assert second["outcome"]["kind"] == "skipped" and not second["files"]
                        else:
                            next_file = Path(second["files"][0])
                            assert (next_file == written) == (recipe["existing"] == "overwrite")
                        first["files"] = [written.name]
                        first["outcome"]["path"] = written.name
                        if isinstance(first.get("export"), dict):
                            first["export"]["path"] = written.name
                        results.append((first, export_digest(payload)))
                    equal_fields(*[item[0] for item in results], at=f"export/{name}")
                    assert results[0][1] == results[1][1], (name, results)
                    assert saved_path.read_bytes() == export_bytes
                    if name == "PNG 16":
                        # Two identical exports could both have ignored the stack.
                        save_json(saved_path, {**export_fixture, "retouch": []})
                        dest = root / "without-retouch"
                        control = cli(native, "export", str(image), "--recipe", name, "--to", str(dest))
                        unedited = Path(control["files"][0]).read_bytes()
                        assert export_digest(unedited) != results[1][1]
                        saved_path.write_bytes(export_bytes)
                    if name == "DI":
                        # An unavailable print look must neither affect the PV1 negative
                        # nor mask the engine's existing PV2 Cineon refusal.
                        clean["adjustments"] = {"enabled": True, "lookLut": {
                            "id": "org.example.agent-lut", "version": "9.0.0", "strength": 100,
                        }}
                        save_json(saved_path, clean)
                        flags = ("--recipe", name, "--to", str(root / "di-look"))
                        negative = cli(native, "export", str(image), *flags)
                        assert export_digest(Path(negative["files"][0]).read_bytes()) == results[1][1]
                        clean["processVersion"] = 2
                        save_json(saved_path, clean)
                        unsupported = cli(native, "export", str(image), *flags, code=1)
                        assert "encoded Digital Intermediate" in unsupported["error"], unsupported
                        saved_path.write_bytes(export_bytes)
                failure = cli(native, "export", str(image), "--recipe", "Missing", code=2)
                assert failure == cli(baseline, "export", str(image), "--recipe", "Missing", code=2)
                protected = dict(configs[1], name="Protect source", bitDepth=8, existing="overwrite")
                save_json(saved_recipes, [protected])
                denied = cli(native, "export", str(image), "--to", str(root), code=2)
                assert "source photograph" in denied["error"]
                saved_path.write_bytes(raw_sidecar)

                lease = Lines([str(exe), "--agent-files"], env, log)
                try:
                    assert lease.send("begin")["ok"]
                    a, b = both("tools/call", {"name": "list_stocks"})
                    assert a == b and a["result"]["isError"]
                finally:
                    lease.stop()
                save_json(access, {"enabled": False})
                a, b = both("tools/call", {"name": "list_stocks"})
                assert a == b and a["result"]["isError"]
            finally:
                left.stop()
                right.stop()
        assert all(hashlib.sha256(path.read_bytes()).hexdigest() == digest for path, digest in hashes.items())
        print(f"Rust/Node parity: {len(MIGRATED)} CLI/MCP tools, {len(photos)} read fixtures, "
              "JPEG bytes, pixel statistics, L1 pins, legacy recipes and sidecars, workspace lease, "
              "live revocation and source protection PASS")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("exe", "reference", "host", "resources", "node"):
        parser.add_argument(f"--{option}", type=lambda path: Path(path).resolve(), required=True)
    parser.add_argument("--raw", type=lambda path: Path(path).resolve())
    run(**vars(parser.parse_args()))
