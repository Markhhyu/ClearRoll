"""Build the three research-only RPC adapters against the original Rust sources."""

import os
import subprocess
import sys
from pathlib import Path

from queue_sources import REVS, check, git, isolated, new_root, oid, store

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from replay import VERSIONS, compile_arms


def protocol():
    for arm, stamp in (
        ("M", "08292c402722726e20068eb13dce347d286fc9b2"),
        ("R", "fe207b9413690397d2c46399663bab4d308229f5"),
    ):
        commit = REVS[arm][0]
        check(
            VERSIONS[arm][0] == commit and oid(commit + ":desktop/src-tauri/src/lib.rs") == stamp,
            "command snapshot",
        )
        source = git("cat-file", "blob", stamp).decode()
        bridge = git("cat-file", "blob", commit + ":desktop/src/platform/tauri.ts").decode()
        check(
            ("withToken: true" in bridge) == (arm == "R")
            and ("with_token: Option<bool>" in source) == (arm == "R"),
            "optional token support",
        )
        check(("with_token.unwrap_or(false)" in source) == (arm == "R"), "default string")
        check(('json!({"path": path, "token": saved.token})' in source) == (arm == "R"), "object format")
        check("state.workspace.save(" in source and "'sidecar_save'" in bridge, "save API")


def build(out):
    protocol()
    root = new_root(out)
    env = isolated(root)
    # Keep inherited Git config entries intact, including intentional empty values.
    for key in tuple(os.environ):
        if key not in env:
            del os.environ[key]
    for key, value in env.items():
        if os.environ.get(key) != value:
            os.environ[key] = value
    store(
        root / "versions.json",
        {
            tool: subprocess.check_output([tool, "--version"], timeout=20).decode().strip()
            for tool in ("rustc", "cargo", "node")
        },
    )
    compile_arms(root, queue=True)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("one unused build directory required")
    build(sys.argv[1])
