"""Exercise installed and disabled fast-retouch packs in one native MCP session."""
import argparse
import hashlib
import json
import os
import tempfile
from pathlib import Path

from smoke import Lines, png


def test_model():
    # Minimal ONNX graph: subtract a broadcast mask from RGB. This proves
    # dispatch and pixel changes, without shipping weights or judging quality.
    def varint(n):
        return bytes([n]) if n < 128 else bytes([128 | (n & 127)]) + varint(n >> 7)

    def msg(field, data):
        return bytes([field << 3 | 2]) + varint(len(data)) + data

    def tensor(name, channels):
        shape = b"".join(msg(1, b"\x08" + varint(n)) for n in (1, channels, 512, 512))
        return msg(1, name) + msg(2, msg(1, b"\x08\x01" + msg(2, shape)))

    node = msg(1, b"image") + msg(1, b"mask") + msg(2, b"output") + msg(4, b"Sub")
    graph = (msg(1, node) + msg(2, b"fixture") + msg(11, tensor(b"image", 3))
             + msg(11, tensor(b"mask", 1)) + msg(12, tensor(b"output", 3)))
    return b"\x08\x08" + msg(7, graph) + msg(8, b"\x10\x0d")


def save(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj), encoding="utf-8")


def install(packs):
    key, version = "org.example.retouch-probe", "1.0.0"
    pack = packs / key / version
    save(pack / "files/model.json", {"task": "inpaint-fast", "file": "test.onnx", "inputSize": 512})
    (pack / "files/test.onnx").write_bytes(test_model())
    files = [{"path": "files/" + f.name, "size": f.stat().st_size,
              "sha256": hashlib.sha256(f.read_bytes()).hexdigest()} for f in (pack / "files").iterdir()]
    manifest = pack / "manifest.json"
    save(manifest, {"schemaVersion": 1, "kind": "model", "id": key, "version": version,
                    "app": ">=3 <5", "name": "Test brush", "license": "CC0-1.0",
                    "author": {"name": "Tests"}, "description": "Synthetic retouch model.",
                    "provenance": {"source": "fixture", "status": "estimated", "method": "fixture"},
                    "files": files})
    entry = {"active": version, "installed": [{"version": version, "kind": "model",
             "manifestSha256": hashlib.sha256(manifest.read_bytes()).hexdigest()}]}
    save(packs / "index.json", {"schemaVersion": 1, "packs": {key: entry}})


def run(root, exe, host, resources):
    data = root / "app.clearroll.desktop"
    env = dict(os.environ, APPDATA=str(root), LOCALAPPDATA=str(root / "local"), XDG_DATA_HOME=str(root),
               CLEARROLL_AGENT_HOST=str(host), CLEARROLL_AGENT_RESOURCES=str(resources), CLEARROLL_ORT_EP="cpu")
    image = root / "fixture.png"
    png(image)
    save(data / "Agents/access.json", {"enabled": True})
    with (root / "agent.log").open("w", encoding="utf-8") as log:
        files = Lines([str(exe), "--agent-files"], env, log)
        try:
            assert files.send("begin")["ok"]
            saved = files.send("sidecar_save", {"path": str(image), "value": {
                "processVersion": 2, "params": {"filmSeed": 17, "glareActive": False, "grainActive": False},
            }})
            assert saved["ok"], saved
            path = Path(saved["result"])
        finally:
            files.stop()

        server = Lines([str(exe), "--agent-native", "mcp"], env, log)

        def analyze():
            return server.send("tools/call", {"name": "analyze_image", "arguments": {
                "path": str(image), "long_edge": 64}}, True)["result"]

        def checksum(reply):
            assert not reply["isError"], reply
            return json.loads(reply["content"][0]["text"])["analytics"]["checksum"]

        try:
            before = checksum(analyze())
            raw = json.loads(path.read_bytes())
            raw["retouch"] = [{"id": "remove", "mode": "fast", "strokes": [
                {"points": [[0.5, 0.5]], "radius": 0.15}]}]
            save(path, raw)
            original = path.read_bytes()
            install(data / "Packs")
            after = checksum(analyze())
            assert before != after, (before, after)
            save(data / "Packs/index.json", {"schemaVersion": 1, "packs": {}})
            missing = analyze()
            assert missing["isError"] and "inpaint-fast" in str(missing), missing
            assert path.read_bytes() == original
            print(f"Fast retouch: {before} -> {after}, pack removal rejected, sidecar intact")
        finally:
            server.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("exe", "host", "resources"):
        parser.add_argument(f"--{option}", type=lambda p: Path(p).resolve(), required=True)
    with tempfile.TemporaryDirectory(prefix="clearroll-retouch-model-") as directory:
        run(Path(directory), **vars(parser.parse_args()))
