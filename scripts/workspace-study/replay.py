"""Offline three-snapshot workspace study. The only input is this Git history."""

import hashlib
import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
VERSIONS = {
    "M": ("824f5f5e1537ef818a9e60650aadca6e0f5cb97d", "452b20327c7d7c0ff9348dc357ad29a3b09b6ba2"),
    "D": ("00bbdf096b9d591c4b01a70fd8af6567d76daf72", "9bc40c04273b626adc33815e4dc9b3ca0d219b64"),
    "R": ("bf752a2a407efa16afccb9c87e8f035914b25e37", "85f57d51ede4d5739796778275591f95333b9ad4"),
}
COMMON = {
    "src/files.rs": "c2ab0c0a01601b13f94a4c15276bfbdd0146580b",
    "src/agent_files.rs": "9ffaf844adca421fc0ab5a0bdf0e2b05fe7f4527",
}
LOCK = "a6978a332db966f91b0608c81ece013ccbed1093"
SPEC = b"""[package]
name = "workspace-check"
version = "0.1.0"
edition = "2024"
publish = false
[features]
reader = []
research = ["reader"]
[dependencies]
serde_json = { version = "=1.0.157", features = ["preserve_order","float_roundtrip"] }
sha2 = "=0.11.3"
[workspace]
"""


def require(value, reason):
    if not value:
        raise ValueError(reason)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def write(path, data):
    with path.open("xb") as f:
        f.write(data)


def record(path, data):
    write(path, json.dumps(data, sort_keys=True, allow_nan=False, indent=2).encode() + b"\n")


def source(rev, file, expected):
    raw = subprocess.check_output(
        ["git", "cat-file", "blob", rev + ":desktop/src-tauri/" + file], timeout=20
    )
    identity = hashlib.sha1(b"blob %d\0" % len(raw) + raw, usedforsecurity=False).hexdigest()
    require(identity == expected, "source identity")
    return raw


def packages(raw):
    return {
        (entry["name"], entry["version"], entry["source"], entry["checksum"])
        for entry in tomllib.loads(raw.decode())["package"]
        if "source" in entry
    }


def subset(shared):
    original = shared["src/files.rs"]
    left = original.index(b"pub fn standardized(")
    end = original.index(b"/// A plan is text", left)
    start = original.index(b"pub struct SidecarStore", end)
    stop = original.index(b"#[cfg(test)]", start)
    files = (
        b"use std::{fs,path::{Path,PathBuf}};\nuse sha2::{Digest,Sha256};\nuse serde_json::{json,Value};\n"
    )
    files += original[left:end] + original[start:stop]
    locks = shared["src/agent_files.rs"]
    at = locks.index(b"pub fn acquire(")
    acquire = (
        b"use std::{fs::{self,File,OpenOptions},path::Path};\n"
        + locks[at : locks.index(b"\n}", at) + 2]
        + b"\n"
    )
    return {"files.rs": files, "agent_files.rs": acquire}


def signature(paths):
    return {p.name: digest(p.read_bytes()) for p in paths}


def compile_arms(out, *, queue=False):
    # No building in the product tree, no Tauri, no network, and no editable production module.
    shared = {key: source(VERSIONS["M"][0], key, value) for key, value in COMMON.items()}
    common = subset(shared)
    driver = HERE / "queue" / "queue_driver.rs" if queue else HERE / "driver.rs"
    common["main.rs"] = driver.read_bytes()
    original_lock = source(VERSIONS["M"][0], "Cargo.lock", LOCK)
    builds = {}
    for arm, (commit, identity) in VERSIONS.items():
        root = out / arm
        src = root / "src"
        src.mkdir(parents=True)
        for name, value in COMMON.items():
            require(shared[name] == source(commit, name, value), "mismatched storage implementation")
        for name, raw in common.items():
            write(src / name, raw)
        write(src / "workspace.rs", source(commit, "src/workspace.rs", identity))
        write(root / "Cargo.toml", SPEC)
        write(root / "Cargo.lock", original_lock)
        state = signature(list(src.iterdir()) + [root / "Cargo.toml"])
        env = dict(
            os.environ,
            CARGO_NET_OFFLINE="true",
            CARGO_TARGET_DIR=str(root / "target"),
            CARGO_INCREMENTAL="0",
            CARGO_PROFILE_DEV_DEBUG="0",
        )
        for key in ("RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS", "RUSTC_WRAPPER", "RUSTC_WORKSPACE_WRAPPER"):
            env.pop(key, None)
        # Let Cargo remove unused packages from M's lock without fetching. Verify
        # every remaining registry version and checksum before compiling.
        argv = ["cargo", "metadata", "--offline", "--format-version", "1"]
        subprocess.run(argv, env=env, cwd=root, check=True, timeout=120, stdout=subprocess.DEVNULL)
        ready = (root / "Cargo.lock").read_bytes()
        require(packages(ready) and packages(ready) <= packages(original_lock), "unregistered dependency")
        if builds:
            require(digest(ready) == builds["M"]["dependencies"], "different dependencies")
        flags = {"M": [], "D": ["--features", "reader"], "R": ["--features", "research"]}[arm]
        cmd = ["cargo", "build", "--offline", "--locked", "-j", "2", *flags]
        subprocess.run(cmd, env=env, cwd=root, check=True, timeout=300)
        exe = root / "target/debug" / ("workspace-check.exe" if os.name == "nt" else "workspace-check")
        require(not exe.is_symlink() and exe.resolve().is_relative_to(root), "build escaped")
        require(state == signature(list(src.iterdir()) + [root / "Cargo.toml"]), "source drift")
        builds[arm] = {
            "commit": commit,
            "blob": identity,
            "sources": state,
            "dependencies": digest(ready),
            "binary": digest(exe.read_bytes()),
        }
        print("built", arm, identity, flush=True)
    require(len({a["binary"] for a in builds.values()}) == 3, "aliased programs")
    record(out / "builds.json", builds)
    return builds


