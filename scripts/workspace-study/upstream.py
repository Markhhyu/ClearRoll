"""Optional checks of the snapshots' original Rust tests in three fresh directories."""

import os
import re
import subprocess
import sys
from pathlib import Path

from replay import COMMON, HERE, LOCK, SPEC, VERSIONS, digest, packages, require, source, subset, write


def supplement(agent):
    start = agent.index(b"pub(crate) fn save_agent_sidecar(")
    return (
        b"#[cfg(test)] use crate::files::{self,SidecarStore};\n"
        b"#[cfg(test)] use std::path::PathBuf;\n"
        b"#[cfg(test)] use serde_json::{json,Value};\n#[cfg(test)]\n"
        + agent[start : agent.index(b"\n}", start) + 2]
        + b"\n"
    )


def native(root, arm, rev, identity, dependencies):
    tree = root / arm
    tree.mkdir()
    src = tree / "src"
    src.mkdir()
    env = dict(
        os.environ,
        CARGO_NET_OFFLINE="true",
        CARGO_TARGET_DIR=str(tree / "target"),
        CARGO_INCREMENTAL="0",
        CARGO_PROFILE_DEV_DEBUG="0",
    )
    for key in ("RUSTC_WRAPPER", "RUSTC_WORKSPACE_WRAPPER", "RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS"):
        env.pop(key, None)
    # Historical tests release mock workspaces under std::env::temp_dir().
    # Give every suite its own brand new directory and serialize those tests.
    for key in (
        "TMP",
        "TEMP",
        "TMPDIR",
        "APPDATA",
        "LOCALAPPDATA",
        "CLEARROLL_TEST_DATA_DIR",
        "WEBVIEW2_USER_DATA_FOLDER",
    ):
        dest = tree / key
        dest.mkdir()
        env[key] = str(dest)
    shared = {k: source(rev, k, v) for k, v in COMMON.items()}
    files = subset(shared)
    files["agent_files.rs"] += supplement(shared["src/agent_files.rs"])
    files["workspace.rs"] = source(rev, "src/workspace.rs", identity)
    files["main.rs"] = (HERE / "driver.rs").read_bytes()
    for name, raw in files.items():
        write(src / name, raw)
    write(tree / "Cargo.toml", SPEC)
    original = source(VERSIONS["M"][0], "Cargo.lock", LOCK)
    write(tree / "Cargo.lock", original)
    subprocess.run(
        ["cargo", "metadata", "--offline", "--format-version", "1"],
        env=env,
        cwd=tree,
        stdout=subprocess.DEVNULL,
        check=True,
        timeout=120,
    )
    lock = (tree / "Cargo.lock").read_bytes()
    require(packages(lock) and packages(lock) <= packages(original), "unexpected dependency")
    require(dependencies is None or dependencies == digest(lock), "dependency drift")
    flags = {"M": [], "D": ["--features", "reader"], "R": ["--features", "research"]}[arm]
    result = None
    for verb, args in (
        (
            "clippy",
            [
                "--all-targets",
                "--",
                "-D",
                "clippy::correctness",
                "-D",
                "clippy::suspicious",
                "-D",
                "clippy::perf",
            ],
        ),
        ("test", ["--", "--test-threads=1"]),
    ):
        cmd = ["cargo", verb, "--offline", "--locked", "-j", "2", *flags, *args]
        result = subprocess.run(cmd, cwd=tree, env=env, capture_output=True, timeout=240, check=False)
        write(tree / (verb + ".out"), result.stdout)
        write(tree / (verb + ".err"), result.stderr)
        print(arm, verb, result.returncode, flush=True)
        result.check_returncode()
    require(result is not None, "missing run")
    counts = re.findall(
        rb"^test result: ok\. (\d+) passed; 0 failed; 0 ignored; 0 measured; 0 filtered out;",
        result.stdout,
        re.MULTILINE,
    )
    require(counts == [{"M": b"5", "D": b"6", "R": b"9"}[arm]], "unexpected upstream suite")
    require(all((src / name).read_bytes() == raw for name, raw in files.items()), "sources changed")
    print(arm, int(counts[0]), "native tests passed")
    return digest(lock)


def main(args):
    require(len(args) == 1, "one new output directory required")
    out = Path(args[0]).resolve()
    repo = Path(
        subprocess.check_output(["git", "rev-parse", "--show-toplevel"], timeout=10).decode().strip()
    ).resolve()
    require(not out.is_relative_to(repo) and not out.is_relative_to(HERE), "external output only")
    out.mkdir()
    dependencies = None
    for arm, (rev, identity) in VERSIONS.items():
        dependencies = native(out, arm, rev, identity, dependencies)


if __name__ == "__main__":
    main(sys.argv[1:])
