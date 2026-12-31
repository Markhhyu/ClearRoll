"""Patch only an isolated archive. Run this from the research checkout."""
from pathlib import Path
import subprocess
import sys

PIN = "3abfa34a195af0234ff8aebcb842cb90118894ab"
HERE = Path(__file__).resolve().parent
CAPTURE = r"""
    // This opt-in test stream never writes an official sidecar.
    const study = (window as any).__draftStudy;
    if (study && !get().pair && get().selection === study.image) {
      const item = { seq: saveRevision, body: encodeSidecar(get().sidecar) };
      const image = study.image;
      if (study.push) {
        study.push(item, owner, get().externalEditConflict);
      } else study.tail = study.tail.then(async () => {
        const done = await (window as any).__TAURI_INTERNALS__.invoke('crash_draft',
          { image, action: 'record', arg: item });
        if (done !== item.seq) throw new Error('draft receipt');
        study.ack = item.seq;
      }).catch(() => { study.failed = true; });
    }"""
HOLD = r"""        let probe = test_data_root().filter(|dir| dir.join("study").is_file()
            && dir.join("arm").is_file()
            && sidecar.pointer("/adjustments/exposure").and_then(Value::as_f64) == Some(0.625));
        if let Some(ref dir) = probe {
            std::fs::remove_file(dir.join("arm")).map_err(|e|e.to_string())?;
            draft_probe::barrier(dir, "held")?;
        }
        let result = state.workspace.save(&state.sidecars, std::path::Path::new(&image), &sidecar);
        if let Some(dir) = probe {
            if result.is_ok() && dir.join("published").exists() {
                draft_probe::barrier(&dir, "replaced")?;
            }
        }
        result"""


CONTROL = r"""        if let Some(dir) = test_data_root() {
            let flag = dir.join("arm");
            if flag.exists() && sidecar.pointer("/adjustments/exposure").and_then(|x| x.as_f64()) == Some(0.625) {
                std::fs::rename(flag, dir.join("held")).map_err(|e| e.to_string())?;
                let start = std::time::Instant::now();
                while !dir.join("resume").exists() {
                    if start.elapsed().as_secs() > 15 { return Err("test barrier timeout".to_owned()); }
                    std::thread::sleep(std::time::Duration::from_millis(10));
                }
                if dir.join("refuse").exists() { return Err("EXTERNAL_EDIT_CONFLICT".to_owned()); }
            }
        }
"""


# Only the WebView experiment opts in. The original handlers run in the release arm.
BEGIN = r"""    const w = transient();
    if (!w) startGesture();
    else w.begin(value, startGesture, () => {
      drag.current = null;
      if (rafId.current != null) cancelAnimationFrame(rafId.current);
      rafId.current = null;
      pendingValue.current = null;
      latest.current.value = value;
      latest.current.onPreview?.(value, performance.now());
      latest.current.onCommit?.(value);
      setPreviewValue(null);
      if (el.hasPointerCapture(e.pointerId)) el.releasePointerCapture(e.pointerId);
    });
    // Click on the track"""
SLIDER = [
    ("  const changePointer =", """  const transient = () =>
    p.testId === 'adj-exposure' ? (window as any).__temporaryGesture : undefined;
  const changePointer ="""),
    ("    startGesture();\n    // Click on the track", BEGIN),
    ("if (latest.current.onPreview?.(next, inputAt)) setPreviewValue(next);",
     """if (latest.current.onPreview?.(next, inputAt)) {
      setPreviewValue(next);
      transient()?.preview(next);
    } else if (transient()?.withoutFrame) {
      setPreviewValue(next);
      transient().withoutFrame(next);
    } else if (transient()) throw Error('expected linear preview');"""),
    ("    latest.current.onCommit?.(latest.current.value);",
     """    if (transient()?.finish(latest.current.value) === true)
      latest.current.onChange(latest.current.value);
    latest.current.onCommit?.(latest.current.value);"""),
    ("onPointerCancel={onPointerUp}\n        onLostPointerCapture={onPointerUp}",
     """onPointerCancel={() => transient() ? transient().abandon('pointercancel') : onPointerUp()}
        onLostPointerCapture={onPointerUp}"""),
]
LEAVE = "  const restoreDocument = options.variantId !== undefined || options.snapshotId !== undefined;"


def mount(dest: Path, control=False):
    root = dest.resolve(strict=True)
    if root.name != "product" or not (root.parent / "product.tar").is_file():
        raise ValueError("expected private extracted product archive")
    if any((p / ".git").exists() for p in [root, *root.parents]):
        raise ValueError("refusing to patch a checkout")
    rust = "desktop/src-tauri/src/lib.rs"
    ts = "desktop/src/state/sidecarPersistence.ts"
    probe = root / "desktop/src-tauri/src/draft_probe.rs"
    targets = {}
    save = "        state.workspace.save(&state.sidecars, std::path::Path::new(&image), &sidecar)"
    entry = "  return async (event: { preventDefault(): void }) => {"
    baseline = [
        (rust, [(save, CONTROL + save)]),
        ("desktop/src/app/windowClose.ts", [(entry, entry + '\n      console.info("W8-close-enter");')]),
    ]
    candidate = [
        ("desktop/src/controls/controls.tsx", SLIDER),
        ("desktop/src/state/session.ts", [(LEAVE,
            "  if (path !== prior.selection && (window as any).__temporaryGesture)\n"
            "    await (window as any).__temporaryGesture.abandon('switch');\n" + LEAVE)]),
        (rust, [("use tauri::ipc::", "mod draft_probe;\nuse tauri::ipc::"),
                ("            sidecar_save,", "            sidecar_save,\n            draft_probe::crash_draft,"),
                (save, HOLD)]),
        (ts, [("    saveRevision++;", "    saveRevision++;" + CAPTURE)]),
    ]
    for name, edits in (baseline if control else candidate):
        p = root / name
        source = subprocess.check_output(["git", "show", PIN + ":" + name], cwd=HERE).decode("utf8")
        if not p.resolve().is_relative_to(root) or p.read_text(encoding="utf8") != source:
            raise ValueError("unexpected archive or already patched")
        for key, value in edits:
            if source.count(key) != 1:
                raise ValueError(key)
            source = source.replace(key, value)
        targets[p] = source
    if not control:
        with probe.open("x", encoding="utf8") as stream:
            stream.write((HERE / "probe.rs").read_text(encoding="utf8"))
    for p, source in targets.items():
        p.write_text(source, encoding="utf8")


if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[2:] not in ([], ["--control"]):
        raise SystemExit("mount.py <lab>/product [--control]")
    mount(Path(sys.argv[1]), bool(sys.argv[2:]))
