"""W14. Run instead of mount.py on a fresh private archive. No product checkout."""
from pathlib import Path
import subprocess
import sys

from mount import mount, PIN, HERE

SESSION = "desktop/src/state/session.ts"
CANVAS = "desktop/src/canvas/Canvas.tsx"
GPU = "desktop/src/canvas/webgpuRenderer.ts"

# On release the document, not the lifetime of a GPU texture, owns the edit.
# Only the isolated slider can consume the one-shot capability below.
RELEASE = """  const released = (window as any).__refresh?.takeRelease();
  if (released && (!gesture || !gesture.request.current())) {
    if (released()) setAdjustments(update, { coalesce: true });
    resumePreviewsWhenIdle();
    return;
  }
  if (!gesture) {
    commitAdjustments();"""

# A type-only view of the private test bridge. Use globalThis so that
# ordinary Node tests can exercise the archive without a fake browser.
TAPS = """type RefreshTestWindow = {
    __refresh?: {
      delay(): number; registered(): void; takeRelease(): (() => boolean) | undefined;
      encoded(device: unknown, encoder: unknown, target: unknown, ev?: number): void;
    };
    __referenceDraw: (ev: number) => boolean;
    __temporaryGesture: {
      begin(value: number, push: () => void, reset: () => void): void;
      preview(value: number): void; withoutFrame?(value: number): void;
      abandon(reason: string): unknown; finish(value: number): unknown;
    };
    __draftStudy?: {
      image: string; ack: number; failed: boolean; tail: Promise<void>;
      push?(item: unknown, owner: unknown, conflict: unknown): void;
    };
    __TAURI_INTERNALS__: { invoke(action: string, data: unknown): Promise<unknown> };
  };"""
EDITS = {
    "desktop/src/controls/controls.tsx": [],
    "desktop/src/state/sidecarPersistence.ts": [],
    SESSION: [
        ("  if (!gesture) {\n    commitAdjustments();", RELEASE),
        ("  linearViewport = entry;", """  linearViewport = entry;
  (window as any).__refresh?.registered();
  (window as any).__referenceDraw = (exposure: number) =>
    linearViewport === entry && request.current() &&
    entry.draw({ ...get().sidecar.adjustments, exposure }, performance.now());"""),
    ],
    CANVAS: [
        ("    }, 450);", "    }, (window as any).__refresh?.delay() ?? 450);"),
    ],
    GPU: [
        ("    this.ctx.configure(config);",
         "    this.ctx.configure({ ...config, usage: (config.usage ?? GPU_TEXTURE_USAGE.RENDER_ATTACHMENT) | GPU_TEXTURE_USAGE.COPY_SRC });"),
        ("    this.encodeCanvas(enc, s, this.draftBindGroup.bindings);",
         "    this.encodeCanvas(enc, s, this.draftBindGroup.bindings, grade.exposure);"),
        ("bg: GpuBindGroupLike): void {\n    const target = this.ctx.getCurrentTexture();",
         "bg: GpuBindGroupLike, ev?: number): void {\n    const target = this.ctx.getCurrentTexture();"),
        ("    pass.draw(6, 1, 0, 0);\n    pass.end();\n  }",
         """    pass.draw(6, 1, 0, 0);
    pass.end();
    (window as any).__refresh?.encoded(this.device, enc, target, ev);
  }"""),
    ],
}


def attach(root):
    # mount() first verifies each slider/session source against the pinned archive.
    mount(root)
    for name, edits in EDITS.items():
        file = root / name
        assert file.resolve().is_relative_to(root.resolve())
        text = file.read_text(encoding="utf8")
        if name in (GPU, CANVAS):
            assert text == subprocess.check_output(["git","show",PIN+":"+name],cwd=HERE).decode()
        for old, new in edits:
            if text.count(old) != 1:
                raise ValueError((name, old, text.count(old)))
            text = text.replace(old, new)
        text = text.replace("transient().withoutFrame(next);", "transient()?.withoutFrame?.(next);")
        text = text.replace("transient().abandon('pointercancel')", "transient()?.abandon('pointercancel')")
        # Replace only the instrumentation added by this mount and its parent.
        for field in ("__refresh","__referenceDraw","__temporaryGesture","__draftStudy","__TAURI_INTERNALS__"):
            text = text.replace("(window as any)."+field, "(globalThis as unknown as RefreshTestWindow)."+field)
        file.write_text(text+"\n"+TAPS+"\n",encoding="utf8")


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 2:
        raise SystemExit("refresh_mount.py LAB/product")
    attach(Path(sys.argv[1]).resolve(strict=True))
