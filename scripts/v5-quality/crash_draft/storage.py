"""W13. Real native writer, no GPU, no UI or running autosave. Synthetic files only."""
from copy import deepcopy
from filecmp import cmp
import json
import os
from pathlib import Path
import queue
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time


class Child:
    def __init__(self, home):
        self.home = home
        self.root = home/"app"
        self.trace = (home/"native.log").open("a", encoding="utf8")
        env = dict(os.environ, CLEARROLL_TEST_BRIDGE="1", CLEARROLL_TEST_DATA_DIR=str(self.root),
                   APPDATA=str(home/"roaming"), LOCALAPPDATA=str(home/"local"), TEMP=str(home/"tmp"),
                   TMP=str(home/"tmp"))
        env["PATH"] = str(home.parent/"rust/debug")+os.pathsep+env.get("PATH","")
        self.proc = subprocess.Popen([str(home.parent/"storage.exe"), "--exact",
                                      "draft_probe::storage_child", "--ignored", "--nocapture"],
                                     cwd=home, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=self.trace, text=True, encoding="utf8")
        self.q = queue.Queue()
        self.reader = threading.Thread(target=self.read, daemon=True)
        self.reader.start()

    def read(self):
        for line in self.proc.stdout:
            _, tag, reply = line.partition("W13 ")
            if tag:
                self.q.put(json.loads(reply))
        self.q.put(None)

    def request(self, action, arg=None):
        self.proc.stdin.write(json.dumps(dict(action=action, arg=arg))+"\n")
        self.proc.stdin.flush()

    def call(self, action, arg=None, error=None):
        self.request(action, arg)
        reply = self.q.get(timeout=8)
        assert reply is not None, "no native reply"
        if error is not None:
            assert reply == {"Err":error}, str(action)
            return
        assert "Ok" in reply, str(action)
        return reply["Ok"]

    def stop(self, kill=False):
        try:
            if kill:
                assert self.proc.poll() is None
                self.proc.kill()
            try:
                self.proc.stdin.close()
            except OSError:
                if not kill:
                    raise
            assert (self.proc.wait(timeout=6) != 0) == kill
        finally:
            if self.proc.poll() is None:
                self.proc.kill()
                self.proc.wait(timeout=5)
            self.reader.join(timeout=3)
            self.proc.stdout.close()
            self.trace.close()


def read(home):
    con = sqlite3.connect((home/"app/draft.sqlite").resolve().as_uri()+"?mode=ro",uri=True)
    try:
        con.execute("BEGIN")
        assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        seq, body, closed = con.execute("SELECT seq,body,closed FROM slot").fetchone()
        n, kind = con.execute("SELECT n,kind FROM decision").fetchone()
        temp = con.execute("SELECT parent,tick,body FROM gesture").fetchone()
        if temp:
            assert temp[0] == seq
        return n, kind, seq, json.loads(body) if body else None, closed, (
            (temp[1],json.loads(temp[2])) if temp else None)
    finally:
        con.close()


def stamp(record):
    s = record.stat()
    return s.st_ino, s.st_mtime_ns, s.st_ctime_ns, record.read_bytes()


def change(body, ev, revision=None):
    result = deepcopy(body)
    result["adjustments"]["exposure"] = ev
    if revision:
        result["_spkRevision"] = revision
    return result


