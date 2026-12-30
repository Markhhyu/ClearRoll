"""Build the pinned Rust storage subset offline, then run only synthetic cases."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from PIL import Image

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "workspace-study"))
from replay import packages, subset  # noqa: E402

MANIFEST = b"""[package]
name = "workspace-check"
version = "0.1.0"
edition = "2024"
publish = false
[dependencies]
serde = { version = "1", features = ["derive"] }
serde_json = { version = "1", features = ["preserve_order", "float_roundtrip"] }
sha2 = "0.11"
[workspace]
"""


def build(scratch):
    if not scratch.is_absolute():
        raise ValueError("Supply an existing absolute scratch directory outside the repo")
    scratch = scratch.resolve(strict=True)
    if scratch.is_relative_to(REPO) or not scratch.is_dir():
        raise ValueError("Use a separate local directory")
    base = Path(tempfile.mkdtemp(dir=scratch, prefix="writer-native-"))
    env = dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1",
               GIT_OPTIONAL_LOCKS="0", CARGO_NET_OFFLINE="true", CARGO_INCREMENTAL="0",
               CARGO_TARGET_DIR=str(base / "target"), CARGO_PROFILE_DEV_DEBUG="0")
    for key in ("TEMP", "TMP", "TMPDIR", "APPDATA", "LOCALAPPDATA", "CLEARROLL_TEST_DATA_DIR",
                "WEBVIEW2_USER_DATA_FOLDER"):
        (base / key).mkdir()
        env[key] = str(base / key)
    for key in ("RUSTC_WRAPPER", "RUSTC_WORKSPACE_WRAPPER", "RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS"):
        env.pop(key, None)
    rev = re.search(r"export const product = '([a-f0-9]{40})';",
                    (HERE / "print_style.mjs").read_text(encoding="utf-8"))[1]

    def source(path):
        return subprocess.check_output(["git", "show", rev + ":desktop/src-tauri/" + path],
                                       cwd=REPO, env=env, timeout=15)

    src = base / "src"
    src.mkdir()
    parts = subset({key: source(key) for key in ["src/files.rs", "src/agent_files.rs"]})
    for key, raw in parts.items():
        (src / key).write_bytes(raw)
    # Retain the original methods, excluding pair saving and unrelated test modules.
    workspace = source("src/workspace.rs")
    left = workspace.index(b"    // The two files still have separate writes")
    right = workspace.index(b"    pub fn save(&self, store:", left)
    end = workspace.index(b"#[cfg(test)] mod receipts;", right)
    (src / "workspace.rs").write_bytes(workspace[:left] + workspace[right:end])
    (src / "source_revision.rs").write_bytes(source("src/source_revision.rs"))
    (src / "main.rs").write_bytes((HERE / "writer_native.rs").read_bytes())
    (base / "Cargo.toml").write_bytes(MANIFEST)
    lock = source("Cargo.lock")
    (base / "Cargo.lock").write_bytes(lock)

    def cargo(command, *args):
        subprocess.run(["cargo", command, "--offline", *args], cwd=base, env=env,
                       timeout=150, check=True, stdout=subprocess.DEVNULL)

    cargo("metadata", "--format-version", "1")
    deps = packages((base / "Cargo.lock").read_bytes())
    if not deps or not deps <= packages(lock):
        raise ValueError("Dependency drift")
    cargo("clippy", "--locked", "-j", "2", "--", "-D", "clippy::correctness")
    cargo("test", "--locked", "-j", "2")
    cargo("build", "--locked", "-j", "2")
    for i, name in enumerate("ABC"):
        Image.new("RGB", (64, 48), (i * 50, 120, 90)).save(base / (name + ".png"))
    return base, env


def run(scratch, recovery=False):
    base, env = build(scratch)
    script = "recovery_native.mjs" if recovery else "writer_native.mjs"
    subprocess.run(["node", str(HERE / script), str(base)], cwd=REPO,
                   env=env, check=True, timeout=240)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[2] == "--exit":
        root, environment = build(Path(sys.argv[1]))
        subprocess.run(["node", str(HERE / "exit_native.mjs"), str(root)], cwd=REPO,
                       env=environment, check=True, timeout=240)
    elif len(sys.argv) == 2 or (len(sys.argv) == 3 and sys.argv[2] == "--recovery"):
        run(Path(sys.argv[1]), len(sys.argv) == 3)
    else:
        raise SystemExit("Supply a local scratch directory and optionally --recovery or --exit")
