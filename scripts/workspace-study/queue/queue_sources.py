"""Recreate an offline frontend from a pinned Git tree in a new test directory."""

import hashlib
import io
import json
import os
import shutil
import subprocess
import tarfile
from pathlib import Path, PurePosixPath

REVS = {
    "M": ("824f5f5e1537ef818a9e60650aadca6e0f5cb97d", "16684cd936b1fbceb93e80d19d6a41288885acfe"),
    "R": ("bf752a2a407efa16afccb9c87e8f035914b25e37", "858d0a7f466bc4b7552b66931eb292652f18ffaa"),
}
EQUAL = "19467f20b7636386f9c6692c9570c282c958db37"
ROOTS = (
    "src",
    "vitest.config.ts",
    "tsconfig.base.json",
    "tsconfig.web.json",
    "package.json",
    "package-lock.json",
)


def check(ok, name):
    if not ok:
        raise ValueError(name)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def git(*parts):
    return subprocess.check_output(["git", *parts], timeout=45)


def oid(value):
    return git("rev-parse", "--verify", value).strip().decode("ascii")


def put(path, data):
    with path.open("xb") as f:
        check(f.write(data) == len(data), "short write")


def store(path, value):
    put(path, json.dumps(value, allow_nan=False, sort_keys=True, indent=2).encode("utf-8") + b"\n")


def read(path):
    return json.loads(path.read_bytes())


def new_root(path):
    need = Path(path).absolute()
    parent = need.parent.resolve(strict=True)
    gitroot = Path(os.fsdecode(git("rev-parse", "--show-toplevel").strip())).resolve()
    check(
        parent == need.parent
        and need.name not in ("", ".", "..")
        and not need.resolve().is_relative_to(gitroot)
        and not need.resolve().is_relative_to(Path(__file__).resolve().parent),
        "use a new private directory outside the repository and study",
    )
    need.mkdir()
    return need


def state(root):
    paths = sorted(p for p in (root / "src").rglob("*") if p.is_file()) + [root / k for k in ROOTS[1:]]
    check(all(p.resolve() == p and p.stat().st_size <= 8 * 2**20 for p in paths), "not isolated")
    return {p.relative_to(root).as_posix(): digest(p) for p in paths}


def extract(root, arm):
    rev, pinned = REVS[arm]
    check(oid(rev + ":desktop") == pinned and oid(EQUAL + ":desktop") == REVS["R"][1], "desktop source")
    raw = git("-c", "core.autocrlf=false", "archive", "--format=tar", pinned, *ROOTS)
    check(len(raw) < 64 * 2**20, "source volume")
    root.mkdir()
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as bundle:
        for item in bundle:
            p = PurePosixPath(item.name)
            check(
                p.parts
                and p.parts[0] in ROOTS
                and not p.is_absolute()
                and ".." not in p.parts
                and "\\" not in item.name
                and ":" not in item.name,
                "archive path",
            )
            if item.isdir():
                continue
            check(item.isfile() and item.size <= 8 * 2**20, "archive entry")
            target = root.joinpath(*p.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            put(target, bundle.extractfile(item).read())
    items = state(root)
    originals = git("ls-tree", "-rz", pinned, "--", *ROOTS).split(b"\0")[:-1]
    check(len(items) == len(originals) > 200, "frontend scope")
    for line in originals:
        fields, name = line.split(b"\t", 1)
        mode, kind, identity = fields.split()
        file = root / os.fsdecode(name)
        data = file.read_bytes()
        observed = hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest().encode()
        check(
            mode in [b"100644", b"100755"]
            and kind == b"blob"
            and observed == identity
            and file.relative_to(root).as_posix() in items,
            "frontend drift",
        )
    return items


def isolated(parent):
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(
            (
                "NODE_",
                "VITE_",
                "VITEST",
                "CLEARROLL",
                "SPEKTRA",
                "RUSTFLAGS",
                "RUSTC_WRAPPER",
                "NPM_CONFIG_",
                "ELECTRON_",
                "CR_",
                "CARGO_TARGET_",
            )
        )
    }
    for key in (
        "TEMP",
        "TMP",
        "TMPDIR",
        "APPDATA",
        "LOCALAPPDATA",
        "WEBVIEW2_USER_DATA_FOLDER",
        "CLEARROLL_TEST_DATA_DIR",
        "XDG_CACHE_HOME",
    ):
        folder = parent / key
        folder.mkdir()
        env[key] = str(folder)
    env.update(
        CI="true",
        NO_COLOR="1",
        NPM_CONFIG_OFFLINE="true",
        NPM_CONFIG_AUDIT="false",
        NPM_CONFIG_IGNORE_SCRIPTS="true",
        NPM_CONFIG_FUND="false",
        NPM_CONFIG_UPDATE_NOTIFIER="false",
    )
    return env


def npm_path():
    exe = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    check(exe is not None, "npm missing")
    return exe


def setup(path):
    root = new_root(path)
    npm = npm_path()
    cache = (
        subprocess.check_output([npm, "config", "get", "cache", "--logs-max=0", "--offline"], timeout=20)
        .decode()
        .strip()
    )
    check(Path(cache).is_dir() and Path(cache).is_absolute(), "offline cache missing")
    check(shutil.disk_usage(root).free > 4 * 2**30, "disk")
    meta = {}
    for arm in REVS:
        where = root / arm
        pinned = extract(where, arm)
        print("ready", arm, len(pinned), flush=True)
        env = isolated(where)
        env.update(NPM_CONFIG_CACHE=cache, NPM_CONFIG_LOGS_DIR=str(where / "TEMP"))
        lock = read(where / "package-lock.json")
        for name, row in lock["packages"].items():
            check(
                not name
                or (
                    row["resolved"].startswith("https://registry.npmjs.org/")
                    and row["integrity"].startswith("sha512-")
                ),
                "unsupported lock source",
            )
        cmd = [
            npm,
            "ci",
            "--offline",
            "--ignore-scripts",
            "--no-audit",
            "--no-fund",
            "--no-bin-links",
            "--progress=false",
        ]
        with (root / (arm + ".log")).open("xb") as f:
            subprocess.run(
                cmd,
                cwd=where,
                env=env,
                timeout=300,
                check=True,
                stdin=subprocess.DEVNULL,
                stdout=f,
                stderr=subprocess.STDOUT,
            )
        check(state(where) == pinned, "installation changed source")
        tools = {}
        for name in ("react", "zustand", "vitest", "vite", "@tauri-apps/api", "i18next"):
            p = "node_modules/" + name
            version = read(where / p / "package.json")["version"]
            check(version == lock["packages"][p]["version"], "version")
            tools[name] = version
        meta[arm] = {"files": pinned, "tools": tools, "source": REVS[arm][1]}
        print(arm, "installed", tools, flush=True)
    store(root / "frontend.json", meta)


if __name__ == "__main__":
    import sys

    if len(sys.argv) != 2:
        raise SystemExit("one unused dependency area required")
    setup(sys.argv[1])