def run(lab, seed, image, action, point):
    home = Path(tempfile.mkdtemp(dir=lab, prefix=f"store-{action}-{point}-"))
    root = home/"app"
    for name in ("app/data/Sidecars","local","roaming","tmp"):
        (home/name).mkdir(parents=True)
    for name in ("study","storage-only"):
        (root/name).touch(exist_ok=False)
    shutil.copyfile(image,home/"reference.png")
    doc = deepcopy(seed)
    doc.pop("source",None)
    doc["processVersion"] = 2
    doc["geometry"]["quarterTurns"] = 0
    child = Child(home)
    try:
        before = child.call("init", change(doc,.25))
        original, token = before["raw"], before["token"]
        file = Path(token["key"])
        assert file.resolve().is_relative_to(root)
        prior = stamp(file)
        assert child.call("start") == "ready"
        first = change(original,.6875,token)
        first["geometry"]["quarterTurns"] = 2
        for edge in ("filmEdge","dateBack"):
            first["params"][edge]["framing"] = "0.000000,0.000000,1.000000,1.000000,0.0000,2,0,0"
        assert child.call("record",dict(seq=4,body=first)) == 4
        (root/"decision").touch()
        a = dict(parent=4,change=1,tick=7,ev=1.5)
        assert child.call("preview",a) == 7
        assert child.call("preview",dict(a,tick=6,ev=0)) == "stale"
        up = dict(change=1,parent=4,seq=5,kind="up",body=change(first,2))
        cancel = dict(change=1,parent=4,kind="cancel")
        undo = dict(change=2,parent=5,seq=6,kind="undo",body=first)
        assert child.call("record",undo) == "waiting"
        if action == "undo":
            assert child.call("record",up) == [1,"up",5]
        old = child.call("inspect")
        assert old["state"] == ("available" if action == "undo" else "preview")
        op, arg = dict(up=("record",up),cancel=("discard",cancel),undo=("record",undo))[action]
        n = arg["change"]
        seq = arg.get("seq",4)
        (root/f"at-{n}").touch()
        if point in ("commit","reply"):
            (root/("stop-"+point)).touch()
            child.request(op,arg)
            limit = time.monotonic()+6
            marker = root/("deciding" if point == "commit" else "decided")
            while not marker.exists():
                assert time.monotonic() < limit and child.proc.poll() is None
                time.sleep(.005)
            assert child.q.empty()
        elif point == "fail":
            (root/"reject-write").touch()
            child.call(op,arg,"injected rollback")
        elif point == "ack":
            assert child.call(op,arg) == [n,action,seq]
            assert child.call(op,arg) == "stale"
            child.call("restore",old["choice"],"invalid or stale choice")
        else:
            assert point == "send"
        if point in ("reply","ack"):
            want = (n,action,seq,arg.get("body",first),0,None)
        elif action == "undo":
            want = (1,"up",5,up["body"],0,None)
        else:
            want = (0,"setup",4,first,0,(7,change(first,1.5)))
        assert read(home) == want and stamp(file) == prior
    finally:
        child.stop(kill=True)
    assert read(home) == want and stamp(file) == prior
    c = Child(home)
    try:
        assert c.call("snapshot")["raw"] == original
        selected = deepcopy(want[-1][1] if want[-1] else want[3])
        selected.pop("_spkRevision")
        state = "preview" if want[-1] else "available"
        offer = c.call("inspect")
        assert offer["state"] == state and offer["seq"] == want[2] and offer["body"] == selected
        assert c.call("inspect") == offer and stamp(file) == prior
        if point in ("reply","ack"):
            c.call("restore",old["choice"],"invalid or stale choice")
        assert stamp(file) == prior
        assert c.call("restore",offer["choice"]) == dict(state="restored",seq=want[2])
        assert c.call("restore",offer["choice"]) == dict(state="empty")
        assert c.call("snapshot")["raw"] == selected
    finally:
        c.stop()
    confirmed = stamp(file)
    c = Child(home)
    try:
        assert c.call("snapshot")["raw"] == selected
        assert c.call("inspect") == dict(state="empty")
        assert c.call("restore",offer["choice"]) == dict(state="empty")
    finally:
        c.stop()
    assert read(home) == (*want[:3], None, 1, None) and stamp(file) == confirmed
    assert cmp(image, home/"reference.png", shallow=False)
    result = dict(action=action,point=point,n=want[0],kind=want[1],seq=want[2],
                  state=state,ev=selected["adjustments"]["exposure"])
    (home/"verified.json").write_text(json.dumps(result), encoding="utf8")
    return result


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 4:
        raise SystemExit("storage.py LAB SEED SYNTHETIC_PNG")
    lab, init, image = [Path(x).resolve(strict=True) for x in sys.argv[1:]]
    if image.suffix.lower() != ".png" or any((p/".git").exists() for p in (lab,*lab.parents)):
        raise ValueError("require synthetic PNG in an isolated lab")
    seed = json.loads(init.read_text(encoding="utf-8-sig"))["A"]["raw"]
    for action in ("up","undo","cancel"):
        for point in ("send","commit","reply","ack","fail"):
            print(json.dumps(run(lab,seed,image,action,point)),flush=True)
