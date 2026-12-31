"""W21. Retain a deadline only across switch parking, not subsequent edits."""
from pathlib import Path
import sys

from hold_mount import STATE


def mount(folder):
    root = folder.resolve(strict=True)
    if not __debug__ or any((p/".git").exists() for p in [root,*root.parents]):
        raise ValueError("expected isolated W20")
    dest = (root/STATE/"renderScheduler.ts").resolve(strict=True)
    assert dest.is_relative_to(root) and root.name=="product"
    text = dest.read_text(encoding="utf8")
    assert "fenceDeparture" in text and "__w21Mounted" not in text
    for old,new in [
        ("private fullJob?: {run:(gen:number)=>void; gen:number};",
         "private fullJob?: {run:(gen:number)=>void; gen:number; deadline:number};"),
        # A second accepted press may find no timer because the job is parked.
        # Transfer ownership to the gesture until commit/cancel. A new print
        # invalidates the captured generation and its original deadline.
        ("this.inFlight || !this.fullTimer || !job",
         "this.inFlight || (!this.fullTimer && !(remaining() && this.departing?.())) || !job"),
        ("        this.scheduleFull(job.run,job.gen);",
         "        this.scheduleFull(job.run,job.gen,job.deadline);"),
        ("      this.scheduleFull(job.run,job.gen);",
         "      this.scheduleFull(job.run,job.gen,this.departing?.() ? job.deadline : undefined);"),
        ("scheduleFull(run: (gen: number) => void, gen = this.generation): void {",
         "scheduleFull(run: (gen: number) => void, gen = this.generation, deadline?: number): void {"),
        ("this.fullJob = {run,gen};",
         "this.fullJob = {run,gen,deadline:deadline ?? performance.now()+FULL_DELAY_MS};"),
        ("    gapMark('queued',gen,this.fullSerial);",
         """    const delay = remaining() && deadline!==undefined
      ? Math.max(0,Math.min(FULL_DELAY_MS,deadline-performance.now())) : FULL_DELAY_MS;
    if (deadline!==undefined) gapMark('delay',gen,delay);
    gapMark('queued',gen,this.fullSerial);"""),
        ("    }, FULL_DELAY_MS);","    }, delay);"),
    ]:
        assert text.count(old)==1,old
        text = text.replace(old,new)
    dest.write_text(text+"""
const trial = globalThis as unknown as {__w20?:{remaining?:boolean}; __w21Mounted?:boolean};
trial.__w21Mounted = true;
function remaining() { return trial.__w20?.remaining === true; }
""",encoding="utf8")


if __name__=="__main__":
    if len(sys.argv)!=2:
        raise SystemExit("return_mount.py LAB/product after switch_mount.py")
    mount(Path(sys.argv[1]))
