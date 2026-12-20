"""Standalone cache unit tests. Copy only this Rust module into a disposable crate."""

import argparse
import os
import shutil
import subprocess
import tempfile
from pathlib import Path


def run(offline):
    with tempfile.TemporaryDirectory(prefix="wire-") as folder:
        crate = Path(folder)
        shutil.copyfile(Path(__file__).with_name("mask_wire.rs"), crate / "lib.rs")
        (crate / "Cargo.toml").write_text(
            """[package]
name = "mask-wire-unit"
version = "0.0.0"
edition = "2024"
publish = false

[lib]
path = "lib.rs"

[dependencies]
serde_json = {version="=1.0.157",features=["preserve_order","float_roundtrip"]}
""",
            encoding="utf8",
        )
        subprocess.run(
            ["cargo", "test", "--lib", "-j", "2", *(["--offline"] if offline else [])],
            cwd=crate,
            env=dict(os.environ, CARGO_TARGET_DIR=str(crate / "target")),
            timeout=240,
            check=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true")
    run(parser.parse_args().offline)
