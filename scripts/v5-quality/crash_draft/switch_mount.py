"""W20. Mount only in the disposable W19 desktop, never in a checkout."""
from pathlib import Path
import sys

from hold_mount import STATE

# Keep one replaceable job. Moving a timer does not change its serial.
CLOCK = """
  private departing?: () => boolean;

  fenceDeparture(owns: () => boolean, eligible: () => boolean) {
    this.departing = owns;
    if (this.fullTimer && this.fullJob) {
      clearTimeout(this.fullTimer);
      this.fullTimer = null;
      gapMark('park',this.fullJob.gen,this.fullSerial);
    }
    return () => {
      if (this.departing !== owns) return;
      this.departing = undefined;
      const job = this.fullJob;
      if (!job || this.fullTimer) return;
      this.clearFull();
      if (owns() && eligible() && this.isCurrent(job.gen)) {
        gapMark('resume',job.gen,this.fullSerial);
        this.scheduleFull(job.run,job.gen);
      } else gapMark('drop',job.gen,this.fullSerial);
    };
  }
"""

ENTRY = """
type SwitchOptions = {
  externalReload?: boolean; deferDecode?: boolean; variantId?: string; snapshotId?: string;
  review?: { check(): void; index: number };
};
const study = globalThis as unknown as RefreshTestWindow & {
  __w20?: { fence:boolean; rejectRead?:boolean; read?:()=>Promise<void> };
  __w20Print: typeof requestPrint;
};
study.__w20Print = requestPrint;
let intent = 0;
let departure: { owns:()=>boolean; release:()=>void; receipt:Promise<unknown> } | undefined;

export async function select(path:string, options:SwitchOptions = {}):Promise<void> {
  const prior = get(), photo = prior.selection, engine = prior.engineSession;
  if (!study.__w20?.fence || !photo || !engine || (!departure && path === photo))
    return openSelection(path, options, false);

  // A same-photo request counts too, even before navigation.begin().
  const id = ++intent;
  if (navigation.pending) abandonDraft('superseded');
  if (departure && !departure.owns()) {
    departure.release();
    departure = undefined;
  }
  if (!departure) {
    const owns = () => get().selection === photo && get().engineSession === engine;
    const release = renderScheduler.fenceDeparture(owns, () => {
      const s = get();
      return !s.externalEditConflict && !s.batchExporting && !s.redecoding && !renderScheduler.decodePending();
    });
    const receipt = Promise.resolve().then(() => study.__temporaryGesture?.abandon('switch'));
    departure = {owns,release,receipt};
  } else if (path !== photo) {
    // A second destination may arrive after another pointerdown. Checking
    // the gesture again is idempotent for an inactive rail. Drain both
    // acknowledgements even on refusal; neither can stand in for the other.
    const next = Promise.resolve().then(() => study.__temporaryGesture?.abandon('switch'));
    departure.receipt = Promise.allSettled([departure.receipt,next]).then(results => {
      for (const result of results) if (result.status === 'rejected') throw result.reason;
    });
  }
  const mine = departure;
  try {
    await mine.receipt;
    if (id !== intent || !mine.owns()) return;
    await openSelection(path, options, true);
  } finally {
    if (id === intent && departure === mine) {
      departure = undefined;
      gapMark('outcome',id,Number(mine.owns()));
      mine.release();
    }
  }
}

async function openSelection(path:string, options:SwitchOptions, fenced:boolean):Promise<void> {
  const prior = get();
"""

HEAD = """export async function select(path: string, options: {
  externalReload?: boolean; deferDecode?: boolean; variantId?: string; snapshotId?: string;
  review?: { check(): void; index: number };
} = {}): Promise<void> {
  const prior = get();
"""


def mount(folder):
    root = folder.resolve(strict=True)
    if not __debug__ or any((p/".git").exists() for p in [root,*root.parents]):
        raise ValueError("expected isolated W19")
    outputs = {}
    for file, replacements in {
        "renderScheduler.ts": [
            ("  private fullSerial = 0;", "  private fullSerial = 0;\n"+CLOCK),
            ("gapMark('rearm',job.gen,serial);",
             "gapMark(this.departing?.() ? 'transfer' : 'rearm',job.gen,serial);"),
            ("    gapMark('queued',gen,this.fullSerial);", """    if (this.departing?.()) {
      gapMark('park',gen,this.fullSerial);
      return;
    }
    gapMark('queued',gen,this.fullSerial);""")],
        "session.ts": [
            (HEAD,ENTRY),
            ("if (path !== prior.selection && (globalThis", "if (!fenced && path !== prior.selection && (globalThis"),
            ("  const draft = await readFrameDraft(path, {", """  if (study.__w20?.read) await study.__w20.read();
  if (gen !== frameOpen.current) return;
  const draft = await (study.__w20?.rejectRead
    ? Promise.reject(new Error('W20 injected draft read failure'))
    : readFrameDraft(path, {"""),
            ("    current: () => gen === frameOpen.current,\n  }).catch",
             "    current: () => gen === frameOpen.current,\n  })).catch")],
        "sessionRuntime.ts": [
            ("      gapMark('thumbOn', gen);","      gapMark('published',gen,Number(get().engineSession === sid));\n      gapMark('thumbOn', gen);")]
    }.items():
        dest = (root/STATE/file).resolve(strict=True)
        assert dest.is_relative_to(root)
        text = dest.read_text(encoding="utf8")
        assert "fenceDeparture" not in text
        for old,new in replacements:
            assert text.count(old)==1, old
            text = text.replace(old,new)
        outputs[dest] = text
    for dest,text in outputs.items():
        dest.write_text(text,encoding="utf8")


if __name__=="__main__":
    if len(sys.argv)!=2:
        raise SystemExit("switch_mount.py LAB/product (after hold_mount.py)")
    mount(Path(sys.argv[1]))
