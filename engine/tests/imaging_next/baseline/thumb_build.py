"""Build the research desktop and pin the same-build observer in an isolated tree."""

import json
import os
import subprocess
import sys
from pathlib import Path

import attribution_probe as pin
from wire_build import HERE, ROOT, sha

# Do not stage either historical overlay file in the Vite tree.
extra_scripts = ()
DESKTOP = (
    "state/printThumbnails.ts",
    "state/sessionRuntime.ts",
    "state/session.ts",
    "state/renderScheduler.ts",
    "state/thumbs.ts",
    "image/thumbnail.ts",
)


def inputs(out):
    return [
        *(ROOT / "desktop/src" / k for k in DESKTOP),
        *(
            HERE / k
            for k in (
                "overlap_page.mjs",
                "subject_driver.mjs",
                "subject_page.mjs",
                "subject_route.mjs",
            )
        ),
    ]


def sources():
    return [p.read_text(encoding="utf8") for p in inputs(None)]


def validate(out):
    if any(
        (out / "desktop-base" / HERE.relative_to(ROOT) / k).exists()
        for k in ("thumb_overlay.mjs", "thumb_lane.mjs")
    ):
        raise ValueError("legacy experiment present")
    for k in DESKTOP:
        if sha(ROOT / "desktop/src" / k) != sha(out / "desktop-base/desktop/src" / k):
            raise ValueError("desktop drift")
    src = ROOT / "desktop/src-tauri"
    copy = out / "desktop-base/desktop/src-tauri"

    def files(d):
        return {p.relative_to(d): sha(p) for p in (d / "src").rglob("*") if p.is_file()}

    if files(src) != files(copy) or any(
        sha(src / f) != sha(copy / f)
        for f in ("Cargo.lock", "Cargo.toml", "build.rs", "tauri.conf.json")
    ):
        raise ValueError("Rust drift")


if __name__ == "__main__":
    out = Path(sys.argv[1]).resolve(strict=True)
    if out.is_relative_to(ROOT):
        raise ValueError("external only")
    validate(out)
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
            str(out / "desktop-base/desktop/src-tauri/Cargo.toml"),
        ],
        cwd=ROOT,
        timeout=1000,
        check=True,
        env=dict(
            os.environ,
            CARGO_TARGET_DIR=str(out / "cargo"),
            CARGO_PROFILE_DEV_DEBUG="0",
            CARGO_INCREMENTAL="0",
        ),
    )
    pins = [
        pin.desktop_identity(out / "cargo/debug"),
        [sha(p) for p in inputs(out)],
        [sha(out / x / "clearroll-host.exe") for x in ("stage", "tagged")],
    ]
    with (out / "pipe-pins.json").open("x", encoding="utf8") as f:
        json.dump(pins, f)
