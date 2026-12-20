"""Generate isolated sources from this checkout. No writes to Cargo registry or product."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import attribution_probe as pin
import overlap_probe
from overlap_capture import freeze

sha = freeze.sha

HERE = Path(__file__).resolve().parent
ROOT = pin.ROOT
# Count bytes before Tauri discards the raw JSON. One write per trace, bounded to a single run.
COUNTERS = """
use std::sync::atomic::{AtomicUsize, Ordering as WireOrdering};
static WIRE: [AtomicUsize; 512] = [const { AtomicUsize::new(0) }; 512];
/// Test receiver counters.
pub fn wire_read() -> Vec<usize> {
  WIRE.iter().map(|a| a.load(WireOrdering::Relaxed)).collect()
}
"""
RECEIVE = """
      let parsed = serde_json::from_slice::<serde_json::Value>(&body)
        .map_err(|e| e.to_string())?;
      if (cmd=="host_request" || cmd=="wire_view") && parsed.get("method").and_then(|v|v.as_str())==Some("render_view") {
        let index=parsed.get("params").and_then(|p|p.get("trace_id")).and_then(|v|v.as_str())
          .and_then(|v|v.strip_prefix("view-")).and_then(|v|v.parse::<usize>().ok()).unwrap_or(0);
        if let Some(slot)=super::WIRE.get(index) {
          slot.fetch_add(body.len(),super::WireOrdering::Relaxed);
        }
      }
      parsed.into()"""


def lib():
    return pin.edit(
        pin.pinned("desktop/src-tauri/src/lib.rs"),
        [
            ("pub mod catalog;", "mod mask_wire;\npub mod catalog;"),
            (
                "            host_request,",
                """            mask_wire::desktop::wire_view,
            mask_wire::desktop::wire_snapshot,
            host_request,""",
            ),
            (
                "    let req_params = params.clone();\n    let reply = state.host.request(&method, params, Vec::new(),",
                '    if method=="close" { mask_wire::clear(); }\n    let req_params = params.clone();\n    let reply = state.host.request(&method, params, Vec::new(),',
            ),
            (
                "async fn host_restart(state: State<'_, AppState>) -> Result<(), String> {",
                "async fn host_restart(state: State<'_, AppState>) -> Result<(), String> {\n    mask_wire::clear();",
            ),
        ],
    )


def host():
    anchor = "        let generation = self.generation.fetch_add(1, Ordering::SeqCst) + 1;"
    return pin.edit(
        pin.pinned("desktop/src-tauri/src/host.rs"),
        [(anchor, anchor + '\n        if self.label=="host" { crate::mask_wire::clear(); }')],
    )


def receiver(source):
    mod, protocol = (source / "src/ipc" / name for name in ("mod.rs", "protocol.rs"))
    if (sha(mod), sha(protocol)) != (
        "336018604369dde7613b29a48623350498b256683dc0cfef3441581ec9738ea8",
        "bf93dc095490db290d5d3fc2a3c81fa0778ca8142911a7c2f97dcbcc98b3be97",
    ):
        raise ValueError("Tauri 2.13.1 source drift")
    original = """
      serde_json::from_slice::<serde_json::Value>(&body)
        .map_err(|e| e.to_string())?
        .into()"""
    return mod.read_text(encoding="utf8") + COUNTERS, pin.edit(
        protocol.read_text(encoding="utf8"), [(original, RECEIVE)]
    )


def inputs(out):
    src = out / "desktop-base/desktop/src-tauri/src"
    return [
        src / "lib.rs",
        src / "mask_wire.rs",
        out / "receiver/src/ipc/mod.rs",
        out / "receiver/src/ipc/protocol.rs",
        src / "host.rs",
    ]


def build(out, registry):
    if out.is_relative_to(ROOT) or registry.name != "tauri-2.13.1":
        raise ValueError("external build only")
    registry = registry.resolve(strict=True)
    mod, protocol = receiver(registry)
    pristine = out / "pristine/src/ipc"
    pristine.mkdir(parents=True, exist_ok=True)
    for name in ("mod.rs", "protocol.rs"):
        shutil.copyfile(registry / "src/ipc" / name, pristine / name)
    dest = out / "receiver"
    if not dest.exists():
        shutil.copytree(registry, dest)
    files = inputs(out)
    for path, code in zip(
        files,
        [lib(), (HERE / "mask_wire.rs").read_text(encoding="utf8"), mod, protocol, host()],
        strict=True,
    ):
        path.write_text(code, encoding="utf8")
    desktop = out / "desktop-base/desktop"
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
            str(desktop / "src-tauri/Cargo.toml"),
            "--config",
            "paths=[" + json.dumps(dest.as_posix()) + "]",
        ],
        cwd=ROOT,
        env=dict(
            os.environ,
            CARGO_TARGET_DIR=str(out / "cargo"),
            CARGO_PROFILE_DEV_DEBUG="0",
            CARGO_INCREMENTAL="0",
        ),
        check=True,
        timeout=900,
    )
    if not (out / "tagged").exists():
        overlap_probe.build_probe(out / "build", out / "tagged")
    bins = pin.desktop_identity(out / "cargo/debug")
    (out / "wire-pins.json").write_text(
        json.dumps(
            [
                bins,
                [sha(p) for p in files],
                [sha(out / x / "clearroll-host.exe") for x in ("stage", "tagged")],
            ]
        ),
        encoding="utf8",
    )


if __name__ == "__main__":
    build(*(Path(x).resolve(strict=True) for x in sys.argv[1:]))
