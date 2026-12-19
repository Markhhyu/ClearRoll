"""Compare ClearRoll's two temporary test executables on synthetic SQLite fixtures."""

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
VERSIONS = {"reference": "3.54.1", "candidate": "3.55.0"}
OLD, NEW = VERSIONS
GOLD = "kodak_gold_200"
DAYLIGHT = "kodak_vision3_50d"


def versions(crate):
    pairs = [
        (pkg["name"], pkg["version"], pkg.get("checksum"))
        for pkg in tomllib.loads((crate / "Cargo.lock").read_text(encoding="utf8"))["package"]
    ]
    return set(pairs)


def build(root, flavor):
    # Use identical application sources in fresh directories. Avoid adding a
    # production hook that can write to the user's live database.
    work = root / flavor
    files = (
        subprocess.check_output(
            [
                "git",
                "ls-files",
                "-z",
                "--",
                "desktop/src-tauri",
                "desktop/agent",
                "packs",
                "engine/resources/io/sRGB.icc",
                "engine/resources/profiles/kodak_gold_200.json",
                "assets/FilmStocks/StockCatalog.json",
            ],
            cwd=REPO,
            timeout=30,
        )
        .decode()
        .split("\0")
    )
    for name in filter(None, files):
        dst = work / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / name, dst)
    crate = work / "desktop/src-tauri"
    shutil.copytree(REPO / "desktop/dist", crate.parent / "dist")
    db = crate / "src/catalog_db.rs"
    with db.open("a", encoding="utf8") as f:
        f.write("\n#[cfg(test)] mod catalog_probe;\n")
    shutil.copyfile(HERE / "catalog_probe.rs", crate / "src/catalog_db/catalog_probe.rs")

    if flavor == OLD:
        manifest = crate / "Cargo.toml"
        text = manifest.read_text(encoding="utf8")
        key = 'rusqlite = { version = "0.44"'
        assert text.count(key) == 1
        manifest.write_text(text.replace(key, key.replace("0.44", "0.43")), encoding="utf8")
        before = versions(crate)
        subprocess.run(
            ["cargo", "update", "-p", "rusqlite", "--precise", "0.43.0"], cwd=crate, check=True, timeout=180
        )
        after = versions(crate)
        assert {(k, v) for k, v, _ in before - after} == {
            ("rusqlite", "0.44.0"),
            ("libsqlite3-sys", "0.41.0"),
            ("sqlite-wasm-rs", "0.7.0"),
        }
        assert {(k, v) for k, v, _ in after - before} == {
            ("rusqlite", "0.43.0"),
            ("libsqlite3-sys", "0.40.0"),
            ("sqlite-wasm-rs", "0.6.3"),
        }

    messages = subprocess.check_output(
        ["cargo", "test", "--locked", "--lib", "--no-run", "--message-format=json-render-diagnostics"],
        cwd=crate,
        encoding="utf8",
        timeout=900,
    )
    [exe] = [
        Path(m["executable"])
        for m in map(json.loads, messages.splitlines())
        if m.get("executable") and m["target"]["name"] == "clearroll_lib" and m["profile"]["test"]
    ]
    # The next cargo invocation may reuse the same target directory.
    return Path(shutil.copy2(exe, root / ("probe-" + flavor + exe.suffix)))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fixture(db, version):
    entries = [
        {
            "path": "/合成/一.ARW",
            "name": "一.ARW",
            "folder": "/合成",
            "rating": 4,
            "flag": "pick",
            "filmStock": GOLD,
            "shooting": {"lens": "35mm", "iso": 200},
            "futureField": {"precise": 0.1234567890123456, "keep": [True, "✓"]},
        },
        {"path": "/合成/二.ARW", "name": "二.ARW", "folder": "/合成", "rating": 0, "flag": "none"},
    ]
    con = sqlite3.connect(db)
    try:
        con.executescript("""
          CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
          CREATE TABLE folders (path TEXT PRIMARY KEY, json TEXT NOT NULL);
          CREATE TABLE collections (id TEXT PRIMARY KEY, json TEXT NOT NULL);
          CREATE TABLE smart_collections (id TEXT PRIMARY KEY, json TEXT NOT NULL);
          CREATE TABLE entries (path TEXT PRIMARY KEY, folder TEXT NOT NULL, name TEXT NOT NULL, json TEXT NOT NULL);
        """)
        con.execute("insert into meta values ('schema_version',?)", (str(version),))
        con.execute("insert into folders values (?,?)", ("/合成", '{"path":"/合成","addedAt":100}'))
        con.execute("insert into collections values (?,?)", ("test", '{"id":"test","tag":"保留"}'))
        if version >= 2:
            for spec in [
                "rating INTEGER NOT NULL DEFAULT 0",
                "flag TEXT NOT NULL DEFAULT 'none'",
                "label TEXT NOT NULL DEFAULT 'none'",
                "captured_at TEXT NOT NULL DEFAULT ''",
                "edited INTEGER NOT NULL DEFAULT 0",
            ]:
                con.execute("alter table entries add column " + spec)
        for row in entries:
            con.execute(
                "insert into entries(path,folder,name,json) values(?,?,?,?)",
                (row["path"], row["folder"], row["name"], json.dumps(row, ensure_ascii=False)),
            )
            if version >= 2:
                con.execute(
                    "update entries set rating=?,flag=? where path=?",
                    (row["rating"], row["flag"], row["path"]),
                )
        con.commit()
    finally:
        con.close()
    return entries


