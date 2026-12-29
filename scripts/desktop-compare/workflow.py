"""Crash/reopen a toy SQLite catalog and same-volume synthetic file handoff.

No access to any product storage or catalogs. Only create a previously absent directory.
"""
from __future__ import annotations
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys


def connect(path):
    db = sqlite3.connect(path / "study.db")
    db.execute("PRAGMA synchronous=FULL")
    db.execute("PRAGMA journal_mode=WAL")
    return db


def checkpoint(name, failure):
    if name == failure:
        os._exit(77)  # intentional death of the isolated worker


def identity(output):
    stat = output.stat()
    return str((stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns))


def worker(path, failure):
    db = connect(path)
    if failure == "midbatch":
        with db:
            db.execute("UPDATE photo SET rev=rev+1 WHERE id BETWEEN 2 AND 13")
            checkpoint("midbatch", failure)
        raise AssertionError("crash missing")
    with db:
        db.execute("INSERT INTO delivery VALUES(?, ?, ?, ?, NULL)", (failure, 8, 4, "frozen"))
    checkpoint("intent", failure)
    temp = path / (failure + ".part")
    with temp.open("xb") as f:
        f.write(b"synthetic-only")
        f.flush()
        os.fsync(f.fileno())
    with db:
        db.execute("UPDATE delivery SET expected=? WHERE op=?", (identity(temp), failure))
    checkpoint("prepared", failure)
    # Local NTFS same-volume hard link provides create-if-absent in this toy model.
    os.link(temp, path / (failure + ".out"))
    checkpoint("published", failure)
    checkpoint("replaced", failure)
    with db:
        db.execute("INSERT INTO receipt VALUES(?)", (failure,))
    checkpoint("lost_ack", failure)
    raise AssertionError("unknown test")


def readback(path, op):
    db = connect(path)
    try:
        if db.execute("SELECT 1 FROM receipt WHERE op=?", (op,)).fetchone():
            return "recorded"
        expected, = db.execute("SELECT expected FROM delivery WHERE op=?", (op,)).fetchone()
        out = path / (op + ".out")
        if not expected or not out.exists():
            return "unresolved"
        if not os.path.samefile(path / (op + ".part"), out) or identity(out) != expected:
            return "conflict"
        with db:
            db.execute("INSERT INTO receipt VALUES(?)", (op,))
        return "matched"
    finally:
        db.close()


def run(path):
    path.mkdir(parents=True)
    db = connect(path)
    db.executescript("""
        CREATE TABLE photo(id INTEGER PRIMARY KEY, rev INTEGER, curve INTEGER,
            hsl INTEGER, ev INTEGER, own_curve INTEGER);
        CREATE TABLE change(id INTEGER PRIMARY KEY, rev INTEGER, curve INTEGER, hsl INTEGER);
        CREATE TABLE delivery(op TEXT PRIMARY KEY, photo INTEGER, rev INTEGER,
            recipe TEXT, expected TEXT);
        CREATE TABLE receipt(op TEXT PRIMARY KEY);
    """)
    with db:
        db.executemany("INSERT INTO photo VALUES(?,1,60,5,0,0)", [(n,) for n in range(1, 101)])
        db.execute("UPDATE photo SET curve=35, own_curve=1, rev=rev+1 WHERE id=8")
        db.execute("UPDATE photo SET ev=1, rev=rev+1 WHERE id IN (3,5)")
    db.close()

    def crash(label):
        child = subprocess.run([sys.executable, "-B", __file__, str(path), label], timeout=10)
        assert child.returncode == 77

    crash("midbatch")
    db = connect(path)
    assert db.execute("SELECT SUM(rev) FROM photo").fetchone() == (103,)
    with db:
        db.execute("INSERT INTO change SELECT id,rev+1,curve,hsl FROM photo WHERE id BETWEEN 2 AND 24")
        db.execute("""UPDATE photo SET curve=CASE WHEN own_curve=1 THEN curve ELSE 80 END,
                   hsl=-15, rev=rev+1 WHERE id IN (SELECT id FROM change)""")
    db.close()
    db = connect(path)
    changed = db.execute("""SELECT SUM(curve=80), SUM(hsl=-15), SUM(ev=1),
        SUM(id=8 AND curve=35), SUM(id>24 AND rev=1) FROM photo""").fetchone()
    assert changed == (22, 23, 2, 1, 76)
    # Simulate a user's post-batch edit then a manual return to identical values.
    for value in [72, 80]:
        with db:
            db.execute("UPDATE photo SET curve=?, rev=rev+1 WHERE id=9", (value,))
    db.close()
    db = connect(path)
    undo_counts = []
    for _ in range(2):
        with db:
            cur = db.execute("""UPDATE photo AS p SET curve=c.curve, hsl=c.hsl, rev=p.rev+1
                FROM change AS c WHERE p.id=c.id AND p.rev=c.rev""")
            undo_counts.append(cur.rowcount)
    assert undo_counts == [22, 0]
    assert db.execute("SELECT rev,curve,hsl FROM photo WHERE id=9").fetchone() == (4, 80, -15)
    assert db.execute("SELECT rev FROM photo WHERE id=8").fetchone() == (4,)
    db.close()
    results = {}
    for op, want in [("intent", "unresolved"), ("prepared", "unresolved"),
                     ("published", "matched"), ("replaced", "conflict"), ("lost_ack", "recorded")]:
        crash(op)
        target = path / (op + ".out")
        if op == "replaced":
            # Preserve the simulated original and substitute a separate file of identical length.
            target.rename(path / "prior.out")
            target.write_bytes(b"synthetic-only")
        before = identity(target) if target.exists() else None
        a, b = readback(path, op), readback(path, op)
        assert a == want and b == ("recorded" if want == "matched" else want)
        assert before == (identity(target) if target.exists() else None)
        results[op] = [a, b]
    db = connect(path)
    assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    assert db.execute("SELECT COUNT(*) FROM receipt").fetchone() == (2,)
    db.close()
    print(json.dumps(dict(sqlite=sqlite3.sqlite_version, edits=changed, undo=undo_counts,
                          roll_back=True, cases=results)))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("validation disabled")
    output = Path(sys.argv[1]).resolve()
    if len(sys.argv) == 2:
        run(output)
    elif sys.argv[2] in ("midbatch", "intent", "prepared", "published", "replaced", "lost_ack"):
        worker(output, sys.argv[2])
