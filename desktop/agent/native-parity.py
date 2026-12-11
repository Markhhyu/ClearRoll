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
MIGRATED = {*TOOLS.values(), "describe_image"}


def save_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def stock_pack(data):
    pack_id, version, stock = "org.example.agent-parity", "1.0.0", "parity_film"
    packs = data / "Packs"
    installed = packs / pack_id / version
    file = f"files/{stock}.json"
    save_json(installed / file, {"info": {"stock": stock, "name": "Parity film", "stage": "filming"}})
    save_json(installed / "manifest.json", {
        "id": pack_id, "version": version, "app": ">=3.5.0", "kind": "profile",
        "files": [{"path": file}],
    })
    save_json(packs / "index.json", {"schemaVersion": 1, "packs": {
        pack_id: {"active": version, "installed": [{"version": version}]},
    }})
    return stock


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

        stock = stock_pack(data)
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
        missing = str(root / "missing.png")
        assert cli(native, "info", missing, code=2) == cli(baseline, "info", missing, code=2)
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
        assert not list((data / "Sidecars").glob("*.spektra.json"))
        print(f"Rust/Node parity: 4 CLI/MCP tools, {len(photos)} input fixtures, "
              "active L1 stock, legacy recipes, cross-process exclusion, live revocation and source protection PASS")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("exe", "reference", "host", "resources", "node"):
        parser.add_argument(f"--{option}", type=lambda path: Path(path).resolve(), required=True)
    parser.add_argument("--raw", type=lambda path: Path(path).resolve())
    run(**vars(parser.parse_args()))
