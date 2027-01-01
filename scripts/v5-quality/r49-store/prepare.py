"""Build only the current workspace adapter and the host file primitive, offline."""
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
STUDY = ROOT / "scripts/workspace-study"
sys.path.insert(0, str(STUDY))
from replay import SPEC, packages, subset, write


def main(out):
    out.mkdir()
    src = out / "src"
    src.mkdir()
    native = ROOT / "desktop/src-tauri"
    files = subset({k: (native / k).read_bytes() for k in ("src/files.rs", "src/agent_files.rs")})
    files["workspace.rs"] = (native / "src/workspace.rs").read_bytes()
    files["main.rs"] = (STUDY / "queue/queue_driver.rs").read_bytes()
    for name, body in files.items():
        write(src / name, body)
    write(out / "Cargo.toml", SPEC)
    lock = (native / "Cargo.lock").read_bytes()
    write(out / "Cargo.lock", lock)
    env = dict(os.environ, CARGO_NET_OFFLINE="true", CARGO_TARGET_DIR=str(out / "target"),
               CARGO_INCREMENTAL="0", CARGO_PROFILE_DEV_DEBUG="0",
               TEMP=str(out), TMP=str(out), TMPDIR=str(out))
    for key in ("RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS", "RUSTC_WRAPPER", "RUSTC_WORKSPACE_WRAPPER"):
        env.pop(key, None)

    def run(*args):
        subprocess.run(args, cwd=out, env=env, check=True, timeout=90, stdout=subprocess.DEVNULL)

    run("cargo", "metadata", "--offline", "--format-version", "1")
    if not packages((out / "Cargo.lock").read_bytes()) <= packages(lock):
        raise ValueError("dependency drift")
    run("cargo", "build", "--locked", "--offline", "-j", "2", "--features", "research")
    host = ROOT / "engine/host"
    extra = ["-lshell32"] if os.name == "nt" else []
    run("g++", "-std=c++20", "-pthread", "-I", host, host / "platform.cpp", HERE / "publish.cpp",
        "-o", "publish", *extra)


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
