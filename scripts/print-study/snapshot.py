"""Construct M, C, G and CG without a checkout or any product-tree changes."""

import hashlib
import io
import json
import re
import subprocess
import sys
import tarfile
from pathlib import Path

M = "824f5f5e1537ef818a9e60650aadca6e0f5cb97d"
BEFORE = "7b2d5d0ee8aefd2ee06b584e01f5a83c8b667106"
CACHE = "f0289a272d74bb2811f3af57fabf2c1d0e504c6f"
GRID = "881e9ab101ff2ac2f3783aa6b076c73d6e59aeb5"
ENGINE = "engine/src/pipeline/engine.cpp"
VIEW = "engine/src/pipeline/view.hpp"
MASK = "engine/host/mask_handlers.cpp"
ROOTS = ("CMakeLists.txt", "engine", "assets")
ARMS = ("M", "C", "G", "CG")
PATCHES = {"C": (BEFORE, CACHE, (ENGINE,)), "G": (CACHE, GRID, (ENGINE, VIEW, MASK))}
TARGETS = {
    ENGINE: "66d482399f9f124b779283597b7a39ac0a491d09",
    VIEW: "4f454497048cbbe763c730fdf114ce34d9238728",
    MASK: "ece5566f12e3313f6e237ba44c223410ff8f4686",
}


def require(value, why):
    if not value:
        raise ValueError(why)


def git(*args):
    return subprocess.check_output(["git", *args], timeout=120)


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def files(root):
    require(root.is_dir() and root.resolve() == root, "invalid source root")
    result = {}
    for p in root.rglob("*"):
        require(not p.is_symlink() and p.resolve() == p, "unexpected link")
        if not p.is_dir():
            require(p.is_file(), "unexpected node")
            result[p.relative_to(root).as_posix()] = digest(p.read_bytes())
    return result


def put(path, raw):
    with path.open("xb") as stream:
        stream.write(raw)


def replacements(a, b, patch, number):
    # Slice exact byte ranges. Git decides boundaries, never where to apply them.
    left, right = a.splitlines(keepends=True), b.splitlines(keepends=True)
    chunks = []
    for match in re.finditer(rb"^@@ -(\d+),(\d+) \+(\d+),(\d+) @@", patch, re.MULTILINE):
        i, n, j, m = map(int, match.groups())
        before = b"".join(left[i - 1 : i - 1 + n])
        after = b"".join(right[j - 1 : j - 1 + m])
        require(before and after and n >= 3 and m >= 3 and before != after, "incomplete chunk")
        chunks.append((before, after))
    require(len(chunks) == number, "missing hunk")
    require(apply(a, chunks) == b and apply(b, chunks, reverse=True) == a, "inexact transformation")
    return chunks


def apply(raw, chunks, reverse=False):
    order = reversed(chunks) if reverse else chunks
    for before, after in order:
        old, new = (after, before) if reverse else (before, after)
        require(raw.count(old) == 1, "missing or ambiguous hunk")
        raw = raw.replace(old, new)
    return raw


def overlays():
    main = {}
    for name, identity in TARGETS.items():
        require(git("rev-parse", M + ":" + name).decode().strip() == identity, "unexpected M object")
        main[name] = git("cat-file", "blob", M + ":" + name)
    changes = {}
    for label, (a, b, names) in PATCHES.items():
        require(git("rev-parse", b + "^").decode().strip() == a, "unexpected parent")
        changes[label] = {}
        for name in names:
            patch = git(
                "diff",
                "--no-ext-diff",
                "--no-textconv",
                "--diff-algorithm=myers",
                "--no-indent-heuristic",
                "--unified=3",
                a,
                b,
                "--",
                name,
            )
            count = 6 if label == "C" else (2 if name == MASK else 1)
            changes[label][name] = replacements(
                git("cat-file", "blob", a + ":" + name),
                git("cat-file", "blob", b + ":" + name),
                patch,
                count,
            )

    def combine(order):
        result = dict(main)
        for stage in order:
            for name, chunks in changes[stage].items():
                result[name] = apply(result[name], chunks)
        for name, initial in main.items():
            restored = result[name]
            for stage in reversed(order):
                restored = apply(restored, changes[stage].get(name, ()), reverse=True)
            require(restored == initial, "reverse check")
        return result

    v = {key: combine(key if key != "M" else "") for key in ARMS}
    require(v["CG"] == combine("GC"), "interacting patches")
    require(len({item[ENGINE] for item in v.values()}) == 4, "collapsed engine")
    return v


def materialize(root):
    require(not root.exists() and not root.is_symlink() and root.parent.is_dir(), "new output required")
    repo = Path(git("rev-parse", "--show-toplevel").decode().strip()).resolve()
    require(not root.resolve().is_relative_to(repo), "external output only")
    variants = overlays()
    root.mkdir()
    heads = {}
    for arm in ARMS:
        target = root / arm / "src"
        target.mkdir(parents=True)
        heads[arm] = target
    ids = {key: {} for key in ARMS}
    archive = git("archive", "--format=tar", M, *ROOTS)
    with tarfile.open(fileobj=io.BytesIO(archive)) as tf:
        for item in tf:
            name = item.name
            path = Path(name)
            require(
                not path.is_absolute()
                and not path.drive
                and ".." not in path.parts
                and path.parts[0] in ROOTS,
                "archive path",
            )
            if item.isdir():
                continue
            require(item.isfile(), "unexpected archive link")
            initial = tf.extractfile(item).read()
            if name in TARGETS:
                require(initial == variants["M"][name], "base mismatch")
            for key, dest in heads.items():
                raw = variants[key].get(name, initial)
                file = dest / path
                file.parent.mkdir(exist_ok=True, parents=True)
                put(file, raw)
                ids[key][name] = digest(raw)
    for arm in ARMS:
        require(files(heads[arm]) == ids[arm], "disk mismatch")
        diff = {p for p, h in ids[arm].items() if h != ids["M"][p]}
        expected = set(TARGETS) if "G" in arm else ({ENGINE} if arm == "C" else set())
        require(diff == expected, "change set")
        print(arm, len(ids[arm]), sorted(diff))
    put(root / "sources.json", json.dumps(ids, sort_keys=True, indent=2).encode() + b"\n")


if __name__ == "__main__":
    require(len(sys.argv) == 2, "expected one new external directory")
    materialize(Path(sys.argv[1]).resolve())
