"""Exercise actual framing.rs encode plus the isolated candidate without Tauri."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def run():
    with tempfile.TemporaryDirectory(prefix="pipe-unit-") as temp:
        folder = Path(temp)
        src = (HERE.parents[3] / "desktop/src-tauri/src/framing.rs").read_text(encoding="utf8")
        encode = src[src.index("pub fn encode(") : src.index("/// Split one")]
        (folder / "lib.rs").write_text(
            "mod framing { use serde_json::Value;\n"
            + encode
            + "}\n"
            + (HERE / "pipe_frame.rs").read_text(encoding="utf8")
            + (HERE / "pipe_tests.rs").read_text(encoding="utf8"),
            encoding="utf8",
        )
        (folder / "Cargo.toml").write_text(
            """[package]
name="pipe-unit"
version="0.0.0"
edition="2024"
[lib]
path="lib.rs"
[dependencies]
serde_json={version="=1.0.157",features=["preserve_order","float_roundtrip"]}
""",
            encoding="utf8",
        )
        subprocess.run(
            [
                "cargo",
                "test",
                "--lib",
                "-j",
                "2",
                *(["--offline"] if "--offline" in sys.argv else []),
                "--",
                "--nocapture",
            ],
            cwd=folder,
            env=dict(os.environ, CARGO_TARGET_DIR=str(folder / "target")),
            timeout=240,
            check=True,
        )


if __name__ == "__main__":
    run()
