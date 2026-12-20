"""Apply the pipe experiment to a fresh external desktop copy only."""

import json
import os
import subprocess
import sys
from pathlib import Path

import attribution_probe as pin
import overlap_probe
from wire_build import HERE, ROOT, sha


def inputs(out):
    src = out / "desktop-base/desktop/src-tauri/src"
    return [src / name for name in ("lib.rs", "pipe_frame.rs", "host.rs", "framing.rs")]


def sources():
    lib = pin.edit(
        pin.pinned("desktop/src-tauri/src/lib.rs"),
        [
            ("pub mod catalog;", "mod pipe_frame;\npub mod catalog;"),
            (
                "            host_request,",
                "            pipe_frame::pipe_control,\n            host_request,",
            ),
            (
                "    let req_params = params.clone();\n    let reply = state.host.request(&method, params, Vec::new(),",
                '    if method=="close" { pipe_frame::clear(); }\n    let req_params = params.clone();\n    let reply = state.host.request(&method, params, Vec::new(),',
            ),
        ],
    )
    start = "        let generation = self.generation.fetch_add(1, Ordering::SeqCst) + 1;"
    write = "            write_frame(&mut conn.stdin, &frame, write_deadline).await.err()"
    host = pin.edit(
        pin.pinned("desktop/src-tauri/src/host.rs"),
        [
            (start, start + '\n        if self.label=="host" { crate::pipe_frame::clear(); }'),
            (
                'let frame = framing::encode(&json!({"id": id, "method": method, "params": params}), &payload);',
                "let (frame, mark) = crate::pipe_frame::encode(id, method, &params, &payload);",
            ),
            (
                write,
                "            let error = " + write.strip() + ";\n"
                "            if error.is_none() { crate::pipe_frame::sent(mark,frame.len()); }\n            error",
            ),
        ],
    )
    return [
        lib,
        (HERE / "pipe_frame.rs").read_text(encoding="utf8"),
        host,
        (ROOT / "desktop/src-tauri/src/framing.rs").read_text(encoding="utf8"),
    ]


def build(out):
    if out.is_relative_to(ROOT):
        raise ValueError("external build only")
    files = inputs(out)
    for path, code in zip(files, sources(), strict=True):
        if path.resolve().is_relative_to(out):
            path.write_text(code, encoding="utf8")
        else:
            raise ValueError("unsafe copy")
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
            str(files[0].parents[1] / "Cargo.toml"),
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
    if not (out / "tagged").exists():
        overlap_probe.build_probe(out / "build", out / "tagged")
    (out / "pipe-pins.json").write_text(
        json.dumps(
            [
                pin.desktop_identity(out / "cargo/debug"),
                [sha(p) for p in files],
                [sha(out / x / "clearroll-host.exe") for x in ("stage", "tagged")],
            ]
        ),
        encoding="utf8",
    )


if __name__ == "__main__":
    build(Path(sys.argv[1]).resolve(strict=True))
