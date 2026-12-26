"""Produce a host-only overlay for a separate, verified M archive. Never apply it."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess


M = "824f5f5e1537ef818a9e60650aadca6e0f5cb97d"
A = "2c2738d92d981acd9ec7c0a34a656cc0f758ede4"
B = "704e3b0350e0dae0460b06b5365246fd03106a35"
SECOND = "f2b8f9e9a5eb3743ef6822e319c48728dfbb0713"
ORACLE = "ec1158db74bef2f108865641bb7262e61d704c7e"
HOST = "engine/host/"
TREES = {M: "d35510a50ac52fa8bbe87671f7dbea91e5c13651",
         A: "94b906987082d1edf62928cb8c1e1668edfea550",
         B: "88c5da43b5f1e712fbc950348941c0f9f89580cf"}

# Original 3-context ranges as (A start, count, B start, count), one-based.
RANGES = {
    "main.cpp": [(55, 6, 55, 7), (105, 10, 106, 12), (234, 6, 237, 7),
                 (282, 7, 286, 12), (833, 7, 842, 17)],
    "mask_handlers.cpp": [(1, 4, 1, 5), (364, 6, 365, 9), (380, 7, 384, 7)],
    "rpc_router.cpp": [(82, 7, 82, 7)],
    "session_handlers.cpp": [(1400, 8, 1400, 6), (1484, 8, 1482, 6)],
}
ADDED = {"subject_outcome.hpp", "subject_rpc.hpp"}
DIRECT = {"ai/ai_runtime.cpp", "ai/ai_runtime.hpp", "ai/ort_session.cpp",
          "ai/ort_session.hpp", "ai_handlers.cpp", "export_handlers.cpp",
          "host_context.hpp", "retouch_handlers.cpp", "rpc_handlers.hpp",
          "segmentation_model.cpp", "segmentation_model.hpp", "subject_mask.cpp",
          "subject_prediction_cache.hpp"}
CHANGED = DIRECT | ADDED | set(RANGES)
UNTOUCHED = {"CMakeLists.txt", "export_pipeline.hpp", "local_adjust.cpp",
             "local_adjust.hpp", "session_handlers.hpp", "view_request.cpp", "view_request.hpp"}


def check(condition, why):
    if not condition:
        raise ValueError(why)


def git(*args, payload=None):
    env = dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1",
               GIT_ALLOW_PROTOCOL="", GIT_LFS_SKIP_SMUDGE="1", GIT_TERMINAL_PROMPT="0")
    return subprocess.check_output(["git", *args], input=payload, env=env, timeout=90)


def host_tree(tree):
    files = {}
    for record in git("ls-tree", "-rz", tree).removesuffix(b"\0").split(b"\0"):
        head, path = record.decode("ascii").split("\t")
        mode, kind, oid = head.split()
        check((mode, kind) == ("100644", "blob") and re.fullmatch("[0-9a-f]{40}", oid)
              and path not in files, f"unexpected object {path}")
        files[path] = oid
    return files


def sources():
    parents = git("rev-list", "--parents", "-1", B).decode().split()
    check(parents == [B, A, SECOND], "unexpected merge parents")
    refs = [sha + ":engine/host" for sha in (*TREES, ORACLE)]
    check(git("rev-parse", *refs).decode().split() == [*TREES.values(), TREES[A]],
          "unexpected host tree")
    m, a, b = map(host_tree, TREES.values())
    check(len(a) == 95 and m.keys() == a.keys() and set(b) - set(a) == ADDED
          and set(a) < set(b), "unexpected additions, removals or M inventory")
    check({p for p in b if b[p] != a.get(p)} == CHANGED, "unexpected research delta")
    check({p for p in a if m[p] != a[p]} == UNTOUCHED | set(RANGES), "unexpected M delta")
    return m, a, b


def blob(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


def read_blobs(ids):
    request = "".join(oid + "\n" for oid in sorted(ids)).encode()
    stream = io.BytesIO(git("cat-file", "--batch", payload=request))
    contents = {}
    for oid in sorted(ids):
        name, kind, size = stream.readline().decode().split()
        data = stream.read(int(size))
        check((name, kind) == (oid, "blob") and len(data) == int(size)
              and stream.read(1) == b"\n" and blob(data) == oid, f"blob mismatch {oid}")
        contents[oid] = data
    check(not stream.read(1), "unexpected blob data")
    return contents


def replace_chunks(data, chunks):
    parts, starts, cursor = [], [], 0
    lines = b"\n" + data
    for old, new in chunks:
        # Locate the whole raw line range, including the final LF and any CRs.
        pattern = b"\n" + old
        index = lines.find(pattern)
        check(old != new and old.endswith(b"\n") and index >= cursor
              and lines.find(pattern, index + 1) == -1, "missing, ambiguous or unordered hunk")
        parts.extend((data[cursor:index], new))
        starts.append(data.count(b"\n", 0, index) + 1)
        cursor = index + len(old)
    return b"".join(parts) + data[cursor:], starts


def reversible(data, chunks):
    result, before = replace_chunks(data, chunks)
    restored, after = replace_chunks(result, [(y, x) for x, y in chunks])
    check(restored == data, "reverse replay mismatch")
    return result, before, after


def schema_change(m, old, new):
    # The approved M function is expanded and already owns navigation_options.
    a, b = old.splitlines(True), new.splitlines(True)
    fn = m.splitlines(True)[286:298]
    check(a[:3] == b[:3] and a[-3:] == b[-3:] and a[3].rstrip(b"\r\n") ==
          b"Json m_params_schema(const Request&) { g.need_engine(); return parse_json(spk_params_schema(g.engine)); }",
          "unexpected schema source")
    check(b"".join(b[3:9]).splitlines() == [
        b"Json m_params_schema(const Request&) {", b"    g.need_engine();",
        b"    Json schema = parse_json(spk_params_schema(g.engine));",
        b'    schema.set("subject_ai", subject_contract());', b"    return schema;", b"}"],
        "unexpected schema expansion")
    expected = b[3:6] + [
        b"    // Transport options are never editable or persisted as film parameters.\n",
        b"    if (raw_navigation_enabled()) {\n", b"        Json options = Json::object();\n",
        b'        options.set("viewport_roi", str("render_view.full: {x,y,width,height} native display pixels"));\n',
        b'        options.set("progress_id", str("open, redecode, thumbnail, render_view: unique string"));\n',
        b'        schema.set("navigation_options", std::move(options));\n', b"    }\n",
    ] + b[7:9]
    check(b"".join(fn).splitlines() == b"".join(expected).splitlines(), "unexpected M schema")
    original = a[:3] + fn + a[-3:]
    return b"".join(original), b"".join(original[:6] + [b[6]] + original[6:])


def transplant(path, m, a, b):
    ranges = RANGES[path]
    first, last = a.splitlines(True), b.splitlines(True)
    chunks = [(b"".join(first[i-1:i-1+n]), b"".join(last[j-1:j-1+k])) for i, n, j, k in ranges]
    check(reversible(a, chunks) == (b, [r[0] for r in ranges], [r[2] for r in ranges]),
          f"incomplete research change in {path}")
    if path == "main.cpp":
        chunks[3] = schema_change(m, *chunks[3])
    result, before, after = reversible(m, chunks)
    hunks = []
    for (i, n, j, k), (old, new), left, right in zip(ranges, chunks, before, after, strict=True):
        hunks.append({"A": [i, n], "B": [j, k], "M": [left, old.count(b"\n")],
                      "R": [right, new.count(b"\n")], "schema_insert": path == "main.cpp" and i == 282})
    return result, hunks


def identity(data):
    if data is None:
        return None
    return {"blob": blob(data), "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}


def overlay():
    m, a, b = sources()
    contents = read_blobs({tree[p] for tree in (m, a, b) for p in CHANGED if p in tree})
    files, report = {}, {}
    after = m.copy()
    for name in sorted(CHANGED):
        path = HOST + name
        base, old, new = (contents.get(tree.get(name)) for tree in (m, a, b))
        kind = "add" if name in ADDED else "replace"
        data, hunks = new, []
        if name in RANGES:
            kind = "transplant"
            data, hunks = transplant(name, base, old, new)
        check(data != base, f"empty change {path}")
        files[path] = data
        after[name] = blob(data)
        report[path] = {"kind": kind, "M": identity(base), "A": identity(old),
                        "B": identity(new), "R": identity(data), "hunks": hunks}

    def rooted(tree):
        return {HOST + name: oid for name, oid in tree.items()}

    return files, {"M": M, "A": A, "B": B, "second_parent": SECOND, "oracle": ORACLE,
                   "trees": TREES, "files": report, "host_blobs": {"M": rooted(m), "R": rooted(after)}}


def new_path(out):
    check(not out.anchor.startswith(("//", "\\\\")) and ".." not in out.parts, "local output required")
    out = out.absolute()
    check(not os.path.lexists(out) and out.parent.is_dir(), "need a new output in an existing directory")
    for ancestor in out.parents:
        check(not ancestor.is_symlink() and not getattr(ancestor, "is_junction", lambda: False)()
              and not os.path.lexists(ancestor / ".git"), "output must be outside a worktree and links")
    return out


def verify(folder, report):
    paths = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if not p.is_dir()}
    check(paths == report["files"].keys() == {HOST + name for name in CHANGED}, "overlay inventory")
    for path, row in report["files"].items():
        data = (folder / path).read_bytes()
        check(identity(data) == row["R"] and blob(data) == report["host_blobs"]["R"][path],
              f"overlay content {path}")


def snapshot(out):
    out = new_path(out)
    files, report = overlay()
    check(files.keys() == {HOST + name for name in CHANGED}, "unexpected output paths")
    out.mkdir()
    folder = out / "overlay"
    for path, data in files.items():
        target = folder / path
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(data)
    verify(folder, report)
    with (out / "snapshot.json").open("xb") as stream:
        stream.write((json.dumps(report, indent=2, sort_keys=True) + "\n").encode())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("new_external_dir", type=Path)
    snapshot(parser.parse_args().new_external_dir)