# Each nonempty cell is the expected sequence of outcomes followed by the
# final on-disk edit id. Zero means absent. Portrait operations have no save.
PLAN = (
    ("return", "WWC1", "WWW3", "WWW3"),
    ("switch", "WWC1", "WWW3", "WWW3"),
    ("return-and-retired", "WWCC1", "WWCW3", "WWCW3"),
    ("competing", "WW5", "WC2", "WC2"),
    ("same-value", "WW5", "WC1", "WC1"),
    ("background-read", "WWW3", "WWW3", "WWW3"),
    ("same-writer-return", "WWW2", "WWW2", "WWW2"),
    ("same-writer-delay", "WWW2", "WWW2", "WWW2"),
    ("external", "CWW3", "CWW3", "CWW3"),
    ("external-return", "W5", "W5", "W5"),
    ("deleted", "C0", "C0", "C0"),
    ("second-bare", "WW2", "WW2", "WC1"),
    ("creation-chain", "WWW3", "WWW3", "WWW3"),
    ("other-new", "WW5", "WS2", "WS2"),
    ("other-new-bare", "WW5", "WW5", "WC2"),
    ("other-existing", "C1", "S1", "S1"),
    ("malformed-marker", "I1", "I1", "I1"),
    ("invalid-number", None, "I1", "I1"),
    ("portrait-plain", "1", "1", "1"),
    ("portrait", "4", "4", "4"),
    ("object-no-id", "W5", "I1", "I1"),
    ("object-before", "WW3", "WW3", "IW3"),
    ("object-after", "WWW3", "WWW3", "WIW3"),
    ("process-no-id", "W5", "I1", "I1"),
    ("process-before", "WW3", "WW3", "IW3"),
    ("process-after", "WWW3", "WWW3", "WIW3"),
)


def expected(arm, phase):
    require(arm in VERSIONS and phase in ("first", "second"), "unknown receipt")
    index = ("M", "D", "R").index(arm) + 1
    return [
        {"case": row[0], "saves": row[index][:-1], "end": int(row[index][-1]), "lease_released": True}
        for row in PLAN
        if row[index] and row[0].startswith("process-") == (phase == "second")
    ]


def fields(pairs):
    require(len(pairs) == len(dict(pairs)), "duplicate key")
    return dict(pairs)


def verify(lines, arm, phase):
    batch = [json.loads(line, object_pairs_hook=fields) for line in lines.decode().splitlines()]
    require(len(batch) > 1, "empty receipt")
    final = batch.pop()
    require(
        type(final) is dict
        and set(final) == {"complete", "phase", "pid"}
        and final["complete"] == arm
        and final["phase"] == phase
        and type(final["pid"]) is int
        and final["pid"] > 0,
        "receipt identity",
    )
    require(
        batch == expected(arm, phase)
        and all(type(row["end"]) is int and row["lease_released"] is True for row in batch),
        "case, order, outcome, edit or lease mismatch",
    )
    return final, batch


def run(out, builds):
    groups = {}
    for arm, identity in builds.items():
        work = out / ("core-check-" + arm)
        work.mkdir()
        exe = out / arm / "target/debug" / ("workspace-check.exe" if os.name == "nt" else "workspace-check")
        rows = {}
        receipts = []
        for phase in ("first", "second"):
            require(digest(exe.read_bytes()) == identity["binary"], "stale executable")
            p = subprocess.run(
                [exe, phase],
                stdin=subprocess.DEVNULL,
                cwd=work,
                capture_output=True,
                timeout=45,
                check=False,
            )
            write(out / (arm + "-" + phase + ".out"), p.stdout)
            write(out / (arm + "-" + phase + ".err"), p.stderr)
            if p.returncode != 0 or p.stderr:
                print(
                    "rejected",
                    arm,
                    phase,
                    p.returncode,
                    p.stdout.decode()[-250:],
                    p.stderr.decode(errors="replace")[-490:],
                )
                raise ValueError("workspace process failure")
            complete, batch = verify(p.stdout, arm, phase)
            receipts.append(complete)
            for row in batch:
                require(row["case"] not in rows and row["lease_released"] is True, "missing or duplicate")
                rows[row["case"]] = [row["saves"], row["end"]]
        require(receipts[0]["pid"] != receipts[1]["pid"], "process not restarted")
        groups[arm] = rows
    record(out / "observations.json", groups)
    print(json.dumps(groups, sort_keys=True))


def main(args):
    require(len(args) == 1, "one new output directory required")
    out = Path(args[0]).resolve()
    repo = Path(
        subprocess.check_output(["git", "rev-parse", "--show-toplevel"], timeout=10).decode().strip()
    ).resolve()
    require(not out.is_relative_to(repo) and not out.is_relative_to(HERE), "external output only")
    out.mkdir()
    for key in (
        "TMP",
        "TEMP",
        "TMPDIR",
        "APPDATA",
        "LOCALAPPDATA",
        "CLEARROLL_TEST_DATA_DIR",
        "WEBVIEW2_USER_DATA_FOLDER",
    ):
        d = out / key
        d.mkdir()
        os.environ[key] = str(d)
    record(
        out / "versions.json",
        {
            key: subprocess.check_output([key, "--version"], timeout=20).decode().strip()
            for key in ("rustc", "cargo")
        },
    )
    run(out, compile_arms(out))


if __name__ == "__main__":
    main(sys.argv[1:])
