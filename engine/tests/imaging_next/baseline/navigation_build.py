"""Isolate the unmodified #372 application beside the candidate. Offline, before capture."""

import io
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from raw_checks import check
from thumb_build import ROOT, sha

BASE = "1d90a0d76b9693590c23c1a2d98a7ba436492b8b"


def snapshot(app):
    return {
        p.relative_to(app).as_posix(): sha(p)
        for sub in ("src", "src-tauri/src")
        for p in (app / sub).rglob("*")
        if p.is_file()
    }


def identity(out):
    app = out / "original/desktop"
    return [
        snapshot(app),
        [
            sha(app / name)
            for name in (
                "index.html",
                "package.json",
                "vite.config.ts",
                "src-tauri/Cargo.toml",
                "src-tauri/Cargo.lock",
                "src-tauri/build.rs",
                "src-tauri/tauri.conf.json",
            )
        ],
        sha(out / "original-target/debug/clearroll.exe"),
    ]


def build(out):
    check(not out.is_relative_to(ROOT), "external")
    root = out / "original"
    root.mkdir()
    current = out / "desktop-base"

    # Copy installed offline dependencies and generated assets only from
    # the isolated build. Populate both code directories from the base tree.
    def ignore(path, names):
        if Path(path).relative_to(current).as_posix() in (
            "desktop",
            "desktop/src-tauri",
        ):
            return {"src"}
        return set()

    shutil.copytree(current, root, ignore=ignore, dirs_exist_ok=True)
    specs = [
        "desktop/src",
        "desktop/src-tauri/src",
        *[
            "desktop/" + s
            for s in (
                "package.json",
                "vite.config.ts",
                "index.html",
                "src-tauri/Cargo.toml",
                "src-tauri/Cargo.lock",
                "src-tauri/build.rs",
                "src-tauri/tauri.conf.json",
            )
        ],
    ]
    listing = (
        subprocess.check_output(
            ["git", "ls-tree", "-r", "--name-only", BASE, *specs], cwd=ROOT, timeout=30
        )
        .decode()
        .splitlines()
    )
    data = subprocess.check_output(
        ["git", "archive", "--format=zip", BASE, *specs], cwd=ROOT, timeout=60
    )
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        check(
            len(listing) > 100
            and set(listing) == {n for n in archive.namelist() if not n.endswith("/")},
            "source",
        )
        for name in listing:
            dest = root / name
            check(dest.resolve().is_relative_to(root), "destination")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(archive.read(name))
    app = root / "desktop"
    before = snapshot(app)
    subprocess.run(
        [
            "cargo",
            "build",
            "--offline",
            "--locked",
            "--bin",
            "clearroll",
            "-j",
            "5",
            "--manifest-path",
            str(app / "src-tauri/Cargo.toml"),
        ],
        cwd=ROOT,
        timeout=1500,
        check=True,
        env=dict(
            os.environ,
            CARGO_TARGET_DIR=str(out / "original-target"),
            CARGO_PROFILE_DEV_DEBUG="0",
            CARGO_INCREMENTAL="0",
        ),
    )
    pins = identity(out)
    check(pins[0] == before, "original drift")
    with (out / "original-pins.json").open("x", encoding="utf8") as f:
        json.dump(pins, f)


if __name__ == "__main__":
    build(Path(sys.argv[1]).resolve(strict=True))