def run(binaries, flavor, directory, action="read"):
    result = subprocess.run(
        [binaries[flavor], "--exact", "catalog_db::catalog_probe::probe", "--nocapture"],
        check=False,  # The interrupted writer must return exactly 73.
        cwd=directory,
        env=dict(os.environ, TRIAL_STEP=action),
        timeout=25,
        encoding="utf-8",
        capture_output=True,
    )
    if action == "interrupt":
        assert result.returncode == 73, (result.stdout, result.stderr)
        wal = (directory / "catalog.sqlite-wal").stat().st_size
        assert wal > 4096
        return wal
    assert result.returncode == 0 and "1 passed; 0 failed" in result.stdout, (result.stdout, result.stderr)
    [line] = [x for x in result.stdout.splitlines() if x.startswith("RECEIPT ")]
    value = json.loads(line.removeprefix("RECEIPT "))
    assert value["sqlite"] == VERSIONS[flavor], value
    return value["doc"]


def trial(root, version, binaries):
    def check(*args):
        return run(binaries, *args)

    def work(label):
        wd = root / f"v{version}-{label}"
        wd.mkdir()
        (wd / "synthetic.only").write_text("catalog-trial")
        return wd

    def clone(label, source):
        wd = work(label)
        db = wd / "catalog.sqlite"
        shutil.copyfile(source, db)
        assert digest(db) == digest(source)
        return wd

    initial = work("seed")
    seed = initial / "catalog.sqlite"
    entries = fixture(seed, min(version, 2))
    if version == 3:
        # Exercise a complete current schema generated by the old build.
        check(OLD, initial)
    assert not (initial / "catalog.sqlite-wal").exists()
    sha = digest(seed)
    expected = check(OLD, clone("baseline", seed))
    assert expected["entries"] == entries and expected["collections"] == [{"id": "test", "tag": "保留"}]
    assert expected["folders"] == [{"path": "/合成", "addedAt": 100}]
    upgraded = clone("candidate", seed)
    assert check(NEW, upgraded) == expected
    assert check(OLD, upgraded) == expected
    written = json.loads(json.dumps(expected))
    written["entries"][0].update(rating=5, filmStock=DAYLIGHT)
    written["updatedAt"] = 2
    assert check(NEW, upgraded, "write") == written
    assert check(OLD, upgraded) == written
    restored = dict(expected, updatedAt=3)
    assert check(OLD, upgraded, "rollback") == restored
    assert check(NEW, upgraded) == restored
    assert check(OLD, clone("backup-restore", seed)) == expected
    wal = {}
    for writer, reader in [(OLD, NEW), (NEW, OLD)]:
        wd = clone("interrupt-" + writer, seed)
        assert check(writer, wd) == expected
        wal[writer] = check(writer, wd, "interrupt")
        assert check(reader, wd) == written
        assert check(writer, wd) == written
    assert digest(seed) == sha
    return {"schema": version, "source_sha256": sha, "wal_bytes": wal, "outcome": "passed"}


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("The checks need Python assertions")
    with tempfile.TemporaryDirectory(prefix="clearroll-db-") as tmp:
        root = Path(tmp).resolve()
        os.environ.setdefault("CARGO_TARGET_DIR", str(root / "target"))
        binaries = {name: build(root, name) for name in VERSIONS}
        results = [trial(root, v, binaries) for v in (1, 2, 3)]
    print(json.dumps({"versions": VERSIONS, "results": results}, indent=2))
