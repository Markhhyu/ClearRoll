"""W18. Add per-attempt rejection telemetry on the disposable W16 mount only."""
from pathlib import Path
import subprocess
import sys

from gap_mount import HERE, PIN, TAP

STATE = "desktop/src/state/"
CHECK = """  if (!viewport?.request.current() || renderScheduler.inFlight || originalInFlight ||
      renderScheduler.decodePending() || (linearGesture && linearGesture !== viewport)) return false;
  if (!viewport.draw(update(get().sidecar.adjustments), inputAt)) return false;"""
TRACE = """  const slot = w18id(viewport), owner = w18id(linearGesture);
  const result = (reason: string) => { gapMark('attempt.' + reason, slot, owner); return false; };
  gapMark('flight', Number(renderScheduler.inFlight), renderScheduler.current);
  if (!viewport) return result('absent');
  if (!viewport.request.current()) return result('stale');
  if (renderScheduler.inFlight) return result('busy');
  if (originalInFlight) return result('original');
  if (renderScheduler.decodePending()) return result('decode');
  if (linearGesture && linearGesture !== viewport) return result('owner');
  if (!viewport.draw(update(get().sidecar.adjustments), inputAt)) return result('draw');
  gapMark('attempt.ok', slot, owner);"""

# Identity by entry, not by edit generation. Do not retain released objects.
IDS = """
let w18seq = 0;
const w18ids = new WeakMap<object, number>();
function w18id(entry?: object) {
  return entry ? w18ids.get(entry) ?? -1 : 0;
}
"""
SESSION = [
    ("  linearViewport = entry;", """  linearViewport = entry;
  w18ids.set(entry, ++w18seq);
  gapMark('active', w18seq, request.options.generation);"""),
    ("  return () => { if (linearViewport === entry) linearViewport = undefined; };",
     """  return () => {
    gapMark('dispose', w18id(entry), w18id(linearViewport));
    if (linearViewport === entry) linearViewport = undefined;
  };"""),
    (CHECK, TRACE),
    ("  const gesture = linearGesture;\n  const receiver", """  const gesture = linearGesture;
  gapMark('releaseOwner', w18id(linearViewport), w18id(gesture));
  const receiver"""),
]
RUNTIME = [
    ("    renderScheduler.inFlight = true;\n    let attemptedGen", """    renderScheduler.inFlight = true;
    gapMark('requestOn', renderScheduler.current);
    let attemptedGen"""),
    ("      renderScheduler.inFlight = false;\n      resumePreviewsWhenIdle();\n      // An obsolete",
     """      renderScheduler.inFlight = false;
      gapMark('requestOff', attemptedGen);
      resumePreviewsWhenIdle();
      // An obsolete"""),
    ("    renderScheduler.inFlight = true;\n    foregroundWork();", """    renderScheduler.inFlight = true;
    gapMark('fullOn', gen);
    foregroundWork();"""),
    ("      set({ imageVersion: get().imageVersion + 1, badge: 'full' });\n      await refreshThumb();",
     """      set({ imageVersion: get().imageVersion + 1, badge: 'full' });
      gapMark('thumbOn', gen);
      await refreshThumb();
      gapMark('thumbOff', gen);"""),
    ("      renderScheduler.inFlight = false;\n      resumePreviewsWhenIdle();\n      if (gen",
     """      renderScheduler.inFlight = false;
      gapMark('fullOff', gen);
      resumePreviewsWhenIdle();
      if (gen"""),
]


def tap(product):
    root = product.resolve(strict=True)
    if not __debug__ or any((p/".git").exists() for p in [root,*root.parents]):
        raise ValueError("isolated mounted copy outside checkouts required")
    outputs = {}
    for file, edits in (("session.ts",SESSION),("sessionRuntime.ts",RUNTIME),
                        ("viewportDetail.ts",[("    frameImages.print = image;",
                                               "    frameImages.print = image;\n    gapMark('replacePrint');")])):
        path = (root/STATE/file).resolve(strict=True)
        if not path.is_relative_to(root):
            raise ValueError("outside scratch")
        text = path.read_text(encoding="utf8")
        if file == "session.ts":
            assert "__referenceDraw" in text and "__refresh?.takeRelease" in text
        else:
            assert text == subprocess.check_output(["git","show",PIN+":"+STATE+file],cwd=HERE).decode()
        for old,new in edits:
            if text.count(old) != 1:
                raise ValueError((file,old))
            text = text.replace(old,new)
        outputs[path] = text+TAP+(IDS if file == "session.ts" else "")
    for path, text in outputs.items():
        path.write_text(text,encoding="utf8")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("register_mount.py LAB/product (after gap_mount.py)")
    tap(Path(sys.argv[1]))
