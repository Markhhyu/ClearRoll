"""Native window adapter and GPU verification for leased host output."""
import json
import os
from pathlib import Path
import subprocess
from time import perf_counter as clock, sleep
import numpy as np

from drive import completed, memory
from fixture import isolated
from stream_host import check, digest, elapsed


class Canvas:
    def __init__(self, cfg, arm, out, engine):
        self.engine = engine
        self.arm = arm
        self.out = out
        self.exe = Path(cfg[arm])
        self.done = out / "done.txt"
        self.checks = {}
        self.seq = 0
        self.active = None
        self.env = isolated(out/"canvas-profile")
        self.env["CR_STREAM_MAP"] = engine.mapping
        if arm=="Q":
            qt = Path(cfg["qt_sdk"])
            self.env["PATH"] = str(qt/"bin") + os.pathsep + self.env["PATH"]
            self.env["QT_PLUGIN_PATH"] = str(qt/"plugins")
            self.env["QML_IMPORT_PATH"] = str(qt/"qml")
            self.env["QT_FORCE_STDERR_LOGGING"] = "1"

    def __enter__(self):
        self.start = clock()
        with (self.out/"canvas.log").open("xb") as log:
            self.proc = subprocess.Popen([str(self.exe),str(self.out)], env=self.env, cwd=self.out,
                                         stdout=log, stderr=log, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            while not completed(self.done,0):
                check(self.proc.poll() is None and elapsed(self.start)<18000,"canvas initialization")
                sleep(.001)
            return self
        except BaseException:
            self.stop()
            raise

    def command(self, seq, slot, sample):
        path = self.out / "step.tmp"
        path.write_bytes(f"{seq} {slot} {int(sample)}".encode("ascii"))
        until = clock()+.5
        while True:
            try:
                path.replace(self.out/"step.txt")
                break
            except PermissionError:
                if clock()>until:
                    raise
                sleep(.001)

    def submit(self, frame, label=""):
        check(self.active is None and completed(self.done,self.seq), "overlapping submit")
        check(frame["slot"] in self.engine.held and self.seq<240, "missing lease or overflow")
        self.seq += 1
        self.active = frame, label, clock()
        self.command(self.seq,frame["slot"],bool(label))

    def poll(self):
        frame,label,start = self.active
        if not completed(self.done,self.seq):
            check(self.proc.poll() is None and elapsed(start)<5000, ("canvas timeout",self.seq))
            return None
        end = clock()
        if label:
            filename = self.out / f"pixels-{self.seq}.rgba"
            while not filename.is_file():
                check(self.proc.poll() is None and elapsed(end)<5000,"missing readback")
                sleep(.001)
            source = self.engine.snapshot(frame["slot"])
            want = np.frombuffer(source,np.uint8).reshape(1280,1920,4)[::2,::2]
            got = np.fromfile(filename,np.uint8).reshape(640,960,4)
            err = int(np.max(np.abs(got.astype(np.int16)-want)))
            check(err<=1 and got[:,:,3].min()==255, ("wrong pixels",label,err))
            check(label not in self.checks,"duplicate checkpoint")
            self.checks[label] = dict(seq=self.seq, maximum=err, expected=digest(source),
                                      generation=frame["generation"], photo=frame["photo"])
        self.engine.release(frame["slot"])
        self.active = None
        return end, (end-start)*1000

    def show(self, frame, label):
        self.submit(frame,label)
        while (out:=self.poll()) is None:
            sleep(.0006)
        return out

    def stop(self):
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=6)

    def __exit__(self, kind, exc, tb):
        try:
            if kind is not None:
                return
            check(self.active is None, "unconsumed")
            self.usage = memory(self.proc.pid)
            self.command(255,0,0)
            check(self.proc.wait(timeout=10)==0,"canvas exit")
            n = self.seq
            log = (self.out/"canvas.log").read_text(errors="replace")
            if self.arm=="T":
                b = json.loads((self.out/"web.json").read_text())
                check(b["vendor"]=="nvidia" and b["fallback"] is False and not b.get("error")
                      and b["stream"] and b["shared"] and b["count"]==b["writes"]==n+1
                      and b["last"]==b["released"]==b["loads"]==n, ("WebView counts",b))
                self.backend = [b["architecture"], b["format"], b["ua"]]
            else:
                lines = log.splitlines()
                device = self.engine.hello["backend"]["device_name"]
                check(lines.count(f"STREAM frames={n} uploads={n}")==1, "native counts")
                if self.arm=="Q":
                    check(f"QRhi::finish successes {n+1}" in lines, "Qt GPU completion")
                    self.backend = [s for s in lines if "Qt 6.8.3 Vulkan" in s and device in s]
                else:
                    self.backend = [s.split(" origin=")[0] for s in lines
                                    if s.startswith(f'adapter="{device}" backend=Vulkan ') and "present=Fifo" in s]
                check(len(self.backend)==1,"native backend")
        finally:
            self.stop()
