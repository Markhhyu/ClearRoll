"""W19. Attach a reversible pause to the disposable W18 copy only."""
from pathlib import Path
import subprocess
import sys

from gap_mount import HERE, PIN, TAP

STATE = "desktop/src/state/"
OLD = """    this.fullTimer = setTimeout(() => {
      this.fullTimer = null;
      run(gen);
    }, FULL_DELAY_MS);"""
NEW = """    this.fullJob = {run,gen};
    ++this.fullSerial;
    gapMark('queued',gen,this.fullSerial);
    this.fullTimer = setTimeout(() => {
      this.fullTimer = null;
      this.fullJob = undefined;
      run(gen);
    }, FULL_DELAY_MS);"""
PAUSE = """
  private fullJob?: {run:(gen:number)=>void; gen:number};
  private fullSerial = 0;

  // Only take a pending timer. Never touch inFlight, decode or local work.
  pausePendingFull(current: () => boolean): (() => void) | undefined {
    const job = this.fullJob, serial = this.fullSerial;
    if (this.inFlight || !this.fullTimer || !job || !this.isCurrent(job.gen) || !current()) return;
    this.clearFull();
    gapMark('held',job.gen,serial);
    let settled = false;
    return () => {
      if (settled) return;
      settled = true;
      if (!this.isCurrent(job.gen) || serial !== this.fullSerial || !current()) {
        gapMark('retired',job.gen,serial);
        return;
      }
      gapMark('rearm',job.gen,serial);
      this.scheduleFull(job.run,job.gen);
    };
  }
"""
HOOK = """
// Used only by the mounted exposure slider after it accepted pointerdown.
function pauseExposureFull() {
  const request = linearViewportRequest(), photo = get().selection;
  if (!photo || !request) return;
  return renderScheduler.pausePendingFull(() => {
    const s = get();
    return s.selection === photo && !s.externalEditConflict && !s.batchExporting &&
      !s.redecoding && !renderScheduler.decodePending() && request.current();
  });
}
(globalThis as unknown as {__w19Pause: typeof pauseExposureFull}).__w19Pause = pauseExposureFull;
"""


def mount(folder):
    root = folder.resolve(strict=True)
    if not __debug__ or any((p/".git").exists() for p in [root,*root.parents]):
        raise ValueError("requires mounted scratch outside any checkout")
    clock, session = [(root/STATE/f).resolve(strict=True) for f in ("renderScheduler.ts","session.ts")]
    assert all(p.is_relative_to(root) for p in (clock,session))
    text = clock.read_text(encoding="utf8")
    assert text == subprocess.check_output(["git","show",PIN+":"+STATE+clock.name],cwd=HERE).decode()
    current = session.read_text(encoding="utf8")
    assert "w18seq" in current and "attempt.ok" in current and "__w19Pause" not in current
    for old,new in [(OLD,NEW),("  clearFull(): void {",PAUSE+"\n  clearFull(): void {\n    this.fullJob = undefined;")]:
        assert text.count(old)==1
        text = text.replace(old,new)
    clock.write_text(text+TAP,encoding="utf8")
    session.write_text(current+HOOK,encoding="utf8")


if __name__ == "__main__":
    if len(sys.argv)!=2:
        raise SystemExit("hold_mount.py LAB/product (after register_mount.py)")
    mount(Path(sys.argv[1]))
